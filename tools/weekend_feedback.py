# -*- coding: utf-8 -*-
"""周末实战反哺自动化闭环（Stage 4.3 / P2-3）：`status` / `run` / `live` 三个入口。

背景与定位
----------
周五工作流（`docs/workflows/friday-update-workflow.md`）的阶段 5 是「周末实战反哺」：
周五只放行草案与定向真机，剩下的边缘分支等**周末真实排位/竞技场战报**暴露分叉后再修。
本工具把这个闭环自动化成一条命令：

    python tools/weekend_feedback.py live                 # （可选）周末开打时挂机采集
    python tools/weekend_feedback.py status               # 离线体检：实采场次 / 就绪度 / 阻塞补录
    python tools/weekend_feedback.py run                  # 同步 → 评估 → 归因 → 修复单

三个子命令的边界
----------------
- `status` **不跑模拟**，只读 `data/pvp_benchmarks/index.json`、`battles/*/record.json` 与
  `data/pvp_calibration/samples/*.json`，秒级返回；输出实采场次、分场景分布、就绪 vs 阻塞、
  未同步差值，以及每条阻塞记录的缺失字段与**可执行补录建议**。
- `run` 依次执行四步：① `air_pvp_export.py sync-calibration`（增量同步就绪样本）；
  ② `pvp_calibration.py eval --run-sim` + `diagnose --run-sim`；③ 与基线快照比对增量；
  ④ 生成 `summary.json` 与「下周修复单草稿」`next_week_fix_sheet.md`。
- `live` 是 `air_pvp_export.py live` 的轻量透传入口，退出前提示「打完后跑 run」。

零污染约定（硬要求）
--------------------
所有产物默认落到 `%TEMP%\\aoqi_weekend_feedback\\<YYYYMMDD-HHMMSS>`，**绝不**写进 git 仓库；
`--out-dir` / `--history-dir` 都由调用方显式指定，工具本身不创建仓库内的任何目录。
`status` 全程只读，不写任何文件。

退出码
------
0 正常；1 读写失败；2 参数错误；3 评估或归因失败（引擎资源不可用、子进程非 0 等）。
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

SCHEMA_VERSION = 1
SUMMARY_KIND = "aoqi-weekend-feedback"
SNAPSHOT_KIND = "aoqi-weekend-feedback-snapshot"
DEFAULT_BENCH_DIR = os.path.join("data", "pvp_benchmarks")
DEFAULT_CALIBRATION_DIR = os.path.join("data", "pvp_calibration")
DEFAULT_SEEDS = "0,1,2,3,4,5,6,7,8,9"
DEFAULT_MIN_SAMPLES = 20
GATE_MIN_ACCURACY = 0.85
GATE_TARGET_ACCURACY = 0.90
CALIBRATION_SCENES = ("arena", "legend", "rank")
SCENE_LABELS = {"arena": "经典竞技场", "legend": "传奇竞技场", "rank": "排位赛",
                "unknown": "未判定"}
MISSING_LABELS = {
    "scene": "场景（arena/legend/rank 判不出）",
    "actual_winner": "胜负（win / ownTeamIds 不足以判定）",
    "defender": "对手守阵（没抓到 16_24_F / 16_6_2）",
    "attacker_formation_code": "我方进攻阵型码",
}
ARTIFACT_NAMES = ("eval.json", "eval.md", "diagnose.json", "diagnose.md",
                  "summary.json", "next_week_fix_sheet.md")

EXIT_OK = 0
EXIT_IO = 1
EXIT_INVALID = 2
EXIT_PIPELINE = 3


class FeedbackError(Exception):
    """本工具的显式错误（带退出码）。"""

    def __init__(self, message, code=EXIT_IO):
        Exception.__init__(self, message)
        self.code = code


# ---------------------------------------------------------------- 通用

def _prepare_stdout():
    """Windows 控制台默认不是 UTF-8：尽量切到 UTF-8，失败时忽略。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def stamp_now():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def default_out_dir():
    """默认产物目录：`%TEMP%\\aoqi_weekend_feedback\\<YYYYMMDD-HHMMSS>`（绝不进仓库）。"""
    return os.path.join(tempfile.gettempdir(), "aoqi_weekend_feedback", stamp_now())


def default_history_dir():
    """默认历史快照目录（与产物目录同级、不在仓库内）。"""
    return os.path.join(tempfile.gettempdir(), "aoqi_weekend_feedback", "history")


def _read_json(path):
    """读 JSON；失败返回 None（`status` 遇到坏文件要能继续，不整体崩）。"""
    try:
        with open(path, encoding="utf-8-sig") as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return None


def _write_json(path, payload):
    """原子写 JSON（.tmp → os.replace），目录不存在时创建。"""
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)
    return path


def _write_text(path, text):
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    return path


