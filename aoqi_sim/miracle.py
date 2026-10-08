"""灵初奇迹五王机制（规格 docs/research/2026-10-08-奇迹五王机制规格.md）。

- [灵初·奇迹共缔]：五王第一次出手前或第一次死亡后（先到者，只触发一次），把自己的专属奇迹追加到本阵营的
  释放顺序表末尾，并让己阵其他五王获得该奇迹（不论存活与否）。状态记在 Engine.miracle_release /
  miracle_held / miracle_own 里，由插件效果「奇迹持有」「奇迹共缔」写入。
- [奇迹连打]：持有该词条的单位超杀时，按持有的奇迹（按释放顺序）拆成多段连续出手，段的执行见 Engine.execute。
  每段的攻击骨架取该奇迹所属五王的超杀原文；效果写在 plugins/miracle/<奇迹名>.json，
  条件为 skill.miracle（本段奇迹名）与 miracle.extra_*（本段额外效果次数 c）。
- 额外效果次数 c（规格第一节第 5 条）：本段是首段或末段记 1；本段是施放者自己的专属奇迹且施放者持有的奇迹
  种类 ≥ 4 记 1；两者相加，首末同段只算 1 次。

本模块只放常量与纯函数；引擎状态与插件效果不在这里。常量表里的 raceId 只用于本模块与装配，
通用积木、条件与选择器不按 raceId 特判。
"""
import copy
import re

from .skills import parse_skill

# 五王本体 raceId → 专属奇迹名（皮肤按 base_race_id 归一）：星枢·帝释天、光衍·诺亚、繁森·阿瑞斯、炽煌·龙炎、黯影·修尔
OWN_MIRACLE = {7271: "星", 7266: "光", 7272: "灵", 7269: "炎", 7268: "影"}
MIRACLE_NAMES = ("星", "光", "灵", "炎", "影")
KING_RACES = frozenset(OWN_MIRACLE)
# 「灵初奇迹团队」= 五王 + 蜜蕊可 7274、7282（用户确认）；选择器按单位标签 TEAM_TAG 识别
TEAM_RACES = KING_RACES | frozenset((7274, 7282))
TEAM_TAG = "灵初奇迹团队"
# 持有词条「奇迹连打」时挂的状态名：引擎靠它决定超杀是否拆段
MIRACLE_STATUS = "奇迹连打"
# 五种奇迹的效果插件 ID（plugins/miracle/<名>.json）；每只五王都挂全部五份，只在 skill.miracle 命中时生效
PLUGIN_IDS = tuple("奇迹:%s" % name for name in MIRACLE_NAMES)
# 第 2 段起的额外出手类型（不进常规队列，不消耗连携次数）
EXTRA_KIND = "奇迹连打"
# 每种奇迹所属五王的超杀原文（与规格附录逐字一致，含换行）；段骨架由 skills.parse_skill 解析
ULTIMATE_TEXTS = {
    "星": "[星之奇迹]：\n"
          "出手前，若可触发额外效果，则额外获得[战意激增·500%]；\n"
          "攻击1位精灵，造成100%攻击伤害；\n"
          "出手后，降低敌阵2点通灵之魂",
    "光": "[光之奇迹]：\n"
          "出手前，若可触发额外效果，则获得[广域打击·2]（持续1次出手）；\n"
          "攻击2位精灵，造成220%攻击伤害；",
    "灵": "[灵之奇迹]：\n"
          "攻击1位精灵，造成100%攻击伤害；\n"
          "出手后，获得[生命补给·25%]（可触发3次）；"
          "若可触发额外效果，则额外令己阵生命上限最高的1位存活的灵初奇迹团队精灵获得自身100%基础生命值上限的灵盾值"
          "（可触发3次）、[集中·全体]（持续2个敌阵完整回合）",
    "炎": "[炎之奇迹]：\n"
          "攻击1位精灵，造成100%攻击伤害；\n"
          "出手后，令目标受到自身100%双攻最大值的毁灭伤害；"
          "若可触发额外效果，则额外令目标同横排所有存活精灵合计受到自身300%双攻最大值的毁灭伤害",
    "影": "[影之奇迹]：\n"
          "出手前，降低目标200点[格挡之力]；"
          "若可触发额外效果，则额外令己阵精灵获得闪避率提升500%（持续1次受击，全阵共享受击次数；可触发3次）；\n"
          "攻击1位精灵，造成100%攻击伤害",
}
# 段骨架：只取攻击相关字段（与 Engine._execute 读取的字段一致）
SKELETON_KEYS = ("count", "multiplier", "target_rule", "split_total", "rest_multiplier", "repeat")


# 骨架只取「攻击N位精灵，造成X%攻击伤害」这一句：整段原文的其他子句（如炎的「合计受到…毁灭伤害」）含「合计」，
# 会让 skills.parse_skill 把整段倍率判为未知，所以不把整段交给解析器
_ATTACK_CLAUSE = re.compile(r"攻击\d+位精灵，造成\d+(?:\.\d+)?%攻击伤害")


def _skeleton(text):
    match = _ATTACK_CLAUSE.search(text)
    attack = (parse_skill(match.group(0))["attack"] or {}) if match is not None else {}
    return {key: copy.deepcopy(attack[key]) for key in SKELETON_KEYS if key in attack}


SKELETONS = {name: _skeleton(text) for name, text in ULTIMATE_TEXTS.items()}


def build_segment_skill(skill, name):
    """段的技能条目：技能号、类别与其余字段沿用施放者的超杀，攻击骨架换成该奇迹所属五王的超杀原文。

    返回新字典，不修改原条目；带 miracle 字段，供插件条件 skill.miracle 读取。
    """
    if name not in SKELETONS:
        raise ValueError("未知的奇迹名 %r" % (name,))
    out = {key: value for key, value in skill.items() if key not in SKELETON_KEYS}
    out.update(copy.deepcopy(SKELETONS[name]))
    out["miracle"] = name
    return out


def extra_count(index, total, name, own, held_count):
    """本段的额外效果次数 c（规格第一节第 5 条）。

    index 为段序（从 0 起），total 为段数，name 为本段奇迹，own 为施放者自己的专属奇迹，
    held_count 为施放者持有的奇迹种类数。首段与末段记 1（首末同段只记 1 次），
    本段是施放者自己的专属奇迹且持有 ≥ 4 种时再加 1。
    """
    edge = 1 if index == 0 or index == total - 1 else 0
    own_bonus = 1 if own == name and held_count >= 4 else 0
    return edge + own_bonus
