import datetime
import os

import pytest

from aoqi_client.capture import CaptureError, default_wait, is_admin, run_capture

NOW = datetime.datetime(2026, 10, 1, 22, 5, 9)


class Result:
    def __init__(self, code=0, out=b""):
        self.returncode, self.stdout = code, out


class Runner:
    def __init__(self, fail=None, missing=False):
        self.calls, self.fail, self.missing = [], fail, missing

    def __call__(self, args, **kw):
        self.calls.append(args[1])
        if self.missing:
            raise FileNotFoundError(args[0])
        if args[1] == self.fail:
            return Result(5, "拒绝访问".encode("gbk"))
        return Result()


def test_command_sequence(tmp_path):
    r, waited = Runner(), []
    path = run_capture(str(tmp_path / "cap"), wait=lambda: waited.append(1), runner=r,
                       log=lambda s: None, now=NOW)
    assert r.calls == ["stop", "filter", "filter", "start", "stop", "etl2pcap"]
    assert waited == [1]
    assert path == os.path.abspath(str(tmp_path / "cap" / "roster-20261001-220509.pcapng"))
    assert (tmp_path / "cap").is_dir()


def test_full_arguments(tmp_path):
    seen = []
    run_capture(str(tmp_path), wait=lambda: None, log=lambda s: None, now=NOW,
                runner=lambda args, **kw: seen.append(args) or Result())
    etl = os.path.abspath(str(tmp_path / "roster-20261001-220509.etl"))
    assert seen[0] == ["pktmon", "stop"]
    assert seen[1] == ["pktmon", "filter", "remove"]
    assert seen[2] == ["pktmon", "filter", "add", "AOQI", "-p", "8000"]
    assert seen[3] == ["pktmon", "start", "--capture", "--pkt-size", "0", "-f", etl]
    assert seen[5] == ["pktmon", "etl2pcap", etl, "-o", etl[:-4] + ".pcapng"]


def test_stop_runs_on_interrupt(tmp_path):
    r = Runner()

    def interrupted():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_capture(str(tmp_path), wait=interrupted, runner=r, log=lambda s: None)
    assert r.calls == ["stop", "filter", "filter", "start", "stop"]


def test_command_failure(tmp_path):
    with pytest.raises(CaptureError, match="pktmon start"):
        run_capture(str(tmp_path), wait=lambda: None, runner=Runner(fail="start"), log=lambda s: None)


def test_stale_session_stopped_first_and_stop_failures_tolerated(tmp_path):
    # 审查 Important 2：上次窗口被直接关掉，pktmon 可能还在跑；"未在运行" 时 stop 返回非 0 也不算错
    r = Runner(fail="stop")
    run_capture(str(tmp_path), wait=lambda: None, runner=r, log=lambda s: None)
    assert r.calls == ["stop", "filter", "filter", "start", "stop", "etl2pcap"]


def test_start_failure_still_stops_and_reports_start(tmp_path):
    # start 失败（或执行中被中断）时也要尝试 stop，且报错仍指向 start
    r = Runner(fail="start")
    with pytest.raises(CaptureError, match="pktmon start") as e:
        run_capture(str(tmp_path), wait=lambda: None, runner=r, log=lambda s: None)
    assert r.calls[-1] == "stop"
    assert "pktmon stop" in str(e.value)          # 提示可手动停止


def test_pktmon_missing(tmp_path):
    with pytest.raises(CaptureError, match="找不到 pktmon"):
        run_capture(str(tmp_path), wait=lambda: None, runner=Runner(missing=True), log=lambda s: None)


def test_is_admin_returns_bool():
    assert is_admin() in (True, False)


def test_default_wait_explains_backpack_and_warehouse_capture(monkeypatch):
    prompts = []
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt))
    default_wait()
    assert prompts == ["抓包已开始。可以：① 重新登录游戏（刷新背包）；② 打开精灵仓库，逐只点开要读取的精灵（补仓库数据，不用重新登录）；两者也可都做。完成后按回车……"]


def test_run_capture_supports_multiple_ports(tmp_path):
    seen = []
    logs = []
    run_capture(str(tmp_path), wait=lambda: None, log=logs.append, now=NOW,
                ports=(8000, 8001),
                runner=lambda args, **kw: seen.append(args) or Result())
    assert seen[2] == ["pktmon", "filter", "add", "AOQI8000", "-p", "8000"]
    assert seen[3] == ["pktmon", "filter", "add", "AOQI8001", "-p", "8001"]
    assert seen[4][:3] == ["pktmon", "start", "--capture"]
    assert any("8000,8001" in line for line in logs)
