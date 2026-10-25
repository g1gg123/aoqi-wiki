# -*- coding: utf-8 -*-
"""精灵试用自动跑批：命令行入口（v1）。

用法（**管理员** PowerShell，pktmon 抓包需要管理员权限）：

    python tools/trial_auto/run_batch.py --batch tmp/trial-batch.json \\
        --out output/精灵试用/auto/<批次名> [--keep-raw] [--countdown 3] \\
        [--strategy post_ctrl_v] [--dry-run]

- 批次文件格式见 `tools/trial_auto/batch.py` 与规格 4.1 节；
- 真实依赖在这里组装：`arena_rank.ui` 的后台点击/状态等待、`arena_rank.capture`
  的多端口抓包、`paste.import_code`、`trial_replay.read_report`；
- 坐标与状态探针还没校准（`ui_trial.py` 里全是占位值）时拒绝真机跑批（退出码 4），
  真机校准由后续里程碑在用户本机完成；
- `--dry-run` 只解析批次 + 预检阵型代码，不驱动游戏、不需要管理员。

退出码：0 全部成功；1 有失败或中止；2 批次文件/参数有误；
3 环境问题（非管理员、找不到窗口、视口不符等）；4 坐标/探针未校准。
"""
import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.arena_rank import capture, ui, win32            # noqa: E402
from tools.trial_auto import batch as trial_batch          # noqa: E402
from tools.trial_auto import paste, precheck, runner, ui_trial  # noqa: E402


def _print_line(message):
    """Windows 控制台可能是 GBK：装不下的字符用反斜杠转义，不让脚本崩在打印上。"""
    try:
        print(message)
        sys.stdout.flush()
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(message.encode(encoding, "backslashreplace").decode(encoding, "replace"))
        sys.stdout.flush()


def _build_parser():
    parser = argparse.ArgumentParser(
        description="精灵试用自动跑批（后台点击 + pktmon 抓包 + 现有解析管线）")
    parser.add_argument("--batch", required=True, help="实验批次 JSON 文件")
    parser.add_argument("--out", required=True, help="产物目录（inspection JSON + manifest）")
    parser.add_argument("--keep-raw", action="store_true",
                        help="保留所有原始 pcapng（默认只留失败场）")
    parser.add_argument("--countdown", type=int, default=0,
                        help="开始前倒计时秒数（按 ESC 取消）")
    parser.add_argument("--strategy", default=paste.STRATEGY_POST_CTRL_V,
                        choices=list(paste.STRATEGIES),
                        help="填代码策略（M1 spike 用；默认 %(default)s）")
    parser.add_argument("--window-title", default=None,
                        help="游戏窗口标题子串（缺省用 My奥奇传说Pro）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只解析批次与预检代码，不驱动游戏（不需要管理员）")
    return parser


def _describe_batch(batch):
    ports = "、".join(str(port) for port in batch["ports"])
    _print_line("批次：%s（%d 条实验，端口 %s）"
                % (batch["name"], len(batch["experiments"]), ports))
    for index, exp in enumerate(batch["experiments"], 1):
        _print_line("  %d. %s（repeat=%d）%s"
                    % (index, exp["name"], exp["repeat"],
                       "：" + exp["note"] if exp["note"] else ""))


def _dry_run(batch):
    """只做批次解析与代码预检，不碰游戏；返回退出码。"""
    _describe_batch(batch)
    all_ok = True
    for index, exp in enumerate(batch["experiments"], 1):
        checked = precheck.precheck_experiment(exp)
        if checked["ok"]:
            _print_line("  [预检通过] %d. %s" % (index, exp["name"]))
        else:
            all_ok = False
            _print_line("  [预检失败] %d. %s" % (index, exp["name"]))
            for message in checked["errors"]:
                _print_line("      - %s" % message)
        for side, label in (("left", "我方"), ("right", "对手")):
            for warning in checked[side]["warnings"]:
                _print_line("      警告（%s）：%s" % (label, warning))
    _print_line("只做了预检，没有驱动游戏。")
    return 0 if all_ok else 1


