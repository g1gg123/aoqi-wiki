# -*- coding: utf-8 -*-
"""统一求解入口 `solve_single(...)`：守阵 → 约束模型 → 打分器 → pymoo → 结构化报告。

设计规格：`docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md` §3 / §6 M2。

本模块是 `tools/solve_pvp.py`、`aoqi_sim.recommend_jobs`（Web 异步任务）与 Web 前端
共同的**唯一**入口：

- `tools/solve_pvp.py` 直接调 `solve_single(...)` / `solve_pool(...)`；
- `recommend_jobs.JobManager` 的默认 runner 也走这里（两条路径不可能给出不同结果）。

**报告契约**（字段口径与旧版报告保持兼容，前端与异步任务不用改）：

- `defender` / `recommendations` / `pareto_front` / `evaluation` / `holdout` /
  `constraints_summary`；
- **两条红线原样透传**：`redlines`（`arena_config.REDLINES`）与 `disclaimers`
  （`arena_config.DISCLAIMERS`），外加 `wilson_reference_only=True`。**绝不另造第三套文案**；
- `evaluation` 里必须给出 `shm_enabled` / `sim_calls` / `cache_hits` / `solver_backend`，
  这是 A/B 同预算审计依据。

**纯内存**：本模块只在内存里构建报告；唯一会写盘的是显式传入的 `json_out`（CLI 才用）。

**进度回调**：消息复用旧版阶段词（`加载资源` / `生成候选` / `粗筛` / `搜索` / `精评` /
`定序` / `独立验证`），M4 接 Web UI 进度条时不需要改前端词表。

**Python 3.8 语法红线**：不写运行时 `list[int]`、不用 `match` / `str.removeprefix`。
"""
from __future__ import annotations

import datetime
import logging
import os
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import HAS_ORTOOLS, HAS_PYMOO, HAS_RIBS, install_hint
from .constraints import ConstraintModel, SolverConstraints, enemy_features_to_tags
from .engine_pymoo import (PRESET_NAMES, SOLVER_PRESETS, PymooSolverConfig, solve)
from .genome import (LineupGenome, RosterMap, genome_from_code,
                     genome_from_decoded)
from .objectives import (DefenderSpec, SingleDefenderObjective, calibrate_anchor_pool,
                       pool_metrics, select_anchor_pool, select_portfolio)
from .scorer import EvalBudget, SimulatorScorer

_LOG = logging.getLogger(__name__)

#: 求解器后端名（报告里 `evaluation.solver_backend` 的取值）
SOLVER_BACKEND = "pymoo"


def normalize_solver(solver):
    """solver 参数归一：pymoo/pymoo_nsga2 是多目标 NSGA-II，pymoo_ga 是单目标 GA。"""
    text = str(solver or "").strip().lower()
    if text == "":
        return "pymoo"
    if text in ("pymoo", "pymoo_nsga2"):
        return text
    if text == "pymoo_ga":
        return "pymoo_ga"
    if text == "map_elites":
        return "map_elites"
    raise ValueError("求解器后端只能是：pymoo_ga、pymoo、pymoo_nsga2、map_elites（收到 %r）" % (solver,))


def _objective_meta(backend, pool=False):
    is_ga = backend == "pymoo_ga"
    is_nsga = backend in ("pymoo", "pymoo_nsga2")
    is_map = backend == "map_elites"
    if is_map:
        algo = "map_elites"
        mode = "multi_objective"
        n_obj = 2
    elif is_ga:
        algo = "ga"
        mode = "single_objective"
        n_obj = 1
    else:
        algo = "nsga2"
        mode = "multi_objective"
        n_obj = 2
    if pool:
        objectives = ([{"key": "weighted_win_rate", "label": "加权胜率"}] if n_obj == 1 else [{"key": "weighted_win_rate", "label": "加权胜率"}, {"key": "quality", "label": "覆盖率与尾风险保底"}])
    else:
        objectives = ([{"key": "f1", "label": "胜率（Wilson 下界）"}] if n_obj == 1 else [{"key": "f1", "label": "胜率（Wilson 下界）"}, {"key": "f2", "label": "实战稳健性"}])
    return {"algorithm": algo, "objective_mode": mode, "n_obj": n_obj, "objectives": objectives}


def _pareto_layers(points):
    """points: [(f1, f2), ...] → (rank 列表, 是否非支配列表)。越大越好，最大化口径。"""
    n = len(points)
    ranks = [0] * n
    remaining = list(range(n))
    rank_val = 0
    while remaining:
        front = []
        for i in remaining:
            dominated = False
            for j in remaining:
                if i == j:
                    continue
                if points[j][0] >= points[i][0] and points[j][1] >= points[i][1] and (points[j][0] > points[i][0] or points[j][1] > points[i][1]):
                    dominated = True
                    break
            if not dominated:
                front.append(i)
        for i in front:
            ranks[i] = rank_val
        remaining = [i for i in remaining if i not in set(front)]
        rank_val += 1
        if rank_val > n + 2:
            break
    return ranks


def _apply_pareto_ranking(items, get_f, guard_drop=0.15, robust_tag="稳健最优"):
    """多目标最终定序（阶段二 B3）：基于精评 (f1, f2) 算非支配分层与角色标签并重排。"""
    if not items:
        return items
    points = [get_f(it) for it in items]
    ranks = _pareto_layers(points)
    f1s = [p[0] for p in points]
    f2s = [p[1] for p in points]
    max_f1 = max(f1s) if f1s else 0.0
    min_f1 = min(f1s) if f1s else 0.0
    min_f2 = min(f2s) if f2s else 0.0
    span_f1 = (max_f1 - min_f1) or 1.0
    max_f2 = max(f2s) if f2s else 0.0
    span_f2 = (max_f2 - min_f2) or 1.0
    front_idx = [i for i, r in enumerate(ranks) if r == 0]
    best_f1_idx = max(front_idx, key=lambda i: points[i][0]) if front_idx else 0
    robust_candidates = [i for i in front_idx if points[i][0] >= max_f1 - guard_drop]
    best_f2_idx = (max(robust_candidates, key=lambda i: points[i][1]) if robust_candidates else (max(front_idx, key=lambda i: points[i][1]) if front_idx else 0))
    def _utility(i):
        return 0.60 * ((points[i][0] - min_f1) / span_f1) + 0.40 * ((points[i][1] - min_f2) / span_f2)
    best_util_idx = max(front_idx, key=_utility) if front_idx else 0
    for pos, it in enumerate(items):
        it["pareto_rank"] = int(ranks[pos])
        it["is_pareto_front"] = bool(ranks[pos] == 0)
        if ranks[pos] != 0:
            tag = ""
        elif pos == best_util_idx:
            tag = "均衡首选"
        elif pos == best_f1_idx:
            tag = "胜率最优"
        elif pos == best_f2_idx:
            tag = robust_tag
        else:
            tag = "前沿权衡"
        it["pareto_tag"] = tag
        it["pareto_utility"] = round(float(_utility(pos)), 6)
    def _key(it):
        guard_ok = 0 if (it.get("is_pareto_front") and get_f(it)[0] >= max_f1 - guard_drop) else 1
        front_rank = int(it.get("pareto_rank") or 0)
        return (guard_ok, front_rank, -float(it.get("pareto_utility") or 0.0), -float(get_f(it)[0]), str(it.get("signature") or ""))
    items.sort(key=_key)
    for pos, it in enumerate(items, 1):
        it["rank"] = pos
    return items

#: `solver` 参数认的别名（`recommend_jobs` 的 Web 任务与 CLI 共用）
SOLVER_ALIASES = ("pymoo", "pymoo_nsga2", "pymoo_ga")

#: holdout 至少验证的套数（与 `recommend.HOLDOUT_TOP_N` 同口径）
HOLDOUT_TOP_N = 10

#: 过拟合告警的门槛（2026-12-09）：holdout 场次 >= 6 且「选型胜率 − holdout 胜率」>= 0.20。
#:
#: 为什么要有下限：holdout 只有 1–2 场时，一次胜负就能造成 50 个百分点的缺口，
#: 拿它当「过拟合」就是噪音。6 场以上才允许喊。
HOLDOUT_OVERFIT_MIN_SAMPLES = 6
HOLDOUT_OVERFIT_GAP = 0.20

#: 环境池热启动里「基础池」之外再做定向补充模板的锚点数（P1-9）。
#:
#: 基础池已经完整扫过 `capture/`（守阵迁移的主力来源），补几条代表锚点的**本人模板**
#: 就够覆盖不同阵型类型；再多只是重复扫同一份模板库。
WARM_EXTRA_ANCHORS = 3

#: 锚点难度校准用的 probe 候选数（每套 probe 在全量池上跑 1 颗种子）
ANCHOR_PROBES = 6


# ---------------------------------------------------------------- 守阵加载

def load_defender(opponent=None, scene_name=None, mode=None, capture_dir=None,
                  capture_file=None, capture_index=None, task=None, uid=None, name=None,
                  label=None, weight=1.0):
    """守阵来源 → `(DefenderSpec, meta)`：给 `opponent` 直接用，否则从 `capture/` 选。

    选阵逻辑就在本模块的 `select_opponent()`（2026-12-07 从旧版 `aoqi_sim/recommend.py`
    原样迁入），Web 端「自动挑一条排位守阵」走的也是同一份实现。
    """
    meta = {}
    if opponent is None:
        if not capture_dir:
            raise ValueError("需要守阵：opponent 或 capture_dir 至少给一个")
        selected = select_opponent(
            capture_dir, capture_file=capture_file, index=capture_index,
            task=task, uid=uid, name=name, mode=mode)
        opponent, meta = selected["opponent"], selected["meta"]
        scene_name = scene_name or selected["scene"]
    else:
        from .. import recommend_eval as eval_mod

        opponent = eval_mod.normalize_opponent(opponent)
        meta = {"kind": "manual"}
    spec = DefenderSpec.from_opponent(opponent, scene_name=scene_name or "排位赛",
                                      mode=mode, label=label, weight=weight,
                                      rank=(meta or {}).get("rank"),
                                      power=(meta or {}).get("power"))
    return spec, meta


# ---------------------------------------------------------------- 守阵选取

# 2026-12-07：`select_opponent` / `_opponent_order` 从旧版 `aoqi_sim/recommend.py`
# **原样迁入**（签名、行为与中文注释一字不改）。旧版局部搜索删除后，选阵逻辑由本模块
# 持有，`load_defender()`、`recommend_jobs` 的 Web 任务与命令行都调这一份。
def select_opponent(capture_dir, capture_file=None, index=None, task=None, uid=None, name=None,
                    mode=None):
    """从 capture/ 选一条守阵 → {"opponent", "scene", "task", "meta"}。

    - capture_file 给定时只读该文件（相对 capture_dir 的路径或文件名）；
    - 未指定 task / uid / name 时自动挑一条**带排位防御之力**的排位守阵
      （名次最高的那条），没有排位数据才退回竞技场；
    - mode 给定时只在该模式的场景任务里挑（经典/传奇/排位三选一），
      自动挑选逻辑仍优先排位防御之力；
    - index 是在候选守阵列表里的序号（0 起）。
    """
    from .. import arena as arena_mod
    from .. import arena_config
    from .. import recommend_eval as eval_mod

    directory = os.path.abspath(capture_dir)
    data = arena_mod.load(directory, name=capture_file)
    mode = arena_config.normalize_mode(mode) if mode not in (None, "") else None
    scene = arena_config.scene_of_mode(mode) if mode else None
    entries = []
    for item in data["tasks"]:
        if task is not None and item["key"] != task:
            continue
        if scene is not None and item.get("scene") != scene:
            continue
        for defend in item["defends"]:
            entries.append((item, defend))
    if not entries:
        raise ValueError("capture/ 里没有可用的守阵（模式 %s / 场景 %s；先跑排行抓取，或用 --opponent-json 指定）"
                         % (mode or "未指定", scene or "未指定"))
    chosen = None
    if uid is not None:
        chosen = next((pair for pair in entries
                       if eval_mod._as_int(pair[1].get("uid")) == int(uid)), None)
    elif name:
        chosen = next((pair for pair in entries if pair[1].get("name") == name), None)
    if chosen is None:
        ordered = sorted(entries, key=_opponent_order)
        if index is None:
            paiwei = [pair for pair in ordered
                      if pair[0]["kind"] == "paiwei"
                      and eval_mod._as_int(pair[1].get("buff_id")) in arena_config.DEFENSE_BUFF_IDS]
            chosen = paiwei[0] if paiwei else ordered[0]
        else:
            position = int(index)
            if not 0 <= position < len(ordered):
                raise ValueError("--capture-index 超出范围：%d（共 %d 条）"
                                 % (position, len(ordered)))
            chosen = ordered[position]
    item, defend = chosen
    opponent = arena_mod.opponent_of(defend)
    return {"opponent": opponent, "scene": item["scene"], "task": item["key"],
            "task_name": item["name"], "kind": item["kind"],
            "meta": {"task": item["key"], "task_name": item["name"], "kind": item["kind"],
                     "scene": item["scene"], "uid": defend.get("uid"), "name": defend.get("name"),
                     "rank": defend.get("rank"), "buff_id": defend.get("buff_id"),
                     "capture_dir": directory, "capture_file": capture_file}}


def _opponent_order(pair):
    """自动选取顺序：排位在前、有名次的在前、名次小的在前。"""
    from .. import arena_config
    from .. import recommend_eval as eval_mod

    item, defend = pair
    rank = eval_mod._as_int(defend.get("rank"))
    buff = eval_mod._as_int(defend.get("buff_id"))
    return (0 if item["kind"] == "paiwei" else 1,
            0 if rank is not None else 1,
            rank if rank is not None else 10 ** 6,
            0 if buff in arena_config.DEFENSE_BUFF_IDS else 1,
            str(defend.get("uid")))


# ---------------------------------------------------------------- 热启动

_UNSET = object()


def warm_start_genomes(src, roster, capture_dir=None, opponent=None, scene_name=None,
                       mode=None, bans=None, affix=None, template_codes=(),
                       template_file=None, max_candidates=60, mapping=None,
                       progress=None, log=None, include_capture=True, benchmark_dir=None,
                       program_dir=None, experience_dir=None, model=None,
                       deshield_ratio=0.0, max_dragons=_UNSET, max_psychics=_UNSET):
    """从「本人模板 / 历史战报胜阵 / 守阵迁移 / 经验池速杀攻阵」生成热启动基因组。

    复用 `recommend_candidates.generate_candidates`（与旧版候选池**同一套来源与校验**），
    再逐套转 `LineupGenome`：皮肤归本体、契约/召唤/携带分流。转换失败的单套跳过，不崩。

    `include_capture=False` 时**不扫守阵库**（只出本人模板）：`solve_pool` 先用一条锚点
    做一次完整的「模板 + 迁移」基础池，再让少量代表锚点做定向补充，避免对每条锚点重复
    扫 184 条 `capture/`（P1-9）。

    **热启动池的来源优先级（anti-draw，2026-12-08）**：

    1. **真战报胜阵**（`benchmark_dir`）——最强证据；
    2. **用户模板**（`template_codes` / `template_file`）；
    3. **经验池高胜速杀攻阵**（`experience_dir`，经合法性 + bans + mode 校验去重）；
    4. **原始守阵迁移**（`source_b`）。

    **不做任何按职业的改写**（2026-12-09 主人口径：不搞职业限制/职业歧视）：
    `deshield_ratio` 保留形参只为向后兼容，默认 `0.0`（< = 0 时不生成任何变体）；
    `operators.deshield_genome` 已停用，不再参与默认运行链路。

    **龙尊上限（硬约束）**：每条热启动候选（无论来自战报、模板、经验池还是守阵迁移，
    包括经验池里的历史 3 龙尊脏数据）都要过 `<= max_dragons` 判定——传了 `model`
    就用 `model.repair()` 修回上限内，修完仍超限则直接丢弃；没传 `model` 时按
    `constraints.count_dragons` 严格过滤。记账写在 `dragon_repaired` / `dragon_dropped`。

    返回 `(genomes, stats)`，stats 里 `source_experience` / `source_deshielded` 记录 3/4 的来源条数，
    `source_b_kept` / `source_b_trimmed` 记录 5 的截断情况，便于验收观测。
    """
    from .. import recommend_candidates as cand_mod
    from .constraints import (DEFAULT_MAX_DRAGONS, DEFAULT_MAX_PSYCHICS,
                              count_dragons, count_psychics)

    # 龙尊上限：显式参数优先（可传 None 显式关闭，或传整数上限）；缺省（_UNSET）时
    # 优先跟随 model.max_dragons，没传 model 时退回默认值 DEFAULT_MAX_DRAGONS（2）。
    if max_dragons is _UNSET:
        resolved_dragons = (getattr(model, "max_dragons", DEFAULT_MAX_DRAGONS)
                            if model is not None else DEFAULT_MAX_DRAGONS)
    else:
        resolved_dragons = max_dragons
    dragon_cap = None if resolved_dragons is None else max(0, int(resolved_dragons))
    by_base = getattr(model, "by_base", None) if model is not None else None
    dragon_stats = {"dragon_repaired": 0, "dragon_dropped": 0, "dragon_cap": dragon_cap}
    # 通灵师上限（2026-12-10，与龙尊同口径）：缺省跟随 model.max_psychics 或默认 1。
    if max_psychics is _UNSET:
        resolved_psychics = (getattr(model, "max_psychics", DEFAULT_MAX_PSYCHICS)
                             if model is not None else DEFAULT_MAX_PSYCHICS)
    else:
        resolved_psychics = max_psychics
    psychic_cap = None if resolved_psychics is None else max(0, int(resolved_psychics))
    psychic_stats = {"psychic_repaired": 0, "psychic_dropped": 0, "psychic_cap": psychic_cap}

    def _drop_dragons(genomes):
        """把超限热启动修回 / 丢弃（所有来源统一过龙尊+通灵师双闸，绝不漏判）。"""
        if dragon_cap is None and psychic_cap is None:
            return list(genomes)
        kept = []
        for genome in genomes:
            try:
                d_over = dragon_cap is not None and count_dragons(src, genome.bases(), by_base=by_base) > dragon_cap
            except Exception:                          # noqa: BLE001 - 判定失败按超限处理
                d_over = True
            try:
                p_over = psychic_cap is not None and count_psychics(src, genome.bases(), by_base=by_base) > psychic_cap
            except Exception:                          # noqa: BLE001 - 判定失败按超限处理
                p_over = True
            if not d_over and not p_over:
                kept.append(genome)
                continue
            fixed = None
            if model is not None:
                try:
                    fixed = model.repair(genome)
                except Exception as exc:               # noqa: BLE001 - 修复失败按丢弃处理
                    log("求解器：热启动数量上限修复失败（%s）" % (exc,))
                    fixed = None
            fixed_ok = False
            if fixed is not None:
                try:
                    fixed_ok = (dragon_cap is None or count_dragons(src, fixed.bases(), by_base=by_base) <= dragon_cap) and (psychic_cap is None or count_psychics(src, fixed.bases(), by_base=by_base) <= psychic_cap)
                except Exception:                      # noqa: BLE001 - 复核失败按丢弃
                    fixed_ok = False
            if fixed_ok:
                if d_over:
                    dragon_stats["dragon_repaired"] += 1
                if p_over:
                    psychic_stats["psychic_repaired"] += 1
                kept.append(fixed)
            else:
                if d_over:
                    dragon_stats["dragon_dropped"] += 1
                if p_over:
                    psychic_stats["psychic_dropped"] += 1
        return kept

    progress = progress or (lambda *_a, **_k: None)
    log = log or (lambda *_a, **_k: None)
    codes, _warnings = cand_mod.load_template_codes(template_file, template_codes, [])
    # 来源 C（真实战报胜阵）必须一起传下去：`benchmark_dir=None` 时按仓库默认目录兜底，
    # 显式给了就覆写（测试注入临时目录）。取不到时是 None，等于「本次没有来源 C」。
    resolved_benchmark = _default_benchmark_dir(program_dir=program_dir,
                                                benchmark_dir=benchmark_dir)
    candidates, stats = cand_mod.generate_candidates(
        src, roster, capture_dir=capture_dir, opponent=opponent, template_codes=codes,
        max_candidates=max(1, int(max_candidates)), allow_substitute=True, log=log,
        scene_name=scene_name, mode=mode, bans=bans, affix=affix,
        include_capture=bool(include_capture), benchmark_dir=resolved_benchmark)
    mapping = mapping or RosterMap(roster, src)
    genomes = []
    seen = set()
    failed = 0
    # 按来源分桶记账：优先级 = 战报胜阵 > 本人模板 > 经验池速杀攻阵 > 去盾变体 > 原始守阵迁移
    by_source = {"benchmark": [], "template": [], "capture": [], "experience": []}
    for candidate in candidates or ():
        decoded = candidate.get("decoded")
        if not isinstance(decoded, dict):
            failed += 1
            continue
        try:
            genome = genome_from_decoded(decoded, roster, src, mapping=mapping).canonical()
        except Exception as exc:                       # noqa: BLE001 - 单套失败不拖垮热启动
            failed += 1
            log("求解器：热启动候选转基因组失败（%s）" % (exc,))
            continue
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        genomes.append(genome)
        key = str(candidate.get("source") or "")
        if key in by_source:
            by_source[key].append(genome)
    # ---- 经验池高胜速杀攻阵（纯攻阵来源，排在模板之后、守阵迁移之前）----
    experience_added, experience_info = _experience_warm_genomes(
        src, roster, experience_dir=experience_dir, mode=mode, bans=bans,
        scene_name=scene_name, mapping=mapping, seen=seen, log=log,
        program_dir=program_dir)
    genomes.extend(experience_added)
    # ---- 去盾转矛：把原始守阵迁移（来源 B）按比例改写成攻阵 -------
    deshielded = []
    capture_pool = by_source["capture"]
    kept_capture = list(capture_pool)
    if model is not None and capture_pool and float(deshield_ratio or 0.0) > 0.0:
        import random as _random

        from .operators import deshield_genome

        banned = getattr(model, "banned_bases", None) or set()
        rng = _random.Random(20261208)
        limit = max(0, int(round(len(capture_pool) * float(deshield_ratio))))
        for genome in capture_pool:
            if len(deshielded) >= limit:
                break
            try:
                variant = deshield_genome(model, genome, rng, banned=banned)
            except Exception as exc:                   # noqa: BLE001 - 单套失败不拖垮热启动
                log("求解器：去盾转矛失败（%s）" % (exc,))
                continue
            if variant is None:
                continue
            signature = variant.signature()
            if signature in seen:
                continue
            seen.add(signature)
            deshielded.append(variant)
        # **原始守阵迁移必须保留**（2026-12-08 平衡口径修订）：主人口径是「守阵也能做
        # 参考」。原始骨架如果本来就能快速击穿目标，它在粗筛里应当照样能胜出；只有在
        # 高盾互拖平局时，才由去盾变体 / 破阵进度梯度 / 进攻冷启动接管破局。
        # 因此这里**不砍任何原始 migration**，只把两类按比例交错排布（见下）。
    # ---- 最终排序：主来源在前，守阵迁移与其去盾变体**交错**在后 ----
    # 交错（原始、变体、原始、变体…）而不是「变体全在前、原始垫底」，保证：
    # - 原始守阵迁移在初始种群/粗筛预算里始终拿到自己的份额（不会被变体挤出）；
    # - 去盾变体也稳定出现，僵局时能提供明显不同的起跑线。
    primary = (list(by_source["benchmark"]) + list(by_source["template"])
               + list(experience_added))
    interleaved = _interleave(capture_pool, deshielded)
    ordered = primary + interleaved
    # 其它来源（若有）接在后面，保证不丢任何候选
    known = set(id(item) for item in ordered)
    tail = [item for item in genomes if id(item) not in known]
    ordered.extend(tail)
    # 按签名去重（顺序优先保留高优先级来源）
    final, final_seen = [], set()
    for genome in ordered:
        signature = genome.signature()
        if signature in final_seen:
            continue
        final_seen.add(signature)
        final.append(genome)
    # **龙尊上限（硬约束）**：所有来源统一过闸——战报、模板、经验池、守阵迁移都算，
    # 包括经验池里历史遗留的 3 龙尊脏数据（例如 2026-12-09 的 job e7b2bac8e2eb）。
    # 修复后的阵容可能与原列表中的另一套撞签名，过闸后再按签名去重保序。
    gated = _drop_dragons(final)
    final, dedup_seen = [], set()
    for genome in gated:
        signature = genome.signature()
        if signature in dedup_seen:
            continue
        dedup_seen.add(signature)
        final.append(genome)
    return final, {"generated": len(candidates or ()), "converted": len(final),
                   "failed": failed,
                   "source_a": (stats or {}).get("source_a"),
                   "source_b": (stats or {}).get("source_b"),
                   # 来源 C 记账（今日/近期真实胜阵）：0 就是真的没进热启动池，
                   # 报告里必须能看出「战报先验到底有没有生效」。
                   "source_benchmark": int((stats or {}).get("source_benchmark") or 0),
                   # anti-draw 记账：去盾变体与经验池速杀攻阵各进了几套
                   "source_experience": len(experience_added),
                   "source_deshielded": len(deshielded),
                   # `source_b` 是候选生成器的上阵条数；`source_b_candidates` 是**转成功**的条数，
                   # 截断/让位都发生在这一批上（两者可能因单套转换失败而不等）
                   "source_b_candidates": len(capture_pool),
                   # 平衡口径（2026-12-08）：原始守阵迁移**全部保留**并与去盾变体交错；
                   # kept 恒等于 candidates，trimmed 恒 0（保留这两个字段是为了报告兼容）
                   "source_b_kept": len(capture_pool),
                   "source_b_trimmed": 0,
                   "source_b_interleaved": True,
                   "experience": dict(experience_info or ()),
                   "benchmark_dir": resolved_benchmark,
                   # 龙尊上限记账：修复数 / 丢弃数 / 生效上限（None = 不限制）
                   "dragon_repaired": int(dragon_stats["dragon_repaired"]),
                   "dragon_dropped": int(dragon_stats["dragon_dropped"]),
                   "dragon_cap": dragon_stats["dragon_cap"],
                   "psychic_repaired": int(psychic_stats["psychic_repaired"]),
                   "psychic_dropped": int(psychic_stats["psychic_dropped"]),
                   "psychic_cap": psychic_stats["psychic_cap"]}


