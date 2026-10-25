# -*- coding: utf-8 -*-
"""单场编排与批跑（副作用全部依赖注入，便于用假依赖测试）。

单场流程（规格 §4.2）：

1. 预检双方阵型代码（`precheck`）：非法直接判失败、**不进游戏**；
2. 回精灵试用摆阵界面 → 导入我方代码 → 导入对手代码（每步都校验导入成功）；
3. 开始 pktmon 抓包 → 点「开始战斗」→ 等一个短窗口 → 停抓包拿 pcapng 字节；
4. `trial_replay.read_report` 解析：找到战报就把 inspection 落盘、删原始包；
5. 没找到就判失败，**保留原始包**供排查。

真实副作用（点击、抓包、解析、睡眠、删除文件、导航）全部经 `Deps` 注入：
`run_batch.py` 组装真实实现，测试注入假的。`run_one` 不抛运行期异常（单场异常
会记成失败），`run_batch` 逐条隔离、最后写 `manifest.json`。
"""
import datetime
import json
import os
import time

from . import precheck, ui_trial
from .batch import DEFAULT_PORTS

# 各步骤的超时/窗口长度：M2 实测后再调（`BATTLE_CAPTURE_SECONDS` 取决于 br 下发时机）
TRIAL_SETUP_TIMEOUT = 20.0
BATTLE_ENTER_TIMEOUT = 20.0
BATTLE_CAPTURE_SECONDS = 3.0


