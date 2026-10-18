# -*- coding: utf-8 -*-
"""校验守阵导出的阵型代码（游戏能不能导入）。

    python tools/check_game_codes.py                       # 扫 capture/ 下全部守阵
    python tools/check_game_codes.py --capture capture     # 指定采集目录
    python tools/check_game_codes.py --code "AQ…LEGEND"    # 只检查一条代码

做的事：`arena.load(capture)` 读全部守阵 → 逐条 `game_formation_of` + `game_encode`
→ `game_parse` 复刻官方导入检查。退出码：全部通过 0，有失败 1（读取失败 2）。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.formation_code import game_parse          # noqa: E402
from aoqi_sim import arena                                 # noqa: E402

MAX_FAILURES = 20


def _print_line(message):
    """Windows 控制台可能是 GBK：装不下的字符用反斜杠转义，不让脚本崩在打印上。"""
    try:
        print(message)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(message.encode(encoding, "backslashreplace").decode(encoding, "replace"))


def check_code(code):
    """一条代码 → (ok, 结果 dict)。"""
    result = game_parse(code)
    return bool(result["ok"]), result


def check_capture(capture_dir):
    """扫采集目录里的全部守阵，逐条自检；返回 (总数, 通过数, 有提示数, 失败明细)。"""
    data = arena.load(capture_dir)
    total = passed = warned = 0
    failures = []
    for task in data["tasks"]:
        for item in task["defends"]:
            total += 1
            try:
                code = arena.encode_game_code(item)
            except Exception as exc:                       # noqa: BLE001 - 单条失败不影响其余
                failures.append((task["key"], item.get("rank"), item.get("name"), "生成失败：%s" % exc))
                continue
            result = game_parse(code)
            if result["ok"]:
                passed += 1
                if result["warnings"]:
                    warned += 1
            else:
                failures.append((task["key"], item.get("rank"), item.get("name"),
                                 "；".join(result["errors"])))
    return total, passed, warned, failures


def _format_rank(rank):
    return "?" if rank is None else str(rank)


def main(argv=None):
    parser = argparse.ArgumentParser(description="校验守阵导出的阵型代码能否被游戏导入")
    parser.add_argument("--capture", default="capture", help="采集目录（默认 capture）")
    parser.add_argument("--code", default=None, help="只检查这一条阵型代码")
    args = parser.parse_args(argv)

    if args.code:
        ok, result = check_code(args.code)
        _print_line("自检：%s　版本：%s" % ("通过" if ok else "失败", result["version"]))
        for message in result["errors"]:
            _print_line("错误：" + message)
        for message in result["warnings"]:
            _print_line("提示：" + message)
        _print_line("对象：" + json.dumps(result["object"], ensure_ascii=False, sort_keys=True))
        return 0 if ok else 1

    try:
        total, passed, warned, failures = check_capture(args.capture)
    except Exception as exc:                               # noqa: BLE001 - 读取失败给中文原因
        _print_line("读取采集目录失败（%s）：%s" % (os.path.abspath(args.capture), exc))
        return 2
    _print_line("守阵 %d 条：自检通过 %d 条，有提示 %d 条，失败 %d 条"
                % (total, passed, warned, len(failures)))
    for task_key, rank, name, message in failures[:MAX_FAILURES]:
        _print_line("失败：%s 第 %s 名 %s：%s" % (task_key, _format_rank(rank), name or "—", message))
    if len(failures) > MAX_FAILURES:
        _print_line("（另有 %d 条失败未列出）" % (len(failures) - MAX_FAILURES))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
