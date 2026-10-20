# -*- coding: utf-8 -*-
"""通用缺口第 2 批用到的灵初真实原文（规格 `docs/research/2026-10-20-通用缺口第2批实现规格.md`）。

逐字取自 `output/lingchu.json` / 官方资源配置（经 `aoqi_client.lingchu.clean_desc` 清洗：`<br>`
换成换行、去掉字体标签）。按批次 A–F 分组存放，装配测试与解析测试共用。
"""
from aoqi_sim.skills import parse_skill
from tests.sim.simbuild import make_unit


def _skill(skill_id, text, kind):
    """技能原文 → 技能条目（攻击骨架 + 子句，按该技能位的官方类别补默认字段）。"""
    parsed = parse_skill(text)
    entry = {"id": skill_id, "multiplier": None, "count": 1, "clauses": parsed["clauses"]}
    entry.update(parsed["attack"] or {})
    entry["kind_hint"] = kind
    entry["kind_source"] = "官方 skillBaseType=%s" % ("普攻技" if kind == "normal" else "超杀技")
    entry["skill_class"] = "普攻技" if kind == "normal" else "超杀技"
    return entry


# ---- A：通灵形态技能（7560 昆吾的真实原文，通灵形态 = raceId+1 = 7561 创始圣灵）----
KW560 = 7560
KW560_PSYCHIC_SKILL = 807560
KW560_NORMAL = "攻击1位精灵，造成100%攻击伤害"
KW560_ULTIMATE = "攻击1位精灵，造成100%攻击伤害"
KW560_LEGEND = ("1.拥有[灵初被动]；\n2.拥有[受伤降低·30%]；\n3.进入战斗时，若己阵使用神火、神草、神水精灵中"
                "相同神属性精灵数量大于等于5位，则获得[创始合一]；若己阵使用神火、神草、神水、神无极精灵"
                "分别至少1位，且相同神属性精灵数量小于等于3位，则获得[创始开初]")
KW560_FORM_RACE = 7561
KW560_FORM_NORMAL = "攻击敌阵极限战斗力最高1位精灵，造成200%攻击伤害；\n出手后，获得[连击]"
KW560_FORM_ULTIMATE = "攻击敌阵极限战斗力最高1位精灵，造成200%攻击伤害；\n出手后，获得[连击]"
KW560_FORM_SKILL_IDS = (107561, 207561)
KW560_PSYCHIC_TEXT = (
    "每集齐14点通灵之魂，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%生命值上限的灵盾值"
    "（若自身死亡，则改为恢复20%生命值），然后立刻出手1次；\n通灵之魂收集方式：\n"
    "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
    "2.己阵完整回合结束后，若有任意神火、神草、神水、神无极精灵在完整回合内出手，获得5点通灵之魂；\n"
    "3.进入战斗时，获得5点通灵之魂")


def kunwu_unit(slot=4, team=0):
    """7560 昆吾：本体普攻/超杀 + 通灵形态技能（自带 807560 的通灵技数据，不含 spec）。"""
    unit = make_unit(team, 104 if slot == 4 else 7560 + slot, slot, race_id=KW560, base_race_id=KW560)
    unit["skills"] = {
        "normal": _skill(107560, KW560_NORMAL, "normal"),
        "ultimate": _skill(207560, KW560_ULTIMATE, "ultimate"),
    }
    unit["psychic"] = {"skill_id": KW560_PSYCHIC_SKILL, "spec": None, "form": {
        "race_id": KW560_FORM_RACE,
        "normal": _skill(KW560_FORM_SKILL_IDS[0], KW560_FORM_NORMAL, "normal"),
        "ultimate": _skill(KW560_FORM_SKILL_IDS[1], KW560_FORM_ULTIMATE, "ultimate"),
    }}
    return unit


# ---- B：通灵灵盾/复活的基数写法 ----
# 「生命值上限」写法（20 只，例：7560、7471）；「基础生命值上限」写法（5 只，例：6471）
PSYCHIC_MAX_HP_TEXT = KW560_PSYCHIC_TEXT
DARK471 = 6471
DARK471_PSYCHIC_SKILL = 806471
DARK471_PSYCHIC_TEXT = (
    "每集齐12点通灵之魂，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%基础生命值上限的"
    "灵盾值（若自身死亡，则改为恢复20%基础生命值上限的生命值），然后立刻出手1次；\n通灵之魂收集方式：\n"
    "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
    "2.己阵完整回合结束后，若有任意灵初梦之队精灵在完整回合内出手，获得3点通灵之魂，"
    "且每有1位未拥有[幻梦成真]的灵初梦之队精灵就额外获得1点通灵之魂")
