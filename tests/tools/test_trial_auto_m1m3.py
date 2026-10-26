# -*- coding: utf-8 -*-
"""精灵试用跑批 M1～M3 工具补齐（2026-10-26）的单元测试。

覆盖规格 `docs/research/2026-10-26-精灵试用跑批M1至M3工具补齐规格.md` 的 3.1～3.6：

- 单场计时（`runner.Deps.clock` / `timing` 逐键、失败场只带已记录的部分、清单透传）；
- 停抓包方式（`window`/`battle_end`、`capture_seconds` 校验、清单字段、命令行参数）；
- 跳过战斗（`ui_trial.BATTLE_SKIP` 可选坐标、两种模式下的点击时机、点击失败只记日志）；
- 故意错配调试开关（`wrap_skip_import` 单测 + 假依赖整场跑 + `confirm_setup` 提示行）；
- `manual_check.import_loop`（交替、失败后继续、`LeftTrial` 停止、用户输入 n、写日志）；
- `br_timing.py`（战报跨段取后一个包的到达时间、没战报退出码 3、manifest 差值、结论行）。

全部用合成数据：点击、抓包、解析、时钟一律是假的；不碰真实游戏 / 网络 / pktmon，
也不读 `capture/`、`output/`、`cache/`。
"""
import json
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tests.client import netbuild                                  # noqa: E402
from tests.tools.test_trial_auto import (FakeClicker, FakeDeps, _batch_obj,  # noqa: E402
                                         _code, _experiment)
from tools.trial_auto import batch as batch_mod                    # noqa: E402
from tools.trial_auto import br_timing, manual_check, runner, ui_trial  # noqa: E402
from tools.trial_auto import run_batch as run_batch_mod            # noqa: E402


# ---------------------------------------------------------------- 测试数据
def _one_experiment_batch():
    """一条实验（代码与 `FakeDeps` 默认的合成战报一致，能核对通过）。"""
    return batch_mod.parse_batch(_batch_obj(names=("trial-a",)))


def _counter_clock(start=1000.0, step=1.0):
    """递增的假时钟：每次调用返回一个更大的墙钟秒数（用来验证计时点的先后）。"""
    state = {"value": start - step}

    def _clock():
        state["value"] += step
        return round(state["value"], 3)

    return _clock


def _manifest(tmp_path):
    return json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))


# ================================================================ 3.1 单场计时
def test_clock_default_is_time_time():
    # 缺省 clock 必须是墙钟秒（与 pcapng 包时间戳同一时钟，M2 对账用）
    assert runner.Deps().clock is time.time


def test_run_batch_success_records_timing_order_and_manifest(tmp_path):
    deps = FakeDeps(clock=_counter_clock())
    outcome = runner.run_batch(_one_experiment_batch(), deps, str(tmp_path))

    timing = outcome["results"][0]["timing"]
    assert list(timing) == ["setup_ok", "imported", "capture_started", "battle_clicked",
                            "battle_entered", "capture_stopped"]
    values = [timing[key] for key in timing]
    assert values == sorted(values)
    assert len(set(values)) == len(values)
    # window 模式没有「战斗结束」计时点；没开跳过也没有 skip_clicked
    assert "battle_ended" not in timing and "skip_clicked" not in timing
    # 逐场明细与清单原样带上 timing，不新增汇总字段
    assert _manifest(tmp_path)["experiments"][0]["runs"][0]["timing"] == timing
    assert "timing" not in outcome


def test_run_one_carries_timing_in_runs_without_summary_field(tmp_path):
    result = runner.run_one(_experiment(), [8000], FakeDeps(clock=_counter_clock()),
                            str(tmp_path))

    assert result["status"] == "found"
    assert "timing" in result["runs"][0]
    assert "timing" not in result          # 3.1 第 3 条：不新增汇总字段


def test_run_one_failure_keeps_partial_timing(tmp_path):
    # 等「进入战斗」失败：有前四个计时点 + 收尾停抓包，没有 battle_entered/battle_ended
    deps = FakeDeps(clock=_counter_clock(),
                    state_results={ui_trial.STATE_BATTLE_RUNNING: False})
    outcome = runner.run_batch(_one_experiment_batch(), deps, str(tmp_path))

    run = outcome["results"][0]
    assert run["failure_kind"] == "other"
    assert list(run["timing"]) == ["setup_ok", "imported", "capture_started",
                                   "battle_clicked", "capture_stopped"]


def test_precheck_failure_timing_is_empty(tmp_path):
    batch = batch_mod.parse_batch({"name": "坏代码批次", "experiments": [
        {"name": "trial-a", "left_code": "坏代码", "right_code": _code((6402,))}]})
    outcome = runner.run_batch(batch, FakeDeps(clock=_counter_clock()), str(tmp_path))

    assert outcome["results"][0]["timing"] == {}
    assert _manifest(tmp_path)["experiments"][0]["runs"][0]["timing"] == {}


# ================================================================ 3.2 停抓包方式
def test_capture_stop_constants():
    assert runner.CAPTURE_STOP_MODES == ("window", "battle_end")
    assert runner.CAPTURE_STOP_MODE == "window"
    assert runner.BATTLE_END_TIMEOUT == 120.0


def test_window_mode_uses_capture_seconds_and_manifest_fields(tmp_path):
    deps = FakeDeps()
    outcome = runner.run_batch(_one_experiment_batch(), deps, str(tmp_path),
                               capture_seconds=1.5)

    assert outcome["results"][0]["status"] == "found"
    assert deps.sleeps == [1.5]
    manifest = _manifest(tmp_path)
    assert manifest["capture_stop"] == "window"
    assert manifest["capture_seconds"] == 1.5


