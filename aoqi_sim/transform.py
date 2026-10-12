# -*- coding: utf-8 -*-
"""转换技配置（官方 `TransformSkillConfig`）：元素技、赋能技与**幻元技**的唯一规则来源。

官方类 `TransformSkillConfig.DATA` 是 `{技能号: TransformSkillDefine(...)}`，
`TransformSkillDefine(id, 名称, 说明, 效果说明, 效果列表, 目标效果列表, 类型)`：

- 类型 `0` = 元素技（`ELEMENT_SKILL`，效果串 `ARR_RACE_TYPE:<属性>:ALL:`，目标全体）；
- 类型 `1` = 赋能技（`ENERGIZE_SKILL`，效果串 `ENERGIZE::ALL:`）；
- 类型 `2` = **幻元技**（`SELF_ELEMENT_SKILL`，效果串 `SELF_RACE_TYPE:<属性>:SELF:`，作用于自身）。

类型 2 的「效果列表」就是**可选属性列表**，列表下标就是阵型代码 / 对手 `tsd` 里写的 `i`
（例：黑金昆吾 507560 选神水 → `s: [{p: <格>, i: 1}]`）。因此这里只做**纯解析**：

- `parse_transform_table(data)`：`DATA` → `{技能号(int): {id, name, desc, type, effects, attributes}}`，
  `attributes` 按配置顺序保留（只有类型 2 有属性列表，其余为空）；
- `self_element_skill_of(src, race_id)`：按图鉴 `transformSkillNo` 找类型 2 的配置（皮肤自己的
  记录优先，缺失再看 `groupRaceId` 本体）；
- `self_element_attribute(src, skill_id, index)`：下标 → 属性编号（越界返回 None）。

**不写死任何技能号或属性表**：幻元技持有者一律按图鉴 `transformSkillNo` 判定，属性候选一律从
官方配置读（规格 2026-10-12 第 4 节禁止 raceId 特判）。
"""
import logging

from aoqi_client.extract import _classes
from aoqi_client.avm import evaluate_cinit

_LOG = logging.getLogger(__name__)

# 官方类型编号：0 元素技、1 赋能技、2 幻元技（作用于自身）
ELEMENT_SKILL = 0
ENERGIZE_SKILL = 1
SELF_ELEMENT_SKILL = 2

# 转换技效果串前缀
ARR_RACE_TYPE_PREFIX = "ARR_RACE_TYPE:"
SELF_RACE_TYPE_PREFIX = "SELF_RACE_TYPE:"


class TransformConfigError(Exception):
    """转换技配置缺失或结构不认识；调用方按降级原则记 warning，不得回退写死的表。"""


def transform_config_data(formationservice_swf, constants=None):
    """从 formationservice 资源取出 `TransformSkillConfig.DATA` 原始常量表。

    `constants` 传入既有实现（`sources.class_constants`）时走它；不传时用同一套 AVM cinit 求值
    （三行等价实现，仅为避免 `sources → transform → sources` 的循环导入）。
    """
    loader = constants or _class_constants
    result = loader(formationservice_swf, "TransformSkillConfig")
    if not isinstance(result, dict) or not isinstance(result.get("DATA"), dict):
        raise TransformConfigError("TransformSkillConfig 里没有 DATA 表")
    return result["DATA"]


def _class_constants(swf_bytes, name):
    """与 `sources.class_constants` 等价的兜底实现（同一份 `_classes` + cinit 求值）。"""
    for abc, cname, cl in _classes(swf_bytes):
        if cname == name:
            return evaluate_cinit(abc, cl["cinit"])
    raise TransformConfigError("资源中没有找到类 %s" % name)


def _define_args(row):
    """`TransformSkillDefine(...)` 的 7 个参数；结构不认识时返回 None。"""
    args = getattr(row, "args", None)
    if not isinstance(args, list) or len(args) < 7:
        return None
    return args


