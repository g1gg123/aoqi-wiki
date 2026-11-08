# -*- coding: utf-8 -*-
"""头像增量同步的**纯函数层**：清单核对、缺口分组、渲染器判定、冷却与单飞锁、状态/报告读写。

用途与边界（规格：`docs/superpowers/specs/2026-11-08-布阵头像自动同步-design.md`）：

- 命令行 `tools/sync_new_avatars.py` 用本模块算「哪些要补」「锁/冷却」「报告怎么写」；
  `aoqi_sim/avatar_jobs.py`（网页触发层）复用冷却、报告读取与渲染器判定。
- **不 import `tools/`**（`aoqi_sim` 不依赖 `tools` 是既有约束），也不联网、不起进程：
  取文件、进程判活、时钟、删除、`os.replace` 一律可注入，测试全用临时目录与假函数。
- 真正「谁缺头像」的唯一执行者仍是导出器 `tools/fetch_flash_avatars.py` 的
  `build_plan` + `_reusable`（规格 §1.1）；本模块只提供**不重复造口径**的辅助：
  A 类候选差集、B/C 类核对（PNG 在不在、sha256 对不对）、D 类 faceId 改指、资源分组合并。

退出码（写进 `tools/sync_new_avatars.py` 的 `--help` 与模块文档，网页按它显示中文原因）：

| 码 | 含义 | 旧 manifest |
|---|---|---|
| 0 | 完成（有没有新增都算完成；冷却跳过也算） | 写入或本来不需要写 |
| 1 | 未预期异常 | 不动 |
| 2 | 参数 / 环境不满足（没有 ffdec.jar、缺官方缓存、缺 manifest.json、非法参数） | 不动 |
| 3 | 渲染或校验单个资源失败超过阈值 | 不动 |
| 4 | 抢不到单飞锁（已有同步在跑） | 不动 |
| 5 | 官方资源刷新失败**且**缓存也不可用 | 不动 |
| 6 | 新 manifest 校验不通过（已回滚） | 回滚到备份 |
"""
import errno
import hashlib
import json
import os
import shutil
import time

from aoqi_sim import webjobs

#: 报告 / 状态里出现的就是这个 schema 字符串
SCHEMA = "aoqi/avatar-sync/1"
#: 任务种类（`webjobs` 的状态文件与网页的任务表都按这个认）
KIND = "avatar"
#: 冷却默认 6 小时；`AOQI_AVATAR_SYNC_COOLDOWN_HOURS` 可改（0 = 关闭冷却）
DEFAULT_COOLDOWN_HOURS = 6.0
COOLDOWN_ENV = "AOQI_AVATAR_SYNC_COOLDOWN_HOURS"
#: 单飞锁文件名（放在任务目录里，跨进程互斥）
LOCK_NAME = "sync.lock"
#: 最新一份报告的文件名（网页只读这个）
LATEST_REPORT = "latest.json"
#: manifest 备份后缀（与 `tools/arena_rank/backfill_buff.py` 的 `.bak-buff` 同风格）
BACKUP_SUFFIX = ".bak-avatar"
#: 头像 PNG 子目录（与 `tools/fetch_flash_avatars.py` 的 `AVATAR_SUBDIR` 一致，不 import 它）
AVATAR_SUBDIR = "peticon"
#: 报告文件后缀（`<job-id>.report.json`，与状态文件 `<job-id>.json` 区分开）
REPORT_SUFFIX = ".report.json"
#: 报告里的脚本名（网页按它显示来源）
SCRIPT = "tools/sync_new_avatars.py"

EXIT_OK = 0
EXIT_UNEXPECTED = 1
EXIT_PRECONDITION = 2
EXIT_RENDER_FAILED = 3
EXIT_LOCKED = 4
EXIT_RESOURCES = 5
EXIT_VALIDATION = 6

EXIT_TEXT = {
    EXIT_OK: "完成",
    EXIT_UNEXPECTED: "未预期异常",
    EXIT_PRECONDITION: "参数或环境不满足",
    EXIT_RENDER_FAILED: "渲染或校验失败",
    EXIT_LOCKED: "已有同步在跑",
    EXIT_RESOURCES: "官方资源刷新失败且缓存不可用",
    EXIT_VALIDATION: "新清单校验不通过（已回滚）",
}


