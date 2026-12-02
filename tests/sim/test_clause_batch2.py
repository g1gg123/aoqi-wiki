"""通用子句翻译第 2 批：全部使用用户给出的合成原文。"""
import pytest

from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin, matches, select
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def translated(clause, source):
    plugin, leftovers = translate_partial(clause, source, "子句:batch2")
    if plugin is not None:
        plugin = load_plugin(plugin)
    return plugin, leftovers


TIMING_CASES = [
    ("legend", "首次死亡后，令自身恢复自身30%基础生命值上限的生命值，并获得[隐身]（持续1个完整回合）", True),
    ("legend", "首次受到攻击后，令目标获得[隐身]（持续8个敌阵完整回合）与4次[强化消除]（目标可消耗66点[抵抗之力]令该效果无效）", True),
    ("legend", "自身首次出手后，获得1次[异灵超杀]，并在3个己阵完整回合后再获得1次[异灵超杀]", False),
    ("legend", "首次出手前，若敌阵带有无法行动状态的精灵数量大于等于1，则获得[湮灭龙息]，否则获得[湮灭龙怒]", True),
    ("ultimate", "累计释放3次超杀后，令敌阵下1位出手的精灵获得[灵力迷惑]（持续1个完整回合，目标可消耗264点[抵抗之力]令该效果无效；仅触发1次）", True),
    ("legend", "己阵精灵触发暴击后，灵初金玉获得[伤害提升·30%]和自身40%基础生命值上限的灵盾值（每位精灵仅触发1次）", True),
    ("ultimate", "攻击后或受到攻击后，令目标受到自身75%双攻最大值的毁灭伤害（每个大回合仅触发2次）", True),
    ("legend", "恢复生命值后或获得[灵力枷锁]后，获得1次[连携]（有40%概率额外获得1次[回气储备]，未获得则下次获得概率增加至100%；可触发4次）", True),
    ("legend", "敌阵同横排的精灵都死亡时，自身获得1次[连携]和1次[回气储备]（仅触发1次）", True),
    ("legend", "第2、3个大回合开始时，令自身恢复基础生命上限40%的生命值（每使用1位女性精灵就令该数值提升10%，上限100%)", True),
    ("legend", "受到攻击前，令自身获得200点[格挡之力]，令目标降低200点[格挡之力]（上述所有效果可触发3次）", True),
    ("legend", "自身受到攻击后，每累计令200%攻击伤害触发格挡，获得[曼陀罗尖啸]（持续1次攻击）、暴击率永久提升20%（上述所有效果可触发3次）", True),
]


@pytest.mark.parametrize("source,clause,should_translate", TIMING_CASES)
def test_timing_examples_translate_or_stay_untranslated_for_unknown_effects(source, clause, should_translate):
    plugin, leftovers = translated(clause, source)
    assert (plugin is not None) is should_translate
    if not should_translate:
        assert leftovers == [clause]


