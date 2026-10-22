"""子句翻译器（合成文本，句式取自官方技能描述）。"""
import pytest

from aoqi_sim.clauses import translate, translate_partial
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.effects import PluginError, validate_effect
from aoqi_sim.plugins import load_plugin
from tests.sim.simbuild import make_input, make_unit


def tr(clause, source="ultimate"):
    p = translate(clause, source, "子句:1:%s:1" % source)
    if p is not None:
        load_plugin(p)                             # 翻译结果必须能通过插件校验
    return p


def only(p):
    assert len(p["triggers"]) == 1
    return p["triggers"][0]


def test_after_action_extra_and_kind_condition():
    t = only(tr("出手后，获得[二段连击]"))
    assert t["when"] == "出手结算后"
    assert t["if"] == {"actor.is_owner": True, "skill.kind": "ultimate"}
    assert t["do"] == [{"effect": "额外出手", "kind": "二段连击"}]
    assert only(tr("出手后，获得1次[连携]", "legend"))["if"] == {"actor.is_owner": True}


@pytest.mark.parametrize("head,cond", [
    ("进入战斗时", {}), ("大回合开始时", {}),
    ("前3个大回合开始时", {"round.lte": 3}), ("第2个大回合开始时", {"round.lte": 2, "round.gte": 2})])
def test_round_timings(head, cond):
    t = only(tr("%s，获得30%%基础生命值上限的灵盾值" % head, "legend"))
    assert t["if"] == cond
    assert t["do"] == [{"effect": "加灵盾", "base_hp_rate": 0.3}]


def test_status_with_duration_limit_and_cost():
    t = only(tr("出手后，获得[免疫]（持续1次受击；可触发3次）"))
    assert t["limit"] == {"per_battle": 3}
    assert t["do"] == [{"effect": "加状态", "name": "免疫", "tags": ["正面"], "max_stacks": 1,
                        "duration": {"unit": "受击", "left": 1}}]
    t = only(tr("出手后，令目标获得[灵力枷锁]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）"))
    assert t["target"] == "目标"
    assert t["do"][0]["cost"] == {"kind": "抵抗之力", "value": 264}
    assert t["do"][0]["duration"] == {"unit": "出手", "left": 1}
    t = only(tr("进入战斗时，令己阵所有精灵获得[全伤提升·3000]（需消耗目标100点[强化之力]，否则失效）", "legend"))
    assert t["target"] == "己阵全体"
    assert t["do"][0]["params"] == {"value": 3000.0}
    assert t["do"][0]["cost"] == {"kind": "强化之力", "value": 100}


def test_params_charges_and_stacking():
    t = only(tr("前3个大回合开始时，获得1次[死亡复生·100%]", "legend"))
    assert t["do"][0]["params"] == {"hp_rate": 1.0} and t["do"][0]["charges"] == 1
    assert only(tr("进入战斗时，获得[受伤降低·20%]", "legend"))["do"][0]["params"] == {"value": 0.2}
    assert "max_stacks" not in only(tr("出手后，获得[伤害提升·10%]（可叠加）"))["do"][0]


def test_permanent_taken_up_gain_does_not_set_a_stack_cap():
    trigger = only(tr(
        "出手前，令目标永久获得[受伤提升·80%]（目标可消耗176点[抵抗之力]令该效果无效）"))
    effect = trigger["do"][0]

    assert effect["name"] == "受伤提升"
    assert effect["params"] == {"value": 0.8}
    assert "max_stacks" not in effect
    assert effect["cost"] == {"kind": "抵抗之力", "value": 176}


def test_war_spirit_gain():
    """[战意激增·X%] 翻成带百分数参数的状态（倍率增加由引擎读取，见 RULE_STATUS「战意激增」）。"""
    t = only(tr("出手前，获得[战意激增·300%]"))
    assert t["when"] == "出手前" and t["target"] == "自身"
    assert t["do"] == [{"effect": "加状态", "name": "战意激增", "tags": ["灵初", "正面"], "max_stacks": 1,
                        "params": {"value": 3.0}}]
    assert tr("出手前，获得[战意激增·300]") is None      # 百分数写法不对


def test_units_behind_owner_selector():
    """薇斯佩拉超杀「令自身身后的存活精灵获得[战意激增·300%]」：同一横排（slot % 3）、纵深更大的存活单位。"""
    t = only(tr("出手后，令自身身后的存活精灵获得[战意激增·300%]"))
    assert t["target"] == "自身身后存活精灵"
    owner = make_unit(0, 1, 0)                     # 横排 0、纵深 0
    behind = make_unit(0, 2, 3)                    # 横排 0、纵深 1
    farther = make_unit(0, 3, 6)                   # 横排 0、纵深 2
    other_row = make_unit(0, 4, 4)                 # 横排 1
    eng = Engine(make_input([owner, behind, farther, other_row, make_unit(1, 6, 0)]), {},
                 handlers={}, scene_handlers={})
    from aoqi_sim.plugins import select
    ctx = {"owner": eng.units["0:1"], "team": 0}
    assert select("自身身后存活精灵", {}, ctx, eng.units) == ["0:2", "0:3"]
    eng.units["0:3"].hp = 0
    eng.units["0:3"].alive = False
    assert select("自身身后存活精灵", {}, ctx, eng.units) == ["0:2"]
    ctx = {"owner": eng.units["0:2"], "team": 0}
    assert select("自身身后存活精灵", {}, ctx, eng.units) == []


def test_row_position_subjects_translate_permanent_gains():
    clause = ("首次通灵时，令己阵各横排首位精灵永久获得[固伤降低·1000]"
              "（需消耗目标100点[强化之力]，否则失效），令己阵各横排末位精灵永久获得"
              "[暴伤提升·40%]（需消耗目标100点[强化之力]，否则失效）")
    translated = tr(clause, "legend")
    assert [trigger["target"] for trigger in translated["triggers"]] == ["己阵各横排首位", "己阵各横排末位"]
    assert all(trigger["when"] == "通灵" for trigger in translated["triggers"])
    assert all(trigger["if"] == {"actor.is_owner": True, "owner.psychic_nth": {"eq": 1}}
               for trigger in translated["triggers"])
    assert translated["triggers"][0]["do"] == [{
        "effect": "加状态", "name": "固伤降低", "tags": ["灵初", "正面"],
        "params": {"value": 1000.0}, "cost": {"kind": "强化之力", "value": 100}}]
    assert translated["triggers"][1]["do"] == [{
        "effect": "加状态", "name": "暴伤提升", "tags": ["灵初", "正面"],
        "params": {"value": 0.4}, "cost": {"kind": "强化之力", "value": 100}}]


