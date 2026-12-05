# -*- coding: utf-8 -*-
"""2026-12-05 Phase 3A：模拟器精准度与战报还原（SIM-1/2/3/4）的回归测试。

全部离线、合成数据优先；需要官方资源的用例（真实战报装配）只在 probe 脚本里跑，不进 pytest。
"""
import json
import os

import pytest

from aoqi_client import formation_code
from aoqi_sim import initial, lineup
from aoqi_sim import inputs as inputs_mod
from aoqi_sim import pvp_calibration as calib


# ================================================================ SIM-1：超级英雄定值生命不参与防暴率 ×1.25
def _panel(hp, anti_crit=0.0, start=0):
    return {"生命": hp, "超物攻": 1, "超魔攻": 1, "超物防": 1, "超魔防": 1,
            "防暴率": anti_crit, "起始气势": start}


def test_initial_state_post_rate_hp_added_after_anti_crit_rate():
    # 9160 五只单位逐只精确到个位：floor((面板 + 英雄技 5 万) × 1.25) + 超级英雄 5 万
    state = initial.initial_state(_panel(4046319, 2.18), hero_hp=50000, post_rate_hp=50000)
    assert state["max_hp"] == 5170398
    assert initial.initial_state(_panel(4671604, 2.18), hero_hp=50000, post_rate_hp=50000)["max_hp"] == 5952005
    assert initial.initial_state(_panel(4018059, 2.18), hero_hp=50000, post_rate_hp=50000)["max_hp"] == 5135073


def test_initial_state_post_rate_hp_default_keeps_old_behaviour():
    # 默认 0：与旧公式逐位相同（向后兼容），旧公式下每只多 12,500
    old = initial.initial_state(_panel(4046319, 2.18), hero_hp=100000)
    assert old["max_hp"] == 5182898
    assert old["max_hp"] - initial.initial_state(_panel(4046319, 2.18), hero_hp=50000,
                                                 post_rate_hp=50000)["max_hp"] == 12500


def test_initial_state_anti_crit_below_threshold_unchanged_by_post_rate_hp():
    # 防暴率 <200% 的单位零变化：定值直接相加
    state = initial.initial_state(_panel(3700128, 0.38), hero_hp=50000, post_rate_hp=50000)
    assert state["max_hp"] == 3800128
    assert state["max_hp"] == initial.initial_state(_panel(3700128, 0.38), hero_hp=100000)["max_hp"]


def _fill_src():
    return {"dictionary": {"7580": {"raceId": "7580", "orgName": "龙尊"},
                             "7721": {"raceId": "7721", "orgName": "极"}},
            "skills": {}}


def test_fill_initial_splits_hero_hp_and_super_hero_hp():
    """fill_initial 把超级英雄 5 万经 post_rate_hp 传进去，不与英雄技 5 万混加。"""
    src = _fill_src()
    owner = {"uid": "0:1", "team": 0, "race_id": 7580, "panel": _panel(1),
             "relation": None, "almighty": {"hero": "己阵精灵增加生命50000点"}}
    target = {"uid": "0:2", "team": 0, "race_id": 7721,
              "panel": _panel(4046319, 2.18), "relation": None}
    lineup.fill_initial(src, [owner, target], {"hp": 50000, "stats": 25000})
    assert target["initial"]["max_hp"] == 5170398
    assert target["initial"]["hero_hp"] == 50000          # 运行时仍只延后英雄技定值
    assert target["initial"]["anti_crit_hp_rate"] == 0.25


