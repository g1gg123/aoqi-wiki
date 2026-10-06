"""条件修正（积木「条件修正」）：每个修正项与每个 when 条件各一例（合成数据）。

伤害口径：我方 600 攻、敌方 50 防，倍率 1.0 的基础伤害 = 550，命中/暴击/格挡都由注入判定固定。
"""
import pytest

from aoqi_sim.effects import PluginError, validate_effect
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin, matches
from aoqi_sim.rules.judge import _p
from tests.sim.simbuild import make_input, make_unit


def conditional(pid, effects, target="自身", **extra):
    t = {"when": "开战", "target": target, "do": effects}
    t.update(extra)
    return {pid: load_plugin({"id": pid, "name": pid, "status": "待验证", "triggers": [t]})}


def mod(key, value, when=None, **extra):
    d = {"effect": "条件修正", "key": key, "value": value}
    if when is not None:
        d["when"] = when
    d.update(extra)
    return d


def build(plugins, mine=None, theirs=(), enemies=1, rules=None, jobs=None, elements=None):
    """双方各一只（enemies=2 时敌方两只）。

    mine 为 None 时把 plugins 里的全部插件挂到己方第一位；theirs 里的插件挂到敌方第一位。
    """
    ours = make_unit(0, 1, 0, hp=10 ** 6, pa=600, ma=100, pd=100, md=100)
    ours["plugins"] = sorted(plugins) if mine is None else list(mine)
    if jobs:
        ours["job"] = jobs[0]
    if elements:
        ours["element"] = elements[0]
    foes = []
    for i in range(enemies):
        foe = make_unit(1, 2 + i, i, hp=10 ** 6, pa=100, ma=50, pd=50, md=50)
        foe["plugins"] = list(theirs) if i == 0 else []
        if jobs:
            foe["job"] = jobs[1]
        if elements:
            foe["element"] = elements[1]
        foes.append(foe)
    active_rules = dict(rules or {})
    active_rules.setdefault("restraint", "off")
    eng = Engine(make_input([ours] + foes, max_rounds=1, rules=active_rules, seed=0), dict(plugins))
    eng.halt_on_end = False
    eng.begin()
    return eng


def strike(eng, multiplier=1.0, judgment=None, target="1:2"):
    return eng.strike("0:1", target, multiplier, "测试", judgment=judgment)


NO_CRIT = {"critical": False, "block": False}
CRIT = {"critical": True, "block": False}


def act(eng, kind="normal", targets=None, from_queue=True, multiplier=1.0, uid="0:1"):
    """按出手流程结算一次，返回每段的预测伤害（按 0 扣血，不会打死人）。倍率固定为 1.0。"""
    u = eng.units[uid]
    if targets is None:
        targets = [x for x, y in sorted(eng.units.items()) if y.team != u.team and y.alive][:1]
    skill = dict(u.spec["skills"][kind])
    skill["multiplier"] = multiplier
    return eng.execute(u, kind, skill, targets=list(targets),
                       judgments=[dict(NO_CRIT) for _ in targets], applied=[0] * len(targets),
                       from_queue=from_queue)


def build_pair(plugins, carrier_element=None, mate_element=None, carrier_job=None, mate_job=None):
    """己方两只（0:1 带插件、0:2 是队友）+ 敌方一只：测同属/同职这类团队条件。"""
    carrier = make_unit(0, 1, 0, hp=10 ** 6, pa=600, ma=100, pd=100, md=100)
    mate = make_unit(0, 2, 1, hp=10 ** 6, pa=600, ma=100, pd=100, md=100)
    carrier["plugins"] = sorted(plugins)
    carrier["element"], mate["element"] = carrier_element, mate_element
    carrier["job"], mate["job"] = carrier_job, mate_job
    foe = make_unit(1, 3, 0, hp=10 ** 6, pa=100, ma=50, pd=50, md=50)
    eng = Engine(make_input([carrier, mate, foe], max_rounds=1, rules={"restraint": "off"}, seed=0),
                 dict(plugins))
    eng.halt_on_end = False
    eng.begin()
    return eng


# ---- 修正项（key）----

def test_damage_up_key_applies_to_attacker():
    eng = build(conditional("p", [mod("伤害提升", 0.2)]))
    assert strike(eng, judgment=NO_CRIT) == 660


def test_damage_taken_down_key_applies_to_defender():
    eng = build(conditional("p", [mod("受伤减少", 0.2)]), theirs=["p"])
    assert strike(eng, judgment=NO_CRIT) == 440


