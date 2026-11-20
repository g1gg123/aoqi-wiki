"""免伤、受到攻击时长、全阵共享与重放免疫的合成数据测试。"""
from pathlib import Path
import json

import pytest

from aoqi_sim.clauses import translate, translate_partial
from aoqi_sim.effects import PluginError, apply_effect, validate_effect
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.replay import replay
from aoqi_sim.status import DURATION_UNITS, Status
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_replay import battle, by_key, rec


ROOT = Path(__file__).resolve().parents[2]


def make_engine(units=None, plugins=None, **scene):
    units = units or [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    engine = Engine(make_input(units, **scene), plugins or {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def direct_attack(engine, target="1:2", judgments=None, skill=None):
    actor = engine.units["0:1"]
    return engine.execute(actor, "normal", skill or {"id": 101, "multiplier": 1.0},
                          targets=[target] * len(judgments or [{}]),
                          judgments=judgments or [{"critical": False, "block": False}])


def grant_shared(engine, targets, count, source="共享来源", name="免疫", duration=None):
    effect = {"effect": "加状态", "name": name, "tags": ["正面"], "shared": count}
    if duration is not None:
        effect["duration"] = duration
    apply_effect(engine, effect, targets, {"team": 0, "owner": engine.units["0:1"]}, source)


def shared_pool_values(engine):
    return {key: pool["remaining"] for key, pool in engine.shared_status_pools.items()}


def test_damage_nullification_has_independent_event_and_does_not_spend_shield_or_block_power():
    engine = make_engine()
    target = engine.units["1:2"]
    engine.add_shield(target.uid, 250, "测试")
    engine.add_counter(target.uid, "格挡之力", 300, "测试")
    engine.add_status(target.uid, Status("免伤", "测试", tags=("正面",),
                                         duration={"unit": "大回合", "left": 1}), "测试")
    seen = []
    engine.immune_observer = lambda actor, defender, event_hit, expected, skill, segment: seen.append(
        (event_hit["immune"], event_hit["damage_nullified"]))

    direct_attack(engine, judgments=[{"critical": True, "block": False}])

    assert target.hp == target.max_hp
    assert target.shield == 250
    assert engine.counter(target.uid, "格挡之力") == 200
    assert seen == [(False, True)]
    event = [event for event in engine.log if event.get("type") == "伤害"][-1]
    assert (event["value"], event["shield_damage"], event["hp_damage"]) == (0, 0, 0)


def test_immune_takes_precedence_over_damage_nullification():
    engine = make_engine()
    target = engine.units["1:2"]
    engine.add_status(target.uid, Status("免疫", "测试", tags=("正面",),
                                         duration={"unit": "大回合", "left": 1}), "测试")
    grant_shared(engine, [target.uid], 2, name="免伤", duration={"unit": "受击", "left": 1})
    seen = []
    engine.immune_observer = lambda actor, defender, event_hit, expected, skill, segment: seen.append(
        (event_hit["immune"], event_hit["damage_nullified"]))

    direct_attack(engine)

    assert seen == [(True, False)]
    # 2026-11-20 真机 L3-06a（2/2 一致）：[免疫] 优先挡下时，同体 [免伤] 亦在同段消耗 1 次
    assert engine.statuses.has(target.uid, "免伤")
    assert list(shared_pool_values(engine).values()) == [1]


def test_immunity_and_dodge_can_both_apply_and_consume_the_immunity():
    target_spec = make_unit(1, 2, 0)
    target_spec["psychic"] = {"skill_id": 800001, "spec": {
        "rules": [
            {"type": "伤害累计", "side": "受击", "event": "免疫", "per": 2.0, "n": 1},
            {"type": "伤害累计", "side": "受击", "event": "闪避", "per": 2.0, "n": 2}],
        "trigger": {"kind": "period", "turns": 99},
        "effect": {"clear": [], "shield": {"rate": 0}, "revive": {"rate": 0}}}}
    engine = make_engine([make_unit(0, 1, 0), target_spec],
                         resources={"0": {}, "1": {"闪避灵力": {"value": 500}}})
    actor, target = engine.units["0:1"], engine.units["1:2"]
    engine.add_status(target.uid, Status("免疫", "测试", tags=("正面",),
                                         duration={"unit": "受击", "left": 1}), "测试")
    seen = []
    engine.immune_observer = lambda a, t, hit, expected, skill, segment: seen.append(dict(hit))
    hp, shield = target.hp, target.shield

    result = engine.strike(actor.uid, target.uid, 2.0, "测试", judgment={
        "critical": True, "block": True, "dodge": True}, applied_value=0)

    assert result == 0
    assert (target.hp, target.shield) == (hp, shield)
    assert seen[0]["immune"] is True and seen[0]["dodged"] is True
    assert not engine.statuses.has(target.uid, "免疫")
    assert engine.resources[1]["闪避灵力"]["value"] == 300
    assert engine.resources[1]["通灵之魂"]["value"] == 3
    assert any(e.get("effect") == "闪避" and e.get("unit") == target.uid for e in engine.log)


def test_immunity_power_exchange_happens_before_an_injected_dodge():
    engine = make_engine(resources={"0": {}, "1": {"闪避灵力": {"value": 500}}})
    actor, target = engine.units["0:1"], engine.units["1:2"]
    engine.add_status(target.uid, Status("免疫之力", "测试", tags=("正面",)), "测试")
    engine.add_counter(target.uid, "格挡之力", 500, "测试")
    seen = []
    engine.immune_observer = lambda a, t, hit, expected, skill, segment: seen.append(dict(hit))

    engine.strike(actor.uid, target.uid, 2.0, "测试", judgment={
        "critical": False, "block": False, "dodge": True}, applied_value=0)

    assert engine.counter(target.uid, "格挡之力") == 100
    assert seen[0]["immune"] is True and seen[0]["dodged"] is True
    assert not engine.statuses.has(target.uid, "免疫")
    assert engine.resources[1]["闪避灵力"]["value"] == 300


def test_terminal_power_ignores_but_does_not_consume_damage_nullification_and_destroy_is_unaffected():
    engine = make_engine()
    actor, target = engine.units["0:1"], engine.units["1:2"]
    engine.add_status(actor.uid, Status("终湮灵力", "测试", tags=("正面",)), "测试")
    engine.add_status(target.uid, Status("免伤", "测试", tags=("正面",),
                                         duration={"unit": "大回合", "left": 1}), "测试")

    before = target.hp
    direct_attack(engine)
    assert target.hp < before
    assert engine.statuses.has(target.uid, "免伤")

    before = target.hp
    engine.destroy(actor.uid, target.uid, 37, "测试毁灭")
    assert target.hp == before - 37
    assert engine.statuses.has(target.uid, "免伤")


def test_terminal_power_preserves_received_attack_duration_of_damage_nullification():
    engine = make_engine()
    actor, target = engine.units["0:1"], engine.units["1:2"]
    engine.add_status(actor.uid, Status("终湮灵力", "测试", tags=("正面",)), "测试")
    engine.add_status(target.uid, Status("免疫", "测试", tags=("正面",),
                                         duration={"unit": "受到攻击", "left": 1}), "测试")
    engine.add_status(target.uid, Status("免伤", "测试", tags=("正面",),
                                         duration={"unit": "受到攻击", "left": 1}), "测试")

    direct_attack(engine)

    assert engine.statuses.has(target.uid, "免疫")
    assert engine.statuses.has(target.uid, "免伤")


def test_terminal_power_does_not_spend_shared_damage_nullification_pool():
    engine = make_engine()
    actor, target = engine.units["0:1"], engine.units["1:2"]
    engine.add_status(actor.uid, Status("终湮灵力", "测试", tags=("正面",)), "测试")
    grant_shared(engine, [target.uid], 2, name="免伤",
                 duration={"unit": "受到攻击", "left": 1})

    direct_attack(engine)

    assert list(shared_pool_values(engine).values()) == [2]
    assert engine.statuses.has(target.uid, "免伤")


def test_terminal_power_does_not_spend_shared_immunity_pool():
    engine = make_engine()
    actor, target = engine.units["0:1"], engine.units["1:2"]
    engine.add_status(actor.uid, Status("终湮灵力", "测试", tags=("正面",)), "测试")
    grant_shared(engine, [target.uid], 2, name="免疫",
                 duration={"unit": "受到攻击", "left": 1})

    direct_attack(engine)

    assert list(shared_pool_values(engine).values()) == [2]
    assert engine.statuses.has(target.uid, "免疫")


def test_terminal_power_preserves_shared_received_hit_pool():
    engine = make_engine()
    actor, target = engine.units["0:1"], engine.units["1:2"]
    engine.add_status(actor.uid, Status("终湮灵力", "测试", tags=("正面",)), "测试")
    grant_shared(engine, [target.uid], 2, name="免疫", duration={"unit": "受击", "left": 1})

    direct_attack(engine)

    assert list(shared_pool_values(engine).values()) == [2]
    assert engine.statuses.has(target.uid, "免疫")


def test_received_attack_duration_ticks_once_after_all_segments_and_after_second_attack():
    engine = make_engine()
    target = engine.units["1:2"]
    engine.add_status(target.uid, Status("免伤", "测试", tags=("正面",),
                                         duration={"unit": "受到攻击", "left": 2}), "测试")
    seen = []
    engine.immune_observer = lambda actor, defender, event_hit, expected, skill, segment: seen.append(
        (defender.uid, engine.statuses.get(defender.uid, "免伤").duration["left"]))

    direct_attack(engine, judgments=[{"critical": False, "block": False},
                                     {"critical": False, "block": False}])
    assert seen == [(target.uid, 2), (target.uid, 2)]
    assert engine.statuses.get(target.uid, "免伤").duration["left"] == 1

    direct_attack(engine)
    assert not engine.statuses.has(target.uid, "免伤")
    assert DURATION_UNITS[-1] == "受到攻击"


def test_received_attack_duration_counts_an_injected_dodge():
    engine = make_engine()
    target = engine.units["1:2"]
    engine.add_status(target.uid, Status("免疫", "测试", tags=("正面",),
                                         duration={"unit": "受到攻击", "left": 1}), "测试")

    direct_attack(engine, judgments=[{"critical": False, "block": False, "dodge": True}])

    assert not engine.statuses.has(target.uid, "免疫")


def test_shared_received_hit_pool_counts_once_per_action_and_expires_for_all_holders():
    """全阵共享「受击次数」池按出手 × 目标扣（第十七轮定案 A）：3 段同一目标只扣 1 次。

    旧口径（每段扣 1 次）下第 3 段就不再免疫、池已耗尽；回退口径见
    `tests/sim/test_status_hit_tick.py::test_per_segment_rule_restores_the_old_caliber`。
    """
    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(1, 3, 1)])
    grant_shared(engine, ["1:2", "1:3"], 2, duration={"unit": "受击", "left": 1})
    assert all(engine.statuses.has(uid, "免疫") for uid in ("1:2", "1:3"))
    assert list(shared_pool_values(engine).values()) == [2]
    hits = []
    engine.immune_observer = lambda actor, defender, event_hit, expected, skill, segment: hits.append(
        event_hit["immune"])

    direct_attack(engine, "1:2", judgments=[{"critical": False, "block": False},
                                           {"critical": False, "block": False},
                                           {"critical": False, "block": False}])
    assert hits == [True, True, True]
    assert all(engine.statuses.has(uid, "免疫") for uid in ("1:2", "1:3"))
    assert list(shared_pool_values(engine).values()) == [1]

    direct_attack(engine, "1:2")
    assert not engine.statuses.has("1:2", "免疫")
    assert not engine.statuses.has("1:3", "免疫")
    assert shared_pool_values(engine) == {}


def test_shared_received_attack_pool_counts_once_for_all_segments():
    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(1, 3, 1)])
    grant_shared(engine, ["1:2", "1:3"], 2, duration={"unit": "受到攻击", "left": 1})
    hits = []
    engine.immune_observer = lambda actor, defender, event_hit, expected, skill, segment: hits.append(
        event_hit["immune"])

    direct_attack(engine, "1:2", judgments=[{"critical": False, "block": False},
                                           {"critical": False, "block": False},
                                           {"critical": False, "block": False}])

    assert hits == [True, True, True]
    assert list(shared_pool_values(engine).values()) == [1]
    assert all(engine.statuses.has(uid, "免疫") for uid in ("1:2", "1:3"))


