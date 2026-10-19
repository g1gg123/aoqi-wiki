# -*- coding: utf-8 -*-
"""背包与仓库灵初精灵的更新任务：网页发起 → 提权运行 `tools/roster/run_job.py` → 状态文件与日志。

规格 `docs/superpowers/specs/2026-10-19-更新数据页-design.md`（更新数据页）。

任务目录固定 `<capture_dir>/capture/roster-jobs/`：状态文件 `<job-id>.json`、日志 `<job-id>.log`
（与相邻的 `arena-jobs/` 一样，不会被 `arena.FILE_PATTERNS` 当成采集数据）。

通用部分（任务 id、状态判定、列表、日志尾部、进程判活、提权启动）在 `aoqi_sim/webjobs.py`，
与 `aoqi_sim/arena_jobs.py` 共用；两处抓包都用 pktmon，所以「同一时间只允许一个任务」由 webserver
跨 `arena-jobs/`、`roster-jobs/` 两个目录判断。

与守阵抓取不同的两点：

- 一律需要管理员（pktmon 抓包），没有 `dry_run` 那种免提权的种类；
- 提权窗口必须**可见**（`-WindowStyle Normal`）：用户要在控制台窗口里重新登录游戏或逐只点开仓库精灵，
  最后按回车停止抓包，最小化就点不到。
"""
from aoqi_client.formation_code import FormationCodeError, decode

from . import webjobs
from .webjobs import (launch_job, list_jobs, log_tail, new_job_id,   # noqa: F401 - webserver 直接用这些
                      pid_alive, running_job)

KINDS = {"roster": "更新背包与仓库灵初精灵（重新登录游戏或点开仓库精灵，管理员抓包）"}


def validate_request(body):
    """网页请求体 → 规范化参数（纯函数）；不合法抛 `ValueError`（中文原因）。

    `kind` 必须是 `roster`；`code` 可选（阵型代码 `AQ…LEGEND`），给了就先按官方格式解析，
    解析不了**在弹 UAC 之前**就拒绝；`code` 两端空白去掉，空串按「没给」处理。
    """
    if not isinstance(body, dict):
        raise ValueError("请求体应为 JSON 对象")
    kind = body.get("kind")
    if kind not in KINDS:
        raise ValueError("未知的更新种类：%s（可用：%s）" % (kind, "、".join(KINDS)))
    params = {"kind": "roster"}
    code = body.get("code")
    if code not in (None, ""):
        if not isinstance(code, str):
            raise ValueError("阵型代码应为字符串：%s" % (code,))
        text = code.strip()
        if text:
            try:
                decode(text)
            except FormationCodeError as exc:
                raise ValueError("阵型代码有误：%s" % exc)
            params["code"] = text
    return params


def launch(program_dir, job_dir, job_id, params, runner):
    """拼 `tools/roster/run_job.py` 的参数并交给 `runner(args_list, True)`；返回命令行列表。

    背包/仓库更新一律需要管理员（pktmon 抓包），没有免提权的分支。
    `out`/`cache`/`capture_dir` 由 webserver 按 `SimContext` 算好放进 `params`，这里原样透传：
    写出的 `output/roster.json` 必须就是查看器读的那一份（`--roster-dir`/`--capture-dir`/`--cache`
    非默认时也一样），所以不能漏。
    """
    extra = [("code", params.get("code")), ("out", params.get("out")),
             ("cache", params.get("cache")), ("capture-dir", params.get("capture_dir"))]
    return launch_job(program_dir, ("tools", "roster", "run_job.py"), job_id, job_dir,
                      runner, True, extra_args=extra)


def default_runner(program_dir):
    """提权启动，窗口**可见**（用户要在那个控制台窗口里按回车停止抓包）。"""
    return webjobs.default_runner(program_dir, window_style="Normal")
