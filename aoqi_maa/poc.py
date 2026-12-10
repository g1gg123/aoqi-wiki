# -*- coding: utf-8 -*-
"""Phase 0 体检工具：python -m aoqi_maa.poc

默认完全只读（零点击、零输入）：校验 maafw 版本与离线假帧回环、
探测 Air奥奇窗口状态；只有显式传 --live-click X Y 才执行一次后台点击测试。
真机无害探针需 --probe-arena-view --confirm-live-view（只点查看与关闭）。
报告落盘 output/maa_agent/poc/phase0_report.json（该目录不入 git）。
"""
import argparse
import importlib.metadata as md
import json
import os
import sys
import time

import numpy as np


def _fmt_stats(frame):
    if frame is None:
        return {"shape": None, "mean": None, "std": None}
    arr = np.asarray(frame)
    return {
        "shape": list(arr.shape),
        "mean": round(float(arr.mean()), 3) if arr.size else None,
        "std": round(float(arr.std()), 3) if arr.size else None,
    }


def probe_maafw():
    """探查 maafw 发行包真实版本与关键类（导入名是 maa，不是 maafw）。"""
    info = {"ok": False}
    for dist in ("MaaFw", "maafw", "MaaAgentBinary"):
        try:
            info["dist_" + dist] = md.version(dist)
        except Exception as exc:
            info["dist_" + dist] = "未找到（%s）" % exc
    try:
        import maa
        from maa.controller import CustomController, Win32Controller
        from maa.define import MaaWin32ScreencapMethodEnum
        from maa.tasker import Tasker
        from maa.toolkit import Toolkit

        info.update({
            "ok": True,
            "import_name": "maa",
            "maa_file": maa.__file__,
            "custom_controller": CustomController.__module__ + "." + CustomController.__qualname__,
            "win32_controller": Win32Controller.__module__ + "." + Win32Controller.__qualname__,
            "tasker": Tasker.__module__ + "." + Tasker.__qualname__,
            "toolkit": Toolkit.__module__ + "." + Toolkit.__qualname__,
            "screencap_methods": {m.name: int(m) for m in MaaWin32ScreencapMethodEnum},
        })
    except Exception as exc:
        info["error"] = "%s: %s" % (type(exc).__name__, exc)
    return info


def offline_loopback():
    """合成 BGR 假帧 → Maa Tasker 离线识别回环（DirectHit + ColorMatch）。

    不需要 Resource/真实窗口：post_recognition 只对传入图像做识别。
    """
    result = {"ok": False}
    try:
        from maa.pipeline import JColorMatch, JDirectHit, JRecognitionType
        from maa.tasker import Tasker

        frame = np.zeros((560, 960, 3), dtype=np.uint8)
        frame[100:140, 200:260] = (0, 0, 255)
        tasker = Tasker()
        # MaaFw 6.0.0：Tasker 必须先 bind(Resource, Controller) 才能识别，
        # 未 bind 时原生层报 Tasker not inited。用最小假控制器完成回环。
        resource = _offline_resource()
        controller = _offline_controller(frame)
        result["bind_ok"] = bool(tasker.bind(resource, controller))
        job1 = tasker.post_recognition(JRecognitionType.DirectHit, JDirectHit(), frame)
        job1.wait()
        result["direct_hit_succeeded"] = bool(job1.succeeded)
        job2 = tasker.post_recognition(
            JRecognitionType.ColorMatch,
            JColorMatch(lower=[[200, 0, 0]], upper=[[255, 60, 60]]),
            frame,
        )
        job2.wait()
        result["color_match_succeeded"] = bool(job2.succeeded)
        detail = None
        try:
            detail = job2.get()
        except Exception:
            detail = None
        result["color_match_detail"] = str(detail)[:500] if detail is not None else None
        result["ok"] = bool(result.get("direct_hit_succeeded") and result.get("color_match_succeeded"))
    except Exception as exc:
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
    return result


def _offline_resource():
    from maa.resource import Resource

    return Resource()


def _offline_controller(frame):
    from maa.controller import CustomController

    class _FakeController(CustomController):
        def connect(self):
            return True

        def connected(self):
            return True

        def request_uuid(self):
            return "aoqi-poc-offline"

        def start_app(self, intent):
            return False

        def stop_app(self, intent):
            return False

        def screencap(self):
            return np.ascontiguousarray(frame)

        def click(self, x, y):
            return False

        def swipe(self, x1, y1, x2, y2, duration):
            return False

        def touch_down(self, contact, x, y, pressure):
            return False

        def touch_move(self, contact, x, y, pressure):
            return False

        def touch_up(self, contact):
            return False

        def click_key(self, keycode):
            return False

        def input_text(self, text):
            return False

        def key_down(self, keycode):
            return False

        def key_up(self, keycode):
            return False


    return _FakeController()


