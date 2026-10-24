# -*- coding: utf-8 -*-
"""T5/里程碑 2：精灵试用开战请求 `126_1` 的构造 / 反向解析 / 整帧重建（只离线）。

字段表来源（按字节码复核，见 `tmp/re-uplink/findings-trial.md` 与报告 T5 节）：
    params = { ta: <左阵>, tb: <右阵> }          （顶层顺序由 `member_order.OrderSpec` 决定）
    每侧（`PUTSide.toFightObject` + `FormationBase.toServerObj`）：
        id（阵型模板 id，默认 17）、lv（客户端写死 10）、ps、hs、pcs、tsd、addpi、
        bfs（队伍 buff id 数组，最多 4 个）、sq（9 段 faceId；空位/禁用位 = -1）、
        cs（每只精灵的对象数组；携带精灵紧跟主人之后）
    普通精灵（`PUTPetCommon.toFightObject`）：
        id（试用精灵表序号 1..3387）、ri（raceId；选皮肤时就是皮肤号）、
        es（养成方案：1 至尊 / 2 完美 / 3 超完美）、csg（星神 "#" 串）、
        as（星轮 "defineId:1:是否闪耀" 用 "|" 连接，仅 pro_astrolabe.effective 时出现）、
        smi（召唤者 id）、sci（被自己召唤的 id）、cci（自己携带的 id）
    白板精英（`PUTPetElite.toFightObject`）：
        id=10001、ri=166645、ep="生命+V#超物攻+V#超魔攻+V#超物防+V#超魔防+V"

## 两种「阵容描述」输入

1. **格子形式**（上一轮就有，便于布阵器直接给）：`{"grid": [9 格], …}`，
   每格是精灵 dict（可带 `carries`）或 `None` 或 `{"disabled": True}`；
2. **协议字段形式**（本里程碑新增，便于从真实帧反解后原样重建）：
   `{"ps": "3375#0#…", "hs": …, "pcs": …, "tsd": …, "addpi": …, "bfs": […],
     "sq": "7532#-1#…", "cs": [精灵 dict, …]}`。
   `sq` 可省略（按 `ps`/`cs` 自动推：有精灵的格子取 face/ri，其余 -1）。

`build_126_1` 只产出参数对象；`build_params_plain` 产出**加密前**的 AMF3 明文；
`build_frame` / `build_request(..., packet_num=…)` 产出**整帧**（长度头 + packetNum + 扰码）。

## 成员顺序（本次里程碑的结论）

AMF3 动态对象的成员顺序**不能**离线从键集合/内容算出（同会话稳定、跨会话会变，
详见 `member_order.py` 与报告「成员顺序」一节）。所以：

* `order=None`：用本工具的默认顺序（顶层 `:ext_seq;, tb, ta`；内部按官方写入顺序），
  只保证语义正确，**不保证字节与客户端一致**；
* `order=[…]`：只指定顶层顺序（上一轮口径，保留兼容）；
* `order=OrderSpec`（由 `member_order.order_from_real(样板帧)` 得到）：按样板帧的
  「键集合 → 顺序」写出，可逐字节一致；样板没覆盖到的键集合会报
  `member_order.MemberOrderUnavailable`，不会静默退回默认顺序。

本文件只做纯函数，不联网、不发包；白板数值区间/步长照 `PUTStableConfig.ELITE_BUFF`。
"""
try:
    from . import codec as _codec
    from . import member_order as _order
except ImportError:                     # 直接当脚本跑时
    import codec as _codec
    import member_order as _order

# ------------------------------ 官方常量 ------------------------------

CMD_TRIAL_FIGHT = "126_1"
MSG_ID_TRIAL_FIGHT = 126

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

# 一「侧」对象的官方写入顺序（`FormationBase.toServerObj` → `PUTSide.toFightObject`，
# 已用 `abc_dump.py` 复核；注意**真实抓包的序列化顺序不是它**，见 member_order.py）。
SIDE_WRITE_ORDER = ("id", "lv", "ps", "hs", "pcs", "tsd", "addpi", "bfs", "sq", "cs")

# `126_1` 参数对象（外层那个只有 ta/tb 的对象）的**默认**顶层成员顺序：
# 真实抓包的两条样本都是 (:ext_seq;, tb, ta)。它来自 AVM2 动态属性枚举（哈希）顺序，
# 不是客户端代码的写入顺序（代码里先写 ta 再写 tb），换会话可能变
# （见报告「成员顺序」一节）；要做逐字节重建请传 `order=order_from_real(样板帧)`。
PARAMS_ORDER = (":ext_seq;", "tb", "ta")