def _int_of(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def self_element_attributes(effects):
    """效果串列表 → 幻元技可选属性编号列表（按配置顺序，下标就是阵型代码里的 `i`）。

    只认 `SELF_RACE_TYPE:<属性>:SELF:`；元素技的 `ARR_RACE_TYPE:<属性>:ALL:` **不是**幻元技，
    它用的是「参数 + 10000」的另一套转换（`TransformAttriuteEffect`），不能共用。
    """
    attributes = []
    for effect in effects or ():
        text = str(effect or "")
        if not text.startswith(SELF_RACE_TYPE_PREFIX):
            continue
        parts = text.split(":")
        if len(parts) < 4 or parts[2] != "SELF":
            continue
        number = _int_of(parts[1])
        if number is not None and number not in attributes:
            attributes.append(number)
    return attributes


def element_attribute_of_effects(effects):
    """效果串列表 → 元素技固定转换的目标属性编号字符串（如 '27'）。

    只认 `ARR_RACE_TYPE:<属性编号>:ALL:` 前缀且第 3 段（下标 2）是 'ALL'。
    找不到或不认识时返回 None。
    """
    for effect in effects or ():
        text = str(effect or "")
        if not text.startswith(ARR_RACE_TYPE_PREFIX):
            continue
        parts = text.split(":")
        if len(parts) >= 3 and parts[2] == "ALL":
            raw = parts[1].strip()
            if raw:
                return raw
    return None


def parse_transform_table(data):
    """`TransformSkillConfig.DATA` → `{技能号(int): {id, name, desc, type, effects, attributes}}`。

    一行都解析不出时抛 `TransformConfigError`（不能静默当作配置已生效而回退写死的表）。
    """
    rows = {}
    for raw_id, row in (data or {}).items():
        args = _define_args(row)
        if args is None:
            continue
        skill_id = _int_of(args[0]) if _int_of(args[0]) is not None else _int_of(raw_id)
        if skill_id is None:
            continue
        effects = [str(x) for x in (args[4] if isinstance(args[4], list) else [])]
        rows[skill_id] = {"id": skill_id, "name": str(args[1] or ""), "desc": str(args[2] or ""),
                          "type": _int_of(args[6]), "effects": effects,
                          "attributes": self_element_attributes(effects)}
    if not rows:
        raise TransformConfigError("TransformSkillConfig.DATA 里没有一行可解析")
    return rows


def extract_transform_skills(formationservice_swf, constants=None):
    """formationservice SWF → `transform_skills` 表；解析失败抛 `TransformConfigError`。"""
    return parse_transform_table(transform_config_data(formationservice_swf, constants))


def transform_skill(src, skill_id):
    """技能号 → 配置项；没有配置表或找不到时返回 None。"""
    table = (src or {}).get("transform_skills") or {}
    if skill_id in (None, "", 0, "0"):
        return None
    try:
        number = int(skill_id)
    except (TypeError, ValueError):
        return None
    item = table.get(number)
    if item is None:
        item = table.get(str(number))
    return item if isinstance(item, dict) else None


def transform_type(src, skill_id):
    """技能号 → 官方类型（0/1/2）；不在配置里返回 None（调用方按旧口径处理）。"""
    item = transform_skill(src, skill_id)
    return item["type"] if item else None


def _pet_of(src, race_id):
    try:
        number = int(race_id)
    except (TypeError, ValueError):
        return None
    dictionary = (src or {}).get("dictionary") or {}
    pet = dictionary.get(str(number))
    if pet is None:
        pet = dictionary.get(number)
    return pet if isinstance(pet, dict) else None


def self_element_skill_of(src, race_id):
    """图鉴一条记录的**幻元技**配置（官方类型 2）；没有则返回 None。

    按 `transformSkillNo` 判定，皮肤**自己的记录优先**，缺失再看 `groupRaceId` 本体。
    配置表缺失、或该技能号不是类型 2 时返回 None（调用方不得凭编号猜）。
    """
    pet = _pet_of(src, race_id)
    if pet is None:
        return None
    item = _self_element_of_pet(src, pet)
    if item is not None:
        return item
    base = _pet_of(src, pet.get("groupRaceId"))
    if base is None or base is pet:
        return None
    return _self_element_of_pet(src, base)


def _self_element_of_pet(src, pet):
    if not pet.get("transformSkillNo"):
        return None
    item = transform_skill(src, pet.get("transformSkillNo"))
    if item is None or item.get("type") != SELF_ELEMENT_SKILL:
        return None
    return item


def self_element_skill_no(src, race_id):
    """图鉴一条记录的幻元技技能号；没有则 None（供 `/api/catalog` 直接用）。"""
    item = self_element_skill_of(src, race_id)
    return item["id"] if item else None


def self_element_attribute(src, skill_id, index):
    """幻元技下标 → 属性编号；技能不是幻元技、下标缺失或越界时返回 None。"""
    item = transform_skill(src, skill_id)
    if item is None or item.get("type") != SELF_ELEMENT_SKILL:
        return None
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        return None
    attributes = item.get("attributes") or []
    return attributes[index] if index < len(attributes) else None


def self_element_skill_ids(src):
    """官方配置里全部**幻元技**（类型 2）的技能号集合；配置缺失时为空集合。

    前端与后端共用这一份判定，不写死技能号（规格 2026-10-12 第 3.3 / 4 节）。
    """
    table = (src or {}).get("transform_skills") or {}
    out = set()
    for skill_id, item in table.items():
        if isinstance(item, dict) and item.get("type") == SELF_ELEMENT_SKILL:
            number = _int_of(item.get("id", skill_id))
            if number is not None:
                out.add(number)
    return out


def self_element_holders(src):
    """幻元技 → 持有它的**本体** raceId 列表（`/api/element-skills` 给前端筛选用）。

    皮肤按 `groupRaceId` 归到本体；同一本体只出现一次，列表按 raceId 升序。
    """
    table = (src or {}).get("transform_skills") or {}
    if not table:
        return {}
    out = {}
    for key, pet in ((src or {}).get("dictionary") or {}).items():
        if not isinstance(pet, dict):
            continue
        item = _self_element_of_pet(src, pet)
        if item is None:
            continue
        try:
            base = int(pet.get("groupRaceId") or pet.get("raceId") or key)
        except (TypeError, ValueError):
            continue
        holders = out.setdefault(item["id"], set())
        holders.add(base)
    return dict((skill_id, sorted(races)) for skill_id, races in out.items())


def element_skill_of(src, race_id):
    """图鉴一条记录的元素技/赋能技配置（官方类型 0 或 1）；没有则返回 None。

    按 `transformSkillNo` 判定，皮肤自己的记录优先，缺失再看 `groupRaceId` 本体。
    配置表缺失、或该技能号不是类型 0/1 时返回 None。
    """
    pet = _pet_of(src, race_id)
    if pet is None:
        return None
    item = _element_skill_of_pet(src, pet)
    if item is not None:
        return item
    base = _pet_of(src, pet.get("groupRaceId"))
    if base is None or base is pet:
        return None
    return _element_skill_of_pet(src, base)


def _element_skill_of_pet(src, pet):
    if not pet.get("transformSkillNo"):
        return None
    item = transform_skill(src, pet.get("transformSkillNo"))
    if item is None or item.get("type") not in (ELEMENT_SKILL, ENERGIZE_SKILL):
        return None
    return item


def element_skill_no(src, race_id):
    """图鉴一条记录的元素技/赋能技技能号；没有则 None（供 `/api/catalog` 直接用）。"""
    item = element_skill_of(src, race_id)
    return item["id"] if item else None


def element_skill_attribute(src, skill_id):
    """技能号 → 官方类型 0 元素技转换属性编号字符串（如 '27'）。

    技能号是类型 0 时解析效果串；类型 1、类型 2、不在配置、效果串不认识时返回 None。
    """
    item = transform_skill(src, skill_id)
    if item is None or item.get("type") != ELEMENT_SKILL:
        return None
    return element_attribute_of_effects(item.get("effects"))


def element_skill_holders(src):
    """元素技/赋能技 → 持有它的**本体** raceId 列表（`/api/element-skills` 给前端筛选用）。

    皮肤按 `groupRaceId` 归到本体；同一本体只出现一次，列表按 raceId 升序。
    只收类型 0/1，皮肤归本体去重。
    """
    table = (src or {}).get("transform_skills") or {}
    if not table:
        return {}
    out = {}
    for key, pet in ((src or {}).get("dictionary") or {}).items():
        if not isinstance(pet, dict):
            continue
        item = _element_skill_of_pet(src, pet)
        if item is None:
            continue
        try:
            base = int(pet.get("groupRaceId") or pet.get("raceId") or key)
        except (TypeError, ValueError):
            continue
        holders = out.setdefault(item["id"], set())
        holders.add(base)
    return dict((skill_id, sorted(races)) for skill_id, races in out.items())


def load_transform_skills(files, notes=None, constants=None):
    """可选配置表：资源缺失或解析失败时记 warning 并返回 None（降级原则，不回退写死的表）。

    `notes` 传入列表时追加一条 `{status, reason, rows}`，供来源清单记录提取状态；
    `constants` 由 `sources.load_sources` 传既有的 `class_constants`（同一套常量求值器）。
    """
    if "formationservice" not in files:
        _LOG.warning("转换技配置资源缺失（formationservice），元素技/赋能技/幻元技都按旧口径处理")
        if notes is not None:
            notes.append({"status": "资源缺失", "reason": "formationservice 资源缺失", "rows": None})
        return None
    try:
        table = extract_transform_skills(files["formationservice"], constants)
        if notes is not None:
            notes.append({"status": "已提取", "reason": None, "rows": len(table)})
        return table
    except Exception as exc:                                   # noqa: BLE001 - 可选表，失败降级
        _LOG.warning("转换技配置解析失败，元素技/赋能技/幻元技都按旧口径处理：%s", exc)
        if notes is not None:
            notes.append({"status": "解析失败", "reason": str(exc), "rows": None})
        return None
