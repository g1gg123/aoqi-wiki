import pytest

from aoqi_client.lingchu import (NOT_FOUND, build_spirits, clean_desc, collect_entries,
                                 is_lingchu_main, load_overrides, missing_skills, split_name)


def pet(rid, name, see=1, group=0, **skills):
    p = {"raceId": rid, "orgName": name, "canSeeinBook": see, "groupRaceId": group,
         "quality": "SSS", "birthPlace": "活动获得", "desc": "简介<br>第二行",
         "norSkillNo": 0, "ultSkillNo": 0, "ultSuperSkillNo": 0, "heroSkillNo": 0,
         "transformSkillNo": 0, "psychicsSkillNo": 0, "yuanLiSkillNo": 0,
         "dragonJobSkillNo": 0, "largeSkillNo": 0, "legendSkillNo": 0}
    p.update(skills)
    return p


SKILLS = {
    "107605": {"name": "荆冠敕令", "desc": "<font color='#00FFFF'>攻击1位精灵</font>"},
    "207605": {"name": "白玫血誓", "desc": "攻击&amp;出手"},
    "927605": {"name": "薇斯佩拉天命技", "desc": "1.拥有[灵初被动]；<br>2.拥有[坚固防御·200]"},
}


def test_is_lingchu_main():
    assert is_lingchu_main(pet(1, "[灵初]甲·乙"))
    assert is_lingchu_main(pet(1, "[灵初]甲·乙", group="0"))
    assert is_lingchu_main(pet(1, "[灵初]甲·乙", group=None))
    assert not is_lingchu_main(pet(1, "[灵初]甲·乙", see=0))      # 隐藏变体
    assert not is_lingchu_main(pet(1, "[灵初]甲·乙", group=7605))  # 皮肤
    assert not is_lingchu_main(pet(1, "月下玫瑰·薇斯佩拉"))
    assert not is_lingchu_main({"orgName": None})


def test_clean_desc():
    assert clean_desc("<font color='#00FFFF'>攻击</font><br>2.拥有&lt;x&gt;") == "攻击\n2.拥有<x>"
    assert clean_desc("a<BR/>b") == "a\nb"
    assert clean_desc(None) == ""


def test_split_name():
    assert split_name("[灵初]万血之冠·薇斯佩拉") == ("万血之冠", "薇斯佩拉")
    assert split_name("[灵初]无点号") == ("", "无点号")


def test_build_spirits_skills_and_order():
    pets = {
        "7605": pet(7605, "[灵初]万血之冠·薇斯佩拉", norSkillNo=107605, ultSkillNo=207605,
                    legendSkillNo=927605, yuanLiSkillNo=706799),
        "7606": pet(7606, "月下玫瑰·薇斯佩拉", group=7605, norSkillNo=107606),
        "100": pet(100, "[灵初]旧·精灵", norSkillNo="107605"),
    }
    out = build_spirits(pets, SKILLS)
    assert [s["race_id"] for s in out] == [7605, 100]
    s = out[0]
    assert (s["title"], s["spirit"], s["quality"], s["obtain"], s["desc"], s["form"]) == \
        ("万血之冠", "薇斯佩拉", "SSS", "活动获得", "简介\n第二行", "")
    assert [(k["category"], k["skill_id"], k["name"]) for k in s["skills"]] == [
        ("普通技", "107605", "荆冠敕令"), ("超杀技", "207605", "白玫血誓"),
        ("元力技", "706799", NOT_FOUND), ("神运技", "927605", "薇斯佩拉天命技")]
    assert s["skills"][0]["desc"] == "攻击1位精灵"
    assert s["skills"][1]["desc"] == "攻击&出手"
    assert s["skills"][2]["desc"] == ""
    assert out[1]["skills"][0]["skill_id"] == "107605"   # 数字字符串照常查询


def test_zero_like_values_are_empty():
    # Review Focus 4
    out = build_spirits({"1": pet(1, "[灵初]甲·乙", norSkillNo="0", ultSkillNo="",
                                  heroSkillNo=None, legendSkillNo=0)}, SKILLS)
    assert out[0]["skills"] == []


def test_forms_numbered_by_race_id():
    pets = {str(r): pet(r, "[灵初]无尽天命·我自不休") for r in (6591, 6576, 6586)}
    pets["1"] = pet(1, "[灵初]单独·精灵")
    out = {s["race_id"]: s["form"] for s in build_spirits(pets, SKILLS)}
    assert out == {6576: "同名第1形态", 6586: "同名第2形态", 6591: "同名第3形态", 1: ""}


