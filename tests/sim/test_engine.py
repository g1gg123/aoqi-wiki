import pytest

from aoqi_sim.engine import Engine, SimulationError
from aoqi_sim.model import InputError
from aoqi_sim.plugins import load_plugin
from aoqi_sim.rules.judge import Judge
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def kinds(result, t):
    return [e for e in result["log"] if e["type"] == t]


def run_target_rule(kind, enemies, **scene):
    attacker = make_unit(0, 1, 0, speed=10000)
    attacker["skills"]["normal"]["target_rule"] = {"kind": kind}
    return Engine(make_input([attacker] + enemies, max_rounds=1, **scene), {}).run()


def test_skill_target_rule_selects_highest_power_enemy():
    result = run_target_rule("战力最高", [
        make_unit(1, 2, 0, hp=100000, power_max=100),
        make_unit(1, 3, 1, hp=100000, power_max=999),
    ])
    hit = next(event for event in kinds(result, "伤害") if event["actor"] == "0:1")
    assert hit["target"] == "1:3"


def test_skill_target_rule_without_complete_power_falls_back_and_reports_unsupported():
    # E 系列 10-21 之后：按极限战力选人新增「已知战力 ≤ 白板固定值 14186 视为低于缺战力单位」的规则
    # （E 系列规格 F）。本用例验证的是「部分候选缺战力、又不能用白板阈值比较时退回按格子顺序」，
    # 所以把已知战力放到白板固定值之上，保持原口径。
    result = run_target_rule("战力最高", [
        make_unit(1, 2, 0, hp=100000, power_max=10 ** 8),
        make_unit(1, 3, 1, hp=100000),
    ])
    hit = next(event for event in kinds(result, "伤害") if event["actor"] == "0:1")
    assert hit["target"] == "1:2"
    assert any("技能 101 的选目标规则需要极限战斗力" in item["message"] for item in result["unsupported"])


def test_skill_target_rule_prioritizes_enemy_restrained_by_attacker():
    attacker = make_unit(0, 1, 0, speed=10000, element="21")
    attacker["skills"]["normal"]["target_rule"] = {"kind": "优先克制"}
    enemies = [make_unit(1, 2, 0, hp=100000, element="22"),
               make_unit(1, 3, 1, hp=100000, element="23")]
    restraint = {"coeffs": {"21": {"22": 0.8, "23": 1.5}}, "weak": 0.8, "strong": 1.2}
    result = Engine(make_input([attacker] + enemies, max_rounds=1, restraint=restraint), {}).run()
    hit = next(event for event in kinds(result, "伤害") if event["actor"] == "0:1")
    assert hit["target"] == "1:3"


def test_basic_duel_runs_to_victory():
    # 2026-11-03 受击回气（`Engine._on_hit_vigour`）生效后：开战气势 50 的防守方挨一下到 100，
    # 自己的第一次出手就是超杀，所以这场对决在 1 个回合内由 1:2 反打结束。
    result = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {}).run()
    hits = kinds(result, "伤害")
    assert [(h["actor"], h["target"], h["value"]) for h in hits] == [
        ("0:1", "1:2", 500), ("1:2", "0:1", 1000)]
    acts = kinds(result, "出手")
    assert [(a["actor"], a["kind"]) for a in acts] == [("0:1", "normal"), ("1:2", "ultimate")]
    assert result["winner"] == 1 and result["reason"] == "全灭" and result["rounds"] == 1
    assert result["final"]["0:1"]["hp"] == 0 and result["final"]["0:1"]["alive"] is False
    assert kinds(result, "死亡") == [dict(kinds(result, "死亡")[0], unit="0:1", by="1:2")]
    assert [e["seq"] for e in result["log"]] == list(range(1, len(result["log"]) + 1))


def test_hero_bonus_applies_to_stats_hp_and_rates():
    hero = {"skill_id": 1, "stats": 100, "hp": 50, "damage_up": 0.25, "damage_taken_down": 0.2}
    result = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], heroes={"0": hero, "1": None}), {}).run()
    first = kinds(result, "伤害")[0]
    assert first["value"] == 750                     # 1.0 × (1 + 0.25) × (700 − 100)
    # 2026-11-03 受击回气：1:2 挨一下到 100，还手即超杀，受伤降低 20% 仍是同一个乘区
    assert kinds(result, "伤害")[1]["value"] == 640  # 2.0 × (1 − 0.2) × (600 − 200)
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
    # 2026-11-03 受击回气：0:1 在第 1 回合就挨过打、气势到 100，第 2 回合第一次出手已是超杀
    # （2.0 × (600 − 100)）；击杀加攻 +100 后第二次 2.0 × (700 − 100) = 1200。
    assert mine == [1000, 1200]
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
    assert first["value"] == 1000 and first["critical"] and first["injected"]


def test_resource_effect_respects_cap():
    p = load_plugin({"id": "skill.soul", "name": "收魂", "status": "待验证", "triggers": [
        {"when": "出手后", "if": {"actor.is_owner": True},
         "do": [{"effect": "改阵营资源", "resource": "通灵之魂", "value": 5, "side": "己阵"}]}]})
    units = [make_unit(0, 1, 0, hp=10 ** 6, plugins=["skill.soul"]), make_unit(1, 2, 0, hp=10 ** 6)]
    data = make_input(units, max_rounds=4, resources={"0": {"通灵之魂": {"value": 0, "max": 14}}, "1": {}})
    result = Engine(data, {"skill.soul": p}).run()
    assert [e["after"] for e in kinds(result, "阵营资源")] == [5, 10, 15, 20]


def vigour_plugin():
    return load_plugin({"id": "skill.vigour", "name": "出手后加气势", "status": "待验证", "triggers": [
        {"when": "出手后", "if": {"actor.is_owner": True}, "target": "自身",
         "do": [{"effect": "改气势", "value": 25}]}]})


