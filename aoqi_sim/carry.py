"""官方携带配置（CarryConfigXML）：主人 → 可携带精灵（P11）。

**与 SummonConfig 严格分开**：`SummonConfig.POWER_COEFFS`（`aoqi_client/summon.py`）是「召唤契约精灵」
（阵型代码里独立占格的 契约/召唤），本模块读的 `CarryConfigXML` 是「随同出战」的同格附属。
两者不能互相替代，也不能用 `companion_hp_rate` 的少量生命加成配对当作完整携带表。

表结构（battleconfig 内嵌 `mmo.battleconfig.data.CarryConfigXML__xmlClass`，共 83 行，证据见验收文档）：
    <s c="3542#3543#3598#4378" ced="4380#4382" type="4" sdes="携同靡丽情锁·欲蝶出战，…"/>

| 字段 | 含义 |
|---|---|
| `c` | 携带者 raceId 列表（`#` 分隔，**本体与皮肤逐个列出**，按原样**精确**匹配） |
| `ced` | 可被携带的 raceId 列表（同上） |
| `type` | `4` = 神使（「携同…出战」）、`8` = 天觉召唤（「唤梦之湮，召唤…出战」）、`16` = 书灵（「…成为不朽书灵」） |
| `sdes` | 官方说明原文（书灵效果从这里取） |

资格判定按 `aoqi_client.formation_code.race_info` 的既有口径分两步（数据契约第 6 条）：
1. **主人与候选都必须按原值精确命中 `c`/`ced`**（所以 `7588` 不能携带 `7607`，只有 `7580` 能）；
2. 「这就是同一只精灵」的**去重与皮肤归组**按本体（沿 `groupRaceId` 链到根）判定。
第 1 步不能用本体归并替代（那会让配置里没写的皮肤也通过），第 2 步才是拿来去重的。
"""
from aoqi_client.formation_code import base_race_of

# 携带类型（官方 type 字段）→ 本仓库的关联种类与中文说明（与 docs/research/2026-10-09-携带配置与终湮神召唤规格.md 一致）
CARRY_KINDS = {
    "4": {"kind": "神使", "label": "携同"},
    "8": {"kind": "天觉召唤", "label": "唤梦之湮"},
    "16": {"kind": "书灵", "label": "不朽书灵"},
}
UNKNOWN_KIND_LABEL = "未登记携带类型"


def _records(dictionary):
    """图鉴 → {raceId(int): 记录}（只用于本体归组，不用于资格匹配）。"""
    out = {}
    for key, rec in (dictionary or {}).items():
        if not isinstance(rec, dict):
            continue
        try:
            rid = int(rec.get("raceId") or key)
        except (TypeError, ValueError):
            continue
        out[rid] = rec
    return out


def _split(value):
    out = []
    for part in str(value or "").split("#"):
        part = part.strip()
        if part.isdigit():
            out.append(int(part))
    return out


def build_carry(carry_rows, dictionary):
    """CarryConfigXML 行 → `src["carry"]`。

    结构（与 2026-10-09 规格第三节一致）：
        [{"type": "神使"|"天觉召唤"|"书灵", "type_id": "4"|"8"|"16",
          "carriers": [主人 raceId…], "carried": [附属 raceId…], "desc": 官方原文,
          "gimmick": 玩法标签, "carrier_bases": [主人本体…], "carried_bases": [附属本体…]}]
    `carrier_bases`/`carried_bases` 只供前端把多皮肤合并成一个候选展示，资格匹配仍用 `carriers`/`carried`。
    没有携带表（`carry_rows` 为 None）时返回 None，表示「无法确认」，不是「没有候选」。
    """
    if carry_rows is None:
        return None
    records = _records(dictionary)
    out = []
    for row in carry_rows:
        type_id = str(row.get("type") or "").strip()
        meta = CARRY_KINDS.get(type_id)
        carriers, carried = _split(row.get("c")), _split(row.get("ced"))
        if not carriers or not carried:
            continue
        out.append({"type": (meta or {}).get("kind") or (UNKNOWN_KIND_LABEL + ("（%s）" % type_id if type_id else "")),
                    "type_id": type_id or None,
                    "label": (meta or {}).get("label") or UNKNOWN_KIND_LABEL,
                    "carriers": carriers, "carried": carried,
                    "carrier_bases": sorted({base_race_of(records, x) for x in carriers}),
                    "carried_bases": sorted({base_race_of(records, x) for x in carried}),
                    "desc": row.get("sdes") or "", "gimmick": row.get("gimmick") or ""})
    return out


def carry_kind(src, owner_race, carried_race):
    """（主人 raceId, 附属 raceId）→ 携带种类；不在配置里时返回 None（精确匹配，不按本体归并）。"""
    try:
        owner, carried = int(owner_race), int(carried_race)
    except (TypeError, ValueError):
        return None
    for row in (src or {}).get("carry") or []:
        if owner in row["carriers"] and carried in row["carried"]:
            return row["type"]
    return None


def carry_rows_for(src, owner_race):
    """某个主人原值能携带的全部配置行；携带表不可用时返回 None。"""
    rows = (src or {}).get("carry")
    if rows is None:
        return None
    try:
        owner = int(owner_race)
    except (TypeError, ValueError):
        return []
    return [row for row in rows if owner in row["carriers"]]


def owner_has_carry(src, owner_race, carried_race):
    """官方携带配置里是否存在「主人 → 携带精灵」这一对（精确 raceId；无法确认时返回 None）。"""
    rows = carry_rows_for(src, owner_race)
    if rows is None:
        return None
    try:
        carried = int(carried_race)
    except (TypeError, ValueError):
        return False
    return any(carried in row["carried"] for row in rows)


def carry_candidates(src, owner_race, dictionary=None):
    """前端候选：按本体合并多种皮肤，返回 [{base_race_id, races, kind, label, desc, gimmick}]。

    `dictionary` 给出时附带 `name`（本体名称）；携带表不可用时返回 None。没有合法候选时返回 []。
    """
    rows = carry_rows_for(src, owner_race)
    if rows is None:
        return None
    records = _records(dictionary if dictionary is not None else (src or {}).get("dictionary"))
    merged = {}
    for row in rows:
        for race in row["carried"]:
            base = base_race_of(records, race)
            entry = merged.setdefault(base, {"base_race_id": base, "races": [], "kind": row["type"],
                                             "label": row["label"], "desc": row["desc"],
                                             "gimmick": row["gimmick"],
                                             "name": (records.get(base) or {}).get("orgName") or ""})
            if race not in entry["races"]:
                entry["races"].append(race)
            if not entry["desc"] and row["desc"]:
                entry["desc"] = row["desc"]
    out = [merged[key] for key in sorted(merged)]
    for entry in out:
        entry["races"].sort()
    return out