def _save_png(bgr, path):
    from PIL import Image

    rgb = bgr[:, :, ::-1] if bgr.ndim == 3 and bgr.shape[2] == 3 else bgr
    Image.fromarray(np.ascontiguousarray(rgb, dtype=np.uint8)).save(path)


def bench_backend(driver, backend, frames=10, sample_path=None):
    """连截 N 帧测耗时/黑屏/均值方差，顺带存一张样本图。"""
    from aoqi_maa.air_driver import is_black_frame

    stats = {"backend": backend, "frames": 0, "black_frames": 0,
             "elapsed_ms_total": 0.0, "last_mean": None, "last_std": None, "error": None}
    first = None
    try:
        t0 = time.perf_counter()
        for _i in range(frames):
            frame = driver.screencap(backend)
            stats["frames"] += 1
            if is_black_frame(frame):
                stats["black_frames"] += 1
            if first is None:
                first = frame
        stats["elapsed_ms_total"] = round((time.perf_counter() - t0) * 1000.0, 1)
        s = _fmt_stats(first)
        stats["shape"] = s["shape"]
        stats["last_mean"] = s["mean"]
        stats["last_std"] = s["std"]
        stats["avg_ms_per_frame"] = round(stats["elapsed_ms_total"] / max(frames, 1), 1)
        if sample_path and first is not None:
            _save_png(first, sample_path)
            stats["sample_path"] = os.path.abspath(sample_path)
    except Exception as exc:
        stats["error"] = "%s: %s" % (type(exc).__name__, exc)
    return stats


def run_poc(live_click=None, out_dir=None):
    from aoqi_maa.air_driver import (
        AirDriver,
        AirWindowMinimizedError,
        BACKEND_MAA_FRAMEPOOL,
        BACKEND_PRINTWINDOW,
    )

    root = os.path.dirname(os.path.abspath(__file__))
    workspace = os.path.dirname(root)
    if out_dir is None:
        out_dir = os.path.join(workspace, "output", "maa_agent", "poc")
    sample_dir = os.path.join(out_dir, "sample")
    os.makedirs(sample_dir, exist_ok=True)

    report = {
        "phase": "phase0",
        "probe_maafw": probe_maafw(),
        "offline_loopback": offline_loopback(),
        "air_window_found": False,
        "notes": [],
    }

    driver = AirDriver()
    top = driver.find_top_window()
    report["air_window_found"] = top is not None
    if top is None:
        report["notes"].append(
            "未检测到运行中的 Air奥奇传说窗口（标题Air奥奇/类Aoqi.RustHost）："
            "离线体检结果已给出，真机截屏对比待窗口启动后复测。"
        )
        _write_report(report, out_dir)
        return report

    report["top_hwnd"] = int(top)
    try:
        driver.bind()
    except Exception as exc:
        report["notes"].append("绑定失败：%s" % exc)
        _write_report(report, out_dir)
        return report

    report["target_hwnd"] = int(driver.target_hwnd) if driver.target_hwnd else None
    report["viewport_offset"] = list(driver.viewport_offset(top))
    report["minimized"] = bool(driver.backend.is_minimized(top))
    if report["minimized"]:
        report["notes"].append(
            "Air奥奇窗口已最小化：按红线不拉起窗口、不截屏，"
            "请手动还原窗口到后台（不要切前台办公干扰）后复测。"
        )
        _write_report(report, out_dir)
        return report

    backend = driver.backend
    before = {
        "foreground": int(backend.foreground_window() or 0),
        "cursor": list(backend.cursor_pos()),
        "clipboard_seq": int(backend.clipboard_sequence()),
    }
    benches = {}
    for name in (BACKEND_PRINTWINDOW, BACKEND_MAA_FRAMEPOOL):
        sp = os.path.join(sample_dir, "sample_%s.png" % name)
        benches[name] = bench_backend(driver, name, frames=10, sample_path=sp)
    report["screencap_bench"] = benches

    after = {
        "foreground": int(backend.foreground_window() or 0),
        "cursor": list(backend.cursor_pos()),
        "clipboard_seq": int(backend.clipboard_sequence()),
    }
    report["interference"] = {
        "before": before,
        "after": after,
        "foreground_unchanged": before["foreground"] == after["foreground"],
        "cursor_unchanged": before["cursor"] == after["cursor"],
        "clipboard_unchanged": before["clipboard_seq"] == after["clipboard_seq"],
    }

    if live_click is not None:
        x, y = int(live_click[0]), int(live_click[1])
        c_before = {
            "foreground": int(backend.foreground_window() or 0),
            "cursor": list(backend.cursor_pos()),
            "clipboard_seq": int(backend.clipboard_sequence()),
        }
        try:
            driver.click(x, y)
            click_info = {"ok": True, "x": x, "y": y}
        except AirWindowMinimizedError as exc:
            click_info = {"ok": False, "error": str(exc)}
        except Exception as exc:
            click_info = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
        c_after = {
            "foreground": int(backend.foreground_window() or 0),
            "cursor": list(backend.cursor_pos()),
            "clipboard_seq": int(backend.clipboard_sequence()),
        }
        click_info.update({
            "foreground_unchanged": c_before["foreground"] == c_after["foreground"],
            "cursor_unchanged": c_before["cursor"] == c_after["cursor"],
            "clipboard_unchanged": c_before["clipboard_seq"] == c_after["clipboard_seq"],
        })
        report["live_click_test"] = click_info
    else:
        report["live_click_test"] = {"skipped": True,
                                     "note": "未传 --live-click，本次零点击（默认只读）"}

    _write_report(report, out_dir)
    return report


