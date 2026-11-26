# -*- coding: utf-8 -*-
"""网页发起的抓包任务的**通用层**：任务 id、状态文件、状态判定、日志尾部、进程判活与提权启动。

被两处使用（各自的种类表、参数校验与命令行拼装留在各自模块里）：

- `aoqi_sim/arena_jobs.py`：排行榜守阵抓取（`tools/arena_rank/run_job.py`，窗口最小化）；
- `aoqi_sim/roster_jobs.py`：背包与仓库精灵更新（`tools/roster/run_job.py`，窗口要可见：
  用户得在控制台里重新登录游戏、点开仓库精灵，最后按回车）。

本模块是纯函数 + 注入副作用：`alive_fn`、`runner` 都由调用方传入，测试里一律注入假函数，
**不真的提权、不起子进程**（`default_runner` 只在 webserver 里使用，测试不调用它）。

任务目录与状态文件由调用方给：状态文件 `<job_dir>/<job-id>.json`、日志 `<job_dir>/<job-id>.log`，
都写 UTF-8；状态文件一律「写临时文件再 `os.replace`」，避免网页读到写了一半的 JSON。

网页**不能替用户点 UAC**：提权由 `default_runner` 里的 `Start-Process -Verb RunAs` 发起，
用户在 Windows 弹窗里点「是」后包装器才会用同名状态文件覆盖占位状态。
"""
import datetime
import json
import logging
import os
import re
import subprocess
import sys
import time

_LOG = logging.getLogger(__name__)

# 任务 id：只允许 ASCII 安全字符（防目录穿越）。结尾用 `\Z` 而不是 `$`——`$` 还允许结尾一个换行。
JOB_ID_RE = re.compile(r"^[0-9A-Za-z_\-]+\Z")
PENDING_TIMEOUT = 120                        # 占位状态超过这么久还没被包装器覆盖 = 没启动起来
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
    """一条状态文件的显示状态（「已结束 / 失败 / 运行中 / 中断 / 等待提权 / 未启动」）。"""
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


def pending_state(job_id, kind, args, started=None):
    """「已发起、还没被包装器接管」的占位状态（`pid` 为 null、`pending` 为真）。"""
    return {"job_id": job_id, "kind": kind, "args": dict(args or {}),
            "pid": None, "started": time.time() if started is None else started,
            "finished": None, "exit_code": None, "pending": True}


def write_state(path, data):
    """写状态文件：先写 `.tmp` 再 `os.replace`（网页不会读到半个 JSON）。"""
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=1)
    os.replace(temp, path)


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

_WIN_KERNEL32 = None


def _win_kernel32():
    """独立 kernel32 WinDLL 实例并补齐 64 位句柄签名（不污染全局 ctypes.windll）。"""
    global _WIN_KERNEL32
    if _WIN_KERNEL32 is None:
        import ctypes
        import ctypes.wintypes as wt

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wt.HANDLE
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.GetExitCodeProcess.restype = wt.BOOL
        k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
        k32.CloseHandle.restype = wt.BOOL
        k32.CloseHandle.argtypes = [wt.HANDLE]
        _WIN_KERNEL32 = k32
    return _WIN_KERNEL32


def _pid_alive_windows(pid):
    """Windows：`OpenProcess` + `GetExitCodeProcess`，`STILL_ACTIVE`（259）算活。"""
    import ctypes
    import ctypes.wintypes as wt

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = _win_kernel32()
    handle = kernel32.OpenProcess(process_query_limited_information, False, int(pid))
    if not handle:
        return False
    try:
        code = wt.DWORD()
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


def default_runner(program_dir, window_style="Minimized"):
    """默认启动方式（返回闭包）：需要管理员时走 UAC，不需要就静默起一个进程。

    - 需要管理员：`powershell Start-Process -Verb RunAs`（UAC 弹窗由用户点「是」），
      返回码非 0 → `RuntimeError("提权被取消或失败")`；
    - 不需要管理员：`subprocess.Popen(..., creationflags=CREATE_NO_WINDOW)`。

    `window_style` 是提权窗口的样式：守阵抓取后台跑，用 `"Minimized"`；
    背包/仓库更新要用户在控制台窗口里按回车，必须用 `"Normal"`（最小化就点不到）。
    """
    def run(args, need_admin):
        if need_admin:
            # 参数逐个用单引号包住（数组形式）
            pieces = [power_shell_quote(arg, for_arguments=True) for arg in args[1:]]
            list_part = " -ArgumentList %s" % ",".join(pieces) if pieces else ""
            command = ("Start-Process -FilePath %s%s -WorkingDirectory %s "
                       "-Verb RunAs -WindowStyle %s"
                       % (power_shell_quote(args[0]), list_part,
                          power_shell_quote(os.path.abspath(program_dir)), window_style))
            result = subprocess.run(["powershell", "-NoProfile", "-Command", command], timeout=60)
            if result.returncode != 0:
                raise RuntimeError("提权被取消或失败")
            return None
        flags = 0x08000000 if os.name == "nt" else 0     # CREATE_NO_WINDOW
        return subprocess.Popen(args, cwd=os.path.abspath(program_dir), creationflags=flags)

    return run


def launch_job(program_dir, script_parts, job_id, job_dir, runner, need_admin, extra_args=None):
    """拼包装器命令行并交给 `runner(args_list, need_admin)`；返回命令行列表。

    `script_parts` 是程序目录下的脚本相对路径（如 `("tools", "roster", "run_job.py")`）；
    `extra_args` 是附加参数（`(名, 值)` 列表，值为 None/"" 的跳过）。
    """
    command = [sys.executable, os.path.join(os.path.abspath(program_dir), *script_parts),
               "--job-dir", os.path.abspath(job_dir), "--job-id", job_id]
    for key, value in (extra_args or []):
        if value in (None, ""):
            continue
        command += ["--" + str(key), str(value)]
    runner(command, need_admin)
    return command