class TrialRequestError(ValueError):
    """`126_1` 参数不合法（中文原因）。"""


# ------------------------------ 基础校验 ------------------------------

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


def _parse_elite_ep(ep):
    """`"生命+V#超物攻+V#…"` → 5 个整数（顺序与 `ELITE_BUFF` 一致）。"""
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
        try:
            value = int(part[len(prefix):], 10)
        except ValueError:
            raise TrialRequestError("白板 ep 第 %d 段不是整数：%r"
                                    % (i + 1, part[len(prefix):]))
        values.append(_check_elite_buff(i, value))
    return values


def _elite_values(pet):
    """把白板 ep（整数列表或协议字符串）规范成 5 个整数。"""
    ep = pet.get("ep")
    if isinstance(ep, str):
        return _parse_elite_ep(ep)
    if not isinstance(ep, (list, tuple)) or len(ep) != len(ELITE_BUFF):
        raise TrialRequestError("白板精英的 ep 必须是 %d 个数的数组或协议字符串"
                                % len(ELITE_BUFF))
    return [_check_elite_buff(i, ep[i]) for i in range(len(ELITE_BUFF))]


def _validate_pet(pet, side_name, seat):
    if not isinstance(pet, dict):
        raise TrialRequestError("%s 第 %s 格的精灵必须是 dict" % (side_name, seat))
    pid = _as_int(pet.get("id"), "%s 第 %s 格精灵的 id" % (side_name, seat))
    if pid == PET_ELITE_ID:
        ri = _as_int(pet.get("ri", PET_ELITE_RACE_ID),
                     "%s 第 %s 格白板 ri" % (side_name, seat))
        if ri != PET_ELITE_RACE_ID:
            raise TrialRequestError("白板精英的 ri 必须是 %d，实际 %d"
                                    % (PET_ELITE_RACE_ID, ri))
        _elite_values(pet)
        return
    if not (1 <= pid <= PET_COMMON_MAX_ID):
        raise TrialRequestError("%s 第 %s 格精灵的 id 必须在 1～%d 之间，实际 %d"
                                % (side_name, seat, PET_COMMON_MAX_ID, pid))
    ri = _as_int(pet.get("ri"), "%s 第 %s 格精灵的 ri" % (side_name, seat))
    if ri <= 0:
        raise TrialRequestError("%s 第 %s 格精灵的 ri 必须为正整数，实际 %d"
                                % (side_name, seat, ri))
    es = _as_int(pet.get("es", 2), "%s 第 %s 格精灵的 es" % (side_name, seat))
    if es not in ESP:
        raise TrialRequestError("%s 第 %s 格精灵的养成档 es 必须是 %s，实际 %d"
                                % (side_name, seat, "/".join(str(x) for x in ESP), es))
    for key in ("csg", "as"):
        value = pet.get(key)
        if value is not None and not isinstance(value, (str, int)):
            raise TrialRequestError("%s 第 %s 格精灵的 %s 必须是字符串或 null"
                                    % (side_name, seat, key))
    for key in ("smi", "sci", "cci"):
        if key in pet and pet[key] is not None:
            _as_int(pet[key], "%s 第 %s 格精灵的 %s" % (side_name, seat, key))


def _validate_common(side, side_name):
    """双方共用的字段校验（bfs / hs / pcs / addpi / id / lv / tsd）。"""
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


def _validate_grid_side(side, side_name):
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
    _validate_common(side, side_name)


def _check_nine_segments(text, what, side_name):
    parts = text.split("#")
    if len(parts) != 9:
        raise TrialRequestError("%s 的 %s 应该有 9 段，实际 %d 段"
                                % (side_name, what, len(parts)))
    return parts


