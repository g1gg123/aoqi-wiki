# -*- coding: utf-8 -*-
"""排行榜守阵数据：发现 `capture/` 下的采集文件、归一化、合并、覆盖率，以及「守阵 → PVP 敌方」。

数据来源（只读文件、纯函数，不加载官方资源、不碰窗口）：

- **rank-data**：`tools/arena_rank/` 的抓包解析结果（`*-rank-data.json`），
  结构为 `{"arena": {"rank_lists": [...], "defends": [...]}, "qc": {...}, "job": {...}, "source": "pcap"}`；
- **merged**：多次采集的合并结果（`*-merged.json`，`mem_merge.merge` / `fill_missing.py` 输出），
  结构为 `{"arena": {"classic-zone1": {"field", "zone", "top", "defends": {玩家名: 守阵}}, ...},
  "paiwei": {"paiwei": {"top", "defends": {...}}}}`。

任务固定 7 个（经典/传奇各 3 个战区 + 排位赛传说榜），key 与设计文档一致。
守阵的 `formation`（`cf`）与 `pets`（`cl`）字段和 `aoqi_sim/opponents.py` 同源，
`opponent_of()` 直接拼出 `opponents_from_messages()` 同构的对手消息，交给 `pvp_input` 使用。
`appearance_stats()` 按本体或按记录 raceId 统计守阵精灵的出场次数与出场率（规格 2026-10-18 第 B 节）。
"""
import glob
import json
import os
from collections import OrderedDict

# 7 个任务的固定表：顺序就是页面/报告的展示顺序（设计文档 2026-10-18 第 3.1 节）
TASKS = (
    {"key": "classic-zone1", "kind": "arena", "field": "classic", "zone": 1,
     "zone_name": "希望", "top": 50, "scene": "经典竞技场", "name": "经典·战区1（希望）"},
    {"key": "classic-zone2", "kind": "arena", "field": "classic", "zone": 2,
     "zone_name": "终湮", "top": 50, "scene": "经典竞技场", "name": "经典·战区2（终湮）"},
    {"key": "classic-zone3", "kind": "arena", "field": "classic", "zone": 3,
     "zone_name": "归墟", "top": 50, "scene": "经典竞技场", "name": "经典·战区3（归墟）"},
    {"key": "legend-zone1", "kind": "arena", "field": "legend", "zone": 1,
     "zone_name": "未来", "top": 50, "scene": "传奇竞技场", "name": "传奇·战区1（未来）"},
    {"key": "legend-zone2", "kind": "arena", "field": "legend", "zone": 2,
     "zone_name": "造化", "top": 50, "scene": "传奇竞技场", "name": "传奇·战区2（造化）"},
    {"key": "legend-zone3", "kind": "arena", "field": "legend", "zone": 3,
     "zone_name": "誓约", "top": 50, "scene": "传奇竞技场", "name": "传奇·战区3（誓约）"},
    {"key": "paiwei", "kind": "paiwei", "field": None, "zone": None,
     "zone_name": None, "top": 100, "scene": "排位赛", "name": "排位赛·传说榜"},
)
TASK_KEYS = tuple(task["key"] for task in TASKS)
TASK_BY_KEY = dict((task["key"], task) for task in TASKS)
DEFAULT_TOP = {"arena": 50, "paiwei": 100}

FIELD_NAMES = {"classic": "经典", "legend": "传奇"}

# 只认这两类文件名（递归 capture/）：避免把 raw-messages/ 里的逐条消息、试点日志当数据
FILE_PATTERNS = ("**/*-rank-data.json", "**/*-merged.json")


class ArenaPathError(ValueError):
    """file 参数不合法（目录穿越/格式不对）。"""


# ---------------------------------------------------------------- 小工具

