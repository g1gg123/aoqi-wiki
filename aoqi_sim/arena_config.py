"""排行榜守阵详情的官方配置：阵型加成文字、技能名称、本体名与逐只精灵配置。

规格 `docs/research/2026-10-18-排行榜守阵详情配置-规格.md`。本模块只做纯函数，不碰网络与文件：
`equipment_fn`/`skills_fn` 由 webserver 传入（`webserver._equipment`、`webserver._skills`），
避免这里反向导入 webserver；测试里可以传假函数。
拿不到的字段一律 null + `unknown` 里的中文原因，不回退写死的表、不伪造。
"""
import json
import logging
import os
import threading

from aoqi_client.formation_code import base_race_of
from aoqi_client.panel import PanelError
from aoqi_client.progression import decode_shenjue

# 与 `aoqi_sim.lineup.carry_kind` 是同一个函数（lineup 从 carry 重新导出），这里取定义处
from .carry import carry_kind
from .inputs import _parse_transform_segments
from .jobs import display_jobs, element_name
from .model import PANEL_KEYS
from .sources import panel_from_raw
from .transform import transform_skill

_LOG = logging.getLogger(__name__)

# 元能技（转换技）官方类型 → 显示名；不在表里时按「类型未知」处理
TRANSFORM_TYPE_NAMES = {0: "元素技", 1: "赋能技", 2: "幻元技"}
UNKNOWN_TRANSFORM_TYPE = "元能技（类型未知）"
PANEL_SOURCE = "按养成编码计算（种族值 + 天赋 + 源兽神觉 + 星神/元魂/星轮）"
FORMATIONSERVICE_LABEL = "FormationAffixAttributeConfig"


# ---------------------------------------------------------------- 小工具

def _int_of(value):
    """尽量转 int；转不了返回 None（AMF3 解出的数字常是 float）。与 `arena._as_int` 同口径。"""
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


def _positive(value):
    """正数才算有效技能号/实例 ID（0 与 -1 都是「没有」）。"""
    number = _int_of(value)
    return number if number is not None and number > 0 else None


def _split_ids(ps):
    """`cf.ps`（`#` 分隔的 9 个实例 ID，0 表示空格）→ [int|None, ...]；格式不对返回 None。"""
    if not isinstance(ps, str):
        return None
    parts = ps.split("#")
    if len(parts) != 9:
        return None
    ids = []
    for part in parts:
        text = part.strip()
        if not text:
            ids.append(None)
            continue
        try:
            ids.append(int(text))
        except ValueError:
            return None
    return ids


def _pet_record(dictionary, race_id):
    """图鉴记录：键可能是字符串也可能是整数，两种都试。"""
    if race_id is None:
        return None
    table = dictionary or {}
    record = table.get(str(race_id))
    if record is None:
        record = table.get(race_id)
    return record if isinstance(record, dict) else None


def _records_by_id(dictionary):
    """图鉴 → `{int raceId: 记录}`（按 `formation_code.race_info` 的口径补 raceId 字段）。"""
    out = {}
    for key, record in (dictionary or {}).items():
        if not isinstance(record, dict):
            continue
        race_id = _int_of(record.get("raceId"))
        if race_id is None:
            race_id = _int_of(key)
        if race_id is None:
            continue
        normalized = dict(record)
        normalized["raceId"] = race_id
        out[race_id] = normalized
    return out


def _records_of(item):
    """守阵 `item["pets"]`（`cl[]`）→ `{实例 id: 记录}`。"""
    out = {}
    for record in (item or {}).get("pets") or []:
        if not isinstance(record, dict):
            continue
        instance_id = _int_of(record.get("id"))
        if instance_id is not None:
            out[instance_id] = record
    return out


# ---------------------------------------------------------------- 官方阵型加成表

def parse_formation_affixes(defines):
    """`FormationAffixAttributeConfig.defines` → `{档位(int): {"id", "name", "desc"}}`。

    `defines` 是若干 `aoqi_client.avm.Call`，`args == [id, name, desc]`。
    某一行结构不认识（没有 args、args 不足 3 个、id 不是整数）就跳过那一行并记 warning。
    """
    out = {}
    for index, row in enumerate(defines or ()):
        args = getattr(row, "args", None)
        if not isinstance(args, (list, tuple)) or len(args) < 3:
            _LOG.warning("阵型加成表第 %d 行结构不认识，已跳过：%r", index, row)
            continue
        affix_id = _int_of(args[0])
        if affix_id is None:
            _LOG.warning("阵型加成表第 %d 行的档位不是整数，已跳过：%r", index, args[0])
            continue
        out[affix_id] = {"id": affix_id, "name": str(args[1] or ""), "desc": str(args[2] or "")}
    return out


def parse_qc_buffs(rows):
    """`QCBuffConfig.BUFF_DETAIL` → `{id(int): {"id", "name", "desc", "handler"}}`。

    当前版本是**普通对象列表**（每行 `{"id", "name", "describe", "handler"}`，规格 2026-10-26 第 6.2 节）；
    兼容 `args == [id, name, describe, handler]` 的 `Call` 行。其余结构、id 不是整数的行跳过并记 warning；
    id 重复时保留首次。
    """
    out = {}
    for index, row in enumerate(rows or ()):
        args = getattr(row, "args", None)
        if isinstance(row, dict):
            values = [row.get("id"), row.get("name"), row.get("describe"), row.get("handler")]
        elif isinstance(args, (list, tuple)) and len(args) >= 4:
            values = list(args[:4])
        else:
            _LOG.warning("排位防御之力表第 %d 行结构不认识，已跳过：%r", index, row)
            continue
        buff_id = _int_of(values[0])
        if buff_id is None:
            _LOG.warning("排位防御之力表第 %d 行的 id 不是整数，已跳过：%r", index, values[0])
            continue
        if buff_id in out:
            _LOG.warning("排位防御之力表第 %d 行的 id %s 重复，保留首次", index, buff_id)
            continue
        out[buff_id] = {"id": buff_id, "name": str(values[1] or ""), "desc": str(values[2] or ""),
                        "handler": _int_of(values[3])}
    return out


