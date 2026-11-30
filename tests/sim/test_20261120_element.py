# -*- coding: utf-8 -*-
"""F19 七个元素 / 赋能技插件（2026-11-20 新版原文）的插件级校验。

只读 output/lingchu.json 的官方原文与 plugins/element/*.json，不跑引擎：

* source.text 必须与新版原文逐字一致（旧版文字一律不接受）；
* id / 文件名 / 触发器结构与关键数值按 2026-11-23 规格 §2.19 锁定。

引擎行为由 tests/e2e_lingchu 的 f19 用例负责，本文件只保证插件本身没有退化。
"""
import json
import os

import pytest

from aoqi_sim.plugins import load_plugin

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGIN_DIR = os.path.join(ROOT, "plugins", "element")
LINGCHU_PATH = os.path.join(ROOT, "output", "lingchu.json")

# 技能号 -> 插件文件名（新增/改名时两处一起改）
FILES = {
    507688: "507688-卡拉.json",
    507692: "507692-诺雅.json",
    507395: "507395-白起.json",
    507516: "507516-乾坤.json",
    507549: "507549-路西法.json",
    507096: "507096-奈非利塔.json",
    506861: "506861-元皇.json",
}


@pytest.fixture(scope="module")
def lingchu():
    with open(LINGCHU_PATH, encoding="utf-8") as stream:
        return json.load(stream)


def official_text(catalog, skill_id):
    """output/lingchu.json 里该技能号的官方原文（desc，逐字）。"""
    for spirit in catalog.get("spirits") or ():
        for skill in spirit.get("skills") or ():
            if str(skill.get("skill_id")) == str(skill_id):
                return skill.get("desc") or ""
    raise AssertionError("output/lingchu.json 里没有技能 %s" % skill_id)


def plugin_of(skill_id):
    path = os.path.join(PLUGIN_DIR, FILES[skill_id])
    assert os.path.isfile(path), path
    with open(path, encoding="utf-8-sig") as stream:
        return load_plugin(json.load(stream), path)


def effects_of(trigger):
    return trigger["do"]


def names_of(trigger):
    return [effect.get("name") for effect in effects_of(trigger)
            if effect.get("effect") == "加状态"]


def with_effect(trigger, name):
    return [effect for effect in effects_of(trigger) if effect.get("effect") == name]


# ---------------------------------------------------------------- 通用：文件与原文

@pytest.mark.parametrize("skill_id", sorted(FILES))
def test_plugin_file_id_and_official_text(lingchu, skill_id):
    plugin = plugin_of(skill_id)
    assert plugin["id"] == "元素技:%d" % skill_id, plugin["id"]
    assert plugin["status"] in ("文档确认", "实战验证", "待验证"), plugin["status"]
    assert str(plugin["source"].get("skill_id")) == str(skill_id), plugin["source"]
    # 新版原文逐字一致（换行也一致）
    assert plugin["source"]["text"] == official_text(lingchu, skill_id), plugin["source"]["text"]


@pytest.mark.parametrize("skill_id", sorted(FILES))
def test_plugin_file_name_carries_skill_id(skill_id):
    assert FILES[skill_id].startswith("%d-" % skill_id)


# ---------------------------------------------------------------- 507688 卡拉

def test_kala_grants_activation_and_row_vigor_drain():
    plugin = plugin_of(507688)
    activation = plugin["triggers"][0]

    assert activation["when"] == "开战"
    assert activation["target"] == "己阵指定神属性精灵"
    assert activation["filter"] == {"element": "28"}
    assert names_of(activation) == ["元素活化"]

    # 「己阵一横排使用的神幻精灵数量 >= 3」：一律 x 轴（slot % 3，官方口径）；
    # 不为 tier3 f14 的 slot//3 几何保留 y 轴对冲（B3 已登记的测试冲突，见插件 note）
    drains = [trigger for trigger in plugin["triggers"]
              if with_effect(trigger, "改气势")]
    assert len(drains) == 1, plugin["triggers"]
    [drain] = drains
    assert drain["when"] == "开战"
    assert drain["target"] == "敌阵同横排首位"
    assert drain["if"] == {"team.row_element_count_gte": {"axis": "x", "element": "28", "n": 3}}
    [vigour] = with_effect(drain, "改气势")
    assert vigour["value"] == -100
    # 「目标可消耗 165 点[抵抗之力]令该效果无效」
    assert vigour["cost"] == {"kind": "抵抗之力", "value": 165}


# ---------------------------------------------------------------- 507692 诺雅

def test_nuoya_grants_moon_bloom_and_revive_rules():
    plugin = plugin_of(507692)
    activation = plugin["triggers"][0]

    assert activation["filter"] == {"element": "28"}
    assert sorted(names_of(activation)) == ["元素活化", "幻月绽星"]

    # 「前 3 个大回合，全阵每个大回合可触发 2 次」：两条同形触发器共享 group 额度，
    # 一次出手结算 2 位死亡神幻精灵；第 4 个大回合起 round.lte 3 挡住。
    revives = [trigger for trigger in plugin["triggers"]
               if with_effect(trigger, "回血")]
    assert len(revives) == 2, plugin["triggers"]
    for revive in revives:
        assert revive["when"] == "出手结算后"
        assert revive["if"] == {"actor.status": "幻月绽星", "round.lte": 3}
        assert revive["target"] == "己阵死亡神幻精灵1位"
        assert revive["limit"] == {"per_round": 2, "group": "幻月绽星"}
        [heal] = with_effect(revive, "回血")
        assert heal["base_hp_rate"] == 0.5
        assert heal.get("revive") is True


# ---------------------------------------------------------------- 507395 白起

