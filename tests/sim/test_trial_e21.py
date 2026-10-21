# -*- coding: utf-8 -*-
"""E 系列（2026-10-21）修复规格 A～F 的口径测试。全部使用合成数据。"""
import copy
import os

import pytest

from aoqi_client.panel import parse_base_stats, sacred_plans
from aoqi_sim.assemble import HEAL_BY_CASTER
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import from_report, parse_unit_template
from aoqi_sim.plugins import load_dir, select
from aoqi_sim.rules.target import (POWER_MAX_WHITEBOARD_HINT, WHITEBOARD_POWER_MAX,
                                   pick_by_rule)
from aoqi_sim.sources import detect_trial_template, trial_template_panel
from aoqi_sim.status import Status
from tests.client.test_panel import EQUIP_NAMES, GIFT_NAMES, PROP_NAMES, STAGE, STAR, XML
from tests.client.test_progression import CFG
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 合成配方：模板 5 用金星列（65,67），模板 3 用红星列（70,67），面板因此不同
# 合成配方（PET_CONFIGS 16 列）：0 等级 / 1 天赋 / 5 推荐金星 / 7 推荐红星 / 10 最高元魂 /
# 12 推荐星迹 / 14 源兽神觉满星满阶。模板 5 用金星列、模板 3 用红星列，两套面板因此不同。
RECIPE = ["120", "3#1#1#1#1#1#1#3#2#2#2#2", "", "", "", "65,67", "", "70,67", "",
          "", "615:7#403:1|616:7#404:1", "", "0:1|1:1#357:1:1", "", "1042#1#12", ""]
RACE = 6982


def src_stub():
    return {
        "skills": {}, "cfg": CFG, "base": parse_base_stats(XML, PROP_NAMES),
        "gift_names": GIFT_NAMES, "equip_names": EQUIP_NAMES,
        "star_plans": sacred_plans(STAR), "stage_plans": sacred_plans(STAGE),
        "dictionary": {"%d" % RACE: {"groupRaceId": 0, "legendSkillNo": None}},
        "ideals": {"PET_CONFIGS": {"%d" % RACE: RECIPE}},
        "formations": {},
    }


def fighter(team, fid, max_hp, race=RACE, hp=None):
    return {"team_id": team, "fighter_id": fid, "race_id": race, "name": "试用精灵%s" % race,
            "hp": max_hp if hp is None else hp, "max_hp": max_hp, "vigour": 130,
            "position": {"x": 0, "y": 0}, "raw": {"shp": 0}}


def battle(*fighters):
    return {"battle_id": 9, "raw": {"or": {"team": []}}, "fighters": list(fighters)}


def expected_hp(src, template_id):
    panel = trial_template_panel(src, RACE, template_id)["panel"]
    return panel["生命"]


def panel_keys(panel):
    from aoqi_sim.model import PANEL_KEYS
    return {key: panel[key] for key in PANEL_KEYS if key in panel}


# ---------------------------------------------------------------- A：逐只识别养成模板


def test_detect_trial_template_identifies_three_and_two():
    src = src_stub()
    five, three = expected_hp(src, 5), expected_hp(src, 3)
    assert five != three, "合成配方要能让模板 3 与模板 5 的面板不同"

    by_three = detect_trial_template(src, RACE, three)
    by_five = detect_trial_template(src, RACE, five)
    assert by_three["template"] == 3 and by_three["basis"] == "开战生命一致"
    assert by_three["candidates"] == {"5": five, "3": three, "2": five}
    assert by_five["template"] == 5


def test_detect_trial_template_falls_back_to_five_with_reason():
    src = src_stub()
    result = detect_trial_template(src, RACE, 123456789)
    assert result["template"] == 5
    assert result["basis"] == "都不符，按模板5"


def test_detect_trial_template_allows_hero_hp_difference():
    """算出的开战生命比战报少一份英雄技定值时也算命中（basis 注明）。"""
    src = src_stub()
    result = detect_trial_template(src, RACE, expected_hp(src, 3), {"hero_hp": 50000})
    assert result["template"] == 3
    assert result["basis"] == "开战生命一致（含英雄技定值）"


def test_detect_trial_template_uses_reported_hp_when_max_hp_differs():
    """战报当前生命可能是面板值、生命上限被开战效果单独提高（e5 6567），max_hp 都不中时用当前生命比。"""
    src = src_stub()
    three = expected_hp(src, 3)
    result = detect_trial_template(src, RACE, three + 1_000_000, {"reported_hp": three})
    assert result["template"] == 3
    assert result["basis"] == "开战当前生命一致"


