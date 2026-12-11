# -*- coding: utf-8 -*-
"""精灵试用自动跑批：命令行入口（v1）。

用法（**管理员** PowerShell，pktmon 抓包需要管理员权限）：

    python tools/trial_auto/run_batch.py --batch tmp/trial-batch.json \\
        --out output/精灵试用/auto/<批次名> [--keep-raw] [--countdown 3] \\
        [--strategy auto] [--cache <缓存目录>] [--dry-run] \\
        [--capture-stop {window,battle_end}] [--capture-seconds 秒] \\
        [--skip-battle] [--debug-skip-import {left,right} ...] [--allow-left-skins] \\
        [--allow-lone-summoners] [--cultivation-strict]

- 批次文件格式见 `tools/trial_auto/batch.py` 与规格 4.1 节（含白板声明、手动设定、
  特殊加成与养成方案声明）；每场导入代码后、设特殊加成之前，按实验的 `cultivation`
  把该侧精灵的养成切成「方案 `cultivation_scheme`」+ 指定养成页签并逐格读像素核对；
- **填代码策略自动选择**（2026-11-29 主人实跑卡死修复）：`--strategy auto`（默认）按窗口
  识别——Air奥奇传说 / Ruffle（顶层标题含「air奥奇」「airaoqi」，或子窗口标题 `Ruffle`、
  类名 `aoqi.rusthost`）用 `foreground_ctrl_v`（一次性 Ctrl+V，只触发 1 次输入事件，避免
  逐字 WM_CHAR 连续上百次 `Event.CHANGE` 把客户端主线程堵死）；My奥奇传说Pro（CEF）用
  `wm_char`（后台逐字，15ms/字）。显式指定三档中任意一档时以命令行为准；
- **养成切不到时的兜底**（主人 2026-11-13 指示，默认开）：面板打不开、方案页签没变蓝、
  养成页签状态不对这三类界面态判定不再判本场失败、也不再停批——记一条中文警告（哪侧、
  哪格、哪一步、读到的像素判定）后按「超完美」继续跑下一格/下一场；兜底时**一律先无条件关一次
  面板**（模态面板会吃掉后续格子的点击，读不出状态也可能是面板真的开着），关不掉按硬失败。
  留痕进 `manifest.cultivation_fallbacks`（每处一条）与日志（同一场同一侧只记一条汇总）。
  要退回 2026-11-13 之前的严格行为（真正切不到就按原有中文原因判失败、停批）用
  `--cultivation-strict` 或批次字段 `"cultivation_strict": true`；其它失败路径（代码非法、
  白板超标、资源预检失败、进不了布阵页、关不掉面板/布阵页）的退出码与行为完全不变；
- 真实依赖在这里组装：`arena_rank.ui` 的后台点击/状态等待、`arena_rank.capture`
  的多端口抓包、`paste.import_code`、`trial_report.read_report`;
- 停抓包两种方式（2026-10-26 M2）：`--capture-stop window`（默认，进入战斗后
  `--capture-seconds` 秒停）或 `battle_end`（等「战斗结束」框再停）；
- `--skip-battle` 进入战斗后点右下角「跳过」（坐标 `ui_trial.BATTLE_SKIP` 没校准时拒绝启动）；
- `--debug-skip-import` 故意跳过某一侧的导入制造错配（只用于验证错配停批，不能当实验数据）；
- **左阵皮肤检查**（2026-10-26 M1 实测：左阵用未拥有的皮肤会被游戏静默拒绝、不弹任何提示）：
  加载官方资源后、确认设定前检查每条实验 `left_code` 的 `r`（含 `a` 里的关联精灵），
  发现皮肤逐条打印并退出码 2；`--allow-left-skins` 时只告警继续。`--dry-run` 不做这项检查；
- 启动时加载官方图鉴（战报核对需要 raceId→本体映射）：加载失败**拒绝启动**，
  不退回「不核对」；加载后先打印白板设定/手动设定，确认游戏里的实际状态后按回车开始；
- 跑批期间阻止系统睡眠，每场开始前检测锁屏（锁定即停批）；
- 坐标与状态探针还没校准（`ui_trial.py` 里全是占位值）时拒绝真机跑批（退出码 4），
  真机校准由后续里程碑在用户本机完成；
- `--dry-run` 解析批次 + 预检阵型代码 + **离线**资源级预检（英雄技 / 召唤师契约 /
  图鉴存在性 / 同本体重复，只读 cache/、不联网），不驱动游戏、不需要管理员。资源不可用时
  退回「只做代码预检」并明确打印
  「资源不可用，英雄技/契约未查」；代码问题退出码 1、英雄技/契约问题 2（与真跑一致）；左阵
  皮肤检查仍只在真跑做（规格 2.1），`--dry-run` 不查；
- `--dry-run-resources`：只做同一套预检，但**要求资源可用**，读不到离线缓存就退出码 3
  （用来确认「预检真的查了英雄技/契约」，不让资源缺失被静默吞掉）。

退出码：0 全部成功且未停批；1 有失败、停批或中止；2 批次文件/参数有误；
3 环境问题（非管理员、找不到窗口、视口不符、官方资源不可用等）；4 坐标/探针未校准。
"""
import argparse
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client.formation_code import base_race_of, game_parse     # noqa: E402
from aoqi_client.resources import Downloader, fetch_all, offline_fetch  # noqa: E402
from aoqi_sim import sources as sim_sources                   # noqa: E402
from tools.arena_rank import capture, ui, win32               # noqa: E402
from tools.trial_auto import auto_select as trial_auto_select  # noqa: E402
from tools.trial_auto import batch as trial_batch             # noqa: E402
from tools.trial_auto import bonus as trial_bonus             # noqa: E402
from tools.trial_auto import cultivation as trial_cultivation  # noqa: E402
from tools.trial_auto import manual_select as trial_manual_select  # noqa: E402
from tools.trial_auto import pet_avatar as trial_pet_avatar   # noqa: E402
from tools.trial_auto import paste, precheck, runner, system, ui_trial  # noqa: E402

SCREEN_LAG = 2.3   # M0 实测 PrintWindow 截图约滞后 2 秒：点击/滚动后至少等这么久再读像素

# 2026-11-29 实测：`foreground_ctrl_v` 在 Air奥奇（Ruffle）下既抢前台又粘不进去；
# Air奥奇与 My奥奇均默认走纯后台 `wm_char`（不抢前台，间隔已节流到 15ms/字）。
# 显式指定 `--strategy foreground_ctrl_v` / `post_ctrl_v` 时仍以命令行为准。
STRATEGY_AUTO = "auto"

# Air奥奇传说（Ruffle）窗口识别：顶层标题 / 渲染子窗口标题与类名
AIR_AOQI_TITLE_PARTS = ("air奥奇", "airaoqi")
RUFFLE_WINDOW_TITLES = ("ruffle",)
AIR_AOQI_WINDOW_CLASSES = ("aoqi.rusthost",)


def _window_text(getter, hwnd):
    """安全读窗口标题/类名：句柄为空或 Win32 读取失败时返回空串。"""
    if not hwnd:
        return ""
    try:
        return str(getter(hwnd) or "")
    except Exception:  # noqa: BLE001 句柄失效等只影响策略识别，不阻断跑批
        return ""


def is_air_aoqi_window(hwnd=None, target=None):
    """窗口是否 Air奥奇传说 / Ruffle（决定默认粘贴策略）。"""
    title = _window_text(win32.window_title, hwnd).lower().replace(" ", "")
    if any(part in title for part in AIR_AOQI_TITLE_PARTS):
        return True
    target_title = _window_text(win32.window_title, target).strip().lower()
    if target_title in RUFFLE_WINDOW_TITLES:
        return True
    target_class = _window_text(win32.window_class, target).strip().lower()
    return target_class in AIR_AOQI_WINDOW_CLASSES


def resolve_paste_strategy(requested, hwnd=None, target=None):
    """`--strategy` → 实际粘贴策略（纯函数，便于单元测试）。

    - `requested` 已是 `paste.STRATEGIES` 之一：原样返回（显式指定优先）；
    - `requested` 为 `auto` / `None`：Air奥奇与 My奥奇均默认走纯后台 `wm_char`
      （2026-11-29 真机实测 `foreground_ctrl_v` 在 Air奥奇下既抢前台又粘不进去）；
    - 其他值：抛 `ValueError`（命令行 choices 已挡住，这里防直接调用拼错）。
    """
    if requested in paste.STRATEGIES:
        return requested
    if requested not in (STRATEGY_AUTO, None):
        raise ValueError("未知的粘贴策略 %r（只支持 auto / %s）"
                         % (requested, " / ".join(paste.STRATEGIES)))
    return paste.STRATEGY_WM_CHAR


