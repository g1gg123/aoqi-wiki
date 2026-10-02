from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def battle(enemy_tags=()):
    me = make_unit(0, 1, 0, race_id=6262, handlers=["handler:6262"], hp=10 ** 7)
    enemy = make_unit(1, 9, 0, hp=10 ** 7, tags=list(enemy_tags))
    eng = Engine(make_input([me, make_unit(0, 2, 1), enemy]), {})
    eng.begin()
    eng.begin_round(1)
    return eng


def souls(eng):
    return eng.resources[0].get("通灵之魂", {"value": 0})["value"]


def test_ultimate_gives_100_vigour_after_settlement_but_normal_does_not():
    eng = battle()
    me = eng.units["0:1"]
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    assert me.vigour == 100
    me.vigour = 0
    eng.execute(me, "normal", me.spec["skills"]["normal"])
    assert me.vigour < 100
    ally = eng.units["0:2"]
    eng.execute(ally, "ultimate", ally.spec["skills"]["ultimate"])
    assert ally.vigour < 100


def test_souls_two_per_action_up_to_three_times_owner_only():
    eng = battle()
    ally = eng.units["0:2"]
    eng.execute(ally, "normal", ally.spec["skills"]["normal"])
    assert souls(eng) == 0
    me = eng.units["0:1"]
    for expected in (2, 4, 6, 6):
        eng.execute(me, "normal", me.spec["skills"]["normal"])
        assert souls(eng) == expected


def test_power_branch_when_first_attacker_is_shield_type():
    eng = battle(["神盾"])
    eng.strike("1:9", "0:1", 0.1, "测试")
    me = eng.units["0:1"]
    assert eng.statuses.has("0:1", "圣王力量") and not eng.statuses.has("0:1", "圣王智慧")
    assert me.flat["受伤减少"] == 0.6
    revive = eng.statuses.get("0:1", "死亡复生")
    assert revive.charges == 1 and revive.params["hp_rate"] == 1.33
    eng.strike("1:9", "0:1", 0.1, "测试")          # 只触发一次
    assert me.flat["受伤减少"] == 0.6


def test_wisdom_branch_on_first_action_and_only_once():
    eng = battle()
    me = eng.units["0:1"]
    eng.execute(me, "normal", me.spec["skills"]["normal"])
    assert eng.statuses.has("0:1", "圣王智慧") and eng.statuses.has("0:1", "不灭隐身")
    assert me.flat["伤害提升"] == 0.4
    eng.strike("1:9", "0:1", 0.1, "测试")          # 已经觉醒过，不再走力量分支
    assert not eng.statuses.has("0:1", "圣王力量") and me.flat["受伤减少"] == 0
    assert any("不灭隐身" in x["message"] for x in eng.unsupported_list)


def test_ally_hit_does_not_awaken():
    eng = battle()
    eng.strike("1:9", "0:2", 0.1, "测试")
    assert not eng.statuses.has("0:1", "圣王智慧") and not eng.statuses.has("0:1", "圣王力量")


def test_bonus_reverted_when_status_expires():
    eng = battle(["神平衡"])
    eng.strike("1:9", "0:1", 0.1, "测试")
    me = eng.units["0:1"]
    eng.end_round()
    assert me.flat["受伤减少"] == 0.6 and eng.statuses.has("0:1", "圣王力量")
    eng.begin_round(2)
    eng.end_round()
    assert me.flat["受伤减少"] == 0 and not eng.statuses.has("0:1", "圣王力量")
