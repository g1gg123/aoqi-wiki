# -*- coding: utf-8 -*-
"""双场景统一目标函数（第 2 层交给 pymoo 优化的那部分）。

设计规格：docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md §4.3 / §6 M2 / M3。

**场景 A（M2 落地）：单守阵破阵** —— SingleDefenderObjective

- 主目标 f1（最大化）= recommend_eval 的 rank_score（Wilson 95% 下界 − 稳定性惩罚）；
- 次目标 f2（最大化，供 NSGA-II 帕累托）= 稳健性 robustness_of（先手率 / 最低存活 / 回合效率）；
- 单目标 GA 模式只取 f1。

**场景 B（M3 落地）：环境守阵池通用强阵** —— MetaPoolObjective

M3 的三件套（本模块全部提供）：

1. MetaPoolObjective：f1 = 加权通吃分（sum(w_i * rank_score_i)，逐守阵缺 rank_score 时回退到
   win_rate）；f2 = 0.6 * coverage_70 + 0.4 * tail_cvar（≥70% 胜率覆盖占比 + 最差 20% 守阵 CVaR）；
2. select_anchor_pool：分层抽样出 15~20 条**代表性锚点守阵**，并按各层在全量池里的总权重重新
   归一化锚点权重（防止搜索被单一守阵类型带偏）；
3. select_portfolio：贪心最大集合覆盖组合器，从精评候选里挑 2~3 套**互补**攻阵，给出
   「单套最佳」vs「互补包 Oracle 联合覆盖」的全部对照指标。

**符号约定**：目标 evaluate_batch() 返回的是**最大化**目标值；pymoo 只会最小化，所以这里统一
取负。把符号翻转收在一个地方，避免调用方各转一次、转错一次。

**Python 3.8 语法红线**：不写运行时 list[int]、不用 match / str.removeprefix。
"""
from __future__ import annotations

import hashlib
import logging
import math
import random
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .genome import LineupGenome
from .scorer import EvalBudget, ScoreResult, robustness_of

_LOG = logging.getLogger(__name__)

#: 稳健性指标里「回合效率」的归一化参考（引擎默认回合上限 20）
DEFAULT_MAX_ROUNDS_REF = 20.0

#: MetaPoolObjective 的「达标线」（场景 B 的次目标之一：这个胜率以上的守阵算通吃）
COVERAGE_THRESHOLD = 0.70

#: 尾部抗崩盘的尾部比例（最差 20% 守阵）
TAIL_RATIO = 0.20

#: 锚点分层抽样里「主力骨架/特征桶」的桶数（保证不同核心体系落进不同的分层）
SKELETON_BUCKETS = 5

#: 锚点池默认规模（设计规格 §4.3 场景 B：15~20 条典型锚点）
ANCHOR_POOL_DEFAULT = 18

#: 互补阵容包默认套数
PORTFOLIO_DEFAULT = 3


# ---------------------------------------------------------------- 守阵规格

@dataclass(frozen=True)
class DefenderSpec:
    """一条守阵的可求解封装：对手消息 + 场景 + 模式 + 身份标签 + 权重。

    opponent 直接用 lineup.pvp_input / recommend_eval.DefenderCache 认的对手 dict
    （{uid, name, cf, records, defense_buff?}）。defender_id 是**求解器内部的稳定身份**，
    用于缓存键与报告；label 是给人看的名字（缺省时由 uid/name 拼）。

    M3 的多守阵池就是 DefenderSpec 的列表：weight 决定它在加权通吃率里的份量。
    """

    opponent: Dict[str, Any]
    scene_name: str = "排位赛"
    mode: Optional[str] = None
    defender_id: str = ""
    label: Optional[str] = None
    weight: float = 1.0
    defense_buff: Optional[int] = None
    rank: Optional[int] = None
    power: Optional[float] = None

    def __post_init__(self):
        """补齐 defender_id 与 label（冻结 dataclass 用 object.__setattr__ 写入）。"""
        opponent = self.opponent if isinstance(self.opponent, dict) else {}
        if not self.defender_id:
            uid = opponent.get("uid")
            name = opponent.get("name")
            if uid not in (None, ""):
                key = "uid:%s" % (uid,)
            elif name:
                key = "name:%s" % (name,)
            else:
                key = "scene:%s" % (self.scene_name or "-",)
            object.__setattr__(self, "defender_id", key)
        if not self.label:
            opponent = self.opponent if isinstance(self.opponent, dict) else {}
            name = opponent.get("name")
            label = str(name) if name else str(self.defender_id)
            if self.defense_buff is not None:
                label = "%s（防御之力 %s）" % (label, self.defense_buff)
            object.__setattr__(self, "label", label)
        if not isinstance(self.mode, str) or not self.mode:
            object.__setattr__(self, "mode", None)

    @classmethod
    def from_opponent(cls, opponent, scene_name="排位赛", mode=None, defender_id="",
                      label=None, weight=1.0, defense_buff=None, rank=None, power=None):
        """对手 dict（或 arena.opponent_of 输出）→ DefenderSpec（防御之力自动带出）。"""
        from .. import recommend_eval as eval_mod

        normalized = eval_mod.normalize_opponent(opponent)
        buff = normalized.get("defense_buff")
        if defense_buff is None and isinstance(buff, int) and not isinstance(buff, bool):
            defense_buff = int(buff)
        return cls(opponent=normalized, scene_name=scene_name or "排位赛", mode=mode,
                   defender_id=defender_id, label=label, weight=float(weight or 1.0),
                   defense_buff=defense_buff, rank=rank, power=power)

    def to_dict(self):
        """可 JSON 序列化的摘要（报告用；不含庞大的 records）。"""
        return {"defender_id": self.defender_id, "label": self.label,
                "scene": self.scene_name, "mode": self.mode,
                "weight": float(self.weight), "defense_buff": self.defense_buff,
                "rank": self.rank, "power": self.power,
                "uid": (self.opponent or {}).get("uid"),
                "name": (self.opponent or {}).get("name")}


