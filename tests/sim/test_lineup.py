"""试用模拟器：布阵 → 战斗输入（合成数据）。"""
import copy

import pytest

from aoqi_sim import lineup
from aoqi_sim.lineup import LineupError
from tests.sim.test_trial_mode import RECIPE, src_stub


def opp_src():
    src = src_stub()
    src["dictionary"] = {"6982": {"groupRaceId": 0, "attributes": "22", "job": "21", "orgName": "[灵初]甲",
                                  "norSkillNo": 0, "ultSkillNo": 0, "legendSkillNo": None},
                         "7577": {"groupRaceId": 0, "attributes": "23", "job": "32", "orgName": "[灵初]乙",
                                  "norSkillNo": 0, "ultSkillNo": 0, "legendSkillNo": None}}
    src["base"][7577] = copy.deepcopy(src["base"][6982])
    return src


def raw(iid, race=6982, **extra):
    record = {"id": iid, "r": race, "lv": 120, "ip": "120#0#0#0#0#0#0#120#100#100#100#100",
              "shenjue": "1042#1#12|8:7", "sgs": "66:8:66", "astrolabe": "", "badge": "",
              "sepi": -1, "cepi": -1, "srpi": -1}
    record.update(extra)
    return record


def opponent(ps, records, **cf):
    base = {"ps": ps, "hs": 0, "pcs": 0, "tsd": "", "addpi": 2}
    base.update(cf)
    return {"uid": 77, "name": "合成对手", "cf": base, "records": {r["id"]: r for r in records}}


def test_lineup_from_opponent_slots_relations_and_extra():
    opp = opponent("11#0#0#0#0#0#0#0#12",
                   [raw(11, sepi=12), raw(12, race=7577, srpi=11), raw(13, race=7577)],
                   hs=306486, pcs=806477, tsd="507396&12:0$")
    opp["records"][11]["cepi"] = 13
    formation, units, progressions, extra, warnings = lineup.lineup_from_opponent(opp_src(), opp)
    by_uid = {u["uid"]: u for u in units}
    assert sorted(by_uid) == ["1:11", "1:12", "1:13"]
    assert by_uid["1:11"]["slot"] == 0 and by_uid["1:12"]["slot"] == 8 and by_uid["1:13"]["slot"] == 0
    assert by_uid["1:12"]["relation"] == {"kind": "契约", "owner": "1:11"}
    assert by_uid["1:13"]["relation"] == {"kind": "神使", "owner": "1:11"}
    assert by_uid["1:11"]["panel"]["生命"] > 0 and by_uid["1:11"]["initial"] is None
    assert set(progressions) == {"1:11", "1:12", "1:13"}
    # 旧断言只列 4 项；规格 2026-10-12 第 3.2 节要求 extra 增加对手幻元技摘要 `self_element`
    # （本场 tsd 只有元素技段，所以是 None）
    assert extra == {"affix": 2, "hero_skill": 306486, "psychic_skill": 806477,
                     "element_skill": (507396, "1:12"), "self_element": None,
                     "self_elements": [],
                     # 2026-11-24：第二遍挂载推迟到合并后统一执行，这里只记 cast（施放者待推断）
                     "element_casts": [{"skill_id": 507396, "team": 1,
                                        "target_uid": "1:12", "caster_uid": None}]}
    assert formation["ps"] == [{"p": 0, "r": 6982, "ar": 2, "a": {"p": 0, "r": 7577}},
                               {"p": 8, "r": 7577}]
    assert formation["sc"]["h"] == {"i": 306486}


def test_lineup_from_opponent_bad_ps():
    with pytest.raises(LineupError):
        lineup.lineup_from_opponent(opp_src(), opponent("11#0", [raw(11)]))


def test_lineup_from_opponent_missing_record_is_warning():
    formation, units, _p, _e, warnings = lineup.lineup_from_opponent(
        opp_src(), opponent("11#0#0#0#0#0#0#0#99", [raw(11)]))
    assert [u["uid"] for u in units] == ["1:11"]
    assert any("99" in w for w in warnings)


