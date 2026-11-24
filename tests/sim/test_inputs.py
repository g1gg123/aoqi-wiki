import json
import os
import types

import pytest

from aoqi_client.panel import parse_base_stats, sacred_plans
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import (from_report, hero_entry, lineup_from_input, load_lineup, save_lineup,
                             skill_entry, slot_from_xy, from_formation)
from aoqi_sim.model import TARGET_RULE_KINDS, normalize_input
from tests.client.test_panel import EQUIP_NAMES, GIFT_NAMES, PROP_NAMES, STAGE, STAR, XML
from tests.client.test_progression import CFG, RAW

HERO_DESC = "属性效果：己阵精灵增加全属性25000点、生命50000点，伤害提升25%，受伤减少20%；"
SKILLS = {"306260": {"name": "彗矢天狩", "desc": HERO_DESC},
          "106982": {"name": "普攻", "desc": "攻击1位精灵，造成100%伤害"},
          "206982": {"name": "超杀", "desc": "攻击1位精灵，造成200%伤害"},
          "100713": {"name": "疾风", "desc": "冲天疾风破"}}
# 技能条目上的官方分类元数据键（常规技能位与 skill_book 共用同一套，见 protocol.skill_kind_fields）
CLASS_KEYS = ("kind_hint", "kind_source", "kind_conflict", "skill_class", "skill_class_source",
              "legacy_kind", "attack_range", "attack_range_source", "damage_kind",
              "damage_kind_source", "skill_base_type", "official_skill_type", "official_ft",
              "official_boss_skill", "class_missing", "class_unknown", "class_diagnostics")


def bare(entry):
    """只保留旧口径的四个键，便于继续用字面量断言引擎执行字段没变。"""
    return {k: v for k, v in entry.items() if k not in CLASS_KEYS}


def test_classification_without_the_table_falls_back_and_says_so():
    """没有官方分类表时：回退技能号首位启发式，逐项写明兜底来源（U05/U06）。"""
    entry = skill_entry(src_stub(), "206982")
    assert entry["kind_hint"] == "ultimate" and entry["legacy_kind"] == "ultimate"
    assert entry["kind_conflict"] is False and entry["skill_class"] is None
    assert entry["skill_class_source"] is None
    assert entry["attack_range"] is None and entry["damage_kind"] is None
    assert entry["class_diagnostics"] == ["缺少 SkillDescConfigXML 分类表：按旧输入行为处理"]
    assert sorted(CLASS_KEYS) == sorted(set(entry) - {"id", "multiplier", "count", "clauses"})


def src_stub():
    return {"skills": SKILLS, "cfg": CFG, "base": parse_base_stats(XML, PROP_NAMES), "gift_names": GIFT_NAMES,
            "equip_names": EQUIP_NAMES, "star_plans": sacred_plans(STAR), "stage_plans": sacred_plans(STAGE)}


def fighter(team, fid, x, y, hp, nskill, uskills, shp=0.0):
    return {"team_id": team, "fighter_id": fid, "race_id": 6982, "name": "单位%s" % fid, "hp": hp, "max_hp": hp,
            "vigour": 150, "position": {"x": x, "y": y},
            "raw": {"nskill": nskill, "uskills": uskills, "shp": shp}}


def battle():
    return {"battle_id": 1, "raw": {"or": {"team": [{"id": 0, "players": [{"hs": 306260}]},
                                                    {"id": 1, "players": [{"hs": 0}]}]}},
            "fighters": [fighter(0, 2102, 0, 0, 4511586.0, 106982, "206982"),
                         fighter(1, 5, 1, 2, 12050000.0, 100713, "200713,200714", shp=800000.0)]}


def test_slot_from_xy_matches_formation_ps():
    # 合成阵型中，ps 第 n 项对应的战报坐标满足 n = y*3 + x
    assert [slot_from_xy(x, y) for x, y in [(0, 0), (2, 0), (0, 1), (1, 1), (2, 1), (0, 2), (1, 2), (2, 2)]] == \
        [0, 2, 3, 4, 5, 6, 7, 8]


def test_skill_and_hero_entries():
    src = src_stub()
    assert bare(skill_entry(src, "206982")) == {"id": 206982, "multiplier": 2.0, "count": 1, "clauses": []}
    assert bare(skill_entry(src, "200713,200714")) == {"id": 200713, "multiplier": None, "count": 1,
                                                       "clauses": []}
    assert skill_entry(src, 0) == {"id": None, "multiplier": None, "count": 1, "clauses": []}
    assert hero_entry(src, 306260) == {"skill_id": 306260, "stats": 25000, "hp": 50000, "damage_up": 0.25,
                                       "damage_taken_down": 0.2, "parsed": True}
    assert hero_entry(src, 0) is None
    assert hero_entry(src, 999)["parsed"] is False


def test_skill_entry_includes_total_multiplier_metadata():
    src = {"skills": dict(SKILLS)}
    src["skills"]["207111"] = {"name": "合计伤害", "desc": "攻击3位精灵，合计造成900%攻击伤害"}

    assert bare(skill_entry(src, "207111")) == {
        "id": 207111, "multiplier": 3.0, "split_total": 9.0, "count": 3, "clauses": []}


def test_skill_entry_uses_main_attack_multiplier_with_later_total_clause():
    desc = ("攻击1位精灵，造成300%攻击伤害；"
            "出手后，令目标所在横排精灵合计受到自身300%双攻最大值的毁灭伤害")
    src = {"skills": {"207259": {"name": "璨金超杀", "desc": desc}}}
    entry = skill_entry(src, "207259")
    assert entry["id"] == 207259
    assert entry["multiplier"] == 3.0
    assert "split_total" not in entry
    assert any("合计" in clause for clause in entry["clauses"])


def test_skill_entry_copies_target_rule():
    src = {"skills": {"209001": {"name": "指定目标", "desc":
            "优先攻击敌阵极限战斗力最高的1位精灵，造成200%攻击伤害"}}}
    assert bare(skill_entry(src, "209001")) == {
        "id": 209001, "multiplier": 2.0, "count": 1, "clauses": [],
        "target_rule": {"kind": "战力最高"}}
    # 分类只作元数据：不产生目标规则，也不改倍率（U07）
    official = {"209001": {"id": 209001, "attackType": "近身", "bossSkill": 1, "ft": "伤害",
                           "skillBaseType": "超杀技", "skillType": "超魔攻"}}
    entry = skill_entry({"skills": src["skills"], "skill_class": official}, "209001")
    assert entry["target_rule"] == {"kind": "战力最高"} and entry["multiplier"] == 2.0
    assert entry["attack_range"] == "近身" and entry["damage_kind"] == "magic"
    assert entry["kind_hint"] == "ultimate" and entry["skill_class"] == official["209001"]


