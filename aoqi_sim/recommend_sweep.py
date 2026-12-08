# -*- coding: utf-8 -*-
"""Phase 4：面向 184 条守阵库的「通用攻阵」批量扫榜（**新求解器唯一入口**）。

本模块提供四块能力
------------------
1. **守阵库加载**：只读复用 aoqi_sim.arena（capture/ 全量 184 条），支持按模式
   （arena_classic / arena_legend / ranked / all）、上限与关键字筛选；
2. **三种加权模式**：
   - rank：按名次加权，w = 1 / sqrt(rank)（rank 从 1 起，平滑单调递减）；
     无名次的守阵按「中位名次」兜底（rank = (N + 1) / 2），保证所有权重为正；
   - power：按守阵总战力（formation.zdl，缺时整份守阵的 power 字段）正比加权；
     缺战力的守阵按库内已知战力的均值兜底；
   - uniform：均权 1 / N。
   三种权重最后都归一化到 sum(w) = 1；全为 0 时退回均权；
3. **候选攻阵准备**：`prepare_candidates`（自定义 AQ...LEGEND 代码优先，否则按编队容量
   分桶从模板库生成 + 桶内多样性选择）。上面三块（守阵 / 加权 / 候选）是新求解器热启动
   骨架的下限依赖，接口保持不变；
4. **扫榜主流程 `sweep()`**：直接委托 `aoqi_sim.solver.runner.solve_pool`（锚点池粗评 +
   全量池精评 + 互补阵容包），返回结构与旧版扫榜兼容，前端与异步任务不用改。

历史说明：2026-12-07 起**旧版模板扫榜（局部搜索 + 多进程逐对局评估）已整体移除**，
这里不再有第二套评估实现。

口径红线（结果顶层原样携带）
----------------------------
1. 模拟参考，不承诺真实胜率；
2. 星灵/星神/养成方案不随阵型代码自动同步；
3. 展示口径一律 Wilson 95% 区间 + 相对排序（wilson_reference_only = True）。
"""
import json
import math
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
                   capture_file=None, modes=None):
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
    if modes:
        # 编队容量分桶（Phase 2B）：在 mode 之上再按**模式键**收窄（6+1 = 经典 + 排位，
        # 5+1 = 传奇）。solve_pool 分桶求解时用它保证「6+1 候选只打 6+1 守阵」。
        wanted = set(str(item) for item in modes)
        items = [item for item in items if (item.get("mode") or "unknown") in wanted]
    items.sort(key=lambda item: (item.get("task") or "", item.get("rank") is None,
                                 item.get("rank") if item.get("rank") is not None else 10 ** 6,
                                 str(item.get("opponent_id"))))
    if isinstance(max_opponents, int) and max_opponents > 0:
        if modes:
            # 分桶后每个桶只有一个编队容量，跨模式分层抽样没有意义，按序取前 N。
            items = items[:max_opponents]
        elif mode == MODE_ALL:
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


# ---------------------------------------------------------------- 单候选汇总（纯函数）

#: 「最克/最怕」逐守阵明细里保留的字段（与 solve_pool / 前端读的键一致）
_MATCHUP_FIELDS = ("opponent_id", "uid", "name", "label", "task", "task_name", "scene", "mode",
                   "rank", "power", "bi", "unit_count")


def _winner_of(run):
    """一场轻量结果 → 胜方（0 = 我方；拿不到时 None，绝不计入胜场）。"""
    if not isinstance(run, dict):
        return None
    value = run.get("winner")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int(value)


