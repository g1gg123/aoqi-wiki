"""试用模拟器：布阵（阵型代码结构 + 附加项）→ 战斗输入；对手阵容消息 → 敌方单位；校验。

一方阵容 Side = {"formation": 阵型代码解码结构（ps、sc）, "extras": {"p<格>"/"a<格>": {...}},
"affix": 0–9, "scene_plugins_off": [...], "scene_plugins_add": [...], "pvp": None 或 {...}}。
设计见 docs/superpowers/specs/2026-10-09-trial-simulator-design.md 第三、五节。
"""
from aoqi_client.formation_code import FormationCodeError, encode
from aoqi_client.panel import template_key
from aoqi_client.summon import base_race

from .initial import companion_hp_rate, initial_state
from .inputs import (ELEMENT_SKILLS, _add_hero_skill_effects, _apply_formation_code, _assemble,
                     _dictionary_element, _element_skill_plugin, _infer_active_psychics, _number,
                     _panel_keys, _progression_codes, _scene, apply_unit_plugins, from_formation,
                     hero_entry, skill_entry)
from .model import PANEL_KEYS, InputError, normalize_input, uid_of
from .presets import PresetError, build_scene
from .sources import _legend, panel_from_raw, template_panel

WHITEBOARD_RACE = 166645                  # [灵初]御界次元·龙尊（白板精英），图鉴 job 32 → 魔法、属性 27
WHITEBOARD_HP_BASE = 5544                 # 开战生命 = 设定值 + 5544（实测 3632～5608 浮动，原因未明）
WHITEBOARD_RANGES = {"生命": (10000000, 1000000000), "超物攻": (100000, 3000000), "超魔攻": (100000, 3000000),
                     "超物防": (100000, 3000000), "超魔防": (100000, 3000000)}
LINK_KINDS = {None: "契约", 1: "召唤", 2: "神使"}
SIDE_NAMES = {0: "左阵", 1: "右阵"}


class LineupError(ValueError):
    """布阵不合法；details 是逐条中文原因。"""

    def __init__(self, message, details=None):
        ValueError.__init__(self, message)
        self.details = list(details or [message])


def _int_or_none(value):
    number = _number(value)
    if number is None or number in (-1, 0):
        return None
    return int(number)


def _opponent_unit(src, record, slot, warnings):
    p, w = panel_from_raw(src, record)
    warnings += ["对手 %s：%s" % (record.get("id"), x) for x in w]
    race = int(record["r"])
    pet = (src.get("dictionary") or {}).get(str(race)) or {}
    return {"uid": uid_of(1, int(record["id"])), "team": 1, "fighter_id": int(record["id"]), "race_id": race,
            "element": _dictionary_element(src, race), "name": pet.get("orgName") or record.get("n") or "",
            "slot": slot, "panel": _panel_keys(p),
            "skills": {"normal": skill_entry(src, record.get("ns")), "ultimate": skill_entry(src, record.get("us"))},
            "relation": None, "plugins": [], "tags": [], "initial": None}


