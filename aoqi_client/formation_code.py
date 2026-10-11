"""阵型代码（AQ + Base64(紧凑文本) + LEGEND）的解码，以及与背包精灵的匹配。"""
import base64
import binascii
import re
import unicodedata

PREFIX, SUFFIX = "AQ", "LEGEND"
LINK_TYPES = {None: "契约", 1: "召唤", 2: "神使"}
_KEY = re.compile(r"[a-z]+")
_NUM = re.compile(r"-?[0-9]+")
_INVISIBLE = re.compile("[\\s﻿​‌‍⁠]+")
_BASE64_CHARS = re.compile(r"[A-Za-z0-9+/=]*")


class FormationCodeError(Exception):
    pass


class _Parser(object):
    """值 := 整数 | {(键 值)*} | [值*]；键 := [a-z]+。"""

    def __init__(self, text):
        self.t = text
        self.i = 0

    def fail(self, expect):
        got = repr(self.t[self.i]) if self.i < len(self.t) else "已到结尾"
        raise FormationCodeError("解码后的第 %d 个字符处应为%s，实际是 %s" % (self.i + 1, expect, got))

    def parse(self):
        v = self.value()
        if self.i != len(self.t):
            self.fail("结尾")
        return v

    def value(self):
        c = self.t[self.i:self.i + 1]
        if c == "{":
            return self.obj()
        if c == "[":
            return self.arr()
        m = _NUM.match(self.t, self.i)
        if not m:
            self.fail("数字、{ 或 [")
        self.i = m.end()
        return int(m.group())

    def obj(self):
        self.i += 1
        out = {}
        while True:
            if self.t[self.i:self.i + 1] == "}":
                self.i += 1
                return out
            m = _KEY.match(self.t, self.i)
            if not m:
                self.fail("键名或 }")
            self.i = m.end()
            out[m.group()] = self.value()

    def arr(self):
        self.i += 1
        out = []
        while True:
            if self.t[self.i:self.i + 1] == "]":
                self.i += 1
                return out
            if self.i >= len(self.t):
                self.fail("]")
            out.append(self.value())


def decode(code):
    """阵型代码 → 解析后的 dict。格式不对时抛 FormationCodeError。"""
    # Base64 本身不含空白；复制粘贴时夹带的换行、全角空格、BOM、零宽字符一律去掉
    s = _INVISIBLE.sub("", code or "")
    normalized = unicodedata.normalize("NFKC", s)
    if not _BASE64_CHARS.fullmatch(normalized):
        if "…" in s or "..." in s:
            raise FormationCodeError("阵型代码里有省略号「…」：这是文档示例里的占位符，请换成游戏里复制的完整阵型代码（以 AQ 开头、LEGEND 结尾）")
        for i, char in enumerate(s):
            if not _BASE64_CHARS.fullmatch(unicodedata.normalize("NFKC", char)):
                raise FormationCodeError("阵型代码含无法识别的字符「%s」（第 %d 个字符）：请从游戏里重新复制阵型代码" % (char, i + 1))
    s = normalized
    if len(s) <= len(PREFIX) + len(SUFFIX) or not s.startswith(PREFIX) or not s.endswith(SUFFIX):
        raise FormationCodeError("阵型代码应以 AQ 开头、LEGEND 结尾")
    body = s[len(PREFIX):-len(SUFFIX)]
    body += "=" * (-len(body) % 4)
    try:
        text = base64.b64decode(body, validate=True).decode("ascii")
    except (binascii.Error, ValueError) as e:
        raise FormationCodeError("阵型代码的 Base64 部分无法解码：%s" % e)
    value = _Parser(text).parse()
    if not isinstance(value, dict):
        raise FormationCodeError("阵型代码解码后不是对象")
    return value


def _compact(value, where="代码"):
    """dict/list/int → 紧凑文本；数组只允许对象元素（相邻整数会粘连，解不回来）。"""
    if isinstance(value, bool) or isinstance(value, float):
        raise FormationCodeError("%s里有无法编码的值 %r" % (where, value))
    if isinstance(value, int):
        return str(value)
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            if not isinstance(key, str) or not _KEY.fullmatch(key):
                raise FormationCodeError("%s里的键 %r 只能由小写字母组成" % (where, key))
            parts.append(key + _compact(item, "%s.%s" % (where, key)))
        return "{" + "".join(parts) + "}"
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                raise FormationCodeError("%s的数组元素必须是对象（相邻整数无法区分）" % where)
        return "[" + "".join(_compact(item, where) for item in value) + "]"
    raise FormationCodeError("%s里有无法编码的值 %r" % (where, value))


def encode(decoded):
    """解析后的 dict → 阵型代码（AQ + Base64(紧凑文本) + LEGEND），是 decode 的逆运算。"""
    if not isinstance(decoded, dict):
        raise FormationCodeError("阵型代码的顶层必须是对象")
    text = _compact(decoded)
    return PREFIX + base64.b64encode(text.encode("ascii")).decode("ascii") + SUFFIX


def slot_of(row, col):
    """游戏界面第 row 行第 col 列（从 0 开始）对应的格子编号。"""
    return (2 - col) * 3 + row