CONDITION_CASES = [
    ("ultimate", "出手前，若自身身前相邻站位有使用女性精灵，则令自身获得[固伤提升·6000]（持续1个己阵完整回合）", True),
    ("legend", "进入战斗时，若自身身前相邻站位有使用女性精灵，则令自身获得[免疫]（持续1次攻击），令身前相邻站位的女性精灵获得[免疫]（持续2次攻击）", True),
    ("ultimate", "出手后，若己阵使用精灵的神属性种类大于等于6种，则令敌阵所有精灵获得[伤害降低·60%]（持续8个敌阵完整回合）", True),
    ("legend", "进入战斗时，若己阵使用精灵的神属性种类大于等于6种，则令己阵生命值上限最高1位精灵获得[色彩同调]", True),
    ("legend", "出手前，若敌阵死亡精灵数量小于等于1位，则获得1次[炎统之力]，否则获得1次[焚寂之力]（上述所有效果每个大回合仅触发1次）", True),
    ("ultimate", "出手后，若己阵死亡精灵数大于等于2，则令己阵生命值最低的2位精灵恢复自身基础生命值上限20%的生命值（仅触发1次）", True),
    ("ultimate", "出手后，若敌阵存在有[龙尊权能]的存活精灵，则令自身获得气势100点", True),
    ("legend", "出手前，若自身生命值为满，则获得[广域打击·1]（持续1次出手）", True),
    ("ultimate", "若攻击男性精灵，则额外令契约精灵获得[战意激增·200%]", True),
    ("legend", "进入战斗时，若自身不是神使，则令敌阵同横排双攻最大值最高的1位精灵获得[灵力迷惑]（目标可消耗264点[抵抗之力]令该效果无效）", True),
    ("legend", "出手前，若攻击目标中有任意目标拥有灵盾值，则令自身获得[伤害提升·30%]（持续1次出手），否则令所有攻击目标获得[疗愈衰减·45%]", True),
    ("ultimate", "若自身的赋能目标存活，则令其获得800点[格挡之力]（可触发3次）", True),
    ("ultimate", "出手前，若攻击3位不同的目标，则在攻击第3位目标前令自身获得[伤害提升·100%]（持续1次出手）", True),
    ("ultimate", "出手前，若攻击3位不同的目标，则令所有攻击目标永久获得[受伤提升·40%]（目标可消耗88点[抵抗之力]令该效果无效）", True),
]


@pytest.mark.parametrize("source,clause,should_translate", CONDITION_CASES)
def test_condition_examples_translate_or_stay_untranslated_for_unknown_effects(source, clause, should_translate):
    plugin, leftovers = translated(clause, source)
    assert (plugin is not None) is should_translate
    if not should_translate:
        assert leftovers == [clause]


OBJECT_CASES = [
    ("legend", "前3个大回合开始时，令自身与自身存活的契约精灵获得[免疫]（持续1次受击）", True),
    ("ultimate", "出手前，令目标同横排生命上限最低且存活的1位精灵获得[疗愈衰减·90%]", True),
    # D1 起「令自身同横排生命值上限最高的1位存活精灵获得[X]（持续N个敌阵完整回合）」由影月 6989 的句式翻译
    ("legend", "前3个大回合开始时，令自身同横排生命值上限最高的1位存活精灵获得[影月幽华]（持续3个敌阵完整回合）", True),
    ("legend", "进入战斗时，获得x点[格挡之力]（x等于自身暴击率乘以366）", True),
    ("legend", "生命值和生命上限提升60%", True),
    ("legend", "第1个大回合开始时，获得生命值和生命上限提升40%（每使用1位女性精灵就令该数值提升10%，上限100%)", True),
]


@pytest.mark.parametrize("source,clause,should_translate", OBJECT_CASES)
def test_object_examples_translate_or_stay_untranslated_for_unknown_effects(source, clause, should_translate):
    plugin, leftovers = translated(clause, source)
    assert (plugin is not None) is should_translate
    if not should_translate:
        assert leftovers == [clause]


def _engine_with_plugin(plugin, units, sources=None):
    data = make_input(units)
    if sources is not None:
        data["sources"] = sources
    engine = Engine(data, {plugin["id"]: plugin}, handlers={}, scene_handlers={})
    engine.begin()
    engine.halt_on_end = False
    return engine


def test_first_received_attack_includes_dodge_but_only_triggers_once():
    plugin, _ = translated(TIMING_CASES[1][1], "legend")
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    attacker = make_unit(1, 2, 0, hp=10 ** 9)
    engine = _engine_with_plugin(plugin, [owner, attacker])

    engine.strike("1:2", "0:1", 1, "测试", judgment={"dodge": True})
    engine.strike("1:2", "0:1", 1, "测试", judgment={"dodge": False, "critical": False, "block": False})

    assert engine.statuses.has("1:2", "隐身")
    assert engine.statuses.get("1:2", "隐身").duration == {"unit": "完整回合", "left": 8}
    assert sum(1 for item in engine.log if item.get("type") == "状态"
               and item.get("unit") == "1:2" and item.get("name") == "隐身") == 1


