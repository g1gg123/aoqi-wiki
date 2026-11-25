# -*- coding: utf-8 -*-
"""PVP 战报基准导出（/api/pvp-export/*）的后端与查看器接线测试。

全部使用 tmp_path + 127.0.0.1:0：
- 不读也不写仓库默认的 data/pvp_benchmarks、data/pvp_calibration、capture/、output/；
- 不启动真实游戏进程（live 用注入的假采集器），不真跑 pktmon；
- 唯一的外部命令是 tools/pvp_calibration.py validate（只读校验临时校准目录）。
"""
import base64
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import web_main                                                    # noqa: E402
import aoqi_sim.webserver as webserver                             # noqa: E402
from aoqi_client.formation_code import encode as encode_code       # noqa: E402
from tests.client.netbuild import ether, frame, ip_tcp, pcapng     # noqa: E402

# 本机主机名是中文，urllib 的代理探测会调 socket.getfqdn 抛 UnicodeDecodeError：一律走空代理 opener
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
CALIB_CLI = os.path.join(ROOT, "tools", "pvp_calibration.py")

CODE = encode_code({"ps": [{"p": 0, "r": 7631}, {"p": 2, "r": 7381}],
                    "sc": {"h": {"i": 307517}}, "a": 0, "i": 17})


# ---------------------------------------------------------------- 造数据
def _fighter(fid, race, x, y, name, hp=1000, max_hp=1200, vigour=100, ics=False):
    return {"id": fid, "raceId": race, "name": name, "hp": hp, "maxHp": max_hp,
            "vigour": vigour, "x": x, "y": y, "shp": 0, "nskill": 100000 + race,
            "uskills": "200000", "ias": False, "ibs": False, "ics": ics, "is": False,
            "attr": "23", "bfs": "", "lvl": 120, "faceId": race, "icr": False,
            "suskill": 0, "oRaceId": race, "oFaceId": race}


def _report(battle_id=990001, win=0, nn="我", enemy="对手甲", own_team=0, pve=False,
            hero=307517, enemy_hero=307616, action_cci=1001):
    """一场最小但结构完整的战报（与 tests/test_air_pvp_exporter.py 同口径）。"""
    own_player = {"id": 11, "name": "我", "nn": "我", "hs": hero, "sp": 9000, "fm": 17,
                  "fl": 10, "items": [], "drs": [], "ea": {},
                  "pcbfs": "", "ppbf": {"cp": 0, "mp": 14, "pbid": 220485},
                  "cts": [_fighter(1001, 7631, 0, 0, "甲", ics=True),
                          _fighter(1002, 7381, 2, 0, "乙", 900, 900)]}
    enemy_player = {"id": 12, "name": enemy, "nn": enemy, "hs": enemy_hero, "sp": 8000,
                    "fm": 17, "fl": 10, "items": [], "drs": [], "ea": {}, "pcbfs": "",
                    "cts": [_fighter(2001, 7616, 0, 0, "丙", 800, 800)]}
    if own_team == 0:
        teams = [{"id": 0, "players": [own_player]}, {"id": 1, "players": [enemy_player]}]
    else:
        teams = [{"id": 0, "players": [enemy_player]}, {"id": 1, "players": [own_player]}]
    return {
        "ver": 1, "bi": battle_id, "win": win, "pve": pve, "nn": nn, "un": "10001", "lun": "",
        "or": {"sn": "", "team": teams},
        "fr": [{"bfn": 0, "isf": 0, "pr": 0, "pbn": "", "pan": "", "rl": [
            {"isor": False, "epbi": 200047, "cti": 0, "cci": action_cci, "cpn": "我",
             "csn": 1, "eps": [], "orrt": 1, "si": 107631, "prl": [],
             "trl": [{"tci": 2001, "tti": 1, "tpi": 12, "tpn": "对手甲", "isIm": False,
                      "isse": True, "iscr": False, "ishit": True, "issb": False, "isbl": False,
                      "tn": {"ahp": 300, "avg": 100}}]},
        ]}],
    }


def _defender(uid=200429530, name="对手甲", cmd="16_24_F", bi=None, hs=307616):
    message = {"_cmd": cmd,
               "p": {"uid": uid, "n": name,
                     "cf": {"ps": "2181#0#0#0#0#0#0#0#0", "id": 17, "addpi": 1, "hs": hs,
                            "zdl": 400000},
                     "cl": [{"id": 2181, "r": 7381, "n": "鹤隐凡尘·秩序", "xzdl": 30000,
                             "sepi": -1, "cepi": -1}]}}
    if bi is not None:
        message["bi"] = bi
    return message


def _replay(reports, own_team_ids=(0,), version=1):
    payload = {"format": "aoqi-battle-replay", "version": version,
               "reports": list(reports), "ownTeamIds": list(own_team_ids),
               "timeMs": 1790000000000}
    return payload


def _amf3_safe(message):
    """AMF3Writer 的 u29 不支持负数：把守阵记录里的 -1 占位改成 0（语义等价于「无关联」）。"""
    payload = json.loads(json.dumps(message))
    for record in (payload.get("p") or {}).get("cl") or []:
        for key in ("sepi", "cepi"):
            if isinstance(record.get(key), int) and record[key] < 0:
                record[key] = 0
    return payload


def _pcapng_bytes(messages, sport=8001, mtu=1400):
    payload = b"".join(frame(message) for message in messages)
    packets = []
    for offset in range(0, len(payload), mtu):
        chunk = payload[offset:offset + mtu]
        packets.append(ether(ip_tcp("111.231.140.105", "192.168.3.8", sport, 63527,
                                    (1000 + offset) & 0xFFFFFFFF, chunk)))
    return pcapng(packets)


def _b64(payload):
    text = payload if isinstance(payload, (bytes, bytearray)) else json.dumps(
        payload, ensure_ascii=False).encode("utf-8")
    return base64.b64encode(text).decode("ascii")


def _upload(payload, name="battle.json", **extra):
    body = {"files": [{"name": name, "content_base64": _b64(payload)}]}
    body.update(extra)
    return body