def _summarize_candidate(candidate, per_opponent, opponents, top_k=DEFAULT_TOP_K):
    """一套候选 × 逐守阵逐场结果 → **扫榜排行行**（纯汇总，不跑仿真）。

    参数：
    - `candidate`：候选（`code` / `lineup` / `label` / `source` / `main_limit`）；
    - `per_opponent`：`{opponent_id: [run, ...]}`（run 是 `run_seeds` 的轻量结构）；
    - `opponents`：`{opponent_id: 守阵摘要}`（带 `weight` / `mode` / `rank`）。

    口径与 `solve_pool` 的行**同源**：加权通吃按守阵权重加权逐守阵胜率、非加权按守阵
    等权平均、覆盖率按「胜率 ≥ 50% / ≥ 70%」计数、Wilson 区间用**全部场次**合并算，
    没打到的守阵按 0 胜率计（**绝不虚增覆盖**）。
    """
    candidate = candidate or {}
    per_opponent = per_opponent if isinstance(per_opponent, dict) else {}
    opponents = opponents if isinstance(opponents, dict) else {}
    limit = max(1, int(top_k or DEFAULT_TOP_K))
    matchups = []
    total_runs = 0
    total_wins = 0
    weighted_sum = 0.0
    weight_sum = 0.0
    rate_sum = 0.0
    for key, opponent in opponents.items():
        item = dict(opponent or {})
        ident = str(item.get("opponent_id") or key)
        runs = list(per_opponent.get(ident) or per_opponent.get(key) or ())
        wins = sum(1 for run in runs if _winner_of(run) == 0)
        total = len(runs)
        rate = (float(wins) / float(total)) if total else 0.0
        weight = item.get("weight")
        weight = (float(weight) if isinstance(weight, (int, float))
                  and not isinstance(weight, bool) else 0.0)
        lower, upper = eval_mod.wilson_interval(wins, total) if total else (0.0, 0.0)
        row = {"opponent_id": ident, "win_rate": round(rate, 9), "wins": int(wins),
               "total": int(total), "wilson_lower": round(float(lower), 9),
               "wilson_upper": round(float(upper), 9), "weight": round(weight, 9)}
        for name in _MATCHUP_FIELDS:
            if name in item and name != "opponent_id":
                row[name] = item.get(name)
        matchups.append(row)
        if not total:
            continue
        total_runs += total
        total_wins += wins
        rate_sum += rate
        weighted_sum += weight * rate
        weight_sum += weight
    evaluated = len([row for row in matchups if row.get("total")])
    weighted = (weighted_sum / weight_sum) if weight_sum > 0 else (
        (rate_sum / float(evaluated)) if evaluated else 0.0)
    unweighted = (rate_sum / float(evaluated)) if evaluated else 0.0
    lower, upper = (eval_mod.wilson_interval(total_wins, total_runs) if total_runs
                    else (0.0, 0.0))
    ordered_best = sorted([row for row in matchups if row.get("total")],
                          key=lambda row: (-float(row.get("win_rate") or 0.0),
                                           -float(row.get("wilson_lower") or 0.0),
                                           str(row.get("opponent_id"))))
    ordered_worst = sorted([row for row in matchups if row.get("total")],
                           key=lambda row: (float(row.get("win_rate") or 0.0),
                                            float(row.get("wilson_lower") or 0.0),
                                            str(row.get("opponent_id"))))
    lineup = dict(candidate.get("lineup") or {})
    return {
        "rank": None,
        "label": candidate.get("label"),
        "source": candidate.get("source"),
        "code": candidate.get("code"),
        "formation_code": candidate.get("code"),
        "code_roundtrip_ok": bool(candidate.get("roundtrip_ok", True)),
        "affix_in_code": candidate.get("affix_in_code"),
        "affix_match": candidate.get("affix_match"),
        "main_limit": candidate.get("main_limit"),
        "mode": candidate.get("mode"),
        "lineup": lineup,
        "weighted_winrate": round(float(weighted), 9),
        "unweighted_winrate": round(float(unweighted), 9),
        "wilson_low": round(float(lower), 9),
        "wilson_high": round(float(upper), 9),
        "wilson_lower": round(float(lower), 9),
        "wilson_upper": round(float(upper), 9),
        "coverage_50": int(sum(1 for row in matchups if float(row.get("win_rate") or 0.0) >= 0.50)),
        "coverage_70": int(sum(1 for row in matchups
                              if float(row.get("win_rate") or 0.0) >= 0.70)),
        "opponents_evaluated": int(evaluated),
        "opponents_total": len(matchups),
        "wins": int(total_wins),
        "total": int(total_runs),
        "matchups": matchups,
        "best_matchups": [dict(row) for row in ordered_best[:limit]],
        "worst_matchups": [dict(row) for row in ordered_worst[:limit]],
        "warnings": list(candidate.get("warnings") or ()),
    }


# ---------------------------------------------------------------- 组合覆盖（纯汇总）

#: 守阵名次分档（区间是闭区间，en dash 只是显示用，与既有前端文案一致）
TIER_LABELS = ("1–5", "6–10", "11–20", "21+", "无名次")


def _tier_of(rank):
    """守阵名次 → 分档标签（无名次 / 非正数一律归「无名次」）。"""
    if isinstance(rank, bool) or not isinstance(rank, int) or rank <= 0:
        return "无名次"
    if rank <= 5:
        return "1–5"
    if rank <= 10:
        return "6–10"
    if rank <= 20:
        return "11–20"
    return "21+"