def test_after_opening_puts_super_hero_hp_after_anti_crit_rate():
    """运行时（carry_runtime.after_opening）与显示值同序：英雄技 → ×1.25 → 超级英雄。"""
    from aoqi_sim.engine import Engine
    from tests.sim.simbuild import make_input, make_unit

    owner = make_unit(0, 1, 0, hp=1000)
    owner["almighty"] = {"hero": "基础效果：己阵精灵增加生命50000点"}
    target = make_unit(0, 2, 1, hp=1001)
    target["panel"]["防暴率"] = 2.0
    target["initial"] = {"max_hp": 1001, "hp": 1001, "vigour": 0, "computed": True,
                         "runtime_max_hp": 1001, "runtime_hp": 1001, "defer_hp": True,
                         "hero_hp": 50000, "anti_crit_hp_rate": 0.25}
    enemy = make_unit(1, 9, 0, hp=10 ** 9)
    heroes = {"0": {"skill_id": 1, "stats": 50000, "hp": 50000}, "1": None}
    engine = Engine(make_input([owner, target, enemy], heroes=heroes), {}, handlers={}, scene_handlers={})
    engine.begin()
    # floor((1001 + 50000) × 1.25) + 50000 = 113751；旧公式是 floor((1001+50000+50000)×1.25)=125001
    assert engine.units[target["uid"]].max_hp == 113751
    assert engine.units[target["uid"]].hp == 113751


# ================================================================ SIM-2：未拥有精灵按模板 5 降级装配
def _unowned_code(extra_slots=None):
    ps = [{"p": 0, "r": 7505}, {"p": 3, "r": 6248}]
    ps.extend(extra_slots or [])
    return formation_code.encode({"ps": ps, "sc": {"h": {"i": 306260}}, "a": 6, "i": 17})


def _template_stub(panel=None):
    return {"panel": panel or {"生命": 4000000, "速度": 1500, "超物攻": 900000, "超魔攻": 100000,
                                 "超物防": 400000, "超魔防": 300000, "防暴率": 0.38, "起始气势": 0},
            "codes": {"stargod": "", "astrolabe": "", "badge": ""}, "warnings": []}


def test_from_formation_unowned_policy_template_builds_unit(monkeypatch):
    from tests.sim.test_inputs import CODE, LINEUP, ROSTER, formation_src

    src = formation_src()
    calls = []

    def fake_template(src_, race, template_id=5, **kwargs):
        calls.append((race, template_id))
        return _template_stub()

    monkeypatch.setattr(inputs_mod, "template_panel", fake_template)
    code = _unowned_code()
    inp, warnings = inputs_mod.from_formation(src, code, ROSTER, LINEUP, unowned_policy="template")
    mine = [u for u in inp["units"] if u["team"] == 0]
    unit = next(u for u in mine if u["race_id"] == 6248)
    assert unit["slot"] == 3
    assert unit["panel"]["生命"] == 4000000 and unit["panel"]["速度"] == 1500
    assert unit["fighter_id"] >= inputs_mod.UNOWNED_INSTANCE_BASE
    assert (unit.get("panel_source") or {}).get("来源", "").startswith("未拥有")
    degraded = inp["sources"]["unowned_degraded"]
    assert degraded == [{"slot": 3, "race": 6248, "base_race": 6248, "name": "精灵6248",
                         "reason": "背包快照里没有该精灵，已按养成模板 5 降级装配"}]
    assert any("3 号格的 精灵6248 未拥有，已按模板 5 降级装配" in w for w in warnings)
    assert calls and calls[0][1] == inputs_mod.UNOWNED_TEMPLATE_ID


def test_from_formation_unowned_policy_drop_keeps_old_behaviour(monkeypatch):
    from tests.sim.test_inputs import LINEUP, ROSTER, formation_src

    monkeypatch.setattr(inputs_mod, "template_panel", lambda *a, **k: _template_stub())
    inp, warnings = inputs_mod.from_formation(formation_src(), _unowned_code(), ROSTER, LINEUP)
    assert not any(u["race_id"] == 6248 for u in inp["units"] if u["team"] == 0)
    assert "unowned_degraded" not in inp["sources"]
    assert any("3 号格的 精灵6248 未拥有，已跳过" in w for w in warnings)


def test_from_formation_unowned_policy_rejects_unknown_value():
    from tests.sim.test_inputs import LINEUP, ROSTER, formation_src

    with pytest.raises(ValueError, match="unowned_policy"):
        inputs_mod.from_formation(formation_src(), _unowned_code(), ROSTER, LINEUP, unowned_policy="fail")


