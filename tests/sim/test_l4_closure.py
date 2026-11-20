"""L4 42 场真机实证落地的防回归锁（2026-11-20）。"""

import math

import pytest

from aoqi_sim.effects import apply_effect
from aoqi_sim.engine import Engine
from aoqi_sim.mods import ZONE_MOD_KEYS, status_mods, status_zone_mods, zone_of
from aoqi_sim.plugins import load_plugin
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

WHITEBOARD = 166645          # 精灵试用白板精英：图鉴 job "32" → 魔法，保底核心 5,181/5,182


def duel(units, rules=None, plugins=None):
    engine = Engine(make_input(units, rules=rules or {}), plugins or {})
    engine.begin()
    return engine


def destroy_event(engine):
    return [item for item in engine.log if item.get("damage_type") == "毁灭"][-1]


# ---------------------------------------------------------------- 1. 敌方定值毁灭 × 最终减伤


def test_fixed_destroy_takes_final_down_from_enemy():
    """L4-01a/b（A）：敌方施加的定值毁灭吃受击方最终减伤。

    实证 `44537652908` / `44537685579` 的 207210 打 7573（18% 神圣守护）逐场
    `tn.ab_hps = -1_-820000_1`；`44537715135` / `44537739971` 打白板严格 `-1,000,000`。
    """
    plain = duel([make_unit(0, 1, 0, hp=10 ** 9), make_unit(1, 2, 0, hp=10 ** 9)])
    plain.destroy("0:1", "1:2", 1000000, "L4-01b")
    assert destroy_event(plain)["value"] == 1000000

    guarded = duel([make_unit(0, 1, 0, hp=10 ** 9), make_unit(1, 2, 0, hp=10 ** 9)])
    guarded.add_final_down("1:2", 0.18, "神圣守护")
    guarded.destroy("0:1", "1:2", 1000000, "L4-01a")
    event = destroy_event(guarded)
    assert event["value"] == 820000                       # 1,000,000 − floor(×0.18)
    assert "最终减伤 18%" in event["notes"]
    assert guarded.units["1:2"].hp == 10 ** 9 - 820000


# ---------------------------------------------------------------- 2. 自伤毁灭 × 自身最终减伤


@pytest.mark.parametrize("rate", [0.10, 0.18])
def test_self_destroy_skips_own_final_down(rate):
    """L4-01c/d（A）：自伤定值毁灭（actor_uid == target_uid）不吃自身最终减伤。

    实证 6195 超杀 206195 自伤 30 万，在自身带 10%/18% 最终减伤的 4/4 场 16/16 段全部
    `ab_shps = -1_-300000_*`；白板打它掉盾 4,663 = 5,181 − floor(5,181×0.10) 确证减伤存在。
    """
    engine = duel([make_unit(0, 1, 0, hp=10 ** 9), make_unit(1, 2, 0, hp=10 ** 9)])
    engine.add_final_down("0:1", rate, "自身最终减伤")
    engine.add_shield("0:1", 10 ** 9, "测试灵盾")
    engine.destroy("0:1", "0:1", 300000, "L4-01c/d")
    event = destroy_event(engine)
    assert event["value"] == 300000
    assert "最终减伤" not in "".join(event["notes"])
    assert engine.units["0:1"].shield == 10 ** 9 - 300000
    assert engine.units["0:1"].hp == 10 ** 9

    # 同一个最终减伤对敌方施加的毁灭照常生效（对照组，防「一律跳过」的假修复）
    engine.destroy("1:2", "0:1", 300000, "对照")
    expected_enemy = 300000 - math.floor(300000 * rate)
    assert destroy_event(engine)["value"] == expected_enemy


# ---------------------------------------------------------------- 3. 全伤提升 + 破击加伤 整体吃最终减伤


