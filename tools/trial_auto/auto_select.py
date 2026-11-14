"""自动选择试炼阵型里的 契约兽、元能技（元素技/赋能技）、幻元技。

基于官方 UI 布局与 `AQGPanel` 缩放公式（viewport `960x560`, scale `0.875`）：
- 左侧动作栏 `mActionSelection`：契约兽 `(61, 236)`、元能技 `(61, 306)`、幻元技 `(61, 376)`
- 二级弹窗（`SelectSummon` / `SelectTransform` / `SelectSelfTransform`，`962x607` 居中）：
  - 关闭按钮 `(876, 37)`
  - 左侧列表 `spLeading`（4 格可视，`61x61` 头像框 + 点击点 + 下滑滚轮）
  - 契约兽网格 `spCell_0..11`（4x3，`79x79` 头像框 + 翻页按钮 `btnR/btnL` + 取消契约 `btnCancelSummon`）
  - 元能技阵型盘 `SelectTransform` `spForm` ROI `(378, 113, 775, 512)`（多尺度四角遮罩匹配）
  - 幻元技属性按钮 `SelectSelfTransform` `btnAttribute_0..11`（`attr/*.png` 图标匹配 + 索引复核）
"""
import copy
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from aoqi_client.formation_code import decode as decode_formation_code
from tools.trial_auto.manual_select import (
    ITEM_CONTRACT,
    ITEM_ELEMENT,
    ITEM_ILLUSION,
    MANUAL_SELECT_ITEMS,
    SIDES,
    side_label,
)
from tools.trial_auto.pet_avatar import (
    ATTRIBUTE_NAMES,
    PetAvatarCatalog,
    PetAvatarError,
    normalize_attribute_name,
)

ITEM_HERO = "英雄技"
AUTO_SELECT_ITEMS = (ITEM_HERO, ITEM_CONTRACT, ITEM_ELEMENT, ITEM_ILLUSION)
_AUTO_ITEM_ALIASES: Dict[str, str] = {
    "英雄技": ITEM_HERO,
    "英雄": ITEM_HERO,
    "超级英雄": ITEM_HERO,
    "hero": ITEM_HERO,
}


# ------------------------------------------------------------ 精确视口坐标（960x560）
# FormationPanel (1136x640, scale=0.875, ox=-17, oy=0) 左侧功能键
SIDEBAR_COORDS: Dict[str, Tuple[int, int]] = {
    ITEM_HERO: (61, 166),
    ITEM_CONTRACT: (61, 236),
    ITEM_ELEMENT: (61, 306),
    ITEM_ILLUSION: (61, 376),
}
# ActionSelectionHero 左栏 45x45 头像框（在FormationPanel槽位1：x=56+12, y=73+80+5）
HERO_SIDEBAR_BOX: Tuple[int, int, int, int] = (42, 138, 39, 39)

# SelectSummon / SelectTransform / SelectSelfTransform 共用（真机实测 ox=58.125, oy=4.4375）
MODAL_CLOSE: Tuple[int, int] = (875, 27)

# SelectSoloPetSq (N > 4 英雄时使用，898x524 居中，5x2 方形头像)
HERO_SQ_ICON_BOXES: List[Tuple[int, int, int, int]] = [
    (
        round(87.125 + (28 + 168 * col + 33 + 14) * 0.875),
        round(40.75 + (105 + 193 * row + 16 + 13) * 0.875),
        61,
        61,
    )
    for row in range(2)
    for col in range(5)
]
HERO_SQ_CLICK_POINTS: List[Tuple[int, int]] = [
    (box[0] + 30, box[1] + 30) for box in HERO_SQ_ICON_BOXES
]
HERO_RECT_MODAL_CLOSE: Tuple[int, int] = (836, 94)
HERO_SQ_MODAL_CLOSE: Tuple[int, int] = (849, 68)
_HERO_RECT_CLICK_Y = 282

LEADING_ICON_BOXES: List[Tuple[int, int, int, int]] = [
    (134, round(4.4375 + (66 + 114 * i + 11) * 0.875), 61, 61) for i in range(4)
]
LEADING_CLICK_POINTS: List[Tuple[int, int]] = [
    (162, 112 + round(99.75 * i)) for i in range(4)
]
LEADING_SCROLL_AT: Tuple[int, int] = (162, 240)

# SelectSummon 12 格：fx=[334,467,600,733], fy=[114,269,424]
_SUMMON_FX = (334, 467, 600, 733)
_SUMMON_FY = (114, 269, 424)
SUMMON_CELL_BOXES: List[Tuple[int, int, int, int]] = [
    (
        round(58.125 + (fx + 11) * 0.875),
        round(4.4375 + (fy + 27) * 0.875),
        79,
        79,
    )
    for fy in _SUMMON_FY
    for fx in _SUMMON_FX
]
SUMMON_CELL_CLICKS: List[Tuple[int, int]] = [
    (box[0] + 39, box[1] + 48) for box in SUMMON_CELL_BOXES
]
SUMMON_CANCEL_CLICKS: List[Tuple[int, int]] = [
    (round(58.125 + (fx + 17) * 0.875), round(4.4375 + (fy + 111) * 0.875))
    for fy in _SUMMON_FY
    for fx in _SUMMON_FX
]
SUMMON_NEXT_PAGE: Tuple[int, int] = (842, 295)
SUMMON_PREV_PAGE: Tuple[int, int] = (307, 295)
SUMMON_MAX_PAGES = 12
LEADING_MAX_SCROLLS = 4

# SelectTransform 阵型盘 ROI（扩大上下边界容错）
TRANSFORM_FORM_ROI: Tuple[int, int, int, int] = (370, 98, 785, 515)
TRANSFORM_SCALES: Tuple[int, ...] = (54, 60, 66, 74)

