# -*- coding: utf-8 -*-
"""[集中] 下「逐位改写 + 并段」的测试锁（2026-11-07 第十二轮，候选 A）。

机制（第十一轮已定，A−）：每个目标位各自按 [集中] 的 scope 决定是否改写到持有者，多个目标位
落到同一单位就**每占一位打 1 段**——r9-zx 同列 2 位→7061 2 段、`new-10-05-nmn-vs-sbn` #111
3 位→3 段、`qiji2` #33 6 位→6 段，另有 16 条「部分并」（持有者吃 2–3 段、同时别的目标照打）
0 矛盾。旧引擎把已选单位放进 `exclude`，从第 2 个目标位起 `focus` 里已经没有持有者 ⇒ 只并 1 段。

测试只断言引擎的真实行为（目标列表里出现重复 uid、段数 = 目标位数），不断言实现细节。
站位沿用 r9-zx 的合成几何：攻击者在 slot 6（横排 0、纵深 2），slot 1（横排 1、纵深 0）与
slot 2（横排 2、纵深 0）同在纵列 0。默认目标按 (横排距离, 横排号, 纵深, uid) 取最近的一位
⇒ 先 slot 1，再 slot 2。

数值口径：`make_unit` 默认超物攻 600、对手超物防 100 ⇒ 倍率 100% 的单段伤害是 500，
所以敌人生命取 10 万，保证同一位吃 2–3 段也不会阵亡（阵亡后 `strike` 不再出伤害事件）。

第十三轮 F1（`[广域打击]` 补选按自然目标去重）的证据等级，如实写在这里：

* 这是 **B 级推定（不给 A）**：r9-zx 同列组窗口内 6 次出手（2 场 × 3 条记录，`samecol-1/2`
  idx 10/20/30）都只有 2 个有效目标位（7061 吃 2 段、7096 0 段）；窗口外（每场 5 条）与
  异列组（每场 4 条）共 18 条记录是「两目标各 1 段」对照。引擎改动前预演只有这 6 次出手多
  1 位（7061 2 段 + 7096 1 段），改动后逐条与真机相同。
* 已排除的替代解释：「追加位参与 [集中] 改写」会得 7061 吃 3 段（不符）；「[广域打击] 只是
  加段数、不补目标位」会让主位在窗口外也多吃段（18 条对照不符）；「7096 窗口内隐身/免疫/
  已阵亡」不成立（它同时刻在异列组照打）。
* 仍无法区分/未定的：这 6 次出手没有「count 2 + [广域打击] + 不并段」的单变量对照，追加位
  是否另有排序偏好、每次出手扣几点（机制卡 L2 的 Q1）都还缺样本 ⇒ 结论是推定。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.rules.target import apply_focus, pick_with_status
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

BIG = 10 ** 5
SKILL2 = {"id": 900, "count": 2, "multiplier": 1.0}
SKILL3 = {"id": 901, "count": 3, "multiplier": 1.0}
ATTACKER = "0:1"


def make_engine(enemies):
    attacker = make_unit(0, 1, 6)
    engine = Engine(make_input([attacker] + list(enemies), max_rounds=1), {},
                    handlers={}, scene_handlers={})
    engine.begin()
    return engine


def add(engine, uid, name):
    engine.add_status(uid, Status(name, "测试"), "测试")


def add_wide(engine, value):
    """给攻击者挂[广域打击·N]（持续 1 次出手），出手时补选 N 位（第十三轮 F1 的测试用）。"""
    engine.add_status(ATTACKER, Status("广域打击", "测试", duration={"unit": "出手", "left": 1},
                                       params={"value": value}), "测试")


def attack(engine, skill):
    """让攻击者自动选目标并真的打出去，返回 [(受击 uid, 段号)]。"""
    engine.execute(engine.units[ATTACKER], "normal", dict(skill))
    return [(event["target"], event["segment"]) for event in engine.log
            if event["type"] == "伤害"]


def test_same_scope_two_positions_merge_into_one_unit_with_two_segments():
    """① 同 scope 的两个目标位 → 同一单位吃 2 段（两个自然目标都在[集中·纵向]的同一纵列）。

    旧引擎：第 1 位被改写到 7061 后把 7061 放进 exclude ⇒ 第 2 位不再改写 ⇒ 7061 1 段 + 7096 1 段。
    """
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG)])
    add(engine, "1:3", "集中·纵向")
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 2) == ["1:3", "1:3"]
    assert attack(engine, SKILL2) == [("1:3", 1), ("1:3", 2)]


def test_partial_merge_rewrites_one_position_and_keeps_the_other():
    """② 部分并：一位的自然目标在持有者 scope 内（被改写）、另一位不在（照打）。

    站位：攻击者 slot 6（横排 0）；Q=1:2 slot 3（横排 0、纵深 1，最近）、P=1:3 slot 1（横排 1、
    纵深 0）、持有者 H=1:4 slot 4（横排 1、纵深 1，持[集中·横向]）。自然目标 = [Q, P]；
    P 与 H 同横排 ⇒ 改写；Q 在横排 0 ⇒ 照打。
    """
    engine = make_engine([make_unit(1, 2, 3, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 4, hp=BIG)])
    add(engine, "1:4", "集中·横向")
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 2) == ["1:2", "1:4"]
    assert attack(engine, SKILL2) == [("1:2", 1), ("1:4", 1)]


def test_full_scope_three_positions_hit_the_holder_three_times():
    """③ [集中·全体] + 3 个目标位 → 持有者吃 3 段（不是「只改第一位」）。"""
    engine = make_engine([make_unit(1, 3, 0, hp=BIG), make_unit(1, 4, 1, hp=BIG),
                          make_unit(1, 5, 2, hp=BIG)])
    add(engine, "1:3", "集中·全体")
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL3), 3) == ["1:3", "1:3", "1:3"]
    assert attack(engine, SKILL3) == [("1:3", 1), ("1:3", 2), ("1:3", 3)]


def test_without_focus_holders_selection_is_unchanged():
    """④ 回归锁：没有 [集中] 持有者时，多目标选人与改动前逐位相同（两个自然目标各 1 段）。

    这条锁住「改写是恒等映射」：技能规则、隐身口径与 `exclude` 的逐位去重都不许被这次改动带走。
    """
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG)])
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 2) == ["1:2", "1:3"]
    assert attack(engine, SKILL2) == [("1:2", 1), ("1:3", 1)]


def test_multiple_holders_follow_pick_with_status_tie_break():
    """多位持有者同时在场时，改写仍按 `pick_with_status` 现状的 tie-break（不新造规则）。

    引擎按「每队同时只有一位 [集中] 持有者」建模——`Engine.add_status` 挂新的 [集中] 时会清掉同队
    旧的——所以「两位持有者」只能用纯函数摆：每个 scope 都**直接断言期望 uid**（不是只跟
    `pick_with_status` 自比），再顺带锁「两者逐位相同」。站位：攻击者 slot 6（横排 0）、
    base=1:3(slot 2, 横排 2/纵深 0)、持有者 1:2(slot 1, 横排 1/纵深 0) 与 1:4(slot 5, 横排 2/纵深 1)。
    """
    enemies = [("1:2", 1), ("1:3", 2), ("1:4", 5)]
    expected = {"全体": "1:2",      # 全体先于 base：pick_single 取横排最靠近攻击者的一位
                "横向": "1:4",      # base 横排 2 ⇒ 只有 1:4 同横排
                "纵向": "1:2"}      # base 纵深 0 ⇒ 1:2 同纵深（候选顺序在前）
    for scope, want in expected.items():
        focus = {"1:2": scope, "1:4": scope}
        assert apply_focus(6, enemies, focus, set(), "1:3") == want
        assert want == pick_with_status(6, enemies, focus, set(), base_uid="1:3")


def test_jieshen_early_return_is_not_eaten_by_focus_merge():
    """解神掌控/解神印记的早退分支语义保持：早退**真的会触发**时整次出手走旧路径，不套[集中]改写。

    旧路径：第 1 位早退打带[解神印记]的敌人，第 2 位把它排除后才回到[集中·全体]。
    （攻击者带状态、敌阵却没有对应状态时的「不该 bypass」由后面两条锁。）
    """
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG)])
    add(engine, ATTACKER, "解神掌控")
    add(engine, "1:2", "解神印记")
    add(engine, "1:3", "集中·全体")
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 2) == ["1:2", "1:3"]
    assert attack(engine, SKILL2) == [("1:2", 1), ("1:3", 1)]


def test_jieshen_without_counterpart_still_gets_focus_merge():
    """带[解神掌控]但敌阵**没有**[解神印记]时，早退不会触发 ⇒ 照常走两阶段、拿得到并段。

    t5 的 F3：旧 guard 是早退条件的超集（`... or has(解神掌控) or has(解神印记)`），这种攻击者
    永远拿不到 [集中] 修正。收窄后只有「早退真的会触发」才 bypass。

    （2026-11-07 第十三轮 G1：删掉对私有方法 `_jieshen_early_return_would_fire` 的断言，
    只锁行为——`pick_targets` 的目标列表与逐段伤害；下面两句就是行为锁。）
    """
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG)])
    add(engine, ATTACKER, "解神掌控")
    add(engine, "1:3", "集中·纵向")
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 2) == ["1:3", "1:3"]
    assert attack(engine, SKILL2) == [("1:3", 1), ("1:3", 2)]


def test_jieshen_mark_without_counterpart_also_gets_focus_merge():
    """对偶边界：带[解神印记]但敌阵没有[解神掌控]时同样走两阶段（F3 的另一半）。

    （第十三轮 G1：同样只锁行为，不再断言私有 guard 方法。）
    """
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG)])
    add(engine, ATTACKER, "解神印记")
    add(engine, "1:3", "集中·全体")
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 2) == ["1:3", "1:3"]


def test_partial_merge_two_of_three_positions_has_discriminating_power():
    """能判错的部分并：3 个目标位里 **2 位在 scope 内、1 位不在**。

    站位：攻击者 slot 6（横排 0）；自然目标 = 1:3(slot 3, 横排 0)、1:2(slot 1, 横排 1)、
    1:4(slot 4, 横排 1，持[集中·横向])。新代码 1:2 与 1:4 都并到持有者 ⇒ `["1:3","1:4","1:4"]`；
    旧代码（第 2 位起 focus 已被 exclude 清空）只能并在第 2 位 ⇒ `["1:3","1:4","1:2"]`
    ⇒ 与上一条「只 1 位在 scope」的几何不同，这条**在旧行为下必须变红**（t5 的 F6）。
    """
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 3, hp=BIG),
                          make_unit(1, 4, 4, hp=BIG)])
    add(engine, "1:4", "集中·横向")
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL3), 3) == ["1:3", "1:4", "1:4"]
    assert attack(engine, SKILL3) == [("1:3", 1), ("1:4", 1), ("1:4", 2)]


def test_full_scope_six_positions_hit_the_holder_six_times():
    """[集中·全体] 下 6 个目标位 → 同一单位 6 段（`new-10-07-qiji2` #33 的直证形态）。"""
    enemies = [make_unit(1, 2 + index, index, hp=BIG) for index in range(6)]
    engine = make_engine(enemies)
    add(engine, "1:2", "集中·全体")
    skill = {"id": 902, "count": 6, "multiplier": 1.0}
    assert engine.pick_targets(engine.units[ATTACKER], dict(skill), 6) == ["1:2"] * 6
    assert attack(engine, skill) == [("1:2", segment) for segment in range(1, 7)]


