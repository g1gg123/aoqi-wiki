from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.psychic_runtime import IMPLEMENTED, unsupported_part
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


EFFECT = (
    "化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%基础生命值上限的灵盾值"
    "（若自身死亡，则改为恢复20%基础生命值上限的生命值），然后立刻出手1次"
)


def battle(rule, allies=None, enemies=None, resources=None, owner_element="27"):
    desc = ("每集齐99点通灵之魂，触发通灵：%s；\n可收集99点通灵之魂，通灵之魂收集方式：\n1.%s"
            % (EFFECT, rule))
    spec, unmodeled = parse_psychic(desc)
    assert spec is not None and unmodeled == []
    owner = make_unit(0, 1, 0, hp=100000, job=23, element=owner_element,
                      psychic={"skill_id": 800001, "spec": spec, "form": None})
    units = [owner]
    units.extend(allies or [make_unit(0, 2, 1, hp=100000, job=23, element="27")])
    units.extend(enemies or [make_unit(1, 3, 0, hp=100000, job=22, element="21")])
    engine = Engine(make_input(units, resources=resources or {"0": {}, "1": {}}), {})
    engine.halt_on_end = False
    engine.begin()
    return engine


def hit_event(multiplier, **overrides):
    event = {"critical": False, "block": False, "immune": False,
             "multiplier": multiplier, "restraint": 1.0}
    event.update(overrides)
    return event


def settle_attack(engine, actor, target, event):
    engine.current_targets = [target.uid]
    engine.fire("受击后", actor=actor, target=target, event_damage=100,
                event_hit=event)
    engine.fire("出手结算后", actor=actor, target=target)


def test_damage_cumulative_attack_carries_remainder_across_actions():
    engine = battle("己阵精灵出手后，全阵每合计令300%攻击伤害触发暴击，就获得2点通灵之魂")
    actor, target = engine.units["0:2"], engine.units["1:3"]

    settle_attack(engine, actor, target, hit_event(1.5, critical=True))
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0
    settle_attack(engine, actor, target, hit_event(1.5, critical=True))
    assert engine.resources[0]["通灵之魂"]["value"] == 2
    settle_attack(engine, actor, target, hit_event(1.0, critical=True))
    assert engine.resources[0]["通灵之魂"]["value"] == 2
    assert engine.counter("0:1", "通灵累计·1") == 100


def test_damage_cumulative_attack_ignores_nonmatching_events():
    engine = battle("己阵精灵出手后，全阵每合计令100%攻击伤害触发暴击，就获得2点通灵之魂")
    actor, target = engine.units["0:2"], engine.units["1:3"]
    settle_attack(engine, actor, target, hit_event(2.0, critical=False))
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0
    assert engine.counter("0:1", "通灵累计·1") == 0


def test_damage_cumulative_received_side_settles_immediately():
    engine = battle("己阵精灵受到攻击后，全阵每合计令200%攻击伤害触发格挡，就获得3点通灵之魂")
    actor, target = engine.units["1:3"], engine.units["0:2"]
    engine.fire("受击后", actor=actor, target=target, event_damage=100,
                event_hit=hit_event(2.0, block=True))
    assert engine.resources[0]["通灵之魂"]["value"] == 3
    assert engine.counter("0:1", "通灵累计·1") == 0


def test_damage_cumulative_received_side_ignores_unmatched_and_unknown_multiplier():
    engine = battle("己阵精灵受到攻击后，全阵每合计令100%攻击伤害触发格挡，就获得3点通灵之魂")
    actor, target = engine.units["1:3"], engine.units["0:2"]
    for event in (hit_event(2.0, block=False), hit_event(None, block=True)):
        engine.fire("受击后", actor=actor, target=target, event_damage=100,
                    event_hit=event)
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0


def test_opening_element_count_uses_battle_entry_elements_and_caps_gain():
    engine = battle(
        "己阵完整回合结束后，每有1位存活的神无极精灵就获得1点通灵之魂（最多获得2点；神属性取进入战斗时的状态）",
        allies=[make_unit(0, 2, 1, hp=100000, job=23, element="27"),
                make_unit(0, 4, 2, hp=100000, job=23, element="27")])
    engine.change_element("0:1", "23", "测试变属性")
    engine.change_element("0:2", "21", "测试变属性")
    engine.units["0:4"].alive = False
    engine.end_turn(0)
    assert engine.resources[0]["通灵之魂"]["value"] == 2


