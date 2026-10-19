# -*- coding: utf-8 -*-
"""背包与仓库灵初精灵更新的**任务包装器**：由查看器网页（`#/data` 的「更新背包和仓库灵初精灵」）
提权启动，跑一次 `roster_main.py` 的流程，并把状态与日志写到任务目录，供网页轮询显示。

用法（一般不用手敲，网页会用 `powershell Start-Process -Verb RunAs` 拉起本脚本）：

    python tools/roster/run_job.py --job-dir capture/roster-jobs --job-id 20261019-120000 [--code AQ…LEGEND]

- 不给 `--pcap` 就是现场抓包：先用 `pktmon` 开始抓包，窗口里提示「① 重新登录游戏（刷新背包）；
  ② 打开精灵仓库，逐只点开要读取的精灵；完成后按回车」，按回车后停止抓包并解析；
- 给了 `--pcap` 就直接解析已有抓包（端到端自测与手工复用）；`--out`/`--cache`/`--capture-dir`
  与命令行用法一致，不给就用程序目录下的 `output/`、`cache/`、`capture/`。

需要管理员权限（pktmon 抓包）：**不给 `--pcap` 时**先看管理员权限，不是管理员就直接写失败状态并退出，
不会去抓包，更不会自己提权（提权由网页那侧的 `Start-Process -Verb RunAs` 完成，UAC 由用户点「是」）；
给了 `--pcap` 只解析本地抓包，不需要管理员（与 `roster_main.py --pcap` 一致）。

窗口必须可见：用户在控制台里按回车才能停止抓包，所以 `roster_jobs.default_runner` 用
`-WindowStyle Normal`（不像守阵抓取那样最小化）。

状态文件 `<job-dir>/<job-id>.json`、日志 `<job-dir>/<job-id>.log` 都用 UTF-8；状态文件一律
「写临时文件再 `os.replace`」。`roster_main` 的输出**同时**进日志与这个控制台窗口（用户要看着它操作）。
"""
import argparse
import datetime
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import roster_main                                    # noqa: E402
from aoqi_client import capture                       # noqa: E402
from aoqi_sim import webjobs                          # noqa: E402

KIND = "roster"
KIND_NAME = "更新背包与仓库灵初精灵"
ADMIN_ERROR = "需要管理员权限（抓包用 pktmon）"


class _ArgumentParser(argparse.ArgumentParser):
    """argparse 默认的报错是英文；这里统一加上中文前缀（保持退出码 2）。"""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "参数错误：%s\n" % message)


class _Tee(object):
    """把写入同时发给原控制台与日志文件。

    `roster_main` 用 `print` 输出进度、用 `input` 提示按回车：两边都要看到，
    所以抓包期间把 `sys.stdout` 换成这个 tee（日志给网页，控制台给用户）。
    """

    def __init__(self, stream, log):
        self.stream = stream
        self.log = log

    def write(self, text):
        self.stream.write(text)
        self.log.write(text)
        self.log.flush()
        return len(text)

    def flush(self):
        try:
            self.stream.flush()
        except ValueError:                              # 控制台被关掉
            pass
        self.log.flush()

    def isatty(self):
        return False

    @property
    def encoding(self):
        return getattr(self.stream, "encoding", "utf-8")


def _append_log(path, lines):
    """追加日志行（UTF-8，立即 flush；窗口被关掉也能看到写到哪一行）。"""
    with open(path, "a", encoding="utf-8") as stream:
        for line in lines:
            stream.write(line + "\n")
        stream.flush()


def roster_argv(args):
    """包装器参数 → `roster_main.main` 的 argv（纯函数；只透传给了的参数）。"""
    argv = []
    for flag, value in (("--code", args.code), ("--out", args.out), ("--cache", args.cache),
                        ("--pcap", args.pcap), ("--capture-dir", args.capture_dir)):
        if value:
            argv += [flag, str(value)]
    return argv


