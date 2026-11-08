# -*- coding: utf-8 -*-
"""新精灵头像的自动检查与后台补齐（网页侧）：状态文件、纯函数判定、冷却与启动。

规格 `docs/superpowers/specs/2026-11-08-布阵头像自动同步-design.md`（§3 后台任务契约、§4 自动触发、§8 接口契约）。

分工：

- 真正的「谁缺头像」由 `tools/sync_new_avatars.py` 算（它调用 `export_avatars` + `build_plan` + `_reusable`），
  本模块**不 import tools/**（`aoqi_sim` 不依赖 `tools` 是既有约束），只做「文件 + 纯函数」：
  读 `manifest.json`、读任务状态与报告、判定要不要自动跑、拼命令行、起进程；
- 通用部分（任务 id、状态判定、列表、日志尾部、进程判活、启动）在 `aoqi_sim/webjobs.py`，
  与守阵抓取（`arena_jobs`）、背包更新（`roster_jobs`）共用；
- 与两个抓包任务**不互斥**：它们要 pktmon + 管理员，头像同步不需要，可以并行。
  真正防两个进程同时写 manifest 的是脚本里的文件锁 `<job-dir>/sync.lock`（跨进程），
  这里只保证 HTTP 层「查有没有任务在跑 → 定 id → 写占位状态」是串行的（webserver 的 `_START_LOCK`）。

任务目录固定 `<cache_dir>/avatar-jobs/`：状态 `<job-id>.json`、日志 `<job-id>.log`、
报告 `<job-id>.report.json`（另复制一份 `latest.json`）。状态文件字段与 `webjobs` 完全一致
（`job_id/started/pid/finished/exit_code/pending` + `kind/args/progress/report/log/error`）。
"""
import datetime
import json
import logging
import os
import time

from . import avatar_sync, webjobs
from .webjobs import (launch_job, log_tail, new_job_id,   # noqa: F401 - webserver 直接用
                      pending_state, pid_alive, running_job, write_state)

_LOG = logging.getLogger(__name__)

KINDS = {"sync": "补齐新精灵头像（后台 FFDec 渲染，不需要管理员）"}
#: 冷却口径与默认值**只认 `aoqi_sim.avatar_sync` 这一套**（两套口径会让冷却无限顺延）
DEFAULT_COOLDOWN_HOURS = avatar_sync.DEFAULT_COOLDOWN_HOURS
COOLDOWN_ENV = avatar_sync.COOLDOWN_ENV
AUTO_ENV = "AOQI_AVATAR_AUTO_SYNC"
OFF_VALUES = ("0", "false", "off", "no")
#: 页面上最多列出多少只「官方确实没有头像」的 raceId（其余只报总数）
ABSENT_LIST_LIMIT = 20
#: 报告里给页面看的部分（`targets`/`absent` 的明细按需取，不整份塞进 status）
REPORT_KEYS = ("schema", "job_id", "script", "started", "finished", "duration_s", "exit_code",
               "verdict", "manifest", "resources", "warnings", "log", "error")


# ---------------------------------------------------------------- 路径

def out_dir(program_dir):
    """头像产物目录（manifest.json 与 peticon/ 所在）：`<程序目录>/web/assets/official`。"""
    return os.path.join(os.path.abspath(program_dir), "web", "assets", "official")


def ffdec_dir(program_dir):
    """便携 FFDec 目录：`<程序目录>/tmp/ffdec`（`ffdec.jar` 在里面才算环境满足）。"""
    return os.path.join(os.path.abspath(program_dir), "tmp", "ffdec")


def jobs_dir(cache_dir):
    """任务目录：`<缓存目录>/avatar-jobs`（状态 / 日志 / 报告 / 锁都在这里）。"""
    return os.path.join(os.path.abspath(cache_dir), "avatar-jobs")


def _display_path(program_dir, path):
    """程序目录内的路径显示成相对（`tmp/ffdec`），外面的原样给绝对路径。"""
    try:
        rel = os.path.relpath(path, os.path.abspath(program_dir))
    except ValueError:                                  # 跨盘符：relpath 抛 ValueError
        return path
    return path if rel.startswith("..") else rel.replace(os.sep, "/")


# ---------------------------------------------------------------- 纯函数：数字与版本

def _int_of(value):
    """尽量转 int；转不了返回 None（bool 不算整数）。"""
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


