# -*- coding: utf-8 -*-
"""面板公式独立校验（规格 F / T13）：期望值来自 `.survey/面板公式.md` 的直译与字节码实测常量，
不拿 `compute_panel` 的输出反推期望。

三份来源：
1. `.survey/面板公式.md`（`.survey/panelcalc.py` 还原的 CalProperty 直译，含逐块指令序列）；
2. `library/interfaces` 的 CalProperty.getValue 字节码实测常量（反汇编见验收报告）；
3. `aoqi_client/panel.py`（已用背包 75/84 只与服务器最终面板核对）。

用例挑成手算可核的数（L = 等级 × 成长 = 100，四项种族都取 1000），期望值可逐项笔算复核。
"""
import math

import pytest

from aoqi_client.panel import compute_panel
from aoqi_client.panel_check import (BASIC_ATTRIBUTES, BYTECODE_CONSTANTS, DIFFERENCE_NOTES, FIELDS,
                                     LEDGER, SURVEY_SHORTHAND, compare, evaluate, isolate,
                                     is_consistent, official_panel, resolve)

# 手算用例：L = 100。超魔攻/超魔防给 0，避免影响手算的超物攻/超物防。
STATS = {"生命种族": 1000, "速度种族": 1000, "超物攻种族": 1000, "超物防种族": 1000,
         "超魔攻种族": 0, "超魔防种族": 0,
         "物攻种族": 1000, "物防种族": 1000, "魔攻种族": 1000, "魔防种族": 1000}
GIFTS = {"生命": 100, "速度": 100, "超物攻": 100, "超物防": 100, "超魔攻": 0, "超魔防": 0,
         "物攻": 100, "物防": 100, "魔攻": 100, "魔防": 100}
EQUIP = {"生命": 5000, "速度": 400, "超物攻": 6000, "超物防": 7000, "超魔攻": 0, "超魔防": 0,
         "物攻": 1000, "物防": 2000, "魔攻": 3000, "魔防": 4000}
PROPS = {"生命": 8000, "生命率": 0.20, "速度": 300, "速度率": 0.10,
         "超物攻": 9000, "超物攻率": 0.30, "超物防": 10000, "超物防率": 0.25,
         "超魔攻": 0, "超魔攻率": 0.0, "超魔防": 0, "超魔防率": 0.0,
         "全属性率": 0.10, "强化之力": 120, "强化之力装备": 60, "抵抗之力": 80, "抵抗之力装备": 40}
CASE = {"name": "手算用例 L=100", "level": 100, "growth": 1.0, "stats": STATS, "gifts": GIFTS,
        "equip": EQUIP, "props": PROPS}

# 手算期望值（每个式子都写了笔算过程；系数取自字节码逐块指令序列）
# 生命 = (0.06·100·1000 + 0.18·100·100 + 20·100 + 5000 + 8000) × (1 + 0.20 + 0.10)
EXPECT_HP = (6000 + 1800 + 2000 + 5000 + 8000) * 1.30                                # 29640.0
# 速度 = ((6000 + 1800 + 2000)/20 + 400 + 300) × (1 + 0.10)。全属性率不进速度（实现口径）
EXPECT_SPEED = ((6000 + 1800 + 2000) / 20 + 400 + 300) * 1.10                        # 1309.0
# 超攻（速查表与实现：个体 0.18、L 项 20）= (12000 + 1800 + 2000 + 6000 + 9000) × 1.40
SHORTHAND_ULTRA_ATK = (12000 + 1800 + 2000 + 6000 + 9000) * 1.40                     # 43120.0
# 超防（速查表与实现：个体 0.18、没有 L 项）= (12000 + 1800 + 7000 + 10000) × 1.35
SHORTHAND_ULTRA_DEF = (12000 + 1800 + 7000 + 10000) * 1.35                           # 41580.0
# 超攻（字节码口径：个体 0.36、L 项 30）= (12000 + 3600 + 3000 + 6000 + 9000) × 1.40
BYTECODE_ULTRA_ATK = (12000 + 3600 + 3000 + 6000 + 9000) * 1.40                      # 47320.0
# 超防（字节码口径：个体 0.36，无装备）= (12000 + 3600 + 10000) × 1.35
BYTECODE_ULTRA_DEF = (12000 + 3600 + 10000) * 1.35                            # 34560.0


