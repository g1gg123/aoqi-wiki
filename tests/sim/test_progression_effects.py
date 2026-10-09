"""养成插件用到的积木与规则：暴伤提升、随机增伤、受伤减少、actor.hp_full（合成数据）。

后半部分是真实插件（plugins/stargods、plugins/astrolabe）的效果测试：按 JSON 里的参数与条件核对。
"""
import math

import pytest

from aoqi_sim.effects import PluginError, validate_effect
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.rules import merge_rules
from aoqi_sim.status import Status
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
    # 暴击倍率 = crit_factor(2.0) + 0.32 = 2.32 → 550 × 2.32 = 1276
    eng = run(plugin("星神:皇威破军", [{"effect": "暴伤提升", "value": 0.32}]))
    value, event = damage_of(eng, {"critical": True, "block": False})
    assert value == 1276 and event["critical"] and "加算" in " ".join(event["notes"])


def test_crit_bonus_mul_mode():
    # 暴击倍率 = 2.0 × (1 + 0.32) = 2.64 → 550 × 2.64 = 1452
    eng = run(plugin("星神:皇威破军", [{"effect": "暴伤提升", "value": 0.32}]),
              rules={"crit_bonus_mode": "mul"})
    value, event = damage_of(eng, {"critical": True, "block": False})
    assert value == 1452 and "乘算" in " ".join(event["notes"])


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
    # 已有伤害提升 0.1，add 模式（旧算法）下随机增伤并入同一项：550 × (1 + 0.1 + 0.21) = 720.5 → 720
    eng = run(plugin("星神:弑戮无赦", [{"effect": "随机增伤", "min": 0.12, "max": 0.30},
                                    {"effect": "伤害提升", "value": 0.1}]),
              rules={"random_up_mode": "add"})
    value, event = damage_of(eng, {"critical": False, "block": False})
    assert value == 720 and event["range"] == [671, 770]


def test_random_up_mul_mode_is_separate_factor():
    # 默认 mul 模式：550 × (1 + 0.1) × 1.21 = 732.05 → 732；区间 [677.6, 786.5]
    eng = run(plugin("星神:弑戮无赦", [{"effect": "随机增伤", "min": 0.12, "max": 0.30},
                                    {"effect": "伤害提升", "value": 0.1}]))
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
    # 最终减伤 0.18 挂在被打的一方：550 × (1 - 0.18) = 451
    eng = run(real("星神:神圣守护"), owner=1)
    value, _ = damage_of(eng, {"critical": False, "block": False})
    assert value == 451
    assert [value for value, _ in eng.units["1:2"].final_down] == [0.18]
    assert eng.units["1:2"].mod("受伤减少") == 0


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


def test_actor_hp_full_condition_accepts_false_for_else_branch():
    plugin = load_plugin({"id": "x", "name": "x", "status": "待验证",
                          "triggers": [{"when": "出手前", "if": {"actor.hp_full": False}, "target": "自身",
                                        "do": [{"effect": "伤害提升", "value": 0.1}]}]})
    assert plugin["triggers"][0]["if"] == {"actor.hp_full": False}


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
    assert merge_rules({})["crit_bonus_mode"] == "add" and merge_rules({})["random_up_mode"] == "mul"
    for key, value in (("crit_bonus_mode", "x"), ("random_up_mode", "x")):
        with pytest.raises(Exception, match=key):
            merge_rules({key: value})


def test_rule_status_marks_crit_bonus_and_random_verified():
    from aoqi_sim.rules import RULE_STATUS

    assert RULE_STATUS["暴伤提升"].startswith("已验证") and RULE_STATUS["随机增伤"].startswith("已验证")


def test_random_range_includes_break_extra():
    # 破击率 0.01、倍率 100%：破击加伤 1100，不吃随机增伤；区间 [616, 715] 两端各加 1100
    ours = make_unit(0, 1, 0, hp=10000, pa=600, ma=100, pd=100, md=100)
    ours["panel"]["破击率"] = 0.01
    eng = run(plugin("星神:弑戮无赦", [{"effect": "随机增伤", "min": 0.12, "max": 0.30}]), mine=ours)
    value, event = damage_of(eng, {"critical": False, "block": False})
    assert value == 665 + 1100 and event["range"] == [616 + 1100, 715 + 1100]



def test_random_range_includes_fixed_damage_up():
    # 区间与中值预测同口径：[固伤提升·5] 在 100% 技能上加 500，区间两端都加（之前漏加，trial-35 中值都落在区间外）
    eng = run(plugin("星神:弑戮无赦", [{"effect": "随机增伤", "min": 0.12, "max": 0.30}]))
    eng.add_status("0:1", Status("固伤提升", "测试", params={"value": 5}), "测试")
    value, event = damage_of(eng, {"critical": False, "block": False})
    assert value == 665 + 500 and event["range"] == [616 + 500, 715 + 500]