def test_window_mode_default_seconds_unchanged(tmp_path):
    # 不给任何新参数时行为与以前一致：还是等 BATTLE_CAPTURE_SECONDS
    deps = FakeDeps()
    runner.run_batch(_one_experiment_batch(), deps, str(tmp_path))

    assert deps.sleeps == [runner.BATTLE_CAPTURE_SECONDS]
    manifest = _manifest(tmp_path)
    assert manifest["capture_stop"] == "window"
    assert manifest["capture_seconds"] == runner.BATTLE_CAPTURE_SECONDS


def test_battle_end_mode_waits_for_box_and_writes_none_seconds(tmp_path):
    deps = FakeDeps(state_results={ui_trial.STATE_BATTLE_END: True}, clock=_counter_clock())
    outcome = runner.run_batch(_one_experiment_batch(), deps, str(tmp_path),
                               capture_stop="battle_end")

    run = outcome["results"][0]
    assert run["status"] == "found"
    assert deps.sleeps == []      # battle_end 模式不等固定窗口
    assert ("wait_state", ui_trial.STATE_BATTLE_END, runner.BATTLE_END_TIMEOUT) in deps.calls
    assert "battle_ended" in run["timing"]
    assert run["timing"]["battle_ended"] < run["timing"]["capture_stopped"]
    manifest = _manifest(tmp_path)
    assert manifest["capture_stop"] == "battle_end"
    assert manifest["capture_seconds"] is None


def test_battle_end_timeout_is_other_failure_and_stops_capture(tmp_path):
    deps = FakeDeps(state_results={ui_trial.STATE_BATTLE_END: False}, clock=_counter_clock())
    outcome = runner.run_batch(_one_experiment_batch(), deps, str(tmp_path),
                               capture_stop="battle_end")

    run = outcome["results"][0]
    assert run["status"] == "failed"
    assert run["failure_kind"] == "other"
    assert "战斗结束框" in run["reason"]
    assert "battle_ended" not in run["timing"]
    assert "capture_stopped" in run["timing"]   # 超时也先停了抓包
    assert deps._called("stop_capture")
    assert run["raw"] == deps.raw_path and run["raw_kept"] is True
    assert not deps._called("parse")


def test_battle_end_timeout_survives_stop_capture_error(tmp_path):
    # 超时收尾停抓包失败只记日志，不覆盖原失败原因
    deps = FakeDeps(state_results={ui_trial.STATE_BATTLE_END: False},
                    stop_capture=lambda: (_ for _ in ()).throw(RuntimeError("假停抓包失败")))
    outcome = runner.run_batch(_one_experiment_batch(), deps, str(tmp_path),
                               capture_stop="battle_end")

    run = outcome["results"][0]
    assert "战斗结束框" in run["reason"]
    assert any("收尾停抓包失败" in message for message in deps.logs)


def test_capture_options_reject_bad_values_before_any_dependency(tmp_path):
    deps = FakeDeps()
    with pytest.raises(ValueError) as info:
        runner.run_batch(_one_experiment_batch(), deps, str(tmp_path), capture_stop="bogus")
    assert "停抓包方式" in str(info.value) and "bogus" in str(info.value)

    for bad in (0, -1, 0.0, -2.5, "3", True, False):
        with pytest.raises(ValueError) as info:
            runner.run_batch(_one_experiment_batch(), deps, str(tmp_path),
                             capture_seconds=bad)
        assert "秒数" in str(info.value)
    with pytest.raises(ValueError):
        runner.run_one(_experiment(), [8000], deps, str(tmp_path), capture_stop="nope")
    # 全部拦在开跑之前：一个依赖都没调用
    assert deps.calls == []


def test_resolve_capture_normalizes():
    assert runner._resolve_capture("window", None) == ("window", runner.BATTLE_CAPTURE_SECONDS)
    assert runner._resolve_capture("window", 2) == ("window", 2.0)
    assert runner._resolve_capture("battle_end", None) == ("battle_end", None)
    # battle_end 模式忽略秒数，但给了坏值仍然拒绝
    assert runner._resolve_capture("battle_end", 5) == ("battle_end", None)


def test_cli_capture_options_parse():
    parser = run_batch_mod._build_parser()
    args = parser.parse_args(["--batch", "b.json", "--out", "o"])
    assert args.capture_stop == "window"
    assert args.capture_seconds == runner.BATTLE_CAPTURE_SECONDS
    assert args.skip_battle is False
    assert args.debug_skip_import is None

    args = parser.parse_args(["--batch", "b.json", "--out", "o", "--capture-stop", "battle_end",
                              "--capture-seconds", "12.5", "--skip-battle",
                              "--debug-skip-import", "left", "--debug-skip-import", "right"])
    assert args.capture_stop == "battle_end"
    assert args.capture_seconds == 12.5
    assert args.skip_battle is True
    assert args.debug_skip_import == ["left", "right"]


def test_cli_rejects_bad_capture_arguments():
    parser = run_batch_mod._build_parser()
    for argv in (["--batch", "b.json", "--out", "o", "--capture-seconds", "0"],
                 ["--batch", "b.json", "--out", "o", "--capture-seconds", "-3"],
                 ["--batch", "b.json", "--out", "o", "--capture-seconds", "abc"],
                 ["--batch", "b.json", "--out", "o", "--capture-stop", "bogus"]):
        with pytest.raises(SystemExit) as info:
            parser.parse_args(argv)
        assert info.value.code == 2


