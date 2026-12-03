from pathlib import Path

import pytest

from aoqi_sim.effects import PluginError
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI
from aoqi_sim.plugins import load_dir, load_plugin, matches
from aoqi_sim.rules import RULE_STATUS
from aoqi_sim.rules import target as target_rules
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def duel(**scene):
    return Engine(make_input([make_unit(0, 1, 0, hp=10000000),
                              make_unit(1, 2, 0, hp=10000000)], **scene), {}, handlers={})


def plugin(when="开战", condition=None, target="自身", effects=None):
    return {"id": "测试", "name": "测试", "status": "待验证", "triggers": [
        {"when": when, "if": condition or {}, "target": target,
         "do": effects or [{"effect": "改气势", "value": 20}]}]}


def act(engine, targets=None):
    owner = engine.units["0:1"]
    return engine.execute(owner, "normal", owner.spec["skills"]["normal"], targets=targets)


def test_handler_add_bonus():
    engine = duel()
    api = HandlerAPI(engine, "0:1")
    for key in ("超物攻", "超魔攻", "超物防", "超魔防", "伤害提升", "受伤减少"):
        api.add_bonus("0:1", key, 10, "flat", "测试")
        api.add_bonus("0:1", key, 0.2, "rate", "测试")
        assert engine.units["0:1"].flat[key] == 10
        assert engine.units["0:1"].rate[key] == 0.2


@pytest.mark.parametrize("params, expected", [({}, 1100 + 3999999), ({"value": 1234}, 1100 + 1234)])
def test_instant_kill_adds_fixed_damage_and_consumes(params, expected):
    engine = duel()
    engine.add_status("0:1", Status("瞬杀", "测试", charges=1, params=params), "测试")
    engine.add_status("0:1", Status("固伤提升", "测试", params={"value": 0.5}), "测试")   # 200 × 0.5 = 100
    assert engine.strike("0:1", "1:2", 2, "测试") == expected
    assert not engine.statuses.has("0:1", "瞬杀")
    assert any("瞬杀" in note for note in engine.log[-1]["notes"])
    assert engine.strike("0:1", "1:2", 2, "测试") == 1100


@pytest.mark.parametrize("reduction, expected", [(1, 800), (10, 0)])      # 降低 200 × ARG
def test_fixed_damage_reduction_floors_at_zero(reduction, expected):
    engine = duel()
    engine.add_status("1:2", Status("固伤降低", "测试", params={"value": reduction}), "测试")
    assert engine.strike("0:1", "1:2", 2, "测试") == expected
    assert any("固伤降低" in note for note in engine.log[-1]["notes"])


def test_immunity_is_last_after_instant_kill_and_reduction():
    engine = duel()
    engine.add_status("0:1", Status("瞬杀", "测试", charges=1, params={"value": 2000}), "测试")
    engine.add_status("1:2", Status("固伤降低", "测试", params={"value": 1}), "测试")
    engine.add_status("1:2", Status("免疫", "测试"), "测试")
    assert engine.strike("0:1", "1:2", 2, "测试") == 0
    assert not engine.statuses.has("0:1", "瞬杀")
    assert engine.log[-1]["notes"][-1] == "免疫攻击伤害"


def test_instant_kill_then_reduction_and_consumes_one_charge():
    engine = duel()
    engine.add_status("0:1", Status("瞬杀", "测试", charges=2, params={"value": 2000}), "测试")
    engine.add_status("1:2", Status("固伤降低", "测试", params={"value": 1}), "测试")
    assert engine.strike("0:1", "1:2", 2, "测试") == 1000 + 2000 - 200
    assert engine.statuses.get("0:1", "瞬杀").charges == 1


@pytest.mark.parametrize("focus, hidden, expected", [
    ({"1:3"}, set(), "1:3"), (set(), {"1:2"}, "1:3"),
    (set(), {"1:2", "1:3"}, "1:2"), ({"1:2"}, {"1:2"}, "1:3"),
    ({"1:3"}, {"1:2", "1:3"}, "1:3")])