CAPTURE_MERGED = {
    "arena": {"classic-zone1": {"field": "classic", "zone": 1, "top": 50, "defends": {
        "对手甲": {"uid": 200429530, "name": "对手甲", "rank": 1, "rank_source": "rank_list",
                   "formation": {"ps": "2181#0#0#0#0#0#0#0#0", "id": 17, "addpi": 1,
                                 "hs": 307616, "zdl": 400000},
                   "pets": [{"id": 2181, "r": 7381, "n": "鹤隐凡尘·秩序", "xzdl": 30000,
                             "lvl": 120, "sepi": 0, "cepi": 0}]}}}},
    "paiwei": {"paiwei": {"top": 100, "defends": {
        "排位甲": {"uid": 200429531, "name": "排位甲", "buff_id": 25,
                   "formation": {"ps": "3181#0#0#0#0#0#0#0#0", "id": 17, "addpi": 1,
                                 "hs": 307616, "zdl": 390000},
                   "pets": [{"id": 3181, "r": 7381, "n": "鹤隐凡尘·秩序", "xzdl": 30000,
                             "lvl": 120, "sepi": 0, "cepi": 0}]}}}},
}


# ---------------------------------------------------------------- HTTP 辅助
def get(base, path):
    """GET JSON -> (状态码, dict)；HTTP 错误也读回 JSON（后端错误一律 JSON）。"""
    try:
        with OPENER.open(base + path, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, {"raw": body}


def get_text(base, path):
    """GET 文本（静态资源）。"""
    try:
        with OPENER.open(base + path, timeout=20) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def post(base, path, body=None, ctype="application/json"):
    data = json.dumps(body if body is not None else {}).encode("utf-8")
    request = urllib.request.Request(base + path, data=data,
                                     headers={"Content-Type": ctype}, method="POST")
    try:
        with OPENER.open(request, timeout=60) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw}


def post_raw(base, path, raw, ctype="application/json"):
    request = urllib.request.Request(base + path, data=raw,
                                     headers={"Content-Type": ctype}, method="POST")
    try:
        with OPENER.open(request, timeout=30) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw_text = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw_text)
        except ValueError:
            return exc.code, {"raw": raw_text}


def wait_until(predicate, timeout=10.0, interval=0.05):
    """轮询直到 predicate() 为真（超时抛 AssertionError，附带最后一次值）。"""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError("等待超时（最后结果：%r）" % (last,))


# ---------------------------------------------------------------- 环境
class FakeCollector(object):
    """按轮次吐出预置帧；吐完返回空列表（模拟内存里没有新帧）。"""

    def __init__(self, rounds):
        self.rounds = list(rounds or [])
        self.warmed = 0
        self.calls = 0

    def warmup(self):
        self.warmed += 1
        return 0

    def scan_once(self, full=False):
        self.calls += 1
        return self.rounds.pop(0) if self.rounds else []


class Env(object):
    """一个临时端口上的查看器服务 + 临时基准/校准/抓包目录。"""

    def __init__(self, tmp_path, collector_factory=None):
        self.tmp = tmp_path
        self.output = tmp_path / "output"
        self.output.mkdir(exist_ok=True)
        self.bench = tmp_path / "bench"
        self.calib = tmp_path / "calib"
        self.capture = tmp_path / "capture"
        self.capture.mkdir(exist_ok=True)
        self.inbox = tmp_path / "inbox"
        self.inbox.mkdir(exist_ok=True)
        self.server = web_main.create_server(
            port=0, root=str(self.output), cache=str(tmp_path / "cache"),
            roster_dir=str(tmp_path), capture_dir=str(tmp_path),
            benchmark_dir=str(self.bench), calibration_dir=str(self.calib),
            collector_factory=collector_factory)
        self.manager = self.server.pvp_export_manager
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def close(self):
        try:
            self.server.shutdown()
        except Exception:                              # noqa: BLE001 - 收尾不掩盖断言
            pass
        try:
            self.server.server_close()
        except Exception:                              # noqa: BLE001
            pass

    def records(self, query=""):
        status, data = get(self.base, "/api/pvp-export/records" + query)
        assert status == 200, data
        return data

    def status(self):
        status, data = get(self.base, "/api/pvp-export/status")
        assert status == 200, data
        return data

    def write_capture(self):
        path = self.capture / "test-merged.json"
        path.write_text(json.dumps(CAPTURE_MERGED, ensure_ascii=False), encoding="utf-8")
        return path


@pytest.fixture
def make_env(tmp_path, monkeypatch):
    """工厂 fixture：一个测试里可以起多个服务，收尾统一关闭（含活跃线程）。"""
    monkeypatch.setattr(webserver, "LIVE_WATCHER", None, raising=False)
    created = []

    def build(collector_factory=None):
        env = Env(tmp_path, collector_factory)
        created.append(env)
        return env

    yield build
    for env in created:
        env.close()



# ================================================================ 1. 状态接口
def test_status_empty_library(make_env):
    """空库：统计全 0、说明 4 条、两个采集器都未运行；status 不创建任何目录。"""
    env = make_env()
    data = env.status()
    assert data["benchmark_dir"] == str(env.bench)
    assert data["calibration_dir"] == str(env.calib)
    assert data["capture_dir"] == str(env.capture)
    assert data["index_path"] == os.path.join(str(env.bench), "index.json")
    summary = data["summary"]
    assert summary["total"] == 0
    assert summary["by_scene"] == {"arena": 0, "legend": 0, "rank": 0, "unknown": 0}
    assert summary["calibration_ready"] == 0 and summary["calibration_blocked"] == 0
    assert summary["missing"] == {}
    assert summary["exists"] is False and summary["index_present"] is False
    assert data["live"]["running"] is False and data["watch"]["running"] is False
    assert data["live"]["recent_events"] == [] and data["watch"]["recent_events"] == []
    assert data["viewer_live_running"] is False
    assert "PROCESS_VM_READ" in data["viewer_live"]["concurrency_note"]
    assert "互不锁进程" in data["viewer_live"]["concurrency_note"]
    assert len(data["notices"]) == 4
    assert "PROCESS_VM_READ" in data["notices"][0]
    assert "不入库" in data["notices"][1]
    assert "16_6_25" in data["notices"][2] and "16_24_H" in data["notices"][2]
    assert "尚未实机验证" in data["notices"][2]
    assert "records" in data["notices"][3] and "字符串" in data["notices"][3]
    assert data["limits"]["max_upload_bytes"] == 32 * 1024 * 1024
    assert data["limits"]["live_poll"] == [0.2, 60.0]
    assert data["limits"]["watch_poll"] == [0.5, 300.0]
    assert not env.bench.exists()
    assert not env.calib.exists()