def _validate_field_side(side, side_name):
    """协议字段形式的校验（ps / sq / cs）。"""
    if not isinstance(side, dict):
        raise TrialRequestError("%s 阵容必须是 dict" % side_name)
    ps = side.get("ps")
    if not isinstance(ps, str):
        raise TrialRequestError("%s 阵容缺少 ps（9 段 \"#\" 串）" % side_name)
    ps_parts = _check_nine_segments(ps, "ps", side_name)
    for part in ps_parts:
        try:
            int(part)
        except ValueError:
            raise TrialRequestError("%s 的 ps 段不是整数：%r" % (side_name, part))
    sq = side.get("sq")
    if sq is not None:
        if not isinstance(sq, str):
            raise TrialRequestError("%s 的 sq 必须是 9 段 \"#\" 串" % side_name)
        for part in _check_nine_segments(sq, "sq", side_name):
            try:
                int(part)
            except ValueError:
                raise TrialRequestError("%s 的 sq 段不是整数：%r" % (side_name, part))
    cs = side.get("cs")
    if not isinstance(cs, (list, tuple)):
        raise TrialRequestError("%s 阵容缺少 cs（精灵数组）" % side_name)
    elite = 0
    for i, pet in enumerate(cs):
        _validate_pet(pet, side_name, "cs[%d]" % i)
        if _as_int(pet.get("id"), "精灵 id") == PET_ELITE_ID:
            elite += 1
    if elite > 1:
        raise TrialRequestError("%s 每侧最多 1 只白板精英（PET_ELITE 只有 id=10001 一条）"
                                % side_name)
    _validate_common(side, side_name)
    # ps 里的每只精灵都要在 cs 里找到对应项；多出来的 cs 项只能是「被携带」的精灵
    # （携带精灵不占格子，所以没有 ps 段，由主人的 cci 指认）。
    wanted = {}
    for part in ps_parts:
        value = int(part)
        if value > 0 and value != POS_DISABLE:
            wanted[value] = wanted.get(value, 0) + 1
    have = {}
    for pet in cs:
        pid = _as_int(pet.get("id"), "精灵 id")
        have[pid] = have.get(pid, 0) + 1
    remaining = dict(have)
    for pid, count in wanted.items():
        if remaining.get(pid, 0) < count:
            raise TrialRequestError(
                "%s 的 ps 里 %d 出现 %d 次，但 cs 里只有 %d 只"
                % (side_name, pid, count, remaining.get(pid, 0)))
        remaining[pid] -= count
    cci_targets = {}
    for pet in cs:
        if pet.get("cci") is not None:
            cci = _as_int(pet["cci"], "精灵 cci")
            cci_targets[cci] = cci_targets.get(cci, 0) + 1
    for pid, count in remaining.items():
        for _ in range(count):
            if cci_targets.get(pid, 0) <= 0:
                raise TrialRequestError(
                    "%s 的 cs 里多出一只 id=%d 的精灵：既没有 ps 段，也没有任何精灵用 cci 指认它"
                    % (side_name, pid))
            cci_targets[pid] -= 1


# ------------------------------ 构造 ------------------------------

def _face_id(pet):
    face = pet.get("face", pet.get("ri"))
    return _as_int(face, "精灵 faceId")


def _pet_fight_object(pet):
    """`toFightObject()` 的字段与**官方写入顺序**（真实序列化顺序另由 OrderSpec 决定）。"""
    pid = _as_int(pet.get("id"), "精灵 id")
    if pid == PET_ELITE_ID:
        values = _elite_values(pet)
        obj = {"id": PET_ELITE_ID,
               "ri": _as_int(pet.get("ri", PET_ELITE_RACE_ID), "白板 ri"),
               "ep": "#".join("%s+%d" % (ELITE_BUFF[i][0], values[i])
                              for i in range(len(ELITE_BUFF)))}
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


def _derive_sq(ps_parts, cs, side_name):
    """没给 sq 时按 ps / cs 推：有精灵的格子取 face（缺省 ri），空格与禁用位写 -1。"""
    by_id = {}
    for pet in cs:
        by_id.setdefault(_as_int(pet.get("id"), "精灵 id"), []).append(pet)
    used = {}
    out = []
    for part in ps_parts:
        value = int(part)
        if value == POS_EMPTY or value == POS_DISABLE:
            out.append(str(SQ_EMPTY))
            continue
        bucket = by_id.get(value)
        idx = used.get(value, 0)
        if not bucket or idx >= len(bucket):
            raise TrialRequestError(
                "%s 的 ps=%d 在 cs 里找不到对应精灵，无法推导 sq" % (side_name, value))
        used[value] = idx + 1
        out.append(str(_face_id(bucket[idx])))
    return "#".join(out)


