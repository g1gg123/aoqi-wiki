import base64
import types

import pytest

from aoqi_sim.assemble import sibling_handler_race
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI
from aoqi_sim.inputs import from_formation, from_report
from aoqi_sim.lingchu_status import lingchu_status, status_text
from tests.client.test_progression import CFG
from tests.sim.simbuild import make_input, make_unit


LEGEND = "进入战斗时，获得[力量试炼]"
NORMAL = "攻击1位精灵，造成200%攻击伤害"
ULTIMATE = "出手前获得[瞬杀]；攻击1位精灵，造成200%攻击伤害"


def _text_map():
    return {9001: (LEGEND, NORMAL, ULTIMATE),
            9002: (LEGEND, NORMAL, ULTIMATE),
            9003: ("进入战斗时，获得[力量试炼·旧]", NORMAL, ULTIMATE),
            9004: (LEGEND, NORMAL, ULTIMATE)}


def _catalogue():
    records = {
        9000: {"raceId": 9000, "groupRaceId": 0},
        9001: {"raceId": 9001, "groupRaceId": 9000},
        9002: {"raceId": 9002, "groupRaceId": 9000},
        9003: {"raceId": 9003, "groupRaceId": 9000},
        9004: {"raceId": 9004, "groupRaceId": 9000},
    }
    descriptions = {}
    for race, texts in _text_map().items():
        ids = (90000 + race, 100000 + race, 200000 + race)
        records[race].update({"legendSkillNo": ids[0], "norSkillNo": ids[1], "ultSkillNo": ids[2]})
        for skill_id, desc in zip(ids, texts):
            descriptions[str(skill_id)] = {"desc": desc, "name": "合成技能"}
    return {"dictionary": {str(race): record for race, record in records.items()},
            "skills": descriptions, "cfg": None}


def _base_of(race_id):
    return {9000: 9000, 9001: 9000, 9002: 9000, 9003: 9000, 9004: 9000}.get(race_id, race_id)


def test_sibling_handler_race_requires_all_three_exact_texts():
    texts = _text_map()
    assert sibling_handler_race(9002, 9000, {9001}, texts.get, _base_of) == 9001
    assert sibling_handler_race(9003, 9000, {9001}, texts.get, _base_of) is None
    assert sibling_handler_race(9002, 9000, {9001}, lambda _race: None, _base_of) is None


def test_sibling_handler_race_chooses_smallest_and_warns(caplog):
    texts = _text_map()
    result = sibling_handler_race(9002, 9000, {9001, 9004}, texts.get, _base_of)
    assert result == 9001
    assert "单位 9002 有多个同本体处理器原文一致，取 9001" in caplog.text


def _handler_module():
    module = types.ModuleType("test_skin_handler_9001")
    module.RACE_IDS = (9001,)
    module.register = lambda api: api.on("开战", lambda _api, _ctx: None)
    return module


def test_from_report_attaches_matching_skin_alias_and_records_source():
    src = _catalogue()
    src["dictionary"]["9001"]["groupRaceId"] = 9000
    battle = {"fighters": [
        {"team_id": 0, "fighter_id": 2, "race_id": 9002, "name": "相同原文皮肤", "hp": 1000,
         "max_hp": 1000, "vigour": 0, "position": {"x": 0, "y": 0},
         "raw": {"nskill": 109002, "uskills": "209002"}},
        {"team_id": 1, "fighter_id": 3, "race_id": 9003, "name": "不同原文皮肤", "hp": 1000,
         "max_hp": 1000, "vigour": 0, "position": {"x": 1, "y": 0},
         "raw": {"nskill": 109003, "uskills": "209003"}},
    ]}
    handlers = {9001: _handler_module()}

    inp, _warnings = from_report(src, battle, {}, handler_races=handlers)

    units = {unit["race_id"]: unit for unit in inp["units"]}
    assert units[9002]["handlers"] == ["handler:9001"]
    assert units[9003]["handlers"] == []
    assert inp["sources"]["handler_aliases"] == [{
        "uid": "0:2", "race_id": 9002, "handler_race": 9001, "reason": "同本体技能原文一致"}]
    assert units[9002]["skills"]["legend"]["id"] == 99002


