"""官方技能描述 → 攻击骨架 + 未建模子句（只用于装配与统计，不参与执行）。"""
import re


_ATTACK = re.compile(r"攻击(\d+)位精灵，造成(\d+(?:\.\d+)?)%(攻击)?伤害")
_ATTACK_TOTAL = re.compile(r"攻击(\d+)位精灵，合计造成(\d+(?:\.\d+)?)%攻击伤害")
_NUMBER = re.compile(r"^\d+\.(?!\d)")
_SPLIT = re.compile(r"[；;]")
_ENTRY = re.compile(r"\[([^\]]+)\]")
_PARAM = re.compile(r"^(\d+(?:\.\d+)?)(%?)$")


def _split_outside_parens(text):
    """只在括号外的分号处切分：括号内的「；」属于同一条子句的说明。"""
    parts, buf, depth = [], [], 0
    for ch in text:
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
        if depth == 0 and _SPLIT.match(ch):
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def split_clauses(text):
    out = []
    for seg in _split_outside_parens(text or ""):
        seg = _NUMBER.sub("", seg.strip()).strip()
        if seg:
            out.append(seg)
    return out


def parse_skill(desc):
    text = desc or ""
    attack, clauses = None, []
    for seg in split_clauses(text):
        total = _ATTACK_TOTAL.search(seg) if attack is None else None
        m = total or (_ATTACK.search(seg) if attack is None else None)
        if m is None:
            clauses.append(seg)
            continue
        count = int(m.group(1))
        if total is not None:
            split_total = float(total.group(2)) / 100
            multiplier = split_total / count if count else None
            damage_word = "攻击伤害"
        else:
            split_total = None
            multiplier = None if "合计" in text else float(m.group(2)) / 100
            damage_word = "攻击伤害" if m.group(3) else "伤害"
        attack = {"count": count, "phrase": "攻击%s位精灵" % m.group(1),
                  "multiplier": multiplier, "damage_word": damage_word}
        if total is not None:
            attack["split_total"] = split_total
        rest = (seg[:m.start()] + seg[m.end():]).strip().strip("，,").strip()
        if rest:
            clauses.append(rest)
    return {"attack": attack, "clauses": clauses}


def entry_refs(text):
    out = []
    for m in _ENTRY.finditer(text or ""):
        value = m.group(1)
        name, sep, arg = value.partition("·")
        if not sep or _PARAM.match(arg) is None:
            name, arg = value, None
        item = (name, arg)
        if item not in out:
            out.append(item)
    return out


# 词条参数的单位换算：[坚固防御·200] 的官方说明为「受到的攻击伤害降低200万点」
PARAM_SCALE = {"坚固防御": 10000}


def parse_param(s):
    m = _PARAM.match(s) if isinstance(s, str) else None
    if m is None:
        return None
    value = float(m.group(1))
    return value / 100 if m.group(2) else value
