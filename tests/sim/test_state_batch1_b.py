# -*- coding: utf-8 -*-
"""专用状态第 1 批 B：12 只精灵的最后一条子句（精确装配 + 关键机制合成测试）。

覆盖：[竞技模式]/[竞技专精]、[魔术变幻]、[月相轮转]/[强化消除]、[血冠之力]、[信仰之力]、
[铁驭征伐]、[孤灯寻秘]、四只我自不休的[命运领域]、[女仆助力]，以及配套的新积木、条件、
选择器、时机（完整回合开始、闪避后）与通灵控制状态。
"""
from pathlib import Path

import pytest

from aoqi_sim import psychic_runtime
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin, matches, select
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


REPO_ROOT = Path(__file__).resolve().parents[2]
ENTRY_PLUGINS = load_dir(str(REPO_ROOT / "plugins" / "entries"))
ALL_PLUGINS = load_dir(str(REPO_ROOT / "plugins"))
TABLE = {"coeffs": {"22": {"23": 1.5}, "21": {"23": 0.5}}, "weak": 0.8, "strong": 1.2}


def _translated(clause, source, plugin_id="batch1b.inline", **kwargs):
    plugin, leftovers = translate_partial(clause, source, plugin_id, **kwargs)
    assert plugin is not None and leftovers == [], (plugin, leftovers)
    load_plugin(plugin)
    return plugin


def _inline(plugin, unit):
    unit.setdefault("plugins", []).append({"id": plugin["id"], "plugin": plugin})
    return {plugin["id"]: plugin}


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), dict(plugins or ALL_PLUGINS), handlers={},
                    scene_handlers={})
    engine.halt_on_end = False
    return engine


def _psychic(skill_id=900001):
    """阈值设得极高、不会自行触发的通灵师，用来观察[命运渺远]/[命运骤临]。"""
    return {"skill_id": skill_id, "form": None,
            "spec": {"trigger": {"kind": "threshold", "n": 999}, "cap": 999,
                     "effect": {"shield": {"rate": 0.3, "base": "base_hp"},
                                "revive": {"rate": 0.3, "base": "base_hp"},
                                "clear": [], "form": False, "extra_turn": False},
                     "rules": []}}


# ---- 1. 6527 魔术师：[竞技专精]与[魔术变幻] ----

def test_magician_legend_needs_arena_specialization():
    clause = "进入战斗时，若自身有[竞技专精]状态，则获得7次[魔术变幻]"
    plugin = _translated(clause, "legend")
    assert plugin["triggers"][0]["when"] == "开战"
    assert plugin["triggers"][0]["if"] == {"owner.status": "竞技专精"}
    assert plugin["triggers"][0]["do"] == [
        {"effect": "加状态", "name": "魔术变幻", "tags": ["灵初", "正面"], "max_stacks": 1,
         "charges": 7}]
    unit = make_unit(0, 1, 0, plugins=["词条:竞技模式"])
    _inline(plugin, unit)
    engine = _engine([unit, make_unit(1, 2, 0)], pvp=True)
    engine.begin()
    assert engine.statuses.has("0:1", "竞技专精")
    assert engine.statuses.get("0:1", "魔术变幻").charges == 7
    # 非竞技场景（精灵试用、PVE）：不发[竞技专精]，因此也不发[魔术变幻]
    plain = _engine([make_unit(0, 1, 0, plugins=["词条:竞技模式", {"id": plugin["id"], "plugin": plugin}]),
                     make_unit(1, 2, 0)], pvp=False)
    plain.begin()
    assert not plain.statuses.has("0:1", "魔术变幻")


def test_magic_shift_switches_element_to_counter_target_and_uses_one_charge():
    owner = make_unit(0, 1, 0, plugins=["词条:魔术变幻"], pa=10 ** 6)
    owner["element"] = "21"
    foe = make_unit(1, 2, 0, hp=10 ** 6)
    foe["element"] = "23"
    engine = _engine([owner, foe], restraint=TABLE)
    engine.begin()
    engine.add_status("0:1", Status("魔术变幻", "测试", charges=7, max_stacks=1), "测试")
    engine.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": False, "block": False})
    assert engine.units["0:1"].element == "22"          # 变为克制 23 的 22
    assert engine.statuses.get("0:1", "魔术变幻").charges == 6
    # 受到攻击前：变为克制攻击者的属性，同样消耗 1 次
    engine.units["0:1"].element = "21"
    engine.strike("1:2", "0:1", 1.0, "测试", judgment={"critical": False, "block": False})
    assert engine.units["0:1"].element == "22"
    assert engine.statuses.get("0:1", "魔术变幻").charges == 5


