"""通灵技原文 → 通灵规则数据（触发、通灵效果、通灵之魂收集规则）。

设计见 docs/superpowers/specs/2026-10-06-psychic-master-design.md；机制依据见
docs/research/2026-10-02-psychic-mechanics.md。第一期只覆盖灵初时代的模板写法，
词表外的句子原样放进 unmodeled，不能静默丢弃。
"""
import re

# 神属性名 → 战报 attr 编号（与 inputs.ELEMENT_SKILLS 一致）
ELEMENTS = {"神草": "21", "神水": "22", "神火": "23", "神暗": "24", "神光": "25", "神灵": "26", "神无极": "27"}

_HEAD = re.compile(r"^(.+?)，触发通灵：(.+)$")
_THRESHOLD = re.compile(r"^每集齐(\d+)点通灵之魂$")
_PERIOD = re.compile(r"^每(\d+)个己阵完整回合结束后$")
_CAP = re.compile(r"^可收集(\d+)点通灵之魂，通灵之魂收集方式：$")
_RULES_HEAD = "通灵之魂收集方式："
# 灵初模板的通灵效果：两种写法只差灵盾与恢复的基数（生命值上限 / 基础生命值上限）
_EFFECT = re.compile(
    r"^化身为通灵形态，解除无法回血效果、\[疗愈衰减\]，获得(\d+)%(基础生命值上限|生命值上限)的灵盾值"
    r"（若自身死亡，则改为恢复(\d+)%(基础生命值上限的生命值|生命值)），然后立刻出手1次$")
_NUMBERED = re.compile(r"^\d+\.")


def _base(text):
    """「基础生命值上限」按面板生命（base_hp），「生命值上限」按当前生命上限（max_hp）。"""
    return "base_hp" if text.startswith("基础") else "max_hp"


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
    "effect": {"shield": {"rate", "base"}, "revive": {"rate", "base"}, "clear": [...], "form": True, "extra_turn": True},
    "rules": [...]}。触发或通灵效果不认识时返回 (None, [原文])；单条收集规则不认识时其余照常，原文进 unmodeled。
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
    if m is None:
        return None, [text]
    effect = {"shield": {"rate": int(m.group(1)) / 100.0, "base": _base(m.group(2))},
              "revive": {"rate": int(m.group(3)) / 100.0, "base": _base(m.group(4))},
              "clear": ["无法回血", "疗愈衰减"], "form": True, "extra_turn": True}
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
    return {"trigger": trigger, "cap": cap, "effect": effect, "rules": rules}, unmodeled
