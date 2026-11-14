# -*- coding: utf-8 -*-
"""免管理员的扫榜采集：后台点击 + 只读扫描进程内存收集下行帧 → 解析出榜单/守阵。

与 `rank_capture.py auto` 的区别只有一个数据来源：
- `rank_capture.py auto` 用 pktmon 抓包（需要管理员）；
- `mem_sweep.py` 用「只读进程内存」拿同样的下行明文帧（不需要管理员）。

点击流程、状态校验、解析、输出格式基本一致（都走 `sweep.py` + `parse.py`）。

实现方式：每执行完一个「有数据返回」的步骤（查看守阵/详细榜单/排行榜/翻页），
立刻同步扫一轮游戏进程内存，把新出现的下行帧记到该步骤名下。这样：
- 每条 16_24_F / 16_6_2 都能对应到「查看第 N 名守阵」，名次直接从点击计划得到；
- 翻页时的 16_6_10 分页消息顺序也天然正确（按步骤顺序）；
- 即使某条榜单响应没扫到，守阵名次也能按点击计划还原（数据完整性不受影响）。

用法（在 worktree 根目录；游戏先登录并停在大厅）：
    python tools/arena_rank/mem_sweep.py --mode arena --field classic --zone 1 --top 5
    python tools/arena_rank/mem_sweep.py --mode arena --field legend --zone 1 --top 50
    python tools/arena_rank/mem_sweep.py --mode paiwei --top 100
"""
import argparse
import json
import os
import re
import sys
import threading
import time

try:
    from arena_rank import mem_capture, parse, sweep, ui, win32
except ImportError:  # 从 tools/arena_rank 目录直接运行时
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from arena_rank import mem_capture, parse, sweep, ui, win32

DEFEND_CMDS = ("16_24_F", "16_6_2")
# 这些步骤会把「有数据返回」的请求发出去，执行后扫一次内存
SCAN_KEYWORDS = ("详细榜单", "排行榜", "传说榜", "页签", "排位赛", "竞技场", "更多排名")

RANK_NOTE = re.compile(r"查看第 (\d+) 名守阵")
CLOSE_NOTE = re.compile(r"关闭第 (\d+) 名守阵")


def _job_name(args):
    suffix = ""
    ranks = getattr(args, "rank_list", None)
    if ranks:
        suffix = "-fill%d" % len(ranks)
    if args.mode == "arena":
        return "arena-%s-zone%d-top%d%s" % (args.field, args.zone, args.top or 50, suffix)
    return "paiwei-top%d%s" % (args.top or 100, suffix)


def build_plan(args):
    ranks = getattr(args, "rank_list", None)
    if ranks:
        if args.mode == "arena":
            return sweep.plan_arena_ranks(args.field, args.zone, ranks)
        return sweep.plan_paiwei_ranks(ranks)
    if args.mode == "arena":
        return sweep.plan_arena(args.field, args.zone, args.top or 50)
    return sweep.plan_paiwei(args.top or 100)


def _should_scan(step):
    note = step.get("note") or ""
    if RANK_NOTE.search(note):     # 「查看第 N 名守阵」：守阵响应
        return True
    return any(keyword in note for keyword in SCAN_KEYWORDS)


QC_PAGE_NOTE = re.compile(r"到第 (\d+) 页")


def _build_rank_map(records, args):
    """从抓到的排行榜响应构建「玩家名 → 名次」映射。

    - 竞技场 16_24_O 响应里直接带名次；
    - 排位赛 16_6_10 按「到第 N 页」的步骤上下文还原每页 4 人的名次。
    """
    rank_map = {}
    if args.mode == "arena":
        arena_lists = [message for message in records if message.get("_cmd") == "16_24_O"]
        own_zone_lists = [message for message in arena_lists if message.get("_rank_list_step") is not None]
        if own_zone_lists:
            arena_lists = own_zone_lists
        for message in arena_lists:
            decoded = parse.find_arena_rank_zone(message)
            if not decoded:
                continue
            _path, entries, _meta = decoded
            for entry in entries:
                rank = entry.get("rank")
                if not rank:
                    continue
                for key_name in ("username", "nick_name", "nick_name_card"):
                    value = entry.get(key_name)
                    if value:
                        rank_map.setdefault(value, int(rank))
    else:
        pages = {}
        for message in records:
            if message.get("_cmd") != "16_6_10":
                continue
            page = message.get("_page")
            payload = message.get("p") or {}
            items = payload.get("rl")
            if page is None or not isinstance(items, list):
                continue
            pages.setdefault(int(page), items)
        for page in sorted(pages):
            for index, item in enumerate(pages[page]):
                username = item.get("n") if isinstance(item, dict) else None
                if username:
                    rank_map.setdefault(username, (int(page) - 1) * 4 + index + 1)
    return rank_map


