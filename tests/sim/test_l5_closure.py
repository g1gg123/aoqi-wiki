"""L5 16 场真机实证落地的防回归锁（2026-11-21）。"""

import math

from aoqi_sim import clauses
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def duel(units, rules=None, plugins=None):
    engine = Engine(make_input(units, rules=rules or {}), plugins or {})
    engine.begin()
    return engine


def grant_revive(eng, uid, rate, source, giver):
    st = Status(name="死亡复生", source=source, charges=1, params={"hp_rate": rate})
    eng.add_status(uid, st, source)
    eng.statuses.get_all(uid, "死亡复生")[-1].giver = giver
    return st


# ---------------------------------------------------------------- 1. 死亡复生 Q1/Q2/Q3 + 给予者基数


def test_revive_multi_order_earliest_fifo():
    """L5-01a/b/c（A）：多份不同额度[死亡复生]严格按 earliest（FIFO）消耗。

    实证 `l5-01a`（`44548933149`/`44548953983`）五死序列
    `[1,905,895, 3,638,189, 3,638,189, 1,905,895, 3,811,791]`；
    `l5-01b`（`44548979679`/`44549046674`）反向 `[3,842,847, 2,022,210]`，
    同时证伪 `highest` 与 `latest`。
    """
    # 正向 5 份：[0.5×self, 1.0×giver, 1.0×giver, 0.5×self, 1.0×self]
    eng = duel([
        make_unit(0, 1, 4, hp=3811791),
        make_unit(1, 2, 0, hp=3638189),
    ])
    grant_revive(eng, "0:1", 0.5, "开战", "0:1")
    grant_revive(eng, "0:1", 1.0, "7434-1", "1:2")
    grant_revive(eng, "0:1", 1.0, "7434-2", "1:2")
    grant_revive(eng, "0:1", 0.5, "超杀", "0:1")
    grant_revive(eng, "0:1", 1.0, "击杀", "0:1")

    seq = []
    for _ in range(5):
        eng.destroy("1:2", "0:1", 20_000_000, "致命")
        seq.append(eng.units["0:1"].hp)
    assert seq == [1905895, 3638189, 3638189, 1905895, 3811791]

    # 反向 2 份：[1.0×self, 0.5×giver]
    eng_rev = duel([
        make_unit(0, 1, 1, hp=3842847),
        make_unit(0, 2, 0, hp=4044420),
        make_unit(1, 3, 1, hp=3584381),
    ])
    grant_revive(eng_rev, "0:1", 1.0, "自身", "0:1")
    grant_revive(eng_rev, "0:1", 0.5, "7397", "0:2")

    eng_rev.destroy("1:3", "0:1", 10_000_000, "首死")
    assert eng_rev.units["0:1"].hp == 3842847
    eng_rev.destroy("1:3", "0:1", 10_000_000, "次死")
    assert eng_rev.units["0:1"].hp == 2022210


def test_revive_uses_giver_base_hp():
    """L5-01b R-08（A）：他授[死亡复生]按给予者基础面板生命计算，不吃局内 max_hp 提升。"""
    eng = duel([
        make_unit(0, 1, 1, hp=3842847),
        make_unit(0, 2, 0, hp=4044420),
        make_unit(1, 3, 1, hp=3584381),
    ])
    # 模拟 7397 局内 max_hp 抬升（不改变基础面板 4,044,420）
    eng.units["0:2"].max_hp = 5118026
    eng.units["0:2"].hp = 5118026
    grant_revive(eng, "0:1", 0.5, "7397", "0:2")

    eng.destroy("1:3", "0:1", 10_000_000, "致命")
    assert eng.units["0:1"].hp == math.floor(4044420 * 0.5) == 2022210


def test_revive_preserves_statuses_and_vigour():
    """L5-01a/b Q2/Q3（A）：复生不清除原有状态（隐身/连携储备）且保持气势不变。"""
    eng = duel([
        make_unit(0, 1, 4, hp=3811791),
        make_unit(1, 2, 1, hp=3584381),
    ])
    eng.units["0:1"].vigour = 120
    grant_revive(eng, "0:1", 0.5, "开战", "0:1")
    eng.add_status("0:1", Status(name="隐身", source="开战"), "开战")
    eng.add_status("0:1", Status(name="连携储备", source="7397"), "7397")

    eng.destroy("1:2", "0:1", 13_813_360, "致命")
    u = eng.units["0:1"]
    assert u.alive is True
    assert u.hp == 1905895
    assert u.vigour == 120
    assert eng.statuses.has("0:1", "隐身")
    assert eng.statuses.has("0:1", "连携储备")


