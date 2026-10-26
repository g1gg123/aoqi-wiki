# -*- coding: utf-8 -*-
"""精灵试用自动跑批：命令行入口（v1）。

用法（**管理员** PowerShell，pktmon 抓包需要管理员权限）：

    python tools/trial_auto/run_batch.py --batch tmp/trial-batch.json \\
        --out output/精灵试用/auto/<批次名> [--keep-raw] [--countdown 3] \\
        [--strategy wm_char] [--cache <缓存目录>] [--dry-run]

- 批次文件格式见 `tools/trial_auto/batch.py` 与规格 4.1 节（含白板声明与手动设定）；
- 真实依赖在这里组装：`arena_rank.ui` 的后台点击/状态等待、`arena_rank.capture`
  的多端口抓包、`paste.import_code`、`trial_replay.read_report`；
- 启动时加载官方图鉴（战报核对需要 raceId→本体映射）：加载失败**拒绝启动**，
  不退回「不核对」；加载后先打印白板设定/手动设定，确认游戏里的实际状态后按回车开始；
- 跑批期间阻止系统睡眠，每场开始前检测锁屏（锁定即停批）；
- 坐标与状态探针还没校准（`ui_trial.py` 里全是占位值）时拒绝真机跑批（退出码 4），
  真机校准由后续里程碑在用户本机完成；
- `--dry-run` 只解析批次 + 预检阵型代码，不驱动游戏、不加载资源、不需要管理员。

退出码：0 全部成功且未停批；1 有失败、停批或中止；2 批次文件/参数有误；
3 环境问题（非管理员、找不到窗口、视口不符、官方资源不可用等）；4 坐标/探针未校准。
"""
import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client.formation_code import base_race_of            # noqa: E402
from aoqi_client.resources import Downloader, fetch_all       # noqa: E402
from aoqi_sim import sources as sim_sources                   # noqa: E402
from tools.arena_rank import capture, ui, win32               # noqa: E402
from tools.trial_auto import batch as trial_batch             # noqa: E402
from tools.trial_auto import bonus as trial_bonus             # noqa: E402
from tools.trial_auto import paste, precheck, runner, system, ui_trial  # noqa: E402

SCREEN_LAG = 2.3   # M0 实测 PrintWindow 截图约滞后 2 秒：点击/滚动后至少等这么久再读像素


class BonusUi(object):
    """`bonus.apply_bonus` 要的界面操作（真机实现）。

    每次点击/滚动后记时间，读像素前补足 `SCREEN_LAG`，避免读到点击之前的旧画面。
    """

    def __init__(self, hwnd, clicker, pause, log, templates):
        self.hwnd = hwnd
        self.clicker = clicker
        self.pause = pause
        self.log = log
        self.templates = templates
        self.last_action = 0.0

    def _touch(self):
        self.last_action = time.time()

    def _getter(self):
        wait = self.last_action + SCREEN_LAG - time.time()
        if wait > 0:
            self.pause(wait)
        pixels = ui.render_pixels(self.hwnd)
        return trial_bonus.make_getter(pixels, ui_trial._content_offset(self.hwnd))

    def click(self, x, y):
        self.clicker.click(x, y)
        self._touch()

    def sleep(self, seconds):
        self.pause(seconds)

    def open(self, side):
        self.click(*trial_bonus.OPEN_BUTTON[side])
        found = ui_trial.wait_for_state(self.hwnd, ui_trial.STATE_BONUS_PANEL, timeout=8.0,
                                        log=self.log)[0]
        self._touch()   # 面板弹出有动画：按刚操作过处理，读之前补足滞后
        return found

    def close(self):
        self.click(*trial_bonus.PANEL_CLOSE)
        found = ui_trial.wait_for_state(self.hwnd, ui_trial.STATE_TRIAL_SETUP, timeout=8.0,
                                        log=self.log)[0]
        self._touch()
        return found

    def read(self):
        return trial_bonus.read_panel(self._getter(), self.templates)

    def count(self, side):
        return trial_bonus.main_count(self._getter(), side)

    def scroll(self, notches):
        trial_bonus.foreground_wheel(self.hwnd, trial_bonus.WHEEL_POINT, notches, log=self.log)
        self._touch()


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
    parser.add_argument("--strategy", default=paste.STRATEGY_WM_CHAR,
                        choices=list(paste.STRATEGIES),
                        help="填代码策略（M0 实测：后台 Ctrl+V 粘不进去，默认逐字 %(default)s）")
    parser.add_argument("--window-title", default=None,
                        help="游戏窗口标题子串（缺省用 My奥奇传说Pro）")
    parser.add_argument("--cache", default=os.path.join(ROOT, "cache"),
                        help="官方资源缓存目录（相对路径按仓库根目录解析，与 roster_main.py、"
                             "battle_sim_main.py 共用；默认 %(default)s）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只解析批次与预检代码，不驱动游戏、不加载资源（不需要管理员）")
    return parser


