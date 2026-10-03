"""G3 强制完整回合与结束后时机（合成数据）。"""
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI
from aoqi_sim.rules import RULE_STATUS
from aoqi_sim.rules.order import TurnQueue
from tests.sim.simbuild import make_input, make_unit


def battle():
    return Engine(make_input([make_unit(0, 1, 0, hp=1000000),
                              make_unit(0, 3, 1, hp=1000000),
                              make_unit(1, 2, 0, hp=1000000)], max_rounds=1), {}, handlers={})


def test_forced_prioritizes_side_and_clears_on_use():
    q = TurnQueue()
    assert q.forced is None
    q.queues = {0: ["0:1", "0:3"], 1: ["1:2"]}
    assert q.take_turn() == (0, "0:1")
    q.forced = 0
    assert q.next_side() == 0
    assert q.take_turn() == (0, "0:3")
    assert q.forced is None and not q.extra
    assert q.next_side() == 1


def test_immediate_precedes_and_preserves_forced():
    q = TurnQueue()
    q.queues = {0: ["0:1"], 1: ["1:2"]}
    q.forced = 0
    q.grant_now(1, "1:2")
    assert q.next_side() == 1
    assert q.take_turn() == (1, "1:2")
    assert q.extra and q.forced == 0
    assert q.take_turn() == (0, "0:1")
    assert q.forced is None


def test_empty_forced_side_is_ignored_and_cleared():
    q = TurnQueue()
    q.queues = {0: [], 1: ["1:2"]}
    q.forced = 0
    assert q.next_side() == 1
    assert q.take_turn() == (1, "1:2")
    assert q.forced is None
    q.forced = 0
    assert q.take_turn() == (None, None)
    assert q.forced is None


def test_start_round_clears_forced():
    engine = battle()
    engine.queue.forced = 1
    engine.begin_round(1)
    assert engine.queue.forced is None


def test_turn_end_after_runs_after_all_turn_end_handlers():
    engine = battle()
    seen = []
    for uid in ("0:1", "0:3"):
        api = HandlerAPI(engine, uid)
        api.on("完整回合结束", lambda api, ctx: seen.append(("结束", api.owner_uid)))
        api.on("完整回合结束后", lambda api, ctx: seen.append(("结束后", api.owner_uid)))
        engine.handler_bindings.append(api)
    engine.end_turn(0)
    assert seen == [("结束", "0:1"), ("结束", "0:3"), ("结束后", "0:1"), ("结束后", "0:3")]


def test_force_next_turn_in_free_run_and_api():
    engine = battle()
    api = HandlerAPI(engine, "0:1")
    def force(api, ctx):
        if ctx["event_team"] == 0 and api.turn_number(0) == 1:
            assert not api.has_immediate_turn()
            api.force_next_turn(0, "测试")
    api.on("完整回合结束后", force)
    engine.handler_bindings.append(api)
    out = engine.run()
    actions = [e["actor"] for e in out["log"] if e["type"] == "出手"]
    assert actions == ["0:1", "0:3", "1:2"]
    event = next(e for e in out["log"] if e.get("effect") == "强制下一回合")
    assert (event["team"], event["source"]) == (0, "测试")
    engine.grant_extra_turn(0, "0:1", "完整回合后", "测试")
    assert api.has_immediate_turn()


def test_frenzy_rule_status():
    assert RULE_STATUS["战斗狂潮"] == "已验证（1 场时序：额外回合后保留，下一个非额外完整回合归己方）"
