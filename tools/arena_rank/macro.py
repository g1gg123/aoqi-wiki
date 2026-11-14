# -*- coding: utf-8 -*-
"""按 JSON 点击序列自动点击游戏窗口（默认后台模式，不抢前台）。

用法（在 worktree 根目录）：
    python tools/arena_rank/macro.py --file tmp/macros/arena-zone1.json --dry-run
    python tools/arena_rank/macro.py --file tmp/macros/arena-zone1.json
    python tools/arena_rank/macro.py --file ... --foreground   # 退回前台 SendInput 点击

序列格式：
{
  "name": "arena-classic-zone1",
  "window_title": "My奥奇传说Pro",
  "client_size": [960, 560],        // 可选；与当前客户区不一致会拒绝执行
  "steps": [
    {"action": "click", "x": 120, "y": 300, "delay_ms": 900, "note": "第 1 行查看守阵"},
    {"action": "wait", "delay_ms": 1000},
    {"action": "screenshot", "path": "tmp/shots/page1.bmp"},
    {"action": "repeat", "times": 9, "steps": [ ... ]}
  ]
}

安全：任意时刻按 ESC 立即中止；坐标必须在 960×560 客户区内。
后台模式 = 向 CEF 子窗口 PostMessage 鼠标消息（窗口被遮挡/不在前台也能点）；
前台模式 = SetForegroundWindow + SendInput（会抢前台、动真实鼠标），一般不需要。
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    from . import ui, win32
except ImportError:  # 直接当脚本运行
    import ui  # type: ignore
    import win32  # type: ignore


def flatten_steps(steps, limit=5000):
    """展开 repeat，得到扁平的动作列表。"""
    out = []

    def walk(items):
        for item in items:
            action = item.get("action")
            if action == "repeat":
                times = int(item.get("times", 1))
                inner = item.get("steps") or []
                for _ in range(max(times, 0)):
                    walk(inner)
                    if len(out) > limit:
                        raise ValueError("点击序列展开后超过 %d 步，拒绝执行" % limit)
            else:
                out.append(item)

    walk(steps or [])
    if len(out) > limit:
        raise ValueError("点击序列展开后超过 %d 步，拒绝执行" % limit)
    return out


def _wait(seconds, log):
    """分段等待，期间检测 ESC 中止；返回 False 表示被中止。"""
    end = time.time() + max(seconds, 0)
    while time.time() < end:
        if ui.escape_pressed():
            log("检测到 ESC，中止。")
            return False
        time.sleep(min(0.1, max(end - time.time(), 0.0)))
    return True


def run(steps, title=None, expected_size=None, dry_run=False, log=print, countdown=0,
        background=True):
    """执行点击序列，返回实际执行的动作数。"""
    win32.enable_dpi_awareness()
    hwnd = win32.find_window(title)
    size = ui.viewport_size(hwnd)
    log("窗口：%s（hwnd=%s，游戏视口 %dx%d）" % (win32.window_title(hwnd), hwnd, size[0], size[1]))
    if expected_size:
        if abs(size[0] - expected_size[0]) > 2 or abs(size[1] - expected_size[1]) > 2:
            raise ui.UiError("游戏视口是 %dx%d，与记录的 %dx%d 不一致：请恢复窗口大小或重新校准。"
                             % (size[0], size[1], expected_size[0], expected_size[1]))
    if not dry_run:
        ui.require_viewport(size)
        target = ui.find_cef_target(hwnd) if background else hwnd
        clicker = ui.Clicker(target, top=hwnd) if background else None
        if background:
            log("后台模式：向目标窗口 hwnd=%s 投递鼠标消息（不抢前台）" % target)
    for index in range(countdown, 0, -1):
        log("%d 秒后开始……（按 ESC 取消）" % index)
        if not _wait(1.0, log):
            return 0
    done = 0
    for step_no, step in enumerate(steps, 1):
        action = step.get("action", "click")
        note = step.get("note", "")
        delay = float(step.get("delay_ms", 0)) / 1000.0
        if not _wait(delay, log):
            return done
        if action == "wait":
            done += 1
            continue
        if action == "screenshot":
            path = step.get("path") or "tmp/arena-rank-shot-%d.bmp" % step_no
            parent = os.path.dirname(os.path.abspath(path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            if not dry_run:
                ui.capture_printwindow(hwnd, path)
            log("  [%d/%d] 截图 → %s" % (step_no, len(steps), path))
            done += 1
            continue
        if action == "click":
            x, y = int(step.get("x", 0)), int(step.get("y", 0))
            if x <= 0 or y <= 0 or x >= size[0] or y >= size[1]:
                raise ui.UiError("第 %d 步点击坐标 %d,%d 不在客户区 %dx%d 内（%s）"
                                 % (step_no, x, y, size[0], size[1], note))
            if dry_run:
                log("  [%d/%d] 点击 %d,%d（%s）" % (step_no, len(steps), x, y, note))
            elif background:
                clicker.click(x, y)
                log("  [%d/%d] 后台点击 %d,%d（%s）" % (step_no, len(steps), x, y, note))
            else:
                cx, cy = ui.game_to_client(hwnd, x, y)
                win32.click_client(hwnd, cx, cy)
                log("  [%d/%d] 前台点击 %d,%d（%s）" % (step_no, len(steps), x, y, note))
            done += 1
            continue
        raise ValueError("未知动作：%r" % action)
    return done


def load_macro(path):
    with open(path, "r", encoding="utf-8") as stream:
        macro = json.load(stream)
    steps = flatten_steps(macro.get("steps"))
    size = macro.get("client_size")
    if size:
        size = [int(size[0]), int(size[1])]
    return macro, steps, size


def main(argv=None):
    parser = argparse.ArgumentParser(description="按 JSON 序列自动点击游戏窗口（默认后台）")
    parser.add_argument("--file", required=True, help="点击序列 JSON")
    parser.add_argument("--dry-run", action="store_true", help="只打印步骤，不真正点击")
    parser.add_argument("--countdown", type=int, default=0, help="开始前倒计时秒数")
    parser.add_argument("--foreground", action="store_true", help="改用前台 SendInput 点击")
    parser.add_argument("--title", default=None, help="覆盖宏里的窗口标题子串")
    args = parser.parse_args(argv)
    macro, steps, size = load_macro(args.file)
    print("序列：%s（%d 步）" % (macro.get("name") or os.path.basename(args.file), len(steps)))
    done = run(steps, args.title or macro.get("window_title"), size, dry_run=args.dry_run,
               countdown=args.countdown, background=not args.foreground)
    print("完成 %d 步。" % done)
    return 0


if __name__ == "__main__":
    sys.exit(main())