@pytest.mark.parametrize("subject,selector", [
    ("令敌阵同横排站位最前的1位精灵", "敌阵同横排首位"),
    ("令敌阵同横排的首位精灵", "敌阵同横排首位"),
    ("令敌阵与自身同横排的首位精灵", "敌阵同横排首位"),
    ("令敌阵同横排首位精灵", "敌阵同横排首位"),
    ("令敌阵同横排站位最后的1位精灵", "敌阵同横排末位"),
    ("令敌阵同横排的末位精灵", "敌阵同横排末位"),
    ("令敌阵与自身同横排的末位精灵", "敌阵同横排末位"),
    ("令敌阵同横排末位精灵", "敌阵同横排末位"),
])
def test_enemy_row_position_subject_aliases(subject, selector):
    trigger = only(tr("出手前，%s获得[疗愈衰减·60%%]" % subject, "legend"))
    assert trigger["target"] == selector
    assert load_plugin({"id": "子句:站位", "name": "测试", "status": "待验证", "triggers": [trigger]})


@pytest.mark.parametrize("verb", ["降低", "减少"])
@pytest.mark.parametrize("subject,selector", [
    ("令敌阵同横排站位最前的1位精灵", "敌阵同横排首位"),
    ("令敌阵同横排的首位精灵", "敌阵同横排首位"),
    ("令敌阵与自身同横排的首位精灵", "敌阵同横排首位"),
    ("令敌阵同横排首位精灵", "敌阵同横排首位"),
    ("令敌阵同横排站位最后的1位精灵", "敌阵同横排末位"),
    ("令敌阵同横排的末位精灵", "敌阵同横排末位"),
    ("令敌阵与自身同横排的末位精灵", "敌阵同横排末位"),
    ("令敌阵同横排末位精灵", "敌阵同横排末位"),
])
def test_enemy_row_position_lower_block_power(subject, selector, verb):
    trigger = only(tr("出手前，%s%s800点[格挡之力]" % (subject, verb), "ultimate"))
    assert trigger["target"] == selector
    assert trigger["do"] == [{"effect": "改计数", "name": "格挡之力", "value": -800}]


def test_enemy_row_position_counts_as_enemy_for_full_turn_duration():
    trigger = only(tr(
        "出手前，令敌阵同横排首位精灵获得[疗愈衰减·60%]（持续1个敌阵完整回合）", "legend"))
    assert trigger["target"] == "敌阵同横排首位"
    assert trigger["do"][0]["duration"] == {"unit": "完整回合", "left": 1}
    # 计数方（己阵）与持有者（敌方）不同：按持有者的对方完整回合递减
    other = only(tr("出手前，令敌阵同横排末位精灵获得[疗愈衰减·60%]（持续1个己阵完整回合）", "legend"))
    assert other["do"][0]["duration"] == {"unit": "对方完整回合", "left": 1}


def test_tier_batch_translates_coordinated_row_vigour_and_status():
    clause = ("前3个大回合开始时，令敌阵同横排站位最前的1位精灵降低气势100点"
              "（目标可消耗165点[抵抗之力]令该效果无效）、获得[疗愈衰减·60%]")
    plugin, rest = translate_partial(clause, "legend", "子句:部分站位")
    assert plugin is not None and rest == []
    trigger = only(plugin)
    assert trigger["target"] == "敌阵同横排首位"
    assert trigger["if"] == {"round.lte": 3}
    assert trigger["do"][0]["effect"] == "改气势"
    assert trigger["do"][0]["value"] == -100
    assert trigger["do"][0]["cost"] == {"kind": "抵抗之力", "value": 165}
    assert trigger["do"][1]["name"] == "疗愈衰减"


def test_before_action_target_action_is_supported():
    t = only(tr("出手前，令目标获得[灵力枷锁]"))
    assert t["when"] == "出手前" and t["target"] == "目标"


def test_damage_bonus_before_attack_job_and_attack_duration():
    trigger = only(tr("攻击神平衡、神盾精灵前，获得[固伤提升·2000]（持续1次攻击）", "legend"))
    assert trigger["when"] == "出手前"
    assert trigger["if"]["target.base_job_in"] == ["神平衡", "神盾"]
    assert trigger["do"][0]["duration"] == {"unit": "出手", "left": 1}


def test_multiple_segments_and_selectors():
    p = tr("出手后，获得50点气势，并令目标获得[受伤提升·40%]（目标可消耗88点[抵抗之力]令该效果无效）")
    assert [t["target"] for t in p["triggers"]] == ["自身", "目标"]
    p = tr("出手后，恢复自身50%基础生命值上限的生命值，获得[连击]")
    assert only(p)["do"] == [{"effect": "回血", "base_hp_rate": 0.5}, {"effect": "额外出手", "kind": "连击"}]


@pytest.mark.parametrize("clause", [
    "出手后，若自身拥有[连携]，则获得2点通灵之魂",            # 条件
    "出手后，获得[热血焚火]",                                # 不认识的状态
    "出手后，令己阵所有精灵获得自身50%基础生命值上限的灵盾值",  # 灵盾基数是来源精灵
    "出手后，获得[受伤降低·30]",                              # 百分数写法不对
    "出手后，获得[固伤提升·1200]（持续2次出手），获得50点气势（可触发3次）",  # 限制不明确
    "攻击后，获得[连击]",                                     # 不认识的时机
    "[光之奇迹]：\n出手前，获得[连击]",                        # 多段
    "获得[连击]",                                             # 没有时机
])
def test_rejected(clause):
    assert tr(clause) is None


def test_gain_block_power():
    assert only(tr("出手后，获得400点[格挡之力]"))["do"] == [
        {"effect": "改计数", "name": "格挡之力", "value": 400}]
    assert only(tr("出手后，获得400点[格挡之力]（可触发3次）"))["limit"] == {"per_battle": 3}
    for note in ("持续1次受击", "可叠加", "需消耗目标100点[强化之力]，否则失效"):
        assert tr("出手后，获得400点[格挡之力]（%s）" % note) is None


@pytest.mark.parametrize("head", ["出手前", "出手后"])
def test_skill_book_clause_uses_skill_id(head):
    p = translate(head + "，获得[连击]", "normal", "x", skill_id=106551)
    assert only(p)["if"] == {"actor.is_owner": True, "skill.id": 106551}
    load_plugin(p)


@pytest.mark.parametrize("head", ["进入战斗时", "大回合开始时", "前3个大回合开始时", "第2个大回合开始时"])
def test_skill_book_rejects_non_action_timing(head):
    assert translate(head + "，获得[连击]", "normal", "x", skill_id=106551) is None