def counter_plugin(multiplier=1.0):
    return load_plugin({"id": "skill.counter", "name": "反击", "status": "待验证", "triggers": [
        {"when": "受击", "if": {"target.is_owner": True}, "target": "行动者",
         "do": [{"effect": "百分比伤害", "multiplier": multiplier}]}]})


def unit_vigours(result, uid):
    return [(e["source"], e["before"], e["after"]) for e in kinds(result, "气势") if e["unit"] == uid]


def test_after_action_hook_runs_before_normal_vigour_gain():
    units = [make_unit(0, 1, 0, plugins=["skill.vigour"]), make_unit(1, 2, 0, hp=10 ** 6, pa=0)]
    result = Engine(make_input(units, max_rounds=1), {"skill.vigour": vigour_plugin()}).run()
    # 设计 3.2：钩子「出手后」→ 气势变化。末条「受击」是 1:2 那一击打回来时的受击回气（+50）。
    assert unit_vigours(result, "0:1") == [("插件 skill.vigour", 50, 75), ("出手", 75, 125),
                                           ("受击", 125, 175)]


def test_after_action_hook_runs_before_ultimate_vigour_reset():
    units = [make_unit(0, 1, 0, start_vigour=50, plugins=["skill.vigour"]),
             make_unit(1, 2, 0, hp=10 ** 6, pa=0)]
    result = Engine(make_input(units, max_rounds=1), {"skill.vigour": vigour_plugin()}).run()
    # 超杀清零后再挨 1:2 的一击：受击回气 +50，所以终值是 50 而不是 0（2026-11-03）
    assert unit_vigours(result, "0:1") == [("插件 skill.vigour", 100, 125), ("出手", 125, 0),
                                           ("受击", 0, 50)]
    assert result["final"]["0:1"]["vigour"] == 50


def test_hit_hook_runs_before_damage_deduction():
    units = [make_unit(0, 1, 0, hp=10 ** 6), make_unit(1, 2, 0, hp=10 ** 6, plugins=["skill.counter"])]
    result = Engine(make_input(units, max_rounds=1), {"skill.counter": counter_plugin()}).run()
    hits = [(h["actor"], h["target"]) for h in kinds(result, "伤害")]
    assert hits[:2] == [("1:2", "0:1"), ("0:1", "1:2")]     # 受击钩子在扣血之前跑，反击伤害先入日志


def test_hit_hook_sees_target_hp_before_outer_damage():
    # 限定 per_battle 1 次，避免自伤再次触发「受击」造成无限递归
    p = load_plugin({"id": "skill.self", "name": "受击自伤", "status": "待验证", "triggers": [
        {"when": "受击", "if": {"target.is_owner": True}, "target": "自身", "limit": {"per_battle": 1},
         "do": [{"effect": "百分比伤害", "multiplier": 1.0}]}]})
    units = [make_unit(0, 1, 0, hp=10 ** 6), make_unit(1, 2, 0, hp=3000, plugins=["skill.self"])]
    result = Engine(make_input(units, max_rounds=1), {"skill.self": p}).run()
    inner = [h for h in kinds(result, "伤害") if h["actor"] == "1:2"][0]
    assert inner["hp_after"] == 2500            # 自伤时还没扣本次攻击的 500，说明钩子先于扣血


def test_counter_kill_skips_actor_vigour_and_after_hooks():
    after = load_plugin({"id": "skill.after", "name": "出手后", "status": "待验证", "triggers": [
        {"when": "出手后", "if": {"actor.is_owner": True}, "target": "自身",
         "do": [{"effect": "改气势", "value": 25}]}]})
    # 队 0 还有 0:3 活着，所以行动者被反击打死不会立刻结束战斗，能观察到它后续有没有结算
    units = [make_unit(0, 1, 0, hp=100, plugins=["skill.after"]), make_unit(0, 3, 1, hp=10 ** 6, pa=0),
             make_unit(1, 2, 0, hp=10 ** 6, plugins=["skill.counter"])]
    result = Engine(make_input(units, max_rounds=1),
                    {"skill.counter": counter_plugin(10.0), "skill.after": after}).run()
    assert result["final"]["0:1"]["hp"] == 0 and result["final"]["0:1"]["alive"] is False
    assert unit_vigours(result, "0:1") == []                       # 已死行动者不再结算自身气势
    assert [e for e in result["log"] if e.get("source") == "插件 skill.after"] == []   # 「出手后」也没跑
    assert any(e["type"] == "死亡" and e["unit"] == "0:1" for e in result["log"])


def test_nested_counter_keeps_final_state_consistent():
    units = [make_unit(0, 1, 0, hp=100), make_unit(1, 2, 0, hp=300, plugins=["skill.counter"])]
    result = Engine(make_input(units, max_rounds=3), {"skill.counter": counter_plugin(10.0)}).run()
    for uid, st in result["final"].items():
        assert (st["hp"] > 0) == st["alive"], uid                   # 不允许 hp=0 却 still alive
        if not st["alive"]:
            assert any(e["type"] == "死亡" and e["unit"] == uid for e in result["log"]), uid
    assert result["winner"] == 1 and result["final"]["1:2"]["hp"] == 300   # 反击先结束战斗，本次伤害不结算


def death_vigour_plugin():
    return load_plugin({"id": "skill.death", "name": "死亡加气势", "status": "待验证", "triggers": [
        {"when": "首次死亡", "target": "自身", "do": [{"effect": "改气势", "value": 25}]}]})