def _fields_from_grid(side, side_name):
    """格子形式 → 协议字段（顺序：格子序号；携带精灵紧跟主人）。"""
    _validate_grid_side(side, side_name)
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
    return {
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


def _fields_from_protocol(side, side_name):
    """协议字段形式 → 内部字段（原样保留 ps/sq 字符串与 cs 顺序）。"""
    _validate_field_side(side, side_name)
    ps = side["ps"]
    ps_parts = ps.split("#")
    pets = [_pet_fight_object(pet) for pet in side["cs"]]
    sq = side.get("sq")
    if sq is None:
        sq = _derive_sq(ps_parts, side["cs"], side_name)
    return {
        "id": _as_int(side.get("id", FORMATION_ID), "阵型模板 id"),
        "lv": _as_int(side.get("lv", FORMATION_LV), "阵型等级"),
        "ps": ps,
        "hs": _as_int(side.get("hs", 0), "英雄技"),
        "pcs": _as_int(side.get("pcs", 0), "通灵技"),
        "tsd": side.get("tsd") or "",
        "addpi": _as_int(side.get("addpi", 0), "阵型加成 id"),
        "bfs": [_as_int(b, "队伍 buff id") for b in (side.get("bfs") or [])],
        "sq": sq,
        "cs": pets,
    }


def side_fields(side, side_name):
    """把一「侧」阵容（格子形式或协议字段形式）规范成协议字段 dict（官方写入顺序）。"""
    if not isinstance(side, dict):
        raise TrialRequestError("%s 阵容必须是 dict" % side_name)
    if "grid" in side:
        fields = _fields_from_grid(side, side_name)
    else:
        fields = _fields_from_protocol(side, side_name)
    return dict((key, fields[key]) for key in SIDE_WRITE_ORDER)


def _split_lineup(left, right):
    """兼容两种调用：`build_126_1(lineup)` 与 `build_126_1(left, right)`。"""
    if right is None:
        if not isinstance(left, dict) or "ta" not in left or "tb" not in left:
            raise TrialRequestError(
                "阵容描述必须是含 ta/tb 两项的 dict（或分别传左右两阵）")
        sides = {"ta": left["ta"], "tb": left["tb"]}
    else:
        sides = {"ta": left, "tb": right}
    return sides


def _ordered_top_keys(order):
    """把调用方给的顶层 order 规范成 ta/tb 两键的相对顺序（上一轮口径）。"""
    if order is None:
        order = PARAMS_ORDER
    keys = [k for k in order if k != _order.EXT_SEQ]
    if len(keys) != 2 or set(keys) != {"ta", "tb"}:
        raise TrialRequestError(
            "126_1 顶层 order 必须正好包含 ta 与 tb（可选带 \":ext_seq;\"），实际是 %r"
            % (list(order),))
    return keys


def _top_order_of(order):
    """把 order 参数统一成「交给 codec 的顶层成员顺序列表」；None 表示用 codec 默认。"""
    if isinstance(order, _order.OrderSpec):
        top = list(order.top_order())
        keys = [k for k in top if k != _order.EXT_SEQ]
        if len(keys) != 2 or set(keys) != {"ta", "tb"}:
            raise TrialRequestError(
                "样板帧的顶层成员顺序不是 ta/tb 两项：%r" % (top,))
        return top
    if order is None:
        return None
    _ordered_top_keys(order)             # 只做校验
    return list(order)


def build_126_1(left, right=None, order=None):
    """按官方字段表构造 `126_1` 的参数对象，返回 `{<顶层键>: <一侧>}`。

    参数：
      * `left`：阵容描述。给 `right` 时是左阵、`right` 是右阵；只给 `left` 时它必须是
        `{"ta": …, "tb": …}`。一「侧」可以是格子形式（`grid`）或协议字段形式（`ps`/`cs`…）。
      * `order`：
          - `None` → 默认顺序（顶层 `:ext_seq;, tb, ta`；内部按官方写入顺序），
            只保证语义正确，不保证与客户端字节一致；
          - 成员名列表 → 只指定**顶层**顺序（上一轮口径，兼容保留）；
          - `member_order.OrderSpec`（由 `order_from_real(样板帧)` 得到）→ 按样板帧的
            「键集合 → 顺序」写出；样板没覆盖到的键集合抛 `MemberOrderUnavailable`。
    不合法抛 `TrialRequestError`（中文原因）。
    """
    sides = _split_lineup(left, right)
    spec = order if isinstance(order, _order.OrderSpec) else None
    if spec is not None:
        top_keys = [k for k in spec.top_order() if k != _order.EXT_SEQ]
        if len(top_keys) != 2 or set(top_keys) != {"ta", "tb"}:
            raise TrialRequestError(
                "样板帧的顶层成员顺序不是 ta/tb 两项：%r" % (list(spec.top_order()),))
    else:
        top_keys = _ordered_top_keys(order)

    fields = {}
    for name in ("ta", "tb"):
        side = side_fields(sides[name], "左阵" if name == "ta" else "右阵")
        if spec is not None:
            side["cs"] = [_order.apply_order(pet, spec.order_of(pet.keys()),
                                             "cs[i]（%s）" % name)
                          for pet in side["cs"]]
            side = _order.apply_order(side, spec.order_of(side.keys()), "%s 侧对象" % name)
        fields[name] = side
    return dict((key, fields[key]) for key in top_keys)


def build_params_plain(left, right=None, seq=0, order=None):
    """构造**加密前**的 AMF3 参数明文（含注入的 `:ext_seq;`），返回字节。

    这是任务里说的「加密参数明文」：`codec.encode_frame(packetNum, payload)` 里
    `payload` 的加密对象就是它。`order` 语义同 `build_126_1`。
    """
    params = build_126_1(left, right, order=order)
    plain, _ordered = _codec.encode_params(
        params, _validate_seq(seq), order=_top_order_of(order))
    return plain


def _validate_seq(seq):
    if isinstance(seq, bool) or not isinstance(seq, int):
        raise TrialRequestError("ext_seq 必须是整数，实际是 %r" % (type(seq).__name__,))
    return seq


# ------------------------------ 会话状态与整帧 ------------------------------

class SessionState(object):
    """构造一帧 `126_1` 需要的**会话状态**（值本身由 `seq.py` 的恢复/推进函数给出）。

    * `packet_num`：`seq.PacketNumGenerator.next()` / `seq.predict_packet_nums()` 的结果；
    * `seq`：`seq.ExtSeqGenerator.next(msgId, userId)` / `seq.predict_ext_seq()` 的结果；
    * `room_id`：客户端的房间号（登录前/大厅为 -1，真实抓包里也有 17885 等房间号）。
    """

    __slots__ = ("packet_num", "seq", "room_id")

    def __init__(self, packet_num, seq, room_id=-1):
        if isinstance(packet_num, bool) or not isinstance(packet_num, int):
            raise TrialRequestError("packet_num 必须是整数")
        self.packet_num = packet_num
        self.seq = _validate_seq(seq)
        self.room_id = _as_int(room_id, "room_id")

    def as_dict(self):
        return {"packet_num": self.packet_num, "seq": self.seq,
                "room_id": self.room_id}

    def __repr__(self):
        return "<SessionState packet_num=%d seq=%d room_id=%d>" % (
            self.packet_num, self.seq, self.room_id)


def next_frame_state(packet_num_generator, ext_seq_generator, msg_id=MSG_ID_TRIAL_FIGHT,
                     user_id=0, room_id=-1):
    """推进 `seq.py` 的两个状态机，得到「下一帧」的会话状态。

    只是把两步调用包在一起，**不重写**任何递推规则：
    `packet_num_generator.next()`（`seq.PacketNumGenerator`，含 255 特判与 79 首帧）
    与 `ext_seq_generator.next(msg_id, user_id)`（`seq.ExtSeqGenerator`，PRNG 全局共享）。
    """
    return SessionState(packet_num_generator.next(),
                        ext_seq_generator.next(msg_id, user_id),
                        room_id=room_id)


def build_frame(lineup, state, order=None):
    """用阵容描述 + 会话状态构造**整帧**字节（长度头 + packetNum + 扰码）。

    `lineup`：`{"ta": …, "tb": …}`；`state`：`SessionState`；`order` 语义同 `build_126_1`。
    """
    if not isinstance(state, SessionState):
        raise TrialRequestError("state 必须是 SessionState")
    payload = build_request(lineup, seq=state.seq, room_id=state.room_id, order=order)
    return _codec.encode_frame(state.packet_num, payload)


# ------------------------------ 反向解析 ------------------------------

def _parse_pet_fields(obj):
    """把 `cs` 里的一只精灵还原成「协议字段形式」的输入（保持键是否存在）。"""
    if not isinstance(obj, dict):
        raise TrialRequestError("cs 的元素必须是对象")
    pid = _as_int(obj.get("id"), "cs 里的 id")
    if pid == PET_ELITE_ID:
        return {"id": PET_ELITE_ID,
                "ri": _as_int(obj.get("ri", PET_ELITE_RACE_ID), "白板 ri"),
                "ep": _parse_elite_ep(obj.get("ep"))}
    out = {"id": pid, "ri": _as_int(obj.get("ri"), "精灵 ri")}
    if "es" in obj:
        out["es"] = _as_int(obj["es"], "精灵 es")
    if "csg" in obj:
        out["csg"] = obj["csg"]
    if "as" in obj:
        out["as"] = obj["as"]
    for key in ("smi", "sci", "cci"):
        if key in obj:
            out[key] = _as_int(obj[key], "精灵 %s" % key)
    return out


def parse_126_1_fields(params):
    """把 `126_1` 参数对象反向解析成**协议字段形式**的阵容描述（原样保留 ps/sq/cs 顺序）。"""
    if not isinstance(params, dict):
        raise TrialRequestError("126_1 参数必须是对象")
    if "ta" not in params or "tb" not in params:
        raise TrialRequestError("126_1 参数必须有 ta 与 tb 两个成员")
    out = {}
    for name, side_name in (("ta", "左阵"), ("tb", "右阵")):
        obj = params[name]
        if not isinstance(obj, dict):
            raise TrialRequestError("%s 必须是对象" % side_name)
        for key in SIDE_WRITE_ORDER:
            if key not in obj:
                raise TrialRequestError("%s 缺少字段 %s" % (side_name, key))
        ps = obj["ps"]
        sq = obj["sq"]
        if not isinstance(ps, str) or len(ps.split("#")) != 9:
            raise TrialRequestError("%s 的 ps 应该是 9 段字符串" % side_name)
        if not isinstance(sq, str) or len(sq.split("#")) != 9:
            raise TrialRequestError("%s 的 sq 应该是 9 段字符串" % side_name)
        cs = obj["cs"]
        if not isinstance(cs, list):
            raise TrialRequestError("%s 的 cs 必须是数组" % side_name)
        out[name] = {
            "id": _as_int(obj["id"], "阵型模板 id"),
            "lv": _as_int(obj["lv"], "阵型等级"),
            "ps": ps,
            "hs": _as_int(obj["hs"], "英雄技"),
            "pcs": _as_int(obj["pcs"], "通灵技"),
            "tsd": obj["tsd"] or "",
            "addpi": _as_int(obj["addpi"], "阵型加成"),
            "bfs": [_as_int(b, "队伍 buff id") for b in obj["bfs"]],
            "sq": sq,
            "cs": [_parse_pet_fields(pet) for pet in cs],
        }
    return out


def _parse_pet(obj):
    """把 cs 里的一只精灵还原成**格子形式**的输入（上一轮口径，保留兼容）。"""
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
    for key in SIDE_WRITE_ORDER:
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
    """把 `126_1` 的参数对象反向解析成格子形式的 {'ta':…, 'tb':…}（上一轮口径）。"""
    if not isinstance(params, dict):
        raise TrialRequestError("126_1 参数必须是对象")
    if "ta" not in params or "tb" not in params:
        raise TrialRequestError("126_1 参数必须有 ta 与 tb 两个成员")
    return {"ta": _parse_side(params["ta"], "左阵"),
            "tb": _parse_side(params["tb"], "右阵")}


# ------------------------------ 组帧 ------------------------------

def build_request(left, right=None, seq=None, room_id=-1, order=None, packet_num=None):
    """构造一条 `126_1`：默认返回 XtReq 的 payload；给了 `packet_num` 时返回**整帧**。

    两种调用口径：
      * 旧口径：`build_request(left, right, seq, room_id=-1, order=None)`
      * 阵容口径：`build_request(lineup, seq, room_id=-1, order=None)`
        （`lineup = {"ta": …, "tb": …}`；第二个位置参数是 `seq`）

    `order` 语义同 `build_126_1`；`packet_num` 给定时按 `seq.py` 的帧规则
    （长度头 = payload 长 + 4，payload 与 packetNum 的 4 字节大端循环异或）拼整帧。
    """
    if right is not None and not isinstance(right, dict):
        # 阵容口径：left 是 lineup，right 是 seq，seq 位置上是 room_id
        lineup, seq_value = left, right
        if seq is not None:
            room_id = seq
        if not isinstance(lineup, dict) or "ta" not in lineup or "tb" not in lineup:
            raise TrialRequestError("阵容口径要求第一个参数是含 ta/tb 的阵容描述")
        params = build_126_1(lineup, order=order)
    else:
        seq_value = seq
        params = build_126_1(left, right, order=order)
    seq_value = _validate_seq(seq_value)
    payload = _codec.build_xt_request(
        MSG_ID_TRIAL_FIGHT, CMD_TRIAL_FIGHT, params, seq_value,
        room_id=_as_int(room_id, "room_id"), order=_top_order_of(order))
    if packet_num is None:
        return payload
    return _codec.encode_frame(_as_int(packet_num, "packet_num"), payload)
