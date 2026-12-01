# -*- coding: utf-8 -*-
"""精灵试用跑批：真机单步核对小工具（M1/M2 手动验证用，不抓包、不开战）。

用法（游戏开在精灵试用摆阵主界面，窗口可以在后台但不能最小化）：

    python tools/trial_auto/manual_check.py state                 # 当前界面
    python tools/trial_auto/manual_check.py goto                  # 逐步退回摆阵主界面
    python tools/trial_auto/manual_check.py import left "AQ…LEGEND"   # 导入一侧代码
    python tools/trial_auto/manual_check.py skip                  # 点一次战斗中「跳过」（M2 现场校准坐标）
    python tools/trial_auto/manual_check.py bonus-count           # 主界面左右阵已勾加成条数
    python tools/trial_auto/manual_check.py bonus left 多职协同,战意强化   # 设加成（- 表示清空）
    python tools/trial_auto/manual_check.py calibrate-bonus [side] # 从当前游戏采样并更新特殊加成文字模板
    python tools/trial_auto/manual_check.py cultivation left 超完美 "AQ…LEGEND" [方案号]
                                                                   # 单次切养成并打印报告
    python tools/trial_auto/manual_check.py import-loop left <代码A> <代码B> \\
        [--times 10] [--pause-every 0] [--log 路径]

`import-loop` 交替导入 A/B（奇数次 A、偶数次 B），逐次记录粘贴/校验结果与界面状态；
某次失败会先回一次主界面再继续，界面退到大厅就停止。`--pause-every N` 每 N 次暂停
让人看一眼游戏里是不是对应代码的精灵，输入 n 记为「用户标错配」。结束时打印汇总，
逐次记录写到 `tmp/manual/import-loop-<时间戳>.json`（`--log` 可改路径）。

依赖与 `run_batch.py` 真机跑批完全相同（`_build_deps`、`BonusUi`），只是逐步手动调用。
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.arena_rank import ui                                # noqa: E402
from tools.trial_auto import bonus, cultivation, paste, run_batch, ui_trial  # noqa: E402

SIDE_LABELS = {"left": "左", "right": "右"}


def _maybe_dep(deps, name):
    """取依赖（dict 或带属性的对象都支持）；没有返回 None。"""
    if isinstance(deps, dict):
        return deps.get(name)
    return getattr(deps, name, None)


def _dep(deps, name):
    value = _maybe_dep(deps, name)
    if value is None:
        raise RuntimeError("依赖 %r 没有提供（见 runner.Deps 里的依赖清单）" % name)
    return value


# ---------------------------------------------------------------- import-loop
def _loop_summary(records):
    """逐次记录 → 汇总（成功/失败/用户标错配次数与平均、最长、最短用时）。"""
    seconds = [record["seconds"] for record in records]
    ok = sum(1 for record in records if record["paste_import"] and record["import_ok"])
    mismatch = sum(1 for record in records if record.get("user_mismatch"))
    if seconds:
        mean = round(sum(seconds) / len(seconds), 2)
        longest = max(seconds)
        shortest = min(seconds)
    else:
        mean = longest = shortest = None
    return {"total": len(records), "ok": ok, "failed": len(records) - ok,
            "user_mismatch": mismatch, "mean_seconds": mean,
            "max_seconds": longest, "min_seconds": shortest}


def import_loop(deps, side, codes, times, pause_every=0, input_fn=input, clock=None,
                log=None, state_of=None):
    """交替导入两串代码 `times` 次，逐次记录结果（纯循环，界面副作用全在依赖里）。

    - 第 i 次（从 1 开始）奇数导 A（`codes[0]`）、偶数导 B（`codes[1]`）；
    - 每次记 `{i, label, paste_import, import_ok, seconds, state_after}`；
    - 某次失败（`paste_import` 或 `import_ok` 为假）：调一次 `goto` 回主界面后**继续**；
      `goto` 抛 `ui_trial.LeftTrial` 就停止循环（记进 `stop_reason`）；
    - `pause_every > 0` 时每完成 N 次调 `input_fn` 暂停一次，输入 n 就给这次记
      `user_mismatch: true`；
    - `state_of()` 返回当前界面的中文名（缺省 None，拿不到就记 null）。

    返回 `{"side", "codes", "records", "summary", "stopped", "stop_reason"}`。
    """
    clock = clock or time.time
    log = log or print
    goto = _maybe_dep(deps, "goto_trial_setup")
    records = []
    stop_reason = None

    def _goto_back(why):
        """失败后回一次主界面；返回停止原因（None 表示可以继续）。"""
        if goto is None:
            return None
        try:
            if not goto():
                log("回主界面失败（%s）：导航动作没有执行成功，继续下一次" % why)
        except ui_trial.LeftTrial as exc:
            return str(exc) or "游戏界面退到了大厅"
        return None

    # 先回主界面（开始时界面可能在布阵页/弹窗上）
    try:
        if goto is not None and not goto():
            log("警告：开始时没能确认回到摆阵主界面，继续尝试导入（请人工确认界面）")
    except ui_trial.LeftTrial as exc:
        return {"side": side, "codes": {"A": codes[0], "B": codes[1]}, "records": [],
                "summary": _loop_summary([]), "stopped": True,
                "stop_reason": str(exc) or "游戏界面退到了大厅"}

    for index in range(1, times + 1):
        label = "A" if index % 2 == 1 else "B"
        code = codes[0] if label == "A" else codes[1]
        started = clock()
        try:
            paste_ok = bool(_dep(deps, "paste_import")(side, code))
            import_ok = bool(_dep(deps, "import_ok")()) if paste_ok else False
            state_after = state_of() if state_of is not None else None
        except ui_trial.LeftTrial as exc:
            # 界面退到大厅：停止循环（本次还没记录下来，如实写停批原因）
            stop_reason = str(exc) or "游戏界面退到了大厅"
            break
        seconds = round(clock() - started, 2)
        record = {"i": index, "label": label, "paste_import": paste_ok,
                  "import_ok": import_ok, "seconds": seconds, "state_after": state_after}
        records.append(record)
        if not (paste_ok and import_ok):
            # 失败：回一次主界面（goto 抛 LeftTrial 就停）
            stop_reason = _goto_back("第 %d 次导入失败" % index)
            if stop_reason:
                break
        if pause_every and index % pause_every == 0:
            prompt = ("请看一眼游戏里%s阵是否是代码%s的精灵，回车继续，输入 n 记为错配："
                      % (SIDE_LABELS.get(side, side), label))
            answer = input_fn(prompt)
            if str(answer).strip().lower() == "n":
                record["user_mismatch"] = True

    return {"side": side, "codes": {"A": codes[0], "B": codes[1]},
            "records": records, "summary": _loop_summary(records),
            "stopped": bool(stop_reason), "stop_reason": stop_reason}


def write_result(path, result):
    """把 import-loop 结果写 JSON（先写临时文件再 `os.replace`，失败不覆盖旧结果）。"""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    temp = path + ".tmp"
    try:
        with open(temp, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass
    return path


def import_loop_lines(result):
    """`import-loop` 结束时的中文汇总行。"""
    summary = result.get("summary") or {}
    lines = ["导入循环完成：成功 %d 次，失败 %d 次，用户标错配 %d 次"
             % (summary.get("ok") or 0, summary.get("failed") or 0,
                summary.get("user_mismatch") or 0)]
    if summary.get("mean_seconds") is not None:
        lines.append("用时：平均 %.2f 秒，最长 %.2f 秒，最短 %.2f 秒"
                     % (summary["mean_seconds"], summary["max_seconds"],
                        summary["min_seconds"]))
    if result.get("stopped"):
        lines.append("已停止：%s" % (result.get("stop_reason") or "未知原因"))
    return lines


def _parse_import_loop_args(argv):
    """解析 `import-loop` 的参数（手写解析，其它子命令的写法保持不变）。

    返回 `(side, [代码A, 代码B], {"times", "pause_every", "log"})`；
    用法不对抛 `ValueError`（中文原因，由调用方打印并退出 2）。
    """
    options = {"times": 10, "pause_every": 0, "log": None}
    positional = []
    index = 0
    while index < len(argv):
        item = argv[index]
        if item in ("--times", "--pause-every", "--log"):
            if index + 1 >= len(argv):
                raise ValueError("%s 后面要跟一个值" % item)
            value = argv[index + 1]
            index += 2
            if item == "--times":
                try:
                    times = int(value)
                except (TypeError, ValueError):
                    raise ValueError("--times 必须是整数：%r" % (value,))
                if times < 1:
                    raise ValueError("--times 至少为 1：%r" % (value,))
                options["times"] = times
            elif item == "--pause-every":
                try:
                    pause_every = int(value)
                except (TypeError, ValueError):
                    raise ValueError("--pause-every 必须是整数：%r" % (value,))
                if pause_every < 0:
                    raise ValueError("--pause-every 不能是负数：%r" % (value,))
                options["pause_every"] = pause_every
            else:
                options["log"] = value
            continue
        if item.startswith("--"):
            raise ValueError("不认识的参数：%r" % (item,))
        positional.append(item)
        index += 1
    if len(positional) != 3:
        raise ValueError("用法：import-loop left|right <代码A> <代码B> "
                         "[--times 10] [--pause-every 0] [--log 路径]")
    side = positional[0]
    if side not in ("left", "right"):
        raise ValueError("第一项必须是 left 或 right：%r" % (side,))
    return side, [positional[1], positional[2]], options


def _parse_cultivation_args(argv):
    """解析 `cultivation` 的参数：`<left|right> <超完美|完美|至尊> <代码> [方案号]`。

    返回 `(side, preset, code, scheme)`；用法不对抛 `ValueError`（中文原因，由调用方退出 2）。
    """
    if len(argv) not in (3, 4):
        raise ValueError("用法：cultivation <left|right> <超完美|完美|至尊> <代码> [方案号]")
    side, preset, code = argv[0], argv[1], argv[2]
    if side not in ("left", "right"):
        raise ValueError("第一项必须是 left 或 right：%r" % (side,))
    if preset not in cultivation.CULTIVATION_NAMES:
        raise ValueError("第二项必须是 %s 之一：%r"
                         % ("、".join(cultivation.CULTIVATION_NAMES), preset))
    scheme = cultivation.DEFAULT_SCHEME
    if len(argv) == 4:
        try:
            scheme = int(argv[3])
        except (TypeError, ValueError):
            raise ValueError("方案号必须是整数：%r" % (argv[3],))
        if scheme not in cultivation.SCHEME_NUMBERS:
            raise ValueError("方案号必须是 1–6 的整数：%r" % (argv[3],))
    return side, preset, code, scheme


def _run_cultivation(hwnd, clicker, side, preset, code, scheme):
    """`cultivation` 子命令：单次调用 `apply_cultivation` 并打印报告（真机核对用）。"""
    cultivation_ui = run_batch.CultivationUi(hwnd, clicker, time.sleep, print)
    started = time.time()
    try:
        # 手动核对保持旧严格行为（strict=True）：这里是「读像素核对界面」的用途，
        # 不能像跑批那样把切不到悄悄按「超完美」放过。跑批的兜底见 apply_cultivation。
        report = cultivation.apply_cultivation(cultivation_ui, side, code, preset, scheme,
                                               log=print, strict=True)
    except cultivation.CultivationError as exc:
        print("CultivationError：%s" % exc)
        return 1
    print("养成方案已设置（用时 %.1f 秒）：" % (time.time() - started))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _run_import_loop(hwnd, target, side, codes, options):
    """`import-loop` 子命令：组装真实依赖 → 跑循环 → 打印汇总、写日志。"""
    deps, _cleanup = run_batch._build_deps(hwnd, target, os.path.join(ROOT, "tmp", "manual"),
                                           paste.STRATEGY_WM_CHAR, print, {"dictionary": {}})
    result = import_loop(deps, side, codes, options["times"], options["pause_every"],
                         input_fn=input, clock=time.time, log=print,
                         state_of=lambda: ui_trial.state_label(ui_trial.current_state(hwnd)))
    for line in import_loop_lines(result):
        print(line)
    path = options["log"] or os.path.join(
        ROOT, "tmp", "manual", "import-loop-%s.json" % time.strftime("%Y%m%d-%H%M%S"))
    try:
        write_result(path, result)
    except OSError as exc:
        print("写逐次记录失败（%s）：%s" % (path, exc))
        return 1
    print("逐次记录已写入：%s" % path)
    return 1 if result.get("stopped") else 0


# ---------------------------------------------------------------- 其它子命令
def cmd_skip(hwnd, clicker, sleep=time.sleep, log=print):
    """点一次战斗中右下角「跳过」并打印点击前后界面状态（M2 现场校准坐标用）。

    坐标还是占位时提示先填坐标并返回 2（可选功能，不影响真机跑批的校准检查）。
    """
    if ui_trial.BATTLE_SKIP == ui_trial.PLACEHOLDER:
        log("ui_trial.BATTLE_SKIP 还是占位坐标：先在 ui_trial.BATTLE_SKIP 填坐标"
            "（战斗中右下角「跳过」）再重跑本命令。")
        return 2
    log("点击前界面：%s" % ui_trial.state_label(ui_trial.current_state(hwnd)))
    clicker.click(*ui_trial.BATTLE_SKIP)
    sleep(0.5)
    log("点击后界面：%s" % ui_trial.state_label(ui_trial.current_state(hwnd)))
    return 0


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    cultivation_args = None
    if cmd == "import-loop":
        # 先把参数解析掉：参数有误就不用去找游戏窗口（退出码 2）
        try:
            side, codes, options = _parse_import_loop_args(argv[1:])
        except ValueError as exc:
            print("参数有误：%s" % exc)
            return 2
    if cmd == "cultivation":
        try:
            cultivation_args = _parse_cultivation_args(argv[1:])
        except ValueError as exc:
            print("参数有误：%s" % exc)
            return 2
    hwnd, target, _size = ui.game_window()
    clicker = ui.Clicker(target, top=hwnd)
    print("当前界面：%s" % ui_trial.state_label(ui_trial.current_state(hwnd)))
    if cmd == "state":
        return 0
    if cmd == "skip":
        return cmd_skip(hwnd, clicker)
    if cmd == "import-loop":
        return _run_import_loop(hwnd, target, side, codes, options)
    if cmd == "cultivation":
        return _run_cultivation(hwnd, clicker, *cultivation_args)
    if cmd in ("goto", "import"):
        deps, _cleanup = run_batch._build_deps(hwnd, target, os.path.join(ROOT, "tmp", "manual"),
                                               paste.STRATEGY_WM_CHAR, print, {"dictionary": {}})
        try:
            print("回主界面：%s" % deps.goto_trial_setup())
        except ui_trial.LeftTrial as exc:
            print("LeftTrial：%s" % exc)
            return 1
        if cmd == "import":
            started = time.time()
            ok = deps.paste_import(argv[1], argv[2])
            print("paste_import=%s import_ok=%s 用时 %.1fs"
                  % (ok, deps.import_ok(), time.time() - started))
        return 0
    bonus_ui = run_batch.BonusUi(hwnd, clicker, time.sleep, print, bonus.load_templates())
    if cmd == "calibrate-bonus":
        side = argv[1] if len(argv) >= 2 else "right"
        if side not in bonus.SIDES:
            print("参数有误：side 只能是 left 或 right（实际 %r）" % (side,))
            return 2
        labels_path = os.path.join(HERE, "trial_bonus_labels.json")
        with open(labels_path, "r", encoding="utf-8") as stream:
            raw = json.load(stream)
        templates = bonus.load_templates(labels_path)
        if not bonus_ui.open(side):
            print("打不开%s「加成设置」面板，请先停在精灵试用摆阵主界面。" % side)
            return 1
        try:
            updated = {}
            updated.update(bonus.sample_panel_templates(bonus_ui._getter(), templates=templates))
            for notches in bonus.SCROLL_STEPS:
                bonus_ui.scroll(notches)
                time.sleep(0.6)
                updated.update(bonus.sample_panel_templates(bonus_ui._getter(), templates=templates))
        finally:
            bonus_ui.close()
        raw.update(updated)
        raw["_说明"] = ("精灵试用「特殊加成」面板按钮文字模板（%s 校准，共 %d 项）："
                        "标签文字区 2×2 平均后的灰度，56×10"
                        % (time.strftime("%Y-%m-%d"), len(bonus.BONUS_NAMES)))
        write_result(labels_path, raw)
        print("已采样并写入 %d 项模板到 %s：%s" % (len(updated), labels_path, "、".join(sorted(updated))))
        return 0
    if cmd == "bonus-count":
        print("左阵 %d 条，右阵 %d 条" % (bonus_ui.count("left"), bonus_ui.count("right")))
        return 0
    if cmd == "bonus":
        names = [] if argv[2] == "-" else argv[2].split(",")
        started = time.time()
        try:
            report = bonus.apply_bonus(bonus_ui, argv[1], names, log=print)
        except bonus.BonusError as exc:
            print("BonusError：%s" % exc)
            return 1
        checked = sorted(name for name, value in report["states"].items() if value)
        print("核对方式 %s，前台滚动 %d 次，已勾 %s，用时 %.1fs"
              % (report["verified"], report["foreground_scrolls"], "、".join(checked) or "无",
                 time.time() - started))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
