# -*- coding: utf-8 -*-
"""排行榜守阵的抓取任务：网页发起 → 提权运行 `tools/arena_rank/run_job.py` → 状态文件与日志。

规格 `docs/research/2026-10-18-排行榜守阵抓取入口与出场统计-规格.md` 第 A3 节。

任务目录固定 `<capture_dir>/capture/arena-jobs/`：状态文件 `<job-id>.json`、日志 `<job-id>.log`。
通用部分（任务 id、状态判定、列表、日志尾部、进程判活、提权启动）在 `aoqi_sim/webjobs.py`，
背包/仓库更新（`aoqi_sim/roster_jobs.py`）共用同一套；本模块只留守阵自己的种类表、参数校验与命令行拼装。
原有公开名（`list_jobs`、`new_job_id`、`pid_alive`、`power_shell_quote`、`default_runner`…）照旧从本模块可用。
"""
import re

from . import arena
from .webjobs import (JOB_ID_RE, NOT_STARTED, PENDING_TIMEOUT, RUNNING_STATES,   # noqa: F401 - 兼容旧引用
                      _float_of, _int_of, _state_of, default_runner, launch_job, list_jobs,
                      log_tail, new_job_id, pending_state, pid_alive, power_shell_quote,
                      running_job, write_state)

# 抓取种类（键与 `tools/arena_rank/run_job.py` 的 KINDS 一一对应）
KINDS = {
    "pilot": "5 人试点（经典战区1前5）",
    "sweep_all": "全量（经典/传奇各3战区前50 + 排位前100）",
    "task": "单个任务",
    "fill_missing": "按已有数据补漏",
    "dry_run": "只预览全量计划（不抓包、不需要管理员）",
}
ONLY_CHOICES = ("classic", "legend", "paiwei")
RANKS_RE = re.compile(r"^[0-9,\-\s]+$")


def validate_request(body):
    """网页请求体 → 规范化参数（纯函数）；不合法抛 `ValueError`（中文原因）。

    校验：`kind` 在 `KINDS`；`only` 三选一；`task` 在 `arena.TASK_KEYS`；`ranks` 只含数字/逗号/连字符/空格；
    `top` 是 1~100 的整数；`kind=task` 必须有 `task`。空串按「没给」处理。
    """
    if not isinstance(body, dict):
        raise ValueError("请求体应为 JSON 对象")
    kind = body.get("kind")
    if kind not in KINDS:
        raise ValueError("未知的抓取种类：%s（可用：%s）" % (kind, "、".join(KINDS)))
    params = {"kind": kind}
    only = body.get("only")
    if only not in (None, ""):
        if only not in ONLY_CHOICES:
            raise ValueError("「只扫」只能是经典、传奇、排位之一（classic/legend/paiwei）：%s" % only)
        params["only"] = only
    task = body.get("task")
    if task not in (None, ""):
        if task not in arena.TASK_BY_KEY:
            raise ValueError("未知任务：%s（可用：%s）" % (task, "、".join(arena.TASK_KEYS)))
        params["task"] = task
    if kind == "task" and "task" not in params:
        raise ValueError("单个任务抓取需要选择任务（task）")
    ranks = body.get("ranks")
    if ranks not in (None, ""):
        text = str(ranks)
        for blank in (" ", "\t", "\r", "\n"):
            text = text.replace(blank, "")
        if not text or not RANKS_RE.match(text):
            raise ValueError("名次只允许数字、逗号和连字符（例如 1-5,8）：%s" % ranks)
        params["ranks"] = text
    top = body.get("top")
    if top not in (None, ""):
        number = _int_of(top)
        if number is None or not 1 <= number <= 100:
            raise ValueError("前 N 名（top）应为 1 到 100 的整数：%s" % top)
        params["top"] = number
    # 种类与参数的组合与 run_job.build_command 一致，提前拒绝，免得用户点完 UAC 才失败
    if "only" in params and kind not in ("sweep_all", "dry_run"):
        raise ValueError("只有全量抓取支持「只扫」：%s" % kind)
    if "task" in params and kind != "task":
        raise ValueError("只有单个任务支持选择任务：%s" % kind)
    if ("ranks" in params or "top" in params) and kind != "task":
        raise ValueError("只有单个任务支持指定名次或前 N 名：%s" % kind)
    title = body.get("title")
    if title not in (None, ""):
        text = str(title).strip()
        if text:
            if len(text) > 64 or any(ord(ch) < 32 for ch in text):
                raise ValueError("窗口标题（title）不能含控制字符且不超过 64 字：%s" % title)
            params["title"] = text
    if body.get("foreground"):
        params["foreground"] = True
    if body.get("assume_lobby"):
        params["assume_lobby"] = True
    return params


def launch(program_dir, job_dir, job_id, params, runner):
    """拼 `run_job.py` 的参数并交给 `runner(args_list, need_admin)`；返回命令行列表。

    `need_admin = kind != "dry_run"`；提权与不提权的两种启动方式都在 `webjobs.default_runner` 里。
    """
    extra = [("kind", params.get("kind"))]
    for key in ("only", "task", "ranks", "title"):
        if params.get(key):
            extra.append((key, params[key]))
    if params.get("top"):
        extra.append(("top", params["top"]))
    if params.get("out"):
        extra.append(("out", params["out"]))
    if params.get("foreground"):
        extra.append(("foreground", "1"))
    if params.get("assume_lobby"):
        extra.append(("assume-lobby", "1"))
    return launch_job(program_dir, ("tools", "arena_rank", "run_job.py"), job_id, job_dir,
                      runner, params.get("kind") != "dry_run", extra_args=extra)