def test_death_trigger_can_target_the_dying_unit():
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=100, plugins=["skill.death"])]
    result = Engine(make_input(units, max_rounds=1), {"skill.death": death_vigour_plugin()}).run()
    assert unit_vigours(result, "1:2") == [("插件 skill.death", 50, 75)]     # 死亡单位自己被选中，气势 +25


def test_dead_owner_does_not_fire_on_other_units_death():
    units = [make_unit(0, 1, 0, hp=10 ** 6), make_unit(1, 2, 0, hp=100, plugins=["skill.death"]),
             make_unit(1, 3, 1, hp=100)]
    result = Engine(make_input(units, max_rounds=2), {"skill.death": death_vigour_plugin()}).run()
    assert unit_vigours(result, "1:2") == [("出手", 50, 100), ("插件 skill.death", 100, 125)]  # 自己死时 +25
    assert [e for e in unit_vigours(result, "1:3") if e[0].startswith("插件")] == []           # 已死 owner 不触发


def test_empty_selection_does_not_consume_limit():
    p = load_plugin({"id": "scene.empty", "name": "空筛选", "status": "待验证", "triggers": [
        {"when": "大回合开始", "target": "行动者", "limit": {"per_battle": 1},
         "do": [{"effect": "属性加成", "stat": "双攻", "value": 100}]}]})
    engine = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], plugins={"0": ["scene.empty"], "1": []}),
                    {"scene.empty": p})
    engine.fire("大回合开始")                                   # 主循环的真实调用：这个时机没有行动者
    assert [e for e in engine.log if e["type"] == "效果"] == []
    engine.fire("大回合开始", actor=engine.units["0:1"])         # 之后有有效目标：限额没有被空筛选吃掉
    assert [e["unit"] for e in engine.log if e["type"] == "效果"] == ["0:1", "0:1"]


def test_empty_selection_keeps_targetless_effect_running():
    p = load_plugin({"id": "scene.soul", "name": "空筛选收魂", "status": "待验证", "triggers": [
        {"when": "大回合开始", "target": "行动者", "limit": {"per_battle": 1},
         "do": [{"effect": "改阵营资源", "resource": "通灵之魂", "value": 5, "side": "己阵"}]}]})
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], plugins={"0": ["scene.soul"], "1": []},
                      resources={"0": {"通灵之魂": {"value": 0, "max": None}}, "1": {}})
    result = Engine(data, {"scene.soul": p}).run()
    assert [e["after"] for e in kinds(result, "阵营资源")] == [5]      # 不需要目标的积木照常执行并计限


def test_empty_selection_still_reports_planned_effect():
    p = load_plugin({"id": "scene.planned", "name": "空筛选未实现", "status": "待验证", "triggers": [
        {"when": "大回合开始", "target": "行动者", "do": [{"effect": "固定伤害", "value": 1}]}]})
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], plugins={"0": ["scene.planned"], "1": []})
    result = Engine(data, {"scene.planned": p}).run()
    assert result["unsupported"][0]["message"] == "积木 固定伤害 尚未实现"


def test_after_action_self_damage_kill_skips_basic_vigour():
    # 非终局：出手后钩子里的自伤打死行动者，队里还有队友，战斗继续
    p = load_plugin({"id": "skill.selfkill", "name": "出手后自伤", "status": "待验证", "triggers": [
        {"when": "出手后", "if": {"actor.is_owner": True}, "target": "自身",
         "do": [{"effect": "百分比伤害", "multiplier": 10.0}]}]})
    units = [make_unit(0, 1, 0, hp=100, plugins=["skill.selfkill"]), make_unit(0, 3, 1, hp=10 ** 6, pa=0),
             make_unit(1, 2, 0, hp=10 ** 6)]
    result = Engine(make_input(units, max_rounds=1, rules={"first": "challenger"}), {"skill.selfkill": p}).run()
    assert result["final"]["0:1"]["hp"] == 0 and result["final"]["0:1"]["alive"] is False
    assert unit_vigours(result, "0:1") == []          # 死亡后不再结算基础出手气势
    assert any(e["type"] == "死亡" and e["unit"] == "0:1" for e in result["log"])


def test_hit_hook_self_kill_does_not_double_damage_or_death():
    # 受击钩子里被自身伤害打死：外层伤害不再扣血，死亡与首次死亡各只结算一次
    p = load_plugin({"id": "skill.selfhit", "name": "受击自伤致死", "status": "待验证", "triggers": [
        {"when": "受击", "if": {"target.is_owner": True}, "target": "自身", "limit": {"per_battle": 1},
         "do": [{"effect": "百分比伤害", "multiplier": 10.0}]}]})
    units = [make_unit(0, 1, 0, hp=10 ** 6), make_unit(1, 2, 0, hp=100, plugins=["skill.selfhit"])]
    result = Engine(make_input(units, max_rounds=1), {"skill.selfhit": p}).run()
    hits = [h for h in kinds(result, "伤害") if h["target"] == "1:2"]
    assert [(h["actor"], h["value"]) for h in hits] == [("1:2", 5000)]      # 只有钩子那一次伤害
    assert len([e for e in kinds(result, "死亡") if e["unit"] == "1:2"]) == 1
    assert result["final"]["1:2"]["hp"] == 0 and result["final"]["1:2"]["alive"] is False


def test_turns_alternate_by_queue_and_log_turn_numbers():
    units = [make_unit(0, 1, 0), make_unit(0, 3, 1), make_unit(1, 2, 0, hp=10 ** 7)]
    result = Engine(make_input(units, max_rounds=1), {}).run()
    acts = kinds(result, "出手")
    assert [(a["actor"], a["turn"], a["from_queue"]) for a in acts] == [
        ("0:1", 1, True), ("1:2", 1, True), ("0:3", 2, True)]


