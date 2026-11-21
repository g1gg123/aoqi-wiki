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

    # 3) 全量自动扫榜：竞技场某战区前 50 / 排位赛前 100
    python tools/arena_rank/rank_capture.py auto --mode arena --field classic --zone 1 \\
        --top 50 --out capture/ --parse

    # 4) 只补指定名次（补漏）：只点 3、7、12 名
    python tools/arena_rank/rank_capture.py auto --mode arena --field classic --zone 1 \\
        --ranks 3,7,12 --out capture/ --parse

流程（sweep / auto）：
1. 开始 pktmon 抓包；
2. 提示你确认游戏已登录并停在起始页面，回车后倒计时；
3. 逐条执行宏里的点击（ESC 可中止）；
4. 停止抓包、转成 pcapng；
5. 可选：直接解析出排行榜与守阵数据（写 `job` 与 `source: "pcap"`，页面靠它们归任务）。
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


# 目标人数默认值：竞技场前 50、排位赛前 100
DEFAULT_TOP = {"arena": 50, "paiwei": 100}
# 名次上限：竞技场榜单只有 100 名，排位赛传说榜可以翻更多页
RANK_LIMIT = {"arena": 100, "paiwei": 2000}
FIELD_NAMES_CN = {"classic": "经典", "legend": "传奇"}


def parse_ranks(text, mode):
    """解析 `--ranks 3,7,12`（中英文逗号都认、去重升序）；没给返回 None。

    名次范围按模式校验（竞技场 1~100、排位赛 1~2000），越界抛 ValueError（中文原因）。
    """
    if not text:
        return None
    ranks = []
    for part in str(text).replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ranks.append(int(part))
        except ValueError:
            raise ValueError("--ranks 里有不是整数的名次：%s" % part)
    if not ranks:
        raise ValueError("--ranks 里没有有效名次")
    limit = RANK_LIMIT["arena" if mode == "arena" else "paiwei"]
    label = "竞技场" if mode == "arena" else "排位赛"
    bad = [rank for rank in ranks if rank < 1 or rank > limit]
    if bad:
        raise ValueError("%s名次需要在 1~%d 之间（收到 %s）"
                         % (label, limit, ",".join(str(rank) for rank in bad)))
    return sorted(set(ranks))


def build_job(mode, field, zone, top=None, ranks=None):
    """构造写进 rank-data 的 job（页面按它把数据归到 7 个任务之一）。

    job = {name, mode, field, zone, top}；给了 --ranks 时名字带「-补漏」，并附 ranks 列表。
    top 记目标人数（默认竞技场 50、排位赛 100），不是本次点了多少名。
    """
    top = int(top or DEFAULT_TOP["paiwei" if mode == "paiwei" else "arena"])
    if mode == "arena":
        if field not in FIELD_NAMES_CN:
            raise ValueError("arena 模式需要 --field（classic 或 legend）")
        if zone is None:
            raise ValueError("arena 模式需要 --zone（1~3）")
        try:
            zone = int(zone)
        except (TypeError, ValueError):
            raise ValueError("--zone 只能是 1~3")
        if not 1 <= zone <= 3:
            raise ValueError("--zone 只能是 1~3（三个战区之一）")
        name = "竞技场-%s-战区%d" % (FIELD_NAMES_CN[field], zone)
        job_field, job_zone = field, zone
    else:
        if top < 1:
            raise ValueError("--top 需要是正整数")
        name = "排位赛-传说榜"
        job_field, job_zone = None, None
    if ranks:
        name += "-补漏"
    job = {"name": name, "mode": mode, "field": job_field, "zone": job_zone, "top": top}
    if ranks:
        job["ranks"] = [int(rank) for rank in ranks]
    return job


def build_plan(mode, field, zone, top=None, ranks=None):
    """生成点击计划：给了 ranks 只点这些名次（补漏），否则扫前 top 名。"""
    if ranks:
        if mode == "arena":
            return sweep.plan_arena_ranks(field, zone, ranks)
        return sweep.plan_paiwei_ranks(ranks)
    if mode == "arena":
        return sweep.plan_arena(field, zone, top or DEFAULT_TOP["arena"])
    return sweep.plan_paiwei(top or DEFAULT_TOP["paiwei"])