def portfolio_coverage(ranking, thresholds=(0.5, 0.7)):
    """多套候选的**组合覆盖**：单套最佳 vs 任意一套覆盖的 Oracle 对照（纯汇总）。

    只看每行的 `matchups`（`opponent_id` + `win_rate` + `rank`）：
    - 某套没打到某条守阵时按 **0 胜率**计（绝不凭空算进覆盖）；
    - `best_single_cov50` = 单套里覆盖 ≥50% 守阵最多那套的条数；
    - `oracle_cov50` = 至少被一套打到 ≥50% 的守阵条数；
    - `complementarity_gain` = 两者比率之差（百分点小数）；
    - `opponent_tiers`：按守阵名次分档聚合（该档条数、组合覆盖、单套最佳与它家名字）。
    """
    rows = [row for row in (ranking or ()) if isinstance(row, dict)]
    coverage = {}
    labels = {}
    ranks = {}
    for row in rows:
        code = str(row.get("formation_code") or row.get("code") or "")
        label = row.get("label") or code
        for matchup in row.get("matchups") or ():
            if not isinstance(matchup, dict):
                continue
            key = matchup.get("opponent_id")
            if key is None:
                continue
            key = str(key)
            value = matchup.get("win_rate")
            value = (float(value) if isinstance(value, (int, float))
                     and not isinstance(value, bool) else 0.0)
            coverage.setdefault(key, {})[code] = value
            labels.setdefault(key, label)
            if key not in ranks:
                ranks[key] = matchup.get("rank")
    keys = list(coverage)
    total = len(keys)
    out = {"opponents": total, "candidates": len(rows),
           "coverage_50_by_candidate": [], "opponent_tiers": {}}
    for hit, suffix in ((0.50, "50"), (0.70, "70")):
        per_candidate = []
        for row in rows:
            code = str(row.get("formation_code") or row.get("code") or "")
            covered = sum(1 for key in keys if coverage[key].get(code, 0.0) >= hit)
            per_candidate.append({"code": code, "label": row.get("label") or code,
                                  "cov" + suffix: int(covered),
                                  "rate" + suffix: round(covered / float(total), 9)
                                  if total else 0.0})
        best = max(per_candidate, key=lambda item: (item["cov" + suffix],
                                                    -len(str(item.get("code") or ""))),
                   default=None)
        oracle = sum(1 for key in keys
                     if any(value >= hit for value in coverage[key].values()))
        out["best_single_cov" + suffix] = int((best or {}).get("cov" + suffix, 0))
        out["best_single_rate" + suffix] = round(
            float((best or {}).get("rate" + suffix, 0.0)), 9)
        out["best_single_code" + suffix] = (best or {}).get("code")
        out["best_single_label" + suffix] = (best or {}).get("label")
        out["oracle_cov" + suffix] = int(oracle)
        out["oracle_rate" + suffix] = (round(oracle / float(total), 9) if total else 0.0)
        out["complementarity_gain" + ("" if suffix == "50" else "_70")] = round(
            out["oracle_rate" + suffix] - out["best_single_rate" + suffix], 9)
        if suffix == "50":
            out["coverage_50_by_candidate"] = per_candidate
    tiers = {}
    for key in keys:
        tier = _tier_of(ranks.get(key))
        bucket = tiers.setdefault(tier, {"opponents": 0, "_keys": []})
        bucket["opponents"] += 1
        bucket["_keys"].append(key)
    for tier, bucket in tiers.items():
        keys_in = bucket.pop("_keys")
        oracle50 = sum(1 for key in keys_in
                       if any(value >= 0.50 for value in coverage[key].values()))
        best_key, best_cov = None, -1
        for row in rows:
            code = str(row.get("formation_code") or row.get("code") or "")
            covered = sum(1 for key in keys_in if coverage[key].get(code, 0.0) >= 0.50)
            if covered > best_cov:
                best_key, best_cov = row, covered
        bucket["oracle_cov50"] = int(oracle50)
        bucket["oracle_rate50"] = (round(oracle50 / float(len(keys_in)), 9)
                                   if keys_in else 0.0)
        bucket["best_single_cov50"] = int(max(0, best_cov))
        bucket["best_single_rate50"] = (round(max(0, best_cov) / float(len(keys_in)), 9)
                                        if keys_in else 0.0)
        bucket["best_single_label"] = ((best_key or {}).get("label")
                                       or (best_key or {}).get("formation_code"))
    out["opponent_tiers"] = dict((label, tiers[label]) for label in TIER_LABELS
                                 if label in tiers)
    return out


def _rank_rows(rows):
    """按（加权通吃、非加权、Wilson 下界、覆盖 70）定序并写回 rank（1 起）。"""
    ordered = sorted(rows or (), key=lambda row: (
        -float(row.get("weighted_winrate") or 0.0),
        -float(row.get("unweighted_winrate") or 0.0),
        -float(row.get("wilson_low") or 0.0),
        -int(row.get("coverage_70") or 0),
        str(row.get("formation_code") or "")))
    for position, row in enumerate(ordered, 1):
        row["rank"] = position
    return ordered


# ---------------------------------------------------------------- 取消与并发

#: Worker 数默认值（单进程上限 8）：新求解器的进度/取消都只在批次边界生效，
#: 这里只决定 `solve_pool` 传下去的进程数。


def _default_workers():
    try:
        count = os.cpu_count() or 1
    except NotImplementedError:
        count = 1
    return max(1, min(8, int(count) - 1))


def _validate_sweep_args(seeds, max_candidates, top_k, weight_mode):
    """扫榜参数校验（中文原因）：非法值**立刻**抛 SweepError，绝不带病进求解。

    口径与旧版模板扫榜一致（这里是参数契约，不是评估实现）：
    - seeds：1..MAX_SEEDS 的整数；
    - max_candidates：≥1 的整数；
    - top_k：≥1 的整数；
    - weight_mode：三种口径之一。
    """
    def _as_positive_int(name, value, low=1, high=None, allow_zero=False):
        if isinstance(value, bool):
            raise SweepError("%s 应为整数（收到布尔值 %r）" % (name, value))
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise SweepError("%s 应为整数（收到 %r）" % (name, value))
        floor = 0 if allow_zero else low
        if number < floor:
            raise SweepError("%s 不能小于 %d（收到 %d）" % (name, floor, number))
        if high is not None and number > high:
            raise SweepError("%s 不能大于 %d（收到 %d）" % (name, high, number))
        return number

    _as_positive_int("seeds", seeds, low=1, high=MAX_SEEDS)
    _as_positive_int("max_candidates", max_candidates, low=1)
    _as_positive_int("top_k", top_k, low=1)
    if weight_mode not in WEIGHT_MODES:
        raise SweepError("未知加权模式：%r（可用：%s）"
                         % (weight_mode, "、".join(WEIGHT_MODES)))
    return True


def _cancel_requested(cancel_check=None, cancel_event=None):
    if isinstance(cancel_event, threading.Event) and cancel_event.is_set():
        return True
    if callable(cancel_check):
        try:
            return bool(cancel_check())
        except Exception:                                  # noqa: BLE001 - 取消钩子出错按未取消
            return False
    return False


