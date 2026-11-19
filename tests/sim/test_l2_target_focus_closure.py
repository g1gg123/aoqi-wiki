"""L2 实现轮回归锁（2026-11-19）：

锁定 3 项已由 2026-11-18/19 真机与全语料实证的 L2 目标选择修复：
1. `pick_by_rule` 在 `count=1` 时，`优先状态`（7257 2/2）、`优先隐身`（7346 2/2+2/2）、
   `优先克制`（7390 3/3+4/4）均在 `[集中·全体]` 窗口内被改写到持有者，窗口外按原规则命中；
2. `pick_targets` 的 `各横排首位`（206686 2/2）、`目标及相邻`（207618 4/4）、
   `目标与敌阵最后`（3/3）均接入两阶段「自然目标 + apply_focus 逐位改写并段」；
3. `_attackable` 排除 `ar=2` 携带神使（全语料 `is_chaser=True` 7012/7076 0/212 实证）。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.rules.target import pick_by_rule
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def test_priority_status_rewritten_by_focus_window_in_and_out():
    enemies = [("1:a", 1), ("1:b", 2), ("1:c", 7)]
    rule = {"kind": "优先状态", "status": "标记"}
    # 窗口内：[集中·全体] 改写赢
    assert pick_by_rule(rule, 0, enemies, {"1:c": "全体"}, set(), {}, set(), marked={"1:b"}) == "1:c"
    # 窗口外：优先状态规则赢
    assert pick_by_rule(rule, 0, enemies, {}, set(), {}, set(), marked={"1:b"}) == "1:b"


def test_priority_hidden_rewritten_by_focus_window_in_and_out():
    enemies = [("1:a", 1), ("1:b", 2), ("1:c", 7)]
    rule = {"kind": "优先隐身"}
    # 窗口内：[集中·全体] 改写赢（即使目标位本来是隐身单位）
    assert pick_by_rule(rule, 0, enemies, {"1:c": "全体"}, {"1:a"}, {}, set()) == "1:c"
    # 窗口外：优先隐身规则赢（不得被 pick_with_status 吞掉隐身目标）
    assert pick_by_rule(rule, 0, enemies, {}, {"1:a"}, {}, set()) == "1:a"


def test_priority_restraint_rewritten_by_focus_window_in_and_out():
    enemies = [("1:a", 1), ("1:b", 2), ("1:c", 7)]
    rule = {"kind": "优先克制"}
    # 窗口内：[集中·全体] 改写赢
    assert pick_by_rule(rule, 0, enemies, {"1:c": "全体"}, set(), {}, {"1:b"}) == "1:c"
    # 窗口外：优先克制规则赢
    assert pick_by_rule(rule, 0, enemies, {}, set(), {}, {"1:b"}) == "1:b"


def test_row_first_merges_all_three_rows_into_focus_holder():
    units = [
        make_unit(0, 1, 0, hp=10 ** 6),
        make_unit(1, 10, 0, hp=10 ** 6),
        make_unit(1, 11, 1, hp=10 ** 6),
        make_unit(1, 12, 2, hp=10 ** 6),
        make_unit(1, 13, 7, hp=10 ** 6),
    ]
    engine = Engine(make_input(units), {})
    engine.begin()
    skill = {"id": 206686, "target_rule": {"kind": "各横排首位"}}
    # 无集中：各横排首位 3 位
    assert engine.pick_targets(engine.units["0:1"], skill, 3) == ["1:10", "1:11", "1:12"]
    # 有[集中·全体]：3 个自然位全部并段到持有者
    engine.add_status("1:13", Status("集中·全体", "测试", tags=("正面",)), "测试")
    assert engine.pick_targets(engine.units["0:1"], skill, 3) == ["1:13", "1:13", "1:13"]


def test_shenshi_is_not_attackable_single_or_multi():
    owner = make_unit(1, 3308, 4, hp=10 ** 6)
    shenshi = make_unit(1, 3309, 4, hp=10 ** 6)
    shenshi["relation"] = {"kind": "神使", "owner": "1:3308"}
    units = [make_unit(0, 1, 4, hp=10 ** 6), owner, shenshi]
    engine = Engine(make_input(units), {})
    engine.begin()
    skill = {"id": 207266}
    assert engine.pick_target(engine.units["0:1"], skill) == "1:3308"
    assert engine.pick_targets(engine.units["0:1"], skill, 2) == ["1:3308"]


def test_column_and_row_branches_skip_unattackable_shenshi():
    owner = make_unit(1, 3308, 4, hp=10 ** 6)
    shenshi = make_unit(1, 3309, 4, hp=10 ** 6)
    shenshi["relation"] = {"kind": "神使", "owner": "1:3308"}
    ally = make_unit(1, 3310, 3, hp=10 ** 6)
    engine = Engine(make_input([make_unit(0, 1, 4, hp=10 ** 6), owner, shenshi, ally]), {})
    engine.begin()
    col_skill = {"id": 206919, "target_rule": {"kind": "纵列"}}
    row_skill = {"id": 206802, "target_rule": {"kind": "横排"}}
    assert engine.pick_targets(engine.units["0:1"], col_skill, 3) == ["1:3310", "1:3308"]
    assert engine.pick_targets(engine.units["0:1"], row_skill, 3) == ["1:3308"]


def test_focus_all_expiry_duration_accumulates_on_same_source_regrant():
    """2026-11-19 真机实证（7346 3/3 + 7395 2/2）：到期型 [集中·全体] 同源重挂累加对方完整回合数（3×3=9）。"""
    units = [make_unit(0, 1, 0, hp=10 ** 6), make_unit(1, 2, 0, hp=10 ** 6)]
    engine = Engine(make_input(units), {})
    engine.begin()
    for _ in range(3):
        engine.add_status(
            "1:2",
            Status("集中·全体", "207346", duration={"unit": "对方完整回合", "left": 3}, tags=("正面",)),
            "207346",
        )
    st = engine.statuses.get("1:2", "集中·全体")
    assert st is not None
    assert st.duration == {"unit": "对方完整回合", "left": 9}
