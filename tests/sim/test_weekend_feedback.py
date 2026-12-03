# -*- coding: utf-8 -*-
"""`tools/weekend_feedback.py`（Stage 4.3 周末实战反哺闭环）的单元测试。

红线：**绝不在仓库的 `data/` 下写任何东西**。所有用例都用 `tmp_path` 造基准目录、
校准目录与产物目录；`run` 的外部命令全部走注入的 stub runner，不真跑模拟。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import importlib.util                                             # noqa: E402

# 仓库根目录没有 tools/__init__.py，`tests/tools/` 也会叫 tools：按文件路径显式加载，
# 避免 `from tools import weekend_feedback` 撞上 `tests/tools` 这个包。
_PATH = os.path.join(ROOT, "tools", "weekend_feedback.py")
_SPEC = importlib.util.spec_from_file_location("weekend_feedback", _PATH)
wf = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(wf)


# ---------------------------------------------------------------- 造数据

def write_json(path, payload):
    path = str(path)
    directory = os.path.dirname(path)
    if directory and not os.path.isdir(directory):
        os.makedirs(directory)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
    return path


def make_record(key, scene="arena", ready=True, missing=None, opponent="对手甲",
                winner=0, sample_id=None, reasons=None):
    """一条 record.json 的最小骨架（字段与 tools/air_pvp_export.py 落盘一致）。"""
    record = {"record_key": key, "scene": scene, "winner": winner,
              "calibration_ready": bool(ready),
              "missing_fields": list(missing or ([] if ready else ["defender"])),
              "missing_reasons": dict(reasons or {}),
              "opponent": {"player_name": opponent, "matched": True},
              "updated_at": "2026-12-03T10:00:00+08:00"}
    if sample_id:
        record["calibration_sync"] = {"status": "created", "sample_id": sample_id,
                                      "fingerprint": sample_id.replace("pvp-", ""),
                                      "dry_run": False}
    return record


def build_bench(root, records):
    """把记录写进 `<root>/battles/<key>/record.json`。"""
    for record in records:
        write_json(os.path.join(str(root), "battles", record["record_key"], "record.json"), record)
    return str(root)


def build_calibration(root, samples):
    """把样本写进 `<root>/samples/<fingerprint>.json`。"""
    for sample in samples:
        write_json(os.path.join(str(root), "samples", "%s.json" % sample["fingerprint"]), sample)
    return str(root)


def sample_of(sample_id, scene="arena", actual_winner=0):
    return {"sample_id": sample_id, "fingerprint": sample_id.replace("pvp-", ""),
            "scene": scene, "actual_winner": actual_winner,
            "attacker_formation_code": "AQ-test", "defender": {"cf": {}, "records": {}}}


def eval_report(accuracy=0.8889, brier=0.1104, evaluated=27, correct=24, wrong=3,
                gate_status="calibrated"):
    return {"schema_version": 1,
            "gate": {"status": gate_status, "passed": gate_status == "calibrated",
                     "min_samples": 20, "min_accuracy": 0.85},
            "evaluation": {"total_samples": evaluated, "evaluated": evaluated,
                           "correct": correct, "wrong": wrong, "ties": 0,
                           "accuracy": accuracy, "brier_score": brier,
                           "wilson_low": 0.7194, "wilson_high": 0.9615,
                           "min_samples": 20, "min_accuracy": 0.85,
                           "gate_status": gate_status},
            "mispredictions": {"total_samples": evaluated, "mispredicted": wrong,
                               "cases": []}}


def diag_report(cases=()):
    return {"mispredictions": {"total_samples": 27, "mispredicted": len(cases),
                               "tie_cases": 0, "cases": list(cases)}}


def misprediction(sample_id, prob=0.2, scene="arena", degraded="no_battle_log"):
    return {"sample_id": sample_id, "scene": scene, "actual_winner": 0,
            "actual_text": "我方胜", "predicted_winner": 1, "predicted_text": "敌方胜",
            "predicted_win_prob": prob, "tie": False, "degraded": degraded,
            "divergence": None, "notes": [], "pending": [],
            "units": {"attacker": [7532, 7355], "defender": [7612, 6877, 7721]}}


# ---------------------------------------------------------------- status：离线体检

def test_status_counts_scenes_readiness_and_unsynced(tmp_path):
    records = [
        make_record("bi_1", scene="arena", sample_id="pvp-a1"),
        make_record("bi_2", scene="arena", sample_id="pvp-a2"),
        make_record("bi_3", scene="rank", ready=False, missing=["defender"],
                    opponent="守阵缺甲", reasons={"defender": "守阵池里没有玩家 '守阵缺甲'"}),
        make_record("bi_4", scene="legend", ready=False, missing=["attacker_formation_code"])
        ,
        make_record("bi_5", scene=None, sample_id="pvp-a3"),
    ]
    bench = build_bench(tmp_path / "bench", records)
    # 只同步了 pvp-a1/pvp-a2；pvp-a3 已就绪但校准集里没有（未同步）
    calib = build_calibration(tmp_path / "calib", [sample_of("pvp-a1"), sample_of("pvp-a2")])
    report = wf.bench_status(bench, calib)
    bench_block = report["bench"]
    assert bench_block["total"] == 5
    assert bench_block["by_scene"] == {"arena": 2, "legend": 1, "rank": 1, "unknown": 1}
    assert bench_block["calibration_ready"] == 3
    assert bench_block["calibration_blocked"] == 2
    assert bench_block["missing"] == {"defender": 1, "attacker_formation_code": 1}
    calib_block = report["calibration"]
    assert calib_block["samples"] == 2
    assert calib_block["unsynced_ready"] == 1
    assert [item["record_key"] for item in calib_block["unsynced"]] == ["bi_5"]
    assert len(report["blocked"]) == 2


def test_status_advice_for_defender_mentions_lookup_and_opponent(tmp_path):
    record = make_record("bi_9", scene="rank", ready=False, missing=["defender"],
                         opponent="墨染清漓",
                         reasons={"defender": "守阵池里没有玩家 '墨染清漓'"})
    bench = build_bench(tmp_path / "bench", [record])
    report = wf.bench_status(bench, str(tmp_path / "calib"))
    advice = report["blocked"][0]["advice"]
    assert len(advice) == 1
    item = advice[0]
    assert item["field"] == "defender"
    assert "墨染清漓" in item["text"]
    assert "lookup-defender" in item["command"]
    assert "bi_9" in item["command"]
    assert "守阵池里没有玩家" in item["reason"]
    text = wf.format_status_text(report)
    assert "实采总场次：1 场" in text
    assert "阻塞样本补录清单" in text
    assert "lookup-defender" in text


def test_status_advice_for_formation_code_gives_backfill_command(tmp_path):
    record = make_record("bi_10", ready=False, missing=["attacker_formation_code"],
                         reasons={"attacker_formation_code": "没有可用来源"})
    bench = build_bench(tmp_path / "bench", [record])
    report = wf.bench_status(bench, str(tmp_path / "calib"))
    item = report["blocked"][0]["advice"][0]
    assert item["field"] == "attacker_formation_code"
    assert "backfill-code" in item["command"]
    assert "--record bi_10" in item["command"]
    assert "AQ" in item["command"]


def test_status_advice_for_scene_and_winner(tmp_path):
    scene_record = make_record("bi_11", ready=False, missing=["scene"], scene=None)
    winner_record = make_record("bi_12", ready=False, missing=["actual_winner"])
    bench = build_bench(tmp_path / "bench", [scene_record, winner_record])
    report = wf.bench_status(bench, str(tmp_path / "calib"))
    by_key = {row["record_key"]: row for row in report["blocked"]}
    scene_advice = by_key["bi_11"]["advice"][0]
    assert "--scene" in scene_advice["command"]
    winner_advice = by_key["bi_12"]["advice"][0]
    assert "reparse" in winner_advice["command"]


def test_status_marks_ready_but_stale_sync_as_unsynced(tmp_path):
    """就绪记录的同步指纹在校准集里找不到 → 算「未同步」，并给出同步命令。"""
    record = make_record("bi_13", sample_id="pvp-gone", ready=True)
    bench = build_bench(tmp_path / "bench", [record])
    calib = build_calibration(tmp_path / "calib", [sample_of("pvp-other")])
    report = wf.bench_status(bench, calib)
    assert report["calibration"]["unsynced_ready"] == 1
    assert "已过期" in report["calibration"]["unsynced"][0]["reason"]
    assert "sync-calibration" in wf.format_status_text(report)


def test_status_is_read_only_and_tolerates_missing_dirs(tmp_path):
    """空目录/不存在的目录都不崩、也不创建任何东西。"""
    bench = str(tmp_path / "no-such-bench")
    calib = str(tmp_path / "no-such-calib")
    report = wf.bench_status(bench, calib)
    assert report["bench"]["total"] == 0
    assert report["calibration"]["samples"] == 0
    assert report["blocked"] == []
    assert not os.path.exists(bench) and not os.path.exists(calib)
    assert "实采总场次：0 场" in wf.format_status_text(report)


def test_status_falls_back_to_index_entries(tmp_path):
    """battles/ 不在时退回 index.json 的 entries（老目录/精简快照）。"""
    root = tmp_path / "bench"
    write_json(root / "index.json", {"entries": {
        "bi_20": {"record_key": "bi_20", "scene": "rank", "calibration_ready": True,
                  "missing_fields": [], "calibration_sync": {"sample_id": "pvp-i1"}},
        "bi_21": {"record_key": "bi_21", "scene": "arena", "calibration_ready": False,
                  "missing_fields": ["defender"]}}})
    calib = build_calibration(tmp_path / "calib", [sample_of("pvp-i1")])
    report = wf.bench_status(str(root), calib)
    assert report["bench"]["total"] == 2
    assert report["bench"]["calibration_ready"] == 1
    assert [row["record_key"] for row in report["blocked"]] == ["bi_21"]


# ---------------------------------------------------------------- 基线对比

def test_compare_reports_classifies_new_fixed_and_persistent():
    baseline = eval_report()
    baseline["kind"] = wf.BASELINE_KIND                       # 只有本工具的 baseline.json 才有清单
    baseline["mispredictions"] = {"cases": [{"sample_id": "pvp-old", "scene": "arena"},
                                            {"sample_id": "pvp-both", "scene": "arena"}]}
    current = eval_report(accuracy=0.9, brier=0.10, evaluated=30, correct=27, wrong=3)
    current["mispredictions"] = {"cases": [{"sample_id": "pvp-both", "scene": "arena"},
                                           {"sample_id": "pvp-new", "scene": "rank"}]}
    comparison = wf.compare_reports(baseline, current)
    assert comparison["samples_delta"] == 3
    assert comparison["correct_delta"] == 3
    assert comparison["accuracy_delta"] == pytest.approx(0.9 - 0.8889)
    assert comparison["brier_delta"] == pytest.approx(0.10 - 0.1104)
    assert [case["sample_id"] for case in comparison["new_wrong"]] == ["pvp-new"]
    assert [case["sample_id"] for case in comparison["fixed"]] == ["pvp-old"]
    assert [case["sample_id"] for case in comparison["persistent_wrong"]] == ["pvp-both"]


def test_compare_reports_tolerates_missing_fields():
    """老报告缺 accuracy / brier 时不报错，增量给 None。"""
    comparison = wf.compare_reports({"evaluation": {"evaluated": 10}},
                                    {"evaluation": {"evaluated": 12, "accuracy": 0.9}})
    assert comparison["cases_available"] is False
    assert comparison["samples_delta"] == 2
    assert comparison["correct_delta"] is None
    assert comparison["accuracy"] == pytest.approx(0.9)
    assert comparison["accuracy_before"] is None
    assert comparison["accuracy_delta"] is None
    assert comparison["brier_delta"] is None
    assert comparison["new_wrong"] == [] and comparison["fixed"] == []


def test_find_baseline_prefers_explicit_then_latest_history(tmp_path):
    history = tmp_path / "history"
    write_json(history / "20261201-100000" / "eval.json", eval_report())
    write_json(history / "20261202-100000" / "eval.json", eval_report())
    assert wf.find_baseline(str(history)) == str(history / "20261202-100000" / "eval.json")
    explicit = write_json(tmp_path / "mine.json", eval_report())
    assert wf.find_baseline(str(history), explicit=explicit) == explicit
    assert wf.find_baseline(str(tmp_path / "empty")) is None
    with pytest.raises(wf.FeedbackError):
        wf.find_baseline(str(history), explicit=str(tmp_path / "nope.json"))


# ---------------------------------------------------------------- run：端到端（stub 子进程）

class StubRunner(object):
    """替身外部命令：记录每次调用，按子命令写出产物，绝不真跑模拟。"""

    def __init__(self, eval_payload, diag_payload, codes=None):
        self.eval_payload = eval_payload
        self.diag_payload = diag_payload
        self.codes = dict(codes or {})
        self.calls = []

    def __call__(self, args, cwd=None, env=None):
        self.calls.append(list(args))
        script = os.path.basename(args[0])
        command = args[1] if len(args) > 1 else ""
        code = self.codes.get(script, wf.EXIT_OK)
        if script == "air_pvp_export.py" and command == "sync-calibration":
            return code, "同步完成：新增 2 条 / 重复 0 条 / 非法 0 条"
        if script == "pvp_calibration.py" and command in ("eval", "diagnose"):
            payload = self.eval_payload if command == "eval" else self.diag_payload
            out_json = args[args.index("--out-json") + 1]
            out_md = args[args.index("--out-md") + 1]
            write_json(out_json, payload)
            with open(out_md, "w", encoding="utf-8") as stream:
                stream.write("# %s 报告\n" % command)
            return code, "%s 完成" % command
        return code, "stub: %s %s" % (script, command)


def _bench_and_calib(tmp_path):
    records = [make_record("bi_1", sample_id="pvp-1"),
               make_record("bi_2", scene="rank", ready=False, missing=["defender"],
                           opponent="缺守阵的人")]
    bench = build_bench(tmp_path / "bench", records)
    calib = build_calibration(tmp_path / "calib", [sample_of("pvp-1")])
    return bench, calib


def test_run_pipeline_writes_all_artifacts_and_calls_external_commands(tmp_path):
    bench, calib = _bench_and_calib(tmp_path)
    out = tmp_path / "out"
    runner = StubRunner(eval_report(), diag_report([misprediction("pvp-1")]))
    logs = []
    summary, artifacts = wf.run_pipeline(
        bench_dir=bench, calibration_dir=calib, out_dir=str(out),
        history_dir=str(tmp_path / "history"), do_sync=True, runner=runner,
        log=logs.append, seeds="0,1")
    for name in wf.ARTIFACT_NAMES:
        assert name in artifacts, name
        assert os.path.isfile(artifacts[name]), name
    scripts = [(os.path.basename(call[0]), call[1]) for call in runner.calls]
    assert scripts == [("air_pvp_export.py", "sync-calibration"),
                       ("pvp_calibration.py", "eval"),
                       ("pvp_calibration.py", "diagnose")]
    assert any("Step 1/4" in line for line in logs)
    assert any("Step 4/4" in line for line in logs)
    payload = json.loads(open(artifacts["summary.json"], encoding="utf-8").read())
    assert payload["kind"] == wf.SUMMARY_KIND
    assert payload["evaluation"]["evaluated"] == 27
    assert payload["gate"]["status"] == "calibrated"
    assert payload["status"]["bench_total"] == 2
    assert payload["status"]["calibration_blocked"] == 1
    assert os.path.isdir(artifacts["history_snapshot"])
    sheet = open(artifacts["next_week_fix_sheet.md"], encoding="utf-8").read()
    assert "下周修复单草稿" in sheet
    assert "88.89%" in sheet and "0.1104" in sheet
    assert "攻阵推荐 UI 口径提示" in sheet
    assert "模拟参考，不承诺真实胜率" in sheet
    assert "pvp-1" in sheet
    assert "缺守阵的人" in sheet


def test_run_pipeline_second_run_compares_against_first(tmp_path):
    """第一次没有基线；第二次自动把第一次的快照当基线并算出增量。"""
    bench, calib = _bench_and_calib(tmp_path)
    history = str(tmp_path / "history")
    first = StubRunner(eval_report(), diag_report([misprediction("pvp-old")]))
    summary1, _ = wf.run_pipeline(bench_dir=bench, calibration_dir=calib,
                                  out_dir=str(tmp_path / "out1"), history_dir=history,
                                  do_sync=False, runner=first, log=lambda text: None)
    assert summary1["comparison"] is None
    second = StubRunner(eval_report(accuracy=0.92, brier=0.1000, evaluated=30, correct=28),
                        diag_report([misprediction("pvp-new", prob=0.1)]))
    summary2, artifacts2 = wf.run_pipeline(bench_dir=bench, calibration_dir=calib,
                                           out_dir=str(tmp_path / "out2"), history_dir=history,
                                           do_sync=False, runner=second,
                                           log=lambda text: None)
    comparison = summary2["comparison"]
    assert comparison is not None
    assert comparison["samples_delta"] == 3
    assert [case["sample_id"] for case in comparison["new_wrong"]] == ["pvp-new"]
    assert [case["sample_id"] for case in comparison["fixed"]] == ["pvp-old"]
    sheet = open(artifacts2["next_week_fix_sheet.md"], encoding="utf-8").read()
    assert "新增错判场（本周新出现）" in sheet
    assert "+0.00 pp" not in sheet and "+3.11 pp" in sheet


def test_run_pipeline_honours_explicit_baseline(tmp_path):
    bench, calib = _bench_and_calib(tmp_path)
    baseline = write_json(tmp_path / "old_eval.json", eval_report(accuracy=0.5, brier=0.3))
    runner = StubRunner(eval_report(), diag_report([misprediction("pvp-1")]))
    summary, _artifacts = wf.run_pipeline(
        bench_dir=bench, calibration_dir=calib, out_dir=str(tmp_path / "out"),
        history_dir=str(tmp_path / "history"), baseline=baseline, do_sync=False,
        runner=runner, log=lambda text: None)
    comparison = summary["comparison"]
    assert comparison["baseline_path"] == baseline
    assert comparison["accuracy_delta"] > 0
    assert comparison["brier_delta"] < 0


def test_run_pipeline_no_sync_skips_sync_command(tmp_path):
    bench, calib = _bench_and_calib(tmp_path)
    runner = StubRunner(eval_report(), diag_report())
    wf.run_pipeline(bench_dir=bench, calibration_dir=calib, out_dir=str(tmp_path / "out"),
                    history_dir=str(tmp_path / "history"), do_sync=False, runner=runner,
                    log=lambda text: None)
    assert not any(call[1] == "sync-calibration" for call in runner.calls)


def test_run_pipeline_raises_pipeline_error_on_failed_eval(tmp_path):
    bench, calib = _bench_and_calib(tmp_path)
    runner = StubRunner(eval_report(), diag_report(),
                        codes={"pvp_calibration.py": wf.EXIT_PIPELINE})
    with pytest.raises(wf.FeedbackError) as info:
        wf.run_pipeline(bench_dir=bench, calibration_dir=calib, out_dir=str(tmp_path / "out"),
                        history_dir=str(tmp_path / "history"), do_sync=False, runner=runner,
                        log=lambda text: None)
    assert info.value.code == wf.EXIT_PIPELINE


def test_run_pipeline_never_writes_inside_repo(tmp_path):
    """所有默认目录都在系统临时目录下，绝不指向仓库的 data/。"""
    import tempfile
    temp_root = os.path.abspath(tempfile.gettempdir())
    assert "aoqi_weekend_feedback" in wf.default_out_dir()
    assert os.path.abspath(wf.default_out_dir()).startswith(temp_root)
    assert not os.path.abspath(wf.default_out_dir()).startswith(os.path.abspath(ROOT))
    assert not os.path.abspath(wf.default_history_dir()).startswith(os.path.abspath(ROOT))


# ---------------------------------------------------------------- 修复单内容

def test_render_fix_sheet_reports_gate_and_ui_caveat_without_baseline():
    status = {"bench": {"total": 39, "calibration_ready": 32, "calibration_blocked": 7,
                        "by_scene": {"arena": 30, "legend": 0, "rank": 9, "unknown": 0}},
              "calibration": {"samples": 32, "unsynced_ready": 2},
              "blocked": []}
    summary = wf.build_summary(status, eval_report(), diag_report([misprediction("pvp-x")]),
                               None, {"out_dir": "C:/tmp/x", "bench_dir": "b",
                                      "calibration_dir": "c", "seeds": "0,1",
                                      "artifacts": {}, "min_samples": 20})
    sheet = wf.render_fix_sheet(summary, None)
    assert "已评估场次 | 27" in sheet
    assert "胜负判对率 | 88.89%" in sheet
    assert "Brier 分数 | 0.1104" in sheet
    assert "calibrated" in sheet
    assert "无法分类" in sheet
    assert "sync-calibration" in sheet
    assert "下一周推荐行动" in sheet


def test_render_fix_sheet_marks_failing_gate():
    status = {"bench": {"total": 5, "calibration_ready": 5, "calibration_blocked": 0,
                        "by_scene": {}},
              "calibration": {"samples": 5, "unsynced_ready": 0}, "blocked": []}
    summary = wf.build_summary(status, eval_report(accuracy=0.5, brier=0.25, evaluated=5,
                                                  correct=2, wrong=3,
                                                  gate_status="insufficient_samples"),
                               diag_report(), None,
                               {"out_dir": "C:/tmp/x", "artifacts": {}, "min_samples": 20})
    sheet = wf.render_fix_sheet(summary, None)
    assert "是否 ≥ 20 场：否" in sheet
    assert "是否达 85%–90%：否" in sheet
    assert "insufficient_samples" in sheet


# ---------------------------------------------------------------- live 透传

def test_live_passthrough_forwards_arguments_and_prints_hints(capsys):
    calls = []

    def runner(args, cwd=None, env=None):
        calls.append(list(args))
        return wf.EXIT_OK, "采集日志"

    code = wf.live_passthrough(["--seconds", "30", "--once"], runner=runner)
    assert code == wf.EXIT_OK
    assert calls == [[os.path.join("tools", "air_pvp_export.py"), "live",
                      "--seconds", "30", "--once"]]
    out = capsys.readouterr().out
    assert "python tools/weekend_feedback.py run" in out
    assert "采集已结束" in out


def test_live_passthrough_reports_nonzero_exit(capsys):
    def runner(args, cwd=None, env=None):
        return wf.EXIT_IO, "找不到游戏窗口"

    code = wf.live_passthrough([], runner=runner)
    assert code == wf.EXIT_IO
    out = capsys.readouterr().out
    assert "非正常结束" in out


def test_cli_main_routes_live_before_argparse(monkeypatch):
    """`live` 后面的参数不属于本工具，必须整段透传（不能被 argparse 拦下）。"""
    captured = {}

    def fake_live(argv, runner=None):
        captured["argv"] = list(argv)
        return wf.EXIT_OK

    monkeypatch.setattr(wf, "live_passthrough", fake_live)
    assert wf.main(["live", "--seconds", "5", "--pid", "1234"]) == wf.EXIT_OK
    assert captured["argv"] == ["--seconds", "5", "--pid", "1234"]


def test_cli_status_and_run_dispatch(tmp_path, monkeypatch, capsys):
    bench, calib = _bench_and_calib(tmp_path)
    assert wf.main(["status", "--bench-dir", bench, "--calibration-dir", calib]) == wf.EXIT_OK
    out = capsys.readouterr().out
    assert "实采总场次：2 场" in out
    assert wf.main(["status", "--bench-dir", bench, "--calibration-dir", calib, "--json"]) == wf.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["bench"]["total"] == 2

# ---------------------------------------------------------------- Wave 11C Stage 4.3：--bench-dir 透传

def test_diagnose_passes_bench_dir_to_cli(tmp_path):
    """`bench_dir` 必须透传成 `--bench-dir`：否则 diagnose 找不到 battles/<record_key>/。

    Wave 11C Stage 4.3 的第二个盲区：样本只带 record_key 或失效的绝对 real_battle_path 时，
    `diagnose` 要按只读方式回查基准目录里的战报；weekend_feedback 不传这个目录就白改。
    """
    calls = []

    def runner(argv):
        calls.append(list(argv))
        return 0, "ok"

    wf.diagnose(str(tmp_path / "calib"), "0,1", str(tmp_path / "out"), runner=runner,
                bench_dir=str(tmp_path / "bench"))
    argv = calls[0]
    assert "--bench-dir" in argv
    assert argv[argv.index("--bench-dir") + 1] == str(tmp_path / "bench")
    assert "--run-sim" in argv


def test_diagnose_omits_bench_dir_when_not_given(tmp_path):
    """不传 `bench_dir` 时命令行与旧版一致（默认走 pvp_calibration 自己的 data/pvp_benchmarks）。"""
    calls = []

    def runner(argv):
        calls.append(list(argv))
        return 0, "ok"

    wf.diagnose(str(tmp_path / "calib"), "0,1", str(tmp_path / "out"), runner=runner)
    assert "--bench-dir" not in calls[0]


def test_run_pipeline_forwards_bench_dir_to_diagnose(tmp_path):
    """`run_pipeline` 要把 `bench_dir` 一路传给 diagnose（修复单才有真实分叉可写）。"""
    bench, calib = _bench_and_calib(tmp_path)
    runner = StubRunner(eval_report(), diag_report([misprediction("pvp-1")]))
    wf.run_pipeline(bench_dir=bench, calibration_dir=calib,
                    out_dir=str(tmp_path / "out"),
                    history_dir=str(tmp_path / "history"), do_sync=False,
                    runner=runner, log=lambda text: None)
    diag_calls = [call for call in runner.calls if "diagnose" in " ".join(call)]
    assert diag_calls
    argv = list(diag_calls[0])
    assert "--bench-dir" in argv
    assert argv[argv.index("--bench-dir") + 1] == bench
