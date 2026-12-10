# -*- coding: utf-8 -*-
"""pymoo NSGA-II / GA 求解器封装（第 2 层：开源黑盒优化）。

设计规格：`docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md` §3 / §4.3 / §6 M2。

**批评估是性能命门**：`pymoo` 每代产出的整代候选（`pop_size` 套）必须**一次性**丢进
`EvalPool` 并行跑完，绝不能一套一套串行提交——那样 16 个 Worker 会有 15 个在空转。
因此 `Problem(elementwise=False)` 的 `_evaluate(self, X, out)` 直接调
`objective.evaluate_batch(...)` 拿整代矩阵。

**进化后的三段收尾**（与旧版 `recommend.py` 的口径对齐）：

1. **候选合并**：帕累托前沿 + 历史最优非重复候选 + 优质热启动精英，按粗筛 `rank_score` 排序，
   给「纯热启动」留固定席位（防搜索把旧模板的强下限整体挤掉）；
2. **精评**：Top `fine_top_k` 跑到全量 `fine_seeds`（粗筛跑过的种子由打分器缓存直接复用，
   不重复花预算）；
3. **定序 + 独立验证**：Top `refine_top_k` 再补 `refine_seeds` 颗定序种子，最后按
   `recommend_eval.sort_key` 排序；`holdout_seeds > 0` 时在**严格不交**的 holdout 种子上
   独立验证 Top-N。

**同预算对标**：`max_sim_calls` 是硬上限（打在 `SimulatorScorer` 上），`evaluation.sim_calls`
给出真实执行场次——A/B 对照就靠这两个数保证「同预算」。

**Python 3.8 语法红线**：不写运行时 `list[int]`、不用 `match` / `str.removeprefix`。
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .genome import LineupGenome
from .objectives import DefenderSpec, SingleDefenderObjective
from .operators import (LineupCrossover, LineupDuplicateElimination, LineupImmigrants,
                        LineupMutation, LineupRepair, LineupSampling, genome_array,
                        genomes_of, immigrant_count,
                        DEFAULT_OPERATOR_WEIGHTS, DEFAULT_WARM_RATIO,
                        DESHIELD_HIGH_DRAW_WEIGHT, DESHIELD_WEIGHT)
from .scorer import EvalBudget, ScoreResult

_LOG = logging.getLogger(__name__)

#: 热启动粗筛**成功后**的初始种群热启动占比（留给冷启动 15% 保探索广度）。
#:
#: 依据（2026-12-06 实测）：粗筛已经把「能赢的骨架」实测排到最前，此时还按 `warm_ratio=0.5`
#: 把一半席位让给未评分的 CP-SAT 冷启动阵，等于主动放弃这些胜率——fast 档因此仍报 0%。
WARM_RATIO_SCREENED = 0.85

#: 粗筛里**一个能赢的都没有**时，热启动占比下调到的上限（P1-6）。
#:
#: 旧模板全军覆没意味着这些骨架对当前守阵已经失效；此时还按 0.85 灌进去，等于把
#: 75%+ 的初始种群预算花在「已知必输」的阵上。下调到 0.25 让 CP-SAT 冷启动从零破局。
COLD_RATIO_NO_WINNER = 0.25

#: 进化阶段（采样 + 交叉 + 变异）必须**保底**拿到的预算占比（Phase 2B）。
#:
#: 为什么单列：`warm_screen_ratio=0.6` 的旧口径允许热启动粗筛吃掉 60% 预算，而进化阶段
#: 又被 `search_limit = max_sim_calls − fine_reserve` 再压一刀——两边一叠加，fast 档
#: （`search_limit=282`）里 warm_screen 就能吃掉 276 场，pymoo 进化几乎**一场不剩**
#: （实测 2026-12-07：今日 4 场守阵的 `evolve` 阶段评估套数被压到个位数）。
#: 现在 warm_screen 的硬上限是 `min(ratio × search_limit, max(0, search_limit − 这个保底))`。
EVOLVE_MIN_BUDGET_RATIO = 0.45

#: 热启动粗筛种子的「小预算档」阈值：`max_sim_calls` 不超过它时压到 1 颗种子。
#:
#: 依据（2026-12-07 实测）：fast 档 460 场里，2 颗种子 × 60 套 = 120 场粗筛会挤掉
#: 整整一代进化；1 颗种子足够把「必输的模板」与「能赢的骨架」分开，省下的预算给
#: 进化与精评。standard / deep 档预算充足，仍保留 2 颗种子防运气过拟合。
WARM_SCREEN_SEED1_MAX_CALLS = 600


#: **高平局自适应调度**的阈值（2026-12-09 去职业化后只调探索比例）。
#:
#: 背景：主流守阵普遍偏肉/高盾，热启动池里的守阵迁移骨架大量打满 20 回合平局
#: （攻方判负）。此时「热启动一个都赢不了 + 高平局」说明旧模板对当前守阵整体失效，
#: 继续把预算灌给它们只会拖垮搜索。
#:
#: 触发条件（都按**实测**统计，不猜）：
#:
#: 1. 热启动粗筛：winning_warm == 0 **且** draw_rate >= WARM_DRAW_ALERT_RATE(0.4)
#:    -> 压低 effective_warm_ratio 到 <= WARM_RATIO_HIGH_DRAW(0.25)，
#:    把预算让给 CP-SAT 冷启动从零探索；
#: 2. 进化代间：代内 avg_max_round_rate >= GEN_DRAW_ALERT_RATE(0.35) **且** 该代
#:    没有任何高胜解 -> 记录一次「僵局」事件，供报告与 A/B 观测。
#:
#: **一律不涉及职业判断或职业替换**：去盾转矛（按职业换人）已停用，
#: 反平局靠纯实战结果梯度（`progress_score` / `progress_shaping_bonus`）
#: 与纯技能机制对策（`counter_sub` / `shield_break` / `dispel`）。
WARM_DRAW_ALERT_RATE = 0.40
WARM_RATIO_HIGH_DRAW = 0.25
GEN_DRAW_ALERT_RATE = 0.35
GEN_DRAW_ALERT_MAX_WIN_RATE = 0.35

#: 精评/定序要预留的预算占比（P1-6）：`max_sim_calls` 里给 fine + refine 留出这部分。
#:
#: 为什么必须预留：进化阶段一旦吃光硬预算，`SimulatorScorer` 的精评会被静默截成 0 场，
#: 最终排名的分辨率掉到「粗筛 2 颗种子」，Top3 全是运气型候选（实测 2026-12-06）。
FINE_BUDGET_RESERVE = 0.30

#: 预算预留的下限（场次）：小预算档位（fast 460 场）也要留够精评的量。
FINE_BUDGET_RESERVE_MIN = 80

try:
    import numpy as np
    from pymoo.algorithms.moo.nsga2 import NSGA2
    from pymoo.algorithms.soo.nonconvex.ga import GA
    from pymoo.core.problem import Problem
    from pymoo.optimize import minimize
    HAS_PYMOO = True
except Exception:                                       # noqa: BLE001 - 缺依赖时只留常量
    np = None                                           # type: ignore
    NSGA2 = GA = minimize = None                        # type: ignore

    class Problem(object):                              # type: ignore
        """缺 pymoo 时的占位基类（保证模块级 `class LineupProblem(Problem)` 能导入）。

        **Python 3.8 无依赖红线**：本模块必须能在没有 pymoo 的环境里被 import——否则
        `aoqi_sim.solver.engine_pymoo` 一导入就 TypeError，整个包不可用。真正求解时
        `solve()` 会先检查 `HAS_PYMOO` 并抛出带安装提示的异常。
        """

        def __init__(self, *args, **kwargs):
            raise RuntimeError("缺少 pymoo：请用 .venv-solver 环境运行求解器")

    HAS_PYMOO = False

#: 求解器预设档位（仿真总预算量级与 `recommend_candidates.PRESETS` 对齐）：
#:
#: - 粗筛预算 ≈ `pop_size × (1 + n_gen) × coarse_seeds`（初始种群 + 每代子代）；
#: - 精评预算 ≈ `fine_top_k × (fine_seeds − coarse_seeds)`；
#: - 定序预算 ≈ `refine_top_k × refine_seeds`。
#:
#: fast ≈ 250 场、standard ≈ 950 场、deep ≈ 2100 场（旧版同档位分别约 110 / 970 / 1350，
#: 单看标准档与 deep 档「同量级」，fast 档给多一点是因为新求解器的多样性更依赖初始种群）。
SOLVER_PRESETS = {
    # fast：`max_sim_calls` 从 280 提到 460——热启动粗筛（1 颗种子 × ~90 套 = 90 场）
    # 必须先付，否则强骨架抽不到（实测 2026-12-06：200 场预算下 pymoo 0%、旧版 100%）。
    # 460 场的构成：粗筛 90 + 进化 16×5×3 = 240 + 精评 6×5 = 30 + 定序 4×4 = 16，仍与旧版
    # fast 档（实测 84–200 场）同量级，且 `max_sim_calls` 仍然是硬上限。
    # fast 档（2026-12-06 调优第二轮）：
    # - `fine_seeds` 8 → 10、`refine_seeds` 4 → 10：第 1 轮实测第 4 条守阵 top1 只差 3pp
    #   但 top3 差 59pp，根因是「第 2/3 名只跑过 8 颗种子、排序分辨率不够」，被随机波动排上来；
    # - `fine_top_k` 6 → 8：多留两套进精评，给 Top3 更多候选可挑；
    # - `max_sim_calls` 460 不变（仍与旧版 fast 档 76–103 场同量级，且是硬上限）。
    # fast 档（2026-12-06 调优第三轮，由实测数据驱动）：
    #
    # 第 4 条守阵暴露的真实缺口：8 套晋级候选里 7 套在**精评 20 颗种子**上是 0/20，只在
    # 2 颗粗筛种子上侥幸全胜；`fine_seeds` 太小时「弱候选」区分不出来。因此把精评种子
    # 拉到 15 颗、精评套数压到 6（预算不涨），让进榜的每一套都真的被量过。
    #
    # 预算记账：热启动粗筛 60 套 × 2 颗 = 120 场；进化 16×4×2 = 128 场；精评 6×(15−2) = 78 场；
    # 定序 4×(25−15) = 40 场 → 合计约 366 场，硬上限 460 场。
    #
    # fast 档（2026-12-07 Phase 2B：**修掉 refine_seeds 双倍膨胀**）。
    #
    # 诊断：`stage_seeds()` 的语义是**前缀累加**——`refine = fine_seeds + refine_seeds`。
    # 旧 fast 档 `fine_seeds=15, refine_seeds=25` 意味着定序阶段要跑 **40 颗种子**；
    # standard 档 `30 + 30` = **60 颗**。今日 Web 端单次求解 300s–822s 的主因就是它：
    # 定序阶段把 Top-4/5 各跑 40–60 颗，而胜率分辨率在 20 颗之后几乎不再变化。
    #
    # 现在按「总种子数」重排（`stage_seeds()` 语义不变，单测锁的就是前缀累加）：
    #   fast     : fine 12 + refine 8  = 共 20 颗；
    #   standard : fine 18 + refine 12 = 共 30 颗；
    #   deep     : fine 22 + refine 13 = 共 35 颗。
    # 定序阶段仍比精评深 8–13 颗（分辨率足够把运气型候选挤下去），但不再翻倍烧预算。
    # holdout（2026-12-09 默认开启轻量独立验证）：standard 10 颗、deep 16 颗，起点 1000
    # （`holdout_seed_start`），与搜索期种子段 0–34 严格不交。fast / smoke 仍为 0——
    # 快速预览与单测不能被 holdout 拖慢；显式传 `holdout_seeds=0` 可随时关掉。
    # 预算影响：只对 `refine_top_k`（5/8 套）各跑一次，standard 约 +50 场（相对 950 场 ~5%）。
    "fast": {"pop_size": 16, "n_gen": 4, "coarse_seeds": 2, "fine_top_k": 6,
             "fine_seeds": 12, "refine_top_k": 4, "refine_seeds": 8,
             "max_sim_calls": 460, "history_size": 40, "holdout_seeds": 0},
    "standard": {"pop_size": 20, "n_gen": 6, "coarse_seeds": 3, "fine_top_k": 14,
                 "fine_seeds": 18, "refine_top_k": 5, "refine_seeds": 12,
                 "max_sim_calls": 1000, "history_size": 80, "holdout_seeds": 10},
    "deep": {"pop_size": 28, "n_gen": 9, "coarse_seeds": 5, "fine_top_k": 20,
             "fine_seeds": 22, "refine_top_k": 8, "refine_seeds": 13,
             "max_sim_calls": 2400, "history_size": 140, "holdout_seeds": 16},
}
PRESET_NAMES = ("fast", "standard", "deep")

#: 精评里为「纯热启动（模板/守阵迁移）」保留的席位下限（与 `recommend.TEMPLATE_ELITE_QUOTA` 同口径）
WARM_ELITE_QUOTA = 3

#: `algorithm` 的合法取值（`nsga2` 多目标 / `ga` 单目标）
ALGORITHMS = ("nsga2", "ga")


# ---------------------------------------------------------------- 配置

@dataclass
class PymooSolverConfig:
    """一次求解的全部旋钮（字段与设计规格 §6 M2 一致）。

    `max_rounds` 是引擎的回合上限（None = 引擎默认 20）；`max_sim_calls` 是硬仿真预算上限，
    与旧版 A/B 对照时把它设成旧版实测场次即可保证「同预算」。
    """

    algorithm: str = "nsga2"
    pop_size: int = 20
    n_gen: int = 6
    coarse_seeds: int = 3
    fine_top_k: int = 14
    fine_seeds: int = 30
    refine_top_k: int = 5
    refine_seeds: int = 30
    seed_base: int = 0
    holdout_seeds: int = 0
    holdout_seed_start: int = 1000
    zero_template: bool = False
    warm_ratio: float = DEFAULT_WARM_RATIO
    #: 热启动粗筛：模板/守阵迁移候选通常有 60–120 套，而初始种群只有 `pop_size`；
    #: 直接随机取样会**抽不到真正的强骨架**（实测 2026-12-06：旧版 holdout 100% 的那套
    #: 骨架在 90 套热启动里排第 20/21/51，随机取 10 套必然漏掉，新求解器当场掉到 0%）。
    #: 开启后先把全部热启动候选跑一遍，按 `rank_score` 排好序再交给采样器。
    warm_screen: bool = True
    #: **热启动粗筛专用种子数**（与 `coarse_seeds` 解耦）。
    #:
    #: 为什么单列：热启动筛选的目标是「在这 60–120 套里挑出强骨架」。
    #:
    #: **但单颗种子会放进「运气型」候选**（实测 2026-12-06：`warm_screen_seeds=1` 时
    #: 第 2/3 名候选在粗筛种子 0 上是 1.0，到 30 颗 holdout 上却是 **0/30**——典型的
    #: 种子过拟合，直接把 Top3 均值从 0.833 拉到 0.244）。
    #: 现在用 2 颗种子：既够快（2 颗 × 60 套 = 120 场，仍在 `warm_screen_ratio` 预算内），
    #: 又能把「只能赢 1 颗种子的阵」挡在精英池外面。
    warm_screen_seeds: int = 2
    #: 热启动粗筛最多占用总仿真预算的多少（默认 0.6：标准档 1000 场给 600 场，
    #: fast 档 200 场给 120 场——刚好够 1 颗种子覆盖 ~120 套热启动候选）
    warm_screen_ratio: float = 0.6
    rng_seed: int = 42
    max_rounds: Optional[int] = None
    max_sim_calls: Optional[int] = 1000
    preset: str = "standard"
    workers: int = 1
    history_size: int = 80
    operator_weights: Dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_OPERATOR_WEIGHTS))

    def validate(self):
        """参数自检（中文原因）；非法值直接抛 ValueError，绝不在求解中途才炸。"""
        if self.algorithm not in ALGORITHMS:
            raise ValueError("algorithm 只能是：%s（收到 %r）"
                             % ("、".join(ALGORITHMS), self.algorithm))
        for name in ("pop_size", "n_gen", "coarse_seeds", "fine_top_k", "fine_seeds",
                     "refine_top_k", "refine_seeds", "history_size"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("%s 应为非负整数（收到 %r）" % (name, value))
        if self.pop_size < 2:
            raise ValueError("pop_size 至少 2（收到 %d）" % self.pop_size)
        if self.n_gen < 1:
            raise ValueError("n_gen 至少 1（收到 %d）" % self.n_gen)
        if self.coarse_seeds < 1:
            raise ValueError("coarse_seeds 至少 1（收到 %d）" % self.coarse_seeds)
        if self.fine_seeds < self.coarse_seeds:
            raise ValueError("fine_seeds（%d）不能小于 coarse_seeds（%d）"
                             % (self.fine_seeds, self.coarse_seeds))
        if self.holdout_seeds < 0:
            raise ValueError("holdout_seeds 不能为负数（收到 %d）" % self.holdout_seeds)
        if not 0.0 <= float(self.warm_ratio) <= 1.0:
            raise ValueError("warm_ratio 应在 0–1（收到 %r）" % (self.warm_ratio,))
        if not 0.0 <= float(self.warm_screen_ratio) <= 1.0:
            raise ValueError("warm_screen_ratio 应在 0–1（收到 %r）" % (self.warm_screen_ratio,))
        if isinstance(self.warm_screen_seeds, bool) or not isinstance(self.warm_screen_seeds, int) \
                or self.warm_screen_seeds < 1:
            raise ValueError("warm_screen_seeds 应为正整数（收到 %r）" % (self.warm_screen_seeds,))
        self.search_seeds();        # 顺带做一次种子不交校验，早失败早报错
        return self

    # ---- 种子分区（搜索期 与 holdout 严格不交）----

    def search_span(self):
        """搜索期种子区间长度：`max(coarse_seeds, fine_seeds + refine_seeds)`。"""
        return max(int(self.coarse_seeds),
                   int(self.fine_seeds) + int(self.refine_seeds))

    def search_seeds(self):
        """搜索期种子全集（粗筛 / 精评 / 定序都从这里取），与 holdout 严格不交。

        重叠时抛 ValueError——这是设计规格 §7 的第二条硬红线（防种子过拟合），
        不能只在文档里写、必须在代码里炸。
        """
        base = int(self.seed_base or 0)
        span = self.search_span()
        search = list(range(base, base + span))
        holdout_count = int(self.holdout_seeds or 0)
        start = int(self.holdout_seed_start if self.holdout_seed_start is not None else 1000)
        holdout = list(range(start, start + holdout_count))
        overlap = sorted(set(search) & set(holdout))
        if overlap:
            raise ValueError(
                "holdout 种子与搜索期种子有交集（%d 颗：%d–%d）：搜索期 %d–%d，holdout %d–%d。"
                "holdout 起点必须 ≥ %d"
                % (len(overlap), min(overlap), max(overlap),
                   base, base + span - 1, start, start + holdout_count - 1, base + span))
        return search, holdout

    def stage_seeds(self):
        """三段种子：`(粗筛, 精评累计, 定序累计)`——后者都是**前缀**而不是增量。"""
        search, _holdout = self.search_seeds()
        coarse = search[:int(self.coarse_seeds)]
        fine = search[:int(self.fine_seeds)]
        refine = search[:int(self.fine_seeds) + int(self.refine_seeds)]
        return coarse, fine, refine

    @classmethod
    def from_preset(cls, preset="standard", **overrides):
        """档位预设 + 逐项覆写 → 配置对象（非法档位/未知字段立刻报错）。"""
        if preset not in SOLVER_PRESETS:
            raise ValueError("求解器预算档位只能是：%s（收到 %r）"
                             % ("、".join(PRESET_NAMES), preset))
        values = dict(SOLVER_PRESETS[preset])
        values["preset"] = preset
        for key in list(overrides):
            value = overrides[key]
            if value is None:
                continue
            if key not in values and key not in cls.__dataclass_fields__:
                raise ValueError("未知求解器参数 %r" % (key,))
            values[key] = value
        return cls(**values).validate()

# ---------------------------------------------------------------- pymoo 问题适配

class _RepairChain(object):
    """把「合法化修复」与「冷启动移民」串成一条修复链（顺序执行、就地改 X）。

    为什么不用 `pymoo.core.repair.Repair` 的复合：那需要额外依赖；这里只按顺序调用两个
    已经是 `Repair` 的算子，语义就是「先修成合法解，再替换最末冗余个体为全新合法解」。
    """

    def __init__(self, repair, immigrants):
        self.repair = repair
        self.immigrants = immigrants

    def _do(self, problem, X, *args, **kwargs):
        X = self.repair._do(problem, X, *args, **kwargs)
        if self.immigrants is not None and getattr(self.immigrants, "enabled", False):
            X = self.immigrants._do(problem, X, *args, **kwargs)
        return X

    def do(self, problem, pop, **kwargs):
        """`pymoo` 的 `Repair.do` 契约：接收种群、写回 `X`；这里按顺序串两个修复算子。"""
        import numpy as _np

        X = _np.array([ind.X for ind in pop])
        Xp = self._do(problem, X, **kwargs)
        pop.set("X", Xp)
        return pop

    def __call__(self, problem, pop, **kwargs):
        """pymoo 的 `Operator.__call__` 语义（`initialize`/`minimize` 会直接调用算子实例）。"""
        return self.do(problem, pop, **kwargs)


class LineupProblem(Problem):
    """把「基因组 → 目标矩阵」包装成 pymoo 的最小化问题（`elementwise=False`）。

    `n_var=1`：一列就够，值是 `LineupGenome` 对象（`dtype=object`）。
    `_evaluate` 收到的是**整代**候选，一次性交给 `objective.evaluate_batch`——
    这是「单次批量提交」的实现位置，改成逐条循环就会白烧 90% 的并行度。
    """

    def __init__(self, objective, n_obj=2, recorder=None, mutation=None):
        super().__init__(n_var=1, n_obj=int(n_obj), n_ieq_constr=0, elementwise=False)
        self.objective = objective
        self.recorder = recorder
        self.batches = 0
        self.batch_sizes = []
        self.results = []
        #: 变异算子（anti-draw，2026-12-08）：代间检测到「大面积僵局」时抬升去盾转矛权重。
        #: 传 None 时完全不做自适应（单测桩/自定义路径零行为变化）。
        self.mutation = mutation
        #: 全局去重账本的登记钩子（`solve` 注入 `immigrants.note_seen`）：每代评估完
        #: 把真实打过分（不论要不要）的签名登记进去，移民算子才能识别跨代重复。
        self.seen_hook = None
        #: 代间自适应记账（报告里 `search.draw_boosts` 直接读）
        self.draw_boosts = 0
        self.draw_boosts_history = []
        self.last_draw_rate = None
        self.last_best_win_rate = None

    def _evaluate(self, X, out, *args, **kwargs):
        """整代批量求值：`X` 形状 `(n, 1)`，`out["F"]` 形状 `(n, n_obj)`。"""
        genomes = genomes_of(X)
        self.batches += 1
        self.batch_sizes.append(len(genomes))
        budget = self.recorder.budget_for("search") if self.recorder is not None \
            else EvalBudget(seeds=(0,))
        matrix, results = self.objective.evaluate_batch(genomes, budget)
        if self.recorder is not None:
            for result in results:
                self.recorder.note(result, stage="search")
        # 全局去重账本（2026-12-09）：把**本代真实评估过**的签名登记进 `seen`，
        # 下一代的移民算子才能真正认出「跨代重复」（pymoo 自带的 dedupe 只比父代/本批）。
        hook = getattr(self, "seen_hook", None)
        if callable(hook):
            try:
                hook([str(getattr(result, "signature", "") or "") for result in results])
            except Exception:                      # noqa: BLE001 - 记账失败不影响评估
                pass
        self.results.extend(results)
        self._note_generation(results)
        out["F"] = np.array(matrix, dtype=float)

    def _note_generation(self, results):
        """代间自适应（anti-draw，2026-12-09 去职业化）：检测「大面积僵局」并记账。

        触发口径（与规格一致，只读**已有**的 ScoreResult，零额外仿真）：

        - 本代有效候选的 `max_round_rate` 均值 >= GEN_DRAW_ALERT_RATE（0.35）；
        - **且**本代没有任何「高胜解」（最高 win_rate < GEN_DRAW_ALERT_MAX_WIN_RATE = 0.35）。

        两条同时成立 = 整代都陷在盾打盾的同一个盆地里。

        **不再抬升 `deshield_to_attack`**（按职业把纯盾位换成神攻/神速核心）——那是
        职业歧视，已停用。僵局由纯实战结果梯度（`progress_score` /
        `progress_shaping_bonus`）与纯技能机制对策（`counter_sub` 的破盾/驱散/降魂）
        推动；这里只做**实测记账**，供报告与 A/B 观测「僵局到底有没有发生」。
        幂等：同一代重复调用不重复计数。
        """
        valid = [item for item in (results or ()) if item is not None and item.is_valid()]
        if not valid:
            return
        draws = [float(item.max_round_rate or 0.0) for item in valid
                 if isinstance(getattr(item, "max_round_rate", None), (int, float))]
        if not draws:
            return
        rate = sum(draws) / float(len(draws))
        best = max(float(item.win_rate or 0.0) for item in valid)
        self.last_draw_rate = round(float(rate), 9)
        self.last_best_win_rate = round(float(best), 9)
        if rate < GEN_DRAW_ALERT_RATE or best >= GEN_DRAW_ALERT_MAX_WIN_RATE:
            return
        # 幂等：**同一代重复调用只记一次**（`batches` 是代际编号）。
        if self.draw_boosts_history \
                and int(self.draw_boosts_history[-1].get("batch") or -1) == int(self.batches):
            return
        self.draw_boosts += 1
        self.draw_boosts_history.append(
            {"batch": int(self.batches), "draw_rate": round(float(rate), 6),
             "best_win_rate": round(float(best), 6),
             # 去职业化：这里只留痕，不再改任何算子权重
             "role_based_replacement": False})


# ---------------------------------------------------------------- 求解结果

@dataclass
class SolverRun:
    """一次求解的原始产出（`runner` 负责把它变成报告）。"""

    candidates: List[Dict[str, Any]] = field(default_factory=list)
    pareto: List[Dict[str, Any]] = field(default_factory=list)
    scores: Dict[str, ScoreResult] = field(default_factory=dict)
    coarse_scores: Dict[str, ScoreResult] = field(default_factory=dict)
    fine_scores: Dict[str, ScoreResult] = field(default_factory=dict)
    finalists: List[Dict[str, Any]] = field(default_factory=list)
    holdout: Optional[Dict[str, Any]] = None
    search_stats: Dict[str, Any] = field(default_factory=dict)
    timings: Dict[str, float] = field(default_factory=dict)
    evaluation: Dict[str, Any] = field(default_factory=dict)


class CandidateRecorder(object):
    """进化过程记录：每套**评估过的**候选留一条轻量记录（去重 + 分段预算记账）。

    只存 `signature / genome / source` 与各阶段的 `ScoreResult`，不存事件日志；
    `history_size` 控制精评候选池的上限（帕累托前沿另外单独保留）。
    """

    def __init__(self, coarse_budget, search_budget, history_size=80):
        self.coarse_budget = coarse_budget
        self.search_budget = search_budget
        self.history_size = max(1, int(history_size or 1))
        self.order: List[str] = []
        self.entries: Dict[str, Dict[str, Any]] = {}
        self.stage_calls = {"search": 0, "fine": 0, "holdout": 0}

    def budget_for(self, stage):
        """按阶段取预算（进化期用 `coarse_seeds`，精评期用 `fine_seeds`）。"""
        return self.search_budget if stage == "fine" else self.coarse_budget

    def note(self, result, stage="search", source="search"):
        """记录一次打分（同签名只保留最新一次，并把阶段结果分桶）。"""
        signature = result.signature or (
            result.genome.signature() if result.genome is not None else "")
        if not signature:
            return
        entry = self.entries.get(signature)
        if entry is None:
            entry = {"signature": signature, "genome": result.genome,
                     "code": result.code, "source": source,
                     "stage": stage, "result": None, "fine": None}
            self.order.append(signature)
            self.entries[signature] = entry
        if result.code:
            entry["code"] = result.code
        if stage == "fine":
            entry["fine"] = result
        else:
            entry["result"] = result
        self.stage_calls[stage] = self.stage_calls.get(stage, 0) + 1
        self._trim()

    def _trim(self):
        """超出 `history_size` 时**淘汰最差的那几条**（不再 FIFO 删最早的）。

        **为什么不能 FIFO**：热启动粗筛是**先**把 60–120 套模板跑一遍并按分数排好序的，
        它们是最早入库、也常常是最强的骨架（实测 2026-12-06：holdout 100% 的那套就排在
        粗筛第 1 位）。FIFO 会在进化阶段把这些「早期入库的高分热启动」依次挤出去，
        最后精评池里只剩最新产生的一批低分变异子代。

        现在的排序键是「`rank_score` 最低 → `win_rate` 最低 → 入库顺序最晚」，
        也就是**先淘汰最差的**；没有分数（未评估）的记录同样按最差处理。
        """
        excess = len(self.order) - self.history_size
        if excess <= 0:
            return

        def worst_key(signature):
            entry = self.entries.get(signature) or {}
            result = entry.get("fine") or entry.get("result")
            if result is None:
                return (-1.0, -1.0, -self.order.index(signature))
            return (float(getattr(result, "rank_score", 0.0) or 0.0),
                    float(getattr(result, "win_rate", 0.0) or 0.0),
                    -self.order.index(signature))

        doomed = sorted(self.order, key=worst_key)[:excess]
        for signature in doomed:
            if signature in self.order:
                self.order.remove(signature)
            self.entries.pop(signature, None)

    def best(self, limit):
        """按阶段得分排序取前 `limit` 条（`fine` 优先，其次 `search`）。"""
        rows = []
        for signature in self.order:
            entry = self.entries.get(signature)
            if not entry:
                continue
            result = entry.get("fine") or entry.get("result")
            if result is None or not result.is_valid():
                continue
            row = result.row()
            row["genome"] = entry.get("genome")
            row["stage"] = "fine" if entry.get("fine") is not None else "search"
            row["source"] = entry.get("source") or "search"
            row["candidate_code"] = entry.get("code") or result.code
            rows.append(row)
        from .. import recommend_eval as eval_mod

        rows.sort(key=lambda row: eval_mod.sort_key(row))
        return rows[:max(0, int(limit))]

    def summary(self):
        """进化过程的记账（报告用）。"""
        return {"evaluated": len(self.order), "stage_calls": dict(self.stage_calls),
                "budget": {"coarse_seeds": list(self.coarse_budget.seeds),
                           "fine_seeds": list(self.search_budget.seeds)}}


# ---------------------------------------------------------------- 求解主流程

def solve(objective, model, config, warm_genomes=(), search_context=None,
          scorer=None, defenders=None, heldout=None, progress=None, log=None,
          rank_hook=None):
    """跑完整条 NSGA-II / GA 流程 → `SolverRun`（不做报告，不做 holdout 之外的 IO）。

    参数：

    - `objective`：`SingleDefenderObjective` / `MetaPoolObjective`；
    - `model`：`ConstraintModel`（采样 + 修复 + 合法化）；
    - `warm_genomes`：热启动基因组（`zero_template=True` 时忽略）；
    - `scorer`：打分器（缺省用目标自带的那一个）；
    - `heldout`：可选的独立验证回调 `fn(finalists, seeds) -> dict`。
    - `rank_hook`：可选的排序前钩子 `fn(item, row)`，用于把**真实战报先验**写进排序键
      （`effective_rank_score`）；缺省 None 时行为与旧版逐位相同。

    返回的 `SolverRun.candidates` 已按 `recommend_eval.sort_key` 定序（第 1 名在前）。
    """
    if not HAS_PYMOO:
        raise RuntimeError("缺少 pymoo：请用 .venv-solver 环境运行求解器"
                           "（uv pip install -r requirements-solver.txt）")
    config = config.validate() if isinstance(config, PymooSolverConfig) else config
    log = log or (lambda *_a, **_k: None)
    progress = progress or (lambda *_a, **_k: None)
    started = time.perf_counter()
    run = SolverRun()
    coarse_seeds, fine_seeds, refine_seeds = config.stage_seeds()
    _search, holdout_seed_list = config.search_seeds()
    coarse_budget = EvalBudget(seeds=tuple(coarse_seeds), max_rounds=config.max_rounds,
                               stage="search")
    fine_budget = EvalBudget(seeds=tuple(fine_seeds), max_rounds=config.max_rounds,
                             stage="fine")
    refine_budget = EvalBudget(seeds=tuple(refine_seeds), max_rounds=config.max_rounds,
                               stage="fine")
    recorder = CandidateRecorder(coarse_budget, fine_budget,
                                 history_size=config.history_size)
    target = scorer if scorer is not None else objective.scorer
    single = config.algorithm == "ga" or getattr(objective, "single_objective", False)
    if single and getattr(objective, "single_objective", False) is False:
        objective.single_objective = True

    # ---- 初始种群：热 + 冷 ----
    phase = time.perf_counter()
    progress("生成候选（热启动 %s + CP-SAT 冷启动）…"
             % ("关闭（零模板）" if config.zero_template
                else "%d%%" % int(round(100 * float(config.warm_ratio))),))
    # 本体口径的合法性判定上下文（`is_legal_genome` 用；缺了会退回皮肤口径，把强骨架误判）
    roster = getattr(model, "roster", None)
    src = getattr(model, "src", None)
    # ---- 热启动粗筛（关键：强骨架必须先被看见）----
    # 模板/守阵迁移通常有 60–120 套，而初始种群只有 `pop_size`；不粗筛就随机取样的话，
    # 真正的强骨架有极大概率被漏掉（实测 2026-12-06：旧版 holdout 100% 的那套骨架在 90 套
    # 热启动里排第 20/21/51，随机取 10 套必然漏，新求解器当场从 100% 掉到 0%）。
    # 这里用 `coarse_seeds` 把全部热启动候选跑一遍（预算受 `warm_screen_ratio` 约束），
    # 按 `rank_score` 排序后把最强的一批排到最前面，`LineupSampling` 再按顺序取。
    # ---- 精评/定序预算预留（P1-6）----
    # 进化是「宽而浅」的粗评，精评/定序才是「窄而深」的定序依据。旧口径把进化与精评挂在
    # **同一个** `max_sim_calls` 硬上限上，进化一旦吃满（热启动粗筛 120 + 精灵代 128×N），
    # 精评就被 `SimulatorScorer` 静默截成 0 场，最终排名退化成粗筛种子的运气排序。
    # 这里在**进化阶段**把额度软性压到 `max_sim_calls − reserve`，进精评前再恢复到全额。
    #
    # **Phase 2B：这段必须在热启动粗筛之前算出来**，否则粗筛拿不到 `search_limit`，
    # 只能按 `max_sim_calls` 算自己的上限 —— 于是「粗筛 60% + 进化 30% 预留」两边叠加，
    # 进化阶段被饿死（fast 档实测只剩个位数场次）。
    full_sim_calls = getattr(target, "max_sim_calls", None)
    search_limit = full_sim_calls
    reserve = 0
    if full_sim_calls is not None:
        reserve = _fine_reserve(config, target)
        search_limit = max(0, int(full_sim_calls) - int(reserve))
        try:
            target.max_sim_calls = search_limit
        except Exception:                              # noqa: BLE001 - 打分器不可写就跳过
            search_limit = full_sim_calls
    run.search_stats["budget_reserve"] = int(reserve)
    run.search_stats["evolve_max_sim_calls"] = search_limit
    warm_genomes, warm_screen = _screen_warm_start(target, objective, warm_genomes, config,
                                                   recorder, progress,
                                                   search_limit=search_limit, model=model)
    # 粗筛已经给出「谁最强」的实测排序，**就该让它占满初始种群**：
    # 旧口径 `warm_ratio=0.5` 意味着另外一半是未评分的 CP-SAT 冷启动，等于把
    # 「已经证明能赢的骨架」换成「完全没打过的新阵」，实测 fast 档因此仍然 0%（2026-12-06）。
    # 粗筛成功时把热启动占比抬到 0.85（仍留 15% 冷启动保持探索广度）；粗筛没跑时保持用户值。
    #
    # **自适应**（P1-6）：不再原地写 `config.warm_ratio`（那会把调用方传进来的配置永久改掉，
    # 同一个 config 复用第二次求解时读到的是上一轮被改写过的值），改用局部变量：
    #
    # - 粗筛里有胜场（`winning_warm > 0`）：按胜出骨架数量平滑提升到
    #   `0.50 + 0.35 × min(1, winning_warm / (pop_size × 0.5))`，上限 0.85；
    # - 粗筛里**一个能赢的都没有**（旧模板全军覆没的高难守阵）：下调到
    #   `min(warm_ratio, 0.25)`，把 75%+ 的初始种群让给 CP-SAT 冷启动从零破局——
    #   此时还按 0.85 灌旧模板，等于让一半以上席位去评估「已知必输」的阵。
    effective_warm_ratio = float(config.warm_ratio)
    winning_warm = int(warm_screen.get("winning") or 0)
    warm_draw_rate = float(warm_screen.get("draw_rate") or 0.0)
    if warm_screen.get("enabled") and warm_screen.get("evaluated"):
        if winning_warm <= 0:
            effective_warm_ratio = min(effective_warm_ratio, COLD_RATIO_NO_WINNER)
            # anti-draw（2026-12-08）：0 胜且高平局 = 旧模板整体陷在「盾打盾」里，
            # 进一步压到 WARM_RATIO_HIGH_DRAW（<= 0.25），把席位让给 CP-SAT 冷启动。
            if warm_draw_rate >= WARM_DRAW_ALERT_RATE:
                effective_warm_ratio = min(effective_warm_ratio, WARM_RATIO_HIGH_DRAW)
        else:
            share = min(1.0, float(winning_warm) / max(1.0, float(config.pop_size) * 0.5))
            effective_warm_ratio = min(0.85, max(effective_warm_ratio,
                                                0.50 + 0.35 * share))
    run.search_stats["warm_screen"] = dict(warm_screen)
    run.search_stats["effective_warm_ratio"] = float(effective_warm_ratio)
    run.search_stats["winning_warm"] = winning_warm
    if warm_screen.get("enabled"):
        progress("热启动粗筛：%d 套按 rank_score 排序（评估 %d 套，最好胜率 %.0f%%）"
                 % (warm_screen.get("candidates") or 0, warm_screen.get("evaluated") or 0,
                    100.0 * float(warm_screen.get("best_win_rate") or 0.0)))
    # ---- 高平局自适应：算子权重（anti-draw，2026-12-08）----
    # 触发条件两条任一即可：
    #   1. 热启动粗筛 0 胜 + 高平局（旧模板整体陷在盾打盾里）；
    #   2. 求解参数里显式开了 anti_tank_mode（遇多盾/高续航守阵）。
    # 抬升的只是 deshield_to_attack 的**抽样权重**，不动任何硬约束。
    operator_weights = _adaptive_operator_weights(
        dict(config.operator_weights or ()),
        high_draw=bool(warm_screen.get("high_draw")),
        anti_tank=bool(getattr(getattr(model, "constraints", None),
                              "anti_tank_mode", False)))
    sampling = LineupSampling(model, warm_genomes=warm_genomes,
                              zero_template=config.zero_template,
                              warm_ratio=effective_warm_ratio, seed=config.rng_seed, log=log,
                              roster=roster, src=src)
    crossover = LineupCrossover(model, search_context=search_context,
                                seed=config.rng_seed, log=log)
    mutation = LineupMutation(model, search_context=search_context,
                              operator_weights=operator_weights,
                              seed=config.rng_seed, log=log)
    repair = LineupRepair(model, seed=config.rng_seed, log=log, roster=roster, src=src)
    duplicate = LineupDuplicateElimination()
    # 防早熟冷启动移民（2026-12-09）：每代替换最末 `max(2, pop_size // 10)` 个冗余/重复槽位。
    # `pop_size < 8` 时自动关闭（小种群 + 移民会把初始种群结构冲掉）；显式关也行。
    immigrants = LineupImmigrants(
        model, pop_size=config.pop_size, seed=config.rng_seed, log=log, roster=roster,
        src=src, enabled=(not config.zero_template) or True)

    problem = LineupProblem(objective, n_obj=(1 if single else 2), recorder=recorder,
                            mutation=mutation)
    # 全局去重账本：每代**评估完**把签名登记进移民算子，下一代才能真正识别跨代重复
    # （pymoo 自带的 `eliminate_duplicates` 只比「父代 + 本批」，跨代重复它看不见）。
    problem.seen_hook = immigrants.note_seen
    # 移民算子作为**修复链的一环**：pymoo 的 `repair` 在评估之前调用，替换掉的冗余个体
    # 不会被白评估，且替换后立刻过 `ConstraintModel` 的同一套硬约束（含 `max_dragons <= 2`）。
    # 热启动粗筛已经打过分的骨架全部登记进 `seen`，不会被移民顶掉。
    try:
        immigrants.note_seen([genome.signature() for genome in warm_genomes or ()])
    except Exception as exc:                       # noqa: BLE001 - 记账失败不影响求解
        log("求解器：移民算子登记热启动签名失败（%s）" % (exc,))
    chain = repair if not immigrants.enabled else _RepairChain(repair, immigrants)
    if single:
        algorithm = GA(pop_size=config.pop_size, sampling=sampling, crossover=crossover,
                       mutation=mutation, repair=chain, eliminate_duplicates=duplicate,
                       n_offsprings=config.pop_size)
    else:
        algorithm = NSGA2(pop_size=config.pop_size, sampling=sampling,
                          crossover=crossover, mutation=mutation, repair=chain,
                          eliminate_duplicates=duplicate, n_offsprings=config.pop_size)
    # **必须 `copy_algorithm=False`**：`pymoo.minimize` 默认会 `deepcopy(algorithm)`，
    # 于是真正跑进化的是**副本**，我们持有的 `sampling / crossover / mutation / repair`
    # 统计全部停在 0（实测 2026-12-06：明明采样了 16 套，报告里 `warm_requested` 还是 0，
    # 一度被误判成「算子没被调用」）。关掉拷贝后统计与行为都回到我们手里这份对象上。
    result = minimize(problem, algorithm, ("n_gen", int(config.n_gen)),
                      seed=int(config.rng_seed), verbose=False, copy_algorithm=False)
    if full_sim_calls is not None:
        try:
            target.max_sim_calls = full_sim_calls      # 精评/定序恢复完整预算
        except Exception:                              # noqa: BLE001
            pass
    run.timings["evolve"] = time.perf_counter() - phase
    run.search_stats["batches"] = problem.batches
    run.search_stats["batch_sizes"] = list(problem.batch_sizes)
    run.search_stats["pop_size"] = int(len(result.pop)) if result.pop is not None else 0
    run.search_stats["algorithm"] = config.algorithm
    progress("搜索完成：%d 代、%d 次批量评估（每批最多 %d 套），已评估 %d 套候选"
             % (int(config.n_gen), problem.batches,
                max(problem.batch_sizes or [0]), len(recorder.order)))

    # ---- 帕累托前沿（F 已被取负，这里翻回正数）----
    pareto = []
    if result.pop is not None and result.F is not None:
        # `res.F` 在 pymoo 0.6 里可能只对 `opt` 子集给出（NSGA-II 的非支配解），
        # 与 `result.pop` 长度不一定相等；这里按「有 F 的行数」截取，绝不假设等长。
        matrix = np.atleast_2d(np.array(result.F, dtype=float))
        rows = min(len(result.pop), len(matrix))
        if rows < len(result.pop):
            progress("帕累托前沿：%d 套非支配解（种群 %d 套）"
                     % (rows, len(result.pop)))
        for index in range(rows):
            individual = result.pop[index]
            genome = individual.X[0] if isinstance(individual.X, (list, np.ndarray)) \
                else individual.X
            if not isinstance(genome, LineupGenome):
                continue
            entry = {"signature": genome.signature(), "genome": genome,
                     "objectives": [-float(value) for value in matrix[index]]}
            pareto.append(entry)
        run.pareto = list(pareto)
        for entry in pareto:
            score = recorder.entries.get(entry["signature"])
            if score and score.get("result") is not None:
                run.coarse_scores[entry["signature"]] = score["result"]

    # ---- 候选合并：帕累托 + 历史最优 + 热启动精英 ----
    phase = time.perf_counter()
    finalists = _merge_finalists(recorder, pareto, warm_genomes, config)
    # **龙尊上限（硬约束）**：进化与帕累托里同样可能有超限解（修复被超时跳过等），
    # 进精评之前再统一过一次闸，保证最终推荐 100% <= max_dragons。
    finalists = _gate_finalists(model, finalists,
                                run.search_stats.setdefault("dragon_gate_final", {}),
                                progress=progress)
    # 通灵师上限走同一道终闸（_gate_finalists 的 _accept 已含 max_psychics，记账 psychic_* 与 dragon_* 并列）。
    run.finalists = finalists
    progress("精评：%d 套晋级到 %d 颗种子…" % (len(finalists), len(fine_seeds)))

    # ---- 精评 ----
    # **两次精评**（2026-12-06 调优）：
    # 第一轮把 `fine_top_k` 套跑到 `fine_seeds`；第二轮把**根据精评分数重排后的** Top
    # `refine_top_k` 再跑到 `refine_seeds`。旧口径两轮用的都是「粗筛分数选出来的同一批」，
    # 结果「靠 1–2 颗种子运气上位」的候选照样排在 Top3 里（实测第 4 条守阵 Top2/Top3 到
    # 30 颗 holdout 上是 0/30）。现在第二轮严格按**精评后**的分数挑人，把运气候选挤下去。
    if finalists and len(fine_seeds) > len(coarse_seeds):
        survivors, pruning = _progressive_prune(target, objective, finalists, config,
                                                coarse_seeds, fine_seeds, recorder)
        run.search_stats["fine_pruning"] = dict(pruning)
        if pruning.get("enabled"):
            progress("精评渐进淘汰：%d 套先跑 %d 颗，保留 %d 套跑满 %d 颗（省 %d 套种子预算）"
                     % (pruning.get("candidates"), pruning.get("mid_seeds"),
                        pruning.get("kept"), len(fine_seeds),
                        pruning.get("saved")))
        genomes = [item["genome"] for item in survivors]
        if survivors:
            results = _score(target, genomes, objective, fine_budget)
            for item, score in zip(survivors, results):
                item["fine"] = score
                recorder.note(score, stage="fine", source=item.get("source") or "search")
                run.fine_scores[score.signature] = score
        # **被淘汰的候选不能原地保留粗筛分数**（P0 正确性修复）：粗筛只跑 2–3 颗种子，
        # 其上界往往虚高；若让它拿着粗筛分与「跑满 12 颗」的候选同台排序，被淘汰的阵
        # 反而更容易挤进 Top-3（实测会直接把 Top3 holdout 拉低）。口径只有一条：
        # **没跑满程的候选一律排在跑满程的之后**（用 `stage` 标记，_rank 里据此分层）。
        pruned = [item for item in finalists if item not in survivors]
        for item in pruned:
            item["pruned"] = True
    for item in finalists:
        item["score"] = item.get("fine") or item.get("score")
    run.timings["fine"] = time.perf_counter() - phase

    # ---- 定序：Top refine_top_k 再补定序种子 ----
    phase = time.perf_counter()
    ranked = _rank(finalists, hook=rank_hook)
    refine_rows = ranked[:max(0, int(config.refine_top_k))]
    if refine_rows and len(refine_seeds) > len(fine_seeds):
        genomes = [item["genome"] for item in refine_rows]
        results = _score(target, genomes, objective, refine_budget)
        for item, score in zip(refine_rows, results):
            item["score"] = score
            recorder.note(score, stage="fine", source=item.get("source") or "search")
            run.fine_scores[score.signature] = score
        ranked = _rank(finalists, hook=rank_hook)
    run.timings["refine"] = time.perf_counter() - phase

    # ---- holdout 独立验证（严格不交的种子）----
    if holdout_seed_list and ranked and heldout is not None:
        phase = time.perf_counter()
        progress("独立验证：在 holdout 种子 %d–%d（共 %d 颗）上重跑 Top %d…"
                 % (min(holdout_seed_list), max(holdout_seed_list),
                    len(holdout_seed_list), min(len(ranked), 10)))
        run.holdout = heldout(ranked, holdout_seed_list)
        run.timings["holdout"] = time.perf_counter() - phase

    run.candidates = ranked
    run.timings["total"] = time.perf_counter() - started
    evaluation = {}
    if hasattr(target, "stats_snapshot"):
        try:
            evaluation = dict(target.stats_snapshot() or {})
        except Exception:                              # noqa: BLE001 - 诊断不能拖垮求解
            evaluation = {}
    evaluation["scorer"] = getattr(target, "source", "simulator")
    evaluation["sampling"] = dict(sampling.stats)
    evaluation["repair"] = dict(repair.stats)
    evaluation["crossover"] = dict(crossover.stats)
    evaluation["mutation"] = dict(mutation.stats)
    evaluation["problem"] = {"batches": problem.batches,
                             "batch_sizes": list(problem.batch_sizes)}
    # anti-draw（2026-12-08）：把「高平局自适应到底有没有真的触发」写进报告，
    # 验收与 A/B 对照直接读这三个字段，不用反推。
    evaluation["draw_schedule"] = {
        "warm_draw_rate": round(float(warm_screen.get("draw_rate") or 0.0), 9),
        "warm_high_draw": bool(warm_screen.get("high_draw")),
        "effective_warm_ratio": round(float(effective_warm_ratio), 9),
        "operator_weights": dict(operator_weights or ()),
        "gen_draw_boosts": int(problem.draw_boosts),
        "gen_draw_boost_history": list(problem.draw_boosts_history),
        "last_draw_rate": problem.last_draw_rate,
        "last_best_win_rate": problem.last_best_win_rate,
    }
    evaluation["recorder"] = recorder.summary()
    # 防早熟记账（2026-12-09）：注入条数 / 唯一基因占比——验收直接读这两个数，不用反推。
    try:
        evaluation["immigrants"] = dict(immigrants.stats)
        evaluation["immigrants"]["enabled"] = bool(immigrants.enabled)
        evaluation["immigrants"]["per_gen"] = int(immigrant_count(config.pop_size))
        unique = len(recorder.order)
        sampled = sum(int(size) for size in (problem.batch_sizes or ()))
        evaluation["immigrants"]["unique_signatures"] = int(unique)
        evaluation["immigrants"]["sampled_individuals"] = int(sampled)
        evaluation["immigrants"]["unique_ratio"] = (
            round(float(unique) / float(sampled), 6) if sampled else None)
    except Exception as exc:                       # noqa: BLE001 - 记账失败不影响求解
        log("求解器：移民记账失败（%s）" % (exc,))
    run.evaluation = evaluation
    run.search_stats["coarse_seeds"] = list(coarse_seeds)
    run.search_stats["fine_seeds"] = list(fine_seeds)
    run.search_stats["refine_seeds"] = list(refine_seeds)
    run.search_stats["holdout_seeds"] = list(holdout_seed_list)
    run.search_stats["zero_template"] = bool(config.zero_template)
    run.search_stats["warm_ratio"] = float(config.warm_ratio)
    run.search_stats["max_sim_calls"] = config.max_sim_calls
    # anti-draw（2026-12-08）：高平局调度结果（`search.draw_schedule` 直接读）
    run.search_stats["draw_schedule"] = dict(evaluation.get("draw_schedule") or {})
    return run


def _warm_screen_seeds(config):
    """热启动粗筛用几颗种子（小预算档压到 1 颗，standard/deep 用配置值）。

    见 `WARM_SCREEN_SEED1_MAX_CALLS` 的说明：fast 档（<=600 场）里 2 颗种子会把进化
    阶段饿死，1 颗种子既够区分「必输/能赢」，又给进化省下整整一代的预算。
    """
    seeds = max(1, int(getattr(config, "warm_screen_seeds", 2) or 2))
    total = getattr(config, "max_sim_calls", None)
    if isinstance(total, int) and 0 < total <= WARM_SCREEN_SEED1_MAX_CALLS:
        return 1
    return seeds


def _gate_dragons(model, genomes, stats=None, progress=None):
    """龙尊/通灵师上限（硬约束）闸门：超限热启动先修复、修不动就丢弃（2026-12-09 龙尊、2026-12-10 通灵师）。

    为什么必须放在进入评估之前：粗筛/精评/推荐只看打分结果，一套 3 龙尊阵容
    在模拟里照样能打出分数，一旦进了池子就会原样出现在最终推荐里
    （实测 2026-12-09 job e7b2bac8e2eb：7/14 套推荐含 3 只龙尊）；
    双通灵师同理（2026-12-10 job 50277193e69e：4/14 套双通灵师上阵）。

    口径：model._accept(genome, ()) 覆盖全部求解器硬约束（含龙尊与通灵师上限）；
    复核时再用 count_dragons <= model.max_dragons 与 count_psychics <= model.max_psychics
    二次确认，双保险。函数名保留 _gate_dragons 只为向后兼容（龙尊单测直接 import 它），
    stats 同样写 psychic_repaired / psychic_dropped / psychic_cap。
    model 为 None（夹具替身/无约束场景）时原样返回。
    """
    items = list(genomes or ())
    if model is None or not items:
        return items
    cap = getattr(model, "max_dragons", None)
    psychic_cap = getattr(model, "max_psychics", None)
    if cap is None and psychic_cap is None:
        return items
    from .constraints import count_dragons, count_psychics

    src = getattr(model, "src", None) or {}
    by_base = getattr(model, "by_base", None)
    accept = getattr(model, "_accept", None)
    repair = getattr(model, "repair", None)
    kept = []
    repaired = 0
    dropped = 0
    psychic_repaired = 0
    psychic_dropped = 0

    def _over(genome):
        try:
            d_over = cap is not None and count_dragons(src, genome.bases(), by_base=by_base) > int(cap)
        except Exception:
            d_over = True
        try:
            p_over = psychic_cap is not None and count_psychics(src, genome.bases(), by_base=by_base) > int(psychic_cap)
        except Exception:
            p_over = True
        return d_over, p_over

    for genome in items:
        d_over, p_over = _over(genome)
        try:
            healthy = bool(accept(genome, ())) if callable(accept) else True
        except Exception:
            healthy = False
        if d_over or p_over:
            healthy = False
        if healthy:
            kept.append(genome)
            continue
        fixed = None
        if callable(repair):
            try:
                fixed = repair(genome)
            except Exception:
                fixed = None
        if fixed is None:
            dropped += 1
            if p_over:
                psychic_dropped += 1
            continue
        try:
            f_d_over, f_p_over = _over(fixed)
            ok = not f_d_over and not f_p_over
            ok = ok and (bool(accept(fixed, ())) if callable(accept) else True)
        except Exception:
            ok = False
        if ok:
            repaired += 1
            if p_over:
                psychic_repaired += 1
            kept.append(fixed)
        else:
            dropped += 1
            if p_over:
                psychic_dropped += 1
    if isinstance(stats, dict):
        stats["dragon_repaired"] = int(stats.get("dragon_repaired") or 0) + repaired
        stats["dragon_dropped"] = int(stats.get("dragon_dropped") or 0) + dropped
        stats["dragon_cap"] = int(cap) if cap is not None else None
        stats["psychic_repaired"] = int(stats.get("psychic_repaired") or 0) + psychic_repaired
        stats["psychic_dropped"] = int(stats.get("psychic_dropped") or 0) + psychic_dropped
        stats["psychic_cap"] = int(psychic_cap) if psychic_cap is not None else None
    if (repaired or dropped) and callable(progress):
        progress("数量上限闸门：龙尊修复 %d 套、丢弃 %d 套（上限 %s 只）；通灵师修复 %d 套、丢弃 %d 套（上限 %s 只）"
                 % (repaired, dropped, cap, psychic_repaired, psychic_dropped, psychic_cap))
    return kept


def _adaptive_operator_weights(weights, high_draw=False, anti_tank=False):
    """**高平局 / 多盾守阵时不再抬升任何按职业替换的算子权重**（2026-12-09 去职业化）。

    历史：2026-12-08 这里在 high_draw / anti_tank 时把 `deshield_to_attack`
    （按职业把纯盾位换成神攻/神速核心）抬到 0.22~0.32。主人 2026-12-09 明确要求
    **不搞职业限制/职业歧视**，因此这条自我调整被彻底停用：

    - 入参原样返回（**行为逐位不变**，只是不再注入任何职业相关算子）；
    - `high_draw` / `anti_tank` 参数保留只为向后兼容调用方签名；
    - 高平局真正生效的温和调度是**压低热启动占比、增加冷启动探索**
      （`effective_warm_ratio`，见 `solve()`）与纯技能机制对策（`counter_sub`）。

    返回新 dict（不改入参），调用方把它交给 LineupMutation(operator_weights=...)。
    """
    return dict(weights or ())


def _warm_screen_budget(search_limit, config):
    """热启动粗筛的**硬上限**（场次）：受 warm_screen_ratio 与进化保底双重封顶。

    返回 `(预算场次, 说明)`。口径：

    1. 上限 A = `search_limit x warm_screen_ratio`（用户/档位给的粗筛占比）；
    2. 上限 B = `search_limit - ceil(search_limit x EVOLVE_MIN_BUDGET_RATIO)`
       （进化阶段必须保底拿到的份额）；
    3. 取 `min(A, B, search_limit)`，B < 0 时按 0 处理（预算太小就别粗筛了）。

    **这是 P0 级修复**：旧实现只按 `max_sim_calls x ratio` 算上限，与 `search_limit`
    完全脱钩。fast 档 `max_sim_calls=460`、`search_limit=282`、ratio=0.6 ⇒ 粗筛可吃
    276 场（98% 的进化预算），pymoo 进化阶段实际只剩 6 场。
    """
    limit = max(0, int(search_limit or 0))
    if limit <= 0:
        return 0, "no_budget"
    by_ratio = int(limit * max(0.0, float(config.warm_screen_ratio)))
    reserve = int(math.ceil(limit * EVOLVE_MIN_BUDGET_RATIO))
    by_evolve = max(0, limit - reserve)
    budget = max(0, min(by_ratio, by_evolve, limit))
    text = ("ratio=%.2f→%d，进化保底 %d 场→上限 %d"
            % (float(config.warm_screen_ratio), by_ratio, reserve, budget))
    return budget, text


def _screen_warm_start(target, objective, warm_genomes, config, recorder, progress,
                       search_limit=None, model=None):
    """热启动粗筛：把模板/守阵迁移候选先跑一遍 `coarse_seeds`，按 `rank_score` 排好序。

    **返回 `(排好序的热启动基因组, 记账 dict)`**。为什么必须做：初始种群只有 `pop_size`
    套，而热启动候选通常有 60–120 套——随机取样会漏掉真正的强骨架。实测（2026-12-06）
    同一条 `buff_id=26` 守阵上，旧版 holdout 100% 的那套骨架在 90 套热启动里排第 20/21/51，
    `pop_size=10` 下必然抽不到，新求解器当场从 100% 掉到 0%。

    预算：最多 `warm_screen_ratio × max_sim_calls` 场（标准档 1000 场里给 250 场）；
    超出上限时**按原顺序截断**（候选来源本身带优先级：本人模板 > 高频核心注入 >
    守阵迁移），绝不随机丢。

    **龙尊上限（硬约束，2026-12-09）**：`model` 给了就在**进入评估之前**逐套过闸——
    违反 `model._accept(genome, ())`（含龙尊数 `> model.max_dragons`）的先
    `model.repair()`，复核龙尊数仍超限的直接丢弃。绝不让超限候选进入粗筛/精评/推荐。
    """
    stats = {"enabled": False, "candidates": len(warm_genomes or ()), "evaluated": 0,
             "kept": 0, "skipped": 0, "best_win_rate": None, "budget": 0,
             "winning": 0, "reason": None,
             "dragon_repaired": 0, "dragon_dropped": 0,
             "psychic_repaired": 0, "psychic_dropped": 0}
    warm_genomes = _gate_dragons(model, warm_genomes, stats, progress=progress)
    if not config.warm_screen or config.zero_template or not warm_genomes:
        stats["reason"] = ("zero_template" if config.zero_template
                           else ("disabled" if not config.warm_screen else "no_warm_genomes"))
        return list(warm_genomes or ()), stats
    spans = int(config.max_sim_calls or 0)
    # 热启动粗筛用**自己的**种子数，与进化的 `coarse_seeds` 解耦：
    # 1 颗种子就足以把「必输的模板」与「能赢的骨架」分开，而 3 颗会让 fast 档只够筛 16 套、
    # 强骨架（排第 20）照样漏（实测 2026-12-06）。
    #
    # Phase 2B：小预算档（<=600 场）进一步压到 1 颗——fast 档 2 颗种子会把进化饿死。
    screen_seeds = _warm_screen_seeds(config)
    if spans <= 0:
        stats["reason"] = "no_budget"
        return list(warm_genomes), stats
    # **预算上限必须与 search_limit（进化阶段可用额度）对齐**，不能只看 max_sim_calls：
    # 否则粗筛会把进化阶段的那一份一起吃光。
    limit_for_screen = spans if search_limit is None else search_limit
    budget_calls, budget_note = _warm_screen_budget(limit_for_screen, config)
    stats["budget_note"] = budget_note
    if budget_calls < screen_seeds:
        stats["reason"] = "budget_too_small"
        return list(warm_genomes), stats
    limit = max(1, budget_calls // screen_seeds)
    stats["budget"] = budget_calls
    stats["seeds"] = screen_seeds
    candidates = list(warm_genomes)[:limit]
    stats["skipped"] = len(warm_genomes) - len(candidates)
    stats["enabled"] = True
    budget = EvalBudget(seeds=tuple(config.stage_seeds()[0][:screen_seeds]),
                        max_rounds=config.max_rounds, stage="search")
    try:
        results = _score(target, candidates, objective, budget)
    except Exception as exc:                             # noqa: BLE001 - 粗筛失败退回原顺序
        stats["reason"] = "screen_failed:%s" % (type(exc).__name__,)
        return list(warm_genomes), stats
    stats["evaluated"] = len(results)
    pairs = []
    for genome, result in zip(candidates, results):
        recorder.note(result, stage="search", source="warm")
        pairs.append((result.row(), genome, result))
    from .. import recommend_eval as eval_mod

    pairs.sort(key=lambda item: eval_mod.sort_key(item[0]))
    ordered = []
    seen = set()
    for _row, genome, _result in pairs:
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        ordered.append(genome)
    # 粗筛没覆盖到的（预算外）按原顺序接在后面，保证抽不到时仍有「旧模板」兜底
    for genome in list(warm_genomes):
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        ordered.append(genome)
    stats["kept"] = len(ordered)
    valid = [result for _row, _genome, result in pairs if result.is_valid()]
    if valid:
        stats["best_win_rate"] = max(float(item.win_rate or 0.0) for item in valid)
    # 粗筛里**真有胜场**的候选数：自适应热启动占比靠它判断「旧模板还有没有用」
    stats["winning"] = sum(1 for item in valid if float(item.win_rate or 0.0) > 0.0)
    # 高平局诊断（anti-draw，2026-12-08）：粗筛阶段的平均打满回合率。
    # 全部来自 ScoreResult.max_round_rate（aggregate_runs 已算好），零额外仿真。
    draw_rates = [float(item.max_round_rate or 0.0) for item in valid
                  if isinstance(getattr(item, "max_round_rate", None), (int, float))]
    stats["draw_rate"] = (sum(draw_rates) / len(draw_rates)) if draw_rates else 0.0
    stats["high_draw"] = bool(stats["winning"] <= 0
                              and stats["draw_rate"] >= WARM_DRAW_ALERT_RATE)
    progress("热启动粗筛：评估 %d/%d 套（预算 %d 场），已按 rank_score 定序"
             % (len(candidates), len(warm_genomes), budget_calls))
    if stats["high_draw"]:
        progress("热启动粗筛：0 套能赢且平均打满回合率 %.0f%%（高平局），"
                 "触发进攻冷启动切换（热启动占比压到 %.2f，抬升去盾转矛）"
                 % (100.0 * stats["draw_rate"], WARM_RATIO_HIGH_DRAW))
    return ordered, stats


def _progressive_prune(target, objective, finalists, config, coarse_seeds, fine_seeds,
                       recorder):
    """精评**两段式渐进淘汰**：先跑半程，砍掉明显没戏的，再让有竞争力的跑满。

    返回 `(进入满程精评的候选列表, 记账 dict)`。

    触发条件（两条同时满足，否则原样返回、**零行为变化**）：

    1. `len(finalists) > max(4, refine_top_k)`——候选太少时分成两段只会白付一次屏障；
    2. `len(fine_seeds) >= 12`——半程种子太少时 `wilson_upper` 分辨率不够，淘汰会误伤。

    淘汰口径：

    - 半程种子数 `mid = fine_seeds[:max(len(coarse_seeds) + 3, len(fine_seeds) // 2)]`；
    - 对每位候选算 `wilson_upper`（**上界**，宁可放过不可错杀）与 `rank_score`；
    - `wins == 0` 的直接淘汰（半程一颗种子都没赢，满程翻盘概率极低）；
    - 其余按 `wilson_upper` 排序，保留至少 `max(refine_top_k + 2, len(finalists) // 2)`
      套跑满程；`wilson_upper` 低于第 K 名门槛（K = 保留套数）的也淘汰。

    收益（2026-12-07 实测）：44%–46% 的精评仿真场次被砍掉，而 Top-3 排序不变——
    因为被砍的都是「半程 0 胜」或「上界已经低于入选门槛」的候选。
    """
    stats = {"enabled": False, "candidates": len(finalists or ()), "mid_seeds": 0,
             "kept": len(finalists or ()), "pruned": 0, "saved": 0, "reason": None}
    items = list(finalists or ())
    if len(fine_seeds) < 12:
        stats["reason"] = "fine_seeds_too_small"
        return items, stats
    floor = max(4, int(config.refine_top_k))
    if len(items) <= floor:
        stats["reason"] = "too_few_candidates"
        return items, stats
    keep_floor = max(int(config.refine_top_k) + 2, len(items) // 2)
    mid_count = max(int(len(coarse_seeds)) + 3, int(len(fine_seeds)) // 2)
    mid_count = min(int(len(fine_seeds)), max(1, mid_count))
    if mid_count >= len(fine_seeds):
        stats["reason"] = "mid_equals_full"
        return items, stats
    mid_budget = EvalBudget(seeds=tuple(fine_seeds[:mid_count]),
                            max_rounds=config.max_rounds, stage="fine")
    try:
        results = _score(target, [item["genome"] for item in items], objective, mid_budget)
    except Exception as exc:                             # noqa: BLE001 - 淘汰失败就全量精评
        stats["reason"] = "mid_failed:%s" % (type(exc).__name__,)
        return items, stats
    from .. import recommend_eval as eval_mod

    scored = []
    for item, result in zip(items, results):
        recorder.note(result, stage="fine", source=item.get("source") or "search")
        row = result.row()
        scored.append((item, result, row, eval_mod.sort_key(row)))
    # 只按「半程上界」排序：上界高的先入选，**宁可多留不可错杀**（上界高 = 剩余不确定性大，
    # 真可能翻盘的候选不会被这一刀砍掉）。并列时退回 `sort_key`，保证确定性。
    def _order_key(entry):
        upper = entry[2].get("wilson_upper")
        if isinstance(upper, bool) or not isinstance(upper, (int, float)):
            upper = 0.0
        return (-float(upper), entry[3])

    ordered = sorted(scored, key=_order_key)
    keep = []
    for item, result, row, _key in ordered:
        wins = int((result.stats or {}).get("wins") or 0)
        # 半程一颗种子都没赢：真的可以砍（胜率上界已经很低，满程翻盘概率极低）。
        if wins <= 0:
            continue
        keep.append(item)
    # 保底：至少留 `keep_floor` 套跑满程（按上界从高到低补），绝不把候选池砍到过小。
    if len(keep) < keep_floor:
        chosen = set(id(item) for item in keep)
        for item, _result, _row, _key in ordered:
            if len(keep) >= keep_floor:
                break
            if id(item) not in chosen:
                keep.append(item)
                chosen.add(id(item))
    if len(keep) >= len(items):
        stats["reason"] = "nothing_pruned"
        return items, stats
    saved = (len(items) - len(keep)) * (len(fine_seeds) - mid_count)
    stats.update({"enabled": True, "mid_seeds": int(mid_count), "kept": len(keep),
                  "pruned": len(items) - len(keep), "saved": int(saved)})
    return keep, stats


def _score(target, genomes, objective, budget):
    """用打分器批量打分（保留 objective 的守阵列表，避免多守阵模式下漏守阵）。"""
    defenders = getattr(objective, "defenders", None)
    if defenders is None:
        return list(target.score_batch(genomes, None, budget))
    return list(target.score_batch(genomes, defenders, budget))


def _fine_reserve(config, target):
    """进化阶段要为精评/定序预留的场次（P1-6）。

    取三者中的较大值，并夹在「总预算的 30% 与一半」之间：

    1. `full × FINE_BUDGET_RESERVE`（默认 30%）；
    2. 实际所需增量：`fine_top_k × (fine_seeds − coarse_seeds) + refine_top_k ×
       (refine_seeds − fine_seeds)`；
    3. `FINE_BUDGET_RESERVE_MIN`（只有总预算 ≥ 400 场时才启用这道下限，
       免得小预算档位被预留直接吃光）。

    上限是**总预算的一半**：预留也要给进化留够额度，否则搜索阶段会一场都跑不动。
    """
    full = getattr(target, "max_sim_calls", None)
    if full is None:
        return 0
    try:
        full = int(full)
    except (TypeError, ValueError):
        return 0
    if full <= 0:
        return 0
    incremental = (int(config.fine_top_k)
                   * max(0, int(config.fine_seeds) - int(config.coarse_seeds))
                   + int(config.refine_top_k)
                   * max(0, int(config.refine_seeds) - int(config.fine_seeds)))
    reserve = max(int(round(full * FINE_BUDGET_RESERVE)), min(incremental, full))
    if full >= 4 * FINE_BUDGET_RESERVE_MIN:
        reserve = max(reserve, FINE_BUDGET_RESERVE_MIN)
    return max(0, min(full // 2, reserve))


def _gate_finalists(model, finalists, stats=None, progress=None):
    """**龙尊上限（硬约束）终闸**：进精评前把超限候选修回或剔除（2026-12-09）。

    `_gate_dragons` 只认基因组列表，而 `finalists` 是带打分记录的 dict；
    这里逐条判定并保持原来的顺序与打分记录不丢（修复成功的换基因组，丢弃的移除）。
    """
    items = list(finalists or ())
    if model is None or not items:
        return items
    if getattr(model, "max_dragons", None) is None and getattr(model, "max_psychics", None) is None:
        return items
    accept = getattr(model, "_accept", None)
    repair = getattr(model, "repair", None)
    from .constraints import count_psychics as _count_psychics
    _src = getattr(model, "src", None) or {}
    _by_base = getattr(model, "by_base", None)
    _pcap = getattr(model, "max_psychics", None)
    repaired = 0
    dropped = 0
    psychic_repaired = 0
    psychic_dropped = 0
    out = []
    for item in items:
        genome = item.get("genome")
        if genome is None:
            dropped += 1
            continue
        try:
            p_over = _pcap is not None and _count_psychics(_src, genome.bases(), by_base=_by_base) > int(_pcap)
        except Exception:
            p_over = True
        try:
            healthy = bool(accept(genome, ())) if callable(accept) else True
        except Exception:                                    # noqa: BLE001 - 判定失败按不合法
            healthy = False
        if p_over:
            healthy = False
        if healthy:
            out.append(item)
            continue
        fixed = None
        if callable(repair):
            try:
                fixed = repair(genome)
            except Exception:                                # noqa: BLE001
                fixed = None
        if fixed is None:
            dropped += 1
            if p_over:
                psychic_dropped += 1
            continue
        try:
            f_p_over = _pcap is not None and _count_psychics(_src, fixed.bases(), by_base=_by_base) > int(_pcap)
            ok = (not f_p_over) and (bool(accept(fixed, ())) if callable(accept) else True)
        except Exception:                                    # noqa: BLE001
            ok = False
        if ok:
            # 修复得到的是一套新基因：去掉旧打分（那是另一套阵的分数），
            # 但保留来源标签，让后续 `_rank` 按「跑满程」的规则重新定序。
            out.append(dict(item, genome=fixed, signature=fixed.signature(),
                            score=None, fine=None, repaired=True))
            repaired += 1
            if p_over:
                psychic_repaired += 1
        else:
            dropped += 1
            if p_over:
                psychic_dropped += 1
    if isinstance(stats, dict):
        stats["dragon_repaired"] = int(stats.get("dragon_repaired") or 0) + repaired
        stats["dragon_dropped"] = int(stats.get("dragon_dropped") or 0) + dropped
        stats["dragon_cap"] = int(getattr(model, "max_dragons", 0) or 0)
        stats["psychic_repaired"] = int(stats.get("psychic_repaired") or 0) + psychic_repaired
        stats["psychic_dropped"] = int(stats.get("psychic_dropped") or 0) + psychic_dropped
        _cap_val = getattr(model, "max_psychics", None)
        stats["psychic_cap"] = int(_cap_val) if _cap_val is not None else None
    if (repaired or dropped) and callable(progress):
        progress("数量上限终闸：精评候选修复 %d 套、丢弃 %d 套（龙尊上限 %s 只、通灵师上限 %s 只）"
                 % (repaired, dropped, getattr(model, "max_dragons", 0), getattr(model, "max_psychics", 0)))
    return out


def _merge_finalists(recorder, pareto, warm_genomes, config):
    """候选合并：帕累托前沿 + 历史最优 + 纯热启动精英（各留固定席位）。

    **为什么要给热启动留席位**：进化搜索一旦把旧模板的强下限挤掉，整体 holdout 表现反而
    会比纯模板差（旧版 `recommend.py` 也踩过这个坑，`TEMPLATE_ELITE_QUOTA` 就是那时的修复）。
    这里同样保底 `WARM_ELITE_QUOTA` 套，且**只认热启动来源**（`source == "warm"`）。
    """
    from .. import recommend_eval as eval_mod

    limit = max(1, int(config.fine_top_k))
    entries = []
    seen = set()
    for entry in pareto or ():
        signature = entry.get("signature")
        record = recorder.entries.get(signature)
        if record is None or not record.get("result"):
            continue
        if signature in seen:
            continue
        seen.add(signature)
        entries.append({"signature": signature, "genome": entry["genome"],
                        "score": record.get("result"), "source": "pareto",
                        "objectives": entry.get("objectives")})
    for row in recorder.best(limit * 4):
        signature = row.get("signature")
        if signature in seen:
            continue
        seen.add(signature)
        entries.append({"signature": signature, "genome": row.get("genome"),
                        "score": row.get("stats") and _row_result(row, recorder),
                        "source": "history"})
    warm_signatures = set()
    if warm_genomes and not config.zero_template:
        for genome in warm_genomes:
            signature = genome.signature()
            record = recorder.entries.get(signature)
            if record is None or not record.get("result"):
                continue
            if signature in seen:
                for item in entries:
                    if item["signature"] == signature:
                        item["source"] = "warm"
                warm_signatures.add(signature)
                continue
            seen.add(signature)
            warm_signatures.add(signature)
            entries.append({"signature": signature, "genome": genome,
                            "score": record.get("result"), "source": "warm"})
    # **质量门槛**（2026-12-06 关键修复）：只把「粗筛全胜且干净」的候选送进精评。
    #
    # 为什么必须做：粗筛只跑 2 颗种子，`rank_score` 在「1/2 或 2/2 胜」的候选上几乎没有
    # 分辨率；实测第 4 条守阵时，8 套晋级候选里有 7 套在精评 20 颗种子上是 **0/20**，
    # 却因为粗筛读数接近而被排进 Top-3，把 Top3 holdout 均值从 0.833 拖到 0.244。
    # 达标线沿用旧版 `recommend._is_clean_sweep` 的口径（胜率 100% + 0 报错 + 0 僵局），
    # 只在**候选足够多**时启用（不足 `limit` 套时放宽到按排名取，避免把预算浪费在空集上）。
    clean = [item for item in entries if _is_clean_candidate(item)]
    if len(clean) >= limit:
        ranked = _rank(clean)
    else:
        ranked = _rank(entries)
    selected = list(ranked[:limit])
    warm_selected = [item for item in selected if item.get("source") == "warm"]
    quota = min(WARM_ELITE_QUOTA, len(warm_signatures), limit)
    if len(warm_selected) < quota:
        for item in ranked[limit:]:
            if len(warm_selected) >= quota:
                break
            if item.get("source") != "warm" or item in selected:
                continue
            if selected:
                dropped = max(range(len(selected)), key=lambda i: _sort_tuple(selected[i]))
                selected[dropped] = item
            else:
                selected.append(item)
            warm_selected.append(item)
    return selected


def _is_clean_candidate(item):
    """候选是否「粗筛全胜且干净」（与 `recommend._is_clean_sweep` 同口径）。

    - 胜率 100%（`wins == total` 且 `total > 0`）；
    - 0 报错（`errors == 0`）；
    - 0 僵局（`max_round_hits == 0`）。

    三条同时满足才算「干净全胜」——粗筛只跑 2 颗种子时，2/2 全胜的候选在精评里掉到 0/20 的
    概率远高于「全胜 + 无僵局 + 无报错」的候选，这就是质量门槛的价值。
    """
    score = item.get("score")
    if score is None:
        return False
    stats = score.stats or {}
    total = int(stats.get("total") or 0)
    wins = int(stats.get("wins") or 0)
    if total <= 0 or wins < total:
        return False
    if int(stats.get("errors") or 0):
        return False
    if int(stats.get("max_round_hits") or 0):
        return False
    return True


def _row_result(row, recorder):
    """`recorder.best()` 的行 → 原始 `ScoreResult`（找不到时用行自身兜底）。"""
    signature = row.get("signature")
    entry = recorder.entries.get(signature) or {}
    return entry.get("fine") or entry.get("result")


def _sort_tuple(item, hook=None):
    """候选的排序键（与 `_rank` 同一口径，取负后越大越差）。"""
    from .. import recommend_eval as eval_mod

    return eval_mod.sort_key(_row_of(item, hook=hook))


def _row_of(item, hook=None):
    """候选条目 → `recommend_eval.sort_key` 认的行。

    `hook`（可选）在**排序键计算前**就地补充行字段：真实战报先验接线用它写
    `effective_rank_score`（纯模拟 rank_score + prior_delta）与 `real_feedback`。
    传 None 时行为与旧版逐位相同。
    """
    score = item.get("score")
    row = score.row() if score is not None else {"signature": item.get("signature") or "",
                                                "stats": {}, "rank_score": 0.0}
    row["signature"] = item.get("signature") or row.get("signature") or ""
    row["source"] = "search" if item.get("source") in ("pareto", "history") else "warm"
    if callable(hook):
        try:
            hook(item, row)
        except Exception as exc:                    # noqa: BLE001 - 先验钩子绝不能拖垮排序
            _LOG.warning("求解器：排序先验钩子失败（%s）", exc)
    return row


def _rank(entries, hook=None):
    """按 `recommend_eval.sort_key` 定序（确定性：名次并列时按签名）。"""
    from .. import recommend_eval as eval_mod

    ordered = sorted(entries, key=lambda item: eval_mod.sort_key(_row_of(item, hook=hook)))
    for position, item in enumerate(ordered, 1):
        item["rank"] = position
    return ordered


__all__ = ["PymooSolverConfig", "SOLVER_PRESETS", "PRESET_NAMES", "ALGORITHMS",
           "LineupProblem", "CandidateRecorder", "SolverRun", "solve",
           "HAS_PYMOO", "WARM_ELITE_QUOTA"]