def test_whole_up_and_break_take_final_down_in_destroy_rate():
    """L4-03a/b/c（A）：`[全伤提升]`与破击加伤在最终减伤之前相加，整体吃最终减伤。

    6919 200% 毁灭打白板 = 2,448,290（8/8 击恒定）；+7607 的 `[全伤提升·3000]`（+600,000）
    = 3,048,290；打带 18% 神圣守护的 7573 = 2,499,598 = 3,048,290 − floor(×0.18)。
    """
    attacker = make_unit(0, 1, 0, hp=10 ** 9, pa=1224145, ma=100, pd=0, md=0, race_id=6919)
    attacker["panel"]["破击率"] = 0.0
    target = make_unit(1, 2, 0, hp=10 ** 9, pd=0, md=0)
    engine = duel([attacker, target], rules={"restraint": "off"})

    engine.destroy_rate("0:1", "1:2", 2.0, "L4-03a")
    assert destroy_event(engine)["value"] == 2448290

    engine.add_status("0:1", Status("全伤提升", "L4-03b", params={"value": 3000}), "测试")
    engine.destroy_rate("0:1", "1:2", 2.0, "L4-03b")
    assert destroy_event(engine)["value"] == 2448290 + 600000 == 3048290

    engine.add_final_down("1:2", 0.18, "神圣守护")
    engine.destroy_rate("0:1", "1:2", 2.0, "L4-03c")
    assert destroy_event(engine)["value"] == 3048290 - math.floor(3048290 * 0.18) == 2499598


# ---------------------------------------------------------------- 4. 强化受伤降低先于最终减伤（1 点分叉）


def test_enhanced_destroy_reduction_before_final_down_1pt_fork():
    """L4-04a/b（A）：先 `[强化受伤降低]` 60%，再最终减伤 18% ⇒ 741,125（交换顺序 741,124）。

    实证 7156 的 200% 毁灭无减伤基线 2,259,526 打 6764+书灵 7346（`44538195277` 等 4 场）
    12/12 击逐位 `ab_shps = -1_-741125_3`。
    """
    attacker = make_unit(0, 1, 0, hp=10 ** 9, pa=2259526, ma=100, pd=0, md=0, race_id=7156)
    attacker["panel"]["破击率"] = 0.0
    target = make_unit(1, 2, 0, hp=10 ** 9, pa=6465661, ma=100)
    engine = duel([attacker, target], rules={"restraint": "off"})
    engine.add_status("1:2", Status("强化受伤降低", "书灵 7346", tags=("灵初", "正面")), "测试")
    engine.add_status("1:2", Status("受伤降低", "测试", params={"value": 0.60}), "测试")
    engine.add_final_down("1:2", 0.18, "神圣守护")

    engine.destroy_rate("0:1", "1:2", 1.0, "L4-04a/b")
    event = destroy_event(engine)
    assert event["value"] == 741125
    assert event["notes"] == [
        "毁灭伤害 1.0 × 双攻最大值 + 破击加伤 0",
        "强化受伤降低：毁灭伤害降低60%",
        "最终减伤 18%",
    ]
    # 交换顺序会差 1 点（先最终减伤再强化受伤降低 = 741,124）——锁住顺序，不只是锁结果量级
    swapped = math.floor((2259526 - math.floor(2259526 * 0.18)) * 0.40)
    assert swapped == 741124 and swapped != event["value"]


# ---------------------------------------------------------------- 5. 免伤 / 免疫 / 灵盾


