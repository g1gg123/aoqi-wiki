# -*- coding: utf-8 -*-
"""单场编排与批跑（副作用全部依赖注入，便于用假依赖测试）。

修复规格（`docs/superpowers/specs/2026-10-25-精灵试用自动跑批修复-design.md`）之后：
一场「成功」的唯一依据是**战报核对通过**（`verify.py`）——抓包状态 found、恰好一场且
可选中、抓包完整、双方阵容/英雄技/白板开战生命都核对得上。任何失败都保留原始包；
`mismatch`/`whiteboard`/`lost`（退到大厅）立即停批，`other` 连续 2 场停批，ESC 立即停批。

单场流程：

1. 预检双方阵型代码（`precheck`）：非法直接判失败、**不进游戏**；
2. 回精灵试用摆阵界面 → 导入我方代码 → 导入对手代码（每步都校验导入成功）；
3. 开始 pktmon 抓包 → 点「开始战斗」→ 等进入战斗（等待失败即停）→ 等一个短窗口 → 停抓包；
4. `trial_replay.read_report` 解析 → 核对：通过才写产物、才删原始包；
5. 任何失败都保留原始包供排查。

真实副作用（点击、抓包、解析、睡眠、删除文件、导航）全部经 `Deps` 注入：
`run_batch.py` 组装真实实现，测试注入假的。`run_one` 不抛运行期异常（单场异常
会记成失败），`run_batch` 按 `batch.execution_order` 逐场隔离、按失败类型停批，
并写 `manifest.json`（含白板声明、手动设定、失败分类、未执行场次）。
"""
import datetime
import json
import os
import time

from . import auto_select as auto_select_mod
from . import batch as batch_mod
from . import manual_select as manual_select_mod
from . import precheck, ui_trial, verify as verify_mod
from .batch import DEFAULT_PORTS

# 各步骤的超时/窗口长度：M2 实测后再调（`BATTLE_CAPTURE_SECONDS` 取决于 br 下发时机）
TRIAL_SETUP_TIMEOUT = 20.0
BATTLE_ENTER_TIMEOUT = 20.0
BATTLE_CAPTURE_SECONDS = 3.0
# 停抓包的两种方式（2026-10-26 M2 实测战报下发时机用）：
# - `window`：进入战斗后等固定秒数（`capture_seconds`，缺省 `BATTLE_CAPTURE_SECONDS`）再停，行为与之前一致；
# - `battle_end`：进入战斗后一直等到「战斗结束」框再停，不管战报是开战就下发还是打完才下发。
CAPTURE_STOP_MODES = ("window", "battle_end")
CAPTURE_STOP_MODE = "window"
# battle_end 模式等「战斗结束」框的最长时间（秒）；超时即本场「其他失败」并保留原始包
BATTLE_END_TIMEOUT = 120.0
# 「其他失败」（等待超时、解析不到战报、多场、抓包不完整等）连续这么多场就停批
OTHER_FAILURE_LIMIT = 2


class Aborted(Exception):
    """用户按 ESC / 窗口等待超时之类的中止（真实依赖抛出，`run_batch` 收到后停批）。"""


def _resolve_capture(capture_stop, capture_seconds):
    """校验并归一停抓包参数，返回 `(模式, 实际用的窗口秒数或 None)`。

    `capture_stop` 必须是 `CAPTURE_STOP_MODES` 之一；`capture_seconds` 为 None 时用
    `BATTLE_CAPTURE_SECONDS`，给了就必须是正数（布尔不算）。参数不合法抛 `ValueError`
    （中文说明原因，`run_batch`/`run_one` 都靠它拦在开跑之前）。
    `battle_end` 模式不用固定窗口，秒数写 None（manifest 也这么记）。
    """
    if capture_stop not in CAPTURE_STOP_MODES:
        raise ValueError("停抓包方式 %r 不合法：只能是 %s"
                         % (capture_stop, "、".join(CAPTURE_STOP_MODES)))
    if capture_seconds is None:
        seconds = float(BATTLE_CAPTURE_SECONDS)
    else:
        if (isinstance(capture_seconds, bool)
                or not isinstance(capture_seconds, (int, float))
                or not capture_seconds > 0):
            raise ValueError("停抓包秒数 %r 不合法：必须是大于 0 的数字（秒）"
                             % (capture_seconds,))
        seconds = float(capture_seconds)
    return capture_stop, (seconds if capture_stop == "window" else None)


def _timestamp():
    """本地时间戳（ISO 8601，精确到秒）。"""
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def parse_status(parsed):
    """解析结果的总体状态。

    兼容两种约定：假依赖可以直接给顶层 `{"status": "found"}`；
    真实 `trial_replay.read_report` 的状态在 `inspection["status"]` 里
    （`read_report` 自己没有顶层 status）。
    """
    if not isinstance(parsed, dict):
        return "error"
    status = parsed.get("status")
    if status:
        return status
    inspection = parsed.get("inspection")
    if isinstance(inspection, dict) and inspection.get("status"):
        return inspection["status"]
    if parsed.get("error"):
        return "error"
    return "nothing"


def default_parse(name, data, ports):
    """默认解析实现：接 `trial_replay.read_report`，并补一个顶层 `status`。"""
    from aoqi_sim import trial_replay

    result = trial_replay.read_report(name, data, ports=tuple(ports))
    if isinstance(result, dict):
        result = dict(result)
        result["status"] = parse_status(result)
    return result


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


def _log_of(deps):
    return _maybe_dep(deps, "log") or print


