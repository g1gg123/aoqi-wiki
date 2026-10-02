from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def battle():
    eng = Engine(make_input([make_unit(0, 1, 0, race_id=6001, handlers=["handler:6001"], hp=10 ** 7),
                             make_unit(0, 2, 1, hp=1000), make_unit(1, 3, 0, hp=10 ** 7)]), {})
    eng.begin()
    eng.begin_round(1)
    eng.halt_on_end = False
    return eng


def test_refill_after_settlement_and_combo_does_not_stack():
    eng = battle()
    me, other = eng.units["0:1"], eng.units["1:3"]
    eng.execute(other, "normal", other.spec["skills"]["normal"], targets=[])
    assert eng.pending_extra == [] and me.vigour == 50
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"], targets=[])
    assert me.vigour == 100 and eng.pending_extra == [(me.uid, "连击")]
    uid, kind = eng.take_extra()
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"], targets=[], extra=kind)
    assert eng.pending_extra == [] and me.vigour == 100
    eng.execute(me, "normal", me.spec["skills"]["normal"], targets=[])
    assert me.vigour == 100 and eng.pending_extra == [(me.uid, "连击")]


def test_first_completed_action_souls_only_once_and_at_turn_end():
    eng = battle()
    ally = eng.units["0:2"]
    eng.execute(ally, "normal", ally.spec["skills"]["normal"], targets=[])
    assert eng.resources[0].get("通灵之魂", {}).get("value", 0) == 0
    eng.end_turn(1)
    assert eng.resources[0].get("通灵之魂", {}).get("value", 0) == 0
    eng.end_turn(0)
    assert eng.resources[0]["通灵之魂"]["value"] == 2
    eng.execute(ally, "ultimate", ally.spec["skills"]["ultimate"], targets=[])
    eng.end_turn(0)
    assert eng.resources[0]["通灵之魂"]["value"] == 2


def test_first_death_souls_cap_and_immunity():
    eng = battle()
    assert eng.add_status("0:1", Status("测试", "测试", tags=("初级", "负面")), "测试") == "immune"
    assert eng.add_status("0:1", Status("高级测试", "测试", tags=("高级", "负面")), "测试") == "added"
    eng.change_resource(0, "通灵之魂", 11, "测试")
    eng.destroy("1:3", "0:2", 1000, "测试")
    assert eng.resources[0]["通灵之魂"]["value"] == 12
    eng.change_resource(0, "通灵之魂", -12, "测试")
    eng.sync_unit("0:2", hp=1000)
    eng.destroy("1:3", "0:2", 1000, "测试")
    assert eng.resources[0]["通灵之魂"]["value"] == 0
    eng.destroy("0:1", "1:3", 10 ** 7, "测试")
    assert eng.resources[0]["通灵之魂"]["value"] == 0
    eng.destroy("1:3", "0:1", 10 ** 7, "测试")
    assert eng.resources[0]["通灵之魂"]["value"] == 2
    messages = [e["message"] for e in eng.unsupported_list]
    assert len(messages) == len(set(messages))
    assert any("通灵" in m for m in messages)


def test_own_combo_completion_collects_once_and_first_is_per_battle():
    eng = battle()
    me = eng.units["0:1"]
    eng.execute(me, "normal", me.spec["skills"]["normal"], targets=[])
    uid, kind = eng.take_extra()
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"], targets=[], extra=kind)
    eng.end_turn(0)
    assert eng.resources[0]["通灵之魂"]["value"] == 2
    eng.begin_round(2)
    eng.execute(me, "normal", me.spec["skills"]["normal"], targets=[])
    eng.end_turn(0)
    assert eng.resources[0]["通灵之魂"]["value"] == 2


def test_turn_without_completed_action_does_not_collect_souls():
    eng = battle()
    eng.end_turn(0)
    assert eng.resources[0].get("通灵之魂", {}).get("value", 0) == 0
