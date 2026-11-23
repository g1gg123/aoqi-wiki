"""抵抗之力降级族（fallback）：11 档阈值表 + cost 三分支的定向测试（合成数据）。

契约：`docs/research/2026-11-12-抵抗之力降级族-fallback契约.md`（t1，A 级逐原文核对）。
三形态：replace（换效果）/ params（换数值）/ none（失效）；只有抵抗之力走降级族。
"""
import json
from pathlib import Path
import re

import pytest

from aoqi_sim import stat
from aoqi_sim.clauses import translate
from aoqi_sim.effects import PluginError, apply_effect, validate_effect
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin
from aoqi_sim.skills import parse_skill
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


REPO_ROOT = Path(__file__).resolve().parents[2]


def _walk_cost(value):
    """递归收集带 cost 的效果积木（插件 -> triggers -> do -> fallback.effects）。"""
    if isinstance(value, dict):
        if isinstance(value.get("cost"), dict):
            yield value
        for nested in value.values():
            for item in _walk_cost(nested):
                yield item
    elif isinstance(value, list):
        for nested in value:
            for item in _walk_cost(nested):
                yield item


def _clean_desc(desc):
    """AS 描述里的 <br> 视作分句，其余 HTML 标签去掉（与 scan_21.py 同口径）。"""
    return re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "；", desc, flags=re.I))


def _official_cost_effects(desc, source, plugin_id="official"):
    """parse_skill -> translate -> load_plugin 往返，返回该技能原文里的 cost 宿主积木。"""
    out = []
    parsed = parse_skill(_clean_desc(desc))
    for clause in parsed["clauses"]:
        plugin = translate(clause, source, plugin_id)
        if plugin is None:
            continue
        load_plugin(plugin)          # 反向锁：原文翻译结果必须能过插件校验
        out.extend(_walk_cost(plugin["triggers"]))
    return out


def _official_88_effects(desc, source="ultimate"):
    """88 档原文 -> 插件 -> 两条分配状态积木（气势之种在前、灵盾之种在后）。"""
    parsed = parse_skill(_clean_desc(desc))
    clause = next(text for text in parsed["clauses"] if "气势之种" in text)
    plugin = translate(clause, source, "official.88")
    assert plugin is not None
    load_plugin(plugin)
    effects = [effect for trigger in plugin["triggers"] for effect in trigger["do"]
               if effect.get("effect") == "分配状态"]
    assert [effect["name"] for effect in effects] == ["气势之种", "灵盾之种"]
    return plugin, effects


def _run_official_88(effects, target_uid, target_resist, other_resist=1000):
    owner = unit(1, resist=1000, slot=0)
    foes = [unit(2, resist=other_resist, team=1, slot=0),
            unit(3, resist=other_resist, team=1, slot=3),
            unit(4, resist=other_resist, team=1, slot=6)]
    for foe in foes:
        if foe["uid"] == target_uid:
            foe["panel"]["抵抗之力"] = target_resist
    e = engine(owner, *foes)
    e.begin()
    ctx = {"team": 0, "owner": e.units["0:1"], "target": e.units[target_uid]}
    for effect in effects:
        apply_effect(e, effect, [foe["uid"] for foe in foes], ctx, "官方88档")
    return e


def _total_charges(engine_, uid, name):
    return sum(status.charges or 1 for status in statuses(engine_, uid, name))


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


