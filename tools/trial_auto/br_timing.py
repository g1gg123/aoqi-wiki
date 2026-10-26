# -*- coding: utf-8 -*-
"""战报下发时机分析：从 pcapng 里找出战报消息，算它的到达时间（M2 用）。

用法：

    python tools/trial_auto/br_timing.py <pcapng> [--ports 8000 8001] \\
        [--manifest manifest.json --run <场次名>] [--out 结果.json]

- 只分析**源端口在 `--ports` 里**的下行 TCP 段（与 `aoqi_client.pcap` 同口径）；
- 按 TCP 序号规则把每条流拼起来，同时算「流偏移 → 该段最早到达时间」：重复段取最早，
  有缺口时那一段的时间记未知；
- 判据与 `battle_report` 相同（消息里存在同时含 `or` 与 `fr` 的对象）；
- 每条战报给两种到达时间：`arrived_at` 是最后一个字节的到达时间（老口径，乱序时可能
  早于前面某段）；`complete_at` 是消息覆盖区间 `[offset, end)` 里所有字节都到齐的时间
  （各段到达时间的最大值），区间里有字节落在缺口里时为 None；
- 给了 `--manifest` 和 `--run` 时，从 `experiments[].runs[]` 里按 `name` 找到该场的
  `timing`，给出战报到达时间相对各计时点的差值（秒，保留 2 位）；
- `since_first_packet`、计时点差值与结论行都用 `complete_at`；它为 None 时退回
  `arrived_at`，并在输出里注明「消息有缺口，按最后一个字节估算」；
- 结论行：第一份战报在 `battle_entered` 之后 X 秒到达就提示「window 模式至少需要
  X 秒（建议 X+2）」；晚于 `battle_ended` 或没有 `battle_entered` 时如实打印、不下结论。

退出码：0 找到战报，3 没找到，1 文件读不了或格式错误（含 manifest 读不了）。
"""
import argparse
import bisect
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client import gamemsg, pcap                          # noqa: E402
from aoqi_client.battle_report import _walk as _battle_walk    # noqa: E402
from tools.trial_auto import batch as trial_batch              # noqa: E402

# 计时点的固定打印顺序（manifest 里没走到的键不出现，未知键排在后面）
TIMING_ORDER = ("setup_ok", "imported", "capture_started", "battle_clicked",
                "battle_entered", "battle_ended", "capture_stopped", "skip_clicked")


def _print_line(message):
    """Windows 控制台可能是 GBK：装不下的字符用反斜杠转义，不让脚本崩在打印上。"""
    try:
        print(message)
        sys.stdout.flush()
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(message.encode(encoding, "backslashreplace").decode(encoding, "replace"))
        sys.stdout.flush()