def test_skill_entry_marks_row_total_attack_as_horizontal():
    """装配链（`skill_entry`）里 206581 这类「攻击1横排N位精灵，合计造成X%」要带横排规则。

    官方原文 `SkillConfigSimple9999.as:4823-4825`（我自不休 6581 的超杀 206581）：
    「攻击1横排2位精灵，合计造成600%攻击伤害」⇒ 装配后 count=2、合计 600% 分摊到 2 位
    （每位 300%）、`target_rule = {"kind": "横排"}`。缺这条规则时会退化成默认选目标，
    正是第二十轮桶 A 的 `nmn-vs-sbn` #19 与 `尼莫妮vs女帝` #18。
    """
    desc = ("出手前，若自身有[龙尊权能]状态，则变为克制首位攻击目标的属性；\n"
            "攻击1横排2位精灵，合计造成600%攻击伤害")
    entry = skill_entry({"skills": {"206581": {"name": "万命归天吾执衡", "desc": desc}}}, "206581")
    assert entry["id"] == 206581
    assert entry["count"] == 2
    assert entry["multiplier"] == 3.0 and entry["split_total"] == 6.0
    assert entry["target_rule"] == {"kind": "横排"}
    assert entry["clauses"] == ["出手前，若自身有[龙尊权能]状态，则变为克制首位攻击目标的属性"]
    # 这个 kind 早在「攻击1横排N位精灵，造成X%伤害」（6802 星格）里就登记进输入校验白名单，
    # 装配出的条目能直接过校验（2026-11 纵列曾因漏登记导致整份输入加载失败）
    assert "横排" in TARGET_RULE_KINDS


def test_skill_entry_no_attack_keeps_multiplier_unknown():
    from aoqi_sim.skills import parse_skill

    desc = "辅助己阵所有精灵，获得[圣魔护佑]"
    assert parse_skill(desc)["attack"]["no_attack"] is True
    src = {"skills": {"206853": {"name": "辅助技", "desc": desc}}}
    entry = skill_entry(src, "206853")
    assert entry["multiplier"] is None


def test_skill_book_collects_ids_in_order_and_infers_kind():
    from aoqi_sim.inputs import skill_book_from_report

    source = {"team_id": 0, "fighter_id": 2102}
    report = {"actions": [
        {"kind": "skill", "source": source, "skill_id": sid}
        for sid in (206982, 106982, 206982, 306260, 100713)
    ] + [{"kind": "skill", "skill_id": 999},
         {"kind": "skill", "source": source},
         {"kind": "virtual", "source": source, "skill_id": 888},
         {"kind": "skill", "source": {"team_id": 1, "fighter_id": 2102}, "skill_id": 106982}]}
    book = skill_book_from_report({"skills": SKILLS}, report)
    assert list(book["0:2102"]) == ["206982", "106982", "306260", "100713"]
    assert [e["kind_hint"] for e in book["0:2102"].values()] == ["ultimate", "normal", None, "normal"]
    # 缺官方分类表（SkillDescConfigXML）时沿用旧启发式，并标明来源（T09）
    assert [e["kind_source"] for e in book["0:2102"].values()] == \
        ["技能号首位启发式（官方分类里没有该技能）", "技能号首位启发式（官方分类里没有该技能）",
         "类别未确定", "技能号首位启发式（官方分类里没有该技能）"]
    assert all(e["skill_class"] is None for e in book["0:2102"].values())
    base = dict(skill_entry({"skills": SKILLS}, 206982), kind_hint="ultimate")
    assert {k: book["0:2102"]["206982"][k] for k in base} == base
    assert book["0:2102"]["100713"]["multiplier"] is None
    assert list(book["1:2102"]) == ["106982"]
    assert skill_book_from_report({}, {}) == {}


def test_from_report_excludes_catalog_skills_and_keeps_enemy_book():
    report = battle()
    report["actions"] = [{"kind": "skill", "source": {"team_id": team, "fighter_id": fid}, "skill_id": sid}
                         for team, fid, sid in [(0, 2102, 106982), (0, 2102, 206982),
                                                (0, 2102, 106551), (1, 5, 206634)]]
    inp, _ = from_report(src_stub(), report, {})
    assert list(inp["units"][0]["skill_book"]) == ["106551"]
    lineup = lineup_from_input(inp)
    assert lineup["units"][0]["skill_book"] == inp["units"][1]["skill_book"]
    src = dict(src_stub(), dictionary=DICTIONARY)
    formed, _ = from_formation(src, CODE, ROSTER, lineup)
    assert all("skill_book" not in u for u in formed["units"] if u["team"] == 0)
    assert formed["units"][-1]["skill_book"] == lineup["units"][0]["skill_book"]
    report["fighters"][0]["raw"].update(nskill=None, uskills=None)
    inp, _ = from_report(src_stub(), report, {})
    assert list(inp["units"][0]["skill_book"]) == ["106982", "206982", "106551"]


def test_from_report_builds_valid_input_with_recomputed_panel():
    raw = dict(RAW, ip="120#0#0#0#0#0#0#120#100#100#100#100", lv=120, r=6982)
    inp, warnings = from_report(src_stub(), battle(), {2102: raw})
    out, _ = normalize_input(inp)
    me, boss = out["units"]
    assert me["uid"] == "0:2102" and me["slot"] == 0 and me["panel"]["生命"] == 4461586
    assert bare(me["skills"]["ultimate"]) == {"id": 206982, "multiplier": 2.0, "count": 1, "clauses": []}
    assert me["skills"]["ultimate"]["kind_hint"] == "ultimate"
    assert me["skills"]["ultimate"]["class_diagnostics"][0].startswith("缺少 SkillDescConfigXML")
    assert boss["slot"] == 7 and boss["panel"] is None and boss["initial"]["shield"] == 800000.0
    assert out["heroes"]["0"]["stats"] == 25000 and out["heroes"]["1"] is None
    assert warnings == ["我方元能技未提供（战报不记录），如有请用 --element-skill 指定",
                       "队 1 单位 5（单位5）没有面板，涉及它的伤害将标记为不支持"]
    assert out["sources"]["kind"] == "report"
    assert out["scene"]["restraint"] is None and out["units"][0]["element"] is None
    # 只有「战斗效果」且未建模的养成条目记名：面板条目（属性已计入面板）与无效果条目不记
    assert out["sources"]["unmodeled"]["0:2102"] == {
        "race_id": 6982, "name": "单位2102", "clauses": [],
        "entries": ["星神：气贯星河（8级）", "星神：天煞孤星（8级）",
                    "元魂：通灵师元魂-减伤速度（专属）"]}