OFFICIAL_DESCS = {
    206951: ("<font color='#00FFFF'>攻击1位精灵，造成200%攻击伤害；<br>出手后，令自身获得[连击]，"
             "令目标同横排气势最高的1位存活精灵获得[超杀封印]（持续1次出手，消耗132点[抵抗之力]，"
             "效果降低时变为降低气势100点）（上述所有效果仅触发1次）</font>"),
    926949: ("1.拥有[灵初被动]；<br>2.进入战斗时，获得200点[格挡之力]（若自身同横排没有使用其他精灵，"
             "则额外获得400点[格挡之力]）；<br>3.进入战斗时，若己阵使用的首位精灵的极限战斗力大于敌阵"
             "使用的首位精灵，则令敌阵首位精灵获得[灵力枷锁]（持续1次出手，消耗200点[抵抗之力]，"
             "效果降低时变为[超杀封印]），否则令敌阵首位精灵降低气势100点（消耗100点[抵抗之力]，"
             "效果降低时失效）；"),
    207018: ("<font color='#00FFFF'>出手前，令神攻目标获得[灵力迷惑]（持续1次完整出手；消耗200点"
             "[抵抗之力]，效果降低时变为[超杀封印]），令非神攻目标获得[受伤提升·150%]（持续2次受击；"
             "消耗176点[抵抗之力]，效果降低时变为[受伤提升·60%]）；<br>攻击1位精灵，造成200%攻击伤害</font>"),
    207019: ("<font color='#00FFFF'>出手前，令目标所在纵列所有存活精灵合计获得3次[气势之种]与"
             "[灵盾之种]（分别持续1次受击；消耗88点[抵抗之力]，效果降低时变为仅获得[气势之种]）；"
             "<br>攻击1位精灵，造成400%攻击伤害</font>"),
    927022: ("1.拥有[灵初被动]；<br>2.受到伤害后，永久获得[固伤提升·450]（可触发3次）；<br>"
             "3.前3个大回合开始时，献祭自身50万点生命值令敌阵使用的精灵中存活且极限战斗力最低的1位"
             "获得[灵力枷锁]（持续1次出手，消耗200点[抵抗之力]，效果降低时变为[超杀封印]）；"),
    927416: ("1.拥有[灵初被动]；<br>2.攻击带有灵初负面的精灵后，令目标受到自身25%双攻最大值的毁灭伤害；"
             "<br>3.获得[幻梦成真]后，令敌阵同横排的首位精灵获得[热血焚火]（持续3个己阵完整回合）与"
             "[灵力枷锁]（持续1次出手，消耗200点[抵抗之力]，效果降低时变为[超杀封印]）；"),
    207414: ("<font color='#00FFFF'>出手前，令目标永久获得[受伤提升·30%]（消耗44点[抵抗之力]，"
             "否则效果数值变为20%）；<br>攻击1位精灵，造成150%攻击伤害；<br>出手后，获得[连击]</font>"),
    207415: ("<font color='#00FFFF'>攻击1位精灵，造成200%攻击伤害；<br>出手后，令敌阵所有精灵获得"
             "[伤害降低·30%]（持续6个敌阵完整回合；对每位目标消耗12点[抵抗之力]，效果降低时变为"
             "[伤害降低·20%]）</font>"),
    207419: ("<font color='#00FFFF'>攻击1位精灵，造成200%攻击伤害；<br>出手后，令目标获得[超杀封印]"
             "（持续1次出手，消耗132点[抵抗之力]，效果降低时变为降低气势100点）</font>"),
    107414: ("<font color='#00FFFF'>出手前，令目标永久获得[受伤提升·30%]（消耗44点[抵抗之力]，"
             "否则效果数值变为20%）；<br>攻击1位精灵，造成150%攻击伤害；<br>出手后，获得[连击]</font>"),
    207424: ("<font color='#00FFFF'>攻击1位精灵，造成200%攻击伤害；<br>出手后，令自身获得[连击]，"
             "令目标同横排气势最高的1位存活精灵获得[超杀封印]（持续1次出手，消耗132点[抵抗之力]，"
             "效果降低时变为降低气势100点；可触发3次）</font>"),
    207425: ("<font color='#00FFFF'>出手前，令目标获得[集中·全体]（死亡时移除）、[疗愈衰减·75%]，"
             "并永久获得[受伤提升·40%]（消耗88点[抵抗之力]，效果降低时变为[受伤提升·20%]）"
             "（上述所有效果仅触发1次；若敌阵与自身同站位的精灵存活，则改为令该精灵获得上述效果）；"
             "<br>攻击1位精灵，造成400%攻击伤害</font>"),
    207428: ("<font color='#00FFFF'>出手前，令神攻目标获得[灵力迷惑]（持续1次完整出手；消耗200点"
             "[抵抗之力]，效果降低时变为[超杀封印]），令非神攻目标获得[受伤提升·150%]（持续2次受击；"
             "消耗176点[抵抗之力]，效果降低时变为[受伤提升·60%]）；<br>攻击1位精灵，造成200%攻击伤害</font>"),
    207429: ("<font color='#00FFFF'>出手前，令目标所在纵列所有存活精灵合计获得3次[气势之种]与"
             "[灵盾之种]（分别持续1次受击；消耗88点[抵抗之力]，效果降低时变为仅获得[气势之种]）；"
             "<br>攻击1位精灵，造成400%攻击伤害</font>"),
    927425: ("1.拥有[灵初被动]；<br>2.攻击带有灵初负面的精灵后，降低敌阵1点通灵之魂；<br>"
             "3.进入战斗时，令敌阵与自身同站位的精灵获得[集中·全体]（死亡时移除）、[疗愈衰减·75%]，"
             "并永久获得[受伤提升·40%]（消耗88点[抵抗之力]，效果降低时变为[受伤提升·20%]）；"),
    927426: ("1.拥有[灵初被动]；<br>2.获得[固伤提升·1200]；<br>3.前3个大回合开始时，献祭自身50万点"
             "生命值令敌阵使用的精灵中存活且极限战斗力最低的1位获得[灵力枷锁]（持续1次出手，"
             "消耗200点[抵抗之力]，效果降低时变为[超杀封印]）；"),
    927427: ("1.拥有[灵初被动]；<br>2.进入战斗时，获得200点[格挡之力]（若自身同横排没有使用其他精灵，"
             "则额外获得400点[格挡之力]）；<br>3.进入战斗时，若己阵使用的首位精灵的极限战斗力大于敌阵"
             "使用的首位精灵，则令敌阵首位精灵获得[灵力枷锁]（持续1次出手，消耗200点[抵抗之力]，"
             "效果降低时变为[超杀封印]），否则令敌阵首位精灵降低气势100点（消耗100点[抵抗之力]，"
             "效果降低时失效）；"),
}

