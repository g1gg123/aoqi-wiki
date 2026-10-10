"""常规技能位匹配不能覆盖明确的官方非攻击类别。"""
import pytest

from aoqi_sim.replay import replay
from tests.sim.simbuild import make_input
from tests.sim.test_replay import battle, by_key, good_records, units


@pytest.mark.parametrize("base", ["召唤技", "恢复技", "未知类别"])
def test_non_attack_classification_is_not_checked_as_normal_slot(base):
    data = make_input(units())
    data["units"][0]["skills"]["normal"].update(
        kind_hint=None, skill_class={"skillBaseType": base})
    result = replay(data, battle(good_records()), {})
    check = by_key(result)["skill_choice"]
    assert check["skipped"].get("其他技能") == 1


def test_missing_official_class_keeps_regular_slot_compatibility():
    plain = make_input(units())
    enriched = make_input(units())
    enriched["units"][0]["skills"]["normal"].update(kind_hint=None, skill_class=None)
    expected = by_key(replay(plain, battle(good_records()), {}))["skill_choice"]
    actual = by_key(replay(enriched, battle(good_records()), {}))["skill_choice"]
    assert actual == expected
