from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


TABLE = {"coeffs": {"21": {"22": 1.5}}, "weak": 0.8, "strong": 1.2}


def engine(restraint=None, rules=None, attacker_element="21", target_element="22", break_rate=0):
    attacker = make_unit(0, 1, 0, pa=601, pd=100, hp=10 ** 9)
    target = make_unit(1, 2, 0, hp=10 ** 9)
    attacker["element"] = attacker_element
    target["element"] = target_element
    attacker["panel"]["破击率"] = break_rate
    e = Engine(make_input([attacker, target], restraint=restraint, rules=rules or {}), {},
               handlers={}, scene_handlers={})
    e.begin()
    return e


def test_restraint_multiplies_base_damage_and_off_disables_it():
    enabled = engine(TABLE)
    enabled.units["0:1"].flat["伤害提升"] = 0.001
    # 伤害提升先把 501 × 1.001 向下取整为 501，再乘克制 1.5，结果为 751。
    assert enabled.strike("0:1", "1:2", 1, "测试", judgment={"critical": False, "block": False}) == 751
    assert any(event.get("type") == "伤害" and "属性克制 ×1.5" in event["notes"] for event in enabled.log)

    disabled = engine(TABLE, rules={"restraint": "off"})
    disabled.units["0:1"].flat["伤害提升"] = 0.001
    assert disabled.strike("0:1", "1:2", 1, "测试", judgment={"critical": False, "block": False}) == 501
    assert not disabled.unsupported_list


def test_missing_element_uses_one_and_reports_once_per_unit():
    e = engine(TABLE, target_element=None)
    judgment = {"critical": False, "block": False}
    assert e.strike("0:1", "1:2", 1, "测试", judgment=judgment) == 501
    assert e.strike("0:1", "1:2", 1, "测试", judgment=judgment) == 501
    assert len(e.unsupported_list) == 1
    assert "单位 1:2 没有属性（element）" in e.unsupported_list[0]["message"]


def test_missing_scene_table_uses_one_and_reports_once_per_attacker():
    e = engine(None)
    for _ in range(2):
        assert e.strike("0:1", "1:2", 1, "测试", judgment={"critical": False, "block": False}) == 501
    assert len(e.unsupported_list) == 1
    assert "没有属性克制表" in e.unsupported_list[0]["message"]


def test_missing_restraint_pair_uses_one_and_reports_once():
    e = engine({"coeffs": {}, "weak": 0.8, "strong": 1.2})
    for _ in range(2):
        assert e.strike("0:1", "1:2", 1, "测试", judgment={"critical": False, "block": False}) == 501
    assert len(e.unsupported_list) == 1


def test_break_rate_fixed_bonus_is_outside_restraint_multiplier():
    plain = engine({"coeffs": {"21": {"22": 1.0}}, "weak": 0.8, "strong": 1.2}, break_rate=0.5)
    restrained = engine(TABLE, break_rate=0.5)
    judgment = {"critical": False, "block": False}
    plain_value = plain.strike("0:1", "1:2", 1, "测试", judgment=judgment)
    restrained_value = restrained.strike("0:1", "1:2", 1, "测试", judgment=judgment)
    assert plain_value == 501 + 55000 and restrained_value == 751 + 55000   # 破击 0.5 × 100 × 1100 不乘克制