def test_god_element_count_and_front_adjacent_female_conditions():
    god_clause = CONDITION_CASES[2][1]
    plugin, _ = translated(god_clause, "ultimate")
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]], element="21")
    allies = [make_unit(0, i + 2, i + 1, element=str(22 + i)) for i in range(5)]
    enemies = [make_unit(1, 8 + i, i, hp=10 ** 9) for i in range(3)]
    engine = _engine_with_plugin(plugin, [owner] + allies + enemies)
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert all(engine.statuses.has("1:%d" % (8 + i), "伤害降低") for i in range(3))

    female_clause = CONDITION_CASES[0][1]
    female_plugin, _ = translated(female_clause, "ultimate")
    owner2 = make_unit(0, 1, 4, plugins=[female_plugin["id"]])
    front = make_unit(0, 2, 1, sex="女")
    enemy = make_unit(1, 3, 0)
    engine2 = _engine_with_plugin(female_plugin, [owner2, front, enemy])
    engine2.execute(engine2.units["0:1"], "ultimate", owner2["skills"]["ultimate"], targets=["1:3"])
    assert engine2.statuses.has("0:1", "固伤提升")


def test_enemy_row_all_dead_triggers_only_when_the_last_enemy_in_owner_row_dies():
    plugin, _ = translated(TIMING_CASES[8][1], "legend")
    owner = make_unit(0, 1, 1, plugins=[plugin["id"]], hp=10 ** 9)
    first = make_unit(1, 2, 1, hp=10)
    last = make_unit(1, 3, 4, hp=10)
    other_row = make_unit(1, 4, 2, hp=10)
    engine = _engine_with_plugin(plugin, [owner, first, last, other_row])
    engine.destroy("0:1", "1:2", 10, "测试")
    assert engine.counter("0:1", "轮回灵力") == 0
    engine.destroy("0:1", "1:3", 10, "测试")
    assert engine.statuses.has("0:1", "回气储备")
    assert engine.counter("0:1", "待发连携") == 0


def test_god_element_condition_counts_contract_but_not_other_relations():
    """「己阵使用…神属性精灵」计数：主精灵 + **独立占格的契约/召唤精灵**；神使/异灵/克隆/天觉契约不计。

    2026-12-02 Wave4：本用例原名 `test_god_element_condition_excludes_relations_and_counts_distinct_opening_elements`，
    断言的是「契约精灵不计入」。该口径已被真机推翻：bi_44723076993 / bi_44723024834 的敌方阵容
    6407/6887/7120(契约)/6677/7115 = 神光 5 只，真机 7662 第 2 次及以后的每次通灵都是
    「先扣 18 魂、同一记录再 +6 魂」，+6 只能来自天命 [造化归一] 的「后续通灵时，获得6点通灵之魂」
    ⇒ 契约精灵必须计入「己阵使用…精灵」（与英雄技 counted_units 同一口径，见 model.COUNTED_CONTRACT_KINDS）。
    本用例改为锁新口径，并保留「神使/异灵/克隆/天觉契约不计」这一半不变量。
    """
    plugin = load_plugin({"id": "batch2.gods", "name": "合成测试", "status": "待验证", "triggers": [
        {"when": "开战", "if": {"team.god_element_kinds_gte": 2}, "target": "自身",
         "do": [{"effect": "改计数", "name": "已触发", "value": 1}]}
    ]})
    owner = make_unit(0, 1, 0, plugins=["batch2.gods"], element="21")
    same_element = make_unit(0, 2, 1, element="21")
    attached = make_unit(0, 3, 2, element="22", relation={"kind": "异灵", "owner": "0:1"})
    enemy = make_unit(1, 4, 0)
    data = make_input([owner, same_element, attached, enemy])
    data["sources"] = {}
    engine = Engine(data, {"batch2.gods": plugin}, handlers={}, scene_handlers={})
    engine.begin()
    # 异灵不计入 ⇒ 只有神草 21 一种
    assert engine.counter("0:1", "已触发") == 0
    # 同一个占格单位改成契约精灵 ⇒ 神草 + 神水 两种，条件成立
    engine.units["0:3"].spec["relation"] = {"kind": "契约", "owner": "0:1"}
    engine.fire("开战")
    assert engine.counter("0:1", "已触发") == 1
    # 神使同样不计：换回 0 种新属性
    engine.units["0:3"].spec["relation"] = {"kind": "神使", "owner": "0:1"}
    engine.fire("开战")
    assert engine.counter("0:1", "已触发") == 1