def test_from_report_writes_power_max_and_stargods():
    raw = dict(RAW, ip="120#0#0#0#0#0#0#120#100#100#100#100", lv=120, r=6982, xzdl=30400,
               sgs="66:8:66#69:8:69")
    # 只按「插件目录里已建模的条目」判定：这里 66 已建模，桩目录里没有 69，所以 69 按未建模记名
    inp, _ = from_report(src_stub(), battle(), {2102: raw}, plugins={"星神:气贯星河": STAR_PLUGINS["星神:气贯星河"]})
    me, boss = inp["units"]
    assert me["power_max"] == 30400                                   # 极限战斗力写进我方单位
    # 参数按该等级的说明取值：8 级额外获得 20 点气势
    assert me["plugins"] == [{"id": "星神:气贯星河", "params": {"gain": 20.0}}]
    assert inp["sources"]["unmodeled"]["0:2102"]["entries"] == [
        "星神：天煞孤星（8级）", "元魂：通灵师元魂-减伤速度（专属）"]
    assert "power_max" not in boss and boss["plugins"] == []          # 敌方不写
    assert normalize_input(inp)[0]["units"][0]["power_max"] == 30400   # 新增字段不影响输入校验


def test_from_report_power_max_must_be_numeric():
    raw = dict(RAW, ip="120#0#0#0#0#0#0#120#100#100#100#100", lv=120, r=6982, xzdl="30400")
    inp, _ = from_report(src_stub(), battle(), {2102: raw})
    assert inp["units"][0]["power_max"] == 30400                      # 能转成数值的字符串也写入
    inp, _ = from_report(src_stub(), battle(), {2102: dict(raw, xzdl="null")})
    assert "power_max" not in inp["units"][0]


def test_from_report_attaches_handler_and_lists_unmodeled():
    src = dict(src_stub(), dictionary={"6982": {"legendSkillNo": "906982"}},
               skills=dict(SKILLS, **{"906982": {"name": "天命", "desc": "1.拥有[灵初被动]和[龙尊觉醒]； 2.进入战斗时获得[战意]"}}))
    report = battle()
    report["fighters"][1]["race_id"] = 7560   # 敌方换成没有处理器的种族：用来核对「非处理器单位不写空字段」
    inp, _ = from_report(src, report, {}, entry_ids={"词条:灵初被动"}, handler_races={6982})
    me = inp["units"][0]
    assert me["handlers"] == ["handler:6982"] and me["plugins"] == ["词条:灵初被动"]
    assert "龙尊" in me["tags"]
    assert inp["sources"]["unmodeled"]["0:2102"]["entries"] == []
    assert inp["sources"]["unmodeled"]["0:2102"]["clauses"] == []         # 天命技其余子句由处理器负责
    audit = inp["sources"]["unmodeled"]["0:2102"]
    assert audit["handler_race_id"] == 6982
    assert audit["handler_covered"] == []
    assert audit["handler_unaudited"] == ["进入战斗时获得[战意]"]
    boss_audit = inp["sources"]["unmodeled"]["1:5"]
    assert "handler_race_id" not in boss_audit
    assert "handler_covered" not in boss_audit
    assert "handler_unaudited" not in boss_audit


def test_from_report_persists_handler_audit_per_unit():
    """两只单位都有处理器时各写一份审计字段：清单必须逐单位独立，不能跨单位累积（R5 回归锁）。"""
    src = dict(src_stub(), dictionary={"6982": {"legendSkillNo": "906982"}},
               skills=dict(SKILLS, **{"906982": {"name": "天命", "desc": "1.拥有[灵初被动]和[龙尊觉醒]； 2.进入战斗时获得[战意]"}}))
    inp, _ = from_report(src, battle(), {}, entry_ids={"词条:灵初被动"}, handler_races={6982})
    me = inp["sources"]["unmodeled"]["0:2102"]
    boss = inp["sources"]["unmodeled"]["1:5"]     # 本 fixture 两只单位都是 race 6982，各自配到了处理器
    for audit in (me, boss):
        assert audit["handler_race_id"] == 6982
        assert audit["handler_covered"] == []
        assert audit["handler_unaudited"] == ["进入战斗时获得[战意]"]
    # 共用同一个 list 时第二只单位会累积成两条，对象身份也一并锁住
    assert me["handler_unaudited"] is not boss["handler_unaudited"]


def test_from_report_uses_enemy_panel_override():
    panel = {"生命": 3000000, "速度": 1500, "超物攻": 900000, "超魔攻": 1, "超物防": 400000, "超魔防": 300000}
    inp, warnings = from_report(src_stub(), battle(), {}, enemy_panel_overrides={"5": panel})
    assert inp["units"][1]["panel"] == panel and inp["units"][0]["panel"] is None


def test_from_report_carries_elements_restraint_and_stage_40130(monkeypatch):
    import aoqi_sim.inputs as input_module

    src = dict(src_stub(), restraint={"coeffs": {"21": {"22": 1.5}}, "weak": 0.8, "strong": 1.2},
               dictionary={"6982": {"attributes": "25"}})
    panel = {"生命": 1000000, "速度": 100, "超物攻": 1, "超魔攻": 1, "超物防": 70000, "超魔防": 80000}
    monkeypatch.setattr(input_module, "enemy_panels", lambda *_: (
        {5: {"panel": panel, "stage": {"双防降低定值": 30000}, "unknown_buffs": []}}, {}, []))
    report = battle()
    report["fighters"][0]["raw"]["attr"] = "21"
    report["fighters"][1]["raw"]["attr"] = "22"
    inp, _ = from_report(src, report, {}, formation_id=1)
    assert inp["scene"]["restraint"] == src["restraint"]
    assert [unit["element"] for unit in inp["units"]] == ["21", "22"]
    enemy = inp["units"][1]
    assert len(enemy["plugins"]) == 1
    engine = Engine(inp, {}, handlers={}, scene_handlers={})
    engine.begin()
    assert engine.units["1:5"].stat("超物防") == 40000
    assert engine.units["1:5"].stat("超魔防") == 50000


