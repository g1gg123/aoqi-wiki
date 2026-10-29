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


# ---------------------------------------------------------------- 官方新品顺序（t1 调研 §9）
# 排序键 = dictionaryId 倒序 → onlineDate 倒序（空 = 0，不参与跨批比较）→ raceId 倒序。
# 下面的合成图鉴把每种情况都放了一条：与 raceId 无关的新品、同批次（5523）的日期与空日期、
# 999 哨兵、缺字段、脏序号、解析不了的日期。真实数据的对应样本见 t1 调研 §9.3。
NEWEST_RACE = 5000          # 序号最大但 raceId 很小：证明「不按 raceId 猜时间」
SECOND_NEWEST = 7664        # 真实榜首的同一序号
BATCH_RACE_IDS = [7090, 7096, 7094, 7097, 7095]   # 官方 dictionaryId = 5523 的一批
# 999 哨兵 / 缺字段 / 脏值 / 三条「(旧)」条目：一律排最后，同一口径里按 raceId 倒序
SENTINEL_RACE_IDS = [166645, 6999, 6998, 6888, 6807, 6805]
OLD_RACE_IDS = [6888, 6807, 6805]                 # 名字带「(旧)」：验证「筛选子集仍按 freshness」


def catalog_src():
    """合成图鉴：只保留能说明顺序口径的条目（job/属性沿用 trial_src 的样式）。"""
    from tests.sim.test_lineup import trial_src
    src = trial_src()

    def row(race, name, dictionary_id=None, online_date=None, element="22"):
        pet = {"groupRaceId": 0, "attributes": element, "job": "21", "orgName": name,
               "norSkillNo": 0, "ultSkillNo": 0, "legendSkillNo": None}
        if dictionary_id is not None:
            pet["dictionaryId"] = dictionary_id
        if online_date is not None:
            pet["onlineDate"] = online_date
        return pet
    src["dictionary"] = {
        str(NEWEST_RACE): row(NEWEST_RACE, "[灵初]最新样本·甲", 5867),
        str(SECOND_NEWEST): row(SECOND_NEWEST, "[灵初]斩灭诸恶·正义", 5866),
        "7090": row(7090, "[灵初]破晓魔王·莉莉丝", 5523, "2026/2/20 10:00"),
        "7096": row(7096, "[灵初]同批·乙", 5523, "2026/2/17 10:00", element="23"),
        "7094": row(7094, "[灵初]同批·丙", 5523, "2026/2/15 10:00"),
        "7097": row(7097, "[灵初]同批·丁", 5523, ""),
        "7095": row(7095, "[灵初]同批·戊", 5523),
        str(166645): row(166645, "[灵初]御界次元·龙尊", 999),
        "6999": row(6999, "[灵初]缺序号·甲", None, "2026/13/40 10:00"),
        "6998": row(6998, "[灵初]脏序号·乙", "不知道"),
        # 真实图鉴里 999 哨兵的典型样子：名字带「(旧)」，全是未入序条目（用于 q=旧 回归）
        "6888": row(6888, "[灵初]御鼎龙尊·圣主(旧)", 999),
        "6807": row(6807, "[灵初]炽狱狂神·龙炎(旧)", 999),
        "6805": row(6805, "[灵初]星冕圣王·帝释天(旧)"),
    }
    return src


def freshness_server(tmp_path):
    src = catalog_src()
    return sim_server(tmp_path, loader=lambda: (src, {}))


def catalog_json(base, query=""):
    status, _, body = get(base + "/api/catalog" + query)
    assert status == 200, body
    return json.loads(body)


