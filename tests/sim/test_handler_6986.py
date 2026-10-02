import pytest

from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def battle():
    units = [make_unit(0, 1, 0, hp=1000000, normal=3.33, ultimate=6.66,
                       race_id=6986, handlers=["handler:6986"]),
             make_unit(0, 2, 3, hp=1000000), make_unit(1, 3, 0, hp=1000000)]
    engine = Engine(make_input(units), {})
    engine.begin()
    return engine


def test_ultimate_sequence_and_round_reset():
    engine = battle()
    owner = engine.units["0:1"]
    engine.begin_round(1)
    for number in range(1, 5):
        engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"])
        assert engine.counter(owner.uid, "战意") == 4
        assert engine.peek_extra() == ((owner.uid, "连击") if number >= 3 else (None, None))
        engine.clear_extra()
    engine.begin_round(2)
    engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"])
    assert engine.counter(owner.uid, "战意") == 8
    assert engine.peek_extra() == (None, None)


def test_domain_once_per_unit_per_round_both_sides():
    engine = battle()
    engine.begin_round(1)
    for uid in ("0:1", "0:2", "1:3"):
        for _ in range(2):
            engine.fire("出手后", actor=engine.units[uid])
    assert engine.counter("0:1", "战意") == 3
    engine.fire("出手后")
    engine.end_turn(0)
    engine.fire("出手后", actor=engine.units["0:2"])
    assert engine.counter("0:1", "战意") == 3
    engine.begin_round(2)
    engine.fire("出手后", actor=engine.units["1:3"])
    assert engine.counter("0:1", "战意") == 4


def test_unending_accumulates_only_first_three_rounds():
    engine = battle()
    for number in range(1, 5):
        engine.begin_round(number)
        assert engine.counter("0:1", "战神不息") == min(number, 3)
        assert engine.queue.snapshot()[0].count("0:1") == 1 + min(number, 3)
        engine.end_round()


@pytest.mark.parametrize("kind,expected", [("normal", 150), ("ultimate", 50)])
def test_settled_vigour_after_normal_and_ultimate(kind, expected):
    # 合成单位没有灵初被动：普攻 = 50 基础 + 50 基础气势 + 50 技能；超杀清零后再得 50
    engine = battle()
    owner = engine.units["0:1"]
    engine.begin_round(1)
    engine.execute(owner, kind, owner.spec["skills"][kind])
    assert owner.vigour == expected
    if kind == "normal":
        assert engine.counter(owner.uid, "本大回合超杀次数") == 0
        assert engine.counter(owner.uid, "战意") == 1
        assert engine.peek_extra() == (None, None)
    messages = [item["message"] for item in engine.unsupported_list]
    assert len(messages) == len(set(messages))
    for text in ("暴击蓄力", "决战之敌", "涤世诏令"):
        assert any(text in message for message in messages)


def test_combo_not_stacked_in_continuous_action():
    engine = battle()
    owner = engine.units["0:1"]
    engine.begin_round(1)
    engine.add_counter(owner.uid, "本大回合超杀次数", 2, "测试")
    engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"], extra="连击")
    assert engine.peek_extra() == (None, None)


def test_other_ultimate_does_not_grant_self_special_effects_or_vigour():
    engine = battle()
    engine.begin_round(1)
    owner = engine.units["0:1"]
    before = owner.vigour
    engine.execute(engine.units["0:2"], "ultimate", engine.units["0:2"].spec["skills"]["ultimate"])
    assert engine.counter(owner.uid, "战意") == 1
    assert owner.vigour == before
    assert engine.peek_extra() == (None, None)


def test_lingchu_passive_normal_gets_only_skill_vigour():
    from aoqi_sim.status import Status
    engine = battle()
    owner = engine.units["0:1"]
    engine.add_status(owner.uid, Status("灵初被动", "测试"), "测试")
    engine.begin_round(1)
    engine.execute(owner, "normal", owner.spec["skills"]["normal"])
    assert owner.vigour == 100                   # 灵初被动不加基础气势，只有技能的 50