def test_from_report_assembles_enemy_progressions_and_elements(monkeypatch):
    import aoqi_sim.inputs as input_module

    cfg = types.SimpleNamespace(
        stargod={77: {"name": "诛敌不息", "levels": {8: {"desc": "增加攻击伤害:8%-20%", "props": "null"}}}},
        astrolabe={},
        badge={403: {"name": "通灵师元魂-减伤速度", "type": 1, "effect": "减伤+5%，速度+10",
                     "props": "速度+10", "levels": {}}},
    )
    src = dict(src_stub(), cfg=cfg, dictionary={"6982": {"legendSkillNo": None}})
    panel = {"生命": 1000000, "速度": 100, "超物攻": 1000, "超魔攻": 100,
             "超物防": 700, "超魔防": 800}
    monkeypatch.setattr(input_module, "enemy_panels", lambda *_: (
        {5: {"panel": panel, "stage": {}, "codes": {"stargod": "77:8:77", "badge": "403:1",
                                                          "astrolabe": ""}},
         6: {"panel": panel, "stage": {}, "codes": {}}},
        {"transformSkill": "507396&2:0"}, []))
    report = battle()
    report["fighters"][1]["raw"]["attr"] = "27"
    second_enemy = fighter(1, 6, 0, 0, 1000000, 100713, 200713)
    second_enemy["raw"]["attr"] = "25"
    report["fighters"].append(second_enemy)
    plug_params = {"星神:诛敌不息": {"params": {"min": 0.08, "max": 0.20}},
                   "元魂:觉醒减伤": {"params": {"value": 0.05}}}
    inp, warnings = from_report(src, report, {}, formation_id=1, plugins=plug_params)
    enemy = inp["units"][1]
    assert {item["id"] for item in enemy["plugins"] if isinstance(item, dict)} == {
        "星神:诛敌不息", "元魂:觉醒减伤", "元素技:507396:1:5"}
    assert not any(item.get("id", "").startswith("元素技:") for item in inp["units"][2]["plugins"])
    registry = {
        "星神:诛敌不息": {"id": "星神:诛敌不息", "name": "诛敌不息", "status": "待验证",
                         "params": plug_params["星神:诛敌不息"]["params"], "triggers": []},
        "元魂:觉醒减伤": {"id": "元魂:觉醒减伤", "name": "觉醒减伤", "status": "待验证",
                         "params": {"value": 0.05}, "triggers": [
                             {"when": "开战", "if": {}, "filter": {}, "limit": {"per_battle": 1}, "target": "自身",
                              "do": [{"effect": "受伤减少", "value": "$value"}]}]},
    }
    engine = Engine(inp, registry, handlers={}, scene_handlers={})
    engine.begin()
    # [元素活化]是独立乘区（trial-22），不并入普通受伤减少
    assert engine.units["1:5"].mod("受伤减少") == pytest.approx(0.05)
    assert engine.units["1:5"].zone_mods()["元素活化"]["受伤减少"] == pytest.approx(0.1)
    assert "我方元能技未提供（战报不记录），如有请用 --element-skill 指定" in warnings
    assert not any("507396" in warning for warning in warnings)      # [至元御寰]已建模
    assert "队 0 单位 2102（单位2102）没有面板，涉及它的伤害将标记为不支持" in warnings

    lineup = lineup_from_input(inp)
    src_again = dict(src, dictionary=dict(DICTIONARY, **{"6982": {"legendSkillNo": None}}))
    reread, _ = from_formation(src_again, CODE, ROSTER, lineup, plugins=plug_params)
    reread_enemy = next(unit for unit in reread["units"] if unit["uid"] == "1:5")
    assert [item["id"] for item in reread_enemy["plugins"]] == [item["id"] for item in enemy["plugins"]]


def test_from_report_element_skill_targets_and_unknown_skill_warning(monkeypatch):
    import aoqi_sim.inputs as input_module

    panel = {"生命": 1000000, "速度": 100, "超物攻": 1000, "超魔攻": 100,
             "超物防": 700, "超魔防": 800}
    monkeypatch.setattr(input_module, "enemy_panels", lambda *_: (
        {5: {"panel": panel, "stage": {}, "codes": {}}}, {"transformSkill": "507517&2:0"}, []))
    report = battle()
    report["fighters"][1]["raw"]["attr"] = "25"
    inp, _ = from_report(src_stub(), report, {}, formation_id=1)
    enemy = inp["units"][1]
    assert [item["id"] for item in enemy["plugins"]] == ["元素技:507517:1:5"]
    engine = Engine(inp, {}, handlers={}, scene_handlers={})
    engine.begin()
    assert engine.units["1:5"].zone_mods()["元素活化"] == pytest.approx({"伤害提升": 0.1, "受伤减少": 0.1})

    monkeypatch.setattr(input_module, "enemy_panels", lambda *_: (
        {5: {"panel": panel, "stage": {}, "codes": {}}}, {"transformSkill": "507096&2:0"}, []))
    src = dict(src_stub(), skills=dict(SKILLS, **{
        "507096": {"name": "灵初神灵奈非赋能技", "desc": "选择己阵1位精灵，令其获得[意驭虚形]"}}))
    _, warnings = from_report(src, battle(), {}, formation_id=1)
    assert "元能技 507096 灵初神灵奈非赋能技 未建模" in warnings


ALL_SCOPE = {507396, 507148}
PLUGIN_SKILLS = {507395, 507549, 507516}


@pytest.mark.parametrize("skill_id,element", [
    (507396, "27"), (507517, "25"), (507495, "25"),
    (507549, "23"), (507148, "23"), (507516, "26"), (507006, "26"), (506909, "24"),
])
def test_from_report_element_skills_scope_and_mounting(skill_id, element):
    """战报路径（--element-skill）：作用域 team/all 与专用插件缺施放者降级。

    2026-11-24 裁定：507148/507396 的「全阵」= 敌我双方；507395/507516/507549 由插件实现，
    战报路径拿不到施放者时记 warning 并跳过（G3），不再回落成整队各挂一份。
    """
    report = battle()
    report["raw"]["or"]["team"][0]["players"][0]["hs"] = 0
    report["fighters"][0]["raw"]["attr"] = element
    report["fighters"][1]["raw"]["attr"] = element
    other = fighter(0, 2103, 0, 1, 1000000, 106982, "206982")
    other["raw"]["attr"] = "21"
    report["fighters"].append(other)

    inp, warnings = from_report(src_stub(), report, {}, own_element_skills=(skill_id,))
    units = {unit["uid"]: unit for unit in inp["units"]}
    # 专用插件 / 通用 team 作用域：只挂本方匹配单位；全阵：敌阵同属性也挂
    if skill_id in PLUGIN_SKILLS:
        # 专用插件挂插件库里的 id（无 uid 后缀），授予者缺失时回落 caster=自己
        assert [plugin["id"] for plugin in units["0:2102"]["plugins"]] == [
            "元素技:%s" % skill_id]
    else:
        assert [plugin["id"] for plugin in units["0:2102"]["plugins"]] == [
            "元素技:%s:0:2102" % skill_id]
    if skill_id in ALL_SCOPE:
        assert [plugin["id"] for plugin in units["1:5"]["plugins"]] == [
            "元素技:%s:1:5" % skill_id]
    else:
        assert units["1:5"]["plugins"] == []
    assert units["0:2103"]["plugins"] == []
    assert inp["sources"]["element_skills"] == [{"skill_id": skill_id, "slots": []}]

    from aoqi_sim.plugins import load_dir
    engine = Engine(inp, load_dir("plugins"), handlers={}, scene_handlers={})
    engine.begin()
    assert engine.units["0:2102"].zone_mods()["元素活化"] == pytest.approx(
        {"伤害提升": 0.1, "受伤减少": 0.1})
    assert "元素活化" not in engine.units["0:2103"].zone_mods()
    if skill_id in ALL_SCOPE:
        assert engine.units["1:5"].zone_mods()["元素活化"] == pytest.approx(
            {"伤害提升": 0.1, "受伤减少": 0.1})
    else:
        assert "元素活化" not in engine.units["1:5"].zone_mods()


