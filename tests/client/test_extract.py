import os

import pytest

from aoqi_client.avm import Call, Ref
from aoqi_client.extract import (ExtractError, create_param_names, extract_buffer_names,
                                 extract_entries, extract_pets, extract_skills)

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def read(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return f.read()


@pytest.fixture(scope="module")
def names():
    return create_param_names(read("interfaces.swf"))


@pytest.fixture(scope="module")
def pets(names):
    return extract_pets(read("petdictionarydataupdate.swf"), names)


@pytest.fixture(scope="module")
def skills():
    return extract_skills(read("battleconfig.swf"))


def test_param_names(names):
    assert len(names) == 67
    assert names[0] == "raceId" and names[1] == "orgName"
    assert names[14] == "norSkillNo" and names[45] == "skinFusion"


def test_extract_pets(pets):
    assert len(pets) == 330
    p = pets["7605"]
    assert p["orgName"] == "[灵初]万血之冠·薇斯佩拉"
    assert p["raceId"] == 7605 and p["canSeeinBook"] == 1 and p["groupRaceId"] == 0
    assert p["norSkillNo"] == 107605 and p["legendSkillNo"] == 927605
    assert p["birthPlace"] == "灵初薇斯佩拉挑战获得"
    assert pets["7606"]["groupRaceId"] == 7605  # 皮肤指向本体


def test_pets_have_no_symbolic_values(pets):
    for p in pets.values():
        for v in p.values():
            assert not isinstance(v, (Call, Ref))


def test_extract_skills(skills):
    assert len(skills) > 20000
    assert skills["107605"]["name"] == "荆冠敕令"
    assert skills["207605"]["name"] == "白玫血誓"
    assert skills["927605"]["desc"].startswith("1.拥有[灵初被动]")


def test_wrong_files_raise():
    with pytest.raises(ExtractError):
        create_param_names(read("petdictionarydataupdate.swf"))
    with pytest.raises(ExtractError):
        extract_skills(read("petdictionarydataupdate.swf"))


def test_extract_entries():
    entries = extract_entries(read("battleconfig.swf"))
    assert len(entries) >= 248
    assert entries["暴伤提升"] == {"desc": "灵初正面，造成的暴击伤害倍率提升ARG", "type": "2"}
    assert entries["无敌之力"]["type"] == "1" and "[广域打击·2]" in entries["无敌之力"]["desc"]
    assert "\n" in entries["灵初被动"]["desc"] and "<br>" not in entries["灵初被动"]["desc"]


def test_extract_buffer_names():
    names = extract_buffer_names(read("battleconfig.swf"))
    assert "专用-神运奇迹阿瑞斯-灵之奇迹添加" in names


def test_extract_entries_missing_raises():
    with pytest.raises(ExtractError):
        extract_entries(read("interfaces.swf"))