def test_opening_element_count_gives_nothing_without_matching_survivors():
    engine = battle(
        "己阵完整回合结束后，每有1位存活的神无极精灵就获得1点通灵之魂（最多获得3点；神属性取进入战斗时的状态）",
        allies=[make_unit(0, 2, 1, hp=100000, job=23, element="21")], owner_element="21")
    engine.end_turn(0)
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0


def test_action_target_count_deduplicates_targets_and_requires_all_for_all_bonus():
    engine = battle(
        "己阵精灵出手后，每有1位出手目标就获得1点通灵之魂（若攻击目标数大于等于3，则额外获得2点通灵之魂；若攻击敌阵所有存活目标，则额外获得2点通灵之魂）",
        enemies=[make_unit(1, 3, 0), make_unit(1, 4, 1), make_unit(1, 5, 2)])
    actor = engine.units["0:2"]
    engine.current_targets = ["1:3", "1:3"]
    engine.fire("出手前", actor=actor)
    engine.current_targets = ["1:3", "1:3", "1:4"]
    engine.fire("出手结算后", actor=actor)
    assert engine.resources[0]["通灵之魂"]["value"] == 2


def test_action_target_count_does_not_award_points_without_targets():
    engine = battle(
        "己阵精灵出手后，每有1位出手目标就获得1点通灵之魂（若攻击目标数大于等于3，则额外获得2点通灵之魂；若攻击敌阵所有存活目标，则额外获得2点通灵之魂）")
    actor = engine.units["0:2"]
    engine.current_targets = []
    engine.fire("出手前", actor=actor)
    engine.fire("出手结算后", actor=actor)
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0


def test_action_target_count_awards_many_and_all_bonuses():
    engine = battle(
        "己阵精灵出手后，每有1位出手目标就获得1点通灵之魂（若攻击目标数大于等于3，则额外获得2点通灵之魂；若攻击敌阵所有存活目标，则额外获得2点通灵之魂）",
        enemies=[make_unit(1, 3, 0), make_unit(1, 4, 1), make_unit(1, 5, 2)])
    actor = engine.units["0:2"]
    engine.current_targets = ["1:3", "1:4", "1:5"]
    engine.fire("出手前", actor=actor)
    engine.fire("出手结算后", actor=actor)
    assert engine.resources[0]["通灵之魂"]["value"] == 7


def test_action_count_table_uses_capped_entry():
    engine = battle("己阵完整回合结束后，根据全阵精灵在完整回合内的合计出手次数获得通灵之魂（1次获得0点，2次获得2点，3次获得5点，4次及以上获得8点）")
    engine.turn_actors[0][:] = ["0:1", "0:1", "0:2", "0:2", "0:2"]
    engine.end_turn(0)
    assert engine.resources[0]["通灵之魂"]["value"] == 8


def test_action_count_table_returns_zero_for_unlisted_lower_count():
    engine = battle("己阵完整回合结束后，根据全阵精灵在完整回合内的合计出手次数获得通灵之魂（1次获得0点，2次获得2点，3次获得5点，4次及以上获得8点）")
    engine.turn_actors[0][:] = ["0:1"]
    engine.end_turn(0)
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0


def test_faction_resource_threshold_awards_at_threshold():
    engine = battle("己阵完整回合结束后，若己阵[闪避灵力]大于等于400点，则获得2点通灵之魂",
                    resources={"0": {"闪避灵力": {"value": 400, "max": None}}, "1": {}})
    engine.end_turn(0)
    assert engine.resources[0]["通灵之魂"]["value"] == 2


def test_faction_resource_threshold_does_not_award_below_threshold():
    engine = battle("己阵完整回合结束后，若己阵[闪避灵力]大于等于400点，则获得2点通灵之魂",
                    resources={"0": {"闪避灵力": {"value": 399, "max": None}}, "1": {}})
    engine.end_turn(0)
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0


