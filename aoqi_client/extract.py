"""从 SWF 中抽取图鉴记录、技能表与词条说明。"""
import logging
import re
import xml.etree.ElementTree as ET

from aoqi_client.abc import AbcFile
from aoqi_client.avm import Call, Ref, evaluate_cinit
from aoqi_client.lingchu import clean_desc
from aoqi_client.swf import abc_blocks, binary_blobs

_LOG = logging.getLogger(__name__)

ENTRY_XML = "mmo.battleconfig.data.EntryConfigXML__xmlClass"
BUFFER_DESC_XML = "mmo.battleconfig.data.BufferDescConfigXML__xmlClass"
BUFFER_CONFIG_XML = "mmo.battleconfig.data.BufferConfigXML__xmlClass"
RESTRAINT_XML = "mmo.battleconfig.data.RaceTypeConfigXML__xmlClass"
# 技能分类表（attackType/bossSkill/ft/skillBaseType/skillType），不是文案表
SKILL_DESC_XML = "mmo.battleconfig.data.SkillDescConfigXML__xmlClass"
# 服务器技能执行返回码表（code/nm/eid/type），用于解释战报 rl[].ses
SKILL_EXECUTE_XML = "mmo.battleconfig.data.SkillExecuteXML__xmlClass"
# 官方职业表（id/nm/type/jobType/jcs）：职业名称与物魔攻击类型的唯一来源
JOB_TYPE_XML = "mmo.battleconfig.data.JobTypeConfigXML__xmlClass"
# 官方携带关系表（c/ced/bpr/sdes/gimmick/type）：同格附属（神使）、唤梦之湮、不朽书灵
CARRY_XML = "mmo.battleconfig.data.CarryConfigXML__xmlClass"
ALMIGHTY_XML = "mmo.battleconfig.data.AlmightyConfigXML__xmlClass"


class ExtractError(Exception):
    pass


def _classes(swf_bytes):
    """逐个产出 (AbcFile, 类名, class_info)。"""
    for data in abc_blocks(swf_bytes):
        abc = AbcFile(data)
        for ins, cl in zip(abc.instances, abc.classes):
            yield abc, abc.name(ins["name"]), cl


def _plain(v):
    return None if isinstance(v, (Call, Ref)) else v


def create_param_names(interfaces_swf):
    """PetDictionaryDataItem.create 的参数名，即图鉴记录的字段名。"""
    for abc, cname, cl in _classes(interfaces_swf):
        if cname != "PetDictionaryDataItem":
            continue
        for t in cl["traits"]:
            if "method" in t and abc.name(t["name"]) == "create":
                names = abc.methods[t["method"]]["param_names"]
                if names:
                    return names
    raise ExtractError("找不到 PetDictionaryDataItem.create 的参数名")


def extract_pets(dict_swf, param_names):
    """收集形如 {键: PetDictionaryDataItem.create(...)} 的图鉴记录。"""
    pets = {}
    for abc, _, cl in _classes(dict_swf):
        for value in evaluate_cinit(abc, cl["cinit"]).values():
            if not isinstance(value, dict):
                continue
            for key, call in value.items():
                if (isinstance(call, Call) and call.name == "create"
                        and len(call.args) == len(param_names)):
                    pets[str(key)] = {n: _plain(a) for n, a in zip(param_names, call.args)}
    return pets


def extract_skills(battleconfig_swf):
    """合并所有 SkillConfigSimple* 类的 MAP：{技能ID: {name, desc}}。"""
    skills = {}
    for abc, cname, cl in _classes(battleconfig_swf):
        if not cname.startswith("SkillConfigSimple"):
            continue
        table = evaluate_cinit(abc, cl["cinit"]).get("MAP")
        if not isinstance(table, dict):
            continue
        for sid, item in table.items():
            if isinstance(item, dict):
                skills[str(sid)] = {"name": _plain(item.get("name")), "desc": _plain(item.get("desc"))}
    if not skills:
        raise ExtractError("没有找到技能表（SkillConfigSimple*.MAP）")
    return skills