def test_from_formation_unowned_template_falls_back_to_base_race(monkeypatch):
    from tests.sim.test_inputs import LINEUP, ROSTER, formation_src

    src = formation_src()
    src["dictionary"] = dict(src["dictionary"])
    src["dictionary"]["7736"] = {"raceId": 7736, "orgName": "黄金皮肤", "groupRaceId": 6248}
    seen = []

    def fake_template(src_, race, template_id=5, **kwargs):
        seen.append(int(race))
        if int(race) == 7736:
            return {"panel": None, "codes": None, "warnings": ["皮肤没有模板"]}
        return _template_stub()

    monkeypatch.setattr(inputs_mod, "template_panel", fake_template)
    code = formation_code.encode({"ps": [{"p": 0, "r": 7505}, {"p": 3, "r": 7736}],
                                 "sc": {"h": {"i": 306260}}, "a": 6, "i": 17})
    inp, _w = inputs_mod.from_formation(src, code, ROSTER, LINEUP, unowned_policy="template")
    unit = next(u for u in inp["units"] if u["team"] == 0 and u["race_id"] == 7736)
    assert unit["panel"]["生命"] == 4000000
    assert seen == [7736, 6248]


def test_from_formation_unowned_template_link_keeps_deity(monkeypatch):
    from aoqi_sim.carry import build_carry
    from tests.sim.test_inputs import DICTIONARY, LINEUP, ROSTER, formation_src

    monkeypatch.setattr(inputs_mod, "template_panel", lambda *a, **k: _template_stub())
    src = formation_src()
    rows = [{"type": "4", "c": "7580", "ced": "6248", "sdes": "携同测试神使出战", "gimmick": ""}]
    src["carry"] = build_carry(rows, DICTIONARY)
    # 7580 在背包里（实例 3），同格 6248 未拥有 → 走模板降级并保留神使关系
    code = formation_code.encode({"ps": [{"p": 0, "r": 7505}, {"p": 4, "r": 7580,
                                                "ar": 2, "a": {"p": 4, "r": 6248}}],
                                 "sc": {"h": {"i": 306260}}, "a": 6, "i": 17})
    inp, warnings = inputs_mod.from_formation(src, code, ROSTER, LINEUP, unowned_policy="template")
    owner = next(u for u in inp["units"] if u["team"] == 0 and u["race_id"] == 7580)
    deity = [u for u in inp["units"] if u["team"] == 0 and u.get("relation")
             and u["relation"]["kind"] == "神使"]
    assert len(deity) == 1
    assert deity[0]["race_id"] == 6248 and deity[0]["slot"] == 4
    assert deity[0]["relation"]["owner"] == owner["uid"]
    assert any("关联精灵 精灵6248 未拥有" in w for w in warnings)


# ================================================================ SIM-2：诊断块（背包年龄 / 归一单位对账 / 先手）
def test_age_days_mixes_naive_and_aware_timestamps():
    assert calib._age_days("2026-12-05T12:28:23+08:00", "2026-11-29T13:09:05") == pytest.approx(5.9717, abs=0.001)
    assert calib._age_days(None, "2026-11-29T13:09:05") is None
    assert calib._age_days("不是时间", "2026-11-29T13:09:05") is None


def test_input_check_warns_when_roster_snapshot_is_stale():
    roster = {"generated_at": "2026-11-29T13:09:05", "pets": []}
    sample = {"recorded_at": "2026-12-05T12:28:23+08:00"}
    inp = {"units": [{"uid": "0:1", "team": 0}, {"uid": "1:1", "team": 1}],
           "sources": {"unowned_degraded": [{"slot": 4}]}}
    runs = [{"summary": {"speed": {"available": True, "first_team": 0,
                                        "teams": {"0": {"total": 7829, "complete": True},
                                                  "1": {"total": 7664, "complete": True}}}}}]
    warnings = []
    check = calib._input_check_of(roster, sample, inp, runs, warnings)
    assert check["roster_age_days"] == pytest.approx(5.97, abs=0.01)
    assert check["roster_stale"] is True
    assert check["unit_count"] == {"0": 1, "1": 1}
    assert check["unowned_degraded"] == [{"slot": 4}]
    assert check["speed"]["first_team"] == 0
    assert any("背包快照比战报早" in w for w in warnings)


