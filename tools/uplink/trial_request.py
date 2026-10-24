# -*- coding: utf-8 -*-
"""T5：精灵试用开战请求 `126_1` 的参数构造 / 反向解析。

字段表来源（按字节码复核，见 `tmp/re-uplink/findings-trial.md` 与本报告 T5 节）：
    params = { ta: <左阵>, tb: <右阵> }
    每侧（PUTSide.toFightObject + FormationBase.toServerObj）：
        id（阵型模板 id，默认 17）、lv（客户端写死 10）、ps、hs、pcs、tsd、addpi、
        bfs（队伍 buff id 数组，最多 4 个）、sq（9 段 faceId）、cs（每只精灵的对象数组）
    普通精灵（PUTPetCommon.toFightObject）：
        id（试用精灵表序号 1..3387）、ri（raceId；选皮肤时就是皮肤号）、
        es（养成方案：1 至尊 / 2 完美 / 3 超完美）、csg（星神 "+" 串用 "#" 连接）、
        as（星轮 "defineId:1:是否闪耀" 用 "|" 连接，仅 pro_astrolabe.effective 时出现）、
        smi（召唤者 id）、sci（被自己召唤的 id）、cci（自己携带的 id）
    白板精英（PUTPetElite.toFightObject）：
        id=10001、ri=166645、ep="生命+V#超物攻+V#超魔攻+V#超物防+V#超魔防+V"

本文件只做**纯函数**，不联网、不发包；白板数值区间/步长照 PUTStableConfig.ELITE_BUFF。
"""
try:
    from . import codec as _codec
except ImportError:                     # 直接当脚本跑时
    import codec as _codec

# ------------------------------ 官方常量 ------------------------------

CMD_TRIAL_FIGHT = "126_1"

FORMATION_ID = 17               # PUTStableConfig.FORMATIONS_ID
FORMATION_LV = 10               # FormationBase.toServerObj 里写死
SIDES = 2

PET_COMMON_MAX_ID = 3387        # PUTContentsUpdate.PET_COMMON 规模
PET_ELITE_ID = 10001            # PUTContentsUpdate.PET_ELITE
PET_ELITE_RACE_ID = 166645      # 白板精英 raceId

ELITE_BUFF = (                  # PUTStableConfig.ELITE_BUFF（顺序即 ep 段顺序）
    ("生命", 10000000, 1000000000, 10000000),
    ("超物攻", 100000, 3000000, 50000),
    ("超魔攻", 100000, 3000000, 50000),
    ("超物防", 100000, 3000000, 50000),
    ("超魔防", 100000, 3000000, 50000),
)
ELITE_UNITS = [u for _t, _lo, _hi, u in ELITE_BUFF]

TEAM_BUFF_CAPACITY = 4          # PUTStableConfig.TEAM_BUFF_CAPACITY
TEAM_BUFF_IDS = tuple(range(1, 25))   # TEAM_BUFF 24 项（本仓库离线拿不到完整表，按 id 1..24 校验）

POS_EMPTY = 0                   # FormationPos.ENABLE_POS.pos
POS_DISABLE = 255               # FormationPos.DISABLE_POS.pos
SQ_EMPTY = -1                   # 真实抓包里 sq 的空位/禁用位是 -1（见报告 T5 节）

ESP = (1, 2, 3)                 # PUTStableConfig.BASE_SET：至尊/完美/超完美

COMMON_PET_KEYS = ("id", "ri", "es", "csg", "as", "smi", "sci", "cci")
ELITE_PET_KEYS = ("id", "ri", "ep")


class TrialRequestError(ValueError):
    """`126_1` 参数不合法（中文原因）。"""


# ------------------------------ 校验 ------------------------------

def _as_int(value, what):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TrialRequestError("%s 必须是整数，实际是 %r" % (what, type(value).__name__))
    return value


