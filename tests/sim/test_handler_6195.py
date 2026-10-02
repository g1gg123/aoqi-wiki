import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def battle(shield=0, hp=2000000):
    me = make_unit(0, 1, 0, race_id=6195, handlers=["handler:6195"], hp=hp,
                   initial={"max_hp": hp, "hp": hp, "vigour": 0, "shield": shield})
    eng = Engine(make_input([me, make_unit(0, 2, 1, hp=10 ** 7),
                             make_unit(1, 3, 0, hp=10 ** 7)]), {})
    eng.begin()
    eng.halt_on_end = False
    return eng


def test_round_vigour_three_rounds_and_defense():
    eng = battle()
    me = eng.units["0:1"]
    for n in range(1, 5):
        before = me.vigour
        eng.begin_round(n)
        assert me.vigour - before == (100 if n <= 3 else 0)
    assert me.flat["受伤减少"] == 0.6
    assert eng.add_status(me.uid, Status("测试", "测试", tags=("负面", "初级")), "测试") == "immune"
    assert eng.add_status(me.uid, Status("高级测试", "测试", tags=("负面", "高级")), "测试") == "added"
    assert eng.units["0:2"].vigour == 50


@pytest.mark.parametrize("shield,hits", [(0, 1), (300000, 1), (600001, 3), (2000000, 4)])
def test_ultimate_self_destruction_stop_and_four_hit_cap(shield, hits):
    eng = battle(shield)
    me = eng.units["0:1"]
    eng.execute(me, "normal", me.spec["skills"]["normal"])
    other = eng.units["0:2"]
    eng.execute(other, "ultimate", other.spec["skills"]["ultimate"], targets=[])
    assert me.shield == shield
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    damage = [e for e in eng.log if e["type"] == "伤害" and e["target"] == me.uid]
    assert len(damage) == hits
    assert all(e["value"] == 300000 and e["damage_type"] == "毁灭" for e in damage)
    assert me.shield == max(0, shield - 300000 * hits)
    assert me.hp == me.max_hp - max(0, 300000 * hits - shield)


def test_self_death_stops_repetition_and_reports_missing_mechanisms():
    eng = battle(0, hp=1)
    me = eng.units["0:1"]
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    assert not me.alive
    assert len([e for e in eng.log if e["type"] == "伤害" and e["target"] == me.uid]) == 1
    messages = [e["message"] for e in eng.unsupported_list]
    assert len(messages) == len(set(messages))
    assert any("献祭" in m for m in messages)