def test_front_adjacent_female_condition_includes_a_dead_used_ally():
    plugin = load_plugin({"id": "batch2.front", "name": "合成测试", "status": "待验证", "triggers": [
        {"when": "开战", "if": {"owner.front_adjacent_female": True}, "target": "自身",
         "do": [{"effect": "改计数", "name": "已触发", "value": 1}]}
    ]})
    owner = make_unit(0, 1, 4, plugins=["batch2.front"])
    front = make_unit(0, 2, 1, sex="女", hp=0)
    # 模拟已上阵但已经死亡的单位；normalize_input允许带初始0生命的单位。
    front["initial"] = {"max_hp": 100, "hp": 0, "vigour": 50}
    enemy = make_unit(1, 3, 0)
    engine = Engine(make_input([owner, front, enemy]), {"batch2.front": plugin}, handlers={}, scene_handlers={})
    engine.begin()
    assert engine.counter("0:1", "已触发") == 1


def test_element_target_selector_and_condition_use_formation_code_caster_mapping():
    plugin = load_plugin({"id": "batch2.target", "name": "合成测试", "status": "待验证", "triggers": [
        {"when": "出手后", "if": {"actor.is_owner": True, "owner.element_target_alive": True},
         "target": "赋能目标", "do": [{"effect": "改计数", "name": "已赋能", "value": 1}]}
    ]})
    owner = make_unit(0, 1, 0, plugins=["batch2.target"])
    ally = make_unit(0, 2, 1)
    enemy = make_unit(1, 3, 0)
    sources = {"formation_code": {"element_skills": [
        {"skill_id": 507111, "caster_uid": "0:1", "target_uid": "0:2"}]}}
    engine = _engine_with_plugin(plugin, [owner, ally, enemy], sources=sources)
    engine.fire("出手后", actor=engine.units["0:1"])
    assert engine.counter("0:2", "已赋能") == 1
    engine.units["0:2"].alive = False
    assert not matches({"owner.element_target_alive": True}, {
        "owner": engine.units["0:1"], "team": 0, "units": engine.units, "engine": engine})


def test_enemy_row_and_target_row_selectors_sort_live_units_by_hp_or_attack():
    owner = make_unit(0, 1, 4)
    target = make_unit(1, 2, 4, hp=100)
    low = make_unit(1, 3, 1, hp=50)
    high = make_unit(1, 4, 7, hp=100, pa=3000)
    ally = make_unit(0, 5, 7, hp=300)
    engine = Engine(make_input([owner, target, low, high, ally]), {}, handlers={}, scene_handlers={})
    engine.begin()
    ctx = {"owner": engine.units["0:1"], "target": engine.units["1:2"], "team": 0,
           "actor": engine.units["0:1"], "units": engine.units}
    assert select("目标同横排生命上限最低1位", {}, ctx, engine.units) == ["1:3"]
    assert select("敌阵同横排双攻最高", {}, ctx, engine.units) == ["1:4"]
    assert select("自身同横排生命值上限最高1位", {}, ctx, engine.units) == ["0:1"]


