# -*- coding: utf-8 -*-
"""交互式记录游戏窗口客户区坐标，生成点击序列用的点位。

用法（在 worktree 根目录，普通权限即可）：
    python tools/arena_rank/calibrate.py --labels defend1,defend2,close,nextpage

操作：把鼠标移到游戏窗口里要点的位置，按 F8 依次记录标签对应的坐标；
      F9 截图当前窗口；ESC 结束并写出 JSON。
"""
import argparse
import json
import os
import sys
import time

try:
    from . import ui, win32
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import ui  # type: ignore
    import win32  # type: ignore

VK_F8 = 0x77
VK_F9 = 0x78


def main(argv=None):
    parser = argparse.ArgumentParser(description="记录游戏窗口舞台坐标（960×560 内容区）")
    parser.add_argument("--title", default=None, help="窗口标题子串（缺省自动识别 My/Air 奥奇）")
    parser.add_argument("--labels", required=True, help="逗号分隔的点位标签，按顺序记录")
    parser.add_argument("--out", default="tmp/arena-rank-points.json", help="输出 JSON")
    parser.add_argument("--shot", default="tmp/arena-rank-window.bmp", help="F9 截图路径")
    args = parser.parse_args(argv)

    win32.enable_dpi_awareness()
    hwnd = win32.find_window(args.title)
    width, height = ui.viewport_size(hwnd)
    vx, vy = ui.viewport_client_offset(hwnd)
    title = win32.window_title(hwnd)
    print("窗口：%s（hwnd=%s，游戏视口 %dx%d，客户区偏移 +%d,+%d）"
          % (title, hwnd, width, height, vx, vy))
    labels = [item.strip() for item in args.labels.split(",") if item.strip()]
    points = {}
    index = 0
    print("把鼠标移到目标位置按 F8 记录；F9 截图；ESC 结束。")
    while index < len(labels):
        cx, cy = win32.cursor_client_pos(hwnd)
        x, y = cx - vx, cy - vy
        print("\r当前舞台坐标：(%4d, %4d)  下一个标签：%-16s" % (x, y, labels[index]), end="")
        sys.stdout.flush()
        if win32.get_async_key_state(VK_F8):
            while win32.get_async_key_state(VK_F8):
                time.sleep(0.03)
            label = labels[index]
            points[label] = [x, y]
            print("\n已记录 %s = (%d, %d)" % (label, x, y))
            index += 1
            if index >= len(labels):
                break
        if win32.get_async_key_state(VK_F9):
            while win32.get_async_key_state(VK_F9):
                time.sleep(0.03)
            parent = os.path.dirname(os.path.abspath(args.shot))
            os.makedirs(parent, exist_ok=True)
            win32.screenshot(hwnd, args.shot)
            print("\n已截图 → %s" % args.shot)
        if win32.get_async_key_state(win32.VK_ESCAPE):
            print("\n已取消。")
            return 1
        time.sleep(0.05)
    if not points:
        print("\n没有记录任何点。")
        return 1
    result = {"window_title": title, "client_size": [width, height], "points": points}
    parent = os.path.dirname(os.path.abspath(args.out))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=1)
    print("\n写出 %s：%s" % (args.out, json.dumps(points, ensure_ascii=False)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
