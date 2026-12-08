# -*- coding: utf-8 -*-
"""零样本泛化特征工程（周五深度学习阵容发现 · D1a）。

设计文档：docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md 第 3.1 节
接口盘点：tmp/plan2_survey.md（字段名与口径以那份现场核实结果为准）

三条硬口径（都现场核对过，改这里之前先回读盘点文档）
--------------------------------------------------------
1. 面板是 15 个中文键（aoqi_sim/model.py 的 PANEL_KEYS），极限战斗力不在面板里，
   走 power_max.dictionary_power_max / 背包 xzdl；本模块统一放进面板特征组的第 16 维。
2. 九宫格口径是 row = slot % 3、depth = slot // 3（slot_of(row, col) 的列优先是转置关系，
   不能混用）。
3. 主特征张量 (9, D_UNIT) 里完全不出现离散 species_id：ID 只经 species_ids 单独返回
   （空位 0，占格为 base_race_id），供 D3 做 50% ID Dropout——这是零样本泛化的前提。

输出约定：全部 np.float32；出现 NaN / Inf 一律置 0（并在 stats()['non_finite_fixed'] 计数），
绝不把坏值悄悄喂给下游。所有静态特征（面板/身份/机制/技能）由 SpeciesFeatureBank 一次性建好
并按 base_race_id 缓存，单次抽取只剩 9 次字典查找 + 少量 numpy 拼装（毫秒级）。

主要公开接口
------------
* SpeciesFeatureBank：静态精灵知识库（src + lingchu.json + plugins/ + TAG_RULES）。
* build_virtual_roster / augment_roster_with_virtual_species：给未拥有精灵造虚拟满配/模板 5 实例。
* find_unverified_plugins_in_lineup：阵容里状态为「待验证」的插件清单（D4 红线告警用）。
* extract_matchup_tensors / extract_global_context：双边对阵张量。
* extract_tabular_features / extract_tabular_batch / feature_names：D2 LightGBM 用的表格特征。
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .. import jobs as jobs_mod
from ..model import PANEL_KEYS
from ..solver.genome import LineupGenome, RosterMap, genome_from_code
from ..sources import panel_from_raw, template_panel

_LOG = logging.getLogger(__name__)

# ---------------------------------------------------------------- 常量

SLOT_COUNT = 9
ROWS = 3
DEPTHS = 3

#: 神属性编号（官方 21-28，含神幻 28；与 aoqi_sim/jobs.py 的 ELEMENT_NAMES 同源）
ELEMENT_CODES = ("21", "22", "23", "24", "25", "26", "27", "28")

#: 真正的基础职业（编号 21/31、22/32、23/33、24/34 的显示名）
BASE_JOBS = ("神速", "神攻", "神平衡", "神盾")

#: 特殊职业（按官方编号分组；元素师 19/20 与幻元师 42/43 是不同职业）
SPECIAL_JOBS = ("赋能师", "元素师", "神召唤师", "通灵师", "超级英雄", "天觉者", "幻元师")
SPECIAL_JOB_CODES = {
    "赋能师": (17, 18), "元素师": (19, 20), "神召唤师": (26, 36), "通灵师": (28, 38),
    "超级英雄": (29, 39), "天觉者": (40, 41), "幻元师": (42, 43),
}

#: 品阶（图鉴 quality 字段的真实取值 + 未知兜底）
QUALITIES = ("A", "SP", "S", "SS", "SSS")

#: 纪元（名称前缀 [灵初] 与 sign 字段；灵初之外只保留近三代可分辨值）
ERAS = ("灵初", "神运", "星迹", "其他")

#: 面板缩放口径：log1p(v) / log1p(scale)，固定常数（与数据无关 → 跨进程/跨周可复现）
PANEL_LOG_SCALE = {
    "生命": 1.0e7, "速度": 3000.0, "超物攻": 2.0e6, "超魔攻": 2.0e6,
    "超物防": 1.0e6, "超魔防": 1.0e6,
}
#: 百分比类（小数口径，1.0 = 100%）直接除以该值并截断
PANEL_RATIO_SCALE = {
    "暴击率": 2.0, "防暴率": 2.0, "命中率": 4.0, "闪避率": 2.0, "破击率": 2.5, "格挡率": 2.0,
}
#: 力量池类
PANEL_FLAT_SCALE = {"强化之力": 500.0, "抵抗之力": 250.0, "起始气势": 100.0}
#: 极限战斗力
POWER_MAX_LOG_SCALE = 40000.0
#: 归一化后的硬上限（防止白板 1.5 亿生命这类极端值把尺度拉爆）
PANEL_CLIP = 3.0

PANEL_FEATURE_KEYS = tuple(PANEL_KEYS) + ("power_max",)

# ---------------------------------------------------------------- 机制词条（MECH_TAGS）

#: 机制词条多热向量的标签全集（顺序固定；新增标签必须追加在末尾，否则既有数据集的特征索引会漂移）。
#: 覆盖任务要求的全部机制族：驱散/净化、免控/霸体、反隐/破隐、破盾、真伤/固伤、禁疗、降魂/吸魂、
#: 复活/复生、锁血/免死、援护/嘲讽、连携/追击、偷气/回气、变身、护盾/减伤、群攻/横排/纵列/切后排、
#: 领域/结界、印记/标记、控制与持续伤害、隐身/闪避、召唤/契约、神使、治疗/续航、增益/属性窃取、反伤/反击。
MECH_TAGS = (
    # 控制与持续伤害（10）
    "眩晕", "冰冻", "沉默", "混乱", "睡眠", "石化", "燃烧", "中毒", "流血", "无法行动",
    # 增益与减益（8）
    "增益", "暴击", "速度提升", "减益", "免伤", "格挡", "闪避", "命中",
    # 解控、穿透与压制（16）
    "驱散", "净化", "免疫", "免控", "霸体", "反隐", "隐身", "破盾", "无视格挡",
    "真伤", "固伤", "毁灭", "无视防御", "禁疗", "疗愈衰减", "降回复",
    # 通灵之魂（3）
    "降魂", "吸魂", "魂伤",
    # 生存（5）
    "复活", "复生", "锁血", "免死", "复活队友",
    # 辅助（6）
    "援护", "嘲讽", "保护", "治疗", "续航", "护盾",
    # 行动经济（5）
    "连携", "额外出手", "追击", "反击", "反伤",
    # 气势（3）
    "偷气", "控气", "回气",
    # 形态与召唤（7）
    "变身", "龙形态", "领域", "结界", "召唤", "契约", "神使",
    # 目标与节奏（5）
    "群攻", "横排", "纵列", "切后排", "残血收割",
    # 其它（7）
    "印记", "标记", "通灵", "先机", "元素活化", "奇迹", "灵初被动",
)

#: 关键词规则：标签 -> ((必须出现的词, 需要同时出现的限定词或 ()), ...)。
#: 与 recommend_search.TAG_RULES、recommend_candidates.MECHANISM_RULES 兼容并做过扩展：
#: 前者是 8 个对策标签（搜索结果），后者 13 个机制标签（画像），这里统一成 75 个特征标签。
MECH_RULES = {
    "眩晕": (("眩晕", ()), ("昏迷", ())),
    "冰冻": (("冰冻", ()), ("冰封", ()), ("冻结", ())),
    "沉默": (("沉默", ()), ("技能失效", ())),
    "混乱": (("混乱", ()),),
    "睡眠": (("睡眠", ()), ("催眠", ())),
    "石化": (("石化", ()), ("麻痹", ())),
    "燃烧": (("燃烧", ()), ("灼烧", ()), ("点燃", ())),
    "中毒": (("中毒", ()),),
    "流血": (("流血", ()), ("出血", ())),
    "无法行动": (("无法行动", ()), ("无法出手", ()), ("不能行动", ())),
    "增益": (("增益", ()), ("属性提升", ()), ("提升自身", ())),
    "暴击": (("暴击率", ("提升", "增加")), ("暴击伤害", ("提升", "增加")), ("必定暴击", ()), ("必暴", ())),
    "速度提升": (("速度", ("提升", "增加", "先手")), ("抢占先机", ()), ("提速", ())),
    "减益": (("减益", ()), ("属性降低", ()), ("降低目标", ("属性", "攻击", "防御"))),
    "免伤": (("受伤降低", ()), ("减伤", ()), ("免伤", ()), ("伤害降低", ())),
    "格挡": (("格挡", ()),),
    "闪避": (("闪避", ()),),
    "命中": (("命中率", ("提升", "增加")), ("命中提升", ()), ("无视闪避", ())),
    "驱散": (("驱散", ()), ("清除", ("增益", "状态", "效果", "异常", "负面")),
             ("移除", ("增益", "状态"))),
    "净化": (("净化", ()), ("解除", ("异常", "控制", "负面", "无法", "限制", "状态"))),
    "免疫": (("免疫", ()), ("异常免疫", ()), ("免疫初级", ())),
    "免控": (("免控", ()), ("免疫控制", ()), ("免疫无法行动", ())),
    "霸体": (("霸体", ()),),
    "反隐": (("反隐", ()), ("破隐", ()), ("显形", ()), ("无视隐身", ()), ("优先攻击隐身", ()),
             ("优先攻击", ("隐身",))),
    "隐身": (("隐身", ()), ("潜伏", ())),
    "破盾": (("破盾", ()), ("无视护盾", ()), ("无视灵盾", ()), ("无视格挡", ()), ("穿透", ())),
    "无视格挡": (("无视格挡", ()), ("无视护盾", ()), ("穿透", ())),
    "真伤": (("真伤", ()), ("真实伤害", ()), ("无视防御", ()), ("无视减伤", ())),
    "固伤": (("固伤", ()), ("固定伤害", ()), ("无视防御", ())),
    "毁灭": (("毁灭", ()),),
    "无视防御": (("无视防御", ()), ("无视减伤", ()), ("无视受伤降低", ())),
    "禁疗": (("禁疗", ()), ("无法回血", ()), ("不能回血", ()), ("禁止回复", ()), ("无法回复", ())),
    "疗愈衰减": (("疗愈衰减", ()),),
    "降回复": (("回复效果", ("降低", "无效", "减少")), ("治疗", ("降低", "无效", "减少")),
               ("回血", ("降低", "无效", "减少"))),
    "降魂": (("降魂", ()), ("扣除", ("通灵之魂",)), ("减少", ("通灵之魂",)), ("失去", ("通灵之魂",))),
    "吸魂": (("吸魂", ()), ("吸取", ("通灵之魂", "魂")), ("偷取", ("通灵之魂",))),
    "魂伤": (("魂伤", ()), ("通灵之魂伤害", ())),
    "复活": (("复活", ()),),
    "复生": (("复生", ()), ("死亡复生", ())),
    "锁血": (("锁血", ()), ("生命值锁定", ()), ("不低于", ("生命",))),
    "免死": (("免死", ()), ("不会死亡", ()), ("不会阵亡", ())),
    "复活队友": (("复活己阵", ()), ("复活", ("己阵", "队友", "其他"))),
    "援护": (("援护", ()), ("承伤", ())),
    "嘲讽": (("嘲讽", ()),),
    "保护": (("保护", ()), ("护佑", ()), ("分担", ("伤害",))),
    "治疗": (("治疗", ()), ("回复生命", ()), ("恢复生命", ()), ("回血", ())),
    "续航": (("续航", ()), ("生命恢复", ()), ("每回合恢复", ()), ("持续回复", ())),
    "护盾": (("灵盾", ()), ("护盾", ()), ("灵盾值", ())),
    "连携": (("连携", ()),),
    "额外出手": (("额外出手", ()), ("额外行动", ())),
    "追击": (("追击", ()), ("二次攻击", ()), ("再次攻击", ()), ("连续出手", ()), ("连击", ())),
    "反击": (("反击", ()),),
    "反伤": (("反伤", ()), ("反弹", ("伤害",))),
    "偷气": (("偷气", ()), ("吸取", ("气势",)), ("偷取", ("气势",))),
    "控气": (("控气", ()), ("降低", ("气势",)), ("减少", ("气势",)), ("扣除", ("气势",))),
    "回气": (("回气", ()), ("恢复", ("气势",)), ("获得", ("气势",)), ("气势提升", ())),
    "变身": (("变身", ()), ("化身", ()), ("形态", ("切换", "转变"))),
    "龙形态": (("龙形态", ()), ("龙尊权能", ())),
    "领域": (("领域", ()),),
    "结界": (("结界", ()),),
    "召唤": (("召唤", ()),),
    "契约": (("契约", ()),),
    "神使": (("神使", ()), ("携同", ())),
    "群攻": (("全体", ("精灵", "目标")), ("群体", ()), ("所有精灵", ()), ("敌阵全体", ())),
    "横排": (("横排", ()),),
    "纵列": (("纵列", ()),),
    "切后排": (("敌阵最后", ()), ("切后排", ()), ("最后1位", ())),
    "残血收割": (("生命值最低", ()), ("生命值最少", ()), ("收割", ()), ("残血", ())),
    "印记": (("印记", ()),),
    "标记": (("标记", ()),),
    "通灵": (("通灵", ()),),
    "先机": (("抢占先机", ()), ("先手", ())),
    "元素活化": (("元素活化", ()),),
    "奇迹": (("奇迹", ()),),
    "灵初被动": (("灵初被动", ()),),
}

#: recommend_search.TAG_RULES（8 个对策标签）-> 本模块机制标签的映射。
#: 融合口径：对策标签回答「打守阵要用什么」，落到单位特征上就是「这只精灵具备什么机制」。
COUNTER_TAG_TO_MECH = {
    "dispel": ("驱散", "净化"),
    "immunity": ("免疫", "免控", "霸体"),
    "anti_stealth": ("反隐",),
    "shield_break": ("破盾", "无视格挡", "真伤", "固伤", "毁灭"),
    "anti_heal": ("禁疗", "疗愈衰减", "降回复"),
    "burst": ("真伤", "毁灭", "无视防御"),
    "soul_drain": ("降魂", "吸魂"),
    "flex_meta": (),
}

#: 插件 triggers[].do[] 的 effect 名 -> 机制标签（结构解析，不靠文本关键词猜测）
PLUGIN_EFFECT_TAGS = {
    "额外出手": ("额外出手", "连携", "追击", "反击"),
    "移除状态": ("驱散",),
    "清除状态": ("驱散",),
    "回血": ("治疗", "续航"),
    "治疗": ("治疗", "续航"),
    "恢复": ("治疗", "续航"),
    "复活": ("复活", "复生", "复活队友"),
    "复生": ("复生", "复活"),
    "免伤": ("免伤",),
    "减伤": ("免伤",),
    "加灵盾": ("护盾",),
    "灵盾": ("护盾",),
    "扣魂": ("降魂",),
    "降魂": ("降魂",),
    "吸魂": ("吸魂",),
    "召唤": ("召唤",),
    "变身": ("变身",),
    "眩晕": ("眩晕",),
    "冰冻": ("冰冻",),
    "沉默": ("沉默",),
    "燃烧": ("燃烧",),
    "中毒": ("中毒",),
    "流血": ("流血",),
    "嘲讽": ("嘲讽",),
    "援护": ("援护",),
    "印记": ("印记",),
    "标记": ("标记",),
    "领域": ("领域",),
    "结界": ("结界",),
    "偷气": ("偷气",),
    "回气": ("回气",),
    "控气": ("控气",),
    "反伤": ("反伤",),
    "免疫": ("免疫",),
}

#: 关键机制攻防配对：(我方标签, 敌方标签, 说明)。
#: 表格特征里用「双方都有」「敌方有但我方没有」两个方向刻画对策覆盖。
KEY_MECH_PAIRS = (
    ("禁疗", "治疗", "敌回血×我禁疗"),
    ("禁疗", "续航", "敌续航×我禁疗"),
    ("反隐", "隐身", "敌隐身×我反隐"),
    ("破盾", "护盾", "敌护盾×我破盾"),
    ("免控", "眩晕", "敌眩晕×我免控"),
    ("免疫", "冰冻", "敌冰冻×我免疫"),
    ("驱散", "增益", "敌增益×我驱散"),
    ("复活", "毁灭", "敌复活×我毁灭"),
    ("降魂", "通灵", "敌通灵×我降魂"),
    ("免伤", "真伤", "我真伤×敌免伤"),
    ("保护", "切后排", "敌切后排×我保护"),
    ("援护", "群攻", "敌群攻×我援护"),
)

# ---------------------------------------------------------------- 维度定义

#: 单位特征的维度分组（名称, 维数）；顺序即特征索引顺序，只允许在末尾追加。
UNIT_BLOCKS = (
    ("occupied", 1),
    ("panel", len(PANEL_FEATURE_KEYS)),          # 15 个中文面板键 + power_max = 16
    ("element_main", len(ELEMENT_CODES)),        # 8
    ("element_sub", len(ELEMENT_CODES) + 1),     # 8 + 无副属性 = 9
    ("job_base", len(BASE_JOBS) + 1),            # 4 + 无 = 5
    ("job_special", len(SPECIAL_JOBS)),          # 7
    ("quality", len(QUALITIES) + 1),             # 5 + 未知 = 6
    ("era", len(ERAS)),                          # 4
    ("mech", len(MECH_TAGS)),                    # 75
    ("skill", 12),
    ("slot", 12),
)

#: 单位特征总维数（9 格共用）
D_UNIT = int(sum(width for _name, width in UNIT_BLOCKS))

#: 全局上下文的分组
CTX_BLOCKS = (
    ("scene", 4),
    ("buff_present", 1),
    ("buff_22", 1),
    ("buff_24", 1),
    ("buff_25", 1),
    ("buff_26", 1),
    ("buff_scaled", 1),
    ("atk_affix", 10),
    ("def_affix_scaled", 1),
    ("speed_margin", 1),
    ("speed_margin_abs", 1),
    ("max_speed_diff", 1),
    ("power_margin", 1),
    ("first_side", 1),
    ("first_side_prob", 1),
    ("def_unit_count", 1),
    ("hero_count_diff", 1),
    ("psychic_count_diff", 1),
    ("contract_count_diff", 1),
    ("carried_count_diff", 1),
)

#: 全局上下文维数
D_CTX = int(sum(width for _name, width in CTX_BLOCKS))


def _block_offsets(blocks):
    out = []
    offset = 0
    for name, width in blocks:
        out.append((name, offset, offset + int(width)))
        offset += int(width)
    return tuple(out)


UNIT_OFFSETS = _block_offsets(UNIT_BLOCKS)
CTX_OFFSETS = _block_offsets(CTX_BLOCKS)
UNIT_OFFSET_MAP = dict((name, (start, stop)) for name, start, stop in UNIT_OFFSETS)
CTX_OFFSET_MAP = dict((name, (start, stop)) for name, start, stop in CTX_OFFSETS)

#: 技能数值摘要的 12 个分量名
SKILL_FEATURE_NAMES = (
    "has_normal", "has_ultimate", "has_legend", "has_hero", "has_psychic", "has_element",
    "ult_multiplier", "normal_multiplier", "ult_target_count",
    "range_all", "range_line", "range_back",
)

#: 九宫格空间编码的 12 个分量名
SLOT_FEATURE_NAMES = (
    "row_0", "row_1", "row_2", "depth_0", "depth_1", "depth_2",
    "carried", "is_link_owner", "is_link_target", "is_hero_grantor",
    "is_psychic_grantor", "is_transform_slot",
)

#: 目标范围编码：全体 / 横排纵列 / 切后排与残血收割 三类
RANGE_ALL_KINDS = frozenset(("全体", "辅助己阵所有"))
RANGE_LINE_KINDS = frozenset(("横排", "纵列", "各横排首位", "目标及相邻", "身后相邻"))
RANGE_BACK_KINDS = frozenset(("敌阵最后", "横排最后", "生命值最少", "战力最高", "战力最低",
                              "目标与敌阵最后", "优先隐身", "优先克制", "可行动优先", "优先状态"))


def unit_feature_names():
    """单位特征向量（D_UNIT 维）逐维名称。"""
    names = ["is_occupied"]
    names.extend("panel:%s" % key for key in PANEL_FEATURE_KEYS)
    names.extend("element_main:%s" % code for code in ELEMENT_CODES)
    names.extend("element_sub:%s" % code for code in ELEMENT_CODES)
    names.append("element_sub:none")
    names.extend("job_base:%s" % name for name in BASE_JOBS)
    names.append("job_base:none")
    names.extend("job_special:%s" % name for name in SPECIAL_JOBS)
    names.extend("quality:%s" % name for name in QUALITIES)
    names.append("quality:unknown")
    names.extend("era:%s" % name for name in ERAS)
    names.extend("mech:%s" % tag for tag in MECH_TAGS)
    names.extend("skill:%s" % name for name in SKILL_FEATURE_NAMES)
    names.extend("slot:%s" % name for name in SLOT_FEATURE_NAMES)
    if len(names) != D_UNIT:                                   # pragma: no cover - 自检
        raise AssertionError("单位特征名称数与 D_UNIT 不一致：%d != %d" % (len(names), D_UNIT))
    return names


def context_feature_names():
    """全局上下文（D_CTX 维）逐维名称。"""
    names = []
    for index in range(4):
        names.append("scene:%d" % index)
    for name, width in CTX_BLOCKS[1:]:
        if width == 1:
            names.append(name)
        else:
            names.extend("%s:%d" % (name, i) for i in range(int(width)))
    if len(names) != D_CTX:                                    # pragma: no cover - 自检
        raise AssertionError("上下文特征名称数与 D_CTX 不一致：%d != %d" % (len(names), D_CTX))
    return names


# ---------------------------------------------------------------- 小工具

def _as_int(value):
    """宽松转整数（bool / None / 非数字返回 None）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _as_float(value, default=0.0):
    """宽松转有限浮点；NaN / Inf / 非数值一律返回 default。"""
    if value is None or isinstance(value, bool):
        return default
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(out):
        return default
    return out


