"""通用子句翻译第 1 批：只用用户给出的合成原文构造输入。"""
import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.clauses import translate, translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin, select
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def translated(clause, source):
    plugin, leftovers = translate_partial(clause, source, "子句:batch1")
    if plugin is not None:
        load_plugin(plugin)
    return plugin, leftovers


def trigger(plugin, when=None):
    rows = [item for item in plugin["triggers"] if when is None or item["when"] == when]
    assert rows
    return rows[0]


TIER_CASES = [
    ("ultimate", "出手前，若自身有[龙尊权能]，则根据当前大回合释放超杀的次数获得额外效果：\n第1次：获得3点[战意]", "__UNTRANSLATED__"),
    ("ultimate", "出手前，若自身有[龙尊权能]，则根据当前大回合释放超杀的次数获得额外效果：\n第2次：获得1次[暴击蓄力·100%]", None),
    ("ultimate", "出手前，若自身有[龙尊权能]，则根据当前大回合释放超杀的次数获得额外效果：\n第3次及以后：获得1次[连击]", None),
    ("ultimate", "出手后，根据当前大回合释放超杀的次数获得额外效果：\n第1次：令己阵生命值上限最高的2位精灵获得400点[格挡之力]（可触发3次）与x点灵盾值（x等于目标持有的[格挡之力]乘以5000；可触发3次）", "x点灵盾值"),
    ("ultimate", "出手后，根据当前大回合释放超杀的次数获得额外效果：\n第2次及以上：获得4点通灵之魂", None),
    ("ultimate", "出手前，根据当前大回合释放超杀的次数获得额外效果：\n第1次：令目标所在横排双攻最大值最高的1位精灵获得[灵力迷惑]（目标可消耗264点[抵抗之力]令该效果无效）", None),
    ("ultimate", "出手前，根据当前大回合释放超杀的次数获得额外效果：\n第2次及以上：降低敌阵4点通灵之魂", None),
    ("normal", "出手前，根据当前大回合出手的次数获得额外效果：\n第2次及以上：令攻击目标获得[受伤提升·40%]（目标可消耗88点[抵抗之力]令该效果无效）与[疗愈衰减·45%]", None),
    ("ultimate", "出手前，根据当前大回合出手的次数获得额外效果：\n第2次及以上：令攻击目标获得[受伤提升·40%]（目标可消耗88点[抵抗之力]令该效果无效）与[疗愈衰减·45%]", None),
    ("ultimate", "出手前，根据当前大回合释放超杀的次数获得额外效果：\n第1次：出手后，令目标获得[灵力枷锁]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）", None),
    ("ultimate", "出手前，根据当前大回合释放超杀的次数获得额外效果：\n第2次及以上：令己阵下1位出手的神攻精灵，出手前获得[全伤提升·2500]（持续1次完整出手）", "__UNTRANSLATED__"),
    ("ultimate", "出手前，根据[轮回灵力]的层数获得额外效果：\n2层以上：获得[广域打击·1]（持续1次出手）", None),
    ("ultimate", "出手前，根据[轮回灵力]的层数获得额外效果：\n4层以上：获得[广域打击·1]（持续1次出手）", None),
    ("ultimate", "出手前，根据[轮回灵力]的层数获得额外效果：\n4层以上：令攻击目标获得[疗愈衰减·45%]", None),
]


@pytest.mark.parametrize("source,clause,leftover", TIER_CASES)
def test_tier_clauses_translate_or_leave_only_unknown_action(source, clause, leftover):
    plugin, rest = translated(clause, source)
    if leftover == "__UNTRANSLATED__":
        assert plugin is None
        assert rest == [clause]
    elif leftover:
        assert plugin is not None
        assert any(leftover in item for item in rest)
    else:
        assert plugin is not None
        assert rest == []
    if "[集中·全体]（自身生命值低于生命值上限的50%时移除）" in clause:
        assert "按永久状态处理" in plugin["note"]


