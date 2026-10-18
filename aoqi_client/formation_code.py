"""阵型代码（AQ + Base64(紧凑文本) + LEGEND）的解码，以及与背包精灵的匹配。"""
import base64
import binascii
import json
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


# ================================================================ 官方阵型代码算法
#
# 下面这一节复刻客户端 `formationpanelv3/formationpanelservicev3` 的导出/导入算法
# （规格 `docs/research/2026-10-18-阵型代码官方算法与守阵导出修复-规格.md` 第一节）。
# `decode`/`encode` 是项目内部的宽松解析（`ar` 缺省 = 契约），**不在这里改动**；
# 游戏那一侧只认下面这一套：`v`/`i`/`ps` 必需、有 `a` 必须有 `ar`、契约/召唤精灵
# 不单独占 `ps` 条目而是写在召唤者的 `a` 里。

GAME_LATEST_VERSION = 0                  # SpreadDisguiseUtil 的 _VERSION_LATEST
GAME_DEFAULT_FORMATION_ID = 17           # 阵型 id 未知时的兜底（九宫格）
GAME_LINK_SUMMON = 1                     # SpreadPet.R_SUMMON：契约/召唤（占自己的格）
GAME_LINK_CARRY = 2                      # SpreadPet.R_CARRY：携带（神使/天觉/书灵，与主人同格）
GAME_TOP_KEYS = ("v", "ps", "sc", "a", "i")            # 导出时的键顺序（与游戏逐字一致）
GAME_PET_KEYS = ("p", "r", "f", "ar", "a")
_GAME_VERSION_RE = re.compile(r"^(AOQI.*LEGEND|AQ.*LEGEND)$", re.S)
_GAME_KEY = re.compile(r"[a-z]+")

# `JsonSimplify.extend` 的三步正则（顺序不能换：先补冒号、再补逗号、最后补引号）
_GAME_EXTEND_STEPS = ((re.compile(r"([a-z])([-(\[{0-9'])"), r"\1:\2"),
                      (re.compile(r"([\])}0-9])([{a-z])"), r"\1,\2"),
                      (re.compile(r"([a-z]+)"), r'"\1"'))

_GAME_IMPORT_FAILED = "游戏会提示「阵型代码有误，导入失败」"


def game_extend(text):
    """`JsonSimplify.extend`：紧凑文本 → JSON 文本（`{v0ps[` → `{"v":0,"ps":[`）。"""
    out = str(text if text is not None else "")
    for pattern, replacement in _GAME_EXTEND_STEPS:
        out = pattern.sub(replacement, out)
    return out


def _game_percent_decode(body):
    """Base64 解码 + 按 us-ascii 读文本。

    游戏那一侧是 `readMultiByte(0, "us-ascii")`：字节 ≥ 0x80 会映射成别的字符，
    这里按 UTF-8 读，失败就给中文错误（这条分支游戏里必然导入失败，不影响正常代码）。
    """
    padded = body + "=" * (-len(body) % 4)
    try:
        raw = base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError) as e:
        raise FormationCodeError("阵型代码的 Base64 部分无法解码（%s）：%s" % (_GAME_IMPORT_FAILED, e))
    try:
        return raw.decode("ascii")
    except UnicodeDecodeError:
        raise FormationCodeError("阵型代码 Base64 解出来不是 ASCII 文本：%s" % _GAME_IMPORT_FAILED)


