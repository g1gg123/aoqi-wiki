"""抵抗之力降级族（fallback）：11 档阈值表 + cost 三分支的定向测试（合成数据）。

契约：`docs/research/2026-11-12-抵抗之力降级族-fallback契约.md`（t1，A 级逐原文核对）。
三形态：replace（换效果）/ params（换数值）/ none（失效）；只有抵抗之力走降级族。
"""
import pytest

from aoqi_sim import stat
from aoqi_sim.clauses import translate
from aoqi_sim.effects import PluginError, validate_effect
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin
from tests.sim.simbuild import make_input, make_unit


def engine(*units, plugins=None):
    return Engine(make_input(list(units)), plugins or {}, handlers={}, scene_handlers={})


def unit(fid, resist=0, team=0, slot=0, **extra):
    u = make_unit(team, fid, slot, **extra)
    u["panel"]["抵抗之力"] = resist
    return u


def plugin(effect, target="自身", when="开战"):
    """一个只在开战（或指定时机）执行一次的触发器；cost 写在效果里。"""
    data = {"id": "p", "name": "p", "status": "待验证", "triggers": [
        {"when": when, "if": {}, "target": target, "do": [effect]}]}
    return {"p": load_plugin(data)}                    # 必须能通过插件校验（返回规范化后的插件）


def statuses(engine_, uid, name):
    return engine_.statuses.get_all(uid, name)


def params_of(engine_, uid, name):
    got = statuses(engine_, uid, name)
    return got[0].params if got else None


# ---------------------------------------------------------------- 11 档阈值表

def test_eleven_tiers_and_family_totals():
    assert stat.RESIST_POWER_TIERS == (12, 33, 44, 66, 88, 100, 132, 165, 176, 200, 264)
    assert len(stat.RESIST_POWER_TIERS) == 11
    assert stat.family_total(stat.FAMILY_BINARY) == 172
    assert stat.family_total(stat.FAMILY_DEGRADE) == 21
    assert stat.family_total(stat.FAMILY_BINARY) + stat.family_total(stat.FAMILY_DEGRADE) == 193


def test_binary_and_degrade_are_listed_separately():
    assert set(stat.tier_counts(stat.FAMILY_BINARY)) == {33, 66, 88, 165, 176, 264}
    assert set(stat.tier_counts(stat.FAMILY_DEGRADE)) == {12, 44, 88, 100, 132, 176, 200}
    # 88 档降级族是 4 处（契约 §3.2 差异 ①：规格 §2.2 写成 2 处是错的）
    assert stat.tier_counts(stat.FAMILY_DEGRADE)[88] == 4
    assert stat.tier_counts(stat.FAMILY_DEGRADE)[176] == 2


def test_tier_table_rows_and_shared_tiers():
    rows = stat.tier_table()
    assert [row[0] for row in rows] == list(stat.RESIST_POWER_TIERS)
    assert [row[0] for row in rows if row[1] and row[2]] == [88, 176]
    assert stat.families_of(88) == (stat.FAMILY_BINARY, stat.FAMILY_DEGRADE)
    assert stat.families_of(33) == (stat.FAMILY_BINARY,)
    assert stat.families_of(132) == (stat.FAMILY_DEGRADE,)


def test_unknown_family_is_rejected():
    with pytest.raises(ValueError):
        stat.tier_counts("other")


# ---------------------------------------------------------------- 校验层

def test_cost_without_fallback_still_validates_as_before():
    validate_effect({"effect": "加状态", "name": "灵力枷锁", "tags": ["灵初", "负面"],
                     "cost": {"kind": "抵抗之力", "value": 264}}, "测试")


def test_cost_with_fallback_validates_in_three_shapes():
    for fallback in ({"type": "none"},
                     {"type": "params", "params": {"value": 0.2}},
                     {"type": "replace", "effects": [{"effect": "改气势", "value": -100}]}):
        validate_effect({"effect": "加状态", "name": "超杀封印", "tags": ["灵初", "负面"],
                         "cost": {"kind": "抵抗之力", "value": 132, "fallback": fallback}}, "测试")