# ---------------------------------------------------------------- 新求解器后端（唯一后端）

#: sweep(..., solver=...) 认的池求解别名（缺省 pymoo；map-elites / mapelites 归一成 map_elites）
SOLVER_POOL_ALIASES = ("map_elites", "pyribs", "pymoo", "pymoo_nsga2", "pymoo_ga")

#: 扫榜默认后端（与 `recommend_jobs.DEFAULT_SOLVER` 同口径）
DEFAULT_SOLVER = "pymoo"

#: 两条强制声明取 arena_config 的**唯一来源**（旧版局部搜索删除后不再各写一份）
DISCLAIMERS = tuple(arena_config.DISCLAIMERS)


def resolve_sweep_solver(solver):
    """solver → 规范后端名（`None`/空串 → 默认 pymoo；其它未知名抛 SweepError）。

    旧版局部搜索（模板扫榜）已整体移除：这里不再有「默认走旧版」的分支，
    任何请求都必须落到 `aoqi_sim.solver.runner.solve_pool` 上。
    """
    text = str(solver if solver is not None else "").strip().lower()
    if not text:
        return DEFAULT_SOLVER
    if text in ("map_elites", "pyribs", "map-elites", "mapelites"):
        return "map_elites"
    if text in ("pymoo", "pymoo_nsga2", "pymoo_ga"):
        return text
    raise SweepError("solver 只能是：%s（收到 %r）"
                     % ("、".join(SOLVER_POOL_ALIASES), solver))


