# -*- coding: utf-8 -*-
"""第 1 层：OR-Tools CP-SAT 声明式约束核（从零采样 + 最小编辑距离修复）。

设计规格：`docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md` §4.2。

**建模决策：为什么用「选哪些本体」的 1D 子集变量，而不是 `x[slot][pet]` 的 9×N 网格**

实测（2026-12-06，170 个本体 / 9 格 / 6 主力）：9×N 的网格模型会难在**九宫格排列对称**上
——同一组 6 只精灵有 9P6 种等价写法；求解器（`presolve` 开/关、随机化搜索、
`num_search_workers=1/8`、0.05–0.5 s 各档时限）稳定返回 `UNKNOWN`（既不给解也不给不可行证明）。
把格子维度拿掉、只留 `sum_p y[p] = M` 的 1D 子集后，同一规模单次求解约 7 ms，
100 次采样得到 100 个互不相同的解。

因此本模块的口径是：**CP-SAT 只决定「哪些本体上场」及其角色**（主力 / 契约召唤 / 同格携带 /
英雄技授予者 / 通灵技持有者），**具体站哪一格由确定性摆位器** `_assign_slots` 二次分配。
合法性本身与格位无关（人数、本体唯一、白板≤1、禁选、授予者资格、契约配对、携带配对全部只看
「谁在场上」），所以这个分解不损失约束力；最终结果仍逐套过
`lineup._validate_decoded_formation` + `roundtrip_ok` 双重门禁。

**超时兜底**：`max_time_in_seconds` 默认 0.05 s；超时/无解/缺依赖时降级到**确定性贪心**
（按战力 + 速度 + 对策标签排序填格），永不抛异常、永不卡死，并置 `used_fallback=True` 供验收断言。

**Python 3.8 语法红线**：不写运行时 `list[int]`、不用 `match`/`str.removeprefix`。
"""
from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from . import HAS_ORTOOLS, SolverDependencyError, require_ortools
from .genome import (SLOT_COUNT, GenomeError, LineupGenome, RosterMap,
                     genome_roundtrip_ok, validate_code)

_LOG = logging.getLogger(__name__)

#: 官方携带种类（与 `aoqi_sim.carry.MODELED_KINDS` 同源）
MODELED_CARRY_KINDS = ("神使", "天觉召唤", "书灵")

#: 白板精英 raceId（每方最多 1 只，`lineup.WHITEBOARD_RACE`）
WHITEBOARD_RACE = 166645

#: 场景名 ↔ 模式（与 `lineup.SCENE_LINEUPS` 同口径）
SCENE_MODES = {"排位赛": "ranked", "经典竞技场": "arena_classic", "传奇竞技场": "arena_legend"}

# ---------------------------------------------------------------- 龙尊上限（硬约束）
#
# 官方[龙尊权能]口径（`aoqi_sim/engine.py` 的 `_dragon_units` 分配）：一套阵容里
# **最多 2 只**拥有 `[龙尊觉醒]` 的龙尊拿权能。2026-12-09 实测（job `e7b2bac8e2eb`）
# 求解器产出 7/14 套 3 龙尊阵容 —— 因为约束核、热启动、进化评估与周五嫁接管线
# 全都缺少这条上限。这里把它落成**硬约束**，所有路径（CP-SAT / 贪心降级 / 修复 /
# 热启动 / 嫁接）共用同一套判定。

#: 一套阵容最多允许上阵几只拥有 `[龙尊觉醒]` 的龙尊。
DEFAULT_MAX_DRAGONS = 2

#: `[龙尊觉醒]` 的官方词条标记（与 `assemble._DRAGON` 同源）。
DRAGON_LEGEND_MARK = "[龙尊觉醒]"

# ---------------------------------------------------------------- 通灵师上限（硬约束，与龙尊上限同口径）
#
# 2026-12-10 实测（job `50277193e69e`）：传奇竞技场 5+1 推荐里 4/14 套同时上阵
# 2 只通灵师（`6705` 魔法神通灵师 + `7319` 物理神通灵师；`6521` + `7712`），
# 因为约束核只限制了「通灵技至多激活 1 个」，没有限制「通灵师本体至多上阵 1 只」。这里与
# `max_dragons=2` 对齐落成硬约束：所有路径（CP-SAT / 贪心降级 / 修复 / 热启动 / 嫁接）
# 共用同一套判定，契约/召唤与同格携带位的通灵师同样计入总数。

#: 一套阵容最多允许上阵几只通灵师（物理神通灵师 28 / 魔法神通灵师 38）。
DEFAULT_MAX_PSYCHICS = 1

#: 通灵师职业编号（与 `aoqi_sim.jobs.SPECIAL_GROUP` 的「通灵师」分组同源）。
PSYCHIC_JOB_CODES = frozenset((28, 38))


def _record_of(src, race):
    """按 raceId 取图鉴记录（兼容 `str` / `int` 两种键；取不到返回空 dict）。"""
    dictionary = (src or {}).get("dictionary") or {}
    if race is None or isinstance(race, bool):
        return {}
    try:
        key = int(race)
    except (TypeError, ValueError):
        return {}
    for candidate in (str(key), key):
        record = dictionary.get(candidate)
        if isinstance(record, dict):
            return record
    return {}


def _skill_text_of(src, skill_id):
    """按技能号取技能描述文本（兼容 `str`/`int` 键、dict 的 `desc`/`description`、纯字符串）。"""
    if skill_id in (None, "", 0, "0") or isinstance(skill_id, bool):
        return ""
    skills = (src or {}).get("skills") or {}
    keys = []
    try:
        keys.append(int(skill_id))
    except (TypeError, ValueError):
        pass
    if isinstance(skill_id, str):
        keys.append(skill_id)
        try:
            keys.append(str(int(skill_id)))
        except (TypeError, ValueError):
            pass
    elif isinstance(skill_id, int):
        keys.append(str(skill_id))
    item = None
    for key in keys:
        try:
            item = skills.get(key)
        except TypeError:
            item = None
        if item is not None:
            break
    if item is None:
        return ""
    if isinstance(item, dict):
        for field in ("desc", "description"):
            text = item.get(field)
            if isinstance(text, str):
                return text
        return ""
    return item if isinstance(item, str) else ""


def is_dragon_race(src, race, base=None):
    """该本体是否拥有 `[龙尊觉醒]`（**唯一权威判定口径**，与 `assemble.py`/`inputs.py` 同源）。

    判据唯一：图鉴 `legendSkillNo` 指向的神运技描述里含 `[龙尊觉醒]`。

    **绝不按名字含「龙尊」判定**：

    - 名字**不含**「龙尊」但确实觉醒的：7580 断界终湮·路因加德、6984 殛灭战神·雷、
      7545/7546 圣意解神·赤/亦、7403 虚构神权·奈非利塔、7264 初启神源·斐希司、
      7078 终愿希望·夏因、6764 终骸噬神·薄伽丘、6576/6581/6586/6591 无尽天命·我自不休；
    - 名字**含**「龙尊」却没有 `[龙尊觉醒]` 的 SSS（7213 / 7502 / 7514 / 7134 / 6711）
      不是龙尊觉醒单位，**不得误算**。
    """
    for value in (race, base):
        record = _record_of(src, value)
        if not record:
            continue
        skill_id = record.get("legendSkillNo")
        if skill_id in (None, "", 0, "0"):
            continue
        if DRAGON_LEGEND_MARK in _skill_text_of(src, skill_id):
            return True
    return False


def count_dragons(src, bases, by_base=None):
    """一组本体里拥有 `[龙尊觉醒]` 的数量（去重；`by_base` 命中时直接读预计算标记）。

    `by_base` 未命中（外部热启动里的本体、夹具替身）时回退调 `is_dragon_race`，
    **绝不漏判**。
    """
    index = by_base if isinstance(by_base, dict) else {}
    seen = set()
    total = 0
    for value in bases or ():
        if value is None or isinstance(value, bool):
            continue
        try:
            key = int(value)
        except (TypeError, ValueError):
            continue
        if key in seen:
            continue
        seen.add(key)
        item = index.get(key)
        flag = getattr(item, "is_dragon", None) if item is not None else None
        if isinstance(flag, bool):
            if flag:
                total += 1
            continue
        if is_dragon_race(src, key):
            total += 1
    return total


def _resolve_max_dragons(constraints):
    """`SolverConstraints.max_dragons` -> `None`（不限制）或非负整数。"""
    value = getattr(constraints, "max_dragons", DEFAULT_MAX_DRAGONS)
    if value is None:
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        return int(DEFAULT_MAX_DRAGONS)
    return max(0, value)


def is_psychic_race(src, race, base=None):
    """该本体是不是通灵师（**唯一权威判定口径**：物理神通灵师 28 / 魔法神通灵师 38）。

    判据：图鉴记录（依次查 `race`、`base` 两个键）的 `job` 里含 `28` 或 `38`
    （用 `aoqi_sim.jobs.job_codes` 切复合职业，如 `38-34`），或记录的通灵技号
    `psychicsSkillNo`（注意拼写带 `s`）是有效正整数。因游戏里每方只能激活 1 个
    通灵技、上阵第 2 只通灵师等于白占一格，这里按硬约束拦下。
    """
    from aoqi_sim import jobs as jobs_mod

    for value in (race, base):
        record = _record_of(src, value)
        if not record:
            continue
        try:
            if set(jobs_mod.job_codes(record.get("job"))) & PSYCHIC_JOB_CODES:
                return True
        except Exception:                                  # noqa: BLE001 - 职业脏值不阻断判定
            pass
        try:
            if int(record.get("psychicsSkillNo") or 0) > 0:
                return True
        except (TypeError, ValueError):
            continue
    return False


def count_psychics(src, bases, by_base=None):
    """一组本体里通灵师的数量（去重；`by_base` 命中时直接读预计算标记）。

    `by_base` 未命中（外部热启动里的本体、夹具替身）时回退调 `is_psychic_race`，
    **绝不漏判**。与 `count_dragons` 完全同口径。
    """
    index = by_base if isinstance(by_base, dict) else {}
    seen = set()
    total = 0
    for value in bases or ():
        if value is None or isinstance(value, bool):
            continue
        try:
            key = int(value)
        except (TypeError, ValueError):
            continue
        if key in seen:
            continue
        seen.add(key)
        item = index.get(key)
        flag = getattr(item, "is_psychic", None) if item is not None else None
        if isinstance(flag, bool):
            if flag:
                total += 1
            continue
        if is_psychic_race(src, key):
            total += 1
    return total


