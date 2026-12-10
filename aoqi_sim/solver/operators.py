# -*- coding: utf-8 -*-
"""pymoo 领域的交叉 / 变异 / 修复 / 采样算子（第 2 层的「搜索动作」）。

设计规格：`docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md` §3 / §4.3 / §6 M2。

**为什么不用 pymoo 自带的 SBX/PM**：它们的假设是「解是一个实数向量、邻域连续」。
奥奇的阵容是**结构化离散组合**（9 宫格 + 本体唯一 + 契约/召唤配对 + 技能授予资格），
实数交叉出来的东西 99% 非法。所以这里把仓库里已有的领域知识（`recommend_search` 的 7 个
算子 + `constraints.ConstraintModel` 的 CP-SAT 采样/修复）包装成 pymoo 算子接口。

**编码方式**：`X` 的每一行只有 1 列，值就是 `LineupGenome` 对象本身（`dtype=object`）。
这样验证过的做法避开了 pymoo 对 `X` 的数值假设：交叉/变异/去重全部在 Python 侧按基因组
语义完成，pymoo 只负责「选谁配对、谁活到下一代」。`Problem` 里 `n_var=1`、`elementwise=False`。

**四大算子**：

- `LineupSampling`：50% 热启动（模板/守阵迁移）+ 50% 冷启动（CP-SAT 从零采样）；
  `zero_template=True` 时 100% 冷启动（零模板验收用）。
- `LineupCrossover`：骨架重组（父代 A/B 的槽位子集混血）+ 领域交叉（排布/技能/弹性）。
- `LineupMutation`：7 个领域算子（站位/对策替换/技能/加成/抢先手/英雄护位/交叉）
  外加**从零探索**（大跨度换将 + 重排 + 重抽技能），彻底跳出旧模板 1~2 步邻域。
- `LineupRepair`：调 `ConstraintModel.repair()`（CP-SAT 最小编辑距离），保证 100% 合法；
  `LineupDuplicateElimination` 按 `genome.signature()` 去重。

**Python 3.8 语法红线**：不写运行时 `list[int]`、不用 `match` / `str.removeprefix`。
"""
from __future__ import annotations

import logging
import random
from dataclasses import replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .genome import AFFIX_RANGE, SLOT_COUNT, LineupGenome

_LOG = logging.getLogger(__name__)

try:                                                    # 只有装了 pymoo 才需要这些基类
    import numpy as np
    from pymoo.core.crossover import Crossover
    from pymoo.core.duplicate import DuplicateElimination
    from pymoo.core.mutation import Mutation
    from pymoo.core.repair import Repair
    from pymoo.core.sampling import Sampling
    HAS_PYMOO = True
except Exception:                                       # noqa: BLE001 - 没装就只留常量
    np = None                                           # type: ignore
    Sampling = object                                   # type: ignore
    Crossover = object                                  # type: ignore
    Mutation = object                                   # type: ignore
    Repair = object                                     # type: ignore
    DuplicateElimination = object                       # type: ignore
    HAS_PYMOO = False

#: 热启动占比（设计规格 §4.3：「50% 现有模板/守阵迁移 + 50% CP-SAT 从零采样」）
DEFAULT_WARM_RATIO = 0.5

#: 交叉时「骨架重组」这条路径的概率（其余走领域交叉）
SKELETON_CROSSOVER_RATE = 0.55

#: 变异时「从零探索」算子的触发比例（其余走领域算子）
EXPLORE_MUTATION_RATE = 0.30

#: 「去盾转矛」算子**已停用**（2026-12-09 主人口径：不搞职业限制/职业歧视）。
#:
#: 历史：2026-12-08 引入时默认权重 0.10，高平局时抬到 0.32，按官方职业把「纯盾位」
#: （神盾/肉盾且无破盾无驱散）定向换成神攻/神速核心。但这是**按职业筛选与替换**，
#: 与主人的口径直接冲突：守阵强不强应该由实战结果（`enemy_kill_rate` /
#: `enemy_hp_dealt_rate` / `progress_score`）和纯技能机制对策（`shield_break` /
#: `dispel` / `counter_sub`）决定，而不是按职业贴标签。
#:
#: 现状：`DESHIELD_WEIGHT = 0.0`、`deshield_to_attack` **不在** `DEFAULT_OPERATOR_WEIGHTS`
#: 里，默认变异算子池完全不包含任何按职业筛选/替换的算子；`deshield_genome` 与
#: `DESHIELD_MAX_SWAP` 保留导出只为向后兼容，**默认运行链路绝不调用**。
DESHIELD_WEIGHT = 0.0

#: 历史常量（已停用）：高平局时曾把「去盾转矛」抬到的权重。保留只为外部 import 兼容，
#: 默认链路没有任何地方读它来改算子权重（引擎改为温和调整探索比例）。
DESHIELD_HIGH_DRAW_WEIGHT = 0.0

#: 历史常量（已停用）：一次「去盾转矛」最多替换几个纯盾位。
DESHIELD_MAX_SWAP = 2

#: 「从零探索」一次最多换掉几只主力（大跨度，但别把好骨架全丢掉）
EXPLORE_MAX_SWAP = 3

#: 从零探索「换谁上场」时，环境先验（战报胜阵 + 守阵高频核心）的抽样偏置幅度。
#:
#: 权重 = `1 + EXPLORE_PRIOR_WEIGHT × prior(0~1)`，因此先验最高的本体被抽中的概率
#: 约为「零先验」的 1.6 倍——**保留随机性**（低先验仍有机会），只做适度倾斜。
EXPLORE_PRIOR_WEIGHT = 0.6

#: 未锁定档位时，从零探索允许「上探」到参照档位之上多少级（防无依据刷高胜率）。
#:
#: 阵型加成档位越高，我方越强；模拟里没有任何依据支持「凭空升到 9 档」，
#: 因此有模型侧参照（`constraints.affix`，通常是「与守阵同款」）时只留 2 级探索余量。
AFFIX_EXPLORE_BAND = 2


# ---------------------------------------------------------------- 基因组编解码

def genome_array(genomes):
    """基因组列表 → pymoo 认的 `(n, 1)` 对象数组（每行一个 `LineupGenome`）。"""
    if not HAS_PYMOO:
        raise RuntimeError("缺少 pymoo：请用 .venv-solver 环境运行求解器")
    array = np.empty((len(genomes), 1), dtype=object)
    for index, genome in enumerate(genomes):
        array[index, 0] = genome
    return array


def genomes_of(X):
    """pymoo 的 `X`（`(n, 1)` 对象数组）→ 基因组列表（跳过非法项）。"""
    out = []
    for row in (X if X is not None else ()):
        value = row[0] if len(row) else None
        if isinstance(value, LineupGenome):
            out.append(value)
    return out


# ---------------------------------------------------------------- 采样（热 + 冷）

