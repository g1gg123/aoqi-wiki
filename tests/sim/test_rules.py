import re

import pytest

from aoqi_sim.model import InputError
from aoqi_sim.rules import DEFAULT_RULES, RULE_STATUS, merge_rules
from aoqi_sim.rules.choice import choose_skill, vigour_after
from aoqi_sim.rules.hit import hit_damage
from aoqi_sim.rules.judge import Judge
from aoqi_sim.rules.order import first_side, side_order
from aoqi_sim.rules.target import pick_single


class U(object):
    def __init__(self, uid, slot, speed=100, panel=None):
        self.uid, self.slot, self.speed, self.panel = uid, slot, speed, panel or {}


def test_merge_rules_validates():
    assert merge_rules({"order": "speed"})["order"] == "speed"
    assert merge_rules(None)["restraint"] == "mul" and merge_rules({"restraint": "off"})["restraint"] == "off"
    assert merge_rules(None) == DEFAULT_RULES and RULE_STATUS["开战生命"] == "已验证"
    with pytest.raises(InputError, match=re.escape("未知规则项")):
        merge_rules({"顺序": 1})
    with pytest.raises(InputError, match=re.escape("order")):
        merge_rules({"order": "random"})
    with pytest.raises(InputError, match=re.escape("restraint")):
        merge_rules({"restraint": "add"})
    assert merge_rules(None)["vigour_bonus"] == "mul"
    assert merge_rules({"vigour_bonus": "off"})["vigour_bonus"] == "off"


def test_core_rounding_rule_defaults_to_staged_and_rejects_unknown_values():
    assert merge_rules({})["core_rounding"] == "staged"
    assert RULE_STATUS["核心取整"].startswith("已验证")
    with pytest.raises(InputError, match="core_rounding"):
        merge_rules({"core_rounding": "middle"})


def test_rule_status_records_new_core_order_and_stacking_evidence():
    status = RULE_STATUS["核心取整"]
    assert "英雄技伤害提升 → 伤害降低 → 倍率 → 受伤降低 → 觉醒减伤 → 英雄技受伤减少 → 受伤提升 → 随机增伤 → 暴击" in status
    assert "trial-17" in status and "trial-15" in status
    assert RULE_STATUS["同源增减伤叠加"].startswith("部分验证")


def test_rule_status_records_mianshang_piecewise():
    """[免伤] 按份建模的**文本锁**（第十九轮 2026-11-10 实现；t12 勘误 2026-11-10 补）。

    来历：独立验证的 M8 变体（把 `RULE_STATUS["状态叠加"]`、`["免伤"]` 改回旧句）当时**没有任何用例变红**
    ⇒ 这两条文本没人守护（`docs/research/2026-11-10-第十九轮-独立验证.md` §6 M8、§15 第 2 条附近）。
    断言选点：旧句「引擎现状合并取长是唯一与真实不符处，待改」本身也含「按份」，所以只查「按份」抓不住回退，
    必须同时查已实现措辞与 `PIECE_WISE` 这个与实现挂钩的锚点。
    """
    stacking = RULE_STATUS["状态叠加"]
    assert "按份" in stacking                          # 真实口径：同源[免伤]两份独立、按份消耗
    assert "PIECE_WISE" in stacking                    # 已实现（不再是「待改」）
    assert "叠层" in stacking and "持续时间取长" in stacking   # 其他同名状态的通用口径仍然保留

    mianshang = RULE_STATUS["免伤"]
    assert "待改" not in mianshang                      # 旧句「引擎现状合并取长是唯一与真实不符处，待改」
    assert "每次获得各存一份" in mianshang               # 已改的表述
    assert "第十九轮已改" in mianshang