@pytest.mark.parametrize("fallback,message", [
    ({"type": "unknown"}, "fallback 的 type"),
    ({"type": "params"}, "params"),
    ({"type": "replace"}, "effects"),
    ({"type": "none", "effects": [{"effect": "改气势", "value": -100}]}, "none"),
])
def test_bad_fallback_shapes_are_rejected(fallback, message):
    with pytest.raises(PluginError) as error:
        validate_effect({"effect": "加状态", "name": "超杀封印", "tags": ["灵初", "负面"],
                         "cost": {"kind": "抵抗之力", "value": 132, "fallback": fallback}}, "测试")
    assert message in str(error.value)


def test_strengthen_power_must_not_declare_fallback():
    with pytest.raises(PluginError) as error:
        validate_effect({"effect": "加状态", "name": "伤害提升", "tags": ["灵初", "正面"],
                         "cost": {"kind": "强化之力", "value": 100, "fallback": {"type": "none"}}}, "测试")
    assert "抵抗之力" in str(error.value)


def test_vigour_change_cost_rejects_fallback():
    with pytest.raises(PluginError) as error:
        validate_effect({"effect": "改气势", "value": -100,
                         "cost": {"kind": "抵抗之力", "value": 100,
                                  "fallback": {"type": "none"}}}, "测试")
    assert "fallback" in str(error.value)


# ---------------------------------------------------------------- 解析层（三种措辞）

@pytest.mark.parametrize("clause,source,expected", [
    ("出手后，令目标获得[超杀封印]（消耗132点[抵抗之力]，效果降低时变为降低气势100点）", "ultimate",
     {"type": "replace", "effects": [{"effect": "改气势", "value": -100}]}),
    ("出手后，令目标获得[灵力枷锁]（持续1次出手，消耗200点[抵抗之力]，效果降低时变为[超杀封印]）", "ultimate",
     {"type": "replace", "effects": [{"effect": "加状态", "name": "超杀封印", "tags": ["灵初", "负面"],
                                      "max_stacks": 1}]}),
    ("出手前，令目标永久获得[受伤提升·30%]（消耗44点[抵抗之力]，否则效果数值变为20%）", "normal",
     {"type": "params", "params": {"value": 0.2}}),
    ("出手后，令目标降低气势100点（消耗100点[抵抗之力]，效果降低时失效）", "ultimate",
     {"type": "none"}),
    ("出手后，令己阵所有精灵获得[伤害降低·30%]（持续6个敌阵完整回合，对每位目标消耗12点[抵抗之力]，"
     "效果降低时变为[伤害降低·20%]）", "ultimate",
     {"type": "replace", "effects": [{"effect": "加状态", "name": "伤害降低", "tags": ["灵初", "负面"],
                                      "max_stacks": 1, "params": {"value": 0.2}}]}),
])
def test_three_degrade_wordings_parse_into_fallback(clause, source, expected):
    parsed = translate(clause, source, "子句:1")
    assert parsed is not None
    effect = parsed["triggers"][0]["do"][0]
    assert effect["cost"]["fallback"] == expected


def test_binary_wording_keeps_cost_shape_without_fallback():
    parsed = translate("出手后，令目标获得[灵力枷锁]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）",
                       "ultimate", "子句:1")
    assert parsed["triggers"][0]["do"][0]["cost"] == {"kind": "抵抗之力", "value": 264}


def test_strengthen_failure_wording_stays_on_the_old_path():
    parsed = translate("进入战斗时，令己阵所有精灵获得[全伤提升·3000]（需消耗目标100点[强化之力]，否则失效）",
                       "legend", "子句:1")
    effect = parsed["triggers"][0]["do"][0]
    assert effect["cost"] == {"kind": "强化之力", "value": 100}
    assert "fallback" not in effect["cost"]


# ---------------------------------------------------------------- 引擎：三形态