# SelectSelfTransform 属性按钮 12 格（随共用弹窗 oy=4.4375 同步对齐）
_SELF_CX = (377, 511, 646, 781)
_SELF_CY = (190, 318, 446)
SELF_ATTR_CLICKS: List[Tuple[int, int]] = [
    (cx, cy) for cy in _SELF_CY for cx in _SELF_CX
]
SELF_ATTR_BOXES: List[Tuple[int, int, int, int]] = [
    (cx - 26, cy - 26, 53, 53) for cx, cy in SELF_ATTR_CLICKS
]

_LINEUP_GRID_SLOTS = 9
_MODAL_DIFF_SLICE = (slice(80, 490), slice(220, 860))


class AutoSelectError(RuntimeError):
    """自动选择契约兽/元能技/幻元技配置无效或界面执行失败时抛出。"""


# ------------------------------------------------------------ 配置解析与规范化
def _canonical_item(text: Any, where: str) -> str:
    raw = str(text or "").strip()
    value = _AUTO_ITEM_ALIASES.get(raw.lower(), _AUTO_ITEM_ALIASES.get(raw, raw))
    if value not in AUTO_SELECT_ITEMS:
        raise AutoSelectError("%s 包含未知选技项 %r（可选：%s）" % (where, text, "、".join(AUTO_SELECT_ITEMS)))
    return value


def _normalize_items_list(value: Any, where: str) -> List[str]:
    if not isinstance(value, (list, tuple)) or not value:
        raise AutoSelectError("%s 应为非空选技项列表（可选：%s）" % (where, "、".join(AUTO_SELECT_ITEMS)))
    seen = set()
    for entry in value:
        seen.add(_canonical_item(entry, where))
    return [item for item in AUTO_SELECT_ITEMS if item in seen]


def _normalize_side_rules(raw_side: Any, where: str) -> Optional[Dict[str, Any]]:
    if raw_side in (None, False):
        return None
    if raw_side is True or (isinstance(raw_side, str) and raw_side.strip().lower() == "auto"):
        return {"items": list(MANUAL_SELECT_ITEMS), "rules": {}}
    if isinstance(raw_side, (list, tuple)):
        return {"items": _normalize_items_list(raw_side, where), "rules": {}}
    if not isinstance(raw_side, dict):
        raise AutoSelectError(
            "%s 应为 true/\"auto\"、选技项列表或含 英雄技/契约兽/元能技/幻元技 规则的对象" % where
        )

    unknown = set(raw_side) - set(AUTO_SELECT_ITEMS) - {"items"}
    if unknown:
        raise AutoSelectError("%s 包含未知键：%s" % (where, "、".join(sorted(str(k) for k in unknown))))

    items: List[str] = []
    if "items" in raw_side:
        items = _normalize_items_list(raw_side["items"], where + ".items")
    rules: Dict[str, Any] = {}
    for item in AUTO_SELECT_ITEMS:
        if item not in raw_side:
            continue
        val = raw_side[item]
        if val is False:
            items = [x for x in items if x != item]
            continue
        if item not in items:
            items.append(item)
        if val not in (None, True):
            rules[item] = copy.deepcopy(val)

    ordered = [item for item in AUTO_SELECT_ITEMS if item in set(items)]
    if not ordered:
        return None
    return {"items": ordered, "rules": rules}


def parse_auto_select(value: Any, where: str = "auto_select") -> Optional[Dict[str, Dict[str, Any]]]:
    """解析 batch / experiment 里的 `auto_select` 字段，返回 `{side: {"items": [...], "rules": {...}}}` 或 None。"""
    if value is None or value is False:
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if text == "both":
            return {side: {"items": list(MANUAL_SELECT_ITEMS), "rules": {}} for side in SIDES}
        if text in SIDES:
            return {text: {"items": list(MANUAL_SELECT_ITEMS), "rules": {}}}
        raise AutoSelectError("%s 写字符串时只能是 'left'、'right' 或 'both'（收到 %r）" % (where, value))
    if isinstance(value, dict):
        unknown = set(value) - set(SIDES)
        if unknown:
            raise AutoSelectError(
                "%s 包含未知阵营键：%s（只能是 left / right）" % (where, "、".join(sorted(str(k) for k in unknown)))
            )
        out: Dict[str, Dict[str, Any]] = {}
        for side in SIDES:
            norm = _normalize_side_rules(value.get(side), "%s.%s" % (where, side))
            if norm is not None:
                out[side] = norm
        return out or None
    raise AutoSelectError("%s 格式无效：%r（应为 'left'/'right'/'both' 或 {left: ..., right: ...}）" % (where, value))


