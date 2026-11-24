# -*- coding: utf-8 -*-
"""新精灵的自动探测与一键自动建模（网页侧）：状态文件、参数校验、报告读取、启动 dsh 任务。

规格 `docs/superpowers/specs/2026-11-24-新精灵自动建模-design.md`（档位 A）。

分工：

- 真正的扫描与建模在 `tools/model/run_job.py`（子进程）；本模块**不 import tools/**
  （`aoqi_sim` 不依赖 `tools` 是既有约束），只做「文件 + 纯函数」：读扫描状态与报告、
  校验网页参数、判定 dsh 能不能用、拼命令行、起进程；
- 通用部分（任务 id、状态文件、日志尾部、进程判活、启动）在 `aoqi_sim/webjobs.py`，
  与守阵抓取（`arena_jobs`）、背包更新（`roster_jobs`）、头像补齐（`avatar_jobs`）共用；
- 与抓包任务**不互斥**：建模不碰 pktmon、不要管理员，可以同时跑。防两个进程同时写插件的是
  脚本自己的文件锁 `<job-dir>/sync.lock`（跨进程，`aoqi_sim/model_sync.py`）。

任务目录固定 `<cache_dir>/model-jobs/`：状态 `<job-id>.json`、日志 `<job-id>.log`、
报告 `<job-id>.report.json`，另有 `scan-state.json`、`latest-scan.json`、
`latest-build.json` 三份汇总文件（网页状态接口读它们）。
"""
import logging
import os
import time

from . import model_sync, webjobs
from .webjobs import (launch_job, log_tail, new_job_id,   # noqa: F401 - webserver 直接用
                      pending_state, pid_alive, write_state)

_LOG = logging.getLogger(__name__)

#: 自动探测开关（默认开；{0,false,off,no} 关）
AUTO_SCAN_ENV = "AOQI_MODEL_AUTO_SCAN"
#: dsh 派发脚本路径的环境变量覆盖
DSH_SCRIPT_ENV = "AOQI_DSH_DISPATCH_SCRIPT"
#: 本机 dsh 派发脚本的默认位置（dsh-orchestrator 插件的调度脚本）
DEFAULT_DSH_SCRIPT = r"C:\Users\86198\.gemini\config\plugins\dsh-orchestrator\scripts\dsh_dispatch.py"
#: dsh web 桥接的登记文件（相对用户主目录；存在才说明 dsh web 跑过一次）
BRIDGE_RELATIVE = os.path.join(".dsh", "dispatch-bridge.json")
#: 建模超时（秒）：默认 30 分钟，允许 5 分钟 ~ 1 小时
DEFAULT_TIMEOUT = 1800
MIN_TIMEOUT = 300
MAX_TIMEOUT = 3600
#: 两种任务的中文说明（网页下拉与任务表都用它）
KINDS = {"scan": "刷新官方资源并扫描新精灵建模缺口",
         "build": "调用 dsh 自动生成待验证 JSON 插件并过门禁"}
OFF_VALUES = ("0", "false", "off", "no")
#: 建模任务**不需要管理员**，所以 `webjobs` 的「等待提权」在这里显示成「启动中」
RUNNING_STATES = ("运行中", "启动中")


# ---------------------------------------------------------------- 路径与开关


def jobs_dir(cache_dir):
    """任务目录：`<缓存目录>/model-jobs`（状态 / 日志 / 报告 / 锁 / 快照都在这里）。"""
    return os.path.join(os.path.abspath(cache_dir), "model-jobs")


def _environ(environ):
    return os.environ if environ is None else environ


def auto_scan_enabled(environ=None):
    """自动探测开关：`AOQI_MODEL_AUTO_SCAN` ∈ {0,false,off,no}（大小写不敏感）→ 关，其余 → 开。"""
    raw = _environ(environ).get(AUTO_SCAN_ENV)
    if raw is None:
        return True
    return str(raw).strip().lower() not in OFF_VALUES