def _game_check_pet(entry, path, errors, warnings, seen_slots):
    """一个精灵条目（`ps[]` 或 `a`）的必需键检查与警告；`entry` 不是对象时直接记错。"""
    if not isinstance(entry, dict):
        errors.append("%s 不是对象（实际是 %s）：%s" % (path, _game_type_name(entry), _GAME_IMPORT_FAILED))
        return
    slot = entry.get("p")
    if slot is None:
        slot = 0
    if "r" not in entry or not isinstance(entry.get("r"), int):
        errors.append("%s 缺本体 raceId（r）或其值不是整数：%s" % (path, _GAME_IMPORT_FAILED))
    if "p" in entry:
        if not isinstance(slot, int):
            warnings.append("%s 的格子编号 p=%r 不是整数，游戏按 0 号格处理" % (path, entry.get("p")))
        elif not 0 <= slot <= 8:
            warnings.append("%s 的格子编号 p=%d 不在 0–8 之间" % (path, slot))
        else:
            if slot in seen_slots:
                warnings.append("%s 与前面的条目都写在 %d 号格" % (path, slot))
            seen_slots.add(slot)
    link = entry.get("a")
    if link is None:
        return
    if "ar" not in entry:
        errors.append("%s 有关联精灵 a 但缺关联类型 ar：%s" % (path, _GAME_IMPORT_FAILED))
    else:
        link_type = entry.get("ar")
        if link_type not in (GAME_LINK_SUMMON, GAME_LINK_CARRY):
            warnings.append("%s 的关联类型 ar=%r 不是 1（召唤/契约）或 2（携带）" % (path, link_type))
        elif isinstance(slot, int) and 0 <= slot <= 8:
            link_slot = link.get("p") if isinstance(link, dict) else None
            if link_type == GAME_LINK_CARRY and link_slot != slot:
                warnings.append("%s 是携带（ar=2）但关联精灵的格子 a.p=%r 与主人的 %d 号格不同"
                                % (path, link_slot, slot))
            if link_type == GAME_LINK_SUMMON and link_slot == slot:
                warnings.append("%s 是召唤/契约（ar=1）但关联精灵的格子 a.p=%d 与主人同格" % (path, slot))
    _game_check_pet(link, path + ".a", errors, warnings, set())


def _game_type_name(value):
    """中文类型名（只用在报错里）。"""
    if isinstance(value, bool):
        return "布尔值"
    if isinstance(value, int):
        return "整数"
    if isinstance(value, float):
        return "小数"
    if isinstance(value, str):
        return "字符串"
    if isinstance(value, list):
        return "数组"
    if value is None:
        return "空值"
    return "对象" if isinstance(value, dict) else type(value).__name__


