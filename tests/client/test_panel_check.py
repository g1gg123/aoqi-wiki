# -*- coding: utf-8 -*-
"""面板公式独立校验（规格 F / T13）：期望值来自 `.survey/面板公式.md` 的直译与字节码实测常量，
不拿 `compute_panel` 的输出反推期望。

三份来源：
1. `.survey/面板公式.md`（`.survey/panelcalc.py` 还原的 CalProperty 直译，含逐块指令序列）；
2. `library/interfaces` 的 CalProperty.getValue 字节码实测常量（反汇编见验收报告）；
3. `aoqi_client/panel.py`（已用背包 75/84 只与服务器最终面板核对）。

用例挑成手算可核的数（L = 等级 × 成长 = 100，四项种族都取 1000），期望值可逐项笔算复核。
"""
import json
import math
import os
import sys

import pytest

from aoqi_client.panel import compute_panel
from aoqi_client.panel_check import (BASIC_ATTRIBUTES, BYTECODE_CONSTANTS, DIFFERENCE_NOTES, FIELDS,
                                     HAND_CASES, LEDGER, LEDGER_TERMS, NAMED_VARIANTS,
                                     ROUNDING_NOTE, SOURCE_LAYERS, SURVEY_SHORTHAND, TERM_CONFIRMED,
                                     TERM_KEYS, TERM_UNCONFIRMED, UNCONFIRMED_NOTES,
                                     VARIANT_AS_IMPLEMENTED, VARIANT_EXACT, VARIANT_SHORTHAND,
                                     VARIANT_STRICT, case_report, compare, evaluate, hand_cases,
                                     hand_expected_check, is_consistent, isolate, ledger_rows,
                                     official_panel, official_speed, report_summary, resolve,
                                     source_info, validate_case)

# 离线 CLI（规格 U12）在同目录 tools/ 下；测试直接调 main(argv)，不起子进程
sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools"))

import panel_formula_check as panel_cli  # noqa: E402

CASE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "panel_cases")
U11_CASES_FILE = os.path.join(CASE_DIR, "u11_ultra_magic_and_speed.json")
INCOMPLETE_CASES_FILE = os.path.join(CASE_DIR, "incomplete_case.json")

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


# ---------------------------------------------------------------------------
# U11：非零超魔攻/超魔防与非零速度的独立手算用例
# 期望值全部按式子笔算写死在这里，不取 compute_panel 的输出当期望。
# ---------------------------------------------------------------------------
# U11-A 的输入：L = 等级 × 成长 = 100，四项超属性全非零（超魔攻/超魔防带自己的率、装备项、定值项）
U11A_STATS = {"生命种族": 1000, "速度种族": 1000, "超物攻种族": 1000, "超物防种族": 1000,
              "超魔攻种族": 1200, "超魔防种族": 800,
              "物攻种族": 1000, "物防种族": 1000, "魔攻种族": 1000, "魔防种族": 1000}
U11A_GIFTS = {"生命": 100, "速度": 100, "超物攻": 100, "超物防": 100, "超魔攻": 120, "超魔防": 80,
              "物攻": 100, "物防": 100, "魔攻": 100, "魔防": 100}
U11A_EQUIP = {"生命": 5000, "速度": 400, "超物攻": 6000, "超物防": 7000, "超魔攻": 5000,
              "超魔防": 4000, "物攻": 1000, "物防": 2000, "魔攻": 3000, "魔防": 4000}
U11A_PROPS = {"生命": 8000, "生命率": 0.20, "速度": 300, "速度率": 0.10,
              "超物攻": 9000, "超物攻率": 0.30, "超物防": 10000, "超物防率": 0.25,
              "超魔攻": 8000, "超魔攻率": 0.20, "超魔防": 6000, "超魔防率": 0.15,
              "全属性率": 0.10, "强化之力": 120, "强化之力装备": 60,
              "抵抗之力": 80, "抵抗之力装备": 40}
U11A_CASE = {"name": "U11-A 手算（测试内）", "level": 100, "growth": 1.0, "stats": U11A_STATS,
             "gifts": U11A_GIFTS, "equip": U11A_EQUIP, "props": U11A_PROPS}