def test_shared_received_hit_pool_counts_a_dodged_segment():
    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(1, 3, 1)])
    grant_shared(engine, ["1:2", "1:3"], 2, duration={"unit": "受击", "left": 1})

    direct_attack(engine, "1:2", judgments=[{"critical": False, "block": False, "dodge": True}])

    assert list(shared_pool_values(engine).values()) == [1]
    assert all(engine.statuses.has(uid, "免疫") for uid in ("1:2", "1:3"))


def test_independent_shared_grants_keep_separate_pools():
    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(1, 3, 1)])
    grant_shared(engine, ["1:2", "1:3"], 2, source="发放甲")
    grant_shared(engine, ["1:2"], 3, source="发放乙")

    direct_attack(engine, "1:2")
    assert sorted(shared_pool_values(engine).values()) == [1, 2]
    direct_attack(engine, "1:3")
    assert sorted(shared_pool_values(engine).values()) == [2]
    assert engine.statuses.has("1:2", "免疫")  # 乙池仍在，甲池到期时不移除乙的状态
    assert not engine.statuses.has("1:3", "免疫")


def test_shared_effect_validation_requires_a_positive_integer():
    with pytest.raises(PluginError):
        validate_effect({"effect": "加状态", "name": "免疫", "shared": 0}, "测试")
    with pytest.raises(PluginError):
        validate_effect({"effect": "加状态", "name": "免疫", "shared": True}, "测试")
    with pytest.raises(PluginError, match="全阵共享状态只支持受击、受到攻击或不写持续时间"):
        validate_effect({"effect": "加状态", "name": "免疫", "shared": 2,
                         "duration": {"unit": "大回合", "left": 1}}, "测试")