def parse_cli_auto_select(specs: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """解析命令行 `--auto-select`（支持 `left` / `right` / `both` / `left:契约兽,元能技`）。"""
    out: Dict[str, Dict[str, Any]] = {}
    for raw in specs or ():
        text = str(raw or "").strip()
        if not text:
            raise AutoSelectError("--auto-select 参数不能为空")
        if ":" in text:
            side_part, items_part = text.split(":", 1)
            side_key = side_part.strip().lower()
            items = _normalize_items_list([x.strip() for x in items_part.split(",") if x.strip()],
                                          "--auto-select %r" % raw)
        else:
            side_key = text.lower()
            items = list(MANUAL_SELECT_ITEMS)

        if side_key == "both":
            sides = SIDES
        elif side_key in SIDES:
            sides = (side_key,)
        else:
            raise AutoSelectError(
                "--auto-select 参数 %r 无效，应为 left / right / both / <left|right|both>:<项1,项2>" % raw
            )
        for side in sides:
            existing = out.setdefault(side, {"items": [], "rules": {}})
            merged = set(existing["items"]) | set(items)
            existing["items"] = [it for it in AUTO_SELECT_ITEMS if it in merged]
    return out


def has_auto_select(auto_select: Any) -> bool:
    """检查规格或实验的 `auto_select` 是否至少启用了一侧。"""
    if not isinstance(auto_select, dict):
        return False
    return any(bool((auto_select.get(side) or {}).get("items")) for side in SIDES)


def has_explicit_auto_contract(auto_select: Any, side: str) -> bool:
    """该侧是否配置了**显式覆写契约兽规则**（不同于按代码导入自动重选）。"""
    if not isinstance(auto_select, dict):
        return False
    cfg = auto_select.get(side)
    if not isinstance(cfg, dict):
        return False
    rules = cfg.get("rules")
    return isinstance(rules, dict) and ITEM_CONTRACT in rules


def setting_text(auto_select: Any) -> str:
    """格式化 `auto_select` 的中文摘要行（供 dry-run / confirm_setup 显示）。"""
    if not has_auto_select(auto_select):
        return "无"
    parts: List[str] = []
    for side in SIDES:
        cfg = (auto_select or {}).get(side)
        if not isinstance(cfg, dict) or not cfg.get("items"):
            continue
        items_str = "、".join(cfg["items"])
        rules = cfg.get("rules") or {}
        if rules:
            parts.append("%s：%s（含 %d 项显式规则）" % (side_label(side), items_str, len(rules)))
        else:
            parts.append("%s：%s（按代码）" % (side_label(side), items_str))
    return "；".join(parts) if parts else "无"


def pixels_to_rgb_viewport(
    pixels: Any,
    offset: Tuple[int, int] = (0, 0),
    viewport: Tuple[int, int] = (960, 560),
) -> np.ndarray:
    """把 `ui.render_pixels` 的 `(w, h, BGRA bytes)` 裁剪为 960x560 RGB ndarray。"""
    if isinstance(pixels, np.ndarray):
        return pixels[:, :, :3]
    width, height, bits = pixels
    buf = np.frombuffer(bits, dtype=np.uint8).reshape((int(height), int(width), 4))
    ox, oy = int(offset[0]), int(offset[1])
    vw, vh = int(viewport[0]), int(viewport[1])
    crop = buf[max(0, oy):min(int(height), oy + vh), max(0, ox):min(int(width), ox + vw)]
    # BGRA -> RGB copy
    return np.ascontiguousarray(crop[:, :, 2::-1])


def apply_cli_auto_select(
    batch: Dict[str, Any],
    cli_specs: Optional[Sequence[str]] = None,
    every_run: bool = False,
) -> Dict[str, Any]:
    """将命令行 `--auto-select` / `--auto-every-run` 合并到已解析 batch，返回新 batch dict。"""
    if not cli_specs and not every_run:
        return batch
    out = copy.deepcopy(batch)
    cli_auto = parse_cli_auto_select(cli_specs) if cli_specs else None

    def _merge(existing: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not cli_auto:
            return copy.deepcopy(existing)
        merged = copy.deepcopy(existing or {})
        for side, cfg in cli_auto.items():
            if side not in merged:
                merged[side] = copy.deepcopy(cfg)
            else:
                old = merged[side]
                seen = set(old.get("items") or []) | set(cfg["items"])
                old["items"] = [it for it in AUTO_SELECT_ITEMS if it in seen]
        return merged or None

    out["auto_select"] = _merge(out.get("auto_select"))
    if every_run:
        out["auto_select_every_run"] = True
    for exp in out.get("experiments") or []:
        exp["auto_select"] = _merge(exp.get("auto_select"))
        if every_run and exp.get("auto_select"):
            exp["auto_select_every_run"] = True
    return out


# ------------------------------------------------------------ 目标解析（阵型代码 + 显式规则）
def _slot_number_or_none(value: Any) -> Optional[int]:
    """把 1-9 号格字符串或数字转为 0-8 索引，否则返回 None。"""
    if isinstance(value, int) and not isinstance(value, bool):
        return value - 1 if 1 <= value <= _LINEUP_GRID_SLOTS else None
    text = str(value or "").strip()
    if text.isdigit() and 1 <= int(text) <= _LINEUP_GRID_SLOTS:
        return int(text) - 1
    return None


def _resolve_target_in_formation(
    query: Any,
    units_by_slot: Dict[int, int],
    catalog: PetAvatarCatalog,
    where: str,
) -> Dict[str, Any]:
    slot = _slot_number_or_none(query)
    if slot is not None:
        if slot not in units_by_slot:
            raise AutoSelectError("%s 指定的 %d 号格上阵列表为空" % (where, slot + 1))
        race = units_by_slot[slot]
        return {"slot": slot, "race": race, "base": catalog.base_race_of(race), "name": catalog.canonical_name(race)}
    base = catalog.resolve_pet(query)
    return {"slot": None, "race": base, "base": base, "name": catalog.canonical_name(base)}


def _explicit_contract_actions(
    rule: Any,
    units_by_slot: Dict[int, int],
    catalog: PetAvatarCatalog,
) -> List[Dict[str, Any]]:
    pairs: List[Tuple[Any, Any]] = []
    if isinstance(rule, dict):
        pairs = list(rule.items())
    elif isinstance(rule, (list, tuple)):
        for item in rule:
            if not isinstance(item, dict):
                raise AutoSelectError("契约兽规则列表项必须为对象：{owner/契约者, summonee/契约兽}")
            owner = item.get("owner") or item.get("契约者") or item.get("summoner")
            summonee = item.get("summonee") if "summonee" in item else item.get("契约兽")
            pairs.append((owner, summonee))
    else:
        raise AutoSelectError("契约兽显式规则格式无效：%r（应为 {契约者: 契约兽} 或列表）" % (rule,))

    actions: List[Dict[str, Any]] = []
    for owner_q, summonee_q in pairs:
        if owner_q is None:
            owner_base = None
            owner_name = "默认契约者"
        else:
            owner_base = catalog.resolve_pet(owner_q)
            owner_name = catalog.canonical_name(owner_base)
        if summonee_q in (None, "", "none", "cancel", "取消"):
            actions.append({
                "owner_base": owner_base,
                "owner_name": owner_name,
                "summonee_base": None,
                "summonee_name": "取消契约",
            })
        else:
            s_base = catalog.resolve_pet(summonee_q)
            actions.append({
                "owner_base": owner_base,
                "owner_name": owner_name,
                "summonee_base": s_base,
                "summonee_name": catalog.canonical_name(s_base),
            })
    return actions


def _explicit_element_actions(
    rule: Any,
    units_by_slot: Dict[int, int],
    catalog: PetAvatarCatalog,
) -> List[Dict[str, Any]]:
    actions: List[Dict[str, Any]] = []
    if isinstance(rule, (str, int)) and not isinstance(rule, bool):
        target = _resolve_target_in_formation(rule, units_by_slot, catalog, "元能技目标")
        actions.append({
            "caster_base": None,
            "caster_name": "唯一元素师",
            "target_slot": target["slot"],
            "target_base": target["base"],
            "target_name": target["name"],
        })
        return actions

    pairs: List[Tuple[Any, Any]] = []
    if isinstance(rule, dict):
        pairs = list(rule.items())
    elif isinstance(rule, (list, tuple)):
        for item in rule:
            if not isinstance(item, dict):
                raise AutoSelectError("元能技规则列表项必须为对象：{caster/施法者, target/目标}")
            pairs.append((item.get("caster") or item.get("施法者"), item.get("target") or item.get("目标")))
    else:
        raise AutoSelectError("元能技显式规则格式无效：%r" % (rule,))

    for caster_q, target_q in pairs:
        caster_base = catalog.resolve_pet(caster_q) if caster_q is not None else None
        caster_name = catalog.canonical_name(caster_base) if caster_base is not None else "元素师"
        target = _resolve_target_in_formation(target_q, units_by_slot, catalog, "元能技目标")
        actions.append({
            "caster_base": caster_base,
            "caster_name": caster_name,
            "target_slot": target["slot"],
            "target_base": target["base"],
            "target_name": target["name"],
        })
    return actions


def _explicit_illusion_actions(rule: Any, catalog: PetAvatarCatalog) -> List[Dict[str, Any]]:
    def _parse_attr(val: Any) -> Dict[str, Any]:
        if isinstance(val, int) and not isinstance(val, bool) and val not in ATTRIBUTE_NAMES:
            return {"attr_index": val, "attr_name": None}
        return {"attr_index": None, "attr_name": normalize_attribute_name(val)}

    actions: List[Dict[str, Any]] = []
    if isinstance(rule, (str, int)) and not isinstance(rule, bool):
        parsed = _parse_attr(rule)
        actions.append({"caster_base": None, "caster_name": "唯一幻元施法者", **parsed})
        return actions
    pairs: List[Tuple[Any, Any]] = []
    if isinstance(rule, dict):
        pairs = list(rule.items())
    elif isinstance(rule, (list, tuple)):
        for item in rule:
            if not isinstance(item, dict):
                raise AutoSelectError("幻元技规则列表项必须为对象：{caster/施法者, attr/属性}")
            pairs.append((item.get("caster") or item.get("施法者"),
                          item.get("attr") if "attr" in item else item.get("属性")))
    else:
        raise AutoSelectError("幻元技显式规则格式无效：%r" % (rule,))

    for caster_q, attr_val in pairs:
        caster_base = catalog.resolve_pet(caster_q) if caster_q is not None else None
        caster_name = catalog.canonical_name(caster_base) if caster_base is not None else "幻元施法者"
        actions.append({"caster_base": caster_base, "caster_name": caster_name, **_parse_attr(attr_val)})
    return actions


def _explicit_hero_actions(
    rule: Any,
    units_by_slot: Dict[int, int],
    catalog: PetAvatarCatalog,
) -> List[Dict[str, Any]]:
    query = rule
    if isinstance(rule, (list, tuple)):
        if len(rule) != 1:
            raise AutoSelectError("英雄技规则只能指定 1 位超级英雄（收到 %r）" % (rule,))
        query = rule[0]
    if isinstance(query, dict):
        query = (
            query.get("hero")
            or query.get("英雄")
            or query.get("caster")
            or query.get("race")
            or query.get("skill_id")
            or query.get("id")
        )
    if query in (None, "", False):
        raise AutoSelectError("英雄技显式规则不能为空：%r" % (rule,))

    skill_id: Optional[int] = None
    hero_base: Optional[int] = None
    slot: Optional[int] = _slot_number_or_none(query)
    if slot is not None:
        if slot not in units_by_slot:
            raise AutoSelectError("英雄技指定的 %d 号格上阵列表为空" % (slot + 1))
        hero_race = units_by_slot[slot]
        hero_base = catalog.base_race_of(hero_race)
        skill_id = catalog.hero_skill_of(hero_race) or None
    else:
        raw_num: Optional[int] = None
        if isinstance(query, int) and not isinstance(query, bool):
            raw_num = query
        elif isinstance(query, str) and query.strip().isdigit():
            raw_num = int(query.strip())
        if raw_num is not None and raw_num > 300000:
            resolved_by_skill = catalog.resolve_hero_skill_base(
                raw_num, preferred_races=list(units_by_slot.values()),
            )
            if resolved_by_skill is not None:
                hero_base = resolved_by_skill
                skill_id = raw_num
        if hero_base is None:
            hero_base = catalog.resolve_pet(query)
            skill_id = catalog.hero_skill_of(hero_base) or None

    return [{
        "hero_slot": slot,
        "hero_race": hero_base,
        "hero_base": hero_base,
        "hero_name": catalog.canonical_name(hero_base),
        "skill_id": skill_id,
    }]


def resolve_side_actions(
    side_spec: Dict[str, Any],
    code: Optional[str],
    catalog: PetAvatarCatalog,
) -> Dict[str, List[Dict[str, Any]]]:
    """把一侧的 `auto_select` 规格 + 阵型代码合并成可执行动作计划。"""
    decoded = catalog.decode_formation_auto_targets(code) if code else {
        "units_by_slot": {},
        "formation_bases": [],
        "hero_peers": [],
        "heroes": [],
        "summons": [],
        "transforms": [],
        "self_transforms": [],
    }
    units_by_slot = decoded["units_by_slot"]
    formation_bases = list(
        decoded.get("formation_bases")
        or sorted({catalog.base_race_of(r) for r in units_by_slot.values()})
    )
    hero_peers = list(decoded.get("hero_peers") or [])
    items = side_spec.get("items") or []
    rules = side_spec.get("rules") or {}

    plan: Dict[str, List[Dict[str, Any]]] = {
        ITEM_HERO: [],
        ITEM_CONTRACT: [],
        ITEM_ELEMENT: [],
        ITEM_ILLUSION: [],
    }
    auto_check_multi_hero = (
        set(items) == set(MANUAL_SELECT_ITEMS)
        and not rules
        and len(hero_peers) >= 2
        and bool(decoded.get("heroes"))
    )
    if ITEM_HERO in items or ITEM_HERO in rules or auto_check_multi_hero:
        if ITEM_HERO in rules:
            plan[ITEM_HERO] = _explicit_hero_actions(rules[ITEM_HERO], units_by_slot, catalog)
        else:
            plan[ITEM_HERO] = [dict(a) for a in (decoded.get("heroes") or ())]

    if ITEM_CONTRACT in items:
        if ITEM_CONTRACT in rules:
            plan[ITEM_CONTRACT] = _explicit_contract_actions(rules[ITEM_CONTRACT], units_by_slot, catalog)
        else:
            plan[ITEM_CONTRACT] = [dict(a) for a in decoded["summons"]]

    if ITEM_ELEMENT in items:
        if ITEM_ELEMENT in rules:
            plan[ITEM_ELEMENT] = _explicit_element_actions(rules[ITEM_ELEMENT], units_by_slot, catalog)
        else:
            plan[ITEM_ELEMENT] = [dict(a) for a in decoded["transforms"]]

    if ITEM_ILLUSION in items:
        if ITEM_ILLUSION in rules:
            plan[ITEM_ILLUSION] = _explicit_illusion_actions(rules[ITEM_ILLUSION], catalog)
        else:
            plan[ITEM_ILLUSION] = [dict(a) for a in decoded["self_transforms"]]

    for action in plan[ITEM_HERO]:
        hb = action.get("hero_base")
        peers = set(hero_peers)
        if len(peers) < 2 and formation_bases:
            peers.update(formation_bases)
        if isinstance(hb, int):
            peers.add(hb)
        action["hero_peers"] = sorted(peers)

    # 为每个动作附加同队候选宿主列表，供 spLeading 多宿主竞争匹配避免串位误选
    for cat, host_key in (
        (ITEM_CONTRACT, "owner_base"),
        (ITEM_ELEMENT, "caster_base"),
        (ITEM_ILLUSION, "caster_base"),
    ):
        cat_actions = plan[cat]
        if not cat_actions:
            continue
        hosts = {a[host_key] for a in cat_actions if isinstance(a.get(host_key), int)}
        peers = sorted({*formation_bases, *hosts})
        for action in cat_actions:
            action["peer_bases"] = peers

    return plan


# ------------------------------------------------------------ UI 画面等待与弹窗操作
def _frame_diff(a: np.ndarray, b: np.ndarray) -> float:
    sa = np.asarray(a[_MODAL_DIFF_SLICE], dtype=np.int16)
    sb = np.asarray(b[_MODAL_DIFF_SLICE], dtype=np.int16)
    return float(np.mean(np.abs(sa - sb)))


def _capture_after(
    ui: Any,
    prev: np.ndarray,
    timeout: float = 3.5,
    poll_interval: float = 0.25,
    min_diff: float = 1.5,
) -> np.ndarray:
    """点击后轮询抓帧直到弹窗内容明显变化或超时（避免 PrintWindow 缓存旧帧）。"""
    deadline = time.monotonic() + max(0.2, float(timeout))
    latest = ui.capture()
    while time.monotonic() < deadline:
        if _frame_diff(latest, prev) >= min_diff:
            return latest
        time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))
        latest = ui.capture()
    return latest


