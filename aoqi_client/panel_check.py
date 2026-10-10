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

**来源标注**（原始表达式 / 速查表 / 实现三者分清）：
`source="constants"` 是为了对齐实现而设的**实现对照假设**，不是「官方验证通过」。
`SOURCE_LAYERS` / `source_info()` 写明每一层的依据与该层做了哪些假设；
`compare()` / `evaluate()` 的每一行都带 `official_source` / `official_formula` / `basis` / `assumption`；
`LEDGER_TERMS` / `ledger_rows()` 把 30L/20L、装备项、全属性率、防御装备、除法前后
逐项写成结构化差异项，并逐条标明「已确认 / 未确认」。

用例与输入诊断：
`validate_case()` 只检查必填条件并点名字段，缺条件时**不生成结果、不用默认值顶替**；
`case_report()` 汇总一组用例的各口径差异与手算期望；`HAND_CASES` 是内置固定手算用例。

结论边界（不要越过）：
1. `panel.py` 已用背包 75/84 只精灵与服务器最终面板逐点核对过，本工具不推翻它；
2. 字节码里没有显式 floor（`convert_d` 之后没有取整指令），取整方式**未确认**；
3. 面板展示口径与服务端战斗口径是否一致**无证据**（客户端只用于展示）；
4. 缺条件的用例只给输入诊断，不生成任何看起来相等的默认假数据。
"""
import copy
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

# ---------------------------------------------------------------------------
# 一、来源分层：原始表达式 / 速查表 / 实现三者分清
# ---------------------------------------------------------------------------
SOURCE_TRANSLATION = "translation"
SOURCE_CONSTANTS = "constants"

# 每一层的依据与假设。**两层的 official_verified 都是 False**：
# translation 是官方文件里的原始表达式，但没有服务端旁证；constants 只是实现对照假设。
SOURCE_LAYERS = {
    SOURCE_TRANSLATION: {
        "key": SOURCE_TRANSLATION,
        "layer": "原始表达式（逐块指令序列）",
        "label": "官方直译（.survey/面板公式.md 的忠实翻译层）",
        "basis": ".survey/面板公式.md 的逐块指令序列 + library/interfaces 的 "
                 "CalProperty.getValue 字节码常量（个体「系数×3」、超攻 pushbyte 30）",
        "assumption": "不并入全属性率；装备速度率乘区默认打开；四项防御按字节码不带装备项",
        "official_verified": False,
        "implementation_assumption": False,
    },
    SOURCE_CONSTANTS: {
        "key": SOURCE_CONSTANTS,
        "layer": "速查表（数值常量简写）",
        "label": "速查表简写层（实现对照假设）",
        "basis": ".survey/面板公式.md 的「数值常量」速查表（个体统一 0.18、超攻 L 项 20·L）",
        "assumption": "用速查表写法对齐 aoqi_client/panel.py：个体 0.18、超攻 20L、"
                      "防御保留装备项、定值速度加在 /20 之后；"
                      "这是实现对照假设，不是官方验证通过",
        "official_verified": False,
        "implementation_assumption": True,
    },
}


def source_info(source):
    """某一层的来源与依据。未知层名不替它编依据：原样标出并说明没有依据。"""
    info = SOURCE_LAYERS.get(source)
    if info:
        return dict(info)
    return {"key": source, "layer": "未知来源层", "label": "未知来源层：%r" % (source,),
            "basis": None,
            "assumption": "该层名不在 SOURCE_LAYERS 里，没有可引用的公式依据",
            "official_verified": False, "implementation_assumption": False}


# ---------------------------------------------------------------------------
# 二、结构化差异项：30L/20L、装备项、全属性率、防御装备、除法前后、已确认 / 未确认
# ---------------------------------------------------------------------------
TERM_CONFIRMED = "已确认"
TERM_UNCONFIRMED = "未确认"
# LEDGER_TERMS 每行的四类结构字段（外加逐条确认状态）
TERM_KEYS = ("level_term", "equip_term", "rate_scope", "divide_position")


def _term(item, status, note):
    """一条结构化差异项：项目、确认状态、说明。"""
    return {"item": item, "status": status, "note": note}


def _all_rate_term():
    """全属性率的适用范围：实现口径，未确认。"""
    return _term("全属性率并入该属性", TERM_UNCONFIRMED,
                 "实现口径（背包 75/84 只核对支持）；客户端直译只乘该属性自己的 PERCENT_，"
                 "属口径差异而非谁算错")


def _uncovered_term():
    """成本属性：实现不产出，覆盖缺口。"""
    return _term("实现是否产出该字段", TERM_UNCONFIRMED,
                 "compute_panel 只产出六项面板 + 强化/抵抗之力，不含成本属性："
                 "覆盖缺口，不能算通过")


LEDGER_TERMS = {
    "生命": {
        "level_term": "20L（字节码 pushbyte 20、速查表 20·L、实现 20L）",
        "equip_term": "有装备项（源兽神觉等装备生命），三边一致",
        "rate_scope": "官方直译只乘生命率；实现额外并入全属性率",
        "divide_position": "不涉及除法",
        "term_status": [
            _term("20L 等级项", TERM_CONFIRMED, "字节码、速查表与实现都是 20L"),
            _all_rate_term(),
        ],
    },
    "速度": {
        "level_term": "20L（字节码、速查表与实现一致）",
        "equip_term": "有装备速度项；实现与速查表加在 /20 之后",
        "rate_scope": "×(1+速度率)；字节码末尾另有 ×(1+装备速度率)，实现没有这个输入；"
                      "全属性率三边都不并入速度",
        "divide_position": "基础项（种族 + 个体 + 20L）先 /20，再加装备速度与定值速度（实现口径）；"
                           "字节码把定值速度加在 /20 之前",
        "term_status": [
            _term("除数 20", TERM_CONFIRMED, "字节码、速查表与实现都用 20"),
            _term("定值速度在 /20 之前还是之后", TERM_UNCONFIRMED,
                  "字节码加在除前，实现加在除后；U11-B 用例专门把这段差暴露出来"),
            _term("装备速度率乘区", TERM_UNCONFIRMED,
                  "字节码有 ×(1+EQUIPMENTS_SPEED_RATE)，面板输入里没有该字段，实现也没有这一乘区"),
            _term("全属性率不进速度", TERM_UNCONFIRMED, "实现与直译都不并入；是否官方行为没有旁证"),
        ],
    },
    "超物攻": {
        "level_term": "实现与速查表 20L；字节码直译 30L（pushbyte 30）",
        "equip_term": "有装备项，三边一致",
        "rate_scope": "官方直译只乘超物攻率；实现额外并入全属性率",
        "divide_position": "不涉及除法",
        "term_status": [
            _term("超攻 L 项 30L / 20L", TERM_UNCONFIRMED,
                  "字节码 pushbyte 30 与同一文件速查表的 20·L 矛盾；实现用速查表的 20L"),
            _all_rate_term(),
        ],
    },
    "超物防": {
        "level_term": "没有 L 项（字节码、速查表与实现一致）",
        "equip_term": "实现给超物防加了装备项；字节码超防块没有 EQUIPMENTS_ 项",
        "rate_scope": "官方直译只乘超物防率；实现额外并入全属性率",
        "divide_position": "不涉及除法",
        "term_status": [
            _term("防御没有 L 项", TERM_CONFIRMED, "字节码、速查表与实现三边一致"),
            _term("防御装备项", TERM_UNCONFIRMED,
                  "字节码防御块没有 EQUIPMENTS_ 项，实现给四项超属性都加了装备项"),
            _all_rate_term(),
        ],
    },
    "超魔攻": {
        "level_term": "实现与速查表 20L；字节码直译 30L（pushbyte 30）",
        "equip_term": "有装备项，三边一致",
        "rate_scope": "官方直译只乘超魔攻率；实现额外并入全属性率",
        "divide_position": "不涉及除法",
        "term_status": [
            _term("超攻 L 项 30L / 20L", TERM_UNCONFIRMED,
                  "与超物攻同一条：字节码 30L、速查表与实现 20L"),
            _all_rate_term(),
        ],
    },
    "超魔防": {
        "level_term": "没有 L 项（字节码、速查表与实现一致）",
        "equip_term": "实现给超魔防加了装备项；字节码超防块没有 EQUIPMENTS_ 项",
        "rate_scope": "官方直译只乘超魔防率；实现额外并入全属性率",
        "divide_position": "不涉及除法",
        "term_status": [
            _term("防御没有 L 项", TERM_CONFIRMED, "字节码、速查表与实现三边一致"),
            _term("防御装备项", TERM_UNCONFIRMED,
                  "与超物防同一条：字节码防御块没有 EQUIPMENTS_ 项，实现有"),
            _all_rate_term(),
        ],
    },
    "物攻": {
        "level_term": "0.04L·种族 + 0.12L·个体 + 20L",
        "equip_term": "官方直译有装备项；实现不产出该字段",
        "rate_scope": "官方直译只乘物攻率（实现不产出）",
        "divide_position": "不涉及除法",
        "term_status": [_uncovered_term()],
    },
    "物防": {
        "level_term": "0.04L·种族 + 0.12L·个体（无 20L）",
        "equip_term": "官方直译的防御块没有装备项；实现不产出该字段",
        "rate_scope": "官方直译只乘物防率（实现不产出）",
        "divide_position": "不涉及除法",
        "term_status": [_uncovered_term()],
    },
    "魔攻": {
        "level_term": "0.05L·种族 + 0.15L·个体 + 20L",
        "equip_term": "官方直译有装备项；实现不产出该字段",
        "rate_scope": "官方直译只乘魔攻率（实现不产出）",
        "divide_position": "不涉及除法",
        "term_status": [_uncovered_term()],
    },
    "魔防": {
        "level_term": "0.055L·种族 + 0.165L·个体（无 20L）",
        "equip_term": "官方直译的防御块没有装备项；实现不产出该字段",
        "rate_scope": "官方直译只乘魔防率（实现不产出）",
        "divide_position": "不涉及除法",
        "term_status": [_uncovered_term()],
    },
    "强化之力": {
        "level_term": "无等级项",
        "equip_term": "有装备项（强化之力装备）",
        "rate_scope": "没有百分比乘区",
        "divide_position": "不涉及除法",
        "term_status": [
            _term("= 定值 + 装备后向下取整", TERM_CONFIRMED,
                  "progression 的「强化之力 = floor(定值 + 装备)」与实现一致"),
        ],
    },
    "抵抗之力": {
        "level_term": "无等级项",
        "equip_term": "有装备项（抵抗之力装备）",
        "rate_scope": "没有百分比乘区",
        "divide_position": "不涉及除法",
        "term_status": [
            _term("= 定值 + 装备后向下取整", TERM_CONFIRMED,
                  "progression 的「抵抗之力 = floor(定值 + 装备)」与实现一致"),
        ],
    },
}


def ledger_rows():
    """把 LEDGER 与 LEDGER_TERMS 合并成结构化差异项（顺序稳定、可序列化）。

    每行：field / impl_field / official_formula / level_term / equip_term / rate_scope /
    divide_position / term_status / unconfirmed_terms / covered_by_implementation。
    """
    rows = []
    for field, impl_name, formula in LEDGER:
        terms = LEDGER_TERMS.get(field) or {}
        status = [dict(item) for item in terms.get("term_status", ())]
        row = {"field": field, "impl_field": impl_name, "official_formula": formula,
               "covered_by_implementation": impl_name is not None,
               "term_status": status,
               "unconfirmed_terms": [item["item"] for item in status
                                     if item["status"] == TERM_UNCONFIRMED]}
        for key in TERM_KEYS:
            row[key] = terms.get(key)
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# 三、差异分类与未确认说明
# ---------------------------------------------------------------------------
# 差异分类说明（报告与测试共用同一套词）
DIFFERENCE_NOTES = {
    "none": "精确相等",
    "rounding": "只有取整差异（客户端没有显式 floor，取整方式未确认）",
    "formula": "连取整都对不上：公式级差异",
    "missing": "实现不产出该字段：覆盖缺口，不能算通过",
}

# 取整差异单独列：这一条必须原样保留，不许为了「看起来相等」改取整口径
ROUNDING_NOTE = ("客户端字节码里没有显式 floor（convert_d 之后没有取整指令），取整方式未确认；"
                 "本工具只把 floor 当作可重跑的展示口径，不声称它就是官方行为，"
                 "也不为了让两边相等而改取整方式")

UNCONFIRMED_NOTES = (
    ROUNDING_NOTE,
    "面板展示口径与服务端战斗口径是否一致无证据（客户端只用于展示）；"
    "养成边界（装备项算不算进四项防御、全属性率并进哪些属性）随之未确认",
    "`.survey/面板公式.md` 的速查表把个体系数写成 0.18、超攻 L 项写成 20，"
    "与同一文件的逐块指令序列（系数×3、pushbyte 30）矛盾；实现用的是速查表口径",
    "source='constants'（速查表简写层）是为对齐实现而设的实现对照假设，"
    "不是官方验证通过；它只在「速查表写法与实现相互一致」的意义上成立",
    "超防/物防/魔防的装备项：字节码防御块没有 EQUIPMENTS_ 项，实现给四项超属性都加了装备项，"
    "两边未对齐，哪一个是官方行为未确认",
    "速度的定值项位置：字节码把 EXT_SPEED 加在 /20 之前，速查表与实现都加在除后，"
    "哪一个是官方最终行为未确认",
    "装备速度率乘区 ×(1+装备速度率)：字节码有，面板输入里没有该字段，实现也没有这一乘区",
    "全属性率的适用范围：实现并入生命与超攻/超防的百分比，客户端直译不并入；"
    "属口径差异，未确认",
    "成本属性（物攻/物防/魔攻/魔防）：实现不产出，只能列成覆盖缺口，不能算通过",
)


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
    equip_speed_before_divide（装备速度是否在 /20 之前加）、equip_speed_rate（是否乘装备速度率）、
    extra_speed_before_divide（定值速度是否在 /20 之前加）、
    individual_coefficient（个体系数）、ultra_level_term（超攻 L 项）、
    defence_equip_term（四次防御是否带装备项，缺省跟随 source）。
    """
    variants = dict(variants or {})
    shorthand = source == SOURCE_CONSTANTS
    if shorthand:
        variants.setdefault("individual_coefficient", SURVEY_SHORTHAND["individual_coefficient"])
        variants.setdefault("ultra_level_term", SURVEY_SHORTHAND["ultra_level_term"])
    all_rate = variants.get("all_rate", False)
    # 直译：定值在 /20 之前，装备在之后；对照层采用现有实现的位置
    equip_before = variants.get("equip_speed_before_divide", False)
    extra_before = variants.get("extra_speed_before_divide", not shorthand)
    equip_rate = variants.get("equip_speed_rate", True)
    ultra_level = variants.get("ultra_level_term", 30.0)
    # 防御装备项：字节码的防御块没有 EQUIPMENTS_；速查表写法与实现都保留
    defence_equip = variants.get("defence_equip_term", shorthand)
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
    out["超物防"] = base_of("超物防", 0.12, 0.0, equip_term=defence_equip, individual=individual_default)
    out["超魔攻"] = base_of("超魔攻", 0.12, ultra_level, individual=individual_default)
    out["超魔防"] = base_of("超魔防", 0.12, 0.0, equip_term=defence_equip, individual=individual_default)
    out["物攻"] = base_of("物攻", 0.04, 20.0, individual=individual_default)
    out["物防"] = base_of("物防", 0.04, 0.0, equip_term=defence_equip, individual=individual_default)
    out["魔攻"] = base_of("魔攻", 0.05, 20.0, individual=individual_default)
    out["魔防"] = base_of("魔防", 0.055, 0.0, equip_term=defence_equip, individual=individual_default)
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
    每行都带来源与依据：`official_source`（哪一层）、`source_label`、`source_layer`、
    `official_formula`（官方式子）、`basis`（公式依据）、`assumption`（该层做了哪些假设）；
    另带 LEDGER_TERMS 的结构化差异项 `level_term` / `equip_term` / `rate_scope` /
    `divide_position` / `term_status` / `unconfirmed_terms`，
    以及 `official_verified`（两层都是 False）与 `implementation_assumption`
    （只有 constants 层为 True）。
    difference 取值见 DIFFERENCE_NOTES。
    """
    source, variants = variant or (SOURCE_TRANSLATION, {"all_rate": True})
    info = source_info(source)
    official = official_panel(level, growth, stats, gifts, equip, props, source, variants)
    panel = compute_panel(level, growth, stats, gifts, equip, props)
    rows = []
    for official_name, impl_name, formula in LEDGER:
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
        terms = LEDGER_TERMS.get(official_name) or {}
        term_status = [dict(item) for item in terms.get("term_status", ())]
        row = {"field": official_name, "impl_field": impl_name,
               "official": value, "official_floor": floor, "impl": got,
               "difference": difference,
               "delta": None if got is None else got - value,
               "official_formula": formula,
               "official_source": source, "source_label": info["label"],
               "source_layer": info["layer"],
               "basis": info["basis"], "assumption": info["assumption"],
               "official_verified": info["official_verified"],
               "implementation_assumption": info["implementation_assumption"],
               "term_status": term_status,
               "unconfirmed_terms": [item["item"] for item in term_status
                                     if item["status"] == TERM_UNCONFIRMED]}
        for key in TERM_KEYS:
            row[key] = terms.get(key)
        rows.append(row)
    return rows


def case_inputs(case):
    """把用例的输入条件整理成可序列化的一份（只抄给定值，不补默认值）。"""
    case = case if isinstance(case, dict) else {}
    inputs = {"level": case.get("level"), "growth": case.get("growth")}
    for field in ("stats", "gifts", "equip", "props"):
        value = case.get(field)
        # 非对象原值已写入输入诊断；展示层仍需要对象，且无效用例不会参与计算。
        inputs[field] = dict(value) if isinstance(value, dict) else {}
    return inputs


def evaluate(case, variant=None):
    """对一组输入跑 compare，汇总公式级差异、覆盖缺口与用例条件。

    `inputs` 是这组用例的 level / growth / 种族 / 个体 / equip / props，
    `variants` 是这一层的倍率条件；来源与依据见 `official_source` / `basis` / `assumption`。
    缺条件的用例请先过 `validate_case`（本函数要求条件齐全，否则会直接报 KeyError）。
    """
    source, variants = variant or (SOURCE_TRANSLATION, {"all_rate": True})
    rows = compare(case["level"], case["growth"], case["stats"], case["gifts"],
                   case.get("equip") or {}, case.get("props") or {}, (source, variants))
    info = source_info(source)
    return {"case": case.get("name"), "official_source": source, "source_label": info["label"],
            "source_layer": info["layer"], "basis": info["basis"],
            "assumption": info["assumption"], "official_verified": info["official_verified"],
            "implementation_assumption": info["implementation_assumption"],
            "variants": dict(variants), "inputs": case_inputs(case), "rows": rows,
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

# 报告里的口径名 → 二元组（顺序即报告顺序，稳定）
NAMED_VARIANTS = {
    "忠实翻译（严格）": VARIANT_STRICT,
    "忠实翻译 + 全属性率": VARIANT_AS_IMPLEMENTED,
    "速查表简写 + 全属性率": VARIANT_SHORTHAND,
    "实现口径对照（装备速度率已关）": VARIANT_EXACT,
}
# 口径声明顺序（汇总时按它排序，保证输出稳定）
VARIANT_ORDER = tuple(NAMED_VARIANTS)


def _variant_sort_key(name):
    return (VARIANT_ORDER.index(name) if name in VARIANT_ORDER else len(VARIANT_ORDER), name)


def isolate(case):
    """用四组口径逐项定位差异：哪一组能让全部四字段都对上实现。"""
    return {name: evaluate(case, NAMED_VARIANTS[name]) for name in NAMED_VARIANTS}


def is_consistent(result):
    """该口径下是否没有公式级差异（取整差异不算：客户端取整方式未确认）。"""
    return not result["formula_differences"]


# ---------------------------------------------------------------------------
# 四、用例必填条件与输入诊断（U12：缺条件只报诊断，绝不生成默认假数据）
# ---------------------------------------------------------------------------
# 用例顶层必填字段：equip/props 必须出现（可以是空对象 {}）。
# 把「没写 equip」当成「没有装备」会让两侧缺同一项、结果假性相等，所以按必填缺失处理。
REQUIRED_CASE_FIELDS = ("level", "growth", "stats", "gifts", "equip", "props")
# stats/gifts 必须给全的属性：六项面板属性 + 四项成本属性（成本属性也要逐项列账）
CASE_STAT_KEYS = ("生命种族", "速度种族", "超物攻种族", "超物防种族", "超魔攻种族", "超魔防种族",
                  "物攻种族", "物防种族", "魔攻种族", "魔防种族")
CASE_GIFT_KEYS = ("生命", "速度", "超物攻", "超物防", "超魔攻", "超魔防",
                  "物攻", "物防", "魔攻", "魔防")


def _positive_number_problem(field, value):
    """等级/成长这类必须为正的数值输入；能用时返回 None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "%s 必须是数值，实际是 %r" % (field, value)
    if not math.isfinite(float(value)):
        return "%s 不是有限数值：%r" % (field, value)
    if float(value) <= 0:
        return "%s 必须大于 0，实际是 %r" % (field, value)
    return None


