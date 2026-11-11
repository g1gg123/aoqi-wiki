from aoqi_sim.skills import entry_refs, parse_param, parse_skill, split_clauses
from aoqi_sim.damage import skill_multiplier


LEI_ULT = ("出手前，若自身有[龙尊权能]，则根据当前大回合释放超杀的次数获得额外效果： 第1次：获得3点[战意]； "
           "第2次：获得1次[暴击蓄力·100%]； 第3次及以后：获得1次[连击]； 攻击1位精灵，造成666%攻击伤害； "
           "出手后，获得50点气势")
JI_LEGEND = ("1.拥有[灵初被动]； 2.拥有免疫气势降低效果，[受伤降低·30%]； 3.前3个大回合开始时，获得以下效果：己阵完整回合"
             "结束后，存活的灵初元素极获得1层[无极灵力]与自身25%基础生命值上限的灵盾值（持续3个己阵完整回合）")


def test_simple_attack():
    out = parse_skill("攻击1位精灵，造成200%攻击伤害")
    assert out == {"attack": {"count": 1, "phrase": "攻击1位精灵", "multiplier": 2.0, "damage_word": "攻击伤害"},
                   "clauses": []}


def test_attack_without_attack_word_and_trailing_clause():
    out = parse_skill("攻击1位精灵，造成333%伤害； 出手后，令自身获得50点气势")
    assert out["attack"]["multiplier"] == 3.33 and out["attack"]["damage_word"] == "伤害"
    assert out["clauses"] == ["出手后，令自身获得50点气势"]


def test_attack_in_middle_keeps_other_clauses():
    out = parse_skill(LEI_ULT)
    assert out["attack"]["multiplier"] == 6.66
    assert out["clauses"] == ["出手前，若自身有[龙尊权能]，则根据当前大回合释放超杀的次数获得额外效果： 第1次：获得3点[战意]",
                              "第2次：获得1次[暴击蓄力·100%]", "第3次及以后：获得1次[连击]", "出手后，获得50点气势"]


def test_total_damage_has_no_multiplier():
    desc = "攻击3位精灵，造成合计300%攻击伤害"
    out = parse_skill(desc)
    assert out == {"attack": None, "clauses": ["攻击3位精灵，造成合计300%攻击伤害"]}
    assert skill_multiplier(desc) is None
    out = parse_skill("攻击3位精灵，造成300%攻击伤害，伤害合计不超过上限")
    assert out["attack"]["count"] == 3 and out["attack"]["multiplier"] is None


def test_main_attack_multiplier_is_not_cleared_by_later_total_clause():
    desc = ("攻击1位精灵，造成300%攻击伤害；"
            "出手后，令目标所在横排精灵合计受到自身300%双攻最大值的毁灭伤害")
    out = parse_skill(desc)
    assert out["attack"]["multiplier"] == 3.0
    assert any("合计" in clause for clause in out["clauses"])
    assert parse_skill("攻击1位精灵，造成300%攻击伤害，伤害合计不超过上限")["attack"]["multiplier"] is None


def test_fixed_total_attack_splits_total_by_declared_count():
    desc = "攻击3位精灵，合计造成900%攻击伤害"

    out = parse_skill(desc)

    assert out == {"attack": {"count": 3, "phrase": "攻击3位精灵", "multiplier": 3.0,
                              "split_total": 9.0, "damage_word": "攻击伤害"},
                   "clauses": []}
    # damage_check 不知道实际受击目标数，合计写法仍按倍率未知跳过
    assert skill_multiplier(desc) is None


def test_area_total_attack_parses_split_total():
    # 精灵试用 trial-21：冥皇「攻击1纵列精灵，合计造成300%」只打到 1 个目标时按 300% 结算
    out = parse_skill("攻击1纵列精灵，合计造成300%攻击伤害；出手后，令目标受到自身200%双攻最大值的毁灭伤害")
    assert out["attack"] == {"count": 3, "phrase": "攻击1纵列精灵", "multiplier": 1.0,
                             "split_total": 3.0, "damage_word": "攻击伤害",
                             "target_rule": {"kind": "纵列"}}
    assert out["clauses"] == ["出手后，令目标受到自身200%双攻最大值的毁灭伤害"]
    assert parse_skill("攻击1横排2位精灵，合计造成400%攻击伤害")["attack"]["count"] == 2
    assert parse_skill("攻击1横排精灵，合计造成300%攻击伤害")["attack"]["split_total"] == 3.0
    assert parse_skill("攻击敌阵所有精灵，合计造成900%攻击伤害")["attack"]["count"] == 9


