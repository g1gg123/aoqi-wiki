# -*- coding: utf-8 -*-
"""离线诊断清单工具（规格 D1 / F 的交付物）的单元测试：只读官方缓存，缺资源时明确报错。"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

from protocol_diagnostics import (classification_summary, load_dictionary,  # noqa: E402
                                  panel_formula_report, render_text, skill_class_diff)

TABLE = {
    "107580": {"id": 107580, "attackType": "远程", "bossSkill": 0, "ft": "伤害",
               "skillBaseType": "普攻技", "skillType": "超物攻"},
    "207580": {"id": 207580, "attackType": "远程", "bossSkill": 0, "ft": "伤害",
               "skillBaseType": "超杀技", "skillType": "超物攻"},
    "806471": {"id": 806471, "attackType": "远程", "bossSkill": 0, "ft": "召唤",
               "skillBaseType": "召唤技", "skillType": "召唤"},
}
DICTIONARY = {
    "7580": {"raceId": 7580, "orgName": "[灵初]终湮神", "norSkillNo": "107580",
             "ultSkillNo": "207580"},
    "6471": {"raceId": 6471, "orgName": "暗黑", "norSkillNo": "806471"},
    "7000": {"raceId": 7000, "orgName": "空的", "norSkillNo": "0", "ultSkillNo": None},
}


def test_skill_class_diff_lists_official_and_legacy_kinds():
    rows = skill_class_diff(TABLE, DICTIONARY)
    by_id = {row["skill_id"]: row for row in rows}
    assert set(by_id) == {107580, 207580, 806471}          # 0/None 的技能位不列
    assert by_id[207580]["official_base_type"] == "超杀技"
    assert by_id[207580]["legacy_kind"] == "ultimate"
    assert by_id[207580]["resolved_kind"] == "ultimate"
    assert by_id[207580]["conflict"] is False
    assert by_id[806471]["resolved_kind"] is None
    assert "不冒充攻击骨架" in by_id[806471]["fallback_reason"]
    assert by_id[107580]["official_class"] == "普攻技/远程/超物攻/伤害"


def test_skill_class_diff_reports_missing_skill_as_fallback():
    table = dict(TABLE)
    table.pop("107580")
    rows = skill_class_diff(table, DICTIONARY)
    row = [r for r in rows if r["skill_id"] == 107580][0]
    assert row["official_base_type"] is None and row["resolved_kind"] == "normal"
    assert "首位启发式兜底" in row["fallback_reason"]


def test_classification_summary_counts_conflicts_and_base_types():
    table = dict(TABLE, **{"107580": dict(TABLE["107580"], skillBaseType="超杀技")})
    rows = skill_class_diff(table, DICTIONARY)
    summary = classification_summary(rows, table)
    assert summary["total"] == 3 and summary["conflict"] == 1
    assert summary["by_base_type"] == {"超杀技": 2, "召唤技": 1}
    assert summary["official_table_rows"] == len(table)


def test_panel_formula_report_carries_ledger_and_unconfirmed_items():
    report = panel_formula_report()
    assert len(report["cases"]) == 1
    case = report["cases"][0]
    assert case["official_shorthand"]["生命"] is not None
    assert case["official_bytecode"]["超物攻"] != case["official_shorthand"]["超物攻"]
    assert case["variants"]["速查表简写 + 全属性率"]["formula_differences"] == []
    assert case["variants"]["忠实翻译（严格）"]["formula_differences"]
    assert report["uncovered_fields"] == ["物攻", "物防", "魔攻", "魔防"]
    assert any("floor" in item for item in report["unconfirmed"])


def test_render_text_contains_both_sections():
    rows = skill_class_diff(TABLE, DICTIONARY)
    text = render_text(rows, panel_formula_report(), len(TABLE))
    assert "技能分类差异" in text and "面板公式差异" in text
    assert "207580" in text and "逐字段" in text and "未确认项" in text


def test_load_dictionary_accepts_wrapped_and_plain_shapes(tmp_path):
    plain = tmp_path / "plain.json"
    plain.write_text(json.dumps(DICTIONARY), encoding="utf-8")
    assert load_dictionary(str(plain))["7580"]["raceId"] == 7580
    wrapped = tmp_path / "wrapped.json"
    wrapped.write_text(json.dumps({"dictionary": DICTIONARY}), encoding="utf-8")
    assert load_dictionary(str(wrapped))["6471"]["raceId"] == 6471
    assert load_dictionary("") == {}