def _resolve_cache(value):
    """缓存目录：相对路径按仓库根目录解析（管理员 PowerShell 的当前目录是 system32），
    默认与 roster_main.py 等入口共用仓库根下的 cache/。"""
    if not value:
        return os.path.join(ROOT, "cache")
    if os.path.isabs(value):
        return value
    return os.path.abspath(os.path.join(ROOT, value))


def _describe_batch(batch):
    ports = "、".join(str(port) for port in batch["ports"])
    _print_line("批次：%s（%d 条实验，端口 %s）"
                % (batch["name"], len(batch["experiments"]), ports))
    for index, exp in enumerate(batch["experiments"], 1):
        _print_line("  %d. %s（repeat=%d）%s"
                    % (index, exp["name"], exp["repeat"],
                       "：" + exp["note"] if exp["note"] else ""))


def _setup_lines(batch):
    """本批白板设定与手动设定的中文行（`confirm_setup` 与 `--dry-run` 共用）。"""
    whiteboard = batch.get("whiteboard") if isinstance(batch, dict) else None
    lines = []
    if whiteboard:
        lines.append("本批白板设定（滑条手设，不能随代码导入）：")
        for key, value in whiteboard.items():
            lines.append("  %s：%s" % (key, value))
    else:
        lines.append("本批不含白板。")
    manual = (batch.get("manual_setup") or "") if isinstance(batch, dict) else ""
    lines.append("手动设定（抓包拿不到、游戏里当前实际存在的全部手动改动）：%s" % (manual or "无"))
    return lines


def _dry_run(batch):
    """只做批次解析与代码预检，不碰游戏、不加载资源；返回退出码。"""
    _describe_batch(batch)
    for line in _setup_lines(batch):
        _print_line(line)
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


def make_base_of(src):
    """`src["dictionary"]` → raceId→本体 raceId 的映射函数（战报核对用）。

    图鉴键是字符串 raceId，记录里也有 raceId；两者都试，缺 raceId 的记录跳过。
    """
    records = {}
    for key, record in (src.get("dictionary") or {}).items():
        if not isinstance(record, dict):
            continue
        race_id = record.get("raceId")
        if isinstance(race_id, bool) or not isinstance(race_id, int):
            try:
                race_id = int(record.get("raceId") or key)
            except (TypeError, ValueError):
                continue
        records[int(race_id)] = record
    return lambda race: base_race_of(records, race)


def confirm_setup(batch, input_fn=input, print_fn=_print_line):
    """启动前打印本批白板设定/手动设定，确认游戏实际状态后按回车开始；输入 q 取消。

    返回 False 表示用户取消。手动改动跨批次保留（修复规格第二节第 7 条），所以这里
    要求用户确认「上一批没改回的改动也在清单里」。
    """
    for line in _setup_lines(batch):
        print_fn(line)
    print_fn("提醒：上一批的手动养成改动如果没改回，仍在游戏里。")
    print_fn("提醒：请先把游戏手动开到精灵试用摆阵主界面（本工具不做大厅路径，界面退到大厅就停批）。")
    print_fn("确认游戏里的实际状态与上面一致后按回车开始，输入 q 取消：")
    answer = input_fn("")
    return str(answer).strip().lower() != "q"


