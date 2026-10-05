"""免疫之力：合成战斗验证耗点、免疫时机与重放判定。"""
import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def setup_engine(points=1000, observer=None):
    lib = load_dir("plugins/entries")
    target = make_unit(1, 2, 0, hp=100000)
    assemble_unit(target, "拥有[免疫之力]", lib, ())
    e = Engine(make_input([make_unit(0, 1, 0), target]), lib, handlers={}, scene_handlers={},
               block_observer=observer)
    e.begin()
    assert e.statuses.has("1:2", "免疫之力")
    assert e.statuses.get("1:2", "免疫之力").duration is None
    e.add_counter("1:2", "格挡之力", points, "测试")
    e.add_status("0:1", Status("无视格挡", "测试"), "测试")   # 免疫之力只在攻击无法格挡时触发
    return e


def test_immune_power_preferred_over_block_without_ignore_block():
    # 精灵试用：白骑士（无[无视格挡]）打带[免疫之力]的玄皇，超杀与连击都是免疫而不是格挡
    e = setup_engine()
    e.remove_status("0:1", "无视格挡", "测试")
    assert e.strike("0:1", "1:2", 2.0, "测试") == 0             # 消耗 2.0 × 200 = 400 点换免疫
    assert e.counter("1:2", "格挡之力") == 600
    assert any(x.get("effect") == "免疫之力" for x in e.log)


def test_block_when_points_not_enough_for_immune_power():
    # 点数够格挡（倍率×100）但不够免疫（倍率×200）时照常格挡
    e = setup_engine()
    e.remove_status("0:1", "无视格挡", "测试")
    e.add_counter("1:2", "格挡之力", -700, "测试")                 # 剩 300 点：够格挡 200，不够免疫 400
    assert e.strike("0:1", "1:2", 2.0, "测试") == 500
    assert e.counter("1:2", "格挡之力") == 100
    assert not any(x.get("effect") == "免疫之力" for x in e.log)


def test_immune_power_precedes_block_and_expires_after_hit():
    e = setup_engine()
    seen = []
    # 在受击钩子入口记录本段免疫已生效。
    original_fire = e.fire
    def record(timing, **kwargs):
        if timing == "受击":
            s = e.statuses.get("1:2", "免疫")
            seen.append((s.source, dict(s.duration), s.tags))
        return original_fire(timing, **kwargs)
    e.fire = record
    assert e.strike("0:1", "1:2", 2.0, "测试") == 0
    assert e.counter("1:2", "格挡之力") == 600
    assert e.units["1:2"].hp == 100000
    assert seen == [("免疫之力", {"unit": "受击", "left": 1}, frozenset(["正面"]))]
    assert not e.statuses.has("1:2", "免疫")
    damage = [x for x in e.log if x["type"] == "伤害"][-1]
    assert damage["block"] is False
    assert any(x["type"] == "效果" and x.get("effect") == "免疫之力" for x in e.log)


def test_insufficient_immune_power_cannot_block_either():
    e = setup_engine(300)
    assert e.strike("0:1", "1:2", 2.0, "测试") == 1000         # 无视格挡：不格挡、不扣点
    assert e.counter("1:2", "格挡之力") == 300
    assert not e.statuses.has("1:2", "免疫")
    assert not any(x.get("effect") == "免疫之力" for x in e.log)


def test_final_power_disables_immune_power():
    e = setup_engine()
    e.add_status("0:1", Status("终湮灵力", "测试"), "测试")
    assert e.strike("0:1", "1:2", 2.0, "测试") == 1000
    assert e.counter("1:2", "格挡之力") == 1000
    assert not any(x.get("effect") == "免疫之力" for x in e.log)


@pytest.mark.parametrize("block, remaining", [(False, 600), (True, 600)])   # 免疫之力优先：不再扣格挡点
def test_injected_block_observer_receives_immune(block, remaining):
    calls = []
    e = setup_engine(observer=lambda *args: calls.append(args))
    assert e.strike("0:1", "1:2", 2.0, "测试", judgment={"critical": False, "block": block}) == 0
    assert calls[0][-1] is True
    assert calls[0][-2] is False
    assert calls[0][4] is block
    assert e.counter("1:2", "格挡之力") == remaining
    assert [x for x in e.log if x["type"] == "伤害"][-1]["block"] is block
    assert any(x.get("effect") == "免疫之力" for x in e.log)