def test_dry_run_prints_capture_modes(tmp_path, capsys):
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(_batch_obj(), ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "out"

    code = run_batch_mod.main(["--batch", str(path), "--out", str(out_dir), "--dry-run",
                               "--capture-stop", "battle_end"])
    text = capsys.readouterr().out
    assert code == 0
    assert "停抓包方式：battle_end" in text
    assert "战斗结束" in text
    assert "跳过战斗：关" in text

    code = run_batch_mod.main(["--batch", str(path), "--out", str(out_dir), "--dry-run",
                               "--capture-seconds", "7"])
    text = capsys.readouterr().out
    assert code == 0
    assert "window（进入战斗后 7.0 秒停止抓包）" in text


# ================================================================ 3.3 跳过战斗
def test_battle_skip_registered_but_optional(monkeypatch):
    # M2（2026-10-26）已校准 BATTLE_SKIP；这里临时设回占位，验证「占位不算未校准」
    monkeypatch.setattr(ui_trial, "BATTLE_SKIP", ui_trial.PLACEHOLDER)
    assert ui_trial.BATTLE_SKIP == ui_trial.PLACEHOLDER
    assert "BATTLE_SKIP" in ui_trial._COORDINATE_NAMES
    assert ui_trial._COORDINATE_LABELS["BATTLE_SKIP"] == "战斗中跳过按钮"
    assert "BATTLE_SKIP" in ui_trial._OPTIONAL_COORDINATES
    # 占位不算未校准（可选功能），校准其它坐标后也不该被它拖累
    assert ui_trial.calibration_missing() == []
    assert ui_trial.is_calibrated() is True


def test_calibration_missing_ignores_optional_coordinate(monkeypatch):
    monkeypatch.setattr(ui_trial, "STATE_PROBES", dict(ui_trial.STATE_PROBES))
    missing = ui_trial.calibration_missing()
    assert not any("BATTLE_SKIP" in item for item in missing)
    # 必需坐标缺失时照常报出来（可选坐标不影响这个行为）
    monkeypatch.setattr(ui_trial, "START_BATTLE", ui_trial.PLACEHOLDER)
    missing = ui_trial.calibration_missing()
    assert any("START_BATTLE" in item for item in missing)
    assert not any("BATTLE_SKIP" in item for item in missing)


def test_cli_skip_battle_refused_when_placeholder(tmp_path, capsys, monkeypatch):
    # M2 已校准 BATTLE_SKIP；临时设回占位以覆盖拒绝分支
    monkeypatch.setattr(ui_trial, "BATTLE_SKIP", ui_trial.PLACEHOLDER)
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(_batch_obj(), ensure_ascii=False), encoding="utf-8")
    code = run_batch_mod.main(["--batch", str(path), "--out", str(tmp_path / "out"),
                               "--skip-battle"])
    text = capsys.readouterr().out
    assert code == 2
    assert "BATTLE_SKIP" in text and "占位坐标" in text


def test_skip_battle_window_mode_clicks_after_capture_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_trial, "BATTLE_SKIP", (900, 535))
    deps = FakeDeps(clock=_counter_clock())
    outcome = runner.run_batch(_one_experiment_batch(), deps, str(tmp_path), skip_battle=True)

    run = outcome["results"][0]
    assert run["status"] == "found"
    assert (900, 535) in deps.clicker.clicks
    assert deps.sleeps == [runner.BATTLE_CAPTURE_SECONDS]
    assert run["timing"]["skip_clicked"] > run["timing"]["capture_stopped"]
    assert _manifest(tmp_path)["skip_battle"] is True


def test_skip_battle_battle_end_mode_clicks_immediately_after_entering(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_trial, "BATTLE_SKIP", (900, 535))
    deps = FakeDeps(clock=_counter_clock(), state_results={ui_trial.STATE_BATTLE_END: True})
    outcome = runner.run_batch(_one_experiment_batch(), deps, str(tmp_path),
                               capture_stop="battle_end", skip_battle=True)

    run = outcome["results"][0]
    assert run["status"] == "found"
    timing = run["timing"]
    # 进入战斗 → 立刻点跳过 → 等结束框 → 停抓包（3.3 更新后的口径）
    assert timing["battle_entered"] < timing["skip_clicked"] < timing["battle_ended"]
    assert timing["battle_ended"] < timing["capture_stopped"]
    assert (900, 535) in deps.clicker.clicks
    assert deps.sleeps == []
    assert _manifest(tmp_path)["skip_battle"] is True


def test_skip_battle_default_off_does_not_click(tmp_path):
    deps = FakeDeps(clock=_counter_clock())
    outcome = runner.run_batch(_one_experiment_batch(), deps, str(tmp_path))

    assert deps.clicker.clicks == [ui_trial.START_BATTLE]
    assert "skip_clicked" not in outcome["results"][0]["timing"]
    assert _manifest(tmp_path)["skip_battle"] is False


def test_skip_battle_click_failure_only_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_trial, "BATTLE_SKIP", (900, 535))

    class _Clicker(object):
        def __init__(self):
            self.clicks = []

        def click(self, x, y):
            if (x, y) == (900, 535):
                raise RuntimeError("假点击失败")
            self.clicks.append((x, y))

    deps = FakeDeps(clock=_counter_clock())
    deps.clicker = _Clicker()
    outcome = runner.run_batch(_one_experiment_batch(), deps, str(tmp_path), skip_battle=True)

    run = outcome["results"][0]
    assert run["status"] == "found"                  # 跳过点不到不判失败
    assert "skip_clicked" not in run["timing"]
    assert deps.clicker.clicks == [ui_trial.START_BATTLE]
    assert any("跳过" in message and "失败" in message for message in deps.logs)