# 速查表口径 + 全属性率，逐项笔算（系数取自字节码：超攻种族 0.12、个体 0.18、超攻 L 项 20）：
# 超魔攻 = 0.12·100·1200 + 0.18·100·120 + 20·100 + 超魔攻装备 5000 + 超魔攻定值 8000
#        = 14400 + 2160 + 2000 + 5000 + 8000 = 31560，×(1 + 超魔攻率 0.20 + 全属性率 0.10)
U11A_MAGIC_ATK = (14400 + 2160 + 2000 + 5000 + 8000) * 1.30                    # 41028.0
# 超魔防（防御没有 L 项）：0.12·100·800 + 0.18·100·80 + 装备 4000 + 定值 6000
#        = 9600 + 1440 + 4000 + 6000 = 21040，×(1 + 超魔防率 0.15 + 全属性率 0.10)
U11A_MAGIC_DEF = (9600 + 1440 + 4000 + 6000) * 1.25                            # 26300.0
U11A_PHYS_ATK = (12000 + 1800 + 2000 + 6000 + 9000) * 1.40                     # 43120.0
U11A_PHYS_DEF = (12000 + 1800 + 7000 + 10000) * 1.35                           # 41580.0
U11A_LIFE = (6000 + 1800 + 2000 + 5000 + 8000) * 1.30                          # 29640.0
U11A_SPEED = ((6000 + 1800 + 2000) / 20 + 400 + 300) * 1.10                    # 1309.0
# 字节码口径（个体「系数×3」、超攻 L 项 30L、防御不带装备项）
U11A_BYTECODE_MAGIC_ATK = (12000 * 1.2 + 3600 * 1.2 + 3000 + 5000 + 8000) * 1.30   # 45136.0
U11A_BYTECODE_MAGIC_DEF = (9600 + 2880 + 6000) * 1.25                              # 23100.0
U11A_BYTECODE_PHYS_DEF = (12000 + 3600 + 10000) * 1.35                             # 34560.0


def test_u11a_nonzero_ultra_magic_hand_computed_against_official_and_implementation():
    """四项超属性全非零时，官方速查表口径与实现逐字段相等（手算期望值）。"""
    official = official_panel(100, 1.0, U11A_STATS, U11A_GIFTS, U11A_EQUIP, U11A_PROPS,
                              source="constants", variants={"all_rate": True})
    impl = compute_panel(100, 1.0, U11A_STATS, U11A_GIFTS, U11A_EQUIP, U11A_PROPS)
    expected = {"生命": U11A_LIFE, "速度": U11A_SPEED, "超物攻": U11A_PHYS_ATK,
                "超物防": U11A_PHYS_DEF, "超魔攻": U11A_MAGIC_ATK, "超魔防": U11A_MAGIC_DEF,
                "物攻": (4000 + 1800 + 2000 + 1000) * 1.10,      # 9680.0
                "物防": (4000 + 1800 + 2000) * 1.10,             # 8580.0
                "魔攻": (5000 + 1800 + 2000 + 3000) * 1.10,      # 12980.0
                "魔防": (5500 + 1800 + 4000) * 1.10,             # 12430.0
                "强化之力": 120 + 60, "抵抗之力": 80 + 40}
    for field, value in expected.items():
        assert official[field] == pytest.approx(value), "%s 官方直译 %r" % (field, official[field])
    for field in FIELDS + ("强化之力", "抵抗之力"):
        assert impl[field] == math.floor(expected[field]), "%s 实现 %r" % (field, impl[field])
    # 这两项在旧固定用例里输入全为 0，本用例必须真的非零、且不等于物理项
    assert U11A_MAGIC_ATK > 0 and U11A_MAGIC_DEF > 0
    assert official["超魔攻"] != official["超物攻"] and official["超魔防"] != official["超物防"]
    # 逐字段差异：六项面板 + 强化/抵抗精确相等；四项成本属性是覆盖缺口
    result = evaluate(U11A_CASE, VARIANT_SHORTHAND)
    assert result["formula_differences"] == [] and result["rounding_only"] == []
    assert result["uncovered"] == list(BASIC_ATTRIBUTES)
    assert {"超魔攻", "超魔防"} <= {row["field"] for row in result["rows"]}


def test_u11a_bytecode_layer_values_are_hand_computed_too():
    """同一组非零超魔攻/超魔防输入下，字节码口径的四个值也逐项手算核对。"""
    bytecode = official_panel(100, 1.0, U11A_STATS, U11A_GIFTS, U11A_EQUIP, U11A_PROPS,
                              source="translation", variants={"all_rate": True})
    assert bytecode["超魔攻"] == pytest.approx(U11A_BYTECODE_MAGIC_ATK) == pytest.approx(45136.0)
    assert bytecode["超魔防"] == pytest.approx(U11A_BYTECODE_MAGIC_DEF) == pytest.approx(23100.0)
    assert bytecode["超物攻"] == pytest.approx((12000 + 3600 + 3000 + 6000 + 9000) * 1.40)
    assert bytecode["超物防"] == pytest.approx(U11A_BYTECODE_PHYS_DEF)
    # 超魔攻多出来的部分是「个体 0.36−0.18 = 0.18（每人 2160−1200 的差）」与「30L−20L = 1000」，
    # 都在倍率括号之后：1.30 × (2160 + 1000) = 4108
    assert bytecode["超魔攻"] - U11A_MAGIC_ATK == pytest.approx(1.30 * (2160 + 1000)) \
        == pytest.approx(4108.0)
    # 超魔防的差是「字节码不带装备项（−4000）」加「个体 2880−1440」再乘率
    assert bytecode["超魔防"] - U11A_MAGIC_DEF == pytest.approx(1.25 * (1440 - 4000))
    strict = official_panel(100, 1.0, U11A_STATS, U11A_GIFTS, U11A_EQUIP, U11A_PROPS,
                            variants={})
    assert strict["超魔攻"] == pytest.approx(34720 * 1.20) == pytest.approx(41664.0)
    assert strict["超魔防"] == pytest.approx(18480 * 1.15) == pytest.approx(21252.0)