# ---------------------------------------------------------------- 本体与技能

def base_race(dictionary, race_id):
    """raceId → 本体 raceId：沿图鉴 `groupRaceId` 链走到根；图鉴里查不到时原样返回。"""
    number = _int_of(race_id)
    if number is None:
        return race_id
    return base_race_of(_records_by_id(dictionary), number)


def skill_info(src, skill_id):
    """技能号 → `{"id", "name", "desc"}`；号为空或 ≤0 返回 None，查不到时 name 为 None。"""
    number = _int_of(skill_id)
    if number is None or number <= 0:
        return None
    table = (src or {}).get("skills") or {}
    item = table.get(str(number))
    if item is None:
        item = table.get(number)
    if not isinstance(item, dict):
        return {"id": number, "name": None, "desc": ""}
    return {"id": number, "name": item.get("name") or None, "desc": item.get("desc") or ""}


def _target_row(skill_id, entry, by_id, warnings):
    """元能技一段的一个目标：`entry["key"]` 是精灵实例 id（`cf.tsd` 的口径）。"""
    instance_id = entry.get("key")
    record = (by_id or {}).get(instance_id) if instance_id is not None else None
    if record is None:
        warnings.append("元能技 %s 的目标实例 %s 不在守阵里" % (skill_id, entry.get("raw_key")))
        return {"instance_id": instance_id, "slot": None, "name": None, "base_name": None,
                "index": entry.get("index"), "attribute": None}
    return {"instance_id": instance_id,
            "slot": record.get("slot"),
            "name": record.get("name") if record.get("name") is not None else record.get("n"),
            "base_name": record.get("base_name"),
            "index": entry.get("index"), "attribute": None}


def transform_info(src, tsd, by_id):
    """`cf.tsd` → 元能技段列表；返回 `(segments, warnings)`。

    - 技能号、名称/说明优先取 `src["transform_skills"]`（`transform.transform_skill`），没有再取 `src["skills"]`；
    - `type` 取官方配置的 0/1/2（元素技/赋能技/幻元技）；不在表里写 None + 「元能技（类型未知）」；
    - `targets[].slot` 是实例在 `cf.ps` 里的下标（同格附属取主人的格），找不到写 name=null + warning；
    - 幻元技的 `attribute` 取官方属性的第 `index` 项（越界 → None），其余类型为 None。
    """
    warnings = []
    segments = []
    for segment in _parse_transform_segments(tsd):
        skill_id = segment.get("skill_id")
        item = transform_skill(src, skill_id)
        attributes = []
        if item:
            name, desc = item.get("name") or None, item.get("desc") or ""
            skill_type = _int_of(item.get("type"))
            attributes = item.get("attributes") or []
        else:
            info = skill_info(src, skill_id) or {}
            name, desc, skill_type = info.get("name"), info.get("desc") or "", None
        targets = [_target_row(skill_id, entry, by_id, warnings) for entry in segment.get("entries") or []]
        if skill_type == 2:
            for target in targets:
                index = target.get("index")
                value = None
                if isinstance(index, int) and 0 <= index < len(attributes):
                    value = attributes[index]
                if value is not None:
                    # 属性编号 → 中文名；官方属性表没有的编号保留编号（不猜名字）
                    text = element_name(value)
                    value = text if text is not None else value
                target["attribute"] = value
        segments.append({"id": skill_id, "name": name, "desc": desc, "type": skill_type,
                         "type_name": TRANSFORM_TYPE_NAMES.get(skill_type, UNKNOWN_TRANSFORM_TYPE),
                         "targets": targets})
    return segments, warnings


# ---------------------------------------------------------------- 逐只精灵配置

def _sacred_head(code):
    """源兽神觉编码 `源兽ID#星级方案#阶级方案|星级:阶级` → 「|」前的头部段。"""
    if not code:
        return ""
    return str(code).split("|")[0]


def _panel_of(src, record):
    """养成编码 → 面板（只保留 `model.PANEL_KEYS` 这些键）；返回 `(panel, warnings)`。"""
    panel, warnings = panel_from_raw(src, record)
    if panel is None:
        return None, list(warnings or [])
    return {key: panel[key] for key in PANEL_KEYS if key in panel}, list(warnings or [])