def test_per_attacker_critical_limit_and_shared_timing_group():
    plugin = load_plugin({"id": "batch2.limits", "name": "合成测试", "status": "待验证", "triggers": [
        {"when": "受击后", "if": {"actor.side": "己阵", "event.crit": True}, "target": "自身",
         "limit": {"per_battle": 1, "per_actor": True},
         "do": [{"effect": "改计数", "name": "暴击触发", "value": 1}]},
        {"when": "回血后", "target": "自身", "limit": {"per_battle": 2, "group": "同组"},
         "do": [{"effect": "改计数", "name": "共用限制", "value": 1}]},
        {"when": "获得无法行动", "target": "自身", "limit": {"per_battle": 2, "group": "同组"},
         "do": [{"effect": "改计数", "name": "共用限制", "value": 10}]},
    ]})
    owner = make_unit(0, 1, 0, plugins=["batch2.limits"])
    first, second = make_unit(0, 2, 1), make_unit(0, 3, 2)
    enemy = make_unit(1, 4, 0)
    engine = _engine_with_plugin(plugin, [owner, first, second, enemy])
    engine.fire("受击后", actor=engine.units["0:2"], target=engine.units["1:4"],
                event_hit={"critical": True})
    engine.fire("受击后", actor=engine.units["0:2"], target=engine.units["1:4"],
                event_hit={"critical": True})
    engine.fire("受击后", actor=engine.units["0:3"], target=engine.units["1:4"],
                event_hit={"critical": True})
    assert engine.counter("0:1", "暴击触发") == 2
    engine.fire("回血后", target=engine.units["0:1"])
    engine.fire("获得无法行动", target=engine.units["0:1"])
    assert engine.counter("0:1", "共用限制") == 11


def test_incoming_damage_accumulation_reaches_each_full_two_hundred_percent_step():
    plugin, leftovers = translated(TIMING_CASES[11][1], "legend")
    assert plugin is not None and leftovers == []
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    enemy = make_unit(1, 2, 0, hp=10 ** 9)
    engine = _engine_with_plugin(plugin, [owner, enemy])
    for blocked, multiplier in ((False, 1.0), (True, 1.0), (True, 1.0)):
        engine.fire("受击后", actor=engine.units["1:2"], target=engine.units["0:1"],
                    event_hit={"multiplier": multiplier, "critical": False, "block": blocked})
    for _ in range(6):
        engine.fire("受击后", actor=engine.units["1:2"], target=engine.units["0:1"],
                    event_hit={"multiplier": 1.0, "critical": False, "block": True})
    assert engine.statuses.has("0:1", "暴伤提升")
    assert engine.units["0:1"].mod("暴击率") == pytest.approx(0.6)
    assert engine.counter("0:1", "曼陀罗累计") == 0


def test_first_death_heals_owner_as_a_revival_once():
    plugin, leftovers = translated(TIMING_CASES[0][1], "legend")
    assert plugin is not None and leftovers == []
    heal = next(effect for trigger in plugin["triggers"] for effect in trigger["do"]
                if effect["effect"] == "回血")
    assert heal["revive"] is True
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    enemy = make_unit(1, 2, 0, hp=10 ** 9)
    engine = _engine_with_plugin(plugin, [owner, enemy])
    engine.destroy("1:2", "0:1", 10 ** 9, "测试死亡")
    assert engine.units["0:1"].alive
    assert engine.units["0:1"].hp == 300
    engine.destroy("1:2", "0:1", 10 ** 9, "再次死亡")
    assert not engine.units["0:1"].alive


def test_first_action_before_and_after_only_match_the_battle_first_action():
    plugin = load_plugin({"id": "batch2.first-action", "name": "合成测试", "status": "待验证",
                          "triggers": [
        {"when": "出手前", "if": {"actor.is_owner": True, "owner.first_action_battle": True},
         "target": "自身", "do": [{"effect": "改计数", "name": "首次出手前", "value": 1}]},
        {"when": "出手结算后", "if": {"actor.is_owner": True, "owner.first_action_battle": True},
         "target": "自身", "do": [{"effect": "改计数", "name": "首次出手后", "value": 1}]},
    ]})
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    enemy = make_unit(1, 2, 0, hp=10 ** 9)
    engine = _engine_with_plugin(plugin, [owner, enemy])
    actor = engine.units["0:1"]
    skill = actor.spec["skills"]["normal"]
    engine.execute(actor, "normal", skill, targets=["1:2"])
    engine.execute(actor, "normal", skill, targets=["1:2"])
    assert engine.counter("0:1", "首次出手前") == 1
    assert engine.counter("0:1", "首次出手后") == 1