def game_parse(code):
    """阵型代码 → 官方导入检查结果（复刻 `SpreadDisguiseUtil.off` + `formByObject`）。

    返回 `{"ok", "version", "object", "errors", "warnings"}`：

    - `version`：1 = 旧版 `AOQI…LEGEND`，2 = `AQ…LEGEND`，0 = 两个都不匹配（游戏不接受）；
    - `ok`：`errors` 为空（`errors` 里每条都会让游戏弹「阵型代码有误，导入失败」或「该阵型代码已过期」）；
    - `warnings`：不影响导入、但和官方预期不一致的地方（格号越界、两条占同一格、`ar` 不是 1/2 等）。
    """
    errors, warnings = [], []
    text = _INVISIBLE.sub("", str(code if code is not None else ""))
    text = unicodedata.normalize("NFKC", text).strip()
    match = _GAME_VERSION_RE.match(text)
    if match is None:
        return {"ok": False, "version": 0, "object": None, "warnings": warnings,
                "errors": ["不是 AQ…LEGEND / AOQI…LEGEND 格式，游戏不会接受"]}
    version = 1 if text.startswith("AOQI") else 2
    try:
        body = _game_percent_decode(text[4:-6] if version == 1 else text[2:-6])
    except FormationCodeError as e:
        return {"ok": False, "version": version, "object": None, "warnings": warnings, "errors": [str(e)]}
    if version == 2:
        body = game_extend(body)
    try:
        obj = json.loads(body)
    except ValueError as e:
        return {"ok": False, "version": version, "object": None, "warnings": warnings,
                "errors": ["阵型代码的内容不是合法 JSON（%s）：%s" % (e, _GAME_IMPORT_FAILED)]}
    if not isinstance(obj, dict):
        return {"ok": False, "version": version, "object": None, "warnings": warnings,
                "errors": ["阵型代码解码后不是对象（实际是%s）：%s" % (_game_type_name(obj), _GAME_IMPORT_FAILED)]}
    if "v" not in obj:
        errors.append("顶层缺版本号 v：%s" % _GAME_IMPORT_FAILED)
    elif obj.get("v") != GAME_LATEST_VERSION:
        errors.append("版本号 v=%r 不是 %d：游戏会提示该阵型代码已过期"
                      % (obj.get("v"), GAME_LATEST_VERSION))
    if "i" not in obj:
        errors.append("顶层缺阵型 id（i）：%s" % _GAME_IMPORT_FAILED)
    elif isinstance(obj.get("i"), bool) or not isinstance(obj.get("i"), int):
        errors.append("顶层的阵型 id i=%r 不是整数：%s" % (obj.get("i"), _GAME_IMPORT_FAILED))
    if "a" in obj and not isinstance(obj.get("a"), int):
        errors.append("顶层的阵型加成 a=%r 不是整数：%s" % (obj.get("a"), _GAME_IMPORT_FAILED))
    entries = obj.get("ps")
    if "ps" not in obj:
        errors.append("顶层缺精灵数组 ps：%s" % _GAME_IMPORT_FAILED)
    elif not isinstance(entries, list):
        errors.append("精灵数组 ps 不是数组（实际是%s）：%s" % (_game_type_name(entries), _GAME_IMPORT_FAILED))
    else:
        seen_slots = set()
        for index, entry in enumerate(entries):
            _game_check_pet(entry, "ps[%d]" % index, errors, warnings, seen_slots)
    if "sc" in obj:
        _game_check_combo(obj.get("sc"), errors, warnings)
    # 召唤/契约精灵不该再单独占一条 ps（官方导出只写在召唤者的 a 里）
    if isinstance(entries, list):
        summoned = set()
        for entry in entries:
            if isinstance(entry, dict) and entry.get("ar") == GAME_LINK_SUMMON and isinstance(entry.get("a"), dict):
                slot = entry["a"].get("p")
                if isinstance(slot, int):
                    summoned.add(slot)
        for index, entry in enumerate(entries):
            if isinstance(entry, dict) and entry.get("p") in summoned:
                warnings.append("ps[%d] 的 %s 号格是被召唤精灵，官方导出不会单独列它"
                                % (index, entry.get("p")))
    return {"ok": not errors, "version": version, "object": obj,
            "errors": errors, "warnings": warnings}


def _game_check_combo(combo, errors, warnings):
    """`SpreadSkillCombo`（`sc`）：`h`/`p` 的 `i`、`ts.s[]` 的 `i` 与位置项 `p`/`i` 都要是整数。"""
    if not isinstance(combo, dict):
        errors.append("技能组合 sc 不是对象（实际是%s）：%s" % (_game_type_name(combo), _GAME_IMPORT_FAILED))
        return
    for key, label in (("h", "英雄技"), ("p", "生效通灵技")):
        if key not in combo:
            continue
        item = combo.get(key)
        if not isinstance(item, dict) or not isinstance(item.get("i"), int) or isinstance(item.get("i"), bool):
            # 官方 SpreadHeroSkill/SpreadPsychicsSkill.formByObject 缺 i 时取 255、恒返回 true，不会导致导入失败
            warnings.append("sc.%s（%s）缺整数技能号 i：游戏会按 255 处理（相当于没有）" % (key, label))
    ts = combo.get("ts")
    if ts is None:
        return
    if not isinstance(ts, dict):
        errors.append("sc.ts 不是对象（实际是%s）：%s" % (_game_type_name(ts), _GAME_IMPORT_FAILED))
        return
    segments = ts.get("s")
    if segments is None:
        return
    if not isinstance(segments, list):
        errors.append("sc.ts.s 不是数组（实际是%s）：%s" % (_game_type_name(segments), _GAME_IMPORT_FAILED))
        return
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict) or not isinstance(segment.get("i"), int) or isinstance(segment.get("i"), bool):
            errors.append("sc.ts.s[%d] 缺整数技能号 i：%s" % (index, _GAME_IMPORT_FAILED))
            continue
        targets = segment.get("s")
        if targets is None:
            continue
        if not isinstance(targets, list):
            errors.append("sc.ts.s[%d].s 不是数组（实际是%s）：%s"
                          % (index, _game_type_name(targets), _GAME_IMPORT_FAILED))
            continue
        for position, target in enumerate(targets):
            where = "sc.ts.s[%d].s[%d]" % (index, position)
            if not isinstance(target, dict):
                errors.append("%s 不是对象（实际是%s）：%s" % (where, _game_type_name(target), _GAME_IMPORT_FAILED))
                continue
            if not isinstance(target.get("p"), int) or isinstance(target.get("p"), bool):
                errors.append("%s 缺整数格号 p：%s" % (where, _GAME_IMPORT_FAILED))
            if not isinstance(target.get("i"), int) or isinstance(target.get("i"), bool):
                errors.append("%s 缺整数效果下标 i：%s" % (where, _GAME_IMPORT_FAILED))
    return