def test_tier_trigger_shapes_include_current_action_and_status_thresholds():
    plugin, rest = translated(TIER_CASES[1][1], "ultimate")
    assert plugin is not None and rest == []
    row = trigger(plugin, "出手前")
    assert row["if"]["owner.actions_round_eq"] == {"eq": 2, "skill_kind": "ultimate"}
    assert row["do"] == [{"effect": "加状态", "name": "暴击蓄力", "tags": ["灵初", "正面"],
                          "max_stacks": 1, "params": {"value": 1.0}, "charges": 1}]

    plugin, rest = translated(TIER_CASES[2][1], "ultimate")
    assert plugin is not None and rest == []
    row = trigger(plugin, "出手前")
    assert row["if"]["owner.actions_round_gte"] == {"gte": 3, "skill_kind": "ultimate"}
    assert row["do"] == [{"effect": "额外出手", "kind": "连击", "times": 1}]

    plugin, rest = translated(TIER_CASES[7][1], "normal")
    assert plugin is not None and rest == []
    row = trigger(plugin, "出手前")
    assert row["if"]["owner.actions_round_gte"] == {"gte": 2, "skill_kind": "all"}
    assert row["if"]["skill.kind"] == "normal"

    plugin, rest = translated(TIER_CASES[11][1], "ultimate")
    assert plugin is not None and rest == []
    assert trigger(plugin)["if"]["owner.counter_gte"] == {"name": "轮回灵力", "value": 2}


CLAUSE_CASES = [
    ("ultimate", "出手前，获得1次[暴击蓄力·50%]（若己阵所有带有[因缘果报]的精灵都死亡，则强化至100%）", "若己阵所有带有[因缘果报]的精灵都死亡"),
    ("ultimate", "出手前，获得[广域打击·1]（持续1次出手，仅触发1次）", None),
    ("ultimate", "出手后，获得2次[连携]", None),
    ("legend", "进入战斗时，若自身基础暴击率大于等于140%，则获得2次[暴击蓄力·100%]", None),
    ("legend", "前3个大回合开始时，获得1次[暴击蓄力·300%]，令自身拥有的灵盾值提升至200万点", "令自身拥有的灵盾值提升至200万点"),
    ("ultimate", "出手前，令自身获得[暴击蓄力·100%]，若己阵拥有的[闪避灵力]大于等于400点，则额外令自身的赋能目标获得1次[连携]", "赋能目标"),
    ("ultimate", "出手后，令敌阵生命值最少的2位精灵受到自身75%双攻最大值的毁灭伤害", None),
    ("ultimate", "出手后，令目标同横排所有存活精灵合计受到自身300%双攻最大值的毁灭伤害", None),
    ("ultimate", "出手后，令攻击目标所在横排精灵合计受到自身300%双攻最大值的毁灭伤害", None),
    ("ultimate", "出手后，令目标与目标身后且相邻1位精灵降低气势100点（目标可消耗165点[抵抗之力]令该效果无效）", None),
    ("legend", "攻击后，令目标降低气势100点（目标可消耗165点[抵抗之力]令该效果无效；每个大回合仅触发1次）", None),
    ("legend", "进入战斗时，令敌阵同横排站位靠前的2位精灵降低气势100点（目标可消耗165点[抵抗之力]令该效果无效）", None),
    ("legend", "前3个大回合开始时，令敌阵同横排站位最前的1位精灵降低气势100点（目标可消耗165点[抵抗之力]令该效果无效）、获得[疗愈衰减·60%]", None),
    ("ultimate", "出手前，移除攻击目标400点[格挡之力]", None),
    ("ultimate", "出手后，令目标降低气势100点（目标可消耗165点[抵抗之力]令该效果无效），并令己阵在每个己阵完整回合结束后获得200点[闪避灵力]（持续3个完整回合，可触发3次）", "每个己阵完整回合结束后获得200点[闪避灵力]"),
    ("ultimate", "出手后，令己阵在每个己阵完整回合结束后获得400点[闪避灵力]（持续3个完整回合，可触发3次）", "__UNTRANSLATED__"),
    ("legend", "己阵与敌阵精灵死亡后，令灵初正理获得1点[轮回灵力]（每位精灵仅触发1次）", None),
    ("ultimate", "出手后，获得自身100%基础生命值上限的灵盾值、获得[集中·全体]（自身生命值低于生命值上限的50%时移除）（上述所有效果可触发3次）", None),
    ("ultimate", "出手前，获得[瞬杀]（持续1次攻击）", None),
    ("ultimate", "出手后，恢复自身100%基础生命值上限的生命值、获得400点[格挡之力]（上述所有效果可触发3次）", None),
    ("ultimate", "出手后，获得自身基础生命值上限30%的灵盾值（可触发3次）", None),
    ("legend", "进入战斗时，获得自身基础生命值上限60%的灵盾值", None),
    ("ultimate", "出手后，令自身与同横排生命值最低1位其他精灵获得自身50%基础生命值上限的灵盾值、400点[格挡之力]（可触发3次）", None),
    ("ultimate", "出手后，获得自身100%基础生命值上限的灵盾值与1次[钥启神光]（可触发3次）", "钥启神光"),
    ("ultimate", "出手后，获得自身250%基础生命值上限的灵盾值、[集中·纵向]与[沉梦初醒]（上述所有效果可触发3次）", "沉梦初醒"),
    ("ultimate", "出手后，令自身获得自身30%基础生命值上限的灵盾值（可触发3次；首次触发时额外令己阵生命值最低的1位存活精灵获得自身30%基础生命值上限的灵盾值）", "首次触发时额外"),
    ("ultimate", "出手后，令自身获得自身50%基础生命值上限的灵盾（可触发3次）", None),
    ("ultimate", "出手后，并令自身获得自身50%基础生命值上限的灵盾", None),
    ("ultimate", "出手后，获得[免疫]，然后优先选择己阵生命值上限最高1位且死亡的精灵，令其恢复自身75%基础生命值上限的生命值（可触发3次），并获得[免疫]（持续1次受击，可触发3次）", "优先选择己阵生命值上限最高1位且死亡的精灵"),
    ("legend", "进入战斗时，令敌阵首位精灵获得[灵力枷锁]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）", None),
    ("legend", "进入战斗时，令敌阵与自身站位相同的精灵获得[命运审判]和[灵力枷锁]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）", "命运审判"),
]