def test_attack_duration_translation_is_defense_specific():
    for status in ("免疫", "免伤", "闪避率提升"):
        arg = "·500%" if status == "闪避率提升" else ""
        trigger = translate("出手后，令自身获得[%s%s]（持续2次攻击）" % (status, arg),
                            "legend", "测试:%s" % status)["triggers"][0]
        effect = trigger["do"][0]
        assert effect["duration"] == {"unit": "受到攻击", "left": 2}
    instant = translate("出手前，获得[瞬杀·100]（持续1次攻击）", "ultimate", "测试:瞬杀")
    assert instant["triggers"][0]["do"][0]["duration"]["unit"] == "出手"


def test_shared_clause_forms_and_female_team_selector_translate():
    female = translate("出手后，令己阵女性精灵获得1次[免疫]（全阵共享1次；可触发3次）",
                       "ultimate", "测试:共享女性")
    load_plugin(female)
    trigger = female["triggers"][0]
    assert trigger["target"] == "己阵全体" and trigger["filter"] == {"sex": "女"}
    assert trigger["do"][0]["shared"] == 1
    assert trigger["do"][0]["charges"] == 1
    assert trigger["limit"] == {"per_battle": 3}

    contract = translate(
        "进入战斗时，若携带契约精灵，则令己阵全阵女性精灵获得[免疫]（持续1次受击，全阵共享2次）",
        "legend", "测试:契约共享")
    load_plugin(contract)
    trigger = contract["triggers"][0]
    assert trigger["if"]["owner.has_contract"] is True
    assert trigger["target"] == "己阵全体" and trigger["filter"] == {"sex": "女"}
    assert trigger["do"][0]["shared"] == 2

    derived = translate("出手后，令自身获得[免疫]（持续2次受击，全阵共享受击次数）",
                        "ultimate", "测试:共享受击次数")
    assert derived["triggers"][0]["do"][0]["shared"] == 2

    dodge_shared, leftovers = translate_partial(
        "超杀：若可触发额外效果，则额外令己阵精灵获得闪避率提升500%（持续1次受击，全阵共享受击次数；可触发3次）",
        "ultimate", "测试:闪避共享")
    assert dodge_shared is None and leftovers