def test_replace_paid_gives_full_effect_and_unpaid_degrades():
    """换效果：付得起 ⇒ [灵力枷锁]；付不起 ⇒ 换 [超杀封印]（原效果不落）。"""
    effect = {"effect": "加状态", "name": "灵力枷锁", "tags": ["灵初", "负面"], "max_stacks": 1,
              "duration": {"unit": "出手", "left": 1},
              "cost": {"kind": "抵抗之力", "value": 200,
                       "fallback": {"type": "replace",
                                    "effects": [{"effect": "加状态", "name": "超杀封印",
                                                 "tags": ["灵初", "负面"], "max_stacks": 1}]}}}
    validate_effect(effect, "测试")
    owner = unit(1, resist=1000, plugins=["p"])
    rich, poor = unit(2, resist=200, team=1, slot=0), unit(3, resist=199, team=1, slot=1)
    e = engine(owner, rich, poor, plugins=plugin(effect, target="敌阵所有精灵"))
    e.begin()
    assert statuses(e, "1:2", "灵力枷锁") and not statuses(e, "1:2", "超杀封印")
    assert e.powers[("1:2", "抵抗之力")] == 0
    assert not statuses(e, "1:3", "灵力枷锁") and statuses(e, "1:3", "超杀封印")
    assert e.powers[("1:3", "抵抗之力")] == 199      # 付不起 ⇒ 不扣点


def test_params_paid_gives_full_value_and_unpaid_lowers_it():
    """换数值：同一状态、参数变小；其余（永久）继承满效果。"""
    effect = {"effect": "加状态", "name": "受伤提升", "tags": ["灵初", "负面"], "max_stacks": 1,
              "params": {"value": 0.3}, "permanent": True,
              "cost": {"kind": "抵抗之力", "value": 44,
                       "fallback": {"type": "params", "params": {"value": 0.2}}}}
    validate_effect(effect, "测试")
    owner = unit(1, resist=1000, plugins=["p"])
    rich, poor = unit(2, resist=44, team=1, slot=0), unit(3, resist=43, team=1, slot=1)
    e = engine(owner, rich, poor, plugins=plugin(effect, target="敌阵所有精灵"))
    e.begin()
    assert params_of(e, "1:2", "受伤提升") == {"value": 0.3}
    assert statuses(e, "1:2", "受伤提升")[0].duration is None        # 永久
    assert params_of(e, "1:3", "受伤提升") == {"value": 0.2}
    assert statuses(e, "1:3", "受伤提升")[0].duration is None        # 时长继承满效果


def test_none_paid_gives_full_effect_and_unpaid_drops_nothing():
    """失效：付不起 ⇒ 什么都不落（与二元族「抵消」同为 skip，但语义来自原文「效果降低时失效」）。"""
    effect = {"effect": "加状态", "name": "超杀封印", "tags": ["灵初", "负面"], "max_stacks": 1,
              "cost": {"kind": "抵抗之力", "value": 132, "fallback": {"type": "none"}}}
    validate_effect(effect, "测试")
    owner = unit(1, resist=1000, plugins=["p"])
    rich, poor = unit(2, resist=132, team=1, slot=0), unit(3, resist=131, team=1, slot=1)
    e = engine(owner, rich, poor, plugins=plugin(effect, target="敌阵所有精灵"))
    e.begin()
    assert statuses(e, "1:2", "超杀封印") and e.powers[("1:2", "抵抗之力")] == 0
    assert not statuses(e, "1:3", "超杀封印") and e.powers[("1:3", "抵抗之力")] == 131


def test_multi_target_pays_and_degrades_per_target():
    """多目标：每个目标独立付点、独立决定是否降级（原文「对每位目标」口径）。"""
    effect = {"effect": "加状态", "name": "伤害降低", "tags": ["灵初", "负面"], "max_stacks": 1,
              "params": {"value": 0.3}, "duration": {"unit": "对方完整回合", "left": 6},
              "cost": {"kind": "抵抗之力", "value": 12,
                       "fallback": {"type": "replace",
                                    "effects": [{"effect": "加状态", "name": "伤害降低",
                                                 "tags": ["灵初", "负面"], "max_stacks": 1,
                                                 "params": {"value": 0.2}}]}}}
    validate_effect(effect, "测试")
    owner = unit(1, resist=1000, plugins=["p"])
    rich, poor, richer = (unit(2, resist=12, team=1, slot=0), unit(3, resist=11, team=1, slot=1),
                         unit(4, resist=30, team=1, slot=2))
    e = engine(owner, rich, poor, richer, plugins=plugin(effect, target="敌阵所有精灵"))
    e.begin()
    assert params_of(e, "1:2", "伤害降低") == {"value": 0.3}
    assert params_of(e, "1:3", "伤害降低") == {"value": 0.2}
    assert params_of(e, "1:4", "伤害降低") == {"value": 0.3}
    assert [e.powers[(uid, "抵抗之力")] for uid in ("1:2", "1:3", "1:4")] == [0, 11, 18]


