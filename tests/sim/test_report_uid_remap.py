# -*- coding: utf-8 -*-
"""输入侧战报 uid 对号（Phase 2 修复 1）：天觉/伴生按 (阵营, 本体 raceId, 出现序号) 对号。

覆盖规格要求的五类行为：

1. 精确匹配 remap（背包记录 id → 战报 uid）；
2. 皮肤按本体（groupRaceId 链）匹配；
3. 同队多伴生按出现序号匹配；
4. 无匹配时回退原 uid（不猜）；
5. 默认 `report_units=None` 零行为变化。

另补「敌方伴生同样对号」与「pvp_calibration 真实链路透传战报单位表」两条。
"""
import pytest

from aoqi_sim import inputs


def _src():
    dictionary = {
        "7588": {"raceId": 7588, "groupRaceId": 0, "name": "路因加德"},
        "7573": {"raceId": 7573, "groupRaceId": 0, "name": "终湮灵本体"},
        "7574": {"raceId": 7574, "groupRaceId": 7573, "name": "终湮灵"},
        "7575": {"raceId": 7575, "groupRaceId": 7573, "name": "终湮灵皮肤"},
    }
    return {
        "skills": {},
        "dictionary": dictionary,
        "carry": [{"type": "天觉召唤", "type_id": "8", "carriers": [7588],
                   "carried": [7573, 7574, 7575], "carrier_bases": [7588],
                   "carried_bases": [7573], "desc": "", "gimmick": ""}],
    }


def _owner(instance_id, uid=None, slot=0, race=7588):
    return {"uid": uid or "0:%d" % instance_id, "team": 0, "fighter_id": instance_id,
            "race_id": race, "slot": slot, "relation": None, "plugins": [], "tags": [],
            "initial": None}


@pytest.fixture(autouse=True)
def _stub_attack_kind(monkeypatch):
    """面板/职业补全依赖真实 cfg：这里只要对号逻辑，桩掉外部依赖。"""
    monkeypatch.setattr("aoqi_sim.lineup._fill_attack_kind", lambda src, unit: None)


def _restore(src, owners, pets, report_units=None):
    units = list(owners)
    placed = {owner["fighter_id"]: owner for owner in owners}
    progressions = {}
    warnings = []
    inputs._restore_cppl_carries(src, placed, pets, units, progressions, warnings,
                                 report_units=report_units)
    return progressions, warnings


def test_restore_cppl_matches_report_uid():
    src = _src()
    owner = _owner(2207)
    pet = {"instance_id": 2207, "raw": {"cppl": {"id": 2203, "r": 7574}}}
    progressions, warnings = _restore(
        src, [owner], {2207: pet},
        [{"team_id": 0, "fighter_id": 2213, "race_id": 7574,
          "identity_flags": {"ibs": True}}])
    assert owner["summon"]["uid"] == "0:2213"
    assert owner["summon"]["fighter_id"] == 2213
    assert "0:2213" in progressions and "0:2203" not in progressions
    assert any("恢复天觉召唤 0:2213" in text for text in warnings)


def test_skin_matches_base_via_group_race_id():
    """输入是皮肤（7575→本体 7573）、战报是本体（7573）时同样命中。"""
    src = _src()
    owner = _owner(2207)
    pet = {"instance_id": 2207, "raw": {"cppl": {"id": 2203, "r": 7575}}}
    _restore(src, [owner], {2207: pet},
             [{"team_id": 0, "fighter_id": 2213, "race_id": 7573}])
    assert owner["summon"]["uid"] == "0:2213"
    # 反向：输入本体、战报皮肤也要命中
    owner2 = _owner(2307)
    pet2 = {"instance_id": 2307, "raw": {"cppl": {"id": 2303, "r": 7573}}}
    _restore(src, [owner2], {2307: pet2},
             [{"team_id": 0, "fighter_id": 2309, "race_id": 7575}])
    assert owner2["summon"]["uid"] == "0:2309"


