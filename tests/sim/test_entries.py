import os

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.model import InputError
from aoqi_sim.plugins import load_dir
from aoqi_sim.presets import load_presets
from aoqi_sim.handlers import load_scene_handlers
from tests.sim.simbuild import make_input, make_unit

ENTRIES = os.path.join(os.path.dirname(__file__), "..", "..", "plugins", "entries")


def test_entry_library_loads_with_prefixed_ids():
    lib = load_dir(ENTRIES)
    assert set(lib) >= {"词条:灵初被动", "词条:受伤降低", "词条:伤害提升", "词条:免疫", "词条:免疫气势降低",
                        "词条:竞技模式", "词条:生命补给", "词条:免伤"}
    assert all(lib[pid]["status"] == "文档确认" for pid in (
        "词条:灵初被动", "词条:受伤降低", "词条:伤害提升", "词条:免疫", "词条:免疫气势降低",
        "词条:竞技模式", "词条:生命补给", "词条:免伤"))
    assert lib["词条:伤害降低"]["status"] == "待验证"
    assert lib["词条:元素共鸣"]["status"] == "待验证"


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


def test_pvp_entry_only_adds_specialization_in_pvp_scene():
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    lib = load_dir(os.path.join(root, "plugins"))
    scene_handlers = load_scene_handlers()
    presets = load_presets(os.path.join(root, "presets"))
    cases = ((presets["排位赛"]["scene"], True),
             (presets["光殒终章-路因加德"]["scene"], False))
    for scene, expected in cases:
        mine = make_unit(0, 1, 0)
        out = assemble_unit(mine, "拥有[竞技模式]", set(lib), ())
        assert out["entries"] == []
        inp = make_input([mine, make_unit(1, 2, 0)])
        inp["scene"].update(scene)
        engine = Engine(inp, lib, handlers={}, scene_handlers=scene_handlers)
        engine.begin()
        assert engine.statuses.has("0:1", "竞技专精") is expected


def test_life_supply_heals_at_the_next_big_round():
    lib = load_dir(ENTRIES)
    mine = make_unit(0, 1, 0)
    out = assemble_unit(mine, "拥有生命值和生命值上限提升200%，[生命补给·50%]", set(lib), ())
    assert out["entries"] == []
    engine = Engine(make_input([mine, make_unit(1, 2, 0)]), lib, handlers={}, scene_handlers={})
    engine.begin()
    engine.units["0:1"].hp = 500
    engine.begin_round(1)
    assert engine.units["0:1"].hp == 500
    engine.begin_round(2)
    assert engine.units["0:1"].hp == 1000


def test_immune_damage_entry_uses_one_hit_immunity():
    lib = load_dir(ENTRIES)
    target = make_unit(1, 2, 0)
    out = assemble_unit(target, "拥有1次[免伤]", set(lib), ())
    assert out["entries"] == []
    engine = Engine(make_input([make_unit(0, 1, 0), target]), lib, handlers={}, scene_handlers={})
    engine.begin()
    assert engine.strike("0:1", "1:2", 1.0, "测试") == 0
    assert engine.strike("0:1", "1:2", 1.0, "测试") == 500


def test_owned_block_power_increments_engine_counter_at_battle_start():
    lib = load_dir(ENTRIES)
    mine = make_unit(0, 1, 0)
    out = assemble_unit(mine, "拥有[免疫之力]与400点[格挡之力]", set(lib), ())
    assert out["entries"] == []
    engine = Engine(make_input([mine, make_unit(1, 2, 0)]), lib, handlers={}, scene_handlers={})
    engine.begin()
    assert engine.counter("0:1", "格挡之力") == 400