# 17 处可直接建模：12×1、44×2、88 换数值×2、132×3、176×2、200×7。
DIRECT_COST_SITES = [
    (206951, "ultimate", 132, "replace"),
    (207415, "ultimate", 12, "replace"),
    (207414, "normal", 44, "params"),
    (107414, "normal", 44, "params"),
    (207425, "ultimate", 88, "replace"),
    (927425, "legend", 88, "replace"),
    (207419, "ultimate", 132, "replace"),
    (207424, "ultimate", 132, "replace"),
    (207018, "ultimate", 176, "replace"),
    (207428, "ultimate", 176, "replace"),
    (926949, "legend", 200, "replace"),
    (207018, "ultimate", 200, "replace"),
    (927022, "legend", 200, "replace"),
    (927416, "legend", 200, "replace"),
    (207428, "ultimate", 200, "replace"),
    (927426, "legend", 200, "replace"),
    (927427, "legend", 200, "replace"),
]


@pytest.mark.parametrize("skill_id,source,tier,fallback_type", DIRECT_COST_SITES)
def test_every_direct_official_site_roundtrips_to_cost_fallback(skill_id, source, tier, fallback_type):
    """17 处可直接建模站点：parse_skill -> translate -> load_plugin -> cost.fallback。"""
    costs = [effect["cost"] for effect in _official_cost_effects(OFFICIAL_DESCS[skill_id], source)]
    matches = [cost for cost in costs if cost["value"] == tier]
    assert matches, "技能 %s 未翻出 %s 档 cost；实际 %r" % (skill_id, tier, costs)
    assert any(cost.get("fallback", {}).get("type") == fallback_type for cost in matches)