def test_input_check_fresh_roster_has_no_warning():
    roster = {"generated_at": "2026-12-05T09:00:00", "pets": []}
    sample = {"recorded_at": "2026-12-05T12:28:23+08:00"}
    warnings = []
    check = calib._input_check_of(roster, sample, {"units": [], "sources": {}}, [], warnings)
    assert check["roster_stale"] is False and warnings == []


def _real_two_units():
    return {"fighters": [
        {"team_id": 0, "fighter_id": 2207, "race_id": 7588, "position": {"x": 0, "y": 0}},
        {"team_id": 0, "fighter_id": 2203, "race_id": 7574, "position": {"x": 2, "y": 2}},
        {"team_id": 1, "fighter_id": 1075, "race_id": 7629, "position": {"x": 0, "y": 0}}],
            "team_speeds": [{"team_id": 0, "sp": 7829}, {"team_id": 1, "sp": 7664}]}


def test_normalized_unit_reconciliation_separates_uid_only_from_true_missing():
    sim_units = [{"uid": "0:2207", "team": 0, "race_id": 7588, "slot": 0},
                 {"uid": "0:2235", "team": 0, "race_id": 7574, "slot": 8},
                 {"uid": "1:1075", "team": 1, "race_id": 7629, "slot": 0},
                 {"uid": "0:9999", "team": 0, "race_id": 6866, "slot": 4}]
    table = calib._normalized_unit_reconciliation(_real_two_units(), sim_units)
    assert table["matched"] == 2
    assert table["uid_only"] == [{"team": 0, "base_race_id": 7574, "slot": 8,
                                  "real_uids": ["0:2203"], "sim_uids": ["0:2235"],
                                  "reason": "同一 (阵营,本体,格号) 双方都有，只是伴生 uid 不同"}]
    assert table["missing_true"] == []
    assert table["extra_sim"] == [{"team": 0, "base_race_id": 6866, "slot": 4,
                                   "sim_uids": ["0:9999"],
                                   "reason": "模拟输入有、真实战报没有（多装）"}]


def test_normalized_unit_reconciliation_reports_true_missing():
    table = calib._normalized_unit_reconciliation(_real_two_units(), [
        {"uid": "0:2207", "team": 0, "race_id": 7588, "slot": 0}])
    assert {item["base_race_id"] for item in table["missing_true"]} == {7574, 7629}
    assert all("真缺失" in item["reason"] for item in table["missing_true"])


def test_normalized_unit_reconciliation_skips_spawned_units():
    """克隆/开战后登场（ias/ibs）本来就不在输入里，不能报成「真缺失」。"""
    real = {"fighters": [
        {"team_id": 0, "fighter_id": 2207, "race_id": 7588, "position": {"x": 0, "y": 0}},
        {"team_id": 1, "fighter_id": 1275, "race_id": 7682, "position": {"x": 1, "y": 0},
         "identity_flags": {"ias": True, "ibs": True}}]}
    table = calib._normalized_unit_reconciliation(
        real, [{"uid": "0:2207", "team": 0, "race_id": 7588, "slot": 0}])
    assert table["missing_true"] == []
    assert table["matched"] == 1


def test_diagnose_input_check_marks_reconciliation_skipped_without_real_battle():
    out = calib._diagnose_input_check({"speed": {"first_team": 0, "teams": {}}}, None,
                                      {"units": [{"uid": "0:1", "team": 0}]})
    assert out["unit_reconciliation"]["skipped"] is True
    assert out["speed_check"]["sim_first"] == 0