def _ensure_modal_closed(ui: Any, lineup_frame: np.ndarray, modal_frame: np.ndarray) -> None:
    """确认自动选中后弹窗已关闭；若仍停留在弹窗界面则点关闭按钮。"""
    # 若界面未立刻刷新，稍等看是否自动回到 lineup 界面
    latest = _capture_after(ui, modal_frame, timeout=2.6, min_diff=1.5)
    # 与刚打开弹窗时仍高度一致且明显偏离进入弹窗前的阵容界面 -> 点右上角关闭
    if _frame_diff(latest, lineup_frame) > 12.0 and _frame_diff(latest, modal_frame) < 2.0:
        ui.click(MODAL_CLOSE)
        _capture_after(ui, latest, timeout=2.6, min_diff=1.5)


def _box_has_content(frame: np.ndarray, box: Tuple[int, int, int, int], min_std: float = 12.0) -> bool:
    x, y, w, h = [int(v) for v in box]
    fh, fw = frame.shape[:2]
    crop = frame[max(0, y):min(fh, y + h), max(0, x):min(fw, x + w)]
    return crop.size > 0 and float(crop.std(axis=(0, 1)).max()) >= min_std


def _select_leading_pet(
    ui: Any,
    modal_frame: np.ndarray,
    catalog: PetAvatarCatalog,
    target_base: Optional[int],
    where: str,
    peer_bases: Optional[Sequence[int]] = None,
    force_click_zero: bool = False,
    log: Optional[Callable[[str], None]] = None,
) -> Tuple[np.ndarray, bool]:
    """在右侧弹窗左侧 `spLeading` 列表定位并点击 `target_base`；返回 `(最新画面, 是否触发非首项/滚动点击)`。"""
    if target_base is None:
        if _box_has_content(modal_frame, LEADING_ICON_BOXES[1]):
            raise AutoSelectError(
                "%s：左侧列表存在多名宿主且未指明施法者，请改用 {施法者: 目标/属性} 格式指定" % where
            )
        return modal_frame, False

    if not catalog.avatar_fids_for(target_base, include_skin_group=True):
        # 本地 peticon 尚未更新该新精灵头像：只有左侧列表仅 1 名宿主时才安全保持默认首项
        if not _box_has_content(modal_frame, LEADING_ICON_BOXES[1]):
            if log is not None:
                log("    %s：本地缺少 %s(%d) 头像，左侧仅 1 名宿主，直接保持默认首项"
                    % (where, catalog.canonical_name(target_base), target_base))
            return modal_frame, False
        raise AutoSelectError(
            "%s：本地缺少 %s(%d) 头像且左侧有多名宿主，请先同步 web/assets/official/peticon/"
            % (where, catalog.canonical_name(target_base), target_base)
        )

    # 同时传入同队已知宿主与队友本体，让每个槽位竞争最佳归属，避免把其他元能师误认成目标
    competing = [
        base for base in sorted({int(target_base), *(int(b) for b in (peer_bases or ()))})
        if catalog.avatar_fids_for(base, include_skin_group=True)
    ] or [target_base]

    cur_frame = modal_frame
    for scroll_step in range(LEADING_MAX_SCROLLS + 1):
        hits = catalog.match_slots(
            cur_frame,
            LEADING_ICON_BOXES,
            candidate_races=competing,
            include_skin_group=True,
            min_score=0.52,
        )
        matched = [
            (idx, hit) for idx, hit in enumerate(hits)
            if hit is not None and hit.get("base_race_id") == target_base
        ]
        if matched:
            idx, _best_hit = max(matched, key=lambda pair: pair[1]["score"])
            need_click = idx != 0 or scroll_step > 0 or force_click_zero
            if need_click:
                wait_timeout = 0.8 if (idx == 0 and scroll_step == 0 and force_click_zero) else 2.8
                ui.click(LEADING_CLICK_POINTS[idx])
                cur_frame = _capture_after(ui, cur_frame, timeout=wait_timeout, min_diff=1.2)
            return cur_frame, bool(idx != 0 or scroll_step > 0)
        if scroll_step < LEADING_MAX_SCROLLS:
            ui.scroll(LEADING_SCROLL_AT, -3)
            cur_frame = _capture_after(ui, cur_frame, timeout=2.6, min_diff=1.2)

    raise AutoSelectError("%s：左侧宿主列表中未找到 %s(%d)" % (where, catalog.canonical_name(target_base), target_base))


