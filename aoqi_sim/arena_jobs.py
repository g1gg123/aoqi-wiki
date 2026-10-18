# -*- coding: utf-8 -*-
"""排行榜守阵的抓取任务：网页发起 → 提权运行 `tools/arena_rank/run_job.py` → 状态文件与日志。

规格 `docs/research/2026-10-18-排行榜守阵抓取入口与出场统计-规格.md` 第 A3 节。

本模块是纯函数 + 注入副作用：`alive_fn`、`runner` 都由调用方传入，测试里一律注入假函数，
**不真的提权、不起子进程**（`default_runner` 只在 webserver 里使用，测试不调用它）。

任务目录固定 `<capture_dir>/capture/arena-jobs/`：状态文件 `<job-id>.json`、日志 `<job-id>.log`。
网页**不能替用户点 UAC**：提权由 `default_runner` 里的 `Start-Process -Verb RunAs` 发起，
用户在 Windows 弹窗里点「是」后 `run_job.py` 才会用同名状态文件覆盖占位状态。
"""
import datetime
import json
import logging
import os
import re
import subprocess
import sys
import time

from . import arena

_LOG = logging.getLogger(__name__)

# 抓取种类（键与 `tools/arena_rank/run_job.py` 的 KINDS 一一对应）
KINDS = {
    "pilot": "5 人试点（经典战区1前5）",
    "sweep_all": "全量（经典/传奇各3战区前50 + 排位前100）",
    "task": "单个任务",
    "fill_missing": "按已有数据补漏",
    "dry_run": "只预览全量计划（不抓包、不需要管理员）",
}
ONLY_CHOICES = ("classic", "legend", "paiwei")
JOB_ID_RE = re.compile(r"^[0-9A-Za-z_-]+$")
RANKS_RE = re.compile(r"^[0-9,\-\s]+$")
PENDING_TIMEOUT = 120                        # 占位状态超过这么久还没被 run_job.py 覆盖 = 没启动起来
RUNNING_STATES = ("运行中", "等待提权")
NOT_STARTED = "未启动（UAC 被取消或超时）"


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


# ---------------------------------------------------------------- 请求参数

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
    return params


def new_job_id(now):
    """本地时间 → `YYYYMMDD-HHMMSS`；同秒重复时由调用方加 `-2`、`-3` 后缀。"""
    if hasattr(now, "strftime"):
        moment = now
    elif isinstance(now, (int, float)):
        moment = datetime.datetime.fromtimestamp(now)
    else:
        moment = datetime.datetime.now()
    return moment.strftime("%Y%m%d-%H%M%S")


# ---------------------------------------------------------------- 状态与日志

def _state_of(item, alive_fn, now):
    """一条状态文件的显示状态（规格 A3：四种 state + 等待提权 / 未启动）。"""
    if item.get("finished"):
        return "已结束" if _int_of(item.get("exit_code")) == 0 else "失败"
    pid = _int_of(item.get("pid"))
    if pid is None:
        started = _float_of(item.get("started"))
        if item.get("pending") and started is not None and now - started <= PENDING_TIMEOUT:
            return "等待提权"
        return NOT_STARTED
    try:
        alive = bool(alive_fn(pid))
    except Exception as exc:                            # noqa: BLE001 - 判活失败按「中断」处理
        _LOG.warning("判断进程 %s 是否存活失败：%s", pid, exc)
        alive = False
    return "运行中" if alive else "中断"


def list_jobs(job_dir, alive_fn, limit=20):
    """任务列表（按开始时间倒序，最多 `limit` 条），每项是状态文件内容加 `state`。

    状态文件读不了就跳过并记一条警告；目录不存在返回空列表。
    """
    jobs = []
    if not os.path.isdir(job_dir):
        return jobs
    now = time.time()
    for name in sorted(os.listdir(job_dir)):
        if not name.endswith(".json") or name.endswith(".tmp"):
            continue
        path = os.path.join(job_dir, name)
        try:
            with open(path, "r", encoding="utf-8") as stream:
                data = json.load(stream)
        except (OSError, ValueError) as exc:
            _LOG.warning("跳过读不了的任务状态文件 %s：%s", name, exc)
            continue
        if not isinstance(data, dict):
            _LOG.warning("跳过结构不认识的任务状态文件 %s", name)
            continue
        item = dict(data)
        item.setdefault("job_id", os.path.splitext(name)[0])
        item["state"] = _state_of(item, alive_fn, now)
        jobs.append(item)
    jobs.sort(key=lambda item: _float_of(item.get("started")) or 0.0, reverse=True)
    return jobs[:limit]


def running_job(jobs):
    """第一条还在跑（`运行中` / `等待提权`）的任务，没有就返回 None。"""
    for item in jobs or []:
        if item.get("state") in RUNNING_STATES:
            return item
    return None


