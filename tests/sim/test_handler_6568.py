"""处理器 race6568（黑手裁决·龙炎）的单元测试，全部用合成数据。"""
from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def _battle():
    longyan = make_unit(1, 9, 0, race_id=6568, handlers=["handler:6568"], hp=2000)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), longyan]), {})
    eng.halt_on_end = False                        # 逐个核对效果时不让战斗提前结束
    eng.begin()
    return eng, eng.units["1:9"]


def test_legend_grants_shield_at_start():
    eng, longyan = _battle()
    assert longyan.shield == 2000                  # 自身 100% 基础生命值上限
    assert not eng.statuses.has("1:9", "瞬杀")      # [瞬杀]在出手前才获得


def test_normal_attack_gets_no_first_strike():
    eng, longyan = _battle()
    eng.begin_round(1)
    enemy = eng.units["0:1"]
    before = enemy.hp
    eng.execute(longyan, "normal", longyan.spec["skills"]["normal"])
    assert before - enemy.hp == 500                # 合成普攻 100% × (600 − 100)，普攻没有[瞬杀]
    assert eng.counter("1:9", "瞬杀补充") == 0


def test_ultimate_uses_first_strike_and_resets_it():
    eng, longyan = _battle()
    eng.begin_round(1)
    enemy = eng.units["0:1"]
    before = enemy.hp
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert before - enemy.hp == 1000 + 3999999     # 200% 攻击伤害 + 瞬杀固伤
    assert not eng.statuses.has("1:9", "瞬杀")      # 攻击后消耗
    assert eng.counter("1:9", "瞬杀补充") == 1


def test_ultimate_gives_shield_and_focus_up_to_three_times():
    eng, longyan = _battle()
    eng.begin_round(1)
    longyan.hp = 1900                              # 第一次时高于 50%，效果才会生效
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert longyan.shield == 4000
    assert eng.statuses.has("1:9", "集中·全体")
    longyan.shield -= 1000
    longyan.hp = 1200
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert longyan.shield == 5000
    longyan.shield -= 1000
    longyan.hp = 1100
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert longyan.shield == 6000
    assert eng.counter("1:9", "超杀灵盾") == 3
    longyan.shield -= 1000
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert longyan.shield == 5000                  # 第 4 次不再获得


def test_focus_removed_when_hp_below_half():
    eng, longyan = _battle()
    eng.begin_round(1)
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert eng.statuses.has("1:9", "集中·全体")
    longyan.hp = 999                               # 低于生命值上限的 50%
    eng.execute(longyan, "normal", longyan.spec["skills"]["normal"])
    assert not eng.statuses.has("1:9", "集中·全体")


def test_normal_attack_does_not_give_shield_or_focus():
    eng, longyan = _battle()
    eng.begin_round(1)
    shield = longyan.shield
    eng.execute(longyan, "normal", longyan.spec["skills"]["normal"])
    assert longyan.shield == shield
    assert not eng.statuses.has("1:9", "集中·全体")


def test_other_units_do_not_trigger_my_ultimate():
    eng, longyan = _battle()
    eng.begin_round(1)
    longyan.hp = 1900
    other = eng.units["0:1"]
    eng.execute(other, "normal", other.spec["skills"]["normal"])
    assert not eng.statuses.has("1:9", "集中·全体")
    assert eng.counter("1:9", "超杀灵盾") == 0


def test_legend_creates_strength_trial_with_full_damage_counter():
    eng, longyan = _battle()
    trial = eng.statuses.get("1:9", "力量试炼")
    assert trial.params["threshold"] == 1000
    assert eng.counter("1:9", "力量试炼承伤") == 0
    eng.strike("0:1", "1:9", 1.0, "测试", applied_value=4000)
    # 2026-11-23（F18）：口径从「实际伤害 ÷ 1000」改成**单段倍率百分数**（1.0 倍率 = 100），
    # 与官方「1000% 倍率」以及 e2e 的 999%/1000% 判别一致；求和值另记在「力量试炼累计」只作诊断。
    assert eng.counter("1:9", "力量试炼承伤") == 100


def test_start_records_no_unsupported():
    """2026-11-23（F18）：[力量试炼]的达成结算与按极限战斗力选目标已实现，开战不再记未支持。"""
    eng, _ = _battle()
    assert eng.unsupported_list == []


def test_full_run_smoke():
    longyan = make_unit(1, 9, 0, race_id=6568, handlers=["handler:6568"], hp=10 ** 6)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), longyan]), {})
    res = eng.run()
    assert res["rounds"] >= 1 and res["winner"] in (0, 1)


def _play_two_rounds(our_speed, their_speed):
    """打一场最小对局并跑完 2 个大回合，返回 (引擎, 持有者, 每轮结束时的状态快照)。"""
    longyan = make_unit(1, 9, 0, race_id=6568, handlers=["handler:6568"], hp=10 ** 6,
                        speed=our_speed)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 8, speed=their_speed), longyan]), {})
    eng.halt_on_end = False
    eng.begin()
    holder = eng.units["1:9"]
    holder.hp = holder.max_hp // 3
    eng.strike("0:1", "1:9", 10.0, "测试", applied_value=10 ** 5)     # 1000% 倍率，够阈值
    snapshots = []
    for number in (1, 2):
        eng._play_round(number)
        snapshots.append((eng.team_turns[0], eng.team_turns[1],
                          eng.statuses.has("1:9", "力量试炼"),
                          eng.statuses.has("1:9", "力量之王"),
                          holder.hp, holder.max_hp))
    return eng, holder, snapshots


def test_trial_settles_when_own_full_turn_ends_first():
    """2026-11-23（t23 / 复审 R1）：**己阵完整回合先结束**时第 2 个敌阵完整回合仍要结算。

    这正是 e2e 抓不到的几何：状态若按「完整回合」（= 持有者自己的完整回合）计时，会在这个顺序下
    于第 2 个敌阵回合结束前到期，handler 被 has_status 挡住 ⇒ 真实对局永不结算。计时必须用
    「对方完整回合」（= 敌阵完整回合），与计数口径一致。
    """
    eng, holder, snap = _play_two_rounds(our_speed=10 ** 6, their_speed=1)
    assert eng.first_team == 1, eng.first_team              # 己阵先手：己阵完整回合先结束
    first, second = snap
    assert first[2] is True and first[3] is False, first     # 第 1 个大回合后还没结算
    assert second[2] is False and second[3] is True, second  # 第 2 个敌阵回合结束 → 结算
    assert second[4] == second[5], second                    # 恢复 100% 基础生命值上限


def test_trial_settles_when_enemy_full_turn_ends_first():
    """反向顺序（敌阵先手）同样要结算：结算不能依赖行动顺序。"""
    eng, holder, snap = _play_two_rounds(our_speed=1, their_speed=10 ** 6)
    assert eng.first_team == 0, eng.first_team
    first, second = snap
    assert first[2] is True and first[3] is False, first
    assert second[2] is False and second[4] == second[5], second