def test_multi_segment_on_one_unit_splits_total_by_segment_count():
    """同一单位多段 + `split_total`：分母按段数（= 目标位数）走，与 r9-7580 定案一致。

    「合计造成 900%」被 [集中·全体] 并到同一位 2 段 ⇒ 每段 450%（数值口径：倍率 100% 的单段
    伤害是 500，所以 450% = 2250，两段合计 4500 = 900%）；`current_target_count` 仍是目标位数 2。

    分母口径（2026-11-07 第十三轮 G4）：这条**只能**区分「分母按去重目标数」（把 `len(targets)`
    改成 `len(set(targets))` 会红）；它**区分不了「目标位数」与「段数」**——独立模拟里每个目标位
    打 1 段、`len(targets)` 同时就是段数，两者恒等。重放侧（目标位与段数不同源）由
    `tests/sim/test_multisegment_split.py` 锁。
    """
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG)])
    add(engine, "1:3", "集中·全体")
    skill = {"id": 903, "count": 2, "split_total": 9.0, "multiplier": None}
    assert engine.pick_targets(engine.units[ATTACKER], dict(skill), 2) == ["1:3", "1:3"]
    engine.execute(engine.units[ATTACKER], "normal", dict(skill))
    assert [(event["target"], event["segment"], event["value"]) for event in engine.log
            if event["type"] == "伤害"] == [("1:3", 1, 2250), ("1:3", 2, 2250)]
    assert engine.current_target_count == 2


