"""元魂、星神、星灵的增减伤乘区（合成战斗）。"""
import json
import math

import pytest

from aoqi_sim.effects import PluginError
from aoqi_sim.engine import Engine
from aoqi_sim.model import InputError
from aoqi_sim.plugins import load_plugin
from aoqi_sim.rules import DEFAULT_RULES, merge_rules
from aoqi_sim.rules.hit import hit_damage
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def synthetic_plugin(pid, effect):
    return load_plugin({"id": pid, "name": pid, "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身", "do": [effect]}]})


SOURCE_PLUGINS = {
    "测试:元魂增伤": synthetic_plugin("测试:元魂增伤", {
        "effect": "伤害提升", "value": 0.05, "zone": "元魂"}),
    "测试:元魂减伤": synthetic_plugin("测试:元魂减伤", {
        "effect": "受伤减少", "value": 0.05, "zone": "元魂"}),
    "测试:星神减伤": synthetic_plugin("测试:星神减伤", {
        "effect": "受伤减少", "value": 0.18, "zone": "星神"}),
    "测试:星灵条件增伤": synthetic_plugin("测试:星灵条件增伤", {
        "effect": "条件修正", "key": "伤害提升", "value": 0.25, "zone": "星灵",
        "when": {"target.base_job": "神盾"}}),
}


def duel(attacker_plugins=(), target_plugins=(), rules=None, target_job=None):
    attacker = make_unit(0, 1, 0, hp=10000, pa=600, ma=100, pd=100, md=100,
                         plugins=list(attacker_plugins))
    target = make_unit(1, 2, 0, hp=10000, pa=100, ma=50, pd=50, md=50,
                       plugins=list(target_plugins), job=target_job)
    active_rules = {"restraint": "off"}
    active_rules.update(rules or {})
    eng = Engine(make_input([attacker, target], max_rounds=1, rules=active_rules), SOURCE_PLUGINS)
    eng.halt_on_end = False
    eng.begin()
    return eng


def hit(eng):
    value = eng.strike("0:1", "1:2", 1.0, "合成测试", judgment={"critical": False, "block": False})
    event = [event for event in eng.log if event["type"] == "伤害"][-1]
    return value, event


def test_hit_damage_multiplies_source_zones_by_default_and_ignores_them_in_add_mode():
    value, notes = hit_damage(
        1000, 400, 2, 0, 0.30, False, False, DEFAULT_RULES, zone_down=0.95,
    )
    old_value, old_notes = hit_damage(
        1000, 400, 2, 0, 0.30, False, False, {"source_zones": "add"}, zone_factor=0.95,
    )

    assert value == math.floor(600 * 2 * 0.7 * 0.95) == 798
    assert "来源减伤乘区 ×0.9500" in notes
    assert old_value == 840
    assert "旧选项退回末尾取整" in old_notes


def test_awakening_reduction_multiplies_separately_from_status_reduction():
    eng = duel(target_plugins=("测试:元魂减伤",))
    eng.add_status("1:2", Status("受伤降低", "合成测试", params={"value": 0.30}), "合成测试")

    value, event = hit(eng)
    parts = event["components"]

    assert value == math.floor(550 * 0.7 * 0.95) == 365
    assert parts["zones_down"] == {"元魂": 0.05}
    assert parts["taken_down"] == 0.30
    assert parts["zone_factor"] == pytest.approx(0.95)
    assert parts["source_zones"] == "mul"
    rate_event = next(event for event in eng.log if event["type"] == "效果" and event.get("key") == "受伤减少")
    assert rate_event["zone"] == "元魂"


def test_source_zones_add_mode_merges_tagged_rates_into_additive_mods():
    eng = duel(target_plugins=("测试:元魂减伤",), rules={"source_zones": "add"})
    eng.add_status("1:2", Status("受伤降低", "合成测试", params={"value": 0.30}), "合成测试")

    value, event = hit(eng)
    parts = event["components"]

    assert value == math.floor(550 * 0.65) == 357
    assert parts["taken_down"] == 0.35
    assert parts["zones_down"] == {}
    assert parts["zone_factor"] == 1.0
    assert parts["source_zones"] == "add"


def test_awakened_damage_and_stargod_reduction_use_separate_zone_factors():
    eng = duel(attacker_plugins=("测试:元魂增伤",), target_plugins=("测试:星神减伤",))

    value, event = hit(eng)
    parts = event["components"]

    assert value == math.floor(550 * 1.05 * 0.82) == 473
    assert parts["zones_up"] == {"元魂": 0.05}
    assert parts["zones_down"] == {"星神": 0.18}
    assert parts["zone_factor"] == pytest.approx(1.05 * 0.82)


