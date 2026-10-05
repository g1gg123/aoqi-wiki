"""英雄技增减伤使用独立乘区（合成数据）。"""
import math

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.model import InputError
from aoqi_sim.rules import DEFAULT_RULES, merge_rules
from aoqi_sim.rules.hit import hit_damage
from tests.sim.simbuild import make_input, make_unit


def hero(damage_up=0.25, damage_taken_down=0.2):
    return {"skill_id": 1, "stats": 0, "hp": 0, "damage_up": damage_up,
            "damage_taken_down": damage_taken_down}


def engine(rules=None, attacker_hero=None, target_hero=None):
    data = make_input(
        [make_unit(0, 1, 0, pa=1000), make_unit(1, 2, 0, pa=100, pd=400)],
        heroes={"0": attacker_hero, "1": target_hero},
        rules=rules or {},
    )
    return Engine(data, {})


def hit_event(eng):
    return next(event for event in eng.log if event["type"] == "伤害")


def test_hit_damage_uses_independent_hero_rate_multipliers_by_default():
    value, notes = hit_damage(
        1000, 400, 2, 0.1, 0, False, False, DEFAULT_RULES,
        hero_up=0.25, hero_down=0.2,
    )

    assert value == math.floor(2 * 1.1 * 600 * 1.25 * 0.8) == 1320
    assert "英雄技伤害提升 ×1.2500（独立乘区）" in notes
    assert "英雄技受伤减少 ×0.8000（独立乘区）" in notes


def test_hit_damage_add_mode_uses_values_already_in_other_rate_arguments():
    value, _ = hit_damage(
        1000, 400, 2, 0.35, 0.2, False, False, {"hero_rates": "add"},
        hero_up=0.25, hero_down=0.2,
    )

    assert value == 1380


def test_hit_damage_reports_non_unit_hero_factor_and_defaults_old_rules_to_mul():
    value, notes = hit_damage(
        1000, 400, 1, 0, 0, False, False, {}, hero_up=0.25,
    )

    assert value == 750
    assert "英雄技伤害提升 ×1.2500（独立乘区）" in notes


def test_engine_default_keeps_hero_rates_out_of_other_rate_components():
    eng = engine(attacker_hero=hero(), target_hero=hero())

    value = eng.strike("0:1", "1:2", 1, "合成测试", judgment={"critical": False, "block": False})
    event = hit_event(eng)
    parts = event["components"]

    assert value == 600  # 1 × (1000 − 400) × 1.25 × 0.8
    assert parts["hero_up"] == 0.25 and parts["hero_down"] == 0.2
    assert parts["damage_up"] == 0 and parts["taken_down"] == 0
    assert parts["hero_rates"] == "mul"


def test_engine_add_mode_merges_hero_rates_into_other_rate_components():
    eng = engine(rules={"hero_rates": "add"}, attacker_hero=hero(), target_hero=hero())

    value = eng.strike("0:1", "1:2", 1, "合成测试", judgment={"critical": False, "block": False})
    parts = hit_event(eng)["components"]

    assert value == 630  # 1 × (1000 − 400) × (1 + 0.25 − 0.2)
    assert parts["damage_up"] == 0.25 and parts["taken_down"] == 0.2
    assert parts["hero_up"] == 0.25 and parts["hero_down"] == 0.2
    assert parts["hero_rates"] == "add"


def test_engine_without_target_hero_applies_only_attacker_hero_rate():
    eng = engine(attacker_hero=hero(), target_hero=None)

    value = eng.strike("0:1", "1:2", 1, "合成测试", judgment={"critical": False, "block": False})
    parts = hit_event(eng)["components"]

    assert value == 750  # 1 × (1000 − 400) × 1.25
    assert parts["hero_up"] == 0.25 and parts["hero_down"] == 0.0


def test_hero_rates_rule_rejects_unknown_values():
    with pytest.raises(InputError, match="hero_rates"):
        merge_rules({"hero_rates": "other"})
