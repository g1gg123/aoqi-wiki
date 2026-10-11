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


def _fill(slot, base, by_base, info, warnings, mine=None):
    """填一格的主精灵（或独立占格的关联精灵）。

    `mine` 为 None 时是旧口径：每个身份各自按战斗力最高认领实例（同一实例可能被两个身份挑中，
    由 `aoqi_sim.lineup._instance_reuse_errors` 给出中文诊断）；`mine` 是集合时表示本次构建里
    已经用掉的实例，这一格改挑同本体的另一只，挑不到时保留原选择并记中文说明。
    """
    slot["base_race_id"] = base
    slot["base_name"] = _base_name(base, info, warnings)
    if mine is None:
        slot["pet"], note = _match(base, by_base)
        if note:
            slot["notes"].append(note)
        return
    taken = set(mine)
    cands = [p for p in (by_base.get(base) or []) if p.get("instance_id") not in taken]
    if not cands:
        pet, note = _match(base, by_base)
        if note and note not in slot["notes"]:
            slot["notes"].append(note)
        if pet is not None and pet.get("instance_id") in taken:
            warnings.append("%d 号格的 %s 只能用已被其他格占用的背包实例 %s"
                            % (slot["slot"], base, pet.get("instance_id")))
        slot["pet"] = pet
        return
    slot["pet"] = _pick(cands)
    if len(cands) > 1:
        others = sorted((p for p in cands if p is not slot["pet"]),
                        key=lambda p: p.get("power") or 0, reverse=True)
        slot["notes"].append("另有候选：" + "、".join("%s(%s)" % (p["name"], p["instance_id"]) for p in others))


def _pos(entry, where):
    p = entry.get("p") if isinstance(entry, dict) else None
    if not isinstance(p, int) or not 0 <= p <= 8:
        raise FormationCodeError("%s的格子编号 %r 不在 0–8 之间" % (where, p))
    r = entry.get("r")
    if not isinstance(r, int):
        raise FormationCodeError("%s缺少本体 raceId（r）" % where)
    return p


def independent_instance_ids(decoded, info, by_base=None):
    """阵型代码里每个上阵本体占用的「身份令牌」集合，按携带关系区分同格与独立占格。

    口径（2026-10-11 规格《布阵共存、拖拽上下阵与七人上限修复》第 3、5 节）：主精灵占自己的格；
    关联精灵按「关联格 `a.p` 是否等于主人格」区分——与主人同格（真神使/天觉召唤/书灵）不是独立
    占位，也不占人数名额；`a.p` 指向别的格（契约/召唤，或写成别的格的畸形携带）是独立占格单位。

    两种记账模式：
    - 不传 `by_base`（按格记账）：令牌 = 占用的格子编号。主精灵记自己的格；关联精灵记 `a.p`——
      同格携带与主人自然合并成同一格（「两行同格，不构成两只」），独立关联记自己的格。
    - 传 `by_base`（按实例记账）：令牌 = 该本体默认认领的背包实例（战斗力最高者，与 `_match`
      同一口径），只登记**独立占格单位**；同格携带单位不预占实例（它是被 `build_slots(avoid=…)`
      改挑的一方）。供 `from_formation` 构建时让两个身份各拿一只。

    返回 `{本体raceId: {令牌…}}`。
    """
    out = {}
    for entry in decoded.get("ps") or []:
        if not isinstance(entry, dict) or entry.get("r") is None or not _in_info(entry["r"], info):
            continue
        a = entry.get("a") if isinstance(entry.get("a"), dict) else None
        has_link = a is not None and a.get("r") is not None and _in_info(a["r"], info)
        if by_base is None:
            _add_claim(out, _base_id(entry["r"], info), entry.get("p"))
            if has_link:
                slot = a.get("p") if isinstance(a.get("p"), int) else entry.get("p")
                _add_claim(out, _base_id(a["r"], info), slot)
            continue
        _add_claim(out, _base_id(entry["r"], info), _claimed_instance(entry["r"], by_base))
        if not has_link:
            continue
        # 与主人同格（真神使）不预占实例；`a.p != p`（契约/召唤，或写成别的格的畸形携带）算独立单位
        if a.get("p") is not None and a.get("p") == entry.get("p"):
            continue
        _add_claim(out, _base_id(a["r"], info), _claimed_instance(a["r"], by_base))
    return out


def _add_claim(out, base, instance_id):
    if instance_id is None:
        out.setdefault(base, set())
        return
    out.setdefault(base, set()).add(instance_id)


