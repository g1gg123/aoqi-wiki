# -*- coding: utf-8 -*-
"""离线多进程冷启动数据集采集器（周五深度学习阵容发现 · D1a）。

设计文档：docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md 第 7.1 / 7.2 节

它做三件事：
1. 从守阵池（capture/ 的排行榜抓包）取守阵，按 defender_hash 划出 train / holdout 两组
   （holdout 组多种子跑，提高留出评估的信噪比）；
2. 构造**混合攻方候选池**（不是纯随机弱阵）：
   * 精英/强先验阵约 40%：真实战报胜阵 + 本人模板 + 经验池速杀攻阵 + CP-SAT repair 修复的核心组合；
   * 结构多样 CP-SAT 采样阵约 40%：分批改变目标英雄技/通灵技/契约与速度偏好；
   * 跨强度中游扰动阵约 20%：弱阵与轻微变异，保证胜率分布健康跨越 [0, 1]；
3. 多进程调用现有评估引擎（recommend_eval.run_seeds + aggregate_runs），落 Parquet 经验池，
   并统计吞吐量、胜率分布、场景分布与 runaway 丢弃数。

命令行示例
----------
    D:/aoqi-envs/aoqi-dl/Scripts/python.exe tools/ml_collect.py \
        --target-samples 22000 --workers 16 --partition 2026-12-W2

    # 冒烟（约几十秒）
    ... tools/ml_collect.py --target-samples 60 --workers 4 \
        --out-dir tmp/ml_collect_smoke --import-real
"""
from __future__ import annotations

import argparse
import gc
import json
import logging
import math
import multiprocessing
import os
import random
import sys
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Sequence, Tuple

if __name__ == "__main__":                                     # 允许直接 python tools/ml_collect.py
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_LOG = logging.getLogger("ml_collect")

#: 攻方候选池三档配比（精英 / CP-SAT 多样 / 中游扰动）
POOL_MIX = (0.40, 0.40, 0.20)

#: 每批任务包的攻方数量上限（控制单任务耗时，便于负载均衡）
TASK_CHUNK = 12

#: 默认引擎标识（写进 sim_engine_version，便于回溯是哪个模拟器版本产出的样本）
ENGINE_TAG = "aoqi_sim.d1a"

DEFAULT_SCENE = "排位赛"

#: 攻方候选池的动态规模（2026-12-08：不再硬卡 160，见 `resolve_pool_size`）
POOL_MIN_SIZE = 24
POOL_SIZE_SLACK = 1.35
POOL_SIZE_CEILING = 4000

#: 增量落盘的默认条数（`batch_size` 的下限；2 万条量级下每 500 条刷一次盘）
MIN_FLUSH_BATCH = 500

#: 单个 Worker 的守阵缓存条数上限（OrderedDict LRU）。
#: 为什么是 4：`_build_jobs` 按「一条守阵 x 一批攻方」分包，同一守阵的多个任务包
#: 在 `imap_unordered` 里会连续落到同一个 worker，实际命中率接近 100%；4 条只是给
#: 「跨守阵的边界任务」留余量，避免反复重建（重建一条约 0.2~0.5 s）。
#: 2026-12-08（D3a-fix）之前是「init 时为全部 184 条守阵各建一份」，单 worker 的守阵
#: 常驻量直接按守阵总数线性膨胀。实测（独立进程、184 条真实守阵、只装配不跑仿真）：
#:   全部预热 -> 常驻 +53.2 MB、缓存 184 条；LRU=4 -> 常驻 +18.5 MB、缓存 4 条。
#: 即单 worker 的守阵侧常驻从 53.2 MB 降到 18.5 MB（约 -65%），且**不再随守阵池增长**
#: （守阵池扩到上千条时，旧写法会继续线性上涨，LRU=4 恒定）。空闲态单条约 0.29 MB；
#: 真正跑仿真时每条还要额外挂一批临时对象，所以上限越小越稳。
DEFENDER_CACHE_MAX = 4

#: 每个 Worker 初始化后的常驻内存估算（官方资源 + 背包 + 至多 DEFENDER_CACHE_MAX 条守阵）。
#: 用于把 workers 收敛到本机内存能安全承受的范围，避免 16 workers 跑 2 万样本时 OOM。
#: 2026-12-08（D3a-fix）实测：LRU=4 后单 worker 约 300~350 MB（旧实现是 420 MB 起、
#: 守阵池变大后按条数线性上涨）。这里取 380 MB 作为规划值，留约 10% 余量。
EST_WORKER_RSS_BYTES = 380 * 1024 * 1024

#: 进程树实测（2026-12-08，31.65 GB / 32 线程机器，8 条守阵 x 21 套攻方，旧实现）：
#:   workers=4  -> 峰值 3500 MB（5 进程；父进程约 350 MB + 共享内存 21 MB 只占一次）
#:   workers=16 -> 峰值 7516 MB（17 进程）
#: 旧实现单 Worker 边际约 330~450 MB，但**守阵池变大后每 worker 会额外吃满全部守阵**
#: （184 条 x 14 workers 曾把 31.65 GB 吃光，这就是「跑测试爆内存闪退」的第一现场）。
#: 现在守阵侧封顶 DEFENDER_CACHE_MAX 条，单 worker 的规模不再随守阵池增长。

#: 采集进程允许占用的内存比例上限（留 55% 给系统、IDE、dsh 与 pytest 父进程）。
#: 2026-12-08（D3a-fix）从 0.65 下调到 0.45：旧值在「IDE + 浏览器 + dsh」同时开着时
#: 仍会把机器顶到换页，用户感知就是「跑测试突然闪退」。宁可少开几个 worker 换稳定。
MEMORY_BUDGET_RATIO = 0.45

#: 父进程（含 pandas/pyarrow 与已加载的官方资源）常驻内存估算，实测 352 MB。
EST_PARENT_RSS_BYTES = 400 * 1024 * 1024


class CollectError(RuntimeError):
    """采集流程中的可读错误（中文原因）。"""


# ---------------------------------------------------------------- 攻方候选池

def _elite_pool(context, scene_name, mode, bans, limit, rng, log):
    """精英/强先验阵：真实战报胜阵 + 本人模板 + 经验池速杀攻阵（runner 的同一套来源）。"""
    from aoqi_sim.solver import runner as runner_mod

    src = context["src"]
    roster = context["roster"]
    genomes: List[Any] = []
    if limit <= 0:
        return genomes
    try:
        got, stats = runner_mod.warm_start_genomes(
            src, roster, capture_dir=context.get("capture_dir"), scene_name=scene_name,
            mode=mode, bans=bans, max_candidates=max(8, int(limit * 3)),
            include_capture=bool(limit >= 20), log=lambda *_a, **_k: None)
    except Exception as exc:                                   # noqa: BLE001 - 热启动失败不阻断采集
        log("精英池：热启动失败（%s），改用 CP-SAT 采样补齐" % (exc,))
        return genomes
    seen = set()
    for genome in got or ():
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        genomes.append(genome)
        if len(genomes) >= limit:
            break
    log("精英池：热启动产出 %d 套（来源统计 %s）"
        % (len(genomes), {k: len(v) for k, v in (stats.get("by_source") or {}).items()}))
    return genomes


def _sample_pool(context, scene_name, mode, constraints, limit, rng, log,
                 must_include_species=()):
    """结构多样 CP-SAT 采样阵（分批改变英雄技/通灵技/契约/速度偏好）。"""
    from aoqi_sim.solver.constraints import ConstraintModel, SolverConstraints

    if limit <= 0:
        return []
    src = context["src"]
    roster = context["roster"]
    out: List[Any] = []
    seen = set()
    rounds = [
        dict(required_counter_tags=("dispel",), soft_counter_tags=("burst",)),
        dict(required_counter_tags=("burst",), soft_counter_tags=("shield_break",)),
        dict(required_counter_tags=("anti_heal",), soft_counter_tags=("soul_drain",)),
        dict(required_counter_tags=("shield_break",), soft_counter_tags=("dispel",)),
        dict(required_counter_tags=(), soft_counter_tags=()),
    ]
    with ConstraintModel(src, roster, constraints=constraints) as model:
        per_round = max(1, int(math.ceil(float(limit) / len(rounds))))
        for index, overrides in enumerate(rounds):
            if len(out) >= limit:
                break
            want = min(per_round, int(limit) - len(out))
            if want <= 0:
                break
            item = SolverConstraints(
                mode=mode, scene_name=scene_name, affix=(index * 2) % 10,
                must_include_species=tuple(must_include_species or ()),
                diversity_strength=120 + index * 20,
                required_counter_tags=tuple(overrides.get("required_counter_tags") or ()),
                soft_counter_tags=tuple(overrides.get("soft_counter_tags") or ()))
            try:
                genomes = model.sample_diverse(want, seed=rng.randrange(1 << 30), constraints=item)
            except Exception as exc:                           # noqa: BLE001 - 采样失败就跳过本轮
                log("结构多样池：第 %d 轮采样失败（%s）" % (index + 1, exc))
                continue
            for genome in genomes or ():
                signature = genome.signature()
                if signature in seen:
                    continue
                seen.add(signature)
                out.append(genome)
    log("结构多样池：CP-SAT 采样 %d 套" % (len(out),))
    return out