@pytest.mark.parametrize("source,clause,leftover", CLAUSE_CASES)
def test_original_clauses_translate_or_retain_unmodeled_fragment(source, clause, leftover):
    plugin, rest = translated(clause, source)
    if leftover == "__UNTRANSLATED__":
        assert plugin is None
        assert rest == [clause]
        return
    assert plugin is not None
    if leftover:
        assert any(leftover in item for item in rest)
    else:
        assert rest == []


def test_key_translations_have_expected_trigger_shapes():
    plugin = translate("出手后，获得2次[连携]", "ultimate", "子句:batch1")
    assert plugin is not None
    effect = trigger(plugin, "出手结算后")["do"][0]
    assert effect == {"effect": "额外出手", "kind": "连携", "times": 2}

    plugin = translate("出手后，令敌阵生命值最少的2位精灵受到自身75%双攻最大值的毁灭伤害",
                       "ultimate", "子句:batch1")
    assert plugin["triggers"][0]["target"] == "敌阵生命值最低2位"
    assert plugin["triggers"][0]["do"] == [{"effect": "毁灭伤害", "rate": 0.75}]

    plugin = translate("攻击后，令目标降低气势100点（目标可消耗165点[抵抗之力]令该效果无效；每个大回合仅触发1次）",
                       "legend", "子句:batch1")
    assert plugin["triggers"][0]["when"] == "受击后"
    assert plugin["triggers"][0]["limit"] == {"per_round": 1}
    assert plugin["triggers"][0]["do"][0]["cost"] == {"kind": "抵抗之力", "value": 165}


def _condition_plugin(condition):
    return load_plugin({"id": "batch1.cond", "name": "合成测试", "status": "待验证",
                        "triggers": [{"when": "出手前", "if": {"actor.is_owner": True, **condition},
                                      "target": "自身",
                                      "do": [{"effect": "改计数", "name": "条件次数", "value": 1}]}]})