def test_cumulative_ultimate_counter_matches_only_the_nth_cast():
    plugin = load_plugin({"id": "batch2.nth-ultimate", "name": "合成测试", "status": "待验证",
                          "triggers": [{"when": "出手结算后",
                                        "if": {"actor.is_owner": True, "skill.kind": "ultimate",
                                               "owner.counter_eq": {"name": "本场超杀次数", "value": 3}},
                                        "target": "自身",
                                        "do": [{"effect": "改计数", "name": "第3次", "value": 1}],
                                        "limit": {"per_battle": 1}}]})
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]], start_vigour=100)
    enemy = make_unit(1, 2, 0, hp=10 ** 9)
    engine = _engine_with_plugin(plugin, [owner, enemy])
    actor = engine.units["0:1"]
    skill = actor.spec["skills"]["ultimate"]
    for _ in range(2):
        engine.execute(actor, "ultimate", skill, targets=["1:2"])
        assert engine.counter("0:1", "第3次") == 0
    engine.execute(actor, "ultimate", skill, targets=["1:2"])
    assert engine.counter("0:1", "第3次") == 1


def test_round_pair_heal_runs_in_rounds_two_and_three_only():
    plugin, _ = translated(TIMING_CASES[9][1], "legend")
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    enemy = make_unit(1, 2, 0)
    engine = _engine_with_plugin(plugin, [owner, enemy])
    unit = engine.units["0:1"]
    unit.hp = 1
    engine.round = 1
    engine.fire("大回合开始")
    assert unit.hp == 1
    engine.round = 2
    engine.fire("大回合开始")
    assert unit.hp == 401
    unit.hp = 1
    engine.round = 3
    engine.fire("大回合开始")
    assert unit.hp == 401


def test_attack_before_effects_share_one_limit_use_per_attack_event():
    plugin, _ = translated(TIMING_CASES[10][1], "legend")
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    attacker = make_unit(1, 2, 0)
    engine = _engine_with_plugin(plugin, [owner, attacker])
    engine.add_counter("1:2", "格挡之力", 1000, "测试")
    for _ in range(4):
        engine.fire("攻击前", actor=engine.units["1:2"], target=engine.units["0:1"])
    assert engine.counter("0:1", "格挡之力") == 600
    assert engine.counter("1:2", "格挡之力") == 400


def test_front_female_selector_receives_its_own_battle_start_status():
    clause = CONDITION_CASES[1][1]
    plugin, leftovers = translated(clause, "legend")
    assert plugin is not None and leftovers == []
    owner = make_unit(0, 1, 4, plugins=[plugin["id"]])
    female = make_unit(0, 2, 1, sex="女")
    enemy = make_unit(1, 3, 0)
    engine = _engine_with_plugin(plugin, [owner, female, enemy])
    assert engine.statuses.has("0:1", "免疫")
    assert engine.statuses.has("0:2", "免疫")


def test_shield_target_condition_and_all_attack_targets_selector_work_in_one_action():
    clause = CONDITION_CASES[10][1]
    plugin, leftovers = translated(clause, "ultimate")
    assert plugin is not None and leftovers == []
    owner = make_unit(0, 1, 4, plugins=[plugin["id"]])
    enemies = [make_unit(1, i + 2, i, hp=10 ** 9) for i in range(3)]
    engine = _engine_with_plugin(plugin, [owner] + enemies)
    actor = engine.units["0:1"]
    targets = ["1:2", "1:3", "1:4"]
    engine.execute(actor, "ultimate", actor.spec["skills"]["ultimate"], targets=targets)
    assert all(engine.statuses.has(uid, "疗愈衰减") for uid in targets)

    plugin2, _ = translated(clause, "ultimate")
    owner2 = make_unit(0, 1, 4, plugins=[plugin2["id"]])
    enemies2 = [make_unit(1, i + 2, i, hp=10 ** 9) for i in range(3)]
    engine2 = _engine_with_plugin(plugin2, [owner2] + enemies2)
    engine2.units["1:3"].shield = 1
    actor2 = engine2.units["0:1"]
    engine2.execute(actor2, "ultimate", actor2.spec["skills"]["ultimate"], targets=targets)
    assert any(event.get("type") == "状态" and event.get("unit") == "0:1"
               and event.get("name") == "伤害提升" for event in engine2.log)
    assert not any(engine2.statuses.has(uid, "疗愈衰减") for uid in targets)