def test_balance_damage_status_count_rewards_both_statuses_at_double_value():
    engine = battle("己阵完整回合结束后，若有任意神平衡精灵在完整回合内出手，则每有1位拥有[伤害提升]或[受伤降低]的存活神平衡精灵就获得1点通灵之魂（若同时拥有[伤害提升]与[受伤降低]则强化至获得2点；最多获得6点)",
                    allies=[make_unit(0, 2, 1, hp=100000, job=23, element="27")])
    for uid in ("0:1", "0:2"):
        engine.add_status(uid, Status("伤害提升", "测试"), "测试")
    engine.add_status("0:1", Status("受伤降低", "测试"), "测试")
    engine.turn_actors[0][:] = ["0:2"]
    engine.end_turn(0)
    assert engine.resources[0]["通灵之魂"]["value"] == 3


def test_balance_damage_status_count_requires_balance_actor_this_turn():
    engine = battle("己阵完整回合结束后，若有任意神平衡精灵在完整回合内出手，则每有1位拥有[伤害提升]或[受伤降低]的存活神平衡精灵就获得1点通灵之魂（若同时拥有[伤害提升]与[受伤降低]则强化至获得2点；最多获得6点)",
                    allies=[make_unit(0, 2, 1, hp=100000, job=23, element="27")])
    engine.units["0:1"].spec["job"] = 21
    engine.add_status("0:1", Status("伤害提升", "测试"), "测试")
    engine.turn_actors[0][:] = ["0:1"]
    engine.end_turn(0)
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0


def test_after_hit_context_contains_all_damage_event_fields():
    engine = battle("己阵精灵出手后，全阵每合计令300%攻击伤害触发暴击，就获得2点通灵之魂")
    captured = []
    listener = HandlerAPI(engine, None, team=0)
    listener.on("受击后", lambda api, ctx: captured.append(ctx["event_hit"]))
    engine.handler_bindings.append(listener)

    engine.strike("0:1", "1:3", 1.5, "测试攻击",
                  judgment={"critical": True, "block": True})

    event_hit = captured[-1]
    assert {"critical", "block", "immune", "multiplier", "restraint"} <= set(event_hit)
    assert event_hit["critical"] is True
    assert event_hit["block"] is True
    assert event_hit["immune"] is False
    assert event_hit["multiplier"] == 1.5
    assert isinstance(event_hit["restraint"], (int, float))