def test_focus_calibers_on_hidden_natural_target():
    """「全体」与「横向/纵向」对[隐身]自然目标的口径不同（t5 的 F2，把文档写明的现状锁住）。

    自然目标是隐身单位（技能规则「优先隐身」选出来的）时：`[集中·全体]` **无条件改写**
    （不看 base 在不在候选集里）；`[集中·横向/纵向]` 先判 base 在不在候选集，不在就原样返回。
    """
    enemies = [("1:2", 1), ("1:4", 4)]
    hidden = {"1:2"}
    assert apply_focus(6, enemies, {"1:4": "全体"}, hidden, "1:2") == "1:4"
    assert apply_focus(6, enemies, {"1:4": "横向"}, hidden, "1:2") == "1:2"
    assert apply_focus(6, enemies, {"1:4": "纵向"}, hidden, "1:2") == "1:2"
    assert apply_focus(6, enemies, {"1:4": "横向"}, set(), "1:2") == "1:4"


# ---- 2026-11-07 第十三轮 F1：[广域打击] 补选按自然目标（[集中] 改写前）去重 ----

def test_wide_attack_extra_slot_does_not_grow_after_focus_merge():
    """[集中] 并段 + [广域打击]：补选按**自然目标**去重，目标位数不因并段变多（F1 的锁）。

    r9-zx 同列组窗口内真机：207266（count 2）+ [广域打击] 的追加位落在同纵列的 7061 上 ⇒
    **每个记录只有 2 个有效目标位（7061 吃 2 段），7096 0 段**（2 场 × 3 条 = 6 次出手；另有
    18 条窗口外/异列组「两目标各 1 段」对照）。旧口径 `exclude=targets` 用**最终目标**去重，
    并段后排除集从 2 变 1 ⇒ 会多补选 1 位（3 位：7061 2 段 + 7096 1 段），与真机不符。
    """
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG)])
    add(engine, "1:3", "集中·纵向")
    add_wide(engine, 1)
    assert attack(engine, SKILL2) == [("1:3", 1), ("1:3", 2)]
    assert engine.current_target_count == 2