def test_u11a_built_in_case_matches_these_hand_expectations():
    """内置 U11-A 用例的输入与手算期望和本测试一致（两处独立写，互相对账）。"""
    case = [item for item in hand_cases() if item["name"].startswith("U11-A")][0]
    assert case["stats"] == U11A_STATS and case["gifts"] == U11A_GIFTS
    assert case["equip"] == U11A_EQUIP and case["props"] == U11A_PROPS
    check = hand_expected_check(case)
    assert check["variant"] == "速查表简写 + 全属性率"
    values = {row["field"]: row["hand_expected"] for row in check["rows"]}
    assert values["超魔攻"] == pytest.approx(U11A_MAGIC_ATK)
    assert values["超魔防"] == pytest.approx(U11A_MAGIC_DEF)
    assert values["生命"] == pytest.approx(U11A_LIFE) and values["速度"] == pytest.approx(U11A_SPEED)
    assert check["mismatched"] == []


def test_baseline_case_only_covered_the_physical_four():
    """旧固定用例的超魔攻/超魔防输入全为 0：超魔攻只剩 20L 那一项，这就是要补的验证缺口。"""
    case = [item for item in HAND_CASES if item["name"].startswith("内置基线")][0]
    assert case["stats"]["超魔攻种族"] == 0 and case["stats"]["超魔防种族"] == 0
    assert case["gifts"]["超魔攻"] == 0 and case["gifts"]["超魔防"] == 0
    assert case["equip"]["超魔攻"] == 0 and case["equip"]["超魔防"] == 0
    assert case["props"]["超魔攻率"] == 0.0 and case["props"]["超魔防率"] == 0.0
    baseline = official_panel(case["level"], case["growth"], case["stats"], case["gifts"],
                              case["equip"], case["props"], source="constants",
                              variants={"all_rate": True})
    # 超魔攻 = (0 + 0 + 20·100 + 0 + 0)×(1+0+0.10) = 2200：只剩等级项，四项里真正验证过的只有物理两项
    assert baseline["超魔攻"] == pytest.approx(2000 * 1.10) == pytest.approx(2200.0)
    assert baseline["超魔防"] == 0.0
    assert U11A_MAGIC_ATK > baseline["超魔攻"] and U11A_MAGIC_DEF > baseline["超魔防"]


# U11-B 的输入：速度定值非零 + 装备速度 + 全属性率 + 装备速度率
U11B_STATS = {"生命种族": 0, "速度种族": 1000, "超物攻种族": 0, "超物防种族": 0,
              "超魔攻种族": 0, "超魔防种族": 0,
              "物攻种族": 0, "物防种族": 0, "魔攻种族": 0, "魔防种族": 0}
U11B_GIFTS = {"生命": 0, "速度": 100, "超物攻": 0, "超物防": 0, "超魔攻": 0, "超魔防": 0,
              "物攻": 0, "物防": 0, "魔攻": 0, "魔防": 0}
U11B_EQUIP = {"生命": 0, "速度": 400, "速度率": 0.25, "超物攻": 0, "超物防": 0, "超魔攻": 0,
              "超魔防": 0, "物攻": 0, "物防": 0, "魔攻": 0, "魔防": 0}
U11B_PROPS = {"生命": 0, "生命率": 0.0, "速度": 300, "速度率": 0.10,
              "超物攻": 0, "超物攻率": 0.0, "超物防": 0, "超物防率": 0.0,
              "超魔攻": 0, "超魔攻率": 0.0, "超魔防": 0, "超魔防率": 0.0,
              "全属性率": 0.10, "强化之力": 50, "强化之力装备": 30,
              "抵抗之力": 20, "抵抗之力装备": 10}
U11B_CASE = {"name": "U11-B 手算（测试内）", "level": 100, "growth": 1.0, "stats": U11B_STATS,
             "gifts": U11B_GIFTS, "equip": U11B_EQUIP, "props": U11B_PROPS}