def test_detect_trial_template_finds_one_unloaded_stargod():
    """10-21 7580/7560：模板 3 卸下神圣命魂（70）后开战生命逐位相等；整模板都不中时再试卸 1 颗星神。"""
    # 合成：红星列放两颗加生命的星神（70 神圣命魂、54 命魂），卸下哪颗得到的生命不同，结果唯一
    src = src_stub()
    cfg = copy.deepcopy(CFG)
    cfg.stargod[54] = {"name": "命魂", "levels": {8: {"props": "生命率+0.23", "desc": "增加生命值:23%"}}}
    recipe = list(RECIPE)
    recipe[7] = "70,54"
    src["cfg"] = cfg
    src["ideals"] = {"PET_CONFIGS": {"%d" % RACE: recipe}}
    dropped = trial_template_panel(src, RACE, 3, drop_stargod="70:8")
    assert dropped["codes"]["stargod"] == "54:8"
    target = dropped["panel"]["生命"]
    assert target not in (expected_hp(src, 5), expected_hp(src, 3)), "合成数据要让卸星神后的生命与整模板不同"
    result = detect_trial_template(src, RACE, target)
    assert result["template"] == 3 and result["drop_stargod"] == "70:8"
    assert result["basis"].startswith("开战生命一致（模板3 卸下星神")

    report = battle(fighter(0, 101, target))
    inp, warnings = from_report(src, report, {}, trial=True)
    unit = inp["units"][0]
    assert unit["panel"] == panel_keys(dropped["panel"])
    assert inp["sources"]["trial_template"]["0:101"]["drop_stargod"] == "70:8"
    assert not any("与已实现模板都不符" in warning for warning in warnings)


def test_from_report_trial_rebuilds_panel_and_progressions_by_detected_template():
    src = src_stub()
    report = battle(fighter(0, 101, expected_hp(src, 3)), fighter(1, 102, expected_hp(src, 5)))
    inp, warnings = from_report(src, report, {}, trial=True)

    five = trial_template_panel(src, RACE, 5)
    three = trial_template_panel(src, RACE, 3)
    by_uid = {unit["uid"]: unit for unit in inp["units"]}
    assert by_uid["0:101"]["panel"] == panel_keys(three["panel"])
    assert by_uid["1:102"]["panel"] == panel_keys(five["panel"])
    assert inp["sources"]["trial_template"]["0:101"]["template"] == 3
    assert inp["sources"]["trial_template"]["1:102"]["template"] == 5
    # 识别为模板 3 的单位养成编码也换成模板 3 的
    assert inp["sources"]["trial"]["units"]["0:101"] == "6982"
    assert not any("与已实现模板都不符" in warning for warning in warnings)


def test_from_report_trial_warns_when_no_template_matches():
    src = src_stub()
    report = battle(fighter(0, 101, 123456789))
    inp, warnings = from_report(src, report, {}, trial=True)
    assert any("开战生命 123456789 与已实现模板都不符" in warning for warning in warnings)
    assert inp["sources"]["trial_template"]["0:101"]["basis"] == "都不符，按模板5"


def test_from_report_trial_forced_unit_template_beats_detection():
    src = src_stub()
    report = battle(fighter(0, 101, expected_hp(src, 5)))
    inp, _ = from_report(src, report, {}, trial=True, unit_templates={"0:101": 3})
    assert inp["units"][0]["panel"] == panel_keys(trial_template_panel(src, RACE, 3)["panel"])
    assert inp["sources"]["trial_template"]["0:101"]["basis"] == "命令行指定"


def test_from_report_trial_skips_companions_and_sets_whiteboard_power():
    src = src_stub()
    report = battle(
        fighter(0, 101, expected_hp(src, 5)),
        fighter(0, 102, expected_hp(src, 5), race=166645),
        fighter(1, 103, expected_hp(src, 5), race=166645),
    )
    inp, _ = from_report(src, report, {}, trial=True)
    template_sources = inp["sources"]["trial_template"]
    whiteboard = [unit for unit in inp["units"] if unit["race_id"] == 166645]
    assert whiteboard and all(unit["power_max"] == WHITEBOARD_POWER_MAX for unit in whiteboard)
    # 白板没有养成模板，不参与模板识别
    assert all(unit["uid"] not in template_sources for unit in whiteboard)


def test_parse_unit_template():
    assert parse_unit_template("0:3375=3") == {"uid": "0:3375", "template": 3}
    assert parse_unit_template("1:10002=5") == {"uid": "1:10002", "template": 5}
    with pytest.raises(ValueError):
        parse_unit_template("0:3375")
    with pytest.raises(ValueError):
        parse_unit_template("0:3375=7")