def pet_config(src, record, slot, role, carry, catalog_items, equipment_fn, skills_fn):
    """一只精灵的配置（规格 4.4）：身份、本体名、面板、养成、技能与拿不到的字段原因。"""
    src = src or {}
    record = record or {}
    unknown = {}
    warnings = []
    dictionary = src.get("dictionary") or {}
    instance_id = _int_of(record.get("id"))
    race_id = _int_of(record.get("r"))
    pet = _pet_record(dictionary, race_id)
    base_id = race_id
    base_name = None
    if race_id is None:
        unknown["race_id"] = "守阵记录里没有 raceId"
    elif pet is None:
        unknown["base_name"] = "图鉴里没有 raceId %s 的记录，无法给出本体名" % race_id
    else:
        base_id = base_race(dictionary, race_id)
        base_pet = _pet_record(dictionary, base_id)
        base_name = str((base_pet or {}).get("orgName") or "") or None
        if base_name is None:
            unknown["base_name"] = "图鉴记录 raceId %s 没有 orgName" % base_id

    element = None
    element_text = None
    if pet is None:
        unknown["element"] = "图鉴里没有该 raceId 的记录，拿不到属性"
    else:
        element = _int_of(pet.get("attributes"))
        if element is None:
            unknown["element"] = "图鉴记录没有 attributes"
        else:
            element_text = element_name(element)
            if element_text is None:
                unknown["element_name"] = "属性编号 %s 没有中文名（官方属性表未收录）" % element

    jobs_text = None
    if pet is None:
        unknown["jobs"] = "图鉴里没有该 raceId 的记录，拿不到职业"
    else:
        shown = display_jobs(pet.get("job"), src.get("job_types"))
        parts = []
        if shown.get("base"):
            parts.append(shown["base"])
        parts.extend(shown.get("special_names") or [])
        jobs_text = "、".join(parts) or None
        if jobs_text is None:
            unknown["jobs"] = "图鉴 job 字段 %r 解析不出职业" % pet.get("job")
        elif not shown.get("known"):
            unknown["jobs.known"] = "图鉴 job 字段 %r 里有官方职业表没有的编号" % pet.get("job")

    panel = None
    try:
        panel, panel_warnings = _panel_of(src, record)
        warnings.extend(panel_warnings)
        if panel is None:
            unknown["panel"] = "养成编码不完整，无法计算面板：面板计算没有返回值"
    except (PanelError, KeyError, ValueError, TypeError, AttributeError) as exc:
        unknown["panel"] = "养成编码不完整，无法计算面板：%s" % exc
    except Exception as exc:                                   # noqa: BLE001 - 单只失败不影响其他精灵
        unknown["panel"] = "养成编码不完整，无法计算面板：%s" % exc

    codes = {"stargod": record.get("sgs"), "astrolabe": record.get("astrolabe"),
             "badge": record.get("badge"), "sacred": _sacred_head(record.get("shenjue"))}
    equipment = equipment_fn(src, codes, catalog_items, unknown)
    if not isinstance(equipment, dict):
        equipment = {"stargod": [], "astrolabe": [], "badge": [], "sacred": None}
    try:
        sacred, sacred_warnings = decode_shenjue(record.get("shenjue"), src.get("cfg"))
    except Exception as exc:                                   # noqa: BLE001 - 源兽神觉缺失只影响这一项
        sacred, sacred_warnings = None, []
        unknown["equipment.sacred"] = "源兽神觉配置不可用，无法解析编号：%s" % exc
    warnings.extend(sacred_warnings or [])
    if sacred:
        equipment["sacred"] = {"id": sacred["id"], "name": sacred.get("name"),
                               "star_level": sacred.get("star_level"),
                               "stage_level": sacred.get("stage_level"),
                               "effect": sacred.get("effect") or ""}
        unknown.pop("equipment.sacred.name", None)
    else:
        # 编号 0 = 没有源兽（不算未知）；编码格式错误时把解析警告写成未知原因
        equipment["sacred"] = None
        unknown.pop("equipment.sacred.name", None)
        if sacred_warnings and "equipment.sacred" not in unknown:
            unknown["equipment.sacred"] = "；".join(sacred_warnings)

    if pet is None:
        skills = None
        unknown["skills"] = "图鉴里没有该 raceId 的记录，拿不到技能"
    else:
        skills = skills_fn(src, pet, unknown)

    if role == "同格附属" and not carry:
        unknown["carry_kind"] = "官方携带配置里没有这对主人与附属"
    return {"instance_id": instance_id, "slot": slot, "role": role, "carry_kind": carry,
            "race_id": race_id, "name": record.get("n") or "", "custom_name": record.get("customName") or "",
            "base_race_id": base_id, "base_name": base_name,
            "is_skin": bool(base_id is not None and race_id is not None and base_id != race_id),
            "element": element, "element_name": element_text, "jobs": jobs_text,
            "level": _int_of(record.get("lv")), "power": _int_of(record.get("zdl")),
            "panel": panel, "panel_source": PANEL_SOURCE,
            "equipment": equipment, "skills": skills,
            "unknown": unknown, "warnings": warnings}


def _failed_pet(record, instance_id, slot, role, carry, exc):
    """单只精灵配置抛错时的占位条目：只写拿得到的身份信息 + 中文原因。"""
    return {"instance_id": instance_id, "slot": slot, "role": role, "carry_kind": carry,
            "race_id": _int_of((record or {}).get("r")), "name": (record or {}).get("n") or "",
            "custom_name": (record or {}).get("customName") or "", "base_race_id": None,
            "base_name": None, "is_skin": False, "element": None, "element_name": None, "jobs": None,
            "level": _int_of((record or {}).get("lv")), "power": _int_of((record or {}).get("zdl")),
            "panel": None, "panel_source": PANEL_SOURCE, "equipment": None, "skills": None,
            "unknown": {"config": "该只精灵的配置计算失败：%s" % exc}, "warnings": []}


# ---------------------------------------------------------------- 详情配置

def _affix_config(src, addpi, unknown):
    """阵型加成档位 → `{"id", "desc", "source"}`；表为 None 时不回退写死的文字。"""
    table = (src or {}).get("formation_affixes")
    if addpi is None:
        unknown["affix"] = "守阵记录里没有阵型加成档位 addpi"
        return {"id": None, "desc": None, "source": None}
    if not 0 <= addpi <= 9:
        unknown["affix"] = "阵型加成档位 %s 不是 0–9 的整数" % addpi
        return {"id": addpi, "desc": None, "source": None}
    if table is None:
        unknown["affix"] = "官方阵型加成表不可用（formationservice 缺失或解析失败）"
        return {"id": addpi, "desc": None, "source": None}
    row = table.get(addpi)
    if row is None:
        row = table.get(str(addpi))
    if not isinstance(row, dict):
        unknown["affix"] = "官方阵型加成表里没有第 %s 档" % addpi
        return {"id": addpi, "desc": None, "source": None}
    return {"id": addpi, "desc": row.get("desc"), "source": "官方 %s" % FORMATIONSERVICE_LABEL}