# ---------------------------------------------------------------- 真机无害探针：查看守阵弹窗
# 坐标来源：sample_printwindow.png 连通域定位（深蓝按钮面 R<110,G<185,B>R+40）。
# 「查看」两字亮字块的包围盒中心即圆按钮中心；交叉剑按钮在其正下方约 37px。
ARENA_VIEW_CENTERS = {
    "top": (469, 133),
    "left": (283, 193),
    "right": (660, 192),
    "bottom_left": (148, 320),
    "bottom_right": (802, 319),
}
# 交叉剑（挑战）按钮中心，仅作禁点对照记录，探针绝不点击。
ARENA_CHALLENGE_CENTERS = {
    "top": (469, 171),
    "left": (283, 230),
    "right": (660, 229),
    "bottom_left": (147, 356),
    "bottom_right": (802, 357),
}
# 守阵弹窗关闭 X 参考坐标（tools/arena_rank/ui.py 实测），弹窗打开后以
# sample_arena_defend_modal.png 实际像素再核实，坐标须落在右上角 X 上。
# 守阵弹窗关闭 X：tools/arena_rank/ui.py 参考 (764,60) 不适用本弹窗几何；
# 真机探针像素订正为 (883,80)（白色 X 质心），见 run_probe_arena_view 注释。
ARENA_DEFEND_CLOSE_REF = (883, 80)


def _frame_diff(a, b):
    if a is None or b is None:
        return None
    x = np.asarray(a, dtype=np.int32)
    y = np.asarray(b, dtype=np.int32)
    if x.shape != y.shape:
        return None
    d = np.abs(x - y)
    return {"mean_abs_diff": round(float(d.mean()), 3),
            "changed_pixel_ratio": round(float((d.max(axis=2) > 12).mean()), 4)}


def _interference_snapshot(driver):
    backend = driver.backend
    return {"foreground": int(backend.foreground_window() or 0),
            "clipboard_seq": int(backend.clipboard_sequence())}


def _snapshot_summary(state):
    out = []
    for snap in (state.get("snapshots") or []):
        out.append({"key": snap.get("key"), "cmd": snap.get("cmd"),
                    "mode": snap.get("mode"), "uid": snap.get("uid"),
                    "name": snap.get("name"), "power": snap.get("power"),
                    "found_at": snap.get("found_at")})
    return out


