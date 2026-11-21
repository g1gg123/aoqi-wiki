# -*- coding: utf-8 -*-
"""一键扫全部：经典竞技场 3 战区前 50 + 传奇竞技场 3 战区前 50 + 排位赛前 100。

每个「战区」是一次独立的抓包会话（开始抓包 → 后台自动点击 → 停止抓包 → 解析），
结果写到 capture/ 下各自的 roster-*-rank-data.json（带 `job` 与 `source: "pcap"`），互不混淆。

用法（**管理员 PowerShell**，在 worktree 根目录，游戏已登录并停在大厅）：
    python tools/arena_rank/sweep_all.py --out capture/
    python tools/arena_rank/sweep_all.py --only classic      # 只扫经典 3 个战区
    python tools/arena_rank/sweep_all.py --only paiwei --top-paiwei 100
    python tools/arena_rank/sweep_all.py --dry-run           # 只打印计划

全程后台点击、不抢前台；任意时刻按 ESC 中止当前战区。预计 40~60 分钟。
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    from arena_rank import capture, parse, rank_capture, sweep, ui, win32
except ImportError:  # 直接运行脚本
    import capture  # type: ignore
    import parse  # type: ignore
    import rank_capture  # type: ignore
    import sweep  # type: ignore
    import ui  # type: ignore
    import win32  # type: ignore


def build_jobs(only, top_arena, top_paiwei):
    jobs = []
    if only in (None, "classic"):
        for zone in (1, 2, 3):
            jobs.append({"name": "竞技场-经典-战区%d" % zone, "mode": "arena",
                         "field": "classic", "zone": zone, "top": top_arena})
    if only in (None, "legend"):
        for zone in (1, 2, 3):
            jobs.append({"name": "竞技场-传奇-战区%d" % zone, "mode": "arena",
                         "field": "legend", "zone": zone, "top": top_arena})
    if only in (None, "paiwei"):
        jobs.append({"name": "排位赛-传说榜前100", "mode": "paiwei",
                     "field": None, "zone": None, "top": top_paiwei})
    return jobs


def run_one(job, out_dir, ports, raw_dir=None, assume_lobby=False, shot_dir=None,
            title=None, foreground=False, click_top=None):
    """执行一次「抓包 + 扫榜 + 解析」；返回 (pcap, data_json 或 None, failures, duplicates)。"""
    effective_top = min(int(job["top"]), int(click_top)) if click_top else int(job["top"])
    if job["mode"] == "arena":
        plan = sweep.plan_arena(job["field"], job["zone"], effective_top)
    else:
        plan = sweep.plan_paiwei(effective_top)
    etl, pcap = capture.default_paths(out_dir)
    print("\n" + "=" * 70)
    top_note = "（前 %d 名，已避开第 2 页起翻页 bug）" % effective_top if effective_top < int(job["top"]) else ""
    print("开始：%s%s（%d 步，约 %.1f 分钟）" % (job["name"], top_note, len(plan),
                                                sweep.estimate_seconds(plan) / 60.0))
    print("=" * 70)
    extra_kwargs = {}
    if title:
        extra_kwargs["title"] = title
    if foreground:
        extra_kwargs["foreground"] = True
    capture.start_capture(etl, ports)
    try:
        executed, failures = sweep.run_plan(plan, log=print, assume_lobby=assume_lobby,
                                            shot_dir=shot_dir, **extra_kwargs)
    finally:
        pcap = capture.stop_capture(etl, pcap)
    print("%s：点击 %d 次，状态校验失败 %d 次，抓包 %s"
          % (job["name"], executed, failures, pcap))
    data_json = None
    duplicates = 0
    if os.path.getsize(pcap) > 0:
        messages, warnings, incomplete = parse.decode_pcap(pcap, ports)
        result = parse.extract_from_messages(messages)
        result["job"] = job
        result["source"] = "pcap"
        result["pcap"] = pcap
        result["ports"] = ports
        result["incomplete"] = incomplete
        result["warnings"].extend(warnings)
        # 竞技场「更多排名」翻页 bug 会重复抓到第 1 页的玩家：先去重再按点击顺序补名次
        duplicates, _dup_warning = rank_capture.dedupe_defends(result)
        # 客户端缓存时可能不返回 16_24_O/16_6_10：按点击顺序还原名次（有榜单则不动）
        rank_capture.apply_click_plan_ranks(result, job["mode"])
        data_json = os.path.splitext(pcap)[0] + "-rank-data.json"
        with open(data_json, "w", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=1, default=str)
        if raw_dir:
            parse.dump_raw_messages(messages, os.path.join(raw_dir, job["name"]))
        print(parse.coverage_summary(result))
        if job["mode"] == "arena":
            checks = parse.validate_expected(result, arena_top=effective_top)
        else:
            checks = parse.validate_expected(result, qc_top=effective_top)
        print("目标核对：")
        for ok, text in checks:
            print("  [%s] %s" % ("通过" if ok else "不足", text))
        for warning in result["warnings"][:5]:
            print("警告：%s" % warning)
        print("数据：%s" % data_json)
    if failures:
        # 有失败步骤时任务可能停在子页面：尽量清场回大厅，避免下一个任务从半途开始
        sweep.recover_after_abort(log=print, **extra_kwargs)
    return pcap, data_json, failures, duplicates


def main(argv=None):
    parser = argparse.ArgumentParser(description="一键扫竞技场6战区前50 + 排位赛前100守阵")
    parser.add_argument("--out", default="capture/", help="抓包与数据输出目录")
    parser.add_argument("--ports", default="8000,8001")
    parser.add_argument("--only", choices=["classic", "legend", "paiwei"], default=None,
                        help="只扫其中一类（默认全部）")
    parser.add_argument("--top-arena", type=int, default=50)
    parser.add_argument("--top-paiwei", type=int, default=100)
    parser.add_argument("--dry-run", action="store_true", help="只打印各战区计划")
    parser.add_argument("--raw", action="store_true", help="额外导出原始消息（首次实抓调试用）")
    parser.add_argument("--start-delay", type=int, default=5)
    parser.add_argument("--assume-lobby", action="store_true",
                        help="大厅指纹判不出来时仍继续（只告警；确认游戏就在大厅、只是换了活动图时用）")
    parser.add_argument("--shot-dir", default=None,
                        help="把每个界面截几帧存到这里（界面改版后批量重建指纹用）")
    parser.add_argument("--title", default=None,
                        help="游戏窗口标题子串（缺省自动识别 My奥奇传说Pro / Air奥奇传说）")
    parser.add_argument("--foreground", action="store_true",
                        help="改用前台真鼠点击（Ruffle/部分窗口后台 PostMessage 无响应时启用）")
    args = parser.parse_args(argv)
    ports = [int(item) for item in args.ports.split(",") if item.strip()]
    jobs = build_jobs(args.only, args.top_arena, args.top_paiwei)
    if args.dry_run:
        for job in jobs:
            if job["mode"] == "arena":
                plan = sweep.plan_arena(job["field"], job["zone"], job["top"])
            else:
                plan = sweep.plan_paiwei(job["top"])
            print("%s：%d 次点击，约 %.1f 分钟"
                  % (job["name"], sweep.count_clicks(plan),
                     sweep.estimate_seconds(plan) / 60.0))
        total = 0.0
        for job in jobs:
            plan = (sweep.plan_arena(job["field"], job["zone"], job["top"])
                    if job["mode"] == "arena" else sweep.plan_paiwei(job["top"]))
            total += sweep.estimate_seconds(plan)
        print("合计 %d 个战区/榜单，预计 %.0f 分钟（不含抓包与加载余量）" % (len(jobs), total / 60.0))
        return 0
    if not capture.is_admin():
        print("抓包需要管理员权限：请在「以管理员身份运行」的 PowerShell 里执行。")
        return 2
    if not os.path.isdir(args.out):
        os.makedirs(args.out, exist_ok=True)
    win32.enable_dpi_awareness()
    try:
        hwnd = win32.find_window(args.title)
    except win32.Win32Error as exc:
        print("找不到游戏窗口：%s" % exc)
        return 2
    if not ui.wait_until_restored(hwnd, 600.0, print):
        print("窗口一直处于最小化状态，终止。")
        return 2
    size = ui.viewport_size(hwnd)
    try:
        ui.require_viewport(size)
    except ui.UiError as exc:
        print(exc)
        return 2
    try:
        win_title = win32.window_title(hwnd)
    except Exception:  # noqa: BLE001
        win_title = ""
    try:
        target = ui.find_cef_target(hwnd)
    except Exception:  # noqa: BLE001
        target = hwnd
    try:
        client_w, client_h = win32.client_size(hwnd)
    except Exception:  # noqa: BLE001
        client_w, client_h = size
    print("窗口：%s（hwnd=%s，目标=%s，客户区 %dx%d，游戏视口 %dx%d）"
          % (win_title or "<未知>", hwnd, target, client_w, client_h, size[0], size[1]))
    if not ui.require_state(hwnd, "lobby", timeout=3.0, log=print,
                            assume=args.assume_lobby, save_tag="not-lobby"):
        return 2
    mode_note = "前台真鼠点击模式（会短暂切到游戏窗口）" if args.foreground else "点击全部在后台投递（不抢前台）"
    print("共 %d 个任务，游戏窗口正常。%s，ESC 可中止当前战区。"
          % (len(jobs), mode_note))
    print("提示：整个流程约 40~60 分钟，期间可以正常使用电脑，但不要移动/缩放登录器窗口。")
    for index in range(args.start_delay, 0, -1):
        print("%d 秒后开始……" % index)
        time.sleep(1)
    summary = []
    raw_dir = os.path.join(args.out, "raw-messages") if args.raw else None
    arena_blocked = False
    for job in jobs:
        capped_top = None
        if job["mode"] == "arena" and arena_blocked and int(job["top"]) > sweep.ARENA_CLICKABLE_MAX_RANK:
            capped_top = sweep.ARENA_CLICKABLE_MAX_RANK
            print("\n提示：前面的竞技场任务已检测到「更多排名」第 2 页起翻页重复 bug，%s 改为只抓前 %d 名"
                  "（跳过第 %d~%d 名，避免重复点击）。"
                  % (job["name"], capped_top, capped_top + 1, int(job["top"])))
        ready, _elapsed = ui.wait_for_state(hwnd, "lobby", timeout=5.0)
        if ready is False:
            if args.assume_lobby:
                print("（--assume-lobby：未命中大厅指纹，按当前已在大厅继续执行 %s）" % job["name"])
            else:
                print("当前不在大厅（可能上一个战区没恢复到大厅），请手动回到大厅后按回车继续……")
                try:
                    input()
                except EOFError:
                    pass
        run_extra = {}
        if args.title:
            run_extra["title"] = args.title
        if args.foreground:
            run_extra["foreground"] = True
        if capped_top is not None:
            run_extra["click_top"] = capped_top
        pcap, data_json, failures, duplicates = run_one(job, args.out, ports, raw_dir,
                                                         args.assume_lobby, args.shot_dir,
                                                         **run_extra)
        item_summary = {"job": job["name"], "pcap": pcap,
                        "data": data_json, "state_failures": failures,
                        "duplicates": duplicates}
        if capped_top is not None:
            item_summary["capped_top"] = capped_top
        summary.append(item_summary)
        if job["mode"] == "arena" and duplicates >= 5 and not arena_blocked:
            arena_blocked = True
            rest_arena = sum(1 for item in jobs[jobs.index(job) + 1:]
                             if item["mode"] == "arena")
            print("\n警告：检测到 %d 条重复守阵（同一玩家被重复打开），判断为客户端「更多排名」"
                  "翻页 bug；后续 %d 个竞技场任务将自动改为只抓前 %d 名（跳过第 2 页起重复格子，"
                  "不再整区跳过；排位赛仍照常全量抓取）。"
                  % (duplicates, rest_arena, sweep.ARENA_CLICKABLE_MAX_RANK))
        time.sleep(2.0)
    summary_path = os.path.join(args.out, "sweep-all-summary.json")
    with open(summary_path, "w", encoding="utf-8") as stream:
        json.dump(summary, stream, ensure_ascii=False, indent=1)
    print("\n全部完成，汇总：%s" % summary_path)
    for item in summary:
        if item.get("skipped"):
            print("  %-16s 跳过（%s）" % (item["job"], item["skipped"]))
            continue
        extra = ""
        if item.get("capped_top"):
            extra += "，只抓前 %d 名" % item["capped_top"]
        if item.get("duplicates"):
            extra += "，重复守阵 %d 条" % item["duplicates"]
        print("  %-16s 失败校验 %d 次%s → %s"
              % (item["job"], item["state_failures"], extra, item["data"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