def test_shenshi_is_not_in_the_regular_queue():
    shenshi = make_unit(0, 3, 0, relation={"kind": "神使", "owner": "0:1"})
    units = [make_unit(0, 1, 0), shenshi, make_unit(1, 2, 0, hp=10 ** 7)]
    result = Engine(make_input(units, max_rounds=2), {}).run()
    assert "0:3" not in [a["actor"] for a in kinds(result, "出手")]


def test_strike_with_forced_judgment_and_applied_value():
    eng = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {})
    predicted = eng.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": True, "block": False},
                           applied_value=123)
    assert predicted == 1000                        # 500 × 2.0
    hit = kinds({"log": eng.log}, "伤害")[0]
    assert (hit["value"], hit["predicted"], hit["critical"], hit["injected"]) == (123, 1000, True, True)
    assert eng.units["1:2"].hp == 1000 - 123


def test_applied_value_decides_death_not_the_prediction():
    p = load_plugin({"id": "scene.kill", "name": "击杀加攻", "status": "待验证", "triggers": [
        {"when": "击杀", "target": "己阵全体", "do": [{"effect": "属性加成", "stat": "双攻", "value": 100}]}]})
    enemy = make_unit(1, 2, 0, initial={"max_hp": 1000, "hp": 300, "vigour": 0})
    data = make_input([make_unit(0, 1, 0, plugins=["scene.kill"]), enemy])
    eng = Engine(data, {"scene.kill": p})
    eng.halt_on_end = False
    assert eng.strike("0:1", "1:2", 1.0, "测试", applied_value=100) == 500
    assert eng.units["1:2"].alive and kinds({"log": eng.log}, "效果") == []
    eng.strike("0:1", "1:2", 1.0, "测试", applied_value=200)
    assert not eng.units["1:2"].alive and len(kinds({"log": eng.log}, "效果")) == 2   # 双攻 = 超物攻、超魔攻各一条


def test_applied_value_without_panel_still_deducts():
    enemy = make_unit(1, 2, 0, panel=None, initial={"max_hp": 1000, "hp": 1000, "vigour": 0})
    eng = Engine(make_input([make_unit(0, 1, 0), enemy]), {})
    assert eng.strike("0:1", "1:2", 1.0, "测试", applied_value=50) is None
    assert eng.units["1:2"].hp == 950


def test_execute_with_given_targets_and_other_skill():
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(1, 4, 1)]
    eng = Engine(make_input(units), {})
    u = eng.units["0:1"]
    assert eng.execute(u, "normal", u.spec["skills"]["normal"], targets=["1:4", "1:2"]) == [500, 500]
    assert u.vigour == 100                          # 开战气势 50 + 普攻 50
    assert eng.execute(u, "other", {"id": 999, "multiplier": None}, targets=["1:2"]) == [None]
    assert u.vigour == 100                          # 其他技能不结算基础气势
    assert eng.unsupported_list[-1]["message"] == "技能 999 的伤害倍率未知"


@pytest.mark.parametrize("target_count,expected", [(1, [4500]), (3, [1500, 1500, 1500])])
def test_split_total_uses_actual_target_count(target_count, expected):
    targets = ["1:%d" % fid for fid in range(2, 2 + target_count)]
    units = [make_unit(0, 1, 0, hp=10 ** 6)] + [
        make_unit(1, fid, slot, hp=10 ** 6) for slot, fid in enumerate(range(2, 2 + target_count))]
    eng = Engine(make_input(units), {})
    eng.begin()
    skill = {"id": 999, "multiplier": 3.0, "split_total": 9.0, "count": 3, "clauses": []}

    predicted = eng.execute(eng.units["0:1"], "other", skill, targets=targets,
                            judgments=[{"critical": False, "block": False} for _target in targets])

    assert predicted == expected
    assert [event["value"] for event in kinds({"log": eng.log}, "伤害")] == expected


def test_split_total_with_no_targets_does_not_deal_damage_or_report_unknown():
    eng = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {})
    eng.begin()
    skill = {"id": 999, "multiplier": 3.0, "split_total": 9.0, "count": 3, "clauses": []}

    predicted = eng.execute(eng.units["0:1"], "other", skill, targets=[])

    assert predicted == []
    assert kinds({"log": eng.log}, "伤害") == []
    assert eng.unsupported_list == []


def test_split_total_adds_frenzy_bonus_after_dividing():
    units = [make_unit(0, 1, 0, hp=10 ** 6), make_unit(1, 2, 0, hp=10 ** 6)]
    eng = Engine(make_input(units), {})
    eng.begin()
    eng.add_status("0:1", Status("战意激增", "测试", params={"value": 1.0}), "测试")
    skill = {"id": 999, "multiplier": 3.0, "split_total": 9.0, "count": 3, "clauses": []}
    targets = ["1:2"]

    predicted = eng.execute(eng.units["0:1"], "other", skill, targets=targets,
                            judgments=[{"critical": False, "block": False} for _target in targets])

    assert predicted == [5000]


def test_sync_unit_sets_values_and_revives():
    eng = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {})
    eng.sync_unit("1:2", hp=0)
    assert not eng.units["1:2"].alive
    eng.sync_unit("1:2", hp=10, shield=5, vigour=70)
    u = eng.units["1:2"]
    assert (u.hp, u.shield, u.vigour, u.alive) == (10, 5, 70, True)
    assert kinds({"log": eng.log}, "同步")[-1]["alive"] is True


