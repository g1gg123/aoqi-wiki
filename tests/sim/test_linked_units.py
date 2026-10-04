import copy

from aoqi_sim.inputs import from_report
from aoqi_sim.sources import panel_from_raw
from tests.sim.test_inputs import src_stub


def source(dictionary=None):
    result = src_stub()
    base = result["base"][6982]
    result["base"][7576] = copy.deepcopy(base)
    result["base"][7577] = copy.deepcopy(base)
    result["dictionary"] = dictionary or {}
    return result


def raw_record(iid, race=6982, **extra):
    record = {"id": iid, "r": race, "lv": 120, "ip": "120#0#0#0#0#0#0#120#100#100#100#100",
              "shenjue": "1042#1#12|8:7", "sgs": "66:8:66", "astrolabe": "", "badge": ""}
    record.update(extra)
    return record


def fighter(team, fid, race, x, y, vigour=100):
    return {"team_id": team, "fighter_id": fid, "race_id": race, "name": "单位%s" % fid,
            "hp": 1000000, "max_hp": 1000000, "vigour": vigour,
            "position": {"x": x, "y": y},
            "raw": {"nskill": None, "uskills": None, "shp": 0}}


def report(*fighters):
    return {"battle_id": 9, "raw": {"or": {"team": []}}, "fighters": list(fighters)}


def test_own_contract_beast_uses_embedded_record_panel_progression_and_source(monkeypatch):
    import aoqi_sim.inputs as input_module

    captured = {}
    real_assemble = input_module._assemble

    def capture_assemble(src, units, entry_ids, handler_races, progressions=None, plugins=None):
        captured.update(progressions or {})
        return real_assemble(src, units, entry_ids, handler_races, progressions, plugins)

    monkeypatch.setattr(input_module, "_assemble", capture_assemble)
    contract = raw_record(2203, race=7577)
    owner = raw_record(2207, cppl=contract)
    src = source()
    expected, _ = panel_from_raw(src, contract)

    inp, warnings = from_report(src, report(fighter(0, 2207, 6982, 0, 0),
                                            fighter(0, 2208, 7577, 1, 0)), {2207: owner})

    linked = next(unit for unit in inp["units"] if unit["uid"] == "0:2208")
    assert linked["panel"] is not None
    assert linked["panel"] == {key: expected[key] for key in expected if key in linked["panel"]}
    assert "天觉契约兽" in linked["tags"]
    assert captured["0:2208"] == {"stargod": contract["sgs"], "astrolabe": contract["astrolabe"],
                                  "badge": contract["badge"]}
    assert any("队 0 单位 2208（单位2208）按天觉契约兽记录 2203 装配面板（主体 2207）" in w
               for w in warnings)
    assert inp["sources"]["linked_units"] == [{"uid": "0:2208", "kind": "天觉契约兽",
                                               "record_id": 2203, "owner": 2207}]


def test_contract_beast_matches_owner_race_by_group_race_id():
    contract = raw_record(2303, race=7576)
    owner = raw_record(2307, cppl=contract)
    src = source({"7577": {"raceId": 7577, "groupRaceId": 7576}})
    expected, _ = panel_from_raw(src, contract)

    inp, _ = from_report(src, report(fighter(0, 2307, 6982, 0, 0),
                                     fighter(0, 2308, 7577, 1, 0)), {2307: owner})

    linked = next(unit for unit in inp["units"] if unit["uid"] == "0:2308")
    assert linked["panel"] is not None
    assert linked["panel"] == {key: expected[key] for key in expected if key in linked["panel"]}
    assert "天觉契约兽" in linked["tags"]


def test_multiple_contract_candidates_leave_panel_empty_and_list_candidate_ids():
    first = raw_record(2403, race=7577)
    second = raw_record(2404, race=7577)
    raws = {2401: raw_record(2401, cppl=first), 2402: raw_record(2402, cppl=second)}

    inp, warnings = from_report(source(), report(fighter(0, 2401, 6982, 0, 0),
                                                 fighter(0, 2402, 6982, 1, 0),
                                                 fighter(0, 2408, 7577, 2, 0)), raws)

    linked = next(unit for unit in inp["units"] if unit["uid"] == "0:2408")
    assert linked["panel"] is None
    assert not inp["sources"]["linked_units"]
    warning = next(w for w in warnings if "单位 2408" in w and "候选" in w)
    assert "2403" in warning and "2404" in warning