# ---------------------------------------------------------------- 场景 A：单守阵

class SingleDefenderObjective(object):
    """单守阵破阵目标：f1 = rank_score，f2 = 稳健性（供 NSGA-II 帕累托）。

    两种模式共用同一个 evaluate_batch：

    - single_objective=True（GA）：只返回 [[-f1], …]；
    - 默认（NSGA-II）：返回 [[-f1, -f2], …]。

    取负是因为 pymoo 只做**最小化**；to_positive() 把矩阵翻回来供报告与单测直接读。
    """

    def __init__(self, scorer, defender, team_size=6, single_objective=False,
                 max_rounds_ref=DEFAULT_MAX_ROUNDS_REF, progress=None):
        if scorer is None:
            raise ValueError("SingleDefenderObjective 需要打分器")
        self.scorer = scorer
        self.defender = defender
        self.team_size = max(1, int(team_size or 1))
        self.single_objective = bool(single_objective)
        self.max_rounds_ref = float(max_rounds_ref or DEFAULT_MAX_ROUNDS_REF)
        self.progress = progress or (lambda *_a, **_k: None)
        self.evaluations = 0

    @property
    def n_obj(self):
        """目标数（单目标 GA = 1，多目标 NSGA-II = 2）。"""
        return 1 if self.single_objective else 2

    def score(self, genomes, budget):
        """只打分、不转符号：返回 ScoreResult 列表（报告与精评都直接用它）。"""
        self.evaluations += 1
        return list(self.scorer.score_batch(genomes, [self.defender], budget))

    def evaluate_batch(self, genomes, budget=None, scorer=None):
        """批量求值 → (F_matrix, score_results)；F 已取负，可直接给 pymoo。

        一次调用 = 一次「整代候选」的批量评估（pymoo 的 elementwise=False 路径），
        整代候选一次性丢进 EvalPool 并行跑完，绝不逐个串行提交。
        """
        results = self._score_with(scorer, genomes, budget)
        matrix = []
        for result in results:
            # 反平局（2026-12-08）：f1 里加**受控**破阵进度塑造分。
            # `shaping_bonus` 由 `recommend_eval.progress_shaping_bonus` 算出：
            # 严格小于 0.5 * one_win_step、封顶 0.04、且 win_rate == 1.0 时恒 0，
            # 所以「任何有 1 胜的阵仍然严格优于 0 胜阵」这条不变量不受影响；
            # 它只在「全 0 胜平局高原」里提供方向（击杀多、打残多的排前面）。
            f1 = float(result.rank_score or 0.0) + float(result.shaping_bonus or 0.0)
            if self.single_objective:
                matrix.append([-f1])
            else:
                matrix.append([-f1, -float(result.robustness or 0.0)])
        return matrix, results

    def _score_with(self, scorer, genomes, budget):
        """按传入的 scorer（缺省用自己的）打分，保证「换打分器」只是一次参数传递。"""
        target = scorer if scorer is not None else self.scorer
        return list(target.score_batch(genomes, [self.defender],
                                      budget or EvalBudget(seeds=(0,))))

    def to_positive(self, matrix):
        """把 [-f1, -f2] 翻回 [f1, f2]（报告/单测用）。"""
        return [[-float(value) for value in row] for row in (matrix or ())]


# ---------------------------------------------------------------- 场景 B：守阵池

def pool_weights(defenders):
    """守阵列表 → 归一化权重（保持声明顺序；全 0 权重时退化成均权）。"""
    values = [max(0.0, float(getattr(item, "weight", 1.0) or 0.0)) for item in defenders]
    total = sum(values)
    if total <= 0:
        return [1.0 / len(values)] * len(values) if values else []
    return [value / total for value in values]


def coverage_ratio(win_rates, threshold=COVERAGE_THRESHOLD):
    """通吃覆盖：胜率达到 threshold 的守阵占比（0–1）。"""
    values = [float(value) for value in (win_rates or ())]
    if not values:
        return 0.0
    return sum(1 for value in values if value >= float(threshold)) / float(len(values))


def tail_score(win_rates, ratio=TAIL_RATIO):
    """尾部抗崩盘：最差 ratio 那部分守阵的平均胜率（CVaR 的胜率版代理）。

    比「最差一条」稳（不会被单一守阵的随机波动带偏），又比「全局均值」敏感——
    这正是「单套通吃阵」最该被考核的性质：别有一类守阵完全打不过。
    """
    values = sorted(float(value) for value in (win_rates or ()))
    if not values:
        return 0.0
    count = max(1, int(round(len(values) * float(ratio or 0.0))))
    return sum(values[:count]) / float(count)


def _per_defender_entries(result):
    """ScoreResult / dict → 逐守阵明细列表（dict 副本，不改原件）。"""
    if result is None:
        return []
    if isinstance(result, dict):
        per = result.get("per_defender") or ()
    else:
        per = getattr(result, "per_defender", None) or ()
    return [dict(item) for item in per if isinstance(item, dict)]


def _metric_of(entry, name, fallback=None):
    """逐守阵条目里取指标：优先 name，缺失时用 fallback（win_rate 口径兜底）。"""
    value = entry.get(name)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if fallback is not None:
        return float(fallback)
    return 0.0


