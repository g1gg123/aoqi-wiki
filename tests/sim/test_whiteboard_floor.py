"""白板精英保底伤害（旧口径 whiteboard_floor=on）：合成输入覆盖 floor(5%×(攻击+3600))+1。

2026-10-28 起默认口径改为 additive（见 test_whiteboard_additive.py），本文件的用例显式指定 on。

规格 docs/research/2026-10-16-白板保底伤害实现规格.md；证据与验证状态见 RULE_STATUS「白板保底伤害」。
"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.model import InputError
from aoqi_sim.rules import merge_rules
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

WHITEBOARD = 166645          # [灵初]御界次元·龙尊（白板精英），图鉴 job 32 → 魔法


def build(pa=100000, ma=100000, rules=None, target=None, attacker=None):
    """白板精英（默认双攻 10 万）打一只普通单位，返回已开战的引擎。"""
    if attacker is None:
        attacker = make_unit(0, 1, 0, hp=10000000, pa=pa, ma=ma, pd=0, md=0,
                             race_id=WHITEBOARD, job="32")
    if target is None:
        target = make_unit(1, 2, 0, hp=100000000, pa=100, ma=50, pd=100, md=100)
    merged = {"whiteboard_floor": "on"}       # dz-zy（2026-10-28）之后默认是 additive，这里测旧口径
    merged.update(rules or {})
    result = Engine(make_input([attacker, target], max_rounds=1, rules=merged), {})
    result.begin()
    return result


def strike(result, multiplier=1.0, judgment=None):
    """打一段（默认不暴击不格挡），返回（预测值, 伤害事件）。"""
    value = result.strike("0:1", "1:2", multiplier, "测试",
                          judgment=judgment if judgment is not None else
                          {"critical": False, "block": False})
    events = [item for item in result.log if item["type"] == "伤害"]
    assert events, "没有产生伤害事件"
    return value, events[-1]


@pytest.mark.parametrize("attack, expected", [(100000, 5181), (200000, 10181), (150000, 7681)])
def test_floor_values(attack, expected):
    """双攻相等也能算出保底值（旧行为是整段记「不支持」）。"""
    result = build(pa=attack, ma=attack)
    value, event = strike(result)

    assert value == expected
    assert event["predicted"] == expected
    assert event["components"]["whiteboard_floor"] is True
    assert event["components"]["whiteboard_attack"] == attack
    assert result.unsupported_list == []


def test_job_gives_kind_and_magic_attack_is_used():
    """双攻相等时按图鉴职业十位判类型（白板 job "32" → 魔），取超魔攻。"""
    result = build(pa=100000, ma=100000)
    _value, event = strike(result)

    assert event["kind"] == "魔"


def test_attack_kind_override_selects_that_attack():
    """单位指定 attack_kind 时用对应的超攻：指定物 → 超物攻 20 万 → 10181。"""
    attacker = make_unit(0, 1, 0, hp=10000000, pa=200000, ma=100000, pd=0, md=0,
                         race_id=WHITEBOARD, job="32", attack_kind="物")
    result = build(attacker=attacker)
    value, event = strike(result)

    assert event["kind"] == "物"
    assert value == 10181


def test_critical_and_block_do_not_change_value():
    """暴击、格挡的判定照常记录，但保底值不变。"""
    base, _event = strike(build())
    value, event = strike(build(), judgment={"critical": True, "block": True})

    assert value == base == 5181
    assert event["critical"] is True and event["block"] is True


def test_target_defense_and_taken_down_do_not_change_value():
    """目标高防御（300 万）与[受伤降低]都不改保底值。"""
    high_defense = make_unit(1, 2, 0, hp=100000000, pa=100, ma=50, pd=3000000, md=3000000)
    value, _event = strike(build(target=high_defense))
    assert value == 5181

    result = build()
    result.add_bonus("1:2", "受伤减少", 0.6, "flat", "测试")
    value, _event = strike(result)
    assert value == 5181


def test_target_immune_and_nullified_zero():
    """[免疫]与[免伤]仍令伤害为 0（白板分支不绕过它们）。"""
    result = build()
    result.add_status("1:2", Status("免疫", "测试", tags=("正面",),
                                    duration={"unit": "受击", "left": 1}), "测试")
    value, event = strike(result)
    assert value == 0 and event["value"] == 0

    result = build()
    result.add_status("1:2", Status("免伤", "测试"), "测试")
    value, event = strike(result)
    assert value == 0 and event["nullified"] is True


def test_target_without_defense_panel_still_gets_floor():
    """受击方没有防御面板（非灵初精灵）时保底值照常算出：与目标防御无关。"""
    target = make_unit(1, 2, 0, hp=100000000, pa=100, ma=50, pd=100, md=100)
    target["panel"] = {"生命": target["panel"]["生命"], "速度": 100}
    value, event = strike(build(target=target))

    assert value == 5181
    assert event["components"]["whiteboard_floor"] is True


def test_multiplier_scale_rule():
    """whiteboard_floor_multiplier="scale"：floor(5180 × 2) + 1 = 10361。"""
    result = build(rules={"whiteboard_floor_multiplier": "scale"})
    value, event = strike(result, multiplier=2.0)

    assert value == 10361
    assert any("缩放" in note for note in event["notes"])


def test_rule_off_restores_old_behavior():
    """whiteboard_floor="off"：回到旧行为（双攻相等算不出类型），不产生伤害事件。"""
    result = build(rules={"whiteboard_floor": "off"})
    value = result.strike("0:1", "1:2", 1.0, "测试",
                          judgment={"critical": False, "block": False})

    assert value is None
    assert [item for item in result.log if item["type"] == "伤害"] == []
    assert any("物攻与魔攻相等" in item["message"] for item in result.unsupported_list)


def test_normal_unit_damage_unchanged():
    """非白板单位的伤害与改动前一致（同 tests/sim/test_final_down.py 的标准样例 550）。"""
    attacker = make_unit(0, 1, 0, hp=10000, pa=600, ma=100, pd=100, md=100)
    target = make_unit(1, 2, 0, hp=10000000, pa=100, ma=50, pd=50, md=50)
    result = Engine(make_input([attacker, target], max_rounds=1, rules={"whiteboard_floor": "on"}), {})
    result.begin()
    value, event = strike(result)

    assert value == 550
    assert event["components"]["whiteboard_floor"] is False
    assert event["components"]["whiteboard_attack"] is None


def test_components_flag_on_both_kinds_of_attacker():
    """伤害事件的 components["whiteboard_floor"]：白板 True、非白板 False。"""
    _value, whiteboard_event = strike(build())
    attacker = make_unit(0, 1, 0, hp=10000, pa=600, ma=100, pd=100, md=100)
    target = make_unit(1, 2, 0, hp=10000000, pa=100, ma=50, pd=50, md=50)
    result = Engine(make_input([attacker, target], max_rounds=1, rules={"whiteboard_floor": "on"}), {})
    result.begin()
    _value, normal_event = strike(result)

    assert whiteboard_event["components"]["whiteboard_floor"] is True
    assert normal_event["components"]["whiteboard_floor"] is False


def test_invalid_rule_values_rejected():
    """两项规则登记了合法取值，非法值按现有方式报 InputError。"""
    with pytest.raises(InputError):
        merge_rules({"whiteboard_floor": "yes"})
    with pytest.raises(InputError):
        merge_rules({"whiteboard_floor_multiplier": "mul"})
    assert merge_rules({})["whiteboard_floor"] == "additive"   # dz-zy（2026-10-28）之后的默认口径
    assert merge_rules({})["whiteboard_floor_multiplier"] == "ignore"