def dsh_script_path(environ=None):
    """dsh 派发脚本路径：`AOQI_DSH_DISPATCH_SCRIPT` 优先，否则默认位置。"""
    raw = _environ(environ).get(DSH_SCRIPT_ENV)
    text = str(raw).strip() if raw is not None else ""
    return text or DEFAULT_DSH_SCRIPT


def default_bridge_path():
    """`~/.dsh/dispatch-bridge.json`（dsh web 跑过一次才会有）。"""
    return os.path.expanduser("~" + os.sep + BRIDGE_RELATIVE)


def dsh_availability(environ=None, bridge_path=None, isfile=None):
    """dsh 能不能用：**只查两个文件在不在，绝不启动任何进程**。

    返回 `{"script", "script_present", "bridge", "bridge_present", "available", "reason", "note"}`；
    `reason` 是给页面直接显示的中文原因（可用时 None）。
    `bridge_path` / `isfile` 可注入：测试不需要真读用户主目录。
    """
    check = isfile or os.path.isfile
    script = dsh_script_path(environ)
    bridge = bridge_path or default_bridge_path()
    script_present = bool(check(script))
    bridge_present = bool(check(bridge))
    reason = None
    if not script_present and not bridge_present:
        reason = ("找不到 dsh 派发脚本（%s），也没有 %s；本机不能自动建模，可先把脚本装好或用环境变量 %s 指定"
                  % (script, bridge, DSH_SCRIPT_ENV))
    elif not script_present:
        reason = "找不到 dsh 派发脚本：%s（可用环境变量 %s 指定）" % (script, DSH_SCRIPT_ENV)
    elif not bridge_present:
        reason = "dsh 的网页桥接还没登记（缺 %s）：先启动一次 dsh web" % bridge
    return {"script": script, "script_present": script_present, "bridge": bridge,
            "bridge_present": bridge_present,
            "available": bool(script_present and bridge_present), "reason": reason,
            "note": "只检查文件是否存在，不启动任何进程"}


# ---------------------------------------------------------------- 参数校验


def _bool_field(body, name):
    value = body.get(name)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ValueError("%s 应为布尔值：%s" % (name, value))
    return value


def _races_field(value):
    """`races` → 去重保序的正整数列表；省略或空列表都按「没指定」处理。"""
    if value in (None, "", []):
        return []
    if not isinstance(value, list):
        raise ValueError("races 应为精灵种族号列表（整数）：%s" % (value,))
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int):
            raise ValueError("races 里的种族号应为整数：%s" % (item,))
        if item <= 0:
            raise ValueError("races 里的种族号应为正整数：%s" % (item,))
        if item not in out:
            out.append(item)
    if not out:
        raise ValueError("races 不能是空列表（要么省略，要么给至少一个种族号）")
    return out


def _timeout_field(value):
    if value is None:
        return DEFAULT_TIMEOUT
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("timeout 应为整数秒：%s" % (value,))
    if not (MIN_TIMEOUT <= value <= MAX_TIMEOUT):
        raise ValueError("timeout 应在 %d ~ %d 秒之间：%s" % (MIN_TIMEOUT, MAX_TIMEOUT, value))
    return value


def validate_start(kind, payload):
    """网页请求体 → 规范化参数（纯函数）；不合法抛 `ValueError`（中文原因）。

    - `scan`：可选 `offline`（只用本地缓存）/ `force`（不看版本也重扫）；
    - `build`：可选 `races`（只建这些种族号，非空整数列表）、`agent_team`（默认 False）、
      `timeout`（300 ~ 3600 秒，默认 1800）。
    """
    if kind not in KINDS:
        raise ValueError("未知的建模任务种类：%s（可用：%s）" % (kind, "、".join(sorted(KINDS))))
    body = {} if payload is None else payload
    if not isinstance(body, dict):
        raise ValueError("请求体应为 JSON 对象")
    if kind == "scan":
        return {"kind": "scan", "offline": _bool_field(body, "offline"),
                "force": _bool_field(body, "force")}
    return {"kind": "build", "races": _races_field(body.get("races")),
            "agent_team": _bool_field(body, "agent_team"),
            "timeout": _timeout_field(body.get("timeout"))}