def test_magic_shift_removes_itself_after_the_last_charge():
    owner = make_unit(0, 1, 0, plugins=["词条:魔术变幻"], pa=10 ** 6)
    owner["element"] = "21"
    foe = make_unit(1, 2, 0, hp=10 ** 6)
    foe["element"] = "23"
    engine = _engine([owner, foe], restraint=TABLE)
    engine.begin()
    engine.add_status("0:1", Status("魔术变幻", "测试", charges=1, max_stacks=1), "测试")
    engine.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": False, "block": False})
    assert engine.units["0:1"].element == "22"
    assert not engine.statuses.has("0:1", "魔术变幻")


# ---- 2. 6606 祭司：[月相轮转]与[强化消除] ----

def test_moon_phase_legend_grants_permanent_status():
    clause = "进入战斗时，若自身有[竞技专精]状态，则获得[月相轮转]"
    plugin = _translated(clause, "legend")
    assert plugin["triggers"][0]["when"] == "开战"
    assert plugin["triggers"][0]["do"] == [
        {"effect": "加状态", "name": "月相轮转", "tags": ["灵初", "正面"], "max_stacks": 1}]
    unit = make_unit(0, 1, 0, plugins=["词条:竞技模式", {"id": plugin["id"], "plugin": plugin}])
    engine = _engine([unit, make_unit(1, 2, 0)], pvp=True)
    engine.begin()
    assert engine.statuses.has("0:1", "月相轮转")