def test_random_range_applies_final_damage_reduction():
    # 最终减伤 0.18：整段 − floor(整段 × 0.18)，区间两端各自按同样方式减；击杀用的未减区间另存
    eng = run(plugin("星神:弑戮无赦", [{"effect": "随机增伤", "min": 0.12, "max": 0.30}]))
    eng.units["1:2"].final_down.append((0.18, "测试"))
    value, event = damage_of(eng, {"critical": False, "block": False})
    cut = [x - math.floor(x * 0.18) for x in (665, 616, 715)]
    assert value == cut[0] and event["range"] == cut[1:]
    assert event["range_unscaled"] == [616, 715]


# ---- 真实插件（plugins/ 目录）----

def real(*ids):
    """从插件目录取真实插件，保证测的是实际 JSON。

    星迹/星运时代的星灵插件已移出插件目录（灵初前的条目暂不建模），只留在测试夹具里，
    作为「条件修正」等机制的样例继续测。
    """
    allp = load_dir("plugins")
    allp.update(load_dir("tests/sim/fixtures/legacy_astrolabe"))
    return {pid: allp[pid] for pid in ids}


def act(eng, uid="0:1", kind="normal", multiplier=None, targets=None):
    """按出手流程结算一次并返回每段预测伤害；按 0 扣血，不会打死人。倍率缺省用技能自己的。"""
    u = eng.units[uid]
    if targets is None:
        targets = [x for x, y in sorted(eng.units.items()) if y.team != u.team and y.alive][:1]
    skill = dict(u.spec["skills"][kind])
    if multiplier is not None:
        skill["multiplier"] = multiplier
    return eng.execute(u, kind, skill, targets=list(targets),
                       judgments=[{"critical": False, "block": False}] * len(targets),
                       applied=[0] * len(targets))


def ctx_of(eng, uid="0:1", other="1:2"):
    return eng.strike_context(eng.units[uid], eng.units[other])


def test_first_kill_crit_plugin_only_on_first_ultimate():
    plugins = real("星灵:星迹·首杀暴击")
    eng = run(plugins)
    act(eng, kind="ultimate")
    assert eng.conditional_mods(eng.units["0:1"], ctx_of(eng)) == {"暴击率": 0.4}
    act(eng, kind="ultimate")
    assert eng.conditional_mods(eng.units["0:1"], ctx_of(eng)) == {}     # 不是首次超杀
    act(eng, kind="normal")
    assert eng.conditional_mods(eng.units["0:1"], ctx_of(eng)) == {}


def test_full_hp_plugins_only_apply_at_full_hp():
    # 满血时暴击率和伤害提升 20%：掉血后条件不成立，伤害回到基础值
    eng = run(real("星灵:星迹·诺亚"))
    assert act(eng)[0] == 660
    eng.units["0:1"].hp -= 1
    assert act(eng)[0] == 550


def test_normal_attack_damage_plugin_only_on_normal():
    eng = run(real("星灵:星迹·普攻伤害"))
    assert act(eng, kind="normal")[0] == 660
    assert act(eng, kind="ultimate")[0] == 1100        # 超杀倍率 2.0，不吃普攻增伤
    assert eng.units["0:1"].flat["伤害提升"] == 0


def test_team_block_plugin_converts_to_block_power():
    # 团队格挡 +15%：开战钩子在格挡之力换算之前，60 点面板 → 90 点格挡之力
    plugins = real("星灵:星迹·团队格挡")
    ours = make_unit(0, 1, 0)
    ours["panel"]["格挡率"] = 0.1
    ours["plugins"] = sorted(plugins)
    eng = Engine(make_input([ours, make_unit(1, 2, 0)]), plugins, handlers={}, scene_handlers={})
    eng.begin()
    assert eng.units["0:1"].flat["格挡率"] == pytest.approx(0.15)
    assert eng.counter("0:1", "格挡之力") == 150       # floor((0.1 + 0.15) × 600)


def test_team_job_damage_plugin_uses_base_job():
    # 团队同职：队友与自己基础职业相同才有 10% 增伤（0:1 带插件，0:2 是队友）
    plugins = real("星灵:星迹·团队同职")
    carrier = make_unit(0, 1, 0, hp=10 ** 6)
    mate = make_unit(0, 2, 1, hp=10 ** 6)
    carrier["plugins"] = sorted(plugins)
    carrier["job"], mate["job"] = 21, 31               # 神速 / 神速
    foe = make_unit(1, 3, 0, hp=10 ** 6, pa=100, ma=50, pd=50, md=50)
    eng = Engine(make_input([carrier, mate, foe]), plugins)
    eng.halt_on_end = False
    eng.begin()
    assert act(eng, uid="0:2")[0] == 605
    eng.units["0:2"].spec["job"] = 24                  # 神盾：不同职
    assert act(eng, uid="0:2")[0] == 550