def test_status_counts_after_import(make_env):
    """有数据：总场数、分场景、就绪/待补与缺失计数都来自 air_pvp_export 的统计。"""
    env = make_env()
    body = _upload(_replay([_report(battle_id=1001)]), scene="arena", code=CODE,
                   defender_json=_defender(), use_capture_fallback=False)
    status, result = post(env.base, "/api/pvp-export/import", body)
    assert status == 200 and result["added"] == 1 and result["ready"] == 1
    data = env.status()
    summary = data["summary"]
    assert summary["total"] == 1
    assert summary["by_scene"] == {"arena": 1, "legend": 0, "rank": 0, "unknown": 0}
    assert summary["by_scene_labels"]["arena"] == "经典竞技场"
    assert summary["calibration_ready"] == 1 and summary["calibration_blocked"] == 0
    assert summary["missing"] == {}
    assert summary["exists"] is True and summary["index_present"] is True
    assert summary["by_source"] == {"aoqi-battle-replay": 1}
    # 再导入一条未就绪的排位
    status, result = post(env.base, "/api/pvp-export/import",
                          _upload(_replay([_report(battle_id=1002, enemy="排位乙")]), scene="rank",
                                  use_capture_fallback=False))
    assert status == 200 and result["incomplete"] == 1
    summary = env.status()["summary"]
    assert summary["total"] == 2
    assert summary["by_scene"]["rank"] == 1 and summary["by_scene"]["arena"] == 1
    assert summary["calibration_blocked"] == 1
    assert summary["missing"] == {"defender": 1, "attacker_formation_code": 1}
    assert summary["missing_labels"]["对手守阵（没抓到 16_24_F / 16_6_2）"] == 1


# ================================================================ 2. 导入
def test_import_upload_replay_and_detail(make_env):
    """上传 aoqi-battle-replay：入库、列表、详情（battle_summary 概览）与 include_inspection。"""
    env = make_env()
    status, result = post(env.base, "/api/pvp-export/import",
                          _upload(_replay([_report(battle_id=1100)]), scene="arena"))
    assert status == 200, result
    assert result["added"] == 1 and result["incomplete"] == 1
    assert result["files"] == 1 and result["sources"] == 1
    assert result["records"][0]["missing_fields"] == ["defender", "attacker_formation_code"]
    listing = env.records()
    assert listing["total"] == 1 and listing["shown"] == 1
    row = listing["records"][0]
    assert row["record_key"] == "bi_1100" and row["battle_id"] == 1100
    assert row["scene"] == "arena" and row["scene_source"] == "explicit"
    assert row["winner"] == 0 and row["winner_label"] == "我方胜"
    assert row["opponent_name"] == "对手甲"
    assert row["defender"]["matched"] is False
    assert row["missing_labels"] == ["对手守阵（没抓到 16_24_F / 16_6_2）", "我方进攻阵型码"]

    status, detail = get(env.base, "/api/pvp-export/records/bi_1100")
    assert status == 200, detail
    record = detail["record"]
    assert record["battle_id"] == 1100 and record["own_team_id"] == 0
    summary = detail["battle_summary"]
    assert summary["available"] is True
    assert summary["actions"] == 1 and summary["fighters"] == 3
    assert summary["rounds"] == 1
    assert [unit["name"] for unit in summary["units"]] == ["甲", "乙", "丙"]
    assert summary["units"][0]["slot"] == 0
    assert summary["action_preview"][0]["kind"] == "skill"
    assert summary["action_preview"][0]["skill_id"] == 107631
    assert detail["attacker_summary"]["fighters"][0]["name"] == "甲"
    assert detail["links"]["viewer_replay"] is None and "battle-inspection" in detail["links"]["note"]
    assert detail["defender"] is None

    status, full = get(env.base, "/api/pvp-export/records/bi_1100?include_inspection=1")
    assert status == 200
    assert len(full["inspection"]["actions"]) == 1
    assert full["inspection"]["record_key"] == "bi_1100"
    assert "inspection" not in detail                # 默认不把整份战报塞给页面

    status, error = get(env.base, "/api/pvp-export/records/bi_missing")
    assert status == 404 and "找不到" in error["error"]


def test_import_replay_batch_and_own_team_flip(make_env):
    """v2 records[] 批量 + ownTeamIds 翻转（我方在队 1）+ 一次上传多个文件。"""
    env = make_env()
    batch = {"format": "aoqi-battle-replay", "version": 2, "records": [
        {"reports": [_report(battle_id=1201, win=1, own_team=1)], "ownTeamIds": [1],
         "timeMs": 1790000000000},
        {"reports": [_report(battle_id=1202, win=1, own_team=0)], "ownTeamIds": [0],
         "timeMs": 1790000000001},
    ]}
    second = _replay([_report(battle_id=1203, win=0, own_team=0)], own_team_ids=[0])
    body = {"files": [
        {"name": "batch.json", "content_base64": _b64(batch)},
        {"name": "one.json", "content_base64": _b64(second)},
    ], "scene": "arena", "use_capture_fallback": False}
    status, result = post(env.base, "/api/pvp-export/import", body)
    assert status == 200, result
    assert result["added"] == 3 and result["files"] == 2
    rows = dict((row["record_key"], row) for row in env.records()["records"])
    assert rows["bi_1201"]["winner"] == 0            # ownTeamIds=[1] 且 win=1：我方（队 1）胜
    assert rows["bi_1202"]["winner"] == 1            # ownTeamIds=[0] 且 win=1：敌方胜
    assert rows["bi_1203"]["winner"] == 0
    for key in ("bi_1201", "bi_1202", "bi_1203"):
        assert rows[key]["scene"] == "arena"


def test_import_pcapng_upload_port_8001(make_env):
    """上传 .pcapng（源端口 8001）：解析出守阵 + 战报，配对准、就绪。"""
    env = make_env()
    messages = [_amf3_safe(_defender()), {"_cmd": "16_24_E", "br": _report(battle_id=1300)}]
    payload = _pcapng_bytes(messages, sport=8001)
    body = {"files": [{"name": "cap.pcapng", "content_base64": _b64(payload)}],
            "scene": "arena", "code": CODE, "use_capture_fallback": False}
    status, result = post(env.base, "/api/pvp-export/import", body)
    assert status == 200, result
    assert result["added"] == 1 and result["ready"] == 1 and result["failed"] == 0
    status, detail = get(env.base, "/api/pvp-export/records/bi_1300")
    assert status == 200
    record = detail["record"]
    assert record["source_info"]["kind"] == "pcapng"
    assert record["source_info"]["command"] == "16_24_E"
    assert record["opponent"]["matched"] is True
    assert record["defender_summary"]["source"] == "batch:cap.pcapng"
    assert record["calibration_ready"] is True