def test_rule_status_records_round20_residual_updates():
    """第二十轮（r20-mech）残差盘点与字面同步的文本锁（对齐 §14.3/§17.1/§18.2/F11）。"""
    revive = RULE_STATUS["死亡复生"]
    assert "复生份消耗" in revive
    assert "remaining" in revive
    assert "不等于 charges 合计" in revive

    block = RULE_STATUS["格挡之力"]
    assert "1916" in block
    assert "规则复算" in block
    assert "[1600,2800)" in block
    assert "界面读数仍缺" in block

    confuse = RULE_STATUS["灵力迷惑"]
    assert confuse.startswith("部分验证")
    assert "75/75" in confuse
    assert "5,181" in confuse

    mianshang = RULE_STATUS["免伤"]
    assert "（L3-叠加 Q1a，A−）" in mianshang
    assert "captain 2026-11-10 批准" in mianshang


def test_rule_status_l0_l1_sync_2026_11_16():
    """本轮 L0 六卡 + L1 五卡的 RULE_STATUS 同步锁。

    只改状态文案，不把仍有精确留档的项（强化之力每大回合恢复、[神命启示]100 点、926761）
    洗成“已验证”。文本锁同时防止后续把已闭环的 Q 退回旧的“待验证/待研究”。
    """
    assert RULE_STATUS["连携触发"].startswith("已验证")
    assert "Q4" in RULE_STATUS["连携触发"] and "2026-11-15" in RULE_STATUS["连携触发"]
    assert RULE_STATUS["连携储备"].startswith("部分验证")
    assert "264/264" in RULE_STATUS["连携储备"] and "7/7" in RULE_STATUS["连携储备"]

    dodge = RULE_STATUS["闪避灵力"]
    assert dodge.startswith("已验证")
    assert "r27" in dodge and "l1-dodge-afterhit" in dodge and "12 场" in dodge

    hit_gain = RULE_STATUS["受击回气"]
    assert hit_gain.startswith("已验证")
    assert "r27" in hit_gain and "r29" in hit_gain and "max_vigour" in hit_gain

    passive = RULE_STATUS["灵初被动气势"]
    assert passive.startswith("已验证")
    assert "Q3 已由 r29" in passive
    assert "（2026-10-21，待验证）" not in passive

    strengthen = RULE_STATUS["强化与抵抗之力"]
    assert "强化之力每大回合恢复" in strengthen       # 未被主人口径覆盖的精确留档项
    assert "未验证" in strengthen and "926761" in strengthen
    assert "88 档" in strengthen and "受击目标付款" in strengthen

    immune = RULE_STATUS["免疫之力"]
    assert "[神命启示]" in immune and "待验证" in immune

    assert "r26-l0-preempt-v3" in RULE_STATUS["抢占先机"]
    assert "r25" in RULE_STATUS["通灵收集R2强化档"]


def test_rule_status_lianxie_reserve_charge_constraint_is_a_non_exhaustive_example_list():
    """2026-11-17 t13 补账：charge 约束不能写成暗示「只有这几类」的穷尽清单。

    t3 把「储备类」当成 charge 约束的全部；t9 的 F2 实测证明 ENG-3 的 charges=None 兜底是**可达**的
    （[瞬杀] 固定 95 / regen 95 各 11 处、5 场；机制无变化，只有诊断字段与移除时点变化）。
    这里锁住三件事：① 示例清单、非穷尽；② 指向 CONSUMED_STATUS_NAMES / Engine.consume_status 的 docstring；
    ③ [瞬杀] 的实测读数与「机制无变化」结论；同时保留原有定案段（264/264、7/7）不被洗掉。
    """
    text = RULE_STATUS["连携储备"]
    # ① 示例清单、非穷尽（补账的核心改写）
    assert "示例清单" in text and "非穷尽" in text
    assert "储备类是一次性状态" not in text          # 旧写法：把「储备类」当成全部
    assert "储备类 5 名" not in text and "储备类5名" not in text
    # ② 指向权威清单（engine.py 的模块级常量 + consume_status 的 docstring）
    assert "CONSUMED_STATUS_NAMES" in text and "Engine.consume_status" in text
    assert "12 个状态名" in text
    # ③ ENG-3 兜底可达：已实测 [瞬杀]、固定/regen 各 11 处 5 场、机制无变化（对照门禁读数）
    assert "[瞬杀]" in text and "11 处、5 场" in text
    assert "兜底可达" in text and "机制无变化" in text
    assert "52858/56416" in text
    # 原有定案段仍在
    assert text.startswith("部分验证") and "264/264" in text and "7/7" in text


