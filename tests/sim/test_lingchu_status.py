from copy import deepcopy

import pytest

from aoqi_sim.lingchu_status import clause_pattern, lingchu_status, spirit_status, status_text


def spirit(race, normal="", ultimate="", legend="", extra=()):
    return {"race_id": race, "name": "精灵%d" % race, "quality": "SS", "skills": [
        {"category": "普通技", "desc": normal, "entries": []},
        {"category": "超杀技", "desc": ultimate, "entries": ["不应单独统计"]},
        {"category": "神运技", "desc": legend, "entries": []}] + list(extra)}


@pytest.mark.parametrize("clause, expected", [
    ("超杀：出手后，获得1次[死亡复生·50%]（可触发3次）", "出手后"),
    ("天命：前3个大回合开始时，获得暴击率提升10%", "前N个大回合开始时"),
    ("普攻：获得[护盾·20%]（持续3回合）和12.5%攻击", "获得[E]和N攻击"),
    ("超杀：超杀：出手后,获得1次效果", "超杀：出手后"),
    ("普攻： 甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳 ", "甲乙丙丁戊己庚辛壬癸子丑寅"),
])
def test_clause_pattern(clause, expected):
    assert clause_pattern(clause) == expected


def test_handler_group_uses_smallest_match_without_mutating_spirit():
    item = spirit(6984, "攻击1位精灵，造成333%攻击伤害", legend="前3个大回合开始时，获得效果")
    before = deepcopy(item)
    result = spirit_status(item, set(), {7433, 6986, 9000}, {7433: 6984, 6986: 6984, 9000: 1})
    assert result == {"race_id": 6984, "name": "精灵6984", "quality": "SS",
                      "handler_race_id": 6986, "plugins": [], "clauses": [], "entries": [], "state": "已覆盖"}
    assert item == before
    assert spirit_status(item, set(), {6984}, {})["handler_race_id"] == 6984
    assert spirit_status(item, set(), {6984, 6986}, {6986: 6984})["handler_race_id"] == 6984


def test_states_and_plugins_with_parameters():
    ids = {"词条:灵初被动", "词条:受伤降低", "词条:免疫"}
    items = {"spirits": [
        spirit(30, legend="拥有[灵初被动]；拥有[未知]"),
        spirit(10, "攻击1位精灵，造成333%攻击伤害"),
        spirit(20, "出手后，获得[未知状态]", legend="拥有[灵初被动]和[受伤降低·30%]；拥有[免疫]（持续2次受击）")
    ]}
    report = lingchu_status(items, ids, set(), {})
    assert report["count"] == 3
    assert report["states"] == {"已覆盖": 1, "部分": 1, "未建模": 1}
    assert [x["race_id"] for x in report["spirits"]] == [10, 20, 30]
    assert report["spirits"][1]["plugins"] == [
        "词条:灵初被动", {"id": "词条:受伤降低", "params": {"value": 0.3}},
        {"id": "词条:免疫", "params": {"hits": 2}}]
    assert report["spirits"][2]["plugins"] == ["词条:灵初被动"]
    assert report["spirits"][2]["entries"] == ["未知"]
    assert all(x["handler_race_id"] is None for x in report["spirits"])
    handled = spirit_status(spirit(10, "出手后，获得50点气势"), set(), {10}, {})
    assert handled["state"] == "部分"


def test_missing_categories_and_ignored_skills():
    item = {"race_id": 1, "name": "缺少技能", "quality": "S", "skills": [
        {"category": category, "desc": "拥有[未知]；出手后，获得效果"}
        for category in ("英雄技", "元素技", "元力技")]}
    result = spirit_status(item, set(), set(), {})
    assert result["state"] == "已覆盖"
    assert result["clauses"] == result["entries"] == result["plugins"] == []


def test_psychic_skill_gaps_are_listed():
    """通灵技由通用通灵管理器负责：解析不了的整段原文、没实现的收集规则都要列入未建模。"""
    item = {"race_id": 1, "name": "通灵师", "quality": "S",
            "skills": [{"category": "通灵技", "desc": "拥有[未知]；出手后，获得效果"}]}
    assert spirit_status(item, set(), set(), {})["clauses"] == ["通灵技：拥有[未知]；出手后，获得效果"]