def test_immune_attack_clauses_use_received_attack_duration():
    one = translate_partial("受到攻击前，令自身获得[免疫]（持续1次攻击）", "legend", "测试:7111")[0]
    three = translate_partial("出手后，获得2点通灵之魂，令自身获得[免疫]（持续1次攻击，可触发3次）",
                              "psychic", "测试:7170")[0]
    assert one["triggers"][0]["do"][0]["duration"]["unit"] == "受到攻击"
    assert three["triggers"][0]["do"][0]["duration"]["unit"] == "受到攻击"


def test_existing_immune_entry_and_spirit_plugin_use_independent_damage_status():
    plugins = load_dir(str(ROOT / "plugins"))
    entry = plugins["词条:免伤"]
    assert entry["triggers"][0]["do"][0]["name"] == "免伤"
    spirit = plugins["精灵:7238:天刑罪裁"]
    effects = [effect for trigger in spirit["triggers"] for effect in trigger["do"]
               if effect.get("effect") == "加状态"]
    assert any(effect.get("name") == "免伤" for effect in effects)
    with (ROOT / "plugins" / "spirits" / "SP" / "7238-天刑罪裁龙尊.json").open(encoding="utf-8") as stream:
        spirit_source = json.load(stream)
    assert "独立状态[免伤]" in spirit_source["note"]