def test_war_banner_grants_shield_before_first_action():
    # 战前防守：首次出手前获得 15 万点吸伤护盾
    eng = run(real("星灵:星迹·战前防守"))
    assert eng.units["0:1"].shield == 0
    act(eng, uid="1:2")                                # 敌方先出手：不是拥有者自己的首次出手
    assert eng.units["0:1"].shield == 0
    act(eng)
    assert eng.units["0:1"].shield == 150000
    act(eng)                                           # 只在首次出手前触发
    assert eng.units["0:1"].shield == 150000


def test_morale_plugin_adds_start_vigour():
    # 气势昂扬：起始气势 +50（面板没计入，开局改气势）
    base = run({})
    assert base.units["0:1"].vigour == 50
    eng = run(real("星灵:星迹·气势昂扬"))
    assert eng.units["0:1"].vigour == 100


def test_shenmian_plugin_immunes_vigour_loss():
    eng = run(real("星灵:星迹·不灭意志"))
    eng.change_vigour("0:1", -30, "测试")
    assert eng.units["0:1"].vigour == 50               # 气势降低被免疫
    assert eng.log[-1]["type"] == "免疫"


def test_free_action_plugin_immunes_skip():
    eng = run(real("星灵:星迹·行动自由"))
    eng.add_status("0:1", Status("无法行动", "测试"), "测试")
    assert eng._skip_action("0:1") is False
    assert eng.log[-1]["type"] == "免疫" and eng.log[-1]["what"] == "无法行动"
    eng.remove_status("0:1", "免疫无法行动", "测试")
    assert eng._skip_action("0:1") is True


def test_shengsheng_zhuiji_gains_crit_after_ally_ultimate():
    """乘胜追击：己阵任意精灵超杀后自身获得「暴击率提升」（持续 2 次出手、可叠加、整场 2 次）。"""
    plugins = real("星神:乘胜追击")
    owner = make_unit(0, 1, 0, hp=10 ** 6)
    ally = make_unit(0, 2, 1, hp=10 ** 6)
    owner["plugins"] = sorted(plugins)
    foe = make_unit(1, 3, 0, hp=10 ** 6, pa=100, ma=50, pd=50, md=50)
    eng = Engine(make_input([owner, ally, foe]), plugins)
    eng.begin()
    assert _crit(eng, "0:1") == 0.0
    act(eng, uid="0:2", kind="ultimate")              # 队友超杀
    assert _crit(eng, "0:1") == pytest.approx(0.4)
    act(eng, uid="0:2", kind="ultimate")              # 第二次：可叠加 → 0.8
    assert _crit(eng, "0:1") == pytest.approx(0.8)
    act(eng, uid="0:2", kind="ultimate")              # 整场最多 2 次
    assert _crit(eng, "0:1") == pytest.approx(0.8)
    # 持续 2 次完整出手：拥有者自己出手 2 次后到期
    act(eng, uid="0:1")
    assert _crit(eng, "0:1") == pytest.approx(0.8)
    act(eng, uid="0:1")
    assert _crit(eng, "0:1") == 0.0


def _crit(eng, uid):
    from aoqi_sim.rules.judge import _p

    return _p(eng.units[uid], "暴击率")


def test_fuhu_youling_raises_defense_after_first_hit():
    """福虎佑灵：受击后获得双防提升 48%（持续 1 个大回合）；第一次受击本身不享受（待验证的时序假定）。"""
    plugins = real("星神:福虎佑灵")
    eng = run(plugins, owner=1)                        # 插件挂在被打的敌方身上
    value, _ = damage_of(eng, {"critical": False, "block": False})
    assert value == 550                                # 第一次受击：加成还没生效
    assert eng.units["1:2"].stat("超物防") == pytest.approx(74.0)
    assert eng.units["1:2"].stat("超魔防") == pytest.approx(74.0)
    assert damage_of(eng, {"critical": False, "block": False})[0] == 526
    eng.end_round()                                    # 1 个大回合后到期
    assert eng.units["1:2"].stat("超物防") == pytest.approx(50.0)


def test_fuhu_youling_only_once_per_battle():
    plugins = real("星神:福虎佑灵")
    eng = run(plugins, owner=1)
    for _ in range(4):
        damage_of(eng, {"critical": False, "block": False})
    assert eng.statuses.stacks("1:2", "双防提升") == 1