def test_skill_book_block_power_and_execution():
    me = make_unit(0, 1, 0)
    me["skill_book"] = {"106551": {"id": 106551, "multiplier": 1.0, "kind_hint": "normal",
                                  "clauses": ["出手后，获得1100点[格挡之力]"]}}
    assemble_unit(me, "", (), ())
    assert me["plugins"][0]["plugin"]["triggers"][0]["do"] == [
        {"effect": "改计数", "name": "格挡之力", "value": 1100}]
    e = Engine(make_input([me, make_unit(1, 2, 0, hp=10 ** 9)]), {}, handlers={}, scene_handlers={})
    e.begin()
    u = e.units["0:1"]
    e.execute(u, "normal", me["skills"]["normal"])
    assert e.counter(u.uid, "格挡之力") == 0
    e.execute(u, "normal", me["skill_book"]["106551"])
    assert e.counter(u.uid, "格挡之力") == 1100
    e.execute(u, "normal", me["skills"]["normal"])
    assert e.counter(u.uid, "格挡之力") == 1100


def test_after_action_vigour_survives_ultimate_reset():
    p = tr("出手后，获得50点气势")
    me = make_unit(0, 1, 0, start_vigour=100, plugins=[{"id": p["id"], "plugin": p}])
    e = Engine(make_input([me, make_unit(1, 2, 0, hp=10 ** 9)]), {}, handlers={}, scene_handlers={})
    e.begin()
    u = e.units["0:1"]
    u.vigour = 100
    e.execute(u, "ultimate", me["skills"]["ultimate"])
    assert u.vigour == 50                         # 超杀清零后再获得 50
    e.execute(u, "normal", me["skills"]["normal"])
    assert u.vigour == 100                        # 普攻 +50，子句只对超杀生效


def test_solid_defense_scaled_to_points():
    t = only(tr("进入战斗时，获得[坚固防御·30]", "legend"))
    assert t["do"][0]["params"] == {"value": 300000.0}


def test_partial_translation_keeps_known_parts():
    from aoqi_sim.clauses import translate_partial
    # 第 4 批之后：女帝「[集中·全体]（受到攻击后，若没有触发格挡或免疫，则移除）」已能翻译成
    # 带 remove_on_unblocked_hit 参数的状态（G1-1），这句从「部分未翻译」变成整句翻译。
    clause = "出手后，获得1100点[格挡之力]，并获得[集中·全体]（受到攻击后，若没有触发格挡或免疫，则移除[集中·全体]）"
    p, rest = translate_partial(clause, "normal", "x", skill_id=106983)
    assert p["triggers"][0]["do"][0] == {"effect": "改计数", "name": "格挡之力", "value": 1100}
    assert p["triggers"][0]["do"][1]["name"] == "集中·全体"
    assert p["triggers"][0]["do"][1]["params"] == {"remove_on_unblocked_hit": True}
    assert p["triggers"][0]["if"] == {"actor.is_owner": True, "skill.id": 106983}
    assert rest == []
    p, rest = translate_partial("出手前，获得200点[格挡之力]与1次[暴击蓄力·300%]", "normal", "x", skill_id=1)
    assert p["triggers"][0]["do"][0] == {"effect": "改计数", "name": "格挡之力", "value": 200}
    assert p["triggers"][0]["do"][1]["name"] == "暴击蓄力"
    assert p["triggers"][0]["do"][1]["charges"] == 1
    assert rest == []


@pytest.mark.parametrize("clause", [
    "出手后，获得[连击]，获得[暴击蓄力·50%]（可触发3次）",                    # 丢掉的部分带次数限制
    "出手后，获得[连击]，获得[暴击蓄力·50%]（仅触发3次）",                    # 新写法同样不能把限制移给已翻译片段
    "出手后，获得[暴击蓄力·50%]",                                             # 没有可翻译的部分
])
def test_critical_charge_and_extra_action_translate_with_local_limits(clause):
    from aoqi_sim.clauses import translate_partial
    plugin, rest = translate_partial(clause, "ultimate", "x")
    assert plugin is not None and rest == []
    triggers = plugin["triggers"]
    assert any(effect.get("name") == "暴击蓄力" for row in triggers for effect in row["do"])
    if "连击" in clause:
        assert any(effect.get("kind") == "连击" for row in triggers for effect in row["do"])
        charge = next(row for row in triggers if any(effect.get("name") == "暴击蓄力" for effect in row["do"]))
        if "触发3次" in clause:
            assert charge["limit"] == {"per_battle": 3}


def test_conditional_attack_job_with_else_branch():
    p = tr("出手前，若攻击神盾或神平衡精灵，则获得[战意激增·450%]，否则获得[二段连击]")
    then, otherwise = p["triggers"]
    assert then["when"] == otherwise["when"] == "出手前"
    assert then["if"] == {"actor.is_owner": True, "skill.kind": "ultimate",
                          "target.base_job_in": ["神盾", "神平衡"]}
    assert otherwise["if"] == {"actor.is_owner": True, "skill.kind": "ultimate",
                               "target.base_job_not_in": ["神盾", "神平衡"]}
    assert then["do"][0]["name"] == "战意激增"
    assert otherwise["do"] == [{"effect": "额外出手", "kind": "二段连击"}]


def test_conditional_owner_status_forms_and_else():
    p = tr("出手前，若自身有[龙尊权能]状态，则获得[免疫]")
    assert only(p)["if"]["owner.status"] == "龙尊权能"
    p = tr("出手前，若自身拥有[龙尊权能]状态，则额外获得[二段连击]，否则获得[战意激增·450%]")
    assert p["triggers"][0]["if"]["owner.status"] == "龙尊权能"
    assert p["triggers"][1]["if"]["owner.no_status"] == "龙尊权能"


def test_conditional_target_status_and_unsupported_else():
    p = tr("出手前，若目标有[龙尊权能]状态，则令目标获得[灵力枷锁]")
    assert only(p)["if"]["target.status"] == "龙尊权能"
    assert only(p)["target"] == "目标"
    assert tr("出手前，若目标有[龙尊权能]状态，则获得[免疫]，否则获得[二段连击]") is None


def test_conditional_contract_forms_and_conjunction():
    p = tr("出手前，若携带契约精灵，则获得[战意激增·450%]，否则获得[二段连击]")
    assert p["triggers"][0]["if"]["owner.has_contract"] is True
    assert p["triggers"][1]["if"]["owner.has_contract"] is False
    p = tr("出手前，若自身携带契约精灵，则获得[二段连击]")
    assert only(p)["if"]["owner.has_contract"] is True
    p = tr("出手前，若自身有[龙尊权能]状态且自身携带契约精灵，则获得[二段连击]")
    assert only(p)["if"]["owner.status"] == "龙尊权能"
    assert only(p)["if"]["owner.has_contract"] is True


def test_conditional_partial_translation_keeps_supported_branch():
    from aoqi_sim.clauses import translate_partial

    # 「幽月影华」是没有登记的状态名（D1 起 [影月幽华] 已建模，这里改用未登记名做占位）
    clause = "出手前，若攻击神盾或神平衡精灵，则获得[战意激增·450%]，否则获得[幽月影华]"
    p, rest = translate_partial(clause, "normal", "conditional.partial")
    assert len(p["triggers"]) == 1
    assert rest == ["否则获得[幽月影华]"]
    assert "部分翻译" in p["note"]