def test_speed_check_matches_and_flags_first_side_flip():
    ok = calib._speed_check(_real_two_units(), {"first_team": 0, "teams": {
        "0": {"total": 7829, "complete": True}, "1": {"total": 7664, "complete": True}}})
    assert ok["match"] is True and ok["delta"] == {"0": 0, "1": 0}
    flipped = calib._speed_check(_real_two_units(), {"first_team": 1, "teams": {
        "0": {"total": 6201, "complete": True}, "1": {"total": 7622, "complete": True}}})
    assert flipped["match"] is False
    assert flipped["real_first"] == 0 and flipped["sim_first"] == 1
    assert flipped["delta"] == {"0": -1628, "1": -42}


def test_engine_predict_uses_unowned_template_and_reports_input_check(monkeypatch, tmp_path):
    """校准/诊断调用 pvp_input 时必须带 unowned_policy="template"，并把输入自检带回来。"""
    roster_path = tmp_path / "roster.json"
    roster_path.write_text(json.dumps({"generated_at": "2026-11-29T13:09:05", "pets": []}),
                           encoding="utf-8")
    captured = {}

    def fake_pvp_input(src, code, roster, opponent, scene_name, presets, plugins, **kwargs):
        captured.update(kwargs)
        return ({"units": [{"uid": "0:1", "team": 0}],
                 "sources": {"unowned_degraded": [{"slot": 4, "race": 7722}]}},
                ["4 号格的 [灵初]圣冕黄金·龙尊 未拥有，已按模板 5 降级装配"], {})

    def fake_run_batch(inp, plugins, n, seed):
        return {"battles": [{"seed": seed, "winner": 0, "rounds": 2, "reason": "全灭"}],
                "first_log": [],
                "summary": {"speed": {"available": True, "first_team": 0,
                                        "teams": {"0": {"total": 1100, "complete": True},
                                                  "1": {"total": 900, "complete": True}}}}}

    monkeypatch.setattr("aoqi_sim.lineup.pvp_input", fake_pvp_input)
    monkeypatch.setattr("aoqi_sim.batch.run_batch", fake_run_batch)
    sample = {"scene": "arena", "attacker_formation_code": "AQxLEGEND",
              "defender": {"cf": {"ps": []}, "records": {}},
              "attacker_roster_path": str(roster_path),
              "recorded_at": "2026-12-05T12:34:03+08:00"}
    out = calib.engine_predict(sample, src={"x": 1}, plugins={"x": 1}, seeds=(0,))
    assert captured.get("unowned_policy") == "template"
    assert out["input_check"]["roster_stale"] is True
    assert out["input_check"]["unit_count"] == {"0": 1, "1": 0}
    assert out["input_check"]["speed"]["teams"]["0"]["total"] == 1100
    assert any("背包快照比战报早" in w for w in out["warnings"])


# ================================================================ SIM-3.2：[连击] 不叠加（任何额外出手里都不再发）
def test_combo_not_granted_during_other_extra_action():
    from aoqi_sim.engine import Engine
    from tests.sim.simbuild import make_input, make_unit

    engine = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 9, 0)]), {},
                    handlers={}, scene_handlers={})
    engine.acting_extra = "连携"
    engine.grant_extra_action("0:1", "连击", "测试")
    assert engine.pending_extra == []
    assert any(e.get("note") == "连续出手时连击无法叠加" for e in engine.log)


def test_combo_still_granted_on_regular_turn_and_not_stacked():
    from aoqi_sim.engine import Engine
    from tests.sim.simbuild import make_input, make_unit

    engine = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 9, 0)]), {},
                    handlers={}, scene_handlers={})
    engine.grant_extra_action("0:1", "连击", "测试")
    assert engine.pending_extra == [("0:1", "连击")]
    engine.grant_extra_action("0:1", "连击", "测试")       # 已有待发：不叠加
    assert engine.pending_extra == [("0:1", "连击")]

