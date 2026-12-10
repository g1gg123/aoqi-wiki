# -*- coding: utf-8 -*-
"""阶段三：Meta League 攻防自博弈（周五深度学习阵容发现 · D4a）。

设计文档：docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md §4 阶段三

要解决的问题
------------
「只盯着一个固定守阵池搜出来的强阵」不等于「环境最强阵」：周五新精灵一旦上场，
别人的守阵也会跟着变。所以这里维护一个**环境联赛池（Meta League）**：

1. 池里既有历史真实主流守阵，也有前几轮**自己发现并验证通过**的新精灵强阵
   （`genome_to_opponent` 把攻阵转成守阵表达，实现攻防互换）；
2. 每轮用 `HybridScorer`（UCB = mu + beta*sigma）对当前联赛池搜「胜率最高的新阵」；
3. 用 `aoqi_sim` 高保真复核该阵对池内每个守阵的胜率矩阵，过门槛才准入；
4. 准入后把新阵**攻守互换**加入守阵池，进入下一轮。

输出
----
* `payoff_matrix`：攻阵 x 联赛守阵的胜率矩阵（含每行的最坏守阵与加权均值）；
* `ranking` / `champions`：按 **Max-Min（最坏情况）+ 联赛加权均值** 排序的
  「攻防双优强势阵容」榜单——它比「打某一个守阵 100%」更接近纳什均衡的实用近似。

三条硬口径
----------
1. **准入靠真跑，不靠代理**：代理只负责「把候选缩小到值得真跑的 Top-K」，
   准入判定一律用 `aoqi_sim` 的 `verify_fn` 结果（`runaway` 一票否决）。
2. **攻防互换必须可复现**：`genome_to_opponent` 产出的守阵表达走的是与抓包守阵
   同一条装配链（`lineup.lineup_from_opponent`），面板取模板 5 / 背包实例，
   因此能被 `DefenderCache` / `MLSurrogateScorer` 直接消费。
3. **不追求「必有一胜」**：全 0 胜的轮次如实记录（`admitted=False`），
   绝不因为「这一轮没找到强阵」就伪造一个更宽松的门槛。

Python 3.8 语法红线：不写运行时 list[int]、不用 match / str.removeprefix。
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..solver.genome import LineupGenome

_LOG = logging.getLogger(__name__)

#: 自博弈默认轮数（设计文档 §4 阶段三：迭代 3~5 轮）
DEFAULT_ROUNDS = 3
#: 每轮最多把几套验证通过的新阵加入联赛（1 套最稳：避免一轮把池子灌满同体系阵）
DEFAULT_ADMIT_PER_ROUND = 1
#: 准入门槛：对「联赛池加权平均胜率」的下限
DEFAULT_MIN_POOL_WIN_RATE = 0.50
#: 准入门槛：对「池内最克的那条守阵」的胜率下限（Max-Min 底线）
DEFAULT_MIN_WORST_WIN_RATE = 0.30
#: 允许的最大 runaway 率（> 它就一票否决：这是「卡模拟器漏洞刷分」的信号）
DEFAULT_MAX_RUNAWAY_RATE = 0.0
#: 每轮联赛池里用作「历史主流守阵」的锚点数量上限（防止池子无限膨胀、每轮真跑爆炸）
DEFAULT_ANCHOR_LIMIT = 12
#: 加权均值里新阵守阵的权重（新阵更代表「下周环境」，但不能压过历史主流）
DEFAULT_NEW_DEFENDER_WEIGHT = 1.5


class SelfPlayError(RuntimeError):
    """自博弈流程中的可读错误（中文原因）。"""


# ---------------------------------------------------------------- 攻防互换

def genome_to_opponent(genome, roster=None, src=None, buff_id=None, name=None,
                       uid=None, scene=None):
    """LineupGenome -> 可直接当守阵用的 {uid, name, cf, records} 表达。

    这是「攻防互换」的唯一实现点：攻阵的站位/契约/神使/英雄技/通灵技/元能技，
    一一映射成守阵消息里的 cf.ps / cf.hs / cf.pcs / cf.tsd 与 records。
    面板口径（与守阵抓包一致）：

    * 背包里**有**该本体 -> 用背包实例的原始养成编码（真实面板，可直接 panel_from_raw）；
    * 背包里**没有**（虚拟满配精灵）-> 按图鉴 + 养成模板 5 生成一份合成记录，
      并在返回值的 virtual_race_ids 里显式标注（报告红线要写出来）。

    返回 dict：{uid, name, cf, records, defense_buff, virtual_race_ids, source_genome}。
    面板拿不到的本体**不伪造**：直接从守阵里剔除并在 warnings 里写明原因。
    """
    genome = genome.canonical() if isinstance(genome, LineupGenome) else genome
    if not isinstance(genome, LineupGenome):
        raise SelfPlayError("genome_to_opponent 需要 LineupGenome，收到 %r"
                            % (type(genome).__name__,))
    warnings: List[str] = []
    records: Dict[str, Any] = {}
    ps: List[Dict[str, Any]] = []
    next_uid = 900000000
    virtual: List[int] = []

    def _record_of(base):
        """本体 -> (实例号, 守阵记录)。背包优先，其次合成模板 5 记录。"""
        nonlocal next_uid
        base = int(base)
        pet = _roster_pet_of(roster, src, base)
        if pet is not None:
            instance = _as_int(pet.get("instance_id"))
            raw = dict(pet.get("raw") or {})
            if instance is not None and raw:
                raw.setdefault("id", int(instance))
                raw.setdefault("r", int(pet.get("race_id") or base))
                return int(instance), raw
        synthetic = _template_record(src, base)
        if synthetic is None:
            return None, None
        instance = next_uid
        next_uid += 1
        synthetic["id"] = instance
        if base not in virtual:
            virtual.append(base)
        return int(instance), synthetic

    placed = []
    for slot in range(9):
        base = genome.slots[slot] if slot < len(genome.slots) else None
        if base is None:
            continue
        instance, record = _record_of(base)
        if record is None:
            warnings.append("%d 号格本体 %s 面板不可用（不在背包且模板 5 缺失），已从守阵剔除"
                            % (slot, base))
            continue
        records[int(instance)] = record
        # **cf.ps 必须写实例号**（与抓包口径一致）：`lineup_from_opponent` 用 ps 里的
        # 编号去 `records` 里取记录，写本体号会「3 只精灵缺少记录，已全部跳过」。
        # 2026-12-09 实测踩过：这里写 base 会让 DefenderCache 直接抛「右阵没有任何有效单位」。
        ps.append({"p": int(slot), "r": int(instance)})
        placed.append((int(slot), int(instance)))
    # 契约 / 召唤 / 神使：按 (主人格, 目标本体) 找格位，与 genome 的 link_slots 对齐
    targets = dict((int(owner), int(slot)) for owner, slot in genome.link_slots)
    owner_instance = dict(placed)  # slot -> 实例号（int）
    for kind, owner, target in genome.links:
        owner = int(owner)
        instance, record = _record_of(target)
        if record is None:
            warnings.append("契约/召唤本体 %s 面板不可用，已从守阵剔除" % (target,))
            continue
        records[int(instance)] = record
        if kind == "契约":
            owner_record = records.get(owner_instance.get(owner, -1))
            if isinstance(owner_record, dict):
                owner_record["sepi"] = int(instance)
            else:
                warnings.append("契约精灵 %s 找不到主人格 %d，已从守阵剔除" % (target, owner))
                continue
        slot = targets.get(owner, owner)
        # 同样写**实例号**（不是本体号）：ps 里的编号是 `records` 的键。
        ps.append({"p": int(slot), "r": int(instance)})
    for slot, base in genome.carried:
        instance, record = _record_of(base)
        if record is None:
            warnings.append("神使本体 %s 面板不可用，已从守阵剔除" % (base,))
            continue
        records[int(instance)] = record
        owner_record = records.get(owner_instance.get(int(slot), -1))
        if not isinstance(owner_record, dict):
            warnings.append("神使 %s 找不到主人格 %d，已从守阵剔除" % (base, slot))
            continue
        owner_record["cepi"] = int(instance)
    # ---- cf.ps 必须 9 项（空位写 0），这是官方格式 ----
    by_slot: Dict[int, List[int]] = {}
    for entry in ps:
        by_slot.setdefault(int(entry["p"]), []).append(int(entry["r"]))
    slot_ids: List[int] = []
    for slot in range(9):
        values = by_slot.get(slot) or []
        slot_ids.append(values[0] if values else 0)
    cf = {"ps": "#".join(str(item) for item in slot_ids)}
    if genome.hero_skill_id is not None:
        cf["hs"] = int(genome.hero_skill_id)
    if genome.psychic_skill_id is not None:
        cf["pcs"] = int(genome.psychic_skill_id)
    if genome.transforms:
        segments = []
        for skill, slot, attr in genome.transforms:
            segments.append("%d&%d:%d" % (int(skill), int(slot), int(attr)))
        cf["tsd"] = "$".join(segments)
    return {"uid": (None if uid is None else int(uid)),
            "name": name or "自博弈·%s" % (genome.signature()[:24],),
            "cf": cf,
            # 键保持**整数实例号**：`lineup.lineup_from_opponent` 用 `records.get(rid)` 取值，
            # rid 来自 `cf.ps` 的整数解析；给字符串键会「精灵记录不在消息里，已全部跳过」。
            "records": dict((int(key), value) for key, value in records.items()
                            if isinstance(value, dict)),
            "defense_buff": (None if buff_id is None else int(buff_id)),
            "scene": scene,
            "virtual_race_ids": sorted(int(item) for item in virtual),
            "source_genome": genome.to_dict(),
            "warnings": warnings}


def _roster_pet_of(roster, src, base):
    """背包里该本体战力最高的实例（按本体归一；没有返回 None）。"""
    base = _as_int(base)
    if base is None:
        return None
    best = None
    best_power = -1.0
    dictionary = (src or {}).get("dictionary") or {}
    for pet in ((roster or {}).get("pets") or ()):
        if not isinstance(pet, dict):
            continue
        race = _as_int(pet.get("race_id"))
        if race is None:
            continue
        if _base_of(dictionary, race) != int(base):
            continue
        power = _float_of(pet.get("power_max")) or _float_of(pet.get("power")) or 0.0
        if power > best_power:
            best = pet
            best_power = power
    return best


def _base_of(dictionary, race):
    """raceId -> 本体（沿 groupRaceId 链；查不到退回自身）。"""
    seen = set()
    current = int(race)
    while current not in seen:
        seen.add(current)
        item = dictionary.get(str(current)) or dictionary.get(current)
        if not isinstance(item, dict):
            break
        group = _as_int(item.get("groupRaceId"))
        if group in (None, 0) or group == current:
            break
        current = int(group)
    return int(current)


def _template_record(src, base):
    """图鉴 + 养成模板 5 -> 守阵侧的合成记录（未拥有精灵的虚拟满配）。"""
    if not src:
        return None
    try:
        from ..sources import template_panel

        info = template_panel(src, int(base), 5, wildcard_converted=False)
    except Exception:                                          # noqa: BLE001 - 模板缺失不阻断
        return None
    if info.get("panel") is None:
        return None
    record = ((src or {}).get("dictionary") or {}).get(str(int(base))) or {}
    return {"id": 0, "r": int(base), "fr": int(base), "lv": 120,
            "sgs": "", "astrolabe": "", "badge": "", "shenjue": "",
            "ip": "0#0#0#0#0",
            "ns": record.get("norSkillNo") or 0, "us": record.get("ultSkillNo") or 0,
            "virtual": True, "virtual_template": 5}


def _as_int(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_of(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


# ---------------------------------------------------------------- 联赛池

@dataclass
class LeagueDefender:
    """联赛里的一条守阵（历史主流守阵 或 自己发现的新阵守阵）。"""

    key: str
    opponent: Dict[str, Any]
    label: str = ""
    weight: float = 1.0
    origin: str = "anchor"          # anchor（历史主流）/ discovered（自博弈发现）
    scene: Optional[str] = None
    round_added: int = 0
    genome: Optional[LineupGenome] = None
    virtual_race_ids: Tuple[int, ...] = ()

    def as_dict(self):
        """可序列化表达（报告/JSON 产物用；genome 用 to_dict）。"""
        out = {"key": self.key, "label": self.label, "weight": float(self.weight),
               "origin": self.origin, "scene": self.scene,
               "round_added": int(self.round_added),
               "virtual_race_ids": list(self.virtual_race_ids)}
        if self.genome is not None:
            out["genome"] = self.genome.to_dict()
            out["signature"] = self.genome.signature()
        return out


@dataclass
class MetaLeague:
    """环境联赛池：历史主流守阵 + 每轮新增并验证通过的强势新精灵阵。

    为什么用「池 + 权重」而不是「多目标优化」：联赛的语义就是「同时要打这些东西」，
    所以每轮的搜索目标是**池加权胜率**，准入判定则看**池内最坏一条**（Max-Min 底线）。
    两者合起来才是「攻防双优」——只追加权均值会养出「专克大多数、被一条守阵打 0%」的偏科阵。
    """

    defenders: List[LeagueDefender] = field(default_factory=list)
    history: List[Dict[str, Any]] = field(default_factory=list)

    def __len__(self):
        return len(self.defenders)

    def add(self, item):
        """加入一条守阵（同 key 视为更新权重/标签，不重复入池）。"""
        if not isinstance(item, LeagueDefender):
            raise SelfPlayError("MetaLeague.add 需要 LeagueDefender，收到 %r"
                                % (type(item).__name__,))
        for index, existing in enumerate(self.defenders):
            if existing.key == item.key:
                self.defenders[index] = item
                return item
        self.defenders.append(item)
        return item

    def extend(self, items):
        for item in items or ():
            self.add(item)
        return self

    def of_origin(self, origin):
        return [item for item in self.defenders if item.origin == str(origin)]

    def opponent_list(self):
        """守阵表达列表（`DefenderSpec.from_opponent` / `NormalizeOpponent` 都能吃）。"""
        return [dict(item.opponent) for item in self.defenders]

    def weights(self):
        """{(key, weight)} 的加权口径（缺 weight 时按 1.0）。"""
        return dict((item.key, max(1.0e-6, float(item.weight or 1.0)))
                    for item in self.defenders)

    def key_of(self, opponent_or_key):
        """守阵表达 -> 联赛内 key（找不到返回 None，绝不瞎猜）。"""
        if isinstance(opponent_or_key, str):
            for item in self.defenders:
                if item.key == opponent_or_key:
                    return item.key
            return None
        if not isinstance(opponent_or_key, dict):
            return None
        uid = _as_int(opponent_or_key.get("uid"))
        name = opponent_or_key.get("name")
        for item in self.defenders:
            other = item.opponent or {}
            if uid is not None and _as_int(other.get("uid")) == uid:
                return item.key
            if name and other.get("name") == name:
                return item.key
        return None

    def summary(self):
        """联赛池摘要（报告用）。`by_origin` 恒含 anchor/discovered 两个键（为 0 也写）。"""
        origin_counts: Dict[str, int] = {"anchor": 0, "discovered": 0}
        for item in self.defenders:
            origin_counts[item.origin] = origin_counts.get(item.origin, 0) + 1
        return {"size": len(self.defenders), "by_origin": origin_counts,
                "keys": [item.key for item in self.defenders],
                "virtual_races": sorted(set(int(race) for item in self.defenders
                                            for race in item.virtual_race_ids)),
                "rounds": len(self.history)}


# ---------------------------------------------------------------- 胜负矩阵

def _normalize_verify_result(raw):
    """verify_fn 的返回 -> 统一结构（冗余字段容忍，缺字段按 None）。"""
    if raw is None:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return {"win_rate": float(raw), "runaway_rate": 0.0, "total": 1}
    if not isinstance(raw, dict):
        return None
    rate = _float_of(raw.get("win_rate"))
    if rate is None:
        rate = _float_of(raw.get("rate"))
    runaway = _float_of(raw.get("runaway_rate")) or 0.0
    return {"win_rate": (0.0 if rate is None else max(0.0, min(1.0, rate))),
            "runaway_rate": float(runaway),
            "total": (_as_int(raw.get("total")) or 0),
            "raw": raw}


def league_payoff_matrix(genomes, league, verify_fn, seeds=None, progress=None):
    """攻阵 x 联赛守阵 的真实胜率矩阵（**一律走 verify_fn 真跑，不用代理分**）。

    参数
    ----
    genomes：候选攻阵（`LineupGenome` 列表）。
    league：`MetaLeague`。
    verify_fn：`fn(genome, opponent, seeds=None) -> {"win_rate", "runaway_rate"} 或浮点`。
        调用方负责把它接到 `aoqi_sim` 的精评上（见 `make_simulator_verify_fn`）。
    seeds：原样透传给 verify_fn（不同调用方用它切分「搜索期/留出」种子）。

    返回 `{"rows": [...], "matrix": [[rate,...]], "defenders": [key,...]}`，
    每行带 `pool_win_rate`（联赛加权均值）、`worst_win_rate` / `worst_defender`、
    `min_max_score = 0.5 * pool + 0.5 * worst`（攻防双优的排序键）。
    """
    progress = progress or (lambda *_a, **_k: None)
    if league is None or len(league) == 0:
        raise SelfPlayError("league_payoff_matrix 需要一个非空的联赛池")
    weights = league.weights()
    total_weight = float(sum(weights.values())) or 1.0
    keys = [item.key for item in league.defenders]
    rows = []
    matrix = []
    for genome in genomes or ():
        genome = genome.canonical() if isinstance(genome, LineupGenome) else genome
        values = []
        per_defender = []
        weighted_sum = 0.0
        runaway_bad = False
        for item in league.defenders:
            raw = verify_fn(genome, item.opponent, seeds=seeds)
            result = _normalize_verify_result(raw)
            if result is None:
                rate = 0.0
                runaway_rate = 0.0
                total = 0
            else:
                rate = float(result["win_rate"])
                runaway_rate = float(result["runaway_rate"])
                total = int(result["total"])
            if runaway_rate > DEFAULT_MAX_RUNAWAY_RATE:
                runaway_bad = True
            values.append(rate)
            weighted_sum += float(weights.get(item.key, 1.0)) * rate
            per_defender.append({"defender": item.key, "label": item.label,
                                 "weight": float(weights.get(item.key, 1.0)),
                                 "win_rate": round(rate, 6),
                                 "runaway_rate": round(runaway_rate, 6),
                                 "total": total})
        pool_rate = weighted_sum / total_weight if values else 0.0
        worst = min(values) if values else 0.0
        worst_index = values.index(worst) if values else -1
        rows.append({
            "signature": genome.signature() if isinstance(genome, LineupGenome) else "",
            "genome": genome if isinstance(genome, LineupGenome) else None,
            "pool_win_rate": round(float(pool_rate), 6),
            "worst_win_rate": round(float(worst), 6),
            "worst_defender": (keys[worst_index] if worst_index >= 0 else None),
            "min_max_score": round(0.5 * float(pool_rate) + 0.5 * float(worst), 6),
            "runaway": bool(runaway_bad),
            "per_defender": per_defender,
        })
        matrix.append(values)
        progress("胜率矩阵：%s -> 池均 %.3f / 最差 %.3f"
                 % (str(rows[-1]["signature"])[:20], pool_rate, worst))
    return {"rows": rows, "matrix": matrix, "defenders": keys,
            "weights": dict((key, float(value)) for key, value in weights.items())}


def make_simulator_verify_fn(context, mode=None, bans=None, workers=1,
                            max_rounds=None, code_fn=None):
    """构造「`fn(genome, opponent, seeds)` -> 真实胜率」的 verify_fn（一条守阵一次）。

    装配口径与求解器完全同一套：`DefenderCache`（守阵）+ `build_input`（攻阵）+
    `run_seeds`（多种子）+ `aggregate_runs`（统计）。这样「自博弈里说的胜率」与
    「求解器报告里说的胜率」是同一个东西，不会出现两套数字互相矛盾。

    返回的函数带 `.close()`（释放缓存的 DefenderCache），推荐 `with` 或 try/finally 收尾。
    """
    from .. import recommend_eval as eval_mod

    if not isinstance(context, dict) or "src" not in context:
        raise SelfPlayError("make_simulator_verify_fn 需要 recommend_eval.load_context() 的返回值")
    caches: Dict[str, Any] = {}
    stats = {"calls": 0, "battles": 0, "defenders": 0}

    def _cache_of(opponent):
        from .dataset import defender_hash

        key = defender_hash(opponent)
        cache = caches.get(key)
        if cache is None:
            cache = eval_mod.DefenderCache(context, opponent,
                                           scene_name=str((opponent or {}).get("scene")
                                                          or "排位赛"),
                                           mode=mode)
            caches[key] = cache
            stats["defenders"] = len(caches)
        return cache

    def verify(genome, opponent, seeds=None):
        """单个 (候选, 守阵) -> {"win_rate", "runaway_rate", "total"}。"""
        seed_list = tuple(int(item) for item in (seeds or (0,)))
        cache = _cache_of(opponent)
        code = None
        if code_fn is not None:
            code = code_fn(genome)
        if not code:
            try:
                code = genome.to_formation_code(context["roster"], context["src"])
            except Exception as exc:                           # noqa: BLE001 - 单条失败要给可读原因
                return {"win_rate": 0.0, "runaway_rate": 0.0, "total": 0,
                        "error": "阵型代码生成失败：%s" % (exc,)}
        try:
            inp, _warnings = eval_mod.build_input(cache, code, affix=genome.affix,
                                                  mode=mode, bans=bans)
            runs = eval_mod.run_seeds(inp, seed_list, context.get("plugins") or {},
                                      max_rounds=max_rounds)
        except Exception as exc:                               # noqa: BLE001 - 单条失败不拖垮整轮
            return {"win_rate": 0.0, "runaway_rate": 0.0, "total": 0,
                    "error": "仿真失败：%s" % (exc,)}
        stats["calls"] += 1
        stats["battles"] += len(runs)
        merged = eval_mod.aggregate_runs(runs)
        return {"win_rate": float(merged.get("win_rate") or 0.0),
                "runaway_rate": float(merged.get("runaway_rate") or 0.0),
                "total": int(merged.get("total") or 0),
                "wilson_lower": float(merged.get("wilson_lower") or 0.0),
                "wilson_upper": float(merged.get("wilson_upper") or 0.0)}

    def close():
        caches.clear()

    verify.close = close
    verify.stats = stats
    return verify


# ---------------------------------------------------------------- 主流程

@dataclass
class SelfPlayReport:
    """一次自博弈的完整产出（可直接 json.dump）。"""

    rounds: int = 0
    league: Dict[str, Any] = field(default_factory=dict)
    round_details: List[Dict[str, Any]] = field(default_factory=list)
    payoff_matrix: Dict[str, Any] = field(default_factory=dict)
    ranking: List[Dict[str, Any]] = field(default_factory=list)
    champions: List[Dict[str, Any]] = field(default_factory=list)
    seconds: float = 0.0
    notes: List[str] = field(default_factory=list)

    def as_dict(self):
        return {"rounds": int(self.rounds), "league": dict(self.league or {}),
                "round_details": list(self.round_details or ()),
                "payoff_matrix": dict(self.payoff_matrix or {}),
                "ranking": list(self.ranking or ()),
                "champions": list(self.champions or ()),
                "seconds": round(float(self.seconds), 3),
                "notes": list(self.notes or ())}


def _score_candidates(scorer, genomes, league, limit):
    """用打分器（HybridScorer / 纯模拟 / 任意 LineupScorer）给候选打分，取 Top-limit。

    打分器缺省时返回 `None`（调用方退回「全部候选都真跑」，慢但正确）。
    """
    if scorer is None or not genomes:
        return None
    defenders = list(league.opponent_list()) if league is not None else None
    results = list(scorer.score_batch(list(genomes), defenders, None))
    order = sorted(range(len(results)),
                   key=lambda index: (-float(getattr(results[index], "rank_score", 0.0) or 0.0),
                                      index))
    return [(genomes[index], results[index]) for index in order[:max(1, int(limit))]]


def run_self_play(context, surrogate=None, initial_defenders=(), candidate_generator=None,
                  rounds=DEFAULT_ROUNDS, seed=42, scorer=None, workers=1, mode=None,
                  bans=None, verify_seeds=(0,), candidate_count=48, admit_top_k=12,
                  admit_per_round=DEFAULT_ADMIT_PER_ROUND,
                  min_pool_win_rate=DEFAULT_MIN_POOL_WIN_RATE,
                  min_worst_win_rate=DEFAULT_MIN_WORST_WIN_RATE,
                  max_runaway_rate=DEFAULT_MAX_RUNAWAY_RATE,
                  new_defender_weight=DEFAULT_NEW_DEFENDER_WEIGHT,
                  top_k=None, beta=0.25, verify_fn=None, code_fn=None,
                  progress=None, log=None):
    """阶段三主流程：迭代「搜 -> 真跑复核 -> 准入 -> 攻防互换入池」。

    参数
    ----
    context：`recommend_eval.load_context()` 的返回值（攻防互换的面板来源）。
    surrogate：任意 `BaseSurrogatePredictor`（GBDT / Set-Transformer）；给定时用它建
        `MLSurrogateScorer` + `HybridScorer` 做代理海选（**推荐**）。不给则只用模拟器。
    initial_defenders：初始联赛池，元素可以是**守阵 dict**（`{uid,name,cf,records}`）、
        `DefenderSpec` 或 `LeagueDefender`。
    candidate_generator：`fn(round_index, league, rng) -> [LineupGenome]`；不给时用
        Plan 1 的 `ConstraintModel.sample_diverse` 采样（含 must_include 时请自己在闭包里带）。
    scorer：显式打分器（给了就**不用** surrogate 自动建的那一个，便于单测注入假打分器）。
    verify_fn：显式精评函数（缺省用 `make_simulator_verify_fn` 走真实引擎）。

    返回 `SelfPlayReport`：`payoff_matrix` 是全部候选 x 联赛守阵的真实胜率矩阵，
    `ranking` / `champions` 是按 Max-Min + 池加权均值排序的攻防双优榜单。
    """
    log = log or (lambda *_a, **_k: None)
    progress = progress or log
    started = time.perf_counter()
    import random as _random

    from ..solver.genome import LineupGenome as _Genome

    total_rounds = max(1, int(rounds))
    rng = _random.Random(int(seed))
    league = MetaLeague()
    for item in initial_defenders or ():
        league.add(_as_league_defender(item))
    if len(league) == 0:
        raise SelfPlayError("run_self_play 需要一个非空的初始联赛池（initial_defenders）")
    report = SelfPlayReport(rounds=total_rounds, seconds=0.0)
    # ---- 打分器：显式 > surrogate 自动建 > 无（全真跑）----
    owns_verify = verify_fn is None
    ours_verify = verify_fn or make_simulator_verify_fn(
        context, mode=mode, bans=bans, workers=workers, code_fn=code_fn)
    surrogate_scorer = None
    hybrid = None
    try:
        if scorer is not None:
            scorer_used = scorer
        elif surrogate is not None:
            from . import features as feat_mod
            from . import surrogate_scorer as scorer_mod

            bank = feat_mod.SpeciesFeatureBank(context.get("src") or {},
                                               context.get("roster") or {},
                                               plugins=context.get("plugins"))
            surrogate_scorer = scorer_mod.MLSurrogateScorer(
                predictor=surrogate, bank=bank, context=context)
            scorer_used = surrogate_scorer
        else:
            scorer_used = None
            report.notes.append("未提供代理模型：每轮全部候选都走真实模拟（慢但更准）")

        candidate_history: List[Any] = []
        for round_index in range(total_rounds):
            progress("自博弈第 %d/%d 轮：联赛池 %d 条守阵"
                     % (round_index + 1, total_rounds, len(league)))
            candidates = _generate_candidates(candidate_generator, round_index, league,
                                             rng, candidate_count, context, mode)
            if not candidates:
                report.notes.append("第 %d 轮没有可用候选（候选生成器返回空）"
                                    % (round_index + 1,))
                continue
            candidate_history.extend(candidates)
            # ---- 代理海选：只把 Top-K 送去真跑（没有代理时全部真跑）----
            picks = _score_candidates(scorer_used, candidates, league, admit_top_k)
            shortlist = [item[0] for item in picks] if picks else list(candidates)
            matrix = league_payoff_matrix(shortlist, league, ours_verify, seeds=verify_seeds,
                                          progress=None)
            admitted, detail = _admit_of_round(
                matrix, league, round_index + 1, round_index,
                admit_per_round=admit_per_round,
                min_pool_win_rate=min_pool_win_rate,
                min_worst_win_rate=min_worst_win_rate,
                max_runaway_rate=max_runaway_rate,
                new_defender_weight=new_defender_weight,
                roster=context.get("roster"), src=context.get("src"),
                scene=(mode or None), bans=bans, rng=rng)
            report.round_details.append(detail)
            for entry in admitted:
                league.add(entry)
            league.history.append({"round": round_index + 1,
                                   "candidates": len(candidates),
                                   "shortlist": len(shortlist),
                                   "admitted": [item.key for item in admitted],
                                   "best_pool_win_rate": detail.get("best_pool_win_rate"),
                                   "best_worst_win_rate": detail.get("best_worst_win_rate")})
        # ---- 最终评估：全部候选 x 最终联赛池（这才是报告里的 payoff_matrix）----
        progress("自博弈收尾：在最终联赛池（%d 条）上重算全部候选的胜率矩阵…"
                 % (len(league),))
        final = league_payoff_matrix(candidate_history, league, ours_verify,
                                     seeds=verify_seeds, progress=None)
        report.payoff_matrix = _serialize_matrix(final, context=context)
        report.ranking = _rank_rows(final, context=context)
        report.champions = [row for row in report.ranking
                            if not row.get("runaway")][:3]
        report.league = league.summary()
    finally:
        if owns_verify and hasattr(ours_verify, "close"):
            try:
                ours_verify.close()
            except Exception:                                  # noqa: BLE001 - 收尾不能抛
                pass
    report.seconds = time.perf_counter() - started
    log("自博弈完成：%d 轮、联赛 %d 条守阵、候选 %d 套、%.1f s"
        % (len(report.round_details), len(league),
           len(report.payoff_matrix.get("rows") or ()), report.seconds))
    return report


# ---------------------------------------------------------------- 内部编排件

def _generate_candidates(candidate_generator, round_index, league, rng, count,
                         context, mode):
    """生成一轮候选：显式生成器优先，缺省用 CP-SAT `sample_diverse`。

    **龙尊上限（硬约束，2026-12-09）**：两条路径都必须守住 `<= DEFAULT_MAX_DRAGONS`。

    - 缺省路径：`SolverConstraints` 显式带上 `max_dragons`，`sample_diverse` 内部即硬约束；
    - 显式生成器（调用方自定义）：**不信任**外部产物，逐套复核 `count_dragons` 后过滤。
    """
    from ..solver.constraints import (DEFAULT_MAX_DRAGONS, DEFAULT_MAX_PSYCHICS,
                                      count_dragons, count_psychics)

    src = context.get("src") or {}

    def _guard(genomes):
        kept = []
        for genome in genomes or ():
            if not isinstance(genome, LineupGenome):
                continue
            try:
                if count_dragons(src, genome.bases()) > int(DEFAULT_MAX_DRAGONS):
                    continue
                if count_psychics(src, genome.bases()) > int(DEFAULT_MAX_PSYCHICS):
                    continue
            except Exception:                                  # noqa: BLE001 - 判定失败按超限
                continue
            kept.append(genome)
        return kept

    if candidate_generator is not None:
        produced = candidate_generator(round_index, league, rng)
        return _guard(produced)
    from ..solver.constraints import ConstraintModel, SolverConstraints

    constraints = SolverConstraints(mode=mode, max_dragons=DEFAULT_MAX_DRAGONS,
                                    max_psychics=DEFAULT_MAX_PSYCHICS)
    with ConstraintModel(context["src"], context["roster"], constraints) as model:
        try:
            genomes = model.sample_diverse(int(count), seed=int(rng.randrange(100000)))
        except Exception:                                      # noqa: BLE001 - 采样失败就空轮
            genomes = []
    return _guard(genomes)


def _as_league_defender(item):
    """初始联赛项 -> LeagueDefender（守阵 dict / DefenderSpec / LeagueDefender）。"""
    if isinstance(item, LeagueDefender):
        return item
    if isinstance(item, dict) and "cf" in item:
        from .dataset import defender_hash

        digest = defender_hash(item)
        return LeagueDefender(key="anchor-%s" % (digest[:12],), opponent=dict(item),
                              label=str(item.get("name") or digest[:12]),
                              weight=1.0, origin="anchor",
                              scene=item.get("scene"))
    # DefenderSpec（求解器侧封装）
    opponent = getattr(item, "opponent", None)
    if isinstance(opponent, dict):
        from .dataset import defender_hash

        digest = defender_hash(opponent)
        return LeagueDefender(key="anchor-%s" % (digest[:12],), opponent=dict(opponent),
                              label=str(getattr(item, "label", None) or digest[:12]),
                              weight=float(getattr(item, "weight", 1.0) or 1.0),
                              origin="anchor",
                              scene=getattr(item, "scene_name", None))
    raise SelfPlayError("无法识别的联赛守阵项：%r（应为守阵 dict / DefenderSpec / LeagueDefender）"
                        % (type(item).__name__,))


def _admit_of_round(matrix, league, round_no, round_index, admit_per_round,
                    min_pool_win_rate, min_worst_win_rate, max_runaway_rate,
                    new_defender_weight, roster=None, src=None, scene=None, bans=None,
                    rng=None):
    """一轮的准入判定 -> (新增的 LeagueDefender 列表, 本轮明细 dict)。

    准入三条（全部满足才入池）：
    1. `pool_win_rate >= min_pool_win_rate`（能打这一整池）；
    2. `worst_win_rate >= min_worst_win_rate`（不被池里任何一条打穿，Max-Min 底线）；
    3. `runaway` 为假（没卡模拟器漏洞刷分）。
    """
    rows = list(matrix.get("rows") or ())
    detail = {"round": int(round_no), "evaluated": len(rows),
              "thresholds": {"min_pool_win_rate": float(min_pool_win_rate),
                             "min_worst_win_rate": float(min_worst_win_rate),
                             "max_runaway_rate": float(max_runaway_rate),
                             "admit_per_round": int(admit_per_round)},
              "best_pool_win_rate": None, "best_worst_win_rate": None,
              "admitted": [], "rejected": []}
    if not rows:
        return [], detail
    ordered = sorted(rows, key=lambda row: (-float(row.get("min_max_score") or 0.0),
                                            -float(row.get("pool_win_rate") or 0.0)))
    detail["best_pool_win_rate"] = float(ordered[0].get("pool_win_rate") or 0.0)
    detail["best_worst_win_rate"] = float(ordered[0].get("worst_win_rate") or 0.0)
    admitted = []
    for row in ordered:
        if len(admitted) >= max(0, int(admit_per_round)):
            break
        reason = None
        if row.get("runaway"):
            reason = "runaway（疑似卡模拟器漏洞刷分）"
        elif float(row.get("pool_win_rate") or 0.0) < float(min_pool_win_rate):
            reason = "池加权胜率 %.3f < 门槛 %.3f" % (float(row.get("pool_win_rate") or 0.0),
                                                 float(min_pool_win_rate))
        elif float(row.get("worst_win_rate") or 0.0) < float(min_worst_win_rate):
            reason = "最克守阵胜率 %.3f < 门槛 %.3f" % (
                float(row.get("worst_win_rate") or 0.0), float(min_worst_win_rate))
        if reason is not None:
            detail["rejected"].append({"signature": row.get("signature"),
                                       "reason": reason,
                                       "pool_win_rate": row.get("pool_win_rate"),
                                       "worst_win_rate": row.get("worst_win_rate")})
            continue
        genome = row.get("genome")
        if not isinstance(genome, LineupGenome):
            continue
        entry = _defender_of_genome(genome, roster=roster, src=src, scene=scene,
                                    round_no=round_no, weight=new_defender_weight)
        if entry is None:
            detail["rejected"].append({"signature": row.get("signature"),
                                       "reason": "攻防互换失败（面板不可用）"})
            continue
        admitted.append(entry)
        detail["admitted"].append({"key": entry.key, "signature": row.get("signature"),
                                   "pool_win_rate": row.get("pool_win_rate"),
                                   "worst_win_rate": row.get("worst_win_rate"),
                                   "virtual_race_ids": list(entry.virtual_race_ids)})
    return admitted, detail


def _defender_of_genome(genome, roster=None, src=None, scene=None, round_no=0,
                        weight=1.0):
    """攻阵 -> 联赛守阵项（攻防互换；面板不可用时返回 None）。"""
    try:
        opponent = genome_to_opponent(genome, roster=roster, src=src, scene=scene)
    except Exception:                                          # noqa: BLE001 - 互换失败不阻断
        return None
    if not (opponent.get("cf") or {}).get("ps") or not opponent.get("records"):
        return None
    return LeagueDefender(key="discovered-%s" % (genome.signature()[:24],),
                          opponent=opponent,
                          label="自博弈第 %d 轮 · %s" % (int(round_no),
                                                       genome.signature()[:20]),
                          weight=float(weight or 1.0), origin="discovered",
                          scene=scene, round_added=int(round_no), genome=genome,
                          virtual_race_ids=tuple(opponent.get("virtual_race_ids") or ()))


def _serialize_matrix(matrix, context=None):
    """胜率矩阵 -> 纯 JSON（genome 换成 to_dict，其余原样）。"""
    rows = []
    for row in matrix.get("rows") or ():
        item = dict(row)
        genome = item.pop("genome", None)
        if isinstance(genome, LineupGenome):
            item["genome"] = genome.to_dict()
            item["code"] = _safe_code(genome, context=context)
        rows.append(item)
    return {"defenders": list(matrix.get("defenders") or ()),
            "weights": dict(matrix.get("weights") or {}),
            "rows": rows}


def _safe_code(genome, context=None):
    """基因 -> 阵型代码（失败返回 None，绝不抛）。"""
    try:
        if isinstance(context, dict) and context.get("roster") and context.get("src"):
            return genome.to_formation_code(context["roster"], context["src"])
        from ..solver.genome import genome_to_code

        return genome_to_code(genome)
    except Exception:                                          # noqa: BLE001 - 代码生成可能缺背包
        return None


def _rank_rows(matrix, context=None):
    """按「Max-Min + 池加权均值」排序 -> 攻防双优榜单。"""
    rows = []
    for row in matrix.get("rows") or ():
        genome = row.get("genome")
        item = {"signature": row.get("signature"),
                "code": (_safe_code(genome, context=context)
                         if isinstance(genome, LineupGenome) else None),
                "genome": (genome.to_dict() if isinstance(genome, LineupGenome) else None),
                "pool_win_rate": float(row.get("pool_win_rate") or 0.0),
                "worst_win_rate": float(row.get("worst_win_rate") or 0.0),
                "worst_defender": row.get("worst_defender"),
                "min_max_score": float(row.get("min_max_score") or 0.0),
                "runaway": bool(row.get("runaway")),
                "per_defender": list(row.get("per_defender") or ())}
        rows.append(item)
    rows.sort(key=lambda item: (bool(item.get("runaway")),
                                -float(item.get("min_max_score") or 0.0),
                                -float(item.get("pool_win_rate") or 0.0)))
    return rows