def _float_of(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _iso(moment):
    """时间戳 → 本地 ISO 字符串（页面直接显示；转不了原样返回）。"""
    if moment in (None, ""):
        return None
    value = _float_of(moment)
    if value is None:
        return str(moment)
    return datetime.datetime.fromtimestamp(value).strftime("%Y-%m-%dT%H:%M:%S")


def version_of(name):
    """`versiondata~<数字>.swf` → `<数字>`；对不上返回 None（不猜别的写法）。"""
    text = str(name or "")
    if not (text.startswith("versiondata~") and text.endswith(".swf")):
        return None
    middle = text[len("versiondata~"):-len(".swf")]
    return middle if middle.isdigit() else None


def local_version(cache_dir):
    """本地缓存里**最新**的官方清单文件名（`versiondata~*.swf`）。

    复用 `aoqi_sim.avatar_sync.cache_state`（按文件名里的数字排序，与导出器同一取法）；
    缓存根目录与 `<cache>/play` 两种布局都试一次（真实缓存把 SWF 放在 `<cache>/play/`，
    而同步脚本的 `--cache` 传的是缓存根目录）；都没有返回 None，**不猜**。
    """
    root = os.path.abspath(cache_dir)
    for folder in (root, os.path.join(root, "play")):
        state = avatar_sync.cache_state(folder)
        if state.get("versiondata"):
            return state["versiondata"]
    return None


def version_is_newer(local_name, manifest_name):
    """本地清单版本是否**大于** manifest 记录的版本（两边都要能解析，相等或缺失都是 False）。"""
    local, recorded = version_of(local_name), version_of(manifest_name)
    if local is None or recorded is None:
        return False
    return int(local) > int(recorded)


def sources_cache(cache_dir):
    """本地「解析缓存」`cache/sources-<指纹>.json` 的现状。

    只报「有什么」，**不保证**与当前官方清单一致（不做解析、不启进程）；
    真正的判断在同步脚本里。
    """
    directory = os.path.abspath(cache_dir)
    try:
        names = [name for name in os.listdir(directory)
                 if name.startswith("sources-") and name.endswith(".json")]
    except OSError:
        return {"present": False, "fingerprint": None, "note": "缓存目录读不到"}
    if not names:
        return {"present": False, "fingerprint": None}

    def mtime(name):
        try:
            return os.path.getmtime(os.path.join(directory, name))
        except OSError:
            return 0.0

    names.sort(key=mtime, reverse=True)
    return {"present": True,
            "fingerprint": names[0][len("sources-"):-len(".json")],
            "note": "只是本地解析缓存，不保证与当前官方清单一致"}


# ---------------------------------------------------------------- manifest 摘要（按 path+mtime+size 缓存）

#: 单条缓存：manifest 3.5 MB，`json.load` 实测 48 ms；按 (路径, mtime, 大小) 命中就只做一次 stat
_MANIFEST_CACHE = {"key": None, "value": None}


def summarize_manifest(raw, rel="assets/official/manifest.json"):
    """manifest.json → 页面用的摘要（纯函数，不读文件）。

    基础字段直接用 `aoqi_sim.avatar_sync.manifest_summary`（与报告同一口径，不再另算一套），
    这里只补页面要用的 `rel`、`candidates`（覆盖率分母）与 `renderer_version`。
    """
    summary = avatar_sync.manifest_summary(raw)
    if summary is None:
        return None
    pet = avatar_sync.peticon_section(raw)
    renderer = pet.get("renderer") if isinstance(pet.get("renderer"), dict) else {}
    out = dict(summary)
    out["rel"] = rel
    # 候选 = 已登记 + 官方确实没有；只用来算覆盖率，不当作「缺口」
    out["candidates"] = summary["index"] + summary["missing"]
    out["renderer_version"] = renderer.get("version")
    return out


def manifest_info(program_dir):
    """读 `<程序目录>/web/assets/official/manifest.json` 的摘要；读不到/不是 JSON 返回 None。

    按 `(路径, mtime, 大小)` 记忆解析结果：热路径只有一次 `stat`（性能预算 ≤20 ms）。
    读文件走 `avatar_sync.load_manifest`（与同步脚本同一口径，含 UTF-8/JSON 失败原因）。
    """
    directory = out_dir(program_dir)
    path = avatar_sync.manifest_path(directory)
    try:
        stat = os.stat(path)
    except OSError:
        _MANIFEST_CACHE["key"], _MANIFEST_CACHE["value"] = None, None
        return None
    key = (os.path.abspath(path), stat.st_mtime, stat.st_size)
    if _MANIFEST_CACHE.get("key") == key:
        return _MANIFEST_CACHE.get("value")
    raw, reason = avatar_sync.load_manifest(directory)
    if raw is None:
        _LOG.warning("读不了头像清单：%s", reason)
        value = None
    else:
        value = summarize_manifest(raw)
    _MANIFEST_CACHE["key"], _MANIFEST_CACHE["value"] = key, value
    return value


def renderer_info(program_dir, manifest=None):
    """便携 FFDec 的现状：**只看 `ffdec.jar` 在不在**，不检测 java（检测要起进程，status 不许）。

    判定走 `aoqi_sim.avatar_sync.renderer_state`（与同步脚本同一口径）；
    `version` 取自清单生成记录（不启动 java 探测），拿不到就是 None。
    """
    directory = ffdec_dir(program_dir)
    state = avatar_sync.renderer_state(directory)
    return {"ffdec_dir": _display_path(program_dir, directory), "jar": bool(state["jar"]),
            "version": (manifest or {}).get("renderer_version") if state["jar"] else None,
            "note": "只检查 ffdec.jar 是否存在；java 不可用会在任务里以退出码 2 失败"}


# ---------------------------------------------------------------- 报告

def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def report_of(job_dir, job_id=None):
    """读同步报告：给 `job_id` 就读 `<job-id>.report.json`；否则先 `latest.json`、再最新的报告。

    没有返回 None。`job_id` 非法抛 `ValueError`（防目录穿越，先校验再拼路径）。
    读文件走 `avatar_sync.read_report`（与脚本写报告同一口径）。
    """
    if job_id not in (None, ""):
        text = str(job_id)
        if not avatar_sync.valid_job_id(text):
            raise ValueError("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % job_id)
        return avatar_sync.read_report(job_dir, text)
    latest = avatar_sync.read_report(job_dir)
    if latest is not None:
        return latest
    # 没有 latest.json（老目录 / 脚本中途失败）：取最新一份 <id>.report.json 兜底
    try:
        names = [name for name in os.listdir(job_dir) if name.endswith(avatar_sync.REPORT_SUFFIX)]
    except OSError:
        return None
    stems = [name[:-len(avatar_sync.REPORT_SUFFIX)] for name in names]
    stems = [stem for stem in stems if avatar_sync.valid_job_id(stem)]
    if not stems:
        return None

    def mtime(stem):
        try:
            return os.path.getmtime(os.path.join(job_dir, avatar_sync.report_name(stem)))
        except OSError:
            return 0.0

    stems.sort(key=mtime, reverse=True)
    return avatar_sync.read_report(job_dir, stems[0])


def summarize_report(report):
    """报告 → status 里的 `report` 段（去掉逐只明细，只留页面要看的字段）。"""
    if not isinstance(report, dict):
        return None
    out = {key: report.get(key) for key in REPORT_KEYS}
    out["checked_at"] = _iso(report.get("finished") or report.get("started"))
    return out


def gap_summary(report, limit=ABSENT_LIST_LIMIT):
    """报告 → `gap` 段（「缺口名单」截断并计数；没跑过检查时一律 None，**不许填 0**）。"""
    if not isinstance(report, dict):
        return {"known": False, "source": None, "checked_at": None, "new_candidates": None,
                "rendered": None, "reused": None, "official_absent": None,
                "absent_race_ids": None, "absent_race_total": None}
    verdict = report.get("verdict") if isinstance(report.get("verdict"), dict) else {}
    absent = report.get("absent") if isinstance(report.get("absent"), list) else []
    ids = [item.get("race_id") for item in absent if isinstance(item, dict)]
    return {
        "known": True, "source": "report",
        "checked_at": _iso(report.get("finished") or report.get("started")),
        "new_candidates": verdict.get("new_candidates"),
        "rendered": verdict.get("rendered"),
        "reused": verdict.get("reused"),
        "official_absent": verdict.get("official_absent"),
        "absent_race_ids": ids[:limit],
        "absent_race_total": len(ids),
    }


# ---------------------------------------------------------------- 任务列表 / 冷却 / 开关

def list_jobs(job_dir, alive_fn=None, limit=20):
    """头像任务列表（按开始时间倒序，最多 `limit` 条），每项是状态文件内容加 `state`。

    与 `webjobs.list_jobs` 的区别只有一处：**只认文件名是合法 job id 的 `<id>.json`**。
    任务目录里同时放着 `<id>.report.json` 与 `latest.json`（都是 JSON，且报告里也带 job_id/started），
    直接复用 `webjobs.list_jobs` 会把它们当第二条任务（同一个 job 出现两次、报告那条显示「已结束」
    会把还在跑的任务盖掉）。状态判定仍走 `webjobs._state_of`（与抓包任务同一口径）。
    """
    alive = alive_fn or pid_alive
    jobs = []
    if not os.path.isdir(job_dir):
        return jobs
    now = time.time()
    for name in sorted(os.listdir(job_dir)):
        if not name.endswith(".json"):
            continue
        if name == avatar_sync.LATEST_REPORT or name.endswith(avatar_sync.REPORT_SUFFIX):
            continue
        stem = name[:-len(".json")]
        if not avatar_sync.valid_job_id(stem):
            continue
        data = _read_json(os.path.join(job_dir, name))
        if data is None:
            continue
        item = dict(data)
        item.setdefault("job_id", stem)
        item["state"] = webjobs._state_of(item, alive, now)
        jobs.append(item)
    jobs.sort(key=lambda item: _float_of(item.get("started")) or 0.0, reverse=True)
    return jobs[:limit] if limit is not None else jobs


def cooldown_hours(env=None):
    """冷却小时数：`AOQI_AVATAR_SYNC_COOLDOWN_HOURS`（默认 6；`0` = 关闭；非数字 → 6 + 警告）。

    口径与同步脚本**同一份**（`aoqi_sim.avatar_sync.cooldown_hours`），本模块不另算一套。
    """
    hours, warning = avatar_sync.cooldown_hours(env)
    if warning:
        _LOG.warning(warning)
    return hours


def cooldown(job_dir, hours=None, now=None):
    """冷却状态：最近一次**非跳过**任务开始时间 + 小时数（与脚本共用 `avatar_sync.cooldown`）。

    「上次尝试」也参与冷却（失败后别每页一开就重试）；脚本自己写的 `skipped: true` 状态不计入
    （否则会无限顺延）；手动按钮走 `force` 绕过。`hours=0`（或环境变量设 0）= 关闭冷却。
    """
    return avatar_sync.cooldown(job_dir, hours=hours, now=now)


def auto_enabled(env=None):
    """自动补齐开关：`AOQI_AVATAR_AUTO_SYNC` ∈ {0,false,off,no}（大小写不敏感）→ 关，其余 → 开。"""
    environ = os.environ if env is None else env
    raw = environ.get(AUTO_ENV)
    if raw is None:
        return True
    return str(raw).strip().lower() not in OFF_VALUES


# ---------------------------------------------------------------- 判定：要不要自动跑

def check_reasons(status):
    """要不要检查的**中文原因**列表（空列表 = 没看出缺口，不用跑）。

    只看文件，不看图鉴：manifest 记录的清单版本、本地最新清单版本、上一次报告。
    **不用** `manifest.status != "exported"` 当门禁——当前 `status == "partial"` 是 9 只官方缺失的常态。
    """
    state = status if isinstance(status, dict) else {}
    manifest = state.get("manifest") if isinstance(state.get("manifest"), dict) else None
    local = state.get("local") if isinstance(state.get("local"), dict) else {}
    report = state.get("report") if isinstance(state.get("report"), dict) else None
    if not manifest:
        # 没有清单时其他判据都无从谈起
        return ["还没有头像清单（manifest.json 读不到）：需要跑一次补齐"]
    reasons = []
    if local.get("versiondata_is_newer"):
        reasons.append("本地官方清单比头像清单新（%s → %s），还没检查过"
                       % (manifest.get("manifest_name") or "—", local.get("versiondata") or "—"))
    verdict = report.get("verdict") if isinstance(report, dict) and isinstance(report.get("verdict"), dict) else {}
    new_candidates = _int_of(verdict.get("new_candidates"))
    exit_code = _int_of(report.get("exit_code")) if isinstance(report, dict) else None
    if report is not None and new_candidates is not None and new_candidates > 0 \
            and exit_code is not None and exit_code != 0:
        reasons.append("上次检查发现 %d 只新精灵但没补齐（退出码 %s）" % (new_candidates, exit_code))
    if report is None and local.get("versiondata") and manifest.get("manifest_name") == local.get("versiondata"):
        reasons.append("还没跑过检查")
    return reasons


def auto_decision(status, *, enabled):
    """把 status 判成「要不要现在起一次」（服务端唯一权威，前端 `autoDecision` 是它的镜像）。"""
    state = status if isinstance(status, dict) else {}
    renderer = bool((state.get("renderer") or {}).get("jar"))
    job = state.get("job") if isinstance(state.get("job"), dict) else None
    running = bool(job and job.get("state") in webjobs.RUNNING_STATES)
    frozen = state.get("cooldown") if isinstance(state.get("cooldown"), dict) else {
        "active": False, "until": None, "hours": cooldown_hours(), "last_job": None}
    reasons = check_reasons(state)
    return {"should_start": bool(enabled and renderer and not running
                                 and not frozen.get("active") and reasons),
            "enabled": bool(enabled), "renderer": renderer, "running": running,
            "cooldown": frozen, "reasons": reasons}


def job_text(job):
    """一条任务状态 → 一句中文（页面直接用，不再自己拼）。"""
    state = job.get("state") if isinstance(job, dict) else None
    if state in webjobs.RUNNING_STATES:
        progress = (job.get("progress") if isinstance(job.get("progress"), dict) else {}) or {}
        stage, done, total = progress.get("stage"), _int_of(progress.get("done")), _int_of(progress.get("total"))
        if stage == "render" and total:
            return "正在补齐头像（%s/%s）" % (done or 0, total)
        labels = {"refresh": "刷新官方清单", "parse": "解析图鉴", "plan": "算缺口",
                  "render": "补齐头像", "merge": "合并清单", "check": "检查缺口", "done": "收尾"}
        label = labels.get(stage)
        return "正在%s…" % label if label else "正在检查新精灵头像…"
    if state == "已结束":
        return "已结束"
    if state == "失败":
        error = job.get("error") or "未知原因"
        code = _int_of(job.get("exit_code"))
        return "失败：%s（退出码 %s）" % (error, code) if code is not None else "失败：%s" % error
    if state == "中断":
        return "已中断（进程不在了）"
    return state or "未知状态"


def job_summary(job):
    """状态文件 → status 里的 `job` 段（没有任务返回 None）。"""
    if not isinstance(job, dict):
        return None
    return {"job_id": job.get("job_id"), "state": job.get("state"),
            "progress": job.get("progress"), "started": job.get("started"),
            "finished": job.get("finished"), "exit_code": job.get("exit_code"),
            "error": job.get("error"), "pid": job.get("pid"),
            "pending": job.get("pending"), "text": job_text(job)}


# ---------------------------------------------------------------- 请求校验 / 启动

def validate_request(body):
    """网页请求体 → 规范化参数（纯函数）；不合法抛 `ValueError`（中文原因）。

    `kind` 可省（默认 `sync`）；`force=true` = 手动按钮，绕过冷却。
    """
    if not isinstance(body, dict):
        raise ValueError("请求体应为 JSON 对象")
    kind = body.get("kind", "sync")
    if kind not in KINDS:
        raise ValueError("未知的头像同步种类：%s（可用：%s）" % (kind, "、".join(KINDS)))
    force = body.get("force", False)
    if force is None:
        force = False
    if not isinstance(force, bool):
        raise ValueError("force 应为布尔值（true = 手动补齐、绕过冷却）：%s" % (force,))
    return {"kind": "sync", "force": force}


def launch(program_dir, job_dir, job_id, params, runner):
    """拼 `tools/sync_new_avatars.py` 的命令行并交给 `runner(args, False)`；返回命令行列表。

    不需要管理员（`need_admin=False` → `webjobs.default_runner` 用 `CREATE_NO_WINDOW`，不弹 UAC）。
    `out`/`cache`/`ffdec`/`jobs` 由 webserver 按 `SimContext` 算好放进 `params`，这里原样透传；
    `--json`（报告打到标准输出，日志里也能看到）与 `--refresh` / `--force` 是**无值开关**，
    命令行的基础部分仍由 `webjobs.launch_job` 拼（解释器 / 脚本 / `--job-dir` / `--job-id` / 工作目录）。
    **不传 `--only`**：它写清单路径会被脚本以退出码 2 拒绝（会清空索引，规格 §1.3）。
    """
    extra = [("out", params.get("out")), ("cache", params.get("cache")),
             ("ffdec", params.get("ffdec")), ("jobs", params.get("jobs")),
             ("render-scale", params.get("render_scale"))]
    flags = ["json"] + [flag for flag in ("refresh", "force") if params.get(flag)]
    seen = {}

    def instrumented(args, need_admin):
        final = list(args) + ["--" + flag for flag in flags]
        seen["command"] = final
        return runner(final, need_admin)

    launch_job(program_dir, ("tools", "sync_new_avatars.py"), job_id, job_dir,
               instrumented, False, extra_args=extra)
    return seen.get("command", [])


def default_runner(program_dir):
    """默认启动方式：**不需要管理员**（无 UAC、无窗口）。"""
    return webjobs.default_runner(program_dir)


def paths_for(program_dir, cache_dir):
    """webserver / 脚本共用的四个目录（写进占位状态的 `args`，也进命令行）。"""
    return {"out": out_dir(program_dir), "cache": os.path.abspath(cache_dir),
            "ffdec": ffdec_dir(program_dir), "jobs": 4}
