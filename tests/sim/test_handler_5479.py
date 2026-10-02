"""处理器 race5479（浓情摩卡·帝释天）的单元测试，全部用合成数据。"""
from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def _battle(enemy_souls=5):
    me = make_unit(0, 1, 0, hp=10 ** 7, race_id=5479, handlers=["handler:5479"])
    eng = Engine(make_input([me, make_unit(1, 2, 0, hp=10 ** 7), make_unit(1, 3, 1, hp=10 ** 7)],
                            resources={"0": {}, "1": {"通灵之魂": {"value": enemy_souls, "max": None}}}), {})
    eng.halt_on_end = False
    eng.begin()
    return eng, eng.units["0:1"]


def _ult(eng, u):
    eng.execute(u, "ultimate", u.spec["skills"]["ultimate"])


def test_start_grants_stealth_and_immunity_for_one_round():
    eng, u = _battle()
    assert eng.statuses.has(u.uid, "隐身") and eng.statuses.has(u.uid, "免疫初级负面")
    eng.begin_round(1)
    eng.end_round()
    assert not eng.statuses.has(u.uid, "隐身")          # 持续 1 个大回合
    assert eng.statuses.has(u.uid, "免疫初级负面")
    assert any("命中率" in x["message"] for x in eng.unsupported_list)


def test_ultimate_grants_vigour_combo_and_transform_marker():
    eng, u = _battle()
    u.vigour = 100
    _ult(eng, u)
    assert u.vigour == 100
    assert eng.peek_extra() == (u.uid, "连携")
    marker = eng.statuses.get(u.uid, "变身")
    assert marker is not None and marker.params["into"] in ("1:2", "1:3")
    assert eng.resources[1]["通灵之魂"]["value"] == 5       # 引发变身的这次出手不吸收


def test_normal_attack_without_transform_has_no_effect():
    eng, u = _battle()
    eng.execute(u, "normal", u.spec["skills"]["normal"])
    assert eng.peek_extra() == (None, None) and not eng.statuses.has(u.uid, "变身")


def test_transformed_action_absorbs_soul_and_refills_vigour():
    eng, u = _battle()
    u.vigour = 100
    _ult(eng, u)
    eng.clear_extra()
    u.vigour = 20
    eng.execute(u, "normal", u.spec["skills"]["normal"])
    assert eng.resources[1]["通灵之魂"]["value"] == 4
    assert eng.resources[0]["通灵之魂"]["value"] == 1
    assert u.vigour == 100


def test_absorb_from_empty_enemy_pool_takes_nothing():
    eng, u = _battle(enemy_souls=0)
    eng.add_status(u.uid, Status("变身", "测试"), "测试")
    eng.execute(u, "normal", u.spec["skills"]["normal"])
    assert eng.resources[1]["通灵之魂"]["value"] == 0
    assert eng.resources[0].get("通灵之魂", {"value": 0})["value"] == 0


def test_ultimate_effects_limited_to_three_times():
    eng, u = _battle()
    for n in range(4):
        u.vigour = 100
        eng.remove_status(u.uid, "变身", "测试")
        _ult(eng, u)
        if n < 3:
            assert eng.peek_extra() == (u.uid, "连携")
            assert eng.statuses.has(u.uid, "变身")
        else:
            assert eng.peek_extra() == (None, None)
            assert not eng.statuses.has(u.uid, "变身") and u.vigour == 0
        eng.clear_extra()