def test_row_total_attack_gains_horizontal_target_rule():
    """「攻击1横排N位精灵，合计造成X%」要带横排规则（第二十一轮，桶 A 的 206581）。

    官方原文 `SkillConfigSimple9999.as:4823-4825`（我自不休 6581 的超杀 206581）写的是
    「攻击1横排2位精灵，合计造成600%攻击伤害」；同一分支的「1纵列」早就写了 `{"kind": "纵列"}`，
    横排这一支之前漏了 ⇒ 退化成无约束的默认选目标（第二十轮桶 A 的 `nmn-vs-sbn` #19、
    `尼莫妮vs女帝` #18）。范围（count / 合计分摊）本来就解析对了，这里只锁「补上规则、别改别的」。
    """
    for desc, count, total in (("攻击1横排2位精灵，合计造成600%攻击伤害", 2, 6.0),
                               ("攻击1横排2位精灵，合计造成400%攻击伤害", 2, 4.0),
                               ("攻击1横排2位精灵，合计造成800%攻击伤害", 2, 8.0),
                               ("攻击1横排精灵，合计造成600%攻击伤害", 3, 6.0)):
        attack = parse_skill(desc)["attack"]
        assert attack["target_rule"] == {"kind": "横排"}, desc
        assert attack["count"] == count and attack["split_total"] == total, desc
    # 不是「1横排」的合计写法不许被这一支带走（行为零变化）
    for desc in ("攻击3位精灵，合计造成900%攻击伤害",
                 "攻击敌阵所有精灵，合计造成900%攻击伤害"):
        assert "target_rule" not in parse_skill(desc)["attack"], desc
    assert parse_skill("攻击1纵列精灵，合计造成300%攻击伤害")["attack"]["target_rule"] == {"kind": "纵列"}


def test_regular_attack_does_not_gain_split_total():
    out = parse_skill("攻击1位精灵，造成200%攻击伤害")

    assert out == {"attack": {"count": 1, "phrase": "攻击1位精灵", "multiplier": 2.0,
                              "damage_word": "攻击伤害"},
                   "clauses": []}
    assert skill_multiplier("攻击1位精灵，造成200%攻击伤害") == 2.0


def test_attack_with_suffix_in_same_segment():
    out = parse_skill("攻击1位精灵，造成200%攻击伤害，并令目标获得[灵力枷锁]")
    assert out["clauses"] == ["并令目标获得[灵力枷锁]"]


def test_passive_numbered_clauses():
    out = parse_skill(JI_LEGEND)
    assert out["attack"] is None
    assert out["clauses"][0] == "拥有[灵初被动]"
    assert out["clauses"][1] == "拥有免疫气势降低效果，[受伤降低·30%]"
    assert out["clauses"][2].startswith("前3个大回合开始时")


def test_empty_and_none():
    assert parse_skill(None) == {"attack": None, "clauses": []}
    assert parse_skill("") == {"attack": None, "clauses": []}
    assert split_clauses(" ；；; ") == []


def test_split_keeps_decimal_prefix():
    assert split_clauses("1.5倍伤害") == ["1.5倍伤害"]


def test_entry_refs():
    assert entry_refs(JI_LEGEND) == [("灵初被动", None), ("受伤降低", "30%"), ("无极灵力", None)]
    assert entry_refs("[连击][连击][死亡复生·50%][死亡复生·30%]") == [
        ("连击", None), ("死亡复生", "50%"), ("死亡复生", "30%")]
    assert entry_refs("[灵初·奇迹共缔]") == [("灵初·奇迹共缔", None)]
    assert entry_refs(None) == []


def test_parse_param():
    assert parse_param("30%") == 0.3
    assert parse_param("3000") == 3000.0
    assert parse_param("12.5%") == 0.125
    assert parse_param("x") is None and parse_param(None) is None and parse_param("30％") is None


def test_split_trims_numbering_and_mixed_separators():
    assert split_clauses(" 1. 拥有[连击] ; ; 2.拥有[战意]； 1.5倍伤害 ") == [
        "拥有[连击]", "拥有[战意]", "1.5倍伤害"]


def test_only_first_attack_is_extracted():
    out = parse_skill("出手前，攻击2位精灵，造成12.5%伤害，获得[战意]；攻击1位精灵，造成200%攻击伤害")
    assert out == {
        "attack": {"count": 2, "phrase": "攻击2位精灵", "multiplier": 0.125, "damage_word": "伤害"},
        "clauses": ["出手前，，获得[战意]", "攻击1位精灵，造成200%攻击伤害"],
    }


