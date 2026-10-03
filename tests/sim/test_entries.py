import os

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.model import InputError
from aoqi_sim.plugins import load_dir
from tests.sim.simbuild import make_input, make_unit

ENTRIES = os.path.join(os.path.dirname(__file__), "..", "..", "plugins", "entries")


def test_entry_library_loads_with_prefixed_ids():
    lib = load_dir(ENTRIES)
    assert set(lib) >= {"词条:灵初被动", "词条:受伤降低", "词条:伤害提升", "词条:免疫", "词条:免疫气势降低"}
    assert all(p["status"] == "文档确认" for p in lib.values())


def test_damage_taken_down_param():
    lib = load_dir(ENTRIES)
    foe = make_unit(1, 2, 0, plugins=[{"id": "词条:受伤降低", "params": {"value": 0.3}}])
    eng = Engine(make_input([make_unit(0, 1, 0), foe]), lib)
    eng.begin()
    assert eng.strike("0:1", "1:2", 1.0, "t") == pytest.approx(0.7 * 500)


def test_missing_required_param():
    lib = load_dir(ENTRIES)
    foe = make_unit(1, 2, 0, plugins=["词条:受伤降低"])
    with pytest.raises(InputError, match="缺少参数 value"):
        Engine(make_input([make_unit(0, 1, 0), foe]), lib)


def test_lingchu_passive_status():
    lib = load_dir(ENTRIES)
    me = make_unit(0, 1, 0, plugins=["词条:灵初被动", "词条:免疫气势降低"])
    eng = Engine(make_input([me, make_unit(1, 2, 0)]), lib)
    eng.begin()
    assert eng.statuses.has("0:1", "灵初被动") and eng.statuses.has("0:1", "免疫气势降低")


def test_immune_entry_with_hits():
    lib = load_dir(ENTRIES)
    foe = make_unit(1, 2, 0, plugins=[{"id": "词条:免疫", "params": {"hits": 1}}])
    eng = Engine(make_input([make_unit(0, 1, 0), foe]), lib)
    eng.begin()
    assert eng.strike("0:1", "1:2", 1.0, "t") == 0
    assert eng.strike("0:1", "1:2", 1.0, "t") == 500


def test_solid_defense_entry_reduces_damage():
    lib = load_dir(ENTRIES)
    a, t = make_unit(0, 1, 0, pa=10 ** 7), make_unit(1, 2, 0, hp=10 ** 9)
    plain = Engine(make_input([a, t]), lib, handlers={}, scene_handlers={})
    plain.begin()
    base = plain.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": False, "block": False})
    t2 = make_unit(1, 2, 0, hp=10 ** 9, plugins=[{"id": "词条:坚固防御", "params": {"value": 2000000}}])
    e = Engine(make_input([a, t2]), lib, handlers={}, scene_handlers={})
    e.begin()
    assert e.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": False, "block": False}) == base - 2000000
