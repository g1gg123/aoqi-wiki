import pytest

from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def battle(contract=False):
    owner = make_unit(0, 1, 0, race_id=7214, handlers=["handler:7214"])
    units = [owner, make_unit(0, 2, 1), make_unit(1, 9, 0, hp=10 ** 7)]
    if contract:
        units.append(make_unit(0, 3, 0, relation={"kind": "契约", "owner": "0:1"}))
    eng = Engine(make_input(units, resources={"0": {}, "1": {"通灵之魂": {"value": 9}}},
                            rules={"combo_trigger": "ally", "restraint": "off"}), {})
    eng.begin()
    return eng


def test_contract_has_one_hit_immunity_and_only_owner_contract_receives_it():
    eng = battle(True)
    assert eng.statuses.has("0:3", "免疫")
    assert not eng.statuses.has("0:1", "免疫")
    assert not eng.statuses.has("0:2", "免疫")
    eng.strike("1:9", "0:3", 0.1, "测试")
    assert eng.units["0:3"].hp == 1000
    assert not eng.statuses.has("0:3", "免疫")
    eng.strike("1:9", "0:3", 0.1, "测试")
    assert eng.units["0:3"].hp < 1000


@pytest.mark.parametrize("contract", [False, True])
def test_links_require_contract_and_stop_after_round_three(contract):
    eng = battle(contract)
    for n in range(1, 5):
        eng.begin_round(n)
        reserve = eng.statuses.get("0:1", "待发连携")
        assert (reserve.charges if reserve else 0) == (min(n, 3) if contract else 0)
    if contract:
        ally = eng.units["0:2"]
        eng.execute(ally, "normal", ally.spec["skills"]["normal"])
        assert eng.take_extra() == ("0:1", "连携")


def test_soul_reduction_only_on_owner_ultimate_and_clamps_at_zero():
    eng = battle()
    me, ally, enemy = [eng.units[x] for x in ("0:1", "0:2", "1:9")]
    eng.execute(me, "normal", me.spec["skills"]["normal"])
    eng.execute(ally, "ultimate", ally.spec["skills"]["ultimate"])
    eng.execute(enemy, "ultimate", enemy.spec["skills"]["ultimate"], targets=[])
    assert eng.resources[1]["通灵之魂"]["value"] == 9
    for expected in (7, 5, 3, 1, 0, 0):
        eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
        assert eng.resources[1]["通灵之魂"]["value"] == expected


def test_contract_relation_is_owner_specific_and_carrying_survives_contract_death():
    owner = make_unit(0, 1, 0, race_id=7214, handlers=["handler:7214"])
    other = make_unit(0, 2, 1)
    contract = make_unit(0, 3, 1, relation={"kind": "契约", "owner": "0:2"})
    summon = make_unit(0, 4, 0, relation={"kind": "召唤", "owner": "0:1"})
    eng = Engine(make_input([owner, other, contract, summon, make_unit(1, 9, 0)],
                            rules={"restraint": "off"}), {})
    eng.begin()
    eng.begin_round(1)
    assert not eng.statuses.has("0:3", "免疫")
    assert not eng.statuses.has("0:4", "免疫")
    assert not eng.statuses.has("0:1", "待发连携")
    eng = battle(True)
    eng.destroy("1:9", "0:3", 10000, "测试")
    eng.begin_round(1)
    assert eng.statuses.get("0:1", "待发连携").charges == 1


def test_links_obey_engine_four_per_turn_limit():
    eng = battle(True)
    eng.begin_round(1)
    eng.combo_used[0] = 4
    ally = eng.units["0:2"]
    eng.execute(ally, "normal", ally.spec["skills"]["normal"])
    assert eng.peek_extra() == (None, None)
    assert eng.statuses.get("0:1", "待发连携").charges == 1
    eng.end_turn(0)
    eng.execute(ally, "normal", ally.spec["skills"]["normal"])
    assert eng.take_extra() == ("0:1", "连携")


def test_unsupported_is_reported_once_per_item_at_start_without_fake_effects():
    eng = battle()
    messages = [x["message"] for x in eng.unsupported_list]
    assert len(messages) == len(set(messages)) == 4
    assert any("格挡之力" in x for x in messages)
    assert any("毁灭伤害" in x for x in messages)
    assert any("最速之矛" in x for x in messages)
    assert any("召唤" in x for x in messages)
    me = eng.units["0:1"]
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    assert len(eng.unsupported_list) == 4
    assert not any(x.get("damage_type") == "毁灭" for x in eng.log)