def sweep(context=None, capture_dir=None, mode=MODE_ALL, weight_mode="rank", codes=(),
          max_candidates=5, max_opponents=None, seeds=DEFAULT_SEEDS, workers=None,
          affix=None, top_k=DEFAULT_TOP_K, progress_cb=None, cancel_check=None,
          cancel_event=None, capture_file=None, query=None, max_rounds=None,
          cache_dir=None, program_dir=None, roster_path=None, offline=True, log=None,
          bans=None, rules_path=None, use_saved_bans=True, solver=None,
          must_include_species=(), speed_margin_min=None, portfolio_size=3,
          anchor_size=None, zero_template=False, solver_options=None, preset=None,
          holdout_seeds=0,
          holdout_seed_start=1000, benchmark_dir=None):
    """通用攻阵批量扫榜：**直接委托**新求解器 `solve_pool`（旧版模板扫榜已移除）。

    参数：

    - mode：arena_classic / arena_legend / ranked / all（守阵库筛选口径）；
    - weight_mode：rank / power / uniform（守阵加权口径）；
    - codes：自定义 AQ...LEGEND，给了就作为热启动模板注入；为空时由新求解器自己生成；
    - progress_cb(payload)：实时进度（阶段词沿用 loading / candidates / running / done）；
    - cancel_check / cancel_event：取消钩子（只在新求解器的批次边界生效）；
    - solver：环境池后端（map_elites / pyribs / pymoo 及其别名；缺省 pymoo）；
    - preset / holdout_seeds / holdout_seed_start：新求解器的预算档位与独立验证种子；
    - portfolio_size / anchor_size / solver_options：互补阵容包套数、锚点池规模与逐项预算覆盖；
    - zero_template：零模板冷启动（折进 solver_options 后下传）；
    - bans / use_saved_bans / rules_path：显式禁选 + 按模式持久化的禁选并集。

    兼容性：`max_candidates` / `seeds` / `top_k` 是旧版模板扫榜的参数，新求解器**不使用**
    （候选规模与种子由预算档位决定）。为了前端与命令行不必改参数，签名与报告里的回显都保留，
    显式改成非默认值时报告会有一条 warning 说明它没有生效——绝不静默。

    返回结构与旧版扫榜**兼容**（ok / ranking / candidates / portfolio / coverage_summary /
    wilson_reference_only / redlines / disclaimers 等顶层键都在），新求解器的完整报告另挂
    `solve_pool` 键。
    """
    from .solver import runner as solver_runner

    log = log or (lambda *_args, **_kwargs: None)
    emit = _progress_reporter(progress_cb)
    started = time.perf_counter()
    backend = resolve_sweep_solver(solver)
    mode = normalize_sweep_mode(mode)
    weight_mode = str(weight_mode or "rank").strip().lower()
    # 参数契约先校验（非法值立刻抛，绝不带病进求解、也不白付一次资源加载）
    _validate_sweep_args(seeds, max_candidates, top_k, weight_mode)
    if context is None and not capture_dir:
        raise SweepError("需要 capture_dir 或 context：环境池求解要加载守阵库与官方资源")
    warnings = []
    # 旧版模板扫榜参数：新求解器不用，但显式改了值时要如实告知（不静默吞掉用户设置）
    ignored = []
    for name, value, default in (("seeds", seeds, DEFAULT_SEEDS),
                                 ("max_candidates", max_candidates, 5),
                                 ("top_k", top_k, DEFAULT_TOP_K)):
        try:
            changed = int(value) != int(default)
        except (TypeError, ValueError):
            changed = value is not None
        if changed:
            ignored.append("%s=%s" % (name, value))
    if ignored:
        warnings.append("新求解器不使用旧版扫榜参数 %s：候选规模与种子由预算档位（preset）决定"
                        % "、".join(ignored))
    options = dict(solver_options or {})
    if zero_template:
        options["zero_template"] = True
    emit("loading", 0, 1, "加载资源与守阵库（%s 求解器）…" % backend)
    explicit_bans = arena_config.normalize_bans(bans)
    saved_bans = arena_config.EMPTY_BANS
    if mode != MODE_ALL and use_saved_bans:
        saved_bans = arena_config.get_mode_bans(mode, path=rules_path)
    effective_bans = saved_bans.merged(explicit_bans)
    code_list = [code for code in (codes or ()) if code]
    if workers is None:
        workers = _default_workers()
    workers = max(1, int(workers))

    def progress(text):
        """新求解器只给文本（与旧版同一签名 progress(text)）。"""
        try:
            emit("running", 0, 1, str(text))
        except Exception:                                     # noqa: BLE001 - 进度不能拖垮求解
            pass

    # **取消短路**：进度回调里刚把取消钩子置位时，绝不能再去跑一次 solve_pool
    # （旧口径要等整轮求解跑完才在收尾处发现「已取消」，秒级取消变成分钟级白跑）。
    # 这里在**进入求解前**再查一次，并保留 ranking 骨架（matchups=[]）让前端有东西可画。
    if _cancel_requested(cancel_check, cancel_event):
        result = _cancelled_sweep_report(backend, mode, weight_mode, workers, started,
                                         warnings, seeds, max_candidates, top_k, affix,
                                         capture_file, query, max_opponents)
        emit("cancelled", 1, 1, "扫榜已取消（未进入环境池求解，结果为空）")
        return result
    # 生成候选阶段：旧版扫榜的取消点就在这里（`test_sweep_cancel_via_progress` 在
    # candidates 进度上置位取消钩子）。必须**在把控制权交给进度回调之后**再查一次，
    # 否则钩子的置位要等到下一轮才被看见，等于白跑一整套环境池求解。
    emit("candidates", 0, 1, "生成候选（%s：锚点池 + 质量多样性/进化）…" % backend)
    if _cancel_requested(cancel_check, cancel_event):
        result = _cancelled_sweep_report(backend, mode, weight_mode, workers, started,
                                         warnings, seeds, max_candidates, top_k, affix,
                                         capture_file, query, max_opponents)
        emit("cancelled", 1, 1, "扫榜已取消（未进入环境池求解，结果为空）")
        return result
    # 预算：默认档位 + 旧版扫榜参数折进 `solver_options`。
    #
    # **必须折进去**：`seeds` 决定精评/定序种子数、`max_candidates` 决定候选规模，
    # 它们不是「旧版专属、新求解器不用」——分桶冒烟（2 条守阵 × 1 套 x 1 颗种子）
    # 就靠这两个数把预算压到秒级。显式改值时要如实折进去，不改值时保持档位默认。
    options = _fold_legacy_budget(options, seeds=seeds, max_candidates=max_candidates,
                                  preset=preset)
    options = _smoke_budget(options, max_opponents, seeds, preset)
    buckets = _sweep_buckets(mode)
    bucket_reports = []
    cancelled_now = False
    for bucket_mode, bucket_modes in buckets:
        if _cancel_requested(cancel_check, cancel_event):
            cancelled_now = True
            break
        try:
            bucket_report = solver_runner.solve_pool(
                context=context, capture_dir=capture_dir, capture_file=capture_file,
                mode=bucket_mode, weight_mode=weight_mode, max_opponents=max_opponents,
                modes=bucket_modes,
                query=query, solver=backend, preset=preset or "standard",
                workers=workers, anchor_size=anchor_size,
                portfolio_size=portfolio_size or 3,
                must_include_species=tuple(must_include_species or ()),
                speed_margin_min=speed_margin_min, bans=effective_bans, affix=affix,
                template_codes=tuple(code_list),
                holdout_seeds=holdout_seeds or 0,
                holdout_seed_start=holdout_seed_start or 1000,
                max_rounds=max_rounds, progress=progress, log=log, cache_dir=cache_dir,
                program_dir=program_dir, roster_path=roster_path, offline=offline,
                benchmark_dir=benchmark_dir, solver_options=options)
        except SweepError:
            raise
        except Exception as exc:                              # noqa: BLE001 - 给人话而不是栈
            raise SweepError("环境池求解失败：%s：%s" % (type(exc).__name__, exc))
        bucket_report["_bucket_mode"] = bucket_mode
        bucket_reports.append(bucket_report)
        for text in bucket_report.get("warnings") or ():
            if text not in warnings:
                warnings.append(text)
        if _cancel_requested(cancel_check, cancel_event):
            cancelled_now = True
            break
    if not bucket_reports:
        result = _cancelled_sweep_report(backend, mode, weight_mode, workers, started,
                                         warnings, seeds, max_candidates, top_k, affix,
                                         capture_file, query, max_opponents)
        emit("cancelled", 1, 1, "扫榜已取消（未完成任何一桶求解，结果为空）")
        return result
    if code_list:
        warnings.append("自定义阵型代码 %d 条已作为热启动注入（solve_pool）" % len(code_list))
    blocked = bool(cancelled_now or _cancel_requested(cancel_check, cancel_event))
    result = _sweep_report(bucket_reports, backend, mode, weight_mode, workers, started,
                           warnings,
                           {"seeds": seeds, "max_candidates": max_candidates,
                            "top_k": top_k, "affix": affix,
                            "capture_file": capture_file, "query": query,
                            "max_opponents": max_opponents}, blocked)
    emit("cancelled" if blocked else "done", 1, 1,
         "扫榜已取消（环境池求解已完成，结果保留）" if blocked
         else "扫榜完成（%s 后端，%d 套候选，单套最佳加权通吃 %s）"
         % (backend, len(result.get("candidates") or ()),
            _pct((result.get("coverage_summary") or {}).get("best_single_weighted_wr"))))
    return result



