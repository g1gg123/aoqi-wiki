# -*- coding: utf-8 -*-
"""aoqi_maa.guard 单测：三档权限、黑名单、熔断、急停。"""
import pytest

from aoqi_maa.guard import (
    CONSUME_BLACKLIST,
    MAX_BATTLES_PER_RUN_HARD_CAP,
    GuardBlockedError,
    GuardState,
    PermissionMode,
    SafetyGuard,
)


def make_guard(mode=PermissionMode.SEMI_AUTO, **kw):
    kw.setdefault("stop_file", None)
    return SafetyGuard(mode=mode, **kw)


def reason_of(guard, op):
    with pytest.raises(GuardBlockedError) as exc:
        guard.check_operation(op)
    return exc.value.reason_code


# ---------------------------------------------------------------- 档位
def test_observe_blocks_all_writes_but_allows_reads():
    g = make_guard(PermissionMode.OBSERVE)
    assert g.check_operation("screencap") is True
    assert g.check_operation("view_defend") is True
    for op in ("click", "input_text", "import_formation", "start_battle"):
        assert reason_of(g, op) == "observe_mode"


def test_semi_auto_blocks_start_battle_with_human_hint():
    g = make_guard(PermissionMode.SEMI_AUTO)
    assert g.check_operation("click") is True
    assert g.check_operation("input_text") is True
    assert g.check_operation("import_formation") is True
    assert reason_of(g, "start_battle") == "needs_human_confirm"


def test_full_auto_allows_start_battle_within_quota():
    g = make_guard(PermissionMode.FULL_AUTO, max_battles_per_run=2)
    assert g.check_operation("start_battle") is True
    g.record_battle_result(True)
    assert g.check_operation("start_battle") is True
    g.record_battle_result(True)
    assert reason_of(g, "start_battle") == "quota_exceeded"


def test_default_mode_is_semi_auto():
    g = SafetyGuard(stop_file=None)
    assert g.mode is PermissionMode.SEMI_AUTO


def test_unknown_operation_rejected():
    g = make_guard()
    with pytest.raises(ValueError):
        g.check_operation("self_destruct")


# ---------------------------------------------------------------- 配额硬上限
def test_max_battles_hard_cap_enforced():
    assert MAX_BATTLES_PER_RUN_HARD_CAP == 20
    with pytest.raises(ValueError):
        make_guard(max_battles_per_run=21)
    with pytest.raises(ValueError):
        make_guard(max_battles_per_run=0)
    make_guard(max_battles_per_run=20)  # 边界值可构造


# ---------------------------------------------------------------- 消费黑名单
def test_each_blacklist_word_pauses_and_blocks_writes():
    for word in CONSUME_BLACKLIST:
        g = make_guard(PermissionMode.FULL_AUTO)
        assert g.check_ocr_texts(["普通文本", "提示：是否%s？" % word]) is True
        assert g.state is GuardState.PAUSED_NEEDS_HUMAN
        # 「确定购买」含「购买」，命中词可能是其子词条，按子串关系断言。
        assert g.last_blacklist_hit in word
        assert reason_of(g, "click") == "paused_needs_human"
        # 只读仍放行（留现场给人看）。
        assert g.check_operation("screencap") is True


def test_clean_ocr_texts_do_not_pause():
    g = make_guard()
    assert g.check_ocr_texts(["竞技场", "剩余次数 3", None, 42]) is False
    assert g.state is GuardState.RUNNING


def test_resume_after_human_confirm_unpauses():
    g = make_guard()
    g.check_ocr_texts(["需要消耗钻石"])
    assert g.state is GuardState.PAUSED_NEEDS_HUMAN
    g.resume()
    assert g.state is GuardState.RUNNING
    assert g.check_operation("click") is True


# ---------------------------------------------------------------- 熔断
def test_consecutive_losses_trips_circuit():
    g = make_guard(PermissionMode.FULL_AUTO, max_consecutive_losses=2)
    g.record_battle_result(False)
    assert g.state is GuardState.RUNNING
    g.record_battle_result(False)
    assert g.state is GuardState.TRIPPED
    assert reason_of(g, "click") == "circuit_open"
    assert reason_of(g, "start_battle") == "circuit_open"


def test_win_resets_consecutive_losses():
    g = make_guard(PermissionMode.FULL_AUTO, max_consecutive_losses=2)
    g.record_battle_result(False)
    g.record_battle_result(True)
    assert g.consecutive_losses == 0
    g.record_battle_result(False)
    assert g.state is GuardState.RUNNING


def test_ui_errors_trip_and_ok_resets():
    g = make_guard(PermissionMode.SEMI_AUTO, max_consecutive_ui_errors=3)
    g.record_ui_error()
    g.record_ui_error()
    g.record_ui_ok()
    assert g.consecutive_ui_errors == 0
    for _ in range(3):
        g.record_ui_error()
    assert g.state is GuardState.TRIPPED


def test_reset_run_clears_trip_and_counts():
    g = make_guard(PermissionMode.FULL_AUTO, max_consecutive_losses=1)
    g.record_battle_result(False)
    assert g.state is GuardState.TRIPPED
    g.reset_run()
    assert g.state is GuardState.RUNNING
    assert g.battles_done == 0


# ---------------------------------------------------------------- 急停
def test_memory_stop_blocks_everything_including_reads():
    g = make_guard()
    g.stop()
    assert g.state is GuardState.STOPPED
    assert reason_of(g, "screencap") == "stopped"
    assert reason_of(g, "click") == "stopped"


def test_stop_file_blocks_operations(tmp_path):
    stop = tmp_path / "STOP"
    g = SafetyGuard(stop_file=str(stop))
    assert g.check_operation("click") is True
    stop.write_text("stop", encoding="utf-8")
    assert g.state is GuardState.STOPPED
    assert reason_of(g, "click") == "stopped"
    stop.unlink()
    assert g.check_operation("click") is True


def test_stop_takes_priority_over_pause_and_trip():
    g = make_guard(PermissionMode.FULL_AUTO, max_consecutive_losses=1)
    g.record_battle_result(False)  # tripped
    g.check_ocr_texts(["钻石"])  # paused
    g.stop()
    assert g.state is GuardState.STOPPED
    assert reason_of(g, "click") == "stopped"
