"""处理器 race5990（虚构之神·奈非利塔）的合成测试。"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def battle(power=False):
    me = make_unit(0, 1, 3, race_id=5990, handlers=["handler:5990"],
                   hp=1003, tags=["龙尊"] if power else [])
    eng = Engine(make_input([me, make_unit(0, 2, 0, hp=1003),
                             make_unit(0, 3, 1, hp=1003),
                             make_unit(1, 4, 0, hp=10 ** 7)]), {})
    eng.begin()
    return eng


def test_defense_and_status_immunity():
    eng = battle()
    assert eng.units["0:1"].flat["受伤减少"] == 0.6
    for tags in (("初级", "负面"), ("控制",)):
        assert eng.add_status("0:1", Status("负面测试", "测试", tags=tags), "测试") == "immune"
    assert eng.add_status("0:1", Status("高级测试", "测试", tags=("高级", "负面")), "测试") == "added"
    before = eng.units["0:1"].vigour
    eng.change_vigour("0:1", -100, "测试")
    assert eng.units["0:1"].vigour == before
    assert eng.units["0:2"].flat["受伤减少"] == 0


@pytest.mark.parametrize("power", [False, True])
def test_first_in_each_row_shield_requires_power_and_survival(power):
    eng = battle(power)
    front = eng.units["0:2"]
    eng.strike("1:4", front.uid, 0, "测试", applied_value=1)
    assert front.shield == (250 if power else 0)
    assert not eng.statuses.has("0:1", "虚构神力")
    eng.strike("1:4", "0:1", 0, "测试", applied_value=1)
    assert eng.units["0:1"].shield == 0
    eng.strike("1:4", "0:3", 0, "测试", applied_value=2000)
    assert eng.units["0:3"].shield == 0


def test_unsupported_is_reported_once_at_start():
    eng = battle()
    messages = [x["message"] for x in eng.unsupported_list]
    assert len(messages) == len(set(messages))
    assert any("生命上限" in x for x in messages)
    count = len(messages)
    eng.begin_round(1)
    eng.end_round()
    assert len(eng.unsupported_list) == count


def _battle(has_panel):
    owner = make_unit(0, 1, 0, hp=4000000, race_id=5990, handlers=["handler:5990"])
    owner["initial"] = {"max_hp": 4050000, "hp": 4050000, "vigour": 0}
    if not has_panel:
        owner["panel"] = None
    enemy = make_unit(1, 2, 0, hp=10000000)
    eng = Engine(make_input([owner, enemy]), {})
    eng.halt_on_end = False
    eng.begin()
    target = eng.units["0:1"]
    eng.add_status(target.uid, Status("虚构神力", "测试", params={"owner": target.uid}), "测试")
    eng.fire("受击后", actor=eng.units["1:2"], target=target)
    return target


def test_virtual_power_shield_uses_panel_life():
    target = _battle(has_panel=True)

    assert target.shield == 1000000       # floor(4,000,000 × 25%)


def test_virtual_power_shield_falls_back_to_opening_max_hp_without_panel():
    target = _battle(has_panel=False)

    assert target.shield == 1012500       # floor(4,050,000 × 25%)