def test_ultimate_vigour_bonus_uses_pre_action_vigour_only():
    def predicted(kind, vigour, rules=None, strike_rate=0.0):
        actor = make_unit(0, 1, 0, pa=1100, ma=100, pd=100, md=100, normal=1.0, ultimate=1.0)
        actor["panel"]["破击率"] = strike_rate
        actor["initial"] = {"max_hp": 1000, "hp": 1000, "vigour": vigour}
        target = make_unit(1, 2, 0, hp=10 ** 9, pa=100, ma=100, pd=100, md=100)
        eng = Engine(make_input([actor, target], rules=rules or {}), {})
        return eng.execute(eng.units["0:1"], kind, actor["skills"][kind], targets=["1:2"],
                           judgments=[{"critical": False, "block": False}])[0]

    assert predicted("ultimate", 130) == 1300
    assert predicted("ultimate", 100) == 1000
    assert predicted("normal", 130) == 1000
    assert predicted("ultimate", 130, {"vigour_bonus": "off"}) == 1000
    # 破击率加伤在伤害乘区之外：1100 点固定加伤（破击率 0.01，每 1% 单精度向上取整 11 × 100）不随气势乘 1.3。
    assert predicted("ultimate", 130, strike_rate=0.01) == 2400


def test_formation_affix_applies_to_all_team_units_before_block_conversion():
    actor = make_unit(0, 1, 0, pa=1000, ma=10)
    actor["panel"]["格挡率"] = 0.1
    related = make_unit(0, 3, 0, relation={"kind": "召唤", "owner": "0:1"}, pa=2000, ma=10)
    target = make_unit(1, 2, 0)
    target["panel"]["抵抗之力"] = 30
    hero = {"skill_id": 1, "stats": 50, "hp": 0}
    eng = Engine(make_input([actor, related, target], heroes={"0": hero, "1": None},
                            formation_affix={"0": 1, "1": 6}), {},
                 handlers={}, scene_handlers={})
    eng.begin()
    # 2026-10-26 阵型加成取整之后：比例类加成按 floor(面板 × 比例) 折成定值
    # （超物攻 1000 × 5% = 50、2000 × 5% = 100），结果与旧算法的 1050/2150 再各加英雄的
    # 定值 50 后相同——这条测试本身分辨不出取整，取整前后的数值见 test_affix_right_and_rounding.py
    assert eng.units["0:1"].stat("超物攻") == 1100
    assert eng.units["0:3"].stat("超物攻") == 2150
    assert eng.counter("0:1", "格挡之力") == 60
    assert eng.powers[("1:2", "抵抗之力")] == 50
    assert eng.units["1:2"].mod("命中率") == 0.2

    blocker = make_unit(1, 4, 1)
    blocker["panel"]["格挡率"] = 0.1
    block_engine = Engine(make_input([make_unit(0, 5, 0), blocker], formation_affix={"0": 0, "1": 9}), {},
                          handlers={}, scene_handlers={})
    block_engine.begin()
    assert block_engine.units["1:4"].mod("格挡率") == 0.2
    assert block_engine.counter("1:4", "格挡之力") == 180


def test_formation_affix_strengthen_power_adds_to_refilled_panel_resource():
    actor = make_unit(0, 1, 0)
    actor["panel"]["强化之力"] = 100
    eng = Engine(make_input([actor, make_unit(1, 2, 0)], formation_affix={"0": 7, "1": 0}), {},
                 handlers={}, scene_handlers={})
    eng.begin()
    assert eng.powers[("0:1", "强化之力")] == 150
    eng.begin_round(1)
    assert eng.powers[("0:1", "强化之力")] == 150


def test_unknown_formation_affix_reports_once_per_team():
    eng = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)],
                            formation_affix={"0": None, "1": None}), {}, handlers={}, scene_handlers={})
    eng.begin()
    assert [item["message"] for item in eng.unsupported_list if "阵型加成未提供" in item["message"]] == [
        "阵营 0 的阵型加成未提供，按无属性加成计", "阵营 1 的阵型加成未提供，按无属性加成计"]


def _eng(units, **scene):
    return Engine(make_input(units, **scene), {})


def test_status_events_and_immunity():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.add_status("0:1", Status("灵初被动", "t", params={"immune_tags": [["控制"]]}), "测试")
    assert eng.add_status("0:1", Status("灵力枷锁", "t", tags=("控制",)), "测试") == "immune"
    ev = [e for e in eng.log if e["type"] == "状态"]
    assert [(e["name"], e["outcome"]) for e in ev] == [("灵初被动", "added"), ("灵力枷锁", "immune")]


def test_counter_with_cap():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.add_counter("0:1", "战意", 4, "t", cap=6)
    eng.add_counter("0:1", "战意", 4, "t", cap=6)
    assert eng.counter("0:1", "战意") == 6 and eng.counter("0:2", "战意") == 0


def test_shield_heal_destroy():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.add_shield("1:2", 300, "t")
    eng.destroy("0:1", "1:2", 500, "t")
    t = eng.units["1:2"]
    assert (t.shield, t.hp) == (0, 800)
    eng.heal("1:2", 1000, "t")
    assert t.hp == 1000
    hit = [e for e in eng.log if e["type"] == "伤害"][-1]
    assert hit["damage_type"] == "毁灭" and hit["predicted"] == 500


def test_heal_revive_effect_restores_dead_unit_by_healing_amount():
    from aoqi_sim.effects import apply_effect

    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=500)])
    target = eng.units["1:2"]
    target.alive, target.hp = False, 0

    apply_effect(eng, {"effect": "回血", "value": 120, "revive": True}, ["1:2"],
                 {"owner": eng.units["0:1"]}, "测试回血")

    assert target.alive and target.hp == 120
    assert [event["type"] for event in eng.log if event["unit"] == "1:2"][-1] == "复生"


def test_non_reviving_heal_does_not_consume_healing_decay_on_dead_unit():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    target = eng.units["1:2"]
    target.alive, target.hp = False, 0
    eng.add_status("1:2", Status("疗愈衰减", "状态来源", params={"amount": 40}), "状态来源")

    eng.heal("1:2", 100, "普通回血")

    assert not target.alive and target.hp == 0
    assert eng.statuses.has("1:2", "疗愈衰减")
    assert not [event for event in eng.log if event["type"] == "疗愈衰减"]


