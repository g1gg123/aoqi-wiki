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
    """按本体 raceId 归组背包精灵；图鉴里查不到的精灵按 base_race_id 兜底，再查不到才以自身 raceId 为本体。

    2026-12-03（离线滞后防御）：本地 `start~*.xml` 缓存过期时，图鉴里会**缺少新皮肤**
    （例：缓存停在 manifest 20261120092143360 时没有 7721 道隐无名·极），此时旧实现直接用
    `rid` 当本体，导致新皮肤在 `by_base` 里对不上阵型代码里的本体槽位、被整只跳过（表现为
    「代码格 N 的本体 XXXX 对应不上我方单位」）。背包记录自带 `base_race_id`，先回退到它
    （若该本体也在 `info` 里则取 `info[base]["base"]`，兼容皮肤套皮肤），只有完全没有
    `base_race_id` 时才退回 `rid`。
    """
    out = {}
    for p in pets:
        rid = p["race_id"]
        if rid in info:
            base = info[rid]["base"]
        else:
            base = p.get("base_race_id")
            if base is None:
                base = rid
            else:
                try:
                    base = int(base)
                except (TypeError, ValueError):
                    pass
                if base in info:
                    base = info[base]["base"]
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


# ================================================================ 战报反编我方进攻阵型
#
# 实证口径（2026-11-29，data/pvp_benchmarks/battles 的 14 场真实战报逐场核对）：
#   - `raw.or.team[own].players[0].cts[]` 的 `id` 与 output/roster.json 的实例号 100% 相等
#     （唯一例外是战斗中变身/天觉替换，此时 raceId 变成临时代码，见 persistent 说明）；
#   - `ias`/`ibs` 真 = 开战后登场的克隆体 / 天觉一类，**不占阵型格**（14 场里这些单位
#     100% 不在守阵 cf.ps 的站位上）；
#   - `icr` 真 = 猎手/替身类附加单位（客户端 `FighterInfo.isChaser` → `transFromRaceId`），
#     同样**不占阵型格**；
#   - **B4（2026-12-07）：形态/皮肤号以「战报实际出战的 raceId」为准。** 战报的 `oRaceId`
#     是出战前的原始种族，会因形态切换与背包快照不一致；2026-12-07 的 bi_44868074222
#     实例 2180 就是活例子：战报 raceId=7547（[灵初]圣意解神·赤 7545 的皮肤），背包里是
#     7548（另一只本体 7546 的同名皮肤），旧逻辑按背包编号把 0 号格编成了完全另一只精灵。
#     所以主精灵与契约/召唤两级都改成：有 `oRaceId` 时取**归一后的本尊**与战报 raceId 比
#     较，只要两者不一致就一律采信战报，并把「形态切换」如实写进 warnings。
#   - `ics` 真 = 契约/召唤精灵，**占自己的格**，官方阵型对象里只写在召唤者的 `a` 里（`ar=1`）；
#   - 战报**没有**阵型加成 `a`、**没有**生效通灵技 `sc.p`、**没有**元能技 `sc.ts`：
#     这三项一律留缺省并计入 `missing_fields`，绝不臆造。
RECONSTRUCT_SOURCE = "battle_report_reconstructed"