# ================================================================ 3.4 故意错配调试开关
def test_wrap_skip_import_skips_only_given_side():
    calls = []
    logs = []

    def paste_import(side, code):
        calls.append((side, code))
        return True

    wrapped = run_batch_mod.wrap_skip_import(paste_import, {"left"}, logs.append)
    assert wrapped("left", "CODE-L") is True
    assert calls == []                                   # 被跳过的一侧一个调用都没有
    assert any("调试：跳过左阵导入（阵容保持游戏里现有的）" in item for item in logs)
    assert wrapped("right", "CODE-R") is True
    assert calls == [("right", "CODE-R")]


def test_wrap_skip_import_without_sides_passes_through():
    calls = []

    def paste_import(side, code):
        calls.append((side, code))
        return "ok"

    for sides in (None, [], ()):
        wrapped = run_batch_mod.wrap_skip_import(paste_import, sides, lambda _m: None)
        assert wrapped("left", "C") == "ok"
    assert calls == [("left", "C")] * 3


def test_debug_skip_import_integration_skips_left_only(tmp_path):
    inner = FakeDeps()
    logs = []
    deps = FakeDeps(paste_import=run_batch_mod.wrap_skip_import(inner.paste_import, {"left"},
                                                                logs.append),
                    log=logs.append)
    outcome = runner.run_batch(_one_experiment_batch(), deps, str(tmp_path))

    assert outcome["results"][0]["status"] == "found"    # import_ok 照常检查
    left_calls = [call for call in inner.calls if call[0] == "paste_import" and call[1] == "left"]
    right_calls = [call for call in inner.calls
                   if call[0] == "paste_import" and call[1] == "right"]
    assert left_calls == [] and len(right_calls) == 1
    assert any("跳过左阵导入" in message for message in logs)


def test_debug_skip_lines_text():
    assert run_batch_mod.debug_skip_lines(None) == []
    assert run_batch_mod.debug_skip_lines([]) == []
    line = run_batch_mod.debug_skip_lines(["right"])[0]
    assert "调试开关：跳过右阵导入" in line
    assert "只用于验证错配停批，不能当实验数据" in line
    both = run_batch_mod.debug_skip_lines(["left", "right"])[0]
    assert "跳过左阵、右阵导入" in both


def test_confirm_setup_prints_debug_line_first():
    lines = []
    ok = run_batch_mod.confirm_setup({"whiteboard": None, "manual_setup": ""},
                                     input_fn=lambda _prompt: "", print_fn=lines.append,
                                     skip_import_sides=["left"])
    assert ok is True
    assert lines[0].startswith("调试开关：跳过左阵导入——")
    assert "本批不含白板" in "\n".join(lines[1:])


def test_confirm_setup_without_debug_flag_has_no_debug_line():
    lines = []
    run_batch_mod.confirm_setup({"whiteboard": None, "manual_setup": ""},
                                input_fn=lambda _prompt: "", print_fn=lines.append)
    assert not any("调试开关" in line for line in lines)


def test_dry_run_prints_debug_line(tmp_path, capsys):
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(_batch_obj(), ensure_ascii=False), encoding="utf-8")
    code = run_batch_mod.main(["--batch", str(path), "--out", str(tmp_path / "out"),
                               "--dry-run", "--debug-skip-import", "left"])
    text = capsys.readouterr().out
    assert code == 0
    assert "调试开关：跳过左阵导入——本批结果只用于验证错配停批，不能当实验数据" in text


def test_manifest_records_debug_skip_import(tmp_path):
    batch = _one_experiment_batch()
    batch["debug_skip_import"] = ["left", "right"]
    runner.run_batch(batch, FakeDeps(), str(tmp_path))
    assert _manifest(tmp_path)["debug_skip_import"] == ["left", "right"]

    batch = _one_experiment_batch()
    runner.run_batch(batch, FakeDeps(), str(tmp_path))
    assert _manifest(tmp_path)["debug_skip_import"] == []


# ================================================================ 3.5 import-loop
class LoopDeps(object):
    """`import_loop` 的假依赖：可指定第几次导入失败、第几次 goto 抛 `LeftTrial`。"""

    def __init__(self, fail_calls=(), import_ok_fail_calls=(), goto_left_trial_at=None):
        self.calls = []
        self.goto_calls = 0
        self.attempt = 0
        self.fail_calls = set(fail_calls)
        self.import_ok_fail_calls = set(import_ok_fail_calls)
        self.goto_left_trial_at = goto_left_trial_at

    def goto_trial_setup(self):
        self.goto_calls += 1
        if (self.goto_left_trial_at is not None
                and self.goto_calls >= self.goto_left_trial_at):
            raise ui_trial.LeftTrial("游戏界面退到了大厅")
        return True

    def paste_import(self, side, code):
        self.attempt += 1
        self.calls.append(("paste_import", side, code))
        return self.attempt not in self.fail_calls

    def import_ok(self):
        self.calls.append(("import_ok",))
        return self.attempt not in self.import_ok_fail_calls


def test_import_loop_alternates_codes_and_records_fields():
    deps = LoopDeps()
    result = manual_check.import_loop(deps, "left", ["CODE-A", "CODE-B"], 3,
                                      clock=_counter_clock(), log=lambda _m: None)

    assert [record["label"] for record in result["records"]] == ["A", "B", "A"]
    codes = [call[2] for call in deps.calls if call[0] == "paste_import"]
    assert codes == ["CODE-A", "CODE-B", "CODE-A"]
    for record in result["records"]:
        for key in ("i", "label", "paste_import", "import_ok", "seconds", "state_after"):
            assert key in record
    assert [record["i"] for record in result["records"]] == [1, 2, 3]
    assert result["side"] == "left"
    assert result["codes"] == {"A": "CODE-A", "B": "CODE-B"}
    assert result["summary"] == {"total": 3, "ok": 3, "failed": 0, "user_mismatch": 0,
                                 "mean_seconds": 1.0, "max_seconds": 1.0,
                                 "min_seconds": 1.0}
    assert result["stopped"] is False and result["stop_reason"] is None
    assert deps.goto_calls == 1       # 开始时先回一次主界面