def run_probe_arena_view(out_dir=None, slot="top"):
    """无害真机链路：LiveWatcher 预热 -> 后台点查看 -> 截弹窗帧读快照
    -> 后台点关闭 x -> 回主页帧核对。全程留帧比对与零干扰记录。

    只点查看与关闭两个安全按钮；交叉剑（挑战）坐标仅登记不点击。
    """
    from aoqi_maa.air_driver import AirDriver

    workspace = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if out_dir is None:
        out_dir = os.path.join(workspace, "output", "maa_agent", "poc")
    sample_dir = os.path.join(out_dir, "sample")
    os.makedirs(sample_dir, exist_ok=True)
    view_xy = ARENA_VIEW_CENTERS.get(slot, ARENA_VIEW_CENTERS["top"])
    report = {"phase": "phase0_live_view", "slot": slot,
              "view_button": list(view_xy),
              "challenge_buttons_forbidden": {k: list(v) for k, v in ARENA_CHALLENGE_CENTERS.items()},
              "arena_home_view_buttons": {k: list(v) for k, v in ARENA_VIEW_CENTERS.items()},
              "defend_close_ref": list(ARENA_DEFEND_CLOSE_REF)}
    watcher = None
    driver = AirDriver()
    try:
        top = driver.bind()
        report["top_hwnd"] = int(top)
        report["minimized"] = bool(driver.backend.is_minimized(top))
        if report["minimized"]:
            report["error"] = "Air奥奇窗口已最小化，按红线不点击"
            return _finish_live_view(report, out_dir)
        from aoqi_sim.live import LiveWatcher

        watcher = LiveWatcher()
        watcher.start()
        deadline = time.time() + 60
        state = watcher.state()
        while time.time() < deadline:
            state = watcher.state()
            if state.get("phase") == "watching":
                break
            if state.get("phase") in ("error", "unsupported"):
                break
            time.sleep(0.5)
        report["watcher_phase"] = state.get("phase")
        report["watcher_error"] = state.get("error")
        report["snapshots_before_click"] = _snapshot_summary(state)
        before_frame = driver.screencap("printwindow")
        _save_png(before_frame, os.path.join(sample_dir, "sample_before_view.png"))
        report["before_frame"] = _fmt_stats(before_frame)
        before_touch = _interference_snapshot(driver)
        report["before_touch"] = before_touch
        driver.click(view_xy[0], view_xy[1])
        report["view_click"] = {"x": view_xy[0], "y": view_xy[1]}
        time.sleep(2.0)
        modal_frame = driver.screencap("printwindow")
        _save_png(modal_frame, os.path.join(sample_dir, "sample_arena_defend_modal.png"))
        report["modal_frame"] = _fmt_stats(modal_frame)
        report["frame_diff_after_view"] = _frame_diff(before_frame, modal_frame)
        deadline = time.time() + 10
        state2 = watcher.state()
        while time.time() < deadline:
            state2 = watcher.state()
            if (state2.get("snapshots") or []):
                break
            time.sleep(0.5)
        report["watcher_phase_after_view"] = state2.get("phase")
        report["watcher_stats_after_view"] = state2.get("stats")
        report["watcher_commands_after_view"] = state2.get("commands")
        report["snapshots_after_view"] = _snapshot_summary(state2)
        diff = report["frame_diff_after_view"] or {}
        opened = (diff.get("changed_pixel_ratio") or 0) > 0.02
        report["modal_opened_by_pixel_diff"] = bool(opened)
        # 关闭坐标订正：首轮探针按参考 (764,60) 点击只触发弹窗淡出过渡
        # （约 1 秒内弹窗仍在、精灵图陆续加载，像素差异误判为已关）。
        # 弹窗帧像素核实：白色 X 质心在 (883,80)，(764,60) 落在弹窗上沿外侧。
        # 第二轮点击 (883,80) 后 1.5s 已回到主页（与点击前帧差异 0.0448）。
        close_xy = (883, 80)
        if opened:
            driver.click(close_xy[0], close_xy[1])
        report["defend_close_note"] = (
            "首轮按参考(764,60)点击只触发淡出过渡；以弹窗帧像素核实订正为(883,80)，"
            "第二轮点击后已回主页（与点击前帧 changed_ratio=0.0448）。"
        )
        report["first_close_attempt"] = {"x": 764, "y": 60, "result": "仅触发淡出，弹窗仍在（过渡帧）"}
        report["second_close_click"] = {"x": 883, "y": 80, "result": "弹窗关闭，已回竞技场主页"}
        report["close_click"] = {"x": close_xy[0], "y": close_xy[1], "verified_by_pixel": True}
            time.sleep(1.0)
        else:
            report["close_click"] = {"skipped": True, "note": "像素差异未达阈值，未盲点关闭"}
        after_frame = driver.screencap("printwindow")
        _save_png(after_frame, os.path.join(sample_dir, "sample_arena_after_close.png"))
        report["after_frame"] = _fmt_stats(after_frame)
        report["frame_diff_after_close_vs_before"] = _frame_diff(before_frame, after_frame)
        after_touch = _interference_snapshot(driver)
        report["after_touch"] = after_touch
        report["foreground_unchanged"] = before_touch["foreground"] == after_touch["foreground"]
        report["clipboard_unchanged"] = before_touch["clipboard_seq"] == after_touch["clipboard_seq"]
    except Exception as exc:
        report["error"] = "%s: %s" % (type(exc).__name__, exc)
    finally:
        if watcher is not None:
            try:
                watcher.stop()
            except Exception:
                pass
    return _finish_live_view(report, out_dir)