def paste_strategy_lines(strategy, requested=None):
    """实际策略与原因的中文说明行（找到窗口后打印）。"""
    source = "命令行显式指定" if requested in paste.STRATEGIES else "默认纯后台"
    if strategy == paste.STRATEGY_FOREGROUND_CTRL_V:
        reason = "短暂切前台一次性 Ctrl+V（会抢占前台；仅在显式指定时使用）"
    elif strategy == paste.STRATEGY_POST_CTRL_V:
        reason = "后台 PostMessage Ctrl+V"
    else:
        reason = ("纯后台逐字 WM_CHAR（%.3f 秒/字），不抢前台"
                  % paste.WM_CHAR_INTERVAL)
    return ["填代码策略：%s（%s）" % (strategy, source), "  %s" % reason]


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


# 调试开关里「哪一阵」的中文写法（与日志「跳过左阵导入」一致）
SKIP_IMPORT_LABELS = {"left": "左", "right": "右"}


def wrap_skip_import(paste_import, sides, log):
    """把 `paste_import` 包一层：指定跳过的侧直接返回 True，不点击、不输入（3.4）。

    只用于 M2 第 6 步「故意错配」：阵容保持游戏里现有的，误差由战报核对自然得出
    （`failure_kind=mismatch` 立即停批）。**不改** `runner` 的成功判定逻辑。
    `sides` 是 `"left"`/`"right"` 的集合（可为 None/空）；其余侧照常调用原函数。
    """
    skip = set(sides or ())

    def _paste_import(side, code):
        if side in skip:
            log("调试：跳过%s阵导入（阵容保持游戏里现有的）"
                % SKIP_IMPORT_LABELS.get(side, side))
            return True
        return paste_import(side, code)

    return _paste_import


def debug_skip_lines(sides):
    """调试开关的中文提示行（`confirm_setup` 与 `--dry-run` 共用）；没开返回空列表。"""
    chosen = [side for side in ("left", "right") if side in set(sides or ())]
    if not chosen:
        return []
    text = "、".join("%s阵" % SKIP_IMPORT_LABELS.get(side, side) for side in chosen)
    return ["调试开关：跳过%s导入——本批结果只用于验证错配停批，不能当实验数据" % text]


def _positive_seconds(text):
    """argparse 的秒数类型：必须是大于 0 的数字，否则按参数错误退出（退出码 2）。"""
    try:
        value = float(text)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("停抓包秒数必须是数字：%r" % (text,))
    if not value > 0:
        raise argparse.ArgumentTypeError("停抓包秒数必须大于 0：%r" % (text,))
    return value


def _mode_lines(capture_stop, capture_seconds, skip_battle):
    """停抓包方式与跳过战斗的中文行（`--dry-run` 与启动时打印）。"""
    seconds = (runner.BATTLE_CAPTURE_SECONDS if capture_seconds is None
               else capture_seconds)
    if capture_stop == "battle_end":
        line = ("停抓包方式：battle_end（进入战斗后%s等「战斗结束」框，"
                "最长等 %.0f 秒；框出现才停抓包）"
                % ("立刻点「跳过」，再" if skip_battle else "", runner.BATTLE_END_TIMEOUT))
    else:
        line = "停抓包方式：window（进入战斗后 %.1f 秒停止抓包）" % seconds
    skip = ("跳过战斗：开（进入战斗后点右下角「跳过」）" if skip_battle
            else "跳过战斗：关")
    return [line, skip]


def _build_parser():
    parser = argparse.ArgumentParser(
        description="精灵试用自动跑批（后台点击 + pktmon 抓包 + 现有解析管线）")
    parser.add_argument("--batch", required=True, help="实验批次 JSON 文件")
    parser.add_argument("--out", required=True, help="产物目录（inspection JSON + manifest）")
    parser.add_argument("--keep-raw", action="store_true",
                        help="保留所有原始 pcapng（默认只留失败场）")
    parser.add_argument("--capture-stop", default=runner.CAPTURE_STOP_MODE,
                        choices=list(runner.CAPTURE_STOP_MODES),
                        help="停抓包方式：window=进入战斗后等固定秒数（默认，与之前一致）；"
                             "battle_end=等「战斗结束」框（M2 实测战报下发时机用；默认 %(default)s）")
    parser.add_argument("--capture-seconds", type=_positive_seconds,
                        default=runner.BATTLE_CAPTURE_SECONDS, metavar="秒",
                        help="window 模式下进入战斗后等多少秒再停抓包（必须大于 0；"
                             "默认 %(default)s 秒）")
    parser.add_argument("--skip-battle", action="store_true",
                        help="进入战斗后点右下角「跳过」（可选，需先在 ui_trial.BATTLE_SKIP 校准坐标）")
    parser.add_argument("--skip-bonus", action="store_true",
                        help="跳过特殊加成面板读写与自动清零（保留游戏里手动勾选的如「竞技专精」等加成；"
                             "批次实验不能同时声明 bonus）")
    parser.add_argument("--debug-skip-import", action="append", default=None,
                        choices=("left", "right"), metavar="{left,right}",
                        help="调试：跳过指定一侧的导入，让阵容与代码故意错配（可重复；"
                             "只用于验证错配停批，不能当实验数据）")
    parser.add_argument("--countdown", type=int, default=0,
                        help="开始前倒计时秒数（按 ESC 取消）")
    parser.add_argument("--strategy", default=STRATEGY_AUTO,
                        choices=[STRATEGY_AUTO, *paste.STRATEGIES],
                        help="填代码策略（默认 %(default)s：统一用纯后台逐字 wm_char、不抢前台；"
                             "也可显式指定 post_ctrl_v / wm_char / foreground_ctrl_v）")
    parser.add_argument("--window-title", default=None,
                        help="游戏窗口标题子串（缺省自动识别 My奥奇传说Pro / Air奥奇传说）")
    parser.add_argument("--foreground", action="store_true",
                        help="改用前台真鼠点击（某些版本/渲染后端后台 PostMessage 无响应时启用）")
    parser.add_argument("--cache", default=os.path.join(ROOT, "cache"),
                        help="官方资源缓存目录（相对路径按仓库根目录解析，与 roster_main.py、"
                             "battle_sim_main.py 共用；默认 %(default)s）")
    parser.add_argument("--allow-left-skins", action="store_true",
                        help="左阵代码里出现皮肤编号时只打印警告并继续（左阵皮肤会被游戏静默拒绝，"
                             "一般别开）")
    parser.add_argument("--allow-lone-summoners", action="store_true",
                        help="代码里上阵了召唤师但没写契约时只打印警告并继续（适合故意不带契约"
                             "的阵型；若游戏里仍残留上次契约，战报核对会按多出单位兜底拦住）")
    parser.add_argument("--cultivation-strict", action="store_true",
                        help="养成切换用旧严格行为：面板打不开或页签状态不对就判本场失败、"
                             "整批停批（2026-11-13 之前的行为）。默认走兜底：记一条中文警告后"
                             "按「超完美」继续（批次字段 cultivation_strict 同义）")
    parser.add_argument("--manual-select", action="append", default=None, metavar="规则",
                        help="导入阵型代码后暂停并打开对应布阵页，等待在游戏里手动选择"
                             "契约兽/元能技（元素技、赋能技）/幻元技。支持 left、right、both、"
                             "none、left:契约兽,元能技、right:幻元技 等（可重复）")
    parser.add_argument("--manual-every-run", action="store_true",
                        help="repeat > 1 时每场都重新导入代码并再次暂停手选（默认只在第 1 场"
                             "手选，后续重复场跳过该侧重导以保留手选结果）")
    parser.add_argument("--auto-select", action="append", default=None, metavar="规则",
                        help="导入阵型代码后自动识别头像并点击选择 契约兽/元能技（元素技、赋能技）/幻元技。"
                             "支持 left、right、both、left:契约兽,元能技 等（可重复）")
    parser.add_argument("--auto-every-run", action="store_true",
                        help="repeat > 1 时每场都重新导入代码并再次自动选择（默认只在第 1 场选）")
    parser.add_argument("--dry-run", action="store_true",
                        help="左阵皮肤检查在真跑加载资源后进行；只解析批次、预检代码并做"
                             "离线资源级预检（英雄技 / 召唤师契约 / 图鉴存在性 / 同本体重复），"
                             "不驱动游戏、不需要管理员；离线缓存不可用时退回只查代码并提示"
                             "「资源不可用，英雄技/契约未查」")
    parser.add_argument("--dry-run-resources", action="store_true",
                        help="同 --dry-run，但要求离线资源必须可用：读不到 cache/ 就退出码 3"
                             "（防止英雄技/契约/图鉴/同本体重复检查被静默跳过）")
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


