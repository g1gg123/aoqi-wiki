"""试用回放网页接口测试。"""
import base64
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

from aoqi_sim import trial_replay
from aoqi_sim.webserver import SimContext, make_server
from tests.sim.test_lineup import WB, side, trial_src
from tests.sim.trial_replay_build import battle, fighter

PROGRAM_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEB_DIR = os.path.join(PROGRAM_DIR, "web")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

LEFT = side([{"p": 0, "r": 6982}])
RIGHT = side([{"p": 4, "r": 166645}], {"p4": WB})


def get(url):
    try:
        with OPENER.open(url) as r:
            return r.status, dict(r.headers), r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode("utf-8")


def post(url, body, ctype="application/json"):
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": ctype}, method="POST")
    try:
        with OPENER.open(req) as r:
            return r.status, dict(r.headers), json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, dict(e.headers), json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, dict(e.headers), {"error": e.read().decode("utf-8", "ignore")}


def start_server(tmp_path, loader=None):
    root = str(tmp_path)
    ctx = SimContext(root, str(tmp_path / "cache"), 8001,
                     loader=loader or (lambda: (trial_src(), {})),
                     roster_dir=root, capture_dir=root)
    srv = make_server(root, 0, WEB_DIR, root, sim=ctx)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def fake_report(name="a.json", bid="b1"):
    b = battle([fighter(0, 1, 6982, 0), fighter(1, 3, 166645, 4)], battle_id=bid)
    return {
        "name": name,
        "error": None,
        "inspection": {"status": "found", "capture_complete": True, "battles": [b]},
        "battles": [{"index": 1, "battle_id": bid, "units": 2, "records": 1, "selectable": True, "reason": None}]
    }


def test_inspect_single_json_success(tmp_path, monkeypatch):
    monkeypatch.setattr(trial_replay, "read_report", lambda name, data, **kw: fake_report(name))
    srv, base = start_server(tmp_path)
    try:
        b64_content = base64.b64encode(b"{}").decode("ascii")
        status, _, data = post(base + "/api/trial-replay/inspect", {
            "files": [{"name": "test.json", "data": b64_content}]
        })
        assert status == 200
        assert re.fullmatch(r"[0-9a-f]{32}", data["token"])
        assert len(data["files"]) == 1
        assert data["files"][0]["battles"][0]["key"] == "0:1"
    finally:
        srv.shutdown()
        srv.server_close()


def test_inspect_file_limits_and_bad_base64(tmp_path):
    srv, base = start_server(tmp_path)
    try:
        many_files = [{"name": "f%d.json" % i, "data": ""} for i in range(21)]
        status, _, data = post(base + "/api/trial-replay/inspect", {"files": many_files})
        assert status == 400

        bad_b64 = [{"name": "bad.json", "data": "not valid base64 @@"}]
        status, _, data = post(base + "/api/trial-replay/inspect", {"files": bad_b64})
        assert status == 200
        assert "base64" in (data["files"][0].get("error") or "")
    finally:
        srv.shutdown()
        srv.server_close()


def test_inspect_upload_limit_2mb_and_lineup_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(trial_replay, "read_report", lambda name, data, **kw: fake_report(name))
    srv, base = start_server(tmp_path)
    try:
        big_raw = b" " * (2 * 1024 * 1024)
        big_b64 = base64.b64encode(big_raw).decode("ascii")
        inspect_body = {"files": [{"name": "big.json", "data": big_b64}]}
        status, _, data = post(base + "/api/trial-replay/inspect", inspect_body)
        assert status == 200

        big_lineup_body = {"left": [None] * 5, "right": [None] * 5, "pad": "x" * (2 * 1024 * 1024)}
        status, _, data = post(base + "/api/lineups", big_lineup_body)
        assert status == 400
        assert "请求体过大" in (data.get("error") or "")
    finally:
        srv.shutdown()
        srv.server_close()


def test_match_token_validation(tmp_path):
    srv, base = start_server(tmp_path)
    try:
        status, _, data = post(base + "/api/trial-replay/match", {
            "token": "../x", "keys": ["0:1"], "left": LEFT, "right": RIGHT, "swap": False
        })
        assert status == 400
        assert "暂存令牌无效" in (data.get("error") or "")

        fake_token = "a" * 32
        status, _, data = post(base + "/api/trial-replay/match", {
            "token": fake_token, "keys": ["0:1"], "left": LEFT, "right": RIGHT, "swap": False
        })
        assert status == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_run_study_and_match_problems(tmp_path, monkeypatch):
    monkeypatch.setattr(trial_replay, "read_report", lambda name, data, **kw: fake_report(name))
    srv, base = start_server(tmp_path)
    try:
        b64_content = base64.b64encode(b"{}").decode("ascii")
        status, _, data = post(base + "/api/trial-replay/inspect", {
            "files": [{"name": "test.json", "data": b64_content}]
        })
        token = data["token"]

        mismatch_left = side([{"p": 0, "r": 6982}, {"p": 1, "r": 7577}])
        status, _, data = post(base + "/api/trial-replay/run", {
            "token": token, "keys": ["0:1"], "name": "研究A",
            "left": mismatch_left, "right": RIGHT, "swap": False
        })
        assert status == 400
        assert data.get("details")

        status, _, data = post(base + "/api/trial-replay/run", {
            "token": token, "keys": ["0:1"], "name": "研究A",
            "left": LEFT, "right": RIGHT, "swap": False
        })
        assert status == 200
        assert data["path"] == "sim/web/trial-replays/研究A"
        study_file = tmp_path / "sim" / "web" / "trial-replays" / "研究A" / "study.json"
        assert study_file.is_file()
        staging_dir = tmp_path / "sim" / "web" / "trial-replays" / "_staging" / token
        assert not staging_dir.exists()
    finally:
        srv.shutdown()
        srv.server_close()


def test_list_studies_and_samples_export(tmp_path, monkeypatch):
    monkeypatch.setattr(trial_replay, "read_report", lambda name, data, **kw: fake_report(name))
    srv, base = start_server(tmp_path)
    try:
        b64_content = base64.b64encode(b"{}").decode("ascii")
        _, _, insp = post(base + "/api/trial-replay/inspect", {
            "files": [{"name": "test.json", "data": b64_content}]
        })
        token = insp["token"]
        status, _, _ = post(base + "/api/trial-replay/run", {
            "token": token, "keys": ["0:1"], "name": "研究B",
            "left": LEFT, "right": RIGHT, "swap": False
        })
        assert status == 200

        status, _, body = get(base + "/api/trial-replays")
        assert status == 200
        studies = json.loads(body)["studies"]
        assert any(s["name"] == "研究B" for s in studies)

        status, headers, body = get(base + "/api/trial-replay/samples?study=" + urllib.parse.quote("研究B") + "&format=csv")
        assert status == 200
        assert body.startswith("﻿")
        cd = headers.get("content-disposition") or headers.get("Content-Disposition") or ""
        assert "attachment" in cd

        status, _, _ = get(base + "/api/trial-replay/samples?study=../..")
        assert status in (400, 404)
    finally:
        srv.shutdown()
        srv.server_close()


def test_staging_clean_on_startup(tmp_path):
    staging_dir = tmp_path / "sim" / "web" / "trial-replays" / "_staging" / ("f" * 32)
    staging_dir.mkdir(parents=True, exist_ok=True)
    old_time = time.time() - 2 * 86400
    os.utime(str(staging_dir), (old_time, old_time))

    srv, _ = start_server(tmp_path)
    try:
        assert not staging_dir.exists()
    finally:
        srv.shutdown()
        srv.server_close()
