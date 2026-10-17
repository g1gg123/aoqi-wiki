# -*- coding: utf-8 -*-
"""由校准点位 + 简单计划生成 macro.py 可执行的点击序列。

用法（在 worktree 根目录）：
    python tools/arena_rank/make_macro.py \\
        --points tmp/arena-rank-points.json \\
        --spec tmp/macros/spec-arena-zone1.json \\
        --out tmp/macros/arena-zone1.json

spec 示例（竞技场详情页：置顶前 5 + 5 页 × 9 行，逐行查看守阵后关闭）：
{
  "name": "arena-detail-zone1",
  "points": {
    "defend": [466, 318],          // 第一行「查看守阵」按钮
    "defend_dy": 30,               // 行距（像素）
    "close": [938, 96],            // 详情弹窗关闭按钮
    "next": [838, 534]             // 下一页按钮
  },
  "timing": {"open_ms": 1600, "after_close_ms": 900, "after_next_ms": 1200},
  "plan": [
    {"kind": "rows", "count": 5, "note": "置顶前 5 名"},
    {"kind": "next"},
    {"kind": "rows", "count": 9, "note": "第 1 页"},
    {"kind": "next"},
    {"kind": "rows", "count": 9, "note": "第 2 页"}
  ]
}
"""
import argparse
import json
import os
import sys


def build_steps(spec, points=None, client_size=None):
    """根据 spec 与点位生成 macro steps（纯函数，便于测试）。"""
    points = points if points is not None else spec.get("points") or {}
    defend = points.get("defend")
    if not defend:
        raise ValueError("spec.points.defend 缺失（第一行「查看守阵」按钮坐标）")
    dy = int(points.get("defend_dy", 0))
    close = points.get("close")
    next_page = points.get("next")
    timing = spec.get("timing") or {}
    open_ms = int(timing.get("open_ms", 1600))
    close_ms = int(timing.get("after_close_ms", 900))
    next_ms = int(timing.get("after_next_ms", 1200))
    steps = []
    for item in spec.get("plan") or []:
        kind = item.get("kind", "rows")
        note = item.get("note") or ""
        if kind == "rows":
            count = int(item.get("count", 0))
            for row in range(count):
                x, y = int(defend[0]), int(defend[1]) + row * dy
                if note:
                    label = "%s 第 %d 行 查看守阵" % (note, row + 1)
                else:
                    label = "第 %d 行 查看守阵" % (row + 1)
                steps.append({"action": "click", "x": x, "y": y,
                              "delay_ms": 0, "note": label})
                steps.append({"action": "wait", "delay_ms": open_ms})
                if close:
                    steps.append({"action": "click", "x": int(close[0]), "y": int(close[1]),
                                  "delay_ms": 0, "note": "关闭守阵详情"})
                    steps.append({"action": "wait", "delay_ms": close_ms})
        elif kind == "next":
            if not next_page:
                raise ValueError("plan 里有 next，但 spec.points.next 缺失（下一页按钮坐标）")
            steps.append({"action": "click", "x": int(next_page[0]), "y": int(next_page[1]),
                          "delay_ms": 0, "note": note or "下一页"})
            steps.append({"action": "wait", "delay_ms": next_ms})
        elif kind == "click":
            # 直接给坐标的通用点击（selector 校准额外按钮时用）
            steps.append({"action": "click", "x": int(item["x"]), "y": int(item["y"]),
                          "delay_ms": int(item.get("delay_ms", 0)), "note": note})
        elif kind == "wait":
            steps.append({"action": "wait", "delay_ms": int(item.get("delay_ms", 0)),
                          "note": note})
        else:
            raise ValueError("未知 plan.kind：%r" % kind)
    macro = {
        "name": spec.get("name") or "rank-macro",
        "window_title": spec.get("window_title") or "My奥奇传说Pro",
        "steps": steps,
    }
    if client_size:
        macro["client_size"] = [int(client_size[0]), int(client_size[1])]
    return macro


def main(argv=None):
    parser = argparse.ArgumentParser(description="由校准点位生成点击序列")
    parser.add_argument("--points", default=None, help="calibrate.py 输出的点位 JSON")
    parser.add_argument("--spec", required=True, help="计划 JSON（见模块文档）")
    parser.add_argument("--out", required=True, help="输出 macro JSON")
    args = parser.parse_args(argv)
    with open(args.spec, "r", encoding="utf-8") as stream:
        spec = json.load(stream)
    client_size = None
    if args.points:
        with open(args.points, "r", encoding="utf-8") as stream:
            calibration = json.load(stream)
        # 优先用 spec 自带的 points，缺的从校准文件补
        merged = dict(calibration.get("points") or {})
        merged.update(spec.get("points") or {})
        spec = dict(spec)
        spec["points"] = merged
        client_size = calibration.get("client_size")
        if calibration.get("window_title") and not spec.get("window_title"):
            spec["window_title"] = calibration["window_title"]
    macro = build_steps(spec, client_size=client_size)
    parent = os.path.dirname(os.path.abspath(args.out))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as stream:
        json.dump(macro, stream, ensure_ascii=False, indent=1)
    clicks = sum(1 for step in macro["steps"] if step.get("action") == "click")
    print("写出 %s：%d 步，其中点击 %d 次" % (args.out, len(macro["steps"]), clicks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
