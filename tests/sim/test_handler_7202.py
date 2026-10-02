import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def battle():
    units = [make_unit(0, 1, 0, hp=100000, normal=1, ultimate=1,
                       race_id=7202, handlers=["handler:7202"]),
             make_unit(0, 2, 3, hp=100000), make_unit(1, 3, 0, hp=100000)]
    resources = {"0": {"通灵之魂": {"value": 0, "max": 14}},
                 "1": {"通灵之魂": {"value": 5, "max": 14}}}
    engine = Engine(make_input(units, resources=resources), {})
    engine.halt_on_end = False
    engine.begin()
    return engine


@pytest.mark.parametrize("kind", ["normal", "ultimate"])
def test_owner_action_reduces_enemy_soul_and_clamps(kind):
    engine = battle()
    owner = engine.units["0:1"]
    for expected in (3, 1, 0, 0):
        engine.execute(owner, kind, owner.spec["skills"][kind])
        assert engine.resources[1]["通灵之魂"]["value"] == expected
    assert engine.resources[0]["通灵之魂"]["value"] == 0


def test_other_actions_do_not_reduce_soul():
    engine = battle()
    for uid in ("0:2", "1:3"):
        engine.fire("出手后", actor=engine.units[uid])
    engine.fire("出手后")
    assert engine.resources[1]["通灵之魂"]["value"] == 5


def test_first_ally_death_collects_two_souls_once_and_honors_cap():
    engine = battle()
    ally = engine.units["0:2"]
    engine.resources[0]["通灵之魂"]["value"] = 13
    engine.destroy("1:3", ally.uid, 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 14
    engine.resources[0]["通灵之魂"]["value"] = 0
    ally.alive, ally.hp = True, 100000
    engine.destroy("1:3", ally.uid, 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 0
    engine.destroy("0:1", "1:3", 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 0
    engine.destroy("0:2", "0:1", 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 2


def test_unsupported_psychics_not_approximated_by_third_turn_shield():
    engine = battle()
    for _ in range(6):
        engine.end_turn(0)
    assert engine.units["0:1"].shield == 0
    assert engine.peek_extra() == (None, None)
    messages = [item["message"] for item in engine.unsupported_list]
    assert len(messages) == len(set(messages))
    for text in ("通灵形态", "神速", "连携", "灵力迷惑", "超杀封印"):
        assert any(text in message for message in messages)


def test_revive_does_not_collect_soul_and_first_deaths_each_add_two():
    engine = battle()
    engine.add_status("0:2", Status("死亡复生", "测试", charges=1,
                                    params={"hp_rate": 0.5}), "测试")
    engine.destroy("1:3", "0:2", 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 0
    engine.destroy("1:3", "0:2", 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 2
    engine.destroy("1:3", "0:1", 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 4
