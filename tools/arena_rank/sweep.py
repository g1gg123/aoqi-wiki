# -*- coding: utf-8 -*-
"""自动扫榜：竞技场各战区前 50 名 / 排位赛前 100 名的守阵（后台点击 + 状态校验）。

原理：My 登录器是 Qt + CEF，向 CEF 子窗口 PostMessage 鼠标消息即可后台点击
（不抢前台、不动真实鼠标）。每次「查看守阵」都会让客户端请求守阵数据，
配合 pktmon 被动抓包即可拿到全部守阵。

坐标是 960×560 视口实测值（见 ui.py），前置状态 = **游戏大厅（主页）**。
每个点击后都用截图指纹校验界面是否切到预期状态，避免「点击被动画吞掉」。

用法（普通权限即可，抓包另需管理员）：
    python tools/arena_rank/sweep.py --mode arena --field legend --zone 1 --top 50 --dry-run
    python tools/arena_rank/sweep.py --mode arena --field classic --zone 2
    python tools/arena_rank/sweep.py --mode paiwei --top 100
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import math
import time
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    from . import ui, win32
except ImportError:  # 直接运行脚本
    import ui  # type: ignore
    import win32  # type: ignore

FIELD_NAMES = {"classic": "经典竞技场", "legend": "传奇竞技场"}

# 2026-10-18 实抓客户端 bug：「更多排名」第 2 页起点「查看守阵」仍打开第 1 页同位置的玩家，
# 所以竞技场每个战区目前只能稳定拿到 1~14 名（详细榜单 1~5 + 更多排名第 1 页 6~14）；
# 第 15 名以后补漏也没有意义，等游戏修复后再跑。
ARENA_CLICKABLE_MAX_RANK = 14


def _click(xy, wait, note, expect=None, timeout=20.0, retry=False):
    step = {"kind": "click", "x": int(xy[0]), "y": int(xy[1]), "wait": float(wait),
            "note": note}
    if expect:
        step["expect"] = expect
        step["timeout"] = float(timeout)
    if retry:
        step["retry"] = True
        # 关闭/离开类按钮重试时不换坐标（换坐标可能点到别的按钮，如「离开」「大师攻略」）
        if note.startswith(("关闭", "离开")):
            step["retry_mode"] = "wait"
    return step


def _page(xy, note, expect, indicator):
    """翻页步骤：点击后校验页码区域是否变化，防止静默翻页失败。"""
    return {"kind": "page", "x": int(xy[0]), "y": int(xy[1]), "wait": 0.6,
            "note": note, "expect": expect, "indicator": indicator}

def plan_arena(field, zone, top=50):
    """生成「从大厅开始，扫一个战区前 top 名守阵，回到大厅」的步骤。"""
    if field not in FIELD_NAMES:
        raise ValueError("field 只能是 classic 或 legend")
    if not 1 <= int(zone) <= 3:
        raise ValueError("zone 只能是 1~3（三个战区之一）")
    top = int(top)
    if not 5 <= top <= 100:
        raise ValueError("top 需要在 5~100 之间（前 5 名之外靠更多排名页）")
    steps = []
    field_name = FIELD_NAMES[field]
    steps.append(_click(ui.LOBBY_WEEKLY_ARENA, 1.8, "大厅：打开「每周竞技」菜单"))
    steps.append(_click(ui.FLYOUT_ARENA, 0.5, "进入「竞技场」", expect="arena", timeout=25))
    tab = ui.ARENA_TAB_LEGEND if field == "legend" else ui.ARENA_TAB_CLASSIC
    steps.append(_click(tab, 5.0, "切到「%s」页签" % field_name))
    steps.append(_click(ui.ARENA_RANK_BUTTON, 0.5, "打开「排行榜」",
                        expect="arena_rank", timeout=20))
    steps.append(_click(ui.ARENA_DETAIL_BUTTONS[int(zone) - 1], 0.5,
                        "打开第 %d 个战区的「详细榜单」" % int(zone),
                        expect="arena_detail", timeout=20, retry=True))
    defenders = [ui.ARENA_TOP1_DEFEND] + ui.ARENA_TOP_DEFEND_CELLS
    first_batch = min(top, 5)
    for index in range(first_batch):
        steps.append(_click(defenders[index], 0.3, "查看第 %d 名守阵" % (index + 1),
                            expect="arena_defend", timeout=5.0, retry=True))
        steps.append(_click(ui.ARENA_DEFEND_CLOSE, 1.0, "关闭第 %d 名守阵弹窗" % (index + 1),
                            expect="arena_detail", timeout=8.0, retry=True))
    remaining = top - 5
    if remaining > 0:
        steps.append(_click(ui.ARENA_MORE_RANK, 0.5, "打开「更多排名」（第 6 名起）",
                            expect="arena_more", timeout=12, retry=True))
        pages = int(math.ceil(remaining / 9.0))
        done = 0
        for page in range(pages):
            cells = min(9, remaining - done)
            for index in range(cells):
                x = ui.ARENA_GRID_XS[index % 3]
                y = ui.ARENA_GRID_YS[index // 3]
                rank = 6 + done
                steps.append(_click((x, y), 0.3,
                                    "查看第 %d 名守阵（第 %d 页）" % (rank, page + 1),
                                    expect="arena_defend", timeout=5.0, retry=True))
                steps.append(_click(ui.ARENA_DEFEND_CLOSE, 1.0,
                                    "关闭第 %d 名守阵弹窗" % rank,
                                    expect="arena_more", timeout=8.0, retry=True))
                done += 1
            if page < pages - 1:
                steps.append(_page(ui.ARENA_PAGE_NEXT,
                                  "排行榜下一页（到第 %d 页）" % (page + 2),
                                  expect="arena_more", indicator=ui.ARENA_PAGE_INDICATOR))
    steps.append(_click(ui.ARENA_DETAIL_CLOSE, 1.2, "关闭「详细榜单」",
                        expect="arena_rank", timeout=10, retry=True))
    steps.append(_click(ui.ARENA_RANK_CLOSE, 1.2, "关闭「排行榜」",
                        expect="arena", timeout=10, retry=True))
    steps.append(_click(ui.ARENA_LEAVE, 1.2, "离开竞技场回大厅",
                        expect="lobby", timeout=30, retry=True))
    return steps


def plan_paiwei(top=100):
    """生成「从大厅开始，扫排位赛传说榜前 top 名守阵，回到大厅」的步骤。"""
    top = int(top)
    if not 1 <= top <= 2000:
        raise ValueError("top 需要在 1~2000 之间")
    steps = []
    steps.append(_click(ui.LOBBY_WEEKLY_ARENA, 1.8, "大厅：打开「每周竞技」菜单"))
    steps.append(_click(ui.FLYOUT_PAIWEI, 0.5, "进入「排位赛」",
                        expect="paiwei_main", timeout=25))
    steps.append(_click(ui.PAIWEI_OPEN_RANK, 0.5, "打开「查看排行榜」",
                        expect="paiwei_rank", timeout=20, retry=True))
    rows_per_page = 4
    pages = int(math.ceil(top / float(rows_per_page)))
    done = 0
    for page in range(pages):
        rows = min(rows_per_page, top - done)
        for index in range(rows):
            rank = done + 1
            steps.append(_click(ui.PAIWEI_DEFEND_BUTTONS[index], 0.3,
                                "查看第 %d 名守阵（第 %d 页）" % (rank, page + 1),
                                expect="paiwei_defend", timeout=5.0, retry=True))
            steps.append(_click(ui.PAIWEI_DEFEND_CLOSE, 1.0,
                                "关闭第 %d 名守阵弹窗" % rank,
                                expect="paiwei_rank", timeout=8.0, retry=True))
            done += 1
        if page < pages - 1:
            steps.append(_page(ui.PAIWEI_PAGE_NEXT,
                              "排行榜下一页（到第 %d 页）" % (page + 2),
                              expect="paiwei_rank", indicator=ui.PAIWEI_PAGE_INDICATOR))
    steps.append(_click(ui.PAIWEI_RANK_CLOSE, 1.0, "关闭「传说榜」",
                        expect="paiwei_main", timeout=10, retry=True))
    steps.append(_click(ui.PAIWEI_MAIN_CLOSE, 1.0, "关闭排位赛面板回大厅",
                        expect="lobby", timeout=25, retry=True))
    return steps


def _arena_nav(field, zone):
    """竞技场：从大厅导航到某战区「详细榜单」的步骤。"""
    field_name = FIELD_NAMES[field]
    tab = ui.ARENA_TAB_LEGEND if field == "legend" else ui.ARENA_TAB_CLASSIC
    return [
        _click(ui.LOBBY_WEEKLY_ARENA, 1.8, "大厅：打开「每周竞技」菜单"),
        _click(ui.FLYOUT_ARENA, 0.5, "进入「竞技场」", expect="arena", timeout=25),
        _click(tab, 5.0, "切到「%s」页签" % field_name),
        _click(ui.ARENA_RANK_BUTTON, 0.5, "打开「排行榜」",
               expect="arena_rank", timeout=20),
        _click(ui.ARENA_DETAIL_BUTTONS[int(zone) - 1], 0.5,
               "打开第 %d 个战区的「详细榜单」" % int(zone),
               expect="arena_detail", timeout=20, retry=True),
    ]


def _arena_tail():
    return [
        _click(ui.ARENA_DETAIL_CLOSE, 1.2, "关闭「详细榜单」",
               expect="arena_rank", timeout=10, retry=True),
        _click(ui.ARENA_RANK_CLOSE, 1.2, "关闭「排行榜」",
               expect="arena", timeout=10, retry=True),
        _click(ui.ARENA_LEAVE, 1.2, "离开竞技场回大厅",
               expect="lobby", timeout=30, retry=True),
    ]


def plan_arena_ranks(field, zone, ranks):
    """只扫指定名次（补漏用）：从大厅开始，点这些名次的守阵，再回大厅。"""
    ranks = sorted(set(int(rank) for rank in ranks))
    if not ranks:
        raise ValueError("ranks 不能为空")
    if any(rank < 1 or rank > 100 for rank in ranks):
        raise ValueError("竞技场名次需要在 1~100 之间")
    steps = _arena_nav(field, zone)
    defenders = [ui.ARENA_TOP1_DEFEND] + ui.ARENA_TOP_DEFEND_CELLS
    current_page = 0        # 0 = 详细榜单第 1 页（1~5 名），k>=1 = 更多排名第 k 页
    more_opened = False
    for rank in ranks:
        target_page = 0 if rank <= 5 else 1 + (rank - 6) // 9
        if target_page > 0 and not more_opened:
            steps.append(_click(ui.ARENA_MORE_RANK, 0.5, "打开「更多排名」（第 6 名起）",
                                expect="arena_more", timeout=12))
            more_opened = True
            current_page = 1
        while current_page < target_page:
            steps.append(_page(ui.ARENA_PAGE_NEXT,
                               "排行榜下一页（到第 %d 页）" % (current_page + 2),
                               expect="arena_more", indicator=ui.ARENA_PAGE_INDICATOR))
            current_page += 1
        if rank <= 5:
            point = defenders[rank - 1]
            close_expect = "arena_detail"
        else:
            index = (rank - 6) % 9
            point = (ui.ARENA_GRID_XS[index % 3], ui.ARENA_GRID_YS[index // 3])
            close_expect = "arena_more"
        steps.append(_click(point, 0.3, "查看第 %d 名守阵" % rank,
                            expect="arena_defend", timeout=6.0, retry=True))
        steps.append(_click(ui.ARENA_DEFEND_CLOSE, 1.0, "关闭第 %d 名守阵弹窗" % rank,
                            expect=close_expect, timeout=8.0, retry=True))
    steps.extend(_arena_tail())
    return steps


def plan_paiwei_ranks(ranks):
    """排位赛：只扫指定名次（补漏用）。"""
    ranks = sorted(set(int(rank) for rank in ranks))
    if not ranks:
        raise ValueError("ranks 不能为空")
    if any(rank < 1 or rank > 2000 for rank in ranks):
        raise ValueError("排位赛名次需要在 1~2000 之间")
    steps = [
        _click(ui.LOBBY_WEEKLY_ARENA, 1.8, "大厅：打开「每周竞技」菜单"),
        _click(ui.FLYOUT_PAIWEI, 0.5, "进入「排位赛」",
               expect="paiwei_main", timeout=25),
        _click(ui.PAIWEI_OPEN_RANK, 0.5, "打开「查看排行榜」",
               expect="paiwei_rank", timeout=20),
    ]
    current_page = 0
    for rank in ranks:
        target_page = (rank - 1) // 4
        while current_page < target_page:
            steps.append(_page(ui.PAIWEI_PAGE_NEXT,
                               "排行榜下一页（到第 %d 页）" % (current_page + 2),
                               expect="paiwei_rank", indicator=ui.PAIWEI_PAGE_INDICATOR))
            current_page += 1
        row = (rank - 1) % 4
        steps.append(_click(ui.PAIWEI_DEFEND_BUTTONS[row], 0.3,
                            "查看第 %d 名守阵（第 %d 页）" % (rank, current_page + 1),
                            expect="paiwei_defend", timeout=6.0, retry=True))
        steps.append(_click(ui.PAIWEI_DEFEND_CLOSE, 1.0, "关闭第 %d 名守阵弹窗" % rank,
                            expect="paiwei_rank", timeout=8.0, retry=True))
    steps.append(_click(ui.PAIWEI_RANK_CLOSE, 1.0, "关闭「传说榜」",
                        expect="paiwei_main", timeout=10, retry=True))
    steps.append(_click(ui.PAIWEI_MAIN_CLOSE, 1.0, "关闭排位赛面板回大厅",
                        expect="lobby", timeout=25, retry=True))
    return steps


def count_clicks(plan):
    return sum(1 for step in plan if step["kind"] in ("click", "page"))


def estimate_seconds(plan):
    return sum(step["wait"] for step in plan) + 0.9 * len(plan)


# 「更多排名」页打开的守阵面板比详细榜单页宽，右上角 X 更靠右下；按候选点依次试
_ARENA_DEFEND_CLOSE_FALLBACKS = [(817, 69), (812, 70), (764, 60)]

# 按钮类重试：在按钮内换几个偏移点，避开玩家的称号/名片横幅（实测会盖住按钮中部）。
# 可用规律：按钮右上角通常露在横幅外；先试中心，再试右上/上/右/左。
# 除「右上角」外，还要覆盖「按钮被联盟/称号横幅挤到下方」的情况（第 2 页起常见）
_RETRY_OFFSETS = [(0, 0), (55, 0), (60, -12), (35, 0), (45, -12), (0, -12),
                  (-30, 0), (0, 10), (-20, 45), (0, 45), (0, 75), (-20, 75),
                  (40, 45), (40, 75), (-55, 0), (0, -40)]


def _dismiss_unexpected(hwnd, clicker, log):
    """扫榜途中可能误点玩家名片弹出「查看他人信息」面板：发现就关掉。返回是否有恢复动作。"""
    recovered = False
    for _ in range(3):
        if not ui.match_state(hwnd, "player_info"):
            break
        log("    检测到「查看他人信息」面板，自动关闭……")
        clicker.click(ui.PLAYER_INFO_CLOSE[0], ui.PLAYER_INFO_CLOSE[1])
        ui.sleep(1.2, log)
        recovered = True
    return recovered

def _reactivate_clicker(hwnd, clicker):
    """后台点击重试前刷新渲染子窗口句柄并补发后台激活（适配 Air奥奇 Ruffle/WebView2 切窗）。"""
    if getattr(clicker, "foreground", False):
        return
    refresh = getattr(clicker, "refresh", None)
    if callable(refresh):
        try:
            refresh()
        except Exception:  # noqa: BLE001
            pass
    if isinstance(hwnd, int) and not isinstance(hwnd, bool) and hasattr(clicker, "target"):
        try:
            refreshed = ui.find_cef_target(hwnd)
            if refreshed:
                clicker.target = refreshed
        except Exception:  # noqa: BLE001
            pass
    target = getattr(clicker, "target", None)
    if target:
        try:
            ui.background_activate(target)
        except Exception:  # noqa: BLE001
            pass


def _foreground_click_once(hwnd, x, y, log=None):
    """后台点击连续无效时的短暂切前台点击兜底，点完尽量还原原前台窗口。"""
    if not (isinstance(hwnd, int) and not isinstance(hwnd, bool)):
        return False
    try:
        if win32.is_minimized(hwnd):
            return False
    except Exception:  # noqa: BLE001
        return False
    previous = 0
    u32 = None
    try:
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.GetForegroundWindow.restype = wt.HWND
        u32.SetForegroundWindow.argtypes = [wt.HWND]
        u32.SetForegroundWindow.restype = wt.BOOL
        previous = u32.GetForegroundWindow()
    except Exception:  # noqa: BLE001
        u32 = None
    try:
        if not win32.force_foreground(hwnd):
            return False
        cx, cy = ui.game_to_client(hwnd, x, y)
        if log:
            log("    后台点击未生效，短暂切前台点击（%d,%d）……" % (x, y))
        win32.click_client(hwnd, cx, cy)
        return True
    except Exception:  # noqa: BLE001
        return False
    finally:
        if u32 and previous and previous != hwnd:
            try:
                u32.SetForegroundWindow(previous)
            except Exception:  # noqa: BLE001
                pass


def _do_click_step(clicker, hwnd, step, log):
    """执行一次点击并按预期界面状态校验。

    - retry_mode="offsets"（默认，用于列表里的按钮）：失败时在按钮内换偏移点重点；
    - retry_mode="wait"（用于关闭类按钮）：失败时先多等一会儿再查（面板动画慢），
      仍不对才在原位置重点，绝不换坐标——避免误点到别的按钮。
    """
    expect = step.get("expect")
    retry = bool(step.get("retry"))
    retry_mode = step.get("retry_mode", "offsets")
    # 关闭类按钮（retry_mode="wait"）失败后多等再试；10 次会把一次失败拖成 40 秒以上，
    # 减到 5 次（仍覆盖动画慢的情况），整体失败时更快给出告警。
    attempts = (5 if retry_mode == "wait" else 10) if (expect and retry) else 1
    last_elapsed = 0.0
    for attempt in range(attempts):
        if attempt == 0:
            offset_x, offset_y = (0, 0)
        elif retry_mode == "wait":
            log("    未检测到「%s」，先等待面板动画……" % expect)
            ui.sleep(1.8, log)
            ok, last_elapsed = ui.wait_for_state(hwnd, expect, timeout=2.5, log=None)
            if ok:
                log("    界面已就绪（%s，延迟确认）" % expect)
                return True, last_elapsed
            offset_x, offset_y = (0, 0)
            log("    仍在原位置重点一次（%d,%d）" % (step["x"], step["y"]))
        else:
            offset_x, offset_y = _RETRY_OFFSETS[min(attempt, len(_RETRY_OFFSETS) - 1)]
            log("    未检测到「%s」，换点重试（%d,%d）第 %d 次"
                % (expect, step["x"] + offset_x, step["y"] + offset_y, attempt))
        if not ui.wait_until_restored(hwnd, 600.0, log):
            return False, last_elapsed
        if attempt >= 1 and not getattr(clicker, "foreground", False):
            _reactivate_clicker(hwnd, clicker)
        tx, ty = step["x"] + offset_x, step["y"] + offset_y
        used_fg = False
        if (attempts > 1 and attempt == attempts - 1
                and not getattr(clicker, "foreground", False)):
            used_fg = _foreground_click_once(hwnd, tx, ty, log=log)
        if not used_fg:
            clicker.click(tx, ty)
        if not expect:
            return True, 0.0
        timeout = step.get("timeout", 20.0) if attempt == 0 else min(2.5, step.get("timeout", 20.0))
        ok, last_elapsed = ui.wait_for_state(hwnd, expect, timeout=timeout, log=log)
        if ok:
            return True, last_elapsed
        if attempt < attempts - 1:
            ui.sleep(0.7, log)
    # 最后一招①：如果是误点玩家名片弹出的信息面板，关掉它再原位点一次
    if _dismiss_unexpected(hwnd, clicker, log):
        if ui.wait_until_restored(hwnd, 600.0, log):
            clicker.click(step["x"], step["y"])
            ok, last_elapsed = ui.wait_for_state(hwnd, expect,
                                                 timeout=step.get("timeout", 20.0), log=None)
            if ok:
                return True, last_elapsed
    # 最后一招②：守阵面板在「更多排名」页更宽，右上角 X 位置和详细榜单页不同，
    # 按固定候选点逐个试，直到回到预期的列表页。
    if expect in ("arena_detail", "arena_more", "paiwei_rank") and "关闭" in (step.get("note") or ""):
        for point in _ARENA_DEFEND_CLOSE_FALLBACKS:
            if not ui.wait_until_restored(hwnd, 600.0, log):
                return False, last_elapsed
            clicker.click(point[0], point[1])
            ok, last_elapsed = ui.wait_for_state(hwnd, expect, timeout=3.0, log=None)
            if ok:
                log("    改用备用关闭位置 %s 成功" % (point,))
                return True, last_elapsed
    path = ui.save_current(hwnd, "timeout-" + expect)
    log("    警告：点击后未检测到「%s」（已等 %.1fs），截图：%s" % (expect, last_elapsed, path))
    return False, last_elapsed


_PAGE_RETRY_OFFSETS = [(0, 0), (10, 0), (-10, 0)]


def _turn_page(clicker, hwnd, step, log):
    """翻页并校验页码区域确实变了；返回是否成功。"""
    expect = step.get("expect", "arena_more")
    region = step["indicator"]
    signature = ui.page_signature(hwnd, region)
    last_attempt = len(_PAGE_RETRY_OFFSETS) - 1
    for attempt, (offset_x, offset_y) in enumerate(_PAGE_RETRY_OFFSETS):
        if attempt > 0:
            log("    页码区域没有变化，换点重试翻页（%d,%d）" % (step["x"] + offset_x,
                                                                step["y"] + offset_y))
            if not getattr(clicker, "foreground", False):
                _reactivate_clicker(hwnd, clicker)
        if not ui.wait_until_restored(hwnd, 600.0, log):
            return False
        tx, ty = step["x"] + offset_x, step["y"] + offset_y
        used_fg = False
        if attempt == last_attempt and not getattr(clicker, "foreground", False):
            used_fg = _foreground_click_once(hwnd, tx, ty, log=log)
        if not used_fg:
            clicker.click(tx, ty)
        ui.sleep(0.9, log)
        ui.wait_for_state(hwnd, expect, timeout=4.0)
        new_signature = ui.page_signature(hwnd, region)
        if new_signature != signature:
            return True
        signature = new_signature
    path = ui.save_current(hwnd, "timeout-page")
    log("    警告：翻页后页码区域没有变化，截图：%s" % path)
    return False


# 常见弹窗/活动页的关闭按钮位置（内容坐标）；启动任务前用来「清场回到大厅」
POPUP_CLOSE_CANDIDATES = ((881, 40), (940, 40), (888, 23), (916, 39))

# 已知界面各自的「关闭/返回」按钮：清场时按当前界面点对应按钮，避免乱点
STATE_CLOSE_BUTTONS = (
    ("player_info", (930, 25)),
    ("arena_defend", (764, 60)),
    ("paiwei_defend", (901, 47)),
    ("arena_detail", (872, 30)),
    ("arena_more", (872, 30)),
    ("arena_rank", (915, 39)),
    ("paiwei_rank", (940, 40)),
    ("paiwei_main", (940, 32)),
    ("arena", (912, 42)),
)


# 登录/进服流程的按钮位置（内容坐标，实测）：START → 奥奇账号登录 → 快速开始游戏 → 进入奥奇传说
LOGIN_START = (472, 469)
LOGIN_ACCOUNT = (517, 496)
LOGIN_ENTER_SERVER = (482, 517)
LOGIN_ENTER_GAME = (440, 318)


def _make_clicker(target, top=None, foreground=False):
    if top is not None:
        try:
            if foreground:
                return ui.Clicker(target, top=top, foreground=True)
            return ui.Clicker(target, top=top)
        except TypeError:
            pass
    if foreground:
        return ui.Clicker(target, foreground=True)
    return ui.Clicker(target)


def recover_login(title=None, log=print, timeout=120.0, foreground=False):
    """被踢下线/停在登录页时，用登录器记住的账号自动重新登录进大厅；返回是否成功。"""
    hwnd, target, size = ui.game_window(title)
    ui.require_viewport(size)
    clicker = _make_clicker(target, top=hwnd, foreground=foreground)
    if ui.match_state(hwnd, "lobby"):
        return True
    log("检测到不在大厅，尝试自动重新登录……")
    start = time.time()
    for point, wait, note in ((LOGIN_START, 4.0, "点 START"),
                              (LOGIN_ACCOUNT, 8.0, "点「奥奇账号登录」"),
                              (LOGIN_ENTER_SERVER, 8.0, "点「快速开始游戏」")):
        if time.time() - start > timeout:
            break
        log("  " + note)
        clicker.click(point[0], point[1])
        ui.sleep(wait, log)
        if ui.match_state(hwnd, "lobby"):
            log("  已进入大厅")
            return True
    for _attempt in range(6):
        if time.time() - start > timeout:
            break
        if ui.match_state(hwnd, "lobby"):
            return True
        clicker.click(LOGIN_ENTER_GAME[0], LOGIN_ENTER_GAME[1])
        ui.sleep(3.0, log)
        if ui.match_state(hwnd, "lobby"):
            log("  已进入大厅")
            return True
    if ensure_lobby(title, log=log, timeout=30.0, foreground=foreground):
        return True
    log("自动重新登录失败（可能需要手动登录）")
    ui.save_current(hwnd, "login-failed")
    return False


def ensure_lobby(title=None, log=print, timeout=60.0, foreground=False):
    """清掉弹窗/活动页/各种子面板，直到回到大厅；返回是否成功。"""
    hwnd, target, size = ui.game_window(title)
    ui.require_viewport(size)
    clicker = _make_clicker(target, top=hwnd, foreground=foreground)
    start = time.time()
    closed = 0
    while time.time() - start < timeout:
        if ui.match_state(hwnd, "lobby"):
            if closed:
                log("已回到大厅（关闭 %d 个界面/弹窗）" % closed)
            return True
        acted = False
        for state, point in STATE_CLOSE_BUTTONS:
            try:
                if ui.match_state(hwnd, state):
                    clicker.click(point[0], point[1])
                    closed += 1
                    acted = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not acted:
            # 未知活动页/公告：试常见的右上角关闭位置
            point = POPUP_CLOSE_CANDIDATES[closed % len(POPUP_CLOSE_CANDIDATES)]
            clicker.click(point[0], point[1])
            closed += 1
        if ui.sleep(1.0, log) is False:
            return False
    log("清场超时：仍不在大厅")
    return False


def recover_after_abort(title=None, log=print, timeout=20.0, foreground=False):
    """中止/连续失败后尽力退回大厅；失败只记日志、不抛异常。

    彩排/试点被 ESC 或用户中断时，脚本可能停在某个子页面（甚至因点击链跑偏误进精英关卡）。
    这里按「当前界面 → 对应关闭按钮 → 未知页试右上角」尽量清场回大厅，避免把游戏留在奇怪页面。
    """
    try:
        hwnd, _target, _size = ui.game_window(title)
        if ui.match_state(hwnd, "lobby"):
            return True
        log("当前不在大厅，尝试自动退回大厅……")
        if ensure_lobby(title, log=log, timeout=timeout, foreground=foreground):
            return True
        log("未能自动回到大厅：请手动切回大厅（主页）后再继续。")
        try:
            ui.save_current(hwnd, "abort-not-lobby")
        except Exception:  # noqa: BLE001  截图失败不影响收尾
            pass
        return False
    except Exception as exc:  # noqa: BLE001  回大厅失败不能影响主流程收尾
        log("自动退回大厅失败：%s" % exc)
        return False


def _save_state_shots(hwnd, state, directory, frames=2, interval=0.25, log=print):
    """把当前界面拍几帧存档（给「界面改版后批量重建指纹」用）；失败只记日志。"""
    saved = []
    for index in range(max(int(frames), 1)):
        if index and not ui.sleep(interval, log=None):
            break
        name = state if index == 0 else "%s-%d" % (state, index)
        try:
            path = ui.save_current(hwnd, name, directory=directory)
        except Exception as exc:  # noqa: BLE001 存档失败不影响点击流程
            log("    界面截图失败（忽略）：%s" % exc)
            return saved
        if path:
            saved.append(path)
    if saved:
        log("    已存档界面截图（%s）：%s" % (state, os.path.dirname(saved[0])))
    return saved


def run_plan(plan, log=print, dry_run=False, checkpoint_dir=None, checkpoint_every=0,
             title=None, on_step=None, max_consecutive_failures=3, recover_on_abort=True,
             assume_lobby=False, shot_dir=None, shot_frames=2, shot_interval=0.25,
             verify=True, verify_wait=1.8, foreground=False):
    """执行步骤；返回 (实际点击次数, 失败状态校验次数)。dry_run 只打印不点击。

    `max_consecutive_failures`：连续这么多步状态校验失败就中止（默认 3），避免点击链跑偏后
    继续乱点、把游戏带到别的页面；中止时会尽力清场回大厅。`recover_on_abort=False` 可关闭。

    `assume_lobby`：大厅指纹判不出来时仍继续跑（只告警）。确认游戏就在大厅、只是指纹过期
    （换活动图）时用；后面每一步点击仍会做状态校验，点错会立刻中止并清场。

    `shot_dir`：每一步点击后，若该界面还没存过档，就在这里拍 `shot_frames` 帧
    `状态名.bmp` / `状态名-1.bmp`，给「界面改版后批量重建指纹」用（这些图只有管理员
    权限才拍得出来，所以是运行任务时顺手存）。

    `verify=False`（巡游拍照模式）：**不做界面状态校验**，按固定 `verify_wait` 秒节奏点击、
    每步直接拍图。用来在指纹大面积失效时一次性把所有界面拍下来重建，代价是点击链跑偏时
    看不出来（最后会尽力清场回大厅）。
    """
    clicks = count_clicks(plan)
    log("共 %d 步，其中点击 %d 次，预计 %.1f 分钟"
        % (len(plan), clicks, estimate_seconds(plan) / 60.0))
    if dry_run:
        for index, step in enumerate(plan, 1):
            expect = step.get("expect")
            suffix = "（等待界面：%s）" % expect if expect else ""
            action = "翻页" if step["kind"] == "page" else "点击"
            log("  [%d/%d] %s (%d,%d) %s%s"
                % (index, len(plan), action, step["x"], step["y"], step["note"], suffix))
        return 0, 0

    def abort(message):
        log(message)
        if recover_on_abort:
            if foreground:
                recover_after_abort(title, log=log, foreground=True)
            else:
                recover_after_abort(title, log=log)
        return executed, failures

    hwnd, target, size = ui.game_window(title)
    if not ui.wait_until_restored(hwnd, 600.0, log):
        log("窗口一直处于最小化状态，终止。")
        return 0, 1
    size = ui.viewport_size(hwnd)
    ui.require_viewport(size)
    clicker = _make_clicker(target, top=hwnd, foreground=foreground)
    mode_note = "前台真鼠点击" if foreground else "后台点击，不抢前台"
    log("窗口：%s（hwnd=%s，目标=%s，视口 %dx%d）——%s"
        % (win32.window_title(hwnd), hwnd, target, size[0], size[1], mode_note))
    if not ui.require_state(hwnd, "lobby", timeout=3.0, log=log,
                            assume=assume_lobby, save_tag="not-lobby"):
        return 0, 1
    if checkpoint_dir:
        os.makedirs(checkpoint_dir, exist_ok=True)
    if shot_dir:
        os.makedirs(shot_dir, exist_ok=True)
    captured_states = set()
    executed = 0
    failures = 0
    consecutive_failures = 0
    for index, step in enumerate(plan, 1):
        if ui.escape_pressed():
            return abort("检测到 ESC，已中止（完成 %d 步）。" % (index - 1))
        if not ui.wait_until_restored(hwnd, 600.0, log):
            return abort("窗口最小化/等待恢复超时，已中止（完成 %d 步）。" % (index - 1))
        if verify:
            _dismiss_unexpected(hwnd, clicker, log)
        if verify and step["kind"] == "page":
            log("  [%d/%d] %s（翻页 %d,%d）" % (index, len(plan), step["note"],
                                             step["x"], step["y"]))
            ok = _turn_page(clicker, hwnd, step, log)
        elif verify:
            log("  [%d/%d] %s（%d,%d）" % (index, len(plan), step["note"], step["x"], step["y"]))
            ok, _elapsed = _do_click_step(clicker, hwnd, step, log)
        else:
            action = "翻页" if step["kind"] == "page" else "点击"
            log("  [%d/%d] %s（%s %d,%d，巡游模式：不校验界面）"
                % (index, len(plan), step["note"], action, step["x"], step["y"]))
            clicker.click(step["x"], step["y"])
            if not ui.sleep(verify_wait, log):
                return abort("检测到 ESC，已中止（完成 %d 步）。" % index)
            ok = True
        executed += 1
        if shot_dir:
            expect = step.get("expect")
            # 校验失败的步骤也可能拍到目标界面，但可能还停在上一个页面：单独命名，不冒充好样本；
            # 没有预期界面的步骤（打开菜单之类）用 step-NN，避免被当成状态名写进指纹文件
            if not expect:
                key = "step-%02d" % index
            else:
                key = expect if ok else "unknown-%02d-%s" % (index, expect)
            if key not in captured_states:
                captured_states.add(key)
                _save_state_shots(hwnd, key, shot_dir, shot_frames, shot_interval, log)
        if not ok:
            failures += 1
            consecutive_failures += 1
        else:
            consecutive_failures = 0
        if on_step is not None:
            try:
                on_step(index, step, ok)
            except Exception as exc:  # 采集侧回调异常不影响点击流程
                log("    步骤回调异常（忽略）：%s" % exc)
        if consecutive_failures >= max_consecutive_failures:
            try:
                ui.save_current(hwnd, "consecutive-failures")
            except Exception:  # noqa: BLE001
                pass
            return abort("连续 %d 步状态校验失败，已中止（完成 %d 步，失败 %d 步）——"
                         "可能是界面坐标/状态指纹与当前版本不符，或游戏不在预期页面。"
                         % (consecutive_failures, executed, failures))
        if not ui.sleep(step["wait"], log):
            return abort("检测到 ESC，已中止（完成 %d 步）。" % executed)
        if checkpoint_every and checkpoint_dir and index % checkpoint_every == 0:
            path = os.path.join(checkpoint_dir, "step-%04d.bmp" % index)
            try:
                ui.capture_printwindow(hwnd, path)
                log("    检查点截图 %s" % path)
            except Exception as exc:  # 截图失败不影响流程
                log("    检查点截图失败：%s" % exc)
    log("完成 %d 次点击（状态校验失败 %d 次）。" % (executed, failures))
    return executed, failures


def main(argv=None):
    parser = argparse.ArgumentParser(description="后台自动扫榜（竞技场前50 / 排位赛前100）")
    parser.add_argument("--mode", choices=["arena", "paiwei"], required=True)
    parser.add_argument("--field", choices=["classic", "legend"], default=None,
                        help="竞技场：经典(classic)/传奇(legend)")
    parser.add_argument("--zone", type=int, default=None, help="竞技场战区序号 1~3")
    parser.add_argument("--top", type=int, default=None, help="扫前多少名（默认竞技场50、排位100）")
    parser.add_argument("--dry-run", action="store_true", help="只打印步骤不点击")
    parser.add_argument("--checkpoint-dir", default=None, help="每隔若干步截图存档")
    parser.add_argument("--checkpoint-every", type=int, default=0)
    parser.add_argument("--title", default=None, help="窗口标题子串")
    parser.add_argument("--assume-lobby", action="store_true",
                        help="大厅指纹判不出来时仍继续（只告警；确认游戏就在大厅、只是换了活动图时用）")
    parser.add_argument("--shot-dir", default=None,
                        help="把每个界面截几帧存到这里（界面改版后批量重建指纹用）")
    parser.add_argument("--no-verify", action="store_true",
                        help="巡游拍照模式：不校验界面、按固定节奏点击（配合 --shot-dir 用）")
    parser.add_argument("--foreground", action="store_true",
                        help="改用前台真鼠点击（Ruffle/部分窗口后台 PostMessage 无响应时启用）")
    args = parser.parse_args(argv)
    if args.mode == "arena":
        if not args.field or not args.zone:
            parser.error("arena 模式需要 --field 与 --zone")
        plan = plan_arena(args.field, args.zone, args.top or 50)
    else:
        plan = plan_paiwei(args.top or 100)
    run_plan(plan, dry_run=args.dry_run,
             checkpoint_dir=args.checkpoint_dir,
             checkpoint_every=args.checkpoint_every,
             title=args.title, assume_lobby=args.assume_lobby,
             shot_dir=args.shot_dir, verify=not args.no_verify,
             foreground=args.foreground)
    return 0


if __name__ == "__main__":
    sys.exit(main())
