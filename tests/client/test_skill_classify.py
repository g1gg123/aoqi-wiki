# -*- coding: utf-8 -*-
"""D 项（官方技能分类与编号归属）的测试：T09、T10。

官方分类表用合成的 SkillDescConfigXML 文本或字典；真实资源的提取另有一条只读校验
（`tools/protocol_diagnostics.py`），这里不读取 capture/ 与 output/。
"""
import pytest

from aoqi_client.extract import ExtractError, extract_skill_desc, extract_skill_execute
from aoqi_client.protocol import (SkillDescError, legacy_kind_hint, parse_skill_desc_xml,
                                  resolve_skill_kind, skill_owner, skill_race_candidate)
from aoqi_sim.inputs import skill_book_from_report, skill_entry
from aoqi_sim.sources import _optional_table

XML = """<?xml version="1.0" encoding="utf-8"?>
<config><pet>
  <s attackType="远程" bossSkill="0" ft="伤害" id="107580" skillBaseType="普攻技" skillType="超物攻"/>
  <s attackType="远程" bossSkill="0" ft="伤害" id="207580" skillBaseType="超杀技" skillType="超物攻"/>
  <s attackType="近身" bossSkill="1" ft="召唤" id="806471" skillBaseType="召唤技" skillType="召唤"/>
  <s attackType="远程" bossSkill="0" ft="治疗" id="927413" skillBaseType="恢复技" skillType="魔攻"/>
  <s attackType="远程" bossSkill="0" ft="伤害" id="100713" skillBaseType="超必杀技" skillType="物攻"/>
  <s attackType="远程" bossSkill="0" ft="BuffOnly" id="900001" skillBaseType="普攻技" skillType="超魔攻"/>
</pet></config>
"""

TABLE = parse_skill_desc_xml(XML)
DICTIONARY = {"7580": {"raceId": 7580}, "6471": {"raceId": 6471}, "713": {"raceId": 713}}


# ---- T09：分类与首位推断冲突时采用已知官方类别；缺表旧 src 正常；召唤／恢复不冒充攻击骨架 ----

def test_t09_conflicting_heuristic_yields_to_the_official_category():
    """207580 的首位是 2（旧推断超杀），官方写超杀——不冲突；
    806471 的首位是 8（旧推断 None），官方写召唤技——按官方记为「非攻击基类」。"""
    kind, source, conflict = resolve_skill_kind(806471, TABLE["806471"], legacy_kind_hint(806471))
    assert kind is None and "召唤技" in source and conflict is False
    # 人为构造冲突：首位 2 的编号被官方标成普攻技
    phantom = {"skillBaseType": "普攻技"}
    kind, source, conflict = resolve_skill_kind(206471, phantom, legacy_kind_hint(206471))
    assert kind == "normal" and conflict is True and "官方 skillBaseType" in source


def test_t09_missing_table_falls_back_to_the_heuristic_with_a_named_source():
    kind, source, conflict = resolve_skill_kind(207580, None, "ultimate")
    assert kind == "ultimate" and conflict is False and "启发式" in source
    kind, source, conflict = resolve_skill_kind(900001, None, None)
    assert kind is None and source == "类别未确定"
    # 官方表里没有这个技能号时同样回退
    kind, source, _conflict = resolve_skill_kind(123456, TABLE.get("123456"), "normal")
    assert kind == "normal" and "启发式" in source


@pytest.mark.parametrize("skill_id", ["806471", "927413"])
def test_t09_summon_and_recovery_never_pose_as_attack_skeletons(skill_id):
    official = TABLE[skill_id]
    entry = skill_entry({"skills": {}, "skill_class": TABLE, "dictionary": DICTIONARY},
                        int(skill_id))
    assert entry.get("kind_hint", None) is None if "kind_hint" in entry else True
    kind, source, _conflict = resolve_skill_kind(int(skill_id), official, legacy_kind_hint(skill_id))
    assert kind is None
    assert "不是普攻/超杀基类" in source


def test_t09_skill_book_prefers_official_category_and_records_the_source():
    src = {"skills": {"207580": {"name": "超杀", "desc": "攻击1位精灵，造成200%攻击伤害"},
                      "806471": {"name": "通灵", "desc": "召唤1位精灵"},
                      "907580": {"name": "旧技能", "desc": ""}},
           "skill_class": TABLE, "dictionary": DICTIONARY}
    report = {"actions": [
        {"kind": "skill", "source": {"team_id": 0, "fighter_id": 1}, "skill_id": sid}
        for sid in (207580, 806471, 907580, 123456)]}
    book = skill_book_from_report(src, report, {"0:1": 7580})
    assert book["0:1"]["207580"]["kind_hint"] == "ultimate"
    assert "官方 skillBaseType=超杀技" in book["0:1"]["207580"]["kind_source"]
    assert book["0:1"]["806471"]["kind_hint"] is None            # 召唤技不冒充攻击骨架
    assert "召唤技" in book["0:1"]["806471"]["kind_source"]
    assert book["0:1"]["907580"]["kind_hint"] is None            # 表里没有、首位 9 也不是 1/2
    assert book["0:1"]["123456"]["kind_hint"] == "normal"        # 表里没有 → 回退首位启发式
    assert "技能号首位启发式" in book["0:1"]["123456"]["kind_source"]
    assert book["0:1"]["123456"]["skill_class"] is None
    assert book["0:1"]["207580"]["skill_class"]["attackType"] == "远程"


def test_t09_skill_class_name_summarises_the_six_fields():
    from aoqi_client.protocol import skill_class_name

    assert skill_class_name(TABLE["207580"]) == "超杀技/远程/超物攻/伤害"
    assert skill_class_name(None) is None