def _game_compact(value, where="阵型"):
    """官方对象的紧凑文本：键顺序由调用方保证，值只允许整数/对象/对象数组。"""
    if isinstance(value, bool) or isinstance(value, float) or value is None:
        raise FormationCodeError("%s里有无法编码的值 %r（官方格式只有整数）" % (where, value))
    if isinstance(value, int):
        return str(value)
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            if not isinstance(key, str) or not _GAME_KEY.fullmatch(key):
                raise FormationCodeError("%s里的键 %r 只能由小写字母组成" % (where, key))
            parts.append(key + _game_compact(item, "%s.%s" % (where, key)))
        return "{" + "".join(parts) + "}"
    if isinstance(value, list):
        # 空数组是合法写法（没有转换技时官方就是 `ts{s[]}`）；非空数组的元素一律是对象，
        # 相邻整数在紧凑文本里无法区分，所以整数数组直接报错。
        for item in value:
            if not isinstance(item, dict):
                raise FormationCodeError("%s的数组元素必须是对象（相邻整数在紧凑文本里无法区分）" % where)
        return "[" + "".join(_game_compact(item, where) for item in value) + "]"
    raise FormationCodeError("%s里有无法编码的值 %r" % (where, value))


def game_encode(obj):
    """官方对象 → 阵型代码（`AQ` + Base64(紧凑文本) + `LEGEND`）。

    键顺序按游戏导出固定：顶层 `v, ps, sc, a, i`；精灵 `p, r, f, ar, a`；
    `sc` 是 `h, p, ts`，`ts.s[]` 每项 `s, i`，位置项 `p, i`。
    要求 `game_encode(game_parse(CODE)["object"]) == CODE`（对游戏导出的代码逐字成立）。
    """
    if not isinstance(obj, dict):
        raise FormationCodeError("阵型代码的顶层必须是对象")
    unknown = [key for key in obj if key not in GAME_TOP_KEYS]
    if unknown:
        raise FormationCodeError("官方阵型对象里有不认识的键（%s）：请先经 to_game 规范化"
                                 % "、".join(sorted(unknown)))
    if "ps" not in obj:
        raise FormationCodeError("官方阵型对象缺精灵数组 ps")
    ordered = {"v": _game_int(obj.get("v"), "v")}
    ordered["ps"] = [_game_pet_text(entry, "ps") for entry in _game_list(obj["ps"], "ps")]
    if "sc" in obj:
        ordered["sc"] = _game_combo_text(obj["sc"])
    if "a" in obj:
        ordered["a"] = _game_int(obj["a"], "a")
    if "i" in obj:
        ordered["i"] = _game_int(obj["i"], "i")
    text = _game_compact(ordered)
    return PREFIX + base64.b64encode(text.encode("ascii")).decode("ascii") + SUFFIX


def _game_int(value, where):
    if isinstance(value, bool) or not isinstance(value, int):
        raise FormationCodeError("%s 应为整数（实际是 %r）" % (where, value))
    return value


