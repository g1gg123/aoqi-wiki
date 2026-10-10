"""第四点审查回归：常规技能位分类边界与非法编号归属。"""
import pytest

from aoqi_client.protocol import skill_ownership
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.inputs import skill_entry
from tests.sim.simbuild import make_unit


@pytest.mark.parametrize("slot", ["normal", "ultimate"])
@pytest.mark.parametrize("base", ["召唤技", "恢复技", "未知类别"])
def test_non_attack_classification_in_regular_slot_does_not_create_attack_plugin(slot, base):
    src = {"skills": {"806471": {"desc": "出手后，获得[连击]"}},
           "skill_class": {"806471": {"skillBaseType": base}}}
    unit = make_unit(0, 1, 0)
    unit["skills"][slot] = skill_entry(src, 806471)
    result = assemble_unit(unit, "", set(), ())
    assert unit["plugins"] == []
    assert len(result["clauses"]) == 1
    assert "出手后，获得[连击]" in result["clauses"][0]
    assert base in result["clauses"][0]
    assert "不按普攻/超杀翻译" in result["clauses"][0]


@pytest.mark.parametrize("location", ["normal", "ultimate", "skill_book"])
def test_legacy_entries_without_classification_keep_clause_translation(location):
    unit = make_unit(0, 1, 0)
    entry = {"id": 806471, "clauses": ["出手后，获得[连击]"]}
    if location == "skill_book":
        unit[location] = {"806471": entry}
    else:
        unit["skills"][location] = entry
    result = assemble_unit(unit, "", set(), ())
    assert result["clauses"] == []
    triggers = unit["plugins"][0]["plugin"]["triggers"]
    if location == "skill_book":
        assert triggers[0]["if"]["skill.id"] == 806471
    else:
        assert triggers[0]["if"]["skill.kind"] == location
    assert triggers[0]["do"] == [{"effect": "额外出手", "kind": "连击"}]


@pytest.mark.parametrize("slot", ["normal", "ultimate"])
def test_missing_official_table_keeps_legacy_regular_slot_translation(slot):
    unit = make_unit(0, 1, 0)
    unit["skills"][slot] = skill_entry(
        {"skills": {"806471": {"desc": "出手后，获得[连击]"}}}, 806471)
    result = assemble_unit(unit, "", set(), ())
    assert result["clauses"] == []
    assert unit["plugins"][0]["plugin"]["triggers"][0]["if"]["skill.kind"] == slot


@pytest.mark.parametrize("sid", [-1, "-1", 0, True, 107580.0, "坏编号"])
def test_invalid_skill_id_cannot_become_owned_from_dictionary_or_explicit_associations(sid):
    dictionary = {"7580": {"raceId": 7580, "norSkillNo": str(sid)}}
    for associations in (None, [{"race_id": 7580, "field": "norSkillNo"}]):
        result = skill_ownership(sid, dictionary=dictionary, associations=associations)
        assert result["legal_id"] is False
        assert result["owned"] is False
        assert result["candidate_race_id"] is None
        assert "不是合法正整数" in result["note"]


@pytest.mark.parametrize("kwargs", [
    {"dictionary": {"7580": {"raceId": 7580, "norSkillNo": "107580"}}},
    {"dictionary": {"807580": {"raceId": 807580}}, "existing": 807580},
    {"config_source": "配置来源"},
])
def test_legal_id_is_true_for_all_authoritative_ownership_paths(kwargs):
    result = skill_ownership(107580, **kwargs)
    assert result["legal_id"] is True
    if "existing" in kwargs:
        assert result["candidate_race_id"] == 807580
        assert result["source"] == "既有来源"