def _clip(value, low, high):
    """夹到 [low, high]；NaN 返回 low。"""
    if value != value:                                         # NaN
        return low
    if value < low:
        return low
    if value > high:
        return high
    return value


def _log_norm(value, scale):
    """log1p 归一化（稳健尺度）：log1p(v) / log1p(scale)，截断到 [0, PANEL_CLIP]。"""
    value = max(_as_float(value, 0.0), 0.0)
    if scale <= 0:
        return 0.0
    return _clip(math.log1p(value) / math.log1p(scale), 0.0, PANEL_CLIP)


def _ratio_norm(value, scale):
    """线性归一化（百分比/力量池）：v / scale，截断到 [0, PANEL_CLIP]。"""
    value = max(_as_float(value, 0.0), 0.0)
    if scale <= 0:
        return 0.0
    return _clip(value / scale, 0.0, PANEL_CLIP)


def panel_vector(panel, power_max=None):
    """面板（15 个中文键）+ 极限战斗力 -> 16 维归一化向量（float32）。

    空位单位传 panel=None、power_max=None 时得到全 0；这也是「官位全 0」的唯一合法来源。
    """
    out = np.zeros(len(PANEL_FEATURE_KEYS), dtype=np.float32)
    panel = panel or {}
    for index, key in enumerate(PANEL_KEYS):
        if key in PANEL_LOG_SCALE:
            out[index] = _log_norm(panel.get(key), PANEL_LOG_SCALE[key])
        elif key in PANEL_RATIO_SCALE:
            out[index] = _ratio_norm(panel.get(key), PANEL_RATIO_SCALE[key])
        else:
            out[index] = _ratio_norm(panel.get(key), PANEL_FLAT_SCALE.get(key, 100.0))
    out[-1] = _log_norm(power_max, POWER_MAX_LOG_SCALE)
    return out


def _element_code(value):
    """任意属性取值 -> 单值神属性编号（复合属性如 10023 取后两位）。"""
    if value is None or isinstance(value, bool):
        return ""
    text = str(value).strip()
    if not text:
        return ""
    head = text.split(",")[0].strip()
    if head.isdigit() and len(head) >= 5:
        head = head[-2:]
    return head