def _check_elite_buff(index, value):
    title, lo, hi, unit = ELITE_BUFF[index]
    value = _as_int(value, "白板「%s」" % title)
    if value < lo or value > hi:
        raise TrialRequestError("白板「%s」必须在 %d～%d 之间，实际 %d"
                                % (title, lo, hi, value))
    if value % unit:
        raise TrialRequestError("白板「%s」必须是 %d 的整数倍，实际 %d"
                                % (title, unit, value))
    return value


def _validate_pet(pet, side_name, seat):
    if not isinstance(pet, dict):
        raise TrialRequestError("%s 第 %d 格的精灵必须是 dict" % (side_name, seat))
    pid = _as_int(pet.get("id"), "%s 第 %d 格精灵的 id" % (side_name, seat))
    if pid == PET_ELITE_ID:
        ri = _as_int(pet.get("ri", PET_ELITE_RACE_ID),
                     "%s 第 %d 格白板 ri" % (side_name, seat))
        if ri != PET_ELITE_RACE_ID:
            raise TrialRequestError("白板精英的 ri 必须是 %d，实际 %d"
                                    % (PET_ELITE_RACE_ID, ri))
        ep = pet.get("ep")
        if not isinstance(ep, (list, tuple)) or len(ep) != len(ELITE_BUFF):
            raise TrialRequestError("白板精英的 ep 必须是 %d 个数的数组" % len(ELITE_BUFF))
        for i, value in enumerate(ep):
            _check_elite_buff(i, value)
        return
    if not (1 <= pid <= PET_COMMON_MAX_ID):
        raise TrialRequestError("%s 第 %d 格精灵的 id 必须在 1～%d 之间，实际 %d"
                                % (side_name, seat, PET_COMMON_MAX_ID, pid))
    ri = _as_int(pet.get("ri"), "%s 第 %d 格精灵的 ri" % (side_name, seat))
    if ri <= 0:
        raise TrialRequestError("%s 第 %d 格精灵的 ri 必须为正整数，实际 %d"
                                % (side_name, seat, ri))
    es = _as_int(pet.get("es", 2), "%s 第 %d 格精灵的 es" % (side_name, seat))
    if es not in ESP:
        raise TrialRequestError("%s 第 %d 格精灵的养成档 es 必须是 %s，实际 %d"
                                % (side_name, seat, "/".join(str(x) for x in ESP), es))
    for key in ("csg", "as"):
        value = pet.get(key)
        if value is not None and not isinstance(value, (str, int)):
            raise TrialRequestError("%s 第 %d 格精灵的 %s 必须是字符串或 null"
                                    % (side_name, seat, key))
    for key in ("smi", "sci", "cci"):
        if key in pet and pet[key] is not None:
            _as_int(pet[key], "%s 第 %d 格精灵的 %s" % (side_name, seat, key))


def _validate_side(side, side_name):
    if not isinstance(side, dict):
        raise TrialRequestError("%s 阵容必须是 dict" % side_name)
    grid = side.get("grid")
    if grid is None:
        raise TrialRequestError("%s 阵容缺少 grid（9 格）" % side_name)
    if len(grid) != 9:
        raise TrialRequestError("%s 阵容的 grid 必须是 9 格，实际 %d 格"
                                % (side_name, len(grid)))
    filled = 0
    elite = 0
    for seat, cell in enumerate(grid):
        if cell is None:
            continue
        if isinstance(cell, dict) and cell.get("disabled"):
            continue
        _validate_pet(cell, side_name, seat)
        filled += 1
        if _as_int(cell.get("id"), "精灵 id") == PET_ELITE_ID:
            elite += 1
        for carry in cell.get("carries") or []:
            _validate_pet(carry, side_name, seat)
            if _as_int(carry.get("id"), "精灵 id") == PET_ELITE_ID:
                elite += 1
    if elite > 1:
        raise TrialRequestError("%s 每侧最多 1 只白板精英（PET_ELITE 只有 id=10001 一条）"
                                % side_name)
    if filled == 0:
        raise TrialRequestError("%s 阵容不能为空（客户端 fightAccess 要求两侧阵型都非空）"
                                % side_name)
    bfs = side.get("bfs") or []
    if len(bfs) > TEAM_BUFF_CAPACITY:
        raise TrialRequestError("%s 队伍 buff 最多 %d 个，实际 %d"
                                % (side_name, TEAM_BUFF_CAPACITY, len(bfs)))
    for bid in bfs:
        _as_int(bid, "%s 队伍 buff id" % side_name)
        if bid not in TEAM_BUFF_IDS:
            raise TrialRequestError("%s 队伍 buff id 不在 1～24 内：%d" % (side_name, bid))
    for key in ("hs", "pcs", "addpi", "id", "lv"):
        if key in side:
            _as_int(side[key], "%s 的 %s" % (side_name, key))
    if not isinstance(side.get("tsd", ""), str):
        raise TrialRequestError("%s 的 tsd 必须是字符串" % side_name)


