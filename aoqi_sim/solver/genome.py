# -*- coding: utf-8 -*-
"""PVP 阵容基因编码 `LineupGenome`：与官方 `formation_code` 双向无损互转的规范化表达。

设计规格：`docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md` §4.1。

**为什么要有这一层**：OR-Tools CP-SAT（第 1 层约束核）、pymoo（第 2 层进化）、pyribs（第 3 层
质量多样性）都需要同一种「可哈希、可序列化、可做距离度量」的阵容表达；而仓库里现有的
`formation_code` 解码结构是**冗余**的——契约/召唤精灵写在主人的 `a` 里，皮肤号与本体号混用，
格号还可能互相冲突。直接用解码结构做基因，会让「同一套阵容」有多种写法，进化算子与 no-good
去重都会失效。

**编码口径**（一律按**本体** `base_race_id`，皮肤在编解码时归并）：

- `slots`：长度 9 的元组，下标就是格号 0–8，值是**独立占格单位**的本体 raceId 或 None；
- `carried`：`((slot_idx, 携带单位本体), …)`，只用于 `ar=2` 的同格携带（神使/天觉召唤/书灵），
  它与主人在**同一格**，不额外占格；
- `links`：`(("契约"|"召唤", 主人格, 目标本体), …)`，目标**独立占一格**，具体站哪格由
  `link_slots` 决定（没给时由 `genome_to_lineup` 按 `_free_slot` 口径确定性分配）；
- `link_slots`：`((主人格, 目标格), …)`，把「契约/召唤到底站哪」也写进基因，这样
  `from_formation_code` → `to_formation_code` 才能做到 100% 无损；
- `hero_skill_id` / `psychic_skill_id`：英雄技、生效通灵技；
- `transforms`：`(skill_id, slot_idx, attr_idx)` 元能技条目；
- `affix`：阵型加成 0–9（官方 `FormationAffixAttributeConfig` 共 10 档，**都不加速度**）。

**Python 3.8 语法红线**：本模块（以及整个 `aoqi_sim/solver/`）必须能在默认 Python 3.8 下导入，
所以一律用 `typing.Tuple/Optional/Sequence/Dict/List`，不写运行时 `list[int]`、不用 `match`、
不用 `str.removeprefix`。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Optional, Tuple

from aoqi_client import formation_code as fc

_LOG = logging.getLogger(__name__)

SLOT_COUNT = 9                  # 九宫格格数
LINK_KINDS = ("契约", "召唤")    # 独立占格的关联种类（神使/天觉/书灵走 carried）
AFFIX_RANGE = tuple(range(10))   # 阵型加成 0–9（官方 10 档，均不含速度）

CARRY_AR = 2                     # 阵型代码 ar=2：与主人同格携带
SUMMON_AR = 1                    # 阵型代码 ar=1：契约/召唤（独立占格）


class GenomeError(ValueError):
    """基因编解码失败（中文原因，可直接展示给用户）。"""


@dataclass(frozen=True)
class LineupGenome:
    """一套 PVP 阵容的规范化基因（全部用**本体** raceId，皮肤在编解码时归并）。

    字段与设计规格 §4.1 一一对应；`link_slots` 是按实现任务允许追加的可选字段，用来把
    「契约/召唤精灵具体站哪格」也编码进来，从而与 `formation_code` 做到 100% 双向无损。
    """

    slots: Tuple[Optional[int], ...] = (None,) * SLOT_COUNT
    carried: Tuple[Tuple[int, int], ...] = ()
    links: Tuple[Tuple[str, int, int], ...] = ()
    hero_skill_id: Optional[int] = None
    psychic_skill_id: Optional[int] = None
    transforms: Tuple[Tuple[int, int, int], ...] = ()
    affix: int = 0
    link_slots: Tuple[Tuple[int, int], ...] = ()

    # ---- 规范化 ----

    def canonical(self) -> "LineupGenome":
        """规范化：排序 `carried/links/transforms/link_slots`，保证同一阵容只有一种写法。

        排序键只依赖内容、不依赖输入顺序，因此 `a.canonical() == b.canonical()` 当且仅当两套阵容
        的**结构**相同（站位、携带、契约/召唤、技能、元能技、加成全部一致）。
        `slots` 本身是定长元组，不做重排（格号有语义：`slot // 3` 是横排）。
        """
        return replace(
            self,
            slots=_normalize_slots(self.slots),
            carried=tuple(sorted(_int_pairs(self.carried))),
            links=tuple(sorted(_link_triples(self.links), key=_link_sort_key)),
            transforms=tuple(sorted(_transform_triples(self.transforms))),
            link_slots=tuple(sorted(_int_pairs(self.link_slots))),
            affix=_affix_of(self.affix),
            hero_skill_id=_skill_or_none(self.hero_skill_id),
            psychic_skill_id=_skill_or_none(self.psychic_skill_id),
        )

    def signature(self) -> str:
        """规范化后的稳定字符串签名（同签名 = 同一套阵容，可直接用于去重 / no-good cut）。"""
        return signature_of(self.canonical())

    def __hash__(self) -> int:
        # 冻结 dataclass 默认按字段元组哈希，字段顺序不同会把同一阵容判成两套；
        # 这里强制走 canonical()，让哈希与签名的口径一致。
        return hash(self.signature())

    # ---- 视图 ----

    def main_count(self) -> int:
        """主精灵（独立占格的单位）数量。"""
        return sum(1 for value in self.slots if value is not None)

    def link_count(self) -> int:
        """契约/召唤的数量（独立占格，不含同格携带）。"""
        return len(self.links)

    def occupied_slots(self) -> Tuple[int, ...]:
        """被任何单位占用的格号（主精灵 + 契约/召唤 的目标格）。"""
        occupied = set(slot for slot, value in enumerate(self.slots) if value is not None)
        occupied.update(int(target) for _owner, target in self.link_slots)
        return tuple(sorted(occupied))

    def bases(self) -> Tuple[int, ...]:
        """阵容里出现的全部本体（主精灵 + 携带 + 契约/召唤），排序去重。"""
        out = set(value for value in self.slots if value is not None)
        out.update(int(target) for _owner, target in self.carried)
        out.update(int(target) for _kind, _owner, target in self.links)
        return tuple(sorted(out))

    def slot_of(self, base_race_id: Any) -> Optional[int]:
        """某个本体站在哪一格（主精灵优先；契约/召唤回主人格；查不到返回 None）。"""
        for slot, value in enumerate(self.slots):
            if value is not None and int(value) == int(base_race_id):
                return slot
        for kind, owner, target in self.links:
            if int(target) == int(base_race_id):
                return int(owner)
        for owner, target in self.carried:
            if int(target) == int(base_race_id):
                return int(owner)
        return None

    # ---- 序列化 ----

    def to_dict(self) -> Dict[str, Any]:
        """JSON 可序列化表达（经验池落盘与测试断言用）。"""
        canonical = self.canonical()
        return {
            "slots": [None if value is None else int(value) for value in canonical.slots],
            "carried": [[int(a), int(b)] for a, b in canonical.carried],
            "links": [[str(k), int(a), int(b)] for k, a, b in canonical.links],
            "hero_skill_id": canonical.hero_skill_id,
            "psychic_skill_id": canonical.psychic_skill_id,
            "transforms": [[int(a), int(b), int(c)] for a, b, c in canonical.transforms],
            "affix": int(canonical.affix or 0),
            "link_slots": [[int(a), int(b)] for a, b in canonical.link_slots],
        }

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "LineupGenome":
        """`to_dict()` 的逆运算。"""
        if not isinstance(value, dict):
            raise GenomeError("阵容基因应为对象：%r" % (value,))
        slots = tuple(None if item is None else item for item in (value.get("slots") or ()))
        return cls(
            slots=_normalize_slots(slots),
            carried=tuple((int(a), int(b)) for a, b in value.get("carried") or ()),
            links=tuple((str(k), int(a), int(b)) for k, a, b in value.get("links") or ()),
            hero_skill_id=_skill_or_none(value.get("hero_skill_id")),
            psychic_skill_id=_skill_or_none(value.get("psychic_skill_id")),
            transforms=tuple((int(a), int(b), int(c)) for a, b, c in value.get("transforms") or ()),
            affix=_affix_of(value.get("affix")),
            link_slots=tuple((int(a), int(b)) for a, b in value.get("link_slots") or ()),
        ).canonical()

    # ---- 与官方格式互转（实现放在模块级，数据类只做薄委托）----

    @classmethod
    def from_formation_code(cls, code: str, roster: Dict[str, Any],
                            src: Dict[str, Any]) -> "LineupGenome":
        """官方 `AQ…LEGEND` 阵型代码 → 基因。"""
        return genome_from_code(code, roster, src)

    @classmethod
    def from_lineup(cls, lineup: Dict[str, Any], roster: Dict[str, Any], src: Dict[str, Any],
                    affix: int = 0) -> "LineupGenome":
        """`recommend_candidates` 风格的阵容规格（mains/links/hero/psychic/transforms）→ 基因。"""
        return lineup_to_genome(lineup, roster, src, affix=affix)

    def to_lineup(self, roster: Dict[str, Any], src: Dict[str, Any]) -> Dict[str, Any]:
        """基因 → 阵容规格（`code_from_lineup` 的入参口径）。"""
        return genome_to_lineup(self, roster, src)

    def to_formation_code(self, roster: Dict[str, Any], src: Dict[str, Any]) -> str:
        """基因 → 官方 `AQ…LEGEND` 阵型代码（不承诺合法，调用方仍需过校验门）。"""
        return genome_to_code(self, roster, src)


# ---------------------------------------------------------------- 归一化小工具

def _skill_or_none(value: Any) -> Optional[int]:
    """技能号归一：None / 0 / -1 / 非整数 → None（`sc.h.i`、`sc.p.i` 的官方「未选择」口径）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _affix_of(value: Any) -> int:
    """阵型加成归一：只接受 0–9，其余按 0（官方 `FormationAffixAttributeConfig` 共 10 档）。"""
    if value is None or isinstance(value, bool):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number in AFFIX_RANGE else 0