def opponent_skill_src():
    src = opp_src()
    pet = src["dictionary"]["6982"]
    pet["norSkillNo"] = 106982
    pet["ultSkillNo"] = 206982
    src["skills"].update({
        "106982": {"name": "图鉴普攻", "desc": "攻击1位精灵，造成200%攻击伤害"},
        "206982": {"name": "图鉴超杀", "desc": "攻击1位精灵，造成400%攻击伤害"},
        "109999": {"name": "记录普攻", "desc": "攻击1位精灵，造成111%攻击伤害"},
        "209999": {"name": "记录超杀", "desc": "攻击1位精灵，造成222%攻击伤害"},
    })
    return src


def one_opponent_unit(src, **record):
    _formation, units, _progressions, _extra, _warnings = lineup.lineup_from_opponent(
        src, opponent("11#0#0#0#0#0#0#0#0", [raw(11, **record)]))
    assert len(units) == 1
    return units[0]


def test_opponent_missing_skill_ids_fall_back_to_dictionary():
    unit = one_opponent_unit(opponent_skill_src())
    assert unit["skills"]["normal"]["id"] == 106982
    assert unit["skills"]["normal"]["multiplier"] == 2.0
    assert unit["skills"]["ultimate"]["id"] == 206982
    assert unit["skills"]["ultimate"]["multiplier"] == 4.0


def test_opponent_empty_skill_ids_fall_back_to_dictionary():
    unit = one_opponent_unit(opponent_skill_src(), ns=0, us="")
    assert unit["skills"]["normal"]["id"] == 106982
    assert unit["skills"]["ultimate"]["id"] == 206982


def test_opponent_explicit_skill_ids_are_not_replaced():
    unit = one_opponent_unit(opponent_skill_src(), ns=109999, us=209999)
    assert unit["skills"]["normal"]["id"] == 109999
    assert unit["skills"]["normal"]["multiplier"] == 1.11
    assert unit["skills"]["ultimate"]["id"] == 209999
    assert unit["skills"]["ultimate"]["multiplier"] == 2.22


def test_opponent_missing_everywhere_does_not_invent_skill():
    src = opponent_skill_src()
    src["dictionary"]["6982"]["norSkillNo"] = 0
    src["dictionary"]["6982"]["ultSkillNo"] = None
    unit = one_opponent_unit(src)
    assert unit["skills"]["normal"]["id"] is None
    assert unit["skills"]["ultimate"]["id"] is None


def trial_src():
    src = opp_src()
    src["dictionary"]["166645"] = {"groupRaceId": 0, "attributes": "27", "job": "32",
                                   "orgName": "[灵初]御界次元·龙尊", "norSkillNo": 0, "ultSkillNo": 0,
                                   "legendSkillNo": None}
    src["ideals"]["PET_CONFIGS"]["7577"] = RECIPE
    return src


def side(ps, extras=None, sc=None, **more):
    out = {"formation": {"ps": ps, "sc": sc or {}}, "extras": extras or {}, "affix": 0,
           "scene_plugins_off": [], "scene_plugins_add": [], "pvp": None}
    out.update(more)
    return out


WB = {"whiteboard": {"生命": 10000000, "超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000}}


def test_side_units_template_whiteboard_and_relations():
    s = side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}, {"p": 4, "r": 166645}], {"p4": WB})
    units, progressions, warnings = lineup.side_units(trial_src(), s, 1)
    by = {u["uid"]: u for u in units}
    assert sorted(by) == ["1:100", "1:104", "1:208"]
    assert by["1:208"]["relation"] == {"kind": "契约", "owner": "1:100"} and by["1:208"]["slot"] == 8
    assert by["1:100"]["panel"]["生命"] > 0 and "1:100" in progressions and "1:104" not in progressions
    wb = by["1:104"]
    assert wb["panel"]["超物攻"] == 100000 and wb["panel"]["生命"] == 0
    assert wb["attack_kind"] == "魔" and wb["element"] == "27"
    assert {key: wb["initial"][key] for key in ("max_hp", "hp", "vigour", "shield")} == {
        "max_hp": 10000000 + lineup.WHITEBOARD_HP_BASE,
        "hp": 10000000 + lineup.WHITEBOARD_HP_BASE, "vigour": 50, "shield": 0}
    assert wb["initial"]["computed"] is True
    assert by["1:100"]["initial"]["max_hp"] == by["1:100"]["initial"]["hp"] > 0