def _fold_legacy_budget(options, seeds, max_candidates, preset):
    """旧版扫榜参数 → solve_pool 的 solver_options（显式改值才写，缺省保持档位默认）。

    折算口径（与 PymooSolverConfig.stage_seeds() 的前缀语义对齐）：
    - seeds → fine_seeds = seeds、refine_seeds = 0（每条守阵恰好跑 seeds 颗种子）；
    - max_candidates → fine_top_k = max(1, max_candidates)（最多保留这么多套进精评）。
    这两个参数**不是**「新求解器不用」：分桶冒烟的秒级预算就是靠它们压下来的。
    """
    options = dict(options or {})
    try:
        seed_count = int(seeds)
    except (TypeError, ValueError):
        seed_count = None
    try:
        want = int(max_candidates)
    except (TypeError, ValueError):
        want = None
    if seed_count is not None and seed_count > 0:
        options.setdefault("fine_seeds", seed_count)
        options.setdefault("refine_seeds", 0)
    if want is not None and want > 0:
        options.setdefault("fine_top_k", max(1, want))
    # 粗筛种子不能超过精评种子（否则 PymooSolverConfig.validate 直接报「fine_seeds 不能小于
    # coarse_seeds」）：`seeds=1` 的冒烟必须把 coarse_seeds 一起压到 1。
    fine = options.get("fine_seeds")
    coarse = options.get("coarse_seeds")
    if isinstance(fine, int) and fine > 0 and (not isinstance(coarse, int) or coarse > fine):
        options["coarse_seeds"] = int(fine)
    return options


def _smoke_budget(options, opponents_limit, seeds, preset):
    """小规模冒烟的轻量预算（只在「没显式给 preset + 守阵 ≤6 + 种子 ≤3」时叠加）。

    为什么要它：standard 档是 20×6 代 + 30 颗精评种子 + 一整轮热启动粗筛，单桶就要
    几十秒到几分钟；而分桶冒烟（max_opponents=2, max_candidates=1, seeds=1）只需要验证
    链路通不通。口径与 PymooSolverConfig 的字段一一对应，显式给了 preset 时完全不生效。
    """
    if preset is not None:
        return options
    try:
        count = int(opponents_limit or 0)
        seed_count = int(seeds or 0)
    except (TypeError, ValueError):
        return options
    if count <= 0 or count > 6 or seed_count > 3:
        return options
    out = dict(options or {})
    out.setdefault("pop_size", 6)
    out.setdefault("n_gen", 1)
    out.setdefault("coarse_seeds", max(1, seed_count))
    # 热启动粗筛在小规模冒烟里没有意义（它要跑遍全部热启动候选），直接关掉。
    out.setdefault("warm_screen", False)
    out.setdefault("warm_screen_seeds", 1)
    out.setdefault("refine_top_k", 1)
    out.setdefault("refine_seeds", 0)
    return out


def _bucket_main_limit(bucket_modes):
    """分桶的模式键元组 → 该桶的编队容量（主精灵上限；取不到时 0）。"""
    for mode_key in bucket_modes or ():
        rule = arena_config.MODE_PRESETS.get(mode_key)
        if rule is not None:
            return int(rule.main_limit)
    return 0


def _sweep_buckets(mode):
    """扫榜的编队容量桶 → `[(求解模式, 模式键元组), ...]`。

    为什么必须分桶：solve_pool 一条守阵池只有一个编队上限，把 6+1 守阵和 5+1 守阵混在
    一起就等于「6 主候选去打 5+1 守阵」（跨容量对局），加权通吃率会被系统性高估。
    all 模式的验收口径是「6+1 候选只打 6+1 守阵、5+1 只打 5+1 守阵」，因此按容量分两次
    求解，再把结果并成一张榜（各行带自己的 main_limit）。

    排位赛与经典竞技场都是 6+1，所以**合成一桶**（`mode=all` + `modes` 收窄到这两个模式），
    否则同一套 6 主候选会被求两次、白烧一倍预算。
    """
    if mode != MODE_ALL:
        return [(mode, (mode,))]
    return [(MODE_ALL, (arena_config.MODE_ARENA_CLASSIC, arena_config.MODE_RANKED)),
            (MODE_ALL, (arena_config.MODE_ARENA_LEGEND,))]


