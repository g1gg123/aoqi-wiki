import pytest

from aoqi_client.lingchu import (NOT_FOUND, build_spirits, clean_desc, is_lingchu_main,
                                 load_overrides, missing_skills, split_name)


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