def test_catalog_orders_by_official_freshness(tmp_path):
    srv, base = freshness_server(tmp_path)
    try:
        data = catalog_json(base)
        races = [p["race_id"] for p in data["pets"]]
        # ① 序号大的在前（NEWEST_RACE 的 raceId 比 7664 小，仍排第一：不按 raceId 猜时间）
        assert races[:2] == [NEWEST_RACE, SECOND_NEWEST]
        # ② 同批次按日期倒序，空日期（不管有没有这个键）排在写了日期的后面，再按 raceId 兜底
        assert races[2:7] == BATCH_RACE_IDS
        # ③ 999 哨兵 / 缺序号 / 脏序号一律排最后（同一口径里按 raceId 倒序）
        assert races[7:] == SENTINEL_RACE_IDS
        assert len(races) == len(set(races)) == 13
        # 每条都带官方字段与三段键（前端只读 freshness，不再自己排）
        top = data["pets"][0]
        assert (top["dictionary_id"], top["online_date"], top["freshness"]) == (5867, "", [5867, 0, NEWEST_RACE])
        batch = {p["race_id"]: p for p in data["pets"]}
        assert batch[7090]["online_date"] == "2026/2/20 10:00"
        assert batch[7090]["freshness"] == [5523, 1771581600000, 7090]
        assert batch[7095]["online_date"] == "" and batch[7095]["freshness"] == [5523, 0, 7095]
        assert batch[166645]["dictionary_id"] == 999            # 999 = 官方「未入序」哨兵（原值保留）
        assert batch[166645]["freshness"][0] == 0               # 归一化后按 0 排最后
        assert batch[6998]["dictionary_id"] == 0                 # 脏值不猜，按 0
        # 排序声明随响应给前端（文案 + 三层键 + 哨兵值）
        order = data["order"]
        assert order["by"] == "freshness" and order["descending"] is True
        assert (order["primary"], order["secondary"], order["tertiary"]) == (
            "dictionary_id", "online_date", "race_id")
        assert order["sentinel_dictionary_id"] == 999 and "官方新品顺序" in order["text"]
        assert order["fallback"] is None                # 整份图鉴有序号 → 不走旧数据兜底
    finally:
        srv.shutdown(); srv.server_close()


def test_catalog_bad_online_date_is_reported_not_silently_zero(tmp_path):
    srv, base = freshness_server(tmp_path)
    try:
        data = catalog_json(base)
        row = {p["race_id"]: p for p in data["pets"]}[6999]
        assert row["online_date"] == "2026/13/40 10:00" and row["online_date_ms"] == 0
        assert data["order"]["warning_count"] >= 1
        assert any("6999" in text and "onlineDate" in text for text in data["order"]["warnings"])
    finally:
        srv.shutdown(); srv.server_close()


def test_catalog_sort_race_keeps_old_order_and_unknown_is_400(tmp_path):
    srv, base = freshness_server(tmp_path)
    try:
        data = catalog_json(base, "?sort=race")
        assert [p["race_id"] for p in data["pets"]] == sorted(
            [NEWEST_RACE, SECOND_NEWEST] + BATCH_RACE_IDS + SENTINEL_RACE_IDS)
        assert data["order"]["by"] == "race" and data["order"]["descending"] is False
        # 旧口径照样带官方字段（前端两个口径都能拿到 dictionary_id）
        assert data["pets"][0]["race_id"] == NEWEST_RACE and data["pets"][0]["dictionary_id"] == 5867
        status, _, body = get(base + "/api/catalog?sort=unknown")
        assert status == 400 and "sort" in json.loads(body)["error"]
    finally:
        srv.shutdown(); srv.server_close()


def _strict_subsequence(subset, full):
    """`subset` 是否 `full` 的**严格子序列**（顺序一致、下标严格递增；重复元素也按出现顺序核对）。"""
    at = 0
    for race in subset:
        while at < len(full) and full[at] != race:
            at += 1
        if at >= len(full):
            return False
        at += 1
    return True


def test_catalog_filter_keeps_official_order(tmp_path):
    # 筛选只做子序列：命中项之间的相对顺序必须与不筛选时完全一致（前端搜索/筛选靠这一点）
    srv, base = freshness_server(tmp_path)
    try:
        full = [p["race_id"] for p in catalog_json(base)["pets"]]
        for query in ("?element=23", "?q=%E5%90%8C%E6%89%B9", "?q=z", "?element=99", "?q=%E6%97%A7"):
            filtered = [p["race_id"] for p in catalog_json(base, query)["pets"]]
            assert filtered == [race for race in full if race in set(filtered)], query
            assert _strict_subsequence(filtered, full), query
        assert [p["race_id"] for p in catalog_json(base, "?element=23")["pets"]] == [7096]
    finally:
        srv.shutdown(); srv.server_close()


