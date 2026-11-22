# -*- coding: utf-8 -*-
"""L2/L3 剩余 4 项 32 场真机实证落地的防回归锁（2026-11-22）。

口径与证据（判读报告 docs/research/2026-11-22-L2L3-32场真机判读报告.md §0 顶层复核勘误版）
- 锁 1 [隐身] 按份并行独立计时（A，l3f-3-q1c2-hide-dual-1/2 vs -solo-1/2，2/2 场逐条同构）：
  7529 开战自带 40275（持续 1 个大回合）在 #9（R2 开战 200209）独立到期清除；6861 于 #5
  （team0 pr=1）回赠的 40192（持续 8 个敌阵完整回合，以施放者视角敌阵 = team0）独立留存至
  #29（team0 pr=8 结束时）精确清除（8/8 零误差）；solo 组对手是 7110（无 926861）整场不出现
  40192 ⇒ 证伪「取长 / 覆盖 / 累加」三分支。存法见 aoqi_sim/status.py 的「隐身」独立存份分支，
  不进 PIECE_WISE（那是「一次事件串行只扣 1 份」，[隐身] 是回合计时、各份必须并行倒计时）。
- 锁 2 N 次[强化消除] 按点逐份消耗抵抗之力（A，l3f-2a-s6-on-1/2 vs s6-off-1/2，4/4 场零误差）；
  左阵三只 position=(0,0),(0,1),(0,2) 同属 x=0 横排 ⇒ 6527 的「敌阵同横排 3 位」条件成立并挂上
  [伤害提升·25%]；3 次[强化消除]（66 点抵抗）后 6527 打同一 7272 的核心非破击伤害由 1,756,602
  精确降至 1,405,280 = 1/1.25（破击 167,200 不变）⇒ [灵初被动] 不免疫 + 抵抗 84 逐份判定
  （第 1 份扣 66 余 18 抵消、第 2 份 18 < 66 落地移除）。实现在
  aoqi_sim/effects.py 的 _apply_charge_wise_status。
- 锁 3 [免伤] 归 0 时格挡之力照常按倍率扣减（A，l3f-4b-nullify-block 4/4 + 阳性对照
  ctrl-1/2 2/2 精确吻合）：nullify-1/2/4 第 1 击 isbl=1 + bd_bfs=0_40200_1 + att_hps=0、
  第 2 击 isbl=0（含 nullify-3 #8 白板 100% 亦不格挡）⇒ P=228 扣 cost=200 后余 28 < 200；
  阳性对照 ctrl-1/2 严格按 P=1308 走 6 次格挡后到底（ctrl-2 #48 余 108 挡不住 200%、
  紧接白板 100% cost=100 ≤ 108 精准格挡余 8，精确到 1 点）。引擎本就 100% 正确、无需改动。
- 锁 4 全阵共享 1 次池跨目标即时扣尽（A，l3f-4a-pool1-multiseg-1/2 R1 #6，2/2 场一致）：
  7056 给己阵女性 1 次共享[免疫]（持有者 7056 + 7410），6802 单次出手 206802 打中 7056（t0）与
  7410（t1）：t0 7056 isIm=1（吃掉共享池）、t1 7410 isIm=0（当次出手内立刻破池掉盾
  -896,189 / -920,750）。实现在 Engine._settle_shared_pool_on_target_switch。
- 锁 5 多目标尾部随机与首位保底（A−，l2-q1-tail-6845 6 场，窗口 B N=77）：首位恒为
  pick_single、尾部 2 位无重复且不含首位，3 候选 C(3,2)=3 组合 χ²=0.4935 / p=0.781。
"""
from aoqi_sim.effects import apply_effect
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.rules.target import pick_single
from aoqi_sim.status import PIECE_WISE, Status
from tests.sim.simbuild import make_input, make_unit


ALL_PLUGINS = load_dir("plugins")


