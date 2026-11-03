# -*- coding: utf-8 -*-
"""[解神印记]（42522）越过[隐身]的测试锁（T1–T9）。

机制现状（`Engine.pick_target`）：先建 `enemies`（**不筛隐身**）→ 出手者带[解神印记]时立刻返回
带[解神掌控]的敌人（早退）→ **之后**才构造 `hidden` 交给 `rules/target`。
所以「带印记的出手者能打到隐身的解神」不是一条显式规则，而是**语句顺序**的副产品：
谁把早退挪到 `hidden` 之后、或让 `hidden` 先生效，机制就会静默失效。这组测试就是把顺序钉住。

规格：`docs/research/2026-11-04-解神印记越过隐身-规格.md` §3.3（T1–T8）。
等级：引擎现状 A（代码路径 + 68 场重放无选目标差异）；证据 B（13/13 命中，缺「带印记却打别人」的反例）。

格子口径：攻击者在 slot 0（第 0 横排、纵深 0）；默认目标优先同横排纵深最浅，
所以 slot 3（同横排、纵深 1）比 slot 4（横排 1）更近——需要「隐身挡住更近的那个」时才用得上。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

MARK = "解神印记"        # 战报 buffId 42522
CONTROL = "解神掌控"
DECISIVE = "决战之敌"    # 战报 buffId 41683（负向证据：不越过隐身）
HIDE = "隐身"


def make_engine(enemies, attacker=None):
    attacker = attacker or make_unit(0, 1, 0)
    engine = Engine(make_input([attacker] + list(enemies), max_rounds=1), {},
                    handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def add(engine, uid, name):
    engine.add_status(uid, Status(name, "测试"), "测试")


def pick(engine, actor="0:1", target_rule=None):
    skill = {"id": 101, "multiplier": 1.0}
    if target_rule is not None:
        skill["target_rule"] = target_rule
    return engine.pick_target(engine.units[actor], skill)


# ---------------------------------------------------------------- T1 基本越过
def test_t1_mark_holder_hits_hidden_jieshen():
    """T1：带[解神印记]的出手者能选中带[解神掌控]+[隐身]的敌人。"""
    engine = make_engine([make_unit(1, 2, 3)])
    add(engine, "0:1", MARK)
    add(engine, "1:2", CONTROL)
    add(engine, "1:2", HIDE)
    assert pick(engine) == "1:2"


# ---------------------------------------------------------------- T2 不带印记不越过
def test_t2_without_mark_hidden_jieshen_is_not_targetable():
    """T2：不带印记时，隐身的解神选不到，改选可见单位。

    期望写明：这里给了一个**可见**的敌人（1:3），所以返回 1:3。
    若场上只剩隐身单位，现状会退回全部候选（见 T7），那时返回隐身单位属正常，不是越过。
    """
    engine = make_engine([make_unit(1, 2, 3), make_unit(1, 3, 4)])
    add(engine, "1:2", CONTROL)
    add(engine, "1:2", HIDE)
    assert pick(engine) == "1:3"


# ---------------------------------------------------------------- T3 没有掌控就不越过
def test_t3_mark_does_not_bypass_hidden_without_control_status():
    """T3：印记只对「带[解神掌控]」的隐身单位生效——敌阵里没有掌控，隐身照常生效。"""
    engine = make_engine([make_unit(1, 2, 3), make_unit(1, 3, 4)])
    add(engine, "0:1", MARK)
    add(engine, "1:2", HIDE)                 # 只有隐身、没有[解神掌控]
    assert pick(engine) == "1:3"


# ---------------------------------------------------------------- T4 决战之敌不越过
def test_t4_decisive_enemy_does_not_bypass_hidden():
    """T4：负向锁——[决战之敌]（41683）不越过隐身（规格 §4 的 B−：0/20）。"""
    engine = make_engine([make_unit(1, 2, 3), make_unit(1, 3, 4)])
    add(engine, "0:1", DECISIVE)
    add(engine, "1:2", CONTROL)
    add(engine, "1:2", HIDE)
    assert pick(engine) == "1:3"


# ---------------------------------------------------------------- T5 只越过解神，不是「无视一切隐身」
def test_t5_mark_bypasses_only_jieshen_not_hidden_ordinary():
    """T5：场上有掌控单位时，印记打的是那个解神，而不是更近的隐身普通单位。

    布局：1:2 隐身普通（slot 3，离攻击者最近）、1:3 可见普通（slot 4）、1:4 隐身解神（slot 5）。
    「无视一切隐身」的实现会选 1:2；现状的早退选 1:4。
    """
    engine = make_engine([make_unit(1, 2, 3), make_unit(1, 3, 4), make_unit(1, 4, 5)])
    add(engine, "0:1", MARK)
    add(engine, "1:2", HIDE)
    add(engine, "1:4", CONTROL)
    add(engine, "1:4", HIDE)
    assert pick(engine) == "1:4"


# ---------------------------------------------------------------- T6 早退顺序锁（核心）
def test_t6_early_return_runs_before_hidden_filter():
    """T6：早退必须在 `hidden` 生成之前——否则会先看到可见单位 1:3 而改打它。

    这条是整组的核心：把 `Engine.pick_target` 里的印记早退挪到 `hidden` 之后，
    或让它剔除隐身候选，本用例立刻变红（T1 只有一只敌人，被「全员隐身退回全体」兜住，抓不到）。
    """
    engine = make_engine([make_unit(1, 2, 3), make_unit(1, 3, 4)])
    add(engine, "0:1", MARK)
    add(engine, "1:2", CONTROL)
    add(engine, "1:2", HIDE)
    assert pick(engine) == "1:2"


# ---------------------------------------------------------------- T7 全员隐身边界
def test_t7_all_hidden_falls_back_to_all_enemies():
    """T7：全员隐身时按既有口径退回全部候选（`rules/target.pick_with_status`），不是「无目标」。

    与 T2 的期望一致：这种情况下返回隐身单位是**退回全体**的结果，不能当成「越过隐身」。
    """
    engine = make_engine([make_unit(1, 2, 3), make_unit(1, 3, 4)])
    add(engine, "1:2", HIDE)
    add(engine, "1:3", HIDE)
    assert pick(engine) == "1:2"            # 同横排纵深更浅的一位


# ---------------------------------------------------------------- T8 印记与[集中]共存
def test_t8_mark_takes_priority_over_focus_rewrite():
    """T8：印记早退在[集中]改写之前（现状锁定）：有印记时打隐身解神，没有印记时[集中·全体]照常改写。"""
    engine = make_engine([make_unit(1, 2, 3), make_unit(1, 3, 4)])
    add(engine, "0:1", MARK)
    add(engine, "1:2", CONTROL)
    add(engine, "1:2", HIDE)
    add(engine, "1:3", "集中·全体")
    assert pick(engine) == "1:2"            # 早退压过[集中]
    engine.remove_status("0:1", MARK, "测试")
    assert pick(engine) == "1:3"            # 没有印记：集中持有者照常被改写选中


# ---------------------------------------------------------------- T9 掌控分支不受影响
def test_t9_control_holder_still_prioritizes_marked_enemy():
    """T9（规格 T7）：出手者带[解神掌控]时走「掌控优先打印记」分支，与本机制互不影响。"""
    engine = make_engine([make_unit(1, 2, 3), make_unit(1, 3, 4)])
    add(engine, "0:1", CONTROL)
    add(engine, "1:3", MARK)
    assert pick(engine) == "1:3"