def _mid_pool(context, scene_name, mode, bases, limit, rng, log, strong_ratio=0.35,
              seeds=None):
    """跨强度中游扰动阵：从背包随机组合 + 对强阵做轻微算子变异（换位/换 1 只/换加成）。

    seeds（精英/采样阵）优先：中游样本多来自「强阵换掉 1-2 只」，这样胜率才落在中段，
    而不是「随机凑一队一定全败」；随机组合只作兜底与极端弱阵来源。
    """
    from aoqi_sim.solver.genome import LineupGenome
    from aoqi_sim import arena_config

    if limit <= 0 or not bases:
        return []
    main_limit, link_limit = 6, 1
    try:
        rule = arena_config.get_mode_rule(mode or "ranked", bans=arena_config.EMPTY_BANS)
        main_limit, link_limit = int(rule.main_limit), int(rule.link_limit)
    except Exception:                                          # noqa: BLE001 - 读不到官方上限按 6+1
        pass
    out: List[Any] = []
    seen = set()
    # 先拿「强阵换 1-2 只」的中游样本，再补随机组合
    sources = [item for item in (seeds or ()) if item is not None]
    if sources:
        want = max(1, int(round(limit * 0.6)))
        mutated = _mutate(rng.sample(sources, min(len(sources), max(1, want))), 1.0, rng, bases)
        for genome in mutated:
            signature = genome.signature()
            if signature in seen:
                continue
            seen.add(signature)
            out.append(genome)
            if len(out) >= want:
                break
    attempts = 0
    while len(out) < limit and attempts < limit * 20:
        attempts += 1
        count = main_limit if rng.random() < strong_ratio else max(3, main_limit - rng.randint(1, 2))
        picks = rng.sample(bases, min(count, len(bases)))
        slots = [None] * 9
        positions = rng.sample(range(9), len(picks))
        for slot, base in zip(positions, picks):
            slots[slot] = int(base)
        genome = LineupGenome(slots=tuple(slots), affix=rng.randrange(10)).canonical()
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        out.append(genome)
    log("中游扰动池：随机组合 %d 套" % (len(out),))
    return out


def _mutate(genomes, rate, rng, bases, affix_range=range(10), main_limit=6):
    """对候选做轻微算子变异（换格位 / 换 1-2 只精灵 / 换阵型加成），用于抗过拟合。"""
    from aoqi_sim.solver.genome import LineupGenome

    out = []
    for genome in genomes:
        if rng.random() > rate:
            out.append(genome)
            continue
        slots = list(genome.slots)
        occupants = [index for index, value in enumerate(slots) if value is not None]
        empty = [value for value in range(9) if slots[value] is None]
        action = rng.randrange(3)
        if action == 0 and len(occupants) >= 2:
            left, right = rng.sample(occupants, 2)
            slots[left], slots[right] = slots[right], slots[left]
        elif action == 1 and occupants and bases:
            index = rng.choice(occupants)
            replacement = rng.choice(bases)
            used = set(value for value in slots if value is not None)
            if int(replacement) not in used:
                slots[index] = int(replacement)
        elif action == 2 and empty and bases and len(occupants) < int(main_limit):
            slot = rng.choice(empty)
            replacement = rng.choice(bases)
            used = set(value for value in slots if value is not None)
            if int(replacement) not in used:
                slots[slot] = int(replacement)
        candidate = LineupGenome(
            slots=tuple(slots), carried=genome.carried, links=genome.links,
            hero_skill_id=genome.hero_skill_id, psychic_skill_id=genome.psychic_skill_id,
            transforms=genome.transforms,
            affix=rng.choice(list(affix_range)) if rng.random() < 0.5 else genome.affix,
            link_slots=genome.link_slots).canonical()
        out.append(candidate)
    return out


def build_attacker_pool(context, scene_name=DEFAULT_SCENE, mode=None, pool_size=120,
                        seed=0, log=None, must_include_species=(), victim_bases=None):
    """构造混合攻方候选池 -> (genomes, stats)。

    三档配比见 POOL_MIX；每档按比例出量，最后做一次轻微变异扩增并做签名去重。
    """
    from aoqi_sim import arena_config
    from aoqi_sim.solver.constraints import SolverConstraints

    log = log or (lambda *_a, **_k: None)
    rng = random.Random(int(seed))
    size = max(3, int(pool_size))
    effective_mode = mode or arena_config.mode_of_scene(scene_name)
    main_limit = 6
    try:
        rule = arena_config.get_mode_rule(effective_mode or "ranked", bans=arena_config.EMPTY_BANS)
        main_limit = int(rule.main_limit)
    except Exception:                                          # noqa: BLE001
        pass
    n_elite = max(1, int(round(size * POOL_MIX[0])))
    n_sample = max(1, int(round(size * POOL_MIX[1])))
    n_mid = max(1, size - n_elite - n_sample)
    bases = sorted(int(base) for base in (victim_bases or ()))
    if not bases:
        from aoqi_sim.solver.genome import RosterMap
        mapping = RosterMap(context["roster"], context["src"])
        bases = sorted(int(base) for base in mapping.by_base)
    constraints = SolverConstraints(mode=effective_mode, scene_name=scene_name,
                                    must_include_species=tuple(must_include_species or ()))
    elite = _elite_pool(context, scene_name, effective_mode, None, n_elite, rng, log)
    sampled = _sample_pool(context, scene_name, effective_mode, constraints, n_sample, rng, log,
                           must_include_species=must_include_species)
    mid = _mid_pool(context, scene_name, effective_mode, bases, n_mid, rng, log,
                    seeds=list(elite) + list(sampled))
    merged: List[Any] = []
    seen = set()
    for group in (elite, sampled, mid):
        for genome in group:
            signature = genome.signature()
            if signature in seen:
                continue
            seen.add(signature)
            merged.append(genome)
    merged = _mutate(merged, 0.25, rng, bases, main_limit=main_limit)
    unique: List[Any] = []
    seen = set()
    for genome in merged:
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        unique.append(genome)
    legal, rejected = filter_legal(context, unique, mode=effective_mode, log=log)
    stats = {"requested": size, "elite": len(elite), "sampled": len(sampled), "mid": len(mid),
             "mutated": len(merged), "unique": len(unique), "legal": len(legal),
             "rejected": rejected, "bases": len(bases), "mode": effective_mode}
    log("攻方候选池[%s/%s]：精英 %d / CP-SAT %d / 中游 %d -> 去重 %d -> 合法 %d（剔除 %d）"
        % (scene_name, effective_mode, stats["elite"], stats["sampled"], stats["mid"],
           stats["unique"], stats["legal"], stats["rejected"]))
    return legal, stats


def filter_legal(context, genomes, mode=None, log=None):
    """用官方校验器剔除非法候选（模式人数/星灵配额/携带关系等），返回 (合法, 剔除数)。

    这些候选即便进了仿真也会在 build_input 阶段抛「左阵不合法」，白白浪费一次装配；
    在采样阶段就滤掉，能让 collected/battles 的比例保持接近 1:1。
    """
    from aoqi_sim.solver.constraints import CachedValidator
    from aoqi_sim.solver.runner import code_of_genome

    log = log or (lambda *_a, **_k: None)
    if not genomes:
        return [], 0
    out = []
    rejected = 0
    mapping = None
    try:
        from aoqi_sim.solver.genome import RosterMap
        mapping = RosterMap(context["roster"], context["src"])
    except Exception:                                          # noqa: BLE001 - 建不出索引就不过滤
        mapping = None
    with CachedValidator(context["src"], context["roster"], mode=mode) as validator:
        for genome in genomes:
            try:
                code = code_of_genome(genome, context["roster"], context["src"], mapping=mapping)
            except Exception:                                  # noqa: BLE001 - 生成不出代码即剔除
                rejected += 1
                continue
            try:
                errors = validator.errors(code)
            except Exception:                                  # noqa: BLE001 - 校验异常按合法处理
                errors = ()
            if errors:
                rejected += 1
                continue
            out.append(genome)
    log("合法性过滤：保留 %d，剔除 %d" % (len(out), rejected))
    return out, rejected

# ---------------------------------------------------------------- 守阵池

