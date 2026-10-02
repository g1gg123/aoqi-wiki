import pytest

from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def battle():
    owner = make_unit(0, 1, 0, hp=1001, normal=2, ultimate=4,
                      race_id=7548, handlers=["handler:7548"])
    engine = Engine(make_input([owner, make_unit(1, 2, 0, hp=100000)]), {})
    engine.halt_on_end = False
    engine.begin()
    return engine


def test_initial_revive_uses_base_hp_once():
    engine = battle()
    owner = engine.units["0:1"]
    owner.max_hp = 2000
    engine.destroy("1:2", owner.uid, 5000, "测试")
    assert owner.alive and owner.hp == 500
    assert not engine.statuses.has(owner.uid, "死亡复生")
    engine.destroy("1:2", owner.uid, 5000, "测试")
    assert not owner.alive


def test_ultimate_revives_have_three_grant_limit_and_double_combo():
    engine = battle()
    owner = engine.units["0:1"]
    for number in range(1, 5):
        engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"])
        assert engine.statuses.get(owner.uid, "死亡复生").charges == 1 + min(number, 3)
        assert engine.take_extra() == (owner.uid, "二段连击")
        assert engine.take_extra() == (owner.uid, "二段连击")
        assert engine.peek_extra() == (None, None)
        engine.clear_extra()
    for _ in range(4):
        engine.destroy("1:2", owner.uid, 5000, "测试")
        assert owner.alive and owner.hp == 500
    engine.destroy("1:2", owner.uid, 5000, "测试")
    assert not owner.alive


@pytest.mark.parametrize("kind,actor_uid", [("normal", "0:1"), ("ultimate", "1:2")])
def test_other_actions_do_not_grant_revive_or_combo(kind, actor_uid):
    engine = battle()
    engine.current_kind = kind
    engine.fire("出手后", actor=engine.units[actor_uid])
    assert engine.statuses.get("0:1", "死亡复生").charges == 1
    assert engine.peek_extra() == (None, None)


def test_double_combo_does_not_stack_in_extra_actions():
    engine = battle()
    owner = engine.units["0:1"]
    engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"], extra="二段连击")
    assert engine.peek_extra() == (None, None)
    messages = [item["message"] for item in engine.unsupported_list]
    assert len(messages) == len(set(messages))
    for text in ("隐身", "极限战斗力", "吸收", "100%"):
        assert any(text in message for message in messages)


def test_dead_owner_and_empty_actor_do_not_gain_revives():
    engine = battle()
    owner = engine.units["0:1"]
    engine.current_kind = "ultimate"
    engine.fire("出手后")
    assert engine.counter(owner.uid, "超杀复生授予") == 0
    engine.destroy("1:2", owner.uid, 5000, "测试")
    engine.destroy("1:2", owner.uid, 5000, "测试")
    engine.fire("出手后", actor=owner)
    assert not engine.statuses.has(owner.uid, "死亡复生")
    assert engine.peek_extra() == (None, None)
