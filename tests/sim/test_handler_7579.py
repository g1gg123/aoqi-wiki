"""处理器 race7579（孤城警哨·泽非尔）的单元测试，全部用合成数据。"""
from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def _battle():
    ze = make_unit(1, 9, 0, race_id=7579, handlers=["handler:7579"], hp=2000)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), ze]), {})
    eng.halt_on_end = False                        # 逐个核对效果时不让战斗提前结束
    eng.begin()
    return eng, eng.units["1:9"]


def test_ultimate_grants_shield_above_half_hp():
    eng, ze = _battle()
    eng.begin_round(1)
    eng.execute(ze, "ultimate", ze.spec["skills"]["ultimate"])
    assert ze.shield == 3000                       # 150% 基础生命值上限


def test_ultimate_effects_stop_after_three():
    eng, ze = _battle()
    eng.begin_round(1)
    for _ in range(4):
        eng.execute(ze, "ultimate", ze.spec["skills"]["ultimate"])
    assert ze.shield == 9000                       # 第 4 次不再获得
    assert eng.counter("1:9", "超杀灵盾") == 3


def test_ultimate_does_not_trigger_when_hp_below_half():
    eng, ze = _battle()
    eng.begin_round(1)
    ze.hp = 999                                    # 999 / 2000 < 50%
    eng.execute(ze, "ultimate", ze.spec["skills"]["ultimate"])
    assert ze.shield == 0
    assert eng.counter("1:9", "超杀灵盾") == 0


def test_ultimate_triggers_exactly_at_half_hp():
    eng, ze = _battle()
    eng.begin_round(1)
    ze.hp = 1000                                   # 「大于等于 50%」的边界
    eng.execute(ze, "ultimate", ze.spec["skills"]["ultimate"])
    assert ze.shield == 3000


def test_ultimate_does_not_trigger_on_normal_attack():
    eng, ze = _battle()
    eng.begin_round(1)
    eng.execute(ze, "normal", ze.spec["skills"]["normal"])
    assert ze.shield == 0


def test_other_units_do_not_trigger_my_ultimate():
    eng, ze = _battle()
    eng.begin_round(1)
    other = eng.units["0:1"]
    eng.execute(other, "ultimate", other.spec["skills"]["ultimate"])
    assert ze.shield == 0


def test_wind_god_points_in_first_rounds():
    eng, _ = _battle()
    eng.begin_round(1)
    assert eng.counter("1:9", "神风聚灵") == 2
    eng.begin_round(2)
    eng.begin_round(3)
    assert eng.counter("1:9", "神风聚灵") == 6
    eng.begin_round(4)
    assert eng.counter("1:9", "神风聚灵") == 6     # 只有前 3 个大回合


def test_unsupported_recorded_at_start():
    eng, _ = _battle()
    messages = "；".join(x["message"] for x in eng.unsupported_list)
    for item in ("受伤降低", "神风聚灵", "属性种类", "灵力枷锁"):
        assert item in messages
    assert all(x["source"] == "处理器 泽非尔 race7579" for x in eng.unsupported_list)


def test_full_run_smoke():
    ze = make_unit(1, 9, 0, race_id=7579, handlers=["handler:7579"], hp=10 ** 6)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), ze]), {})
    res = eng.run()
    assert res["rounds"] >= 1 and res["winner"] in (0, 1)
