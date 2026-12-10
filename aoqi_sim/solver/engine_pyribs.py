# -*- coding: utf-8 -*-
"""pyribs MAP-Elites 质量多样性求解器（第 3 层：环境守阵池通用强阵 + 互补阵容包）。

设计规格：docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md §2.2 / §4.3（场景 B）/
§5.2 / §6 M3。

**为什么是 MAP-Elites 而不是只找「一套最高分」**：环境守阵池里同时存在速攻阵、续航反打阵、
控制阵……一套阵再强也有打不动的类型。MAP-Elites 把「行为空间」切成网格，每格只留该行为
最能打的那套，于是自然得到一组**风格迥异**的强阵；再用贪心最大覆盖（
objectives.select_portfolio）从里面挑 2~3 套互补阵容包。

**2D 行为描述符（BD）**（compute_behavior_descriptor，值域严格钳在 [0,1]×[0,1]）：

- 轴 0「阵容骨架 / 体系」：主力英雄技体系分组（不同英雄技 → 不同分段）+ 前排承伤/防坦/
  输出占比（由图鉴职业构成给出）。不同核心体系稳健落进不同列；
- 轴 1「先手 / 节奏」：全队开战面板总速度在背包可选阵容中的**分位** + 实测先手率
  first_side_rate 与回合节奏（速攻低回合 vs 续航高回合）。

**网格怎么存基因组**：ribs 的 GridArchive 只收浮点解向量，而 LineupGenome 是变长结构。
这里用一个**整数索引注册表**把 genome 映射成浮点下标（solution_dim=1），既完整使用
GridArchive 的 add / sample_elites / stats（qd_score / coverage / num_elites / obj_max），
又不把变长结构塞进浮点向量丢精度。

**种子红线**：搜索期种子（粗筛 / 精评）与 holdout 种子严格不交，重叠时直接抛 ValueError。

**Python 3.8 语法红线**：不写运行时 list[int]、不用 match / str.removeprefix。
"""
from __future__ import annotations

import bisect
import hashlib
import logging
import os
import random
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .genome import SLOT_COUNT, LineupGenome, RosterMap
from .objectives import DefenderSpec, MetaPoolObjective, pool_metrics, select_portfolio
from .scorer import EvalBudget, ScoreResult

_LOG = logging.getLogger(__name__)

try:                                                 # 只有装了 ribs 才能真的跑 MAP-Elites
    import numpy as np
    from ribs.archives import GridArchive
    HAS_RIBS = True
except Exception:                                    # noqa: BLE001 - 缺依赖时只留常量
    np = None                                        # type: ignore
    GridArchive = None                               # type: ignore
    HAS_RIBS = False

#: 求解器后端名（报告里 evaluation.solver_backend 的取值）
SOLVER_BACKEND = "pyribs"

#: BD 轴 0 里英雄技体系分段的段数（不同英雄技落到不同分段）
HERO_SEGMENTS = 8

#: BD 轴 1 里「速度分位」与「实测节奏」的权重
SPEED_WEIGHT = 0.65
RHYTHM_WEIGHT = 0.35

#: BD 轴 0 里「英雄技体系」与「前排架构」的权重
HERO_WEIGHT = 0.65
FRONT_WEIGHT = 0.35

#: 前瞻采样里「高分精英」与「随机精英」的比例（质量 vs 探索）
EXPLOIT_RATIO = 0.5

#: 精评挑精英时要求的最小结构差异（主精灵 Jaccard 距离），保证互补而非雷同
FINE_MIN_DISTANCE = 0.20

#: 精评候选池 = `FINE_POOL_FACTOR × fine_top_k`（上限 FINE_POOL_MAX）。
#: 为什么要放大：互补阵容包的本质是「不同流派打不同守阵」，只拿排名最靠前的几套去组合，
#: Oracle 覆盖几乎不会提升（实测 3 套包只比单套高 3.3 pp）；把「按行为格分散」的精英都
#: 精评一遍，组合器才有真材料可挑。
FINE_POOL_FACTOR = 2.5
FINE_POOL_MAX = 40

#: 「去盾转矛」变体占比**已停用**（2026-12-09 去职业化）。
#:
#: 历史：2026-12-08 给每条热启动骨架再生成一个「纯盾位 -> 破盾/高输出核心」变体，
#: 按 0.5 的比例混进初始池。这属于**按职业筛选与替换**，与主人「不搞职业限制/职业歧视」
#: 的口径直接冲突，因此彻底停用：
#:
#: - 常量保留为 0.0（外部 import 兼容），`_initial_genomes` **不再生成任何变体**；
#: - 反平局改用纯实战结果梯度（`progress_score` / `progress_shaping_bonus`）与
#:   纯技能机制对策（`counter_sub` 的破盾/驱散/降魂）。
DESHIELD_VARIANT_RATIO = 0.0

#: 代间高平局检测阈值（anti-draw）：与 `engine_pymoo` 的 GEN_DRAW_ALERT_*
#: 同一口径，两个后端的行为必须一致。**只用于记账**，不再改任何按职业替换的算子权重。
GEN_DRAW_ALERT_RATE = 0.35
GEN_DRAW_ALERT_MAX_WIN_RATE = 0.35

#: 历史常量（已停用）：高平局时曾把「去盾转矛」抬到的权重。
#: 保留导出只为外部 import 兼容，默认链路不再读它改算子权重。
DESHIELD_HIGH_DRAW_WEIGHT = 0.0

#: 速度分位采样数（确定性随机，用于估计「背包可选阵容总速度」的分布）
SPEED_SAMPLES = 1024

#: 过拟合告警门槛（2026-12-09，与 `runner.HOLDOUT_OVERFIT_*` 同口径）。
#:
#: 只在本模块自持一份（`runner` 会 import 本模块，反向 import 会成环）。数值必须与
#: `runner.HOLDOUT_OVERFIT_MIN_SAMPLES` / `runner.HOLDOUT_OVERFIT_GAP` 保持一致——
#: 两边口径不同会让「pymoo 说没事、map_elites 说有问题」，验收无法互相对照。
HOLDOUT_OVERFIT_MIN_SAMPLES = 6
HOLDOUT_OVERFIT_GAP = 0.20

#: 互补阵容包套数的合法上限（与 recommend_jobs.PORTFOLIO_SIZE_RANGE 的 1..6 对齐）
PORTFOLIO_SIZE_MAX = 6

#: 求解器预算档位（fast ≈ 700 场、standard ≈ 5200 场、deep ≈ 12000 场）
PYRIBS_PRESETS = {
    # holdout（2026-12-09 默认开启轻量独立验证）：与引擎 pymoo 侧同口径——standard 10 颗、
    # deep 16 颗、fast 0 颗；只对互补阵容包的候选各跑一次，不消耗 `max_sim_calls` 搜索预算。
    "fast": {"grid_dims": (5, 4), "iterations": 3, "batch_size": 10, "anchor_size": 12,
             "coarse_seeds": 2, "fine_top_k": 6, "fine_seeds": 3, "portfolio_size": 3,
             "max_sim_calls": 900, "history_size": 60, "holdout_seeds": 0},
    "standard": {"grid_dims": (6, 5), "iterations": 6, "batch_size": 16, "anchor_size": 18,
                 "coarse_seeds": 2, "fine_top_k": 12, "fine_seeds": 4,
                 "portfolio_size": 3, "max_sim_calls": 5200, "history_size": 120,
                 "holdout_seeds": 10},
    "deep": {"grid_dims": (7, 6), "iterations": 10, "batch_size": 20, "anchor_size": 20,
             "coarse_seeds": 3, "fine_top_k": 16, "fine_seeds": 6,
             "portfolio_size": 3, "max_sim_calls": 12000, "history_size": 200,
             "holdout_seeds": 16},
}
PRESET_NAMES = ("fast", "standard", "deep")


# ---------------------------------------------------------------- 配置

