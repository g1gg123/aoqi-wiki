"""组合式目标查询 DSL：用声明式 spec 代替插件里的固定选择器字符串。

插件触发器原来的 `target` 只能是 `plugins.SELECTORS` 里的固定字符串。这个模块让
`target` 也可以是字典，按「阵营 / 存活 / 阵型范围 / 参考锚点 / 排除项 / 筛选 / 排序 /
随机 / 截断 / 优先筛选」正交组合出 uid 列表：

    {"side": "enemy", "alive": True, "scope": "front_row", "anchor": "self",
     "exclude": ["self", "alien"], "jobs": ["神攻", "神盾"], "elements": "23",
     "tags": ["灵初"], "has_status": "灼烧", "without_status": ["免疫"],
     "race_ids": [7001], "base_race_ids": [7001],
     "sort": "hp_desc", "random": False, "limit": 2,
     "prefer": {"tags": ["灵初"]}}

口径全部沿用仓库既有约定：

- 阵型：格子编号 `slot = 纵深 * 3 + 横排`；`横排 = slot % 3`（`rules/target.py` 的 `row_of`），
  `纵列/纵深 = slot // 3`（`depth_of`）。`front_row` = 纵深 0（最前排，含格子 0/1/2），
  `back_row` = 纵深 2（最后排，含格子 6/7/8）；`adjacent_ortho` 为上下左右四邻（对角不算）。
- 关联单位：`异灵` / `神使` 按 `spec["relation"]["kind"]` 判定；`召唤物` 取
  `model.CONTRACT_KINDS`（契约 / 召唤 / 天觉契约，战报「契约」与阵型代码「召唤」同指）。
- 职业：`jobs` 同时接受基础职业名（神速 / 神攻 / 神平衡 / 神盾）、职业编号（int 或数字字符串）
  与单位原始 `job` 字符串，判定走 `jobs.base_job` / `jobs.job_codes`。
- 随机：候选先按 `(team, slot, uid)` 排序（指定 `sort` 时按 `sort`），再用
  `engine.judge.rng.sample(...)` 等概率无放回抽样（与 `plugins._random_pick` 同口径）。
- 排序并列一律按 `(team, slot, uid)` 升序打破；`power_max` 缺失按 0 计（与既有按战力选人的
  「缺战力按 0 计」一致）。

`validate_query` 做加载期硬校验：类型不对、未知字段、非法枚举、非法嵌套 `prefer` 都立即
抛 `ValueError`，拒绝静默失败。`query_units` 每次执行前也会校验一次，所以处理器运行期
手写的 spec 同样受约束。
"""
from __future__ import annotations

from .jobs import base_job, job_codes
from .model import CONTRACT_KINDS

SIDES = ("own", "enemy", "both")
SCOPES = ("all", "same_row", "same_col", "front_row", "back_row", "adjacent_ortho", "same_slot")
ANCHORS = ("self", "actor", "target")
EXCLUDES = ("self", "actor", "target", "alien", "envoy", "summon")
SORTS = (
    "slot_asc", "slot_desc",
    "depth_asc", "depth_desc",
    "hp_asc", "hp_desc",
    "hp_ratio_asc", "hp_ratio_desc",
    "max_hp_asc", "max_hp_desc",
    "vigour_asc", "vigour_desc",
    "power_max_asc", "power_max_desc",
)
# 可选筛选条件：值可以是标量，也可以是 list/tuple/set（表示「命中其中任一」）。
FILTER_KEYS = ("jobs", "elements", "tags", "has_status", "without_status", "race_ids", "base_race_ids")
QUERY_KEYS = frozenset(("side", "alive", "scope", "anchor", "exclude", "sort", "random", "limit",
                        "prefer") + FILTER_KEYS)
_ANCHOR_SCOPES = frozenset(("same_row", "same_col", "adjacent_ortho", "same_slot"))
# 阵型纵深（纵列）固定 0..2：最前排 0、最后排 2（见 clauses.py 的「纵深0，即最前排」）。
_MAX_DEPTH = 2