def test_quantity_status_pays_each_copy_and_degrades_per_copy():
    """按数量加状态：每份各自付点 ⇒ 付不起的那一份按 fallback 处理，其余份照旧。"""
    effect = {"effect": "按数量加状态", "name": "灵盾之种", "tags": ["灵初", "负面"],
              "count_status": "测试标记", "side": "己阵",
              "cost": {"kind": "抵抗之力", "value": 88, "fallback": {"type": "none"}}}
    validate_effect(effect, "测试")
    owner, mate = unit(1, resist=1000, slot=0, plugins=["p"]), unit(2, resist=1000, slot=1)
    poor = unit(3, resist=88, team=1)
    e = engine(owner, mate, poor, plugins=plugin(effect, target="敌阵所有精灵"))
    e.begin()
    for uid in ("0:1", "0:2"):
        e.add_status(uid, __import__("aoqi_sim.status", fromlist=["Status"]).Status("测试标记", "测试"), "测试")
    from aoqi_sim.effects import apply_effect
    apply_effect(e, effect, ["1:3"], {"team": 0, "owner": e.units["0:1"]}, "测试")
    # 两份各付 88 点：第 1 份付得起 ⇒ 发放，第 2 份付不起 ⇒ fallback(none) 不发放
    assert len(statuses(e, "1:3", "灵盾之种")) == 1
    assert e.powers[("1:3", "抵抗之力")] == 0


# ---------------------------------------------------------------- 二元族回归锁

@pytest.mark.parametrize("pool,expect_status,left", [(264, False, 0), (263, True, 263)])
def test_binary_resist_power_regression_lock(pool, expect_status, left):
    """二元族（无 fallback）：付得起 ⇒ 令该效果无效；付不起 ⇒ 整条照常落下。行为与改动前一致。"""
    effect = {"effect": "加状态", "name": "灵力枷锁", "tags": ["灵初", "负面"], "max_stacks": 1,
              "cost": {"kind": "抵抗之力", "value": 264}}
    validate_effect(effect, "测试")
    target = unit(2, resist=pool, team=1)
    e = engine(unit(1, resist=0, plugins=["p"]), target, plugins=plugin(effect, target="敌阵所有精灵"))
    e.begin()
    assert bool(statuses(e, "1:2", "灵力枷锁")) is expect_status
    assert e.powers[("1:2", "抵抗之力")] == left


@pytest.mark.parametrize("pool,expect_status,left", [(100, True, 0), (99, False, 99)])
def test_strengthen_power_regression_lock(pool, expect_status, left):
    """强化之力（无 fallback）：付得起 ⇒ 生效；付不起 ⇒ 失效（不走降级族）。"""
    effect = {"effect": "加状态", "name": "伤害提升", "tags": ["灵初", "正面"], "max_stacks": 1,
              "params": {"value": 0.2}, "cost": {"kind": "强化之力", "value": 100}}
    validate_effect(effect, "测试")
    holder = unit(1, resist=0, plugins=["p"])
    holder["panel"]["强化之力"] = pool
    e = engine(holder, unit(2, team=1), plugins=plugin(effect))
    e.begin()
    assert bool(statuses(e, "0:1", "伤害提升")) is expect_status
    assert e.powers[("0:1", "强化之力")] == left


# ---------------------------------------------------------------- 审查修复锁（第二十二轮 t13）