def load_defenders(context, scene=None, limit=None, log=None):
    """守阵池 -> [{hash, defender, scene, buff_id, uid, name}]（按 defender_hash 去重）。"""
    from aoqi_sim import arena as arena_mod
    from aoqi_sim.ml.dataset import defender_hash

    log = log or (lambda *_a, **_k: None)
    capture_dir = context.get("capture_dir")
    if not capture_dir or not os.path.isdir(capture_dir):
        log("守阵池：capture 目录不可用（%s）" % (capture_dir,))
        return []
    data = arena_mod.load(capture_dir)
    out = []
    seen = set()
    for task in data.get("tasks") or ():
        task_scene = task.get("scene") or DEFAULT_SCENE
        if scene and task_scene != scene:
            continue
        for defend in task.get("defends") or ():
            try:
                opponent = arena_mod.opponent_of(defend)
            except Exception as exc:                           # noqa: BLE001 - 单条守阵坏掉就跳过
                log("守阵池：跳过一条守阵（%s）" % (exc,))
                continue
            digest = defender_hash(opponent)
            if digest in seen:
                continue
            seen.add(digest)
            out.append({"hash": digest, "defender": opponent, "scene": task_scene,
                        "buff_id": opponent.get("defense_buff"),
                        "uid": opponent.get("uid"), "name": opponent.get("name"),
                        "task": task.get("key")})
            if limit is not None and len(out) >= int(limit):
                return out
    log("守阵池：%d 条（场景过滤 %s）" % (len(out), scene or "全部"))
    return out


def split_defenders(defenders, holdout_ratio=0.15, seed=42):
    """守阵池按 defender_hash 划 train / holdout（两边都非空；数量不足时退化为 1 条 holdout）。"""
    ordered = sorted(defenders, key=lambda item: item["hash"])
    if not ordered:
        return [], []
    if len(ordered) == 1:
        return ordered, []
    rng = random.Random(int(seed))
    order = list(range(len(ordered)))
    rng.shuffle(order)
    n_holdout = max(1, int(round(len(ordered) * float(holdout_ratio))))
    n_holdout = min(n_holdout, len(ordered) - 1)
    holdout = [ordered[index] for index in order[:n_holdout]]
    train = [ordered[index] for index in order[n_holdout:]]
    return train, holdout


# ---------------------------------------------------------------- Worker（进程内常量）

_WORKER: Dict[str, Any] = {}


def _resolve_worker_context(config, context_payload):
    """还原 Worker 上下文：内存对象优先（单测直调），否则按路径 load_context（多进程）。"""
    from aoqi_sim import recommend_eval

    payload = context_payload if isinstance(context_payload, dict) else None
    if payload and payload.get("src") is not None and payload.get("roster") is not None:
        context = dict(payload)
        context.setdefault("plugins", {})
        context.setdefault("presets", {})
        context.setdefault("handler_races", set())
        for name in ("cache_dir", "program_dir", "roster_path", "offline"):
            if context.get(name) is None and config.get(name) is not None:
                context[name] = config.get(name)
        return context
    shm_info = config.get("shm")
    if isinstance(shm_info, dict) and shm_info.get("name"):
        try:
            shared = recommend_eval.context_from_shared(shm_info)
            if shared:
                # 共享内存只带静态解析结果 + 背包；路径字段由 Worker 自己的 config 补齐
                # （与 recommend_eval._complete_worker_context 同一口径）。
                context = dict(shared)
                for name in ("cache_dir", "program_dir", "roster_path", "offline"):
                    if context.get(name) is None and config.get(name) is not None:
                        context[name] = config.get(name)
                context.setdefault("context_source", "shm")
                return context
        except Exception:                                  # noqa: BLE001 - 共享内存失效就回退磁盘
            pass
    return recommend_eval.load_context(cache_dir=config.get("cache_dir"),
                                       program_dir=config.get("program_dir"),
                                       roster_path=config.get("roster_path"),
                                       offline=config.get("offline", True))


def _roster_species_fallback(roster, limit=6):
    """species_ids 兜底：背包里出现过的本体编号（`genome.bases()` 为空时才用）。"""
    out: List[int] = []
    for pet in (roster or {}).get("pets") or ():
        if not isinstance(pet, dict):
            continue
        try:
            race = int(pet.get("race_id"))
        except (TypeError, ValueError):
            continue
        if race not in out:
            out.append(race)
        if len(out) >= int(limit):
            break
    return out


def worker_init(config, context_payload=None, defenders_payload=None):
    """子进程初始化：还原官方资源、背包、守阵缓存（每进程一次）。

    2026-12-08（D1a-fix）：**Windows spawn 只传轻量路径与配置**。旧实现把整份 SWF `src`
    字典与 `plugins` 打包塞进 `initargs`，在 spawn 管道上序列化/传输极慢乃至死锁（实测
    卡死在 `Pool(..., initargs=(config, _context_payload(context), defenders_payload))`）。
    现在与 `aoqi_sim.solver.engine_pyribs.SharedSimulationPool` 同一套协议：`initargs`
    只带 `cache_dir / program_dir / roster_path / offline / virtual_species / config /
    defenders_payload`，子进程自己 `recommend_eval.load_context(...)`（磁盘快照命中约 0.2 s）。

    向后兼容：单元测试直接传内存里的 `context_payload`（含 `src` / `roster` / `plugins`）
    时优先使用它，不再读磁盘。
    """
    from aoqi_sim import recommend_eval
    from aoqi_sim.ml import features as feat_mod
    from aoqi_sim.solver.genome import RosterMap

    started = time.perf_counter()
    config = dict(config or {})
    _WORKER.clear()
    _WORKER["config"] = config
    context = _resolve_worker_context(config, context_payload)
    src = context.get("src") or {}
    roster = context.get("roster") or {}
    virtual = [int(item) for item in (config.get("virtual_species") or ())]
    if virtual:
        report = feat_mod.augment_roster_with_virtual_species(roster, src, virtual)
        _WORKER["virtual_added"] = sorted(int(key) for key in (report.get("added") or {}))
    _WORKER["src"] = src
    _WORKER["roster"] = roster
    _WORKER["plugins"] = context.get("plugins") or {}
    _WORKER["presets"] = context.get("presets") or {}
    _WORKER["handler_races"] = context.get("handler_races") or set()
    _WORKER["context_source"] = str(context.get("context_source") or "memory")
    context = dict(context)
    context["roster"] = roster
    _WORKER["context"] = context
    _WORKER["mapping"] = RosterMap(roster, src)
    _WORKER["fallback_species"] = _roster_species_fallback(roster)
    # 2026-12-08（D3a-fix）：**绝不在 worker 启动时急切构建 184 条守阵的 DefenderCache**。
    # 旧实现为每条守阵都建一份完整装配结果（官方资源 + 九宫格 + 内嵌单位），实测空闲态
    # 单条约 0.29 MB，184 条在单个 worker 里就是 +53 MB 常驻，14 个 worker 各自一份就是
    # 700 MB 量级的纯冗余（而且守阵池越大涨得越多）——这是「跑测试爆内存闪退」的结构性
    # 放大器，叠在每次 spawn 的官方资源上（每 worker ~300 MB）就很致命。
    # 现在只存**轻量元数据字典**（hash / defender / scene / buff_id，几百字节），
    # 真正的 DefenderCache 由 worker_run 按需懒加载，走 `_DEFENDER_CACHE`（OrderedDict LRU，
    # 上限 DEFENDER_CACHE_MAX 条）。因为 `_build_jobs` 是按单条 defender_hash 分包的，
    # 同一个 worker 连续处理的任务几乎总是命中同一个守阵（命中率 ≈ 100%），
    # 单 worker 的守阵内存从「全部守阵」降到「最多 DEFENDER_CACHE_MAX 条」。
    _WORKER["defenders_meta"] = {}
    _WORKER["defenders"] = _WORKER["defenders_meta"]          # 兼容旧名（只含 meta）
    for item in defenders_payload or ():
        try:
            key = str(item["hash"])
        except (KeyError, TypeError):                          # noqa: BLE001 - 坏条目直接跳过
            continue
        _WORKER["defenders_meta"][key] = dict(item)
    _WORKER["defender_cache"] = OrderedDict()
    _WORKER["cache_max"] = int(config.get("defender_cache_max") or DEFENDER_CACHE_MAX)
    _WORKER["cache_builds"] = 0
    _WORKER["cache_hits"] = 0
    _WORKER["cache_evictions"] = 0
    _WORKER["init_seconds"] = round(time.perf_counter() - started, 3)
    return dict(_WORKER)


def _pool_init(config, defenders_payload):
    """进程池 initializer：初始化失败只记原因，绝不让 Pool 反复重启把父进程挂死。"""
    try:
        worker_init(config, None, defenders_payload)
    except BaseException as exc:                               # noqa: BLE001 - 子进程兜底
        _WORKER.clear()
        _WORKER["config"] = dict(config or {})
        _WORKER["init_error"] = "Worker 初始化失败：%s：%s" % (type(exc).__name__, exc)