def test_overrides_applied():
    pets = {"7605": pet(7605, "[灵初]万血之冠·薇斯佩拉", norSkillNo=107605, ultSkillNo=207605)}
    out = build_spirits(pets, SKILLS, {"207605": {"name": "自致血誓"}, "107605": {"desc": "改"}})
    k = out[0]["skills"]
    assert (k[0]["name"], k[0]["desc"], k[0]["overridden"]) == ("荆冠敕令", "改", True)
    assert (k[1]["name"], k[1]["desc"], k[1]["overridden"]) == ("自致血誓", "攻击&出手", True)


def test_missing_skills():
    pets = {"7605": pet(7605, "[灵初]万血之冠·薇斯佩拉", yuanLiSkillNo=706799)}
    assert missing_skills(build_spirits(pets, SKILLS)) == [
        {"race_id": 7605, "name": "[灵初]万血之冠·薇斯佩拉", "field": "yuanLiSkillNo", "skill_id": "706799"}]


CLASS_TABLE = {
    "107605": {"id": 107605, "attackType": "远程", "bossSkill": 0, "ft": "伤害",
               "skillBaseType": "普攻技", "skillType": "超物攻"},
    "207605": {"id": 207605, "attackType": "近身", "bossSkill": 0, "ft": "伤害",
               "skillBaseType": "超杀技", "skillType": "超魔攻"},
}
CLASS_RAW = {"107605": {"attributes": {"id": "107605", "attackType": "远程", "extra": "未知属性"}}}


def test_skills_carry_official_classification_and_keep_overrides_apart():
    """图鉴技能条目带官方分类与来源；人工修正不冒充官方分类（U08）。"""
    pets = {"7605": pet(7605, "[灵初]万血之冠·薇斯佩拉", norSkillNo=107605, ultSkillNo=207605)}
    out = build_spirits(pets, SKILLS, {"207605": {"name": "自致血誓"}}, CLASS_TABLE, CLASS_RAW)
    normal, ultimate = out[0]["skills"]
    assert normal["official"] == CLASS_TABLE["107605"]
    assert normal["official_source"] == "SkillDescConfigXML"
    assert normal["official_class"] == "普攻技/远程/超物攻/伤害"
    assert normal["kind"] == "normal" and normal["kind_source"] == "官方 skillBaseType=普攻技"
    assert normal["attack_range"] == "远程" and normal["damage_kind"] == "physical"
    assert normal["raw"]["SkillDescConfigXML"]["attributes"]["extra"] == "未知属性"
    assert normal["source_tables"] == ["SkillConfigSimple*.MAP", "SkillDescConfigXML"]
    assert normal["name_source"] == "官方配置" and normal["desc_source"] == "官方配置"
    # 人工修正只改名字，官方分类仍来自官方表，两者分开记
    assert ultimate["name"] == "自致血誓" and ultimate["name_source"] == "人工修正"
    assert ultimate["desc_source"] == "官方配置" and ultimate["official"] == CLASS_TABLE["207605"]
    assert ultimate["kind"] == "ultimate" and ultimate["damage_kind"] == "magic"
    assert normal["legacy_kind"] == "normal" and normal["slot_conflict"] is False
    assert normal["slot_expectation"] == ["普攻技"]


def test_slot_conflict_keeps_both_sides_without_swapping_fields():
    """官方分类与技能位矛盾时两者都保留，不交换技能位、不改写技能号（U08）。"""
    table = dict(CLASS_TABLE, **{"207605": {"id": 207605, "attackType": "远程", "bossSkill": 0,
                                            "ft": "伤害", "skillBaseType": "普攻技",
                                            "skillType": "超物攻"}})
    pets = {"7605": pet(7605, "[灵初]万血之冠·薇斯佩拉", norSkillNo=107605, ultSkillNo=207605)}
    out = build_spirits(pets, SKILLS, None, table)
    ultimate = out[0]["skills"][1]
    assert ultimate["field"] == "ultSkillNo" and ultimate["skill_id"] == "207605"
    assert ultimate["kind"] == "normal" and ultimate["kind_conflict"] is True
    assert ultimate["slot_conflict"] is True and "不交换技能位" in ultimate["slot_conflict_note"]