def test_moon_phase_removes_exact_value_and_stacks_own_damage_up():
    owner = make_unit(0, 1, 0, plugins=["词条:月相轮转"], pa=10 ** 6)
    foe = make_unit(1, 2, 0, hp=10 ** 6)
    engine = _engine([owner, foe])
    engine.begin()
    engine.add_status("1:2", Status("受伤降低", "测试", max_stacks=1,
                                    params={"value": 0.1}, tags=("灵初", "正面")), "测试")
    for _ in range(2):
        engine.add_status("1:2", Status("受伤降低", "另一来源", max_stacks=1,
                                        params={"value": 0.1}, tags=("灵初", "正面")), "另一来源")
        engine.fire("攻击前", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert engine.units["0:1"].mod("伤害提升") == pytest.approx(0.2)     # 同源同值叠加
    assert not engine.statuses.has("1:2", "受伤降低")                    # 两份 10% 都被[强化消除]移除
    assert engine.statuses.has("1:2", "强化消除")


def test_strengthen_removal_only_matches_the_two_exact_values():
    owner = make_unit(0, 1, 0, plugins=["词条:强化消除"])
    engine = _engine([owner, make_unit(1, 2, 0)])
    engine.begin()
    engine.add_status("0:1", Status("受伤降低", "测试", max_stacks=1,
                                    params={"value": 0.2}, tags=("灵初", "正面")), "测试")
    engine.add_status("0:1", Status("伤害提升", "测试", max_stacks=1,
                                    params={"value": 0.25}, tags=("灵初", "正面")), "测试")
    engine.add_status("0:1", Status("强化消除", "测试", tags=("灵初", "负面")), "测试")
    assert engine.statuses.has("0:1", "受伤降低")       # 20% 不认，只认 10%
    assert not engine.statuses.has("0:1", "伤害提升")   # 没有 10% 时改移除一份 25%


def test_moon_phase_target_can_pay_resistance_to_block_removal():
    owner = make_unit(0, 1, 0, plugins=["词条:月相轮转"], pa=10 ** 6)
    foe = make_unit(1, 2, 0, hp=10 ** 6)
    foe["panel"]["抵抗之力"] = 88
    engine = _engine([owner, foe])
    engine.begin()
    engine.add_status("1:2", Status("受伤降低", "测试", max_stacks=1,
                                    params={"value": 0.1}, tags=("灵初", "正面")), "测试")
    engine.fire("攻击前", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert not engine.statuses.has("1:2", "强化消除")     # 抵抗之力 88 令该效果无效
    assert engine.statuses.has("1:2", "受伤降低")
    assert engine.units["0:1"].mod("伤害提升") == pytest.approx(0.1)   # 自身那份不受影响


# ---- 3. 6906 国王：[血冠之力] ----

KING_CLAUSE = ("进入战斗时，若自身有[竞技专精]状态，则己阵精灵受到攻击后，"
               "灵初国王获得1点[血冠之力]（每位精灵仅触发1次）")


def _king_engine(allies=3, power=0):
    king = make_unit(0, 1, 0, race_id=6906, base_race_id=6906, plugins=["词条:竞技模式"])
    out = assemble_unit(king, KING_CLAUSE, set(ALL_PLUGINS), ())
    assert out["clauses"] == [] and out["entries"] == []
    mates = [make_unit(0, n, n, hp=10 ** 6) for n in range(2, 2 + allies)]
    for mate in mates:
        mate["panel"]["强化之力"] = power
    foe = make_unit(1, 20, 0, hp=10 ** 9, pa=1)
    engine = _engine([king] + mates + [foe], pvp=True)
    engine.begin()
    assert engine.statuses.has("0:1", "竞技专精")
    return engine, [engine.units[mate["uid"]] for mate in mates], engine.units["1:20"]


def test_king_gains_one_crown_point_per_ally_first_attack():
    engine, mates, foe = _king_engine()
    judgment = {"critical": False, "block": False, "dodge": False}
    engine.strike("1:20", "0:2", 0.01, "测试", judgment=judgment)
    engine.strike("1:20", "0:2", 0.01, "测试", judgment=judgment)      # 同一精灵只算一次
    engine.strike("1:20", "0:3", 0.01, "测试", judgment=judgment)
    assert engine.statuses.stacks("0:1", "血冠之力") == 2
    engine.strike("1:20", "0:4", 0.01, "测试", judgment=judgment)
    assert engine.statuses.stacks("0:1", "血冠之力") == 3
    # 首次达到 3 点：获得 1 个完整回合的「优先攻击同横排最后1位精灵」
    chase = engine.statuses.get("0:1", "末位追击")
    assert chase is not None and chase.duration == {"unit": "完整回合", "left": 1}


def test_crown_three_points_overrides_target_to_row_last():
    king = make_unit(0, 1, 6, race_id=6906, base_race_id=6906, plugins=["词条:血冠之力"])
    front = make_unit(1, 21, 0, hp=10 ** 6)          # 同横排（slot%3 == 0）、纵深 0
    back = make_unit(1, 22, 3, hp=10 ** 6)           # 同横排、纵深 1
    engine = _engine([king, front, back])
    engine.begin()
    owner = engine.units["0:1"]
    assert engine.pick_target(owner, {"id": 1, "count": 1}) == "1:21"
    engine.add_status("0:1", Status("末位追击", "测试", max_stacks=1), "测试")
    assert engine.pick_target(owner, {"id": 1, "count": 1}) == "1:22"


def test_crown_five_points_gives_fixed_damage_up_to_attacked_allies_only():
    engine, mates, foe = _king_engine(allies=5, power=100)
    judgment = {"critical": False, "block": False, "dodge": False}
    for mate in mates:
        engine.strike("1:20", mate.uid, 0.01, "测试", judgment=judgment)
    assert engine.statuses.stacks("0:1", "血冠之力") == 5
    for mate in mates:
        status = engine.statuses.get(mate.uid, "固伤提升")
        assert status is not None and status.params.get("value") == 2000
    assert engine.powers[("0:2", "强化之力")] == 0             # 各消耗 100 点强化之力


def test_crown_five_points_only_reaches_attacked_allies():
    engine, mates, foe = _king_engine(allies=6, power=100)
    judgment = {"critical": False, "block": False, "dodge": False}
    for mate in mates[:5]:
        engine.strike("1:20", mate.uid, 0.01, "测试", judgment=judgment)
    assert engine.statuses.stacks("0:1", "血冠之力") == 5
    for mate in mates[:5]:
        assert engine.statuses.has(mate.uid, "固伤提升")
    assert not engine.statuses.has(mates[5].uid, "固伤提升")   # 没挨过打的不发


def test_crown_five_points_skips_allies_without_enough_power():
    engine, mates, foe = _king_engine(allies=5, power=0)
    judgment = {"critical": False, "block": False, "dodge": False}
    for mate in mates:
        engine.strike("1:20", mate.uid, 0.01, "测试", judgment=judgment)
    assert not any(engine.statuses.has(mate.uid, "固伤提升") for mate in mates)
    assert not any("固伤" in item["message"] for item in engine.unsupported_list)


# ---- 4. 7133 圣皇：[信仰之力] ----

POPE_CLAUSE = ("进入战斗时，若自身有[竞技专精]状态，己阵精灵每次触发[免疫]后，"
               "灵初教皇获得1点[信仰之力]（可触发4次）")


def _pope_engine():
    pope = make_unit(0, 1, 0, race_id=7133, base_race_id=7133, plugins=["词条:竞技模式"])
    out = assemble_unit(pope, POPE_CLAUSE, set(ALL_PLUGINS), ())
    assert out["clauses"] == [] and out["entries"] == []
    allies = [make_unit(0, n, n, hp=10 ** 6) for n in range(2, 8)]
    foe = make_unit(1, 20, 0, hp=10 ** 9, pa=1)
    engine = _engine([pope] + allies + [foe], pvp=True)
    engine.begin()
    return engine, [engine.units[ally["uid"]] for ally in allies]


def test_pope_collects_faith_from_team_immunity_and_caps_at_four():
    engine, allies = _pope_engine()
    judgment = {"critical": False, "block": False, "dodge": False, "immune_reported": True}
    for index, ally in enumerate(allies[:5]):
        engine.add_status(ally.uid, Status("免疫", "测试", tags=("正面",),
                                           duration={"unit": "受击", "left": 1}), "测试")
        engine.strike("1:20", ally.uid, 1.0, "测试", judgment=judgment)
    assert engine.statuses.stacks("0:1", "信仰之力") == 4     # 「可触发4次」封顶
    # 2 点给[广域打击·1]（持续 1 个完整回合），4 点给 1 次[连携]与[回气储备]
    wide = engine.statuses.get("0:1", "广域打击")
    assert wide is not None and wide.params.get("value") == 1
    assert wide.duration == {"unit": "完整回合", "left": 1}
    assert engine.statuses.has("0:1", "待发连携")
    assert engine.statuses.has("0:1", "回气储备")


# ---- 5. 7267 战车：[铁驭征伐] ----

def test_chariot_legend_grants_seven_own_turns():
    clause = "进入战斗时，若自身拥有[竞技专精]状态，则获得[铁驭征伐]（持续7个己阵完整回合）"
    plugin = _translated(clause, "legend")
    assert plugin["triggers"][0]["do"] == [
        {"effect": "加状态", "name": "铁驭征伐", "tags": ["灵初", "正面"], "max_stacks": 1,
         "duration": {"unit": "完整回合", "left": 7}}]


def test_iron_driver_spends_or_gains_block_power_each_own_turn():
    owner = make_unit(0, 1, 0, plugins=["词条:铁驭征伐"])
    foe_a = make_unit(1, 2, 0, hp=10 ** 6)
    foe_b = make_unit(1, 3, 1, hp=10 ** 6)
    foe_c = make_unit(1, 4, 2, hp=10 ** 6)
    engine = _engine([owner, foe_a, foe_b, foe_c])
    engine.begin()
    engine.add_status("0:1", Status("铁驭征伐", "测试", max_stacks=1,
                                    duration={"unit": "完整回合", "left": 7}), "测试")
    engine.add_counter("0:1", "格挡之力", 500, "测试")
    for uid, points in (("1:2", 700), ("1:3", 650), ("1:4", 10)):
        engine.add_counter(uid, "格挡之力", points, "测试")
    engine.end_turn(0)
    assert engine.counter("0:1", "格挡之力") == 100           # 自身消耗 400
    assert engine.counter("1:2", "格挡之力") == 300           # 最多的两位各减 400
    assert engine.counter("1:3", "格挡之力") == 250
    assert engine.counter("1:4", "格挡之力") == 10
    # 不足 400 时改为自身获得 400 点
    engine.end_turn(0)
    assert engine.counter("0:1", "格挡之力") == 500


# ---- 6. 7411 隐士：双攻提升与[孤灯寻秘] ----

def test_hermit_legend_grants_attack_bonus_and_lamp_status():
    clause = "进入战斗时，若自身拥有[竞技专精]状态，则获得双攻提升20万点，获得[孤灯寻秘]（持续12个己阵完整回合）"
    plugin = _translated(clause, "legend")
    effects = [effect for trigger in plugin["triggers"] for effect in trigger["do"]]
    assert {"effect": "属性加成", "stat": "双攻", "value": 200000, "mode": "flat"} in effects
    assert {"effect": "加状态", "name": "孤灯寻秘", "tags": ["灵初", "正面"], "max_stacks": 1,
            "duration": {"unit": "完整回合", "left": 12}} in effects


def test_lamp_grants_shield_after_each_own_turn_while_alive():
    owner = make_unit(0, 1, 0, hp=1000000, plugins=["词条:孤灯寻秘"])
    engine = _engine([owner, make_unit(1, 2, 0)])
    engine.begin()
    engine.add_status("0:1", Status("孤灯寻秘", "测试", max_stacks=1,
                                    duration={"unit": "完整回合", "left": 12}), "测试")
    engine.end_turn(0)
    assert engine.units["0:1"].shield == 250000              # 25% 基础生命值上限
    engine.end_turn(1)
    assert engine.units["0:1"].shield == 250000              # 敌阵完整回合不发
    engine.units["0:1"].alive = False
    engine.end_turn(0)
    assert engine.units["0:1"].shield == 250000


# ---- 7. 6576/6581/6586/6591 我自不休：命运领域 ----

def test_empty_domain_grants_waning_miaoyuan_every_round():
    owner = make_unit(0, 1, 0, race_id=6576, base_race_id=6576, plugins=["词条:命运领域·空"])
    psychic = make_unit(1, 2, 0, hp=10 ** 6, psychic=_psychic())
    engine = _engine([owner, psychic])
    engine.begin()
    engine.add_status("0:1", Status("命运领域·空", "测试", max_stacks=1), "测试")
    engine.begin_round(1)
    first = engine.statuses.get("1:2", "命运渺远")
    assert first is not None and first.stacks == 4          # N=3 → 解除计数 3+1
    engine.begin_round(2)
    assert engine.statuses.get("1:2", "命运渺远").stacks == 7   # 第二次 N=2，叠加在剩余计数上
    assert engine.counter("0:1", "命运渺远阶") == 2


def test_waning_domain_keeps_the_psychic_from_triggering():
    owner = make_unit(0, 1, 0, race_id=6576, base_race_id=6576, plugins=["词条:命运领域·空"])
    psychic = make_unit(1, 2, 0, hp=10 ** 6, psychic=_psychic())
    engine = _engine([owner, psychic])
    engine.begin()
    engine.add_status("0:1", Status("命运领域·空", "测试", max_stacks=1), "测试")
    engine.begin_round(1)
    engine.resources[1]["通灵之魂"] = {"value": 999, "max": None}
    engine.end_turn(1)
    assert engine.psychic_total[1] == 0                      # 被[命运渺远]挡住，不触发通灵
    assert engine.resources[1]["通灵之魂"]["value"] == 999   # 魂照常保留
    # 解除：N=3 时经过 3 个该阵营完整回合后，在第 4 次完整回合开始时移除
    for _ in range(4):
        engine.begin_turn(1)
    assert not engine.statuses.has("1:2", "命运渺远")
    engine.end_turn(1)
    assert engine.psychic_total[1] == 999


def test_miaoyuan_and_zoulin_cancel_each_other():
    owner = make_unit(0, 1, 0, plugins=["词条:命运领域·空"])
    psychic = make_unit(1, 2, 0, hp=10 ** 6, psychic=_psychic())
    engine = _engine([owner, psychic])
    engine.begin()
    psychic_runtime.install_control(engine, "1:2", "命运渺远", "测试", turns=3)
    assert engine.statuses.has("1:2", "命运渺远")
    psychic_runtime.install_control(engine, "1:2", "命运骤临", "测试")
    assert not engine.statuses.has("1:2", "命运渺远")
    assert not engine.statuses.has("1:2", "命运骤临")
    assert any(event.get("effect") == "通灵控制相抵" for event in engine.log)


def test_zoulin_triggers_psychic_immediately_and_records_only_when_external():
    owner = make_unit(0, 1, 0, plugins=["词条:诛命之力"])
    psychic = make_unit(1, 2, 0, hp=10 ** 6, psychic=_psychic())
    engine = _engine([owner, psychic])
    engine.begin()
    engine.resources[1]["通灵之魂"] = {"value": 6, "max": None}
    psychic_runtime.install_control(engine, "1:2", "命运骤临", "测试")
    assert engine.psychic_total[1] == 6                      # 立刻通灵、照常消耗魂
    assert any(event.get("type") == "通灵" for event in engine.log)
    # 重放：只记录、不触发
    replay_engine = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6, psychic=_psychic())])
    replay_engine.begin()
    replay_engine.psychic_external = True
    replay_engine.resources[1]["通灵之魂"] = {"value": 6, "max": None}
    psychic_runtime.install_control(replay_engine, "1:2", "命运骤临", "测试")
    assert replay_engine.psychic_total[1] == 0
    assert any(event.get("name") == "命运骤临" and event.get("external") for event in replay_engine.log)