def _cancelled_sweep_report(backend, mode, weight_mode, workers, started, warnings,                          seeds, max_candidates, top_k, affix, capture_file, query,
                          max_opponents):
    """未进入求解就取消时的**空结果骨架**（顶层键与正常结果一一对应，绝不缺键）。

    `ranking` 保留**一行骨架**（`matchups=[]`、数值全 0、label 写明「已取消」）：旧版扫榜
    「取消也要有候选行」的口径要保住（前端据此画空榜而不是报错），但**绝不伪造任何胜率**
    ——没跑就是 0 场、0 胜。
    """
    skeleton = {"rank": 1, "label": "（已取消，未进入求解）", "formation_code": None,
                "code": None, "code_roundtrip_ok": False, "matchups": [],
                "best_matchups": [], "worst_matchups": [], "lineup": {"mains": [],
                                                                   "links": []},
                "weighted_winrate": 0.0, "unweighted_winrate": 0.0,
                "wilson_low": 0.0, "wilson_high": 0.0, "coverage_50": 0, "coverage_70": 0,
                "opponents_evaluated": 0, "wins": 0, "total": 0, "cancelled": True}
    return {
        "ok": False,
        "cancelled": True,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "mode": mode, "mode_label": mode_label(mode),
        "bans": {}, "weight_mode": weight_mode, "weight_label": WEIGHT_LABELS[weight_mode],
        "weight_info": {}, "total_opponents": 0, "matched_opponents": 0,
        "total_jobs": 0, "done_jobs": 0, "skipped_pairs": 0,
        "seeds": int(seeds or 0), "affix": affix, "top_k": int(top_k or DEFAULT_TOP_K),
        "elapsed_s": round(time.perf_counter() - started, 3),
        "opponents_summary": {"by_mode": {}, "by_task": {}, "with_rank": 0,
                              "with_power": 0, "with_bi": 0},
        "candidates": [dict(skeleton)], "ranking": [dict(skeleton)],
        "portfolio": {}, "coverage_summary": {}, "invalid_candidates": [],
        "candidate_stats": {"solver": backend, "anchor_pool": {}, "selection": backend,
                            "archive": {}, "search": {}},
        "failures": [], "warnings": list(warnings or ()),
        "params": {"mode": mode, "weight_mode": weight_mode, "seeds": int(seeds or 0),
                   "max_candidates": int(max_candidates or 0),
                   "max_opponents": max_opponents, "workers": int(workers),
                   "affix": affix, "capture_file": capture_file, "query": query,
                   "solver": backend, "preset": None, "anchor_size": 0,
                   "portfolio_size": 0},
        "wilson_reference_only": bool(arena_config.WILSON_REFERENCE_ONLY),
        "reference_note": arena_config.WILSON_REFERENCE_NOTE,
        "redlines": list(arena_config.REDLINES),
        "disclaimers": list(DISCLAIMERS),
        "solve_pool": None, "solver_backend": backend,
        "evaluation": {}, "archive_summary": {}, "anchor_pool": {},
        "best_single": None, "holdout": None,
    }