def summary_lines(outcome, out_dir=None):
    """批次结束的中文汇总行：成功/失败（逐场原因）/未执行、停批原因、产物目录。"""
    outcome = outcome if isinstance(outcome, dict) else {}
    results = list(outcome.get("results") or [])
    unrun = list(outcome.get("unrun") or [])
    found = [run for run in results if run.get("status") == "found"]
    failed = [run for run in results if run.get("status") != "found"]
    lines = ["跑批汇总：成功 %d 场，失败 %d 场，未执行 %d 场"
             % (len(found), len(failed), len(unrun))]
    for run in failed:
        lines.append("  失败（%s）：%s" % (run.get("name") or "?", run.get("reason") or "未知原因"))
    if unrun:
        lines.append("  未执行：%s"
                     % "、".join("%s（第 %s 场）" % (item.get("name"), item.get("index"))
                                 for item in unrun))
    if outcome.get("stopped"):
        lines.append("停批：%s" % (outcome.get("stop_reason") or "未知原因"))
    else:
        lines.append("没有停批。")
    if out_dir:
        lines.append("产物目录：%s" % out_dir)
    return lines


# 界面出现后再等一下才点（M0 实测：刚出现时点击可能被过场动画吞掉）
UI_SETTLE = 0.8


def _build_deps(hwnd, target, out_dir, strategy, log, src):
    """组装真实依赖；返回 `(runner.Deps, cleanup)`，`cleanup` 用于中止/异常收尾停抓包。"""
    clicker = ui.Clicker(target)
    raw_dir = os.path.join(out_dir, "raw")
    state = {"etl": None, "raw": None, "seq": 0}

    def _pause(seconds):
        if not ui.sleep(seconds, log=log):
            raise runner.Aborted("检测到 ESC，中止")

    def goto_trial_setup():
        # 不做大厅路径：按当前界面逐步退回摆阵主界面（战斗中就等它打完），退到大厅抛 LeftTrial
        if not ui.wait_until_restored(hwnd, log=log):
            raise runner.Aborted("窗口最小化等待超时或检测到 ESC")
        return ui_trial.return_to_setup(hwnd, clicker, log=log, sleep=_pause)

    def _wait(state, timeout):
        return ui_trial.wait_for_state(hwnd, state, timeout=timeout, log=log)[0]

    def paste_import(side, code):
        """主界面 → 布阵页 → 导入框 → 逐字输入 → 预览框确定导入 → 关布阵页回主界面。"""
        clicker.click(*(ui_trial.LEFT_LINEUP if side == "left" else ui_trial.RIGHT_LINEUP))
        if not _wait(ui_trial.STATE_LINEUP, 8.0):
            log("布阵页没有出现，本场判失败")
            return False
        _pause(UI_SETTLE)   # M0 实测：页面刚出现时点击可能被过场动画吞掉
        clicker.click(*ui_trial.LINEUP_IMPORT)
        if (not _wait(ui_trial.STATE_IMPORT_DIALOG, 4.0)
                and ui_trial.match_state(hwnd, ui_trial.STATE_LINEUP) is True):
            log("导入框没出现、仍在布阵页：补点一次「导入」")
            clicker.click(*ui_trial.LINEUP_IMPORT)
        # 修复规格 2026-10-25 之后：等导入框失败即停，不再继续粘贴（否则粘到别的界面）
        if not _wait(ui_trial.STATE_IMPORT_DIALOG, 6.0):
            log("导入框没有出现（wait_for_state 超时），本场判失败")
            return False
        _pause(UI_SETTLE)
        try:
            paste.import_code(target, ui_trial.IMPORT_FIELD, code, strategy,
                              top_hwnd=hwnd, clicker=clicker, log=log)
        except paste.PasteError as exc:
            log("粘贴代码失败：%s" % exc)
            return False
        # 输完代码游戏会自动弹预览框（非法代码弹导入失败）；没弹就点一次「导入阵型」兜底
        waiting = (ui_trial.STATE_IMPORT_PREVIEW, ui_trial.STATE_IMPORT_FAILED)
        found, _elapsed = ui_trial.wait_for_any(hwnd, waiting, timeout=6.0, log=log)
        if found is None:
            clicker.click(*ui_trial.IMPORT_SUBMIT)
            found, _elapsed = ui_trial.wait_for_any(hwnd, waiting, timeout=6.0, log=log)
        if found == ui_trial.STATE_IMPORT_FAILED:
            log("游戏提示「阵型代码有误，导入失败」")
            return False
        if found != ui_trial.STATE_IMPORT_PREVIEW:
            log("导入预览框没有出现，本场判失败")
            return False
        _pause(UI_SETTLE)
        clicker.click(*ui_trial.IMPORT_CONFIRM)
        if not _wait(ui_trial.STATE_LINEUP, 8.0):
            log("确定导入后没有回到布阵页，本场判失败")
            return False
        _pause(UI_SETTLE)
        clicker.click(*ui_trial.LINEUP_CLOSE)
        if not _wait(ui_trial.STATE_TRIAL_SETUP, 8.0):
            log("关闭布阵页后没有回到摆阵主界面，本场判失败")
            return False
        return True

    def import_ok():
        # 界面像素探针只做早期拦截（不参与成功判定）：真正的成功判定在战报核对里。
        # 预览框出现说明代码被游戏接受；这里只确认已回到主界面、没有导入失败弹窗。
        if ui_trial.match_state(hwnd, ui_trial.STATE_IMPORT_FAILED):
            log("导入后出现「阵型代码有误/已过期」提示")
            return False
        return ui_trial.match_state(hwnd, ui_trial.STATE_TRIAL_SETUP) is True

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

    bonus_ui = BonusUi(hwnd, clicker, _pause, log, trial_bonus.load_templates())

    def apply_bonus(side, names):
        return trial_bonus.apply_bonus(bonus_ui, side, names, log=log)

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
        base_of=make_base_of(src),
        desktop_locked=system.desktop_locked,
        recover=lambda: ui_trial.recover_after_abort(hwnd, clicker, log=log),
        sleep=_pause,
        log=log,
        should_abort=ui.escape_pressed,
        apply_bonus=apply_bonus,
    )
    return deps, cleanup


