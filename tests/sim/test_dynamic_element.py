"""究一系的动态属性：仅使用合成单位与克制表。"""
from pathlib import Path

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import _assemble
from aoqi_sim.plugins import load_dir
from aoqi_sim.replay import replay
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_replay import battle, rec


CLAUSE = "攻击前与受到攻击前，变为克制目标的属性"
PLUGIN = "精灵:5327:究"
RACES = (5327, 5328, 5330, 5332, 5334, 5336, 5340, 5349,
         5700, 6710, 7301, 7302, 7315, 7319)
NO_CRIT = {"critical": False, "block": False}


def _table(base=21):
    elements = [str(n) for n in range(base, base + 8)]
    coeffs = {a: {t: 1.0 for t in elements} for a in elements}
    e1, e2, e3 = elements[:3]
    coeffs[e3][e1], coeffs[e1][e3] = 1.5, 0.5
    coeffs[e1][e2], coeffs[e2][e1] = 1.5, 0.5
    return {"coeffs": coeffs, "weak": 0.5, "strong": 1.5}


def _engine(a="22", t="21", attacker=True, defender=False, table=None):
    eng = Engine(make_input([
        make_unit(0, 1, 0, element=a, hp=10 ** 6),
        make_unit(1, 2, 0, element=t, hp=10 ** 6)],
        restraint=table or _table()), {})
    eng.halt_on_end = False
    eng.begin()
    for uid, enabled in (("0:1", attacker), ("1:2", defender)):
        if enabled:
            eng.add_status(uid, Status("克制变色", "测试究天命", max_stacks=1), "测试")
    return eng


def _strike(eng, a="0:1", t="1:2"):
    value = eng.strike(a, t, 1.0, "测试", judgment=NO_CRIT)
    parts = [e["components"] for e in eng.log if e["type"] == "伤害"][-1]
    return value, parts


def _changes(eng):
    return [e for e in eng.log if e.get("effect") == "属性变化"]


def test_attacker_changes_before_prediction_and_reports_elements():
    eng = _engine()
    value, parts = _strike(eng)
    assert value == 750
    assert parts["restraint"] == 1.5
    assert (parts["attacker_element"], parts["target_element"]) == ("23", "21")
    assert eng.units["0:1"].spec["element"] == "22"
    event = _changes(eng)[0]
    assert {k: event[k] for k in ("type", "effect", "unit", "from", "to", "source")} == {
        "type": "效果", "effect": "属性变化", "unit": "0:1", "from": "22", "to": "23",
        "source": "测试究天命"}


@pytest.mark.parametrize("element", ["21", "23"])
def test_defender_uses_attackers_current_element(element):
    eng = _engine(t=element, attacker=False, defender=True)
    value, parts = _strike(eng)
    assert eng.units["1:2"].element == "21"
    assert parts["restraint"] == 0.5
    assert value == 250


def test_no_restraining_candidate_keeps_element():
    eng = _engine(t="24")
    _, parts = _strike(eng)
    assert parts["attacker_element"] == "22"
    assert not _changes(eng)


def test_both_change_attacker_then_defender():
    table = _table()
    table["coeffs"]["22"]["23"] = 1.5
    eng = _engine(attacker=True, defender=True, table=table)
    _, parts = _strike(eng)
    assert [(e["unit"], e["from"], e["to"]) for e in _changes(eng)] == [
        ("0:1", "22", "23"), ("1:2", "21", "22")]
    assert (parts["attacker_element"], parts["target_element"]) == ("23", "22")
    assert parts["restraint"] == 1.0


def test_element_persists_across_rounds_and_changes_again():
    eng = _engine()
    _strike(eng)
    eng.begin_round(1)
    eng.begin_round(2)
    assert eng.units["0:1"].element == "23"
    _strike(eng)
    assert len(_changes(eng)) == 1
    eng.units["1:2"].element = "22"
    _, parts = _strike(eng)
    assert parts["attacker_element"] == "21"
    assert parts["restraint"] == 1.5


def test_largest_coefficient_wins_and_ties_use_numeric_order():
    table = _table()
    table["coeffs"]["24"]["21"] = 2.0
    table["coeffs"]["25"]["21"] = 2.0
    eng = _engine(table=table)
    _, parts = _strike(eng)
    assert parts["attacker_element"] == "24"
    assert parts["restraint"] == 2.0


def test_candidates_stay_in_current_tier():
    table = _table(10021)
    table["coeffs"]["23"] = {"10021": 3.0}
    eng = _engine(a="10022", t="10021", table=table)
    _, parts = _strike(eng)
    assert parts["attacker_element"] == "10023"
    assert parts["restraint"] == 1.5


@pytest.mark.parametrize("element", ["1", "20", "29", None])
def test_other_tiers_and_missing_element_do_not_change(element):
    eng = _engine(a=element)
    _strike(eng)
    assert eng.units["0:1"].element == element
    assert not _changes(eng)