# ---------------------------------------------------------------- 任务状态与报告


def job_state(item, alive_fn=None, now=None):
    """一条状态文件的显示状态；建模任务不需要管理员，**「等待提权」改叫「启动中」**。"""
    state = webjobs._state_of(item, alive_fn or pid_alive,
                              time.time() if now is None else now)
    if state == webjobs.RUNNING_STATES[1]:          # 「等待提权」
        return "启动中"
    return state


def list_jobs(directory, alive_fn=None, limit=20):
    """建模任务列表（按开始时间倒序，最多 `limit` 条），每项是状态文件内容加 `state`。

    任务目录里同时放着 `scan-state.json`、`latest-scan.json`、`latest-build.json` 与
    `<id>.report.json`（都是 JSON），直接套 `webjobs.list_jobs` 会把它们当任务；
    这里只认「文件名是合法任务 id」且「内容带 `kind` ∈ KINDS」的 `<id>.json`。
    """
    alive = alive_fn or pid_alive
    jobs = []
    if not os.path.isdir(directory):
        return jobs
    now = time.time()
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".json"):
            continue
        stem = name[:-len(".json")]
        if name in (model_sync.SCAN_STATE_NAME, model_sync.LATEST_SCAN_NAME,
                    model_sync.LATEST_BUILD_NAME) or name.endswith(model_sync.REPORT_SUFFIX):
            continue
        if not model_sync.valid_job_id(stem):
            continue
        data = model_sync.read_json(os.path.join(directory, name))
        if not isinstance(data, dict) or data.get("kind") not in KINDS:
            continue
        item = dict(data)
        item.setdefault("job_id", stem)
        item["state"] = job_state(item, alive, now)
        jobs.append(item)
    jobs.sort(key=lambda item: model_sync.float_or_none(item.get("started")) or 0.0,
              reverse=True)
    return jobs[:limit] if limit is not None else jobs


def running_job(jobs):
    """第一条还在跑（「运行中」/「启动中」）的任务，没有就返回 None。"""
    for item in jobs or ():
        if item.get("state") in RUNNING_STATES:
            return item
    return None


def job_text(job):
    """一条任务状态 → 一句中文（页面直接用，不再自己拼）。"""
    state = (job or {}).get("state")
    if state == "启动中":
        return "正在启动（等子进程接管）…"
    if state == "运行中":
        progress = (job.get("progress") or {}) if isinstance(job.get("progress"), dict) else {}
        labels = {"resources": "刷新官方资源", "lingchu": "刷新图鉴", "scan": "扫描建模缺口",
                  "snapshot": "备份插件与源码", "prompt": "生成建模提示", "dsh": "dsh 自动建模",
                  "audit": "审写面", "static": "静态加载校验", "pytest": "跑回归测试",
                  "coverage": "覆盖率零退步校验", "done": "收尾"}
        stage = labels.get(progress.get("stage"))
        return "正在%s…" % stage if stage else "正在运行…"
    if state == "已结束":
        return "已结束"
    if state == "失败":
        error = job.get("error") or "未知原因"
        code = model_sync.int_or_none(job.get("exit_code"))
        return "失败：%s（退出码 %s）" % (error, code) if code is not None else "失败：%s" % error
    if state == "中断":
        return "已中断（进程不在了）"
    return state or "未知状态"