def _game_list(value, where):
    if not isinstance(value, list):
        raise FormationCodeError("%s 应为数组（实际是 %r）" % (where, value))
    return value


def _game_pet_text(entry, where):
    """一个精灵条目的紧凑文本（键顺序 `p, r, f, ar, a`）。"""
    if not isinstance(entry, dict):
        raise FormationCodeError("%s 里的一项不是对象（实际是 %r）" % (where, entry))
    unknown = [key for key in entry if key not in GAME_PET_KEYS]
    if unknown:
        raise FormationCodeError("%s 里有不认识的键（%s）：请先经 to_game 规范化"
                                 % (where, "、".join(sorted(unknown))))
    out = {}
    for key in GAME_PET_KEYS:
        if key not in entry:
            continue
        if key == "a":
            child = entry["a"]
            if not isinstance(child, dict):
                raise FormationCodeError("%s 的关联精灵 a 不是对象（实际是 %r）" % (where, child))
            out["a"] = _game_pet_text(child, where + ".a")
        else:
            out[key] = _game_int(entry[key], "%s.%s" % (where, key))
    return out


def _game_combo_text(combo):
    """`sc` 的紧凑文本（键顺序 `h, p, ts`；`ts.s[]` 每项 `s, i`）。"""
    if not isinstance(combo, dict):
        raise FormationCodeError("sc 应为对象（实际是 %r）" % (combo,))
    unknown = [key for key in combo if key not in ("h", "p", "ts")]
    if unknown:
        raise FormationCodeError("sc 里有不认识的键（%s）：请先经 to_game 规范化" % "、".join(sorted(unknown)))
    out = {}
    for key in ("h", "p"):
        if key in combo:
            item = combo[key]
            if not isinstance(item, dict):
                raise FormationCodeError("sc.%s 应为对象（实际是 %r）" % (key, item))
            out[key] = {"i": _game_int(item.get("i"), "sc.%s.i" % key)}
    if "ts" in combo:
        ts = combo["ts"]
        if not isinstance(ts, dict):
            raise FormationCodeError("sc.ts 应为对象（实际是 %r）" % (ts,))
        segments = []
        for index, segment in enumerate(_game_list(ts.get("s", []), "sc.ts.s")):
            where = "sc.ts.s[%d]" % index
            if not isinstance(segment, dict):
                raise FormationCodeError("%s 不是对象（实际是 %r）" % (where, segment))
            item = {}
            if "s" in segment:
                targets = []
                for position, target in enumerate(_game_list(segment["s"], where + ".s")):
                    if not isinstance(target, dict):
                        raise FormationCodeError("%s.s[%d] 不是对象（实际是 %r）" % (where, position, target))
                    targets.append({"p": _game_int(target.get("p"), "%s.s[%d].p" % (where, position)),
                                    "i": _game_int(target.get("i"), "%s.s[%d].i" % (where, position))})
                # 官方 toObject 总写 s（空数组也写成 `s[]`），保持逐字一致
                item["s"] = targets
            item["i"] = _game_int(segment.get("i"), where + ".i")
            segments.append(item)
        out["ts"] = {"s": segments}
    return out


# ---------------------------------------------------------------- 项目内部阵型 → 官方对象

def _link_type_of(value, warnings, where):
    """内部 `ar`（缺省 = 契约）→ 官方 1/2；其他值原样保留并写提示。"""
    if value is None:
        return GAME_LINK_SUMMON
    if isinstance(value, bool) or not isinstance(value, int):
        warnings.append("%s 的关联类型 ar=%r 不是整数，已原样保留" % (where, value))
        return value
    if value in (GAME_LINK_SUMMON, GAME_LINK_CARRY):
        return value
    warnings.append("内部阵型 %s 的关联类型 ar=%d 不是 1（召唤/契约）或 2（携带），已原样保留" % (where, value))
    return value


