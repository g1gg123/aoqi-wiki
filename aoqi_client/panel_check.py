# -*- coding: utf-8 -*-
"""面板公式独立校验：官方客户端直译 vs `aoqi_client/panel.py`。

两个独立来源互相校验，不是把实现复刻一遍：
- **官方直译**（本模块的 `official_panel` / `official_speed`）：按 `.survey/面板公式.md` 的表达式
  与 `library/interfaces` 的 `CalProperty.getValue` 字节码常量写出来，与 `panel.py` 无调用关系；
- **实现**：直接调用 `aoqi_client/panel.compute_panel`。

`.survey/面板公式.md` 自身有两层内容，本模块把它们分开：
1. 「忠实翻译的表达式」表——`((0.06*3)*个体)` 这种写法，逐块指令序列里的 `pushbyte 30`；
2. 「数值常量」速查表——把 `0.06*3` 简写成 `0.18`、把超攻的 `30` 写成 `20`。

所以 `official_panel` 的 `source` 参数决定用哪一层：
- `source="translation"`：用忠实翻译的写法（`系数×3` 用作个体系数）；
- `source="constants"`：用速查表里的简写常量（个体系数 0.18、超攻 L 项 20）。

结论边界（不要越过）：
1. `panel.py` 已用背包 75/84 只精灵与服务器最终面板逐点核对过，本工具不推翻它；
2. 字节码里没有显式 floor（`convert_d` 之后没有取整指令），取整方式**未确认**；
3. 面板展示口径与服务端战斗口径是否一致**无证据**（客户端只用于展示）。
"""
import math

from .panel import ALL_RATE, compute_panel

# 客户端 CalProperty 的面板字段：实现返回这六项
FIELDS = ("生命", "速度", "超物攻", "超物防", "超魔攻", "超魔防")

# 两套口径逐项对照：官方直译里有、实现里对应哪一项（None = 实现不产出，是覆盖缺口）
LEDGER = (
    ("生命", "生命", "0.06L·种族 + (0.06×3)L·个体 + 20L + 装备 + 定值，再 ×(1+生命率)"),
    ("速度", "速度", "(0.06L·种族 + (0.06×3)L·个体 + 20L + 定值)/20 + 装备速度，再 ×(1+速度率)(1+装备速度率)"),
    ("超物攻", "超物攻", "0.12L·种族 + (0.12×3)L·个体 + 30L + 装备 + 定值，再 ×(1+超攻率)"),
    ("超物防", "超物防", "0.12L·种族 + (0.12×3)L·个体（无 30L、**无装备项**）+ 定值，再 ×(1+超防率)"),
    ("超魔攻", "超魔攻", "同超物攻，使用超魔攻输入"),
    ("超魔防", "超魔防", "同超物防，使用超魔防输入"),
    ("物攻", None, "0.04L·种族 + (0.04×3)L·个体 + 20L + 定值，再 ×(1+物攻率)"),
    ("物防", None, "0.04L·种族 + (0.04×3)L·个体（无 20L）+ 定值，再 ×(1+物防率)"),
    ("魔攻", None, "0.05L·种族 + (0.05×3)L·个体 + 20L + 定值，再 ×(1+魔攻率)"),
    ("魔防", None, "0.055L·种族 + (0.055×3)L·个体（无 20L）+ 定值，再 ×(1+魔防率)"),
    ("强化之力", "强化之力", "定值强化之力 + 装备强化之力"),
    ("抵抗之力", "抵抗之力", "定值抵抗之力 + 装备抵抗之力"),
)

# 成本属性（非超属性）：实现的面板不含这四项，作为覆盖缺口报告
BASIC_ATTRIBUTES = ("物攻", "物防", "魔攻", "魔防")

# CalProperty.getValue 字节码逐块实测的常量（反汇编见验收报告）：
# 生命/物攻/魔攻/速度 是 20L；**超攻是 30L**（pushbyte 30）；四项防御没有 L 项；
# 个体项都写成「系数 × 3」（生命 `0.06*3`、超攻 `0.12*3`）。
# `equip` 记录该块字节码里有没有 EQUIPMENTS_* 项：四项防御**都没有**，而实现的 compute_panel
# 给四项超属性都加了装备项——这是独立于「全属性率」的一处差异。
BYTECODE_CONSTANTS = {
    "生命": {"coefficient": 0.06, "level_term": 20, "equip": True},
    "物攻": {"coefficient": 0.04, "level_term": 20, "equip": True},
    "物防": {"coefficient": 0.04, "level_term": 0, "equip": False},
    "魔攻": {"coefficient": 0.05, "level_term": 20, "equip": True},
    "魔防": {"coefficient": 0.055, "level_term": 0, "equip": False},
    "超攻": {"coefficient": 0.12, "level_term": 30, "equip": True},
    "超防": {"coefficient": 0.12, "level_term": 0, "equip": False},
    "速度": {"coefficient": 0.06, "level_term": 20, "equip": True},
}