def test_import_loop_failure_goes_back_then_continues():
    deps = LoopDeps(fail_calls={1})
    result = manual_check.import_loop(deps, "left", ["A", "B"], 3,
                                      clock=_counter_clock(), log=lambda _m: None)

    assert [record["paste_import"] for record in result["records"]] == [False, True, True]
    assert [record["import_ok"] for record in result["records"]] == [False, True, True]
    assert deps.goto_calls == 2       # 开始 1 次 + 第 1 次失败后补 1 次
    assert result["summary"]["ok"] == 2 and result["summary"]["failed"] == 1
    assert result["stopped"] is False


def test_import_loop_import_ok_failure_also_goes_back():
    deps = LoopDeps(import_ok_fail_calls={2})
    result = manual_check.import_loop(deps, "right", ["A", "B"], 2,
                                      clock=_counter_clock(), log=lambda _m: None)

    second = result["records"][1]
    assert second["paste_import"] is True and second["import_ok"] is False
    assert deps.goto_calls == 2
    assert result["summary"]["failed"] == 1
    assert [call[1] for call in deps.calls if call[0] == "paste_import"] == ["right", "right"]


def test_import_loop_stops_when_goto_raises_left_trial():
    # 开始时 goto 成功、第 1 次失败后回主界面时退到大厅 → 停止，只记 1 次
    deps = LoopDeps(fail_calls={1}, goto_left_trial_at=2)
    result = manual_check.import_loop(deps, "left", ["A", "B"], 5,
                                      clock=_counter_clock(), log=lambda _m: None)

    assert result["stopped"] is True
    assert "大厅" in result["stop_reason"]
    assert len(result["records"]) == 1
    assert result["summary"]["total"] == 1 and result["summary"]["failed"] == 1


def test_import_loop_initial_goto_left_trial_records_nothing():
    deps = LoopDeps(goto_left_trial_at=1)
    result = manual_check.import_loop(deps, "left", ["A", "B"], 2,
                                      clock=_counter_clock(), log=lambda _m: None)

    assert result["records"] == []
    assert result["stopped"] is True and "大厅" in result["stop_reason"]
    assert deps.calls == []


def test_import_loop_user_input_n_marks_mismatch():
    prompts = []
    answers = iter(["", "n"])

    def input_fn(prompt):
        prompts.append(prompt)
        return next(answers)

    result = manual_check.import_loop(LoopDeps(), "right", ["A", "B"], 2, pause_every=1,
                                      input_fn=input_fn, clock=_counter_clock(),
                                      log=lambda _m: None)

    assert "user_mismatch" not in result["records"][0]
    assert result["records"][1]["user_mismatch"] is True
    assert result["summary"]["user_mismatch"] == 1
    assert len(prompts) == 2
    assert "请看一眼游戏里右阵是否是代码A的精灵" in prompts[0]
    assert "请看一眼游戏里右阵是否是代码B的精灵" in prompts[1]


def test_import_loop_state_of_used_for_state_after():
    result = manual_check.import_loop(LoopDeps(), "left", ["A", "B"], 2,
                                      clock=_counter_clock(), log=lambda _m: None,
                                      state_of=lambda: ui_trial.STATE_TRIAL_SETUP)
    assert [record["state_after"] for record in result["records"]] == \
        [ui_trial.STATE_TRIAL_SETUP] * 2

    # 没注入 state_of 时记 None（拿不到界面状态，不伪造）
    result = manual_check.import_loop(LoopDeps(), "left", ["A", "B"], 1,
                                      clock=_counter_clock(), log=lambda _m: None)
    assert result["records"][0]["state_after"] is None


def test_import_loop_summary_lines_text():
    result = {"records": [], "stopped": True, "stop_reason": "游戏界面退到了大厅",
              "summary": {"ok": 3, "failed": 1, "user_mismatch": 2,
                          "mean_seconds": 2.0, "max_seconds": 3.5, "min_seconds": 1.25}}
    text = "\n".join(manual_check.import_loop_lines(result))
    assert "成功 3 次" in text and "失败 1 次" in text and "用户标错配 2 次" in text
    assert "平均 2.00 秒" in text and "最长 3.50 秒" in text and "最短 1.25 秒" in text
    assert "游戏界面退到了大厅" in text


def test_import_loop_write_result_is_atomic_json(tmp_path):
    path = tmp_path / "sub" / "import-loop.json"
    result = {"side": "left", "codes": {"A": "a", "B": "b"},
              "records": [{"i": 1, "label": "A"}],
              "summary": manual_check._loop_summary([]), "stopped": False,
              "stop_reason": None}
    assert manual_check.write_result(str(path), result) == str(path)
    assert json.loads(path.read_text(encoding="utf-8")) == result
    assert not (tmp_path / "sub" / "import-loop.json.tmp").exists()


def test_parse_import_loop_args():
    side, codes, options = manual_check._parse_import_loop_args(
        ["left", "CODE-A", "CODE-B", "--times", "4", "--pause-every", "2",
         "--log", "x.json"])
    assert side == "left"
    assert codes == ["CODE-A", "CODE-B"]
    assert options == {"times": 4, "pause_every": 2, "log": "x.json"}

    side, codes, options = manual_check._parse_import_loop_args(["right", "A", "B"])
    assert side == "right" and codes == ["A", "B"]
    assert options == {"times": 10, "pause_every": 0, "log": None}