@dataclass
class PyribsSolverConfig:
    """一次 MAP-Elites 求解的全部旋钮（字段与设计规格 §6 M3 一致）。

    anchor_size 是粗评层的锚点守阵数；fine_top_k / fine_seeds 是精评层的套数与种子数；
    portfolio_size 是互补阵容包的套数（2~3）；max_sim_calls 是硬仿真预算上限。
    """

    grid_dims: Tuple[int, int] = (6, 5)
    iterations: int = 6
    batch_size: int = 16
    anchor_size: int = 18
    coarse_seeds: int = 2
    fine_top_k: int = 12
    fine_seeds: int = 4
    portfolio_size: int = 3
    seed_base: int = 0
    holdout_seeds: int = 0
    holdout_seed_start: int = 1000
    zero_template: bool = False
    warm_ratio: float = 0.5
    rng_seed: int = 42
    max_rounds: Optional[int] = None
    max_sim_calls: Optional[int] = 5200
    preset: str = "standard"
    workers: int = 1
    history_size: int = 120

    def validate(self):
        """参数自检（中文原因）；非法值直接抛 ValueError，绝不在求解中途才炸。"""
        dims = self.grid_dims
        if not isinstance(dims, (tuple, list)) or len(dims) != 2:
            raise ValueError("grid_dims 应为两个正整数（收到 %r）" % (dims,))
        for value in dims:
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError("grid_dims 每一项都应是正整数（收到 %r）" % (dims,))
        for name in ("iterations", "batch_size", "anchor_size", "coarse_seeds",
                     "fine_top_k", "fine_seeds", "portfolio_size", "history_size"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("%s 应为非负整数（收到 %r）" % (name, value))
        if self.batch_size < 1:
            raise ValueError("batch_size 至少 1（收到 %d）" % self.batch_size)
        if self.anchor_size < 1:
            raise ValueError("anchor_size 至少 1（收到 %d）" % self.anchor_size)
        if self.coarse_seeds < 1:
            raise ValueError("coarse_seeds 至少 1（收到 %d）" % self.coarse_seeds)
        if self.fine_seeds < self.coarse_seeds:
            raise ValueError("fine_seeds（%d）不能小于 coarse_seeds（%d）"
                             % (self.fine_seeds, self.coarse_seeds))
        # 上限与 recommend_jobs.PORTFOLIO_SIZE_RANGE（1..6）对齐：求解器内部再有自己的
        # 收窄口径就会让 API/CLI 两层说法不一致（P1-9）。
        if not 1 <= self.portfolio_size <= PORTFOLIO_SIZE_MAX:
            raise ValueError("portfolio_size 只支持 1~%d（收到 %d）"
                             % (PORTFOLIO_SIZE_MAX, self.portfolio_size))
        if self.holdout_seeds < 0:
            raise ValueError("holdout_seeds 不能为负数（收到 %d）" % self.holdout_seeds)
        if not 0.0 <= float(self.warm_ratio) <= 1.0:
            raise ValueError("warm_ratio 应在 0–1（收到 %r）" % (self.warm_ratio,))
        self.search_seeds();        # 顺带做一次种子不交校验，早失败早报错
        return self

    # ---- 种子分区（搜索期 与 holdout 严格不交）----

    def search_span(self):
        """搜索期种子区间长度：max(coarse_seeds, fine_seeds)。"""
        return max(int(self.coarse_seeds), int(self.fine_seeds))

    def search_seeds(self):
        """搜索期种子全集（粗筛 / 精评都从这里取），与 holdout 严格不交。

        重叠时抛 ValueError——这是设计规格 §7 的第二条硬红线（防种子过拟合）。
        """
        base = int(self.seed_base or 0)
        span = self.search_span()
        search = list(range(base, base + span))
        count = int(self.holdout_seeds or 0)
        start = int(self.holdout_seed_start if self.holdout_seed_start is not None else 1000)
        holdout = list(range(start, start + count))
        overlap = sorted(set(search) & set(holdout))
        if overlap:
            raise ValueError(
                "holdout 种子与搜索期种子有交集（%d 颗：%d–%d）：搜索期 %d–%d，holdout %d–%d。"
                "holdout 起点必须 ≥ %d"
                % (len(overlap), min(overlap), max(overlap),
                   base, base + span - 1, start, start + count - 1, base + span))
        return search, holdout

    def stage_seeds(self):
        """两段种子：(粗筛, 精评累计)——后者是**前缀**而不是增量。"""
        search, _holdout = self.search_seeds()
        return search[:int(self.coarse_seeds)], search[:int(self.fine_seeds)]

    @classmethod
    def from_preset(cls, preset="standard", **overrides):
        """档位预设 + 逐项覆写 → 配置对象（非法档位/未知字段立刻报错）。"""
        if preset not in PYRIBS_PRESETS:
            raise ValueError("MAP-Elites 预算档位只能是：%s（收到 %r）"
                             % ("、".join(PRESET_NAMES), preset))
        values = dict(PYRIBS_PRESETS[preset])
        values["preset"] = preset
        for key in list(overrides):
            value = overrides[key]
            if value is None:
                continue
            if key not in values and key not in cls.__dataclass_fields__:
                raise ValueError("未知求解器参数 %r" % (key,))
            values[key] = value
        return cls(**values).validate()


# ---------------------------------------------------------------- 背包特征（BD 用）

class RosterMetrics(object):
    """背包侧的行为描述符素材：每只本体的速度、职业角色、极限速度分位分布。

    只读、纯内存、按 (src, roster) 对象身份缓存一次（同一次求解里反复调用 BD 不重算）。
    """

    def __init__(self, src, roster):
        self.src = src or {}
        self.roster = roster or {}
        self.mapping = RosterMap(self.roster, self.src)
        self.speeds = {}
        self.roles = {}
        for base in self.mapping.by_base:
            self.speeds[int(base)] = self._speed_of(int(base))
            self.roles[int(base)] = self._role_of(int(base))
        self._totals = None

    def _speed_of(self, base):
        """本体开战速度：背包实际养成速度优先，其次图鉴 speed（与 constraints 同源）。"""
        for pet in self.mapping.pets_of(base):
            value = pet.get("speed")
            if isinstance(value, bool) or value is None:
                continue
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
            if value > 0:
                return value
        record = self.mapping.dictionary.get(str(base)) or {}
        try:
            return max(0.0, float(record.get("speed") or 0.0))
        except (TypeError, ValueError):
            return 0.0

    def _role_of(self, base):
        """本体职业角色：("tank"|"dps"|"speed"|"support"|"other", 职业组号)。

        直接读图鉴 job（- 分隔的复合职业）并复用 jobs.py 的真基础职业表，绝不按个位猜。
        """
        from .. import jobs as jobs_mod

        record = self.mapping.dictionary.get(str(base)) or {}
        job = record.get("job")
        codes = jobs_mod.job_codes(job)
        base_job = jobs_mod.base_job(job)
        group = 4
        if base_job in ("神速", "神攻", "神平衡", "神盾"):
            group = ("神速", "神攻", "神平衡", "神盾").index(base_job)
        if base_job == "神盾" or 6 in codes or 24 in codes or 34 in codes:
            return ("tank", group)
        if base_job == "神速" or 21 in codes or 31 in codes:
            return ("speed", group)
        if base_job == "神攻" or 22 in codes or 32 in codes:
            return ("dps", group)
        if 4 in codes or 17 in codes or 18 in codes:
            return ("support", group)
        return ("other", group)

    def team_speed(self, genome):
        """全队开战面板总速度（**只计主精灵**，与引擎先手判定真口径一致）。

        `lineup.team_speed_detail` / `recommend_eval.input_speed_margin` 的口径是
        `relation.kind in (None,)`：只计主精灵，契约/召唤、神使、异灵、克隆都不计。
        旧写法把 `genome.links` 的目标速度也加进来，会把行为描述符（BD 的节奏轴）往
        「靠契约兽撑速度」的方向带偏，与引擎真实的先手判定脱节。
        """
        total = 0.0
        for slot, value in enumerate(genome.slots):
            if value is not None:
                total += self.speeds.get(int(value), 0.0)
        return float(total)

    def speed_percentile(self, genome):
        """全队总速度在「背包可选阵容」里的分位（0–1）。

        分布用确定性随机采样估计（固定种子 + 固定样本数 → 同一份背包恒等），
        这样 BD 是纯函数、可复现，不依赖调用顺序。
        """
        totals = self._seed_totals()
        if not totals:
            return 0.5
        value = self.team_speed(genome)
        position = bisect.bisect_left(totals, value)
        return min(1.0, max(0.0, float(position) / float(len(totals))))

    def _seed_totals(self):
        if self._totals is not None:
            return self._totals
        bases = sorted(self.speeds)
        totals = []
        if bases:
            rng = random.Random(20261206)
            for _ in range(SPEED_SAMPLES):
                size = rng.choice((5, 6))
                picks = rng.sample(bases, min(size, len(bases)))
                totals.append(sum(self.speeds[base] for base in picks))
        totals.sort()
        self._totals = totals
        return totals

    def hero_segment(self, genome):
        """英雄技体系分段（0–1）：不同英雄技 → 不同分段，同一英雄技稳定同段。

        先看「授予英雄技的那只精灵是什么职业组」，再在组内用技能号哈希细分三段——
        这样「神速系英雄技」与「神盾系英雄技」必然落在不同分段（体系差异可解释），
        同组内的不同技能号也能分开。
        """
        skill = genome.hero_skill_id
        if skill is None:
            return 0.5
        group = 4
        try:
            code = self.mapping.base_of(skill)
        except Exception:                            # noqa: BLE001 - 技能号不是 raceId，忽略
            code = None
        owner = None
        for _slot, value in enumerate(genome.slots):
            if value is None:
                continue
            record = self.mapping.dictionary.get(str(int(value))) or {}
            try:
                if int(record.get("heroSkillNo") or 0) == int(skill):
                    owner = int(value)
                    break
            except (TypeError, ValueError):
                continue
        if owner is not None:
            group = self.roles.get(owner, ("other", 4))[1]
        else:
            try:
                group = int(code or 4) % 5
            except (TypeError, ValueError):
                group = 4
        digest = int(hashlib.md5(str(int(skill)).encode("utf-8")).hexdigest()[:8], 16)
        sub = (digest % 3) / 3.0
        return min(1.0, max(0.0, (float(group) + sub) / 5.0))

    def front_profile(self, genome):
        """前排承伤 / 防坦 / 输出占比（0–1）：坦越多越高，纯速攻越低。"""
        mains = [int(value) for value in genome.slots if value is not None]
        if not mains:
            return 0.0
        tanks = 0
        speed = 0
        dps = 0
        for base in mains:
            role = self.roles.get(base, ("other", 4))[0]
            if role == "tank":
                tanks += 1
            elif role == "speed":
                speed += 1
            elif role == "dps":
                dps += 1
        size = float(len(mains))
        return min(1.0, max(0.0, 0.6 * (tanks / size) + 0.4 * (dps / size)))


_METRICS_CACHE = {}


def roster_metrics(src, roster):
    """取（并缓存）RosterMetrics：同一次求解里反复算 BD 不再重建索引。"""
    key = (id(src), id(roster))
    cached = _METRICS_CACHE.get(key)
    if cached is not None:
        return cached
    metrics = RosterMetrics(src, roster)
    _METRICS_CACHE[key] = metrics
    if len(_METRICS_CACHE) > 8:
        for old in list(_METRICS_CACHE)[:-4]:
            _METRICS_CACHE.pop(old, None)
    return metrics


def compute_behavior_descriptor(genome, src, roster, score_result=None, roster_meta=None):
    """基因 → 2D 行为描述符，值域严格钳在 [0.0, 1.0] × [0.0, 1.0]。

    轴 0（阵容骨架 / 体系）：HERO_WEIGHT × 英雄技体系分段 + FRONT_WEIGHT × 前排架构占比；
    轴 1（先手 / 节奏）：SPEED_WEIGHT × 全队总速度分位 + RHYTHM_WEIGHT × 实测节奏；
    实测节奏 = 0.5 × 先手率 + 0.5 × 回合效率（没有实测结果时取中性 0.5，绝不瞎猜）。
    """
    metrics = roster_meta or roster_metrics(src, roster)
    hero = metrics.hero_segment(genome)
    front = metrics.front_profile(genome)
    axis0 = HERO_WEIGHT * hero + FRONT_WEIGHT * front
    speed = metrics.speed_percentile(genome)
    rhythm = 0.5
    if score_result is not None:
        first = getattr(score_result, "first_side_rate", None)
        rounds = getattr(score_result, "avg_rounds", None)
        if isinstance(first, (int, float)) and not isinstance(first, bool):
            first_value = float(first)
        else:
            first_value = None
        if isinstance(rounds, (int, float)) and not isinstance(rounds, bool):
            rounds_value = max(0.0, min(1.0, 1.0 - float(rounds) / 20.0))
        else:
            rounds_value = None
        parts = [value for value in (first_value, rounds_value) if value is not None]
        if parts:
            rhythm = sum(parts) / float(len(parts))
    axis1 = SPEED_WEIGHT * speed + RHYTHM_WEIGHT * rhythm
    return (_clip01(axis0), _clip01(axis1))


def _clip01(value):
    """夹到 [0, 1]（NaN / 非数字一律 0.0，绝不让 BD 出网格）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 0.0
    if value != value:                                # NaN
        return 0.0
    return min(1.0, max(0.0, value))


# ---------------------------------------------------------------- 归档（GridArchive 包装）

class GenomeRegistry(object):
    """整数下标 ↔ LineupGenome 的注册表（GridArchive 的 solution 存下标）。

    为什么这样存：GridArchive 的 solution 必须是定长浮点向量，而 LineupGenome 是变长结构
    （9 格 + 关联 + 技能 + 元能技）。用「下标 = 注册表里的位置」既完整用上 ribs 的
    add / sample_elites / stats，又不丢精度、不改基因组语义。
    """

    def __init__(self):
        self.genomes = []
        self.index_of = {}

    def register(self, genome):
        """注册一套基因组 → 下标（同签名复用同一个下标，保证归档里不出现两份同一阵容）。"""
        signature = genome.signature()
        index = self.index_of.get(signature)
        if index is not None:
            return index
        index = len(self.genomes)
        self.genomes.append(genome)
        self.index_of[signature] = index
        return index

    def genome_at(self, solution):
        """GridArchive 返回的 solution 向量 → 基因组（越界/非法返回 None）。"""
        try:
            index = int(round(float(solution[0])))
        except (TypeError, ValueError, IndexError, KeyError):
            return None
        if 0 <= index < len(self.genomes):
            return self.genomes[index]
        return None

    def __len__(self):
        return len(self.genomes)


class QualityArchive(object):
    """ribs GridArchive 的薄包装：只管「登记精英」与「采样 / 统计」。

    依赖缺失（没有 ribs）时 register 直接返回 False，调用方据此走「无归档」的降级路径
    （仍能跑完一次搜索并给出候选，只是没有网格统计）。
    """

    def __init__(self, config, seed=None):
        self.config = config
        self.registry = GenomeRegistry()
        self.available = bool(HAS_RIBS)
        self.archive = None
        self.duplicates = 0
        self.improvements = 0
        self.added = 0
        if not self.available:
            return
        dims = config.grid_dims
        self.archive = GridArchive(solution_dim=1, dims=(int(dims[0]), int(dims[1])),
                                   ranges=[(0.0, 1.0), (0.0, 1.0)],
                                   seed=int(config.rng_seed if seed is None else seed))

    @property
    def cells(self):
        """网格总格数（dims 之积）。"""
        dims = self.config.grid_dims
        return int(dims[0]) * int(dims[1])

    def register(self, genome, objective, descriptor):
        """把一套（基因组, 目标值, 2D 行为描述符）写进网格 → 是否改变了归档。

        目标值越大越好（这里是加权通吃分，已取正）；ribs 的 add 会自己处理「同格只留更好」
        与「新格直接占用」，返回值 status 里 NEW=2 / IMPROVE_EXISTING=1 / NOT_ADDED=0。
        """
        if not self.available or self.archive is None:
            return False
        index = self.registry.register(genome)
        if isinstance(objective, bool) or not isinstance(objective, (int, float)):
            return False
        if objective != objective:                    # NaN 不许进归档
            return False
        values = []
        for value in (descriptor or (0.0, 0.0)):
            values.append(_clip01(value))
        while len(values) < 2:
            values.append(0.0)
        solution = np.array([[float(index)]], dtype=float)
        measures = np.array([[float(values[0]), float(values[1])]], dtype=float)
        objective_array = np.array([float(objective)], dtype=float)
        try:
            status = self.archive.add(solution=solution, objective=objective_array,
                                      measures=measures)
        except Exception as exc:                      # noqa: BLE001 - 归档失败不能拖垮搜索
            _LOG.warning("MAP-Elites 归档写入失败：%s", exc)
            return False
        code = int(np.asarray(status.get("status")).ravel()[0])
        if code == 2:
            self.added += 1
            return True
        if code == 1:
            self.improvements += 1
            return True
        self.duplicates += 1
        return False

    def elites(self):
        """归档里全部精英 → [{"genome", "objective", "measures", "cell"}]（按目标值降序）。

        读取方式走 GridArchive.data() 的列式数组 + 已占用格掩码，保证「网格里有什么」
        与 ribs 自己的一致（不另存一份平行状态，避免两边漂移）。
        """
        out = []
        if not self.available or self.archive is None:
            return out
        try:
            data = self.archive.data()
            solutions = data["solution"]
            objectives = data["objective"]
            measures = data["measures"]
            indices = data["index"]
        except Exception as exc:                      # noqa: BLE001 - 归档异常按空处理
            _LOG.warning("MAP-Elites 归档读取失败：%s", exc)
            return out
        # ribs 0.8 的 data() 只返回**已占用格**的行（不是整张网格），index 是平铺格号。
        for position in range(len(objectives)):
            genome = self.registry.genome_at(solutions[position])
            if genome is None:
                continue
            out.append({"genome": genome,
                        "objective": float(objectives[position]),
                        "descriptor": (float(measures[position][0]),
                                       float(measures[position][1])),
                        "cell": int(indices[position])})
        out.sort(key=lambda item: (-item["objective"], str(item["genome"].signature())))
        return out

    def sample(self, n, rng, exploit_ratio=EXPLOIT_RATIO):
        """采样 n 套精英作父代：**先保证跨格分散**，再按质量加权补足。

        为什么不是「按质量排序取前 N」：那样每一代都从同一批高分格里取父代，网格另一半
        永远填不满（实测 20 代后 coverage 仍只有 26.7%）。这里每代**遍历全部已占据的格**，
        每格抽一套，剩余名额再按「前 50% 高质量段」补——既推进高分，也让每个已发现的流派
        持续产生后代。
        """
        items = self.elites()
        if not items:
            return []
        count = max(0, int(n))
        if count <= 0:
            return []
        by_cell = {}
        for item in items:
            by_cell.setdefault(int(item.get("cell") or 0), []).append(item)
        cells = sorted(by_cell)
        picked = []
        # **高分格优先**（Phase 2B）：格数多于名额时按「该格最高目标值」降序取，
        # 而不是只按格号。旧实现偏见：格号小的先入选，与质量无关。
        if len(cells) > count:
            cells = sorted(cells, key=lambda cell: (-max(
                item["objective"] for item in by_cell[cell]), cell))[:count]
        for cell in cells:
            picked.append(by_cell[cell][rng.randrange(len(by_cell[cell]))])
        if len(picked) < count:
            # 剩下的名额按**质量加权**抽（不做简单两段切分）：目标值越高的格被抓去当父代
            # 的概率越大，同时保留尾部格子持续产生后代（否则网格另一半永远填不满）。
            weights = []
            for item in items:
                value = float(item.get("objective") or 0.0)
                weights.append(max(1e-6, value) ** 2)
            total = sum(weights)
            if total <= 0:
                weights = [1.0] * len(items)
                total = float(len(items))
            while len(picked) < count:
                target_value = rng.random() * total
                cursor = 0.0
                chosen = items[-1]
                for index, item in enumerate(items):
                    cursor += weights[index]
                    if cursor >= target_value:
                        chosen = item
                        break
                picked.append(chosen)
        rng.shuffle(picked)
        return picked[:count]

    def stats(self):
        """归档统计（报告里的 archive_summary 直接用）。"""
        block = {"backend": SOLVER_BACKEND, "enabled": bool(self.available),
                 "grid_dims": [int(value) for value in self.config.grid_dims],
                 "cells": self.cells, "qd_score": 0.0, "coverage": 0.0,
                 "num_elites": 0, "obj_max": 0.0, "obj_mean": 0.0,
                 "registered": len(self.registry), "added": int(self.added),
                 "improvements": int(self.improvements),
                 "not_added": int(self.duplicates)}
        if not self.available or self.archive is None:
            block["reason"] = "ribs_missing"
            return block
        try:
            stats = self.archive.stats
        except Exception as exc:                      # noqa: BLE001
            block["reason"] = "stats_failed:%s" % (type(exc).__name__,)
            return block
        block.update({"qd_score": float(getattr(stats, "qd_score", 0.0) or 0.0),
                      "coverage": float(getattr(stats, "coverage", 0.0) or 0.0),
                      "num_elites": int(getattr(stats, "num_elites", 0) or 0),
                      "obj_max": float(getattr(stats, "obj_max", 0.0) or 0.0),
                      "obj_mean": float(getattr(stats, "obj_mean", 0.0) or 0.0),
                      "norm_qd_score": float(getattr(stats, "norm_qd_score", 0.0) or 0.0)})
        return block


# ---------------------------------------------------------------- 求解结果

@dataclass
class PyribsRun:
    """一次 MAP-Elites 求解的原始产出（runner 负责把它变成报告）。"""

    candidates: List[Dict[str, Any]] = field(default_factory=list)
    finalists: List[Dict[str, Any]] = field(default_factory=list)
    portfolio: Optional[Dict[str, Any]] = None
    holdout: Optional[Dict[str, Any]] = None
    archive: Dict[str, Any] = field(default_factory=dict)
    search_stats: Dict[str, Any] = field(default_factory=dict)
    timings: Dict[str, float] = field(default_factory=dict)
    evaluation: Dict[str, Any] = field(default_factory=dict)



# ---------------------------------------------------------------- 多守阵共享评估池

#: 共享评估池的 Worker 常驻状态（一个进程一份：resources + 逐守阵敌方缓存）
_SHARED_WORKER = {}

#: D2 防 OOM：每个 Worker 进程内的守阵缓存 / 战斗输入缓存 LRU 上限。
#: 184 条全量池 × 几十套候选如果不设上限，单进程会累积数千份完整战斗输入 dict，
#: 多进程下直接吃爆 32 GB 内存。按 LRU 封顶后，锚点期（12–20 条）接近 100% 命中，
#: 184 条全量精评期内存也严格可控。
SHARED_CACHE_LIMIT = 48
SHARED_INPUT_LIMIT = 32
#: 多进程单次提交给 ProcessPoolExecutor 的窗口上限，避免数千份带 opponent 的 job 一次塞满 IPC 管道
SHARED_SUBMIT_WINDOW = 256


def _lru_get(mapping, key):
    if key not in mapping:
        return None
    mapping.move_to_end(key)
    return mapping[key]


def _lru_put(mapping, key, value, limit):
    mapping[key] = value
    mapping.move_to_end(key)
    while len(mapping) > limit:
        mapping.popitem(last=False)


def shared_worker_init(config):
    """共享评估池 Worker 初始化：优先从共享内存还原上下文，否则读磁盘快照/冷加载。

    与 recommend_sweep / recommend_eval 的 worker 完全同一套上下文分发协议
    （`share_context_to_memory` → `pickle.loads`），只是**不在初始化时绑定某一条守阵**：
    守阵缓存改为按 job 里的 defender 键懒建（一个 Worker 会打多条守阵）。
    """
    from .. import recommend_eval as eval_mod

    started = time.perf_counter()
    source = "cold"
    context = (config or {}).get("context")
    if context is not None:
        source = "inprocess"
    shm_info = (config or {}).get("shm")
    if isinstance(shm_info, dict) and shm_info.get("name"):
        try:
            context = eval_mod.context_from_shared(shm_info)
            source = "shm"
        except Exception:                            # noqa: BLE001 - 共享内存失效就回退
            context = None
            source = "shm-fallback"
    if context is None:
        context = eval_mod.load_context(cache_dir=config.get("cache_dir"),
                                        program_dir=config.get("program_dir"),
                                        roster_path=config.get("roster_path"),
                                        offline=config.get("offline", True))
        if source == "cold":
            source = str(context.get("context_source") or "cold")
    _SHARED_WORKER.clear()
    _SHARED_WORKER.update({"context": context,
                           "caches": OrderedDict(),
                           "inputs": OrderedDict(),
                           "bans": (config or {}).get("bans"),
                           "stats": {"resource_loads": 1, "defender_builds": 0,
                                     "candidates_built": 0, "seeds_run": 0,
                                     "defenders": 0, "pid": os.getpid(),
                                     "context_source": source,
                                     "init_seconds": round(
                                         time.perf_counter() - started, 4)}})
    return dict(_SHARED_WORKER["stats"])


def shared_worker_eval(job):
    """一个 job = 一套攻阵 × **一条**守阵 × 若干种子 → 逐场轻量结果。

    job 字段：`{"index", "defender", "scene", "mode", "code", "affix", "seeds",
    "max_rounds"}`；`defender` 是 `arena.opponent_of` 同构的对手 dict。
    与 `recommend_eval.worker_eval` 的返回结构保持一致（runs / timings / worker），
    所以上层统计、Wilson 区间与刷分护栏逐字段相同。
    """
    from .. import recommend_eval as eval_mod

    if not _SHARED_WORKER:
        raise RuntimeError("共享评估池 Worker 未初始化：请先调用 shared_worker_init(config)")
    state = _SHARED_WORKER
    key = str(job.get("defender_id") or job.get("index"))
    cache = _lru_get(state["caches"], key) if isinstance(state["caches"], OrderedDict) \
        else state["caches"].get(key)
    if cache is None:
        cache = eval_mod.DefenderCache(state["context"], job.get("defender") or {},
                                       job.get("scene") or "排位赛",
                                       mode=job.get("mode"))
        if isinstance(state["caches"], OrderedDict):
            _lru_put(state["caches"], key, cache, SHARED_CACHE_LIMIT)
        else:
            state["caches"][key] = cache
        state["stats"]["defender_builds"] += 1
        state["stats"]["defenders"] = len(state["caches"])
    started = time.perf_counter()
    # D3（2026-12-07）：攻方档位必须取**攻方自己**的配置 —— 显式 job.affix > 攻方阵型代码顶层 a
    # > 0，绝不能像旧实现那样回落成守阵的 `cache.affix`（那会把守方 addpi 偷给攻方）。
    # 求解器顶层（runner/recommend）已经把「未指定 = 按守阵同款」显式化成一个整数再下发，
    # 所以这条共享 worker 路径只需要正确解析显式值 / 代码值。
    from ..lineup import resolve_left_affix

    affix = job.get("affix")
    effective, _affix_source = resolve_left_affix(explicit=affix, code=job.get("code"))
    input_key = (job.get("code"), effective, str(key))
    inp = _lru_get(state["inputs"], input_key) if isinstance(state["inputs"], OrderedDict) \
        else state["inputs"].get(input_key)
    error = None
    if inp is None:
        try:
            inp, _warnings = eval_mod.build_input(cache, job.get("code"), effective,
                                                  mode=job.get("mode"),
                                                  bans=state.get("bans"))
        except Exception as exc:                     # noqa: BLE001 - 单套失败不拖垮整批
            error = "装配失败：%s：%s" % (type(exc).__name__, exc)
        if inp is not None:
            if isinstance(state["inputs"], OrderedDict):
                _lru_put(state["inputs"], input_key, inp, SHARED_INPUT_LIMIT)
            else:
                state["inputs"][input_key] = inp
            state["stats"]["candidates_built"] += 1
    seeds = [int(seed) for seed in (job.get("seeds") or ())]
    if inp is None:
        return {"index": job.get("index"), "defender_id": job.get("defender_id"),
                "error": error,
                "runs": [{"seed": seed, "winner": None, "rounds": None, "reason": None,
                          "alive": None, "unsupported": 0, "unsupported_unique": 0,
                          "unsupported_samples": [], "max_round_hit": False,
                          "error": error} for seed in seeds],
                "timings": {"build_seconds": time.perf_counter() - started,
                            "run_seconds": 0.0},
                "worker": dict(state["stats"])}
    build_seconds = time.perf_counter() - started
    limit = job.get("max_rounds")
    run_started = time.perf_counter()
    try:
        runs = eval_mod.run_seeds(inp, seeds, state["context"]["plugins"],
                                  max_rounds=limit)
    except Exception as exc:                         # noqa: BLE001 - 单套失败不拖垮整批
        runs = [{"seed": seed, "winner": None, "rounds": None, "reason": None,
                 "alive": None, "unsupported": 0, "unsupported_unique": 0,
                 "unsupported_samples": [], "max_round_hit": False,
                 "error": "跑批失败：%s：%s" % (type(exc).__name__, exc)}
                for seed in seeds]
    state["stats"]["seeds_run"] += len(runs)
    return {"index": job.get("index"), "defender_id": job.get("defender_id"),
            "runs": runs,
            "timings": {"build_seconds": build_seconds,
                        "run_seconds": time.perf_counter() - run_started},
            "worker": dict(state["stats"])}


class SharedSimulationPool(object):
    """**一个进程池打多条守阵**：SimulatorScorer 的 pool_factory 扩展点实现。

    为什么需要：`SimulatorScorer` 默认给每条守阵各建一个 EvalPool（M2 单守阵场景刚好 1 个），
    但 M3 的环境池有 60~184 条守阵——那就是 60~184 个进程池、上千个 Worker 进程，
    内存直接爆掉。这里把「进程池」与「守阵」解耦：池只建一次，Worker 按需为每条守阵
    懒建 `DefenderCache`，与 `recommend_sweep` 的 sweep_worker 同一套做法。
    """

    def __init__(self, context, workers=1, bans=None, cache_dir=None, program_dir=None,
                 roster_path=None, offline=True):
        self.context = context
        self.workers = max(1, int(workers or 1))
        self.bans = bans.to_dict() if hasattr(bans, "to_dict") else bans
        self.config = {"cache_dir": cache_dir, "program_dir": program_dir,
                       "roster_path": roster_path, "offline": offline,
                       "bans": self.bans}
        self._executor = None
        self._shm = None
        self._refs = 0
        self.shared_seconds = 0.0
        self.replies = 0

    # ---- 生命周期 ----

    def share(self):
        """把父进程上下文写进共享内存（幂等；失败则 Worker 各自读磁盘快照）。"""
        if self.workers <= 1 or self._shm is not None:
            return False
        from .. import recommend_eval as eval_mod

        block, info = eval_mod.share_context_to_memory(self.context)
        if block is None or not info:
            return False
        self._shm = block
        self.config["shm"] = dict(info)
        return True

    def prepare(self):
        """提前建池（幂等）：Worker 在第一批任务到来前就开始还原上下文。"""
        if self.workers <= 1 or self._executor is not None:
            return False
        from concurrent.futures import ProcessPoolExecutor

        import multiprocessing

        started = time.perf_counter()
        context = multiprocessing.get_context("spawn")
        self._executor = ProcessPoolExecutor(max_workers=self.workers,
                                             mp_context=context,
                                             initializer=shared_worker_init,
                                             initargs=(self.config,))
        self.shared_seconds += time.perf_counter() - started
        return True

    def submit(self, jobs):
        """跑一批带守阵标识的 job → 回复列表（顺序与入参一致）。"""
        jobs = list(jobs or ())
        if not jobs:
            return []
        self.replies += len(jobs)
        if self.workers <= 1:
            if not _SHARED_WORKER or _SHARED_WORKER.get("context") is not self.context:
                shared_worker_init({"context": self.context, "bans": self.bans})
                _SHARED_WORKER["context"] = self.context
            return [shared_worker_eval(job) for job in jobs]
        self.prepare()
        window = max(self.workers * 8, SHARED_SUBMIT_WINDOW)
        if len(jobs) <= window:
            return list(self._executor.map(shared_worker_eval, jobs, chunksize=1))
        out = []
        for offset in range(0, len(jobs), window):
            chunk = jobs[offset:offset + window]
            out.extend(self._executor.map(shared_worker_eval, chunk, chunksize=1))
        return out

    def summary(self):
        """诊断摘要（报告 evaluation 里的 pool 段）。"""
        return {"workers": self.workers, "pool_builds": 1 if self._executor else 0,
                "shared_pool": True, "shm_enabled": bool(self._shm),
                "replies": int(self.replies)}

    def acquire(self):
        """引用计数 +1（每个守阵句柄持有一份）。"""
        self._refs += 1
        return self

    def release(self):
        """引用计数 −1（**不销毁进程池**：Worker 的 10 s 资源加载必须能跨批次复用）。

        为什么不在归零时关池：`SimulatorScorer` 每次打分都要给每条守阵拿一个句柄，
        批量重评（基准脚本、holdout 复跑、上层反复调 solve_pool）会来回建好几个 scorer。
        如果每次归零就关池，每个 Worker 都要重付 10 s 资源加载，实测 30 条守阵的重评从
        「一次 2 分钟」退化成「十几分钟」。进程池的生命周期因此归**工厂**管（调用方显式
        `factory.close()`），句柄只负责计数。
        """
        self._refs = max(0, self._refs - 1)
        return self._refs <= 0

    def close(self):
        """关闭进程池与共享内存（重复调用安全）。"""
        if self._executor is not None:
            try:
                self._executor.shutdown(wait=True)
            except Exception:                        # noqa: BLE001 - 收尾不能抛
                _LOG.warning("关闭共享评估池失败", exc_info=True)
            self._executor = None
        if self._shm is not None:
            from .. import recommend_eval as eval_mod

            try:
                eval_mod.release_shared_memory(self._shm)
            except Exception:                        # noqa: BLE001
                _LOG.warning("释放共享内存失败", exc_info=True)
            self._shm = None


class SharedPoolHandle(object):
    """`SimulatorScorer` 眼里「某一条守阵的池」，实际共用同一个 SharedSimulationPool。

    实现 `EvalPool` 的四个方法（`use_context` / `share_context` / `prepare` / `evaluate`）。
    """

    def __init__(self, shared, defender, scene_name, mode):
        self.shared = shared
        self.defender = defender
        self.defender_id = str(getattr(defender, "defender_id", "") or "")
        self.scene_name = scene_name or "排位赛"
        self.mode = mode
        self._cache = None
        shared.acquire()

    def use_context(self, context, cache, mode=None, bans=None):
        """workers=1 就地路径：登记缓存（不建池），评估时就地跑。"""
        self._cache = cache
        if mode is not None:
            self.mode = mode
        self.shared.context = context or self.shared.context
        return self

    def share_context(self, context):
        self.shared.share()
        return self

    def prepare(self):
        self.shared.prepare()
        return self

    def evaluate(self, jobs, target=None, stage=None):
        """把这一条守阵的一批 job 打上守阵标识，交给共享池执行。"""
        jobs = list(jobs or ())
        if not jobs:
            return {}
        if self.shared.workers <= 1:
            self._prime_inprocess()
        tagged = []
        for job in jobs:
            item = dict(job)
            item["defender"] = self.defender.opponent if self.defender is not None else {}
            item["defender_id"] = self.defender_id
            item["scene"] = self.scene_name
            item["mode"] = self.mode
            item["bans"] = self.shared.bans
            tagged.append(item)
        replies = self.shared.submit(tagged)
        out = {}
        for reply in replies:
            out[reply.get("index")] = reply
        return out

    def _prime_inprocess(self):
        """单进程路径：把共享池的就地 Worker 切到本守阵（与 EvalPool.use_context 同效）。

        首次调用时先按父进程这份上下文初始化（只为拿到 `_SHARED_WORKER` 里的缓存表），
        再把当前守阵的 DefenderCache 登记进去——**不重复加载资源**。
        """
        if not _SHARED_WORKER:
            shared_worker_init({"context": self.shared.context, "bans": self.shared.bans})
            _SHARED_WORKER["context"] = self.shared.context
        if self._cache is None:
            return
        key = self.defender_id
        _SHARED_WORKER["caches"][key] = self._cache
        _SHARED_WORKER["stats"]["defenders"] = len(_SHARED_WORKER["caches"])

    def worker_summary(self):
        return self.shared.summary()

    def close(self):
        self.shared.release()


class SharedPoolFactory(object):
    """工厂：`SimulatorScorer(pool_factory=...)` 每守阵调一次，返回共用同一个池的句柄。"""

    def __init__(self, context, workers=1, bans=None, cache_dir=None, program_dir=None,
                 roster_path=None, offline=True):
        self.shared = SharedSimulationPool(
            context, workers=workers, bans=bans, cache_dir=cache_dir,
            program_dir=program_dir, roster_path=roster_path, offline=offline)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def __call__(self, config, workers):
        defender = (config or {}).get("defender_spec")
        scene = (config or {}).get("scene_name") or "排位赛"
        mode = (config or {}).get("mode")
        return SharedPoolHandle(self.shared, defender, scene, mode)

    def close(self):
        """关闭进程池并释放共享内存（**由调用方持有工厂时负责调用**）。"""
        self.shared.close()

    def summary(self):
        return self.shared.summary()


# ---------------------------------------------------------------- 主流程

def solve(objective, model, config, defenders, anchor, warm_genomes=(),
          search_context=None, scorer=None, progress=None, log=None,
          metrics=None, code_fn=None, heldout=None):
    """跑完整条 MAP-Elites 流程 → PyribsRun（不做报告，不做 holdout 之外的 IO）。

    参数：

    - objective：MetaPoolObjective（在锚点池上打分）；
    - model：ConstraintModel（采样 + 修复 + 合法化）；
    - defenders：**全量**目标守阵池（精评与互补组合都在它上面做）；
    - anchor：锚点守阵池（粗评层）；
    - warm_genomes / search_context：热启动与领域算子上下文（可缺）。
    """
    if not HAS_RIBS:
        raise RuntimeError("缺少 ribs（pyribs）：请用 .venv-solver 环境运行求解器"
                           "（uv pip install ribs）")
    config = config.validate() if isinstance(config, PyribsSolverConfig) else config
    log = log or (lambda *_a, **_k: None)
    progress = progress or (lambda *_a, **_k: None)
    started = time.perf_counter()
    run = PyribsRun()
    roster = getattr(model, "roster", None)
    src = getattr(model, "src", None)
    roster_meta = metrics if metrics is not None else roster_metrics(src, roster)
    coarse_seeds, fine_seeds = config.stage_seeds()
    _search, holdout_seed_list = config.search_seeds()
    coarse_budget = EvalBudget(seeds=tuple(coarse_seeds), max_rounds=config.max_rounds,
                               stage="search")
    fine_budget = EvalBudget(seeds=tuple(fine_seeds), max_rounds=config.max_rounds,
                             stage="fine")
    target = scorer if scorer is not None else objective.scorer
    archive = QualityArchive(config)
    rng = random.Random(int(config.rng_seed))
    # `pop_size` 只用来决定「防早熟移民条数」（`max(2, pop_size // 10)`，<8 关闭）；
    # 环境池没有真正的种群概念，按 `batch_size` 当规模是同一量级、同一口径。
    operators = _Operators(model, search_context=search_context, seed=config.rng_seed,
                           log=log, roster=roster, src=src,
                           pop_size=int(config.batch_size))

    def describe(genome, result=None):
        return compute_behavior_descriptor(genome, src, roster, score_result=result,
                                           roster_meta=roster_meta)

    def evaluate(genomes):
        """批量打分 + 归档：一次调用 = 一批候选进一次 EvalPool。"""
        genomes = [genome.canonical() for genome in genomes or ()]
        if not genomes:
            return []
        results = list(target.score_batch(genomes, anchor, coarse_budget))
        pairs = []
        for genome, result in zip(genomes, results):
            metric = pool_metrics(result, anchor)
            descriptor = describe(genome, result)
            archive.register(genome, metric["weighted_rank_score"], descriptor)
            pairs.append((genome, result, metric, descriptor))
        return pairs

    # ---- 1. 初始注入：热启动 + 冷启动 ----
    phase = time.perf_counter()
    progress("加载资源：锚点守阵 %d 条（全量池 %d 条）…" % (len(anchor), len(defenders)))
    initial, inject_stats = _initial_genomes(config, model, warm_genomes, operators, rng,
                                             log=log)
    # **初始快速筛选（Phase 2B）**：热启动候选可能远超 `batch_size`/`anchor_size`
    # （环境池里有 60~120 套），全量对 18 条锚点跑 `coarse_seeds` 会一口吃光预算。
    # 这里先用 **1 颗种子** 把初始池筛一遍，只让最有希望的一批进网格——省下的预算
    # 全部留给进化与精评。
    # **初始注入按来源优先级截断**（Phase 2B，map_elites 的核心提速点）：
    #
    # 环境池的热启动池常有 60~120 套（战报胜阵 + 本人模板 + 守阵迁移），而 `fast` 档
    # 900 场预算里，仅「初始池 × 锚点（12~20 条）× coarse_seeds(2~3)」就要 1440~7200 场，
    # 一开始就把预算吃光，进化与精评只剩零头——这就是今日 map_elites 全胜率仅 19% 的
    # 直接原因。
    #
    # 口径（**绝不再多付一轮仿真**）：列表本身已按「来源优先级」排好（战报胜阵 > 本人
    # 模板 > 守阵迁移，见 `warm_start_genomes` 的生成顺序），因此直接保留前 `keep` 套即可；
    # 其余候选不注册（多样性由迭代进化补齐）。旧版「先跑 1 颗种子全量排序再截断」等于
    # 额外付 120×18 = 2160 场，反而更贵（实测 2026-12-08：内存涨到 10 GB、单文件测试
    # 从 4 分钟涨到 10 分钟以上）。
    keep = max(int(config.batch_size) * 2, int(config.anchor_size) * 2)
    if inject_stats.get("warm") and len(initial) > keep:
        inject_stats["prefilter"] = {"enabled": True, "candidates": len(initial),
                                     "kept": keep, "truncated": len(initial) - keep,
                                     "reason": "priority_truncate"}
        initial = initial[:keep]
        progress("粗筛：初始池按来源优先级保留 %d/%d 套（战报胜阵 > 模板 > 守阵迁移）…"
                 % (keep, inject_stats["prefilter"]["candidates"]))
    progress("生成候选：热启动 %d 套 + 冷启动 %d 套…"
             % (inject_stats.get("warm") or 0, inject_stats.get("cold") or 0))
    history = []
    seen = set()
    for pair in evaluate(initial):
        genome, result, metric, descriptor = pair
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        history.append({"genome": genome, "score": result, "metrics": metric,
                        "descriptor": descriptor, "source": "initial",
                        "signature": signature})
    run.timings["init"] = time.perf_counter() - phase
    progress("粗筛：初始 %d 套在锚点池上打分（最优加权通吃 %.1f%%）…"
             % (len(history), 100.0 * _best_weighted(history)))

    # ---- 2. 迭代进化 ----
    phase = time.perf_counter()
    generation_stats = []
    for iteration in range(int(config.iterations)):
        parents = archive.sample(config.batch_size, rng)
        parent_genomes = [item["genome"] for item in parents]
        if not parent_genomes:
            parent_genomes = [entry["genome"] for entry in history[:config.batch_size]]
        children = operators.produce(parent_genomes, config.batch_size)
        fresh = []
        for genome in children:
            genome = genome.canonical()
            signature = genome.signature()
            if signature in seen:
                continue
            seen.add(signature)
            fresh.append(genome)
        pairs = evaluate(fresh)
        for genome, result, metric, descriptor in pairs:
            history.append({"genome": genome, "score": result, "metrics": metric,
                            "descriptor": descriptor, "source": "evolve",
                            "signature": genome.signature()})
        # ---- 高平局自适应（anti-draw，2026-12-08）----
        # 与本代逐条结果同源统计（只读 ScoreResult，零额外仿真）：
        # 平均打满回合率 >= GEN_DRAW_ALERT_RATE 且没有高胜解 -> 抬升去盾转矛权重。
        draw = _note_generation_draw(pairs, operators)
        entry = {"iteration": iteration + 1, "children": len(fresh),
                 "produced": len(children),
                 "archive": archive.stats(),
                 "best_weighted": round(_best_weighted(history), 9),
                 "draw": draw}
        generation_stats.append(entry)
        progress("搜索：第 %d/%d 代，新增 %d 套（网格覆盖 %.1f%%，QD %.3f）…"
                 % (iteration + 1, int(config.iterations), len(fresh),
                    100.0 * float(entry["archive"].get("coverage") or 0.0),
                    float(entry["archive"].get("qd_score") or 0.0)))
    run.timings["evolve"] = time.perf_counter() - phase

    # ---- 3. 精评：跨网格挑多样精英 + 全量池打分 ----
    phase = time.perf_counter()
    elites = archive.elites() or [{"genome": entry["genome"],
                                  "objective": entry["metrics"]["weighted_rank_score"],
                                  "descriptor": entry["descriptor"], "cell": -1}
                                  for entry in history]
    # **互补阵容包需要「先有足够多的不同流派，再挑组合」**：只精评 fine_top_k 套（且它们
    # 已经按单一目标挤在头部）会让 portfolio 无从挑——实测 3 套互补包的 Oracle 覆盖只比
    # 单套高 3.3 pp，远达不到设计规格 §6 M3 要求的 ≥15 pp。这里把精评池放大到
    # `FINE_POOL_FACTOR × fine_top_k`（上限 `FINE_POOL_MAX`），**先把「按行为格分散」的
    # 精英全部精评**，再让 portfolio 在「覆盖视角」上挑 3 套，而不是在「排名视角」上挑。
    fine_pool = max(int(config.fine_top_k),
                    min(FINE_POOL_MAX, int(round(config.fine_top_k * FINE_POOL_FACTOR))))
    chosen = _diverse_elites(elites, fine_pool)
    progress("精评：从 %d 个网格精英里挑 %d 套，在全量 %d 条守阵上跑 %d 颗种子…"
             % (len(elites), len(chosen), len(defenders), len(fine_seeds)))
    genomes = [item["genome"] for item in chosen]
    results = list(target.score_batch(genomes, defenders, fine_budget)) if genomes else []
    finalists = []
    for entry, genome, result in zip(chosen, genomes, results):
        metric = pool_metrics(result, defenders)
        finalists.append({"genome": genome, "score": result, "metrics": metric,
                          "descriptor": entry.get("descriptor"),
                          "cell": entry.get("cell"), "source": "fine",
                          # 阵型代码要挂进行本身：`select_portfolio` 与报告都从行里读它
                          # （基因组还在 `genome` 里，但组合器/报告不需要也不该去看它）
                          "formation_code": result.code,
                          "signature": genome.signature()})
    finalists.sort(key=lambda item: (-item["metrics"]["weighted_rank_score"],
                                     -item["metrics"]["quality"],
                                     str(item["signature"])))
    for position, item in enumerate(finalists, 1):
        item["rank"] = position
    run.timings["fine"] = time.perf_counter() - phase
    # **龙尊上限（硬约束，2026-12-09）**：进化与归档里同样可能有超限解
    # （修复被超时跳过、外部热启动绕过采样等），进定序/组合/推荐之前统一过闸。
    finalists = _gate_finalists(model, finalists,
                                run.search_stats.setdefault("dragon_gate_final", {}),
                                progress=progress)

    # ---- 4. 定序 + 互补阵容包 ----
    phase = time.perf_counter()
    progress("定序：%d 套精评候选按加权通吃率排序，提取 %d 套互补阵容包…"
             % (len(finalists), int(config.portfolio_size)))
    portfolio = select_portfolio(finalists, defenders, k=int(config.portfolio_size),
                                 threshold=0.70) if finalists else None
    run.timings["portfolio"] = time.perf_counter() - phase

    # ---- 5. holdout 独立验证（严格不交的种子）----
    if holdout_seed_list and finalists:
        phase = time.perf_counter()
        progress("独立验证：在 holdout 种子 %d–%d（共 %d 颗）上重跑 Top %d…"
                 % (min(holdout_seed_list), max(holdout_seed_list),
                    len(holdout_seed_list), min(len(finalists), 10)))
        if heldout is not None:
            run.holdout = heldout(finalists, holdout_seed_list)
        else:
            run.holdout = _holdout(finalists, holdout_seed_list, target, defenders, config,
                                   portfolio=portfolio)
        run.timings["holdout"] = time.perf_counter() - phase

    run.candidates = finalists
    run.finalists = finalists
    run.portfolio = portfolio
    run.archive = archive.stats()
    run.timings["total"] = time.perf_counter() - started
    run.search_stats = {
        "generations": generation_stats,
        "iterations": int(config.iterations),
        "batch_size": int(config.batch_size),
        "initial": len(history) - sum(item["children"] for item in generation_stats),
        "evaluated": len(history),
        "coarse_seeds": list(coarse_seeds),
        "fine_seeds": list(fine_seeds),
        "holdout_seeds": list(holdout_seed_list),
        "anchor": len(anchor),
        "defenders": len(defenders),
        "inject": inject_stats,
        "operators": operators.stats,
        "zero_template": bool(config.zero_template),
        "max_sim_calls": config.max_sim_calls,
    }
    evaluation = {}
    if hasattr(target, "stats_snapshot"):
        try:
            evaluation = dict(target.stats_snapshot() or {})
        except Exception:                            # noqa: BLE001 - 诊断不能拖垮求解
            evaluation = {}
    evaluation["scorer"] = getattr(target, "source", "simulator")
    evaluation["operators"] = dict(operators.stats)
    run.evaluation = evaluation
    return run


# ---------------------------------------------------------------- 初始注入 / 进化

class _Operators(object):
    """领域算子封装：交叉 / 变异 / 从零探索 + LineupRepair 合法化。

    直接复用 M2 的 operators.py（pymoo 适配层），但这里**不依赖 pymoo 的 Individual**：
    只调它的 `_mutate` / `_skeleton` / `_explore` 等纯 Python 方法，传入裸 LineupGenome。
    """

    def __init__(self, model, search_context=None, seed=42, log=None, roster=None, src=None,
                 pop_size=None):
        from .operators import (LineupCrossover, LineupMutation, LineupRepair,
                                immigrant_count)

        self.model = model
        self.roster = roster
        self.src = src
        self.search_context = search_context
        #: 防早熟冷启动移民条数（2026-12-09）：每代 `produce` 末尾替换掉同样数量的冗余子代。
        #: 与 pymoo 的 `LineupImmigrants` 同一口径（`max(2, pop_size // 10)`，<8 关闭），
        #: 只是这里不走 pymoo 的 Repair 链，所以在 `produce` 里显式替换。
        self.immigrants = int(immigrant_count(pop_size or 0))
        self.seen = set()
        # **affix_lock 必须传下去**（Phase 2B）：`runner` 把「显式档位 / 与守阵同款」
        # 落成整数后锁在 `search_context.affix_lock` 上；`LineupMutation._affix_for` /
        # `LineupCrossover._affix_of` 会读它，锁不住就等于让进化把档位随机改掉。
        self.mutation = LineupMutation(model, search_context=search_context,
                                       seed=seed, log=log)
        self.crossover = LineupCrossover(model, search_context=search_context,
                                         seed=seed, log=log)
        self.repair = LineupRepair(model, seed=seed, log=log, roster=roster, src=src)
        self.seed = int(seed)
        self.counter = 0
        self.stats = {"mutations": 0, "crossovers": 0, "explores": 0,
                      "cold": 0, "repair_failed": 0, "repaired": 0,
                      # anti-draw（2026-12-08）：去盾转矛的发射计数与高平局触发次数
                      "deshield": 0, "deshield_boosts": 0}

    def produce(self, parents, count):
        """从精英产生 count 套新候选：交叉 + 变异 + 从零探索，并逐套合法化。"""
        # **实例级确定性随机数生成器**：旧写法用内置 `hash(...) & 0xFFFF`——Python 3 的
        # `str` 哈希默认按进程随机化（`PYTHONHASHSEED` 不固定），同一份输入跨进程的
        # 结果**不可复现**；而同一代父代集合又常常只差一两套，哈希一撞就整代落进同一个
        # 随机流（实测 2026-12-06：连续几代子代高度雷同）。改成实例级 `random.Random`
        # 后既确定（种子固定）又每代前进一格（self.counter 递增）。
        self.counter += 1
        rng = random.Random(int(self.seed) + 17 + self.counter)
        out = []
        parents = [genome for genome in parents if isinstance(genome, LineupGenome)]
        for _ in range(max(0, int(count))):
            genome = None
            roll = rng.random()
            if parents and roll < 0.45:
                first = parents[rng.randrange(len(parents))]
                second = parents[rng.randrange(len(parents))]
                genome = self.crossover._skeleton(first, second, rng)
                self.stats["crossovers"] += 1
            elif parents and roll < 0.85:
                genome = self.mutation._mutate(parents[rng.randrange(len(parents))], rng)
                self.stats["mutations"] += 1
            elif parents:
                genome = self.mutation._explore(parents[rng.randrange(len(parents))], rng)
                self.stats["explores"] += 1
            # ---- 去盾转矛专用发射器（anti-draw，2026-12-08）----
            # 与 pymoo 那边共用同一个算子权重池：`LineupMutation._pick_operator` 会按
            # `operator_weights` 抽到 `deshield_to_attack`，这条分支只是把它单独计数。
            if genome is not None and getattr(self.mutation, "last_operator", None) \
                    == "deshield_to_attack":
                self.stats["deshield"] += 1
            if genome is None:
                genome = self._cold(rng)
            if genome is None:
                continue
            out.append(self._legal(genome, rng))
        out = [genome for genome in out if genome is not None]
        # 防早熟冷启动移民（2026-12-09）：把末尾几个冗余/重复子代换成全新合法个体。
        # 与 pymoo 侧 `LineupImmigrants` 同口径（同样过 `is_legal_genome` 与 min distance），
        # 差别只是这里不进 pymoo 的 Repair 链、在 produce 末尾显式替换。
        if self.immigrants > 0 and out:
            self._replace_immigrants(out, count=min(self.immigrants, len(out)))
        self.seen.update(genome.signature() for genome in out)
        return out

    def _replace_immigrants(self, genomes, count):
        """把 `genomes` 末尾 `count` 个（优先重复的）换成全新合法个体（就地）。"""
        from .operators import is_legal_genome

        if not genomes or count <= 0:
            return
        signatures = [genome.signature() for genome in genomes]
        seen = set()
        victims = []
        for index, signature in enumerate(signatures):
            if signature in self.seen or signature in seen:
                victims.append(index)
            seen.add(signature)
        for index in range(len(genomes) - 1, -1, -1):
            if len(victims) >= count:
                break
            if index not in victims:
                victims.append(index)
        victims = sorted(victims[:count])
        if not victims:
            return
        rng = random.Random(int(self.seed) + 31 + self.counter)
        taken = set(signatures)
        try:
            batch = list(self.model.sample_diverse(2 * len(victims),
                                                   seed=rng.randrange(1 << 20)) or ())
        except Exception as exc:                     # noqa: BLE001 - 采样失败就不移民
            _LOG.warning("MAP-Elites 冷启动移民采样失败：%s", exc)
            return
        pool = []
        for candidate in batch:
            if not isinstance(candidate, LineupGenome):
                continue
            candidate = candidate.canonical()
            signature = candidate.signature()
            if signature in taken or signature in self.seen:
                continue
            if not is_legal_genome(self.model, candidate, roster=self.roster, src=self.src):
                continue
            taken.add(signature)
            pool.append(candidate)
        injected = 0
        for index in victims:
            if not pool:
                break
            genomes[index] = pool.pop(0)
            injected += 1
        self.stats["immigrants"] = int(self.stats.get("immigrants") or 0) + injected

    def _cold(self, rng):
        """从零采样一套（CP-SAT sample_diverse）。"""
        try:
            batch = self.model.sample_diverse(1, seed=rng.randrange(1 << 20))
        except Exception as exc:                     # noqa: BLE001 - 采样失败不算错
            _LOG.warning("MAP-Elites 从零采样失败：%s", exc)
            return None
        if not batch:
            return None
        self.stats["cold"] += 1
        return batch[0]

    def _legal(self, genome, rng):
        """合法化：本体口径已合法则零改动，否则送最小编辑距离修复。"""
        from .operators import is_legal_genome

        genome = genome.canonical()
        if is_legal_genome(self.model, genome, roster=self.roster, src=self.src):
            return genome
        try:
            fixed = self.repair._do(None, _array_of([genome]))
        except Exception as exc:                     # noqa: BLE001 - 修复失败保留原解
            _LOG.warning("MAP-Elites 修复失败：%s", exc)
            self.stats["repair_failed"] += 1
            return genome
        value = fixed[0, 0] if len(fixed) else genome
        if value is not None and value.signature() != genome.signature():
            self.stats["repaired"] += 1
        return value


def _array_of(genomes):
    """基因组列表 → pymoo 风格的 (n, 1) 对象数组（只给 operators 的 `_do` 用）。"""
    array = np.empty((len(genomes), 1), dtype=object)
    for index, genome in enumerate(genomes):
        array[index, 0] = genome
    return array


def _initial_genomes(config, model, warm_genomes, operators, rng, log=None):
    """初始注入：热启动（模板/守阵迁移）+ 冷启动（CP-SAT 从零采样）。

    **热启动必须全量注入，不能再按 `warm_ratio` 打折**（M3 调优实测，2026-12-06）：
    环境池的验收口径是「新版的单套最强**不低于**旧版纯模板最佳」，而旧版的下限恰恰来自
    它手上那一批模板候选。热启动池有 30~60 套、初始种群只有 `anchor_size`/`batch_size`
    （12~20）套，按 50% 打折后只进 6~10 套，旧版最佳那套只要排在后面就直接没机会——
    实测 30 条排位池上，打折版单套最强比旧版低 19~23 pp，全量注入后差距收敛到几个 pp。
    `warm_ratio` 因此只用于**冷启动数量**（1 - warm_ratio 的份额），不再切热启动名单。

    zero_template=True 时热启动恒为 0（零模板验收用）。返回 (基因组列表, 记账)。

    **龙尊上限（硬约束，2026-12-09）**：热启动在**进入初始池/评估之前**逐套过闸——
    违反 `model._accept`（含龙尊数 > `model.max_dragons`）的先 `model.repair()`，
    复核仍超限的直接丢弃，记账 `dragon_repaired` / `dragon_dropped`。
    """
    warm = [genome.canonical() for genome in (warm_genomes or ())]
    want = max(int(config.batch_size), int(config.anchor_size))
    stats = {"warm": 0, "cold": 0, "requested": want,
             "warm_available": len(warm), "warm_ratio": float(config.warm_ratio),
             "deshielded": 0, "deshield_available": 0,
             "dragon_repaired": 0, "dragon_dropped": 0,
             "psychic_repaired": 0, "psychic_dropped": 0}
    warm = _gate_dragons(model, warm, stats, log=log)
    # 热启动：全量注入（`zero_template` 时跳过）
    warm_n = 0 if (config.zero_template or not warm) else len(warm)
    out = []
    seen = set()
    for genome in warm[:warm_n]:
        genome = operators._legal(genome, rng)
        if genome is None:
            continue
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        out.append(genome)
    stats["warm"] = len(out)
    # ---- 去盾转矛变体**已停用**（2026-12-09 去职业化）----
    # 旧口径按 `DESHIELD_VARIANT_RATIO` 生成「纯盾位 -> 破盾/高输出核心」变体，
    # 那是**按职业筛选与替换**。现在恒为 0 套；反平局改由纯实战结果梯度
    # （`progress_score` / `progress_shaping_bonus`）与纯技能机制对策承担。
    stats["deshielded"] = 0
    stats["deshield_available"] = 0
    # 冷启动：按 `1 - warm_ratio` 的份额补（热启动已满额时也要给冷启动留口子，
    # 否则搜索完全没有从零探索的种子）
    cold_share = max(int(round(want * (1.0 - float(config.warm_ratio)))),
                     max(1, want // 4))
    cold_want = max(cold_share, want - len(out))
    if cold_want:
        try:
            batch = model.sample_diverse(cold_want + 2, seed=int(config.rng_seed))
        except Exception as exc:                     # noqa: BLE001 - 冷启动失败不拖垮求解
            if log is not None:
                log("MAP-Elites 冷启动采样失败：%s" % (exc,))
            batch = []
        for genome in batch:
            genome = genome.canonical()
            signature = genome.signature()
            if signature in seen:
                continue
            seen.add(signature)
            out.append(genome)
            if len(out) >= want + cold_share:
                break
    stats["cold"] = len(out) - stats["warm"]
    return out, stats


def _best_weighted(history):
    """历史候选里最好的加权通吃分（进度打印用）。"""
    best = 0.0
    for entry in history or ():
        value = (entry.get("metrics") or {}).get("weighted_rank_score")
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > best:
            best = float(value)
    return best


def _gate_dragons(model, genomes, stats=None, log=None):
    """**龙尊上限（硬约束）闸门**：超限热启动先修复、修不动就丢弃（2026-12-09）。

    与 `engine_pymoo._gate_dragons` 同一口径（两个后端行为必须一致）：粗筛/精评/推荐
    只看打分结果，3 龙尊阵容在模拟里照样打得出来，一旦进池就会出现在最终推荐里
    （实测 2026-12-09 job `e7b2bac8e2eb`：7/14 套推荐含 3 只龙尊）。

    口径：`model._accept(genome, ())` 覆盖全部求解器硬约束（含龙尊上限）；
    复核时再用 `count_dragons <= model.max_dragons` 二次确认，双保险。
    `model` 为 None / 不限制龙尊时原样返回。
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
        except Exception:                                    # noqa: BLE001 - 判定失败按不合法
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
            except Exception:                                # noqa: BLE001 - 修复失败按丢弃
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
        except Exception:                                    # noqa: BLE001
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
    if (repaired or dropped) and callable(log):
        log("数量上限闸门：龙尊修复 %d 套、丢弃 %d 套（上限 %s 只）；通灵师修复 %d 套、丢弃 %d 套（上限 %s 只）"
            % (repaired, dropped, cap, psychic_repaired, psychic_dropped, psychic_cap))
    return kept


def _gate_finalists(model, finalists, stats=None, progress=None):
    """**龙尊上限（硬约束）终闸**：进定序/组合前把超限候选修回或剔除（2026-12-09）。

    与 `engine_pymoo._gate_finalists` 同一口径：`finalists` 是带打分记录的 dict，
    逐条判定并保持原顺序；修复成功的换基因组（旧分数作废），丢弃的直接移除。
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
            out.append(dict(item, genome=fixed, signature=fixed.signature(),
                            score=None, repaired=True))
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


def _deshield_variants(model, genomes, operators, rng, limit=0, stats=None):
    """**已停用**：给热启动骨架生成「去盾转矛」变体（按职业把纯盾位换成高输出核心）。

    2026-12-09 主人口径：**不搞职业限制/职业歧视**。本函数属于按职业筛选 + 按职业替换，
    因此 `_initial_genomes` 不再调用它（`DESHIELD_VARIANT_RATIO` 恒 0.0）。
    保留导出与函数体只为向后兼容外部 import 与单测。

    口径（与 Noto：仅对**含纯盾位**的骨架生成，最多 limit 条）：

    - 逐条骨架调 operators.deshield_genome（只换纯盾位 -> 破盾/高输出核心，经 repair 合法化）；
    - 生成失败/无纯盾位/与已选重复时跳过，绝不返回半合法结果；
    - 仍走 operators._legal 做一次本体口径自检，确保进入初始池的每一套都合法。

    返回变体列表（可能为空）；stats 给了就顺手把「尝试数」写进去。
    """
    if not genomes or int(limit) <= 0:
        return []
    from .operators import deshield_genome

    banned = getattr(model, "banned_bases", None) or set()
    seen = set(genome.signature() for genome in genomes)
    out = []
    attempts = 0
    for genome in genomes:
        if len(out) >= int(limit):
            break
        attempts += 1
        try:
            variant = deshield_genome(model, genome, rng, banned=banned)
        except Exception as exc:                     # noqa: BLE001 - 变体失败不算错
            _LOG.warning("MAP-Elites 去盾转矛变体失败：%s", exc)
            continue
        if variant is None:
            continue
        variant = operators._legal(variant, rng)
        if variant is None:
            continue
        signature = variant.signature()
        if signature in seen:
            continue
        seen.add(signature)
        out.append(variant)
    if stats is not None:
        stats["deshield_attempts"] = int(attempts)
        stats["deshield_available"] = len(out)
    return out


def _note_generation_draw(pairs, operators):
    """代间高平局检测（anti-draw）：**只记账，不改任何按职业替换的算子权重**。

    触发口径与 engine_pymoo.LineupProblem._note_generation **完全一致**：

    - 本代有效候选的 max_round_rate 均值 >= GEN_DRAW_ALERT_RATE（0.35）；
    - **且**本代最高 win_rate < GEN_DRAW_ALERT_MAX_WIN_RATE（0.35）。

    两条同时成立 = 整代都陷在盾打盾的同一个盆地里。2026-12-09 去职业化后
    **不再抬升 `deshield_to_attack`**（按职业换人）；僵局由纯实战结果梯度
    （`progress_score` / `progress_shaping_bonus`）与纯技能机制对策推进。
    幂等：同一代重复调用不重复计数。

    返回本代的记账 dict（写进 search_stats.generations[i].draw）。
    """
    results = [pair[1] for pair in (pairs or ()) if len(pair) > 1]
    valid = [item for item in results if item is not None and item.is_valid()]
    entry = {"draw_rate": None, "best_win_rate": None, "boosted": False,
             "role_based_replacement": False}
    if not valid:
        return entry
    draws = [float(item.max_round_rate or 0.0) for item in valid
             if isinstance(getattr(item, "max_round_rate", None), (int, float))]
    if not draws:
        return entry
    rate = sum(draws) / float(len(draws))
    best = max(float(item.win_rate or 0.0) for item in valid)
    entry["draw_rate"] = round(float(rate), 6)
    entry["best_win_rate"] = round(float(best), 6)
    if rate < GEN_DRAW_ALERT_RATE or best >= GEN_DRAW_ALERT_MAX_WIN_RATE:
        return entry
    # 幂等：**同一代重复调用只记一次**。pyribs 的 `_Operators.counter` 就是代数；
    # 桩对象没有它时退回「整场只记一次」（与旧口径的幂等行为一致）。
    stats = getattr(operators, "stats", None)
    if not isinstance(stats, dict):
        stats = None
    marker = getattr(operators, "counter", None)
    if marker is None:
        marker = "once"
    if stats is not None and stats.get("_draw_alert_marker") == marker:
        return entry
    # 只记账「僵局发生了」，绝不改算子权重（职业歧视已停用）
    if stats is not None:
        stats["deshield_boosts"] = int(stats.get("deshield_boosts") or 0) + 1
        stats["_draw_alert_marker"] = marker
    entry["boosted"] = True
    return entry


def _diverse_elites(elites, limit):
    """跨网格细胞挑「高分且分布多样」的精英：每个被覆盖的骨干体系都有代表。

    两段式（顺序很重要）：

    1. **先按行为格分桶**，每桶取目标值最高的一套——这一步保证「快攻阵 / 续航阵 / 坦克阵」
       各自都有代表，而不是被高分段的一小撮挤掉；
    2. 桶数还不够 `limit` 时，再用**主精灵 Jaccard 距离**（≥ `FINE_MIN_DISTANCE`）贪心补，
       保证补充进来的也不是雷同阵容。

    为什么不能只做第 2 步：Jaccard 只看「谁上场」，两套主精灵不同但节奏完全一样的阵会
    互相判为「不同」，真正该覆盖的节奏区间反而没人代表。
    """
    items = list(elites or ())
    limit = max(0, int(limit or 0))
    if limit <= 0 or not items:
        return []
    ordered = sorted(items, key=lambda item: (-float(item.get("objective", 0.0)),
                                              str(item["genome"].signature())))
    # ---- 第 1 段：每个被占据的行为格留一套（格号由 ribs 给出；无归档时按描述符分桶）----
    by_cell = {}
    for item in ordered:
        cell = item.get("cell")
        if cell is None or int(cell) < 0:
            descriptor = item.get("descriptor") or (0.0, 0.0)
            cell = "%d_%d" % (int(round(float(descriptor[0]) * 6)),
                              int(round(float(descriptor[1]) * 5)))
        key = str(cell)
        if key not in by_cell:
            by_cell[key] = item
    picked = list(by_cell.values())[:limit]
    chosen_signatures = set(item["genome"].signature() for item in picked)
    remaining = [item for item in ordered
                 if item["genome"].signature() not in chosen_signatures]
    # ---- 第 2 段：Jaccard 距离够远的补满 ----
    while remaining and len(picked) < limit:
        best = None
        for index, item in enumerate(remaining):
            distance = min((_mains_distance(item["genome"], chosen["genome"])
                            for chosen in picked), default=1.0)
            if distance < FINE_MIN_DISTANCE and len(remaining) > 1:
                continue
            # **必须是「距离最远、目标分最高」**：旧写法 `key = (-distance, -objective, index)`
            # 配 `key > best[0]` 等价于取 `-distance` 最大 = distance **最小**（最雷同的），
            # 且 `-objective` 最大 = 目标分**最低**的候选——与注释和验收口径完全相反
            # （实测 2026-12-06：补位进来的全是彼此最像、分数最低的尾巴）。
            key = (float(distance), float(item.get("objective", 0.0)), -int(index))
            if best is None or key > best[0]:
                best = (key, index)
        if best is None:
            best = (None, 0)
        picked.append(remaining.pop(best[1]))
    return picked


def _mains_distance(left, right):
    """两套阵容的主精灵集合 Jaccard 距离（1 = 完全不重叠，0 = 同一批本体）。"""
    first = set(int(value) for value in left.slots if value is not None)
    second = set(int(value) for value in right.slots if value is not None)
    union = first | second
    if not union:
        return 0.0
    return 1.0 - float(len(first & second)) / float(len(union))


def _holdout(finalists, seeds, target, defenders, config, portfolio=None):
    """在**严格不交**的 holdout 种子上独立验证 Top-N（只跑、不参与任何排序决策前馈）。

    返回块结构与 engine_pymoo 的 `holdout` 字段同构（seeds / top / stats / rows）并额外给
    `mean_top3_win_rate` / `top1_win_rate` / **加权通吃率**（M3 验收直接读这几个数）。

    **必须把互补阵容包全部带上**（P0-5）：评估集合是 `finalists[:10]` **与
    `portfolio["selected"]` 全部成员的并集**（按 signature 去重保序）。旧写法只看
    `finalists[:10]`，第 2/3 套互补阵一旦单套排名落在 10 名之外就**完全没有**被独立验证，
    于是 `select_portfolio(rows, ...)` 只能在「被截断后的行」上重算，holdout 的组合覆盖率
    成了残池上的假数；更糟的是候选包宣称的互补阵可能一次 holdout 都没打过。

    每个 row 保留 `metrics`（pool_metrics 的完整结果）与 `per_defender`（逐守阵明细），
    让 `select_portfolio` 能在 holdout 上真实按**逐守阵胜率**算 Oracle 联合覆盖率与提升百分点。
    `score` 字段带上原始 `ScoreResult` 供组合器复用，序列化前由报告层剔除对象字段。
    """
    seeds = [int(seed) for seed in (seeds or ())]
    if not finalists or not seeds:
        return {"enabled": False, "seeds": seeds, "top": 0, "stats": {}, "rows": []}
    selected = list(finalists)[:10]
    seen = set(str(item.get("signature") or "") for item in selected)
    extra = 0
    for entry in ((portfolio or {}).get("selected") or ()):
        index = entry.get("index")
        if not isinstance(index, int) or not 0 <= index < len(finalists):
            continue
        item = finalists[index]
        signature = str(item.get("signature") or "")
        if signature in seen:
            continue
        seen.add(signature)
        selected.append(item)
        extra += 1
    budget = EvalBudget(seeds=tuple(seeds), max_rounds=config.max_rounds, stage="holdout")
    results = target.score_batch([item["genome"] for item in selected], defenders, budget)
    rows = []
    stats = {}
    for item, result in zip(selected, results):
        metric = pool_metrics(result, defenders)
        row = {"rank": item.get("rank"), "signature": result.signature,
               "formation_code": result.code,
               "wins": int(result.stats.get("wins") or 0),
               "total": int(result.stats.get("total") or 0),
               "win_rate": float(result.win_rate or 0.0),
               "wilson_lower": float(result.wilson_lower or 0.0),
               "wilson_upper": float(result.wilson_upper or 0.0),
               "rank_score": float(result.rank_score or 0.0),
               "weighted_rank_score": metric["weighted_rank_score"],
               "weighted_win_rate": metric["weighted_win_rate"],
               "coverage_70": metric["coverage_70"],
               "coverage_70_count": metric["coverage_70_count"],
               "tail_cvar": metric["tail_cvar"],
               "avg_rounds": result.avg_rounds, "errors": int(result.errors or 0),
               # 2026-12-09：与 engine_pymoo 的 holdout 块同口径——防团灭下限 + 过拟合缺口
               "worst_alive": result.stats.get("worst_alive"),
               "wipe_rate": result.stats.get("wipe_rate"),
               "wipe_hits": result.stats.get("wipe_hits"),
               # 组合器与报告都要能读到逐守阵明细与完整 metrics（holdout 组合覆盖率按它算）
               "metrics": dict(metric),
               "per_defender": [dict(entry) for entry
                                in (getattr(result, "per_defender", None) or ())],
               # 组合器直接复用这份 ScoreResult；序列化前由报告层剔除对象
               "score": result,
               "source": "holdout"}
        rows.append(row)
        stats[row["signature"]] = dict(row)
    rates = [row["win_rate"] for row in rows[:3]]
    # 过拟合告警（2026-12-09）：与 engine_pymoo 的 `_holdout` 同一口径——
    # 选型胜率（进 holdout 前的 `score.win_rate`）与 holdout 胜率之差 >= 0.20 且
    # holdout 场次 >= 6 才告警；样本太少时不喊（一次胜负就是 50pp，纯噪音）。
    overfits = []
    for item, row in zip(selected, rows):
        chosen = item.get("score")
        selected_rate = getattr(chosen, "win_rate", None)
        if not isinstance(selected_rate, (int, float)) or isinstance(selected_rate, bool):
            continue
        if int(row.get("total") or 0) < HOLDOUT_OVERFIT_MIN_SAMPLES:
            continue
        gap = round(float(selected_rate) - float(row.get("win_rate") or 0.0), 6)
        row["overfit_gap"] = gap
        if gap >= HOLDOUT_OVERFIT_GAP:
            row["overfit_warning"] = True
            overfits.append({"signature": row.get("signature"), "overfit_gap": gap,
                             "selected_win_rate": float(selected_rate),
                             "holdout_win_rate": float(row.get("win_rate") or 0.0),
                             "total": int(row.get("total") or 0)})
    block = {"enabled": True, "seeds": seeds, "seed_start": min(seeds),
             "seed_end": max(seeds), "top": len(rows), "evaluated": len(rows),
             "portfolio_included": extra,
             "stats": stats, "rows": rows,
             "top1_win_rate": (rows[0]["win_rate"] if rows else None),
             "mean_top3_win_rate": (sum(rates) / float(len(rates)) if rates else None),
             "weighted_rank_score": (rows[0]["weighted_rank_score"] if rows else None),
             "weighted_win_rate": (rows[0]["weighted_win_rate"] if rows else None),
             "coverage_70": (rows[0]["coverage_70"] if rows else None),
             "coverage_70_count": (rows[0]["coverage_70_count"] if rows else None),
             "overfit_warnings": overfits,
             "source": "holdout"}
    if rows:
        block["portfolio"] = select_portfolio(rows, defenders,
                                              k=int(config.portfolio_size),
                                              threshold=0.70)
    return block


__all__ = ["PyribsSolverConfig", "PYRIBS_PRESETS", "PRESET_NAMES", "PyribsRun",
           "QualityArchive", "GenomeRegistry", "RosterMetrics", "roster_metrics",
           "compute_behavior_descriptor", "solve", "HAS_RIBS", "SOLVER_BACKEND",
           "HERO_SEGMENTS", "FINE_MIN_DISTANCE"]
