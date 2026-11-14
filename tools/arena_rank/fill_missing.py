# -*- coding: utf-8 -*-
"""按已有采集数据补缺失名次：扫描 capture/ → 算缺口 → 后台补点 → 合并成 arena-merged.json。

用法（worktree 根目录）：
    # 只看缺口与点击计划（不抓包、不点击、不需要管理员）
    python tools/arena_rank/fill_missing.py --data capture/ --dry-run

    # 管理员 PowerShell 里真正补漏（抓包 + 后台点击 + 解析 + 合并）
    python tools/arena_rank/fill_missing.py --data capture/

流程：
1. scan：递归读 capture/ 下的 `*-rank-data.json` 与 `*-merged.json`
   （内存采集、试点、全量、上一次补漏的合并结果都算）；读不了/结构不认识就中文警告并跳过；
2. merge_results：按 mem_merge.py 的口径合并守阵（按玩家名去重、rank 非空优先、
   `rank_source == "rank_list"` 优先、top 取各来源最大值），守阵缺名次时按玩家名去榜单里找回；
3. gaps：7 个固定任务（经典/传奇各 3 战区 + 排位赛）各自「已抓 N/top、缺哪些名次」；
4. `--dry-run` 到此为止；真正运行则对每个有缺口的任务：抓包 + 只点缺的名次 + 解析 + 挂名次，
   写 `capture/fill-<YYYYMMDD-HHMMSS>-<task>.json`；
5. build_merged：把所有来源（含本次补漏）写成 `capture/arena-merged.json`，格式与
   `mem_merge.merge` 的输出完全一致，页面（`#/arena`）直接读它。

口径说明：
- 数据来源只认文件名后缀（不读 `raw-messages/` 里的逐条消息，也不把补漏单写成 rank-data 后缀，
  它的内容已经并进 arena-merged.json）；
- 任务归属优先看文件里的 `job`，没有 `job` 的旧数据按文件名猜（classic/legend + zoneN、paiwei），
  猜不出就跳过并警告；
- 补漏只点缺的名次，不改点击坐标、不改状态指纹（与 sweep.py 一致）。
"""
import argparse
import datetime
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    from arena_rank import capture, parse, rank_capture, sweep
except ImportError:  # 从 tools/arena_rank 目录直接运行
    import capture  # type: ignore
    import parse  # type: ignore
    import rank_capture  # type: ignore
    import sweep  # type: ignore


# 7 个固定任务（设计稿 3.1 节）：key / 名称 / 模式 / 阵营 / 战区 / 目标人数 / 写进 job 的名字
TASKS = [
    {"key": "classic-zone1", "name": "经典·战区1（希望）", "mode": "arena",
     "field": "classic", "zone": 1, "top": 50, "job_name": "竞技场-经典-战区1"},
    {"key": "classic-zone2", "name": "经典·战区2（终湮）", "mode": "arena",
     "field": "classic", "zone": 2, "top": 50, "job_name": "竞技场-经典-战区2"},
    {"key": "classic-zone3", "name": "经典·战区3（归墟）", "mode": "arena",
     "field": "classic", "zone": 3, "top": 50, "job_name": "竞技场-经典-战区3"},
    {"key": "legend-zone1", "name": "传奇·战区1（未来）", "mode": "arena",
     "field": "legend", "zone": 1, "top": 50, "job_name": "竞技场-传奇-战区1"},
    {"key": "legend-zone2", "name": "传奇·战区2（造化）", "mode": "arena",
     "field": "legend", "zone": 2, "top": 50, "job_name": "竞技场-传奇-战区2"},
    {"key": "legend-zone3", "name": "传奇·战区3（誓约）", "mode": "arena",
     "field": "legend", "zone": 3, "top": 50, "job_name": "竞技场-传奇-战区3"},
    {"key": "paiwei", "name": "排位赛·传说榜", "mode": "paiwei",
     "field": None, "zone": None, "top": 100, "job_name": "排位赛-传说榜"},
]
TASK_BY_KEY = dict((task["key"], task) for task in TASKS)
TASK_KEYS = tuple(task["key"] for task in TASKS)

# 只认这两种后缀的数据文件（`raw-messages/` 里的逐条消息不算，补漏单已经并进合并文件）
RANK_DATA_SUFFIX = "-rank-data.json"
MERGED_SUFFIX = "-merged.json"
SKIP_DIRS = ("raw-messages",)