def _setup_lines(batch, cultivation_strict=None):
    """本批白板设定、手动设定与每条实验养成设定的中文行（`confirm_setup` 与 `--dry-run` 共用）。

    `cultivation_strict` 与批次字段同义：None 用批次声明（`batch["cultivation_strict"]`），
    命令行给了就以命令行优先。切不到时到底「留痕后按超完美继续」还是「旧严格失败」要打印
    在启动确认里，免得主人以为跑批仍在严格核对。"""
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
    # 养成方案切换（2026-10-26）：每条实验左/右阵各切哪种、用哪个方案号，开跑前逐条打印
    scheme = (batch.get("cultivation_scheme") if isinstance(batch, dict) else None)
    if scheme is None:
        scheme = trial_batch.DEFAULT_CULTIVATION_SCHEME
    experiments = (batch.get("experiments") if isinstance(batch, dict) else None) or []
    lines.append("养成方案切换（方案号 %d，开打前逐格读像素核对；没声明的侧不动）：" % scheme)
    for index, exp in enumerate(experiments, 1):
        if not isinstance(exp, dict):
            continue
        lines.append("  %d. %s：%s"
                     % (index, exp.get("name") or "?",
                        trial_cultivation.setting_text(exp.get("cultivation"), scheme)))
    strict = resolve_cultivation_strict(batch, cultivation_strict)
    if strict:
        lines.append("养成切不到时：旧严格行为（面板打不开、页签状态不对就判本场失败、停批）"
                     "—— --cultivation-strict / cultivation_strict 打开时如此")
    else:
        lines.append("养成切不到时：兜底（面板打不开、页签状态不对只记一条中文警告，"
                     "按「%s」继续跑下一格/下一场；主人 2026-11-13 口径）"
                     "——要退回旧严格行为用 --cultivation-strict / cultivation_strict"
                     % trial_cultivation.FALLBACK_PRESET)
    has_auto = any(
        isinstance(exp, dict) and trial_auto_select.has_auto_select(exp.get("auto_select"))
        for exp in experiments
    )
    if has_auto:
        auto_every = bool(batch.get("auto_select_every_run")) if isinstance(batch, dict) else False
        lines.append("导入后自动选技（头像识别→契约兽/元能技/幻元技；%s）："
                     % ("repeat 每场都重导并自动重选" if auto_every
                        else "仅首场导入并自动选技，repeat 后续场跳过该侧重导以保留选择"))
        for index, exp in enumerate(experiments, 1):
            if not isinstance(exp, dict):
                continue
            lines.append("  %d. %s：%s"
                         % (index, exp.get("name") or "?",
                            trial_auto_select.setting_text(exp.get("auto_select"))))
    has_manual = any(
        isinstance(exp, dict) and trial_manual_select.has_manual_select(exp.get("manual_select"))
        for exp in experiments
    )
    if has_manual:
        every_run = bool(batch.get("manual_select_every_run")) if isinstance(batch, dict) else False
        lines.append("导入后手动选择（契约兽/元能技/幻元技；%s）："
                     % ("repeat 每场都重导并暂停手选" if every_run
                        else "仅首场导入并暂停手选，repeat 后续场跳过该侧重导以保留手选"))
        for index, exp in enumerate(experiments, 1):
            if not isinstance(exp, dict):
                continue
            lines.append("  %d. %s：%s"
                         % (index, exp.get("name") or "?",
                            trial_manual_select.setting_text(exp.get("manual_select"))))
    elif not has_auto:
        lines.append("导入后选技：无（按阵型代码直接开战）")
    return lines


def resolve_cultivation_strict(batch, strict=None):
    """本批养成切换是否用旧严格行为（主人 2026-11-13）。

    优先级：命令行 `--cultivation-strict`（True 才算打开）> 批次字段 `cultivation_strict`。
    批次里没写就取 `batch.DEFAULT_CULTIVATION_STRICT`（False = 兜底）。
    """
    if strict:
        return True
    if isinstance(batch, dict) and "cultivation_strict" in batch:
        return bool(batch.get("cultivation_strict"))
    return trial_batch.DEFAULT_CULTIVATION_STRICT


RESOURCE_UNAVAILABLE_HINT = "资源不可用，英雄技/契约未查"


def _load_src_offline(cache_dir):
    """**不联网**从本地缓存读官方资源，返回 `(src, resources_version)`；失败抛异常由调用方处理。

    与真跑的 `_load_src`（联网 `fetch_all`）读的是同一组键、走同一个 `load_sources`，
    所以预检与真跑的判据完全同源；区别只在数据来源是本地缓存。

    注意：离线只按 cache/ 里的 `start.xml` 版本清单取图鉴。`cache/play/pet/` 下可能出现比
    `start.xml` 更新的 `petdictionarydataupdate~...swf`（例如 2026-11-27 的两份），它们不会
    被自动并入 ⇒ 11-27 才新增的编号（如 7712/7714/7716/7718/7720/7783）在离线预检里会
    判「图鉴缺失」。批次应只使用 `start.xml` 版本已有的编号，或先联网刷新 cache/。
    """
    fetched = offline_fetch(cache_dir, keys=sim_sources.KEYS, log=_print_line)
    src = sim_sources.load_sources(fetched.files, fetched.provenance)
    provenance = src.get("provenance") if isinstance(src, dict) else None
    version = provenance.get("manifest_version") if isinstance(provenance, dict) else None
    return src, version


UNKNOWN_RACE_HINT = "游戏会按不存在/过期精灵处理，导入必然失败"