def _skill_config(src, skill_id, unknown, where):
    """英雄技/通灵技：号为空或 ≤0 → None；查不到名称 → name=null + unknown 原因。"""
    info = skill_info(src, skill_id)
    if info is None:
        return None
    if not info.get("name"):
        unknown[where] = "官方技能表里没有技能 %s（或没有名称）" % info["id"]
    return info


def _defense_buff_config(src, buff_id, unknown):
    """守阵的防御之力（排位 `16_6_2` 顶层 `bi`）→ `{"id", "name", "desc", "source"}`。

    表为 None 或没有该 id 时只给 id + 中文原因，**不回退写死的文字**（规格 2026-10-26 第 6.2 节）。
    """
    if buff_id is None:
        unknown["defense_buff"] = ("守阵记录里没有防御之力（旧数据未记录 16_6_2 的 bi，"
                                   "可运行 tools/arena_rank/backfill_buff.py 补齐）")
        return {"id": None, "name": None, "desc": None, "source": None}
    table = (src or {}).get("qc_buffs")
    if table is None:
        unknown["defense_buff"] = ("官方排位防御之力表不可用"
                                   "（qualifyingcompetitionservice 缺失或解析失败）")
        return {"id": buff_id, "name": None, "desc": None, "source": None}
    row = table.get(buff_id)
    if row is None:
        row = table.get(str(buff_id))                     # 键可能是 int 或 str，两种都试
    if not isinstance(row, dict):
        unknown["defense_buff"] = "官方排位防御之力表里没有第 %s 条（资源版本可能较旧）" % buff_id
        return {"id": buff_id, "name": None, "desc": None, "source": None}
    return {"id": buff_id, "name": row.get("name"), "desc": row.get("desc"),
            "source": "官方 QCBuffConfig"}


def defend_config(src, item, catalog_items, equipment_fn, skills_fn, kind=None):
    """守阵 `item`（`arena.defend` 的原始条目）→ `/api/arena/defend-config` 的返回体。

    `kind` 是任务种类（`"arena"`/`"paiwei"`）；只有排位任务带 `defense_buff`，
    竞技场任务（含旧调用不传 `kind`）不出现这个键、也不写 unknown。
    """
    src = src or {}
    item = item or {}
    formation = item.get("formation") if isinstance(item.get("formation"), dict) else {}
    records = _records_of(item)
    warnings = []
    ids = _split_ids(formation.get("ps"))
    if ids is None:
        ids = []
        warnings.append("守阵的 cf.ps 不是「#」分隔的 9 个实例 ID，按空阵处理")
    on_board = [instance_id for instance_id in ids if instance_id]
    contract_ids = set()
    for instance_id in on_board:
        linked = _positive((records.get(instance_id) or {}).get("sepi"))
        if linked is not None:
            contract_ids.add(linked)
    # 与 `arena._pets_of` 同覆盖范围：先站位上的（契约/召唤占自己的格子），再没占位的同格附属
    order = []
    for slot, instance_id in enumerate(ids):
        if not instance_id or instance_id not in records:
            continue
        order.append((slot, instance_id, "契约精灵" if instance_id in contract_ids else "主精灵", None))
    for slot, instance_id in enumerate(ids):
        if not instance_id:
            continue
        companion_id = _positive((records.get(instance_id) or {}).get("cepi"))
        if companion_id is None or companion_id in on_board or companion_id not in records:
            continue
        owner = records.get(instance_id) or {}
        companion = records.get(companion_id) or {}
        carry = carry_kind(src, owner.get("r"), companion.get("r"))
        order.append((slot, companion_id, "同格附属", carry))

    pets = {}
    by_id = {}
    for slot, instance_id, role, carry in order:
        record = records.get(instance_id) or {}
        try:
            pet = pet_config(src, record, slot, role, carry, catalog_items, equipment_fn, skills_fn)
        except Exception as exc:                               # noqa: BLE001 - 逐只隔离，不影响其他精灵
            _LOG.warning("守阵实例 %s 的配置计算失败：%s", instance_id, exc)
            pet = _failed_pet(record, instance_id, slot, role, carry, exc)
        pets[str(instance_id)] = pet
        for warning in pet.get("warnings") or []:
            warnings.append("实例 %s：%s" % (instance_id, warning))
        by_id[instance_id] = {"slot": pet.get("slot"), "name": pet.get("name"),
                              "base_name": pet.get("base_name")}

    segments, segment_warnings = transform_info(src, formation.get("tsd"), by_id)
    warnings.extend(segment_warnings)
    unknown = {}
    result = {"available": True,
              "affix": _affix_config(src, _int_of(formation.get("addpi")), unknown),
              "hero_skill": _skill_config(src, formation.get("hs"), unknown, "hero_skill"),
              "psychic_skill": _skill_config(src, formation.get("pcs"), unknown, "psychic_skill"),
              "transform_skills": segments,
              "pets": pets,
              "warnings": warnings,
              "unknown": unknown}
    if kind == "paiwei":
        result["defense_buff"] = _defense_buff_config(src, _int_of(item.get("buff_id")), unknown)
    return result