def validate_query(spec):
    """校验查询 spec 并返回补全默认值的副本；任何非法配置立即抛 ValueError。"""
    if not isinstance(spec, dict):
        raise ValueError("query 应为对象（dict），得到 %s" % type(spec).__name__)
    unknown = [key for key in spec if key not in QUERY_KEYS]
    if unknown:
        raise ValueError("query 有未知字段：%s" % "、".join(repr(key) for key in sorted(unknown, key=str)))
    query = {
        "side": _enum(spec.get("side", "both"), SIDES, "side"),
        "alive": _alive(spec.get("alive", True)),
        "scope": _enum(spec.get("scope", "all"), SCOPES, "scope"),
        "anchor": _enum(spec.get("anchor", "self"), ANCHORS, "anchor"),
        "exclude": _exclude(spec.get("exclude", [])),
        "sort": _sort(spec.get("sort")),
        "random": _random(spec.get("random", False)),
        "limit": _limit(spec.get("limit")),
        "prefer": _prefer(spec.get("prefer")),
    }
    for key in FILTER_KEYS:
        if key in spec:
            query[key] = _filter(key, spec[key])
    return query


def _enum(value, allowed, field):
    if value not in allowed:
        raise ValueError("%s 应为 %s 之一，得到 %r" % (field, "、".join(allowed), value))
    return value


def _alive(value):
    if not (value is True or value is False or value is None):
        raise ValueError("alive 应为 true、false 或 null，得到 %r" % (value,))
    return value


def _exclude(value):
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ValueError("exclude 应为字符串列表（self/actor/target/alien/envoy/summon）")
    for item in value:
        if item not in EXCLUDES:
            raise ValueError("exclude 含未知项 %r（可选 %s）" % (item, "、".join(EXCLUDES)))
    return list(value)


def _sort(value):
    if value is None:
        return None
    if value not in SORTS:
        raise ValueError("sort 应为 %s 之一，得到 %r" % ("、".join(SORTS), value))
    return value


def _random(value):
    if not isinstance(value, bool):
        raise ValueError("random 应为 true/false，得到 %r" % (value,))
    return value