# 速度笔算：种族 0.06·100·1000 = 6000，个体 0.18·100·100 = 1800，20L = 2000，合计 9800
U11B_SPEED_POOL = 6000 + 1800 + 2000                                             # 9800
# 实现与速查表口径：9800/20 = 490，+ 装备 400 + 定值 300 = 1190，×(1+速度率 0.10)
U11B_AFTER_DIVIDE = (U11B_SPEED_POOL / 20 + 400 + 300) * 1.10                   # 1309.0
# 装备速度率乘区打开（字节码末尾有 ×(1+装备速度率)）
U11B_WITH_EQUIP_RATE = U11B_AFTER_DIVIDE * 1.25                                  # 1636.25
# 字节码口径：定值 300 加在 /20 之前
U11B_BEFORE_DIVIDE = ((U11B_SPEED_POOL + 300) / 20 + 400) * 1.10                # 995.5
# 定值与装备速度都在 /20 之前
U11B_BEFORE_BOTH = (U11B_SPEED_POOL + 300 + 400) / 20 * 1.10                    # 577.5


def test_u11b_speed_hand_computed_and_exposes_the_divide_position():
    """非零速度定值/装备速度/百分比：手算值区分「定值在 /20 之前还是之后」。"""
    kwargs = {"source": "constants", "variants": {"all_rate": True, "equip_speed_rate": False}}
    assert official_speed(100, 1.0, U11B_STATS, U11B_GIFTS, U11B_EQUIP, U11B_PROPS,
                          **kwargs) == pytest.approx(U11B_AFTER_DIVIDE) == pytest.approx(1309.0)
    assert official_speed(100, 1.0, U11B_STATS, U11B_GIFTS, U11B_EQUIP, U11B_PROPS,
                          source="constants", variants={"all_rate": True}) \
        == pytest.approx(U11B_WITH_EQUIP_RATE) == pytest.approx(1636.25)
    assert official_speed(100, 1.0, U11B_STATS, U11B_GIFTS, U11B_EQUIP, U11B_PROPS,
                          source="constants",
                          variants={"all_rate": True, "equip_speed_rate": False,
                                    "extra_speed_before_divide": True}) \
        == pytest.approx(U11B_BEFORE_DIVIDE) == pytest.approx(995.5)
    assert official_speed(100, 1.0, U11B_STATS, U11B_GIFTS, U11B_EQUIP, U11B_PROPS,
                          source="constants",
                          variants={"all_rate": True, "equip_speed_rate": False,
                                    "extra_speed_before_divide": True,
                                    "equip_speed_before_divide": True}) \
        == pytest.approx(U11B_BEFORE_BOTH) == pytest.approx(577.5)
    # 定值位置带来的差：300×1.10 − 300/20×1.10 = 330 − 16.5
    assert U11B_AFTER_DIVIDE - U11B_BEFORE_DIVIDE == pytest.approx(313.5)
    # 字节码口径（定值在除前 + 装备速度率）：905×1.10×1.25
    assert official_panel(100, 1.0, U11B_STATS, U11B_GIFTS, U11B_EQUIP, U11B_PROPS,
                          "translation", {"all_rate": True})["速度"] \
        == pytest.approx(995.5 * 1.25) == pytest.approx(1244.375)
    # 实现取 /20 之后 + 装备速度率乘区（实现没有这个输入）
    impl = compute_panel(100, 1.0, U11B_STATS, U11B_GIFTS, U11B_EQUIP, U11B_PROPS)
    assert impl["速度"] == math.floor(U11B_AFTER_DIVIDE) == 1309
    # 全属性率不进速度：清零全属性率后手算值不变
    no_all = dict(U11B_PROPS)
    no_all.pop("全属性率")
    assert official_speed(100, 1.0, U11B_STATS, U11B_GIFTS, U11B_EQUIP, no_all, **kwargs) \
        == pytest.approx(U11B_AFTER_DIVIDE)


def test_u11b_difference_classification_for_speed_and_equipment_rate():
    """速度差异要落到正确的分类：装备速度率乘区是公式级，实现自己那层精确相等。"""
    shorthand = evaluate(U11B_CASE, VARIANT_SHORTHAND)
    assert shorthand["formula_differences"] == ["速度"]
    assert shorthand["rounding_only"] == []
    exact = evaluate(U11B_CASE, VARIANT_EXACT)
    assert exact["formula_differences"] == [] and exact["rounding_only"] == []
    speed_row = next(row for row in exact["rows"] if row["field"] == "速度")
    assert speed_row["official"] == pytest.approx(U11B_AFTER_DIVIDE)
    assert speed_row["impl"] == 1309 and speed_row["difference"] == "none"
    assert "定值速度在 /20 之前还是之后" in speed_row["unconfirmed_terms"]
    assert "装备速度率乘区" in speed_row["unconfirmed_terms"]
    assert speed_row["divide_position"].startswith("基础项")