def _as_float(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _as_int(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


# ---------------------------------------------------------------- status：离线体检

def load_bench_records(bench_dir=DEFAULT_BENCH_DIR):
    """基准目录 → 记录列表（优先 battles/*/record.json，缺失时退回 index.json 条目）。"""
    battles = os.path.join(bench_dir, "battles")
    records = []
    if os.path.isdir(battles):
        for name in sorted(os.listdir(battles)):
            record = _read_json(os.path.join(battles, name, "record.json"))
            if isinstance(record, dict):
                record.setdefault("record_key", name)
                records.append(record)
    if records:
        return records
    index = _read_json(os.path.join(bench_dir, "index.json")) or {}
    entries = index.get("entries") if isinstance(index, dict) else None
    if isinstance(entries, dict):
        for key in sorted(entries):
            item = entries[key]
            if isinstance(item, dict):
                row = dict(item)
                row.setdefault("record_key", key)
                records.append(row)
    return records


def load_calibration_samples(calibration_dir=DEFAULT_CALIBRATION_DIR):
    """校准集 → {fingerprint: 样本 dict}（只看 samples/*.json，读不了的跳过）。"""
    samples_dir = os.path.join(calibration_dir, "samples")
    out = {}
    if not os.path.isdir(samples_dir):
        return out
    for name in sorted(os.listdir(samples_dir)):
        if not name.endswith(".json"):
            continue
        payload = _read_json(os.path.join(samples_dir, name))
        if not isinstance(payload, dict):
            continue
        fingerprint = payload.get("fingerprint") or name[:-5]
        out[str(fingerprint)] = payload
    return out


def blocked_advice(record):
    """一条阻塞记录 → 逐字段的可执行补录建议 `[{field, label, text, command}]`。"""
    key = record.get("record_key") or "<record_key>"
    missing = list(record.get("missing_fields") or [])
    reasons = record.get("missing_reasons") or {}
    opponent = (record.get("opponent") or {}).get("player_name") \
        or (record.get("opponent") or {}).get("name") or "该对手"
    advice = []
    for field in missing:
        label = MISSING_LABELS.get(field, field)
        reason = reasons.get(field)
        if field == "attacker_formation_code":
            text = "用当前出战阵型码补录；工具会逐场核验出战主精灵，不一致会拒绝绑定"
            command = ("python tools/air_pvp_export.py backfill-code --code <AQ…LEGEND> "
                       "--record %s" % key)
        elif field == "defender":
            text = ("守阵没采到：先在游戏里查看 %s 的守阵（16_24_F / 16_6_2）再重新导入；"
                    "或直接用 --defender-json 补一份显式守阵。注意守阵可能已换，工具不会自动绑定历史守阵") \
                % opponent
            command = "python tools/air_pvp_export.py lookup-defender --record %s" % key
        elif field == "scene":
            text = "场景判不出：按实际对局给导入口加 --scene arena|rank|legend 重新导入该条"
            command = ("python tools/air_pvp_export.py import --input <该场原始文件> "
                       "--scene arena")
        elif field == "actual_winner":
            text = "胜负判不出：战报缺少 win / 我方队伍号，需重新导出带完整结算的战报"
            command = "python tools/air_pvp_export.py reparse --record %s" % key
        else:
            text = "缺少字段 %s，需人工补齐后再同步" % field
            command = None
        advice.append({"field": field, "label": label, "text": text, "command": command,
                       "reason": reason})
    return advice


def bench_status(bench_dir=DEFAULT_BENCH_DIR, calibration_dir=DEFAULT_CALIBRATION_DIR,
                 baseline=None):
    """离线体检 → dict（不跑模拟、不写文件）。"""
    records = load_bench_records(bench_dir)
    samples = load_calibration_samples(calibration_dir)
    by_scene = dict((scene, 0) for scene in ("arena", "legend", "rank", "unknown"))
    missing_counts = {}
    ready = blocked = 0
    blocked_rows = []
    unsynced = []
    for record in records:
        scene = record.get("scene")
        by_scene[scene if scene in CALIBRATION_SCENES else "unknown"] += 1
        is_ready = bool(record.get("calibration_ready"))
        if is_ready:
            ready += 1
        else:
            blocked += 1
        for field in record.get("missing_fields") or []:
            missing_counts[field] = missing_counts.get(field, 0) + 1
        if is_ready:
            sync = record.get("calibration_sync") or {}
            fingerprint = sync.get("fingerprint")
            synced = bool(fingerprint) and str(fingerprint) in samples and not sync.get("dry_run")
            if not synced:
                unsynced.append({"record_key": record.get("record_key"),
                                 "scene": scene,
                                 "reason": ("从未同步" if not fingerprint
                                            else "同步记录已过期（校准集里没有该指纹）")})
        else:
            blocked_rows.append({
                "record_key": record.get("record_key"),
                "scene": scene,
                "scene_label": SCENE_LABELS.get(scene or "unknown", "未判定"),
                "winner": record.get("winner"),
                "missing_fields": list(record.get("missing_fields") or []),
                "missing_reasons": dict(record.get("missing_reasons") or {}),
                "opponent": (record.get("opponent") or {}).get("player_name")
                            or (record.get("opponent") or {}).get("name"),
                "updated_at": record.get("updated_at"),
                "advice": blocked_advice(record),
            })
    report = {
        "schema_version": SCHEMA_VERSION,
        "kind": "aoqi-weekend-feedback-status",
        "generated_at": now_iso(),
        "bench_dir": os.path.abspath(bench_dir),
        "calibration_dir": os.path.abspath(calibration_dir),
        "bench": {
            "total": len(records),
            "by_scene": by_scene,
            "calibration_ready": ready,
            "calibration_blocked": blocked,
            "missing": missing_counts,
        },
        "calibration": {
            "samples": len(samples),
            "unsynced_ready": len(unsynced),
            "unsynced": unsynced,
            "already_synced": ready - len(unsynced),
        },
        "blocked": blocked_rows,
    }
    if baseline:
        report["baseline"] = baseline if isinstance(baseline, dict) else {"path": baseline}
    return report


def format_status_text(report):
    """`status` 的人类可读输出。"""
    bench = report["bench"]
    calib = report["calibration"]
    lines = []
    lines.append("基准目录：%s" % report["bench_dir"])
    lines.append("校准目录：%s" % report["calibration_dir"])
    lines.append("实采总场次：%d 场" % bench["total"])
    lines.append("分场景：%s" % "、".join(
        "%s %d" % (SCENE_LABELS[scene], bench["by_scene"].get(scene, 0))
        for scene in ("arena", "legend", "rank", "unknown")))
    lines.append("校准就绪：%d 场 / 阻塞：%d 场" % (bench["calibration_ready"],
                                                  bench["calibration_blocked"]))
    if bench["missing"]:
        lines.append("阻塞缺项：%s" % "、".join(
            "%s %d 场" % (MISSING_LABELS.get(field, field), count)
            for field, count in sorted(bench["missing"].items())))
    else:
        lines.append("阻塞缺项：无")
    lines.append("校准集样本：%d 条（已同步 %d / 未同步 %d）"
                 % (calib["samples"], calib["already_synced"], calib["unsynced_ready"]))
    if calib["unsynced"]:
        lines.append("未同步的就绪记录：")
        for item in calib["unsynced"]:
            lines.append("  - %s（%s）%s" % (item["record_key"],
                                             SCENE_LABELS.get(item["scene"] or "unknown", "未判定"),
                                             item["reason"]))
        lines.append("  补齐命令：python tools/air_pvp_export.py sync-calibration")
    if report["blocked"]:
        lines.append("")
        lines.append("阻塞样本补录清单：")
        for row in report["blocked"]:
            lines.append("  - %s  %s  对手：%s" % (row["record_key"], row["scene_label"],
                                                    row["opponent"] or "未知"))
            for item in row["advice"]:
                lines.append("      缺%s：%s" % (item["label"], item["text"]))
                if item.get("command"):
                    lines.append("        命令：%s" % item["command"])
    else:
        lines.append("阻塞样本补录清单：无（全部就绪）")
    return "\n".join(lines)

# ---------------------------------------------------------------- 基线快照与对比

BASELINE_KIND = "aoqi-weekend-feedback-baseline"
BASELINE_NAME = "baseline.json"


def _case_index(report):
    """报告 → {sample_id: case}（错判场）。"""
    cases = ((report or {}).get("mispredictions") or {}).get("cases") or []
    out = {}
    for case in cases:
        if isinstance(case, dict) and case.get("sample_id"):
            out[str(case["sample_id"])] = case
    return out


def cases_available(report):
    """基线里到底有没有「错判场清单」。

    只认本工具写出的 `baseline.json`（`kind == BASELINE_KIND`）：`pvp_calibration.py eval`
    产出的 `eval.json` 里 `mispredictions.cases` 恒为空（`cmd_eval` 不跑归因），拿它当基线会把
    「没有清单」误读成「上次零错判」，于是每场都被算成新增错判——这里显式区分。
    """
    return isinstance(report, dict) and report.get("kind") == BASELINE_KIND


def _evaluation_block(report):
    """报告 → 便于对比的评估摘要（字段全部容错，缺了给 None）。"""
    evaluation = (report or {}).get("evaluation") or (report or {})
    if not isinstance(evaluation, dict):
        evaluation = {}
    gate = (report or {}).get("gate") or {}
    accuracy = _as_float(evaluation.get("accuracy"))
    brier = _as_float(evaluation.get("brier_score"))
    return {
        "evaluated": _as_int(evaluation.get("evaluated")),
        "total_samples": _as_int(evaluation.get("total_samples")),
        "correct": _as_int(evaluation.get("correct")),
        "wrong": _as_int(evaluation.get("wrong")),
        "ties": _as_int(evaluation.get("ties")),
        "accuracy": accuracy,
        "brier_score": brier,
        "wilson_low": _as_float(evaluation.get("wilson_low")),
        "wilson_high": _as_float(evaluation.get("wilson_high")),
        "gate_status": (gate.get("status") if isinstance(gate, dict)
                        else None) or evaluation.get("gate_status"),
        "gate_passed": (gate.get("passed") if isinstance(gate, dict)
                        else None) if gate else evaluation.get("gate_passed"),
        "min_samples": _as_int(evaluation.get("min_samples")),
        "min_accuracy": _as_float(evaluation.get("min_accuracy")),
    }


def compare_reports(baseline, current):
    """两次报告 → 增量对比（样本数 / 判对率 / Brier / 新增错判 / 翻盘判对 / 持续错判）。"""
    before = _evaluation_block(baseline)
    after = _evaluation_block(current)
    old_cases = _case_index(baseline)
    new_cases = _case_index(current)

    def _delta(new, old):
        if new is None or old is None:
            return None
        return new - old

    available = cases_available(baseline)
    if available:
        new_wrong = [new_cases[key] for key in sorted(new_cases) if key not in old_cases]
        fixed = [old_cases[key] for key in sorted(old_cases) if key not in new_cases]
        persistent = [new_cases[key] for key in sorted(new_cases) if key in old_cases]
    else:
        # 基线没有错判清单（例如直接拿 eval.json 当基线）：无法分类，不假装「全是新增」
        new_wrong, fixed, persistent = [], [], []
    return {
        "cases_available": available,
        "baseline_evaluated": before["evaluated"],
        "current_evaluated": after["evaluated"],
        "samples_delta": _delta(after["evaluated"], before["evaluated"]),
        "correct_delta": _delta(after["correct"], before["correct"]),
        "accuracy": after["accuracy"],
        "accuracy_before": before["accuracy"],
        "accuracy_delta": _delta(after["accuracy"], before["accuracy"]),
        "brier_score": after["brier_score"],
        "brier_before": before["brier_score"],
        "brier_delta": _delta(after["brier_score"], before["brier_score"]),
        "new_wrong": new_wrong,
        "fixed": fixed,
        "persistent_wrong": persistent,
        "before": before,
        "after": after,
    }


def find_baseline(history_dir, explicit=None):
    """取基线：显式路径优先；否则在 history_dir 里找最近一次 eval.json。"""
    if explicit:
        if not os.path.isfile(explicit):
            raise FeedbackError("基线文件不存在：%s" % explicit, EXIT_INVALID)
        return explicit
    if not history_dir or not os.path.isdir(history_dir):
        return None
    candidates = []
    for name in sorted(os.listdir(history_dir)):
        snapshot = os.path.join(history_dir, name)
        # 优先本工具写出的 baseline.json（带错判场清单），退回 eval.json（只有指标）
        for filename in (BASELINE_NAME, "eval.json"):
            path = os.path.join(snapshot, filename)
            if os.path.isfile(path):
                candidates.append((os.path.getmtime(path), path))
                break
    if not candidates:
        return None
    return sorted(candidates)[-1][1]


# ---------------------------------------------------------------- 外部命令（可 stub）

def run_command(args, cwd=None, env=None):
    """跑一条外部命令 → (returncode, stdout+stderr)。测试会替换它，避免真跑模拟。"""
    environ = dict(os.environ)
    environ["PYTHONIOENCODING"] = "utf-8"
    environ["PYTHONUTF8"] = "1"
    if env:
        environ.update(env)
    process = subprocess.run([sys.executable] + list(args), cwd=cwd or ROOT, env=environ,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return process.returncode, process.stdout.decode("utf-8", "replace")


def sync_calibration(bench_dir, calibration_dir, runner=None):
    """Step 1：增量同步就绪样本 → (code, output)。"""
    runner = runner or run_command
    return runner([os.path.join("tools", "air_pvp_export.py"), "sync-calibration",
                   "--out-dir", bench_dir, "--calibration-dir", calibration_dir])


def evaluate(calibration_dir, seeds, min_samples, out_dir, runner=None):
    """Step 2a：`pvp_calibration.py eval --run-sim` → (code, output, eval.json, eval.md)。"""
    runner = runner or run_command
    eval_json = os.path.join(out_dir, "eval.json")
    eval_md = os.path.join(out_dir, "eval.md")
    code, output = runner([os.path.join("tools", "pvp_calibration.py"), "eval",
                           "--dir", calibration_dir, "--run-sim",
                           "--seeds", seeds, "--min-samples", str(min_samples),
                           "--out-json", eval_json, "--out-md", eval_md])
    return code, output, eval_json, eval_md


def diagnose(calibration_dir, seeds, out_dir, runner=None, bench_dir=None):
    """Step 2b：`pvp_calibration.py diagnose --run-sim` → (code, output, json, md)。

    `bench_dir` 会透传成 `--bench-dir`：样本只带 `record_key`/失效的 `real_battle_path` 时，
    `diagnose` 要按只读方式回查 `<bench_dir>/battles/<record_key>/battle-inspection.json`。
    不传时用 `pvp_calibration.py` 自己的默认（仓库 data/pvp_benchmarks），行为与旧版一致。
    """
    runner = runner or run_command
    diag_json = os.path.join(out_dir, "diagnose.json")
    diag_md = os.path.join(out_dir, "diagnose.md")
    argv = [os.path.join("tools", "pvp_calibration.py"), "diagnose",
            "--dir", calibration_dir, "--run-sim",
            "--seeds", seeds,
            "--out-json", diag_json, "--out-md", diag_md]
    if bench_dir:
        argv += ["--bench-dir", bench_dir]
    code, output = runner(argv)
    return code, output, diag_json, diag_md

# ---------------------------------------------------------------- 修复单

def _fmt_rate(value):
    return "—" if value is None else "%.2f%%" % (float(value) * 100)


def _fmt_num(value, digits=4):
    return "—" if value is None else ("%." + str(digits) + "f") % (float(value),)


def _fmt_delta(value, digits=4, percent=False):
    """带符号的增量文本：`None` → —；percent 时按百分点（pp）显示。"""
    if value is None:
        return "—"
    if percent:
        return "%+.2f pp" % (float(value) * 100)
    return ("%+." + str(digits) + "f") % (float(value),)


def _case_summary(case):
    """错判场 → 一行摘要用的字段（场景 / 对手 / 实际胜方 / 预测胜率 / 归因摘要）。"""
    if not isinstance(case, dict):
        return {}
    divergence = case.get("divergence") or {}
    if isinstance(divergence, dict) and divergence.get("found"):
        attribution = "第 %s 条分叉（行动者 %s，真实技能 %s / 模拟技能 %s）" % (
            divergence.get("index"), divergence.get("actor"),
            (divergence.get("real") or {}).get("si"),
            (divergence.get("sim") or {}).get("si"))
    elif case.get("tie"):
        attribution = "预测概率正好 0.5（平局口径，未判对）"
    elif case.get("degraded"):
        attribution = "未定位分叉：%s" % case.get("degraded")
    else:
        attribution = "未定位分叉（样本没有可对齐的战报/模拟事件流）"
    units = case.get("units") or {}
    return {
        "sample_id": case.get("sample_id"),
        "scene": case.get("scene"),
        "scene_label": SCENE_LABELS.get(case.get("scene") or "unknown", "未判定"),
        "actual_winner": case.get("actual_winner"),
        "actual_text": case.get("actual_text"),
        "predicted_winner": case.get("predicted_winner"),
        "predicted_text": case.get("predicted_text"),
        "predicted_win_prob": case.get("predicted_win_prob"),
        "attribution": attribution,
        "pending": [item.get("id") or item.get("name") for item in (case.get("pending") or [])]
                  if isinstance(case.get("pending"), list) else [],
        "attacker": (units.get("attacker") if isinstance(units, dict) else None),
        "defender": (units.get("defender") if isinstance(units, dict) else None),
    }


def sample_record_map(records):
    """实采记录 → {sample_id: record_key}（让修复单能把样本 ID 对回战报）。

    映射来自每条记录自己的 `calibration_sync.sample_id`（同步时写下的指纹），
    不重新算指纹、不猜——对不上的样本在修复单里如实写「—」。
    """
    out = {}
    for record in records or ():
        if not isinstance(record, dict):
            continue
        sync = record.get("calibration_sync") or {}
        sample_id = sync.get("sample_id")
        key = record.get("record_key")
        if sample_id and key:
            out[str(sample_id)] = key
    return out


def build_summary(status, evaluation, diagnosis, comparison, meta):
    """汇总成结构化 `summary.json`。"""
    detail = _evaluation_block(evaluation)
    summary = {
        "schema_version": SCHEMA_VERSION,
        "kind": SUMMARY_KIND,
        "generated_at": now_iso(),
        "out_dir": meta.get("out_dir"),
        "bench_dir": meta.get("bench_dir"),
        "calibration_dir": meta.get("calibration_dir"),
        "seeds": meta.get("seeds"),
        "sync": meta.get("sync"),
        "gate": {
            "status": detail.get("gate_status"),
            "passed": detail.get("gate_passed"),
            "min_samples": detail.get("min_samples") or meta.get("min_samples"),
            "accuracy_target": [GATE_MIN_ACCURACY, GATE_TARGET_ACCURACY],
        },
        "evaluation": detail,
        "artifact_presence": dict((name, bool(meta.get("artifacts", {}).get(name)))
                                  for name in ARTIFACT_NAMES),
        "status": {
            "bench_total": (status.get("bench") or {}).get("total"),
            "calibration_ready": (status.get("bench") or {}).get("calibration_ready"),
            "calibration_blocked": (status.get("bench") or {}).get("calibration_blocked"),
            "by_scene": (status.get("bench") or {}).get("by_scene"),
            "samples": (status.get("calibration") or {}).get("samples"),
            "unsynced_ready": (status.get("calibration") or {}).get("unsynced_ready"),
        },
        "blocked": [{"record_key": row.get("record_key"),
                     "scene": row.get("scene"),
                     "missing_fields": row.get("missing_fields"),
                     "opponent": row.get("opponent"),
                     "advice": row.get("advice")} for row in (status.get("blocked") or [])],
        "sample_records": dict(meta.get("sample_records") or {}),
        "mispredictions": {
            "total": ((diagnosis or {}).get("mispredictions") or {}).get("mispredicted"),
            "cases": [_case_summary(case)
                      for case in ((diagnosis or {}).get("mispredictions") or {}).get("cases") or []],
        },
        "comparison": comparison,
    }
    return summary


def render_fix_sheet(summary, comparison=None):
    """生成「下周修复单草稿」Markdown。"""
    evaluation = summary.get("evaluation") or {}
    status = summary.get("status") or {}
    gate = summary.get("gate") or {}
    accuracy = evaluation.get("accuracy")
    brier = evaluation.get("brier_score")
    lines = []
    lines.append("# 下周修复单草稿（周末实战反哺）")
    lines.append("")
    lines.append("> 生成时间：%s　产物目录：`%s`" % (summary.get("generated_at"),
                                                     summary.get("out_dir")))
    lines.append("> 口径：**模拟参考，不承诺真实胜率**；判对率与 Brier 只用于跟踪引擎相对变化。")
    lines.append("")
    lines.append("## 一、校准门禁状态")
    lines.append("")
    lines.append("| 项目 | 读数 |")
    lines.append("| :--- | :--- |")
    lines.append("| 已评估场次 | %s |" % (evaluation.get("evaluated") if evaluation.get("evaluated") is not None else "—"))
    lines.append("| 判对 / 判错 / 平局 | %s / %s / %s |" % (evaluation.get("correct"), evaluation.get("wrong"),
                                                          evaluation.get("ties")))
    lines.append("| 胜负判对率 | %s |" % _fmt_rate(accuracy))
    lines.append("| Wilson 95%% 区间 | %s ~ %s |" % (_fmt_rate(evaluation.get("wilson_low")),
                                                    _fmt_rate(evaluation.get("wilson_high"))))
    lines.append("| Brier 分数 | %s |" % _fmt_num(brier))
    lines.append("| 门禁状态 | %s（是否 ≥ %d 场：%s；是否达 %.0f%%–%.0f%%：%s） |" % (
        gate.get("status") or "—",
        gate.get("min_samples") or DEFAULT_MIN_SAMPLES,
        "是" if (evaluation.get("evaluated") or 0) >= (gate.get("min_samples") or DEFAULT_MIN_SAMPLES) else "否",
        GATE_MIN_ACCURACY * 100, GATE_TARGET_ACCURACY * 100,
        "是" if accuracy is not None and accuracy >= GATE_MIN_ACCURACY else "否"))
    lines.append("")
    lines.append("**攻阵推荐 UI 口径提示**：页面上的胜率一律是「Wilson 95% 区间 + 相对排序」，")
    lines.append("不出现真实胜率点值承诺（`web/js/recommend/data.js` 的 `REDLINES` 红线）。")
    lines.append("本周修复单里出现的百分比同样只作模拟参考。")
    lines.append("")
    if comparison:
        lines.append("### 与上一次快照的增量")
        lines.append("")
        lines.append("| 指标 | 上次 | 本次 | 增量 |")
        lines.append("| :--- | :--- | :--- | :--- |")
        lines.append("| 评估场次 | %s | %s | %s |" % (
            comparison.get("baseline_evaluated"), comparison.get("current_evaluated"),
            comparison.get("samples_delta")))
        lines.append("| 判对率 | %s | %s | %s |" % (
            _fmt_rate(comparison.get("accuracy_before")), _fmt_rate(comparison.get("accuracy")),
            _fmt_delta(comparison.get("accuracy_delta"), percent=True)))
        lines.append("| Brier | %s | %s | %s |" % (
            _fmt_num(comparison.get("brier_before")), _fmt_num(comparison.get("brier_score")),
            _fmt_delta(comparison.get("brier_delta"))))
        lines.append("")
    else:
        lines.append("### 与上一次快照的增量")
        lines.append("")
        lines.append("本次没有基线（`--baseline` 未给，`--history-dir` 里也没有上一次快照），")
        lines.append("所以「新增 / 翻盘 / 持续错判」三项为空；下一次运行会自动对比本次快照。")
        lines.append("")
    lines.append("## 二、错判场清单")
    lines.append("")
    cases = ((summary.get("mispredictions") or {}).get("cases")) or []
    record_of = (summary.get("sample_records") or {})
    if comparison:
        new_ids = {str(case.get("sample_id")) for case in comparison.get("new_wrong") or []}
        fixed_ids = {str(case.get("sample_id")) for case in comparison.get("fixed") or []}
        persistent_ids = {str(case.get("sample_id"))
                          for case in comparison.get("persistent_wrong") or []}
    else:
        new_ids, fixed_ids, persistent_ids = set(), set(), set()
    if cases:
        lines.append("| 场次（sample_id） | 实采记录 | 场景 | 对手 | 实际胜方 | 预测胜率 | 诊断归因摘要 |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for case in cases:
            opponent = "—"
            defender = case.get("defender")
            if isinstance(defender, list) and defender:
                opponent = " / ".join(str(item) for item in defender[:3])
            record_key = record_of.get(str(case.get("sample_id"))) or "—"
            lines.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                case.get("sample_id"), record_key, case.get("scene_label") or "—", opponent,
                case.get("actual_text") or "—", _fmt_rate(case.get("predicted_win_prob"))
                if isinstance(case.get("predicted_win_prob"), (int, float)) else "—",
                case.get("attribution") or "—"))
        lines.append("")
        for title, ids in (("新增错判场（本周新出现）", new_ids),
                           ("翻盘判对场（上周错、本周对）", fixed_ids),
                           ("持续错判场（两周都错）", persistent_ids)):
            lines.append("### %s" % title)
            if not comparison:
                lines.append("")
                lines.append("（本次没有基线，无法分类）")
                lines.append("")
                continue
            if not comparison.get("cases_available", True):
                lines.append("")
                lines.append("（基线只有指标、没有错判场清单——`pvp_calibration.py eval` 不产出 cases；"
                             "本次修复单不臆造新增/翻盘/持续分类，下一次用本工具写出的 baseline.json 才会自动对比）")
                lines.append("")
                continue
            rows = [case for case in cases if str(case.get("sample_id")) in ids]
            if title.startswith("翻盘"):
                lines.append("")
                lines.append("、".join(sorted(ids)) if ids else "无")
                lines.append("")
                continue
            if not rows:
                lines.append("")
                lines.append("无")
                lines.append("")
                continue
            lines.append("")
            for case in rows:
                lines.append("- `%s`（%s）：实际 %s，预测胜率 %s —— %s" % (
                    case.get("sample_id"), case.get("scene_label") or "—",
                    case.get("actual_text") or "—",
                    _fmt_rate(case.get("predicted_win_prob"))
                    if isinstance(case.get("predicted_win_prob"), (int, float)) else "—",
                    case.get("attribution") or "—"))
            lines.append("")
    else:
        lines.append("本次没有错判场（或诊断没有产出可用的错判清单）。")
        lines.append("")
    lines.append("## 三、阻塞样本补录清单")
    lines.append("")
    blocked = summary.get("blocked") or []
    if blocked:
        lines.append("实采 %s 场中 %s 场未就绪（缺字段如下），补齐后才会进入校准集。"
                     % (status.get("bench_total"), status.get("calibration_blocked")))
        lines.append("")
        for row in blocked:
            lines.append("### `%s`（%s，对手：%s）" % (row.get("record_key"),
                                                      SCENE_LABELS.get(row.get("scene") or "unknown", "未判定"),
                                                      row.get("opponent") or "未知"))
            lines.append("")
            for item in row.get("advice") or []:
                lines.append("- 缺**%s**：%s" % (item.get("label"), item.get("text")))
                if item.get("reason"):
                    lines.append("  - 采集侧原因：%s" % item.get("reason"))
                if item.get("command"):
                    lines.append("  - 命令：`%s`" % item.get("command"))
            lines.append("")
    else:
        lines.append("没有阻塞样本：全部实采记录都已纳入校准集。")
        lines.append("")
    if (status.get("unsynced_ready") or 0) > 0:
        lines.append("另有 **%s 场已就绪但未同步**，先跑：" % status.get("unsynced_ready"))
        lines.append("")
        lines.append("```powershell")
        lines.append("python tools/air_pvp_export.py sync-calibration")
        lines.append("```")
        lines.append("")
    lines.append("## 四、下一周推荐行动")
    lines.append("")
    steps = []
    if (status.get("unsynced_ready") or 0) > 0:
        steps.append("先同步未入库的就绪样本（`sync-calibration`），否则本周评估会漏掉这些实战。")
    if blocked:
        steps.append("按上面的补录命令逐条补齐 %d 场阻塞样本（缺守阵的场次需要在游戏里重新查看守阵）。"
                     % len(blocked))
    if cases:
        steps.append("对**持续错判场**优先定性：同一场两周都错说明是机制缺口，不像是随机波动。")
        steps.append("对**新增错判场**做单场法医（重放 → 首个分叉 → 归因），只补真实触发的机制。")
    else:
        steps.append("本周无错判：把「待验证」插件清单过一遍，按出现频次决定是否升级为实战验证。")
    steps.append("修完机制后重跑 `python tools/weekend_feedback.py run`，确认判对率与 Brier 都不退步。")
    for index, step in enumerate(steps, 1):
        lines.append("%d. %s" % (index, step))
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------- run：完整闭环

def run_pipeline(bench_dir=DEFAULT_BENCH_DIR, calibration_dir=DEFAULT_CALIBRATION_DIR,
                 out_dir=None, seeds=DEFAULT_SEEDS, min_samples=DEFAULT_MIN_SAMPLES,
                 baseline=None, history_dir=None, do_sync=True, runner=None, log=None,
                 resume_paths=None, ml_feedback=True, ml_data_dir=None,
                 weekly_root=None):
    """完整闭环：同步 → 评估 → 归因 → 对比 → 修复单（+ ML 数据飞轮）。→ (summary, paths)。

    `resume_paths` 给定时直接复用已有的 eval.json / diagnose.json（测试与断点续跑用），
    跳过外部命令调用。

    `ml_feedback`（默认 True）是 D4a 新增的**非破坏性**挂钩：跑完四步后把真实战报同步进
    `data/ml_datasets/real_pvp/` 并核验周五推荐阵的偏差。它包在 try/except 里，
    失败只写 `summary.ml_feedback`，**不改动**原有产物、退出码与一切既有行为；
    `ml_feedback=False` 时完全不碰 ML 目录（旧调用方的行为逐位不变）。
    """
    log = log or (lambda text: print(text))
    runner = runner or run_command
    out_dir = out_dir or default_out_dir()
    history_dir = history_dir or default_history_dir()
    os.makedirs(out_dir, exist_ok=True)
    artifacts = {}
    sync_result = None

    if resume_paths:
        eval_json = resume_paths.get("eval_json")
        eval_md = resume_paths.get("eval_md")
        diag_json = resume_paths.get("diagnose_json")
        diag_md = resume_paths.get("diagnose_md")
        log("复用已有产物：eval=%s diagnose=%s" % (eval_json, diag_json))
    else:
        # Step 1：同步（幂等、可关）
        if do_sync:
            log("Step 1/4：同步就绪样本到校准集……")
            code, output = sync_calibration(bench_dir, calibration_dir, runner=runner)
            sync_result = {"code": code, "output": output.strip().splitlines()[-6:]}
            log(output.rstrip())
            if code != EXIT_OK:
                raise FeedbackError("sync-calibration 失败（退出码 %d）" % code, EXIT_PIPELINE)
        else:
            log("Step 1/4：跳过同步（--no-sync）")
            sync_result = {"code": None, "skipped": True}
        # Step 2：评估 + 归因
        log("Step 2/4：跑校准评估（--run-sim --seeds %s）……" % seeds)
        code, output, eval_json, eval_md = evaluate(calibration_dir, seeds, min_samples,
                                                   out_dir, runner=runner)
        log(output.rstrip())
        if code != EXIT_OK:
            raise FeedbackError("pvp_calibration.py eval 失败（退出码 %d）" % code, EXIT_PIPELINE)
        log("Step 2/4：错判归因（--run-sim）……")
        code, output, diag_json, diag_md = diagnose(calibration_dir, seeds, out_dir,
                                                   runner=runner, bench_dir=bench_dir)
        log(output.rstrip())
        if code != EXIT_OK:
            raise FeedbackError("pvp_calibration.py diagnose 失败（退出码 %d）" % code,
                                EXIT_PIPELINE)
    for name, path in (("eval.json", eval_json), ("eval.md", eval_md),
                       ("diagnose.json", diag_json), ("diagnose.md", diag_md)):
        if path and os.path.isfile(path):
            artifacts[name] = path
    evaluation = _read_json(eval_json) if eval_json and os.path.isfile(eval_json) else None
    diagnosis = _read_json(diag_json) if diag_json and os.path.isfile(diag_json) else None
    if not isinstance(evaluation, dict):
        raise FeedbackError("评估报告读不了或不是 JSON 对象：%s" % eval_json, EXIT_PIPELINE)
    if not isinstance(diagnosis, dict):
        diagnosis = {"mispredictions": {"cases": []}}

    # Step 3：基线对比
    comparison = None
    # 对比用的「本次报告」：指标取 eval.json，错判场必须取 diagnose.json
    # （eval 子命令不跑归因，它的 `mispredictions.cases` 恒为空——直接用会把每场都算成新增错判）。
    current_report = dict(evaluation)
    current_report["mispredictions"] = dict(diagnosis.get("mispredictions") or {})
    baseline_path = find_baseline(history_dir, explicit=baseline)
    if baseline_path:
        log("Step 3/4：与基线对比 → %s" % baseline_path)
        baseline_report = _read_json(baseline_path)
        if isinstance(baseline_report, dict):
            comparison = compare_reports(baseline_report, current_report)
            comparison["baseline_path"] = baseline_path
        else:
            log("  基线不可读，跳过对比：%s" % baseline_path)
    else:
        log("Step 3/4：没有基线（--baseline 未给、--history-dir 里也没有旧快照），跳过对比")

    # Step 4：汇总与修复单
    log("Step 4/4：生成 summary.json 与 next_week_fix_sheet.md……")
    status = bench_status(bench_dir, calibration_dir)
    summary = build_summary(status, evaluation, diagnosis, comparison, {
        "out_dir": os.path.abspath(out_dir),
        "bench_dir": os.path.abspath(bench_dir),
        "calibration_dir": os.path.abspath(calibration_dir),
        "seeds": seeds, "sync": sync_result, "min_samples": min_samples,
        "artifacts": artifacts,
        "sample_records": sample_record_map(load_bench_records(bench_dir)),
    })
    summary_path = _write_json(os.path.join(out_dir, "summary.json"), summary)
    sheet_path = _write_text(os.path.join(out_dir, "next_week_fix_sheet.md"),
                             render_fix_sheet(summary, comparison))
    artifacts["summary.json"] = summary_path
    artifacts["next_week_fix_sheet.md"] = sheet_path
    summary["artifact_presence"] = dict((name, os.path.isfile(artifacts[name]))
                                        for name in ARTIFACT_NAMES if name in artifacts)
    _write_json(summary_path, summary)
    # 历史快照：把本次产物复制进 history_dir，下一次自动当基线
    try:
        import shutil
        snapshot_dir = os.path.join(history_dir, stamp_now())
        os.makedirs(snapshot_dir, exist_ok=True)
        for name in ("eval.json", "summary.json", "next_week_fix_sheet.md"):
            source = artifacts.get(name)
            if source and os.path.isfile(source):
                shutil.copy2(source, os.path.join(snapshot_dir, name))
        # 基线快照：必须带上本次的错判场清单，下一次才能分类「新增/翻盘/持续」
        inner = evaluation.get("evaluation") if isinstance(evaluation.get("evaluation"), dict) \
            else evaluation
        _write_json(os.path.join(snapshot_dir, BASELINE_NAME), {
            "schema_version": SCHEMA_VERSION,
            "kind": BASELINE_KIND,
            "generated_at": now_iso(),
            "gate": evaluation.get("gate"),
            "evaluation": inner,
            "mispredictions": {
                "cases": ((diagnosis or {}).get("mispredictions") or {}).get("cases") or [],
            },
        })
        artifacts["history_snapshot"] = snapshot_dir
    except OSError as exc:                                   # noqa: BLE001 - 快照失败不影响主产物
        log("  历史快照写入失败（不影响主产物）：%s" % exc)
    # Step 5（D4a，可选）：ML 数据飞轮挂钩——真实战报入库 + 周五推荐偏差核验。
    # **必须 100% 非破坏**：整段包在 try/except 里，任何异常只记一条 note，
    # 绝不改变原有四步的产物与退出码（ML 环境没装也能照常跑完周末反哺）。
    if ml_feedback:
        try:
            log("Step 5/5：ML 数据飞轮（真实战报入库 + 周五推荐偏差核验）……")
            ml_summary = ml_sync_summary(bench_dir=bench_dir, ml_data_dir=ml_data_dir,
                                         weekly_root=weekly_root)
            summary["ml_feedback"] = ml_summary
            _write_json(summary_path, summary)
            log(format_ml_summary(ml_summary))
        except Exception as exc:                             # noqa: BLE001 - 绝不阻断主流程
            summary["ml_feedback"] = {"ok": False,
                                      "reason": "%s: %s" % (type(exc).__name__, exc)}
            try:
                _write_json(summary_path, summary)
            except OSError:
                pass
            log("  ML 数据飞轮跳过（不影响主产物）：%s" % (exc,))
    return summary, artifacts


def format_run_text(summary, artifacts):
    """`run` 结束时的人类可读摘要。"""
    evaluation = summary.get("evaluation") or {}
    lines = []
    lines.append("")
    lines.append("周末实战反哺完成：")
    lines.append("  已评估 %s 场，判对率 %s，Brier %s，门禁 %s" % (
        evaluation.get("evaluated"), _fmt_rate(evaluation.get("accuracy")),
        _fmt_num(evaluation.get("brier_score")),
        (summary.get("gate") or {}).get("status") or "—"))
    comparison = summary.get("comparison")
    if comparison:
        lines.append("  相比基线：场次 %s、判对率 %s、Brier %s；新增错判 %d 场 / 翻盘判对 %d 场 / 持续错判 %d 场" % (
            _fmt_delta(comparison.get("samples_delta"), digits=0)
            if comparison.get("samples_delta") is not None else "—",
            _fmt_delta(comparison.get("accuracy_delta"), percent=True),
            _fmt_delta(comparison.get("brier_delta")),
            len(comparison.get("new_wrong") or []),
            len(comparison.get("fixed") or []),
            len(comparison.get("persistent_wrong") or [])))
    lines.append("")
    lines.append("产物：")
    for name in ARTIFACT_NAMES:
        path = artifacts.get(name)
        if path:
            lines.append("  %-24s %s" % (name, path))
    lines.append("")
    lines.append("下一周修复单草稿（关键摘录）：")
    for line in _sheet_excerpt(artifacts.get("next_week_fix_sheet.md")):
        lines.append("  " + line)
    return "\n".join(lines)


def _sheet_excerpt(path, limit=24):
    """修复单前若干有效行（跳过一级标题与空行，便于终端查看）。"""
    if not path or not os.path.isfile(path):
        return ["（没有生成修复单）"]
    out = []
    try:
        with open(path, encoding="utf-8") as stream:
            for raw in stream:
                text = raw.rstrip("\n")
                if not text.strip() or text.startswith("# "):
                    continue
                out.append(text)
                if len(out) >= limit:
                    break
    except OSError:
        return ["（修复单读不了）"]
    return out


# ---------------------------------------------------------------- ML 数据飞轮挂钩（D4a）

#: 周五发现产物的 glob（`tmp/weekly/<week>/discover/candidates.json`）
WEEKLY_DISCOVER_GLOB = os.path.join("tmp", "weekly", "*", "discover", "candidates.json")
#: ML 经验池的默认位置（相对仓库根）
ML_DATA_DIR = os.path.join("data", "ml_datasets")
#: 偏差核验的最少匹配局数（低于它只报「样本不足」，不下结论）
ML_MATCH_MIN_SAMPLES = 5


def _ml_candidates_of(path):
    """读一份 `candidates.json` -> {签名/代码: 预测胜率}（读不了返回 None）。"""
    try:
        payload = _read_json(path)
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("kind") != "aoqi-friday-discover":
        return None
    predictions = {}

    def _collect(items):
        for item in items or ():
            if not isinstance(item, dict):
                continue
            rate = item.get("win_rate")
            if not isinstance(rate, (int, float)) or isinstance(rate, bool):
                continue
            for key in (item.get("signature"), item.get("code")):
                if key:
                    predictions[str(key)] = float(rate)

    _collect((payload.get("recommendations") or ())[:8])
    _collect((payload.get("complementary") or ())[:4])
    return {"week": payload.get("week"), "predictions": predictions,
            "rating": payload.get("rating") or {}, "path": path}


def _ml_outcome_of(record):
    """真实战报 -> 攻方是否获胜（1.0 / 0.0 / None）。"""
    if not isinstance(record, dict):
        return None
    winner = record.get("winner")
    own = record.get("own_team_id")
    if winner is None or own is None:
        return None
    try:
        return 1.0 if int(winner) == int(own) else 0.0
    except (TypeError, ValueError):
        return None


def ml_sync_summary(bench_dir=DEFAULT_BENCH_DIR, ml_data_dir=None, weekly_root=None,
                    dry_run=False):
    """同步真实战报到经验池，并核验周五推荐阵的预测偏差 -> 摘要 dict（**绝不抛**）。

    三步：
    1. `aoqi_sim.ml.dataset.import_real_pvp_benchmarks` 把就绪战报写进
       `data/ml_datasets/real_pvp/real_battles.parquet`；
    2. 扫 `tmp/weekly/*/discover/candidates.json`，按**阵容签名或阵型代码**去真实战报里找同一套阵；
    3. 算「周五预测胜率 vs 周末实战胜率」的偏差（匹配局数、实战胜率、预测胜率、MAE）。

    为什么按签名/代码匹配：战报里 `attacker_formation_code` 就是可复现的阵型代码，
    周五 `candidates.json` 里也有同一份代码；签名优先（同一套阵的写法差异不会漏配），
    代码兜底（签名算法升级过的旧产物还能匹配）。

    设计约束：本函数**只读 + 只写 ML 目录**，不改动原有反馈产物；任何异常都收敛成
    `{"ok": False, "reason": ...}`，调用方用 try/except 兜一层即可完全不阻断主流程。
    """
    summary = {"ok": False, "reason": None, "import": {}, "weeks": [],
               "matched": 0, "real_win_rate": None, "predicted_win_rate": None,
               "mae": None, "enough_samples": False, "ml_data_dir": None}
    try:
        from aoqi_sim.ml import dataset as ml_dataset
    except Exception as exc:                                   # noqa: BLE001 - 缺依赖不阻断
        summary["reason"] = "缺少 ML 依赖（%s），跳过同步" % (exc,)
        return summary
    base_dir = os.path.abspath(ml_data_dir or os.path.join(ROOT, ML_DATA_DIR))
    summary["ml_data_dir"] = base_dir
    try:
        imported = ml_dataset.import_real_pvp_benchmarks(bench_dir=bench_dir,
                                                        base_dir=base_dir,
                                                        dry_run=bool(dry_run))
        summary["import"] = {"scanned": imported.get("scanned"),
                             "imported": imported.get("imported"),
                             "skipped": imported.get("skipped"),
                             "rows": imported.get("rows"),
                             "reasons": imported.get("reasons")}
    except Exception as exc:                                   # noqa: BLE001 - 同步失败只记录
        summary["import"] = {"error": "%s: %s" % (type(exc).__name__, exc)}
    records = load_bench_records(bench_dir)
    # **一对多**：同一套阵可能打了很多场（这正是要统计的样本量），所以按 key 收集**列表**，
    # 绝不能 `by_key[code] = record` 覆盖——那会把「6 场 3 胜」压成「1 场 1 胜」，
    # 匹配局数与 MAE 全部失真（2026-12-09 实测踩过）。
    by_key = {}
    for record in records or ():
        outcome = _ml_outcome_of(record)
        if outcome is None:
            continue
        for key in (record.get("attacker_formation_code"),
                    record.get("attacker_signature")):
            if key:
                by_key.setdefault(str(key), []).append(outcome)
    root = os.path.abspath(weekly_root or os.path.join(ROOT, "tmp", "weekly"))
    pattern = os.path.join(root, "*", "discover", "candidates.json")
    import glob as _glob

    for path in sorted(_glob.glob(pattern)):
        candidates = _ml_candidates_of(path)
        if candidates is None:
            continue
        week_row = {"path": path, "week": candidates.get("week"),
                    "predicted": len(candidates.get("predictions") or {}),
                    "matched": 0, "real_win_rate": None,
                    "predicted_win_rate": None, "mae": None,
                    "rating": (candidates.get("rating") or {}).get("grade")}
        real_wins = 0.0
        predicted_sum = 0.0
        errors = []
        seen_outcomes = set()
        for key, predicted in (candidates.get("predictions") or {}).items():
            outcomes = by_key.get(key) or ()
            for outcome in outcomes:
                real_wins += float(outcome)
                predicted_sum += float(predicted)
                errors.append(abs(float(predicted) - float(outcome)))
        week_row["matched"] = len(errors)
        if errors:
            week_row["real_win_rate"] = real_wins / float(len(errors))
            week_row["predicted_win_rate"] = predicted_sum / float(len(errors))
            week_row["mae"] = float(sum(errors)) / float(len(errors))
        summary["matched"] += int(len(errors))
        summary["weeks"].append(week_row)
    weighted = [row for row in summary["weeks"] if row.get("matched")]
    if weighted:
        total = float(sum(row["matched"] for row in weighted))
        summary["real_win_rate"] = sum(row["real_win_rate"] * row["matched"]
                                       for row in weighted) / total
        summary["predicted_win_rate"] = sum(row["predicted_win_rate"] * row["matched"]
                                            for row in weighted) / total
        summary["mae"] = sum(row["mae"] * row["matched"] for row in weighted) / total
    summary["enough_samples"] = bool(summary["matched"] >= ML_MATCH_MIN_SAMPLES)
    summary["ok"] = True
    if not summary["weeks"]:
        summary["reason"] = "没有找到周五发现产物（%s）" % (pattern,)
    return summary


def format_ml_summary(summary):
    """ML 同步摘要的人类可读文本（交给 `run` 打印）。"""
    if not summary.get("ok"):
        return "ML 数据飞轮：跳过（%s）" % (summary.get("reason") or "未知原因",)
    imported = summary.get("import") or {}
    lines = ["", "ML 数据飞轮："]
    if imported.get("error"):
        lines.append("  真实战报入库失败：%s" % (imported.get("error"),))
    else:
        lines.append("  真实战报入库：扫 %s 条、导入 %s 条、跳过 %s 条（总 %s 条）"
                     % (imported.get("scanned"), imported.get("imported"),
                        imported.get("skipped"), imported.get("rows")))
    weeks = summary.get("weeks") or ()
    if not weeks:
        lines.append("  周五推荐核验：%s" % (summary.get("reason") or "没有可核验的产物",))
        return "\n".join(lines)
    for row in weeks:
        if row.get("matched"):
            lines.append("  %s：匹配 %d 局，实战 %s / 预测 %s，MAE %.4f（评级 %s）"
                         % (row.get("week") or "-", row.get("matched"),
                            _fmt_rate(row.get("real_win_rate")),
                            _fmt_rate(row.get("predicted_win_rate")),
                            float(row.get("mae") or 0.0), row.get("rating") or "-"))
        else:
            lines.append("  %s：还没有匹配到实战局（预测 %s 套待验证）"
                         % (row.get("week") or "-", row.get("predicted")))
    if not summary.get("enough_samples"):
        lines.append("  提示：匹配局数 < %d，偏差只作参考（不下结论）"
                     % (ML_MATCH_MIN_SAMPLES,))
    return "\n".join(lines)


# ---------------------------------------------------------------- live：透传

def live_passthrough(argv, runner=None):
    """`live`：透传 `air_pvp_export.py live`，启动与退出都给出去跑 `run` 的提示。"""
    runner = runner or run_command
    print("开始监听 Air 奥奇传说内存（Ctrl+C 结束采集）。")
    print("打完后运行：python tools/weekend_feedback.py run")
    print("（现在就查离线体检：python tools/weekend_feedback.py status）")
    print("")
    code, output = runner([os.path.join("tools", "air_pvp_export.py"), "live"] + list(argv))
    print(output.rstrip())
    print("")
    if code == EXIT_OK:
        print("采集已结束。下一步：python tools/weekend_feedback.py run")
    else:
        print("采集非正常结束（退出码 %d）。排查后可重试，或直接跑 python tools/weekend_feedback.py status" % code)
    return code


# ---------------------------------------------------------------- argparse

def build_parser():
    parser = argparse.ArgumentParser(
        prog="weekend_feedback",
        description="周末实战反哺自动化闭环：离线体检（status）/ 完整闭环（run）/ 采集透传（live）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="退出码：0 正常；1 读写失败；2 参数错误；3 评估或归因失败。\n"
               "所有产物默认写到 %%TEMP%%\\aoqi_weekend_feedback\\<时间戳>，不污染 git 仓库。")
    sub = parser.add_subparsers(dest="command", metavar="command")

    def add_dirs(target):
        target.add_argument("--bench-dir", default=DEFAULT_BENCH_DIR,
                            help="PVP 基准目录（默认 %s）" % DEFAULT_BENCH_DIR)
        target.add_argument("--calibration-dir", default=DEFAULT_CALIBRATION_DIR,
                            help="校准集目录（默认 %s）" % DEFAULT_CALIBRATION_DIR)

    status = sub.add_parser("status", help="离线体检（不跑模拟）：场次 / 就绪度 / 阻塞补录建议")
    add_dirs(status)
    status.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    status.add_argument("--baseline", help="附带的基线报告（可选，只用于显示）")
    status.set_defaults(func=cmd_status)

    runner = sub.add_parser("run", help="同步 → 评估 → 归因 → 对比 → 下周修复单")
    add_dirs(runner)
    runner.add_argument("--no-sync", action="store_true",
                        help="跳过 sync-calibration（只跑评估与修复单）")
    runner.add_argument("--seeds", default=DEFAULT_SEEDS,
                        help="跑批种子，逗号分隔（默认 %s）" % DEFAULT_SEEDS)
    runner.add_argument("--min-samples", type=int, default=DEFAULT_MIN_SAMPLES,
                        help="门禁样本下限（默认 %d）" % DEFAULT_MIN_SAMPLES)
    runner.add_argument("--baseline", help="基线 eval.json（不给时在 --history-dir 里找最近一次）")
    runner.add_argument("--history-dir", default=None,
                        help="历史快照目录（默认 %%TEMP%%\\aoqi_weekend_feedback\\history）")
    runner.add_argument("--out-dir", default=None,
                        help="产物目录（默认 %%TEMP%%\\aoqi_weekend_feedback\\<时间戳>）")
    runner.add_argument("--no-ml-feedback", action="store_true",
                        help="不跑 ML 数据飞轮挂钩（真实战报入库 + 周五推荐偏差核验）")
    runner.add_argument("--ml-data-dir", default=None,
                        help="ML 经验池根目录（默认 data/ml_datasets）")
    runner.add_argument("--weekly-root", default=None,
                        help="周五发现产物根目录（默认 tmp/weekly）")
    runner.set_defaults(func=cmd_run)

    live = sub.add_parser("live", help="透传调用 air_pvp_export.py live（其余参数原样传下去）")
    live.set_defaults(func=cmd_live)
    return parser


def cmd_status(args):
    baseline = None
    if args.baseline:
        baseline = {"path": os.path.abspath(args.baseline),
                    "exists": os.path.isfile(args.baseline)}
    report = bench_status(args.bench_dir, args.calibration_dir, baseline=baseline)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_status_text(report))
    return EXIT_OK


def cmd_run(args):
    summary, artifacts = run_pipeline(
        bench_dir=args.bench_dir, calibration_dir=args.calibration_dir, out_dir=args.out_dir,
        seeds=args.seeds, min_samples=args.min_samples, baseline=args.baseline,
        history_dir=args.history_dir, do_sync=not args.no_sync,
        ml_feedback=not getattr(args, "no_ml_feedback", False),
        ml_data_dir=getattr(args, "ml_data_dir", None),
        weekly_root=getattr(args, "weekly_root", None))
    print(format_run_text(summary, artifacts))
    return EXIT_OK


def cmd_live(args):
    return live_passthrough(getattr(args, "live_args", []))


def main(argv=None):
    _prepare_stdout()
    argv = list(sys.argv[1:] if argv is None else argv)
    # live 的参数要原样透传给 air_pvp_export.py，所以不走 argparse（它不认识那些开关）
    if argv and argv[0] == "live":
        return live_passthrough(argv[1:])
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return EXIT_OK
    try:
        return args.func(args)
    except FeedbackError as exc:
        print("错误：%s" % exc)
        return exc.code
    except OSError as exc:
        print("读写失败：%s" % exc)
        return EXIT_IO


if __name__ == "__main__":
    sys.exit(main())