def test_from_formation_records_skin_alias_source():
    src = _catalogue()
    text = "{v0sc{h{i0}}ps[{p0r9000}]}"
    code = "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"
    pet = {"instance_id": 2, "race_id": 9002, "name": "相同原文皮肤", "power": 100,
           "hp": 1000, "speed": 10, "super_phy_atk": 10, "super_mag_atk": 10,
           "super_phy_def": 10, "super_mag_def": 10, "crit": 0, "anti_crit": 0,
           "hit": 0, "evade": 0, "strike": 0, "block": 0, "strengthen_power": 0,
           "resist_power": 0,
           "raw": {"sgs": None, "badge": None, "astrolabe": None,
                   "ns": 109002, "us": "209002"}}
    enemy = make_unit(1, 3, 8, race_id=9003)

    inp, _warnings = from_formation(src, code, {"pets": [pet]},
                                    {"version": 1, "units": [enemy], "hero": None, "sources": {}},
                                    handler_races={9001: _handler_module()})

    assert next(unit for unit in inp["units"] if unit["race_id"] == 9002)["handlers"] == ["handler:9001"]
    assert inp["sources"]["handler_aliases"] == [{
        "uid": "0:2", "race_id": 9002, "handler_race": 9001, "reason": "同本体技能原文一致"}]


def test_runtime_uses_handler_list_for_skin_race():
    calls = []
    module = types.ModuleType("test_skin_handler_runtime")
    module.RACE_IDS = (9001,)
    module.register = lambda api: api.on("开战", lambda _api, ctx: calls.append(ctx["owner"].uid))
    skin = make_unit(0, 2, 0, race_id=9002, handlers=["handler:9001"])
    engine = Engine(make_input([skin, make_unit(1, 3, 8)]), {}, handlers={9001: module})

    engine.begin()

    assert calls == ["0:2"]


def test_skill_role_and_race_6568_skin_gets_instant_kill_before_ultimate():
    from aoqi_sim.handlers import race_6568

    skin = make_unit(0, 2, 0, race_id=9002, handlers=["handler:9001"])
    skin["skills"] = {"normal": {"id": 109002, "multiplier": 2.0},
                      "ultimate": {"id": 209002, "multiplier": 2.0},
                      "legend": {"id": 99002}}
    enemy = make_unit(1, 3, 8)
    engine = Engine(make_input([skin, enemy]), {}, handlers={9001: race_6568})
    engine.begin()
    api = next(api for api in engine.handler_bindings if api.owner_uid == "0:2")

    assert api.skill_role("0:2", 109002) == "normal"
    assert api.skill_role("0:2", 209002) == "ultimate"
    assert api.skill_role("0:2", 99002) == "legend"
    assert api.skill_role("0:2", 99999) is None
    engine.current_kind = api.skill_role("0:2", 209002)
    callback = api.callbacks["出手前"][0][0]
    callback(api, {"owner": engine.units["0:2"], "actor": engine.units["0:2"]})
    assert engine.statuses.has("0:2", "瞬杀")


def test_race_7534_uses_skill_role_for_aliased_skin_ultimate():
    from aoqi_sim.handlers import race_7534

    skin = make_unit(0, 2, 0, race_id=9002, handlers=["handler:9001"])
    skin["skills"]["ultimate"]["id"] = 209002
    engine = Engine(make_input([skin, make_unit(1, 3, 8)]), {}, handlers={9001: race_7534})
    engine.begin()
    api = next(api for api in engine.handler_bindings if api.owner_uid == "0:2")
    engine.current_kind = "ultimate"
    callback = api.callbacks["出手后"][0][0]
    callback(api, {"owner": engine.units["0:2"], "actor": engine.units["0:2"], "skill_id": 209002})

    assert engine.statuses.has("0:2", "回气储备")


def test_lingchu_status_labels_matching_skin_handler_reason():
    texts = _text_map()

    def spirit(race_id, descriptions):
        return {"race_id": race_id, "name": "精灵%d" % race_id, "quality": "SS", "skills": [
            {"category": "神运技", "desc": descriptions[0]},
            {"category": "普通技", "desc": descriptions[1]},
            {"category": "超杀技", "desc": descriptions[2]},
        ]}

    report = lingchu_status({"spirits": [spirit(9001, texts[9001]), spirit(9002, texts[9002])]},
                            set(), {9001}, {9001: 9000, 9002: 9000})

    skin = next(item for item in report["spirits"] if item["race_id"] == 9002)
    assert skin["handler_race_id"] == 9001
    assert "处理器（同本体原文一致：9001）" in status_text(report)
