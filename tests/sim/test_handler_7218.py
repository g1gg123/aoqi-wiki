from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def battle():
    units = [make_unit(0, 1, 0, hp=10000, race_id=7218, handlers=["handler:7218"]),
             make_unit(0, 2, 1, hp=10000), make_unit(1, 9, 0, hp=10 ** 7)]
    eng = Engine(make_input(units, resources={"0": {"通灵之魂": {"value": 0}},
                                            "1": {"通灵之魂": {"value": 9}}},
                            rules={"restraint": "off"}), {})
    eng.begin()
    return eng


def test_positive_damage_reduces_enemy_soul_at_most_three_times_across_rounds():
    eng = battle()
    for n, expected in enumerate((7, 5, 3, 3), 1):
        eng.begin_round(n)
        eng.strike("1:9", "0:1", 0.1, "测试")
        assert eng.resources[1]["通灵之魂"]["value"] == expected
    assert eng.counter("0:1", "卡雅受伤降魂") == 3
    assert eng.resources[0]["通灵之魂"]["value"] == 0


def test_other_target_and_zero_damage_do_not_consume_limit():
    eng = battle()
    eng.strike("1:9", "0:2", 0.1, "测试")
    eng.strike("1:9", "0:1", 0, "测试", applied_value=0)
    eng.add_status("0:1", Status("免疫", "测试", duration={"unit": "受击", "left": 1}), "测试")
    eng.strike("1:9", "0:1", 0.1, "测试")
    assert eng.resources[1]["通灵之魂"]["value"] == 9
    assert eng.counter("0:1", "卡雅受伤降魂") == 0
    eng.strike("1:9", "0:1", 0.1, "测试")
    assert eng.resources[1]["通灵之魂"]["value"] == 7


def test_shield_only_damage_and_lethal_hit_trigger_and_soul_clamps():
    eng = battle()
    eng.add_shield("0:1", 100, "测试")
    eng.strike("1:9", "0:1", 0.1, "测试")
    assert eng.units["0:1"].hp == 10000
    assert eng.resources[1]["通灵之魂"]["value"] == 7
    eng.change_resource(1, "通灵之魂", -6, "测试")
    eng.strike("1:9", "0:1", 1000, "测试")
    assert not eng.units["0:1"].alive
    assert eng.resources[1]["通灵之魂"]["value"] == 0
    assert eng.counter("0:1", "卡雅受伤降魂") == 2


def test_revive_to_higher_hp_still_counts_as_damage():
    eng = battle()
    eng.units["0:1"].hp = 1
    eng.add_status("0:1", Status("死亡复生", "测试", charges=1,
                                 params={"hp_rate": 0.4, "base_hp": 10000}), "测试")
    eng.strike("1:9", "0:1", 0.1, "测试")
    assert eng.units["0:1"].hp == 4000
    assert eng.resources[1]["通灵之魂"]["value"] == 7


def test_missing_capabilities_reported_once_and_no_fake_seed_or_absorption():
    eng = battle()
    messages = [x["message"] for x in eng.unsupported_list]
    assert len(messages) == len(set(messages)) == 4
    for word in ("神速", "极限战斗力", "圣庭之种", "非直接伤害"):
        assert any(word in message for message in messages)
    assert not any("吸收敌阵2点通灵之魂" in message for message in messages)
    me = eng.units["0:1"]
    for _ in range(4):
        eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    assert len(eng.unsupported_list) == 4
    assert eng.resources[0]["通灵之魂"]["value"] == 0
    assert eng.resources[1]["通灵之魂"]["value"] == 9
    assert not eng.statuses.has(me.uid, "圣庭之种")
    assert not eng.statuses.has(me.uid, "灵初被动")


def test_hero_attributes_use_existing_heroes_input_without_duplicate_bonus():
    hero = {"skill_id": 307217, "stats": 50000, "hp": 50000,
            "damage_up": 0.25, "damage_taken_down": 0.2}
    owner = make_unit(0, 1, 0, race_id=7218, handlers=["handler:7218"])
    ally = make_unit(0, 2, 1)
    eng = Engine(make_input([owner, ally, make_unit(1, 9, 0)], heroes={"0": hero, "1": None}), {})
    eng.begin()
    for uid in ("0:1", "0:2"):
        u = eng.units[uid]
        assert u.hp == u.max_hp == 51000
        assert u.stat("超物攻") == 50600
        assert u.stat("超魔攻") == u.stat("超物防") == u.stat("超魔防") == 50100
        assert u.hero_up == 0.25 and u.hero_down == 0.2
        assert u.flat["伤害提升"] == u.flat["受伤减少"] == 0
    assert eng.units["1:9"].max_hp == 1000
