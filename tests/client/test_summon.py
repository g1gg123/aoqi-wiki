"""召唤图鉴解析（合成数据）。"""
import pytest

from aoqi_client.summon import base_race, build_atlas, expand_pairs, render_markdown

DICTIONARY = {
    "100": {"raceId": 100, "orgName": "召唤师", "groupRaceId": 0},
    "101": {"raceId": 101, "orgName": "召唤师皮肤", "groupRaceId": 100},
    "200": {"raceId": 200, "orgName": "契约兽", "groupRaceId": 0},
    "201": {"raceId": 201, "orgName": "契约兽皮肤", "groupRaceId": 200},
    "300": {"raceId": 300, "orgName": "旧契约兽", "groupRaceId": 0},
}


def test_expand_pairs_crosses_hash_groups():
    pairs = expand_pairs({"100#101_200#201": "1", "100_300": "0.4"})
    assert pairs == {(100, 200): 1.0, (100, 201): 1.0, (101, 200): 1.0, (101, 201): 1.0, (100, 300): 0.4}


def test_expand_pairs_rejects_bad_key():
    with pytest.raises(ValueError):
        expand_pairs({"100": "1"})


def test_base_race_follows_group_chain():
    assert base_race(101, DICTIONARY) == 100
    assert base_race(999, DICTIONARY) == 999


def test_build_atlas_merges_skins_and_drops_zero():
    atlas = build_atlas({"100#101_200#201": "1", "101_300": "0.4", "100_999": "0"}, DICTIONARY)
    assert atlas["summoners"] == {100: {200: 1.0, 300: 0.4}}
    assert atlas["contracts"] == {200: {100: 1.0}, 300: {100: 0.4}}
    assert (atlas["raw_count"], atlas["pair_count"]) == (3, 5)


def test_render_markdown_lists_both_directions():
    atlas = build_atlas({"100_200": "1", "100_300": "0.4"}, DICTIONARY)
    text = render_markdown(atlas, DICTIONARY, "测试")
    assert "- **100 召唤师**（2 种）：系数 1：200 契约兽；系数 0.4：300 旧契约兽" in text
    assert "- **200 契约兽**：系数 1：100 召唤师" in text