def _build_deps(hwnd, target, out_dir, strategy, log):
    """组装真实依赖；返回 `(runner.Deps, cleanup)`，`cleanup` 用于中止/异常收尾停抓包。"""
    clicker = ui.Clicker(target)
    raw_dir = os.path.join(out_dir, "raw")
    state = {"etl": None, "raw": None, "seq": 0}

    def _pause(seconds):
        if not ui.sleep(seconds, log=log):
            raise runner.Aborted("检测到 ESC，中止")

    def goto_trial_setup():
        if not ui.wait_until_restored(hwnd, log=log):
            raise runner.Aborted("窗口最小化等待超时或检测到 ESC")
        if ui_trial.match_state(hwnd, ui_trial.STATE_TRIAL_SETUP) is True:
            return True
        log("回精灵试用摆阵界面……")
        # TODO 真机校准：这里补「从结果页/其他界面回到大厅 → 战术 → 精灵试用」的最短路径
        clicker.click(*ui_trial.TACTIC_ENTRY)
        _pause(0.8)
        clicker.click(*ui_trial.TRIAL_ENTRY)
        entered, _elapsed = ui_trial.wait_for_state(
            hwnd, ui_trial.STATE_TRIAL_SETUP, timeout=runner.TRIAL_SETUP_TIMEOUT, log=log)
        return entered

    def paste_import(side, code):
        if side == "right":
            clicker.click(*ui_trial.OPPONENT_TAB)
            _pause(0.4)
        entry = ui_trial.MY_IMPORT_ENTRY if side == "left" else ui_trial.OPPONENT_IMPORT_ENTRY
        clicker.click(*entry)
        ui_trial.wait_for_state(hwnd, ui_trial.STATE_IMPORT_DIALOG, timeout=5.0, log=log)
        try:
            paste.import_code(target, ui_trial.IMPORT_FIELD, code, strategy,
                              top_hwnd=hwnd, clicker=clicker, log=log)
        except paste.PasteError as exc:
            log("粘贴代码失败：%s" % exc)
            return False
        _pause(0.3)
        clicker.click(*ui_trial.IMPORT_CONFIRM)
        _pause(0.6)
        return True

    def import_ok():
        # TODO(M2)：这里只看「阵型区已填充」+「没有导入失败弹窗」。上一场遗留/我方刚导入都会让
        # 「已填充」为真，不能证明**本次**代码真的生效（规格反目标：粘错/粘半截还照跑）。
        # M2 真机校准时要补更强校验：先清空/记录导入前阵容指纹，再比导入后的变化。
        if ui_trial.match_state(hwnd, ui_trial.STATE_IMPORT_FAILED):
            log("导入后出现「阵型代码有误/已过期」提示")
            return False
        return ui_trial.match_state(hwnd, ui_trial.STATE_LINEUP_FILLED) is True

    def start_capture(ports):
        os.makedirs(raw_dir, exist_ok=True)
        state["seq"] += 1
        stamp = time.strftime("%Y%m%d-%H%M%S")
        etl = os.path.join(raw_dir, "trial-%s-%02d.etl" % (stamp, state["seq"]))
        capture.start_capture(etl, list(ports))
        state["etl"] = etl
        state["raw"] = os.path.splitext(etl)[0] + ".pcapng"
        log("开始抓包：%s" % state["etl"])
        return state["raw"]

    def stop_capture():
        etl = state.get("etl")
        if not etl:
            raise capture.CaptureError("没有正在进行的抓包")
        pcap = state.get("raw") or os.path.splitext(etl)[0] + ".pcapng"
        pcap = capture.stop_capture(etl, pcap, log=log)
        state["etl"] = None
        state["raw"] = pcap
        try:
            with open(pcap, "rb") as stream:
                return stream.read()
        except OSError as exc:
            raise capture.CaptureError("读不了抓包文件 %s：%s" % (pcap, exc))

    def discard_raw(path):
        if not path:
            return
        for candidate in (path, os.path.splitext(path)[0] + ".etl"):
            if not candidate or not os.path.exists(candidate):
                continue
            try:
                os.remove(candidate)
                log("已删除原始包：%s" % candidate)
            except OSError as exc:
                log("删除原始包失败（%s）：%s" % (candidate, exc))

    def cleanup():
        if state.get("etl"):
            try:
                log("收尾：停止残留的 pktmon 抓包……")
                capture.stop_capture(state["etl"], state.get("raw"), log=log)
            except Exception as exc:  # noqa: BLE001 收尾失败只记日志
                log("收尾停抓包失败：%s" % exc)
            state["etl"] = None

    deps = runner.Deps(
        clicker=clicker,
        paste_import=paste_import,
        import_ok=import_ok,
        start_capture=start_capture,
        stop_capture=stop_capture,
        wait_state=lambda name, timeout: ui_trial.wait_for_state(
            hwnd, name, timeout=timeout, log=log)[0],
        goto_trial_setup=goto_trial_setup,
        discard_raw=discard_raw,
        parse=runner.default_parse,
        sleep=_pause,
        log=log,
        should_abort=ui.escape_pressed,
    )
    return deps, cleanup