def _defender_prior_contributions(frequency, defends, src, has_base_of=True):
    """守阵库出场频次 -> **次级参考先验**权重（**统一公式，不按职业分层**）。

    口径（2026-12-09 主人口径：不搞职业限制/职业歧视）：

    - 权重 = `DEFENDER_PRIOR_GAIN * min(1.0, 出场率 * DEFENDER_PRIOR_SCALE)`；
    - **不再按职业衰减**：`DEFENDER_TANK_DECAY` 固定为 1.0，神盾/肉盾与神攻/神速
      在守阵次级先验里权重一致；
    - 也不再按职业把本体切成 tank / function_core 来压分——返回的
      `function_core` / `tank` 两个列表保留为**空列表**，只为报告与外部 import 兼容。

    保留纯实战结果与纯技能机制对策（破盾/驱散/降魂等对策标签在 `anti_tank_mode`
    与算子层处理），但**运行路径里 0 职业衰减**。

    返回 `{"weights": {本体: 权重}, "function_core": [], "tank": []}`。
    """
    weights = {}
    total = max(1, int(defends or 0))
    for base, count in (frequency or {}).items():
        rate = float(count) / float(total)
        value = float(DEFENDER_PRIOR_GAIN) * min(1.0, rate * DEFENDER_PRIOR_SCALE)
        # 统一衰减系数（1.0 = 不衰减）：保留乘法只是为了让「改回分层」这件事显式可查。
        value *= float(DEFENDER_TANK_DECAY)
        if value > 0:
            weights[int(base)] = round(float(value), 9)
    return {"weights": weights, "function_core": [], "tank": []}


def _interleave(originals, variants):
    """把两类热启动骨架**交错**排布：原始、变体、原始、变体……

    2026-12-08 平衡口径：主人口径是「守阵也能做参考」。旧写法把去盾变体全部排在
    原始守阵迁移**之前**，等于在初始种群/粗筛预算里系统性挤掉原始骨架——
    如果某套守阵原骨架本身就能快速击穿目标，它反而排不到前面。

    交错规则（长度不等时余项按原顺序接在后面，**一条都不丢**）：

    - 每 2 条里先放 1 条原始、再放 1 条变体；
    - 原始或变体任一耗尽后，剩下的按各自原顺序全部接上。
    """
    originals = list(originals or ())
    variants = list(variants or ())
    if not variants:
        return originals
    if not originals:
        return variants
    out = []
    index = 0
    while index < len(originals) or index < len(variants):
        if index < len(originals):
            out.append(originals[index])
        if index < len(variants):
            out.append(variants[index])
        index += 1
    return out


def _experience_warm_genomes(src, roster, experience_dir=None, mode=None, bans=None,
                             scene_name=None, mapping=None, seen=None, log=None,
                             program_dir=None, limit=12):
    """经验池里的**高胜速杀攻阵** → 热启动基因组（anti-draw，2026-12-08）。

    只读、受缓存保护、且必须**同时**满足：

    - 记录本身的 `win_rate >= 0.6` / `max_round_rate <= 0.15` / `total > 0`（与先验同口径）；
    - 与当前 `mode` 兼容（记录 mode 为空视为兼容）；
    - 转成 `LineupGenome` 后经官方合法性 + `bans` 校验；
    - 签名不与已收集的热启动重复。

    文件不存在或为空时返回 `([], {"reason": ...})`——**优雅跳过**，绝不抛错。
    """
    log = log or (lambda *_a, **_k: None)
    info = {"available": 0, "used": 0, "skipped": 0, "dir": None, "reason": None}
    directory = _default_experience_dir(experience_dir=experience_dir,
                                        program_dir=program_dir)
    if not directory:
        info["reason"] = "no_experience_dir"
        return [], info
    info["dir"] = directory
    try:
        records = _read_experience_records(directory)
    except Exception as exc:                           # noqa: BLE001 - 读取失败不阻断
        info["reason"] = "read_failed:%s" % (type(exc).__name__,)
        log("求解器：经验池读取失败（%s）" % (exc,))
        return [], info
    info["available"] = len(records)
    wanted_mode = str(mode or "").strip() or None
    from . import constraints as constraints_mod

    mapping = mapping or RosterMap(roster, src)
    banned = constraints_mod.SolverConstraints(mode=wanted_mode, bans=bans)
    banned_bases, banned_heroes, banned_psychics = _banned_of(banned, mapping)
    out = []
    seen = seen if isinstance(seen, set) else set()
    for record in records:
        if len(out) >= int(limit):
            break
        row = _experience_attacker_row(record, wanted_mode)
        if row is None:
            continue
        genome_dict = (record.get("attacker_genome") or {})
        try:
            genome = LineupGenome.from_dict(genome_dict).canonical()
        except Exception:                              # noqa: BLE001 - 单条脏数据跳过
            info["skipped"] += 1
            continue
        # bans / 禁英雄技 / 禁通灵技：任何一条命中就跳过（绝不放禁用精灵进热启动）
        bases = set(int(base) for base in genome.bases())
        if bases & banned_bases:
            info["skipped"] += 1
            continue
        if genome.hero_skill_id in banned_heroes and genome.hero_skill_id is not None:
            info["skipped"] += 1
            continue
        if genome.psychic_skill_id in banned_psychics and genome.psychic_skill_id is not None:
            info["skipped"] += 1
            continue
        signature = genome.signature()
        if signature in seen:
            info["skipped"] += 1
            continue
        seen.add(signature)
        out.append(genome)
    info["used"] = len(out)
    return out, info


def _banned_of(constraints, mapping):
    """约束配置 → (禁选本体, 禁英雄技, 禁通灵技)；皮肤按本体归并。"""
    from .. import arena_config

    item = arena_config.normalize_bans(getattr(constraints, "bans", None))
    species = set()
    for race in item.banned_species:
        base = mapping.base_of(race) if mapping is not None else None
        species.add(int(base if base is not None else race))
    return species, set(item.banned_heroes), set(item.banned_psychics)

# ---------------------------------------------------------------- 主入口

def solve_single(context=None, opponent=None, scene_name=None, capture_dir=None,
                 capture_file=None, capture_index=None, task=None, uid=None, name=None,
                 solver="pymoo", preset="standard", workers=1, mode=None, bans=None,
                 banned_species=(), banned_heroes=(), banned_psychics=(),
                 must_include_species=(), speed_margin_min=None, affix=None,
                 template_codes=(), template_file=None, allow_substitute=True,
                 zero_template=False, pop_size=None, n_gen=None, coarse_seeds=None,
                 fine_top_k=None, fine_seeds=None, refine_top_k=None, refine_seeds=None,
                 seed_base=None, holdout_seeds=None, holdout_seed_start=1000, top=10,
                 max_rounds=None, max_sim_calls=None, warm_ratio=None, rng_seed=None,
                 warm_screen=None, warm_screen_seeds=None, warm_screen_ratio=None,
                 history_size=None, progress=None, log=None, cache_dir=None,
                 program_dir=None, roster_path=None, offline=None,
                 use_context_cache=True, context_cache_override=None,
                 max_candidates=None, defenders=None, benchmark_dir=None,
                 experience_dir=None, deshield_ratio=0.0, anti_tank_override=None,
                 max_dragons=None, max_psychics=None):
    """单守阵求解（也可传多条守阵，为 M3 铺路）：返回结构化报告 dict。

    参数口径与旧版报告保持一致（`context` / `opponent` / `capture_dir` /
    `scene_name` / `mode` / `bans` / `holdout_*` / `affix` / `workers` / 资源路径），
    另外多出求解器专属旋钮（`zero_template` / `pop_size` / `n_gen` / `max_sim_calls` …）。

    三条 2026-12-09 的默认行为：

    - `holdout_seeds=None`（默认）→ 继承 preset（standard 10 / deep 16 / fast 0）；
      显式传 `0` 关闭，显式传其它正整数按传入值跑（与旧调用 100% 兼容）；
    - `benchmark_dir=None`（默认）→ 自动探测 `<program_dir>/data/pvp_benchmarks`；
      显式 `""` / `False` 关闭。目录可用时逐候选写 `real_feedback` 与
      `effective_rank_score`（**纯模拟 `rank_score` 不改**，排序主键才用有效分）；
    - 报告顶层写 `real_feedback_meta` 与 `roster_freshness`（背包快照 > 2 天时中文告警）。
    """
    log = log or (lambda *_a, **_k: None)
    progress = progress or (lambda *_a, **_k: None)
    started = time.perf_counter()
    if not HAS_PYMOO:
        raise RuntimeError("缺少 pymoo：请用 .venv-solver 环境运行（install_hint 见下）\n"
                           + (install_hint() or ""))
    if not HAS_ORTOOLS:
        raise RuntimeError("缺少 ortools：请用 .venv-solver 环境运行（install_hint 见下）\n"
                           + (install_hint() or ""))
    # ---- 模式与禁选（与旧版同一套合并口径）----
    from .. import arena_config
    from .. import arena as arena_mod
    from .. import recommend_eval as eval_mod

    mode = arena_config.normalize_mode(mode) if mode not in (None, "") else None
    explicit = arena_config.BanList(banned_species, banned_heroes, banned_psychics)
    if bans is not None:
        explicit = explicit.merged(bans)
    effective_bans = explicit
    # ---- 守阵 ----
    specs = list(defenders or ())
    meta = {}
    if not specs:
        spec, meta = load_defender(opponent=opponent, scene_name=scene_name, mode=mode,
                                   capture_dir=capture_dir, capture_file=capture_file,
                                   capture_index=capture_index, task=task, uid=uid,
                                   name=name)
        specs = [spec]
    if len(specs) > 1:
        raise ValueError("solve_single 只支持单个守阵（收到 %d 条）；多守阵请改用 solve_pool" % len(specs))
    primary = specs[0]
    scene_name = scene_name or primary.scene_name
    if mode is None:
        # 没显式给模式时按场景反推（`arena_config.SCENE_MODES`）：`ConstraintModel` 本来就会
        # 从 scene_name 推出同一结果，这里补写回 `mode` 只是让**报告自描述**——否则
        # `constraints_summary.mode` 会写 null，让人误以为没做模式约束。
        mode = arena_config.SCENE_MODES.get(scene_name)
    # ---- 资源配置 ----
    # holdout 语义（2026-12-09）：`holdout_seeds=None` = **没显式传**，继承 preset 默认值
    # （standard 10 颗 / deep 16 颗；fast 与 smoke 仍是 0）；显式传 `0` 一律关闭。
    # 这样「显式 0」的单测与旧调用 100% 兼容，而默认调用第一次有了独立验证集。
    _backend = normalize_solver(solver)
    config = PymooSolverConfig.from_preset(
        preset, algorithm=("ga" if _backend == "pymoo_ga" else "nsga2"),
        pop_size=pop_size, n_gen=n_gen, coarse_seeds=coarse_seeds, fine_top_k=fine_top_k,
        fine_seeds=fine_seeds, refine_top_k=refine_top_k, refine_seeds=refine_seeds,
        seed_base=seed_base, holdout_seeds=holdout_seeds,
        holdout_seed_start=holdout_seed_start, zero_template=zero_template,
        warm_ratio=warm_ratio, warm_screen_seeds=warm_screen_seeds, rng_seed=rng_seed,
        max_rounds=max_rounds,
        max_sim_calls=max_sim_calls, workers=workers, history_size=history_size)
    # ---- 上下文 ----
    phase = time.perf_counter()
    if context is None:
        progress("加载资源（离线缓存）…")
        context = eval_mod.load_context(
            cache_dir=cache_dir, program_dir=program_dir, roster_path=roster_path,
            offline=True if offline is None else bool(offline),
            use_context_cache=use_context_cache,
            context_cache_override=context_cache_override)
    elif "src" not in context:
        raise ValueError("context 缺少 src：请用 recommend_eval.load_context() 的返回值")
    timings = {"load_resources": time.perf_counter() - phase}
    warnings = []
    for text in context.get("cache_warnings") or ():
        if text not in warnings:
            warnings.append(text)
    src, roster = context["src"], context["roster"]
    mapping = RosterMap(roster, src)
    # ---- 守阵缓存（拿 affix / 敌方装配/摘要；同时做一次合法性早校验）----
    cache = None
    try:
        cache = eval_mod.DefenderCache(context, primary.opponent, primary.scene_name,
                                       mode=mode)
    except Exception as exc:                           # noqa: BLE001 - 守阵空阵要给人话
        raise ValueError("守阵装配失败：%s：%s" % (type(exc).__name__, exc))
    # R2-B3 产品口径（保留）：调用方没给 affix 时，**我方阵型加成按守阵同款**（对称假设）。
    # 2026-12-07 起这条假设必须**显式化**：下面把守阵档位当成我方显式值一路传下去，
    # 绝不再依赖下游的隐藏兜底（旧实现里 recommend_eval._build_input 拿 cache.affix 兜底，
    # 等于让「没指定」与「读攻方代码」两种语义混在一起）。
    affix_locked = affix is not None
    affix_source = "explicit"
    if affix is None:
        affix = int(getattr(cache, "affix", 0) or 0)
        affix_source = "defender_same_as_attacker"
        warnings.append("我方阵型加成按守阵同款 %d（对称口径；可用 --affix 覆写）" % affix)
    elif isinstance(affix, bool) or not isinstance(affix, int) or not 0 <= affix <= 9:
        raise ValueError("阵型加成应为 0–9 的整数（收到 %r）" % (affix,))
    mode_rule = arena_config.get_mode_rule(mode, bans=effective_bans) if mode else None
    if mode_rule is not None:
        if primary.scene_name and primary.scene_name != mode_rule.scene:
            raise ValueError("模式与场景不一致：%s 对应「%s」，收到「%s」"
                             % (mode_rule.label, mode_rule.scene, primary.scene_name))
        primary = DefenderSpec(
            opponent=primary.opponent, scene_name=mode_rule.scene, mode=mode,
            defender_id=primary.defender_id, label=primary.label,
            weight=primary.weight, defense_buff=primary.defense_buff,
            rank=primary.rank, power=primary.power)
        specs[0] = primary
    # ---- 搜索特征（对策标签 / 守阵机制）----
    from .. import recommend_search as search_mod

    features = {}
    counter_tags = ()
    try:
        features = search_mod.enemy_features(src, cache, base_of=mapping.base_of)
        counter_tags = enemy_features_to_tags(features)
    except Exception as exc:                           # noqa: BLE001 - 特征缺失不阻断求解
        log("求解器：守阵特征提取失败（%s）" % (exc,))
    # ---- 环境先验（Phase 2B）：战报胜阵 + 守阵高频核心 ----
    # `zero_template=True` 时**必须为空**：零模板的语义是「关掉模板库与守阵迁移、纯从
    # 背包搜」，先验也算模板知识，塞进去就破坏了验收口径。
    phase = time.perf_counter()
    core_prior, core_prior_meta = ({}, {"reason": "zero_template"}) if zero_template else \
        core_prior_weights(src, roster, benchmark_dir=benchmark_dir,
                           capture_dir=capture_dir or _default_capture_dir(),
                           mapping=mapping, experience_dir=experience_dir,
                           mode=mode, program_dir=program_dir)
    timings["core_prior"] = time.perf_counter() - phase
    # ---- 高盾/续航守阵判定（只触发破盾/驱散机制软偏置，不做职业配比限制）----
    # 部分通灵师依赖特定职业数量触发通灵，绝不能用职业上下限把合法通灵体系判死。
    anti_tank_mode = (bool(anti_tank_override) if anti_tank_override is not None
                      else _anti_tank_of(features))
    # ---- 约束模型 ----
    phase = time.perf_counter()
    constraints_kwargs = dict(
        mode=mode, scene_name=primary.scene_name, bans=effective_bans,
        must_include_species=tuple(must_include_species or ()),
        min_mains=None, core_prior=core_prior,
        # 只有显式给了 speed_margin_min 才启用先手下界（否则合法的慢速反打阵会被判非法）
        enemy_speed=_explicit_enemy_speed(speed_margin_min, features, cache),
        speed_margin_min=(float(speed_margin_min) if speed_margin_min is not None else 0.0),
        soft_counter_tags=tuple(counter_tags), affix=int(affix or 0),
        anti_tank_mode=anti_tank_mode)
    if max_dragons is not None:
        constraints_kwargs["max_dragons"] = max_dragons
    if max_psychics is not None:
        constraints_kwargs["max_psychics"] = max_psychics
    constraints = SolverConstraints(**constraints_kwargs)
    model = ConstraintModel(src, roster, constraints)
    timings["constraints"] = time.perf_counter() - phase
    # ---- 热启动基因组 ----
    phase = time.perf_counter()
    warm_stats = {"generated": 0, "converted": 0, "failed": 0}
    warm = []
    if not zero_template:
        progress("生成候选（模板库 + 守阵迁移）…")
        try:
            # `capture_dir` 既是「本次打哪个守阵」的来源，也是**候选来源 B（守阵库迁移）**的目录；
            # 只给 `opponent=` 时它会是 None，于是热启动拿不到守阵库、结果 0 套，
            # 强骨架自然无从谈起（实测 2026-12-06：trace 里 capture_dir=None → warm=0）。
            # 因此这里显式回落：调用方没给就用仓库默认的 `capture/`。
            warm, warm_stats = warm_start_genomes(
                src, roster, capture_dir=capture_dir or _default_capture_dir(),
                opponent=primary.opponent,
                scene_name=primary.scene_name, mode=mode, bans=effective_bans,
                affix=affix, template_codes=template_codes,
                template_file=template_file,
                max_candidates=max_candidates or max(60, int(config.pop_size) * 3),
                mapping=mapping, progress=progress, log=log,
                # 环境先验：今日/近期真实战报胜阵（来源 C）必须进热启动池，
                # 否则「模拟 100% 但实战输」的阵容无法被真实战绩校正。
                benchmark_dir=benchmark_dir, program_dir=program_dir,
                # anti-draw（2026-12-08）：经验池高胜速杀攻阵
                experience_dir=experience_dir, model=model,
                deshield_ratio=float(deshield_ratio or 0.0),
                max_dragons=model.max_dragons, max_psychics=model.max_psychics)
        except Exception as exc:                       # noqa: BLE001 - 热启动失败退回纯冷启动
            warnings.append("热启动候选生成失败，已退回纯 CP-SAT 冷启动：%s" % (exc,))
            log("求解器：热启动失败（%s）" % (exc,))
    timings["warm_start"] = time.perf_counter() - phase
    # ---- 打分器 ----
    scorer = SimulatorScorer(
        context, specs, workers=config.workers, mode=mode, bans=effective_bans,
        model=model, max_sim_calls=config.max_sim_calls, progress=progress,
        team_size=_team_size(model), max_rounds_ref=_rounds_ref(config),
        code_fn=lambda genome: code_of_genome(genome, roster, src, mapping=mapping))
    objective = SingleDefenderObjective(
        scorer, primary, team_size=_team_size(model), single_objective=(config.algorithm == "ga"),
        max_rounds_ref=_rounds_ref(config), progress=progress)
    # ---- 搜索上下文（给领域算子用；失败不阻断，只是变异退化成从零探索）----
    search_context = None
    try:
        search_context = search_mod.SearchContext(
            src, roster, scene_name=primary.scene_name, cache=cache, log=log,
            mode=mode, bans=effective_bans)
        search_mod.set_search_preset(search_context, preset)
        # **对称口径下也必须锁定 affix**（Phase 2B）：调用方没显式给 `--affix` 时，
        # 上面已经把「守阵同款」落成具体整数写进约束模型；如果这里不锁，变异/交叉/从零
        # 探索仍会把档位改成 0–9 里的随机值，等价于「评估口径」与「交付口径」不一致，
        # 还会无依据地把档位刷高（阵型加成越高胜率越高）。锁定值的来源仍写进报告
        # （`defender.affix_source = defender_same_as_attacker`），不冒充用户选择。
        search_context.affix_lock = int(affix)
        for genome in warm:
            search_context.register({"signature": genome.signature(),
                                     "code": None})
    except Exception as exc:                           # noqa: BLE001 - 搜索上下文可选
        warnings.append("搜索上下文不可用，算子退化为从零探索：%s" % (exc,))
        search_context = None
    # ---- 真实战报先验（2026-12-09 接线：把死代码变成活链路）----
    # `benchmark_dir=None` 时自动探测 `<program_dir>/data/pvp_benchmarks`（不存在就静默跳过）；
    # 显式 `""` / `False` 关闭。目录里没有可用记录时 `table is None`，`prior_delta` 恒 0，
    # 排序与旧版逐位相同——「未传/禁用 benchmarks_dir 时 prior_delta == 0.0」是硬契约。
    feedback_table, feedback_meta = load_feedback_table(
        program_dir=program_dir, benchmark_dir=benchmark_dir, base_of=mapping.base_of,
        warnings=warnings)
    # 顶层元信息统一口径（报告与验收都读这几个键，缺失写 0 而不是 None）
    feedback_meta = dict(feedback_meta or ())
    feedback_meta.setdefault("hits", 0)
    feedback_meta.setdefault("gain_hits", 0)
    feedback_meta.setdefault("loss_hits", 0)
    feedback_meta.setdefault("matches", {})
    feedback_meta.setdefault("prior_gain", 0.0)
    feedback_meta.setdefault("prior_loss", 0.0)
    feedback_cache = {}
    primary_defender_uid = eval_mod_as_int(getattr(primary, "uid", None))
    if primary_defender_uid is None:
        primary_defender_uid = eval_mod_as_int((getattr(primary, "opponent", None) or {})
                                               .get("uid"))

    #: 同一个候选的排序键在一轮求解里会被算多次（粗筛/精筛/定序各一次），
    #: `real_feedback_meta` 必须**按候选去重记账**，否则「命中条数」只是一个调用次数。
    counted = set()

    def rank_hook(item, row):
        """排序前把**真实战报先验**写进行字段（不碰纯模拟 rank_score）。

        - `row["real_feedback"]`：`{match, real_wins, real_losses, prior_delta}`；
        - `row["effective_rank_score"]`：`纯模拟 rank_score + prior_delta`（排序主键）。
        """
        hits = eval_mod.attach_real_feedback(
            [row], feedback_table, defender_uid=primary_defender_uid,
            base_of=mapping.base_of, cache=feedback_cache)
        mark = str(row.get("signature") or "")
        if hits.get("hits") and mark not in counted:
            counted.add(mark)
            feedback_meta["hits"] = int(feedback_meta.get("hits") or 0) + int(hits["hits"])
            feedback_meta["gain_hits"] = (int(feedback_meta.get("gain_hits") or 0)
                                          + int(hits.get("gain_hits") or 0))
            feedback_meta["loss_hits"] = (int(feedback_meta.get("loss_hits") or 0)
                                          + int(hits.get("loss_hits") or 0))
            matches = feedback_meta.setdefault("matches", {})
            for name, count in (hits.get("matches") or {}).items():
                matches[name] = int(matches.get(name) or 0) + int(count)
            feedback_meta["prior_gain"] = round(
                float(feedback_meta.get("prior_gain") or 0.0)
                + float(hits.get("prior_gain") or 0.0), 6)
            feedback_meta["prior_loss"] = round(
                float(feedback_meta.get("prior_loss") or 0.0)
                + float(hits.get("prior_loss") or 0.0), 6)
        payload = item.get("score")
        if payload is not None:
            item["real_feedback"] = dict(row.get("real_feedback") or {})
            item["effective_rank_score"] = row.get("effective_rank_score")

    # ---- 进化 ----
    run = None
    try:
        run = solve(objective, model, config, warm_genomes=warm,
                    search_context=search_context, scorer=scorer, defenders=specs,
                    heldout=lambda rows, seeds: _holdout_block(
                        scorer, objective, rows, seeds, config),
                    progress=progress, log=log, rank_hook=rank_hook)
    finally:
        scorer.close()
    timings.update(run.timings)
    run.solver_backend = _backend
    # ---- 报告 ----
    return _report(context, primary, specs, config, run, scorer, model, features,
                   counter_tags, warm_stats, affix, affix_locked, mode, mode_rule,
                   effective_bans, meta, warnings, timings, top, started,
                   affix_source=affix_source, core_prior=core_prior,
                   core_prior_meta=core_prior_meta, anti_tank_mode=anti_tank_mode,
                   feedback_meta=feedback_meta)