def _race_int(value):
    """`r` 字段 → int；不是 int（含 bool）返回 None。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def known_race_ids(src):
    """`src["dictionary"]` 里所有 int 形式的 raceId（记录里的 raceId 优先，退到键）。"""
    ids = set()
    dictionary = (src or {}).get("dictionary") or {}
    for key, record in dictionary.items():
        value = record.get("raceId") if isinstance(record, dict) else None
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            ids.add(value)
            continue
        try:
            ids.add(int(value if value is not None else key))
        except (TypeError, ValueError):
            continue
    return ids


def _unknown_race_of(name, side, slot, where, entry, known):
    race = _race_int(entry.get("r"))
    if race is None or race == precheck.WHITEBOARD_RACE or race in known:
        return []
    return [{"experiment": name, "side": side, "slot": slot, "race": race, "where": where}]


def unknown_race_problems(experiments, src):
    """左右阵所有 `r`（主精灵与 `a`）是否都在官方图鉴里（白板 166645 豁免）。

    `src["dictionary"]` 为空（离线资源没读到 / 最小 mock）时返回 `[]`，不误报；
    非空时任何图鉴里查不到的编号都会在资源预检里硬拦（退出码 2）。
    """
    known = known_race_ids(src)
    problems = []
    if not known:
        return problems
    for experiment in experiments or []:
        if not isinstance(experiment, dict):
            continue
        name = experiment.get("name")
        for side in ("left", "right"):
            parsed = game_parse(experiment.get("%s_code" % side))
            if not isinstance(parsed, dict) or not parsed.get("ok"):
                continue
            obj = parsed.get("object")
            if not isinstance(obj, dict):
                continue
            for pet in obj.get("ps") or []:
                if not isinstance(pet, dict):
                    continue
                slot = pet.get("p")
                problems.extend(_unknown_race_of(name, side, slot, "主精灵", pet, known))
                link = pet.get("a")
                if isinstance(link, dict):
                    link_slot = link.get("p")
                    if isinstance(link_slot, bool) or not isinstance(link_slot, int):
                        link_slot = slot
                    problems.extend(_unknown_race_of(name, side, link_slot, "关联", link, known))
    return problems


def unknown_race_lines(problems):
    """图鉴缺失编号的中文说明行。"""
    lines = []
    for problem in problems or []:
        side = "左阵" if problem.get("side") == "left" else "右阵"
        lines.append("实验「%s」%s %s 号格的%s精灵 %s 不在官方图鉴中（%s），"
                     "请改用图鉴里存在的编号"
                     % (problem.get("experiment"), side, problem.get("slot"),
                        problem.get("where"), problem.get("race"), UNKNOWN_RACE_HINT))
    return lines


def duplicate_base_problems(experiments, base_of):
    """左右阵每侧「同本体重复独立站位」（皮肤 + 本体、两个同本体皮肤都算）。

    只统计独立占格精灵（`ps` 每项 + `ar=1` 且 `a.p != p` 的关联），`ar=2` 同格携带不算；
    白板 166645 跳过（数量由 `precheck` 规则 2 单独拦）。
    """
    problems = []
    if not callable(base_of):
        return problems
    for experiment in experiments or []:
        if not isinstance(experiment, dict):
            continue
        name = experiment.get("name")
        for side in ("left", "right"):
            parsed = game_parse(experiment.get("%s_code" % side))
            if not isinstance(parsed, dict) or not parsed.get("ok"):
                continue
            obj = parsed.get("object")
            if not isinstance(obj, dict):
                continue
            groups = {}
            for slot, race, _entry in precheck.independent_entries(obj):
                race = _race_int(race)
                if race is None or race == precheck.WHITEBOARD_RACE:
                    continue
                try:
                    base = base_of(race)
                except Exception:  # noqa: BLE001 映射函数异常时退回自身，至少能查到完全同编号
                    base = race
                groups.setdefault(base, []).append({"race": race, "slot": slot})
            for base, members in sorted(groups.items()):
                if len(members) >= 2:
                    problems.append({"experiment": name, "side": side, "base": base,
                                     "members": members})
    return problems


def duplicate_base_lines(problems):
    """同本体重复上阵的中文说明行。"""
    lines = []
    for problem in problems or []:
        side = "左阵" if problem.get("side") == "left" else "右阵"
        members = problem.get("members") or []
        detail = "、".join("%s（%s 号格）" % (member.get("race"), member.get("slot"))
                          for member in members)
        lines.append("实验「%s」%s同本体重复上阵：本体 %s 有 %d 只独立站位（%s），"
                     "游戏不允许同本体重复站位"
                     % (problem.get("experiment"), side, problem.get("base"),
                        len(members), detail))
    return lines


def resource_precheck(batch, src, allow_lone_summoners=False):
    """资源级预检（英雄技 / 召唤师契约 / 图鉴存在性 / 同本体重复）→ `(退出码, 中文行)`。

    判据与说明行与真跑**完全相同**（`hero_skill_problems` / `summoner_problems` /
    `unknown_race_problems` / `duplicate_base_problems`），只差发现时机：真跑在加载资源后
    立刻拦截，这里在离线读到资源后做同样的拦截，所以不会再出现「预检全绿、真跑被拦、
    白跑一场」。左阵皮肤检查仍只在真跑做（规格 2.1 的记录口径，本轮不改它）。

    2026-11-29 新增两条硬拦截（都要求图鉴可用）：
    - 左右阵所有精灵编号必须在 `src["dictionary"]` 里（白板 166645 豁免）；
    - 左右阵每侧不允许同本体重复独立站位（皮肤+本体、两个同本体皮肤都算）。
    `src["dictionary"]` 为空时 `unknown_race_problems` 返回空（最小 mock 不误报）。
    """
    lines = []
    experiments = batch.get("experiments")
    hero_problems = hero_skill_problems(experiments, src)
    lone_summoners = summoner_problems(experiments, src)
    unknown_races = unknown_race_problems(experiments, src)
    # 图鉴为空（最小 mock / 资源没读到）时没有本体映射可用，跳过同本体重复检查
    duplicate_bases = (duplicate_base_problems(experiments, make_base_of(src or {}))
                       if known_race_ids(src) else [])
    blocked_summoners = [] if allow_lone_summoners else lone_summoners
    if allow_lone_summoners and lone_summoners:
        lines += summoner_lines(lone_summoners, allow_lone=True)
    if hero_problems or blocked_summoners or unknown_races or duplicate_bases:
        lines = (unknown_race_lines(unknown_races) + duplicate_base_lines(duplicate_bases)
                 + hero_skill_lines(hero_problems) + summoner_lines(blocked_summoners)
                 + lines)
        if unknown_races or duplicate_bases:
            lines.append("已退出：请把阵型代码改成「图鉴里存在 + 每侧同本体不重复」的合法阵型后重跑。")
        else:
            hint = ("（如故意不带契约兽可加 --allow-lone-summoners 告警放行）"
                    if blocked_summoners else "")
            lines.append("已退出：请改好代码里的英雄技或契约后重跑%s。" % hint)
        return 2, lines
    return 0, lines


def _dry_run(batch, capture_stop=runner.CAPTURE_STOP_MODE, capture_seconds=None,
             skip_battle=False, skip_import_sides=None, cache_dir=None,
             require_resources=False, cultivation_strict=None,
             allow_lone_summoners=False):
    """批次解析 + 代码预检 + 离线资源级预检；不碰游戏。返回退出码。

    停抓包方式、窗口秒数、跳过战斗与调试开关也一起打出来（与真跑的设置对照）。
    `require_resources`（`--dry-run-resources`）时资源读不到就退出码 3；
    否则退回「只做代码预检」并明确打印 `RESOURCE_UNAVAILABLE_HINT`，不静默跳过。
    """
    _describe_batch(batch)
    # 左阵本体拥有性：只提示、不阻塞（roster.json 缺失时 left_roster_problems 返回 []）
    owned_races, skin_only_map = _load_roster_ownership()
    for line in left_roster_lines(
            left_roster_problems(batch.get("experiments"), owned_races, skin_only_map)):
        _print_line(line)
    for line in _setup_lines(batch, cultivation_strict):
        _print_line(line)
    for line in _mode_lines(capture_stop, capture_seconds, skip_battle):
        _print_line(line)
    for line in debug_skip_lines(skip_import_sides):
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
    if cache_dir is None:
        cache_dir = os.path.join(ROOT, "cache")
    _print_line("资源级预检（离线读本地缓存，不联网）：%s" % cache_dir)
    resource_code = 0
    try:
        src, resources_version = _load_src_offline(cache_dir)
    except Exception as exc:  # noqa: BLE001 离线资源不可用：可退回，也可按 --dry-run-resources 报错
        if require_resources:
            _print_line("资源不可用，英雄技/契约未查（%s: %s）：--dry-run-resources 要求"
                        "离线资源可用，先确认 cache/ 里有完整资源再重跑。"
                        % (type(exc).__name__, exc))
            return 3
        _print_line("警告：%s（%s: %s）。本次预检只覆盖阵型代码；真跑仍会在加载资源后拦截，"
                    "先跑一次 --dry-run-resources 确认更稳。"
                    % (RESOURCE_UNAVAILABLE_HINT, type(exc).__name__, exc))
    else:
        _print_line("官方资源已加载（离线，版本 %s）" % (resources_version or "未知"))
        resource_code, lines = resource_precheck(
            batch, src, allow_lone_summoners=allow_lone_summoners)
        for line in lines:
            _print_line("  %s" % line)
        if resource_code == 0 and not lines:
            _print_line("  [资源预检通过] 英雄技、召唤师契约都没有问题")
            _print_line("  （图鉴编号与同本体重复也已核对：左右阵精灵都在离线图鉴中，"
                        "每侧同本体只占 1 个独立站位）")
    _print_line("只做了预检，没有驱动游戏。")
    if resource_code:
        return resource_code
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


# 官方超级英雄（天觉技英雄部分）本体：与 `aoqi_sim.inputs._trial_super_hp` 同一口径
SUPER_HERO_BASE_RACE = 7580


def whiteboard_hero_hp(src):
    """按战报阵营算官方「超级英雄生命定值」，供白板开战生命核对使用。

    返回 `callable(fighters) -> {team_id: 生命定值}`。口径与 `aoqi_sim.inputs._trial_super_hp` 一致：

    - 图鉴归本体（皮肤按本体）后是 7580 的单位才算；
    - 定值一律由官方 `src["almighty"][raceId]["hero"]`（天觉技英雄部分原文
      「己阵精灵增加生命 N 点」）经 `aoqi_sim.carry_runtime.hero_hp_value` 解析，
      **校验器里不写死任何数值**；
    - 克隆体（`identity_flags.ias` 为真）不继承超级英雄效果，跳过（E11 口径）；
    - 每个阵营最多计一次（同一阵营多个同类单位只取一个定值）。

    解析不出定值（没有 almighty、原文不认识）时返回空 dict：核对按「无加成」处理，保持严格。
    """
    almighty = (src or {}).get("almighty") or {}
    base_of = make_base_of(src or {})

    def _hero_hp(fighters):
        from aoqi_sim.carry_runtime import hero_hp_value
        out = {}
        for fighter in fighters or []:
            if not isinstance(fighter, dict):
                continue
            race = fighter.get("race_id")
            if isinstance(race, bool) or not isinstance(race, int):
                continue
            base = base_of(race)
            if base != SUPER_HERO_BASE_RACE:
                continue
            flags = fighter.get("identity_flags")
            if isinstance(flags, dict) and flags.get("ias") is True:
                continue
            amount = hero_hp_value(almighty.get(race) or almighty.get(base))
            if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
                continue
            team = fighter.get("team_id")
            if team in out:                     # 每个阵营最多计一次
                continue
            out[team] = amount
        return out

    return _hero_hp


HERO_SKILL_LIFE_RE = re.compile(r"生命值(?:提升|增加)\s*(\d+)\s*点")


def hero_skill_hp(experiments, src):
    """按代码里声明的英雄技原文解析「生命值提升 N 点」，供白板开战生命核对使用。

    2026-11-04 B1 实测：左阵 7266 英雄技 307266「光辉圣仪」的属性效果是
    「己阵精灵获得…生命值提升50000点」，**同阵白板也吃这份加成**——战报开战生命
    1000054474 = 声明 10 亿 + 50000 + 4474（白板自身浮动），而原来的核对只计
    「超级英雄生命定值」，差 54474 超出 0–10000 窗口，直接停批。

    这里从官方 `src["skills"][英雄技号]["desc"]` 里读原文，只认定值写法
    「生命值提升 N 点 / 生命值增加 N 点」；百分比写法或解析不出时按 0（保持严格判定）。
    返回 `callable(exp) -> {"left": 生命加成, "right": 生命加成}`，供核对按朝向取。
    """
    skills = (src or {}).get("skills") or {}
    cache = {}

    def _amount(skill_id):
        if not skill_id:
            return 0
        if skill_id in cache:
            return cache[skill_id]
        info = skills.get(str(skill_id)) or skills.get(skill_id) or {}
        desc = info.get("desc") if isinstance(info, dict) else ""
        match = HERO_SKILL_LIFE_RE.search(desc or "")
        amount = int(match.group(1)) if match else 0
        cache[skill_id] = amount
        return amount

    def _for(exp):
        out = {"left": 0, "right": 0}
        if not isinstance(exp, dict):
            return out
        for side in ("left", "right"):
            parsed = game_parse(exp.get("%s_code" % side))
            obj = (parsed or {}).get("object") or {}
            hero = (((obj.get("sc") or {}).get("h") or {}).get("i") or 0)
            out[side] = _amount(hero)
        return out

    return _for


# ---------------------------------------------------------------- 左阵皮肤检查（2026-10-26，M2 前）
SKIN_HINT = "精灵试用左阵用未拥有的皮肤会被游戏静默拒绝，请改用本体编号"


def _left_skin_problems_of(name, slot, entry, where, base_of):
    """一个精灵条目（主精灵或 `a` 里的关联）的皮肤问题：只看 `r`，`f` 不算。"""
    if not isinstance(entry, dict):
        return []
    race = entry.get("r")
    if isinstance(race, bool) or not isinstance(race, int):
        return []
    base = base_of(race)
    if base == race:
        return []
    return [{"experiment": name, "slot": slot, "race": race, "base": base, "where": where}]


def left_skin_problems(experiments, base_of):
    """检查左阵代码里有没有皮肤编号（2026-10-26 M1 实测：左阵用未拥有的皮肤会被静默拒绝）。

    - 只看每条实验的 `left_code`；用官方导入检查 `aoqi_client.formation_code.game_parse` 解析；
    - 检查 `ps[]` 每个精灵的 `r`，以及它 `a` 里的 `r`（契约、召唤、携带都算）；
    - `base_of(r) != r` 记一条 `{"experiment", "slot", "race", "base", "where"}`，
      `where` 是「主精灵」/「关联」；`slot` 是该条目自己的格子号（关联缺 `p` 时用主人的）；
    - `f`（faceId）不算；`game_parse` 不 ok 的代码跳过（那种情况由已有的 precheck 处理）；
    - 右阵代码不检查（对手阵型的皮肤是正常的，实测右阵能正常导入）。
    """
    problems = []
    if not callable(base_of):
        return problems
    for experiment in experiments or []:
        if not isinstance(experiment, dict):
            continue
        name = experiment.get("name")
        parsed = game_parse(experiment.get("left_code"))
        if not isinstance(parsed, dict) or not parsed.get("ok"):
            continue
        obj = parsed.get("object")
        if not isinstance(obj, dict):
            continue
        for pet in obj.get("ps") or []:
            if not isinstance(pet, dict):
                continue
            slot = pet.get("p")
            if isinstance(slot, bool) or not isinstance(slot, int):
                slot = 0
            problems.extend(_left_skin_problems_of(name, slot, pet, "主精灵", base_of))
            link = pet.get("a")
            if isinstance(link, dict):
                link_slot = link.get("p")
                if isinstance(link_slot, bool) or not isinstance(link_slot, int):
                    link_slot = slot
                problems.extend(_left_skin_problems_of(name, link_slot, link, "关联", base_of))
    return problems


def _hero_entries(obj):
    """游戏格式阵型 → `lineup.hero_candidates` 的条目（主精灵 + 契约/召唤；携带 ar=2 不授予）。"""
    entries = []
    for pet in obj.get("ps") or []:
        if not isinstance(pet, dict):
            continue
        entries.append({"p": pet.get("p", -1), "r": pet.get("r")})
        link = pet.get("a")
        if isinstance(link, dict):
            kind = "神使" if pet.get("ar") == 2 else "召唤"
            entries.append({"p": link.get("p", pet.get("p", -1)), "r": link.get("r"),
                            "relation_kind": kind})
    return entries


def hero_skill_problems(experiments, src):
    """检查双方代码写的英雄技与上阵英雄是否一致（2026-10-26 批次 1：代码没写英雄技，
    游戏仍按上阵的[灵初]天鹰守域·阿瑞斯自动生效 307616，开战后战报核对才发现、白跑一场）。

    上阵有英雄技授予者而代码没写、或写的不在候选里 → 一条问题；没有授予者却写了英雄技也记。
    返回 [{"experiment", "side", "code_hero", "candidates": {技能号: [授予者]}}]。
    """
    from aoqi_sim import lineup as sim_lineup
    problems = []
    for experiment in experiments or []:
        if not isinstance(experiment, dict):
            continue
        for side in ("left", "right"):
            parsed = game_parse(experiment.get("%s_code" % side))
            if not isinstance(parsed, dict) or not parsed.get("ok"):
                continue
            obj = parsed.get("object")
            if not isinstance(obj, dict):
                continue
            hero = ((obj.get("sc") or {}).get("h") or {}).get("i") or 0
            granted, _all = sim_lineup.hero_candidates(src, _hero_entries(obj))
            candidates = {k: v for k, v in granted.items() if v}
            if (candidates and hero not in candidates) or (not candidates and hero):
                problems.append({"experiment": experiment.get("name"), "side": side,
                                 "code_hero": hero, "candidates": candidates})
    return problems


def summoner_problems(experiments, src):
    """召唤师（职业编码含 26/36）没写契约的格子（2026-10-26 b2：右阵[灵初]万始归终·极
    没写契约，游戏自动带上上次的契约[灵初]炽狱狂神·龙炎，战报多出单位、核对不通过）。

    若该实验该侧声明了导入后手选「契约兽」，则放行（用户会在导入后手动选契约兽）。
    返回 [{"experiment", "side", "slot", "race", "name"}]。
    """
    from aoqi_sim import lineup as sim_lineup
    problems = []
    for experiment in experiments or []:
        if not isinstance(experiment, dict):
            continue
        manual_select = experiment.get("manual_select")
        auto_select = experiment.get("auto_select")
        for side in ("left", "right"):
            if (trial_manual_select.has_manual_contract(manual_select, side)
                    or trial_auto_select.has_explicit_auto_contract(auto_select, side)):
                continue
            parsed = game_parse(experiment.get("%s_code" % side))
            if not isinstance(parsed, dict) or not parsed.get("ok"):
                continue
            for pet in (parsed.get("object") or {}).get("ps") or []:
                if not isinstance(pet, dict) or isinstance(pet.get("a"), dict):
                    continue
                record = sim_lineup._pet_of(src, pet.get("r")) or {}
                codes = str(record.get("job") or "").replace(",", "-").split("-")
                if "26" in codes or "36" in codes:
                    problems.append({"experiment": experiment.get("name"), "side": side,
                                     "slot": pet.get("p"), "race": pet.get("r"),
                                     "name": record.get("orgName")})
    return problems


def summoner_lines(problems, allow_lone=False):
    """召唤师没写契约的中文说明行；`allow_lone` 时改为「警告：」前缀。"""
    prefix = "警告：" if allow_lone else ""
    tail = ("将按无契约继续（请确保游戏里没有残留上次契约）"
            if allow_lone else "请在代码里写明契约精灵或加 --allow-lone-summoners 告警继续")
    return ["%s实验「%s」%s %s 号格的%s是召唤师，代码没写契约，游戏会自动带上上次的契约，%s"
            % (prefix, p.get("experiment"), "左阵" if p.get("side") == "left" else "右阵",
               p.get("slot"), p.get("name") or p.get("race"), tail)
            for p in problems or []]


def hero_skill_lines(problems):
    """英雄技问题的中文说明行。"""
    lines = []
    for problem in problems or []:
        side = "左阵" if problem.get("side") == "left" else "右阵"
        cands = problem.get("candidates") or {}
        if cands:
            want = "；".join("%s（%s）" % (k, "、".join(v)) for k, v in sorted(cands.items()))
            lines.append("实验「%s」%s代码英雄技写的是 %s，但上阵英雄的英雄技是 %s，"
                         "游戏会自动生效其中一个，请在代码 sc.h.i 写明"
                         % (problem.get("experiment"), side, problem.get("code_hero") or "无", want))
        else:
            lines.append("实验「%s」%s代码写了英雄技 %s，但上阵没有能授予它的英雄"
                         % (problem.get("experiment"), side, problem.get("code_hero")))
    return lines


def left_skin_lines(problems, allow_skins=False):
    """左阵皮肤问题的中文说明行；`allow_skins` 时前面加「警告：」（2.1）。"""
    prefix = "警告：" if allow_skins else ""
    return ["%s实验「%s」左阵 %s 号格的 %s 是皮肤（本体 %s）：%s"
            % (prefix, problem.get("experiment"), problem.get("slot"),
               problem.get("race"), problem.get("base"), SKIN_HINT)
            for problem in problems or []]


# ---------------------------------------------------------------- 左阵本体拥有性检查（2026-11-15）
# 左阵皮肤检查只看 base_of(r) != r；本体编号本身不在账号背包/仓库时它不会报错。
# 这里补一条**只提示、不阻塞**的核查（白板 166645 走滑条，不受背包限制）。
WHITEBOARD_EXEMPT_RACES = (166645,)


def _load_roster_ownership(roster_path=None):
    """读 `output/roster.json`，返回 `(owned_races, skin_only_map)`。

    - `owned_races`：账号背包/仓库里出现过的**本体** `race_id` 集合（只收 int、排除 bool）；
    - `skin_only_map`：只持有皮肤、没有本体的条目，形如
      `{本体编号: [{"race_id": 皮肤编号, "source": "背包"/"仓库"}]}`；
    - 文件不存在、读取失败、JSON 不合法或没有 `pets` 列表时返回 `(None, {})`，
      绝不抛异常阻断既有的「无 roster」测试环境；
    - `base_race_id` 与 `race_id` 相同（本体直出）的条目不进 `skin_only_map`；
      同一本体后面如果真的出现在 `race_id` 里，也会从 `skin_only_map` 中剔除。
    """
    path = roster_path or os.path.join(ROOT, "output", "roster.json")
    try:
        with open(path, "r", encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except (OSError, ValueError, TypeError):
        return None, {}
    pets = data.get("pets") if isinstance(data, dict) else None
    if not isinstance(pets, list):
        return None, {}
    owned_races = set()
    skin_only_map = {}
    for pet in pets:
        if not isinstance(pet, dict):
            continue
        race = pet.get("race_id")
        base = pet.get("base_race_id")
        if not isinstance(race, int) or isinstance(race, bool):
            continue
        owned_races.add(race)
        if (isinstance(base, int) and not isinstance(base, bool)
                and base != race):
            skin_only_map.setdefault(base, []).append({
                "race_id": race,
                "source": pet.get("source") or pet.get("where") or "背包/仓库",
            })
    for base in list(skin_only_map):
        if base in owned_races:
            del skin_only_map[base]
    return owned_races, skin_only_map


def _left_roster_problems_of(name, slot, entry, where, owned_races, skin_only_map,
                             exempt_races):
    """一个精灵条目（主精灵或 `a` 里的关联）的本体拥有性问题；只看 `r`。"""
    if not isinstance(entry, dict):
        return []
    race = entry.get("r")
    if isinstance(race, bool) or not isinstance(race, int):
        return []
    if race in exempt_races or race in owned_races:
        return []
    return [{"experiment": name, "slot": slot, "race": race, "where": where,
             "skins": list((skin_only_map or {}).get(race) or [])}]


def left_roster_problems(experiments, owned_races, skin_only_map=None,
                         exempt_races=WHITEBOARD_EXEMPT_RACES):
    """检查左阵代码里的本体编号是否在 `output/roster.json` 的账号背包/仓库中。

    - 只看每条实验的 `left_code`；检查 `ps[]` 每个精灵的 `r` 与它 `a` 里的 `r`；
    - `owned_races is None`（没有 roster 数据）时返回 `[]`，保持向后兼容；
    - 白板 `166645` 由 `exempt_races` 放行（它在试用里走滑条，不受背包限制）；
    - `game_parse` 失败或 `r` 不是 int 时跳过（非法代码由已有 precheck 处理）；
    - 右阵不检查（对手阵型不受本账号背包限制）；
    - 每条问题带 `skins`：该本体只持有的皮肤记录（没有就是空列表）。
    """
    problems = []
    if owned_races is None:
        return problems
    exempt = tuple(exempt_races or ())
    for experiment in experiments or []:
        if not isinstance(experiment, dict):
            continue
        name = experiment.get("name")
        parsed = game_parse(experiment.get("left_code"))
        if not isinstance(parsed, dict) or not parsed.get("ok"):
            continue
        obj = parsed.get("object")
        if not isinstance(obj, dict):
            continue
        for pet in obj.get("ps") or []:
            if not isinstance(pet, dict):
                continue
            slot = pet.get("p")
            if isinstance(slot, bool) or not isinstance(slot, int):
                slot = 0
            problems.extend(_left_roster_problems_of(
                name, slot, pet, "主精灵", owned_races, skin_only_map, exempt))
            link = pet.get("a")
            if isinstance(link, dict):
                link_slot = link.get("p")
                if isinstance(link_slot, bool) or not isinstance(link_slot, int):
                    link_slot = slot
                problems.extend(_left_roster_problems_of(
                    name, link_slot, link, "关联", owned_races, skin_only_map, exempt))
    return problems


def left_roster_lines(problems):
    """左阵本体不在背包/仓库的中文提示行（非阻塞告警，不改退出码）。"""
    lines = []
    for problem in problems or []:
        skins = []
        for skin in problem.get("skins") or []:
            value = skin.get("race_id") if isinstance(skin, dict) else skin
            if value is None:
                continue
            skins.append(str(value))
        if skins:
            tail = "（仅持有皮肤 %s，待载体）" % "、".join(skins)
        else:
            tail = "（待载体）"
        lines.append("提示：实验「%s」左阵 %s 号格的 %s 本体不在账号背包/仓库中%s"
                     % (problem.get("experiment"), problem.get("slot"),
                        problem.get("race"), tail))
    return lines


def confirm_setup(batch, input_fn=input, print_fn=_print_line, skip_import_sides=None,
                  cultivation_strict=None):
    """启动前打印本批白板设定/手动设定，确认游戏实际状态后按回车开始；输入 q 取消。

    返回 False 表示用户取消。手动改动跨批次保留（修复规格第二节第 7 条），所以这里
    要求用户确认「上一批没改回的改动也在清单里」。
    给了 `--debug-skip-import` 时在最前面醒目地打一行调试提示（3.4）。
    """
    for line in debug_skip_lines(skip_import_sides):
        print_fn(line)
    for line in _setup_lines(batch, cultivation_strict):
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
    # 养成兜底（主人 2026-11-13）：跑批结束时把留痕过的兜底条数列出来，明细在 manifest
    fallbacks = runner.cultivation_fallbacks(results)
    if fallbacks:
        lines.append("养成兜底 %d 处（切不到就按「%s」继续，明细见 manifest.cultivation_fallbacks）："
                     % (len(fallbacks), trial_cultivation.FALLBACK_PRESET))
        for item in fallbacks:
            lines.append("  %s：%s %s 号格 %s"
                         % (item.get("run") or "?",
                            "左阵" if item.get("side") == "left" else "右阵",
                            item.get("slot"), trial_cultivation.step_problem(item.get("step"))))
    if out_dir:
        lines.append("产物目录：%s" % out_dir)
    return lines


# 界面出现后再等一下才点（M0 实测：刚出现时点击可能被过场动画吞掉）
UI_SETTLE = 0.8


class CultivationUi(object):
    """`cultivation.apply_cultivation` 要的界面操作（真机实现）。

    每次点击后记时间，`read()` 前补足 `SCREEN_LAG`（截图约滞后 2 秒），避免读到点击前
    的旧画面；进/关布阵页与关面板都要等状态到位后再 settle 一下（刚出现时的点击会被
    过场动画吞掉）。
    """

    def __init__(self, hwnd, clicker, pause, log):
        self.hwnd = hwnd
        self.clicker = clicker
        self.pause = pause
        self.log = log
        self.last_action = 0.0

    def _touch(self):
        self.last_action = time.time()

    def click(self, x, y):
        self.clicker.click(x, y)
        self._touch()

    def read(self):
        wait = self.last_action + SCREEN_LAG - time.time()
        if wait > 0:
            self.pause(wait)
        pixels = ui.render_pixels(self.hwnd)
        return trial_cultivation.read_panel(pixels, ui_trial._content_offset(self.hwnd))

    def _wait_state(self, state, timeout=8.0):
        found = ui_trial.wait_for_state(self.hwnd, state, timeout=timeout, log=self.log)[0]
        self._touch()
        if found:
            self.pause(UI_SETTLE)
            self._touch()
        return found

    def enter_lineup(self, side):
        self.click(*(ui_trial.LEFT_LINEUP if side == "left" else ui_trial.RIGHT_LINEUP))
        return self._wait_state(ui_trial.STATE_LINEUP)

    def close_panel(self):
        self.click(*trial_cultivation.PANEL_CLOSE)
        return self._wait_state(ui_trial.STATE_LINEUP)

    def close_lineup(self):
        self.click(*ui_trial.LINEUP_CLOSE)
        return self._wait_state(ui_trial.STATE_TRIAL_SETUP)


class ManualSelectUi(object):
    """`manual_select.apply_manual_select` 要的界面操作（真机实现）。

    导入代码后打开对应侧布阵页并暂停，等用户在游戏里手动选择契约兽/元能技/幻元技；
    用户按回车后自动关回摆阵主界面（若还停在子弹窗则提示关掉再按回车重试）。
    """

    def __init__(self, hwnd, clicker, pause, log, input_fn=input, print_fn=_print_line,
                 wait_fn=None, return_fn=None):
        self.hwnd = hwnd
        self.clicker = clicker
        self.pause = pause
        self.log = log
        self.input_fn = input_fn
        self.print_fn = print_fn
        self._wait_state = wait_fn or (
            lambda state, timeout: ui_trial.wait_for_state(hwnd, state, timeout=timeout, log=log)[0]
        )
        self._return_to_setup = return_fn or (
            lambda: ui_trial.return_to_setup(hwnd, clicker, timeout=12.0, log=log, sleep=pause)
        )

    def enter_lineup(self, side):
        self.clicker.click(*(ui_trial.LEFT_LINEUP if side == "left" else ui_trial.RIGHT_LINEUP))
        found = self._wait_state(ui_trial.STATE_LINEUP, 8.0)
        if found:
            self.pause(UI_SETTLE)
        return found

    def prompt(self, side, items, exp_name=None, artifact=None):
        label = trial_manual_select.side_label(side)
        title = artifact or exp_name or "?"
        items_text = trial_manual_select.format_items(items)
        self.print_fn("")
        self.print_fn("[%s] 请手动选择【%s】的：%s" % (title, label, items_text))
        self.print_fn("  - 已为您打开%s布阵页，可在左侧栏点选 契约兽 / 元能技（元素技、赋能技） / 幻元技；" % label)
        self.print_fn("  - 选好后请关掉子弹窗（留在布阵页或关回摆阵主界面均可），回终端按回车继续（输入 q 取消跑批）：")
        answer = self.input_fn("")
        return str(answer).strip().lower() != "q"

    def ensure_setup(self, max_prompts=5):
        for _attempt in range(max_prompts + 1):
            if self._return_to_setup():
                return True
            self.print_fn("提示：游戏还没回到摆阵主界面（可能还有契约兽/元能技/幻元技子弹窗未关闭）。")
            self.print_fn("请先关掉子弹窗，再回终端按回车继续（输入 q 取消跑批）：")
            answer = self.input_fn("")
            if str(answer).strip().lower() == "q":
                raise runner.Aborted("用户在手动选择阶段取消跑批")
        return False


class AutoSelectUi(object):
    """`auto_select.apply_auto_select` 要的真机界面操作（截屏 + 后台点击 + 前台滚轮）。"""

    def __init__(self, hwnd, clicker, pause, log):
        self.hwnd = hwnd
        self.clicker = clicker
        self.pause = pause
        self.log = log

    def enter_lineup(self, side):
        self.clicker.click(*(ui_trial.LEFT_LINEUP if side == "left" else ui_trial.RIGHT_LINEUP))
        found = ui_trial.wait_for_state(self.hwnd, ui_trial.STATE_LINEUP, timeout=8.0, log=self.log)[0]
        if found:
            self.pause(UI_SETTLE)
        return found

    def capture(self):
        pixels = ui.render_pixels(self.hwnd)
        offset = ui_trial._content_offset(self.hwnd)
        return trial_auto_select.pixels_to_rgb_viewport(pixels, offset=offset)

    def click(self, xy):
        self.clicker.click(int(xy[0]), int(xy[1]))
        self.pause(0.35)

    def scroll(self, xy, notches):
        trial_bonus.foreground_wheel(self.hwnd, xy, notches, log=self.log, settle=0.45)

    def ensure_setup(self):
        return ui_trial.return_to_setup(
            self.hwnd, self.clicker, timeout=12.0, log=self.log, sleep=self.pause
        )


def _catalog_from_src(src, cache_dir=None):
    """基于 `_load_src` 已解析好的图鉴/转换技字典构造 `PetAvatarCatalog`，避免重复读 SWF。"""
    assets_root = os.path.join(ROOT, "web", "assets", "official")
    manifest_path = os.path.join(assets_root, "manifest.json")
    manifest = {}
    if os.path.isfile(manifest_path):
        import json as _json
        with open(manifest_path, "r", encoding="utf-8") as stream:
            manifest = _json.load(stream)
    skin_idx = None
    if cache_dir and manifest:
        try:
            from pathlib import Path as _Path
            from tools.avatar_face_map import load_skin_index_from_cache
            skin_idx, _ = load_skin_index_from_cache(_Path(cache_dir), manifest)
        except Exception:  # noqa: BLE001
            skin_idx = None
    return trial_pet_avatar.PetAvatarCatalog(
        pets=(src or {}).get("dictionary") or {},
        manifest=manifest,
        skin_index=skin_idx,
        icon_root=assets_root,
        attr_dir=os.path.join(assets_root, "attr"),
        transform_skills=(src or {}).get("transform_skills") or {},
    )


IMPORT_RETRIES = 2          # 「代码有误」时重输的次数
IMPORT_REJECTED = "rejected"  # 单次导入：游戏判代码有误


def _build_deps(hwnd, target, out_dir, strategy, log, src, skip_import_sides=None,
                experiments=None, cultivation_strict=None, cache_dir=None,
                foreground=False, skip_bonus=False):
    """组装真实依赖；返回 `(runner.Deps, cleanup)`，`cleanup` 用于中止/异常收尾停抓包。

    `skip_import_sides` 是 `--debug-skip-import` 的侧列表：命中的那一侧用
    `wrap_skip_import` 包住真实导入函数（不点击、不输入，阵容保持游戏里现有的），
    `import_ok` 照常检查（3.4）。

    `cultivation_strict` 是养成切换是否用旧严格行为（None/False = 兜底，主人 2026-11-13）：
    兜底时界面态切不到只记警告并按「超完美」继续，严格模式下才抛 `CultivationError`。
    """
    clicker = (
        ui.Clicker(target, top=hwnd, foreground=True)
        if foreground
        else ui.Clicker(target, top=hwnd)
    )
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
        """导入一侧代码；游戏提示「代码有误」时回主界面重输，最多再试 IMPORT_RETRIES 次。

        2026-10-26 big-1b-ares：同一份代码第 1 场导入成功、第 2 场提示「代码有误」，
        是逐字输入偶发丢字，不是代码问题，所以只对这种失败重试。
        """
        for attempt in range(IMPORT_RETRIES + 1):
            result = _paste_import_once(side, code)
            if result != IMPORT_REJECTED:
                return result
            if attempt < IMPORT_RETRIES:
                log("游戏判代码有误（第 %d 次），回主界面重新输入" % (attempt + 1))
                if not goto_trial_setup():
                    return False
        return False

    def _paste_import_once(side, code):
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
            paste.import_code(clicker.refresh(), ui_trial.IMPORT_FIELD, code, strategy,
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
            return IMPORT_REJECTED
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

    if skip_bonus:
        apply_bonus = None
    else:
        bonus_ui = BonusUi(hwnd, clicker, _pause, log, trial_bonus.load_templates())

        def apply_bonus(side, names):
            return trial_bonus.apply_bonus(bonus_ui, side, names, log=log)

    cultivation_ui = CultivationUi(hwnd, clicker, _pause, log)

    def apply_cultivation(side, code, preset, scheme):
        return trial_cultivation.apply_cultivation(cultivation_ui, side, code, preset, scheme,
                                                   log=log, strict=bool(cultivation_strict))

    manual_select_ui = ManualSelectUi(hwnd, clicker, _pause, log)

    def apply_manual_select(side, items, exp_name=None, artifact=None):
        return trial_manual_select.apply_manual_select(
            manual_select_ui, side, items, exp_name=exp_name, artifact=artifact, log=log)

    auto_select_ui = AutoSelectUi(hwnd, clicker, _pause, log)
    catalog_holder = {"cat": None}

    def apply_auto_select(side, spec, code=None, exp_name=None):
        if catalog_holder["cat"] is None:
            catalog_holder["cat"] = _catalog_from_src(src, cache_dir=cache_dir)
        return trial_auto_select.apply_auto_select(
            auto_select_ui, side, spec, code=code,
            catalog=catalog_holder["cat"], exp_name=exp_name, log=log)

    deps = runner.Deps(
        clicker=clicker,
        paste_import=wrap_skip_import(paste_import, skip_import_sides, log),
        import_ok=import_ok,
        start_capture=start_capture,
        stop_capture=stop_capture,
        wait_state=lambda name, timeout: ui_trial.wait_for_state(
            hwnd, name, timeout=timeout, log=log)[0],
        goto_trial_setup=goto_trial_setup,
        discard_raw=discard_raw,
        parse=runner.default_parse,
        base_of=make_base_of(src),
        hero_hp=whiteboard_hero_hp(src),
        hero_skill_hp=hero_skill_hp(experiments, src),
        desktop_locked=system.desktop_locked,
        recover=lambda: ui_trial.recover_after_abort(hwnd, clicker, log=log),
        sleep=_pause,
        log=log,
        should_abort=ui.escape_pressed,
        apply_bonus=apply_bonus,
        apply_cultivation=apply_cultivation,
        apply_manual_select=apply_manual_select,
        apply_auto_select=apply_auto_select,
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
    try:
        batch = trial_manual_select.apply_cli_manual_select(
            batch, cli_specs=args.manual_select, every_run=args.manual_every_run)
    except ValueError as exc:
        _print_line("手动选择参数有误：%s" % exc)
        return 2
    try:
        batch = trial_auto_select.apply_cli_auto_select(
            batch, cli_specs=args.auto_select, every_run=args.auto_every_run)
    except (ValueError, trial_auto_select.AutoSelectError) as exc:
        _print_line("自动选技参数有误：%s" % exc)
        return 2
    skip_sides = list(args.debug_skip_import or [])
    if args.skip_battle and ui_trial.BATTLE_SKIP == ui_trial.PLACEHOLDER:
        # 跳过按钮坐标还没校准：直接拒绝启动，避免跑到一半才发现点不到
        _print_line("给了 --skip-battle，但 ui_trial.BATTLE_SKIP 还是占位坐标："
                    "请先在 tools/trial_auto/ui_trial.py 里填战斗中右下角「跳过」的坐标，再重跑。")
        return 2
    if args.skip_bonus:
        conflict = [
            exp.get("name") or "?"
            for exp in (batch.get("experiments") or [])
            if isinstance(exp, dict)
            and any((exp.get("bonus") or {}).get(side) for side in ("left", "right"))
        ]
        if conflict:
            _print_line("给了 --skip-bonus，但实验声明了 bonus 字段（%s）：两者冲突，请二选一。"
                        % "、".join(conflict))
            return 2
    strict = resolve_cultivation_strict(batch, args.cultivation_strict)
    batch["cultivation_strict"] = strict
    if args.dry_run or args.dry_run_resources:
        return _dry_run(batch, args.capture_stop, args.capture_seconds,
                        args.skip_battle, skip_sides,
                        cache_dir=_resolve_cache(args.cache),
                        require_resources=args.dry_run_resources,
                        cultivation_strict=strict,
                        allow_lone_summoners=args.allow_lone_summoners)
    _describe_batch(batch)
    for line in _mode_lines(args.capture_stop, args.capture_seconds, args.skip_battle):
        _print_line(line)
    # 调试开关进 manifest（3.4），与 strategy/resources_version 一样挂在 batch 上带进 runner
    batch["debug_skip_import"] = skip_sides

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
        paste_strategy = resolve_paste_strategy(args.strategy, hwnd=hwnd, target=target)
    except ValueError as exc:
        _print_line(str(exc))
        return 2
    for line in paste_strategy_lines(paste_strategy, args.strategy):
        _print_line(line)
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
    batch["strategy"] = paste_strategy

    # 2.1（2026-10-26 M2 前）：左阵代码里的皮肤编号——左阵用账号没拥有的皮肤会被静默拒绝，
    # 只有加载官方图鉴拿到本体映射后才能查；给 --allow-left-skins 时只警告、继续运行。
    base_of = make_base_of(src)
    skin_problems = left_skin_problems(batch.get("experiments"), base_of)
    if skin_problems:
        for line in left_skin_lines(skin_problems, allow_skins=args.allow_left_skins):
            _print_line(line)
        if not args.allow_left_skins:
            _print_line("已退出：请把左阵代码改成本体编号后重跑"
                        "（或用 --allow-left-skins 只告警继续）。")
            return 2

    res_code, res_lines = resource_precheck(
        batch, src, allow_lone_summoners=args.allow_lone_summoners)
    for line in res_lines:
        _print_line(line)
    if res_code:
        return res_code

    # 左阵本体拥有性：只提示、不阻塞，也不改变上面的资源预检返回值与退出码。
    owned_races, skin_only_map = _load_roster_ownership()
    for line in left_roster_lines(
            left_roster_problems(batch.get("experiments"), owned_races, skin_only_map)):
        _print_line(line)

    _print_line("请先关闭 Windows 自动锁屏，锁屏后工具会停批。")
    if not confirm_setup(batch, print_fn=_print_line, skip_import_sides=skip_sides,
                         cultivation_strict=strict):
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

    deps, cleanup = _build_deps(hwnd, target, args.out, paste_strategy, _print_line, src,
                               skip_import_sides=skip_sides,
                               experiments=batch.get("experiments"),
                               cultivation_strict=strict,
                               cache_dir=cache_dir,
                               foreground=args.foreground,
                               skip_bonus=args.skip_bonus)
    outcome = {"results": [], "stopped": False, "stop_reason": None, "unrun": []}
    interrupted = False
    system.keep_awake()
    try:
        outcome = runner.run_batch(batch, deps, args.out, keep_raw=args.keep_raw,
                                   capture_stop=args.capture_stop,
                                   capture_seconds=args.capture_seconds,
                                   skip_battle=args.skip_battle)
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
        ui_trial.recover_after_abort(hwnd, log=_print_line, foreground=args.foreground)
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