def _xml_root(swf_bytes, symbol, repairs=None):
    """内嵌 XML → 根节点：优先标准 XML 解析，只有登记的坏数据规则才修复。

    两处已知不合法 XML（注释里有 `--` 连续短横）属于 `SkillEmbedEffectXML`（见
    `protocol.KNOWN_XML_REPAIRS`），**不属于 SkillDescConfigXML 等其他表**：
    未登记的坏 XML 一律抛 ExtractError，不用全局正则吞错。修复时记录表名、规则、次数与片段
    （日志 + 可选的 repairs 列表，供来源清单与导出复用）。
    """
    from aoqi_client import protocol
    blob = binary_blobs(swf_bytes).get(symbol)
    if blob is None:
        raise ExtractError("没有找到内嵌配置 %s" % symbol)
    text = blob.decode("utf-8", "replace").lstrip("﻿ \r\n\t")
    try:
        return ET.fromstring(text)
    except ET.ParseError as first:
        rules = protocol.KNOWN_XML_REPAIRS.get(symbol) or ()
        if not rules:
            raise ExtractError("%s 不是有效的 XML：%s（该表没有登记的修复规则，不用正则吞错）"
                               % (symbol, first))
        for rule, note, origin in rules:
            fixed, count, sample = protocol._apply_xml_repair(rule, text)
            record = {"table": symbol, "rule": rule, "count": count, "note": note,
                      "origin": origin, "sample": sample}
            _LOG.warning("内嵌配置 %s：按既知坏数据规则 %s 修复 %d 处（%s）；片段 %r",
                         symbol, rule, count, origin, (sample or "")[:80])
            if repairs is not None:
                repairs.append(record)
            try:
                return ET.fromstring(fixed)
            except ET.ParseError as second:
                raise ExtractError("%s 修好后仍不是有效的 XML：%s（原错误：%s）"
                                   % (symbol, second, first))
    raise ExtractError("%s 没有解析出根节点" % symbol)


def extract_entries(battleconfig_swf, repairs=None):
    """战斗配置 EntryConfigXML 的词条说明：{词条名: {"desc": 说明, "type": "1"/"2"}}。

    type 为原值：从样本看 "2" 是通用词条（隐身、连携、暴伤提升），"1" 是精灵专属词条（无敌之力）。
    带参数的词条在说明里用 ARG 占位，由技能中的「[词条·参数]」代入。
    """
    entries = {}
    for s in _xml_root(battleconfig_swf, ENTRY_XML, repairs).iter("s"):
        name = (s.get("n") or "").strip()
        if name:
            entries[name] = {"desc": clean_desc(s.get("d")), "type": (s.get("t") or "").strip()}
    if not entries:
        raise ExtractError("EntryConfigXML 中没有词条")
    return entries


def extract_buffer_names(battleconfig_swf, repairs=None):
    """状态说明表 BufferDescConfigXML 中的状态名称集合（只有名称，没有效果说明）。"""
    return {s.get("nm") for s in _xml_root(battleconfig_swf, BUFFER_DESC_XML, repairs).iter("s")
            if s.get("nm")}


class BufferCatalog(dict):
    """状态定义与描述合并字典，附带加载提示 notes。"""
    def __init__(self, *args, **kwargs):
        super(BufferCatalog, self).__init__(*args, **kwargs)
        self.notes = []


def _int_or_none(value):
    text = (value or "").strip()
    return int(text) if re.match(r"^[+-]?\d+$", text) else None


def extract_buffer_catalog(battleconfig_swf, repairs=None):
    """battleconfig 内嵌 BufferDescConfigXML 与 BufferConfigXML 合并字典。

    返回 {id: {name, name_source, effect, desc, layer, hidden, raw_desc, raw_config}}。
    """
    blobs = binary_blobs(battleconfig_swf)
    desc_present = BUFFER_DESC_XML in blobs
    config_present = BUFFER_CONFIG_XML in blobs
    if not desc_present and not config_present:
        raise ExtractError("BufferDescConfigXML 与 BufferConfigXML 两张状态表均缺失")

    catalog = BufferCatalog()
    desc_rows = {}
    if desc_present:
        try:
            root = _xml_root(battleconfig_swf, BUFFER_DESC_XML, repairs)
            for s in root.iter("s"):
                sid = _int_or_none(s.get("id"))
                if sid is not None:
                    desc_rows[sid] = dict(s.attrib)
        except Exception as e:
            catalog.notes.append("BufferDescConfigXML 解析失败：%s" % e)
    else:
        catalog.notes.append("缺少 BufferDescConfigXML 小表")

    config_rows = {}
    if config_present:
        try:
            root = _xml_root(battleconfig_swf, BUFFER_CONFIG_XML, repairs)
            for s in root.iter("s"):
                sid = _int_or_none(s.get("id"))
                if sid is not None:
                    config_rows[sid] = dict(s.attrib)
        except Exception as e:
            catalog.notes.append("BufferConfigXML 解析失败：%s" % e)
    else:
        catalog.notes.append("缺少 BufferConfigXML 小表")

    all_ids = set(desc_rows.keys()) | set(config_rows.keys())
    if not all_ids:
        raise ExtractError("未能从 BufferDescConfigXML / BufferConfigXML 提取到任何状态记录")

    for bid in all_ids:
        raw_desc = desc_rows.get(bid)
        raw_config = config_rows.get(bid)
        name = None
        name_source = None
        if raw_desc and (raw_desc.get("nm") or "").strip():
            name = raw_desc.get("nm").strip()
            name_source = "BufferDescConfigXML"
        elif raw_config and (raw_config.get("nm") or "").strip():
            name = raw_config.get("nm").strip()
            name_source = "BufferConfigXML"

        effect = raw_desc.get("beffect") if raw_desc else None
        desc = raw_desc.get("mess") if raw_desc else None
        layer = "玩家层" if (raw_config and raw_config.get("pos") == "16") else "单位"
        hidden = bool(raw_config and raw_config.get("hd") == "1")

        catalog[bid] = {
            "id": bid,
            "name": name,
            "name_source": name_source,
            "effect": effect,
            "desc": desc,
            "layer": layer,
            "hidden": hidden,
            "raw_desc": raw_desc,
            "raw_config": raw_config,
        }
    return catalog


