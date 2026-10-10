# -*- coding: utf-8 -*-
"""A2/B 项测试：官方分类贯通技能解析与装配、技能号归属与检索（U05～U10）。

全部用合成分类表与合成图鉴，不联网、不读 capture/ 与 output/。
"""
import pytest

from aoqi_client.protocol import (AUTO_CHESS_NOTE, classify_skill, dictionary_skill_index,
                                  dictionary_skill_races, legacy_kind_hint, skill_classification,
                                  skill_kind_fields, skill_owner, skill_ownership,
                                  skill_ownership_index, skill_race_candidate)
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.inputs import skill_book_from_report, skill_entry
from aoqi_sim.skills import parse_skill
from tests.sim.simbuild import make_unit

TABLE = {
    "107580": {"id": 107580, "attackType": "远程", "bossSkill": 0, "ft": "伤害",
               "skillBaseType": "普攻技", "skillType": "超物攻"},
    "207580": {"id": 207580, "attackType": "近身", "bossSkill": 1, "ft": "伤害",
               "skillBaseType": "超杀技", "skillType": "超魔攻"},
    "806471": {"id": 806471, "attackType": "近身", "bossSkill": 1, "ft": "召唤",
               "skillBaseType": "召唤技", "skillType": "召唤"},
    "927413": {"id": 927413, "attackType": "远程", "bossSkill": 0, "ft": "治疗",
               "skillBaseType": "恢复技", "skillType": "魔攻"},
    "130021": {"id": 130021, "attackType": "远程", "bossSkill": 0, "ft": "伤害",
               "skillBaseType": "超杀技", "skillType": "超攻"},
    "900001": {"id": 900001, "attackType": "轨道", "bossSkill": 2, "ft": "未知效果",
               "skillBaseType": "辅助技", "skillType": "超攻"},
}
DICTIONARY = {"7580": {"raceId": 7580, "norSkillNo": "107580", "ultSkillNo": "207580"},
              "6471": {"raceId": 6471, "psychicsSkillNo": "806471"},
              "713": {"raceId": 713}}


# ---- U05：parse_skill(desc) 与旧 skill_entry 兼容；带分类时 normal/ultimate/skill_book 元数据一致 ----

def test_u05_parse_skill_without_classification_is_unchanged():
    parsed = parse_skill("攻击1位精灵，造成200%攻击伤害；出手后，获得[连击]")
    assert set(parsed) == {"attack", "clauses"}
    assert parsed["attack"]["multiplier"] == 2.0 and parsed["clauses"] == ["出手后，获得[连击]"]


def test_u05_parse_skill_with_classification_only_adds_metadata():
    desc = "攻击1位精灵，造成200%攻击伤害"
    fields = skill_kind_fields(207580, TABLE, legacy_kind_hint(207580))
    plain, classified = parse_skill(desc), parse_skill(desc, fields)
    assert {k: v for k, v in classified.items() if k not in
            ("classification", "skill_class", "kind_hint", "kind_source", "class_note")} == plain
    assert classified["kind_hint"] == "ultimate" and classified["skill_class"] == TABLE["207580"]
    assert classified["classification"]["attack_range"] == "近身"


def test_u05_normal_ultimate_and_skill_book_share_one_classification_entry():
    src = {"skills": {"107580": {"name": "普攻", "desc": "攻击1位精灵，造成100%攻击伤害"},
                      "207580": {"name": "超杀", "desc": "攻击1位精灵，造成200%攻击伤害"},
                      "806471": {"name": "召唤", "desc": "召唤1位精灵"}},
           "skill_class": TABLE, "dictionary": DICTIONARY}
    normal = skill_entry(src, 107580)
    ultimate = skill_entry(src, 207580)
    book = skill_book_from_report(src, {"actions": [
        {"kind": "skill", "source": {"team_id": 0, "fighter_id": 1}, "skill_id": 806471}]})
    summon = book["0:1"]["806471"]
    assert normal["kind_hint"] == "normal" and ultimate["kind_hint"] == "ultimate"
    assert summon["kind_hint"] is None
    for entry in (normal, ultimate, summon):
        assert set(entry) >= {"kind_hint", "kind_source", "kind_conflict", "skill_class",
                              "attack_range", "damage_kind", "skill_class_source", "legacy_kind"}
    # 同一技能号在常规技能位与技能簿里得到同一份分类元数据
    for key in ("kind_hint", "kind_source", "skill_class", "attack_range", "damage_kind"):
        assert skill_entry(src, 806471)[key] == summon[key]


# ---- U06：冲突时采用官方类别；召唤/恢复/未知不自动按 normal 翻译；人工插件不被改写 ----

def test_u06_official_category_beats_the_leading_digit_heuristic():
    info = skill_classification(130021, TABLE, legacy_kind_hint(130021))
    assert info["kind"] == "ultimate" and info["legacy_kind"] == "normal"
    assert info["kind_conflict"] is True and "冲突" not in info["kind_source"]
    assert info["class_conflicts"] == ["技能号首位启发式推断 普攻，官方 skillBaseType=超杀技 采用 超杀"]
    assert info["class_diagnostics"][0] == info["class_conflicts"][0]