def test_vigour_change_with_fallback_is_rejected_by_load_plugin():
    """反向锁（R1）：`改气势 + cost + fallback` 必须被 load_plugin 拒掉。

    100 档 2 处（诸葛亮天命技的 else 分支，见实现说明 §8.2）的载体是「改气势」，而改气势的 cost 语义是
    「付得起 ⇒ 不降气势」（二元族方向），与降级族「付不起 ⇒ 失效」**方向相反** ⇒ 当前不可建模，
    且**禁止**用 `改气势 + cost` 手写替代（方向会写反）。这条锁把这个「报错不猜」的行为钉住。
    """
    effect = {"effect": "改气势", "value": -100,
              "cost": {"kind": "抵抗之力", "value": 100, "fallback": {"type": "none"}}}
    with pytest.raises(PluginError) as error:
        validate_effect(effect, "测试")
    assert "fallback" in str(error.value)
    with pytest.raises(PluginError):
        load_plugin({"id": "p", "name": "p", "status": "待验证",
                     "triggers": [{"when": "出手结算后", "if": {}, "target": "目标", "do": [effect]}]})


def test_panel_param_fallback_value_survives_derived_assignment():
    """锁（R2）：派生赋值（panel_param）在 fallback 之后算，降级数值不得被满效果派生值静默覆盖。

    满效果 params.value=0.3、panel_param 按持有者暴击率 15% 重算成 floor(0.15)=0：
    付不起（43 点）⇒ 降级值 0.2 必须盖在派生值之后；付得起（44 点）⇒ 仍按既有语义被派生值覆盖成 0。
    """
    effect = {"effect": "加状态", "name": "受伤提升", "tags": ["灵初", "负面"], "max_stacks": 1,
              "params": {"value": 0.3}, "panel_param": {"stat": "暴击率", "factor": 1.0},
              "cost": {"kind": "抵抗之力", "value": 44,
                       "fallback": {"type": "params", "params": {"value": 0.2}}}}
    validate_effect(effect, "测试")
    for pool, expected in ((44, 0), (43, 0.2)):
        holder = unit(1, resist=1000, plugins=["p"])
        holder["panel"]["暴击率"] = 0.15
        target = unit(2, resist=pool, team=1)
        e = engine(holder, target, plugins=plugin(effect, target="敌阵所有精灵"))
        e.begin()
        assert params_of(e, "1:2", "受伤提升")["value"] == pytest.approx(expected)
        assert e.powers[("1:2", "抵抗之力")] == (0 if pool == 44 else 43)


def test_official_88_clause_still_untranslated_reverse_lock():
    """反向锁（R3）：88 档 2 处（溯光追忆「仅获得[气势之种]」那两处）的官方真句**整句仍未建模**。

    真句「出手前，令目标所在纵列所有存活精灵合计获得3次[气势之种]与[灵盾之种]
    （分别持续1次受击；消耗88点[抵抗之力]，效果降低时变为仅获得[气势之种]）」：
    既有 88 档模式要求「与[灵盾之种]（分别持续1次受击）」紧邻、且不接受降级括号 ⇒ translate 返回 None。
    语义（「仅获得」裁掉哪一个、88 点合付一次还是逐目标付）待 t7 真机裁定，本轮**不猜**。
    """
    clause = ("出手前，令目标所在纵列所有存活精灵合计获得3次[气势之种]与[灵盾之种]"
              "（分别持续1次受击；消耗88点[抵抗之力]，效果降低时变为仅获得[气势之种]）")
    for source in ("ultimate", "normal", "legend"):
        assert translate(clause, source, "子句:1") is None


def test_strengthen_power_failure_wording_stays_out_of_degrade_path():
    """邻族对照锁：`[强化之力] + 效果降低时失效`（8 处）一律不进降级族路径（与 R1 同族的边界）。"""
    clause = ("出手后，令敌阵所有精灵获得[伤害降低·30%]"
              "（消耗110点[强化之力]，效果降低时失效）")
    for source in ("ultimate", "normal", "legend"):
        assert translate(clause, source, "子句:1") is None