def test_hand_computed_expectations_match_official_shorthand():
    """手算的四项期望值与官方速查表口径一致——期望值不来自 compute_panel。

    速查表把个体项写成 0.18、超攻 L 项写成 20·L；本用例按速查表口径逐项手算。
    """
    panel = official_panel(100, 1.0, STATS, GIFTS, EQUIP, PROPS, source="constants",
                           variants={"all_rate": True})
    assert panel["速度"] == pytest.approx(EXPECT_SPEED), "速度实测 %r" % panel["速度"]
    assert panel["生命"] == pytest.approx(EXPECT_HP), "生命实测 %r" % panel["生命"]
    assert panel["超物攻"] == pytest.approx(SHORTHAND_ULTRA_ATK), "超攻实测 %r" % panel["超物攻"]
    assert panel["超物防"] == pytest.approx(SHORTHAND_ULTRA_DEF), "超防实测 %r" % panel["超物防"]
    assert panel["强化之力"] == 180 and panel["抵抗之力"] == 120


def test_translation_layer_uses_coefficient_times_three():
    """忠实翻译层的个体项是「系数×3」，与速查表的 0.18 只在生命上数值相同。

    物攻：0.04×3 = 0.12（速查表 0.18 差 600）；
    超攻：0.12×3 = 0.36 且 L 项 30（速查表 20，L=100 时差 1000）；
    四项成本属性也一并手算（实现不产出，属于覆盖缺口）。
    """
    strict = official_panel(100, 1.0, STATS, GIFTS, EQUIP, PROPS, variants={"all_rate": True})
    shorthand = official_panel(100, 1.0, STATS, GIFTS, EQUIP, PROPS, source="constants",
                               variants={"all_rate": True})
    assert strict["超物攻"] == pytest.approx(BYTECODE_ULTRA_ATK)
    assert strict["超物防"] == pytest.approx(BYTECODE_ULTRA_DEF)
    assert strict["超物攻"] - shorthand["超物攻"] == pytest.approx(1.40 * (1800 + 1000))
    assert strict["超物防"] - shorthand["超物防"] == pytest.approx(1.35 * (1800 - 7000))
    # 物攻 = 0.04·100·1000 + 0.12·100·100 + 20·100 + 1000 = 8200，再 ×(1 + 物攻率 + 全属性率)
    assert strict["物攻"] == pytest.approx((4000 + 1200 + 2000 + 1000) * 1.10)
    # 速查表层用 0.18 时同一项 = (4000 + 1800 + 2000 + 1000) × 1.10 = 9680
    assert shorthand["物攻"] == pytest.approx((4000 + 1800 + 2000 + 1000) * 1.10)
    # 魔防没有装备项 = (5500 + 1650) × 1.10 = 7865
    assert strict["魔防"] == pytest.approx((5500 + 1650) * 1.10)
    # 生命不受影响：0.06×3 = 0.18 数值相同
    assert strict["生命"] == pytest.approx(shorthand["生命"]) == pytest.approx(EXPECT_HP)


def test_hand_computed_expectations_match_implementation():
    """同一组手算期望值与现有实现逐点相等（取整后）——实现用的是速查表口径。"""
    impl = compute_panel(100, 1.0, STATS, GIFTS, EQUIP, PROPS)
    assert impl["生命"] == math.floor(EXPECT_HP) == 29640
    assert impl["速度"] == math.floor(EXPECT_SPEED) == 1309
    assert impl["超物攻"] == math.floor(SHORTHAND_ULTRA_ATK) == 43120
    assert impl["超物防"] == math.floor(SHORTHAND_ULTRA_DEF) == 41580
    assert impl["强化之力"] == 180 and impl["抵抗之力"] == 120


def test_ultra_attack_level_term_is_30_in_bytecode_not_20():
    """字节码实测：超攻的 L 项是 30L（pushbyte 30），速查表却写成 20·L。

    `.survey/面板公式.md` 的逐块指令序列是 `pushbyte 30`，与同一文件的文字速查表矛盾，
    本测试按字节码原始指令取 30，并把差异量算清楚。
    """
    assert BYTECODE_CONSTANTS["超攻"]["level_term"] == 30
    assert BYTECODE_CONSTANTS["生命"]["level_term"] == 20
    assert BYTECODE_CONSTANTS["超防"]["level_term"] == 0
    assert SURVEY_SHORTHAND["ultra_level_term"] == 20.0
    translation = official_panel(100, 1.0, STATS, GIFTS, EQUIP, PROPS, variants={"all_rate": True})
    shorthand = official_panel(100, 1.0, STATS, GIFTS, EQUIP, PROPS, source="constants",
                               variants={"all_rate": True})
    assert translation["超物攻"] - shorthand["超物攻"] == pytest.approx(1.40 * (1800 + 1000))
    # 实现用的是速查表的 20L 口径：这项差异是「实现与字节码」的，不是「实现与速查表」的
    impl = compute_panel(100, 1.0, STATS, GIFTS, EQUIP, PROPS)
    assert impl["超物攻"] == math.floor(shorthand["超物攻"])