def test_import_local_path_and_duplicate_is_idempotent(make_env):
    """本地路径导入（不复制源文件）+ 重复导入幂等（不覆盖、update_count 不涨）。"""
    env = make_env()
    path = env.tmp / "one.json"
    path.write_text(json.dumps(_replay([_report(battle_id=1400)]), ensure_ascii=False),
                    encoding="utf-8")
    body = {"local_path": str(path), "scene": "rank", "code": CODE,
            "use_capture_fallback": False}
    status, first = post(env.base, "/api/pvp-export/import", body)
    assert status == 200 and first["added"] == 1 and first["local_path"] == str(path)
    status, second = post(env.base, "/api/pvp-export/import", body)
    assert status == 200
    assert second["added"] == 0 and second["duplicate"] == 1 and second["incomplete"] == 1
    listing = env.records()
    assert listing["total"] == 1
    detail = get(env.base, "/api/pvp-export/records/bi_1400")[1]
    assert detail["record"]["update_count"] == 0
    assert detail["record"]["scene"] == "rank"
    assert detail["record"]["scene_source"] == "explicit"
    assert detail["record"]["source_info"]["path"] == os.path.abspath(str(path))


def test_import_rejects_bad_requests(make_env, monkeypatch):
    """非法 JSON / 缺字段 / 非法 scene / 非法阵型码 / 非法路径 / 超限：全部 400 + 中文。"""
    env = make_env()
    status, error = post(env.base, "/api/pvp-export/import", {})
    assert status == 400 and "没有可导入的内容" in error["error"]

    status, error = post(env.base, "/api/pvp-export/import",
                         _upload(_replay([_report()]), scene="bad"))
    assert status == 400 and "scene" in error["error"]

    status, error = post(env.base, "/api/pvp-export/import",
                         _upload(_replay([_report()]), code="NOPE"))
    assert status == 400 and "阵型码" in error["error"]

    status, error = post(env.base, "/api/pvp-export/import",
                         {"files": [{"name": "a.json", "content_base64": "!!!not-base64"}]})
    assert status == 400 and "base64" in error["error"]

    status, error = post(env.base, "/api/pvp-export/import",
                         {"files": [{"name": "a.txt", "content_text": "x"}]})
    assert status == 400 and "扩展名" in error["error"]

    too_many = [{"name": "%02d.json" % index, "content_text": "{}"} for index in range(21)]
    status, error = post(env.base, "/api/pvp-export/import", {"files": too_many})
    assert status == 400 and "最多上传" in error["error"]

    status, error = post(env.base, "/api/pvp-export/import",
                         {"files": [{"name": "a.json"}]})
    assert status == 400 and "content_base64" in error["error"]

    status, error = post(env.base, "/api/pvp-export/import",
                         {"local_path": str(env.tmp / "nope.json")})
    assert status == 400 and "不存在" in error["error"]

    status, error = post(env.base, "/api/pvp-export/import", {"local_path": str(env.tmp)})
    assert status == 400 and "普通文件" in error["error"]

    plain = env.tmp / "note.txt"
    plain.write_text("x", encoding="utf-8")
    status, error = post(env.base, "/api/pvp-export/import", {"local_path": str(plain)})
    assert status == 400 and "扩展名" in error["error"]

    status, error = post_raw(env.base, "/api/pvp-export/import", b"{not json")
    assert status == 400 and "JSON" in error["error"]

    status, error = post(env.base, "/api/pvp-export/import", {}, ctype="text/plain")
    assert status == 400 and "application/json" in error["error"]

    status, error = post_raw(env.base, "/api/pvp-export/import",
                             json.dumps([1, 2, 3]).encode("utf-8"))
    assert status == 400 and "JSON 对象" in error["error"]

    # 32 MB 上限：把上限临时调小，避免测试里真造 32MB
    import tools.web_pvp_export as web_pvp_export
    monkeypatch.setattr(web_pvp_export, "MAX_UPLOAD_BYTES", 16)
    big = base64.b64encode(b"x" * 32).decode("ascii")
    status, error = post(env.base, "/api/pvp-export/import",
                         {"files": [{"name": "a.json", "content_base64": big}]})
    assert status == 400 and "上限" in error["error"]
    assert env.records()["total"] == 0


# ================================================================ 3. 静态首页与既有路由
def test_homepage_and_new_frontend_assets(make_env):
    """查看器首页 200、新入口脚本可访问、既有接口照旧委托给原 handler。"""
    env = make_env()
    status, html = get_text(env.base, "/")
    assert status == 200
    assert "PVP 基准导出" in html and "js/main.js" in html and 'href="#/pvp-export"' in html
    status, main_js = get_text(env.base, "/js/main.js")
    assert status == 200 and "./pvp-export/home.js" in main_js and '"pvp-export": pvpExportHome' in main_js
    status, home_js = get_text(env.base, "/js/pvp-export/home.js")
    assert status == 200 and "PVP 基准导出" in home_js
    status, data_js = get_text(env.base, "/js/pvp-export/data.js")
    assert status == 200 and "export function recordsQuery" in data_js
    status, css = get_text(env.base, "/app.css")
    assert status == 200 and ".pvp-detail" in css and ".pvp-stat-grid" in css
    status, api_js = get_text(env.base, "/js/api.js")
    assert status == 200 and "/api/pvp-export/status" in api_js


def test_existing_routes_still_work_and_pvp_unknown_is_404(make_env):
    """继承包装没有吞掉原路由：/api/runs 照旧、普通 404 照旧、只有 /api/pvp-export 走进新处理器。"""
    env = make_env()
    status, runs = get(env.base, "/api/runs")
    assert status == 200 and isinstance(runs, dict) and "regressions" in runs
    status, error = get(env.base, "/api/nope")
    assert status == 404 and "error" in error
    status, text = get_text(env.base, "/nope.js")
    assert status == 404 and "找不到" in text
    status, error = get(env.base, "/api/pvp-export/nope")
    assert status == 404 and "未知接口" in error["error"]
    status, error = post(env.base, "/api/pvp-export/nope", {})
    assert status == 404 and "未知接口" in error["error"]