def test_new_enemy_and_owner_condition_atoms_run_against_engine_state():
    triggers = []
    conditions = [
        ("enemy.dead_count_lte", 1, "敌阵少死"),
        ("enemy.dead_count_gt", 1, "敌阵多死"),
        ("team.dead_count_gte", 1, "己阵有死"),
        ("enemy.any_status", "龙尊权能", "敌阵龙尊"),
        ("enemy.no_action_count_gte", 1, "敌阵禁行"),
        ("owner.hp_full", True, "持有者满血"),
        ("owner.is_servant", False, "持有者不是神使"),
    ]
    for key, value, name in conditions:
        triggers.append({"when": "开战", "if": {key: value}, "target": "自身",
                         "do": [{"effect": "改计数", "name": name, "value": 1}]})
    plugin = load_plugin({"id": "batch2.conditions", "name": "合成测试", "status": "待验证",
                          "triggers": triggers})
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    dead_ally = make_unit(0, 2, 1)
    dead_enemy = make_unit(1, 3, 0)
    living_enemy = make_unit(1, 4, 1)
    engine = Engine(make_input([owner, dead_ally, dead_enemy, living_enemy]),
                    {plugin["id"]: plugin}, handlers={}, scene_handlers={})
    engine.units["0:2"].alive = False
    engine.units["1:3"].alive = False
    engine.add_status("1:4", Status("龙尊权能", "测试"), "测试")
    engine.add_status("1:4", Status("灵力枷锁", "测试"), "测试")
    engine.fire("开战")
    assert engine.counter("0:1", "敌阵少死") == 1
    assert engine.counter("0:1", "敌阵多死") == 0
    assert engine.counter("0:1", "己阵有死") == 1
    assert engine.counter("0:1", "敌阵龙尊") == 1
    assert engine.counter("0:1", "敌阵禁行") == 1
    assert engine.counter("0:1", "持有者满血") == 1
    assert engine.counter("0:1", "持有者不是神使") == 1


def test_enemy_next_attacker_selector_uses_the_turn_queue_order():
    owner = make_unit(0, 1, 0)
    first = make_unit(1, 2, 0)
    second = make_unit(1, 3, 1)
    engine = Engine(make_input([owner, first, second]), {}, handlers={}, scene_handlers={})
    engine.queue.queues[1] = ["1:3", "1:2"]
    ctx = {"owner": engine.units["0:1"], "team": 0, "engine": engine,
           "units": engine.units}
    assert select("敌阵下1位出手", {}, ctx, engine.units) == ["1:3"]


def test_surviving_contract_shares_round_start_immunity_with_owner():
    plugin, leftovers = translated(OBJECT_CASES[0][1], "legend")
    assert plugin is not None and leftovers == []
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    contract = make_unit(0, 2, 0, relation={"kind": "契约", "owner": "0:1"})
    enemy = make_unit(1, 3, 0)
    engine = _engine_with_plugin(plugin, [owner, contract, enemy])
    engine.round = 3
    engine.fire("大回合开始")
    assert engine.statuses.has("0:1", "免疫")
    assert engine.statuses.has("0:2", "免疫")


def test_panel_scaled_block_power_uses_floor_of_owner_crit_rate_times_factor():
    plugin, leftovers = translated(OBJECT_CASES[3][1], "legend")
    assert plugin is not None and leftovers == []
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    owner["panel"]["暴击率"] = 0.25
    enemy = make_unit(1, 2, 0)
    engine = _engine_with_plugin(plugin, [owner, enemy])
    assert engine.counter("0:1", "格挡之力") == 91