def test_from_formation_element_skill_changes_target_before_activation():
    src = dict(formation_src(), dictionary=dict(DICTIONARY, **{
        "7505": dict(DICTIONARY["7505"], attributes="21")}))
    code = formation_code("{v0sc{ts{s[{i507006s[{p4i0}]}]}}ps[{p4r7505}]}")
    inp, _ = from_formation(src, code, ROSTER, LINEUP)
    own = next(unit for unit in inp["units"] if unit["team"] == 0)
    assert own["slot"] == 4 and own["element"] == "26"
    assert all(not any(item.get("id", "").startswith("元素技:") for item in unit["plugins"]
                       if isinstance(item, dict)) for unit in inp["units"] if unit["team"] == 1)
    assert inp["sources"]["element_skills"] == [{"skill_id": 507006, "slots": [4]}]
    engine = Engine(inp, {}, handlers={}, scene_handlers={})
    engine.begin()
    assert engine.units[own["uid"]].zone_mods()["元素活化"] == pytest.approx({"伤害提升": 0.1, "受伤减少": 0.1})


def test_from_formation_element_skill_without_target_only_activates_matching_units():
    src = dict(formation_src(), dictionary=dict(DICTIONARY, **{
        "7505": dict(DICTIONARY["7505"], attributes="26")}))
    code = formation_code("{v0sc{ts{s[{i507006s[]}]}}ps[{p4r7505}]}")
    inp, _ = from_formation(src, code, ROSTER, LINEUP)
    own = next(unit for unit in inp["units"] if unit["team"] == 0)
    assert own["element"] == "26"
    assert [plugin["id"] for plugin in own["plugins"]] == ["元素技:507006:0:2"]
    assert inp["sources"]["element_skills"] == [{"skill_id": 507006, "slots": []}]


def test_from_formation_records_unknown_element_skill():
    src = dict(formation_src(), dictionary=dict(DICTIONARY, **{
        "7505": dict(DICTIONARY["7505"], attributes="26")}))
    code = formation_code("{v0sc{ts{s[{i123456s[]}]}}ps[{p4r7505}]}")
    inp, warnings = from_formation(src, code, ROSTER, LINEUP)
    assert "元素技 123456 未建模" in warnings
    assert inp["sources"]["element_skills"] == [{"skill_id": 123456, "slots": []}]


def test_from_report_without_own_element_skill_warns_once():
    _, warnings = from_report(src_stub(), battle(), {})
    assert warnings.count("我方元能技未提供（战报不记录），如有请用 --element-skill 指定") == 1


def test_from_report_warns_for_unmodeled_parts_of_element_skill():
    from aoqi_sim.plugins import load_dir

    report = battle()
    report["fighters"][0]["raw"]["attr"] = "25"
    inp, warnings = from_report(src_stub(), report, {}, own_element_skills=(507395,))
    # 2026-11-23（F19）：507395 的「2.」段已由 plugins/element/507395-白起.json 实现，
    # 不再产生「灵盾部分未建模」警告；战报路径缺授予者时按 M3 S2 回落（caster=自己）。
    assert not any("灵盾部分" in warning for warning in warnings), warnings
    plugins = load_dir("plugins")
    assert inp["units"][0]["plugins"][0]["id"] == "元素技:507395"
    raw_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "plugins", "element", "507395-白起.json")
    with open(raw_path, encoding="utf-8-sig") as stream:
        assert "未建模" not in json.load(stream)["note"]


def test_lineup_round_trip_and_engine_runs(tmp_path):
    inp, _ = from_report(src_stub(), battle(), {}, enemy_panel_overrides={})
    lineup = lineup_from_input(inp)
    assert [u["uid"] for u in lineup["units"]] == ["1:5"] and lineup["hero"] is None
    path = tmp_path / "enemy.json"
    save_lineup(str(path), lineup)
    assert load_lineup(str(path)) == json.loads(path.read_text(encoding="utf-8"))
    result = Engine(dict(inp, scene=dict(inp["scene"], max_rounds=1)), {}).run()
    assert result["reason"] == "回合上限" and result["unsupported"]


def test_load_lineup_rejects_wrong_team(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"version": 1, "units": [{"team": 0}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="只能包含队伍 1"):
        load_lineup(str(path))
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="格式不对"):
        load_lineup(str(path))


import base64

from aoqi_sim.inputs import from_formation


def formation_code(text):
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


CODE = formation_code("{v0sc{h{i306260}p{i808001}}ps[{p0r7505}{ar2p1r7580a{p1r7573}}"
                      "{ar1p5r9002a{p8r9003}}{p4r6248}]a6i17}")
# 图鉴桩：7505 带官方「超级英雄」职业成分与非零英雄技（代码里的 sc.h.i = 306260 由它授予）；
# 其余单位不带英雄技，用于「无授予者/错误资格必须被拒」的负例（Codex 验收 F04）。
DICTIONARY = {str(r): {"raceId": r, "orgName": "精灵%d" % r, "groupRaceId": 0, "quality": "",
                       "job": None, "heroSkillNo": 0}
              for r in (7505, 7580, 7573, 9002, 9003, 6248)}