def _load_src(cache_dir):
    """加载官方资源（图鉴等），返回 `(src, resources_version)`；失败抛异常由 main 处理。"""
    fetched = fetch_all(Downloader(cache_dir), keys=sim_sources.KEYS, log=_print_line)
    src = sim_sources.load_sources(fetched.files, fetched.provenance)
    provenance = src.get("provenance") if isinstance(src, dict) else None
    version = provenance.get("manifest_version") if isinstance(provenance, dict) else None
    return src, version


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

    # 官方资源：战报核对需要 raceId→本体映射；加载失败拒绝启动，不退回「不核对」
    cache_dir = _resolve_cache(args.cache)
    _print_line("加载官方资源（战报核对需要图鉴）：%s" % cache_dir)
    try:
        src, resources_version = _load_src(cache_dir)
    except Exception as exc:  # noqa: BLE001 资源不可用属于环境问题
        _print_line("加载官方资源失败（战报核对需要图鉴，不能跳过）：%s: %s"
                    % (type(exc).__name__, exc))
        return 3
    batch["resources_version"] = resources_version
    batch["strategy"] = args.strategy

    _print_line("请先关闭 Windows 自动锁屏，锁屏后工具会停批。")
    if not confirm_setup(batch, print_fn=_print_line):
        _print_line("已取消。")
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

    if ui_trial.match_state(hwnd, ui_trial.STATE_TRIAL_SETUP) is not True:
        _print_line("游戏不在精灵试用摆阵主界面：请手动开到精灵试用（大厅悬停「战术」→「精灵试用」）后重跑。")
        return 3

    deps, cleanup = _build_deps(hwnd, target, args.out, args.strategy, _print_line, src)
    outcome = {"results": [], "stopped": False, "stop_reason": None, "unrun": []}
    interrupted = False
    system.keep_awake()
    try:
        outcome = runner.run_batch(batch, deps, args.out, keep_raw=args.keep_raw)
    except KeyboardInterrupt:
        _print_line("已按 Ctrl+C 中止。")
        interrupted = True
    except Exception as exc:  # noqa: BLE001 致命异常：收尾后再退出
        _print_line("跑批异常中断：%s: %s" % (type(exc).__name__, exc))
        interrupted = True
    finally:
        system.allow_sleep()
        cleanup()

    if interrupted:
        # 停批清场已由 runner 在停批时调用；这里只兜 Ctrl+C / 致命异常留下的界面
        ui_trial.recover_after_abort(hwnd, log=_print_line)
    for line in summary_lines(outcome, args.out):
        _print_line(line)
    if interrupted:
        return 1
    if outcome.get("stopped") or outcome.get("unrun"):
        return 1
    if any(run.get("status") != "found" for run in outcome.get("results") or []):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