NY471 = 7471
NY471_PSYCHIC_TEXT = (
    "每集齐14点通灵之魂，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%生命值上限的灵盾值"
    "（若自身死亡，则改为恢复20%生命值），然后立刻出手1次；\n通灵之魂收集方式：\n"
    "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
    "2.己阵完整回合结束后，若有任意神光、神暗、神灵、神无极精灵在完整回合内出手，获得5点通灵之魂；\n"
    "3.进入战斗时，获得5点通灵之魂")

# ---- D：6874 时朔天神·诺亚（「恢复生命值后或获得[灵力枷锁]后」）----
NY874 = 6874
NY874_LEGEND = ("1.拥有[灵初被动]；\n2.攻击非属性克制的目标伤害不会减少；首次死亡后，令自身恢复自身30%基础"
                "生命值上限的生命值，并获得[隐身]（持续1个完整回合）；\n3.恢复生命值后或获得[灵力枷锁]后，"
                "获得1次[连携]（有40%概率额外获得1次[回气储备]，未获得则下次获得概率增加至100%；可触发4次）；")

# ---- E：两只建不出战斗输入的灵初 ----
YAO056 = 7056
YAO056_NORMAL = "攻击敌阵最后1位精灵，造成200%攻击伤害"
YAO056_ULTIMATE = "攻击敌阵最后1位精灵，造成400%攻击伤害；\n出手后，令己阵女性精灵获得1次[免疫]（全阵共享1次；可触发3次）"
YAO056_LEGEND = "1.拥有[灵初被动]；\n2.攻击属性克制的目标后，降低敌阵1点通灵之魂；\n3.出手后，若自身拥有[连携]，则获得2点通灵之魂（每个大回合可触发2次）；"
KYA217 = 7217
KYA217_NORMAL = "攻击1位精灵，造成200%攻击伤害"
KYA217_ULTIMATE = ("出手前，令自身所在横排站位最前的神速精灵获得1次[圣庭之种]（可触发3次）；\n"
                   "攻击1位精灵，造成200%攻击伤害；\n出手后，吸收敌阵2点通灵之魂")
KYA217_LEGEND = "1.拥有[灵初被动]；\n2.拥有免疫气势降低效果，[伤害提升·20%]；\n3.受到伤害后，降低敌阵2点通灵之魂（可触发3次）；"

# 出处：官方技能表 src["skills"] 806254/806248（2026-10-20 资源版本逐字核对，去掉 <br>/font 标签）。
# 出处：docs/research/2026-10-19-PVP高出场灵初机制研究/第1批-汇总.md 的引文；通灵技不在 output/lingchu.json 技能表里，未再用官方资源逐字复核。
REVERSED_PSYCHIC_TEXTS = {
    806254: "每集齐10点通灵之魂，触发通灵：解除初级负面效果、控制技、无法回血效果、[疗愈衰减]，"
            "恢复满血并化身为通灵形态，然后立刻出手1次；\n通灵之魂收集方式：\n"
            "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
            "2.己阵精灵变身后，获得3点通灵之魂；\n"
            "3.己阵处于变身状态的精灵，完整出手后获得2点通灵之魂，受到攻击后获得1点通灵之魂",
}
REVERSED_PSYCHIC_TEXTS[806248] = REVERSED_PSYCHIC_TEXTS[806254]

# 按 raceId 索引的整段原文（E 的两只 + D 的 6874），`real_unit` 用它构造单位
REAL_TEXTS = {
    YAO056: {"normal": YAO056_NORMAL, "ultimate": YAO056_ULTIMATE, "legend": YAO056_LEGEND},
    KYA217: {"normal": KYA217_NORMAL, "ultimate": KYA217_ULTIMATE, "legend": KYA217_LEGEND},
    NY874: {"normal": "攻击2位精灵，造成110%攻击伤害",
            "ultimate": "出手前，获得暴击率永久提升20%；\n攻击4位精灵，造成220%攻击伤害",
            "legend": NY874_LEGEND},
}


def legend_text(race):
    """该精灵的神运技（天命）原文。"""
    return REAL_TEXTS[race]["legend"]


def real_unit(race, slot=0, team=0, **extra):
    """按真实原文构造一只 unit：普攻/超杀拆成攻击骨架与子句（子句留给装配）。"""
    skill_ids = {YAO056: (107056, 207056), KYA217: (107217, 207217), NY874: (106874, 206874)}
    texts = REAL_TEXTS[race]
    unit = make_unit(team, race, slot, race_id=race, base_race_id=race, **extra)
    for kind, skill_id in zip(("normal", "ultimate"), skill_ids[race]):
        unit["skills"][kind] = _skill(skill_id, texts[kind], kind)
    return unit