def test_trial_legend_rates_inherits_contract_legend():
    """极 7532 携带五王契约时继承契约天命的「拥有…生命值与生命上限提升」比例。

    依据 e10-a：7532 契约 6790 的天命是 +200%，开战 15,173,696 = 模板 3 面板 4,046,319 ×3 ×1.25。
    """
    from aoqi_sim.inputs import _trial_legend_rates
    src = src_stub()
    src["dictionary"] = {"7532": {"groupRaceId": 0, "legendSkillNo": 927532},
                         "6790": {"groupRaceId": 0, "legendSkillNo": 926790}}
    src["skills"] = {"927532": {"desc": "1.拥有[灵初被动]；"},
                     "926790": {"desc": "1.拥有[灵初被动]；3.拥有生命值和生命值上限提升200%，[生命补给·50%]；"}}
    units = [{"uid": "0:1", "race_id": 7532, "relation": None},
             {"uid": "0:2", "race_id": 6790, "relation": {"kind": "契约", "owner": "0:1"}}]
    rates = _trial_legend_rates(src, units, {7532: 7532, 6790: 6790})
    assert rates["0:1"] == 2.0
    assert rates["0:2"] == 2.0


# ---------------------------------------------------------------- B：毁灭伤害吃最终减伤

COEFFS = {"coeffs": {}}


def _engine(units, **scene):
    engine = Engine(make_input(units, **scene), {})
    engine.begin()
    return engine


def test_destroy_applies_final_down_at_whole_value():
    target = make_unit(1, 2, 0, hp=10 ** 7)
    engine = _engine([make_unit(0, 1, 0), target])
    engine.add_final_down("1:2", 0.18, "神圣守护")
    engine.destroy("0:1", "1:2", 2158038, "测试")
    assert 10 ** 7 - engine.units["1:2"].hp == 1769592


def test_destroy_without_final_down_unchanged():
    target = make_unit(1, 2, 0, hp=10 ** 7)
    engine = _engine([make_unit(0, 1, 0), target])
    engine.destroy("0:1", "1:2", 2158038, "测试")
    assert 10 ** 7 - engine.units["1:2"].hp == 2158038


# ---------------------------------------------------------------- C：死亡复生按给予者面板


def test_revive_by_giver_panel_when_given_by_other():
    """E4：7397 面板 3,875,022 给 7602 的[死亡复生·50%]，复活 1,937,511。"""
    giver = make_unit(0, 1, 0, hp=3875022)
    holder = make_unit(0, 2, 3, hp=3429252)
    engine = _engine([giver, holder, make_unit(1, 3, 0, hp=10 ** 9)])
    with engine._giver_scope("0:1"):
        engine.add_status("0:2", Status("死亡复生", "测试", charges=1, params={"hp_rate": 0.5}), "测试")
    engine.destroy("1:3", "0:2", 10 ** 7, "测试")
    assert engine.units["0:2"].alive
    assert engine.units["0:2"].hp == 1937511


def test_revive_self_given_uses_holder_panel():
    """E3：解神 7546 自己给自己的[死亡复生·50%]按持有者面板。"""
    holder = make_unit(0, 2, 3, hp=3811791)
    engine = _engine([make_unit(0, 1, 0), holder, make_unit(1, 3, 0, hp=10 ** 9)])
    engine.add_status("0:2", Status("死亡复生", "测试", charges=1, params={"hp_rate": 0.5}), "测试")
    engine.destroy("1:3", "0:2", 10 ** 7, "测试")
    assert engine.units["0:2"].hp == 1905895


def test_ares_ultimate_heal_uses_caster_panel():
    """E4：7397 超杀「恢复自身50%基础生命」按施放者（阿瑞斯）面板。

    这条效果在手写精灵插件里（不走子句翻译，assemble.HEAL_BY_CASTER 管不到），
    所以直接检查加载后的插件：回血带 base=owner，灵盾等其他效果不变。
    """
    plugin = load_dir(os.path.join(ROOT, "plugins"))["精灵:7397:阿瑞斯"]
    heals = [effect for trigger in plugin["triggers"] for effect in trigger["do"]
             if effect.get("effect") == "回血"]
    assert heals and all(effect.get("base") == "owner" for effect in heals)
    assert 7397 not in HEAL_BY_CASTER


# ---------------------------------------------------------------- D：变身属性跟随来源