def test_same_team_two_companions_match_by_occurrence():
    src = _src()
    first = _owner(2207, slot=0)
    second = _owner(2307, slot=1)
    pets = {2207: {"instance_id": 2207, "raw": {"cppl": {"id": 2203, "r": 7574}}},
            2307: {"instance_id": 2307, "raw": {"cppl": {"id": 2303, "r": 7574}}}}
    _restore(src, [first, second], pets,
             [{"team_id": 0, "fighter_id": 2309, "race_id": 7574},
              {"team_id": 0, "fighter_id": 2209, "race_id": 7574}])
    # 按**战报出现序号**分配：第 1 个伴生拿第 1 个战报单位，与 slot 无关
    assert first["summon"]["uid"] == "0:2309"
    assert second["summon"]["uid"] == "0:2209"


def test_unmatched_falls_back_to_record_uid():
    src = _src()
    owner = _owner(2207)
    pet = {"instance_id": 2207, "raw": {"cppl": {"id": 2203, "r": 7574}}}
    progressions, _warnings = _restore(src, [owner], {2207: pet},
                                      [{"team_id": 1, "fighter_id": 2213, "race_id": 7574}])
    assert owner["summon"]["uid"] == "0:2203"      # 阵营不同 → 不匹配
    assert "0:2203" in progressions
    assert not any(text.startswith("战报 uid 对号") for text in _warnings)


def test_default_none_is_noop():
    src = _src()
    owner = _owner(2207)
    pet = {"instance_id": 2207, "raw": {"cppl": {"id": 2203, "r": 7574}}}
    _restore(src, [owner], {2207: pet})
    assert owner["summon"]["uid"] == "0:2203"


def test_matcher_excludes_units_already_in_input():
    """战报里已在输入中的 uid（主精灵）不是对号目标，绝不会被伴生抢走。"""
    src = _src()
    main = _owner(2207, uid="0:2213", race=7574)
    matcher = inputs._ReportCarryMatcher(
        src, [{"team_id": 0, "fighter_id": 2213, "race_id": 7574}], [main])
    assert matcher.match(0, 7574) is None


def test_remap_carries_handles_opponent_nested_summon():
    src = _src()
    enemy = {"uid": "1:1387", "team": 1, "fighter_id": 1387, "race_id": 7588, "slot": 0,
             "relation": None, "summon": {"uid": "1:1385", "race_id": 7574, "slot": None}}
    units = [enemy]
    progressions = {"1:1385": {"stargod": None}}
    matcher = inputs._ReportCarryMatcher(
        src, [{"team_id": 1, "fighter_id": 1391, "race_id": 7574}], units)
    inputs._remap_report_carries(matcher, units, progressions)
    assert enemy["summon"]["uid"] == "1:1391"
    assert enemy["summon"]["fighter_id"] == 1391
    assert "1:1391" in progressions and "1:1385" not in progressions


def test_remap_carries_handles_top_level_relation_unit():
    src = _src()
    linked = {"uid": "1:1385", "team": 1, "fighter_id": 1385, "race_id": 7574, "slot": 2,
              "relation": {"kind": "天觉契约", "owner": "1:1387"}}
    units = [linked]
    matcher = inputs._ReportCarryMatcher(
        src, [{"team_id": 1, "fighter_id": 1391, "race_id": 7574}], units)
    inputs._remap_report_carries(matcher, units, {})
    assert linked["uid"] == "1:1391"
    assert linked["relation"] == {"kind": "天觉契约", "owner": "1:1387"}


def test_from_formation_writes_sources_and_remaps_code_summon():
    """阵型代码显式携带的天觉召唤也走同一套对号，明细写进 sources.report_uid_remap。"""
    from aoqi_sim.inputs import from_formation
    from tests.sim.test_inputs import formation_src, formation_code, ROSTER, LINEUP

    src = formation_src()
    src["dictionary"]["7573"] = {"raceId": 7573, "groupRaceId": 0, "name": "精灵7573"}
    src["carry"] = [{"type": "天觉召唤", "type_id": "8", "carriers": [7580],
                    "carried": [7573], "carrier_bases": [7580], "carried_bases": [7573],
                    "desc": "", "gimmick": ""}]
    code = formation_code("{v0sc{h{i306260}p{i808001}}ps[{p0r7505}{ar2p1r7580a{p1r7573}}]}")
    report_units = [{"team_id": 0, "fighter_id": 4001, "race_id": 7573,
                     "identity_flags": {"ibs": True}}]
    inp, warnings = from_formation(src, code, ROSTER, LINEUP, report_units=report_units)
    owner = next(unit for unit in inp["units"] if unit["team"] == 0 and unit.get("summon"))
    assert owner["summon"]["uid"] == "0:4001"
    assert owner["summon"]["fighter_id"] == 4001
    remap = inp["sources"]["report_uid_remap"]
    assert remap and remap[0]["uid"] == "0:4001" and remap[0]["from"] != remap[0]["uid"]
    assert any(text.startswith("战报 uid 对号") for text in warnings)


