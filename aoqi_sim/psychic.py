"""通灵技原文 → 通灵规则数据（触发、通灵效果、通灵之魂收集规则）。

设计见 docs/superpowers/specs/2026-10-06-psychic-master-design.md；机制依据见
docs/research/2026-10-02-psychic-mechanics.md。第一期只覆盖灵初时代的模板写法，
词表外的句子原样放进 unmodeled，不能静默丢弃。
"""
import re

# 神属性名 → 战报 attr 编号（与 inputs.ELEMENT_SKILLS 一致）
# 2026-11-02：补「神幻」=28（与 plugins.ELEMENT_CODES、jobs 的属性名表同一口径）。此前缺这一项，
# 弥娅 7632/7648 的「若有任意神幻、神光、神火、神无极精灵在完整回合内出手」整条规则解析失败
# （docs/research/2026-11-02-通灵之魂官方规则-源码索引.md 的 G1）。
ELEMENTS = {"神草": "21", "神水": "22", "神火": "23", "神暗": "24", "神光": "25", "神灵": "26",
            "神无极": "27", "神幻": "28"}

_HEAD = re.compile(r"^(.+?)，触发通灵：(.+)$")
_THRESHOLD = re.compile(r"^每集齐(\d+)点通灵之魂$")
_PERIOD = re.compile(r"^每(\d+)个己阵完整回合结束后$")
_CAP = re.compile(r"^可收集(\d+)点通灵之魂，通灵之魂收集方式：$")
_RULES_HEAD = "通灵之魂收集方式："
# 灵初模板的通灵效果：两种写法只差灵盾与恢复的基数（生命值上限 / 基础生命值上限）
_EFFECT = re.compile(
    r"^化身为通灵形态，解除无法回血效果、\[疗愈衰减\]，获得(\d+)%(基础生命值上限|生命值上限)的灵盾值"
    r"（若自身死亡，则改为恢复(\d+)%(基础生命值上限的生命值|生命值)），然后立刻出手1次$")
# 倒装写法（806254/806248「终海沧澜」兰德斯）：「解除初级负面效果、控制技、无法回血效果、[疗愈衰减]，
# 恢复满血并化身为通灵形态，然后立刻出手1次」。与灵初模板的差别：先解除、没有灵盾、用「恢复满血」
# 代替「灵盾/死亡复生」二选一。逐字对照原文：存活时恢复满血；原文没有「若自身死亡则改为恢复…」这一句，
# 死亡时的结算拿不准，进 psychic_gaps（见 parse_psychic 的 unmodeled）。
_EFFECT_REVERSED = re.compile(
    r"^解除(?P<clear>.+?)，恢复满血并化身为通灵形态，然后立刻出手1次$")
_NUMBERED = re.compile(r"^\d+\.")


def _base(text):
    """「基础生命值上限」按面板生命（base_hp），「生命值上限」按当前生命上限（max_hp）。"""
    return "base_hp" if text.startswith("基础") else "max_hp"


def _reversed_clear(text):
    """倒装写法的解除列表 → (按状态名解除的列表, 按标签组解除的列表, 认不出的部分)。

    「初级负面效果」「控制技」是状态类别，不是状态名：按灵初被动词条 immune_tags 的同一套标签口径
    （初级+负面 / 控制，见 plugins/entries/灵初被动.json）转成标签组；[X] 形式按状态名解除；
    「无法回血效果」按引擎的状态名「无法回血」。
    """
    cleared, tag_groups, unresolved = [], [], []
    for part in re.split(r"[、，]", text or ""):
        part = part.strip()
        if part.startswith("解除"):
            part = part[len("解除"):].strip()
        if not part:
            continue
        if part.startswith("[") and part.endswith("]"):
            cleared.append(part[1:-1])
        elif part in ("无法回血效果", "无法回血"):
            cleared.append("无法回血")
        elif part == "初级负面效果":
            tag_groups.append(["初级", "负面"])
        elif part == "控制技":
            tag_groups.append(["控制"])
        else:
            unresolved.append(part)
    return cleared, tag_groups, unresolved


def _elements(text):
    names = re.split(r"[、]", text)
    if not names or any(n not in ELEMENTS for n in names):
        return None
    return [ELEMENTS[n] for n in names]