def test_target_focus_and_hidden(focus, hidden, expected):
    enemies = [("1:2", 0), ("1:3", 1)]
    assert target_rules.pick_with_status(0, enemies, focus, hidden) == expected
    assert target_rules.pick_with_status(0, [], focus, hidden) is None
    engine = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10000),
                                make_unit(1, 3, 1, hp=10000)]), {}, handlers={})
    for uid in focus:
        engine.add_status(uid, Status("集中·测试", "测试"), "测试")
    for uid in hidden:
        engine.add_status(uid, Status("隐身", "测试"), "测试")
    act(engine)
    assert next(event for event in engine.log if event["type"] == "伤害")["target"] == expected
    # 2026-11-04（t12）：条目末尾追加了「[解神印记]越过[隐身]」的例外（只对带[解神掌控]的单位）；
    # 2026-11-04（第七轮集成）：等级由「待验证」升为「部分验证」（598/598 重写、219 场无真反例）。
    # 两者都只锁开头口径，不要求整串逐字相等。
    assert RULE_STATUS["集中与隐身"].startswith("部分验证（集中优先")


def test_explicit_targets_are_not_redirected():
    engine = duel()
    engine.add_status("1:2", Status("隐身", "测试"), "测试")
    assert act(engine, ["1:2"]) == [500]


@pytest.mark.parametrize("name, params", [("灵力枷锁", {}), ("无法行动", {}),
                                         ("自定义控制", {"no_action": True})])
def test_no_action_skips_expires_and_recovers(name, params):
    engine = duel()
    engine.add_status("0:1", Status(name, "测试", duration={"unit": "出手", "left": 1},
                                   params=params), "测试")
    engine._play_round(1)
    skipped = [event for event in engine.log if event["type"] == "跳过出手"]
    assert [(event["unit"], event["reason"]) for event in skipped] == [("0:1", name)]
    assert not engine.statuses.has("0:1", name)
    assert not any(event["type"] == "出手" and event["actor"] == "0:1" for event in engine.log)
    engine._play_round(2)
    assert any(event["type"] == "出手" and event["actor"] == "0:1" and event["round"] == 2
               for event in engine.log)


@pytest.mark.parametrize("queued", [True, False])
def test_extra_action_also_skips_no_action(queued):
    engine = duel()
    engine.add_status("0:1", Status("灵力枷锁", "测试", duration={"unit": "出手", "left": 1}), "测试")
    if queued:
        def extra(api, ctx):
            api.grant_extra_turn(0, "0:1", "大回合初", "测试")
        api = HandlerAPI(engine, "0:1")
        api.on("大回合开始", extra)
        engine.handler_bindings.append(api)
        engine._play_round(1)
    else:
        engine.grant_extra_action("0:1", "连击", "测试")
        engine._drain_extra()
    assert any(event["type"] == "跳过出手" for event in engine.log)
    assert not engine.statuses.has("0:1", "灵力枷锁")


def test_handler_resource_defaults_to_zero_and_reads_value():
    engine = duel(resources={"0": {"通灵之魂": {"value": 7, "max": 14}}, "1": {}})
    api = HandlerAPI(engine, "0:1")
    assert api.resource(0, "通灵之魂") == 7
    assert api.resource(1, "通灵之魂") == api.resource(2, "缺省") == 0
    assert engine.resources[1] == {}


def test_explicit_execute_still_acts_with_no_action_for_replay():
    engine = duel()
    engine.add_status("0:1", Status("灵力枷锁", "测试", duration={"unit": "出手", "left": 1}), "测试")
    assert act(engine, ["1:2"]) == [500]
    assert not any(event["type"] == "跳过出手" for event in engine.log)


