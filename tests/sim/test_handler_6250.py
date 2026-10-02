import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def battle(souls=0, ally_hp=10 ** 7):
    me = make_unit(0, 1, 0, race_id=6250, handlers=["handler:6250"], hp=10 ** 7)
    units = [me, make_unit(0, 2, 1, hp=ally_hp), make_unit(1, 9, 0, hp=10 ** 7)]
    eng = Engine(make_input(units, resources={"0": {"通灵之魂": {"value": souls}}, "1": {}}), {})
    eng.begin()
    eng.begin_round(1)
    return eng


def souls(eng):
    return eng.resources[0].get("通灵之魂", {"value": 0})["value"]


def test_start_damage_reduction_and_tide():
    eng = battle()
    assert eng.units["0:1"].flat["受伤减少"] == 0.6
    assert eng.statuses.get("0:1", "潮汐之力").charges == 1
    assert eng.units["0:2"].flat["受伤减少"] == 0


def test_tide_transforms_first_attacked_ally_once_and_gives_souls():
    eng = battle()
    eng.strike("1:9", "0:2", 0.1, "测试")
    assert eng.statuses.has("0:2", "变身") and eng.units["0:2"].shield > 799000
    assert not eng.statuses.has("0:1", "潮汐之力")
    assert souls(eng) == 4                       # 变身 +3，处于变身状态受击后 +1
    eng.strike("1:9", "0:1", 0.1, "测试")
    assert not eng.statuses.has("0:1", "变身") and souls(eng) == 4
    eng.execute(eng.units["0:2"], "normal", eng.units["0:2"].spec["skills"]["normal"])
    assert not eng.statuses.has("0:2", "变身")   # 下次出手前解除


def test_enemy_attacked_does_not_trigger_tide():
    eng = battle()
    eng.strike("0:1", "1:9", 0.1, "测试")
    assert eng.statuses.has("0:1", "潮汐之力") and souls(eng) == 0


def test_first_death_gives_two_souls_only_once_and_only_for_allies():
    eng = battle(ally_hp=1)
    eng.consume_status("0:1", "潮汐之力", "测试")
    eng.strike("1:9", "0:2", 1.0, "测试")
    assert not eng.units["0:2"].alive and souls(eng) == 2
    eng.strike("0:1", "1:9", 1.0, "测试")
    assert souls(eng) == 2


def test_transformed_ally_full_action_gives_two_souls():
    eng = battle()
    ally = eng.units["0:2"]
    eng.execute(ally, "normal", ally.spec["skills"]["normal"])
    assert souls(eng) == 0
    eng.add_status("0:2", Status("变身", "测试", tags=("正面",)), "测试")
    eng.execute(ally, "normal", ally.spec["skills"]["normal"])
    assert souls(eng) == 2


def test_ten_souls_trigger_psychic():
    eng = battle(souls=8, ally_hp=1)
    me = eng.units["0:1"]
    me.hp = 100
    eng.add_status("0:1", Status("无法回血", "测试", tags=("负面",)), "测试")
    eng.consume_status("0:1", "潮汐之力", "测试")
    eng.strike("1:9", "0:2", 1.0, "测试")        # 首次死亡 +2，集齐 10 点
    assert souls(eng) == 10 and me.hp == 100 and eng.queue.immediate == []
    eng.end_turn(0)
    assert souls(eng) == 0 and me.hp == me.max_hp
    assert not eng.statuses.has("0:1", "无法回血")
    assert eng.statuses.get("0:1", "潮汐之力").charges == 1
    assert eng.queue.immediate == [(0, "0:1")]


def test_nine_souls_do_not_trigger_psychic():
    eng = battle(souls=7, ally_hp=1)
    eng.consume_status("0:1", "潮汐之力", "测试")
    eng.strike("1:9", "0:2", 1.0, "测试")
    eng.end_turn(0)
    assert souls(eng) == 9 and eng.queue.immediate == []


@pytest.mark.parametrize("side", [0, 1])
def test_either_side_turn_end_consumes_all_and_changes_skills_once(side):
    eng = battle(souls=14)
    assert souls(eng) == 14 and eng.queue.immediate == []
    before = eng.queue.snapshot()
    eng.end_turn(side)
    assert souls(eng) == 0 and eng.queue.immediate == [(0, "0:1")]
    assert eng.queue.snapshot() == before
    owner = eng.units["0:1"]
    for kind, skill_id in (("normal", 106251), ("ultimate", 206251)):
        assert owner.spec["skills"][kind] == {
            "id": skill_id, "multiplier": 1.0, "count": 1, "clauses": []}
    eng.resources[0]["通灵之魂"]["value"] = 14
    eng.end_turn(side)
    assert souls(eng) == 0 and len(eng.queue.immediate) == 2
    assert len([event for event in eng.log if event["type"] == "换技能"]) == 2
    for effect in ("复生", "双攻", "连携"):
        assert any(effect in item["message"] for item in eng.unsupported_list)


def test_other_timings_collect_souls_without_triggering_psychic():
    eng = battle(souls=10)
    eng.fire("大回合开始")
    eng.strike("1:9", "0:2", 0.1, "测试")
    assert souls(eng) == 14 and eng.queue.immediate == []
    eng.remove_status("0:2", "变身", "测试")
    eng.add_status("0:2", Status("变身", "测试"), "测试")
    owner = eng.units["0:2"]
    eng.execute(owner, "normal", owner.spec["skills"]["normal"])
    assert souls(eng) == 16 and eng.queue.immediate == []
    eng.end_turn(1)
    assert souls(eng) == 0 and eng.queue.immediate == [(0, "0:1")]


def test_dead_landes_does_not_trigger_psychic():
    eng = battle(souls=14)
    eng.destroy("1:9", "0:1", 10 ** 9, "测试")
    before = souls(eng)
    eng.end_turn(1)
    assert souls(eng) == before and eng.queue.immediate == []