@pytest.mark.parametrize("argv", [
    ["left", "A"],                                    # 少代码
    ["middle", "A", "B"],                             # 侧不对
    ["left", "A", "B", "--times", "0"],
    ["left", "A", "B", "--times", "x"],
    ["left", "A", "B", "--pause-every", "-1"],
    ["left", "A", "B", "--pause-every", "x"],
    ["left", "A", "B", "--times"],                    # 缺值
    ["left", "A", "B", "--bogus"],                    # 未知参数
])
def test_parse_import_loop_args_rejects_bad_usage(argv):
    with pytest.raises(ValueError):
        manual_check._parse_import_loop_args(argv)


def test_manual_check_import_loop_command_writes_log(tmp_path, monkeypatch):
    deps = LoopDeps()
    monkeypatch.setattr(manual_check.ui, "game_window",
                        lambda *a, **k: (1, 2, (960, 560)))
    monkeypatch.setattr(manual_check.ui, "Clicker", lambda target, top=None: FakeClicker())
    monkeypatch.setattr(manual_check.ui_trial, "current_state",
                        lambda *a, **k: ui_trial.STATE_TRIAL_SETUP)
    monkeypatch.setattr(manual_check.run_batch, "_build_deps",
                        lambda *a, **k: (deps, lambda: None))
    log_path = tmp_path / "loop.json"

    code = manual_check.main(["import-loop", "left", "A", "B", "--times", "2",
                              "--log", str(log_path)])
    assert code == 0
    saved = json.loads(log_path.read_text(encoding="utf-8"))
    assert saved["side"] == "left"
    assert saved["summary"]["ok"] == 2
    assert len(saved["records"]) == 2


def test_manual_check_import_loop_bad_args_need_no_window(monkeypatch):
    # 参数有误要在找窗口之前就退出 2（现场用起来不至于先报「没找到游戏窗口」）
    def _boom(*_args, **_kwargs):
        raise AssertionError("参数有误时不该去找游戏窗口")

    monkeypatch.setattr(manual_check.ui, "game_window", _boom)
    assert manual_check.main(["import-loop", "left"]) == 2


def test_manual_check_skip_placeholder_returns_2(monkeypatch):
    # M2 已校准 BATTLE_SKIP；临时设回占位以覆盖提示分支
    monkeypatch.setattr(ui_trial, "BATTLE_SKIP", ui_trial.PLACEHOLDER)
    lines = []
    assert manual_check.cmd_skip(1, FakeClicker(), log=lines.append) == 2
    text = "\n".join(lines)
    assert "先在 ui_trial.BATTLE_SKIP 填坐标" in text


def test_manual_check_skip_clicks_and_prints_states(monkeypatch):
    monkeypatch.setattr(ui_trial, "BATTLE_SKIP", (900, 535))
    states = [ui_trial.STATE_BATTLE_RUNNING, ui_trial.STATE_BATTLE_END]

    def current_state(*_args, **_kwargs):
        return states.pop(0) if states else ui_trial.STATE_BATTLE_END

    monkeypatch.setattr(manual_check.ui_trial, "current_state", current_state)
    clicker = FakeClicker()
    lines = []
    assert manual_check.cmd_skip(1, clicker, sleep=lambda _s: None,
                                 log=lines.append) == 0
    assert clicker.clicks == [(900, 535)]
    text = "\n".join(lines)
    assert "点击前界面：战斗中" in text
    assert "点击后界面：战斗结束框" in text


def test_manual_check_skip_cli(monkeypatch):
    monkeypatch.setattr(ui_trial, "BATTLE_SKIP", (900, 535))
    clicker = FakeClicker()
    monkeypatch.setattr(manual_check.ui, "game_window",
                        lambda *a, **k: (1, 2, (960, 560)))
    monkeypatch.setattr(manual_check.ui, "Clicker", lambda target, top=None: clicker)
    monkeypatch.setattr(manual_check.ui_trial, "current_state",
                        lambda *a, **k: ui_trial.STATE_BATTLE_RUNNING)
    assert manual_check.main(["skip"]) == 0
    assert clicker.clicks == [(900, 535)]


# ================================================================ 3.6 br_timing
SERVER = "111.231.140.105"
CLIENT = "192.168.3.8"
BASE_TS_US = 1790863110000000          # 抓包首包（微秒）
BASE_TS = BASE_TS_US / 1000000.0       # 1790863110.0 秒


def _battle_message():
    """一条含战报的假下行消息（`battle_report` 判据：同时含 or 与 fr）。"""
    return {"_cmd": "1019_1_0", "ver": 1, "or": {"team": []}, "fr": []}


def _plain_message():
    return {"_cmd": "2_1_R", "p": {"id": 1}}


def _capture(payloads, ts_us_list, sport=8000, seq=1000):
    """把若干下行负载按 TCP 段造 pcapng（逐包用给定时间戳）。"""
    frames, offset = [], 0
    for payload in payloads:
        frames.append(netbuild.ether(
            netbuild.ip_tcp(SERVER, CLIENT, sport, 63527,
                            (seq + offset) & 0xFFFFFFFF, payload)))
        offset += len(payload)
    return netbuild.pcapng(frames, ts_us=ts_us_list[0], ts_us_list=ts_us_list)


def _split_capture(cut_ratio=0.6, gap_us=1000000):
    """战报消息跨两个 TCP 段，两包时间差 1 秒；返回 `(pcapng 字节, 切点)`。"""
    body = netbuild.POLICY + netbuild.frame(_battle_message())
    cut = int(len(body) * cut_ratio)
    if cut <= len(netbuild.POLICY) or cut >= len(body):
        cut = len(netbuild.POLICY) + 1
    data = _capture([body[:cut], body[cut:]],
                    [BASE_TS_US, BASE_TS_US + gap_us])
    return data, cut