def test_unreadable_target_base_job_is_unsupported_once():
    pid = "测试.职业条件"
    p = load_plugin({"id": pid, "name": "基础职业条件", "status": "待验证", "triggers": [
        {"when": "出手前", "if": {"target.base_job_in": ["神盾"]}, "target": "自身",
         "do": [{"effect": "改气势", "value": 1}]},
        {"when": "出手前", "if": {"target.base_job_not_in": ["神盾"]}, "target": "自身",
         "do": [{"effect": "改气势", "value": 1}]}]})
    actor = make_unit(0, 1, 0, plugins=[pid])
    target = make_unit(1, 2, 0, job=None)
    engine = Engine(make_input([actor, target]), {pid: p}, handlers={})
    engine.begin()

    for _ in range(2):
        engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:2"])

    assert len(engine.unsupported_list) == 1
    assert "基础职业无法识别" in engine.unsupported_list[0]["message"]
    assert not any(e.get("source") == "插件 %s" % pid for e in engine.log if e["type"] == "气势")


def test_missing_relation_data_is_unsupported_once_even_for_false_condition():
    pid = "测试.契约条件"
    p = load_plugin({"id": pid, "name": "契约条件", "status": "待验证", "triggers": [
        {"when": "出手前", "if": {"owner.has_contract": False}, "target": "自身",
         "do": [{"effect": "改气势", "value": 1}]}]})
    actor = make_unit(0, 1, 0, plugins=[pid])
    target = make_unit(1, 2, 0)
    engine = Engine(make_input([actor, target]), {pid: p}, handlers={})
    engine.begin()

    for _ in range(2):
        engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:2"])

    assert len(engine.unsupported_list) == 1
    assert "关系数据" in engine.unsupported_list[0]["message"]
    assert not any(e.get("source") == "插件 %s" % pid for e in engine.log if e["type"] == "气势")


def test_no_action_false_does_not_skip():
    engine = duel()
    engine.add_status("0:1", Status("自定义状态", "测试", params={"no_action": False}), "测试")
    engine._play_round(1)
    assert not any(event["type"] == "跳过出手" for event in engine.log)


@pytest.mark.parametrize("kind, expected", [("normal", 100), ("ultimate", 0)])
def test_after_settlement_sees_vigour_and_expired_status(kind, expected):
    engine = duel()
    api = HandlerAPI(engine, "0:1")
    seen = []
    api.on("出手结算后", lambda api, ctx: seen.append(
        (ctx["actor"].vigour, api.has_status("0:1", "短期状态"), ctx["target"].uid)))
    engine.handler_bindings.append(api)
    engine.add_status("0:1", Status("短期状态", "测试", duration={"unit": "出手", "left": 1}), "测试")
    owner = engine.units["0:1"]
    engine.execute(owner, kind, owner.spec["skills"][kind])
    assert seen == [(expected, False, "1:2")]


def test_after_settlement_plugin_and_no_target():
    loaded = load_plugin(plugin(when="出手结算后", condition={"actor.is_owner": True}))
    engine = Engine(make_input([make_unit(0, 1, 0, plugins=["测试"]),
                                make_unit(1, 2, 0)]), {"测试": loaded}, handlers={})
    assert act(engine, []) == []
    assert engine.units["0:1"].vigour == 120


def test_after_settlement_precedes_link_reserve_consumption():
    engine = duel()
    api = HandlerAPI(engine, "0:1")
    api.on("出手结算后", lambda api, ctx: api.grant_extra_action("0:1", "连携", "测试"))
    engine.handler_bindings.append(api)
    act(engine)
    assert engine.peek_extra() == ("0:1", "连携")
    assert not engine.statuses.has("0:1", "待发连携")


def test_dead_actor_does_not_fire_after_settlement():
    engine = duel()
    api = HandlerAPI(engine, "0:1")
    seen = []
    api.on("出手后", lambda api, ctx: api.destroy("1:2", "0:1", 10000000, "测试"))
    api.on("出手结算后", lambda api, ctx: seen.append(ctx))
    engine.handler_bindings.append(api)
    engine.halt_on_end = False
    act(engine)
    assert not engine.units["0:1"].alive
    assert seen == []