def lineup_from_opponent(src, opponent):
    """对手阵容消息（opponents_from_* 的一项）→ (formation, units, progressions, extra, warnings)。"""
    cf = opponent.get("cf") or {}
    records = opponent.get("records") or {}
    try:
        ids = [int(x) for x in str(cf.get("ps") or "").split("#")]
    except ValueError:
        raise LineupError("对手站位 ps 格式不对：%r" % cf.get("ps"))
    if len(ids) != 9:
        raise LineupError("对手站位 ps 应为 9 项，实际 %d 项" % len(ids))
    warnings, units, progressions, by_id = [], [], {}, {}
    for slot, rid in enumerate(ids):
        if not rid:
            continue
        record = records.get(rid)
        if record is None:
            warnings.append("对手 %d 号格的精灵记录 %d 不在消息里，已跳过" % (slot, rid))
            continue
        unit = _opponent_unit(src, record, slot, warnings)
        units.append(unit)
        by_id[rid] = unit
        progressions[unit["uid"]] = _progression_codes(record)
    entries = {}
    for rid, unit in list(by_id.items()):
        entries[rid] = {"p": unit["slot"], "r": unit["race_id"]}
    for rid, owner in list(by_id.items()):
        record = records[rid]
        contract = _int_or_none(record.get("sepi"))
        if contract is not None:
            linked = by_id.get(contract)
            if linked is None:
                warnings.append("对手精灵 %d 的契约精灵 %d 不在站位里" % (rid, contract))
            else:
                linked["relation"] = {"kind": "契约", "owner": owner["uid"]}
        companion = _int_or_none(record.get("cepi"))
        if companion is not None:
            crec = records.get(companion)
            if crec is None:
                warnings.append("对手精灵 %d 的附属精灵 %d 不在消息里" % (rid, companion))
            else:
                unit = _opponent_unit(src, crec, owner["slot"], warnings)
                unit["relation"] = {"kind": "神使", "owner": owner["uid"]}
                units.append(unit)
                progressions[unit["uid"]] = _progression_codes(crec)
                entries[rid].update({"ar": 2, "a": {"p": owner["slot"], "r": unit["race_id"]}})
    sc = {}
    hero = _int_or_none(cf.get("hs"))
    psychic = _int_or_none(cf.get("pcs"))
    if hero is not None:
        sc["h"] = {"i": hero}
    if psychic is not None:
        sc["p"] = {"i": psychic}
    element = None
    tsd = str(cf.get("tsd") or "")
    if tsd:
        head, _sep, rest = tsd.partition("&")
        target_id = rest.split(":", 1)[0] if rest else ""
        try:
            skill = int(head)
            target = by_id.get(int(target_id)) if target_id else None
            element = (skill, target["uid"] if target else None)
        except ValueError:
            warnings.append("对手元能技 tsd 格式不认识：%s" % tsd)
    addpi = cf.get("addpi")
    extra = {"affix": addpi if type(addpi) is int and 0 <= addpi <= 9 else 0,
             "hero_skill": hero, "psychic_skill": psychic, "element_skill": element}
    formation = {"ps": [entries[rid] for rid in ids if rid in entries], "sc": sc}
    return formation, units, progressions, extra, warnings


def _attack_kind_of(pet):
    tens = str(pet.get("job") or "")[:1]
    return {"2": "物", "3": "魔"}.get(tens)


def _unit_skeleton(src, entry, team, fid, panel):
    race = int(entry["r"])
    pet = (src.get("dictionary") or {}).get(str(race)) or {}
    return {"uid": uid_of(team, fid), "team": team, "fighter_id": fid, "race_id": race,
            "element": _dictionary_element(src, race), "name": pet.get("orgName") or str(race),
            "slot": entry["p"], "panel": panel,
            "skills": {"normal": skill_entry(src, pet.get("norSkillNo")),
                       "ultimate": skill_entry(src, pet.get("ultSkillNo"))},
            "relation": None, "plugins": [], "tags": [], "initial": None}


def _whiteboard_unit(src, entry, extra, team, fid, hero):
    """白板精英：面板全 0、开战生命直接写 initial（与 --unit-panel 的表示一致）。"""
    data = (extra or {}).get("whiteboard") or {}
    panel = dict((k, 0) for k in PANEL_KEYS)
    for key in WHITEBOARD_RANGES:
        panel[key] = data.get(key)
    pet = (src.get("dictionary") or {}).get(str(entry["r"])) or {}
    hp = int(data.get("生命") or 0) + WHITEBOARD_HP_BASE + int((hero or {}).get("hp") or 0)
    panel["生命"] = 0                              # 开战生命直接写 initial；面板生命只作「基础生命」用，白板记 0
    unit = _unit_skeleton(src, entry, team, fid, panel)
    unit["element"] = str(data.get("element") or pet.get("attributes") or "27")
    unit["attack_kind"] = data.get("attack_kind") or _attack_kind_of(pet)
    unit["initial"] = {"max_hp": hp, "hp": hp, "vigour": 50, "shield": 0}
    return unit


