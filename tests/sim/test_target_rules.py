from aoqi_sim.rules import RULE_STATUS
from aoqi_sim.rules import target as target_rules


def choose(rule, attacker_slot, enemies, focus=None, hidden=None, power=None, restrained=None):
    picker = getattr(target_rules, "pick_by_rule", None)
    assert callable(picker)
    return picker(rule, attacker_slot, enemies, focus or set(), hidden or set(), power or {}, restrained or set())


def test_target_rule_picker_is_registered_as_unverified():
    assert "技能选目标规则" in RULE_STATUS
    assert RULE_STATUS["技能选目标规则"].startswith("待验证（")
    assert "未经战报验证" in RULE_STATUS["技能选目标规则"]


def test_horizontal_last_uses_base_row_and_farthest_depth_then_uid():
    enemies = [("base", 0), ("far-b", 6), ("far-a", 6), ("other-row", 7)]
    assert choose({"kind": "横排最后"}, 0, enemies) == "far-a"


def test_behind_adjacent_uses_cell_after_base_or_returns_base():
    enemies = [("base", 0), ("behind-b", 3), ("behind-a", 3), ("other", 4)]
    assert choose({"kind": "身后相邻"}, 0, enemies) == "behind-a"
    assert choose({"kind": "身后相邻"}, 0, [("base", 0), ("other", 4)]) == "base"


def test_power_rules_ignore_hidden_when_possible_and_sort_by_power_slot_uid():
    enemies = [("b", 1), ("a", 0), ("hidden", 2)]
    power = {"a": 50, "b": 50, "hidden": 999}
    assert choose({"kind": "战力最高"}, 0, enemies, hidden={"hidden"}, power=power) == "a"
    assert choose({"kind": "战力最低"}, 0, enemies, hidden={"hidden"}, power=power) == "a"
    assert choose({"kind": "战力最高"}, 0, [("hidden", 2)], hidden={"hidden"}, power=power) == "hidden"


def test_power_rules_are_overridden_by_focus():
    # 炽狱狂神·龙炎 6567「攻击敌阵极限战斗力最高」：敌阵有[集中·全体]时改打带[集中]的一位
    # （e21-e5 终湮魔誓 7573、尼莫妮vs女帝 女帝 6964，用户 2026-10-27 确认）
    enemies = [("strong", 0), ("focus", 8), ("weak", 4)]
    power = {"strong": 32288, "focus": 29700, "weak": 20000}
    assert choose({"kind": "战力最高"}, 0, enemies, power=power) == "strong"
    assert choose({"kind": "战力最高"}, 0, enemies, focus={"focus": "全体"}, power=power) == "focus"
    assert choose({"kind": "战力最低"}, 0, enemies, focus={"focus"}, power=power) == "focus"


def test_power_rules_return_none_when_any_candidate_power_is_missing_or_bool():
    # E 系列 10-21 之后：按战力选人新增「已知战力 ≤ 白板固定值 14186 视为低于缺战力单位」的规则，
    # 所以这里的已知战力用白板固定值之上的数值，保持本用例验证的「部分缺战力退回」口径。
    enemies = [("known", 0), ("unknown", 1)]
    assert choose({"kind": "战力最高"}, 0, enemies, power={"known": 10 ** 8, "unknown": None}) is None
    assert choose({"kind": "战力最低"}, 0, enemies, power={"known": 10 ** 8, "unknown": True}) is None


def test_hidden_and_restrained_rules_prioritize_matching_enemies():
    enemies = [("near", 0), ("far", 8)]
    assert choose({"kind": "优先隐身"}, 0, enemies, hidden={"far"}) == "far"
    assert choose({"kind": "优先隐身"}, 0, enemies) == "near"
    assert choose({"kind": "优先克制"}, 0, enemies, restrained={"far"}) == "far"
    assert choose({"kind": "优先克制"}, 0, enemies) == "near"


def test_each_row_front_rule_skips_hidden_rows_and_applies_focus():
    rule = {"kind": "各横排首位"}
    enemies = [("row0-hidden", 0), ("row0-visible", 3),
               ("row1-hidden-front", 1), ("row1-hidden-back", 4), ("row2-focus", 2)]
    hidden = {"row0-hidden", "row1-hidden-front", "row1-hidden-back"}
    assert choose(rule, 0, enemies, hidden=hidden) == "row0-visible"
    assert choose(rule, 0, enemies, focus={"row2-focus": "全体"}, hidden=hidden) == "row2-focus"
    assert choose(rule, 0, [("hidden-a", 0), ("hidden-b", 3)], hidden={"hidden-a", "hidden-b"}) is None


