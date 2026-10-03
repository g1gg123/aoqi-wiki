"""输入来源 → BattleInput：战报、阵型代码 + 背包导出、保存的敌方阵容。"""
import copy
import json
import os

from aoqi_client.formation_code import build_slots, decode, pets_by_base, race_info
from aoqi_client.panel import progression_props

from .assemble import assemble_unit
from .damage import skill_multiplier
from .model import DEFAULT_SCENE, PANEL_KEYS, RELATIONS, uid_of
from .progression_plugins import progression_items
from .skills import parse_skill
from .sources import _skill_desc, apply_swaps, enemy_panels, hero_bonus, panel_from_raw, team_heroes


def slot_from_xy(x, y):
    """战报坐标 → 格子编号。用灵初路因加德第三阵核对：布阵 ps 第 n 项的单位坐标满足 n = y*3 + x。"""
    return int(y) * 3 + int(x)


def _first_int(value):
    try:
        return int(str(value).split(",")[0])
    except (TypeError, ValueError):
        return None


def _number(value):
    """极限战斗力等字段：能转成数值（int 或 float）时返回，否则 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip()
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return None


def skill_entry(src, sid):
    """技能 ID（可能是逗号分隔的列表，取第一个）→ {"id", "multiplier", "count", "clauses"}；倍率读不出时为 None。"""
    sid = None if sid in (None, "", 0, "0") else _first_int(sid)
    if sid is None:
        return {"id": None, "multiplier": None, "count": 1, "clauses": []}
    desc = _skill_desc(src, sid)
    parsed = parse_skill(desc)
    return {"id": sid, "multiplier": skill_multiplier(desc),
            "count": (parsed["attack"] or {}).get("count", 1), "clauses": parsed["clauses"]}


def skill_book_from_report(src, battle):
    """按单位收集战报实际技能，去重并保留首次出现顺序；首位 1/2 推断类别（待验证）。"""
    book = {}
    for action in battle.get("actions") or []:
        source = action.get("source")
        sid = action.get("skill_id")
        if action.get("kind") != "skill" or not source or sid is None:
            continue
        uid = uid_of(source["team_id"], source["fighter_id"])
        entries = book.setdefault(uid, {})
        key = str(sid)
        if key not in entries:
            entry = skill_entry(src, sid)
            entry["kind_hint"] = {"1": "normal", "2": "ultimate"}.get(key[0])
            entries[key] = entry
    return book


def _progression_codes(record, keys=("sgs", "badge", "astrolabe")):
    """背包原始记录 → 三类养成编码（星神 / 元魂 / 天迹星轮）；缺项写 None。"""
    if not record:
        return None
    return {"stargod": record.get("sgs"), "astrolabe": record.get("astrolabe"), "badge": record.get("badge")}


def _assemble(src, units, entry_ids, handler_races, progressions=None, plugins=None):
    """给每个单位挂词条/养成插件与专属处理器，返回 {uid: 未建模清单}。

    progressions 为 {uid: {"stargod", "astrolabe", "badge"} 三类编码}；src 没有 cfg 时当作没有养成数据。
    未建模的养成条目按「星神：<名称>（N级）」追加到该单位的 entries，与词条一起进入 sources.unmodeled。
    敌方关卡单位的养成编码来自布阵模板，与我方一样交给养成插件解码器。
    """
    codes = progressions or {}
    cfg = src.get("cfg")
    out = {}
    for u in units:
        pet = (src.get("dictionary") or {}).get(str(u["race_id"])) or {}
        u["job"] = pet.get("job")
        items, unmodeled = [], []
        if cfg is not None:
            items, unmodeled, _w = progression_items(codes.get(u["uid"]), cfg, plugins)
        r = assemble_unit(u, _skill_desc(src, pet.get("legendSkillNo")), entry_ids, handler_races, items)
        out[u["uid"]] = {"race_id": u["race_id"], "name": u["name"], "clauses": r["clauses"],
                         "entries": list(r["entries"]) + unmodeled}
    return out


def hero_entry(src, sid):
    if not sid:
        return None
    bonus = hero_bonus(_skill_desc(src, sid))
    if bonus is None:
        return {"skill_id": int(sid), "stats": 0, "hp": 0, "damage_up": None, "damage_taken_down": None,
                "parsed": False}
    return {"skill_id": int(sid), "stats": bonus["stats"], "hp": bonus["hp"], "damage_up": bonus["damage_up"],
            "damage_taken_down": bonus["damage_taken_down"], "parsed": True}


def _panel_keys(panel):
    return {k: panel[k] for k in PANEL_KEYS if k in panel}


def _dictionary_element(src, race_id):
    pet = (src.get("dictionary") or {}).get(str(race_id)) or {}
    element = pet.get("attributes")
    return None if element in (None, "", "0", 0) else element


def _stage_defense_plugin(uid, amount):
    """关卡 40130：开战时把固定双防降低落到单位状态。"""
    plugin_id = "stage:40130:%s" % uid
    return {"id": plugin_id, "plugin": {
        "id": plugin_id, "name": "关卡双防降低定值", "status": "待验证",
        "triggers": [{"when": "开战", "target": "自身", "do": [
            {"effect": "属性加成", "stat": "超物防", "value": -amount},
            {"effect": "属性加成", "stat": "超魔防", "value": -amount},
        ]}],
    }}


ELEMENT_SKILLS = {
    507396: {"element": "27", "text": "1.将1位精灵的属性变为神无极；2.令全阵神无极精灵获得[元素活化]，并获得[至元御寰]（持续3个大回合）"},
    507517: {"element": "25", "text": "1.将1位精灵的属性变为神光；2.进入战斗时，令己阵所有神光精灵获得[元素活化]"},
}


def _element_skill_plugin(skill_id, uid, original):
    """转换技已改写的属性由战报提供；这里只给匹配属性的敌方单位挂整场状态。"""
    plugin_id = "元素技:%s:%s" % (skill_id, uid)
    return {"id": plugin_id, "plugin": {
        "id": plugin_id, "name": "元素活化", "status": "待验证",
        "source": {"kind": "官方元素技", "skill_id": skill_id, "text": original}, "note": original,
        "triggers": [{"when": "开战", "target": "自身", "do": [
            {"effect": "加状态", "name": "元素活化"},
        ]}],
    }}


def _scene(scene):
    sc = copy.deepcopy(DEFAULT_SCENE)
    sc.update(scene or {})
    return sc


def _vigour(unit):
    return (unit.get("initial") or {}).get("vigour") or 0


def _infer_relations(units, warnings):
    """战报不含契约/召唤/神使关系：同一阵营同一格子有多个单位时，按起始气势推断主体，其余归为神使。

    主体取起始气势最高者（并列时取先出现者）；同格超过两个单位时同样处理，不报错。
    """
    groups = {}
    for u in units:
        groups.setdefault((u["team"], u["slot"]), []).append(u)
    for (team, slot), group in sorted(groups.items()):
        if len(group) < 2:
            continue
        main = group[0]
        for u in group[1:]:
            if _vigour(u) > _vigour(main):
                main = u
        for u in group:
            if u is main:
                continue
            u["relation"] = {"kind": "神使", "owner": main["uid"]}
            warnings.append("队 %d 的 %d 号格有多个单位，战报不含关联信息，按同格推断 %s 为 %s 的神使（待验证）"
                            % (team, slot, u["uid"], main["uid"]))


def from_report(src, battle, raws, swaps=(), formation_id=None, enemy_panel_overrides=None, scene=None,
                entry_ids=(), handler_races=(), plugins=None):
    """战报 → BattleInput。开战值（生命、气势、灵盾）直接取自战报；面板：我方按背包编码重算（可替换星神），
    敌方取布阵模板（formation_id）或用户提供的面板，都没有时为 None。战报不含契约/召唤/神使关系，
    同格多个单位按起始气势推断（见 _infer_relations）。

    我方单位在 raws 中有原始记录时，取极限战斗力（xzdl）与三类养成编码；敌方单位从布阵模板取编码，
    两方都用于自动装配养成插件。布阵元素技 507396/507517 按战报中的改后属性给敌方挂[元素活化]。
    """
    warnings = []
    enemies, formation_info = {}, {}
    if formation_id:
        enemies, formation_info, w = enemy_panels(src, formation_id)
        warnings += w
        if not isinstance(formation_info, dict) or "transformSkill" not in formation_info:
            formation_info = (src.get("formations") or {}).get(str(formation_id)) or {}
    transform = formation_info.get("transformSkill") if isinstance(formation_info, dict) else None
    transform_id = None
    if transform not in (None, "", 0, "0"):
        transform_text = str(transform).split("&", 1)[0].strip()
        try:
            transform_id = int(transform_text)
        except ValueError:
            warnings.append("元素技 %s 未建模" % transform_text)
        if transform_id is not None and transform_id not in ELEMENT_SKILLS:
            warnings.append("元素技 %s 未建模" % transform_id)
    overrides = enemy_panel_overrides or {}
    units, progressions = [], {}
    book = skill_book_from_report(src, battle)
    for f in battle.get("fighters") or []:
        team, fid = f["team_id"], f["fighter_id"]
        raw = f.get("raw") or {}
        record, panel = None, None
        if team == 0 and fid in raws:
            record = apply_swaps(raws[fid], swaps)
            p, w = panel_from_raw(src, record)
            warnings += ["我方 %s：%s" % (fid, x) for x in w]
            panel = _panel_keys(p)
        elif team == 1 and fid in enemies:
            panel = _panel_keys(enemies[fid]["panel"])
        elif team == 1 and str(fid) in overrides:
            panel = dict(overrides[str(fid)])
        if panel is None:
            warnings.append("队 %d 单位 %s（%s）没有面板，涉及它的伤害将标记为不支持" % (team, fid, f.get("name")))
        unit = {
            "uid": uid_of(team, fid), "team": team, "fighter_id": fid, "race_id": f.get("race_id"),
            "element": raw.get("attr") or None,
            "name": f.get("name") or "", "slot": slot_from_xy(f["position"]["x"], f["position"]["y"]),
            "panel": panel,
            "skills": {"normal": skill_entry(src, raw.get("nskill")), "ultimate": skill_entry(src, raw.get("uskills"))},
            "relation": None, "plugins": [], "tags": [],
            "initial": {"max_hp": f.get("max_hp"), "hp": f.get("hp"), "vigour": f.get("vigour"),
                        "shield": raw.get("shp") or 0},
        }
        if team == 1 and fid in enemies:
            reduction = (enemies[fid].get("stage") or {}).get("双防降低定值")
            if reduction:
                unit["plugins"].append(_stage_defense_plugin(unit["uid"], reduction))
            element_skill = ELEMENT_SKILLS.get(transform_id)
            if element_skill and str(unit["element"]) == element_skill["element"]:
                unit["plugins"].append(_element_skill_plugin(transform_id, unit["uid"], element_skill["text"]))
        catalog_ids = (unit["skills"]["normal"]["id"], unit["skills"]["ultimate"]["id"])
        unit["skill_book"] = {k: v for k, v in book.get(unit["uid"], {}).items() if int(k) not in catalog_ids}
        if record is not None:
            power_max = _number(record.get("xzdl"))
            if power_max is not None:
                unit["power_max"] = power_max
            progressions[unit["uid"]] = _progression_codes(record)
        elif team == 1 and fid in enemies:
            progressions[unit["uid"]] = enemies[fid].get("codes") or {}
        units.append(unit)
    _infer_relations(units, warnings)
    unmodeled = _assemble(src, units, entry_ids, handler_races, progressions, plugins)
    heroes = {"0": None, "1": None}
    for team, sid in team_heroes(battle).items():
        heroes[str(team)] = hero_entry(src, sid)
    battle_scene = _scene(scene)
    battle_scene["restraint"] = src.get("restraint")
    return {"version": 1, "units": units, "heroes": heroes, "scene": battle_scene,
            "sources": {"kind": "report", "battle_id": battle.get("battle_id"), "formation_id": formation_id,
                        "note": "战报不含契约/召唤/神使关系，同格多个单位按起始气势推断："
                                "气势最高者为主体，其余为神使（待验证）", "unmodeled": unmodeled}}, warnings


def lineup_from_input(inp):
    """从战斗输入中取出敌方阵容（队伍 1），用于同一关反复推演。"""
    return {"version": 1, "units": [copy.deepcopy(u) for u in inp["units"] if u["team"] == 1],
            "hero": copy.deepcopy(inp["heroes"].get("1")), "sources": copy.deepcopy(inp.get("sources", {}))}


def save_lineup(path, lineup):
    """写出敌方阵容；父目录不存在时自动建立。"""
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(lineup, stream, ensure_ascii=False, indent=2)


def load_lineup(path):
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("units"), list):
        raise ValueError("敌方阵容文件格式不对：%s" % path)
    if any(not isinstance(u, dict) or u.get("team") != 1 for u in data["units"]):
        raise ValueError("敌方阵容只能包含队伍 1 的单位：%s" % path)
    return data


PANEL_FROM_ROSTER = {"生命": "hp", "速度": "speed", "超物攻": "super_phy_atk", "超魔攻": "super_mag_atk",
                     "超物防": "super_phy_def", "超魔防": "super_mag_def", "暴击率": "crit", "防暴率": "anti_crit",
                     "命中率": "hit", "闪避率": "evade", "破击率": "strike", "格挡率": "block",
                     "强化之力": "strengthen_power", "抵抗之力": "resist_power"}


def _roster_unit(src, pet, slot, warnings):
    """背包导出的一只精灵 → 我方单位。面板直接用服务器最终面板（已含养成），起始气势从养成编码重算。

    养成编码解码的警告按「我方 <实例ID>：…」追加到 warnings，避免未知养成被当成起始气势 0。
    背包记录里的极限战斗力（power_max）为数值时一并写入，供按极限战力选人的规则使用；
    星神编码不在单位里落地，由 from_formation 收集后交给 _assemble。
    """
    raw = pet.get("raw") or {}
    props, w = progression_props(raw.get("sgs"), raw.get("badge"), raw.get("astrolabe"), src["cfg"])
    warnings += ["我方 %s：%s" % (pet["instance_id"], x) for x in w]
    panel = {k: pet.get(v) for k, v in PANEL_FROM_ROSTER.items()}
    panel["起始气势"] = props.get("起始气势", 0.0)
    unit = {"uid": uid_of(0, pet["instance_id"]), "team": 0, "fighter_id": pet["instance_id"],
            "race_id": pet["race_id"], "element": _dictionary_element(src, pet["race_id"]),
            "name": pet.get("name") or "", "slot": slot, "panel": panel,
            "skills": {"normal": skill_entry(src, raw.get("ns")), "ultimate": skill_entry(src, raw.get("us"))},
            "relation": None, "plugins": [], "tags": [], "initial": None}
    power_max = _number(pet.get("power_max"))
    if power_max is not None:
        unit["power_max"] = power_max
    return unit


def from_formation(src, code, roster, lineup, instance_choice=None, scene=None, entry_ids=(), handler_races=(),
                   plugins=None):
    """阵型代码 + 背包导出 + 敌方阵容 → BattleInput。

    站位、关联关系、英雄技来自阵型代码；面板来自背包。同一本体有多只时默认取战斗力最高者，
    instance_choice={本体raceId: 实例ID} 可指定，指定的实例必须属于该本体（经图鉴 groupRaceId 归一），
    否则抛 ValueError。阵型代码中 sc.p（含义未确认）原样记入 sources.extra。
    我方三类养成编码（星神/星轮/元魂）取自背包记录；敌方已保存的插件保留，并按插件 ID 避免重复装配。
    """
    decoded = decode(code)
    info = race_info(src["dictionary"])
    pets = list(roster.get("pets") or [])
    by_base = pets_by_base(pets, info)
    for base, iid in (instance_choice or {}).items():
        base = int(base)
        chosen = [p for p in pets if p["instance_id"] == iid]
        if not chosen:
            raise ValueError("背包里没有实例 %s" % iid)
        if chosen[0] not in by_base.get(base, []):
            actual = [b for b, group in by_base.items() if chosen[0] in group]
            raise ValueError("背包里实例 %s 的本体是 %s，不是 %s" % (iid, actual[0] if actual else "未知", base))
        by_base[base] = chosen
    slots, warnings = build_slots(decoded, by_base, info)
    units, placed, progressions = [], {}, {}

    def take_progression(pet, unit):
        raw = pet.get("raw") or {}
        progressions[unit["uid"]] = {"stargod": pet.get("stargod") or raw.get("sgs"),
                                     "astrolabe": raw.get("astrolabe"), "badge": raw.get("badge")}

    for s in slots:
        for note in s["notes"]:
            if note.startswith("另有候选"):
                warnings.append("%d 号格 %s：%s" % (s["slot"], s["base_name"], note))
        if s["base_race_id"] is None:
            continue
        if s["pet"] is None:
            warnings.append("%d 号格的 %s 未拥有，已跳过" % (s["slot"], s["base_name"]))
            continue
        if s["pet"]["instance_id"] in placed:
            continue
        unit = _roster_unit(src, s["pet"], s["slot"], warnings)
        units.append(unit)
        placed[s["pet"]["instance_id"]] = unit
        take_progression(s["pet"], unit)
    for s in slots:
        if not s["link_type"] or s["link_pet"] is None or s["pet"] is None:
            continue
        if s["link_type"] not in RELATIONS:
            warnings.append("%d 号格的关联类型 %s 未知，未建立关联" % (s["slot"], s["link_type"]))
            continue
        owner = placed[s["pet"]["instance_id"]]
        linked = placed.get(s["link_pet"]["instance_id"])
        if linked is None:                    # 与主体同格的关联精灵（神使）
            linked = _roster_unit(src, s["link_pet"], s["slot"], warnings)
            units.append(linked)
            placed[s["link_pet"]["instance_id"]] = linked
            take_progression(s["link_pet"], linked)
        linked["relation"] = {"kind": s["link_type"], "owner": owner["uid"]}
    sc_part = decoded.get("sc") or {}
    hero_sid = (sc_part.get("h") or {}).get("i")
    enemy = [copy.deepcopy(u) for u in lineup["units"]]
    for unit in enemy:
        if "element" not in unit:
            unit["element"] = _dictionary_element(src, unit.get("race_id"))
    unmodeled = _assemble(src, units + enemy, entry_ids, handler_races, progressions, plugins)
    battle_scene = _scene(scene)
    battle_scene["restraint"] = src.get("restraint")
    return {"version": 1, "units": units + enemy,
            "heroes": {"0": hero_entry(src, hero_sid), "1": copy.deepcopy(lineup.get("hero"))},
            "scene": battle_scene,
            "sources": {"kind": "formation_code", "formation_index": decoded.get("i"), "extra": sc_part.get("p"),
                        "enemy": copy.deepcopy(lineup.get("sources", {})), "unmodeled": unmodeled}}, warnings