DICTIONARY["7505"].update({"job": "29-21", "heroSkillNo": 306260})
# 官方职业表的最小桩（29=魔法超级英雄，21=物理神速，26/36=神召唤师 等）
JOB_TYPES = {"29": {"nm": "物理超级英雄", "type": "3", "jobType": "2", "raw": {}},
             "39": {"nm": "魔法超级英雄", "type": "4", "jobType": "2", "raw": {}},
             "21": {"nm": "物理神速", "type": "3", "jobType": "1", "raw": {}},
             "31": {"nm": "魔法神速", "type": "4", "jobType": "1", "raw": {}},
             "26": {"nm": "物理神召唤师", "type": "3", "jobType": "1", "raw": {}},
             "36": {"nm": "魔法神召唤师", "type": "4", "jobType": "1", "raw": {}}}
# 官方携带关系桩：7580（本体）→ 7573（神使）。仅用于 PVP 我方合法性校验的正例。
CARRY_ROWS = [{"type": "4", "c": "7580", "ced": "7573", "sdes": "携同测试神使出战", "gimmick": ""}]
# 召唤契约桩：9002 → 9003 是官方召唤关系（其余组合不在表里，必须被拒）。
SUMMON_COEFFS = {"summoners": {9002: {9003: 1.0}}, "contracts": {9003: {9002: 1.0}},
                 "raw_count": 1, "pair_count": 1}


def roster_pet(iid, race, power=10, sgs="66:8:66"):
    return {"instance_id": iid, "race_id": race, "name": "背包%d" % iid, "power": power, "hp": 3000000,
            "speed": 1500, "super_phy_atk": 900000, "super_mag_atk": 200000, "super_phy_def": 400000,
            "super_mag_def": 350000, "crit": 1.0, "anti_crit": 0.38, "hit": 2.0, "evade": 0.4, "strike": 1.0,
            "block": 0.38, "strengthen_power": 100, "resist_power": 84,
            "raw": {"sgs": sgs, "badge": "", "astrolabe": "", "ns": 100000 + race, "us": "%d" % (200000 + race)}}


ROSTER = {"pets": [roster_pet(1, 7505, power=10), roster_pet(2, 7505, power=20), roster_pet(3, 7580),
                   roster_pet(4, 7573), roster_pet(5, 9002), roster_pet(6, 9003)]}
LINEUP = {"version": 1, "units": [{
    "uid": "1:5", "team": 1, "fighter_id": 5, "race_id": 9000, "name": "合成敌人", "slot": 7, "panel": None,
    "skills": {"normal": {"id": 109000, "multiplier": None}, "ultimate": {"id": 209000, "multiplier": None}},
    "relation": None, "plugins": [], "tags": ["精英"],
    "initial": {"max_hp": 12050000, "hp": 12050000, "vigour": 50, "shield": 0}}],
    "hero": None, "sources": {"kind": "report"}}


def formation_src():
    from aoqi_sim.carry import build_carry

    return {"dictionary": DICTIONARY, "skills": SKILLS, "cfg": CFG,
            "job_types": JOB_TYPES,
            "carry": build_carry(CARRY_ROWS, DICTIONARY),
            "summon_coeffs": SUMMON_COEFFS}


def test_apply_formation_code_for_team_one():
    from aoqi_sim.inputs import _apply_formation_code
    src = formation_src()
    decoded = {"ps": [{"p": 0, "r": 7505}], "sc": {"p": {"i": 806477}}}
    mine = {"uid": "0:1", "team": 0, "race_id": 7505, "slot": 0, "plugins": []}
    theirs = {"uid": "1:1", "team": 1, "race_id": 7505, "slot": 0, "plugins": []}
    scene, warnings = {}, []
    result = _apply_formation_code(src, "X", decoded, [mine, theirs], warnings, scene=scene, team=1)
    assert scene["active_psychic"] == {"0": None, "1": 806477}
    assert not any("对应不上" in w for w in warnings)
    result0 = _apply_formation_code(src, "X", decoded, [mine, theirs], [], scene={}, team=0)
    assert result0["formation_code"]["psychic_skill"] == 806477


def test_from_code_uses_dictionary_elements_and_preserves_saved_enemy_element():
    restraint = {"coeffs": {"21": {"22": 1.5}}, "weak": 0.8, "strong": 1.2}
    dictionary = {key: dict(item, attributes="21") for key, item in DICTIONARY.items()}
    src = dict(formation_src(), dictionary=dictionary, restraint=restraint)
    enemy_lineup = json.loads(json.dumps(LINEUP))
    enemy_lineup["units"][0]["element"] = "22"
    inp, _ = from_formation(src, CODE, ROSTER, enemy_lineup)
    mine = next(unit for unit in inp["units"] if unit["team"] == 0)
    enemy = next(unit for unit in inp["units"] if unit["team"] == 1)
    assert mine["element"] == "21" and enemy["element"] == "22"
    assert inp["scene"]["restraint"] == restraint

    del enemy_lineup["units"][0]["element"]
    enemy_lineup["units"][0]["race_id"] = 7505
    inp, _ = from_formation(src, CODE, ROSTER, enemy_lineup)
    enemy = next(unit for unit in inp["units"] if unit["team"] == 1)
    assert enemy["element"] == "21"


def test_from_formation_builds_units_relations_and_warnings():
    inp, warnings = from_formation(formation_src(), CODE, ROSTER, LINEUP)
    out, _ = normalize_input(inp)
    mine = {u["uid"]: u for u in out["units"] if u["team"] == 0}
    assert sorted(mine) == ["0:2", "0:3", "0:4", "0:5", "0:6"]          # 7505 取战斗力高的 2 号
    assert mine["0:4"]["slot"] == 1 and mine["0:4"]["relation"] == {"kind": "神使", "owner": "0:3"}
    assert mine["0:6"]["slot"] == 8 and mine["0:6"]["relation"] == {"kind": "召唤", "owner": "0:5"}
    assert mine["0:2"]["panel"]["生命"] == 3000000 and mine["0:2"]["panel"]["起始气势"] == 80
    assert bare(mine["0:2"]["skills"]["normal"]) == {"id": 107505, "multiplier": None, "count": 1,
                                                     "clauses": []}
    assert out["heroes"]["0"]["hp"] == 50000 and out["heroes"]["1"] is None
    assert out["sources"]["formation_index"] == 17 and out["sources"]["extra"] == {"i": 808001}
    assert any("4 号格的 精灵6248 未拥有" in w for w in warnings)
    assert any("另有候选" in w for w in warnings)        # 7505 有两只，默认取战斗力高的并提示
    assert [u["uid"] for u in out["units"] if u["team"] == 1] == ["1:5"]