# ================================================================ SIM-3.1：跨队元素技只继承[元素活化]，[至元御寰]不跨队
def test_sim3_507396_scope_kept_but_cross_team_zhiyuan_not_mounted():
    """507396「全阵神无极」维持 scope=all，但跨队的敌阵单位只拿[元素活化]（SIM-3.1 双证）。"""
    from aoqi_sim.inputs import ELEMENT_SKILLS
    from tests.sim.test_element_scope_paths import _apply_formation_code, _begin, _decoded, _src, _transform, _unit

    assert ELEMENT_SKILLS[507396]["scope"] == "all"
    src = _src([7396, 9001], {507396: _transform(507396, 0, "27")})
    units = [_unit(0, 1, 0, "27", race=7396), _unit(0, 2, 1, "27", race=9001),
             _unit(1, 9, 0, "27", race=9101)]
    _apply_formation_code(src, "X", _decoded([(0, 7396), (1, 9001)], 507396, 1), units, [], team=0)
    engine = _begin(units)
    assert engine.statuses.has("0:2", "至元御寰")
    assert engine.statuses.has("1:9", "元素活化")
    assert not engine.statuses.has("1:9", "至元御寰")


def test_sim3_wuji_six_layer_marker_only_fires_for_its_owner_binding():
    """两方都有元素极时，A 方凑满 6 层的标记不能让 B 方的绑定也发一把锁（SIM-3.1 守卫）。"""
    import json as _json
    from aoqi_sim.engine import Engine
    from aoqi_sim.plugins import load_plugin
    from aoqi_sim.status import Status
    from tests.sim.simbuild import make_input, make_unit

    plugin = load_plugin(_json.load(open("plugins/entries/无极灵力.json", encoding="utf-8-sig")))
    own = make_unit(0, 1, 0)
    own["plugins"] = [{"id": "词条:无极灵力", "plugin": plugin}]
    enemy_lord = make_unit(1, 1, 0)
    enemy_lord["plugins"] = [{"id": "词条:无极灵力", "plugin": plugin}]
    enemy_other = make_unit(1, 2, 1)
    engine = Engine(make_input([own, enemy_lord, enemy_other]), {}, handlers={}, scene_handlers={})
    engine.begin()
    engine.begin_round(1)                    # 选择器「敌阵下1位出手」读本大回合队列
    engine.add_status("1:1", Status("无极六层·发锁", "测试", tags=("灵初", "正面")), "测试")
    # 只有 1:1（team 1）的绑定该发锁 → 目标是 0:1；0:1 自己的绑定不能因为「敌阵有单位获得标记」
    # 也发一把（少了 target.is_owner 守卫时，1:1 会被 0:1 的绑定锁上）
    assert engine.statuses.has("0:1", "灵力枷锁")
    assert not engine.statuses.has("1:1", "灵力枷锁")
    assert not engine.statuses.has("1:2", "灵力枷锁")

# ================================================================ SIM-4：反编补同格神使
SAME_SLOT_DICTIONARY = {
    "7078": {"raceId": 7078, "orgName": "希望", "groupRaceId": 0},
    "7087": {"raceId": 7087, "orgName": "狐艳天香·希望", "groupRaceId": 7078},
    "6862": {"raceId": 6862, "orgName": "正理", "groupRaceId": 0},
    "6866": {"raceId": 6866, "orgName": "心动喵游·正理", "groupRaceId": 6862},
    "9001": {"raceId": 9001, "orgName": "书灵本体", "groupRaceId": 0},
}
def _same_slot_carry(type_id="4", carried="6866"):
    from aoqi_sim.carry import build_carry
    rows = [{"type": type_id, "c": "7087", "ced": carried, "sdes": "携同测试附属出战", "gimmick": ""}]
    return build_carry(rows, SAME_SLOT_DICTIONARY)
SAME_SLOT_PETS = [
    {"instance_id": 2146, "race_id": 7087, "power": 10},
    {"instance_id": 2091, "race_id": 6866, "power": 10}]


def _same_slot_battle(second_race=6866):
    return {"fighters": [
        {"team_id": 0, "fighter_id": 2146, "race_id": 7087, "name": "狐艳天香·希望",
         "position": {"x": 1, "y": 1}, "identity_flags": {"ics": False, "ibs": False, "ias": False}},
        {"team_id": 0, "fighter_id": 2236, "race_id": second_race, "name": "心动喵游·正理",
         "position": {"x": 1, "y": 1}, "identity_flags": {"ics": False, "ibs": False, "ias": False}}]}