def ui_pos(slot):
    """格子编号 → 界面 (行, 列)，从 0 开始。"""
    return slot % 3, 2 - slot // 3


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def base_race_of(dict_pets_by_id, race_id):
    """沿 groupRaceId 追到本体（链的根）。

    指向图鉴里没有的记录时取该引用（与单级映射一致）；自指或成环时停在环内最后访问的节点。
    """
    current = _int(race_id)
    seen = set()
    while current in dict_pets_by_id:
        seen.add(current)
        group = _int(dict_pets_by_id[current].get("groupRaceId"))
        if not group or group in seen:
            return current
        current = group
    return current


def _sex_name(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if number != number or abs(number) == float("inf"):
        return None
    if number == 0:
        return "女"
    if number == 1:
        return "男"
    return "无"


def race_info(dict_pets):
    """图鉴记录 → {raceId: {"name", "quality", "base", "sex"}}。"""
    records = {}
    for rec in dict_pets.values():
        if not isinstance(rec, dict):
            continue
        rid = _int(rec.get("raceId"))
        if rid:
            records[rid] = rec
    out = {}
    for rid, rec in records.items():
        out[rid] = {"name": str(rec.get("orgName") or ""), "quality": str(rec.get("quality") or ""),
                    "base": base_race_of(records, rid), "sex": _sex_name(rec.get("sex"))}
    return out


def pets_by_base(pets, info):
    """按本体 raceId 归组背包精灵；图鉴里查不到的精灵以自身 raceId 为本体。"""
    out = {}
    for p in pets:
        rid = p["race_id"]
        base = info[rid]["base"] if rid in info else rid
        out.setdefault(base, []).append(p)
    return out


def _match(base, by_base):
    """返回 (精灵或 None, 备注)。多只候选时取战斗力最高的。"""
    cands = sorted(by_base.get(base, []), key=lambda p: p.get("power") or 0, reverse=True)
    if not cands:
        return None, "未拥有"
    if len(cands) == 1:
        return cands[0], ""
    return cands[0], "另有候选：" + "、".join("%s(%s)" % (c["name"], c["instance_id"]) for c in cands[1:])


def _new_slot(n):
    row, col = ui_pos(n)
    return {"slot": n, "row": row + 1, "col": col + 1, "base_race_id": None, "base_name": "",
            "pet": None, "link_type": "", "link_base_race_id": None, "link_name": "",
            "link_pet": None, "notes": [],
            # 关联关系落在这一格上的 (主人格号, 关联种类) 列表：契约/召唤占独立格、神使与主人同格，
            # 所以「这一格是被谁关联的」必须单独记，不能只看 link_type（它是挂在主人格上的）。
            "link_owners": []}


def _base_name(base, info, warnings):
    if base not in info:
        warnings.append("图鉴里查不到 raceId %d" % base)
        return "未知"
    return info[base]["name"]


def _fill(slot, base, by_base, info, warnings):
    slot["base_race_id"] = base
    slot["base_name"] = _base_name(base, info, warnings)
    slot["pet"], note = _match(base, by_base)
    if note:
        slot["notes"].append(note)


def _pos(entry, where):
    p = entry.get("p") if isinstance(entry, dict) else None
    if not isinstance(p, int) or not 0 <= p <= 8:
        raise FormationCodeError("%s的格子编号 %r 不在 0–8 之间" % (where, p))
    r = entry.get("r")
    if not isinstance(r, int):
        raise FormationCodeError("%s缺少本体 raceId（r）" % where)
    return p


def build_slots(decoded, by_base, info):
    """返回 (9 个格子, warnings)。先放所有主精灵，再处理关联精灵（a / ar）。"""
    entries = decoded.get("ps")
    if not isinstance(entries, list):
        raise FormationCodeError("阵型代码里没有站位数组 ps")
    warnings = []
    slots = [_new_slot(n) for n in range(9)]
    for e in entries:
        p = _pos(e, "站位")
        if slots[p]["base_race_id"] is not None:
            warnings.append("%d 号格重复出现，以后出现的为准" % p)
            slots[p]["notes"] = []
        _fill(slots[p], e["r"], by_base, info, warnings)
    for e in entries:
        a = e.get("a")
        if a is None:
            continue
        p = e["p"]
        ap = _pos(a, "%d 号格的关联精灵" % p)
        ar = e.get("ar")
        kind = LINK_TYPES.get(ar)
        if kind is None:
            kind = "未知(%s)" % ar
            warnings.append("%d 号格的关联类型 ar=%s 未知" % (p, ar))
        owner = slots[p]
        owner["link_type"] = kind
        owner["link_base_race_id"] = a["r"]
        owner["link_name"] = _base_name(a["r"], info, warnings)
        owner["link_pet"], _ = _match(a["r"], by_base)
        if ap == p:
            # 神使与主人同格：这一格的关联就是它自己
            owner["link_owners"].append((p, kind))
            continue
        target = slots[ap]
        if target["base_race_id"] is None:
            _fill(target, a["r"], by_base, info, warnings)
        elif target["base_race_id"] != a["r"]:
            warnings.append("%d 号格的关联精灵是 %d，但 %d 号格站的是 %d"
                            % (p, a["r"], ap, target["base_race_id"]))
        if ar == 1:
            target["notes"].append("由 %d 号格召唤" % p)
        elif ar is None:
            target["notes"].append("契约于 %d 号格" % p)
        else:
            target["notes"].append("%s：关联于 %d 号格" % (kind, p))
        target["link_owners"].append((p, kind))
    return slots, warnings