def _apply_contract_action(
    ui: Any,
    lineup_frame: np.ndarray,
    catalog: PetAvatarCatalog,
    action: Dict[str, Any],
    log: Callable[[str], None],
    force_click_zero: bool = False,
) -> bool:
    ui.click(SIDEBAR_COORDS[ITEM_CONTRACT])
    modal_frame = _capture_after(ui, lineup_frame, timeout=3.0, min_diff=2.0)

    owner_base = action.get("owner_base")
    summonee_base = action.get("summonee_base")
    cur_frame, used_non_zero = _select_leading_pet(
        ui, modal_frame, catalog, owner_base, "契约兽",
        peer_bases=action.get("peer_bases"),
        force_click_zero=force_click_zero,
        log=log,
    )

    if summonee_base is None:
        # 取消契约：在当前页 12 格上找契约标记/点第一个 btnCancelSummon，或若未知则报错
        ui.click(SUMMON_CANCEL_CLICKS[0])
        _ensure_modal_closed(ui, lineup_frame, cur_frame)
        log("    契约兽：已为 %s 执行取消契约" % action.get("owner_name", "契约者"))
        return used_non_zero

    for page in range(SUMMON_MAX_PAGES):
        hits = catalog.match_slots(
            cur_frame,
            SUMMON_CELL_BOXES,
            candidate_races=[summonee_base],
            include_skin_group=True,
            min_score=0.55,
        )
        best_idx = None
        best_score = -1.0
        for idx, hit in enumerate(hits):
            if hit is not None and hit["score"] > best_score:
                best_score = hit["score"]
                best_idx = idx
        if best_idx is not None:
            ui.click(SUMMON_CELL_CLICKS[best_idx])
            _ensure_modal_closed(ui, lineup_frame, cur_frame)
            log("    契约兽：%s → %s（第 %d 页 #%d 格，匹配度 %.2f）" % (
                action.get("owner_name") or "宿主",
                action.get("summonee_name") or str(summonee_base),
                page + 1,
                best_idx + 1,
                best_score,
            ))
            return used_non_zero
        if page + 1 < SUMMON_MAX_PAGES:
            prev_frame = cur_frame
            ui.click(SUMMON_NEXT_PAGE)
            cur_frame = _capture_after(ui, prev_frame, timeout=2.8, min_diff=1.5)
            # 页码未变化说明已翻到最后一页
            if _frame_diff(cur_frame, prev_frame) < 1.5:
                break

    ui.click(MODAL_CLOSE)
    _capture_after(ui, cur_frame, timeout=2.5, min_diff=1.5)
    raise AutoSelectError(
        "契约兽列表中未找到目标 %s(%d)" % (catalog.canonical_name(summonee_base), summonee_base)
    )