def test_from_formation_without_report_units_is_unchanged():
    """默认不传战报单位：没有 report_uid_remap 键、召唤 uid 保持背包记录 id。"""
    from aoqi_sim.inputs import from_formation
    from tests.sim.test_inputs import formation_src, formation_code, ROSTER, LINEUP

    src = formation_src()
    src["dictionary"]["7573"] = {"raceId": 7573, "groupRaceId": 0, "name": "精灵7573"}
    src["carry"] = [{"type": "天觉召唤", "type_id": "8", "carriers": [7580],
                    "carried": [7573], "carrier_bases": [7580], "carried_bases": [7573],
                    "desc": "", "gimmick": ""}]
    code = formation_code("{v0sc{h{i306260}p{i808001}}ps[{p0r7505}{ar2p1r7580a{p1r7573}}]}")
    inp, _warnings = from_formation(src, code, ROSTER, LINEUP)
    assert "report_uid_remap" not in inp["sources"]
    owner = next(unit for unit in inp["units"] if unit["team"] == 0 and unit.get("summon"))
    assert owner["summon"]["uid"] == "0:4"        # 阵型代码显式携带 → 背包实例 id（旧行为）


def test_engine_predict_passes_report_units(monkeypatch):
    """真实链路：pvp_calibration.engine_predict 把 battle["fighters"] 传给 pvp_input。"""
    from aoqi_sim import pvp_calibration as pc

    captured = {}
    fighters = [{"team_id": 0, "fighter_id": 2213, "race_id": 7574}]

    def fake_pvp_input(src, code, roster, opponent, scene_name, presets, plugins, **kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop-here")

    monkeypatch.setattr("aoqi_sim.lineup.pvp_input", fake_pvp_input)
    monkeypatch.setattr(pc, "load_roster", lambda path: {"pets": []})
    monkeypatch.setattr(pc, "_resolve_real_battle", lambda sample, notes: {"fighters": fighters})
    sample = {"attacker_formation_code": "AQx=LEGEND", "scene": "arena",
              "attacker_roster_path": "dummy.json",
              "defender": {"cf": {"ps": "0#0#0#0#0#0#0#0#0"}, "records": {}}}
    with pytest.raises(pc.EngineUnavailable, match="stop-here"):
        pc.engine_predict(sample, src={"ok": True}, plugins={"ok": True}, presets={}, seeds=(0,))
    assert captured.get("report_units") == fighters


def test_engine_predict_without_battle_keeps_report_units_none(monkeypatch):
    from aoqi_sim import pvp_calibration as pc

    captured = {}

    def fake_pvp_input(src, code, roster, opponent, scene_name, presets, plugins, **kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop-here")

    monkeypatch.setattr("aoqi_sim.lineup.pvp_input", fake_pvp_input)
    monkeypatch.setattr(pc, "load_roster", lambda path: {"pets": []})
    monkeypatch.setattr(pc, "_resolve_real_battle", lambda sample, notes: None)
    sample = {"attacker_formation_code": "AQx=LEGEND", "scene": "arena",
              "attacker_roster_path": "dummy.json",
              "defender": {"cf": {"ps": "0#0#0#0#0#0#0#0#0"}, "records": {}}}
    with pytest.raises(pc.EngineUnavailable, match="stop-here"):
        pc.engine_predict(sample, src={"ok": True}, plugins={"ok": True}, presets={}, seeds=(0,))
    assert captured.get("report_units") is None