def _template_unit(src, entry, team, fid, errors, where):
    template = template_panel(src, entry["r"], 5, wildcard_converted=False)
    if template.get("panel") is None:
        errors.append("%s raceId %s 没有养成模板 5" % (where, entry["r"]))
        return None, None
    unit = _unit_skeleton(src, entry, team, fid, _panel_keys(template["panel"]))
    unit["trial_template"] = template["template_key"]
    unit["_template_warnings"] = ["%s：%s" % (where, w) for w in template.get("warnings") or []]
    return unit, template.get("codes") or {}


def side_units(src, side, team):
    """一方阵容 → (单位列表, 养成编码 {uid: codes}, warnings)；不合法时抛 LineupError（逐格列出）。"""
    dictionary = src.get("dictionary") or {}
    formation = side.get("formation") or {}
    extras = side.get("extras") or {}
    hero_sid = ((formation.get("sc") or {}).get("h") or {}).get("i")
    hero = hero_entry(src, hero_sid) if hero_sid else None
    units, progressions, warnings, errors = [], {}, [], []
    pending = []                                   # (主精灵 entry, 关联 entry, 关联种类)
    for entry in formation.get("ps") or []:
        pending.append((entry, None, None))
        if isinstance(entry.get("a"), dict):
            pending.append((entry["a"], entry, LINK_KINDS.get(entry.get("ar"), "契约")))
    owners = {}
    for entry, owner_entry, kind in pending:
        linked = owner_entry is not None
        fid = (200 if linked else 100) + int(entry["p"])
        key = ("a%d" if linked else "p%d") % entry["p"]
        where = "%s %d 号格" % (SIDE_NAMES[team], entry["p"])
        if str(entry.get("r")) not in dictionary:
            errors.append("%s raceId %s 不在图鉴" % (where, entry.get("r")))
            continue
        if int(entry["r"]) == WHITEBOARD_RACE:
            unit = _whiteboard_unit(src, entry, extras.get(key), team, fid, hero)
        else:
            unit, codes = _template_unit(src, entry, team, fid, errors, where)
            if unit is None:
                continue
            progressions[unit["uid"]] = codes
            warnings += unit.pop("_template_warnings", [])      # 模板面板的解析警告（与 from_report --trial 一致）
        if linked:
            owner = owners.get(id(owner_entry))
            if owner is not None:
                unit["relation"] = {"kind": kind, "owner": owner["uid"]}
        else:
            owners[id(entry)] = unit
        units.append(unit)
    if errors:
        raise LineupError("；".join(errors), errors)
    fill_initial(src, units, hero)
    return units, progressions, warnings


def fill_initial(src, units, hero):
    """给 initial 为空的单位补开战状态：面板生命 × 天命生命加成（书灵另乘）+ 英雄技定值，防暴率 ≥200% 再 +25%。

    引擎在 initial 为空时只按「面板生命 + 英雄技定值」推算，漏了天命技与防暴率加成，所以模拟器显式算好再交给引擎。
    hero 是该阵营的 hero_entry（可为 None）；units 只放同一阵营的单位。
    """
    dictionary = src.get("dictionary") or {}
    for unit in units:
        if unit.get("initial") is not None or not (unit.get("panel") or {}).get("生命"):
            continue                               # 白板等已写开战状态；没有面板的交给引擎报告
        _legend_id, legend_rate = _legend(src, unit["race_id"])
        book_rate = 0.0
        for other in units:
            rel = other.get("relation") or {}
            if rel.get("kind") == "神使" and rel.get("owner") == unit["uid"]:
                book_rate = companion_hp_rate(int(template_key(unit["race_id"], dictionary)),
                                              int(template_key(other["race_id"], dictionary)))
        state = initial_state(unit["panel"], 0.0, legend_rate, int((hero or {}).get("hp") or 0),
                              int((hero or {}).get("stats") or 0), book_rate=book_rate)
        unit["initial"] = {"max_hp": state["max_hp"], "hp": state["hp"], "vigour": state["vigour"], "shield": 0}