def test_side_order_and_first_side():
    units = [U("0:1", 4, 300), U("0:2", 0, 100), U("0:3", 2, 200)]
    assert side_order(units, "slot") == ["0:2", "0:3", "0:1"]
    assert side_order(units, "speed") == ["0:1", "0:3", "0:2"]
    assert first_side({0: 8412, 1: 7998}, "team_speed", 0) == 0
    assert first_side({0: 100, 1: 200}, "team_speed", 0) == 1
    assert first_side({0: 100, 1: 100}, "team_speed", 1) == 1
    assert first_side({0: 1, 1: 9}, "challenger", 0) == 0


def test_pick_single_prefers_same_row_front():
    # 格子 = y*3 + x；横排为 x（slot % 3），纵深为 y（slot // 3）
    enemies = [("1:a", 7), ("1:b", 4), ("1:c", 0)]
    assert pick_single(1, enemies) == "1:b"          # 攻方在横排 1：同排中纵深最浅的是 4
    assert pick_single(2, [("1:a", 7), ("1:c", 0)]) == "1:a"   # 横排 2 没人：取距离为 1 的横排 1
    assert pick_single(0, []) is None


def test_choose_skill_and_vigour():
    skills = {"normal": {"id": 1, "multiplier": 1.0}, "ultimate": {"id": 2, "multiplier": 2.0}}
    assert choose_skill(99, skills, DEFAULT_RULES) == "normal"
    assert choose_skill(100, skills, DEFAULT_RULES) == "ultimate"
    no_ult = {"normal": skills["normal"], "ultimate": {"id": None, "multiplier": None}}
    assert choose_skill(300, no_ult, DEFAULT_RULES) == "normal"
    assert vigour_after(130, "ultimate", DEFAULT_RULES) == 0
    assert vigour_after(130, "ultimate", dict(DEFAULT_RULES, ult_cost=100)) == 30
    assert vigour_after(50, "normal", DEFAULT_RULES) == 100


def test_judge_random_is_reproducible_and_injection_wins():
    a = U("0:1", 0, panel={"暴击率": 0.5, "破击率": 0.0})
    t = U("1:2", 0, panel={"防暴率": 0.0, "格挡率": 0.0})
    seq1 = [Judge(seed=7).decide(a, t)["critical"] for _ in range(1)]
    j1, j2 = Judge(seed=7), Judge(seed=7)
    assert [j1.decide(a, t)["critical"] for _ in range(20)] == [j2.decide(a, t)["critical"] for _ in range(20)]
    assert seq1 in ([True], [False])
    sure = Judge(seed=0)
    always = U("0:9", 0, panel={"暴击率": 1.96})
    assert sure.decide(always, t) == {"critical": True, "block": False, "injected": False}
    forced = Judge(seed=0, injected={("0:1", "1:2", 2): {"critical": False, "block": True}})
    forced.decide(a, t)
    assert forced.decide(a, t) == {"critical": False, "block": True, "injected": True}


def test_hit_damage_subtractive_and_approximations():
    # 旧加法括号和末尾取整由 final 模式保留：243740 × (1 + 0.25 - 0.2) = 255927。
    assert hit_damage(649534, 405794, 1.0, 0.25, 0.2, False, False,
                      merge_rules({"core_rounding": "final"})) == (255927, [])
    # final 的随机增伤仍并入倍率：floor(2 × 1.12 × 0.9 × 600 × 0.95) = 1149。
    assert hit_damage(1000, 400, 2, 0.1, 0.2, False, False,
                      merge_rules({"core_rounding": "final"}),
                      zone_factor=0.95, random_up=0.12)[0] == 1149
    value, notes = hit_damage(600, 100, 1.0, 0, 0, True, True, DEFAULT_RULES)
    assert value == int(500 * 2.0 * 0.5)
    assert notes == ["逐乘区向下取整", "格挡倍率 ×0.5（612 条样本实证）"]
    # 攻击低于防御：核心取 1，暴击在其后（精灵试用：雷 333%/666% 打 300 万防白板核心 2，末炎 400% 不暴击 1、暴击 2）
    note = "攻击不高于防御，核心取 1（精灵试用确认）"
    assert hit_damage(100, 600, 1.0, 0, 0, False, False, DEFAULT_RULES) == (
        1, [note, "逐乘区向下取整"])
    assert hit_damage(100, 600, 3.33, 0, 0, True, False, DEFAULT_RULES) == (
        2, [note, "逐乘区向下取整"])
    assert hit_damage(100, 600, 4.0, 0, 0, False, False, DEFAULT_RULES, vigour=1.3)[0] == 1