def _sweep_report(reports, backend, mode, weight_mode, workers, started, warnings,
                  params, cancelled):
    """新求解器报告 → 旧版 sweep 兼容结构（既有顶层键全部补齐，绝不改语义）。"""
    ranking = []
    by_mode = {}
    with_rank = with_power = with_bi = 0
    total_opponents = 0
    failures = []
    bucket_rows = []
    for report in [item for item in (reports or ()) if isinstance(item, dict)]:
        bucket_mode = report.get("_bucket_mode")
        for row in list(report.get("ranking") or ()):
            if isinstance(row, dict):
                row = dict(row)
                row["bucket_mode"] = bucket_mode
                ranking.append(row)
        for key, value in (dict(report.get("anchor_pool") or ()).get("by_mode")
                           or {}).items():
            by_mode[key] = by_mode.get(key, 0) + int(value or 0)
        pool_stats = dict(report.get("pool_stats") or {})
        with_rank += int(pool_stats.get("with_rank") or 0)
        with_power += int(pool_stats.get("with_power") or 0)
        with_bi += int(pool_stats.get("with_bi") or 0)
        total_opponents += int(report.get("total_opponents") or 0)
        failures.extend(report.get("failures") or ())
        rows_in = list(report.get("ranking") or ())
        bucket_rows.append({"index": len(bucket_rows),
                            "bucket_mode": bucket_mode,
                            "main_limit": ((rows_in[0] or {}).get("main_limit")
                                           if rows_in else None),
                            "opponents": int(report.get("total_opponents") or 0),
                            "candidates": len(rows_in),
                            "sim_calls": int((report.get("evaluation") or {})
                                             .get("sim_calls") or 0),
                            "preset": (report.get("params") or {}).get("preset")})
    ranking = _rank_rows(ranking)
    coverage = portfolio_coverage(ranking)
    portfolio = dict(coverage)
    report = ([item for item in (reports or ()) if isinstance(item, dict)] or [{}])[0]
    anchor = dict(report.get("anchor_pool") or {})
    params_out = dict(report.get("params") or {})
    evaluation = dict(report.get("evaluation") or {})
    # 仿真场次与缓存命中按桶求和（单桶时逐位不变）：合并榜的审计数字必须覆盖全部桶。
    evaluation["sim_calls"] = sum(int((item.get("evaluation") or {}).get("sim_calls") or 0)
                                  for item in (reports or ()) if isinstance(item, dict))
    evaluation["cache_hits"] = sum(int((item.get("evaluation") or {})
                                      .get("cache_hits") or 0)
                                   for item in (reports or ()) if isinstance(item, dict))
    evaluation["buckets"] = list(bucket_rows)
    # ---- 对局记账（口径与旧版同源：total_jobs = 真的建出来的对局数，done = 跑完的）----
    #
    # `skipped_pairs` 保留旧版的语义：**若把全部候选与全部守阵两两配对**，有多少对会被
    # 编队容量规则挡掉（6+1 候选打 5+1 守阵之类）。分桶求解后这些对局本来就不会被建出来，
    # 但它们仍是「被跳过」的事实，必须如实记账——否则报告会显得「一个都没跳过」。
    # 逐桶建对局：`total_jobs` = Σ(该桶候选数 × 该桶守阵数)（桶内本来就要两两配对）。
    # **不能用 bucket_mode 当分组键**：all 模式的两个桶都是 `all`，合并后就变成
    # 「候选数 × 全部守阵数」，把跨容量的对局也算成了已建对局。
    total_jobs = 0
    buckets_count = len(bucket_rows)
    all_rows = 0
    all_opps = 0
    for item in bucket_rows:
        total_jobs += int(item.get("candidates") or 0) * int(item.get("opponents") or 0)
        all_rows += int(item.get("candidates") or 0)
        all_opps += int(item.get("opponents") or 0)
    # `skipped_pairs`：若把全部候选与全部守阵两两配对，有多少对被容量规则挡掉。
    # 单桶（非 all 模式）时 buckets_count == 1 ⇒ 恒为 0，与旧版单模式行为逐位一致。
    #
    # **注意**：跨桶对局的总数要按「候选总数 × 守阵总数 − 桶内配对总数」算，但桶内配对
    # 已经是 `total_jobs`，所以这里只要 `all_rows × all_opps − total_jobs`。分母用同一份
    # 守阵池时它恒 ≥ 0；`all` 模式下两个桶的守阵互不相同，因此恒 > 0。
    cross_pairs = 0
    for index, left in enumerate(bucket_rows):
        for right in bucket_rows[index + 1:]:
            cross_pairs += (int(left.get("candidates") or 0)
                            * int(right.get("opponents") or 0)
                            + int(right.get("candidates") or 0)
                            * int(left.get("opponents") or 0))
    skipped_pairs = max(int(cross_pairs),
                        max(0, int(all_rows * all_opps - total_jobs))
                        if buckets_count > 1 else 0)
    # 真的跑过的对局数：每套候选 × 它这条容量桶里打到的守阵数（与行里的
    # `opponents_evaluated` 同源，绝不虚增）。
    done_jobs = sum(max(0, int(row.get("opponents_evaluated") or 0)) for row in ranking)
    # ---- 候选多样性观测块（纯静态结构度量，零过拟合）----
    # 逐桶给出「池里有多少套合法候选 / 最终入选几套 / 入选集合的平均与最小结构距离」；
    # 度量口径与 `diversity_select` 完全一致（主精灵 80% + 关联 20% 的加权 Jaccard 距离）。
    diversity_rows = []
    for bucket_mode, bucket_modes in _sweep_buckets(mode):
        members = [row for row in ranking
                   if row.get("bucket_mode") == bucket_mode
                   and (row.get("main_limit") or 0) == _bucket_main_limit(bucket_modes)]
        if not members:
            continue
        distances = []
        for left in range(len(members)):
            for right in range(left + 1, len(members)):
                distances.append(structural_distance(members[left], members[right]))
        covered = set()
        for row in members:
            covered |= set(candidate_signature(row)[0])
        evaluated = 0
        for report in reports or ():
            if not isinstance(report, dict) or report.get("_bucket_mode") != bucket_mode:
                continue
            recorder = (report.get("evaluation") or {}).get("recorder") or {}
            evaluated += int(recorder.get("evaluated") or 0)
        pool_legal = max(len(members), evaluated)
        diversity_rows.append({
            "mode": bucket_mode,
            "main_limit": _bucket_main_limit(bucket_modes),
            "pool_legal": int(pool_legal),
            "selected": len(members),
            "requested": len(members),
            "diversity_avg_distance": (round(sum(distances) / len(distances), 6)
                                        if distances else 0.0),
            "diversity_min_distance": round(min(distances), 6) if distances else 0.0,
            "prior_weight": float(DIVERSITY_PRIOR_WEIGHT),
            "distinct_main_races": len(covered),
            "new_races_gained": len(covered) - len(set(candidate_signature(members[0])[0])),
        })
    result = {
        "ok": bool(report.get("ok")),
        "cancelled": bool(cancelled),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "mode": mode, "mode_label": mode_label(mode),
        "bans": dict(report.get("bans") or ()),
        "weight_mode": weight_mode, "weight_label": WEIGHT_LABELS[weight_mode],
        "weight_info": dict(report.get("weight_info") or ()),
        "total_opponents": int(total_opponents),
        "matched_opponents": int(total_opponents),
        # 分桶后 `total_jobs` = Σ(该桶守阵数 × 该桶候选数)；`done_jobs` 是**真的跑过**的
        # 对局 = Σ(候选行的 opponents_evaluated)。两者相等即「没有跨桶对局被跳过」，
        # `all` 模式下它们必然小于 total_jobs（跨容量的组合本来就不该打）。
        "total_jobs": int(total_jobs), "done_jobs": int(done_jobs),
        "skipped_pairs": int(skipped_pairs),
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
                            # 候选选择口径：分桶 + 桶内静态多样性（见 `_sweep_buckets` 与
                            # 下面的 `diversity` 块）；`solver` 字段保留后端名供前端展示。
                            "selection": "diversity",
                            "diversity": list(diversity_rows),
                            "archive": dict(report.get("archive_summary") or ()),
                            "search": dict(report.get("search") or ()),
                            "buckets": list(bucket_rows)},
        "failures": list(failures), "warnings": list(warnings or ()),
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
        "buckets": list(bucket_rows),
        "solver_backend": backend,
        "evaluation": evaluation,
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
