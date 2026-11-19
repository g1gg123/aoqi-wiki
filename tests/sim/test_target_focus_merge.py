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

第十四轮 N1（`[集中]` 改写候选池不再被补选 `exclude` 过滤）的证据与残留，同样写在这里：

* 代码：`pick_targets` 的第二阶段（`[集中]` 改写）现在用「全部存活且可攻击的敌方」建 `focus`/
  `hidden`，`exclude` 只参与第一阶段（自然目标去重）。主调用（`exclude` 为空）两集合逐位相同 ⇒
  与改动前一致；`[灵力迷惑]`/重放/显式传 `targets` 的旧口径不动。
* 探针（本文件的两条锁）：N1 主格 `[1:2,1:2,1:3,1:4]` → `[1:2]×4`；直接 API `exclude=('1:2',)`
  时自然目标仍是 `['1:5','1:3']`、最终目标 `['1:2','1:2']`（两种用途确实拆开了）。
* 真机（审计工具条件口径）：`new-10-07-qiji2` #33/#68 由「持有者 2 段 + 别家 4/2 位」变成与真机
  相同的「同一持有者 6/4 段」（整场 140 → 142 条一致，`目标位多` 3 → 1）；#78 前后逐位不变、如实
  仍不一致（`[集中·横向]`，引擎少 1:3375）。
* **残留（合同要求不动的路径）**：补选位数 `extra_count == 1` 时走的是单目标旧路径（`count <= 1`
  的 guard），`exclude` 里含持有者时那一位仍会避开持有者。本轮合同明确「单目标路径行为不变」，
  所以这格不动、也没锁；`qiji2` 的 #33/#68 是 `extra_count` 4/2，不受影响。
"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.rules.target import apply_focus, pick_single, pick_with_status
from aoqi_sim.skills import parse_skill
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


def test_wide_attack_without_focus_keeps_positions_distinct_and_first_on_pair():
    """[广域打击] 补选仍按自然目标去重 ⇒ 目标位互不相同、首位 = 对位（**不锁身份顺序**）。

    锁什么（三条都是语义，与抽样无关）：
      ① 首位 = 对位（`pick_single`：攻击者 slot 6 是横排 0，敌阵只有 1:2 同横排 ⇒ 1:2）；
      ② 一共 3 个目标位且**互不相同**——补选不会重复打已经选过的单位（F1 的补选去重仍生效）；
      ③ 每位各 1 段（没有 [集中] 持有者 ⇒ 改写是恒等映射、不存在并段），`current_target_count` = 3。

    依据：主人口径 2026-11-14（首位 = 对位、第 2..N 位在剩余可攻击候选里等概率无放回随机）；
    实现说明 §8 第 1 行（旧期望 `1:2,1:3,1:4` → 实测 `1:2,1:4,1:3`）。
    旧期望把第 2/3 位的身份顺序写死；新口径下这两位是随机抽的（seed 0 恰好抽到 1:4、补选拿 1:3），
    所以本测试只断言「首位 + 集合 + 段数」，**不断言尾部身份顺序**。
    """
    enemies = [make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG),
               make_unit(1, 4, 5, hp=BIG)]
    engine = make_engine(enemies)
    add_wide(engine, 1)
    hits = attack(engine, SKILL2)
    targets = [uid for uid, _segment in hits]
    assert len(hits) == 3
    assert all(segment == 1 for _uid, segment in hits)        # 每位各 1 段（无并段）
    assert len(set(targets)) == 3                             # 互不相同：补选按自然目标去重
    assert set(targets) == {"1:2", "1:3", "1:4"}               # 三位敌人都被打到
    assert targets[0] == pick_single(engine.units[ATTACKER].slot,
                                     [("1:2", 1), ("1:3", 2), ("1:4", 5)])   # 首位 = 对位
    assert engine.current_target_count == 3


def test_wide_attack_excludes_natural_targets_not_final_targets():
    """补选按**自然目标**去重（引擎状态断言）：并段后的最终目标会漏掉被并走的那一位。"""
    engine = make_engine([make_unit(1, 2, 1, hp=BIG), make_unit(1, 3, 2, hp=BIG)])
    add(engine, "1:3", "集中·纵向")
    natural = []
    final = engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 2, natural_out=natural)
    assert final == ["1:3", "1:3"]                       # 最终目标：两位都并到持有者
    assert natural == ["1:2", "1:3"]                     # 自然目标（改写前）：仍是不同两位
    # 按自然目标去重 ⇒ 已无可补选的敌人；按最终目标去重 ⇒ 还会多补 1 位（2026-11-19 Q3 实证：单补位同样被 [集中·纵向] 改写到 1:3）
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 1, exclude=tuple(natural)) == []
    assert engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 1, exclude=tuple(final)) == ["1:3"]