def _int_of(value):
    """值 → int；bool 与非整数返回 None。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _slots_of_cts(cts):
    """`cts[]` → (主精灵, 契约/召唤, 开战后登场, 猎手)；每项都是 (格号, 实例号, 战报种族)。

    2026-12-07（B4）：第 5 项是 `oRaceId`（出战前的原始种族，可能缺失）。战报 `raceId` 是
    实际出战的号，`oRaceId` 是出战前的号；两者不同通常意味着战斗中形态切换（例如
    bi_44868074222 实例 2180：raceId=7547 而 oRaceId=7547、背包却是 7548）。重建时用它判断
    「背包编号是否已经不能代表本场出战的精灵」。
    """
    mains, contracts, appeared, chasers = [], [], [], []
    for item in cts or ():
        if not isinstance(item, dict):
            continue
        x, y = _int_of(item.get("x")), _int_of(item.get("y"))
        if x is None or y is None or not (0 <= x <= 2 and 0 <= y <= 2):
            continue
        slot = y * 3 + x
        entry = (slot, _int_of(item.get("id")), _int_of(item.get("raceId")),
                 _int_of(item.get("oRaceId")))
        if item.get("ias") is True or item.get("ibs") is True:
            appeared.append(entry)
        elif item.get("icr") is True:
            chasers.append(entry)
        elif item.get("ics") is True:
            contracts.append(entry)
        else:
            mains.append(entry)
    return mains, contracts, appeared, chasers


def _pet_entry(slot, skin_race, base_race):
    """(格号, 皮肤 raceId) → 官方精灵条目：`r` 写本体（与官方导出一致），皮肤不同再写 `f`。"""
    entry = {"p": slot, "r": base_race or skin_race}
    if base_race and skin_race and base_race != skin_race:
        entry["f"] = skin_race
    return entry


def _reported_form_race(report_race, original_race, base_of):
    """战报的 `(raceId, oRaceId)` → 本场**实际上阵的形态号**（B4 口径）。

    规则（2026-12-07 定案，逐场核对 60 场历史战报）：
      - `oRaceId` 缺失或与 `raceId` 相等：没有形态切换，直接用 `raceId`；
      - 两者不等：`oRaceId` 是出战前的原始种族、`raceId` 是战场上的号。若 `oRaceId` 与
        `raceId` **归属同一本尊**（`base_of` 归一后相等），说明只是同一个人的形态切换 → 取
        实际出战的 `raceId`；
      - 两者归属**不同本尊**：`raceId` 是临时/替身号（见 bi_44757670354 的 713 / 7617 一族），
        背包里的编号仍代表这只精灵 → 取 `oRaceId`（归一前形态），避免把代码编成临时号。

    返回 `(race, note)`：`race` 是本场应该写进阵型码的形态号；`note` 非空时是需要如实
    记录的中文说明（形态切换 / 临时号）。两者都拿不到时返回 `(None, None)`。
    """
    race = _int_of(report_race)
    original = _int_of(original_race)
    if race is None:
        return original, None
    if original is None or original == race:
        return race, None
    if base_of is None:
        # 没有图鉴就分不清「同本尊换形态」与「临时号」：保守取战报 raceId（那是真实出战的号）
        return race, None
    if base_of.get(original, original) == base_of.get(race, race):
        return race, ("形态切换：战报 raceId=%s（oRaceId=%s，同属本尊 %s），阵型码按实际出战号写"
                      % (race, original, base_of.get(race, race)))
    return original, ("战报 raceId=%s 与 oRaceId=%s 分属不同本尊（%s / %s），按出战前的 %s 写"
                      % (race, original, base_of.get(race, race), base_of.get(original, original),
                         original))

def reconstruct_attacker_formation_code(battle, own_team_id, roster, dictionary=None, summoners=None,
                                        strict=True):
    """战报 + 背包 → 我方进攻阵型（内部 AQ…LEGEND 代码）与逐字段来源说明。

    参数：
      battle         战报本体（含 `raw.or`；也可以直接传 battle-inspection 的 `battles[0]`）；
      own_team_id    我方队伍号（`raw.or.team` 的下标）；
      roster         背包 `{"pets": [...]}` 或 pets 列表（要 `instance_id`/`race_id`）；
      dictionary     图鉴 `{raceId: 记录}`（可选；给了才能做本体归组、通灵技反查与反向试装配），
      summoners      `{本体: {本体: 系数}}`（`summon_coeffs.summoners`；契约归属必需），
      strict         True 时任何一项无法唯一确定就返回 None（不拼半成品码）。

    返回 dict：
      `code`            反编出的代码（失败为 None）；
      `decoded`         `decode(code)` 的结果；
      `source_fields`   每个字段的证据来源（`battle` / `roster` / `summon` / `default`）；
      `missing_fields`  战报不携带、只能留缺省的字段（`a` / `sc.p` / `sc.ts` …）；
      `warnings`        中文说明（含战报种族与背包种族不一致这类观察）；
      `verify`          自检明细（decode/encode 往返、`game_parse`、`build_slots` 逐格比对）；
      `ok`              自检是否全部通过。
    """
    warnings = []
    missing = []
    source_fields = {}
    verify = {"decode_ok": False, "encode_round_trip": None, "game_parse_ok": None,
              "build_slots_ok": None, "slot_match": [], "slot_diff": []}
    raw = (battle or {}).get("raw") if isinstance(battle, dict) else None
    if not isinstance(raw, dict):
        return _reconstruct_fail("战报没有 raw（不是 battle_report 的规范化结果）", warnings, missing, source_fields, verify)
    teams = ((raw.get("or") or {}).get("team")) or []
    team = None
    for index, item in enumerate(teams):
        if own_team_id is not None and index == int(own_team_id):
            team = item
    if not isinstance(team, dict) or not (team.get("players") or []):
        return _reconstruct_fail("找不到我方队伍（own_team_id=%r）" % (own_team_id,), warnings, missing, source_fields, verify)
    player = team["players"][0]
    if not isinstance(player, dict):
        return _reconstruct_fail("我方玩家不是对象", warnings, missing, source_fields, verify)
    pets = roster if isinstance(roster, list) else (roster or {}).get("pets")
    if not isinstance(pets, list) or not pets:
        return _reconstruct_fail("没有可用的背包 JSON（缺 pets）", warnings, missing, source_fields, verify)
    by_instance = {}
    for pet in pets:
        if not isinstance(pet, dict):
            continue
        iid = _int_of(pet.get("instance_id"))
        if iid is not None:
            by_instance[iid] = pet
    base_of = _base_map(dictionary)

    def base_race(race):
        value = _int_of(race)
        if value is None:
            return None
        return base_of.get(value, value)

    mains, contracts, appeared, chasers = _slots_of_cts(player.get("cts"))
    if not mains:
        return _reconstruct_fail("战报里没有可用的我方主精灵", warnings, missing, source_fields, verify)
    if appeared:
        warnings.append("战报里 %d 个开战后登场/克隆单位不占阵型格（%s），已排除"
                        % (len(appeared), "、".join("id=%s" % (iid,) for _s, iid, _r, _o in appeared)))
    if chasers:
        warnings.append("战报里 %d 个猎手/替身类附加单位不占阵型格（%s），已排除；"
                        % (len(chasers), "、".join("id=%s" % (iid,) for _s, iid, _r, _o in chasers)))

    # —— 主精灵：格号 → 本体 raceId（官方导出写本体）+ 皮肤号（与本体不同时写 f）——
    entries = {}
    instances = {}
    # 背包里查不到实例的格子：种族只能取战报 raceId，反向试装配没有实例可放 ⇒ 这些格
    # 记为「未核验」而不是「不一致」（背包快照早于本场时很常见；不因此判失败，也不悄悄放过）
    unverified = []
    # B4：背包里有这一格的实例、但它与本场出战的不是同一只（形态/皮肤换了、或快照过期）时，
    # 反向试装配出来的那一格必然对不上 —— 这不是「代码编错了」，而是背包数据不能代表本场。
    # 单独记下来，与「实例缺失」一样按「未核验」处理，并在 verify 里如实写明原因。
    form_switched = []
    for slot, iid, report_race, original_race in mains:
        pet = by_instance.get(iid) if iid is not None else None
        roster_race = _int_of((pet or {}).get("race_id"))
        reported, form_note = _reported_form_race(report_race, original_race, base_of)
        if form_note:
            warnings.append("%d 号格实例 %s %s" % (slot, iid, form_note))
        # B4 口径：背包编号只在「与本场出战形态是同一只」时才算数。形式有两种：
        #   (a) 本尊相同（皮肤/形态换了个号）→ 用战报的形态号，保证阵型码编的是本场这只；
        #   (b) 本尊不同（背包快照过期/实例被复用）→ 也只能用战报的号，否则会编成另一只精灵。
        # `_reported_form_race` 已经把「临时/替身号」那一类退回到 oRaceId，这里只需判断是否可靠。
        if reported is not None and roster_race is not None \
                and base_of.get(roster_race, roster_race) != base_of.get(reported, reported):
            skin = reported
            warnings.append("%d 号格实例 %s 背包 raceId=%s（本尊 %s）与本场出战 %s（本尊 %s）不是同一只，"
                            "阵型码按战报写 %s"
                            % (slot, iid, roster_race, base_of.get(roster_race, roster_race),
                               reported, base_of.get(reported, reported), reported))
            form_switched.append(slot)
        else:
            skin = reported if reported is not None else roster_race
        if skin is None:
            return _reconstruct_fail("%d 号格的主精灵既没有背包记录也没有 raceId" % slot,
                                     warnings, missing, source_fields, verify)
        if pet is None:
            unverified.append(slot)
            warnings.append("%d 号格的实例 %s 不在当前背包 JSON 里，种族取战报 raceId %s"
                            % (slot, iid, report_race))
        elif report_race is not None and report_race != skin:
            warnings.append("%d 号格实例 %s 战报 raceId=%s 与最终采用的 %s 不同（按 B4 口径取战报实际出战形态），"
                            "阵型码写 %s" % (slot, iid, report_race, skin, skin))
        if slot in entries:
            return _reconstruct_fail("%d 号格出现多个主精灵，无法无歧义还原 ps" % slot,
                                     warnings, missing, source_fields, verify)
        entries[slot] = _pet_entry(slot, skin, base_race(skin))
        instances[slot] = iid
    source_fields["ps[].p/r"] = ("battle（cts 的 x/y、id、raceId/oRaceId）+ roster（实例校验）+ "
                                 "图鉴（皮肤/形态 → 本体）")
    source_fields["ps[].f"] = "battle/roster（皮肤 raceId；与本体相同则省略）"

    # —— 契约/召唤：按官方召唤表唯一归属——
    if contracts:
        if not summoners:
            return _reconstruct_fail("有契约/召唤精灵但召唤表 SummonConfig 不可用，无法确定归属",
                                     warnings, missing, source_fields, verify)
        for slot, iid, report_race, original_race in contracts:
            pet = by_instance.get(iid) if iid is not None else None
            roster_race = _int_of((pet or {}).get("race_id"))
            reported, form_note = _reported_form_race(report_race, original_race, base_of)
            if form_note:
                warnings.append("%d 号格契约/召唤精灵（实例 %s）%s" % (slot, iid, form_note))
            if reported is not None and roster_race is not None \
                    and base_of.get(roster_race, roster_race) != base_of.get(reported, reported):
                skin = reported
                warnings.append("%d 号格契约/召唤精灵实例 %s 背包 raceId=%s 与本场出战 %s 不是同一只，"
                                "阵型码按战报写 %s" % (slot, iid, roster_race, reported, reported))
            else:
                skin = reported if reported is not None else roster_race
            if skin is None:
                return _reconstruct_fail("%d 号格的契约精灵缺少种族号" % slot, warnings, missing, source_fields, verify)
            target = base_race(skin)
            owners = [owner for owner, entry in entries.items()
                      if target in (summoners.get(base_of.get(entry["r"], entry["r"])) or {})]
            if len(owners) != 1:
                return _reconstruct_fail(
                    "%d 号格的契约/召唤精灵 %s（实例 %s）在召唤表里有 %d 个候选主人（%s），无法唯一归属"
                    % (slot, skin, iid, len(owners),
                       "、".join("%d 号格" % owner for owner in sorted(owners)) or "无"),
                    warnings, missing, source_fields, verify)
            owner = owners[0]
            if owner == slot:
                return _reconstruct_fail("%d 号格的契约精灵归属到自己这一格" % slot,
                                         warnings, missing, source_fields, verify)
            entry = entries[owner]
            if "a" in entry:
                return _reconstruct_fail("%d 号格已有契约/召唤精灵，无法再挂 %d 号格"
                                         % (owner, slot), warnings, missing, source_fields, verify)
            entry["a"] = _pet_entry(slot, skin, base_race(skin))
            entry["ar"] = GAME_LINK_SUMMON
            warnings.append("%d 号格的契约/召唤精灵（实例 %s）按召唤表归到 %d 号格"
                            % (slot, iid, owner))
        source_fields["ps[].a/ar"] = "battle（ics 标记）+ summon（SummonConfig.POWER_COEFFS 唯一主人）"
    else:
        source_fields["ps[].a/ar"] = "无契约/召唤精灵"

    # —— 阵型 id / 英雄技：战报直接给 ——
    formation_id = _int_of(player.get("fm"))
    if formation_id is None:
        missing.append("i（阵型 id）")
    source_fields["i"] = "battle（players[0].fm）" if formation_id is not None else "缺省"
    hero = _int_of(player.get("hs"))
    combo = {}
    if hero and hero > 0:
        combo["h"] = {"i": hero}
        source_fields["sc.h"] = "battle（players[0].hs）"
    else:
        missing.append("sc.h（英雄技）")
    # 生效通灵技 sc.p：战报的 ppbf.pbid 是玩家层「通灵条 buffer」，不是技能号，不能拿来顶替。
    missing.append("sc.p（生效通灵技）")
    warnings.append("战报只给玩家层通灵条 ppbf.pbid=%r（buffer，不是技能号），生效通灵技 sc.p 留缺省；"
                    "由 pvp_input 在阵营唯一通灵师时按唯一性推定" % ((player.get("ppbf") or {}).get("pbid"),))
    missing.append("sc.ts（元素技/赋能技/幻元技）")
    warnings.append("战报不携带元能技（pl.tsd），sc.ts 留缺省")
    missing.append("a（阵型加成档位 addpi）")
    warnings.append("战报不携带阵型加成档位（addpi），a=0 留缺省；本场模拟因此少一层阵型加成")

    formation = {}
    formation["ps"] = [entries[slot] for slot in sorted(entries)]
    if combo:
        formation["sc"] = combo
    # A4（2026-12-07 调研结论，60 场历史战报逐场核对）：战报**没有任何字段**能反推出
    # 攻方阵型加成档位。核对过的候选全部否定：
    #   - `players[].items[]` 的 type 4/5/6/7：type 4 的 `id/num` 与守阵 `cf.addpi` 无相关性
    #     （同一 (id=14,num=31) 在 addpi 1/3/4/6 都出现过）；type 6 的 `ids` 与英雄技 `hs`
    #     110/110 全部对不上；type 7 的 `cs` 键与守阵 `pcs` 36/36 全部对不上；
    #   - `players[].ppbf`（`{mp, pbid, cp}`）是玩家层通灵条 buffer（`pbid` 是 bufferId 不是
    #     技能号），与阵型加成无关；
    #   - raw 里根本没有 `addpi` / `affixAttributeId` 这类键（60 场全文检索 0 命中）。
    # 所以攻方档位如实标成 `unknown`（不是「已验证的 0」），写进 `affix_source` 与 source_fields。
    affix_source = "unknown"
    source_fields["a"] = "unknown（战报不携带 addpi，items/ppbf/raw 都反推不出）"
    formation["a"] = 0
    if formation_id is not None:
        formation["i"] = formation_id
    if strict and missing and any("i（阵型 id）" == item for item in missing):
        return _reconstruct_fail("缺阵型 id，不拼码", warnings, missing, source_fields, verify)
    try:
        code = encode(formation)
    except FormationCodeError as exc:
        return _reconstruct_fail("阵型对象无法编码：%s" % exc, warnings, missing, source_fields, verify)
    except TypeError as exc:
        return _reconstruct_fail("阵型对象无法编码：%s" % exc, warnings, missing, source_fields, verify)
    verify["decode_ok"] = True
    try:
        decoded = decode(code)
    except FormationCodeError as exc:
        return _reconstruct_fail("反编出的代码无法解码：%s" % exc, warnings, missing, source_fields, verify)
    try:
        verify["encode_round_trip"] = (encode(decoded) == code)
    except FormationCodeError:
        verify["encode_round_trip"] = False
    # 官方口径自检：internal → to_game → game_encode → game_parse（与 formation_self_check 同一套）。
    try:
        game_obj, game_warnings = to_game(decoded)
        game_code = game_encode(game_obj)
        parsed = game_parse(game_code)
        verify["game_parse_ok"] = bool(parsed.get("ok"))
        verify["game_parse_errors"] = list(parsed.get("errors") or [])[:5]
        verify["game_code"] = game_code
        if game_warnings:
            verify["game_notes"] = list(game_warnings)[:5]
    except Exception as exc:                       # noqa: BLE001 - 自检失败只记录
        verify["game_parse_error"] = "%s：%s" % (type(exc).__name__, exc)
    ok = bool(verify["decode_ok"] and verify["encode_round_trip"] and verify["game_parse_ok"])
    # 反向试装配：只有给了图鉴与背包才能做，逐格比对主精灵/契约的 (格号, raceId)
    verify["unverified_slots"] = sorted(unverified)
    verify["form_switched_slots"] = sorted(form_switched)
    if dictionary and verify["decode_ok"]:
        slot_ok, slot_rows, slot_diff = _verify_slots_by_build(
            decoded, pets, dictionary, entries, warnings, unverified_slots=unverified,
            form_switched_slots=form_switched)
        verify["build_slots_ok"] = slot_ok
        verify["slot_match"] = slot_rows
        verify["slot_diff"] = slot_diff
        ok = ok and slot_ok
    else:
        warnings.append("没有图鉴，跳过反向试装配自检（只做 decode/encode/game_parse）")
    return {
        "code": code, "decoded": decoded, "source_fields": source_fields,
        "affix_source": affix_source,
        "missing_fields": missing, "warnings": warnings, "verify": verify, "ok": ok,
        "source": RECONSTRUCT_SOURCE, "formation_id": formation_id, "hero_skill": hero,
        "main_slots": sorted(entries), "contract_slots": [row[0] for row in contracts],
    }


def _verify_slots_by_build(decoded, pets, dictionary, entries, warnings, unverified_slots=None,
                           form_switched_slots=None):
    """反编出的代码按官方口径装配回来，与战报的 (格号 → race) 逐格比对。

    unverified_slots：背包里查不到实例的格号。这些格没有实例可供反向装配（构建出来是
    空格），所以只标成「未核验」并写进 warnings，**不判成不一致**——否则背包快照比战报旧时
    会把一份按战报正确还原的代码误判成失败。格号/位置仍然严格比对（空格不会被当成对上）。

    form_switched_slots（B4，2026-12-07）：背包里有该实例、但它与本场出战的**不是同一只**
    （bi_44868074222 的 2180：背包 7548 / 本场 7547）。代码按战报写是对的，反向装配却只能
    装配出背包那只，于是这一格必然对不上。处理方式与 `unverified_slots` 相同：记未核验 +
    写清原因，**不判失败**——判据是「代码与战报一致」，不是「背包与战报一致」。
    """
    info = race_info(dictionary)
    by_base = pets_by_base(pets, info)
    try:
        slots, build_warnings = build_slots(decoded, by_base, info)
    except FormationCodeError as exc:
        warnings.extend([str(exc)])
        return False, [], []
    base_of = _base_map(dictionary)
    # 独立占格的契约/召唤精灵（a.p != p）自己也占一格，装配后那一格会有单位；
    # 期望值必须同样算上它，否则「契约精灵占了自己的格」会被误判成差异。
    expected_slots = dict((slot, entry) for slot, entry in entries.items())
    for slot, entry in entries.items():
        link = entry.get("a") or {}
        if isinstance(link.get("p"), int) and link["p"] != slot:
            expected_slots.setdefault(link["p"], {"r": link.get("r")})
    skipped = set(int(slot) for slot in (unverified_slots or ()))
    switched = set(int(slot) for slot in (form_switched_slots or ()))
    rows, diff, skipped_hit = [], [], []
    for slot in range(9):
        got = slots[slot]
        expected = expected_slots.get(slot)
        pet = got.get("pet") or {}
        link = got.get("link_pet") or {}
        expected_race = (expected or {}).get("r")
        expected_link = ((expected or {}).get("a") or {}).get("r")
        got_race = base_of.get(pet.get("race_id"), pet.get("race_id"))
        got_link = base_of.get(link.get("race_id"), link.get("race_id"))
        # 皮肤与本体都算同一身份：装配回来的是背包实例的皮肤 raceId，代码写的是本体。
        row = {"slot": slot, "expected": expected_race, "got": got_race,
               "expected_link": expected_link, "got_link": got_link,
               "got_skin": pet.get("race_id"), "got_link_skin": link.get("race_id")}
        if slot in skipped and expected_race is not None and got_race is None:
            # 背包缺实例：反向装配拿不到这一格的实例，只记「未核验」，不判不一致
            row["verified"] = False
            row["reason"] = "背包缺该格实例，反向试装配无法覆盖"
            rows.append(row)
            skipped_hit.append(slot)
            continue
        if slot in switched and expected_race is not None and got_race != expected_race:
            # 背包那只与本场出战的不是同一只：代码按战报写是对的，反向装配必然对不上
            row["verified"] = False
            row["reason"] = "背包编号与本场出战形态不是同一只，反向试装配无法覆盖"
            rows.append(row)
            skipped_hit.append(slot)
            continue
        row["verified"] = True
        rows.append(row)
        if expected_race is None and got_race is None:
            continue
        if expected_race != got_race or expected_link != got_link:
            diff.append(row)
    if skipped_hit:
        note = ("%d 个格子（%s）的背包实例不在当前背包 JSON 里，"
                "反向试装配跳过这些格、记为未核验（不判失败）"
                % (len(skipped_hit), "、".join(str(s) for s in skipped_hit)))
        if note not in warnings:
            warnings.append(note)
    for note in build_warnings or ():
        if note not in warnings:
            warnings.append(note)
    return (not diff), rows, diff


def _reconstruct_fail(reason, warnings, missing, source_fields, verify):
    """反编失败 → 统一结构（`code=None`，原因写进 warnings 第一条）。"""
    warnings.insert(0, reason)
    return {"code": None, "decoded": None, "source_fields": source_fields,
            "missing_fields": missing, "warnings": warnings, "verify": verify, "ok": False,
            "source": RECONSTRUCT_SOURCE, "failure": reason}


def _base_map(dictionary):
    """图鉴 → {raceId: 本体 raceId}（沿 groupRaceId 链到根；链不通时取自身）。"""
    by_id = {}
    for key, record in (dictionary or {}).items():
        if not isinstance(record, dict):
            continue
        rid = _int_of(record.get("raceId") or key)
        if rid:
            by_id[rid] = record
    return dict((rid, base_race_of(by_id, rid)) for rid in by_id)

# ================================================================ 我方阵型帧（2_2_10 / 16_5_0）
#
# 形状来源（只读解 SWF 的 ABC 常量池与字节码，见 docs/research/2026-11-29 报告 §1）：
#   `FormationClient.cmdLoadFormationInfos = "2_2_10"` → 下行由
#   `FormationService.onLoadFormationInfos` 处理 → `FormationData.setFormationInfos(params)`，
#   逐字段读 `fis`（阵型数组）、`cfid`（当前阵型 id）、`fl`（等级）、`plan`、`cpid`、`cbid`、
#   `utp`；单条阵型的字段来自 `onFormationPositionChange` / `onFormationChanged`：
#   `id` / `lv` / `ps` / `hs` / `pcs` / `tsd` / `addpi` / `p`（方案）。
#   `16_5_0 = CmdGetDefend`（formation 扩展）是同族「取我方守阵」命令，形状未解出。
#
# **实证状态**：capture/ 的 7 份 pcapng 与 output/ 的 2573 份 json/pcap 里这两条命令出现 0 次，
# 所以 `protocol_verified` 恒为 False；调用方必须再做「与战报出战单位逐格一致」的核验才允许采信。
OWN_FORMATION_PROTOCOL_VERIFIED = False
OWN_FORMATION_COMMANDS = ("2_2_10", "16_5_0")


def _int_or_none(value):
    """值 → int；bool 与非整数返回 None。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _instances_of_ps(value):
    """`cf.ps` / 阵型 `ps` 的 `#` 串 → [(格号, 实例号)]；0 / -1 / 空都是空位。"""
    if isinstance(value, (list, tuple)):
        parts = [str(item) for item in value]
    else:
        parts = str(value or "").split("#")
    if len(parts) != 9:
        return None
    out = []
    for slot, part in enumerate(parts):
        text = part.strip()
        if not text or text in ("0", "-1"):
            continue
        try:
            instance = int(text)
        except ValueError:
            return None
        if instance > 0:
            out.append((slot, instance))
    return out


