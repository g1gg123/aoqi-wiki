"""查看器 HTTP 服务（随机端口，合成目录）。"""
import json
import os
import socket
import threading
import urllib.error
import urllib.parse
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


def test_api_replay_sim_records(server, tmp_path):
    # 重放（含试用回放单场）有输入与日志时也注入战斗记录；缺输入时只写说明
    d = os.path.join(str(tmp_path), "replays", "r2")
    write_json(os.path.join(d, "input.json"), {"units": [{"uid": "0:1", "name": "甲", "team": 0, "slot": 0}]})
    write_json(os.path.join(d, "replay.json"), {"checks": [], "input": "input.json",
                                                 "log": [{"type": "开战", "seq": 1}]})
    status, _, body = get(server + "/api/replay?path=replays/r2")
    data = json.loads(body)
    assert status == 200 and isinstance(data["sim_records"], dict) and data["sim_records_note"] is None
    assert "records" in data["sim_records"] and isinstance(data["sim_records_skill_names"], dict)
    _, _, body = get(server + "/api/replay?path=regress/r1/out/c1")
    data = json.loads(body)
    assert data.get("sim_records") is None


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


def sim_server(tmp_path, loader=None, program_dir=None):
    from aoqi_sim.webserver import SimContext
    from tests.sim.test_lineup import trial_src
    root = str(tmp_path / "output")
    os.makedirs(root, exist_ok=True)
    program = program_dir or str(tmp_path)
    # 背包与抓包目录一律指向临时目录：program_dir=仓库根时默认会读到使用者真实的 output/roster.json、capture/，
    # 测试结果就随本机数据变化（主仓库有背包、工作树没有，「读不到背包就不给战斗力」一类断言只在工作树通过）
    ctx = SimContext(program, str(tmp_path / "cache"), 8001,
                     loader=loader or (lambda: (trial_src(), {})),
                     roster_dir=str(tmp_path), capture_dir=str(tmp_path))
    srv = make_server(root, 0, WEB_DIR, program, sim=ctx)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def post(url, body, ctype="application/json"):
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": ctype}, method="POST")
    try:
        with OPENER.open(req) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def test_catalog_and_formation_roundtrip(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        status, _, body = get(base + "/api/catalog")
        pets = json.loads(body)["pets"]
        assert status == 200 and any(p["race_id"] == 166645 and p["is_whiteboard"] for p in pets)
        status, data = post(base + "/api/formation/encode", {"formation": {"ps": [{"p": 0, "r": 6982}]}})
        assert status == 200 and data["code"].startswith("AQ")
        status, data = post(base + "/api/formation/decode", {"code": data["code"]})
        assert status == 200 and data["formation"] == {"ps": [{"p": 0, "r": 6982}]}
        status, data = post(base + "/api/formation/decode", {"code": "坏"})
        assert status == 400 and data["error"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_sim_unavailable_is_503(tmp_path):
    def broken():
        raise OSError("断网")
    srv, base = sim_server(tmp_path, loader=broken)
    try:
        status, _, body = get(base + "/api/catalog")
        assert status == 503 and "断网" in json.loads(body)["error"]
        status, _, _ = get(base + "/api/runs")                # 查看器接口不受影响
        assert status == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_post_rejects_non_json_and_large(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        assert post(base + "/api/formation/decode", b"code=1", "text/plain")[0] == 400
        assert post(base + "/api/formation/decode", b"{" + b" " * (1024 * 1024 + 1) + b"}")[0] == 400
    finally:
        srv.shutdown()
        srv.server_close()


def test_captures_and_opponents_path_guard(tmp_path):
    os.makedirs(str(tmp_path / "capture"))
    (tmp_path / "capture" / "a.pcapng").write_bytes(b"")
    srv, base = sim_server(tmp_path)
    try:
        status, _, body = get(base + "/api/captures")
        assert status == 200 and [f["name"] for f in json.loads(body)["files"]] == ["a.pcapng"]
        assert get(base + "/api/opponents?pcap=../x.pcapng")[0] == 400
        assert get(base + "/api/opponents?pcap=a.txt")[0] == 400
        status, _, body = get(base + "/api/opponents?pcap=a.pcapng")
        # 空文件不是 pcapng：实际走 400「抓包无法解析」（不是没有对手消息的 404）
        assert status in (400, 404) and json.loads(body)["error"]
        if status == 404:
            assert "16_24_F" in json.loads(body)["error"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_roster_missing_is_404(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        status, _, body = get(base + "/api/roster")
        assert status == 404 and "roster_main.py" in json.loads(body)["error"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_simulate_trial_writes_run_and_battle(tmp_path):
    from tests.sim.test_lineup import WB, side
    srv, base = sim_server(tmp_path)
    try:
        body = {"scene": "精灵试用", "left": side([{"p": 0, "r": 6982}]),
                "right": side([{"p": 4, "r": 166645}], {"p4": WB}), "n": 2, "seed": 5}
        status, data = post(base + "/api/simulate", body)
        assert status == 200, data
        assert data["n"] == 2 and [b["seed"] for b in data["battles"]] == [5, 6]
        assert data["run"].startswith("sim/web/runs/")
        run_dir = os.path.join(str(tmp_path / "output"), *data["run"].split("/"))
        assert os.path.isfile(os.path.join(run_dir, "input.json"))
        status, _, raw_body = get(base + "/api/sim-battle?run=%s&i=1" % data["run"])
        battle = json.loads(raw_body)
        assert status == 200 and battle["log"] and {u["uid"] for u in battle["units"]} == {"0:100", "1:104"}
        status, _, raw_body = get(base + "/api/sim-runs")
        assert json.loads(raw_body)["runs"][0]["run"] == data["run"]
    finally:
        srv.shutdown()
        srv.server_close()


def fight_skill_ids(records):
    """战斗记录里出现过的技能号（字符串形式），用于核对技能名表的覆盖范围。"""
    ids = set()
    for rec in records:
        for step in rec.get("steps") or []:
            if step.get("skill_id") is not None:
                ids.add(str(step["skill_id"]))
    return ids


def test_sim_battle_injects_sim_records(tmp_path):
    """逐场回放接口现场注入战斗记录（sim_records），但不写回落盘的 battle-<i>.json。"""
    from tests.sim.test_lineup import WB, side
    srv, base = sim_server(tmp_path)
    try:
        body = {"scene": "精灵试用", "left": side([{"p": 0, "r": 6982}]),
                "right": side([{"p": 4, "r": 166645}], {"p4": WB}), "n": 2, "seed": 5}
        status, data = post(base + "/api/simulate", body)
        assert status == 200, data
        status, _, raw_body = get(base + "/api/sim-battle?run=%s&i=0" % data["run"])
        battle = json.loads(raw_body)
        assert status == 200, battle
        assert battle["sim_records_note"] is None
        records = battle["sim_records"]["records"]
        assert records and any(r["kind"] == "turn" for r in records)
        assert battle["sim_records"]["notes"] == []
        assert isinstance(battle["sim_records_skill_names"], dict)      # 技能名表随响应返回（查不到就是空表）
        assert fight_skill_ids(records) <= set(battle["sim_records_skill_names"])
        assert battle["log"], "log 照常返回"
        # 现场注入：落盘文件里没有 sim_records
        run_dir = os.path.join(str(tmp_path / "output"), *data["run"].split("/"))
        saved = json.loads(open(os.path.join(run_dir, "battle-0.json"), encoding="utf-8").read())
        assert "sim_records" not in saved and "sim_records_note" not in saved
    finally:
        srv.shutdown()
        srv.server_close()


def test_sim_battle_without_input_writes_note(tmp_path):
    """缺 input.json 的旧运行目录：照常 200，只写 sim_records_note。"""
    run = "sim/web/runs/旧运行"
    directory = tmp_path / "output" / run
    directory.mkdir(parents=True)
    (directory / "battle-0.json").write_text(json.dumps({"log": [{"type": "开战", "seq": 1}], "winner": 0}),
                                             encoding="utf-8")
    from aoqi_sim.webserver import _sim_battle
    result = _sim_battle(object(), str(tmp_path / "output"), run, 0)
    assert result["units"] == []
    assert "缺少 input.json" in result["sim_records_note"]
    assert result["sim_records"] is None
    assert result["log"] == [{"type": "开战", "seq": 1}]


def test_sim_battle_build_records_failure_writes_note(tmp_path, monkeypatch):
    """整理战斗记录失败时只写 sim_records_note，回放数据照常返回。"""
    from aoqi_sim import sim_records as sim_records_mod
    run = "sim/web/runs/坏记录"
    directory = tmp_path / "output" / run
    directory.mkdir(parents=True)
    (directory / "input.json").write_text(json.dumps({"units": [{"uid": "0:100", "name": "甲"}]}), encoding="utf-8")
    (directory / "battle-0.json").write_text(json.dumps({"log": [{"type": "开战", "seq": 1}], "winner": 0}),
                                             encoding="utf-8")

    def broken(inp, result):
        raise ValueError("爆了")

    monkeypatch.setattr(sim_records_mod, "build_records", broken)
    from aoqi_sim.webserver import _sim_battle
    result = _sim_battle(object(), str(tmp_path / "output"), run, 0)
    assert result["sim_records"] is None
    assert result["sim_records_note"] == "战斗记录生成失败：爆了"
    assert result["log"] == [{"type": "开战", "seq": 1}]


def test_sim_battle_sim_unavailable_unchanged(tmp_path):
    """未启用模拟功能的路径不受改动影响（仍是 503）。"""
    srv = make_server(str(tmp_path / "output"), 0, WEB_DIR, str(tmp_path))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        status, _, body = get(base + "/api/sim-battle?run=sim/web/runs/x&i=0")
        assert status == 503 and "未启用模拟功能" in json.loads(body)["error"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_sim_battle_injects_skill_names(tmp_path, monkeypatch):
    """战斗记录里用到的技能号在返回体里附上名称：查不到的号不出现，资源异常只留空表。"""
    from aoqi_sim import sim_records as sim_records_mod
    from aoqi_sim.webserver import _sim_battle
    run = "sim/web/runs/技能名"
    directory = tmp_path / "output" / run
    directory.mkdir(parents=True)
    (directory / "input.json").write_text(json.dumps({"units": [{"uid": "0:100", "team": 0, "name": "甲"}]}),
                                          encoding="utf-8")
    (directory / "battle-0.json").write_text(json.dumps({"log": [{"type": "开战", "seq": 1}]}), encoding="utf-8")

    def fake_build(inp, result):
        return {"records": [
            {"kind": "turn", "steps": [{"skill_id": 107001}, {"skill_id": "207002"}, {"skill_id": None}]},
            {"kind": "round_begin", "effects": []},
        ], "units": {}, "notes": []}

    monkeypatch.setattr(sim_records_mod, "build_records", fake_build)

    class FakeSim(object):
        def __init__(self, skills):
            self._skills = skills

        def src(self):
            return {"skills": self._skills}

    result = _sim_battle(FakeSim({"107001": {"name": "测试普攻"}, 207002: {"name": "测试超杀"}}),
                         str(tmp_path / "output"), run, 0)
    assert result["sim_records_skill_names"] == {"107001": "测试普攻", "207002": "测试超杀"}

    # 资源里没有该技能号（或无名字）：只留空表，不影响记录本身
    result = _sim_battle(FakeSim({}), str(tmp_path / "output"), run, 0)
    assert result["sim_records_skill_names"] == {} and result["sim_records"]["records"]

    # 资源不可用（抛错）：整段 try/except 兜住，记录照常返回
    class BrokenSim(object):
        def src(self):
            raise RuntimeError("资源未加载")

    result = _sim_battle(BrokenSim(), str(tmp_path / "output"), run, 0)
    assert result["sim_records_skill_names"] == {} and result["sim_records"]["records"]


def test_simulate_rejects_bad_body(tmp_path):
    from tests.sim.test_lineup import side
    srv, base = sim_server(tmp_path)
    try:
        good = {"scene": "精灵试用", "left": side([{"p": 0, "r": 6982}]), "right": side([{"p": 0, "r": 6982}])}
        for bad in (dict(good, n=0), dict(good, n=201), dict(good, n="3"), dict(good, seed="x")):
            assert post(base + "/api/simulate", bad)[0] == 400
        status, data = post(base + "/api/simulate", dict(good, right=side([{"p": 4, "r": 166645}])))
        assert status == 400 and any("白板" in d for d in data["details"])
        assert not os.path.exists(os.path.join(str(tmp_path / "output"), "sim", "web", "runs"))
    finally:
        srv.shutdown()
        srv.server_close()


def test_sim_battle_path_guard(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        assert get(base + "/api/sim-battle?run=regress/x&i=0")[0] == 400
        assert get(base + "/api/sim-battle?run=../x&i=0")[0] == 400
        assert get(base + "/api/sim-battle?run=sim/web/runs/none&i=0")[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_lineups_roundtrip(tmp_path):
    from tests.sim.test_lineup import side
    srv, base = sim_server(tmp_path)
    try:
        status, _, raw_body = get(base + "/api/lineups")
        assert json.loads(raw_body) == {"left": [None] * 5, "right": [None] * 5}
        payload = {"left": [side([{"p": 0, "r": 6982}])] + [None] * 4, "right": [None] * 5}
        assert post(base + "/api/lineups", payload) == (200, payload)
        assert post(base + "/api/lineups", {"left": [], "right": []})[0] == 400
        status, _, raw_body = get(base + "/api/lineups")
        assert json.loads(raw_body) == payload
    finally:
        srv.shutdown()
        srv.server_close()


def test_catalog_has_psychic_and_hero_skill(tmp_path):
    from tests.sim.test_lineup import trial_src

    def loader():
        src = trial_src()
        src["dictionary"]["6982"]["psychicsSkillNo"] = 806477
        src["dictionary"]["6982"]["heroSkillNo"] = 306486
        return src, {}
    srv, base = sim_server(tmp_path, loader=loader)
    try:
        status, _, body = get(base + "/api/catalog")
        pets = {p["race_id"]: p for p in json.loads(body)["pets"]}
        assert status == 200
        assert pets[6982]["psychic_skill"] == 806477 and pets[6982]["hero_skill"] == 306486
        assert pets[166645]["psychic_skill"] is None and pets[166645]["hero_skill"] is None
    finally:
        srv.shutdown(); srv.server_close()


def test_sim_static_files_served(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        for name in ("consts.js", "side.js", "store.js", "grid.js", "home.js", "library.js", "editor.js",
                     "unit.js", "affix.js", "pvp.js", "result.js"):
            status, ctype, _ = get(base + "/js/sim/" + name)
            assert status == 200 and "javascript" in ctype, name
    finally:
        srv.shutdown(); srv.server_close()


def test_sim_summary_endpoint(tmp_path):
    from tests.sim.test_lineup import WB, side
    srv, base = sim_server(tmp_path)
    try:
        body = {"scene": "精灵试用", "left": side([{"p": 0, "r": 6982}]),
                "right": side([{"p": 4, "r": 166645}], {"p4": WB}), "n": 1, "seed": 3}
        status, data = post(base + "/api/simulate", body)
        assert status == 200
        status, _, raw = get(base + "/api/sim-summary?run=" + data["run"])
        assert status == 200 and json.loads(raw)["run"] == data["run"] and json.loads(raw)["n"] == 1
        assert get(base + "/api/sim-summary?run=regress/x")[0] == 400
        assert get(base + "/api/sim-summary?run=sim/web/runs/none")[0] == 404
    finally:
        srv.shutdown(); srv.server_close()


def test_readonly_option_endpoints(tmp_path):
    from tests.sim.test_lineup import trial_src

    def loader():
        src = trial_src()
        src["dictionary"]["6982"]["heroSkillNo"] = 306486
        src["skills"]["306486"] = {"name": "测试英雄技", "desc": "己阵精灵增加全属性25000点、生命50000点"}
        return src, {}
    srv, base = sim_server(tmp_path, loader=loader)
    try:
        status, _, body = get(base + "/api/presets")
        scenes = json.loads(body)["scenes"]
        assert status == 200 and scenes[0]["name"] == "精灵试用" and scenes[0]["lineup"] is None
        assert get(base + "/api/plugins?kind=" + urllib.parse.quote("养成"))[0] == 200
        status, _, body = get(base + "/api/plugins?kind=" + urllib.parse.quote("养成"))
        assert json.loads(body) == {"plugins": []}           # 合成程序目录里没有 plugins/
        assert get(base + "/api/plugins?kind=" + urllib.parse.quote("场景"))[0] == 200
        assert get(base + "/api/plugins?kind=" + urllib.parse.quote("未知"))[0] == 400
        status, _, body = get(base + "/api/hero-skills")
        assert json.loads(body)["skills"] == [{"id": 306486, "name": "测试英雄技",
                                               "desc": "己阵精灵增加全属性25000点、生命50000点"}]
        status, _, body = get(base + "/api/skill-names?ids=306486,999999,abc")
        assert status == 200 and json.loads(body) == {"names": {"306486": "测试英雄技"}}
        too_many = ",".join(str(i) for i in range(1, 52))
        assert get(base + "/api/skill-names?ids=" + too_many)[0] == 400
        status, _, body = get(base + "/api/element-skills")
        skills = json.loads(body)["skills"]
        assert status == 200 and any(s["id"] == 507396 and s["modeled"] for s in skills)
        status, _, body = get(base + "/api/unit-preview?race_id=6982")
        preview = json.loads(body)
        assert status == 200 and preview["race_id"] == 6982 and preview["panel"]["生命"] > 0
        assert get(base + "/api/unit-preview?race_id=166645")[0] == 404      # 白板没有模板 5
        assert get(base + "/api/summon?owner=6982")[0] == 503                # 合成 loader 没有召唤表
    finally:
        srv.shutdown()
        srv.server_close()


def test_formation_names_includes_skins_and_links():
    from aoqi_sim.webserver import _formation_names
    src = {"dictionary": {"7095": {"orgName": "[皮肤]某皮肤"}, "6982": {"orgName": "[灵初]本体"},
                          "7573": {"orgName": "[灵初]神使"}}}
    formation = {"ps": [{"p": 0, "r": 7095}, {"p": 3, "r": 6982, "ar": 2, "a": {"p": 3, "r": 7573}}, {"p": 4, "r": 1}]}
    assert _formation_names(src, formation) == {"7095": "[皮肤]某皮肤", "6982": "[灵初]本体", "7573": "[灵初]神使"}
