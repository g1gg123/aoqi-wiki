"""从已有抓包或导出 JSON 发现战报，生成诊断和可读日志。"""
import argparse
import json
import os
import sys

from aoqi_client.battle_report import inspect_messages, inspect_pcap
from aoqi_client.battle_report_export import write_inspection
from aoqi_client.pcap import PcapError

HERE = os.path.dirname(os.path.abspath(__file__))


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="检查奥奇传说服务器战报（尚不是独立对战模拟器）")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--pcap", help="已有 pcapng 抓包路径")
    source.add_argument("--json", help="战报或包含战报的消息 JSON 路径")
    parser.add_argument("--out", default=os.path.join(HERE, "output", "battle"))
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("端口必须在 1–65535 之间")
    try:
        if args.pcap:
            with open(args.pcap, "rb") as f:
                result = inspect_pcap(f.read(), port=args.port)
        else:
            with open(args.json, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            result = inspect_messages(data if isinstance(data, list) else [data])
        result["source"] = os.path.abspath(args.pcap or args.json)
    except (OSError, ValueError, PcapError, RecursionError) as e:
        print("读取失败：%s" % e)
        return 1
    try:
        paths = write_inspection(os.path.abspath(args.out), result)
    except (OSError, ValueError, TypeError, RecursionError) as e:
        print("导出失败：%s" % e)
        return 1
    print("发现 %d 份战报；状态：%s" % (len(result["battles"]), result["status"]))
    for warning in result["warnings"]:
        print("警告：%s" % warning)
    print("输出：%s" % "，".join(paths))
    print("字段映射尚未完成真实战斗验证；按场景的上阵规则、契约关系与完整面板需另外补齐。")
    if result["status"] == "incomplete_capture":
        return 2
    if not result["battles"]:
        return 3
    if any(b["protocol_status"] != "client_mapped_unverified" for b in result["battles"]):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