def _rule(text):
    """一条收集规则 → 规则数据；不认识时返回 None。"""
    m = re.match(r"^己阵每位精灵首次死亡后，获得(\d+)点通灵之魂$", text)
    if m:
        return {"type": "首次死亡", "n": int(m.group(1))}
    m = re.match(r"^进入战斗时，获得(\d+)点通灵之魂$", text)
    if m:
        return {"type": "开战", "n": int(m.group(1))}
    # 806248（神运兰德斯「终海沧澜」）：官方 SkillConfigSimple9999.as:1487-1489
    # 「2.己阵精灵变身后，获得3点通灵之魂」；「3.己阵处于变身状态的精灵，完整出手后获得2点通灵之魂，
    # 受到攻击后获得1点通灵之魂」。变身状态按本仓库既有口径认三类：变身（engine.MORPH_STATUS，变身为某单位）、
    # 变身契约（plugins.TRANSFORM_STATUS，极 7532 变身为契约精灵）、龙形态（官方原文「视为变身」），
    # 运行时见 psychic_runtime._is_transformed；出手规则读出手开始快照。
    m = re.match(r"^己阵精灵变身后，获得(\d+)点通灵之魂$", text)
    if m:
        return {"type": "变身后", "n": int(m.group(1))}
    # 807712/807704（无垠海鸣 / 无垠潮生，灵初兰德斯 7704/7712）：
    # 「己阵完整回合结束后，若己阵处于变身状态的存活精灵数量大于等于2位，则获得2点通灵之魂
    #  （若精灵数量大于等于3位，则强化至5点通灵之魂）」。变身状态沿用本仓库的三类口径
    # （变身 / 变身契约 / 龙形态，见 psychic_runtime._is_transformed）；括号里的强化档是**替换**而非叠加。
    m = re.match(r"^己阵完整回合结束后，若己阵处于变身状态的存活精灵数量大于等于(\d+)位，则获得(\d+)点通灵之魂"
                 r"(?:（若精灵数量大于等于(\d+)位，则强化至(\d+)点通灵之魂）)?$", text)
    if m:
        rule = {"type": "回合结束变身存活数", "count": int(m.group(1)), "n": int(m.group(2))}
        if m.group(3):
            rule["boost"] = {"count": int(m.group(3)), "n": int(m.group(4))}
        return rule
    m = re.match(r"^己阵处于变身状态的精灵，完整出手后获得(\d+)点通灵之魂，受到攻击后获得(\d+)点通灵之魂$", text)
    if m:
        return {"type": "变身状态出手受击", "action": int(m.group(1)), "hit": int(m.group(2))}
    # R2：完整回合内有某类精灵出手
    m = re.match(r"^己阵(?:精灵)?完整回合结束后，若有任意(?:1位)?(.+?)精灵在完整回合内出手，(?:则)?获得(\d+)点通灵之魂"
                 r"(?:（若有(\d+)位及以上\1精灵在完整回合内出手，则强化至获得(\d+)点通灵之魂）)?$", text)
    if m:
        who, n = m.group(1), int(m.group(2))
        flt = _actor_filter(who)
        if flt is None:
            return None
        rule = {"type": "回合内出手", "filter": flt, "n": n}
        if m.group(3):
            rule["boost"] = {"count": int(m.group(3)), "n": int(m.group(4))}
        return rule
    m = re.match(r"^己阵完整回合结束后，若有任意灵初梦之队精灵在完整回合内出手，获得(\d+)点通灵之魂，"
                 r"且每有1位未拥有\[幻梦成真\]的灵初梦之队精灵就额外获得(\d+)点通灵之魂$", text)
    if m:
        return {"type": "回合内出手", "filter": {"tag": "灵初梦之队"}, "n": int(m.group(1)),
                "extra_per": {"tag": "灵初梦之队", "no_status": "幻梦成真", "n": int(m.group(2))}}
    # R4/R5：合计攻击伤害倍率触发某事件
    m = re.match(r"^己阵精灵(出手后|受到攻击后)，(?:全阵)?每合计令(\d+)%攻击伤害触发(属性克制|暴击|免疫|闪避|格挡)，"
                 r"就获得(\d+)点通灵之魂$", text)
    if m:
        return {"type": "伤害累计", "side": "攻击" if m.group(1) == "出手后" else "受击",
                "event": m.group(3), "per": int(m.group(2)) / 100.0, "n": int(m.group(4))}
    # R6：完整回合结束时存活的某属性精灵计数
    m = re.match(r"^己阵完整回合结束后，每有1位存活的(神.+?)精灵就获得(\d+)点通灵之魂"
                 r"（最多获得(\d+)点；神属性取进入战斗时的状态）$", text)
    if m:
        elements = _elements(m.group(1))
        if elements is None:
            return None
        return {"type": "存活属性计数", "elements": elements, "n": int(m.group(2)), "max": int(m.group(3)),
                "element_at": "开战"}
    # R7：敌阵获得无法行动效果
    m = re.match(r"^敌阵精灵首次获得无法行动效果时，己阵获得(\d+)点通灵之魂；后续获得无法行动效果时，己阵获得(\d+)点通灵之魂$",
                 text)
    if m:
        return {"type": "敌方无法行动", "first": int(m.group(1)), "later": int(m.group(2))}
    # R8：出手目标数
    m = re.match(r"^己阵精灵出手后，每有1位出手目标就获得(\d+)点通灵之魂（若攻击目标数大于等于(\d+)，则额外获得(\d+)点通灵之魂；"
                 r"若攻击敌阵所有存活目标，则额外获得(\d+)点通灵之魂）$", text)
    if m:
        return {"type": "出手目标数", "per": int(m.group(1)),
                "many": {"count": int(m.group(2)), "n": int(m.group(3))}, "all": int(m.group(4))}
    # R9：完整回合内合计出手次数查表
    m = re.match(r"^己阵完整回合结束后，根据全阵精灵在完整回合内的合计出手次数获得通灵之魂（(.+)）$", text)
    if m:
        table = {}
        for part in m.group(1).split("，"):
            pm = re.match(r"^(\d+)次(及以上)?获得(\d+)点$", part)
            if pm is None:
                return None
            table[int(pm.group(1))] = int(pm.group(3))
            if pm.group(2):
                table["max"] = int(pm.group(1))
        if "max" not in table:
            return None
        return {"type": "出手次数表", "table": table}
    # R10：阵营资源达到阈值
    m = re.match(r"^己阵完整回合结束后，若己阵\[(.+?)\]大于等于(\d+)点，则获得(\d+)点通灵之魂$", text)
    if m:
        return {"type": "阵营资源阈值", "resource": m.group(1), "gte": int(m.group(2)), "n": int(m.group(3))}
    # R11：尼莫妮
    m = re.match(r"^己阵完整回合结束后，若有任意神平衡精灵在完整回合内出手，则每有1位拥有\[伤害提升\]或\[受伤降低\]的存活神平衡精灵"
                 r"就获得(\d+)点通灵之魂（若同时拥有\[伤害提升\]与\[受伤降低\]则强化至获得(\d+)点；最多获得(\d+)点\)$", text)
    if m:
        return {"type": "神平衡增减伤", "n": int(m.group(1)), "both": int(m.group(2)), "max": int(m.group(3))}
    return None