class LineupSampling(Sampling):
    """初始种群：`warm_ratio` 的热启动 + 其余 CP-SAT 从零冷启动。

    **热启动**来自 `recommend_candidates.generate_candidates`（本人模板 / 历史战报胜阵 /
    守阵迁移），已经过官方合法性校验，是「旧模板的强下限」；转成 `LineupGenome` 之后还要过
    一遍 `ConstraintModel.repair()`：模板可能来自 5+1 的模式、也可能带了 fe 本模式禁选的精灵，
    修一下才能满足**本次**的硬约束。

    **冷启动**走 `ConstraintModel.sample_diverse`：随机线性目标扰动 + no-good cuts，
    结合 `enemy_features` → `counter_pool` 的对策先验与「高战力/高频核心」先验，
    这是跳出旧模板邻域的关键。
    """

    def __init__(self, model, warm_genomes=(), zero_template=False,
                 warm_ratio=DEFAULT_WARM_RATIO, seed=42, log=None, roster=None, src=None,
                 **kwargs):
        super().__init__(**kwargs)
        self.model = model
        #: 本体口径判定的上下文（给了就用 `code_of_genome` 判合法，见 `is_legal_genome`）
        self.roster = roster
        self.src = src
        self.warm_genomes = [genome.canonical() for genome in (warm_genomes or ())]
        self.zero_template = bool(zero_template)
        self.warm_ratio = min(1.0, max(0.0, float(warm_ratio)))
        self.seed = int(seed)
        self.log = log or (lambda *_a, **_k: None)
        self.stats = {"warm_requested": 0, "warm_used": 0, "cold_requested": 0,
                      "cold_used": 0, "repaired": 0, "cooled": 0}

    def warm_size(self, n_samples):
        """热启动名额：`zero_template` 时恒 0，否则 `round(n × warm_ratio)`。"""
        if self.zero_template or not self.warm_genomes:
            return 0
        return int(round(max(0, int(n_samples)) * self.warm_ratio))

    def _do(self, problem, n_samples, *args, random_state=None, **kwargs):
        """采样：热启动先用 repair 合法化，再补冷启动，最后去重。"""
        total = max(0, int(n_samples))
        warm_n = min(total, self.warm_size(total))
        cold_n = total - warm_n
        self.stats["warm_requested"] += warm_n
        self.stats["cold_requested"] += cold_n
        seen = set()
        genomes: List[LineupGenome] = []
        if warm_n:
            genomes.extend(self._warm(warm_n, seen))
        if len(genomes) < total:
            genomes.extend(self._cold(total - len(genomes), seen))
        if len(genomes) < total:
            # 冷启动也没给够（CP-SAT 超时/去重耗尽）：再采一轮兜底，绝不返回空种群
            genomes.extend(self._cold(total - len(genomes), seen, seed=self.seed + 7919))
        return genome_array(genomes[:total])

    def _warm(self, want, seen):
        """热启动：按声明顺序取模板，逐个 repair 合法化并去重。"""
        out = []
        if not self.warm_genomes:
            return out
        # **按传入顺序取，不洗牌**：调用方（`engine_pymoo.solve`）会先做一轮热启动粗筛，
        # 把强的排在前面；洗牌会把这份排序白白丢掉（实测 2026-12-06：强骨架在 90 套里
        # 排第 20，随机取 10 套必漏，holdout 从 100% 掉到 0%）。
        candidates = list(self.warm_genomes)
        for position, genome in enumerate(candidates):
            if len(out) >= want:
                break
            fixed = self._repair(genome, seed=self.seed + position)
            signature = fixed.signature()
            if signature in seen:
                continue
            if fixed.signature() != genome.signature():
                self.stats["repaired"] += 1
            seen.add(signature)
            out.append(fixed)
        self.stats["warm_used"] += len(out)
        return out

    def _cold(self, want, seen, seed=None):
        """冷启动：CP-SAT 从零采样（同一个 seen 参与跨批去重）。"""
        if want <= 0:
            return []
        out = []
        seed = self.seed if seed is None else int(seed)
        for attempt in range(4):
            if len(out) >= want:
                break
            batch = self.model.sample_diverse(want - len(out) + 2, seed=seed + attempt)
            for genome in batch:
                signature = genome.signature()
                if signature in seen or len(out) >= want:
                    continue
                seen.add(signature)
                out.append(genome)
        self.stats["cold_used"] += len(out)
        return out

    def _repair(self, genome, seed=0):
        """用约束模型把热启动基因组修成**本次**合法的形态（已合法则原样返回）。

        **关键守卫**：先用**本体口径**判一次合法；合法就零改动返回，绝不进 `model.repair()`。
        理由见 `is_legal_genome`：`model.repair()` 的合法性判定走皮肤口径，会把本来合法的
        强骨架误判为非法并改写掉（实测 2026-12-06：holdout 100% → 0% 的根因）。
        """
        genome = genome.canonical()
        if is_legal_genome(self.model, genome, roster=self.roster, src=self.src):
            return genome
        try:
            return self.model.repair(genome, seed=seed).canonical()
        except Exception as exc:                       # noqa: BLE001 - 单套修复失败不能拖垮整批
            self.log("求解器：热启动修复失败（%s）" % (exc,))
            return genome

# ---------------------------------------------------------------- 交叉