@pytest.mark.parametrize("powers, expected", [([10, 30, 20], {"0:2", "0:3"}),
                                            ([10, None, 20], {"0:1", "0:2", "0:3"}),
                                            ([10, True, 20], {"0:1", "0:2", "0:3"})])
def test_dragon_awakening_selects_by_power_or_all(powers, expected):
    units = [make_unit(0, index + 1, index, tags=["龙尊"], power_max=power)
             for index, power in enumerate(powers)]
    units += [make_unit(1, 4, 0, tags=["龙尊"]), make_unit(1, 5, 1, tags=["龙尊"])]
    engine = Engine(make_input(units), {}, handlers={})
    engine.begin()
    chosen = {uid for uid in engine.units if engine.statuses.has(uid, "龙尊权能")}
    assert chosen == expected | {"1:4", "1:5"}
    for uid in chosen:
        status = engine.statuses.get(uid, "龙尊权能")
        assert status.source == "龙尊觉醒" and status.tags == {"正面"}


def test_dragon_awakening_ties_and_before_begin_hook():
    units = [make_unit(0, fid, slot, tags=["龙尊"], power_max=20)
             for fid, slot in [(3, 2), (2, 0), (1, 1)]] + [make_unit(1, 4, 0)]
    engine = Engine(make_input(units), {}, handlers={})
    seen = []
    api = HandlerAPI(engine, "0:2")
    api.on("开战", lambda api, ctx: seen.append(api.has_status("0:2", "龙尊权能")))
    engine.handler_bindings.append(api)
    engine.begin()
    assert seen == [True]
    assert {uid for uid in engine.units if engine.statuses.has(uid, "龙尊权能")} == {"0:1", "0:2"}


def test_dragon_awakening_without_dragons_does_nothing():
    engine = duel()
    engine.begin()
    assert not any(event["type"] == "状态" for event in engine.log)
    # Wave 14（2026-12-04）在原句末尾追加了全库核验段，原句语义不变：改锁前缀 + 追加段。
    dragon_status = RULE_STATUS["龙尊觉醒"]
    assert dragon_status.startswith("约定（我方按极限战斗力取前 2；敌方缺数据时上阵龙尊全部持有），待验证")
    assert "2026-12-04 Wave 14" in dragon_status


def test_destroy_effect_hits_each_target_and_shield():
    loaded = load_plugin(plugin(target="敌阵全体", effects=[{"effect": "毁灭伤害", "value": 200}]))
    engine = Engine(make_input([make_unit(0, 1, 0, plugins=["测试"]),
                                make_unit(1, 2, 0), make_unit(1, 3, 1)]), {"测试": loaded}, handlers={})
    engine.add_shield("1:2", 50, "测试")
    engine.begin()
    assert engine.units["1:2"].hp == 850 and engine.units["1:2"].shield == 0
    assert engine.units["1:3"].hp == 800
    assert [event["damage_type"] for event in engine.log if event["type"] == "伤害"] == ["毁灭", "毁灭"]


def test_scene_destroy_without_owner_is_unsupported():
    loaded = load_plugin(plugin(target="敌阵全体", effects=[{"effect": "毁灭伤害", "value": 200}]))
    engine = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)],
                               plugins={"0": ["测试"], "1": []}), {"测试": loaded}, handlers={})
    engine.begin()
    assert engine.unsupported_list[0]["message"] == "场景插件的毁灭伤害没有攻击者"
    assert engine.units["1:2"].hp == 1000


@pytest.mark.parametrize("effect, target", [({"effect": "毁灭伤害"}, "目标"),
    ({"effect": "毁灭伤害", "value": True}, "目标"),
    ({"effect": "毁灭伤害", "value": 1}, None)])