@pytest.mark.parametrize("attack,defense,multiplier,damage_up,taken_down,kwargs,expected", [
    (945640, 200000, 4, 0.4, 0, {"zone_up": 1.05}, 4384356),
    (945640, 200000, 4, 0.4, 0, {"zone_up": 1.05, "critical": True}, 8768712),
    (945640, 200000, 4, 0.4, 0, {"vigour": 1.3, "zone_up": 1.05}, 5699668),
    (1055425, 100000, 8, 0, 0,
     {"vigour": 1.3, "zone_up": 1.05, "critical": True, "crit_bonus": 1.32}, 34638330),
    (523208, 100000, 2, 0, 0.3, {}, 592491),
    (582307, 100000, 2, 0, 0.2, {"zone_down": 0.95}, 733106),
    (582307, 100000, 2, 0, 0.2, {"zone_down": 0.95, "block": True}, 366553),
])
def test_hit_damage_staged_trial_samples(attack, defense, multiplier, damage_up, taken_down, kwargs, expected):
    kwargs = dict(kwargs)
    critical = kwargs.pop("critical", False)
    block = kwargs.pop("block", False)
    value, notes = hit_damage(attack, defense, multiplier, damage_up, taken_down,
                              critical, block, merge_rules({}), **kwargs)

    assert value == expected
    assert "逐乘区向下取整" in notes


@pytest.mark.parametrize("attack,defense,damage_up,zone_up,multiplier,critical,crit_bonus,vigour,taken_down,taken_up,expected", [
    (939852, 100000, 0.4, 1.05, 3, True, 0, 1.0, 0, 0.8, 13333474),
    (939852, 100000, 0.4, 1.05, 3, True, 0, 1.0, 0, 1.5, 18518714),
    (939852, 100000, 0.4, 1.05, 3, True, 0, 1.3, 0, 0.8, 17333514),
    (939852, 415736, 0.4, 1.05, 3, False, 0, 1.3, 0.3, 0.8, 3785983),
])
def test_hit_damage_staged_taken_up_trial_14(attack, defense, damage_up, zone_up, multiplier,
                                              critical, crit_bonus, vigour, taken_down, taken_up, expected):
    value, notes = hit_damage(
        attack, defense, multiplier, damage_up, taken_down, critical, False, merge_rules({}),
        zone_up=zone_up, crit_bonus=crit_bonus, vigour=vigour, damage_taken_up=taken_up,
    )

    assert value == expected
    assert "逐乘区向下取整" in notes


def test_hit_damage_final_taken_up_matches_old_negative_taken_down_semantics():
    rules = merge_rules({"core_rounding": "final"})
    with_taken_up, _ = hit_damage(939852, 100000, 3, 0.4, 0.3, True, False, rules,
                                  zone_factor=1.05, damage_taken_up=0.8)
    old_merged, _ = hit_damage(939852, 100000, 3, 0.4, -0.5, True, False, rules,
                               zone_factor=1.05)

    assert with_taken_up == old_merged