class Deps(object):
    """单场编排的依赖容器（全部字段是调用方注入的副作用实现）。

    必需：
    - `clicker`：对象，要有 `click(x, y)`（后台点击 CEF 窗口）；
    - `paste_import(side, code)`：把该侧代码填进导入框并点确认，返回是否执行成功；
      `side` 取 `"left"`（我方）/`"right"`（对手）；
    - `import_ok()`：校验导入成功（界面状态），返回 bool；
    - `start_capture(ports)`：开始抓包，返回原始包（pcapng）路径；
    - `stop_capture()`：停止抓包，返回 pcapng 原始字节；
    - `wait_state(name, timeout)`：等界面进入状态，返回 bool；
    - `goto_trial_setup()`：执行「回精灵试用摆阵初始态」的导航动作，返回是否执行成功
      （**是否真的到位**由紧随其后的 `wait_state(STATE_TRIAL_SETUP)` 确认）；
    - `discard_raw(path)`：删除原始包（成功场用）；
    - `base_of(race_id)`：raceId → 本体 raceId（核对皮肤/本体用；启动时加载官方图鉴）；
    - `parse(name, data, ports)`：解析抓包；缺省接 `trial_replay.read_report`。

    可选：
    - `clock()`：墙钟秒数（缺省 `time.time`；与 pcapng 包时间戳同一时钟，本机 UTC 纪元秒）。
      单场计时（`timing`）用它，M2 校准抓包窗口时与 `br_timing.py` 的到达时间对账；
    - `desktop_locked()`：桌面是否已锁定（缺省视为未锁定）；
    - `recover()`：停批后的清场（回安全界面），返回是否已清场；
    - `sleep(seconds)`：可被 ESC 中止的等待（缺省 `time.sleep`）；
    - `log(msg)`：日志（缺省 `print`）；
    - `should_abort()`：是否已按 ESC（缺省视为 False）；
    - `apply_bonus(side, names)`：把该侧「特殊加成」设成恰好 `names` 并读回核对，返回报告
      dict，设不好抛异常（真实实现见 `bonus.apply_bonus`）。实验声明了非空加成而没注入时
      本场失败；没声明加成时缺省视为不检查（只为兼容旧调用方，真实跑批总会注入）。
    - `apply_cultivation(side, code, preset, scheme)`：把该侧每只精灵的养成切成指定页签，
      返回报告 dict，设不好抛异常（真实实现见 `cultivation.apply_cultivation`）。实验声明了
      非 None 的养成而没注入时本场失败；没声明时缺省视为不切换。兜底（默认开启）由真实实现
      自己处理：界面态切不到时它记警告并按「超完美」继续，返回的报告带 `fallback_slots`。
    - `apply_manual_select(side, items, exp_name=None, artifact=None)`：导入代码后暂停，
      打开该侧布阵页并提示用户手动选择契约兽/元能技/幻元技，返回报告 dict（用户输 `q`
      取消时返回 `{"aborted": True, ...}`）。实验声明了非空 `manual_select` 而没注入时
      本场失败；没声明时缺省视为不暂停。
    - `apply_auto_select(side, spec, code=None, exp_name=None)`：导入代码后自动打开
      该侧布阵页，按阵型代码或显式规则自动识别并点击 契约兽/元能技/幻元技，返回选中计数
      报告 dict。实验声明了非空 `auto_select` 而没注入时本场失败；没声明时跳过。
    - `hero_hp(fighters)`：按战报阵营算官方「超级英雄生命定值」
      （`{team_id: 生命值}`，真实实现见 `run_batch.whiteboard_hero_hp`）。缺省不注入
      = 白板开战生命只核声明值本身（旧口径）。
    - `hero_skill_hp(exp)`：按该场代码里声明的英雄技原文算「生命值提升 N 点」的属性加成
      （`{"left": N, "right": M}`，真实实现见 `run_batch.hero_skill_hp`）。同阵白板也吃
      这份加成（2026-11-04 B1：7266 英雄技 307266 生命 +50000）。缺省不注入 = 不计。
    """

    def __init__(self, clicker=None, paste_import=None, import_ok=None,
                 start_capture=None, stop_capture=None, wait_state=None,
                 goto_trial_setup=None, discard_raw=None, parse=None,
                 base_of=None, desktop_locked=None, recover=None,
                 sleep=None, log=None, should_abort=None, apply_bonus=None,
                 clock=None, apply_cultivation=None, hero_hp=None,
                 hero_skill_hp=None, apply_manual_select=None, apply_auto_select=None):
        self.clicker = clicker
        self.paste_import = paste_import
        self.import_ok = import_ok
        self.start_capture = start_capture
        self.stop_capture = stop_capture
        self.wait_state = wait_state
        self.goto_trial_setup = goto_trial_setup
        self.discard_raw = discard_raw
        self.parse = parse or default_parse
        self.base_of = base_of
        self.desktop_locked = desktop_locked
        self.recover = recover
        self.sleep = sleep or time.sleep
        self.log = log or print
        self.should_abort = should_abort
        self.apply_bonus = apply_bonus
        self.clock = clock or time.time
        self.apply_cultivation = apply_cultivation
        self.apply_manual_select = apply_manual_select
        self.apply_auto_select = apply_auto_select
        # 白板开战生命的官方「超级英雄生命定值」解析器（`callable(fighters) -> {team: 定值}`）：
        # 同阵有 7580 时天觉技英雄部分的「己阵精灵增加生命 N 点」会加在白板上（2026-10-30）
        self.hero_hp = hero_hp
        self.hero_skill_hp = hero_skill_hp