def test_destroy_effect_validation(effect, target):
    with pytest.raises(PluginError):
        load_plugin(plugin(target=target, effects=[effect]))


@pytest.mark.parametrize("value", [0, -1, 1.5, True, "2", None])
def test_round_gte_rejects_non_positive_integer(value):
    with pytest.raises(PluginError, match="正整数"):
        load_plugin(plugin(condition={"round.gte": value}))


def test_round_gte_matches_and_fires():
    assert not matches({"round.gte": 2}, {})
    assert not matches({"round.gte": 2}, {"round": 1})
    assert matches({"round.gte": 2}, {"round": 2})
    assert matches({"round.gte": 2}, {"round": 3})
    loaded = load_plugin(plugin(when="大回合开始", condition={"round.gte": 2}))
    engine = Engine(make_input([make_unit(0, 1, 0, plugins=["测试"]),
                                make_unit(1, 2, 0)]), {"测试": loaded}, handlers={})
    engine.begin_round(1)
    assert engine.units["0:1"].vigour == 50
    engine.begin_round(2)
    assert engine.units["0:1"].vigour == 70


def stargod_engine(name):
    library = load_dir(str(Path(__file__).resolve().parents[2] / "plugins"))
    loaded = library["星神:" + name]
    # E 系列第 2 轮（2026-10-21）之后：气贯星河的大回合 +20 改为并入[灵初被动]回满目标
    # （restore_vigour_bonus），依据 14 场试用战报，状态从「文档确认」改为「待验证」
    assert loaded["status"] in ("文档确认", "待验证")
    assert loaded["source"] == {"kind": "官方星神", "name": name, "where": "stargodservice Sgsv3Config"}
    return Engine(make_input([make_unit(0, 1, 0, hp=2000000, plugins=["星神:" + name]),
                              make_unit(1, 2, 0, hp=2000000, start_vigour=100)]), library, handlers={})


def test_tiansha_stargod_only_triggers_once():
    engine = stargod_engine("天煞孤星")
    engine.begin()
    act(engine)
    assert engine.units["1:2"].hp == 1499500
    # 2026-11-03 受击回气：150 挨打 +50 → 200，随后[天煞孤星]把它压回 100
    assert engine.units["1:2"].vigour == 100
    act(engine)
    assert engine.units["1:2"].hp == 1499000
    assert engine.units["1:2"].vigour == 150       # 再一次受击回气 +50
    assert len([event for event in engine.log if event["type"] == "伤害"
                and event["damage_type"] == "毁灭"]) == 1


def test_qiguan_stargod_skips_first_round_adds_twenty_second():
    engine = stargod_engine("气贯星河")
    engine.begin()
    engine.begin_round(1)
    assert engine.units["0:1"].vigour == 50
    engine.begin_round(2)
    assert engine.units["0:1"].vigour == 70


@pytest.mark.parametrize("kind, extra", [("normal", None), ("normal", "连携"), ("other", "连击")])
def test_game_link_reserve_triggers_after_holders_next_action(kind, extra):
    engine = duel()
    engine.begin()
    owner = engine.units["0:1"]
    skill = owner.spec["skills"]["normal"]
    engine.add_status(owner.uid, Status("连携储备", "测试", charges=1,
                                        tags=("灵初", "正面")), "测试")

    engine.execute(owner, kind, skill, targets=[], extra=extra)

    assert engine.peek_extra() == (owner.uid, "连携")
    assert not engine.statuses.has(owner.uid, "连携储备")