@pytest.mark.parametrize("attack,defense,damage_up,zone_up,multiplier,hero_down,vigour,damage_down,critical,expected", [
    (945640, 150000, 0.4, 1.05, 4, 0.2, 1.3, 0, True, 9730988),
    (945640, 150000, 0.4, 1.05, 4, 0.2, 1.0, 0.3, False, 2619881),
    (945640, 150000, 0.4, 1.05, 4, 0.2, 1.0, 0.6, False, 1497075),
    (974339, 150000, 0.0, 1.05, 4, 0.2, 1.3, 0, True, 7201420),
    (974339, 150000, 0.0, 1.05, 4, 0.2, 1.0, 0.3, True, 3877682),
    (974339, 150000, 0.0, 1.05, 4, 0.2, 1.0, 0.6, True, 2215820),
])
def test_hit_damage_staged_trial_15_damage_down_and_hero_down_order(
        attack, defense, damage_up, zone_up, multiplier, hero_down, vigour, damage_down, critical, expected):
    value, notes = hit_damage(
        attack, defense, multiplier, damage_up, 0, critical, False, merge_rules({}),
        zone_up=zone_up, hero_down=hero_down, vigour=vigour, damage_down=damage_down,
    )

    assert value == expected
    assert "逐乘区向下取整" in notes


def test_hit_damage_final_damage_down_matches_old_negative_damage_up_semantics():
    rules = merge_rules({"core_rounding": "final"})
    with_damage_down, _ = hit_damage(945640, 150000, 4, 0.4, 0.2, True, False, rules,
                                     zone_factor=1.05, damage_down=0.3, hero_down=0.2)
    old_merged, _ = hit_damage(945640, 150000, 4, 0.1, 0.2, True, False, rules,
                               zone_factor=1.05, hero_down=0.2)

    assert with_damage_down == old_merged


def test_hit_damage_staged_random_up_is_a_separate_multiplier_step():
    value, notes = hit_damage(1000, 0, 2, 0.4, 0, False, False, merge_rules({}),
                              zone_up=1.05, random_up=0.1, hero_up=0.1)

    # 1000 × 1.4 → 1400 × 1.05 → 1470 × 英雄技 1.1 → 1617 × 倍率 2 → 3234 × 随机增伤 1.1 = 3557.4 → 3557。
    assert value == 3557
    assert "随机增伤 ×1.1000" in notes


def test_hit_damage_staged_hero_up_after_awakening_before_multiplier():
    # 精灵试用 trial-16：玄皇（攻 945640 + 英雄技 50000，[伤害提升·40%]、觉醒增伤）带哆啦英雄技（伤害提升 25%）打 10 万防白板
    rules = merge_rules({})
    assert hit_damage(995640, 100000, 4, 0.4, 0, False, False, rules, zone_up=1.05, hero_up=0.25)[0] == 6582948
    assert hit_damage(995640, 100000, 4, 0.4, 0, True, False, rules, zone_up=1.05, hero_up=0.25)[0] == 13165896
    assert hit_damage(995640, 100000, 4, 0.4, 0, False, False, rules, zone_up=1.05, hero_up=0.25,
                      vigour=1.3)[0] == 8557832
    # 坎德尔 200%：130 气势那击 2775326
    assert hit_damage(953947, 100000, 2, 0, 0, False, False, rules, hero_up=0.25, vigour=1.3)[0] == 2775326


def test_hit_damage_applies_restraint_first():
    value, notes = hit_damage(601, 100, 1.0, 0.001, 0, False, False, DEFAULT_RULES, restraint=1.5)
    # 克制是第一步：501 × 1.5 = 751.5 → 751，再 × 1.001 = 751.75 → 751。
    assert value == 751
    assert notes == ["逐乘区向下取整", "属性克制 ×1.5"]


def test_hit_damage_applies_restraint_before_vigour():
    value, notes = hit_damage(1103, 100, 1.0, 0, 0, False, False, DEFAULT_RULES,
                              restraint=1.5, vigour=1.3)
    # 1003 × 1.5 = 1504.5 → 1504，× 1.3 = 1955.2 → 1955；先乘气势会得到 1303 × 1.5 = 1954.5 → 1954。
    assert value == 1955
    assert notes == ["逐乘区向下取整", "属性克制 ×1.5", "超杀气势加成 ×1.3"]