def test_conditional_partial_translation_can_keep_either_branch():
    from aoqi_sim.clauses import translate_partial

    clause = "出手前，若攻击神盾精灵，则获得[幽月影华]，否则获得[二段连击]"
    p, rest = translate_partial(clause, "normal", "conditional.partial")
    assert len(p["triggers"]) == 1
    assert p["triggers"][0]["if"]["target.base_job_not_in"] == ["神盾"]
    assert rest == ["则获得[幽月影华]"]
    both_unknown = "出手前，若攻击神盾精灵，则获得[幽月影华]，否则获得[未知状态]"
    assert translate_partial(both_unknown, "normal", "conditional.partial") == (None, [both_unknown])


def test_conditional_unknown_action_and_unknown_grammar_remain_untranslated():
    assert tr("出手前，若自身有[龙尊权能]状态，则额外获得[幽月影华]") is None
    assert tr("出手前，若自身生命值高于目标，则获得[战意激增·450%]") is None
    assert tr("若攻击神盾或神平衡精灵，则获得[战意激增·450%]，否则获得[二段连击]", "legend") is None


def test_real_lingchu_conditional_clauses():
    from aoqi_sim.clauses import _STATUSES
    from aoqi_sim.skills import split_clauses

    attack = tr("出手前，若攻击神盾或神平衡精灵，则获得[战意激增·400%]，否则获得[二段连击]")
    assert len(attack["triggers"]) == 2
    raw = "3.进入战斗时，获得[气运纵横]；若自身有[龙尊权能]状态，则额外获得[命运领域·空]；"
    condition = next(part for part in split_clauses(raw) if part.startswith("若"))
    assert "命运领域·空" in _STATUSES
    # 「则额外获得[X]」承接同句前半段的「进入战斗时」：按开战翻译（四只我自不休的[命运领域]）
    only_clause = tr(condition, "legend")
    assert only_clause["triggers"][0]["when"] == "开战"
    assert only_clause["triggers"][0]["if"] == {"owner.status": "龙尊权能"}
    assert only_clause["triggers"][0]["do"] == [
        {"effect": "加状态", "name": "命运领域·空", "tags": ["灵初", "正面"], "max_stacks": 1}]


def test_conditional_target_status_actions_run_before_attack():
    p = tr("出手前，若攻击神盾精灵，则令目标获得[灵力枷锁]", "normal")
    actor = make_unit(0, 1, 0, plugins=[{"id": p["id"], "plugin": p}])
    target = make_unit(1, 2, 0, hp=10000, job=24)
    engine = Engine(make_input([actor, target]), {}, handlers={})
    engine.begin()

    engine.execute(engine.units["0:1"], "normal", actor["skills"]["normal"], targets=["1:2"])

    assert engine.statuses.has("1:2", "灵力枷锁")


@pytest.mark.parametrize("job, expected", [(24, "damage"), (21, "extra")])
def test_conditional_attack_job_end_to_end(job, expected):
    p = tr("出手前，若攻击神盾或神平衡精灵，则获得[战意激增·450%]，否则获得[二段连击]", "normal")
    actor = make_unit(0, 1, 0, plugins=[{"id": p["id"], "plugin": p}])
    target = make_unit(1, 2, 0, hp=10000, job=job)
    engine = Engine(make_input([actor, target]), {}, handlers={})
    engine.begin()

    damage = engine.execute(engine.units["0:1"], "normal", actor["skills"]["normal"], targets=["1:2"])

    if expected == "damage":
        assert damage == [2750]
        assert not engine.pending_extra
    else:
        assert len(engine.pending_extra) == 2
        assert all(item == ("0:1", "二段连击") for item in engine.pending_extra)


def test_partial_translation_same_as_translate_when_complete():
    from aoqi_sim.clauses import translate_partial
    p, rest = translate_partial("出手后，获得[连击]", "ultimate", "子句:1:ultimate:1")
    assert rest == [] and p == tr("出手后，获得[连击]")


def test_scoped_condition_leftover_rejects_whole_clause():
    # 剩余片段里有「每…」这类修饰整句的条件时，不能只翻其中无条件的部分
    clause = "出手后，获得[伤害提升·10%]，每有1位敌阵精灵死亡，额外获得[固伤提升·1000]"
    plugin, rest = translate_partial(clause, "normal", "子句:测试")
    assert plugin is None and rest == [clause]


def test_trailing_duration_applies_to_adjacent_statuses():
    # 末尾括号里的持续时间同时适用于前面的状态和后加的[无视格挡]
    plugin, leftovers = translate_partial("出手前，获得[暴伤提升·100%]与[无视格挡]（持续1次完整出手）", "ultimate", "x")
    effects = plugin["triggers"][0]["do"]
    assert effects[0]["name"] == "暴伤提升" and effects[0]["duration"] == {"unit": "出手", "left": 1}
    assert effects[1]["name"] == "无视格挡" and effects[1]["duration"] == {"unit": "出手", "left": 1}
    assert leftovers == []


def test_trigger_limits_include_only_and_all_effects_forms():
    trigger = only(tr("出手后，令自身获得自身80%基础生命值上限的灵盾值（仅触发1次）"))
    assert trigger["limit"] == {"per_battle": 1}

    for prefix in ("所有效果", "上述所有效果"):
        trigger = only(tr("出手后，获得[免疫]（持续1次受击；%s仅触发2次）" % prefix))
        assert trigger["limit"] == {"per_battle": 2}
        assert trigger["do"][0]["duration"] == {"unit": "受击", "left": 1}

    trigger = only(tr("出手后，获得[免疫]（每个大回合仅触发2次）"))
    assert trigger["limit"] == {"per_round": 2}


def test_psychic_consumption_tier_translates_first_band():
    clause = "通灵时，根据消耗通灵之魂的数量获得额外效果：\n消耗4点及以上：获得[连携]"
    plugin, rest = translate_partial(clause, "legend", "子句:1:legend:1")
    assert plugin is not None and rest == []
    trigger = only(plugin)
    assert trigger["when"] == "通灵"
    assert trigger["if"] == {"actor.is_owner": True, "event.psychic_consumed_gte": 4}
    assert trigger["do"] == [{"effect": "额外出手", "kind": "连携"}]


def test_psychic_cumulative_consumption_translates_permanent_statuses_once():
    for clause, threshold, names in (
            ("通灵累计消耗24点通灵之魂后，获得[伤害提升·50%]", 24, ["伤害提升"]),
            ("通灵累计消耗48点通灵之魂后，获得[受伤降低·20%]与[伤害提升·50%]", 48,
             ["受伤降低", "伤害提升"])):
        plugin, rest = translate_partial(clause, "legend", "子句:1:legend:%d" % threshold)
        assert plugin is not None and rest == []
        trigger = only(plugin)
        assert trigger["when"] == "通灵"
        assert trigger["if"] == {"actor.is_owner": True, "owner.psychic_total_gte": threshold}
        assert trigger["limit"] == {"per_battle": 1}
        assert [effect["name"] for effect in trigger["do"]] == names
        assert all("duration" not in effect for effect in trigger["do"])