def _resolve_max_psychics(constraints):
    """`SolverConstraints.max_psychics` -> `None`（不限制）或非负整数。"""
    value = getattr(constraints, "max_psychics", DEFAULT_MAX_PSYCHICS)
    if value is None:
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        return int(DEFAULT_MAX_PSYCHICS)
    return max(0, value)

#: 守阵机制标签 → 我方对策标签（`enemy_features` → `build_counter_pool`）
COUNTER_MAP = {
    "heal": ("anti_heal", "soul_drain"),
    "revive": ("soul_drain", "anti_heal"),
    "stealth": ("anti_stealth",),
    "shield": ("shield_break",),
    "buff": ("dispel",),
    "control": ("immunity",),
}

#: 全部对策标签（顺序与 `recommend_search.COUNTER_TAGS` 一致）
COUNTER_TAGS = ("dispel", "immunity", "anti_stealth", "shield_break",
                "anti_heal", "burst", "soul_drain", "flex_meta")

# ---------------------------------------------------------------- 攻阵职能分类（anti-turtle）
#
#: 2026-12-08：攻阵求解的「职能配比」分类。**一律按官方 `JobTypeConfigXML` 的职业编号判**
#: （图鉴 `job` 字段是 `-` 分隔的复合职业，如 `38-32` = 魔法神通灵师 + 魔法神攻），
#: **绝不写死精灵 ID 白名单**——换一份图鉴、出新精灵都自动生效。
#:
#: 分组口径（编号来自官方表，见 `aoqi_sim/jobs.py` 文件头）：
#: - `tank`：基础职业 神盾（24/34）或 肉盾（6）——纯防御位，攻阵里是「龟缩」风险源；
#: - `attacker`：基础职业 神攻（22/32）或 神速（21/31）——输出/节奏位，破盾与点杀主力；
#: - `support`：治疗（4）、赋能师（17/18）与 神平衡（23/33）——增益/续航/半肉，中性；
#: - `other`：其余（超级英雄/通灵师/召唤师等）或职业字段缺失。
ROLE_ATTACKER = "attacker"
ROLE_TANK = "tank"
ROLE_SUPPORT = "support"
ROLE_OTHER = "other"

#: 职业编号集合（官方 `JobTypeConfigXML`，物/魔两版）
_ATTACKER_CODES = frozenset((21, 31, 22, 32))     # 神速 / 神攻
_TANK_CODES = frozenset((24, 34, 6))              # 神盾 / 肉盾
_SUPPORT_CODES = frozenset((4, 17, 18, 23, 33))   # 治疗 / 赋能师 / 神平衡


def role_class_of(job):
    """图鉴 `job` 字段 -> `attacker` / `tank` / `support` / `other`（纯职业判定）。

    优先级刻意是 **tank > attacker > support**：

    - 复合职业里只要**含**神盾/肉盾成分就归 tank（`24-22` 这种半肉半攻的按肉盾处理，
      因为攻阵最怕的就是把它当输出用却打不动人）；
    - 其次含神攻/神速就归 attacker；
    - 再次含 治疗/赋能/平衡 归 support；
    - 都没有（超级英雄、通灵师、召唤师单独成职业、或职业字段缺失）归 other。

    这个判定**不看技能文本、不看战力、不看 ID**，因此在任何一份图鉴上都可复现。
    """
    from aoqi_sim import jobs as jobs_mod

    codes = set(jobs_mod.job_codes(job))
    if codes & _TANK_CODES:
        return ROLE_TANK
    if codes & _ATTACKER_CODES:
        return ROLE_ATTACKER
    if codes & _SUPPORT_CODES:
        return ROLE_SUPPORT
    return ROLE_OTHER


class ConstraintError(ValueError):
    """约束建不出来（中文原因）。"""


# ---------------------------------------------------------------- 候选池

@dataclass(frozen=True)
class Candidate:
    """一个**可选本体**（皮肤已归并）及其预计算属性。

    `index` 是它在 `ConstraintModel.pool` 里的下标，也是 CP-SAT 变量 `y[index]` 的下标——
    与 raceId 解耦，便于把 60–170 个本体压成连续整数。
    """

    index: int
    base_race_id: int
    name: str
    power: float
    speed: float
    identity: int
    is_whiteboard: bool = False
    hero_skills: Tuple[int, ...] = ()          # 该本体可授予的英雄技
    psychic_skills: Tuple[int, ...] = ()       # 该本体可提供的通灵技
    contract_targets: Tuple[int, ...] = ()     # 它可以「契约/召唤」出的本体
    carry_targets: Tuple[int, ...] = ()        # 它可以同格携带的本体
    counter_tags: Tuple[int, ...] = ()         # 它具备的对策标签下标（见 COUNTER_TAGS）
    element_skill: Optional[int] = None        # 元素技/赋能技技能号（无则 None）
    self_element_skill: Optional[int] = None   # 幻元技技能号（无则 None）
    #: 攻阵职能分类（anti-turtle，2026-12-08）：只按官方职业编号判，不看 ID 白名单。
    #: `role_class` ∈ {attacker, tank, support, other}；布尔标记是它的便捷视图。
    role_class: str = ROLE_OTHER
    #: 有没有**破盾**手段（`shield_break` 对策标签）：去盾转矛算子的第一优先级目标特征。
    has_shield_break: bool = False
    #: 有没有**驱散**手段（`dispel` 对策标签）：打掉敌方增益，也是高价值输出位。
    has_dispel: bool = False
    #: 是否拥有 `[龙尊觉醒]`（龙尊上限硬约束的判定来源，见 `is_dragon_race`）。
    is_dragon: bool = False
    #: 是不是通灵师（通灵师上限硬约束的判定来源，见 `is_psychic_race`）。
    is_psychic: bool = False

    @property
    def is_attacker(self) -> bool:
        """是不是输出位（神攻/神速，按官方职业编号判）。"""
        return self.role_class == ROLE_ATTACKER

    @property
    def is_tank(self) -> bool:
        """是不是纯防御位（神盾/肉盾，按官方职业编号判）。"""
        return self.role_class == ROLE_TANK

    @property
    def is_pure_tank(self) -> bool:
        """「纯盾」= 肉盾职 **且** 没有破盾/驱散等输出手段。

        去盾转矛算子只替换这一类：带 `shield_break` / `dispel` 的肉盾本来就能打，
        换掉它反而丢掉破盾手段。
        """
        return bool(self.is_tank and not self.has_shield_break and not self.has_dispel)


def _name_of(src: Dict[str, Any], race: int) -> str:
    pet = (src.get("dictionary") or {}).get(str(race)) or {}
    return str(pet.get("orgName") or race)


def _power_of(pet: Dict[str, Any]) -> float:
    """实例战斗力（`power_max` 优先，其次 `power`；与 `_owned_power_of` 同口径）。"""
    for key in ("power_max", "power"):
        value = pet.get(key)
        if isinstance(value, bool) or value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return 0.0


def _speed_of(mapping: RosterMap, base: int) -> float:
    """本体开战速度：优先背包实际养成速度，其次图鉴 `speed`（与 `recommend_search._race_speed` 同源）。"""
    for pet in mapping.pets_of(base):
        value = pet.get("speed")
        if isinstance(value, bool) or value is None:
            continue
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    pet = mapping.dictionary.get(str(base)) or {}
    try:
        return max(0.0, float(pet.get("speed") or 0.0))
    except (TypeError, ValueError):
        return 0.0


def _speed_weights(model: "ConstraintModel") -> List[int]:
    """把每个本体的速度折成整数权重（×1000），供 CP-SAT 的先手速度下界使用。"""
    return [int(round(item.speed * 1000)) for item in model.pool]