def test_slaughter_domain_counts_points_and_spends_three():
    owner = make_unit(0, 1, 0, race_id=6581, base_race_id=6581,
                      plugins=["词条:命运领域·诛", "词条:诛命之力"])
    psychic = make_unit(0, 2, 1, hp=10 ** 6, psychic=_psychic())
    enemy_psychic = make_unit(1, 3, 0, hp=10 ** 6, psychic=_psychic(900002))
    enemies = [make_unit(1, n, n - 2, hp=1000) for n in range(4, 7)]
    engine = _engine([owner, psychic, enemy_psychic] + enemies)
    engine.begin()
    engine.add_status("0:1", Status("命运领域·诛", "测试", max_stacks=1), "测试")
    assert engine.statuses.stacks("0:1", "诛命之力") == 1     # 获得领域时 +1
    for foe in enemies[:2]:
        unit = engine.units[foe["uid"]]
        unit.alive = False
        engine.fire("首次死亡", actor=engine.units["0:1"], target=unit)
    # 第 3 点获得时立刻消耗 3 点：己阵生效通灵师获得[命运骤临]、敌阵获得[命运渺远]（N=2）
    assert not engine.statuses.has("0:1", "诛命之力")
    assert engine.statuses.has("0:2", "命运骤临")
    empty = engine.statuses.get("1:3", "命运渺远")
    assert empty is not None and empty.stacks == 3