def _apply_element_action(
    ui: Any,
    lineup_frame: np.ndarray,
    catalog: PetAvatarCatalog,
    action: Dict[str, Any],
    log: Callable[[str], None],
    force_click_zero: bool = False,
) -> bool:
    ui.click(SIDEBAR_COORDS[ITEM_ELEMENT])
    modal_frame = _capture_after(ui, lineup_frame, timeout=3.0, min_diff=2.0)

    caster_base = action.get("caster_base")
    target_base = action.get("target_base")
    if target_base is None:
        ui.click(MODAL_CLOSE)
        raise AutoSelectError("元能技缺少目标精灵")

    cur_frame, used_non_zero = _select_leading_pet(
        ui, modal_frame, catalog, caster_base, "元能技",
        peer_bases=action.get("peer_bases"),
        force_click_zero=force_click_zero,
        log=log,
    )
    hit = catalog.scan_avatar_roi(
        cur_frame,
        TRANSFORM_FORM_ROI,
        target_races=[target_base],
        scales=TRANSFORM_SCALES,
        include_skin_group=True,
        min_score=0.55,
    )
    if hit is None:
        ui.click(MODAL_CLOSE)
        _capture_after(ui, cur_frame, timeout=2.5, min_diff=1.5)
        raise AutoSelectError(
            "元能技阵型盘上未找到目标精灵 %s(%d)" % (catalog.canonical_name(target_base), target_base)
        )

    ui.click(hit["center"])
    _ensure_modal_closed(ui, lineup_frame, cur_frame)
    log("    元能技：%s → %s（坐标 %s，尺度 %dpx，匹配度 %.2f）" % (
        action.get("caster_name") or "元素师",
        action.get("target_name") or catalog.canonical_name(target_base),
        hit["center"],
        hit["scale"],
        hit["score"],
    ))
    return used_non_zero