def test_wide_attack_without_focus_is_unchanged():
    """没有 [集中] 持有者时补选仍排除已选目标 ⇒ 与改动前逐位相同（A/B 的 B 面）。"""
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG),
                          make_unit(1, 4, 5, hp=BIG)])
    add_wide(engine, 1)
    assert attack(engine, SKILL2) == [("1:2", 1), ("1:3", 1), ("1:4", 1)]
    assert engine.current_target_count == 3


def test_wide_attack_excludes_natural_targets_not_final_targets():
    """补选按**自然目标**去重（引擎状态断言）：并段后的最终目标会漏掉被并走的那一位。"""
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG)])
    add(engine, "1:3", "集中·纵向")
    natural = []
    final = engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 2, natural_out=natural)
    assert final == ["1:3", "1:3"]                       # 最终目标：两位都并到持有者
    assert natural == ["1:2", "1:3"]                     # 自然目标（改写前）：仍是不同两位
    # 按自然目标去重 ⇒ 已无可补选的敌人；按最终目标去重 ⇒ 还会多补 1 位（旧口径的 3 位：多打 1:2）
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 1, exclude=tuple(natural)) == []
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 1, exclude=tuple(final)) == ["1:2"]


def test_jieshen_guard_is_decided_once_on_the_pre_strike_candidate_set():
    """G3 口径锁：早退 guard 只按**出手前**候选集判一次，第 2 位不重判（t9 判为「不是缺陷」）。

    `helper=True` 时整条走旧逐位路径（与 HEAD 逐行相同）：第 1 位打带[解神印记]的 1:2（500 伤害
    必死），第 2 位才把它排除、回到[集中·全体] ⇒ `["1:2","1:3"]`。若改成逐位重判 guard，第 1 位
    死后 guard 变 False ⇒ 整条走两阶段 ⇒ `["1:3","1:3"]`，本测试变红。
    """
    engine = make_engine([make_unit(1, 2, 1, hp=100), make_unit(1, 3, 2, hp=BIG)])
    add(engine, ATTACKER, "解神掌控")
    add(engine, "1:2", "解神印记")
    add(engine, "1:3", "集中·全体")
    assert attack(engine, SKILL2) == [("1:2", 1), ("1:3", 1)]


def test_wide_attack_keeps_old_exclude_when_targets_rewritten_before_strike():
    """[灵力迷惑] 这类**出手前**改写目标后补选退回旧口径（exclude=最终目标）⇒ 逐位不变。

    2 位敌人 + count 2 ⇒ 自然目标就是两位敌人；[灵力迷惑] 把两位目标都换成自己后，旧口径的
    exclude 只有自己 ⇒ 补选仍会打到 1:2（第 3 段）。若改成「无条件按自然目标去重」，1:2/1:3 都被
    排除 ⇒ 补选为空、只有 2 段，本测试变红。
    """
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG)])
    add(engine, ATTACKER, "灵力迷惑")
    add_wide(engine, 1)
    # 倍率 1% 让攻击者自伤不至于死亡（灵力迷惑把前两位目标换成自己）
    assert attack(engine, {"id": 904, "count": 2, "multiplier": 0.01}) == [
        ("0:1", 1), ("0:1", 2), ("1:2", 1)]

