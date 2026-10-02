from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def battle(contract=True):
    me = make_unit(0, 1, 0, race_id=6258, handlers=["handler:6258"], hp=10 ** 7)
    units = [me, make_unit(0, 2, 1, hp=10 ** 7), make_unit(1, 9, 0, hp=10 ** 7)]
    if contract:
        units.append(make_unit(0, 3, 0, hp=10 ** 7, relation={"kind": "契约", "owner": "0:1"}))
    eng = Engine(make_input(units), {})
    eng.begin()
    eng.begin_round(1)
    return eng


def test_start_shield_and_tide_charge():
    eng = battle()
    assert eng.units["0:1"].shield == 800000
    assert eng.statuses.get("0:1", "潮汐之力").charges == 1
    assert any("召唤" in x["message"] for x in eng.unsupported_list)


def test_ultimate_shields_self_and_contract_three_times():
    eng = battle()
    me = eng.units["0:1"]
    base = me.shield
    for n in (1, 2, 3, 4):
        eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
        gain = min(n, 3) * 400000
        assert me.shield == base + gain
        assert eng.units["0:3"].shield == gain
    assert eng.units["0:2"].shield == 0


def test_normal_and_other_units_do_not_trigger_ultimate_shield():
    eng = battle()
    me, ally = eng.units["0:1"], eng.units["0:2"]
    eng.execute(me, "normal", me.spec["skills"]["normal"])
    eng.execute(ally, "ultimate", ally.spec["skills"]["ultimate"])
    assert me.shield == 800000 and eng.units["0:3"].shield == 0


def test_tide_triggers_once_and_releases_before_next_action():
    eng = battle(False)
    eng.strike("1:9", "0:2", 0.1, "测试")
    ally = eng.units["0:2"]
    assert 799000 < ally.shield < 800000 and ally.hp == 10 ** 7     # 灵盾吸收了本次攻击
    assert eng.statuses.has("0:2", "变身")
    assert not eng.statuses.has("0:1", "潮汐之力")
    shield = eng.units["0:1"].shield
    eng.strike("1:9", "0:1", 0.1, "测试")          # 已无潮汐之力
    assert eng.units["0:1"].shield < shield and not eng.statuses.has("0:1", "变身")
    eng.execute(ally, "normal", ally.spec["skills"]["normal"])
    assert not eng.statuses.has("0:2", "变身")


def test_tide_not_for_enemy_attacked():
    eng = battle(False)
    eng.strike("0:1", "1:9", 0.1, "测试")
    assert eng.units["1:9"].shield == 0 and eng.statuses.has("0:1", "潮汐之力")
