import os

import pytest

from aoqi_client.progconfig import ConfigError, load_config
from tests.client.build import binary_data, make_swf, symbol_class

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
MODULES = ("petbadgeservice", "astrolabeservice", "stargodservice", "sacredequipmentservice")


def read(name):
    with open(os.path.join(FIX, name + ".swf"), "rb") as f:
        return f.read()


@pytest.fixture(scope="module")
def files():
    return {m: read(m) for m in MODULES}


@pytest.fixture(scope="module")
def cfg(files):
    return load_config(files)


def test_badge(cfg):
    b = cfg.badge[616]
    assert b["name"] == "神盾·锤炼技巧" and b["type"] == 0
    assert b["levels"][7]["name"] == "7级神盾·锤炼技巧"
    assert "抵抗之力+84#强化之力+100" in b["levels"][7]["props"]
    assert "[强化之力]+100点" in b["levels"][7]["effect"]
    ex = cfg.badge[403]
    assert (ex["name"], ex["type"], ex["props"], ex["levels"]) == ("通灵师元魂-减伤速度", 1, "速度+10", {})
    assert ex["effect"] == "减伤+5%，速度+10"


def test_astrolabe(cfg):
    assert cfg.astrolabe[0]["kind"] == "核心" and cfg.astrolabe[0]["name"] == "星迹·核心"
    assert cfg.astrolabe[1]["kind"] == "连结" and cfg.astrolabe[1]["basic"] == "全属性率+0.03"
    t = cfg.astrolabe[353]
    assert (t["name"], t["kind"], t["twinkle_props"]) == ("星灵·闪避与强化", "星灵", "闪避率+0.60#强化之力+150")
    assert t["twinkle_desc"] == "闪避率+60%，[强化之力]+150点"
    assert cfg.astrolabe[420]["kind"] == "专属星灵" and cfg.astrolabe[420]["name"] == "星灵·女帝"


def test_stargod(cfg):
    g = cfg.stargod[67]
    assert g["name"] == "有如神助" and g["levels"][8]["props"] == "暴击率+0.66"
    assert "{" not in g["levels"][8]["desc"] and "66%" in g["levels"][8]["desc"]
    assert cfg.stargod[80]["name"] == "万变红星"
    assert cfg.stargod[1]["levels"] == {}           # 碎片类条目没有等级


def test_shenjue(cfg):
    assert cfg.shenjue[1042]["name"] == "神·通灵师源兽"
    assert "疾风鸟" in cfg.shenjue[1042]["desc"]
    assert len(cfg.shenjue) > 50


def test_missing_xml(files):
    broken = dict(files, petbadgeservice=make_swf([binary_data(1, b"<x/>"), symbol_class([(1, "Other")])]))
    with pytest.raises(ConfigError, match="petbadgeservice 中找不到 PetBadgeConfig_sXMLClass"):
        load_config(broken)


def test_bad_xml(files):
    swf = make_swf([binary_data(1, b"<config><s"), symbol_class([(1, "a.Sgsv3Config_sXMLClass")])])
    with pytest.raises(ConfigError, match="不是有效的 XML"):
        load_config(dict(files, stargodservice=swf))


def test_missing_shenjue_table(files):
    with pytest.raises(ConfigError, match="SACRED_EQUIPMENT_CONFIG"):
        load_config(dict(files, sacredequipmentservice=files["petbadgeservice"]))