def main(argv=None):
    args = _build_parser().parse_args(argv)
    try:
        batch = trial_batch.load_batch(args.batch)
    except trial_batch.BatchError as exc:
        _print_line("批次文件有误：%s" % exc)
        return 2
    if args.dry_run:
        return _dry_run(batch)
    _describe_batch(batch)

    # 启动检查次序按任务说明：DPI → 找窗口 → 视口 → 管理员 → 坐标/探针校准
    win32.enable_dpi_awareness()
    try:
        hwnd, target, size = ui.game_window(args.window_title)
    except Exception as exc:  # noqa: BLE001 找不到窗口都算环境问题
        _print_line("没找到游戏窗口：%s" % exc)
        return 3
    _print_line("窗口：%s（hwnd=%s，CEF=%s，客户区 %dx%d）"
                % (win32.window_title(hwnd), hwnd, target, size[0], size[1]))
    try:
        ui_trial.require_trial_viewport(size)
    except Exception as exc:  # noqa: BLE001
        _print_line(str(exc))
        return 3
    if not capture.is_admin():
        _print_line("需要管理员权限（pktmon 抓包）：请用「以管理员身份运行」的 PowerShell 重跑本命令。")
        return 3
    missing = ui_trial.calibration_missing()
    if missing:
        _print_line("界面坐标与状态探针还没校准（ui_trial.py 里仍是占位值），先别真机跑批。"
                    "缺少 %d 项：" % len(missing))
        for item in missing:
            _print_line("  - %s" % item)
        _print_line("校准方法见规格 §5 M0/M4：把真实坐标填进 tools/trial_auto/ui_trial.py，"
                    "探针像素写进 trial_state_probes.json 后重试。")
        return 4
    if not ui.wait_until_restored(hwnd, log=_print_line):
        _print_line("窗口一直处于最小化（或按了 ESC），退出。")
        return 1
    try:
        os.makedirs(args.out, exist_ok=True)
    except OSError as exc:
        _print_line("建不了产物目录 %s：%s" % (args.out, exc))
        return 3

    for remain in range(args.countdown, 0, -1):
        _print_line("%d 秒后开始……（按 ESC 取消）" % remain)
        if not ui.sleep(1.0, log=_print_line):
            _print_line("已取消。")
            return 1

    deps, cleanup = _build_deps(hwnd, target, args.out, args.strategy, _print_line)
    results = []
    aborted = False
    try:
        results = runner.run_batch(batch, deps, args.out, keep_raw=args.keep_raw)
    except KeyboardInterrupt:
        _print_line("已按 Ctrl+C 中止。")
        aborted = True
    except Exception as exc:  # noqa: BLE001 致命异常：收尾后再退出
        _print_line("跑批异常中断：%s: %s" % (type(exc).__name__, exc))
        aborted = True
    finally:
        cleanup()

    if (aborted or len(results) < len(batch["experiments"]) or ui.escape_pressed()
            or any(str(result.get("reason") or "").startswith("已中止") for result in results)):
        ui_trial.recover_after_abort(hwnd, log=_print_line)

    found = sum(1 for result in results if result.get("status") == "found")
    failed = len(results) - found
    _print_line("跑完：成功 %d 场，失败 %d 场；manifest：%s"
                % (found, failed, os.path.join(args.out, "manifest.json")))
    if failed == 0 and found == len(batch["experiments"]):
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