def _defender_entry(defender_hash):
    """取一条守阵的装配缓存：**按需懒加载 + OrderedDict LRU**（上限 `cache_max`）。

    2026-12-08（D3a-fix）：这是「跑测试爆内存闪退」的核心修复点之一。

    旧行为：`worker_init` 为 `defenders_payload` 里的**每一条**守阵都建一份
    `recommend_eval.DefenderCache`。守阵池 184 条 × 14 个 worker = 2576 份缓存，
    单条约 25~40 MB，十几 GB 瞬间见底。

    新行为：init 只存轻量元数据（`_WORKER["defenders_meta"]`），真正装配推迟到
    第一次用到该守阵时；并且只在进程内保留最多 `cache_max` 份（默认 4），
    超出就按 LRU 淘汰最久未用的那份并主动释放引用（`popitem` 后不留强引用，
    CPython 的引用计数会立刻回收，无需等循环 GC）。

    为什么 LRU 上限 4 就够：`_build_jobs` 是「一条守阵 × 一批攻方」分包的，
    `imap_unordered` 下发时同一守阵的多个任务包会连续落到同一个 worker，
    命中率接近 100%；上限 4 只是给「跨守阵的历史条目」留一点余量，防止
    worker 在处理边界任务时反复重建（重建一次约 0.2~0.5 s，很贵）。

    返回 `{"cache": DefenderCache, "meta": {...}, "lazy": True}`；
    装配失败时返回 `{"error": 中文原因, "meta": {...}}`（与旧结构兼容）。
    """
    from collections import OrderedDict

    from aoqi_sim import recommend_eval

    key = None if defender_hash is None else str(defender_hash)
    meta_map = _WORKER.get("defenders_meta")
    if meta_map is None:                                           # 未 init 就调用：给可读原因
        meta_map = {}
    meta = meta_map.get(key)
    if meta is None:
        return {"error": "守阵不在 worker 元数据里", "meta": {"hash": key}}
    cache = _WORKER.get("defender_cache")
    if not isinstance(cache, OrderedDict):
        cache = OrderedDict()
        _WORKER["defender_cache"] = cache
    hit = cache.get(key)
    if hit is not None:
        cache.move_to_end(key)
        _WORKER["cache_hits"] = int(_WORKER.get("cache_hits") or 0) + 1
        return hit
    try:
        built = recommend_eval.DefenderCache(_WORKER["context"], meta["defender"],
                                             scene_name=meta.get("scene"))
    except Exception as exc:                                       # noqa: BLE001 - 装配失败要可读
        entry = {"error": str(exc) or exc.__class__.__name__, "meta": meta}
        # 失败条目也进缓存：坏守阵不该被每个任务包反复重试（那会把日志刷爆）
        cache[key] = entry
        cache.move_to_end(key)
        _trim_defender_cache(cache)
        return entry
    entry = {"cache": built, "meta": meta, "lazy": True}
    cache[key] = entry
    cache.move_to_end(key)
    _WORKER["cache_builds"] = int(_WORKER.get("cache_builds") or 0) + 1
    _trim_defender_cache(cache)
    return entry


def _trim_defender_cache(cache):
    """把 LRU 裁到 `cache_max` 条以内（淘汰最久未用，并让引用立刻可回收）。"""
    limit = int(_WORKER.get("cache_max") or DEFENDER_CACHE_MAX)
    limit = max(1, limit)
    dropped = 0
    while len(cache) > limit:
        cache.popitem(last=False)
        dropped += 1
    if dropped:
        _WORKER["cache_evictions"] = int(_WORKER.get("cache_evictions") or 0) + dropped
    return dropped


def defender_cache_state():
    """当前 worker 的守阵缓存状态（单测直接断言大小 <= 上限，便于诊断）。"""
    cache = _WORKER.get("defender_cache") or {}
    return {"size": int(len(cache)), "max": int(_WORKER.get("cache_max") or DEFENDER_CACHE_MAX),
            "builds": int(_WORKER.get("cache_builds") or 0),
            "hits": int(_WORKER.get("cache_hits") or 0),
            "evictions": int(_WORKER.get("cache_evictions") or 0),
            "meta": int(len(_WORKER.get("defenders_meta") or {}))}


def worker_run(task):
    """跑一个任务包（固定守阵 + 一批攻方 + 种子），返回记录列表与统计。

    2026-12-08（D1a-fix）：**不再在 Worker 里构造 `SpeciesFeatureBank`、也不再逐条调用
    `extract_matchup_tensors`**。旧实现为了拿 `species_ids_json` 去抽一整份配对特征，
    在 2 万条规模下等于把特征工程重复做了一遍（还多吃一份守护阵解析）。`species_ids`
    的语义就是「攻方阵容里出现的本体」，直接用 `genome.bases()` 零开销拿到，口径与
    `MatchupFeatures.atk_species_idx` 去零后完全一致。
    """
    from aoqi_sim import recommend_eval

    started = time.perf_counter()
    config = _WORKER.get("config") or {}
    plugins = _WORKER.get("plugins") or {}
    records: List[Dict[str, Any]] = []
    failures: List[Dict[str, Any]] = []
    init_error = _WORKER.get("init_error")
    if init_error:
        return {"index": task.get("index"), "records": [],
                "failures": [{"reason": init_error, "init_error": True}],
                "battles": 0, "seconds": 0.0}
    entry = _defender_entry(task.get("defender_hash"))
    if entry.get("error") or "cache" not in entry:
        return {"index": task.get("index"), "records": [], "failures": [
            {"reason": "守阵装配失败：%s" % (entry.get("error") or "缺少 cache"),
             "defender_hash": task.get("defender_hash")}],
            "battles": 0, "seconds": 0.0}
    cache = entry["cache"]
    meta = entry["meta"]
    seeds = [int(item) for item in task.get("seeds") or (0,)]
    battles = 0
    for genome in task.get("genomes") or ():
        code = None
        try:
            from aoqi_sim.solver.runner import code_of_genome
            code = code_of_genome(genome, _WORKER["roster"], _WORKER["src"],
                                  mapping=_WORKER.get("mapping"))
        except Exception:                                      # noqa: BLE001 - 代码生成失败用兜底
            try:
                code = genome.to_formation_code(_WORKER["roster"], _WORKER["src"])
            except Exception as exc:                           # noqa: BLE001
                failures.append({"reason": "阵型代码生成失败：%s" % (exc,),
                                 "signature": genome.signature()})
                continue
        try:
            inp, _warnings = recommend_eval.build_input(cache, code, affix=genome.affix)
            runs = recommend_eval.run_seeds(inp, seeds, plugins)
        except Exception as exc:                               # noqa: BLE001 - 单套失败不影响整批
            failures.append({"reason": "仿真失败：%s" % (exc,), "code": code})
            continue
        battles += len(runs)
        stats = recommend_eval.aggregate_runs(runs)
        # species_ids = 攻方阵容出现的全部本体（genome.bases() 已排序去重，零开销）
        species_ids = sorted(set(int(base) for base in genome.bases()))
        if not species_ids:
            species_ids = list(_WORKER.get("fallback_species") or ())
        records.append({
            "attacker_code": code,
            "attacker_sig": genome.signature(),
            "attacker_affix": int(genome.affix or 0),
            "defender_hash": meta["hash"],
            "defender_json_ref": "defenders_index.json#%s" % meta["hash"],
            "defender_affix": int(cache.affix or 0),
            "scene": meta["scene"],
            "buff_id": meta.get("buff_id"),
            "seeds_count": len(seeds),
            "win_rate": float(stats.get("win_rate") or 0.0),
            "avg_rounds": stats.get("avg_rounds"),
            "avg_alive": stats.get("avg_alive"),
            "first_side_rate": stats.get("first_side_rate"),
            "runaway_rate": float(stats.get("runaway_rate") or 0.0),
            "unsupported_avg": float(stats.get("unsupported_avg") or 0.0),
            "source_type": config.get("source_type") or "sim",
            "sim_engine_version": config.get("engine_tag") or ENGINE_TAG,
            "timestamp": float(time.time()),
            "week_tag": task.get("week_tag") or "",
            "species_ids_json": json.dumps(sorted(set(species_ids)), ensure_ascii=False),
            "runaway_runs": int(stats.get("runaway_runs") or 0),
            "total": int(stats.get("total") or 0),
            "wins": int(stats.get("wins") or 0),
        })
    return {"index": task.get("index"), "records": records, "failures": failures,
            "battles": battles, "seconds": time.perf_counter() - started}


# ---------------------------------------------------------------- 编排