def analysis_path(pcap):
    """抓包文件对应的解析结果路径：`xxx.pcapng` → `xxx-rank-data.json`。"""
    return os.path.splitext(pcap)[0] + "-rank-data.json"


def build_result(messages, pcap, ports, incomplete=False, warnings=None, job=None):
    """把已解码消息整理成 rank-data（纯函数，便于单测 job/source 落盘）。

    - 顶层 `source` 固定 `"pcap"`（内存采集是 `"memory"`，页面据此区分数据来源）；
    - `job` 有值就写进结果（`listen` 没有任务归属，不写 job）。
    """
    result = parse.extract_from_messages(messages)
    result["pcap"] = pcap
    result["ports"] = list(ports)
    result["incomplete"] = bool(incomplete)
    result["source"] = "pcap"
    if warnings:
        result["warnings"].extend(warnings)
    if job:
        result["job"] = dict(job)
    return result


def write_result(path, result):
    """写 rank-data JSON（自动建目录）；返回写入路径。"""
    _write_json(path, result)
    return path


def apply_click_plan_ranks(result, mode, ranks=None):
    """没有排行榜响应时按点击顺序还原名次（口径与 `mem_sweep._apply_ranks` 一致）。

    背景（2026-10-18 实机）：客户端在某次会话里已经打开过「详细榜单」时会走内存缓存，
    不再向服务器请求 `16_24_O`；于是抓包只有守阵（`16_24_F`）没有榜单。此时守阵的到达
    顺序就是点击顺序，可以还原名次，避免试点数据完全不可用。

    - 只在对应 section **没有** rank_lists 时启用（有真实榜单就不覆盖）；
    - 守阵按点击顺序编号；`rank_source = "click_plan"`；
    - 再合成一条 `synthetic` 榜单，让覆盖统计/页面能按名次显示；
    返回 (是否补了名次, 中文警告或 None)。
    """
    section = result["arena"] if mode == "arena" else result["qc"]
    if section.get("rank_lists"):
        return False, None
    defends = [item for item in (section.get("defends") or []) if isinstance(item, dict)]
    if not defends:
        return False, None
    expected = [int(rank) for rank in (ranks or [])]
    if not expected:
        expected = list(range(1, len(defends) + 1))
    entries = []
    linked = 0
    for index, defend in enumerate(defends):
        if defend.get("rank") is not None:
            continue
        rank = expected[index] if index < len(expected) else index + 1
        defend["rank"] = int(rank)
        defend["rank_source"] = "click_plan"
        linked += 1
        if defend.get("name"):
            entries.append({"rank": int(rank), "username": defend["name"], "synthetic": True})
    if not entries:
        return False, None
    entries.sort(key=lambda entry: entry["rank"])
    job = result.get("job") or {}
    section["rank_lists"].append({
        "order": -1,
        "cmd": "由点击顺序还原（未收到排行榜响应）",
        "path": [],
        "entries": entries,
        "meta": {"synthetic_from_plan": True, "mode": mode,
                 "field": job.get("field"), "zone": job.get("zone")},
    })
    warning = ("没有收到排行榜响应（客户端缓存时可能不再请求 16_24_O/16_6_10）："
               "已按点击顺序还原 %d 条守阵名次（rank_source=click_plan）；"
               "要拿到真实榜单请重启游戏（全新客户端会话）后再跑。" % linked)
    result.setdefault("warnings", []).append(warning)
    return True, warning


def do_check(title=None):
    print("== 环境检查 ==")
    print("仓库根目录：%s" % ROOT)
    print("管理员权限：%s" % ("是" if capture.is_admin() else "否（抓包需要管理员 PowerShell）"))
    try:
        win32.enable_dpi_awareness()
        hwnd = win32.find_window(title)
        width, height = win32.client_size(hwnd)
        vw, vh = ui.viewport_size(hwnd)
        target = ui.find_cef_target(hwnd)
        offset = ui.viewport_client_offset(hwnd)
        print("游戏窗口：%s（hwnd=%s，目标=%s，客户区 %dx%d，游戏视口 %dx%d，舞台偏移 %s）"
              % (win32.window_title(hwnd), hwnd, target, width, height, vw, vh, offset))
        try:
            hits, total, need = ui.probe_state(hwnd, "lobby")
            if need > 0:
                print("大厅指纹：命中 %d/%d（需要 %d）" % (hits, total, need))
        except Exception:  # noqa: BLE001 低权限下 PrintWindow 可能失败，不影响环境检查
            pass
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
        # listen 没有任务归属：只写 source: "pcap"，不写 job
        result = build_result(messages, pcap, ports, incomplete=incomplete, warnings=warnings)
        out = analysis_path(pcap)
        write_result(out, result)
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