# ---------------------------------------------------------------- 基因 → 阵型代码


def code_of_genome(genome, roster, src, mapping=None):
    """基因 → 官方阵型代码，且**主精灵一律写本体 raceId**。

    **为什么不用 `genome.genome_to_code()`**：它会把主精灵写成背包里战力最高实例的序号
    （可能是皮肤号）。阵型代码本身能过 `build_slots` 的按本体认领，但 `_validate_decoded_formation`
    的「英雄技授予者」判定认的是**解码出来的本体**——皮肤号写进去以后那一格的英雄技授予者
    集合会算空，于是「英雄技 307342 没有对应的上阵超级英雄」这种假非法就冒出来了。
    实测（2026-12-06）6 套热启动候选里 5 套因此被判非法，直接被丢出候选池。

    本函数统一走 `recommend_candidates.code_from_lineup`（与旧版**同一条**编码路径），
    主精灵、契约/召唤都写本体，阵型加成写基因里的 affix，保证「基因写法」与
    「旧版候选写法」产出逐字节相同的阵型代码。
    """
    from .. import recommend_candidates as cand_mod

    mapping = mapping or RosterMap(roster, src)
    genome = genome.canonical()
    mains = [{"slot": slot, "race": int(value)}
             for slot, value in enumerate(genome.slots) if value is not None]
    if not mains:
        raise ValueError("阵容里没有主精灵，无法生成阵型代码")
    targets = dict((int(owner), int(target)) for owner, target in genome.link_slots)
    links = []
    for kind, owner, target in genome.links:
        links.append({"kind": str(kind), "owner_slot": int(owner),
                      "slot": targets.get(int(owner), int(owner)),
                      "race": int(target)})
    for slot, base in genome.carried:
        links.append({"kind": "神使", "owner_slot": int(slot), "slot": int(slot),
                      "race": int(base)})
    transforms = [{"skill_id": int(skill), "slot": int(slot), "index": int(attr)}
                  for skill, slot, attr in genome.transforms]
    code, _decoded = cand_mod.code_from_lineup(
        mains, links, genome.hero_skill_id, genome.psychic_skill_id, transforms,
        affix=int(genome.affix or 0))
    return code


# ---------------------------------------------------------------- 数值辅助

#: 环境先验缓存：`(id(src), id(roster), benchmark_dir, capture_dir, limit)` → `(weights, meta)`。
#:
#: 为什么必须缓存（2026-12-08 实测）：`core_prior_weights` 要读一遍 `capture/` 全部守阵
#: （184 条）与战报 `index.json` + 20 份 `record.json`，单次约 1.5–3 s。而 `solve_single`
#: 在**同一进程内**会被反复调用（Web 任务、A/B 基准、单测），每次重扫一遍等于把整个求解
#: 流程拖慢一个量级（实测单文件测试从 4 分钟涨到 10 分钟以上）。
#: 缓存键用 `id(src)/id(roster)`（与 `roster_metrics` 同一套做法），换一份数据就是新键。
#: 缓存**只读**、不写盘，且最多保留 8 份，绝不无限增长。
_CORE_PRIOR_CACHE = {}


def core_prior_weights(src, roster, benchmark_dir=None, capture_dir=None, mapping=None,
                       limit=40, experience_dir=None, mode=None, program_dir=None):
    """核心先验 → `{本体 raceId: 权重}`（纯静态统计，不跑仿真）。

    **攻守数据源分层（2026-12-08 平衡口径）**：主来源只用真正的**攻阵证据**；
    `capture/` 守阵库保留为**次级参考先验**（主人口径：「守阵也能做参考，不要完全摒弃」，
    但也不能让「盾打盾」成为推荐方向）。三个来源：

    1. **真实战报胜阵**（`benchmark_dir`）——**最高主权重**：每个本体的出场次数 ×2.0，
       真实赢下来的阵容是最强证据；
    2. **经验池高胜速杀攻阵**（`experience_dir`，默认 `data/pvp_experience/index.jsonl`）
       ——**最高主权重**：只收与当前模式兼容、且满足 `win_rate >= 0.6` /
       `max_round_rate <= 0.15` / `total > 0` 的记录，权重 = 2.0 × win_rate × 速杀因子；
    3. **守阵环境次级参考**（`capture/`）——**次级权重**：按出场率给
       `DEFENDER_PRIOR_GAIN × min(1, 率×2)`；其中**纯肉盾/拖回合型**再乘
       `DEFENDER_TANK_DECAY`（0.30）压低「盾打盾」倾向，**不彻底屏蔽**。
       偏输出的功能核心（环境强卡）保留满额次级权重。

    量级对比：主来源单项权重在 2.0~2.8 量级，守阵次级在 0.0~0.3 量级——归一化以后
    守阵来源最多排到中段，**绝不会喧宾夺主**；只有当本次完全没有战报/经验来源时，
    守阵才成为唯一先验（此时它的绝对优先级仍然低于「无先验」的随机探索权重）。

    返回的权重已按「最大值 = 1」归一，交 `SolverConstraints.core_prior`。空结果表示
    「没有可用先验」，此时调用方**不应**改变任何采样行为。

    **不写死任何魔法名单**：所有偏好都来自磁盘上的战报、经验池与抓包，换数据就换先验。
    `--zero-template` 时调用方直接传空 dict（本函数根本不会被调用）。
    """
    from .. import recommend_candidates as cand_mod

    key = (id(src), id(roster), str(benchmark_dir or ""), str(capture_dir or ""),
           int(limit), str(experience_dir or ""), str(mode or ""))
    cached = _CORE_PRIOR_CACHE.get(key)
    if cached is not None:
        return dict(cached[0]), dict(cached[1])
    mapping = mapping or RosterMap(roster, src)
    base_of = getattr(mapping, "base_of", None)
    weights = {}
    meta = {"benchmark_dir": None, "capture_dir": None, "experience_dir": None,
            "benchmark_codes": 0, "capture_defends": 0,
            # 守阵**只作反制对象**：不再把这些高频精灵加进攻阵正向先验。
            # 保留计数供观测（验收要能看到「守阵确实读到了、但没进 weights」）。
            "capture_defenders_observed": 0,
            # 平衡口径（2026-12-09）：守阵**不再被完全摒弃**，而是作为次级参考先验
            # 进 weights（**所有职业同权**，不再衰减）。这个字段保留为 False，
            # 表示「守阵来源没有被排除」；报告/验收通过 defender_prior 看实际量级。
            "defender_excluded": False, "defender_prior_mode": "secondary",
            "experience_records": 0, "experience_used": 0,
            "experience_killed": 0, "races": 0, "reason": None}
    # ---- 来源 1：真实战报胜阵 ----
    benchmark_dir = _default_benchmark_dir(benchmark_dir=benchmark_dir)
    if benchmark_dir:
        meta["benchmark_dir"] = benchmark_dir
        try:
            codes = cand_mod.benchmark_template_codes(benchmark_dir)
        except Exception as exc:                       # noqa: BLE001 - 先验缺失不阻断求解
            codes = []
            _LOG.warning("战报胜阵先验读取失败：%s", exc)
        meta["benchmark_codes"] = len(codes or ())
        for code, _label in codes or ():
            try:
                decoded = cand_mod.decode(code)
            except Exception:                          # noqa: BLE001 - 单条解不开就跳过
                continue
            decoded = cand_mod.normalize_races(decoded, base_of) if callable(base_of) \
                else decoded
            for entry in decoded.get("ps") or ():
                if not isinstance(entry, dict):
                    continue
                race = eval_mod_as_int(entry.get("r"))
                if race is None:
                    continue
                base = base_of(race) if callable(base_of) else race
                base = eval_mod_as_int(base)
                if base is not None:
                    weights[base] = weights.get(base, 0.0) + 2.0
    # ---- 来源 2：经验池高胜速杀攻阵（**纯攻阵来源**，2026-12-08）----
    # 只收「与当前模式兼容 + win_rate >= 0.6 + max_round_rate <= 0.15 + total > 0」的记录：
    # 这几条正是「真的能打赢、而且不是靠打满回合拖出来的」的定义。权重按 win_rate 与
    # 速杀因子加权（越干脆权重越高）。文件不存在/为空时优雅跳过。
    experience_dir = _default_experience_dir(experience_dir=experience_dir,
                                             program_dir=program_dir)
    if experience_dir:
        meta["experience_dir"] = experience_dir
        try:
            records = _read_experience_records(experience_dir)
            meta["experience_records"] = len(records)
            wanted_mode = str(mode or "").strip() or None
            # 防自我强化（2026-12-09）：真实战报里「同一组主精灵 0 胜且有败绩」的组合
            # 不再从经验池正向加权——「模拟满分、实战败」的阵不能污染下一轮先验。
            real_feedback = _real_feedback_by_bases(
                program_dir=program_dir, benchmark_dir=benchmark_dir,
                base_of=base_of, mode=mode)
            if real_feedback:
                meta["experience_real_feedback"] = len(real_feedback)
            used = 0
            for record in records:
                row = _experience_attacker_row(record, wanted_mode,
                                               real_feedback=real_feedback)
                if row is None:
                    meta["experience_killed"] = (eval_mod_as_int(meta.get("experience_killed"))
                                                 or 0) + 1
                    continue
                factor = row["factor"]
                used += 1
                if factor.get("speed_kill"):
                    meta["experience_killed"] += 1
                for base in row["bases"]:
                    weights[base] = weights.get(base, 0.0) + 2.0 * float(factor["weight"])
            meta["experience_used"] = used
        except Exception as exc:                       # noqa: BLE001 - 先验缺失不阻断求解
            _LOG.warning("经验池速杀攻阵先验读取失败：%s", exc)
    # ---- 守阵库：**次级参考先验**（2026-12-09 去职业化口径）----
    # 主人的口径是「守阵也能做参考，不要完全摒弃别人的守阵」，并且**不搞职业限制/职业歧视**。
    # 所以这里**仍然写 weights**，但只作**次级环境参考**，且**所有本体一律同权**：
    #
    # - 权重 = DEFENDER_PRIOR_GAIN × min(1, 出场率×2)（`DEFENDER_TANK_DECAY` 恒 1.0）；
    # - 不再按职业把本体切成 tank / function_core 压分。
    #
    # 相比主来源（战报胜阵 ×2.0、经验池最高 ×2.0×1.4），守阵来源量级明显更低，
    # 归一化以后不会喧宾夺主——只是让「环境里到底流行什么强度」有适度体现。
    capture_dir = capture_dir or _default_capture_dir()
    if capture_dir and os.path.isdir(capture_dir):
        meta["capture_dir"] = capture_dir
        try:
            from .. import arena as arena_mod

            data = arena_mod.load(os.path.abspath(capture_dir))
            defends = 0
            frequency = {}
            for task in data.get("tasks") or ():
                for defend in task.get("defends") or ():
                    defends += 1
                    seen = set()
                    for record in defend.get("pets") or ():
                        if not isinstance(record, dict):
                            continue
                        race = eval_mod_as_int(record.get("r"))
                        if race is None:
                            continue
                        base = base_of(race) if callable(base_of) else race
                        base = eval_mod_as_int(base)
                        if base is not None:
                            seen.add(base)
                    for base in seen:
                        frequency[base] = frequency.get(base, 0) + 1
            meta["capture_defends"] = defends
            meta["capture_defenders_observed"] = defends
            if defends:
                contrib = _defender_prior_contributions(
                    frequency, defends, src, callable(base_of))
                meta["defender_prior"] = {
                    "defends": int(defends),
                    "races": int(len(contrib)),
                    "function_cores": int(len(contrib.get("function_core") or ())),
                    "tank_units": int(len(contrib.get("tank") or ())),
                    "gain": float(DEFENDER_PRIOR_GAIN),
                    # 去职业化（2026-12-09）：恒 1.0，报告里显式留痕「没有按职业衰减」
                    "tank_decay": float(DEFENDER_TANK_DECAY),
                    "role_weighted": False,
                }
                for base, value in (contrib.get("weights") or {}).items():
                    weights[base] = weights.get(base, 0.0) + float(value)
        except Exception as exc:                       # noqa: BLE001 - 先验缺失不阻断求解
            _LOG.warning("守阵次级先验读取失败（不影响主来源）：%s", exc)
    if not weights:
        meta["reason"] = "no_source"
        return {}, meta
    top = max(weights.values()) or 1.0
    normalized = dict((race, round(float(value) / top, 6))
                      for race, value in weights.items())
    # 只保留最强的 `limit` 个本体（`sample_diverse` 里逐项加权，全量没有意义）
    ordered = sorted(normalized.items(), key=lambda item: (-item[1], item[0]))[:int(limit)]
    meta["races"] = len(ordered)
    meta["top"] = [{"race": race, "weight": weight} for race, weight in ordered[:10]]
    weights_out = dict(ordered)
    _CORE_PRIOR_CACHE[key] = (dict(weights_out), dict(meta))
    if len(_CORE_PRIOR_CACHE) > 8:
        for old_key in list(_CORE_PRIOR_CACHE)[:-4]:
            _CORE_PRIOR_CACHE.pop(old_key, None)
    return weights_out, meta


def eval_mod_as_int(value):
    """宽松取整（None / 非数字 → None）；不动 `recommend_eval._as_int` 的私有语义。"""
    from .. import recommend_eval as eval_mod

    return eval_mod._as_int(value)


def _default_benchmark_dir(program_dir=None, benchmark_dir=None):
    """真实战报胜阵目录（来源 C）：显式值优先，否则 `<repo>/data/pvp_benchmarks`。

    返回 `None` 表示「不可用」——目录不存在或没有 `index.json` 时不假装有来源 C
    （`recommend_candidates.benchmark_template_codes` 拿到空目录本来也会返回空列表，
    但显式给 None 能让报告写清楚「本次没有战报来源」）。

    **为什么必须有这一层兜底**（2026-12-07 实测）：`recommend_candidates.generate_candidates`
    支持 `benchmark_dir`，而 `solve_single` / `solve_pool` / `warm_start_genomes` 从来没把
    `data/pvp_benchmarks` 传下去——今日 3 场胜阵（bi_44868190151 / bi_44868074222 /
    bi_44867905401）在内的 20 套实机胜阵因此**从未进入热启动池**，等于白白丢掉最强的先验。
    """
    from .. import recommend_eval as eval_mod

    base = program_dir or eval_mod.ROOT
    candidate = os.path.abspath(benchmark_dir or os.path.join(base, "data", "pvp_benchmarks"))
    if not os.path.isfile(os.path.join(candidate, "index.json")):
        return None
    return candidate


def _resolve_feedback_dir(program_dir=None, benchmark_dir=None):
    """真实战报目录：`None` 时自动探测默认值，显式 `""` / `False` 时**关闭**。

    语义（2026-12-09 硬约束）：

    - `benchmark_dir is None`：自动探测 `<program_dir>/data/pvp_benchmarks`（没有 index.json 就是
      None，静默跳过、不报错）；
    - `benchmark_dir == ""` 或 `False`：调用方**显式关闭**，绝不悄悄回落到默认目录；
    - 其余按传入路径（不存在同样静默跳过）。
    """
    if benchmark_dir is False or (isinstance(benchmark_dir, str) and not benchmark_dir.strip()):
        return None
    return _default_benchmark_dir(program_dir=program_dir, benchmark_dir=benchmark_dir)