ZONE_PATTERN = re.compile(r"zone[_-]?([1-9][0-9]*)")


def _as_int(value):
    """能转成整数就转，否则 None（旧数据里名次/战区偶尔是字符串）。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 1. 扫描已有数据
# ---------------------------------------------------------------------------


def discover(data_dir):
    """递归找可读的数据文件（绝对路径列表）；跳过 raw-messages 等逐条消息目录。"""
    found = []
    for current, dirs, files in os.walk(data_dir):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS)
        for name in sorted(files):
            if not name.endswith(".json"):
                continue
            if name.endswith(RANK_DATA_SUFFIX) or name.endswith(MERGED_SUFFIX):
                found.append(os.path.join(current, name))
    return found


def _format_of(data):
    """判断一份 JSON 是 rank-data、合并格式，还是不认识（不认识就只警告、不猜）。"""
    arena = data.get("arena")
    qc = data.get("qc")
    if isinstance(arena, dict) and ("rank_lists" in arena or "defends" in arena):
        return "rank-data"
    if isinstance(qc, dict) and ("rank_lists" in qc or "defends" in qc):
        return "rank-data"
    if isinstance(arena, dict) and arena:
        return "merged"
    paiwei = data.get("paiwei")
    if isinstance(paiwei, dict) and paiwei:
        return "merged"
    return None


def guess_task(filename):
    """没有 job 的旧数据按文件名猜任务归属；猜不出返回 None。

    `mem-arena-classic-zone1-top5-rank-data.json` → classic-zone1
    `mem-paiwei-top8-rank-data.json` → paiwei
    """
    text = os.path.basename(filename or "").lower()
    if "paiwei" in text:
        return "paiwei"
    match = ZONE_PATTERN.search(text)
    if not match:
        return None
    zone = int(match.group(1))
    if zone not in (1, 2, 3):
        return None
    if "classic" in text:
        return "classic-zone%d" % zone
    if "legend" in text:
        return "legend-zone%d" % zone
    return None


def _task_key_from_job(job):
    """从 job 里读任务 key（优先 job.task，其次 mode+field+zone）；不完整返回 None。"""
    if not isinstance(job, dict):
        return None
    key = job.get("task")
    if key in TASK_BY_KEY:
        return key
    if job.get("mode") == "paiwei":
        return "paiwei"
    if job.get("mode") == "arena":
        field = job.get("field")
        zone = _as_int(job.get("zone"))
        if field in ("classic", "legend") and zone in (1, 2, 3):
            return "%s-zone%d" % (field, zone)
    return None


def _rank_entries(section):
    """把 rank_lists 里的条目摊平（只保留有名次的字典）。"""
    entries = []
    for rank_list in section.get("rank_lists") or []:
        if not isinstance(rank_list, dict):
            continue
        for entry in rank_list.get("entries") or []:
            if isinstance(entry, dict) and entry.get("rank") is not None:
                entries.append(dict(entry))
    return entries


def _defend_list(items, warnings, rel):
    """守阵列表：只接受有玩家名的字典；坏条目记中文警告（不静默吞）。"""
    defends = []
    for item in items or []:
        if not isinstance(item, dict):
            warnings.append("%s：跳过一条不是对象的守阵" % rel)
            continue
        if not item.get("name"):
            warnings.append("%s：跳过一条没有玩家名的守阵" % rel)
            continue
        defends.append(dict(item))
    return defends


def _from_rank_data(rel, data, warnings):
    """把一份 rank-data 归到任务上（job 优先、文件名兜底）。"""
    job = data.get("job") if isinstance(data.get("job"), dict) else None
    key = _task_key_from_job(job)
    if key is None and job is not None:
        warnings.append("%s：job 不完整（%s），改按文件名猜任务" % (rel, job))
    if key is None:
        key = guess_task(rel)
    if key is None:
        warnings.append("%s：猜不出属于哪个任务（没有 job，文件名也没有 classic/legend+paiwei/zoneN），跳过"
                        % rel)
        return None
    task = TASK_BY_KEY[key]
    # rank-data 里竞技场在 `arena`、排位赛在 `qc`（parse.extract_from_messages 的结构）
    section_name = "qc" if task["mode"] == "paiwei" else "arena"
    section = data.get(section_name) if isinstance(data.get(section_name), dict) else {}
    payload = {
        "top": _as_int(job.get("top")) if job else None,
        "ranks": _rank_entries(section),
        "defends": _defend_list(section.get("defends"), warnings, rel),
    }
    return {"path": rel, "format": "rank-data", "job": job, "tasks": {key: payload}}


def _merged_payload(bucket, warnings, rel):
    """合并文件里一个任务的 defends（字典按玩家名存，列表也兼容）。"""
    if not isinstance(bucket, dict):
        warnings.append("%s：合并数据里的任务不是对象，跳过" % rel)
        return None
    raw = bucket.get("defends")
    if isinstance(raw, dict):
        defends = []
        for name, defend in raw.items():
            if not isinstance(defend, dict):
                warnings.append("%s：跳过玩家 %s 的守阵（不是对象）" % (rel, name))
                continue
            item = dict(defend)
            item.setdefault("name", name)
            if item.get("name"):
                defends.append(item)
    elif isinstance(raw, list):
        defends = _defend_list(raw, warnings, rel)
    else:
        defends = []
    return {"top": _as_int(bucket.get("top")), "ranks": [], "defends": defends}


def _from_merged(rel, data, warnings):
    """把一份合并格式（mem-merged.json / arena-merged.json）拆回 7 个任务。"""
    tasks = {}
    arena = data.get("arena")
    if isinstance(arena, dict):
        for key, bucket in arena.items():
            task = TASK_BY_KEY.get(key)
            if task is None or task["mode"] != "arena":
                warnings.append("%s：跳过不认识的竞技场任务 %s" % (rel, key))
                continue
            payload = _merged_payload(bucket, warnings, rel)
            if payload is not None:
                tasks[key] = payload
    paiwei_data = data.get("paiwei")
    if isinstance(paiwei_data, dict) and paiwei_data:
        bucket = paiwei_data.get("paiwei")
        if not isinstance(bucket, dict):
            candidates = [item for item in paiwei_data.values()
                          if isinstance(item, dict) and "defends" in item]
            bucket = candidates[0] if candidates else None
            if bucket is not None:
                warnings.append("%s：排位赛任务名不是 paiwei，已按第一条读取" % rel)
        if bucket is not None:
            payload = _merged_payload(bucket, warnings, rel)
            if payload is not None:
                tasks["paiwei"] = payload
    if not tasks:
        warnings.append("%s：没有可用的任务数据，跳过" % rel)
        return None
    return {"path": rel, "format": "merged", "job": None, "tasks": tasks}


def scan(data_dir):
    """递归扫描已有数据；返回 (来源列表, 警告列表)。

    来源结构：{"path": 相对 data_dir 的路径, "format": "rank-data"/"merged", "job": dict|None,
               "tasks": {task_key: {"top": int|None, "ranks": [榜单条目], "defends": [守阵]}}}
    """
    sources = []
    warnings = []
    if not os.path.isdir(data_dir):
        warnings.append("数据目录不存在：%s" % data_dir)
        return sources, warnings
    for path in discover(data_dir):
        rel = os.path.relpath(path, data_dir)
        try:
            with open(path, "r", encoding="utf-8") as stream:
                data = json.load(stream)
        except (OSError, ValueError) as exc:
            warnings.append("跳过 %s：读不了（%s）" % (rel, exc))
            continue
        if not isinstance(data, dict):
            warnings.append("跳过 %s：顶层不是 JSON 对象" % rel)
            continue
        fmt = _format_of(data)
        if fmt == "rank-data":
            item = _from_rank_data(rel, data, warnings)
        elif fmt == "merged":
            item = _from_merged(rel, data, warnings)
        else:
            warnings.append("跳过 %s：结构不认识（既不是 rank-data 也不是合并格式）" % rel)
            continue
        if item is not None and item.get("tasks"):
            sources.append(item)
    return sources, warnings


# ---------------------------------------------------------------------------
# 2. 合并（口径与 mem_merge.py 一致）
# ---------------------------------------------------------------------------


def _entry_score(entry):
    """榜单条目完整度：非空字段多者优先，synthetic（点击顺序还原）最次。"""
    keys = ("username", "nick_name", "ever_max_zdl", "score", "win_rate", "tier")
    filled = sum(1 for key in keys if entry.get(key) not in (None, "", 0))
    return (0 if entry.get("synthetic") else 1, filled)


def _merge_defend(defends, defend):
    """同一条守阵只在「名次从空变有」或「来源从点击顺序变排行榜」时替换（与 mem_merge 一致）。

    选中的版本可能是不带防御之力的旧数据：`buff_id` 缺失时把被淘汰那份带过来（不改输入）。
    """
    name = defend.get("name")
    current = defends.get(name)
    if (current is None
            or (current.get("rank") is None and defend.get("rank") is not None)
            or (defend.get("rank_source") == "rank_list"
                and current.get("rank_source") != "rank_list")):
        defends[name] = parse.carry_buff_id(defend, current)[0]
    else:
        defends[name] = parse.carry_buff_id(current, defend)[0]


def _recover_ranks(bucket):
    """守阵 rank 为空时按玩家名去榜单里找回名次（设计稿 3.2 节）。"""
    rank_map = {}
    for rank in sorted(bucket["ranks"]):
        entry = bucket["ranks"][rank]
        for key in ("username", "nick_name", "nick_name_card"):
            if entry.get(key):
                rank_map.setdefault(entry[key], rank)
    for name, defend in bucket["defends"].items():
        if defend.get("rank") is not None:
            continue
        rank = rank_map.get(name)
        if rank is not None:
            defend["rank"] = int(rank)
            defend["rank_source"] = "rank_list"


def merge_results(sources):
    """按任务合并多份来源；返回 {task_key: {top, defends, ranks, sources}}。"""
    merged = {}
    # 第一遍：任务出现与 top 最大值（榜单条目要按最终的 top 截断）
    for source in sources:
        for key, payload in (source.get("tasks") or {}).items():
            task = TASK_BY_KEY.get(key)
            if task is None:
                continue
            bucket = merged.setdefault(key, {"top": None, "defends": {}, "ranks": {},
                                             "sources": []})
            if source.get("path") not in bucket["sources"]:
                bucket["sources"].append(source.get("path"))
            top = _as_int(payload.get("top"))
            if top:
                bucket["top"] = max(int(bucket["top"] or 0), top)
    # 第二遍：榜单按名次、守阵按玩家名合并
    for source in sources:
        for key, payload in (source.get("tasks") or {}).items():
            bucket = merged.get(key)
            if bucket is None:
                continue
            task = TASK_BY_KEY[key]
            limit = int(bucket.get("top") or task["top"])
            for entry in payload.get("ranks") or []:
                rank = _as_int(entry.get("rank"))
                if rank is None or rank < 1 or rank > limit:
                    continue
                current = bucket["ranks"].get(rank)
                if current is None or _entry_score(entry) > _entry_score(current):
                    bucket["ranks"][rank] = dict(entry)
            for defend in payload.get("defends") or []:
                if not defend.get("name"):
                    continue
                _merge_defend(bucket["defends"], dict(defend))
    for bucket in merged.values():
        _recover_ranks(bucket)
    return merged


# ---------------------------------------------------------------------------
# 3. 缺口 / 点击计划 / 覆盖报告
# ---------------------------------------------------------------------------


def gaps(merged):
    """7 个固定任务各自的覆盖与缺口（没有数据的任务按默认 top 列全缺）。"""
    result = []
    for task in TASKS:
        bucket = merged.get(task["key"]) or {}
        top = int(_as_int(bucket.get("top")) or task["top"])
        defends = bucket.get("defends") or {}
        have = sorted(set(rank for rank in
                          (_as_int(defend.get("rank")) for defend in defends.values())
                          if rank is not None and 1 <= rank <= top))
        missing = [rank for rank in range(1, top + 1) if rank not in have]
        result.append({
            "key": task["key"], "name": task["name"], "mode": task["mode"],
            "field": task["field"], "zone": task["zone"],
            "top": top, "have": have, "missing": missing, "defends": defends,
        })
    return result


def clickable_missing(gap):
    """把缺口分成「能补的」和「被客户端 bug 挡住的」名次。

    竞技场「更多排名」第 2 页起点「查看守阵」仍打开第 1 页玩家（2026-10-18 实测），
    所以竞技场第 15 名以后暂时补不了；排位赛不受影响。
    """
    missing = list(gap["missing"])
    if gap["mode"] != "arena":
        return missing, []
    ok = [rank for rank in missing if rank <= sweep.ARENA_CLICKABLE_MAX_RANK]
    blocked = [rank for rank in missing if rank > sweep.ARENA_CLICKABLE_MAX_RANK]
    return ok, blocked


def plan_for(gap, log=None):
    """按缺口生成补漏点击计划（只点缺的名次）。"""
    missing, blocked = clickable_missing(gap)
    if blocked and log:
        log("竞技场「更多排名」有客户端 bug（第 2 页起点「查看守阵」打开第 1 页玩家），"
            "第 %s 名暂时补不了，等游戏修复后重跑；本次只补 %d 条。"
            % (format_ranks(blocked), len(missing)))
    if not missing:
        return []
    if gap["mode"] == "arena":
        return sweep.plan_arena_ranks(gap["field"], gap["zone"], missing)
    return sweep.plan_paiwei_ranks(missing)


def click_count(gap):
    """补这个任务要点击多少次（只生成计划，不碰窗口、不抓包）。"""
    return sweep.count_clicks(plan_for(gap))


def format_ranks(ranks):
    """把名次列表压成「1~3, 5, 7~9」形式，便于一行打印。"""
    ranks = sorted(set(int(rank) for rank in ranks))
    parts = []
    start = prev = None
    for rank in ranks:
        if start is None:
            start = prev = rank
            continue
        if rank == prev + 1:
            prev = rank
            continue
        parts.append("%d" % start if start == prev else "%d~%d" % (start, prev))
        start = prev = rank
    if start is not None:
        parts.append("%d" % start if start == prev else "%d~%d" % (start, prev))
    return ", ".join(parts)


def report(gaps_list, counts=None):
    """覆盖报告（中文行列表）；counts 是 {任务 key: 点击次数}，不给就不打印计划。"""
    counts = counts or {}
    lines = ["== 排行榜守阵覆盖（%d 个任务）==" % len(gaps_list)]
    total_have = 0
    total_top = 0
    total_missing = 0
    for gap in gaps_list:
        total_have += len(gap["have"])
        total_top += gap["top"]
        total_missing += len(gap["missing"])
        if not gap["missing"]:
            lines.append("%s：已抓 %d/%d，完整"
                         % (gap["name"], len(gap["have"]), gap["top"]))
            continue
        text = ("%s：已抓 %d/%d，缺名次 %s"
                % (gap["name"], len(gap["have"]), gap["top"], format_ranks(gap["missing"])))
        if gap["key"] in counts:
            if counts[gap["key"]]:
                text += "，将执行 %d 次点击" % counts[gap["key"]]
            else:
                text += "（剩余名次被客户端 bug 挡住，暂不补）"
        lines.append(text)
    lines.append("合计：覆盖 %d/%d 条守阵，缺 %d 条" % (total_have, total_top, total_missing))
    return lines


# ---------------------------------------------------------------------------
# 4. 合并文件（与 mem_merge.merge 输出完全一致）
# ---------------------------------------------------------------------------


def build_merged(merged):
    """写成 mem_merge.merge 的合并结构（页面 `#/arena` 直接读这个文件）。"""
    out = {"arena": {}, "paiwei": {}}
    for key in sorted(merged):
        task = TASK_BY_KEY.get(key)
        if task is None:
            continue
        bucket = merged[key]
        top = int(_as_int(bucket.get("top")) or task["top"])
        if task["mode"] == "paiwei":
            out["paiwei"][key] = {"top": top, "defends": dict(bucket["defends"])}
        else:
            out["arena"][key] = {"field": task["field"], "zone": task["zone"],
                                 "top": top, "defends": dict(bucket["defends"])}
    return out


# ---------------------------------------------------------------------------
# 5. 补漏运行（管理员）：抓包 + 只点缺的名次 + 解析 + 挂名次 + 写文件
# ---------------------------------------------------------------------------


def fill_job(gap, ranks=None):
    """补漏结果里写的 job（多带 task 与 ranks，下次合并能直接归任务）。"""
    task = TASK_BY_KEY[gap["key"]]
    return {"name": task["job_name"] + "-补漏", "mode": task["mode"],
            "field": task["field"], "zone": task["zone"], "top": gap["top"],
            "task": gap["key"], "ranks": list(gap["missing"] if ranks is None else ranks)}


def fill_path(out_dir, stamp, key):
    """补漏单路径：`fill-<YYYYMMDD-HHMMSS>-<task>.json`。"""
    return os.path.join(out_dir, "fill-%s-%s.json" % (stamp, key))


def _rank_map(section):
    """排行榜响应里的「玩家名 → 名次」映射（username 优先，其次昵称）。"""
    rank_map = {}
    for rank_list in section.get("rank_lists") or []:
        if not isinstance(rank_list, dict):
            continue
        for entry in rank_list.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            rank = _as_int(entry.get("rank"))
            if rank is None:
                continue
            for key in ("username", "nick_name"):
                if entry.get(key):
                    rank_map.setdefault(entry[key], rank)
    return rank_map


def apply_ranks(result, mode, field, zone, ranks):
    """给本次补漏抓到的守阵挂名次：优先排行榜名字匹配，否则按点击顺序（名次升序）。

    只信「名次在本次点击名单里」的名字匹配：排位赛只翻到第 2 页时 parse 的名次会从 1 开始
    累计（错位），这种不在名单里的名次不能用来挂守阵，退回点击顺序。
    返回 {"rank_list": 名字匹配数, "click_plan": 点击顺序兜底数, "unranked": 没挂上的条数}。
    """
    ranks = sorted(set(int(rank) for rank in ranks))
    rank_set = set(ranks)
    section_name = "arena" if mode == "arena" else "qc"
    section = result.get(section_name) or {}
    defends = [item for item in section.get("defends") or [] if isinstance(item, dict)]
    defends.sort(key=lambda item: _as_int(item.get("order")) or 0)
    rank_map = _rank_map(section)
    stats = {"rank_list": 0, "click_plan": 0, "unranked": 0}
    used = set()
    for defend in defends:
        rank = rank_map.get(defend.get("name"))
        if rank is None or int(rank) not in rank_set:
            continue
        defend["rank"] = int(rank)
        defend["rank_source"] = "rank_list"
        used.add(int(rank))
        stats["rank_list"] += 1
    available = [rank for rank in ranks if rank not in used]
    index = 0
    for defend in defends:
        if defend.get("rank") is not None:
            continue
        if index >= len(available):
            stats["unranked"] += 1
            continue
        defend["rank"] = int(available[index])
        defend["rank_source"] = "click_plan"
        index += 1
        stats["click_plan"] += 1
    for defend in defends:
        defend["mode"] = mode
        if mode == "arena":
            defend["field"] = field
            defend["zone"] = zone
    section["defends"] = defends
    return stats


def run_fill(gaps_list, data_dir, ports, out_dir=None, log=print, assume_lobby=False,
             title=None, foreground=False):
    """逐个有缺口的任务抓包补点、解析、写 fill-<时间>-<task>.json；返回 (来源列表, 警告)。"""
    out_dir = out_dir or data_dir
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    written = []
    warnings = []
    extra_kwargs = {}
    if title:
        extra_kwargs["title"] = title
    if foreground:
        extra_kwargs["foreground"] = True
    for gap in gaps_list:
        if not gap["missing"]:
            continue
        missing, blocked = clickable_missing(gap)
        if not missing:
            log("\n== 补 %s：缺 %d 条，但全部被竞技场「更多排名」客户端 bug 挡住（第 %s 名），跳过 =="
                % (gap["name"], len(gap["missing"]), format_ranks(blocked)))
            continue
        plan = plan_for(gap, log=log)
        log("\n== 补 %s：缺 %d 条（%s），计划点击 %d 次 =="
            % (gap["name"], len(gap["missing"]), format_ranks(gap["missing"]),
               sweep.count_clicks(plan)))
        if not sweep.ensure_lobby(log=log, timeout=60, **extra_kwargs):
            log("  清场回大厅失败，跳过 %s" % gap["name"])
            continue
        etl, pcap = capture.default_paths(out_dir)
        capture.start_capture(etl, ports)
        try:
            executed, failures = sweep.run_plan(plan, log=log, assume_lobby=assume_lobby,
                                                **extra_kwargs)
        finally:
            pcap = capture.stop_capture(etl, pcap)
        log("  %s：点击 %d 次、状态校验失败 %d 次，抓包 %s"
            % (gap["name"], executed, failures, pcap))
        if not os.path.exists(pcap) or os.path.getsize(pcap) <= 0:
            log("  抓包为空，跳过 %s" % gap["name"])
            continue
        messages, decode_warnings, incomplete = parse.decode_pcap(pcap, ports)
        if incomplete:
            log("  警告：抓包不完整（%s），结果可能缺数据" % incomplete)
        job = fill_job(gap, ranks=missing)
        result = rank_capture.build_result(messages, pcap, ports, incomplete=incomplete,
                                           warnings=decode_warnings, job=job)
        rank_capture.dedupe_defends(result)
        stats = apply_ranks(result, gap["mode"], gap["field"], gap["zone"], missing)
        log("  名次来源：排行榜名字匹配 %d 条，点击顺序兜底 %d 条，没挂上 %d 条"
            % (stats["rank_list"], stats["click_plan"], stats["unranked"]))
        path = fill_path(out_dir, stamp, gap["key"])
        rank_capture.write_result(path, result)
        log("  写出 %s" % path)
        source = _from_rank_data(os.path.relpath(path, data_dir), result, warnings)
        if source is not None:
            written.append(source)
    return written, warnings


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="按已有采集数据补缺失名次，并合并成 arena-merged.json")
    parser.add_argument("--data", default="capture/",
                        help="已有数据目录（递归找 *-rank-data.json / *-merged.json）")
    parser.add_argument("--out", default=None, help="补漏结果与合并文件的输出目录（默认与 --data 相同）")
    parser.add_argument("--ports", default="8000,8001", help="游戏服务器端口，逗号分隔")
    parser.add_argument("--dry-run", action="store_true",
                        help="只打印缺口与点击计划，不抓包、不点击、不需要管理员")
    parser.add_argument("--start-delay", type=int, default=5,
                        help="管理员运行时倒计时多少秒开始")
    parser.add_argument("--assume-lobby", action="store_true",
                        help="大厅指纹判不出来时仍继续（只告警；确认游戏就在大厅、只是换了活动图时用）")
    parser.add_argument("--title", default=None, help="游戏窗口标题子串（缺省自动识别 My/Air 奥奇）")
    parser.add_argument("--foreground", action="store_true", help="改用前台真鼠点击")
    args = parser.parse_args(argv)
    data_dir = args.data
    out_dir = args.out or data_dir

    sources, warnings = scan(data_dir)
    for warning in warnings:
        print("警告：%s" % warning)
    print("读取 %d 份采集数据（%d 条警告）" % (len(sources), len(warnings)))
    merged = merge_results(sources)
    gap_list = gaps(merged)
    counts = {}
    for gap in gap_list:
        if not gap["missing"]:
            continue
        try:
            counts[gap["key"]] = click_count(gap)
        except ValueError as exc:
            print("警告：%s 的点击计划生成失败（%s）" % (gap["name"], exc))
    for line in report(gap_list, counts):
        print(line)

    blocked_arena = []
    for gap in gap_list:
        _ok, blocked = clickable_missing(gap)
        if blocked:
            blocked_arena.append((gap["name"], blocked))
    if blocked_arena:
        print("\n提示：以下竞技场名次受游戏客户端「更多排名」bug 阻挡，暂时无法补漏"
              "（等游戏修复后重跑竞技场即可）：")
        for name, blocked in blocked_arena:
            print("  %s：第 %s 名" % (name, format_ranks(blocked)))

    if args.dry_run:
        print("\n（--dry-run：只打印缺口与计划，没有抓包、没有点击、没有写文件）")
        return 0

    pending = [gap for gap in gap_list if gap["missing"]]
    if not pending:
        print("\n所有任务都已完整，无需补漏；只重新合并。")
    else:
        if not capture.is_admin():
            print("补漏需要管理员权限（pktmon 抓包）：请在「以管理员身份运行」的 PowerShell 里执行。")
            return 2
        if args.start_delay > 0:
            for index in range(args.start_delay, 0, -1):
                print("%d 秒后开始……（游戏请先停在大厅，ESC 可中止）" % index)
                time.sleep(1)
        ports = [int(item) for item in args.ports.split(",") if item.strip()]
        try:
            written, fill_warnings = run_fill(gap_list, data_dir, ports, out_dir=out_dir,
                                              assume_lobby=args.assume_lobby,
                                              title=args.title, foreground=args.foreground)
        except capture.CaptureError as exc:
            print("抓包失败：%s" % exc)
            return 1
        for warning in fill_warnings:
            print("警告：%s" % warning)
        sources = sources + written

    merged = merge_results(sources)
    output = build_merged(merged)
    os.makedirs(out_dir, exist_ok=True)
    merged_path = os.path.join(out_dir, "arena-merged.json")
    with open(merged_path, "w", encoding="utf-8") as stream:
        json.dump(output, stream, ensure_ascii=False, indent=1, default=str)
    print("\n最终覆盖统计：")
    for line in report(gaps(merged)):
        print(line)
    print("写出 %s" % merged_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