@pytest.mark.parametrize("skill_id,base", [(806471, "召唤技"), (927413, "恢复技"), (900001, "辅助技")])
def test_u06_non_attack_and_unknown_categories_never_default_to_normal(skill_id, base):
    info = skill_classification(skill_id, TABLE, legacy_kind_hint(skill_id))
    assert info["kind"] is None and base in info["kind_source"]
    assert info["kind_source"].endswith("不是普攻/超杀基类）")


def test_u06_unknown_official_enum_values_are_kept_with_diagnostics():
    info = skill_classification(900001, TABLE, legacy_kind_hint(900001))
    assert info["attack_range"] == "轨道" and info["boss_skill"] == 2 and info["ft"] == "未知效果"
    assert any("attackType=轨道" in note for note in info["class_unknown"])
    assert any("ft=未知效果" in note for note in info["class_unknown"])
    assert info["damage_kind"] is None and "超攻" in info["damage_kind_source"]


def test_u06_missing_table_or_row_keeps_old_input_behaviour_with_a_named_source():
    assert skill_classification(207580, None, "ultimate")["kind_source"] == \
        "技能号首位启发式（官方分类里没有该技能）"
    assert skill_classification(207580, TABLE, None)["kind"] == "ultimate"
    assert skill_classification(907580, TABLE, None)["kind_source"] == "官方分类里没有该技能，未认定物理或魔法" \
        or skill_classification(907580, TABLE, None)["kind_source"] == "类别未确定"
    assert classify_skill(TABLE, 907580) is None
    row_without_base = {"id": 5, "attackType": "远程"}
    assert skill_classification(5, {"5": row_without_base}, "normal")["kind_source"] == \
        "技能号首位启发式（官方分类行缺少 skillBaseType）"


def test_u06_assembly_skips_clauses_without_a_confirmed_kind():
    unit = make_unit(0, 1, 0)
    unit["skill_book"] = {
        "106550": {"id": 106550, "kind_hint": None, "kind_source": "类别未确定",
                   "clauses": ["出手后，获得[连击]"]},
        "206550": {"id": 206550, "kind_hint": "ultimate",
                   "kind_source": "官方 skillBaseType=超杀技", "clauses": ["出手后，获得[连击]"]}}
    out = assemble_unit(unit, "", set(), ())
    ids = [item["id"] for item in unit["plugins"] if isinstance(item, dict)]
    assert ids == ["子句:1:206550:1"]                    # 只有类别已确认的那条被翻译
    assert out["clauses"] == ["技能106550：出手后，获得[连击]（不按普攻/超杀翻译：类别未确定）"]


def test_u06_existing_spirit_plugins_are_not_rewritten_by_classification():
    """有专属精灵插件的单位仍走原插件，分类不参与改写（回归保护）。"""
    from aoqi_sim.assemble import SPIRIT_PLUGINS

    assert SPIRIT_PLUGINS, "至少应登记一个精灵插件"
    race_id = sorted(SPIRIT_PLUGINS)[0]
    plugin_id = SPIRIT_PLUGINS[race_id][0][0]
    unit = make_unit(0, 1, 0, race_id=race_id, base_race_id=race_id)
    unit["skill_book"] = {"306550": {"id": 306550, "kind_hint": None, "kind_source": "类别未确定",
                                     "clauses": ["出手后，获得[连击]"]}}
    assemble_unit(unit, "", set(), ())
    assert plugin_id in [item if isinstance(item, str) else item.get("id") for item in unit["plugins"]]


# ---- U07：近身/远程、物理/魔法/超攻未知、bossSkill/ft 原值与规范说明；倍率目标不由分类生成 ----

def test_u07_range_and_damage_kind_are_metadata_only():
    desc = "攻击1位精灵，造成100%攻击伤害"
    entry = skill_entry({"skills": {"207580": {"name": "超杀", "desc": desc}}, "skill_class": TABLE},
                        207580)
    assert entry["attack_range"] == "近身" and entry["attack_range_source"] == "官方 attackType=近身"
    assert entry["damage_kind"] == "magic" and entry["damage_kind_source"] == "官方 skillType=超魔攻"
    assert entry["multiplier"] == 1.0                      # 倍率仍只来自文案
    assert "target_rule" not in entry
    unknown = skill_entry({"skills": {"107580": {"name": "普攻", "desc": "普通攻击"}},
                           "skill_class": TABLE}, 107580)
    assert unknown["attack_range"] == "远程" and unknown["kind_hint"] == "normal"
    # bossSkill 不是倍率、目标或 BOSS 增伤的判据
    assert entry["official_boss_skill"] == 1 and entry["multiplier"] == 1.0
    assert "bossSkill" not in "".join(entry.get("clauses") or [])


def test_u07_boss_skill_and_ft_raw_values_are_kept():
    info = skill_classification(207580, TABLE, None)
    assert info["boss_skill"] == 1 and info["ft"] == "伤害" and info["skill_type"] == "超魔攻"
    assert info["skill_base_type"] == "超杀技" and info["official"] == TABLE["207580"]


