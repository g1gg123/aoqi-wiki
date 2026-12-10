# -*- coding: utf-8 -*-
"""统一评估打分器（第 3 层）：复用 `recommend_eval` 的 EvalPool + DefenderCache + 统计口径。

设计规格：`docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md` §3 / §4.4 / §6 M2。

**为什么要这一层**：第 2 层（`pymoo`）只关心「给我一批候选 → 返回一批分数」，不该知道
仿真怎么跑、缓存怎么放、惩罚怎么算。把这三件事收在 `LineupScorer` 协议后面，计划 2 的
深度学习代理模型（`SurrogateScorer`）与「代理海选 + 模拟器精评」（`HybridScorer`）就能
**热插拔**，求解器代码一行不改。

三种实现（M2 只落地第一种）：

1. `SimulatorScorer`：复用 `recommend_eval.EvalPool`（多进程 + 共享内存上下文）与
   `DefenderCache`（每守阵只装配一次敌方），逐场结果按 `(defender_id, signature, seed)`
   做**内存级缓存**，合并后统一走 `aggregate_runs` + `rank_score`。零重复造轮子，与
   `recommend.py` 的评分口径 100% 同源。
2. `SurrogateScorer`（计划 2 挂点）：`predict_fn(genomes, defenders)` → `(预测胜率, 不确定度)`。
3. `HybridScorer`（计划 2 主力模式）：代理模型批量海选 → 按 `UCB = 预测 + beta × 不确定度`
   选 Top-K → 送 `SimulatorScorer` 真跑校验，`on_verified(results)` 回调写经验池。

**防 Reward Hacking 红线**：本模块**不自己算分**——胜率、Wilson 区间、稳定性惩罚全部由
`recommend_eval.aggregate_runs` / `rank_score` 产出，因此 `RUNAWAY_ACTIONS_PER_TURN = 5`
硬护栏、`unsupported` / `error` / `max_round` / `speed_borderline` 四项惩罚与旧版逐位相同。
任何绕过这一层的打分都必须视为破坏红线。

**纯内存约束**：本模块只在内存里缓存逐场统计，不写任何文件。

**Python 3.8 语法红线**：不写运行时 `list[int]`、不用 `match` / `str.removeprefix`。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .genome import LineupGenome, genome_to_code

_LOG = logging.getLogger(__name__)

#: 缓存里「没有这个键」的哨兵（`None` 是合法值：代码生成失败也要记住，避免反复重试）
_MISSING = object()


# ---------------------------------------------------------------- 数据契约

@dataclass(frozen=True)
class EvalBudget:
    """一次批量打分的预算：跑哪些种子、回合上限、属于哪个阶段。

    `stage` 只用于计时与诊断分桶（`search` / `fine` / `holdout`），不参与任何分数计算——
    同一批 `seeds` 在不同 stage 下必然得到逐位相同的统计。
    """

    seeds: Tuple[int, ...] = ()
    max_rounds: Optional[int] = None
    stage: str = "search"

    def normalized(self) -> "EvalBudget":
        """种子去重保序、转 int（同一批种子换个顺序不应该变成另一份预算）。"""
        seen: List[int] = []
        for seed in self.seeds or ():
            value = int(seed)
            if value not in seen:
                seen.append(value)
        return EvalBudget(seeds=tuple(seen), max_rounds=self.max_rounds, stage=self.stage)


@dataclass
class ScoreResult:
    """一套候选在一个或多个守阵上的实测评分（字段与设计规格 §4.4 一一对应）。

    `stats` 是 `recommend_eval.aggregate_runs` 的原样产物（含 `stability_penalty` 分项），
    `per_defender` 是多守阵模式下逐守阵的明细（单守阵时长度 1）。
    """

    genome: Any = None
    code: Optional[str] = None
    signature: str = ""
    stats: Dict[str, Any] = field(default_factory=dict)
    rank_score: float = 0.0
    robustness: float = 0.0
    win_rate: float = 0.0
    wilson_lower: float = 0.0
    wilson_upper: float = 0.0
    first_side_rate: Optional[float] = None
    avg_rounds: Optional[float] = None
    worst_alive: Optional[int] = None
    speed_margin: Optional[float] = None
    runaway_rate: float = 0.0
    unsupported_avg: float = 0.0
    errors: int = 0
    uncertainty: float = 0.0
    source: str = "simulator"
    per_defender: Tuple[Dict[str, Any], ...] = ()
    #: 打满回合（20 回合平局 = 攻方判负）的场次比例：目标是 0，反平局调度靠它识别僵局。
    max_round_rate: float = 0.0
    #: 破阵进度（anti-draw，2026-12-08）：`0.6 * 击杀率 + 0.4 * 掉血率`，
    #: 全 0 胜平局高原里唯一的连续梯度信号；拿不到终局快照时 None（不拿 0 冒充）。
    progress_score: Optional[float] = None
    #: 塑造分（受控、严格小于半个胜场）：进化目标 f1 里加的那一点点平滑梯度。
    shaping_bonus: float = 0.0

    # ---- 视图 ----

    def is_valid(self) -> bool:
        """有没有有效场次（全报错 / 没跑过时为 False）。"""
        return bool((self.stats or {}).get("valid"))

    def row(self) -> Dict[str, Any]:
        """`recommend_eval.sort_key` 认的行结构（`signature` + `stats` + `rank_score`）。"""
        stats = dict(self.stats or {})
        # 反平局字段必须出现在行上（`sort_key` 从 `stats` 读它们；这里补齐单守阵路径
        # 里 ScoreResult 才有的值，保证「行结构」与「对象字段」逐位一致）。
        stats.setdefault("max_round_rate", float(self.max_round_rate or 0.0))
        if self.progress_score is not None:
            stats.setdefault("progress_score", float(self.progress_score))
        stats.setdefault("shaping_bonus", float(self.shaping_bonus or 0.0))
        return {"signature": self.signature,
                "code": self.code,
                "stats": stats,
                "rank_score": float(self.rank_score or 0.0),
                "source": "search"}


def robustness_of(stats, team_size=6, max_rounds_ref=20.0):
    """稳健性指标（设计规格 §4.3 的次目标 f2，值域约 `[0, 1]`）。

    `0.50 × 先手率 + 0.30 × 归一化最低存活 + 0.20 × 回合效率`：

    - 先手率高 = 不必靠后手翻盘（引擎里后手方要先吃一轮伤害）；
    - `worst_alive` 高 = 最差的一局也没被团灭（防崩盘下限）；
    - `avg_rounds` 短 = 赢得干脆（拖满回合在引擎里按挑战方负处理，且吃僵局惩罚）。

    任一分量缺失（None）时按 0 计——**不猜**：拿不到先手信息就是没有先手证据，
    不能拿 0.5 冒充「一般般」。
    """
    stats = stats or {}
    first = stats.get("first_side_rate")
    first_value = (float(first)
                   if isinstance(first, (int, float)) and not isinstance(first, bool)
                   else 0.0)
    alive = stats.get("worst_alive")
    size = max(1, int(team_size or 1))
    alive_value = (min(1.0, float(alive) / float(size))
                   if isinstance(alive, (int, float)) and not isinstance(alive, bool)
                   else 0.0)
    rounds = stats.get("avg_rounds")
    ref = float(max_rounds_ref or 20.0)
    rounds_value = (max(0.0, 1.0 - float(rounds) / ref)
                    if isinstance(rounds, (int, float)) and not isinstance(rounds, bool)
                    else 0.0)
    # **权重口径不变**（0.50 / 0.30 / 0.20，锁在 `test_robustness_range_and_weights`）：
    # `robustness` 是展示给用户的「稳健性」单一数值，改权重会让同一套阵容的历史稳健性
    # 与新结果不可比。
    #
    # Phase 2B 的「饱和局区分度」改在**排序键**里做（`recommend_eval.sort_key` 的
    # `speed_margin` 一级）：今日 51% 的求解出现 p=1.00 饱和时，排名靠 sort_key 决出，
    # 那里加上速度裕度就够，不需要动这个展示口径。
    return (0.50 * first_value + 0.30 * max(0.0, alive_value)
            + 0.20 * min(1.0, rounds_value))


#: 多守阵合并时要取「最大值」的单回合峰值字段（`runaway_headroom` 由合并后的最大值反算）。
_MAX_STATS_FIELDS = ("max_actions_per_turn", "max_turns_per_round", "max_psychic_per_round")


def _weighted_average(per_defender, weights, weight_sum, name):
    """按守阵权重加权平均某个字段；一个证据都没有时返回 None（不拿 0 冒充）。"""
    if weight_sum <= 0:
        return None
    acc = 0.0
    seen = False
    for item, weight in zip(per_defender, weights):
        value = (item.get("stats") or {}).get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            acc += weight * float(value)
            seen = True
    return (acc / weight_sum) if seen else None


def _max_stat(per_defender, name):
    """多守阵取最大值（缺字段按 0，与 `aggregate_runs` 的单守阵缺省口径一致）。"""
    values = [int((item.get("stats") or {}).get(name) or 0) for item in per_defender]
    return max(values) if values else 0


def merged_penalty_stats(per_defender, weights, weight_sum, merged, speed_margin):
    """多守阵 → `stability_penalty` 的加权输入（Phase 2 修复 2，2026-12-09）。

    旧写法把 `per_defender[0]["stats"]["stability_penalty"]` 直接当合并结果，而
    `rank_score` / `wilson_lower` 走多守阵加权，于是核心等式
    `rank_score == wilson_lower - stability_penalty["total"]` 被打破（实测偏差 0.02）。
    这里把各分项还原到「同一个守阵池」的加权口径：报错率、不支持机制、打满回合、
    刷分率、团灭风险全部按权重合并；速度临界项由**合并后的 speed_margin**重算，
    保证 `speed_margin` / `speed_risk` / `speed_borderline` 三者同口径。
    """
    total = _weighted_average(per_defender, weights, weight_sum, "total")
    total_count = int(round(total)) if total is not None else 0
    wipe_hits = _weighted_average(per_defender, weights, weight_sum, "wipe_hits")
    return {
        "total": total_count,
        "errors": _weighted_average(per_defender, weights, weight_sum, "errors"),
        "unsupported_avg": float(merged.get("unsupported_avg") or 0.0),
        "max_round_rate": float(merged.get("max_round_rate") or 0.0),
        "max_round_hits": _weighted_average(per_defender, weights, weight_sum, "max_round_hits"),
        "runaway_rate": float(merged.get("runaway_rate") or 0.0),
        "wipe_hits": wipe_hits,
        # `wipe_rate` 与 `wipe_hits` 必须同口径（有 hits 时按 hits/total），
        # 不能直接继承第 1 条守阵的比例。
        "wipe_rate": (wipe_hits / float(total_count)
                      if (wipe_hits is not None and total_count > 0) else None),
        "worst_alive": merged.get("worst_alive"),
        "speed_margin": speed_margin,
    }


# ---------------------------------------------------------------- 协议

try:                                                    # Python 3.8+
    from typing import Protocol
except ImportError:                                     # pragma: no cover - 3.7 及更早
    Protocol = object                                    # type: ignore


class LineupScorer(Protocol):                           # pragma: no cover - 协议无实现
    """打分器协议：批量返回每个候选的实测/预测评分、区间与诊断指标。"""

    def score_batch(self, genomes, defenders, budget):
        """批量打分（同一次调用内的候选共享同一批种子，结果可直接横向比较）。"""
        ...

# ---------------------------------------------------------------- 模拟器打分器

class SimulatorScorer(object):
    """真实引擎打分器：复用 `EvalPool` + `DefenderCache`，逐场结果做内存级缓存。

    **两级缓存**：

    1. `(defender_id, signature, seed, max_rounds)` → 单场轻量结果。进化过程里同一套阵容
       可能跨代被反复提到（精英保留 / 交叉回退），这一层直接挡住重复仿真；
    2. `(defender_id, signature, seeds, max_rounds)` → 完整 `ScoreResult`。同一批种子的
       重复打分连 `aggregate_runs` 都不用重算。

    `sim_calls` 只统计**真的丢进引擎**的场次（缓存复用不计），`cache_hits` 统计被缓存挡掉
    的场次——两者之和恒等于「候选 × 种子 × 守阵」里已请求的部分，A/B 同预算对标就靠这两个数。
    """

    def __init__(self, context, defenders, workers=1, mode=None, bans=None,
                 model=None, pool_factory=None, max_sim_calls=None, progress=None,
                 team_size=6, max_rounds_ref=20.0, code_fn=None):
        if not context or "src" not in context:
            raise ValueError("SimulatorScorer 需要 recommend_eval.load_context() 的返回值")
        self.context = context
        self.src = context["src"]
        self.roster = context["roster"]
        self.defenders = list(defenders or ())
        self.workers = max(1, int(workers or 1))
        self.mode = mode
        self.bans = bans
        self.model = model
        #: 基因 → 阵型代码的转换器（缺省用 `genome_to_code`；runner 会传入带本体归一的版本）
        self.code_fn = code_fn
        self.team_size = max(1, int(team_size or 6))
        self.max_rounds_ref = float(max_rounds_ref or 20.0)
        self.progress = progress or (lambda *_a, **_k: None)
        self.max_sim_calls = None if max_sim_calls is None else max(0, int(max_sim_calls))
        self._pool_factory = pool_factory
        #: 真实执行的仿真场次（A/B 同预算审计口径）
        self.sim_calls = 0
        #: 被内存缓存挡掉、没有真的跑引擎的场次
        self.cache_hits = 0
        #: 因为**搜索期预算耗尽**而整场跳过的次数（P1-6）。
        #:
        #: 旧口径把这些场次也记进 `cache_hits`，于是「命中缓存」这个审计数字被预算截断
        #: 污染——A/B 同预算对照时看不出「到底是复用省了场次，还是被预算砍掉了」。
        self.budget_skipped = 0
        #: holdout 阶段单独计数（不混入搜索期的 `sim_calls`，保证两边审计都准确）
        self.holdout_sim_calls = 0
        #: 代码生成失败的候选数（不计入 sim_calls，但报告要如实说）
        self.code_errors = 0
        #: 阶段二 A3 早停记账：探针后跳过的剩余种子仿真场次汇总（仅进化/粗筛阶段）。
        self.sim_calls_saved = 0
        self.early_stopped = 0
        self._runs = {}
        self._codes = {}
        self._code_errors = {}
        self._results = {}
        self._states = {}
        self.build_seconds = 0.0

    # ---- 生命周期 ----

    def close(self):
        """关闭全部守阵的 Worker 池与共享内存（重复调用安全）。"""
        for state in self._states.values():
            pool = state.get("pool")
            if pool is not None:
                try:
                    pool.close()
                except Exception:                      # noqa: BLE001 - 收尾不能抛
                    _LOG.warning("关闭评估池失败", exc_info=True)
        self._states = {}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    # ---- 守阵状态（每守阵一条：DefenderCache + EvalPool）----

    def _state_of(self, defender):
        """某个守阵的（缓存, 进程池）；第一次用到时才装配，避免白付装配成本。"""
        key = str(defender.defender_id)
        state = self._states.get(key)
        if state is not None:
            return state
        from .. import recommend_eval as eval_mod

        started = time.perf_counter()
        cache = eval_mod.DefenderCache(self.context, defender.opponent,
                                      defender.scene_name, mode=self.mode)
        config = eval_mod.worker_config(
            cache_dir=self.context.get("cache_dir"),
            program_dir=self.context.get("program_dir"),
            roster_path=self.context.get("roster_path"),
            opponent=defender.opponent, scene_name=defender.scene_name,
            affix=None, offline=bool(self.context.get("offline", True)),
            mode=self.mode, bans=self.bans)
        # 多守阵共享池（M3）：工厂要能认出「这是哪条守阵」，否则共享池无法给每个 Worker
        # 懒建对应的 DefenderCache。EvalPool 自己不认识这些键（多余键无害）。
        config = dict(config, defender_spec=defender, defender_id=key,
                      scene_name=defender.scene_name, mode=self.mode)
        factory = self._pool_factory or eval_mod.EvalPool
        pool = factory(config, self.workers)
        if self.workers <= 1:
            pool.use_context(self.context, cache, mode=self.mode, bans=self.bans)
        else:
            pool.share_context(self.context)
            pool.prepare()
        state = {"cache": cache, "pool": pool, "defender": defender,
                 "seconds": time.perf_counter() - started}
        self._states[key] = state
        self.build_seconds += state["seconds"]
        return state

    # ---- 打分 ----

    def score_batch(self, genomes, defenders=None, budget=None):
        return self._score_batch_impl(genomes, defenders, budget)

    def _score_batch_impl(self, genomes, defenders=None, budget=None):
        budget = (budget or self.default_budget()).normalized()
        if len(budget.seeds) >= 4 and str(budget.stage or "") == "search":
            return self._score_with_early_stop(genomes, defenders, budget)
        return self._score_batch_full(genomes, defenders, budget)

    def _score_with_early_stop(self, genomes, defenders, budget):
        targets = list(defenders or self.defenders)
        n_def = max(1, len(targets))
        probe = EvalBudget(seeds=tuple(budget.seeds[:2]), max_rounds=budget.max_rounds, stage=budget.stage)
        probed = self._score_batch_full(genomes, defenders, probe)
        stop_flags = [_should_early_stop(r) for r in probed]
        for flag in stop_flags:
            if flag:
                self.early_stopped += 1
                self.sim_calls_saved += (len(budget.seeds) - 2) * n_def
        if not any(stop_flags):
            return self._score_batch_full(genomes, defenders, budget)
        survivors = [g for g, f in zip(genomes or (), stop_flags) if not f]
        full = self._score_batch_full(survivors, defenders, budget) if survivors else []
        out = []
        pos = 0
        for result, flag in zip(probed, stop_flags):
            if flag:
                out.append(result)
            else:
                out.append(full[pos]); pos += 1
        return out

    def _score_batch_full(self, genomes, defenders=None, budget=None):
        targets = list(defenders or self.defenders)
        if not targets:
            raise ValueError("SimulatorScorer 需要至少一个 DefenderSpec")
        if not budget.seeds:
            raise ValueError("EvalBudget.seeds 不能为空")
        genomes = [genome.canonical() for genome in (genomes or ())]
        if not genomes:
            return []
        prepared = [self._prepare(genome) for genome in genomes]
        # 多守阵共享池：一次 submit 跑完所有 (候选 x 守阵) 组合（P1-8）
        if not self._run_flat(targets, prepared, budget):
            for defender in targets:
                self._run_defender(defender, prepared, budget)
        out = []
        for position, item in enumerate(prepared):
            signature, code, error, _affix = item
            out.append(self._result_of(genomes[position], signature, code, error,
                                       targets, budget))
        return out

    def default_budget(self):
        """默认预算（`engine_pymoo` 总会显式给预算；这里只给交互式调用兜底）。"""
        return EvalBudget(seeds=(0,))

    # ---- 批调度 / 预算辅助 ----

    @staticmethod
    def _holdout_budget(budget):
        """是不是 holdout 阶段：该阶段**不受搜索期 max_sim_calls 截断**。

        holdout 是独立验证，绝不能因为搜索期用满配额就静默跑 0 场——那样「独立验证」
        这一整块会变成空的假数，A/B 对照也就无从谈起（P1-6）。
        """
        return str(getattr(budget, "stage", "") or "") == "holdout"

    def _count_call(self, budget):
        """记一次真实仿真：holdout 单独计（holdout_sim_calls），不混入搜索期 sim_calls。"""
        if self._holdout_budget(budget):
            self.holdout_sim_calls += 1
        else:
            self.sim_calls += 1

    def _evaluate(self, pool, jobs, budget):
        """提交一批 job 给池，并按 index 建回包索引（兼容 dict / 序列两种回包）。"""
        replies = pool.evaluate(jobs, stage=budget.stage)
        if isinstance(replies, dict):
            return replies
        out = {}
        for reply in replies or ():
            if isinstance(reply, dict):
                out[reply.get("index")] = reply
        return out

    def _prepare(self, genome):
        """基因 → (签名, 阵型代码, 失败原因, 阵型加成)；代码只生成一次。"""
        signature = genome.signature()
        affix = int(genome.affix or 0)
        cached = self._codes.get(signature, _MISSING)
        if cached is not _MISSING:
            return signature, cached, self._code_errors.get(signature), affix
        code = None
        error = None
        try:
            code = self._code_of(genome)
        except Exception as exc:                       # noqa: BLE001 - 单套失败不拖垮整批
            error = "阵型代码生成失败：%s：%s" % (type(exc).__name__, exc)
            self.code_errors += 1
        self._codes[signature] = code
        if error:
            self._code_errors[signature] = error
        return signature, code, error, affix

    def _code_of(self, genome):
        """基因 → 官方阵型代码（`code_fn` > 约束模型 > 默认转换，三级回落）。"""
        if self.code_fn is not None:
            return self.code_fn(genome)
        if self.model is not None:
            return self.model.code_of(genome)
        return genome_to_code(genome, self.roster, self.src)

    def _run_defender(self, defender, prepared, budget):
        """把某个守阵上缺失的场次一次性提交给进程池。"""
        seeds = tuple(int(seed) for seed in budget.seeds)
        limit = budget.max_rounds
        defender_id = str(defender.defender_id)
        jobs = []
        pending = {}
        # 本批已经排进任务的场次数：`sim_calls` 要等回包才增加，不能拿它算剩余预算，
        # 否则同一批里每个 job 都会以为自己还有满额预算（实测会超发一倍）。
        queued = 0
        for index, item in enumerate(prepared):
            signature, code, error, affix = item
            if error or code is None:
                continue
            missing = []
            for seed in seeds:
                if (defender_id, signature, int(seed), limit) in self._runs:
                    self.cache_hits += 1
                else:
                    missing.append(int(seed))
            if not missing:
                continue
            if self.max_sim_calls is not None and not self._holdout_budget(budget):
                room = self.max_sim_calls - self.sim_calls - queued
                if room <= 0:
                    # 硬预算耗尽：剩下的场次不跑（统计里自然缺这些种子，绝不虚报胜率）
                    # 预算截断单独记账：混进 cache_hits 会把「复用省下的场次」这个审计
                    # 数字污染掉（P1-6）
                    self.budget_skipped += len(missing)
                    continue
                missing = missing[:room]
            queued += len(missing)
            jobs.append({"index": index, "code": code, "affix": affix,
                         "seeds": missing, "max_rounds": limit})
            pending[index] = (signature, missing)
        if not jobs:
            return
        pool = self._state_of(defender)["pool"]
        replies = self._evaluate(pool, jobs, budget)
        for index, (signature, missing) in pending.items():
            reply = replies.get(index) or {}
            by_seed = {}
            for run in (reply.get("runs") or ()):
                seed = run.get("seed")
                if isinstance(seed, bool) or not isinstance(seed, int):
                    continue
                by_seed[int(seed)] = run
            for seed in missing:
                run = by_seed.get(int(seed))
                if run is None:
                    continue
                self._runs[(defender_id, signature, int(seed), limit)] = run
                self._count_call(budget)

    def _result_of(self, genome, signature, code, error, defenders, budget):
        """把缓存里的逐场结果折算成 `ScoreResult`（多守阵时按权重加权）。"""
        from .. import recommend_eval as eval_mod

        seed_key = tuple(int(seed) for seed in budget.seeds)
        per_defender = []
        weights = []
        weighted = {}
        total_weight = 0.0
        speed_weight = 0.0
        speed_weighted = 0.0
        for defender in defenders:
            defender_id = str(defender.defender_id)
            runs = []
            for seed in seed_key:
                run = self._runs.get((defender_id, signature, int(seed), budget.max_rounds))
                if run is not None:
                    runs.append(run)
            stats = eval_mod.aggregate_runs(runs)
            item = {
                "defender_id": defender_id,
                "label": getattr(defender, "label", None),
                "weight": float(getattr(defender, "weight", 1.0) or 1.0),
                "stats": stats,
                "rank_score": float(stats.get("rank_score") or 0.0),
                "win_rate": float(stats.get("win_rate") or 0.0),
                "wilson_lower": float(stats.get("wilson_lower") or 0.0),
                "wilson_upper": float(stats.get("wilson_upper") or 0.0),
                "first_side_rate": stats.get("first_side_rate"),
                "avg_rounds": stats.get("avg_rounds"),
                "worst_alive": stats.get("worst_alive"),
                "speed_margin": stats.get("speed_margin"),
                "max_round_rate": float(stats.get("max_round_rate") or 0.0),
                "progress_score": stats.get("progress_score"),
                "shaping_bonus": float(stats.get("shaping_bonus") or 0.0),
                "runaway_rate": float(stats.get("runaway_rate") or 0.0),
                "unsupported_avg": float(stats.get("unsupported_avg") or 0.0),
                "errors": int(stats.get("errors") or 0),
                "valid": int(stats.get("valid") or 0),
                "total": int(stats.get("total") or 0),
            }
            weight = max(0.0, float(item.get("weight") or 0.0)) or 1.0
            total_weight += weight
            weights.append(weight)
            # 反平局（2026-12-08）：`max_round_rate` / `progress_score` / `shaping_bonus`
            # 同样按守阵权重加权；`progress_score` 为 None 的守阵不参与加权（不拿 0 冒充）。
            # Phase 2 修复 2（2026-12-09）：`speed_margin` **不在这里**按全部守阵合并 ——
            # 没速度证据（None）的守阵必须从分母里剔除，否则 [None, 82] 会被稀释成 41
            # （safe 误判成 borderline）。它单独累计，见下面的 merged_speed_margin。
            for name in ("rank_score", "win_rate", "wilson_lower", "wilson_upper",
                         "runaway_rate", "unsupported_avg", "errors",
                         "first_side_rate", "avg_rounds", "worst_alive",
                         "max_round_rate", "progress_score", "shaping_bonus"):
                value = item.get(name)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    weighted[name] = weighted.get(name, 0.0) + weight * float(value)
            margin = item.get("speed_margin")
            if isinstance(margin, (int, float)) and not isinstance(margin, bool):
                speed_weight += weight
                speed_weighted += weight * float(margin)
            per_defender.append(item)
        weight_sum = total_weight or 1.0
        merged = dict((name, value / weight_sum) for name, value in weighted.items())
        # 合并后的全队速度差：只按**有证据**的守阵权重和做分母；全无证据时保持 None。
        merged_speed_margin = (speed_weighted / speed_weight) if speed_weight > 0 else None
        if merged_speed_margin is None:
            merged.pop("speed_margin", None)
        else:
            merged["speed_margin"] = merged_speed_margin

        stats_merged = {}
        if per_defender:
            stats_merged = dict(per_defender[0].get("stats") or {})
            stats_merged["per_defender"] = [dict(item) for item in per_defender]
            stats_merged["weighted"] = {
                "rank_score": round(float(merged.get("rank_score", 0.0)), 9),
                "win_rate": round(float(merged.get("win_rate", 0.0)), 9),
                "wilson_lower": round(float(merged.get("wilson_lower", 0.0)), 9),
            }
            # **多守阵 robustness 必须用加权 merged 口径**（P1-9）：旧写法直接拿
            # per_defender[0]["stats"] 去算，于是「先手率 / 最低存活 / 回合效率」
            # 只反映第 1 条守阵，环境池模式下稳健性指标被单条守阵绑架。
            # 三条分量缺失（None）时不补值——拿不到先手证据就是没有证据，不拿 0.5 冒充。
            if len(per_defender) > 1:
                for name in ("first_side_rate", "worst_alive", "avg_rounds", "speed_margin"):
                    if name in weighted:
                        stats_merged[name] = round(float(merged.get(name) or 0.0), 9)
                    else:
                        stats_merged.pop(name, None)
                # 反平局字段同样走加权口径：多守阵下「平均破阵进度」与「平均平局率」
                # 必须反映整片守阵池，而不是被第 1 条守阵绑架。
                for name in ("max_round_rate", "progress_score", "shaping_bonus"):
                    if name in weighted:
                        stats_merged[name] = round(float(merged.get(name) or 0.0), 9)
                    else:
                        stats_merged.pop(name, None)
                # ---- Phase 2 修复 2（2026-12-09）：多守阵下把「合并口径」补全 ----
                # 1) 速度：分母只算有证据的守阵；speed_risk 必须由合并后的 margin 推出。
                stats_merged["speed_margin"] = merged_speed_margin
                stats_merged["speed_risk"] = eval_mod.speed_risk_of(merged_speed_margin)
                # 2) 稳定性惩罚按守阵权重合并，并让核心等式严格成立：
                #    rank_score == wilson_lower - stability_penalty["total"]（误差 < 1e-9）。
                penalty_stats = merged_penalty_stats(per_defender, weights, weight_sum,
                                                     merged, merged_speed_margin)
                penalty = eval_mod.stability_penalty(penalty_stats)
                stats_merged["stability_penalty"] = penalty
                # wilson_lower 不做 9 位四舍五入：rank_score 直接由它减 total 得到，
                # 保留原值才能让 `rank_score == wilson_lower - total` 逐位成立（误差 0）。
                stats_merged["wilson_lower"] = float(merged.get("wilson_lower", 0.0))
                stats_merged["wilson_upper"] = round(float(merged.get("wilson_upper", 0.0)), 9)
                stats_merged["win_rate"] = round(float(merged.get("win_rate", 0.0)), 9)
                stats_merged["runaway_rate"] = round(float(merged.get("runaway_rate", 0.0)), 9)
                stats_merged["unsupported_avg"] = round(
                    float(merged.get("unsupported_avg", 0.0)), 9)
                merged_rank = float(stats_merged["wilson_lower"]) - float(penalty.get("total") or 0.0)
                stats_merged["rank_score"] = merged_rank
                # 团灭风险与刷分字段也换成合并口径（此前直接继承第 1 条守阵）
                stats_merged["wipe_hits"] = penalty.get("wipe_hits")
                stats_merged["wipe_rate"] = penalty.get("wipe_rate")
                merged["rank_score"] = merged_rank
                # 3) 单回合峰值：多守阵取最大值，余量由最大值反算（下游 JSON/报告可见）。
                for name in _MAX_STATS_FIELDS:
                    stats_merged[name] = _max_stat(per_defender, name)
                stats_merged["runaway_headroom"] = int(
                    eval_mod.RUNAWAY_ACTIONS_PER_TURN - stats_merged["max_actions_per_turn"])
        result = ScoreResult(
            genome=genome, code=code, signature=signature, stats=stats_merged,
            rank_score=float(merged.get("rank_score", 0.0)),
            win_rate=float(merged.get("win_rate", 0.0)),
            wilson_lower=float(merged.get("wilson_lower", 0.0)),
            wilson_upper=float(merged.get("wilson_upper", 0.0)),
            first_side_rate=(None if "first_side_rate" not in weighted
                             else float(merged.get("first_side_rate") or 0.0)),
            avg_rounds=(None if "avg_rounds" not in weighted
                        else float(merged.get("avg_rounds") or 0.0)),
            worst_alive=(None if "worst_alive" not in weighted
                         else int(round(merged.get("worst_alive") or 0.0))),
            speed_margin=(None if merged_speed_margin is None
                          else float(merged_speed_margin)),
            runaway_rate=float(merged.get("runaway_rate", 0.0)),
            unsupported_avg=float(merged.get("unsupported_avg", 0.0)),
            errors=int(round(merged.get("errors", 0.0))),
            max_round_rate=float(merged.get("max_round_rate", 0.0) or 0.0),
            progress_score=(None if "progress_score" not in weighted
                            else float(merged.get("progress_score") or 0.0)),
            shaping_bonus=float(merged.get("shaping_bonus", 0.0) or 0.0),
            per_defender=tuple(dict(item) for item in per_defender))
        result.robustness = robustness_of(stats_merged, team_size=self.team_size,
                                          max_rounds_ref=self.max_rounds_ref)
        if error:
            result.stats["code_error"] = error
            result.stats["total"] = max(int(result.stats.get("total") or 0),
                                        len(seed_key) * max(1, len(defenders)))
            result.stats["errors"] = max(int(result.stats.get("errors") or 0),
                                         len(seed_key) * max(1, len(defenders)))
        return result

    # ---- 诊断 ----

    def _run_flat(self, targets, prepared, budget):
        """**多守阵扁平化批调度**（P1-8）：一次 submit 跑完所有 (候选 x 守阵) 组合。

        旧写法按守阵循环、每条守阵单独 submit 一次 → 每一轮都要付一次尾延迟
        （最慢那个 job 的等待），M 条守阵就是 M 个串行屏障，且第 2 轮开始时前面的
        Worker 已经空转。多守阵共享同一个 SharedSimulationPool
        （存在 getattr(pool, "shared", None)）时，把全部缺失 job 一次性展平提交，
        单次 ProcessPoolExecutor.map 就跑完 M x K 个组合，尾延迟只付一次。

        返回 False 表示「本批不走扁平路径」（单守阵 / 池不支持 / 自定义 mock pool_factory /
        各自独立的 EvalPool），调用方退回逐守阵路径，保证 workers == 1 就地路径与
        自定义 pool_factory 100% 兼容。
        """
        if len(targets) <= 1:
            return False
        handles = []
        shared = None
        for defender in targets:
            state = self._state_of(defender) or {}
            handle = state.get("pool")
            inner = getattr(handle, "shared", None)
            if inner is None or not hasattr(inner, "submit"):
                return False
            if shared is None:
                shared = inner
            elif shared is not inner:
                return False            # 不同工厂的池：不能合并提交
            handles.append((str(defender.defender_id), handle))
        if shared is None:
            return False
        seeds = tuple(int(seed) for seed in budget.seeds)
        limit = budget.max_rounds
        holdout = self._holdout_budget(budget)
        queued = 0
        jobs = []
        pending = []
        for defender_id, handle in handles:
            defender_obj = getattr(handle, "defender", None)
            opponent = getattr(defender_obj, "opponent", {}) or {}
            for index, item in enumerate(prepared):
                signature, code, error, affix = item
                if error or code is None:
                    continue
                missing = []
                for seed in seeds:
                    if (defender_id, signature, int(seed), limit) in self._runs:
                        self.cache_hits += 1
                    else:
                        missing.append(int(seed))
                if not missing:
                    continue
                if self.max_sim_calls is not None and not holdout:
                    room = self.max_sim_calls - self.sim_calls - queued
                    if room <= 0:
                        self.budget_skipped += len(missing)
                        continue
                    missing = missing[:room]
                queued += len(missing)
                jobs.append({"index": len(jobs), "code": code, "affix": affix,
                             "seeds": missing, "max_rounds": limit,
                             "defender": opponent, "defender_id": defender_id,
                             "scene": getattr(handle, "scene_name", None),
                             "mode": getattr(handle, "mode", None),
                             "bans": getattr(shared, "bans", None)})
                pending.append((defender_id, signature, missing))
        if not jobs:
            return True
        replies = list(shared.submit(jobs))
        by_index = {}
        for reply in replies or ():
            if isinstance(reply, dict):
                by_index[reply.get("index")] = reply
        for position, (defender_id, signature, missing) in enumerate(pending):
            reply = by_index.get(position) or {}
            by_seed = {}
            for run in (reply.get("runs") or ()):
                seed = run.get("seed")
                if isinstance(seed, bool) or not isinstance(seed, int):
                    continue
                by_seed[int(seed)] = run
            for seed in missing:
                run = by_seed.get(int(seed))
                if run is None:
                    continue
                self._runs[(defender_id, signature, int(seed), limit)] = run
                self._count_call(budget)
        return True

    def stats_snapshot(self):
        """可序列化的运行统计（报告里 `evaluation` 段用）。"""
        summary = {}
        for key, state in self._states.items():
            pool = state.get("pool")
            try:
                summary[key] = dict(pool.worker_summary() or {})
            except Exception:                      # noqa: BLE001 - 诊断不能抛
                summary[key] = {}
        shm = any(bool(item.get("shm_enabled")) for item in summary.values())
        return {"sim_calls": int(self.sim_calls), "cache_hits": int(self.cache_hits),
                "budget_skipped": int(self.budget_skipped),
                "holdout_sim_calls": int(self.holdout_sim_calls),
                "code_errors": int(self.code_errors),
                "cached_runs": len(self._runs),
                "defenders": len(self._states),
                "workers": int(self.workers),
                "shm_enabled": bool(shm),
                "build_seconds": round(self.build_seconds, 3),
                "sim_calls_saved": int(self.sim_calls_saved),
                "early_stopped": int(self.early_stopped),
                "per_defender": summary}


def _should_early_stop(result):
    """探针结果是否足够差到可早停（阶段二 A3，只对进化/粗筛探针调用）。"""
    if result is None or not result.is_valid():
        return True
    stats = result.stats or {}
    wins = int(stats.get("wins") or 0)
    if wins > 0:
        return False
    wipe = stats.get("wipe_rate")
    avg_alive = stats.get("avg_alive")
    if isinstance(wipe, (int, float)) and not isinstance(wipe, bool) and float(wipe) >= 0.5:
        return True
    if isinstance(avg_alive, (int, float)) and not isinstance(avg_alive, bool) and float(avg_alive) <= 0:
        return True
    draws = int(stats.get("draws") or 0)
    losses = int(stats.get("losses") or 0)
    if losses >= 2 and draws == 0 and wipe is None and avg_alive is None:
        return True
    return False


# ---------------------------------------------------------------- 代理模型（计划 2 挂点）

class SurrogateScorer(object):
    """代理模型打分器（计划 2 挂点，M2 只保证协议可用）。

    `predict_fn(genomes, defenders)` 由调用方注入（PyTorch/ONNX 推理、LightGBM 回归都可以），
    必须返回与 `genomes` **等长**的 `(预测胜率, 不确定度)` 序列；两者都会夹到 `[0, 1]`。

    返回的 `ScoreResult` 里 `rank_score = 预测胜率`、`uncertainty` 原样保留、
    `source = "surrogate"`——下游 `HybridScorer` 只认这几项，不碰实测字段。
    """

    def __init__(self, predict_fn, source="surrogate"):
        if not callable(predict_fn):
            raise ValueError("SurrogateScorer 需要可调用的 predict_fn")
        self.predict_fn = predict_fn
        self.source = str(source or "surrogate")
        self.calls = 0
        self.pairs = 0

    def score_batch(self, genomes, defenders=None, budget=None):
        """批量预测（一次性调用 `predict_fn`，不做逐条推理）。"""
        genomes = [genome.canonical() for genome in (genomes or ())]
        if not genomes:
            return []
        self.calls += 1
        raw = self.predict_fn(list(genomes), list(defenders or ()))
        pairs = list(raw or ())
        if len(pairs) != len(genomes):
            raise ValueError("predict_fn 返回 %d 条，但给了 %d 套候选"
                             % (len(pairs), len(genomes)))
        out = []
        for genome, pair in zip(genomes, pairs):
            try:
                rate, uncertainty = pair
            except (TypeError, ValueError):
                try:
                    rate, = pair
                    uncertainty = 0.0
                except (TypeError, ValueError):
                    raise ValueError("predict_fn 每条应为 (预测胜率, 不确定度)：%r" % (pair,))
            rate = _clip(rate)
            uncertainty = _clip(uncertainty)
            self.pairs += 1
            out.append(ScoreResult(genome=genome, signature=genome.signature(),
                                   stats={"valid": 1, "total": 0, "source": self.source},
                                   rank_score=rate, win_rate=rate,
                                   uncertainty=uncertainty, source=self.source))
        return out


class HybridScorer(object):
    """代理模型海选 + 模拟器精评（计划 2 主力运行模式，M2 只保证接口稳定）。

    每批候选先用 `SurrogateScorer` 打分，按 `UCB = 预测胜率 + beta × 不确定度` 取 Top-K，
    只把这 K 套送进 `SimulatorScorer` 真跑；其余候选返回代理分数（`source="surrogate"`），
    `on_verified(results)` 在每次真跑完成后回调（写经验池）。

    **为什么用 UCB 而不是纯预测分**：代理模型对「没见过的阵型」必然不确定，
    只看预测分会把搜索锁死在训练集附近——高不确定度的候选恰恰是经验池最该补的样本。
    """

    def __init__(self, surrogate, simulator, top_k=24, beta=0.25, on_verified=None):
        self.surrogate = surrogate
        self.simulator = simulator
        self.top_k = max(1, int(top_k or 1))
        self.beta = float(beta or 0.0)
        self.on_verified = on_verified
        self.verified = 0
        self.predicted = 0

    def ucb(self, result):
        """上置信界：预测胜率 + beta × 不确定度。"""
        return (float(result.rank_score or 0.0)
                + self.beta * float(result.uncertainty or 0.0))

    def score_batch(self, genomes, defenders=None, budget=None):
        """先代理海选，再对 UCB Top-K 做真跑校验。"""
        genomes = [genome.canonical() for genome in (genomes or ())]
        if not genomes:
            return []
        predicted = list(self.surrogate.score_batch(genomes, defenders, budget))
        order = sorted(range(len(predicted)), key=lambda i: (-self.ucb(predicted[i]), i))
        chosen = sorted(order[:self.top_k])
        subset = [genomes[i] for i in chosen]
        verified = list(self.simulator.score_batch(subset, defenders, budget))
        self.verified += len(verified)
        self.predicted += len(predicted)
        if self.on_verified is not None and verified:
            self.on_verified(verified)
        merged = list(predicted)
        for position, result in zip(chosen, verified):
            result.uncertainty = 0.0
            result.source = "hybrid"
            result.stats["verified"] = True
            result.stats["predicted_win_rate"] = float(predicted[position].rank_score or 0.0)
            merged[position] = result
        return merged


def _clip(value, low=0.0, high=1.0):
    """把任意数值夹到 `[low, high]`（非数值按 low；代理模型输出常越界）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return float(low)
    return float(min(high, max(low, float(value))))


__all__ = ["EvalBudget", "ScoreResult", "LineupScorer", "SimulatorScorer",
           "SurrogateScorer", "HybridScorer", "robustness_of"]
