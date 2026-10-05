"""状态修正、全伤提升、强化/抵抗之力、内联插件与新条件（合成数据）。"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.model import InputError
from aoqi_sim.mods import status_mods
from aoqi_sim.plugins import load_plugin
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def engine(*units, plugins=None):
    return Engine(make_input(list(units)), plugins or {}, handlers={}, scene_handlers={})


def test_status_mods_sum_and_cap():
    mods = status_mods([Status("受伤降低", "a", params={"value": 0.3}, stacks=3, max_stacks=None),
                        Status("伤害降低", "a", params={"value": 0.2}),
                        Status("受伤提升", "b", params={"value": 0.2}),
                        Status("元素活化", "c"), Status("其他", "d", params={"value": 9})])
    assert mods["受伤减少"] == pytest.approx(0.6 + 0.1)
    assert mods["受伤提升"] == pytest.approx(0.2)
    assert mods["伤害降低"] == pytest.approx(0.2)
    assert mods["伤害提升"] == pytest.approx(0.1)


def test_unit_mod_follows_status_lifetime():
    e = engine(make_unit(0, 1, 0), make_unit(1, 2, 0))
    u = e.units["0:1"]
    e.add_status(u.uid, Status("伤害提升", "测试", params={"value": 0.5}, duration={"unit": "出手", "left": 1}), "测试")
    assert u.mod("伤害提升") == pytest.approx(0.5)
    e._tick(u.uid, "出手")
    assert u.mod("伤害提升") == 0


def test_status_mod_changes_damage():
    a, t = make_unit(0, 1, 0), make_unit(1, 2, 0)
    plain = engine(a, t)
    base = plain.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": False, "block": False})
    e = engine(a, t)
    e.add_status("1:2", Status("受伤降低", "测试", params={"value": 0.3}), "测试")
    reduced = e.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": False, "block": False})
    assert reduced < base


def test_hit_components_export_taken_up_separately_from_taken_down():
    e = engine(make_unit(0, 1, 0), make_unit(1, 2, 0))
    e.begin()
    e.add_status("0:1", Status("伤害降低", "试用", params={"value": 0.3}), "试用")
    e.add_status("1:2", Status("受伤提升", "试用", params={"value": 0.8}), "试用")

    e.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": False, "block": False})
    event = [item for item in e.log if item.get("type") == "伤害"][-1]

    assert event["components"]["taken_up"] == pytest.approx(0.8)
    assert event["components"]["taken_down"] == 0
    assert event["components"]["damage_down"] == pytest.approx(0.3)


def test_whole_damage_up_adds_multiplier_times_value():
    a, t = make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 9)
    plain = engine(a, t).strike("0:1", "1:2", 2.0, "测试", judgment={"critical": False, "block": False})
    e = engine(a, t)
    e.add_status("0:1", Status("全伤提升", "测试", params={"value": 3000}), "测试")
    assert e.strike("0:1", "1:2", 2.0, "测试", judgment={"critical": False, "block": False}) == plain + 600000   # 200 × 3000


def _status_plugin(cost_kind, value):
    return load_plugin({"id": "p", "name": "p", "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身", "do": [
            {"effect": "加状态", "name": "伤害提升", "params": {"value": 0.2},
             "cost": {"kind": cost_kind, "value": value}}]}]})


@pytest.mark.parametrize("kind,pool,value,expect_status,left", [
    ("强化之力", 150, 100, True, 50), ("强化之力", 50, 100, False, 50),
    ("抵抗之力", 150, 100, False, 50), ("抵抗之力", 50, 100, True, 50)])
def test_power_cost(kind, pool, value, expect_status, left):
    u = make_unit(0, 1, 0, plugins=["p"])
    u["panel"][kind] = pool
    e = engine(u, make_unit(1, 2, 0), plugins={"p": _status_plugin(kind, value)})
    e.begin()
    assert e.statuses.has("0:1", "伤害提升") is expect_status
    assert e.powers[("0:1", kind)] == left


def test_powers_refill_each_round():
    u = make_unit(0, 1, 0)
    u["panel"]["抵抗之力"] = 300
    e = engine(u, make_unit(1, 2, 0))
    e.begin()
    assert e.pay_power("0:1", "抵抗之力", 200, "测试") is True
    assert e.pay_power("0:1", "抵抗之力", 200, "测试") is False
    e.begin_round(2)
    assert e.powers[("0:1", "抵抗之力")] == 300


INLINE = {"id": "子句:1:normal:1", "name": "子句", "status": "待验证", "triggers": [
    {"when": "大回合开始", "if": {"round.lte": 2}, "target": "自身", "do": [{"effect": "改气势", "value": 10}]},
    {"when": "出手后", "if": {"actor.is_owner": True, "skill.kind": "ultimate"}, "target": "自身",
     "do": [{"effect": "改计数", "name": "超杀后", "value": 1}]}]}


def test_inline_plugin_and_new_conditions():
    u = make_unit(0, 1, 0, plugins=[{"id": INLINE["id"], "plugin": INLINE}])
    e = engine(u, make_unit(1, 2, 0, hp=10 ** 9))
    e.begin()
    for n in (1, 2, 3):
        before = e.units["0:1"].vigour
        e.begin_round(n)
        assert e.units["0:1"].vigour - before == (10 if n <= 2 else 0)
    e.execute(e.units["0:1"], "normal", u["skills"]["normal"])
    assert e.counter("0:1", "超杀后") == 0
    e.execute(e.units["0:1"], "ultimate", u["skills"]["ultimate"])
    assert e.counter("0:1", "超杀后") == 1


def test_inline_plugin_id_mismatch_and_bad_plugin():
    bad = dict(INLINE, id="别的")
    with pytest.raises(InputError):
        engine(make_unit(0, 1, 0, plugins=[{"id": INLINE["id"], "plugin": bad}]), make_unit(1, 2, 0))
    broken = dict(INLINE, triggers=[{"when": "不存在", "do": []}])
    with pytest.raises(InputError):
        engine(make_unit(0, 1, 0, plugins=[{"id": INLINE["id"], "plugin": broken}]), make_unit(1, 2, 0))


SHIELD = {"id": "子句:9:legend:1", "name": "子句", "status": "待验证", "triggers": [
    {"when": "开战", "target": "自身", "do": [{"effect": "加灵盾", "base_hp_rate": 0.6},
                                         {"effect": "加状态", "name": "免疫", "tags": ["正面"]}]}]}


def test_start_snapshot_not_reapplied_but_status_kept():
    u = make_unit(0, 1, 0, plugins=[{"id": SHIELD["id"], "plugin": SHIELD}],
                  initial={"max_hp": 5000, "hp": 5000, "vigour": 130, "shield": 600})
    e = engine(u, make_unit(1, 2, 0))
    e.begin()
    assert e.units["0:1"].shield == 600            # 快照已含开战灵盾
    assert e.statuses.has("0:1", "免疫")
    e.add_shield("0:1", 100, "测试")                # 开战之后照常叠加
    assert e.units["0:1"].shield == 700


def test_unknown_base_hp_is_unsupported_and_manual_base_hp_used():
    u = make_unit(0, 1, 0, plugins=[{"id": SHIELD["id"], "plugin": SHIELD}])
    u["panel"].pop("生命")
    u["initial"] = None
    u["panel"]["生命"] = None
    e = engine(dict(u, initial={"max_hp": 9000, "hp": 9000, "vigour": 50}), make_unit(1, 2, 0))
    assert e.known_base_hp("0:1") is None
    e._in_start = False
    from aoqi_sim.effects import apply_effect
    apply_effect(e, {"effect": "加灵盾", "base_hp_rate": 0.6}, ["0:1"], {"params": {}}, "测试")
    assert e.units["0:1"].shield == 0 and e.unsupported_list
    e2 = engine(dict(u, base_hp=1000, initial={"max_hp": 9000, "hp": 9000, "vigour": 50}), make_unit(1, 2, 0))
    apply_effect(e2, {"effect": "加灵盾", "base_hp_rate": 0.6}, ["0:1"], {"params": {}}, "测试")
    assert e2.units["0:1"].shield == 600


def test_fixed_damage_up_uses_percent_multiplier_and_ignores_block():
    """对照战报：[固伤提升·5000] 在 200% 技能的格挡受击上正好多出 1,000,000（倍率按百分数，格挡不减半）。"""
    a, t = make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 9)
    blocked = {"critical": False, "block": True}
    plain = engine(a, t).strike("0:1", "1:2", 2.0, "测试", judgment=blocked)
    e = engine(a, t)
    e.add_status("0:1", Status("固伤提升", "测试", params={"value": 5000}), "测试")
    assert e.strike("0:1", "1:2", 2.0, "测试", judgment=blocked) == plain + 1000000
