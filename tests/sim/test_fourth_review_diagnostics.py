"""第四点审查回归：补表、观察时机与未预测记录的诊断保留。"""
import copy

import pytest

from aoqi_client.battle_report import inspect_messages
from aoqi_client.protocol import explain_execute_code, normalize_change_record
from aoqi_sim.replay import protocol_diagnostics, replay
from tests.client.test_report_diagnostics import TABLE, report
from tests.sim.simbuild import make_input
from tests.sim.test_replay import battle, rec, units


def test_explicit_execute_table_replaces_missing_and_historical_explanations():
    inspected = inspect_messages([{"br": report()}])["battles"][0]
    assert not inspected["actions"][0]["skill_execute"]["known"]
    explained = protocol_diagnostics(inspected, TABLE)
    assert explained["records"][0]["skill_execute"]["name"] == TABLE["1"]["name"]
    assert "缺少" not in explained["skill_execute_source"]
    inspected["actions"][0]["skill_execute"] = explain_execute_code(
        1, {"1": {"name": "旧表", "effect_id": 99, "type": 2}})
    assert protocol_diagnostics(inspected, TABLE)["records"][0]["skill_execute"]["type"] == 1


def test_replay_explicit_table_explains_cached_missing_table_result():
    action = rec(1, (0, 1), 101)
    action.update(execute_code=1, skill_execute=explain_execute_code(1))
    action["raw"]["ses"] = 1
    result = replay(make_input(units()), battle([action]), {}, skill_execute=TABLE)
    assert result["protocol_diagnostics"]["records"][0]["skill_execute"]["known"]


def test_inspection_orders_phases_and_keeps_unconfirmed_observation_without_update():
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["rl"] = [
        {"t": 1, "o": 2, "cr": 7654}, {"t": 1, "cr": 9999}, {"t": 1, "o": 1, "cr": 7000}]
    observed = inspect_messages([{"br": raw}])["battles"][0]["identity_observations"]
    events = [e for e in observed["events"] if e["unit"] == "0:10"]
    assert [(e["timing"], e["before"]["race_id"], e["after"]["race_id"])
            for e in events] == [(2, 7000, 7654), (None, 7654, 7654), (1, 6855, 7000)]
    assert observed["states"]["0:10"]["race_id"] == 7654
    assert events[0]["path"].endswith("/cn/rl/0")


@pytest.mark.parametrize("case", ["unknown_actor", "representer", "other", "missing_source"])
def test_skipped_records_keep_observations_without_changing_prediction(case):
    action = rec(1, (0, 1), 101)
    if case == "unknown_actor":
        action["source"]["fighter_id"] = 999
    elif case == "representer":
        action["kind"] = "representer_event"
    elif case == "other":
        action["kind"] = "unknown"
    else:
        action.pop("source")
    plain = replay(make_input(units()), battle([copy.deepcopy(action)]), {})
    changes = []
    # 对同一目标故意先列技能后，再列技能前与未知时机。
    for index, number in enumerate([{"t": 1, "o": 2, "cr": 7654},
                                     {"t": 1, "o": 1, "cr": 7000}, {"t": 1, "cr": 9999}]):
        changes.append({"path": action["path"] + "/trl/0/tn/rl/%d" % index,
                        "raw": number, "kind": "transform", "normalized": normalize_change_record(number),
                        "subject": {"team_id": 1, "fighter_id": 2, "role": "目标", "role_field": "tn"}})
    action["changes"] = changes
    result = replay(make_input(units()), battle([action]), {})
    events = result["protocol_diagnostics"]["records"][0]["identity_changes"]
    assert [e["timing"] for e in events] == [1, 2, None]
    assert all(e["record"] == 1 and e["unit"] == "1:2" and e["path"] for e in events)
    assert events[1]["before"]["race_id"] == 7000
    assert events[1]["after"]["race_id"] == events[2]["after"]["race_id"] == 7654
    assert result["log"] == plain["log"]
    assert result["checks"] == plain["checks"]


def test_unknown_actor_and_unknown_changed_unit_keep_raw_location():
    action = rec(1, (0, 999), 101)
    number = {"t": 1, "o": 1, "cr": 7654}
    action["changes"] = [{"path": action["path"] + "/cn/rl/0", "raw": number,
                          "kind": "transform", "normalized": normalize_change_record(number)}]
    result = replay(make_input(units()), battle([action]), {})
    event = result["protocol_diagnostics"]["records"][0]["identity_changes"][0]
    assert event["unit"] == "0:999" and event["record"] == 1
    assert event["path"].endswith("/cn/rl/0")
    assert event["before"] is None and event["after"] is None
    assert not event["prediction_supported"]