def test_destroy_bypasses_nullify_and_immune_and_hits_shield_first():
    """H-15/H-16/H-19（A）：免伤与免疫不挡毁灭；毁灭先扣灵盾、血量 0 变动。

    L4-05a `44538304497`/`44538333825`（[免伤]）：`att_hps=0` 而同条 `ab_hps=-1_-2259526_2`；
    L4-05b `44538361046`/`44538384783`（[免疫]）：`isIm=True` 而同条毁灭全额；
    L4-05c `44538408469`/`44538438674`（3,536,948 灵盾 + 18%）：`ab_shps=-1_-1852812_2`、
    `ab_hps=-1_0_1`、生命 3,536,948.0 0 变动。
    """
    for status_name in ("免伤", "免疫"):
        attacker = make_unit(0, 1, 0, hp=10 ** 9, pa=2259526, ma=100, pd=0, md=0, race_id=7156)
        attacker["panel"]["破击率"] = 0.0
        target = make_unit(1, 2, 0, hp=10 ** 9, pd=0, md=0)
        engine = duel([attacker, target], rules={"restraint": "off"})
        engine.add_status("1:2", Status(status_name, "L4-05a/b", tags=("正面",),
                                        duration={"unit": "受击", "left": 1}), "测试")
        before = engine.units["1:2"].hp
        assert engine.strike("0:1", "1:2", 2.0, "L4-05a/b") == 0
        assert engine.units["1:2"].hp == before               # 直接伤害归 0
        engine.destroy("0:1", "1:2", 2259526, "L4-05a/b")
        assert destroy_event(engine)["value"] == 2259526      # 毁灭全额结算
        assert engine.units["1:2"].hp == before - 2259526

    shielded = duel([make_unit(0, 1, 0, hp=10 ** 9, pa=2259526, ma=100, pd=0, md=0, race_id=7156),
                     make_unit(1, 2, 0, hp=10 ** 9, pd=0, md=0)], rules={"restraint": "off"})
    shielded.add_shield("1:2", 3536948, "7410 灵盾")
    shielded.add_final_down("1:2", 0.18, "神圣守护")
    shielded.destroy("0:1", "1:2", 2259526, "L4-05c")
    event = destroy_event(shielded)
    assert event["value"] == 1852812 == 2259526 - math.floor(2259526 * 0.18)
    assert event["shield_damage"] == 1852812 and event["hp_damage"] == 0
    assert shielded.units["1:2"].hp == 10 ** 9
    assert shielded.units["1:2"].shield == 3536948 - 1852812


# ---------------------------------------------------------------- 6. 纯毁灭不触发受击回气


def test_pure_destroy_does_not_grant_hit_vigour():
    """H-21：纯毁灭不触发受击 +50 气势（80 条纯毁灭样本 76 条 Δ0）；直接命中照常 +50。"""
    attacker = make_unit(0, 1, 0, hp=10 ** 9, pa=2259526, ma=100, pd=0, md=0, race_id=7156)
    attacker["panel"]["破击率"] = 0.0
    target = make_unit(1, 2, 0, hp=10 ** 9, pd=0, md=0, start_vigour=50)
    engine = duel([attacker, target], rules={"restraint": "off"})
    before = engine.units["1:2"].vigour
    engine.destroy("0:1", "1:2", 2259526, "毁灭")
    assert engine.units["1:2"].vigour == before               # 纯毁灭不加气势

    engine.strike("0:1", "1:2", 1.0, "直接伤害")
    assert engine.units["1:2"].vigour == before + 50          # 对照：直接命中照常 +50


# ---------------------------------------------------------------- 7. destroy_by_race 阵营选择


def test_destroy_by_race_team_selection_both_sides():
    """U30：`destroy_by_race` 按 `faction` 相对**目标**的阵营取来源，左右阵都不反转。"""
    for faction, expected in (("敌阵", "0:1"), ("己阵", "1:2")):
        engine = duel([make_unit(0, 1, 0, hp=10 ** 9, pa=1000000, ma=100, pd=0, md=0, race_id=7210),
                       make_unit(1, 2, 1, hp=10 ** 9, pa=1000000, ma=100, pd=0, md=0, race_id=7210),
                       make_unit(1, 3, 2, hp=10 ** 9, pd=0, md=0)],
                      rules={"restraint": "off"})
        engine.destroy_by_race([7210], "1:3", rate=1.0, source="U30", faction=faction)
        assert destroy_event(engine)["actor"] == expected

    mirrored = duel([make_unit(0, 1, 0, hp=10 ** 9, pa=1000000, ma=100, pd=0, md=0, race_id=7210),
                     make_unit(1, 2, 1, hp=10 ** 9, pa=1000000, ma=100, pd=0, md=0, race_id=7210),
                     make_unit(0, 3, 2, hp=10 ** 9, pd=0, md=0)], rules={"restraint": "off"})
    mirrored.destroy_by_race([7210], "0:3", rate=1.0, source="U30", faction="敌阵")
    assert destroy_event(mirrored)["actor"] == "1:2"
    mirrored.destroy_by_race([7210], "0:3", rate=1.0, source="U30", faction="己阵")
    assert destroy_event(mirrored)["actor"] == "0:1"


# ---------------------------------------------------------------- 8. split_total 排除阵亡目标且快照分母