def test_u11b_built_in_case_matches_these_hand_expectations():
    case = [item for item in hand_cases() if item["name"].startswith("U11-B")][0]
    assert case["stats"] == U11B_STATS and case["gifts"] == U11B_GIFTS
    assert case["equip"] == U11B_EQUIP and case["props"] == U11B_PROPS
    check = hand_expected_check(case)
    values = {row["field"]: row["hand_expected"] for row in check["rows"]}
    assert values["速度"] == pytest.approx(U11B_AFTER_DIVIDE) == pytest.approx(1309.0)
    assert values["生命"] == pytest.approx(2200.0) and values["超物防"] == 0.0
    assert check["mismatched"] == []


def test_u11c_rounding_is_a_standalone_class_not_equal_and_not_formula():
    """取整差异独立列：官方 1338.75、实现 1338，只算 rounding，不算相等也不算公式级差异。"""
    case = [item for item in hand_cases() if item["name"].startswith("U11-C")][0]
    props = dict(U11B_PROPS, 速度率=0.125, 强化之力=0, 强化之力装备=0,
                抵抗之力=0, 抵抗之力装备=0)
    assert case["props"] == props
    official = official_speed(100, 1.0, U11B_STATS, U11B_GIFTS, U11B_EQUIP, props,
                              source="constants",
                              variants={"all_rate": True, "equip_speed_rate": False})
    assert official == pytest.approx(1190 * 1.125) == pytest.approx(1338.75)
    impl = compute_panel(100, 1.0, U11B_STATS, U11B_GIFTS, U11B_EQUIP, props)
    assert impl["速度"] == math.floor(1338.75) == 1338
    result = evaluate(case, VARIANT_EXACT)
    assert result["rounding_only"] == ["速度"] and result["formula_differences"] == []
    row = next(row for row in result["rows"] if row["field"] == "速度")
    assert row["official"] != row["impl"] and row["official_floor"] == row["impl"]
    assert row["difference"] == "rounding"
    assert DIFFERENCE_NOTES["rounding"] == "只有取整差异（客户端没有显式 floor，取整方式未确认）"
    assert "floor" in ROUNDING_NOTE and "未确认" in ROUNDING_NOTE
    assert ROUNDING_NOTE in UNCONFIRMED_NOTES
    assert is_consistent(result) is True        # 取整差异不算公式级差异（口径保持不变）


# ---------------------------------------------------------------------------
# 来源标注：速查表层是实现对照假设，不是官方验证通过
# ---------------------------------------------------------------------------
def test_constants_source_is_an_implementation_assumption_not_official_verification():
    constants = source_info("constants")
    assert constants["implementation_assumption"] is True
    assert constants["official_verified"] is False
    assert "实现对照假设" in constants["label"] and "不是官方验证通过" in constants["assumption"]
    assert constants["layer"] == "速查表（数值常量简写）"
    translation = source_info("translation")
    assert translation["implementation_assumption"] is False
    assert translation["official_verified"] is False            # 直译也没有服务端旁证
    assert "逐块指令序列" in translation["basis"]
    assert set(SOURCE_LAYERS) == {"translation", "constants"}
    assert all(info["official_verified"] is False for info in SOURCE_LAYERS.values())
    # 未知层名不编依据
    unknown = source_info("no_such_layer")
    assert unknown["basis"] is None and unknown["official_verified"] is False


def test_every_difference_row_carries_source_basis_and_assumption():
    """原始表达式 / 速查表 / 实现三者可分：每行差异都带来源与依据字段。"""
    for variant, expect_assumption in ((VARIANT_SHORTHAND, True), (VARIANT_AS_IMPLEMENTED, False)):
        rows = compare(100, 1.0, U11A_STATS, U11A_GIFTS, U11A_EQUIP, U11A_PROPS, variant)
        assert len(rows) == len(LEDGER)
        for row in rows:
            assert row["official_source"] == variant[0]
            assert row["official_verified"] is False
            assert row["implementation_assumption"] is expect_assumption
            assert row["official_formula"] and row["basis"] and row["assumption"]
            assert row["source_label"]
            for key in TERM_KEYS:
                assert row[key], "%s 的 %s 不能为空" % (row["field"], key)
            assert row["term_status"]
    # 速查表层的行要明说自己是实现对照假设
    shorthand_row = compare(100, 1.0, U11A_STATS, U11A_GIFTS, U11A_EQUIP, U11A_PROPS,
                            VARIANT_SHORTHAND)[0]
    assert "实现对照假设" in shorthand_row["source_label"]
    assert "实现对照假设" in shorthand_row["assumption"]