def test_catalog_filter_of_sentinel_rows_keeps_freshness_order(tmp_path):
    # 兜底判断看**整份图鉴**（src["dictionary"] 全量），不能因为筛选结果恰好全是 999 哨兵就退回 raceId 升序。
    # `?q=旧` 命中三条「(旧)」哨兵条目：必须是全量顺序的严格子序列，且 order.fallback 为 None、
    # order.text 仍是官方新品顺序（不得出现「整份无序号」的旧数据兜底文案）。
    srv, base = freshness_server(tmp_path)
    try:
        data = catalog_json(base, "?q=%E6%97%A7")
        old = [p["race_id"] for p in data["pets"]]
        assert old == OLD_RACE_IDS                 # 全量顺序里哨兵段按 raceId 倒序 → 子集也是倒序
        full = [p["race_id"] for p in catalog_json(base)["pets"]]
        assert old == [race for race in full if race in set(old)]
        assert _strict_subsequence(old, full) and len(old) < len(full)
        order = data["order"]
        assert order["fallback"] is None
        assert order["descending"] is True
        assert "官方新品顺序" in order["text"] and "旧数据兜底" not in order["text"]
        assert all(p["dictionary_id"] in (0, 999) for p in data["pets"])   # 子集确实全是未入序条目
    finally:
        srv.shutdown(); srv.server_close()


def test_catalog_empty_filter_keeps_freshness_meta(tmp_path):
    # 过滤结果为空时也不能声称「整份无序号」：口径与全量一致，只给空列表
    srv, base = freshness_server(tmp_path)
    try:
        data = catalog_json(base, "?q=%E8%BF%99%E4%B8%AA%E5%90%8D%E5%AD%97%E4%B8%8D%E5%AD%98%E5%9C%A8")
        assert data["pets"] == []
        order = data["order"]
        assert order["fallback"] is None and order["descending"] is True
        assert "官方新品顺序" in order["text"] and "旧数据兜底" not in order["text"]
    finally:
        srv.shutdown(); srv.server_close()


def test_catalog_without_any_dictionary_id_keeps_legacy_race_order(tmp_path):
    # 旧数据 / 合成图鉴：整份没有官方图鉴序号时没有「新出」可言，退回原接口的 raceId 升序
    # （真实 [灵初] 图鉴每条都有 dictionaryId，所以只有这种没有任何序号的输入才走兜底）
    srv, base = sim_server(tmp_path)          # trial_src 的图鉴没有 dictionaryId / onlineDate
    try:
        data = catalog_json(base)
        races = [p["race_id"] for p in data["pets"]]
        assert races == sorted(races)
        assert data["order"]["by"] == "freshness" and data["order"]["fallback"] == "legacy_race"
        assert data["order"]["descending"] is False and "旧数据兜底" in data["order"]["text"]
        assert all(p["dictionary_id"] == 0 and p["online_date"] == "" for p in data["pets"])
    finally:
        srv.shutdown(); srv.server_close()


def test_catalog_bulk_race_lookup_has_official_fields(tmp_path):
    srv, base = freshness_server(tmp_path)
    try:
        data = catalog_json(base, "?race=7096,7090,166645")
        assert [p["race_id"] for p in data["pets"]] == [7090, 7096, 166645]     # 批量取仍按 raceId 升序
        rows = {p["race_id"]: p for p in data["pets"]}
        assert rows[7090]["dictionary_id"] == 5523
        assert rows[166645]["dictionary_id"] == 999 and rows[166645]["online_date"] == ""
        assert data["order"]["by"] == "race"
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

# ---------------------------------------------------------------- 排行榜守阵（#/arena 与 PVP 来源）

