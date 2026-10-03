"""养成插件用到的积木与规则：暴伤提升、随机增伤、受伤减少、actor.hp_full（合成数据）。"""
import pytest

from aoqi_sim.effects import PluginError, validate_effect
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin
from aoqi_sim.rules import merge_rules
from tests.sim.simbuild import make_input, make_unit


def plugin(pid, effects, when="开战", **extra):
    t = {"when": when, "target": "自身", "do": effects}
    t.update(extra)
    return {pid: load_plugin({"id": pid, "name": pid, "status": "待验证", "params": {}, "triggers": [t]})}


def run(plugins, rules=None, mine=None, theirs=None, seed=0, owner=0):
    """双方单挑一场：我方 600 攻 / 100 防，敌方 50 防 / 5000 血，方便手算。

    基础伤害 (600-50) × 1.0 = 550，暴击等系数都乘在它上面。
    owner=1 时把插件挂到敌方（受伤减少这类插件作用在自己身上，要挂在被打的一方）。
    """
    ours = mine or make_unit(0, 1, 0, hp=10000, pa=600, ma=100, pd=100, md=100)
    enemy = theirs or make_unit(1, 2, 0, hp=5000, pa=100, ma=50, pd=50, md=50)
    (enemy if owner else ours)["plugins"] = sorted(plugins)
    inp = make_input([ours, enemy], max_rounds=1, rules=rules or {}, seed=seed)
    eng = Engine(inp, plugins)
    eng.begin()
    return eng


def damage_of(eng, judgment=None, multiplier=1.0):
    value = eng.strike("0:1", "1:2", multiplier, "测试", judgment=judgment)
    return value, [e for e in eng.log if e["type"] == "伤害"][-1]


def test_crit_bonus_add_mode():
    # 暴击倍率 = crit_factor(1.96) + 0.32 = 2.28 → 550 × 2.28 = 1254
    eng = run(plugin("星神:皇威破军", [{"effect": "暴伤提升", "value": 0.32}]))
    value, event = damage_of(eng, {"critical": True, "block": False})
    assert value == 1254 and event["critical"] and "加算" in " ".join(event["notes"])


def test_crit_bonus_mul_mode():
    # 暴击倍率 = 1.96 × (1 + 0.32) = 2.5872 → 550 × 2.5872 = 1422.96 → 1422
    eng = run(plugin("星神:皇威破军", [{"effect": "暴伤提升", "value": 0.32}]),
              rules={"crit_bonus_mode": "mul"})
    value, event = damage_of(eng, {"critical": True, "block": False})
    assert value == 1422 and "乘算" in " ".join(event["notes"])


def test_crit_bonus_does_not_apply_without_critical():
    eng = run(plugin("星神:皇威破军", [{"effect": "暴伤提升", "value": 0.32}]))
    assert damage_of(eng, {"critical": False, "block": False})[0] == 550


def test_injected_judgment_takes_middle_of_random_range():
    # 注入判定取中值 0.21：550 × 1.21 = 665.5 → 665；区间 [550×1.12, 550×1.30] = [616, 715]
    eng = run(plugin("星神:弑戮无赦", [{"effect": "随机增伤", "min": 0.12, "max": 0.30}]))
    value, event = damage_of(eng, {"critical": False, "block": False})
    assert value == 665 and event["range"] == [616, 715]
    assert event["predicted"] == 665


def test_random_up_add_mode_merges_into_damage_up():
    # 已有伤害提升 0.1，add 模式下随机增伤并入同一项：550 × (1 + 0.1 + 0.21) = 720.5 → 720
    eng = run(plugin("星神:弑戮无赦", [{"effect": "随机增伤", "min": 0.12, "max": 0.30},
                                    {"effect": "伤害提升", "value": 0.1}]))
    value, event = damage_of(eng, {"critical": False, "block": False})
    assert value == 720 and event["range"] == [671, 770]


def test_random_up_mul_mode_is_separate_factor():
    # mul 模式：550 × (1 + 0.1) × 1.21 = 732.05 → 732；区间 [677.6, 786.5]
    eng = run(plugin("星神:弑戮无赦", [{"effect": "随机增伤", "min": 0.12, "max": 0.30},
                                    {"effect": "伤害提升", "value": 0.1}]),
              rules={"random_up_mode": "mul"})
    value, event = damage_of(eng, {"critical": False, "block": False})
    assert value == 732 and event["range"] == [677, 786]