def defender_series(result, defenders):
    """把一次打分结果对齐到守阵列表 → (rows, weights)。

    rows[i] 含 defender_id / label / weight / win_rate / rank_score / wins / total /
    valid / errors；per_defender 缺条目（没打到的守阵）按 0 胜率计——**绝不虚增覆盖**。
    """
    per = _per_defender_entries(result)
    by_id = {}
    for item in per:
        key = item.get("defender_id")
        if key is not None:
            by_id[str(key)] = item
    weights = pool_weights(defenders)
    rows = []
    for index, defender in enumerate(defenders or ()):
        key = str(getattr(defender, "defender_id", "") or "")
        item = by_id.get(key)
        if item is None and index < len(per):
            item = per[index]
        item = item or {}
        win_rate = _metric_of(item, "win_rate")
        rank_score = _metric_of(item, "rank_score", fallback=win_rate)
        rows.append({
            "defender_id": key,
            "label": item.get("label") or getattr(defender, "label", None),
            "mode": getattr(defender, "mode", None),
            "weight": float(weights[index]) if index < len(weights) else 0.0,
            "win_rate": win_rate,
            "rank_score": rank_score,
            "wilson_lower": _metric_of(item, "wilson_lower"),
            "wilson_upper": _metric_of(item, "wilson_upper"),
            "wins": int(item.get("wins") or 0),
            "total": int(item.get("total") or 0),
            "valid": int(item.get("valid") or 0),
            "errors": int(item.get("errors") or 0),
            "first_side_rate": item.get("first_side_rate"),
            "avg_rounds": item.get("avg_rounds"),
            # 反平局（2026-12-08）：逐守阵的平局率与破阵进度，供 pool_metrics 汇总。
            "max_round_rate": _metric_of(item, "max_round_rate"),
            "progress_score": item.get("progress_score"),
            "shaping_bonus": _metric_of(item, "shaping_bonus"),
        })
    return rows, weights


def pool_metrics(result, defenders, threshold=COVERAGE_THRESHOLD, tail_ratio=TAIL_RATIO):
    """一次多守阵打分的汇总指标（场景 B 的 f1 / f2 与报告字段都从这里来）。

    返回字段：

    - weighted_rank_score / weighted_win_rate：按守阵权重加权（f1 用它）；
    - coverage_70 / coverage_50：≥70% / ≥50% 胜率的守阵占比；
    - coverage_70_count / coverage_50_count：对应条数；
    - tail_cvar：最差 20% 守阵的平均胜率（尾部抗崩盘）；tail_cvar_rank 用 rank_score 口径；
    - quality：0.6 * coverage_70 + 0.4 * tail_cvar（f2）；
    - wins_per_defender：逐守阵明细（给报告与互补组合器用）。
    """
    rows, weights = defender_series(result, defenders)
    rates = [row["win_rate"] for row in rows]
    scores = [row["rank_score"] for row in rows]
    weight_sum = sum(weights) or 1.0
    weighted_rank = sum(row["weight"] * row["rank_score"] for row in rows) / weight_sum
    weighted_win = sum(row["weight"] * row["win_rate"] for row in rows) / weight_sum
    hit = 0.70 if threshold is None else float(threshold)
    coverage_70 = coverage_ratio(rates, hit)
    coverage_50 = coverage_ratio(rates, 0.50)
    tail = tail_score(rates, tail_ratio)
    tail_rank = tail_score(scores, tail_ratio)
    # 反平局（2026-12-08）：加权平均平局率 + 加权平均破阵进度（缺 progress 的守阵不参与）。
    # `weighted_shaping` 是加在 f1 上的**受控**微小平滑梯度（严格小于半个胜场，
    # 见 `recommend_eval.progress_shaping_bonus` 的三条不变量）。
    draw_rate = (sum(row["weight"] * float(row.get("max_round_rate") or 0.0)
                     for row in rows) / weight_sum)
    progress_pairs = [(row["weight"], float(row["progress_score"]))
                      for row in rows
                      if isinstance(row.get("progress_score"), (int, float))
                      and not isinstance(row.get("progress_score"), bool)]
    progress_mass = sum(weight for weight, _value in progress_pairs)
    weighted_progress = ((sum(weight * value for weight, value in progress_pairs)
                          / progress_mass) if progress_mass > 0 else None)
    weighted_shaping = (sum(row["weight"] * float(row.get("shaping_bonus") or 0.0)
                            for row in rows) / weight_sum)
    return {
        "defenders": len(rows),
        "weighted_rank_score": round(float(weighted_rank), 9),
        "weighted_win_rate": round(float(weighted_win), 9),
        "weighted_shaping": round(float(weighted_shaping), 9),
        "weighted_progress": (None if weighted_progress is None
                              else round(float(weighted_progress), 9)),
        "draw_rate": round(float(draw_rate), 9),
        "coverage_70": round(float(coverage_70), 9),
        "coverage_70_count": int(sum(1 for value in rates if value >= hit)),
        "coverage_50": round(float(coverage_50), 9),
        "coverage_50_count": int(sum(1 for value in rates if value >= 0.50)),
        "tail_cvar": round(float(tail), 9),
        "tail_cvar_rank": round(float(tail_rank), 9),
        "quality": round(0.6 * float(coverage_70) + 0.4 * float(tail), 9),
        "threshold": float(hit),
        "tail_ratio": float(TAIL_RATIO if tail_ratio is None else tail_ratio),
        "wins": int(sum(row["wins"] for row in rows)),
        "total": int(sum(row["total"] for row in rows)),
        "errors": int(sum(row["errors"] for row in rows)),
        "wins_per_defender": rows,
    }