def test_slaughter_domain_counts_each_enemy_once_per_round():
    owner = make_unit(0, 1, 0, race_id=6581, base_race_id=6581, plugins=["词条:命运领域·诛"])
    engine = _engine([owner, make_unit(1, 3, 0, hp=1000)])
    engine.begin()
    engine.add_status("0:1", Status("命运领域·诛", "测试", max_stacks=1), "测试")
    died = engine.units["1:3"]
    died.alive = False
    for _ in range(2):
        engine.fire("首次死亡", actor=engine.units["0:1"], target=died)
    assert engine.statuses.stacks("0:1", "诛命之力") == 2      # 1 点开战 + 本回合只算 1 次


def test_descent_domain_arms_next_action_and_drains_enemy_souls():
    owner = make_unit(0, 1, 0, race_id=6586, base_race_id=6586, plugins=["词条:命运领域·降"])
    psychic = make_unit(0, 2, 1, hp=10 ** 6, psychic=_psychic())
    foe = make_unit(1, 3, 0, hp=10 ** 9)
    engine = _engine([owner, psychic, foe])
    engine.begin()
    engine.add_status("0:1", Status("命运领域·降", "测试", max_stacks=1), "测试")
    engine.resources[0]["通灵之魂"] = {"value": 5, "max": None}
    engine.resources[1]["通灵之魂"] = {"value": 12, "max": None}
    ultimate = {"id": 206586, "count": 1, "multiplier": 2.0}
    engine.execute(engine.units["0:1"], "ultimate", ultimate, targets=["1:3"])
    assert engine.statuses.has("0:2", "命运骤临·待发")
    engine.execute(engine.units["0:2"], "normal", {"id": 1, "count": 1, "multiplier": 1.0},
                   targets=["1:3"])
    # 先按出手结算那一刻的己阵魂数（5）扣敌阵，再触发[命运骤临]：通灵消耗己阵 5 点
    assert engine.resources[1]["通灵之魂"]["value"] == 7
    assert engine.resources[0]["通灵之魂"]["value"] == 0
    assert engine.psychic_total[0] == 5
    assert not engine.statuses.has("0:2", "命运骤临·待发")
    # 每个大回合只触发 1 次
    engine.execute(engine.units["0:1"], "ultimate", ultimate, targets=["1:3"])
    assert not engine.statuses.has("0:2", "命运骤临·待发")


