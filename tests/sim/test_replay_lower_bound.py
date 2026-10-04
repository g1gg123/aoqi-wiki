"""伤害下限检查：只用合成输入与战报验证截断样本。"""
import pytest

from aoqi_sim.replay import CHECKS, replay, replay_text, summarize, summary_text
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_replay import battle, by_key, rec


def _case(capped="击杀截断", damage=300):
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6)]
    record = rec(1, (0, 1), 101, [((1, 2), damage, 0 if capped == "击杀截断" else 10 ** 6)])
    if capped == "灵盾破碎无溢出":
        units[1]["initial"] = {"max_hp": 10 ** 6, "hp": 10 ** 6, "shield": damage, "vigour": 0}
        record["targets"][0]["raw"]["tn"].update(att_hps="0", att_shps=str(-damage), ashp=0)
    return make_input(units), battle([record])


@pytest.mark.parametrize("capped", ["击杀截断", "灵盾破碎无溢出"])
@pytest.mark.parametrize("damage,matched", [(300, 1), (500, 1), (700, 0)])
def test_capped_damage_checks_lower_bound(capped, damage, matched):
    data, report = _case(capped, damage)
    result = replay(data, report, {})
    checks = by_key(result)
    lower = checks["damage_lower"]
    assert (lower["checked"], lower["matched"], lower["skipped"]) == (1, matched, {})
    assert checks["damage_single"] == {
        "key": "damage_single", "name": "伤害（单目标）", "checked": 0, "matched": 0,
        "skipped": {"%s（只能当下限）" % capped: 1}, "differences": []}
    if matched:
        assert lower["differences"] == []
    else:
        diff = lower["differences"][0]
        assert (diff["expected"], diff["predicted"], diff["target"]) == (damage, 500, "1:2")
        assert (diff["capped"], diff["ratio"], diff["critical"], diff["block"]) == (capped, 1.4, False, False)
    sample = result["damage_samples"][0]
    assert (sample["capped"], sample["predicted"], sample["skip"]) == (
        capped, 500, "%s（只能当下限）" % capped)


@pytest.mark.parametrize("capped", ["击杀截断", "灵盾破碎无溢出"])
def test_capped_damage_without_panel_is_skipped(capped):
    data, report = _case(capped)
    data["units"][0]["panel"] = None
    data["units"][0]["initial"] = {"max_hp": 1000, "hp": 1000, "vigour": 0}
    checks = by_key(replay(data, report, {}))
    lower = checks["damage_lower"]
    assert (lower["checked"], lower["matched"], lower["differences"]) == (0, 0, [])
    assert lower["skipped"] == {"缺少面板": 1}
    assert checks["damage_single"]["skipped"] == {"%s（只能当下限）" % capped: 1}


@pytest.mark.parametrize("in_book,multiplier,reason", [
    (False, None, "其他技能"), (True, None, "技能倍率未知"), (True, 1.0, None)])
def test_capped_other_skill_uses_existing_skip_order(in_book, multiplier, reason):
    data, report = _case()
    report["actions"][0]["skill_id"] = 999
    if in_book:
        data["units"][0]["skill_book"] = {"999": {"id": 999, "kind_hint": None, "multiplier": multiplier}}
    checks = by_key(replay(data, report, {}))
    lower = checks["damage_lower"]
    assert lower["skipped"] == ({reason: 1} if reason else {})
    assert (lower["checked"], lower["matched"]) == ((0, 0) if reason else (1, 1))
    assert checks["damage_single"]["skipped"] == {"击杀截断（只能当下限）": 1}


def test_uncapped_damage_keeps_single_check_and_no_lower_bound_count():
    data, report = _case(capped=None, damage=500)
    checks = by_key(replay(data, report, {}))
    assert checks["damage_lower"] == {
        "key": "damage_lower", "name": "伤害下限（截断样本）", "checked": 0, "matched": 0,
        "skipped": {}, "differences": []}
    assert checks["damage_single"] == {
        "key": "damage_single", "name": "伤害（单目标）", "checked": 1, "matched": 1,
        "skipped": {}, "differences": []}


def test_lower_bound_summary_and_text_include_multiple_battles():
    results = [replay(*_case(capped, damage), {}) for capped, damage in [
        ("击杀截断", 300), ("灵盾破碎无溢出", 700)]]
    data, report = _case()
    data["units"][0]["panel"] = None
    data["units"][0]["initial"] = {"max_hp": 1000, "hp": 1000, "vigour": 0}
    results.append(replay(data, report, {}))
    summary = summarize(results)
    lower = by_key(summary)["damage_lower"]
    assert (lower["checked"], lower["matched"], lower["skipped"]) == (2, 1, {"缺少面板": 1})
    assert [b["rates"]["damage_lower"] for b in summary["battles"]] == [1.0, 0.0, None]
    keys = [key for key, _ in CHECKS]
    assert keys[keys.index("damage_multi") + 1] == "damage_lower"
    assert "伤害下限（截断样本） | 1/1" in replay_text(results[0])
    assert "伤害下限（截断样本） | 1/2 | 50.0%" in summary_text(summary)