class LineupCrossover(Crossover):
    """两父代 → 两子代：骨架重组 + 领域交叉两条路径。

    - **骨架重组**（`SKELETON_CROSSOVER_RATE`）：随机取父代 A/B 的槽位子集，拼成新骨架，
      携带/契约/召唤/技能按「谁的主人在新骨架里还在」自动取舍——这条路径能重组出
      **旧模板 1~2 步邻域之外**的排布；
    - **领域交叉**（其余）：复用 `recommend_search.SearchContext.crossover_plans` 的排布/技能/
      弹性交叉，再把计划转回基因组。

    子代一律交给 `LineupRepair` 合法化（pymoo 的 `repair=` 钩子），所以这里可以放宽心
    产出「结构上像父母、合法性未定」的中间结果。
    """

    def __init__(self, model, search_context=None, skeleton_rate=SKELETON_CROSSOVER_RATE,
                 seed=42, log=None, **kwargs):
        kwargs.setdefault("n_parents", 2)
        kwargs.setdefault("n_offsprings", 2)
        kwargs.setdefault("prob", 0.9)
        super().__init__(**kwargs)
        self.model = model
        self.search_context = search_context
        self.skeleton_rate = min(1.0, max(0.0, float(skeleton_rate)))
        self.seed = int(seed)
        self.log = log or (lambda *_a, **_k: None)
        #: 调用计数：每次 `_do` 递增并混进 rng 种子。
        #:
        #: **为什么必须混**：旧写法 `rng = random.Random(self.seed + n_matings)`，
        #: 而 `n_matings`（= 种群规模）在整轮进化里基本不变 → 每一代都用**完全相同的
        #: 随机序列**，「骨架重组取哪一排 / 抽哪几只父代 / 要不要换 affix」逐代重复，
        #: 交叉变成确定性的固定变换（实测 2026-12-06：连续两代子代分布一模一样）。
        self.counter = 0
        self.stats = {"skipped": 0, "skeleton": 0, "domain": 0, "fallback": 0}

    def _do(self, problem, X, *args, random_state=None, **kwargs):
        """`X` 形状是 `(n_parents, n_matings, n_var)`；返回 `(n_offsprings, n_matings, n_var)`。"""
        n_offsprings, n_matings, n_var = self.n_offsprings, X.shape[1], X.shape[2]
        rng = random.Random(self.seed + int(n_matings) * 7919 + self.counter)
        self.counter += 1
        out = np.empty((n_offsprings, n_matings, n_var), dtype=object)
        for mating in range(n_matings):
            first = X[0, mating, 0]
            second = X[1, mating, 0]
            if not isinstance(first, LineupGenome) or not isinstance(second, LineupGenome):
                self.stats["skipped"] += 1
                for k in range(n_offsprings):
                    out[k, mating, 0] = first if isinstance(first, LineupGenome) else second
                continue
            children = self._children(first, second, rng)
            for k in range(n_offsprings):
                out[k, mating, 0] = children[k % len(children)]
        return out

    def _children(self, first, second, rng):
        """一次配对 → 两个子代（骨架重组优先，失败退回领域交叉/原样克隆）。"""
        children = []
        if rng.random() < self.skeleton_rate:
            children.append(self._skeleton(first, second, rng))
            children.append(self._skeleton(second, first, rng))
            self.stats["skeleton"] += 2
        domain = self._domain(first, second)
        if domain is not None:
            children.append(domain)
            self.stats["domain"] += 1
        if not children:
            self.stats["fallback"] += 1
            children = [first, second]
        return children

    def _skeleton(self, donor, other, rng):
        """以 `donor` 为主骨架，按概率从 `other` 偷槽位；关联与技能按新骨架重算。

        **`link_slots` 必须严格重建**：旧写法直接 `link_slots=tuple(donor.link_slots)`，
        于是从 `other` 偷进来 / 被挤出去的槽位会在基因里留下**过期或冲突的目标格**
        （目标格可能已经被另一只主精灵占住），下游 `genome_to_lineup` 又要兜底重挑格，
        同一套阵容因此出现多种写法。现在只保留幸存 `links` 的目标格，且目标格仍空着才继承，
        否则交给 `genome_to_lineup` 的 `_free_slot` 确定性重分配（不写进 `link_slots`）。
        """
        slots = list(donor.slots)
        if rng.random() < 0.5:
            # 整排继承（横排 = slot % 3，与引擎口径一致）更符合「阵型」的语义
            row = rng.randrange(3)
            picked = [slot for slot in range(SLOT_COUNT) if slot % 3 == row]
        else:
            picked = rng.sample(range(SLOT_COUNT), rng.randint(1, 3))
        for slot in picked:
            value = other.slots[slot] if slot < len(other.slots) else None
            if value is None:
                continue
            if int(value) in [int(v) for v in slots if v is not None]:
                continue                                  # 本体唯一：已经在场上就不再放第二次
            slots[slot] = int(value)
        kept = set(int(v) for v in slots if v is not None)
        carried = tuple((int(slot), int(base)) for slot, base in donor.carried
                        if int(slot) < SLOT_COUNT and slots[int(slot)] is not None
                        and int(slots[int(slot)]) in kept and int(base) not in kept)
        links = []
        wanted = dict((int(owner), int(target)) for owner, target in donor.link_slots)
        link_slots = []
        for kind, owner, target in donor.links:
            if slots[int(owner)] is None or int(target) in kept:
                continue
            links.append((str(kind), int(owner), int(target)))
            # 幸存 links 的目标格：仍空着才继承（否则由 `_free_slot` 重分配）
            slot = wanted.get(int(owner))
            if (slot is not None and 0 <= int(slot) < SLOT_COUNT
                    and slots[int(slot)] is None):
                link_slots.append((int(owner), int(slot)))
        heroes = [skill for skill in (donor.hero_skill_id, other.hero_skill_id)
                  if skill is not None]
        psychics = [skill for skill in (donor.psychic_skill_id, other.psychic_skill_id)
                    if skill is not None]
        return LineupGenome(
            slots=tuple(slots),
            carried=carried,
            links=tuple(links),
            hero_skill_id=(rng.choice(heroes) if heroes else None),
            psychic_skill_id=(rng.choice(psychics) if psychics else None),
            transforms=tuple(donor.transforms),
            affix=self._affix_of(donor, other, rng),
            link_slots=tuple(link_slots)).canonical()

    def _affix_of(self, donor, other, rng):
        """骨架重组时的阵型加成：**锁定优先**，未锁定时从两个父代里随机继承一档。

        **P0 修复（2026-12-07）**：旧实现无条件在 `donor.affix` / `other.affix` 之间
        随机取，完全不看 `search_context.affix_lock`——用户 `--affix K` 指定的档位会被
        交叉操作悄悄改掉，等价于「显式档位在进化阶段被随机覆盖」。现在锁定生效时**严格
        返回锁定值**，只有未锁定时才走父代随机继承（保持结构多样性）。
        """
        lock = getattr(self.search_context, "affix_lock", None)
        if lock is not None:
            return max(0, min(AFFIX_RANGE[-1], int(lock)))
        return int(other.affix) if rng.random() < 0.5 else int(donor.affix)


    def _domain(self, first, second):
        """领域交叉：复用 `SearchContext.crossover_plans`（没有上下文时返回 None）。"""
        context = self.search_context
        if context is None:
            return None
        try:
            from .. import recommend_search as search_mod

            moved = context.crossover_plans(search_mod.plan_of(_lineup_of(first)),
                                            search_mod.plan_of(_lineup_of(second)), 1)
        except Exception as exc:                       # noqa: BLE001 - 交叉失败退回骨架路径
            self.log("求解器：领域交叉失败（%s）" % (exc,))
            return None
        if not moved:
            return None
        plan, _note = moved[0]
        return _genome_of_plan(plan, first)


def _lineup_of(genome):
    """基因组 → `recommend_search` 认的 lineup 规格（本体号即可，不需要 roster）。"""
    mains = [{"slot": slot, "race": int(value)}
             for slot, value in enumerate(genome.slots) if value is not None]
    links = [{"kind": str(kind), "owner_slot": int(owner), "race": int(target),
              "slot": _target_slot(genome, int(owner))}
             for kind, owner, target in genome.links]
    links.extend({"kind": "神使", "owner_slot": int(slot), "slot": int(slot),
                  "race": int(base)} for slot, base in genome.carried)
    transforms = [{"skill_id": int(skill), "slot": int(slot), "index": int(attr)}
                  for skill, slot, attr in genome.transforms]
    return {"mains": mains, "links": links, "hero": genome.hero_skill_id,
            "psychic": genome.psychic_skill_id, "transforms": transforms}


def _target_slot(genome, owner):
    """契约/召唤实际站的格号（基因里没写时回落到主人格）。"""
    for slot, target in genome.link_slots:
        if int(slot) == int(owner):
            return int(target)
    return int(owner)


def _genome_of_plan(plan, template):
    """`recommend_search` 的 plan → 基因组（保留模板的 affix 与元能技口径）。"""
    slots = [None] * SLOT_COUNT
    for item in plan.get("mains") or ():
        slot = int(item["slot"])
        if 0 <= slot < SLOT_COUNT:
            slots[slot] = int(item["race"])
    carried = []
    links = []
    link_slots = []
    for item in plan.get("links") or ():
        kind = str(item.get("kind") or "契约")
        owner = int(item.get("owner_slot") or 0)
        race = int(item["race"])
        if kind == "神使":
            carried.append((owner, race))
            continue
        links.append((kind, owner, race))
        slot = item.get("slot")
        if slot is not None and int(slot) != owner:
            link_slots.append((owner, int(slot)))
    transforms = [(int(item["skill_id"]), int(item.get("slot") or 0),
                   int(item.get("index") or 0))
                  for item in plan.get("transforms") or () if item.get("skill_id")]
    return LineupGenome(
        slots=tuple(slots), carried=tuple(carried), links=tuple(links),
        hero_skill_id=plan.get("hero"), psychic_skill_id=plan.get("psychic"),
        transforms=tuple(transforms), affix=int(getattr(template, "affix", 0) or 0),
        link_slots=tuple(link_slots)).canonical()


# ---------------------------------------------------------------- 变异