# ------------------------------------------------------------------ 基础小工具


def valid_job_id(job_id):
    """任务 id 只允许 `[0-9A-Za-z_-]`（防目录穿越；结尾用 `\\Z` 不吃换行）。"""
    return bool(webjobs.JOB_ID_RE.match(str(job_id or "")))


def _float_of(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _norm_race(value):
    """raceId 统一成 int（解析不了就原样返回，别在报告里塞一个假的 0）。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def race_id_of(value):
    """raceId / 数字字符串 → int；解析不了（含 bool/None）返回 None。"""
    number = _norm_race(value)
    return number if isinstance(number, int) and not isinstance(number, bool) else None


def number_or_none(value):
    """任意值 → float；解析不了（含 bool/None）返回 None。"""
    return _float_of(value)


def _sorted_races(values):
    """按数字排序；非数字排在后面（测试里有字符串 raceId）。"""
    numbers = [v for v in values if isinstance(v, int) and not isinstance(v, bool)]
    others = sorted(str(v) for v in values
                    if not (isinstance(v, int) and not isinstance(v, bool)))
    return sorted(numbers) + others


# ------------------------------------------------------------------ 路径


def manifest_path(out_dir):
    return os.path.join(out_dir, "manifest.json")


def backup_path(out_dir):
    return manifest_path(out_dir) + BACKUP_SUFFIX


def state_path(job_dir, job_id):
    if not valid_job_id(job_id):
        raise ValueError("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % job_id)
    return os.path.join(job_dir, str(job_id) + ".json")


def report_name(job_id):
    if not valid_job_id(job_id):
        raise ValueError("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % job_id)
    return str(job_id) + REPORT_SUFFIX


def report_path(job_dir, job_id=None):
    if job_id is None:
        return os.path.join(job_dir, LATEST_REPORT)
    return os.path.join(job_dir, report_name(job_id))


def lock_path(job_dir):
    return os.path.join(job_dir, LOCK_NAME)


# ------------------------------------------------------------------ 原子读写


def read_json(path, *, default=None, opener=None):
    """读 JSON；读不了 / 不是 JSON 时返回 `default`（不抛）。"""
    open_fn = opener or open
    try:
        with open_fn(path, "r", encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def atomic_write_bytes(path, data, *, replace=None):
    """原子写：先写同目录下的临时文件，再 `os.replace` 覆盖（不留半个文件）。

    临时文件名带 pid，避免两个进程同时写同一份报告时互相踩；失败时把临时文件删掉。
    """
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    temp = "%s.tmp-%d" % (path, os.getpid())
    try:
        with open(temp, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        (replace or os.replace)(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise
    return path


def atomic_write_json(path, data, *, replace=None):
    text = json.dumps(data, ensure_ascii=False, indent=1)
    return atomic_write_bytes(path, text.encode("utf-8"), replace=replace)


# ------------------------------------------------------------------ 清单读取与摘要


def load_manifest(out_dir, *, opener=None):
    """读 `<out>/manifest.json`；返回 `(manifest, None)` 或 `(None, 中文原因)`。

    读不到 / 不是 JSON 都算「没有清单」（网页据此说「还没有头像清单」），不伪造空清单。
    """
    path = manifest_path(out_dir)
    open_fn = opener or open
    try:
        with open_fn(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
    except OSError as exc:
        return None, "读不到 %s（%s）" % (path, exc)
    except ValueError as exc:
        return None, "%s 不是有效 JSON（%s）" % (path, exc)
    if not isinstance(data, dict):
        return None, "%s 顶层不是对象" % path
    return data, None


def manifest_summary(manifest):
    """清单摘要（报告 `manifest.before/after` 用）；`manifest` 为 None 时返回 None。"""
    if not isinstance(manifest, dict):
        return None
    section = manifest.get("peticon") or {}
    if not isinstance(section, dict):
        section = {}
    source = section.get("source") or {}
    render = section.get("render") or {}
    return {
        "generated_at": section.get("generated_at"),
        "generator": section.get("generator"),
        "status": section.get("status"),
        "index": len(section.get("index") or {}),
        "files": len(section.get("files") or {}),
        "superseded": len(section.get("superseded") or {}),
        "orphan_icons": len(section.get("orphan_icons") or []),
        "missing": len(section.get("missing") or []),
        "manifest_name": source.get("manifest_name"),
        "render_scale": render.get("scale"),
    }


def peticon_section(manifest):
    """`manifest.peticon` 段（不是对象时给空 dict，调用方不用到处判类型）。"""
    section = (manifest or {}).get("peticon")
    return section if isinstance(section, dict) else {}


#: 旧名（本模块内部与小工具共用）
_peticon = peticon_section


def index_map(manifest):
    """`index`：raceId(str) → 相对路径（`peticon/<iconId>.png`）。"""
    index = peticon_section(manifest).get("index")
    return dict(index) if isinstance(index, dict) else {}


def files_map(manifest):
    """`files`：iconId(str) → 记录（含 `rel` / `sha256` / `race_ids`）。"""
    files = peticon_section(manifest).get("files")
    return dict(files) if isinstance(files, dict) else {}


def missing_rows(manifest):
    """`missing`：已被官方判死（下载 404 / 没有可用符号）的逐只记录。"""
    rows = peticon_section(manifest).get("missing")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def missing_race_ids(manifest):
    return sorted({_norm_race(row.get("race_id")) for row in missing_rows(manifest)
                   if _norm_race(row.get("race_id")) is not None})


def absent_report(manifest):
    """报告 `absent` 段：只留 raceId / 名字 / 中文原因（不带整条 manifest 记录）。"""
    out = []
    for row in missing_rows(manifest):
        out.append({"race_id": _norm_race(row.get("race_id")),
                    "name": row.get("name"),
                    "reason": row.get("reason")})
    return out


# ------------------------------------------------------------------ 四类缺口（A / B / C / D）


def new_race_ids(plan, manifest):
    """A 类：计划里出现、但既不在 `index`、也不在 `missing` 的 raceId（真正的新精灵）。"""
    index = index_map(manifest)
    absent = set(missing_race_ids(manifest))
    out = []
    for entry in plan or []:
        for race in entry.get("races") or []:
            race_id = _norm_race(race.get("race_id"))
            if race_id is None or str(race_id) in index or race_id in absent:
                continue
            if race_id not in out:
                out.append(race_id)
    return out


def verify_avatars(manifest, out_dir, *, exists=None, read_bytes=None, digest=None):
    """B / C 类：逐条核对 `index` 指向的 PNG 在不在、sha256 与记录是否一致（只读）。

    返回 `{"checked": n, "missing_files": [...], "sha_mismatch": [...], "untracked": [...]}`：
    - `missing_files`：index 记了，但 `<out>/peticon/*.png` 不存在（B 类）；
    - `sha_mismatch`：文件在，但内容 SHA-256 ≠ 记录里的 `sha256`（C 类）；
    - `untracked`：index 指向的 rel 在 `files` 里找不到记录（清单自身不一致，历史脏数据）。
    同一份 PNG 被多只共用时只核对一次，`race_ids` 列出全部涉及到的 raceId。
    """
    index = index_map(manifest)
    by_rel = {}
    for record in files_map(manifest).values():
        if isinstance(record, dict) and record.get("rel"):
            by_rel[record["rel"]] = record
    exists_fn = exists or os.path.exists
    read_fn = read_bytes or _read_bytes
    digest_fn = digest or (lambda data: hashlib.sha256(data).hexdigest())
    grouped = {}
    for race_key, rel in index.items():
        if not rel:
            continue
        grouped.setdefault(rel, []).append(_norm_race(race_key))
    result = {"checked": 0, "missing_files": [], "sha_mismatch": [], "untracked": []}
    for rel, races in grouped.items():
        races = _sorted_races([race for race in races if race is not None])
        path = os.path.join(out_dir, *str(rel).split("/"))
        record = by_rel.get(rel)
        if record is None:
            result["untracked"].append({"rel": rel, "race_ids": races})
            continue
        result["checked"] += 1
        if not exists_fn(path):
            result["missing_files"].append({"rel": rel, "race_ids": races})
            continue
        try:
            data = read_fn(path)
        except OSError as exc:
            result["missing_files"].append({"rel": rel, "race_ids": races,
                                            "reason": "读不了：%s" % exc})
            continue
        if digest_fn(data) != record.get("sha256"):
            result["sha_mismatch"].append({"rel": rel, "race_ids": races,
                                           "record_sha256": record.get("sha256")})
    return result


def _read_bytes(path):
    with open(path, "rb") as stream:
        return stream.read()


def face_id_changes(manifest, plan):
    """D 类：按官方规则重算的资源，与该 raceId 现在指向的图不是同一份（要改指）。"""
    index = index_map(manifest)
    out = []
    for entry in plan or []:
        icon = entry.get("icon_id")
        if icon is None:
            continue
        try:
            want = "%s/%d.png" % (AVATAR_SUBDIR, int(icon))
        except (TypeError, ValueError):
            continue
        for race in entry.get("races") or []:
            race_id = _norm_race(race.get("race_id"))
            have = index.get(str(race_id))
            if have and have != want:
                out.append({"race_id": race_id, "reason": "face_id_changed",
                            "was": have, "now": want})
    return out


def group_by_resource(entries, key="icon_id"):
    """把「每条 = 一份资源」的计划再合并一次：同一份资源只留一条，`races` 是全部成员。

    `build_plan` 本身已经按资源分组；这里是给报告与「同一份资源只渲染一次」的断言用的
    纯函数（不重复渲染实现，也不重新判定谁缺）。
    """
    groups, order = {}, []
    for entry in entries or []:
        marker = entry.get(key)
        if marker not in groups:
            groups[marker] = {"resource_key": marker, "icon_id": entry.get("icon_id"),
                              "resource": entry.get("resource"), "entry": entry, "races": []}
            order.append(marker)
        for race in entry.get("races") or []:
            race_id = _norm_race(race.get("race_id"))
            if race_id is not None and race_id not in groups[marker]["races"]:
                groups[marker]["races"].append(race_id)
    return [groups[marker] for marker in order]


# ------------------------------------------------------------------ 渲染器与缓存判定


def cache_state(cache_dir, *, listdir=None, exists=None):
    """官方缓存可用性（只看文件在不在，**不解析任何 SWF**）：本地清单是哪一份。

    返回 `{"dir", "present", "versiondata", "version", "reason"}`；`versiondata` 取缓存里版本号
    最大的那份 `versiondata~<v>.swf`（与 `tools/fetch_peticon.load_versiondata` 同一取法：
    按文件名里的数字排序，不按 mtime），这样报告与页面都能写出**具体版本名**，不写「最新」。
    """
    import re

    exists_fn = exists or os.path.exists
    list_fn = listdir or os.listdir
    folder = cache_dir or ""
    present = bool(folder) and bool(exists_fn(folder))
    names = []
    if present:
        try:
            names = [name for name in list_fn(folder)
                     if str(name).startswith("versiondata~") and str(name).endswith(".swf")]
        except OSError:
            names = []
    if not names:
        reason = ("本地缓存里没有资源清单 versiondata~*.swf（先运行 python client_main.py）"
                  if present else "本地缓存目录不存在：%s" % (folder or "（未指定）"))
        return {"dir": folder or None, "present": False, "versiondata": None, "version": None,
                "reason": reason}
    latest = sorted(names, key=lambda name: re.sub(r"\D", "", str(name)))[-1]
    return {"dir": folder, "present": True, "versiondata": latest,
            "version": str(latest).split("~", 1)[-1][:-len(".swf")], "reason": None}


def renderer_state(ffdec_dir, *, exists=None):
    """渲染器可用性：只看 `<ffdec_dir>/ffdec.jar` 在不在。

    **不检测 java**：检测要起进程，而网页状态接口不许起进程（规格 §4.1）。java 缺失会在
    任务里以退出码 2 + 中文原因失败。
    """
    exists_fn = exists or os.path.exists
    folder = ffdec_dir or ""
    jar = os.path.join(folder, "ffdec.jar") if folder else "ffdec.jar"
    present = bool(folder) and bool(exists_fn(jar))
    reason = None
    if not present:
        reason = ("没有矢量渲染器：%s 里没有 ffdec.jar（便携版 FFDec 应放在 tmp/ffdec/）"
                  % (folder or "（未指定目录）"))
    return {"ffdec_dir": folder or None, "jar": present, "path": jar or None, "reason": reason}


# ------------------------------------------------------------------ 冷却


def cooldown_hours(env=None):
    """读 `AOQI_AVATAR_SYNC_COOLDOWN_HOURS`；非法值退回默认并给一条中文警告。"""
    env_map = os.environ if env is None else dict(env)
    raw = env_map.get(COOLDOWN_ENV)
    if raw is None or str(raw).strip() == "":
        return DEFAULT_COOLDOWN_HOURS, None
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_COOLDOWN_HOURS, ("%s=%r 不是数字，按默认 %g 小时处理"
                                        % (COOLDOWN_ENV, raw, DEFAULT_COOLDOWN_HOURS))
    if value < 0:
        return DEFAULT_COOLDOWN_HOURS, ("%s=%r 是负数，按默认 %g 小时处理"
                                        % (COOLDOWN_ENV, raw, DEFAULT_COOLDOWN_HOURS))
    return value, None


def read_states(job_dir):
    """读任务目录里所有任务状态（`<job-id>.json`），跳过报告、锁与读不了的文件。"""
    states = []
    if not os.path.isdir(job_dir):
        return states
    for name in sorted(os.listdir(job_dir)):
        if not name.endswith(".json") or name.endswith(REPORT_SUFFIX) or name == LATEST_REPORT:
            continue
        data = read_json(os.path.join(job_dir, name))
        if not isinstance(data, dict):
            continue
        item = dict(data)
        item.setdefault("job_id", os.path.splitext(name)[0])
        states.append(item)
    return states


def cooldown(job_dir, hours=None, now=None, *, states=None, env=None, exclude_ids=()):
    """冷却判定：目录里**最近一次非跳过**任务开始时间距今不足 `hours` 就 `active`。

    - `hours=None` 时读环境变量（默认 `DEFAULT_COOLDOWN_HOURS`，0 = 关闭冷却）；
    - 「上次尝试」无论成功失败都算（失败后别每开一页就重试），手动按钮走 `--force`；
    - 冷却跳过自己写的状态带 `skipped: true`，不计入下一次冷却（否则会无限顺延）；
    - `exclude_ids` 用来排除「本次任务自己刚写的状态」。
    """
    warning = None
    if hours is None:
        hours, warning = cooldown_hours(env)
    hours = float(hours)
    now_value = time.time() if now is None else float(now)
    items = list(states) if states is not None else read_states(job_dir)
    skip_ids = {str(item) for item in (exclude_ids or ())}
    latest = None
    for item in items:
        if not isinstance(item, dict) or item.get("skipped"):
            continue
        if str(item.get("job_id")) in skip_ids:
            continue
        started = _float_of(item.get("started"))
        if started is None:
            continue
        if latest is None or started > latest[0]:
            latest = (started, item)
    result = {"active": False, "until": None, "hours": hours, "last_job": None,
              "last_started": None, "warning": warning}
    if latest is None:
        return result
    active = hours > 0 and (now_value - latest[0]) < hours * 3600.0
    result.update({
        "active": bool(active),
        "until": (latest[0] + hours * 3600.0) if active else None,
        "last_job": latest[1].get("job_id"),
        "last_started": latest[0],
    })
    return result


# ------------------------------------------------------------------ 单飞锁


def _read_lock(job_dir):
    data = read_json(lock_path(job_dir))
    return data if isinstance(data, dict) else None


def acquire_lock(job_dir, job_id, *, pid=None, now=None, pid_alive=None, opener=None,
                 replace=None):
    """抢单飞锁（跨进程）：返回 `{held, took_over, holder, reason, error}`。

    - 用 `O_CREAT | O_EXCL` 建 `<job-dir>/sync.lock`，建成即持有；
    - 已存在：读里面的 pid，活着 → `held=False` 并给中文原因（调用方退出 4）；
      死了 / 读不了 → 接管（覆盖写）并记「接管上次残留的锁」；
    - 建锁本身失败（磁盘/权限）→ `held=False, error=True`（这不是「有人在跑」，别报成 4）；
    - `pid_alive` 可注入（测试里不需要真进程）。
    """
    os.makedirs(job_dir, exist_ok=True)
    path = lock_path(job_dir)
    mine = os.getpid() if pid is None else int(pid)
    moment = time.time() if now is None else float(now)
    alive = pid_alive or webjobs.pid_alive
    payload = {"pid": mine, "job_id": job_id, "started": moment}
    text = json.dumps(payload, ensure_ascii=False)
    open_fn = opener or os.open
    try:
        handle = open_fn(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        holder = _read_lock(job_dir)
        holder_pid = (holder or {}).get("pid")
        try:
            holder_alive = bool(holder_pid) and bool(alive(holder_pid))
        except Exception:                      # noqa: BLE001 - 判活失败按「不活」处理
            holder_alive = False
        if holder_alive:
            return {"held": False, "took_over": False, "holder": holder or {},
                    "error": False,
                    "reason": "已有同步在跑（任务 %s，pid %s）"
                              % ((holder or {}).get("job_id") or "未知", holder_pid)}
        atomic_write_bytes(path, text.encode("utf-8"), replace=replace)
        return {"held": True, "took_over": True, "holder": holder or {}, "error": False,
                "reason": "接管上次残留的锁（pid %s 已不在）" % (holder_pid or "未知")}
    except OSError as exc:
        if getattr(exc, "errno", None) == errno.EEXIST:
            # 有的平台 O_EXCL 不是走 FileExistsError，统一按「已存在」处理一次
            holder = _read_lock(job_dir)
            holder_pid = (holder or {}).get("pid")
            return {"held": False, "took_over": False, "holder": holder or {},
                    "error": False,
                    "reason": "已有同步在跑（任务 %s，pid %s）"
                              % ((holder or {}).get("job_id") or "未知", holder_pid)}
        return {"held": False, "took_over": False, "holder": None, "error": True,
                "reason": "建锁失败（%s）：%s" % (path, exc)}
    try:
        os.write(handle, text.encode("utf-8"))
    finally:
        os.close(handle)
    return {"held": True, "took_over": False, "holder": payload, "error": False,
            "reason": None}


def release_lock(job_dir, *, pid=None, unlink=None):
    """释放锁：**只在锁里的 pid 是自己时**删除（别删别人的锁）；返回是否真的删了。"""
    mine = os.getpid() if pid is None else int(pid)
    holder = _read_lock(job_dir)
    if not holder or _norm_race(holder.get("pid")) != mine:
        return False
    try:
        (unlink or os.unlink)(lock_path(job_dir))
    except OSError:
        return False
    return True


# ------------------------------------------------------------------ 状态与报告


def write_state(job_dir, state):
    """写 `<job-dir>/<job-id>.json`（原子写；网页读它判运行中/失败）。"""
    path = state_path(job_dir, (state or {}).get("job_id"))
    webjobs.write_state(path, state)
    return path


def read_state(job_dir, job_id):
    data = read_json(state_path(job_dir, job_id))
    return data if isinstance(data, dict) else None


def new_report(job_id, started, script=SCRIPT):
    """报告骨架（字段与规格 §3.6 一一对应；后续只填值，不加新字段名）。"""
    return {
        "schema": SCHEMA,
        "job_id": job_id,
        "script": script,
        "started": started,
        "finished": None,
        "duration_s": None,
        "exit_code": None,
        "verdict": {
            "checked": False,
            "changed": False,
            "new_candidates": None,
            "rendered": 0,
            "reused": 0,
            "failed": 0,
            "official_absent": 0,
            "superseded_added": 0,
        },
        "manifest": {"before": None, "after": None, "written": False,
                     "restored": False, "backup": None},
        "resources": {"refresh": "offline", "changed": False,
                      "manifest_name_before": None, "manifest_name": None,
                      "skin_table": None, "notes": [], "error": None},
        "targets": [],
        "absent": [],
        "checks": [],
        "warnings": [],
        "log": None,
    }


def finish_report(report, exit_code, now, *, warnings=()):
    """收尾报告：写 `finished` / `duration_s` / `exit_code`，追加警告（去重保序）。"""
    finished = float(now)
    report["finished"] = finished
    started = _float_of(report.get("started"))
    report["duration_s"] = round(finished - started, 1) if started is not None else None
    report["exit_code"] = int(exit_code)
    for text in warnings or ():
        if text and text not in report["warnings"]:
            report["warnings"].append(text)
    return report


def write_report(job_dir, report):
    """写 `<job-id>.report.json`，再复制一份到 `latest.json`（网页读后者）。返回文件名。"""
    job_id = (report or {}).get("job_id")
    name = report_name(job_id)
    atomic_write_json(os.path.join(job_dir, name), report)
    atomic_write_json(report_path(job_dir), report)
    return {"report": name, "latest": LATEST_REPORT}


def read_report(job_dir, job_id=None):
    """读报告：`job_id=None` 读 `latest.json`；读不到返回 None（网页按「还没检查过」处理）。"""
    data = read_json(report_path(job_dir, job_id))
    return data if isinstance(data, dict) else None


# ------------------------------------------------------------------ manifest 备份 / 校验 / 回滚


def backup_manifest(out_dir, *, copy=None, replace=None):
    """merge 之前把 `manifest.json` 复制成 `manifest.json.bak-avatar`；没有清单返回 None。

    复制也走「临时文件 + replace」，避免留下半个备份。
    """
    source = manifest_path(out_dir)
    if not os.path.exists(source):
        return None
    target = backup_path(out_dir)
    temp = "%s.tmp-%d" % (target, os.getpid())
    copy_fn = copy or shutil.copy2
    try:
        copy_fn(source, temp)
        (replace or os.replace)(temp, target)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise
    return target


def validate_section(before, after):
    """校验合并后的清单**没把已有的东西丢掉**；返回中文问题列表（空 = 通过）。

    口径（规格 §3.7）：`index` 旧键 ⊇ 保留（`superseded` 明确改写过的键可以没有）；
    `len(index)` / `len(files)` 不缩水；`peticon` 段还在；原有 `posters` 段没丢；
    `index` 指向的 rel 都能在 `files` 里找到记录。
    """
    problems = []
    if not isinstance(after, dict):
        return ["新清单读不出来（不是对象）"]
    section = after.get("peticon")
    if not isinstance(section, dict):
        return ["新清单没有 peticon 段（头像索引会整段丢失）"]
    old = _peticon(before)
    old_index = old.get("index") or {}
    old_files = old.get("files") or {}
    new_index = section.get("index") or {}
    new_files = section.get("files") or {}
    rewrites = {str(key) for key in (section.get("superseded") or {})}
    lost = [key for key in old_index if key not in new_index]
    undocumented = [key for key in lost if key not in rewrites]
    if undocumented:
        problems.append("index 少了 %d 条（例：%s）；旧索引必须只增不减"
                        % (len(undocumented), "、".join(sorted(undocumented)[:5])))
    # `superseded` 明确记录的改指不算缩水（键被它们接走了）
    adjusted_old = len(old_index) - (len(lost) - len(undocumented))
    if len(new_index) < adjusted_old:
        problems.append("index 条数缩水：%d → %d" % (len(old_index), len(new_index)))
    if len(new_files) < len(old_files):
        problems.append("files 条数缩水：%d → %d" % (len(old_files), len(new_files)))
    if isinstance(before, dict) and before.get("posters") and not after.get("posters"):
        problems.append("原有 posters 段丢了")
    known_rels = {str(record.get("rel")) for record in new_files.values()
                  if isinstance(record, dict) and record.get("rel")}
    dangling = [race for race, rel in new_index.items() if str(rel) not in known_rels]
    if dangling:
        problems.append("index 里有 %d 条指向 files 里没有的记录（例：%s）"
                        % (len(dangling), "、".join(sorted(dangling)[:5])))
    return problems


def restore_manifest(out_dir, backup, *, reader=None):
    """把备份原样写回 `manifest.json`（原子写）；备份不在就抛 `FileNotFoundError`。"""
    if not backup or not os.path.exists(backup):
        raise FileNotFoundError("找不到 manifest 备份：%s" % backup)
    read_fn = reader or _read_bytes
    data = read_fn(backup)
    return atomic_write_bytes(manifest_path(out_dir), data)