class MetaPoolObjective(object):
    """场景 B（M3 落地）：环境守阵池通用强阵。

    f1 = 加权通吃分（各守阵 rank_score 按权重求和；缺 rank_score 时回退 win_rate）；
    f2 = 后半段质量（0.6 × coverage_70 + 0.4 × tail_cvar，值域 [0, 1]）。

    分阶段降本（设计规格 §4.3 场景 B）由调用方控制：粗评层只传锚点守阵，精评层再传全量池——
    本类不做抽样决策，只负责「给定守阵列表 → 目标值」。
    """

    def __init__(self, scorer, defenders, coverage_threshold=COVERAGE_THRESHOLD,
                 tail_ratio=TAIL_RATIO, single_objective=False, progress=None):
        if scorer is None:
            raise ValueError("MetaPoolObjective 需要打分器")
        self.scorer = scorer
        self.defenders = list(defenders or ())
        if not self.defenders:
            raise ValueError("MetaPoolObjective 需要至少一个 DefenderSpec")
        self.coverage_threshold = float(coverage_threshold)
        self.tail_ratio = float(tail_ratio)
        self.single_objective = bool(single_objective)
        self.progress = progress or (lambda *_a, **_k: None)
        self.evaluations = 0
        #: 最近一次批量评估的逐候选指标（精评/报告可直接复用，不再重算）
        self.last_metrics: List[Dict[str, Any]] = []

    @property
    def n_obj(self):
        return 1 if self.single_objective else 2

    def score(self, genomes, budget):
        """打分（多守阵一次性批量）。"""
        self.evaluations += 1
        return list(self.scorer.score_batch(genomes, self.defenders, budget))

    def metrics_of(self, results):
        """一批 ScoreResult → 逐条 pool_metrics（顺序与入参一致）。"""
        return [pool_metrics(result, self.defenders,
                             threshold=self.coverage_threshold,
                             tail_ratio=self.tail_ratio)
                for result in (results or ())]

    def evaluate_batch(self, genomes, budget=None, scorer=None):
        """批量求值 → (F_matrix, score_results)；F 已取负。"""
        target = scorer if scorer is not None else self.scorer
        results = list(target.score_batch(genomes, self.defenders,
                                          budget or EvalBudget(seeds=(0,))))
        metrics = self.metrics_of(results)
        self.last_metrics = metrics
        matrix = []
        for item in metrics:
            # 反平局（2026-12-08）：f1 = 加权通吃分 + 受控破阵进度塑造分。
            # 加权通吃分本身已经含 `max_round` 稳定性惩罚（打满回合会扣分），
            # 塑造分只在「整片守阵池都是 0 胜僵局」时提供方向，量级严格小于半个胜场。
            f1 = float(item["weighted_rank_score"]) + float(item.get("weighted_shaping") or 0.0)
            if self.single_objective:
                matrix.append([-f1])
            else:
                matrix.append([-f1, -float(item["quality"])])
        return matrix, results

    def to_positive(self, matrix):
        """把 [-f1, -f2] 翻回 [f1, f2]（报告/单测用）。"""
        return [[-float(value) for value in row] for row in (matrix or ())]


# ---------------------------------------------------------------- 锚点守阵池（分层抽样）

class AnchorPool(list):
    """锚点守阵列表（普通 list，额外带 .info 抽样记账）。

    继承 list 是为了让调用方可以把它当普通列表用（len / 迭代 / 下标 / 相等比较全部照旧），
    同时报告里能拿到「每一层抽了几条、权重怎么重标定」的审计信息。
    """

    def __init__(self, items=(), info=None):
        super(AnchorPool, self).__init__(items or ())
        self.info = dict(info or {})


def _stable_hash(text):
    """稳定哈希（不依赖 PYTHONHASHSEED：同一份守阵库在任何进程里都分到同一层）。"""
    return int(hashlib.md5(str(text).encode("utf-8")).hexdigest()[:12], 16)