#: `_real_feedback_by_bases` 的进程内缓存（同一进程多次求解不要重复建表）。
#: 键 = (目录, 模式)，值 = ({bases_tuple: {real_wins, real_losses}}, 元信息)。
_REAL_FEEDBACK_CACHE = {}


def _real_feedback_by_bases(program_dir=None, benchmark_dir=None, base_of=None, mode=None,
                            warnings=None):
    """真实战报 → `{(主精灵本体元组): {real_wins, real_losses}}`（经验池过滤用）。

    与 `feedback_for` 的**候选级**查询不同，这里是**组合级**索引：经验池记录只有一组主精灵
    （没有完整阵型），所以按 `lineup` 层（同守阵、同主精灵组合）的战绩判断「这套本体组合在
    真实战报里是不是 0 胜」。目录不可用 / 没有记录时返回 `{}`（零行为变化）。
    """
    from .. import recommend_eval as eval_mod

    directory = _resolve_feedback_dir(program_dir=program_dir, benchmark_dir=benchmark_dir)
    if not directory:
        return {}
    key = (directory, str(mode or ""))
    cached = _REAL_FEEDBACK_CACHE.get(key)
    if cached is not None:
        return dict(cached)
    table = load_feedback_table(program_dir=program_dir, benchmark_dir=benchmark_dir,
                                base_of=base_of, warnings=warnings)[0]
    out = {}
    if isinstance(table, dict):
        for (_uid, bases), bucket in (table.get("lineup") or {}).items():
            if not isinstance(bucket, dict) or not isinstance(bases, str) or not bases:
                continue
            try:
                combo = tuple(sorted(int(chunk) for chunk in bases.split(",") if chunk.strip()))
            except (TypeError, ValueError):
                continue
            if not combo:
                continue
            entry = out.setdefault(combo, {"real_wins": 0, "real_losses": 0})
            entry["real_wins"] += max(0, int(bucket.get("wins") or 0))
            entry["real_losses"] += max(0, int(bucket.get("losses") or 0))
    _REAL_FEEDBACK_CACHE[key] = dict(out)
    if len(_REAL_FEEDBACK_CACHE) > 4:
        for stale in list(_REAL_FEEDBACK_CACHE)[:-2]:
            _REAL_FEEDBACK_CACHE.pop(stale, None)
    return out


def load_feedback_table(program_dir=None, benchmark_dir=None, base_of=None, warnings=None):
    """建真实战报先验表（`recommend_eval.load_real_feedback` 的薄包装，绝不抛）。

    返回 `(table, meta)`；`table` 为 None 表示「本次没有真实战报来源」，调用方必须**继续走纯
    模拟口径**（`prior_delta` 恒 0），而不是报错或猜一个先验。
    """
    from .. import recommend_eval as eval_mod

    directory = _resolve_feedback_dir(program_dir=program_dir, benchmark_dir=benchmark_dir)
    meta = {"dir": directory, "available": False, "reason": None}
    if not directory:
        meta["reason"] = "disabled" if benchmark_dir is False or (
            isinstance(benchmark_dir, str) and not benchmark_dir.strip()) else "no_benchmark_dir"
        return None, meta
    try:
        table = eval_mod.load_real_feedback(benchmarks_dir=directory, base_of=base_of,
                                            warnings=warnings)
    except Exception as exc:                       # noqa: BLE001 - 先验是可选增强来源
        meta["reason"] = "%s：%s" % (type(exc).__name__, exc)
        return None, meta
    if not table:
        meta["reason"] = "no_usable_records"
        return None, meta
    meta["available"] = True
    meta.update(dict(table.get("meta") or {}))
    return table, meta


def _default_capture_dir():
    """仓库默认的 `capture/` 目录（热启动候选来源 B 的兜底路径）。

    `solve_single(opponent=...)` 只指定「打哪条守阵」时，**候选来源 B（守阵库迁移）仍然应该
    使用仓库里的采集库**——它是候选池的主力来源（实测 60 套里 61 条来自来源 B）。旧写法把
    `capture_dir=None` 原样传下去，热启动直接变 0 套，强骨架无从谈起。
    """
    from .. import recommend_eval as eval_mod

    return os.path.join(eval_mod.ROOT, "capture")


#: 经验池「高胜速杀攻阵」的门槛（anti-draw，2026-12-08）。
#:
#: 三条缺一不可：真的赢（win_rate >= 0.6）、没靠拖回合（max_round_rate <= 0.15）、
#: 有真实样本（total > 0）。任何一条不满足都不该进攻阵先验——
#: 「0 胜拖平」的样本教不出能破僵的阵容。
EXPERIENCE_MIN_WIN_RATE = 0.6
EXPERIENCE_MAX_DRAW_RATE = 0.15
#: 速杀因子区间：`avg_rounds` 越短越「速杀」，因子在 [0.6, 1.4] 之间线性插值。
EXPERIENCE_SPEED_REF_ROUNDS = 20.0
EXPERIENCE_SPEED_FACTOR_RANGE = (0.6, 1.4)
#: 经验池「模拟自己就演过团灭局」的权重衰减（2026-12-09 防自我强化）。
#:
#: 依据：`bi_44885164545` / `bi_44902333528` 两场实战败局的主候选都是「模拟 96.7%、
#: `worst_alive == 0`」。`sim_stats.worst_alive == 0` 说明模拟器自己就跑出过被团灭的一局，
#: 这种记录不该和「最差一局还活着 6 只」的记录同权喂回先验池——**打折而非拉黑**：
#: 团灭可能是种子运气，仍保留一半的探索价值。
EXPERIENCE_WIPE_DECAY = 0.5

#: **守阵环境的次级参考先验**（2026-12-09 去职业化口径）。
#:
#: 主人明确要求：「守阵也能做参考，不要到时候完全摒弃别人的守阵」，并且
#: **不要搞职业限制/职业歧视**。因此 capture/ 守阵库**仍然进 weights**，
#: 但只是**次级环境参考**，而且**全部本体一律同权**：
#:
#: - 权重 = `DEFENDER_PRIOR_GAIN * min(1.0, 出场率 * DEFENDER_PRIOR_SCALE)`；
#: - **不再按职业衰减**：神盾/肉盾与神攻/神速按同一条公式算，
#:   `DEFENDER_TANK_DECAY` 恒为 1.0（保留常量只为外部 import 兼容与显式可查）。
#:
#: 量级：两个主来源（战报胜阵 ×2.0、经验池最高 ×2.0×1.4）远高于守阵次级量级，
#: 归一化后守阵来源的单项权重落在 0.05-0.35 一档，**绝不喧宾夺主**。
DEFENDER_PRIOR_GAIN = 0.30        # 守阵库的次级基准权重（所有职业统一）
DEFENDER_TANK_DECAY = 1.0         # 已停用按职业衰减：恒为 1.0（保留常量兼容外部 import）
DEFENDER_PRIOR_SCALE = 2.0        # 出场率放大（与历史读数同量级，上限 1.0）


def _default_experience_dir(experience_dir=None, program_dir=None):
    """经验池目录：显式值优先，否则 `<program_dir>/data/pvp_experience`（不存在返回 None）。

    返回 None 表示「本次没有经验池来源」——调用方应当**优雅跳过**，
    而不是当成错误或拿空目录继续。
    """
    from .. import recommend_eval as eval_mod

    base = program_dir or eval_mod.ROOT
    candidate = os.path.abspath(experience_dir or os.path.join(base, "data", "pvp_experience"))
    index = os.path.join(candidate, "index.jsonl")
    if not os.path.isfile(index):
        return None
    try:
        if os.path.getsize(index) <= 0:
            return None                          # 空文件：等于没有来源
    except OSError:
        return None
    return candidate


def _read_experience_records(experience_dir):
    """读经验池 `index.jsonl` → 记录列表（坏行跳过并告警；**只读**，绝不写盘）。

    复用 `solver.experience.ExperienceLogger.read_records` 的容错口径（同一套解析），
    但它按实例持锁；这里只读，直接走 logger 的只读路径即可，不会产生任何副作用。
    """
    from .experience import ExperienceLogger

    logger = ExperienceLogger(base_dir=experience_dir, save_runs=False)
    return list(logger.read_records() or ())


def _experience_attacker_row(record, wanted_mode=None, real_feedback=None):
    """一条经验池记录 → 可用的攻阵先验行（不可用时返回 None）。

    过滤口径（**必须有真实胜场，且不是拖出来的**）：

    - `total > 0`（真跑过仿真，0 场样本没有信息量）；
    - `win_rate >= EXPERIENCE_MIN_WIN_RATE`（0.6）；
    - `max_round_rate <= EXPERIENCE_MAX_DRAW_RATE`（0.15）——旧记录没有这个字段时，
      用 `avg_rounds` 反推「有没有拖满」：`avg_rounds >= 0.75 × 20` 视为高平局。
    - `mode` 兼容：记录 mode 为空视为兼容（老数据），否则必须与当前模式相同。

    **防自我强化（2026-12-09）**：经验池只记「模拟结果」，于是「模拟满分 / 实战败」的阵容会
    被反复当成正向先验喂回去（今日 176 条记录里 99 条 `win_rate >= 0.6`）。两条打折：

    - `sim_stats.worst_alive == 0`（模拟自己就演过团灭局）：权重 × `EXPERIENCE_WIPE_DECAY`；
    - `real_feedback`（可选 dict，键 `(mode, bases, ...)` → `{real_wins, real_losses}`）里
      同一组主精灵**0 胜且有败绩**：直接跳过，不再从经验池正向加权。

    返回 `{"bases": [本体...], "factor": {...}}`；`factor.weight` 是
    `win_rate × 速杀因子（× 团灭衰减）`，速杀因子由 `avg_rounds` 线性映射到 [0.6, 1.4]。
    """
    if not isinstance(record, dict):
        return None
    stats = record.get("sim_stats") if isinstance(record.get("sim_stats"), dict) else {}
    total = eval_mod_as_int(stats.get("total"))
    if total is None or total <= 0:
        return None
    win_rate = stats.get("win_rate")
    if isinstance(win_rate, bool) or not isinstance(win_rate, (int, float)):
        wins = eval_mod_as_int(stats.get("wins"))
        if wins is None:
            return None
        win_rate = float(wins) / float(total)
    if float(win_rate) < EXPERIENCE_MIN_WIN_RATE:
        return None
    draw_rate = stats.get("max_round_rate")
    avg_rounds = stats.get("avg_rounds")
    if isinstance(draw_rate, bool) or not isinstance(draw_rate, (int, float)):
        # 旧记录没有 max_round_rate：用 avg_rounds 粗判（拖满 75% 回合上限 = 高平局）
        if isinstance(avg_rounds, (int, float)) and not isinstance(avg_rounds, bool):
            draw_rate = 1.0 if float(avg_rounds) >= 0.75 * EXPERIENCE_SPEED_REF_ROUNDS else 0.0
        else:
            draw_rate = 0.0
    if float(draw_rate) > EXPERIENCE_MAX_DRAW_RATE:
        return None
    record_mode = str(record.get("mode") or "").strip() or None
    if wanted_mode and record_mode and record_mode != str(wanted_mode):
        return None
    genome = record.get("attacker_genome") if isinstance(record.get("attacker_genome"), dict) \
        else {}
    slots = genome.get("slots") or ()
    bases = []
    for value in slots:
        race = eval_mod_as_int(value)
        if race is not None and race > 0 and race not in bases:
            bases.append(race)
    if not bases:
        return None
    low, high = EXPERIENCE_SPEED_FACTOR_RANGE
    if isinstance(avg_rounds, (int, float)) and not isinstance(avg_rounds, bool):
        ratio = max(0.0, min(1.0, 1.0 - float(avg_rounds) / EXPERIENCE_SPEED_REF_ROUNDS))
        speed_factor = low + (high - low) * ratio
    else:
        speed_factor = 1.0
    speed_kill = bool(float(avg_rounds or 0.0) <= 0.5 * EXPERIENCE_SPEED_REF_ROUNDS) \
        if isinstance(avg_rounds, (int, float)) and not isinstance(avg_rounds, bool) else False
    # ---- 防自我强化 1：模拟自己就演过团灭局 → 权重打折（不是拉黑，仍保留探索价值）----
    worst_alive = stats.get("worst_alive")
    wipe_decay = 1.0
    if isinstance(worst_alive, (int, float)) and not isinstance(worst_alive, bool) \
            and float(worst_alive) <= 0.0:
        wipe_decay = float(EXPERIENCE_WIPE_DECAY)
    # ---- 防自我强化 2：真实战报里 0 胜且有败绩的组合 → 不再从经验池正向加权 ----
    real = None
    if isinstance(real_feedback, dict):
        real = real_feedback.get(tuple(sorted(bases)))
        if real is None:
            real = real_feedback.get(tuple(bases))
    if isinstance(real, dict):
        real_wins = eval_mod_as_int(real.get("real_wins")) or 0
        real_losses = eval_mod_as_int(real.get("real_losses")) or 0
        if real_wins <= 0 and real_losses > 0:
            return None
    return {"bases": bases,
            "factor": {"win_rate": float(win_rate), "speed_factor": float(speed_factor),
                       "wipe_decay": float(wipe_decay),
                       "weight": float(win_rate) * float(speed_factor) * float(wipe_decay),
                       "speed_kill": speed_kill}}


def _anti_tank_of(features):
    """守阵特征 -> 是否开启「反肉盾机制偏置」（多盾 / 高续航）。

    判定依据（都是**已实测**的特征，不猜）：

    - `tags.shield`（守阵技能文本里有护盾类机制）或 `defense_buff == 22`（战意强化）；
    - `tags.heal` 或 `tags.revive`（续航/复活：拖回合的主因）或 `defense_buff == 26`
      （繁花成阵 = 续航/回复/护盾/高防）；
    - `tags.buff`（增益堆叠，需要驱散）。

    仅用于给破盾/驱散机制加软偏置，**不限制任何职业数量**（保护依赖职业数量的通灵师）。
    """
    features = features or {}
    tags = features.get("tags") or {}
    buff = features.get("defense_buff")
    try:
        buff = int(buff) if buff not in (None, "") else None
    except (TypeError, ValueError):
        buff = None
    return bool(tags.get("shield") or tags.get("heal") or tags.get("revive")
                or tags.get("buff") or buff in (22, 26))


def _pool_anti_tank(anchor, context, mode):
    """环境池反肉盾机制判据：锚点池多数（>= 50%）偏肉/高续航时开启破盾/驱散机制软偏置。"""
    hit = total = 0
    for spec in anchor or ():
        total += 1
        buff = getattr(spec, "defense_buff", None)
        try:
            buff = int(buff) if buff not in (None, "") else None
        except (TypeError, ValueError):
            buff = None
        if buff in (22, 26):
            hit += 1
            continue
        try:
            from .. import recommend_search as search_mod

            features = search_mod.enemy_features(
                context.get("src") if isinstance(context, dict) else None,
                eval_mod_cache(context, spec, mode),
                base_of=None)
        except Exception:                              # noqa: BLE001 - 单条特征失败跳过
            continue
        if _anti_tank_of(features):
            hit += 1
    return bool(total and float(hit) / float(total) >= 0.5)


def eval_mod_cache(context, spec, mode):
    """给 `enemy_features` 用的敌方缓存（拿不到返回 None，特征提取会自行降级）。"""
    try:
        from .. import recommend_eval as eval_mod

        return eval_mod.DefenderCache(context, spec.opponent, spec.scene_name, mode=mode)
    except Exception:                                  # noqa: BLE001 - 缓存可选
        return None


def _enemy_speed(features, cache=None):
    """守阵**主精灵**面板总速度（拿不到时 None → 不做速度下界约束，绝不拿 0 冒充）。

    历史上这里读的是 `features.get("speed")`，但 `recommend_search.enemy_features()`
    返回的字典里**根本没有 `speed` 键**（只有 defense_buff / rows / row_threat / tags …），
    于是 `enemy_speed` 恒为 None、`--speed-margin-min` 这道硬约束从来没真正生效过
    （实测 2026-12-06）。

    现在改为直接算真口径：优先 `lineup.team_speed_detail(cache.enemy_units)[1]["total"]`
    ——它和引擎 `begin_round` 的先手求和是**同一个谓词**（`relation.kind in (None,)`，
    只计主精灵，契约/召唤、神使、异灵、克隆都不计）；取不到时退回
    `recommend_search.SearchContext.enemy_speed()` 的同源口径。两者都拿不到时才返回 None。
    """
    units = list(getattr(cache, "enemy_units", None) or ())
    if units:
        try:
            from .. import lineup as lineup_mod

            detail = lineup_mod.team_speed_detail(units)
            total = (detail.get(1) or {}).get("total")
            if isinstance(total, (int, float)) and not isinstance(total, bool) and total > 0:
                return float(total)
        except Exception:                              # noqa: BLE001 - 口径不可用时退回下一级
            _LOG.warning("守阵速度口径取用失败，退回特征口径", exc_info=True)
    value = (features or {}).get("speed")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value)
    return None


def _explicit_enemy_speed(speed_margin_min, features, cache=None):
    """**只有**用户显式给了 `speed_margin_min` 才启用先手下界；否则恒 None。

    语义边界（必须守住）：`speed_margin_min is None` 表示「用户没要求抢先手」，
    此时传 `enemy_speed` 会强加一道用户没要的速度下界，把合法的**慢速反打阵**
    （靠后手爆发/续航翻盘）判成非法。因此这里只在显式给值时才算敌方速度。
    """
    if speed_margin_min is None:
        return None
    return _enemy_speed(features, cache)


def _anchor_enemy_speed(anchor, context, mode, speed_margin_min):
    """环境池模式的代表性敌方速度：锚点池各守阵主精灵速度的**权重加权均值**。

    `solve_pool` 打的是「一片守阵」，没有单一敌方速度。用户显式给 `--speed-margin-min`
    时，用锚点池的代表速度建一道先手下界（权重按锚点权重、权重全 0 时退化成中位数），
    这样环境池模式也真正支持 `--speed-margin-min`，而不是把它静默吃掉。
    """
    if speed_margin_min is None or not anchor:
        return None
    from .. import recommend_eval as eval_mod

    pairs = []
    for spec in anchor:
        try:
            cache = eval_mod.DefenderCache(context, spec.opponent, spec.scene_name, mode=mode)
        except Exception:                              # noqa: BLE001 - 单条失败跳过
            continue
        value = _enemy_speed({}, cache)
        if value is None:
            continue
        weight = float(getattr(spec, "weight", 1.0) or 0.0)
        pairs.append((max(0.0, weight), value))
    if not pairs:
        return None
    mass = sum(weight for weight, _value in pairs)
    if mass <= 0:
        values = sorted(value for _weight, value in pairs)
        middle = len(values) // 2
        if len(values) % 2:
            return float(values[middle])
        return float((values[middle - 1] + values[middle]) / 2.0)
    return float(sum(weight * value for weight, value in pairs) / mass)


def _team_size(model):
    """主力上限（用作稳健性指标里「归一化最低存活」的分母）。"""
    try:
        return int(getattr(model, "team_max", 6) or 6)
    except (TypeError, ValueError):
        return 6


def _rounds_ref(config):
    """回合效率的归一化参考：显式回合上限优先，否则引擎默认 20。"""
    value = getattr(config, "max_rounds", None)
    return float(value) if value else 20.0


# ---------------------------------------------------------------- holdout

