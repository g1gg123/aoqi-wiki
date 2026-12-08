# -*- coding: utf-8 -*-
"""D4a 验收（三）：weekend_feedback 的 ML 数据飞轮挂钩（**非破坏性**）。

覆盖任务书的硬要求：

1. `ml_sync_summary` 把真实战报同步进 `data/ml_datasets/real_pvp/`（临时目录，绝不碰仓库）；
2. 按**阵容签名 / 阵型代码**匹配周五推荐阵，算出实战胜率与预测偏差 MAE；
3. 匹配局数不足时不下结论（`enough_samples=False`）；
4. `run_pipeline` 的挂钩是**非破坏性**的：原有四步产物、退出码与 `--no-ml-feedback`
   行为逐位不变；ML 依赖不可用或挂钩内部抛异常时，主流程照常完成；
5. CLI 参数（`--no-ml-feedback` / `--ml-data-dir` / `--weekly-root`）透传正确。
"""
import json
import os

import pytest

from tests.sim import test_weekend_feedback as base

ROOT = base.ROOT
wf = base.wf


def _write_json(path, payload):
    """写一份 JSON（必要时建目录）。"""
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
    return path


def _candidates(week, code, win_rate=0.8, signature=None):
    """一份最小的 candidates.json 载荷（结构与 friday_pipeline 一致）。"""
    return {
        "schema_version": 1, "kind": "aoqi-friday-discover", "week": week,
        "rating": {"grade": "T1", "delta_win_rate": 0.08},
        "recommendations": [{"code": code, "signature": signature or "sig-a",
                            "win_rate": win_rate, "wilson_lower": 0.6,
                            "wilson_upper": 0.9, "total_battles": 30}],
        "complementary": [],
    }


def _bench_with_battles(tmp_path, codes, winners):
    """造若干条就绪战报（每条一个 battles/<key>/ 目录）。"""
    bench = str(tmp_path / "bench")
    os.makedirs(os.path.join(bench, "battles"), exist_ok=True)
    for index, (code, winner) in enumerate(zip(codes, winners)):
        folder = os.path.join(bench, "battles", "b%d" % index)
        os.makedirs(folder, exist_ok=True)
        _write_json(os.path.join(folder, "record.json"), {
            "record_key": "b%d" % index,
            "scene": "rank", "calibration_ready": True,
            "attacker_formation_code": code, "own_team_id": 0, "winner": winner,
            "created_at": 1700000000 + index,
        })
        _write_json(os.path.join(folder, "defender.json"), {
            "uid": 500 + index, "name": "对手%d" % index,
            "cf": {"ps": "1#%d#0#0#0#0#0#0" % (7100 + index,)},
            "records": {"%d" % (7100 + index): {"id": 7100 + index, "r": 7000}},
        })
    return bench


# ---------------------------------------------------------------- 1. 同步与核验

def test_ml_sync_summary_imports_battles_and_matches_predictions(tmp_path):
    """真实战报入库 + 按代码匹配周五推荐阵 -> 实战胜率 / 预测胜率 / MAE。"""
    code = "AQtestLEGEND"
    bench = _bench_with_battles(tmp_path, [code] * 6, [0, 0, 0, 1, 1, 1])
    weekly = tmp_path / "weekly"
    _write_json(str(weekly / "2026-12-06" / "discover" / "candidates.json"),
                _candidates("2026-12-06", code, win_rate=0.9))
    ml_dir = str(tmp_path / "ml_datasets")
    summary = wf.ml_sync_summary(bench_dir=bench, ml_data_dir=ml_dir,
                                weekly_root=str(weekly))
    assert summary["ok"] is True, summary
    assert summary["import"]["imported"] == 6, summary["import"]
    assert summary["matched"] == 6
    assert summary["real_win_rate"] == pytest.approx(0.5)
    assert summary["predicted_win_rate"] == pytest.approx(0.9)
    # 预测 0.9、真实一半胜一半负：|0.9-1|=0.1 与 |0.9-0|=0.9 各 3 场 -> MAE 0.5
    assert summary["enough_samples"] is True
    assert summary["weeks"][0]["rating"] == "T1"
    real = os.path.join(ml_dir, "real_pvp", "real_battles.parquet")
    assert os.path.isfile(real), "真实战报必须落盘到 real_pvp/real_battles.parquet"