@pytest.mark.parametrize("key,value", [
    ("crit_factor", "2"),
    ("normal_gain", "50"),
    ("ult_threshold", None),
    ("ult_cost", True),
    ("ult_cost", -50),
    ("block_factor", -0.5),
    ("crit_factor", True),
    ("normal_gain", float("nan")),
])
def test_merge_rules_rejects_bad_numbers(key, value):
    with pytest.raises(InputError, match=re.escape("scene.rules.%s" % key)):
        merge_rules({key: value})


def test_merge_rules_keeps_valid_numbers_and_ult_cost_text_error():
    out = merge_rules({"ult_cost": 0, "crit_factor": 2, "block_factor": 0.25, "normal_gain": 0, "ult_threshold": 80})
    assert out["ult_cost"] == 0 and out["crit_factor"] == 2 and out["ult_threshold"] == 80
    with pytest.raises(InputError, match=re.escape("规则 ult_cost 应为 all 或数值")):
        merge_rules({"ult_cost": "half"})


from types import SimpleNamespace

from aoqi_sim.rules.order import TurnQueue, queue_members


def unit(team, uid, slot, speed=100, alive=True, relation=None):
    return SimpleNamespace(team=team, uid=uid, slot=slot, speed=speed, alive=alive,
                           spec={"relation": relation})


def test_queue_members_skip_dead_and_shenshi():
    units = [unit(0, "a", 0), unit(0, "b", 0, relation={"kind": "神使", "owner": "a"}),
             unit(0, "c", 1, alive=False), unit(0, "d", 2, relation={"kind": "契约", "owner": "a"})]
    assert [u.uid for u in queue_members(units)] == ["a", "d"]


def test_turn_queue_alternates_and_continues_when_one_side_is_empty():
    q = TurnQueue()
    q.start_round([unit(0, "a", 3), unit(0, "b", 0), unit(1, "x", 0)], "slot", 0)
    assert q.snapshot() == {0: ["b", "a"], 1: ["x"]}
    assert q.take_turn() == (0, "b")
    assert q.take_turn() == (1, "x")
    assert q.next_side() == 0
    assert q.take_turn() == (0, "a")
    assert q.take_turn() == (None, None)
    assert q.turns == {0: 2, 1: 1}


def test_turn_queue_first_side_and_turns_accumulate_across_rounds():
    q = TurnQueue()
    units = [unit(0, "a", 0), unit(1, "x", 0)]
    q.start_round(units, "slot", 1)
    assert q.take_turn() == (1, "x")
    assert q.take_turn() == (0, "a")
    q.start_round(units, "slot", 1)
    assert q.take_turn() == (1, "x")
    assert q.turns == {0: 1, 1: 2}


def test_turn_queue_remove_and_restore():
    q = TurnQueue()
    q.start_round([unit(0, "a", 0), unit(0, "b", 1), unit(1, "x", 0)], "slot", 0)
    q.remove("a")
    assert q.snapshot()[0] == ["b"]
    q.restore({0: [], 1: ["x", "x"]}, 1)
    assert q.last_side == 1 and q.next_side() == 1
    assert q.snapshot() == {0: [], 1: ["x", "x"]}


class _QU(object):
    def __init__(self, uid, team, slot):
        self.uid, self.team, self.slot, self.speed = uid, team, slot, 0


def _queue_with(a, b, first=0):
    from aoqi_sim.rules.order import TurnQueue
    q = TurnQueue()
    units = [_QU(u, 0, i) for i, u in enumerate(a)] + [_QU(u, 1, i) for i, u in enumerate(b)]
    q.start_round(units, "slot", first)
    return q


def test_queue_append_and_push_front():
    q = _queue_with(["a1", "a2"], ["b1"])
    q.append(1, "b1")
    q.push_front(0, "a2")
    assert q.snapshot() == {0: ["a2", "a1", "a2"], 1: ["b1", "b1"]}


def test_queue_grant_now_takes_priority_and_marks_extra():
    q = _queue_with(["a1", "a2"], ["b1", "b2"])
    assert q.take_turn() == (0, "a1") and q.extra is False
    q.grant_now(0, "a1")
    assert q.next_side() == 0
    assert q.take_turn() == (0, "a1") and q.extra is True and q.turns[0] == 2
    assert q.take_turn() == (1, "b1") and q.extra is False