def test_first_death_clause_counts_each_spirit_once():
    clause = "己阵与敌阵精灵死亡后，令灵初正理获得1点[轮回灵力]（每位精灵仅触发1次）"
    plugin, rest = translate_partial(clause, "legend", "子句:1:legend:1")
    assert plugin is not None and rest == []
    assert plugin["triggers"][0]["when"] == "首次死亡"
    assert plugin["triggers"][0]["do"] == [{"effect": "改计数", "name": "轮回灵力", "value": 1}]


def test_wide_strike_status_is_accepted_with_duration_and_trigger_limit():
    clause = "出手前，获得[广域打击·1]（持续1次出手，仅触发1次）"
    plugin, rest = translate_partial(clause, "ultimate", "子句:1:ultimate:1")
    assert plugin is not None and rest == []
    trigger = only(plugin)
    assert trigger["do"][0]["name"] == "广域打击"
    assert trigger["do"][0]["duration"] == {"unit": "出手", "left": 1}
    assert trigger["limit"] == {"per_battle": 1}


def test_contract_summon_prefix_is_normalized_for_translate_and_partial():
    clause = "若携带契约精灵，则在进入战斗时召唤契约精灵，并令自身的契约精灵获得[免疫]（持续1次受击）"
    plugin = translate(clause, "legend", "子句:1:legend:1")
    assert plugin is not None
    trigger = only(plugin)
    assert trigger["when"] == "开战"
    assert trigger["if"] == {"owner.has_contract": True}
    assert trigger["target"] == "自身契约精灵"
    assert trigger["do"][0]["duration"] == {"unit": "受击", "left": 1}

    clause = "若携带契约精灵，则在进入战斗时召唤契约精灵，并令自身的契约精灵获得[受伤降低·30%]"
    plugin, rest = translate_partial(clause, "legend", "子句:1:legend:2")
    assert plugin is not None and rest == []
    trigger = only(plugin)
    assert trigger["when"] == "开战"
    assert trigger["if"] == {"owner.has_contract": True}
    assert trigger["do"][0]["params"] == {"value": 0.3}


def test_contract_summon_prefix_supports_permanent_and_multiple_effects():
    clause = "若携带契约精灵，则在进入战斗时召唤契约精灵，并令自身的契约精灵永久获得[固伤提升·1200]"
    plugin, rest = translate_partial(clause, "legend", "子句:1:legend:3")
    assert plugin is not None and rest == []
    trigger = only(plugin)
    assert trigger["when"] == "开战" and trigger["if"] == {"owner.has_contract": True}
    assert trigger["do"][0]["name"] == "固伤提升"
    assert trigger["do"][0]["params"] == {"value": 1200.0}
    assert "duration" not in trigger["do"][0]

    clause = ("若携带契约精灵，则在进入战斗时召唤契约精灵，并令自身与自身的神平衡或神盾契约精灵"
              "获得[固伤降低·2000]，令自身的神速或神攻契约精灵获得[全伤提升·2000]")
    plugin, rest = translate_partial(clause, "legend", "子句:1:legend:4")
    assert plugin is not None and rest == []
    assert len(plugin["triggers"]) == 2
    assert all(trigger["when"] == "开战" for trigger in plugin["triggers"])
    assert all(trigger["if"] == {"owner.has_contract": True} for trigger in plugin["triggers"])


@pytest.mark.parametrize("source", ["normal", "ultimate", "legend"])
def test_contract_summon_only_clause_is_registered_as_engine_managed(source):
    clause = "若携带契约精灵，则在进入战斗时召唤契约精灵"
    unit = make_unit(0, 1, 0)
    legend = clause if source == "legend" else ""
    if source != "legend":
        unit["skills"][source]["clauses"] = [clause]

    result = assemble_unit(unit, legend, set(), ())

    assert result["clauses"] == []
    assert not any(isinstance(item, dict) and item.get("id", "").startswith("子句:")
                   for item in unit["plugins"])


def test_strength_power_upgrade_annotation_requires_a_duration():
    trigger = only(tr("进入战斗时，获得[战略闪避]（持续1个大回合；可消耗440点[强化之力]强化至永久生效）",
                      "legend"))
    assert trigger["do"][0]["duration"] == {"unit": "大回合", "left": 1}
    assert trigger["do"][0]["upgrade"] == {"kind": "强化之力", "value": 440}

    assert tr("进入战斗时，获得[战略闪避]（可消耗440点[强化之力]强化至永久生效）",
              "legend") is None
    assert tr("出手后，获得400点[格挡之力]（可消耗440点[强化之力]强化至永久生效）") is None


@pytest.mark.parametrize("upgrade", [
    {}, {"kind": "抵抗之力", "value": 1}, {"kind": "强化之力", "value": 0},
    {"kind": "强化之力", "value": 1.5}, {"kind": "强化之力", "value": True},
    {"kind": "强化之力", "value": 1, "extra": 0},
])
def test_status_upgrade_validation_rejects_invalid_values(upgrade):
    with pytest.raises(PluginError):
        validate_effect({"effect": "加状态", "name": "战略闪避", "duration": {"unit": "大回合", "left": 1},
                         "upgrade": upgrade}, "测试")


def test_status_upgrade_validation_requires_duration_and_status_effect():
    with pytest.raises(PluginError):
        validate_effect({"effect": "加状态", "name": "战略闪避",
                         "upgrade": {"kind": "强化之力", "value": 440}}, "测试")
    with pytest.raises(PluginError):
        validate_effect({"effect": "改气势", "value": 1,
                         "upgrade": {"kind": "强化之力", "value": 440}}, "测试")


@pytest.mark.parametrize("pool,expected_duration,expected_left", [
    (440, None, 0), (439, {"unit": "大回合", "left": 1}, 439),
])
def test_strength_power_upgrade_makes_status_permanent_when_paid(pool, expected_duration, expected_left):
    plugin = tr("进入战斗时，获得[战略闪避]（持续1个大回合；可消耗440点[强化之力]强化至永久生效）",
                "legend")
    unit = make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}])
    unit["panel"]["强化之力"] = pool
    engine = Engine(make_input([unit, make_unit(1, 2, 0)]), {}, handlers={}, scene_handlers={})

    engine.begin()

    status = engine.statuses.get("0:1", "战略闪避")
    assert status is not None
    assert status.duration == expected_duration
    assert engine.powers[("0:1", "强化之力")] == expected_left