# ---------------------------------------------------------------- 落盘
def _write_json(path, obj):
    """写 JSON（UTF-8、保留中文、缩进 2，写临时文件再替换，失败不覆盖旧结果）。"""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    temp = path + ".tmp"
    try:
        with open(temp, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(obj, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass


def _artifact_name(exp_name, index, repeat):
    """产物名：只跑一场就用实验名；repeat > 1 时加序号。"""
    if repeat <= 1:
        return exp_name
    return "%s-%d" % (exp_name, index)


def _failure_reason(parsed, status):
    """把解析失败的原因拼成中文（尽量带上 read_report 的 error / inspection 状态）。"""
    parts = ["没有找到战报（status=%s）" % status]
    if isinstance(parsed, dict):
        error = parsed.get("error")
        if error:
            parts.append(str(error))
        inspection = parsed.get("inspection")
        if isinstance(inspection, dict):
            for key in ("status", "reason", "error"):
                value = inspection.get(key)
                if value and str(value) != status:
                    parts.append("inspection.%s=%s" % (key, value))
                    break
    return "：".join(parts)


def _success_check(parsed, exp, deps, whiteboard):
    """按修复规格 4.2 判定本场是否成功。

    返回 `(failure_kind, reason, verify, orientation)`：成功时 `failure_kind` 为 None。
    """
    status = parse_status(parsed)
    if status != "found":
        return "other", _failure_reason(parsed, status), None, None
    inspection = parsed.get("inspection") if isinstance(parsed, dict) else None
    if not isinstance(inspection, dict):
        return "other", "解析结果缺少 inspection（status=found），不能当作找到战报", None, None
    battles = parsed.get("battles")
    if not isinstance(battles, list) or len(battles) != 1:
        count = len(battles) if isinstance(battles, list) else 0
        return "other", ("抓到的战报不是恰好一场（实际 %d 场），不能当作成功" % count), None, None
    if not battles[0].get("selectable"):
        reason = battles[0].get("reason") or "战报缺少初始单位或行动记录"
        return "other", ("战报不可用：%s" % reason), None, None
    if inspection.get("capture_complete") is False:
        return "other", "抓包不完整（capture_complete 为 false），不能当作成功", None, None
    reported = inspection.get("battles") or []
    battle = reported[0] if reported else None
    if not isinstance(battle, dict):
        # 解析层面的问题，不是阵容错配：按「其他失败」计，不立即停批
        return "other", "检查结果里没有可核对的战报对象", None, None
    try:
        base_of = _dep(deps, "base_of")
        skill_hp = _maybe_dep(deps, "hero_skill_hp")
        if callable(skill_hp):
            try:
                skill_hp = skill_hp(exp)
            except Exception:  # noqa: BLE001 解析失败按「不计」处理，不能让核对崩
                skill_hp = None
        else:
            skill_hp = None
        manual_contract_sides = tuple(
            side for side in ("left", "right")
            if manual_select_mod.has_manual_contract(exp.get("manual_select"), side)
            or auto_select_mod.has_explicit_auto_contract(exp.get("auto_select"), side)
        )
        verified = verify_mod.verify_battle(battle, exp.get("left_code"), exp.get("right_code"),
                                            base_of, whiteboard=whiteboard,
                                            hero_hp=_maybe_dep(deps, "hero_hp"),
                                            hero_skill_hp=skill_hp,
                                            manual_contract_sides=manual_contract_sides)
    except Exception as exc:  # noqa: BLE001 核对本身崩了也只能算本场失败，不能当成功
        return "other", "战报核对异常：%s: %s" % (type(exc).__name__, exc), None, None
    if not verified.get("ok"):
        kind = verified.get("kind") or "mismatch"
        problems = verified.get("problems") or ["战报核对不通过"]
        return kind, "战报核对不通过（%s）：%s" % (kind, "；".join(problems)), \
            verified, verified.get("orientation")
    return None, None, verified, verified.get("orientation")


# ---------------------------------------------------------------- 单场
def _click_skip(deps, artifact, log, mark):
    """点一次战斗中的「跳过」（可选功能，3.3）。

    点击失败只记日志、不判本场失败；成功才记 `timing.skip_clicked`
    （点完那一刻的墙钟秒数，与 pcapng 时间戳对账用）。
    """
    try:
        _dep(deps, "clicker").click(*ui_trial.BATTLE_SKIP)
    except (Aborted, ui_trial.LeftTrial):
        # ESC 中止与退到大厅照常上抛，交给 _run_single 的收尾（停抓包、停批）
        raise
    except Exception as exc:  # noqa: BLE001 跳过是可选功能，点不动不影响本场判定
        log("[%s] 点战斗中的「跳过」失败（不影响本场判定）：%s" % (artifact, exc))
        return
    mark("skip_clicked")
    log("[%s] 已点战斗中的「跳过」" % artifact)


def _skip_import_sides_for_repeat(exp, index, manual_done, auto_done):
    """重复场次决定哪一侧跳过重导（以保留已选好的契约兽/元能技/幻元技）。"""
    if index <= 1:
        return ()
    declared_manual = exp.get("manual_select") or {}
    declared_auto = exp.get("auto_select") or {}
    manual_every = bool(exp.get("manual_select_every_run"))
    auto_every = bool(exp.get("auto_select_every_run"))
    skip = []
    for side in ("left", "right"):
        if manual_every and declared_manual.get(side):
            continue
        if auto_every and (declared_auto.get(side) or {}).get("items"):
            continue
        if side in (manual_done or ()) or side in (auto_done or ()):
            skip.append(side)
    return tuple(skip)


def _run_single(exp, ports, deps, out_dir, artifact, index, keep_raw, whiteboard=None,
                capture_stop=CAPTURE_STOP_MODE, capture_seconds=None, skip_battle=False,
                cultivation_scheme=None, skip_import_sides=None, manual_done_sides=None,
                auto_done_sides=None):
    """跑一场；返回该场结果 dict（不抛运行期异常，异常记进 reason）。

    `whiteboard` 是批次声明的白板设定（没有白板时 None）；只有核对通过才算成功。

    `capture_stop`/`capture_seconds` 是停抓包方式与实际窗口秒数（3.2，已经过
    `_resolve_capture` 校验）；`skip_battle` 是战斗中是否点「跳过」（3.3）；
    `cultivation_scheme` 是切养成用的方案号（缺省 `batch.DEFAULT_CULTIVATION_SCHEME`）；
    `skip_import_sides` 是重复场沿用已手选阵型时跳过重导的侧；`manual_done_sides`
    记录本实验已完成导入后手选的侧（`set`，由 `run_one`/`run_batch` 跨重复场传递）。
    结果的 `timing` 用注入的 `clock()` 记走到各步时的墙钟秒数；没走到的键不写，
    失败场只带已记录的部分。
    """
    log = _log_of(deps)
    clock = _maybe_dep(deps, "clock") or time.time
    started_at = _timestamp()
    out_path = os.path.join(out_dir, artifact + ".json")
    result = {
        "experiment": exp.get("name"),
        "index": index,
        "name": artifact,
        "status": "failed",
        "failure_kind": "other",
        "file": None,
        "reason": None,
        "raw": None,
        "raw_kept": False,
        "battles": 0,
        "aborted": False,
        "verify": None,
        "orientation": None,
        "bonus": None,
        "cultivation": None,
        "manual_select": None,
        "auto_select": None,
        "timing": {},
        "started_at": started_at,
        "finished_at": None,
    }
    raw_path = None
    capture_running = False

    def mark(key):
        """记一个计时点（走到哪记到哪，没走到的不写）。"""
        result["timing"][key] = clock()

    def fail(kind, reason):
        """记本场失败：保留原始包（抓过包的话），返回结果。"""
        result["failure_kind"] = kind
        result["reason"] = reason
        result["raw"] = raw_path
        result["raw_kept"] = bool(raw_path)
        log("[%s] 失败（%s）：%s" % (artifact, kind, reason))
        return result

    try:
        # 1. 回精灵试用摆阵界面：先做导航（若注入了导航依赖），再等状态确认到位
        goto = _maybe_dep(deps, "goto_trial_setup")
        if goto is not None and not goto():
            return fail("other", "没能回到精灵试用摆阵初始态（导航动作执行失败）")
        if not _dep(deps, "wait_state")(ui_trial.STATE_TRIAL_SETUP, TRIAL_SETUP_TIMEOUT):
            return fail("other", "没能确认精灵试用摆阵初始态（wait_state 超时）")
        mark("setup_ok")
        log("[%s] 已回到摆阵界面，开始导入阵型代码" % artifact)

        # 2. 导入我方 / 对手代码；任一失败都不开打、不抓包
        skip_sides = set(skip_import_sides or ())
        for side, label, code in (("left", "我方", exp.get("left_code")),
                                  ("right", "对手", exp.get("right_code"))):
            if side in skip_sides:
                log("[%s] 沿用本实验已手选的%s阵型（跳过重新导入）" % (artifact, label))
                continue
            if not _dep(deps, "paste_import")(side, code):
                return fail("other", "导入%s代码失败：粘贴或确认没有执行成功" % label)
            if not _dep(deps, "import_ok")():
                return fail("other", "导入%s代码失败：界面校验未通过"
                                     "（阵型区没有填充或弹出了导入失败提示）" % label)
            log("[%s] %s代码导入完成" % (artifact, label))

        # 2a-auto. 导入阵型代码后，自动识别并点击 契约兽 / 元能技 / 幻元技
        declared_auto = exp.get("auto_select") or {}
        auto_every_run = bool(exp.get("auto_select_every_run"))
        done_auto = auto_done_sides if isinstance(auto_done_sides, set) else set()
        pending_auto = [
            (side, declared_auto.get(side))
            for side in ("left", "right")
            if (declared_auto.get(side) or {}).get("items")
            and (auto_every_run or side not in done_auto)
        ]
        if pending_auto:
            apply_auto_select = _maybe_dep(deps, "apply_auto_select")
            if apply_auto_select is None:
                return fail("other", "实验声明了自动选技，但没有注入 apply_auto_select，无法自动选择")
            auto_reports = {}
            for side, spec in pending_auto:
                label = "我方" if side == "left" else "对手"
                try:
                    report = apply_auto_select(side, spec, code=exp.get("%s_code" % side),
                                               exp_name=exp.get("name"))
                except (Aborted, ui_trial.LeftTrial):
                    raise
                except Exception as exc:  # noqa: BLE001 自动选技失败就不开打
                    return fail("other", "%s自动选技失败：%s" % (label, exc))
                auto_reports[side] = report
                done_auto.add(side)
                log("[%s] %s自动选技已完成：%s" % (artifact, label, report))
            result["auto_select"] = auto_reports
            mark("auto_selected")
            if not _dep(deps, "wait_state")(ui_trial.STATE_TRIAL_SETUP, TRIAL_SETUP_TIMEOUT):
                return fail("other", "自动选技完成后没能回到摆阵主界面（wait_state 超时）")

        # 2a. 按实验声明在导入阵型代码后暂停，由用户手动选择契约兽 / 元能技 / 幻元技
        declared_manual = exp.get("manual_select") or {}
        every_run = bool(exp.get("manual_select_every_run"))
        done_sides = manual_done_sides if isinstance(manual_done_sides, set) else set()
        pending_manual = [
            (side, list(declared_manual.get(side) or []))
            for side in ("left", "right")
            if declared_manual.get(side) and (every_run or side not in done_sides)
        ]
        if pending_manual:
            apply_manual_select = _maybe_dep(deps, "apply_manual_select")
            if apply_manual_select is None:
                return fail("other", "实验声明了导入后手动选择，但没有注入 apply_manual_select，无法暂停选择")
            manual_reports = {}
            for side, items in pending_manual:
                label = "我方" if side == "left" else "对手"
                try:
                    report = apply_manual_select(side, items, exp_name=exp.get("name"),
                                                 artifact=artifact)
                except (Aborted, ui_trial.LeftTrial):
                    raise
                except Exception as exc:  # noqa: BLE001 手选阶段失败就不开打
                    return fail("other", "%s导入后手动选择失败：%s" % (label, exc))
                if isinstance(report, dict) and report.get("aborted"):
                    result["aborted"] = True
                    result["failure_kind"] = "aborted"
                    result["reason"] = "已中止：在导入后手动选择阶段取消"
                    result["raw"] = raw_path
                    result["raw_kept"] = bool(raw_path)
                    log("[%s] 已中止：在导入后手动选择阶段取消" % artifact)
                    return result
                manual_reports[side] = report
                done_sides.add(side)
                log("[%s] %s手动选择已完成：%s"
                    % (artifact, label, manual_select_mod.format_items(items)))
            result["manual_select"] = manual_reports
            mark("manual_selected")
            if not _dep(deps, "wait_state")(ui_trial.STATE_TRIAL_SETUP, TRIAL_SETUP_TIMEOUT):
                return fail("other", "手动选择完成后没能回到摆阵主界面（wait_state 超时）")

        # 2b. 按实验声明把每只精灵的养成切成指定页签（2026-10-26）：试用精灵的养成不固定，
        # 生命与模板 3 一样，按开战生命识别不出来，必须开打前显式切并读像素核对。
        # 次序：两侧代码都导入完成之后、设「特殊加成」之前。
        declared_cultivation = exp.get("cultivation") or {}
        apply_cultivation = _maybe_dep(deps, "apply_cultivation")
        declared_sides = [side for side in ("left", "right")
                          if declared_cultivation.get(side)]
        if declared_sides and apply_cultivation is None:
            return fail("other", "实验声明了养成方案，但没有注入 apply_cultivation，无法设置")
        if declared_sides:
            scheme = (cultivation_scheme if cultivation_scheme is not None
                      else batch_mod.DEFAULT_CULTIVATION_SCHEME)
            reports = {}
            for side, label in (("left", "我方"), ("right", "对手")):
                preset = declared_cultivation.get(side)
                if not preset:
                    continue
                try:
                    reports[side] = apply_cultivation(side, exp.get("%s_code" % side),
                                                      preset, scheme)
                except (Aborted, ui_trial.LeftTrial):
                    raise
                except Exception as exc:  # noqa: BLE001 设不好就不开打
                    return fail("other", "设置%s养成方案失败：%s" % (label, exc))
                fallback = (reports[side].get("fallback")
                            if isinstance(reports[side], dict) else False)
                log("[%s] %s养成方案已设置：%s（方案 %d）%s"
                    % (artifact, label, preset, scheme,
                       "——切不到的那几格已按「超完美」留痕继续（明细见清单 "
                       "cultivation_fallbacks）" if fallback else ""))
            result["cultivation"] = reports
            if not _dep(deps, "wait_state")(ui_trial.STATE_TRIAL_SETUP, TRIAL_SETUP_TIMEOUT):
                return fail("other", "设置养成方案后没能回到摆阵主界面（wait_state 超时）")

        # 2c. 按实验声明设好左右阵「特殊加成」并逐项核对（导入代码不带加成，战报也看不出）
        declared = exp.get("bonus") or {}
        apply_bonus = _maybe_dep(deps, "apply_bonus")
        if apply_bonus is None:
            if any(declared.get(side) for side in ("left", "right")):
                return fail("other", "实验声明了特殊加成，但没有注入 apply_bonus，无法设置")
        else:
            reports = {}
            for side, label in (("left", "我方"), ("right", "对手")):
                names = list(declared.get(side) or [])
                try:
                    reports[side] = apply_bonus(side, names)
                except (Aborted, ui_trial.LeftTrial):
                    raise
                except Exception as exc:  # noqa: BLE001 设不好就不开打
                    return fail("other", "设置%s特殊加成失败：%s" % (label, exc))
                log("[%s] %s特殊加成已核对：%s" % (artifact, label, "、".join(names) or "无"))
            result["bonus"] = reports
            if not _dep(deps, "wait_state")(ui_trial.STATE_TRIAL_SETUP, TRIAL_SETUP_TIMEOUT):
                return fail("other", "设置特殊加成后没能回到摆阵主界面（wait_state 超时）")
        mark("imported")

        # 3. 抓包 → 点开始战斗 → 等进入战斗 →（按停抓包方式）停抓包
        raw_path = _dep(deps, "start_capture")(ports)
        capture_running = True
        mark("capture_started")
        _dep(deps, "clicker").click(*ui_trial.START_BATTLE)
        mark("battle_clicked")
        if not _dep(deps, "wait_state")(ui_trial.STATE_BATTLE_RUNNING, BATTLE_ENTER_TIMEOUT):
            # 修复规格 2026-10-25 之后：等待失败即停（先停抓包、保留原始包），不再继续等抓包窗口
            try:
                _dep(deps, "stop_capture")()
            except Exception as stop_exc:  # noqa: BLE001 收尾失败不覆盖原失败原因
                log("[%s] 收尾停抓包失败：%s" % (artifact, stop_exc))
            else:
                mark("capture_stopped")
            capture_running = False
            return fail("other", "没能确认进入战斗（wait_state 超时），本场不作数")
        mark("battle_entered")

        if capture_stop == "battle_end":
            # battle_end 模式（2026-10-26）：进入战斗后立即点跳过，再等「战斗结束」框，最后停抓包；
            # 这样不管战报是开战就下发还是打完才下发都抓得到，又不用等动画播完。
            if skip_battle:
                _click_skip(deps, artifact, log, mark)
            if not _dep(deps, "wait_state")(ui_trial.STATE_BATTLE_END, BATTLE_END_TIMEOUT):
                # 超时：先停抓包（收尾失败只记日志），本场按「其他失败」计，原始包保留
                try:
                    _dep(deps, "stop_capture")()
                except Exception as stop_exc:  # noqa: BLE001 收尾失败不覆盖原失败原因
                    log("[%s] 收尾停抓包失败：%s" % (artifact, stop_exc))
                else:
                    mark("capture_stopped")
                capture_running = False
                return fail("other", "没能等到战斗结束框（wait_state 超时），本场不作数")
            mark("battle_ended")
            data = _dep(deps, "stop_capture")()
            capture_running = False
            mark("capture_stopped")
        else:
            # window 模式（默认，行为与之前一致）：进入战斗后等固定秒数再停抓包
            _dep(deps, "sleep")(capture_seconds if capture_seconds is not None
                                else BATTLE_CAPTURE_SECONDS)
            data = _dep(deps, "stop_capture")()
            capture_running = False
            mark("capture_stopped")
            if skip_battle:
                # window 模式：停抓包之后再点一次跳过（用户 2026-10-26 口径）
                _click_skip(deps, artifact, log, mark)

        # 4. 解析 + 战报核对（成功判定的唯一依据）
        parsed = _dep(deps, "parse")(exp.get("name"), data, ports)
        kind, reason, verified, orientation = _success_check(parsed, exp, deps, whiteboard)
        if isinstance(parsed, dict):
            result["battles"] = len(parsed.get("battles") or [])
        result["verify"] = verified
        result["orientation"] = orientation
        if kind is not None:
            return fail(kind, reason)

        # 5. 核对通过：写产物、删原始包（先删包再置 found，避免「成功但异常」）
        _write_json(out_path, parsed["inspection"])
        if raw_path:
            if keep_raw:
                result["raw"] = raw_path
                result["raw_kept"] = True
            else:
                try:
                    _dep(deps, "discard_raw")(raw_path)
                except Exception as exc:  # noqa: BLE001 删包失败不影响战报可用性
                    log("[%s] 警告：删除原始包失败（%s）：%s" % (artifact, raw_path, exc))
                    result["raw"] = raw_path
                    result["raw_kept"] = True
        result["status"] = "found"
        result["failure_kind"] = None
        result["file"] = out_path
        log("[%s] 战报核对通过，已写入 %s" % (artifact, out_path))
    except Aborted as exc:
        result["aborted"] = True
        result["failure_kind"] = "aborted"
        result["reason"] = "已中止：%s" % exc
        result["raw"] = raw_path
        result["raw_kept"] = bool(raw_path)
        log("[%s] 已中止：%s" % (artifact, exc))
        if capture_running:
            try:
                _dep(deps, "stop_capture")()
            except Exception as stop_exc:  # noqa: BLE001 收尾失败不覆盖原异常
                log("[%s] 收尾停抓包失败：%s" % (artifact, stop_exc))
            else:
                mark("capture_stopped")
    except ui_trial.LeftTrial as exc:
        # 界面退到大厅：不做大厅路径，立即停批（M0 用户决定 2026-10-26）
        result["failure_kind"] = "lost"
        result["reason"] = str(exc)
        result["raw"] = raw_path
        result["raw_kept"] = bool(raw_path)
        log("[%s] %s" % (artifact, exc))
        if capture_running:
            try:
                _dep(deps, "stop_capture")()
            except Exception as stop_exc:  # noqa: BLE001 收尾失败不覆盖原异常
                log("[%s] 收尾停抓包失败：%s" % (artifact, stop_exc))
            else:
                mark("capture_stopped")
    except Exception as exc:  # noqa: BLE001 单场异常只记录，交给 run_batch 继续/停批
        result["failure_kind"] = "other"
        result["reason"] = "运行异常：%s: %s" % (type(exc).__name__, exc)
        result["raw"] = raw_path
        result["raw_kept"] = bool(raw_path)
        log("[%s] 运行异常：%s: %s" % (artifact, type(exc).__name__, exc))
        if capture_running:
            try:
                _dep(deps, "stop_capture")()
            except Exception as stop_exc:  # noqa: BLE001 收尾失败不覆盖原异常
                log("[%s] 收尾停抓包失败：%s" % (artifact, stop_exc))
            else:
                mark("capture_stopped")
    finally:
        result["finished_at"] = _timestamp()
    return result


# ---------------------------------------------------------------- 一条实验（含 repeat）
def run_one(exp, ports, deps, out_dir, keep_raw=False, whiteboard=None,
            capture_stop=CAPTURE_STOP_MODE, capture_seconds=None, skip_battle=False,
            cultivation_scheme=None):
    """跑一条实验（`repeat` 场），返回汇总结果 dict。

    返回字段：`name` / `left_code` / `right_code` / `note` / `repeat` / `status`
    （全部场次都核对通过才算 found）/ `failure_kind`（首个失败场的类型）/ `verify` /
    `orientation` / `reason`（首个失败原因）/ `file`（单场产物）/ `files`（全部产物）/
    `raw`（保留下来的原始包）/ `runs`（逐场明细，每场带自己的 `timing`）/
    `started_at` / `finished_at`。

    `capture_stop`/`capture_seconds` 是停抓包方式与窗口秒数（3.2，不合法抛 `ValueError`）；
    `skip_battle` 是战斗中是否点「跳过」（3.3）；`cultivation_scheme` 是切养成用的方案号
    （缺省用批次的 `cultivation_scheme`，再缺省 6）。代码预检不通过时不进游戏、不调用任何依赖。
    """
    capture_stop, capture_seconds = _resolve_capture(capture_stop, capture_seconds)
    log = _log_of(deps)
    repeat = exp.get("repeat", 1)
    if isinstance(repeat, bool) or not isinstance(repeat, int) or repeat <= 0:
        log("警告：实验 %r 的 repeat=%r 不合法，按 1 场处理" % (exp.get("name"), repeat))
        repeat = 1
    started_at = _timestamp()
    summary = {
        "name": exp.get("name"),
        "left_code": exp.get("left_code"),
        "right_code": exp.get("right_code"),
        "note": exp.get("note", ""),
        "repeat": repeat,
        "bonus": exp.get("bonus"),
        "cultivation": exp.get("cultivation"),
        "status": "failed",
        "failure_kind": None,
        "verify": None,
        "orientation": None,
        "reason": None,
        "file": None,
        "files": [],
        "raw": [],
        "raw_kept": False,
        "aborted": False,
        "runs": [],
        "started_at": started_at,
        "finished_at": None,
    }

    # 1. 预检：非法代码直接失败，不进游戏
    checked = precheck.precheck_experiment(exp)
    summary["precheck"] = checked
    if not checked["ok"]:
        summary["failure_kind"] = "other"
        summary["reason"] = "代码非法：" + "；".join(checked["errors"])
        summary["finished_at"] = _timestamp()
        log("[%s] 预检不通过：%s" % (summary["name"], summary["reason"]))
        return summary

    manual_done_sides = set()
    auto_done_sides = set()
    # 2..5 逐场跑，单场异常隔离；按 ESC 立即停止剩余场次
    for index in range(1, repeat + 1):
        should_abort = _maybe_dep(deps, "should_abort")
        if should_abort is not None and should_abort():
            summary["aborted"] = True
            log("[%s] 检测到 ESC：第 %d 场起不再运行" % (summary["name"], index))
            break
        artifact = _artifact_name(summary["name"], index, repeat)
        skip_sides = _skip_import_sides_for_repeat(exp, index, manual_done_sides, auto_done_sides)
        run = _run_single(exp, ports, deps, out_dir, artifact, index, keep_raw, whiteboard,
                          capture_stop=capture_stop, capture_seconds=capture_seconds,
                          skip_battle=skip_battle, cultivation_scheme=cultivation_scheme,
                          skip_import_sides=skip_sides, manual_done_sides=manual_done_sides,
                          auto_done_sides=auto_done_sides)
        summary["runs"].append(run)
        if run.get("aborted"):
            summary["aborted"] = True
            log("[%s] 第 %d 场被 ESC 中止，剩余场次不再运行" % (summary["name"], index))
            break

    summary["files"] = [run["file"] for run in summary["runs"] if run.get("file")]
    summary["file"] = summary["files"][0] if len(summary["files"]) == 1 else None
    summary["raw"] = [run["raw"] for run in summary["runs"] if run.get("raw")]
    summary["raw_kept"] = bool(summary["raw"])
    failed = [run for run in summary["runs"] if run.get("status") != "found"]
    summary["status"] = "found" if (not failed and not summary["aborted"]) else "failed"
    if failed:
        summary["failure_kind"] = failed[0].get("failure_kind")
        summary["verify"] = failed[0].get("verify")
        summary["orientation"] = failed[0].get("orientation")
        summary["reason"] = failed[0].get("reason")
    if summary["aborted"] and not summary["reason"]:
        unfinished = repeat - len(summary["runs"])
        summary["failure_kind"] = "aborted"
        summary["reason"] = "已中止：检测到 ESC（剩 %d 场未运行）" % unfinished
    summary["finished_at"] = _timestamp()
    return summary


# ---------------------------------------------------------------- 批跑
def _base_run(exp, artifact, index):
    """一条「没进游戏」的场次记录骨架（预检失败 / 外层异常用）。"""
    stamp = _timestamp()
    return {
        "experiment": exp.get("name") if isinstance(exp, dict) else None,
        "index": index,
        "name": artifact,
        "status": "failed",
        "failure_kind": "other",
        "file": None,
        "reason": None,
        "raw": None,
        "raw_kept": False,
        "battles": 0,
        "aborted": False,
        "verify": None,
        "orientation": None,
        # 没进游戏的场次没有计时点，但字段保留成空字典，清单结构统一（3.1）
        "timing": {},
        "started_at": stamp,
        "finished_at": stamp,
    }


def _precheck_run(exp, artifact, index, checked):
    """代码预检不合法：整条实验都不进游戏，本场记失败（不计入连续「其他失败」）。"""
    run = _base_run(exp, artifact, index)
    run["reason"] = "代码非法：" + "；".join(checked.get("errors") or [])
    run["precheck"] = checked
    return run


def _exception_run(exp, artifact, index, exc):
    """`_run_single` 自己抛异常时的场次记录（正常流程不会走到这里）。"""
    run = _base_run(exp, artifact, index)
    run["reason"] = "运行异常：%s: %s" % (type(exc).__name__, exc)
    return run


def _experiment_entries(experiments, results, unrun, prechecks):
    """manifest 的逐实验条目（`runs` 是逐场明细，失败分类/核对结果都在里面）。"""
    entries = []
    for exp in experiments:
        if not isinstance(exp, dict):
            continue
        name = exp.get("name")
        exp_runs = [run for run in results if run.get("experiment") == name]
        exp_unrun = [item for item in unrun if item.get("name") == name]
        if exp_runs and not exp_unrun:
            status = "found" if all(run.get("status") == "found" for run in exp_runs) else "failed"
        elif exp_runs:
            status = "failed"
        else:
            status = "unrun"
        failure = next((run for run in exp_runs if run.get("status") != "found"), None)
        files = [run["file"] for run in exp_runs if run.get("file")]
        raws = [run["raw"] for run in exp_runs if run.get("raw")]
        entries.append({
            "name": name,
            "left_code": exp.get("left_code"),
            "right_code": exp.get("right_code"),
            "note": exp.get("note", ""),
            "repeat": exp.get("repeat", 1),
            "cultivation": exp.get("cultivation"),
            "manual_select": exp.get("manual_select"),
            "auto_select": exp.get("auto_select"),
            "status": status,
            "status_text": {"found": "成功", "failed": "失败", "unrun": "未执行"}[status],
            "failure_kind": failure.get("failure_kind") if failure else None,
            "file": files[0] if len(files) == 1 else None,
            "files": files,
            "raw": raws,
            "raw_kept": bool(raws),
            "reason": failure.get("reason") if failure else None,
            "aborted": any(run.get("aborted") for run in exp_runs),
            "precheck": prechecks.get(name),
            "started_at": exp_runs[0].get("started_at") if exp_runs else None,
            "finished_at": exp_runs[-1].get("finished_at") if exp_runs else None,
            "unrun": exp_unrun,
            "runs": exp_runs,
        })
    return entries


def cultivation_fallbacks(results):
    """汇总逐场结果里的养成兜底留痕：`[{"run","experiment","side","slot","step","warning"}]`。

    取自每场结果的 `cultivation`（各侧 `apply_cultivation` 的报告）里的 `fallback_slots`，
    写进 manifest，事后能追溯每一处兜底是「哪一场、哪一侧、哪一格、哪一步、读到的像素判定」。
    """
    entries = []
    for run in results or []:
        if not isinstance(run, dict):
            continue
        reports = run.get("cultivation")
        if not isinstance(reports, dict):
            continue
        for side in ("left", "right"):
            report = reports.get(side)
            if not isinstance(report, dict) or not report.get("fallback"):
                continue
            for item in report.get("fallback_slots") or []:
                if not isinstance(item, dict):
                    continue
                entries.append({"run": run.get("name"),
                                "experiment": run.get("experiment"),
                                "side": side,
                                "slot": item.get("slot"),
                                "step": item.get("step"),
                                "warning": item.get("warning")})
    return entries


def _write_manifest(out_dir, batch, ports, created_at, experiments, results, stopped,
                    stop_reason, unrun, prechecks=None, recovered=None,
                    capture_stop=CAPTURE_STOP_MODE, capture_seconds=None, skip_battle=False):
    """写 `manifest.json`（每场结束都落一次，中途中止也能看到已完成的部分）。

    `recovered` 是停批后清场的结果：True 已回到安全界面、False 没回去（规格要求写明）、
    None 未停批或调用方没提供 `recover`。
    顶层追加本批实际用的停抓包方式/窗口秒数/跳过战斗/调试开关（2026-10-26，3.2～3.4）；
    `battle_end` 模式下 `capture_seconds` 写 None。

    2026-11-13 追加 `cultivation_strict`（本批养成切换是不是旧严格模式）与
    `cultivation_fallbacks`（每处兜底一条：哪一场、哪一侧、哪一格、哪一步、警告正文），
    让「切不到就按超完美继续」有账可查。
    """
    prechecks = prechecks or {}
    found = sum(1 for run in results if run.get("status") == "found")
    manifest = {
        "batch": batch.get("name") if isinstance(batch, dict) else None,
        "ports": list(ports),
        "generated_by": "tools/trial_auto",
        "created_at": created_at,
        "updated_at": _timestamp(),
        "whiteboard": batch.get("whiteboard") if isinstance(batch, dict) else None,
        "manual_setup": (batch.get("manual_setup") or "") if isinstance(batch, dict) else "",
        "cultivation_scheme": (batch.get("cultivation_scheme")
                               if isinstance(batch, dict) else None),
        # 养成兜底（主人 2026-11-13）：False = 切不到就留痕后按「超完美」继续（默认）；
        # True = 旧严格行为（切不到就失败停批）；明细见 cultivation_fallbacks
        "cultivation_strict": bool(batch.get("cultivation_strict")
                                   if isinstance(batch, dict) else False),
        "cultivation_fallbacks": cultivation_fallbacks(results),
        "manual_select_every_run": bool(batch.get("manual_select_every_run")
                                        if isinstance(batch, dict) else False),
        "auto_select_every_run": bool(batch.get("auto_select_every_run")
                                      if isinstance(batch, dict) else False),
        "resources_version": (batch.get("resources_version")
                              if isinstance(batch, dict) else None),
        "strategy": batch.get("strategy") if isinstance(batch, dict) else None,
        "capture_stop": capture_stop,
        "capture_seconds": capture_seconds,
        "skip_battle": bool(skip_battle),
        "debug_skip_import": list((batch.get("debug_skip_import")
                                   if isinstance(batch, dict) else None) or []),
        "stopped": bool(stopped),
        "stop_reason": stop_reason,
        "recover": recovered,
        # 只表示 ESC 中止；锁屏、错配、连续失败停批看 stopped/stop_reason
        "aborted": (any(run.get("aborted") for run in results)
                    or (stop_reason or "").startswith("已中止")),
        "counts": {"found": found, "failed": len(results) - found, "unrun": len(unrun)},
        "unrun": list(unrun),
        "experiments": _experiment_entries(experiments, results, unrun, prechecks),
    }
    path = os.path.join(out_dir, "manifest.json")
    _write_json(path, manifest)
    return path


def _status_text(run):
    if run.get("status") == "found":
        return "成功"
    return "失败（%s）" % (run.get("reason") or "未知原因")


def run_batch(batch, deps, out_dir, keep_raw=False, capture_stop=CAPTURE_STOP_MODE,
              capture_seconds=None, skip_battle=False):
    """按 `batch.execution_order` 逐场跑：失败分类、按策略停批，返回批级结果。

    `batch` 是 `batch.parse_batch` 的返回值。返回：
    `{"results": [逐场结果], "stopped": bool, "stop_reason": str 或 None,
    "unrun": [{"name", "index"}]}`。

    `capture_stop` 是停抓包方式（`window` 默认 / `battle_end`），`capture_seconds` 是
    window 模式进入战斗后等多少秒（None 用 `BATTLE_CAPTURE_SECONDS`），`skip_battle`
    是战斗中是否点「跳过」。参数不合法（模式不在表里、秒数不是正数）抛 `ValueError`，
    在开跑之前就拒绝。

    停批策略（修复规格 4.4）：`mismatch`/`whiteboard`/`lost`（退到大厅）立即停批；`other` 连续 2 场停批
    （中间有一场成功就重新计数）；`aborted`（ESC）停批；每场开始前检测桌面锁定，
    锁定则停批且该场不执行。停批后调用 `recover()`（若提供），未执行的场次列入 `unrun`。
    """
    if not isinstance(batch, dict):
        raise TypeError("batch 必须是 batch.parse_batch 的返回值（dict）")
    capture_stop, capture_seconds = _resolve_capture(capture_stop, capture_seconds)
    experiments = list(batch.get("experiments") or [])
    ports = list(batch.get("ports") or DEFAULT_PORTS)
    whiteboard = batch.get("whiteboard")
    cultivation_scheme = batch.get("cultivation_scheme")
    log = _log_of(deps)
    should_abort = _maybe_dep(deps, "should_abort")
    desktop_locked = _maybe_dep(deps, "desktop_locked")
    recover = _maybe_dep(deps, "recover")
    created_at = _timestamp()
    order = batch_mod.execution_order(experiments)
    total = len(order)
    prechecks = {}
    manual_done_by_exp = {}
    auto_done_by_exp = {}

    results = []
    processed = 0
    stopped = False
    stop_reason = None
    other_failures = 0

    def _unrun_from(position):
        return [{"name": exp.get("name"), "index": index} for exp, index in order[position:]]

    def _snapshot(position):
        _write_manifest(out_dir, batch, ports, created_at, experiments, results,
                        stopped, stop_reason, _unrun_from(position), prechecks,
                        capture_stop=capture_stop, capture_seconds=capture_seconds,
                        skip_battle=skip_battle)

    for position, (exp, index) in enumerate(order):
        name = exp.get("name")
        if should_abort is not None and should_abort():
            stopped = True
            stop_reason = "已中止（检测到 ESC）：第 %d 场（%s）起不再运行" % (position + 1, name)
            log(stop_reason)
            break
        if desktop_locked is not None and desktop_locked():
            stopped = True
            stop_reason = ("检测到桌面已锁定：第 %d 场（%s）不执行（锁屏后后台点击与前台粘贴都不可靠）"
                           % (position + 1, name))
            log(stop_reason)
            break
        checked = prechecks.get(name)
        if checked is None:
            checked = precheck.precheck_experiment(exp)
            prechecks[name] = checked
        repeat = exp.get("repeat", 1)
        if isinstance(repeat, bool) or not isinstance(repeat, int) or repeat <= 0:
            repeat = 1
        artifact = _artifact_name(name, index, repeat)
        if not checked["ok"]:
            # 预检不合法：整条实验都不进游戏、不计入连续「其他失败」
            run = _precheck_run(exp, artifact, index, checked)
            results.append(run)
            processed = position + 1
            log("[%d/%d] %s：预检不通过（%s）"
                % (position + 1, total, artifact, run.get("reason")))
            _snapshot(processed)
            continue
        log("[%d/%d] 开始：%s（第 %d 场）" % (position + 1, total, artifact, index))
        exp_done_sides = manual_done_by_exp.setdefault(name, set())
        exp_auto_done_sides = auto_done_by_exp.setdefault(name, set())
        skip_sides = _skip_import_sides_for_repeat(exp, index, exp_done_sides, exp_auto_done_sides)
        try:
            run = _run_single(exp, ports, deps, out_dir, artifact, index, keep_raw, whiteboard,
                              capture_stop=capture_stop, capture_seconds=capture_seconds,
                              skip_battle=skip_battle, cultivation_scheme=cultivation_scheme,
                              skip_import_sides=skip_sides, manual_done_sides=exp_done_sides,
                              auto_done_sides=exp_auto_done_sides)
        except Exception as exc:  # noqa: BLE001 单场异常隔离，按「其他失败」计入
            run = _exception_run(exp, artifact, index, exc)
        results.append(run)
        processed = position + 1
        log("[%d/%d] %s：%s" % (position + 1, total, artifact, _status_text(run)))
        kind = run.get("failure_kind")
        if run.get("aborted") or kind == "aborted":
            stopped = True
            stop_reason = "已中止（ESC）：%s 第 %d 场" % (name, index)
        elif kind in ("mismatch", "whiteboard"):
            stopped = True
            stop_reason = "%s 第 %d 场：%s" % (name, index, run.get("reason"))
            log("战报核对不通过，立即停批：%s" % stop_reason)
        elif kind == "lost":
            stopped = True
            stop_reason = "%s 第 %d 场：%s" % (name, index, run.get("reason"))
            log("界面退出了精灵试用，立即停批：%s" % stop_reason)
        elif kind == "other":
            other_failures += 1
            if other_failures >= OTHER_FAILURE_LIMIT:
                stopped = True
                stop_reason = ("连续 %d 场其他失败：%s 第 %d 场：%s"
                               % (other_failures, name, index, run.get("reason")))
                log("连续失败达到 %d 场，停批：%s" % (other_failures, stop_reason))
        else:
            other_failures = 0
        _snapshot(processed)
        if stopped:
            break

    unrun = _unrun_from(processed)
    recovered = None
    if stopped and recover is not None:
        try:
            recovered = bool(recover())
        except Exception as exc:  # noqa: BLE001 清场失败不覆盖停批原因
            recovered = False
            log("清场异常：%s: %s" % (type(exc).__name__, exc))
        if not recovered:
            # 规格 4.4：清场回不去要停在大厅并在清单里写明（这里同时落进 manifest.recover）
            log("清场未完成：请人工确认游戏界面（清单里已记录停批原因与清场结果）")
    _write_manifest(out_dir, batch, ports, created_at, experiments, results,
                    stopped, stop_reason, unrun, prechecks, recovered,
                    capture_stop=capture_stop, capture_seconds=capture_seconds,
                    skip_battle=skip_battle)
    return {"results": results, "stopped": stopped, "stop_reason": stop_reason,
            "unrun": unrun}