def test_actions_round_eq_counts_current_action_and_ultimate_kind():
    plugin = _condition_plugin({"owner.actions_round_eq": 2})
    owner = make_unit(0, 1, 0, hp=100000, plugins=["batch1.cond"])
    enemy = make_unit(1, 2, 0, hp=10 ** 9)
    engine = Engine(make_input([owner, enemy]), {"batch1.cond": plugin}, handlers={}, scene_handlers={})
    engine.begin()

    for _ in range(2):
        engine.execute(engine.units["0:1"], "normal", owner["skills"]["normal"], targets=["1:2"])

    assert engine.counter("0:1", "条件次数") == 1

    ult = _condition_plugin({"owner.actions_round_eq": {"eq": 1, "skill_kind": "ultimate"}})
    owner["plugins"] = ["batch1.cond"]
    engine = Engine(make_input([owner, enemy]), {"batch1.cond": ult}, handlers={}, scene_handlers={})
    engine.begin()
    engine.execute(engine.units["0:1"], "ultimate", owner["skills"]["ultimate"], targets=["1:2"])
    assert engine.counter("0:1", "条件次数") == 1


def test_base_crit_condition_reads_opening_panel_only():
    plugin = load_plugin({"id": "batch1.crit", "name": "合成测试", "status": "待验证",
                         "triggers": [{"when": "开战", "if": {"owner.base_crit_gte": 1.4},
                                       "target": "自身",
                                       "do": [{"effect": "改计数", "name": "条件次数", "value": 1}]}]})
    for rate, expected in ((1.4, 1), (1.399, 0)):
        owner = make_unit(0, 1, 0, plugins=["batch1.crit"])
        owner["panel"]["暴击率"] = rate
        enemy = make_unit(1, 2, 0)
        engine = Engine(make_input([owner, enemy]), {"batch1.crit": plugin}, handlers={}, scene_handlers={})
        engine.begin()
        assert engine.counter("0:1", "条件次数") == expected


def test_new_selectors_filter_and_sort_live_units_by_the_requested_relation():
    owner = make_unit(0, 1, 4)
    allies = [make_unit(0, 2, 1, hp=100), make_unit(0, 3, 7, hp=100)]
    enemies = [make_unit(1, 4, 1, hp=100), make_unit(1, 5, 4, hp=200),
               make_unit(1, 6, 7, hp=50), make_unit(1, 7, 2, hp=300)]
    engine = Engine(make_input([owner] + allies + enemies), {}, handlers={}, scene_handlers={})
    engine.begin()
    engine.units["1:6"].alive = False
    ctx = {"owner": engine.units["0:1"], "target": engine.units["1:4"], "team": 0,
           "actor": engine.units["0:1"], "statuses": engine.statuses}
    units = engine.units

    assert select("敌阵生命值最低2位", {}, ctx, units) == ["1:4", "1:5"]
    assert select("目标同横排存活单位", {}, ctx, units) == ["1:4", "1:5"]
    assert select("敌阵首位", {}, ctx, units) == ["1:4"]
    assert select("敌阵与自身同站位", {}, ctx, units) == ["1:5"]
    assert select("目标与身后相邻1位", {}, ctx, units) == ["1:4", "1:5"]
    assert select("自身与己阵同行生命值最低其他1位", {}, ctx, units) == ["0:1", "0:2"]
    assert select("敌阵同横排站位靠前2位", {}, ctx, units) == ["1:4", "1:5"]
    assert select("己阵生命值上限最高2位", {}, ctx, units) == ["0:1", "0:2"]


def test_destroy_rate_total_is_split_across_actual_selected_targets():
    plugin = load_plugin({"id": "batch1.destroy", "name": "合成测试", "status": "待验证",
                          "triggers": [{"when": "出手结算后", "target": "目标同横排存活单位",
                                        "do": [{"effect": "毁灭伤害", "rate": 3.0, "split_total": True}]}]})
    owner = make_unit(0, 1, 0, hp=10 ** 9, pa=1000, ma=100, plugins=["batch1.destroy"])
    targets = [make_unit(1, 2, 0, hp=10 ** 9), make_unit(1, 3, 3, hp=10 ** 9)]
    engine = Engine(make_input([owner] + targets), {"batch1.destroy": plugin}, handlers={}, scene_handlers={})
    engine.begin()
    engine.fire("出手结算后", actor=engine.units["0:1"], target=engine.units["1:2"])
    hits = [event for event in engine.log if event.get("damage_type") == "毁灭"]
    assert [event["value"] for event in hits] == [1500, 1500]
    assert sum(event["value"] for event in hits) == 3000