def test_missing_classification_table_is_marked_as_fallback():
    """没有官方分类表时照常导出，但每条技能写明兜底来源（U08）。"""
    pets = {"7605": pet(7605, "[灵初]万血之冠·薇斯佩拉", norSkillNo=107605)}
    out = build_spirits(pets, SKILLS)
    skill = out[0]["skills"][0]
    assert skill["official"] is None and skill["official_source"] is None
    assert skill["kind"] == "normal" and "技能号首位启发式" in skill["kind_source"]
    assert skill["attack_range"] is None and skill["damage_kind"] is None
    assert "缺少 SkillDescConfigXML 分类表" in skill["class_diagnostics"][0]
    assert skill["source_tables"] == ["SkillConfigSimple*.MAP"]


def test_load_overrides(tmp_path):
    assert load_overrides(str(tmp_path / "无.json")) == {}
    p = tmp_path / "o.json"
    # Review Focus 3：记事本保存的 UTF-8 带 BOM
    p.write_bytes('{"207605": {"name": "自致血誓"}}'.encode("utf-8-sig"))
    assert load_overrides(str(p)) == {"207605": {"name": "自致血誓"}}
    p.write_text("{坏的", encoding="utf-8")
    with pytest.raises(ValueError, match="o.json"):
        load_overrides(str(p))
    p.write_text("[1]", encoding="utf-8")
    with pytest.raises(ValueError):
        load_overrides(str(p))


def test_invalid_race_id_raises_readable_error():
    # 审查 Important #1：raceId 无效时给出带精灵名的 ValueError
    with pytest.raises(ValueError, match="万血之冠"):
        build_spirits({"1": pet(None, "[灵初]万血之冠·薇斯佩拉")}, SKILLS)


ENTRIES = {
    "无敌之力": {"desc": "出手前，可消耗1点[无敌之力]：获得[广域打击·2]与[暴击蓄力·50%]", "type": "1"},
    "广域打击": {"desc": "群体攻击时，攻击目标数量增加ARG", "type": "2"},
    "暴击蓄力": {"desc": "出手前，获得暴击率提升ARG", "type": "2"},
    "灵初被动": {"desc": "免疫初级负面效果", "type": "2"},
    "受伤降低": {"desc": "受到的伤害降低ARG", "type": "2"},
    "集中·横向": {"desc": "带点号的完整名称", "type": "2"},
}


def test_build_spirits_lists_referenced_entries():
    skills = {"927000": {"name": "天命技", "desc": "1.拥有[灵初被动]；2.获得2点[无敌之力]；[灵初被动]"}}
    out = build_spirits({"1": pet(1, "[灵初]甲·乙", legendSkillNo=927000)}, skills)
    assert out[0]["skills"][0]["entries"] == ["灵初被动", "无敌之力"]     # 去重且保持出现顺序


def test_collect_entries_expands_recursively_and_fills_args():
    spirits = [{"race_id": 1, "name": "[灵初]甲·乙", "skills": [
        {"skill_id": "927000", "entries": ["灵初被动", "无敌之力", "受伤降低30%", "集中·横向"]},
        {"skill_id": "207000", "entries": ["龙尊权能", "灵之奇迹", "无敌之力"]}]}]
    table, warnings = collect_entries(spirits, ENTRIES, buffer_names={"专用-神运奇迹阿瑞斯-灵之奇迹添加"})
    assert list(table) == ["灵初被动", "无敌之力", "受伤降低30%", "集中·横向", "广域打击·2", "暴击蓄力·50%"]
    assert table["广域打击·2"] == {"base": "广域打击", "arg": "2", "type": "2",
                                 "desc": "群体攻击时，攻击目标数量增加2", "referenced_by": ["无敌之力"]}
    assert table["受伤降低30%"]["base"] == "受伤降低" and table["受伤降低30%"]["desc"] == "受到的伤害降低30%"
    assert table["集中·横向"]["base"] == "集中·横向" and table["集中·横向"]["arg"] == ""
    assert table["无敌之力"]["referenced_by"] == ["927000", "207000"]
    assert {(w["entry"], w["reason"]) for w in warnings} == {
        ("龙尊权能", "没有词条说明"), ("灵之奇迹", "只有状态名称，没有效果说明")}
    assert warnings[0]["skill_ids"] == ["207000"]
