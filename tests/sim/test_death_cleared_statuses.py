"""阶段 0（2026-10-29）：持有者死亡时清除[连携储备]与[隐身]，其他状态保留。"""
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ALL_PLUGINS = load_dir("plugins")


def _engine(units):
    engine = Engine(make_input(units), dict(ALL_PLUGINS), handlers={}, scene_handlers={})
    engine.halt_on_end = False
    return engine


def test_death_clears_link_reserve_and_stealth_but_keeps_others():
    engine = _engine([make_unit(0, 1, 0), make_unit(1, 9, 0, hp=1000)])
    engine.begin()
    for name in ("连携储备", "隐身", "灵力枷锁"):
        engine.add_status("1:9", Status(name, "测试"), "测试")
    engine.units["1:9"].hp = 0
    engine._apply_damage(engine.units["0:1"], engine.units["1:9"], 0, "测试", {})
    assert not engine.units["1:9"].alive
    assert not engine.statuses.has("1:9", "连携储备")
    assert not engine.statuses.has("1:9", "隐身")
    assert engine.statuses.has("1:9", "灵力枷锁")      # 战报：死亡后显示保留 6/6


def test_alive_holder_keeps_link_reserve_and_stealth():
    engine = _engine([make_unit(0, 1, 0), make_unit(1, 9, 0, hp=1000)])
    engine.begin()
    for name in ("连携储备", "隐身"):
        engine.add_status("1:9", Status(name, "测试"), "测试")
    engine._apply_damage(engine.units["0:1"], engine.units["1:9"], 10, "测试", {})
    assert engine.units["1:9"].alive
    assert engine.statuses.has("1:9", "连携储备") and engine.statuses.has("1:9", "隐身")