# `.survey/面板公式.md` 有两层内容，速查表层把两处简写了（逐块指令序列才是原值）：
SURVEY_SHORTHAND = {
    # 速查表把个体项统一写成 0.18；逐块指令序列是「系数×3」（超攻因此是 0.36、物攻 0.12）
    "individual_coefficient": 0.18,
    # 速查表写超攻 20·L；逐块指令序列是 pushbyte 30
    "ultra_level_term": 20.0,
}
# 直译的 EXT_SPEED 在 /20 前，装备速度在 /20 后；constants 对照层沿用实现的顺序。

# 差异分类说明（报告与测试共用同一套词）
DIFFERENCE_NOTES = {
    "none": "精确相等",
    "rounding": "只有取整差异（客户端没有显式 floor，取整方式未确认）",
    "formula": "连取整都对不上：公式级差异",
    "missing": "实现不产出该字段：覆盖缺口，不能算通过",
}


def _num(value):
    return 0.0 if value is None else float(value)


def _props(props, key):
    return _num((props or {}).get(key))


def _equip(equip, key):
    return _num((equip or {}).get(key))


def official_panel(level, growth, stats, gifts, equip, props, source="translation", variants=None):
    """官方直译的整块面板。

    source="translation"：忠实翻译层（个体系数 = 系数×3，超攻 L 项 30）；
    source="constants"：速查表层（个体系数 0.18，超攻 L 项 20）。
    variants 可再单独覆盖：all_rate（是否把全属性率并进该属性的百分比）、
    equip_speed_before_divide（装备速度是否在 /20 之前加）、equip_speed_rate（是否乘装备速度率）。
    """
    variants = dict(variants or {})
    shorthand = source == "constants"
    if shorthand:
        variants.setdefault("individual_coefficient", SURVEY_SHORTHAND["individual_coefficient"])
        variants.setdefault("ultra_level_term", SURVEY_SHORTHAND["ultra_level_term"])
    all_rate = variants.get("all_rate", False)
    # 直译：定值在 /20 之前，装备在之后；对照层采用现有实现的位置
    equip_before = variants.get("equip_speed_before_divide", False)
    extra_before = variants.get("extra_speed_before_divide", not shorthand)
    equip_rate = variants.get("equip_speed_rate", True)
    ultra_level = variants.get("ultra_level_term", 30.0)
    # 个体项：忠实翻译层是「系数×3」（超攻 0.36、物攻 0.12），速查表层统一写 0.18
    individual_default = variants.get("individual_coefficient")
    L = level * growth

    def base_of(field, coefficient, level_term, equip_term=True, individual=None, all_rate_extra=None,
                use_all_rate=True):
        individual = coefficient * 3 if individual is None else individual
        value = coefficient * L * _num(stats.get(field + "种族"))
        value += individual * _num(gifts.get(field)) * L
        value += level_term * L
        if equip_term:
            value += _equip(equip, field)
        value += _props(props, field)
        rate = _props(props, field + "率")
        if all_rate_extra is not None:
            rate += all_rate_extra
        if all_rate and use_all_rate:
            rate += _props(props, ALL_RATE)
        return value * (1 + rate)

    out = {}
    out["生命"] = base_of("生命", 0.06, 20.0, individual=individual_default)
    speed_race = 0.06 * L * _num(stats.get("速度种族"))
    speed_individual = (individual_default if individual_default is not None else 0.18) \
        * _num(gifts.get("速度")) * L
    speed_level = 20 * L
    speed_extra = _props(props, "速度")
    speed_equip = _equip(equip, "速度")
    if extra_before:
        speed_pool = speed_race + speed_individual + speed_level + speed_extra
    else:
        speed_pool = speed_race + speed_individual + speed_level
    if equip_before:
        speed = (speed_pool + speed_equip) / 20
    else:
        speed = speed_pool / 20 + speed_equip
    if not extra_before:
        speed += speed_extra
    # 速度：两套口径都不把「全属性率」并进来（实现的 compute_panel 也不并）
    speed_rate = _props(props, "速度率")
    speed *= (1 + speed_rate)
    if equip_rate:
        speed *= (1 + _equip(equip, "速度率"))
    out["速度"] = speed
    out["超物攻"] = base_of("超物攻", 0.12, ultra_level, individual=individual_default)
    out["超物防"] = base_of("超物防", 0.12, 0.0, equip_term=shorthand, individual=individual_default)
    out["超魔攻"] = base_of("超魔攻", 0.12, ultra_level, individual=individual_default)
    out["超魔防"] = base_of("超魔防", 0.12, 0.0, equip_term=shorthand, individual=individual_default)
    out["物攻"] = base_of("物攻", 0.04, 20.0, individual=individual_default)
    out["物防"] = base_of("物防", 0.04, 0.0, equip_term=shorthand, individual=individual_default)
    out["魔攻"] = base_of("魔攻", 0.05, 20.0, individual=individual_default)
    out["魔防"] = base_of("魔防", 0.055, 0.0, equip_term=shorthand, individual=individual_default)
    out["强化之力"] = _props(props, "强化之力") + _props(props, "强化之力装备")
    out["抵抗之力"] = _props(props, "抵抗之力") + _props(props, "抵抗之力装备")
    return out


