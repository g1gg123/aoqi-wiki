# -*- coding: utf-8 -*-
"""通用缺口第 4 批用到的灵初真实原文（规格 `docs/research/2026-10-20-通用缺口第4批实现规格.md`）。

逐字取自当前官方资源（`src["skills"]` 与 `src["entries"]`，经 `aoqi_client.lingchu.clean_desc`
清洗：`<br>` 换成换行、去掉字体标签）。通灵形态技能的技能号与文本按 `src["dictionary"]` 的
`norSkillNo`/`ultSkillNo` 由本体 raceId+1 查到（可复核的对应关系写在常量旁）。条目说明来自
`src["entries"]`，用于核对词条语义（G2/G3/G4）。
"""

# ---- G1-1 女帝：本体 6964/6974 → 通灵形态 6965/6975（普攻、超杀原文相同）----
WOMEN_EMPEROR = 6964
WOMEN_EMPEROR_FORM = 6965
WOMEN_EMPEROR_DARK = 6974
WOMEN_EMPEROR_DARK_FORM = 6975
WOMEN_EMPEROR_BASE_NORMAL = "攻击1位精灵，造成100%攻击伤害"
WOMEN_EMPEROR_BASE_ULTIMATE = "攻击1位精灵，造成100%攻击伤害"
# 106965/206965：6965（神寓天命·女帝通灵形态）
WOMEN_EMPEROR_FORM_TEXT = ("攻击1位精灵，造成200%攻击伤害；\n"
                           "出手后，获得500点[格挡之力]，并获得[集中·全体]"
                           "（受到攻击后，若没有触发格挡或免疫，则移除[集中·全体]）")
WOMEN_EMPEROR_FORM_NORMAL = 106965
WOMEN_EMPEROR_FORM_ULTIMATE = 206965
# 106975/206975：6975（神预天命·女帝通灵形态）
WOMEN_EMPEROR_DARK_FORM_TEXT = ("攻击1位精灵，造成200%攻击伤害；\n"
                                "出手后，获得1100点[格挡之力]，并获得[集中·全体]"
                                "（受到攻击后，若没有触发格挡或免疫，则移除[集中·全体]）")
WOMEN_EMPEROR_DARK_FORM_NORMAL = 106975
WOMEN_EMPEROR_DARK_FORM_ULTIMATE = 206975
# [集中·全体] 的官方说明（src["entries"]）
CENTER_ENTRY_TEXT = "己阵其他精灵受到攻击时，将攻击目标修改为自身（己阵仅能同时存在1个[集中]效果）"

# ---- G1-2 无限未来：本体 7028/7042 → 通灵形态 7029/7043 ----
FUTURE = 7028
FUTURE_FORM = 7029
FUTURE_STAR = 7042
FUTURE_STAR_FORM = 7043
FUTURE_BASE_NORMAL = "攻击目标所在横排最后1位精灵，造成100%伤害"
FUTURE_BASE_ULTIMATE = "攻击目标所在横排最后1位精灵，造成100%伤害"
# 107029/207029：7029（远航·无限未来的通灵形态）
FUTURE_FORM_TEXT = ("出手前，根据当前大回合出手的次数获得额外效果：\n"
                    "第1次：令攻击目标减少气势100点（目标可消耗165点[抵抗之力]令该效果无效）；\n"
                    "第2次及以上：获得[伤害提升·100%]（持续1次出手）；出手后，降低敌阵2点通灵之魂；\n"
                    "攻击目标所在横排最后1位精灵，造成200%攻击伤害")
FUTURE_FORM_NORMAL = 107029
FUTURE_FORM_ULTIMATE = 207029
# 107043/207043：7043（星航·无限未来的通灵形态）：第 2 档末尾换成「获得2点通灵之魂，并降低敌阵4点」
FUTURE_STAR_FORM_TEXT = ("出手前，根据当前大回合出手的次数获得额外效果：\n"
                         "第1次：令攻击目标减少气势100点（目标可消耗165点[抵抗之力]令该效果无效）；\n"
                         "第2次及以上：获得[伤害提升·100%]（持续1次出手）；"
                         "出手后，获得2点通灵之魂，并降低敌阵4点通灵之魂；\n"
                         "攻击目标所在横排最后1位精灵，造成200%攻击伤害")
FUTURE_STAR_FORM_NORMAL = 107043
FUTURE_STAR_FORM_ULTIMATE = 207043

# ---- G1-3 究：本体 7301/7319 → 通灵形态 7302/7320 ----
JIU = 7301
JIU_FORM = 7302
JIU_WHITE = 7319
JIU_WHITE_FORM = 7320
JIU_BASE_NORMAL = "攻击1位精灵，造成100%攻击伤害"
JIU_BASE_ULTIMATE = "攻击1位精灵，造成100%攻击伤害"
# 107302：7302 通灵形态普攻；7302 的超杀号是 207301（与本体 7301 同一份 100% 文本）
JIU_FORM_NORMAL = 107302
JIU_FORM_ULTIMATE = 207301
JIU_FORM_NORMAL_TEXT = ("出手前，若攻击神盾或神平衡精灵，则获得[战意激增·450%]，否则获得[二段连击]"
                        "（上述效果每次完整出手仅触发1次）；\n攻击1位精灵，造成200%攻击伤害")
# 107320/207320：7320（万灵神冕·究通灵形态，普攻/超杀同一份文本）
JIU_WHITE_FORM_NORMAL = 107320
JIU_WHITE_FORM_ULTIMATE = 207320
JIU_WHITE_FORM_TEXT = JIU_FORM_NORMAL_TEXT