def test_status_cost_is_paid_before_permanent_upgrade():
    plugin = {"id": "子句:1:legend:1", "name": "子句", "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身", "do": [{
            "effect": "加状态", "name": "战略闪避", "duration": {"unit": "大回合", "left": 1},
            "cost": {"kind": "强化之力", "value": 100},
            "upgrade": {"kind": "强化之力", "value": 440},
        }]}
    ]}
    unit = make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}])
    unit["panel"]["强化之力"] = 539
    engine = Engine(make_input([unit, make_unit(1, 2, 0)]), {}, handlers={}, scene_handlers={})

    engine.begin()

    status = engine.statuses.get("0:1", "战略闪避")
    assert status is not None and status.duration == {"unit": "大回合", "left": 1}
    assert engine.powers[("0:1", "强化之力")] == 439


def test_psychic_soul_reduction_and_gain_clauses():
    trigger = only(tr("出手后，降低敌阵4点通灵之魂"))
    assert trigger["when"] == "出手结算后"
    assert trigger["if"] == {"actor.is_owner": True, "skill.kind": "ultimate"}
    assert trigger["target"] == "自身"
    assert trigger["do"] == [{"effect": "改阵营资源", "resource": "通灵之魂", "value": -4, "side": "敌阵"}]

    trigger = only(tr("攻击属性克制的目标后，降低敌阵1点通灵之魂", "legend"))
    assert trigger["when"] == "受击后"
    assert trigger["if"] == {"actor.is_owner": True, "target.restrained": True}
    assert trigger["target"] == "自身"
    assert trigger["do"][0]["value"] == -1 and trigger["do"][0]["side"] == "敌阵"

    trigger = only(tr("出手后，吸收敌阵2点通灵之魂"))
    assert trigger["target"] == "自身"
    assert trigger["do"] == [
        {"effect": "改阵营资源", "resource": "通灵之魂", "value": -2, "side": "敌阵"},
        {"effect": "改阵营资源", "resource": "通灵之魂", "value": 2, "side": "己阵"},
    ]

    trigger = only(tr("出手后，降低敌阵1点通灵之魂、获得2点通灵之魂"))
    assert [effect["value"] for effect in trigger["do"]] == [-1, 2]
    assert [effect["side"] for effect in trigger["do"]] == ["敌阵", "己阵"]

    trigger = only(tr("受到伤害后，获得2点通灵之魂（可触发3次）", "legend"))
    assert trigger["when"] == "受击后"
    assert trigger["if"] == {"target.is_owner": True, "event.damage_positive": True}
    assert trigger["limit"] == {"per_battle": 3}
    assert trigger["do"] == [{"effect": "改阵营资源", "resource": "通灵之魂", "value": 2, "side": "己阵"}]


@pytest.mark.parametrize("clause", [
    "出手后，获得自身50%基础生命值上限的灵盾值（可触发3次），获得4点通灵之魂",
    "出手后，获得自身75%基础生命值上限的灵盾值（可触发3次），并降低敌阵3点通灵之魂",
    "出手后，令自身获得自身50%基础生命值上限的灵盾值（可触发3次），并吸收敌阵2点通灵之魂",
])
def test_soul_fragment_is_not_bound_by_neighbour_limit(clause):
    """只有灵盾写了「可触发3次」：次数限制只管紧跟它的灵盾（通灵师第一批口径，待验证）；
    通灵之魂片段单独成一个不带限制的触发器，整句与部分翻译都不再留下未翻译片段。"""
    for plugin in (translate(clause, "ultimate", "子句:0:ultimate:1"),
                   translate_partial(clause, "ultimate", "子句:0:ultimate:1")[0]):
        load_plugin(plugin)
        shield, soul = plugin["triggers"]
        assert shield["limit"] == {"per_battle": 3}
        assert [effect["effect"] for effect in shield["do"]] == ["加灵盾"]
        assert "limit" not in soul
        assert all(effect["resource"] == "通灵之魂" for effect in soul["do"])
    assert translate_partial(clause, "ultimate", "子句:0:ultimate:1")[1] == []


def test_incoming_attack_and_attack_after_conditions_use_distinct_owners():
    plugin, rest = translate_partial("受到攻击后，若自身持有灵盾，降低敌阵1点通灵之魂", "legend", "子句:0:legend:1")
    assert plugin is None or rest
    # 闪避建模后「若触发免疫/闪避」按受击结果条件翻译（event.immune / event.dodged）
    plugin, rest = translate_partial("受到攻击后，若触发免疫，则获得2点通灵之魂（可触发2次）", "legend", "子句:0:legend:1")
    assert rest == [] and only(plugin)["if"]["event.immune"] is True

    trigger = only(tr("受到攻击后，获得1点通灵之魂", "legend"))
    assert trigger["when"] == "受击后"
    assert trigger["if"] == {"target.is_owner": True}

    plugin = tr("攻击后，获得1点通灵之魂", "ultimate")
    trigger = only(plugin)
    assert trigger["when"] == "受击后"
    assert trigger["if"] == {"actor.is_owner": True, "skill.kind": "ultimate"}

    plugin, rest = translate_partial(
        "攻击后，令目标降低气势100点（目标可消耗165点[抵抗之力]令该效果无效；每个大回合仅触发1次）",
        "legend", "子句:0:legend:2")
    assert plugin is not None and rest == []
    trigger = only(plugin)
    assert trigger["when"] == "受击后"
    assert trigger["if"] == {"actor.is_owner": True}
    assert trigger["target"] == "目标"
    assert trigger["limit"] == {"per_round": 1}
    assert trigger["do"][0]["cost"] == {"kind": "抵抗之力", "value": 165}


@pytest.mark.parametrize("clause,source,when,selector,effect,limit", [
    ("出手后，令己阵生命值最低的2位精灵恢复自身30%基础生命值上限的生命值（可触发3次）",
     "ultimate", "出手结算后", "己阵生命值最低2位",
     {"effect": "回血", "base_hp_rate": 0.3, "revive": True}, {"per_battle": 3}),
    ("受到伤害后，令己阵生命值最低的1位精灵恢复自身100%基础生命值上限的生命值（可触发2次）",
     "legend", "受击后", "己阵生命值最低1位",
     {"effect": "回血", "base_hp_rate": 1.0, "revive": True}, {"per_battle": 2}),
    ("出手后，令己阵生命值最低的1位精灵恢复自身50%基础生命值上限的生命值（可触发3次）",
     "ultimate", "出手结算后", "己阵生命值最低1位",
     {"effect": "回血", "base_hp_rate": 0.5, "revive": True}, {"per_battle": 3}),
    ("出手后，令己阵生命值最低的2位存活精灵恢复自身基础生命值上限20%的生命值",
     "ultimate", "出手结算后", "己阵存活生命值最低2位",
     {"effect": "回血", "base_hp_rate": 0.2}, None),
    ("出手后，令己阵生命值最低的1位精灵获得自身30%基础生命值上限的灵盾值",
     "ultimate", "出手结算后", "己阵存活生命值最低1位",
     {"effect": "加灵盾", "base_hp_rate": 0.3}, None),
])
def test_lowest_health_heal_and_shield_sentences_translate_to_valid_plugins(
        clause, source, when, selector, effect, limit):
    plugin_data = translate(clause, source, "skill.lowest-health")
    assert plugin_data is not None
    loaded = load_plugin(plugin_data)
    trigger = only(loaded)
    assert trigger["when"] == when
    assert trigger["target"] == selector
    assert trigger["do"] == [effect]
    assert trigger.get("limit") == limit