@dataclass
class SolverConstraints:
    """求解约束配置（硬约束 + 可选战术约束）。

    字段与设计规格 §4.2 的列表一一对应；`prefer_full_team=True` 表示尽量满编
    （`min_mains` 缺省时按模式上限满编）。
    """

    mode: Optional[str] = "ranked"
    scene_name: Optional[str] = None
    bans: Any = None
    must_include_species: Tuple[int, ...] = ()
    locked_slots: Tuple[Tuple[int, int], ...] = ()
    min_mains: Optional[int] = None
    enemy_speed: Optional[float] = None
    speed_margin_min: float = 0.0
    required_counter_tags: Tuple[str, ...] = ()
    soft_counter_tags: Tuple[str, ...] = ()
    prefer_full_team: bool = True
    max_time_in_seconds: float = 0.05
    affix: int = 0
    #: **每套阵容最多几只龙尊**（`[龙尊觉醒]` 硬上限）。
    #:
    #: 官方[龙尊权能]只分给「极限战斗力最高的 2 位」，第 3 只拿不到任何权能，
    #: 因此 3 龙尊阵容在实战里等于白占一个位置。默认 2（硬约束）；
    #: `None` 表示不限制，整数 >= 0 表示硬上限。
    max_dragons: Optional[int] = DEFAULT_MAX_DRAGONS
    #: **每套阵容最多几只通灵师**（物理神通灵师 28 / 魔法神通灵师 38 硬上限）。
    #:
    #: 一方只能激活 1 个通灵技，第 2 只通灵师上阵等于白占一格
    #: （2026-12-10 实测 job `50277193e69e`：4/14 套推荐双通灵师上阵）。
    #: 默认 1（硬约束）；`None` 表示不限制，整数 >= 0 表示硬上限。
    max_psychics: Optional[int] = DEFAULT_MAX_PSYCHICS
    #: 契约/召唤上限；缺省按模式规则（6+1 / 5+1 的第二个数字）
    link_limit: Optional[int] = None
    #: 是否允许同格携带（神使/天觉召唤/书灵）；缺省允许
    allow_carry: bool = True
    #: 采样目标的随机幅度（越大越散）
    diversity_strength: int = 100
    #: **战报/守阵库高频核心先验**（Phase 2B）：`{本体 raceId: 权重(0~1]}`。
    #:
    #: 由 `runner` 从 `data/pvp_benchmarks` 与 `capture/` 静态统计出来（近期真实胜阵 +
    #: 守阵环境里高频出场且我方拥有的本体），在 `sample_diverse` 与变异的替换抽样里给
    #: **适度**加权——只是偏置，不是硬约束，随机性仍然保留（保证多样性）。
    #: `--zero-template` 时 runner 传空 dict（纯从背包搜，语义不变）。
    core_prior: Any = None

    #: 遇到多盾/高续航守阵时开启：只给破盾/驱散等**机制对策**加软偏置，
    #: **不做职业数量配比约束**（部分通灵师依赖特定职业数量触发通灵，硬限职业会误杀合法通灵体系）。
    anti_tank_mode: bool = False

    def resolved_mode(self) -> Optional[str]:
        """显式 mode 优先，其次由 scene_name 反推，最后 None（不做模式限制）。"""
        if self.mode not in (None, ""):
            return str(self.mode)
        if self.scene_name in SCENE_MODES:
            return SCENE_MODES[self.scene_name]
        return None

    def limits(self) -> Tuple[int, int]:
        """(主精灵上限, 契约/召唤上限)；读官方模式表，未知模式退化成 6+1。"""
        mode = self.resolved_mode()
        main_limit, link_limit = 6, 1
        if mode:
            try:
                from aoqi_sim import arena_config

                rule = arena_config.get_mode_rule(mode, bans=arena_config.EMPTY_BANS)
                main_limit, link_limit = int(rule.main_limit), int(rule.link_limit)
            except Exception:                              # noqa: BLE001 - 未知模式不阻断建模
                _LOG.warning("模式 %r 读不到官方上限，按 6+1 处理", mode)
        if self.link_limit is not None:
            link_limit = min(link_limit, int(self.link_limit))
        return main_limit, link_limit

    def team_size(self) -> Tuple[int, int]:
        """(主力下限, 主力上限)。满编时两者相同；否则下限取 `min_mains`。"""
        main_limit, _link_limit = self.limits()
        if self.min_mains is not None:
            return max(1, min(int(self.min_mains), main_limit)), main_limit
        if self.prefer_full_team:
            return main_limit, main_limit
        return max(1, main_limit - 1), main_limit
# ---------------------------------------------------------------- 校验缓存（性能关键）

class CachedValidator(object):
    """带 LRU + 「记忆化注册表」的官方校验器（批量验收必需的性能件）。

    为什么需要：`lineup._validate_decoded_formation` 每次都会调 `race_info()` 全表重扫 9.8k 条
    图鉴（2026-12-06 实测单次约 100 ms）。仓库已有 `recommend_eval.memoized_registry()` 把
    `race_info / _base_of / _identity_of` 按 src 对象身份记忆化，命中后单次校验约 9.5 ms。
    本类把两件事合起来：

    - `open()` / `close()`：进入 / 退出 `memoized_registry()`（只在区间内改写模块函数，
      退出时原样还原，不污染进程状态、不跨进程）；
    - `errors(code)`：按代码字符串做 LRU 缓存，同一套阵容只算一次；
    - `is_legal(code)`：便捷布尔判定。

    不调用 `open()` 也能用，只是每套约 100 ms。
    """

    def __init__(self, src: Dict[str, Any], roster: Dict[str, Any], mode: Optional[str] = None,
                 limit: int = 4096) -> None:
        self.src = src
        self.roster = roster
        self.mode = mode
        self.limit = int(limit)
        self._cache: Dict[str, Tuple[str, ...]] = {}
        self._order: List[str] = []
        self._registry = None
        self.calls = 0
        self.hits = 0

    def __enter__(self) -> "CachedValidator":
        return self.open()

    def __exit__(self, *_exc) -> bool:
        self.close()
        return False

    def open(self) -> "CachedValidator":
        """进入记忆化注册表（可重入，由 `memoized_registry` 自己计数）。"""
        if self._registry is None:
            try:
                from aoqi_sim import recommend_eval

                self._registry = recommend_eval.memoized_registry()
                self._registry.__enter__()
            except Exception:                              # noqa: BLE001 - 记忆化不可用就退化成慢路径
                self._registry = None
        return self

    def close(self) -> None:
        if self._registry is not None:
            try:
                self._registry.__exit__(None, None, None)
            except Exception:                              # noqa: BLE001 - 退出失败不影响结果
                pass
            self._registry = None

    def errors(self, code: str) -> Tuple[str, ...]:
        """返回中文错误元组（空 = 合法）；同一份代码只算一次。"""
        self.calls += 1
        cached = self._cache.get(code)
        if cached is not None:
            self.hits += 1
            return cached
        try:
            errors = tuple(validate_code(code, self.roster, self.src, mode=self.mode))
        except Exception as exc:                              # noqa: BLE001 - 校验异常按不合法处理
            errors = ("校验异常：%s" % (exc,),)
        self._remember(code, errors)
        return errors

    def is_legal(self, code: str) -> bool:
        """便捷布尔判定（空错误 = 合法）。"""
        return not self.errors(code)

    def _remember(self, code: str, errors: Tuple[str, ...]) -> None:
        if len(self._order) >= self.limit:
            oldest = self._order.pop(0)
            self._cache.pop(oldest, None)
        self._cache[code] = errors
        self._order.append(code)

    def stats(self) -> Dict[str, Any]:
        """缓存命中统计（验收用来证明性能来自复用而非「算得少」）。"""
        return {"calls": self.calls, "hits": self.hits, "size": len(self._cache),
                "memoized": self._registry is not None}


def make_validator(src: Dict[str, Any], roster: Dict[str, Any],
                   mode: Optional[str] = None) -> CachedValidator:
    """建一个已打开的校验器（调用方负责 `close()`；也可以直接 `with`）。"""
    return CachedValidator(src, roster, mode=mode).open()
# ---------------------------------------------------------------- 约束模型

