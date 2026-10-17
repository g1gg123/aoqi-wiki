# -*- coding: utf-8 -*-
"""排行榜/守阵数据抓取编排器：抓包 + 自动点击 + 解析一条龙。

用法（**管理员 PowerShell**，在 worktree 根目录）：
    # 0) 先检查环境（是否管理员、pktmon、窗口、依赖）
    python tools/arena_rank/rank_capture.py check

    # 1) 纯抓包模式：自己手动点，用来验证协议字段
    python tools/arena_rank/rank_capture.py listen --out capture/

    # 2) 自动点击模式：按宏点击，结束后自动解析
    python tools/arena_rank/rank_capture.py sweep --out capture/ \\
        --macro tmp/macros/arena-detail-zone1.json --parse

流程（sweep）：
1. 开始 pktmon 抓包；
2. 提示你确认游戏已登录并停在起始页面，回车后倒计时；
3. 逐条执行宏里的点击（ESC 可中止）；
4. 停止抓包、转成 pcapng；
5. 可选：直接解析出排行榜与守阵数据。
"""
import argparse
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
    from arena_rank import capture, macro, parse, sweep, ui, win32
except ImportError:  # 兼容直接运行脚本
    import capture  # type: ignore
    import macro  # type: ignore
    import parse  # type: ignore
    import sweep  # type: ignore
    import ui  # type: ignore
    import win32  # type: ignore


def do_check():
    print("== 环境检查 ==")
    print("仓库根目录：%s" % ROOT)
    print("管理员权限：%s" % ("是" if capture.is_admin() else "否（抓包需要管理员 PowerShell）"))
    try:
        win32.enable_dpi_awareness()
        hwnd = win32.find_window(win32.default_game_title())
        width, height = win32.client_size(hwnd)
        print("游戏窗口：%s（hwnd=%s，客户区 %dx%d）"
              % (win32.window_title(hwnd), hwnd, width, height))
    except win32.Win32Error as exc:
        print("游戏窗口：未找到（%s）" % exc)
    try:
        import aoqi_client  # noqa: F401
        print("解析依赖：aoqi_client 可用")
    except ImportError as exc:
        print("解析依赖：不可用（%s）" % exc)
    return 0


def wait_enter(prompt):
    try:
        input(prompt)
    except EOFError:
        pass


def do_listen(args):
    ports = [int(item) for item in args.ports.split(",") if item.strip()]
    etl, pcap = capture.default_paths(args.out)
    capture.start_capture(etl, ports)
    print("抓包已开始（端口 %s）。" % ",".join(str(port) for port in ports))
    print("请在游戏里手动操作（打开排行榜、逐页点查看守阵），完成后回到这里。")
    wait_enter("完成后按回车停止抓包……")
    pcap = capture.stop_capture(etl, pcap)
    if args.parse:
        messages, warnings, incomplete = parse.decode_pcap(pcap, ports)
        result = parse.extract_from_messages(messages)
        result["pcap"] = pcap
        result["ports"] = ports
        result["incomplete"] = incomplete
        result["warnings"].extend(warnings)
        out = os.path.splitext(pcap)[0] + "-rank-data.json"
        _write_json(out, result)
        print(parse.coverage_summary(result))
        print("写出 %s" % out)
    return 0


def _write_json(path, data):
    import json
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=1, default=str)


def _parse_and_report(pcap, ports, raw_dir=None, expect_arena_top=None, expect_qc_top=None):
    messages, warnings, incomplete = parse.decode_pcap(pcap, ports)
    result = parse.extract_from_messages(messages)
    result["pcap"] = pcap
    result["ports"] = ports
    result["incomplete"] = incomplete
    result["warnings"].extend(warnings)
    out = os.path.splitext(pcap)[0] + "-rank-data.json"
    _write_json(out, result)
    if raw_dir:
        parse.dump_raw_messages(messages, raw_dir)
        print("原始消息已导出：%s" % raw_dir)
    print(parse.coverage_summary(result))
    checks = parse.validate_expected(result, arena_top=expect_arena_top, qc_top=expect_qc_top)
    if checks:
        print("\n目标核对：")
        for ok, text in checks:
            print("  [%s] %s" % ("通过" if ok else "不足", text))
    if incomplete:
        print("\n警告：抓包不完整（%s），结果可能缺数据。" % incomplete)
    for warning in result["warnings"][:10]:
        print("警告：%s" % warning)
    print("写出 %s" % out)
    return out