def test_lowest_health_heal_accepts_only_included_dead_annotation_on_supported_selector():
    clause = "出手后，令己阵生命值最低的2位精灵（包含死亡精灵）恢复自身30%基础生命值上限的生命值"
    plugin = translate(clause, "ultimate", "skill.lowest-health.dead")
    trigger = only(load_plugin(plugin))
    assert trigger["target"] == "己阵生命值最低2位"
    assert trigger["do"] == [{"effect": "回血", "base_hp_rate": 0.3, "revive": True}]

    other = "出手后，令己阵所有精灵（包含死亡精灵）获得[暴击率提升·100%]"
    assert translate(other, "ultimate", "skill.lowest-health.other") is None
    assert translate_partial(other, "ultimate", "skill.lowest-health.other") == (None, [other])


@pytest.mark.parametrize("condition", ["自身有[龙尊权能]", "自身拥有[龙尊权能]"])
def test_owner_status_condition_without_status_suffix(condition):
    clause = "出手前，若%s，则令己阵生命值最低的1位精灵恢复自身30%%基础生命值上限的生命值" % condition
    plugin_data = translate(clause, "ultimate", "skill.lowest-health.condition")
    assert plugin_data is not None
    trigger = only(load_plugin(plugin_data))
    assert trigger["if"]["owner.status"] == "龙尊权能"
    assert trigger["target"] == "己阵生命值最低1位"


def test_same_row_lowest_health_other_spirit_remains_untranslated():
    clause = "出手后，令自身与同横排生命值最低1位其他精灵恢复自身30%基础生命值上限的生命值"
    assert translate(clause, "ultimate", "skill.same-row-lowest") is None


@pytest.mark.parametrize("clause,source,when,condition", [
    ("攻击前，获得400点[格挡之力]", "ultimate", "攻击前", {"actor.is_owner": True}),
    ("受到攻击前，获得400点[格挡之力]", "legend", "攻击前", {"target.is_owner": True}),
    ("完整出手后，获得400点[格挡之力]", "ultimate", "出手结算后", {"actor.is_owner": True}),
    ("己阵完整回合结束后，获得400点[格挡之力]", "legend", "完整回合结束后",
     {"event.side": "己阵"}),
    ("每5个己阵完整回合结束后，就获得400点[格挡之力]", "legend", "完整回合结束后",
     {"event.side": "己阵", "event.team_turns_mod": 5}),
    ("首次通灵时，获得400点[格挡之力]", "legend", "通灵",
     {"actor.is_owner": True, "owner.psychic_nth": {"eq": 1}}),
    ("后续通灵时，获得400点[格挡之力]", "legend", "通灵",
     {"actor.is_owner": True, "owner.psychic_nth": {"gte": 2}}),
])
def test_additional_timing_heads(clause, source, when, condition):
    trigger = only(tr(clause, source))
    assert trigger["when"] == when
    assert trigger["if"] == condition


def test_attack_before_partial_status_translation_keeps_unknown_status():
    # [冥翼诅咒]在专用状态第 2 批 C2 里登记并实现了词条插件，因此两项宾语现在都能翻译
    clause = "攻击前，令目标获得[疗愈衰减·75%]和1次[冥翼诅咒]"
    plugin, rest = translate_partial(clause, "legend", "clause.attack-before.partial")
    assert plugin is not None
    assert plugin["triggers"][0]["when"] == "攻击前"
    assert plugin["triggers"][0]["if"] == {"actor.is_owner": True}
    assert plugin["triggers"][0]["do"] == [
        {"effect": "加状态", "name": "疗愈衰减", "params": {"value": 0.75},
         "tags": ["灵初", "负面"], "max_stacks": 1},
        {"effect": "加状态", "name": "冥翼诅咒", "charges": 1,
         "tags": ["灵初", "负面"], "max_stacks": 1}]
    assert rest == []


@pytest.mark.parametrize("clause,selector", [
    ("攻击前，令目标降低[格挡之力]400点", "目标"),
    ("攻击前，令目标降低400点[格挡之力]", "目标"),
    ("攻击前，令自身降低[格挡之力]400点", "自身"),
    ("攻击前，令自身降低400点[格挡之力]", "自身"),
])
def test_lower_block_power_translates(clause, selector):
    trigger = only(tr(clause, "legend"))
    assert trigger["target"] == selector
    assert trigger["do"] == [{"effect": "改计数", "name": "格挡之力", "value": -400}]


def test_lower_block_power_allows_only_trigger_limit_annotation():
    trigger = only(tr("攻击前，令目标降低[格挡之力]400点（可触发3次）", "legend"))
    assert trigger["limit"] == {"per_battle": 3}
    assert tr("攻击前，令目标降低400点[格挡之力]（持续1个大回合）", "legend") is None


def test_exact_team_turn_sentences_translate_with_limit_and_revive():
    trigger = only(tr("己阵完整回合结束后，获得暴击率永久提升10%（可触发6次）", "legend"))
    assert trigger["when"] == "完整回合结束后"
    assert trigger["if"] == {"event.side": "己阵"}
    assert trigger["limit"] == {"per_battle": 6}
    # F 系列 S8 之后：无持续时间的特殊属性提升是永久面板累加（属性加成），每次触发都 +10%
    assert trigger["do"] == [{"effect": "属性加成", "stat": "暴击率", "value": 0.1}]

    trigger = only(tr(
        "每5个己阵完整回合结束后，就令己阵生命值最低的1位精灵恢复自身基础生命值上限30%的生命值"
        "（可触发3次）", "legend"))
    assert trigger["when"] == "完整回合结束后"
    assert trigger["if"] == {"event.side": "己阵", "event.team_turns_mod": 5}
    assert trigger["target"] == "己阵生命值最低1位"
    assert trigger["do"] == [{"effect": "回血", "base_hp_rate": 0.3, "revive": True}]
    assert trigger["limit"] == {"per_battle": 3}


def test_new_heads_keep_attack_status_condition_and_choose_damage_timing():
    damage = only(tr("攻击带有灵初负面的精灵后，令目标受到自身25%双攻最大值的毁灭伤害", "legend"))
    assert damage["when"] == "出手结算后"
    assert damage["if"] == {"actor.is_owner": True, "target.status_tags": ["灵初", "负面"]}
    assert damage["do"] == [{"effect": "毁灭伤害", "rate": 0.25}]
    resource = only(tr("攻击带有灵初负面的精灵后，降低敌阵1点通灵之魂", "legend"))
    assert resource["when"] == "受击后"
    assert resource["if"] == {"actor.is_owner": True, "target.status_tags": ["灵初", "负面"]}
    normal = only(tr("攻击带有灵初负面的精灵后，降低敌阵1点通灵之魂", "normal"))
    assert normal["if"]["skill.kind"] == "normal"