def arena_capture(tmp_path):
    """在 <tmp>/capture 写两份采集：经典战区 1（榜单+守阵）与排位赛（守阵可作 PVP 敌方）。"""
    from tests.sim.test_arena_data import arena_entry, arena_rank_data, defend, qc_rank_data, write_json
    from tests.sim.test_lineup import raw

    directory = os.path.join(str(tmp_path), "capture")
    write_json(os.path.join(directory, "roster-classic-zone1-rank-data.json"), arena_rank_data(
        job={"name": "竞技场-经典-战区1", "mode": "arena", "field": "classic", "zone": 1, "top": 2},
        ranks=[arena_entry(1, "甲"), arena_entry(2, "乙")],
        defends=[defend("甲", 101, rank=1, rank_source="rank_list")]))
    pvp_defend = {"order": 1, "cmd": "16_6_2", "name": "合成对手", "uid": 77, "rank": 1,
                  "rank_source": "rank_list", "speed": 1200, "power": 1000,
                  "formation": {"ps": "11#0#0#0#0#0#0#0#0", "hs": 0, "pcs": 0, "tsd": "",
                                "addpi": 3, "zdl": 1000},
                  "pets": [raw(11)], "raw": {}}
    write_json(os.path.join(directory, "roster-paiwei-rank-data.json"), qc_rank_data(
        job={"name": "排位赛-传说榜", "mode": "paiwei", "top": 3},
        ranks=[{"rank": 1, "username": "合成对手"}],
        defends=[pvp_defend]))
    return directory