def test_ledger_rows_are_structured_and_mark_confirmed_versus_unconfirmed():
    rows = ledger_rows()
    assert [row["field"] for row in rows] == [field for field, _impl, _formula in LEDGER]
    by_field = {row["field"]: row for row in rows}
    for row in rows:
        for key in TERM_KEYS:
            assert row[key], "%s 的 %s 缺结构化说明" % (row["field"], key)
        assert row["term_status"]
        for item in row["term_status"]:
            assert item["status"] in (TERM_CONFIRMED, TERM_UNCONFIRMED)
            assert item["note"]
    # 30L/20L：超攻的等级项两边都写明
    assert "30L" in by_field["超物攻"]["level_term"] and "20L" in by_field["超物攻"]["level_term"]
    assert BYTECODE_CONSTANTS["超攻"]["level_term"] == 30 and SURVEY_SHORTHAND["ultra_level_term"] == 20.0
    # 防御 L 项：已确认；防御装备项：未确认
    statuses = {item["item"]: item["status"] for item in by_field["超物防"]["term_status"]}
    assert statuses["防御没有 L 项"] == TERM_CONFIRMED
    assert statuses["防御装备项"] == TERM_UNCONFIRMED
    assert BYTECODE_CONSTANTS["超防"]["equip"] is False
    # 除法前后：速度的定值项位置未确认
    assert "装备速度" in by_field["速度"]["equip_term"] and "/20" in by_field["速度"]["equip_term"]
    assert "divide_position" in by_field["速度"]
    assert "定值速度在 /20 之前还是之后" in by_field["速度"]["unconfirmed_terms"]
    # 全属性率：生命与超攻/超防都标成未确认
    for field in ("生命", "超物攻", "超物防", "超魔攻", "超魔防"):
        assert "全属性率并入该属性" in by_field[field]["unconfirmed_terms"]
    # 成本属性：明确是覆盖缺口
    for field in BASIC_ATTRIBUTES:
        assert by_field[field]["covered_by_implementation"] is False
        assert by_field[field]["impl_field"] is None
        assert "覆盖缺口" in by_field[field]["term_status"][0]["note"]
    # 强化/抵抗之力：定值 + 装备，已确认
    assert {item["status"] for item in by_field["强化之力"]["term_status"]} == {TERM_CONFIRMED}
    assert LEDGER_TERMS["抵抗之力"]["equip_term"] == "有装备项（抵抗之力装备）"


def test_ledger_lists_every_field_including_cost_attributes_and_power():
    """逐项列账：生命、速度、两项超攻防、两项超魔攻防、四项物魔攻防、强化/抵抗之力。"""
    result = case_report(U11A_CASE)
    assert result["status"] == "ok"
    fields = [row["field"] for row in result["variants"]["速查表简写 + 全属性率"]["rows"]]
    assert fields == [field for field, _impl, _formula in LEDGER]
    assert set(fields) == set(FIELDS) | set(BASIC_ATTRIBUTES) | {"强化之力", "抵抗之力"}
    assert len(fields) == 12
    # 覆盖缺口仍然按 missing 报，不能算通过
    uncovered = result["variants"]["速查表简写 + 全属性率"]["uncovered"]
    assert uncovered == list(BASIC_ATTRIBUTES)
    assert all(row["difference"] == "missing"
               for row in result["variants"]["速查表简写 + 全属性率"]["rows"]
               if row["field"] in BASIC_ATTRIBUTES)


# ---------------------------------------------------------------------------
# U12：外部用例文件与输入诊断
# ---------------------------------------------------------------------------
def test_validate_case_names_every_missing_field_without_defaulting():
    case = {"name": "缺条件的用例", "level": 100, "stats": {"生命种族": 1000}}
    result = validate_case(case, index=0)
    assert result["status"] == "invalid_input"
    fields = {item["field"] for item in result["diagnostics"]}
    assert {"growth", "gifts", "equip", "props"} <= fields
    assert "stats.超魔攻种族" in fields and "stats.物攻种族" in fields
    assert all(item["reason"] for item in result["diagnostics"])
    assert all(item["field"] and item["reason"] for item in result["diagnostics"])
    reasons = " ".join(item["reason"] for item in result["diagnostics"])
    assert "不会用 0 顶替" in reasons and "不会用默认值代替" in reasons
    # 缺 equip/props：说明「没写」不等于「没有装备」，避免假性相等
    equip_item = [item for item in result["diagnostics"] if item["field"] == "equip"][0]
    assert "空对象" in equip_item["reason"]
    # 非数值与非法数值也点名字段
    bad = validate_case({"name": "坏值", "level": "100", "growth": 0,
                         "stats": dict.fromkeys(U11A_STATS, 1.0),
                         "gifts": dict.fromkeys(U11A_GIFTS, 1.0), "equip": {}, "props": []})
    assert bad["status"] == "invalid_input"
    assert {item["field"] for item in bad["diagnostics"]} == {"level", "growth", "props"}
    # 条件齐全时才是 ok，且不产生诊断
    ok = validate_case(U11A_CASE)
    assert ok["status"] == "ok" and ok["diagnostics"] == []
    # 缺 name 只是提醒（标签不参与公式），不阻止生成结果
    unnamed = dict(U11A_CASE)
    unnamed.pop("name")
    unnamed_result = validate_case(unnamed, index=2)
    assert unnamed_result["status"] == "ok"
    assert unnamed_result["name"] == "未命名用例 #3"
    assert [item["field"] for item in unnamed_result["input_warnings"]] == ["name"]


