import types

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI, load_handlers
from aoqi_sim.model import InputError
from tests.sim.simbuild import make_input, make_unit


def test_registry_has_pilots():
    reg = load_handlers()
    assert 7433 in reg and 7396 in reg


def test_unknown_handler_rejected():
    u = make_unit(0, 1, 0, handlers=["handler:1"])
    with pytest.raises(InputError, match="处理器 handler:1 不存在"):
        Engine(make_input([u, make_unit(1, 2, 0)]), {}, handlers={})


def test_api_rejects_unknown_timing():
    eng = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {}, handlers={})
    with pytest.raises(ValueError):
        HandlerAPI(eng, "0:1").on("不存在", lambda api, ctx: None)


def test_handler_called_after_plugins_in_slot_order():
    calls = []

    def make(tag):
        mod = types.ModuleType(tag)
        mod.RACE_IDS = ()
        mod.register = lambda api: api.on("开战", lambda a, ctx: calls.append((tag, ctx["owner"].uid)))
        return mod
    a, b = make_unit(0, 1, 5, handlers=["handler:11"]), make_unit(0, 2, 1, handlers=["handler:12"])
    eng = Engine(make_input([a, b, make_unit(1, 3, 0)]), {}, handlers={11: make("a"), 12: make("b")})
    eng.begin()
    assert calls == [("b", "0:2"), ("a", "0:1")]


def test_lei_appends_round_end_turns():
    lei = make_unit(1, 9, 6, race_id=7433, handlers=["handler:7433"], hp=10 ** 7)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), lei]), {})
    eng.begin()
    tails = []
    for n in (1, 2, 3, 4):
        eng.begin_round(n)
        tails.append(eng.queue.snapshot()[1])
        eng.end_round()
    assert tails == [["1:9", "1:9"], ["1:9"] * 3, ["1:9"] * 4, ["1:9"] * 4]
    assert any("战意" in x["message"] for x in eng.unsupported_list)


def test_ji_shields():
    ji = make_unit(1, 9, 0, race_id=7396, handlers=["handler:7396"], hp=1000)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), ji]), {})
    eng.begin()
    eng.begin_round(1)
    u = eng.units["1:9"]
    eng.execute(u, "ultimate", u.spec["skills"]["ultimate"])
    assert u.shield == 500
    eng.end_turn(1)
    assert u.shield == 750 and eng.statuses.stacks("1:9", "无极灵力") == 1
    eng.end_turn(0)
    assert u.shield == 750                       # 敌方完整回合不触发
    for _ in range(3):
        eng.execute(u, "ultimate", u.spec["skills"]["ultimate"])
    assert u.shield == 750 + 500 * 2             # 超杀灵盾最多 3 次
    eng.end_turn(1)
    eng.end_turn(1)
    shield = u.shield
    eng.end_turn(1)                              # 「无极护盾」持续 3 个己方完整回合，已到期
    assert u.shield == shield
    eng.begin_round(2)
    assert eng.statuses.stacks("1:9", "无极灵力") == 0


def test_api_units_listing():
    eng = Engine(make_input([make_unit(0, 1, 4), make_unit(0, 2, 1), make_unit(1, 3, 0)]), {}, handlers={})
    api = HandlerAPI(eng, "0:1")
    assert [u.uid for u in api.units()] == ["0:2", "0:1", "1:3"]
    eng.units["0:2"].alive = False
    assert [u.uid for u in api.units(team=0)] == ["0:1"]
    assert [u.uid for u in api.units(team=0, alive=False)] == ["0:2", "0:1"]