def _as_int(value):
    """宽松转 int（bool 与非数字返回 None）。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    return None


def _split_ids(value):
    """cf.ps 的 "1#2#3" / 列表两种写法 → 整数 id 列表（无效项跳过）。"""
    if isinstance(value, str):
        parts = value.replace(",", "#").split("#")
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        return []
    out = []
    for part in parts:
        text = str(part).strip()
        if not text:
            continue
        try:
            number = int(float(text))
        except (TypeError, ValueError):
            continue
        if number > 0:
            out.append(number)
    return out


def defender_races(opponent):
    """守阵主轴的 raceId 序列（按 cf.ps 的格号顺序；缺记录时退回 records 顺序）。

    只用于**分层特征**（不看战力、不看技能），所以拿不到就返回空元组，绝不猜。
    """
    opponent = opponent if isinstance(opponent, dict) else {}
    records = opponent.get("records")
    by_id = {}
    if isinstance(records, dict):
        for key, record in records.items():
            if not isinstance(record, dict):
                continue
            instance = _as_int(record.get("id", key))
            if instance is None:
                continue
            by_id[instance] = record
    elif isinstance(records, (list, tuple)):
        for record in records:
            if not isinstance(record, dict):
                continue
            instance = _as_int(record.get("id"))
            if instance is None:
                continue
            by_id[instance] = record
    formation = opponent.get("cf") if isinstance(opponent.get("cf"), dict) else {}
    races = []
    for instance in _split_ids(formation.get("ps")):
        record = by_id.get(instance) or {}
        race = _as_int(record.get("r"))
        if race is not None:
            races.append(race)
    if not races:
        for instance in sorted(by_id):
            race = _as_int(by_id[instance].get("r"))
            if race is not None:
                races.append(race)
    return tuple(races)


def defender_stratum(spec):
    """守阵的分层键：(mode, 防御之力, 主力数量桶, 骨架特征桶)。

    「骨架特征桶」= 主力 race 集合（去重排序后取前 3 个）的稳定哈希落到 SKELETON_BUCKETS 个桶之一。
    这样同一个模式、同样防御之力下，不同核心体系的守阵会落进不同层，抽样不会挤在一类阵容上。
    """
    races = defender_races(getattr(spec, "opponent", None))
    core = tuple(sorted(set(races))[:3])
    if core:
        bucket = _stable_hash("|".join(str(item) for item in core)) % SKELETON_BUCKETS
    else:
        bucket = SKELETON_BUCKETS
    return (str(getattr(spec, "mode", None) or "-"),
            int(getattr(spec, "defense_buff", None) or 0),
            min(len(races), 8), int(bucket))


def _rank_key(spec):
    """层内排序键：有名次的按名次，无名次的按战力降序，最后按 defender_id 稳定排序。"""
    rank = _as_int(getattr(spec, "rank", None))
    power = getattr(spec, "power", None)
    power = float(power) if isinstance(power, (int, float)) and not isinstance(power, bool) else 0.0
    return (0 if rank is not None else 1,
            rank if rank is not None else 10 ** 9,
            -power,
            str(getattr(spec, "defender_id", "")))


def _even_picks(ordered, count, offset=0):
    """从有序列表里**均匀**取 count 条（确定性；offset 只做整体旋转）。

    均匀覆盖整段排序（名次从前往后各档都有代表），避免「只取前几名」或「只取后几名」。
    """
    total = len(ordered)
    count = max(0, min(int(count), total))
    if count <= 0:
        return []
    if count >= total:
        return list(ordered)
    base = int(offset) % total
    picked = []
    seen = set()
    for index in range(count):
        if count == 1:
            position = base
        else:
            position = (base + int(round(index * (total - 1) / float(count - 1)))) % total
        while position in seen:
            position = (position + 1) % total
        seen.add(position)
        picked.append(ordered[position])
    return picked


def _allocate_quotas(limit, weights):
    """按层权重大小把 limit 个名额分给各层（**每层保底 1 条** + 最大余数法）。

    为什么保底：层数一多（模式 × 防御之力 × 骨架桶），纯比例分配会让权重小的层拿 0 个名额，
    锚点池里那一类守阵就彻底没有代表——这恰恰是「分层代表性」要防的事。
    层数超过名额时按权重取前 limit 层（每层 1 条），其余层只能放弃（名额物理上不够）。
    """
    keys = sorted(weights)
    if not keys or limit <= 0:
        return {}
    if len(keys) > limit:
        ordered = sorted(keys, key=lambda key: (-max(0.0, float(weights[key])), str(key)))
        return dict((key, 1) for key in ordered[:limit])
    quotas = dict((key, 1) for key in keys)
    remaining = limit - len(keys)
    if remaining <= 0:
        return quotas
    total = sum(max(0.0, float(weights[key])) for key in keys)
    if total <= 0:
        for position, key in enumerate(keys):
            if position < remaining:
                quotas[key] += 1
        return quotas
    exact = dict((key, float(remaining) * max(0.0, float(weights[key])) / total)
                 for key in keys)
    for key in keys:
        quotas[key] += int(math.floor(exact[key]))
    leftover = limit - sum(quotas.values())
    if leftover > 0:
        ordered = sorted(keys, key=lambda key: (-(exact[key] - math.floor(exact[key])), str(key)))
        for key in ordered[:leftover]:
            quotas[key] += 1
    return quotas


def select_anchor_pool(defenders, k=ANCHOR_POOL_DEFAULT, seed=42):
    """分层抽样 k 条**代表性**锚点守阵，并按各层在全量池里的总权重重新归一化。

    行为约定：

    1. **分层**：defender_stratum（模式 × 防御之力 × 主力数量桶 × 骨架特征桶）；
    2. **层内均匀**：层内先按名次（无名次按战力）排序，再均匀取 count 条（seed 只做整体旋转）；
    3. **名额分配**：按每层的总权重（权重全 0 时按条数）用最大余数法分 k 个名额；
    4. **权重重标定**：同一层里被选中的锚点把「本层在全量池里的总权重」按各自原权重比例分摊，
       再全局归一到 sum = 1 —— 于是锚点池里的层权结构与全量池一致，搜索不会被单一守阵类型带偏。

    返回 AnchorPool（list 子类，额外带 .info 记账）。
    """
    items = list(defenders or ())
    requested = int(k if k is not None else ANCHOR_POOL_DEFAULT)
    limit = max(0, min(requested, len(items)))
    info = {"requested": requested, "selected": 0, "total": len(items), "strata": 0,
            "seed": int(seed or 0), "buckets": SKELETON_BUCKETS, "by_stratum": {},
            "weight_sum": 0.0, "deduped": 0, "reason": None,
            "stratum_keys": []}
    anchor = AnchorPool([], info)
    if not items or limit <= 0:
        anchor.info["reason"] = "no_defenders" if not items else "k_is_zero"
        return anchor
    groups = {}
    for index, spec in enumerate(items):
        groups.setdefault(defender_stratum(spec), []).append((index, spec))
    weights = {}
    for key, members in groups.items():
        mass = sum(max(0.0, float(getattr(spec, "weight", 1.0) or 0.0))
                   for _index, spec in members)
        weights[key] = mass if mass > 0 else float(len(members))
    quotas = _allocate_quotas(limit, weights)
    rng = random.Random(int(seed or 0))
    picked_any = []
    for key in sorted(groups):
        want = int(quotas.get(key, 0))
        if want <= 0:
            continue
        members = sorted(groups[key], key=lambda pair: _rank_key(pair[1]))
        offset = rng.randrange(len(members)) if len(members) > 1 else 0
        picked = _even_picks(members, want, offset=offset)
        base_mass = sum(max(0.0, float(getattr(spec, "weight", 1.0) or 0.0))
                        for _index, spec in picked)
        target = weights[key]
        for index, spec in picked:
            if base_mass > 0:
                value = (max(0.0, float(getattr(spec, "weight", 1.0) or 0.0))
                         * target / base_mass)
            else:
                value = target / float(len(picked))
            picked_any.append((index, replace(spec, weight=float(value))))
        info["by_stratum"]["|".join(str(part) for part in key)] = {
            "members": len(members), "picked": len(picked),
            "weight": round(float(weights[key]), 9)}
        info["stratum_keys"].append("|".join(str(part) for part in key))
    picked_any.sort(key=lambda pair: pair[0])
    out = []
    seen_ids = set()
    deduped = 0
    for _index, spec in picked_any:
        key = str(spec.defender_id)
        if key in seen_ids:
            deduped += 1
            continue
        seen_ids.add(key)
        out.append(spec)
    if len(out) > limit:
        deduped += len(out) - limit
        out = out[:limit]
    if len(out) < limit:
        for _index, spec in enumerate(items):
            if len(out) >= limit:
                break
            if str(spec.defender_id) in seen_ids:
                continue
            seen_ids.add(str(spec.defender_id))
            out.append(spec)
    total = sum(max(0.0, float(spec.weight or 0.0)) for spec in out) or 1.0
    out = [replace(spec, weight=round(max(0.0, float(spec.weight or 0.0)) / total, 9))
           for spec in out]
    anchor.info["selected"] = len(out)
    anchor.info["strata"] = len(groups)
    anchor.info["weight_sum"] = round(sum(float(spec.weight) for spec in out), 9)
    anchor.info["deduped"] = deduped
    anchor.extend(out)
    return anchor




#: 难度分层的难度桶数（把全量池按「对基准候选的胜率」切成几档）
ANCHOR_DIFFICULTY_BUCKETS = 4


def calibrate_anchor_pool(specs, anchor, probes, scorer, seeded_budget):
    """用一小批基准候选「校准」锚点池：按**难度分层**补齐锚点，让锚点池的难度谱与全量池一致。

    为什么必须做（M3 调优实测，2026-12-06）：旧版模板扫榜在全量 30 条排位守阵上加权通吃 0.506、
    达到或超过 70% 覆盖 16/30；同一套打分器只在 14 条**特征分层**锚点上评估时，Top-1 只有 0.13、
    覆盖 1~2 条。原因：select_anchor_pool 按「模式 x 防御之力 x 骨架桶」分层，**完全不看难度**
    —— 抽出来的锚点整体偏难（或偏容易），搜索在这种失真的目标上优化，选出的阵在全量池上直接崩。

    做法：拿 probes（热启动/冷启动的少量候选）在**全量池**上跑 seeded_budget（1 颗种子），得到
    「每条守阵的平均胜率」作为难度信号，按难度分 ANCHOR_DIFFICULTY_BUCKETS 档；然后从每一档里
    补足锚点，使锚点池的**难度分布约等于全量池的难度分布**。已经在该档里的锚点保留（特征代表性
    不丢），只补缺的档。

    返回 (新锚点池, 校准记账)；probes 为空或预算不足时原样返回（不改变既有行为）。
    """
    from dataclasses import replace as _replace

    specs = list(specs or ())
    anchor = list(anchor or ())
    info = {"enabled": False, "probes": 0, "buckets": ANCHOR_DIFFICULTY_BUCKETS,
            "replaced": 0, "reason": None, "pool_difficulty": None,
            "anchor_difficulty": None}
    if not specs or not anchor or not probes:
        info["reason"] = "no_probes" if not probes else "no_defenders"
        return anchor, info
    try:
        results = list(scorer.score_batch(list(probes), specs, seeded_budget))
    except Exception as exc:                              # noqa: BLE001 - 校准失败不阻断
        _LOG.warning("锚点难度校准失败（沿用特征分层锚点）：%s", exc)
        info["reason"] = "score_failed:%s" % (type(exc).__name__,)
        return anchor, info
    difficulty = {}
    for result in results:
        for entry in (getattr(result, "per_defender", None) or ()):
            key = str(entry.get("defender_id") or "")
            value = entry.get("win_rate")
            if not key or not isinstance(value, (int, float)) or isinstance(value, bool):
                continue
            difficulty.setdefault(key, []).append(float(value))
    if not difficulty:
        info["reason"] = "no_per_defender"
        return anchor, info
    mean_of = dict((key, sum(values) / float(len(values)))
                   for key, values in difficulty.items())
    ordered = sorted(mean_of.items(), key=lambda item: (item[1], item[0]))
    total = len(ordered)
    buckets = max(1, min(ANCHOR_DIFFICULTY_BUCKETS, total))
    if buckets <= 1:
        edges = [ordered[-1][1]]
    else:
        edges = [ordered[min(total - 1, int(round(index * (total - 1) / float(buckets - 1))))][1]
                 for index in range(buckets)]

    def bucket_of(key):
        value = mean_of.get(key)
        if value is None:
            return None
        for index, edge in enumerate(edges):
            if value <= edge:
                return index
        return buckets - 1

    by_id = dict((str(getattr(spec, "defender_id", "")), spec) for spec in specs)
    pool_buckets = {}
    for key in mean_of:
        if key in by_id:
            pool_buckets.setdefault(bucket_of(key), []).append(by_id[key])
    if not pool_buckets:
        info["reason"] = "no_overlap"
        return anchor, info
    grand = float(sum(len(items) for items in pool_buckets.values()))
    want = {}
    for index in sorted(pool_buckets):
        share = float(len(pool_buckets[index])) / grand
        want[index] = max(1, int(round(share * len(anchor))))
    while sum(want.values()) > len(anchor):
        index = max(want, key=lambda key: (want[key], -key))
        if want[index] <= 1:
            break
        want[index] -= 1
    while sum(want.values()) < len(anchor):
        index = max(pool_buckets, key=lambda key: (len(pool_buckets[key]), -key))
        want[index] = want.get(index, 0) + 1
    anchor_buckets = {}
    for spec in anchor:
        index = bucket_of(str(getattr(spec, "defender_id", "")))
        if index is not None:
            anchor_buckets.setdefault(index, []).append(spec)
    chosen = []
    seen = set()
    for index in sorted(want):
        members = sorted(pool_buckets.get(index) or (),
                         key=lambda spec: (spec.rank if isinstance(spec.rank, int)
                                           and spec.rank > 0 else 10 ** 6,
                                           str(spec.defender_id)))
        if not members:
            continue
        kept = 0
        for spec in anchor_buckets.get(index, ()):
            if kept >= want[index]:
                break
            key = str(spec.defender_id)
            if key in seen:
                continue
            seen.add(key)
            chosen.append(spec)
            kept += 1
        for spec in members:
            if kept >= want[index]:
                break
            key = str(spec.defender_id)
            if key in seen:
                continue
            seen.add(key)
            chosen.append(spec)
            kept += 1
    if not chosen:
        info["reason"] = "empty_after_calibration"
        return anchor, info
    mass = dict((index, sum(max(0.0, float(getattr(spec, "weight", 1.0) or 0.0))
                            for spec in pool_buckets.get(index, ())))
                for index in want)
    grand_mass = sum(mass.values()) or 1.0
    own = {}
    for spec in chosen:
        index = bucket_of(str(spec.defender_id))
        own[index] = own.get(index, 0.0) + max(0.0, float(getattr(spec, "weight", 1.0) or 0.0))
    out = []
    for spec in chosen:
        index = bucket_of(str(spec.defender_id))
        target = mass.get(index, 0.0) / grand_mass
        base = max(0.0, float(getattr(spec, "weight", 1.0) or 0.0))
        value = (base / own.get(index, 0.0) * target) if own.get(index) else (
            target / max(1, sum(1 for item in chosen
                          if bucket_of(str(item.defender_id)) == index)))
        out.append(_replace(spec, weight=round(float(value), 9)))
    norm = sum(float(spec.weight) for spec in out) or 1.0
    out = [_replace(spec, weight=round(float(spec.weight) / norm, 9)) for spec in out]
    info.update({
        "enabled": True, "probes": len(probes), "replaced": len(out),
        "pool_difficulty": dict((str(index), len(pool_buckets.get(index, ())))
                                for index in sorted(pool_buckets)),
        "anchor_difficulty": dict((str(index), sum(
            1 for spec in out if bucket_of(str(spec.defender_id)) == index))
            for index in sorted(want)),
        "edges": [round(float(edge), 9) for edge in edges],
        "weight_sum": round(sum(float(spec.weight) for spec in out), 9),
    })
    pool = AnchorPool(out, info)
    return pool, info

# ---------------------------------------------------------------- 互补阵容包（贪心最大覆盖）

def candidate_win_rates(entry, defenders):
    """候选 → 逐守阵胜率序列（与 defenders 等长；缺条目按 0 计）。

    接受三种形态：ScoreResult、{"score": ScoreResult}、或已经算好的
    {"per_defender": [...]} / {"win_rates": [...]}。
    """
    count = len(defenders or ())
    if entry is None:
        return [0.0] * count
    if isinstance(entry, dict) and entry.get("win_rates") is not None:
        values = entry.get("win_rates")
        if isinstance(values, dict):
            return [float(values.get(str(getattr(spec, "defender_id", "")), 0.0) or 0.0)
                    for spec in defenders or ()]
        rates = [float(value or 0.0) for value in values]
        if len(rates) < count:
            rates.extend([0.0] * (count - len(rates)))
        return rates[:count]
    source = entry.get("score") if isinstance(entry, dict) else entry
    if source is None and isinstance(entry, dict):
        source = entry
    rows, _weights = defender_series(source, defenders)
    return [row["win_rate"] for row in rows]


def _candidate_label(entry, index):
    """候选的展示标签（label > 阵型代码前缀 > 序号）。"""
    if isinstance(entry, dict):
        label = entry.get("label")
        if label:
            return str(label)
        code = entry.get("formation_code") or entry.get("code")
        if code:
            return str(code)[:18]
    return "#%d" % (index + 1)


def _candidate_code(entry):
    """候选的阵型代码（dict 与 ScoreResult 都认）。"""
    if isinstance(entry, dict):
        return entry.get("formation_code") or entry.get("code")
    return getattr(entry, "code", None)


def select_portfolio(candidates_with_scores, defenders, k=PORTFOLIO_DEFAULT,
                     threshold=COVERAGE_THRESHOLD, weight_mode="weighted"):
    """贪心最大集合覆盖组合器：从精评候选里挑出 2~3 套**互补**进攻阵。

    选择规则（每一轮都重算，直到选满 k 套或没有提升）：

    - **首选**新增 >= threshold 覆盖数最多的候选（把「哪套都能打 70%」的守阵尽量都盖到）；
    - 并列时看**联合 Oracle 加权胜率**的边际增益 sum_i w_i * max_{c in S} wr(c, d_i)；
    - 再并列按候选原顺序（确定性）。

    为什么覆盖优先：验收口径是「3 套互补包的 Oracle 联合覆盖率比单套最佳高多少个百分点」，
    纯加权 Oracle 会被高权重（名次最靠前）的少数守阵带偏，挑出 3 套结构雷同的阵容。
    threshold=None 时退化为纯加权 Oracle 贪心。

    返回结构化结果：selected / single_best_weighted_wr / portfolio_oracle_weighted_wr /
    single_best_coverage_70 / portfolio_oracle_coverage_70 / coverage_gain_pp /
    oracle_gain_pp / per_defender_best。
    """
    items = list(candidates_with_scores or ())
    specs = list(defenders or ())
    limit = max(0, int(k if k is not None else PORTFOLIO_DEFAULT))
    total = len(specs)
    use_weights = str(weight_mode or "weighted").lower() != "uniform"
    if specs and use_weights:
        weights = pool_weights(specs)
    elif specs:
        weights = [1.0 / float(total)] * total
    else:
        weights = []
    weight_sum = sum(weights) or 1.0
    rates = [candidate_win_rates(entry, specs) for entry in items]
    hit = float(COVERAGE_THRESHOLD if threshold is None else threshold)
    use_coverage = threshold is not None

    def covered(vector):
        return [1 if value >= hit else 0 for value in vector]

    def weighted(vector):
        return sum(weights[position] * vector[position]
                   for position in range(min(total, len(vector)))) / weight_sum

    singles = [weighted(vector) for vector in rates]
    single_best = max(singles) if singles else 0.0
    single_best_index = singles.index(single_best) if singles else None
    if single_best_index is not None and total:
        single_best_coverage = sum(covered(rates[single_best_index])) / float(total)
    else:
        single_best_coverage = 0.0
    selected = []
    coverage = [0] * total
    oracle_vector = [0.0] * total
    entries = []
    pending = list(range(len(items)))
    while len(selected) < limit and pending:
        base_weighted = weighted(oracle_vector)
        base_coverage = sum(coverage)
        best = None
        for index in pending:
            union_coverage = [max(coverage[position], covered(rates[index])[position])
                              for position in range(total)]
            union_oracle = [max(oracle_vector[position], rates[index][position])
                            for position in range(total)]
            new_hits = sum(union_coverage) - base_coverage
            gain = weighted(union_oracle) - base_weighted
            if use_coverage:
                key = (new_hits, round(gain, 9))
            else:
                key = (round(gain, 9), new_hits)
            if best is None or key > best[0]:
                best = (key, index, union_coverage, union_oracle, new_hits, gain)
        if best is None:
            break
        _key, index, union_coverage, union_oracle, new_hits, gain = best
        if selected and new_hits <= 0 and gain <= 0:
            break
        previous = list(selected)
        selected.append(index)
        pending.remove(index)
        coverage = union_coverage
        oracle_vector = union_oracle
        own_covered = [position for position in range(total)
                       if covered(rates[index])[position]]
        unique = [position for position in own_covered
                  if not any(covered(rates[other])[position] for other in previous)]
        entries.append({
            "rank": len(selected),
            "index": index,
            "label": _candidate_label(items[index], index),
            "formation_code": _candidate_code(items[index]),
            "weighted_win_rate": round(singles[index], 9),
            "coverage_70": round(len(own_covered) / float(total), 9) if total else 0.0,
            "coverage_70_count": int(len(own_covered)),
            "marginal_coverage_gain": int(new_hits),
            "marginal_oracle_gain_pp": round(100.0 * gain, 6),
            "oracle_weighted_wr_after": round(weighted(oracle_vector), 9),
            "coverage_70_after": (round(sum(coverage) / float(total), 9)
                                  if total else 0.0),
            "unique_cover_count": len(unique),
            "target_defenders": [
                {"defender_id": specs[position].defender_id,
                 "label": specs[position].label,
                 "win_rate": round(rates[index][position], 9)}
                for position in unique[:8]],
        })
    per_defender_best = []
    for position in range(total):
        best_rank = None
        best_value = -1.0
        for rank, index in enumerate(selected, 1):
            value = rates[index][position]
            if value > best_value:
                best_rank, best_value = rank, value
        per_defender_best.append({
            "defender_id": specs[position].defender_id,
            "label": specs[position].label,
            "weight": round(weights[position], 9),
            "win_rate": round(max(0.0, best_value), 9),
            "best_rank": best_rank,
            "covered": bool(best_value >= hit),
        })
    portfolio_coverage = (sum(coverage) / float(total)) if total else 0.0
    portfolio_weighted = weighted(oracle_vector)
    return {
        "k": int(limit),
        "selected_count": len(selected),
        "threshold": hit,
        "weight_mode": str(weight_mode or "weighted"),
        "candidates": len(items),
        "opponents": total,
        "selected": entries,
        "single_best_index": single_best_index,
        "single_best_label": (_candidate_label(items[single_best_index], single_best_index)
                              if single_best_index is not None else None),
        "single_best_code": (_candidate_code(items[single_best_index])
                             if single_best_index is not None else None),
        "single_best_weighted_wr": round(float(single_best), 9),
        "portfolio_oracle_weighted_wr": round(float(portfolio_weighted), 9),
        "single_best_coverage_70": round(float(single_best_coverage), 9),
        "portfolio_oracle_coverage_70": round(float(portfolio_coverage), 9),
        "single_best_coverage_70_count": int(round(single_best_coverage * total)),
        "portfolio_oracle_coverage_70_count": int(sum(coverage)),
        "coverage_gain_pp": round(100.0 * (portfolio_coverage - single_best_coverage), 6),
        "oracle_gain_pp": round(100.0 * (portfolio_weighted - single_best), 6),
        "per_defender_best": per_defender_best,
    }


__all__ = ["DefenderSpec", "SingleDefenderObjective", "MetaPoolObjective",
           "AnchorPool", "pool_weights", "coverage_ratio", "tail_score",
           "pool_metrics", "defender_series", "defender_races", "defender_stratum",
           "select_anchor_pool", "select_portfolio", "candidate_win_rates",
           "calibrate_anchor_pool", "ANCHOR_DIFFICULTY_BUCKETS",
           "COVERAGE_THRESHOLD", "TAIL_RATIO", "DEFAULT_MAX_ROUNDS_REF",
           "ANCHOR_POOL_DEFAULT", "PORTFOLIO_DEFAULT", "SKELETON_BUCKETS"]
