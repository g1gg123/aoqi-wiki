"""精灵面板计算：基础种族值 + 天赋 + 源兽神觉 + 养成属性 → 最终面板（未计入战斗加成）。

公式已用背包 84 只精灵核对：天赋满值（模板常见情况）时，生命、速度、超四维全部与服务器
最终面板一致；天赋带小数的精灵因背包只给出取整后的天赋，会有几十点以内的偏差。
详见 docs/research/2026-10-02-panel-formula-and-enemy-panels.md。
"""
import math
import re
from collections import defaultdict

from .progression import SPECIALS, decode_astrolabe, decode_badge, decode_stargod, parse_props

SUPER = ["超物攻", "超魔攻", "超物防", "超魔防"]
ATTACKS = SUPER[:2]
ALL_RATE = "全属性率"
# 挑战模板的天赋档位：1/2/3 档分别为 80 的 1、1.25、1.5 倍
GIFT_GRADE = {1: 80.0, 2: 100.0, 3: 120.0}

_PETDATA = re.compile(r"<petdata\b[^>]*/>")
_ATTR = re.compile(r'(\w+)="([^"]*)"')


class PanelError(Exception):
    pass


def parse_base_stats(xml_text, prop_names):
    """PetDataService 的 petdata XML → {raceId: {"growth": 成长系数, "stats": {种族值名: 数值}}}。

    prop_names 取自 interfaces 的 PetDataBaseStats.PROPS，决定 BaseStatuses 数组的顺序。
    """
    out = {}
    for m in _PETDATA.finditer(xml_text):
        attrs = dict(_ATTR.findall(m.group(0)))
        try:
            race = int(attrs["RaceId"])
            values = [float(x or 0) for x in attrs.get("BaseStatuses", "").split("#")]
        except (KeyError, ValueError):
            continue
        if len(values) != len(prop_names):
            continue
        out[race] = {"growth": float(attrs.get("growthValue") or 0),
                     "stats": dict(zip(prop_names, values))}
    if not out:
        raise PanelError("没有在 PetDataService 中找到精灵基础数据")
    return out


def sacred_plans(table):
    """SE_StarUpgradeConfig / SE_StageUpgradeConfig 的方案表 → {方案ID: {等级: [6 项数值]}}。

    每个方案是 Call(..., [编号, 方案ID, [每级 Call(等级, [超物攻, 超魔攻, 超物防, 超魔防, 生命, 速度], ...)]])。
    """
    out = {}
    for pid, call in table.items():
        levels = {}
        for entry in call.args[2]:
            levels[int(entry.args[0])] = [float(x) for x in entry.args[1]]
        out[str(pid)] = levels
    return out


def sacred_props(head, star_level, stage_level, star_plans, stage_plans, names):
    """源兽神觉的定值加成。head 为「源兽ID#星级方案#阶级方案」，等级为 None 时取该方案最高级。"""
    try:
        _, star_plan, stage_plan = head.split("#")
        stars, stages = star_plans[star_plan], stage_plans[stage_plan]
    except (ValueError, KeyError):
        raise PanelError("源兽神觉方案无法识别：%r" % head)
    star_level = max(stars) if star_level is None else star_level
    stage_level = max(stages) if stage_level is None else stage_level
    if star_level not in stars or stage_level not in stages:
        raise PanelError("源兽神觉方案 %s 没有 %s 星 / %s 阶" % (head, star_level, stage_level))
    return dict(zip(names, [a + b for a, b in zip(stars[star_level], stages[stage_level])]))


def progression_props(stargod, badge, astrolabe, cfg):
    """星神、元魂、天迹星轮的属性合计。返回 (props, warnings)。

    - 专属元魂编码第二段为 0 表示未激活，不计入（见 decode_badge）。
    - 星轮点亮的节点计入基础属性（核心/连结/星灵都有全属性率），闪耀的星灵再计入闪耀属性。
    """
    props = defaultdict(float)
    warnings = []
    sg, w = decode_stargod(stargod, cfg)
    warnings += w
    bd, w = decode_badge(badge, cfg)
    warnings += w
    ast, w = decode_astrolabe(astrolabe, cfg)
    warnings += w
    for item in sg + bd:
        if item["active"]:
            for k, v in item["props"].items():
                props[k] += v
    for item in ast:
        d = cfg.astrolabe.get(item["id"])
        if not d or not item["lit"]:
            continue
        for k, v in parse_props(d["basic"]).items():
            props[k] += v
        if item["twinkle"]:
            for k, v in parse_props(d["twinkle_props"]).items():
                props[k] += v
    return dict(props), warnings