def test_ml_sync_summary_reports_insufficient_samples(tmp_path):
    """匹配局数不足时 enough_samples=False（只作参考，不下结论）。"""
    code = "AQfewLEGEND"
    bench = _bench_with_battles(tmp_path, [code] * 2, [0, 1])
    weekly = tmp_path / "weekly"
    _write_json(str(weekly / "w1" / "discover" / "candidates.json"),
                _candidates("w1", code))
    summary = wf.ml_sync_summary(bench_dir=bench,
                                ml_data_dir=str(tmp_path / "ml"),
                                weekly_root=str(weekly))
    assert summary["matched"] == 2
    assert summary["enough_samples"] is False


def test_ml_sync_summary_without_weekly_products(tmp_path):
    """没有周五发现产物时 ok=True 但给出中文原因（不抛）。"""
    bench = _bench_with_battles(tmp_path, ["AQxLEGEND"], [0])
    summary = wf.ml_sync_summary(bench_dir=bench,
                                ml_data_dir=str(tmp_path / "ml"),
                                weekly_root=str(tmp_path / "empty"))
    assert summary["ok"] is True
    assert summary["weeks"] == []
    assert "没有找到周五发现产物" in summary["reason"]


def test_ml_sync_summary_ignores_foreign_json(tmp_path):
    """不是周五产物的 JSON（kind 不对）必须被忽略。"""
    bench = _bench_with_battles(tmp_path, ["AQxLEGEND"], [0])
    weekly = tmp_path / "weekly"
    _write_json(str(weekly / "w" / "discover" / "candidates.json"),
                {"kind": "something-else", "recommendations": []})
    summary = wf.ml_sync_summary(bench_dir=bench,
                                ml_data_dir=str(tmp_path / "ml"),
                                weekly_root=str(weekly))
    assert summary["ok"] is True
    assert summary["weeks"] == []


def test_ml_sync_summary_never_raises_on_broken_candidates(tmp_path):
    """坏 JSON 只跳过（不抛），其余周照常核验。"""
    code = "AQokLEGEND"
    bench = _bench_with_battles(tmp_path, [code], [0])
    weekly = tmp_path / "weekly"
    broken = weekly / "bad" / "discover" / "candidates.json"
    os.makedirs(os.path.dirname(str(broken)), exist_ok=True)
    with open(str(broken), "w", encoding="utf-8") as stream:
        stream.write("{not json")
    _write_json(str(weekly / "good" / "discover" / "candidates.json"),
                _candidates("good", code))
    summary = wf.ml_sync_summary(bench_dir=bench,
                                ml_data_dir=str(tmp_path / "ml"),
                                weekly_root=str(weekly))
    assert summary["ok"] is True
    assert len(summary["weeks"]) == 1
    assert summary["weeks"][0]["week"] == "good"


def test_format_ml_summary_text():
    """摘要文本包含关键数字；失败时写「跳过」。"""
    text = wf.format_ml_summary({
        "ok": True, "import": {"scanned": 6, "imported": 6, "skipped": 0, "rows": 6},
        "weeks": [{"week": "w1", "matched": 6, "real_win_rate": 0.5,
                   "predicted_win_rate": 0.9, "mae": 0.4, "rating": "T1",
                   "predicted": 1}],
        "matched": 6, "enough_samples": True})
    assert "真实战报入库" in text and "匹配 6 局" in text
    assert "MAE 0.4000" in text and "T1" in text
    failed = wf.format_ml_summary({"ok": False, "reason": "缺少 ML 依赖"})
    assert "跳过" in failed and "缺少 ML 依赖" in failed


# ---------------------------------------------------------------- 2. 非破坏性挂钩

def _bench_and_calib(tmp_path):
    """复用基础测试的夹具（bench + calibration）。"""
    return base._bench_and_calib(tmp_path)


def test_run_pipeline_writes_ml_feedback_summary(tmp_path):
    """run_pipeline 跑完四步后写 summary.ml_feedback（并保留原有全部产物）。"""
    bench, calib = _bench_and_calib(tmp_path)
    code = "AQhookLEGEND"
    weekly = tmp_path / "weekly"
    _write_json(str(weekly / "w1" / "discover" / "candidates.json"),
                _candidates("w1", code, win_rate=0.7))
    ml_dir = tmp_path / "ml"
    runner = base.StubRunner(base.eval_report(), base.diag_report([]))
    summary, artifacts = wf.run_pipeline(
        bench_dir=bench, calibration_dir=calib, out_dir=str(tmp_path / "out"),
        history_dir=str(tmp_path / "history"), do_sync=False, runner=runner,
        log=lambda text: None, ml_feedback=True, ml_data_dir=str(ml_dir),
        weekly_root=str(weekly))
    for name in wf.ARTIFACT_NAMES:
        assert name in artifacts, name
        assert os.path.isfile(artifacts[name]), name
    assert "ml_feedback" in summary
    assert summary["ml_feedback"]["ok"] is True
    payload = json.loads(open(artifacts["summary.json"], encoding="utf-8").read())
    assert payload["kind"] == wf.SUMMARY_KIND
    assert payload["ml_feedback"]["ok"] is True, "summary.json 里也要有 ml_feedback"