def extract_skill_desc(battleconfig_swf):
    """battleconfig 内嵌 SkillDescConfigXML → {技能号: 六个分类字段}。

    官方分类字段：id、attackType（近身/远程）、bossSkill（0/1）、ft（伤害/恢复/召唤/BuffOnly）、
    skillBaseType（普攻技/超杀技/超必杀技/召唤技）、skillType（物攻/魔攻/超物攻/超魔攻/超攻/召唤）。
    表缺失或一行都解析不出时抛 ExtractError，不能静默当作官方分类已生效。
    """
    return extract_skill_desc_report(battleconfig_swf)["rows"]


def extract_skill_desc_report(battleconfig_swf):
    """同 `extract_skill_desc`，另返回原始属性、解析诊断、修复记录与重复 id（规格 E2）。

    每次解析都写明来源：`source` 为「标准 XML 解析」或「已登记修复规则 + 标准 XML 解析」。
    """
    from aoqi_client.protocol import SKILL_DESC_XML as _SYMBOL, SkillDescError, parse_skill_desc_report
    blob = binary_blobs(battleconfig_swf).get(SKILL_DESC_XML)
    if blob is None:
        raise ExtractError("没有找到内嵌配置 %s" % SKILL_DESC_XML)
    try:
        return parse_skill_desc_report(blob.decode("utf-8", "replace"), _SYMBOL)
    except SkillDescError as e:
        raise ExtractError("%s：%s" % (SKILL_DESC_XML, e))


def extract_skill_execute(battleconfig_swf, repairs=None):
    """SkillExecuteXML → {返回码: {"name", "effect_id", "type"}}。

    官方注释：code 是「服务器技能执行的返回码」，type=1 正常执行、type=2 技能受限不能发出。
    只用于把战报 rl[].ses 翻成人话；未知码保持未知，不据此新增服务端概率规则。
    """
    return {key: row["normalized"] for key, row in
            extract_skill_execute_report(battleconfig_swf, repairs).items()}


def extract_skill_execute_report(battleconfig_swf, repairs=None):
    """返回码行快照：XML 全部原始属性与规范值分开，旧提取入口保持原结果。"""
    rows = {}
    for s in _xml_root(battleconfig_swf, SKILL_EXECUTE_XML, repairs).iter("s"):
        raw = (s.get("code") or "").strip()
        if raw == "" or not re.match(r"^[+-]?\d+$", raw):
            continue
        rows[str(int(raw))] = {"raw": dict(s.attrib), "normalized": {
                               "name": (s.get("nm") or "").strip() or None,
                               "effect_id": _optional_int(s.get("eid")),
                               "type": _optional_int(s.get("type"))}}
    if not rows:
        raise ExtractError("SkillExecuteXML 中没有技能执行返回码")
    return rows


def _optional_int(value):
    text = (value or "").strip()
    return int(text) if re.match(r"^[+-]?\d+$", text) else None


def extract_job_types(battleconfig_swf, repairs=None):
    """官方职业表 JobTypeConfigXML → {编号: {"nm", "type", "jobType", "raw"}}。

    编号两位：十位 type 表示攻击类型（1/3 物理、2/4 魔法、0 无），个位是同一职业的物魔两版。
    表缺失或一行都解析不出时抛 ExtractError，不能静默当作职业表已生效（UI 会退回兜底名称）。
    """
    rows = {}
    for s in _xml_root(battleconfig_swf, JOB_TYPE_XML, repairs).iter("s"):
        raw = (s.get("id") or "").strip()
        if not re.match(r"^[+-]?\d+$", raw):
            continue
        rows[str(int(raw))] = {"nm": (s.get("nm") or "").strip(), "type": (s.get("type") or "").strip(),
                               "jobType": (s.get("jobType") or "").strip(), "raw": dict(s.attrib)}
    if not rows:
        raise ExtractError("JobTypeConfigXML 中没有职业行")
    return rows