SCENE_LINEUPS = {"精灵试用": None, "排位赛": "6+1", "经典竞技场": "6+1", "传奇竞技场": "5+1"}


def _is_slot(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 8


def _is_num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_side(src, side, team, lineup=None, summon_pairs=None):
    """一方阵容的结构、白板、人数、契约合法性检查；返回中文错误列表（空即通过）。"""
    name = SIDE_NAMES[team]
    errors = []
    formation = side.get("formation") if isinstance(side, dict) else None
    ps = (formation or {}).get("ps")
    if not isinstance(ps, list):
        return ["%s：缺少站位列表 formation.ps" % name]
    dictionary = src.get("dictionary") or {}
    mains, links, keys, whiteboards = {}, [], set(), []
    for entry in ps:
        if not isinstance(entry, dict) or not _is_slot(entry.get("p")) or not isinstance(entry.get("r"), int):
            errors.append("%s：站位 %r 的格子编号应为 0–8 的整数、raceId 应为整数" % (name, entry))
            continue
        if entry["p"] in mains:
            errors.append("%s %d 号格重复放了主精灵" % (name, entry["p"]))
        mains[entry["p"]] = entry
        keys.add("p%d" % entry["p"])
        if entry["r"] == WHITEBOARD_RACE:
            whiteboards.append("p%d" % entry["p"])
        a = entry.get("a")
        if a is not None:
            if not isinstance(a, dict) or not _is_slot(a.get("p")) or not isinstance(a.get("r"), int):
                errors.append("%s %d 号格的关联精灵格式不对：%r" % (name, entry["p"], a))
                continue
            kind = LINK_KINDS.get(entry.get("ar"))
            if kind is None:
                errors.append("%s %d 号格的关联类型 ar=%r 未知" % (name, entry["p"], entry.get("ar")))
                continue
            links.append((entry, a, kind))
            keys.add("a%d" % a["p"])
            if a["r"] == WHITEBOARD_RACE:
                whiteboards.append("a%d" % a["p"])
    for entry, a, kind in links:
        if kind != "神使" and a["p"] in mains:
            errors.append("%s %d 号格已有主精灵，不能再放 %d 号格的%s精灵" % (name, a["p"], entry["p"], kind))
    extras = side.get("extras") or {}
    for key in extras:
        if key not in keys:
            errors.append("%s：附加项 %s 对应的格子没有精灵" % (name, key))
        else:
            for field in ("plugins_add", "plugins_remove"):
                value = extras[key].get(field, [])
                if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                    errors.append("%s %s 的 %s 应为字符串列表" % (name, key, field))
    if len(whiteboards) > 1:
        errors.append("%s：白板精英每方最多 1 只（现有 %d 只）" % (name, len(whiteboards)))
    for key in whiteboards:
        data = (extras.get(key) or {}).get("whiteboard")
        where = "%s %s 号格白板" % (name, key[1:])
        if not isinstance(data, dict):
            errors.append("%s缺少面板设置" % where)
            continue
        for field, (low, high) in WHITEBOARD_RANGES.items():
            value = data.get(field)
            if not _is_num(value):
                errors.append("%s的%s应为数值" % (where, field))
            elif not low <= value <= high:
                errors.append("%s的%s应在 %d～%d 之间（现为 %s）" % (where, field, low, high, value))
        if data.get("attack_kind") not in (None, "物", "魔"):
            errors.append("%s的攻击类型只能是 物 或 魔" % where)
        element = data.get("element")
        if element is not None and not (isinstance(element, str) and element.isdigit()):
            errors.append("%s的属性编号应为数字字符串" % where)
    main_limit, link_limit = (9, 9) if lineup is None else (int(x) for x in lineup.split("+"))
    contract_links = [x for x in links if x[2] != "神使"]
    if len(mains) > main_limit:
        errors.append("%s：主精灵最多 %d 只（现有 %d 只）" % (name, main_limit, len(mains)))
    if len(contract_links) > link_limit:
        errors.append("%s：契约/召唤精灵最多 %d 只（现有 %d 只）" % (name, link_limit, len(contract_links)))
    if summon_pairs is not None:
        for entry, a, kind in contract_links:
            pair = (base_race(entry["r"], dictionary), base_race(a["r"], dictionary))
            if pair not in summon_pairs:
                errors.append("%s %d 号格：%s 不能%s %s（不在召唤表）" % (name, entry["p"], entry["r"], kind, a["r"]))
    affix = side.get("affix", 0)
    if not (isinstance(affix, int) and not isinstance(affix, bool) and 0 <= affix <= 9):
        errors.append("%s：阵型加成应为 0–9 的整数" % name)
    return errors


ENTRY_PREFIXES = ("词条:", "星神:", "星灵:", "元魂:")


def _hero_id(side):
    return (((side.get("formation") or {}).get("sc") or {}).get("h") or {}).get("i")


def _scene_for(scene_name, presets, left, right, plugins):
    """场景名 + 双方阵容 → (场景, warnings)；场景插件按各方的开关增删，阵型加成写进 scene。"""
    if scene_name == "精灵试用":
        preset = None
    elif scene_name in (presets or {}):
        preset = presets[scene_name]
    else:
        raise LineupError("未知场景：%s（可用：精灵试用、%s）" % (scene_name, "、".join(sorted(presets or {}))))
    extra = [(str(t), pid) for t, s in ((0, left), (1, right)) for pid in s.get("scene_plugins_add") or []]
    try:
        scene, warnings = build_scene(preset, extra, [], known_plugins=plugins)
    except PresetError as e:
        raise LineupError("场景 %s 不可用：%s" % (scene_name, e))
    scene = dict(scene or {})
    for t, s in ((0, left), (1, right)):
        off = set(s.get("scene_plugins_off") or [])
        team_plugins = scene.setdefault("plugins", {}).setdefault(str(t), [])
        scene["plugins"][str(t)] = [p for p in team_plugins if p not in off]
    scene["formation_affix"] = {"0": left.get("affix", 0), "1": right.get("affix", 0)}
    return _scene(scene), warnings


def _plugin_specs(side, team):
    specs = []
    for key, extra in (side.get("extras") or {}).items():
        fid = (200 if key.startswith("a") else 100) + int(key[1:])
        uid = uid_of(team, fid)
        specs += [{"uid": uid, "op": "remove", "plugin": p} for p in extra.get("plugins_remove") or []]
        specs += [{"uid": uid, "op": "add", "plugin": p} for p in extra.get("plugins_add") or []]
    return specs


def _code_of(side):
    try:
        return encode((side.get("formation") or {}))
    except FormationCodeError:
        return None


def trial_input(src, left, right, scene_name, presets, plugins, handler_races=(), summon_pairs=None):
    """试用布阵（双方都手摆，模板 5）→ (战斗输入, warnings)；不合法时抛 LineupError。"""
    lineup_text = SCENE_LINEUPS.get(scene_name)
    if scene_name != "精灵试用" and scene_name in (presets or {}):
        lineup_text = (presets[scene_name].get("scene") or {}).get("lineup") or lineup_text
    errors = (validate_side(src, left, 0, lineup_text, summon_pairs)
              + validate_side(src, right, 1, lineup_text, summon_pairs))
    if errors:
        raise LineupError("布阵不合法", errors)
    scene, warnings = _scene_for(scene_name, presets, left, right, plugins)
    units, progressions = [], {}
    errors = []
    for team, s in ((0, left), (1, right)):
        try:
            u, p, w = side_units(src, s, team)
        except LineupError as e:
            errors += e.details
            continue
        units += u
        progressions.update(p)
        warnings += w
    if errors:
        raise LineupError("布阵不合法", errors)
    codes = {}
    for team, s in ((0, left), (1, right)):
        codes[str(team)] = _code_of(s)
        _apply_formation_code(src, codes[str(team)], s["formation"], units, warnings, scene=scene, team=team)
    entry_ids = {k for k in plugins if k.startswith(ENTRY_PREFIXES)}
    assembled = _assemble(src, units, entry_ids, handler_races, progressions, plugins)
    for team, s in ((0, left), (1, right)):
        _add_hero_skill_effects(_hero_id(s), [u for u in units if u["team"] == team])
    _infer_active_psychics(units, scene, warnings)
    inp = {"version": 1, "units": units,
           "heroes": {"0": hero_entry(src, _hero_id(left)), "1": hero_entry(src, _hero_id(right))},
           "scene": scene,
           "sources": {"kind": "trial_lineup", "scene_name": scene_name, "trial": {"template_id": 5},
                       "formation_codes": codes, "unmodeled": dict(assembled)}}
    scene["restraint"] = src.get("restraint")
    try:
        apply_unit_plugins(inp, _plugin_specs(left, 0) + _plugin_specs(right, 1), plugins)
    except ValueError as e:
        raise LineupError(str(e))
    try:
        normalize_input(inp)
    except InputError as e:
        raise LineupError("战斗输入不合法：%s" % e)
    return inp, warnings


PVP_SCENES = ("排位赛", "经典竞技场", "传奇竞技场")


def pvp_input(src, code, roster, opponent, scene_name, presets, plugins, instance_choice=None,
              handler_races=(), left_extras=None):
    """PVP：我方阵型代码 + 背包，敌方对手阵容消息 → (战斗输入, warnings, 敌方 formation)。"""
    if scene_name not in PVP_SCENES:
        raise LineupError("PVP 场景只能是：%s" % "、".join(PVP_SCENES))
    formation, enemy, progressions, extra, warnings = lineup_from_opponent(src, opponent)
    entry_ids = {k for k in plugins if k.startswith(ENTRY_PREFIXES)}
    _assemble(src, enemy, entry_ids, handler_races, progressions, plugins)
    skill_id, target_uid = extra["element_skill"] or (None, None)
    skill = ELEMENT_SKILLS.get(skill_id) if skill_id is not None else None
    if skill_id is not None and skill is None:
        warnings.append("对手元能技 %s 未建模" % skill_id)
    if skill is not None:
        for unit in enemy:
            if unit["uid"] == target_uid:
                unit["element"] = skill["element"]
        for unit in enemy:
            if str(unit.get("element")) == skill["element"]:
                unit["plugins"].append(_element_skill_plugin(skill_id, unit["uid"], skill))
    left = {"affix": 0, "scene_plugins_off": [], "scene_plugins_add": []}
    right = {"affix": extra["affix"], "scene_plugins_off": [], "scene_plugins_add": []}
    scene, scene_warnings = _scene_for(scene_name, presets, left, right, plugins)
    warnings = scene_warnings + warnings
    if extra["psychic_skill"] is not None:
        scene.setdefault("active_psychic", {"0": None, "1": None})["1"] = extra["psychic_skill"]
    enemy_lineup = {"version": 1, "units": enemy, "hero": hero_entry(src, extra["hero_skill"]),
                    "sources": {"kind": "opponent", "uid": opponent.get("uid"), "name": opponent.get("name")}}
    try:
        inp, w = from_formation(src, code, roster, enemy_lineup, instance_choice, scene=scene,
                                entry_ids=entry_ids, handler_races=handler_races, plugins=plugins)
    except (ValueError, FormationCodeError) as e:
        raise LineupError("我方阵型代码或背包无法使用：%s" % e)
    warnings += w
    for team in (0, 1):                            # from_formation 不写开战状态，补上天命与防暴率生命加成
        fill_initial(src, [u for u in inp["units"] if u["team"] == team], inp["heroes"].get(str(team)))
    specs = []
    for uid, item in (left_extras or {}).items():
        specs += [{"uid": uid, "op": "remove", "plugin": p} for p in item.get("plugins_remove") or []]
        specs += [{"uid": uid, "op": "add", "plugin": p} for p in item.get("plugins_add") or []]
    if specs:
        try:
            apply_unit_plugins(inp, specs, plugins)
        except ValueError as e:
            raise LineupError(str(e))
    return inp, warnings, formation