def test_karma_domain_grants_crit_resistance_and_extra_chain():
    owner = make_unit(0, 1, 0, race_id=6591, base_race_id=6591, plugins=["词条:命运领域·劫"])
    engine = _engine([owner, make_unit(1, 3, 0, hp=10 ** 9)])
    engine.begin()
    engine.add_status("0:1", Status("命运领域·劫", "测试", max_stacks=1), "测试")
    engine.end_turn(0)
    assert engine.units["0:1"].mod("暴击率") == pytest.approx(0.08)
    assert engine.powers[("0:1", "抵抗之力")] == 22
    assert not engine.statuses.has("0:1", "劫变之力")          # 累计通灵次数为 0 时不发
    engine.end_turn(0)
    assert engine.units["0:1"].mod("暴击率") == pytest.approx(0.16)   # 永久累加
    engine.unit_counters[("0:1", "通灵次数")] = engine.unit_counters[("1:3", "通灵次数")] = 1
    engine.end_turn(0)
    assert engine.statuses.stacks("0:1", "劫变之力") == 1
    assert engine.units["0:1"].shield > 0
    engine.statuses.get("0:1", "劫变之力").stacks = 3
    engine.execute(engine.units["0:1"], "normal", {"id": 1, "count": 1, "multiplier": 1.0},
                   targets=["1:3"])
    assert not engine.statuses.has("0:1", "劫变之力")
    # [连携]在本次出手的「出手结算后」立刻落成待发连携，随后被引擎排进待执行出手
    assert ("0:1", "连携") in engine.pending_extra
    assert engine.statuses.has("0:1", "回气储备")


# ---- 8. 6933/7523 女仆助力 ----

def test_maid_elizabeth_effects_run_only_from_her_own_copy():
    maid = make_unit(0, 1, 0, race_id=6933, base_race_id=6933, hp=100000)
    out = assemble_unit(maid, "进入战斗时，若己阵使用了灵初王者修尔，则令双方获得[女仆助力·伊丽莎白]（持续1个大回合）",
                        set(ALL_PLUGINS), ())
    assert out["clauses"] == [] and out["entries"] == []
    king = make_unit(0, 2, 1, race_id=6909, base_race_id=6909, hp=100000)
    foe = make_unit(1, 3, 0, hp=100000, pa=10)
    engine = _engine([maid, king, foe])
    engine.begin()
    assert engine.statuses.has("0:1", "女仆助力·伊丽莎白")
    assert engine.statuses.has("0:2", "女仆助力·伊丽莎白")
    # 王者修尔触发闪避后：伊丽莎白获得 50 点气势
    engine.units["0:2"].vigour = 0
    engine.units["0:1"].vigour = 0
    engine.fire("闪避后", actor=engine.units["1:3"], target=engine.units["0:2"])
    assert engine.units["0:1"].vigour == 50
    # 其他人闪避不发
    engine.units["0:1"].vigour = 0
    engine.fire("闪避后", actor=engine.units["1:3"], target=engine.units["0:1"])
    assert engine.units["0:1"].vigour == 0
    # 伊丽莎白释放超杀后：己阵获得 200 点[闪避灵力]
    engine.execute(engine.units["0:1"], "ultimate", {"id": 206933, "count": 1, "multiplier": 2.0},
                   targets=["1:3"])
    assert engine.resources[0]["闪避灵力"]["value"] == 200