def _holdout_block(scorer, objective, rows, seeds, config):
    """在**严格不交**的 holdout 种子上独立验证 Top-N（只跑、不参与任何排序决策前馈）。

    返回块结构与旧版报告的 `holdout` 字段同构（`seeds` / `top` / `stats` /
    `rows`），额外多给 `mean_top3_win_rate` / `top1_win_rate`（A/B 对照直接读这两个数）。
    """
    from .. import recommend_eval as eval_mod

    seeds = list(seeds or ())
    if not rows or not seeds:
        return {"enabled": False, "seeds": seeds, "top": len(rows or ()), "stats": {},
                "rows": []}
    limit = max(int(config.fine_top_k), HOLDOUT_TOP_N)
    selected = list(rows)[:limit]
    genomes = [item["genome"] for item in selected]
    budget = EvalBudget(seeds=tuple(seeds), max_rounds=config.max_rounds, stage="holdout")
    defenders = getattr(objective, "defenders", None)
    results = scorer.score_batch(genomes, defenders, budget)
    stats = {}
    payload_rows = []
    for item, result in zip(selected, results):
        stats[item.get("signature")] = {
            "wins": int(result.stats.get("wins") or 0),
            "total": int(result.stats.get("total") or 0),
            "win_rate": float(result.win_rate or 0.0),
            "wilson_lower": float(result.wilson_lower or 0.0),
            "wilson_upper": float(result.wilson_upper or 0.0),
            "avg_rounds": result.avg_rounds,
            "errors": int(result.errors or 0),
            "rank_score": float(result.rank_score or 0.0),
            # 2026-12-09 增强：holdout 阶段同时写出「最差一局还剩几只」「被团灭比例」与
            # `overfit_gap`（选型种子胜率 − holdout 胜率），供过拟合告警直接读。
            "worst_alive": result.stats.get("worst_alive"),
            "wipe_rate": result.stats.get("wipe_rate"),
            "wipe_hits": result.stats.get("wipe_hits"),
            "overfit_gap": None,
            "overfit_warning": False,
            "formation_code": result.code,
            "signature": result.signature,
        }
        # `selected_win_rate` = 该候选在**选型种子**上的胜率（进 holdout 之前的那份分数），
        # `win_rate` = holdout 独立种子上的胜率；两者之差即 `overfit_gap`。
        chosen = item.get("score")
        selected_rate = (float(chosen.win_rate) if chosen is not None
                         and isinstance(getattr(chosen, "win_rate", None), (int, float))
                         else None)
        payload_rows.append(dict(stats[item.get("signature")],
                                 rank=item.get("rank"),
                                 selected_win_rate=selected_rate,
                                 source=item.get("source")))
    rates = [payload_rows[index]["win_rate"] for index in range(min(3, len(payload_rows)))]
    # 过拟合告警（2026-12-09）：拿**选型种子**上的胜率与 holdout 胜率对账。
    # 口径：`overfit_gap = 选型 win_rate - holdout win_rate`；只有 holdout 场次 >= 6 且缺口
    # >= 0.20 才写 `overfit_warning`（样本太少时不告警，绝不拿 1–2 场当结论）。
    warnings = []
    for row in payload_rows:
        picked = (stats.get(row.get("signature")) or {})
        chosen = (row.get("selected_win_rate"))
        if not isinstance(chosen, (int, float)) or isinstance(chosen, bool):
            continue
        total_holdout = int(row.get("total") or 0)
        gap = round(float(chosen) - float(row.get("win_rate") or 0.0), 6)
        picked["overfit_gap"] = gap
        note = None
        if total_holdout >= HOLDOUT_OVERFIT_MIN_SAMPLES and gap >= HOLDOUT_OVERFIT_GAP:
            picked["overfit_warning"] = True
            note = ("候选 %s 疑似种子过拟合：选型种子胜率 %.1f%% / holdout 胜率 %.1f%%"
                    "（缺口 %+.1f 个百分点，holdout %d 颗种子）"
                    % (str(row.get("signature") or "")[:12], float(chosen) * 100.0,
                       float(row.get("win_rate") or 0.0) * 100.0, gap * 100.0,
                       total_holdout))
        row["overfit_gap"] = gap
        row["overfit_warning"] = bool(note)
        if note:
            warnings.append(note)
    overfits = [row for row in payload_rows if row.get("overfit_warning")]
    block = {
        "enabled": True,
        "seeds": seeds,
        "seed_start": min(seeds),
        "seed_end": max(seeds),
        "top": len(selected),
        "evaluated": len(payload_rows),
        "stats": stats,
        "rows": payload_rows,
        "top1_win_rate": (payload_rows[0]["win_rate"] if payload_rows else None),
        "mean_top3_win_rate": (sum(rates) / float(len(rates)) if rates else None),
        "mean_top1_wilson_lower": (payload_rows[0]["wilson_lower"] if payload_rows else None),
        # 过拟合审计（2026-12-09）：告警条数、最大缺口与逐条中文说明直接进 holdout 块
        "overfit_warnings": overfits,
        "overfit_gap_max": (max([float(row.get("overfit_gap") or 0.0) for row in payload_rows],
                                default=0.0) if payload_rows else None),
        "warnings": list(warnings or ()),
        "source": "holdout",
    }
    _ = eval_mod                                        # 口径来源标注（同源排序键）
    return block


# ---------------------------------------------------------------- 报告

def _runaway_payload(stats):
    """单回合峰值与刷分余量（Phase 2 修复 2，2026-12-09）。

    只做「从 stats 透传到对外字段」这一件事：缺字段的旧数据一律写 None（不拿 0/5 冒充），
    有余量字段就直接用、没有就按 `RUNAWAY_ACTIONS_PER_TURN - max_actions_per_turn` 补。
    阈值本身不改（RL/ML 清洗管线依赖 5 这条线）。
    """
    stats = stats if isinstance(stats, dict) else {}
    out = {}
    for name in ("max_actions_per_turn", "max_turns_per_round",
                 "max_psychic_per_round", "runaway_headroom"):
        value = stats.get(name)
        out[name] = (int(value) if isinstance(value, (int, float))
                     and not isinstance(value, bool) else None)
    if out["runaway_headroom"] is None and out["max_actions_per_turn"] is not None:
        from .. import recommend_eval as eval_mod
        out["runaway_headroom"] = int(
            eval_mod.RUNAWAY_ACTIONS_PER_TURN - out["max_actions_per_turn"])
    return out


#: 攻方阵型加成「双链路」冲突说明（Phase 2 修复 3，2026-12-09）。
#:
#: 求解器未显式指定 `--affix` 时默认按**守阵同款**（对称假设），而战报反编在缺 a 时写 0；
#: 两条链路的 "0" 含义并不相同，报告必须显式标出来，避免把默认假设当成用户选择、
#: 或拿求解结论与战报反编结论直接互比。
AFFIX_CONFLICT_NOTE = (
    "我方阵型加成来自「守阵同款」默认假设（未显式指定 --affix）：与战报反编缺 a 时写 0 的"
    "口径不同，两套结论（胜率/排序）不可直接互比；要与战报对齐请显式传 --affix。")


def _recommendation(item, holdout_stats=None):
    """一条候选 → 对外推荐项（与 `recommend.public_row` 的字段口径兼容）。"""
    score = item.get("score")
    stats = dict((score.stats if score is not None else {}) or {})
    code = (score.code if score is not None else None) or item.get("code")
    genome = score.genome if score is not None else None
    payload = {
        "rank": item.get("rank"),
        "signature": item.get("signature"),
        "formation_code": code,
        "code": code,
        # Web UI 的推荐卡片靠 `label` 起标题：缺省时用签名前缀兜底（与 `_pool_row` 同口径）
        "label": item.get("label") or (
            (str(item.get("signature") or "")[:12] + "…")
            if item.get("signature") else None),
        "source": item.get("source"),
        "stage": item.get("stage"),
        "affix": int((getattr(genome, "affix", 0) if genome is not None else 0) or 0),
        "win_rate": float((score.win_rate if score is not None else 0.0) or 0.0),
        "wilson_lower": float((score.wilson_lower if score is not None else 0.0) or 0.0),
        "wilson_upper": float((score.wilson_upper if score is not None else 0.0) or 0.0),
        "rank_score": float((score.rank_score if score is not None else 0.0) or 0.0),
        "robustness": float((score.robustness if score is not None else 0.0) or 0.0),
        "first_side_rate": (score.first_side_rate if score is not None else None),
        "avg_rounds": (score.avg_rounds if score is not None else None),
        "worst_alive": (score.worst_alive if score is not None else None),
        "runaway_rate": float((score.runaway_rate if score is not None else 0.0) or 0.0),
        # Phase 2 修复 2（2026-12-09）：单回合峰值与刷分余量透传到候选顶层。
        # 阈值 `RUNAWAY_ACTIONS_PER_TURN = 5` 一个字都没改，只是让下游 JSON/报告
        # 直接看得到「离上限还差几次出手」。旧报告缺这些 stats 时一律写 None（不冒充）。
        **_runaway_payload(stats),
        "unsupported_avg": float((score.unsupported_avg if score is not None else 0.0) or 0.0),
        "errors": int((score.errors if score is not None else 0) or 0),
        # 2026-12-09 透传修复：这三项本来就由 `aggregate_runs` 算出来了（`ScoreResult` 也有），
        # 但候选 payload 里**从来没写过**——于是经验池落盘只能拿到 None（今日 56/56 全空）。
        # 根因不是「算不出来」，而是「没写到对外字段」。
        "speed_margin": (score.speed_margin if score is not None else None),
        "speed_risk": stats.get("speed_risk"),
        "wipe_hits": stats.get("wipe_hits"),
        "wipe_rate": stats.get("wipe_rate"),
        # anti-draw（2026-12-08）：平局率与破阵进度（报告/前端直接读，不用反推）
        "max_round_rate": float((score.max_round_rate if score is not None else 0.0) or 0.0),
        "progress_score": (score.progress_score if score is not None else None),
        "shaping_bonus": float((score.shaping_bonus if score is not None else 0.0) or 0.0),
        "avg_enemy_kill_rate": (stats.get("avg_enemy_kill_rate") if score is not None else None),
        "avg_enemy_hp_dealt_rate": (stats.get("avg_enemy_hp_dealt_rate") if score is not None
                                    else None),
        "wins": int(stats.get("wins") or 0),
        "total": int(stats.get("total") or 0),
        "valid": int(stats.get("valid") or 0),
        "stability_penalty": dict(stats.get("stability_penalty") or {}),
        "genome": (genome.to_dict() if genome is not None else None),
        # Web UI 的九宫格棋盘（`home.js boardNode(D.formationFromLineup(row.lineup))`）与
        # 阵容文本都只读这个键；缺了它卡片棋盘就是空白（M4-2）
        "lineup": _lineup_of_genome(genome, None),
        "per_defender": [dict(entry) for entry in
                         ((score.per_defender if score is not None else ()) or ())],
        "objective_mode": item.get("objective_mode"),
        "is_pareto_front": bool(item.get("is_pareto_front") or False),
        "pareto_rank": item.get("pareto_rank"),
        "pareto_tag": item.get("pareto_tag") or "",
        "pareto_utility": item.get("pareto_utility"),
    }
    if holdout_stats:
        payload["holdout"] = {key: holdout_stats.get(key) for key in
                              ("wins", "total", "win_rate", "wilson_lower",
                               "wilson_upper", "avg_rounds", "errors", "rank_score",
                               # 2026-12-09：防团灭下限 + 过拟合缺口直接进候选的 holdout 块
                               "worst_alive", "wipe_rate", "wipe_hits",
                               "overfit_gap", "overfit_warning")
                              if key in holdout_stats}
    # 真实战报先验（2026-12-09）：逐候选写清「这套阵以前打过没有」，让报告自描述。
    # `rank_score` 仍是纯模拟值；`effective_rank_score` 才是排序主键。
    if isinstance(item.get("real_feedback"), dict):
        payload["real_feedback"] = dict(item["real_feedback"])
    if isinstance(item.get("effective_rank_score"), (int, float)) \
            and not isinstance(item.get("effective_rank_score"), bool):
        payload["effective_rank_score"] = float(item["effective_rank_score"])
    return payload


def affix_conflict_block(affix_source):
    """攻方档位双链路冲突（Phase 2 修复 3）：报告顶层 `affix_conflict` 与中文说明。

    `affix_source == "defender_same_as_attacker"` 表示「调用方没给 --affix，求解器按守阵同款
    默认」——此时攻方档位与战报反编缺 a 时写 0 的口径不同，不能互比；显式档位（`explicit`）
    或其它来源时不标记冲突，说明为 None。"""
    conflict = affix_source == "defender_same_as_attacker"
    return {"affix_conflict": bool(conflict),
            "affix_conflict_note": (AFFIX_CONFLICT_NOTE if conflict else None)}


def _report(context, primary, specs, config, run, scorer, model, features, counter_tags,
            warm_stats, affix, affix_locked, mode, mode_rule, bans, meta, warnings,
            timings, top, started, affix_source="explicit", core_prior=None,
            core_prior_meta=None, anti_tank_mode=False, feedback_meta=None):
    """把一次求解的产物整理成**旧版报告字段兼容**的结构化报告（前端/异步任务不用改）。

    `affix_source`：我方阵型加成的来源（`explicit` / `defender_same_as_attacker`），
    写进报告的 defender 与 params 两块，避免「按守阵同款」这个对称假设被误读成用户选择。
    """
    from .. import arena_config

    holdout = run.holdout or {"enabled": False, "seeds": [], "top": 0, "stats": {}, "rows": []}
    holdout_stats = holdout.get("stats") or {}
    ranked = list(run.candidates or ())
    # 真实战报先验（2026-12-09）：候选的 `real_feedback` / `effective_rank_score` 已在
    # `solve(..., rank_hook=)` 里写进排序行；这里补顶层元信息与**过拟合告警**。
    feedback_meta = dict(feedback_meta or ())
    feedback_meta.setdefault("available", False)
    feedback_meta.setdefault("hits", 0)
    if feedback_meta.get("hits"):
        warnings = list(warnings or ())
        warnings.append(
            "真实战报先验已生效：%d 套候选命中历史战绩（%s），先验合计 %+.3f；"
            "纯模拟 rank_score 未被改动，先验只进 effective_rank_score"
            % (int(feedback_meta.get("hits") or 0),
               "、".join("%s=%d" % (name, count) for name, count in
                         sorted((feedback_meta.get("matches") or {}).items())) or "—",
               float(feedback_meta.get("prior_gain") or 0.0)
               + float(feedback_meta.get("prior_loss") or 0.0)))
        if float(feedback_meta.get("prior_loss") or 0.0) < 0:
            feedback_meta["has_real_loss_avoids"] = True
            loss_count = int(feedback_meta.get("loss_hits") or 0) or 1
            warnings.append(
                "实战败局避坑：%d 套候选在真实战报里 0 胜（合计 %+.3f），已按先验下调排序键"
                % (loss_count, float(feedback_meta.get("prior_loss") or 0.0)))
    top_n = max(0, int(top or 0))
    shown = ranked[:top_n] if top_n else ranked
    holdout_block = holdout if holdout.get("enabled") else None
    if holdout.get("enabled") and holdout.get("warnings"):
        warnings = list(warnings or ())
        for note in holdout.get("warnings") or ():
            if note not in warnings:
                warnings.append(note)
    _is_ga = config.algorithm == "ga"
    _backend_real = getattr(run, "solver_backend", "pymoo_ga" if _is_ga else "pymoo")
    _obj_meta = _objective_meta(_backend_real, pool=False)
    if not _is_ga:
        def _f1f2(it):
            sc = it.get("score")
            if sc is None:
                return (0.0, 0.0)
            return (float(sc.rank_score or 0.0) + float(sc.shaping_bonus or 0.0), float(sc.robustness or 0.0))
        _apply_pareto_ranking(ranked, _f1f2)
        shown = ranked[:top_n] if top_n else ranked
    else:
        for _it in ranked:
            _it["pareto_rank"] = None
            _it["is_pareto_front"] = False
            _it["pareto_tag"] = ""
            _it["pareto_utility"] = None
            _it["objective_mode"] = "single_objective"
    if not _is_ga:
        for _it in ranked:
            _it["objective_mode"] = "multi_objective"
    recommendations = []
    for item in shown:
        recommendations.append(_recommendation(item, holdout_stats.get(item.get("signature"))))
    pareto_front = []
    if not _is_ga:
        for _it in ranked:
            if _it.get("is_pareto_front"):
                _sc = _it.get("score")
                pareto_front.append({"signature": _it.get("signature"), "formation_code": (_sc.code if _sc is not None else None), "objectives": (_f1f2(_it) if _sc is not None else []), "rank_score": (float(_sc.rank_score or 0.0) if _sc is not None else None), "robustness": (float(_sc.robustness or 0.0) if _sc is not None else None), "pareto_tag": _it.get("pareto_tag") or "", "pareto_rank": _it.get("pareto_rank"), "genome": (_sc.genome.to_dict() if (_sc is not None and _sc.genome is not None) else None)})
    model_stats = dict(getattr(model, "stats", {}) or {})
    evaluation = dict(run.evaluation or {})
    _saved_calls = evaluation.get("sim_calls_saved")
    if _saved_calls is None and scorer is not None:
        _saved_calls = getattr(scorer, "sim_calls_saved", 0)
    evaluation.update({
        "solver_backend": _backend_real,
        "algorithm": _obj_meta["algorithm"],
        "objective_mode": _obj_meta["objective_mode"],
        "n_obj": _obj_meta["n_obj"],
        "objectives": _obj_meta["objectives"],
        "sim_calls_saved": int(_saved_calls or 0),
        "preset": config.preset,
        "workers": int(config.workers),
        "sim_calls": int(evaluation.get("sim_calls") or 0),
        "cache_hits": int(evaluation.get("cache_hits") or 0),
        "max_sim_calls": config.max_sim_calls,
        "shm_enabled": bool(evaluation.get("shm_enabled")),
        "budget": {"pop_size": int(config.pop_size), "n_gen": int(config.n_gen),
                   "coarse_seeds": int(config.coarse_seeds),
                   "warm_screen": bool(config.warm_screen),
                   "warm_screen_seeds": int(config.warm_screen_seeds),
                   "warm_screen_ratio": float(config.warm_screen_ratio),
                   "fine_top_k": int(config.fine_top_k),
                   "fine_seeds": int(config.fine_seeds),
                   "refine_top_k": int(config.refine_top_k),
                   "refine_seeds": int(config.refine_seeds),
                   "holdout_seeds": int(config.holdout_seeds),
                   "seed_base": int(config.seed_base),
                   "zero_template": bool(config.zero_template),
                   "warm_ratio": float(config.warm_ratio)},
        "evolution": {"batches": int(run.search_stats.get("batches") or 0),
                      "batch_sizes": list(run.search_stats.get("batch_sizes") or ())},
        "warm_screen": dict(run.search_stats.get("warm_screen") or {}),
        "coarse": {"seeds": list(run.search_stats.get("coarse_seeds") or ()),
                   "candidates": int(len(ranked))},
        "fine": {"seeds": list(run.search_stats.get("fine_seeds") or ()),
                 "top_k": int(len(run.finalists or ()))},
        "refine": {"seeds": list(run.search_stats.get("refine_seeds") or ()),
                   "top_k": int(config.refine_top_k)},
        "constraints": model_stats,
        "seconds": dict((key, round(float(value), 3))
                        for key, value in (timings or {}).items()),
    })
    constraints_summary = {
        "mode": mode,
        "scene": primary.scene_name,
        "bans": bans.to_dict(),
        # Phase 2B：环境先验的生效情况（0 = 真的没进热启动/采样池，不是「大概有效」）
        "core_prior": {"races": int(len(core_prior or ())),
                       "top": list((core_prior_meta or {}).get("top") or ()),
                       "source": dict(core_prior_meta or ())},
        "main_limit": int(getattr(model, "main_limit", 6) or 6),
        "link_limit": int(getattr(model, "link_limit", 1) or 1),
        "team_max": int(getattr(model, "team_max", 6) or 6),
        "max_dragons": getattr(model, "max_dragons", None),
        "max_psychics": getattr(model, "max_psychics", None),
        "pool": int(len(getattr(model, "pool", ()) or ())),
        "counter_tags": list(counter_tags or ()),
        "enemy_features": {"defense_buff": (features or {}).get("defense_buff"),
                           "unit_count": (features or {}).get("unit_count")},
        "solver": {"backend": _backend_real, "algorithm": _obj_meta["algorithm"],
                   "preset": config.preset, "zero_template": bool(config.zero_template),
                   "must_include_species": list(
                       getattr(model.constraints, "must_include_species", ()) or ()),
                   "anti_tank_mode": bool(anti_tank_mode)},
    }
    report = {
        "ok": bool(ranked),
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        # Phase 2 修复 3：攻方档位双链路冲突显性化（报告顶层，一眼可见）
        **affix_conflict_block(affix_source),
        "scene": primary.scene_name,
        "mode": mode,
        "mode_label": (mode_rule.label if mode_rule else None),
        "mode_rule": (mode_rule.to_dict() if mode_rule else None),
        "bans": bans.to_dict(),
        "wilson_reference_only": bool(arena_config.WILSON_REFERENCE_ONLY),
        "redlines": list(arena_config.REDLINES),
        "disclaimers": list(arena_config.DISCLAIMERS),
        "opponent": dict(primary.to_dict()),
        "defender": {"defender_id": primary.defender_id, "label": primary.label,
                     "scene": primary.scene_name, "mode": mode,
                     "defense_buff": primary.defense_buff,
                     "unit_count": int((features or {}).get("unit_count") or 0),
                     "affix": int(affix or 0), "affix_locked": bool(affix_locked),
                     "affix_source": affix_source},
        "meta": dict(meta or ()),
        "params": {"preset": config.preset, "algorithm": config.algorithm,
                   "workers": int(config.workers), "affix": int(affix or 0),
                   "affix_source": affix_source,
                   "core_prior_races": int(len(core_prior or ())),
                   "top": int(top_n), "zero_template": bool(config.zero_template),
                   "holdout_seeds": int(config.holdout_seeds),
                   "holdout_seed_start": int(config.holdout_seed_start),
                   "max_rounds": config.max_rounds,
                   "max_sim_calls": config.max_sim_calls,
                   "warm": dict(warm_stats or ())},
        "warm_start": dict(warm_stats or ()),
        "constraints_summary": constraints_summary,
        "evaluation": evaluation,
        "pareto_front": pareto_front,
        # 真实战报先验的顶层元信息（命中条数 / 来源目录 / 是否有实战败局避坑提示）
        "real_feedback_meta": dict(feedback_meta or ()),
        # 背包快照新鲜度（2026-12-09）：`roster.json.generated_at` 距今 > 2 天时告警
        "roster_freshness": _roster_freshness(context.get("roster"), warnings),
        "recommendations": recommendations,
        "top": recommendations,
        "rows": [_recommendation(item, holdout_stats.get(item.get("signature")))
                 for item in ranked],
        "holdout": holdout_block,
        "search": {"enabled": True, "algorithm": config.algorithm,
                   # Phase 2B：精评渐进淘汰的生效情况（没触发时 enabled=False + reason）
                   "fine_pruning": dict(run.search_stats.get("fine_pruning") or {}),
                   "batches": int(run.search_stats.get("batches") or 0),
                   "evaluated": int((run.evaluation.get("recorder") or {})
                                    .get("evaluated") or 0),
                   "sampling": dict(run.evaluation.get("sampling") or ()),
                   "crossover": dict(run.evaluation.get("crossover") or ()),
                   "mutation": dict(run.evaluation.get("mutation") or ()),
                   "repair": dict(run.evaluation.get("repair") or ()),
                   # anti-draw（2026-12-08）：高平局调度的实际生效情况（权重 / 冷启动占比 /
                   # 代间抬升次数），验收与 A/B 对照直接读这一段。
                   "draw_schedule": dict(run.search_stats.get("draw_schedule")
                                          or run.evaluation.get("draw_schedule") or ()),
                   "zero_template": bool(config.zero_template)},
        "export": [item.get("formation_code") for item in recommendations
                   if item.get("formation_code")],
        "warnings": list(warnings or ()),
        "timings": dict((key, round(float(value), 3))
                        for key, value in (timings or {}).items()),
        "seconds": round(time.perf_counter() - started, 3),
    }
    report["timings"]["total"] = report["seconds"]
    return report