def test_from_formation_instance_choice():
    inp, _ = from_formation(formation_src(), CODE, ROSTER, LINEUP, instance_choice={7505: 1})
    assert "0:1" in [u["uid"] for u in inp["units"]]
    with pytest.raises(ValueError, match="背包里没有实例 99"):
        from_formation(formation_src(), CODE, ROSTER, LINEUP, instance_choice={7505: 99})


def same_slot_battle(vigours):
    """队 1 的若干单位同占 8 号格（另有 7 号格与队 0 各一个单位），起始气势由 vigours 依次给定。"""
    units = [fighter(0, 2102, 0, 0, 4511586.0, 106982, "206982"),
             fighter(1, 5, 1, 2, 12050000.0, 100713, "200713,200714", shp=800000.0)]
    for n, vigour in enumerate(vigours, 1):
        f = fighter(1, 900000 + n, 2, 2, 788600.0, 100713, "200713")
        f["vigour"] = vigour
        f["race_id"] = 6000 + n
        f["name"] = "同格%d" % n
        units.append(f)
    return {"battle_id": 2, "raw": {"or": {"team": [{"id": 0, "players": [{"hs": 306260}]},
                                                    {"id": 1, "players": [{"hs": 0}]}]}},
            "fighters": units}


def test_from_report_infers_same_slot_relation():
    inp, warnings = from_report(src_stub(), same_slot_battle((0, 100)), {})
    out, _ = normalize_input(inp)                      # 推断后应能通过引擎校验
    units = {u["uid"]: u for u in out["units"]}
    assert units["1:900001"]["relation"] == {"kind": "神使", "owner": "1:900002"}   # 起始气势 0 → 神使
    assert units["1:900002"]["relation"] is None                                    # 起始气势 100 → 主体
    assert units["1:5"]["relation"] is None and units["0:2102"]["relation"] is None  # 不同格不受影响
    assert warnings.count(
        "队 1 的 8 号格有多个单位，战报不含关联信息，按同格起始气势推断 1:900001 为 1:900002 的神使（待验证）") == 1
    assert "同格" in out["sources"]["note"] and "神使" in out["sources"]["note"]


def test_from_report_same_slot_three_units_and_tie():
    inp, warnings = from_report(src_stub(), same_slot_battle((100, 100, 0)), {})
    out, _ = normalize_input(inp)
    units = {u["uid"]: u for u in out["units"]}
    assert units["1:900001"]["relation"] is None                       # 气势并列时取先出现者做主体
    assert units["1:900002"]["relation"] == {"kind": "神使", "owner": "1:900001"}
    assert units["1:900003"]["relation"] == {"kind": "神使", "owner": "1:900001"}
    # E 系列 10-21 之后：先查官方携带配置，查不到才按同格起始气势推断（警告文本带「按同格起始气势」）
    assert sum(1 for w in warnings if "按同格起始气势推断" in w) == 2   # 每个被推断的单位一条警告


def test_from_formation_instance_choice_must_match_base():
    # 实例 3 的本体是 7580，用它替换 7505 会换错精灵，必须报错
    with pytest.raises(ValueError, match="实例 3 的本体是 7580，不是 7505"):
        from_formation(formation_src(), CODE, ROSTER, LINEUP, instance_choice={7505: 3})


def test_from_formation_instance_choice_accepts_evolved_form():
    dictionary = dict(DICTIONARY, **{"7506": {"raceId": 7506, "orgName": "精灵7506", "groupRaceId": 7505,
                                              "quality": ""}})
    roster = {"pets": ROSTER["pets"] + [roster_pet(7, 7506)]}
    src = {"dictionary": dictionary, "skills": SKILLS, "cfg": CFG}
    inp, _ = from_formation(src, CODE, roster, LINEUP, instance_choice={7505: 7})
    uids = [u["uid"] for u in inp["units"]]
    assert "0:7" in uids and "0:2" not in uids      # 进化实例经 groupRaceId 归到本体 7505，可指定


def test_from_formation_propagates_progression_warnings():
    roster = {"pets": [roster_pet(2, 7505, power=20, sgs="999:8:999")]}
    _, warnings = from_formation(formation_src(), CODE, roster, LINEUP)
    assert any("我方 2：星神编号 999 在配置中找不到" in w for w in warnings)


def star_cfg(stargod):
    """原 CFG 的副本，只换 stargod：其他字段（badge、astrolabe、shenjue）仍可用。"""
    return types.SimpleNamespace(badge=CFG.badge, astrolabe=CFG.astrolabe, stargod=stargod, shenjue=CFG.shenjue)


# 已建模养成插件的桩：装配只用到插件的 params 默认值（真插件由 plugins/ 目录加载）
STAR_PLUGINS = {"星神:气贯星河": {"params": {"gain": 20}},
                "星神:天煞孤星": {"params": {"vapour": 100, "damage": 500000}}}


STARGOD_CFG = star_cfg({66: {"name": "气贯星河", "levels": {8: {"props": "起始气势+80",
                                                                "desc": "增加起始气势:80；大回合开始时（第一个大回合除外）"
                                                                        "自身额外获得20点气势"}}},
                        69: {"name": "天煞孤星", "levels": {8: {"props": "null", "desc": "攻击1位目标后……"}}}})


def star_pet(stargod="69:8:69", power_max=30400):
    """背包记录：gamemsg.parse_pet 解析出的星神编码 stargod 与极限战斗力 power_max。"""
    pet = roster_pet(2, 7505, power=20, sgs=stargod)
    pet["stargod"] = stargod
    pet["power_max"] = power_max
    return pet


def test_from_formation_writes_power_max_and_stargods():
    src = dict(formation_src(), cfg=STARGOD_CFG)
    inp, _ = from_formation(src, CODE, {"pets": [star_pet()]}, LINEUP, entry_ids={"星神:天煞孤星"},
                            plugins=STAR_PLUGINS)
    me, boss = inp["units"]
    assert me["uid"] == "0:2" and me["power_max"] == 30400            # 极限战斗力写进我方单位
    # 背包星神编码 → 星神插件；天煞孤星的 8 级说明在夹具里被截断，取不到的参数用默认值并记未建模
    assert me["plugins"] == [{"id": "星神:天煞孤星", "params": {"vapour": 100.0, "damage": 500000}}]
    assert inp["sources"]["unmodeled"]["0:2"]["entries"] == ["星神：天煞孤星（8级）"]
    assert "power_max" not in boss and boss["plugins"] == []          # 敌方不写