def _actor_filter(who):
    """R2 的出手者筛选。"""
    if who == "女性":
        return {"sex": "女"}
    if who == "神速职业":
        return {"job": "神速"}
    if who == "灵初梦之队":
        return {"tag": "灵初梦之队"}
    elements = _elements(who)
    if elements is not None:
        return {"elements": elements}
    return None


def parse_psychic(desc):
    """通灵技说明 → (规则数据或 None, [未建模的原文])。

    规则数据：{"trigger": {"kind": "threshold", "n"} | {"kind": "period", "turns"}, "cap": 显示上限或 None,
    "effect": {"shield": {"rate", "base"}, "revive": {"rate", "base"}, "clear": [...], "form": True, "extra_turn": True}。
    倒装写法另外给 "heal"（{"rate", "base"}，恢复满血）与可选的 "clear_tags"（按状态标签组解除，如
    [["初级","负面"],["控制"]]）。触发或通灵效果不认识时返回 (None, [原文])；单条收集规则不认识时其余照常，
    原文进 unmodeled。
    """
    text = (desc or "").replace("\r", "")
    lines = [line.strip().rstrip("；;") for line in text.split("\n") if line.strip()]
    if not lines:
        return None, []
    head = _HEAD.match(lines[0])
    if head is None:
        return None, [text]
    trigger_text, effect_text = head.group(1), head.group(2)
    m = _THRESHOLD.match(trigger_text)
    if m:
        trigger = {"kind": "threshold", "n": int(m.group(1))}
    else:
        m = _PERIOD.match(trigger_text)
        if m is None:
            return None, [text]
        trigger = {"kind": "period", "turns": int(m.group(1))}
    m = _EFFECT.match(effect_text)
    effect_unmodeled = []
    if m is not None:
        effect = {"shield": {"rate": int(m.group(1)) / 100.0, "base": _base(m.group(2))},
                  "revive": {"rate": int(m.group(3)) / 100.0, "base": _base(m.group(4))},
                  "clear": ["无法回血", "疗愈衰减"], "form": True, "extra_turn": True}
    else:
        m = _EFFECT_REVERSED.match(effect_text)
        if m is None:
            return None, [text]
        cleared, tag_groups, unresolved = _reversed_clear(m.group("clear"))
        effect = {"shield": {"rate": 0.0, "base": "max_hp"},
                  "revive": {"rate": 0.0, "base": "max_hp"},
                  "clear": cleared, "clear_tags": tag_groups,
                  # 「恢复满血」逐字翻译为按此刻生命上限回满；原文没有复活说明
                  "heal": {"rate": 1.0, "base": "max_hp"},
                  "form": True, "extra_turn": True}
        effect_unmodeled.extend("通灵效果：解除「%s」未建模" % name for name in unresolved)
        effect_unmodeled.append("通灵效果：「恢复满血」在通灵师已死亡时的结算（是否复活）未建模")
    cap, rules, unmodeled = None, [], []
    rest = lines[1:]
    if not rest:
        return None, [text]
    m = _CAP.match(rest[0])
    if m:
        cap = int(m.group(1))
    elif rest[0] != _RULES_HEAD:
        return None, [text]
    for line in rest[1:]:
        body = _NUMBERED.sub("", line).strip()
        rule = _rule(body)
        if rule is None:
            unmodeled.append(body)
        else:
            rules.append(rule)
    if cap is None and trigger["kind"] == "threshold":
        cap = trigger["n"]
    unmodeled.extend(effect_unmodeled)
    return {"trigger": trigger, "cap": cap, "effect": effect, "rules": rules}, unmodeled