# ================================================================ 三套模式规则与禁选
# Phase 4（2026-11-24）：竞技场（经典）/ 传奇（5+1）/ 排位三套规则与禁用名单「配置化」。
#
# 口径红线（后端返回、CLI 输出、前端 UI 必须全程严守）：
#   1. 展示口径统一为 **Wilson 95% 胜率区间 + 相对排序**，不承诺真实胜率；
#   2. 下面两条强制提示文案必须在 API 元数据、推荐/扫榜结果与前端常驻横幅里原样出现。
# 本段只做纯函数 + 文件读写：不加载官方资源、不启动进程、不改任何技能/精灵插件的 status。

MODE_ARENA_CLASSIC = "arena_classic"
MODE_ARENA_LEGEND = "arena_legend"
MODE_RANKED = "ranked"

#: 对外规范枚举键（固定这三个，顺序即前端展示顺序）
MODE_KEYS = (MODE_ARENA_CLASSIC, MODE_ARENA_LEGEND, MODE_RANKED)

MODE_LABELS = {
    MODE_ARENA_CLASSIC: "经典竞技场（6+1）",
    MODE_ARENA_LEGEND: "传奇竞技场（5+1）",
    MODE_RANKED: "排位赛（6+1，排位防御之力）",
}

#: 模式 → 试用模拟器场景名（与 lineup.PVP_SCENES 同一口径）
MODE_SCENES = {
    MODE_ARENA_CLASSIC: "经典竞技场",
    MODE_ARENA_LEGEND: "传奇竞技场",
    MODE_RANKED: "排位赛",
}
SCENE_MODES = dict((scene, mode) for mode, scene in MODE_SCENES.items())

#: 模式 → 上阵上限（主精灵+1 契约/召唤）。传奇竞技场主力上限严格为 5。
MODE_LINEUPS = {
    MODE_ARENA_CLASSIC: "6+1",
    MODE_ARENA_LEGEND: "5+1",
    MODE_RANKED: "6+1",
}

#: 排位防御之力（16_6_2 顶层 bi）本赛季（2026-11-27 换季）支持的三个 id；竞技场没有这个概念。
DEFENSE_BUFF_IDS = (22, 24, 26)

#: 强制红线文案（**原样**出现在 API 元数据、CLI 与前端横幅；不要改字）
REDLINE_SIM = "模拟参考，不承诺真实胜率"
REDLINE_PROGRESSION = "星灵/星神/养成方案不随阵型代码自动同步"
REDLINES = (REDLINE_SIM, REDLINE_PROGRESSION)

#: 推荐/扫榜结果里的**强制声明**（JSON 字段 disclaimers 与 CLI 文本都必须原样出现）。
#:
#: 与上面的 REDLINES 是同一套口径的两种措辞：REDLINES 用在 API 元数据与前端横幅，
#: DISCLAIMERS 用在求解报告（单守阵推荐 / 扫榜结果）里。原先这两个常量放在旧版
#: aoqi_sim/recommend.py，旧版局部搜索删除后迁到这里作为**唯一来源**——
#: 新求解器（aoqi_sim.solver.runner）、异步任务与命令行全部从这里取，绝不各写一份。
DISCLAIMER_SIM = "模拟参考（Wilson 95% 置信区间 + 相对排序），不承诺真实胜率"
DISCLAIMER_PROGRESSION = "星灵/星神/养成方案不随阵型代码自动同步"
DISCLAIMERS = (DISCLAIMER_SIM, DISCLAIMER_PROGRESSION)

#: 展示口径说明（前端横幅第二行）
WILSON_REFERENCE_NOTE = "Wilson 95% 胜率区间 + 相对排序（参考口径，不是真实胜率承诺）"
WILSON_REFERENCE_ONLY = True

#: 兼容常见别名；对外规范键永远只有 MODE_KEYS 三个
MODE_ALIASES = {
    MODE_ARENA_CLASSIC: MODE_ARENA_CLASSIC,
    "classic": MODE_ARENA_CLASSIC,
    "arena": MODE_ARENA_CLASSIC,
    "arena-classic": MODE_ARENA_CLASSIC,
    "经典": MODE_ARENA_CLASSIC,
    "经典竞技场": MODE_ARENA_CLASSIC,
    "经典竞技场（6+1）": MODE_ARENA_CLASSIC,
    MODE_ARENA_LEGEND: MODE_ARENA_LEGEND,
    "legend": MODE_ARENA_LEGEND,
    "5+1": MODE_ARENA_LEGEND,
    "arena-legend": MODE_ARENA_LEGEND,
    "传奇": MODE_ARENA_LEGEND,
    "传奇竞技场": MODE_ARENA_LEGEND,
    "传奇竞技场（5+1）": MODE_ARENA_LEGEND,
    MODE_RANKED: MODE_RANKED,
    "rank": MODE_RANKED,
    "pvp_ranked": MODE_RANKED,
    "pvp": MODE_RANKED,
    "paiwei": MODE_RANKED,
    "排位": MODE_RANKED,
    "排位赛": MODE_RANKED,
    "排位赛（6+1，排位防御之力）": MODE_RANKED,
}

#: 默认持久化文件名（放在 capture/ 下：与采集数据同目录，且已在 .gitignore 里）
DEFAULT_RULES_FILENAME = "recommend-rules.json"
RULES_VERSION = 1

_RUNTIME_LOCK = threading.RLock()
#: 运行时临时覆写：{mode: BanList}；优先于持久化文件，clear_mode_overrides 可清
_RUNTIME_BANS = {}


class ModeRuleError(ValueError):
    """模式 / 禁选配置不合法（中文原因）。"""