def test_maid_loshiki_effects_need_the_king_and_check_survival():
    maid = make_unit(0, 1, 0, race_id=7523, base_race_id=7523, hp=100000)
    out = assemble_unit(maid, "进入战斗时，若己阵使用了灵初王者诺亚，则令双方获得[女仆助力·洛世琦]（持续6个己阵完整回合）",
                        set(ALL_PLUGINS), ())
    assert out["clauses"] == [] and out["entries"] == []
    king = make_unit(0, 2, 1, race_id=7517, base_race_id=7517, hp=100000)
    engine = _engine([maid, king, make_unit(1, 3, 0)])
    engine.begin()
    status = engine.statuses.get("0:1", "女仆助力·洛世琦")
    assert status is not None and status.duration == {"unit": "完整回合", "left": 6}
    engine.units["0:2"].vigour = 0
    engine.end_turn(0)
    assert engine.units["0:2"].vigour == 20
    assert engine.counter("0:1", "格挡之力") == 200
    king = engine.units["0:2"]
    king.alive = False
    engine.units["0:2"].vigour = 0
    engine.end_turn(0)
    assert engine.units["0:2"].vigour == 0                    # 死亡的诺亚不再获得气势
    assert engine.counter("0:1", "格挡之力") == 400           # 洛世琦仍存活，照常获得


def test_maid_loshiki_needs_the_king_in_the_team():
    maid = make_unit(0, 1, 0, race_id=7523, base_race_id=7523, hp=100000)
    assemble_unit(maid, "进入战斗时，若己阵使用了灵初王者诺亚，则令双方获得[女仆助力·洛世琦]（持续6个己阵完整回合）",
                  set(ALL_PLUGINS), ())
    engine = _engine([maid, make_unit(0, 2, 1, race_id=6909, base_race_id=6909), make_unit(1, 3, 0)])
    engine.begin()
    assert not engine.statuses.has("0:1", "女仆助力·洛世琦")


# ---- 9. 新通用能力：时机、限额、选择器、条件 ----

def test_flash_after_uses_the_dodging_unit_as_target():
    def probe(pid):
        return {"id": pid, "name": pid, "status": "待验证",
                "triggers": [{"when": "闪避后", "if": {"target.is_owner": True}, "target": "自身",
                              "do": [{"effect": "改计数", "name": "闪避后", "value": 1}]}]}

    dodger = make_unit(0, 1, 0, hp=100000)
    dodger["plugins"] = [{"id": "测试:闪避方", "plugin": probe("测试:闪避方")}]
    foe = make_unit(1, 2, 0, hp=100000)
    foe["plugins"] = [{"id": "测试:攻击方", "plugin": probe("测试:攻击方")}]
    engine = _engine([dodger, foe])
    engine.begin()
    engine.strike("1:2", "0:1", 1.0, "测试",
                  judgment={"critical": False, "block": False, "dodge": True})
    # 时机「闪避后」的目标是闪避者：只有闪避方自己的插件被触发
    assert engine.counter("0:1", "闪避后") == 1
    assert engine.counter("1:2", "闪避后") == 0


def test_owner_team_turn_start_fires_at_every_full_turn():
    psychic = make_unit(0, 1, 0, psychic=_psychic())
    engine = _engine([psychic, make_unit(1, 2, 0)])
    engine.begin()
    engine.add_status("0:1", Status("命运渺远", "测试", stacks=2, tags=("灵初", "负面")), "测试")
    engine.begin_turn(0)
    assert engine.statuses.stacks("0:1", "命运渺远") == 1
    engine.begin_turn(0)                                       # 己阵连续完整回合同样递减
    assert not engine.statuses.has("0:1", "命运渺远")


def test_per_target_limit_counts_once_for_each_event_target():
    plugin = {
        "id": "测试:每目标一次", "name": "每目标一次", "status": "待验证",
        "triggers": [{"when": "受击后", "target": "自身",
                      "limit": {"per_battle": 1, "per_target": True},
                      "do": [{"effect": "改计数", "name": "计次", "value": 1}]}]}
    load_plugin(plugin)
    owner = make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}])
    engine = _engine([owner, make_unit(1, 2, 0), make_unit(1, 3, 1)])
    engine.begin()
    for _ in range(2):
        engine.fire("受击后", actor=engine.units["1:2"], target=engine.units["1:2"])
    engine.fire("受击后", actor=engine.units["1:3"], target=engine.units["1:3"])
    assert engine.counter("0:1", "计次") == 2