# ---- U09：六位/七位/非法技能号；执行者种族与借用技能归属分开 ----

def test_u09_skill_ids_six_seven_digit_and_invalid():
    assert skill_race_candidate(207580) == 7580
    assert skill_race_candidate(1075809) == 7580
    assert skill_race_candidate("abc") is None and skill_race_candidate(-1) is None


def test_u09_executor_race_is_not_ownership_evidence():
    """变身/克隆/借用技能时，执行者当前种族不能被当归属证据。"""
    info = skill_ownership(106471, TABLE, DICTIONARY, executor_race=7580)
    assert info["executor_race"] == 7580
    assert info["executor_is_ownership_evidence"] is False
    assert info["candidate_race_id"] == 6471 and info["source"] == "技能号换算"
    assert "既有来源" not in (info["source"] or "")
    # 兼容入口：existing 仍是权威归属，executor_race 只记录
    legacy = skill_owner({"dictionary": DICTIONARY}, 106471, executor_race=7580)
    assert legacy["source"] == "技能号换算" and legacy["executor_race"] == 7580
    assert skill_owner({"dictionary": DICTIONARY}, 106471, existing=6471)["source"] == "既有来源"


def test_u09_skill_book_records_executor_race_separately():
    src = {"skills": {"106471": {"name": "归属", "desc": ""}}, "dictionary": DICTIONARY}
    report = {"actions": [{"kind": "skill", "source": {"team_id": 0, "fighter_id": 1},
                           "skill_id": 106471}]}
    book = skill_book_from_report(src, report, {"0:1": 7580})
    entry = book["0:1"]["106471"]
    assert entry["executor_race"] == 7580
    assert entry["skill_owner"]["executor_race"] == 7580
    assert entry["skill_owner"]["source"] == "技能号换算"
    # 权威归属走 known_owners，不与执行者种族混用
    authoritative = skill_book_from_report(src, report, {"0:1": 7580}, known_owners={"0:1": 6471})
    assert authoritative["0:1"]["106471"]["skill_owner"]["source"] == "既有来源"


def test_u09_existing_race_id_is_never_run_through_the_modulo():
    info = skill_ownership(106471, TABLE, DICTIONARY, existing=807580)
    assert info["candidate_race_id"] == 807580 and info["source"] == "既有来源"
    assert info["candidate_race_id"] != 807580 % 10000
    assert skill_ownership(106471, TABLE, DICTIONARY, existing=807580)["basis"] == "调用方给出的权威归属"


# ---- U10：图鉴无候选、多个官方归属不任选；自走棋未接入不伪造 ----

def test_u10_candidate_must_exist_in_the_dictionary():
    missing = skill_ownership(107999, TABLE, DICTIONARY)
    assert missing["candidate_race_id"] == 7999 and missing["owned"] is False
    assert "在图鉴里没有记录" in missing["note"]


def test_u10_dictionary_associations_are_authoritative_and_never_picked_by_order():
    single = skill_ownership(107580, TABLE, DICTIONARY)
    assert single["source"] == "图鉴技能位关联" and single["candidate_race_id"] == 7580
    assert single["basis"] == "raceId 7580 的 norSkillNo"
    shared = {"1": {"raceId": 1, "norSkillNo": "107580"}, "2": {"raceId": 2, "ultSkillNo": "107580"}}
    ambiguous = skill_ownership(107580, TABLE, shared)
    assert ambiguous["ambiguous"] is True and ambiguous["candidate_race_id"] is None
    assert ambiguous["candidates"] == [1, 2]
    assert "不按遍历顺序任选主人" in ambiguous["note"]
    assert skill_ownership(107580, TABLE, dict(reversed(list(shared.items()))))["candidates"] == [1, 2]


def test_u10_ownership_index_covers_id_kind_candidate_basis_and_context():
    rows = {row["skill_id"]: row for row in skill_ownership_index(TABLE, DICTIONARY)}
    assert sorted(rows) == [107580, 207580, 806471]
    assert rows[107580]["candidate_race_id"] == 7580 and rows[107580]["owned"] is True
    assert rows[806471]["source"] == "图鉴技能位关联" and rows[806471]["kind"] is None
    assert rows[207580]["skill_class_source"] == "SkillDescConfigXML"
    for row in rows.values():
        assert row["context"] == "normal" and row["context_note"] == AUTO_CHESS_NOTE
        assert row["executor_race"] is None and row["executor_is_ownership_evidence"] is False
    assert skill_ownership_index(TABLE, DICTIONARY, skill_ids=["107999"])[0]["owned"] is False


def test_u10_auto_chess_context_is_declared_not_implemented():
    assert "未接入" in AUTO_CHESS_NOTE and "不适用" in AUTO_CHESS_NOTE
    from aoqi_client import protocol

    assert not hasattr(protocol, "getOrigSkillId")
    assert not hasattr(protocol, "auto_chess_skill_race")
    assert dictionary_skill_index(DICTIONARY)["806471"] == [{"race_id": 6471, "field": "psychicsSkillNo"}]
    assert dictionary_skill_races(DICTIONARY, "107580") == [
        {"race_id": 7580, "field": "norSkillNo"}]