def test_missing_table_does_not_change_element():
    eng = _engine()
    eng.input["scene"]["restraint"] = None
    _, parts = _strike(eng)
    assert parts["attacker_element"] == "22"
    assert not _changes(eng)


def test_current_element_is_used_without_dynamic_status():
    eng = _engine(attacker=False)
    eng.units["0:1"].element = "23"
    _, parts = _strike(eng)
    assert parts["restraint"] == 1.5


def test_same_element_condition_uses_current_elements():
    eng = _engine(attacker=False)
    eng.units["0:1"].conditional.append({"key": "伤害提升", "value": 1.0,
        "when": {"same_element": True}, "by": "1:2", "source": "测试"})
    eng.units["1:2"].conditional.append({"key": "受伤减少", "value": 0.2,
        "when": {"same_element": True}, "by": "0:1", "source": "测试"})
    eng.units["1:2"].element = "23"
    eng.units["0:1"].element = "23"
    _, parts = _strike(eng)
    assert parts["damage_up"] == 1.0
    assert parts["taken_down"] == 0.2
    eng.units["1:2"].element = "24"
    _, parts = _strike(eng)
    assert parts["damage_up"] == parts["taken_down"] == 0.0


def test_element_changes_before_same_element_condition_is_evaluated():
    eng = Engine(make_input([
        make_unit(0, 1, 0, element="22", hp=10 ** 6),
        make_unit(0, 3, 1, element="23", hp=10 ** 6),
        make_unit(1, 2, 0, element="21", hp=10 ** 6)], restraint=_table()), {})
    eng.halt_on_end = False
    eng.begin()
    eng.add_status("0:1", Status("克制变色", "测试究天命"), "测试")
    eng.units["0:1"].conditional.append({"key": "伤害提升", "value": 0.2,
        "when": {"same_element": True}, "by": "0:3", "source": "测试"})
    value, parts = _strike(eng)
    assert parts["attacker_element"] == "23"
    assert parts["damage_up"] == 0.2
    assert value == 900


def test_dynamic_status_is_permanent_and_cannot_be_removed():
    eng = _engine()
    eng.remove_status("0:1", "克制变色", "测试驱散")
    eng.begin_round(1)
    eng.begin_round(2)
    assert eng.statuses.has("0:1", "克制变色")
    _strike(eng)
    assert eng.units["0:1"].element == "23"


@pytest.mark.parametrize("race", RACES)
def test_all_jiu_base_races_attach_one_shared_plugin(race):
    unit = make_unit(0, 1, 0, race_id=99999, base_race_id=race)
    unmodeled = assemble_unit(unit, "1.拥有[未实现词条]；2." + CLAUSE, (), ())
    assert PLUGIN in unit["plugins"]
    assert not any(CLAUSE in c for c in unmodeled["clauses"])
    assert unmodeled["entries"] == ["未实现词条"]


def test_7319_assembly_removes_clause_from_sources_unmodeled_and_plugin_runs():
    unit = make_unit(0, 1, 0, race_id=7319, element="22")
    src = {"dictionary": {"7319": {"legendSkillNo": 927319}},
           "skills": {"927319": {"desc": "1.拥有[未实现词条]；2." + CLAUSE}}}
    sources = {"unmodeled": _assemble(src, [unit], (), ())}
    assert PLUGIN in unit["plugins"]
    assert not any(CLAUSE in c for c in sources["unmodeled"][unit["uid"]]["clauses"])
    plugins = load_dir(str(Path(__file__).resolve().parents[2] / "plugins" / "spirits"))
    eng = Engine(make_input([unit, make_unit(1, 2, 0, element="21")], restraint=_table()), plugins)
    eng.halt_on_end = False
    eng.begin()
    status = eng.statuses.get(unit["uid"], "克制变色")
    assert status is not None and status.duration is None and status.charges is None
    _strike(eng)
    assert eng.units[unit["uid"]].element == "23"


def test_replay_damage_samples_contain_current_elements_each_segment():
    unit = make_unit(0, 1, 0, element="22", race_id=7319)
    assemble_unit(unit, "2." + CLAUSE, (), ())
    assert PLUGIN in unit["plugins"]
    plugins = load_dir(str(Path(__file__).resolve().parents[2] / "plugins" / "spirits"))
    units = [unit, make_unit(1, 2, 0, element="21", hp=10 ** 6),
             make_unit(1, 3, 1, element="22", hp=10 ** 6)]
    report = battle([rec(1, (0, 1), 101, [((1, 2), 750, 999250), ((1, 3), 750, 999250)])])
    result = replay(make_input(units, restraint=_table()), report, plugins)
    parts = [sample["components"] for sample in result["damage_samples"]]
    assert [(p["attacker_element"], p["target_element"], p["restraint"]) for p in parts] == [
        ("23", "21", 1.5), ("21", "22", 1.5)]
