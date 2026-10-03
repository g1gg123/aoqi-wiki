"""处理器 race7531（[炫彩]圣心渡罪·奈非利塔）的单元测试，全部用合成数据。"""
from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def _battle():
    ni = make_unit(1, 9, 0, race_id=7531, handlers=["handler:7531"], hp=1000)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), ni]), {})
    eng.halt_on_end = False                        # 逐个核对效果时不让战斗提前结束
    eng.begin()
    return eng, eng.units["1:9"]


def test_legend_shields_before_first_rounds():
    eng, ni = _battle()
    assert ni.shield == 0                          # 开战时还没有灵盾
    eng.begin_round(1)
    assert ni.shield == 2000                       # 200% 基础生命上限
    eng.begin_round(2)
    assert ni.shield == 4000
    eng.begin_round(3)
    assert ni.shield == 6000
    eng.begin_round(4)
    assert ni.shield == 6000                       # 只有前 3 个大回合
    assert eng.counter("1:9", "虚构灵盾") == 3


def test_legend_grants_phantom_power_for_three_rounds():
    eng, ni = _battle()
    eng.begin_round(1)
    assert eng.statuses.has("1:9", "虚构灵力")
    for _ in range(2):
        eng.end_round()
        assert eng.statuses.has("1:9", "虚构灵力")
    eng.end_round()                                # 第 3 个大回合结束：持续 3 个大回合到期
    assert not eng.statuses.has("1:9", "虚构灵力")


def test_ultimate_effects_with_dragon_authority():
    eng, ni = _battle()
    eng.begin_round(1)
    shield = ni.shield
    eng.execute(ni, "ultimate", ni.spec["skills"]["ultimate"])
    assert ni.shield == shield + 2000              # 自身 200% 基础生命值上限
    assert eng.counter("1:9", "格挡之力") == 400   # 格挡之力记在引擎计数器，消耗由格挡规则负责
    assert not eng.statuses.has("1:9", "格挡之力")
    assert eng.statuses.has("1:9", "集中·全体")
    assert eng.statuses.has("1:9", "虚构神域")


def test_ultimate_effects_stop_after_three():
    eng, ni = _battle()
    eng.begin_round(1)
    shield = ni.shield
    for _ in range(4):
        eng.execute(ni, "ultimate", ni.spec["skills"]["ultimate"])
    assert ni.shield == shield + 6000              # 第 4 次不再获得
    assert eng.counter("1:9", "超杀权能") == 3
    assert eng.counter("1:9", "格挡之力") == 1200  # 每次都加 400，只有 3 次


def test_ultimate_does_not_trigger_on_normal_attack():
    eng, ni = _battle()
    eng.begin_round(1)
    eng.execute(ni, "normal", ni.spec["skills"]["normal"])
    assert eng.counter("1:9", "格挡之力") == 0
    assert not eng.statuses.has("1:9", "集中·全体")
    assert not eng.statuses.has("1:9", "虚构神域")


def test_other_units_do_not_trigger_my_ultimate():
    eng, ni = _battle()
    eng.begin_round(1)
    other = eng.units["0:1"]
    eng.execute(other, "ultimate", other.spec["skills"]["ultimate"])
    assert eng.counter("1:9", "格挡之力") == 0
    assert not eng.statuses.has("1:9", "虚构神域")


def test_unsupported_recorded_at_start():
    eng, _ = _battle()
    messages = "；".join(x["message"] for x in eng.unsupported_list)
    for item in ("集中", "虚构神域", "虚构灵力"):
        assert item in messages
    assert "[格挡之力]的消耗结算" not in messages
    assert all(x["source"] == "处理器 奈非利塔 race7531" for x in eng.unsupported_list)


def test_full_run_smoke():
    ni = make_unit(1, 9, 0, race_id=7531, handlers=["handler:7531"], hp=10 ** 6)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), ni]), {})
    res = eng.run()
    assert res["rounds"] >= 1 and res["winner"] in (0, 1)