def dedupe_defends(result):
    """同一玩家（uid，无 uid 用玩家名）重复出现的守阵只保留第一条；返回 (删除条数, 警告或 None)。

    背景（2026-10-18 全量实抓）：竞技场「更多排名」翻页后卡片显示变了，但「查看守阵」按钮仍
    打开第 1 页对应位置的玩家（客户端 bug），于是第 2~5 页会重复抓到第 1 页的 9 个人；
    排位赛翻页正常。重复条目会污染合并结果，这里直接去掉并给警告。
    """
    removed = 0
    for mode in ("arena", "qc"):
        section = result.get(mode) or {}
        defends = section.get("defends") or []
        seen = set()
        kept = []
        for item in defends:
            if not isinstance(item, dict):
                kept.append(item)
                continue
            key = item.get("uid")
            if key is None:
                key = item.get("name")
            if key is not None:
                if key in seen:
                    removed += 1
                    continue
                seen.add(key)
            kept.append(item)
        section["defends"] = kept
    warning = None
    if removed:
        warning = ("检测到 %d 条重复守阵（同一玩家被重复打开：竞技场「更多排名」翻页后按钮仍映射到"
                   "第 1 页的客户端 bug，显示的第 2~5 页实际打开第 1 页玩家）：已只保留每人一条，"
                   "竞技场实际只能覆盖每个战区前 14 名（详细榜单 1~5 + 更多排名第 1 页 6~14）。" % removed)
        result.setdefault("warnings", []).append(warning)
    return removed, warning


def _parse_and_report(pcap, ports, raw_dir=None, expect_arena_top=None, expect_qc_top=None,
                      job=None, mode=None, ranks=None):
    messages, warnings, incomplete = parse.decode_pcap(pcap, ports)
    result = build_result(messages, pcap, ports, incomplete=incomplete,
                          warnings=warnings, job=job)
    dedupe_defends(result)
    if mode:
        apply_click_plan_ranks(result, mode, ranks)
    out = analysis_path(pcap)
    write_result(out, result)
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
    try:
        ranks = parse_ranks(getattr(args, "ranks", None), args.mode)
        job = build_job(args.mode, args.field, args.zone, args.top, ranks)
        plan = build_plan(args.mode, args.field, args.zone, args.top, ranks)
    except ValueError as exc:
        print("参数错误：%s" % exc)
        return 2
    if ranks:
        print("补漏模式：只点 %s（共 %d 个名次）"
              % (",".join(str(rank) for rank in ranks), len(ranks)))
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
    if getattr(args, "foreground", False):
        print("当前为前台真鼠点击模式（ESC 可中止）。")
    else:
        print("点击会在后台投递，不会抢前台，你可以继续用电脑（ESC 可中止）。")
    if not getattr(args, "no_prompt", False):
        wait_enter("准备好了按回车开始……")
    else:
        print("（--no-prompt：%d 秒后自动开始）" % args.start_delay)
    for index in range(args.start_delay, 0, -1):
        print("%d 秒后开始……（ESC 取消）" % index)
        time.sleep(1)
    run_extra = {}
    if getattr(args, "title", None):
        run_extra["title"] = args.title
    if getattr(args, "foreground", False):
        run_extra["foreground"] = True
    try:
        executed, failures = sweep.run_plan(
            plan, log=print, assume_lobby=getattr(args, "assume_lobby", False),
            shot_dir=getattr(args, "shot_dir", None),
            verify=not getattr(args, "no_verify", False),
            **run_extra)
    finally:
        pcap = capture.stop_capture(etl, pcap)
    # ESC/连续失败中止时可能停在子页面：停抓包后尽力清场回大厅（不影响已抓数据）
    sweep.recover_after_abort(log=print, **run_extra)
    print("自动扫榜结束（执行 %d 次点击，状态校验失败 %d 次），抓包：%s"
          % (executed, failures, pcap))
    if args.parse:
        # 补漏模式只点了几个名次：不做「前 50/100」的全量目标核对（避免误报不足）
        expect_arena_top = None if ranks else (job["top"] if args.mode == "arena" else None)
        expect_qc_top = None if ranks else (job["top"] if args.mode == "paiwei" else None)
        _parse_and_report(pcap, ports, getattr(args, 'raw_dir', None),
                          expect_arena_top=expect_arena_top,
                          expect_qc_top=expect_qc_top, job=job,
                          mode=args.mode, ranks=ranks)
    return 0