def _element_parts(value):
    """属性字段 -> 去重后的编号列表（复合属性给出多个成分）。"""
    if value is None or isinstance(value, bool):
        return []
    parts = []
    for chunk in str(value).replace("，", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        code = _element_code(chunk)
        if code and code not in parts:
            parts.append(code)
    return parts


def _era_of(name, sign):
    """名称前缀 / sign 字段 -> 纪元（ERAS 之一）。"""
    match = re.match(r"^\s*\[([^\]]+)\]", str(name or ""))
    if match:
        mark = match.group(1).strip()
        if mark in ERAS:
            return mark
    tokens = [token.strip() for token in str(sign or "").split(",")]
    for era in ERAS:
        if era in tokens:
            return era
    return "其他"


def _job_specials(job):
    """图鉴 job 字段 -> 命中的特殊职业名（按 SPECIAL_JOBS 顺序）。"""
    codes = set(jobs_mod.job_codes(job))
    out = []
    for name in SPECIAL_JOBS:
        if any(code in codes for code in SPECIAL_JOB_CODES[name]):
            out.append(name)
    return out


def _tag_hits(text, rules=None):
    """技能/插件文本 -> 命中的机制标签（按 MECH_TAGS 顺序、去重、确定性）。"""
    rules = rules if rules is not None else MECH_RULES
    out = []
    if not text:
        return out
    for tag in MECH_TAGS:
        for rule in rules.get(tag) or ():
            word = rule[0]
            qualifiers = rule[1] if len(rule) > 1 else ()
            if word not in text:
                continue
            if qualifiers and not any(qual in text for qual in qualifiers):
                continue
            out.append(tag)
            break
    return out


def _finite(array):
    """把 NaN / Inf 换成 0，返回 (数组, 修复个数)。"""
    array = np.asarray(array, dtype=np.float32)
    bad = ~np.isfinite(array)
    count = int(bad.sum())
    if count:
        array = np.where(bad, np.float32(0.0), array).astype(np.float32, copy=False)
    return array, count


# ---------------------------------------------------------------- 阵容解析

def _side_key_suffix(affix=None, hero_skill=None, psychic_skill=None):
    """侧视图缓存键的「覆盖参数」后缀（无覆盖时返回空串，与旧键逐位相同）。

    `resolve_side` 的 `affix` / `hero_skill` / `psychic_skill` 都可能覆盖基因里的值，
    但 `LineupGenome.signature()` 不含它们；不加后缀就会「同一套基因不同覆盖命中同一份
    缓存」。没有覆盖时不加任何字符，保证既有缓存内容与历史行为零变化。
    """
    parts = []
    if affix is not None:
        parts.append("affix=%r" % (affix,))
    if hero_skill is not None:
        parts.append("h=%r" % (hero_skill,))
    if psychic_skill is not None:
        parts.append("k=%r" % (psychic_skill,))
    return "" if not parts else "|" + "|".join(parts)


@dataclass(frozen=True)
class UnitSlot:
    """一格单位（供特征抽取用的最小视图）。"""

    slot: int
    base_race_id: int
    role: str                  # main | link | unit
    name: str = ""
    panel: Dict[str, Any] = field(default_factory=dict)
    power_max: Optional[float] = None


@dataclass
class ResolvedSide:
    """一套阵容（含虚拟/模板单位）解析后的结构化结果。"""

    genome: Optional[LineupGenome] = None
    side_key: str = ""
    slots: Tuple[Optional[UnitSlot], ...] = ()
    carried: Tuple[Tuple[int, int], ...] = ()
    hero_skill_id: Optional[int] = None
    psychic_skill_id: Optional[int] = None
    transform_slots: Tuple[int, ...] = ()
    link_owner_slots: Tuple[int, ...] = ()
    affix: int = 0
    warnings: Tuple[str, ...] = ()
    elements: Optional[np.ndarray] = None

    @property
    def slot_bases(self):
        """9 格本体 raceId（空位 None）。"""
        return tuple(None if item is None else int(item.base_race_id) for item in self.slots)

    @property
    def slot_roles(self):
        """9 格角色（空位空串；main / link）。"""
        return tuple("" if item is None else str(item.role) for item in self.slots)

    def base_ids(self):
        """占格单位的本体 raceId（含同格携带），排序去重。"""
        out = set(item.base_race_id for item in self.slots if item is not None)
        out.update(int(base) for _slot, base in self.carried)
        return tuple(sorted(out))

    def slot_base_ids(self):
        """9 格本体 raceId（空位 0，供 species_ids 使用）。"""
        return np.asarray([0 if item is None else int(item.base_race_id) for item in self.slots],
                          dtype=np.int64)

    def mask(self):
        """9 格占用掩码（1.0 占格 / 0.0 空位）。"""
        return np.asarray([0.0 if item is None else 1.0 for item in self.slots], dtype=np.float32)

    def unit_count(self):
        return int(self.mask().sum())


def _unit_from_dict(unit, index):
    """战斗输入单位 dict -> UnitSlot。"""
    slot = unit.get("slot")
    if slot is None or isinstance(slot, bool) or not isinstance(slot, int) or not 0 <= slot <= 8:
        slot = index
    race = _as_int(unit.get("base_race_id")) or _as_int(unit.get("race_id"))
    return UnitSlot(slot=int(slot), base_race_id=int(race or 0), role="unit",
                    name=str(unit.get("name") or ""),
                    panel=dict(unit.get("panel") or {}),
                    power_max=unit.get("power_max"))


def genome_from_units(units, hero_skill=None, psychic_skill=None, affix=0):
    """战斗单位列表 -> LineupGenome（只保留结构，不复制面板）。

    用途：守阵通常以 {uid, name, cf, records} 的形式出现，先经 recommend_eval.DefenderCache
    装配成单位表，再在这里转成基因，才能复用同一套特征抽取。
    """
    slots = [None] * SLOT_COUNT
    carried = []
    links = []
    link_slots = []
    for unit in units or ():
        if not isinstance(unit, dict):
            continue
        base = _as_int(unit.get("base_race_id")) or _as_int(unit.get("race_id"))
        if base is None:
            continue
        relation = unit.get("relation") or {}
        kind = relation.get("kind")
        slot = unit.get("slot")
        slot = slot if isinstance(slot, int) and not isinstance(slot, bool) and 0 <= slot <= 8 else None
        if kind == "神使":
            carried.append((slot if slot is not None else 0, int(base)))
        elif kind in ("契约", "召唤"):
            owner = _as_int(str(relation.get("owner") or "").split(":")[-1])
            owner = owner if owner is not None and 0 <= owner <= 8 else 0
            links.append((str(kind), owner, int(base)))
            if slot is not None:
                link_slots.append((owner, slot))
        elif slot is not None:
            slots[slot] = int(base)
    return LineupGenome(slots=tuple(slots), carried=tuple(carried), links=tuple(links),
                        hero_skill_id=hero_skill, psychic_skill_id=psychic_skill,
                        transforms=(), affix=int(affix or 0),
                        link_slots=tuple(link_slots)).canonical()


def resolve_genome(obj, roster, src):
    """任意阵容表达 -> LineupGenome（LineupGenome / AQ...LEGEND 代码 / lineup dict / 解码结构）。"""
    if isinstance(obj, LineupGenome):
        return obj.canonical()
    if isinstance(obj, str):
        text = obj.strip()
        if not text:
            raise ValueError("阵容代码为空")
        return genome_from_code(text, roster, src)
    if isinstance(obj, dict):
        if "genome" in obj and isinstance(obj["genome"], dict):
            return LineupGenome.from_dict(obj["genome"])
        if "ps" in obj:
            return _genome_from_decoded(src, obj)
        if "mains" in obj or "links" in obj:
            return LineupGenome.from_lineup(obj, roster, src)
        if "units" in obj:
            raise ValueError("units 输入请走 _resolve_units_side（它带面板）")
        # 守阵/对手 dict（{uid, name, cf, records[, defense_buff]}）：用模拟器同一套装配得到单位，
        # 再按单位转基因——面板来自抓包记录，口径与 DefenderCache 完全一致。
        if "cf" in obj or "records" in obj or "formation" in obj:
            return _genome_from_opponent(obj, src)
    if isinstance(obj, (list, tuple)):
        raise ValueError("units 输入请走 _resolve_units_side（它带面板）")
    raise TypeError("不支持的阵容输入类型：%r" % (type(obj).__name__,))


def _genome_from_opponent(opponent, src):
    """守阵 dict -> 基因（走 lineup.lineup_from_opponent + inputs._assemble，与 DefenderCache 同口径）。"""
    from ..inputs import _assemble
    from ..lineup import lineup_from_opponent

    _formation, units, progressions, extra, _warnings = lineup_from_opponent(src, opponent)
    entry_ids = set((src.get("_entry_ids") or ()))
    if not entry_ids:
        entry_ids = set()
    try:
        _assemble(src, units, entry_ids, (), progressions, {})
    except Exception as exc:                                   # noqa: BLE001 - 装配失败按未装配处理
        _LOG.debug("守阵装配失败（特征抽取继续）：%s", exc)
    return genome_from_units(
        units, hero_skill=(extra or {}).get("hero_skill"),
        psychic_skill=(extra or {}).get("psychic_skill"), affix=(extra or {}).get("affix") or 0)


def _genome_from_decoded(src, decoded):
    """formation_code.decode 结构 -> 基因（ps / sc / a 三条信息）。"""
    try:
        from aoqi_client.formation_code import race_info as fc_race_info
        info = fc_race_info((src or {}).get("dictionary") or {})
    except Exception:                                          # noqa: BLE001 - 图鉴不可用只能按原值
        info = None

    def _base(race):
        if info:
            item = info.get(str(race)) or info.get(race)
            if isinstance(item, dict) and isinstance(item.get("base"), int):
                return item["base"]
        return int(race)

    slots = [None] * SLOT_COUNT
    carried = []
    links = []
    link_slots = []
    for entry in decoded.get("ps") or ():
        if not isinstance(entry, dict):
            continue
        slot = entry.get("p")
        race = _as_int(entry.get("r"))
        if race is None:
            continue
        if isinstance(slot, int) and not isinstance(slot, bool) and 0 <= slot <= 8:
            slots[slot] = _base(race)
        linked = entry.get("a") if isinstance(entry.get("a"), dict) else None
        if linked is None:
            continue
        lrace = _as_int(linked.get("r"))
        lslot = linked.get("p")
        if lrace is None:
            continue
        ar = entry.get("ar")
        if ar == 2 or (isinstance(lslot, int) and lslot == slot):
            carried.append((slot if isinstance(slot, int) else 0, _base(lrace)))
        else:
            owner = slot if isinstance(slot, int) and 0 <= slot <= 8 else 0
            links.append(("召唤", owner, _base(lrace)))
            if isinstance(lslot, int) and not isinstance(lslot, bool) and 0 <= lslot <= 8:
                link_slots.append((owner, lslot))
    sc = decoded.get("sc") if isinstance(decoded.get("sc"), dict) else {}
    hero = _as_int((sc.get("h") or {}).get("i")) if isinstance(sc.get("h"), dict) else None
    psychic = _as_int((sc.get("p") or {}).get("i")) if isinstance(sc.get("p"), dict) else None
    affix = _as_int(decoded.get("a")) or 0
    return LineupGenome(slots=tuple(slots), carried=tuple(carried), links=tuple(links),
                        hero_skill_id=hero, psychic_skill_id=psychic,
                        affix=max(0, min(9, int(affix))),
                        link_slots=tuple(link_slots)).canonical()



# ---------------------------------------------------------------- 静态精灵知识库

#: 未拥有精灵的合成实例号起点（与 inputs.UNOWNED_INSTANCE_BASE 同值，避开真实背包实例）
VIRTUAL_INSTANCE_BASE = 8000000

#: 默认灵初图鉴快照（相对程序目录）
DEFAULT_LINGCHU_PARTS = ("output", "lingchu.json")


def default_lingchu_path():
    """程序目录下的 output/lingchu.json（不存在返回 None）。"""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(root, *DEFAULT_LINGCHU_PARTS)
    return path if os.path.isfile(path) else None


def default_plugins_dir():
    """程序目录下的 plugins/（不存在返回 None；与引擎/工具同一份插件库）。"""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(root, "plugins")
    return path if os.path.isdir(path) else None


class SpeciesFeatureBank(object):
    """按 base_race_id 索引的静态精灵特征表（一次性构建，之后毫秒级查表）。

    数据来源（全部离线，不联网）：
    * 官方资源 src：图鉴 dictionary、技能表 skills、词条表 entries、属性克制表；
    * output/lingchu.json：灵初本体快照（名称/品质/技能位；缺失成分回落到图鉴）；
    * plugins/：精灵/英雄/元素插件（机制标签与「待验证」状态）；
    * recommend_search.TAG_RULES：8 个对策标签，映射成本模块的机制标签。

    面板口径：背包里有实例就用服务器最终面板（sources.panel_from_raw，与模拟器一致），
    没有实例时用官方养成模板 5（sources.template_panel）——这就是虚拟满配/模板的读面板方式。
    """

    def __init__(self, src, roster=None, lingchu_path=None, plugins=None, plugins_dir=None,
                 roster_panels=None):
        self.src = src or {}
        self.roster = roster or {}
        self.dictionary = self.src.get("dictionary") or {}
        self.skills = self.src.get("skills") or {}
        self.entries = self.src.get("entries") or {}
        self.job_types = self.src.get("job_types")
        self.restraint = self.src.get("restraint") or {}
        self._base_cache = {}
        self._static_cache = {}
        self._panel_cache = {}
        self._power_cache = {}
        self._text_cache = {}
        self._element_cache = {}
        self._slot_static_cache = {}
        self._lingchu = {}
        self._warnings = []
        self._side_cache = OrderedDict()
        self._side_cache_limit = 4096
        self._stats = {"static_built": 0, "non_finite_fixed": 0,
                       "side_cache_hit": 0, "side_cache_miss": 0}
        self._load_lingchu(lingchu_path)
        if plugins is None:
            plugins_dir = plugins_dir or default_plugins_dir()
        self.plugins = plugins if plugins is not None else self._load_plugins(plugins_dir)
        self._plugin_tags = {}
        self._plugin_status = {}
        self._unverified = {}
        self._build_plugin_index()
        self._roster_panels = roster_panels
        if self._roster_panels is None:
            self._roster_panels = self._build_roster_panels()

    # ---- 资源装载 ----

    def _load_lingchu(self, path):
        path = path or default_lingchu_path()
        if not path or not os.path.isfile(path):
            return
        try:
            with open(path, encoding="utf-8-sig") as stream:
                data = json.load(stream)
        except (OSError, ValueError) as exc:                    # noqa: BLE001 - 快照坏了不阻断
            self._warnings.append("灵初快照读取失败：%s（%s）" % (path, exc))
            return
        for item in data.get("spirits") or ():
            race = _as_int((item or {}).get("race_id"))
            if race is not None:
                self._lingchu[race] = item

    def _load_plugins(self, plugins_dir):
        if not plugins_dir:
            return {}
        if not os.path.isdir(plugins_dir):
            self._warnings.append("插件目录不存在：%s" % (plugins_dir,))
            return {}
        try:
            from ..plugins import load_dir
            return load_dir(plugins_dir)
        except Exception as exc:                                # noqa: BLE001 - 插件坏了不阻断
            self._warnings.append("插件目录读取失败：%s（%s）" % (plugins_dir, exc))
            return {}

    def _build_roster_panels(self):
        """背包实例 -> 面板（与模拟器同口径 panel_from_raw；失败时退回导出字段）。"""
        panels = {}
        for pet in self.roster.get("pets") or ():
            if not isinstance(pet, dict):
                continue
            iid = _as_int(pet.get("instance_id"))
            if iid is None:
                continue
            panel = None
            raw = pet.get("raw") or {}
            if raw:
                try:
                    panel, _warn = panel_from_raw(self.src, raw)
                except Exception:                              # noqa: BLE001 - 编码不全就用导出字段
                    panel = None
            if panel is None:
                panel = {"生命": pet.get("hp"), "速度": pet.get("speed"),
                         "超物攻": pet.get("super_phy_atk"), "超魔攻": pet.get("super_mag_atk"),
                         "超物防": pet.get("super_phy_def"), "超魔防": pet.get("super_mag_def"),
                         "暴击率": pet.get("crit"), "防暴率": pet.get("anti_crit"),
                         "命中率": pet.get("hit"), "闪避率": pet.get("evade"),
                         "破击率": pet.get("strike"), "格挡率": pet.get("block")}
            panel = dict(panel or {})
            if panel.get("起始气势") is None:
                panel["起始气势"] = 0.0
            panels[iid] = panel
        return panels

    # ---- 本体归一 / 图鉴字段 ----

    def record(self, race):
        """图鉴记录（键可能是字符串也可能是整数；查不到返回空 dict）。"""
        race = _as_int(race)
        if race is None:
            return {}
        item = self.dictionary.get(str(race))
        if item is None:
            item = self.dictionary.get(race)
        return item if isinstance(item, dict) else {}

    def base_of(self, race):
        """raceId -> 本体（沿 groupRaceId 链；查不到退回自身）。"""
        race = _as_int(race)
        if race is None:
            return None
        if race in self._base_cache:
            return self._base_cache[race]
        seen = set()
        current = race
        while current not in seen:
            seen.add(current)
            item = self.record(current)
            group = _as_int(item.get("groupRaceId"))
            if group in (None, 0) or group == current:
                break
            current = group
        self._base_cache[race] = int(current)
        return int(current)

    def owned_instances(self, base):
        """本体 -> 背包实例列表（按战力降序）。"""
        base = _as_int(base)
        out = []
        for pet in self.roster.get("pets") or ():
            if not isinstance(pet, dict):
                continue
            if self.base_of(pet.get("race_id")) == base:
                out.append(pet)
        out.sort(key=lambda p: -_as_float(p.get("power"), 0.0))
        return out

    def panel_of(self, race):
        """raceId -> 面板（背包实例优先，其次官方养成模板 5；都没有返回 None）。"""
        base = self.base_of(race) or _as_int(race)
        if base in self._panel_cache:
            return self._panel_cache[base]
        panel = None
        for pet in self.owned_instances(base):
            iid = _as_int(pet.get("instance_id"))
            candidate = self._roster_panels.get(iid) if iid is not None else None
            if candidate and candidate.get("生命"):
                panel = dict(candidate)
                break
        if panel is None and self.dictionary:
            try:
                info = template_panel(self.src, base, 5, wildcard_converted=False)
            except (KeyError, TypeError, ValueError) as exc:   # noqa: BLE001 - 资源不完整不阻断
                self._warnings.append("%s：模板 5 面板不可用（%s）" % (base, exc))
                info = {}
            if info.get("panel") is not None:
                panel = dict(info["panel"])
            for note in info.get("warnings") or ():
                if note not in self._warnings:
                    self._warnings.append("%s：%s" % (base, note))
        self._panel_cache[base] = panel
        return panel

    def power_of(self, race):
        """raceId -> 极限战斗力（背包 power_max 优先，其次图鉴推算，最后 0）。"""
        base = self.base_of(race) or _as_int(race)
        if base in self._power_cache:
            return self._power_cache[base]
        value = None
        for pet in self.owned_instances(base):
            candidate = _as_float(pet.get("power_max"), 0.0)
            if candidate > 0:
                value = candidate
                break
        if not value:
            try:
                from ..power_max import dictionary_power_max
                computed, _detail = dictionary_power_max(self.src, base)
                value = _as_float(computed, 0.0) or None
            except Exception:                                  # noqa: BLE001 - 图鉴推算失败记 0
                value = None
        self._power_cache[base] = float(value or 0.0)
        return self._power_cache[base]

    def species_text(self, race):
        """本体全部官方技能 + 词条文本（去重缓存）。"""
        base = self.base_of(race) or _as_int(race)
        if base in self._text_cache:
            return self._text_cache[base]
        text = ""
        try:
            from ..recommend_search import skill_texts
            text = skill_texts(self.src, base) or ""
        except Exception:                                      # noqa: BLE001 - 文本拿不到就空串
            text = ""
        self._text_cache[base] = text
        return text

    # ---- 插件索引 ----

    def _plugin_text_of(self, plugin):
        parts = [str(plugin.get("name") or ""), str(plugin.get("note") or "")]
        source = plugin.get("source")
        if isinstance(source, dict):
            parts.append(str(source.get("text") or ""))
            parts.append(str(source.get("name") or ""))
        try:
            parts.append(json.dumps(plugin.get("triggers") or [], ensure_ascii=False))
        except (TypeError, ValueError):
            pass
        return " ".join(part for part in parts if part)

    def _plugin_tags_of(self, plugin):
        """单个插件 -> 命中的机制标签（文本关键词 + do.effect 结构解析）。"""
        text = self._plugin_text_of(plugin)
        tags = set(_tag_hits(text))
        for trigger in plugin.get("triggers") or ():
            if not isinstance(trigger, dict):
                continue
            for effect in trigger.get("do") or ():
                if not isinstance(effect, dict):
                    continue
                name = str(effect.get("effect") or "").strip()
                tags.update(PLUGIN_EFFECT_TAGS.get(name) or ())
                extra = str(effect.get("name") or "")
                if extra:
                    tags.update(_tag_hits(extra))
            when = str(trigger.get("when") or "")
            if when:
                tags.update(_tag_hits(when))
        return tuple(tag for tag in MECH_TAGS if tag in tags)

    def _plugin_races(self, plugin_id, plugin):
        races = set()
        for register in plugin.get("register") or ():
            if not isinstance(register, dict):
                continue
            for race in register.get("races") or ():
                value = _as_int(race)
                if value is not None:
                    races.add(value)
        match = re.match(r"^精灵:(\d+):", str(plugin_id or ""))
        if match:
            races.add(int(match.group(1)))
        out = set()
        for race in races:
            base = self.base_of(race)
            out.add(int(base if base is not None else race))
        return tuple(sorted(out))

    def _build_plugin_index(self):
        for plugin_id, plugin in (self.plugins or {}).items():
            if not isinstance(plugin, dict):
                continue
            status = str(plugin.get("status") or "")
            tags = self._plugin_tags_of(plugin)
            races = self._plugin_races(plugin_id, plugin)
            for base in races:
                if tags:
                    merged = set(self._plugin_tags.get(base) or ())
                    merged.update(tags)
                    self._plugin_tags[base] = tuple(tag for tag in MECH_TAGS if tag in merged)
                if status:
                    self._plugin_status.setdefault(base, {})[plugin_id] = status
                if status == "待验证":
                    self._unverified.setdefault(base, []).append(str(plugin_id))

    def plugin_tags(self, race):
        base = self.base_of(race) or _as_int(race)
        return self._plugin_tags.get(base) or ()

    def unverified_plugins(self, race):
        base = self.base_of(race) or _as_int(race)
        return tuple(self._unverified.get(base) or ())

    # ---- 静态特征 ----

    def _skill_summary(self, base):
        """技能数值摘要（12 维）。倍率与目标数走 inputs.skill_entry（与模拟器同一解析口径）。"""
        pet = self.record(base)
        group = self.record(_as_int(pet.get("groupRaceId")) or base)

        def _skill_id(field):
            return _as_int(pet.get(field)) or _as_int(group.get(field))

        normal_id = _skill_id("norSkillNo")
        ult_id = _skill_id("ultSkillNo")
        legend_id = _skill_id("legendSkillNo")
        hero_id = _skill_id("heroSkillNo")
        psychic_id = _skill_id("psychicsSkillNo")
        element_id = _skill_id("transformSkillNo") or _skill_id("yuanLiSkillNo")
        out = np.zeros(12, dtype=np.float32)
        out[0] = 1.0 if normal_id else 0.0
        out[1] = 1.0 if ult_id else 0.0
        out[2] = 1.0 if legend_id else 0.0
        out[3] = 1.0 if hero_id else 0.0
        out[4] = 1.0 if psychic_id else 0.0
        out[5] = 1.0 if element_id else 0.0
        try:
            from ..inputs import skill_entry
            normal = skill_entry(self.src, normal_id) if normal_id else {}
            ult = skill_entry(self.src, ult_id) if ult_id else {}
        except Exception:                                      # noqa: BLE001 - 解析失败按缺失处理
            normal, ult = {}, {}
        out[6] = _clip(_as_float((ult or {}).get("multiplier"), 0.0) / 4.0, 0.0, 3.0)
        out[7] = _clip(_as_float((normal or {}).get("multiplier"), 0.0) / 4.0, 0.0, 3.0)
        count = _as_float((ult or {}).get("count"), 1.0)
        out[8] = _clip(count / 6.0, 0.0, 3.0)
        rule = (ult or {}).get("target_rule")
        kind = str((rule or {}).get("kind") or "") if isinstance(rule, dict) else ""
        out[9] = 1.0 if (kind in RANGE_ALL_KINDS or count >= 5.0) else 0.0
        out[10] = 1.0 if kind in RANGE_LINE_KINDS else 0.0
        out[11] = 1.0 if kind in RANGE_BACK_KINDS else 0.0
        return out

    def static_vector(self, race):
        """单个本体 -> D_UNIT 维静态特征（is_occupied=1，slot 块留 0，由调用方按格填入）。"""
        base = self.base_of(race) or _as_int(race)
        cached = self._static_cache.get(base)
        if cached is not None:
            return cached
        vec = np.zeros(D_UNIT, dtype=np.float32)
        vec[0] = 1.0                                   # is_occupied
        panel = self.panel_of(base)
        start, stop = UNIT_OFFSET_MAP["panel"]
        vec[start:stop] = panel_vector(panel, self.power_of(base))
        pet = self.record(base)
        name = str(pet.get("orgName") or "")
        # 主属性 / 副属性
        parts = _element_parts(pet.get("attributes"))
        start, _stop = UNIT_OFFSET_MAP["element_main"]
        if parts and parts[0] in ELEMENT_CODES:
            vec[start + ELEMENT_CODES.index(parts[0])] = 1.0
        start, stop = UNIT_OFFSET_MAP["element_sub"]
        sub = parts[1] if len(parts) > 1 else None
        if sub and sub in ELEMENT_CODES:
            vec[start + ELEMENT_CODES.index(sub)] = 1.0
        else:
            vec[stop - 1] = 1.0                        # 无副属性
        # 基础职业 / 特殊职业
        start, stop = UNIT_OFFSET_MAP["job_base"]
        base_job = jobs_mod.base_job(pet.get("job"))
        if base_job in BASE_JOBS:
            vec[start + BASE_JOBS.index(base_job)] = 1.0
        else:
            vec[stop - 1] = 1.0
        start, _stop = UNIT_OFFSET_MAP["job_special"]
        for special in _job_specials(pet.get("job")):
            vec[start + SPECIAL_JOBS.index(special)] = 1.0
        # 品阶 / 纪元
        start, stop = UNIT_OFFSET_MAP["quality"]
        quality = str(pet.get("quality") or "").strip()
        if quality in QUALITIES:
            vec[start + QUALITIES.index(quality)] = 1.0
        else:
            vec[stop - 1] = 1.0
        start, _stop = UNIT_OFFSET_MAP["era"]
        vec[start + ERAS.index(_era_of(name, pet.get("sign")))] = 1.0
        # 机制词条（文本 + 插件结构 + recommend_search 对策标签融合）
        text = self.species_text(base)
        mech = set(_tag_hits(text))
        mech.update(self.plugin_tags(base))
        try:
            from ..recommend_search import match_tags
            for tag in match_tags(text):
                mech.update(COUNTER_TAG_TO_MECH.get(tag) or ())
        except Exception:                                      # noqa: BLE001 - 搜索层不可用就跳过
            pass
        start, _stop = UNIT_OFFSET_MAP["mech"]
        for tag in mech:
            if tag in MECH_TAGS:
                vec[start + MECH_TAGS.index(tag)] = 1.0
        # 技能数值摘要
        start, stop = UNIT_OFFSET_MAP["skill"]
        vec[start:stop] = self._skill_summary(base)
        vec, fixed = _finite(vec)
        self._stats["non_finite_fixed"] += fixed
        self._static_cache[base] = vec
        self._stats["static_built"] += 1
        return vec

    # ---- 阵容解析（带缓存） ----

    def _cache_side(self, key, side):
        if key is None:
            return side
        self._side_cache[key] = side
        while len(self._side_cache) > self._side_cache_limit:
            self._side_cache.popitem(last=False)
        return side

    def resolve_side(self, obj, side_key=None, hero_skill=None, psychic_skill=None, affix=None):
        """任意阵容表达 -> ResolvedSide（带缓存；units 输入建议给 side_key 才会缓存）。

        **缓存键必须唯一标识「输入对象」**（2026-12-09 D4a 实测修正）：`LineupGenome`
        的 `signature()` 里不含「显式 affix 覆盖」与面板来源，而两个函数参数
        `affix`（覆盖阵型加成）与 `hero_skill/psychic_skill`（units 输入覆盖技）都会改变
        结果。旧实现用裸 `signature()` 作键，于是「同一套基因、不同 affix」会命中同一份
        缓存，返回上一套加成解析出来的侧视图 —— 这是**静默错值**，比慢严重得多。
        现在键一律带 `|affix=..|h=..|k=..` 后缀：没有覆盖时后缀为空、与旧键逐位相同
        （不影响既有缓存内容与任何单测断言），有覆盖时各走各的键。
        """
        suffix = _side_key_suffix(affix, hero_skill, psychic_skill)
        if isinstance(obj, (list, tuple)):
            key = None if side_key is None else "%s%s" % (side_key, suffix)
            if key is not None:
                cached = self._side_cache.get(key)
                if cached is not None:
                    self._stats["side_cache_hit"] += 1
                    return cached
            self._stats["side_cache_miss"] += 1
            side = self._resolve_units_side(obj, hero_skill=hero_skill,
                                            psychic_skill=psychic_skill, affix=affix)
            return self._cache_side(key, side)
        # **先查缓存、再解析**（2026-12-09 D4a 提速的关键一步）：
        # `resolve_genome` 对守阵 dict 会走 `_genome_from_opponent` -> `_assemble` ->
        # `_report_race_info` -> `race_info`，单条约 60 ms（整表重扫 1.48 M 次）。
        # 旧实现先 `resolve_genome` 再查缓存，等于「每一条样本都白付一次装配成本」，
        # 给不给 side_key 都一样慢——这才是 496 s 的真正根因。
        # 现在只要给了 side_key 就**直接用键查**，命中就不必解析输入对象；
        # 没给键（或没命中）才走完整解析，行为与旧实现逐位一致。
        key = None if side_key is None else "%s%s" % (side_key, suffix)
        if key is not None:
            cached = self._side_cache.get(key)
            if cached is not None:
                self._stats["side_cache_hit"] += 1
                return cached
        genome = resolve_genome(obj, self.roster, self.src)
        if key is None:
            key = "%s%s" % (genome.signature(), suffix)
            cached = self._side_cache.get(key)
            if cached is not None:
                self._stats["side_cache_hit"] += 1
                return cached
        self._stats["side_cache_miss"] += 1
        side = self._resolve_genome_side(genome, affix=affix)
        return self._cache_side(key, side)

    def _unit_panel(self, item):
        """单位面板：优先用单位自带的（含真实养成），缺失时回落到知识库（背包/模板 5）。"""
        panel = item.panel or {}
        if panel.get("生命"):
            return panel
        return self.panel_of(item.base_race_id) or {}

    def _unit_power(self, item):
        return _as_float(item.power_max, 0.0) or self.power_of(item.base_race_id)

    def _resolve_units_side(self, units, hero_skill=None, psychic_skill=None, affix=None):
        slots = [None] * SLOT_COUNT
        carried = []
        owners = set()
        for index, unit in enumerate(units or ()):
            if not isinstance(unit, dict):
                continue
            item = _unit_from_dict(unit, index)
            item = UnitSlot(slot=item.slot, base_race_id=item.base_race_id, role=item.role,
                            name=item.name or self.name_of(item.base_race_id),
                            panel=self._unit_panel(item), power_max=self._unit_power(item))
            relation = unit.get("relation") or {}
            kind = relation.get("kind")
            if kind == "神使":
                carried.append((item.slot, item.base_race_id))
                continue
            if kind in ("契约", "召唤", "天觉契约"):
                slots[item.slot] = UnitSlot(slot=item.slot, base_race_id=item.base_race_id,
                                            role="link", name=item.name, panel=item.panel,
                                            power_max=item.power_max)
                owner = _as_int(str(relation.get("owner") or "").split(":")[-1])
                if owner is not None and 0 <= owner <= 8:
                    owners.add(owner)
                continue
            slots[item.slot] = UnitSlot(slot=item.slot, base_race_id=item.base_race_id,
                                        role="main", name=item.name, panel=item.panel,
                                        power_max=item.power_max)
        return ResolvedSide(genome=None, side_key="", slots=tuple(slots), carried=tuple(carried),
                            hero_skill_id=_as_int(hero_skill),
                            psychic_skill_id=_as_int(psychic_skill),
                            transform_slots=(), link_owner_slots=tuple(sorted(owners)),
                            affix=max(0, min(9, int(affix or 0))), warnings=())

    def _resolve_genome_side(self, genome, affix=None):
        slots = [None] * SLOT_COUNT
        link_targets = dict((int(target), int(owner)) for owner, target in genome.link_slots)
        link_bases = {}
        for _kind, owner, target in genome.links:
            link_bases.setdefault(int(owner), []).append(int(target))
        for slot, base in enumerate(genome.slots):
            if base is None:
                continue
            item_base = self.base_of(base)
            slots[slot] = UnitSlot(slot=slot, base_race_id=int(item_base), role="main",
                                   name=self.name_of(item_base),
                                   panel=self.panel_of(item_base) or {},
                                   power_max=self.power_of(item_base))
        for slot, owner in link_targets.items():
            if not 0 <= slot <= 8 or slots[slot] is not None:
                continue
            bases = link_bases.get(int(owner)) or []
            if not bases:
                continue
            item_base = self.base_of(bases[0])
            slots[slot] = UnitSlot(slot=slot, base_race_id=int(item_base), role="link",
                                   name=self.name_of(item_base),
                                   panel=self.panel_of(item_base) or {},
                                   power_max=self.power_of(item_base))
        return ResolvedSide(
            genome=genome, side_key=genome.signature(), slots=tuple(slots),
            carried=tuple((int(a), int(self.base_of(b) or b)) for a, b in genome.carried),
            hero_skill_id=genome.hero_skill_id, psychic_skill_id=genome.psychic_skill_id,
            transform_slots=tuple(sorted(set(int(item[1]) for item in genome.transforms))),
            link_owner_slots=tuple(sorted(set(int(owner) for _k, owner, _t in genome.links))),
            affix=max(0, min(9, int(affix if affix is not None else genome.affix or 0))),
            warnings=())

    def name_of(self, race):
        base = self.base_of(race) or _as_int(race)
        item = self._lingchu.get(base) or {}
        name = item.get("name") or self.record(base).get("orgName")
        return str(name or base)

    def element_of(self, race):
        """本体主属性编号（查不到返回空串；按本体缓存）。"""
        base = self.base_of(race) or _as_int(race)
        cached = self._element_cache.get(base)
        if cached is not None:
            return cached
        parts = _element_parts(self.record(base).get("attributes"))
        value = parts[0] if parts else ""
        self._element_cache[base] = value
        return value

    def element_array(self, side):
        """9 格主属性下标数组（-1 = 空位或未知属性；解析结果缓存在 ResolvedSide 上）。"""
        if not isinstance(side, ResolvedSide):
            side = self.resolve_side(side)
        cached = getattr(side, "elements", None)
        if cached is not None:
            return cached
        out = np.full(SLOT_COUNT, -1, dtype=np.int8)
        for slot, base in enumerate(side.slot_bases):
            if base is None:
                continue
            code = self.element_of(base)
            if code in ELEMENT_CODES:
                out[slot] = ELEMENT_CODES.index(code)
        side.elements = out
        return out

    # ---- 单位矩阵 ----

    def slot_static(self, base, slot):
        """本体在某个格位的静态向量（含 row/depth One-Hot，按 (本体, 格位) 缓存）。"""
        key = (int(base), int(slot))
        cached = self._slot_static_cache.get(key)
        if cached is not None:
            return cached
        vector = np.array(self.static_vector(base), dtype=np.float32, copy=True)
        start, _stop = UNIT_OFFSET_MAP["slot"]
        vector[start + (slot % ROWS)] = 1.0
        vector[start + 3 + (slot // ROWS)] = 1.0
        self._slot_static_cache[key] = vector
        return vector

    def unit_matrix(self, side):
        """ResolvedSide -> (9, D_UNIT) float32 单位特征矩阵。"""
        if not isinstance(side, ResolvedSide):
            side = self.resolve_side(side)
        out = np.zeros((SLOT_COUNT, D_UNIT), dtype=np.float32)
        carried_slots = set(int(slot) for slot, _base in side.carried)
        link_owners = set(int(x) for x in side.link_owner_slots)
        transforms = set(int(x) for x in side.transform_slots)
        start, _stop = UNIT_OFFSET_MAP["slot"]
        hero_skill = _as_int(side.hero_skill_id)
        psychic_skill = _as_int(side.psychic_skill_id)
        for slot, item in enumerate(side.slots):
            if item is None:
                continue
            out[slot] = self.slot_static(item.base_race_id, slot)
            if slot in carried_slots:
                out[slot, start + 6] = 1.0
            if slot in link_owners:
                out[slot, start + 7] = 1.0
            if item.role == "link":
                out[slot, start + 8] = 1.0
            if hero_skill is not None and self._grants(item.base_race_id, "heroSkillNo", hero_skill):
                out[slot, start + 9] = 1.0
            if psychic_skill is not None and self._grants(item.base_race_id, "psychicsSkillNo",
                                                         psychic_skill):
                out[slot, start + 10] = 1.0
            if slot in transforms:
                out[slot, start + 11] = 1.0
        out, fixed = _finite(out)
        self._stats["non_finite_fixed"] += fixed
        return out

    def _grants(self, race, field, skill_id):
        """该本体是否是这个技能号的授予者（主精灵或独立契约/召唤都给）。"""
        pet = self.record(race)
        group = self.record(_as_int(pet.get("groupRaceId")) or race)
        value = _as_int(pet.get(field)) or _as_int(group.get(field))
        return value is not None and value == skill_id

    def stats(self):
        """构建/缓存统计（自检与报告用）。"""
        out = dict(self._stats)
        out["static_size"] = len(self._static_cache)
        out["side_cache_size"] = len(self._side_cache)
        out["plugins"] = len(self.plugins or {})
        out["unverified_races"] = len(self._unverified)
        out["warnings"] = list(self._warnings)
        return out



# ---------------------------------------------------------------- 虚拟满配 / 模板精灵

def _virtual_pet(src, base, instance_id, name=None):
    """官方图鉴 + 养成模板 5 -> 合成背包记录（满配口径；raw 只带装配必需的身份字段）。"""
    try:
        info = template_panel(src, base, 5, wildcard_converted=False)
    except (KeyError, TypeError, ValueError) as exc:
        return None, ["raceId %s 没有可用的养成模板 5（%s）" % (base, exc)]
    panel = info.get("panel")
    if panel is None:
        return None, ["raceId %s 没有养成模板 5，无法构造虚拟实例" % (base,)]
    record = (src.get("dictionary") or {}).get(str(base)) or {}
    power_max = 0
    try:
        from ..power_max import dictionary_power_max
        computed, _detail = dictionary_power_max(src, base)
        power_max = int(computed or 0)
    except Exception:                                          # noqa: BLE001 - 推算失败就记 0
        power_max = 0
    title = name or record.get("orgName") or str(base)
    pet = {
        "instance_id": int(instance_id),
        "name": title,
        "race_id": int(base),
        "base_race_id": int(base),
        "level": 120,
        "power": power_max,
        "power_max": power_max,
        "hp": panel.get("生命"),
        "speed": panel.get("速度"),
        "super_phy_atk": panel.get("超物攻"),
        "super_mag_atk": panel.get("超魔攻"),
        "super_phy_def": panel.get("超物防"),
        "super_mag_def": panel.get("超魔防"),
        "crit": panel.get("暴击率"),
        "anti_crit": panel.get("防暴率"),
        "hit": panel.get("命中率"),
        "evade": panel.get("闪避率"),
        "strike": panel.get("破击率"),
        "block": panel.get("格挡率"),
        "strengthen_power": panel.get("强化之力"),
        "resist_power": panel.get("抵抗之力"),
        "stargod": "",
        "astrolabe": "",
        "shenjue": "",
        "badge": "",
        "raw": {"id": int(instance_id), "r": int(base), "fr": int(base), "lv": 120,
                "ns": record.get("norSkillNo") or 0, "us": record.get("ultSkillNo") or 0},
        "virtual": True,
        "unowned": True,
        "virtual_template": 5,
        "virtual_source": "官方养成模板 5（未拥有，按满配模板估算）",
    }
    return pet, list(info.get("warnings") or ())


def build_virtual_roster(roster, src, species_ids, instance_base=VIRTUAL_INSTANCE_BASE,
                         names=None):
    """给基础背包补上未拥有精灵的虚拟满配实例，返回 (新背包, 报告)。

    - 只处理「背包里连一只该本体都没有」的 raceId（已有实例的原样保留，绝不覆盖真实养成）；
    - raceId 一律沿图鉴 groupRaceId 归到本体后再造实例（皮肤走本体模板）；
    - 实例号从 instance_base（默认 800 万）起顺延，避开真实背包实例；
    - 结果可直接喂给 from_formation(..., unowned_policy='template')、LineupGenome 与模拟器。

    报告结构：{"added": {本体: 实例号}, "skipped": [...], "warnings": [...]}。
    """
    roster = roster or {}
    src = src or {}
    base_roster = {"pets": list(roster.get("pets") or [])}
    for key, value in roster.items():
        if key != "pets":
            base_roster[key] = value
    bank = SpeciesFeatureBank(src, {"pets": list(base_roster["pets"])}, plugins={})
    owned = set(bank.base_of(pet.get("race_id")) for pet in base_roster["pets"]
                if isinstance(pet, dict))
    used = set(_as_int(pet.get("instance_id")) for pet in base_roster["pets"]
               if isinstance(pet, dict) and _as_int(pet.get("instance_id")) is not None)
    next_id = int(instance_base)
    report = {"added": {}, "skipped": [], "warnings": []}
    names = names or {}
    for race in species_ids or ():
        value = _as_int(race)
        if value is None:
            report["skipped"].append({"race_id": race, "reason": "raceId 不是整数"})
            continue
        base = bank.base_of(value) or value
        if base in owned:
            report["skipped"].append({"race_id": value, "base_race_id": base,
                                      "reason": "背包已有该本体实例"})
            continue
        while next_id in used:
            next_id += 1
        pet, warnings = _virtual_pet(src, base, next_id, names.get(base))
        if pet is None:
            report["skipped"].append({"race_id": value, "base_race_id": base,
                                      "reason": "；".join(warnings) or "模板不可用"})
            report["warnings"].extend(warnings)
            continue
        base_roster["pets"].append(pet)
        used.add(next_id)
        owned.add(base)
        report["added"][base] = next_id
        next_id += 1
        for note in warnings:
            if note not in report["warnings"]:
                report["warnings"].append(note)
    return base_roster, report


def augment_roster_with_virtual_species(roster, src, species_ids,
                                        instance_base=VIRTUAL_INSTANCE_BASE, names=None):
    """就地给背包追加虚拟满配实例（build_virtual_roster 的原地版），返回报告。"""
    merged, report = build_virtual_roster(roster, src, species_ids,
                                          instance_base=instance_base, names=names)
    roster["pets"] = merged["pets"]
    return report


# ---------------------------------------------------------------- 待验证插件红线

def find_unverified_plugins_in_lineup(lineup, src=None, roster=None, plugins=None,
                                     plugins_dir=None, bank=None):
    """阵容里状态为「待验证」的插件清单（D4 报告红线告警用）。

    覆盖两条登记路径：
    1. register[].races 或插件 ID 前缀（精灵:<raceId>:...）直接指向阵容里的本体；
    2. 词条类插件（ID 形如 词条:<名称>）在阵容单位的官方技能原文里被 [名称] 引用。

    返回 [{plugin_id, name, status, base_race_id, race_name, reason}]，按 (base_race_id, plugin_id) 排序。
    """
    if bank is None:
        bank = SpeciesFeatureBank(src or {}, roster or {}, plugins=plugins,
                                  plugins_dir=plugins_dir)
    if isinstance(lineup, (list, tuple)) and all(
            isinstance(item, int) and not isinstance(item, bool) for item in lineup):
        bases = set(int(bank.base_of(item) or item) for item in lineup)
    else:
        side = bank.resolve_side(lineup)
        bases = set(side.base_ids())
    out = []
    seen = set()
    for base in sorted(bases):
        for plugin_id in bank.unverified_plugins(base):
            key = (base, plugin_id)
            if key in seen:
                continue
            seen.add(key)
            plugin = (bank.plugins or {}).get(plugin_id) or {}
            out.append({"plugin_id": plugin_id, "name": str(plugin.get("name") or ""),
                        "status": "待验证", "base_race_id": int(base),
                        "race_name": bank.name_of(base), "reason": "race_register"})
        text = bank.species_text(base) or ""
        for plugin_id, plugin in (bank.plugins or {}).items():
            if not isinstance(plugin, dict) or plugin.get("status") != "待验证":
                continue
            if not str(plugin_id).startswith("词条:"):
                continue
            entry = str(plugin_id).split(":", 1)[1]
            if not entry or ("[" + entry + "]") not in text:
                continue
            key = (base, plugin_id)
            if key in seen:
                continue
            seen.add(key)
            out.append({"plugin_id": str(plugin_id), "name": str(plugin.get("name") or ""),
                        "status": "待验证", "base_race_id": int(base),
                        "race_name": bank.name_of(base), "reason": "entry_reference"})
    out.sort(key=lambda item: (item["base_race_id"], item["plugin_id"]))
    return out


# ---------------------------------------------------------------- 双边对阵张量

#: 场景名 -> 上下文 One-Hot 下标（0 排位 / 1 竞技场 / 2 传奇 / 3 其他）
SCENE_INDEX = {"ranked": 0, "排位赛": 0, "paiwei": 0, "rank": 0,
               "arena": 1, "classic": 1, "经典竞技场": 1, "竞技场": 1,
               "legend": 2, "传奇竞技场": 2, "传奇": 2}

#: 速度差归一化尺度（1 点速度 ≈ 0.5% 先手概率；实测主流阵容速度差 0~400）
SPEED_SCALE = 200.0
#: 先手概率的 logistic 尺度
FIRST_SIDE_SCALE = 120.0


def scene_index(scene):
    """场景表达 -> 上下文 One-Hot 下标（认不出的按「其他」=3）。"""
    if scene is None:
        return 3
    text = str(scene).strip()
    if text in SCENE_INDEX:
        return SCENE_INDEX[text]
    lower = text.lower()
    for key, index in SCENE_INDEX.items():
        if key and key in lower:
            return index
    return 3


@dataclass
class MatchupFeatures:
    """一次双边对阵的全部特征（D3 直接吃张量，D2 吃 tabular 视图）。"""

    atk_units: np.ndarray
    def_units: np.ndarray
    atk_mask: np.ndarray
    def_mask: np.ndarray
    atk_species_idx: np.ndarray
    def_species_idx: np.ndarray
    context: np.ndarray
    atk_elements: np.ndarray
    def_elements: np.ndarray
    atk_side: Optional[ResolvedSide] = None
    def_side: Optional[ResolvedSide] = None
    scene: str = ""
    buff_id: Optional[int] = None
    atk_affix: int = 0
    def_affix: int = 0

    def as_dict(self):
        """轻量视图（不含面板/基因对象，便于日志与断言）。"""
        return {"atk_units": self.atk_units.shape, "def_units": self.def_units.shape,
                "context": self.context.shape, "scene": self.scene,
                "buff_id": self.buff_id, "atk_affix": self.atk_affix,
                "def_affix": self.def_affix,
                "atk_species": [int(x) for x in self.atk_species_idx],
                "def_species": [int(x) for x in self.def_species_idx]}


def _element_index_array(bank, side):
    """9 格主属性下标数组（-1 = 空位或未知属性）。"""
    out = np.full(SLOT_COUNT, -1, dtype=np.int8)
    for slot, item in enumerate(side.slots):
        if item is None:
            continue
        code = bank.element_of(item.base_race_id)
        if code in ELEMENT_CODES:
            out[slot] = ELEMENT_CODES.index(code)
    return out


def _side_speed(side):
    """先手口径的全队速度：只计上阵主精灵（与 engine 的 relation.kind is None 同口径）。"""
    total = 0.0
    for item in side.slots:
        if item is None or item.role == "link":
            continue
        total += _as_float((item.panel or {}).get("速度"), 0.0)
    return total


def _side_speed_max(side):
    values = [_as_float((item.panel or {}).get("速度"), 0.0)
              for item in side.slots if item is not None and item.role != "link"]
    return max(values) if values else 0.0


def _side_power(side):
    return sum(_as_float(item.power_max, 0.0) for item in side.slots if item is not None)


def _hero_count(bank, side):
    if side.hero_skill_id is None:
        return 0
    return sum(1 for item in side.slots
               if item is not None and bank._grants(item.base_race_id, "heroSkillNo",
                                                    side.hero_skill_id))


def _psychic_count(bank, side):
    if side.psychic_skill_id is None:
        return 0
    return sum(1 for item in side.slots
               if item is not None and bank._grants(item.base_race_id, "psychicsSkillNo",
                                                    side.psychic_skill_id))


def context_vector(atk_side, def_side, bank, scene="ranked", buff_id=None,
                   attacker_affix=None, defender_affix=None):
    """双方阵容 -> 全局上下文（D_CTX 维 float32）。"""
    out = np.zeros(D_CTX, dtype=np.float32)
    index = scene_index(scene)
    out[index] = 1.0
    buff = _as_int(buff_id)
    if buff is not None:
        out[CTX_OFFSET_MAP["buff_present"][0]] = 1.0
        for key in ("buff_22", "buff_24", "buff_25", "buff_26"):
            if buff == int(key.split("_")[1]):
                out[CTX_OFFSET_MAP[key][0]] = 1.0
        out[CTX_OFFSET_MAP["buff_scaled"][0]] = _clip(buff / 26.0, 0.0, 1.5)
    atk_affix = int(attacker_affix if attacker_affix is not None else (atk_side.affix or 0))
    def_affix = int(defender_affix if defender_affix is not None else (def_side.affix or 0))
    atk_affix = max(0, min(9, atk_affix))
    def_affix = max(0, min(9, def_affix))
    out[CTX_OFFSET_MAP["atk_affix"][0] + atk_affix] = 1.0
    out[CTX_OFFSET_MAP["def_affix_scaled"][0]] = def_affix / 9.0
    atk_speed, def_speed = _side_speed(atk_side), _side_speed(def_side)
    margin = (atk_speed - def_speed) / SPEED_SCALE
    out[CTX_OFFSET_MAP["speed_margin"][0]] = _clip(margin, -3.0, 3.0)
    out[CTX_OFFSET_MAP["speed_margin_abs"][0]] = _clip(abs(margin), 0.0, 3.0)
    out[CTX_OFFSET_MAP["max_speed_diff"][0]] = _clip(
        abs(_side_speed_max(atk_side) - _side_speed_max(def_side)) / SPEED_SCALE, 0.0, 3.0)
    atk_power, def_power = _side_power(atk_side), _side_power(def_side)
    total = atk_power + def_power
    out[CTX_OFFSET_MAP["power_margin"][0]] = _clip(
        (atk_power - def_power) / total if total > 0 else 0.0, -1.0, 1.0)
    first = 1.0 if atk_speed >= def_speed else 0.0
    out[CTX_OFFSET_MAP["first_side"][0]] = first
    out[CTX_OFFSET_MAP["first_side_prob"][0]] = _clip(
        1.0 / (1.0 + math.exp(_clip(-(atk_speed - def_speed) / FIRST_SIDE_SCALE, -30.0, 30.0))),
        0.0, 1.0)
    out[CTX_OFFSET_MAP["def_unit_count"][0]] = def_side.unit_count() / float(SLOT_COUNT)
    out[CTX_OFFSET_MAP["hero_count_diff"][0]] = float(_hero_count(bank, atk_side)
                                                      - _hero_count(bank, def_side))
    out[CTX_OFFSET_MAP["psychic_count_diff"][0]] = float(_psychic_count(bank, atk_side)
                                                         - _psychic_count(bank, def_side))
    out[CTX_OFFSET_MAP["contract_count_diff"][0]] = float(
        sum(1 for item in atk_side.slots if item is not None and item.role == "link")
        - sum(1 for item in def_side.slots if item is not None and item.role == "link"))
    out[CTX_OFFSET_MAP["carried_count_diff"][0]] = float(len(atk_side.carried)
                                                         - len(def_side.carried))
    out, fixed = _finite(out)
    return out, fixed


def _require_bank(src, roster):
    """没有现成知识库时用 src/roster 新建；两者都缺时给出明确中文原因（不静默造空库）。"""
    if not src:
        raise ValueError("extract_* 需要 bank 或 src（官方资源），否则无法解析面板与身份特征")
    return SpeciesFeatureBank(src, roster or {})


def extract_global_context(attacker_input, defender_input, scene="ranked", buff_id=None,
                          attacker_affix=None, defender_affix=None, bank=None,
                          src=None, roster=None):
    """双边阵容 -> 全局上下文向量（D_CTX 维 float32）。"""
    bank = bank or _require_bank(src, roster)
    atk = bank.resolve_side(attacker_input)
    deff = bank.resolve_side(defender_input)
    vector, _fixed = context_vector(atk, deff, bank, scene=scene, buff_id=buff_id,
                                    attacker_affix=attacker_affix,
                                    defender_affix=defender_affix)
    return vector


def extract_matchup_tensors(attacker_input, defender_input, scene="ranked", buff_id=None,
                            attacker_affix=None, defender_affix=None, bank=None,
                            src=None, roster=None, atk_side_key=None, def_side_key=None):
    """双边对阵张量（D3 主入口）。

    参数
    ----
    attacker_input / defender_input：LineupGenome、AQ...LEGEND 代码字符串、lineup dict
        （mains/links/hero/psychic/transforms）、formation_code.decode 结构，或已装配的
        units 列表（含真实面板，推荐守阵走这条）。
    scene / buff_id：场景标签与排位防御之力 id（None = 无）。
    attacker_affix / defender_affix：阵型加成（None = 取基因里的 affix）。
    atk_side_key / def_side_key：外部缓存键（如 attacker signature / defender_hash），
        给定时复用已解析的侧视图（守阵在 1 万条样本里只解析一次）。

    **atk_side_key 非给不可（2026-12-09 D4a 实测）**：守阵 dict 的解析链是
    `_genome_from_opponent` -> `inputs._assemble` -> `_report_race_info` -> `race_info`，
    单条约 46 ms（`formation_code.race_info` 每次整表重扫 1.18 M 次 `base_race_of`）。
    2.1 万条样本里只有 529 套独立攻阵 / 230 个守阵：不给攻方缓存键时，21,387 条样本
    要把同一批攻阵重解析 40 次（实测 496.7 s）；给了之后只解析 759 次（529 攻阵 + 230
    守阵），实测 **张量 14.25 s / 表格 20.19 s**（攻方侧缓存命中率 99.1%，提速 25~35 倍）。
    所以 `tools/ml_train.build_feature_matrix` 与 `trainer.build_tensor_batch` 都必须
    把样本里的 `attacker_sig` 传进来。

    返回 MatchupFeatures：
        atk_units / def_units (9, D_UNIT) float32、atk_mask / def_mask (9,)、
        atk_species_idx / def_species_idx (9,) int64、context (D_CTX,) float32。
    """
    bank = bank or _require_bank(src, roster)
    atk = bank.resolve_side(attacker_input, side_key=atk_side_key)
    deff = bank.resolve_side(defender_input, side_key=def_side_key)
    atk_units = bank.unit_matrix(atk)
    def_units = bank.unit_matrix(deff)
    context, fixed = context_vector(atk, deff, bank, scene=scene, buff_id=buff_id,
                                    attacker_affix=attacker_affix,
                                    defender_affix=defender_affix)
    bank._stats["non_finite_fixed"] += fixed
    features = MatchupFeatures(
        atk_units=atk_units, def_units=def_units,
        atk_mask=atk.mask(), def_mask=deff.mask(),
        atk_species_idx=atk.slot_base_ids(), def_species_idx=deff.slot_base_ids(),
        context=context,
        atk_elements=bank.element_array(atk),
        def_elements=bank.element_array(deff),
        atk_side=atk, def_side=deff,
        scene=str(scene), buff_id=_as_int(buff_id),
        atk_affix=int(attacker_affix if attacker_affix is not None else (atk.affix or 0)),
        def_affix=int(defender_affix if defender_affix is not None else (deff.affix or 0)))
    features.bank = bank
    return features


# ---------------------------------------------------------------- 表格特征（D2 LightGBM）

#: 表格特征的分组（名称, 维数）
TABULAR_BLOCKS = (
    ("atk_mean", D_UNIT),
    ("atk_max", D_UNIT),
    ("atk_sum", D_UNIT),
    ("def_mean", D_UNIT),
    ("def_max", D_UNIT),
    ("def_sum", D_UNIT),
    ("diff_mean", D_UNIT),
    ("diff_sum", D_UNIT),
    ("position", 6),
    ("row_count", 6),
    ("restraint", 7),
    ("mech_pair", 4 * len(KEY_MECH_PAIRS) + 1),
    ("context", D_CTX),
)

#: 表格特征总维数
D_TABULAR = int(sum(width for _name, width in TABULAR_BLOCKS))

TABULAR_OFFSETS = _block_offsets(TABULAR_BLOCKS)
TABULAR_OFFSET_MAP = dict((name, (start, stop)) for name, start, stop in TABULAR_OFFSETS)

POSITION_NAMES = ("atk_front", "atk_mid", "atk_back", "def_front", "def_mid", "def_back")
ROW_COUNT_NAMES = ("atk_row_0", "atk_row_1", "atk_row_2", "def_row_0", "def_row_1", "def_row_2")
RESTRAINT_NAMES = ("restraint_mean", "restraint_same_row", "restraint_same_col",
                   "restraint_max", "restraint_min", "restraint_advantage_share",
                   "restraint_disadvantage_share")

#: 批量表格特征的栈式分块大小（(B, 9, D_UNIT) float32 约 B x 5.6 KB）
TABULAR_CHUNK = 2048

#: 机制配对的标签下标（模块加载时算一次）
_MECH_PAIR_MY = np.asarray([MECH_TAGS.index(item[0]) for item in KEY_MECH_PAIRS], dtype=np.intp)
_MECH_PAIR_ENEMY = np.asarray([MECH_TAGS.index(item[1]) for item in KEY_MECH_PAIRS], dtype=np.intp)
#: 九宫格行列下标（row = slot % 3、depth = slot // 3）
_SLOT_ROWS = np.arange(SLOT_COUNT) % ROWS
_SLOT_DEPTHS = np.arange(SLOT_COUNT) // ROWS
_SLOT_ROW_EQ = (_SLOT_ROWS[:, None] == _SLOT_ROWS[None, :])
_SLOT_COL_EQ = (_SLOT_DEPTHS[:, None] == _SLOT_DEPTHS[None, :])
_DEPTH_ONEHOT = np.eye(3, dtype=np.float32)[_SLOT_DEPTHS]
_ROW_ONEHOT = np.eye(3, dtype=np.float32)[_SLOT_ROWS]


def tabular_feature_names():
    """表格特征（D_TABULAR 维）逐维名称（与 extract_tabular_features 一一对应）。"""
    unit_names = unit_feature_names()
    out = []
    for block in ("atk_mean", "atk_max", "atk_sum", "def_mean", "def_max", "def_sum",
                  "diff_mean", "diff_sum"):
        out.extend("%s:%s" % (block, name) for name in unit_names)
    out.extend("position:%s" % name for name in POSITION_NAMES)
    out.extend("row_count:%s" % name for name in ROW_COUNT_NAMES)
    out.extend("restraint:%s" % name for name in RESTRAINT_NAMES)
    for my_tag, enemy_tag, _label in KEY_MECH_PAIRS:
        out.append("mech_pair:%s_vs_%s:both" % (my_tag, enemy_tag))
        out.append("mech_pair:%s_vs_%s:my_has" % (my_tag, enemy_tag))
        out.append("mech_pair:%s_vs_%s:enemy_has" % (my_tag, enemy_tag))
        out.append("mech_pair:%s_vs_%s:enemy_uncovered" % (my_tag, enemy_tag))
    out.append("mech_pair:enemy_uncovered_total")
    out.extend("context:%s" % name for name in context_feature_names())
    if len(out) != D_TABULAR:                                  # pragma: no cover - 自检
        raise AssertionError("表格特征名称数与 D_TABULAR 不一致：%d != %d" % (len(out), D_TABULAR))
    return out


def feature_names():
    """表格特征逐维名称（D2 LightGBM 训练列名；与 tabular_feature_names 同义）。"""
    return tabular_feature_names()


def _restraint_table(bank):
    """属性克制表 -> 8x8 numpy 矩阵（缺项按 1.0 处理，即无克制关系）。"""
    cached = getattr(bank, "_restraint_matrix", None)
    if cached is not None:
        return cached
    coeffs = (bank.restraint or {}).get("coeffs") or {}
    matrix = np.ones((len(ELEMENT_CODES), len(ELEMENT_CODES)), dtype=np.float32)
    for row_index, row_code in enumerate(ELEMENT_CODES):
        row = coeffs.get(row_code) or coeffs.get(int(row_code)) or {}
        if not isinstance(row, dict):
            continue
        for col_index, col_code in enumerate(ELEMENT_CODES):
            value = row.get(col_code)
            if value is None:
                value = row.get(int(col_code))
            if value is not None:
                matrix[row_index, col_index] = _clip(_as_float(value, 1.0), 0.0, 3.0)
    bank._restraint_matrix = matrix
    return matrix


def bind_bank(matchup, bank):
    """把知识库绑定到 MatchupFeatures（属性克制矩阵统计要用 src 的克制表）。"""
    matchup.bank = bank
    return matchup


def matchups_bank(matchup):
    """取 MatchupFeatures 绑定的知识库（没有时建一个空壳，克制统计按无克制处理）。"""
    bank = getattr(matchup, "bank", None)
    if bank is None:
        bank = SpeciesFeatureBank({}, {})
    return bank


def _aggregates(units, mask):
    """(9, D) 单位矩阵 + 掩码 -> (mean, max, sum)；空侧全 0。"""
    count = float(mask.sum())
    weighted = units * mask[:, None]
    if count <= 0:
        zeros = np.zeros(D_UNIT, dtype=np.float32)
        return zeros, zeros.copy(), zeros.copy()
    mean = weighted.sum(axis=0) / count
    masked_min = np.where(mask[:, None] > 0, units, np.float32(-1.0e9))
    maximum = masked_min.max(axis=0)
    maximum = np.where(maximum <= np.float32(-1.0e8), 0.0, maximum)
    total = weighted.sum(axis=0)
    return (np.asarray(mean, dtype=np.float32), np.asarray(maximum, dtype=np.float32),
            np.asarray(total, dtype=np.float32))


def _restraint_stats(matchup, bank):
    """同排/同列属性克制矩阵统计（7 维）。"""
    out = np.zeros(7, dtype=np.float32)
    out[1] = 1.0
    out[2] = 1.0
    atk_valid = np.where((matchup.atk_mask > 0) & (matchup.atk_elements >= 0))[0]
    def_valid = np.where((matchup.def_mask > 0) & (matchup.def_elements >= 0))[0]
    if atk_valid.size == 0 or def_valid.size == 0:
        return out
    matrix = _restraint_table(bank)
    size = len(ELEMENT_CODES)
    rows = matrix[np.clip(matchup.atk_elements[atk_valid], 0, size - 1)]
    sub = rows[:, np.clip(matchup.def_elements[def_valid], 0, size - 1)]
    mask = np.ones(sub.shape, dtype=bool)
    out[0] = float(sub[mask].mean())
    same_row = (atk_valid[:, None] % ROWS) == (def_valid[None, :] % ROWS)
    same_col = (atk_valid[:, None] // ROWS) == (def_valid[None, :] // ROWS)
    out[1] = float(sub[same_row].mean()) if np.any(same_row) else 1.0
    out[2] = float(sub[same_col].mean()) if np.any(same_col) else 1.0
    out[3] = float(sub.max())
    out[4] = float(sub.min())
    out[5] = float((sub > 1.2).mean())
    out[6] = float((sub < 0.8).mean())
    return out


def _mech_pair_stats(matchup):
    """关键机制攻防配对（4 * 配对数 + 1 维）。"""
    start, stop = UNIT_OFFSET_MAP["mech"]
    atk_counts = (matchup.atk_units[:, start:stop] * matchup.atk_mask[:, None]).sum(axis=0)
    def_counts = (matchup.def_units[:, start:stop] * matchup.def_mask[:, None]).sum(axis=0)
    out = np.zeros(4 * len(KEY_MECH_PAIRS) + 1, dtype=np.float32)
    uncovered_total = 0.0
    for index, (my_tag, enemy_tag, _label) in enumerate(KEY_MECH_PAIRS):
        my_has = float(atk_counts[MECH_TAGS.index(my_tag)] > 0)
        enemy_has = float(def_counts[MECH_TAGS.index(enemy_tag)] > 0)
        both = my_has * enemy_has
        uncovered = enemy_has * (1.0 - my_has)
        uncovered_total += uncovered
        base = index * 4
        out[base] = both
        out[base + 1] = my_has
        out[base + 2] = enemy_has
        out[base + 3] = uncovered
    out[-1] = uncovered_total
    return out


def _position_stats(matchup):
    """前后排站位分布（6 维）与各横排人数（6 维），按格数归一。"""
    position = np.zeros(6, dtype=np.float32)
    rows = np.zeros(6, dtype=np.float32)
    for slot in range(SLOT_COUNT):
        depth = slot // ROWS
        row = slot % ROWS
        if matchup.atk_mask[slot] > 0:
            position[depth] += 1.0
            rows[row] += 1.0
        if matchup.def_mask[slot] > 0:
            position[3 + depth] += 1.0
            rows[3 + row] += 1.0
    position /= float(SLOT_COUNT)
    rows /= float(SLOT_COUNT)
    return position, rows


def extract_tabular_features(matchup):
    """MatchupFeatures -> 固定维度 1D 表格特征（float32，列名见 feature_names()）。"""
    if not isinstance(matchup, MatchupFeatures):
        raise TypeError("extract_tabular_features 需要 MatchupFeatures，收到 %r"
                        % (type(matchup).__name__,))
    out = np.zeros(D_TABULAR, dtype=np.float32)
    atk_mean, atk_max, atk_sum = _aggregates(matchup.atk_units, matchup.atk_mask)
    def_mean, def_max, def_sum = _aggregates(matchup.def_units, matchup.def_mask)
    cursor = 0
    for block in (atk_mean, atk_max, atk_sum, def_mean, def_max, def_sum,
                  atk_mean - def_mean, atk_sum - def_sum):
        out[cursor:cursor + D_UNIT] = block
        cursor += D_UNIT
    position, rows = _position_stats(matchup)
    out[cursor:cursor + 6] = position
    cursor += 6
    out[cursor:cursor + 6] = rows
    cursor += 6
    out[cursor:cursor + 7] = _restraint_stats(matchup, matchups_bank(matchup))
    cursor += 7
    pair = _mech_pair_stats(matchup)
    out[cursor:cursor + pair.size] = pair
    cursor += pair.size
    out[cursor:cursor + D_CTX] = matchup.context
    out, _fixed = _finite(out)
    return out


def _restraint_stats_batch(matchups, bank):
    """批量属性克制统计（B, 7）。"""
    batch = len(matchups)
    out = np.zeros((batch, 7), dtype=np.float32)
    out[:, 1] = 1.0
    out[:, 2] = 1.0
    atk_elements = np.stack([item.atk_elements for item in matchups])
    def_elements = np.stack([item.def_elements for item in matchups])
    atk_mask = np.stack([item.atk_mask for item in matchups]) > 0
    def_mask = np.stack([item.def_mask for item in matchups]) > 0
    valid_a = atk_mask & (atk_elements >= 0)
    valid_d = def_mask & (def_elements >= 0)
    if not valid_a.any() or not valid_d.any():
        return out
    matrix = _restraint_table(bank)
    size = len(ELEMENT_CODES)
    atk_index = np.clip(atk_elements, 0, size - 1)[:, :, None]          # (b, 9, 1)
    def_index = np.clip(def_elements, 0, size - 1)[:, None, :]          # (b, 1, 9)
    sub = matrix[atk_index, def_index]                                  # (b, 9, 9) 广播取值
    mask = (valid_a[:, :, None] & valid_d[:, None, :]).astype(np.float32)
    counts = mask.sum(axis=(1, 2))
    safe = np.maximum(counts, 1.0)
    out[:, 0] = (sub * mask).sum(axis=(1, 2)) / safe
    same_row = mask * _SLOT_ROW_EQ[None, :, :].astype(np.float32)
    same_col = mask * _SLOT_COL_EQ[None, :, :].astype(np.float32)
    row_counts = same_row.sum(axis=(1, 2))
    col_counts = same_col.sum(axis=(1, 2))
    out[:, 1] = np.where(row_counts > 0,
                         (sub * same_row).sum(axis=(1, 2)) / np.maximum(row_counts, 1.0), 1.0)
    out[:, 2] = np.where(col_counts > 0,
                         (sub * same_col).sum(axis=(1, 2)) / np.maximum(col_counts, 1.0), 1.0)
    masked = np.where(mask > 0, sub, np.float32(0.0))
    out[:, 3] = np.where(counts > 0, masked.max(axis=(1, 2)), 0.0)
    huge = np.where(mask > 0, sub, np.float32(1.0e9))
    out[:, 4] = np.where(counts > 0, huge.min(axis=(1, 2)), 0.0)
    out[:, 5] = ((sub > 1.2) & (mask > 0)).sum(axis=(1, 2)) / safe
    out[:, 6] = ((sub < 0.8) & (mask > 0)).sum(axis=(1, 2)) / safe
    return out


def _mech_pair_stats_batch(atk_weighted, def_weighted):
    """批量关键机制配对（B, 4 * 配对数 + 1）。"""
    start, stop = UNIT_OFFSET_MAP["mech"]
    atk_counts = atk_weighted[:, :, start:stop].sum(axis=1)
    def_counts = def_weighted[:, :, start:stop].sum(axis=1)
    my_has = (atk_counts[:, _MECH_PAIR_MY] > 0).astype(np.float32)
    enemy_has = (def_counts[:, _MECH_PAIR_ENEMY] > 0).astype(np.float32)
    both = my_has * enemy_has
    uncovered = enemy_has * (1.0 - my_has)
    stacked = np.stack([both, my_has, enemy_has, uncovered], axis=2).reshape(my_has.shape[0], -1)
    return np.concatenate([stacked, uncovered.sum(axis=1, keepdims=True)], axis=1)


def _tabular_chunk(matchups, bank, out, offset):
    """一批 MatchupFeatures -> 表格特征（栈式向量化，写进 out[offset:offset+b]）。"""
    batch = len(matchups)
    if not batch:
        return
    atk = np.stack([item.atk_units for item in matchups]).astype(np.float32, copy=False)
    deff = np.stack([item.def_units for item in matchups]).astype(np.float32, copy=False)
    atk_mask = np.stack([item.atk_mask for item in matchups]).astype(np.float32, copy=False)
    def_mask = np.stack([item.def_mask for item in matchups]).astype(np.float32, copy=False)
    n_atk = atk_mask.sum(axis=1)
    n_def = def_mask.sum(axis=1)
    atk_weighted = atk * atk_mask[:, :, None]
    def_weighted = deff * def_mask[:, :, None]
    atk_sum = atk_weighted.sum(axis=1)
    def_sum = def_weighted.sum(axis=1)
    atk_mean = atk_sum / np.maximum(n_atk, 1.0)[:, None]
    def_mean = def_sum / np.maximum(n_def, 1.0)[:, None]
    atk_max = np.where(atk_mask[:, :, None] > 0, atk, np.float32(-1.0e9)).max(axis=1)
    def_max = np.where(def_mask[:, :, None] > 0, deff, np.float32(-1.0e9)).max(axis=1)
    atk_max = np.where(atk_max <= np.float32(-1.0e8), 0.0, atk_max)
    def_max = np.where(def_max <= np.float32(-1.0e8), 0.0, def_max)
    cursor = 0
    for block in (atk_mean, atk_max, atk_sum, def_mean, def_max, def_sum,
                  atk_mean - def_mean, atk_sum - def_sum):
        out[offset:offset + batch, cursor:cursor + D_UNIT] = block
        cursor += D_UNIT
    atk_depth = atk_mask @ _DEPTH_ONEHOT / float(SLOT_COUNT)
    def_depth = def_mask @ _DEPTH_ONEHOT / float(SLOT_COUNT)
    atk_rows = atk_mask @ _ROW_ONEHOT / float(SLOT_COUNT)
    def_rows = def_mask @ _ROW_ONEHOT / float(SLOT_COUNT)
    out[offset:offset + batch, cursor:cursor + 6] = np.concatenate([atk_depth, def_depth], axis=1)
    cursor += 6
    out[offset:offset + batch, cursor:cursor + 6] = np.concatenate([atk_rows, def_rows], axis=1)
    cursor += 6
    out[offset:offset + batch, cursor:cursor + 7] = _restraint_stats_batch(matchups, bank)
    cursor += 7
    pair = _mech_pair_stats_batch(atk_weighted, def_weighted)
    out[offset:offset + batch, cursor:cursor + pair.shape[1]] = pair
    cursor += pair.shape[1]
    context = np.stack([item.context for item in matchups]).astype(np.float32, copy=False)
    out[offset:offset + batch, cursor:cursor + D_CTX] = context


def extract_tabular_batch(items, bank=None, src=None, roster=None):
    """批量构造表格特征矩阵（B, D_TABULAR）。

    items 可以是 MatchupFeatures，也可以是
    (attacker, defender, scene, buff_id, attacker_affix, defender_affix) 六元组
    或同名字典；后两种会现抽 MatchupFeatures（建议外部复用守阵 side_key 缓存）。

    实现分两条路：全是 MatchupFeatures 时按 TABULAR_CHUNK 分块做栈式向量化（1 万条亚秒级）；
    混入原始输入时逐条抽取后再分批向量化。
    """
    items = list(items or ())
    if not items:
        return np.zeros((0, D_TABULAR), dtype=np.float32)
    if bank is None and src is not None:
        bank = SpeciesFeatureBank(src, roster or {})
    matchups = []
    for item in items:
        if isinstance(item, MatchupFeatures):
            matchups.append(item)
        elif isinstance(item, dict):
            matchups.append(extract_matchup_tensors(
                item.get("attacker"), item.get("defender"),
                scene=item.get("scene", "ranked"), buff_id=item.get("buff_id"),
                attacker_affix=item.get("attacker_affix"),
                defender_affix=item.get("defender_affix"),
                bank=bank, src=src, roster=roster,
                atk_side_key=item.get("atk_side_key"), def_side_key=item.get("def_side_key")))
        else:
            values = list(item)
            while len(values) < 6:
                values.append(None)
            matchups.append(extract_matchup_tensors(
                values[0], values[1], scene=values[2] if values[2] is not None else "ranked",
                buff_id=values[3], attacker_affix=values[4], defender_affix=values[5],
                bank=bank, src=src, roster=roster))
    out = np.zeros((len(matchups), D_TABULAR), dtype=np.float32)
    for start in range(0, len(matchups), TABULAR_CHUNK):
        part = matchups[start:start + TABULAR_CHUNK]
        chunk_bank = bank if bank is not None else matchups_bank(part[0])
        _tabular_chunk(part, chunk_bank, out, start)
    out, _fixed = _finite(out)
    return out


__all__ = [
    "BASE_JOBS", "COUNTER_TAG_TO_MECH", "CTX_BLOCKS", "CTX_OFFSET_MAP", "D_CTX", "D_TABULAR",
    "D_UNIT", "ELEMENT_CODES", "ERAS", "KEY_MECH_PAIRS", "MECH_RULES", "MECH_TAGS",
    "MatchupFeatures", "PANEL_FEATURE_KEYS", "QUALITIES", "ResolvedSide", "SLOT_COUNT",
    "SPECIAL_JOBS", "SpeciesFeatureBank", "TABULAR_BLOCKS", "TABULAR_CHUNK", "UNIT_BLOCKS",
    "UNIT_OFFSET_MAP", "UnitSlot", "VIRTUAL_INSTANCE_BASE",
    "augment_roster_with_virtual_species", "bind_bank", "build_virtual_roster",
    "context_feature_names", "context_vector", "default_lingchu_path", "default_plugins_dir",
    "extract_global_context", "extract_matchup_tensors", "extract_tabular_batch",
    "extract_tabular_features", "feature_names", "find_unverified_plugins_in_lineup",
    "genome_from_units", "matchups_bank", "panel_vector", "resolve_genome", "scene_index",
    "tabular_feature_names", "unit_feature_names",
]
