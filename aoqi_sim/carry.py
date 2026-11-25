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
import copy
import math
import re

from aoqi_client.formation_code import base_race_of

# 携带类型（官方 type 字段）→ 本仓库的关联种类与中文说明（与 docs/research/2026-10-09-携带配置与终湮神召唤规格.md 一致）
CARRY_KINDS = {
    "4": {"kind": "神使", "label": "携同"},
    "8": {"kind": "天觉召唤", "label": "唤梦之湮"},
    "16": {"kind": "书灵", "label": "不朽书灵"},
}
UNKNOWN_KIND_LABEL = "未登记携带类型"
# 已实现的携带种类；具体配对还须通过 carry_support_reason 检查执行配置。
# 神使同格出战，天觉保存独立召唤模板，书灵给主人效果。buildable 只表示养成模板可构建。
MODELED_KINDS = ("神使", "天觉召唤", "书灵")
# 官方 type 4/8/16 的种类顺序（合并候选时按它排序 `kinds`；也用于展示顺序）
KIND_ORDER = [CARRY_KINDS[type_id]["kind"] for type_id in sorted(CARRY_KINDS, key=int)]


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


# 天觉召唤说明里的「属性继承」原文（CarryConfigXML.sdes，全部 type=8 行都是这一句的变体）：
#   「唤梦之湮，召唤终湮灵出战，终湮灵拥有自身100%全属性和血量」
# **「自身」指召唤兽自己**，不是主人。开战值链可以逐位复算（2026-11-25 复核，全部命中）：
#   终湮神 3,708,082 = 面板 3,658,082 + 5 万；
#   被召唤的 7573 8,029,272 = 2 ×（**7573 自己的**模板 5 面板 3,964,636 + 5 万）；
#   模板 3 的 7573（防暴率 2.18 ≥ 200% 触发 initial.py 的「生命与生命上限提升 25%」）
#     10,640,896 = 2 ×（floor(4,216,359 × 1.25) + 5 万），多一份英雄技 5 万时 10,765,896 = 2 ×（(4,216,359 + 5 万) × 1.25 + 5 万）；
#   换成主人 7580 的面板只有 7,416,164，与任何一场都对不上。
# 11-25-13-22 的两个天觉反推 panel_hp = 4,685,897 / 4,182,450（自己模板 3 是 4,216,359），
# 也远离主人面板（3,700,128 / 2,913,044）。所以比例只用来缩放**召唤兽自己的面板**（100% 即原样），
# 主人面板仅在召唤兽完全没有面板时兜底，并标明这是缺失回退。
_INHERIT_FULL = re.compile(r"拥有自身\s*(\d+(?:\.\d+)?)\s*%\s*全属性(?:和|与)\s*血量")
_INHERIT_STATS = re.compile(r"拥有自身\s*(\d+(?:\.\d+)?)\s*%\s*全属性")
_INHERIT_HP = re.compile(r"拥有自身\s*(\d+(?:\.\d+)?)\s*%\s*血量")


def carry_inherit(src, owner_race, carried_race):
    """官方携带配置（CarryConfigXML）里召唤兽的属性继承比例；无法确认时返回 None。

    结构：`{"stats_rate": 1.0, "hp_rate": 1.0, "desc": 官方原文, "source": "CarryConfigXML"}`。
    只解析 type=8（天觉召唤）行；没有这一句时返回 None（不猜比例）。
    """
    try:
        carried = int(carried_race)
    except (TypeError, ValueError):
        return None
    for row in carry_rows_for(src, owner_race) or []:
        if row["type"] != "天觉召唤" or carried not in row["carried"]:
            continue
        text = row.get("desc") or ""
        full = _INHERIT_FULL.search(text)
        stats = _INHERIT_STATS.search(text)
        hp = _INHERIT_HP.search(text)
        if not (full or stats or hp):
            return {"stats_rate": 1.0, "hp_rate": 1.0, "desc": text,
                    "source": "CarryConfigXML", "parsed": False}
        # 「全属性和血量」一句写全时两项同值；只写其中一项时另一项按 100%（原文即 100%）
        stats_rate = float((full or stats).group(1)) / 100.0 if (full or stats) else 1.0
        hp_rate = float((full or hp).group(1)) / 100.0 if (full or hp) else 1.0
        return {"stats_rate": stats_rate, "hp_rate": hp_rate, "desc": text,
                "source": "CarryConfigXML", "parsed": True}
    return None