def test_starlight_conditional_zone_applies_only_against_shield_job():
    shield = duel(attacker_plugins=("测试:星灵条件增伤",), target_job="24")
    other = duel(attacker_plugins=("测试:星灵条件增伤",), target_job="21")
    old = duel(attacker_plugins=("测试:星灵条件增伤",), target_job="24",
               rules={"source_zones": "add"})

    shield_value, shield_event = hit(shield)
    other_value, other_event = hit(other)
    old_value, old_event = hit(old)

    assert shield_value == math.floor(550 * 1.25) == 687
    assert shield_event["components"]["zones_up"] == {"星灵": 0.25}
    assert shield_event["components"]["damage_up"] == 0
    assert shield.units["0:1"].conditional[0]["zone"] == "星灵"
    conditional_event = next(event for event in shield.log if event.get("effect") == "条件修正")
    assert conditional_event["zone"] == "星灵"
    assert other_value == 550 and other_event["components"]["zones_up"] == {}
    assert old_value == 687 and old_event["components"]["damage_up"] == 0.25
    assert old_event["components"]["zone_factor"] == 1.0


def test_bonus_values_add_within_one_zone_and_are_logged_with_zone():
    eng = duel()
    eng.add_bonus("0:1", "伤害提升", 0.1, "flat", "合成测试", zone="同一来源")
    eng.add_bonus("0:1", "伤害提升", 0.2, "flat", "合成测试", zone="同一来源")

    value, event = hit(eng)

    assert eng.units["0:1"].zone_mods() == {"同一来源": {"伤害提升": pytest.approx(0.3)}}
    assert value == 715
    assert event["components"]["zones_up"] == {"同一来源": pytest.approx(0.3)}
    assert event["components"]["zone_factor"] == pytest.approx(1.3)
    assert [effect["zone"] for effect in eng.log if effect["type"] == "效果" and effect.get("key") == "伤害提升"] == [
        "同一来源", "同一来源"]


def test_conditionals_with_different_zones_do_not_deduplicate():
    eng = duel()
    eng.add_conditional("0:1", "伤害提升", 0.1, source="合成测试", zone="元魂")
    eng.add_conditional("0:1", "伤害提升", 0.1, source="合成测试", zone="星灵")

    value, event = hit(eng)

    assert len(eng.units["0:1"].conditional) == 2
    assert value == math.floor(550 * 1.1 * 1.1) == 665
    assert event["components"]["zones_up"] == {"元魂": 0.1, "星灵": 0.1}
    assert event["components"]["zone_factor"] == pytest.approx(1.21)


def contains_zone(value):
    if isinstance(value, dict):
        return "zone" in value or any(contains_zone(item) for item in value.values())
    if isinstance(value, list):
        return any(contains_zone(item) for item in value)
    return False


@pytest.mark.parametrize("path", ["plugins/badges/觉醒增伤.json", "plugins/badges/觉醒减伤.json"])
def test_awakening_plugins_use_their_own_zone(path):
    # 精灵试用对照：觉醒增伤单独 ×1.05，增伤与减伤同时存在为 1.05×0.95（相乘）
    with open(path, "r", encoding="utf-8") as plugin_file:
        plugin = json.load(plugin_file)
    blocks = [block for trigger in plugin["triggers"] for block in trigger["do"]]
    assert [block.get("zone") for block in blocks] == ["元魂觉醒"]


@pytest.mark.parametrize("path", [
    "plugins/stargods/神圣守护.json",
    "plugins/astrolabe/星运·神盾克星.json",
])
def test_real_source_plugins_remain_unzoned(path):
    with open(path, "r", encoding="utf-8") as plugin_file:
        plugin = json.load(plugin_file)
    assert not contains_zone(plugin)


@pytest.mark.parametrize("zone", [7, ""])
def test_zone_field_requires_nonempty_string(zone):
    plugin = {"id": "测试", "name": "测试", "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身", "do": [
            {"effect": "伤害提升", "value": 0.1, "zone": zone}]}]}

    with pytest.raises(PluginError, match="非空字符串"):
        load_plugin(plugin)


def test_conditional_zone_only_supports_damage_up_and_taken_down():
    plugin = {"id": "测试", "name": "测试", "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身", "do": [
            {"effect": "条件修正", "key": "暴伤提升", "value": 0.1, "zone": "星灵"}]}]}

    with pytest.raises(PluginError, match="条件修正的 zone 只适用于伤害提升、受伤减少"):
        load_plugin(plugin)


def test_source_zones_rule_validation_and_default():
    assert DEFAULT_RULES["source_zones"] == "mul"
    assert merge_rules({"source_zones": "add"})["source_zones"] == "add"
    with pytest.raises(InputError, match="source_zones"):
        merge_rules({"source_zones": "other"})