def _int_id(value, label="编号"):
    """正整数编号（bool、0、负数、非整数一律拒绝）。"""
    if isinstance(value, bool) or value is None:
        raise ModeRuleError("%s 应为正整数：%r" % (label, value))
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise ModeRuleError("%s 应为整数：%r" % (label, value))
        number = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text.lstrip("-").isdigit():
            raise ModeRuleError("%s 应为整数：%r" % (label, value))
        number = int(text)
    else:
        raise ModeRuleError("%s 应为整数：%r" % (label, value))
    if number <= 0:
        raise ModeRuleError("%s 应为正整数：%r" % (label, value))
    return number


def normalize_id_list(values, label="编号"):
    """任意形态的编号集合 → 去重排序的正整数元组（字符串/浮点整数都认）。"""
    if values is None:
        return ()
    if isinstance(values, (int, float, str)) and not isinstance(values, bool):
        values = [values]
    if not isinstance(values, (list, tuple, set, frozenset)):
        raise ModeRuleError("%s 应为编号列表：%r" % (label, values))
    out = set()
    for item in values:
        if item in (None, ""):
            continue
        out.add(_int_id(item, label))
    return tuple(sorted(out))


def normalize_mode(mode, default=None):
    """模式别名 → 规范键（arena_classic / arena_legend / ranked）。

    mode 为空时返回 default（也为空则返回 None）；未知模式抛 ModeRuleError（中文原因）。
    """
    if mode is None or (isinstance(mode, str) and not mode.strip()):
        return default
    text = str(mode).strip()
    key = MODE_ALIASES.get(text) or MODE_ALIASES.get(text.lower())
    if key is None:
        raise ModeRuleError("未知模式：%r（可用：%s；别名如 classic / legend / 5+1 / rank）"
                            % (mode, "、".join(MODE_KEYS)))
    return key


def mode_label(mode):
    """模式 → 中文标签（未知模式原样写回，不猜）。"""
    key = (MODE_ALIASES.get(str(mode or "").strip())
           or MODE_ALIASES.get(str(mode or "").strip().lower()))
    return MODE_LABELS.get(key) or str(mode or "未知模式")


def scene_of_mode(mode):
    """模式 → 场景名；传空返回 None，未知模式抛错。"""
    key = normalize_mode(mode)
    return MODE_SCENES.get(key) if key else None


def mode_of_scene(scene_name):
    """场景名 → 模式；不是 PVP 三场景时抛 ModeRuleError。"""
    text = str(scene_name or "").strip()
    key = SCENE_MODES.get(text)
    if key is None:
        raise ModeRuleError("未知场景：%r（可用：%s）" % (scene_name, "、".join(SCENE_MODES)))
    return key


class BanList(object):
    """一个模式的禁用名单：本体/精灵 ID、英雄技 ID、通灵技 ID。

    三类都是**去重排序的正整数元组**；banned_species 只存编号，皮肤→本体归并在
    expand_banned_species()（需要图鉴/背包的 base_of）里做。
    """

    __slots__ = ("banned_species", "banned_heroes", "banned_psychics")

    def __init__(self, banned_species=(), banned_heroes=(), banned_psychics=()):
        self.banned_species = normalize_id_list(banned_species, "banned_species")
        self.banned_heroes = normalize_id_list(banned_heroes, "banned_heroes")
        self.banned_psychics = normalize_id_list(banned_psychics, "banned_psychics")

    @classmethod
    def from_value(cls, value):
        """BanList / dict / None → BanList。"""
        if isinstance(value, cls):
            return value
        if value is None:
            return cls()
        if not isinstance(value, dict):
            raise ModeRuleError("禁选配置应为对象（banned_species/banned_heroes/banned_psychics）：%r"
                                % (value,))
        return cls(value.get("banned_species"), value.get("banned_heroes"),
                   value.get("banned_psychics"))

    def to_dict(self):
        return {"banned_species": list(self.banned_species),
                "banned_heroes": list(self.banned_heroes),
                "banned_psychics": list(self.banned_psychics)}

    def is_empty(self):
        return not (self.banned_species or self.banned_heroes or self.banned_psychics)

    def merged(self, *others):
        """合并多份禁选（返回新对象）。"""
        species = set(self.banned_species)
        heroes = set(self.banned_heroes)
        psychics = set(self.banned_psychics)
        for other in others:
            item = BanList.from_value(other)
            species.update(item.banned_species)
            heroes.update(item.banned_heroes)
            psychics.update(item.banned_psychics)
        return BanList(species, heroes, psychics)

    def __eq__(self, other):
        return isinstance(other, BanList) and self.to_dict() == other.to_dict()

    def __repr__(self):                                    # pragma: no cover - 调试用
        return "BanList(%r, %r, %r)" % (list(self.banned_species), list(self.banned_heroes),
                                        list(self.banned_psychics))


EMPTY_BANS = BanList()


def normalize_bans(value):
    """None / dict / BanList → BanList（None 得到空名单）。"""
    return BanList.from_value(value)


def _limits_of(lineup_text):
    main_limit, link_limit = (int(x) for x in str(lineup_text).split("+"))
    return main_limit, link_limit