def test_split_total_destroy_excludes_dead_targets():
    """U-split：`split_total` 分摊分母排除已阵亡目标，且在整批结算前一次性快照存活数。"""
    plugin = load_plugin({
        "id": "测试分摊毁灭", "name": "测试分摊毁灭", "status": "待验证",
        "triggers": [{"when": "出手后", "target": "敌阵全体",
                      "do": [{"effect": "毁灭伤害", "rate": 4.0, "split_total": True}]}]})

    # 场景 A：3 目标中 1 已死 + 2 存活 → 按 2 存活平分（各 2.0），且首位被打死时次位仍按 2.0（不是 4.0）
    owner = make_unit(0, 1, 0, hp=10 ** 9, pa=1000000, ma=100, pd=0, md=0,
                      plugins=[{"id": "测试分摊毁灭", "plugin": plugin}])
    dead = make_unit(1, 2, 0, hp=10 ** 9)
    fragile = make_unit(1, 3, 1, hp=1000000)                  # 会被首位 2.0 毁灭击杀
    tank = make_unit(1, 4, 2, hp=10 ** 9)
    engine = Engine(make_input([owner, dead, fragile, tank], max_rounds=1), {"测试分摊毁灭": plugin})
    engine.begin()
    engine.units["1:2"].hp = 0
    engine.units["1:2"].alive = False
    engine.fire("出手后", actor=engine.units["0:1"], target=engine.units["1:3"])
    events = [item for item in engine.log if item.get("damage_type") == "毁灭"]
    assert [item["target"] for item in events] == ["1:3", "1:4"]
    assert [item["value"] for item in events] == [2000000, 2000000]

    # 场景 B：直接调用 apply_effect 传入含已阵亡目标的 targets（模拟「出手目标」在主攻击阶段先死）
    # 分母仍快照 2 位存活目标（1:3、1:4），且 1:3 在循环内被击杀后 1:4 仍按 2.0 结算（非 4.0）
    owner2 = make_unit(0, 1, 0, hp=10 ** 9, pa=1000000, ma=100, pd=0, md=0)
    dead2 = make_unit(1, 2, 0, hp=10 ** 9)
    fragile2 = make_unit(1, 3, 1, hp=1000000)
    tank2 = make_unit(1, 4, 2, hp=10 ** 9)
    engine2 = duel([owner2, dead2, fragile2, tank2], rules={"restraint": "off"})
    engine2.units["1:2"].hp = 0
    engine2.units["1:2"].alive = False
    apply_effect(engine2, {"effect": "毁灭伤害", "rate": 4.0, "split_total": True},
                 ["1:2", "1:3", "1:4"], {"owner": engine2.units["0:1"], "team": 0}, "直接分摊测试")
    events2 = [item for item in engine2.log if item.get("damage_type") == "毁灭"]
    assert [item["target"] for item in events2] == ["1:3", "1:4"]
    assert [item["value"] for item in events2] == [2000000, 2000000]


# ---------------------------------------------------------------- 8b. ZONE_MOD_KEYS 护栏（G1）


def test_zone_mod_keys_guardrail_prevents_silent_drop():
    """G1：只有 ZONE_MOD_KEYS（伤害提升/受伤减少）进独立乘区；其余修正项即使带 params.zone 也留普通修正。"""
    assert ZONE_MOD_KEYS == ("伤害提升", "受伤减少")
    up = Status("伤害提升", "测试", params={"value": 0.30, "zone": "技能增伤"})
    down = Status("受伤降低", "测试", params={"value": 0.25, "zone": "觉醒减伤"})
    crit_up = Status("暴击率提升", "测试", params={"value": 0.50, "zone": "技能增伤"})
    anti_crit = Status("防暴率降低", "测试", params={"value": 0.80, "zone": "技能增伤"})

    assert zone_of(up) == "技能增伤"
    assert zone_of(down) == "觉醒减伤"
    assert zone_of(crit_up) is None
    assert zone_of(anti_crit) is None
    # zoned=True 时非乘区修正不会被静默丢弃
    assert status_mods([up, down, crit_up, anti_crit], zoned=True) == {"暴击率": 0.50, "防暴率": -0.80}
    assert status_zone_mods([up, down, crit_up, anti_crit]) == {
        "技能增伤": {"伤害提升": 0.30},
        "觉醒减伤": {"受伤减少": 0.25},
    }