def test_case_report_gives_diagnostics_instead_of_results_for_bad_input():
    case = {"name": "缺条件的用例", "level": 100, "growth": 1.0,
            "stats": {"生命种族": 1000}, "gifts": {"生命": 100}}
    report = case_report(case)
    assert report["status"] == "invalid_input"
    assert report["variants"] == {} and report["implementation"] is None
    assert report["hand_expected"] is None
    assert report["diagnostics"]
    summary = report_summary([report])
    assert summary["valid"] == 0 and summary["invalid_input"] == 1
    assert summary["diagnostics"][0]["case"] == "缺条件的用例"


def test_hand_cases_are_valid_and_match_their_own_hand_expectations():
    cases = hand_cases()
    assert [case["name"].split(" ")[0] for case in cases] == ["内置基线", "U11-A", "U11-B", "U11-C"]
    for case in cases:
        assert validate_case(case)["status"] == "ok", case["name"]
        check = hand_expected_check(case)
        assert check is not None and check["mismatched"] == [], case["name"]
        assert check["rows"] and all(row["formula"] for row in check["rows"])
    # 改动内置用例不会串到模块常量
    cases[0]["name"] = "改过的名字"
    assert HAND_CASES[0]["name"].startswith("内置基线")


def test_panel_formula_check_cli_runs_the_external_case_file(tmp_path):
    """U12：外部用例文件能跑通，输出可序列化、两次运行逐字节一致。"""
    first = tmp_path / "run-1"
    assert panel_cli.main(["--cases", U11_CASES_FILE, "--out", str(first)]) == 0
    json_path = first / panel_cli.JSON_NAME
    markdown_path = first / panel_cli.MARKDOWN_NAME
    assert json_path.exists() and markdown_path.exists()
    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert report["case_source"] == "外部用例文件"
    assert report["cases_file"].endswith("u11_ultra_magic_and_speed.json")
    assert report["summary"]["cases"] == 2 and report["summary"]["valid"] == 2
    assert report["summary"]["invalid_input"] == 0
    assert report["summary"]["uncovered_fields"] == list(BASIC_ATTRIBUTES)
    by_name = {case["case"]: case for case in report["cases"]}
    assert set(by_name) == {item["name"] for item in json.loads(
        open(U11_CASES_FILE, encoding="utf-8").read())["cases"]}
    magic = by_name["U11-A 四项超属性全非零（超魔攻/超魔防带率、装备项、定值项）"]
    rows = {row["field"]: row for row in magic["variants"]["速查表简写 + 全属性率"]["rows"]}
    assert rows["超魔攻"]["official"] == pytest.approx(U11A_MAGIC_ATK)
    assert rows["超魔防"]["official"] == pytest.approx(U11A_MAGIC_DEF)
    assert rows["超魔攻"]["impl"] == math.floor(U11A_MAGIC_ATK)
    assert rows["超魔防"]["difference"] == "none"
    assert rows["物攻"]["difference"] == "missing" and rows["物攻"]["impl"] is None
    speed = by_name["U11-B 速度定值/装备速度/全属性率/装备速度率（暴露 /20 前后）"]
    speed_rows = {row["field"]: row for row in speed["variants"]["实现口径对照（装备速度率已关）"]["rows"]}
    assert speed_rows["速度"]["official"] == pytest.approx(U11B_AFTER_DIVIDE)
    assert speed_rows["速度"]["impl"] == 1309
    # 用例按名称稳定排序；JSON 与 Markdown 两次运行完全一致
    assert [case["case"] for case in report["cases"]] == sorted(case["case"] for case in report["cases"])
    second = tmp_path / "run-2"
    assert panel_cli.main(["--cases", U11_CASES_FILE, "--out", str(second)]) == 0
    assert json_path.read_bytes() == (second / panel_cli.JSON_NAME).read_bytes()
    assert markdown_path.read_bytes() == (second / panel_cli.MARKDOWN_NAME).read_bytes()
    text = markdown_path.read_text(encoding="utf-8")
    assert "结构化差异项" in text and "未确认事项" in text
    # 外部用例没写 hand_expected：Markdown 明说不核对，不假装有手算列
    assert "本用例没有写手算期望" in text and "手算期望核对" not in text