class Aborted(Exception):
    """用户按 ESC / 窗口等待超时之类的中止（真实依赖抛出，`run_batch` 收到后停批）。"""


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
      `side` 取 `"left"`（我方）/ `"right"`（对手）；
    - `import_ok()`：校验导入成功（界面状态），返回 bool；
    - `start_capture(ports)`：开始抓包，返回原始包（pcapng）路径；
    - `stop_capture()`：停止抓包，返回 pcapng 原始字节；
    - `wait_state(name, timeout)`：等界面进入状态，返回 bool；
    - `goto_trial_setup()`：执行「回精灵试用摆阵初始态」的导航动作，返回是否执行成功
      （**是否真的到位**由紧随其后的 `wait_state(STATE_TRIAL_SETUP)` 确认）；
    - `discard_raw(path)`：删除原始包（成功场用）；
    - `parse(name, data, ports)`：解析抓包；缺省接 `trial_replay.read_report`。

    可选：
    - `sleep(seconds)`：可被 ESC 中止的等待（缺省 `time.sleep`）；
    - `log(msg)`：日志（缺省 `print`）；
    - `should_abort()`：是否已按 ESC（缺省视为 False）。
    """

    def __init__(self, clicker=None, paste_import=None, import_ok=None,
                 start_capture=None, stop_capture=None, wait_state=None,
                 goto_trial_setup=None, discard_raw=None, parse=None,
                 sleep=None, log=None, should_abort=None):
        self.clicker = clicker
        self.paste_import = paste_import
        self.import_ok = import_ok
        self.start_capture = start_capture
        self.stop_capture = stop_capture
        self.wait_state = wait_state
        self.goto_trial_setup = goto_trial_setup
        self.discard_raw = discard_raw
        self.parse = parse or default_parse
        self.sleep = sleep or time.sleep
        self.log = log or print
        self.should_abort = should_abort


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


# ---------------------------------------------------------------- 单场
def _run_single(exp, ports, deps, out_dir, artifact, index, keep_raw):
    """跑一场；返回该场结果 dict（不抛运行期异常，异常记进 reason）。"""
    log = _log_of(deps)
    started_at = _timestamp()
    out_path = os.path.join(out_dir, artifact + ".json")
    result = {
        "index": index,
        "name": artifact,
        "status": "failed",
        "file": None,
        "reason": None,
        "raw": None,
        "raw_kept": False,
        "battles": 0,
        "aborted": False,
        "started_at": started_at,
        "finished_at": None,
    }
    raw_path = None
    capture_running = False
    try:
        # 1. 回精灵试用摆阵界面：先做导航（若注入了导航依赖），再等状态确认到位
        goto = _maybe_dep(deps, "goto_trial_setup")
        if goto is not None and not goto():
            result["reason"] = "没能回到精灵试用摆阵初始态（导航动作执行失败）"
            return result
        if not _dep(deps, "wait_state")(ui_trial.STATE_TRIAL_SETUP, TRIAL_SETUP_TIMEOUT):
            result["reason"] = "没能确认精灵试用摆阵初始态（wait_state 超时）"
            return result
        log("[%s] 已回到摆阵界面，开始导入阵型代码" % artifact)

        # 2. 导入我方 / 对手代码；任一失败都不开打、不抓包
        for side, label, code in (("left", "我方", exp.get("left_code")),
                                  ("right", "对手", exp.get("right_code"))):
            if not _dep(deps, "paste_import")(side, code):
                result["reason"] = ("导入%s代码失败：粘贴或确认没有执行成功" % label)
                return result
            if not _dep(deps, "import_ok")():
                result["reason"] = ("导入%s代码失败：界面校验未通过"
                                    "（阵型区没有填充或弹出了导入失败提示）" % label)
                return result
            log("[%s] %s代码导入完成" % (artifact, label))

        # 3. 抓包 → 点开始战斗 → 等短窗口 → 停抓包
        raw_path = _dep(deps, "start_capture")(ports)
        capture_running = True
        _dep(deps, "clicker").click(*ui_trial.START_BATTLE)
        entered = _dep(deps, "wait_state")(ui_trial.STATE_BATTLE_RUNNING,
                                           BATTLE_ENTER_TIMEOUT)
        if not entered:
            log("[%s] 警告：没有探到「进入战斗」界面（探针可能未校准），仍先等抓包窗口" % artifact)
        _dep(deps, "sleep")(BATTLE_CAPTURE_SECONDS)
        data = _dep(deps, "stop_capture")()
        capture_running = False

        # 4. 解析
        parsed = _dep(deps, "parse")(exp.get("name"), data, ports)
        status = parse_status(parsed)
        inspection = parsed.get("inspection") if isinstance(parsed, dict) else None
        if status == "found" and isinstance(inspection, dict):
            _write_json(out_path, inspection)
            # 先删原始包，最后再置 found：删包失败时别把该场记成「成功但异常」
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
            result["file"] = out_path
            result["battles"] = len(parsed.get("battles") or [])
            log("[%s] 找到战报，已写入 %s" % (artifact, out_path))
        else:
            # 5. 没找到：失败、保留原始包
            if status == "found":
                result["reason"] = "解析结果缺少 inspection（status=found），不能当作找到战报"
            else:
                result["reason"] = _failure_reason(parsed, status)
            result["raw"] = raw_path
            result["raw_kept"] = bool(raw_path)
            log("[%s] 解析失败：%s" % (artifact, result["reason"]))
    except Aborted as exc:
        result["aborted"] = True
        result["reason"] = "已中止：%s" % exc
        result["raw"] = raw_path
        result["raw_kept"] = bool(raw_path)
        log("[%s] 已中止：%s" % (artifact, exc))
        if capture_running:
            try:
                _dep(deps, "stop_capture")()
            except Exception as stop_exc:  # noqa: BLE001 收尾失败不覆盖原异常
                log("[%s] 收尾停抓包失败：%s" % (artifact, stop_exc))
    except Exception as exc:  # noqa: BLE001 单场异常只记录，交给 run_batch 继续下一条
        result["reason"] = "运行异常：%s: %s" % (type(exc).__name__, exc)
        result["raw"] = raw_path
        result["raw_kept"] = bool(raw_path)
        log("[%s] 运行异常：%s: %s" % (artifact, type(exc).__name__, exc))
        if capture_running:
            try:
                _dep(deps, "stop_capture")()
            except Exception as stop_exc:  # noqa: BLE001 收尾失败不覆盖原异常
                log("[%s] 收尾停抓包失败：%s" % (artifact, stop_exc))
    finally:
        result["finished_at"] = _timestamp()
    return result


# ---------------------------------------------------------------- 一条实验（含 repeat）
def run_one(exp, ports, deps, out_dir, keep_raw=False):
    """跑一条实验（`repeat` 场），返回汇总结果 dict。

    返回字段：`name` / `left_code` / `right_code` / `note` / `repeat` / `status`
    （全部场次都 found 才算 found）/ `reason`（首个失败原因）/ `file`（单场产物）/
    `files`（全部产物）/ `raw`（保留下来的原始包）/ `runs`（逐场明细）/
    `started_at` / `finished_at`。

    代码预检不通过时不进游戏、不调用任何依赖。
    """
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
        "status": "failed",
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
        summary["reason"] = "代码非法：" + "；".join(checked["errors"])
        summary["finished_at"] = _timestamp()
        log("[%s] 预检不通过：%s" % (summary["name"], summary["reason"]))
        return summary

    # 2..5 逐场跑，单场异常隔离；按 ESC 立即停止剩余场次
    for index in range(1, repeat + 1):
        should_abort = _maybe_dep(deps, "should_abort")
        if should_abort is not None and should_abort():
            summary["aborted"] = True
            log("[%s] 检测到 ESC：第 %d 场起不再运行" % (summary["name"], index))
            break
        artifact = _artifact_name(summary["name"], index, repeat)
        run = _run_single(exp, ports, deps, out_dir, artifact, index, keep_raw)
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
    summary["reason"] = failed[0].get("reason") if failed else None
    if summary["aborted"] and not summary["reason"]:
        unfinished = repeat - len(summary["runs"])
        summary["reason"] = "已中止：检测到 ESC（剩 %d 场未运行）" % unfinished
    summary["finished_at"] = _timestamp()
    return summary


# ---------------------------------------------------------------- 批跑
def _exception_result(exp, exc):
    """`run_one` 自己抛异常时的结果（正常流程不会走到这里）。"""
    stamp = _timestamp()
    return {
        "name": exp.get("name") if isinstance(exp, dict) else None,
        "left_code": exp.get("left_code") if isinstance(exp, dict) else None,
        "right_code": exp.get("right_code") if isinstance(exp, dict) else None,
        "note": exp.get("note", "") if isinstance(exp, dict) else "",
        "repeat": exp.get("repeat", 1) if isinstance(exp, dict) else 1,
        "status": "failed",
        "reason": "运行异常：%s: %s" % (type(exc).__name__, exc),
        "file": None,
        "files": [],
        "raw": [],
        "raw_kept": False,
        "aborted": False,
        "runs": [],
        "started_at": stamp,
        "finished_at": stamp,
    }


def _manifest_entry(result):
    """manifest 里的一条（name、代码、备注、状态、产物/失败原因、时间戳）。

    `repeat > 1` 时没有单一产物，`file` 为 None，路径看 `files` / `runs`。
    """
    return {
        "name": result.get("name"),
        "left_code": result.get("left_code"),
        "right_code": result.get("right_code"),
        "note": result.get("note", ""),
        "status": result.get("status"),
        "repeat": result.get("repeat", 1),
        "file": result.get("file"),
        "files": list(result.get("files") or []),
        "reason": result.get("reason"),
        "raw": list(result.get("raw") or []),
        "raw_kept": bool(result.get("raw_kept")),
        "aborted": bool(result.get("aborted")),
        "started_at": result.get("started_at"),
        "finished_at": result.get("finished_at"),
        "runs": list(result.get("runs") or []),
    }


def _write_manifest(out_dir, batch, ports, created_at, results, aborted):
    manifest = {
        "batch": batch.get("name") if isinstance(batch, dict) else None,
        "ports": list(ports),
        "generated_by": "tools/trial_auto",
        "created_at": created_at,
        "updated_at": _timestamp(),
        "aborted": bool(aborted),
        "experiments": [_manifest_entry(result) for result in results],
    }
    path = os.path.join(out_dir, "manifest.json")
    _write_json(path, manifest)
    return path


def _status_text(result):
    if result.get("status") == "found":
        return "成功"
    reason = result.get("reason") or "未知原因"
    return "失败（%s）" % reason


def run_batch(batch, deps, out_dir, keep_raw=False):
    """逐条 `run_one`：单条异常只记录、继续下一条；汇总写 `out_dir/manifest.json`。

    `batch` 是 `batch.parse_batch` 的返回值。返回每条实验的汇总结果列表。
    """
    if not isinstance(batch, dict):
        raise TypeError("batch 必须是 batch.parse_batch 的返回值（dict）")
    experiments = list(batch.get("experiments") or [])
    ports = list(batch.get("ports") or DEFAULT_PORTS)
    log = _log_of(deps)
    should_abort = _maybe_dep(deps, "should_abort")
    created_at = _timestamp()
    results = []
    aborted = False

    for index, exp in enumerate(experiments, 1):
        if should_abort is not None and should_abort():
            log("检测到 ESC，提前结束批次（第 %d 条起未运行）。" % index)
            aborted = True
            break
        name = exp.get("name") if isinstance(exp, dict) else None
        log("[%d/%d] 开始实验：%s" % (index, len(experiments), name))
        try:
            result = run_one(exp, ports, deps, out_dir, keep_raw=keep_raw)
        except Exception as exc:  # noqa: BLE001 单条异常隔离，继续下一条
            result = _exception_result(exp, exc)
        results.append(result)
        log("[%d/%d] %s：%s" % (index, len(experiments), name, _status_text(result)))
        # 每跑完一条就落一次 manifest：中途中止也能看到已完成的部分
        _write_manifest(out_dir, batch, ports, created_at, results, aborted)
        if result.get("aborted"):
            log("实验被 ESC 中止，提前结束批次（第 %d 条之后不再运行）。" % index)
            aborted = True
            break
        if should_abort is not None and should_abort():
            log("检测到 ESC，提前结束批次（第 %d 条之后不再运行）。" % index)
            aborted = True
            break

    _write_manifest(out_dir, batch, ports, created_at, results, aborted)
    return results