def test_side_units_link_kinds():
    s = side([{"p": 0, "r": 6982, "ar": 2, "a": {"p": 0, "r": 7577}},
              {"p": 1, "r": 6982, "ar": 1, "a": {"p": 5, "r": 7577}}])
    units, _p, _w = lineup.side_units(trial_src(), s, 0)
    rel = {u["uid"]: u["relation"] for u in units}
    assert rel["0:200"] == {"kind": "神使", "owner": "0:100"}
    assert rel["0:205"] == {"kind": "召唤", "owner": "0:101"}


def test_side_units_rejects_unknown_race_and_missing_template():
    src = trial_src()
    src["dictionary"]["7000"] = {"groupRaceId": 0, "attributes": "21", "job": "21", "orgName": "无模板",
                                 "norSkillNo": 0, "ultSkillNo": 0, "legendSkillNo": None}
    with pytest.raises(LineupError) as e:
        lineup.side_units(src, side([{"p": 0, "r": 9999}, {"p": 1, "r": 7000}]), 0)
    text = "；".join(e.value.details)
    assert "左阵 0 号格" in text and "9999" in text and "左阵 1 号格" in text and "模板" in text


def test_side_units_whiteboard_attack_kind_override():
    extras = {"p4": {"whiteboard": dict(WB["whiteboard"], attack_kind="物", element="22")}}
    units, _p, _w = lineup.side_units(trial_src(), side([{"p": 4, "r": 166645}], extras), 0)
    assert units[0]["attack_kind"] == "物" and units[0]["element"] == "22"


def test_validate_ok():
    s = side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}, {"p": 4, "r": 166645}], {"p4": WB})
    assert lineup.validate_side(trial_src(), s, 0, "6+1", {(6982, 7577)}) == []


def test_validate_whiteboard_errors_listed():
    bad = {"whiteboard": {"生命": 5, "超物攻": "x", "超魔攻": 100000, "超物防": 100000}}
    s = side([{"p": 4, "r": 166645}, {"p": 5, "r": 166645}], {"p4": bad})
    errors = lineup.validate_side(trial_src(), s, 0)
    text = "；".join(errors)
    assert "最多 1 只" in text and "生命" in text and "超物攻" in text and "超魔防" in text
    assert "5 号格" in text                      # 第二只白板缺 whiteboard


def test_validate_counts_and_contract():
    ps = [{"p": i, "r": 6982} for i in range(7)]
    errors = lineup.validate_side(trial_src(), side(ps), 0, "6+1")
    assert any("主精灵" in e and "6" in e for e in errors)
    s = side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}])
    assert any("召唤表" in e for e in lineup.validate_side(trial_src(), s, 0, "6+1", {(1, 2)}))


def test_validate_structure_errors():
    errors = lineup.validate_side(trial_src(), side([{"p": 9, "r": 6982}, {"p": 0, "r": 6982},
                                                     {"p": 0, "r": 6982}], {"p7": {}}, affix=12), 0)
    text = "；".join(errors)
    assert "0–8" in text and "重复" in text and "p7" in text and "阵型加成" in text


def test_trial_input_runs_and_applies_extras():
    from aoqi_sim.engine import Engine

    left = side([{"p": 0, "r": 6982}], {"p0": {"plugins_add": ["测试:增伤"]}}, affix=1)
    right = side([{"p": 4, "r": 166645}], {"p4": WB})
    library = {"测试:增伤": {"id": "测试:增伤", "name": "增伤", "status": "待验证", "params": {},
                            "triggers": [{"when": "开战", "target": "自身",
                                          "do": [{"effect": "伤害提升", "value": 0.1}]}]}}
    from aoqi_sim.plugins import load_plugin
    plugins = {k: load_plugin(v) for k, v in library.items()}
    inp, warnings = lineup.trial_input(trial_src(), left, right, "精灵试用", {}, plugins)
    by = {u["uid"]: u for u in inp["units"]}
    assert "测试:增伤" in by["0:100"]["plugins"]
    assert inp["scene"]["formation_affix"] == {"0": 1, "1": 0}
    assert inp["sources"]["kind"] == "trial_lineup"
    result = Engine(inp, plugins).run()
    assert result["winner"] in (0, 1)