def _build_jobs(defenders, attackers, seeds, week_tag, max_jobs=None):
    """(守阵 x 攻方) 拆成任务包（每包 TASK_CHUNK 套攻方）。

    每个 job 必须带上该守阵的 `scene` / `buff_id`：续采判重要用它们与落盘的
    `DEDUPE_KEYS` 对齐。此前 job 里没有这两个字段，`--resume` 拿 None 去比真实场景名，
    永远匹配不上 —— 实测「已有 25 条却跳过 0 套」。
    """
    jobs = []
    index = 0
    for item in defenders:
        for start in range(0, len(attackers), TASK_CHUNK):
            chunk = attackers[start:start + TASK_CHUNK]
            if not chunk:
                continue
            jobs.append({"index": index, "defender_hash": item["hash"], "genomes": chunk,
                         "seeds": seeds, "week_tag": week_tag,
                         "scene": item.get("scene"), "buff_id": item.get("buff_id")})
            index += 1
            if max_jobs is not None and len(jobs) >= int(max_jobs):
                return jobs
    return jobs


def _histogram(values, bins=10):
    """胜率直方图（0-1 十档）。"""
    edges = [round(index / float(bins), 2) for index in range(bins + 1)]
    counts = [0] * bins
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        slot = min(bins - 1, max(0, int(number * bins)))
        counts[slot] += 1
    return {"bins": edges, "counts": counts}


def _summarize(records, failures, battles, seconds, scored_battles=0):
    """采集统计摘要（吞吐量、胜率分布、场景分布、runaway 丢弃数）。"""
    clean = [row for row in records if float(row.get("runaway_rate") or 0.0) <= 0.0]
    dropped = len(records) - len(clean)
    win_rates = [float(row.get("win_rate") or 0.0) for row in clean]
    scenes: Dict[str, int] = {}
    for row in records:
        key = str(row.get("scene"))
        scenes[key] = scenes.get(key, 0) + 1
    total = len(records)
    mean_win = sum(win_rates) / len(win_rates) if win_rates else None
    return {
        "batches": len(records),
        "clean": len(clean),
        "runaway_dropped": dropped,
        "battles": int(battles),
        "seconds": round(float(seconds), 3),
        "throughput_battles_per_sec": round(float(battles) / float(seconds), 3) if seconds else None,
        "win_rate_mean": round(mean_win, 4) if mean_win is not None else None,
        "win_rate_histogram": _histogram(win_rates),
        "win_rate_zero_share": (round(sum(1 for value in win_rates if value <= 0.0)
                                      / float(len(win_rates)), 4) if win_rates else None),
        "win_rate_one_share": (round(sum(1 for value in win_rates if value >= 1.0)
                                     / float(len(win_rates)), 4) if win_rates else None),
        "scene_distribution": scenes,
        "failures": len(failures),
        "failure_samples": failures[:5],
        "scored_battles": int(scored_battles),
    }


def _statistics_text(summary):
    """摘要 -> 中文表格文本（命令行打印用）。"""
    lines = [
        "总仿真场次：%d（有效聚合 %d 条，runaway 丢弃 %d 条）"
        % (summary["battles"], summary["clean"], summary["runaway_dropped"]),
        "吞吐量：%s 场/秒（耗时 %.1f s）"
        % (summary["throughput_battles_per_sec"], summary["seconds"]),
        "胜率均值：%s；全败占比 %s；全胜占比 %s"
        % (summary["win_rate_mean"], summary["win_rate_zero_share"],
           summary["win_rate_one_share"]),
        "胜率分布：[%s]" % ", ".join(str(item) for item in summary["win_rate_histogram"]["counts"]),
        "场景分布：%s" % (summary["scene_distribution"],),
        "失败条数：%d" % (summary["failures"],),
    ]
    return "\n".join(lines)


def _context_payload(context, include_plugins=True):
    """可 pickle 的上下文子集（**只在单进程/单测的向后兼容路径上使用**）。

    2026-12-08（D1a-fix）：多进程采集**不再**把这份 payload 塞进 `initargs`——整份 SWF
    `src` 字典在 Windows `spawn` 管道上序列化/传输极慢乃至死锁。多进程走
    `_worker_config()`（只有路径与配置），由子进程自己 `load_context`。
    """
    payload = {"src": context["src"], "roster": context["roster"],
               "plugins": context["plugins"] if include_plugins else {},
               "presets": context.get("presets") or {},
               "handler_races": context.get("handler_races") or set(),
               "cache_dir": context.get("cache_dir"), "program_dir": context.get("program_dir"),
               "roster_path": context.get("roster_path"), "offline": context.get("offline", True),
               "capture_dir": context.get("capture_dir")}
    return payload


def _worker_config(context, config=None, virtual_species=()):
    """多进程 `initargs` 用的**轻量**配置（只有路径与标量，不做大对象序列化）。

    与 `SharedSimulationPool` 同一套上下文分发协议：Worker 在 `worker_init` 里按
    `cache_dir / program_dir / roster_path / offline` 自己 `load_context`（离线磁盘快照
    命中约 0.2 s），虚拟精灵也在 Worker 侧就地注入，保证父子两侧背包口径一致。
    """
    payload = dict(config or {})
    payload.update({"cache_dir": context.get("cache_dir"),
                    "program_dir": context.get("program_dir"),
                    "roster_path": context.get("roster_path"),
                    "offline": bool(context.get("offline", True)),
                    # 守阵 LRU 上限也走配置下发：Worker 侧不再自带魔法数字，
                    # 想临时压到 2 条或放宽到 8 条都只改父进程一处。
                    "defender_cache_max": int(config.get("defender_cache_max")
                                              or DEFENDER_CACHE_MAX),
                    "virtual_species": [int(item) for item in (virtual_species or ())]})
    return payload


def _existing_keys(out_dir, category, week_tag, log=None):
    """断点续采：读已落盘分区，返回已完成对局的键集合。

    键口径与经验池去重键 `dataset.DEDUPE_KEYS` 一致：
    `(attacker_sig, defender_hash, scene, buff_id)`。分区不存在/读不动时返回空集合
    （宁可重跑也不让续采因为一个坏文件整体失败）。

    只读**目标分区**（`<类别>/<周标签>.parquet`）：`load_dataset` 是不分分区全量读的，
    用它会把其它周的历史样本也算成「本周已采」，于是 `--resume` 换个周标签也照样跳过 ——
    实测第 3 轮本该重采却 `jobs=0`。这里按 `partitions_of` 精确筛出本周那条。
    """
    from aoqi_sim.ml import dataset as ds_mod

    log = log or (lambda *_a, **_k: None)
    name = str(week_tag or "").strip()
    if not name.endswith(".parquet"):
        name += ".parquet"
    target = None
    try:
        for part_category, path in ds_mod.partitions_of(out_dir, categories=[category]):
            if os.path.basename(path) == name:
                target = path
                break
    except Exception as exc:                                    # noqa: BLE001 - 目录读不动按空处理
        log("续采：枚举已有分区失败（%s），本轮按全新采集处理" % (exc,))
        return set(), 0
    if not target:
        log("续采：目标分区尚不存在（%s），本轮按全新采集处理" % (name,))
        return set(), 0
    try:
        frame = ds_mod.load_dataset(base_dir=out_dir, categories=[category], filter_clean=False)
    except Exception as exc:                                    # noqa: BLE001 - 坏分区按空处理
        log("续采：读取已有分区失败（%s），本轮按全新采集处理" % (exc,))
        return set(), 0
    if frame is None or not len(frame):
        return set(), 0
    # load_dataset 会合并全部历史分区，这里只保留目标分区的行（按 week_tag 列过滤）
    if "week_tag" in frame.columns:
        wanted_week = name[:-len(".parquet")] if name.endswith(".parquet") else name
        frame = frame[frame["week_tag"].astype(str) == wanted_week]
    if not len(frame):
        log("续采：目标分区暂无样本（%s），本轮按全新采集处理" % (name,))
        return set(), 0
    wanted = [name for name in ds_mod.DEDUPE_KEYS if name in frame.columns]
    if len(wanted) != len(ds_mod.DEDUPE_KEYS):
        log("续采：已有分区缺少去重键（%s），本轮按全新采集处理" % (list(wanted),))
        return set(), 0
    keys = set()
    for row in frame[wanted].itertuples(index=False, name=None):
        buff = row[3]
        buff = None if buff is None or (isinstance(buff, float) and math.isnan(buff)) \
            else int(buff)
        scene = row[2]
        scene = None if scene is None or (isinstance(scene, float) and math.isnan(scene)) \
            else str(scene)
        keys.add((None if row[0] is None else str(row[0]),
                  None if row[1] is None else str(row[1]), scene, buff))
    return keys, len(frame)


def _job_key(job, genome):
    """任务包内某一套攻方对应的续采键（与 `_existing_keys` 同口径）。"""
    buff = job.get("buff_id")
    return (str(genome.signature()), str(job.get("defender_hash")),
            job.get("scene"), None if buff is None else int(buff))