def test_jieshen_guard_is_decided_once_on_the_pre_strike_candidate_set():
    """G3 口径锁：早退 guard 按**出手前**候选集判一次、为真时整条走旧逐位路径（t9 判为「不是缺陷」）。

    `helper=True` 时整条走旧逐位路径（与 HEAD 逐行相同）：第 1 位打带[解神印记]的 1:2（500 伤害
    必死），第 2 位才把它排除、回到[集中·全体] ⇒ `["1:2","1:3"]`。目标在出手前一次选完（`strike`
    在选目标之后），所以「第 1 位打死后 guard 再判一次」这种反事实在现结构里不可达——本测试锁的是
    「**走不走旧逐位路径**」这一次选择（2026-11-08 第十四轮 R4 只改措辞，行为代码零变化）。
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


# ---- 2026-11-08 第十四轮 N1：[集中] 改写候选池与补选的 exclude 解耦 ----

def test_wide_attack_supplement_still_rewrites_to_focus_holder():
    """N1：持有者**在主选自然目标里**时，[广域打击] 的补选仍被改写到持有者（补选不许逃出 [集中]）。

    站位：攻击者 slot 6（横排 0）；敌阵 1:2(slot 0，持[集中·全体])、1:3(slot 1)、1:4(slot 2)、
    1:5(slot 3)。count 2 的自然目标 = 1:2、1:5（互不相同、含持有者），两位都被改写 ⇒ 持有者 2 段；
    [广域打击·2] 的补选按**自然目标**去重后拿 1:3、1:4 —— 第十三轮的实现把同一个 `exclude` 也用来
    过滤 `[集中]` 候选池 ⇒ 持有者被剔出改写池 ⇒ 补选落到 1:3/1:4（`[1:2,1:2,1:3,1:4]`，与
    `new-10-07-qiji2` #33/#68 同型：真机是同一持有者 6/4 段）。本轮把两种用途拆开后 ⇒ 持有者 4 段。
    """
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 2, hp=BIG), make_unit(1, 5, 3, hp=BIG)])
    add(engine, "1:2", "集中·全体")
    add_wide(engine, 2)
    assert attack(engine, SKILL2) == [("1:2", segment) for segment in range(1, 5)]
    assert engine.current_target_count == 4


def test_exclude_dedups_natural_targets_but_does_not_prune_focus_pool():
    """N1 的两种用途确实拆开了（直接 API 锁）：`exclude` 只去重自然目标，不参与构造 [集中] 改写池。

    同一块 4 人敌阵、持有者 1:2 持[集中·全体]、`exclude=('1:2',)`：
      * **第一阶段（自然目标）仍按 `exclude` 去重**：被排除的持有者不进自然目标 ⇒ 首位 = 对位
        （`pick_single` 跳过 1:2 后取同横排的 1:5，它是唯一与攻击者 slot 6 同横排的候选）；
        第二位是随机尾抽的，身份随 seed 变（seed 0 是 1:4、seed 1–3 是 1:3）⇒ **只断言集合边界**。
      * **第二阶段（[集中] 改写）不看 `exclude`**：两位都改写到持有者 ⇒ `final == ['1:2','1:2']`。
        这是本条的**机制点**，必须写死：旧口径（改写池按 `exclude` 过滤）会得到 `['1:5','1:3']`。

    依据：主人口径 2026-11-14 的尾部随机（第 2 位不写死身份）；第十四轮 N1（2026-11-08）的
    两种用途拆分；实现说明 §8 第 2 行（旧期望 `natural=['1:5','1:3']` → 实测 seed 0 `['1:5','1:4']`）。
    """
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 2, hp=BIG), make_unit(1, 5, 3, hp=BIG)])
    add(engine, "1:2", "集中·全体")
    natural = []
    final = engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 2,
                                exclude=("1:2",), natural_out=natural)
    assert natural[0] == "1:5"                 # 首位 = 对位（跳过被 exclude 的持有者）
    assert len(natural) == 2 and len(set(natural)) == 2       # 两位不同（补选仍按 exclude 去重）
    assert set(natural) <= {"1:3", "1:4", "1:5"}               # 候选池 = 全部 − exclude
    assert natural[1] in ("1:3", "1:4")                        # 第 2 位随机：身份不写死
    assert final == ["1:2", "1:2"]             # [集中] 改写池不看 exclude（机制点）


def test_wide_attack_adjacent_slot_rewrites_to_holder_when_not_a_natural_target():
    """R5（第十三轮 t4 登记、第十四轮加锁）：持有者**不在**自然目标里时，补选仍被改写到持有者。

    站位：攻击者 slot 6；1:2(slot 0)、1:3(slot 1)、1:4(slot 3)、1:5(slot 5，持[集中·全体])。
    count 2 的自然目标 = 1:2、1:4（持有者不在其中）⇒ 两位都被改写、持有者 2 段；[广域打击·1] 的
    补选自然目标是 1:3（按 exclude 跳过 1:2/1:4），改写池里本来就有持有者 ⇒ 也并到 1:5
    ⇒ `[1:5,1:5,1:5]`。第十三轮 t4 的同型探针里这一格是 `[1:5,1:5,1:4]` → `[1:5,1:5,1:5]`
    （位数不变、身份变）。

    **无真机样本、待试用**：语料里没有「[集中] 持有者不在自然目标里」的 [广域打击] 样本，本条只把
    现状锁住（第十四轮 N1 前后逐位相同），不当已定口径。
    """
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 3, hp=BIG), make_unit(1, 5, 5, hp=BIG)])
    add(engine, "1:5", "集中·全体")
    add_wide(engine, 1)
    assert attack(engine, SKILL2) == [("1:5", segment) for segment in range(1, 4)]
    assert engine.current_target_count == 3


# ---- 2026-11-08 第十四轮 R6①：`natural_out` 的参数契约 ----

# 2026-11-08 第十五轮 R6①（t6 的 R9）：7 个分支拆成 `parametrize`，任一分支回填自然目标时
# 只红对应用例（此前挤在一个函数里、只报第一个）。`label` 只用于断言消息，`case_id` 是 pytest id。
BRANCH_CASES = [
    ("single-target", "单目标 count<=1",
     {"id": 920, "count": 1, "multiplier": 1.0}, 1, False),
    ("row-fronts", "各横排首位",
     {"id": 921, "count": 3, "multiplier": 1.0, "target_rule": {"kind": "各横排首位"}}, 3, False),
    ("column", "纵列",
     {"id": 922, "count": 2, "multiplier": 1.0, "target_rule": {"kind": "纵列"}}, 2, False),
    ("row", "横排",
     {"id": 923, "count": 2, "multiplier": 1.0, "target_rule": {"kind": "横排"}}, 2, False),
    ("target-and-adjacent", "目标及相邻",
     {"id": 924, "count": 2, "multiplier": 1.0,
      "target_rule": {"kind": "目标及相邻", "count": 2}}, 2, False),
    ("target-and-last", "目标与敌阵最后",
     {"id": 925, "count": 2, "multiplier": 1.0,
      "target_rule": {"kind": "目标与敌阵最后"}}, 2, False),
    ("jieshen-early-return", "解神早退",
     {"id": 926, "count": 2, "multiplier": 1.0}, 2, True),
]


@pytest.mark.parametrize("case_id, label, skill, count, jieshen", BRANCH_CASES,
                         ids=[case[0] for case in BRANCH_CASES])
def test_natural_out_is_empty_on_every_branch_that_does_not_rewrite(case_id, label, skill,
                                                                   count, jieshen):
    """R6①：`natural_out` 的参数契约——**只有通用两阶段分支**回填，其它路径必须为空。

    单目标（`count <= 1`）、`各横排首位`、`纵列`/`横排`、`目标及相邻`、`目标与敌阵最后`、解神早退
    （`BRANCH_CASES` 的 7 个用例，`纵列` 与 `横排` 分开摆）的自然目标 == 最终目标，不回填；`_execute`
    因此退回「按最终目标处理」，与改动前逐位相同。一旦有人把 `natural_out.extend(...)` 挪到两阶段分支
    之外，F1 的「补选按自然目标去重」就不再与这些路径等价（第十三轮的重放/回归读数会跟着变）。

    2026-11-08 第十五轮 R9：拆成 `parametrize`，单分支破坏只红对应用例（`case_id` 即 pytest id）。
    """

    def board():
        return [make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                make_unit(1, 4, 2, hp=BIG), make_unit(1, 5, 3, hp=BIG)]

    engine = make_engine(board())
    add(engine, "1:2", "集中·全体")              # 有持有者：证明这些分支确实没走两阶段
    if jieshen:
        add(engine, ATTACKER, "解神掌控")
        add(engine, "1:3", "解神印记")
    natural = []
    final = engine.pick_targets(engine.units[ATTACKER], dict(skill), count, natural_out=natural)
    assert natural == [], "%s：%s 分支不许回填 natural_out" % (case_id, label)
    assert final, "%s：%s 分支仍要选出目标" % (case_id, label)


def test_natural_out_is_filled_by_the_general_two_phase_branch():
    """R6① 的另一半：通用两阶段（`count >= 2` + 走得到改写）**才**回填自然目标。

    锁什么：`natural_out` 回填的是**[集中] 改写前**的自然目标，且首个自然是「对位」那位
    （攻击者 slot 6 是横排 0 ⇒ 1:2）；第二位随机（seed 0 是 1:4、seed 1–3 是 1:3）⇒ 只断言集合边界；
    改写后两位都并到持有者 ⇒ `final == ['1:2','1:2']`。
    依据：主人口径 2026-11-14；实现说明 §8 第 3 行（旧期望 `natural=['1:2','1:5']` → 实测 `['1:2','1:4']`）。
    """
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 2, hp=BIG), make_unit(1, 5, 3, hp=BIG)])
    add(engine, "1:2", "集中·全体")
    natural = []
    final = engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 2, natural_out=natural)
    assert natural[0] == "1:2"                 # 改写前首位 = 对位
    assert len(natural) == 2 and len(set(natural)) == 2     # 两位不同的自然目标
    assert set(natural) <= {"1:2", "1:3", "1:4", "1:5"}
    assert natural[1] in ("1:3", "1:4")        # 第 2 位随机：身份不写死
    assert final == ["1:2", "1:2"]             # 改写后并到持有者（机制点）


def test_explicit_targets_skip_target_selection_so_natural_out_stays_empty(monkeypatch):
    """R6①：显式传 `targets`（重放口径）时**不调用** `pick_targets` ⇒ `natural_out` 恒为空。

    `_execute` 里只有 `targets is None` 才选目标（`auto_targeting`）：显式目标时连 `[广域打击]`
    补选都不进（它的闸是 `auto_targeting and …`），目标列表原样不动 ⇒ 与改动前逐位相同。这条锁住
    「显式目标不会被当成自然目标回填」。
    """
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 2, hp=BIG)])
    add(engine, "1:3", "集中·全体")
    add_wide(engine, 1)
    calls = []
    original = Engine.pick_targets

    def spy(self, *args, **kwargs):
        calls.append(kwargs.get("natural_out"))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Engine, "pick_targets", spy)
    engine.execute(engine.units[ATTACKER], "normal", dict(SKILL2), targets=["1:2", "1:2"],
                   judgments=[{"critical": False, "block": False}] * 2, applied=[500, 500])
    assert calls == []
    assert engine.current_targets == ["1:2", "1:2"]


# ---- 2026-11-08 第十四轮 R6②：并段 + [广域打击] + split_total（语料 0 条） ----

@pytest.mark.parametrize("count, wide, expected", [
    (2, 0, [("1:2", 1, 2250), ("1:2", 2, 2250)]),                     # 2 位 450%×2 = 4500
    (3, 0, [("1:2", 1, 1500), ("1:2", 2, 1500), ("1:2", 3, 1500)]),   # 3 位 300%×3 = 4500
    (2, 2, [("1:2", 1, 1125), ("1:2", 2, 1125),
            ("1:2", 3, 1125), ("1:2", 4, 1125)]),                     # 4 位 225%×4 = 4500（并段 + wide）
])
def test_focus_merge_with_wide_attack_and_split_total_keeps_the_total(count, wide, expected):
    """R6②：并段 + `[广域打击]` + `split_total` 的组合（语料 0 条）——位数 = 段数、总伤害恒定。

    语料里 5 个带 [广域打击] 的技能 `split_total` 全是 None（第十三轮 t4 §4），这条补上组合锁：
    「合计造成 900%」被 [集中·全体] 并按到同一持有者后，分母取**目标位数（= 段数）**，所以
    2 位 450%×2、3 位 300%×3、4 位 225%×4 的合计都是 4500（= 900%）。`wide=2` 那一档同时走 N1 的
    路径（补选按自然目标去重、改写池不被 exclude 过滤 ⇒ 4 位全在持有者身上）。
    """
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 2, hp=BIG), make_unit(1, 5, 3, hp=BIG)])
    add(engine, "1:2", "集中·全体")
    if wide:
        add_wide(engine, wide)
    skill = {"id": 930, "count": count, "split_total": 9.0, "multiplier": None}
    engine.execute(engine.units[ATTACKER], "normal", dict(skill))
    events = [(event["target"], event["segment"], event["value"]) for event in engine.log
              if event["type"] == "伤害"]
    assert events == expected
    assert len(engine.current_targets) == len(events) == len(expected)   # 位数 = 段数
    assert sum(event[2] for event in events) == 4500                    # 总伤害恒定（900%）
    assert engine.current_target_count == len(expected)


# ---- 2026-11-08 第十五轮：R5/R6 剩余连判别锁（纵向/横向补选格 + 第 12 / 第 16 格）----
#
# 四条锁都来自第十四轮 t5/t6 的 16 格探针（`tmp/round14/verify/probe12_diff.txt`、
# `tmp/round14/reviewer/r10_{before,after}.json`）：它们**真的会变**（旧口径 = 补选的改写池被
# `exclude` 过滤），但**一条真机样本都没有** ⇒ 只把现状锁住，标「待试用」，不当已定口径。

def test_wide_attack_supplement_vertical_scope_rewrites_to_holder():
    """R5（t6）：`[集中·纵向]` 的**补选格**——补选里的目标位也按纵列改写到持有者（段数不变、身份变）。

    站位：攻击者 slot 6（横排 0）；1:2(slot 0，持[集中·纵向])、1:3(slot 1)、1:4(slot 2)、1:5(slot 3)。
    1:2/1:3/1:4 同纵列 0、1:5 在纵列 1。count 2 的自然目标 = 1:2（持有者本人）+ 随机尾（1:3/1:4 之一，
    两者都在纵列 0 ⇒ 都被写到 1:2）；[广域打击·2] 的补选再拿另外两位自然目标，同样都在纵列 0 ⇒ 也写到 1:2。
    ⇒ **4 段、其中持有者 1:2 占 3 段、纵列 1 的 1:5 恰好 1 段**（seed 0–3 稳定，见实现说明 §8 第 4 行）。

    锁什么（语义，不锁随机尾的身份）：段数 = 4、持有者段号连续 = [1,2,3]、1:5 恰好出现 1 次、
    `current_target_count` = 4。旧口径（改写池按 `exclude` 过滤、持有者被剔出）会是 1:3/1:4 各 1 段。

    **无真机样本、待试用**：r9-zx 虽是纵向，但它对本改动不敏感（补选 `natural=[]` 就早退）；
    本条只把现状锁住，不当已定口径。
    """
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 2, hp=BIG), make_unit(1, 5, 3, hp=BIG)])
    add(engine, "1:2", "集中·纵向")
    add_wide(engine, 2)
    hits = attack(engine, SKILL2)
    targets = [uid for uid, _segment in hits]
    assert len(hits) == 4 and len(targets) == 4
    assert targets.count("1:2") == 3                     # 持有者吃 3 段（并段 = 目标位数）
    assert targets.count("1:5") == 1                     # 纵列 1 的那位照打 1 段
    assert set(targets) == {"1:2", "1:5"}                 # 不出现 1:3/1:4（都被改写到持有者）
    assert [segment for uid, segment in hits if uid == "1:2"] == [1, 2, 3]   # 段号连续
    assert engine.current_target_count == 4


def test_exclude_dedups_natural_targets_but_does_not_prune_horizontal_focus_pool():
    """R5（t6）：`[集中·横向]` 的**直接 API 格**——`exclude` 只去重自然目标，不参与构造改写池。

    同一块 4 人敌阵、1:2(slot 0) 持[集中·横向]（横排 0）、攻击者在 slot 6（横排 0）、`exclude=('1:2',)`：
      * 第一阶段：首位 = 对位（跳过被 exclude 的持有者 ⇒ 同横排的 1:5）；第二位随机（seed 0 是 1:4、
        seed 1–3 是 1:3）⇒ **只断言集合边界**，不锁身份顺序。
      * 第二阶段：1:5 与持有者同横排（0 == 0）⇒ 改写到 1:2；1:3(slot 1，横排 1) / 1:4(slot 2，横排 2)
        都不同横排 ⇒ 原样保留 ⇒ `final == ['1:2', <随机尾那一位>]`。
    旧口径（改写池按 `exclude` 过滤）⇒ 池里没有持有者 ⇒ 恒等映射 ⇒ 首位仍是 1:5（不会被改写）。

    依据：主人口径 2026-11-14（尾部随机、首位对位）；第十四轮 N1；实现说明 §8 第 5 行
    （旧期望 `natural=['1:5','1:3'] / final=['1:2','1:3']` → 实测 seed 0 `['1:5','1:4'] / ['1:2','1:4']`）。

    **无真机样本、待试用**：语料里没有「[集中·横向] + 补选」的样本，本条只锁现状。
    """
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 2, hp=BIG), make_unit(1, 5, 3, hp=BIG)])
    add(engine, "1:2", "集中·横向")
    natural = []
    final = engine.pick_targets(engine.units[ATTACKER], dict(SKILL2), 2,
                                exclude=("1:2",), natural_out=natural)
    assert natural[0] == "1:5"                 # 首位 = 对位（同横排、跳过被 exclude 的持有者）
    assert len(natural) == 2 and len(set(natural)) == 2
    assert natural[1] in ("1:3", "1:4")        # 第 2 位随机：身份不写死
    assert len(final) == 2
    assert final[0] == "1:2"                   # 同横排那一位被改写到持有者（机制点）
    assert final[1] == natural[1]              # 不同横排的那位照打（不改写）
    assert set(final) <= {"1:2", "1:3", "1:4"}


def test_wide_attack_supplement_still_rewrites_when_jieshen_guard_is_in_the_cell():
    """R6：**第 12 格**——解神早退 × N1 的连带面：主选走旧逐位路径，补选仍按两阶段改写。

    站位同 board4；1:2(slot 0) 持[集中·全体] 且带[解神印记]，攻击者带[解神掌控]，[广域打击·2]。
    主选调用 `exclude` 为空 ⇒ 早退 guard 为真 ⇒ 整条走旧逐位路径 ⇒ `[1:2,1:5]`（第 2 位排除 1:2
    后取 1:5）。补选调用 `exclude=['1:2','1:5']` ⇒ guard 的候选集里没有带[解神印记]的单位 ⇒ 为假
    ⇒ 走两阶段：自然目标 1:3、1:4 都被改写到持有者 ⇒ `[1:2,1:5,1:2,1:2]`。
    旧口径（改写池按 `exclude` 过滤）是 `[1:2,1:5,1:3,1:4]`。

    **因果按 t6 的 R8 写**：`_jieshen_early_return_would_fire` 在改前/改后的返回值**完全相同**
    （这里两次调用都是 `True` / `False`），差异**不是**「guard 不再早退」，而是「改写候选池不再被
    `exclude` 过滤」。**无真机样本、待试用**。
    """
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 2, hp=BIG), make_unit(1, 5, 3, hp=BIG)])
    add(engine, "1:2", "集中·全体")
    add(engine, "1:2", "解神印记")
    add(engine, ATTACKER, "解神掌控")
    add_wide(engine, 2)
    assert attack(engine, SKILL2) == [("1:2", 1), ("1:5", 1), ("1:2", 2), ("1:2", 3)]
    assert engine.current_target_count == 4


def test_wide_attack_supplement_with_all_hidden_and_hidden_holder_excluded():
    """R6：**第 16 格**——敌阵**全员隐身** + 隐身持有者在 `exclude` 里时的补选改写。

    敌阵 1:2(slot 0，持[集中·全体] + [隐身])、1:3(slot 1，[隐身])、1:4(slot 2，[隐身])，
    [广域打击·2]。开选前敌阵全员隐身 ⇒ `allow_hidden_fallback` 为真（走旧口径、允许回退选隐身）。
    主选自然目标 1:2、1:3 都被改写到持有者 ⇒ 2 段；补选 `exclude=['1:2','1:3']` ⇒ 自然目标只有 1:4，
    改写池（全部存活可攻击的敌方，与 `hidden` 同源）里仍有隐身持有者 1:2 ⇒ 改写到 1:2
    ⇒ `[1:2,1:2,1:2]`。旧口径（改写池按 `exclude` 过滤）是 `[1:2,1:2,1:4]`。

    t5/t6 明确：第 16 格的差异**不是「`hidden` 逻辑坏了」**，能归到「持有者在 `exclude` 里」这
    一条。**无真机样本、待试用**（无真机读数，只锁现状）。
    """
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 2, hp=BIG)])
    add(engine, "1:2", "集中·全体")
    add(engine, "1:2", "隐身")
    add(engine, "1:3", "隐身")
    add(engine, "1:4", "隐身")
    add_wide(engine, 2)
    assert attack(engine, SKILL2) == [("1:2", 1), ("1:2", 2), ("1:2", 3)]
    assert engine.current_target_count == 3


# ---- 2026-11-11 第二十轮：横排与纵列分支在 [集中] 下的两阶段逐位改写与并段锁 ----

def test_row_focus_merge_into_holder_segments_matching_j6_row():
    """第二十轮：攻击1横排在 [集中·全体] 下逐位改写并段（对齐真机 J6-row = A）。

    攻击者在 slot 6（横排 0、纵深 2）；敌方 slot 0(1:2)、slot 3(1:3)、slot 6(1:4) 在横排 0；
    另外 slot 1(1:5) 带有 [集中·全体]。
    自然目标：攻击者同横排 0 的三位 [1:2, 1:3, 1:4]；
    第二阶段：敌阵 1:5 持有 [集中·全体]，三位全部被改写并段到 1:5 ⇒ ['1:5', '1:5', '1:5']。
    """
    row_skill = {"id": 940, "count": 3, "multiplier": 1.0, "target_rule": {"kind": "横排"}}
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 3, hp=BIG),
                          make_unit(1, 4, 6, hp=BIG), make_unit(1, 5, 1, hp=BIG)])
    add(engine, "1:5", "集中·全体")
    assert engine.pick_targets(engine.units[ATTACKER], dict(row_skill), 3) == ["1:5", "1:5", "1:5"]
    assert attack(engine, row_skill) == [("1:5", 1), ("1:5", 2), ("1:5", 3)]


def test_column_focus_merge_into_holder_segments_matching_nmn_vs_nvdi():
    """第二十轮：攻击1纵列在 [集中·全体] 下逐位改写并段（对齐真机 尼莫妮vs女帝 #20）。

    攻击者在 slot 6；敌方 slot 0(1:2)、slot 1(1:3)、slot 2(1:4) 同在纵列 0；
    其中 1:2 带有 [集中·全体]。
    自然目标：纵列 0 的三位 [1:2, 1:3, 1:4]；
    第二阶段：三位全部被改写并段到 1:2 ⇒ ['1:2', '1:2', '1:2']。
    """
    col_skill = {"id": 941, "count": 3, "multiplier": 1.0, "target_rule": {"kind": "纵列"}}
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 2, hp=BIG)])
    add(engine, "1:2", "集中·全体")
    assert engine.pick_targets(engine.units[ATTACKER], dict(col_skill), 3) == ["1:2", "1:2", "1:2"]
    assert attack(engine, col_skill) == [("1:2", 1), ("1:2", 2), ("1:2", 3)]


def test_row_and_column_without_focus_keep_natural_separate_targets():
    """第二十轮：无 [集中] 时横排与纵列保持自然多目标不并段（对照组）。"""
    row_skill = {"id": 940, "count": 3, "multiplier": 1.0, "target_rule": {"kind": "横排"}}
    col_skill = {"id": 941, "count": 3, "multiplier": 1.0, "target_rule": {"kind": "纵列"}}
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 1, hp=BIG),
                          make_unit(1, 4, 2, hp=BIG), make_unit(1, 5, 3, hp=BIG),
                          make_unit(1, 6, 6, hp=BIG)])
    assert engine.pick_targets(engine.units[ATTACKER], dict(row_skill), 3) == ["1:2", "1:5", "1:6"]
    assert engine.pick_targets(engine.units[ATTACKER], dict(col_skill), 3) == ["1:2", "1:3", "1:4"]


# ---- 2026-11-11 第二十一轮：官方「攻击1横排N位精灵，合计造成X%」解析出的横排规则接进同一支 ----

def test_parsed_row_total_skill_merges_two_segments_on_focus_holder():
    """第二十一轮：官方 206581 原文解析出的横排规则，在 [集中·全体] 下逐位改写并段。

    原文（`SkillConfigSimple9999.as:4823-4825`，我自不休 6581 超杀）：
    「攻击1横排2位精灵，合计造成600%攻击伤害」⇒ `parse_skill` 给出 count=2 与
    `target_rule = {"kind": "横排"}`；装配后走 `pick_targets` 的「横排」两阶段分支。

    站位：攻击者 slot 6（横排 0、纵深 2）；敌方 1:2(slot 0)、1:3(slot 3) 在横排 0，
    1:5(slot 1) 持 [集中·全体]。自然目标 = [1:2, 1:3]（同横排按格子编号取 2 位）；
    第二阶段两位都被改写并段到 1:5 ⇒ `['1:5', '1:5']`、1:5 吃 2 段。
    修复前这条技能没有规则，退化到默认选目标（跨排选 2 位），这正是第二十轮桶 A 的
    `new-10-05-nmn-vs-sbn` #19 / `new-10-05-尼莫妮vs女帝` #18 的形态。
    """
    parsed = dict(parse_skill("攻击1横排2位精灵，合计造成600%攻击伤害")["attack"], id=206581)
    assert parsed["target_rule"] == {"kind": "横排"} and parsed["count"] == 2
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 3, hp=BIG),
                          make_unit(1, 5, 1, hp=BIG)])
    add(engine, "1:5", "集中·全体")
    assert engine.pick_targets(engine.units[ATTACKER], dict(parsed), 2) == ["1:5", "1:5"]
    assert attack(engine, parsed) == [("1:5", 1), ("1:5", 2)]


def test_parsed_row_total_skill_hits_once_when_the_row_has_one_alive():
    """第二十一轮：#18 的形态——目标横排只剩 1 只存活 ⇒ 横排自然目标 1 位、改写后 1 段。

    真机 `new-10-05-尼莫妮vs女帝` #18 是 `1:3362×1`（Row 2 只剩一只存活）；
    修复前引擎按默认选目标跨排多选了 1 位（`1:3362×2`）。
    """
    parsed = dict(parse_skill("攻击1横排2位精灵，合计造成600%攻击伤害")["attack"], id=206581)
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 5, 1, hp=BIG)])
    add(engine, "1:5", "集中·全体")
    assert engine.pick_targets(engine.units[ATTACKER], dict(parsed), 2) == ["1:5"]
    assert attack(engine, parsed) == [("1:5", 1)]


def test_parsed_row_total_skill_single_target_keeps_focus_holder():
    """第二十一轮 t6：206581（1 横排 2 位）的**单目标**路径也要保住 [集中] 改写。

    单目标路径服务重放的 `target` 检查、`pick_targets` 的 `count <= 1` 与解神早退位。站位：
    攻击者 slot 6（横排 0）；敌阵 1:2(slot 0)、1:3(slot 3) 在横排 0，1:9(slot 1)、1:5(slot 4)
    在横排 1，其中 1:5 持 [集中·全体]。自然行首 = 1:2 ⇒ 改写一次 ⇒ **1:5**；
    旧写法（先改写成 1:5、再取横排 1 的行首）会返回 1:9，把集中持有者换掉。
    多目标路径不受影响：自然行 0 的 2 位并段到持有者（`['1:5', '1:5']`）。
    """
    parsed = dict(parse_skill("攻击1横排2位精灵，合计造成600%攻击伤害")["attack"], id=206581)
    engine = make_engine([make_unit(1, 2, 0, hp=BIG), make_unit(1, 3, 3, hp=BIG),
                          make_unit(1, 9, 1, hp=BIG), make_unit(1, 5, 4, hp=BIG)])
    add(engine, "1:5", "集中·全体")
    assert engine.pick_target(engine.units[ATTACKER], dict(parsed)) == "1:5"
    assert engine.pick_targets(engine.units[ATTACKER], dict(parsed), 2) == ["1:5", "1:5"]