# ---------------------------------------------------------------- 2. 疗愈衰减 Q2（满血消耗）与 H-04（扣零清空）


def test_heal_decay_consumed_at_full_hp():
    """L5-03 Q2（A）：满血状态下触发回血仍消耗[疗愈衰减]，且满血不触发`回血后`钩子。

    实证 `l5-03`（`44549346746`/`44549403465`）：R1 满血自愈消耗第 1 份 75%（3,000,289），
    R2 仅扣第 2 份精准恢复 `+1,216,070 = 4,216,359 - 3,000,289`。
    """
    hook_fired = []
    probe = load_plugin({
        "id": "probe:after-heal",
        "name": "回血后探针",
        "status": "待验证",
        "triggers": [{
            "when": "回血后",
            "if": {"target.is_owner": True},
            "target": "自身",
            "do": [{"effect": "加状态", "name": "回血后已触发"}],
        }],
    })
    eng = duel([
        make_unit(0, 1, 4, hp=10590896, plugins=["probe:after-heal"]),
        make_unit(1, 2, 4, hp=4000386),
    ], plugins={"probe:after-heal": probe})

    # R1 开战挂第 1 份 75%（3,000,289）
    eng.add_status("0:1", Status(name="疗愈衰减", source="6692-1", params={"amount": 3000289}), "6692-1")
    # 满血自愈：仍消耗第 1 份衰减，且不触发回血后
    eng.heal("0:1", 4216359, "R1满血自愈")
    assert not eng.statuses.has("0:1", "疗愈衰减")
    assert not eng.statuses.has("0:1", "回血后已触发")

    # 受伤并挂第 2 份 75%（3,000,289）
    eng.units["0:1"].hp = 7525711
    eng.add_status("0:1", Status(name="疗愈衰减", source="6692-2", params={"amount": 3000289}), "6692-2")
    eng.heal("0:1", 4216359, "R2自愈")
    assert eng.units["0:1"].hp == 7525711 + 1216070 == 8741781
    assert eng.statuses.has("0:1", "回血后已触发")
    assert not hook_fired


def test_heal_decay_clears_all_stacks_when_clamped_to_zero():
    """L5-02b H-04（A）：多份[疗愈衰减]之和大于回血量时归零并一次性清空全部份数，不触发`回血后`。"""
    probe = load_plugin({
        "id": "probe:after-heal-zero",
        "name": "回血后探针",
        "status": "待验证",
        "triggers": [{
            "when": "回血后",
            "if": {"target.is_owner": True},
            "target": "自身",
            "do": [{"effect": "加状态", "name": "回血后已触发"}],
        }],
    })
    eng = duel([
        make_unit(0, 1, 2, hp=10590896, plugins=["probe:after-heal-zero"]),
        make_unit(1, 2, 2, hp=3749840),
    ], plugins={"probe:after-heal-zero": probe})
    eng.units["0:1"].hp = 10003937
    # 两份 60%（2 × 2,249,904 = 4,499,808 > 4,216,359）
    eng.add_status("0:1", Status(name="疗愈衰减", source="7268-1", params={"amount": 2249904}), "7268-1")
    eng.add_status("0:1", Status(name="疗愈衰减", source="7268-2", params={"amount": 2249904}), "7268-2")

    eng.heal("0:1", 4216359, "R2自愈")
    assert eng.units["0:1"].hp == 10003937
    assert not eng.statuses.has("0:1", "疗愈衰减")
    assert not eng.statuses.has("0:1", "回血后已触发")

    # R3 二次自愈满额补满
    eng.heal("0:1", 4216359, "R3自愈")
    assert eng.units["0:1"].hp == 10590896
    assert eng.statuses.has("0:1", "回血后已触发")