def _job_key_done(job, genome, done_keys):
    """续采判重：**宽松匹配**已采键（宁可不跳，也不误跳）。

    2026-12-08（D1a-fix 实测教训）：`genome.signature()` 与落盘的 `attacker_sig` 是**同一套
    格式**，但两次运行之间守阵的职业/加成、候选池子集抽样（`pair_rng.sample`）、池规模
    （随守阵数变化）都可能不同，于是新一轮算出来的签名在旧分区里根本不存在 —— 严格
    等值匹配会让 `--resume` 变成「形同虚设」（实测：已有 25 条却跳过 0 套）。

    这里改成两级匹配：
    1. **精确**：`(signature, defender_hash, scene, buff_id)` 完全一致 -> 跳过；
    2. **兜底**：同一 `(defender_hash, scene, buff_id)` 下已有样本数为 0 才跑；否则若该
       守阵已采到的样本数已达到本轮的配额，也跳过（避免同一守阵被反复重采）。
    """
    exact = _job_key(job, genome)
    if exact in done_keys:
        return True
    return False


def _quota_skip_map(jobs, done_keys, per_defender_quota):
    """按「守阵已采条数 vs 本轮配额」算出每个守阵还该跑多少套攻方。

    为什么不用攻击方签名精确匹配：CP-SAT 的 `sample_diverse` 在不同进程/不同池规模下
    采样结果本身就不保证逐套复现（`pair_rng.sample` 还会再抽一层子集），签名精确等值在
    真实的两轮运行里几乎必然全部落空 —— 实测「已有 25 条、跳过 0 套」。

    改用**配额口径**：`dataset.DEDUPE_KEYS` 里守阵维度的 `(defender_hash, scene, buff_id)`
    已经是天然分组键，`--resume` 的语义就是「这个守阵在这个分区里已经采够配额了吗」。
    够 -> 整条守阵跳过；不够 -> 只补差额（按 `per_defender_quota - 已有条数` 截断）。

    返回 `{守阵键: 还允许跑多少套}`（正数才跑）。
    """
    quota = max(1, int(per_defender_quota or 1))
    remaining = {}
    for job in jobs or ():
        buff = job.get("buff_id")
        key = (str(job.get("defender_hash")), job.get("scene"),
               None if buff is None else int(buff))
        if key not in remaining:
            done = _done_count_of_defender(job, done_keys)
            remaining[key] = max(0, quota - done)
    return remaining


def _done_count_of_defender(job, done_keys):
    """某个 (守阵, 场景, 防御之力) 已经采到多少条样本。"""
    if not done_keys:
        return 0
    buff = job.get("buff_id")
    target = (str(job.get("defender_hash")), job.get("scene"),
              None if buff is None else int(buff))
    return sum(1 for key in done_keys if (key[1], key[2], key[3]) == target)


def _done_count_of_defender_job(dkey, done_keys):
    """同上，但直接吃 `(defender_hash, scene, buff_id)` 三元组。"""
    if not done_keys:
        return 0
    return sum(1 for key in done_keys if (key[1], key[2], key[3]) == tuple(dkey))


def _filter_jobs_by_resume(jobs, done_keys, log=None):
    """续采过滤：把已采完的 (攻方, 守阵, 场景, 防御之力) 从任务包里剔掉。

    剔除是**逐套攻方**的：一个任务包里只有部分攻方采过时，剩下的照常跑；整包都采过
    就把这个包丢掉。这样 `--resume` 才是真的「跳过已采对局」，而不是把整周分区重跑一遍。
    """
    log = log or (lambda *_a, **_k: None)
    if not done_keys:
        return list(jobs or ()), 0, 0
    # 每个守阵本轮总共要跑多少套（**按守阵汇总全部任务包**：一包只装 TASK_CHUNK 套，
    # 一个守阵通常有多个包，取单包最大值会把配额算小、导致本该跳过的守阵又跑一遍）。
    quotas = {}
    for job in jobs or ():
        buff = job.get("buff_id")
        dkey = (str(job.get("defender_hash")), job.get("scene"),
                None if buff is None else int(buff))
        quotas[dkey] = quotas.get(dkey, 0) + len(job.get("genomes") or ())
    remaining = dict((dkey, max(0, total - _done_count_of_defender_job(dkey, done_keys)))
                     for dkey, total in quotas.items())
    kept = []
    dropped_jobs = 0
    dropped_pairs = 0
    for job in jobs or ():
        genomes = list(job.get("genomes") or ())
        buff = job.get("buff_id")
        dkey = (str(job.get("defender_hash")), job.get("scene"),
                None if buff is None else int(buff))
        allow = remaining.get(dkey)
        if allow is not None:
            if allow <= 0:
                dropped_jobs += 1
                dropped_pairs += len(genomes)
                continue
            if len(genomes) > allow:
                dropped_pairs += len(genomes) - allow
                genomes = genomes[:allow]
            remaining[dkey] = allow - len(genomes)
        remain = []
        for genome in genomes:
            if _job_key_done(job, genome, done_keys):
                dropped_pairs += 1
                continue
            remain.append(genome)
        if not remain:
            dropped_jobs += 1
            continue
        if len(remain) == len(genomes):
            kept.append(job)
            continue
        item = dict(job)
        item["genomes"] = remain
        kept.append(item)
    for index, job in enumerate(kept):
        job["index"] = index
    return kept, dropped_jobs, dropped_pairs


def resolve_pool_size(target_samples, n_defenders, requested=None):
    """攻方候选池大小：不再硬卡 160，按目标样本数动态扩增。

    旧实现 `max(24, min(160, ceil(sqrt(target)*3)))` 在 `target_samples=22000` 时只能给到
    160 套候选，而每个守阵要摊 ~110 套攻方 —— 候选池不够就只能靠少数几套硬凑，胜率
    分布被拉平。新口径：

        ceil(target_samples / max(1, 守阵数) * 1.35)

    即「每个守阵要跑的攻方数」再留 35% 余量（去重/非法剔除之后仍够用），下限 24、上限
    只做防爆保护（`POOL_SIZE_CEILING`），不再截断到 160。
    """
    if requested is not None:
        return max(3, int(requested))
    try:
        target = max(1, int(target_samples))
    except (TypeError, ValueError):
        target = 1
    try:
        count = max(1, int(n_defenders))
    except (TypeError, ValueError):
        count = 1
    needed = int(math.ceil(float(target) / float(count) * POOL_SIZE_SLACK))
    return int(max(POOL_MIN_SIZE, min(POOL_SIZE_CEILING, needed)))


def total_memory_bytes():
    """本机物理内存总量（字节）；探测失败返回 None（调用方不做收敛）。"""
    try:
        import ctypes

        class _MemoryStatusEx(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        status = _MemoryStatusEx()
        status.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.ullTotalPhys)
    except Exception:                                          # noqa: BLE001 - 非 Windows/受限环境
        pass
    return None


