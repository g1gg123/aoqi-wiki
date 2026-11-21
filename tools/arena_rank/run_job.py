# -*- coding: utf-8 -*-
"""排行榜守阵抓取的**任务包装器**：由查看器网页（`#/arena` 的「自动抓取…」）提权启动，
跑一个抓取任务，并把状态与日志写到任务目录，供网页轮询显示。

用法（一般不用手敲，网页会用 `powershell Start-Process -Verb RunAs` 拉起本脚本）：

    python tools/arena_rank/run_job.py --job-dir capture/arena-jobs --job-id 20261018-113000 \
        --kind sweep_all --out capture/

- `--kind pilot`：5 人试点（经典战区 1 前 5）；
- `--kind sweep_all`：全量（经典/传奇各 3 战区前 50 + 排位前 100），`--only` 可只扫一类；
- `--kind task`：单个任务（`--task` 取 `aoqi_sim.arena.TASK_KEYS` 之一，可配 `--ranks`、`--top`）；
- `--kind fill_missing`：按已有数据补漏；
- `--kind dry_run`：只预览全量计划（不抓包、不需要管理员）。

除 `dry_run` 外都需要管理员权限（pktmon 抓包）；不是管理员就直接写失败状态并退出，
不会去跑子命令、更不会自己提权（提权由网页那侧的 Start-Process 完成，UAC 由用户点「是」）。

状态文件 `<job-dir>/<job-id>.json`、日志 `<job-dir>/<job-id>.log` 都用 UTF-8；
状态文件一律「写临时文件再 `os.replace`」，避免网页读到写了一半的 JSON。
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:                                       # 包导入（测试 / 从仓库根运行）
    from arena_rank import capture
except ImportError:                        # 直接运行脚本
    import capture  # type: ignore

from aoqi_sim.arena import TASK_BY_KEY, TASK_KEYS

# 抓取种类：与 `aoqi_sim/arena_jobs.py` 的 KINDS 一一对应（那里的值是给人看的说明文字）
KINDS = ("pilot", "sweep_all", "task", "fill_missing", "dry_run")

KIND_NAMES = {
    "pilot": "5 人试点（经典战区1前5）",
    "sweep_all": "全量（经典/传奇各3战区前50 + 排位前100）",
    "task": "单个任务",
    "fill_missing": "按已有数据补漏",
    "dry_run": "只预览全量计划（不抓包、不需要管理员）",
}

ONLY_CHOICES = ("classic", "legend", "paiwei")
JOB_ID_RE = re.compile(r"^[0-9A-Za-z_-]+$")
RANKS_RE = re.compile(r"^[0-9,\-\s]+$")

RANK_CAPTURE = "tools/arena_rank/rank_capture.py"
SWEEP_ALL = "tools/arena_rank/sweep_all.py"
FILL_MISSING = "tools/arena_rank/fill_missing.py"

ADMIN_ERROR = "需要管理员权限（抓包用 pktmon）"


class _ArgumentParser(argparse.ArgumentParser):
    """argparse 默认的报错是英文；这里统一加上中文前缀（保持退出码 2）。"""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "参数错误：%s\n" % message)


def _script(relative):
    """仓库根目录下的脚本绝对路径（子进程的工作目录就是仓库根）。"""
    return os.path.join(ROOT, *relative.split("/"))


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


def _bool_of(value):
    """兼容 bool / "1" / "true" / "yes" / "on" 为 True，其余为 False。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return False


def _validate_title(title):
    """校验可选窗口标题子串；空返回 None，含控制字符或超长抛 ValueError。"""
    if title in (None, ""):
        return None
    text = str(title).strip()
    if not text:
        return None
    if len(text) > 64 or any(ord(ch) < 32 for ch in text):
        raise ValueError("窗口标题（title）不能含控制字符且不超过 64 字：%r" % (title,))
    return text


