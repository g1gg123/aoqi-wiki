"""观察轨迹只用合成数据测试，不将服务器数值当独立计算结果。"""
import copy
import json

import pytest

from aoqi_client.battle_report import inspect_messages
from tests.client.test_battle_report import report


def mapped(raw=None):
    return inspect_messages([raw or report()])["battles"][0]


def test_zero_and_missing_values_keep_independent_snapshots():
    from aoqi_client.battle_timeline import build_timeline
    raw = report()
    action = copy.deepcopy(raw["fr"][0]["rl"][0])
    action["cn"] = {}
    action["trl"][0]["tn"] = {"ahp": 0, "avg": 0}
    raw["fr"][0]["rl"].append(action)
    battle = mapped(raw)
    previous = copy.deepcopy(battle)
    result = build_timeline(battle)
    assert result["steps"][0]["units"][1]["last_reported_hp"] == 1000
    assert result["steps"][1]["units"][1]["last_reported_hp"] == 800
    assert result["steps"][2]["units"][1]["last_reported_hp"] == 0
    assert result["steps"][2]["units"][1]["last_reported_vigour"] == 0
    assert result["steps"][2]["units"][0]["last_reported_vigour"] == 0
    assert result["steps"][1]["observations"][1]["net_hp_change"] == -200
    assert result["simulation_ready"] is False
    assert battle == previous


def test_same_id_across_teams_and_players_is_not_merged():
    from aoqi_client.battle_timeline import build_timeline
    raw = report()
    right = raw["or"]["team"][1]["players"][0]["cts"][0]
    right["id"] = 10
    raw["fr"][0]["rl"][0]["trl"][0]["tci"] = 10
    other = copy.deepcopy(raw["or"]["team"][0]["players"][0])
    other["name"] = "other"
    raw["or"]["team"][0]["players"].append(other)
    units = build_timeline(mapped(raw))["steps"][-1]["units"]
    assert [u["last_reported_hp"] for u in units] == [1000, 1000, 800]


def test_representer_and_unknown_unit_do_not_create_fighters():
    from aoqi_client.battle_timeline import build_timeline
    raw = report()
    a = raw["fr"][0]["rl"][0]
    a["orrt"] = 2
    a["cn"] = {"ahp": 9999}
    a["prl"] = [copy.deepcopy(a["trl"][0])]
    a["prl"][0]["tn"]["ahp"] = 4444
    a["trl"][0]["tci"] = 999
    result = build_timeline(mapped(raw))
    assert len(result["steps"][-1]["units"]) == 2
    assert [u["last_reported_hp"] for u in result["steps"][-1]["units"]] == [1000, 1000]
    assert any(d["code"] == "unknown_unit" for d in result["diagnostics"])
    assert any(o["kind"] == "representer" for o in result["steps"][1]["observations"])


def test_nested_changes_are_preserved_and_not_silently_executed():
    from aoqi_client.battle_timeline import build_timeline
    raw = report()
    f = raw["or"]["team"][0]["players"][0]["cts"][0]
    f.update({"ics": True, "is": False})
    raw["fr"][0]["rl"][0]["cn"]["rl"] = [{"t": 3, "ti": 0, "ci": 10}]
    result = build_timeline(mapped(raw))
    assert result["steps"][0]["units"][0]["initial_summon_flags"] == {"ics": True, "is": False}
    assert result["steps"][1]["unresolved_changes"][0]["kind"] == "summon"
    assert result["unresolved_change_count"] == 1
    assert result["coverage"] == "partial_observations"


@pytest.mark.parametrize("value", [True, "100", float("nan"), float("inf"), -1])
def test_invalid_reported_hp_is_rejected(value):
    from aoqi_client.battle_timeline import build_timeline
    raw = report()
    raw["fr"][0]["rl"][0]["trl"][0]["tn"]["ahp"] = value
    with pytest.raises(ValueError, match="ahp"):
        build_timeline(mapped(raw))


def test_duplicate_initial_identity_and_unknown_version_are_rejected():
    from aoqi_client.battle_timeline import build_timeline
    raw = report()
    player = raw["or"]["team"][0]["players"][0]
    player["cts"].append(copy.deepcopy(player["cts"][0]))
    with pytest.raises(ValueError, match="重复"):
        build_timeline(mapped(raw))
    battle = mapped()
    battle["protocol_status"] = "unsupported_version"
    with pytest.raises(ValueError, match="版本"):
        build_timeline(battle)


def test_first_difference_ignores_capture_metadata_but_finds_target_hp():
    from aoqi_client.battle_timeline import compare_battles
    left = mapped()
    raw = report()
    raw["bi"] = "another"
    right = inspect_messages([{"br": raw}])["battles"][0]
    assert compare_battles(left, right)["status"] == "equal_observations"
    right["actions"][0]["targets"][0]["reported_hp"] = 799
    diff = compare_battles(left, right)
    assert diff["status"] == "different"
    assert diff["first_difference"]["step"] == 1
    assert diff["first_difference"]["field"] == "targets/0/reported_hp"
    assert diff["first_difference"]["left"] == 800
    assert diff["first_difference"]["right"] == 799