def main(argv=None):
    parser = _ArgumentParser(description="背包与仓库灵初精灵更新的任务包装器（被提权运行）")
    parser.add_argument("--job-dir", required=True, help="任务目录（状态文件与日志都写这里）")
    parser.add_argument("--job-id", required=True, help="任务 id，形如 20261019-120000")
    parser.add_argument("--code", default=None, help="阵型代码（可选，给了就一并解析阵位）")
    parser.add_argument("--out", default=None, help="输出目录（默认程序目录下的 output）")
    parser.add_argument("--cache", default=None, help="资源缓存目录（默认程序目录下的 cache）")
    parser.add_argument("--pcap", default=None, help="读取已有的抓包文件；不传则现场抓包")
    parser.add_argument("--capture-dir", default=None, help="现场抓包的保存目录（默认程序目录下的 capture）")
    args = parser.parse_args(argv)

    job_dir = os.path.abspath(args.job_dir)
    job_id = args.job_id
    # 任务 id 一定要**先**校验：状态文件与日志的路径都是用 id 拼的，
    # 带 `\` 或 `..` 的 id 会把失败状态写到任务目录之外（网页永远只发合法 id，这里是兜底）。
    if not webjobs.JOB_ID_RE.match(job_id):
        print("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % job_id, file=sys.stderr)
        return 2
    os.makedirs(job_dir, exist_ok=True)
    state_path = os.path.join(job_dir, job_id + ".json")
    log_path = os.path.join(job_dir, job_id + ".log")
    admin = capture.is_admin()
    params = {"kind": KIND, "code": args.code, "out": args.out, "cache": args.cache,
              "pcap": args.pcap, "capture_dir": args.capture_dir}
    command = [sys.executable, os.path.join(ROOT, "roster_main.py")] + roster_argv(args)
    base = {"job_id": job_id, "kind": KIND, "args": params, "command": command, "pid": os.getpid(),
            "started": time.time(), "finished": None, "exit_code": None, "admin": admin,
            "log": job_id + ".log"}

    def fail(code, reason):
        """写失败状态并返回退出码（包装器自己的错误也要让网页看见）。"""
        _append_log(log_path, [reason])
        webjobs.write_state(state_path, dict(base, finished=time.time(), exit_code=code, error=reason))
        return code

    when = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _append_log(log_path, ["==== %s 开始 %s ====" % (KIND_NAME, when)])
    if not args.pcap and not admin:                      # 现场抓包才要管理员；--pcap 只解析本地文件
        return fail(2, ADMIN_ERROR)

    original = sys.stdout
    try:
        webjobs.write_state(state_path, base)            # 开始时先落一次（`finished`/`exit_code` 为 null）
        with open(log_path, "a", encoding="utf-8") as log:
            if hasattr(original, "reconfigure"):
                original.reconfigure(errors="replace")   # 控制台编码兜底（GBK 控制台不因个别字符崩）
            sys.stdout = _Tee(original, log)
            try:
                # 已经确认过管理员，不再让 roster_main 自己判一次
                code = roster_main.main(roster_argv(args), admin=lambda: True)
            finally:
                sys.stdout = original
    except BaseException as exc:                        # noqa: BLE001 - 含 argparse 的 SystemExit：也要留痕
        # `roster_main` 用的是标准 argparse：参数不认识会抛 SystemExit(2)（不是 Exception，
        # 只有 BaseException 抓得到），照它的退出码写状态，别让网页停在「中断」。
        code = exc.code if isinstance(exc, SystemExit) and isinstance(exc.code, int) else 1
        return fail(code, "运行更新失败：%s: %s" % (type(exc).__name__, exc))
    # bool 是 int 的子类：先排掉，避免写出 `exit_code: true`（网页会显示「失败（退出码 True）」）
    code = code if isinstance(code, int) and not isinstance(code, bool) else (0 if code else 1)
    _append_log(log_path, ["==== 退出码 %d ====" % code])
    webjobs.write_state(state_path, dict(base, finished=time.time(), exit_code=code))
    return code


if __name__ == "__main__":
    sys.exit(main())