def test_crit_bonus_key_merges_into_critical_multiplier():
    # 暴击倍率 = 2.0 + 0.32 = 2.32 → 550 × 2.32 = 1276
    eng = build(conditional("p", [mod("暴伤提升", 0.32)]))
    assert strike(eng, judgment=CRIT) == 1276


def test_crit_rate_key_applies_to_attacker_probability():
    # 面板暴击率 0，条件修正 +1.0 → 概率截断到 1，一定暴击；条件不满足时不暴击
    plugins = conditional("p", [mod("暴击率", 1.0, {"self.hp_full": True})])
    eng = build(plugins)
    assert eng.units["0:1"].hp == eng.units["0:1"].max_hp
    assert strike(eng) > 550                       # 非注入判定：暴击生效
    eng.units["0:1"].hp -= 1                       # 不再满血
    assert strike(eng) == 550


def test_anti_crit_rate_key_applies_to_defender():
    # 攻方面板暴击率 1.0 → 一定暴击；受击方条件修正防暴率 +1.0 时抵消
    ours = make_unit(0, 1, 0, hp=10 ** 6, pa=600, ma=100, pd=100, md=100)
    ours["panel"]["暴击率"] = 1.0
    foes = [make_unit(1, 2, 0, hp=10 ** 6, pa=100, ma=50, pd=50, md=50)]
    plugins = conditional("p", [mod("防暴率", 1.0)], target="自身")
    foes[0]["plugins"] = ["p"]
    eng = Engine(make_input([ours] + foes, max_rounds=1, seed=0), plugins)
    eng.halt_on_end = False
    eng.begin()
    assert strike(eng) == 550                      # 防暴率 1.0 抵消攻方 1.0：不暴击
    eng.units["1:2"].conditional = []
    assert strike(eng) == 1100                     # 去掉修正后一定暴击（550 × 2.0）


def test_break_rate_key_adds_to_fixed_damage_and_judgment():
    # 满足条件：破击率 1.0 → 格挡率 1.0 被抵消到 0，不格挡；加伤 550 + 1.0 × 100（倍率百分数）× 1100 = 110550
    plugins = conditional("p", [mod("破击率", 1.0, {"self.hp_full": True})])
    eng = build(plugins, rules={"block_mode": "chance"})
    eng.units["1:2"].panel["格挡率"] = 1.0
    assert strike(eng) == 110550 and eng.log[-1]["block"] is False
    # 不满足条件（不再满血）：破击率回到 0，判定一定格挡，伤害减半且没有加伤
    eng.units["0:1"].hp -= 1
    assert strike(eng) == 275 and eng.log[-1]["block"] is True


def test_block_rate_key_applies_to_defender():
    plugins = conditional("p", [mod("格挡率", 1.0, {"self.hp_full": True})], target="己阵全体")
    eng = build(plugins, theirs=["p"], rules={"block_mode": "chance"})
    assert eng.units["1:2"].hp == eng.units["1:2"].max_hp
    assert strike(eng) == 275                      # 格挡倍率 0.5
    assert eng.log[-1]["block"] is True
    eng.units["1:2"].hp -= 1                       # 不再满血：条件不成立，不格挡
    assert strike(eng) == 550
    assert eng.log[-1]["block"] is False


def test_hit_and_dodge_keys_are_recorded_in_unit_mods():
    """命中率、闪避率目前没有判定读取，条件修正仍写进判定用的同一个 mod 通道。"""
    plugins = conditional("p", [mod("命中率", 0.4)])
    eng = build(plugins)
    eng.units["1:2"].conditional.append({"key": "闪避率", "value": 0.09, "when": {}, "unique": None,
                                         "by": None, "source": "测试"})
    a, t = eng.units["0:1"], eng.units["1:2"]
    ctx = eng.strike_context(a, t)
    a.active_mods, t.active_mods = eng.conditional_mods(a, ctx), eng.conditional_mods(t, ctx)
    try:
        assert _p(a, "命中率") == pytest.approx(0.4)
        assert _p(t, "闪避率") == pytest.approx(0.09)
    finally:
        a.active_mods, t.active_mods = {}, {}


# ---- when 条件 ----

def test_when_self_hp_full():
    plugins = conditional("p", [mod("伤害提升", 0.2, {"self.hp_full": True})])
    eng = build(plugins)
    assert act(eng)[0] == 660                      # 满足：满血
    eng.units["0:1"].hp -= 1
    assert act(eng)[0] == 550                      # 不满足：掉血


@pytest.mark.parametrize("kind, expected", [("normal", 660), ("ultimate", 550)])
def test_when_skill_kind(kind, expected):
    plugins = conditional("p", [mod("伤害提升", 0.2, {"skill.kind": "normal"})])
    assert act(build(plugins), kind=kind)[0] == expected