# ---------------------------------------------------------------- 9. 防暴率降低状态修正


def test_anti_crit_down_status_mod():
    """G6：`[防暴率降低]`（7692 超杀 207692 的「防暴率降低80%」）必须真正降低 `unit.mod("防暴率")`。"""
    engine = duel([make_unit(0, 1, 0, hp=10 ** 9, pa=1000000, ma=100),
                   make_unit(1, 2, 0, hp=10 ** 9, pd=0, md=0)])
    assert engine.units["1:2"].mod("防暴率") == 0.0
    engine.add_status("1:2", Status("防暴率降低", "星辉予愿", params={"value": 0.80}), "测试")
    assert engine.units["1:2"].mod("防暴率") == -0.80
    assert status_mods([Status("防暴率降低", "测试", params={"value": 0.80})]) == {"防暴率": -0.80}
    engine.units["0:1"].panel["暴击率"] = 0.2
    assert engine.judge.decide(engine.units["0:1"], engine.units["1:2"])["critical"] is True


# ---------------------------------------------------------------- 10. 白板保底暴击 + 最终减伤


def test_whiteboard_additive_crit_and_final_down():
    """L4-07 / L4-06b（A）：非暴 5,181 / 暴击 5,182 / 18% 最终减伤 4,249。"""
    plain = duel([make_unit(0, 1, 0, hp=10 ** 9, pa=100000, ma=100000, pd=0, md=0,
                            race_id=WHITEBOARD, job="32"),
                  make_unit(1, 2, 0, hp=10 ** 9, pd=487000, md=422000)])
    assert plain.strike("0:1", "1:2", 1.0, "L4-07", judgment={"critical": False, "block": False}) == 5181
    assert plain.strike("0:1", "1:2", 1.0, "L4-07", judgment={"critical": True, "block": False}) == 5182
    assert plain.units["0:1"].spec["race_id"] == WHITEBOARD

    guarded = duel([make_unit(0, 1, 0, hp=10 ** 9, pa=100000, ma=100000, pd=0, md=0,
                              race_id=WHITEBOARD, job="32"),
                    make_unit(1, 2, 0, hp=10 ** 9, pd=487000, md=422000)])
    guarded.add_final_down("1:2", 0.18, "神圣守护")
    assert guarded.strike("0:1", "1:2", 1.0, "L4-06b",
                          judgment={"critical": False, "block": False}) == 4249
    assert 4249 == 5181 - math.floor(5181 * 0.18)


# ---------------------------------------------------------------- 11. 超杀气势线性无上限


@pytest.mark.parametrize("vigour,ratio", [(100, 1.0), (130, 1.3), (280, 2.8)])
def test_ultimate_vigour_linear_up_to_280(vigour, ratio):
    """L4-09a/b（A）：100 / 130 / 280 气势超杀核心严格按 1.0 : 1.3 : 2.8 线性、无截断上限。

    实证 5895 200% 暴击超杀打白板：`-1,742,625` / `-2,254,813` / `-4,815,765`；扣恒定破击
    加伤 35,332 后核心比值 1.0000 : 1.3000 : 2.8000（误差 0 点）。
    """
    # 攻防差 = 1,000,000，倍率 2.0，暴击 ×2 → 核心 = 4,000,000 × ratio，无破击干扰
    actor = make_unit(0, 1, 0, pa=1500000, ma=100, pd=100, md=100, normal=1.0, ultimate=2.0,
                      race_id=5895)
    actor["panel"]["破击率"] = 0.0
    actor["initial"] = {"max_hp": 10 ** 9, "hp": 10 ** 9, "vigour": vigour}
    target = make_unit(1, 2, 0, hp=10 ** 9, pa=100, ma=100, pd=500000, md=500000)
    engine = Engine(make_input([actor, target], rules={"restraint": "off"}), {})
    engine.begin()
    engine.units["0:1"].vigour = vigour
    dealt = engine.execute(engine.units["0:1"], "ultimate", actor["skills"]["ultimate"],
                           targets=["1:2"], judgments=[{"critical": True, "block": False}])[0]
    assert dealt == round(4000000 * ratio)
