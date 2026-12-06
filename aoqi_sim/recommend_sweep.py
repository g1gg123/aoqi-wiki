# -*- coding: utf-8 -*-
"""Phase 4：面向 184 条守阵库的「通用攻阵」批量扫榜。

做四件事
--------
1. **守阵库加载**：只读复用 aoqi_sim.arena（capture/ 全量 184 条），支持按模式
   （arena_classic / arena_legend / ranked / all）、上限与关键字筛选；
2. **三种加权模式**：
   - rank：按名次加权，w = 1 / sqrt(rank)（rank 从 1 起，平滑单调递减）；
     无名次的守阵按「中位名次」兜底（rank = (N + 1) / 2），保证所有权重为正；
   - power：按守阵总战力（formation.zdl，缺时整份守阵的 power 字段）正比加权；
     缺战力的守阵按库内已知战力的均值兜底；
   - uniform：均权 1 / N。
   三种权重最后都归一化到 sum(w) = 1；全为 0 时退回均权。
3. **高速多进程纯内存评估**：复用 recommend_eval 的 DefenderCache（同一守阵只装配一次）、
   build_input 与 run_seeds；每套攻阵 × 每条守阵跑 seeds 颗种子，逐场统计；
   支持 progress_cb 实时进度与 cancel_check / threading.Event 取消。
4. **输出**：加权通吃率、非加权通吃率、Wilson 95% 区间、>=50% / >=70% 覆盖守阵数与占比、
   最克/最怕守阵 Top K、全量逐守阵明细、AQ...LEGEND 阵型代码与阵容摘要。

口径红线（结果顶层原样携带）
----------------------------
1. 模拟参考，不承诺真实胜率；
2. 星灵/星神/养成方案不随阵型代码自动同步；
3. 展示口径一律 Wilson 95% 区间 + 相对排序（wilson_reference_only = True）。
"""
import copy
import json
import math
import multiprocessing
import os
import threading
import time

from . import arena as arena_mod
from . import arena_config
from . import lineup as lineup_mod
from . import recommend_candidates as cand_mod
from . import recommend_eval as eval_mod

#: 加权模式（对外固定这三个键）
WEIGHT_MODES = ("rank", "power", "uniform")
WEIGHT_LABELS = {"rank": "按排名加权", "power": "按战力加权", "uniform": "均权"}

#: 守阵筛选模式：三套规则 + all
MODE_ALL = "all"
SWEEP_MODES = (MODE_ALL,) + arena_config.MODE_KEYS

#: 默认种子数（快速冒烟 1–2 颗；标准扫榜 3 颗；深度 5 颗以上）
DEFAULT_SEEDS = 2
MAX_SEEDS = 30

#: 最克/最怕守阵默认各列 5 条
DEFAULT_TOP_K = 5

#: 覆盖率阈值
COVERAGE_THRESHOLDS = (0.5, 0.7)

#: 候选池容量（R2-B2，2026-11-26）：自动生成时**先建一个比需求大得多的合法候选池**，
#: 再用确定性贪心多样性选择挑出 `max_candidates` 套结构互补的候选。
#:
#: 背景：旧实现按 capture 顺序取前 N 套守阵副本（名次最前的那几条），实测 5 套候选里
#: 主精灵高度重叠，13/30 条守阵 5 套全 0 胜；而同一个候选池里存在互补阵容——
#: oracle 覆盖 17/30 对单套最佳 11/30。池容量取 max(need × 4, 24)（上限 120）是
#: 「够抽样又不显著拉长耗时」的折中（本机生成 24 套约 2–4 s）。
POOL_FACTOR = 4
POOL_MIN = 24
POOL_MAX = 120

#: 多样性打分的排位先验权重：score = PRIOR × prior + (1 - PRIOR) × 与已选集合的最小 Jaccard 距离。
#: 取 0.5 表示「名次」与「结构互补」同等重要；第 1 名始终保底入选（见 diversity_select）。
DIVERSITY_PRIOR_WEIGHT = 0.5


class SweepError(ValueError):
    """扫榜参数不合法（中文原因）。"""


# ---------------------------------------------------------------- 守阵库