def _as_int(value):
    """尽量转 int；转不了返回 None（AMF3 解出的数字常是 float）。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    return None


def _positive(value):
    """正数才算有效技能号/实例 ID（0 与 -1 都是「没有」）。"""
    number = _as_int(value)
    return number if number is not None and number > 0 else None


def _split_ids(ps):
    """`cf.ps`（`#` 分隔的 9 个实例 ID，0 表示空格）→ [int|None, ...]；格式不对返回 None。"""
    if not isinstance(ps, str):
        return None
    parts = ps.split("#")
    if len(parts) != 9:
        return None
    ids = []
    for part in parts:
        text = part.strip()
        if not text:
            ids.append(None)
            continue
        try:
            ids.append(int(text))
        except ValueError:
            return None
    return ids


def _display_name(capture_dir, path):
    """采集文件在 API 里的显示名：相对 capture/ 的父目录，如 `capture/roster-x-rank-data.json`。"""
    root = os.path.dirname(os.path.abspath(capture_dir))
    return os.path.relpath(os.path.abspath(path), root).replace(os.sep, "/")


def task_spec(key):
    """按 key 取任务定义（拷贝，调用方可放心修改）；未知 key 抛 KeyError。"""
    return dict(TASK_BY_KEY[key])


def default_top(kind):
    return DEFAULT_TOP.get(kind, 50)


def _task_key(field, zone):
    return "%s-zone%s" % (field, zone)


def _infer_job(name):
    """没有 `job` 时按文件名猜任务；猜不出返回 None（调用方记警告）。"""
    base = os.path.basename(name)
    lowered = base.lower()
    if "paiwei" in lowered:
        return {"mode": "paiwei", "field": None, "zone": None, "top": None, "source": "filename"}
    for field in ("classic", "legend"):
        for zone in (1, 2, 3):
            for pattern in ("%s-zone%d" % (field, zone), "%s_zone%d" % (field, zone),
                            "%s zone%d" % (field, zone)):
                if pattern in lowered:
                    return {"mode": "arena", "field": field, "zone": zone,
                            "top": None, "source": "filename"}
    return None


def _job_of(name, data):
    """文件里的 job；没有就按文件名猜。返回 (job 或 None, 警告 或 None)。"""
    job = data.get("job") if isinstance(data, dict) else None
    if isinstance(job, dict) and job:
        return dict(job), None
    inferred = _infer_job(name)
    if inferred is not None:
        return inferred, None
    return None, ("%s：无法判断属于哪个任务（缺 job，文件名里也没有 classic/legend/zone/paiwei 线索），"
                  "只列文件、不归任务" % name)


# ---------------------------------------------------------------- 发现 / 读文件

def _detect_format(data):
    """rank-data / merged / unknown。"""
    if not isinstance(data, dict):
        return "unknown"
    arena_section = data.get("arena")
    qc_section = data.get("qc")
    for section in (arena_section, qc_section):
        if isinstance(section, dict) and ("rank_lists" in section or isinstance(section.get("defends"), list)):
            return "rank-data"
    if "paiwei" in data and isinstance(data.get("paiwei"), dict):
        return "merged"
    if isinstance(arena_section, dict) and any(
            isinstance(value, dict) and isinstance(value.get("defends"), dict)
            for value in arena_section.values()):
        return "merged"
    return "unknown"


def _file_stats(data, fmt):
    """给文件清单用的统计：榜单条数与守阵条数。"""
    stats = {"ranks": 0, "defends": 0}
    if fmt == "rank-data":
        for key in ("arena", "qc"):
            section = data.get(key) or {}
            for rank_list in section.get("rank_lists") or []:
                if isinstance(rank_list, dict):
                    stats["ranks"] += len(rank_list.get("entries") or [])
            defends = section.get("defends")
            if isinstance(defends, list):
                stats["defends"] += len(defends)
    elif fmt == "merged":
        for key, bucket in (data.get("arena") or {}).items():
            if isinstance(bucket, dict) and isinstance(bucket.get("defends"), dict):
                stats["defends"] += len(bucket["defends"])
        paiwei = data.get("paiwei") or {}
        for bucket in paiwei.values():
            if isinstance(bucket, dict) and isinstance(bucket.get("defends"), dict):
                stats["defends"] += len(bucket["defends"])
    return stats


def discover(capture_dir):
    """递归扫 capture_dir（就是 `capture/` 目录本身），返回文件清单与警告。

    返回 `{"files": [{"name", "size", "mtime", "format", "job", "stats", "error"}], "warnings"}`
    名字相对 capture_dir 的父目录（`capture/xxx.json`），前端直接显示。
    """
    directory = os.path.abspath(capture_dir)
    warnings = []
    files = []
    seen = set()
    for pattern in FILE_PATTERNS:
        for path in sorted(glob.glob(os.path.join(directory, pattern), recursive=True)):
            full = os.path.abspath(path)
            if full in seen or not os.path.isfile(full):
                continue
            seen.add(full)
            name = _display_name(directory, full)
            info = os.stat(full)
            entry = {"name": name, "size": info.st_size, "mtime": int(info.st_mtime),
                     "format": "unknown", "job": None, "stats": {"ranks": 0, "defends": 0},
                     "error": None}
            try:
                with open(full, "r", encoding="utf-8") as stream:
                    data = json.load(stream)
            except (OSError, ValueError) as exc:
                entry["error"] = "读取失败：%s" % exc
                warnings.append("跳过 %s：%s" % (name, entry["error"]))
                files.append(entry)
                continue
            fmt = _detect_format(data)
            entry["format"] = fmt
            if fmt == "unknown":
                entry["error"] = "结构不认识（既不是 rank-data 也不是合并文件）"
                warnings.append("跳过 %s：%s" % (name, entry["error"]))
            else:
                entry["stats"] = _file_stats(data, fmt)
                if fmt == "rank-data":
                    # 合并文件的任务写在内容里（arena/paiwei 桶），不需要 job，也不该按文件名猜
                    job, job_warning = _job_of(name, data)
                    entry["job"] = job
                    if job_warning:
                        warnings.append(job_warning)
            files.append(entry)
    files.sort(key=lambda item: (-item["mtime"], item["name"]))
    if not os.path.isdir(directory):
        warnings.append("抓包目录不存在（%s）：先运行 tools/arena_rank 的试点/全量采集" % directory)
    return {"files": files, "warnings": warnings}


def _read_file(capture_dir, name):
    """按显示名读文件；name 必须已发现且不能目录穿越。"""
    normalized = str(name or "").replace("\\", "/")
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        raise ArenaPathError("采集文件路径不合法（不允许 ..）：%s" % name)
    if parts and parts[0] == "capture":
        parts = parts[1:]
    if not parts:
        raise ArenaPathError("采集文件路径不合法：%s" % name)
    wanted = "capture/" + "/".join(parts)
    found = discover(capture_dir)
    for entry in found["files"]:
        if entry["name"] == wanted:
            if entry["error"]:
                raise ValueError("采集文件不可用：%s" % entry["error"])
            with open(os.path.join(capture_dir, *parts), "r", encoding="utf-8") as stream:
                return json.load(stream)
    raise KeyError(wanted)


# ---------------------------------------------------------------- 合并

def _rank_completeness(entry):
    """榜单条目的「字段更全」评分（合成/点击顺序还原的榜单最次）。"""
    score = 0
    for field in ("username", "nick_name", "clothes", "vip_level", "union_id",
                  "union_name", "union_icon", "nick_name_card", "ever_max_zdl",
                  "score", "win_rate", "tier"):
        value = entry.get(field)
        if value not in (None, "", 0):
            score += 1
    if entry.get("synthetic"):
        score -= 100
    return score


def _prefer_rank(current, new):
    return _rank_completeness(new) > _rank_completeness(current)


def _defend_priority(defend):
    """守阵版本的优先级：(rank 非空, rank_list 名次, 精灵条数, 原始记录数)。"""
    raw = defend.get("raw") if isinstance(defend.get("raw"), dict) else {}
    return (defend.get("rank") is not None,
            defend.get("rank_source") == "rank_list",
            len(defend.get("pets") or []),
            len(raw.get("cl") or []) if isinstance(raw.get("cl"), list) else 0)


def _prefer_defend(current, new):
    return _defend_priority(new) > _defend_priority(current)


def _carry_buff_id(chosen, other):
    """合并两版守阵时保留排位防御之力 `buff_id`；返回 `(结果字典, 警告或 None)`。

    与 `tools/arena_rank/parse.carry_buff_id` 同口径（`aoqi_sim` 不得反向依赖 `tools/`，故另写）：
    选中的那份 `buff_id` 缺失或为 None、被淘汰那份有非 None 值时，复制一份再补上（不改输入）；
    两份都有且不同时以选中的为准并给出中文警告（调用方有 warnings 通道时才记）。
    """
    if not isinstance(chosen, dict):
        return chosen, None
    chosen_buff = chosen.get("buff_id")
    other_buff = other.get("buff_id") if isinstance(other, dict) else None
    if chosen_buff is None:
        if other_buff is None:
            return chosen, None
        result = dict(chosen)
        result["buff_id"] = other_buff
        return result, None
    if other_buff is not None and other_buff != chosen_buff:
        name = chosen.get("name") or other.get("name") or "未知玩家"
        return chosen, ("玩家 %s 的防御之力两份数据不一致（%s / %s），按优先的那份取 %s"
                        % (name, chosen_buff, other_buff, chosen_buff))
    return chosen, None


def _new_bucket(spec):
    bucket = dict(spec)
    # top 先不取默认值：等各来源的 job.top 汇总后取最大值，没有来源时才用默认（试点 top5 不撑成全量）
    bucket.update({"ranks": [], "defends": [], "sources": [], "tops": [], "top": None,
                   "rank_index": {}, "defend_index": {}})
    return bucket


def _index_key(defend):
    """守阵去重键：优先 uid，其次玩家名。"""
    uid = _as_int(defend.get("uid"))
    if uid is not None:
        return ("uid", uid)
    name = defend.get("name")
    if isinstance(name, str) and name:
        return ("name", name)
    return None


def _copy_with_source(item, name, task_key):
    copy = dict(item)
    copy["file"] = name
    copy["task"] = task_key
    return copy


def _merge_rank_entries(bucket, entries, name, top):
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        rank = _as_int(entry.get("rank"))
        if rank is None or rank < 1 or (top is not None and rank > top):
            continue
        item = _copy_with_source(entry, name, bucket["key"])
        current = bucket["rank_index"].get(rank)
        if current is None or _prefer_rank(current, item):
            bucket["rank_index"][rank] = item


def _merge_defends(bucket, defends, name, warnings=None):
    for defend in defends or []:
        if not isinstance(defend, dict):
            continue
        key = _index_key(defend)
        if key is None:
            continue
        item = _copy_with_source(defend, name, bucket["key"])
        current = bucket["defend_index"].get(key)
        if current is None or _prefer_defend(current, item):
            # 被选中的版本可能是不带防御之力的旧数据：把被淘汰那份的 buff_id 带过来
            selected, warning = _carry_buff_id(item, current)
        else:
            selected, warning = _carry_buff_id(current, item)
        if warning and warnings is not None:
            warnings.append(warning)
        bucket["defend_index"][key] = selected


def _normalize_rank_data(data, name):
    """rank-data → {task_key: {"ranks": [...], "defends": [...], "top": int|None}}。"""
    job, warning = _job_of(name, data)
    out = {}
    sections = {"arena": data.get("arena") or {}, "qc": data.get("qc") or {}}
    job = job or {}

    # 竞技场：job 给出 field/zone 才归任务；没有就按文件名猜（_job_of 已处理）
    arena_section = sections["arena"]
    arena_ranks = []
    for rank_list in arena_section.get("rank_lists") or []:
        if isinstance(rank_list, dict):
            arena_ranks.extend(rank_list.get("entries") or [])
    arena_defends = arena_section.get("defends") if isinstance(arena_section.get("defends"), list) else []

    mode = job.get("mode")
    field, zone = job.get("field"), job.get("zone")
    if mode == "arena" and field in FIELD_NAMES and zone in (1, 2, 3):
        key = _task_key(field, zone)
        out[key] = {"ranks": arena_ranks, "defends": arena_defends, "top": _as_int(job.get("top"))}
    elif arena_ranks or arena_defends:
        warning = ("%s：有竞技场数据但无法确定战区（缺 job 的 field/zone，文件名也猜不出）" % name)

    # 排位赛
    qc_section = sections["qc"]
    qc_ranks = []
    for rank_list in qc_section.get("rank_lists") or []:
        if isinstance(rank_list, dict):
            qc_ranks.extend(rank_list.get("entries") or [])
    qc_defends = qc_section.get("defends") if isinstance(qc_section.get("defends"), list) else []
    if mode == "paiwei" or (mode not in ("arena", "paiwei") and (qc_ranks or qc_defends)):
        out["paiwei"] = {"ranks": qc_ranks, "defends": qc_defends, "top": _as_int(job.get("top"))}
    # 注意：同一文件里 arena 与 qc 一般只有一边有数据；有 job 时以 job.mode 为准
    if mode == "arena" and (qc_ranks or qc_defends):
        warning = "%s：job 是竞技场但文件里也有排位赛数据，已忽略" % name
    if mode == "paiwei" and (arena_ranks or arena_defends):
        warning = "%s：job 是排位赛但文件里也有竞技场数据，已忽略" % name
    return out, warning


def _normalize_merged(data, name):
    """merged → 同一结构。"""
    out = {}
    for key, bucket in (data.get("arena") or {}).items():
        if not isinstance(bucket, dict):
            continue
        field, zone = bucket.get("field"), _as_int(bucket.get("zone"))
        if field not in FIELD_NAMES or zone not in (1, 2, 3):
            # 兼容只有 key 的老合并文件：classic-zone1
            field, zone = None, None
            if isinstance(key, str) and "-zone" in key:
                head, tail = key.rsplit("-zone", 1)
                field = head if head in FIELD_NAMES else None
                zone = _as_int(tail)
        if field not in FIELD_NAMES or zone not in (1, 2, 3):
            continue
        defends = bucket.get("defends") or {}
        rows = []
        if isinstance(defends, dict):
            for defend_name, defend in defends.items():
                if not isinstance(defend, dict):
                    continue
                copy = dict(defend)
                if not copy.get("name"):
                    copy["name"] = defend_name
                rows.append(copy)
        else:
            rows = [item for item in defends if isinstance(item, dict)]
        out[_task_key(field, zone)] = {"ranks": [], "defends": rows,
                                       "top": _as_int(bucket.get("top"))}
    paiwei = data.get("paiwei") or {}
    bucket = paiwei.get("paiwei")
    if not isinstance(bucket, dict):
        bucket = next((item for item in paiwei.values() if isinstance(item, dict)), None)
    if isinstance(bucket, dict):
        defends = bucket.get("defends") or {}
        rows = []
        if isinstance(defends, dict):
            for defend_name, defend in defends.items():
                if not isinstance(defend, dict):
                    continue
                copy = dict(defend)
                if not copy.get("name"):
                    copy["name"] = defend_name
                rows.append(copy)
        else:
            rows = [item for item in defends if isinstance(item, dict)]
        out["paiwei"] = {"ranks": [], "defends": rows, "top": _as_int(bucket.get("top"))}
    return out, None


def _finalize(bucket):
    """把合并后的桶变成页面/查询用的任务结构（补名次、覆盖率、排序）。"""
    kind = bucket["kind"]
    top = bucket["top"] if bucket["top"] else default_top(kind)
    top = int(top)
    ranks = []
    for rank in sorted(bucket["rank_index"]):
        ranks.append(bucket["rank_index"][rank])
    defends = list(bucket["defend_index"].values())
    for defend in defends:
        # 统一补齐字段：合并文件里可能整键缺失；前端与排名逻辑都按「rank 为 None = 没名次」处理
        defend.setdefault("rank", None)
        defend.setdefault("rank_source", None)
        if kind == "paiwei":
            # 排位守阵才有防御之力；竞技场守阵不加这个键（区分「没有这个概念」与「旧数据缺记录」）
            defend.setdefault("buff_id", None)
    # 没名次的守阵按玩家名回榜单里找（点击顺序还原的榜单也算）。
    # 实抓的 16_24_O 里 `username` 是数字 UID、昵称在 `nick_name`（名片串末段同昵称），都要能对上。
    rank_by_name = {}
    for entry in ranks:
        rank = _as_int(entry.get("rank"))
        if rank is None:
            continue
        for key in ("username", "nick_name"):
            value = entry.get(key)
            if isinstance(value, str) and value:
                rank_by_name.setdefault(value, rank)
        card = entry.get("nick_name_card")
        if isinstance(card, str) and card:
            tail = card.rsplit("@", 1)[-1]
            if tail:
                rank_by_name.setdefault(tail, rank)
    for defend in defends:
        if defend.get("rank") is not None:
            continue
        name = defend.get("name")
        rank = rank_by_name.get(name) if isinstance(name, str) else None
        if rank is not None:
            defend["rank"] = rank
            defend["rank_source"] = "rank_list"
    ranked = sorted([item for item in defends if item.get("rank") is not None],
                    key=lambda item: int(item["rank"]))
    unranked = [item for item in defends if item.get("rank") is None]
    defends = ranked + unranked
    got_ranks = sorted(set(int(item["rank"]) for item in ranked))
    missing = [rank for rank in range(1, top + 1) if rank not in got_ranks]
    coverage = {"top": top, "got": len(got_ranks), "missing": missing,
                "rank_linked": sum(1 for item in defends if item.get("rank_source") == "rank_list")}
    task = dict(bucket)
    task.pop("rank_index", None)
    task.pop("defend_index", None)
    task.pop("tops", None)
    task.update({"top": top, "ranks": ranks, "defends": defends,
                 "coverage": coverage, "sources": sorted(bucket["sources"])})
    return task


#: `load` 的进程内记忆化缓存：键 = `(目录, 文件名过滤, 文件签名)`。
#:
#: REC-4-1（2026-12-05）：推荐链路会**解析两次** capture/（`recommend.select_opponent` 一次、
#: `candidates.capture_templates` 一次），每次都要重新读盘 + 合并 184 条守阵。这里按
#: `(目录路径, 文件名, 每个文件的 name+size+mtime 签名)` 做一次轻量记忆化：文件没变就复用，
#: 采集文件更新（重跑抓取）后签名变化会自动失效，不会读到旧数据。
#: 返回的是**同一份对象的浅拷贝**（顶层 dict 新对象、`tasks`/`files` 共用），调用方只读不写。
_LOAD_CACHE = {}
_LOAD_CACHE_MAX = 8


def clear_load_cache():
    """清空 `load` 的记忆化缓存（采集目录内容变化后由测试/工具调用）。"""
    _LOAD_CACHE.clear()


def _load_signature(found):
    """采集文件清单 → 可比对的签名（名字 + 大小 + mtime；顺序按名字排，与扫描顺序无关）。"""
    parts = []
    for entry in sorted(found.get("files") or (), key=lambda item: str(item.get("name"))):
        parts.append("%s|%s|%s|%s" % (entry.get("name"), entry.get("size"),
                                      entry.get("mtime"), entry.get("format")))
    return tuple(parts)


def load(capture_dir, name=None, use_cache=True):
    """读 capture 目录下全部（或指定）采集文件并合并成 7 个任务。

    `name` 为空 = 合并全部；否则只读该文件（显示名 `capture/xxx.json`，或相对 capture/ 的路径）。
    返回 `{"capture_dir", "files", "tasks", "warnings"}`；`tasks` 固定 7 项（按 TASKS 顺序）。

    `use_cache=True`（默认）时按文件签名复用上次解析结果（见 `_LOAD_CACHE`）；文件有增删改
    时签名变化会自动重新解析。需要一份全新对象时传 `use_cache=False`。
    """
    directory = os.path.abspath(capture_dir)
    found = discover(directory)
    cache_key = (directory, str(name), _load_signature(found))
    if use_cache:
        cached = _LOAD_CACHE.get(cache_key)
        if cached is not None:
            return dict(cached)
    warnings = list(found["warnings"])
    if name is None:
        targets = list(found["files"])
    else:
        normalized = str(name).replace("\\", "/")
        parts = [part for part in normalized.split("/") if part not in ("", ".")]
        if not parts or ".." in parts:
            raise ArenaPathError("采集文件路径不合法（不允许 ..）：%s" % name)
        if parts and parts[0] == "capture":
            parts = parts[1:]
        wanted = "capture/" + "/".join(parts)
        targets = [entry for entry in found["files"] if entry["name"] == wanted]
        if not targets:
            raise KeyError(wanted)

    buckets = dict((spec["key"], _new_bucket(spec)) for spec in TASKS)
    for entry in targets:
        if entry["error"] or entry["format"] == "unknown":
            continue
        try:
            with open(os.path.join(directory, *entry["name"].split("/")[1:]), "r",
                      encoding="utf-8") as stream:
                data = json.load(stream)
        except (OSError, ValueError) as exc:
            warnings.append("跳过 %s：%s" % (entry["name"], exc))
            continue
        if entry["format"] == "rank-data":
            normalized_tasks, warning = _normalize_rank_data(data, entry["name"])
        else:
            normalized_tasks, warning = _normalize_merged(data, entry["name"])
        if warning:
            warnings.append(warning)
        for key, part in normalized_tasks.items():
            if key not in buckets:
                continue
            bucket = buckets[key]
            if entry["name"] not in bucket["sources"]:
                bucket["sources"].append(entry["name"])
            top = part.get("top")
            bucket["tops"].append(int(top) if top else default_top(bucket["kind"]))
            if top:
                # 同一任务的多份采集：目标人数取最大值（试点 top5 不覆盖全量 top50）
                bucket["top"] = max(int(bucket["top"] or 0), int(top))
            _merge_rank_entries(bucket, part.get("ranks"), entry["name"], top)
            _merge_defends(bucket, part.get("defends"), entry["name"], warnings)
    tasks = [_finalize(buckets[spec["key"]]) for spec in TASKS]
    result = {"capture_dir": directory, "files": found["files"], "tasks": tasks,
              "warnings": warnings}
    if use_cache:
        if len(_LOAD_CACHE) >= _LOAD_CACHE_MAX:
            _LOAD_CACHE.pop(next(iter(_LOAD_CACHE)), None)
        _LOAD_CACHE[cache_key] = dict(result)
    return result


# ---------------------------------------------------------------- 查询 / 详情

def task_summary(data, task_key):
    """任务的轻量摘要（`/api/arena/index` 用）；未知任务抛 KeyError。"""
    if task_key not in TASK_BY_KEY:
        raise KeyError(task_key)
    task = next(item for item in data["tasks"] if item["key"] == task_key)
    return {"key": task["key"], "name": task["name"], "kind": task["kind"],
            "field": task["field"], "zone": task["zone"], "zone_name": task["zone_name"],
            "scene": task["scene"], "top": task["top"],
            "rank_count": len(task["ranks"]), "defend_count": len(task["defends"]),
            "coverage": task["coverage"]}


def _find_task(data, task_key):
    if task_key not in TASK_BY_KEY:
        raise KeyError(task_key)
    return next(item for item in data["tasks"] if item["key"] == task_key)


def defend(data, task_key, uid=None, name=None):
    """按 uid（优先）或玩家名取一条守阵；没有返回 None。"""
    task = _find_task(data, task_key)
    uid = _as_int(uid)
    for item in task["defends"]:
        if uid is not None:
            if _as_int(item.get("uid")) == uid:
                return item
        elif isinstance(name, str) and name:
            if item.get("name") == name:
                return item
    return None


def defend_summary(item, kind=None):
    """守阵摘要（`/api/arena/task` 的 defends 列表用，不带原始 pets/raw）。

    `kind` 为 `"paiwei"` 时带排位防御之力 `buff_id`（值可为 None）；竞技场守阵不加这个键。
    """
    formation = item.get("formation") or {}
    power = _as_int(formation.get("zdl"))
    if power is None:
        power = _as_int(item.get("power"))
    summary = {"uid": _as_int(item.get("uid")), "name": item.get("name") or "",
               "rank": _as_int(item.get("rank")), "rank_source": item.get("rank_source"),
               "speed": _as_int(item.get("speed")), "power": power,
               "pets_count": len(item.get("pets") or []), "file": item.get("file")}
    if kind == "paiwei":
        summary["buff_id"] = _as_int(item.get("buff_id"))
    return summary


def task_view(data, task_key):
    """`/api/arena/task` 的返回体：任务摘要 + 榜单 + 守阵摘要列表。"""
    task = _find_task(data, task_key)
    return {"task": task_summary(data, task_key),
            "ranks": task["ranks"],
            "defends": [defend_summary(item, task["kind"]) for item in task["defends"]]}


def missing_ranks_text(coverage):
    """「缺少名次 …」的人读文案（找不到守阵时给用户看）。"""
    missing = list(coverage.get("missing") or [])
    top = coverage.get("top") or 0
    got = coverage.get("got") or 0
    if not missing:
        return "已抓到全部 %d 名" % top
    shown = "、".join(str(rank) for rank in missing[:20])
    if len(missing) > 20:
        shown += " 等 %d 个" % len(missing)
    return "缺少名次 %s（已抓到 %d/%d）" % (shown, got, top)


def element_skill_id(tsd):
    """从 `cf.tsd`（如 `507396&12:0$` / `$507560&1317:0`）取第一个技能号；取不到返回 None。"""
    if not isinstance(tsd, str):
        return None
    for segment in tsd.split("$"):
        segment = segment.strip()
        if not segment:
            continue
        head = segment.split("&", 1)[0].strip()
        try:
            return int(head)
        except ValueError:
            return None
    return None


def formation_of(defend):
    """守阵 → (轻量阵型, {raceId: 显示名}, warnings)。

    轻量阵型与 `lineup_from_opponent` 的 `formation` 完全同形（只含 `ps`/`sc`）：
    契约/召唤精灵占自己的格子，同格附属（`cepi`）挂在主人条目上 `{"a": {...}, "ar": 2}`。
    前端棋盘只依赖它 + `names`，**不加载官方资源**。
    """
    warnings = []
    formation_cf = defend.get("formation") or {}
    pets = [record for record in (defend.get("pets") or []) if isinstance(record, dict)]
    by_id = {}
    for record in pets:
        instance_id = _as_int(record.get("id"))
        if instance_id is not None:
            by_id[instance_id] = record
    names = {}
    for record in pets:
        race = _as_int(record.get("r"))
        display = record.get("n")
        if race is not None and isinstance(display, str) and display:
            names.setdefault(str(race), display)

    sc = {}
    hero = _positive(formation_cf.get("hs"))
    psychic = _positive(formation_cf.get("pcs"))
    if hero is not None:
        sc["h"] = {"i": hero}
    if psychic is not None:
        sc["p"] = {"i": psychic}

    ids = _split_ids(formation_cf.get("ps"))
    if ids is None:
        warnings.append("守阵站位 ps 不是 9 项（%r），棋盘无法还原" % (formation_cf.get("ps"),))
        return {"ps": [], "sc": sc}, names, warnings
    entries = {}
    board = []
    for slot, instance_id in enumerate(ids):
        if not instance_id:
            continue
        record = by_id.get(instance_id)
        if record is None:
            warnings.append("守阵 %d 号格的精灵记录 %d 不在消息里，已跳过" % (slot, instance_id))
            continue
        race = _as_int(record.get("r"))
        if race is None:
            warnings.append("守阵 %d 号格的精灵记录 %d 没有种族号，已跳过" % (slot, instance_id))
            continue
        entries[instance_id] = {"p": slot, "r": race}
        board.append(instance_id)
    for instance_id in board:
        record = by_id.get(instance_id) or {}
        companion_id = _positive(record.get("cepi"))
        if companion_id is None:
            continue
        companion = by_id.get(companion_id)
        if companion is None:
            warnings.append("精灵 %d 的同格附属记录 %d 不在消息里" % (instance_id, companion_id))
            continue
        race = _as_int(companion.get("r"))
        if race is None:
            warnings.append("精灵 %d 的同格附属记录 %d 没有种族号" % (instance_id, companion_id))
            continue
        entries[instance_id].update({"ar": 2, "a": {"p": entries[instance_id]["p"], "r": race}})
    formation = {"ps": [entries[instance_id] for instance_id in board], "sc": sc}
    return formation, names, warnings


def _game_race_of(record, slot, warnings, base_of, skin, name=None):
    """精灵记录 → 官方对象的 `(r, f)`：保留皮肤时 `r` 原值、`f` 取 faceId（与 r 相同就省）。"""
    race = _as_int(record.get("r"))
    if race is None:
        warnings.append("守阵 %s的精灵记录 %s 没有种族号，已跳过" % (slot, name or record.get("id")))
        return None, None
    if skin:
        face = _as_int(record.get("fr"))
        return race, face if face is not None and face > 0 and face != race else None
    return _as_int(base_of(race)), None


def _game_companion_slot(ids, by_id, instance_id):
    """同格附属的实例号 → 它主人的格子；不在任何一只的 `cepi` 里返回 None。"""
    for slot, board_id in enumerate(ids):
        if not board_id:
            continue
        record = by_id.get(board_id) or {}
        if _positive(record.get("cepi")) == instance_id:
            return slot
    return None


def game_formation_of(defend, skin=True, base_of=None):
    """守阵原始数据 → (官方阵型对象, warnings)。

    直接从 `cf`（`ps`/`id`/`addpi`/`hs`/`pcs`/`tsd`）与 `cl` 记录生成游戏能导入的对象，
    **不经过 `formation_of`**（那是给棋盘与 `pvp_input` 用的形状，两者互不影响）。
    按官方规则：契约/召唤精灵只写在召唤者的 `a` 里（`ar=1`、`a.p` 是它自己的格子），
    同格附属（`cepi`）写成 `ar=2` 且 `a.p` 与主人同格；两者都有时只写召唤。

    `skin=False` 时 `r` 换成本体（需要 `base_of`：raceId → 本体 raceId 的函数）并且不写 `f`；
    本体按图鉴 `groupRaceId` 链走到根。
    """
    from aoqi_client.formation_code import game_encode, game_parse
    from aoqi_sim.inputs import _parse_transform_segments

    if not skin and base_of is None:
        raise ValueError("skin=False 需要传入 base_of（raceId → 本体 raceId 的函数）")
    warnings = []
    formation_cf = defend.get("formation") or {}
    records = [record for record in (defend.get("pets") or []) if isinstance(record, dict)]
    by_id = {}
    for record in records:
        instance_id = _as_int(record.get("id"))
        if instance_id is not None:
            by_id[instance_id] = record

    ids = _split_ids(formation_cf.get("ps"))
    if ids is None:
        warnings.append("守阵站位 ps 不是 9 项（%r），按全部空格处理" % (formation_cf.get("ps"),))
        ids = [None] * 9
    # 排位赛守阵用 -1 表示空格（与 0 相同），不是缺失的精灵记录
    ids = [instance_id if instance_id is not None and instance_id > 0 else None for instance_id in ids]
    on_board = [instance_id for instance_id in ids if instance_id]
    # 「被召唤的实例」= 任何一条站位精灵记录的 sepi 指向的正数实例号
    summoned = set()
    for instance_id in on_board:
        linked = _positive((by_id.get(instance_id) or {}).get("sepi"))
        if linked is not None:
            summoned.add(linked)

    pets = []
    for slot, instance_id in enumerate(ids):
        if not instance_id or instance_id in summoned:
            continue                # 空格、以及被召唤精灵（它只出现在召唤者的 a 里）
        record = by_id.get(instance_id)
        if record is None:
            warnings.append("守阵 %d 号格的精灵记录 %d 不在消息里，已跳过" % (slot, instance_id))
            continue
        race, face = _game_race_of(record, "%d 号格" % slot, warnings, base_of, skin, instance_id)
        if race is None:
            continue
        entry = {"p": slot, "r": race}
        if face is not None:
            entry["f"] = face
        contract = _positive(record.get("sepi"))
        companion = _positive(record.get("cepi"))
        # 官方先判召唤（`isSummonedPet`）、再判携带：两者都有时只写召唤
        if contract is not None and companion is not None and contract in ids and contract in by_id:
            warnings.append("精灵 %d 同时有契约/召唤与同格附属记录，按官方规则只导出召唤" % instance_id)
        link_race, link_face = (None, None)
        link_kind = None
        if contract is not None:
            # 契约/召唤精灵实例 → 它在 `cf.ps` 里的下标（它自己占的格子）
            if contract not in ids:
                warnings.append("精灵 %d 的契约/召唤精灵 %d 不在站位上（cf.ps），没有写关联"
                                % (instance_id, contract))
            elif contract not in by_id:
                warnings.append("精灵 %d 的契约/召唤精灵记录 %d 不在消息里，没有写关联"
                                % (instance_id, contract))
            else:
                link_race, link_face = _game_race_of(by_id[contract], "%d 号格的召唤精灵" % slot,
                                                     warnings, base_of, skin, contract)
                if link_race is not None:
                    link_kind = 1
        if link_race is None and companion is not None:
            if companion not in by_id:
                warnings.append("精灵 %d 的同格附属记录 %d 不在消息里，没有写关联" % (instance_id, companion))
            else:
                link_race, link_face = _game_race_of(by_id[companion], "%d 号格的同格附属" % slot,
                                                     warnings, base_of, skin, companion)
                if link_race is not None:
                    link_kind = 2
        if link_race is None:
            pets.append(entry)
            continue
        # 召唤写 `ar=1` 且 `a.p` 是自己占的格子；携带（同格附属）写 `ar=2` 且 `a.p` 与主人同格
        link = {"p": ids.index(contract) if link_kind == 1 else slot, "r": link_race}
        if link_face is not None:
            link["f"] = link_face
        entry["ar"] = link_kind
        entry["a"] = link
        pets.append(entry)

    hero = _positive(formation_cf.get("hs"))
    psychic = _positive(formation_cf.get("pcs"))
    segments = []
    for segment in _parse_transform_segments(formation_cf.get("tsd")):
        skill_id = _as_int(segment.get("skill_id"))
        if skill_id is None:
            warnings.append("守阵 tsd 里的技能号 %r 不是整数，已跳过这一段" % (segment.get("skill_id"),))
            continue
        targets = []
        for record in segment.get("entries") or []:
            key = record.get("key")
            slot = ids.index(key) if key in ids else _game_companion_slot(ids, by_id, key)
            if slot is None:
                warnings.append("守阵 tsd 的技能 %s 指向实例 %s，但它不在守阵里，已丢掉该条目"
                                % (skill_id, record.get("raw_key")))
                continue
            index = _as_int(record.get("index"))
            if index is None:
                warnings.append("守阵 tsd 的技能 %s 条目 %s 没有效果下标，按 0" % (skill_id, record.get("raw_key")))
                index = 0
            targets.append({"p": slot, "i": index})
        segments.append({"s": targets, "i": skill_id})

    formation_id = _as_int(formation_cf.get("id"))
    if formation_id is None:
        warnings.append("守阵没有阵型 id（cf.id），按 17（九宫格）")
        formation_id = 17
    affix = _as_int(formation_cf.get("addpi"))
    if affix is None:
        affix = 0
    obj = {"v": 0, "ps": pets,
           "sc": {"h": {"i": hero or 0}, "p": {"i": psychic or 0}, "ts": {"s": segments}},
           "a": affix, "i": formation_id}
    check = game_parse(game_encode(obj))
    if not check["ok"]:
        warnings.append("阵型代码自检失败：" + "；".join(check["errors"]))
    return obj, warnings


def opponent_of(defend):
    """守阵 → 与 `opponents_from_messages()` 同构的对手消息（`pvp_input` / `lineup_from_opponent` 可直接用）。

    排位守阵带防御之力 `buff_id` 时多一个 `defense_buff`（值可为 None）；竞技场守阵没有这个概念，不加这个键。
    """
    records = {}
    for record in defend.get("pets") or []:
        if not isinstance(record, dict):
            continue
        instance_id = _as_int(record.get("id"))
        if instance_id is None:
            continue
        records[instance_id] = record
    formation = dict(defend.get("formation") or {})
    message = {"uid": _as_int(defend.get("uid")),
               "name": defend.get("name") or "",
               "cf": formation,
               "records": records}
    if "buff_id" in defend:
        # 排位守阵才有 `buff_id`（`arena._finalize` 只给排位任务补这个键），旧数据可能是 None
        message["defense_buff"] = _as_int(defend.get("buff_id"))
    return message


def _pets_of(defend, formation):
    """守阵里的精灵表（按棋盘格顺序，同格附属紧随其后）。"""
    pets = [record for record in (defend.get("pets") or []) if isinstance(record, dict)]
    by_id = {}
    for record in pets:
        instance_id = _as_int(record.get("id"))
        if instance_id is not None:
            by_id[instance_id] = record
    ids = _split_ids((defend.get("formation") or {}).get("ps")) or []
    on_board = [instance_id for instance_id in ids if instance_id]
    contract_ids = set()
    for instance_id in on_board:
        record = by_id.get(instance_id) or {}
        linked = _positive(record.get("sepi"))
        if linked is not None:
            contract_ids.add(linked)
    rows = []
    for slot, instance_id in enumerate(ids):
        if not instance_id:
            continue
        record = by_id.get(instance_id)
        if record is None:
            continue
        rows.append(_pet_row(record, slot, instance_id in contract_ids, None))
    for slot, instance_id in enumerate(ids):
        if not instance_id:
            continue
        record = by_id.get(instance_id) or {}
        companion_id = _positive(record.get("cepi"))
        if companion_id is None or companion_id in on_board:
            continue
        companion = by_id.get(companion_id)
        if companion is None:
            continue
        rows.append(_pet_row(companion, slot, companion_id in contract_ids, slot))
    return rows


def _pet_row(record, slot, contract, companion_to):
    return {"slot": slot,
            "instance_id": _as_int(record.get("id")),
            "race_id": _as_int(record.get("r")),
            "name": record.get("n") or "",
            "level": _as_int(record.get("lv")),
            "power": _as_int(record.get("zdl")),
            "contract": bool(contract),
            "companion_to": companion_to}


# ---------------------------------------------------------------- 出场统计

# 身份口径与 `web/js/arena/data.js` 的 `roleOf` 一致
ROLE_NAMES = ("主精灵", "契约精灵", "同格附属")


def _role_of(pet):
    """一条守阵精灵记录的身份：同格附属 > 契约精灵 > 主精灵。"""
    if pet.get("companion_to") is not None:
        return "同格附属"
    return "契约精灵" if pet.get("contract") else "主精灵"


def appearance_stats(data, task_key=None, base_of=None, names=None):
    """守阵精灵出场次数与出场率（规格 2026-10-18 第 B 节）。

    - `task_key=None` = 全部 7 个任务（同一玩家出现在两个任务里算两份）；未知 key 抛 KeyError；
    - `base_of`：`raceId → 本体 raceId` 的函数（None = 按记录 raceId 原样统计）；
    - `names`：`raceId → 名称` 的函数（None = 用守阵记录里的 `n`）；
    - 「出场」= 出现在某条守阵的精灵记录里：站位上的主精灵、契约/召唤精灵、同格附属
      （与 `_pets_of` 的覆盖范围一致）；**同一条守阵里同一个统计键只记 1 次**（出场率 ≤ 100%）；
    - `roles` 按它在该守阵里的实际身份计（同一条里多个身份都出现就各记 1）；
    - `skins` 只在按本体统计（`base_of` 非空）时给出，列出归并进来的各外观。
    """
    if task_key is None:
        tasks = list(data["tasks"])
    else:
        tasks = [_find_task(data, task_key)]
    entries = {}
    record_names = {}                                   # raceId → 记录里的显示名（第一次出现的）
    total_defends = 0
    total_pets = 0
    for task in tasks:
        for item in task["defends"]:
            total_defends += 1
            formation, _formation_names, _warnings = formation_of(item)
            pets = _pets_of(item, formation)
            total_pets += len(pets)
            keys = set()
            roles = {}
            skins = {}
            for pet in pets:
                race = _as_int(pet.get("race_id"))
                if race is None:
                    continue
                if pet.get("name"):
                    record_names.setdefault(race, pet["name"])
                key = _as_int(base_of(race)) if base_of is not None else race
                if key is None:
                    continue
                keys.add(key)
                roles.setdefault(key, set()).add(_role_of(pet))
                skins.setdefault(race, key)
            for key in keys:
                entry = entries.get(key)
                if entry is None:
                    entry = entries[key] = {"key": key, "count": 0,
                                            "roles": dict((role, 0) for role in ROLE_NAMES),
                                            "skins": {}, "tasks": {}}
                entry["count"] += 1
                for role in roles.get(key, ()):
                    entry["roles"][role] += 1
                entry["tasks"][task["key"]] = entry["tasks"].get(task["key"], 0) + 1
            for race, key in skins.items():
                bucket = entries[key]["skins"]
                bucket[race] = bucket.get(race, 0) + 1

    rows = []
    for entry in entries.values():
        name = names(entry["key"]) if names is not None else None
        if not name:
            # 退回「出现过的记录名」（记录里没有名字时用 raceId，不伪造）
            for race in entry["skins"]:
                name = record_names.get(race)
                if name:
                    break
        skins = []
        if base_of is not None:
            for race, count in entry["skins"].items():
                skin_name = record_names.get(race)
                if not skin_name and names is not None:
                    skin_name = names(race)
                skins.append({"race_id": race, "name": skin_name or str(race), "count": count})
            skins.sort(key=lambda row: (-row["count"], row["race_id"]))
        rows.append({"key": entry["key"], "name": name or str(entry["key"]),
                     "count": entry["count"],
                     "rate": (float(entry["count"]) / total_defends) if total_defends else 0.0,
                     "roles": entry["roles"], "skins": skins,
                     "tasks": entry["tasks"] if task_key is None else {}})
    rows.sort(key=lambda row: (-row["count"], row["key"]))
    return {"total_defends": total_defends, "total_pets": total_pets,
            "distinct": len(rows), "rows": rows}


def encode_game_code(defend, skin=True, base_of=None):
    """守阵 → 游戏能导入的阵型代码（`game_formation_of` + `game_encode`）。"""
    from aoqi_client.formation_code import game_encode

    obj, _warnings = game_formation_of(defend, skin=skin, base_of=base_of)
    return game_encode(obj)


def _base_name_text(names, key, race, base, name_of):
    """本体名：优先图鉴里的本体名；查不到就退回记录名，最后用本体 raceId（不伪造）。"""
    name = name_of(base) if name_of is not None else None
    if not name and base == race:
        name = names.get(key)
    if not name:
        # 同一本体在守阵里另有记录（比如本体自己也在阵上）时，用那条的记录名
        name = names.get(str(base)) or names.get(key)
    return name or str(base)


def _base_names(names, pets, base_of, name_of):
    """`names`（键是记录 raceId）→ 本体名；键覆盖原有键与 `pets[].race_id`（规格第 3.1 节）。"""
    keys = list(names)
    for pet in pets:
        race = pet.get("race_id")
        if race is not None:
            keys.append(str(race))
    out = {}
    for key in keys:
        if key in out:
            continue
        race = _as_int(key)
        base = _as_int(base_of(race)) if race is not None else None
        if base is None:
            out[key] = names.get(key) or key
            continue
        out[key] = _base_name_text(names, key, race, base, name_of)
    return out


def _base_pet_rows(pets, names, base_of):
    """精灵表每行的名字换成本体名，并补 `base_race_id`。"""
    rows = []
    for pet in pets:
        row = dict(pet)
        race = _as_int(pet.get("race_id"))
        base = _as_int(base_of(race)) if race is not None else None
        row["base_race_id"] = base
        if base is not None:
            row["name"] = names.get(str(race)) or row.get("name") or ""
        rows.append(row)
    return rows


def item_detail(item, kind="arena", base_of=None, name_of=None):
    """一条守阵条目 → 详情（`/api/arena/defend` 的主体；实时对手快照也复用它）。

    `kind` 是任务种类（`"arena"`/`"paiwei"`）：只有排位任务在 `extra` 里带防御之力 `buff_id`。
    返回 `uid/name/speed/power/formation/names/extra/base_applied/code/pets/warnings`；
    任务信息（`task`/`file`/`rank`）由 `detail()` 另外补上。

    `code` 是**游戏能导入的**阵型代码（`game_formation_of` + `game_encode`）：调用方给了
    `base_of`（raceId → 本体 raceId）时只写精灵本体、不写 `f`，`names` 与 `pets[].name`
    也换成本体名，并返回 `base_applied: True`；没有 `base_of`（官方资源不可用）时照记录原样
    写出，可能含皮肤，`base_applied: False`。`name_of`（raceId → 图鉴名）可以不给。
    """
    from aoqi_client.formation_code import game_encode

    item = item or {}
    formation, names, formation_warnings = formation_of(item)
    formation_cf = item.get("formation") or {}
    warnings = list(formation_warnings)
    base_applied = base_of is not None
    code = None
    try:
        obj, game_warnings = game_formation_of(item, skin=not base_applied, base_of=base_of)
        warnings.extend(game_warnings)
        code = game_encode(obj)
    except Exception as exc:                              # 阵型编码失败只影响「复制代码」，不影响查看
        warnings.append("阵型代码生成失败：%s" % exc)
    pets = _pets_of(item, formation)
    if base_applied:
        names = _base_names(names, pets, base_of, name_of)
        pets = _base_pet_rows(pets, names, base_of)
    # 棋盘的提示与阵型代码的提示可能撞车：按首次出现顺序去重（规矩不变，条数更少）
    warnings = list(OrderedDict.fromkeys(warnings))
    power = _as_int(formation_cf.get("zdl"))
    if power is None:
        power = _as_int(item.get("power"))
    extra = {"affix": _as_int(formation_cf.get("addpi")) or 0,
             "hero_skill": _positive(formation_cf.get("hs")),
             "psychic_skill": _positive(formation_cf.get("pcs")),
             "element_skill_id": element_skill_id(formation_cf.get("tsd")),
             "tsd": formation_cf.get("tsd") if isinstance(formation_cf.get("tsd"), str) else ""}
    if kind == "paiwei":
        # 只有排位守阵才有防御之力（`16_6_2` 的顶层 bi）；竞技场 `extra` 不出现这个键
        extra["defense_buff"] = _as_int(item.get("buff_id"))
    return {
        "uid": _as_int(item.get("uid")),
        "name": item.get("name") or "",
        "speed": _as_int(item.get("speed")),
        "power": power,
        "formation": formation,
        "names": names,
        "extra": extra,
        "base_applied": base_applied,
        "code": code,
        "pets": pets,
        "warnings": warnings,
    }


def detail(data, task_key, uid=None, name=None, base_of=None, name_of=None):
    """`/api/arena/defend` 的详情结构；该玩家没有守阵时返回 None。

    字段与 `item_detail()` 逐项一致，另加任务信息（`task`/`file`/`rank`）。
    """
    item = defend(data, task_key, uid=uid, name=name)
    spec = task_spec(task_key)
    if item is None:
        return None
    out = {"task": {"key": spec["key"], "name": spec["name"], "scene": spec["scene"]},
           "file": item.get("file"),
           "rank": _as_int(item.get("rank"))}
    out.update(item_detail(item, kind=spec["kind"], base_of=base_of, name_of=name_of))
    return out