def build_command(kind, out, only=None, task=None, ranks=None, top=None, python=None,
                  title=None, foreground=False, assume_lobby=False):
    """拼出子进程命令行（纯函数）。

    参数不合法抛 `ValueError`（中文原因）：未知种类、`only` 不在三选一、
    `ranks` 含数字/逗号/连字符/空格之外的字符、`top` 不是 1~100 的整数、
    `kind=task` 缺 `task` 或 `task` 不是 7 个任务之一、`title` 非法。
    """
    if kind not in KINDS:
        raise ValueError("未知的抓取种类：%s（可用：%s）" % (kind, "、".join(KINDS)))
    if only not in (None, "") and only not in ONLY_CHOICES:
        raise ValueError("「只扫」只能是经典、传奇、排位之一（classic/legend/paiwei）：%s" % only)
    if only and kind not in ("sweep_all", "dry_run"):
        raise ValueError("只有全量抓取支持「只扫」：%s" % kind)
    text_ranks = None
    if ranks not in (None, ""):
        text_ranks = str(ranks).strip()
        if not text_ranks or not RANKS_RE.match(text_ranks):
            raise ValueError("名次只允许数字、逗号、连字符和空格（例如 1-5,8）：%r" % (ranks,))
        if kind != "task":
            raise ValueError("只有单个任务支持指定名次：%s" % kind)
    if kind == "task":
        if not task:
            raise ValueError("单个任务（task）必须给出 task 参数")
        if task not in TASK_BY_KEY:
            raise ValueError("未知任务：%s（可用：%s）" % (task, "、".join(TASK_KEYS)))
    elif task:
        raise ValueError("只有单个任务支持 task 参数：%s" % task)
    number_top = None
    if top not in (None, ""):
        number_top = _int_of(top)
        if number_top is None or not 1 <= number_top <= 100:
            raise ValueError("前 N 名（top）应为 1 到 100 的整数：%r" % (top,))
        if kind != "task":
            raise ValueError("只有单个任务支持指定前 N 名：%s" % kind)
    clean_title = _validate_title(title)
    use_foreground = _bool_of(foreground)
    use_assume_lobby = _bool_of(assume_lobby)

    def _with_client_flags(command):
        if clean_title:
            command += ["--title", clean_title]
        if use_foreground:
            command += ["--foreground"]
        if use_assume_lobby:
            command += ["--assume-lobby"]
        return command

    exe = python or sys.executable
    if kind == "pilot":
        return _with_client_flags([exe, _script(RANK_CAPTURE), "auto", "--mode", "arena",
                                   "--field", "classic", "--zone", "1", "--top", "5",
                                   "--out", out, "--parse", "--no-prompt", "--start-delay", "8"])
    if kind == "sweep_all":
        command = [exe, _script(SWEEP_ALL), "--out", out]
        if only:
            command += ["--only", only]
        return _with_client_flags(command)
    if kind == "task":
        spec = TASK_BY_KEY[task]
        command = [exe, _script(RANK_CAPTURE), "auto", "--mode", spec["kind"]]
        if spec["kind"] == "arena":
            command += ["--field", spec["field"], "--zone", str(spec["zone"])]
        command += ["--top", str(number_top if number_top is not None else spec["top"])]
        if text_ranks:
            command += ["--ranks", text_ranks]
        return _with_client_flags(command + ["--out", out, "--parse", "--no-prompt",
                                             "--start-delay", "8"])
    if kind == "fill_missing":
        return _with_client_flags([exe, _script(FILL_MISSING), "--data", out])
    return [exe, _script(SWEEP_ALL), "--dry-run"]


def _write_json(path, data):
    """写状态文件：先写 `.tmp` 再 `os.replace`（网页不会读到半个 JSON）。"""
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=1)
    os.replace(temp, path)


def _append_log(path, lines):
    """追加日志行（UTF-8，立即 flush；窗口被关掉也能看到写到哪一行）。"""
    with open(path, "a", encoding="utf-8") as stream:
        for line in lines:
            stream.write(line + "\n")
        stream.flush()


