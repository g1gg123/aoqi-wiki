"""通灵师第一批的条件、插件与局部次数限制（合成数据）。"""
from pathlib import Path

import pytest

from aoqi_sim.assemble import SPIRIT_PLUGINS, assemble_unit
from aoqi_sim.clauses import translate_partial
from aoqi_sim.effects import PluginError
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin, matches, select
from aoqi_sim.skills import parse_skill, split_clauses
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


ROOT = Path(__file__).resolve().parents[2]
CLAUSES = [
    (7170, "出手后，获得2点通灵之魂，令自身获得[免疫]（持续1次攻击，可触发3次）", [2]),
    (7342, "出手后，令自身获得自身50%基础生命值上限的灵盾值（可触发3次），并吸收敌阵2点通灵之魂", [-2, 2]),
    (7410, "出手后，获得自身50%基础生命值上限的灵盾值（可触发3次），获得4点通灵之魂", [4]),
    (7523, "出手后，获得自身75%基础生命值上限的灵盾值（可触发3次），并降低敌阵3点通灵之魂", [-3]),
]


def engine(pid=None, extra=(), **owner_fields):
    units = [make_unit(0, 1, 0, hp=100000, plugins=[pid] if pid else [], **owner_fields)]
    units.extend(extra)
    units.append(make_unit(1, 9, 0, hp=100000, power_max=2000))
    eng = Engine(make_input(units, resources={"0": {"通灵之魂": {"value": 20}},
                                            "1": {"通灵之魂": {"value": 20}}}),
                 load_dir(str(ROOT / "plugins")), handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    return eng


def context(eng, **extra):
    ctx = {"owner": eng.units["0:1"], "actor": eng.units["0:1"],
           "target": eng.units["1:9"], "team": 0, "statuses": eng.statuses}
    ctx.update(extra)
    return ctx


def soul(eng, team):
    return eng.resources[team]["通灵之魂"]["value"]


def condition_plugin(key, value):
    return {"id": "测试", "name": "测试", "status": "待验证", "triggers": [
        {"when": "受击后", "if": {key: value}, "target": "自身",
         "do": [{"effect": "改计数", "name": "次数", "value": 1}]}]}


@pytest.mark.parametrize("key, good, bad", [
    ("event.immune", True, [False, 1, None]),
    ("event.hp_unchanged", True, [False, 1, None]),
    ("owner.shield_gt0", True, [False, 1, None]),
    ("event.restraint_lt", 1.0, [0, -1, True, "1", None]),
    ("event.restraint_lte", 1.0, [0, -1, True, "1", None]),
    ("target.power_gte_owner_plus", 900, [1.5, True, "900", None]),
])
def test_condition_validation(key, good, bad):
    load_plugin(condition_plugin(key, good))
    for value in bad:
        with pytest.raises(PluginError, match=key):
            load_plugin(condition_plugin(key, value))


def test_conditions_positive_negative_and_missing_context():
    eng = engine(power_max=1100)
    ctx = context(eng)
    for key, field, good, bad in [
        ("event.immune", "event_hit", {"immune": True}, {"immune": False}),
        ("event.hp_unchanged", "event_hp_loss", 0, 1),
    ]:
        assert matches({key: True}, dict(ctx, **{field: good}))
        assert not matches({key: True}, dict(ctx, **{field: bad}))
        assert not matches({key: True}, ctx)
    for key, good in [("event.restraint_lt", 0.5), ("event.restraint_lte", 1.0)]:
        assert matches({key: 1.0}, dict(ctx, event_hit={"restraint": good}))
        assert not matches({key: 1.0}, dict(ctx, event_hit={"restraint": 1.5}))
        assert not matches({key: 1.0}, ctx)
    assert not matches({"event.restraint_lt": 1.0}, dict(ctx, event_hit={"restraint": 1.0}))
    owner = eng.units["0:1"]
    owner.shield = 1
    assert matches({"owner.shield_gt0": True}, ctx)
    owner.shield = 0
    assert not matches({"owner.shield_gt0": True}, ctx)
    assert not matches({"owner.shield_gt0": True}, dict(ctx, owner=None))
    assert matches({"target.power_gte_owner_plus": 900}, ctx)
    assert not matches({"target.power_gte_owner_plus": 901}, ctx)
    for uid in ("0:1", "1:9"):
        value = eng.units[uid].spec.pop("power_max")
        assert not matches({"target.power_gte_owner_plus": 900}, ctx)
        eng.units[uid].spec["power_max"] = value


def test_highest_vigour_last_selector():
    eng = engine(extra=[make_unit(0, 2, 2), make_unit(0, 3, 6), make_unit(0, 4, 8)])
    ctx = context(eng)
    pick = lambda: select("己阵气势最高且站位最后1位", {}, ctx, eng.units)
    assert pick() == ["0:4"]
    eng.units["0:4"].alive = False
    assert pick() == ["0:3"]
    eng.units["0:2"].vigour += 1
    assert pick() == ["0:2"]
    eng.units["0:2"].slot = eng.units["0:3"].slot
    eng.units["0:3"].vigour = eng.units["0:2"].vigour
    assert pick() == ["0:3"]


@pytest.mark.parametrize("pid, team, change, kwargs, hit, damage, loss, cap", [
    ("精灵:6558:希罗德", 1, -1, {"shield": 10}, {}, 0, 0, None),
    ("精灵:7061:盖西瑞", 0, 1, {"shield": 10}, {}, 5, 0, None),
    ("精灵:6501:爱心", 0, 1, {}, {"restraint": 1}, 0, 0, None),
    ("精灵:7253:缪斯", 1, -3, {}, {"restraint": 0.5}, 0, 0, ("battle", 3)),
    ("精灵:6996:以世", 0, 2, {}, {"immune": True}, 0, 0, ("battle", 2)),
    ("精灵:7502:执御次元", 1, -4, {}, {}, 5, 0, ("round", 2)),
])
def test_incoming_plugins_and_limits(pid, team, change, kwargs, hit, damage, loss, cap):
    eng = engine(pid)
    owner, attacker = eng.units["0:1"], eng.units["1:9"]
    for key, value in kwargs.items():
        setattr(owner, key, value)
    fire = lambda: eng.fire("受击后", actor=attacker, target=owner,
                            event_hit=hit, event_damage=damage, event_hp_loss=loss)
    fire()
    assert soul(eng, team) == 20 + change
    count = cap[1] if cap else 4
    for _ in range(4):
        fire()
    assert soul(eng, team) == 20 + change * (count if cap else 5)
    eng.round += 1
    fire()
    expected = count + 1 if cap and cap[0] == "round" else (count if cap else 6)
    assert soul(eng, team) == 20 + change * expected


@pytest.mark.parametrize("pid", ["精灵:6558:希罗德", "精灵:7061:盖西瑞"])
def test_shield_plugins_check_remaining_shield(pid):
    eng = engine(pid)
    owner = eng.units["0:1"]
    owner.shield = 600
    eng.strike("1:9", owner.uid, 1, "测试", applied_value=500)
    assert owner.shield == 100
    team, change = (1, -1) if "希罗德" in pid else (0, 1)
    assert soul(eng, team) == 20 + change
    eng.strike("1:9", owner.uid, 1, "测试", applied_value=200)
    assert owner.shield == 0
    assert soul(eng, team) == 20 + change


def test_hp_loss_context_uses_actual_hp_after_shield():
    eng = engine("精灵:7502:执御次元")
    owner = eng.units["0:1"]
    owner.shield = 500
    eng.strike("1:9", owner.uid, 1, "测试", applied_value=300)
    assert owner.hp == 100000 and soul(eng, 1) == 16
    eng.strike("1:9", owner.uid, 1, "测试", applied_value=300)
    assert owner.hp == 99900 and soul(eng, 1) == 16


def test_lady_power_threshold_is_per_target():
    eng = engine("精灵:6988:L女士", power_max=1100)
    actor, target = eng.units["0:1"], eng.units["1:9"]
    eng.fire("受击后", actor=actor, target=target)
    assert soul(eng, 1) == 19
    target.spec["power_max"] = 1999
    eng.fire("受击后", actor=actor, target=target)
    assert soul(eng, 1) == 19
    target.spec["power_max"] = 2001
    eng.fire("受击后", actor=actor, target=target)
    assert soul(eng, 1) == 18


def test_dragon_first_action_only():
    eng = engine("精灵:7434:龙神")
    for _ in range(3):
        eng.fire("出手结算后", actor=eng.units["0:1"])
        eng.round += 1
    assert soul(eng, 0) == 24


def test_noya_pending_link_and_round_limit():
    eng = engine("精灵:7056:诺雅")
    owner = eng.units["0:1"]
    eng.fire("出手结算后", actor=owner)
    assert soul(eng, 0) == 20
    eng.add_status(owner.uid, Status("待发连携", "测试", charges=1), "测试")
    for _ in range(3):
        eng.fire("出手结算后", actor=owner)
    assert soul(eng, 0) == 24
    eng.round += 1
    eng.fire("出手结算后", actor=owner)
    assert soul(eng, 0) == 26


def test_psychic_arms_healing_reduction_for_next_action_only():
    eng = engine("精灵:7028:疗愈衰减")
    owner, target = eng.units["0:1"], eng.units["1:9"]
    attack = lambda: eng.fire("出手前", actor=owner, target=target)
    attack()
    assert not eng.statuses.has(target.uid, "疗愈衰减")
    eng.fire("通灵", actor=owner)
    assert eng.statuses.has(owner.uid, "待施疗愈衰减")
    eng.fire("出手前", actor=target, target=owner)
    assert eng.statuses.has(owner.uid, "待施疗愈衰减")
    attack()
    assert not eng.statuses.has(owner.uid, "待施疗愈衰减")
    states = eng.statuses.get_all(target.uid, "疗愈衰减")
    assert len(states) == 1 and states[0].params["value"] == 1.2
    attack()
    eng.fire("通灵", actor=owner)
    attack()
    assert len(eng.statuses.get_all(target.uid, "疗愈衰减")) == 1
    eng.round += 1
    eng.fire("通灵", actor=owner)
    attack()
    assert len(eng.statuses.get_all(target.uid, "疗愈衰减")) == 2


def test_fanas_links_highest_vigour_last_ally():
    eng = engine("精灵:6890:法纳斯", extra=[make_unit(0, 2, 8)])
    eng.fire("通灵", actor=eng.units["0:1"])
    assert eng.statuses.has("0:2", "待发连携")
    assert not eng.statuses.has("0:1", "待发连携")


def test_registry_preserves_love_first_and_fanas_other_base():
    assert SPIRIT_PLUGINS[7042][0][0] == "精灵:7108:倾心永恋"
    assert any(pid == "精灵:6890:法纳斯" for pid, _ in SPIRIT_PLUGINS[6898])
    assert any(pid == "精灵:7028:疗愈衰减" for pid, _ in SPIRIT_PLUGINS[7042])
    library = load_dir(str(ROOT / "plugins" / "spirits"))
    assert library["精灵:7028:疗愈衰减"]["register"][0]["order"] == 1


@pytest.mark.parametrize("race, pid", [
    (6558, "精灵:6558:希罗德"), (7061, "精灵:7061:盖西瑞"),
    (6501, "精灵:6501:爱心"), (7253, "精灵:7253:缪斯"),
    (6996, "精灵:6996:以世"), (7502, "精灵:7502:执御次元"),
    (6988, "精灵:6988:L女士"), (7434, "精灵:7434:龙神"),
    (7056, "精灵:7056:诺雅"), (7028, "精灵:7028:疗愈衰减"),
    (7042, "精灵:7028:疗愈衰减"), (6890, "精灵:6890:法纳斯"),
    (6898, "精灵:6890:法纳斯"),
])
def test_plugins_assemble_from_exact_registered_clauses(race, pid):
    library = load_dir(str(ROOT / "plugins" / "spirits"))
    clause = next(text for plugin_id, text in SPIRIT_PLUGINS[race] if plugin_id == pid)
    assert split_clauses("1." + clause + "；") == [clause]
    assert parse_skill("1." + clause + "；")["clauses"] == [clause]
    unit = make_unit(0, 1, 0, race_id=race)
    result = assemble_unit(unit, clause, set(library), ())
    assert pid in unit["plugins"]
    assert result["clauses"] == []


@pytest.mark.parametrize("pid, hit, damage, loss", [
    ("精灵:6501:爱心", {"restraint": 1.3}, 0, 0),
    ("精灵:7253:缪斯", {"restraint": 1}, 0, 0),
    ("精灵:6996:以世", {"immune": False}, 0, 0),
    ("精灵:7502:执御次元", {}, 0, 0),
    ("精灵:7502:执御次元", {}, 100, 1),
    ("精灵:7061:盖西瑞", {}, 0, 0),
])
def test_incoming_plugins_reject_nonmatching_hits(pid, hit, damage, loss):
    eng = engine(pid)
    owner = eng.units["0:1"]
    owner.shield = 100
    eng.fire("受击后", actor=eng.units["1:9"], target=owner,
             event_hit=hit, event_damage=damage, event_hp_loss=loss)
    assert soul(eng, 0) == soul(eng, 1) == 20


def test_immune_plugin_uses_hit_snapshot_after_immunity_consumption():
    eng = engine("精灵:6996:以世")
    eng.add_status("0:1", Status("免疫", "测试", duration={"unit": "受击", "left": 1}), "测试")
    eng.strike("1:9", "0:1", 1, "测试")
    assert soul(eng, 0) == 22
    assert not eng.statuses.has("0:1", "免疫")
    eng.strike("1:9", "0:1", 1, "测试")
    assert soul(eng, 0) == 22


@pytest.mark.parametrize("race, clause, values", CLAUSES)
def test_soul_fragments_have_independent_unlimited_triggers(race, clause, values):
    plugin, rest = translate_partial(clause, "ultimate", "子句:%d:ultimate:1" % race)
    assert plugin is not None and rest == []
    load_plugin(plugin)
    soul_triggers = [t for t in plugin["triggers"] if any(
        e.get("resource") == "通灵之魂" for e in t["do"])]
    assert [e["value"] for t in soul_triggers for e in t["do"]] == values
    assert all(not t.get("limit") for t in soul_triggers)
    assert any(t.get("limit") == {"per_battle": 3} for t in plugin["triggers"])
    owner = make_unit(0, 1, 0, hp=100000, plugins=[{"id": plugin["id"], "plugin": plugin}])
    eng = Engine(make_input([owner, make_unit(1, 9, 0)],
                           resources={"0": {"通灵之魂": {"value": 20}},
                                      "1": {"通灵之魂": {"value": 20}}}), {},
                 handlers={}, scene_handlers={})
    eng.begin()
    eng.current_kind = "ultimate"
    for _ in range(4):
        eng.fire("出手结算后", actor=eng.units["0:1"])
    expected_own = sum(v for v in values if v > 0)
    expected_enemy = sum(v for v in values if v < 0)
    assert soul(eng, 0) == 20 + 4 * expected_own
    assert soul(eng, 1) == 20 + 4 * expected_enemy


@pytest.mark.parametrize("race, clause, values", CLAUSES)
def test_local_limit_fix_leaves_later_unknown_branch(race, clause, values):
    branch = "若己阵没有测试精灵，则获得[未实现效果]"
    plugin, rest = translate_partial(clause + "，" + branch, "ultimate", "子句:%d:ultimate:1" % race)
    assert rest == ["若己阵没有测试精灵", "则获得[未实现效果]"]
    assert [e["value"] for t in plugin["triggers"] for e in t["do"]
            if e.get("resource") == "通灵之魂"] == values