def test_total_in_other_clause_keeps_main_attack_multiplier():
    # 「合计」只看当前子句（207259 璨金超杀）：其他子句的合计不能清空主攻击倍率
    out = parse_skill("攻击1位精灵，造成200%攻击伤害；伤害合计不超过上限")
    assert out["attack"]["multiplier"] == 2.0
    assert out["clauses"] == ["伤害合计不超过上限"]
    # 同一子句里写「伤害合计不超过上限」仍判为倍率未知，不能误放开
    assert parse_skill("攻击1位精灵，造成200%攻击伤害，伤害合计不超过上限")["attack"]["multiplier"] is None


def test_split_ignores_semicolons_inside_parens():
    text = "出手后，获得[固伤提升·1200]（持续2次出手；可消耗440点[强化之力]强化至永久生效）；获得50点气势"
    assert split_clauses(text) == [
        "出手后，获得[固伤提升·1200]（持续2次出手；可消耗440点[强化之力]强化至永久生效）", "获得50点气势"]
    assert split_clauses("A(x;y);B") == ["A(x;y)", "B"]


def test_target_rule_attacks_preserve_phrase_count_and_damage_word():
    examples = [
        ("攻击目标所在横排最后1位精灵，造成100%伤害", "攻击目标所在横排最后1位精灵",
         1, 1.0, "伤害", "横排最后"),
        ("攻击目标所在横排最后2位精灵，造成200%攻击伤害", "攻击目标所在横排最后2位精灵",
         2, 2.0, "攻击伤害", "横排最后"),
        ("攻击敌阵极限战斗力最高1位精灵，造成200%攻击伤害", "攻击敌阵极限战斗力最高1位精灵",
         1, 2.0, "攻击伤害", "战力最高"),
        ("优先攻击敌阵极限战斗力最高的2位精灵，造成300%伤害", "优先攻击敌阵极限战斗力最高的2位精灵",
         2, 3.0, "伤害", "战力最高"),
        ("攻击敌阵极限战斗力最低的1位精灵，造成200%攻击伤害", "攻击敌阵极限战斗力最低的1位精灵",
         1, 2.0, "攻击伤害", "战力最低"),
        ("攻击目标身后且相邻2位精灵，造成200%攻击伤害", "攻击目标身后且相邻2位精灵",
         2, 2.0, "攻击伤害", "身后相邻"),
        ("优先攻击带有隐身状态的精灵，造成200%攻击伤害", "优先攻击带有隐身状态的精灵",
         1, 2.0, "攻击伤害", "优先隐身"),
        ("优先攻击属性克制的2位精灵，造成400%攻击伤害", "优先攻击属性克制的2位精灵",
         2, 4.0, "攻击伤害", "优先克制"),
        ("优先攻击属性克制的1位精灵1位精灵，造成200%攻击伤害",
         "优先攻击属性克制的1位精灵1位精灵", 1, 2.0, "攻击伤害", "优先克制"),
    ]
    for desc, phrase, count, multiplier, damage_word, rule_kind in examples:
        out = parse_skill(desc)
        assert out["attack"] == {
            "count": count, "phrase": phrase, "multiplier": multiplier,
            "damage_word": damage_word, "target_rule": {"kind": rule_kind}}
        assert out["clauses"] == []


def test_target_rule_attack_keeps_parenthetical_explanation_as_clause():
    desc = "攻击敌阵极限战斗力最高1位精灵，造成300%攻击伤害（若自身[斩神使命]次数耗尽，则强化至600%攻击伤害）"
    out = parse_skill(desc)
    assert out["attack"]["target_rule"] == {"kind": "战力最高"}
    assert out["clauses"] == ["（若自身[斩神使命]次数耗尽，则强化至600%攻击伤害）"]


def test_actionable_target_sentence_is_attack_with_actionable_rule():
    """「优先攻击1位可以行动的精灵，造成200%攻击伤害」（黯轨巡弋 7152）：原先未建模，现解析为 1 位的可行动优先攻击。"""
    desc = "优先攻击1位可以行动的精灵，造成200%攻击伤害"
    assert parse_skill(desc) == {"attack": {"count": 1, "phrase": "优先攻击1位可以行动的精灵", "multiplier": 2.0,
                                            "damage_word": "攻击伤害", "target_rule": {"kind": "可行动优先"}},
                                 "clauses": []}