def _write_json(path, obj):
    """写 JSON（UTF-8、保留中文、缩进 2，写临时文件再替换，失败不覆盖旧结果）。"""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    temp = path + ".tmp"
    try:
        with open(temp, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(obj, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass


# ---------------------------------------------------------------- 收段与拼流
def collect_flows(data, ports):
    """逐包读取，收集源端口在 `ports` 里的下行段。

    返回 `(flows, bounds)`：`flows` 是 `[(四元组, {seq: payload}, {seq: 最早时间戳})]`
    （按首包出现顺序）；`bounds` 是 `{"packet_count", "first_packet", "last_packet"}`。
    重复段与 `pcap.tcp_streams` 同规则：数据取最长的那份、到达时间取最早的那次。
    """
    ports = tuple(ports or ())
    flows = {}
    order = []
    bounds = {"packet_count": 0, "first_packet": None, "last_packet": None}
    for linktype, ts, frame in pcap.iter_packets(data):
        bounds["packet_count"] += 1
        if bounds["first_packet"] is None:
            bounds["first_packet"] = ts
        bounds["last_packet"] = ts
        parsed = pcap._parse_tcp(linktype, frame)
        if not parsed:
            continue
        key, seq, payload = parsed
        if not payload or key[1] not in ports:
            continue
        if key not in flows:
            flows[key] = {"segs": {}, "times": {}}
            order.append(key)
        flow = flows[key]
        if len(payload) > len(flow["segs"].get(seq, b"")):
            flow["segs"][seq] = payload
        first = flow["times"].get(seq)
        if first is None or ts < first:
            flow["times"][seq] = ts
    return [(key, flows[key]["segs"], flows[key]["times"]) for key in order], bounds


def assemble_flow(key, segs, times):
    """按 `pcap._assemble` 的序号规则拼流，并给出「流偏移 → 到达时间」区间表。

    返回 `(stream, arrivals)`：`arrivals` 是 `[(起始偏移, 结束偏移(不含), 时间戳)]`，
    只包含真的收到数据的段；缺口填充的字节不在里面（查不到时间 → 未知）。
    """
    first_ts = min(times.values()) if times else 0.0
    stream = pcap._assemble(key, segs, first_ts)
    first = next(iter(segs))
    rel = []
    for seq, payload in segs.items():
        offset = (seq - first) & 0xFFFFFFFF
        if offset >= 0x80000000:      # 比第一个包更早的序号（乱序到达）
            offset -= 0x100000000
        rel.append((offset, seq, payload))
    lo = min(item[0] for item in rel)
    arrivals = []
    for offset, seq, payload in sorted(rel, key=lambda item: item[0]):
        start = offset - lo
        arrived = times.get(seq)
        if arrived is not None:
            arrivals.append((start, start + len(payload), arrived))
    arrivals.sort(key=lambda item: item[0])
    return stream, arrivals


def arrival_at(arrivals, offset):
    """流偏移 → 该字节的最早到达时间；缺口里（没有段覆盖）返回 None。"""
    if not arrivals or offset < 0:
        return None
    starts = [item[0] for item in arrivals]
    index = bisect.bisect_right(starts, offset) - 1
    if index < 0:
        return None
    start, end, arrived = arrivals[index]
    if start <= offset < end:
        return arrived
    return None


def complete_at(arrivals, start, end):
    """消息区间 `[start, end)` 里所有字节到达时间的**最大值**（全部到齐的时间）。

    区间里任何字节落在缺口里（没有段覆盖、时间未知）时返回 None。
    乱序时它不早于任何一段的到达时间——这正是 `arrived_at`（最后一个字节）会低估的地方。
    真实 pktmon 抓包里同一序号重复段已在 `collect_flows` 去重，段之间不会部分重叠，
    所以「与区间相交的段的到达时间最大值」就是各字节到达时间的最大值。
    """
    if end <= start:
        return None
    relevant = [item for item in arrivals if item[0] < end and item[1] > start]
    if not relevant:
        return None
    latest = max(item[2] for item in relevant)
    # 覆盖检查：按起点升序把区间链起来，中间不能断（断了说明有字节在缺口里）
    cursor = start
    for seg_start, seg_end, _arrived in relevant:   # arrivals 已按起点升序
        if seg_end <= cursor:
            continue
        if seg_start > cursor:
            return None
        cursor = seg_end
    return latest if cursor >= end else None


def report_times(arrivals, start, end):
    """一份战报的两种到达时间 `(arrived_at, complete_at)`。

    `arrived_at` 是最后一个字节的到达时间（原口径，乱序时可能早于前面某段）；
    `complete_at` 是 `[start, end)` 全部到齐的时间，缺口时为 None。
    """
    return arrival_at(arrivals, end - 1), complete_at(arrivals, start, end)


def report_time(report):
    """战报结果里的到达时间：优先 `complete_at`，缺口时退回 `arrived_at`。

    返回 `(秒数或 None, 是否按最后一个字节估算)`；老数据/直接构造的报告没有
    `complete_at` 键时按 `arrived_at` 用、不算「缺口」。
    """
    if not isinstance(report, dict):
        return None, False
    complete = report.get("complete_at")
    if isinstance(complete, (int, float)) and not isinstance(complete, bool):
        return complete, False
    arrived = report.get("arrived_at")
    if isinstance(arrived, (int, float)) and not isinstance(arrived, bool):
        gap = "complete_at" in report and report.get("complete_at") is None
        return arrived, gap
    return None, True


def has_battle_report(message):
    """与 `battle_report` 相同的判据：消息里存在同时含 `or` 与 `fr` 的对象。"""
    for _path, value in _battle_walk(message):
        if isinstance(value, dict) and "or" in value and "fr" in value:
            return True
    return False


# ---------------------------------------------------------------- 分析
def analyze(data, ports=None):
    """分析抓包字节，返回结果 dict（不含文件路径/计时点差值，那些由 main 补充）。"""
    ports = list(ports if ports is not None else trial_batch.DEFAULT_PORTS)
    flows, bounds = collect_flows(data, ports)
    assembled = []
    for key, segs, times in flows:
        stream, arrivals = assemble_flow(key, segs, times)
        assembled.append((key, stream, arrivals))

    result = {
        "ports": ports,
        "packet_count": bounds["packet_count"],
        "first_packet": bounds["first_packet"],
        "last_packet": bounds["last_packet"],
        "stream_count": len(assembled),
        "streams": [],
        "report_count": 0,
        "reports": [],
        "warnings": [],
    }
    for stream_index, (key, stream, _arrivals) in enumerate(assembled):
        result["streams"].append({"key": list(key), "bytes": len(stream.data),
                                  "gaps": [list(gap) for gap in stream.gaps]})
    for stream_index, (key, stream, arrivals) in enumerate(assembled):
        try:
            messages, decode_warnings = gamemsg.decode_messages(stream)
        except (gamemsg.MessageError, RecursionError) as exc:
            result["warnings"].append("流 %d 解码失败：%s" % (stream_index, exc))
            continue
        for warning in decode_warnings:
            result["warnings"].append("流 %d：%s" % (stream_index, warning))
        for start, end, message in messages:
            if not has_battle_report(message):
                continue
            arrived, complete = report_times(arrivals, start, end)
            # 计时点差值/结论都用「全部到齐」的时间；缺口时退回最后一个字节估算
            basis = complete if complete is not None else arrived
            result["reports"].append({
                "stream": stream_index,
                "offset": start,
                "end": end,
                "arrived_at": arrived,
                "complete_at": complete,
                "since_first_packet": (None if basis is None or bounds["first_packet"] is None
                                       else basis - bounds["first_packet"]),
            })
    result["report_count"] = len(result["reports"])
    return result


# ---------------------------------------------------------------- manifest / 差值
def load_timing(manifest_path, run_name):
    """从 manifest 里按场次名找该场的 `timing`；找不到场次返回 None。

    读不了或格式不对抛 `OSError` / `ValueError`（由 main 变成退出码 1）。
    """
    with open(manifest_path, "r", encoding="utf-8") as stream:
        manifest = json.load(stream)
    if not isinstance(manifest, dict):
        raise ValueError("manifest 顶层不是对象")
    for experiment in manifest.get("experiments") or []:
        if not isinstance(experiment, dict):
            continue
        for run in experiment.get("runs") or []:
            if not isinstance(run, dict) or run.get("name") != run_name:
                continue
            timing = run.get("timing")
            return timing if isinstance(timing, dict) else {}
    return None


def timing_deltas(reports, timing):
    """第一份战报到达时间相对各计时点的差值（秒，保留 2 位）；算不出返回 None。

    到达时间优先用 `complete_at`（全部字节到齐），缺口时退回 `arrived_at`。
    """
    if not reports or not timing:
        return None
    arrived, _gap = report_time(reports[0])
    if arrived is None:
        return None
    keys = [key for key in TIMING_ORDER if key in timing]
    keys.extend(key for key in timing if key not in TIMING_ORDER)
    deltas = {}
    for key in keys:
        value = timing.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        deltas[key] = round(arrived - value, 2)
    return deltas


def conclusion_line(reports, timing):
    """结论行（中文）；无法下结论时如实说明原因（到达时间优先 `complete_at`）。"""
    if not reports:
        return None
    arrived, estimated = report_time(reports[0])
    if arrived is None:
        return ("第一份战报的最后一段落在抓包缺口里，到达时间未知："
                "不下「window 模式需要多久」的结论。")
    prefix = "（消息有缺口，按最后一个字节估算）" if estimated else ""
    entered = timing.get("battle_entered") if isinstance(timing, dict) else None
    if isinstance(entered, bool) or not isinstance(entered, (int, float)):
        return (prefix + "没有 battle_entered 计时点：如实记录战报到达时间，"
                "不下「window 模式需要多久」的结论。")
    ended = timing.get("battle_ended") if isinstance(timing, dict) else None
    if (isinstance(ended, (int, float)) and not isinstance(ended, bool)
            and arrived > ended):
        return (prefix + "第一份战报晚于 battle_ended 到达（+%.2f 秒，说明是打完才下发）："
                "不下「window 模式需要多久」的结论。" % (arrived - ended))
    delta = arrived - entered
    if delta < 0:
        return (prefix + "第一份战报早于 battle_entered %.2f 秒到达（可能抓到了开战前的缓冲）："
                "如实记录，不下「window 模式需要多久」的结论。" % (-delta))
    return (prefix + "第一份战报在 battle_entered 之后 %.2f 秒到达："
            "window 模式至少需要 %.2f 秒（建议 %.2f 秒）。" % (delta, delta, delta + 2))


# ---------------------------------------------------------------- 输出
def _fmt_seconds(value):
    return "%.2f" % value if isinstance(value, (int, float)) else "未知"


def report_line(index, report):
    """一条战报的中文说明（最后一段到达 + 完整到达；缺口时注明按最后一个字节估算）。"""
    head = ("战报 #%d：流 %s，偏移 %s～%s"
            % (index, report.get("stream"), report.get("offset"), report.get("end")))
    arrived = report.get("arrived_at")
    complete = report.get("complete_at")
    since = report.get("since_first_packet")
    if complete is not None:
        return ("%s，最后一段到达 %s，完整到达 %s（抓包开始后 %s 秒）"
                % (head, _fmt_seconds(arrived), _fmt_seconds(complete),
                   _fmt_seconds(since)))
    return ("%s，最后一段到达 %s（抓包开始后 %s 秒）；消息有缺口，按最后一个字节估算"
            % (head, _fmt_seconds(arrived), _fmt_seconds(since)))


def report_lines(result):
    """把分析结果排版成中文行（控制台打印用）。"""
    lines = []
    lines.append("抓包文件：%s" % (result.get("file") or "?"))
    lines.append("端口：%s（只分析源端口在其中的下行段）"
                 % "、".join(str(port) for port in result.get("ports") or []))
    lines.append("包数：%d，首包 %s，末包 %s（跨度 %s 秒）"
                 % (result.get("packet_count") or 0,
                    _fmt_seconds(result.get("first_packet")),
                    _fmt_seconds(result.get("last_packet")),
                    _fmt_seconds(_span(result))))
    lines.append("下行流：%d 条；含战报消息：%d 条"
                 % (result.get("stream_count") or 0, result.get("report_count") or 0))
    for index, report in enumerate(result.get("reports") or [], 1):
        lines.append(report_line(index, report))
    if result.get("reports"):
        deltas = result.get("deltas")
        if not deltas:
            lines.append("没有可用的计时点（没给 --manifest/--run，或该场没有 timing）："
                         "不计算与计时点的差值。")
        else:
            lines.append("计时点差值（第一份战报，秒）：")
            for key, value in deltas.items():
                lines.append("  br - %s = %+.2f" % (key, value))
    for warning in result.get("warnings") or []:
        lines.append("警告：%s" % warning)
    conclusion = result.get("conclusion")
    if conclusion:
        lines.append("结论：%s" % conclusion)
    if not result.get("reports"):
        lines.append("没有找到战报消息（判据：消息里存在同时含 or 与 fr 的对象）。")
    return lines


def _span(result):
    first = result.get("first_packet")
    last = result.get("last_packet")
    if isinstance(first, (int, float)) and isinstance(last, (int, float)):
        return last - first
    return None


# ---------------------------------------------------------------- 入口
def _build_parser():
    parser = argparse.ArgumentParser(
        description="分析 pcapng 里战报消息的到达时机（M2 实测战报是开战下发还是打完下发）")
    parser.add_argument("pcapng", help="pcapng 文件（pktmon 抓的原始包）")
    parser.add_argument("--ports", type=int, nargs="+",
                        default=list(trial_batch.DEFAULT_PORTS),
                        help="服务端下行端口（默认 %(default)s）")
    parser.add_argument("--manifest", default=None,
                        help="跑批的 manifest.json（要和 --run 一起给，用来算计时点差值）")
    parser.add_argument("--run", default=None,
                        help="manifest 里的场次名（experiments[].runs[].name）")
    parser.add_argument("--out", default=None, help="把结果 JSON 写到这里（可选）")
    return parser


def main(argv=None):
    args = _build_parser().parse_args(argv)
    if bool(args.manifest) != bool(args.run):
        _print_line("「--manifest」和「--run」要一起给：只给一个找不到对应场次的 timing。")
        return 2
    try:
        with open(args.pcapng, "rb") as stream:
            data = stream.read()
    except OSError as exc:
        _print_line("读不了抓包文件 %s：%s" % (args.pcapng, exc))
        return 1
    try:
        result = analyze(data, ports=args.ports)
    except pcap.PcapError as exc:
        _print_line("抓包文件格式不对：%s" % exc)
        return 1
    result["file"] = args.pcapng

    timing = None
    if args.manifest:
        try:
            timing = load_timing(args.manifest, args.run)
        except (OSError, ValueError) as exc:
            _print_line("读 manifest 失败：%s" % exc)
            return 1
        if timing is None:
            _print_line("manifest 里没找到场次 %r 的 timing：不计算与计时点的差值。" % args.run)
        else:
            result["run"] = args.run
            result["timing"] = timing
            result["deltas"] = timing_deltas(result["reports"], timing)
    result["conclusion"] = conclusion_line(result["reports"], timing)

    for line in report_lines(result):
        _print_line(line)
    if args.out:
        try:
            _write_json(args.out, result)
        except OSError as exc:
            _print_line("写结果 JSON 失败（%s）：%s" % (args.out, exc))
            return 1
        _print_line("结果已写入：%s" % args.out)
    return 0 if result["reports"] else 3


if __name__ == "__main__":
    sys.exit(main())