def _claimed_instance(race, by_base):
    """某个本体在 `by_base` 里默认会挑中的实例号（战斗力最高者，与 `_match` 同一口径）；查不到返回 None。"""
    if not by_base:
        return None
    cands = [p for p in (by_base.get(int(race)) or []) if p.get("instance_id") is not None]
    if not cands:
        return None
    return sorted(cands, key=lambda p: p.get("power") or 0, reverse=True)[0]["instance_id"]


def _in_info(race, info):
    if info is None:
        return True
    return str(race) in info or race in info


def _base_id(race, info):
    record = info.get(str(race)) if isinstance(info, dict) else None
    if record is None and isinstance(info, dict):
        record = info.get(race)
    if isinstance(record, dict):
        value = record.get("base")
        if isinstance(value, int):
            return value
    return int(race)


def _pick(cands):
    """从候选里挑一只：战斗力最高的（与 `_match` 同一口径）。"""
    return sorted(cands, key=lambda p: p.get("power") or 0, reverse=True)[0]


def build_slots(decoded, by_base, info, avoid=None):
    """返回 (9 个格子, warnings)。先放所有主精灵，再处理关联精灵（a / ar）。

    `avoid` 为 None 时保持旧口径：每个身份各自按战斗力最高认领实例，同一个背包实例可能被
    两个身份挑中。`avoid` 为 `{本体raceId: {实例ID…}}`（`independent_instance_ids` 实例模式的
    结果）时启用「同一实例只解析一个身份」：独立占格单位先按默认口径认领，携带单位
    （同格神使/天觉召唤/书灵）要避开 `avoid` 里预占的实例、改挑同一本体的另一只；只有一只时
    保留原选择并记中文说明。
    """
    entries = decoded.get("ps")
    if not isinstance(entries, list):
        raise FormationCodeError("阵型代码里没有站位数组 ps")
    warnings = []
    slots = [_new_slot(n) for n in range(9)]
    tracking = avoid is not None
    pre = set()
    for ids in (avoid or {}).values():
        pre.update(x for x in ids if x is not None)
    used = set()                                  # 本次构建里已经用掉的实例（独立身份先认领）

    def take(pet):
        if pet is not None and pet.get("instance_id") is not None:
            used.add(pet["instance_id"])
        return pet

    def pick(base, where):
        """给携带单位挑实例：避开被独立身份预占（`pre`）和本次已用掉的实例；全用过时退回原选择并记中文说明。"""
        if not tracking:
            return _match(base, by_base)[0]
        cands = [p for p in (by_base.get(base) or [])
                 if p.get("instance_id") not in pre and p.get("instance_id") not in used]
        if cands:
            return _pick(cands)
        pet, _note = _match(base, by_base)
        if pet is not None and pet.get("instance_id") in used | pre:
            warnings.append("%s的 %s 只能用已被其他格占用的背包实例 %s" % (where, base, pet.get("instance_id")))
        return pet

    for e in entries:
        p = _pos(e, "站位")
        if slots[p]["base_race_id"] is not None:
            warnings.append("%d 号格重复出现，以后出现的为准" % p)
            slots[p]["notes"] = []
            slots[p]["pet"] = None
        _fill(slots[p], e["r"], by_base, info, warnings, mine=used if tracking else None)
        take(slots[p]["pet"])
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
        if ap == p:
            # 同格的主人与携带单位仍是两个身份，必须各有自己的背包实例。
            owner["link_pet"] = take(pick(a["r"], "%d 号格的关联精灵" % p))
            owner["link_owners"].append((p, kind))
            continue
        target = slots[ap]
        if target["base_race_id"] is None:
            _fill(target, a["r"], by_base, info, warnings, mine=used if tracking else None)
            take(target["pet"])
        elif target["base_race_id"] != a["r"]:
            warnings.append("%d 号格的关联精灵是 %d，但 %d 号格站的是 %d"
                            % (p, a["r"], ap, target["base_race_id"]))
        # 独立关联的格位记录与主人关联引用必须指向同一次分配的实例。
        if target["pet"] is not None and _base_id(target["pet"]["race_id"], info) == _base_id(a["r"], info):
            owner["link_pet"] = target["pet"]
        else:
            owner["link_pet"] = take(pick(a["r"], "%d 号格的关联精灵" % p))
        if ar == 1:
            target["notes"].append("由 %d 号格召唤" % p)
        elif ar is None:
            target["notes"].append("契约于 %d 号格" % p)
        else:
            target["notes"].append("%s：关联于 %d 号格" % (kind, p))
        target["link_owners"].append((p, kind))
    return slots, warnings