def test_defence_has_no_attack_level_term_but_keeps_equipment():
    """防御没有 L 项（等级翻倍时增量不含 20L 那部分）。

    装备项是**第三处差异**：字节码的超防块里没有 EQUIPMENTS_ 项，实现的 compute_panel
    给四项超属性都加了装备项。本工具把「实现加了装备项」如实反映出来。
    """
    base = official_panel(100, 1.0, STATS, GIFTS, EQUIP, PROPS, source="constants",
                          variants={"all_rate": True})
    doubled = official_panel(200, 1.0, STATS, GIFTS, EQUIP, PROPS, source="constants",
                             variants={"all_rate": True})
    assert doubled["超物攻"] - base["超物攻"] == pytest.approx(1.40 * (12000 + 1800 + 2000))
    assert doubled["超物防"] - base["超物防"] == pytest.approx(1.35 * (12000 + 1800))
    assert doubled["超物防"] - base["超物防"] < doubled["超物攻"] - base["超物攻"]
    # 装备项：把超防装备清零，官方模型少 7000×1.35；字节码里本来就没有这一项
    no_equip = dict(EQUIP, 超物防=0)
    lowered = official_panel(100, 1.0, STATS, GIFTS, no_equip, PROPS, source="constants",
                             variants={"all_rate": True})
    assert base["超物防"] - lowered["超物防"] == pytest.approx(7000 * 1.35)
    assert BYTECODE_CONSTANTS["超防"]["equip"] is False
    assert BYTECODE_CONSTANTS["超攻"]["equip"] is True


def test_speed_divides_by_20_before_adding_equipment_and_extra():
    """速度是 (基础/20) + 装备速度 + 定值速度，再乘速度率；全属性率不并入速度。

    把定值速度放到 /20 之前（字节码写法）会得到另一个值，两者差距正好是 300 - 300/20。
    """
    as_implemented = official_panel(100, 1.0, STATS, GIFTS, EQUIP, PROPS, source="constants",
                                    variants={"all_rate": True})
    bytecode_order = official_panel(100, 1.0, STATS, GIFTS, EQUIP, PROPS, source="constants",
                                    variants={"all_rate": True, "extra_speed_before_divide": True,
                                              "equip_speed_before_divide": True})
    assert as_implemented["速度"] == pytest.approx(EXPECT_SPEED) == pytest.approx(1309.0)
    assert bytecode_order["速度"] == pytest.approx(577.5)          # (6000+1800+2000+300+400)/20 × 1.10
    assert as_implemented["速度"] - bytecode_order["速度"] == pytest.approx(
        (300 + 400) * 1.10 - (300 + 400) / 20 * 1.10)
    # 全属性率不进速度：把全属性率清零，速度不变
    no_all = dict(PROPS)
    no_all.pop("全属性率")
    assert official_panel(100, 1.0, STATS, GIFTS, EQUIP, no_all, source="constants",
                          variants={"all_rate": True})["速度"] == pytest.approx(EXPECT_SPEED)
    # 除数 20 一致：把种族速度翻倍，基础部分只涨 (0.06·100·1000)/20 = 300，再乘 1.10
    doubled = official_panel(100, 1.0, dict(STATS, 速度种族=2000), GIFTS, EQUIP, PROPS,
                             source="constants", variants={"all_rate": True})
    assert doubled["速度"] - as_implemented["速度"] == pytest.approx(6000 / 20 * 1.10)


def test_all_rate_scope_is_a_formula_difference_on_the_hand_case():
    """实现把「全属性率」并进生命与超攻/超防的百分比；官方直译只乘该属性自己的 PERCENT_。"""
    without_all = evaluate(CASE, ("constants", {}))
    with_all = evaluate(CASE, ("constants", {"all_rate": True}))
    assert set(without_all["formula_differences"]) >= {"生命", "超物攻", "超物防"}
    assert with_all["formula_differences"] == []