def test_psychic_selector_and_attack_mark_selector():
    owner = make_unit(0, 1, 0, plugins=["词条:血冠之力"])
    bound = make_unit(0, 2, 1, psychic=_psychic())
    other = make_unit(0, 3, 2)
    foe = make_unit(1, 4, 0)
    enemy_psychic = make_unit(1, 5, 1, psychic=_psychic(900002))
    engine = _engine([owner, bound, other, foe, enemy_psychic])
    engine.begin()
    ctx = {"team": 0, "owner": engine.units["0:1"], "engine": engine, "units": engine.units}
    assert select("己阵生效通灵师", {}, ctx, engine.units) == ["0:2"]
    assert select("敌阵生效通灵师", {}, ctx, engine.units) == ["1:5"]
    assert select("己阵已受到攻击的存活单位", {}, ctx, engine.units) == []
    engine.strike("1:4", "0:3", 0.01, "测试",
                  judgment={"critical": False, "block": False, "dodge": False})
    assert select("己阵已受到攻击的存活单位", {}, ctx, engine.units) == ["0:3"]


def test_race_in_filter_and_target_race_condition():
    owner = make_unit(0, 1, 0)
    engine = _engine([owner, make_unit(0, 2, 1, race_id=7517, base_race_id=7517),
                      make_unit(1, 3, 0)])
    engine.begin()
    ctx = {"team": 0, "owner": engine.units["0:1"], "engine": engine, "units": engine.units}
    assert select("己阵全体", {"race_in": [7517]}, ctx, engine.units) == ["0:2"]
    assert matches({"target.race_in": [7517]}, dict(ctx, target=engine.units["0:2"]))
    assert not matches({"target.race_in": [6909]}, dict(ctx, target=engine.units["0:2"]))


def test_psychic_count_lte_enemy_condition_counts_psychic_triggers():
    """「己阵的累计通灵次数少于等于敌阵且大于0」按通灵次数比较，不看消耗的魂数。"""
    owner = make_unit(0, 1, 0, plugins=["词条:命运领域·劫"])
    engine = _engine([owner, make_unit(1, 2, 0)])
    engine.begin()
    ctx = {"team": 0, "owner": engine.units["0:1"], "engine": engine}
    cond = {"team.psychic_count_lte_enemy": True}
    engine.psychic_total[0], engine.psychic_total[1] = 30, 5     # 魂数不参与判断
    assert not matches(cond, ctx)                                 # 己阵 0 次：不满足「大于0」
    engine.unit_counters[("0:1", "通灵次数")] = 1
    engine.unit_counters[("1:2", "通灵次数")] = 2
    assert matches(cond, ctx)
    engine.unit_counters[("0:1", "通灵次数")] = 3
    assert not matches(cond, ctx)


def test_new_effects_validate_and_apply():
    plugin = {
        "id": "测试:新积木", "name": "新积木", "status": "待验证",
        "triggers": [
            {"when": "开战", "target": "自身", "do": [
                {"effect": "加力量", "kind": "抵抗之力", "value": 30},
                {"effect": "按阵营资源减少", "resource": "通灵之魂", "side": "敌阵", "from": "己阵"}]},
            {"when": "完整回合开始", "target": "敌阵生效通灵师", "do": [
                {"effect": "通灵控制状态", "name": "命运渺远", "turns": 3, "turns_step": -1,
                 "turns_min": 0, "stage": "命运渺远阶"}]}]}
    load_plugin(plugin)
    owner = make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}])
    psychic = make_unit(1, 2, 0, hp=10 ** 6, psychic=_psychic())
    engine = _engine([owner, psychic])
    engine.resources[0]["通灵之魂"] = {"value": 7, "max": None}
    engine.resources[1]["通灵之魂"] = {"value": 20, "max": None}
    engine.begin()
    assert engine.powers[("0:1", "抵抗之力")] == 30
    assert engine.resources[1]["通灵之魂"]["value"] == 13
    engine.begin_turn(1)
    # 状态在这个完整回合开始时装好，同一次「完整回合开始」里接着递减 1（计数从 N+1 开始）
    assert engine.statuses.get("1:2", "命运渺远").stacks == 3
    assert engine.counter("0:1", "命运渺远阶") == 1
    engine.begin_turn(1)
    assert engine.statuses.get("1:2", "命运渺远").stacks == 5    # 第二次 N=2：先 +3、再减 1
    with pytest.raises(Exception):
        load_plugin({"id": "测试:坏状态", "name": "坏", "status": "待验证",
                     "triggers": [{"when": "开战", "target": "自身", "do": [
                         {"effect": "通灵控制状态", "name": "未知控制"}]}]})


def test_double_attack_bonus_clause_needs_no_extra_state():
    plugin = _translated("出手后，获得双攻提升20万点", "ultimate")
    assert plugin["triggers"][0]["do"] == [
        {"effect": "属性加成", "stat": "双攻", "value": 200000, "mode": "flat"}]