class LineupMutation(Mutation):
    """领域变异：7 个 `recommend_search` 算子 + 「从零探索」大跨度变阵。

    **为什么还要自己写从零探索**：旧版局部搜索只在精英的 1~2 步邻域爬，模板库里没有接近
    骨架的守阵（例如排位 `buff_id=26 繁花成阵`）就永远搜不出来。从零探索一次换 1~3 只主力、
    重排站位、重抽技能/契约/加成，直接跳到搜索空间的另一片区域。

    算子按权重轮转（`operator_weights`），每套候选独立抽一次——不按代切换，
    免得整代都落在同一种变异上。
    """

    #: 领域算子 ↔ `recommend_search` 的计划级算子（`crossover` 走 Crossover 组件，不在这里）
    #:
    #: **2026-12-09 去职业化**：`deshield_to_attack`（按职业把纯盾位换成神攻/神速核心）
    #: 已从算子池移除——它按职业筛选、按职业替换，与主人口径直接冲突。
    #: 反平局改由纯实战结果梯度（`progress_score` / `progress_shaping_bonus`）
    #: 与纯技能机制对策（`counter_sub` / `skill_switch`）承担。
    #: 保留 `_deshield` 方法仅供外部显式调用（默认链路不抽它，见 `DEFAULT_OPERATOR_WEIGHTS`）。
    DOMAIN_OPERATORS = ("position_swap", "counter_sub", "skill_switch",
                        "affix_switch", "speed_boost", "hero_guard")

    def __init__(self, model, search_context=None, explore_rate=EXPLORE_MUTATION_RATE,
                 operator_weights=None, seed=42, log=None, prob=0.9, unique=True,
                 **kwargs):
        kwargs.setdefault("prob", prob)
        super().__init__(**kwargs)
        self.model = model
        self.search_context = search_context
        self.explore_rate = min(1.0, max(0.0, float(explore_rate)))
        self.operator_weights = dict(operator_weights or DEFAULT_OPERATOR_WEIGHTS)
        self.seed = int(seed)
        self.log = log or (lambda *_a, **_k: None)
        self.counter = 0
        #: 去重重试开关（2026-12-09）：同一批子代里不再重复产出同一套阵。
        #: 显式 `unique=False` 可退回旧行为（单测/对照用）。
        self.unique = bool(unique)
        #: 最近一次 `_mutate` 真正生效的算子名（anti-draw 统计用；None = 从零探索/回退）
        self.last_operator = None
        self.stats = dict((name, 0) for name in
                          self.DOMAIN_OPERATORS + ("explore", "fallback"))

    def _do(self, problem, X, *args, random_state=None, **kwargs):
        """对每一行独立做一次变异；失败的候选原样保留（由 Repair 兜底）。

        2026-12-09 去重重试：`unique` 打开时维护本批的已见签名集合，重复子代最多重试
        `IMMIGRANT_RETRIES` 次——**同一代里不再反复产出同一套阵**（实测今日 80 个唯一
        基因对应 768 场仿真，重复基因白烧了大量预算）。`unique=False` 时行为与旧版一致。
        """
        Xp = np.empty(X.shape, dtype=object)
        rng = random.Random(self.seed + self.counter)
        self.counter += 1
        seen = set() if self.unique else None
        for index in range(len(X)):
            genome = X[index, 0]
            if not isinstance(genome, LineupGenome):
                Xp[index, 0] = genome
                continue
            Xp[index, 0] = self._mutate(genome, rng, seen=seen)
        return Xp

    def _mutate(self, genome, rng, seen=None):
        """单套基因组 → 变异后的基因组（不做合法性承诺，交给 `LineupRepair`）。

        `last_operator` 记录**本次实际生效**的算子里最后一个（`None` 表示走的是从零探索或
        全部失败回退）：engine_pyribs 的发射器靠它单独统计去盾转矛的命中率。

        **去重重试（2026-12-09）**：给了 `seen`（已见签名的 set）时，变异出的子代若与已见
        基因重复，最多再做 `IMMIGRANT_RETRIES` 次轻量定向变异；全部失败就返回最后一个结果
        （仍交给 Repair/去重淘汰），**绝不返回 None 或非法基因**。
        """
        self.last_operator = None
        mutated = self._mutate_once(genome, rng)
        if not isinstance(seen, set) or mutated is None:
            return mutated if mutated is not None else genome
        attempts = 0
        while mutated.signature() in seen and attempts < int(IMMIGRANT_RETRIES):
            attempts += 1
            self.stats["retried"] = self.stats.get("retried", 0) + 1
            retried = self._mutate_once(mutated if mutated is not None else genome, rng)
            if retried is None:
                break
            mutated = retried
        if mutated is not None:
            seen.add(mutated.signature())
        return mutated if mutated is not None else genome

    def _mutate_once(self, genome, rng):
        """一次变异尝试（从零探索优先，其次领域算子；全失败返回 None）。"""
        self.last_operator = None
        if rng.random() < self.explore_rate:
            mutated = self._explore(genome, rng)
            if mutated is not None:
                self.stats["explore"] += 1
                return mutated
        operator = self._pick_operator(rng)
        mutated = self._domain(genome, operator, rng)
        if mutated is not None:
            self.stats[operator] = self.stats.get(operator, 0) + 1
            self.last_operator = operator
            return mutated
        self.stats["fallback"] += 1
        return None

    def _pick_operator(self, rng):
        """按权重抽一个领域算子（权重全 0 时退回均匀抽取）。"""
        names = [name for name in self.DOMAIN_OPERATORS
                 if float(self.operator_weights.get(name, 0.0) or 0.0) > 0]
        if not names:
            return rng.choice(list(self.DOMAIN_OPERATORS))
        weights = [float(self.operator_weights.get(name, 0.0)) for name in names]
        return rng.choices(names, weights=weights, k=1)[0]

    def _domain(self, genome, operator, rng):
        """调 `SearchContext` 的对应算子，取第一条方案转回基因组（失败返回 None）。

        `deshield_to_attack` **已停用**（2026-12-09 去职业化）：它按官方职业筛选纯盾位
        并定向换成神攻/神速核心，属于「按职业替换」。这里保留入口只为外部显式调用，
        `DEFAULT_OPERATOR_WEIGHTS` 里没有它，`_pick_operator` 抽不到它。
        """
        context = self.search_context
        if operator == "deshield_to_attack":
            return self._deshield(genome, rng)
        if context is None:
            return None
        if operator == "affix_switch":
            return self._affix_switch(genome, context, rng)
        try:
            from .. import recommend_search as search_mod

            plan = search_mod.plan_of(_lineup_of(genome))
            moves = self._plans_of(context, operator, plan, rng)
        except Exception as exc:                       # noqa: BLE001 - 单步失败不能拖垮整批
            self.log("求解器：%s 变异失败（%s）" % (operator, exc))
            return None
        if not moves:
            return None
        plan = moves[rng.randrange(len(moves))]
        return _genome_of_plan(plan, genome)

    def _deshield(self, genome, rng):
        """去盾转矛：把纯盾位换成高输出/破盾核心（严格遵守 affix_lock 与 bans）。"""
        lock = getattr(self.search_context, "affix_lock", None)
        constraints = getattr(self.model, "constraints", None)
        banned = getattr(self.model, "banned_bases", None) or set()
        return deshield_genome(self.model, genome, rng, banned=banned,
                               affix_lock=lock)

    def _affix_switch(self, genome, context, rng):
        """**真正换掉 affix 的那个变异**（P0-3）。

        `SearchContext.affix_switch_plans(plan, 2)` 返回的是三元组
        `(plan, note, new_affix)`。旧代码只取了 `item[0]`（plan，原样深拷贝）就交给
        `_genome_of_plan`，而后者用**模板基因的 affix** 覆盖新值 —— 于是这个算子产出的
        子代与父代逐字段相同，是彻头彻尾的**空操作**（`stats["affix_switch"]` 还在涨，
        实际一次都没换过档位）。

        现在保留 `new_affix` 并显式写进新基因；若 `context.affix_lock` 已锁定
        （用户 `--affix K` 或调用方写死档位）则**尊重锁定**、直接返回 None，
        让变异走其他算子或由 Repair 兜底，绝不擅自改用户指定的档位。
        """
        lock = getattr(context, "affix_lock", None)
        if lock is not None:
            return None
        try:
            from .. import recommend_search as search_mod

            plan = search_mod.plan_of(_lineup_of(genome))
            rows = context.affix_switch_plans(plan, 2, current=int(genome.affix or 0))
        except Exception as exc:                       # noqa: BLE001 - 失败不拖垮整批
            self.log("求解器：affix_switch 变异失败（%s）" % (exc,))
            return None
        options = []
        for row in rows or ():
            if isinstance(row, tuple) and len(row) >= 3:
                options.append((row[0], row[2]))
            elif isinstance(row, tuple) and len(row) == 2:
                options.append((row[0], None))
        options = [item for item in options if item[1] is not None
                   and int(item[1]) != int(genome.affix or 0)]
        if not options:
            return None
        plan, affix = options[rng.randrange(len(options))]
        mutated = _genome_of_plan(plan, genome)
        return replace(mutated, affix=int(affix)).canonical()

    @staticmethod
    def _plans_of(context, operator, plan, rng):
        """按算子名取计划列表（只取 1~2 条，避免单次变异生成一大坨再丢）。"""
        if operator == "position_swap":
            return [item[0] for item in context.position_swap_plans(plan, 2)]
        if operator == "counter_sub":
            return [item[0] for item in context.counter_sub_plans(plan, 2)]
        if operator == "skill_switch":
            return [item[0] for item in context.skill_switch_plans(plan, 2)]
        if operator == "affix_switch":
            # affix_switch 必须保留三元组里的 new_affix（见 `_affix_switch`），
            # 这里只返回 plan 列表的旧口径**会丢档位**，因此不再走这条通用路径。
            return []
        if operator == "speed_boost":
            return [item[0] for item in context.speed_boost_plans(plan, 2)]
        if operator == "hero_guard":
            return [item[0] for item in context.hero_guard_plans(plan, 2)]
        return []

    def _explore(self, genome, rng):
        """从零探索：大跨度换将 + 站位重排 + 重抽技能/契约/加成。

        做法：先从背包候选池里挑 `1..EXPLORE_MAX_SWAP` 个**当前不在场上**的本体替换掉主力的
        随机若干个，再整份交给 `ConstraintModel.repair()` 重新合法化——repair 会顺带重挑契约/
        召唤配对、英雄技/通灵技授予者与站位，所以这里只需要「换谁上场」。

        **不再一刀切清空契约/携带**：旧写法 `carried=(), links=(), link_slots=()` 会把
        「主人换了、但契约兽/携带对象还在场上」的那部分**一起丢掉**——那是结构化信息，
        不是累赘。现在只保留「主人未被替换、且目标不与新主力冲突」的那些条目，
        其余交给 `repair()` 重新配对（`_materialize` 本来就会重挑）。
        """
        pool = self._pool_bases()
        if not pool:
            return None
        slots = list(genome.slots)
        on_field = set(int(v) for v in slots if v is not None)
        fresh = [base for base in pool if int(base) not in on_field]
        if not fresh:
            return None
        occupied = [slot for slot, value in enumerate(slots) if value is not None]
        if not occupied:
            return None
        count = min(len(occupied), len(fresh), rng.randint(1, EXPLORE_MAX_SWAP))
        targets = rng.sample(occupied, count)
        picks = self._prior_picks(fresh, count, rng)
        replaced_slots = set(int(slot) for slot in targets)
        swapped_out = set(int(slots[slot]) for slot in targets if slots[slot] is not None)
        for slot, base in zip(targets, picks):
            slots[slot] = int(base)
        # 幸存者：主人没有被替换的那部分关联
        survivors = [item for item in genome.carried
                     if int(item[0]) not in replaced_slots]
        # 携带目标已经被换下场时，那条携带也一起失效
        survivors = [item for item in survivors if int(item[1]) not in swapped_out]
        links = [item for item in genome.links
                 if int(item[1]) not in replaced_slots and int(item[2]) not in swapped_out]
        explicit = dict((int(owner), int(target)) for owner, target in genome.link_slots)
        link_slots = []
        for kind, owner, target in links:
            slot = explicit.get(int(owner))
            if slot is not None and 0 <= int(slot) < SLOT_COUNT and slots[int(slot)] is None:
                link_slots.append((int(owner), int(slot)))
        candidate = LineupGenome(
            slots=tuple(slots), carried=tuple(survivors), links=tuple(links),
            link_slots=tuple(link_slots),
            hero_skill_id=genome.hero_skill_id,
            psychic_skill_id=genome.psychic_skill_id,
            transforms=genome.transforms,
            affix=self._affix_for(genome, rng))
        try:
            return self.model.repair(candidate, seed=rng.randrange(1 << 20)).canonical()
        except Exception as exc:                       # noqa: BLE001 - 探索失败不算错
            self.log("求解器：从零探索修复失败（%s）" % (exc,))
            return None

    def _prior_picks(self, fresh, count, rng):
        """从「当前不在场上」的本体里抽 `count` 个用来替换主力。

        **环境先验偏置**（Phase 2B）：`model.constraints.core_prior` 给的是
        「战报胜阵 + 守阵环境里高频且我方拥有」的本体权重（已归一化到 0~1）。这里用
        `1 + prior × EXP LORE_PRIOR_WEIGHT` 作抽样权重，**保留随机性**：
        高先验的本体更容易被抽中，但低先验的仍有机会——多样性不能被先验吃掉。

        没有先验（空 dict / 模型不提供）时退化成 `rng.sample`，与旧行为逐位相同。
        """
        items = [int(base) for base in (fresh or ())]
        if count <= 0 or not items:
            return []
        prior = _core_prior_of(self.model)
        if not prior:
            return rng.sample(items, count)
        weights = [1.0 + EXPLORE_PRIOR_WEIGHT * float(prior.get(base, 0.0))
                   for base in items]
        picked = []
        pool = list(items)
        pool_weights = list(weights)
        for _ in range(min(int(count), len(pool))):
            chosen = rng.choices(pool, weights=pool_weights, k=1)[0]
            index = pool.index(chosen)
            picked.append(chosen)
            pool.pop(index)
            pool_weights.pop(index)
        return picked

    def _affix_for(self, genome, rng):
        """从零探索时的阵型加成：**锁定优先**，未锁定时才按 30% 概率随机换档。

        **P0 修复（2026-12-07）**：旧实现无条件按 30% 概率改成 `rng.choice(0..9)`，
        完全不看 `search_context.affix_lock`。于是用户 `--affix 6`（或调用方按「与守阵
        同款」显式锁定档位）时，从零探索产出的子代仍会飘到 0–9 任意档位——既违背用户
        指定，也会**凭空刷高**胜率（我方加成档位越高越强，模拟里没有任何依据）。

        口径：

        1. `search_context.affix_lock is not None` → **严格锁定**该值；
        2. 没锁时允许 30% 概率换档（保留探索多样性，单测
           `test_lineup_mutation_affix_switch_really_changes_affix` 依赖这一点）；
        3. 未锁但模型自带档位（`model.constraints.affix`）时，换档上界不超过它 +2
           （`AFFIX_EXPLORE_BAND`），禁止无依据一路飘到 9 虚刷胜率。
        """
        lock = getattr(self.search_context, "affix_lock", None)
        if lock is not None:
            return max(0, min(AFFIX_RANGE[-1], int(lock)))
        current = int(getattr(genome, "affix", 0) or 0)
        if rng.random() >= 0.3:
            return current
        band = _affix_band(self.model, current)
        return int(rng.randrange(band[0], band[1] + 1))

    def _pool_bases(self):
        """背包里可上场的本体（按战力降序，取候选池前 60%）。"""
        pool = getattr(self.model, "pool", None) or ()
        ordered = sorted(pool, key=lambda item: (-float(item.power or 0.0), item.base_race_id))
        limit = max(1, int(round(len(ordered) * 0.6)))
        return [int(item.base_race_id) for item in ordered[:limit]]