def _limit(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("limit 应为非负整数或 null，得到 %r" % (value,))
    return value


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _filter(key, value):
    """校验单个筛选条件，返回列表（标量包装成单元素列表）。"""
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        if not items:
            raise ValueError("%s 不能为空列表" % key)
    else:
        items = [value]
    checked = []
    for item in items:
        if key in ("tags", "has_status", "without_status"):
            if not (isinstance(item, str) and item):
                raise ValueError("%s 应为非空字符串或其列表，得到 %r" % (key, item))
        elif key in ("jobs", "elements"):
            if isinstance(item, bool) or not isinstance(item, (int, str)):
                raise ValueError("%s 应为职业/属性名（字符串）或编号（非负整数），得到 %r" % (key, item))
            if isinstance(item, str) and not item:
                raise ValueError("%s 不能含空字符串" % key)
            if isinstance(item, int) and item < 0:
                raise ValueError("%s 的编号应为非负整数，得到 %r" % (key, item))
        else:                       # race_ids / base_race_ids
            if isinstance(item, bool) or not isinstance(item, int) or item < 1:
                raise ValueError("%s 应为正整数或其列表，得到 %r" % (key, item))
        checked.append(item)
    return checked


def _prefer(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("prefer 应为对象（dict），得到 %s" % type(value).__name__)
    unknown = [key for key in value if key not in FILTER_KEYS]
    if unknown:
        raise ValueError("prefer 有未知字段：%s（只允许 %s）"
                         % ("、".join(repr(key) for key in sorted(unknown, key=str)), "、".join(FILTER_KEYS)))
    return {key: _filter(key, item) for key, item in value.items()}


# ---------------------------------------------------------------- 运行时查询


def query_units(engine, owner_uid, owner_team, spec, *, event=None):
    """按查询 spec 返回 uid 列表（已排序/抽样/截断）。

    `owner_uid` 是「自身」锚点与 `exclude=["self"]` 的参照；`owner_team` 是己方阵营
    （为 None 时从 owner 的单位推断）。`event` 提供 `actor` / `target` 上下文，
    可以是引擎的 ctx 字典，也可以是 `{"actor": "1:2"}` 这类 uid 字符串。
    锚点缺失（`anchor` 指向不存在的单位）时安全返回空列表。
    """
    if engine is None:
        raise ValueError("query_units 需要引擎实例")
    query = validate_query(spec)
    units = engine.units
    if owner_team is None and owner_uid is not None:
        owner = units.get(owner_uid)
        if owner is not None:
            owner_team = owner.team
    anchor = None
    if query["scope"] in _ANCHOR_SCOPES:
        anchor = _resolve_anchor(query["anchor"], engine, owner_uid, event)
        if anchor is None:
            return []
    candidates = []
    for unit in units.values():
        if not _side_ok(unit, query["side"], owner_team):
            continue
        if query["alive"] is not None and bool(unit.alive) != query["alive"]:
            continue
        if not _scope_ok(unit, query["scope"], anchor):
            continue
        if _excluded(unit, query["exclude"], owner_uid, event):
            continue
        if not _matches_filters(unit, query, engine):
            continue
        candidates.append(unit)
    ordered = _order(candidates, query["sort"])
    preferred = None
    if query["prefer"]:
        preferred = [unit for unit in ordered if _matches_filters(unit, query["prefer"], engine)]
    chosen = _apply_prefer_and_limit(ordered, preferred, query, engine)
    return [unit.uid for unit in chosen]


def _resolve_anchor(anchor, engine, owner_uid, event):
    if anchor == "self":
        uid = owner_uid
    else:
        uid = _event_uid(event, anchor)
    if uid is None:
        return None
    return engine.units.get(uid)


def _event_uid(event, key):
    if not isinstance(event, dict):
        return None
    value = event.get(key)
    uid = getattr(value, "uid", None)
    if uid is not None:
        return uid
    if isinstance(value, str) and value:
        return value
    return None


def _side_ok(unit, side, owner_team):
    if side == "both":
        return True
    if owner_team is None:
        return False
    return (unit.team == owner_team) == (side == "own")


def _scope_ok(unit, scope, anchor):
    if scope == "all":
        return True
    depth = unit.slot // 3
    # front_row / back_row 是绝对纵深，不需要参考锚点；其余范围依赖锚点，缺失时不选人。
    if scope == "front_row":
        return depth == 0
    if scope == "back_row":
        return depth == _MAX_DEPTH
    if anchor is None:
        return False
    row = unit.slot % 3
    anchor_row, anchor_depth = anchor.slot % 3, anchor.slot // 3
    if scope == "same_row":
        return row == anchor_row
    if scope == "same_col":
        return depth == anchor_depth
    if scope == "adjacent_ortho":
        return abs(row - anchor_row) + abs(depth - anchor_depth) == 1
    if scope == "same_slot":
        return unit.slot == anchor.slot
    return False


def _excluded(unit, exclude, owner_uid, event):
    if not exclude:
        return False
    if "self" in exclude and owner_uid is not None and unit.uid == owner_uid:
        return True
    for key in ("actor", "target"):
        if key in exclude and unit.uid == _event_uid(event, key):
            return True
    relation = unit.spec.get("relation") or {}
    kind = relation.get("kind")
    if "alien" in exclude and kind == "异灵":
        return True
    if "envoy" in exclude and kind == "神使":
        return True
    if "summon" in exclude and kind in CONTRACT_KINDS:
        return True
    return False


def _matches_filters(unit, spec, engine):
    for key in FILTER_KEYS:
        if key not in spec:
            continue
        wanted = spec[key]
        if key == "jobs":
            if not _job_matches(unit, wanted):
                return False
        elif key == "elements":
            if not _element_matches(unit, wanted):
                return False
        elif key == "tags":
            if not _tags_match(unit, wanted):
                return False
        elif key == "has_status":
            if not any(_has_status(engine, unit.uid, name) for name in wanted):
                return False
        elif key == "without_status":
            if any(_has_status(engine, unit.uid, name) for name in wanted):
                return False
        elif key == "race_ids":
            if _race_id(unit) not in wanted:
                return False
        elif key == "base_race_ids":
            if _base_race_id(unit) not in wanted:
                return False
    return True


def _job_matches(unit, wanted):
    job = unit.spec.get("job")
    name = base_job(job)
    codes = set(job_codes(job))
    for item in wanted:
        if isinstance(item, str):
            if name is not None and item == name:
                return True
            if item == str(job):
                return True
            try:
                number = int(item)
            except (TypeError, ValueError):
                continue
            if number in codes:
                return True
        elif item in codes:
            return True
    return False


def _element_matches(unit, wanted):
    value = getattr(unit, "element", None)
    if value is None:
        value = unit.spec.get("element")
    if value is None:
        return False
    return any(str(value) == str(item) for item in wanted)


def _tags_match(unit, wanted):
    tags = getattr(unit, "tags", None) or ()
    return any(item in tags for item in wanted)


def _has_status(engine, uid, name):
    statuses = getattr(engine, "statuses", None)
    if statuses is None:
        return False
    return bool(statuses.has(uid, name))


def _race_id(unit):
    return unit.spec.get("race_id")


def _base_race_id(unit):
    base = unit.spec.get("base_race_id")
    return base if base is not None else unit.spec.get("race_id")


def _power_max(unit):
    value = unit.spec.get("power_max")
    return value if _is_number(value) else 0


def _hp_ratio(unit):
    max_hp = getattr(unit, "max_hp", 0) or 0
    if max_hp <= 0:
        return 0.0
    return float(getattr(unit, "hp", 0) or 0) / float(max_hp)


_SORT_FIELDS = {
    "slot": lambda unit: unit.slot,
    "depth": lambda unit: unit.slot // 3,
    "hp": lambda unit: unit.hp,
    "hp_ratio": _hp_ratio,
    "max_hp": lambda unit: unit.max_hp,
    "vigour": lambda unit: unit.vigour,
    "power_max": _power_max,
}


def _order(units, sort):
    if sort is None:
        return sorted(units, key=lambda unit: (unit.team, unit.slot, unit.uid))
    field, direction = sort.rsplit("_", 1)
    getter = _SORT_FIELDS[field]
    if direction == "desc":
        return sorted(units, key=lambda unit: (-getter(unit), unit.team, unit.slot, unit.uid))
    return sorted(units, key=lambda unit: (getter(unit), unit.team, unit.slot, unit.uid))


def _sample(pool, count, engine):
    if count <= 0 or not pool:
        return []
    judge = getattr(engine, "judge", None)
    rng = getattr(judge, "rng", None)
    if rng is None:
        raise ValueError("random=true 需要 engine.judge.rng")
    return rng.sample(list(pool), min(count, len(pool)))


def _apply_prefer_and_limit(ordered, preferred, query, engine):
    limit = query["limit"]
    use_random = query["random"]
    if preferred is None:
        if limit is None:
            return _sample(ordered, len(ordered), engine) if use_random else list(ordered)
        if use_random:
            return _sample(ordered, limit, engine)
        return ordered[:limit]
    preferred_uids = {unit.uid for unit in preferred}
    rest = [unit for unit in ordered if unit.uid not in preferred_uids]
    if limit is None:
        # 无截断：优先命中的排在前面、剩余紧随其后（random 时两组各自打乱）
        if use_random:
            return _sample(preferred, len(preferred), engine) + _sample(rest, len(rest), engine)
        return list(preferred) + rest
    if use_random:
        chosen = _sample(preferred, min(limit, len(preferred)), engine)
        if len(chosen) < limit:
            chosen += _sample(rest, limit - len(chosen), engine)
        return chosen
    chosen = preferred[:limit]
    if len(chosen) < limit:
        chosen += rest[:limit - len(chosen)]
    return chosen
