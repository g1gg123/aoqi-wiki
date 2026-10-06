"""末尾状态测试使用合成战报，不依赖真实账号。"""
import copy

import pytest

from aoqi_client.battle_report import inspect_messages, inspect_streams
from aoqi_client.battle_report_export import render_log
from tests.client.test_battle_report import report, stream
from tests.client.netbuild import frame


def summary(raw):
    return inspect_messages([raw])["battles"][0]["final_state"]


def test_final_hp_tracks_source_targets_death_and_revival():
    raw = report()
    first = raw["fr"][0]["rl"][0]
    first["cn"]["ahp"] = 950
    first["trl"][0]["tn"]["ahp"] = 0
    second = copy.deepcopy(first)
    second["cn"]["ahp"] = 900
    second["trl"][0]["tn"]["ahp"] = 200
    raw["fr"][0]["rl"].append(second)
    result = summary(raw)
    assert [f["hp"] for f in result["fighters"]] == [900, 200]
    assert all(f["last_action_index"] == 2 for f in result["fighters"])
    assert [t["alive_count"] for t in result["teams"]] == [1, 1]
    assert result["basis"] == "last_reported_state"
    assert result["final_snapshot_covers_all"] is True


def test_unobserved_initial_hp_is_not_claimed_as_terminal_snapshot():
    result = summary(report())
    assert result["final_snapshot_covers_all"] is False
    assert result["fighters"][0]["last_action_index"] == 0
    assert result["teams"][0]["alive_count"] == 1
    assert result["warnings"]


def test_no_action_has_no_final_snapshot():
    raw = report()
    raw["fr"] = [{"rl": []}]
    assert summary(raw)["final_snapshot_covers_all"] is False


def test_players_and_hero_skill_are_exposed_without_inventing_contract_relation():
    raw = report()
    raw["or"]["team"][0]["players"][0]["hs"] = 307217
    battle = inspect_messages([raw])["battles"][0]
    assert battle["players"][0]["hero_skill_id"] == 307217
    assert battle["players"][0]["formation_id"] == 17
    assert "contract_owner_id" not in battle["players"][0]


def test_waiting_contract_is_distinct_from_alive_participant_and_summon_enters():
    raw = report()
    pet = raw["or"]["team"][0]["players"][0]["cts"][0]
    pet.update({"ics": True, "is": False})
    raw["fr"] = [{"rl": []}]
    before = summary(raw)
    assert before["teams"][0]["awaiting_entry_count"] == 1
    assert before["teams"][0]["alive_count"] == 0
    raw["fr"][0]["rl"] = [{"orrt": 2, "cn": {"rl": [
        {"t": 3, "ti": 0, "ci": 10, "pn": "left", "o": 2}]}}]
    after = summary(raw)
    assert after["teams"][0]["alive_count"] == 1
    assert after["fighters"][0]["entry_evidence"][0]["kind"] == "summon"


def test_unknown_summon_is_retained_without_guessing_hp():
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["rl"] = [
        {"t": 3, "ti": 1, "ci": 99, "pn": "right", "o": 2}]
    result = summary(raw)
    assert result["teams"][1]["unknown_count"] == 1
    assert result["fighters"][-1]["fighter_id"] == 99
    assert result["fighters"][-1]["hp"] is None


@pytest.mark.parametrize("invalid", [True, "dead", float("nan"), -1])
def test_invalid_latest_hp_does_not_reuse_stale_positive_hp(invalid):
    raw = report()
    raw["fr"][0]["rl"][0]["trl"][0]["tn"]["ahp"] = invalid
    result = summary(raw)
    assert result["teams"][1]["alive_count"] == 0
    assert result["teams"][1]["unknown_count"] == 1


def test_explicit_null_hp_is_unknown_but_missing_hp_keeps_previous_value():
    raw = report()
    raw["fr"][0]["rl"][0]["trl"][0]["tn"]["ahp"] = None
    assert summary(raw)["teams"][1]["unknown_count"] == 1
    del raw["fr"][0]["rl"][0]["trl"][0]["tn"]["ahp"]
    assert summary(raw)["teams"][1]["alive_count"] == 1


def test_same_fighter_id_in_multiple_players_does_not_merge():
    raw = report()
    extra = copy.deepcopy(raw["or"]["team"][0]["players"][0])
    extra["name"] = "ally"
    raw["or"]["team"][0]["players"].append(extra)
    raw["fr"][0]["rl"][0]["cn"]["ahp"] = 0
    result = summary(raw)
    assert result["teams"][0]["alive_count"] == 1
    assert result["teams"][0]["dead_count"] == 1


def test_enemy_unit_count_is_unrestricted():
    raw = report()
    pets = raw["or"]["team"][1]["players"][0]["cts"]
    original = copy.deepcopy(pets[0])
    pets[:] = [dict(original, id=i) for i in range(20, 40)]
    assert summary(raw)["teams"][1]["alive_count"] == 20


@pytest.mark.parametrize("duplicate", [False, True])
def test_unresolved_initial_identity_is_retained_and_prevents_complete_coverage(duplicate):
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["ahp"] = 950
    pets = raw["or"]["team"][0]["players"][0]["cts"]
    extra = copy.deepcopy(pets[0])
    if not duplicate:
        del extra["id"]
    pets.append(extra)
    result = summary(raw)
    assert len(result["fighters"]) == 3
    assert result["teams"][0]["unknown_count"] >= 1
    assert result["final_snapshot_covers_all"] is False


def test_target_missing_identity_cannot_claim_complete_coverage():
    raw = report()
    action = raw["fr"][0]["rl"][0]
    action["cn"]["ahp"] = 950
    action["trl"].append({"tti": 1, "tpn": "right", "tn": {"ahp": 0}})
    result = summary(raw)
    assert result["final_snapshot_covers_all"] is False
    assert result["teams"][1]["unknown_count"] == 1


def test_incomplete_capture_marks_terminal_summary_unreliable_and_log_shows_counts():
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["ahp"] = 950
    result = inspect_streams([stream(frame({"br": raw}) + b"\x00")])
    assert result["battles"][0]["final_state"]["capture_complete"] is False
    log = render_log(result)
    assert "末尾状态" in log
    assert "存活 1" in log
    assert "英雄技" in log