def _slot_or_none(value: Any) -> Optional[int]:
    """格号归一：只接受 0–8 的整数，其余 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number < SLOT_COUNT else None


def _normalize_slots(slots: Iterable[Any]) -> Tuple[Optional[int], ...]:
    """把任意长度的格位序列补齐/截断成 9 元组；每项是**本体 raceId**（或 None）。"""
    out: List[Optional[int]] = [None] * SLOT_COUNT
    for index, value in enumerate(list(slots or ())[:SLOT_COUNT]):
        if value is None or isinstance(value, bool):
            continue
        try:
            out[index] = int(value)
        except (TypeError, ValueError):
            continue
    return tuple(out)


def _int_pairs(pairs: Iterable[Any]) -> List[Tuple[int, int]]:
    """`((a, b), …)` → 合法二元组列表（格号越界、长度不符的条目直接丢弃）。"""
    out: List[Tuple[int, int]] = []
    for item in pairs or ():
        try:
            slot, value = item
        except (TypeError, ValueError):
            continue
        slot = _slot_or_none(slot)
        if slot is None or value is None:
            continue
        try:
            out.append((slot, int(value)))
        except (TypeError, ValueError):
            continue
    return out


def _link_triples(links: Iterable[Any]) -> List[Tuple[str, int, int]]:
    """`(("契约", owner, target), …)` → 合法三元组列表（种类归一成契约/召唤）。"""
    out: List[Tuple[str, int, int]] = []
    for item in links or ():
        try:
            kind, owner, target = item
        except (TypeError, ValueError):
            continue
        owner = _slot_or_none(owner)
        if owner is None or target is None:
            continue
        try:
            out.append((_kind_of(kind), owner, int(target)))
        except (TypeError, ValueError):
            continue
    return out


def _transform_triples(items: Iterable[Any]) -> List[Tuple[int, int, int]]:
    """`((skill, slot, attr), …)` → 合法三元组列表。"""
    out: List[Tuple[int, int, int]] = []
    for item in items or ():
        try:
            skill, slot, attr = item
        except (TypeError, ValueError):
            continue
        try:
            out.append((int(skill), int(slot), int(attr)))
        except (TypeError, ValueError):
            continue
    return out


def _kind_of(value: Any) -> str:
    """关联种类归一：阵型代码里 `契约` 与 `召唤` 都写 `ar=1`，**无法区分**。

    因此 canonical 形式统一记作「召唤」（与 `formation_code.LINK_TYPES[1]` 及
    `recommend_candidates.lineup_of_code` 的解码口径一致）。若保留「契约」，
    `from_formation_code` 只能解出「召唤」，往返就会"lossy"——同一套阵容出现两种写法，
    哈希/签名去重与 no-good cut 全部失效。两个名字在官方判定里完全等价：
    `SummonConfig` 校验、`hero_grantor_entries`（GRANTER_CONTRACT_KINDS 含二者）、
    `_relation_errors` 的中文提示都不区分它们。
    """
    return "召唤"


def _link_sort_key(item: Tuple[str, int, int]) -> Tuple[int, int, str]:
    return (int(item[1]), int(item[2]), str(item[0]))


def signature_of(genome: "LineupGenome") -> str:
    """基因 → 稳定签名串（与 `recommend_candidates.signature_of(decoded)` 同构，但按本体）。"""
    parts = ["a%d" % _affix_of(genome.affix)]
    for slot, value in enumerate(genome.slots):
        if value is not None:
            parts.append("p%d:%d" % (slot, int(value)))
    for slot, value in genome.carried:
        parts.append("c%d>%d" % (int(slot), int(value)))
    for kind, owner, target in genome.links:
        parts.append("%s%d>%d" % ("s" if kind == "召唤" else "q", int(owner), int(target)))
    for owner, target in genome.link_slots:
        parts.append("l%d@%d" % (int(owner), int(target)))
    if genome.hero_skill_id is not None:
        parts.append("h:%d" % int(genome.hero_skill_id))
    if genome.psychic_skill_id is not None:
        parts.append("k:%d" % int(genome.psychic_skill_id))
    for skill, slot, attr in genome.transforms:
        parts.append("t:%d:%d:%d" % (int(skill), int(slot), int(attr)))
    return "|".join(parts)


# ---------------------------------------------------------------- 阵容解析（代码 ↔ 基因）

def lineup_to_genome(lineup: Dict[str, Any], roster: Dict[str, Any], src: Dict[str, Any],
                     affix: int = 0) -> "LineupGenome":
    """`recommend_candidates` 风格的阵容规格（mains/links/hero/psychic/transforms）→ 基因。

    `lineup` 的键与 `recommend_candidates.lineup_of_code` 一致：

    - `mains`: `[{"slot": 0–8, "race": 本体或皮肤 raceId}]`；
    - `links`: `[{"kind": "契约"|"召唤"|"神使", "owner_slot": 格, "slot": 格, "race": raceId}]`；
    - `hero` / `psychic` / `transforms`（`{"skill_id", "slot", "index"}`）。

    raceId 一律沿图鉴 `groupRaceId` 归到**本体**；神使/天觉/书灵走 `carried`（同格），
    契约/召唤走 `links` + `link_slots`。
    """
    mapping = RosterMap(roster, src)
    slots: List[Optional[int]] = [None] * SLOT_COUNT
    carried: List[Tuple[int, int]] = []
    links: List[Tuple[str, int, int]] = []
    link_slots: List[Tuple[int, int]] = []
    for item in lineup.get("mains") or ():
        slot = _slot_or_none((item or {}).get("slot"))
        bet = mapping.base_of((item or {}).get("race"))
        if slot is None or bet is None:
            continue
        slots[slot] = bet
    for item in lineup.get("links") or ():
        item = item or {}
        owner = _slot_or_none(item.get("owner_slot"))
        bet = mapping.base_of(item.get("race"))
        if owner is None or bet is None:
            continue
        target = _slot_or_none(item.get("slot"))
        if _kind_label(item.get("kind")) == "神使":
            carried.append((owner, bet))
            continue
        links.append((_kind_of(item.get("kind")), owner, bet))
        if target is not None and target != owner:
            link_slots.append((owner, target))
    transforms = []
    for item in lineup.get("transforms") or ():
        item = item or {}
        skill = _skill_or_none(item.get("skill_id"))
        slot = _slot_or_none(item.get("slot"))
        if skill is None or slot is None:
            continue
        attr = item.get("index")
        try:
            attr = int(attr or 0)
        except (TypeError, ValueError):
            attr = 0
        transforms.append((skill, slot, attr))
    return LineupGenome(
        slots=tuple(slots),
        carried=tuple(carried),
        links=tuple(links),
        hero_skill_id=_skill_or_none(lineup.get("hero")),
        psychic_skill_id=_skill_or_none(lineup.get("psychic")),
        transforms=tuple(transforms),
        affix=_affix_of(affix),
        link_slots=tuple(link_slots),
    ).canonical()


def genome_to_lineup(genome: "LineupGenome", roster: Dict[str, Any], src: Dict[str, Any],
                     mapping: "Optional[RosterMap]" = None) -> Dict[str, Any]:
    """基因 → 阵容规格（`code_from_lineup` 的入参口径，raceId 一律**本体**）。

    **主精灵不丢失不变量**：这里只做「基因 → 规格」的忠实映射，不裁剪、不去重；
    合法性由 `code_from_lineup` / `_validate_decoded_formation` 负责。

    **统一本体口径**：主精灵与契约/召唤写 `base_race_id`（与 `recommend_candidates.
    code_from_lineup`、`runner.code_of_genome` 逐字节一致），只有 `ar=2` 的同格携带保留
    精确实例 raceId（官方携带配置按精确 raceId 匹配）。这样「基因写本体」只有一条路径，
    皮肤号不会再把英雄技授予者算成空集合。
    """
    genome = genome.canonical()
    mapping = mapping or RosterMap(roster, src)
    mains = []
    for slot, value in enumerate(genome.slots):
        if value is None:
            continue
        race = mapping.body_race_of(int(value))
        mains.append({"slot": slot, "race": race})
    # 契约/召唤的目标格：基因给了 link_slots 就用它，否则按 code_from_lineup 的空格口径兜底
    used_targets = set(slot for slot, value in enumerate(genome.slots) if value is not None)
    links = []
    explicit = dict((int(owner), int(target)) for owner, target in genome.link_slots)
    for kind, owner, target in genome.links:
        owner = int(owner)
        want = explicit.get(owner)
        target_slot = want if want is not None and want not in used_targets else None
        if target_slot is None:
            target_slot = _free_slot(used_targets, owner)
        if target_slot is None:
            # 没有空位：宁可不生成这条关联，也不静默改动主精灵布局
            continue
        used_targets.add(target_slot)
        links.append({"kind": _kind_of(kind), "owner_slot": owner, "slot": target_slot,
                      "race": mapping.body_race_of(int(target))})
    for owner, target in genome.carried:
        links.append({"kind": "神使", "owner_slot": int(owner), "slot": int(owner),
                      "race": mapping.instance_race_for(int(target), owner)})
    transforms = [{"skill_id": int(skill), "slot": int(slot), "index": int(attr)}
                  for skill, slot, attr in genome.transforms]
    return {"mains": mains, "links": links,
            "hero": genome.hero_skill_id, "psychic": genome.psychic_skill_id,
            "transforms": transforms}


def _kind_label(value: Any) -> str:
    """关联种类原值（保留「神使」；未知按契约）。"""
    text = str(value or "").strip()
    return text if text in ("契约", "召唤", "神使") else "契约"


def _free_slot(used: Iterable[int], owner: int) -> Optional[int]:
    """给契约/召唤找空格的确定性口径（与 `recommend_candidates._free_link_slot` 一致）。

    优先主人格之后的格，再回到 0 号格起——同一个输入必然得到同一个格号。
    """
    taken = set(int(x) for x in used)
    for slot in list(range(int(owner) + 1, SLOT_COUNT)) + list(range(0, int(owner))):
        if slot not in taken:
            return slot
    return None
# ---------------------------------------------------------------- 背包索引（本体 ↔ 实例）

class RosterMap(object):
    """背包 → 本体/实例索引（求解器的**唯一**认领口径，与 `formation_code.build_slots` 对齐）。

    关键事实（实测，2026-12-06）：

    1. `formation_code.build_slots` 按**本体**认领实例；代码里写皮肤号 `r` 时，`pets_by_base` 的
       兜底会把皮肤当成一个独立本体，结果那一格**解析不出任何实例**。所以基因与阵型代码里的
       `r` 一律写**本体** `base_race_id`；
    2. 同一本体有多只实例时认领**战斗力最高**的那只（`formation_code._match`），因此同格携带
       （`carried`）与主人若属同一本体，就可能撞成同一个实例 → 携带必须选**另一只**实例，
       由 `_instance_for_carry` 负责；
    3. 皮肤实例共享本体身份，`race_id` 是皮肤号，携带配置按**精确 raceId** 匹配，所以携带单位
       到底用哪只实例（皮肤还是本体）会直接决定 `carry_kind` 能不能命中——两条路都要尝试。
    """

    def __init__(self, roster: Dict[str, Any], src: Dict[str, Any]) -> None:
        self.src = src or {}
        self.roster = roster or {}
        self.dictionary = self.src.get("dictionary") or {}
        self._base_cache: Dict[int, int] = {}
        self._form_cache: Dict[int, Any] = {}
        self.by_base: Dict[int, List[Dict[str, Any]]] = {}
        self._build()

    # ---- 索引 ----

    def _record(self, race: Any) -> Optional[Dict[str, Any]]:
        """图鉴记录（键可能是字符串也可能是整数）。"""
        try:
            race = int(race)
        except (TypeError, ValueError):
            return None
        record = self.dictionary.get(str(race))
        if record is None:
            record = self.dictionary.get(race)
        return record if isinstance(record, dict) else None

    def base_of(self, race: Any) -> Optional[int]:
        """raceId → 本体（沿 `groupRaceId` 链；图鉴查不到时用 `base_race_id` 兜底，再不行用自身）。"""
        if race is None:
            return None
        try:
            race = int(race)
        except (TypeError, ValueError):
            return None
        if race in self._base_cache:
            return self._base_cache[race]
        seen = set()
        current = race
        while True:
            record = self._record(current)
            if record is None:
                break
            parent = record.get("groupRaceId")
            try:
                parent = int(parent or 0)
            except (TypeError, ValueError):
                parent = 0
            if not parent or parent in seen or parent == current:
                break
            seen.add(current)
            current = parent
        self._base_cache[race] = current
        return current

    def identity_of(self, race: Any) -> Optional[int]:
        """「同一只」身份键：先归皮肤，再归官方形态组（`FORM_CONF`）。

        与 `lineup._identity_of` 同口径；ONLY 用于**身份去重**，不用于面板/技能（形态各有其值）。
        """
        base = self.base_of(race)
        if base is None:
            return None
        if base in self._form_cache:
            return self._form_cache[base]
        identity = base
        try:
            from aoqi_sim import forms as forms_mod

            value = forms_mod.form_identity(base, self.src.get("form_groups") or [])
            if value is not None:
                identity = int(value)
        except Exception:                                  # noqa: BLE001 - 形态表缺失不影响主流程
            identity = base
        self._form_cache[base] = identity
        return identity

    def _build(self) -> None:
        for pet in self.roster.get("pets") or ():
            if not isinstance(pet, dict):
                continue
            race = pet.get("race_id")
            if race is None:
                continue
            try:
                race = int(race)
            except (TypeError, ValueError):
                continue
            base = self.base_of(race)
            if base is None:
                base = pet.get("base_race_id") or race
            try:
                base = int(base)
            except (TypeError, ValueError):
                base = race
            self.by_base.setdefault(base, []).append(pet)
        for base, pets in self.by_base.items():
            pets.sort(key=lambda p: (-_power_of(p), _instance_of(p) or 0))

    # ---- 实例认领 ----

    def pets_of(self, base: Any) -> List[Dict[str, Any]]:
        """某本体的全部背包实例（按战斗力降序；与 `formation_code._match` 同序）。"""
        try:
            return list(self.by_base.get(int(base)) or ())
        except (TypeError, ValueError):
            return []

    def instance_race_for(self, base: Any, slot: Optional[int] = None) -> int:
        """本体 → 实际写进阵型代码的 raceId（默认取战力最高实例的 raceId，即 skin 号）。

        `build_slots` 按本体认领，所以写皮肤号与写本体号解析结果相同；但**携带配置按精确
        raceId 匹配**，所以这里返回实例自己的号更贴近真实上阵。没有实例时回退本体号。
        """
        pets = self.pets_of(base)
        if pets:
            try:
                return int(pets[0].get("race_id") or base)
            except (TypeError, ValueError):
                return int(base)
        return int(base)

    def instance_for(self, base: Any) -> Optional[Dict[str, Any]]:
        """本体默认认领的实例（战力最高）。"""
        pets = self.pets_of(base)
        return pets[0] if pets else None

    def body_race_of(self, base: Any) -> int:
        """本体 → **写阵型代码用的本体号**（主精灵与契约/召唤统一走这里）。

        `recommend_candidates.code_from_lineup` 与 `runner.code_of_genome` 都写 `base_race_id`，
        而 `_validate_decoded_formation` 的「英雄技授予者」判定认**解码出来的本体**。若这里
        写皮肤号，授予者集合会算空，冒出一堆「英雄技没有对应的上阵超级英雄」**假非法**
        （实测 2026-12-06：6 套热启动里 5 套因此被丢出候选池）。

        因此主精灵与独立占格的契约/召唤一律返回本体号，**只有** `ar=2` 的同格携带
        （`carry.carry_kind` 按精确 raceId 匹配）才继续用 `instance_race_for` 的实例号。
        """
        try:
            return int(base)
        except (TypeError, ValueError):
            return base

    def instance_for_carry(self, owner_base: Any, carried_base: Any,
                           avoid_instance: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """给同格携带挑一只实例：既不能被独立单位占用，也要尽量满足官方携带配置。

        挑选顺序（全部按战斗力降序，结果确定）：

        1. 排除 `avoid_instance`（主人自己用的那只）后的实例里，`carry_kind` 命中的第一只；
        2. 排除后剩下的第一只（携带关系未必成立，交给上层校验判非法）；
        3. 实在只有一只可用时返回它（上层仍会因实例复用/携带配置报错，绝不静默放行）。
        """
        from aoqi_sim.carry import MODELED_KINDS, carry_kind, carry_support_reason

        pets = self.pets_of(carried_base)
        if not pets:
            return None
        usable = [p for p in pets if _instance_of(p) != avoid_instance] or pets
        owner_pets = self.pets_of(owner_base)
        owner_race = None
        for pet in owner_pets:
            if _instance_of(pet) != avoid_instance or owner_race is None:
                owner_race = pet.get("race_id")
                if _instance_of(pet) != avoid_instance:
                    break
        if owner_race is None:
            owner_race = self.instance_race_for(owner_base)
        for pet in usable:
            kind = carry_kind(self.src, owner_race, pet.get("race_id"))
            if kind in MODELED_KINDS and carry_support_reason(self.src, owner_race,
                                                              pet.get("race_id")) is None:
                return pet
        return usable[0]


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


def _instance_of(pet: Dict[str, Any]) -> Optional[int]:
    value = pet.get("instance_id")
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
# ---------------------------------------------------------------- 与官方阵型代码互转

def genome_to_code(genome: "LineupGenome", roster: Dict[str, Any], src: Dict[str, Any],
                   mapping: "Optional[RosterMap]" = None) -> str:
    """基因 → 官方 `AQ…LEGEND` 阵型代码（**不含**合法性承诺，调用方仍需过校验门）。

    生成口径完全复用 `recommend_candidates.code_from_lineup`：它负责把契约/召唤写进主人的 `a`
    （`ar=1`）、把携带写成同格 `ar=2`、并守住「编码后的主精灵数 == 有效主精灵数」这条硬不变量。
    """
    from aoqi_sim import recommend_candidates as cand

    mapping = mapping or RosterMap(roster, src)
    lineup = genome_to_lineup(genome, roster, src, mapping=mapping)
    if not lineup.get("mains"):
        raise GenomeError("阵容里没有主精灵，无法生成阵型代码")
    code, _decoded = cand.code_from_lineup(
        lineup["mains"], lineup["links"], lineup["hero"], lineup["psychic"],
        lineup["transforms"], affix=int(genome.affix or 0))
    return code


def genome_from_code(code: str, roster: Dict[str, Any], src: Dict[str, Any],
                     mapping: "Optional[RosterMap]" = None) -> "LineupGenome":
    """官方 `AQ…LEGEND` 阵型代码 → 基因（皮肤归本体、契约/召唤与携带分流）。"""
    try:
        decoded = fc.decode(code)
    except Exception as exc:                                   # noqa: BLE001 - 统一转中文
        raise GenomeError("阵型代码无法解析：%s" % (exc,))
    return genome_from_decoded(decoded, roster, src, mapping=mapping)


def genome_from_decoded(decoded: Dict[str, Any], roster: Dict[str, Any], src: Dict[str, Any],
                        mapping: "Optional[RosterMap]" = None) -> "LineupGenome":
    """已解码的阵型结构 → 基因（`genome_from_code` 的主体，便于复用一次解析结果）。"""
    mapping = mapping or RosterMap(roster, src)
    slots: List[Optional[int]] = [None] * SLOT_COUNT
    carried: List[Tuple[int, int]] = []
    links: List[Tuple[str, int, int]] = []
    link_slots: List[Tuple[int, int]] = []
    for entry in decoded.get("ps") or ():
        if not isinstance(entry, dict):
            continue
        slot = _slot_or_none(entry.get("p"))
        base = mapping.base_of(entry.get("r"))
        if slot is None or base is None:
            continue
        link = entry.get("a")
        ar = entry.get("ar")
        if isinstance(link, dict):
            target_base = mapping.base_of(link.get("r"))
            target_slot = _slot_or_none(link.get("p"))
            if target_base is not None:
                if ar == CARRY_AR:
                    # ar=2：同格携带（神使/天觉召唤/书灵），不额外占格
                    carried.append((slot, target_base))
                else:
                    links.append((_kind_of(fc.LINK_TYPES.get(ar)), slot, target_base))
                    if target_slot is not None and target_slot != slot:
                        link_slots.append((slot, target_slot))
        slots[slot] = base
    # 独立占格的契约/召唤在官方写法里**不单列 ps**（它们的格子由 `a.p` 决定）。
    # 手写/历史代码若重复列了一条 ps，那一格属于关联精灵，要按「不是主精灵」处理——
    # 否则同一只会被算成「主精灵 + 契约」两只，人数与本体去重都会算错。
    # 判据用 link_slots（只收 a.p != 主人格 的独立关联）；同格携带（ar=2）不会进 link_slots，
    # 所以主人的格子绝不会被误清空。
    declared = set(target for _owner, target in link_slots)
    if declared:
        slots = [None if index in declared else value for index, value in enumerate(slots)]
    sc = decoded.get("sc") if isinstance(decoded.get("sc"), dict) else {}
    hero = _skill_or_none((sc.get("h") or {}).get("i")) if isinstance(sc.get("h"), dict) else None
    psychic = _skill_or_none((sc.get("p") or {}).get("i")) if isinstance(sc.get("p"), dict) else None
    transforms = []
    specs = ((sc.get("ts") or {}).get("s") or ()) if isinstance(sc.get("ts"), dict) else ()
    for entry in specs:
        if not isinstance(entry, dict):
            continue
        skill = _skill_or_none(entry.get("i"))
        if skill is None:
            continue
        selected = entry.get("s") if isinstance(entry.get("s"), list) else []
        first = selected[0] if selected and isinstance(selected[0], dict) else {}
        slot = _slot_or_none(first.get("p"))
        if slot is None:
            continue
        try:
            attr = int(first.get("i") or 0)
        except (TypeError, ValueError):
            attr = 0
        transforms.append((skill, slot, attr))
    return LineupGenome(
        slots=tuple(slots),
        carried=tuple(carried),
        links=tuple(links),
        hero_skill_id=hero,
        psychic_skill_id=psychic,
        transforms=tuple(transforms),
        affix=_affix_of(decoded.get("a")),
        link_slots=tuple(link_slots),
    ).canonical()




def genome_to_formation_code(genome: "LineupGenome", roster: Dict[str, Any],
                             src: Dict[str, Any]) -> str:
    """`LineupGenome.to_formation_code` 的模块级实现（数据类只做薄委托）。"""
    return genome_to_code(genome, roster, src)


def genome_roundtrip_ok(code: str) -> bool:
    """阵型代码往返门禁（复用 `recommend_candidates.roundtrip_ok`，含游戏端导入解析）。"""
    from aoqi_sim import recommend_candidates as cand

    return bool(cand.roundtrip_ok(code))


def validate_code(code: str, roster: Dict[str, Any], src: Dict[str, Any],
                  mode: Optional[str] = None) -> List[str]:
    """跑一遍官方合法性校验（`lineup._validate_decoded_formation`），返回中文错误列表。

    **注意**：这是**权威判定**，但一次约 100 ms（`race_info` 全表重算），所以批量验收时用
    `CachedValidator`（`constraints.py` 提供）做 LRU 复用，不要每套阵容都现算。
    """
    from aoqi_sim import lineup as lineup_mod

    warnings: List[str] = []
    return list(lineup_mod._validate_decoded_formation(src, code, roster, None,
                                                      warnings=warnings, mode=mode))
