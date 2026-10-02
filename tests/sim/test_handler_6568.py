"""处理器 race6568（黑手裁决·龙炎）的单元测试，全部用合成数据。"""
from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def _battle():
    longyan = make_unit(1, 9, 0, race_id=6568, handlers=["handler:6568"], hp=2000)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), longyan]), {})
    eng.halt_on_end = False                        # 逐个核对效果时不让战斗提前结束
    eng.begin()
    return eng, eng.units["1:9"]


def test_legend_grants_shield_at_start():
    eng, longyan = _battle()
    assert longyan.shield == 2000                  # 自身 100% 基础生命值上限
    assert not eng.statuses.has("1:9", "瞬杀")      # [瞬杀]在出手前才获得


def test_first_strike_status_does_not_change_damage_yet():
    eng, longyan = _battle()
    eng.begin_round(1)
    enemy = eng.units["0:1"]
    before = enemy.hp
    eng.execute(longyan, "normal", longyan.spec["skills"]["normal"])
    # [瞬杀]只挂状态：引擎不读取它，固伤 3999999 未实现（见文件头）
    assert before - enemy.hp == 500                # 200% × (600 − 100) ÷ 2 的取整结果
    assert not eng.statuses.has("1:9", "瞬杀")      # 普攻前补了一份，攻击后已消耗
    assert not eng.statuses.has("0:1", "瞬杀")


def test_ultimate_uses_first_strike_and_resets_it():
    eng, longyan = _battle()
    eng.begin_round(1)
    enemy = eng.units["0:1"]
    before = enemy.hp
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert before - enemy.hp == 1000               # 200% × (600 − 100)
    assert not eng.statuses.has("1:9", "瞬杀")      # 攻击后消耗，下一次出手前再补
    assert eng.counter("1:9", "瞬杀补充") == 1


def test_ultimate_gives_shield_and_focus_up_to_three_times():
    eng, longyan = _battle()
    eng.begin_round(1)
    longyan.hp = 1900                              # 第一次时高于 50%，效果才会生效
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert longyan.shield == 4000
    assert eng.statuses.has("1:9", "集中·全体")
    longyan.shield -= 1000
    longyan.hp = 1200
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert longyan.shield == 5000
    longyan.shield -= 1000
    longyan.hp = 1100
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert longyan.shield == 6000
    assert eng.counter("1:9", "超杀灵盾") == 3
    longyan.shield -= 1000
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert longyan.shield == 5000                  # 第 4 次不再获得


def test_focus_removed_when_hp_below_half():
    eng, longyan = _battle()
    eng.begin_round(1)
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert eng.statuses.has("1:9", "集中·全体")
    longyan.hp = 999                               # 低于生命值上限的 50%
    eng.execute(longyan, "normal", longyan.spec["skills"]["normal"])
    assert not eng.statuses.has("1:9", "集中·全体")


def test_normal_attack_does_not_give_shield_or_focus():
    eng, longyan = _battle()
    eng.begin_round(1)
    shield = longyan.shield
    eng.execute(longyan, "normal", longyan.spec["skills"]["normal"])
    assert longyan.shield == shield
    assert not eng.statuses.has("1:9", "集中·全体")


def test_other_units_do_not_trigger_my_ultimate():
    eng, longyan = _battle()
    eng.begin_round(1)
    longyan.hp = 1900
    other = eng.units["0:1"]
    eng.execute(other, "normal", other.spec["skills"]["normal"])
    assert not eng.statuses.has("1:9", "集中·全体")
    assert eng.counter("1:9", "超杀灵盾") == 0


def test_legend_creates_strength_trial_with_full_damage_counter():
    eng, longyan = _battle()
    trial = eng.statuses.get("1:9", "力量试炼")
    assert trial.params["threshold"] == 1000
    assert eng.counter("1:9", "力量试炼承伤") == 0
    eng.strike("0:1", "1:9", 1.0, "测试", applied_value=4000)
    assert eng.counter("1:9", "力量试炼承伤") == 4      # 实际伤害 ÷ 1000，见文件头「假定」


def test_unsupported_recorded_at_start():
    eng, _ = _battle()
    messages = "；".join(x["message"] for x in eng.unsupported_list)
    for item in ("瞬杀", "集中·全体", "力量试炼", "受伤降低"):
        assert item in messages
    assert all(x["source"] == "处理器 龙炎 race6568" for x in eng.unsupported_list)


def test_full_run_smoke():
    longyan = make_unit(1, 9, 0, race_id=6568, handlers=["handler:6568"], hp=10 ** 6)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), longyan]), {})
    res = eng.run()
    assert res["rounds"] >= 1 and res["winner"] in (0, 1)
