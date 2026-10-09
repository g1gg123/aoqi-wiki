"""逐步重放伤害样本：只用合成战斗输入与战报。"""
import json
import math

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin
from aoqi_sim.replay import replay
from battle_sim_main import main
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_replay import battle, rec


def _single_hit(units=None, damage=500, hp_after=999500):
    units = units or [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6)]
    record = rec(12, (0, 1), 101, [((1, 2), damage, hp_after)], rnd=3)
    return make_input(units), battle([record])


def test_multisegment_damage_exports_and_compares_one_sample_per_segment():
    data, report = _single_hit()
    target = report["actions"][0]["targets"][0]["raw"]["tn"]
    target["att_hps"] = "-500,-500,-500"
    target["att_shps"] = "0,0,0"
    target["ahp"] = 998500

    result = replay(data, report, {})
    samples = result["damage_samples"]
    check = {item["key"]: item for item in result["checks"]}["damage_single"]

    assert len(samples) == 3
    assert [(item["segment"], item["segments"], item["actual"]) for item in samples] == [
        (0, 3, 500), (1, 3, 500), (2, 3, 500)]
    assert (check["checked"], check["matched"]) == (3, 3)


def test_segment_count_mismatch_skips_comparison_and_applies_report_total():
    data, report = _single_hit([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=400)],
                               damage=1500, hp_after=0)
    target = report["actions"][0]["targets"][0]["raw"]["tn"]
    target["att_hps"] = "-500,-500,-500"
    target["att_shps"] = "0,0,0"

    result = replay(data, report, {})
    check = {item["key"]: item for item in result["checks"]}["damage_single"]
    reason = "段数不一致（战报 3 段，引擎 1 段）"
    damage_events = [item for item in result["log"]
                     if item.get("type") == "伤害" and item.get("damage_type") == "直接"]

    assert check["checked"] == 0 and check["skipped"] == {reason: 3}
    assert [item["skip"] for item in result["damage_samples"]] == [reason] * 3
    assert len(damage_events) == 1 and damage_events[0]["value"] == 1500


def test_replay_exports_components_that_reproduce_supported_prediction():
    data, report = _single_hit()

    result = replay(data, report, {})

    sample = result["damage_samples"][0]
    parts = sample["components"]
    raw = parts["multiplier"] * (1 + parts["damage_up"] + parts["random_up"] - parts["taken_down"])
    raw *= (parts["attacker_stats"]["超物攻"] - parts["target_stats"]["超物防"])
    raw *= parts["restraint"] * parts["vigour"]
    if sample["critical"]:
        raw *= parts["crit_factor"] + parts["crit_bonus"]
    if sample["block"]:
        raw *= parts["block_factor"]

    assert len(result["damage_samples"]) == 1
    assert sample["components"]["missing"] == []
    assert sample["predicted"] == 500
    assert sample["predicted"] == math.floor(raw) + parts["break_extra"] + parts["fixed_up"] \
        + parts["whole_up"] + parts["instant_up"] - parts["fixed_down"] - parts["solid_down"]
    assert (sample["battle_id"], sample["action_index"], sample["round"]) == ("synthetic", 12, 3)
    assert (sample["actor_race"], sample["target_race"]) == (1, 1)
    assert (sample["actor_name"], sample["target_name"]) == ("单位1", "单位2")
    assert (sample["actual"], sample["critical"], sample["block"], sample["capped"], sample["skip"]) == (
        500, False, False, None, None)
    assert (sample["skill_id"], sample["skill_kind"], sample["regular"], sample["hits_in_action"]) == (
        101, "normal", True, 1)


