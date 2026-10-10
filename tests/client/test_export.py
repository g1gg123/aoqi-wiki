import datetime
import json

from openpyxl import load_workbook

from aoqi_client.export import write_json, write_xlsx


def spirit(rid, name, skills, form=""):
    return {"race_id": rid, "name": name, "title": "甲", "spirit": "乙", "quality": "SSS",
            "obtain": "活动", "desc": "简介", "form": form, "skills": skills}


def skill(sid, name, overridden=False, desc="效果", **extra):
    item = {"category": "普通技", "field": "norSkillNo", "skill_id": sid, "name": name,
            "desc": desc, "overridden": overridden}
    item.update(extra)
    return item


SPIRITS = [spirit(7605, "[灵初]万血之冠·薇斯佩拉", [skill("107605", "荆冠敕令"),
                                                  skill("207605", "自致血誓", True)]),
           spirit(6576, "[灵初]无尽天命·我自不休", [skill("106576", "x")], form="同名第1形态")]


ENTRY_TABLE = {"广域打击·2": {"base": "广域打击", "arg": "2", "type": "2", "desc": "攻击目标数量增加2",
                            "referenced_by": ["无敌之力"]}}


def test_write_json_with_entries(tmp_path):
    p = tmp_path / "lingchu.json"
    ew = [{"entry": "龙尊权能", "reason": "没有词条说明", "skill_ids": ["207000"]}]
    write_json(str(p), SPIRITS, "1", [], entries=ENTRY_TABLE, entry_warnings=ew)
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["entries"] == ENTRY_TABLE and data["entry_warnings"] == ew


def test_write_xlsx_entry_sheet(tmp_path):
    p = tmp_path / "lingchu.xlsx"
    write_xlsx(str(p), SPIRITS, entries=ENTRY_TABLE)
    wb = load_workbook(str(p))
    assert wb.sheetnames == ["精灵总览", "技能表", "词条表"]
    ws = wb["词条表"]
    assert [c.value for c in ws[1]] == ["词条", "基础词条", "参数", "类型", "说明", "引用来源"]
    assert [c.value for c in ws[2]] == ["广域打击·2", "广域打击", "2", "通用", "攻击目标数量增加2", "无敌之力"]


def test_write_json(tmp_path):
    p = tmp_path / "lingchu.json"
    warnings = [{"race_id": 1, "name": "x", "field": "yuanLiSkillNo", "skill_id": "706799"}]
    write_json(str(p), SPIRITS, "20260930468207480", warnings, now=datetime.datetime(2026, 10, 1, 20, 0, 0))
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["count"] == 2 and data["version"] == "20260930468207480"
    assert data["generated_at"] == "2026-10-01T20:00:00"
    assert data["warnings"] == warnings
    assert data["spirits"][0]["skills"][1]["name"] == "自致血誓"
    assert "薇斯佩拉" in p.read_text(encoding="utf-8")


def test_write_xlsx(tmp_path):
    p = tmp_path / "lingchu.xlsx"
    write_xlsx(str(p), SPIRITS)
    wb = load_workbook(str(p))
    assert wb.sheetnames == ["精灵总览", "技能表"]
    ov, sk = wb["精灵总览"], wb["技能表"]
    assert [c.value for c in ov[1]] == ["raceId", "名字", "称号", "精灵名", "品质", "形态", "获取方式", "技能数"]
    assert ov.max_row == 3 and ov["F3"].value == "同名第1形态" and ov["H2"].value == 2
    assert [c.value for c in sk[1]] == ["raceId", "名字", "序号", "分类", "技能ID", "技能名", "描述", "人工修正",
                                        "官方类别", "官方表", "攻击距离", "伤害类型", "类别来源", "技能位冲突",
                                        "名字来源", "原文来源", "官方原值"]
    assert sk.max_row == 4
    assert sk["F3"].value == "自致血誓" and sk["H3"].value == "是" and sk["H2"].value in (None, "")
    assert ov.freeze_panes == "A2" and sk.freeze_panes == "A2"


def test_write_xlsx_has_the_official_classification_columns(tmp_path):
    """新列追加在末尾：旧列与旧表单不变，官方分类、来源与原始属性都能在 Excel 里查到（U08）。"""
    classified = skill("107605", "荆冠敕令", official_class="普攻技/远程/超物攻/伤害",
                       official_source="SkillDescConfigXML", attack_range="远程", damage_kind="physical",
                       kind_source="官方 skillBaseType=普攻技", slot_conflict=True,
                       name_source="人工修正", desc_source="官方配置",
                       raw={"SkillDescConfigXML": {"attributes": {"id": "107605", "attackType": "远程",
                                                                  "extra": "未知属性"}}})
    p = tmp_path / "lingchu.xlsx"
    write_xlsx(str(p), [spirit(7605, "[灵初]万血之冠·薇斯佩拉", [classified])])
    sk = load_workbook(str(p))["技能表"]
    row = [c.value for c in sk[2]]
    assert row[3:8] == ["普通技", "107605", "荆冠敕令", "效果", None]
    assert row[8:16] == ["普攻技/远程/超物攻/伤害", "SkillDescConfigXML", "远程", "physical",
                         "官方 skillBaseType=普攻技", "是", "人工修正", "官方配置"]
    assert "未知属性" in row[16]


def test_write_xlsx_strips_illegal_chars(tmp_path):
    p = tmp_path / "x.xlsx"
    write_xlsx(str(p), [spirit(1, "[灵初]坏\x07字", [skill("1", "技\x01", desc="a\x0bb")])])
    sk = load_workbook(str(p))["技能表"]
    assert sk["B2"].value == "[灵初]坏字" and sk["F2"].value == "技" and sk["G2"].value == "ab"