def _apply_illusion_action(
    ui: Any,
    lineup_frame: np.ndarray,
    catalog: PetAvatarCatalog,
    action: Dict[str, Any],
    log: Callable[[str], None],
    force_click_zero: bool = False,
) -> bool:
    ui.click(SIDEBAR_COORDS[ITEM_ILLUSION])
    modal_frame = _capture_after(ui, lineup_frame, timeout=3.0, min_diff=2.0)

    caster_base = action.get("caster_base")
    cur_frame, used_non_zero = _select_leading_pet(
        ui, modal_frame, catalog, caster_base, "幻元技",
        peer_bases=action.get("peer_bases"),
        force_click_zero=force_click_zero,
        log=log,
    )

    attr_name = action.get("attr_name")
    attr_index = action.get("attr_index")
    chosen_idx: Optional[int] = None
    match_score: Optional[float] = None

    if attr_name is not None:
        attr_hits = catalog.match_attribute_slots(cur_frame, SELF_ATTR_BOXES, min_score=0.52, search_radius=12)
        candidates = [
            (idx, hit["score"]) for idx, hit in enumerate(attr_hits)
            if hit is not None and hit["attr_name"] == attr_name
        ]
        # 幻元技列表第 0 格是原属性（取消），优先选 1..11，若仅有 0 格匹配原属性则回退 0 格
        non_zero = [pair for pair in candidates if pair[0] != 0]
        picked = non_zero[0] if non_zero else (candidates[0] if candidates else None)
        if picked is not None:
            chosen_idx, match_score = picked

    if chosen_idx is None and isinstance(attr_index, int) and 0 <= attr_index + 1 < len(SELF_ATTR_CLICKS):
        chosen_idx = attr_index + 1

    if chosen_idx is None:
        ui.click(MODAL_CLOSE)
        _capture_after(ui, cur_frame, timeout=2.5, min_diff=1.5)
        raise AutoSelectError("幻元技面板上未找到属性 %r" % (attr_name or attr_index))

    ui.click(SELF_ATTR_CLICKS[chosen_idx])
    _ensure_modal_closed(ui, lineup_frame, cur_frame)
    score_note = "，匹配度 %.2f" % match_score if match_score is not None else ""
    log("    幻元技：%s → %s（按钮 #%d%s）" % (
        action.get("caster_name") or "幻元施法者",
        attr_name or ("属性下标 %d" % attr_index),
        chosen_idx + 1,
        score_note,
    ))
    return used_non_zero


def _hero_rect_click_points(n_heroes: int) -> List[Tuple[int, int]]:
    """`SelectSoloPetRect`（2..4 名超级英雄）卡片点击点：跳过首个已知误选位置，兼顾左对齐与居中排版。"""
    y = _HERO_RECT_CLICK_Y
    if n_heroes == 2:
        xs = (577, 394, 228)
    elif n_heroes == 3:
        xs = (494, 659, 559, 394, 329, 228)
    else:
        xs = (394, 559, 725, 494, 659, 329, 228)
    return [(x, y) for x in xs]


def _hero_sidebar_match(
    frame: np.ndarray,
    catalog: PetAvatarCatalog,
    competing_races: Sequence[int],
) -> Optional[Dict[str, Any]]:
    return catalog.match_slot(
        frame,
        HERO_SIDEBAR_BOX,
        candidate_races=competing_races,
        include_skin_group=True,
        min_score=0.52,
    )