def test_run_pipeline_ml_feedback_off_keeps_old_behaviour(tmp_path):
    """ml_feedback=False 时完全不碰 ML 目录（旧调用方行为逐位不变）。"""
    bench, calib = _bench_and_calib(tmp_path)
    ml_dir = tmp_path / "ml"
    runner = base.StubRunner(base.eval_report(), base.diag_report([]))
    summary, _artifacts = wf.run_pipeline(
        bench_dir=bench, calibration_dir=calib, out_dir=str(tmp_path / "out"),
        history_dir=str(tmp_path / "history"), do_sync=False, runner=runner,
        log=lambda text: None, ml_feedback=False, ml_data_dir=str(ml_dir))
    assert "ml_feedback" not in summary
    assert not os.path.exists(str(ml_dir)), "关掉挂钩时不许创建 ML 目录"


def test_run_pipeline_survives_ml_failure(tmp_path, monkeypatch):
    """挂钩内部抛异常时主流程照常完成（只记 reason）。"""
    bench, calib = _bench_and_calib(tmp_path)
    runner = base.StubRunner(base.eval_report(), base.diag_report([]))

    def boom(*_a, **_k):
        raise RuntimeError("模拟 ML 崩溃")

    monkeypatch.setattr(wf, "ml_sync_summary", boom)
    summary, artifacts = wf.run_pipeline(
        bench_dir=bench, calibration_dir=calib, out_dir=str(tmp_path / "out"),
        history_dir=str(tmp_path / "history"), do_sync=False, runner=runner,
        log=lambda text: None, ml_feedback=True)
    assert summary["ml_feedback"]["ok"] is False
    assert "RuntimeError" in summary["ml_feedback"]["reason"]
    for name in wf.ARTIFACT_NAMES:
        assert os.path.isfile(artifacts[name]), name


def test_run_pipeline_ml_feedback_never_breaks_exit_code(tmp_path, monkeypatch):
    """ML 依赖完全不可用（import 失败）也不影响主流程与门禁结论。"""
    import builtins

    bench, calib = _bench_and_calib(tmp_path)
    runner = base.StubRunner(base.eval_report(), base.diag_report([]))
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("aoqi_sim.ml"):
            raise ImportError("没有装 ML 依赖")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    summary, artifacts = wf.run_pipeline(
        bench_dir=bench, calibration_dir=calib, out_dir=str(tmp_path / "out"),
        history_dir=str(tmp_path / "history"), do_sync=False, runner=runner,
        log=lambda text: None, ml_feedback=True)
    monkeypatch.undo()
    assert summary["ml_feedback"]["ok"] is False
    assert "缺少 ML 依赖" in summary["ml_feedback"]["reason"]
    assert summary["evaluation"]["evaluated"] == 27
    assert os.path.isfile(artifacts["summary.json"])


def test_cli_run_forwards_ml_options(tmp_path, monkeypatch):
    """CLI 的 --no-ml-feedback / --ml-data-dir / --weekly-root 透传到 run_pipeline。"""
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return {"evaluation": {}, "gate": {}}, {}

    monkeypatch.setattr(wf, "run_pipeline", fake_run_pipeline)
    monkeypatch.setattr(wf, "format_run_text", lambda *_a, **_k: "ok")
    code = wf.main(["run", "--no-ml-feedback", "--ml-data-dir", str(tmp_path),
                    "--weekly-root", str(tmp_path)])
    assert code == wf.EXIT_OK
    assert captured["ml_feedback"] is False
    assert captured["ml_data_dir"] == str(tmp_path)
    assert captured["weekly_root"] == str(tmp_path)

    captured.clear()
    wf.main(["run"])
    assert captured["ml_feedback"] is True, "默认开启（非破坏前提下的增量增强）"