def arena_sim_server(tmp_path, src_fn=None):
    """带真实 PVP 桩资源 + 注入预设/插件 + 背包的模拟服务（右阵走排行榜守阵）。

    `src_fn` 可换官方资源桩（例如补上排位防御之力表 `qc_buffs`）；不传时用 `pvp_src()`。
    """
    from aoqi_sim.webserver import SimContext
    from tests.sim.test_fifth_review_pvp import plugins as pvp_plugins
    from tests.sim.test_fifth_review_pvp import presets as pvp_presets
    from tests.sim.test_fifth_review_pvp import pvp_src
    from tests.sim.test_inputs import ROSTER
    from tests.sim.test_webdata import write_json as write_json_file

    root = os.path.join(str(tmp_path), "output")
    os.makedirs(root, exist_ok=True)
    write_json_file(os.path.join(root, "roster.json"), ROSTER)
    ctx = SimContext(str(tmp_path), str(tmp_path / "cache"), 8001,
                     loader=lambda: ((src_fn or pvp_src)(), {}))
    ctx._presets = pvp_presets()
    ctx._plugins = pvp_plugins()
    srv = make_server(root, 0, WEB_DIR, str(tmp_path), sim=ctx)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def test_arena_index_task_defend_endpoints(tmp_path):
    arena_capture(tmp_path)
    srv, base = arena_sim_server(tmp_path)
    try:
        status, ctype, body = get(base + "/api/arena/index")
        data = json.loads(body)
        assert status == 200 and ctype.startswith("application/json")
        assert data["capture_dir"].replace("\\", "/").endswith("/capture")
        names = [item["name"] for item in data["files"]]
        assert "capture/roster-classic-zone1-rank-data.json" in names
        assert all(item["format"] == "rank-data" for item in data["files"])
        assert len(data["tasks"]) == 7
        tasks = dict((item["key"], item) for item in data["tasks"])
        assert tasks["classic-zone1"]["rank_count"] == 2
        assert tasks["classic-zone1"]["defend_count"] == 1
        assert tasks["classic-zone1"]["top"] == 2
        assert tasks["classic-zone1"]["coverage"]["missing"] == [2]
        assert tasks["paiwei"]["defend_count"] == 1
        assert isinstance(data["warnings"], list)

        status, _, body = get(base + "/api/arena/task?task=classic-zone1")
        task = json.loads(body)
        assert status == 200 and len(task["ranks"]) == 2 and len(task["defends"]) == 1
        assert task["ranks"][0]["rank"] == 1 and task["defends"][0]["name"] == "甲"

        status, _, body = get(base + "/api/arena/defend?task=classic-zone1&uid=101")
        detail = json.loads(body)
        assert status == 200 and detail["name"] == "甲" and detail["rank"] == 1
        assert detail["code"].startswith("AQ") and len(detail["formation"]["ps"]) == 5
        assert len(detail["pets"]) == 5 and detail["extra"]["affix"] == 6
        assert detail["file"].endswith("roster-classic-zone1-rank-data.json")

        status, _, _ = get(base + "/api/arena/defend?task=classic-zone1&name=" +
                           urllib.parse.quote("甲"))
        assert status == 200
        status, _, body = get(base + "/api/arena/defend?task=classic-zone1&uid=999")
        assert status == 404 and "名次" in json.loads(body)["error"]
        # 参数非法 400 / 文件找不到 404 / 任务未知 400
        assert get(base + "/api/arena/task?task=nope")[0] == 400
        assert get(base + "/api/arena/defend?task=nope&uid=1")[0] == 400
        assert get(base + "/api/arena/task?task=classic-zone1&file=../x.json")[0] == 400
        assert get(base + "/api/arena/task?task=classic-zone1&file=" +
                   urllib.parse.quote("capture/不存在.json"))[0] == 404
        # 单文件模式：该文件里没有排位赛任务 → 404
        status, _, body = get(base + "/api/arena/task?task=classic-zone1&file=" +
                              urllib.parse.quote("capture/roster-classic-zone1-rank-data.json"))
        assert status == 200 and json.loads(body)["defends"][0]["name"] == "甲"
        assert get(base + "/api/arena/task?task=paiwei&file=" +
                   urllib.parse.quote("capture/roster-classic-zone1-rank-data.json"))[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()


def _pvp_left():
    """PVP 我方：CODE 解出的阵型 + pvp.code（与前端 store 的同步口径一致）。"""
    from aoqi_client.formation_code import decode
    from tests.sim.test_inputs import CODE
    from tests.sim.test_lineup import side

    decoded = decode(CODE)
    left = side(decoded.get("ps") or [], sc=decoded.get("sc") or {})
    left["pvp"] = {"code": CODE, "instance_choice": {}}
    return left


def test_defend_config_returns_paiwei_defense_buff(tmp_path):
    """`/api/arena/defend-config`：排位守阵带防御之力，竞技场任务没有这个键（规格 2026-10-26）。"""
    from tests.sim.test_fifth_review_pvp import pvp_src

    directory = arena_capture(tmp_path)
    path = os.path.join(directory, "roster-paiwei-rank-data.json")
    with open(path, "r", encoding="utf-8") as stream:
        capture = json.load(stream)
    capture["qc"]["defends"][0]["buff_id"] = 25
    write_json(path, capture)

    def src_fn():
        src = pvp_src()
        src["qc_buffs"] = {25: {"id": 25, "name": "多职协同",
                                "desc": "进入战斗时，若己阵使用了4种基础职业的精灵…",
                                "handler": 0}}
        return src

    srv, base = arena_sim_server(tmp_path, src_fn=src_fn)
    try:
        status, _, body = get(base + "/api/arena/defend-config?task=paiwei&uid=77")
        data = json.loads(body)
        assert status == 200
        assert data["defense_buff"] == {"id": 25, "name": "多职协同",
                                        "desc": "进入战斗时，若己阵使用了4种基础职业的精灵…",
                                        "source": "官方 QCBuffConfig"}
        assert "defense_buff" not in data["unknown"]
        # 竞技场任务走同一个接口：返回体不出现这个键
        status, _, body = get(base + "/api/arena/defend-config?task=classic-zone1&uid=101")
        data = json.loads(body)
        assert status == 200
        assert "defense_buff" not in data and "defense_buff" not in data["unknown"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_arena_qc_buffs_and_task_buff_column(tmp_path):
    """`/api/arena/qc-buffs` 给榜单列的名称表；`/api/arena/task` 的排位守阵摘要带 buff_id，竞技场不带。"""
    from tests.sim.test_fifth_review_pvp import pvp_src

    directory = arena_capture(tmp_path)
    path = os.path.join(directory, "roster-paiwei-rank-data.json")
    with open(path, "r", encoding="utf-8") as stream:
        capture = json.load(stream)
    capture["qc"]["defends"][0]["buff_id"] = 25
    write_json(path, capture)

    def src_fn():
        src = pvp_src()
        src["qc_buffs"] = {25: {"id": 25, "name": "多职协同", "desc": "说明", "handler": 0},
                           "x": {"id": "坏", "name": "跳过"}}
        return src

    srv, base = arena_sim_server(tmp_path, src_fn=src_fn)
    try:
        status, _, body = get(base + "/api/arena/qc-buffs")
        data = json.loads(body)
        assert status == 200
        assert data["available"] is True
        assert data["buffs"] == {"25": {"id": 25, "name": "多职协同", "desc": "说明"}}
        status, _, body = get(base + "/api/arena/task?task=paiwei")
        data = json.loads(body)
        assert status == 200 and data["defends"][0]["buff_id"] == 25
        status, _, body = get(base + "/api/arena/task?task=classic-zone1")
        data = json.loads(body)
        assert status == 200 and all("buff_id" not in item for item in data["defends"])
    finally:
        srv.shutdown()
        srv.server_close()


def test_arena_qc_buffs_table_missing(tmp_path):
    """官方表缺失：`available` 为假并给中文原因，不回退写死的文字。"""
    from tests.sim.test_fifth_review_pvp import pvp_src

    arena_capture(tmp_path)

    def src_fn():
        src = pvp_src()
        src["qc_buffs"] = None
        return src

    srv, base = arena_sim_server(tmp_path, src_fn=src_fn)
    try:
        status, _, body = get(base + "/api/arena/qc-buffs")
        data = json.loads(body)
        assert status == 200
        assert data["available"] is False and data["buffs"] == {}
        assert "不可用" in data["note"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_arena_pvp_simulate_and_preview(tmp_path):
    arena_capture(tmp_path)
    srv, base = arena_sim_server(tmp_path)
    try:
        body = {"scene": "排位赛", "left": _pvp_left(),
                "right": {"pvp": {"arena": {"task": "paiwei", "uid": 77}}},
                "n": 1, "seed": 7}
        status, data = post(base + "/api/simulate", body)
        assert status == 200, data
        enemy_units = [unit for unit in data["units"] if unit.get("team") == 1]
        assert {unit["uid"] for unit in enemy_units} == {"1:11"}
        assert data["enemy_formation"]["ps"] == [{"p": 0, "r": 6982}]
        assert data["summary"]["wins"] is not None

        # 右阵预览：GET 查询串走同一套解析
        url = (base + "/api/unit-preview?scene=" + urllib.parse.quote("排位赛") +
               "&team=1&race_id=6982&slot=0&arena_task=paiwei&arena_uid=77")
        status, _, preview_body = get(url)
        preview = json.loads(preview_body)
        assert status == 200 and preview["panel_source"] == "对手抓包"

        # 校验：任务未知 400、玩家没有守阵 404、两种来源都没有 400
        status, data = post(base + "/api/simulate",
                            dict(body, right={"pvp": {"arena": {"task": "nope", "uid": 77}}}))
        assert status == 400 and "任务" in data["error"]
        status, data = post(base + "/api/simulate",
                            dict(body, right={"pvp": {"arena": {"task": "paiwei", "uid": 999}}}))
        assert status == 404 and "名次" in data["error"]
        status, data = post(base + "/api/simulate", dict(body, right={"pvp": {}}))
        assert status == 400 and ("排行榜守阵" in data["error"] or "抓包" in data["error"])
    finally:
        srv.shutdown()
        srv.server_close()


# ------------------------------------------------------------------ 静态资源：百分号路径解码


def get_bytes(url):
    """同 get()，但返回原始字节（PNG 不能按 utf-8 解）。"""
    try:
        with OPENER.open(url) as r:
            return r.status, r.headers.get("Content-Type"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), e.read()


def static_server(tmp_path, files):
    """起一个 web_dir 指向临时目录的服务：{相对路径: 字节} → (srv, base)。"""
    root = os.path.join(str(tmp_path), "data")
    os.makedirs(root, exist_ok=True)
    web_root = os.path.join(str(tmp_path), "webroot")
    for rel, payload in files.items():
        full = os.path.join(web_root, *rel.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as stream:
            stream.write(payload)
    srv = make_server(root, 0, web_root, root)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


# web/assets/official/ 不入库（官方美术只在本机生成），这里用合成文件，测的只是路径解码
PNG_STUB = b"\x89PNG\r\n\x1a\n"
CHINESE_ASSETS = ("assets/official/ui/v3/阵型暗框.png", "assets/official/ui/v3/原色75x75头像框.png")
ASCII_ASSETS = ("assets/official/ui/v3/bg.png", "assets/official/ui/v3/X.png")


def asset_files():
    return {rel: PNG_STUB + rel.encode("utf-8") for rel in CHINESE_ASSETS + ASCII_ASSETS}


@pytest.fixture
def asset_server(tmp_path):
    files = asset_files()
    srv, base = static_server(tmp_path, files)
    try:
        yield base, files
    finally:
        srv.shutdown()
        srv.server_close()


def test_static_serves_chinese_asset_by_encoded_url(asset_server):
    """浏览器发的是百分号编码的 URL：中文官方素材必须 200，且字节与原文件一致。"""
    base, files = asset_server
    for rel in CHINESE_ASSETS:
        status, ctype, body = get_bytes(base + "/" + urllib.parse.quote(rel))
        assert status == 200, rel
        assert ctype.startswith("image/png"), (rel, ctype)
        assert body == files[rel], rel


def test_static_unencoded_ascii_path_unchanged(asset_server):
    """没编码的原路径行为不变（这条在修复前也必须通过）。"""
    base, files = asset_server
    rel = "assets/official/ui/v3/bg.png"
    status, ctype, body = get_bytes(base + "/" + rel)
    assert status == 200 and ctype.startswith("image/png") and body == files[rel]


def test_static_serves_percent_encoded_ascii_name(asset_server):
    """ASCII 名字被百分号编码（%62 = b、%58 = X）也要命中同一个文件。"""
    base, files = asset_server
    for rel, encoded in (("assets/official/ui/v3/bg.png", "assets/official/ui/v3/%62g.png"),
                         ("assets/official/ui/v3/X.png", "assets/official/ui/v3/%58.png")):
        status, ctype, body = get_bytes(base + "/" + encoded)
        assert status == 200, encoded
        assert ctype.startswith("image/png") and body == files[rel], encoded


def test_static_query_string_is_not_part_of_name(asset_server):
    """查询串仍不参与文件名。"""
    base, files = asset_server
    rel = "assets/official/ui/v3/bg.png"
    status, _, body = get_bytes(base + "/" + rel + "?v=2&x=%E9%98%B5")
    assert status == 200 and body == files[rel]


def test_static_plus_is_not_decoded_as_space(tmp_path):
    """解码用 unquote（不是 unquote_plus）：+ 保持加号，同目录里带空格的文件不能因此被命中。"""
    srv, base = static_server(tmp_path, {"a+b.png": b"plus", "a b.png": b"space"})
    try:
        for encoded in ("a+b.png", "a%2Bb.png"):
            status, _, body = get_bytes(base + "/" + encoded)
            assert status == 200, encoded
            assert body == b"plus", encoded
    finally:
        srv.shutdown()
        srv.server_close()


def test_static_encoded_traversal_stays_inside_web_dir(server):
    """编码后的 ..、编码斜杠、绝对路径都要被 resolve 拒绝（404），且不能读到 web 根之外的内容。"""
    for path in ("/%2e%2e/%2e%2e/package.json",
                 "/..%2f..%2fpackage.json",
                 "/assets/%2e%2e%2f%2e%2e%2fREADME.md",
                 "/assets/official/%2E%2E/%2E%2E/manifest.json",
                 "/%2fetc%2fpasswd",
                 "/..%5c..%5cpackage.json"):
        status, _, body = get_bytes(server + path)
        assert status == 404, (path, status)
        assert b'"dependencies"' not in body and b"root:" not in body, path


def test_static_double_encoding_is_decoded_only_once(tmp_path):
    """双重编码只解一次：`%252F` 解成字面量 `%2F`，按普通文件名处理（命中/不存在都行，但不能再解）。"""
    srv, base = static_server(tmp_path, {"x%2Fy.png": b"literal-percent"})
    try:
        status, _, body = get_bytes(base + "/x%252Fy.png")
        assert status == 200, status
        assert body == b"literal-percent"
        # 只解一次之后 `x%2Fy.png` ≠ 子目录 x/y.png，所以这种请求必须 404
        status2, _, _ = get_bytes(base + "/x%2Fy.png")
        assert status2 == 404, status2
    finally:
        srv.shutdown()
        srv.server_close()


def test_static_missing_and_api_unchanged(server):
    """不存在的中文资源仍是 404；/api/ 路由不受影响。"""
    status, _, _ = get_bytes(server + "/assets/official/ui/v3/" + urllib.parse.quote("没有这个文件.png"))
    assert status == 404
    status2, ctype2, _ = get_bytes(server + "/api/runs")
    assert status2 == 200 and ctype2.startswith("application/json")