# ================================================================ 4. 记录列表筛选 / 详情 / 补录
def _quote(text):
    return urllib.parse.quote(text)


def test_records_filters(make_env):
    """场景 / 就绪 / 关键词 / limit 四种筛选与非法取值。"""
    env = make_env()
    status, result = post(env.base, "/api/pvp-export/import",
                          _upload(_replay([_report(battle_id=1501, enemy="对手甲")]),
                                  scene="arena", code=CODE,
                                  defender_json=_defender(name="对手甲"),
                                  use_capture_fallback=False))
    assert status == 200 and result["ready"] == 1
    status, result = post(env.base, "/api/pvp-export/import",
                          _upload(_replay([_report(battle_id=1502, enemy="排位乙")]),
                                  scene="rank", use_capture_fallback=False))
    assert status == 200 and result["incomplete"] == 1

    listing = env.records()
    assert listing["total"] == 2 and listing["shown"] == 2
    assert [row["record_key"] for row in listing["records"]] == ["bi_1502", "bi_1501"]

    arena = env.records("?scene=arena")
    assert arena["total"] == 1 and arena["records"][0]["record_key"] == "bi_1501"
    assert env.records("?scene=legend")["total"] == 0
    assert env.records("?scene=unknown")["total"] == 0
    ready = env.records("?ready=ready")
    assert ready["total"] == 1 and ready["records"][0]["record_key"] == "bi_1501"
    blocked = env.records("?ready=incomplete")
    assert blocked["total"] == 1 and blocked["records"][0]["record_key"] == "bi_1502"
    found = env.records("?q=" + _quote("排位"))
    assert found["total"] == 1 and found["records"][0]["record_key"] == "bi_1502"
    assert env.records("?q=1501")["total"] == 1
    assert env.records("?q=" + _quote("对手甲"))["total"] == 1
    limited = env.records("?limit=1")
    assert limited["total"] == 2 and limited["shown"] == 1

    status, error = get(env.base, "/api/pvp-export/records?scene=bad")
    assert status == 400 and "scene" in error["error"]
    status, error = get(env.base, "/api/pvp-export/records?ready=bad")
    assert status == 400 and "ready" in error["error"]
    status, error = get(env.base, "/api/pvp-export/records?limit=0")
    assert status == 400 and "limit" in error["error"]


def test_patch_record_flow_and_capture_link(make_env):
    """人工补录：非法/合法阵型码、场景、胜负、备注标签、关联 capture 守阵后转就绪。"""
    env = make_env()
    status, result = post(env.base, "/api/pvp-export/import",
                          _upload(_replay([_report(battle_id=1600, enemy="对手甲")]),
                                  scene="arena", use_capture_fallback=False))
    assert status == 200 and result["added"] == 1
    key = "bi_1600"
    patch_path = "/api/pvp-export/records/%s/patch" % key

    detail = get(env.base, "/api/pvp-export/records/" + key)[1]
    assert detail["record"]["calibration_ready"] is False
    assert sorted(detail["record"]["missing_fields"]) == ["attacker_formation_code", "defender"]
    assert detail["defender"] is None

    # 非法阵型码 → 400（服务端严格 decode）
    status, error = post(env.base, patch_path, {"attacker_formation_code": "NOPE"})
    assert status == 400 and "阵型码" in error["error"]
    # 合法阵型码
    status, patched = post(env.base, patch_path, {"attacker_formation_code": CODE})
    assert status == 200, patched
    assert patched["record"]["attacker_formation_code"] == CODE
    assert patched["record"]["attacker_formation_source"] == "manual"
    assert patched["record"]["attacker_formation_self_check"]["decode_ok"] is True
    assert patched["record"]["missing_fields"] == ["defender"]
    assert "阵型码" in "、".join(patched["patch"]["changed"])

    # 场景（合法 / 非法 / 清空）
    status, patched = post(env.base, patch_path, {"scene": "legend"})
    assert patched["record"]["scene"] == "legend"
    assert patched["record"]["scene_source"] == "manual"
    status, error = post(env.base, patch_path, {"scene": "bad"})
    assert status == 400 and "scene" in error["error"]
    status, patched = post(env.base, patch_path, {"scene": None})
    assert patched["record"]["scene"] is None
    assert "scene" in patched["record"]["missing_fields"]

    # 胜负
    status, patched = post(env.base, patch_path, {"actual_winner": 1})
    assert patched["record"]["actual_winner"] == 1 and patched["record"]["winner"] == 1
    status, error = post(env.base, patch_path, {"actual_winner": 2})
    assert status == 400 and "actual_winner" in error["error"]

    # 场景补回来（后面要验证「补录守阵后就绪」）
    status, patched = post(env.base, patch_path, {"scene": "arena"})
    assert patched["record"]["scene"] == "arena"

    # 没有守阵时不能写防御之力
    status, error = post(env.base, patch_path, {"defense_buff": 25})
    assert status == 400 and "守阵" in error["error"]

    # capture/ 候选列表（写一份 *-merged.json）
    env.write_capture()
    status, candidates = get(env.base, "/api/pvp-export/capture-defenders?q=" + _quote("对手"))
    assert status == 200, candidates
    assert candidates["total"] == 1 and candidates["items"][0]["uid"] == 200429530
    row = candidates["items"][0]
    assert row["name"] == "对手甲" and row["scene"] == "经典竞技场"
    assert row["pet_count"] == 1 and row["power"] == 400000
    status, all_candidates = get(env.base, "/api/pvp-export/capture-defenders?limit=5")
    assert all_candidates["total"] == 2
    paiwei = [item for item in all_candidates["items"] if item["kind"] == "paiwei"]
    assert paiwei and paiwei[0]["defense_buff"] == 25

    # 关联 capture 守阵 → 就绪
    status, patched = post(env.base, patch_path, {"capture_defender_uid": 200429530})
    assert status == 200, patched
    assert patched["record"]["defender_summary"]["uid"] == 200429530
    assert patched["defender"]["uid"] == 200429530
    assert patched["record"]["calibration_ready"] is True
    assert patched["record"]["missing_fields"] == []
    assert patched["patch"]["calibration_ready"] is True
    # 排位守阵关联时带防御之力
    status, patched = post(env.base, patch_path, {"capture_defender_uid": 200429531})
    assert patched["defender"]["defense_buff"] == 25

    # 防御之力（排位值）与非法值
    status, patched = post(env.base, patch_path, {"defense_buff": 25})
    assert patched["defender"]["defense_buff"] == 25
    assert patched["defender_summary"]["defense_buff"] == 25
    status, error = post(env.base, patch_path, {"defense_buff": 0})
    assert status == 400 and "defense_buff" in error["error"]

    # 备注与标签（备注追加、标签替换为 air-pvp-export + 给定项）
    status, patched = post(env.base, patch_path, {"notes": "人工看过", "tags": ["手动", "复盘"]})
    assert "人工看过" in patched["record"]["notes"]
    assert set(patched["record"]["tags"]) == {"air-pvp-export", "手动", "复盘"}

    # 列表与索引都反映就绪
    listing = env.records("?ready=ready")
    assert listing["total"] == 1 and listing["records"][0]["record_key"] == key
    index = json.loads((env.bench / "index.json").read_text(encoding="utf-8"))
    assert index["entries"][key]["calibration_ready"] is True
    assert index["entries"][key]["attacker_formation_code_present"] is True

    # 真的存在一切文件（record / defender / battle-inspection）
    assert (env.bench / "battles" / key / "record.json").is_file()
    assert (env.bench / "battles" / key / "defender.json").is_file()
    assert (env.bench / "battles" / key / "battle-inspection.json").is_file()