def test_random_up_without_injected_judgment_is_seeded_and_reproducible():
    plugins = plugin("星神:弑戮无赦", [{"effect": "随机增伤", "min": 0.12, "max": 0.30}])
    first = run(plugins, seed=7).strike("0:1", "1:2", 1.0, "测试")
    second = run(plugins, seed=7).strike("0:1", "1:2", 1.0, "测试")
    other = run(plugins, seed=8).strike("0:1", "1:2", 1.0, "测试")
    assert first == second and 616 <= first <= 715
    assert 616 <= other <= 715


def test_random_up_has_no_range_without_injected_judgment():
    eng = run(plugin("星神:弑戮无赦", [{"effect": "随机增伤", "min": 0.12, "max": 0.30}]))
    eng.strike("0:1", "1:2", 1.0, "测试")
    assert [e for e in eng.log if e["type"] == "伤害"][-1]["range"] is None


def test_random_up_multi_sources_add_up():
    # 两个来源各取中值：0.21 + 0.14 = 0.35 → 550 × 1.35 = 742.5 → 742；区间 [660, 825]
    eng = run(plugin("星神:弑戮无赦", [{"effect": "随机增伤", "min": 0.12, "max": 0.30},
                                    {"effect": "随机增伤", "min": 0.08, "max": 0.20}]))
    value, event = damage_of(eng, {"critical": False, "block": False})
    assert value == 742 and event["range"] == [660, 825]


def test_holy_guard_reduces_damage():
    # 受伤减少 0.18 挂在被打的一方：550 × (1 - 0.18) = 451
    eng = run(plugin("星神:神圣守护", [{"effect": "受伤减少", "value": 0.18}]), owner=1)
    value, _ = damage_of(eng, {"critical": False, "block": False})
    assert value == 451


def test_actor_hp_full_condition():
    plugins = plugin("星灵:星迹·诺亚", [{"effect": "伤害提升", "value": 0.2}], when="出手前",
                     **{"if": {"actor.is_owner": True, "actor.hp_full": True}})
    eng = run(plugins)
    assert eng.units["0:1"].hp == eng.units["0:1"].max_hp
    eng.fire("出手前", actor=eng.units["0:1"])
    assert eng.units["0:1"].flat["伤害提升"] == 0.2
    assert damage_of(eng, {"critical": False, "block": False})[0] == 660
    # 掉血后不再满血：钩子不生效
    eng.units["0:1"].hp -= 1
    del eng.units["0:1"].flat["伤害提升"]
    eng.fire("出手前", actor=eng.units["0:1"])
    assert damage_of(eng, {"critical": False, "block": False})[0] == 550


def test_actor_hp_full_only_accepts_true():
    with pytest.raises(PluginError, match="actor.hp_full 只能写 true"):
        load_plugin({"id": "x", "name": "x", "status": "待验证",
                     "triggers": [{"when": "出手前", "if": {"actor.hp_full": False}, "target": "自身",
                                   "do": [{"effect": "伤害提升", "value": 0.1}]}]})


def test_random_up_effect_validation():
    assert validate_effect({"effect": "随机增伤", "min": 0.1, "max": 0.3}, "测试")["max"] == 0.3
    with pytest.raises(PluginError, match="min 不能大于 max"):
        validate_effect({"effect": "随机增伤", "min": 0.3, "max": 0.1}, "测试")
    with pytest.raises(PluginError, match="缺少 max"):
        validate_effect({"effect": "随机增伤", "min": 0.1}, "测试")
    with pytest.raises(PluginError, match="需要 target"):
        load_plugin({"id": "x", "name": "x", "status": "待验证",
                     "triggers": [{"when": "开战", "do": [{"effect": "随机增伤", "min": 0.1, "max": 0.3}]}]})


def test_new_rules_and_status():
    rules = merge_rules({"crit_bonus_mode": "mul", "random_up_mode": "mul"})
    assert rules["crit_bonus_mode"] == "mul" and rules["random_up_mode"] == "mul"
    assert merge_rules({})["crit_bonus_mode"] == "add" and merge_rules({})["random_up_mode"] == "add"
    for key, value in (("crit_bonus_mode", "x"), ("random_up_mode", "x")):
        with pytest.raises(Exception, match=key):
            merge_rules({key: value})


def test_rule_status_marks_both_pending():
    from aoqi_sim.rules import RULE_STATUS

    assert RULE_STATUS["暴伤提升"].startswith("待验证") and RULE_STATUS["随机增伤"].startswith("待验证")