def compute_panel(level, growth, stats, gifts, equip, props):
    """按已核对的公式计算面板。

    L = 等级 × 成长系数：
    - 生命 = (0.06L·种族 + 0.18L·天赋 + 20L + 源兽 + 定值) × (1 + 生命率 + 全属性率)
    - 速度 = ((0.06L·种族 + 0.18L·天赋 + 20L) / 20 + 源兽 + 定值) × (1 + 速度率)
    - 超攻 = (0.12L·种族 + 0.18L·天赋 + 20L + 源兽 + 定值) × (1 + 对应率 + 全属性率)
    - 超防 = 同上，但没有 20L 项
    整数项向下取整；特殊属性 = 种族自带 + 养成；强化/抵抗之力 = 本体 + 装备项。
    """
    p = defaultdict(float, props)
    e = defaultdict(float, equip)
    L = level * growth
    panel = {}
    hp = (0.06 * L * stats["生命种族"] + 0.18 * L * gifts["生命"] + 20 * L + e["生命"] + p["生命"])
    panel["生命"] = math.floor(hp * (1 + p["生命率"] + p[ALL_RATE]))
    spd = (0.06 * L * stats["速度种族"] + 0.18 * L * gifts["速度"] + 20 * L) / 20 + e["速度"] + p["速度"]
    panel["速度"] = math.floor(spd * (1 + p["速度率"]))
    for name in SUPER:
        base = 0.12 * L * stats[name + "种族"] + 0.18 * L * gifts[name] + e[name] + p[name]
        if name in ATTACKS:
            base += 20 * L
        panel[name] = math.floor(base * (1 + p[name + "率"] + p[ALL_RATE]))
    for name in SPECIALS:
        panel[name] = round(stats.get(name, 0.0) + p[name], 6)
    panel["强化之力"] = math.floor(p["强化之力"] + p["强化之力装备"])
    panel["抵抗之力"] = math.floor(p["抵抗之力"] + p["抵抗之力装备"])
    panel["起始气势"] = p["起始气势"]
    return panel


def panel_from_codes(codes, base, cfg, star_plans, stage_plans, equip_names):
    """由 template_codes 的结果和基础数据算出面板，返回 (panel, warnings)。"""
    props, warnings = progression_props(codes["stargod"], codes["badge"], codes["astrolabe"], cfg)
    equip = sacred_props(codes["sacred"], None, None, star_plans, stage_plans, equip_names)
    panel = compute_panel(codes["level"], base["growth"], base["stats"], codes["gifts"], equip, props)
    return panel, warnings


def template_key(race_id, dictionary):
    """模板配方的键：图鉴 groupRaceId 非 0 时用它（皮肤/形态归到本体），否则用 raceId。"""
    pet = dictionary.get(str(race_id)) or {}
    try:
        group = int(pet.get("groupRaceId") or 0)
    except (TypeError, ValueError):
        group = 0
    return str(group or race_id)


def template_codes(recipe, template_id, gift_names, wildcard_converted=True):
    """IdealProductionContents.PET_CONFIGS 的配方 → 各养成编码。

    支持模板 2「完美极品」（推荐金星 8 级，不配万变）、模板 3「超完美极品」（推荐红星 8 级，不配万变）
    以及模板 5「挑战用完美极品」（推荐金星 8 级 + 万变金星）。
    wildcard_converted=False 时模板 5 的万变金星保持原样（79:8，没有效果）：精灵试用的「完美」养成不会把
    万变金星变成推荐星神；模板 2/3 不含万变星神，不受此参数影响。
    """
    tid = str(template_id)
    if tid not in ("2", "3", "5"):
        raise PanelError("暂不支持养成模板 %s，目前支持模板 2「完美极品」、3「超完美极品」、5「挑战用完美极品」" % template_id)
    try:
        grades = [int(x) for x in recipe[1].split("#")]
        gifts = dict(zip(gift_names, [GIFT_GRADE[g] for g in grades]))
        if tid == "2":
            stars = ["%s:8" % x.strip() for x in recipe[5].split(",") if x.strip()]
        elif tid == "3":
            stars = ["%s:8" % x.strip() for x in recipe[7].split(",") if x.strip()]
        elif tid == "5":
            stars = ["%s:8" % x.strip() for x in recipe[5].split(",") if x.strip()]
            stars.append("%s:8:79" % recipe[6] if wildcard_converted else "79:8")
        return {"level": int(recipe[0]), "gifts": gifts, "stargod": "#".join(stars),
                "badge": recipe[10], "astrolabe": recipe[12], "sacred": recipe[14]}
    except (IndexError, KeyError, ValueError):
        raise PanelError("模板配方格式不对：%r" % (recipe,))