def test_when_target_base_job():
    plugins = conditional("p", [mod("伤害提升", 0.25, {"target.base_job": "神盾"})])
    assert act(build(plugins, jobs=("神速", "24")))[0] == 687    # 24 → 神盾：满足
    assert act(build(plugins, jobs=("神速", "21")))[0] == 550    # 21 → 神速：不满足
    assert act(build(plugins, jobs=("神速", "28")))[0] == 550    # 28 不是基础职业：不满足


def test_when_target_base_job_reports_missing_job_once():
    plugins = conditional("p", [mod("伤害提升", 0.25, {"target.base_job": "神盾"})])
    eng = build(plugins)
    assert act(eng)[0] == 550 and act(eng)[0] == 550
    messages = [x["message"] for x in eng.unsupported_list]
    assert len(messages) == 1 and "基础职业" in messages[0]


def test_when_multi_target():
    plugins = conditional("p", [mod("伤害提升", 0.2, {"multi_target": True})])
    eng = build(plugins, enemies=2)
    assert act(eng, targets=["1:2", "1:3"]) == [660, 660]        # 目标数 2：满足
    assert act(eng, targets=["1:2"]) == [550]                    # 目标数 1：不满足


def test_when_first_ultimate():
    plugins = conditional("p", [mod("伤害提升", 0.3, {"first_ultimate": True})])
    eng = build(plugins)
    assert act(eng, kind="ultimate")[0] == 715     # 本场第一次超杀
    assert act(eng, kind="ultimate")[0] == 550     # 第二次超杀：不满足
    assert act(eng, kind="normal")[0] == 550       # 普攻：类别不满足
    assert eng.counter("0:1", "本场超杀次数") == 2


def test_when_extra_action():
    plugins = conditional("p", [mod("伤害提升", 0.2, {"extra_action": True})])
    eng = build(plugins)
    assert act(eng, from_queue=False)[0] == 660                  # 连续出手（额外出手/连击/连携）
    assert act(eng, from_queue=True)[0] == 550                   # 常规队列出手


def test_when_same_element():
    """同属：被修正单位（队友）与效果来源单位（带星灵的精灵）属性相同。"""
    plugins = conditional("p", [mod("伤害提升", 0.1, {"same_element": True})], target="己阵全体")
    same = build_pair(plugins, "神火", "神火")
    assert act(same, uid="0:2") == [605]                     # 同属：满足
    other = build_pair(plugins, "神火", "神水")
    assert act(other, uid="0:2") == [550]                    # 不同属：不满足
    missing = build_pair(plugins)                            # 没有属性字段
    assert act(missing, uid="0:2") == [550]
    assert any("element" in x["message"] for x in missing.unsupported_list)


def test_when_same_base_job():
    plugins = conditional("p", [mod("伤害提升", 0.1, {"same_base_job": True})], target="己阵全体")
    assert act(build_pair(plugins, carrier_job="21", mate_job="31"), uid="0:2") == [605]   # 都是神速
    assert act(build_pair(plugins, carrier_job="21", mate_job="24"), uid="0:2") == [550]   # 神速 / 神盾
    missing = build_pair(plugins, carrier_job=None, mate_job="24")
    assert act(missing, uid="0:2") == [550]
    assert any("基础职业" in x["message"] for x in missing.unsupported_list)


def test_when_conditions_must_all_hold():
    plugins = conditional("p", [mod("伤害提升", 0.2, {"self.hp_full": True, "skill.kind": "normal"})])
    eng = build(plugins)
    assert act(eng, kind="normal")[0] == 660
    assert act(eng, kind="ultimate")[0] == 550     # 只满足一个条件


# ---- 不累加与去重 ----

def test_conditional_does_not_accumulate_across_actions():
    plugins = conditional("p", [mod("伤害提升", 0.2)])
    eng = build(plugins)
    assert [act(eng)[0] for _ in range(3)] == [660, 660, 660]
    assert len(eng.units["0:1"].conditional) == 1


def test_repeated_attach_of_same_conditional_keeps_one():
    plugins = conditional("p", [mod("伤害提升", 0.2)])
    eng = build(plugins)
    for _ in range(3):
        eng.fire("开战")
    assert len(eng.units["0:1"].conditional) == 1
    assert act(eng)[0] == 660


