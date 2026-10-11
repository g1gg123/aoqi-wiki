"""从 4 个服务模块中读出养成配置：元魂、天迹星轮、星神（内嵌 XML）与源兽神觉（代码常量）。"""
import re
import xml.etree.ElementTree as ET

from aoqi_client.abc import AbcFile
from aoqi_client.avm import evaluate_cinit
from aoqi_client.swf import abc_blocks, binary_blobs

ASTROLABE_KINDS = {"0": "核心", "1": "连结"}


class ConfigError(Exception):
    pass


class ProgConfig(object):
    """四张配置表，键都是 int 编号。字段说明见设计文档 4.2。"""

    def __init__(self, badge, astrolabe, stargod, shenjue):
        self.badge = badge
        self.astrolabe = astrolabe
        self.stargod = stargod
        self.shenjue = shenjue


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _xml(swf_bytes, suffix, module):
    for name, data in binary_blobs(swf_bytes).items():
        if name.endswith(suffix):
            try:
                return ET.fromstring(data)
            except ET.ParseError as e:
                raise ConfigError("%s 中的 %s 不是有效的 XML：%s" % (module, suffix, e))
    raise ConfigError("%s 中找不到 %s，资源结构可能已变化" % (module, suffix))


def _clean_desc(s):
    """星神描述里的数值写在花括号中，如 增加暴击率:{66%}。"""
    return re.sub(r"[{}]", "", s or "")


def parse_badge(root):
    out = {}
    for s in root.iter("s"):
        did = _int(s.get("defineId"))
        if did is None:
            continue
        levels = {}
        for l in s.iter("l"):
            lv = _int(l.get("level"))
            if lv is not None:
                levels[lv] = {"name": l.get("name") or "", "effect": l.get("effectDesc") or "",
                              "props": l.get("propsStr") or ""}
        # materialStrToActivate：专属元魂的激活材料，同一精灵的几条专属元魂共用同一材料（官方归属依据）
        out[did] = {"name": s.get("name") or "", "type": _int(s.get("type")) or 0,
                    "effect": s.get("effectDesc") or "", "props": s.get("propsStr") or "",
                    "material": s.get("materialStrToActivate") or "",
                    "levels": levels}
    return out


def parse_astrolabe(root):
    out = {}
    for s in root.iter("s"):
        did = _int(s.get("defineId"))
        if did is None:
            continue
        kind = ASTROLABE_KINDS.get(s.get("locatedTypeId"))
        if kind is None:
            kind = "专属星灵" if s.get("exclusive") == "1" else "星灵"
        out[did] = {"name": s.get("name") or "", "kind": kind, "basic": s.get("basicBuff") or "",
                    "twinkle_desc": s.get("twinkleBuff") or "",
                    "twinkle_props": s.get("twinkleProps") or "",
                    # 官方槽位类型原值与功能分类（allSigns 是攻击/防御/辅助/boss克星/专属，
                    # 不是红色/金色分类；颜色在本轮缓存里没有直接字段，见 scheme.py 顶部说明）
                    "located_type_id": _int(s.get("locatedTypeId")),
                    "exclusive": s.get("exclusive") == "1",
                    "all_signs": s.get("allSigns") or "",
                    "battle_power": _int(s.get("battlePower"))}
    return out


def parse_stargod(root):
    out = {}
    for s in root.iter("s"):
        did = _int(s.get("defineId"))
        if did is None:
            continue
        levels = {}
        for l in s.iter("l"):
            lv = _int(l.get("level"))
            if lv is not None:
                levels[lv] = {"props": l.get("battleProperty") or "", "desc": _clean_desc(l.get("desc"))}
        out[did] = {"name": s.get("name") or "", "levels": levels}
    return out


def parse_shenjue(swf_bytes, module):
    for data in abc_blocks(swf_bytes):
        abc = AbcFile(data)
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != "SE_SacredEquipmentConfig":
                continue
            table = evaluate_cinit(abc, cl["cinit"]).get("SACRED_EQUIPMENT_CONFIG")
            if not isinstance(table, dict):
                break
            out = {}
            for rec in table.values():
                did = _int(rec.get("id")) if isinstance(rec, dict) else None
                if did is not None:
                    out[did] = {"name": str(rec.get("name") or ""), "desc": str(rec.get("desc") or "")}
            return out
    raise ConfigError("%s 中找不到 SE_SacredEquipmentConfig.SACRED_EQUIPMENT_CONFIG，资源结构可能已变化" % module)


def load_config(files):
    """files：fetch_all 返回的 Resources.files，需含 4 个养成模块。"""
    return ProgConfig(
        badge=parse_badge(_xml(files["petbadgeservice"], "PetBadgeConfig_sXMLClass", "petbadgeservice")),
        astrolabe=parse_astrolabe(_xml(files["astrolabeservice"], "AstrolabeConfig_sXMLClass",
                                       "astrolabeservice")),
        stargod=parse_stargod(_xml(files["stargodservice"], "Sgsv3Config_sXMLClass", "stargodservice")),
        shenjue=parse_shenjue(files["sacredequipmentservice"], "sacredequipmentservice"),
    )