def do_auto(args):
    """抓包 + 后台自动扫榜 +（可选）解析。"""
    ports = [int(item) for item in args.ports.split(",") if item.strip()]
    if args.mode == "arena":
        if not args.field or not args.zone:
            print("arena 模式需要 --field 与 --zone")
            return 2
        plan = sweep.plan_arena(args.field, args.zone, args.top or 50)
    else:
        plan = sweep.plan_paiwei(args.top or 100)
    if args.dry_run:
        sweep.run_plan(plan, dry_run=True)
        return 0
    if not capture.is_admin():
        print("抓包需要管理员权限：请在「以管理员身份运行」的 PowerShell 里执行本命令。")
        return 2
    etl, pcap = capture.default_paths(args.out)
    capture.start_capture(etl, ports)
    print("抓包已开始（端口 %s），ETL：%s" % (",".join(str(port) for port in ports), etl))
    print("请确认游戏停在【大厅（主页）】。")
    print("点击会在后台投递，不会抢前台，你可以继续用电脑（ESC 可中止）。")
    if not getattr(args, "no_prompt", False):
        wait_enter("准备好了按回车开始……")
    else:
        print("（--no-prompt：%d 秒后自动开始）" % args.start_delay)
    for index in range(args.start_delay, 0, -1):
        print("%d 秒后开始……（ESC 取消）" % index)
        time.sleep(1)
    try:
        executed, failures = sweep.run_plan(plan, log=print)
    finally:
        pcap = capture.stop_capture(etl, pcap)
    print("自动扫榜结束（执行 %d 次点击，状态校验失败 %d 次），抓包：%s"
          % (executed, failures, pcap))
    if args.parse:
        if args.mode == "arena":
            _parse_and_report(pcap, ports, getattr(args, 'raw_dir', None),
                              expect_arena_top=args.top or 50)
        else:
            _parse_and_report(pcap, ports, getattr(args, 'raw_dir', None),
                              expect_qc_top=args.top or 100)
    return 0


def do_sweep(args):
    ports = [int(item) for item in args.ports.split(",") if item.strip()]
    macro_data, steps, size = macro.load_macro(args.macro)
    print("宏：%s（展开后 %d 步）" % (macro_data.get("name") or args.macro, len(steps)))
    win32.enable_dpi_awareness()
    hwnd = win32.find_window(macro_data.get("window_title") or win32.default_game_title())
    current = win32.client_size(hwnd)
    print("游戏窗口：%s（客户区 %dx%d）" % (win32.window_title(hwnd), current[0], current[1]))
    if size and (abs(current[0] - size[0]) > 2 or abs(current[1] - size[1]) > 2):
        print("客户区尺寸与宏记录不一致（宏 %dx%d）：请恢复窗口大小或重新校准。" % (size[0], size[1]))
        return 2
    etl, pcap = capture.default_paths(args.out)
    capture.start_capture(etl, ports)
    print("抓包已开始（端口 %s），ETL：%s" % (",".join(str(port) for port in ports), etl))
    wait_enter("请把游戏切到起始页面（例如竞技场主面板），然后按回车开始自动点击……")
    if args.countdown:
        for index in range(args.countdown, 0, -1):
            print("%d 秒后开始……（ESC 取消）" % index)
            time.sleep(1)
    done = macro.run(steps, macro_data.get("window_title"), size, log=print)
    pcap = capture.stop_capture(etl, pcap)
    print("自动点击完成 %d 步，抓包：%s" % (done, pcap))
    if args.parse:
        _parse_and_report(pcap, ports)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="排行榜/守阵数据抓取编排器")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("check", help="检查管理员权限、pktmon、游戏窗口、依赖")
    listen = sub.add_parser("listen", help="只抓包，不自动点击（手动操作游戏）")
    listen.add_argument("--out", default="capture/")
    listen.add_argument("--ports", default="8000,8001")
    listen.add_argument("--parse", action="store_true")
    auto = sub.add_parser("auto", help="抓包 + 后台自动扫榜（竞技场前50/排位前100）+ 解析")
    auto.add_argument("--mode", choices=["arena", "paiwei"], required=True)
    auto.add_argument("--field", choices=["classic", "legend"], default=None,
                      help="竞技场：经典/传奇")
    auto.add_argument("--zone", type=int, default=None, help="竞技场战区序号 1~3")
    auto.add_argument("--top", type=int, default=None, help="扫前多少名（默认 50/100）")
    auto.add_argument("--out", default="capture/")
    auto.add_argument("--ports", default="8000,8001")
    auto.add_argument("--parse", action="store_true")
    auto.add_argument("--dry-run", action="store_true", help="只打印点击步骤，不抓包不点击")
    auto.add_argument("--start-delay", type=int, default=5)
    auto.add_argument("--no-prompt", action="store_true", help="不等待回车，倒计时后自动开始（提权/无人值守用）")
    auto.add_argument("--raw-dir", default=None, help="把抓到的原始消息导出到该目录（首次实抓适配字段用）")
    macro_cmd = sub.add_parser("sweep", help="抓包 + 执行自定义点击序列宏 + 解析")
    macro_cmd.add_argument("--macro", required=True, help="点击序列 JSON（macro.py 格式）")
    macro_cmd.add_argument("--out", default="capture/")
    macro_cmd.add_argument("--ports", default="8000,8001")
    macro_cmd.add_argument("--countdown", type=int, default=5)
    macro_cmd.add_argument("--parse", action="store_true")
    args = parser.parse_args(argv)
    if args.action == "check":
        return do_check()
    if args.action == "auto" and args.dry_run:
        return do_auto(args)
    if not capture.is_admin():
        print("需要管理员权限：请在「以管理员身份运行」的 PowerShell 里执行本命令。")
        return 2
    if args.action == "listen":
        return do_listen(args)
    if args.action == "auto":
        return do_auto(args)
    return do_sweep(args)


if __name__ == "__main__":
    sys.exit(main())