def test_split_capture_helpers_are_sane():
    data, cut = _split_capture()
    assert len(data) > 0
    body = netbuild.POLICY + netbuild.frame(_battle_message())
    assert 0 < cut < len(body)


def test_br_timing_reports_arrival_of_last_segment(tmp_path):
    data, cut = _split_capture()
    result = br_timing.analyze(data, ports=[8000])

    assert result["packet_count"] == 2
    assert result["stream_count"] == 1
    assert result["report_count"] == 1
    report = result["reports"][0]
    assert report["stream"] == 0
    assert report["end"] - 1 >= cut          # 最后一段落在第二个包里
    assert report["arrived_at"] == pytest.approx(BASE_TS + 1.0)
    assert report["since_first_packet"] == pytest.approx(1.0)
    assert result["first_packet"] == pytest.approx(BASE_TS)
    assert result["last_packet"] == pytest.approx(BASE_TS + 1.0)


def test_br_timing_main_writes_out_and_prints(tmp_path, capsys):
    data, _cut = _split_capture()
    path = tmp_path / "cap.pcapng"
    path.write_bytes(data)
    out = tmp_path / "timing.json"

    code = br_timing.main([str(path), "--ports", "8000", "--out", str(out)])
    text = capsys.readouterr().out
    assert code == 0
    assert "含战报消息：1 条" in text
    assert "战报 #1" in text
    assert "抓包开始后 1.00 秒" in text
    assert "没有可用的计时点" in text
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["report_count"] == 1
    assert saved["reports"][0]["arrived_at"] == pytest.approx(BASE_TS + 1.0)


def test_br_timing_exit_code_3_without_report(tmp_path):
    body = netbuild.POLICY + netbuild.frame(_plain_message())
    data = _capture([body], [BASE_TS_US])
    path = tmp_path / "no-report.pcapng"
    path.write_bytes(data)

    assert br_timing.main([str(path), "--ports", "8000"]) == 3


def test_br_timing_ignores_other_ports(tmp_path):
    data, _cut = _split_capture()
    path = tmp_path / "cap.pcapng"
    path.write_bytes(data)

    assert br_timing.main([str(path), "--ports", "8001"]) == 3


def test_br_timing_reads_manifest_and_computes_deltas(tmp_path, capsys):
    data, _cut = _split_capture()
    path = tmp_path / "cap.pcapng"
    path.write_bytes(data)
    manifest = {"experiments": [{"name": "exp", "runs": [
        {"name": "trial-a",
         "timing": {"battle_clicked": BASE_TS - 0.75,
                    "battle_entered": BASE_TS + 0.25}}]}]}
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "timing.json"

    code = br_timing.main([str(path), "--ports", "8000", "--manifest", str(manifest_path),
                           "--run", "trial-a", "--out", str(out)])
    text = capsys.readouterr().out
    assert code == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["deltas"]["battle_entered"] == pytest.approx(0.75)
    assert saved["deltas"]["battle_clicked"] == pytest.approx(1.75)
    assert "br - battle_entered = +0.75" in text
    assert "br - battle_clicked = +1.75" in text
    assert "window 模式至少需要 0.75 秒（建议 2.75 秒）" in text


def test_br_timing_run_not_found_warns_but_exits_0(tmp_path, capsys):
    data, _cut = _split_capture()
    path = tmp_path / "cap.pcapng"
    path.write_bytes(data)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({"experiments": []}), encoding="utf-8")

    code = br_timing.main([str(path), "--ports", "8000",
                           "--manifest", str(manifest_path), "--run", "nope"])
    text = capsys.readouterr().out
    assert code == 0
    assert "没找到场次" in text
    assert "没有可用的计时点" in text


def test_br_timing_late_arrival_has_no_conclusion(tmp_path, capsys):
    data, _cut = _split_capture()
    path = tmp_path / "cap.pcapng"
    path.write_bytes(data)
    manifest = {"experiments": [{"name": "exp", "runs": [
        {"name": "trial-a",
         "timing": {"battle_entered": BASE_TS, "battle_ended": BASE_TS + 0.25}}]}]}
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    code = br_timing.main([str(path), "--ports", "8000",
                           "--manifest", str(manifest_path), "--run", "trial-a"])
    text = capsys.readouterr().out
    assert code == 0
    assert "晚于 battle_ended" in text
    assert "不下「window 模式需要多久」的结论" in text
    assert "至少需要" not in text


def test_br_timing_without_battle_entered_has_no_conclusion(tmp_path, capsys):
    data, _cut = _split_capture()
    path = tmp_path / "cap.pcapng"
    path.write_bytes(data)
    manifest = {"experiments": [{"name": "exp", "runs": [
        {"name": "trial-a", "timing": {"setup_ok": BASE_TS}}]}]}
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    code = br_timing.main([str(path), "--ports", "8000",
                           "--manifest", str(manifest_path), "--run", "trial-a"])
    text = capsys.readouterr().out
    assert code == 0
    assert "没有 battle_entered 计时点" in text
    assert "不下「window 模式需要多久」的结论" in text


def test_br_timing_read_and_format_errors(tmp_path):
    assert br_timing.main([str(tmp_path / "missing.pcapng")]) == 1
    bad = tmp_path / "bad.pcapng"
    bad.write_bytes(b"not a pcapng file")
    assert br_timing.main([str(bad)]) == 1


def test_br_timing_manifest_requires_run(tmp_path, capsys):
    data, _cut = _split_capture()
    path = tmp_path / "cap.pcapng"
    path.write_bytes(data)
    assert br_timing.main([str(path), "--manifest", "m.json"]) == 2
    assert "一起给" in capsys.readouterr().out