@pytest.mark.parametrize("missing_side", ["attacker", "target", "both"])
def test_missing_panel_still_exports_available_components_without_extra_unsupported(missing_side):
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6)]
    sides = ("attacker", "target") if missing_side == "both" else (missing_side,)
    for side in sides:
        missing = next(unit for unit in units if unit["team"] == (0 if side == "attacker" else 1))
        missing["panel"] = None
        missing["initial"] = {"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 0}
    data, report = _single_hit(units)

    result = replay(data, report, {})

    sample = result["damage_samples"][0]
    parts = sample["components"]
    assert parts["missing"] == list(sides)
    assert sample["skip"] == "缺少面板"
    assert result["unsupported_count"] == 1
    assert parts["restraint"] == 1.0 and parts["vigour"] == 1.0 and parts["taken_down"] == 0.0
    if "target" in sides:
        assert set(parts["target_stats"].values()) == {None}
    else:
        assert parts["target_stats"]["超物防"] is not None
    if "attacker" in sides:
        assert set(parts["attacker_stats"].values()) == {None}
    else:
        assert parts["attacker_stats"]["超物攻"] is not None
    assert result["checks"][6]["skipped"] == {"缺少面板": 1}


def test_kill_damage_sample_is_full_damage_not_capped():
    data, report = _single_hit(damage=300, hp_after=0)
    report["actions"][0]["targets"][0]["raw"]["tn"]["ahp"] = 0

    sample = replay(data, report, {})["damage_samples"][0]

    assert sample["capped"] is None              # 击杀时战报记录的是完整伤害
    assert sample["skip"] is None
    assert sample["components"] is not None


def _final_down_plugin():
    plugin_id = "测试:最终减伤"
    return plugin_id, load_plugin({
        "id": plugin_id, "name": "合成最终减伤", "status": "待验证",
        "triggers": [{"when": "开战", "target": "自身",
                      "do": [{"effect": "最终减伤", "value": 0.18}]}],
    })


def test_kill_with_final_down_compares_unscaled_prediction():
    plugin_id, plugin = _final_down_plugin()
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=400, plugins=[plugin_id])]
    data, report = _single_hit(units, damage=500, hp_after=0)
    report["actions"][0]["targets"][0]["raw"]["tn"]["ahp"] = 0

    result = replay(data, report, {plugin_id: plugin})
    sample = result["damage_samples"][0]
    damage_check = {check["key"]: check for check in result["checks"]}["damage_single"]
    damage_event = next(event for event in result["log"] if event.get("type") == "伤害")

    assert (damage_check["checked"], damage_check["matched"]) == (1, 1)
    assert sample["predicted"] == 500
    assert sample["kill_unscaled"] is True
    assert "击杀：战报记录未乘最终减伤" in sample["notes"]
    assert (damage_event["value"], damage_event["predicted"]) == (sample["actual"], 410)


def test_non_kill_with_final_down_keeps_scaled_prediction():
    plugin_id, plugin = _final_down_plugin()
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=1000, plugins=[plugin_id])]
    data, report = _single_hit(units, damage=410, hp_after=590)
    report["actions"][0]["targets"][0]["raw"]["tn"]["ahp"] = 590

    result = replay(data, report, {plugin_id: plugin})
    sample = result["damage_samples"][0]
    damage_check = {check["key"]: check for check in result["checks"]}["damage_single"]

    assert (damage_check["checked"], damage_check["matched"]) == (1, 1)
    assert sample["predicted"] == 410
    assert sample["kill_unscaled"] is False
    assert "击杀：战报记录未乘最终减伤" not in sample["notes"]


def test_kill_without_final_down_keeps_prediction_and_marks_sample_false():
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=400)]
    data, report = _single_hit(units, damage=500, hp_after=0)
    report["actions"][0]["targets"][0]["raw"]["tn"]["ahp"] = 0

    result = replay(data, report, {})
    sample = result["damage_samples"][0]
    damage_check = {check["key"]: check for check in result["checks"]}["damage_single"]

    assert (damage_check["checked"], damage_check["matched"]) == (1, 1)
    assert sample["predicted"] == 500
    assert sample["kill_unscaled"] is False
    assert "击杀：战报记录未乘最终减伤" not in sample["notes"]


def test_missing_target_panel_does_not_consume_instant_status():
    instant = {"id": "测试:瞬杀", "name": "瞬杀样本", "status": "待验证", "triggers": [
        {"when": "开战", "if": {}, "target": "自身", "filter": {}, "limit": {"per_battle": 1}, "do": [
            {"effect": "条件修正", "key": "伤害提升", "value": 0.25,
             "when": {"skill.kind": "normal"}},
            {"effect": "随机增伤", "min": 0.1, "max": 0.3},
            {"effect": "加状态", "name": "瞬杀", "charges": 1, "params": {"value": 12345}}]}]}
    attacker = make_unit(0, 1, 0, plugins=["测试:瞬杀"])
    target = make_unit(1, 2, 0, panel=None,
                       initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 0})
    data, report = _single_hit([attacker, target])

    result = replay(data, report, {"测试:瞬杀": instant})

    assert result["damage_samples"][0]["components"]["instant_up"] == 12345
    assert result["damage_samples"][0]["components"]["damage_up"] == 0.25
    assert result["damage_samples"][0]["components"]["random_up"] == 0.2
    assert result["damage_samples"][0]["components"]["random_up_range"] == [0.1, 0.3]
    assert not [event for event in result["log"]
                if event["type"] == "状态结束" and event.get("name") == "瞬杀"]