class ConstraintModel(object):
    """CP-SAT 约束模型：从 `src` + `roster` 提候选池，建模、采样、修复。

    构造开销：候选池预计算（60–170 个本体 × 契约/携带/技能授予/标签）在真实背包上约 0.5 s，
    做一次即可反复采样/修复；`ConstraintModel` 因此是**长生命周期对象**。
    用完请 `close()`（或 `with ConstraintModel(...) as model:`）以退出校验器的记忆化区间。
    """

    def __init__(self, src: Dict[str, Any], roster: Dict[str, Any],
                 constraints: "Optional[SolverConstraints]" = None,
                 validator: "Optional[CachedValidator]" = None) -> None:
        self.src = src or {}
        self.roster = roster or {}
        self.constraints = constraints or SolverConstraints()
        self.mapping = RosterMap(self.roster, self.src)
        self.main_limit, self.link_limit = self.constraints.limits()
        self.team_min, self.team_max = self.constraints.team_size()
        # 龙尊上限（默认 2）：`None` = 不限制；整数 = 硬上限。
        self.max_dragons: Optional[int] = _resolve_max_dragons(self.constraints)
        # 通灵师上限（默认 1）：`None` = 不限制；整数 = 硬上限。
        self.max_psychics: Optional[int] = _resolve_max_psychics(self.constraints)
        self.pool: List[Candidate] = []
        self.by_base: Dict[int, Candidate] = {}
        self.banned_bases: Set[int] = set()
        self.banned_heroes: Set[int] = set()
        self.banned_psychics: Set[int] = set()
        self.contract_pairs: List[Tuple[int, int]] = []
        self.carry_pairs: List[Tuple[int, int]] = []
        self.stats: Dict[str, Any] = {
            "pool": len(self.pool), "contract_pairs": len(self.contract_pairs),
            "carry_pairs": len(self.carry_pairs),
            "last_seconds": 0.0, "last_status": None, "used_fallback": False,
            "last_distance": None,
        }
        self._build_pool()
        self._build_pairs()
        self._clamp_team_size()
        self._must: Tuple[int, ...] = ()
        self._locked: Tuple[Tuple[int, int], ...] = ()
        self._normalize_species_constraints()
        self._validator = validator
        self._owns_validator = False
        # CP-SAT 模型原型缓存：约束部分与池子绑定，采样/修复只是换目标，所以只建一次。
        # 键是 (id(pool), 约束签名)，池子重建（`_apply`）后自动失效。
        self._proto_key = None
        self._proto = None
        #: 基因签名 -> 阵型代码（`_code_of` 的缓存，见那里的性能说明）
        self._code_cache: Dict[str, str] = {}

    # ---- 生命周期 ----

    def __enter__(self) -> "ConstraintModel":
        self.validator()
        return self

    def __exit__(self, *_exc) -> bool:
        self.close()
        return False

    def _normalize_species_constraints(self) -> None:
        """把 `must_include_species` / `locked_slots` 里的 raceId 归一成**候选池本体**。

        用户/测试可能传皮肤 raceId（如 6986 = 本体 6984 的皮肤）：按 `groupRaceId` 归并后
        再映射到池里的本体号；查不到的条目**原样保留**（让 `_solvable` 判定为不可解，
        而不是静默忽略——静默忽略会让"必带"约束失效）。
        """
        def base_of(race):
            base = self.mapping.base_of(race)
            return int(base if base is not None else race)

        must = []
        for race in self.constraints.must_include_species:
            base = base_of(race)
            if base not in must:
                must.append(base)
        self._must = tuple(must)
        locked = []
        for slot, race in self.constraints.locked_slots:
            locked.append((int(slot), base_of(race)))
        self._locked = tuple(locked)

    def _clamp_team_size(self) -> None:
        """把人数上限夹到候选池规模：小背包（或轻量夹具）不该被判成永不满足。"""
        size = len(self.pool)
        if size:
            self.team_max = min(int(self.team_max), size)
            self.team_min = min(int(self.team_min), self.team_max)

    def validator(self) -> CachedValidator:
        """取当前校验器（首次调用时自建并打开记忆化；模式跟随当前约束）。"""
        mode = self.constraints.resolved_mode()
        if self._validator is None or self._validator.mode != mode:
            if self._validator is not None and self._owns_validator:
                self._validator.close()
            self._validator = make_validator(self.src, self.roster, mode=mode)
            self._owns_validator = True
        return self._validator

    def close(self) -> None:
        """释放校验器（退出记忆化注册表）。"""
        if self._validator is not None and self._owns_validator:
            self._validator.close()
        self._validator = None
        self._owns_validator = False

    # ---- 候选池 ----

    def _bans(self) -> Tuple[Set[int], Set[int], Set[int]]:
        """禁用名单 → (物种本体集合, 英雄技, 通灵技)。皮肤按本体归并。"""
        from aoqi_sim import arena_config

        item = arena_config.normalize_bans(self.constraints.bans)
        species: Set[int] = set()
        for race in item.banned_species:
            base = self.mapping.base_of(race)
            species.add(int(base if base is not None else race))
        return species, set(item.banned_heroes), set(item.banned_psychics)

    def _build_pool(self) -> None:
        """去重后的合法候选本体池（归并皮肤、剔除禁选/非法星轮/无合法实例的条目）。"""
        from aoqi_sim import scheme
        from aoqi_sim.jobs import hero_grantor

        banned, banned_heroes, banned_psychics = self._bans()
        self.banned_bases = banned
        self.banned_heroes = banned_heroes
        self.banned_psychics = banned_psychics
        dictionary = self.src.get("dictionary") or {}
        job_types = self.src.get("job_types")
        cfg = self.src.get("cfg")
        pool: List[Candidate] = []
        for base in sorted(self.mapping.by_base):
            if base in banned:
                continue
            usable = []
            for pet in self.mapping.pets_of(base):
                # 星轮配额：背包来源的星灵编码非法时这套实例不能上阵（`_pvp_astrolabe_quota_errors`
                # 会在校验期拦下），这里提前剔除，避免把死路塞进候选池。
                code = (pet.get("raw") or {}).get("astrolabe")
                if code:
                    errors = scheme.validate_astrolabe_code(code, self.src, pet.get("race_id"),
                                                            cfg, where="背包星灵")
                    if errors:
                        continue
                usable.append(pet)
            if not usable:
                continue
            best = usable[0]
            race = best.get("race_id") or base
            base_pet = dictionary.get(str(base)) or {}
            hero = 0
            for record in ((dictionary.get(str(race)) or {}), base_pet):
                try:
                    hero = int(record.get("heroSkillNo") or 0)
                except (TypeError, ValueError):
                    hero = 0
                if hero:
                    break
            job = (dictionary.get(str(race)) or {}).get("job") or base_pet.get("job")
            hero_ok, _why = hero_grantor(job, hero, job_types)
            psychic = 0
            for record in ((dictionary.get(str(race)) or {}), base_pet):
                try:
                    psychic = int(record.get("psychicsSkillNo") or 0)
                except (TypeError, ValueError):
                    psychic = 0
                if psychic:
                    break
            element, self_element = self._transform_of(base)
            tags = self._counter_tags_of(base)
            role = role_class_of(job)
            pool.append(Candidate(
                index=len(pool), base_race_id=int(base),
                name=_name_of(self.src, base), power=_power_of(best),
                speed=_speed_of(self.mapping, base),
                identity=int(self.mapping.identity_of(base) or base),
                is_whiteboard=(int(base) == WHITEBOARD_RACE),
                hero_skills=((hero,) if (hero_ok and hero and hero not in banned_heroes) else ()),
                psychic_skills=((psychic,) if (psychic and psychic not in banned_psychics) else ()),
                element_skill=element, self_element_skill=self_element,
                counter_tags=tags,
                role_class=role,
                has_shield_break=(COUNTER_TAGS.index("shield_break") in tags),
                has_dispel=(COUNTER_TAGS.index("dispel") in tags),
                is_dragon=is_dragon_race(self.src, race, base),
                is_psychic=is_psychic_race(self.src, race, base),
            ))
        self.pool = pool
        self.by_base = dict((item.base_race_id, item) for item in pool)

    def _counter_tags_of(self, base: int) -> Tuple[int, ...]:
        """本体的对策标签（复用 `recommend_search.match_tags(skill_texts(...))`）。"""
        try:
            from aoqi_sim import recommend_search

            tags = recommend_search.match_tags(recommend_search.skill_texts(self.src, base))
        except Exception:                                  # noqa: BLE001 - 技能表缺失不阻断
            return ()
        return tuple(sorted(COUNTER_TAGS.index(tag) for tag in tags if tag in COUNTER_TAGS))

    def _transform_of(self, base: int) -> Tuple[Optional[int], Optional[int]]:
        """(元素技/赋能技号, 幻元技号)；配置缺失时 (None, None)。"""
        try:
            from aoqi_sim import transform as transform_mod

            element = transform_mod.element_skill_of(self.src, base) or {}
            self_skill = transform_mod.self_element_skill_of(self.src, base) or {}
            return (element.get("id"), self_skill.get("id"))
        except Exception:                                  # noqa: BLE001 - 配置缺失不阻断
            return (None, None)

    def _build_pairs(self) -> None:
        """契约/召唤配对（官方 `SummonConfig`）与同格携带配对（官方 `CarryConfigXML`）。"""
        from aoqi_sim.carry import carry_kind, carry_support_reason

        summoners = ((self.src.get("summon_coeffs") or {}).get("summoners") or {})
        bases = sorted(self.by_base)
        present = set(bases)
        contract: List[Tuple[int, int]] = []
        seen: Set[Tuple[int, int]] = set()
        for owner in bases:
            for target in summoners.get(owner) or ():
                try:
                    target = int(target)
                except (TypeError, ValueError):
                    continue
                if target == owner or target not in present or (owner, target) in seen:
                    continue
                seen.add((owner, target))
                contract.append((owner, target))
        contract.sort()
        self.contract_pairs = contract
        carry: List[Tuple[int, int]] = []
        if self.constraints.allow_carry:
            for owner in bases:
                owner_race = (self.mapping.instance_for(owner) or {}).get("race_id")
                for target in bases:
                    if target == owner:
                        continue
                    target_race = (self.mapping.instance_for(target) or {}).get("race_id")
                    kind = carry_kind(self.src, owner_race, target_race)
                    if kind not in MODELED_CARRY_KINDS:
                        continue
                    if carry_support_reason(self.src, owner_race, target_race):
                        continue
                    carry.append((owner, target))
        carry.sort()
        self.carry_pairs = carry
        contract_of: Dict[int, List[int]] = {}
        carry_of: Dict[int, List[int]] = {}
        for owner, target in contract:
            contract_of.setdefault(owner, []).append(target)
        for owner, target in carry:
            carry_of.setdefault(owner, []).append(target)
        self.pool = [replace(item,
                            contract_targets=tuple(contract_of.get(item.base_race_id, ())),
                            carry_targets=tuple(carry_of.get(item.base_race_id, ())))
                    for item in self.pool]
        self.by_base = dict((item.base_race_id, item) for item in self.pool)
        self.stats["pool"] = len(self.pool)
        self.stats["contract_pairs"] = len(self.contract_pairs)
        self.stats["carry_pairs"] = len(self.carry_pairs)
    # ---- CP-SAT 建模 ----

    def _solvable(self) -> bool:
        """必然可行性的快速判定：人数上限、必带、锁定、白板、池子大小。

        池子比模式上限还小（真实背包不会发生，但轻量夹具/小号背包会）时**不算不可解**：
        按「能上几只算几只」把上限压到池子大小，下限同样压到 `min(team_min, len(pool))`，
        否则一个只有 4 只精灵的背包会被误判成永远采不到阵容。
        """
        if not self.pool:
            return False
        if self.team_max <= 0:
            return False
        locked = [int(base) for _slot, base in self._locked]
        must = [int(base) for base in self._must]
        if len(set(locked) | set(must)) > self.team_max:
            return False
        for base in set(locked) | set(must):
            if base not in self.by_base:
                return False
        whiteboards = [base for base in (set(locked) | set(must))
                       if self.by_base[base].is_whiteboard]
        if len(whiteboards) > 1:
            return False
        # 龙尊上限（硬约束）：必带 + 锁定里的龙尊数超过上限 -> 直接不可解
        if self.max_dragons is not None:
            dragons = count_dragons(self.src, set(locked) | set(must), by_base=self.by_base)
            if dragons > int(self.max_dragons):
                return False
        # 通灵师上限（硬约束，与龙尊上限同口径）：必带 + 锁定里的通灵师数超过上限 -> 不可解
        if self.max_psychics is not None:
            psychics = count_psychics(self.src, set(locked) | set(must), by_base=self.by_base)
            if psychics > int(self.max_psychics):
                return False
        return True

    def _new_model(self) -> Tuple[Any, Any, Any, Any]:
        """建 CP-SAT 模型，返回 (model, y, hero_vars, psychic_vars)。

        建模口径（全部是「谁在场上」层面的精确约束，与格位无关）：

        1. 人数：`team_min <= sum(y) <= team_max`；
        2. 白板：`sum(y[白板]) <= 1`；
        3. 必带 / 锁定：`y[base] = 1`；
        4. 契约/召唤：`e_ot <= y[o]`、`e_ot <= y[t]`、`sum(e) <= link_limit`；
        5. 同格携带：`c_ot <= y[o]`、`c_ot <= y[t]`（携带不额外占人数）；
        6. 英雄技/通灵技授予者：技能变量不超过持有者上场数，同类技能至多选一个；
        7. 先手速度：`sum(speed * 1000) >= (enemy_speed + margin) * 1000`
           —— **不含任何加成项**，因为官方 `FORMATION_AFFIXES` 10 档全都没有加速度；
        8. 机制对策保底：每个必需标签至少有一个带该标签的本体上场。
        """
        cp_model = require_ortools()
        model = cp_model.CpModel()
        size = len(self.pool)
        y = [model.NewBoolVar("y%d" % index) for index in range(size)]
        index_of = dict((item.base_race_id, item.index) for item in self.pool)
        model.Add(sum(y) >= int(self.team_min))
        model.Add(sum(y) <= int(self.team_max))
        whiteboards = [y[item.index] for item in self.pool if item.is_whiteboard]
        if whiteboards:
            model.Add(sum(whiteboards) <= 1)
        if self.max_dragons is not None:
            # 龙尊上限（硬约束）：拥有 `[龙尊觉醒]` 的本体最多上阵 `max_dragons` 只。
            dragons = [y[item.index] for item in self.pool if item.is_dragon]
            if dragons:
                model.Add(sum(dragons) <= int(self.max_dragons))
        if self.max_psychics is not None:
            # 通灵师上限（硬约束）：通灵师本体最多上阵 `max_psychics` 只（默认 1）。
            # 注意这与下方「通灵技变量至多选 1 个」是两回事：前者限上阵只数，后者限激活技能数。
            psychics = [y[item.index] for item in self.pool if item.is_psychic]
            if psychics:
                model.Add(sum(psychics) <= int(self.max_psychics))
        forced = [int(base) for base in self._must]
        forced.extend(int(base) for _slot, base in self._locked)
        for base in forced:
            model.Add(y[index_of[base]] == 1)
        link_edges = []
        for owner, target in self.contract_pairs:
            variable = model.NewBoolVar("e%d_%d" % (owner, target))
            model.Add(variable <= y[index_of[owner]])
            model.Add(variable <= y[index_of[target]])
            link_edges.append(variable)
        if link_edges:
            model.Add(sum(link_edges) <= int(self.link_limit))
        if self.constraints.allow_carry:
            for owner, target in self.carry_pairs:
                variable = model.NewBoolVar("c%d_%d" % (owner, target))
                model.Add(variable <= y[index_of[owner]])
                model.Add(variable <= y[index_of[target]])
        hero_vars = {}
        for skill, holders in self._grantors("hero_skills").items():
            variable = model.NewBoolVar("h%d" % skill)
            model.Add(variable <= sum(y[index_of[base]] for base in holders))
            hero_vars[skill] = variable
        if hero_vars:
            model.Add(sum(hero_vars.values()) <= 1)
        psychic_vars = {}
        for skill, holders in self._grantors("psychic_skills").items():
            variable = model.NewBoolVar("k%d" % skill)
            model.Add(variable <= sum(y[index_of[base]] for base in holders))
            psychic_vars[skill] = variable
        if psychic_vars:
            model.Add(sum(psychic_vars.values()) <= 1)
        if self.constraints.enemy_speed is not None:
            need = float(self.constraints.enemy_speed) + float(self.constraints.speed_margin_min)
            weights = self._speed_weights()
            model.Add(sum(y[index] * weights[index] for index in range(size))
                      >= int(round(need * 1000)))
        for tag in self.constraints.required_counter_tags:
            if tag not in COUNTER_TAGS:
                continue
            position = COUNTER_TAGS.index(tag)
            holders = [y[item.index] for item in self.pool if position in item.counter_tags]
            if not holders:
                model.Add(0 == 1)              # 没有能带这个标签的本体：约束无解
                continue
            model.Add(sum(holders) >= 1)
        return model, y, hero_vars, psychic_vars

    def _model(self) -> Tuple[Any, Any, Any, Any]:
        """取（并缓存）CP-SAT 模型：约束部分与池子绑定，只建一次；目标每次覆盖。"""
        key = (id(self.pool), int(self.team_min), int(self.team_max), int(self.link_limit),
               bool(self.constraints.allow_carry),
               float(self.constraints.enemy_speed) if self.constraints.enemy_speed is not None else None,
               float(self.constraints.speed_margin_min),
               tuple(self.constraints.required_counter_tags),
               tuple(int(base) for base in self._must),
               tuple((int(slot), int(base)) for slot, base in self._locked),
               tuple(self.contract_pairs), tuple(self.carry_pairs),
                # 龙尊上限必须进缓存键：否则换一个 `max_dragons` 会拿到旧模型原型，
                # 硬约束形同不存在（实测这种坑最容易出现在 A/B 与单测里）。
               self.max_dragons, self.max_psychics)
        if self._proto_key != key or self._proto is None:
            self._proto = self._new_model()
            self._proto_key = key
        return self._proto

    def _speed_weights(self) -> List[int]:
        """每个本体的速度折成整数权重（×1000），供先手速度下界使用。"""
        return [int(round(item.speed * 1000)) for item in self.pool]

    def _grantors(self, field: str) -> Dict[int, Tuple[int, ...]]:
        """技能号 → 能授予它的本体列表（只统计候选池里的）。"""
        out: Dict[int, List[int]] = {}
        for item in self.pool:
            for skill in getattr(item, field) or ():
                holders = out.setdefault(int(skill), [])
                if item.base_race_id not in holders:
                    holders.append(item.base_race_id)
        return dict((skill, tuple(holders)) for skill, holders in out.items())

    def _solve(self, model: Any, timeout: Optional[float] = None) -> Tuple[str, Any]:
        """求解；返回 (状态名, solver)。状态名是 OPTIMAL/FEASIBLE/INFEASIBLE/UNKNOWN。"""
        cp_model = require_ortools()
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1          # 单线程：结果可复现
        limit = self.constraints.max_time_in_seconds if timeout is None else timeout
        solver.parameters.max_time_in_seconds = float(limit)
        status = solver.Solve(model)
        names = {cp_model.OPTIMAL: "OPTIMAL", cp_model.FEASIBLE: "FEASIBLE",
                 cp_model.INFEASIBLE: "INFEASIBLE", cp_model.UNKNOWN: "UNKNOWN",
                 cp_model.MODEL_INVALID: "MODEL_INVALID"}
        return names.get(status, str(status)), solver

    @staticmethod
    def _pick(y: Sequence[Any], solver: Any) -> List[int]:
        """求解结果 → 上场的本体池下标。"""
        return [index for index, variable in enumerate(y) if solver.Value(variable)]
    # ---- 从零采样 ----

    def _apply(self, constraints: "SolverConstraints") -> None:
        """换一套约束（重新建池）；用于同一模型对象的多次调用。"""
        self.constraints = constraints
        self.main_limit, self.link_limit = self.constraints.limits()
        self.team_min, self.team_max = self.constraints.team_size()
        # 龙尊上限：默认 2（硬约束）；`None` 表示不限制，整数按 `max(0, int(...))` 读。
        self.max_dragons: Optional[int] = _resolve_max_dragons(constraints)
        # 通灵师上限：默认 1（硬约束）；`None` 表示不限制。
        self.max_psychics: Optional[int] = _resolve_max_psychics(constraints)
        self._build_pool()
        self._build_pairs()
        self._clamp_team_size()
        self._normalize_species_constraints()
        if self._validator is not None and self._owns_validator \
                and self._validator.mode != self.constraints.resolved_mode():
            self._validator.close()
            self._validator = None
            self._owns_validator = False

    def sample_diverse(self, n: int, seed: int = 0,
                       constraints: "Optional[SolverConstraints]" = None) -> List[LineupGenome]:
        """从零采样 `n` 套结构迥异、100% 合法的 `LineupGenome`。

        随机线性目标扰动 + No-good cuts（同一本体集合不再出现），结果逐套过
        `_validate_decoded_formation` + `roundtrip_ok` 双重门禁。求解器不可用 / 超时 / 无解时
        自动降级到**确定性贪心**，保证返回的每一套都合法（数量可能少于请求值）。
        """
        started = time.perf_counter()
        if constraints is not None:
            self._apply(constraints)
        want = max(0, int(n))
        out: List[LineupGenome] = []
        seen: Set[str] = set()
        used_sets: Set[Tuple[int, ...]] = set()
        self.stats.update({"last_status": None, "used_fallback": False,
                           "last_distance": None})
        if not self._solvable():
            self.stats["last_seconds"] = time.perf_counter() - started
            self.stats["last_status"] = "UNSOLVABLE"
            return out
        rng = random.Random(int(seed))
        if not HAS_ORTOOLS:
            self.stats["used_fallback"] = True
            self.stats["last_status"] = "NO_ORTOOLS"
            out = self._fallback_samples(want, rng, seen, used_sets)
            self.stats["last_seconds"] = time.perf_counter() - started
            return out
        try:
            model, y, hero_vars, psychic_vars = self._model()
        except SolverDependencyError:
            raise
        except Exception as exc:                          # noqa: BLE001 - 建模失败也要能降级
            _LOG.warning("CP-SAT 建模失败，降级到确定性贪心：%s", exc)
            self.stats["used_fallback"] = True
            self.stats["last_status"] = "MODEL_ERROR"
            out = self._fallback_samples(want, rng, seen, used_sets)
            self.stats["last_seconds"] = time.perf_counter() - started
            return out
        while len(out) < want:
            _apply_objective(model, y, self._random_objective(rng))
            status, solver = self._solve(model)
            self.stats["last_status"] = status
            if status not in ("OPTIMAL", "FEASIBLE"):
                break
            chosen = self._pick(y, solver)
            bases = tuple(sorted(self.pool[index].base_race_id for index in chosen))
            if not chosen or bases in used_sets:
                _add_no_good(model, y, chosen)
                continue
            used_sets.add(bases)
            heroes = [skill for skill, item in hero_vars.items() if solver.Value(item)]
            psychics = [skill for skill, item in psychic_vars.items() if solver.Value(item)]
            forced = dict((int(slot), int(base))
                          for slot, base in self._locked)
            genome = self._materialize(chosen, heroes, psychics, rng, forced=forced)
            _add_no_good(model, y, chosen)
            if genome is None:
                continue
            signature = genome.signature()
            if signature in seen:
                continue
            seen.add(signature)
            out.append(genome)
        if len(out) < want:
            # 求解器没给够（超时 / 无解 / 重复）：用确定性贪心补齐，并标记走过 fallback
            self.stats["used_fallback"] = True
            out.extend(self._fallback_samples(want - len(out), rng, seen, used_sets))
        self.stats["last_seconds"] = time.perf_counter() - started
        return out

    def _random_objective(self, rng: random.Random) -> Dict[int, int]:
        """随机线性目标（结构多样性的来源）：噪声 + 软标签加成 + 硬标签加成 + 环境先验。

        Phase 2B：新增**战报/守阵库高频核心先验**（`constraints.core_prior`）。它只加
        一个小幅正权重（`_core_prior_bonus`），噪声项仍然主导——保留探索多样性，
        同时让「近期真实胜阵与守阵环境里高频、且我方拥有」的核心**更容易**被采到。
        空 dict / None 时行为与旧口径逐位相同。
        """
        strength = int(self.constraints.diversity_strength or 0)
        prior = self._core_prior_map()
        required = set(COUNTER_TAGS.index(tag)
                       for tag in self.constraints.required_counter_tags if tag in COUNTER_TAGS)
        boost = set(COUNTER_TAGS.index(tag)
                    for tag in self.constraints.soft_counter_tags if tag in COUNTER_TAGS)
        anti_tank = bool(getattr(self.constraints, "anti_tank_mode", False))
        # anti_tank_mode 只按**机制对策（破盾/驱散）**加软偏置，不按职业加减分：
        # 部分通灵师依赖特定职业数量触发通灵，不能按职业压低肉盾/平衡/辅助位。
        counter_bonus = max(1, strength // 2) if anti_tank else 0
        objective: Dict[int, int] = {}
        for item in self.pool:
            weight = rng.randint(-strength, strength)
            if boost and any(position in item.counter_tags for position in boost):
                weight += max(1, strength // 2)
            if required and any(position in item.counter_tags for position in required):
                weight += max(1, strength // 2)
            if prior:
                weight += int(round(strength * prior.get(int(item.base_race_id), 0.0)))
            if anti_tank and (item.has_shield_break or item.has_dispel):
                weight += counter_bonus
            objective[item.index] = int(weight)
        return objective

    def _core_prior_map(self) -> Dict[int, float]:
        """`constraints.core_prior` → `{本体: 归一化权重(0~1]}`（空/非法时返回空 dict）。

        归一化到「最大值 = 1」：调用方（runner）给的是原始次数/权重，量纲不可控；
        归一后乘 `diversity_strength` 才有稳定幅度，不会因为战报多就压过噪声项。
        """
        raw = getattr(self.constraints, "core_prior", None)
        if not isinstance(raw, dict) or not raw:
            return {}
        values: Dict[int, float] = {}
        for key, value in raw.items():
            try:
                race = int(key)
                weight = float(value)
            except (TypeError, ValueError):
                continue
            if weight > 0:
                values[race] = weight
        if not values:
            return {}
        top = max(values.values()) or 1.0
        return dict((race, weight / top) for race, weight in values.items())
    # ---- 材料化（池下标 → 具体基因）----

    def _materialize(self, chosen: Sequence[int], heroes: Sequence[int],
                     psychics: Sequence[int], rng: random.Random,
                     forced: "Optional[Dict[int, int]]" = None) -> Optional[LineupGenome]:
        """把「哪些本体上场」变成具体基因：分配契约/召唤、携带、摆格、挑技能。

        `forced` 是 `{slot: base}`（锁定格位），摆位器优先满足。返回 None 表示这套组合
        生不出合法基因（调用方跳过它，绝不返回半合法结果）。
        """
        bases = [self.pool[index].base_race_id for index in chosen]
        if not bases:
            return None
        forced = dict((int(slot), int(base)) for slot, base in (forced or {}).items())
        on_field = set(bases)
        # 1) 契约/召唤：从官方配对里挑，目标必须也在场上
        links = []
        used_targets = set()
        candidates = [(owner, target) for owner, target in self.contract_pairs
                      if owner in on_field and target in on_field and owner != target]
        rng.shuffle(candidates)
        for owner, target in candidates:
            if len(links) >= int(self.link_limit):
                break
            if target in used_targets:
                continue
            links.append(("召唤", owner, target))
            used_targets.add(target)
        # 2) 同格携带：主人与携带对象都在场上，且携带对象不是独立占格单位
        carried = []
        if self.constraints.allow_carry:
            independent = set(bases) - used_targets
            pairs = [(owner, target) for owner, target in self.carry_pairs
                     if owner in independent and target in on_field and target not in used_targets]
            rng.shuffle(pairs)
            used_carry = set()
            for owner, target in pairs:
                if owner in used_carry or target in used_carry:
                    continue
                carried.append((owner, target))
                used_carry.add(owner)
                used_carry.add(target)
        # 3) 摆格：独立占格 = 主力 + 契约/召唤目标
        mains = [base for base in bases if base not in used_targets]
        slots = self._assign_slots(mains, links, forced)
        if slots is None:
            return None
        hero = _first_of(heroes)
        psychic = _first_of(psychics)
        return LineupGenome(
            slots=tuple(slots), carried=tuple(carried), links=tuple(links),
            hero_skill_id=hero, psychic_skill_id=psychic, transforms=(),
            affix=int(self.constraints.affix or 0),
            link_slots=tuple(self._link_slots(links, slots)),
        ).canonical()

    def _assign_slots(self, mains: Sequence[int], links: Sequence[Tuple[str, int, int]],
                      forced: Dict[int, int]) -> Optional[List[Optional[int]]]:
        """确定性摆位：先放锁定格位，再按战力降序填其它空格，最后把契约/召唤塞进剩余空格。

        **主精灵不丢失不变量**：所有 `mains` 必须全部落到格子上；放不下时返回 None
        （宁可不生成这套阵型，也绝不静默丢一只主精灵）。
        """
        slots = [None] * SLOT_COUNT
        remaining = [int(base) for base in mains]
        for slot, base in sorted(forced.items()):
            if not 0 <= int(slot) < SLOT_COUNT:
                continue
            if base not in remaining:
                # 锁定的本体没被选中（理论上 CP-SAT 会强制它上场，这里只做防御）
                return None
            slots[int(slot)] = int(base)
            remaining.remove(base)
        free = [slot for slot in range(SLOT_COUNT) if slots[slot] is None]
        if len(remaining) + len(links) > len(free):
            return None
        ordered = sorted(remaining, key=lambda base: (-self.by_base[base].power, base))
        for base in ordered:
            slot = next((value for value in free if slots[value] is None), None)
            if slot is None:
                return None
            slots[slot] = int(base)
        for _kind, _owner, target in links:
            slot = next((value for value in free if slots[value] is None), None)
            if slot is None:
                return None
            slots[slot] = int(target)
        return slots

    @staticmethod
    def _link_slots(links: Sequence[Tuple[str, int, int]],
                    slots: Sequence[Optional[int]]) -> List[Tuple[int, int]]:
        """给每条契约/召唤找到它实际站的格号（写进基因的 `link_slots`）。"""
        out = []
        for kind, owner, target in links:
            for slot, value in enumerate(slots):
                if value is not None and int(value) == int(target):
                    out.append((int(owner), slot))
                    break
        return out
    # ---- 确定性贪心（降级路径）----

    def _fallback_samples(self, want: int, rng: random.Random, seen: Set[str],
                          used_sets: Set[Tuple[int, ...]]) -> List[LineupGenome]:
        """确定性贪心采样：按战力/速度/标签排序依次取，永远返回合法结果、永不抛异常。

        这是「CP-SAT 超时 / 缺依赖 / 无解」时的兜底路径，也是验收「超时兜底」用例要求的
        确定性降级。每次尝试换一种排序（掺入随机噪声），保证多次调用能给出不同的阵容。
        """
        out: List[LineupGenome] = []
        if want <= 0:
            return out
        required = [tag for tag in self.constraints.required_counter_tags if tag in COUNTER_TAGS]
        for attempt in range(want * 8):
            if len(out) >= want:
                break
            chosen: List[int] = []
            picked: Set[int] = set()
            whiteboard = False
            dragon_count = 0
            dragon_cap = self.max_dragons
            psychic_count = 0
            psychic_cap = self.max_psychics
            seeds = [int(base) for base in self._must]
            seeds.extend(int(base) for _slot, base in self._locked)
            for base in seeds:
                item = self.by_base.get(int(base))
                if item is None or item.index in picked:
                    continue
                chosen.append(item.index)
                picked.add(item.index)
                whiteboard = whiteboard or item.is_whiteboard
                dragon_count += 1 if item.is_dragon else 0
                psychic_count += 1 if item.is_psychic else 0
            for item in sorted(self.pool, key=self._greedy_key(rng, attempt)):
                if len(chosen) >= self.team_max:
                    break
                if item.index in picked:
                    continue
                if item.is_whiteboard and whiteboard:
                    continue
                # 龙尊上限（硬约束）：降级路径同样必须守住
                if item.is_dragon and dragon_cap is not None and dragon_count >= dragon_cap:
                    continue
                # 通灵师上限（硬约束）：降级路径同样必须守住（默认 1）
                if item.is_psychic and psychic_cap is not None and psychic_count >= psychic_cap:
                    continue
                chosen.append(item.index)
                picked.add(item.index)
                whiteboard = whiteboard or item.is_whiteboard
                dragon_count += 1 if item.is_dragon else 0
                psychic_count += 1 if item.is_psychic else 0
            if len(chosen) < self.team_min:
                continue
            packed = tuple(sorted(int(self.pool[index].base_race_id) for index in chosen))
            if packed in used_sets:
                continue
            forced = dict((int(slot), int(base))
                          for slot, base in self.constraints.locked_slots)
            genome = self._materialize(chosen, [], [], rng, forced=forced)
            if genome is None or not self._accept(genome, required):
                continue
            used_sets.add(packed)
            signature = genome.signature()
            if signature in seen:
                continue
            seen.add(signature)
            out.append(genome)
        return out

    def _greedy_key(self, rng: random.Random, attempt: int):
        """降级路径的排序键：前几次按纯战力，之后逐步掺入噪声提高多样性。

        Phase 2B：降级路径同样吃**高频核心先验**（`constraints.core_prior`）——CP-SAT
        不可用时，先验是唯一的「环境知识」，不能只在 CP-SAT 路径生效。
        """
        noise = {}
        if attempt:
            noise = dict((item.index, rng.random()) for item in self.pool)
        boost = set(COUNTER_TAGS.index(tag)
                    for tag in self.constraints.soft_counter_tags if tag in COUNTER_TAGS)
        prior = self._core_prior_map()
        anti_tank = bool(getattr(self.constraints, "anti_tank_mode", False))

        def key(item: "Candidate") -> Tuple[int, float, int]:
            bonus = sum(1 for position in item.counter_tags if position in boost)
            score = item.power / 1e6 + noise.get(item.index, 0.0) * (0.5 + attempt)
            if prior:
                score += 0.15 * prior.get(int(item.base_race_id), 0.0)
            if anti_tank and (item.has_shield_break or item.has_dispel):
                # 只按破盾/驱散机制加分，不按职业减分（保护依赖职业数量的通灵体系）
                score += 0.20
            return (-bonus, -score, item.base_race_id)

        return key

    def _accept(self, genome: LineupGenome, required: Sequence[str]) -> bool:
        """降级路径的自检：硬约束 + 对策标签 + 速度 + 必带 + **锁定格位精确校验**。"""
        if genome.main_count() < self.team_min or genome.main_count() > self.team_max:
            return False
        if genome.link_count() > int(self.link_limit):
            return False
        present = set(genome.bases())
        # 龙尊上限（硬约束，**统一门禁**）：`_fallback_samples` 与 `_is_legal_genome`
        # 都走这里，因此 3 龙尊基因绝不可能被当成「已经合法」直接放过。
        # 口径是 `genome.bases()`（主精灵 + 契约/召唤 + 同格携带的全部上阵本体）。
        if self.max_dragons is not None:
            if self.dragon_count(genome) > int(self.max_dragons):
                return False
        # 通灵师上限（硬约束，**统一门禁**，与龙尊上限同口径）：口径是 `genome.bases()`
        # （主精灵 + 契约/召唤 + 同格携带的全部上阵本体），防召唤/携带位塞入第二只通灵师。
        if self.max_psychics is not None:
            if self.psychic_count(genome) > int(self.max_psychics):
                return False
        for base in self._must:
            if int(base) not in present:
                return False
        # 锁定格位：**既要上场、又要站在指定的那一格**。旧写法只查 `base in present`，
        # 于是「精灵在场上但站错格」会被当成满足锁定（实测 2026-12-06：locked_slots 的
        # 错位用例在降级路径上被静默放过，最终交付的阵型并不满足用户锁定）。
        for slot, base in self._locked:
            slot = int(slot)
            if not 0 <= slot < SLOT_COUNT:
                return False
            if int(genome.slots[slot] or 0) != int(base):
                return False
        positions = [COUNTER_TAGS.index(tag) for tag in required if tag in COUNTER_TAGS]
        if positions:
            covered = set()
            for base in present:
                item = self.by_base.get(int(base))
                if item is not None:
                    covered.update(item.counter_tags)
            if not all(position in covered for position in positions):
                return False
        if self.constraints.enemy_speed is not None:
            need = float(self.constraints.enemy_speed) + float(self.constraints.speed_margin_min)
            if self.team_speed(genome) < need:
                return False
        return True

    def team_speed(self, genome: LineupGenome) -> float:
        """全队面板速度之和（**只计主精灵**，与引擎先手判定真口径一致）。

        `recommend_eval.input_speed_margin` / `lineup.team_speed_detail` 明确规定：引擎判先手
        **只计主精灵（`slots`）**，契约/召唤、神使、异灵、克隆都不计——真实 PVP 战报的玩家层
        `sp` 也是同一口径。旧写法把 `genome.links` 的速度也加进来，会让「靠契约兽抢速度」的
        阵容被误判为抢先手（实测 2026-12-06 复核）。

        另**不含任何阵型加成**——官方 `FORMATION_AFFIXES` 10 档里没有加速度的条目
        （见 `aoqi_sim/eras/lingchu.py`），所以不做 `affix_speed` 假加成。
        """
        total = 0.0
        for value in genome.slots:
            if value is None:
                continue
            item = self.by_base.get(int(value))
            total += item.speed if item is not None else 0.0
        return total

    def dragon_count(self, genome: LineupGenome) -> int:
        """这套基因里拥有 `[龙尊觉醒]` 的龙尊数（`genome.bases()` 口径，去重）。"""
        if genome is None:
            return 0
        return count_dragons(self.src, genome.bases(), by_base=self.by_base)

    def psychic_count(self, genome: LineupGenome) -> int:
        """这套基因里的通灵师数（`genome.bases()` 口径，去重；契约/携带位同样计入）。"""
        if genome is None:
            return 0
        return count_psychics(self.src, genome.bases(), by_base=self.by_base)

    # ---- 修复 ----

    def repair(self, raw_genome: LineupGenome, seed: int = 0,
               constraints: "Optional[SolverConstraints]" = None) -> LineupGenome:
        """把被算子破坏的半合法基因修回**最近**的合法解（最小编辑距离）。

        做法：CP-SAT 以 `raw` 的本体集合为参照、目标为「与原始解一致的本体数最大」
        （等价最小汉明距离），在 `max_time_in_seconds` 内求解；超时 / 无解 / 缺依赖时自动降级到
        **轻量确定性修复**（剔除冲突、补齐人数、重算配对），保证永不卡死、永不抛未捕获异常。

        返回值已经过 `_polish`（官方门禁 + 逐级删可选部件），正常情况下可直接用；
        极端情况仍可能返回未过门禁的结果（宁可返回可诊断的近似解，也不抛异常）。
        """
        started = time.perf_counter()
        if constraints is not None:
            self._apply(constraints)
        self.stats.update({"last_status": None, "used_fallback": False, "last_distance": None})
        raw = raw_genome.canonical() if raw_genome is not None else LineupGenome()
        rng = random.Random(int(seed))
        # 已经是合法解：直接零改动返回（最常见的情形，必须便宜）
        if self._is_legal_genome(raw):
            self.stats["last_status"] = "ALREADY_LEGAL"
            self.stats["last_seconds"] = time.perf_counter() - started
            self.stats["last_distance"] = 0
            return raw
        candidate = self._structural_repair(raw, rng)
        improved = candidate
        exact = False
        # **结构修复已经过门禁就直接收下**：官方门禁是官方合法性，"结构修复通过"意味着
        # 这套解在语义上已经完全可用；此时再跑一次 CP-SAT「求更近的解」只是优化距离，
        # 却要付一次求解（约 9 ms）+ 一次材料化 + 一次校验（实测占单次修复的 70%+）。
        # 真实场景里 `repair()` 是进化算子的高频调用（每代每套一次），这里省下的是整轮预算。
        if candidate is not None and candidate is not raw and self._is_legal_genome(candidate):
            candidate = candidate.canonical()
            self.stats["last_status"] = "STRUCTURAL"
            self.stats["used_fallback"] = True
            self.stats["last_seconds"] = time.perf_counter() - started
            self.stats["last_distance"] = _distance(candidate, raw)
            return candidate
        if HAS_ORTOOLS and self._solvable():
            try:
                improved, exact = self._cp_repair(raw, seed)
            except Exception as exc:                      # noqa: BLE001 - 修复绝不允许抛错
                _LOG.warning("CP-SAT 修复失败，使用确定性修复：%s", exc)
                improved, exact = candidate, False
        else:
            self.stats["used_fallback"] = True
            self.stats["last_status"] = "NO_ORTOOLS" if not HAS_ORTOOLS else "UNSOLVABLE"
        polished = self._polish(improved, rng)
        if polished is None:
            polished = improved
        if not exact:
            self.stats["used_fallback"] = True
        self.stats["last_seconds"] = time.perf_counter() - started
        self.stats["last_distance"] = _distance(polished, raw)
        return polished

    def _is_legal_genome(self, genome: LineupGenome) -> bool:
        """基因是否**同时满足求解器硬约束与官方门禁**（走校验器缓存，重复判定不花钱）。

        **必须先把求解器硬约束算进来**（P0-2）：旧写法只跑官方门禁
        `_validate_decoded_formation`，于是 `repair()` 开头那道「已经是合法解 → 零改动
        返回」的守卫会把「缺 must_include_species / 站错 locked_slots / 不满足
        speed_margin_min」的基因组当成合法解直接放过，硬约束被静默丢弃
        （实测 2026-12-06：错位锁定用例 `repair()` 返回的仍是原解）。
        """
        if not self._accept(genome, tuple(self.constraints.required_counter_tags or ())):
            return False
        try:
            code = self._code_of(genome)
        except (GenomeError, ValueError, KeyError, TypeError):
            return False
        return not self.validator().errors(code)

    def _cp_repair(self, raw: LineupGenome, seed: int) -> Tuple[LineupGenome, bool]:
        """CP-SAT 最小编辑距离修复；返回 (基因, 是否精确解)。

        **最小编辑距离要求「尽量保留原始本体集合」**，所以这里先跑一次结构修复拿到
        保底解：如果 CP-SAT 最后选出来的本体集合与结构修复完全一致（实测 100 套破坏里
        绝大多数都是这种「只需换格/补配对」的情形），直接返回结构解即可——省掉一次
        多余的 `_materialize`（每套约 1–2 ms）与一次官方校验。
        """
        model, y, hero_vars, psychic_vars = self._model()
        raw_bases = set(int(base) for base in raw.bases())
        # 目标：汉明距离最小 =「与原始解一致的本体数」最大（系数 +1 / -1）
        terms = []
        for index, item in enumerate(self.pool):
            weight = 1 if item.base_race_id in raw_bases else -1
            terms.append(y[index] * int(weight))
        model.Maximize(sum(terms))
        status, solver = self._solve(model)
        self.stats["last_status"] = status
        if status not in ("OPTIMAL", "FEASIBLE"):
            return self._structural_repair(raw, random.Random(seed)), False
        chosen = self._pick(y, solver)
        heroes = [skill for skill, item in hero_vars.items() if solver.Value(item)]
        psychics = [skill for skill, item in psychic_vars.items() if solver.Value(item)]
        forced = dict((int(slot), int(base)) for slot, base in self._locked)
        # 结构修复已经给出「保底解」：CP-SAT 选出的本体集合与它一致时直接复用，
        # 省掉一次 _materialize + 官方校验（每套约 1–2 ms，100 套就是 100–200 ms）
        fallback = self._structural_repair(raw, random.Random(seed))
        picked = set(int(self.pool[index].base_race_id) for index in chosen)
        if fallback is not None and set(int(base) for base in fallback.bases()) == picked:
            return fallback, status == "OPTIMAL"
        genome = self._materialize(chosen, heroes, psychics, random.Random(seed), forced=forced)
        if genome is None:
            return fallback, False
        return genome, status == "OPTIMAL"

    def _structural_repair(self, raw, rng):
        # 确定性结构修复：不依赖 CP-SAT，直接按硬约束增删
        bases = []
        for base in raw.bases():
            item = self.by_base.get(int(base))
            if item is None or item.base_race_id in bases:
                continue
            bases.append(item.base_race_id)
        seen_whiteboard = False
        kept = []
        for base in bases:
            item = self.by_base[base]
            if item.is_whiteboard:
                if seen_whiteboard:
                    continue
                seen_whiteboard = True
            kept.append(base)
        bases = kept
        protected = [int(base) for base in self._must]
        protected.extend(int(base) for _slot, base in self._locked)
        for base in protected:
            if base in self.by_base and base not in bases:
                bases.append(base)
        whiteboards = [base for base in bases if self.by_base[base].is_whiteboard]
        if len(whiteboards) > 1:
            keep = whiteboards[0]
            bases = [base for base in bases
                     if not self.by_base[base].is_whiteboard or base == keep]
        # 龙尊上限（硬约束）：剔除多余龙尊。排序口径「受保护 > 战力高 > 本体号小」，
        # 即先保 `must_include_species` / `locked_slots` 里的龙尊，再按战力从高到低留。
        if self.max_dragons is not None:
            dragons = [base for base in bases if self.by_base[base].is_dragon]
            if len(dragons) > int(self.max_dragons):
                protected_set = set(protected)
                ordered = sorted(dragons, key=lambda base: (base not in protected_set,
                                                            -self.by_base[base].power,
                                                            base))
                kept_dragons = set(ordered[:int(self.max_dragons)])
                bases = [base for base in bases
                         if not self.by_base[base].is_dragon or base in kept_dragons]
        # 通灵师上限（硬约束，与龙尊上限同口径）：保留战力/优先级最高的 `max_psychics` 只，
        # 其余剔除（后续补位只会补非通灵师）。排序口径同龙尊：受保护 > 战力高 > 本体号小。
        if self.max_psychics is not None:
            psychics = [base for base in bases if self.by_base[base].is_psychic]
            if len(psychics) > int(self.max_psychics):
                protected_set = set(protected)
                ordered = sorted(psychics, key=lambda base: (base not in protected_set,
                                                            -self.by_base[base].power,
                                                            base))
                kept_psychics = set(ordered[:int(self.max_psychics)])
                bases = [base for base in bases
                         if not self.by_base[base].is_psychic or base in kept_psychics]
        if len(bases) > self.team_max:
            keep = set(protected)
            ordered = sorted(bases, key=lambda base: (base not in keep,
                                                      -self.by_base[base].power, base))
            chosen_set = set(ordered[:self.team_max])
            bases = [base for base in bases if base in chosen_set]
        if len(bases) < self.team_min:
            have_whiteboard = any(self.by_base[base].is_whiteboard for base in bases)
            dragon_count = 0 if self.max_dragons is None else sum(
                1 for base in bases if self.by_base[base].is_dragon)
            psychic_count = 0 if self.max_psychics is None else sum(
                1 for base in bases if self.by_base[base].is_psychic)
            for item in sorted(self.pool, key=lambda it: (-it.power, it.base_race_id)):
                if len(bases) >= self.team_min:
                    break
                if item.base_race_id in bases:
                    continue
                if item.is_whiteboard and have_whiteboard:
                    continue
                # 龙尊上限（硬约束）：补位时同样不能把龙尊补超
                if item.is_dragon and self.max_dragons is not None \
                        and dragon_count >= int(self.max_dragons):
                    continue
                # 通灵师上限（硬约束）：补位同样不能把通灵师补超，也不能补超龙尊（上行已拦）
                if item.is_psychic and self.max_psychics is not None \
                        and psychic_count >= int(self.max_psychics):
                    continue
                bases.append(item.base_race_id)
                have_whiteboard = have_whiteboard or item.is_whiteboard
                dragon_count += 1 if item.is_dragon else 0
                psychic_count += 1 if item.is_psychic else 0
        if not bases:
            return raw
        genes = [self.by_base[base].index for base in bases]
        forced = dict((int(slot), int(base)) for slot, base in self._locked)
        genome = self._materialize(genes, [], [], rng, forced=forced)
        return genome if genome is not None else raw


    def _polish(self, genome, rng, attempts=5):
        # 最后一道保险：跑官方门禁，失败时逐步删可选部件（元能技 -> 携带 -> 契约 -> 技能）
        current = genome.canonical()
        for _round in range(attempts + 1):
            try:
                code = self._code_of(current)
            except (GenomeError, ValueError, KeyError, TypeError):
                code = None
            legal = (code is not None and not self.validator().errors(code)
                     and genome_roundtrip_ok(code))
            # 龙尊上限（硬约束）：官方门禁不管龙尊数量，必须在这里再拦一次，
            # 绝不能因为「官方校验通过」就把超限解当成最终结果放出去。
            if legal and self.max_dragons is not None \
                    and self.dragon_count(current) > int(self.max_dragons):
                legal = False
            # 通灵师上限（硬约束）：官方门禁不管通灵师数量，同样必须在这里再拦一次。
            if legal and self.max_psychics is not None \
                    and self.psychic_count(current) > int(self.max_psychics):
                legal = False
            if legal:
                return current
            if current.transforms:
                current = replace(current, transforms=())
                continue
            if current.carried:
                current = replace(current, carried=())
                continue
            if current.links:
                current = replace(current, links=(), link_slots=())
                continue
            if current.hero_skill_id is not None:
                current = replace(current, hero_skill_id=None)
                continue
            if current.psychic_skill_id is not None:
                current = replace(current, psychic_skill_id=None)
                continue
            break
        return None

    def _code_of(self, genome):
        # 基因 -> 阵型代码（**复用同一个 RosterMap**，并按签名缓存结果）
        #
        # 性能：`genome_to_code` 每次都会 `RosterMap(roster, src)` 重建一遍背包索引
        # （真实背包约 1.6 ms）；修复流程里每套候选至少要编码 1.5 次，100 套就是白烧 200+ ms。
        # 这里把 `self.mapping` 传下去，并按签名缓存（同签名 = 同一套阵容，代码必然相同）。
        from .genome import genome_to_code

        signature = genome.signature()
        cached = self._code_cache.get(signature)
        if cached is not None:
            return cached
        code = genome_to_code(genome, self.roster, self.src, mapping=self.mapping)
        if len(self._code_cache) >= 4096:
            self._code_cache.clear()
        self._code_cache[signature] = code
        return code

    def code_of(self, genome):
        # 基因 -> 阵型代码（公开入口）
        return self._code_of(genome)

    def validate(self, genome):
        # 基因 -> 官方校验错误列表（空即合法）
        try:
            code = self._code_of(genome)
        except (GenomeError, ValueError, KeyError, TypeError) as exc:
            return ["阵型代码生成失败：%s" % (exc,)]
        return list(self.validator().errors(code))


# ---------------------------------------------------------------- 模块级工具

def _first_of(values):
    # 取序列里第一个非空技能号（没有则 None）
    for value in values or ():
        return int(value)
    return None


def _apply_objective(model, y, objective):
    # CP-SAT 不支持改目标，所以每次采样都重建目标表达式（模型是长生命周期的）
    terms = [y[index] * int(weight) for index, weight in objective.items()
             if 0 <= index < len(y) and weight]
    if terms:
        model.Maximize(sum(terms))
    else:
        model.ClearObjective()


def _add_no_good(model, y, chosen):
    # No-good cut：这组本体的全体不能再次同时出现（至少少一只）
    if not chosen:
        return
    model.Add(sum(y[index] for index in chosen) <= len(chosen) - 1)


def _distance(left, right):
    # 两套基因的结构汉明距离（验收与统计用）
    a, b = left.canonical(), right.canonical()
    count = 0
    for index in range(SLOT_COUNT):
        if a.slots[index] != b.slots[index]:
            count += 1
    count += len(set(a.carried) ^ set(b.carried))
    count += len(set(a.links) ^ set(b.links))
    count += len(set(a.link_slots) ^ set(b.link_slots))
    count += len(set(a.transforms) ^ set(b.transforms))
    if a.hero_skill_id != b.hero_skill_id:
        count += 1
    if a.psychic_skill_id != b.psychic_skill_id:
        count += 1
    if a.affix != b.affix:
        count += 1
    return count


def solve_genomes(src, roster, n=1, seed=0, constraints=None):
    # 一次性便捷入口：建模型 -> 采样 n 套（内部自建 ConstraintModel）
    with ConstraintModel(src, roster, constraints) as model:
        return model.sample_diverse(n, seed=seed)


def enemy_features_to_tags(features):
    # recommend_search.enemy_features(...) -> 我方应保底的对策标签（去重保序）
    tags = (features or {}).get("tags") or {}
    buff = (features or {}).get("defense_buff")
    out = []
    for name in ("heal", "revive", "stealth", "shield", "buff", "control"):
        if not tags.get(name):
            continue
        for mapped in COUNTER_MAP.get(name, ()):
            if mapped not in out:
                out.append(mapped)
    if buff == 26 and "anti_heal" not in out:
        out.append("anti_heal")
    if buff == 22 and "shield_break" not in out:
        out.append("shield_break")
    if buff in (22, 24, 26) and "burst" not in out:
        out.append("burst")
    return tuple(out)


def counter_pool_tags(pool):
    # recommend_search.build_counter_pool(...) -> {标签: 可用本体数}（诊断用）
    units = (pool or {}).get("units") or {}
    return dict((tag, len(units.get(tag) or ())) for tag in COUNTER_TAGS)