def _core_prior_of(model):
    """模型的 `constraints.core_prior` → `{int 本体: float 权重}`（缺失时返回空）。"""
    constraints = getattr(model, "constraints", None)
    raw = getattr(constraints, "core_prior", None)
    if not isinstance(raw, dict) or not raw:
        return {}
    out = {}
    for key, value in raw.items():
        try:
            race = int(key)
            weight = float(value)
        except (TypeError, ValueError):
            continue
        if weight > 0:
            out[race] = weight
    return out



def _affix_band(model, current):
    """从零探索允许的档位区间 `(lo, hi)`：围绕当前档位、且有模型侧参照时设上界。

    没有模型参照（`model.constraints.affix` 取不到）时退回全局合法区间，
    与旧行为一致；有参照时上界 = `max(current, 参照) + AFFIX_EXPLORE_BAND`，
    下界不设额外限制（低档位只会更弱，不影响刷分风险）。
    """
    lo, hi = int(AFFIX_RANGE[0]), int(AFFIX_RANGE[-1])
    reference = None
    constraints = getattr(model, "constraints", None)
    value = getattr(constraints, "affix", None)
    if isinstance(value, int) and not isinstance(value, bool):
        reference = int(value)
    if reference is None:
        return lo, hi
    hi = max(lo, min(hi, max(current, reference) + AFFIX_EXPLORE_BAND))
    return lo, hi