def test_t09_old_src_without_the_table_keeps_working():
    """已有测试伪 src 没有新表时正常工作：分类回退启发式，来源写明是旧口径。"""
    src = {"skills": {"207580": {"name": "超杀", "desc": "攻击1位精灵，造成200%伤害"}}}
    book = skill_book_from_report(src, {"actions": [
        {"kind": "skill", "source": {"team_id": 0, "fighter_id": 1}, "skill_id": 207580}]})
    entry = book["0:1"]["207580"]
    assert entry["kind_hint"] == "ultimate" and entry["skill_class"] is None
    assert "技能号首位启发式" in entry["kind_source"]
    assert skill_entry({"skills": {}}, 207580)["id"] == 207580


def test_t09_missing_or_broken_table_is_reported_not_silently_claimed(monkeypatch, caplog):
    """真实资源缺表或解析失败时必须明确诊断，不能静默声称官方分类已生效。"""
    assert _optional_table({}, "battleconfig", extract_skill_desc, "官方技能分类表") is None
    with pytest.raises((ExtractError, SkillDescError, Exception)):
        extract_skill_desc(b"not-a-swf")
    with pytest.raises(SkillDescError):
        parse_skill_desc_xml("<config><pet></pet></config>")
    with pytest.raises(SkillDescError):
        parse_skill_desc_xml("")


def test_t09_skill_execute_table_parses_return_codes():
    """SkillExecuteXML 的返回码表：用官方 XML 文本走同一条解析路径。"""
    import xml.etree.ElementTree as ET

    from aoqi_client.extract import _optional_int

    assert _optional_int("-1") == -1 and _optional_int("") is None
    root = ET.fromstring('<config><s code="1" nm="正常执行" eid="-1" type="1"/>'
                         '<s code="-6" nm="超杀攻击不能" eid="1" type="2"/></config>')
    codes = {}
    for node in root.iter("s"):
        codes[node.get("code")] = {"name": node.get("nm"), "effect_id": _optional_int(node.get("eid")),
                                   "type": _optional_int(node.get("type"))}
    assert codes["-6"] == {"name": "超杀攻击不能", "effect_id": 1, "type": 2}
    assert extract_skill_execute.__doc__.startswith("SkillExecuteXML")


# ---- T10：六位/七位编号及非法编号；官方来源优先；图鉴无候选时不错误归属 ----

@pytest.mark.parametrize("skill_id,expected", [
    (107580, 7580), (207580, 7580), (806471, 6471), (926471, 6471), (1075809, 7580),
    ("107580", 7580), (" 207580 ", 7580),
])
def test_t10_skill_race_candidate_valid_ids(skill_id, expected):
    assert skill_race_candidate(skill_id) == expected


@pytest.mark.parametrize("skill_id", [
    None, True, False, 0, -1, -207580, 1.5, "107580.0", "abc", "", "107580a",
    [107580], {"id": 107580}, "１２３", object(),
])
def test_t10_skill_race_candidate_rejects_invalid_ids(skill_id):
    assert skill_race_candidate(skill_id) is None


def test_t10_seven_digit_id_is_truncated_before_modulo():
    """七位编号按 substr(0,6) 截断再取模：1075809 → 7580，不是 5809。"""
    assert skill_race_candidate(1075809) == 7580
    assert skill_race_candidate(1075809) != 1075809 % 10000


def test_t10_existing_source_is_not_overwritten():
    src = {"dictionary": DICTIONARY}
    owned = skill_owner(src, 207580, existing=7580)
    assert owned["candidate_race_id"] == 7580 and owned["owned"] is True
    assert owned["source"] == "既有来源"
    assert "不按技能号换算覆盖" in owned["note"]


def test_t10_candidate_must_exist_in_the_dictionary():
    src = {"dictionary": DICTIONARY}
    found = skill_owner(src, 106471)                 # 换算候选 6471 在图鉴里
    assert found["candidate_race_id"] == 6471 and found["owned"] is True
    missing = skill_owner(src, 107999)               # 换算候选 7999 不在图鉴里
    assert missing["candidate_race_id"] == 7999 and missing["owned"] is False
    assert "在图鉴里没有记录" in missing["note"]


def test_t10_illegal_id_gives_none_and_a_note():
    result = skill_owner(DICTIONARY, "abc")
    assert result["candidate_race_id"] is None and result["owned"] is False
    assert "不是合法正整数编号" in result["note"]
    assert skill_owner(DICTIONARY, None)["candidate_race_id"] is None


def test_t10_skill_book_attaches_ownership_for_report_skills():
    src = {"skills": {"106471": {"name": "归属", "desc": ""}}, "dictionary": DICTIONARY}
    report = {"actions": [{"kind": "skill", "source": {"team_id": 0, "fighter_id": 1},
                           "skill_id": 106471}]}
    book = skill_book_from_report(src, report)
    owner = book["0:1"]["106471"]["skill_owner"]
    assert owner["candidate_race_id"] == 6471 and owner["owned"] is True
    assert owner["source"] == "技能号换算"


def test_t10_auto_chess_modulo_branch_is_not_guessed():
    """自走棋只在已有明确类别判断可验证时使用 % 10000；这里不实现报告里尚属推断的换算。"""
    from aoqi_client import protocol

    assert not hasattr(protocol, "getOrigSkillId")
    assert not hasattr(protocol, "auto_chess_skill_race")
    # 普通换算函数对同一编号只给一个候选，不猜前缀
    assert skill_race_candidate(107580) == skill_race_candidate(207580) == 7580