def test_panel_formula_check_cli_diagnoses_incomplete_cases_without_results(tmp_path):
    out = tmp_path / "bad"
    assert panel_cli.main(["--cases", INCOMPLETE_CASES_FILE, "--out", str(out)]) == 2
    report = json.loads((out / panel_cli.JSON_NAME).read_text(encoding="utf-8"))
    assert report["summary"]["valid"] == 0 and report["summary"]["invalid_input"] == 1
    case = report["cases"][0]
    assert case["status"] == "invalid_input"
    assert case["variants"] == {} and case["implementation"] is None
    fields = {item["field"] for item in case["diagnostics"]}
    assert {"growth", "equip", "props", "stats.超魔攻种族", "gifts.超魔攻"} <= fields
    text = (out / panel_cli.MARKDOWN_NAME).read_text(encoding="utf-8")
    assert "输入诊断" in text and "stats.超魔攻种族" in text
    # 结构不对的用例文件明确报错（退出码 1），不做兜底
    broken = tmp_path / "broken.json"
    broken.write_text('{"nope": []}', encoding="utf-8")
    assert panel_cli.main(["--cases", str(broken), "--out", str(tmp_path / "broken-out")]) == 1
    assert panel_cli.main(["--cases", str(tmp_path / "没有这个文件.json"),
                           "--out", str(tmp_path / "x")]) == 1


def test_panel_formula_check_cli_falls_back_to_the_built_in_hand_cases(tmp_path):
    out = tmp_path / "builtin"
    assert panel_cli.main(["--out", str(out)]) == 0
    report = json.loads((out / panel_cli.JSON_NAME).read_text(encoding="utf-8"))
    assert report["case_source"] == "内置固定手算用例" and report["cases_file"] is None
    assert report["summary"]["cases"] == len(HAND_CASES)
    assert report["summary"]["valid"] == len(HAND_CASES)
    assert report["rounding_note"] == ROUNDING_NOTE
    assert report["unconfirmed"] == list(UNCONFIRMED_NOTES)
    assert report["report_variants"] == list(NAMED_VARIANTS)
    # 取整差异与公式级差异分开列：U11-C 在实现口径对照与速查表口径下都只算取整差异
    rounding = [item for item in report["summary"]["rounding_only"]
                if item["case"].startswith("U11-C")]
    assert [item["variant"] for item in rounding] == ["速查表简写 + 全属性率",
                                                      "实现口径对照（装备速度率已关）"]
    assert all(item["fields"] == ["速度"] for item in rounding)
    exact_case = [item for item in report["summary"]["formula_difference"]
                  if item["case"].startswith("U11-C")
                  and item["variant"] == "实现口径对照（装备速度率已关）"]
    assert exact_case == []          # 该口径下速度只是取整差异，不是公式级差异
    # 手算期望值全部对得上（工具自查，不是测试自己算的）
    assert report["summary"]["hand_expected_mismatch"] == []


def test_legacy_entry_points_stay_available():
    """旧入口（T13 已用）保持可用：VARIANT_*、isolate、evaluate、compare、official_*、DIFFERENCE_NOTES。"""
    assert VARIANT_STRICT == ("translation", {})
    assert VARIANT_AS_IMPLEMENTED == ("translation", {"all_rate": True})
    assert VARIANT_SHORTHAND == ("constants", {"all_rate": True})
    assert VARIANT_EXACT[0] == "constants" and VARIANT_EXACT[1]["equip_speed_rate"] is False
    assert list(NAMED_VARIANTS) == ["忠实翻译（严格）", "忠实翻译 + 全属性率",
                                    "速查表简写 + 全属性率", "实现口径对照（装备速度率已关）"]
    variants = isolate(CASE)
    assert list(variants) == list(NAMED_VARIANTS)
    assert variants["速查表简写 + 全属性率"]["formula_differences"] == []
    assert is_consistent(variants["速查表简写 + 全属性率"]) is True
    assert is_consistent(variants["忠实翻译（严格）"]) is False
    rows = compare(100, 1.0, STATS, GIFTS, EQUIP, PROPS)
    assert {row["field"] for row in rows} == {name for name, _impl, _formula in LEDGER}
    result = evaluate(CASE)
    assert result["case"] == CASE["name"] and result["rows"]
    assert official_speed(100, 1.0, STATS, GIFTS, EQUIP, PROPS, source="constants",
                          variants={"all_rate": True}) == pytest.approx(EXPECT_SPEED)
    assert resolve({"速度": 905.5, "生命": 1.0}, FIELDS) == {"速度": 905, "生命": 1}
    assert BASIC_ATTRIBUTES == ("物攻", "物防", "魔攻", "魔防")
    assert DIFFERENCE_NOTES["missing"].startswith("实现不产出")
    assert DIFFERENCE_NOTES["rounding"].startswith("只有取整差异")
    assert set(DIFFERENCE_NOTES) == {"none", "rounding", "formula", "missing"}
    assert SURVEY_SHORTHAND["ultra_level_term"] == 20.0
    assert BYTECODE_CONSTANTS["超攻"]["level_term"] == 30