def test_attack_before_extra_action_is_rejected():
    assert tr("攻击前，获得[二段连击]", "legend") is None


def test_shared_effect_limit_on_attack_taken_before_shares_three_uses():
    clause = ("受到攻击前，令自身获得200点[格挡之力]，令目标降低200点[格挡之力]"
              "（上述所有效果可触发3次）")
    plugin = translate(clause, "legend", "clause.attack-taken-before")
    assert plugin is not None
    assert len(plugin["triggers"]) == 2
    assert all(trigger["limit"] == {"per_battle": 3, "group": "受到攻击前上述效果",
                                    "group_mode": "same_event"}
               for trigger in plugin["triggers"])
    assert [trigger["target"] for trigger in plugin["triggers"]] == ["自身", "行动者"]


@pytest.mark.parametrize("heal_text,rate", [
    ("恢复自身30%基础生命值上限的生命值", 0.3),
    ("恢复自身基础生命值上限20%的生命值", 0.2),
])
def test_self_heal_keeps_both_base_hp_rate_writings(heal_text, rate):
    trigger = only(tr("出手后，%s" % heal_text))
    assert trigger["target"] == "自身"
    assert trigger["do"] == [{"effect": "回血", "base_hp_rate": rate}]


def test_lowest_health_heal_rejects_non_limit_annotation():
    clause = "出手后，令己阵生命值最低的1位精灵恢复自身30%基础生命值上限的生命值（持续1次出手）"
    assert translate(clause, "ultimate", "skill.lowest-health.duration") is None


def test_healing_decay_status_translates_with_percentage_value():
    trigger = only(tr("出手前，令目标获得[疗愈衰减·60%]", "ultimate"))
    assert trigger["target"] == "目标"
    assert trigger["do"] == [{"effect": "加状态", "name": "疗愈衰减", "tags": ["灵初", "负面"],
                              "max_stacks": 1, "params": {"value": 0.6}}]


def test_concentration_vigour_reserve_superseal_and_ignore_block_translate():
    concentration = only(tr("出手后，令自身获得[集中·全体]（持续2个敌阵完整回合）"))
    assert concentration["do"] == [{"effect": "加状态", "name": "集中·全体", "tags": ["正面"],
                                     "max_stacks": 1,
                                     "duration": {"unit": "对方完整回合", "left": 2}}]
    assert tr("出手后，令自身获得[集中·前排]") is None
    seal = only(tr("出手后，令目标获得[灵力枷锁]（持续3个己阵完整回合）"))
    assert seal["do"][0]["duration"] == {"unit": "对方完整回合", "left": 3}
    reserve = only(tr("出手后，令自身获得1次[回气储备]"))
    assert reserve["do"] == [{"effect": "加状态", "name": "回气储备", "tags": ["灵初", "正面"],
                              "max_stacks": 1, "charges": 1}]
    seal = only(tr("出手前，令目标获得[超杀封印]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）"))
    assert seal["do"] == [{"effect": "加状态", "name": "超杀封印", "tags": ["灵初", "负面"],
                            "max_stacks": 1, "duration": {"unit": "出手", "left": 1},
                            "cost": {"kind": "抵抗之力", "value": 264}}]
    ignore = only(tr("进入战斗时，获得[无视格挡]", "legend"))
    assert ignore["do"] == [{"effect": "加状态", "name": "无视格挡", "tags": ["正面"], "max_stacks": 1}]


def test_lower_vigour_translates_with_resistance_and_enemy_row_selector():
    lowered = only(tr("出手后，令目标降低气势100点（目标可消耗165点[抵抗之力]令该效果无效）"))
    assert lowered["target"] == "目标"
    assert lowered["do"] == [{"effect": "改气势", "value": -100,
                               "cost": {"kind": "抵抗之力", "value": 165}}]
    row = only(tr("前3个大回合开始时，令敌阵同横排站位最前的1位精灵降低气势100点"
                  "（目标可消耗165点[抵抗之力]令该效果无效）", "legend"))
    assert row["target"] == "敌阵同横排首位"
    assert row["do"] == [{"effect": "改气势", "value": -100,
                          "cost": {"kind": "抵抗之力", "value": 165}}]


def test_lower_vigour_rejects_unknown_notes_and_target_without_action_timing():
    assert tr("出手后，令目标降低气势100点（持续1次出手）") is None
    assert tr("出手后，令目标降低气势100点（目标可消耗10点[强化之力]令该效果无效）") is None
    assert tr("进入战斗时，令目标降低气势100点（目标可消耗165点[抵抗之力]令该效果无效）",
              "legend") is None


def test_status_with_its_own_paren_keeps_duration_beside_permanent_status():
    # 女帝 6964：括号紧跟[集中·全体]，[免疫之力]是永久的，不算「并列持续时间不明确」
    trigger = only(tr("进入战斗时，获得[集中·全体]（持续1次受击）与[免疫之力]", "legend"))
    assert [(e["name"], e.get("duration")) for e in trigger["do"]] == [
        ("集中·全体", {"unit": "受击", "left": 1}), ("免疫之力", None)]


def test_whole_limit_shared_by_several_objects_is_one_limit():
    # 「所有效果仅触发1次」作用在两个宾语上：合并后只有一个限制（曾因短路求值误判为两个不同限制）
    plugin, rest = translate_partial(
        "出手后，令自身变身为圣剑形态，并获得1次[回气储备]与1次[连携]（所有效果仅触发1次）", "ultimate", "x")
    assert rest == ["令自身变身为圣剑形态"]
    assert plugin["triggers"][0]["limit"] == {"per_battle": 1}


def test_link_reserve_and_life_supply_entries_translate():
    link = only(tr("出手后，令自身获得1次[连携储备]"))
    assert link["do"] == [{"effect": "加状态", "name": "连携储备", "tags": ["灵初", "正面"],
                           "max_stacks": 1, "charges": 1}]

    rate = only(tr("出手后，获得[生命补给·25%]（可触发3次）"))
    assert rate["do"][0]["name"] == "生命补给"
    assert rate["do"][0]["tags"] == ["灵初", "正面"]
    assert rate["do"][0]["params"] == {"rate": 0.25}
    assert rate["limit"] == {"per_battle": 3}

    fixed = only(tr("出手后，获得[生命补给·200000]"))
    assert fixed["do"][0]["params"] == {"value": 200000}


@pytest.mark.parametrize("arg", ["0", "0%", "-1", "-1%"])
def test_life_supply_rejects_non_positive_parameters(arg):
    assert tr("出手后，获得[生命补给·%s]" % arg) is None