def _immediate_pairs(q):
    """immediate 是 (阵营, uid, advance) 三元组（[抢占先机] 用 advance=False）；这里只投影前两位。"""
    return [(side, uid) for side, uid, _advance in q.immediate]


def test_queue_immediate_cleared_by_start_round_and_remove():
    q = _queue_with(["a1"], ["b1"])
    q.grant_now(1, "b1")
    q.remove("b1")
    assert q.immediate == []
    q.grant_now(0, "a1")
    q.start_round([_QU("a1", 0, 0), _QU("b1", 1, 0)], "slot", 0)
    assert q.immediate == []


def test_queue_restore_keeps_immediate():
    q = _queue_with(["a1"], ["b1"])
    q.grant_now(0, "a1")
    q.restore({0: [], 1: ["b1"]}, 1)
    assert _immediate_pairs(q) == [(0, "a1")]


def test_queue_empty_take_turn_resets_extra():
    q = _queue_with([], [])
    q.extra = True
    assert q.take_turn() == (None, None) and q.extra is False


def test_combo_trigger_rule_choices():
    assert merge_rules({})["combo_trigger"] == "ally"
    assert merge_rules({"combo_trigger": "ally"})["combo_trigger"] == "ally"
    with pytest.raises(InputError):
        merge_rules({"combo_trigger": "x"})


def test_hit_damage_staged_order_trial17():
    rules = merge_rules({})
    # K1：玄皇（攻 995640）+ 我方哆啦英雄技 25%，打敌方英雄技加成后防御 20 万的白板，敌方哆啦挂[伤害降低]，
    # 敌方英雄技受伤减少 0.2。英雄技伤害提升在[伤害降低]之前。
    assert hit_damage(995640, 200000, 4, 0.4, 0, False, False, rules, zone_up=1.05, hero_up=0.25,
                      damage_down=0.3, hero_down=0.2)[0] == 3988048 - 713200
    assert hit_damage(995640, 200000, 4, 0.4, 0, True, False, rules, zone_up=1.05, hero_up=0.25,
                      damage_down=0.6, hero_down=0.2)[0] == 4455880 - 713200
    # K2：白骑士 300%，[伤害降低·30%]、[受伤提升]叠满 150%、英雄技受伤减少 0.2，暴击：英雄技受伤减少在[受伤提升]之前
    assert hit_damage(939852, 200000, 3, 0.4, 0, True, False, rules, zone_up=1.05, damage_down=0.3,
                      damage_taken_up=1.5, hero_down=0.2)[0] == 9578170 - 442500


def test_rule_status_wave14_sync_2026_12_04():
    """Wave 14 落账锁（2026-12-04）：全库唯一 待研究 项闭环 + 9 条状态同步的关键字。

    只锁文本，不锁战斗行为：任何对 RULE_STATUS 的改写若丢掉下列结论关键字即变红。
    """
    # ① 全字典不再有 待研究 开头的条目（技能选择与气势 已升 A）
    assert not any(str(v).startswith("待研究") for v in RULE_STATUS.values())

    # ② 技能选择与气势：升级为已验证 A，保留三项定量锚点
    pick = RULE_STATUS["技能选择与气势"]
    assert pick.startswith("已验证（A")
    assert "51,625" in pick and "68/68" in pick

    # ③ 恒灭之境：挂层升 A（减魂仍待验证），保留 16/16 与状态号锚点
    heng = RULE_STATUS["恒灭之境"]
    assert heng.startswith("部分验证（挂层机制已验证 A")
    assert "16/16" in heng and "220458" in heng

    # ④ 变身状态：7397 圣盾形态 0.2% 系 大回合 left:1 到期所致，非 Bug
    morph = RULE_STATUS["变身状态（owner.morphed）"]
    assert "7397" in morph and "大回合 left:1" in morph

    # ⑤ 龙尊觉醒：全库 0 支 >=3 位 + 校准集双侧 2 位的定量结论
    dragon = RULE_STATUS["龙尊觉醒"]
    assert "0 支" in dragon and "{2: 32}" in dragon