class ModeRule(object):
    """一套模式的完整规则（主精灵/关联上限、场景、排位防御之力开关与禁选）。"""

    __slots__ = ("mode", "label", "scene", "lineup", "main_limit", "link_limit",
                 "defense_buff_enabled", "defense_buff_ids", "bans")

    def __init__(self, mode, label, scene, lineup, defense_buff_enabled, bans=None,
                 defense_buff_ids=DEFENSE_BUFF_IDS):
        self.mode = mode
        self.label = label
        self.scene = scene
        self.lineup = lineup
        self.main_limit, self.link_limit = _limits_of(lineup)
        self.defense_buff_enabled = bool(defense_buff_enabled)
        self.defense_buff_ids = tuple(defense_buff_ids) if defense_buff_enabled else ()
        self.bans = normalize_bans(bans)

    def to_dict(self):
        return {"mode": self.mode, "key": self.mode, "label": self.label, "scene": self.scene,
                "lineup": self.lineup, "main_limit": self.main_limit,
                "link_limit": self.link_limit,
                "defense_buff_enabled": self.defense_buff_enabled,
                "defense_buff_ids": list(self.defense_buff_ids),
                "bans": self.bans.to_dict()}

    def __repr__(self):                                    # pragma: no cover - 调试用
        return "ModeRule(%r, %r%s)" % (self.mode, self.lineup,
                                       "，排位防御之力" if self.defense_buff_enabled else "")


#: 三套模式预设（不含禁选；禁选由 get_mode_rule() 叠加）
MODE_PRESETS = {
    MODE_ARENA_CLASSIC: ModeRule(MODE_ARENA_CLASSIC, MODE_LABELS[MODE_ARENA_CLASSIC],
                                 MODE_SCENES[MODE_ARENA_CLASSIC], MODE_LINEUPS[MODE_ARENA_CLASSIC],
                                 defense_buff_enabled=False),
    MODE_ARENA_LEGEND: ModeRule(MODE_ARENA_LEGEND, MODE_LABELS[MODE_ARENA_LEGEND],
                                MODE_SCENES[MODE_ARENA_LEGEND], MODE_LINEUPS[MODE_ARENA_LEGEND],
                                defense_buff_enabled=False),
    MODE_RANKED: ModeRule(MODE_RANKED, MODE_LABELS[MODE_RANKED],
                          MODE_SCENES[MODE_RANKED], MODE_LINEUPS[MODE_RANKED],
                          defense_buff_enabled=True, defense_buff_ids=DEFENSE_BUFF_IDS),
}


def get_mode_rule(mode, bans=None):
    """模式（含别名）→ ModeRule（叠加给定禁选；bans 省略时用当前生效配置）。

    「当前生效配置」= 运行时覆写 > 持久化文件 > 空名单；纯内存 API 不读文件时显式传 bans。
    """
    key = normalize_mode(mode)
    preset = MODE_PRESETS[key]
    if bans is None:
        bans = get_mode_bans(key)
    return ModeRule(preset.mode, preset.label, preset.scene, preset.lineup,
                    preset.defense_buff_enabled, bans=bans,
                    defense_buff_ids=preset.defense_buff_ids)


def mode_presets():
    """三套模式预设 → 可 JSON 序列化的列表（给 API/CLI；不含用户禁选）。"""
    return [MODE_PRESETS[key].to_dict() for key in MODE_KEYS]


# ---------------------------------------------------------------- 皮肤 → 本体

def expand_banned_species(bans, base_of=None):
    """禁用名单 → 实际要拦截的 raceId 集合（皮肤与本体互相归并）。

    - 禁用本体 ID：它的所有皮肤形态都被拦截（调用方按 base_of(race) in 集合 判断）；
    - 禁用皮肤 ID：该精灵的**本体**与**同本体形态**都被拦截（把皮肤的本体也放进集合）。
    base_of(race) 是仓库既有的皮肤→本体函数（arena_config.base_race(dictionary, race)）；
    缺省时只按编号本身精确拦截。
    """
    item = normalize_bans(bans)
    out = set(item.banned_species)
    if base_of is not None:
        for race in item.banned_species:
            try:
                base = base_of(race)
            except (KeyError, TypeError, ValueError):
                base = None
            if base is not None:
                out.add(int(base))
    return out


def species_is_banned(race, banned_ids, base_of=None):
    """单个 raceId 是否命中禁用集合（含皮肤→本体归并；banned_ids 来自 expand）。"""
    try:
        race = int(race)
    except (TypeError, ValueError):
        return False
    if race in banned_ids:
        return True
    if base_of is None:
        return False
    try:
        return int(base_of(race)) in banned_ids
    except (KeyError, TypeError, ValueError):
        return False


# ---------------------------------------------------------------- 持久化 / 运行时覆写

def default_rules_path(program_dir=None):
    """默认持久化路径：<程序目录>/capture/recommend-rules.json。"""
    root = program_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(os.path.abspath(root), "capture", DEFAULT_RULES_FILENAME)


def empty_rules():
    """空配置（三套模式都是空名单）。"""
    return {"version": RULES_VERSION,
            "modes": dict((key, EMPTY_BANS.to_dict()) for key in MODE_KEYS)}