def test_life_and_max_hp_growth_applies_the_base_value_on_round_one():
    plugin, leftovers = translated(OBJECT_CASES[5][1], "legend")
    assert plugin is not None and leftovers == []
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    enemy = make_unit(1, 2, 0)
    engine = _engine_with_plugin(plugin, [owner, enemy])
    engine.round = 1
    engine.fire("大回合开始")
    assert engine.units["0:1"].max_hp == 1400
    assert engine.units["0:1"].hp == 1400


def test_attack_male_condition_and_contract_selector_use_the_first_target():
    clause = CONDITION_CASES[8][1]
    plugin, leftovers = translated(clause, "ultimate")
    assert plugin is not None and leftovers == []
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    contract = make_unit(0, 2, 0, relation={"kind": "契约", "owner": "0:1"})
    male = make_unit(1, 3, 0, sex="男", hp=10 ** 9)
    female = make_unit(1, 4, 1, sex="女", hp=10 ** 9)
    engine = _engine_with_plugin(plugin, [owner, contract, male, female])
    actor = engine.units["0:1"]
    engine.execute(actor, "ultimate", actor.spec["skills"]["ultimate"], targets=["1:3"])
    assert engine.statuses.has("0:2", "战意激增")

    owner2 = make_unit(0, 1, 0, plugins=[plugin["id"]])
    contract2 = make_unit(0, 2, 0, relation={"kind": "契约", "owner": "0:1"})
    male2 = make_unit(1, 3, 0, sex="男", hp=10 ** 9)
    female2 = make_unit(1, 4, 1, sex="女", hp=10 ** 9)
    engine2 = _engine_with_plugin(plugin, [owner2, contract2, male2, female2])
    actor2 = engine2.units["0:1"]
    engine2.execute(actor2, "ultimate", actor2.spec["skills"]["ultimate"], targets=["1:4"])
    assert not engine2.statuses.has("0:2", "战意激增")


def test_three_distinct_attack_targets_condition_and_permanent_area_selector():
    clause = CONDITION_CASES[13][1]
    plugin, leftovers = translated(clause, "ultimate")
    assert plugin is not None and leftovers == []
    owner = make_unit(0, 1, 4, plugins=[plugin["id"]])
    enemies = [make_unit(1, i + 2, i, hp=10 ** 9) for i in range(3)]
    engine = _engine_with_plugin(plugin, [owner] + enemies)
    actor = engine.units["0:1"]
    engine.execute(actor, "ultimate", actor.spec["skills"]["ultimate"],
                   targets=["1:2", "1:3", "1:4"])
    assert all(engine.statuses.has("1:%d" % i, "受伤提升") for i in (2, 3, 4))


def test_attack_or_received_attack_triggers_share_two_per_round_with_correct_target():
    clause = TIMING_CASES[6][1]
    plugin, leftovers = translated(clause, "ultimate")
    assert plugin is not None and leftovers == []
    assert len(plugin["triggers"]) == 2
    assert all(trigger["limit"] == {"per_round": 2, "group": "攻击后或受到攻击后",
                                    "group_mode": "same_event"}
               for trigger in plugin["triggers"])
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]])
    enemy = make_unit(1, 2, 0, hp=100000)
    engine = _engine_with_plugin(plugin, [owner, enemy])
    engine.current_kind = "ultimate"
    before = engine.units["1:2"].hp
    for _ in range(3):
        engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert engine.units["1:2"].hp < before
    after_two_hits = engine.units["1:2"].hp
    # 前两次攻击已耗尽本大回合共用次数，第三次不能再造成毁灭伤害。
    assert after_two_hits == before - 900

    owner2 = make_unit(0, 1, 0, plugins=[plugin["id"]])
    enemy2 = make_unit(1, 2, 0, hp=100000)
    engine2 = _engine_with_plugin(plugin, [owner2, enemy2])
    before = engine2.units["1:2"].hp
    for _ in range(2):
        engine2.fire("受击后", actor=engine2.units["1:2"], target=engine2.units["0:1"])
    assert engine2.units["1:2"].hp < before
