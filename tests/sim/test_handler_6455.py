from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def battle(dragon=True):
    me = make_unit(0, 1, 0, race_id=6455, handlers=["handler:6455"], hp=10 ** 7,
                   tags=["龙尊"] if dragon else [])
    eng = Engine(make_input([me, make_unit(0, 2, 1, hp=10 ** 7), make_unit(1, 9, 0, hp=10 ** 7)]), {})
    eng.begin()
    eng.begin_round(1)
    return eng


def test_start_shelter_once_without_dragon_and_thrice_with_dragon():
    eng = battle(False)
    assert eng.units["0:1"].vigour == 50 + 25 and eng.statuses.has("0:2", "免疫")      # 基础气势 50
    eng = battle(True)
    assert eng.statuses.has("0:1", "龙尊权能") and eng.units["0:1"].vigour == 50 + 75


def test_armor_break_three_stacks_per_attack_capped_at_six():
    eng = battle()
    me, enemy = eng.units["0:1"], eng.units["1:9"]
    for expected in (3, 6, 6):
        eng.execute(me, "normal", me.spec["skills"]["normal"])
        assert eng.statuses.stacks("1:9", "崩甲") == expected
        assert abs(enemy.rate["超物防"] + 0.1 * expected) < 1e-9
        assert abs(enemy.rate["超魔防"] + 0.1 * expected) < 1e-9


def test_other_units_attack_does_not_apply_armor_break():
    eng = battle()
    ally = eng.units["0:2"]
    eng.execute(ally, "normal", ally.spec["skills"]["normal"])
    assert not eng.statuses.has("1:9", "崩甲")


def test_ally_hit_gives_owner_25_vigour_enemy_hit_does_not():
    eng = battle(False)
    me = eng.units["0:1"]
    me.vigour = 0
    eng.strike("1:9", "0:2", 0.1, "测试")
    assert me.vigour == 25
    eng.strike("0:1", "1:9", 0.1, "测试")
    assert me.vigour == 25


def test_ultimate_rift_slash_triggers_before_action_and_after_hit_once_each():
    eng = battle()
    me, enemy, ally = eng.units["0:1"], eng.units["1:9"], eng.units["0:2"]
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    assert eng.statuses.has("1:9", "溯时裂空斩")
    hp = enemy.hp
    eng.strike("0:2", "1:9", 0.0, "测试")           # 受到攻击后触发 1 次毁灭伤害
    assert hp - enemy.hp == 400000
    assert eng.statuses.has("1:9", "溯时裂空斩")      # 出手前那次尚未触发
    hp = enemy.hp
    eng.execute(enemy, "normal", enemy.spec["skills"]["normal"], targets=[])   # 出手前触发 1 次
    assert hp - enemy.hp == 400000
    assert not eng.statuses.has("1:9", "溯时裂空斩")
    hp = enemy.hp
    eng.strike("0:2", "1:9", 0.0, "测试")
    assert hp == enemy.hp


def test_ultimate_rift_slash_limited_to_three_times_and_needs_dragon_power():
    eng = battle()
    me = eng.units["0:1"]
    for n in (1, 2, 3, 4):
        eng.remove_status("1:9", "溯时裂空斩", "测试")
        eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
        assert eng.statuses.has("1:9", "溯时裂空斩") == (n <= 3)
    eng = battle(False)
    me = eng.units["0:1"]
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    assert not eng.statuses.has("1:9", "溯时裂空斩")
    eng.execute(me, "normal", me.spec["skills"]["normal"])
    assert not eng.statuses.has("1:9", "溯时裂空斩")


def test_ultimate_releases_shelter_again():
    eng = battle()
    me = eng.units["0:1"]
    eng.remove_status("0:2", "免疫", "测试")
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    assert eng.statuses.has("0:2", "免疫")