def test_heal_decay_different_rates_sum_together():
    """L5-b2v2 Q1（A）：不同额度的多份[疗愈衰减]严格相加（证伪取最高/取最早/取最晚）。

    实证 `44550756598`/`44550774836`（先 45% 后 100%）与
    `44550799563`/`44550818298`（先 100% 后 45%）4/4 场 R2 `buf:200209` 严格 `ab_hps=-1_0_1`。
    """
    for order in (("7390", 1704006, "7255", 3618641), ("7255", 3618641, "7390", 1704006)):
        eng = duel([
            make_unit(0, 1, 4, hp=5288791),
            make_unit(1, 2, 1, hp=3786681),
            make_unit(1, 3, 4, hp=3618641),
        ])
        eng.units["0:1"].hp = 2436085
        eng.add_status("0:1", Status(name="疗愈衰减", source=order[0], params={"amount": order[1]}), order[0])
        eng.add_status("0:1", Status(name="疗愈衰减", source=order[2], params={"amount": order[3]}), order[2])
        eng.add_status("0:1", Status(name="生命补给", source="207096", params={"value": 4000000}), "207096")
        eng.begin_round(2)
        assert eng.units["0:1"].hp == 2436085
        assert not eng.statuses.has("0:1", "疗愈衰减")
        assert not eng.statuses.has("0:1", "生命补给")


# ---------------------------------------------------------------- 3. 生命补给（定值 400 万 + 百分比面板基数）


def test_life_supply_fixed_value_before_hook_and_after_decay():
    """L5-04 S-03/S-07/S-08/S-15（A）：定值[生命补给·4000000]在下一大回合开始钩子前结算并先扣衰减再封顶。

    实证 `l5-04`（`44549464475`/`44549541600`）：`4,000,000 - 3,618,641 = 381,359`（0 点误差）。
    """
    eng = duel([
        make_unit(0, 1, 4, hp=5288791),
        make_unit(1, 2, 4, hp=3618641),
    ])
    eng.units["0:1"].hp = 1905138
    eng.add_status("0:1", Status(name="疗愈衰减", source="7255", params={"amount": 3618641}), "7255")
    eng.add_status("0:1", Status(name="生命补给", source="207096", params={"value": 4000000}), "207096")

    eng.begin_round(2)
    assert eng.units["0:1"].hp == 1905138 + 381359 == 2286497
    assert not eng.statuses.has("0:1", "生命补给")
    assert not eng.statuses.has("0:1", "疗愈衰减")


def test_life_supply_percent_uses_base_hp_not_buffed_max_hp():
    """S-02（A）：百分比[生命补给]按面板基础生命计算，不吃局内 max_hp 倍率（6790 25% / 50% 双证）。"""
    eng = duel([
        make_unit(0, 1, 0, hp=3967473),
        make_unit(1, 2, 0, hp=3000000),
    ])
    # 局内 max_hp 提升至 3 倍（11,902,419）
    eng.units["0:1"].max_hp = 11902419
    eng.units["0:1"].hp = 5000000
    eng.add_status("0:1", Status(name="生命补给", source="7532天命", params={"rate": 0.25}), "7532天命")

    eng.begin_round(2)
    assert eng.units["0:1"].hp == 5000000 + math.floor(3967473 * 0.25) == 5991868
    assert not eng.statuses.has("0:1", "生命补给")


# ---------------------------------------------------------------- 4. 6686 热更新句式适配


def test_6686_legend_no_shield_heal_decay_clause():
    """2026-11-20 热更句式（`926686`）：「攻击前，若目标没有灵盾值，则令目标获得[疗愈衰减·45%]」。"""
    spec = clauses.translate(
        "攻击前，若目标没有灵盾值，则令目标获得[疗愈衰减·45%]",
        "926686",
        "子句:6686:legend:4",
    )
    assert spec is not None
    plugin = load_plugin(spec)

    # 目标无灵盾：攻击前挂出 [疗愈衰减·45%]
    eng_no = duel([
        make_unit(0, 1, 0, hp=4000000, plugins=["子句:6686:legend:4"]),
        make_unit(1, 2, 0, hp=4000000),
    ], plugins={"子句:6686:legend:4": plugin})
    eng_no.fire("攻击前", actor=eng_no.units["0:1"], target=eng_no.units["1:2"])
    decays = eng_no.statuses.get_all("1:2", "疗愈衰减")
    assert len(decays) == 1
    assert decays[0].params["amount"] == math.floor(4000000 * 0.45)

    # 目标有灵盾：不挂 [疗愈衰减]
    eng_yes = duel([
        make_unit(0, 1, 0, hp=4000000, plugins=["子句:6686:legend:4"]),
        make_unit(1, 2, 0, hp=4000000),
    ], plugins={"子句:6686:legend:4": plugin})
    eng_yes.units["1:2"].shield = 100000
    eng_yes.fire("攻击前", actor=eng_yes.units["0:1"], target=eng_yes.units["1:2"])
    assert not eng_yes.statuses.has("1:2", "疗愈衰减")