# ---------------------------------------------------------------- 合法性判定（本体口径）

def is_legal_genome(model, genome, roster=None, src=None, mapping=None):
    """基因组是否**同时满足求解器硬约束与官方阵型门禁**（本体口径）。

    **必须先过求解器硬约束**：`is_legal_genome` 原先只跑官方门禁
    `_validate_decoded_formation`，完全绕过 `model._accept(...)`。于是缺
    `must_include_species`、站错 `locked_slots`、不满足 `speed_margin_min` 的热启动模板/
    变异子代，只要「阵型结构本身合法」就会命中「已合法 → 零改动」守卫跳过 `repair()`，
    硬约束被静默丢弃（实测 2026-12-06）。现在顺序改成：

    1. `model._accept(genome, required_counter_tags)` 校验求解器硬约束（含锁定格位精确校验）；
    2. 再用本体口径的阵型代码过官方门禁。

    求解器硬约束包含龙尊上限（`max_dragons<=2`）与通灵师上限（`max_psychics<=1`），
    因此双通灵师 / 三龙尊子代都会被判非法并送 `model.repair()`，不会被「已合法零改动」放过。

    **为什么不能直接用 `model.validate()`**：`ConstraintModel` 内部的 `_code_of` 走
    `genome.genome_to_code()`，而那条路径会把主精灵写成**背包实例（可能是皮肤号）**；
    `_validate_decoded_formation` 的「英雄技授予者」判定却认**解码出来的本体**，于是
    皮肤号写进去以后授予者集合算空，「英雄技 307342 没有对应的上阵超级英雄」这种**假非法**
    就冒出来了（实测 2026-12-06：6 套热启动里 5 套被误判非法，随后被 replace 成别的阵容，
    强骨架直接丢失，holdout 从 100% 掉到 0%）。

    本函数改用 `runner.code_of_genome`（主精灵写本体），保证「合法性判定」与
    「旧版候选生成」同口径。缺 roster/src 时退回 `model.validate`（此时调用方要自己保证口径）。
    """
    if not _accepts_genome(model, genome):
        return False
    if roster is None or src is None:
        return not list(model.validate(genome))
    try:
        from .runner import code_of_genome

        code = code_of_genome(genome, roster, src, mapping=mapping)
    except Exception:                                    # noqa: BLE001 - 生成失败按非法处理
        return False
    validator = getattr(model, "validator", None)
    if validator is None:
        return True
    try:
        return not list(validator().errors(code))
    except Exception:                                    # noqa: BLE001
        return False


def _accepts_genome(model, genome):
    """求解器硬约束自检（`model._accept`）；模型没提供时按「通过」处理。

    `_accept` 只做**求解器侧**的硬约束（人数、必带、锁定格位、对策标签、先手速度），
    并含龙尊上限（`max_dragons`）与通灵师上限（`max_psychics<=1`）两道数量闸
    （口径均为 `genome.bases()`，含契约/召唤与携带位）。
    不碰官方门禁，所以与后面的 `code_of_genome` 校验是互补的两道门，不重复也不冲突。
    """
    accept = getattr(model, "_accept", None)
    if not callable(accept):
        return True
    constraints = getattr(model, "constraints", None)
    required = tuple(getattr(constraints, "required_counter_tags", ()) or ())
    try:
        return bool(accept(genome, required))
    except Exception:                                    # noqa: BLE001 - 自检异常按非法处理
        return False


#: 领域算子的默认权重（与 `recommend_search.OPERATORS` 的档位配额同量级）。
#:
#: **2026-12-09 去职业化**：`deshield_to_attack` 已从默认池剔除——默认变异里
#: **0 个**按职业筛选/替换的算子。反平局靠纯实战结果梯度（`progress_score`）与
#: 纯技能机制对策（`counter_sub` 的对策标签轮转）推进，不按职业贴标签换人。
DEFAULT_OPERATOR_WEIGHTS = {
    "position_swap": 0.24,
    "counter_sub": 0.26,
    "skill_switch": 0.18,
    "affix_switch": 0.10,
    "speed_boost": 0.12,
    "hero_guard": 0.10,
}


# ---------------------------------------------------------------- 修复与去重

def _role_of(model, base):
    """本体 -> Candidate（拿不到返回 None）。"""
    pool = getattr(model, "by_base", None)
    if not isinstance(pool, dict):
        return None
    try:
        return pool.get(int(base))
    except (TypeError, ValueError):
        return None


def _deshield_candidates(model, banned=()):
    """**已停用**：背包里可以拿来「转矛」的高价值核心（按职业筛选）。

    2026-12-09 去职业化：`deshield_genome` 不在默认运行链路里，本函数同属停用路径。

    优先级（同分再看战力）：

    1. 带 **shield_break**（破盾）的输出位——直接克 22 战意强化与高盾肉阵；
    2. 带 **dispel**（驱散）的输出位——打掉守方增益；
    3. 其余 **attacker**（神攻/神速）——纯输出位，靠伤害堆死对面。

    一律**排除**肉盾位（拿去换肉盾等于没换）与被 bans 禁掉的本体。
    """
    pool = getattr(model, "pool", None) or ()
    banned = set(int(base) for base in (banned or ()))
    picked = []
    for item in pool:
        base = int(item.base_race_id)
        if base in banned or item.is_tank:
            continue
        rank = 3
        if item.has_shield_break:
            rank = 0
        elif item.has_dispel:
            rank = 1
        elif item.is_attacker:
            rank = 2
        if rank >= 3:
            continue
        picked.append((rank, -float(item.power or 0.0), base, item))
    picked.sort()
    return [item for _rank, _power, _base, item in picked]