def _user_pet_text(entry, warnings, where):
    """内部精灵条目 → 官方精灵条目（只留官方键，`f == r` 时去掉 `f`）。"""
    if not isinstance(entry, dict):
        raise FormationCodeError("%s 不是对象（实际是 %r）" % (where, entry))
    unknown = [key for key in entry if key not in GAME_PET_KEYS]
    if unknown:
        warnings.append("%s 有官方导出不会写的键（%s），已丢弃" % (where, "、".join(sorted(unknown))))
    out = {}
    if "p" in entry:
        out["p"] = entry["p"]
    if "r" in entry:
        out["r"] = entry["r"]
    if "f" in entry and entry.get("f") != entry.get("r"):
        out["f"] = entry["f"]
    link = entry.get("a")
    if link is not None:
        out["a"] = _user_pet_text(link, warnings, where + ".a")
        out["ar"] = _link_type_of(entry.get("ar"), warnings, where)
    elif "ar" in entry:
        warnings.append("%s 有 ar 但没有关联精灵 a，已丢弃 ar" % where)
    return out


def _game_combo_of(source, warnings):
    """内部 `sc` → 官方 `h{i}` / `p{i}` / `ts{s}`（缺的补 0 / 空数组）。"""
    source = source if isinstance(source, dict) else {}
    out = {}
    for key, label in (("h", "英雄技"), ("p", "生效通灵技")):
        item = source.get(key)
        if isinstance(item, dict) and isinstance(item.get("i"), int) and not isinstance(item.get("i"), bool):
            out[key] = {"i": item["i"]}
        elif item is None:
            out[key] = {"i": 0}
        else:
            warnings.append("内部阵型的 %s（sc.%s）缺少整数技能号，已按没有处理" % (label, key))
            out[key] = {"i": 0}
    ts = source.get("ts") if isinstance(source.get("ts"), dict) else {}
    segments = ts.get("s") if isinstance(ts.get("s"), list) else []
    written = []
    for index, segment in enumerate(segments):
        where = "内部阵型 sc.ts.s[%d]" % index
        if not isinstance(segment, dict):
            warnings.append("%s 不是对象，已丢弃" % where)
            continue
        unknown = [key for key in segment if key not in ("s", "i")]
        if unknown:
            warnings.append("%s 有官方导出不会写的键（%s），已丢弃" % (where, "、".join(sorted(unknown))))
        if not isinstance(segment.get("i"), int) or isinstance(segment.get("i"), bool):
            warnings.append("%s 缺整数技能号 i，已丢弃该段" % where)
            continue
        targets = []
        for position, target in enumerate(segment.get("s") if isinstance(segment.get("s"), list) else []):
            spot = "%s.s[%d]" % (where, position)
            if not isinstance(target, dict):
                warnings.append("%s 不是对象，已丢弃" % spot)
                continue
            target_unknown = [key for key in target if key not in ("p", "i")]
            if target_unknown:
                warnings.append("%s 有官方导出不会写的键（%s），已丢弃" % (spot, "、".join(sorted(target_unknown))))
            if not isinstance(target.get("p"), int) or isinstance(target.get("p"), bool):
                warnings.append("%s 缺整数格号 p，已丢弃" % spot)
                continue
            if not isinstance(target.get("i"), int) or isinstance(target.get("i"), bool):
                warnings.append("%s 缺整数效果下标 i，已丢弃" % spot)
                continue
            targets.append({"p": target["p"], "i": target["i"]})
        written.append({"s": targets, "i": segment["i"]})
    out["ts"] = {"s": written}
    return out


def _base_pet_entry(entry, base_of):
    """只写本体：`r` 换成 `base_of(r)`，并删掉 `f`（含并进 `a` 的 faceId）。

    `f` 是 faceId（皮肤）；`r` 已经换成本体后再留着它，游戏仍会按皮肤匹配外观，
    所以要一并删掉。内部条目没有 `r` 时保持原样（不凭空补一个 None，交给 `game_parse` 报错）。
    """
    out = dict(entry)
    out.pop("f", None)
    if "r" in out:
        out["r"] = base_of(out["r"])
    link = out.get("a")
    if isinstance(link, dict):
        link = dict(link)
        link.pop("f", None)
        if "r" in link:
            link["r"] = base_of(link["r"])
        out["a"] = link
    return out


