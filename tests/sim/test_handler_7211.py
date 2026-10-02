import math

import pytest

from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def battle(hp=1001, resistance=0):
    owner = make_unit(0, 1, 4, hp=hp, race_id=7211, handlers=["handler:7211"])
    owner["panel"]["抵抗之力"] = resistance
    units = [owner] + [make_unit(0, 10 + slot, slot, hp=hp * 2) for slot in range(9) if slot != 4]
    units.append(make_unit(1, 99, 0, hp=10 ** 8))
    eng = Engine(make_input(units), {})
    eng.begin()
    return eng


def act(eng, kind="ultimate", uid="0:1"):
    u = eng.units[uid]
    eng.execute(u, kind, u.spec["skills"][kind], targets=[])


def test_revive_cross_uses_source_base_hp_and_is_consumed_on_death():
    eng = battle()
    act(eng, "normal")
    act(eng, uid="0:10")
    assert not any(eng.statuses.has(u.uid, "死亡复生") for u in eng.units.values())
    act(eng)
    expected = {"0:1", "0:11", "0:13", "0:15", "0:17"}
    assert {uid for uid in eng.units if eng.statuses.has(uid, "死亡复生")} == expected
    for uid in expected:
        s = eng.statuses.get(uid, "死亡复生")
        assert s.params == {"hp_rate": 0.4, "base_hp": 1001}
        assert s.charges == 1
    eng.destroy("1:99", "0:11", 10000, "测试")
    assert eng.units["0:11"].alive and eng.units["0:11"].hp == math.floor(1001 * 0.4)
    assert not eng.statuses.has("0:11", "死亡复生")


def test_dead_ally_branch_heals_six_lowest_absolute_hp_alive_units():
    eng = battle()
    eng.destroy("1:99", "0:10", 10000, "测试")
    alive = sorted((u for u in eng.units.values() if u.team == 0 and u.alive), key=lambda u: u.slot)
    for i, u in enumerate(alive):
        u.hp = 100 + i * 10
    before = {u.uid: u.hp for u in alive}
    act(eng, "normal")
    act(eng, uid="0:11")
    assert {u.uid: u.hp for u in alive} == before
    act(eng)
    for i, u in enumerate(alive):
        assert u.hp == before[u.uid] + (300 if i < 6 else 0)
        assert not eng.statuses.has(u.uid, "死亡复生")
    assert eng.units["0:10"].hp == 0


def test_heal_and_revive_share_six_use_limit():
    eng = battle()
    for _ in range(3):
        act(eng)
    assert eng.statuses.get("0:1", "死亡复生").charges == 3


def test_revive_only_branch_also_stops_at_six_and_heal_caps_at_max():
    eng = battle()
    for _ in range(7):
        act(eng)
    assert eng.statuses.get("0:1", "死亡复生").charges == 6
    assert eng.counter("0:1", "乐蒂超杀效果") == 6
    eng = battle()
    for _ in range(3):                           # 复生分支用掉 3 次
        act(eng)
    eng.destroy("1:99", "0:10", 10000, "测试")    # 0 号格不在同横排或同纵列，没有复生，直接死亡
    eng.units["0:1"].hp = 1000
    act(eng)                                     # 第 4 次：治疗不超过生命上限
    assert eng.units["0:1"].hp == 1001
    for _ in range(2):                           # 第 5、6 次
        eng.units["0:1"].hp = 1
        act(eng)
        assert eng.units["0:1"].hp == 301
    eng.units["0:1"].hp = 1
    act(eng)                                     # 第 7 次不再生效
    assert eng.units["0:1"].hp == 1
    assert eng.counter("0:1", "乐蒂超杀效果") == 6
    assert eng.statuses.get("0:1", "死亡复生").charges == 3


@pytest.mark.parametrize("resistance", [None, 199, 200, 201])
def test_supply_threshold_next_round_and_single_use(resistance):
    eng = battle(hp=2000001, resistance=resistance)
    me = eng.units["0:1"]
    me.hp = 1
    assert eng.statuses.has(me.uid, "生命补给") == (resistance is not None and resistance >= 200)
    eng.begin_round(1)
    assert me.hp == (1000001 if resistance is not None and resistance >= 200 else 1)
    assert not eng.statuses.has(me.uid, "生命补给")
    me.hp = 1
    eng.begin_round(2)
    assert me.hp == 1


def test_supply_caps_at_max_hp_and_does_not_duplicate_entry_plugins():
    eng = battle(resistance=200)
    eng.units["0:1"].hp = 1
    eng.begin_round(1)
    assert eng.units["0:1"].hp == 1001
    assert not eng.statuses.has("0:1", "灵初被动")
    assert not eng.statuses.has("0:1", "免疫气势降低")
    assert len(eng.unsupported_list) == 1
    assert "乐颂灵愿" in eng.unsupported_list[0]["message"]