def deshield_genome(model, genome, rng, banned=(), max_swap=DESHIELD_MAX_SWAP,
                    affix_lock=None):
    """**已停用**：「去盾转矛」把阵容里的**纯盾位**按职业定向换成高输出/破盾核心。

    2026-12-09 主人口径：**不搞职业限制/职业歧视**。本函数属于「按职业筛选 + 按职业
    替换」，因此：

    - 从 `LineupMutation.DOMAIN_OPERATORS` 与 `DEFAULT_OPERATOR_WEIGHTS` 移除；
    - `engine_pymoo._adaptive_operator_weights` / `engine_pyribs._deshield_variants`
      不再调用它；
    - `runner.warm_start_genomes` 的 `deshield_ratio` 默认 0.0（等于不生成变体）。

    保留导出与函数体只为**向后兼容外部 import 与单测**；默认运行链路绝不调用。
    反平局改由纯实战结果梯度（`progress_score` / `progress_shaping_bonus`）与
    纯技能机制对策（`counter_sub` / `shield_break` / `dispel`）承担。

    这是 anti-draw 的主力算子（规格：守阵 -> 攻阵的定向改写）。口径：

    - **只换纯盾位**：is_tank 且没有 shield_break / dispel 的主力（带破盾的肉盾是战术位，
      换掉反而丢手段）；契约/召唤目标、同格携带对象与锁定格位**一律不动**；
    - 每次换 1-2 个（max_swap 封顶），且新核心**必须当前不在场上**（本体唯一）；
    - 换完交给 model.repair() 合法化，保证 100% 合法；
    - **affix_lock 严格遵守**：锁定时原样保留该档位，绝不改档位。

    返回新基因组；没有可换的纯盾位 / 没有可用的核心 / 修复失败时返回 None
    （调用方按「本算子无操作」处理，交给其他算子或 Repair 兜底）。
    """
    if model is None or genome is None:
        return None
    banned = set(int(base) for base in (banned or ()))
    # 契约/召唤目标与同格携带对象都不是「独立主力位」，不能拿来换
    linked_targets = set(int(row[2]) for row in genome.links)
    linked_targets.update(int(pair[1]) for pair in genome.carried)
    forced_slots = set(int(slot) for slot, _base in getattr(genome, "link_slots", ()) or ())
    tanks = []
    for slot, value in enumerate(genome.slots):
        if value is None:
            continue
        base = int(value)
        item = _role_of(model, base)
        if item is None or not item.is_pure_tank:
            continue
        if base in linked_targets or slot in forced_slots:
            continue
        tanks.append((slot, base))
    if not tanks:
        return None
    on_field = set(int(value) for value in genome.slots if value is not None)
    pool = [item for item in _deshield_candidates(model, banned)
            if int(item.base_race_id) not in on_field]
    if not pool:
        return None
    count = min(len(tanks), len(pool), max(1, int(max_swap or 1)))
    if count <= 0:
        return None
    rng = rng or random.Random(0)
    # 优先换掉「最肉」的那几个纯盾位（战力最高的肉盾通常就是拖回合的主力）
    tanks.sort(key=lambda pair: (-float((_role_of(model, pair[1]).power) or 0.0), pair[0]))
    targets = tanks[:count]
    picks = pool[:count]
    slots = list(genome.slots)
    replaced = set(base for _slot, base in targets)
    swapped = set(int(item.base_race_id) for item in picks)
    for (slot, _base), item in zip(targets, picks):
        slots[slot] = int(item.base_race_id)
    # 幸存者：主人没有被替换、目标也没被换下场的那些关联
    carried = [pair for pair in genome.carried
               if int(pair[0]) not in replaced and int(pair[1]) not in swapped]
    links = [row for row in genome.links
             if int(row[1]) not in replaced and int(row[2]) not in swapped]
    explicit = dict((int(owner), int(slot)) for owner, slot in genome.link_slots)
    link_slots = []
    for kind, owner, target in links:
        slot = explicit.get(int(owner))
        if slot is not None and 0 <= int(slot) < SLOT_COUNT and slots[int(slot)] is None:
            link_slots.append((int(owner), int(slot)))
    affix = int(genome.affix or 0)
    if affix_lock is not None:
        affix = max(0, min(AFFIX_RANGE[-1], int(affix_lock)))
    candidate = LineupGenome(
        slots=tuple(slots), carried=tuple(carried), links=tuple(links),
        link_slots=tuple(link_slots),
        hero_skill_id=genome.hero_skill_id,
        psychic_skill_id=genome.psychic_skill_id,
        transforms=genome.transforms,
        affix=affix,
    )
    try:
        return model.repair(candidate, seed=rng.randrange(1 << 20)).canonical()
    except Exception as exc:                            # noqa: BLE001 - 转矛失败不算错
        _LOG.warning("求解器：去盾转矛修复失败（%s）", exc)
        return None

class LineupRepair(Repair):
    """调 `ConstraintModel.repair()` 做**最小编辑距离**合法化（设计规格 §4.2）。

    与旧版 `REPAIR_ORDER`「逐级删组件」的关键差别：这里求的是「离原解最近的合法解」，
    删的是真正冲突的那一件，而不是从最贵的元能技开始一路削到底。

    单次修复预算 < 20 ms（`SolverConstraints.max_time_in_seconds` 默认 0.05 s 超时兜底）；
    超时/无解时 `ConstraintModel` 自己降级到确定性结构修复，永不抛异常。
    """

    def __init__(self, model, seed=42, log=None, roster=None, src=None, **kwargs):
        super().__init__(**kwargs)
        self.model = model
        self.seed = int(seed)
        self.log = log or (lambda *_a, **_k: None)
        #: 本体口径判定的上下文；给了就「已合法零改动」，不给才一律送 `model.repair()`
        self.roster = roster
        self.src = src
        self.stats = {"repaired": 0, "unchanged": 0, "fallback": 0, "seconds": 0.0}

    def _do(self, problem, X, *args, **kwargs):
        """逐行修复；单行失败时保留原值（后面的去重/评估自然会淘汰它）。"""
        import time as _time

        out = np.empty(X.shape, dtype=object)
        for index in range(len(X)):
            genome = X[index, 0]
            if not isinstance(genome, LineupGenome):
                out[index, 0] = genome
                continue
            started = _time.perf_counter()
            # 已合法（**本体口径**判定）就零改动返回：`model.repair()` 的判定走皮肤口径，
            # 会把合法的强骨架误判成非法并改写（见 `is_legal_genome` 的说明）。
            if is_legal_genome(self.model, genome, roster=self.roster, src=self.src):
                self.stats["unchanged"] += 1
                out[index, 0] = genome
                continue
            try:
                fixed = self.model.repair(genome, seed=self.seed + index)
            except Exception as exc:                   # noqa: BLE001 - 修复绝不允许抛
                self.log("求解器：修复失败，保留原解（%s）" % (exc,))
                self.stats["fallback"] += 1
                out[index, 0] = genome
                continue
            self.stats["seconds"] += _time.perf_counter() - started
            if fixed.signature() == genome.signature():
                self.stats["unchanged"] += 1
            else:
                self.stats["repaired"] += 1
            out[index, 0] = fixed.canonical()
        return out


