"""处理器 race5396（小蜜西西）的单元测试，全部用合成数据。"""
from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def _battle(souls=10):
    me = make_unit(0, 1, 0, hp=10 ** 7, race_id=5396, handlers=["handler:5396"])
    eng = Engine(make_input([me, make_unit(1, 2, 0, hp=10 ** 7)],
                            resources={"0": {}, "1": {"通灵之魂": {"value": souls, "max": None}}}), {})
    eng.halt_on_end = False
    eng.begin()
    return eng, eng.units["0:1"]


def _ult(eng, u):
    eng.execute(u, "ultimate", u.spec["skills"]["ultimate"])


def test_start_statuses_and_unsupported():
    eng, u = _battle()
    assert eng.statuses.has(u.uid, "免疫初级负面") and eng.statuses.has(u.uid, "免疫气势降低")
    messages = [x["message"] for x in eng.unsupported_list]
    assert any("破击率" in m for m in messages) and any("不灭隐身" in m for m in messages)


def test_ultimate_reduces_enemy_souls_but_normal_does_not():
    eng, u = _battle()
    eng.execute(u, "normal", u.spec["skills"]["normal"])
    assert eng.resources[1]["通灵之魂"]["value"] == 10
    u.vigour = 100
    _ult(eng, u)
    assert eng.resources[1]["通灵之魂"]["value"] == 7
    assert eng.resources[0].get("通灵之魂", {"value": 0})["value"] == 0


def test_enemy_ultimate_does_not_reduce_souls():
    eng, u = _battle()
    enemy = eng.units["1:2"]
    _ult(eng, enemy)
    assert eng.resources[1]["通灵之魂"]["value"] == 10


def test_spent_vigour_250_refills_and_grants_combo():
    eng, u = _battle()
    u.vigour = 250
    _ult(eng, u)
    assert u.vigour == 100
    assert eng.peek_extra() == (u.uid, "连携")      # 连携储备已被引擎结算为一次待执行的额外出手


def test_spent_vigour_below_250_no_refill_no_combo():
    eng, u = _battle()
    u.vigour = 249
    _ult(eng, u)
    assert u.vigour == 0                         # 超杀清零，未触发恢复
    assert eng.peek_extra() == (None, None)


def test_spent_vigour_is_not_carried_over():
    eng, u = _battle()
    u.vigour = 250
    _ult(eng, u)
    eng.clear_extra()
    u.vigour = 120
    _ult(eng, u)
    assert u.vigour == 0 and eng.peek_extra() == (None, None)