def test_replay_immune_check_matches_and_reports_mismatch_with_segment_context():
    immune_plugin = load_plugin({"id": "test:immune", "name": "测试免疫", "status": "待验证",
                                 "triggers": [{"when": "开战", "target": "自身",
                                               "do": [{"effect": "加状态", "name": "免疫",
                                                       "tags": ["正面"],
                                                       "duration": {"unit": "大回合", "left": 1}}]}]})
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, plugins=["test:immune"])]
    record = rec(1, (0, 1), 101, [((1, 2), 0, 1000)])
    record["targets"][0]["raw"]["isIm"] = True   # 判定标记在受击目标层，不在 tn

    matched = by_key(replay(make_input(units), battle([record]), {"test:immune": immune_plugin}))
    assert (matched["immune"]["checked"], matched["immune"]["matched"]) == (1, 1)

    units[1]["plugins"] = []
    mismatch = by_key(replay(make_input(units), battle([record]), {}))["immune"]
    assert mismatch["checked"] == 1 and mismatch["matched"] == 0
    diff = mismatch["differences"][0]
    assert (diff["unit"], diff["skill_id"], diff["segment"], diff["expected"], diff["predicted"]) == (
        "1:2", 101, 1, True, False)


def test_replay_immune_check_counts_each_segment_and_skips_dodge_segments():
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    record = rec(1, (0, 1), 101, [((1, 2), 0, 1000)])
    record["targets"][0]["raw"]["tn"].update(att_hps="0,0", att_shps="0,0")
    record["targets"][0]["raw"]["isIm"] = False
    result = by_key(replay(make_input(units), battle([record]), {}))
    assert result["immune"]["checked"] == 2 and result["immune"]["matched"] == 2

    dodge = rec(1, (0, 1), 101, hits=())
    dodge["targets"] = [{"kind": "fighter", "team_id": 1, "fighter_id": 2,
                         "critical": False, "block": False,
                         "raw": {"isse": True, "ishit": False, "isIm": False, "tn": {"ahp": 1000}}}]
    units[1]["panel"]["闪避率"] = 1.0
    skipped = by_key(replay(make_input(units), battle([dodge]), {}))["immune"]
    assert skipped["checked"] == 0 and skipped["skipped"]["闪避"] == 1


def test_replay_executes_immune_targets_without_damage_fields_with_both_raw_flags():
    immune_plugin = load_plugin({"id": "test:two-hit-immune", "name": "测试两次免疫", "status": "待验证",
                                 "triggers": [{"when": "开战", "target": "自身",
                                               "do": [{"effect": "加状态", "name": "免疫",
                                                       "tags": ["正面"],
                                                       "duration": {"unit": "受击", "left": 2}}]}]})
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(0, 3, 1)]
    units[1]["plugins"] = ["test:two-hit-immune"]
    units[1]["panel"]["闪避率"] = 0.5

    first = rec(1, (0, 1), 101, hits=(), turn=1)
    first["targets"] = [{"kind": "fighter", "team_id": 1, "fighter_id": 2,
                          "critical": False, "block": False,
                          "raw": {"isse": True, "ishit": True, "isIm": True,
                                  "tn": {"ahp": 1000000}}}]
    filler_a = rec(2, (1, 2), 102, hits=(), turn=1)
    second = rec(3, (0, 1), 101, hits=(), turn=2)
    second["targets"] = [{"kind": "fighter", "team_id": 1, "fighter_id": 2,
                           "critical": False, "block": False,
                           "raw": {"isse": True, "ishit": False, "isIm": True,
                                   "tn": {"ahp": 1000000}}}]
    filler_b = rec(4, (1, 2), 102, hits=(), turn=2)
    third = rec(5, (0, 1), 101, [((1, 2), 0, 1000000)], turn=3)
    third["targets"][0]["raw"].update(isse=True, ishit=True, isIm=False)

    result = replay(make_input(units), battle([first, filler_a, second, filler_b, third]),
                    {"test:two-hit-immune": immune_plugin})
    checks = by_key(result)

    assert checks["immune"]["checked"] == 3
    assert checks["immune"]["matched"] == 3
    assert checks["dodge"]["checked"] == 3
    assert checks["dodge"]["matched"] == 3