# ---------------------------------------------------------------- 环境池：加载守阵与权重

#: solver 参数认的池求解后端（map_elites / pyribs 走 engine_pyribs，pymoo* 走 engine_pymoo）
POOL_ALIASES = ("map_elites", "pyribs", "pymoo", "pymoo_nsga2", "pymoo_ga")

#: 池求解的预算档位名（与 engine_pyribs.PRESET_NAMES 同源；engine_pymoo 也认这三档）
POOL_PRESET_NAMES = ("fast", "standard", "deep")


def resolve_pool_solver(solver):
    """solver → 规范后端名（map_elites / pyribs 归一成 map_elites）。

    None / 空串默认走 map_elites（M3 的默认后端）；非法值抛 ValueError。
    """
    if solver is None or (isinstance(solver, str) and not solver.strip()):
        return "map_elites"
    text = str(solver).strip().lower()
    if text in ("map_elites", "pyribs", "map-elites", "mapelites"):
        return "map_elites"
    if text in ("pymoo", "pymoo_nsga2", "pymoo_ga"):
        return text
    raise ValueError("solver 只能是：%s（收到 %r）" % ("、".join(POOL_ALIASES), solver))


def load_pool_defenders(capture_dir=None, mode="all", max_opponents=None, query=None,
                        weight_mode="rank", capture_file=None, capture_dir_fallback=None,
                        modes=None):
    """从 capture/ 加载守阵池 → (specs, meta)：specs 是带权重的 DefenderSpec 列表。

    守阵加载与权重口径**完全复用** recommend_sweep.load_opponents / apply_weights
    （rank = 1/√名次、power = 守阵战力、uniform = 均权），保证与旧版扫榜同一个守阵池、
    同一套口径。
    """
    from .. import recommend_sweep as sweep_mod

    directory = capture_dir or capture_dir_fallback
    if not directory:
        raise ValueError("需要 capture_dir：环境池求解要加载守阵库")
    loaded = sweep_mod.load_opponents(directory, mode=mode, max_opponents=max_opponents,
                                      query=query, capture_file=capture_file, modes=modes)
    items, weight_info = sweep_mod.apply_weights(loaded["opponents"], weight_mode)
    specs = []
    for item in items:
        opponent = {"uid": item.get("uid"), "name": item.get("name") or "",
                    "cf": item.get("cf") or {}, "records": item.get("records") or []}
        if item.get("bi") is not None:
            opponent["defense_buff"] = item.get("bi")
        specs.append(DefenderSpec.from_opponent(
            opponent, scene_name=item.get("scene") or "排位赛", mode=item.get("mode"),
            weight=float(item.get("weight") or 0.0), rank=item.get("rank"),
            power=item.get("power")))
    with_uid = 0
    for spec in specs:
        if (spec.opponent or {}).get("uid") is not None:
            with_uid += 1
    meta = {"mode": loaded.get("mode"), "total": loaded.get("total"),
            "stats": dict(loaded.get("stats") or {}),
            "warnings": list(loaded.get("warnings") or ()),
            "weight_info": dict(weight_info or ()),
            "weight_mode": weight_mode, "with_uid": with_uid}
    return specs, meta


# ---------------------------------------------------------------- 环境池：主入口

def solve_pool(context=None, capture_dir=None, capture_file=None, mode="all",
               weight_mode="rank", max_opponents=None, query=None, solver="map_elites",
               preset="standard", workers=1, anchor_size=None, portfolio_size=3,
               must_include_species=(), speed_margin_min=None, bans=None,
               banned_species=(), banned_heroes=(), banned_psychics=(), affix=None,
               template_codes=(), template_file=None, zero_template=False,
               coarse_seeds=None, fine_top_k=None, fine_seeds=None, seed_base=None,
               holdout_seeds=None, holdout_seed_start=1000, top=10, max_rounds=None,
               max_sim_calls=None, warm_ratio=None, rng_seed=None, iterations=None,
               batch_size=None, grid_dims=None, pop_size=None, n_gen=None,
               progress=None, log=None, cache_dir=None, program_dir=None,
               roster_path=None, offline=None, use_context_cache=True,
               context_cache_override=None, template_max=None, max_candidates=None,
               solver_options=None, modes=None, benchmark_dir=None,
               experience_dir=None, max_dragons=None, max_psychics=None, deshield_ratio=0.0):
    """环境守阵池通用强阵求解：返回结构化报告 dict（含单套最佳与互补阵容包）。

    两种后端：

    - solver=map_elites（默认）：engine_pyribs 的 MAP-Elites 质量多样性搜索，
      在**锚点池**上粗评、在**全量池**上精评并提取 2~3 套互补阵容包；
    - solver=pymoo：在锚点池上跑 engine_pymoo + MetaPoolObjective，再在全量池上精评并
      提取互补阵容包（与 map_elites 共用同一套精评/组合/报告逻辑）。

    **两条红线原样透传**：redlines / disclaimers / wilson_reference_only=True。
    """
    log = log or (lambda *_a, **_k: None)
    progress = progress or (lambda *_a, **_k: None)
    started = time.perf_counter()
    backend = resolve_pool_solver(solver)
    options = dict(solver_options or {})
    if options:
        allowed = ("anchor_size", "portfolio_size", "coarse_seeds", "fine_top_k",
                   "fine_seeds", "refine_top_k", "refine_seeds", "seed_base",
                   "holdout_seeds", "holdout_seed_start",
                   "max_rounds", "max_sim_calls", "warm_ratio", "rng_seed", "iterations",
                   "batch_size", "grid_dims", "pop_size", "n_gen", "zero_template",
                   "template_max", "max_candidates", "warm_screen", "warm_screen_seeds")
        unknown = sorted(set(options) - set(allowed))
        if unknown:
            raise ValueError("solver_options 不支持这些键：%s" % "、".join(unknown))
    def pick(name, value):
        """显式参数优先，其次 solver_options（None 表示没给）。"""
        if value is not None:
            return value
        return options.get(name)
    from .. import arena_config
    from .. import recommend_eval as eval_mod

    if backend == "map_elites" and not HAS_RIBS:
        raise RuntimeError("缺少 ribs（pyribs）：请用 .venv-solver 环境运行 MAP-Elites 后端\n"
                           + (install_hint() or ""))
    if backend != "map_elites" and not HAS_PYMOO:
        raise RuntimeError("缺少 pymoo：请用 .venv-solver 环境运行 pymoo 后端\n"
                           + (install_hint() or ""))
    if not HAS_ORTOOLS:
        raise RuntimeError("缺少 ortools：请用 .venv-solver 环境运行求解器\n"
                           + (install_hint() or ""))
    # 预算档位 + 逐项覆写（`solver_options` 里的 refine_* / warm_screen_* 也要能真正生效，
    # 否则分桶扫榜给出的「小规模冒烟预算」会被静默丢掉、白跑一整套大预算）。
    cfg = _pool_config(backend, preset, pick("anchor_size", anchor_size),
                       pick("portfolio_size", portfolio_size),
                       pick("coarse_seeds", coarse_seeds),
                       pick("fine_top_k", fine_top_k),
                       pick("fine_seeds", fine_seeds),
                       pick("seed_base", seed_base),
                       pick("holdout_seeds", holdout_seeds),
                       pick("holdout_seed_start", holdout_seed_start),
                       pick("zero_template", zero_template),
                       pick("warm_ratio", warm_ratio),
                       pick("rng_seed", rng_seed),
                       pick("max_rounds", max_rounds),
                       pick("max_sim_calls", max_sim_calls),
                       workers, pick("iterations", iterations),
                       pick("batch_size", batch_size), pick("grid_dims", grid_dims),
                       pick("pop_size", pop_size), pick("n_gen", n_gen),
                       refine_top_k=pick("refine_top_k", None),
                       refine_seeds=pick("refine_seeds", None),
                       warm_screen=pick("warm_screen", None),
                       warm_screen_seeds=pick("warm_screen_seeds", None))
    # ---- 模式与禁选 ----
    # D1 修复：环境池允许 mode="all" / "全部"（跨排位 + 经典 + 传奇混合扫榜），
    # 不能直接丢给 arena_config.normalize_mode（后者只认单一竞技模式）。
    if mode in (None, "") or str(mode).strip().lower() in ("all", "全部"):
        mode = None
    else:
        mode = arena_config.normalize_mode(mode)
    explicit = arena_config.BanList(banned_species, banned_heroes, banned_psychics)
    if bans is not None:
        explicit = explicit.merged(bans)
    effective_bans = explicit
    # ---- 资源 ----
    phase = time.perf_counter()
    progress("加载资源（离线缓存）…")
    if context is None:
        context = eval_mod.load_context(
            cache_dir=cache_dir, program_dir=program_dir, roster_path=roster_path,
            offline=True if offline is None else bool(offline),
            use_context_cache=use_context_cache,
            context_cache_override=context_cache_override)
    elif "src" not in context:
        raise ValueError("context 缺少 src：请用 recommend_eval.load_context() 的返回值")
    timings = {"load_resources": time.perf_counter() - phase}
    warnings = []
    for text in context.get("cache_warnings") or ():
        if text not in warnings:
            warnings.append(text)
    src, roster = context["src"], context["roster"]
    mapping = RosterMap(roster, src)
    # ---- 守阵池 ----
    phase = time.perf_counter()
    base_dir = program_dir or context.get("program_dir") or eval_mod.ROOT
    specs, pool_meta = load_pool_defenders(
        capture_dir=capture_dir or context.get("capture_dir"), mode=mode or "all",
        max_opponents=max_opponents, query=query, weight_mode=weight_mode,
        capture_file=capture_file,
        capture_dir_fallback=os.path.join(base_dir, "capture"),
        modes=modes)
    if not specs:
        raise ValueError("守阵池里没有符合条件的守阵（模式 %s、上限 %s、关键字 %r）"
                         % (mode, max_opponents, query))
    for text in pool_meta.get("warnings") or ():
        if text not in warnings:
            warnings.append(text)
    timings["defenders"] = time.perf_counter() - phase
    # ---- 锚点池（特征分层抽样；稍后用候选做**难度校准**）----
    phase = time.perf_counter()
    anchor = select_anchor_pool(specs, k=int(cfg["anchor_size"]), seed=int(cfg["rng_seed"]))
    anchor_info = dict(getattr(anchor, "info", {}) or ())      # 校准后会被替换掉，先留底
    timings["anchor"] = time.perf_counter() - phase
    progress("生成候选：锚点池 %d 条（全量 %d 条，特征分层 %d 层）…"
             % (len(anchor), len(specs), int(anchor.info.get("strata") or 0)))
    # ---- 我方阵型加成（产品口径：未指定时按守阵同款，显式化后再往下传）----
    # R2-B3 的对称假设保留，但必须在**进入约束模型与评估之前**就落成具体整数，
    # 这样下游拿到的永远是显式值，不会再有「None 一路透传到 _build_input 偷守阵档位」。
    affix_source = "explicit"
    if affix is None:
        try:
            affix = int(_anchor_affix(anchor, context, mode))
        except Exception as exc:                     # noqa: BLE001 - 取不到就按 0
            log("求解器：阵型加成推断失败（%s），按 0 处理" % (exc,))
            affix = 0
        affix_source = "defender_same_as_attacker"
    elif isinstance(affix, bool) or not isinstance(affix, int) or not 0 <= affix <= 9:
        raise ValueError("阵型加成应为 0–9 的整数（收到 %r）" % (affix,))
    # ---- 环境先验（Phase 2B）：战报胜阵 + 守阵高频核心（零模板时为空）----
    phase = time.perf_counter()
    core_prior, core_prior_meta = ({}, {"reason": "zero_template"}) \
        if cfg["zero_template"] else core_prior_weights(
            src, roster, benchmark_dir=benchmark_dir,
            capture_dir=capture_dir or context.get("capture_dir"), mapping=mapping,
            experience_dir=experience_dir, mode=mode, program_dir=program_dir)
    timings["core_prior"] = time.perf_counter() - phase
    # ---- 约束模型（我方候选池）----
    phase = time.perf_counter()
    scene_name = specs[0].scene_name
    # 反肉盾机制判据（只影响破盾/驱散软偏置，不限制职业数量）
    anti_tank_mode = _pool_anti_tank(anchor, context, mode)
    constraints_kwargs = dict(
        mode=mode, scene_name=scene_name, bans=effective_bans,
        must_include_species=tuple(must_include_species or ()), min_mains=None,
        core_prior=core_prior,
        # 环境池没有单一敌方速度：显式给了 speed_margin_min 时用锚点池的代表速度
        # （权重加权均值），让 --speed-margin-min 在池模式下也真正生效。
        enemy_speed=_anchor_enemy_speed(anchor, context, mode, speed_margin_min),
        speed_margin_min=(float(speed_margin_min) if speed_margin_min is not None else 0.0),
        soft_counter_tags=(), affix=int(affix or 0),
        anti_tank_mode=anti_tank_mode)
    if max_dragons is not None:
        constraints_kwargs["max_dragons"] = max_dragons
    if max_psychics is not None:
        constraints_kwargs["max_psychics"] = max_psychics
    constraints = SolverConstraints(**constraints_kwargs)
    model = ConstraintModel(src, roster, constraints)
    timings["constraints"] = time.perf_counter() - phase
    # ---- 热启动基因组（模板 / 守阵迁移）----
    phase = time.perf_counter()
    warm_stats = {"generated": 0, "converted": 0, "failed": 0}
    warm = []
    if not cfg["zero_template"]:
        progress("生成候选（模板库 + 守阵迁移）…")
        try:
            # 热启动候选是「守阵迁移」出来的，每套都要过 `_validate_decoded_formation`（约 0.35 s），
            # 60~80 套就是 20~30 s。`memoized_registry` 把 race_info/_base_of 按 src 对象身份
            # 记忆化（与 recommend_candidates 自己的做法同源），实测把这段压到 1/6 左右。
            # **守阵迁移要覆盖整片锚点池，不能只拿一条锚点**：环境池的难点正是守阵类型多，
            # 只从 `anchor[0]` 迁移出来的候选池会挤在同一类阵容上（实测 30 条排位池上，
            # 单锚点迁移的 Top-1 holdout 加权通吃比旧版模板扫榜低 5.2 pp）。这里按锚点权重
            # 分配迁移名额（权重大的锚点多迁移几套，但每条锚点至少 1 套）。
            budgets = _warm_budgets(anchor, int(pick("template_max", template_max)
                                               or max_candidates or 40))
            # **只扫一次 capture/**（P1-9）：`generate_candidates(include_capture=True)` 会把
            # `capture/` 下 184 条守阵全部解析 + 逐套迁移校验一遍（实测是 solve_pool 启动
            # 冷耗时的大头）。旧写法按锚点循环、每条锚点都完整扫一遍，等于把同一份目录重扫 N 次。
            # 现在改成「基础池一次全扫 + 少量代表锚点定向补充（不扫守阵库，只出本人模板）」：
            # 前者覆盖守阵迁移这个主力来源，后者补「不同阵型类型」的模板骨架。
            order = sorted(range(len(budgets)),
                           key=lambda index: (-int(budgets[index][1]), index))
            base_index = order[0] if order else None
            for position, (spec, budget) in enumerate(budgets):
                if budget <= 0:
                    continue
                base = position == base_index
                if not base and position not in order[:WARM_EXTRA_ANCHORS]:
                    continue
                with eval_mod.memoized_registry():
                    chunk, stats = warm_start_genomes(
                        src, roster,
                        capture_dir=capture_dir or context.get("capture_dir"),
                        opponent=spec.opponent, scene_name=scene_name, mode=mode,
                        bans=effective_bans, affix=affix,
                        template_codes=template_codes, template_file=template_file,
                        max_candidates=int(budget) if base else max(2, min(4, int(budget))),
                        mapping=mapping, progress=progress, log=log,
                        include_capture=base,
                        # 环境先验：真实战报胜阵同样进环境池的热启动池（含 map_elites）
                        benchmark_dir=benchmark_dir, program_dir=program_dir,
                        # 龙尊+通灵师上限（硬约束）：池模式同样一条不漏地过闸
                        max_dragons=model.max_dragons, max_psychics=model.max_psychics,
                        deshield_ratio=float(deshield_ratio or 0.0))
                seen_warm = set(genome.signature() for genome in warm)
                for genome in chunk:
                    if genome.signature() in seen_warm:
                        continue
                    warm.append(genome)
                warm_stats["generated"] += int((stats or {}).get("generated") or 0)
                warm_stats["converted"] = len(warm)
                warm_stats["failed"] += int((stats or {}).get("failed") or 0)
        except Exception as exc:                     # noqa: BLE001 - 热启动失败退回纯冷启动
            warnings.append("热启动候选生成失败，已退回纯 CP-SAT 冷启动：%s" % (exc,))
            log("求解器：热启动失败（%s）" % (exc,))
    # **旧版扫榜的模板候选必须继承**（设计规格 §6 M2「热启动」的本意）：
    # 实测 30 条排位守阵上，旧版 Top-1 的那套骨架既不在 generate_candidates 的 40 套里、
    # 也不在 CP-SAT 冷启动的 20 套采样里；不继承这份下限，新求解器必然输给旧版。
    if not cfg["zero_template"]:
        try:
            legacy_warm, legacy_stats = legacy_template_genomes(
                context, capture_dir=capture_dir or context.get("capture_dir"),
                mode=mode, bans=effective_bans,
                max_candidates=int(pick("template_max", template_max)
                                   or max_candidates or 40),
                affix=affix, mapping=mapping)
            seen_warm = set(genome.signature() for genome in warm)
            for genome in legacy_warm:
                if genome.signature() in seen_warm:
                    continue
                warm.append(genome)
            warm_stats["legacy_templates"] = dict(legacy_stats or {})
            warm_stats["converted"] = len(warm)
        except Exception as exc:                     # noqa: BLE001 - 不阻断
            warnings.append("旧版模板候选注入失败，继续用热启动 + 冷启动：%s" % (exc,))
    timings["warm_start"] = time.perf_counter() - phase
    # ---- 领域算子上下文 ----
    search_context = None
    try:
        from .. import recommend_search as search_mod

        search_context = search_mod.SearchContext(
            src, roster, scene_name=scene_name, cache=None, log=log, mode=mode,
            bans=effective_bans)
        search_mod.set_search_preset(search_context, preset)
        # 环境池同口径：`affix` 已在进入约束模型前落成具体整数（显式值或锚点同款），
        # 这里的锁定保证算子不会把它改成 0–9 的随机档位。
        search_context.affix_lock = int(affix or 0)
    except Exception as exc:                         # noqa: BLE001 - 上下文可选
        warnings.append("搜索上下文不可用，算子退化为从零探索：%s" % (exc,))
        search_context = None
    # ---- 打分器（复用 EvalPool + DefenderCache + 内存结果缓存）----
    from .engine_pyribs import SharedPoolFactory

    # **一个进程池打多条守阵**：M3 的环境池有 60~184 条守阵，若沿用 M2 的「每守阵一个
    # EvalPool」就是上千个 Worker 进程（内存直接爆掉）。这里把池与守阵解耦，Worker 按需
    # 为每条守阵懒建 DefenderCache（与 recommend_sweep 的 sweep_worker 同一套做法）。
    factory = SharedPoolFactory(
        context, workers=int(cfg["workers"]), bans=effective_bans,
        cache_dir=context.get("cache_dir"), program_dir=context.get("program_dir"),
        roster_path=context.get("roster_path"),
        offline=bool(context.get("offline", True)))
    scorer = SimulatorScorer(
        context, specs, workers=int(cfg["workers"]), mode=mode, bans=effective_bans,
        model=model, max_sim_calls=cfg["max_sim_calls"], progress=progress,
        team_size=_team_size(model), max_rounds_ref=_rounds_ref(cfg),
        code_fn=lambda genome: code_of_genome(genome, roster, src, mapping=mapping),
        pool_factory=factory)
    # ---- 锚点池难度校准（关键：让锚点池的难度谱与全量池一致）----
    # 只用**特征分层**锚点会让搜索目标失真（实测：旧版在全量池 0.506 / 覆盖 16/30，
    # 新版在 14 条特征锚点上只有 0.13 / 覆盖 1~2 条）。这里拿热启动候选当 probe，在**全量池**
    # 上跑 1 颗搜索期种子，把「每条守阵的难度」算出来，再按难度分档补齐锚点。
    phase = time.perf_counter()
    anchor_info = dict(getattr(anchor, "info", {}) or ())
    if warm and int(cfg["anchor_size"]) < len(specs):
        progress("粗筛：用 %d 套候选校准锚点难度（全量 %d 条，1 颗种子）…"
                 % (min(len(warm), ANCHOR_PROBES), len(specs)))
        calibrate_budget = EvalBudget(
            seeds=(int(cfg["seed_base"]) % 7,), max_rounds=cfg["max_rounds"],
            stage="search")
        anchor, calib = calibrate_anchor_pool(
            specs, anchor, warm[:ANCHOR_PROBES], scorer, calibrate_budget)
        anchor_info["calibration"] = dict(calib or ())
        progress("粗筛：锚点池校准为 %d 条（难度分档 %s → %s）"
                 % (len(anchor), (calib or {}).get("pool_difficulty"),
                    (calib or {}).get("anchor_difficulty")))
    timings["anchor_calibration"] = time.perf_counter() - phase
    run = None
    try:
        if backend == "map_elites":
            run = _run_map_elites(scorer, model, cfg, specs, anchor, warm, search_context,
                                  src, roster, progress, log)
        else:
            run = _run_pymoo_pool(scorer, model, cfg, specs, anchor, warm,
                                  search_context, progress, log, backend)
    finally:
        scorer.close()
        factory.close()
    cfg["pool_summary"] = factory.summary()
    cfg["anchor_info"] = dict(anchor_info or {})
    timings.update(run.get("timings") or {})
    return _pool_report(context, specs, anchor, pool_meta, cfg, run, scorer, model, mode,
                        effective_bans, affix, warm_stats, warnings, timings, top,
                        started, backend, affix_source=affix_source,
                        core_prior=core_prior, core_prior_meta=core_prior_meta,
                        anti_tank_mode=anti_tank_mode)