def test_initial_event_count_winner_and_unresolved_change_differences():
    from aoqi_client.battle_timeline import compare_battles
    left = mapped()
    right = copy.deepcopy(left)
    right["fighters"][0]["hp"] = 99
    assert compare_battles(left, right)["first_difference"]["step"] == 0
    right = copy.deepcopy(left)
    right["actions"] = []
    assert compare_battles(left, right)["first_difference"]["field"] == "action_count"
    right = copy.deepcopy(left)
    right["reported_winner"] = 1
    assert compare_battles(left, right)["first_difference"]["field"] == "reported_winner"
    right = copy.deepcopy(left)
    right["actions"][0]["changes"] = [{"kind": "unknown", "path": "x", "raw": {"t": 999}}]
    assert compare_battles(left, right)["first_difference"]["step"] == 1


def test_nested_change_player_identity_is_not_discarded():
    from aoqi_client.battle_timeline import compare_battles
    raw = report()
    other = copy.deepcopy(raw["or"]["team"][0]["players"][0])
    other["name"] = "other"
    raw["or"]["team"][0]["players"].append(other)
    raw["fr"][0]["rl"][0]["cn"]["rl"] = [{"t": 3, "ti": 0, "ci": 10, "pn": "left"}]
    right = copy.deepcopy(raw)
    right["fr"][0]["rl"][0]["cn"]["rl"][0]["pn"] = "other"
    assert compare_battles(mapped(raw), mapped(right))["status"] == "different"


def test_cli_temporary_filename_input_is_preserved(tmp_path):
    import battle_timeline_main
    out = tmp_path / "out"
    out.mkdir()
    source = out / "battle-timeline.json.tmp"
    source.write_text(json.dumps(inspect_messages([report()])), encoding="utf-8")
    before = source.read_bytes()
    assert battle_timeline_main.main(["--inspection", str(source), "--out", str(out)]) == 0
    assert source.read_bytes() == before


def test_unknown_actor_player_names_remain_distinguishable():
    from aoqi_client.battle_timeline import compare_battles
    left = mapped()
    left["actions"][0]["source"]["player_name"] = "unknown-a"
    right = copy.deepcopy(left)
    right["actions"][0]["source"]["player_name"] = "unknown-b"
    assert compare_battles(left, right)["status"] == "different"


@pytest.mark.parametrize("case", ["bool_version", "float_version", "null_fighter", "null_source",
                                  "null_target", "null_raw", "null_action", "bad_changes"])
def test_cli_rejects_malformed_inspection_without_touching_output(tmp_path, case):
    import battle_timeline_main
    inspection = inspect_messages([report()])
    battle = inspection["battles"][0]
    if case == "bool_version":
        battle["version"] = True
    elif case == "float_version":
        battle["version"] = 1.0
    elif case == "null_fighter":
        battle["fighters"][0] = None
    elif case == "null_source":
        battle["actions"][0]["source"] = None
    elif case == "null_target":
        battle["actions"][0]["targets"][0] = None
    elif case == "null_raw":
        battle["fighters"][0]["raw"] = None
    elif case == "null_action":
        battle["actions"][0] = None
    else:
        battle["actions"][0]["changes"] = None
    source = tmp_path / "inspection.json"
    source.write_text(json.dumps(inspection), encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    for name in ("battle-timeline.json", "battle-state.txt", "battle-diff.json"):
        (out / name).write_text("previous", encoding="utf-8")
    assert battle_timeline_main.main(["--inspection", str(source), "--out", str(out)]) == 1
    assert all(p.read_text(encoding="utf-8") == "previous" for p in out.iterdir())


def test_cli_step_comparison_and_bad_input_preserve_output(tmp_path):
    import battle_timeline_main
    source = tmp_path / "inspection.json"
    source.write_text(json.dumps(inspect_messages([report()])), encoding="utf-8")
    out = tmp_path / "out"
    assert battle_timeline_main.main(["--inspection", str(source), "--compare", str(source),
                                      "--step", "1", "--out", str(out)]) == 0
    result = json.loads((out / "battle-timeline.json").read_text(encoding="utf-8"))
    assert len(result["steps"]) == 2
    assert "800" in (out / "battle-state.txt").read_text(encoding="utf-8")
    assert json.loads((out / "battle-diff.json").read_text(encoding="utf-8"))["status"] == "equal_observations"
    before = (out / "battle-timeline.json").read_bytes()
    assert battle_timeline_main.main(["--inspection", str(source), "--step", "2", "--out", str(out)]) == 1
    source.write_text('{"capture_complete":false}', encoding="utf-8")
    assert battle_timeline_main.main(["--inspection", str(source), "--out", str(out)]) == 1
    assert (out / "battle-timeline.json").read_bytes() == before