def test_br_timing_manifest_read_error(tmp_path):
    data, _cut = _split_capture()
    path = tmp_path / "cap.pcapng"
    path.write_bytes(data)
    bad = tmp_path / "manifest.json"
    bad.write_text("{不是 JSON", encoding="utf-8")
    assert br_timing.main([str(path), "--manifest", str(bad), "--run", "x"]) == 1
    assert br_timing.main([str(path), "--manifest", str(tmp_path / "nope.json"),
                           "--run", "x"]) == 1


def test_arrival_at_handles_gaps_and_bounds():
    arrivals = [(0, 10, 5.0), (12, 20, 9.0)]
    assert br_timing.arrival_at(arrivals, 0) == 5.0
    assert br_timing.arrival_at(arrivals, 9) == 5.0
    assert br_timing.arrival_at(arrivals, 10) is None      # 缺口：时间未知
    assert br_timing.arrival_at(arrivals, 11) is None
    assert br_timing.arrival_at(arrivals, 19) == 9.0
    assert br_timing.arrival_at(arrivals, 20) is None
    assert br_timing.arrival_at([], 0) is None
    assert br_timing.arrival_at(arrivals, -1) is None


def test_collect_flows_keeps_earliest_duplicate_time_and_assembles():
    body = netbuild.POLICY + netbuild.frame(_battle_message())
    first, second = body[:120], body[120:]
    # 第 1、2 个包是同一段的重复（时间不同），第 3 个包接在后面
    ts = [BASE_TS_US, BASE_TS_US + 500000, BASE_TS_US + 1000000]
    frames = [netbuild.ether(netbuild.ip_tcp(SERVER, CLIENT, 8000, 63527, 1000, first)),
              netbuild.ether(netbuild.ip_tcp(SERVER, CLIENT, 8000, 63527, 1000, first)),
              netbuild.ether(netbuild.ip_tcp(SERVER, CLIENT, 8000, 63527,
                                             1120, second))]
    data = netbuild.pcapng(frames, ts_us=ts[0], ts_us_list=ts)

    flows, bounds = br_timing.collect_flows(data, (8000,))
    assert bounds["packet_count"] == 3
    assert bounds["first_packet"] == pytest.approx(BASE_TS)
    assert bounds["last_packet"] == pytest.approx(BASE_TS + 1.0)
    assert len(flows) == 1
    key, segs, times = flows[0]
    assert key == (SERVER, 8000, CLIENT, 63527)
    assert times[1000] == pytest.approx(BASE_TS)   # 重复段取最早时间
    stream, arrivals = br_timing.assemble_flow(key, segs, times)
    assert stream.data[:len(body)] == body
    assert br_timing.arrival_at(arrivals, 0) == pytest.approx(BASE_TS)
    assert br_timing.arrival_at(arrivals, 119) == pytest.approx(BASE_TS)
    assert br_timing.arrival_at(arrivals, 120) == pytest.approx(BASE_TS + 1.0)


def test_has_battle_report_matches_battle_report_criterion():
    assert br_timing.has_battle_report(_battle_message()) is True
    assert br_timing.has_battle_report({"br": {"or": {}, "fr": []}}) is True
    assert br_timing.has_battle_report(_plain_message()) is False
    assert br_timing.has_battle_report({"or": {}}) is False
    assert br_timing.has_battle_report("不是对象") is False


def test_timing_deltas_order_rounding_and_non_numeric():
    timing = {"skip_clicked": 10.0, "battle_entered": 10.25, "setup_ok": 11.0,
              "battle_ended": 12.0, "bad": "x"}
    deltas = br_timing.timing_deltas([{"arrived_at": 11.5}], timing)
    assert list(deltas) == ["setup_ok", "battle_entered", "battle_ended", "skip_clicked"]
    assert deltas == {"setup_ok": 0.5, "battle_entered": 1.25,
                      "battle_ended": -0.5, "skip_clicked": 1.5}
    assert br_timing.timing_deltas([], timing) is None
    assert br_timing.timing_deltas([{"arrived_at": None}], timing) is None
    assert br_timing.timing_deltas([{"arrived_at": 1.0}], {}) is None


def test_conclusion_line_variants():
    assert br_timing.conclusion_line([], None) is None
    assert "缺口" in br_timing.conclusion_line([{"arrived_at": None}],
                                              {"battle_entered": 5.0})
    assert "没有 battle_entered 计时点" in br_timing.conclusion_line(
        [{"arrived_at": 6.0}], {"setup_ok": 1.0})
    # 到达时间未知时先报「缺口」（不下结论），没有 timing 也一样
    assert "缺口" in br_timing.conclusion_line([{"arrived_at": None}], None)
    line = br_timing.conclusion_line([{"arrived_at": 11.0}], {"battle_entered": 10.0})
    assert "battle_entered 之后 1.00 秒到达" in line
    assert "window 模式至少需要 1.00 秒（建议 3.00 秒）" in line
    line = br_timing.conclusion_line([{"arrived_at": 9.0}], {"battle_entered": 10.0})
    assert "早于 battle_entered" in line and "不下" in line
    line = br_timing.conclusion_line([{"arrived_at": 11.0}],
                                     {"battle_entered": 10.0, "battle_ended": 10.5})
    assert "晚于 battle_ended" in line and "不下" in line


def test_load_timing_finds_run_and_handles_missing(tmp_path):
    manifest = {"experiments": [
        {"name": "exp", "runs": [{"name": "a", "timing": {"setup_ok": 1.0}},
                                 {"name": "b"}]}]}
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert br_timing.load_timing(str(path), "a") == {"setup_ok": 1.0}
    assert br_timing.load_timing(str(path), "b") == {}
    assert br_timing.load_timing(str(path), "nope") is None