def test_full_agreement_variant_and_its_remaining_gaps():
    """速查表简写 + 全属性率时四项与实现完全一致；成本属性仍是覆盖缺口。"""
    result = evaluate(CASE, ("constants", {"all_rate": True}))
    assert result["formula_differences"] == [] and is_consistent(result)
    assert result["uncovered"] == list(BASIC_ATTRIBUTES)
    assert DIFFERENCE_NOTES["missing"].startswith("实现不产出")


def test_bytecode_accurate_variant_differs_on_two_terms():
    """把字节码实测常量写对（个体 0.36、超攻 30L）后，超攻与超防都与实现有差距。"""
    result = evaluate(CASE, ("translation", {"all_rate": True}))
    assert set(result["formula_differences"]) == {"超物攻", "超物防", "超魔攻", "速度"}
    ultra = next(row for row in result["rows"] if row["field"] == "超物攻")
    assert ultra["official"] == pytest.approx(BYTECODE_ULTRA_ATK)
    assert ultra["delta"] == pytest.approx(-1.40 * (1800 + 1000))
    defence = next(row for row in result["rows"] if row["field"] == "超物防")
    assert defence["official"] == pytest.approx(BYTECODE_ULTRA_DEF)
    assert defence["delta"] == pytest.approx(-1.35 * (1800 - 7000))


def test_equipment_speed_rate_is_reported_as_a_gap_not_silently_ignored():
    """官方速度还有 ×(1+装备速度率) 乘区；面板输入里没有这个字段，工具按差异报告。

    默认口径已把该乘区关掉（实现没有这项输入），显式打开后差异必须被报出来。
    """
    faster = dict(EQUIP, 速度率=0.5)
    variants = {"all_rate": True, "individual_coefficient": 0.18, "ultra_level_term": 20.0,
                "equip_speed_rate": True, "extra_speed_before_divide": False}
    rows = compare(100, 1.0, STATS, GIFTS, faster, PROPS, ("translation", variants))
    speed = next(row for row in rows if row["field"] == "速度")
    assert speed["difference"] == "formula"                # 官方多乘 1.5，实现对不上
    assert speed["impl"] == math.floor(EXPECT_SPEED) == 1309
    # 装备速度率为 0 时两者一致（这项乘区在实现里没有对应输入）
    rows_plain = compare(100, 1.0, STATS, GIFTS, EQUIP, PROPS, ("translation", variants))
    assert next(row for row in rows_plain if row["field"] == "速度")["difference"] in ("none",
                                                                                      "rounding")


def test_rounding_is_reported_separately_and_never_counted_as_equal():
    """客户端没有显式 floor：官方值带小数时实现取整，工具单列「取整差异」。"""
    props = dict(PROPS, 速度率=0.125)
    rows = compare(100, 1.0, STATS, GIFTS, EQUIP, props, ("constants", {"all_rate": True}))
    speed = next(row for row in rows if row["field"] == "速度")
    assert speed["official"] == pytest.approx(1190 * 1.125)
    assert speed["impl"] == 1338
    assert speed["official"] != speed["impl"]
    assert speed["official_floor"] == speed["impl"]
    assert speed["difference"] == "rounding"
    assert resolve({"速度": 905.5, "生命": 1.0}, FIELDS) == {"速度": 905, "生命": 1}


def test_ledger_covers_every_official_formula_row():
    """.survey 直译里的每一行都要在对照表里有落点：要么对上，要么显式记缺口。"""
    result = evaluate(CASE, ("constants", {"all_rate": True}))
    fields = {row["field"] for row in result["rows"]}
    assert fields == {name for name, _impl, _formula in LEDGER}
    assert set(FIELDS) <= fields
    implemented = {name for name, impl, _ in LEDGER if impl}
    assert implemented == {"生命", "速度", "超物攻", "超物防", "超魔攻", "超魔防", "强化之力", "抵抗之力"}
    assert all(row["official_formula"] for row in result["rows"])


def test_isolate_lists_every_variant_for_the_report():
    variants = isolate(CASE)
    assert list(variants) == ["忠实翻译（严格）", "忠实翻译 + 全属性率",
                             "速查表简写 + 全属性率",
                             "实现口径对照（装备速度率已关）"]
    assert variants["忠实翻译（严格）"]["formula_differences"]
    assert variants["速查表简写 + 全属性率"]["formula_differences"] == []