def own_formation_from_message(message, race_of_instance=None):
    """我方阵型帧 → 轻量阵型记录列表；形状不认识时返回 (None, 中文原因)。

    返回 `([{"id", "level", "ps", "slots", "hs", "pcs", "tsd", "addpi", "plan",
    "instances"}], None)`；`slots` 是 [(格号, 实例号, raceId 或 None)]。
    `race_of_instance(instance_id)` 用来把实例号换成种族号（背包 `instance_id → race_id`）。
    本函数**只按字段名取数**，认不出就返回 None —— 绝不猜位置或凭空补值。
    """
    if not isinstance(message, dict):
        return None, "阵型帧不是对象"
    command = message.get("_cmd")
    if command not in OWN_FORMATION_COMMANDS:
        return None, "命令 %r 不是我方阵型命令（只认 %s）" % (command, "、".join(OWN_FORMATION_COMMANDS))
    candidates = []
    raw_items = message.get("fis")
    if isinstance(raw_items, list):
        candidates = [item for item in raw_items if isinstance(item, dict)]
    elif isinstance(raw_items, dict):
        candidates = [item for item in raw_items.values() if isinstance(item, dict)]
    if not candidates:
        # 单条阵型对象（16_5_0 或 2_2_14 同族响应）：顶层带 ps 才认
        if isinstance(message.get("ps"), (str, list)):
            candidates = [message]
        else:
            return None, "阵型帧里没有 fis（阵型数组）也没有顶层 ps：形状与 SWF 字节码不符，未采信"
    records = []
    for item in candidates:
        parsed = _instances_of_ps(item.get("ps"))
        if parsed is None:
            continue
        slots = []
        for slot, instance in parsed:
            race = None
            if callable(race_of_instance):
                try:
                    race = _int_or_none(race_of_instance(instance))
                except Exception:                       # noqa: BLE001 - 查表失败不致命
                    race = None
            slots.append({"slot": slot, "instance_id": instance, "race_id": race})
        records.append({"id": _int_or_none(item.get("id")),
                        "level": _int_or_none(item.get("lv")),
                        "plan": _int_or_none(item.get("p")) or _int_or_none(message.get("plan")),
                        "ps": str(item.get("ps")),
                        "slots": slots,
                        "instances": [slot["instance_id"] for slot in slots],
                        "hs": _int_or_none(item.get("hs")) or _int_or_none(message.get("hs")),
                        "pcs": _int_or_none(item.get("pcs")) or _int_or_none(message.get("pcs")),
                        "tsd": item.get("tsd") if isinstance(item.get("tsd"), str) else None,
                        "addpi": _int_or_none(item.get("addpi")),
                        "current": bool(message.get("cfid") is not None
                                        and _int_or_none(message.get("cfid")) == _int_or_none(item.get("id")))})
    if not records:
        return None, "阵型数组里没有一条能读出 9 项 ps 的阵型，未采信"
    return records, None


