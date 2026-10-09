"""查看器 HTTP 服务（随机端口，合成目录）。"""
import json
import os
import socket
import threading
import urllib.error
import urllib.request

import pytest

from aoqi_sim.webserver import make_server
from tests.sim.test_webdata import make_replay, write_json

PROGRAM_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEB_DIR = os.path.join(PROGRAM_DIR, "web")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@pytest.fixture
def server(tmp_path):
    root = str(tmp_path)
    run = os.path.join(root, "regress", "r1", "out")
    make_replay(os.path.join(run, "c1"), [("vigour", "气势", 1, 2)])
    write_json(os.path.join(run, "summary.json"), {"c1": [1, 1, 1]})
    srv = make_server(root, 0, WEB_DIR, root)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield "http://127.0.0.1:%d" % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def get(url):
    # 用不带代理的 opener：本机配了系统代理时，urllib 的 proxy_bypass 会调用 socket.getfqdn，
    # 而本机主机名是中文（反向解析返回 GBK 字节）会抛 UnicodeDecodeError。
    try:
        with OPENER.open(url) as r:
            return r.status, r.headers.get("Content-Type"), r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), e.read().decode("utf-8")


def test_index(server):
    status, ctype, body = get(server + "/")
    assert status == 200 and "text/html" in ctype and "<title>" in body


def test_api_runs(server):
    status, ctype, body = get(server + "/api/runs")
    assert status == 200 and ctype.startswith("application/json")
    assert json.loads(body)["regressions"][0]["path"] == "regress/r1/out"


def test_api_summary(server):
    status, _, body = get(server + "/api/summary?run=regress/r1/out")
    data = json.loads(body)
    assert status == 200 and data["run"] == "regress/r1/out" and data["modules"][0]["key"] == "vigour"


def test_api_compare(server):
    status, _, body = get(server + "/api/compare?a=regress/r1/out&b=regress/r1/out")
    data = json.loads(body)
    assert status == 200 and data["changes"] == [] and data["a"]["path"] == "regress/r1/out"


def test_api_replay(server):
    status, _, body = get(server + "/api/replay?path=regress/r1/out/c1")
    data = json.loads(body)
    assert status == 200 and data["checks"][0]["key"] == "vigour" and data["units"] is None


@pytest.mark.parametrize("url,code", [
    ("/api/replay?path=../x", 400), ("/api/replay", 400), ("/api/replay?path=regress", 404),
    ("/api/nope", 404), ("/nope.js", 404), ("/../secret", 404)])
def test_errors(server, url, code):
    status, ctype, body = get(server + url)
    assert status == code
    if url.startswith("/api/"):
        assert "error" in json.loads(body)


def test_main_port_in_use(tmp_path, capsys):
    import web_main
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    try:
        code = web_main.main(["--root", str(tmp_path), "--port", str(sock.getsockname()[1])])
    finally:
        sock.close()
    assert code == 1 and "端口" in capsys.readouterr().err