# ------------------------------ 构造 ------------------------------

def _face_id(pet):
    face = pet.get("face", pet.get("ri"))
    return _as_int(face, "精灵 faceId")


def _pet_fight_object(pet):
    """`toFightObject()` 的字段与顺序。"""
    pid = _as_int(pet.get("id"), "精灵 id")
    if pid == PET_ELITE_ID:
        obj = {"id": PET_ELITE_ID,
               "ri": _as_int(pet.get("ri", PET_ELITE_RACE_ID), "白板 ri")}
        ep = pet["ep"]
        obj["ep"] = "#".join("%s+%d" % (ELITE_BUFF[i][0], _check_elite_buff(i, ep[i]))
                             for i in range(len(ELITE_BUFF)))
        return obj
    obj = {"id": pid, "ri": _as_int(pet.get("ri"), "精灵 ri"),
           "es": _as_int(pet.get("es", 2), "精灵 es")}
    obj["csg"] = pet.get("csg")
    if "as" in pet or pet.get("as") is not None:
        obj["as"] = pet.get("as")
    for key in ("smi", "sci", "cci"):
        if pet.get(key) is not None:
            obj[key] = _as_int(pet[key], "精灵 %s" % key)
    return obj


def _build_side(side, side_name):
    _validate_side(side, side_name)
    grid = side["grid"]
    ps_parts = []
    sq_parts = []
    pets = []
    for cell in grid:
        if cell is None:
            ps_parts.append(str(POS_EMPTY))
            sq_parts.append(str(SQ_EMPTY))
            continue
        if isinstance(cell, dict) and cell.get("disabled"):
            ps_parts.append(str(POS_DISABLE))
            sq_parts.append(str(SQ_EMPTY))
            continue
        ps_parts.append(str(_as_int(cell.get("id"), "精灵 id")))
        sq_parts.append(str(_face_id(cell)))
        pets.append(_pet_fight_object(cell))
        for carry in cell.get("carries") or []:
            pets.append(_pet_fight_object(carry))
    obj = {
        "id": _as_int(side.get("id", FORMATION_ID), "阵型模板 id"),
        "lv": _as_int(side.get("lv", FORMATION_LV), "阵型等级"),
        "ps": "#".join(ps_parts),
        "hs": _as_int(side.get("hs", 0), "英雄技"),
        "pcs": _as_int(side.get("pcs", 0), "通灵技"),
        "tsd": side.get("tsd") or "",
        "addpi": _as_int(side.get("addpi", 0), "阵型加成 id"),
        "bfs": [_as_int(b, "队伍 buff id") for b in (side.get("bfs") or [])],
        "sq": "#".join(sq_parts),
        "cs": pets,
    }
    return obj


# `126_1` 参数对象（外层那个只有 ta/tb 的对象）的**顶层成员顺序**：
# 真实抓包的两条样本都是 (:ext_seq;, tb, ta) —— 即 tb 在 ta 前面，且 ":ext_seq;" 在最前。
# 注意这个顺序来自 AVM2 动态对象的属性枚举（哈希）顺序，不是客户端代码的写入顺序，
# 换版本可能变；服务端是否在意未验证（见报告「成员顺序」一节）。
PARAMS_ORDER = (":ext_seq;", "tb", "ta")