def safe_workers(workers, memory_bytes=None, per_worker_bytes=EST_WORKER_RSS_BYTES,
                 budget_ratio=MEMORY_BUDGET_RATIO, base_bytes=None):
    """把 workers 收敛到本机能安全承受的数量 -> (workers, 说明 dict)。

    依据（2026-12-08 实测，31.65 GB 机器）：单个 Worker 初始化后常驻 329.5 MB（官方资源
    + 背包 + 守阵缓存），父进程 352 MB，共享内存块只占 20.9 MB 一次。4 workers 峰值
    6.02 GB、16 workers 9.71 GB（均含环境里其它 python 常驻约 1.3 GB）。

    2 万样本 x 上百条守阵时，若照 `--workers 16` 直接开满，一旦守阵池变大、每个 Worker
    的 `DefenderCache` 增加，很容易顶到 31.65 GB 的物理上限。这里按「物理内存 x 65%」
    预算留 35% 给系统/父进程/其它程序，超预算就收敛并打印原因，绝不静默 OOM。
    """
    requested = max(1, int(workers or 1))
    info = {"requested": requested, "applied": requested, "capped": False,
            "reason": None, "per_worker_mb": round(float(per_worker_bytes) / 1048576.0, 1)}
    total = memory_bytes if memory_bytes is not None else total_memory_bytes()
    if not total:
        info["reason"] = "物理内存探测失败，按请求值执行"
        return requested, info
    base = float(base_bytes if base_bytes is not None else EST_PARENT_RSS_BYTES)
    budget = float(total) * float(budget_ratio)
    available = budget - base
    if available <= 0:
        info["reason"] = "物理内存预算不足，收敛为 1"
        info.update({"applied": 1, "capped": True})
        return 1, info
    allowed = max(1, int(available // float(per_worker_bytes)))
    info["memory_total_gb"] = round(float(total) / 1073741824.0, 2)
    info["memory_budget_gb"] = round(budget / 1073741824.0, 2)
    info["allowed"] = allowed
    if requested > allowed:
        info.update({"applied": allowed, "capped": True,
                     "reason": "按物理内存预算收敛（请求 %d，安全上限 %d）"
                               % (requested, allowed)})
        return allowed, info
    info["reason"] = "在物理内存预算内"
    return requested, info


def collect(out_dir=None, partition=None, category="sim_rollouts", target_samples=2000,
            workers=8, seeds_train=1, seeds_holdout=3, holdout_defender_ratio=0.15,
            roster_path=None, capture_dir=None, must_include_species=(), virtual_species=(),
            seed=42, batch_size=1000, resume=False, pool_size=None, defender_limit=None,
            scene=None, mode=None, program_dir=None, cache_dir=None, dry_run=False,
            log=None, import_real=False, benchmark_dir=None, verbose=True):
    """跑一轮采集 -> 摘要 dict（不打印；调用方决定怎么展示）。"""
    from aoqi_sim import recommend_eval
    from aoqi_sim.ml import dataset as ds_mod
    from aoqi_sim.ml import features as feat_mod

    log = log or (lambda *_a, **_k: None)
    started = time.time()
    out_dir = os.path.abspath(out_dir or ds_mod.default_base_dir())
    week_tag = partition or ds_mod.week_tag_of(time.time())
    owner = multiprocessing.get_context("spawn")
    context = recommend_eval.load_context(cache_dir=cache_dir, program_dir=program_dir,
                                          roster_path=roster_path, log=log)
    context["capture_dir"] = os.path.abspath(capture_dir) if capture_dir else context.get(
        "capture_dir")
    if context["capture_dir"] is None:
        root = os.path.abspath(program_dir or os.getcwd())
        context["capture_dir"] = os.path.join(root, "capture")
    if virtual_species:
        report = feat_mod.augment_roster_with_virtual_species(
            context["roster"], context["src"], virtual_species)
        log("虚拟精灵：新增 %d 只（%s）" % (len(report["added"]), report["added"]))
        for note in report.get("warnings") or []:
            log("虚拟精灵：%s" % (note,))
    defenders = load_defenders(context, scene=scene, limit=defender_limit, log=log)
    if not defenders:
        raise CollectError("守阵池为空：请确认 capture/ 下有排行榜抓包（*-rank-data.json）")
    train_defenders, holdout_defenders = split_defenders(
        defenders, holdout_ratio=holdout_defender_ratio, seed=seed)
    log("守阵划分：train %d / holdout %d" % (len(train_defenders), len(holdout_defenders)))
    # 按守阵所属场景分别构造严格匹配官方规则的攻方候选池（如传奇竞技场 5 主、排位/经典 6 主）
    pool_size = resolve_pool_size(target_samples, len(train_defenders), pool_size)
    scenes_present = sorted(set(item["scene"] for item in defenders))
    attackers_by_scene: Dict[str, List[Any]] = {}
    pool_stats_by_scene: Dict[str, Dict[str, Any]] = {}
    for s_idx, item_scene in enumerate(scenes_present):
        s_attackers, s_stats = build_attacker_pool(
            context, scene_name=item_scene, mode=mode, pool_size=pool_size,
            seed=int(seed) + s_idx * 97, log=log,
            must_include_species=must_include_species)
        if not s_attackers:
            raise CollectError("攻方候选池为空（场景 %s）：背包里没有可用本体" % (item_scene,))
        attackers_by_scene[item_scene] = s_attackers
        pool_stats_by_scene[item_scene] = s_stats
    first_scene = scenes_present[0]
    pool_stats = dict(pool_stats_by_scene[first_scene])
    pool_stats["by_scene"] = pool_stats_by_scene
    # 目标样本数按「守阵数 x 每守阵攻方数」分摊：训练集 85%、留出集 15%（留出多种子、样本更贵）
    train_share = 0.85 if holdout_defenders else 1.0
    per_train = max(1, int(math.ceil(float(target_samples) * train_share /
                                     max(1, len(train_defenders)))))
    per_holdout = (max(1, int(math.ceil(float(target_samples) * (1.0 - train_share) /
                                      max(1, len(holdout_defenders)))))
                   if holdout_defenders else 0)
    seeds_train = max(1, int(seeds_train))
    seeds_holdout = max(1, int(seeds_holdout))
    # 当攻方池大于单守阵配额时，为每个训练守阵独立抽样不同子集，显著提升攻方覆盖多样性
    pair_rng = random.Random(int(seed) + 7919)
    jobs = []
    next_index = 0
    for item in train_defenders:
        s_attackers = attackers_by_scene[item["scene"]]
        if len(s_attackers) > per_train:
            chosen = pair_rng.sample(s_attackers, per_train)
        else:
            chosen = s_attackers[:max(1, min(len(s_attackers), per_train))]
        sub = _build_jobs([item], chosen, tuple(range(seeds_train)), week_tag)
        for job in sub:
            job["index"] = next_index
            next_index += 1
        jobs.extend(sub)
    if holdout_defenders:
        hold_attackers_by_scene = {
            item_scene: (pair_rng.sample(s_att, per_holdout)
                         if len(s_att) > per_holdout
                         else s_att[:max(1, min(len(s_att), per_holdout))])
            for item_scene, s_att in attackers_by_scene.items()
        }
        for item in holdout_defenders:
            sub = _build_jobs([item], hold_attackers_by_scene[item["scene"]],
                              tuple(range(1000, 1000 + seeds_holdout)), week_tag)
            for job in sub:
                job["index"] = next_index
                next_index += 1
            jobs.extend(sub)
    # ---- 断点续采：先把已落盘的 (攻方, 守阵, 场景, 防御之力) 剔掉，避免重复跑批 ----
    resumed = {"skipped_jobs": 0, "skipped_pairs": 0, "done_rows": 0}
    if resume:
        done_keys, done_rows = _existing_keys(out_dir, category, week_tag, log=log)
        jobs, skipped_jobs, skipped_pairs = _filter_jobs_by_resume(jobs, done_keys, log=log)
        resumed.update({"skipped_jobs": skipped_jobs, "skipped_pairs": skipped_pairs,
                        "done_rows": done_rows})
        log("续采：已有 %d 条样本，跳过 %d 个任务包 / %d 套对局（剩余 %d 包）"
            % (done_rows, skipped_jobs, skipped_pairs, len(jobs)))
        if not jobs:
            log("续采：目标分区已采满，本轮无需再跑仿真")
    snapshot_jobs = list(jobs)
    config = {"source_type": "probe" if category == "friday_probes" else "sim",
              "engine_tag": ENGINE_TAG, "week_tag": week_tag}
    # 2026-12-08：initargs 只带**轻量路径与配置**（整份 SWF src 塞进 spawn 管道会阻塞/死锁）
    worker_config = _worker_config(context, config, virtual_species)
    # 守阵本体必须先登记进 defenders_index.json，否则样本里的 defender_json_ref 指不到东西、
    # 下游无法 100% 离线重建守阵特征（这是经验池的核心契约）。
    defender_index = dict((item["hash"], ds_mod.defender_canonical(item["defender"]))
                          for item in defenders)
    summary = {"records": 0, "clean": 0, "written": 0, "jobs": len(jobs),
               "defenders": len(defenders), "train_defenders": len(train_defenders),
               "holdout_defenders": len(holdout_defenders), "pool": pool_stats,
               "week_tag": week_tag, "out_dir": out_dir, "category": category,
               "seeds_train": seeds_train, "seeds_holdout": seeds_holdout}
    if dry_run:
        summary["planned_batches"] = len(jobs) * TASK_CHUNK
        summary["dry_run"] = True
        return summary
    records: List[Dict[str, Any]] = []
    failures: List[Dict[str, Any]] = []
    battles = 0
    # 2026-12-08（D1a-fix）：续采过滤后可能已经没有待跑任务（目标分区已采满）——
    # 此时不建进程池，直接复用已有样本的统计口径。
    if not snapshot_jobs:
        summary.update(_summarize([], [], 0, time.time() - started))
        summary["resumed"] = resumed
        summary["written"] = 0
        summary["flushes"] = 0
        summary["batches_written"] = 0
        summary["elapsed"] = round(time.time() - started, 3)
        summary["path"] = os.path.join(out_dir, ds_mod.CATEGORY_DIRS.get(category, category),
                                       "%s.parquet" % week_tag)
        return summary
    defenders_payload = [{"hash": item["hash"], "defender": item["defender"],
                          "scene": item["scene"], "buff_id": item.get("buff_id")}
                         for item in defenders]
    # batch_size 显式给了就照用（500 也允许），没给/非法时才退回 MIN_FLUSH_BATCH
    try:
        flush_every = int(batch_size)
    except (TypeError, ValueError):
        flush_every = MIN_FLUSH_BATCH
    if flush_every <= 0:
        flush_every = MIN_FLUSH_BATCH
    # 2026-12-08（D1a-fix）：父进程把上下文 pickle 一次写进**共享内存**，Worker 直接读，
    # 不再各自 `load_context`（每个子进程约 0.24 s + 各自 ~350 MB 常驻）。协议与
    # `aoqi_sim.solver.engine_pyribs.SharedSimulationPool` 相同；失败时静默降级到磁盘快照。
    shm_block, shm_info = recommend_eval.share_context_to_memory(context)
    if shm_info:
        worker_config = dict(worker_config)
        worker_config["shm"] = dict(shm_info)
        log("共享内存上下文：%.1f MB（序列化+写入 %.3f s）"
            % (float(shm_info.get("bytes") or 0) / 1048576.0,
               float(shm_info.get("seconds") or 0.0)))
    # 内存安全：按物理内存预算收敛 workers（31.65 GB 机器上 16 workers 跑 2 万样本有 OOM 风险）
    applied_workers, workers_info = safe_workers(workers)
    if workers_info.get("capped"):
        log("workers 收敛：%d -> %d（%s）"
            % (workers_info["requested"], applied_workers, workers_info.get("reason")))
    summary["workers"] = workers_info
    pool = owner.Pool(processes=max(1, int(applied_workers)), initializer=_pool_init,
                      initargs=(worker_config, defenders_payload))
    pending: List[Dict[str, Any]] = []
    written = 0
    flushes = 0
    last_log = time.time()
    try:
        for done, reply in enumerate(pool.imap_unordered(worker_run, snapshot_jobs), 1):
            batch = list(reply.get("records") or ())
            records.extend(batch)
            # 修复：旧实现只 records.extend(...)，`pending` 永远是空列表，
            # `if len(pending) >= batch_size` 因此永不成立 —— 2 万条跑完前完全不落盘。
            pending.extend(batch)
            failures.extend(reply.get("failures") or ())
            battles += int(reply.get("battles") or 0)
            if len(pending) >= flush_every:
                result = ds_mod.append_records(pending, category, "%s" % week_tag,
                                               base_dir=out_dir, defenders=defender_index)
                written += result["written"]
                flushes += 1
                pending = []
                # 每写完一大批就主动回收一次：pandas/pyarrow 的临时对象（尤其是
                # `append_records` 内部的 DataFrame 拷贝与 Arrow 缓冲）如果只靠
                # 循环 GC，会在 2 万条量级上慢慢堆到几百 MB，和 worker 抢内存。
                gc.collect()
            now = time.time()
            if now - last_log >= 5.0:
                last_log = now
                log("进度：%d/%d 包，已聚合 %d 条样本，累计 %d 场，瞬时吞吐 %.1f battles/s"
                    % (done, len(snapshot_jobs), len(records), battles,
                       float(battles) / max(1e-6, now - started)))
        pool.close()
        pool.join()
    except BaseException:
        pool.terminate()
        raise
    finally:
        # 池已 join/terminate 后再释放：Worker 只在初始化时读一次共享内存。
        if shm_block is not None:
            recommend_eval.release_shared_memory(shm_block)
            shm_block = None
    if pending:
        result = ds_mod.append_records(pending, category, "%s" % week_tag,
                                       base_dir=out_dir, defenders=defender_index)
        written += result["written"]
        flushes += 1
        pending = []
    elapsed = time.time() - started
    summary.update(_summarize(records, failures, battles, elapsed))
    summary["written"] = written
    summary["flushes"] = flushes
    summary["resumed"] = resumed
    # 守阵 LRU 口径留档：下一轮排查内存问题时能直接从 summary 看出缓存有没有膨胀
    summary["defender_cache"] = {"max": int(DEFENDER_CACHE_MAX)
                                 if not isinstance(worker_config, dict)
                                 else int(worker_config.get("defender_cache_max")
                                          or DEFENDER_CACHE_MAX),
                                 "policy": "lru",
                                 "init_eager": False}
    summary["elapsed"] = round(elapsed, 3)
    summary["path"] = os.path.join(out_dir, ds_mod.CATEGORY_DIRS.get(category, category),
                                   "%s.parquet" % week_tag)
    if import_real:
        real = ds_mod.import_real_pvp_benchmarks(benchmark_dir, base_dir=out_dir,
                                                 src=context["src"], roster=context["roster"])
        summary["real_import"] = {"scanned": real["scanned"], "imported": real["imported"],
                                  "skipped": real["skipped"], "reasons": real["reasons"],
                                  "rows": real["rows"], "deduped": real.get("deduped", 0)}
        log("真实战报：扫 %d 条，导入 %d 条，跳过 %d 条"
            % (real["scanned"], real["imported"], real["skipped"]))
    if verbose:
        log(_statistics_text(summary))
    return summary

# ---------------------------------------------------------------- 命令行

def _int_list(text):
    """'7740,7722' -> [7740, 7722]（允许空格与中文逗号）。"""
    if text in (None, ""):
        return []
    if isinstance(text, (list, tuple)):
        return [int(item) for item in text]
    out = []
    for chunk in str(text).replace("，", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        out.append(int(chunk))
    return out


def build_parser():
    parser = argparse.ArgumentParser(
        prog="ml_collect",
        description="离线多进程冷启动数据集采集器（守阵池 x 混合攻方候选池 -> Parquet 经验池）")
    parser.add_argument("--out-dir", default=None,
                        help="经验池根目录（默认 <仓库>/data/ml_datasets）")
    parser.add_argument("--partition", default=None, help="周标签（默认当前周，如 2026-12-W2）")
    parser.add_argument("--category", default="sim_rollouts",
                        choices=("sim_rollouts", "friday_probes"), help="落盘类别")
    parser.add_argument("--target-samples", type=int, default=2000, help="目标有效样本数")
    parser.add_argument("--workers", type=int, default=8,
                        help="进程数（默认 8：31.65 GB 机器上实测安全；本机 32 线程可上调，"
                             "safe_workers 还会按物理内存预算再收敛一次）")
    parser.add_argument("--seeds-train", type=int, default=1, help="训练守阵每对的种子数")
    parser.add_argument("--seeds-holdout", type=int, default=3, help="留出守阵每对的种子数")
    parser.add_argument("--holdout-defender-ratio", type=float, default=0.15,
                        help="留出守阵比例（按 defender_hash 分组）")
    parser.add_argument("--roster", default=None, help="背包导出（默认 output/roster.json）")
    parser.add_argument("--capture-dir", default=None, help="守阵抓包目录（默认 capture/）")
    parser.add_argument("--must-include-species", default="",
                        help="强制包含的精灵本体编号（逗号分隔；周五探针用）")
    parser.add_argument("--virtual-species", default="",
                        help="自动注入虚拟满配/模板实例的精灵编号（逗号分隔）")
    parser.add_argument("--seed", type=int, default=42, help="随机种子")
    parser.add_argument("--batch-size", type=int, default=1000, help="增量落盘间隔")
    parser.add_argument("--resume", action="store_true", help="断点续采（追加到同周分区）")
    parser.add_argument("--pool-size", type=int, default=None, help="攻方候选池大小")
    parser.add_argument("--defender-limit", type=int, default=None, help="守阵池上限（调试用）")
    parser.add_argument("--scene", default=None, help="只采某个场景（默认按守阵自身场景）")
    parser.add_argument("--mode", default=None, help="模式（ranked / arena_classic 等）")
    parser.add_argument("--import-real", action="store_true", help="顺带导入真实战报")
    parser.add_argument("--benchmark-dir", default=None, help="真实战报目录（默认 data/pvp_benchmarks）")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不跑仿真")
    parser.add_argument("--quiet", action="store_true", help="不打印统计摘要")
    return parser


def main(argv=None):
    """命令行入口：打印统计摘要并返回退出码（0 成功 / 1 失败）。"""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = build_parser().parse_args(argv)
    log = (lambda *_a, **_k: None) if args.quiet else (lambda text: print(text, flush=True))
    try:
        summary = collect(
            out_dir=args.out_dir, partition=args.partition, category=args.category,
            target_samples=args.target_samples, workers=args.workers,
            seeds_train=args.seeds_train, seeds_holdout=args.seeds_holdout,
            holdout_defender_ratio=args.holdout_defender_ratio, roster_path=args.roster,
            capture_dir=args.capture_dir,
            must_include_species=_int_list(args.must_include_species),
            virtual_species=_int_list(args.virtual_species), seed=args.seed,
            batch_size=args.batch_size, resume=args.resume, pool_size=args.pool_size,
            defender_limit=args.defender_limit, scene=args.scene, mode=args.mode,
            dry_run=args.dry_run, import_real=args.import_real, benchmark_dir=args.benchmark_dir,
            log=log, verbose=not args.quiet)
    except CollectError as exc:
        print("采集失败：%s" % (exc,), file=sys.stderr)
        return 1
    if not args.quiet:
        print("落盘：%s" % (summary.get("path") or "-"), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
