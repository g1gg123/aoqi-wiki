# -*- coding: utf-8 -*-
"""免管理员「全自动多轮采集 + 补漏」总控。

核心经验（2026-10-17 实测）：
- 深扫模式（--deep）在**全新游戏会话**里能稳定抓到本步骤的守阵响应和排行榜；
- 长时间运行的会话里内存有大量旧帧、堆地址复用会让新响应被误判 → 每轮开始前**重启游戏**最稳；
- 每一轮：合并已有结果 → 只补「缺的名次」（没有数据的战区就整区扫）→ 合并，循环直到完整或轮数上限。

用法（游戏可以停在任意界面；脚本会自己重启登录器并自动登录）：
    python tools/arena_rank/mem_auto.py --max-cycles 4 --dir capture/deep

注意：会结束/重启 My奥奇传说Pro 进程，请勿同时手动操作游戏。
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

try:
    from arena_rank import mem_capture, mem_fill, mem_merge, sweep, ui, win32
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from arena_rank import mem_capture, mem_fill, mem_merge, sweep, ui, win32

DEFAULT_ZONE_JOBS = [
    ("arena", "classic", 1), ("arena", "classic", 2), ("arena", "classic", 3),
    ("arena", "legend", 1), ("arena", "legend", 2), ("arena", "legend", 3),
    ("paiwei", None, None),
]


def _find_exe(exe_dir=None):
    if exe_dir:
        candidates = [exe_dir]
    else:
        desktop_alx = os.path.join(os.path.expanduser("~"), "Desktop", "alx")
        candidates = [
            os.path.join(desktop_alx, "My奥奇（64-bit）"),
            os.path.join(desktop_alx, "My奥奇(64-bit)"),
            os.path.join(desktop_alx, "air-aoqi"),
        ]
    known_names = ("My奥奇传说Pro 3.5.0.exe", "My奥奇传说Pro 3.3.8.exe",
                   "Air奥奇传说.exe", "AirAoqi.exe")
    for directory in candidates:
        if not os.path.isdir(directory):
            continue
        for name in known_names:
            exe = os.path.join(directory, name)
            if os.path.isfile(exe):
                return directory, exe
        try:
            matches = sorted(
                item for item in os.listdir(directory)
                if item.lower().endswith(".exe")
                and ("my奥奇传说" in item.lower() or "air奥奇传说" in item.lower())
            )
        except OSError:
            matches = []
        if matches:
            return directory, os.path.join(directory, matches[-1])
    raise SystemExit("找不到 My奥奇传说Pro 或 Air奥奇传说 可执行文件（可用 --exe-dir 指定）")


def _kill_game(log=print, title=None):
    root_pid = mem_capture.find_window_pid(title)
    if not root_pid:
        return
    log("结束当前游戏进程树（根进程 %d）……" % root_pid)
    children = mem_capture.list_descendant_pids(root_pid)
    for pid in children:
        subprocess.call(["taskkill", "/PID", str(pid), "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)


def _blind_login(log=print, timeout=180.0, title=None, foreground=False):
    """登录器会记住账号：按「START → 奥奇账号登录 → 快速开始游戏 → 进入奥奇传说」盲点，直到大厅。"""
    start = time.time()
    hwnd = None
    while time.time() - start < 60:
        try:
            hwnd = win32.find_window(title)
        except win32.Win32Error:
            hwnd = None
        if hwnd:
            break
        time.sleep(2)
    if not hwnd:
        log("等不到游戏窗口")
        return False
    _, target, size = ui.game_window(title)
    try:
        clicker = ui.Clicker(target, top=hwnd, foreground=True) if foreground else ui.Clicker(target, top=hwnd)
    except Exception as exc:  # noqa: BLE001
        log("拿不到目标窗口：%s" % exc)
        return False
    sequence = [((472, 469), 4.0), ((517, 496), 5.0), ((482, 517), 6.0), ((440, 318), 4.0)]
    # 启动时可能弹「健康游戏忠告（1/2，知道了）」「适龄提示」等确认框
    dialog_confirms = [(482, 369), (500, 370), (610, 305)]
    attempt = 0
    while time.time() - start < timeout:
        if ui.match_state(hwnd, "lobby"):
            log("已进入大厅")
            return True
        if sweep.ensure_lobby(title, timeout=3.0, foreground=foreground):
            log("已进入大厅")
            return True
        for point in dialog_confirms:
            clicker.click(point[0], point[1])
            time.sleep(0.7)
            if ui.match_state(hwnd, "lobby"):
                log("已进入大厅")
                return True
        point, wait = sequence[attempt % len(sequence)]
        attempt += 1
        clicker.click(point[0], point[1])
        time.sleep(wait)
    log("自动登录超时")
    ui.save_current(hwnd, "auto-login-failed")
    return False


def restart_game(exe_dir, exe, log=print, title=None, foreground=False):
    _kill_game(log, title=title)
    log("重新启动登录器……")
    subprocess.Popen([exe], cwd=exe_dir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(22)
    return _blind_login(log, title=title, foreground=foreground)


def run_sweep(args_list, out_dir, log_path, log=print, title=None, foreground=False):
    command = [sys.executable, "-u", os.path.join("tools", "arena_rank", "mem_sweep.py")]
    command += args_list + ["--out", out_dir, "--deep"]
    if title:
        command += ["--title", title]
    if foreground:
        command += ["--foreground"]
    log("执行：%s" % " ".join(command))
    with open(log_path, "a", encoding="utf-8") as stream:
        stream.write("\n==== %s ====\n" % " ".join(command))
        stream.flush()
        code = subprocess.call(command, stdout=stream, stderr=subprocess.STDOUT,
                               cwd=os.getcwd())
    log("退出码 %d" % code)
    return code


def collect_results(directories):
    return mem_fill.collect_results(directories)


def find_gaps(directories):
    merged, _report = mem_merge.merge(collect_results(directories))
    gaps = []
    for key, bucket in merged["arena"].items():
        top = int(bucket.get("top") or 50)
        ranks = set(defend.get("rank") for defend in bucket["defends"].values()
                    if defend.get("rank") is not None)
        missing = [rank for rank in range(1, top + 1) if rank not in ranks]
        gaps.append({"mode": "arena", "field": bucket.get("field"),
                     "zone": bucket.get("zone"), "top": top, "missing": missing})
    for key, bucket in merged["paiwei"].items():
        top = int(bucket.get("top") or 100)
        ranks = set(defend.get("rank") for defend in bucket["defends"].values()
                    if defend.get("rank") is not None)
        missing = [rank for rank in range(1, top + 1) if rank not in ranks]
        gaps.append({"mode": "paiwei", "top": top, "missing": missing})
    return gaps, merged


def build_jobs(gaps):
    """没有数据的战区整区扫；有数据的战区只补缺的名次。"""
    jobs = []
    seen = set()
    for gap in gaps:
        if gap["mode"] == "arena":
            key = ("arena", gap["field"], gap["zone"])
        else:
            key = ("paiwei",)
        if key in seen:
            continue
        seen.add(key)
        if gap["mode"] == "arena":
            base = ["--mode", "arena", "--field", str(gap["field"]),
                    "--zone", str(gap["zone"])]
        else:
            base = ["--mode", "paiwei"]
        if len(gap["missing"]) >= max(1, int(gap["top"] * 0.5)):
            base += ["--top", str(gap["top"])]
        else:
            base += ["--top", str(gap["top"]),
                     "--ranks", ",".join(str(rank) for rank in gap["missing"])]
        jobs.append(base)
    return jobs


def main(argv=None):
    parser = argparse.ArgumentParser(description="免管理员全自动多轮采集/补漏（会重启游戏）")
    parser.add_argument("--dir", default="capture/deep", help="结果目录")
    parser.add_argument("--exe-dir", default=None, help="登录器目录（默认自动找 My/Air 奥奇）")
    parser.add_argument("--max-cycles", type=int, default=4)
    parser.add_argument("--log", default="capture/mem-auto-log.txt")
    parser.add_argument("--title", default=None, help="游戏窗口标题子串（缺省自动识别 My/Air 奥奇）")
    parser.add_argument("--foreground", action="store_true", help="改用前台真鼠点击")
    args = parser.parse_args(argv)
    exe_dir, exe = _find_exe(args.exe_dir)
    os.makedirs(args.dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.log) or ".", exist_ok=True)
    logfile = open(args.log, "a", encoding="utf-8")

    def log(message):
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), message)
        print(line)
        logfile.write(line + "\n")
        logfile.flush()

    log("自动采集开始，结果目录 %s，最多 %d 轮" % (args.dir, args.max_cycles))
    for cycle in range(1, args.max_cycles + 1):
        gaps, merged = find_gaps([args.dir])
        total_missing = sum(len(gap["missing"]) for gap in gaps)
        log("第 %d 轮：共缺 %d 条守阵" % (cycle, total_missing))
        for gap in gaps:
            if gap["mode"] == "arena":
                log("  %s 战区%s：缺 %d 条" % (gap["field"], gap["zone"],
                                             len(gap["missing"])))
            else:
                log("  排位赛：缺 %d 条" % len(gap["missing"]))
        if total_missing == 0:
            log("全部完整，结束")
            break
        if not restart_game(exe_dir, exe, log, title=args.title, foreground=args.foreground):
            log("重启/登录失败；等 60 秒后重试")
            time.sleep(60)
            if not restart_game(exe_dir, exe, log, title=args.title, foreground=args.foreground):
                log("第二轮重启仍失败，跳过本轮")
                continue
        jobs = build_jobs(gaps)
        log("本轮任务 %d 个" % len(jobs))
        for index, job_args in enumerate(jobs, 1):
            log("---- 任务 %d/%d：%s ----" % (index, len(jobs), " ".join(job_args)))
            if not sweep.ensure_lobby(args.title, timeout=45, foreground=args.foreground):
                log("清场失败，尝试重新登录")
                if not _blind_login(log, title=args.title, foreground=args.foreground):
                    log("登录失败，跳过任务")
                    continue
            run_sweep(job_args, args.dir, args.log, log,
                      title=args.title, foreground=args.foreground)
            time.sleep(1.0)
        # 每轮结束合并
        merged, report = mem_merge.merge(collect_results([args.dir]))
        with open(os.path.join("capture", "mem-merged.json"), "w", encoding="utf-8") as stream:
            json.dump(merged, stream, ensure_ascii=False, indent=1, default=str)
        log("本轮结束，当前覆盖：")
        for line in report:
            log("  " + line)

    gaps, merged = find_gaps([args.dir])
    total_missing = sum(len(gap["missing"]) for gap in gaps)
    log("最终剩余缺口：%d 条" % total_missing)
    logfile.close()
    return 0 if total_missing == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