def test_link_reserve_gained_during_action_waits_for_next_action():
    engine = duel()
    owner = engine.units["0:1"]
    api = HandlerAPI(engine, owner.uid)
    granted = [False]

    def grant_during_action(api, ctx):
        if not granted[0]:
            api.add_status(owner.uid, Status("连携储备", "测试", charges=1,
                                             tags=("灵初", "正面")), "测试")
            granted[0] = True

    api.on("出手后", grant_during_action)
    engine.handler_bindings.append(api)

    engine.execute(owner, "normal", owner.spec["skills"]["normal"], targets=[])
    assert engine.peek_extra() == (None, None)
    assert engine.statuses.get(owner.uid, "连携储备").charges == 1

    engine.execute(owner, "normal", owner.spec["skills"]["normal"], targets=[], extra="连携")
    assert engine.peek_extra() == (owner.uid, "连携")
    assert not engine.statuses.has(owner.uid, "连携储备")


def test_link_reserve_does_not_trigger_if_holder_dies_during_settlement_hook():
    engine = duel()
    engine.begin()
    engine.halt_on_end = False
    owner = engine.units["0:1"]
    engine.add_status(owner.uid, Status("连携储备", "测试", charges=1), "测试")
    api = HandlerAPI(engine, owner.uid)
    api.on("出手结算后", lambda api, ctx: api.destroy(owner.uid, owner.uid, owner.hp, "测试"))
    engine.handler_bindings.append(api)

    engine.execute(owner, "normal", owner.spec["skills"]["normal"], targets=[])

    assert not owner.alive
    assert engine.peek_extra() == (None, None)


def test_life_supply_heals_by_panel_hp_rate_and_is_removed():
    # 精灵试用 ly-vs-ars：苍芜灵王 6790 面板 3967473、上限 11902419（生命上限 +200%），
    # [生命补给·50%] 在第 2 个大回合开始时回 1983736 = floor(面板 × 50%)，不是按上限
    engine = Engine(make_input([make_unit(0, 1, 0, hp=3967473), make_unit(1, 2, 0)]), {}, handlers={})
    me = engine.units["0:1"]
    me.max_hp, me.hp = 11902419, 7233121          # 开战上限是面板的 3 倍，挨打后剩 7233121
    engine.add_status("0:1", Status("生命补给", "测试", params={"rate": 0.5}), "测试")

    engine.begin_round(2)

    assert engine.units["0:1"].hp == 7233121 + 1983736
    assert not engine.statuses.has("0:1", "生命补给")


def test_life_supply_granted_by_round_start_hook_waits_until_next_round():
    engine = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {}, handlers={})
    engine.destroy("1:2", "0:1", 600, "测试")
    api = HandlerAPI(engine, "0:1")
    granted = [False]

    def grant_once(api, ctx):
        if not granted[0]:
            api.add_status("0:1", Status("生命补给", "大回合开始", params={"value": 250}), "大回合开始")
            granted[0] = True

    api.on("大回合开始", grant_once)
    engine.handler_bindings.append(api)

    engine.begin_round(1)
    assert engine.units["0:1"].hp == 400
    assert engine.statuses.has("0:1", "生命补给")

    engine.begin_round(2)
    assert engine.units["0:1"].hp == 650
    assert not engine.statuses.has("0:1", "生命补给")


def test_ally_link_trigger_still_runs_if_action_owner_dies_after_settlement_hook():
    engine = Engine(make_input([make_unit(0, 1, 0), make_unit(0, 3, 1), make_unit(1, 2, 0)],
                               rules={"combo_trigger": "ally"}), {}, handlers={})
    engine.begin()
    actor, ally = engine.units["0:1"], engine.units["0:3"]
    engine.add_status(ally.uid, Status("待发连携", "测试", charges=1), "测试")
    api = HandlerAPI(engine, actor.uid)
    api.on("出手结算后", lambda api, ctx: api.destroy(actor.uid, actor.uid, actor.hp, "测试"))
    engine.handler_bindings.append(api)

    engine.execute(actor, "normal", actor.spec["skills"]["normal"], targets=[])

    assert not actor.alive
    assert engine.peek_extra() == (ally.uid, "连携")
    assert not engine.statuses.has(ally.uid, "待发连携")