#: 冷启动移民的通用参数（2026-12-09 防早熟）。
#:
#: 痛点（今日实测）：`0236d497172c` 的 6 代进化里 `batch_sizes = [20,20,20,20,20,20]`，
#: 而真正被真实打分过的**唯一基因只有 80 个**（768 场仿真里 286 场是缓存命中）——
#: 重复基因把种群名额白烧掉了，且 6 代内就收敛到局部极值（4 个候选同为 100%）。
#:
#: 两条对策（都不涨预算、都不放宽任何硬约束）：
#: 1. `LineupDeduplication` 级别的**去重重试**：子代与已见过基因重复时，最多再做
#:    `IMMIGRANT_RETRIES` 次轻量定向变异 + 合法性修复；
#: 2. **冷启动移民**：每代替换最末 `max(2, pop_size // 10)` 个冗余槽位为全新的合法个体
#:    （`ConstraintModel.sample_diverse` 走的是同一套 CP-SAT 硬约束，含 `max_dragons <= 2`）。
#:    同一套硬约束含 `max_psychics <= 1`（通灵师至多上阵 1 只，2026-12-10）。
IMMIGRANT_RETRIES = 3
IMMIGRANT_MIN_COUNT = 2
IMMIGRANT_POP_RATIO = 0.1


def immigrant_count(pop_size):
    """每代冷启动移民的条数：`max(2, pop_size // 10)`；`pop_size < 8` 时恒 0（小种群不折腾）。"""
    size = int(pop_size or 0)
    if size < 8:
        return 0
    return max(int(IMMIGRANT_MIN_COUNT), int(round(size * float(IMMIGRANT_POP_RATIO))))


class LineupImmigrants(Repair):
    """**防早熟冷启动移民**：每代替换最末若干个冗余/重复个体为全新合法探索个体。

    为什么放在 `Repair` 位置：pymoo 的修复发生在**评估之前**，在这里替换掉的个体不会
    被白白评估（省预算），且替换后立刻用 `ConstraintModel` 的同一套硬约束合法化。

    「冗余」的判定（从保守到激进，全部只看已有信息）：

    1. 与本次全局已见基因重复（最典型的浪费）；
    2. 若替换名额还有剩，再挑「本代里签名重复的靠后个体」；
    3. 还不够就按顺序补最末几位——保证**每代都注入新基因**，这正是防早熟的定义。

    `enabled=False`（`pop_size < 8` 或调用方关闭）时完全不做任何事，行为与旧版逐位相同。
    """

    def __init__(self, model, pop_size=None, seed=42, log=None, roster=None, src=None,
                 enabled=True, **kwargs):
        super().__init__(**kwargs)
        self.model = model
        self.pop_size = int(pop_size or 0)
        self.seed = int(seed)
        self.log = log or (lambda *_a, **_k: None)
        self.roster = roster
        self.src = src
        self.enabled = bool(enabled) and immigrant_count(self.pop_size) > 0
        self.seen = set()
        #: 记账：注入条数 / 去重重试次数 / 失败（保持原解）次数
        self.stats = {"injected": 0, "retried": 0, "failed": 0, "rounds": 0,
                      "unique_ratio": None, "signatures": 0}

    def note_seen(self, signatures):
        """把已评估/已采样过的基因签名登记进 `seen`（`engine_pymoo` 传全部历史）。"""
        for signature in signatures or ():
            if signature:
                self.seen.add(str(signature))

    def _do(self, problem, X, *args, **kwargs):
        """替换最末若干个冗余个体（默认链路：`enabled` 为 False 时原样返回）。"""
        if not self.enabled or X is None or len(X) == 0:
            return X

        count = min(immigrant_count(self.pop_size), len(X))
        if count <= 0:
            return X
        self.stats["rounds"] += 1
        genomes = []
        for index in range(len(X)):
            value = X[index, 0]
            genomes.append(value if isinstance(value, LineupGenome) else None)
        signatures = [genome.signature() if genome is not None else "" for genome in genomes]
        # 1) 优先挑「全局已见过的重复」；2) 其次「本代内重复的靠后个体」；3) 最后按末尾补齐
        victims = []
        local_seen = set()
        duplicates = []
        for index, signature in enumerate(signatures):
            if not signature:
                continue
            if signature in self.seen or signature in local_seen:
                duplicates.append(index)
            local_seen.add(signature)
        for index in reversed(duplicates):
            if len(victims) >= count:
                break
            if index not in victims:
                victims.append(index)
        for index in range(len(X) - 1, -1, -1):
            if len(victims) >= count:
                break
            if index not in victims:
                victims.append(index)
        taken = set(signatures)
        # **每代只向 CP-SAT 要一次**（`count + 2` 套，按需取用）：`sample_diverse` 是
        # 逐套 CP-SAT 求解，逐格各要一次会把求解拖慢一个量级。多要 2 套是为了过滤掉
        # 「与已见基因重复 / 不合法」后仍能凑够本代名额。
        pool = []
        try:
            pool = list(self.model.sample_diverse(int(count) + 2,
                                                 seed=self.seed + self.stats["rounds"] * 131) or ())
        except Exception as exc:                   # noqa: BLE001 - 采样失败就不移民
            self.log("求解器：冷启动移民采样失败（%s）" % (exc,))
            pool = []
        injected = 0
        for index in sorted(victims):
            fresh = None
            while pool:
                candidate = pool.pop(0)
                if not isinstance(candidate, LineupGenome):
                    continue
                candidate = candidate.canonical()
                signature = candidate.signature()
                if signature in taken or signature in self.seen:
                    continue
                if not is_legal_genome(self.model, candidate, roster=self.roster,
                                       src=self.src):
                    continue
                taken.add(signature)
                fresh = candidate
                break
            if fresh is None:
                self.stats["failed"] += 1
                continue
            X[index, 0] = fresh
            self.seen.add(fresh.signature())
            injected += 1
        # 把本代保留下来的个体签名也登记进 `seen`，保证跨代重复个体在下一代能被准确识别
        self.seen.update(local_seen)
        self.stats["injected"] += injected
        self.stats["signatures"] = len(self.seen)
        return X


class LineupDuplicateElimination(DuplicateElimination):
    """按 `genome.signature()` 去重（同签名 = 同一套阵容，与基因哈希同口径）。"""

    def _do(self, pop, other, is_duplicate):
        """标记重复项：与 `other`（父代/已产出子代）或本批更早的个体签名相同即重复。"""
        seen = set()
        if other is not None:
            for individual in other:
                signature = _signature_of(individual)
                if signature:
                    seen.add(signature)
        for index, individual in enumerate(pop):
            signature = _signature_of(individual)
            if not signature:
                is_duplicate[index] = True
                continue
            if signature in seen:
                is_duplicate[index] = True
                continue
            seen.add(signature)
        return is_duplicate


def _signature_of(individual):
    """pymoo Individual → 基因签名（不是基因组则为空串）。"""
    genome = getattr(individual, "X", None)
    if genome is None:
        return ""
    try:
        value = genome[0]
    except (TypeError, IndexError, KeyError):
        return ""
    if not isinstance(value, LineupGenome):
        return ""
    return value.signature()


__all__ = ["LineupSampling", "LineupCrossover", "LineupMutation", "LineupRepair",
           "LineupDuplicateElimination", "LineupImmigrants", "immigrant_count",
           "genome_array", "genomes_of",
           "DEFAULT_OPERATOR_WEIGHTS", "DEFAULT_WARM_RATIO",
           "SKELETON_CROSSOVER_RATE", "EXPLORE_MUTATION_RATE", "HAS_PYMOO",
           # 已停用（2026-12-09 去职业化）：保留导出只为外部 import 兼容，默认链路不调用
           "deshield_genome", "DESHIELD_WEIGHT", "DESHIELD_HIGH_DRAW_WEIGHT",
           "DESHIELD_MAX_SWAP", "is_legal_genome"]