def _ordered_top_keys(order):
    """把调用方给的顶层 order 规范成 build_126_1 能用的 ta/tb 两键顺序。"""
    if order is None:
        order = PARAMS_ORDER
    keys = [k for k in order if k != ":ext_seq;"]
    if len(keys) != 2 or set(keys) != {"ta", "tb"}:
        raise TrialRequestError(
            "126_1 顶层 order 必须正好包含 ta 与 tb（可选带 \":ext_seq;\"），实际是 %r"
            % (list(order),))
    return keys


def build_126_1(left, right, order=None):
    """按官方字段表构造 `126_1` 的参数对象，返回 {'ta': 左阵, 'tb': 右阵}。

    `order`：**顶层**（这个对象只有 ta/tb 两个成员）的成员顺序；默认
    `PARAMS_ORDER = (":ext_seq;", "tb", "ta")`，与真实抓包一致（tb 在 ta 前）。
    `":ext_seq;"` 不在本函数产出里——它由 `codec.build_xt_request` 注入，所以这里
    只按 order 里 ta/tb 的相对顺序写；order 里带不带 `":ext_seq;"` 都可以。

    注意：两侧对象内部（`id, lv, ps, hs, pcs, tsd, addpi, bfs, sq, cs`）和每只精灵
    （`id, ri, es, csg, as, smi/sci/cci`）用的是**官方写入顺序**，与真实抓包里的哈希顺序
    不同；`cs` 每项内部顺序在同一真实请求里也不固定（`{id, ri, csg, as, es}` 与
    `{ri, csg, id, es, as}` 都出现过）——本函数不试图复刻那种顺序（见报告「成员顺序」）。

    输入见模块文档；不合法抛 `TrialRequestError`（中文原因）。
    """
    keys = _ordered_top_keys(order)
    sides = {"ta": _build_side(left, "左阵"), "tb": _build_side(right, "右阵")}
    return dict((key, sides[key]) for key in keys)


# ------------------------------ 反向解析 ------------------------------

def _parse_elite_ep(ep):
    if not isinstance(ep, str):
        raise TrialRequestError("白板 ep 必须是字符串")
    parts = ep.split("#")
    if len(parts) != len(ELITE_BUFF):
        raise TrialRequestError("白板 ep 应该有 %d 段，实际 %d 段"
                                % (len(ELITE_BUFF), len(parts)))
    values = []
    for i, part in enumerate(parts):
        title = ELITE_BUFF[i][0]
        prefix = title + "+"
        if not part.startswith(prefix):
            raise TrialRequestError("白板 ep 第 %d 段应以「%s」开头，实际 %r"
                                    % (i + 1, prefix, part))
        values.append(_check_elite_buff(i, int(part[len(prefix):])))
    return values


def _parse_pet(obj):
    """把 cs 里的一只精灵还原成输入格式。"""
    if not isinstance(obj, dict):
        raise TrialRequestError("cs 的元素必须是对象")
    pid = _as_int(obj.get("id"), "cs 里的 id")
    if pid == PET_ELITE_ID:
        return {"id": PET_ELITE_ID,
                "ri": _as_int(obj.get("ri", PET_ELITE_RACE_ID), "白板 ri"),
                "ep": _parse_elite_ep(obj.get("ep"))}
    out = {"id": pid,
           "ri": _as_int(obj.get("ri"), "精灵 ri"),
           "es": _as_int(obj.get("es", 2), "精灵 es")}
    if "csg" in obj:
        out["csg"] = obj["csg"]
    if "as" in obj:
        out["as"] = obj["as"]
    for key in ("smi", "sci", "cci"):
        if key in obj:
            out[key] = _as_int(obj[key], "精灵 %s" % key)
    return out