RESTRAINT = {"coeffs": {"27": {"24": 1.0, "25": 1.0}, "25": {"24": 1.5, "27": 1.0},
                        "24": {"27": 1.0}}, "weak": 0, "strong": 0}
NO_CRIT = {"critical": False, "block": False}


def test_begin_morph_keeps_element_by_regression_evidence():
    """E 系列 D：证据只覆盖极的[变身契约]（属性变化走战报 ca），「变身为某单位」（begin_morph）不切属性。

    反证：10-07 奇迹队回归 6658 星冕圣王变身成 7266（27 神无极）后，记录 52–54 受击时战报伤害要求
    它仍是 22 神暗；按来源属性切换会让该场区间命中 95/97 → 92/97。所以这里显式守住「不切属性」，
    6658/7152 待试用确认后再改。
    """
    owner = make_unit(0, 1, 0, element="27")
    source = make_unit(0, 2, 3, element="25")
    engine = _engine([owner, source, make_unit(1, 3, 0, hp=10 ** 7, element="24")])
    engine.begin_morph("0:1", "0:2", "大回合", "测试")
    assert engine.units["0:1"].element == "27"
    engine.end_morph("0:1", "测试")
    assert engine.units["0:1"].element == "27"


def test_transform_contract_element_follows_contract_during_action():
    owner = make_unit(0, 1, 0, element="27")
    contract = make_unit(0, 2, 3, element="25",
                         relation={"kind": "契约", "owner": "0:1"})
    target = make_unit(1, 3, 0, hp=10 ** 7, element="24")
    engine = _engine([owner, contract, target], restraint=RESTRAINT)
    engine.add_status("0:1", Status("变身契约", "测试"), "测试")
    engine.execute(engine.units["0:1"], "normal", engine.units["0:1"].spec["skills"]["normal"],
                   targets=["1:3"], judgments=[dict(NO_CRIT)], extra="连携")
    changes = [event for event in engine.log if event.get("effect") == "属性变化"]
    assert [(event["from"], event["to"]) for event in changes] == [("27", "25"), ("25", "27")]
    assert engine.units["0:1"].element == "27"


# ---------------------------------------------------------------- E：战神不息每大回合 +1、不封顶


def _lei_engine():
    units = [make_unit(0, 1, 0, hp=10 ** 6, normal=3.33, ultimate=6.66, race_id=6986,
                       tags=["龙尊"], handlers=["handler:6986"]),
             make_unit(1, 3, 0, hp=10 ** 9)]
    engine = Engine(make_input(units), {})
    engine.begin()
    return engine


def test_unending_accumulates_every_round_without_cap():
    """E 系列 10-21 之后：e9 实测第 3 大回合以后仍每大回合 +1（原先只加前 3 回合）。"""
    engine = _lei_engine()
    for number in range(1, 6):
        engine.begin_round(number)
        assert engine.counter("0:1", "战神不息") == number
        assert engine.queue.snapshot()[0].count("0:1") == 1 + number
        engine.end_round()


# ---------------------------------------------------------------- F：白板极限战斗力与按战力选人


def test_pick_by_rule_whiteboard_known_power_sorts_below_missing_power():
    enemies = [("1:1", 0), ("1:2", 1)]
    power = {"1:1": WHITEBOARD_POWER_MAX, "1:2": None}
    hints = []
    assert pick_by_rule({"kind": "战力最高"}, 4, enemies, set(), set(), power, set(),
                        report_unsupported=hints.append) == "1:2"
    assert hints == [POWER_MAX_WHITEBOARD_HINT]
    assert pick_by_rule({"kind": "战力最低"}, 4, enemies, set(), set(), power, set()) == "1:1"


def test_pick_by_rule_all_missing_keeps_old_fallback():
    enemies = [("1:1", 0), ("1:2", 1)]
    hints = []
    assert pick_by_rule({"kind": "战力最高"}, 4, enemies, set(), set(), {"1:1": None, "1:2": None},
                        set(), report_unsupported=hints.append) is None
    assert len(hints) == 1


def test_select_prefers_missing_power_over_whiteboard_known_power():
    owner = make_unit(0, 1, 0, job=4)
    whiteboard = make_unit(1, 2, 0, hp=10 ** 9, power_max=WHITEBOARD_POWER_MAX)
    real = make_unit(1, 3, 3, hp=10 ** 9)
    engine = _engine([owner, whiteboard, real])
    ctx = {"team": 0, "owner": engine.units["0:1"], "engine": engine}
    picked = select("敌阵极限战斗力最高神攻或神速优先", {}, ctx, engine.units)
    assert picked == ["1:3"]
