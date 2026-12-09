# -*- coding: utf-8 -*-
"""结构化对局经验池落盘（计划 2 的训练数据入口，M4）。

设计规格：`docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md` §6 M4；
数据消费方：`docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md` §5.1。

一次求解（单守阵 / 环境池）跑完后，把每个候选的
`(attacker_genome, defender_spec, sim_stats)` 追加到
`<program_dir>/data/pvp_experience/index.jsonl`（每行一条 JSON，UTF-8 无 BOM），
供计划 2 的 `aoqi_sim.ml.dataset` 直接读取；同一次运行还可以在 `runs/<job_id>.json`
留一份轻量摘要，便于按任务追溯。

三条硬约束：

1. **纯追加、线程安全**：`index.jsonl` 用**按路径共享**的 `threading.Lock` 串行化（模块级
   `_PATH_LOCKS`），同一进程里**不同 `ExperienceLogger` 实例**写同一个文件也严格串行，
   多个任务线程同时落盘也不会交错写坏行；每一行都是独立完整的 JSON 对象。
2. **健壮提取**：来源可能是 `legacy` 报告（只有 `code`、没有预构建 `LineupGenome`）、
   `pymoo` 报告（`recommendations[].genome` 是 dict）或 `map_elites` 报告（`ranking[]` +
   `wins_per_defender[]`）。任何字段缺失都只写 `None`，绝不抛异常。
3. **写盘失败不拖垮主流程**：落盘异常只记 `warning` 并返回已成功写入的条数；
   `aoqi_sim/recommend.py` 本身仍然**纯内存不写盘**，经验池只由任务层/CLI 显式触发。

`schema_version` 目前是 1：字段一旦对外就是计划 2 的输入契约，只增不改。

**Python 3.8 语法红线**：不写运行时 `list[int]`、不用 `match` / `str.removeprefix`。
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import re
import threading

from aoqi_client import formation_code as fc

from .genome import SLOT_COUNT, LineupGenome

_LOG = logging.getLogger(__name__)

#: 记录结构版本（计划 2 的读端按它做兼容分支）
SCHEMA_VERSION = 1

#: 默认落盘目录（相对**程序目录**）：`<program_dir>/data/pvp_experience/`
DEFAULT_SUBDIR = ("data", "pvp_experience")

#: `index.jsonl` / `runs/` 的文件名
INDEX_NAME = "index.jsonl"
RUNS_DIRNAME = "runs"

#: 单次 run 摘要里保留的报告字段（不复制整个报告，避免响应体与磁盘一起膨胀）
_RUN_SUMMARY_KEYS = ("mode", "mode_label", "scene", "target", "total_opponents",
                     "weight_mode", "archive_summary", "portfolio", "coverage_summary",
                     "anchor_pool", "evaluation", "holdout", "seconds", "warnings")

#: `sim_stats` 的字段顺序（= 规格 §6 M4 的 schema 字段顺序）。
#:
#: 2026-12-09 补齐（**只增不改**，读侧对缺失字段一律写 None，向后兼容）：
#: `max_round_rate` / `progress_score` / `avg_enemy_kill_rate` / `avg_enemy_hp_dealt_rate`
#: 此前只在单次求解的内存里活着，跨轮次无法沉淀；`wipe_rate` 是防团灭尾风险的新证据位。
SIM_STATS_FIELDS = ("wins", "total", "win_rate", "wilson_lower", "wilson_upper",
                     "rank_score", "first_side_rate", "avg_rounds", "worst_alive",
                     "speed_margin", "runaway_rate", "unsupported_avg", "errors",
                     "max_round_rate", "progress_score", "avg_enemy_kill_rate",
                     "avg_enemy_hp_dealt_rate", "wipe_rate", "max_actions_per_turn",
                     "max_turns_per_round", "max_psychic_per_round", "runaway_headroom",
                     "holdout")

#: 整数口径的统计字段（其余走浮点）
_INT_STATS = ("wins", "total", "errors", "worst_alive", "max_actions_per_turn",
              "max_turns_per_round", "max_psychic_per_round", "runaway_headroom")

#: 文件名安全字符（job_id 来自任务管理器，仍然要防目录穿越）
_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]+")

#: 落盘路径 → 共享锁（同一进程内不同实例写同一文件必须用同一把锁）
_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS = {}


def _lock_for(path):
    """按**规范化绝对路径**取进程级共享锁（同路径的不同实例拿到同一把锁）。"""
    key = os.path.normcase(os.path.abspath(str(path)))
    with _LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PATH_LOCKS[key] = lock
        return lock


# ---------------------------------------------------------------- 小工具

def default_base_dir(program_dir=None):
    """默认落盘目录：`<program_dir>/data/pvp_experience/`。"""
    root = program_dir or os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    return os.path.join(os.path.abspath(root), *DEFAULT_SUBDIR)


def _as_int(value):
    """宽松转整数：布尔/None/非数字一律 None（不把 True 写成 1）。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value):
    """宽松转浮点：布尔/None/非数字一律 None。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_name(text, fallback="adhoc"):
    """job_id → 安全文件名（去掉目录分隔符与控制字符）。"""
    cleaned = _SAFE_NAME.sub("_", str(text or "").strip())[:80].strip("._")
    return cleaned or fallback


def _now_iso():
    """当前时间（本地时区，ISO-8601 带偏移；`recorded_at` 用）。"""
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- 基因组提取

def _genome_from_decoded(decoded):
    """已解码阵型 → `LineupGenome`（**不做**皮肤归并，见模块文档的健壮性要求）。

    口径与 `genome.genome_from_decoded` 一致，但不需要 `roster/src`：经验池只要求把阵型
    结构**原样**记下来，本体归并留给计划 2 的特征层（那里能拿到完整图鉴与背包）。
    因此这里直接保留解码出的 raceId。
    """
    if not isinstance(decoded, dict):
        return None
    slots = [None] * SLOT_COUNT
    carried = []
    links = []
    link_slots = []
    for entry in decoded.get("ps") or ():
        if not isinstance(entry, dict):
            continue
        slot = _as_int(entry.get("p"))
        race = _as_int(entry.get("r"))
        if slot is None or race is None or not 0 <= slot < SLOT_COUNT:
            continue
        link = entry.get("a")
        ar = _as_int(entry.get("ar"))
        if isinstance(link, dict):
            target = _as_int(link.get("r"))
            target_slot = _as_int(link.get("p"))
            if target is not None:
                if ar == 2:
                    carried.append((slot, target))
                else:
                    kind = fc.LINK_TYPES.get(ar) or "契约"
                    links.append((str(kind), slot, target))
                    if target_slot is not None and target_slot != slot:
                        link_slots.append((slot, target_slot))
        slots[slot] = race
    # 独立占格的契约/召唤在官方写法里不单列 ps：重复列出的那格属于关联精灵
    declared = set(target for _owner, target in link_slots)
    if declared:
        slots = [None if index in declared else value for index, value in enumerate(slots)]
    sc = decoded.get("sc") if isinstance(decoded.get("sc"), dict) else {}
    hero = _as_int((sc.get("h") or {}).get("i")) if isinstance(sc.get("h"), dict) else None
    psychic = _as_int((sc.get("p") or {}).get("i")) if isinstance(sc.get("p"), dict) else None
    transforms = []
    specs = ((sc.get("ts") or {}).get("s") or ()) if isinstance(sc.get("ts"), dict) else ()
    for entry in specs:
        if not isinstance(entry, dict):
            continue
        skill = _as_int(entry.get("i"))
        selected = entry.get("s") if isinstance(entry.get("s"), list) else []
        first = selected[0] if selected and isinstance(selected[0], dict) else {}
        slot = _as_int(first.get("p"))
        if skill is None or slot is None:
            continue
        transforms.append((skill, slot, _as_int(first.get("i")) or 0))
    try:
        return LineupGenome(
            slots=tuple(slots), carried=tuple(carried), links=tuple(links),
            hero_skill_id=hero if hero and hero > 0 else None,
            psychic_skill_id=psychic if psychic and psychic > 0 else None,
            transforms=tuple(transforms), affix=_as_int(decoded.get("a")) or 0,
            link_slots=tuple(link_slots)).canonical()
    except Exception as exc:                                    # noqa: BLE001 - 绝不因单条崩
        _LOG.warning("经验池：阵型结构转基因组失败（%s）", exc)
        return None


def genome_payload(row, code=None):
    """报告里的一行 → 经验池 `attacker_genome` 字典（拿不到时返回 None）。

    优先级：行内 `genome`（pymoo/pyribs 已构建的 dict）→ `code` 经 `formation_code.decode`。
    返回的字典一定带 `signature` 与 `formation_code`（后者可能是 None）。
    """
    source = row if isinstance(row, dict) else {}
    code = code or source.get("formation_code") or source.get("code") or None
    genome = None
    raw = source.get("genome")
    if isinstance(raw, dict):
        try:
            genome = LineupGenome.from_dict(raw)
        except Exception as exc:                                # noqa: BLE001 - 结构不合规退回代码
            _LOG.warning("经验池：行内 genome 解析失败（%s），改从阵型代码提取", exc)
            genome = None
    if genome is None and code:
        try:
            genome = _genome_from_decoded(fc.decode(str(code)))
        except Exception as exc:                                # noqa: BLE001 - 代码坏了就写 None
            _LOG.warning("经验池：阵型代码解析失败（%s）", exc)
            genome = None
    if genome is None:
        return None
    try:
        payload = genome.to_dict()
        payload["signature"] = genome.signature()
    except Exception as exc:                                    # noqa: BLE001
        _LOG.warning("经验池：基因组序列化失败（%s）", exc)
        return None
    payload["formation_code"] = str(code) if code else None
    return payload


# ---------------------------------------------------------------- 守阵提取

def _unit_payload(unit):
    """守阵单位 → 经验池精简结构（只保留可追溯字段）。"""
    if not isinstance(unit, dict):
        return None
    return {"uid": _as_int(unit.get("uid")),
            "name": unit.get("name"),
            "race_id": _as_int(unit.get("race_id")),
            "base_race_id": _as_int(unit.get("base_race_id")),
            "slot": _as_int(unit.get("slot")),
            "relation": unit.get("relation")}


def _units_from_opponent(opponent):
    """守阵原始 dict 里拼单位列表（`records` / `cl` 两种写法都认）。

    `recommend` 的 `DefenderCache.summary()` 只给 7 个字段，**不含 units**；而同一份报告里
    `opponent` 是 `arena.opponent_of()` 的输出，带着完整的 `records`。经验池要能追到
    「打的是哪 7 只」，所以这里补一层从原始守阵提取的兜底（拿不到就是空列表，不伪造）。
    """
    raw = opponent.get("records") if isinstance(opponent, dict) else None
    if raw is None:
        raw = opponent.get("cl") if isinstance(opponent, dict) else None
    if isinstance(raw, dict):
        raw = list(raw.values())
    units = []
    for item in raw or ():
        if not isinstance(item, dict):
            continue
        race = _as_int(item.get("r"))
        if race is None:
            race = _as_int(item.get("race_id"))
        uid = _as_int(item.get("id"))
        if uid is None:
            uid = _as_int(item.get("uid"))
        slot = _as_int(item.get("p"))
        if slot is None:
            slot = _as_int(item.get("slot"))
        units.append({"uid": uid,
                      "name": item.get("n") or item.get("name"),
                      "race_id": race,
                      "base_race_id": _as_int(item.get("base_race_id")) or race,
                      "slot": slot,
                      "relation": item.get("relation")})
    return units


def defender_payload(defender=None, opponent=None, meta=None, scene=None, mode=None,
                     units=None, extras=None):
    """守阵来源（`recommend` 报告的 defender/opponent/meta 三处）→ 经验池 `defender_spec`。

    三处都可能缺字段：一律用 `or` 逐级回落，最后写 None，**不伪造**。单位列表优先级：
    显式 `units` → `defender.units` → `opponent.units` → 从原始 `opponent.records` 现拼。
    """
    defender = defender if isinstance(defender, dict) else {}
    opponent = opponent if isinstance(opponent, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    extras = extras if isinstance(extras, dict) else {}
    raw_units = units if isinstance(units, list) else (
        defender.get("units") or opponent.get("units") or extras.get("units")
        or _units_from_opponent(opponent) or [])
    unit_rows = [item for item in (_unit_payload(unit) for unit in raw_units or ()) if item]
    buff = defender.get("defense_buff")
    if buff is None:
        buff = opponent.get("defense_buff")
    if buff is None:
        buff = meta.get("buff_id")
    if buff is None:
        buff = extras.get("defense_buff")
    power = _as_float(defender.get("power"))
    if power is None:
        power = _as_float(opponent.get("power"))
    if power is None:
        power = _as_float(extras.get("power"))
    rank = _as_int(defender.get("rank"))
    if rank is None:
        rank = _as_int(opponent.get("rank"))
    if rank is None:
        rank = _as_int(meta.get("rank"))
    if rank is None:
        rank = _as_int(extras.get("rank"))
    uid = _as_int(defender.get("uid"))
    if uid is None:
        uid = _as_int(opponent.get("uid"))
    if uid is None:
        uid = _as_int(meta.get("uid"))
    if uid is None:
        uid = _as_int(extras.get("uid"))
    defender_id = (defender.get("defender_id") or opponent.get("defender_id")
                   or extras.get("defender_id"))
    if not defender_id:
        defender_id = ("uid:%s" % uid) if uid is not None else (
            ("name:%s" % meta.get("name")) if meta.get("name") else None)
    name = defender.get("label") or opponent.get("name") or meta.get("name") \
        or extras.get("name")
    return {"defender_id": defender_id,
            "uid": uid,
            "name": name,
            "scene": scene or defender.get("scene") or opponent.get("scene")
                     or meta.get("scene") or extras.get("scene"),
            "mode": mode or defender.get("mode") or opponent.get("mode")
                    or extras.get("mode"),
            "defense_buff": _as_int(buff) if buff is not None else None,
            "rank": rank,
            "power": power,
            "units": unit_rows}


# ---------------------------------------------------------------- 统计提取

def sim_stats_payload(row=None, stats=None, holdout=None):
    """评分行/逐守阵条目 → 经验池 `sim_stats`（缺字段写 None，不猜 0）。"""
    row = row if isinstance(row, dict) else {}
    stats = stats if isinstance(stats, dict) else (
        row.get("stats") if isinstance(row.get("stats"), dict) else {})
    payload = {}
    for key in SIM_STATS_FIELDS:
        if key == "holdout":
            continue
        value = row.get(key)
        if value is None:
            value = stats.get(key)
        if key in _INT_STATS:
            payload[key] = _as_int(value)
        else:
            payload[key] = _as_float(value)
    block = holdout if isinstance(holdout, dict) else row.get("holdout")
    payload["holdout"] = _holdout_payload(block)
    return payload


def _holdout_payload(block):
    """holdout 摘要（只保留稳定字段；没有就 None）。

    2026-12-09：补 `worst_alive` / `wipe_rate` / `overfit_gap` / `overfit_warning`——
    计划 2 的训练集要能看到「独立种子上到底稳不稳」，而不只是 holdout 胜率。
    """
    if not isinstance(block, dict) or not block:
        return None
    out = {}
    for key in ("wins", "total", "win_rate", "wilson_lower", "wilson_upper",
                "avg_rounds", "errors", "rank_score", "seed_count", "seeds",
                "worst_alive", "wipe_rate", "overfit_gap"):
        if key not in block:
            continue
        if key in ("wins", "total", "errors", "seed_count"):
            out[key] = _as_int(block.get(key))
        elif key == "seeds":
            seeds = block.get("seeds")
            if isinstance(seeds, (list, tuple)):
                out[key] = [_as_int(item) for item in seeds]
        elif key == "worst_alive":
            out[key] = _as_int(block.get(key))
        else:
            out[key] = _as_float(block.get(key))
    if "overfit_warning" in block:
        out["overfit_warning"] = bool(block.get("overfit_warning"))
    return out or None


# ---------------------------------------------------------------- 记录组装

def _record(target, job_id, solver, mode, scene, genome, defender, stats):
    """一条经验池记录（字段顺序 = 规格 schema，便于人工比对）。"""
    return {"schema_version": SCHEMA_VERSION,
            "recorded_at": _now_iso(),
            "job_id": str(job_id or ""),
            "target": target,
            "solver": solver,
            "mode": mode,
            "scene": scene,
            "attacker_genome": genome,
            "defender_spec": defender,
            "sim_stats": stats}


def _first_sequence(report, *keys):
    """按顺序取第一个 list（`top` / `recommendations` / `ranking` …）。"""
    for key in keys:
        value = report.get(key)
        if isinstance(value, list) and value:
            return value
    return []


def _limit(value, default=2000):
    number = _as_int(value)
    if number is None or number <= 0:
        return default
    return number


def _simulated(row):
    """这一行有没有**真的跑过仿真**（`total` 是正整数才算）。

    经验池只收真实对局样本：`total` 为 0 / None（未评估、被早停跳过、纯模板骨架）
    的行写进去只会教计划 2「0 胜 0 负」，属于脏样本。`wins` 允许缺省（旧报告只写 total）。
    """
    total = _as_int(row.get("total"))
    if total is None:
        stats = row.get("stats") if isinstance(row.get("stats"), dict) else {}
        total = _as_int(stats.get("total"))
    return total is not None and total > 0


# ---------------------------------------------------------------- 落盘器

class ExperienceLogger(object):
    """结构化对局经验池（`index.jsonl` 追加器 + `runs/<job_id>.json` 摘要）。

    典型用法（任务层 / CLI）：

    ```python
    logger = ExperienceLogger(base_dir=os.path.join(tmp_path, "pvp_experience"))
    count = logger.record_single_report(report, job_id="abc", solver="pymoo")
    ```

    `base_dir` 缺省时落在 `<program_dir>/data/pvp_experience/`；写盘失败只记 warning，
    返回值是**实际写入成功**的条数（0 表示一条都没写成功，绝不假装成功）。
    """

    def __init__(self, base_dir=None, program_dir=None, save_runs=True, max_records=None):
        self.program_dir = program_dir
        self.base_dir = os.path.abspath(base_dir or default_base_dir(program_dir))
        self.index_path = os.path.join(self.base_dir, INDEX_NAME)
        self.runs_dir = os.path.join(self.base_dir, RUNS_DIRNAME)
        self.save_runs = bool(save_runs)
        self.max_records = max_records
        # 锁按**落盘路径**取（不是按实例）：`recommend_jobs._log_experience` 每次调用都会新建
        # 一个 logger，实例锁会让并发任务写同一个 index.jsonl 时互不阻塞、把 JSONL 行交错写坏。
        self._lock = _lock_for(self.index_path)
        self._runs_lock = _lock_for(self.runs_dir)

    # ---- 公开入口 ------------------------------------------------------

    def record_single_report(self, report, job_id="", solver="legacy", max_records=None):
        """单守阵报告 → 每个 Top 候选一条记录；返回写入条数。"""
        records = self.build_single_records(report, job_id=job_id, solver=solver,
                                            max_records=max_records)
        return self.append(records, job_id=job_id, target="single", solver=solver,
                           report=report)

    def record_pool_report(self, report, job_id="", solver="map_elites", max_records=None):
        """环境池报告 → 每条 (候选 × 守阵) 一条记录；返回写入条数。"""
        records = self.build_pool_records(report, job_id=job_id, solver=solver,
                                          max_records=max_records)
        return self.append(records, job_id=job_id, target="pool", solver=solver,
                           report=report)

    def build_single_records(self, report, job_id="", solver="legacy", max_records=None):
        """只组装不落盘（单测/预览用）。

        **优先遍历 `rows`**（完整评估分布，含高/中/低胜率样本），否则再依次回落到
        `top` / `recommendations` / `ranking` / `candidates`：只写 Top 会把经验池变成
        「清一色好样本」，计划 2 学不到「什么样的阵会输」（选择偏差）。
        `total` 为 0 / None 的候选**没真跑过仿真**，直接跳过（不写 `wins=0,total=0`
        这种脏样本）。
        """
        report = report if isinstance(report, dict) else {}
        rows = _first_sequence(report, "rows", "top", "recommendations", "ranking",
                               "candidates")
        limit = _limit(max_records if max_records is not None else self.max_records)
        mode = report.get("mode")
        scene = report.get("scene")
        defender = defender_payload(report.get("defender"), report.get("opponent"),
                                    report.get("meta"), scene=scene, mode=mode)
        backend = _resolved_solver(solver, report)
        records = []
        for row in rows:
            if len(records) >= limit:
                break
            if not isinstance(row, dict):
                continue
            if not _simulated(row):
                # 没有真跑仿真的行（total 缺省/0）不写：它会教计划 2「0 胜 0 负」这种假样本
                continue
            code = row.get("formation_code") or row.get("code")
            genome = genome_payload(row, code=code)
            if genome is None:
                # 既没有可解析的基因组、也没有能解出基因组的代码：这条样本对计划 2 没有用，
                # 宁可跳过也不要写一条 attacker_genome=null 的脏记录。
                continue
            stats = sim_stats_payload(row)
            records.append(_record("single", job_id, backend, mode,
                                   row.get("scene") or scene, genome, defender, stats))
        return records

    def build_pool_records(self, report, job_id="", solver="map_elites", max_records=None):
        """环境池：每条 (候选 × 有效守阵) 一条记录。

        **holdout 归属修正**：候选行上的 `holdout` 是整片攻阵的聚合（全池总计），
        绝不能原样贴到每条守阵记录上。只有 holdout 块里存在该 `defender_id` 的
        **逐守阵**条目时才写 `sim_stats.holdout`，否则写 `None`——避免标签错位污染
        计划 2 的训练集。
        """
        report = report if isinstance(report, dict) else {}
        rows = _first_sequence(report, "recommendations", "ranking", "candidates")
        limit = _limit(max_records if max_records is not None else self.max_records)
        mode = report.get("mode")
        scene = report.get("scene")
        lookup = _defender_lookup(report)
        holdout_by_signature = _holdout_by_defender(report)
        backend = _resolved_solver(solver, report)
        records = []
        for row in rows:
            if len(records) >= limit:
                break
            if not isinstance(row, dict):
                continue
            code = row.get("formation_code") or row.get("code")
            genome = genome_payload(row, code=code)
            if genome is None:
                continue                                     # 同上：没有基因组就不算样本
            entries = row.get("wins_per_defender") or row.get("per_defender") or ()
            if not entries:
                continue
            signature = row.get("signature")
            if signature is None:
                signature = (genome.get("signature") if isinstance(genome, dict) else None)
            per_defender_holdout = holdout_by_signature.get(str(signature)) or {}
            for entry in entries:
                if len(records) >= limit:
                    break
                if not isinstance(entry, dict):
                    continue
                if _as_int(entry.get("total")) in (0, None):
                    continue                                 # 没真跑过这条守阵：不算样本
                defender = _pool_defender_payload(entry, lookup, scene=scene, mode=mode)
                holdout = per_defender_holdout.get(str(entry.get("defender_id")))
                stats = sim_stats_payload(entry, holdout=holdout)
                records.append(_record("pool", job_id, backend,
                                       entry.get("mode") or mode,
                                       entry.get("scene") or scene,
                                       genome, defender, stats))
        return records

    def append(self, records, job_id="", target=None, solver=None, report=None):
        """把记录追加到 `index.jsonl`（可顺带写 `runs/<job_id>.json`）；返回写入条数。"""
        records = [item for item in (records or ()) if isinstance(item, dict)]
        if not records:
            return 0
        written = 0
        try:
            with self._lock:
                os.makedirs(self.base_dir, exist_ok=True)
                with open(self.index_path, "a", encoding="utf-8", newline="\n") as stream:
                    for record in records:
                        line = json.dumps(record, ensure_ascii=False, sort_keys=False)
                        stream.write(line + "\n")
                        written += 1
        except Exception as exc:                                # noqa: BLE001 - 绝不拖垮主流程
            _LOG.warning("经验池：写入 %s 失败（已写入 %d 条），不影响主流程：%s",
                         self.index_path, written, exc)
            return written
        if self.save_runs and job_id:
            self._write_run_summary(job_id, target, solver, report, written)
        return written

    def read_records(self, limit=None):
        """读回 `index.jsonl`（`limit` 给定时返回**最后** N 条）；坏行跳过并告警。"""
        path = self.index_path
        if not os.path.isfile(path):
            return []
        records = []
        bad = 0
        try:
            with open(path, "r", encoding="utf-8-sig") as stream:
                for line in stream:
                    text = line.strip()
                    if not text:
                        continue
                    try:
                        item = json.loads(text)
                    except ValueError:
                        bad += 1
                        continue
                    if isinstance(item, dict):
                        records.append(item)
                    else:
                        bad += 1
        except OSError as exc:
            _LOG.warning("经验池：读取 %s 失败：%s", path, exc)
            return []
        if bad:
            _LOG.warning("经验池：%s 有 %d 行不是合法 JSON，已跳过", path, bad)
        if limit is not None:
            number = _as_int(limit)
            if number is not None and number > 0:
                return records[-number:]
        return records

    def run_summary_path(self, job_id):
        return os.path.join(self.runs_dir, "%s.json" % _safe_name(job_id))

    # ---- 内部 ----------------------------------------------------------

    def _write_run_summary(self, job_id, target, solver, report, written):
        """写 `runs/<job_id>.json`（失败只 warning）。"""
        path = self.run_summary_path(job_id)
        payload = {"schema_version": SCHEMA_VERSION, "recorded_at": _now_iso(),
                   "job_id": str(job_id), "target": target, "solver": solver,
                   "records": int(written),
                   "index_path": self.index_path}
        if isinstance(report, dict):
            for key in _RUN_SUMMARY_KEYS:
                if key in report:
                    payload[key] = report.get(key)
        try:
            with self._runs_lock:
                os.makedirs(self.runs_dir, exist_ok=True)
                with open(path, "w", encoding="utf-8", newline="\n") as stream:
                    json.dump(payload, stream, ensure_ascii=False, indent=1)
                    stream.write("\n")
        except Exception as exc:                                # noqa: BLE001
            _LOG.warning("经验池：写运行摘要 %s 失败：%s", path, exc)


# ---------------------------------------------------------------- 模块级便捷入口

def _resolved_solver(solver, report=None):
    """`solver` 参数 → 记录里的后端名（缺省时从报告的 evaluation 里推断）。"""
    text = str(solver or "").strip().lower()
    if text:
        return text
    report = report if isinstance(report, dict) else {}
    evaluation = report.get("evaluation") if isinstance(report.get("evaluation"), dict) else {}
    backend = evaluation.get("solver_backend") or report.get("solver_backend")
    if backend:
        return str(backend)
    return "legacy" if not evaluation.get("solver_backend") else "unknown"


def _defender_lookup(report):
    """守阵明细索引：`defenders_catalog`（全量池）+ `anchor_pool.defenders` → `{id: 条目}`。

    锚点池只覆盖**参与搜索**的那几十条守阵；`defenders_catalog` 覆盖本次评估的**全部**
    守阵（`runner._pool_report` 写入的轻量索引）。两条来源都按 `defender_id` 建键，
    先索引锚点池、再用全量目录补齐/覆盖（目录条目更全时以目录为准）。
    """
    lookup = {}
    anchor = report.get("anchor_pool") if isinstance(report.get("anchor_pool"), dict) else {}
    catalog = report.get("defenders_catalog")
    if not isinstance(catalog, list):
        catalog = []
    for entries in (anchor.get("defenders") or (), catalog):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            key = entry.get("defender_id")
            if key is None:
                continue
            known = lookup.get(str(key)) or {}
            merged = dict(known)
            merged.update(dict((field, entry.get(field)) for field in entry
                               if entry.get(field) is not None))
            lookup[str(key)] = merged
    return lookup


def _pool_defender_payload(entry, lookup, scene=None, mode=None):
    """逐守阵条目 + 锚点池明细 → `defender_spec`。"""
    key = entry.get("defender_id")
    known = lookup.get(str(key)) if key is not None else None
    merged = dict(known or {})
    merged.update({field: entry.get(field) for field in
                   ("label", "mode", "rank", "power", "weight", "defense_buff")
                   if entry.get(field) is not None})
    return defender_payload(entry, merged, scene=scene, mode=mode)


def _holdout_by_defender(report):
    """holdout 块 → `{signature: {defender_id: 逐守阵 holdout 条目}}`（没有就是空表）。

    holdout 块里每条候选的 `per_defender` / `wins_per_defender` 才是**逐守阵**的独立验证
    结果；候选行上那个聚合 `holdout` 是整片池的总计，绝不能复制到每条守阵记录上
    （否则每条守阵都被贴成同一个「全池聚合」标签，计划 2 的标签就错位了）。
    """
    block = report.get("holdout") if isinstance(report.get("holdout"), dict) else {}
    stats = block.get("stats") if isinstance(block.get("stats"), dict) else {}
    out = {}
    for signature, row in stats.items():
        if not isinstance(row, dict):
            continue
        entries = row.get("per_defender") or row.get("wins_per_defender") or ()
        by_id = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            key = entry.get("defender_id")
            if key is None:
                continue
            by_id[str(key)] = entry
        if by_id:
            out[str(signature)] = by_id
    return out


def append_experience_records(records, base_dir=None, program_dir=None, job_id="",
                              target=None, solver=None, report=None, save_runs=True):
    """模块级便捷入口：把已组装好的记录追加到经验池，返回写入条数。"""
    logger = ExperienceLogger(base_dir=base_dir, program_dir=program_dir,
                              save_runs=save_runs)
    return logger.append(records, job_id=job_id, target=target, solver=solver,
                         report=report)


def record_report(report, target=None, job_id="", solver=None, base_dir=None,
                  program_dir=None, max_records=None, save_runs=True):
    """按报告类型自动分派（`target="single"|"pool"`；缺省按报告字段推断）。"""
    report = report if isinstance(report, dict) else {}
    kind = str(target or "").strip().lower()
    if kind not in ("single", "pool"):
        kind = "pool" if (report.get("target") == "pool" or "portfolio" in report
                          or "anchor_pool" in report) else "single"
    backend = _resolved_solver(solver, report)
    logger = ExperienceLogger(base_dir=base_dir, program_dir=program_dir,
                              save_runs=save_runs)
    if kind == "pool":
        return logger.record_pool_report(report, job_id=job_id, solver=backend,
                                         max_records=max_records)
    return logger.record_single_report(report, job_id=job_id, solver=backend,
                                       max_records=max_records)


__all__ = ["SCHEMA_VERSION", "DEFAULT_SUBDIR", "INDEX_NAME", "RUNS_DIRNAME",
           "SIM_STATS_FIELDS", "default_base_dir", "genome_payload", "defender_payload",
           "sim_stats_payload", "ExperienceLogger", "append_experience_records",
           "record_report"]