def test_healing_decay_can_block_revival_and_is_consumed_once():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=500)])
    target = eng.units["1:2"]
    target.alive, target.hp = False, 0
    eng.add_status("1:2", Status("疗愈衰减", "状态来源", params={"amount": 60}), "状态来源")

    eng.heal("1:2", 40, "第一次回血", revive=True)

    assert not target.alive and target.hp == 0
    assert not eng.statuses.has("1:2", "疗愈衰减")
    decay = [event for event in eng.log if event["type"] == "疗愈衰减"][-1]
    assert {key: decay[key] for key in ("unit", "reduce", "after_value", "source")} == {
        "unit": "1:2", "reduce": 60, "after_value": 0, "source": "第一次回血"}
    assert [event for event in eng.log if event["type"] == "状态结束"][-1]["name"] == "疗愈衰减"

    eng.heal("1:2", 150, "第二次回血", revive=True)

    assert target.alive and target.hp == 150


def test_healing_decay_subtracts_amount_from_next_heal():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=300)])
    target = eng.units["1:2"]
    target.hp = 100
    eng.add_status("1:2", Status("疗愈衰减", "状态来源", params={"amount": 25}), "状态来源")

    eng.heal("1:2", 100, "治疗")

    assert target.hp == 175
    decay = [event for event in eng.log if event["type"] == "疗愈衰减"][-1]
    assert (decay["reduce"], decay["after_value"]) == (25, 75)


def test_healing_decay_copies_stack_and_are_all_consumed_by_one_heal():
    # 精灵试用 trial-24：同一来源先后挂两份，一次回血减两份（各自取整后相加），之后全部移除
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=4000)])
    target = eng.units["1:2"]
    target.hp = 1000
    for _ in range(2):
        eng.add_status("1:2", Status("疗愈衰减", "小亚咪", params={"value": 0.45, "amount": 1594}), "小亚咪")
    assert len(eng.statuses.get_all("1:2", "疗愈衰减")) == 2

    eng.heal("1:2", 3964, "回血")

    assert target.hp == 1000 + 3964 - 2 * 1594
    decay = [event for event in eng.log if event["type"] == "疗愈衰减"][-1]
    assert (decay["reduce"], decay["count"]) == (3188, 2)
    assert not eng.statuses.has("1:2", "疗愈衰减")
    eng.heal("1:2", 100, "再次回血")
    assert target.hp == 1000 + 3964 - 2 * 1594 + 100


def test_revive_keeps_queue_and_skips_kill_hooks():
    killed = load_plugin({"id": "k", "name": "k", "status": "待验证", "triggers": [
        {"when": "击杀", "target": "行动者", "do": [{"effect": "改气势", "value": 7}]}]})
    me, foe = make_unit(0, 1, 0, plugins=["k"]), make_unit(1, 2, 0, hp=100)
    eng = Engine(make_input([me, foe]), {"k": killed})
    eng.begin()
    eng.begin_round(1)
    eng.add_status("1:2", Status("死亡复生", "t", charges=1, params={"hp_rate": 0.5}), "t")
    eng.strike("0:1", "1:2", 1.0, "t")
    t = eng.units["1:2"]
    assert t.alive and t.hp == 50 and "1:2" in eng.queue.queues[1]
    assert eng.units["0:1"].vigour == 50          # 击杀钩子没有触发
    assert not eng.statuses.has("1:2", "死亡复生")
    assert [e["unit"] for e in eng.log if e["type"] == "复生"] == ["1:2"]


def test_immune_and_fixed_damage():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6)])
    eng.add_status("0:1", Status("固伤提升", "t", params={"value": 1}), "t")
    assert eng.strike("0:1", "1:2", 2.0, "t") == 1000 + 200          # 倍率按百分数：200 × 1
    eng.add_status("1:2", Status("免疫", "t", duration={"unit": "受击", "left": 1}), "t")
    assert eng.strike("0:1", "1:2", 2.0, "t") == 0
    assert not eng.statuses.has("1:2", "免疫")          # 受击一次后到期


def test_vigour_down_immunity():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.add_status("0:1", Status("免疫气势降低", "t"), "t")
    eng.change_vigour("0:1", -30, "t")
    eng.change_vigour("0:1", 20, "t")
    assert eng.units["0:1"].vigour == 70


def test_status_ticks_by_action_turn_round():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=100000)], max_rounds=1)
    for unit in ("出手", "完整回合", "大回合"):
        eng.add_status("0:1", Status("持续" + unit, "t", duration={"unit": unit, "left": 1}), "t")
    eng.begin()
    eng.begin_round(1)
    u = eng.units["0:1"]
    eng.execute(u, "normal", u.spec["skills"]["normal"])
    assert eng.statuses.names("0:1") == ["持续完整回合", "持续大回合"]
    eng.end_turn(0)
    assert eng.statuses.names("0:1") == ["持续大回合"]
    eng.end_round()
    assert eng.statuses.names("0:1") == []


def test_lingchu_passive_refills_vigour_from_round_two():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.add_status("0:1", Status("灵初被动", "t"), "t")
    eng.begin()
    eng.begin_round(1)
    assert eng.units["0:1"].vigour == 50
    eng.begin_round(2)
    assert eng.units["0:1"].vigour == 100


def test_round_start_hook_sees_built_queue():
    seen = []
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    orig = eng.fire

    def spy(timing, **kw):
        if timing == "大回合开始":
            seen.append(eng.queue.snapshot())
        return orig(timing, **kw)
    eng.fire = spy
    eng.begin_round(1)
    assert seen == [{0: ["0:1"], 1: ["1:2"]}]


