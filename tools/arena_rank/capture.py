# -*- coding: utf-8 -*-
"""用 Windows 自带 pktmon 被动抓取游戏端口流量（需要管理员权限）。

与 aoqi_client/capture.py 的差别：
- 同时过滤多个端口（当前游戏端口可能是 8000 或 8001）；
- 只做「开始 / 结束并转 pcapng」两步，方便和自动点击编排在一起。

用法（管理员 PowerShell）：
    python tools/arena_rank/capture.py start --out capture/
    python tools/arena_rank/capture.py stop --etl capture/xxx.etl
"""
import argparse
import ctypes
import datetime
import locale
import os
import subprocess
import sys


class CaptureError(Exception):
    pass


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _run(args, check=True):
    try:
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except FileNotFoundError:
        raise CaptureError("找不到 pktmon，需要 Windows 10 1809 及以上版本")
    if check and result.returncode != 0:
        output = (result.stdout or b"").decode(locale.getpreferredencoding(False), "replace").strip()
        raise CaptureError("命令执行失败（返回码 %d）：%s\n%s\n如仍失败，可在管理员 PowerShell 中手动执行 pktmon stop"
                           % (result.returncode, " ".join(args), output))
    return result


def clean_sessions():
    """清掉上次可能残留的 pktmon 会话与过滤器。"""
    _run(["pktmon", "stop"], check=False)
    _run(["pktmon", "filter", "remove"], check=False)


def start_capture(etl_path, ports):
    """开始抓包；etl_path 是 pktmon 输出文件（绝对路径）。"""
    if not is_admin():
        raise CaptureError("抓包需要管理员权限：请用「以管理员身份运行」的 PowerShell 执行。")
    parent = os.path.dirname(os.path.abspath(etl_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    clean_sessions()
    for port in ports:
        _run(["pktmon", "filter", "add", "AOQI%d" % port, "-p", str(port)])
    _run(["pktmon", "start", "--capture", "--pkt-size", "0", "-f", os.path.abspath(etl_path)])
    return etl_path


def stop_capture(etl_path, pcap_path=None, log=print):
    """结束抓包并转成 pcapng；返回 pcapng 路径。"""
    try:
        _run(["pktmon", "stop"], check=False)
    finally:
        _run(["pktmon", "filter", "remove"], check=False)
    etl_path = os.path.abspath(etl_path)
    pcap_path = pcap_path or os.path.splitext(etl_path)[0] + ".pcapng"
    _run(["pktmon", "etl2pcap", etl_path, "-o", os.path.abspath(pcap_path)])
    log("已停止抓包，pcapng：%s" % pcap_path)
    return pcap_path


def default_paths(out_dir):
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    etl = os.path.abspath(os.path.join(out_dir, "roster-%s.etl" % stamp))
    return etl, os.path.splitext(etl)[0] + ".pcapng"


def main(argv=None):
    parser = argparse.ArgumentParser(description="pktmon 被动抓包（多端口）")
    sub = parser.add_subparsers(dest="action", required=True)
    start = sub.add_parser("start", help="开始抓包")
    start.add_argument("--out", default="capture/", help="输出目录（默认 capture/）")
    start.add_argument("--ports", default="8000,8001", help="游戏端口，逗号分隔")
    stop = sub.add_parser("stop", help="停止抓包并转 pcapng")
    stop.add_argument("--etl", required=True, help="开始抓包时输出的 .etl 文件")
    stop.add_argument("--pcap", default=None, help="pcapng 输出路径（默认同名）")
    check = sub.add_parser("check", help="检查环境")
    args = parser.parse_args(argv)
    if args.action == "check":
        print("管理员权限：%s" % ("是" if is_admin() else "否（抓包需要管理员）"))
        try:
            version = _run(["pktmon", "version"], check=False)
            print("pktmon：%s" % (version.stdout or b"").decode("utf-8", "replace").strip())
        except CaptureError as exc:
            print("pktmon：%s" % exc)
        return 0
    ports = [int(item) for item in args.ports.split(",") if item.strip()]
    if args.action == "start":
        etl, pcap = default_paths(args.out)
        start_capture(etl, ports)
        print("抓包已开始，端口 %s" % ",".join(str(port) for port in ports))
        print("ETL：%s" % etl)
        print("结束后运行：python tools/arena_rank/capture.py stop --etl %s" % etl)
        return 0
    stop_capture(args.etl, args.pcap)
    return 0


if __name__ == "__main__":
    sys.exit(main())