def _apply_hero_action(
    ui: Any,
    lineup_frame: np.ndarray,
    catalog: PetAvatarCatalog,
    action: Dict[str, Any],
    log: Callable[[str], None],
    force_click_zero: bool = False,
) -> bool:
    hero_base = action.get("hero_base")
    hero_peers = [int(b) for b in (action.get("hero_peers") or ())]
    hero_name = action.get("hero_name") or (
        catalog.canonical_name(hero_base) if isinstance(hero_base, int) else "超级英雄"
    )
    if hero_base is None:
        if len(hero_peers) >= 2:
            raise AutoSelectError("英雄技：场上有多个超级英雄且未能确定目标英雄技(%s)" % action.get("skill_id"))
        return False

    if not catalog.avatar_fids_for(hero_base, include_skin_group=True):
        if len(hero_peers) <= 1:
            log("    英雄技：本地缺少 %s(%d) 头像，场内无其他超级英雄，保持默认" % (hero_name, hero_base))
            return False
        raise AutoSelectError(
            "英雄技：本地缺少 %s(%d) 头像且场上有多个超级英雄，请先同步 web/assets/official/peticon/"
            % (hero_name, hero_base)
        )

    competing = [
        b for b in sorted({int(hero_base), *hero_peers})
        if catalog.avatar_fids_for(b, include_skin_group=True)
    ] or [int(hero_base)]

    initial_hit = _hero_sidebar_match(lineup_frame, catalog, competing)
    if initial_hit is not None and initial_hit.get("base_race_id") == hero_base:
        log("    英雄技：已启用 %s（侧栏识别 %.2f）" % (hero_name, initial_hit["score"]))
        return False

    ui.click(SIDEBAR_COORDS[ITEM_HERO])
    modal_frame = _capture_after(ui, lineup_frame, timeout=2.5, min_diff=2.0)
    if _frame_diff(modal_frame, lineup_frame) < 2.0:
        if len(hero_peers) >= 2:
            raise AutoSelectError("英雄技：未弹出多超级英雄选择面板，无法切换至 %s(%d)" % (hero_name, hero_base))
        return False

    # N > 4 时为 5x2 方形头像盘（SelectSoloPetSq），可直接头像识别定位并一步点击
    sq_hits = catalog.match_slots(
        modal_frame,
        HERO_SQ_ICON_BOXES,
        candidate_races=competing,
        include_skin_group=True,
        min_score=0.52,
    )
    sq_matched = [
        (idx, hit) for idx, hit in enumerate(sq_hits)
        if hit is not None and hit.get("base_race_id") == hero_base
    ]
    if sq_matched:
        idx, best_hit = max(sq_matched, key=lambda pair: pair[1]["score"])
        ui.click(HERO_SQ_CLICK_POINTS[idx])
        _ensure_modal_closed(ui, lineup_frame, modal_frame)
        log("    英雄技：已选择 %s（网格 #%d 格，匹配度 %.2f）" % (hero_name, idx + 1, best_hit["score"]))
        return False

    # 2..4 名超级英雄为矩形立绘盘（SelectSoloPetRect），逐卡点选并回读左侧英雄技小头像校验
    cur_lineup = lineup_frame
    cur_modal = modal_frame
    need_reopen = False
    for pt in _hero_rect_click_points(len(hero_peers)):
        if need_reopen:
            ui.click(SIDEBAR_COORDS[ITEM_HERO])
            cur_modal = _capture_after(ui, cur_lineup, timeout=2.5, min_diff=2.0)
            if _frame_diff(cur_modal, cur_lineup) < 2.0:
                break
            need_reopen = False

        ui.click(pt)
        after = _capture_after(ui, cur_modal, timeout=0.6, min_diff=2.0)
        if _frame_diff(after, cur_modal) < 2.0:
            continue
        cur_lineup = after
        hit = _hero_sidebar_match(cur_lineup, catalog, competing)
        if hit is not None and hit.get("base_race_id") == hero_base:
            log("    英雄技：已切换至 %s（侧栏校验 %.2f）" % (hero_name, hit["score"]))
            return False
        need_reopen = True

    if not need_reopen:
        ui.click(HERO_RECT_MODAL_CLOSE)
        _capture_after(ui, cur_modal, timeout=1.5, min_diff=1.5)
    raise AutoSelectError("英雄技：多超级英雄选择面板中未找到 %s(%d)" % (hero_name, hero_base))


def apply_auto_select(
    ui: Any,
    side: str,
    spec: Dict[str, Any],
    code: Optional[str] = None,
    catalog: Optional[PetAvatarCatalog] = None,
    exp_name: Optional[str] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, int]:
    """打开 `side` 阵型配置面板并自动完成 英雄技 / 契约兽 / 元能技 / 幻元技 的点击选择。"""
    if side not in SIDES:
        raise ValueError("未知阵营 %r" % side)
    out_log = log or (lambda _msg: None)
    cat = catalog or PetAvatarCatalog.load_default()
    plan = resolve_side_actions(spec, code, cat)

    total = sum(len(v) for v in plan.values())
    if total == 0:
        out_log("  自动选技：[%s] 没有需要点击的契约兽/元能技/幻元技，跳过" % side_label(side))
        return {ITEM_CONTRACT: 0, ITEM_ELEMENT: 0, ITEM_ILLUSION: 0}

    prefix = "%s · " % exp_name if exp_name else ""
    out_log("  自动选技：%s打开【%s】配置面板（共 %d 项）" % (prefix, side_label(side), total))
    ui.enter_lineup(side)
    try:
        lineup_frame = ui.capture()
        counts = {ITEM_CONTRACT: 0, ITEM_ELEMENT: 0, ITEM_ILLUSION: 0}
        if plan[ITEM_HERO] or ITEM_HERO in (spec.get("items") or ()):
            counts[ITEM_HERO] = 0
        for item, runner in (
            (ITEM_HERO, _apply_hero_action),
            (ITEM_CONTRACT, _apply_contract_action),
            (ITEM_ELEMENT, _apply_element_action),
            (ITEM_ILLUSION, _apply_illusion_action),
        ):
            saw_non_zero = False
            for action in plan[item]:
                used_non_zero = runner(
                    ui, lineup_frame, cat, action, out_log, force_click_zero=saw_non_zero,
                )
                saw_non_zero = saw_non_zero or used_non_zero
                counts[item] = counts.get(item, 0) + 1
                lineup_frame = ui.capture()
        return counts
    finally:
        ui.ensure_setup()
