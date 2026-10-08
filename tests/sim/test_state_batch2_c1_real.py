# -*- coding: utf-8 -*-
"""专用状态第 2 批 C1 验收：20 只用「规格附录的真实原文」整段装配，并检查需要的状态/词条/精灵插件
确实挂上或会在运行时发放（对应规格「硬性规则」第 3 条）。

`c1_real_texts.REAL_TEXTS` 与规格附录逐字一致（含换行）。装配走真实入口的取文方式：
普攻/超杀 `skills.parse_skill`、天命整段 `assemble.assemble_unit`。
"""
import pytest

from aoqi_sim.assemble import ENGINE_ENTRIES
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.status import Status
from tests.sim.c1_real_texts import RACES, REAL_TEXTS, attach_real, real_unit
from tests.sim.simbuild import make_input, make_unit

ENTRY_PLUGINS = load_dir("plugins/entries")
ALL_PLUGINS = load_dir("plugins")


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), plugins or dict(ALL_PLUGINS), handlers={},
                    scene_handlers={})
    engine.halt_on_end = False
    return engine


def _ids(unit):
    return [item if isinstance(item, str) else item.get("id") for item in unit["plugins"]]


@pytest.mark.parametrize("race", RACES)
def test_real_text_assembles_without_unmodeled_clause_or_entry(race):
    """附录原文整段装配后，未建模子句与未建模词条都必须为空。"""
    unit = real_unit(race)
    out = attach_real(unit, race, ENTRY_PLUGINS)
    assert out["clauses"] == []
    assert out["entries"] == []


def test_engine_entries_only_holds_engine_managed_entries():
    """本批状态不能靠 ENGINE_ENTRIES 隐藏：它仍只放引擎统一处理的词条。"""
    assert ENGINE_ENTRIES == frozenset(("龙尊觉醒",))
    for name in ("愚者冒险", "天兔猎鹰", "力量试炼", "守护骑士", "渡劫金丹", "回春仙丹",
                 "迷魇缚茧", "炎统之力", "斩神使命", "极光盾", "湮灭龙息", "湮灭龙怒",
                 "天道封魔", "圣冠之力", "因缘果报"):
        assert name not in ENGINE_ENTRIES


@pytest.mark.parametrize("race", RACES)
def test_real_text_plugins_are_valid(race):
    """该精灵挂上的内联译文与精灵插件都能通过插件校验。"""
    unit = real_unit(race)
    attach_real(unit, race, ENTRY_PLUGINS)
    inline = [item for item in unit["plugins"] if isinstance(item, dict) and "plugin" in item]
    assert inline, "该精灵至少应有一个可翻译的内联子句"
    for item in inline:
        load_plugin(item["plugin"])
    assert REAL_TEXTS[race]["legend"]


# ---- 6482 愚者：竞技玩法专属状态与它的开战条件 ----

def test_real_fool_needs_pvp_for_arena_specialization():
    """只有 scene.pvp 为 true 时才发[竞技专精]，随后才谈得上[愚者冒险]。"""
    for pvp, expected in ((False, (False, False)), (True, (True, True))):
        unit = real_unit(6482)
        out = attach_real(unit, 6482, ENTRY_PLUGINS)
        assert out["clauses"] == [] and out["entries"] == []
        assert "词条:愚者冒险" in _ids(unit)
        engine = _engine([unit, make_unit(1, 9, 0)], pvp=pvp)
        engine.begin()
        assert engine.statuses.has("0:6482", "竞技专精") is expected[0]
        assert engine.statuses.has("0:6482", "愚者冒险") is expected[1]


# ---- 6639 天兔座：精英玩法专属状态与它的开战条件 ----

def test_real_rabbit_needs_elite_hunt_for_hunt_specialization():
    """scene.elite_hunt 默认 false：试用、PVE、PVP 都不发[狩猎专精]与[天兔猎鹰]。"""
    for elite, expected in ((False, False), (True, True)):
        unit = real_unit(6639)
        out = attach_real(unit, 6639, ENTRY_PLUGINS)
        assert out["clauses"] == [] and out["entries"] == []
        assert "词条:天兔猎鹰" in _ids(unit)
        engine = _engine([unit, make_unit(1, 9, 0)], elite_hunt=elite)
        engine.begin()
        assert engine.statuses.has("0:6639", "狩猎专精") is expected
        assert engine.statuses.has("0:6639", "天兔猎鹰") is expected