def test_unique_keeps_only_one_team_effect():
    """两名精灵都带同一「不可叠加」团队效果时，每个单位只生效一次。"""
    effect = {"effect": "属性加成", "stat": "格挡率", "value": 0.15, "mode": "flat", "unique": "团队格挡"}
    plugins = conditional("p", [effect], target="己阵全体")
    ours = [make_unit(0, 1, 0, hp=10 ** 6), make_unit(0, 2, 1, hp=10 ** 6)]
    for u in ours:
        u["plugins"] = ["p"]
        u["panel"]["格挡率"] = 0.0
    eng = Engine(make_input(ours + [make_unit(1, 3, 0, hp=10 ** 6)], max_rounds=1), plugins)
    eng.halt_on_end = False
    eng.begin()
    assert eng.units["0:1"].flat["格挡率"] == 0.15 and eng.units["0:2"].flat["格挡率"] == 0.15


def test_unique_conditional_keeps_only_one_entry():
    ours = [make_unit(0, 1, 0, hp=10 ** 6), make_unit(0, 2, 1, hp=10 ** 6)]
    for u in ours:
        u["plugins"] = ["p"]
    plugins = conditional("p", [mod("伤害提升", 0.1, {"same_base_job": True}, unique="团队同职")],
                          target="己阵全体")
    eng = Engine(make_input(ours + [make_unit(1, 3, 0, hp=10 ** 6)], max_rounds=1), plugins)
    eng.halt_on_end = False
    eng.begin()
    for uid in ("0:1", "0:2"):
        mine = [c for c in eng.units[uid].conditional if c["key"] == "伤害提升"]
        assert len(mine) == 1


# ---- 校验 ----

def test_condition_block_rejects_unknown_pieces():
    with pytest.raises(PluginError, match="不支持条件 actor.hp_full"):
        validate_effect(mod("伤害提升", 0.1, {"actor.hp_full": True}), "测试")
    with pytest.raises(PluginError, match="只能写 true"):
        validate_effect(mod("伤害提升", 0.1, {"multi_target": 1}), "测试")
    with pytest.raises(PluginError, match="skill.kind"):
        validate_effect(mod("伤害提升", 0.1, {"skill.kind": "other"}), "测试")
    with pytest.raises(PluginError, match="target.base_job"):
        validate_effect(mod("伤害提升", 0.1, {"target.base_job": "神"}), "测试")
    with pytest.raises(PluginError, match="修正项应为"):
        validate_effect(mod("攻击提升", 0.1), "测试")
    with pytest.raises(PluginError, match="需要 target"):
        load_plugin({"id": "x", "name": "x", "status": "待验证",
                     "triggers": [{"when": "开战", "do": [mod("伤害提升", 0.1)]}]})


def test_special_stat_bonus_rejects_rate_mode():
    with pytest.raises(PluginError, match="只支持 mode=flat"):
        validate_effect({"effect": "属性加成", "stat": "格挡率", "value": 0.15, "mode": "rate"}, "测试")
    assert validate_effect({"effect": "属性加成", "stat": "格挡率", "value": 0.15}, "测试")["value"] == 0.15


def test_rule_status_entry():
    from aoqi_sim.rules import RULE_STATUS

    assert RULE_STATUS["条件修正"] == "文档确认（官方星灵文字），叠加与上限待验证"


@pytest.mark.parametrize("coefficient,expected", [(1.5, 1), (0.5, 0), (1.0, 0)])
def test_target_restrained_condition_uses_raw_restraint_for_hit_context(coefficient, expected):
    plugin = load_plugin({"id": "restrained", "name": "克制目标条件", "status": "待验证", "triggers": [
        {"when": "受击后", "if": {"target.restrained": True}, "target": "自身", "do": [
            {"effect": "改阵营资源", "resource": "通灵之魂", "value": 1, "side": "己阵"}]}
    ]})
    actor = make_unit(0, 1, 0, plugins=["restrained"])
    target = make_unit(1, 2, 0)
    actor["element"], target["element"] = "21", "22"
    table = {"coeffs": {"21": {"22": coefficient}}, "weak": 0.8, "strong": 1.2}
    engine = Engine(make_input([actor, target], restraint=table), {"restrained": plugin},
                    handlers={}, scene_handlers={})
    engine.begin()

    engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:2"], event_damage=10)

    assert engine.resources[0].get("通灵之魂", {"value": 0})["value"] == expected
    assert not matches({"target.restrained": True}, {})


@pytest.mark.parametrize("value", [False, 1, "true"])
def test_target_restrained_condition_only_accepts_true(value):
    with pytest.raises(PluginError, match="target.restrained"):
        load_plugin({"id": "restrained", "name": "克制目标条件", "status": "待验证", "triggers": [
            {"when": "受击后", "if": {"target.restrained": value}, "target": "自身",
             "do": [{"effect": "改阵营资源", "resource": "通灵之魂", "value": 1, "side": "己阵"}]}
        ]})