def test_target_rules_return_none_without_enemies():
    assert choose({"kind": "横排最后"}, 0, []) is None


# ---- 横排/纵列单目标路径的 [集中] 改写顺序（2026-11-11 第二十一轮 t6）----
#
# 语义：自然范围由**不含 [集中]** 的自然首选决定，再对这个自然行首/列首套一次 [集中] 改写，
# 与 `Engine.pick_targets` 的两阶段同序（`ignore_focus` 取自然首选 → 该行/列前 count 位 →
# 逐位 `apply_focus`）。旧写法先用**已被 [集中] 改写**的 base 定行/列、再取行首/列首，
# 等于把集中持有者又换回同行/同列首格。

def test_row_rule_single_target_keeps_focus_holder_instead_of_row_front():
    """横排 + [集中·全体]：自然行首是 1:2（row0），持有者 1:5 在 row1 且同排有更早的 1:9。

    旧写法：base 先被改写成 1:5 ⇒ 取 row1 行首 ⇒ **1:9**（把持有者又换掉了）；
    新写法：自然行首 1:2 → 改写一次 ⇒ **1:5**。
    """
    enemies = [("1:2", 0), ("1:3", 3), ("1:9", 1), ("1:5", 4)]
    assert choose({"kind": "横排"}, 6, enemies) == "1:2"
    assert choose({"kind": "横排"}, 6, enemies, focus={"1:5": "全体"}) == "1:5"


def test_column_rule_single_target_keeps_focus_holder_instead_of_column_front():
    """纵列 + [集中·纵向]：自然列首是 1:2（纵深 0），持有者 1:5 在同纵列（slot 1）。

    旧写法：base 被改写成 1:5 ⇒ 取该列首格 ⇒ **1:2**（改写被抹掉）；
    新写法：自然列首 1:2 → 改写一次 ⇒ **1:5**。
    """
    enemies = [("1:2", 0), ("1:5", 1), ("1:3", 3)]
    assert choose({"kind": "纵列"}, 6, enemies) == "1:2"
    assert choose({"kind": "纵列"}, 6, enemies, focus={"1:5": "纵向"}) == "1:5"


def test_row_rule_single_target_applies_horizontal_focus_inside_natural_row():
    """横排 + [集中·横向]：持有者 1:5 与自然行首 1:2 同横排（row0）但格子更靠后 ⇒ 改写成 1:5。

    旧写法取 row0 行首 ⇒ 1:2；新写法先自然行首再改写 ⇒ 1:5。
    """
    enemies = [("1:2", 0), ("1:3", 3), ("1:5", 6)]
    assert choose({"kind": "横排"}, 6, enemies, focus={"1:5": "横向"}) == "1:5"


def test_row_rule_single_target_ignores_focus_outside_natural_row():
    """横排 + [集中·横向]：持有者 1:5 在 row1、自然行首在 row0 ⇒ 不改写（保持 1:2）。"""
    enemies = [("1:2", 0), ("1:3", 3), ("1:5", 1)]
    assert choose({"kind": "横排"}, 6, enemies, focus={"1:5": "横向"}) == "1:2"


def test_row_and_column_rules_without_focus_keep_natural_line_front():
    """回归锁：没有 [集中] 时横排/纵列的单目标结果与改动前逐位相同（自然行首/列首）。"""
    enemies = [("1:2", 0), ("1:3", 3), ("1:9", 1), ("1:5", 4)]
    assert choose({"kind": "横排"}, 6, enemies) == "1:2"
    assert choose({"kind": "纵列"}, 6, enemies) == "1:2"
    # 自然首选换成 row1（攻击者在 row1）时：横排取该行首格 1:9；纵列取自然首选所在纵列（纵深 0）
    # 的首格 1:2（slot 0 比 slot 1 靠前）——都是纯几何，与改动前相同
    assert choose({"kind": "横排"}, 7, enemies) == "1:9"
    assert choose({"kind": "纵列"}, 7, enemies) == "1:2"