def test_official_207424_local_trigger_limit_stays_on_status():
    """「降低气势100点；可触发3次」的次数只约束[超杀封印]，不能被同句[连击]放大成整句限制。"""
    parsed = parse_skill(_clean_desc(OFFICIAL_DESCS[207424]))
    clause = next(text for text in parsed["clauses"] if "超杀封印" in text)
    plugin = translate(clause, "ultimate", "official.207424")
    assert plugin is not None
    load_plugin(plugin)
    trigger = next(item for item in plugin["triggers"]
                   if any(effect.get("name") == "超杀封印" for effect in item["do"]))
    assert trigger["limit"] == {"per_battle": 3}
    assert not any(effect.get("effect") == "额外出手" for effect in trigger["do"])


@pytest.mark.parametrize("skill_id", [926949, 927427])
def test_zhuge_100_branch_never_generates_vigour_cost(skill_id):
    """100 档 else 分支不可建模：不得生成 `改气势 + cost`，也不得生成 100 档 cost。"""
    costs = [effect["cost"] for effect in _official_cost_effects(OFFICIAL_DESCS[skill_id], "legend")]
    assert [cost["value"] for cost in costs] == [200]
    assert not any(effect.get("effect") == "改气势" and "cost" in effect
                   for effect in _official_cost_effects(OFFICIAL_DESCS[skill_id], "legend"))


def test_official_88_cost_is_only_on_shield_seed_and_pays_once():
    """88 档：cost 只挂[灵盾之种]；[气势之种]无 cost（付不起时仍发 3 次）。"""
    _, effects = _official_88_effects(OFFICIAL_DESCS[207019])
    assert effects[0]["name"] == "气势之种" and "cost" not in effects[0]
    assert effects[1]["cost"] == {"kind": "抵抗之力", "value": 88,
                                  "fallback": {"type": "none"}}


def test_official_88_three_targets_pays_target_once_and_grants_full_column():
    """3 目标纵列：受击目标 88 点付一次，全列合计各 3 次；队友/施放者不扣。"""
    _, effects = _official_88_effects(OFFICIAL_DESCS[207019])
    e = _run_official_88(effects, "1:3", target_resist=88, other_resist=1000)
    assert e.powers[("1:3", "抵抗之力")] == 0
    assert e.powers[("1:2", "抵抗之力")] == 1000
    assert e.powers[("1:4", "抵抗之力")] == 1000
    assert e.powers[("0:1", "抵抗之力")] == 1000
    assert sum(_total_charges(e, uid, "气势之种") for uid in ("1:2", "1:3", "1:4")) == 3
    assert sum(_total_charges(e, uid, "灵盾之种") for uid in ("1:2", "1:3", "1:4")) == 3
    assert [_total_charges(e, uid, "气势之种") for uid in ("1:2", "1:3", "1:4")] == [1, 1, 1]
    assert [_total_charges(e, uid, "灵盾之种") for uid in ("1:2", "1:3", "1:4")] == [1, 1, 1]


def test_official_88_poor_target_pays_nothing_and_gets_only_vigour_seeds():
    """受击目标 87：即使队友/施放者 1000，也一点不扣，只发 3 次气势之种、灵盾之种为 0。"""
    _, effects = _official_88_effects(OFFICIAL_DESCS[207429])
    e = _run_official_88(effects, "1:3", target_resist=87, other_resist=1000)
    assert [e.powers[(uid, "抵抗之力")] for uid in ("1:2", "1:3", "1:4")] == [1000, 87, 1000]
    assert sum(_total_charges(e, uid, "气势之种") for uid in ("1:2", "1:3", "1:4")) == 3
    assert sum(_total_charges(e, uid, "灵盾之种") for uid in ("1:2", "1:3", "1:4")) == 0


