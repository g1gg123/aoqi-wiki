# -*- coding: utf-8 -*-
"""专用状态第 3 批 D1（8 只）的机制合成测试。

覆盖规格里逐只写明的口径：6862 的「生命值最少」选目标、6643 的[生灵赐福]与站位偏好、
6833 的契约职业效果、6989 的[影月幽华]与[免疫]强化、7004 的[焚烬封魔]与站位选项、
7257 的[断业标记]与无视防御、7495 的[钥启神光]、6984 的处理器覆盖与第 2 次超杀暴击蓄力。
全部为「待验证」口径。
"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.inputs import _add_weaver_hero_skill
from aoqi_sim.plugins import load_dir, load_plugin, select
from aoqi_sim.assemble import _handler_covered_clauses
from aoqi_sim.skills import parse_skill
from aoqi_sim.status import Status
from tests.sim.d1_real_texts import attach_real, real_unit
from tests.sim.simbuild import make_input, make_unit

ENTRY_PLUGINS = load_dir("plugins/entries")
ALL_PLUGINS = load_dir("plugins")


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), plugins or dict(ALL_PLUGINS), handlers={},
                    scene_handlers={})
    engine.halt_on_end = False
    return engine


def _real(race, **extra):
    unit = real_unit(race, **extra)
    out = attach_real(unit, race, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    return unit


# ---- 6862 正理：攻击生命值最少的 2 位存活精灵 ----

def test_zhengli_attack_skeleton_has_lowest_health_rule():
    attack = parse_skill("攻击生命值最少的2位存活精灵，造成220%攻击伤害")["attack"]
    assert attack["count"] == 2
    assert attack["multiplier"] == 2.2
    assert attack["target_rule"] == {"kind": "生命值最少"}


def test_zhengli_picks_the_two_lowest_health_targets():
    unit = _real(6862)
    foes = [make_unit(1, 2, 0, hp=1000), make_unit(1, 3, 1, hp=900), make_unit(1, 4, 2, hp=800)]
    engine = _engine([unit] + foes)
    engine.begin()
    picked = engine.pick_targets(engine.units["0:6862"], unit["skills"]["ultimate"], 2)
    assert [engine.units[uid].slot for uid in picked] == [2, 1]      # 800 < 900 < 1000


def test_zhengli_lowest_health_rule_skips_hidden_and_follows_concentration():
    unit = _real(6862)
    foes = [make_unit(1, 2, 0, hp=800), make_unit(1, 3, 1, hp=900), make_unit(1, 4, 2, hp=1000)]
    engine = _engine([unit] + foes)
    engine.begin()
    engine.add_status("1:2", Status("隐身", "测试", tags=("正面",)), "测试")
    assert engine.pick_target(engine.units["0:6862"], unit["skills"]["ultimate"]) == "1:3"
    engine.add_status("1:4", Status("集中·全体", "测试", tags=("正面",)), "测试")
    assert engine.pick_target(engine.units["0:6862"], unit["skills"]["ultimate"]) == "1:4"


# ---- 6643 女娲：优先隐身、[生灵赐福]的全阵共享池与天命反应 ----

def test_weaver_prefers_hidden_enemies_in_normal_and_ultimate():
    unit = _real(6643)
    assert unit["skills"]["normal"]["target_rule"] == {"kind": "优先隐身"}
    assert unit["skills"]["ultimate"]["target_rule"] == {"kind": "优先隐身"}
    foes = [make_unit(1, 2, 0), make_unit(1, 3, 1)]
    engine = _engine([unit] + foes)
    engine.begin()
    engine.add_status("1:3", Status("隐身", "测试", tags=("正面",)), "测试")
    assert engine.pick_target(engine.units["0:6643"], unit["skills"]["normal"]) == "1:3"


def test_weaver_hero_skill_triggers_on_the_third_attacker_in_the_round():
    members = [make_unit(0, n, n - 1) for n in range(1, 5)]
    for member in members:
        member["element"] = "21"
    members[-1]["element"] = "27"
    foe = make_unit(1, 9, 0, hp=10 ** 9)
    units = members + [foe]
    _add_weaver_hero_skill(306643, units)
    engine = _engine(units)
    engine.begin()
    engine.begin_round(1)
    judgment = [{"critical": False, "block": False, "dodge": False}]
    assert engine.resources[0]["生灵赐福"]["value"] == 3
    # 同一大回合里前两位己阵精灵各打目标一次：目标已受到 2 次攻击
    engine.execute(engine.units["0:1"], "normal", members[0]["skills"]["normal"],
                   targets=["1:9"], judgments=judgment)
    second = engine.execute(engine.units["0:2"], "normal", members[1]["skills"]["normal"],
                            targets=["1:9"], judgments=judgment)[0]
    assert engine.counter("1:9", "完整回合内受到攻击次数") == 2
    assert engine.resources[0]["生灵赐福"]["value"] == 3
    # 第三位攻击前消耗 1 次[生灵赐福]：本次攻击多出「倍率 × 5000」的固伤提升，并获得触发标记
    third = engine.execute(engine.units["0:3"], "normal", members[2]["skills"]["normal"],
                           targets=["1:9"], judgments=judgment)[0]
    assert engine.resources[0]["生灵赐福"]["value"] == 2
    # [固伤提升·5000] = 攻击倍率百分数 × 5000：合成单位的普攻是 100%，所以正好多 50 万
    assert third - second == pytest.approx(100 * 5000)
    assert engine.statuses.has("0:3", "生灵赐福")


def test_weaver_hero_skill_needs_four_grass_or_wuji_members():
    members = [make_unit(0, n, n - 1) for n in range(1, 4)]
    for member in members:
        member["element"] = "21"
    units = members + [make_unit(0, 4, 3), make_unit(1, 9, 0)]
    _add_weaver_hero_skill(306643, units)
    engine = _engine(units)
    engine.begin()
    assert "生灵赐福" not in engine.resources[0]             # 只有 3 位神草：不触发


def test_weaver_hidden_is_immediate_and_three_trigger_link():
    unit = _real(6643)
    engine = _engine([unit, make_unit(0, 2, 1), make_unit(1, 9, 0)])
    engine.begin()
    engine.fire("获得状态后", target=engine.units["0:2"], event_status="生灵赐福")
    hidden = engine.statuses.get("0:6643", "隐身")               # 触发后立即获得，不等完整回合结束
    assert hidden is not None and hidden.duration == {"unit": "双方完整回合", "left": 2}
    engine.end_turn(0)                                        # 双方完整回合都计
    assert engine.statuses.has("0:6643", "隐身")
    engine.end_turn(1)
    assert not engine.statuses.has("0:6643", "隐身")          # 2 个完整回合后到期
    for _ in range(3):
        engine.fire("获得状态后", target=engine.units["0:2"], event_status="生灵赐福")
    assert engine.statuses.has("0:6643", "待发连携")          # 累计 3 次触发 → 2 次[连携]


def test_weaver_round_attack_count_resets_each_full_turn():
    engine = _engine([make_unit(0, 1, 0), make_unit(1, 9, 0)])
    engine.begin()
    engine.begin_round(1)
    engine.begin_turn(0)
    engine._mark_attacked("1:9")
    engine._mark_attacked("1:9")
    assert engine.counter("1:9", "完整回合内受到攻击次数") == 2
    engine.end_turn(0)
    engine.begin_turn(1)                                      # 新的完整回合开始即清零
    assert engine.counter("1:9", "完整回合内受到攻击次数") == 0


# ---- 6833 光明王：契约精灵按职业获得[隐身]或定值灵盾 ----

def _light_king_engine(contract_job):
    unit = _real(6833)
    contract = make_unit(0, 101, 3, job=contract_job)
    contract["relation"] = {"kind": "契约", "owner": "0:6833"}
    return _engine([unit, contract, make_unit(1, 9, 0)])


def test_light_king_gives_hidden_to_fast_or_attacker_contract():
    for job in (21, 22):
        engine = _light_king_engine(job)
        engine.begin()
        hidden = engine.statuses.get("0:101", "隐身")
        assert hidden is not None and hidden.duration == {"unit": "大回合", "left": 1}
        assert engine.units["0:101"].shield == 0


def test_light_king_gives_flat_shield_to_tank_or_balance_contract():
    for job in (23, 24):
        engine = _light_king_engine(job)
        engine.begin()
        assert engine.units["0:101"].shield == 1000000
        assert not engine.statuses.has("0:101", "隐身")


def test_light_king_hidden_and_extra_block_reduction_with_contract():
    unit = _real(6833)
    contract = make_unit(0, 101, 3, job=22)
    contract["relation"] = {"kind": "契约", "owner": "0:6833"}
    same_row = make_unit(1, 201, 0)                            # 敌阵与光明王同横排的首位
    engine = _engine([unit, contract, same_row, make_unit(1, 202, 3)])
    engine.begin()
    assert engine.statuses.has("0:6833", "隐身")
    assert engine.counter("1:201", "格挡之力") == 0            # 开战先按格挡率给点，再被扣 800
    engine.add_counter("1:201", "格挡之力", 800, "测试")
    engine.fire("开战")                                        # 再触发一次开战钩子，验证扣减方向
    assert engine.counter("1:201", "格挡之力") == 0
    assert engine.counter("1:202", "格挡之力") == 0


# ---- 6989 影月：[免疫]强化、[影月幽华]独立计时与降魂 ----

def test_yingyue_immunity_is_upgraded_when_team_uses_war_god():
    unit = _real(6989)
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    assert engine.statuses.get("0:6989", "免疫").duration == {"unit": "受击", "left": 1}
    war_god = make_unit(0, 6984, 1, race_id=6984, base_race_id=6984)
    engine = _engine([_real(6989), war_god, make_unit(1, 9, 0)])
    engine.begin()
    assert engine.statuses.get("0:6989", "免疫").duration == {"unit": "受击", "left": 2}


def test_yingyue_hua_timer_drains_souls_with_immunity_or_block_power():
    unit = _real(6989)
    mate = make_unit(0, 2, 3, hp=2000)                        # 同横排（slot 0 与 3 都是第 1 横排）
    engine = _engine([unit, mate, make_unit(1, 9, 0)])
    engine.begin()
    engine.resources[1]["通灵之魂"] = {"value": 10, "max": None}
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:6989"], target=engine.units["1:9"])
    # 同横排生命上限最高的存活单位是 0:2；x=己阵拥有[免疫之力]的数量，为 0 时不发放
    assert not engine.statuses.has("0:2", "影月幽华·计时")
    engine.add_status("0:2", Status("免疫之力", "测试", tags=("正面",)), "测试")
    engine.fire("出手结算后", actor=engine.units["0:6989"], target=engine.units["1:9"])
    timer = engine.statuses.get("0:2", "影月幽华·计时")
    assert timer is not None and timer.params["独立计时的完整回合数"] == 1
    engine.add_status("0:2", Status("免疫", "测试", tags=("正面",),
                                    duration={"unit": "受击", "left": 1}), "测试")
    engine.end_turn(1)                                        # 敌阵完整回合结束
    assert engine.resources[1]["通灵之魂"]["value"] == 6       # 降低敌阵 4 点通灵之魂
    assert not engine.statuses.has("0:2", "影月幽华·计时")     # 1 个敌阵完整回合后到期


def test_yingyue_hua_each_copy_drains_every_enemy_turn():
    # 「重复获得时效果可叠加」：两份各自结算；同一大回合里每个敌阵完整回合结束都结算（不按大回合限次）
    unit = _real(6989)
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    engine.resources[1]["通灵之魂"] = {"value": 30, "max": None}
    engine.statuses.remove("0:6989", "免疫")
    engine.add_counter("0:6989", "格挡之力", 600, "测试")
    for _ in range(2):
        engine.add_status("0:6989", Status("影月幽华·计时", "测试", tags=("灵初", "正面"),
                                           params={"独立计时的完整回合数": 3}), "测试")
    engine.end_turn(1)
    assert engine.resources[1]["通灵之魂"]["value"] == 22     # 两份各降 4 点
    engine.end_turn(1)
    assert engine.resources[1]["通灵之魂"]["value"] == 14
    engine.end_turn(0)                                        # 己阵完整回合不结算
    assert engine.resources[1]["通灵之魂"]["value"] == 14


def test_yingyue_hua_needs_block_power_without_immunity():
    unit = _real(6989)
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    engine.resources[1]["通灵之魂"] = {"value": 10, "max": None}
    engine.begin_round(1)                                     # 「前3个大回合开始时」各挂一份
    timer = engine.statuses.get("0:6989", "影月幽华·计时")
    assert timer is not None and timer.params["独立计时的完整回合数"] == 3
    engine.statuses.remove("0:6989", "免疫")                   # 只留[格挡之力]这一条
    engine.end_turn(1)
    assert engine.resources[1]["通灵之魂"]["value"] == 10      # 格挡之力不足 600：不降魂，但照常倒计时
    assert engine.statuses.get("0:6989", "影月幽华·计时").params["独立计时的完整回合数"] == 2
    engine.add_counter("0:6989", "格挡之力", 600, "测试")
    engine.end_turn(1)
    assert engine.resources[1]["通灵之魂"]["value"] == 6


# ---- 7004 炎龙侠：[焚烬封魔]与站位选项 ----

def test_fire_dragon_seal_caps_multiplier_and_deals_destroy_damage():
    unit = _real(7004)
    mate = make_unit(0, 2, 1)
    mate["element"] = "23"
    unit["element"] = "23"
    engine = _engine([unit, mate, make_unit(1, 9, 0, hp=10 ** 9)])
    engine.begin()
    engine.begin_round(1)
    owner, foe = engine.units["0:7004"], engine.units["1:9"]
    judgment = [{"critical": False, "block": False, "dodge": False}]
    # 超杀：出手前给自身与下 1 位同神属性队友[焚烬封魔]；自身那份立即作用于这次超杀（400% → 100%）
    before = foe.hp
    engine.execute(owner, "ultimate", unit["skills"]["ultimate"], targets=["1:9"], judgments=judgment)
    assert engine.counter("0:7004", "焚烬降低倍率") == pytest.approx(300)
    assert foe.hp < before
    assert not engine.statuses.has("0:7004", "焚烬封魔")       # 这次出手结算后移除
    assert engine.statuses.has("0:2", "焚烬封魔")
    # 队友下一次出手（200% 单体）：出手前封顶到 100%，攻击后按降低量结算毁灭伤害，出手后移除
    mate_skill = {"id": 900002, "count": 1, "multiplier": 2.0}
    engine.execute(engine.units["0:2"], "normal", mate_skill, targets=["1:9"], judgments=judgment)
    assert engine.counter("0:2", "焚烬降低倍率") == pytest.approx(100)
    assert not engine.statuses.has("0:2", "焚烬封魔")
    # 再挂一次，用倍率不高于 100% 的技能出手：降低量为 0、不造成毁灭伤害但照样消耗
    engine.add_status("0:7004", Status("焚烬封魔", "测试", tags=("灵初", "正面")), "测试")
    light = {"id": 900001, "count": 1, "multiplier": 0.5}
    before = foe.hp
    engine.execute(owner, "normal", light, targets=["1:9"], judgments=judgment)
    assert engine.counter("0:7004", "焚烬降低倍率") == 0
    assert before - foe.hp < 1000                              # 只有封顶后的核心伤害，没有毁灭伤害
    assert not engine.statuses.has("0:7004", "焚烬封魔")


def test_fire_dragon_position_options_swap_between_rounds():
    unit = _real(7004)
    unit["slot"] = 6                                           # 第 3 纵列（格子 6/7/8）
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    engine.begin_round(1)
    assert engine.counter("0:7004", "技能倍率提升·ultimate") == 3.0
    assert not engine.statuses.has("0:7004", "受伤降低")
    engine.begin_round(2)
    assert engine.statuses.has("0:7004", "受伤降低")           # 第 2 大回合获得另一个选项
    assert engine.counter("1:9", "格挡之力") == 0
    assert engine.counter("0:7004", "格挡之力") >= 600


def _fire_dragon_ult_reduction(slot):
    unit = _real(7004)
    unit["slot"] = slot
    engine = _engine([unit, make_unit(1, 9, 0, hp=10 ** 9)])
    engine.begin()
    engine.begin_round(1)
    foe = engine.units["1:9"]
    before = foe.hp
    engine.execute(engine.units["0:7004"], "ultimate", unit["skills"]["ultimate"],
                   targets=["1:9"], judgments=[{"critical": False, "block": False, "dodge": False}])
    return engine, before - foe.hp


def test_fire_dragon_seal_applies_to_granting_ultimate_with_multiplier_boost():
    # 第 3 纵列：超杀 400% → 700%，发放给自身的[焚烬封魔]作用于这次超杀：封顶 100%，降低 600%
    boosted, boosted_loss = _fire_dragon_ult_reduction(6)
    assert boosted.counter("0:7004", "焚烬降低倍率") == pytest.approx(600)
    assert not boosted.statuses.has("0:7004", "焚烬封魔")      # 这次出手结算后移除
    plain, plain_loss = _fire_dragon_ult_reduction(0)
    assert plain.counter("0:7004", "焚烬降低倍率") == pytest.approx(300)
    assert boosted_loss > plain_loss                           # 毁灭伤害 600% > 300% 双攻最大值


# ---- 7257 撼空龙皇：[断业标记]、[龙威断业]与无视防御 ----

def test_dragon_emperor_marks_highest_hp_enemy_and_removes_it_on_death():
    unit = _real(7257)
    big = make_unit(1, 201, 0, hp=5000)
    small = make_unit(1, 202, 1, hp=1000)
    engine = _engine([unit, big, small])
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:7257"], target=engine.units["1:201"])
    assert engine.statuses.has("1:201", "断业标记")
    assert not engine.statuses.has("1:202", "断业标记")
    mark = engine.statuses.get("1:201", "断业标记")
    assert mark.params.get("remove_on_death") is True
    engine.units["1:201"].hp = 0
    engine._apply_damage(engine.units["0:7257"], engine.units["1:201"], 0, "测试", {})
    assert not engine.statuses.has("1:201", "断业标记")        # 死亡即解除


def test_dragon_emperor_prefers_marked_enemy_and_ignores_defense_and_block():
    unit = _real(7257)
    assert unit["skills"]["normal"]["target_rule"] == {"kind": "优先状态", "status": "断业标记"}
    marked = make_unit(1, 201, 4)
    engine = _engine([unit, marked, make_unit(1, 202, 0)])
    engine.begin()
    engine.add_status("1:201", Status("断业标记", "测试", tags=("灵初", "负面")), "测试")
    assert engine.pick_target(engine.units["0:7257"], unit["skills"]["normal"]) == "1:201"
    assert engine.counter("1:201", "格挡之力") == 0
    engine.add_counter("1:201", "格挡之力", 1000, "测试")
    engine.execute(engine.units["0:7257"], "normal", unit["skills"]["normal"], targets=["1:201"])
    assert engine.counter("1:201", "格挡之力") == 1000         # 不会触发格挡、不消耗[格挡之力]


def test_dragon_emperor_longwei_gives_link_each_own_turn():
    """20261120 新版：龙威断业 3 个己阵完整回合；每回合结束降低敌阵 2 魂，若该完整回合内有**其他**神速精灵出手才给 1 次[连携]。"""
    unit = _real(7257)
    speed_ally = make_unit(0, 2, 1)
    engine = _engine([unit, speed_ally, make_unit(1, 9, 0)])
    engine.begin()
    engine.add_status("1:9", Status("断业标记", "测试", tags=("灵初", "负面")), "测试")
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7257"], target=engine.units["1:9"])
    timer = engine.statuses.get("0:7257", "龙威断业·计时")
    assert timer is not None and timer.params["独立计时的完整回合数"] == 3
    engine.units["0:2"].spec["job"] = "11"             # 11 → 基础职业神速（job_codes 取模 10）；不算持有者自身
    engine.fire("出手结算后", actor=engine.units["0:2"], target=engine.units["1:9"])
    soul = engine.resources[1].setdefault("通灵之魂", {"value": 8, "max": 14})
    soul_before = soul["value"]
    engine.end_turn(0)
    assert engine.statuses.has("0:7257", "待发连携")
    assert engine.resources[1]["通灵之魂"]["value"] == max(0, soul_before - 2)
    assert engine.statuses.get("0:7257", "龙威断业·计时").params["独立计时的完整回合数"] == 2
    engine.end_turn(0)
    assert engine.statuses.get("0:7257", "龙威断业·计时").params["独立计时的完整回合数"] == 1
    engine.end_turn(0)
    assert not engine.statuses.has("0:7257", "龙威断业·计时")


# ---- 7495 启：[钥启神光]按累计减少灵盾值结算 ----

def _qi_engine(job):
    unit = _real(7495)
    contract = make_unit(0, 101, 3, job=job)
    contract["relation"] = {"kind": "契约", "owner": "0:7495"}
    return _engine([unit, contract, make_unit(1, 9, 0)])


def test_qi_key_charges_are_granted_by_ultimate_and_legend():
    unit = _real(7495)
    contract = make_unit(0, 101, 3, job=23)
    contract["relation"] = {"kind": "契约", "owner": "0:7495"}
    engine = _engine([unit, contract, make_unit(1, 9, 0)])
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7495"], target=engine.units["1:9"])
    assert engine.statuses.get("0:7495", "钥启神光").charges == 1
    assert engine.units["0:7495"].shield > 0
    engine.begin_round(1)                                     # 天命 3：前 3 个大回合开始时各给 1 次
    assert engine.statuses.get("0:7495", "钥启神光").charges == 2


def test_qi_key_consumes_charge_after_three_million_shield_loss():
    for job, expected in ((23, "生命补给"), (22, "抢占先机")):
        engine = _qi_engine(job)
        engine.begin()
        engine.statuses.remove("0:7495", "钥启神光")
        engine.add_status("0:7495", Status("钥启神光", "测试", charges=1, tags=("灵初", "正面")),
                          "测试")
        engine.add_shield("0:7495", 3000000, "测试")
        engine.lose_shield("0:7495", 3000000, "测试")
        assert engine.counter("0:7495", "累计减少灵盾值") == 0
        assert not engine.statuses.has("0:7495", "钥启神光")
        assert engine.statuses.has("0:101", expected)
        if expected == "抢占先机":
            assert engine.statuses.has("0:101", "固伤提升")


def test_qi_key_does_not_accumulate_without_charge():
    engine = _qi_engine(23)
    engine.begin()
    engine.statuses.remove("0:7495", "钥启神光")
    engine.add_shield("0:7495", 3000000, "测试")
    engine.lose_shield("0:7495", 3000000, "测试")
    assert engine.counter("0:7495", "累计减少灵盾值") == 0


# ---- 6984 雷：处理器覆盖登记与第 2 次超杀的[暴击蓄力·100%] ----

def test_war_god_handler_covers_its_clauses():
    covered = _handler_covered_clauses(6986)
    assert "出手后，令自身获得50点气势" in covered
    assert "出手后，获得50点气势" in covered
    assert "第2次：获得1次[暴击蓄力·100%]" in covered
    assert "第3次及以后：获得1次[连击]" in covered
    assert any(text.startswith("出手前，若自身有[龙尊权能]，") for text in covered)


def test_war_god_second_ultimate_grants_critical_charge():
    from aoqi_sim.handlers import load_handlers

    registries = load_handlers()
    unit = _real(6984)
    engine = Engine(make_input([unit, make_unit(1, 9, 0)]), dict(ALL_PLUGINS),
                    handlers=registries, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    engine.add_status("0:6984", Status("龙尊权能", "测试", tags=("正面",)), "测试")
    engine.begin_round(1)
    owner = engine.units["0:6984"]
    ultimate = unit["skills"]["ultimate"]
    engine.execute(owner, "ultimate", ultimate, targets=["1:9"])
    # 第 1 次超杀：3 点[战意] + [战神领域]给己阵精灵出手各记 1 点
    assert engine.counter("0:6984", "战意") == 4
    engine.execute(owner, "ultimate", ultimate, targets=["1:9"])
    charges = [event["value"] for event in engine.log if event.get("effect") == "暴击蓄力"]
    assert charges == [1.0]                                    # 第 2 次超杀：出手前 100% 蓄力并被本次消耗
    engine.execute(owner, "ultimate", ultimate, targets=["1:9"])
    assert engine.peek_extra() != (None, None)                 # 第 3 次：1 次[连击]


# ---- 选择器与条件的单元检查 ----

def test_self_and_next_same_element_selector():
    unit = _real(7004)
    unit["element"] = "23"
    mate = make_unit(0, 2, 1)
    mate["element"] = "23"
    other = make_unit(0, 3, 2)
    other["element"] = "22"
    engine = _engine([unit, mate, other, make_unit(1, 9, 0)])
    engine.begin()
    engine.begin_round(1)
    ctx = {"owner": engine.units["0:7004"], "team": 0, "engine": engine, "units": engine.units,
           "statuses": engine.statuses}
    assert select("自身与己阵下1位相同神属性存活精灵", {}, ctx, engine.units) == ["0:7004", "0:2"]


def test_new_entry_plugins_are_valid():
    for name in ("影月幽华", "龙威断业", "焚烬封魔", "钥启神光"):
        plugin = ENTRY_PLUGINS["词条:" + name]
        load_plugin(plugin)
        assert plugin["triggers"]