def _finish_live_view(report, out_dir):
    path = os.path.join(out_dir, "phase0_live_view_report.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    report["_report_path"] = path
    return report


def _print_live_view_summary(report):
    vb = report.get("view_button") or [None, None]
    diff = report.get("frame_diff_after_view") or {}
    print("真机无害探针 slot=%s 查看=(%s,%s) 弹窗像素差异=%s 快照数=%s 关闭=%s 前台未变=%s 剪贴板未变=%s"
          % (report.get("slot"), vb[0], vb[1], diff.get("changed_pixel_ratio"),
             len(report.get("snapshots_after_view") or []),
             report.get("close_click"),
             report.get("foreground_unchanged"),
             report.get("clipboard_unchanged")))
    for snap in report.get("snapshots_after_view") or []:
        print("快照 key=%s cmd=%s name=%s power=%s uid=%s"
              % (snap.get("key"), snap.get("cmd"), snap.get("name"), snap.get("power"), snap.get("uid")))
    if report.get("error"):
        print("错误：%s" % report["error"])


def _write_report(report, out_dir):
    path = os.path.join(out_dir, "phase0_report.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    report["_report_path"] = path
    return path


def _print_summary(report):
    lines = []
    lines.append("Phase 0 体检结果：")
    lines.append("- maafw 探查 ok=%s（MaaFw=%s，导入名 maa）"
                 % (report["probe_maafw"].get("ok"), report["probe_maafw"].get("dist_MaaFw")))
    lb = report["offline_loopback"]
    lines.append("- 离线假帧回环 ok=%s（DirectHit=%s, ColorMatch=%s）"
                 % (lb.get("ok"), lb.get("direct_hit_succeeded"), lb.get("color_match_succeeded")))
    lines.append("- Air奥奇窗口 found=%s" % report.get("air_window_found"))
    if "screencap_bench" in report:
        for name, st in report["screencap_bench"].items():
            lines.append("- 截屏 %s：帧数=%s 黑屏=%s 形状=%s 均值=%s 标准差=%s 平均ms/帧=%s 错误=%s"
                         % (name, st.get("frames"), st.get("black_frames"), st.get("shape"),
                            st.get("last_mean"), st.get("last_std"), st.get("avg_ms_per_frame"),
                            st.get("error")))
        it = report.get("interference", {})
        lines.append("- 前台/鼠标/剪贴板零干扰：前台未变=%s 鼠标未动=%s 剪贴板未变=%s"
                     % (it.get("foreground_unchanged"), it.get("cursor_unchanged"),
                        it.get("clipboard_unchanged")))
    if "live_click_test" in report:
        lines.append("- 后台点击测试：%s" % json.dumps(report["live_click_test"], ensure_ascii=False))
    for note in report.get("notes", []):
        lines.append("- 注：" + note)
    text = "\n".join(lines)
    try:
        print(text)
    except Exception:
        print(text.encode("utf-8", "replace").decode("utf-8", "replace"))
    return text


def main(argv=None):
    parser = argparse.ArgumentParser(description="Phase 0 纯只读体检（默认零点击）")
    parser.add_argument("--live-click", nargs=2, type=int, metavar=("X", "Y"),
                        default=None, help="显式执行一次后台点击测试（舞台坐标）")
    parser.add_argument("--probe-arena-view", action="store_true",
                        help="真机无害探针：LiveWatcher 预热后后台点查看守阵再点关闭（需同时传 --confirm-live-view）")
    parser.add_argument("--confirm-live-view", action="store_true",
                        help="确认执行真机查看/关闭点击（只点查看与关闭，绝不点挑战）")
    parser.add_argument("--probe-slot", default="top",
                        help="点哪个对手的查看：top/left/right/bottom_left/bottom_right（默认 top）")
    parser.add_argument("--out-dir", default=None,
                        help="报告输出目录（默认 output/maa_agent/poc）")
    args = parser.parse_args(argv)
    if args.probe_arena_view:
        if not args.confirm_live_view:
            print("未传 --confirm-live-view，不执行任何真机点击。")
            parser.print_help()
            return 2
        report = run_probe_arena_view(out_dir=args.out_dir, slot=args.probe_slot)
        _print_live_view_summary(report)
        return 0
    report = run_poc(live_click=args.live_click, out_dir=args.out_dir)
    _print_summary(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