def duel(units=None, plugins=None, **scene):
    units = units or [make_unit(0, 1, 0, hp=10 ** 7), make_unit(1, 2, 0, hp=10 ** 7)]
    engine = Engine(make_input(units, **scene), dict(plugins or ALL_PLUGINS), handlers={},
                    scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def events(engine, type_, **conds):
    return [event for event in engine.log if event.get("type") == type_
            and all(event.get(key) == value for key, value in conds.items())]


# ---------------------------------------------------------------- 锁 1：[隐身] 按份并行独立计时


def test_hide_pieces_use_independent_timers_across_duration_units():
    """锁 1a（A，l3f-3-q1c2-hide-dual 2/2）：1 大回合版与 8 完整回合版同体并存、各自独立到期。

    改前（同名合并取长）：两种单位合并成 1 份、单位不同时被新获得的那份覆盖 ⇒ 40275 被延到
    40192 的时点（真机里 40275 在 R2 开战就清了、没有被延后）。
    """
    engine = duel()
    target = "1:2"
    engine.add_status(target, Status("隐身", "天命 927529", tags=("正面",),
                                     duration={"unit": "大回合", "left": 1}), "天命 927529")
    engine.add_status(target, Status("隐身", "神运 926861", tags=("正面",),
                                     duration={"unit": "完整回合", "left": 8}), "神运 926861")
    pieces = engine.statuses.get_all(target, "隐身")
    assert len(pieces) == 2                                        # 各存一份（改前只有 1 份）
    assert sorted(s.duration["unit"] for s in pieces) == ["大回合", "完整回合"]

    engine.end_round()                                             # 第 1 个大回合末
    left = engine.statuses.get_all(target, "隐身")
    assert len(left) == 1 and left[0].duration == {"unit": "完整回合", "left": 8}
    assert engine.statuses.has(target, "隐身")                      # 还剩完整回合版 ⇒ 仍然隐身

    for _ in range(7):                                             # 第 1..7 个完整回合
        engine.end_turn(1)
    assert [s.duration for s in engine.statuses.get_all(target, "隐身")] == [
        {"unit": "完整回合", "left": 1}]
    engine.end_turn(1)                                             # 第 8 个完整回合末
    assert engine.statuses.get_all(target, "隐身") == []
    assert engine.statuses.has(target, "隐身") is False             # 彻底退出隐身


def test_hide_pieces_with_same_unit_count_side_by_side():
    """锁 1b（防误走 PIECE_WISE 串行扣）：2 完整回合 + 4 完整回合各自并行，分别在第 2、第 4 个回合到期。

    PIECE_WISE 的语义是「一次事件串行只扣 1 份」（[免伤]/[灵力枷锁] 的按次消耗）；把 [隐身]
    放进去会让一次 end_turn 只扣一份、另一份留到下一次事件 ⇒ 第 2 个完整回合只会掉 1 份、
    第 4 个回合才凑齐，与「各自独立倒计时」的读数不同。这里把两件的到期点钉死在 2 / 4。
    """
    assert "隐身" not in PIECE_WISE                                # 语义边界锁
    engine = duel()
    target = "1:2"
    engine.add_status(target, Status("隐身", "A", tags=("正面",),
                                     duration={"unit": "完整回合", "left": 2}), "A")
    engine.add_status(target, Status("隐身", "B", tags=("正面",),
                                     duration={"unit": "完整回合", "left": 4}), "B")

    engine.end_turn(1)                                             # 第 1 个完整回合
    assert sorted(s.duration["left"] for s in engine.statuses.get_all(target, "隐身")) == [1, 3]
    engine.end_turn(1)                                             # 第 2 个：2 回合版到期
    assert [(s.source, s.duration["left"]) for s in engine.statuses.get_all(target, "隐身")] == [
        ("B", 2)]
    engine.end_turn(1)                                             # 第 3 个
    assert [(s.source, s.duration["left"]) for s in engine.statuses.get_all(target, "隐身")] == [
        ("B", 1)]
    engine.end_turn(1)                                             # 第 4 个：4 回合版到期
    assert engine.statuses.get_all(target, "隐身") == []
    assert engine.statuses.has(target, "隐身") is False


def test_hide_remove_clears_every_piece_and_has_stays_true_while_any_left():
    """锁 1c：has 只要还剩任意 1 份就是隐身；remove（死亡/驱散）一次移除全部份数。"""
    engine = duel()
    target = "1:2"
    for left in (3, 5):
        engine.add_status(target, Status("隐身", "s%d" % left, tags=("正面",),
                                         duration={"unit": "完整回合", "left": left}), "s%d" % left)
    assert len(engine.statuses.get_all(target, "隐身")) == 2
    assert engine.statuses.has(target, "隐身") is True
    engine.end_turn(1)
    assert engine.statuses.has(target, "隐身") is True             # 任意一份在 = 隐身

    engine.remove_status(target, "隐身", "驱散")
    assert engine.statuses.get_all(target, "隐身") == []
    assert engine.statuses.has(target, "隐身") is False


def test_hide_is_not_merged_with_existing_single_piece():
    """锁 1d：已有 1 份时再获得 1 份也各存一份（不是叠层、不是取长）。"""
    engine = duel()
    target = "1:2"
    engine.add_status(target, Status("隐身", "A", tags=("正面",),
                                     duration={"unit": "完整回合", "left": 2}), "A")
    engine.add_status(target, Status("隐身", "A", tags=("正面",),
                                     duration={"unit": "完整回合", "left": 2}), "A")
    pieces = engine.statuses.get_all(target, "隐身")
    assert len(pieces) == 2 and [s.stacks for s in pieces] == [1, 1]


# ---------------------------------------------------------------- 锁 2：N 次[强化消除] 按点逐份消耗


def _stronger_removal_effect(charges=3, cost=66):
    return {"effect": "加状态", "name": "强化消除", "tags": ["灵初", "负面"], "max_stacks": 1,
            "charges": charges, "cost": {"kind": "抵抗之力", "value": cost}}


def test_charge_wise_removal_eats_resistance_piece_by_piece():
    """锁 2a（A，l3f-2a-s6 4/4）：抵抗 84 对 3×66 —— 第 1 份扣 66 余 18 抵消，第 2 份穿透生效。

    改前：只判 1 次 _power_cost_branch，84 ≥ 66 ⇒ 整条 3 份一起被吞掉（[伤害提升·25%] 保留），
    与真机 1,405,280 / 1,756,602 = 0.799999 = 1/1.25 直接冲突。
    """
    target = make_unit(1, 2, 0, hp=10 ** 7)
    target["panel"]["抵抗之力"] = 84
    engine = duel([make_unit(0, 1, 0), target])
    engine.add_status("1:2", Status("伤害提升", "测试", max_stacks=1, params={"value": 0.25},
                                    tags=("灵初", "正面")), "测试")

    apply_effect(engine, _stronger_removal_effect(), ["1:2"],
                 {"owner": engine.units["0:1"], "team": 0}, "测试")

    assert engine.powers[("1:2", "抵抗之力")] == 18                 # 第 1 份扣 66
    assert engine.statuses.has("1:2", "伤害提升") is False           # 第 2 份穿透并移除
    assert engine.statuses.get_all("1:2", "强化消除") == []          # 实例即触发即清，不残留
    paid = [(event["before"], event["paid"]) for event in engine.log
            if event.get("type") == "消耗" and event.get("what") == "抵抗之力"]
    # 3 份各判各的：第 1 份付得起（余 18），第 2、3 份都付不起（18 < 66，且不扣点）。
    # 改前只判 1 次 ⇒ 这里只有 [(84, True)] 一条。
    assert paid == [(84, True), (18, False), (18, False)]


def test_charge_wise_removal_fully_negated_when_resistance_suffices():
    """锁 2b（对照）：抵抗 200 ≥ 3×66 时 3 份全抵消、[伤害提升·25%] 保留、余 2 点。"""
    target = make_unit(1, 2, 0, hp=10 ** 7)
    target["panel"]["抵抗之力"] = 200
    engine = duel([make_unit(0, 1, 0), target])
    engine.add_status("1:2", Status("伤害提升", "测试", max_stacks=1, params={"value": 0.25},
                                    tags=("灵初", "正面")), "测试")

    apply_effect(engine, _stronger_removal_effect(), ["1:2"],
                 {"owner": engine.units["0:1"], "team": 0}, "测试")

    assert engine.powers[("1:2", "抵抗之力")] == 2                  # 200 − 3×66
    assert engine.statuses.has("1:2", "伤害提升") is True            # 三份都被抵消 ⇒ 状态保留
    assert engine.statuses.get_all("1:2", "强化消除") == []
    assert len([event for event in engine.log
                if event.get("type") == "消耗" and event.get("what") == "抵抗之力"]) == 3


def test_charge_wise_removal_does_not_trigger_lingchu_passive_immunity():
    """锁 2c（A，l3f-2a-s6）：[灵初被动] 不免疫 [强化消除]（tags 为灵初/负面，不是初级负面）。"""
    target = make_unit(1, 2, 0, hp=10 ** 7)
    target["panel"]["抵抗之力"] = 0                                  # 付不起 ⇒ 必定穿透
    engine = duel([make_unit(0, 1, 0), target])
    engine.add_status("1:2", Status("灵初被动", "词条:灵初被动", tags=("灵初", "正面"),
                                    params={"immune_tags": [["初级", "负面"], ["控制"]]}),
                      "词条:灵初被动")
    engine.add_status("1:2", Status("伤害提升", "测试", max_stacks=1, params={"value": 0.25},
                                    tags=("灵初", "正面")), "测试")

    apply_effect(engine, _stronger_removal_effect(cost=66), ["1:2"],
                 {"owner": engine.units["0:1"], "team": 0}, "测试")

    assert engine.statuses.has("1:2", "灵初被动") is True            # 被动还在
    assert engine.statuses.has("1:2", "伤害提升") is False           # 但不免疫 [强化消除]
    outcome = [event["outcome"] for event in engine.log
               if event.get("type") == "状态" and event.get("name") == "强化消除"]
    assert "immune" not in outcome


# ---------------------------------------------------------------- 锁 3：[免伤] 归 0 照常扣格挡之力


def test_nullify_zero_damage_still_consumes_block_power():
    """锁 3a（A，l3f-4b-nullify-block 4/4）：1 次[免伤] + 格挡之力 228，200% 攻击扣点后余 28。

    改前若把 damage_nullified 当成「不格挡」，第 1 击就不会扣 200 点，第 2 击仍会格挡。
    """
    target = make_unit(1, 2, 0, hp=10 ** 7)
    target["panel"]["格挡率"] = 228 / 600.0                          # 开战池 = floor(格挡率×600)
    engine = duel([make_unit(0, 1, 0, hp=10 ** 7, pa=10 ** 6), target])
    assert engine.counter("1:2", "格挡之力") == 228
    engine.add_status("1:2", Status("免伤", "测试", tags=("正面",),
                                    duration={"unit": "受击", "left": 1}), "测试")

    hp_before = engine.units["1:2"].hp
    engine.strike("0:1", "1:2", 2.0, "测试", judgment={"critical": False, "block": True})
    hit = events(engine, "伤害")[-1]
    assert hit["nullified"] is True and hit["block"] is True        # 第 1 击：免伤归 0 + 照常格挡
    assert engine.units["1:2"].hp == hp_before                      # 伤害为 0
    assert engine.statuses.has("1:2", "免伤") is False               # [免伤] 被消耗
    assert engine.counter("1:2", "格挡之力") == 28                   # 228 − 200

    hp_before = engine.units["1:2"].hp
    engine.strike("0:1", "1:2", 2.0, "测试", judgment={"critical": False, "block": False})
    assert events(engine, "伤害")[-1]["block"] is False              # 28 < 200 ⇒ 不再格挡
    assert engine.units["1:2"].hp < hp_before
    assert engine.counter("1:2", "格挡之力") == 28


def test_block_power_control_series_ends_at_108_and_blocks_the_100_pct_followup():
    """锁 3b（阳性对照 ctrl-1/2 2/2 精确吻合）：P=1308 走 6 次 200% 格挡后余 108，紧接 100% 精准格挡余 8。"""
    target = make_unit(1, 2, 0, hp=10 ** 7)
    target["panel"]["格挡率"] = 1308 / 600.0
    engine = duel([make_unit(0, 1, 0, hp=10 ** 7, pa=10 ** 5), target])
    assert engine.counter("1:2", "格挡之力") == 1308

    for _ in range(6):                                             # 6 次 200% 全格挡
        engine.strike("0:1", "1:2", 2.0, "测试")
        assert events(engine, "伤害")[-1]["block"] is True
    assert engine.counter("1:2", "格挡之力") == 108
    engine.strike("0:1", "1:2", 2.0, "测试")                         # 108 < 200 ⇒ 不格挡
    assert events(engine, "伤害")[-1]["block"] is False
    assert engine.counter("1:2", "格挡之力") == 108
    engine.strike("0:1", "1:2", 1.0, "测试")                         # 100 ≤ 108 ⇒ 精准格挡
    assert events(engine, "伤害")[-1]["block"] is True
    assert engine.counter("1:2", "格挡之力") == 8


# ---------------------------------------------------------------- 锁 4：共享 1 次池跨目标即时扣尽


def _shared_immunity(engine, uids, count=1, source="7056"):
    pool = engine.new_shared_status_pool(source, "免疫", count)
    for uid in uids:
        engine.add_status(uid, Status("免疫", source, tags=("正面",),
                                      duration={"unit": "受击", "left": 1}, shared_key=pool), source)
    return pool


def test_shared_pool_is_consumed_immediately_when_the_action_switches_target():
    """锁 4a（A，l3f-4a-pool1-multiseg R1 #6，2/2）：单次出手打两个目标时，首位吃池、次位不再免疫。

    改前：共享池扣次被推迟到整次出手末尾 ⇒ remaining=1 的池同时免疫 target_a 与 target_b
    （真机是 t0 7056 isIm=1 / t1 7410 isIm=0，次位当次出手内就掉盾）。
    """
    unit_b = make_unit(1, 2, 0, hp=10 ** 7)
    unit_c = make_unit(1, 3, 1, hp=10 ** 7)
    engine = duel([make_unit(0, 1, 0, hp=10 ** 7, pa=10 ** 6), unit_b, unit_c])
    _shared_immunity(engine, ["1:2", "1:3"], count=1)
    assert engine.shared_status_pools and list(engine.shared_status_pools.values())[0][
        "remaining"] == 1

    hp_c = engine.units["1:3"].hp
    engine.execute(engine.units["0:1"], "ultimate",
                   {"id": 206802, "multiplier": 1.0}, targets=["1:2", "1:3"])
    hits = events(engine, "伤害")
    assert [hit["target"] for hit in hits] == ["1:2", "1:3"]
    assert hits[0]["immune"] is True                                # t0 吃掉共享池
    assert hits[1]["immune"] is False                               # t1 当次出手内立刻破池
    assert engine.units["1:3"].hp < hp_c                            # 次位真的掉血
    assert engine.shared_status_pools == {}                         # 池已耗尽
    assert not engine.statuses.has("1:2", "免疫") and not engine.statuses.has("1:3", "免疫")


def test_shared_pool_still_counts_once_per_target_within_segments():
    """锁 4b（沿用既有口径）：同一目标的连续多段仍合并为 1 次扣池。"""
    unit_b = make_unit(1, 2, 0, hp=10 ** 7)
    engine = duel([make_unit(0, 1, 0, hp=10 ** 7, pa=10 ** 6), unit_b])
    _shared_immunity(engine, ["1:2"], count=2)

    engine.execute(engine.units["0:1"], "ultimate",
                   {"id": 206802, "multiplier": 1.0}, targets=["1:2", "1:2", "1:2"])
    hits = events(engine, "伤害")
    assert all(hit["immune"] is True for hit in hits)               # 3 段全被同一份池挡下
    assert list(engine.shared_status_pools.values())[0]["remaining"] == 1
    assert engine.statuses.has("1:2", "免疫") is True


def test_shared_pool_pending_only_on_last_segment_event_of_the_target():
    """锁 4c：共享池消耗记录仍只回填在该目标最后一段的事件上（既有契约）。"""
    unit_b = make_unit(1, 2, 0, hp=10 ** 7)
    engine = duel([make_unit(0, 1, 0, hp=10 ** 7, pa=10 ** 6), unit_b])
    _shared_immunity(engine, ["1:2"], count=2)

    engine.execute(engine.units["0:1"], "ultimate",
                   {"id": 206802, "multiplier": 1.0}, targets=["1:2", "1:2"])
    hits = events(engine, "伤害")
    assert len(hits) == 2
    assert not hits[0].get("shared_pool")
    assert hits[1]["shared_pool"][0]["remaining"] == 1


def test_per_segment_rule_still_consumes_pool_on_every_segment():
    """锁 4d（回退口径）：hit_tick="per_segment" 仍按段扣池，跨目标不提前结算。"""
    unit_b = make_unit(1, 2, 0, hp=10 ** 7)
    unit_c = make_unit(1, 3, 1, hp=10 ** 7)
    engine = duel([make_unit(0, 1, 0, hp=10 ** 7, pa=10 ** 6), unit_b, unit_c],
                  rules={"hit_tick": "per_segment"})
    _shared_immunity(engine, ["1:2", "1:3"], count=2)

    engine.execute(engine.units["0:1"], "ultimate",
                   {"id": 206802, "multiplier": 1.0}, targets=["1:2", "1:3"])
    hits = events(engine, "伤害")
    assert [hit["immune"] for hit in hits] == [True, True]           # 2 份池按段各扣 1
    assert engine.shared_status_pools == {}


# ---------------------------------------------------------------- 锁 5：多目标尾部随机与首位保底


def test_multi_target_tail_random_keeps_first_pick_and_samples_without_replacement():
    """锁 5（A−，l2-q1-tail-6845 窗口 B N=77）：5 单位无集中时首位恒为 pick_single，
    尾部 2 位无重复、不含首位、且能在 C(4,2)=6 个组合上全部出现（等概率无放回）。"""
    units = [make_unit(0, 1, 0, hp=10 ** 7)] + [make_unit(1, 10 + i, i, hp=10 ** 6) for i in range(5)]
    engine = duel(units)
    attacker = engine.units["0:1"]
    skill = {"id": 999, "multiplier": 1.0, "count": 3}

    expected_first = pick_single(0, [("1:%d" % (10 + i), i) for i in range(5)])
    combos = set()
    for _ in range(200):
        targets = engine.pick_targets(attacker, skill, 3)
        assert len(targets) == 3
        assert targets[0] == expected_first                        # 首位恒为 pick_single
        assert len(set(targets)) == 3                              # 无重复
        assert expected_first not in targets[1:]                   # 尾部不含首位
        combos.add(tuple(sorted(targets[1:])))
    assert len(combos) == 6                                        # C(4,2) 全部可达