def extract_carry_rows(battleconfig_swf, repairs=None):
    """官方携带关系表 CarryConfigXML → 行列表（保留原始属性）。

    `c` 是携带者（主人的本体与其皮肤，`#` 分隔），`ced` 是可携带的精灵（同样含皮肤），
    `sdes` 是官方说明原文，`type` 是携带类型（4 携同、8 唤梦之湮、16 不朽书灵）。
    这张表**不是** SummonConfig（召唤契约表），两者不能混用。
    """
    rows = []
    for s in _xml_root(battleconfig_swf, CARRY_XML, repairs).iter("s"):
        if not (s.get("c") or "").strip():
            continue
        rows.append({"c": (s.get("c") or "").strip(), "ced": (s.get("ced") or "").strip(),
                     "type": (s.get("type") or "").strip(), "sdes": clean_desc(s.get("sdes")),
                     "gimmick": clean_desc(s.get("gimmick")), "bpr": (s.get("bpr") or "").strip(),
                     "raw": dict(s.attrib)})
    if not rows:
        raise ExtractError("CarryConfigXML 中没有携带关系行")
    return rows


def extract_almighty(battleconfig_swf, repairs=None):
    """龙尊专属英雄/召唤/龙形态技能：原始 raceId 精确索引，不替皮肤猜形态。"""
    rows = {}
    for s in _xml_root(battleconfig_swf, ALMIGHTY_XML, repairs).iter("s"):
        raw = (s.get("id") or "").strip()
        if not raw.isdigit():
            continue
        form = (s.get("psci") or "").strip()
        rows[int(raw)] = {"hero": clean_desc(s.get("hd")), "summon": clean_desc(s.get("sd")),
                          "psychic": clean_desc(s.get("pd")), "form": int(form) if form.isdigit() else None,
                          "raw": dict(s.attrib)}
    if not rows:
        raise ExtractError("AlmightyConfigXML 中没有龙尊专属技能行")
    return rows


def extract_restraint(battleconfig_swf, repairs=None):
    """战斗配置属性克制表：按进攻方属性映射受击方属性及系数。"""
    root = _xml_root(battleconfig_swf, RESTRAINT_XML, repairs)
    map_node = root.find("map")
    mappings = {}
    if map_node is not None:
        try:
            for item in map_node.findall("m"):
                race_id, index = item.get("id"), int(item.get("index"))
                if race_id is None or index < 1:
                    raise ValueError()
                mappings[str(int(race_id))] = index
        except (TypeError, ValueError):
            raise ValueError("属性克制配置的 map 项无效")
    if not mappings:
        raise ValueError("属性克制配置缺少 map")
    indexes = sorted(mappings.values())
    if indexes != list(range(1, len(mappings) + 1)):
        raise ValueError("属性克制配置的 map 索引不连续")

    race_node = root.find("race_type")
    if race_node is None:
        raise ValueError("属性克制配置缺少 race_type")
    rcs_by_id = {}
    for item in race_node.findall("s"):
        race_id = item.get("id")
        if race_id is None:
            raise ValueError("属性克制配置的属性缺少 id")
        try:
            rcs_by_id[str(int(race_id))] = [float(value.strip()) for value in (item.get("rcs") or "").split(",")]
        except ValueError:
            raise ValueError("属性克制配置的 rcs 数值无效（属性 %s）" % race_id)
    expected_length = len(mappings) + 1
    for race_id, values in rcs_by_id.items():
        if len(values) != expected_length:
            raise ValueError("属性克制配置的 rcs 长度与 map 不匹配（属性 %s）" % race_id)
    for race_id in mappings:
        values = rcs_by_id.get(race_id)
        if values is None:
            raise ValueError("属性克制配置缺少属性 %s 的 rcs" % race_id)

    coefficients = root.find("restraint_coefficient")
    if coefficients is None:
        raise ValueError("属性克制配置缺少 restraint_coefficient")
    factors = {}
    try:
        for item in coefficients.findall("r"):
            name = item.get("nm")
            if name in ("弱效", "强效"):
                factors[name] = float(item.get("value"))
    except (TypeError, ValueError):
        raise ValueError("属性克制配置的克制系数无效")
    if "弱效" not in factors or "强效" not in factors:
        raise ValueError("属性克制配置缺少弱效或强效系数")

    coeffs = {}
    for attacker_id in mappings:
        values = rcs_by_id[attacker_id]
        coeffs[attacker_id] = {target_id: values[index] for target_id, index in mappings.items()}
    return {"coeffs": coeffs, "weak": factors["弱效"], "strong": factors["强效"]}