def normalize_sweep_mode(value, default=MODE_ALL):
    """all / 三套模式（含别名）→ 规范键；空值返回 default。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    text = str(value).strip()
    if text.lower() in ("all", "全部", "所有", "*"):
        return MODE_ALL
    return arena_config.normalize_mode(text)


def mode_label(mode):
    if mode == MODE_ALL:
        return "全部模式（经典/传奇/排位）"
    return arena_config.mode_label(mode)


def _power_of(defend):
    """守阵总战力：formation.zdl 优先，退回采集条目的 power 字段。"""
    formation = defend.get("formation") or {}
    value = eval_mod._as_int(formation.get("zdl"))
    if value is None:
        value = eval_mod._as_int(defend.get("power"))
    return value


def opponent_summary(task, defend):
    """一条守阵 → 扫榜用的轻量摘要（不含 pets/原始消息）。"""
    scene = task.get("scene")
    mode = arena_config.mode_of_scene(scene) if scene in arena_config.SCENE_MODES else None
    pets = [record for record in (defend.get("pets") or ()) if isinstance(record, dict)]
    races = sorted(set(eval_mod._as_int(record.get("r")) for record in pets)
                   - set([None]))
    uid = eval_mod._as_int(defend.get("uid"))
    rank = eval_mod._as_int(defend.get("rank"))
    buff = eval_mod._as_int(defend.get("buff_id")) if task.get("kind") == "paiwei" else None
    ident = "%s:%s" % (task.get("key"), uid if uid is not None else (defend.get("name") or "?"))
    return {"id": ident, "opponent_id": ident, "uid": uid, "name": defend.get("name") or "",
            "task": task.get("key"), "task_name": task.get("name"), "kind": task.get("kind"),
            "scene": scene, "mode": mode, "mode_label": arena_config.mode_label(mode) if mode else None,
            "rank": rank, "power": _power_of(defend), "bi": buff,
            "unit_count": len(pets), "races": races, "file": defend.get("file")}


def _match_query(item, query):
    text = str(query or "").strip().lower()
    if not text:
        return True
    fields = [item.get("name"), str(item.get("uid")), item.get("task"), item.get("task_name"),
              item.get("file")]
    fields.extend(str(race) for race in item.get("races") or ())
    return any(text in str(field).lower() for field in fields if field not in (None, ""))


def _raw_weight(item, index, total, weight_mode, mean_power, median_rank):
    """单条守阵的未归一权重（严格为正；三种口径见模块文档）。"""
    if weight_mode == "uniform":
        return 1.0
    if weight_mode == "rank":
        rank = item.get("rank")
        if not isinstance(rank, int) or rank <= 0:
            rank = median_rank
        return 1.0 / math.sqrt(max(1.0, float(rank)))
    if weight_mode == "power":
        power = item.get("power")
        if not isinstance(power, (int, float)) or power <= 0:
            power = mean_power
        return max(0.0, float(power or 0.0))
    raise SweepError("未知加权模式：%r（可用：%s）" % (weight_mode, "、".join(WEIGHT_MODES)))


def normalize_weights(values):
    """权重列表 → 归一化（sum=1）；全 0/空时退回均权。"""
    values = [max(0.0, float(value or 0.0)) for value in values]
    total = sum(values)
    if not values:
        return []
    if total <= 0:
        return [1.0 / len(values) for _ in values]
    return [value / total for value in values]


def _stratified_sample(items, limit):
    """all 模式按模式分层抽样：轮流从每个模式桶里取，避免 `max_opponents=15` 全落在经典。

    诊断（Phase 1 / S6）：旧实现先按 `(task, rank)` 排序再取前 N，而经典 3 个战区各 14 条排在
    最前，于是 `max_opponents=15` 一条传奇都没有 → 5+1 候选 matched=0、通吃率失去意义。
    这里只改 `mode=all` 的抽样顺序，单模式行为完全不变。
    """
    if not isinstance(limit, int) or limit <= 0 or len(items) <= limit:
        return list(items)[:limit] if limit else list(items)
    buckets = {}
    order = []
    for item in items:
        key = item.get("mode") or "unknown"
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(item)
    out = []
    index = 0
    while len(out) < limit:
        progressed = False
        for key in order:
            bucket = buckets[key]
            if index < len(bucket) and len(out) < limit:
                out.append(bucket[index])
                progressed = True
        if not progressed:
            break
        index += 1
    return out


def load_opponents(capture_dir, mode=MODE_ALL, max_opponents=None, query=None,
                   capture_file=None):
    """加载守阵库并按模式/关键字筛选 → 带权重与排名的列表。

    返回 {"opponents", "total", "mode", "weight_mode", "warnings", "stats"}；
    每条守阵字段见 opponent_summary，另加 weight（归一化前在 apply_weights 里加）。
    """
    mode = normalize_sweep_mode(mode)
    directory = os.path.abspath(capture_dir)
    data = arena_mod.load(directory, name=capture_file)
    if mode == MODE_ALL:
        scenes = set(arena_config.MODE_SCENES.values())
    else:
        scenes = set([arena_config.scene_of_mode(mode)])
    items = []
    for task in data.get("tasks") or ():
        if task.get("scene") not in scenes:
            continue
        for defend in task.get("defends") or ():
            item = opponent_summary(task, defend)
            if not _match_query(item, query):
                continue
            # 评估用的原始守阵（cf + cl）：只留在 load_opponents 的结果里，HTTP 列表不返回它
            item["cf"] = defend.get("formation") or {}
            item["records"] = [record for record in (defend.get("pets") or ())
                               if isinstance(record, dict)]
            items.append(item)
    items.sort(key=lambda item: (item.get("task") or "", item.get("rank") is None,
                                 item.get("rank") if item.get("rank") is not None else 10 ** 6,
                                 str(item.get("opponent_id"))))
    if isinstance(max_opponents, int) and max_opponents > 0:
        if mode == MODE_ALL:
            items = _stratified_sample(items, max_opponents)
        else:
            items = items[:max_opponents]
    stats = {}
    for item in items:
        key = item.get("mode") or "unknown"
        stats[key] = stats.get(key, 0) + 1
    return {"opponents": items, "total": len(items), "mode": mode,
            "warnings": list(data.get("warnings") or ()),
            "stats": {"by_mode": stats, "with_rank": sum(1 for i in items if i.get("rank") is not None),
                      "with_power": sum(1 for i in items if i.get("power") is not None),
                      "with_bi": sum(1 for i in items if i.get("bi") is not None)}}


def apply_weights(opponents, weight_mode="rank"):
    """给守阵列表写 weight（归一化）与 weight_raw，返回 (列表, 口径说明)。"""
    if weight_mode not in WEIGHT_MODES:
        raise SweepError("未知加权模式：%r（可用：%s）" % (weight_mode, "、".join(WEIGHT_MODES)))
    items = list(opponents or ())
    if not items:
        return [], {"weight_mode": weight_mode, "formula": "无守阵"}
    powers = [item.get("power") for item in items if isinstance(item.get("power"), (int, float))
              and item.get("power") > 0]
    mean_power = (sum(powers) / float(len(powers))) if powers else 0.0
    ranks = sorted(item.get("rank") for item in items
                   if isinstance(item.get("rank"), int) and item.get("rank") > 0)
    median_rank = ranks[len(ranks) // 2] if ranks else max(2.0, (len(items) + 1) / 2.0)
    raw = [_raw_weight(item, index, len(items), weight_mode, mean_power, median_rank)
           for index, item in enumerate(items)]
    weights = normalize_weights(raw)
    for item, value, weight in zip(items, raw, weights):
        item["weight_raw"] = round(float(value), 9)
        item["weight"] = round(float(weight), 9)
    formulas = {
        "rank": "w = 1 / sqrt(rank)（rank 从 1 起；无名次按中位名次 %.1f 兜底），再归一化"
                % float(median_rank),
        "power": "w = 守阵总战力（formation.zdl / power；缺战力按均值 %.1f 兜底），再归一化"
                 % float(mean_power),
        "uniform": "w = 1 / N（均权）",
    }
    return items, {"weight_mode": weight_mode, "label": WEIGHT_LABELS[weight_mode],
                   "formula": formulas[weight_mode], "weight_sum": round(sum(weights), 9),
                   "mean_power": round(float(mean_power), 3),
                   "median_rank": round(float(median_rank), 3),
                   "opponents": len(items)}


# ---------------------------------------------------------------- 候选攻阵

def _candidate_name(bases, race):
    record = (bases or {}).get(race) or {}
    return record.get("orgName") or record.get("name") or str(race)


def _lineup_summary(plan, bases):
    mains = []
    for item in plan.get("mains") or ():
        mains.append({"slot": item.get("slot"), "race": item.get("race"),
                      "name": _candidate_name(bases, item.get("race"))})
    links = []
    for item in plan.get("links") or ():
        links.append({"kind": item.get("kind"), "owner_slot": item.get("owner_slot"),
                      "slot": item.get("slot"), "race": item.get("race"),
                      "name": _candidate_name(bases, item.get("race"))})
    mains.sort(key=lambda item: item.get("slot", -1))
    return {"mains": mains, "links": links, "main_count": len(mains),
            "link_count": len([item for item in links if item.get("kind") != "神使"]),
            "hero": plan.get("hero"), "psychic": plan.get("psychic"),
            "transforms": list(plan.get("transforms") or ()),
            "summary": " / ".join(item["name"] for item in mains)}


def candidate_signature(item):
    """候选的**静态**结构指纹（主精灵本体集合 + 契约/召唤/神使本体集合），不看对局结果。

    只用于多样性度量：同一组主精灵换个站位也算同构（站位差异是搜索期的事，
    扫榜阶段要的是「换对手能不能补上覆盖面」，那由**本体构成**决定）。
    """
    lineup = (item or {}).get("lineup") or {}
    mains = set()
    for unit in lineup.get("mains") or ():
        race = eval_mod._as_int(unit.get("race"))
        if race is not None:
            mains.add(race)
    links = set()
    for unit in lineup.get("links") or ():
        race = eval_mod._as_int(unit.get("race"))
        if race is not None:
            links.add(race)
    return frozenset(mains), frozenset(links)


def _jaccard(left, right):
    """两个集合的 Jaccard 相似度（都为空时视为 0.0：两套空指纹没有可比信息）。"""
    union = left | right
    if not union:
        return 0.0
    return float(len(left & right)) / float(len(union))


def structural_distance(item_a, item_b):
    """两套候选的结构差异度（0 = 完全相同，1 = 主精灵与关联都不重叠）。

    主精灵集合占 80% 权重、契约/召唤/神使本体集合占 20%：扫榜换阵容时决定性的是
    「谁上场」，契约/召唤只做微调；两者都不重叠才是真正的互补阵容。
    """
    mains_a, links_a = candidate_signature(item_a)
    mains_b, links_b = candidate_signature(item_b)
    return round((1.0 - _jaccard(mains_a, mains_b)) * 0.8
                 + (1.0 - _jaccard(links_a, links_b)) * 0.2, 9)


def _prior_score(index, total):
    """排位先验（1 = 最靠前，0 = 最靠后）：只用来破多样性并列，不改变「好的候选优先」。"""
    if total <= 1:
        return 1.0
    return 1.0 - float(index) / float(total - 1)


def diversity_select(candidates, limit, prior_weight=DIVERSITY_PRIOR_WEIGHT):
    """确定性贪心多样性选择：先保底第 1 名强代表，之后每步按
    `(新上阵本体数, prior_weight × 排位先验 + (1-prior_weight) × 与已选集合的最小结构距离)`
    取最大的一套。

    - **只看静态结构**（主精灵/契约本体集合 + 生成顺序），绝不读对局结果，因此零过拟合；
    - 第 1 名（按生成顺序，即模板库的排名优先序）**无条件保底入选**，保证最强代表不丢；
    - 第一主键是「带来多少个**还没上阵过**的主精灵本体」：扫榜换对手靠的是「不同本体打不同守阵」，
      实测（24 套池 × 100 条守阵，调参段 1–30 / 验证段 31–100）把 ≥50% 覆盖从
      旧口径 15/30+25/70 提到 19/30+35/70，而纯结构距离（pri=0.5）在这份数据上几乎无增益；
      第二主键才是「排位先验 + 最小距离」，用来在同样能补新本体的几套里挑更靠前、更不雷同的；
    - 并列时按原始顺序（稳定排序），同一输入永远给出同一组候选；
    - `limit >= len(candidates)` 时原样返回（没有可挑的余量）。
    返回 `(selected, info)`；info 记录池容量、平均两两差异度与最小差异度（报告用）。
    """
    items = list(candidates or ())
    total = len(items)
    limit = max(0, int(limit or 0))
    if limit <= 0 or not items:
        return [], {"pool_size": total, "selected": 0, "diversity_avg_distance": 0.0,
                    "diversity_min_distance": 0.0, "prior_weight": float(prior_weight),
                    "new_races_gained": 0}
    if len(items) <= limit:
        selected = list(items)
    else:
        selected = [items[0]]
        covered = set(candidate_signature(items[0])[0])
        remaining = list(range(1, len(items)))
        while len(selected) < limit and remaining:
            best_index, best_key, best_new = None, None, 0
            for index in remaining:
                mains, _links = candidate_signature(items[index])
                new_races = len(mains - covered)
                distance = min(structural_distance(items[index], chosen)
                               for chosen in selected)
                key = (new_races,
                       round(float(prior_weight) * _prior_score(index, total)
                             + (1.0 - float(prior_weight)) * distance, 9),
                       -index)
                if best_key is None or key > best_key:
                    best_index, best_key, best_new = index, key, new_races
            selected.append(items[best_index])
            covered |= set(candidate_signature(items[best_index])[0])
            remaining.remove(best_index)
    # 多样性指标：已选集合的平均两两差异度与最小差异度（0–1，越大越互补）
    distances = []
    for left in range(len(selected)):
        for right in range(left + 1, len(selected)):
            distances.append(structural_distance(selected[left], selected[right]))
    covered_all = set()
    for item in selected:
        covered_all |= set(candidate_signature(item)[0])
    info = {"pool_size": total, "selected": len(selected),
            "diversity_avg_distance": (round(sum(distances) / len(distances), 6)
                                       if distances else 0.0),
            "diversity_min_distance": round(min(distances), 6) if distances else 0.0,
            "prior_weight": float(prior_weight),
            "distinct_main_races": len(covered_all),
            "new_races_gained": (len(covered_all)
                                 - len(set(candidate_signature(selected[0])[0]))
                                 if selected else 0)}
    return selected, info


def portfolio_coverage(ranking, opponents=None):
    """多套候选的**组合互补覆盖**与分档摘要（R2-B2 观测块，纯统计、不改任何既有字段）。

    输入 `ranking` 是 `_summarize_candidate` 产出的排行榜行（每行带 matchups 逐守阵明细）；
    口径：

    - `best_single_cov50`：**单套最佳**在 ≥50% 胜率上的守阵覆盖数（各套里取最大）；
    - `oracle_cov50`：**多套组合**里任意一套 ≥50% 的守阵数（联合互补覆盖）；
    - `complementarity_gain`：`oracle_rate50 - best_single_rate50`（组合比单套多覆盖的比例）。
    
    分母统一取「所有候选评估过的守阵并集」，某套没打到的守阵按 0 胜率计（不虚增覆盖）。
    另给 `opponent_tiers`：按守阵名次段（1–5 / 6–10 / 11–20 / 21+ / 无名次）汇总
    「哪套候选在该档最强、该档 ≥50% 覆盖率」，用于判断互补候选是否集中在某一档。
    """
    rows = [row for row in (ranking or ()) if isinstance(row, dict)]
    per_opponent = {}
    meta = {}
    for row in rows:
        for matchup in row.get("matchups") or ():
            opponent_id = matchup.get("opponent_id")
            if opponent_id is None:
                continue
            per_opponent.setdefault(opponent_id, {})[row.get("formation_code")] = (
                matchup.get("win_rate") or 0.0)
            if opponent_id not in meta:
                meta[opponent_id] = matchup
    opponent_ids = sorted(per_opponent)
    total = len(opponent_ids)
    threshold = COVERAGE_THRESHOLDS[0]
    coverage = {}
    for row in rows:
        code = row.get("formation_code")
        coverage[code] = sum(1 for opponent_id in opponent_ids
                             if per_opponent[opponent_id].get(code, 0.0) >= threshold)
    oracle_ids = [opponent_id for opponent_id in opponent_ids
                  if any(value >= threshold
                         for value in per_opponent[opponent_id].values())]
    best_code = max(coverage, key=lambda code: coverage[code]) if coverage else None
    best_single = coverage.get(best_code, 0) if best_code is not None else 0
    result = {
        "candidates": len(rows),
        "opponents": total,
        "best_single_code": best_code,
        "best_single_cov50": best_single,
        "best_single_rate50": round(float(best_single) / total, 9) if total else 0.0,
        "oracle_cov50": len(oracle_ids),
        "oracle_rate50": round(float(len(oracle_ids)) / total, 9) if total else 0.0,
        "coverage_50_by_candidate": [
            {"formation_code": row.get("formation_code"), "label": row.get("label"),
             "cov50": coverage.get(row.get("formation_code"), 0)} for row in rows],
    }
    result["complementarity_gain"] = round(result["oracle_rate50"] - result["best_single_rate50"],
                                           9)
    result["opponent_tiers"] = _tier_summary(rows, per_opponent, meta)
    return result


#: 守阵分档边界（含左端点）：1–5、6–10、11–20、21+、无名次
OPPONENT_TIER_EDGES = ((1, 5), (6, 10), (11, 20), (21, None))


def _tier_of(rank):
    if not isinstance(rank, int) or rank <= 0:
        return "无名次"
    for low, high in OPPONENT_TIER_EDGES:
        if rank >= low and (high is None or rank <= high):
            return "%d–%d" % (low, high) if high is not None else "%d+" % low
    return "无名次"


def _tier_summary(rows, per_opponent, meta):
    """按守阵名次段汇总：该档守阵数、档内 ≥50% 覆盖率、该档最强候选与最佳单档覆盖套数。"""
    buckets = {}
    for opponent_id in sorted(per_opponent):
        tier = _tier_of((meta.get(opponent_id) or {}).get("rank"))
        buckets.setdefault(tier, []).append(opponent_id)
    out = {}
    for tier, ids in sorted(buckets.items()):
        threshold = COVERAGE_THRESHOLDS[0]
        best_row, best_cov = None, 0
        for row in rows:
            code = row.get("formation_code")
            cov = sum(1 for opponent_id in ids
                      if per_opponent[opponent_id].get(code, 0.0) >= threshold)
            if cov > best_cov:
                best_row, best_cov = row, cov
        oracle = sum(1 for opponent_id in ids
                     if any(value >= threshold
                            for value in per_opponent[opponent_id].values()))
        out[tier] = {"opponents": len(ids), "oracle_cov50": oracle,
                     "oracle_rate50": round(float(oracle) / len(ids), 9) if ids else 0.0,
                     "best_single_label": (best_row or {}).get("label"),
                     "best_single_cov50": best_cov,
                     "best_single_rate50": round(float(best_cov) / len(ids), 9) if ids else 0.0}
    return out


def _candidate_mode(mode):
    """扫榜候选的合法性口径：all 时按最严格的传奇 5+1（三套规则下都合法）。

    注意：这个「最严格」只用于**手工代码**校验；自动生成的候选改用 `_bucket_modes()`
    分桶生成（Phase 2 / S1），否则 6+1 守阵会被 5 主候选去打。
    """
    return arena_config.MODE_ARENA_LEGEND if mode == MODE_ALL else mode


def _scene_capacity(scene=None, mode=None):
    """场景/模式的上阵主精灵上限（6 或 5；未知返回 None）。"""
    main_limit, _link = cand_mod.scene_limits(scene, mode=mode)
    return main_limit


def _bucket_modes(mode, scene_name=None):
    """模式 → 需要生成的候选桶：all 时按 6+1 / 5+1 各生成一桶（Phase 2 / S1）。

    诊断结论：旧实现 `mode=all` 统一用传奇 5+1 规则生成 5 主候选，却要打 142/184 条 6+1 守阵
    （77.2% 是「以少打多」），加权通吃率被系统性低估。现在按守阵自身的编队容量分桶：
    6+1（经典 + 排位）用 `arena_classic` 规则生成 6 主，5+1（传奇）用 `arena_legend` 生成 5 主。
    """
    if mode != MODE_ALL:
        return [mode]
    out = [arena_config.MODE_ARENA_CLASSIC, arena_config.MODE_ARENA_LEGEND]
    if scene_name:
        main_limit = _scene_capacity(scene_name)
        mapped = arena_config.mode_of_scene(scene_name)
        if mapped is None:
            return out
        out = [mapped] if main_limit is None else [m for m in out
                                                   if _scene_capacity(None, mode=m) == main_limit]
        if not out:
            out = [mapped]
    return out


def _bucket_label(main_limit):
    return "%d+1" % int(main_limit) if main_limit else "未知编队"


def _inspect_candidate(context, code, mode, bans):
    """单套阵型代码 → (candidate | None, 中文错误)。"""
    src, roster = context["src"], context["roster"]
    if not isinstance(code, str) or not code.strip():
        return None, "阵型代码为空"
    try:
        decoded = eval_mod.decode(code.strip())
    except Exception as exc:                                # noqa: BLE001 - 解不开就是非法
        return None, "阵型代码无法解析：%s：%s" % (type(exc).__name__, exc)
    if not cand_mod.roundtrip_ok(code.strip()):
        return None, "阵型代码往返校验失败（encode→decode 不一致）"
    info, by_base, base_of, bases = cand_mod.roster_maps(src, roster)
    rule = arena_config.get_mode_rule(_candidate_mode(mode), bans=bans) if mode else None
    errors = lineup_mod._validate_decoded_formation(src, code.strip(), roster, None,
                                                    mode=_candidate_mode(mode), bans=bans)
    errors += cand_mod._count_errors(decoded, rule)
    inspected = cand_mod.inspect_code(src, roster, decoded, info, by_base)
    if not inspected.get("ok"):
        errors.append("阵型结构与背包对不上：%s" % (inspected.get("errors") or ["未知原因"])[0])
    elif not inspected.get("mains"):
        errors.append("背包里没有这套阵型的主精灵")
    if errors:
        return None, "；".join(str(item) for item in errors[:3])
    normalized = cand_mod.normalize_races(decoded, base_of)
    plan = cand_mod.lineup_of_code(normalized)
    # Phase 2（P1-4）：手写代码的阵型加成由代码自带；这里如实解出来，供报告做口径自查
    affix_in_code = eval_mod._as_int(decoded.get("a"))
    return {"code": code.strip(), "label": None, "source": "manual", "roundtrip_ok": True,
            "affix_in_code": affix_in_code,
            "lineup": _lineup_summary(plan, bases), "plan": plan}, None


def prepare_candidates(context, codes=(), mode=MODE_ALL, bans=None, max_candidates=5,
                       capture_dir=None, scene_name=None, affix=None):
    """候选攻阵：自定义 AQ...LEGEND 代码优先，否则用当前模式模板库 Top N。

    返回 {"candidates", "invalid", "stats", "mode"}；非法代码逐条给中文原因（不静默丢弃）。

    Phase 2（P1-4）：`affix` 会写进自动生成候选的阵型代码（评估档位 = 交付档位）；
    候选行统一带 `affix_in_code` / `affix_evaluated` / `affix_match`，显式档位与代码不一致会被报告发现。
    """
    mode = normalize_sweep_mode(mode)
    candidate_mode = _candidate_mode(mode)
    ban = arena_config.normalize_bans(bans)
    invalid = []
    candidates = []
    stats = {"source": "manual" if codes else "templates", "requested": len(list(codes or ())),
             "invalid": 0, "generated": 0}
    seen = set()
    for index, code in enumerate(codes or ()):
        if not code:
            continue
        item, error = _inspect_candidate(context, code, mode, ban)
        if item is None:
            invalid.append({"code": str(code), "index": index, "error": error})
            stats["invalid"] += 1
            continue
        if item["code"] in seen:
            continue
        seen.add(item["code"])
        item["label"] = "自定义 %d" % (len(candidates) + 1)
        item["affix"] = item.get("affix_in_code")
        item["affix_evaluated"] = int(affix) if affix is not None else item.get("affix_in_code")
        item["affix_match"] = (None if item.get("affix_in_code") is None
                               else item["affix_in_code"] == item["affix_evaluated"])
        candidates.append(item)
        if len(candidates) >= max_candidates:
            break
    if candidates or codes:
        stats["generated"] = len(candidates)
        return {"candidates": candidates, "invalid": invalid, "stats": stats, "mode": mode}
    # ---- 自动生成：按编队容量分桶（Phase 2 / S1）----
    buckets = []
    for bucket_mode in _bucket_modes(mode, scene_name=scene_name):
        scene = scene_name or arena_config.scene_of_mode(bucket_mode)
        main_limit, _link_limit = cand_mod.scene_limits(scene, mode=bucket_mode)
        buckets.append((bucket_mode, scene, main_limit))
    bases = cand_mod.roster_maps(context["src"], context["roster"])[3]
    # all 模式每个桶至少 1 套（否则 5+1 守阵一条对局也打不了）；单模式仍严格服从 max_candidates
    per_bucket = max(1, int(max_candidates) // max(1, len(buckets)))
    # R2-B2：先建一个**比需求大得多**的合法候选池，再在桶内做确定性贪心多样性选择。
    # 池容量 = max(need × POOL_FACTOR, POOL_MIN)，封顶 POOL_MAX（受控耗时）。
    gen_stats_all = []
    diversity_all = []
    for bucket_index, (bucket_mode, scene, main_limit) in enumerate(buckets):
        need = per_bucket if bucket_index < len(buckets) - 1 else max(
            1, int(max_candidates) - per_bucket * (len(buckets) - 1))
        quota = min(POOL_MAX, max(POOL_MIN, need * POOL_FACTOR))
        with eval_mod.memoized_registry():
            generated, gen_stats = cand_mod.generate_candidates(
                context["src"], context["roster"], capture_dir=capture_dir,
                max_candidates=quota, scene_name=scene, mode=bucket_mode, bans=ban,
                affix=affix)
        bucket_items = []
        for index, item in enumerate(generated):
            # 跨桶去重：前一个桶已选中的代码不再进池（同一代码不会跨桶重复选中）
            if item["code"] in seen:
                continue
            label = item.get("label") or ("模板 %d" % (index + 1))
            if len(buckets) > 1:
                label = "%s·%s" % (_bucket_label(main_limit), label)
            affix_in_code = eval_mod._as_int(item.get("affix"))
            bucket_items.append({"code": item["code"], "label": label,
                                 "source": item.get("source") or "template",
                                 "roundtrip_ok": True,
                                 "affix": item.get("affix"),
                                 "affix_in_code": affix_in_code,
                                 "affix_evaluated": (int(affix) if affix is not None
                                                     else affix_in_code),
                                 "affix_match": (None if affix is None
                                                 else affix_in_code == int(affix)),
                                 "lineup": _lineup_summary(item.get("lineup") or {}, bases),
                                 "plan": item.get("lineup") or {},
                                 "mode": bucket_mode, "main_limit": main_limit,
                                 "warnings": list(item.get("warnings") or ())})
        # 桶内多样性选择：只按**静态结构**（主精灵/契约本体集合）挑，绝不看对局结果。
        # 选择器本身按代码判重，这里再挡一道跨桶重复（同一代码不会进两个桶）。
        picked, diversity = diversity_select(bucket_items, need)
        added = 0
        for item in picked:
            if item["code"] in seen:
                continue
            seen.add(item["code"])
            candidates.append(item)
            added += 1
        diversity["mode"] = bucket_mode
        diversity["main_limit"] = main_limit
        diversity["pool_generated"] = len(generated)
        diversity["pool_legal"] = len(bucket_items)
        diversity["requested"] = need
        diversity["picked"] = added
        diversity_all.append(diversity)
        gen_stats_all.append(dict(gen_stats, mode=bucket_mode, main_limit=main_limit,
                                  pool_count=len(bucket_items), picked=added, requested=need))
    stats["generated"] = len(candidates)
    stats["buckets"] = [{"mode": item.get("mode"), "main_limit": item.get("main_limit"),
                         "count": item.get("count"), "source_a": item.get("source_a"),
                         "source_b": item.get("source_b"), "skipped": item.get("skipped"),
                         "pool_count": item.get("pool_count"), "picked": item.get("picked"),
                         "requested": item.get("requested")}
                        for item in gen_stats_all]
    # R2-B2 观测块：候选池容量与已选集合的结构差异度（纯静态，零过拟合）
    stats["diversity"] = diversity_all
    stats["selection"] = "diversity"
    stats["generation"] = dict((key, sum(int(item.get(key) or 0) for item in gen_stats_all))
                               for key in ("count", "source_a", "source_b", "skipped",
                                           "deduped", "substitutions", "repairs"))
    warnings_out = []
    for item in gen_stats_all:
        for text in (item.get("warnings") or ()):
            if text not in warnings_out:
                warnings_out.append(text)
    stats["warnings"] = warnings_out
    return {"candidates": candidates, "invalid": invalid, "stats": stats, "mode": mode}


# ---------------------------------------------------------------- 多进程评估

#: 每个 Worker 的常驻状态（资源 + 每条守阵的敌方装配缓存 + 禁选）
_SWEEP = {}


def sweep_worker_init(config):
    """Worker 初始化：优先从共享内存还原上下文，否则读磁盘快照/冷加载（R3-1 复用）。

    扫榜的 worker 与推荐器共用同一套上下文分发协议：主进程把上下文写进共享内存（`config
    ["shm"]`），worker 只做 `pickle.loads`（约 0.17 s），不再各自重解析 15 个官方 SWF。
    共享内存不可用/反序列化失败时自动降级到 `load_context`（磁盘快照命中约 0.2 s）。
    """
    started = time.perf_counter()
    source = "cold"
    context = None
    shm_info = (config or {}).get("shm")
    if isinstance(shm_info, dict) and shm_info.get("name"):
        try:
            context = eval_mod.context_from_shared(shm_info)
            source = "shm"
        except Exception:                          # noqa: BLE001 - 共享内存失效就回退
            context = None
            source = "shm-fallback"
    if context is None:
        context = eval_mod.load_context(cache_dir=config.get("cache_dir"),
                                        program_dir=config.get("program_dir"),
                                        roster_path=config.get("roster_path"),
                                        offline=config.get("offline", True))
        if source == "cold":
            source = str(context.get("context_source") or "cold")
    context = eval_mod._complete_worker_context(context, config, source)
    _SWEEP.clear()
    _SWEEP.update({"context": context, "caches": {},
                   "bans": arena_config.normalize_bans((config or {}).get("bans")),
                   "stats": {"resource_loads": 1, "defender_builds": 0, "matchups": 0,
                             "seeds_run": 0, "pid": os.getpid(), "context_source": source,
                             "init_seconds": round(time.perf_counter() - started, 4)}})
    return _SWEEP["stats"]


def prime_sweep_worker(context, bans=None):
    """单进程路径：直接复用父进程已加载的资源（workers=1 不重复加载）。"""
    _SWEEP.clear()
    _SWEEP.update({"context": context, "caches": {},
                   "bans": arena_config.normalize_bans(bans),
                   "stats": {"resource_loads": 0, "defender_builds": 0, "matchups": 0,
                             "seeds_run": 0, "pid": os.getpid(), "init_seconds": 0.0,
                             "primed": True}})
    return _SWEEP["stats"]


def _cache_of(opponent, scene, key=None):
    """按守阵 id 缓存敌方装配（同一 Worker 内每条守阵只装配一次）。"""
    key = key or opponent.get("opponent_id") or opponent.get("id") or "%s:%s" % (
        opponent.get("uid"), opponent.get("name"))
    cache = _SWEEP["caches"].get(key)
    if cache is None:
        cache = eval_mod.DefenderCache(_SWEEP["context"], eval_mod.normalize_opponent(opponent),
                                       scene)
        _SWEEP["caches"][key] = cache
        _SWEEP["stats"]["defender_builds"] += 1
    return cache


def sweep_worker_eval(job):
    """一个任务 = 一套攻阵 × 一条守阵 × seeds 颗种子 → 逐场轻量结果。"""
    if not _SWEEP:
        raise RuntimeError("扫榜 Worker 未初始化：请先调用 sweep_worker_init(config)")
    opponent = job.get("opponent") or {}
    code = job.get("code")
    seeds = list(job.get("seeds") or ())
    out = {"candidate_index": job.get("candidate_index"), "opponent_id": job.get("opponent_id"),
           "runs": [], "error": None, "build_seconds": 0.0, "run_seconds": 0.0}
    started = time.perf_counter()
    try:
        cache = _cache_of(opponent, job.get("scene") or "排位赛", key=job.get("opponent_id"))
        inp, _warnings = eval_mod.build_input(cache, code, job.get("affix"),
                                              mode=job.get("mode"), bans=_SWEEP.get("bans"))
    except Exception as exc:                                # noqa: BLE001 - 单套失败不拖垮整批
        out["error"] = "装配失败：%s：%s" % (type(exc).__name__, exc)
        out["build_seconds"] = time.perf_counter() - started
        out["runs"] = [{"seed": seed, "winner": None, "rounds": None, "reason": None,
                        "alive": None, "unsupported": 0, "unsupported_unique": 0,
                        "unsupported_samples": [], "max_round_hit": False,
                        "error": out["error"]} for seed in seeds]
        return out
    out["build_seconds"] = time.perf_counter() - started
    run_started = time.perf_counter()
    try:
        out["runs"] = eval_mod.run_seeds(inp, seeds, cache.context["plugins"],
                                         max_rounds=job.get("max_rounds"))
    except Exception as exc:                                # noqa: BLE001
        out["error"] = "跑批失败：%s：%s" % (type(exc).__name__, exc)
    out["run_seconds"] = time.perf_counter() - run_started
    _SWEEP["stats"]["matchups"] += 1
    _SWEEP["stats"]["seeds_run"] += len(seeds)
    return out


def _default_workers():
    try:
        count = os.cpu_count() or 1
    except NotImplementedError:
        count = 1
    return max(1, min(8, int(count) - 1))


def _cancel_requested(cancel_check=None, cancel_event=None):
    if isinstance(cancel_event, threading.Event) and cancel_event.is_set():
        return True
    if callable(cancel_check):
        try:
            return bool(cancel_check())
        except Exception:                                  # noqa: BLE001 - 取消钩子出错按未取消
            return False
    return False


# ---------------------------------------------------------------- M3：新求解器后端

#: sweep(..., solver=...) 认的新求解器别名（None / legacy / "" 仍是旧版模板扫榜）
SOLVER_LEGACY = "legacy"
SOLVER_POOL_ALIASES = ("map_elites", "pyribs", "pymoo", "pymoo_nsga2", "pymoo_ga")

#: 两条强制红线（与 `recommend.DISCLAIMERS` 逐字相同；这里复述一份是为了不引入循环导入）
DISCLAIMERS = ("模拟参考（Wilson 95% 置信区间 + 相对排序），不承诺真实胜率",
               arena_config.REDLINE_PROGRESSION)


def resolve_sweep_solver(solver):
    """solver → 规范后端名：None/空串/legacy → legacy；池求解别名原样归一；其它抛 SweepError。

    **默认 None 走 legacy**，这是「既有参数与默认行为 100% 不变」的落点。
    """
    if solver is None:
        return SOLVER_LEGACY
    text = str(solver).strip().lower()
    if text in ("", SOLVER_LEGACY):
        return SOLVER_LEGACY
    if text in ("map_elites", "pyribs", "map-elites", "mapelites"):
        return "map_elites"
    if text in ("pymoo", "pymoo_nsga2", "pymoo_ga"):
        return text
    raise SweepError("solver 只能是：legacy（默认）、%s（收到 %r）"
                     % ("、".join(SOLVER_POOL_ALIASES), solver))


def _sweep_with_solver(backend, started=None, **kwargs):
    """把扫榜参数转成 solve_pool 调用，并补齐旧版 sweep 的顶层键（结构兼容）。

    关键点：

    1. 守阵筛选（mode / max_opponents / query / capture_file）与加权口径（weight_mode）
       **完全复用旧版**——两边看的是同一个守阵池；
    2. codes 仍旧当作**自定义阵型代码**：给了就热启动它们（与旧版「自定义代码优先」同义）；
    3. 进度回调复用旧版阶段词（loading / candidates / running / done），前端词表不用改；
    4. 取消（cancel_check / cancel_event）只在新求解器的批次边界生效；
    5. 返回结构与旧版 sweep 兼容：ok / mode / weight_mode / total_opponents / ranking /
       candidates / portfolio / coverage_summary / wilson_reference_only / redlines /
       disclaimers 等顶层键都在；新求解器的完整报告另挂 `solve_pool` 键。
    """
    from .solver import runner as solver_runner

    log = kwargs.get("log") or (lambda *_args, **_kwargs: None)
    emit = _progress_reporter(kwargs.get("progress_cb"))

    def progress(text):
        """新求解器只给文本（与旧版 recommend 的 progress(text) 同签名）。"""
        try:
            emit("running", 0, 1, str(text))
        except Exception:                                     # noqa: BLE001 - 进度不能拖垮求解
            pass

    started = time.perf_counter() if started is None else started
    warnings = []
    mode = normalize_sweep_mode(kwargs.get("mode"))
    weight_mode = str(kwargs.get("weight_mode") or "rank").strip().lower()
    if weight_mode not in WEIGHT_MODES:
        raise SweepError("未知加权模式：%r（可用：%s）"
                         % (weight_mode, "、".join(WEIGHT_MODES)))
    emit("loading", 0, 1, "加载资源与守阵库（%s 求解器）…" % backend)
    context = kwargs.get("context")
    capture_dir = kwargs.get("capture_dir")
    if context is None and not capture_dir:
        raise SweepError("需要 capture_dir 或 context：环境池求解要加载守阵库与官方资源")
    explicit_bans = arena_config.normalize_bans(kwargs.get("bans"))
    saved_bans = arena_config.EMPTY_BANS
    if mode != MODE_ALL and kwargs.get("use_saved_bans", True):
        saved_bans = arena_config.get_mode_bans(mode, path=kwargs.get("rules_path"))
    bans = saved_bans.merged(explicit_bans)
    codes = [code for code in (kwargs.get("codes") or ()) if code]
    workers = kwargs.get("workers")
    if workers is None:
        workers = _default_workers()
    must_include = tuple(kwargs.get("must_include_species") or ())
    speed_margin_min = kwargs.get("speed_margin_min")
    emit("candidates", 0, 1, "生成候选（%s：锚点池 + 质量多样性/进化）…" % backend)
    try:
        report = solver_runner.solve_pool(
            context=context, capture_dir=capture_dir,
            capture_file=kwargs.get("capture_file"), mode=mode,
            weight_mode=weight_mode,
            max_opponents=kwargs.get("max_opponents"), query=kwargs.get("query"),
            solver=backend, preset=kwargs.get("preset") or "standard",
            workers=max(1, int(workers)), anchor_size=kwargs.get("anchor_size"),
            portfolio_size=kwargs.get("portfolio_size") or 3,
            must_include_species=must_include, speed_margin_min=speed_margin_min,
            bans=bans, affix=kwargs.get("affix"), template_codes=tuple(codes),
            holdout_seeds=kwargs.get("holdout_seeds") or 0,
            holdout_seed_start=kwargs.get("holdout_seed_start") or 1000,
            max_rounds=kwargs.get("max_rounds"),
            progress=progress, log=log, cache_dir=kwargs.get("cache_dir"),
            program_dir=kwargs.get("program_dir"),
            roster_path=kwargs.get("roster_path"),
            offline=kwargs.get("offline", True),
            solver_options=dict(kwargs.get("solver_options") or {}))
    except SweepError:
        raise
    except Exception as exc:                                  # noqa: BLE001 - 给人话
        raise SweepError("环境池求解失败：%s：%s" % (type(exc).__name__, exc))
    for text in report.get("warnings") or ():
        if text not in warnings:
            warnings.append(text)
    if codes:
        warnings.append("自定义阵型代码 %d 条已作为热启动注入（solve_pool）" % len(codes))
    blocked = _cancel_requested(kwargs.get("cancel_check"), kwargs.get("cancel_event"))
    result = _sweep_report(report, backend, mode, weight_mode, workers, started, warnings,
                           dict(kwargs), blocked)
    emit("cancelled" if blocked else "done", 1, 1,
         "扫榜已取消（环境池求解已完成，结果保留）" if blocked
         else "扫榜完成（%s 后端，%d 套候选，单套最佳加权通吃 %s）"
         % (backend, len(result.get("candidates") or ()),
            _pct((result.get("coverage_summary") or {}).get("best_single_weighted_wr"))))
    return result


def _sweep_report(report, backend, mode, weight_mode, workers, started, warnings,
                  params, cancelled):
    """新求解器报告 → 旧版 sweep 兼容结构（既有顶层键全部补齐，绝不改语义）。"""
    ranking = list(report.get("ranking") or ())
    portfolio = dict(report.get("portfolio") or {})
    coverage = dict(report.get("coverage_summary") or {})
    # 守阵分布取自**守阵池**本身（不是候选行）：runner 把全量池的模式分布写进
    # anchor_pool.by_mode；缺失时退回按锚点逐条统计。
    anchor = dict(report.get("anchor_pool") or {})
    by_mode = dict(anchor.get("by_mode") or {})
    if not by_mode:
        for entry in anchor.get("defenders") or ():
            key = (entry or {}).get("mode") or "unknown"
            by_mode[key] = by_mode.get(key, 0) + 1
    pool_stats = dict(report.get("pool_stats") or {})
    with_rank = int(pool_stats.get("with_rank") or 0)
    with_power = int(pool_stats.get("with_power") or 0)
    with_bi = int(pool_stats.get("with_bi") or 0)
    params_out = dict(report.get("params") or {})
    result = {
        "ok": bool(report.get("ok")),
        "cancelled": bool(cancelled),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "mode": mode, "mode_label": mode_label(mode),
        "bans": dict(report.get("bans") or ()),
        "weight_mode": weight_mode, "weight_label": WEIGHT_LABELS[weight_mode],
        "weight_info": dict(report.get("weight_info") or ()),
        "total_opponents": int(report.get("total_opponents") or 0),
        "matched_opponents": int(report.get("total_opponents") or 0),
        "total_jobs": 0, "done_jobs": 0, "skipped_pairs": 0,
        "seeds": int(params.get("seeds") or 0),
        "affix": params_out.get("affix"),
        "top_k": int(params.get("top_k") or DEFAULT_TOP_K),
        "elapsed_s": round(time.perf_counter() - started, 3),
        "opponents_summary": {"by_mode": by_mode, "by_task": {},
                              "with_rank": with_rank, "with_power": with_power,
                              "with_bi": with_bi},
        "candidates": ranking, "ranking": ranking,
        "portfolio": portfolio, "coverage_summary": coverage,
        "invalid_candidates": [],
        "candidate_stats": {"solver": backend, "anchor_pool": anchor,
                            "selection": backend,
                            "archive": dict(report.get("archive_summary") or ()),
                            "search": dict(report.get("search") or ())},
        "failures": [], "warnings": list(warnings or ()),
        "params": {"mode": mode, "weight_mode": weight_mode,
                   "seeds": params.get("seeds"),
                   "max_candidates": params.get("max_candidates"),
                   "max_opponents": params.get("max_opponents"),
                   "workers": int(workers), "affix": params_out.get("affix"),
                   "capture_file": params.get("capture_file"),
                   "query": params.get("query"), "solver": backend,
                   "preset": params_out.get("preset"),
                   "anchor_size": int(anchor.get("anchor_size") or 0),
                   "portfolio_size": int(params_out.get("portfolio_size") or 0)},
        "wilson_reference_only": bool(report.get("wilson_reference_only")),
        "reference_note": report.get("reference_note"),
        "redlines": list(report.get("redlines") or arena_config.REDLINES),
        "disclaimers": list(report.get("disclaimers") or DISCLAIMERS),
        # ---- 新求解器专属（旧字段一个不改，想看细节的读这几个）----
        "solve_pool": report,
        "solver_backend": backend,
        "evaluation": dict(report.get("evaluation") or ()),
        "archive_summary": dict(report.get("archive_summary") or ()),
        "anchor_pool": anchor,
        "best_single": report.get("best_single"),
        "holdout": report.get("holdout"),
    }
    return result

# ---------------------------------------------------------------- 主流程

def _progress_reporter(progress_cb):
    started = time.perf_counter()

    def emit(phase, done, total, message, **extra):
        if not callable(progress_cb):
            return
        percent = (100.0 * done / total) if total else 0.0
        payload = {"phase": phase, "done": int(done), "total": int(total),
                   "percent": round(min(100.0, max(0.0, percent)), 1),
                   "message": message, "elapsed_s": round(time.perf_counter() - started, 3)}
        payload.update(extra)
        try:
            progress_cb(payload)
        except Exception:                                  # noqa: BLE001 - 进度回调失败不影响扫榜
            pass

    return emit


def _matchup_rows(stats_list, top_k=DEFAULT_TOP_K):
    """逐守阵明细 → (最克 Top K, 最怕 Bottom K)（排序确定性）。"""
    valid = [item for item in stats_list if item.get("total")]
    best = sorted(valid, key=lambda item: (-item.get("win_rate", 0.0),
                                           -item.get("wilson_lower", 0.0),
                                           item.get("rank") if item.get("rank") is not None else 10 ** 6,
                                           str(item.get("opponent_id"))))[:top_k]
    worst = sorted(valid, key=lambda item: (item.get("win_rate", 0.0),
                                            item.get("wilson_lower", 0.0),
                                            item.get("rank") if item.get("rank") is not None else 10 ** 6,
                                            str(item.get("opponent_id"))))[:top_k]
    return copy.deepcopy(best), copy.deepcopy(worst)


def _summarize_candidate(candidate, per_opponent, opponents_by_id, top_k=DEFAULT_TOP_K):
    """一套攻阵的逐守阵结果 → 排行榜行（加权通吃率、Wilson、覆盖、最克/最怕）。"""
    stats_list = []
    all_runs = []
    for opponent_id, runs in per_opponent.items():
        opponent = opponents_by_id.get(opponent_id) or {}
        stats = eval_mod.aggregate_runs(runs)
        all_runs.extend(runs)
        stats_list.append({"opponent_id": opponent_id, "uid": opponent.get("uid"),
                           "name": opponent.get("name"), "task": opponent.get("task"),
                           "task_name": opponent.get("task_name"), "mode": opponent.get("mode"),
                           "scene": opponent.get("scene"), "rank": opponent.get("rank"),
                           "power": opponent.get("power"), "bi": opponent.get("bi"),
                           "weight": opponent.get("weight"),
                           "wins": stats.get("wins"), "total": stats.get("total"),
                           "win_rate": stats.get("win_rate"),
                           "wilson_lower": stats.get("wilson_lower"),
                           "wilson_upper": stats.get("wilson_upper"),
                           "avg_rounds": stats.get("avg_rounds"), "errors": stats.get("errors"),
                           "max_round_rate": stats.get("max_round_rate")})
    matched = [item for item in stats_list if item.get("total")]
    total_weight = sum(item.get("weight") or 0.0 for item in matched)
    if total_weight > 0:
        weighted = sum((item.get("weight") or 0.0) * item["win_rate"] for item in matched) / total_weight
    else:
        weighted = 0.0
    unweighted = (sum(item["win_rate"] for item in matched) / len(matched)) if matched else 0.0
    overall = eval_mod.aggregate_runs(all_runs)
    counts = {}
    for threshold in COVERAGE_THRESHOLDS:
        count = sum(1 for item in matched if item["win_rate"] >= threshold)
        counts["coverage_%d" % int(round(threshold * 100))] = count
        counts["coverage_%d_rate" % int(round(threshold * 100))] = (
            float(count) / len(matched)) if matched else 0.0
    best, worst = _matchup_rows(stats_list, top_k=top_k)
    row = {
        "rank": None,
        "label": candidate.get("label"),
        "source": candidate.get("source"),
        "formation_code": candidate.get("code"),
        "code": candidate.get("code"),
        "code_roundtrip_ok": bool(candidate.get("roundtrip_ok", True)),
        "main_limit": candidate.get("main_limit"),
        "bucket_mode": candidate.get("mode"),
        # Phase 2（P1-4）：扫榜候选也必须能自查「评估档位 = 交付代码档位」
        "affix_in_code": candidate.get("affix_in_code"),
        "affix_evaluated": candidate.get("affix_evaluated"),
        "affix_match": candidate.get("affix_match"),
        "lineup": candidate.get("lineup"),
        "weighted_winrate": round(float(weighted), 9),
        "unweighted_winrate": round(float(unweighted), 9),
        "wilson_low": overall.get("wilson_lower"),
        "wilson_high": overall.get("wilson_upper"),
        "wilson": [overall.get("wilson_lower"), overall.get("wilson_upper")],
        "wins": overall.get("wins"), "total": overall.get("total"),
        "errors": overall.get("errors"),
        "avg_rounds": overall.get("avg_rounds"),
        "coverage_50": counts.get("coverage_50", 0),
        "coverage_50_rate": round(counts.get("coverage_50_rate", 0.0), 9),
        "coverage_70": counts.get("coverage_70", 0),
        "coverage_70_rate": round(counts.get("coverage_70_rate", 0.0), 9),
        "opponents_evaluated": len(matched),
        "best_matchups": best,
        "worst_matchups": worst,
        "matchups": stats_list,
        "warnings": list(candidate.get("warnings") or ()),
    }
    return row


def _ranking_key(row):
    return (-row.get("weighted_winrate", 0.0), -row.get("wilson_low", 0.0),
            -row.get("coverage_70", 0), -row.get("unweighted_winrate", 0.0),
            str(row.get("formation_code")))


def sweep(context=None, capture_dir=None, mode=MODE_ALL, weight_mode="rank", codes=(),
          max_candidates=5, max_opponents=None, seeds=DEFAULT_SEEDS, workers=None,
          affix=None, top_k=DEFAULT_TOP_K, progress_cb=None, cancel_check=None,
          cancel_event=None, capture_file=None, query=None, max_rounds=None,
          cache_dir=None, program_dir=None, roster_path=None, offline=True, log=None,
          bans=None, rules_path=None, use_saved_bans=True, solver=None,
          must_include_species=(), speed_margin_min=None, portfolio_size=3,
          anchor_size=None, zero_template=False, solver_options=None, preset=None,
          holdout_seeds=0,
          holdout_seed_start=1000):
    """通用攻阵批量扫榜主流程（结构化结果可直接 JSON 序列化）。

    参数：
    - mode：arena_classic / arena_legend / ranked / all（守阵库筛选口径）；
    - weight_mode：rank / power / uniform；
    - codes：自定义 AQ...LEGEND；为空时用当前模式模板库 Top max_candidates；
    - seeds：每套攻阵 × 每条守阵的种子数；
    - progress_cb(payload) 实时进度；cancel_check() 或 threading.Event 取消；
    - affix：我方阵型加成（None = 与每条守阵同款，对称口径）；
    - bans：显式禁选（BanList/dict）；use_saved_bans=True 且 mode != all 时，会合并
      arena_config.get_mode_bans(mode, path=rules_path) 的持久化禁选（并集去重），
      use_saved_bans=False 时只用显式 bans。
    - solver：**M3 新增，默认 None 表示旧逻辑 100% 不变**。给 map_elites / pyribs /
      pymoo（及其别名）时改走 aoqi_sim.solver.runner.solve_pool（锚点池粗评 + 全量池精评
      + 互补阵容包），返回结构与旧版扫榜**兼容**（同样的 ok / ranking / candidates /
      portfolio / coverage_summary / redlines / disclaimers / wilson_reference_only 等顶层键）；
      legacy / None 走原来的模板扫榜；其它值抛 SweepError。
    - must_include_species / speed_margin_min：只在 solver 走新求解器时生效（CP-SAT 硬约束）。
    - portfolio_size / anchor_size / solver_options：新求解器的互补阵容包套数、锚点池规模，
      以及逐项覆盖求解器预算的字典（如 {"iterations": 4, "fine_seeds": 3}）。
    - zero_template：零模板冷启动（关掉模板库与守阵迁移）。只在新求解器里有意义——这里把它
      **透传进 solver_options**（与直接写 solver_options={"zero_template": True} 等价），
      legacy 扫榜则在 warnings 里写明「本次未应用」。
    - preset / holdout_seeds / holdout_seed_start：新求解器的预算档位与独立验证种子。
    返回字段见模块文档；取消时 cancelled=True 并保留已完成部分。
    """
    log = log or (lambda *_args, **_kwargs: None)
    started = time.perf_counter()
    # ---- M3：新求解器后端路由（solver=None / "legacy" 时零行为变化）----
    backend = resolve_sweep_solver(solver)
    if backend != SOLVER_LEGACY:
        # M4-1：与 recommend.recommend 同口径——zero_template 折进 solver_options 再下传
        options = dict(solver_options or {})
        if zero_template:
            options["zero_template"] = True
        return _sweep_with_solver(
            backend, context=context, capture_dir=capture_dir, mode=mode,
            weight_mode=weight_mode, max_opponents=max_opponents, seeds=seeds,
            workers=workers, affix=affix, top_k=top_k, progress_cb=progress_cb,
            cancel_check=cancel_check, cancel_event=cancel_event,
            capture_file=capture_file, query=query, max_rounds=max_rounds,
            cache_dir=cache_dir, program_dir=program_dir, roster_path=roster_path,
            offline=offline, log=log, bans=bans, rules_path=rules_path,
            use_saved_bans=use_saved_bans, codes=codes,
            must_include_species=must_include_species,
            speed_margin_min=speed_margin_min, portfolio_size=portfolio_size,
            anchor_size=anchor_size, solver_options=options or None,
            preset=preset, holdout_seeds=holdout_seeds,
            holdout_seed_start=holdout_seed_start, started=started)
    mode = normalize_sweep_mode(mode)
    weight_mode = str(weight_mode or "rank").strip().lower()
    if weight_mode not in WEIGHT_MODES:
        raise SweepError("未知加权模式：%r（可用：%s）"
                         % (weight_mode, "、".join(WEIGHT_MODES)))
    try:
        seeds = int(seeds)
    except (TypeError, ValueError):
        raise SweepError("seeds 应为正整数（收到 %r）" % (seeds,))
    if not 1 <= seeds <= MAX_SEEDS:
        raise SweepError("seeds 应在 1～%d 之间（收到 %d）" % (MAX_SEEDS, seeds))
    try:
        max_candidates = int(max_candidates)
    except (TypeError, ValueError):
        raise SweepError("max_candidates 应为正整数（收到 %r）" % (max_candidates,))
    if max_candidates < 1:
        raise SweepError("max_candidates 至少为 1（收到 %d）" % max_candidates)
    if not capture_dir and context is None:
        raise SweepError("需要 capture_dir 或 context：扫榜要加载守阵库与官方资源")
    emit = _progress_reporter(progress_cb)
    warnings = []
    if zero_template:
        # M4-1：legacy 扫榜的候选来自模板库（+ 自定义代码），没有「零模板」入口；
        # 不假装生效，明确写进 warnings（与 recommend.recommend 同口径）。
        warnings.append("zero_template=True 只在 solver=map_elites/pymoo 时生效；"
                        "本次使用旧版模板扫榜，该开关未应用")
    emit("loading", 0, 1, "加载资源与守阵库…")
    if context is None:
        context = eval_mod.load_context(cache_dir=cache_dir, program_dir=program_dir,
                                        roster_path=roster_path, offline=offline, log=log)
    if not capture_dir:
        capture_dir = context.get("capture_dir") or os.path.join(
            context.get("program_dir") or eval_mod.ROOT, "capture")
    loaded = load_opponents(capture_dir, mode=mode, max_opponents=max_opponents,
                            query=query, capture_file=capture_file)
    opponents = loaded["opponents"]
    warnings.extend(loaded["warnings"])
    if not opponents:
        raise SweepError("守阵库里没有符合条件的守阵（模式 %s、上限 %s、关键字 %r）"
                         % (mode, max_opponents, query))
    opponents, weight_info = apply_weights(opponents, weight_mode)
    explicit_bans = arena_config.normalize_bans(bans)
    saved_bans = arena_config.EMPTY_BANS
    if mode != MODE_ALL and use_saved_bans:
        saved_bans = arena_config.get_mode_bans(mode, path=rules_path)
    bans = saved_bans.merged(explicit_bans)
    prepared = prepare_candidates(context, codes=codes, mode=mode, bans=bans,
                                  max_candidates=max_candidates, capture_dir=capture_dir,
                                  affix=affix)
    candidates = prepared["candidates"]
    warnings.extend(prepared["stats"].get("warnings") or ())
    if not candidates:
        detail = "；".join(item.get("error") for item in prepared["invalid"][:3]) or "模板库没有生成候选"
        raise SweepError("没有可评估的合法攻阵：%s" % detail)
    total_pairs = len(candidates) * len(opponents)
    total_jobs = total_pairs
    skipped_preview = 0
    if mode == MODE_ALL:
        # 按编队容量匹配（S1）：6+1 候选只打 6+1 守阵、5+1 只打 5+1，跨桶对局直接跳过
        matched = 0
        for cand in candidates:
            for opp in opponents:
                cand_limit = cand.get("main_limit")
                opp_limit = _scene_capacity(opp.get("scene"), mode=opp.get("mode"))
                if cand_limit and opp_limit and cand_limit != opp_limit:
                    continue
                matched += 1
        skipped_preview = total_pairs - matched
        total_jobs = matched
    message = ("守阵 %d 条 × 攻阵 %d 套 = %d 个对局组（每组 %d 种子）"
               % (len(opponents), len(candidates), total_jobs, seeds))
    if skipped_preview:
        message += "；按编队容量匹配，跨编队 %d 组已跳过" % skipped_preview
    emit("candidates", 0, total_jobs, message,
         opponents=len(opponents), candidates=len(candidates))
    def opponent_spec(item):
        """扫榜摘要 → `lineup.pvp_input` 认的对手规格（cf 是抓包里的游戏阵型，cl 是原始记录）。"""
        spec = {"uid": item.get("uid"), "name": item.get("name") or "",
                "cf": item.get("cf") or {}, "cl": item.get("records") or []}
        if item.get("bi") is not None:
            spec["defense_buff"] = item.get("bi")
        return spec

    # ---- 对局构建：all 模式按编队容量匹配（6+1 候选只打 6+1 守阵，5+1 只打 5+1）----
    def opponent_capacity(opponent):
        return _scene_capacity(opponent.get("scene"), mode=opponent.get("mode"))

    jobs = []
    skipped_pairs = 0
    for cand_index, candidate in enumerate(candidates):
        cand_limit = candidate.get("main_limit")
        for opponent in opponents:
            opp_limit = opponent_capacity(opponent)
            if mode == MODE_ALL and cand_limit and opp_limit and cand_limit != opp_limit:
                skipped_pairs += 1
                continue
            jobs.append({"candidate_index": cand_index, "code": candidate["code"],
                         "affix": affix, "seeds": list(range(seeds)),
                         "opponent": opponent_spec(opponent),
                         "opponent_id": opponent["opponent_id"],
                         "scene": opponent.get("scene") or "排位赛",
                         "mode": opponent.get("mode"), "max_rounds": max_rounds})
    if not jobs:
        raise SweepError("没有可评估的对局：候选与守阵的编队容量不匹配（%d 组被跳过）"
                         % skipped_pairs)
    results = {}
    failures = []
    cancelled = False
    workers = max(1, int(workers)) if workers else _default_workers()
    config = {"cache_dir": context.get("cache_dir"), "program_dir": context.get("program_dir"),
              "roster_path": context.get("roster_path"),
              "offline": context.get("offline", True), "bans": bans.to_dict()}
    done = 0
    if workers <= 1:
        prime_sweep_worker(context, bans)
        for job in jobs:
            if _cancel_requested(cancel_check, cancel_event):
                cancelled = True
                break
            reply = sweep_worker_eval(job)
            results.setdefault(reply["candidate_index"], {})[reply["opponent_id"]] = reply["runs"]
            if reply.get("error"):
                failures.append({"candidate_index": reply["candidate_index"],
                                 "opponent_id": reply["opponent_id"], "error": reply["error"]})
            done += 1
            emit("running", done, total_jobs, "已完成 %d/%d 组" % (done, total_jobs),
                 opponents_total=len(opponents))
    else:
        mp_context = _mp_context()
        # R3-1：把已加载的上下文写进共享内存，worker 只做 pickle.loads（不再各自重解析 SWF）。
        # 失败（shared_memory 不可用/内存不足）时 `share_context_to_memory` 返回 (None, None)，
        # config 里没有 shm 键，worker 自动退回「读磁盘快照」路径，行为与旧口径逐字段一致。
        shm_block, shm_info = eval_mod.share_context_to_memory(context)
        if shm_info:
            config = dict(config, shm=shm_info)
        pool = mp_context.Pool(processes=workers, initializer=sweep_worker_init,
                               initargs=(config,))
        try:
            iterator = pool.imap_unordered(sweep_worker_eval, jobs, chunksize=1)
            while True:
                if _cancel_requested(cancel_check, cancel_event):
                    cancelled = True
                    pool.terminate()
                    break
                try:
                    reply = next(iterator)
                except StopIteration:
                    break
                results.setdefault(reply["candidate_index"], {})[reply["opponent_id"]] = reply["runs"]
                if reply.get("error"):
                    failures.append({"candidate_index": reply["candidate_index"],
                                     "opponent_id": reply["opponent_id"], "error": reply["error"]})
                done += 1
                emit("running", done, total_jobs, "已完成 %d/%d 组" % (done, total_jobs),
                     opponents_total=len(opponents))
        finally:
            try:
                pool.close()
            except Exception:                              # noqa: BLE001 - 已 terminate 时忽略
                pass
            try:
                pool.join()
            except Exception:                              # noqa: BLE001
                pass
            # 无论正常结束还是被取消/异常，共享内存块都必须 close + unlink（不泄漏命名段）
            eval_mod.release_shared_memory(shm_block)
    opponents_by_id = dict((item["opponent_id"], item) for item in opponents)
    ranking = []
    for index, candidate in enumerate(candidates):
        per_opponent = results.get(index) or {}
        row = _summarize_candidate(candidate, per_opponent, opponents_by_id, top_k=top_k)
        row["matched_opponents"] = len([item for item in row["matchups"] if item.get("total")])
        ranking.append(row)
    ranking.sort(key=_ranking_key)
    for position, row in enumerate(ranking, 1):
        row["rank"] = position
    # R2-B2 观测块：单套最佳 vs 多套组合的互补覆盖 + 分档摘要（纯统计，不参与排序）
    portfolio = {"portfolio": portfolio_coverage(ranking)}
    portfolio["coverage_summary"] = {
        "best_single_cov50": portfolio["portfolio"]["best_single_cov50"],
        "best_single_rate50": portfolio["portfolio"]["best_single_rate50"],
        "oracle_cov50": portfolio["portfolio"]["oracle_cov50"],
        "oracle_rate50": portfolio["portfolio"]["oracle_rate50"],
        "complementarity_gain": portfolio["portfolio"]["complementarity_gain"],
        "opponents": portfolio["portfolio"]["opponents"],
        "candidates": portfolio["portfolio"]["candidates"],
    }
    elapsed = time.perf_counter() - started
    by_task = {}
    for item in opponents:
        key = item.get("task") or "unknown"
        by_task[key] = by_task.get(key, 0) + 1
    result = {
        "ok": True, "cancelled": cancelled,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "mode": mode, "mode_label": mode_label(mode),
        "bans": bans.to_dict(),
        "weight_mode": weight_mode, "weight_label": WEIGHT_LABELS[weight_mode],
        "weight_info": weight_info,
        "total_opponents": len(opponents),
        "matched_opponents": ranking[0].get("matched_opponents") if ranking else 0,
        "total_jobs": total_jobs, "done_jobs": done,
        # Phase 2（S1）：all 模式按编队容量分桶后，跨桶的对局被跳过；如实记账
        "skipped_pairs": skipped_pairs,
        "seeds": seeds, "affix": affix, "top_k": top_k,
        "elapsed_s": round(elapsed, 3),
        "opponents_summary": {"by_mode": loaded["stats"]["by_mode"], "by_task": by_task,
                              "with_rank": loaded["stats"]["with_rank"],
                              "with_power": loaded["stats"]["with_power"],
                              "with_bi": loaded["stats"]["with_bi"]},
        "candidates": ranking,
        "ranking": ranking,
        # R2-B2：组合互补覆盖观测块（既有字段 100% 不变，这里只新增）
        "portfolio": portfolio["portfolio"],
        "coverage_summary": portfolio["coverage_summary"],
        "invalid_candidates": prepared["invalid"],
        "candidate_stats": prepared["stats"],
        "failures": failures[:20],
        "warnings": warnings,
        "params": {"mode": mode, "weight_mode": weight_mode, "seeds": seeds,
                   "max_candidates": max_candidates, "max_opponents": max_opponents,
                   "workers": workers, "affix": affix, "capture_file": capture_file,
                   "query": query},
        "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
        "reference_note": arena_config.WILSON_REFERENCE_NOTE,
        "redlines": list(arena_config.REDLINES),
        "disclaimers": ["模拟参考（Wilson 95% 置信区间 + 相对排序），不承诺真实胜率",
                        arena_config.REDLINE_PROGRESSION],
    }
    emit("cancelled" if cancelled else "done", done, total_jobs,
         "已取消（完成 %d/%d 组）" % (done, total_jobs) if cancelled
         else "扫榜完成（%d 组，%d 套攻阵）" % (total_jobs, len(candidates)))
    return result


def _mp_context():
    """spawn 上下文（Windows 默认就是 spawn；写死保证跨平台一致 + 可测）。"""
    return multiprocessing.get_context("spawn")


# ---------------------------------------------------------------- 终端输出

DIVIDER = "=" * 96


def _pct(value):
    return "%.1f%%" % (100.0 * float(value or 0.0))


def format_report(result, top=None):
    """扫榜结果 → 终端排行榜文本（含 Wilson 区间、覆盖数、最克/最怕与两条红线）。"""
    lines = [DIVIDER, "通用攻阵扫榜（模拟参考：Wilson 95% 区间 + 相对排序）", DIVIDER]
    lines.append("模式：%s  加权：%s  守阵 %d 条（已完成 %d/%d 组）  种子 %d  耗时 %.1f s"
                 % (result.get("mode_label"), result.get("weight_label"),
                    result.get("total_opponents") or 0, result.get("done_jobs") or 0,
                    result.get("total_jobs") or 0, result.get("seeds") or 0,
                    result.get("elapsed_s") or 0.0))
    lines.append("加权口径：%s" % ((result.get("weight_info") or {}).get("formula") or "-"))
    summary = result.get("opponents_summary") or {}
    lines.append("守阵分布：%s；有名次 %d、有战力 %d、有防御之力 %d"
                 % ("、".join("%s %d" % (arena_config.mode_label(key), value)
                              for key, value in sorted((summary.get("by_mode") or {}).items())),
                    summary.get("with_rank") or 0, summary.get("with_power") or 0,
                    summary.get("with_bi") or 0))
    if result.get("cancelled"):
        lines.append("【已取消】只展示已完成部分，未跑的对局按 0 场计。")
    rows = list(result.get("ranking") or ())
    if top is not None:
        rows = rows[:int(top)]
    lines.append("")
    if not rows:
        lines.append("（没有可展示的扫榜结果）")
    else:
        lines.append("%-3s %-52s %8s %-20s %6s %6s %5s %s"
                     % ("#", "来源", "加权通吃", "Wilson 95% 区间", ">=50%", ">=70%", "场次",
                        "阵型代码"))
        for row in rows:
            lines.append("%-3s %-52s %8s %-20s %6d %6d %5s %s"
                         % (row.get("rank"),
                            _clip("%s｜%s" % (row.get("label") or "",
                                              (row.get("lineup") or {}).get("summary") or ""), 52),
                            _pct(row.get("weighted_winrate")),
                            "[%.3f, %.3f]" % (row.get("wilson_low") or 0.0,
                                              row.get("wilson_high") or 0.0),
                            row.get("coverage_50") or 0, row.get("coverage_70") or 0,
                            "%d/%d" % (row.get("wins") or 0, row.get("total") or 0),
                            row.get("formation_code") or ""))
        for row in rows:
            lines.append("")
            lines.append("  #%s %s（加权通吃 %s，非加权 %s，>=50%% 覆盖 %d/%d，>=70%% 覆盖 %d/%d）"
                         % (row.get("rank"), row.get("label"),
                            _pct(row.get("weighted_winrate")), _pct(row.get("unweighted_winrate")),
                            row.get("coverage_50") or 0, row.get("opponents_evaluated") or 0,
                            row.get("coverage_70") or 0, row.get("opponents_evaluated") or 0))
            for title, key in (("最克守阵", "best_matchups"), ("最怕守阵", "worst_matchups")):
                items = row.get(key) or ()
                if not items:
                    continue
                lines.append("    %s：" % title)
                for item in items:
                    lines.append("      %-34s %-6s 胜率 %s  Wilson [%.3f, %.3f]%s"
                                 % (_clip(item.get("name") or item.get("opponent_id"), 34),
                                    item.get("mode") or "-", _pct(item.get("win_rate")),
                                    item.get("wilson_lower") or 0.0,
                                    item.get("wilson_upper") or 0.0,
                                    ("  第%s名" % item.get("rank"))
                                    if item.get("rank") is not None else ""))
    portfolio = result.get("portfolio") or {}
    if portfolio:
        lines.append("")
        lines.append("组合互补覆盖（多套候选里任意一套 >=50%%）：单套最佳 %d/%d（%.1f%%），"
                     "组合 %d/%d（%.1f%%），互补增益 %+.1f 个百分点"
                     % (portfolio.get("best_single_cov50") or 0,
                        portfolio.get("opponents") or 0,
                        100.0 * (portfolio.get("best_single_rate50") or 0.0),
                        portfolio.get("oracle_cov50") or 0,
                        portfolio.get("opponents") or 0,
                        100.0 * (portfolio.get("oracle_rate50") or 0.0),
                        100.0 * (portfolio.get("complementarity_gain") or 0.0)))
        tiers = portfolio.get("opponent_tiers") or {}
        if tiers:
            lines.append("  分档覆盖：%s"
                         % "；".join("%s 名次 %d 条（组合 %.0f%% / 单套最佳 %.0f%%）"
                                    % (tier, value.get("opponents") or 0,
                                       100.0 * (value.get("oracle_rate50") or 0.0),
                                       100.0 * (value.get("best_single_rate50") or 0.0))
                                    for tier, value in sorted(tiers.items())))
    diversity = (result.get("candidate_stats") or {}).get("diversity") or []
    if diversity:
        lines.append("  候选多样性：%s"
                     % "；".join("%s 池 %s 套→选 %s 套（平均结构距离 %.2f）"
                                % (_bucket_label(item.get("main_limit")),
                                   item.get("pool_legal"), item.get("selected"),
                                   item.get("diversity_avg_distance") or 0.0)
                                for item in diversity))
    invalid = result.get("invalid_candidates") or ()
    if invalid:
        lines.append("")
        lines.append("被拒绝的自定义阵型代码：")
        for item in invalid:
            lines.append("  - %s：%s" % (_clip(item.get("code"), 34), item.get("error")))
    lines.append("")
    for warning in result.get("warnings") or ():
        lines.append("提示：" + str(warning))
    if result.get("warnings"):
        lines.append("")
    lines.append(DIVIDER)
    for text in result.get("redlines") or arena_config.REDLINES:
        lines.append("声明：" + text)
    lines.append("口径：%s（wilson_reference_only=True）" % (result.get("reference_note") or ""))
    lines.append(DIVIDER)
    return "\n".join(lines)


def _clip(text, width):
    text = str(text or "")
    return text if len(text) <= width else text[:width - 1] + "…"


def write_report(result, path):
    """把结构化结果写到 JSON（UTF-8，不写 NaN）。"""
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=1, default=str)
        stream.write("\n")
    return os.path.abspath(path)
