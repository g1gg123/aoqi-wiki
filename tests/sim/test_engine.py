import pytest

from aoqi_sim.engine import Engine, SimulationError
from aoqi_sim.model import InputError
from aoqi_sim.plugins import load_plugin
from aoqi_sim.rules.judge import Judge
from tests.sim.simbuild import make_input, make_unit


def kinds(result, t):
    return [e for e in result["log"] if e["type"] == t]


def test_basic_duel_runs_to_victory():
    result = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {}).run()
    hits = kinds(result, "伤害")
    assert [(h["actor"], h["target"], h["value"]) for h in hits] == [
        ("0:1", "1:2", 500), ("1:2", "0:1", 500), ("0:1", "1:2", 1000)]
    acts = kinds(result, "出手")
    assert [(a["actor"], a["kind"]) for a in acts] == [("0:1", "normal"), ("1:2", "normal"), ("0:1", "ultimate")]
    assert result["winner"] == 0 and result["reason"] == "全灭" and result["rounds"] == 2
    assert result["final"]["1:2"]["hp"] == 0 and result["final"]["1:2"]["alive"] is False
    assert kinds(result, "死亡") == [dict(kinds(result, "死亡")[0], unit="1:2", by="0:1")]
    assert [e["seq"] for e in result["log"]] == list(range(1, len(result["log"]) + 1))


def test_hero_bonus_applies_to_stats_hp_and_rates():
    hero = {"skill_id": 1, "stats": 100, "hp": 50, "damage_up": 0.25, "damage_taken_down": 0.2}
    result = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], heroes={"0": hero, "1": None}), {}).run()
    first = kinds(result, "伤害")[0]
    assert first["value"] == 750                     # 1.0 × (1 + 0.25) × (700 − 100)
    assert kinds(result, "伤害")[1]["value"] == 320  # 1.0 × (1 − 0.2) × (600 − 200)
    assert result["final"]["0:1"]["max_hp"] == 1050


def test_initial_values_override_panel():
    enemy = make_unit(1, 2, 0, initial={"max_hp": 3000, "hp": 2500, "vigour": 100, "shield": 300})
    result = Engine(make_input([make_unit(0, 1, 0), enemy]), {}).run()
    first = kinds(result, "伤害")[0]
    assert (first["shield_damage"], first["hp_damage"], first["hp_after"]) == (300, 200, 2300)
    assert kinds(result, "出手")[1]["kind"] == "ultimate"


def test_missing_panel_marks_unsupported_and_hits_round_limit():
    enemy = make_unit(1, 2, 0, panel=None, initial={"max_hp": 1000, "hp": 1000, "vigour": 50})
    result = Engine(make_input([make_unit(0, 1, 0), enemy], max_rounds=3), {}).run()
    assert result["winner"] == 1 and result["reason"] == "回合上限" and result["rounds"] == 3
    assert kinds(result, "伤害") == []
    assert len(result["unsupported"]) == 6
    assert "缺少攻防面板" in result["unsupported"][0]["message"]


def test_unknown_multiplier_is_unsupported():
    me = make_unit(0, 1, 0, normal=None)
    result = Engine(make_input([me, make_unit(1, 2, 0)], max_rounds=1), {}).run()
    assert result["unsupported"][0]["message"] == "技能 101 的伤害倍率未知"
    with pytest.raises(SimulationError, match="按设置中止：技能 101 的伤害倍率未知"):
        Engine(make_input([me, make_unit(1, 2, 0)], stop_on_unsupported=True), {}).run()


def test_speed_order_rule():
    units = [make_unit(0, 1, 0, speed=100), make_unit(0, 3, 1, speed=200), make_unit(1, 2, 0, hp=10 ** 6)]
    result = Engine(make_input(units, max_rounds=1, rules={"order": "speed"}), {}).run()
    assert kinds(result, "出手")[0]["actor"] == "0:3"


def test_kill_trigger_adds_attack_with_limit():
    p = load_plugin({"id": "scene.kill", "name": "击杀加攻", "status": "待验证", "triggers": [
        {"when": "击杀", "if": {"actor.side": "己阵"}, "target": "己阵全体", "limit": {"per_battle": 1},
         "do": [{"effect": "属性加成", "stat": "双攻", "value": 100}]}]})
    # 敌方两只速度合计 200 > 100，第 1 回合敌方先手；第二只敌人攻击很低，保证我方活到第 2 回合
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=400), make_unit(1, 3, 1, hp=10 ** 6, pa=150)]
    data = make_input(units, max_rounds=2, plugins={"0": ["scene.kill"], "1": []})
    result = Engine(data, {"scene.kill": p}).run()
    effects = kinds(result, "效果")
    assert [(e["unit"], e["key"], e["value"]) for e in effects] == [("0:1", "超物攻", 100), ("0:1", "超魔攻", 100)]
    mine = [h["value"] for h in kinds(result, "伤害") if h["actor"] == "0:1"]
    assert mine == [500, 1200]          # 第 2 回合超杀：2.0 × (700 − 100)
    assert result["reason"] == "回合上限"


def test_missing_plugin_is_rejected():
    data = make_input([make_unit(0, 1, 0, plugins=["skill.none"]), make_unit(1, 2, 0)])
    with pytest.raises(InputError, match="不存在的插件 skill.none"):
        Engine(data, {})


def test_trigger_loop_raises():
    counter = {"id": "skill.counter", "name": "反击", "status": "待验证", "triggers": [
        {"when": "受击", "if": {"target.is_owner": True}, "target": "行动者",
         "do": [{"effect": "百分比伤害", "multiplier": 0.01}]}]}
    p = load_plugin(counter)
    units = [make_unit(0, 1, 0, hp=10 ** 9, plugins=["skill.counter"]),
             make_unit(1, 2, 0, hp=10 ** 9, plugins=["skill.counter"])]
    with pytest.raises(SimulationError, match="触发链"):
        Engine(make_input(units), {"skill.counter": p}).run()


def test_event_cap_raises():
    with pytest.raises(SimulationError, match="事件数超过上限"):
        Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {}, max_events=5).run()


def test_injected_judgement_forces_crit():
    judge = Judge(seed=0, injected={("0:1", "1:2", 1): {"critical": True, "block": False}})
    result = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {}, judge=judge).run()
    first = kinds(result, "伤害")[0]
    assert first["value"] == 980 and first["critical"] and first["injected"]


def test_resource_effect_respects_cap():
    p = load_plugin({"id": "skill.soul", "name": "收魂", "status": "待验证", "triggers": [
        {"when": "出手后", "if": {"actor.is_owner": True},
         "do": [{"effect": "改阵营资源", "resource": "通灵之魂", "value": 5, "side": "己阵"}]}]})
    units = [make_unit(0, 1, 0, hp=10 ** 6, plugins=["skill.soul"]), make_unit(1, 2, 0, hp=10 ** 6)]
    data = make_input(units, max_rounds=4, resources={"0": {"通灵之魂": {"value": 0, "max": 14}}, "1": {}})
    result = Engine(data, {"skill.soul": p}).run()
    assert [e["after"] for e in kinds(result, "阵营资源")] == [5, 10, 14, 14]