def test_contract_candidate_is_used_only_once():
    owner = raw_record(2451, cppl=raw_record(2453, race=7577))

    inp, warnings = from_report(source(), report(fighter(0, 2451, 6982, 0, 0),
                                                 fighter(0, 2458, 7577, 1, 0),
                                                 fighter(0, 2459, 7577, 2, 0)), {2451: owner})

    first = next(unit for unit in inp["units"] if unit["uid"] == "0:2458")
    second = next(unit for unit in inp["units"] if unit["uid"] == "0:2459")
    assert first["panel"] is not None
    assert second["panel"] is None
    assert [item["uid"] for item in inp["sources"]["linked_units"]] == ["0:2458"]
    assert any("单位 2459" in w and "没有面板" in w for w in warnings)


def test_unmatched_opponent_record_can_supply_enemy_panel():
    record = raw_record(2507, race=7577)
    src = source()
    expected, _ = panel_from_raw(src, record)

    inp, warnings = from_report(src, report(fighter(1, 2588, 7577, 1, 0)), {}, opponent={
        "uid": 77, "name": "合成对手", "cf": {}, "records": {2507: record}})

    linked = next(unit for unit in inp["units"] if unit["uid"] == "1:2588")
    assert linked["panel"] is not None
    assert linked["panel"] == {key: expected[key] for key in expected if key in linked["panel"]}
    assert "天觉契约兽" in linked["tags"]
    assert inp["sources"]["linked_units"] == [{"uid": "1:2588", "kind": "天觉契约兽",
                                               "record_id": 2507, "owner": None}]
    assert any("队 1 单位 2588" in w and "主体 None" in w for w in warnings)


def test_opponent_contract_beast_uses_embedded_contract_record():
    contract = raw_record(2603, race=7577)
    owner = raw_record(2607, cppl=contract)
    src = source()

    inp, _ = from_report(src, report(fighter(1, 2607, 6982, 0, 0),
                                     fighter(1, 2608, 7577, 1, 0)), {}, opponent={
        "uid": 77, "name": "合成对手", "cf": {}, "records": {2607: owner}})

    linked = next(unit for unit in inp["units"] if unit["uid"] == "1:2608")
    assert linked["panel"] is not None
    assert "天觉契约兽" in linked["tags"]
    assert inp["sources"]["linked_units"] == [{"uid": "1:2608", "kind": "天觉契约兽",
                                               "record_id": 2603, "owner": 2607}]


def test_spirit_copies_owner_panel_without_progression_or_missing_panel_warning(monkeypatch):
    import aoqi_sim.inputs as input_module

    captured = {}
    real_assemble = input_module._assemble

    def capture_assemble(src, units, entry_ids, handler_races, progressions=None, plugins=None):
        captured.update(progressions or {})
        return real_assemble(src, units, entry_ids, handler_races, progressions, plugins)

    monkeypatch.setattr(input_module, "_assemble", capture_assemble)
    owner = raw_record(2707)
    inp, warnings = from_report(source(), report(fighter(0, 2707, 6982, 0, 0, vigour=100),
                                                fighter(0, 2708, 6982, 0, 0, vigour=0)), {2707: owner})

    main = next(unit for unit in inp["units"] if unit["uid"] == "0:2707")
    spirit = next(unit for unit in inp["units"] if unit["uid"] == "0:2708")
    assert spirit["relation"] == {"kind": "神使", "owner": "0:2707"}
    assert spirit["panel"] == main["panel"]
    assert spirit["panel"] is not main["panel"]
    assert "异灵" in spirit["tags"]
    assert "0:2708" not in captured
    assert not any("单位 2708" in w and "没有面板" in w for w in warnings)
    assert any("队 0 单位 2708（单位2708）为 0:2707 的异灵" in w for w in warnings)
    assert inp["sources"]["linked_units"] == [{"uid": "0:2708", "kind": "异灵",
                                               "record_id": None, "owner": "0:2707"}]


def test_spirit_does_not_copy_when_owner_panel_is_missing():
    inp, warnings = from_report(source(), report(fighter(0, 2807, 6982, 0, 0, vigour=100),
                                                fighter(0, 2808, 6982, 0, 0, vigour=0)), {})

    spirit = next(unit for unit in inp["units"] if unit["uid"] == "0:2808")
    assert spirit["relation"] == {"kind": "神使", "owner": "0:2807"}
    assert spirit["panel"] is None
    assert "异灵" not in spirit["tags"]
    assert any("队 0 单位 2808" in w and "没有面板" in w for w in warnings)
    assert not any("单位 2808" in w and "异灵" in w for w in warnings)
