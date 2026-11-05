import types

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI, load_handlers
from aoqi_sim.model import InputError
from tests.sim.simbuild import make_input, make_unit


def test_registry_has_pilots():
    reg = load_handlers()
    assert set(reg) == {6248, 6362, 6568, 6986, 7433, 7560}   # 6362：2026-11-05 t6 收魂 +2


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
    lei = make_unit(1, 9, 6, race_id=7433, handlers=["handler:7433"], hp=10 ** 7, tags=["龙尊"])
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), lei]), {})
    eng.begin()
    tails = []
    for n in (1, 2, 3, 4):
        eng.begin_round(n)
        tails.append(eng.queue.snapshot()[1])
        eng.end_round()
    # E 系列 10-21 之后：e9 实测[战神不息]每大回合 +1、点数不消耗（原文「前3个大回合」不成立），
    # 第 4 大回合的队列是 1（常规）+ 4（不息追加）。
    assert tails == [["1:9", "1:9"], ["1:9"] * 3, ["1:9"] * 4, ["1:9"] * 5]


def test_api_units_listing():
    eng = Engine(make_input([make_unit(0, 1, 4), make_unit(0, 2, 1), make_unit(1, 3, 0)]), {}, handlers={})
    api = HandlerAPI(eng, "0:1")
    assert [u.uid for u in api.units()] == ["0:2", "0:1", "1:3"]
    eng.units["0:2"].alive = False
    assert [u.uid for u in api.units(team=0)] == ["0:1"]
    assert [u.uid for u in api.units(team=0, alive=False)] == ["0:2", "0:1"]