def _granting(kind, when="出手后"):
    return load_plugin({"id": "g", "name": "g", "status": "待验证", "triggers": [
        {"when": when, "if": {"actor.is_owner": True}, "target": "自身", "do": [{"effect": "额外出手", "kind": kind}],
         "limit": {"per_battle": 1}}]})


def test_combo_extra_action_runs_after_actor():
    me = make_unit(0, 1, 0, plugins=["g"])
    eng = Engine(make_input([me, make_unit(1, 2, 0, hp=100000)], max_rounds=1), {"g": _granting("连击")})
    acts = [e for e in eng.run()["log"] if e["type"] == "出手"]
    assert [(a["actor"], a["extra"], a["from_queue"]) for a in acts] == [
        ("0:1", None, True), ("0:1", "连击", False), ("1:2", None, True)]


def test_combo_does_not_chain():
    always = load_plugin({"id": "g", "name": "g", "status": "待验证", "triggers": [
        {"when": "出手后", "if": {"actor.is_owner": True}, "target": "自身",
         "do": [{"effect": "额外出手", "kind": "二段连击"}]}]})
    me = make_unit(0, 1, 0, plugins=["g"])
    eng = Engine(make_input([me, make_unit(1, 2, 0, hp=10 ** 7)], max_rounds=1), {"g": always})
    acts = [e for e in eng.run()["log"] if e["type"] == "出手" and e["actor"] == "0:1"]
    assert [a["extra"] for a in acts] == [None, "二段连击", "二段连击"]


def test_combo_link_cap_four_per_turn():
    eng = _eng([make_unit(0, i, i) for i in range(1, 7)] + [make_unit(1, 9, 0, hp=10 ** 7)],
               rules={"combo_trigger": "ally"})
    eng.begin()
    eng.begin_round(1)
    for i in range(1, 7):
        eng.grant_extra_action("0:%d" % i, "连携", "t")
    u = eng.units["0:1"]
    eng.execute(u, "normal", u.spec["skills"]["normal"])
    order = []
    while eng.peek_extra()[0] is not None:
        order.append(eng.take_extra())
    assert order == [("0:1", "连携"), ("0:2", "连携"), ("0:3", "连携"), ("0:4", "连携")]
    eng.end_turn(0)
    assert eng.combo_used[0] == 0


def test_combo_link_self_trigger_waits_for_owner():
    eng = _eng([make_unit(0, 1, 0), make_unit(0, 2, 1), make_unit(1, 9, 0, hp=10 ** 7)])
    eng.rules["combo_trigger"] = "self"              # 默认已改为 ally（trial-27），这里专测 self
    eng.begin()
    eng.begin_round(1)
    eng.grant_extra_action("0:2", "连携", "t")
    u = eng.units["0:1"]
    eng.execute(u, "normal", u.spec["skills"]["normal"])
    assert eng.peek_extra() == (None, None)
    v = eng.units["0:2"]
    eng.execute(v, "normal", v.spec["skills"]["normal"])
    assert eng.peek_extra() == ("0:2", "连携")


def test_extra_turn_timings():
    eng = _eng([make_unit(0, 1, 0), make_unit(0, 2, 1), make_unit(1, 9, 0)])
    eng.begin()
    eng.begin_round(1)
    eng.grant_extra_turn(1, "1:9", "大回合末", "t")
    eng.grant_extra_turn(0, "0:2", "大回合初", "t")
    assert eng.queue.snapshot() == {0: ["0:2", "0:1", "0:2"], 1: ["1:9", "1:9"]}
    eng.grant_extra_turn(1, "1:9", "完整回合后", "t")
    assert eng.queue.take_turn() == (1, "1:9") and eng.queue.extra is True


def test_extra_turn_from_queue_flag_in_run():
    g = load_plugin({"id": "g", "name": "g", "status": "待验证", "triggers": [
        {"when": "大回合开始", "target": "自身", "do": [{"effect": "额外回合", "when": "大回合末"}]}]})
    me = make_unit(0, 1, 0, plugins=["g"], hp=10 ** 6)   # 血量给足：受击回气让 1:2 第一次出手就是超杀
    acts = [e for e in Engine(make_input([me, make_unit(1, 2, 0, hp=10 ** 7)], max_rounds=1), {"g": g}).run()["log"]
            if e["type"] == "出手"]
    assert [a["actor"] for a in acts] == ["0:1", "1:2", "0:1"]


def test_first_side_fixed_for_whole_battle():
    # 开战时阵营 1 速度和更高；第 2 大回合前它的快单位阵亡，先手方仍不变
    units = [make_unit(0, 1, 0, speed=100), make_unit(1, 2, 0, speed=50), make_unit(1, 3, 1, speed=200)]
    eng = Engine(make_input(units), {})
    eng.begin()
    assert eng.begin_round(1) == 1
    eng.units["1:3"].alive = False
    assert eng.begin_round(2) == 1


def test_before_action_hook_can_apply_effect_to_selected_target():
    p = load_plugin({"id": "skill.before-target", "name": "出手前标记目标", "status": "待验证", "triggers": [
        {"when": "出手前", "if": {"actor.is_owner": True}, "target": "目标",
         "do": [{"effect": "加状态", "name": "出手前标记", "tags": []}]}]})
    actor = make_unit(0, 1, 0, plugins=["skill.before-target"])
    target = make_unit(1, 2, 0, hp=10000)
    engine = Engine(make_input([actor, target]), {"skill.before-target": p}, handlers={})
    engine.begin()

    engine.execute(engine.units["0:1"], "normal", actor["skills"]["normal"])

    assert engine.statuses.has("1:2", "出手前标记")
    assert engine.current_targets == ["1:2"]


