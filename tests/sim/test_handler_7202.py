import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


# 通灵技 807202 原文：通灵部分由通用通灵管理器负责（aoqi_sim/psychic_runtime.py），本文件的用例原本测的是
# 处理器内的实现，现在改由装配出的 psychic 规则驱动，用来证明通用实现与原处理器行为一致
PSYCHIC_807202 = (
    "每3个己阵完整回合结束后，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%基础生命值上限的灵盾值"
    "（若自身死亡，则改为恢复20%基础生命值上限的生命值），然后立刻出手1次；\n可收集14点通灵之魂，通灵之魂收集方式：\n"
    "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
    "2.己阵精灵完整回合结束后，若有任意1位神速职业精灵在完整回合内出手，则获得2点通灵之魂"
    "（若有2位及以上神速职业精灵在完整回合内出手，则强化至获得6点通灵之魂）")
FORM_7203 = {"race_id": 7203,
             "normal": {"id": 107203, "multiplier": 1.5, "count": 1, "clauses": []},
             "ultimate": {"id": 207203, "multiplier": 1.5, "count": 1, "clauses": []}}


def battle():
    spec, unmodeled = parse_psychic(PSYCHIC_807202)
    assert spec is not None and unmodeled == []
    units = [make_unit(0, 1, 0, hp=100000, normal=1, ultimate=1,
                       race_id=7202, handlers=["handler:7202"],
                       psychic={"skill_id": 807202, "spec": spec, "form": FORM_7203}),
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


def test_first_ally_death_collects_two_souls_once_without_cap():
    engine = battle()
    ally = engine.units["0:2"]
    engine.resources[0]["通灵之魂"]["value"] = 13
    engine.destroy("1:3", ally.uid, 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 15
    engine.resources[0]["通灵之魂"]["value"] = 0
    ally.alive, ally.hp = True, 100000
    engine.destroy("1:3", ally.uid, 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 0
    engine.destroy("0:1", "1:3", 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 0
    engine.destroy("0:2", "0:1", 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 2


def test_no_psychic_without_started_turn_and_unsupported_once_at_thresholds():
    engine = battle()
    for _ in range(6):
        engine.end_turn(0)
    assert engine.units["0:1"].shield == 0
    assert engine.peek_extra() == (None, None)
    assert engine.unsupported_list == []
    for turn in (3, 6):
        engine.queue.turns[0] = turn
        engine.resources[0]["通灵之魂"]["value"] = 21
        engine.end_turn(0)
    messages = [item["message"] for item in engine.unsupported_list]
    assert len(messages) == len(set(messages))
    assert len(messages) == 3
    for text in ("灵力迷惑", "超杀封印", "抵抗之力"):
        assert any(text in message for message in messages)


@pytest.mark.parametrize("jobs, actors, expected", [
    ((None, "19,29-23"), ["0:1", "0:2"], 0),
    (("38-31", None), ["0:1", "0:1"], 2),
    ((21, "38-31"), ["0:1", "0:2", "0:1"], 6)])
def test_speed_actor_collection_counts_distinct_units(jobs, actors, expected):
    engine = battle()
    for uid, job in zip(("0:1", "0:2"), jobs):
        engine.units[uid].spec["job"] = job
    engine.queue.turns[0] = 1
    for uid in actors:
        owner = engine.units[uid]
        engine.execute(owner, "normal", owner.spec["skills"]["normal"])
    engine.end_turn(0)
    assert engine.resources[0]["通灵之魂"]["value"] == expected


@pytest.mark.parametrize("turn, side, triggered", [(0, 0, False), (1, 0, False),
    (2, 0, False), (3, 0, True), (6, 0, True), (3, 1, False)])
def test_psychic_only_at_own_positive_multiple_of_three(turn, side, triggered):
    engine = battle()
    engine.queue.turns[0] = turn
    engine.resources[0]["通灵之魂"]["value"] = 21
    engine.end_turn(side)
    assert engine.queue.immediate == ([(0, "0:1")] if triggered else [])
    assert engine.resources[0]["通灵之魂"]["value"] == (0 if triggered else 21)


def test_psychic_shield_cleanse_and_permanent_skills_only_changed_once():
    engine = battle()
    owner = engine.units["0:1"]
    owner.hp = 100
    for name in ("无法回血", "疗愈衰减"):
        engine.add_status(owner.uid, Status(name, "测试"), "测试")
    for turn in (3, 6):
        engine.queue.turns[0] = turn
        engine.end_turn(0)
    assert owner.hp == 100 and owner.shield == 60000
    assert not any(engine.statuses.has(owner.uid, name) for name in ("无法回血", "疗愈衰减"))
    assert owner.spec["skills"]["normal"] == {
        "id": 107203, "multiplier": 1.5, "count": 1, "clauses": []}
    assert owner.spec["skills"]["ultimate"]["id"] == 207203
    assert len([event for event in engine.log if event["type"] == "换技能"]) == 2
    assert engine.counter(owner.uid, "通灵次数") == 2


def test_dead_owner_collects_ally_death_then_revives_without_regular_requeue():
    engine = battle()
    engine.begin_round(1)
    engine.destroy("1:3", "0:1", 1000000, "测试")
    engine.destroy("1:3", "0:2", 1000000, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 4
    engine.queue.turns[0] = 3
    engine.end_turn(0)
    owner = engine.units["0:1"]
    assert owner.alive and owner.hp == 20000 and owner.shield == 0 and owner.died_once
    assert engine.queue.queues[0] == []
    assert engine.queue.take_turn() == (0, owner.uid)
    assert engine.queue.turns[0] == 4
    assert engine.execute(owner, "normal", owner.spec["skills"]["normal"]) == [750]


@pytest.mark.parametrize("value, expected", [(0, False), (3, False), (4, True), (21, True)])
def test_psychic_action_grants_one_link_only_when_consuming_four(value, expected):
    engine = battle()
    engine.queue.turns[0] = 3
    engine.resources[0]["通灵之魂"]["value"] = value
    engine.end_turn(0)
    assert engine.queue.take_turn() == (0, "0:1")
    owner = engine.units["0:1"]
    engine.execute(owner, "normal", owner.spec["skills"]["normal"])
    assert engine.counter(owner.uid, "待通灵连携") == 0
    assert engine.peek_extra() == ((owner.uid, "连携") if expected else (None, None))
    if expected:
        uid, extra = engine.take_extra()
        engine.execute(owner, "normal", owner.spec["skills"]["normal"], extra=extra)
        assert engine.peek_extra() == (None, None)


def test_speed_collection_precedes_consumption_at_same_turn_end():
    engine = battle()
    engine.queue.turns[0] = 3
    for uid in ("0:1", "0:2"):
        owner = engine.units[uid]
        owner.spec["job"] = 21
        engine.execute(owner, "normal", owner.spec["skills"]["normal"])
    engine.end_turn(0)
    events = [event for event in engine.log if event["type"] == "阵营资源" and event["team"] == 0]
    assert [(event["before"], event["after"]) for event in events] == [(0, 6), (6, 0)]
    assert engine.counter("0:1", "待通灵连携") == 1


@pytest.mark.parametrize("value, expected", [(7, 0), (8, 1), (11, 1), (12, 3)])
def test_unsupported_effects_only_at_consumption_thresholds(value, expected):
    engine = battle()
    engine.queue.turns[0] = 3
    engine.resources[0]["通灵之魂"]["value"] = value
    engine.end_turn(0)
    assert len(engine.unsupported_list) == expected


def test_enemy_turn_end_does_not_collect_own_speed_actors():
    engine = battle()
    owner = engine.units["0:1"]
    owner.spec["job"] = 31
    engine.execute(owner, "normal", owner.spec["skills"]["normal"])
    engine.end_turn(1)
    assert engine.resources[0]["通灵之魂"]["value"] == 0
    assert engine.turn_actors[0] == [owner.uid]
    engine.end_turn(0)
    assert engine.resources[0]["通灵之魂"]["value"] == 2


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