def _prepare_records(records, args):
    """丢掉「另一种模式」的守阵消息；本模式的全部保留，名次交给排行榜按名字关联。"""
    other_cmd = "16_6_2" if args.mode == "arena" else "16_24_F"
    kept = []
    dropped = 0
    for message in records:
        if message.get("_cmd") == other_cmd:
            dropped += 1
            continue
        kept.append(message)
    if dropped:
        print("过滤另一种模式的旧守阵消息：%d 条" % dropped)
    return kept


def _apply_ranks(result, records, args):
    """给守阵挂名次：优先用排行榜响应的「玩家名 → 名次」，没有排行榜时退回点击计划顺序。"""
    section = result["arena"] if args.mode == "arena" else result["qc"]
    mode_cmd = "16_24_F" if args.mode == "arena" else "16_6_2"
    rank_map = _build_rank_map(records, args)
    if rank_map:
        print("排行榜映射：%d 个玩家名 → 名次" % len(rank_map))
    else:
        print("没扫到排行榜响应，退回按点击顺序补名次")
    defends = section["defends"]
    expected = [message.get("_plan_rank") for message in records
                if message.get("_cmd") == mode_cmd and "_plan_rank" in message]
    by_name = {}
    matched_by_list = 0
    matched_by_plan = 0
    for index, defend in enumerate(defends):
        name = defend.get("name")
        if not name:
            continue
        rank = rank_map.get(name)
        if rank is None and index < len(expected):
            rank = expected[index]
        if rank is not None:
            defend["rank"] = int(rank)
            if name in rank_map:
                defend["rank_source"] = "rank_list"
                matched_by_list += 1
            else:
                defend["rank_source"] = "click_plan"
                matched_by_plan += 1
        defend["mode"] = "arena" if args.mode == "arena" else "paiwei"
        if args.mode == "arena":
            defend["field"] = args.field
            defend["zone"] = args.zone
        current = by_name.get(name)
        if current is None or (current.get("rank") is None and defend.get("rank") is not None):
            by_name[name] = defend
    print("名次来源：排行榜名字匹配 %d 条，点击顺序兜底 %d 条" % (matched_by_list, matched_by_plan))
    ranked = sorted([defend for defend in by_name.values() if defend.get("rank")],
                    key=lambda defend: defend["rank"])
    for defend in ranked:
        defend.setdefault("context", 0)
    section["defends"] = ranked
    if not section["rank_lists"] and ranked:
        # 用玩家名+名次补一个「榜单」，让覆盖统计完整
        entries = [{"rank": defend["rank"], "username": defend["name"], "synthetic": True}
                   for defend in ranked]
        section["rank_lists"].append({
            "order": -1,
            "cmd": "由排行榜/点击顺序还原",
            "path": [],
            "entries": entries,
            "meta": {"synthetic_from_plan": True, "field": args.field, "zone": args.zone},
        })
    if len(ranked) != len(expected) and not rank_map:
        print("提示：守阵 %d 条、计划点击 %d 次" % (len(ranked), len(expected)))
    return len(ranked)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="免管理员扫榜采集：后台点击 + 只读进程内存收集下行消息")
    parser.add_argument("--mode", choices=["arena", "paiwei"], required=True)
    parser.add_argument("--field", choices=["classic", "legend"], default=None,
                        help="竞技场：经典(classic) / 传奇(legend)")
    parser.add_argument("--zone", type=int, default=None, help="竞技场战区序号 1~3")
    parser.add_argument("--top", type=int, default=None, help="扫前多少名（默认竞技场50、排位100）")
    parser.add_argument("--out", default="capture/", help="输出目录（默认 capture/，已 gitignore）")
    parser.add_argument("--poll", type=float, default=0.4, help="内存轮询间隔（秒，后台模式用）")
    parser.add_argument("--title", default=None, help="窗口标题子串（缺省自动识别 My/Air 奥奇）")
    parser.add_argument("--foreground", action="store_true", help="改用前台真鼠点击")
    parser.add_argument("--raw-dir", default=None, help="把收集到的消息导出到该目录")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不点击不采集")
    parser.add_argument("--deep", action="store_true",
                        help="可靠模式：每个数据步骤后全扫所有进程全部分配区域（慢但捕获率高）")
    parser.add_argument("--fast", action="store_true",
                        help="快速模式：不做 Flash 插件进程全扫兜底（更快，覆盖率略低）")
    parser.add_argument("--ranks", default=None,
                        help="只扫指定名次（补漏用），例如 --ranks 3,7,12")
    args = parser.parse_args(argv)
    if args.mode == "arena":
        if not args.field or not args.zone:
            parser.error("arena 模式需要 --field 与 --zone")
        args.top = args.top or 50
    else:
        args.top = args.top or 100
    args.rank_list = None
    if args.ranks:
        args.rank_list = sorted(set(int(part) for part in args.ranks.replace("，", ",").split(",")
                                    if part.strip()))
        if not args.rank_list:
            parser.error("--ranks 里没有有效名次")
    plan = build_plan(args)
    if args.dry_run:
        sweep.run_plan(plan, dry_run=True, title=args.title)
        return 0

    os.makedirs(args.out, exist_ok=True)
    name = _job_name(args)
    hwnd = win32.find_window(args.title)
    root_pid = mem_capture.find_window_pid(args.title)
    if not root_pid:
        print("找不到游戏进程，请确认登录器已打开游戏。")
        return 2
    print("游戏窗口 hwnd=%s（%s），根进程 PID=%s" % (hwnd, win32.window_title(hwnd), root_pid))
    foreground = bool(getattr(args, "foreground", False))
    if not ui.match_state(hwnd, "lobby"):
        # 被踢下线/停在登录页时，先用登录器记住的账号自动重登
        if not sweep.recover_login(args.title, log=print, foreground=foreground):
            print("无法回到游戏大厅，退出。")
            return 2
    deep = bool(getattr(args, "deep", False))
    if deep:
        # 可靠模式：预热时把所有进程（含 Flash 插件）全量扫一遍做基线，
        # 之后每个「有数据返回」的步骤都同步全扫一遍所有进程的全部分配区域。
        collector = mem_capture.MemoryFrameCollector(
            root_pid, poll=args.poll, hot_only_large_mb=1e9, max_region_mb=0)
        print("深扫预热（全部进程全区域，约 10~20 秒）……")
        warmup_start = time.time()
        for warmup_pid in collector.all_pids:
            collector.scan_process_full(warmup_pid)
        print("深扫预热完成 %.1fs；进程：%s" % (time.time() - warmup_start, collector.all_pids))
        collector.pids = []
        flash_pids = []
    else:
        # 包含 Flash 插件进程：预热时全扫它并学习热点区域，之后每次扫描只扫其热点区域（很快）
        collector = mem_capture.MemoryFrameCollector(root_pid, poll=args.poll, hot_only_large_mb=1000)
        print("预热（含 Flash 插件进程，约 10~20 秒）……")
        collector.warmup()
        flash_pids = sorted(collector.hot_only_pids)
        print("Flash 插件进程（只扫热点区域）：%s" % flash_pids)
        # 只保留真正出现过帧的进程（通常是浏览器主进程和网络服务进程），
        # 这样一次全扫约 1 秒，可以持续高频跑。
        scan_pids = [pid for pid in collector.pids if collector.hot_regions.get(pid)]
        if not scan_pids:
            scan_pids = collector.pids
        collector.pids = scan_pids
        print("实际扫描进程：%s（一次全扫约 1 秒）" % scan_pids)

    lock = threading.Lock()
    stop_event = threading.Event()
    step_times = []       # [(步骤号, 说明, 时间)]
    records = []          # [(步骤号, 消息)]，最后按步骤号排序
    seen_digests = set()  # 同一条响应在内存里有多份副本，按内容去重
    scanned_steps = [0]
    last_defend_rank = [None]   # 最近一次「查看/关闭第 N 名守阵」的 N
    captured_ranks = set()      # 本次已经采到守阵的名次（避免同一名次重复计入）
    pending_miss = [None]       # 刚点开但还没扫到守阵响应的名次（下一步关闭时再补扫）

    def _current_step(found_at):
        with lock:
            current = None
            for index, _note, timestamp in step_times:
                if timestamp <= found_at:
                    current = index
                else:
                    break
            return current

    def _note_of(step_index):
        with lock:
            for index, note, _timestamp in step_times:
                if index == step_index:
                    return note
        return ""

    def add_item(item, step_index=None):
        message = item["message"]
        # 按「解码后的内容」去重：同一条响应在内存里有多份副本，
        # 不同副本的 AMF3 字符串表编码可能不同（原始字节不同、内容相同）。
        canonical = json.dumps(message, sort_keys=True, ensure_ascii=False, default=str)
        with lock:
            if canonical in seen_digests:
                return
            seen_digests.add(canonical)
        found_at = item.get("_found_at") or time.time()
        if step_index is None:
            step_index = _current_step(found_at)
        note = _note_of(step_index) if step_index is not None else ""
        if message.get("_cmd") == "16_24_O":
            if "详细榜单" in (note or ""):
                # 当前战区的排行榜响应（用于和内存里其它战区的旧响应区分）
                message["_rank_list_step"] = step_index
            else:
                # 后续步骤扫到的多是旧排行的碎片副本，已经有一份就不再记
                with lock:
                    have_rank_list = any(entry.get("_cmd") == "16_24_O"
                                         and entry.get("_rank_list_step") is not None
                                         for _order, entry in records)
                if have_rank_list:
                    return
        if message.get("_cmd") == "16_6_10":
            # 排位赛传说榜：记下这是第几页（名次 = (页-1)*4 + 序号 + 1）
            page_match = QC_PAGE_NOTE.search(note or "")
            if page_match:
                message["_page"] = int(page_match.group(1))
            elif "查看排行榜" in (note or ""):
                message["_page"] = 1
        if message.get("_cmd") in DEFEND_CMDS:
            # 迟到的守阵帧经常是在「关闭第 N 名守阵」甚至下一步才被扫到，
            # 用「查看/关闭第 N 名」或最近一次守阵步骤来补名次（之后还会被排行榜映射覆盖）。
            match = RANK_NOTE.search(note or "") or CLOSE_NOTE.search(note or "")
            rank = int(match.group(1)) if match else last_defend_rank[0]
            if rank is not None:
                message["_plan_rank"] = rank
        order = step_index if step_index is not None else 10 ** 9
        with lock:
            records.append((order, message))
        print("    内存采集：%s（步骤 %s：%s）"
              % (message.get("_cmd"), step_index, note or "收尾扫描"))

    def scan_worker():
        """后台持续全扫（一次约 1 秒），抓瞬时出现的下行帧。"""
        while not stop_event.is_set():
            try:
                items = collector.scan_once(full=True)
                for item in items:
                    item["_found_at"] = time.time()
                    add_item(item)
            except Exception as exc:  # noqa: BLE001
                print("    后台扫描异常（继续）：%s" % exc)

    def _expected_command(note):
        """该步骤期望收到的命令（用于「没抓到就补一次全扫」）。"""
        if RANK_NOTE.search(note):
            return "16_24_F" if args.mode == "arena" else "16_6_2"
        if args.mode == "arena" and "详细榜单" in note:
            return "16_24_O"
        if args.mode == "paiwei" and ("排行榜" in note):
            return "16_6_10"
        return None

    def on_step(index, step, ok):
        note = step.get("note") or ""
        with lock:
            step_times.append((index, note, time.time()))
            match = RANK_NOTE.search(note) or CLOSE_NOTE.search(note)
            if match:
                last_defend_rank[0] = int(match.group(1))
        scan_now = _should_scan(step)
        close_match = CLOSE_NOTE.search(note)
        if deep and not scan_now and close_match and pending_miss[0] == int(close_match.group(1)):
            # 上一步点开守阵但没扫到响应：趁着面板关闭这一步再深扫一次补抓
            scan_now = True
        if not scan_now:
            return
        scanned_steps[0] += 1
        if deep:
            # 深扫：把全部进程的全部分配区域扫一遍（Flash 插件进程一般 5 秒左右）
            def deep_scan_all():
                scanned = []
                for deep_pid in collector.all_pids:
                    try:
                        scanned.extend(collector.scan_process_full(deep_pid))
                    except Exception as exc:  # noqa: BLE001
                        print("    深扫进程 %s 失败：%s" % (deep_pid, exc))
                return scanned

            expected = _expected_command(note)
            new_messages = 0
            # 内存里常有上一批响应的重复副本（地址变了、内容没变），
            # 所以「扫到 expected」不够，必须看这次有没有**新记录**；没有就再深扫两轮。
            for attempt in range(3):
                items = deep_scan_all()
                before_count = len(records)
                for item in items:
                    item["_found_at"] = time.time()
                    add_item(item, index)
                with lock:
                    added = [entry for _order, entry in records[before_count:]]
                new_messages = len(added)
                if expected is None:
                    break
                if any(entry.get("_cmd") == expected for entry in added):
                    break
                if attempt < 2:
                    print("    这次没扫到新的 %s，0.7 秒后再深扫一次……" % expected)
                    ui.sleep(0.7, print)
            defend_rank = RANK_NOTE.search(note)
            if defend_rank:
                pending_miss[0] = None if new_messages else int(defend_rank.group(1))
            elif close_match:
                pending_miss[0] = None
            return
        expected = _expected_command(note)
        items = []
        try:
            items = collector.scan_once(full=False)
            if expected is not None:
                for attempt in range(6):
                    if any(item["command"] == expected for item in items):
                        break
                    ui.sleep(0.25)
                    items.extend(collector.scan_once(full=True))
                if (not any(item["command"] == expected for item in items)
                        and not getattr(args, "fast", False)):
                    # 还没抓到：完整扫一遍 Flash 插件进程（它的内存里帧会保留更久）
                    for flash_pid in flash_pids:
                        items.extend(collector.scan_process_full(flash_pid))
                    if not any(item["command"] == expected for item in items):
                        ui.sleep(0.5)
                        items.extend(collector.scan_once(full=True))
        except Exception as exc:  # noqa: BLE001
            print("    步骤扫描异常（忽略）：%s" % exc)
        for item in items:
            item["_found_at"] = time.time()
            add_item(item, index)

    threads = []
    if not deep:
        threads = [threading.Thread(target=scan_worker, daemon=True),
                   threading.Thread(target=scan_worker, daemon=True)]
        for thread in threads:
            thread.start()
    # 开始前再确认一次在大厅（登录后可能延迟弹出公告/活动页）
    if not ui.match_state(hwnd, "lobby"):
        if not sweep.ensure_lobby(args.title, log=print, timeout=45, foreground=foreground):
            if not sweep.recover_login(args.title, log=print, foreground=foreground):
                print("无法回到游戏大厅，退出。")
                return 2
    if not ui.match_state(hwnd, "lobby"):
        print("当前不在游戏大厅：请先把游戏切到大厅（主页）再开始。")
        return 3
    executed, failures = 0, 0
    try:
        executed, failures = sweep.run_plan(plan, log=print, title=args.title, on_step=on_step,
                                            foreground=foreground)
    finally:
        stop_event.set()
        for thread in threads:
            thread.join(timeout=3)
        try:
            if deep:
                for deep_pid in collector.all_pids:
                    for item in collector.scan_process_full(deep_pid):
                        item["_found_at"] = time.time()
                        add_item(item)
            else:
                for item in collector.scan_once(full=True):
                    add_item(item)
        except Exception as exc:  # noqa: BLE001
            print("收尾内存扫描失败：%s" % exc)

    records.sort(key=lambda pair: pair[0])
    ordered_messages = [message for _order, message in records]
    defend_collected = sum(1 for message in ordered_messages
                           if message.get("_cmd") in DEFEND_CMDS)
    print("\n内存采集统计：%s" % collector.stats)
    print("点击 %d 次，状态校验失败 %d 次；扫描 %d 步；收集到 %d 条消息（其中守阵 %d 条，已去掉点击前的旧帧）"
          % (executed, failures, scanned_steps[0], len(ordered_messages), defend_collected))
    records = ordered_messages
    if not records:
        print("没有收集到任何下行消息：请确认游戏在线、点击确实触发了服务器响应后重试。")
        return 3
    commands = {}
    for message in records:
        command = message.get("_cmd")
        commands[command] = commands.get(command, 0) + 1
    print("命令分布：%s" % commands)

    records = _prepare_records(records, args)
    result = parse.extract_from_messages(records)
    result["source"] = "memory"
    result["job"] = {"mode": args.mode, "field": args.field, "zone": args.zone,
                     "top": args.top}
    result["mem_stats"] = collector.stats
    assigned = _apply_ranks(result, records, args)
    print("按排行榜/点击计划补名次：%d 条守阵" % assigned)
    data_json = os.path.join(args.out, "mem-%s-rank-data.json" % name)
    with open(data_json, "w", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=1, default=str)
    if args.raw_dir:
        parse.dump_raw_messages(records, args.raw_dir)
        print("原始消息已导出：%s" % args.raw_dir)
    print()
    print(parse.coverage_summary(result))
    expected_top = len(args.rank_list) if args.rank_list else args.top
    if args.mode == "arena":
        checks = parse.validate_expected(result, arena_top=expected_top,
                                         require_rank_list=False)
    else:
        checks = parse.validate_expected(result, qc_top=expected_top,
                                         require_rank_list=False)
    print("\n目标核对：")
    for ok, text in checks:
        print("  [%s] %s" % ("通过" if ok else "不足", text))
    for warning in result["warnings"][:5]:
        print("警告：%s" % warning)
    print("\n数据：%s" % data_json)
    all_ok = all(ok for ok, _text in checks)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