def test_trial_input_collects_both_sides_errors():
    bad_left = side([{"p": 0, "r": 9999}])
    bad_right = side([{"p": 4, "r": 166645}])
    with pytest.raises(LineupError) as e:
        lineup.trial_input(trial_src(), bad_left, bad_right, "精灵试用", {}, {})
    text = "；".join(e.value.details)
    assert "右阵 4 号格白板缺少面板设置" in text


def test_trial_input_unknown_scene():
    with pytest.raises(LineupError):
        lineup.trial_input(trial_src(), side([{"p": 0, "r": 6982}]), side([{"p": 0, "r": 6982}]),
                           "不存在的场景", {}, {})


def test_trial_input_scene_plugin_toggle():
    from aoqi_sim.plugins import load_plugin
    scene_plugin = load_plugin({"id": "场景:测试", "name": "测试规则", "status": "待验证", "params": {},
                                "triggers": [{"when": "开战", "target": "自身",
                                              "do": [{"effect": "伤害提升", "value": 0.1}]}]})
    presets = {"排位赛": {"id": "排位赛", "name": "排位赛", "kind": "pvp", "status": "待验证",
                       "scene": {"lineup": "6+1", "plugins": {"0": ["场景:测试"], "1": ["场景:测试"]}}}}
    left = side([{"p": 0, "r": 6982}], scene_plugins_off=["场景:测试"])
    inp, _ = lineup.trial_input(trial_src(), left, side([{"p": 0, "r": 6982}]), "排位赛", presets,
                                {"场景:测试": scene_plugin})
    assert inp["scene"]["plugins"]["0"] == [] and inp["scene"]["plugins"]["1"] == ["场景:测试"]


def test_pvp_input_builds_both_sides():
    from tests.sim.test_inputs import CODE, ROSTER, formation_src
    src = formation_src()
    src.update({k: v for k, v in opp_src().items() if k not in ("dictionary", "skills")})
    src["dictionary"] = dict(src["dictionary"], **opp_src()["dictionary"])
    presets = {"排位赛": {"id": "排位赛", "name": "排位赛", "kind": "pvp", "status": "待验证",
                       "scene": {"lineup": "6+1", "pvp": True}}}
    opp = opponent("11#0#0#0#0#0#0#0#0", [raw(11)], addpi=3)
    inp, warnings, enemy_formation = lineup.pvp_input(src, CODE, ROSTER, opp, "排位赛", presets, {})
    teams = sorted({u["team"] for u in inp["units"]})
    assert teams == [0, 1]
    assert inp["scene"]["formation_affix"]["1"] == 3 and inp["scene"]["pvp"] is True
    assert enemy_formation["ps"] == [{"p": 0, "r": 6982}]


def test_pvp_input_rejects_trial_scene():
    from tests.sim.test_inputs import CODE, ROSTER, formation_src
    with pytest.raises(LineupError):
        lineup.pvp_input(formation_src(), CODE, ROSTER, opponent("0#0#0#0#0#0#0#0#0", []), "精灵试用", {}, {})


def test_pvp_input_fills_initial_state():
    # from_formation 不写开战状态；PVP 要和试用一样补算（天命/防暴率生命加成），不能交给引擎粗算
    from tests.sim.test_inputs import CODE, ROSTER, formation_src
    src = formation_src()
    src.update({k: v for k, v in opp_src().items() if k not in ("dictionary", "skills")})
    src["dictionary"] = dict(src["dictionary"], **opp_src()["dictionary"])
    presets = {"排位赛": {"id": "排位赛", "name": "排位赛", "kind": "pvp", "status": "待验证",
                       "scene": {"lineup": "6+1", "pvp": True}}}
    opp = opponent("11#0#0#0#0#0#0#0#0", [raw(11)])
    inp, _w, _f = lineup.pvp_input(src, CODE, ROSTER, opp, "排位赛", presets, {})
    for unit in inp["units"]:
        if (unit.get("panel") or {}).get("生命"):
            assert unit["initial"]["max_hp"] >= unit["panel"]["生命"], unit["uid"]