@pytest.mark.parametrize("target_uid,target_resist,expected", [
    ("1:2", 88, [3]),
    ("1:3", 88, [2, 1]),
])
def test_official_88_one_or_two_targets_keep_total_three(target_uid, target_resist, expected):
    """1 目标 3 份、2 目标 2/1；付款方仍是 ctx.target，整句只扣一次 88。"""
    _, effects = _official_88_effects(OFFICIAL_DESCS[207019])
    if target_uid == "1:2":
        e = engine(unit(1, resist=1000), unit(2, resist=target_resist, team=1, slot=0))
        e.begin()
        ctx = {"team": 0, "owner": e.units["0:1"], "target": e.units["1:2"]}
        for effect in effects:
            apply_effect(e, effect, ["1:2"], ctx, "官方88档")
        assert e.powers[("1:2", "抵抗之力")] == 0
        assert [_total_charges(e, "1:2", "气势之种")] == expected
        assert [_total_charges(e, "1:2", "灵盾之种")] == expected
    else:
        e = engine(unit(1, resist=1000), unit(2, resist=0, team=1, slot=0),
                   unit(3, resist=target_resist, team=1, slot=3))
        e.begin()
        ctx = {"team": 0, "owner": e.units["0:1"], "target": e.units["1:3"]}
        for effect in effects:
            apply_effect(e, effect, ["1:2", "1:3"], ctx, "官方88档")
        assert e.powers[("1:3", "抵抗之力")] == 0
        assert [_total_charges(e, uid, "气势之种") for uid in ("1:2", "1:3")] == expected
        assert [_total_charges(e, uid, "灵盾之种") for uid in ("1:2", "1:3")] == expected


def test_official_88_without_cost_bracket_keeps_old_plugin_shape():
    """不带降级括号的旧 88 站点：两条分配状态都没有 cost（8 处旧站点逐位不变的代表锁）。"""
    old = ("出手前，令目标所在纵列所有存活精灵合计获得3次[气势之种]与[灵盾之种]"
           "（分别持续1次受击）")
    _, effects = _official_88_effects(old)
    assert all("cost" not in effect for effect in effects)
    assert [effect["count"] for effect in effects] == [3, 3]


def test_all_existing_plugin_cost_sites_still_load_without_fallback():
    """plugins/ 既有 cost 站点全部可加载，且不得被本轮改动塞进 fallback。

    2026-11-23（审查 F5 登记的放宽）：数量断言由 == 17 放宽为 >= 17 —— F19 起并行新增了
    抵抗之力 cost 站点（507688 两轴、507549 等），写死数量会按批次反复失配；本锁的原意是
    「每个 cost 站点都不带 fallback 降级族」，这一条仍逐条断言（见函数体最后一行）。
    登记处：docs/research/2026-11-23-20261120批次-验收.md 的 §4.1。"""
    sites = []
    for path in sorted((REPO_ROOT / "plugins").rglob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        load_plugin(data, str(path))       # 每个既有插件都必须仍能通过校验
        sites.extend(_walk_cost(data))
    # 2026-11-23（F19）：本轮并行新增了若干 cost 站点（507688 的抵抗之力 165 两轴、507549 的 176 等），
    # 数量会随插件批次增长；这条锁的原意是「既有站点都不带 fallback 降级族」，数量改成下界。
    assert len(sites) >= 17
    assert all("fallback" not in effect["cost"] for effect in sites)


def test_strengthen_power_failure_wording_stays_out_of_degrade_path():
    """邻族对照锁：`[强化之力] + 效果降低时失效`（8 处）一律不进降级族路径（与 R1 同族的边界）。"""
    clause = ("出手后，令敌阵所有精灵获得[伤害降低·30%]"
              "（消耗110点[强化之力]，效果降低时失效）")
    for source in ("ultimate", "normal", "legend"):
        assert translate(clause, source, "子句:1") is None