def normalize_rules(data, warnings=None):
    """任意读到的 JSON → 规范配置（缺的模式补空名单；非法字段跳过并记中文警告）。

    完全不是对象、或某个模式不是对象时抛 ModeRuleError（不能静默把坏配置当空配置）。
    编号不合法的**单项**只跳过该菜单项，并往 warnings 写中文原因（保留其余配置）。
    """
    if data is None:
        return empty_rules()
    if not isinstance(data, dict):
        raise ModeRuleError("禁选配置文件应为 JSON 对象：%r" % (data,))
    modes_in = data.get("modes")
    if modes_in is None:
        modes_in = {}
    if not isinstance(modes_in, dict):
        raise ModeRuleError("禁选配置的 modes 字段应为对象：%r" % (modes_in,))
    warnings = warnings if warnings is not None else []
    out = empty_rules()
    for raw_mode, raw_value in modes_in.items():
        try:
            key = normalize_mode(raw_mode)
        except ModeRuleError:
            warnings.append("跳过未知模式 %r" % (raw_mode,))
            continue
        if raw_value is None:
            continue
        if not isinstance(raw_value, dict):
            raise ModeRuleError("模式 %s 的禁用名单应为对象：%r" % (key, raw_value))
        cleaned = {}
        for field in ("banned_species", "banned_heroes", "banned_psychics"):
            try:
                cleaned[field] = normalize_id_list(raw_value.get(field), "%s.%s" % (key, field))
            except ModeRuleError as exc:
                warnings.append("模式 %s 的 %s 有非法编号，已忽略该项：%s" % (key, field, exc))
        out["modes"][key] = BanList(cleaned.get("banned_species"),
                                    cleaned.get("banned_heroes"),
                                    cleaned.get("banned_psychics")).to_dict()
    out["version"] = _int_id(data.get("version"), "version") if data.get("version") else RULES_VERSION
    return out


def load_mode_rules(path=None, warnings=None):
    """读持久化禁选配置 → 规范配置；文件不存在返回空配置（不报错）。"""
    target = os.path.abspath(path or default_rules_path())
    if not os.path.isfile(target):
        return empty_rules()
    try:
        with open(target, "r", encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except (OSError, ValueError) as exc:
        raise ModeRuleError("禁选配置读取失败（%s）：%s" % (target, exc))
    return normalize_rules(data, warnings=warnings)


def save_mode_rules(data, path=None):
    """把规范配置原子写入磁盘（先写 .tmp 再 os.replace）；返回写入路径与配置。"""
    target = os.path.abspath(path or default_rules_path())
    rules = normalize_rules(data)
    directory = os.path.dirname(target)
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)
    temp = target + ".tmp"
    with open(temp, "w", encoding="utf-8") as stream:
        json.dump(rules, stream, ensure_ascii=False, indent=1, sort_keys=True)
        stream.write("\n")
    os.replace(temp, target)
    return {"path": target, "rules": rules}


def save_mode_bans(mode, banned_species=(), banned_heroes=(), banned_psychics=(), path=None):
    """更新**一个模式**的禁用名单并持久化（其它模式保持原样）；返回最新配置。"""
    key = normalize_mode(mode)
    rules = load_mode_rules(path)
    rules["modes"][key] = BanList(banned_species, banned_heroes, banned_psychics).to_dict()
    save_mode_rules(rules, path)
    return rules


def _saved_bans_of(key, path):
    try:
        rules = load_mode_rules(path)
    except ModeRuleError:
        return EMPTY_BANS
    return normalize_bans(rules["modes"].get(key))


def get_mode_bans(mode, path=None, use_saved=True):
    """某模式当前生效的禁选：运行时覆写 > 持久化文件 > 空名单。"""
    key = normalize_mode(mode)
    with _RUNTIME_LOCK:
        override = _RUNTIME_BANS.get(key)
    if override is not None:
        return override
    if not use_saved:
        return EMPTY_BANS
    return _saved_bans_of(key, path)


def override_mode_bans(mode, banned_species=(), banned_heroes=(), banned_psychics=()):
    """运行时临时覆写某模式禁选（不写磁盘；clear_mode_overrides 清除）。"""
    key = normalize_mode(mode)
    bans = BanList(banned_species, banned_heroes, banned_psychics)
    with _RUNTIME_LOCK:
        _RUNTIME_BANS[key] = bans
    return bans


def clear_mode_overrides(mode=None):
    """清除运行时覆写（mode 为空 = 全部清除）；返回被清除的模式列表。"""
    with _RUNTIME_LOCK:
        if mode is None:
            cleared = sorted(_RUNTIME_BANS)
            _RUNTIME_BANS.clear()
            return cleared
        key = normalize_mode(mode)
        if key in _RUNTIME_BANS:
            del _RUNTIME_BANS[key]
            return [key]
        return []


def rules_view(path=None, ban_lists=None):
    """GET /api/recommend/rules 的统一结构：预设 + 各模式生效/持久化禁选 + 红线常量。

    ban_lists 显式给出时按它渲染（测试/纯函数用），否则按 运行时覆写 > 文件 读取。
    """
    target = os.path.abspath(path or default_rules_path())
    warnings = []
    saved = {}
    if ban_lists is None:
        try:
            saved = load_mode_rules(target, warnings=warnings)["modes"]
        except ModeRuleError as exc:
            warnings.append(str(exc))
    modes = []
    for key in MODE_KEYS:
        preset = MODE_PRESETS[key].to_dict()
        if ban_lists is not None:
            effective = normalize_bans(ban_lists.get(key))
            persisted = effective
            overridden = False
        else:
            with _RUNTIME_LOCK:
                override = _RUNTIME_BANS.get(key)
            persisted = normalize_bans(saved.get(key))
            effective = override if override is not None else persisted
            overridden = override is not None
        preset["bans"] = effective.to_dict()
        preset["persisted_bans"] = persisted.to_dict()
        preset["overridden"] = overridden
        modes.append(preset)
    return {"ok": True, "available": True, "path": target,
            "version": RULES_VERSION, "modes": modes, "presets": mode_presets(),
            "default_mode": MODE_RANKED,
            "defense_buff_ids": list(DEFENSE_BUFF_IDS),
            "wilson_reference_only": WILSON_REFERENCE_ONLY,
            "reference_note": WILSON_REFERENCE_NOTE,
            "redlines": list(REDLINES), "warnings": warnings,
            "updated_at": _file_mtime(target)}


def _file_mtime(path):
    try:
        return int(os.path.getmtime(path))
    except OSError:
        return None