def test_morph_gain_awards_soul_when_ally_transforms():
    """806248「己阵精灵变身后，获得3点通灵之魂」：变身状态的三类（变身 / 变身契约 / 龙形态）都算。"""
    engine = battle("己阵精灵变身后，获得3点通灵之魂")
    engine.begin_morph("0:2", "0:1", "大回合", "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 3
    engine.add_status("0:2", Status("变身契约", "测试"), "测试")
    engine.add_status("0:2", Status("龙形态", "测试"), "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 9
    # 敌阵变身不给己阵加魂
    engine.add_status("1:3", Status("变身", "测试"), "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 9


def test_morph_state_action_and_hit_rules_need_transformed_allies():
    """806248「己阵处于变身状态的精灵，完整出手后获得2点、受到攻击后获得1点」。"""
    engine = battle("己阵处于变身状态的精灵，完整出手后获得2点通灵之魂，受到攻击后获得1点通灵之魂")
    ally, enemy = engine.units["0:2"], engine.units["1:3"]
    engine.fire("出手结算后", actor=ally)
    engine.fire("受击后", actor=enemy, target=ally, event_damage=100, event_hit=hit_event(1.0))
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0
    engine.add_status(ally.uid, Status("变身", "测试"), "测试")
    engine.fire("出手结算后", actor=ally)
    assert engine.resources[0]["通灵之魂"]["value"] == 2
    engine.fire("受击后", actor=enemy, target=ally, event_damage=100, event_hit=hit_event(1.0))
    assert engine.resources[0]["通灵之魂"]["value"] == 3
    # [变身契约]（极 7532 变身为契约精灵）与[龙形态]同样算「变身状态」（F 系列 S2 / 官方「视为变身」）
    engine.remove_status(ally.uid, "变身", "测试")
    engine.add_status(ally.uid, Status("变身契约", "测试"), "测试")
    engine.fire("出手结算后", actor=ally)
    assert engine.resources[0]["通灵之魂"]["value"] == 5
    engine.add_status(ally.uid, Status("龙形态", "测试"), "测试")
    engine.fire("受击后", actor=enemy, target=ally, event_damage=100, event_hit=hit_event(1.0))
    assert engine.resources[0]["通灵之魂"]["value"] == 6
    # 变身的是敌阵：同样两种时机都不给己阵加魂
    engine.add_status(enemy.uid, Status("变身", "测试"), "测试")
    engine.fire("受击后", actor=ally, target=enemy, event_damage=100, event_hit=hit_event(1.0))
    engine.fire("出手结算后", actor=enemy)
    assert engine.resources[0]["通灵之魂"]["value"] == 6


def test_morph_action_rule_reads_action_start_snapshot():
    """F4（t9 审查）：806248「完整出手后 +2」按出手开始快照判变身——同一次出手里刚获得的[变身契约]不算。

    变异：把 `psychic_runtime.on_action_settled` 的快照分支改成始终读实时状态，本测试必须变红
    （snapshot=False + 实时[变身契约] 会误给 2 点）。
    """
    engine = battle("己阵处于变身状态的精灵，完整出手后获得2点通灵之魂，受到攻击后获得1点通灵之魂")
    ally = engine.units["0:2"]
    engine.add_status(ally.uid, Status("变身契约", "测试"), "测试")
    # 出手开始时未变身（快照 False）：这次出手里刚挂上的[变身契约]不能算
    engine.action_transformed[ally.uid] = False
    engine.fire("出手结算后", actor=ally)
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0
    # 出手开始时已变身（快照 True）：按快照给 +2（即使此刻实时状态已被解除）
    engine.remove_status(ally.uid, "变身契约", "测试")
    engine.action_transformed[ally.uid] = True
    engine.fire("出手结算后", actor=ally)
    assert engine.resources[0]["通灵之魂"]["value"] == 2


def test_806248_transform_rules_dodge_no_attack_and_same_turn_chain():
    """2026-11-28 真机回归锁（verify-20261128-transform xf-3-1/2）：
    1) 受击 +1 仅命中（含盾吸）触发，闪避（outcome='闪避'）不给魂；
    2) 纯辅助无攻击形态技（current_action_no_attack=True，如 7434 圣剑形态 107435/207435）不触发 +2；
    3) 同一完整回合内同一单位的连携/连击链只给 1 次 +2，不双计 +4。"""
    engine = battle("己阵处于变身状态的精灵，完整出手后获得2点通灵之魂，受到攻击后获得1点通灵之魂")
    ally, enemy = engine.units["0:2"], engine.units["1:3"]
    engine.add_status(ally.uid, Status("圣剑形态", "测试"), "测试")
    # 1. 闪避受击不给魂；命中受击给 +1
    dodged = dict(hit_event(1.0), outcome="闪避")
    engine.fire("受击后", actor=enemy, target=ally, event_damage=0, event_hit=dodged)
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0
    engine.fire("受击后", actor=enemy, target=ally, event_damage=100, event_hit=hit_event(1.0))
    assert engine.resources[0]["通灵之魂"]["value"] == 1
    # 2. 纯辅助无攻击形态技（no_attack）不给 +2
    engine.current_action_no_attack = True
    engine.fire("出手结算后", actor=ally)
    engine.current_action_no_attack = False
    assert engine.resources[0]["通灵之魂"]["value"] == 1
    # 3. 同一完整回合内同一变身单位连续出手 2 次（连携储备/连击）仅记 1 次 +2
    engine.begin_turn(0, ally.uid)
    engine.turn_actors[0].append(ally.uid)
    engine.fire("出手结算后", actor=ally)
    engine.turn_actors[0].append(ally.uid)
    engine.fire("出手结算后", actor=ally)
    assert engine.resources[0]["通灵之魂"]["value"] == 3
    engine.end_turn(0)
    # 下一完整回合再次出手照常 +2
    engine.begin_turn(0, ally.uid)
    engine.turn_actors[0].append(ally.uid)
    engine.fire("出手结算后", actor=ally)
    assert engine.resources[0]["通灵之魂"]["value"] == 5
    engine.end_turn(0)


def test_dodge_damage_rule_remains_explicitly_unsupported():
    rule = {"type": "伤害累计", "side": "攻击", "event": "闪避", "per": 1.0, "n": 1}
    assert "伤害累计" in IMPLEMENTED
    assert unsupported_part(rule) is True