def official_speed(level, growth, stats, gifts, equip, props, **variants):
    """只算速度的便捷入口（参数同 official_panel）。"""
    return official_panel(level, growth, stats, gifts, equip, props, **variants)["速度"]


def resolve(panel, fields):
    """把官方直译的面板换算成「实现会产出的六项」：只对实现返回的字段取整。

    取整方式在客户端里**未确认**（字节码 `convert_d` 之后没有 floor），这里只提供一个可重跑的
    展示口径，不声称它就是官方行为。
    """
    return {field: math.floor(panel[field]) for field in fields if field in panel}


def compare(level, growth, stats, gifts, equip, props, variant=None):
    """逐字段比较官方直译与实现，返回差异行。

    variant 是 (source, variants) 二元组；缺省用「忠实翻译 + 全属性率」。
    difference 取值见 DIFFERENCE_NOTES。
    """
    source, variants = variant or ("translation", {"all_rate": True})
    official = official_panel(level, growth, stats, gifts, equip, props, source, variants)
    panel = compute_panel(level, growth, stats, gifts, equip, props)
    rows = []
    for official_name, impl_name, _formula in LEDGER:
        value = official[official_name]
        floor = math.floor(value)
        got = panel.get(impl_name) if impl_name else None
        if impl_name is None or got is None:
            difference = "missing"
        elif abs(got - value) < 1e-9:
            difference = "none"
        elif floor == got:
            difference = "rounding"
        else:
            difference = "formula"
        rows.append({"field": official_name, "impl_field": impl_name,
                     "official": value, "official_floor": floor, "impl": got,
                     "difference": difference,
                     "delta": None if got is None else got - value,
                     "official_formula": _formula})
    return rows


def evaluate(case, variant=None):
    """对一组输入跑 compare，汇总公式级差异与覆盖缺口。"""
    source, variants = variant or ("translation", {"all_rate": True})
    rows = compare(case["level"], case["growth"], case["stats"], case["gifts"],
                   case.get("equip") or {}, case.get("props") or {}, (source, variants))
    return {"case": case.get("name"), "source": source, "variants": dict(variants), "rows": rows,
            "formula_differences": [r["field"] for r in rows if r["difference"] == "formula"],
            "rounding_only": [r["field"] for r in rows if r["difference"] == "rounding"],
            "uncovered": [r["field"] for r in rows if r["difference"] == "missing"]}


# 三种口径下的官方模型：用来逐项定位差异，而不是一句「全部对不上」
VARIANT_STRICT = ("translation", {})                                   # 完全照忠实翻译
VARIANT_AS_IMPLEMENTED = ("translation", {"all_rate": True})            # 翻译 + 全属性率
VARIANT_SHORTHAND = ("constants", {"all_rate": True})                   # 速查表简写 + 全属性率
# 逐项把可确定的写法都改成实现口径：个体 0.18、超攻 20L（都是速查表写法）、不乘装备速度率。
# 剩下真正对不上的只有速度里的定值项位置与超攻/超防的 L 项。
VARIANT_EXACT = ("constants", {"all_rate": True, "individual_coefficient": 0.18,
                                 "ultra_level_term": 20.0, "equip_speed_rate": False})


def isolate(case):
    """用四组口径逐项定位差异：哪一组能让全部四字段都对上实现。"""
    return {
        "忠实翻译（严格）": evaluate(case, VARIANT_STRICT),
        "忠实翻译 + 全属性率": evaluate(case, VARIANT_AS_IMPLEMENTED),
        "速查表简写 + 全属性率": evaluate(case, VARIANT_SHORTHAND),
        "实现口径对照（装备速度率已关）": evaluate(case, VARIANT_EXACT),
    }


def is_consistent(result):
    """该口径下是否没有公式级差异（取整差异不算：客户端取整方式未确认）。"""
    return not result["formula_differences"]
