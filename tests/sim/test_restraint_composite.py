# -*- coding: utf-8 -*-
"""P0-1：复合属性（战报 race_type_ids 多值 → element 逗号串）的克制解析。

口径依据（trial-28-A 双向真机判定，2026-11-26）：attribute 取**首个成分**查表时与真机逐位相等；
取末成分 / 取各成分最大 / 各成分连乘三种口径全部偏离。见 engine._first_element_part 的 docstring。
"""
from aoqi_sim.engine import Engine, _first_element_part
from tests.sim.simbuild import make_input, make_unit


TABLE = {"coeffs": {"26": {"23": 1.5, "10023": 1.5, "10023,23": 9.9},
                    "10023,23": {"26": 9.9},
                    "23": {"26": 0.5, "10023": 0.5}},
         "weak": 0.8, "strong": 1.2}


def _engine(attacker_element, target_element, table=None):
    attacker = make_unit(0, 1, 0, pa=601, pd=100, hp=10 ** 9)
    target = make_unit(1, 2, 0, hp=10 ** 9)
    attacker["element"] = attacker_element
    target["element"] = target_element
    e = Engine(make_input([attacker, target], restraint=table or TABLE), {}, handlers={}, scene_handlers={})
    e.begin()
    return e


def test_first_element_part_unpacks_comma_string():
    assert _first_element_part("10023,23") == "10023"
    assert _first_element_part("10023, 23") == "10023"
    assert _first_element_part("26") == "26"
    assert _first_element_part(None) is None


def test_attacker_composite_uses_first_part():
    """攻方 element 是复合串时按首个成分查表（不落到「未收录」）。"""
    e = _engine("23,10023", "26")
    # 首成分 23 对 26 = 0.5；若按整串查表会命中 "23,10023" 这一行（不存在）⇒ 1.0
    assert e.restraint_coef(e.units["0:1"], e.units["1:2"]) == 0.5
    assert not any("未收录" in item["message"] for item in e.unsupported_list)


def test_target_composite_uses_first_part():
    """受击方 element 是复合串时按首个成分查表。"""
    e = _engine("23", "10023,23")
    # 23 → 首个成分 10023 = 0.5；若按整串查表会命中 "26"/"23" 行里的 "10023,23" 键 → 9.9（判别力）
    assert e.restraint_coef(e.units["0:1"], e.units["1:2"]) == 0.5
    assert not any("未收录" in item["message"] for item in e.unsupported_list)


def test_composite_still_falls_back_when_pair_missing():
    """首个成分也查不到时仍退回 1.0，且同一单位只记一次 unsupported。"""
    e = _engine("23", "10023,23", table={"coeffs": {}, "weak": 0.8, "strong": 1.2})
    judgment = {"critical": False, "block": False}
    for _ in range(2):
        assert e.strike("0:1", "1:2", 1, "测试", judgment=judgment) == 501
    assert len([i for i in e.unsupported_list if "未收录" in i["message"]]) == 1


def test_composite_does_not_change_unit_element():
    """查表只拆解析键，不改 unit.element 本体（幻元技/元素技另有语义）。"""
    e = _engine("23,10023", "26")
    e.restraint_coef(e.units["0:1"], e.units["1:2"])
    assert e.units["0:1"].element == "23,10023"
    assert e.units["1:2"].element == "26"
