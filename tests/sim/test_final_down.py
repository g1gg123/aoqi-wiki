"""最终减伤积木：合成数据覆盖整段伤害最后相乘。"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def engine(rules=None, target_plugins=None):
    attacker = make_unit(0, 1, 0, hp=10000, pa=600, ma=100, pd=100, md=100)
    target = make_unit(1, 2, 0, hp=10000000, pa=100, ma=50, pd=50, md=50)
    target["plugins"] = list(target_plugins or [])
    battle_input = make_input([attacker, target], max_rounds=1, rules=rules or {})
    plugins = load_dir("plugins/stargods") if target_plugins else {}
    result = Engine(battle_input, plugins)
    result.begin()
    return result


def strike(result, multiplier=1.0):
    value = result.strike("0:1", "1:2", multiplier, "测试",
                          judgment={"critical": False, "block": False})
    event = [item for item in result.log if item["type"] == "伤害"][-1]
    return value, event


def test_final_down_scales_core_and_break_extra_before_final_floor():
    result = engine()
    result.units["0:1"].panel["破击率"] = 0.04
    result.add_final_down("1:2", 0.18, "测试")

    value, event = strike(result)

    # 核心 550 + 破击加伤 4400（单精度 0.04 × 1100 向上取整 44，× 100）= 4950；× 0.82 = 4059。
    assert value == 4059
    assert event["components"]["break_extra"] == 4400
    assert event["components"]["final_down"] == [0.18]
    assert event["components"]["final_factor"] == pytest.approx(0.82)


def test_staged_final_down_subtracts_the_floored_reduction_amount():
    result = engine(rules={"restraint": "mul"})
    attacker, target = result.units["0:1"], result.units["1:2"]
    attacker.panel["超物攻"] = 616618
    attacker.panel["破击率"] = 1.02
    attacker.element, target.element = "21", "22"
    result.input["scene"]["restraint"] = {
        "coeffs": {"21": {"22": 1.5}}, "weak": 0.8, "strong": 1.2,
    }
    result.add_bonus("0:1", "伤害提升", 0.05, "flat", "测试", zone="元魂")
    result.add_bonus("1:2", "受伤减少", 0.05, "flat", "测试", zone="元魂")
    result.add_final_down("1:2", 0.18, "测试")

    value = result.strike("0:1", "1:2", 1.0, "测试",
                          judgment={"critical": False, "block": True})
    event = [item for item in result.log if item["type"] == "伤害"][-1]

    # 核心逐区取整为 461269；加破击 112200 后，573469 − floor(573469 × 0.18) = 470245。
    assert value == 470245
    assert event["components"]["break_extra"] == 112200
    assert event["components"]["final_factor"] == pytest.approx(0.82)


def test_final_down_scales_instant_kill_addition():
    result = engine()
    result.add_status("0:1", Status("瞬杀", "测试", params={"value": 3999999}), "测试")
    result.add_final_down("1:2", 0.18, "测试")

    value, event = strike(result)

    # t − floor(t × 0.18)：4000549 − floor(720098.82) = 3280451。
    assert value == 3280451
    assert event["components"]["instant_up"] == 3999999
    assert event["components"]["final_factor"] == pytest.approx(0.82)


def test_final_down_sources_multiply_together():
    result = engine()
    result.add_final_down("1:2", 0.18, "来源一")
    result.add_final_down("1:2", 0.10, "来源二")

    value, event = strike(result)

    # r = 1 − 0.82 × 0.90 = 0.262：550 − floor(144.1) = 406。
    assert value == 406
    assert event["components"]["final_down"] == [0.18, 0.10]
    assert event["components"]["final_factor"] == pytest.approx(0.738)


def test_final_down_rule_off_preserves_unscaled_damage():
    result = engine(rules={"final_down": "off"})
    result.add_final_down("1:2", 0.18, "测试")

    value, event = strike(result)

    assert value == 550
    assert event["components"]["final_down"] == [0.18]
    assert event["components"]["final_factor"] == 1.0


def test_final_down_applies_without_injected_judgment():
    result = engine()
    result.add_final_down("1:2", 0.18, "测试")

    value = result.strike("0:1", "1:2", 1.0, "测试")

    assert value == 451
    event = [item for item in result.log if item["type"] == "伤害"][-1]
    assert event["components"]["final_factor"] == pytest.approx(0.82)


def test_holy_guard_plugin_uses_final_down_instead_of_taken_down():
    result = engine(target_plugins=["星神:神圣守护"])

    target = result.units["1:2"]
    assert [value for value, _ in target.final_down] == [0.18]
    assert target.mod("受伤减少") == 0
    assert any(event.get("effect") == "最终减伤" and event.get("unit") == "1:2"
               and event.get("value") == 0.18 and event.get("source") == "插件 星神:神圣守护"
               for event in result.log)