def ranking_report():
    return lingchu_status({"spirits": [
        spirit(3, "受击后，获得效果", "战斗开始，获得效果", "拥有[乙]和[丙]"),
        spirit(2, "出手后，获得2次效果", "受击后，获得效果；受击后，获得效果", "拥有[甲]和[丙]"),
        spirit(1, "出手后，获得1次效果", "出手后，获得3次效果；战斗结束，获得效果", "拥有[甲]和[乙]；拥有[甲]")
    ]}, set(), set(), {})


def test_rankings_count_each_spirit_once_and_sort():
    report = ranking_report()
    assert report["clause_patterns"] == [
        {"pattern": "出手后", "spirits": 2, "clauses": 3, "example": "普攻：出手后，获得1次效果"},
        {"pattern": "受击后", "spirits": 2, "clauses": 3, "example": "超杀：受击后，获得效果"},
        {"pattern": "战斗开始", "spirits": 1, "clauses": 1, "example": "超杀：战斗开始，获得效果"},
        {"pattern": "战斗结束", "spirits": 1, "clauses": 1, "example": "超杀：战斗结束，获得效果"}]
    assert report["entries"] == [{"name": name, "spirits": 2} for name in sorted(("甲", "乙", "丙"))]


def test_rankings_sort_clause_counts_after_spirit_counts():
    report = lingchu_status({"spirits": [spirit(1, "甲；乙；乙；丙"), spirit(2, "丙")]}, set(), set(), {})
    assert [(x["pattern"], x["spirits"], x["clauses"]) for x in report["clause_patterns"]] == [
        ("丙", 2, 2), ("乙", 1, 2), ("甲", 1, 1)]
    report = lingchu_status({"spirits": [spirit(1, legend="拥有[甲]和[乙]"), spirit(2, legend="拥有[甲]")]}, set(), set(), {})
    assert report["entries"] == [{"name": "甲", "spirits": 2}, {"name": "乙", "spirits": 1}]


def test_status_text_contains_summary_rankings_and_details():
    text = status_text(ranking_report())
    assert "总数：3；已覆盖：0；部分：0；未建模：3" in text.splitlines()[0]
    assert "未建模子句句型（前 40）" in text
    assert "2 3 出手后 ｜ 普攻：出手后，获得1次效果" in text
    assert "未建模词条" in text and "2 甲" in text
    assert "race1 精灵1 [未建模]" in text
    assert "  子句：普攻：出手后，获得1次效果" in text and "  词条：甲" in text
    handled = lingchu_status({"spirits": [spirit(6984)]}, set(), {6986}, {6986: 6984})
    assert "race6984 精灵6984 [已覆盖]（处理器 race6986）" in status_text(handled)


def test_registered_unmodeled_entries_include_reasons():
    # [最速之矛]已在专用状态第 2 批 C2 里实现（词条插件），这里改用仍登记未建模的[光之奇迹]
    report = lingchu_status({"spirits": [spirit(1, legend="拥有[奇迹连打]；拥有[灵初·奇迹共缔]；拥有[光之奇迹]")]},
                            set(), set(), {})
    assert all(item.get("reason") for item in report["entries"])
    text = status_text(report)
    assert "奇迹连打（未建模原因：" in text
    assert "灵初·奇迹共缔（未建模原因：" in text
    assert "光之奇迹（未建模原因：" in text


def test_empty_report_and_text_pattern_limit():
    report = lingchu_status({"spirits": []}, set(), set(), {})
    assert report == {"count": 0, "states": {"已覆盖": 0, "部分": 0, "未建模": 0},
                      "spirits": [], "clause_patterns": [], "entries": []}
    report["clause_patterns"] = [{"pattern": "句型%d" % n, "spirits": 1, "clauses": 1, "example": "例子"}
                                for n in range(41)]
    text = status_text(report)
    assert "句型39 ｜" in text and "句型40 ｜" not in text