def _same_slot_result():
    code = formation_code.encode({"ps": [{"p": 4, "r": 7078, "f": 7087}],
                                 "sc": {"h": {"i": 306260}}, "a": 0, "i": 17})
    return {"code": code, "decoded": formation_code.decode(code),
            "warnings": [], "ok": True, "verify": {"unverified_slots": []}}


def test_attach_same_slot_carries_restores_deity_as_ar2():
    import tools.air_pvp_export as export

    result = export.attach_same_slot_carries(_same_slot_result(), _same_slot_battle(), 0,
                                             dictionary=SAME_SLOT_DICTIONARY,
                                             carry=_same_slot_carry(), pets=SAME_SLOT_PETS)
    assert len(result) == 1
    assert result[0]["kind"] == "神使" and result[0]["slot"] == 4
    assert result[0]["carried_race"] == 6866 and result[0]["carried_base_race"] == 6862
    assert result[0]["owner_race"] == 7087


def test_attach_same_slot_carries_writes_link_and_keeps_verify_ok():
    import tools.air_pvp_export as export

    holder = _same_slot_result()
    applied = export.attach_same_slot_carries(holder, _same_slot_battle(), 0,
                                              dictionary=SAME_SLOT_DICTIONARY,
                                              carry=_same_slot_carry(), pets=SAME_SLOT_PETS)
    assert applied and applied[0]["carried_base_race"] == 6862
    entry = next(e for e in holder["decoded"]["ps"] if e["p"] == 4)
    assert entry["a"] == {"p": 4, "r": 6862, "f": 6866}
    assert entry["ar"] == 2
    assert holder["ok"] is True
    assert holder["verify"]["build_slots_ok"] is True
    assert formation_code.decode(holder["code"])["ps"][0]["ar"] == 2


def test_attach_same_slot_carries_does_not_build_book_spirit():
    import tools.air_pvp_export as export

    carry = _same_slot_carry("16", "9001")
    holder = _same_slot_result()
    applied = export.attach_same_slot_carries(holder, _same_slot_battle(9001), 0,
                                              dictionary=SAME_SLOT_DICTIONARY,
                                              carry=carry, pets=SAME_SLOT_PETS)
    assert applied == []
    assert holder["code"] == _same_slot_result()["code"]
    assert any("书灵" in w and "不创建战斗单位" in w for w in holder["warnings"])


def test_attach_same_slot_carries_without_carry_table_is_conservative():
    import tools.air_pvp_export as export

    holder = _same_slot_result()
    applied = export.attach_same_slot_carries(holder, _same_slot_battle(), 0,
                                              dictionary=SAME_SLOT_DICTIONARY, carry=None,
                                              pets=SAME_SLOT_PETS)
    assert applied == []
    assert any("携带表" in w and "保守不补" in w for w in holder["warnings"])


def test_attach_same_slot_carries_unknown_pair_is_conservative():
    import tools.air_pvp_export as export

    holder = _same_slot_result()
    applied = export.attach_same_slot_carries(holder, _same_slot_battle(9001), 0,
                                              dictionary=SAME_SLOT_DICTIONARY,
                                              carry=_same_slot_carry(), pets=SAME_SLOT_PETS)
    assert applied == []
    assert any("不在官方携带表里" in w for w in holder["warnings"])


def test_attach_same_slot_carries_skips_when_already_linked():
    import tools.air_pvp_export as export

    holder = _same_slot_result()
    holder["decoded"]["ps"][0]["a"] = {"p": 4, "r": 9001}
    holder["decoded"]["ps"][0]["ar"] = 2
    applied = export.attach_same_slot_carries(holder, _same_slot_battle(), 0,
                                              dictionary=SAME_SLOT_DICTIONARY,
                                              carry=_same_slot_carry(), pets=SAME_SLOT_PETS)
    assert applied == []
    assert any("已有契约/召唤关联" in w for w in holder["warnings"])