def test_from_formation_lists_unmodeled_stargods():
    src = dict(formation_src(), cfg=STARGOD_CFG)
    # 只挂已建模的条目：桩目录里只有气贯星河，天煞孤星记进未建模
    inp, _ = from_formation(src, CODE, {"pets": [star_pet("66:8:66#69:8:69")]}, LINEUP,
                            plugins={"星神:气贯星河": STAR_PLUGINS["星神:气贯星河"]})
    assert [p["id"] for p in inp["units"][0]["plugins"]] == ["星神:气贯星河"]   # 气贯星河已建模
    assert inp["sources"]["unmodeled"]["0:2"]["entries"] == ["星神：天煞孤星（8级）"]


def test_assemble_without_stargod_data():
    # src 没有 cfg 时当作没有养成数据：不挂插件，也不记未建模
    from aoqi_sim.inputs import _assemble
    from tests.sim.simbuild import make_unit
    for cfg in (None, types.SimpleNamespace()):
        unit = make_unit(0, 2, 0)
        out = _assemble({"skills": {}, "cfg": cfg}, [unit], set(), (), {"0:2": {"stargod": "69:8:69"}},
                        plugins={})
        assert unit["plugins"] == [] and out["0:2"]["entries"] == []


def test_assemble_attaches_progression_items_with_params():
    # 星神/星轮/元魂三类编码都参与装配；未激活的条目不挂
    from aoqi_sim.inputs import _assemble
    from tests.sim.simbuild import make_unit
    plugins = {"星神:弑戮无赦": {"params": {"min": 0.12, "max": 0.3}},
               "星神:气贯星河": {"params": {"gain": 20}}}
    cfg = types.SimpleNamespace(
        stargod={77: {"name": "弑戮无赦", "levels": {8: {"props": "null", "desc": "增加攻击伤害:12%-30%"}}},
                66: {"name": "气贯星河", "levels": {8: {"props": "起始气势+80",
                                                        "desc": "增加起始气势:80；大回合开始时，额外获得20点气势"}}}},
        astrolabe={}, badge={})
    unit = make_unit(0, 2, 0)
    out = _assemble({"skills": {}, "cfg": cfg}, [unit], set(), (),
                    {"0:2": {"stargod": "77:8:77#66:8:66", "astrolabe": None, "badge": None}}, plugins=plugins)
    assert unit["plugins"] == [{"id": "星神:弑戮无赦", "params": {"min": 0.12, "max": 0.3}},
                               {"id": "星神:气贯星河", "params": {"gain": 20.0}}]
    assert out["0:2"]["entries"] == []


def test_from_formation_omits_missing_power_max():
    pet = star_pet()
    del pet["power_max"]
    src = dict(formation_src(), cfg=STARGOD_CFG)
    inp, _ = from_formation(src, CODE, {"pets": [pet]}, LINEUP)
    assert "power_max" not in inp["units"][0]


def test_save_lineup_creates_parent_directories(tmp_path):
    path = tmp_path / "deep" / "dir" / "enemy.json"
    save_lineup(str(path), {"version": 1, "units": []})
    assert load_lineup(str(path)) == {"version": 1, "units": []}


def test_psychic_form_falls_back_to_another_record_with_shared_skill():
    from aoqi_sim.inputs import psychic_form

    dictionary = {
        "6270": {"raceId": 6270, "psychicsSkillNo": "806203", "legendSkillNo": "906203"},
        "6271": {"raceId": 6271, "psychicsSkillNo": "806203", "legendSkillNo": "906271",
                 "norSkillNo": "106271", "ultSkillNo": "206271"},
        "6203": {"raceId": 6203, "psychicsSkillNo": "806203", "legendSkillNo": "906203"},
        "6204": {"raceId": 6204, "legendSkillNo": "906203", "norSkillNo": "106204",
                 "ultSkillNo": "206204"},
    }
    form = psychic_form({"dictionary": dictionary, "skills": {}}, 6270, dictionary["6270"])

    assert form["race_id"] == 6204
    assert form["normal"]["id"] == 106204
    assert form["ultimate"]["id"] == 206204


def test_psychic_form_does_not_borrow_form_across_different_legend_skills():
    from aoqi_sim.inputs import psychic_form

    # 真实图鉴：7413 与暗黑 6471 共用通灵技 806471，但天命技不同，不能借用暗黑的形态 6472
    dictionary = {
        "7413": {"raceId": 7413, "psychicsSkillNo": "806471", "legendSkillNo": "927413"},
        "7414": {"raceId": 7414, "psychicsSkillNo": "0", "legendSkillNo": "927414",
                 "norSkillNo": "107414", "ultSkillNo": "207414"},
        "6471": {"raceId": 6471, "psychicsSkillNo": "806471", "legendSkillNo": "926471"},
        "6472": {"raceId": 6472, "legendSkillNo": "926471", "norSkillNo": "106472",
                 "ultSkillNo": "206472"},
    }
    assert psychic_form({"dictionary": dictionary, "skills": {}}, 7413, dictionary["7413"]) is None


def test_psychic_form_falls_back_to_base_race_form():
    from aoqi_sim.inputs import psychic_form

    dictionary = {
        "7000": {"raceId": 7000, "psychicsSkillNo": "807000", "legendSkillNo": "907000",
                 "groupRaceId": 6990},
        "7001": {"raceId": 7001, "psychicsSkillNo": "807001", "legendSkillNo": "907001",
                 "norSkillNo": "107001", "ultSkillNo": "207001"},
        "6990": {"raceId": 6990, "psychicsSkillNo": "807000", "legendSkillNo": "906990",
                 "groupRaceId": 0},
        "6991": {"raceId": 6991, "legendSkillNo": "906990", "norSkillNo": "106991",
                 "ultSkillNo": "206991"},
    }
    form = psychic_form({"dictionary": dictionary, "skills": {}}, 7000, dictionary["7000"])

    assert form["race_id"] == 6991
    assert form["normal"]["id"] == 106991
    assert form["ultimate"]["id"] == 206991


def test_psychic_form_keeps_direct_race_plus_one_rule_first():
    from aoqi_sim.inputs import psychic_form

    dictionary = {
        "7100": {"raceId": 7100, "psychicsSkillNo": "808100", "legendSkillNo": "908100"},
        "7101": {"raceId": 7101, "legendSkillNo": "908100", "norSkillNo": "108101",
                 "ultSkillNo": "208101"},
        "7200": {"raceId": 7200, "psychicsSkillNo": "808100", "legendSkillNo": "908100"},
        "7201": {"raceId": 7201, "legendSkillNo": "908100", "norSkillNo": "108201",
                 "ultSkillNo": "208201"},
    }
    form = psychic_form({"dictionary": dictionary, "skills": {}}, 7100, dictionary["7100"])

    assert form["race_id"] == 7101