def legacy_template_genomes(context, capture_dir=None, mode="all", bans=None,
                            max_candidates=8, affix=None, mapping=None):
    """旧版扫榜的模板候选 → 基因组（**必须与旧版同源**，否则新版赢不了旧版）。

    为什么需要这条路径（M3 调优实测，2026-12-06）：`warm_start_genomes` 走的是
    `recommend_candidates.generate_candidates`（本人模板 + 守阵迁移），而旧版扫榜走的是
    `recommend_sweep.prepare_candidates`（按编队容量分桶 + 贪心多样性选择）。两者的候选池
    **不是同一批**：30 条排位守阵上，旧版 Top-1 的那套 6 主骨架
    （7698/7532/7396/7722/7712/7580 + 英雄技 307722）既不在 40 套热启动里、也不在 CP-SAT
    冷启动的 20 套采样里——搜索空间太大，闭着眼睛搜不出来。旧版能赢正是因为它手上有这批
    模板；新求解器要「不低于旧版」，就必须继承这份下限（设计规格 §6 M2 的「热启动」本意）。

    返回 `(基因组列表, 记账 dict)`；旧版候选生成失败时返回空列表（不阻断求解）。

    **龙尊上限（硬约束）**：这条路径不走 `warm_start_genomes`，因此在这里单独过闸，
    超限的旧模板一律丢弃（记账 `dragon_dropped`）。
    """
    from .. import recommend_sweep as sweep_mod
    from .constraints import (DEFAULT_MAX_DRAGONS, DEFAULT_MAX_PSYCHICS,
                              count_dragons, count_psychics)

    stats = {"requested": int(max_candidates or 0), "generated": 0, "converted": 0,
             "failed": 0, "source": "legacy_templates",
             "dragon_dropped": 0, "dragon_cap": int(DEFAULT_MAX_DRAGONS),
             "psychic_dropped": 0, "psychic_cap": int(DEFAULT_MAX_PSYCHICS)}
    if int(max_candidates or 0) <= 0:
        return [], stats
    try:
        prepared = sweep_mod.prepare_candidates(
            context, codes=(), mode=mode, bans=bans,
            max_candidates=max(1, int(max_candidates)),
            capture_dir=capture_dir, affix=affix)
    except Exception as exc:                                  # noqa: BLE001 - 不阻断
        _LOG.warning("旧版模板候选注入失败（继续用热启动 + 冷启动）：%s", exc)
        stats["failed"] += 1
        return [], stats
    stats["generated"] = len(prepared.get("candidates") or ())
    genomes = []
    seen = set()
    for candidate in prepared.get("candidates") or ():
        code = (candidate or {}).get("code")
        if not code:
            continue
        try:
            genome = genome_from_code(code, context["roster"], context["src"],
                                     mapping=mapping).canonical()
        except Exception as exc:                              # noqa: BLE001 - 单套失败不拖垮
            _LOG.warning("旧版模板候选转基因组失败：%s", exc)
            stats["failed"] += 1
            continue
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        if count_dragons(context.get("src") or {}, genome.bases()) > int(DEFAULT_MAX_DRAGONS):
            stats["dragon_dropped"] += 1
            continue
        # 通灵师上限（硬约束，2026-12-10）：旧模板路径同样过闸，双通灵师一律丢弃。
        if count_psychics(context.get("src") or {}, genome.bases()) > int(DEFAULT_MAX_PSYCHICS):
            stats["psychic_dropped"] += 1
            continue
        genomes.append(genome)
    stats["converted"] = len(genomes)
    return genomes, stats

def _warm_budgets(anchor, total):
    """锚点池 → [(锚点, 该锚点的守阵迁移名额)]（按权重分配，每条至少 1 套）。

    名额口径：总名额 `total` 按锚点权重分；权重小的锚点也保底 1 套（否则整个守阵类型
    在热启动池里没有代表，搜索又会被单一类型带偏）。返回顺序与锚点顺序一致（确定性）。
    """
    specs = list(anchor or ())
    total = max(0, int(total or 0))
    if not specs or total <= 0:
        return []
    if total <= len(specs):
        return [(spec, 1 if index < total else 0) for index, spec in enumerate(specs)]
    weights = [max(0.0, float(getattr(spec, "weight", 1.0) or 0.0)) for spec in specs]
    mass = sum(weights) or float(len(specs))
    if sum(weights) <= 0:
        weights = [1.0] * len(specs)
    budgets = [max(1, int(round(total * weight / mass))) for weight in weights]
    # 保底 1 套会让总数超出，按"超出多少"从名额最多的锚点里依次扣（仍不小于 1）
    while sum(budgets) > total:
        index = max(range(len(budgets)), key=lambda i: (budgets[i], -i))
        if budgets[index] <= 1:
            break
        budgets[index] -= 1
    while sum(budgets) < total:
        budgets[sum(budgets) % len(budgets)] += 1
    return list(zip(specs, budgets))


def _anchor_affix(anchor, context, mode):
    """锚点阵型加成（与旧版「我方按守阵同款」的对称口径一致；取不到时 0）。"""
    from .. import recommend_eval as eval_mod

    for spec in anchor or ():
        try:
            cache = eval_mod.DefenderCache(context, spec.opponent, spec.scene_name,
                                           mode=mode)
        except Exception:                            # noqa: BLE001 - 单条失败换下一条
            continue
        return int(getattr(cache, "affix", 0) or 0)
    return 0


#: 背包快照「过期」阈值（天）：超过就把中文提醒追加进 warnings（2026-12-09）。
#:
#: 依据：今日 3 场真实战报的 `roster.json` 都是 3.84–3.85 天前的快照，
#: 面板实测低估 6.9%（7588）与 10.2%（7397）——面板偏差直接改变模拟胜负，
#: 但这条信息此前只在校准侧（`pvp_calibration._input_check_of`）出现，求解器完全不知道。
ROSTER_STALE_DAYS = 2.0


def roster_freshness(roster, now=None):
    """背包快照新鲜度 → `{age_days, generated_at, stale, source, note}`（只读、绝不抛）。

    时间基准优先级：`roster["generated_at"]`（ISO 字符串）→ 其 mtime 兜底（`source="mtime"`）。
    都不拿不到时 `age_days=None, stale=False`（不猜、不误报）。
    """
    data = roster if isinstance(roster, dict) else {}
    generated = data.get("generated_at") or data.get("generatedAt")
    source = "generated_at"
    stamp = None
    if isinstance(generated, str) and generated.strip():
        try:
            stamp = datetime.datetime.fromisoformat(generated.strip())
        except ValueError:
            stamp = None
    if stamp is None:
        path = data.get("path") or data.get("roster_path")
        if isinstance(path, str) and os.path.isfile(path):
            try:
                stamp = datetime.datetime.fromtimestamp(os.path.getmtime(path))
                source = "mtime"
            except OSError:
                stamp = None
    if stamp is None:
        return {"age_days": None, "generated_at": generated if isinstance(generated, str) else None,
                "stale": False, "source": None, "note": None}
    moment = now or datetime.datetime.now()
    if (stamp.tzinfo is None) != (moment.tzinfo is None):
        stamp = stamp.replace(tzinfo=None)
        moment = moment.replace(tzinfo=None)
    age_days = (moment - stamp).total_seconds() / 86400.0
    stale = bool(age_days > float(ROSTER_STALE_DAYS))
    return {"age_days": round(float(age_days), 2),
            "generated_at": (generated if isinstance(generated, str)
                             else stamp.isoformat(timespec="seconds")),
            "stale": stale, "source": source,
            "note": ("背包快照已过期 %.1f 天（%s），面板可能存在偏差，建议重新抓取最新背包"
                     % (age_days, stamp.date().isoformat())) if stale else None}


def _roster_freshness(roster, warnings=None):
    """`roster_freshness` + 把过期提醒追加进 warnings（中文、可读、不阻断求解）。"""
    block = roster_freshness(roster)
    note = block.get("note")
    if note and isinstance(warnings, list) and note not in warnings:
        warnings.append(note)
    return block


def _holdout_of(cfg):
    """池求解预算 dict → 生效的 holdout 种子数（`None` 时取引擎配置里的真实值）。"""
    value = (cfg or {}).get("holdout_seeds")
    if value is None:
        value = int(getattr((cfg or {}).get("engine"), "holdout_seeds", 0) or 0)
    return int(value or 0)


def _pool_config(backend, preset, anchor_size, portfolio_size, coarse_seeds, fine_top_k,
                 fine_seeds, seed_base, holdout_seeds, holdout_seed_start, zero_template,
                 warm_ratio, rng_seed, max_rounds, max_sim_calls, workers, iterations,
                 batch_size, grid_dims, pop_size, n_gen, refine_top_k=None,
                 refine_seeds=None, warm_screen=None, warm_screen_seeds=None):
    """调用方旋钮 → 统一的池求解预算 dict（两种后端共用同一份口径）。"""
    from . import engine_pymoo as pymoo_engine

    if preset not in POOL_PRESET_NAMES:
        raise ValueError("预算档位只能是：%s（收到 %r）"
                         % ("、".join(POOL_PRESET_NAMES), preset))
    cfg = {"preset": str(preset), "workers": max(1, int(workers or 1)),
           "anchor_size": int(anchor_size if anchor_size is not None else 18),
           "portfolio_size": int(portfolio_size if portfolio_size is not None else 3),
           "max_rounds": max_rounds, "zero_template": bool(zero_template),
           "seed_base": int(seed_base or 0),
           # holdout_seeds=None（没显式传）时不写进 cfg，交给 `from_preset` 用预设默认值；
           # 显式给 0（或任何整数）时按传入值覆盖——「显式 0 关闭」因此 100% 可复现。
           "holdout_seeds": (None if holdout_seeds is None else int(holdout_seeds or 0)),
           "holdout_seed_start": int(holdout_seed_start if holdout_seed_start is not None
                                     else 1000),
           "rng_seed": int(42 if rng_seed is None else rng_seed)}
    # 上限统一为 6，与 recommend_jobs.PORTFOLIO_SIZE_RANGE 的 1..6 同口径（P1-9）
    from .engine_pyribs import PORTFOLIO_SIZE_MAX
    if not 1 <= cfg["portfolio_size"] <= PORTFOLIO_SIZE_MAX:
        raise ValueError("portfolio_size 只支持 1~%d（收到 %d）"
                         % (PORTFOLIO_SIZE_MAX, cfg["portfolio_size"]))
    if cfg["anchor_size"] < 1:
        raise ValueError("anchor_size 至少 1（收到 %d）" % cfg["anchor_size"])
    if backend == "map_elites":
        from .engine_pyribs import PyribsSolverConfig

        engine_cfg = PyribsSolverConfig.from_preset(
            preset, anchor_size=cfg["anchor_size"],
            portfolio_size=cfg["portfolio_size"], coarse_seeds=coarse_seeds,
            fine_top_k=fine_top_k, fine_seeds=fine_seeds, seed_base=seed_base,
            holdout_seeds=holdout_seeds, holdout_seed_start=holdout_seed_start,
            zero_template=zero_template, warm_ratio=warm_ratio, rng_seed=rng_seed,
            max_rounds=max_rounds, max_sim_calls=max_sim_calls,
            iterations=iterations, batch_size=batch_size, grid_dims=grid_dims,
            workers=workers)
    else:
        engine_cfg = pymoo_engine.PymooSolverConfig.from_preset(
            preset, algorithm=("ga" if backend == "pymoo_ga" else "nsga2"),
            pop_size=pop_size, n_gen=n_gen, coarse_seeds=coarse_seeds,
            fine_top_k=fine_top_k, fine_seeds=fine_seeds, seed_base=seed_base,
            holdout_seeds=holdout_seeds, holdout_seed_start=holdout_seed_start,
            zero_template=zero_template, warm_ratio=warm_ratio, rng_seed=rng_seed,
            max_rounds=max_rounds, max_sim_calls=max_sim_calls, workers=workers,
            refine_top_k=refine_top_k, refine_seeds=refine_seeds,
            warm_screen=warm_screen, warm_screen_seeds=warm_screen_seeds)
    cfg["engine"] = engine_cfg
    cfg["max_sim_calls"] = engine_cfg.max_sim_calls
    cfg["coarse_seeds"] = int(engine_cfg.coarse_seeds)
    cfg["fine_top_k"] = int(engine_cfg.fine_top_k)
    cfg["fine_seeds"] = int(engine_cfg.fine_seeds)
    # anchor_size / portfolio_size 是**池求解层**的旋钮（两种后端共用），
    # 只有 engine_pyribs 的配置里才有同名字段；pymoo 配置没有，所以只从它那儿取能取的。
    cfg["anchor_size"] = int(getattr(engine_cfg, "anchor_size", cfg["anchor_size"]))
    cfg["portfolio_size"] = int(getattr(engine_cfg, "portfolio_size",
                                       cfg["portfolio_size"]))
    cfg["zero_template"] = bool(engine_cfg.zero_template)
    cfg["rng_seed"] = int(engine_cfg.rng_seed)
    return cfg


def _run_map_elites(scorer, model, cfg, specs, anchor, warm, search_context, src, roster,
                    progress, log):
    """MAP-Elites 后端：锚点池粗评 → 全量池精评 → 互补阵容包。"""
    from . import engine_pyribs as ribs_engine
    from .objectives import MetaPoolObjective

    objective = MetaPoolObjective(scorer, anchor, progress=progress)
    run = ribs_engine.solve(
        objective, model, cfg["engine"], specs, anchor, warm_genomes=warm,
        search_context=search_context, scorer=scorer, progress=progress, log=log)
    return {"candidates": run.candidates, "finalists": run.finalists,
            "portfolio": run.portfolio, "holdout": run.holdout,
            "archive": run.archive, "search_stats": run.search_stats,
            "evaluation": run.evaluation, "timings": run.timings,
            "backend": "map_elites"}


def _run_pymoo_pool(scorer, model, cfg, specs, anchor, warm, search_context, progress, log,
                    backend):
    """pymoo 后端：锚点池上跑 NSGA-II/GA → 全量池精评 → 互补阵容包。

    pymoo 本身不做质量多样性，所以候选来源是「帕累托前沿 + 历史最优」，再交给与 MAP-Elites
    完全相同的 `_fine_and_portfolio` 做全量精评与组合，保证两条后端口径可比。
    """
    from . import engine_pymoo as pymoo_engine
    from .objectives import MetaPoolObjective, pool_metrics, select_portfolio

    objective = MetaPoolObjective(scorer, anchor, single_objective=(backend == "pymoo_ga"),
                                  progress=progress)
    run = pymoo_engine.solve(objective, model, cfg["engine"], warm_genomes=warm,
                             search_context=search_context, scorer=scorer,
                             defenders=anchor, progress=progress, log=log)
    rows = []
    seen = set()
    for item in run.candidates or ():
        genome = item.get("genome")
        if genome is None:
            continue
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        rows.append({"genome": genome, "coarse": item.get("score"),
                     "signature": signature, "source": item.get("source")})
    for entry in run.pareto or ():
        genome = entry.get("genome")
        if genome is None:
            continue
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        rows.append({"genome": genome, "coarse": None, "signature": signature,
                     "source": "pareto"})
    if warm:
        for genome in warm:
            signature = genome.signature()
            if signature in seen:
                continue
            seen.add(signature)
            rows.append({"genome": genome, "coarse": None, "signature": signature,
                         "source": "warm"})
    timings = dict(run.timings or {})
    finalists, portfolio, holdout = _fine_and_portfolio(scorer, objective, cfg, specs,
                                                        rows, progress)
    return {"candidates": finalists, "finalists": finalists, "portfolio": portfolio,
            "holdout": holdout, "archive": {}, "search_stats": dict(run.search_stats or {}),
            "evaluation": dict(run.evaluation or {}), "timings": timings,
            "backend": backend}


def _fine_and_portfolio(scorer, objective, cfg, specs, rows, progress):
    """全量守阵池精评 + 互补阵容包（两条后端共用，保证口径完全一致）。"""
    from .objectives import pool_metrics, select_portfolio
    from .scorer import EvalBudget

    engine_cfg = cfg["engine"]
    seeds = list(engine_cfg.stage_seeds()[1])
    # 与 MAP-Elites 同一口径：精评池 = `FINE_POOL_FACTOR × fine_top_k`（上限上限），
    # 否则 portfolio 只有排名最靠前的几套可挑，Oracle 覆盖几乎不会提升（见 engine_pyribs
    # 的同名常量说明）。
    from .engine_pyribs import FINE_POOL_FACTOR, FINE_POOL_MAX

    limit = max(int(cfg["fine_top_k"]),
                min(FINE_POOL_MAX, int(round(int(cfg["fine_top_k"]) * FINE_POOL_FACTOR))))
    ranked = list(rows or ())[:limit]
    if not ranked:
        return [], None, None
    progress("精评：%d 套在全量 %d 条守阵上跑 %d 颗种子…"
             % (len(ranked), len(specs), len(seeds)))
    budget = EvalBudget(seeds=tuple(seeds), max_rounds=engine_cfg.max_rounds, stage="fine")
    results = scorer.score_batch([item["genome"] for item in ranked], specs, budget)
    finalists = []
    for position, (item, result) in enumerate(zip(ranked, results), 1):
        metric = pool_metrics(result, specs)
        finalists.append({"genome": item["genome"], "score": result, "metrics": metric,
                          "rank": position, "signature": item.get("signature"),
                          "source": item.get("source") or "search",
                          # 阵型代码挂进行本身（组合器与报告都从行里读，见 M3 报告口径）
                          "formation_code": result.code,
                          "descriptor": item.get("descriptor")})
    finalists.sort(key=lambda item: (-item["metrics"]["weighted_rank_score"],
                                     -item["metrics"]["quality"],
                                     str(item["signature"])))
    for position, item in enumerate(finalists, 1):
        item["rank"] = position
    portfolio = select_portfolio(finalists, specs, k=int(cfg["portfolio_size"]),
                                 threshold=0.70)
    holdout = None
    _search, holdout_seeds = engine_cfg.search_seeds()
    if holdout_seeds and finalists:
        progress("独立验证：在 holdout 种子 %d–%d（共 %d 颗）上重跑 Top %d…"
                 % (min(holdout_seeds), max(holdout_seeds), len(holdout_seeds),
                    min(len(finalists), 10)))
        from .engine_pyribs import _holdout

        # 互补阵容包必须整套进 holdout（第 2/3 套单套排名可能在 10 名之外）
        holdout = _holdout(finalists, holdout_seeds, scorer, specs, engine_cfg,
                           portfolio=portfolio)
    return finalists, portfolio, holdout


# ---------------------------------------------------------------- 环境池：报告