def test_missing_corresponding_damage_event_is_reported_in_sample():
    dead_target = make_unit(1, 2, 0, hp=10 ** 6,
                            initial={"max_hp": 10 ** 6, "hp": 0, "vigour": 0})
    data, report = _single_hit([make_unit(0, 1, 0), dead_target], damage=0, hp_after=0)

    sample = replay(data, report, {})["damage_samples"][0]

    assert sample["components"] is None
    assert sample["predicted"] is None
    assert sample["skip"] == "段数不一致（战报 1 段，引擎 0 段）"


def test_destroy_damage_event_has_no_components():
    data, _ = _single_hit()
    engine = Engine(data, {}, handlers={}, scene_handlers={})
    engine.begin()

    engine.destroy("0:1", "1:2", 10, "合成测试")

    event = next(event for event in engine.log if event["type"] == "伤害")
    assert event["damage_type"] == "毁灭"
    assert "components" not in event


def test_replay_cli_writes_merged_damage_samples_for_multiple_battles(tmp_path):
    data, report = _single_hit()
    input_path = tmp_path / "input.json"
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    input_path.write_text(json.dumps(data), encoding="utf-8")
    inspection_paths = []
    for number in (1, 2):
        current = dict(report, battle_id="synthetic-%d" % number)
        path = tmp_path / ("inspection-%d.json" % number)
        path.write_text(json.dumps({"status": "found", "capture_complete": True,
                                   "battles": [current]}), encoding="utf-8")
        inspection_paths.append(path)
    out_dir = tmp_path / "replay-out"

    code = main(["replay", "--input", str(input_path), "--input", str(input_path),
                 "--inspection", str(inspection_paths[0]), "--inspection", str(inspection_paths[1]),
                 "--plugins", str(plugin_dir), "--out", str(out_dir)])

    lines = (out_dir / "damage-samples.jsonl").read_text(encoding="utf-8").splitlines()
    samples = [json.loads(line) for line in lines]
    assert code == 0
    assert len(samples) == 2
    assert all(sample["kill_unscaled"] is False for sample in samples)
    assert all("单位1" in line for line in lines)
    assert [sample["replay_dir"] for sample in samples] == ["1-synthetic-1", "2-synthetic-2"]
    for directory in ("1-synthetic-1", "2-synthetic-2"):
        replay_json = json.loads((out_dir / directory / "replay.json").read_text(encoding="utf-8"))
        assert len(replay_json["damage_samples"]) == 1


def _random_up_plugin():
    return {"测试:随机增伤": load_plugin({"id": "测试:随机增伤", "name": "随机增伤", "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身", "do": [{"effect": "随机增伤", "min": 0.1, "max": 0.3}]}]})}


def test_random_up_samples_are_checked_against_range():
    # 带随机增伤的样本：中值对不上时另计「伤害区间」检查，实际值落在区间两端（含端点）就算一致
    attacker = make_unit(0, 1, 0, plugins=["测试:随机增伤"])
    data, report = _single_hit([attacker, make_unit(1, 2, 0, hp=10 ** 6)])
    probe = replay(data, report, _random_up_plugin())
    lo, hi = probe["damage_samples"][0]["range"]
    assert lo < probe["damage_samples"][0]["predicted"] < hi

    for damage, matched in ((lo, 1), (hi, 1), (lo - 1, 0), (hi + 1, 0)):
        data, report = _single_hit([attacker, make_unit(1, 2, 0, hp=10 ** 6)],
                                   damage=damage, hp_after=10 ** 6 - damage)
        checks = {c["key"]: c for c in replay(data, report, _random_up_plugin())["checks"]}
        assert (checks["damage_range"]["checked"], checks["damage_range"]["matched"]) == (1, matched)


def test_samples_without_random_up_skip_range_check():
    result = replay(*_single_hit(), {})
    checks = {c["key"]: c for c in result["checks"]}
    assert result["damage_samples"][0]["range"] is None
    assert checks["damage_range"]["checked"] == 0