def inherited_panel(panel, inherit, copy_panel=None):
    """按继承比例复制一份面板（深拷贝，不改入参）；比例 1.0 时逐字段原样复制。

    只有数值字段参与缩放：生命按 `floor(value × hp_rate)`、其余属性按 `floor(value × stats_rate)`，
    取整口径与引擎其它百分比加成一致（向下取整）；非数值字段（如 `source` 之类的标注）原样带走。
    """
    if not isinstance(panel, dict):
        return None
    out = copy.deepcopy(copy_panel if copy_panel is not None else panel)
    stats_rate = float((inherit or {}).get("stats_rate", 1.0))
    hp_rate = float((inherit or {}).get("hp_rate", 1.0))
    for key, value in list(out.items()):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        rate = hp_rate if key == "生命" else stats_rate
        out[key] = value if rate == 1.0 else int(math.floor(value * rate))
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


def book_effects_for(src, owner_race, carried_race):
    """从精确命中的书灵官方原文读取效果；未知效果留诊断，不猜倍率。"""
    for row in carry_rows_for(src, owner_race) or []:
        if row["type"] != "书灵" or int(carried_race) not in row["carried"]:
            continue
        text = row.get("desc") or ""
        hp = re.search(r"生命值与生命上限提升\s*(\d+(?:\.\d+)?)%", text)
        block = re.search(r"每个大回合开始时获得\s*(\d+)点\[格挡之力\]", text)
        return {"hp_rate": float(hp.group(1)) / 100 if hp else 0.0,
                "block_per_round": int(block.group(1)) if block else 0,
                "enhanced_reduction": "强化受伤降低" in text,
                "unsupported": [], "desc": text}
    return None


def carry_support_reason(src, owner_race, carried_race):
    """是否具有实际执行该配对所需的配置，返回不可用原因或 None。"""
    kind = carry_kind(src, owner_race, carried_race)
    if kind not in MODELED_KINDS:
        return "当前尚不支持此携带效果"
    if kind == "天觉召唤":
        meta = (src.get("almighty") or {}).get(int(owner_race)) or {}
        from .carry_runtime import almighty_support_reason
        reason = almighty_support_reason(meta)
        if reason:
            return reason
        records = _records(src.get("dictionary"))
        if base_race_of(records, int(owner_race)) != 7580:
            return "暂未支持此版本的天觉召唤"
    if kind == "书灵":
        effects = book_effects_for(src, owner_race, carried_race)
        if not effects or not (effects.get("hp_rate") or effects.get("block_per_round")):
            return "尚未识别此书灵的官方效果"
    return None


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
    """前端候选：按本体合并多种皮肤，返回 [{base_race_id, races, race_kinds, kind, kinds, label, desc, gimmick}]。

    `dictionary` 给出时附带 `name`（本体名称）；携带表不可用时返回 None。没有合法候选时返回 []。
    `kind` 是合并到的**第一条**配置行的种类（展示用，向后兼容），`kinds` 是这一本体在这个主人名下的
    **全部**携带种类（按官方 type 4/8/16 排序）：同一本体被两种 type 携带时不能因为按本体合并而
    丢掉其中一类（规格：按本体去重但不得丢失携带种类信息）。真实表里目前每个本体只有一种。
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
                                             "kinds": [], "race_kinds": {}, "label": row["label"], "desc": row["desc"],
                                             "gimmick": row["gimmick"],
                                             "name": (records.get(base) or {}).get("orgName") or ""})
            if race not in entry["races"]:
                entry["races"].append(race)
            # 精确 raceId 的类型与 carry_kind 一样取首命中，不能用合并本体的展示类型代替。
            entry["race_kinds"].setdefault(str(race), row["type"])
            if row["type"] not in entry["kinds"]:
                entry["kinds"].append(row["type"])
            if not entry["desc"] and row["desc"]:
                entry["desc"] = row["desc"]
    out = [merged[key] for key in sorted(merged)]
    for entry in out:
        entry["races"].sort()
        known = [kind for kind in KIND_ORDER if kind in entry["kinds"]]
        entry["kinds"] = known + [kind for kind in entry["kinds"] if kind not in KIND_ORDER]
    return out