def test_critical_charge_consumes_one_highest_value_per_action():
    owner = make_unit(0, 1, 0, hp=10 ** 9, pa=600, ma=100, plugins=[])
    enemy = make_unit(1, 2, 0, hp=10 ** 9)
    engine = Engine(make_input([owner, enemy]), {}, handlers={}, scene_handlers={})
    engine.begin()
    engine.add_status("0:1", Status("暴击蓄力", "低值", charges=2,
                                    params={"value": 0.2}), "测试")
    engine.add_status("0:1", Status("暴击蓄力", "高值", charges=2,
                                    params={"value": 1.0}), "测试")

    engine.execute(engine.units["0:1"], "normal", owner["skills"]["normal"], targets=["1:2"])

    assert engine.statuses.get_source("0:1", "暴击蓄力", "高值").charges == 1
    assert engine.statuses.get_source("0:1", "暴击蓄力", "低值").charges == 2
    assert [item for item in engine.log if item.get("type") == "伤害"][-1]["critical"] is True


def test_reincarnation_counter_increments_once_for_each_distinct_dead_unit():
    plugin = load_plugin(translate("己阵与敌阵精灵死亡后，令灵初正理获得1点[轮回灵力]（每位精灵仅触发1次）",
                                   "legend", "batch1.reincarnation"))
    assert plugin is not None
    owner = make_unit(0, 1, 0, hp=100000, plugins=["batch1.reincarnation"])
    first = make_unit(1, 2, 0, hp=10)
    second = make_unit(1, 3, 1, hp=10)
    engine = Engine(make_input([owner, first, second]), {plugin["id"]: plugin}, handlers={}, scene_handlers={})
    engine.begin()
    engine.halt_on_end = False

    engine.destroy("0:1", "1:2", 100, "测试")
    engine.revive("1:2", 10, "测试复生")
    engine.destroy("0:1", "1:2", 100, "再次击杀")
    engine.destroy("0:1", "1:3", 100, "另一个单位死亡")

    assert engine.counter("0:1", "轮回灵力") == 2


def test_assemble_carries_tier_header_to_following_split_clauses():
    owner = make_unit(0, 1, 0)
    owner["race_id"] = 6984
    owner["skills"]["ultimate"]["clauses"] = [
        "出手前，若自身有[龙尊权能]，则根据当前大回合释放超杀的次数获得额外效果：\n第1次：获得3点[战意]",
        "第2次：获得1次[暴击蓄力·100%]",
        "第3次及以后：获得1次[连击]",
    ]
    unmodeled = assemble_unit(owner, "", (), ())

    assert len(owner["plugins"]) == 2
    assert any("3点[战意]" in item for item in unmodeled["clauses"])
    assert any("暴击蓄力" in str(item) for item in owner["plugins"])


def test_assemble_does_not_leave_a_split_tier_header_as_unmodeled():
    owner = make_unit(0, 1, 0)
    owner["race_id"] = 6862
    owner["skills"]["ultimate"]["clauses"] = [
        "出手前，根据[轮回灵力]的层数获得额外效果：",
        "4层以上：令攻击目标获得[疗愈衰减·45%]",
    ]

    unmodeled = assemble_unit(owner, "", (), ())
    inline = [item["plugin"] for item in owner["plugins"]
              if isinstance(item, dict) and "plugin" in item]

    assert unmodeled["clauses"] == []
    assert len(inline) == 1
    row = inline[0]["triggers"][0]
    assert row["if"]["owner.counter_gte"] == {"name": "轮回灵力", "value": 4}
    assert row["target"] == "目标"