def own_formation_code(record, roster_races, dictionary=None):
    """一条我方阵型记录 → (内部阵型码, 提示列表)。

    `roster_races` 是 `{实例号: raceId}`（背包），用来把 `ps` 的实例号换成皮肤 raceId；
    再按图鉴 `groupRaceId` 归到本体（官方导出写本体 + 皮肤 `f`）。**契约/召唤关系、
    元能技目标、生效通灵技都从阵型帧自己的字段读**（`pcs` / `tsd`），不从战报猜。
    """
    warnings = []
    base_of = _base_map(dictionary)

    def base_race(race):
        value = _int_or_none(race)
        if value is None:
            return None
        return base_of.get(value, value)

    entries = []
    for slot in record.get("slots") or []:
        instance = slot.get("instance_id")
        race = _int_or_none(slot.get("race_id")) or _int_or_none((roster_races or {}).get(instance))
        if race is None:
            warnings.append("%d 号格的实例 %s 在背包里查不到 raceId，该格留空" % (slot.get("slot"), instance))
            continue
        entries.append({"p": slot["slot"], "r": base_race(race), "instance_id": instance,
                        **({"f": race} if base_race(race) != race else {})})
    if not entries:
        return None, warnings + ["阵型帧里没有任何能在背包里对上种族的格子"]
    formation = {"ps": [dict((key, value) for key, value in entry.items() if key != "instance_id")
                        for entry in entries]}
    combo = {}
    if _int_or_none(record.get("hs")):
        combo["h"] = {"i": _int_or_none(record.get("hs"))}
    if _int_or_none(record.get("pcs")):
        combo["p"] = {"i": _int_or_none(record.get("pcs"))}
    if combo:
        formation["sc"] = combo
    formation["a"] = _int_or_none(record.get("addpi")) or 0
    if _int_or_none(record.get("id")) is not None:
        formation["i"] = _int_or_none(record.get("id"))
    try:
        return encode(formation), warnings
    except FormationCodeError as exc:
        return None, warnings + ["阵型帧无法编码成阵型码：%s" % exc]