def test_record_key_traversal_rejected(make_env):
    """record_key 必须匹配白名单且不含 ..：任何穿越写法都是 400，合法但不存在的键是 404。"""
    env = make_env()
    for path in ("/api/pvp-export/records/..%2Fx",
                 "/api/pvp-export/records/%2e%2e",
                 "/api/pvp-export/records/.hidden%2F..%2Fx"):
        status, error = get(env.base, path)
        assert status == 400, (path, error)
        assert "不合法" in error["error"]
    status, error = post(env.base, "/api/pvp-export/records/..%2Fx/patch", {"scene": "arena"})
    assert status == 400 and "不合法" in error["error"]
    status, error = get(env.base, "/api/pvp-export/records/bi_999999")
    assert status == 404 and "找不到" in error["error"]
    status, error = post(env.base, "/api/pvp-export/records/bi_999999/patch", {"scene": "arena"})
    assert status == 404


# ================================================================ 5. 同步校准集
def test_sync_calibration_dry_run_and_real(make_env):
    """安全优先：默认 dry_run；dry_run 绝不建目录；正式同步后用官方校验器端到端核对。"""
    env = make_env()
    status, empty = post(env.base, "/api/pvp-export/sync-calibration", {})
    assert status == 200
    assert empty["dry_run"] is True and empty["added"] == 0 and empty["candidates"] == 0
    assert not env.calib.exists()

    status, result = post(env.base, "/api/pvp-export/import",
                          _upload(_replay([_report(battle_id=1700)]), scene="arena", code=CODE,
                                  defender_json=_defender(), use_capture_fallback=False))
    assert status == 200 and result["ready"] == 1

    status, dry = post(env.base, "/api/pvp-export/sync-calibration", {"dry_run": True})
    assert status == 200, dry
    assert dry["dry_run"] is True and dry["candidates"] == 1 and dry["added"] == 1
    assert dry["skipped_not_ready"] == 0 and dry["invalid"] == 0
    assert dry["details"]["samples"][0]["record_key"] == "bi_1700"
    assert "没有创建" in dry["note"]
    assert not env.calib.exists()                      # dry_run 一个字节都不写

    status, real = post(env.base, "/api/pvp-export/sync-calibration", {"dry_run": False})
    assert status == 200, real
    assert real["dry_run"] is False and real["added"] == 1 and real["invalid"] == 0
    samples = sorted((env.calib / "samples").glob("*.json"))
    assert len(samples) == 1

    status, again = post(env.base, "/api/pvp-export/sync-calibration", {"dry_run": False})
    assert again["added"] == 0 and again["duplicate"] == 1

    proc = subprocess.run([sys.executable, CALIB_CLI, "validate", "--dir", str(env.calib)],
                          cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    output = proc.stdout.decode("utf-8", "replace")
    assert proc.returncode == 0, output
    assert "通过 1 条" in output and "非法 0 条" in output

    status, error = post(env.base, "/api/pvp-export/sync-calibration",
                         {"dry_run": True, "scene": "bad"})
    assert status == 400 and "scene" in error["error"]


# ================================================================ 6. live（假采集器）
def test_live_start_collects_pairs_and_dedupes(make_env):
    """注入假采集器：守阵 + 战报自动配对落盘、同帧去重、防重入 409、stop 幂等。"""
    frames = [[
        {"command": "16_24_F", "message": _defender()},
        {"command": "16_24_E", "message": {"_cmd": "16_24_E", "br": _report(battle_id=800)}},
        {"command": "16_24_E", "message": {"_cmd": "16_24_E", "br": _report(battle_id=800)}},
    ]]
    env = make_env(lambda info: FakeCollector(frames))
    status, started = post(env.base, "/api/pvp-export/live/start", {
        "pid": 4000, "poll": 0.2, "scene": "arena", "code": CODE,
        "no_warmup": True, "use_capture_fallback": False})
    assert status == 200, started
    assert started["running"] is True
    assert started["pid"] == 4000 and started["window_title"] == "Air奥奇传说"
    assert started["scene"] == "arena" and started["code"] == CODE
    assert started["auto_sync_calibration"] is False

    def ready():
        live = env.status()["live"]
        return live if (live["exported_count"] >= 1 and live["duplicate_count"] >= 1) else None
    live = wait_until(ready)
    assert live["running"] is True
    assert live["exported_count"] == 1 and live["duplicate_count"] == 1
    assert live["defender_cache_count"] == 1
    assert live["pending_battles_count"] == 0
    assert live["last_scan_at"] and live["last_error"] is None
    assert any("守阵入池" in line for line in live["recent_events"])
    assert any("新增" in line or "重复" in line for line in live["recent_events"])

    # 防重入
    status, error = post(env.base, "/api/pvp-export/live/start", {"pid": 4000})
    assert status == 409 and "已在运行" in error["error"]

    # 停止（幂等）
    status, stopped = post(env.base, "/api/pvp-export/live/stop", {})
    assert status == 200 and stopped["running"] is False
    assert stopped["stopped_at"]
    status, stopped = post(env.base, "/api/pvp-export/live/stop", {})
    assert status == 200 and stopped["running"] is False

    listing = env.records()
    assert listing["total"] == 1
    detail = get(env.base, "/api/pvp-export/records/bi_800")[1]
    assert detail["record"]["source_info"]["kind"] == "live"
    assert detail["record"]["source_info"]["command"] == "16_24_E"
    assert detail["record"]["defender_source"].startswith("live:")
    assert detail["record"]["calibration_ready"] is True


def test_live_battle_before_defender_is_backfilled(make_env):
    """战报先到（缺守阵）→ pending；守阵帧到了自动补配成已就绪。"""
    frames = [
        [{"command": "16_24_E", "message": {"_cmd": "16_24_E", "br": _report(battle_id=810)}}],
        [{"command": "16_24_F", "message": _defender()}],
    ]
    env = make_env(lambda info: FakeCollector(frames))
    status, started = post(env.base, "/api/pvp-export/live/start", {
        "pid": 4001, "poll": 0.2, "code": CODE, "scene": "arena",
        "no_warmup": True, "use_capture_fallback": False})
    assert status == 200, started
    try:
        wait_until(lambda: env.status()["live"]["pending_battles_count"] == 1)
        wait_until(lambda: env.records("?ready=ready")["total"] == 1, timeout=10.0)
        # upsert（记录落盘变就绪）与 del pending 之间有极短窗口：等 pending 归零再读状态
        wait_until(lambda: env.status()["live"]["pending_battles_count"] == 0, timeout=10.0)
        live = env.status()["live"]
        assert live["pending_battles_count"] == 0
        # exported_count 只统计「新增 + 补全」；守阵补配走 paired_pending（air_pvp_export 口径）
        assert live["exported_count"] == 1
        assert live["paired_pending"] == 1
        assert any("补配守阵" in line for line in live["recent_events"])
        detail = get(env.base, "/api/pvp-export/records/bi_810")[1]
        assert detail["record"]["calibration_ready"] is True
        assert detail["record"]["update_count"] >= 1
    finally:
        post(env.base, "/api/pvp-export/live/stop", {})


def test_live_start_validates_params_and_reports_bad_process(make_env):
    """参数先挡（pid/poll/scene/code），找不到窗口或内存采集不可用都是 400 且不留线程。"""
    env = make_env(lambda info: FakeCollector([]))
    cases = [({"pid": 0}, "pid"), ({"pid": "abc"}, "pid"), ({"poll": 0.1}, "poll"),
             ({"poll": 61}, "poll"), ({"scene": "bad"}, "scene"), ({"code": "NOPE"}, "阵型码")]
    for body, needle in cases:
        status, error = post(env.base, "/api/pvp-export/live/start", body)
        assert status == 400, (body, error)
        assert needle in error["error"], (body, error)
    assert env.status()["live"]["running"] is False

    status, error = post(env.base, "/api/pvp-export/live/start",
                         {"title": "绝对不存在的窗口标题-ZZZ-9f3c"})
    assert status == 400
    assert ("找不到游戏窗口" in error["error"]) or ("内存采集不可用" in error["error"])
    assert env.status()["live"]["running"] is False

    def boom(info):
        raise RuntimeError("模拟采集器初始化失败")
    env2 = make_env(boom)
    status, error = post(env2.base, "/api/pvp-export/live/start", {"pid": 4002})
    assert status == 400 and "无法启动内存采集" in error["error"]
    assert env2.status()["live"]["running"] is False


def test_live_and_watch_stop_are_idempotent_before_start(make_env):
    env = make_env()
    status, stopped = post(env.base, "/api/pvp-export/live/stop", {})
    assert status == 200 and stopped["running"] is False
    status, stopped = post(env.base, "/api/pvp-export/watch/stop", {})
    assert status == 200 and stopped["running"] is False


# ================================================================ 7. watch-dir
def test_watch_dir_auto_imports_new_file(make_env):
    """目录监听：非法目录 400、防重入 409、放进新文件自动入库、stop 幂等。"""
    env = make_env()
    status, error = post(env.base, "/api/pvp-export/watch/start",
                         {"watch_dir": str(env.tmp / "nope")})
    assert status == 400 and "不是已存在的目录" in error["error"]
    status, error = post(env.base, "/api/pvp-export/watch/start", {"watch_dir": ""})
    assert status == 400 and "watch_dir" in error["error"]
    plain = env.tmp / "note.json"
    plain.write_text("{}", encoding="utf-8")
    status, error = post(env.base, "/api/pvp-export/watch/start", {"watch_dir": str(plain)})
    assert status == 400 and "不是已存在的目录" in error["error"]

    status, started = post(env.base, "/api/pvp-export/watch/start", {
        "watch_dir": str(env.inbox), "poll": 0.5, "scene": "arena", "code": CODE,
        "use_capture_fallback": False})
    assert status == 200, started
    assert started["running"] is True and started["watch_dir"] == str(env.inbox)
    status, error = post(env.base, "/api/pvp-export/watch/start",
                         {"watch_dir": str(env.inbox)})
    assert status == 409 and "已在运行" in error["error"]

    target = env.inbox / "air-export.json"
    target.write_text(json.dumps(_replay([_report(battle_id=1800)]), ensure_ascii=False),
                      encoding="utf-8")
    # processed/exported 在同一把锁里累加：等 processed 到位再读，避免拿到「记录已落盘、计数未更新」的中间态
    wait_until(lambda: env.status()["watch"]["processed_count"] == 1)
    watch = env.status()["watch"]
    assert watch["exported_count"] == 1 and watch["failed_count"] == 0
    assert watch["last_scan_at"]
    assert env.status()["summary"]["total"] == 1
    detail = get(env.base, "/api/pvp-export/records/bi_1800")[1]
    assert detail["record"]["source_info"]["kind"] == "aoqi-battle-replay"
    assert detail["record"]["scene"] == "arena"

    status, stopped = post(env.base, "/api/pvp-export/watch/stop", {})
    assert status == 200 and stopped["running"] is False
    status, stopped = post(env.base, "/api/pvp-export/watch/stop", {})
    assert status == 200 and stopped["running"] is False

    # 停止后新文件不再入库
    other = env.inbox / "after-stop.json"
    other.write_text(json.dumps(_replay([_report(battle_id=1801)]), ensure_ascii=False),
                     encoding="utf-8")
    time.sleep(1.2)
    assert env.records()["total"] == 1


# ================================================================ 8. server_close 收尾
def test_server_close_stops_live_and_watch_threads(make_env):
    """包装后的 server.server_close() 会先优雅停掉 live 与 watch-dir 线程（不泄漏）。"""
    env = make_env(lambda info: FakeCollector([]))
    status, started = post(env.base, "/api/pvp-export/live/start", {
        "pid": 4003, "poll": 0.2, "no_warmup": True, "use_capture_fallback": False})
    assert status == 200 and started["running"] is True
    status, watching = post(env.base, "/api/pvp-export/watch/start", {
        "watch_dir": str(env.inbox), "poll": 0.5, "use_capture_fallback": False})
    assert status == 200 and watching["running"] is True
    wait_until(lambda: env.manager.live_state()["running"] and env.manager.watch_state()["running"])

    env.server.shutdown()
    env.server.server_close()

    assert env.manager.live_state()["running"] is False
    assert env.manager.watch_state()["running"] is False
    assert env.manager._live_thread is None
    assert env.manager._watch_thread is None
    assert env.manager.live_state()["stopped_at"]
    assert env.manager.watch_state()["stopped_at"]


def test_patch_defender_object_makes_record_ready(make_env):
    """人工补录直接给守阵对象（_defender 的 p）：归一后写入 defender.json 并转就绪。"""
    env = make_env()
    status, result = post(env.base, "/api/pvp-export/import",
                          _upload(_replay([_report(battle_id=1650, enemy="对手甲")]),
                                  scene="arena", code=CODE, use_capture_fallback=False))
    assert status == 200 and result["incomplete"] == 1
    key = "bi_1650"
    patch_path = "/api/pvp-export/records/%s/patch" % key
    status, patched = post(env.base, patch_path, {"defender": _defender()["p"]})
    assert status == 200, patched
    assert patched["defender"]["name"] == "对手甲"
    assert patched["defender"]["source"] == "manual"
    assert patched["record"]["defender_summary"]["records"] == 1
    assert patched["record"]["calibration_ready"] is True
    assert patched["record"]["missing_fields"] == []
    # 非法守阵对象 → 400
    status, error = post(env.base, patch_path, {"defender": {"uid": True}})
    assert status == 400 and "守阵" in error["error"]
    # 没有可改字段时不写盘、只回一句说明
    before = patched["record"]["update_count"]
    status, same = post(env.base, patch_path, {})
    assert status == 200 and same["patch"]["changed"] == []
    assert same["record"]["update_count"] == before


def test_status_and_records_on_empty_library_agree(make_env):
    env = make_env()
    status, listing = get(env.base, "/api/pvp-export/records")
    assert status == 200 and listing["total"] == 0 and listing["records"] == []
    assert listing["filters"] == {"scene": "all", "ready": "all", "q": "", "limit": 200}


def test_patch_defender_and_defense_buff_in_one_request(make_env):
    """同一次 PATCH 同时给守阵（capture 关联 / defender 对象）与 defense_buff：都要一次生效。

    回归点：patch_record 里 defense_buff 必须排在守阵关联之后处理，否则「记录还没有守阵」
    的校验会先抛 400，用户得点两次才能补完。
    """
    env = make_env()
    status, result = post(env.base, "/api/pvp-export/import",
                          _upload(_replay([_report(battle_id=1660, enemy="对手甲")]),
                                  scene="arena", code=CODE, use_capture_fallback=False))
    assert status == 200 and result["incomplete"] == 1
    key = "bi_1660"
    patch_path = "/api/pvp-export/records/%s/patch" % key
    env.write_capture()

    # 1) capture 关联 + 防御之力：一次请求同时给
    status, patched = post(env.base, patch_path,
                           {"capture_defender_uid": 200429530, "defense_buff": 25})
    assert status == 200, patched
    assert patched["defender"]["uid"] == 200429530
    assert patched["defender"]["name"] == "对手甲"
    assert patched["defender"]["defense_buff"] == 25
    assert patched["record"]["defender_summary"]["defense_buff"] == 25
    assert patched["record"]["calibration_ready"] is True
    assert patched["record"]["missing_fields"] == []
    changed = "、".join(patched["patch"]["changed"])
    assert "关联 capture 守阵" in changed and "防御之力=25" in changed
    on_disk = json.loads((env.bench / "battles" / key / "defender.json").read_text(encoding="utf-8"))
    assert on_disk["defense_buff"] == 25
    index = json.loads((env.bench / "index.json").read_text(encoding="utf-8"))
    assert index["entries"][key]["calibration_ready"] is True

    # 2) 直接给 defender 对象 + 防御之力（覆盖守阵自带的值）也要一次生效
    status, patched = post(env.base, patch_path,
                           {"defender": _defender()["p"], "defense_buff": 24})
    assert status == 200, patched
    assert patched["defender"]["defense_buff"] == 24
    assert patched["record"]["defender_summary"]["defense_buff"] == 24
    on_disk = json.loads((env.bench / "battles" / key / "defender.json").read_text(encoding="utf-8"))
    assert on_disk["defense_buff"] == 24

    # 3) 记录仍然没有守阵时，单独给 defense_buff 还是 400（原有的诚实校验不变）
    status, result = post(env.base, "/api/pvp-export/import",
                          _upload(_replay([_report(battle_id=1661, enemy="没有守阵的人")]),
                                  scene="arena", code=CODE, use_capture_fallback=False))
    assert status == 200 and result["incomplete"] == 1
    status, error = post(env.base, "/api/pvp-export/records/bi_1661/patch",
                         {"defense_buff": 25})
    assert status == 400 and "守阵" in error["error"]
    assert not (env.bench / "battles" / "bi_1661" / "defender.json").exists()

    # 4) 同一次请求里先清空再给值：以最后一次给的值落盘
    status, patched = post(env.base, patch_path, {"defense_buff": None})
    assert status == 200 and "defense_buff" not in (patched["defender"] or {})
    status, patched = post(env.base, patch_path, {"defense_buff": 22})
    assert patched["defender"]["defense_buff"] == 22