def to_game(formation, formation_id=None, affix=None, base_of=None):
    """项目内部阵型（`decode` 的结果或试用模拟器的 `side.formation`）→ (官方对象, 提示)。

    与官方导出对齐的三处：`v`/`i`/`ps` 三个必需键一定写出；契约/召唤精灵只写在召唤者的
    `a` 里（`ar=1`，不再单独占一条 `ps`）；有 `a` 就一定写 `ar`（内部「`ar` 缺省 = 契约」）。
    返回的对象可直接交给 `game_encode`（键顺序也按官方导出排列）。

    `base_of`（raceId → 本体 raceId 的函数）非空时只写精灵本体：每个条目与它 `a` 里的
    `r` 都换成 `base_of(r)` 并删掉 `f`；为 None 时输出与以前逐字相同。
    """
    if not isinstance(formation, dict):
        raise FormationCodeError("内部阵型必须是对象（实际是 %r）" % (formation,))
    warnings = []
    for key in formation:
        if key not in ("ps", "sc", "a", "i", "v"):
            warnings.append("内部阵型有官方导出不会写的顶层键（%s），已丢弃" % key)
    entries = formation.get("ps")
    if entries is None:
        entries = []
    if not isinstance(entries, list):
        raise FormationCodeError("内部阵型的 ps 应为数组（实际是 %r）" % (entries,))
    pets = []
    for index, entry in enumerate(entries):
        pets.append(_user_pet_text(entry, warnings, "内部阵型 ps[%d]" % index))

    # 契约/召唤精灵（ar=1）应该只写在召唤者的 `a` 里（`a.p` 是它自己的格子）：
    # 官方导出从不单列被召唤精灵，所以这里把指向的单独条目删掉，并把它带的皮肤（f）并进 a。
    dropped = set()
    for entry in pets:
        link = entry.get("a")
        if entry.get("ar") != GAME_LINK_SUMMON or not isinstance(link, dict):
            continue
        link_slot = link.get("p")
        if not isinstance(link_slot, int) or link.get("r") is None or link_slot == entry.get("p"):
            continue                # a.p == p 是畸形输入（召唤精灵不会和主人同格），不动其他条目
        for index, other in enumerate(pets):
            if index in dropped or other is entry or other.get("p") != link_slot:
                continue
            if other.get("r") != link.get("r"):
                warnings.append("关联精灵（a）与 %d 号格的单独条目本体不同（%s ≠ %s），已删除那条单独条目"
                                % (link_slot, link.get("r"), other.get("r")))
            if "f" in other:
                link["f"] = other["f"]
            dropped.add(index)
            break
    pets = [entry for index, entry in enumerate(pets) if index not in dropped]
    if base_of is not None:
        pets = [_base_pet_entry(entry, base_of) for entry in pets]

    version = formation.get("v")
    if version is not None and version != GAME_LATEST_VERSION:
        warnings.append("内部阵型的版本号 v=%r 不是 %d，已按 %d 导出"
                        % (version, GAME_LATEST_VERSION, GAME_LATEST_VERSION))
    if formation_id is None:
        formation_id = formation.get("i")
    if not isinstance(formation_id, int) or isinstance(formation_id, bool):
        warnings.append("阵型 id 未知，按 %d（九宫格）" % GAME_DEFAULT_FORMATION_ID)
        formation_id = GAME_DEFAULT_FORMATION_ID
    if affix is None:
        affix = formation.get("a")
    if not isinstance(affix, int) or isinstance(affix, bool):
        if affix is not None:
            warnings.append("阵型加成 a=%r 不是整数，已按 0（无加成）" % (affix,))
        affix = 0

    obj = {"v": GAME_LATEST_VERSION, "ps": pets, "sc": _game_combo_of(formation.get("sc"), warnings),
           "a": affix, "i": formation_id}
    return obj, warnings