def main(argv=None):
    parser = _ArgumentParser(description="排行榜守阵抓取的任务包装器（被提权运行）")
    parser.add_argument("--job-dir", required=True, help="任务目录（状态文件与日志都写这里）")
    parser.add_argument("--job-id", required=True, help="任务 id，形如 20261018-113000")
    parser.add_argument("--kind", required=True, help="抓取种类：%s" % "、".join(KINDS))
    parser.add_argument("--only", default=None, help="全量抓取只扫一类：classic/legend/paiwei")
    parser.add_argument("--task", default=None, help="单个任务：7 个任务 key 之一")
    parser.add_argument("--ranks", default=None, help="只点指定名次（补漏用），例如 1-5,8")
    parser.add_argument("--top", type=int, default=None, help="扫前多少名（1~100）")
    parser.add_argument("--out", default="capture/", help="抓包与数据输出目录")
    parser.add_argument("--title", default=None,
                        help="游戏窗口标题子串（缺省自动识别 My奥奇传说Pro / Air奥奇传说）")
    parser.add_argument("--foreground", nargs="?", const="1", default=None,
                        help="改用前台真鼠点击（Ruffle/部分窗口后台 PostMessage 无响应时启用）")
    parser.add_argument("--assume-lobby", dest="assume_lobby", nargs="?", const="1", default=None,
                        help="跳过大厅指纹校验（确认游戏已停在大厅时启用）")
    args = parser.parse_args(argv)
    use_foreground = _bool_of(args.foreground)
    use_assume_lobby = _bool_of(args.assume_lobby)

    job_dir = os.path.abspath(args.job_dir)
    job_id = args.job_id
    # 任务 id 一定要**先**校验：状态文件与日志的路径都是用 id 拼的，
    # 带 `\` 或 `..` 的 id 会把失败状态写到任务目录之外（网页永远只发合法 id，这里是兜底）。
    if not JOB_ID_RE.match(job_id):
        print("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % job_id, file=sys.stderr)
        return 2
    os.makedirs(job_dir, exist_ok=True)
    state_path = os.path.join(job_dir, job_id + ".json")
    log_path = os.path.join(job_dir, job_id + ".log")
    admin = capture.is_admin()
    started = time.time()
    job_args = {"kind": args.kind, "out": args.out, "only": args.only,
                "task": args.task, "ranks": args.ranks, "top": args.top}
    if args.title:
        job_args["title"] = args.title
    if use_foreground:
        job_args["foreground"] = True
    if use_assume_lobby:
        job_args["assume_lobby"] = True
    base = {"job_id": job_id, "kind": args.kind,
            "args": job_args,
            "command": [], "pid": os.getpid(), "started": started,
            "finished": None, "exit_code": None, "admin": admin,
            "log": job_id + ".log"}

    def fail(code, reason):
        """写失败状态并返回退出码（包装器自己的错误也要让网页看见）。"""
        _append_log(log_path, [reason])
        _write_json(state_path, dict(base, finished=time.time(), exit_code=code, error=reason))
        return code

    when = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _append_log(log_path, ["==== %s 开始 %s ====" % (KIND_NAMES.get(args.kind, args.kind), when)])
    try:
        command = build_command(args.kind, args.out, only=args.only, task=args.task,
                                ranks=args.ranks, top=args.top, title=args.title,
                                foreground=use_foreground, assume_lobby=use_assume_lobby)
    except ValueError as exc:
        return fail(2, "参数错误：%s" % exc)
    base["command"] = command
    if args.kind != "dry_run" and not admin:
        return fail(2, ADMIN_ERROR)
    _write_json(state_path, base)                       # 开始时先落一次（`finished`/`exit_code` 为 null）

    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True,
                                encoding="utf-8", errors="replace", env=env, bufsize=1)
        with open(log_path, "a", encoding="utf-8") as log:
            for line in proc.stdout or []:
                log.write(line.rstrip("\r\n") + "\n")
                log.flush()
            code = proc.wait()
    except Exception as exc:                            # noqa: BLE001 - 包装器自身异常也要留痕
        return fail(1, "启动或运行子进程失败：%s" % exc)
    _append_log(log_path, ["==== 退出码 %d ====" % code])
    _write_json(state_path, dict(base, finished=time.time(), exit_code=code))
    return code


if __name__ == "__main__":
    sys.exit(main())