def _parse_side(obj, side_name):
    if not isinstance(obj, dict):
        raise TrialRequestError("%s 必须是对象" % side_name)
    for key in ("id", "lv", "ps", "hs", "pcs", "tsd", "addpi", "bfs", "sq", "cs"):
        if key not in obj:
            raise TrialRequestError("%s 缺少字段 %s" % (side_name, key))
    ps_parts = obj["ps"].split("#")
    sq_parts = obj["sq"].split("#")
    if len(ps_parts) != 9:
        raise TrialRequestError("%s 的 ps 应该有 9 段，实际 %d 段" % (side_name, len(ps_parts)))
    if len(sq_parts) != 9:
        raise TrialRequestError("%s 的 sq 应该有 9 段，实际 %d 段" % (side_name, len(sq_parts)))
    cs = [_parse_pet(o) for o in obj["cs"]]
    by_id = {}
    for pet in cs:
        by_id.setdefault(pet["id"], []).append(pet)
    grid = []
    used = set()
    for seat, part in enumerate(ps_parts):
        value = int(part)
        face = int(sq_parts[seat])
        if value == POS_EMPTY:
            grid.append(None)
            continue
        if value == POS_DISABLE:
            grid.append({"disabled": True})
            continue
        # 取 cs 里第一个还没用掉的同 id 精灵
        pet = None
        for candidate in by_id.get(value, []):
            if id(candidate) not in used:
                pet = candidate
                used.add(id(candidate))
                break
        if pet is None:
            raise TrialRequestError("%s 第 %d 格的 ps=%d 在 cs 里找不到对应精灵"
                                    % (side_name, seat, value))
        pet = dict(pet)
        if face != SQ_EMPTY and face != pet.get("ri"):
            pet["face"] = face
        grid.append(pet)
    # 剩下的 cs 元素按出现顺序挂到「携带」上：找 cci 指认它的主人
    leftovers = [p for p in cs if id(p) not in used]
    for pet in leftovers:
        owner = None
        for candidate in grid:
            if candidate is None or candidate.get("disabled"):
                continue
            if candidate.get("cci") == pet["id"]:
                owner = candidate
                break
        if owner is None:
            raise TrialRequestError("%s 的 cs 里有多余精灵（id=%d）没有格子也没有 cci 指认"
                                   % (side_name, pet["id"]))
        owner.setdefault("carries", []).append(pet)
    return {
        "id": _as_int(obj["id"], "阵型模板 id"),
        "lv": _as_int(obj["lv"], "阵型等级"),
        "hs": _as_int(obj["hs"], "英雄技"),
        "pcs": _as_int(obj["pcs"], "通灵技"),
        "tsd": obj["tsd"] or "",
        "addpi": _as_int(obj["addpi"], "阵型加成"),
        "bfs": [_as_int(b, "队伍 buff id") for b in obj["bfs"]],
        "grid": grid,
    }


def parse_126_1(params):
    """把 `126_1` 的参数对象反向解析成 {'ta':…, 'tb':…}（与 `build_126_1` 输入同构）。"""
    if not isinstance(params, dict):
        raise TrialRequestError("126_1 参数必须是对象")
    if "ta" not in params or "tb" not in params:
        raise TrialRequestError("126_1 参数必须有 ta 与 tb 两个成员")
    return {"ta": _parse_side(params["ta"], "左阵"), "tb": _parse_side(params["tb"], "右阵")}


def build_request(left, right, seq, room_id=-1, order=None):
    """构造完整的 XtReq payload（交给 `codec.encode_frame` 就能组帧）。

    `order` 与 `build_126_1` / `codec.build_xt_request` 共用同一份顶层成员顺序，
    默认 `PARAMS_ORDER = (":ext_seq;", "tb", "ta")`（与真实抓包一致）。
    """
    params = build_126_1(left, right, order=order)
    top_order = list(order) if order is not None else list(PARAMS_ORDER)
    return _codec.build_xt_request(126, CMD_TRIAL_FIGHT, params, seq,
                                   room_id=room_id, order=top_order)