def log_tail(job_dir, job_id, lines=80):
    """日志最后 N 行（UTF-8，坏字节用替换字符）。

    `job_id` 只允许 `[0-9A-Za-z_-]`，否则抛 `ValueError`（防目录穿越）；
    日志不存在时抛 `FileNotFoundError`（接口映射成 404）。
    """
    text = str(job_id or "")
    if not JOB_ID_RE.match(text):
        raise ValueError("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % job_id)
    if lines in (None, ""):
        count = 80
    else:
        count = _int_of(lines)
        if count is None:
            raise ValueError("日志行数应为整数：%s" % lines)
    count = max(1, min(500, count))
    path = os.path.join(job_dir, text + ".log")
    with open(path, "r", encoding="utf-8", errors="replace") as stream:
        content = stream.read()
    return content.splitlines()[-count:]


# ---------------------------------------------------------------- 进程判活

def _pid_alive_windows(pid):
    """Windows：`OpenProcess` + `GetExitCodeProcess`，`STILL_ACTIVE`（259）算活。"""
    import ctypes

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def pid_alive(pid):
    """进程是否还活着；拿不到句柄、参数不对或任何异常一律 False。"""
    number = _int_of(pid)
    if number is None or number <= 0:
        return False
    try:
        if os.name == "nt":
            return bool(_pid_alive_windows(number))
        os.kill(number, 0)                              # 非 Windows：信号 0 只做存在性检查
        return True
    except Exception:                                   # noqa: BLE001 - 判活失败按「不活」处理
        return False


# ---------------------------------------------------------------- 启动

def launch(program_dir, job_dir, job_id, params, runner):
    """拼 `run_job.py` 的参数并交给 `runner(args_list, need_admin)`；返回命令行列表。

    `need_admin = kind != "dry_run"`；提权与不提权的两种启动方式都在 `default_runner` 里。
    """
    script = os.path.join(os.path.abspath(program_dir), "tools", "arena_rank", "run_job.py")
    command = [sys.executable, script, "--job-dir", os.path.abspath(job_dir),
               "--job-id", job_id, "--kind", params.get("kind")]
    for key in ("only", "task", "ranks"):
        value = params.get(key)
        if value:
            command += ["--" + key, str(value)]
    if params.get("top"):
        command += ["--top", str(params["top"])]
    if params.get("out"):
        command += ["--out", str(params["out"])]
    runner(command, params.get("kind") != "dry_run")
    return command


def power_shell_quote(arg, for_arguments=False):
    """PowerShell 单引号字符串（内部单引号写成两个）。

    `for_arguments=True`（`-ArgumentList` 的元素）时，带空格/制表符的参数**再包一层双引号**：
    `Start-Process` 把数组元素用空格拼成命令行，不额外加引号的话带空格的路径会被拆成多个参数。
    `-FilePath`/`-WorkingDirectory` 直接收路径，不能加这层双引号（否则 PowerShell 会把 `"C` 当成盘符）。

    本机实测：`-ArgumentList` 用「逗号分隔的数组」可用；写成单个引号串时 PowerShell 会把
    `''a' 'b''` 解析成空串并报「ArgumentList 不能为空」。
    """
    text = str(arg)
    if for_arguments and any(char in text for char in " \t"):
        text = '"%s"' % text
    return "'%s'" % text.replace("'", "''")


def default_runner(program_dir):
    """默认启动方式（返回闭包）：需要管理员时走 UAC，不需要就静默起一个进程。

    - 需要管理员：`powershell Start-Process -Verb RunAs`（UAC 弹窗由用户点「是」），
      返回码非 0 → `RuntimeError("提权被取消或失败")`；
    - 不需要管理员：`subprocess.Popen(..., creationflags=CREATE_NO_WINDOW)`。
    """
    def run(args, need_admin):
        if need_admin:
            # 参数逐个用单引号包住（数组形式）
            pieces = [power_shell_quote(arg, for_arguments=True) for arg in args[1:]]
            list_part = " -ArgumentList %s" % ",".join(pieces) if pieces else ""
            command = ("Start-Process -FilePath %s%s -WorkingDirectory %s "
                       "-Verb RunAs -WindowStyle Minimized"
                       % (power_shell_quote(args[0]), list_part,
                          power_shell_quote(os.path.abspath(program_dir))))
            result = subprocess.run(["powershell", "-NoProfile", "-Command", command], timeout=60)
            if result.returncode != 0:
                raise RuntimeError("提权被取消或失败")
            return None
        flags = 0x08000000 if os.name == "nt" else 0     # CREATE_NO_WINDOW
        return subprocess.Popen(args, cwd=os.path.abspath(program_dir), creationflags=flags)

    return run