def do_sweep(args):
    ports = [int(item) for item in args.ports.split(",") if item.strip()]
    macro_data, steps, size = macro.load_macro(args.macro)
    print("宏：%s（展开后 %d 步）" % (macro_data.get("name") or args.macro, len(steps)))
    win32.enable_dpi_awareness()
    target_title = getattr(args, "title", None) or macro_data.get("window_title")
    hwnd = win32.find_window(target_title)
    current = ui.viewport_size(hwnd)
    print("游戏窗口：%s（游戏视口 %dx%d）" % (win32.window_title(hwnd), current[0], current[1]))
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
    done = macro.run(steps, target_title, size, log=print,
                     background=not getattr(args, "foreground", False))
    pcap = capture.stop_capture(etl, pcap)
    print("自动点击完成 %d 步，抓包：%s" % (done, pcap))
    if args.parse:
        _parse_and_report(pcap, ports)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="排行榜/守阵数据抓取编排器")
    sub = parser.add_subparsers(dest="action", required=True)
    check_cmd = sub.add_parser("check", help="检查管理员权限、pktmon、游戏窗口、依赖")
    check_cmd.add_argument("--title", default=None, help="窗口标题子串（缺省自动识别 My/Air 奥奇）")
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
    auto.add_argument("--ranks", default=None,
                      help="只点指定名次（补漏用），例如 --ranks 3,7,12")
    auto.add_argument("--out", default="capture/")
    auto.add_argument("--ports", default="8000,8001")
    auto.add_argument("--parse", action="store_true")
    auto.add_argument("--dry-run", action="store_true", help="只打印点击步骤，不抓包不点击")
    auto.add_argument("--start-delay", type=int, default=5)
    auto.add_argument("--no-prompt", action="store_true", help="不等待回车，倒计时后自动开始（提权/无人值守用）")
    auto.add_argument("--assume-lobby", action="store_true",
                      help="大厅指纹判不出来时仍继续（只告警；确认游戏就在大厅、只是换了活动图时用）")
    auto.add_argument("--shot-dir", default=None,
                      help="把每个界面截几帧存到这里（界面改版后批量重建指纹用）")
    auto.add_argument("--no-verify", action="store_true",
                      help="巡游拍照模式：不校验界面、按固定节奏点击（配合 --shot-dir 用）")
    auto.add_argument("--raw-dir", default=None, help="把抓到的原始消息导出到该目录（首次实抓适配字段用）")
    auto.add_argument("--title", default=None, help="游戏窗口标题子串（缺省自动识别 My/Air 奥奇）")
    auto.add_argument("--foreground", action="store_true", help="改用前台真鼠点击")
    macro_cmd = sub.add_parser("sweep", help="抓包 + 执行自定义点击序列宏 + 解析")
    macro_cmd.add_argument("--macro", required=True, help="点击序列 JSON（macro.py 格式）")
    macro_cmd.add_argument("--out", default="capture/")
    macro_cmd.add_argument("--ports", default="8000,8001")
    macro_cmd.add_argument("--countdown", type=int, default=5)
    macro_cmd.add_argument("--parse", action="store_true")
    macro_cmd.add_argument("--title", default=None, help="覆盖宏里的游戏窗口标题子串")
    macro_cmd.add_argument("--foreground", action="store_true", help="改用前台真鼠点击")
    args = parser.parse_args(argv)
    if args.action == "check":
        return do_check(getattr(args, "title", None))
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
