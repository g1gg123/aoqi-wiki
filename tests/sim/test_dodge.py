"""闪避规则的合成数据测试。"""
from aoqi_sim.clauses import translate
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI
from aoqi_sim.plugins import load_plugin, matches
from aoqi_sim.psychic_runtime import psychic_gaps
from aoqi_sim.replay import replay
from aoqi_sim.rules.judge import Judge
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_replay import battle, by_key, rec


def make_engine(units=None, **scene):
    units = units or [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    engine = Engine(make_input(units, **scene), {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def test_judge_calculates_dodge_probability_with_hit_and_dodge_modifiers_and_injection():
    engine = make_engine()
    actor, target = engine.units["0:1"], engine.units["1:2"]
    actor.panel["命中率"] = 0.2
    target.panel["闪避率"] = 0.5
    actor.flat["命中率"] += 0.1
    target.flat["闪避率"] += 0.05
    judge = Judge(seed=0)

    assert judge.dodge_probability(actor, target) == 0.25
    assert judge.decide(actor, target)["dodge"] is False
    forced = Judge(seed=0, injected={("0:1", "1:2", 1): {"dodge": True}})
    result = forced.decide(actor, target)
    assert result["dodge"] is True and result["injected"] is True


def test_zero_dodge_probability_does_not_consume_an_extra_random_draw():
    engine = make_engine()
    actor, target = engine.units["0:1"], engine.units["1:2"]
    judge = Judge(seed=19)
    judge.decide(actor, target)
    expected = Judge(seed=19)
    expected.rng.random()
    expected.rng.random()

    assert judge.rng.random() == expected.rng.random()


def test_terminal_power_hits_through_dodge_and_destroy_ignores_dodge():
    engine = make_engine()
    actor, target = engine.units["0:1"], engine.units["1:2"]
    target.panel["闪避率"] = 1.0
    engine.add_status(actor.uid, Status("终湮灵力", "测试", tags=("正面",)), "测试")
    before = target.hp

    result = engine.strike(actor.uid, target.uid, 1.0, "测试", judgment={
        "dodge": True, "critical": False, "block": False})

    assert result > 0
    assert target.hp < before
    before = target.hp
    engine.destroy(actor.uid, target.uid, 25, "测试毁灭伤害")
    assert target.hp == before - 25


def test_dodge_follows_immunity_exchange_and_fires_after_hit_hook():
    seen = []
    target_spec = make_unit(1, 2, 0, hp=5000, race_id=8)
    engine = make_engine(
        [make_unit(0, 1, 0), target_spec],
        resources={"0": {}, "1": {"闪避灵力": {"value": 500}}})
    actor, target = engine.units["0:1"], engine.units["1:2"]
    engine.add_status(target.uid, Status("免疫之力", "测试", tags=("正面",)), "测试")
    engine.add_counter(target.uid, "格挡之力", 500, "测试")
    engine.add_status(target.uid, Status("闪避率提升", "测试", duration={"unit": "受击", "left": 2},
                                         params={"value": 0.5}), "测试")

    def after_hit(api, ctx):
        seen.append((ctx.get("event_damage"), ctx["event_hit"].get("immune"),
                     ctx["event_hit"].get("dodged")))

    api = HandlerAPI(engine, target.uid)
    api.on("受击后", after_hit)
    engine.handler_bindings.append(api)
    hp, shield = target.hp, target.shield
    result = engine.strike(actor.uid, target.uid, 2.0, "测试", judgment={
        "dodge": True, "critical": True, "block": True}, applied_value=0)

    assert result == 0
    assert (target.hp, target.shield) == (hp, shield)
    assert engine.counter(target.uid, "格挡之力") == 100
    assert engine.statuses.has(target.uid, "免疫之力")
    assert not engine.statuses.has(target.uid, "免疫")
    assert engine.resources[1]["闪避灵力"]["value"] == 300
    assert engine.statuses.get(target.uid, "闪避率提升").duration["left"] == 1
    assert seen == [(0, True, True)]
    assert any(e.get("effect") == "免疫之力" and e.get("unit") == target.uid for e in engine.log)
    assert any(e.get("effect") == "闪避" and e.get("unit") == target.uid for e in engine.log)


def test_received_attack_without_immunity_or_dodge_keeps_normal_damage_path():
    engine = make_engine()
    actor, target = engine.units["0:1"], engine.units["1:2"]
    seen = []
    engine.immune_observer = lambda a, t, hit, expected, skill, segment: seen.append(
        (hit["immune"], hit["dodged"]))
    hp_before, shield_before = target.hp, target.shield

    dealt = engine.strike(actor.uid, target.uid, 1.0, "测试", judgment={
        "critical": False, "block": False, "dodge": False})

    assert dealt == 500
    assert hp_before - target.hp == dealt
    assert target.shield == shield_before
    assert seen == [(False, False)]
    assert not any(e.get("effect") == "闪避" for e in engine.log)


def test_strategic_and_coordinated_dodge_require_power_and_live_adjacent_ally():
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(1, 3, 1), make_unit(1, 4, 5)]
    engine = make_engine(units, resources={"0": {}, "1": {"闪避灵力": {"value": 1}}})
    target, adjacent, distant = (engine.units[uid] for uid in ("1:2", "1:3", "1:4"))
    engine.add_status(target.uid, Status("联袂闪避", "测试", tags=("正面",)), "测试")
    engine.add_status(adjacent.uid, Status("战略闪避", "测试", tags=("正面",)), "测试")

    assert engine._dodge_bonus(target) == 5.0
    adjacent.slot = 2
    assert engine._dodge_bonus(target) == 0.0
    adjacent.alive = False
    adjacent.slot = 1
    assert engine._dodge_bonus(target) == 0.0
    engine.add_status(target.uid, Status("战略闪避", "测试", tags=("正面",)), "测试")
    assert engine._dodge_bonus(target) == 5.0   # 战略与联袂同时满足时只加一次

    engine.resources[1]["闪避灵力"]["value"] = 0
    assert engine._dodge_bonus(target) == 0.0


def test_dodge_rate_statuses_add_and_decrease_after_one_received_hit():
    engine = make_engine()
    target = engine.units["1:2"]
    engine.add_status(target.uid, Status("闪避率提升", "来源甲", duration={"unit": "受击", "left": 1},
                                         params={"value": 0.2}), "来源甲")
    engine.add_status(target.uid, Status("闪避率提升", "来源乙", duration={"unit": "受击", "left": 1},
                                         params={"value": 0.3}), "来源乙")

    assert engine._dodge_bonus(target) == 0.5
    engine.strike("0:1", target.uid, 1.0, "测试", judgment={
        "dodge": False, "critical": False, "block": False}, applied_value=1)
    assert engine._dodge_bonus(target) == 0.0


def test_strategic_dodge_is_suppressed_without_resource_but_active_with_resource():
    engine = make_engine(resources={"0": {}, "1": {"闪避灵力": {"value": 1}}})
    actor, target = engine.units["0:1"], engine.units["1:2"]
    engine.add_status(target.uid, Status("战略闪避", "测试", tags=("正面",)), "测试")
    before = target.hp

    result = engine.strike(actor.uid, target.uid, 1.0, "测试")

    assert result == 0 and target.hp == before
    assert engine.resources[1]["闪避灵力"]["value"] == 0
    engine.add_status(target.uid, Status("战略闪避", "测试", tags=("正面",)), "测试")
    engine.strike(actor.uid, target.uid, 1.0, "测试")
    assert target.hp < before


def test_begin_turn_spends_max_of_400_or_half_current_with_zero_floor():
    engine = make_engine(resources={"0": {"闪避灵力": {"value": 1000}}, "1": {}})

    # 只在换边时扣：每次己方回合前插一个对方回合（trial-28～31 口径）
    engine.begin_turn(0)
    assert engine.resources[0]["闪避灵力"]["value"] == 500
    engine.resources[0]["闪避灵力"]["value"] = 600
    engine.begin_turn(1)
    engine.begin_turn(0)
    assert engine.resources[0]["闪避灵力"]["value"] == 200
    engine.begin_turn(1)
    engine.begin_turn(0)
    assert engine.resources[0]["闪避灵力"]["value"] == 0


def test_full_turn_loop_calls_begin_turn_for_each_side():
    engine = make_engine(resources={"0": {"闪避灵力": {"value": 1000}},
                                    "1": {"闪避灵力": {"value": 1000}}}, max_rounds=1)

    engine.run()

    assert engine.resources[0]["闪避灵力"]["value"] == 500
    assert engine.resources[1]["闪避灵力"]["value"] == 500


def test_dodge_clause_translation_and_event_condition_matching():
    gain = translate("出手后，令己阵获得800点[闪避灵力]", "ultimate", "子句:闪避资源")
    assert gain["triggers"][0]["do"] == [{"effect": "改阵营资源", "resource": "闪避灵力",
                                            "value": 800, "side": "己阵"}]
    trigger = translate("受到攻击后，若触发闪避，则获得4点通灵之魂（仅触发1次）",
                        "legend", "子句:闪避后收魂")
    load_plugin(trigger)
    assert trigger["triggers"][0]["if"] == {"target.is_owner": True, "event.dodged": True}
    assert trigger["triggers"][0]["limit"] == {"per_battle": 1}
    immune = translate("受到攻击后，若触发免疫，则获得2点通灵之魂（每个大回合可触发1次）",
                       "legend", "子句:免疫后收魂")
    load_plugin(immune)
    assert immune["triggers"][0]["if"] == {"target.is_owner": True, "event.immune": True}
    assert matches({"event.dodged": True}, {"event_hit": {"dodged": True}})
    assert not matches({"event.dodged": True}, {"event_hit": {"dodged": False}})
    assert translate("出手后，若触发闪避，则获得4点通灵之魂", "legend", "子句:拒绝时机") is None


def test_dodge_coverage_phrases_and_low_resource_condition_translate():
    per_round = translate("受到攻击后，若触发闪避，则获得2点通灵之魂（每个大回合可触发1次）",
                          "legend", "子句:每回合闪避")
    assert per_round["triggers"][0]["limit"] == {"per_round": 1}
    battle_limit = translate("受到攻击后，若触发闪避，则获得4点通灵之魂（仅触发1次）",
                             "legend", "子句:一次闪避")
    assert battle_limit["triggers"][0]["limit"] == {"per_battle": 1}
    enter = translate("进入战斗时，获得[联袂闪避]（持续1个大回合）", "legend", "子句:联袂开战")
    assert enter["triggers"][0]["do"][0]["duration"] == {"unit": "大回合", "left": 1}
    early = translate("前3个大回合开始时，获得[联袂闪避]", "legend", "子句:联袂前三回合")
    assert early["triggers"][0]["if"] == {"round.lte": 3}
    low_resource = translate(
        "受到攻击前，若己阵[闪避灵力]小于等于200点，则令己阵获得800点[闪避灵力]（仅触发1次）",
        "legend", "子句:低闪避灵力")
    assert low_resource["triggers"][0]["if"] == {
        "target.is_owner": True, "team.resource_between": {"name": "闪避灵力", "min": 0, "max": 200}}
    assert low_resource["triggers"][0]["do"][0]["value"] == 800
    state = translate("进入战斗时，获得[闪避率提升·500%]（持续1次受击）",
                      "legend", "子句:闪避率提升")
    assert state["triggers"][0]["do"][0]["params"] == {"value": 5.0}
    assert state["triggers"][0]["do"][0]["duration"] == {"unit": "受击", "left": 1}
    strategic = translate("进入战斗时，获得[战略闪避]", "legend", "子句:战略闪避")
    assert strategic["triggers"][0]["do"][0]["name"] == "战略闪避"


def test_replay_injects_missing_direct_damage_as_one_dodge_segment():
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    units[1]["panel"]["闪避率"] = 1.0
    record = rec(1, (0, 1), 101, hits=(), queues={0: [], 1: [2]})
    record["targets"] = [{"kind": "fighter", "team_id": 1, "fighter_id": 2,
                          "critical": False, "block": False,
                          "raw": {"isse": True, "ishit": False, "isIm": False, "tn": {"ahp": 1000}}}]

    result = replay(make_input(units), battle([record]), {})
    checks = by_key(result)

    assert checks["dodge"]["checked"] == checks["dodge"]["matched"] == 1
    assert checks["damage_multi"]["checked"] == 0
    assert checks["damage_multi"]["skipped"]["闪避"] == 1
    assert checks["block_power"]["checked"] == 0
    assert checks["block_power"]["skipped"]["闪避"] == 1
    baseline_record = rec(1, (0, 1), 101, hits=(), queues={0: [], 1: [2]})
    baseline = by_key(replay(make_input(units), battle([baseline_record]), {}))
    for key, check in checks.items():
        if key == "dodge":
            continue
        assert (check["checked"], check["matched"]) == (
            baseline[key]["checked"], baseline[key]["matched"]), key
    assert any(e.get("effect") == "闪避" and e.get("unit") == "1:2" for e in result["log"])
    assert not [e for e in result["log"] if e.get("type") == "伤害" and e.get("target") == "1:2"]


def test_replay_dodge_check_uses_probability_lower_bound():
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    record = rec(1, (0, 1), 101, hits=(), queues={0: [], 1: [2]})
    record["targets"] = [{"kind": "fighter", "team_id": 1, "fighter_id": 2,
                          "critical": False, "block": False,
                          "raw": {"isse": True, "ishit": False, "isIm": False, "tn": {"ahp": 1000}}}]

    result = replay(make_input(units), battle([record]), {})

    check = by_key(result)["dodge"]
    assert check["checked"] == 1 and check["matched"] == 0
    assert check["differences"][0]["expected"] is True
    assert check["differences"][0]["probability"] == 0


def test_psychic_dodge_accumulator_and_dodge_power_threshold_are_supported():
    owner = make_unit(0, 1, 0)
    owner["psychic"] = {"skill_id": 800001, "spec": {"rules": [
        {"type": "伤害累计", "side": "受击", "event": "闪避", "per": 5.0, "n": 2},
        {"type": "阵营资源阈值", "resource": "闪避灵力", "gte": 400, "n": 3}],
        "trigger": {"kind": "period", "turns": 99}, "effect": {"clear": [],
        "shield": {"rate": 0}, "revive": {"rate": 0}}}}
    engine = make_engine([owner, make_unit(1, 2, 0)],
                         resources={"0": {"闪避灵力": {"value": 500}}, "1": {}})
    psychic = engine.units["0:1"]
    hit = {"dodged": True, "multiplier": 2.0}
    engine.fire("受击后", actor=engine.units["1:2"], target=psychic, event_hit=hit, event_damage=0)
    assert engine.counter(psychic.uid, "通灵累计·1") == 200
    hit["multiplier"] = 3.0
    engine.fire("受击后", actor=engine.units["1:2"], target=psychic, event_hit=hit, event_damage=0)
    assert engine.counter(psychic.uid, "通灵累计·1") == 0
    assert engine.resources[0]["通灵之魂"]["value"] == 2
    engine.end_turn(0)
    assert engine.resources[0]["通灵之魂"]["value"] == 5


def test_psychic_gaps_no_longer_reports_dodge_accumulation_or_dodge_power_threshold():
    effect = ("化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%基础生命值上限的灵盾值"
              "（若自身死亡，则改为恢复20%基础生命值上限的生命值），然后立刻出手1次；")
    desc = ("每集齐10点通灵之魂，触发通灵：" + effect + "\n通灵之魂收集方式：\n"
            "1.己阵精灵受到攻击后，全阵每合计令500%攻击伤害触发闪避，就获得2点通灵之魂；\n"
            "2.己阵完整回合结束后，若己阵[闪避灵力]大于等于400点，则获得2点通灵之魂")

    _spec, gaps = psychic_gaps(desc)

    assert gaps == []
