# -*- coding: utf-8 -*-
"""精灵试用跑批：真机单步核对小工具（M1/M2 手动验证用，不抓包、不开战）。

用法（游戏开在精灵试用摆阵主界面，窗口可以在后台但不能最小化）：

    python tools/trial_auto/manual_check.py state                 # 当前界面
    python tools/trial_auto/manual_check.py goto                  # 逐步退回摆阵主界面
    python tools/trial_auto/manual_check.py import left "AQ…LEGEND"   # 导入一侧代码
    python tools/trial_auto/manual_check.py bonus-count           # 主界面左右阵已勾加成条数
    python tools/trial_auto/manual_check.py bonus left 多职协同,战意强化   # 设加成（- 表示清空）

依赖与 `run_batch.py` 真机跑批完全相同（`_build_deps`、`BonusUi`），只是逐步手动调用。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.arena_rank import ui                                # noqa: E402
from tools.trial_auto import bonus, paste, run_batch, ui_trial  # noqa: E402


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    hwnd, target, _size = ui.game_window()
    clicker = ui.Clicker(target)
    print("当前界面：%s" % ui_trial.state_label(ui_trial.current_state(hwnd)))
    cmd = argv[0]
    if cmd == "state":
        return 0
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
