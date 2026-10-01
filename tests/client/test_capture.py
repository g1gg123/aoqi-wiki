import datetime
import os

import pytest

from aoqi_client.capture import CaptureError, is_admin, run_capture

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
    assert r.calls == ["filter", "filter", "start", "stop", "etl2pcap"]
    assert waited == [1]
    assert path == os.path.abspath(str(tmp_path / "cap" / "roster-20261001-220509.pcapng"))
    assert (tmp_path / "cap").is_dir()


def test_full_arguments(tmp_path):
    seen = []
    run_capture(str(tmp_path), wait=lambda: None, log=lambda s: None, now=NOW,
                runner=lambda args, **kw: seen.append(args) or Result())
    etl = os.path.abspath(str(tmp_path / "roster-20261001-220509.etl"))
    assert seen[0] == ["pktmon", "filter", "remove"]
    assert seen[1] == ["pktmon", "filter", "add", "AOQI", "-p", "8000"]
    assert seen[2] == ["pktmon", "start", "--capture", "--pkt-size", "0", "-f", etl]
    assert seen[4] == ["pktmon", "etl2pcap", etl, "-o", etl[:-4] + ".pcapng"]


def test_stop_runs_on_interrupt(tmp_path):
    r = Runner()

    def interrupted():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_capture(str(tmp_path), wait=interrupted, runner=r, log=lambda s: None)
    assert r.calls == ["filter", "filter", "start", "stop"]


def test_command_failure(tmp_path):
    with pytest.raises(CaptureError, match="pktmon start"):
        run_capture(str(tmp_path), wait=lambda: None, runner=Runner(fail="start"), log=lambda s: None)


def test_pktmon_missing(tmp_path):
    with pytest.raises(CaptureError, match="找不到 pktmon"):
        run_capture(str(tmp_path), wait=lambda: None, runner=Runner(missing=True), log=lambda s: None)


def test_is_admin_returns_bool():
    assert is_admin() in (True, False)