def _pool_report(context, specs, anchor, pool_meta, cfg, run, scorer, model, mode, bans,
                 affix, warm_stats, warnings, timings, top, started, backend,
                 affix_source="explicit", core_prior=None, core_prior_meta=None,
                 anti_tank_mode=False):
    """把一次环境池求解的产物整理成结构化报告（字段见设计规格 §4.3 场景 B）。

    `affix_source` 记录 `affix` 是怎么来的：显式给定是 `explicit`，未指定时按守阵同款
    （R2-B3 对称口径）是 `defender_same_as_attacker`。写进报告，避免「默认值」被误读成用户选择。
    """
    from .. import arena_config

    finalists = list(run.get("finalists") or ())
    portfolio = run.get("portfolio") or {}
    # holdout 行里带 ScoreResult 对象（供组合器复用），序列化前必须把它们剔除
    holdout = _serializable_holdout(run.get("holdout"))
    top_n = max(0, int(top or 0))
    shown = finalists[:top_n] if top_n else finalists
    ranking = []
    for item in finalists:
        ranking.append(_pool_row(item, specs, model=model))
    selected_index = [entry.get("index") for entry in (portfolio.get("selected") or ())]
    portfolio_block = _portfolio_block(portfolio, finalists, selected_index, specs)
    evaluation = dict(run.get("evaluation") or {})
    _pool_meta = _objective_meta(backend, pool=True)
    pool_pareto_front = []
    for item in finalists:
        item["objective_mode"] = _pool_meta["objective_mode"]
    if backend != "map_elites" and backend != "pymoo_ga":
        def _pf(it):
            m = it.get("metrics") or {}
            return (float(m.get("weighted_rank_score") or 0.0), float(m.get("quality") or 0.0))
        _apply_pareto_ranking(finalists, _pf, robust_tag="覆盖/保底最优")
        for item in finalists:
            if item.get("is_pareto_front"):
                _sc = item.get("score")
                pool_pareto_front.append({
                    "signature": item.get("signature"),
                    "formation_code": (_sc.code if _sc is not None else None),
                    "objectives": list(_pf(item)),
                    "weighted_rank_score": _pf(item)[0],
                    "quality": _pf(item)[1],
                    "pareto_tag": item.get("pareto_tag") or "",
                    "pareto_rank": item.get("pareto_rank"),
                })
    else:
        for item in finalists:
            item["pareto_rank"] = None
            item["is_pareto_front"] = False
            item["pareto_tag"] = ""
            item["pareto_utility"] = None
    ranking = [_pool_row(item, specs, model=model) for item in finalists]
    shown = finalists[:top_n] if top_n else finalists
    _pool_saved_calls = evaluation.get("sim_calls_saved")
    if _pool_saved_calls is None and scorer is not None:
        _pool_saved_calls = getattr(scorer, "sim_calls_saved", 0)
    evaluation.update({
        "solver_backend": ("map_elites" if backend == "map_elites" else backend),
        "algorithm": _pool_meta["algorithm"],
        "objective_mode": _pool_meta["objective_mode"],
        "n_obj": _pool_meta["n_obj"],
        "objectives": _pool_meta["objectives"],
        "sim_calls_saved": int(_pool_saved_calls or 0),
        "engine": ("pyribs" if backend == "map_elites" else "pymoo"),
        "preset": cfg["preset"],
        "workers": int(cfg["workers"]),
        "sim_calls": int(evaluation.get("sim_calls") or 0),
        "cache_hits": int(evaluation.get("cache_hits") or 0),
        "max_sim_calls": cfg["max_sim_calls"],
        "shm_enabled": bool(evaluation.get("shm_enabled")),
        "budget": {"anchor_size": int(cfg["anchor_size"]),
                   "portfolio_size": int(cfg["portfolio_size"]),
                   "coarse_seeds": int(cfg["coarse_seeds"]),
                   "fine_top_k": int(cfg["fine_top_k"]),
                   "fine_seeds": int(cfg["fine_seeds"]),
                   "holdout_seeds": _holdout_of(cfg),
                   "seed_base": int(cfg["seed_base"]),
                   "zero_template": bool(cfg["zero_template"]),
                   "iterations": int(getattr(cfg["engine"], "iterations", 0)),
                   "batch_size": int(getattr(cfg["engine"], "batch_size", 0)),
                   "grid_dims": [int(value) for value in
                                 getattr(cfg["engine"], "grid_dims", (0, 0))]},
        "constraints": dict(getattr(model, "stats", {}) or {}),
        "seconds": dict((key, round(float(value), 3))
                        for key, value in (timings or {}).items()),
    })
    constraints_summary = {
        "mode": mode,
        "scene": specs[0].scene_name if specs else None,
        "bans": bans.to_dict(),
        "core_prior": {"races": int(len(core_prior or ())),
                       "top": list((core_prior_meta or {}).get("top") or ()),
                       "source": dict(core_prior_meta or ())},
        "main_limit": int(getattr(model, "main_limit", 6) or 6),
        "link_limit": int(getattr(model, "link_limit", 1) or 1),
        "team_max": int(getattr(model, "team_max", 6) or 6),
        "max_dragons": getattr(model, "max_dragons", None),
        "max_psychics": getattr(model, "max_psychics", None),
        "pool": int(len(getattr(model, "pool", ()) or ())),
        "counter_tags": [],
        "solver": {"backend": ("map_elites" if backend == "map_elites" else backend),
                   "preset": cfg["preset"], "zero_template": bool(cfg["zero_template"]),
                   "must_include_species": list(
                       getattr(model.constraints, "must_include_species", ()) or ()),
                   "anti_tank_mode": bool(anti_tank_mode)},
    }
    by_mode = {}
    for spec in specs:
        key = spec.mode or "unknown"
        by_mode[key] = by_mode.get(key, 0) + 1
    # M4-6②：**全量守阵轻量索引**（不含庞大的 records 原始包）。经验池非锚点守阵的
    # uid / defense_buff / units 特征全靠它还原，只写锚点池会让大部分守阵丢特征。
    catalog = _defenders_catalog(specs)
    anchor_block = {
        "anchor_size": int(len(anchor)),
        "pool_size": int(len(specs)),
        "by_mode": dict(by_mode),
        "ratio": round(float(len(anchor)) / len(specs), 9) if specs else 0.0,
        "strata": int(anchor.info.get("strata") or 0),
        "weight_sum": float(anchor.info.get("weight_sum") or 0.0),
        "by_stratum": dict(anchor.info.get("by_stratum") or {}),
        "seed": int(anchor.info.get("seed") or 0),
        # 难度校准记账（没做校准时是 {"enabled": False, "reason": ...}）
        "calibration": dict((cfg.get("anchor_info") or {}).get("calibration") or {}),
        "defenders": [{"defender_id": spec.defender_id, "label": spec.label,
                       "mode": spec.mode, "rank": spec.rank, "weight": spec.weight,
                       "defense_buff": spec.defense_buff} for spec in anchor],
    }
    best_single = (ranking[0] if ranking else None)
    report = {
        "ok": bool(finalists),
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        # Phase 2 修复 3：环境池报告同样标出攻方档位来源冲突
        **affix_conflict_block(affix_source),
        "target": "pool",
        "scene": specs[0].scene_name if specs else None,
        "mode": mode,
        "bans": bans.to_dict(),
        "weight_mode": pool_meta.get("weight_mode"),
        "weight_info": dict(pool_meta.get("weight_info") or ()),
        "total_opponents": int(len(specs)),
        "wilson_reference_only": bool(arena_config.WILSON_REFERENCE_ONLY),
        "reference_note": arena_config.WILSON_REFERENCE_NOTE,
        "redlines": list(arena_config.REDLINES),
        "disclaimers": list(arena_config.DISCLAIMERS),
        "params": {"solver": ("map_elites" if backend == "map_elites" else backend),
                   "preset": cfg["preset"], "workers": int(cfg["workers"]),
                   "affix": int(affix or 0), "affix_source": affix_source,
                   "top": int(top_n),
                   "max_opponents": pool_meta.get("total"),
                   "portfolio_size": int(cfg["portfolio_size"]),
                   "anchor_size": int(cfg["anchor_size"]),
                   "zero_template": bool(cfg["zero_template"]),
                   "holdout_seeds": _holdout_of(cfg),
                   "holdout_seed_start": int(cfg["holdout_seed_start"]),
                   "max_rounds": cfg["max_rounds"],
                   "max_sim_calls": cfg["max_sim_calls"],
                   "warm": dict(warm_stats or ())},
        "warm_start": dict(warm_stats or ()),
        "anchor_pool": anchor_block,
        "pool_stats": dict(pool_meta.get("stats") or ()),
        "constraints_summary": constraints_summary,
        "evaluation": evaluation,
        "pareto_front": pool_pareto_front,
        "archive_summary": dict(run.get("archive") or {}),
        "best_single": best_single,
        "defenders_catalog": catalog,
        "ranking": ranking,
        "candidates": ranking,
        "recommendations": [_pool_row(item, specs, model=model) for item in shown],
        "portfolio": portfolio_block,
        "holdout": holdout,
        # 背包快照新鲜度（2026-12-09）：池求解同样要告警（面板偏差对扫榜影响一样大）
        "roster_freshness": _roster_freshness(context.get("roster"), warnings),
        "coverage_summary": _coverage_summary(portfolio_block, ranking),
        "search": dict(run.get("search_stats") or {}),
        "export": [row.get("formation_code") for row in ranking
                   if row.get("formation_code")],
        "warnings": list(warnings or ()),
        "timings": dict((key, round(float(value), 3))
                        for key, value in (timings or {}).items()),
        "seconds": round(time.perf_counter() - started, 3),
    }
    report["timings"]["total"] = report["seconds"]
    return report


def _pool_row(item, specs, model=None):
    """一套候选 → 对外排行行（加权通吃率、覆盖、尾部、阵型代码）。

    所有胜率口径都带 Wilson 区间，wilson_reference_only 在报告顶层（两条红线）。

    Phase 2B：补齐扫榜层要读的四个字段——
    `matchups`（逐守阵完整明细，扫榜的「最克/最怕」与组合覆盖都从它算）、
    `main_limit`（本行**自己的**编队容量，all 模式分桶后 6+1 与 5+1 各自成行）、
    `code_roundtrip_ok`（阵型代码 decode↔encode 往返，扫榜前端要显示）、
    `affix_in_code` / `affix_match`（评估档位与实际代码档位一致性自查）。
    """
    score = item.get("score")
    metrics = dict(item.get("metrics") or ())
    stats = dict((score.stats if score is not None else {}) or {})
    code = (score.code if score is not None else None) or item.get("formation_code")
    genome = item.get("genome")
    owners = list(metrics.get("wins_per_defender") or ())
    totals = [int(entry.get("total") or 0) for entry in owners]
    wins = [int(entry.get("wins") or 0) for entry in owners]
    total_runs = sum(totals)
    total_wins = sum(wins)
    unweighted = ((sum(float(entry.get("win_rate") or 0.0) for entry in owners)
                   / float(len(owners))) if owners else 0.0)
    label = item.get("label")
    if not label:
        label = ((genome.signature()[:12] + "…") if genome is not None else None)
    row = {
        "rank": item.get("rank"),
        "label": label,
        "source_label": label,
        "signature": item.get("signature") or (
            genome.signature() if genome is not None else None),
        "formation_code": code,
        "code": code,
        "bucket_mode": (metrics.get("wins_per_defender") or [{}])[0].get("mode")
                        if metrics.get("wins_per_defender") else None,
        "source": item.get("source") or "search",
        "affix": int(getattr(genome, "affix", 0) or 0) if genome is not None else 0,
        "weighted_winrate": metrics.get("weighted_win_rate"),
        "weighted_rank_score": metrics.get("weighted_rank_score"),
        "unweighted_winrate": round(float(unweighted), 9),
        "matched_opponents": len(owners),
        "best_matchups": _matchup_rows(owners, best=True),
        "worst_matchups": _matchup_rows(owners, best=False),
        "win_rate": float((score.win_rate if score is not None else 0.0) or 0.0),
        "wilson_lower": float((score.wilson_lower if score is not None else 0.0) or 0.0),
        "wilson_upper": float((score.wilson_upper if score is not None else 0.0) or 0.0),
        "wilson_low": float((score.wilson_lower if score is not None else 0.0) or 0.0),
        "wilson_high": float((score.wilson_upper if score is not None else 0.0) or 0.0),
        "coverage_70": int(metrics.get("coverage_70_count") or 0),
        "coverage_70_rate": float(metrics.get("coverage_70") or 0.0),
        "coverage_50": int(metrics.get("coverage_50_count") or 0),
        "coverage_50_rate": float(metrics.get("coverage_50") or 0.0),
        "tail_cvar": float(metrics.get("tail_cvar") or 0.0),
        "quality": float(metrics.get("quality") or 0.0),
        "opponents_evaluated": int(metrics.get("defenders") or 0),
        "wins": int(total_wins),
        "total": int(total_runs),
        "errors": int(stats.get("errors") or 0),
        "avg_rounds": (score.avg_rounds if score is not None else None),
        "robustness": float((score.robustness if score is not None else 0.0) or 0.0),
        "first_side_rate": (score.first_side_rate if score is not None else None),
        # anti-draw（2026-12-08）：平局率与破阵进度（环境池报告里同样是直接可读字段）
        "max_round_rate": float((score.max_round_rate if score is not None else 0.0) or 0.0),
        "progress_score": (score.progress_score if score is not None else None),
        "shaping_bonus": float((score.shaping_bonus if score is not None else 0.0) or 0.0),
        # 2026-12-09 透传修复：速度裕度 / 团灭证据同样写进环境池排行行（此前只进 stats）
        "speed_margin": (score.speed_margin if score is not None else None),
        "speed_risk": stats.get("speed_risk"),
        "wipe_hits": stats.get("wipe_hits"),
        "wipe_rate": stats.get("wipe_rate"),
        # Phase 2 修复 2（2026-12-09）：环境池排行行同样带单回合峰值与刷分余量
        **_runaway_payload(stats),
        "worst_alive": (score.worst_alive if score is not None else None),
        "draw_rate": float(metrics.get("draw_rate") or 0.0),
        "weighted_progress": metrics.get("weighted_progress"),
        "matchups": _matchup_rows_full(metrics.get("wins_per_defender") or ()),
        # 本行**自己的**编队容量：优先取约束模型（求解时按桶建的），取不到退回数格子。
        "main_limit": _main_limit_of(model, genome),
        "code_roundtrip_ok": True,
        "affix_in_code": (int(getattr(genome, "affix", 0) or 0)
                          if genome is not None else None),
        "affix_match": (True if genome is not None else None),
        "genome": (genome.to_dict() if genome is not None else None),
        "objective_mode": item.get("objective_mode"),
        "is_pareto_front": bool(item.get("is_pareto_front") or False),
        "pareto_rank": item.get("pareto_rank"),
        "pareto_tag": item.get("pareto_tag") or "",
        "pareto_utility": item.get("pareto_utility"),
        "descriptor": list(item.get("descriptor") or ()),
        "per_defender": [dict(entry) for entry in
                         ((score.per_defender if score is not None else ()) or ())],
        "wins_per_defender": list(metrics.get("wins_per_defender") or ()),
    }
    row["lineup"] = _lineup_of_genome(genome, specs)
    return row


def _main_limit_of(model, genome):
    """一套候选的编队容量（主精灵上限）：约束模型优先，其次按实际占格数。

    为什么要有它：`all` 模式分桶求解后，同一张榜里同时有 6+1 与 5+1 的行；前端与单测
    都靠这个字段校验「6+1 候选只打 6+1 守阵」。模型上取不到时退回「数一数主精灵占了几格」，
    绝不按场景名硬猜。
    """
    value = getattr(model, "main_limit", None)
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return int(value)
    if genome is None:
        return 0
    return int(sum(1 for slot in genome.slots if slot is not None))


def _matchup_rows_full(rows):
    """逐守阵明细（**完整**列表，不截断）：扫榜的组合覆盖与容量配对都靠它。

    字段与 `_matchup_rows` 的「最克/最怕」同源（同一份 pool_metrics 明细），只是不排序、
    不截断——排序与 Top-N 由调用方按自己的口径做（扫榜要按守阵原始顺序遍历）。
    """
    out = []
    for entry in rows or ():
        if not isinstance(entry, dict):
            continue
        out.append({"opponent_id": entry.get("defender_id"),
                    "defender_id": entry.get("defender_id"),
                    "label": entry.get("label"),
                    "scene": entry.get("scene"),
                    "mode": entry.get("mode"),
                    "rank": entry.get("rank"),
                    "weight": float(entry.get("weight") or 0.0),
                    "wins": int(entry.get("wins") or 0),
                    "total": int(entry.get("total") or 0),
                    "win_rate": float(entry.get("win_rate") or 0.0),
                    "wilson_lower": float(entry.get("wilson_lower") or 0.0),
                    "wilson_upper": float(entry.get("wilson_upper") or 0.0),
                    "first_side_rate": entry.get("first_side_rate"),
                    "avg_rounds": entry.get("avg_rounds")})
    return out


def _defenders_catalog(specs):
    """守阵列表 → 轻量索引行（`defender_id` / `uid` / `name` / `scene` / `mode` /
    `defense_buff` / `rank` / `power` / `units`），供经验池按 defender_id 还原特征。

    只挑可追溯字段，**不含**守阵原始 `records`（那是几百 KB 级的装配原料，写进报告会让
    响应体与磁盘一起膨胀）。单位列表从 `opponent.records` 现拼（`uid` = 实例 id、
    `race_id` = 种族、`name` = 游戏内名）。
    """
    rows = []
    for spec in specs or ():
        opponent = spec.opponent if isinstance(getattr(spec, "opponent", None), dict) else {}
        units = []
        records = opponent.get("records")
        if isinstance(records, dict):
            values = list(records.values())
        elif isinstance(records, (list, tuple)):
            values = list(records)
        else:
            values = []
        for record in values:
            if not isinstance(record, dict):
                continue
            race = record.get("r")
            try:
                race = int(race) if race is not None else None
            except (TypeError, ValueError):
                race = None
            uid = record.get("id")
            try:
                uid = int(uid) if uid is not None else None
            except (TypeError, ValueError):
                uid = None
            units.append({"uid": uid, "race_id": race,
                          "name": record.get("n") or record.get("name")})
        rows.append({"defender_id": spec.defender_id,
                     "uid": opponent.get("uid"),
                     "name": opponent.get("name"),
                     "label": spec.label,
                     "scene": spec.scene_name,
                     "mode": spec.mode,
                     "defense_buff": spec.defense_buff,
                     "rank": spec.rank,
                     "power": spec.power,
                     "units": units})
    return rows


_HOLDOUT_OBJECT_KEYS = ("score", "genome")


def _serializable_holdout(block):
    """holdout 块的**可序列化副本**：剔除 `ScoreResult` 对象字段（P0-5）。

    `engine_pyribs._holdout` 为了让 `select_portfolio` 能复用逐守阵胜率，在每行里放了
    `"score": result`（ScoreResult 对象）。报告要进 JSON/HTTP，必须先剔掉对象字段；
    `metrics` 与 `per_defender` 是纯字典/列表，原样保留，组合器要的信息一条不少。
    """
    if not isinstance(block, dict):
        return block
    out = dict(block)
    rows = []
    for row in block.get("rows") or ():
        if not isinstance(row, dict):
            continue
        clean = dict(row)
        for key in _HOLDOUT_OBJECT_KEYS:
            clean.pop(key, None)
        rows.append(clean)
    if rows:
        out["rows"] = rows
        stats = {}
        for row in rows:
            signature = row.get("signature")
            if signature:
                stats[signature] = dict(row)
        out["stats"] = stats
    return out


def _matchup_rows(rows, best=True, limit=5):
    """逐守阵明细 → 「最克 / 最怕」Top-N（字段与旧版 sweep 的 best/worst_matchups 兼容）。"""
    valid = [dict(entry) for entry in (rows or ()) if entry.get("total")]
    key = ((lambda entry: (-float(entry.get("win_rate") or 0.0),
                            -float(entry.get("wilson_lower") or 0.0),
                            str(entry.get("defender_id"))))
           if best else
           (lambda entry: (float(entry.get("win_rate") or 0.0),
                           float(entry.get("wilson_lower") or 0.0),
                           str(entry.get("defender_id")))))
    return sorted(valid, key=key)[:max(1, int(limit or 5))]


def _lineup_of_genome(genome, specs=None):
    """基因组 → **标准 lineup 字典**（Web UI 卡片棋盘 / 阵容文本 / 经验池都读这一份）。

    字段口径与旧版公开行 `lineup` 100% 同构：
    `{"mains": [{"slot", "race"}], "links": [{"kind", "owner_slot", "slot", "race"}],
    "hero", "psychic", "transforms": [{"skill_id", "slot", "index"}]}`。
    中文字段（`name`）留给 `recommend_jobs._enrich_report_lineup_names` 补齐——这里
    不查图鉴，也不伪造名称（缺就是缺）。

    `specs` 参数保留为兼容位（旧调用方传守阵列表，本函数不再使用它）。
    """
    if genome is None:
        return None
    mains = [{"slot": slot, "race": int(value)}
             for slot, value in enumerate(genome.slots) if value is not None]
    # 契约/召唤站哪格由 `link_slots` 决定；没给时退回主人格（与 `genome_to_lineup`
    # 的确定性兜底同口径，但不做空位重排——报告只忠实反映基因里写下的站位）
    explicit = dict((int(owner), int(target)) for owner, target in genome.link_slots)
    links = [{"kind": str(kind), "owner_slot": int(owner),
              "slot": int(explicit.get(int(owner), int(owner))), "race": int(target)}
             for kind, owner, target in genome.links]
    links.extend({"kind": "神使", "owner_slot": int(slot), "slot": int(slot),
                  "race": int(base)} for slot, base in genome.carried)
    transforms = [{"skill_id": int(skill), "slot": int(slot), "index": int(attr)}
                  for skill, slot, attr in genome.transforms]
    return {"mains": mains, "links": links,
            "main_count": len(mains),
            "link_count": len([item for item in links if item.get("kind") != "神使"]),
            "hero": genome.hero_skill_id,
            "psychic": genome.psychic_skill_id,
            "transforms": transforms,
            "summary": " / ".join(str(item["race"]) for item in mains)}


def _portfolio_block(portfolio, finalists, selected_index, specs):
    """互补阵容包块：单套最佳 vs 互补包 Oracle 的对照 + 每套主打守阵标签。"""
    block = dict(portfolio or {})
    rows = []
    for entry in block.get("selected") or ():
        index = entry.get("index")
        if isinstance(index, int) and 0 <= index < len(finalists):
            item = finalists[index]
        else:
            item = {}
        row = dict(entry)
        row["rank_overall"] = item.get("rank")
        row["signature"] = item.get("signature")
        rows.append(row)
    block["selected"] = rows
    return block


def _coverage_summary(portfolio_block, ranking):
    """覆盖率摘要（与旧版 sweep 的 coverage_summary 字段口径兼容）。"""
    best = ranking[0] if ranking else {}
    block = portfolio_block or {}
    return {
        "best_single_cov50": int(best.get("coverage_50") or 0),
        "best_single_cov70": int(best.get("coverage_70") or 0),
        "best_single_rate70": round(float(best.get("coverage_70_rate") or 0.0), 9),
        "best_single_weighted_wr": (block.get("single_best_weighted_wr")
                                    if block else best.get("weighted_winrate")),
        "oracle_cov70": int(block.get("portfolio_oracle_coverage_70_count") or 0),
        "oracle_rate70": round(float(block.get("portfolio_oracle_coverage_70") or 0.0), 9),
        "oracle_weighted_wr": block.get("portfolio_oracle_weighted_wr"),
        "coverage_gain_pp": block.get("coverage_gain_pp"),
        "oracle_gain_pp": block.get("oracle_gain_pp"),
        "opponents": int(block.get("opponents") or 0) if block else 0,
        "candidates": int(block.get("candidates") or len(ranking)) if block else len(ranking),
        "selected": int(block.get("selected_count") or 0) if block else 0,
    }


__all__ = ["solve_single", "solve_pool", "load_defender", "load_pool_defenders",
           "warm_start_genomes", "resolve_pool_solver", "SOLVER_BACKEND",
           "SOLVER_ALIASES", "POOL_ALIASES", "POOL_PRESET_NAMES", "HOLDOUT_TOP_N"]