def test_baiqi_grants_shield_quarter_base_hp_and_activation():
    plugin = plugin_of(507395)
    [trigger] = plugin["triggers"]
    assert trigger["filter"] == {"element": "25"}
    [shield] = with_effect(trigger, "加灵盾")
    # 2026-11-30 竞技场 bi_44723024834 / bi_44723076993 实证：灵盾基数取施放者 owner 基础生命 25%
    assert shield == {"effect": "加灵盾", "base_hp_rate": 0.25, "base": "owner"}
    assert names_of(trigger) == ["元素活化"]


# ---------------------------------------------------------------- 507516 乾坤

def test_qian_grants_one_hit_immune_and_activation():
    plugin = plugin_of(507516)
    [trigger] = plugin["triggers"]
    assert trigger["filter"] == {"element": "26"}
    assert names_of(trigger) == ["元素活化", "免疫"]
    [immune] = [effect for effect in with_effect(trigger, "加状态")
                if effect["name"] == "免疫"]
    # 「持续 1 次受击」：第 2 击照常生效
    assert immune["duration"] == {"unit": "受击", "left": 1}


# ---------------------------------------------------------------- 507549 路西法

def test_lucifer_row_fire_grant_and_resist_176():
    plugin = plugin_of(507549)
    activation, bonus = plugin["triggers"][0], plugin["triggers"][1]

    assert activation["filter"] == {"element": "23"}
    assert names_of(activation) == ["元素活化"]

    assert bonus["target"] == "敌阵同横排首位"
    assert bonus["if"] == {"team.row_element_count_gte": {"axis": "x", "element": "23", "n": 2}}
    [status] = with_effect(bonus, "加状态")
    assert status["name"] == "受伤提升"
    assert status["params"] == {"value": 0.8}
    assert status["cost"] == {"kind": "抵抗之力", "value": 176}


# ---------------------------------------------------------------- 507096 奈非利塔

def test_nafei_grants_void_form_and_soul_drain_package():
    plugin = plugin_of(507096)
    grant, accumulate, spend = plugin["triggers"]

    assert grant["target"] == "自身"
    assert names_of(grant) == ["意驭虚形"]

    # 「攻击后，若目标生命值没有减少，则获得 x 点[虚形之力]（x=本次攻击倍率）」
    assert accumulate["when"] == "攻击后"
    assert accumulate["if"]["event.hp_unchanged"] is True
    [counter] = with_effect(accumulate, "改计数")
    assert counter["name"] == "虚形之力"
    assert counter["value_from_hit"] == "multiplier_pct"

    # 「完整出手后，可消耗自身 600 点[虚形之力]…每个大回合仅触发 1 次」
    assert spend["when"] == "出手结算后"
    assert spend["if"]["owner.counter_gte"] == {"name": "虚形之力", "value": 600}
    assert spend["limit"] == {"per_round": 1}
    [cost, soul, nested] = effects_of(spend)
    assert cost == {"effect": "改计数", "name": "虚形之力", "value": -600}
    assert soul == {"effect": "改阵营资源", "resource": "通灵之魂", "value": -6, "side": "敌阵"}
    assert nested["effect"] == "对选择器执行"
    assert nested["selector"] == "己阵下1位存活精灵"
    assert [effect.get("name") for effect in nested["effects"]
            if effect.get("effect") == "加状态"] == ["回气储备"]
    assert [effect.get("kind") for effect in nested["effects"]
            if effect.get("effect") == "额外出手"] == ["连携"]


# ---------------------------------------------------------------- 506861 元皇

def test_yuanhuang_entry_text_carries_half_hp_removal():
    plugin = plugin_of(506861)
    entry = plugin["source"]["entry"]
    assert entry["name"] == "元皇之力"
    # 新版词条比旧版多出「（自身生命值低于生命值上限的50%时移除）」
    assert "（自身生命值低于生命值上限的50%时移除）" in entry["text"]
    assert "200万点灵盾值" in entry["text"]


def test_yuanhuang_focus_removed_below_half_hp():
    """[集中·全体] 用引擎内建参数 until_hp_below_rate=0.5（扣血后严格小于即移除）。"""
    plugin = plugin_of(506861)
    focus = [effect for trigger in plugin["triggers"]
             for effect in with_effect(trigger, "加状态")
             if effect["name"] == "集中·全体"]
    assert focus, plugin["triggers"]
    [grant] = focus
    assert grant["params"] == {"until_hp_below_rate": 0.5}
    # 原文「自身生命值低于生命值上限的50%时移除」不需要额外触发器实现
    assert not [trigger for trigger in plugin["triggers"]
                if with_effect(trigger, "移除状态")]


def test_yuanhuang_shield_pair_still_once_per_battle():
    plugin = plugin_of(506861)
    shields = [trigger for trigger in plugin["triggers"]
               if with_effect(trigger, "加灵盾")]
    assert len(shields) == 2, plugin["triggers"]
    for trigger in shields:
        assert trigger["if"]["event.target_count_gte"] == 4
        assert trigger["limit"] == {"per_battle": 1, "group": "元皇之力",
                                    "group_mode": "same_event"}
    assert sorted(trigger["target"] for trigger in shields) == sorted(["自身", "施放者"])

def test_element_row_axis_unified_to_x():
    """507688 与 507549 的「同横排」都只用 x 轴（slot % 3），不允许任何 y 轴对冲。"""
    for skill_id in (507688, 507549):
        plugin = plugin_of(skill_id)
        axes = [trigger["if"]["team.row_element_count_gte"].get("axis", "x")
                for trigger in plugin["triggers"]
                if "team.row_element_count_gte" in trigger["if"]]
        assert axes, plugin["triggers"]
        assert set(axes) == {"x"}, (skill_id, axes)