# ---- G1-4 诺雅：本体 7447/7471 → 通灵形态 7448/7472 ----
NYA_LIGHT = 7447
NYA_LIGHT_FORM = 7448
NYA_DARK = 7471
NYA_DARK_FORM = 7472
NYA_BASE_NORMAL = "攻击1位精灵，造成100%攻击伤害"
NYA_BASE_ULTIMATE = "攻击1位精灵，造成100%攻击伤害"
# 107448/207448：7448（昼夜引曙·诺雅通灵形态，150%）
NYA_LIGHT_FORM_NORMAL = 107448
NYA_LIGHT_FORM_ULTIMATE = 207448
NYA_LIGHT_FORM_TEXT = "攻击目标与敌阵最后1位精灵，造成150%攻击伤害"
# 107472/207472：7472（日月临曦·诺雅通灵形态，200%）
NYA_DARK_FORM_NORMAL = 107472
NYA_DARK_FORM_ULTIMATE = 207472
NYA_DARK_FORM_TEXT = "攻击目标与敌阵最后1位精灵，造成200%攻击伤害"

# ---- G2 至元御寰·极 7396 ----
ELEMENT_EXTREME = 7396
ELEMENT_EXTREME_NORMAL = 107396
ELEMENT_EXTREME_ULTIMATE = 207396
ELEMENT_EXTREME_NORMAL_TEXT = "攻击1位精灵，造成200%攻击伤害"
ELEMENT_EXTREME_ULTIMATE_TEXT = (
    "攻击1位精灵，造成200%攻击伤害；\n出手后，令自身获得自身50%基础生命值上限的灵盾值（可触发3次），"
    "并令敌阵下1位出手的精灵获得[灵力枷锁]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效；可触发3次）")
ELEMENT_SKILL_ID = 507396
ELEMENT_SKILL_TEXT = ("1.将1位精灵的属性变为神无极；\n"
                      "2.令全阵神无极精灵获得[元素活化]，并获得[至元御寰]（持续3个大回合）")
ELEMENT_EXTREME_LEGEND_ID = 927396
ELEMENT_EXTREME_LEGEND = (
    "1.拥有[灵初被动]；\n2.拥有免疫气势降低效果，[受伤降低·30%]；\n3.前3个大回合开始时，获得以下效果："
    "己阵完整回合结束后，存活的灵初元素极获得1层[无极灵力]与自身25%基础生命值上限的灵盾值"
    "（持续3个己阵完整回合）")
# 词条说明（src["entries"]）
WUJI_ENTRY_TEXT = ("获得第3层时，灵初元素极获得1次[瞬杀]；获得第6层时，令敌阵下1位出手的精灵获得[灵力枷锁]"
                   "（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）；每个大回合开始时层数清空")
ZHIYUAN_ENTRY_TEXT = "大回合内首次出手后，令灵初元素极获得1层[无极灵力]"

# ---- G3 解神 7545/7546：[解神灵力] ----
JIESHEN = 7545
JIESHEN_ALT = 7546
JIESHEN_NORMAL = 107545
JIESHEN_ULTIMATE = 207545
JIESHEN_LEGEND_ID = 927545
JIESHEN_NORMAL_TEXT = "攻击1位精灵，造成200%攻击伤害"
JIESHEN_ULTIMATE_TEXT = ("攻击1位精灵，造成400%攻击伤害；\n"
                         "出手后，获得1次[死亡复生·50%]（可触发3次），若自身有[龙尊权能]状态，"
                         "则额外获得[二段连击]并吸收敌阵3点通灵之魂")
JIESHEN_LEGEND_TEXT = (
    "1.拥有[灵初被动]和[龙尊觉醒]；\n2.拥有1次[死亡复生·50%]；\n3.进入战斗时，若自身有[龙尊权能]状态，"
    "则令自身获得[隐身]（持续3个大回合）与[解神掌控]，令敌阵极限战斗力最高1位神攻或神速精灵"
    "（若没有神攻或神速精灵则选择其他职业）获得[解神印记]")
# 词条说明（src["entries"]）：G3 要补的第二段
JIESHEN_POWER_ENTRY_TEXT = ("双方完整回合结束后，若己阵灵初解神拥有的[解神灵力]大于等于2点，则消耗2点[解神灵力]，"
                            "降低敌阵4点通灵之魂，并令敌阵下1位出手的精灵获得[灵力迷惑]"
                            "（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）")
CONFUSE_ENTRY_TEXT = "灵初负面，攻击时每位攻击目标都改为攻击自身"

# ---- G4 时朔天神·诺亚 6874 ----
NOAH_TIME = 6874
NOAH_TIME_NORMAL = 106874
NOAH_TIME_ULTIMATE = 206874
NOAH_TIME_LEGEND_ID = 926874
NOAH_TIME_NORMAL_TEXT = "攻击2位精灵，造成110%攻击伤害"
NOAH_TIME_ULTIMATE_TEXT = "出手前，获得暴击率永久提升20%；\n攻击4位精灵，造成220%攻击伤害"
# 与 tests/sim/generic_gaps_2_texts.py 的 NY874_LEGEND 逐字相同（两份都保留：本批单独核对用）
NOAH_TIME_LEGEND = (
    "1.拥有[灵初被动]；\n2.攻击非属性克制的目标伤害不会减少；首次死亡后，令自身恢复自身30%基础"
    "生命值上限的生命值，并获得[隐身]（持续1个完整回合）；\n3.恢复生命值后或获得[灵力枷锁]后，"
    "获得1次[连携]（有40%概率额外获得1次[回气储备]，未获得则下次获得概率增加至100%；可触发4次）；")
# 词条说明（src["entries"]）
RESERVE_ENTRY_TEXT = "灵初正面；出手前，若自身气势不足100，则恢复至100"
LIANXIE_ENTRY_TEXT = "在己阵精灵出手后，立刻出手1次（1个完整回合内全阵精灵最多合计获得4次[连携]）"