def test_before_action_hidden_target_is_not_reselected():
    p = load_plugin({"id": "skill.hide-target", "name": "出手前隐身", "status": "待验证", "triggers": [
        {"when": "出手前", "if": {"actor.is_owner": True}, "target": "目标",
         "do": [{"effect": "加状态", "name": "隐身", "tags": ["正面"]}]}]})
    actor = make_unit(0, 1, 0, plugins=["skill.hide-target"])
    first = make_unit(1, 2, 0, hp=10000)
    second = make_unit(1, 3, 1, hp=10000)
    engine = Engine(make_input([actor, first, second]), {"skill.hide-target": p}, handlers={})
    engine.begin()

    engine.execute(engine.units["0:1"], "normal", actor["skills"]["normal"])

    assert engine.statuses.has("1:2", "隐身")
    assert next(e for e in engine.log if e["type"] == "伤害" and e["actor"] == "0:1")["target"] == "1:2"
    assert engine.current_targets == ["1:2"]


def test_lowest_health_heal_targets_two_and_uses_each_target_panel_hp():
    from aoqi_sim.clauses import translate

    plugin_data = translate(
        "出手后，令己阵生命值最低的2位精灵恢复自身30%基础生命值上限的生命值",
        "legend", "skill.lowest-health.heal")
    assert plugin_data is not None
    plugin = load_plugin(plugin_data)
    owner = make_unit(0, 1, 0, hp=1234, speed=10000, plugins=[plugin["id"]])
    lowest = make_unit(0, 2, 1, hp=300, speed=10,
                       initial={"max_hp": 300, "hp": 100, "vigour": 0, "shield": 0})
    second = make_unit(0, 3, 2, hp=2000, speed=10,
                       initial={"max_hp": 2000, "hp": 200, "vigour": 0, "shield": 0})
    enemy = make_unit(1, 4, 0, hp=100000, speed=1)
    result = Engine(make_input([owner, lowest, second, enemy], max_rounds=1), {plugin["id"]: plugin}).run()

    assert result["final"]["0:2"]["hp"] == 190                # 100 + floor(300 × 30%)
    assert result["final"]["0:3"]["hp"] == 800                # 200 + floor(2000 × 30%)
    healed = [event for event in kinds(result, "回血")]
    assert [event["unit"] for event in healed] == ["0:2", "0:3"]


def test_owner_base_effect_reports_missing_owner_or_owner_base_hp():
    from aoqi_sim.effects import apply_effect

    effect = {"effect": "回血", "base_hp_rate": 0.3, "base": "owner"}
    owner = make_unit(0, 1, 0)
    target = make_unit(1, 2, 0)
    engine = _eng([owner, target])
    apply_effect(engine, effect, ["1:2"], {"owner": None}, "插件 owner-base")
    assert engine.unsupported_list and "插件效果来源缺少单位" in engine.unsupported_list[-1]["message"]
    assert engine.units["1:2"].hp == engine.units["1:2"].max_hp

    no_base = make_unit(0, 3, 1, panel=None,
                        initial={"max_hp": 1000, "hp": 1000, "vigour": 0, "shield": 0})
    target = make_unit(1, 4, 1)
    engine = _eng([no_base, target])
    apply_effect(engine, effect, ["1:4"], {"owner": engine.units["0:3"]}, "插件 owner-base")
    assert engine.unsupported_list and "效果来源 0:3 没有基础生命值上限" in engine.unsupported_list[-1]["message"]
    assert engine.units["1:4"].hp == engine.units["1:4"].max_hp


def test_healing_decay_effect_uses_owner_base_hp_and_rejects_missing_base():
    from aoqi_sim.effects import apply_effect

    effect = {"effect": "加状态", "name": "疗愈衰减", "params": {"value": 0.25}}
    owner = make_unit(0, 1, 0, hp=1234)
    target = make_unit(0, 2, 1)
    engine = _eng([owner, target, make_unit(1, 3, 0)])
    apply_effect(engine, effect, ["0:2"], {"owner": engine.units["0:1"]}, "疗愈衰减插件")
    assert engine.statuses.get("0:2", "疗愈衰减").params["amount"] == 308

    no_base_owner = make_unit(0, 4, 1, panel=None,
                              initial={"max_hp": 1000, "hp": 1000, "vigour": 0, "shield": 0})
    target = make_unit(0, 5, 2)
    engine = _eng([no_base_owner, target, make_unit(1, 6, 0)])
    apply_effect(engine, effect, ["0:5"], {"owner": engine.units["0:4"]}, "疗愈衰减插件")
    assert engine.unsupported_list and "没有基础生命值上限" in engine.unsupported_list[-1]["message"]
    assert not engine.statuses.has("0:5", "疗愈衰减")

    target = make_unit(0, 7, 1)
    engine = _eng([target, make_unit(1, 8, 0)])
    apply_effect(engine, effect, ["0:7"], {"owner": None}, "疗愈衰减插件")
    assert engine.unsupported_list and "没有基础生命值上限" in engine.unsupported_list[-1]["message"]
    assert not engine.statuses.has("0:7", "疗愈衰减")


def test_owner_base_shield_uses_effect_source_panel_hp():
    from aoqi_sim.effects import apply_effect

    owner = make_unit(0, 1, 0, hp=1234)
    target = make_unit(0, 2, 1, hp=5000)
    engine = _eng([owner, target, make_unit(1, 3, 0)])
    apply_effect(engine, {"effect": "加灵盾", "base_hp_rate": 0.3, "base": "owner"},
                 ["0:2"], {"owner": engine.units["0:1"]}, "插件 owner-base")
    assert engine.units["0:2"].shield == 370