def _attribute_problem(field, value):
    """属性数值：0 合法（表示该项没有加成），但必须是有限数。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "%s 必须是数值（0 表示该项没有加成），实际是 %r" % (field, value)
    if not math.isfinite(float(value)):
        return "%s 不是有限数值：%r" % (field, value)
    return None


def validate_case(case, index=0):
    """检查一组用例的必填条件，返回输入诊断。

    返回 {"name", "status", "diagnostics", "input_warnings"}；
    status 只有 "ok" 时才允许生成结果。缺条件时**不替用户补默认值**——
    那会产出看起来相等、实际上没有输入的假结果。
    """
    diagnostics = []
    warnings = []
    if not isinstance(case, dict):
        return {"name": "用例 #%d（不是对象）" % (index + 1), "status": "invalid_input",
                "diagnostics": [{"field": "<用例>",
                                 "reason": "用例必须是 JSON 对象，实际是 %s，读不到任何条件"
                                           % type(case).__name__}],
                "input_warnings": []}
    name = case.get("name")
    if not name or not isinstance(name, str):
        name = "未命名用例 #%d" % (index + 1)
        warnings.append({"field": "name",
                         "reason": "缺 name：按序号生成标签 %r；标签不参与任何公式计算" % name})
    for field in REQUIRED_CASE_FIELDS:
        if field not in case or case[field] is None:
            extra = "（可以是空对象 {}，但不能不写）" if field in ("equip", "props") else ""
            diagnostics.append({"field": field,
                                "reason": "缺必填条件 %s%s：没有它就推不出面板，"
                                          "工具不会用默认值代替" % (field, extra)})
    for field in ("level", "growth"):
        if case.get(field) is not None:
            problem = _positive_number_problem(field, case[field])
            if problem:
                diagnostics.append({"field": field, "reason": problem})
    for group_name, keys in (("stats", CASE_STAT_KEYS), ("gifts", CASE_GIFT_KEYS)):
        group = case.get(group_name)
        if group is None:
            continue                      # 整个对象缺失已在必填里报过，不重复报
        if not isinstance(group, dict):
            diagnostics.append({"field": group_name,
                                "reason": "%s 必须是「属性名 → 数值」的对象，实际是 %s"
                                          % (group_name, type(group).__name__)})
            continue
        for key in keys:
            path = "%s.%s" % (group_name, key)
            if key not in group:
                diagnostics.append({"field": path,
                                    "reason": "缺 %s：该项的面板输入没有给出，工具不会用 0 顶替"
                                              % path})
                continue
            problem = _attribute_problem(path, group[key])
            if problem:
                diagnostics.append({"field": path, "reason": problem})
    for group_name in ("equip", "props"):
        group = case.get(group_name)
        if group is None:
            continue
        if not isinstance(group, dict):
            diagnostics.append({"field": group_name,
                                "reason": "%s 必须是「属性名 → 数值」的对象（可以是空对象 {}），"
                                          "实际是 %s" % (group_name, type(group).__name__)})
            continue
        for key in sorted(group):
            problem = _attribute_problem("%s.%s" % (group_name, key), group[key])
            if problem:
                diagnostics.append({"field": "%s.%s" % (group_name, key), "reason": problem})
    return {"name": name, "status": "invalid_input" if diagnostics else "ok",
            "diagnostics": diagnostics, "input_warnings": warnings}


def _field_order(names):
    """按 LEDGER 顺序排字段，LEDGER 之外的字段按名称追加，保证输出稳定。"""
    known = [field for field, _impl, _formula in LEDGER if field in names]
    rest = sorted(name for name in names if name not in known)
    return known + rest


def hand_expected_check(case):
    """核对用例里写下的手算期望值与官方直译；用例没写手算期望时返回 None。

    手算期望值由人按式子算出（写在 `hand_expected.fields` 里，`formulas` 记算式），
    不来自 `compute_panel` 的输出。
    """
    expected = case.get("hand_expected")
    if not expected:
        return None
    variant_name = expected.get("variant")
    if variant_name not in NAMED_VARIANTS:
        raise ValueError("手算期望用的是未知口径 %r，可用：%s"
                         % (variant_name, "、".join(NAMED_VARIANTS)))
    source, variants = NAMED_VARIANTS[variant_name]
    official = official_panel(case["level"], case["growth"], case["stats"], case["gifts"],
                              case.get("equip") or {}, case.get("props") or {}, source, variants)
    fields = expected.get("fields") or {}
    formulas = expected.get("formulas") or {}
    rows = []
    for field in _field_order(fields):
        want = float(fields[field])
        got = official.get(field)
        rows.append({"field": field, "hand_expected": want, "official": got,
                     "matches": got is not None and abs(got - want) < 1e-9,
                     "formula": formulas.get(field)})
    return {"variant": variant_name, "rows": rows,
            "mismatched": [row["field"] for row in rows if not row["matches"]]}


def case_report(case, variant_names=None):
    """一组用例的完整可序列化报告：输入条件、各口径逐字段差异、手算期望核对。

    输入不合格时只留诊断：`status="invalid_input"`、`variants` 为空、
    `official`/`implementation` 为 None，不生成任何结果。
    """
    check = validate_case(case)
    report = {"case": check["name"], "status": check["status"],
              "diagnostics": check["diagnostics"], "input_warnings": check["input_warnings"],
              "inputs": case_inputs(case), "variants": {}, "implementation": None,
              "hand_expected": None}
    if check["status"] != "ok":
        return report
    names = list(variant_names) if variant_names else list(NAMED_VARIANTS)
    unknown = [name for name in names if name not in NAMED_VARIANTS]
    if unknown:
        raise ValueError("未知口径 %s，可用：%s" % ("、".join(unknown), "、".join(NAMED_VARIANTS)))
    report["variants"] = {name: evaluate(case, NAMED_VARIANTS[name]) for name in names}
    report["implementation"] = compute_panel(case["level"], case["growth"], case["stats"],
                                             case["gifts"], case.get("equip") or {},
                                             case.get("props") or {})
    report["hand_expected"] = hand_expected_check(case)
    return report


def report_summary(reports):
    """汇总多组用例：哪几组公式级差异、哪几组只有取整差异、覆盖缺口与输入诊断。

    列表按「用例名 → 口径声明顺序」排，输出稳定。
    """
    summary = {"cases": len(reports), "valid": 0, "invalid_input": 0,
               "formula_difference": [], "rounding_only": [],
               "uncovered_fields": list(BASIC_ATTRIBUTES),
               "hand_expected_mismatch": [], "diagnostics": []}
    for report in reports:
        if report["status"] != "ok":
            summary["invalid_input"] += 1
            summary["diagnostics"].append({"case": report["case"],
                                           "items": list(report["diagnostics"])})
            continue
        summary["valid"] += 1
        for variant in sorted(report["variants"], key=_variant_sort_key):
            item = report["variants"][variant]
            if item["formula_differences"]:
                summary["formula_difference"].append({"case": report["case"], "variant": variant,
                                                      "fields": list(item["formula_differences"])})
            if item["rounding_only"]:
                summary["rounding_only"].append({"case": report["case"], "variant": variant,
                                                 "fields": list(item["rounding_only"])})
        check = report.get("hand_expected")
        if check and check["mismatched"]:
            summary["hand_expected_mismatch"].append({"case": report["case"],
                                                      "variant": check["variant"],
                                                      "fields": list(check["mismatched"])})
    return summary


# ---------------------------------------------------------------------------
# 五、内置固定手算用例（L = 等级 × 成长 = 100，输入取整数便于笔算）
# ---------------------------------------------------------------------------
# hand_expected.fields 是人工手算值（口径写在 variant 里），逐项算式写在 formulas 里；
# 这些数不来自 compute_panel 的输出。
_BASELINE_CASE = {
    "name": "内置基线 L=100（超魔攻/超魔防输入全为 0，只验证物理四项）",
    "level": 100, "growth": 1.0,
    "stats": {"生命种族": 1000, "速度种族": 1000, "超物攻种族": 1000, "超物防种族": 1000,
              "超魔攻种族": 0, "超魔防种族": 0,
              "物攻种族": 1000, "物防种族": 1000, "魔攻种族": 1000, "魔防种族": 1000},
    "gifts": {"生命": 100, "速度": 100, "超物攻": 100, "超物防": 100, "超魔攻": 0, "超魔防": 0,
              "物攻": 100, "物防": 100, "魔攻": 100, "魔防": 100},
    "equip": {"生命": 5000, "速度": 400, "超物攻": 6000, "超物防": 7000, "超魔攻": 0, "超魔防": 0,
              "物攻": 1000, "物防": 2000, "魔攻": 3000, "魔防": 4000},
    "props": {"生命": 8000, "生命率": 0.20, "速度": 300, "速度率": 0.10,
              "超物攻": 9000, "超物攻率": 0.30, "超物防": 10000, "超物防率": 0.25,
              "超魔攻": 0, "超魔攻率": 0.0, "超魔防": 0, "超魔防率": 0.0,
              "全属性率": 0.10, "强化之力": 120, "强化之力装备": 60,
              "抵抗之力": 80, "抵抗之力装备": 40},
    "hand_expected": {
        "variant": "速查表简写 + 全属性率",
        "fields": {"生命": 29640.0, "速度": 1309.0, "超物攻": 43120.0, "超物防": 41580.0,
                   "超魔攻": 2200.0, "超魔防": 0.0, "物攻": 9680.0, "物防": 8580.0,
                   "魔攻": 12980.0, "魔防": 12430.0, "强化之力": 180.0, "抵抗之力": 120.0},
        "formulas": {
            "生命": "(0.06·100·1000 + 0.18·100·100 + 20·100 + 5000 + 8000)×(1+0.20+0.10)",
            "速度": "((6000+1800+2000)/20 + 400 + 300)×(1+0.10)",
            "超物攻": "(0.12·100·1000 + 1800 + 2000 + 6000 + 9000)×1.40",
            "超物防": "(12000 + 1800 + 7000 + 10000)×1.35",
            "超魔攻": "(0 + 0 + 2000 + 0 + 0)×(1+0+0.10)：该项输入全为 0，旧固定用例没验证到超魔攻",
            "超魔防": "(0 + 0 + 0 + 0)×1.10：同上",
            "物攻": "(4000 + 1800 + 2000 + 1000)×1.10",
            "物防": "(4000 + 1800 + 2000)×1.10",
            "魔攻": "(5000 + 1800 + 2000 + 3000)×1.10",
            "魔防": "(5500 + 1800 + 4000)×1.10",
            "强化之力": "120 + 60", "抵抗之力": "80 + 40",
        },
    },
}

# U11-A：四项超属性全非零，超魔攻/超魔防带自己的率、装备项与定值项
_CASE_ULTRA_MAGIC = {
    "name": "U11-A 四项超属性全非零（超魔攻/超魔防带率、装备项、定值项）",
    "level": 100, "growth": 1.0,
    "stats": {"生命种族": 1000, "速度种族": 1000, "超物攻种族": 1000, "超物防种族": 1000,
              "超魔攻种族": 1200, "超魔防种族": 800,
              "物攻种族": 1000, "物防种族": 1000, "魔攻种族": 1000, "魔防种族": 1000},
    "gifts": {"生命": 100, "速度": 100, "超物攻": 100, "超物防": 100, "超魔攻": 120, "超魔防": 80,
              "物攻": 100, "物防": 100, "魔攻": 100, "魔防": 100},
    "equip": {"生命": 5000, "速度": 400, "超物攻": 6000, "超物防": 7000, "超魔攻": 5000,
              "超魔防": 4000, "物攻": 1000, "物防": 2000, "魔攻": 3000, "魔防": 4000},
    "props": {"生命": 8000, "生命率": 0.20, "速度": 300, "速度率": 0.10,
              "超物攻": 9000, "超物攻率": 0.30, "超物防": 10000, "超物防率": 0.25,
              "超魔攻": 8000, "超魔攻率": 0.20, "超魔防": 6000, "超魔防率": 0.15,
              "全属性率": 0.10, "强化之力": 120, "强化之力装备": 60,
              "抵抗之力": 80, "抵抗之力装备": 40},
    "hand_expected": {
        "variant": "速查表简写 + 全属性率",
        "fields": {"生命": 29640.0, "速度": 1309.0, "超物攻": 43120.0, "超物防": 41580.0,
                   "超魔攻": 41028.0, "超魔防": 26300.0, "物攻": 9680.0, "物防": 8580.0,
                   "魔攻": 12980.0, "魔防": 12430.0, "强化之力": 180.0, "抵抗之力": 120.0},
        "formulas": {
            "生命": "(6000 + 1800 + 2000 + 5000 + 8000)×(1+0.20+0.10) = 22800×1.30",
            "速度": "((6000+1800+2000)/20 + 400 + 300)×1.10 = 1190×1.10",
            "超物攻": "(12000 + 1800 + 2000 + 6000 + 9000)×(1+0.30+0.10) = 30800×1.40",
            "超物防": "(12000 + 1800 + 7000 + 10000)×(1+0.25+0.10) = 30800×1.35",
            "超魔攻": "(0.12·100·1200 + 0.18·100·120 + 20·100 + 5000 + 8000)×(1+0.20+0.10) "
                      "= (14400+2160+2000+5000+8000)×1.30 = 31560×1.30",
            "超魔防": "(0.12·100·800 + 0.18·100·80 + 0 + 4000 + 6000)×(1+0.15+0.10) "
                      "= (9600+1440+4000+6000)×1.25 = 21040×1.25",
            "物攻": "(4000 + 1800 + 2000 + 1000)×1.10",
            "物防": "(4000 + 1800 + 2000)×1.10",
            "魔攻": "(5000 + 1800 + 2000 + 3000)×1.10",
            "魔防": "(5500 + 1800 + 4000)×1.10",
            "强化之力": "120 + 60", "抵抗之力": "80 + 40",
        },
    },
}

# U11-B：非零速度定值 + 装备速度 + 全属性率 + 装备速度率，用来暴露「定值在 /20 之前还是之后」。
# 手算期望取「实现口径对照（装备速度率已关）」：那是与实现同口径的一层；
# 装备速度率打开的官方值单列在 formulas 里（1636.25 = 1309 × 1.25）。
_CASE_SPEED = {
    "name": "U11-B 速度定值/装备速度/全属性率/装备速度率（暴露 /20 前后）",
    "level": 100, "growth": 1.0,
    "stats": {"生命种族": 0, "速度种族": 1000, "超物攻种族": 0, "超物防种族": 0,
              "超魔攻种族": 0, "超魔防种族": 0,
              "物攻种族": 0, "物防种族": 0, "魔攻种族": 0, "魔防种族": 0},
    "gifts": {"生命": 0, "速度": 100, "超物攻": 0, "超物防": 0, "超魔攻": 0, "超魔防": 0,
              "物攻": 0, "物防": 0, "魔攻": 0, "魔防": 0},
    "equip": {"生命": 0, "速度": 400, "速度率": 0.25, "超物攻": 0, "超物防": 0, "超魔攻": 0,
              "超魔防": 0, "物攻": 0, "物防": 0, "魔攻": 0, "魔防": 0},
    "props": {"生命": 0, "生命率": 0.0, "速度": 300, "速度率": 0.10,
              "超物攻": 0, "超物攻率": 0.0, "超物防": 0, "超物防率": 0.0,
              "超魔攻": 0, "超魔攻率": 0.0, "超魔防": 0, "超魔防率": 0.0,
              "全属性率": 0.10, "强化之力": 50, "强化之力装备": 30,
              "抵抗之力": 20, "抵抗之力装备": 10},
    "hand_expected": {
        "variant": "实现口径对照（装备速度率已关）",
        "fields": {"生命": 2200.0, "速度": 1309.0, "超物攻": 2200.0, "超物防": 0.0,
                   "超魔攻": 2200.0, "超魔防": 0.0, "物攻": 2200.0, "物防": 0.0,
                   "魔攻": 2200.0, "魔防": 0.0, "强化之力": 80.0, "抵抗之力": 30.0},
        "formulas": {
            "生命": "(0 + 0 + 20·100 + 0 + 0)×(1+0+0.10) = 2000×1.10",
            "速度": "种族 6000 + 个体 1800 + 20L 2000 = 9800；9800/20 = 490；"
                    "+ 装备 400 + 定值 300 = 1190；×(1+0.10) = 1309（装备速度率已关）",
            "超物攻": "(0 + 0 + 2000 + 0 + 0)×1.10",
            "超物防": "防御没有 L 项，装备与定值都是 0 → 0×1.10",
            "超魔攻": "(0 + 0 + 2000 + 0 + 0)×1.10",
            "超魔防": "防御没有 L 项，装备与定值都是 0 → 0×1.10",
            "物攻": "(0 + 0 + 2000 + 0)×1.10",
            "物防": "成本防御没有 L 项 → 0×1.10",
            "魔攻": "(0 + 0 + 2000 + 0)×1.10",
            "魔防": "成本防御没有 L 项 → 0×1.10",
            "强化之力": "50 + 30", "抵抗之力": "20 + 10",
        },
    },
}

# U11-C：速度带小数，用来把「只有取整差异」单独列出来（不把它算成相等，也不是公式级差异）。
# 输入与 U11-B 相同，只把速度率改成 0.125：
# 官方直译 = 1190×1.125 = 1338.75，实现 = floor(1338.75) = 1338 → difference="rounding"。
_CASE_ROUNDING = {
    "name": "U11-C 取整差异独立列（速度率 0.125：官方 1338.75 / 实现 1338）",
    "level": 100, "growth": 1.0,
    "stats": {"生命种族": 0, "速度种族": 1000, "超物攻种族": 0, "超物防种族": 0,
              "超魔攻种族": 0, "超魔防种族": 0,
              "物攻种族": 0, "物防种族": 0, "魔攻种族": 0, "魔防种族": 0},
    "gifts": {"生命": 0, "速度": 100, "超物攻": 0, "超物防": 0, "超魔攻": 0, "超魔防": 0,
              "物攻": 0, "物防": 0, "魔攻": 0, "魔防": 0},
    "equip": {"生命": 0, "速度": 400, "超物攻": 0, "超物防": 0, "超魔攻": 0, "超魔防": 0,
              "物攻": 0, "物防": 0, "魔攻": 0, "魔防": 0},
    "props": {"生命": 0, "生命率": 0.0, "速度": 300, "速度率": 0.125,
              "超物攻": 0, "超物攻率": 0.0, "超物防": 0, "超物防率": 0.0,
              "超魔攻": 0, "超魔攻率": 0.0, "超魔防": 0, "超魔防率": 0.0,
              "全属性率": 0.10, "强化之力": 0, "强化之力装备": 0,
              "抵抗之力": 0, "抵抗之力装备": 0},
    "hand_expected": {
        "variant": "实现口径对照（装备速度率已关）",
        "fields": {"生命": 2200.0, "速度": 1338.75, "超物攻": 2200.0, "超物防": 0.0,
                   "超魔攻": 2200.0, "超魔防": 0.0, "物攻": 2200.0, "物防": 0.0,
                   "魔攻": 2200.0, "魔防": 0.0, "强化之力": 0.0, "抵抗之力": 0.0},
        "formulas": {
            "生命": "(0 + 0 + 2000 + 0 + 0)×1.10",
            "速度": "((6000+1800+2000)/20 + 400 + 300)×(1+0.125) = 1190×1.125 = 1338.75："
                    "带小数，实现 floor 成 1338 → 这一行只是取整差异，不算相等也不算公式级差异",
            "超物攻": "(0 + 0 + 2000 + 0 + 0)×1.10",
            "超物防": "防御没有 L 项、装备与定值都是 0 → 0×1.10",
            "超魔攻": "(0 + 0 + 2000 + 0 + 0)×1.10",
            "超魔防": "防御没有 L 项、装备与定值都是 0 → 0×1.10",
            "物攻": "(0 + 0 + 2000 + 0)×1.10",
            "物防": "成本防御没有 L 项 → 0×1.10",
            "魔攻": "(0 + 0 + 2000 + 0)×1.10",
            "魔防": "成本防御没有 L 项 → 0×1.10",
            "强化之力": "0 + 0", "抵抗之力": "0 + 0",
        },
    },
}

# 内置固定手算用例（报告里按名称稳定排序；外部用例文件不传时跑这一组）
HAND_CASES = (_BASELINE_CASE, _CASE_ULTRA_MAGIC, _CASE_SPEED, _CASE_ROUNDING)


def hand_cases():
    """内置固定手算用例的副本（调用方改动不会串到模块常量）。"""
    return [copy.deepcopy(case) for case in HAND_CASES]
