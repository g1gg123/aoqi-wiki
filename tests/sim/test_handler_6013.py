import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def battle(contract=False):
    units = [make_unit(0, 1, 0, race_id=6013, handlers=["handler:6013"], hp=10 ** 7),
             make_unit(0, 2, 1, hp=10 ** 7), make_unit(1, 3, 0, hp=10 ** 7)]
    if contract:
        units.append(make_unit(0, 4, 2, relation={"kind": "契约", "owner": "0:1"}))
    eng = Engine(make_input(units, rules={"combo_trigger": "ally"}), {})
    eng.begin()
    eng.begin_round(1)
    return eng


def test_ultimate_decreases_enemy_souls_only_and_floors_at_zero():
    eng = battle()
    me = eng.units["0:1"]
    eng.change_resource(1, "通灵之魂", 3, "测试")
    eng.change_resource(0, "通灵之魂", 5, "测试")
    eng.execute(me, "normal", me.spec["skills"]["normal"], targets=[])
    for uid in ("0:2", "1:3"):
        other = eng.units[uid]
        eng.execute(other, "ultimate", other.spec["skills"]["ultimate"], targets=[])
    assert eng.resources[1]["通灵之魂"]["value"] == 3
    for expected in (1, 0):
        eng.execute(me, "ultimate", me.spec["skills"]["ultimate"], targets=[])
        assert eng.resources[1]["通灵之魂"]["value"] == expected
    assert eng.resources[0]["通灵之魂"]["value"] == 5


@pytest.mark.parametrize("contract", [False, True])
def test_contract_links_team_filter_four_limit_and_turn_reset(contract):
    eng = battle(contract)
    me, ally, enemy = eng.units["0:1"], eng.units["0:2"], eng.units["1:3"]
    eng.execute(enemy, "normal", enemy.spec["skills"]["normal"], targets=[])
    assert eng.pending_extra == []
    for _ in range(6):
        eng.execute(ally, "normal", ally.spec["skills"]["normal"], targets=[])
    assert len(eng.pending_extra) == (4 if contract else 0)
    assert all(item == (me.uid, "连携") for item in eng.pending_extra)
    eng.clear_extra()
    eng.end_turn(0)
    eng.execute(ally, "normal", ally.spec["skills"]["normal"], targets=[])
    assert eng.pending_extra == ([(me.uid, "连携")] if contract else [])


def test_immunity_and_unsupported_once():
    eng = battle()
    assert eng.add_status("0:1", Status("测试", "测试", tags=("负面", "初级")), "测试") == "immune"
    assert eng.add_status("0:1", Status("高级测试", "测试", tags=("负面", "高级")), "测试") == "added"
    messages = [e["message"] for e in eng.unsupported_list]
    assert len(messages) == len(set(messages))
    assert any("召唤" in m for m in messages)


def test_contract_relation_requires_own_contract_and_not_summon():
    units = [make_unit(0, 1, 0, race_id=6013, handlers=["handler:6013"]),
             make_unit(0, 2, 1),
             make_unit(0, 3, 2, relation={"kind": "契约", "owner": "0:2"}),
             make_unit(0, 4, 3, relation={"kind": "召唤", "owner": "0:1"}),
             make_unit(1, 5, 0)]
    eng = Engine(make_input(units, rules={"combo_trigger": "ally"}), {})
    eng.begin()
    assert not eng.statuses.has("0:1", "待发连携")


def test_dead_carried_contract_still_enables_links():
    eng = battle(True)
    eng.destroy("1:3", "0:4", 1000, "测试")
    ally = eng.units["0:2"]
    eng.execute(ally, "normal", ally.spec["skills"]["normal"], targets=[])
    assert eng.pending_extra == [("0:1", "连携")]