def job_summary(job):
    """状态文件 → 网页的 `job` 段（没有任务返回 None）。"""
    if not isinstance(job, dict):
        return None
    return {"job_id": job.get("job_id"), "kind": job.get("kind"), "state": job.get("state"),
            "progress": job.get("progress"), "started": job.get("started"),
            "finished": job.get("finished"), "exit_code": job.get("exit_code"),
            "error": job.get("error"), "pid": job.get("pid"), "pending": job.get("pending"),
            "args": job.get("args"), "text": job_text(job)}


def report_of(directory, job_id=None, kind="scan"):
    """读报告：给 `job_id` 就读 `<id>.report.json`；否则先读 `latest-<kind>.json`，
    再退到「最新一份 kind 匹配的 `<id>.report.json`」。没有返回 None。"""
    if job_id not in (None, ""):
        if not model_sync.valid_job_id(job_id):
            raise ValueError("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % job_id)
        return model_sync.read_json(model_sync.report_path(directory, job_id))
    latest = model_sync.read_json(model_sync.report_path(directory, None, kind))
    if isinstance(latest, dict):
        return latest
    try:
        names = [name for name in os.listdir(directory)
                 if name.endswith(model_sync.REPORT_SUFFIX)]
    except OSError:
        return None
    rows = []
    for name in names:
        stem = name[:-len(model_sync.REPORT_SUFFIX)]
        if not model_sync.valid_job_id(stem):
            continue
        data = model_sync.read_json(os.path.join(directory, name))
        if not isinstance(data, dict) or data.get("kind") != kind:
            continue
        rows.append((model_sync.float_or_none(data.get("finished")) or 0.0, data))
    if not rows:
        return None
    rows.sort(key=lambda row: row[0], reverse=True)
    return rows[0][1]


def summarize_scan(report):
    """扫描报告 → 网页的 `scan.report` 段（只留页面要看的字段）。"""
    if not isinstance(report, dict):
        return None
    counts = report.get("gaps") if isinstance(report.get("gaps"), dict) else {}
    return {"job_id": report.get("job_id"), "finished": report.get("finished"),
            "checked_at": model_sync.iso_text(report.get("finished") or report.get("started")),
            "exit_code": report.get("exit_code"), "changed": bool(report.get("changed")),
            "version_before": (report.get("resources") or {}).get("version_before"),
            "version": (report.get("resources") or {}).get("version"),
            "offline_fallback": bool((report.get("resources") or {}).get("offline_fallback")),
            "added_races": list(report.get("added_races") or ()),
            "new_spirits": list(report.get("new_spirits") or ()),
            "total": counts.get("total"), "covered": counts.get("covered"),
            "partial": counts.get("partial"), "unmodeled": counts.get("unmodeled"),
            "auto_candidates": counts.get("auto_candidates"),
            "manual_only": counts.get("manual_only"),
            "warnings": list(report.get("warnings") or ())}


def summarize_build(report):
    """建模报告 → 网页的 `last_build` 段。"""
    if not isinstance(report, dict):
        return None
    gates = report.get("gates") if isinstance(report.get("gates"), dict) else {}
    return {"job_id": report.get("job_id"), "finished": report.get("finished"),
            "checked_at": model_sync.iso_text(report.get("finished") or report.get("started")),
            "exit_code": report.get("exit_code"), "changed": bool(report.get("changed")),
            "reloaded_needed": bool(report.get("reloaded_needed")),
            "targets": list(report.get("targets") or ()),
            "added_files": list(report.get("added_files") or ()),
            "modified_files": list(report.get("modified_files") or ()),
            "dsh_session_id": report.get("dsh_session_id")
                             or (report.get("dsh") or {}).get("session_id"),
            "gates": {name: bool((gates.get(name) or {}).get("ok"))
                      for name in ("scope", "static", "pytest", "coverage")},
            "before_after": report.get("before_after"),
            "error": report.get("error"),
            "warnings": list(report.get("warnings") or ())}


def scan_state_of(directory):
    """读 `scan-state.json`（还没有扫描过时返回 None）。"""
    data = model_sync.read_json(model_sync.scan_state_path(directory))
    return data if isinstance(data, dict) else None


def scan_state_summary(state):
    """扫描状态 → 网页的 `scan.state` 段（当前缺口口径以它为准）。"""
    if not isinstance(state, dict):
        return None
    gaps = state.get("gaps") if isinstance(state.get("gaps"), dict) else {}
    counts = model_sync.gap_counts(gaps)
    return {"known": True, "job_id": state.get("job_id"),
            "finished": state.get("finished"),
            "checked_at": model_sync.iso_text(state.get("finished")),
            "version": state.get("version"), "generated_at": state.get("generated_at"),
            "race_ids": len(state.get("race_ids") or ()),
            "total": counts.get("total"), "covered": counts.get("covered"),
            "partial": counts.get("partial"), "unmodeled": counts.get("unmodeled"),
            "auto_candidates": counts.get("auto_candidates"),
            "manual_only": counts.get("manual_only"),
            "added_races": list(gaps.get("added_races") or ()),
            "offline_fallback": bool(state.get("offline_fallback"))}


def _build_changed(report):
    if report.get("changed"):
        return True
    return bool(report.get("added_files") or report.get("modified_files"))


def _scan_changed(report):
    if report.get("changed"):
        return True
    return bool(report.get("added_races"))


def reload_candidate(directory, reload_state=None):
    """最新一次**需要热重载**的成功任务 → `{job_id, kind, finished, reason}`，没有返回 None。

    判据：退出码 0、确实有变更（scan 有新精灵 / 新版本，build 有新增或修改的插件）、
    且这个 `job_id` 还没被 `SimContext.reload` 处理过（与 `reload_state["job_id"]` 比）。
    两个报告都看，取 `finished` 更晚的那个。
    """
    seen = (reload_state or {}).get("job_id")
    best = None
    rows = (("build", model_sync.latest_build_path(directory), _build_changed,
             "自动建模写出了新插件"),
            ("scan", model_sync.latest_scan_path(directory), _scan_changed,
             "扫描发现新精灵或新版本资源"))
    for kind, path, changed, reason in rows:
        report = model_sync.read_json(path)
        if not isinstance(report, dict):
            continue
        job_id = report.get("job_id")
        if not job_id or job_id == seen:
            continue
        if model_sync.int_or_none(report.get("exit_code")) != 0:
            continue
        if not changed(report):
            continue
        finished = model_sync.float_or_none(report.get("finished")) or 0.0
        if best is None or finished > best["finished"]:
            best = {"job_id": job_id, "kind": kind, "finished": finished, "reason": reason}
    return best


# ---------------------------------------------------------------- 启动


def paths_for(program_dir, cache_dir):
    """webserver / 脚本共用的目录（写进占位状态的 `args`，也进命令行）。"""
    return {"out": os.path.join(os.path.abspath(program_dir), "output"),
            "cache": os.path.abspath(cache_dir)}


def launch(program_dir, cache_dir, job_id, kind, args, runner=None):
    """拼 `tools/model/run_job.py` 的命令行并交给 `runner(args, False)`；返回命令行列表。

    **不需要管理员**（`need_admin=False` → `webjobs.default_runner` 用 `CREATE_NO_WINDOW`，不弹 UAC）。
    `--offline` / `--force` / `--agent-team` 是无值开关，命令行基础部分仍由
    `webjobs.launch_job` 拼（解释器 / 脚本 / `--job-dir` / `--job-id` / 工作目录）。
    """
    directory = jobs_dir(cache_dir)
    params = dict(args or {})
    run = runner or default_runner(program_dir)
    extra = [("kind", kind), ("cache", os.path.abspath(cache_dir)),
             ("out", os.path.abspath(params.get("out") or paths_for(program_dir, cache_dir)["out"])),
             ("program-dir", os.path.abspath(program_dir))]
    flags = []
    if kind == "scan":
        flags = [name for name in ("offline", "force") if params.get(name)]
    else:
        if params.get("dsh_script"):
            extra.append(("dsh-script", params["dsh_script"]))
        extra.append(("timeout", params.get("timeout") or DEFAULT_TIMEOUT))
        races = params.get("races") or []
        if races:
            extra.append(("races", ",".join(str(race) for race in races)))
        if params.get("agent_team"):
            flags.append("agent-team")
    seen = {}

    def instrumented(command, need_admin):
        final = list(command) + ["--" + name for name in flags]
        seen["command"] = final
        return run(final, need_admin)

    launch_job(program_dir, ("tools", "model", "run_job.py"), job_id, directory,
               instrumented, False, extra_args=extra)
    return seen.get("command", [])


def default_runner(program_dir):
    """默认启动方式：**不需要管理员**（无 UAC、无窗口）。"""
    return webjobs.default_runner(program_dir)


# ---------------------------------------------------------------- 网页状态总表


def status_summary(program_dir, cache_dir, enabled, running, reload_state=None, environ=None):
    """`/api/model/status` 的统一 JSON（只读文件，不加载官方资源、绝不启动任务）。

    返回：`auto_scan_enabled`、`dsh`、`running`、`scan`、`last_build`、
    `reload`、`notes`（另有 `jobs` / `kinds` / `job_dir` 给任务表用）。
    `running` 传任务字典就用它，否则从任务列表里找第一条在跑的。
    """
    directory = jobs_dir(cache_dir)
    jobs = list_jobs(directory, pid_alive, limit=20)
    current = running if isinstance(running, dict) else running_job(jobs)
    state = scan_state_of(directory)
    scan_report = summarize_scan(report_of(directory, None, "scan"))
    build_report = summarize_build(report_of(directory, None, "build"))
    dsh = dsh_availability(environ)
    reload = dict(reload_state or {})
    reload.setdefault("version", 0)
    reload.setdefault("job_id", None)
    reload.setdefault("reloaded_at", None)
    notes = []
    if not enabled:
        notes.append("自动探测已关闭（本服务未启用，或环境变量 %s=0）；可用手动扫描" % AUTO_SCAN_ENV)
    if not dsh["available"]:
        notes.append(dsh["reason"])
    if state is None and scan_report is None:
        notes.append("还没有扫描过官方资源：先点『扫描缺口』（会刷新 output/lingchu.json）")
    if program_dir and not os.path.isfile(os.path.join(os.path.abspath(program_dir),
                                                      "output", "lingchu.json")):
        notes.append("还没有 output/lingchu.json：扫描时会先导出图鉴（需要官方资源或本地缓存）")
    pending = reload_candidate(directory, reload)
    if pending is not None:
        notes.append("%s，尚未热重载（任务 %s）：打开模拟相关页面时会自动生效"
                     % (pending["reason"], pending["job_id"]))
    # 缺口明细（更新数据页要逐只列出来）：只透传分类结果里的两条清单，条目结构以
    # `model_sync.classify_gaps` 为准；没有 `scan-state.json`（或它没有 gaps）时是两个空列表。
    # 已有字段（known / state / report）一个字都不动，只追加 gaps。
    gaps_state = state.get("gaps") if isinstance(state, dict) else None
    gaps_state = gaps_state if isinstance(gaps_state, dict) else {}
    return {"auto_scan_enabled": bool(enabled), "dsh": dsh,
            "running": job_summary(current), "jobs": jobs, "kinds": dict(KINDS),
            "scan": {"known": bool(state is not None or scan_report is not None),
                     "state": scan_state_summary(state), "report": scan_report,
                     "gaps": {"auto_candidates": list(gaps_state.get("auto_candidates") or ()),
                              "manual_only": list(gaps_state.get("manual_only") or ())}},
            "last_build": build_report, "reload": reload,
            "job_dir": os.path.abspath(directory), "notes": notes}