# ---- 6561 夏因：生命比例较低的一位（含契约精灵与死亡单位） ----

def test_real_xiaxin_heals_the_lower_ratio_of_self_and_contract():
    unit = real_unit(6561)
    out = attach_real(unit, 6561, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    contract = make_unit(0, 101, 3, hp=2000)
    contract["relation"] = {"kind": "契约", "owner": "0:6561"}
    engine = _engine([unit, contract, make_unit(1, 9, 0)])
    engine.begin()
    engine.units["0:101"].hp = 100                 # 生命比例 5% < 夏因 100%
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:6561"], target=engine.units["1:9"])
    assert engine.units["0:101"].hp == 100 + 600   # 30% × 被治疗者面板生命 2000
    assert engine.units["0:6561"].hp == 1000


def test_real_xiaxin_contract_heal_revives_the_dead():
    unit = real_unit(6561)
    attach_real(unit, 6561, ENTRY_PLUGINS)
    contract = make_unit(0, 101, 3, hp=2000)
    contract["relation"] = {"kind": "契约", "owner": "0:6561"}
    engine = _engine([unit, contract, make_unit(1, 9, 0)])
    engine.begin()
    engine.units["0:101"].hp = 0
    engine.units["0:101"].alive = False
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:6561"], target=engine.units["1:9"])
    assert engine.units["0:101"].alive and engine.units["0:101"].hp == 600


# ---- 6567 龙炎：两句超杀原文由处理器覆盖（装配处登记，不重复发放） ----

def test_real_6567_ultimate_clauses_are_marked_as_covered_by_the_handler():
    from aoqi_sim.assemble import _handler_covered_clauses
    from aoqi_sim.lingchu_status import spirit_status

    covered = _handler_covered_clauses(6568)
    assert "出手前，获得[瞬杀]（持续1次攻击）" in covered
    assert any(text.startswith("出手后，获得自身100%基础生命值上限的灵盾值、获得[集中·全体]")
               for text in covered)
    unit = real_unit(6567)
    out = attach_real(unit, 6567, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:力量试炼" in _ids(unit)
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    assert engine.statuses.has("0:6567", "力量试炼")

    # 真实入口：6567 与 6568 同本体同原文时走 6568 的处理器，超杀两句由处理器覆盖、不计未建模
    texts = {race: (REAL_TEXTS[6567]["legend"], REAL_TEXTS[6567]["normal"],
                    REAL_TEXTS[6567]["ultimate"]) for race in (6567, 6568)}
    spirit = {"race_id": 6567, "name": "炽狱狂神·龙炎", "quality": "S", "skills": [
        {"category": "普通技", "desc": REAL_TEXTS[6567]["normal"]},
        {"category": "超杀技", "desc": REAL_TEXTS[6567]["ultimate"]},
        {"category": "神运技", "desc": REAL_TEXTS[6567]["legend"]}]}
    status = spirit_status(spirit, set(ENTRY_PLUGINS), (6568,), {6567: 6568, 6568: 6568},
                           texts_of=lambda race: texts[race])
    assert status["handler_race_id"] == 6568
    assert status["clauses"] == [] and status["entries"] == []
    assert status["state"] == "已覆盖"


# ---- 6618 阿洛伊斯：站位最后的 4 位神平衡精灵 ----

def test_real_alois_grants_back_line_balance_spirits_and_removes_on_low_hp():
    unit = real_unit(6618)
    out = attach_real(unit, 6618, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    allies = [make_unit(0, 100 + index, slot, job=23)
              for index, slot in enumerate((3, 6, 4, 7, 1))]
    for ally in allies:
        ally["panel"]["强化之力"] = 100
    engine = _engine([unit] + allies + [make_unit(1, 9, 0)])
    engine.begin()
    boosted = [ally for ally in allies if engine.statuses.has(ally["uid"], "伤害提升")]
    assert [ally["slot"] for ally in boosted] == [3, 6, 4, 7]      # 纵深大的 4 位（不含持有者、不含站位最前的）
    assert engine.powers[("0:100", "强化之力")] == 12              # 每位各付 88 点
    assert engine.powers[("0:104", "强化之力")] == 100             # 没被选中的不付费
    assert not engine.statuses.has("0:6618", "伤害提升")

    engine.units["0:6618"].hp = 100                               # 生命比例 10% < 30%
    engine.fire("受击后", actor=engine.units["1:9"], target=engine.units["0:6618"],
                event_damage=1, event_hit={})
    assert all(not engine.statuses.has(ally["uid"], "伤害提升") for ally in allies)


# ---- 6641 我自不动：献祭[葬神不息]换[命尽无常]的灵盾 ----

def test_real_budong_sacrifices_the_marked_spirits_for_shields():
    unit = real_unit(6641)
    out = attach_real(unit, 6641, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "精灵:6641:葬神不息" in _ids(unit)
    assert "词条:葬神不息" in _ids(unit) and "词条:命尽无常" in _ids(unit)
    source = make_unit(0, 101, 3, hp=10000)
    receiver = make_unit(0, 102, 4, hp=10000)
    engine = _engine([unit, source, receiver, make_unit(1, 9, 0)])
    engine.begin()
    engine.add_status("0:101", Status("葬神不息", "测试", tags=("灵初", "正面")), "测试")
    engine.add_status("0:102", Status("命尽无常", "测试", tags=("灵初", "正面")), "测试")
    engine.fire("出手结算后", actor=engine.units["0:6641"], target=None)
    assert engine.units["0:101"].hp == 1                # 献祭不致死
    assert engine.units["0:102"].shield == 9999         # 等量灵盾（只有 1 位接收者）


# ---- 6692 嬴政：同站位对象优先 ----

def test_real_yingzheng_debuffs_the_same_slot_enemy():
    unit = real_unit(6692)
    out = attach_real(unit, 6692, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    same = make_unit(1, 201, 0)
    other = make_unit(1, 202, 4)
    engine = _engine([unit, make_unit(0, 9, 4), same, other])
    engine.begin()
    names = [status.name for status in engine.statuses.all("1:201")]
    assert "集中·全体" in names and "疗愈衰减" in names and "受伤提升" in names
    assert engine.statuses.all("1:202") == []


# ---- 6780 妮卡：[守护骑士]与「每有1位存活」的份数 ----

def test_real_nika_grants_guardians_and_counts_them():
    unit = real_unit(6780)
    out = attach_real(unit, 6780, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "精灵:6780:守护骑士" in _ids(unit)
    front_row0 = make_unit(0, 101, 3)
    front_row1 = make_unit(0, 102, 1)
    second_row0 = make_unit(0, 103, 6)
    engine = _engine([unit, front_row0, front_row1, second_row0, make_unit(1, 9, 0)])
    engine.begin()
    engine.begin_round(1)                                  # 「大回合开始时」发[守护骑士]
    assert engine.statuses.has("0:101", "守护骑士")
    assert engine.statuses.has("0:102", "守护骑士")
    assert not engine.statuses.has("0:6780", "守护骑士")     # 不含自己
    assert not engine.statuses.has("0:103", "守护骑士")      # 不是本横排首位
    engine.fire("出手前", actor=engine.units["0:6780"], target=engine.units["1:9"])
    values = sorted(status.params["value"] for status in engine.statuses.get_all("0:6780", "固伤提升"))
    assert values == [1200.0, 2000.0, 2000.0]              # 天命 1200 + 2 位持有者各一份 2000


# ---- 6789 满月：[因缘果报]、死亡奖励与条件改参数 ----

def test_real_manyue_grants_yinyuan_and_uses_conditional_params():
    unit = real_unit(6789)
    out = attach_real(unit, 6789, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "精灵:6789:因缘果报" in _ids(unit)
    jinyu = make_unit(0, 6547, 3, race_id=6547, base_race_id=6547)
    other = make_unit(0, 102, 1)
    engine = _engine([unit, jinyu, other, make_unit(1, 9, 0)], seed=0)
    engine.begin()
    assert engine.statuses.has("0:6547", "因缘果报")        # 灵初金玉按本体 raceId 命中
    assert not engine.statuses.has("0:102", "因缘果报")

    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:6789"], target=engine.units["1:9"])
    values = [status.params["value"] for status in engine.statuses.get_all("0:6789", "暴击蓄力")]
    assert values == [0.5]                                  # 还有人持有[因缘果报]：按基础值 50%

    engine.units["0:6547"].alive = False
    engine.fire("首次死亡", actor=engine.units["1:9"], target=engine.units["0:6547"])
    assert engine.counter("0:6789", "因缘之力") == 1
    engine.statuses.remove("0:6789", "暴击蓄力")
    engine.fire("出手前", actor=engine.units["0:6789"], target=engine.units["1:9"])
    values = [status.params["value"] for status in engine.statuses.get_all("0:6789", "暴击蓄力")]
    assert 1.0 in values                                    # 持有者全死：这一份强化至 100%


# ---- 6845 女皇：[圣冠之力]点数与「每有1位攻击目标」 ----

def test_real_empress_collects_crown_power_and_drains_souls_per_target():
    unit = real_unit(6845)
    out = attach_real(unit, 6845, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "精灵:6845:圣冠之力" in _ids(unit) and "词条:圣冠之力" in _ids(unit)
    foe_a, foe_b = make_unit(1, 201, 0), make_unit(1, 202, 4)
    engine = _engine([unit, foe_a, foe_b], pvp=True)
    engine.begin()
    for target in (foe_a, foe_b, foe_b):                    # 每位精灵只触发一次
        engine.fire("受击后", actor=engine.units["0:6845"], target=engine.units[target["uid"]],
                    event_damage=1, event_hit={})
    assert engine.statuses.get("0:6845", "圣冠之力").stacks == 2
    engine.resources[1]["通灵之魂"] = {"value": 10, "max": None}
    engine.current_kind = "ultimate"
    engine.current_targets = ["1:201", "1:202"]
    engine.fire("出手结算后", actor=engine.units["0:6845"], target=engine.units["1:201"])
    assert engine.resources[1]["通灵之魂"]["value"] == 6     # 每位攻击目标 2 点


# ---- 6847 次元龙：连续出手 2 次与[炎统之力] ----

def test_real_dimensional_dragon_has_repeat_and_fire_power():
    unit = real_unit(6847)
    out = attach_real(unit, 6847, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert unit["skills"]["normal"]["repeat"] == 2
    assert "词条:炎统之力" in _ids(unit)


# ---- 6917 弥梦离：闪避灵力够时给赋能目标[连携] ----

def test_real_mimengli_gives_link_to_element_target_with_enough_dodge_power():
    unit = real_unit(6917)
    out = attach_real(unit, 6917, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    target = make_unit(0, 101, 3)
    battle = make_input([unit, target, make_unit(1, 9, 0)])
    battle["sources"] = {"formation_code": {
        "element_skills": [{"caster_uid": "0:6917", "target_uid": "0:101"}]}}
    engine = Engine(battle, dict(ALL_PLUGINS), handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:6917"], target=engine.units["1:9"])
    assert not engine.statuses.has("0:101", "待发连携")      # 闪避灵力 0 < 400
    engine.resources[0]["闪避灵力"] = {"value": 500, "max": None}
    engine.fire("出手前", actor=engine.units["0:6917"], target=engine.units["1:9"])
    assert engine.statuses.has("0:101", "待发连携")


# ---- 6940 维蕾塔：[迷魇缚茧]、闪避灵力与累计气势 ----

def test_real_viletta_gains_cocoon_and_vigour_per_damage():
    unit = real_unit(6940)
    out = attach_real(unit, 6940, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:迷魇缚茧" in _ids(unit)
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:6940"], target=engine.units["1:9"])
    assert engine.statuses.has("0:6940", "迷魇缚茧")
    assert engine.resources[0]["闪避灵力"]["value"] == 300
    engine.fire("受击后", actor=engine.units["1:9"], target=engine.units["0:6940"],
                event_damage=10, event_hit={"multiplier": 2.5})
    assert engine.units["0:6940"].vigour == 50 + 35 * 2      # 每 100% 攻击伤害 35 点气势


# ---- 6988 L 女士：[斩神使命]与「次数耗尽」的倍率强化 ----

def test_real_lady_gets_three_mission_charges_and_boosts_when_exhausted():
    unit = real_unit(6988)
    out = attach_real(unit, 6988, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:斩神使命" in _ids(unit)
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    assert engine.statuses.get("0:6988", "斩神使命").charges == 3
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:6988"], target=engine.units["1:9"])
    assert engine.units["0:6988"].active_multiplier == 0.0   # 还有次数：不强化
    engine.statuses.remove("0:6988", "斩神使命")
    engine.fire("出手前", actor=engine.units["0:6988"], target=engine.units["1:9"])
    assert engine.units["0:6988"].active_multiplier == 3.0   # 300% → 600%


# ---- 6995 药郎：两份[渡劫金丹]与两份[回春仙丹] ----

def test_real_apothecary_gains_two_pills_each():
    unit = real_unit(6995)
    out = attach_real(unit, 6995, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:渡劫金丹" in _ids(unit) and "词条:回春仙丹" in _ids(unit)
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:6995"], target=engine.units["1:9"])
    assert engine.statuses.get("0:6995", "渡劫金丹").charges == 2
    assert engine.statuses.get("0:6995", "渡劫金丹").duration == {"unit": "对方完整回合", "left": 3}
    assert engine.statuses.get("0:6995", "回春仙丹").charges == 2
    assert engine.statuses.has("0:6995", "集中·全体")


# ---- 7006 以撒：复活生命上限最高且死亡的精灵 ----

def test_real_isaac_revives_the_dead_with_highest_max_hp():
    unit = real_unit(7006)
    out = attach_real(unit, 7006, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    dead = make_unit(0, 101, 3, hp=10000)
    small = make_unit(0, 102, 1, hp=5000)
    engine = _engine([unit, dead, small, make_unit(1, 9, 0)])
    engine.begin()
    engine.units["0:101"].hp = 0
    engine.units["0:101"].alive = False
    engine.units["0:101"].died_once = True
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7006"], target=engine.units["1:9"])
    assert engine.units["0:101"].alive and engine.units["0:101"].hp == 7500
    assert engine.statuses.has("0:7006", "免疫")


# ---- 7009 帝皇侠：[天道封魔]按神属性组发给自己与下一位队友 ----

def test_real_emperor_grants_heaven_seal_by_element_group():
    unit = real_unit(7009)
    out = attach_real(unit, 7009, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "精灵:7009:天道封魔" in _ids(unit) and "词条:天道封魔" in _ids(unit)
    fire_ally = make_unit(0, 101, 3)
    fire_ally["element"] = "23"
    grass_ally = make_unit(0, 102, 4)
    grass_ally["element"] = "21"
    dark_ally = make_unit(0, 103, 5)
    dark_ally["element"] = "24"
    plain = make_unit(0, 104, 6)
    plain["element"] = "22"
    engine = _engine([unit, fire_ally, grass_ally, dark_ally, plain, make_unit(1, 9, 0)])
    engine.begin()
    engine.begin_round(1)                                   # 「下1位出手」读的是本大回合的出手队列
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:7009"], target=engine.units["1:9"])
    for uid in ("0:7009", "0:101", "0:102", "0:103"):
        assert engine.statuses.has(uid, "天道封魔"), uid
    assert not engine.statuses.has("0:104", "天道封魔")     # 神水不在任何一组里


# ---- 7134 龙尊：按无法行动数量发[全伤提升·3500] ----

def test_real_dragon_lord_counts_no_action_enemies():
    unit = real_unit(7134)
    out = attach_real(unit, 7134, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:湮灭龙息" in _ids(unit) and "词条:湮灭龙怒" in _ids(unit)
    foes = [make_unit(1, index, index) for index in range(3)]
    engine = _engine([unit] + foes + [make_unit(1, 9, 5)])
    engine.begin()
    engine.begin_round(1)
    for foe in foes[:2]:
        engine.add_status(foe["uid"], Status("灵力枷锁", "测试", tags=("灵初", "负面")), "测试")
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:7134"], target=engine.units["1:0"])
    gained = [status.params["value"] for status in engine.statuses.get_all("0:7134", "全伤提升")]
    assert sorted(gained) == [0.0, 3500.0, 3500.0]          # 天命面板值 0 + 2 位无法行动各一份


# ---- 6802 星格 / 7056 诺雅：技能骨架 ----

def test_real_star_grid_row_attack_and_third_target_timing():
    unit = real_unit(6802)
    out = attach_real(unit, 6802, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert unit["skills"]["normal"]["count"] == 2
    assert unit["skills"]["normal"]["multiplier"] == 1.0     # 每位各 100%，不是合计平分
    assert unit["skills"]["normal"]["target_rule"] == {"kind": "横排"}
    inline = [item for item in unit["plugins"]
              if isinstance(item, dict) and "plugin" in item and "ultimate" in item["id"]]
    trigger = inline[0]["plugin"]["triggers"][0]
    assert trigger["when"] == "攻击前"
    assert trigger["if"]["event.distinct_index_eq"] == 3
    assert "event.target_count_gte" not in trigger["if"]


def test_real_noya_attacks_the_last_enemy():
    unit = real_unit(7056)
    out = attach_real(unit, 7056, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert unit["skills"]["normal"]["target_rule"] == {"kind": "敌阵最后"}
    assert unit["skills"]["ultimate"]["target_rule"] == {"kind": "敌阵最后"}
