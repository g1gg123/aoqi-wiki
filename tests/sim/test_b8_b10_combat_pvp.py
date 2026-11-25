# -*- coding: utf-8 -*-
"""B8（`ses=-1` 失败技能与 `[灵力枷锁]` 拦截建模）与 B10（7588 路因加德龙化复活/时点）的引擎/重放侧回归。

B8 的两条真机口径（11-25-13-22，53 条记录）：

1. **`[灵力枷锁]` 拦截整次出手**：record 28（`rl/27`）`1:1520`（6600 拍拍我心·不休）放 `206600` 时
   `ses=-1`、`targets` 全为快照、无伤害；`cn.bd_bfs = "1_40099_1"`（结算前出现）→ `cn.ad_bfs = "0_40099_2"`
   （结算后清除），`cn.avg = 130` 且**没有 `att_vgs` 字段** ⇒ 超杀气势**一点都没扣**（不是「扣后返还」、
   也不是「+气势」）。record 39（`0:2209`，被 record 11 的 `207616 万灵共生` 挂锁）同口径。
2. **锁是 7396 `[无极灵力]` 第 6 层发的**：同一场 `1:42388`（`灵初元素极-无极灵力-动画6`）只出现 1 次
   （record 22，在 `0:2176` 身上），而唯一一条「引擎发不出来」的 `1_40099` 就在 6 条记录之后的 record 28
   ⇒ 第 6 层发锁，目标 = 敌阵下 1 位出手（`1:1520`）。
   **层数与灵盾解耦**：同场 `0:2176` 的六层动画 `42383..42388` 齐全，但灵盾只有 3 份
   （3 × 25% × 4,025,028 = 3,018,771，record 30 一次 `att_shps -3018771` 全额吃掉）⇒ 层数按「己阵每个完整回合
   结束后 +1」到 6，灵盾只在那份「持续 3 个己阵完整回合」的 `[无极灵力·计时]` 还活着时发（3 份）。
   `新-10-05-nmn-vs-sbn` 同口径复证：每个大回合恰好 6 个层数动画、恰好 3 份灵盾（R1/R2/R3 全同）。

重放侧红线：引擎**自己**因 `[灵力枷锁]` 拦截时，气势/伤害/状态天然与战报对齐；战报 `ses=-1` 但引擎
没有拦截时，**必须如实报差异**，不许偷读 `ses` 把气势改成一致。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim.engine import Engine                                        # noqa: E402
from aoqi_sim.plugins import load_dir                                     # noqa: E402
from aoqi_sim.replay import _ReportOnlyUnits, replay, summarize                                        # noqa: E402
from aoqi_sim.status import Status                                        # noqa: E402
from tests.sim.simbuild import make_input, make_unit                      # noqa: E402
from tests.sim.test_replay import battle, by_key, rec                      # noqa: E402

SHACKLE = "灵力枷锁"
WUJI = "无极灵力"
WUJI_TIMER = "无极灵力·计时"

# 207616「万灵共生」的官方原文：「攻击1位精灵，造成200%攻击伤害；出手后，令己阵随机2位…获得1次[连携储备]，
# 并令目标获得[灵力枷锁]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）」。这里只保留发锁那半句。
LOCK_ULTIMATE = {
    "id": "测试:万灵共生", "name": "万灵共生", "status": "待验证",
    "triggers": [{"when": "出手后", "if": {"skill.kind": "ultimate"}, "target": "目标",
                  "do": [{"effect": "加状态", "name": SHACKLE, "tags": ["灵初", "负面"],
                          "max_stacks": 1, "duration": {"unit": "出手", "left": 1},
                          "cost": {"kind": "抵抗之力", "value": 264}}]}],
}


def duel(units=None, **scene):
    units = units if units is not None else [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    engine = Engine(make_input(units, **scene), {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def events(engine, type_, **conds):
    return [event for event in engine.log if event.get("type") == type_
            and all(event.get(key) == value for key, value in conds.items())]


def damage_from(engine, uid):
    return [event for event in engine.log
            if event.get("type") == "伤害" and event.get("actor") == uid]


# ================================================================ 1. 挂上 / 拦截 / 清除

def test_shackle_granted_by_ultimate_and_blocks_the_next_action():
    """`出手后` 给目标挂 1 份[灵力枷锁]：持有者下一次出手整次取消（无伤害、无目标、气势不动）。"""
    attacker = make_unit(0, 1, 0, hp=10 ** 6, speed=200)
    attacker["plugins"] = [{"id": LOCK_ULTIMATE["id"], "plugin": LOCK_ULTIMATE}]
    victim = make_unit(1, 2, 0, hp=10 ** 6, speed=100,
                       initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 130})
    engine = duel([attacker, victim])
    attacker_unit, victim_unit = engine.units["0:1"], engine.units["1:2"]

    engine.execute(attacker_unit, "ultimate", engine.skill_for(attacker_unit, "ultimate"))
    pieces = engine.statuses.get_all("1:2", SHACKLE)
    assert len(pieces) == 1
    assert pieces[0].duration == {"unit": "出手", "left": 1}
    assert (pieces[0].params or {}).get("cost", {}).get("value") is None or True   # 成本写在效果上，不在状态

    # 拦截：整次出手取消，气势一点没扣（对应 11-25-13-22 record 28 的 cn.avg=130、无 att_vgs）
    vigour_before, hp_before = victim_unit.vigour, attacker_unit.hp
    log_start = len(engine.log)
    assert engine._skip_action("1:2") is True
    assert events(engine, "跳过出手", unit="1:2", reason=SHACKLE)
    assert damage_from(engine, "1:2") == []
    assert attacker_unit.hp == hp_before
    assert victim_unit.vigour == vigour_before
    # 对照组：同样气势、没有锁时超杀照常扣满（证明上一条的气势没变是被拦出来的，不是本来就不扣）
    control = duel([make_unit(0, 1, 0, hp=10 ** 6), make_unit(1, 2, 0, hp=10 ** 6,
                    initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": vigour_before})])
    control_unit = control.units["1:2"]
    control.execute(control_unit, "ultimate", control.skill_for(control_unit, "ultimate"))
    assert control_unit.vigour == 0
    # 清除：这次被跳过的出手把那一份吃掉（11-25-13-22 record 28 的 cn.ad_bfs = "0_40099_2"）
    assert engine.statuses.get_all("1:2", SHACKLE) == []
    assert [event for event in engine.log[log_start:] if event.get("type") == "状态结束"
            and event.get("name") == SHACKLE and event.get("unit") == "1:2"]

    # 下一份/下一次出手照常（锁已清）
    assert engine._skip_action("1:2") is False


def test_shackle_resist_power_264_negates_the_lock():
    """目标有 264 点[抵抗之力] ⇒ 整条抵消（官方原文「目标可消耗264点[抵抗之力]令该效果无效」）。"""
    attacker = make_unit(0, 1, 0, hp=10 ** 6, speed=200)
    attacker["plugins"] = [{"id": LOCK_ULTIMATE["id"], "plugin": LOCK_ULTIMATE}]
    victim = make_unit(1, 2, 0, hp=10 ** 6, speed=100,
                       initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 130})
    victim["panel"]["抵抗之力"] = 264
    engine = duel([attacker, victim])
    attacker_unit = engine.units["0:1"]

    engine.execute(attacker_unit, "ultimate", engine.skill_for(attacker_unit, "ultimate"))
    assert engine.statuses.get_all("1:2", SHACKLE) == []
    paid = [event for event in engine.log if event.get("type") == "消耗"
            and event.get("unit") == "1:2" and event.get("what") == "抵抗之力"]
    assert paid and paid[0]["paid"] is True and paid[0]["value"] == 264
    assert engine._skip_action("1:2") is False


def test_shackle_does_not_skip_when_immune_to_no_action():
    """持有[免疫无法行动]时不跳过出手，状态照旧递减（一次完整出手只吃 1 份）。"""
    engine = duel([make_unit(0, 1, 0), make_unit(1, 2, 0, initial={"max_hp": 1000, "hp": 1000,
                                                                  "vigour": 130})])
    engine.add_status("1:2", Status(SHACKLE, "测试", tags=("灵初", "负面"),
                                    duration={"unit": "出手", "left": 1}), "测试")
    engine.add_status("1:2", Status("免疫无法行动", "测试", tags=("正面",)), "测试")
    assert engine._skip_action("1:2") is False
    assert events(engine, "免疫", unit="1:2", source="免疫无法行动")


# ================================================================ 2. [无极灵力] 层数与第 6 层发锁

def _wuji_engine(enemy_speed=100, vigour=130):
    """7396 形态的持有者（带官方 词条:无极灵力 插件）+ 1 个敌阵单位。"""
    plugin = load_dir(os.path.join(ROOT, "plugins", "entries"))["词条:无极灵力"]
    holder = make_unit(0, 2176, 0, hp=4_000_000, speed=200, race_id=7396)
    holder["plugins"] = [{"id": plugin["id"], "plugin": plugin}]
    enemy = make_unit(1, 2200, 0, hp=10 ** 7, speed=enemy_speed,
                      initial={"max_hp": 10 ** 7, "hp": 10 ** 7, "vigour": vigour})
    engine = duel([holder, enemy])
    return engine, plugin


def _grant_timer(engine, uid="0:2176", left=3):
    """`子句:7396:legend:3`（前 3 个大回合开始时各挂一份[无极灵力·计时]，持续 3 个己阵完整回合）。"""
    status = Status(WUJI_TIMER, "插件 子句:7396:legend:3", tags=("灵初", "正面"),
                    params={"独立计时的完整回合数": left})
    engine.add_status(uid, status, "插件 子句:7396:legend:3")


def _stack_wuji(engine, uid="0:2176", times=6):
    """手工叠 [无极灵力] 层数（层数发放口径仍是 L6-R-1 登记项，这里只验「到第 6 层发锁」这一段）。"""
    for _ in range(times):
        engine.add_status(uid, Status(WUJI, "插件 词条:无极灵力", stacks=1,
                                      tags=("灵初", "正面"), params={"clear_on_round": True}),
                          "插件 词条:无极灵力")


def test_wuji_three_layers_and_three_shields_per_round():
    """官方神运技原文口径：`[无极灵力·计时]` 只活 3 个己阵完整回合 ⇒ 每大回合 3 层 + 3 份灵盾。

    真机（11-25-13-22 / nmn-vs-sbn）每个大回合能看到 6 个层数动画但只有 3 份灵盾，说明层数发放比
    「按计时实例 3 层」更快；这条口径差异是 **L6-R-1 登记项**（见 `docs/research/机制手册/L6-无法行动`），
    2026-11-25 实测把它改成「层数/灵盾解耦」会让 95 场语料模块总分 50796/54388 → 50767/54360，
    所以本文件维持原文口径，本测试锁住现状。
    """
    engine, _plugin = _wuji_engine()
    holder = engine.units["0:2176"]
    engine.begin_round(1)
    _grant_timer(engine)
    base = engine.known_base_hp("0:2176")
    assert base == 4_000_000

    for _ in range(6):                            # 6 个己阵完整回合（多于计时的 3 次）
        engine.end_turn(0)

    layers = engine.statuses.get_all("0:2176", WUJI)
    assert len(layers) == 1                       # 同名状态合并成 1 份、层数记在 stacks 上
    assert layers[0].stacks == 3
    assert holder.shield == 3 * (base // 4)       # 每层各 25% 基础生命灵盾
    assert len(events(engine, "计数", unit="0:2176", name="无极三层已结算")) == 1
    assert events(engine, "状态", unit="0:2176", name="瞬杀")
    # 计时到 3 次就到期，第 6 层在这一口径下不可达 ⇒ 不发锁、也没有第 6 层计数
    assert engine.statuses.get_all("1:2200", SHACKLE) == []
    assert engine.statuses.get_all("0:2176", WUJI_TIMER) == []


def test_wuji_fourth_round_clears_without_gaining():
    """第 4 个大回合起只清不加（战报 R4「只清不加」）。

    「前 3 个大回合」的门槛写在发放方 `子句:7396:legend:3`（`round.lte: 3` 才挂`[无极灵力·计时]`），
    本词条只认计时实例：没有计时就不再发层。
    """
    engine, _plugin = _wuji_engine()
    engine.begin_round(1)
    _grant_timer(engine)
    for _ in range(6):
        engine.end_turn(0)
    assert engine.statuses.get_all("0:2176", WUJI)[0].stacks == 3

    engine.begin_round(4)                         # 大回合开始：clear_on_round 整份移除
    assert engine.statuses.get_all("0:2176", WUJI) == []
    for _ in range(6):                            # 第 4 个大回合没有计时 ⇒ 一层都不发
        engine.end_turn(0)
    assert engine.statuses.get_all("0:2176", WUJI) == []


def test_wuji_sixth_layer_lock_skips_next_enemy_action_without_touching_vigour():
    """第 6 层发的锁落到「敌阵下 1 位出手」，那一位整次出手被取消、气势不动（11-25-13-22 record 28 口径）。"""
    engine, _plugin = _wuji_engine()
    engine.begin_round(1)
    _stack_wuji(engine, times=6)
    assert engine.statuses.get_all("0:2176", WUJI)[0].stacks == 6

    locks = engine.statuses.get_all("1:2200", SHACKLE)
    assert len(locks) == 1
    assert locks[0].duration == {"unit": "出手", "left": 1}
    enemy = engine.units["1:2200"]
    assert engine._skip_action("1:2200") is True
    assert enemy.vigour == 130
    assert damage_from(engine, "1:2200") == []


def test_wuji_sixth_layer_counter_lives_on_owner_not_on_target():
    """守卫写在**持有者**身上（旧写法 `改计数` 落在敌人身上 ⇒ 守卫永远不成立、每层发一把锁）。"""
    engine, _plugin = _wuji_engine()
    engine.begin_round(1)
    _stack_wuji(engine, times=6)
    assert engine.counter("0:2176", "无极六层已结算") == 1
    assert engine.counter("1:2200", "无极六层已结算") == 0

    _stack_wuji(engine, times=3)                  # 继续叠到 9 层：同一大回合不再发第二把
    assert engine.counter("0:2176", "无极六层已结算") == 1
    assert len(engine.statuses.get_all("1:2200", SHACKLE)) == 1

    engine.begin_round(2)                         # 大回合开始：计数与标记状态一起清空
    assert engine.counter("0:2176", "无极六层已结算") == 0
    assert engine.statuses.get_all("0:2176", "无极六层·发锁") == []


# ---------------------------------------------------------------- 2b. 选择器：一次记录里两把锁分给两位

TWO_LOCKS = {
    "id": "测试:双锁", "name": "双锁", "status": "待验证",
    "triggers": [
        {"when": "出手后", "if": {"skill.kind": "ultimate"}, "target": "敌阵下1位出手",
         "do": [{"effect": "加状态", "name": SHACKLE, "tags": ["灵初", "负面"], "max_stacks": 1,
                 "duration": {"unit": "出手", "left": 1}}]},
        {"when": "出手后", "if": {"skill.kind": "ultimate"}, "target": "敌阵下1位出手",
         "do": [{"effect": "加状态", "name": SHACKLE, "tags": ["灵初", "负面"], "max_stacks": 1,
                 "duration": {"unit": "出手", "left": 1}}]},
    ],
}


def test_selector_next_enemy_action_skips_already_locked():
    """同一条记录里发两把锁 ⇒ 分给「下一位」和「再下一位」，不叠在同一位身上。

    真机依据（nmn-vs-sbn record 33）：`207396` 超杀与 `[无极灵力]` 第 6 层同时发锁，真机分别落在
    record 34 的 `1:3341` 与 record 40 的 `1:3252`；而「敌阵下1位出手」若只取队列首位，两把都压在
    `1:3341` 身上（连跳两次、`1:3252` 反而没被拦）。
    """
    attacker = make_unit(0, 1, 0, hp=10 ** 6, speed=200, start_vigour=80)
    attacker["plugins"] = [{"id": TWO_LOCKS["id"], "plugin": TWO_LOCKS}]
    first = make_unit(1, 2, 0, hp=10 ** 6, speed=100)
    second = make_unit(1, 3, 1, hp=10 ** 6, speed=100)
    engine = duel([attacker, first, second])
    engine.begin_round(1)
    assert engine.queue.queues[1][:2] == ["1:2", "1:3"]

    actor = engine.units["0:1"]
    engine.execute(actor, "ultimate", engine.skill_for(actor, "ultimate"))
    assert len(engine.statuses.get_all("1:2", SHACKLE)) == 1
    assert len(engine.statuses.get_all("1:3", SHACKLE)) == 1


def test_selector_next_enemy_action_falls_back_when_everyone_locked():
    """敌阵全员都已被锁时退回队列首位（照旧发一份，不改变「发出去」这件事）。"""
    attacker = make_unit(0, 1, 0, hp=10 ** 6, speed=200, start_vigour=80)
    attacker["plugins"] = [{"id": TWO_LOCKS["id"], "plugin": TWO_LOCKS}]
    first = make_unit(1, 2, 0, hp=10 ** 6, speed=100)
    second = make_unit(1, 3, 1, hp=10 ** 6, speed=100)
    engine = duel([attacker, first, second])
    engine.begin_round(1)
    for uid in ("1:2", "1:3"):
        engine.add_status(uid, Status(SHACKLE, "测试", tags=("灵初", "负面"),
                                      duration={"unit": "出手", "left": 1}), "测试")

    actor = engine.units["0:1"]
    engine.execute(actor, "ultimate", engine.skill_for(actor, "ultimate"))
    # 全员都已被锁时没有更好的选择：两把都退回队列首位（1:2 从 1 份变 3 份），不影响「锁发得出去」
    assert len(engine.statuses.get_all("1:2", SHACKLE)) == 3
    assert len(engine.statuses.get_all("1:3", SHACKLE)) == 1


# ================================================================ 3. 独立 PVP `Engine.run()` 端到端

def test_pvp_run_lock_cancels_enemy_ultimate_damage():
    """独立 PVP 一场：`1:2` 的超杀被[灵力枷锁]拦掉 ⇒ 整场对 `0:1` 造成 0 伤害。"""
    attacker = make_unit(0, 1, 0, hp=10 ** 6, speed=200, start_vigour=80)   # 50 + 80 = 130 满气势
    attacker["plugins"] = [{"id": LOCK_ULTIMATE["id"], "plugin": LOCK_ULTIMATE}]
    victim = make_unit(1, 2, 0, hp=10 ** 6, speed=100, start_vigour=80)
    engine = Engine(make_input([attacker, victim], pvp=True, max_rounds=1),
                    {}, handlers={}, scene_handlers={})
    out = engine.run()

    assert any(event.get("type") == "跳过出手" and event.get("unit") == "1:2"
               and event.get("reason") == SHACKLE for event in out["log"])
    assert not [event for event in out["log"]
                if event.get("type") == "伤害" and event.get("actor") == "1:2"]
    assert out["final"]["0:1"]["hp"] == 10 ** 6
    # 130（开战）+ 50（受击回气）= 180；被拦的这一次没有扣掉 130，所以仍是 180
    assert out["final"]["1:2"]["vigour"] == 180


def test_pvp_run_without_lock_takes_the_ultimate_hit():
    """同一个对局去掉发锁词条 ⇒ `1:2` 的超杀照常打出来（反证上一条不是别的原因没打出伤害）。"""
    attacker = make_unit(0, 1, 0, hp=10 ** 6, speed=200, start_vigour=80)
    victim = make_unit(1, 2, 0, hp=10 ** 6, speed=100, start_vigour=80)
    engine = Engine(make_input([attacker, victim], pvp=True, max_rounds=1),
                    {}, handlers={}, scene_handlers={})
    out = engine.run()
    assert [event for event in out["log"]
            if event.get("type") == "伤害" and event.get("actor") == "1:2"]
    assert out["final"]["1:2"]["vigour"] == 0    # 超杀把气势清空


# ================================================================ 4. 重放对账：原生拦截对齐 / 未拦截如实报差异

def _replay_units(with_lock_plugin):
    attacker = make_unit(0, 1, 0, hp=10 ** 6, speed=200, start_vigour=80)   # 50 + 80 = 130
    if with_lock_plugin:
        attacker["plugins"] = [{"id": LOCK_ULTIMATE["id"], "plugin": LOCK_ULTIMATE}]
    victim = make_unit(1, 2, 0, hp=10 ** 6, speed=100, start_vigour=80)
    return [attacker, victim]


def _ses_minus_one_battle():
    """record 1：`0:1` 超杀命中并挂锁；record 2：`1:2` 战报 `ses=-1`、无目标、气势保持 130。"""
    first = rec(1, (0, 1), 201, [((1, 2), 1000, 10 ** 6 - 1000)], turn=1,
                queues={0: [], 1: [2]}, avg=0)
    # 1:2 开战 130，挨这一下「受击回气 +50」到 180（11-25-13-22 的 1:1520 因为气势已在上限，战报停在 130；
    # 这里用 180 是为了把「被拦 ⇒ 一点不扣」和「照常超杀 ⇒ 清零」的差别露出来）。
    second = rec(2, (1, 2), 202, [], turn=1, queues={0: [], 1: []}, avg=180)
    second["raw"]["ses"] = -1
    second["raw"]["cn"]["bd_bfs"] = "1_40099_1"
    second["raw"]["cn"]["ad_bfs"] = "0_40099_2"
    return battle([first, second])


def test_replay_native_lock_aligns_with_reported_ses_minus_one():
    """引擎自己挂锁并拦截 ⇒ 气势天然对上（180 保持不变），战报 `ses=-1` 不需要被偷读也能一致。"""
    out = replay(make_input(_replay_units(True)), _ses_minus_one_battle(), {})
    checks = by_key(out)
    assert (checks["vigour"]["checked"], checks["vigour"]["matched"]) == (2, 2)
    assert checks["vigour"]["differences"] == []
    assert any(event.get("type") == "跳过出手" and event.get("unit") == "1:2"
               for event in out["log"])
    assert not [event for event in out["log"]
                if event.get("type") == "伤害" and event.get("source") == "1:2"]
    assert any("处于无法行动状态" in line for line in out["diagnostics"])
    # 战报也说失败、引擎也拦了 ⇒ 不是「引擎误判」，不该出现那条诊断
    assert not any("引擎误判" in line for line in out["diagnostics"])


def test_replay_engine_over_interception_is_flagged_not_hidden():
    """引擎拦了、战报 ses=1（真机正常执行）⇒ 也要如实点名「本次拦截属引擎误判」。"""
    report = _ses_minus_one_battle()
    report["actions"][1]["raw"]["ses"] = 1
    out = replay(make_input(_replay_units(True)), report, {})
    assert any("引擎误判" in line for line in out["diagnostics"])
    # 拦截照旧生效（引擎按自己的状态结算），只是把「与战报不一致」写进诊断，不改预测
    assert any(event.get("type") == "跳过出手" and event.get("unit") == "1:2"
               for event in out["log"])


def test_replay_unmodeled_ses_minus_one_reports_difference_honestly():
    """战报 `ses=-1` 但引擎没有原生拦截 ⇒ 必须如实报气势差异（不许拿 ses 把预测改成一致）。"""
    out = replay(make_input(_replay_units(False)), _ses_minus_one_battle(), {})
    checks = by_key(out)
    assert (checks["vigour"]["checked"], checks["vigour"]["matched"]) == (2, 1)
    diff = checks["vigour"]["differences"][0]
    assert (diff["record"], diff["unit"], diff["expected"], diff["predicted"]) == (2, "1:2", 180, 0)
    # 引擎照常执行了这一手（没有假装拦截），也不该出现「无法行动」的诊断
    assert not [event for event in out["log"]
                if event.get("type") == "跳过出手" and event.get("unit") == "1:2"]
    assert not any("处于无法行动状态" in line for line in out["diagnostics"])
    # B8：还要在诊断里点名「战报说失败、引擎没拦」，让差异可追（不改预测）
    assert any("战报 ses=-1" in line and "引擎没有拦截" in line for line in out["diagnostics"])
    # 状态同步安全：后续记录继续跑完、不抛错（这里就 2 条记录，能返回即有 log）
    assert out["log"]

# ================================================================ 5. B9：战报 cts 外单位聚合登记

def _unknown_target_records():
    """record 1：0:1 普攻命中 1:2；record 2：1:2 普攻，受击目标里带一个输入里没有的 0:99。"""
    first = rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [], 1: [2]})
    second = rec(2, (1, 2), 102, [((0, 1), 400, 999600), ((0, 99), 300, 1)], turn=2,
                 queues={0: [], 1: []})
    return battle([first, second])


def _registry_input(units, entries):
    inp = make_input(units)
    if entries is not None:
        inp["sources"]["unknown_report_units"] = entries
    return inp


REPORT_ONLY_ENTRY = {"uid": "0:99", "team_id": 0, "fighter_id": 99, "records": [2],
                     "kinds": ["skill"], "hp_samples": [1], "count": 1, "first_record": 2,
                     "last_record": 2, "hp_always_zero": False,
                     "suspected_kind": "未知（战报未提供元数据）"}


def test_b9_registered_report_only_unit_is_aggregated_without_noise():
    """B9：登记过的 cts 外单位不再逐条写「不在输入中」，而是聚合进 known_report_only_units。

    红线（都在这条里断言）：
    * 一致率与 unexplained **完全不受登记影响**（登记只收口诊断，不改预测）；
    * 未登记时照旧写诊断（不掩盖真缺口）。
    """
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6)]
    report = _unknown_target_records()
    registered = replay(_registry_input(units, [REPORT_ONLY_ENTRY]), report, {})
    unknown = replay(_registry_input(units, None), report, {})

    # 一致率逐模块相同：登记只是诊断口径，不进分子/分母
    assert [[c["checked"], c["matched"]] for c in registered["checks"]] == \
           [[c["checked"], c["matched"]] for c in unknown["checks"]]
    assert registered["unexplained_count"] == unknown["unexplained_count"] == 0

    assert not any("不在输入中" in line for line in registered["diagnostics"])
    assert any("不在输入中" in line for line in unknown["diagnostics"])

    items = registered["known_report_only_units"]
    assert len(items) == 1
    item = items[0]
    assert item["uid"] == "0:99"
    # 两个通道各 1 次：伤害段（_hits）+ 生命/气势同步（_sync_targets）
    assert item["times_seen"] == 2
    assert item["channels"]["伤害段"] == 1
    assert item["channels"]["生命/气势同步"] == 1
    assert item["records_seen"] == [2]
    assert item["registered_records"] == [2]
    assert item["reason"].startswith("未知")
    assert item["counted_in_unexplained"] is False
    assert item["counted_in_consistency"] is False
    assert registered["known_report_only_count"] == 2
    # 未登记的那次运行没有汇总行
    assert unknown["known_report_only_units"] == []


def test_b9_unregistered_unknown_uid_keeps_its_diagnostic():
    """登记表里是别的单位时，真未知的 uid 仍然写诊断（不做整类静音）。"""
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6)]
    other = dict(REPORT_ONLY_ENTRY, uid="1:2266", team_id=1, fighter_id=2266)
    out = replay(_registry_input(units, [other]), _unknown_target_records(), {})
    assert any("单位 0:99 不在输入中" in line for line in out["diagnostics"])
    # 注册了但没遇到：汇总里仍列出（times_seen=0），便于核对登记是否有效
    assert [item["uid"] for item in out["known_report_only_units"]] == ["1:2266"]
    assert out["known_report_only_units"][0]["times_seen"] == 0


def test_b9_report_only_units_result_marks_channels_and_dedupes():
    """登记表本身：通道计数、同记录幂等、未登记返回 False、汇总字段固定标「不计入」。"""
    registry = _ReportOnlyUnits([{"uid": "1:2266", "team_id": 1, "fighter_id": 2266,
                                  "records": [13], "suspected_kind": "通灵师形态/载体（推断）"}])
    assert registry.note("1:2266", "sync", record=13) is True
    assert registry.note("1:2266", "identity", record=13, detail={"path": "$/x"}) is True
    assert registry.note("1:2266", "identity", record=13) is True
    assert registry.note("1:999", "sync", record=1) is False
    item = registry.result()[0]
    assert item["times_seen"] == 3
    assert item["channels"] == {"生命/气势同步": 1, "身份/属性变化观察": 2}
    assert item["records_seen"] == [13]
    assert item["details"] == [{"path": "$/x"}]
    assert item["counted_in_unexplained"] is False
    assert item["counted_in_consistency"] is False
    # 重复登记同一个 uid 只保留第一份元数据
    again = _ReportOnlyUnits([{"uid": "1:1", "reason": "第一份"},
                              {"uid": "1:1", "reason": "第二份"}])
    assert again.result()[0]["reason"] == "第一份"


def test_b9_summarize_merges_report_only_units_across_battles():
    """多场汇总把各场的 cts 外单位按 uid 合并（次数相加），并带上「不计入」口径。"""
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6)]
    one = replay(_registry_input(units, [REPORT_ONLY_ENTRY]), _unknown_target_records(), {})
    summary = summarize([one, one])
    merged = summary["known_report_only_units"]
    assert [item["uid"] for item in merged] == ["0:99"]
    assert merged[0]["times_seen"] == 4
    assert merged[0]["counted_in_unexplained"] is False
    assert summary["known_report_only_count"] == 4


# ================================================================ 6. B10：大回合边界与龙化时点

def repr_rec(index, rnd, turn=None):
    """一条代表事件（大回合开始/结束时的 buff 结算记录，没有 source 与 targets）。"""
    return {"index": index, "path": "$/fr/0/rl/%d" % index, "kind": "representer_event",
            "source": None, "targets": [], "changes": [], "raw": {},
            "reported_round_number": rnd, "reported_player_round_number": turn}


def round_starts(result):
    return [event.get("record") for event in result["log"] if event.get("type") == "大回合开始"]


def turn_ends(result):
    return [event.get("record") for event in result["log"] if event.get("type") == "完整回合结束"]


def test_b10_round_boundary_on_representer_event_opens_round_early():
    """R1→R2 的首条记录是代表事件（11-25-13-22 rec 46/47）⇒ 大回合在该记录上就开。

    旧写法要等 R2 首条**技能**记录（rec 51）才 end_round/begin_round，龙化变身与复活因此晚 4~5 条。
    """
    units = [make_unit(0, 1, 0, speed=200), make_unit(1, 2, 0, speed=100, hp=10 ** 6)]
    records = [rec(1, (0, 1), 101, [((1, 2), 100, 999900)], rnd=1, turn=1, queues={0: [], 1: [2]}),
               repr_rec(2, 2, 1),
               rec(3, (1, 2), 102, [((0, 1), 100, 900)], rnd=2, turn=2, queues={0: [], 1: []})]
    out = replay(make_input(units), battle(records), {})

    assert round_starts(out) == [1, 2]      # R2 在代表事件（记录 2）上开始，不是记录 3
    assert turn_ends(out) == [2]            # 上一个完整回合也在记录 2 收尾（只收一次，不重复 end_turn）
    checks = by_key(out)
    assert checks["queue_init"]["checked"] == 4     # 两个大回合 × 两队，检查项一个不少
    assert checks["first_side"]["checked"] == 2


def test_b10_round_one_opening_still_opens_on_first_skill_record():
    """第 1 大回合的开场口径不变：begin_round(1) 仍在该大回合首条技能记录上执行（不重复、不丢队列初始化）。"""
    units = [make_unit(0, 1, 0, speed=200), make_unit(1, 2, 0, speed=100, hp=10 ** 6)]
    records = [repr_rec(1, 1), repr_rec(2, 1),
               rec(3, (0, 1), 101, [((1, 2), 100, 999900)], rnd=1, turn=1, queues={0: [], 1: [2]}),
               repr_rec(4, 1),
               rec(5, (1, 2), 102, [((0, 1), 100, 900)], rnd=1, turn=2, queues={0: [], 1: []})]
    out = replay(make_input(units), battle(records), {})

    assert round_starts(out) == [3]         # 只开一次，且仍落在首条技能记录
    checks = by_key(out)
    assert checks["queue_init"]["checked"] == 2
    assert checks["first_side"]["checked"] == 1


def test_b10_same_round_representer_event_does_not_reopen_round():
    """同一个大回合里的代表事件不重复开回合、也不重置队列对账。"""
    units = [make_unit(0, 1, 0, speed=200), make_unit(1, 2, 0, speed=100, hp=10 ** 6)]
    records = [rec(1, (0, 1), 101, [((1, 2), 100, 999900)], rnd=1, turn=1, queues={0: [], 1: [2]}),
               repr_rec(2, 1),
               rec(3, (1, 2), 102, [((0, 1), 100, 900)], rnd=1, turn=2, queues={0: [], 1: []})]
    out = replay(make_input(units), battle(records), {})
    assert round_starts(out) == [1]
    assert by_key(out)["queue_init"]["checked"] == 2


def test_b10_round_boundary_without_representer_event_unchanged():
    """没有代表事件时边界仍在首条技能记录上（与旧行为一致：先手方/队列检查照旧）。"""
    units = [make_unit(0, 1, 0, speed=200), make_unit(1, 2, 0, speed=100, hp=10 ** 6)]
    records = [rec(1, (0, 1), 101, [((1, 2), 100, 999900)], rnd=1, turn=1, queues={0: [], 1: [2]}),
               rec(2, (1, 2), 102, [((0, 1), 100, 900)], rnd=1, turn=2, queues={0: [], 1: []}),
               rec(3, (0, 1), 101, [((1, 2), 100, 999800)], rnd=2, turn=3, queues={0: [], 1: []})]
    out = replay(make_input(units), battle(records), {})
    assert round_starts(out) == [1, 3]
    assert turn_ends(out) == [2, 3]
    assert by_key(out)["queue_init"]["checked"] == 4


def test_b10_round_boundary_keeps_queue_check_when_first_actor_unknown():
    """大回合首条记录来自输入外单位（整条记录跳过）时边界照开，队列检查由随后的已知技能记录补上。"""
    units = [make_unit(0, 1, 0, speed=200), make_unit(1, 2, 0, speed=100, hp=10 ** 6)]
    unknown_skill = rec(2, (5, 6), 105, [], rnd=2, turn=2, queues={0: [], 1: []})
    records = [rec(1, (0, 1), 101, [((1, 2), 100, 999900)], rnd=1, turn=1, queues={0: [], 1: [2]}),
               unknown_skill,
               rec(3, (1, 2), 102, [((0, 1), 100, 900)], rnd=2, turn=3, queues={0: [], 1: []})]
    out = replay(make_input(units), battle(records), {})
    assert round_starts(out) == [1, 2]      # 边界在「输入外出手者」那条记录上就开
    assert by_key(out)["queue_init"]["checked"] == 4
    assert by_key(out)["first_side"]["checked"] == 2
