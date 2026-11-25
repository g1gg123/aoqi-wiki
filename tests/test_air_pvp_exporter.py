# -*- coding: utf-8 -*-
"""tools/air_pvp_export.py（战报基准导出）与 memlive 命令表扩展的测试。

全部用 tmp_path：**绝不**在仓库的 data/ 下写任何东西（与 tests/sim/test_p3_pvp_calibration.py
同一条红线）。真实历史战报的冒烟测试只**只读**，文件不存在就 skip。
"""
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client import memlive                                            # noqa: E402
from aoqi_client.formation_code import decode as decode_code, encode as encode_code  # noqa: E402
from tests.client.netbuild import ether, frame, ip_tcp, pcapng             # noqa: E402
from tools import air_pvp_export as export                                # noqa: E402

CLI = os.path.join(ROOT, "tools", "air_pvp_export.py")
CALIB_CLI = os.path.join(ROOT, "tools", "pvp_calibration.py")
REAL_REPLAY = os.path.join(ROOT, "output", "11-17-manual", "11-25-13-22.json")
REAL_PVP1 = os.path.join(ROOT, "output", "精灵试用", "10-11", "pvp1.json")
REAL_HY = os.path.join(ROOT, "output", "精灵试用", "10-11", "hy.json")
BENCH_DIR = os.path.join(ROOT, "data", "pvp_benchmarks")
CALIB_DIR = os.path.join(ROOT, "data", "pvp_calibration")
# 测试开始时仓库里本来有没有采集产物：测试结束后必须一样（不许污染仓库）
BENCH_BATTLES_EXISTED = os.path.exists(os.path.join(BENCH_DIR, "battles"))
CALIB_EXISTED = os.path.exists(CALIB_DIR)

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
    """一场最小但结构完整的战报（battle_report 能解出 skill action）。"""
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


def _write(path, payload):
    path = str(path)
    if not os.path.isdir(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
    return path


def _options(out_dir, **kwargs):
    kwargs.setdefault("capture_dir", os.path.join(str(out_dir), "no-capture"))
    kwargs.setdefault("use_capture_fallback", False)
    kwargs.setdefault("roster_path", os.path.join(str(out_dir), "no-roster.json"))
    return export.Options(out_dir=str(out_dir), **kwargs)


def _run(args, cwd=None):
    """跑命令行 → (退出码, stdout+stderr, 实际使用的编码)。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run([sys.executable] + args, cwd=cwd or ROOT, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return proc.returncode, proc.stdout.decode("utf-8", "replace")


def _records(out_dir):
    store = export.BenchmarkStore(str(out_dir))
    return store.list_records()


def _record_by_key(out_dir, key):
    return export.BenchmarkStore(str(out_dir)).read_record(key)


def _fields(record):
    return list(record.get("missing_fields") or [])


# ================================================================ 1. memlive 扩展
def test_watch_commands_unchanged():
    """WATCH_COMMANDS 是既有契约：成员与顺序都不许动。"""
    assert memlive.WATCH_COMMANDS == (
        "16_24_A", "16_24_E", "16_24_F", "16_24_L", "16_24_O",
        "16_6_0", "16_6_2", "16_6_5", "16_6_6", "16_6_7", "16_6_10", "16_6_11",
    )
    assert len(memlive.WATCH_COMMANDS) == 12


def test_battle_review_commands_are_new_readonly_constants():
    assert memlive.PVP_BATTLE_REVIEW_COMMANDS == ("16_24_H", "16_6_12", "16_6_25", "16_6_29")
    assert memlive.PVP_BENCHMARK_COMMANDS == (
        memlive.WATCH_COMMANDS + memlive.PVP_BATTLE_REVIEW_COMMANDS)
    assert len(memlive.PVP_BENCHMARK_COMMANDS) == 16
    assert len(set(memlive.PVP_BENCHMARK_COMMANDS)) == 16
    assert all(command.startswith("16_") for command in memlive.PVP_BENCHMARK_COMMANDS)


class _FakeBackend(object):
    """最小假后端：只够 MemoryFrameCollector 做进程/内存发现。"""

    def __init__(self, pid=4000, regions=None):
        self.pid = int(pid)
        self.regions = dict(regions or {})
        self.closed = 0

    def find_window_pid(self, title_part=None):
        return self.pid

    def list_descendant_pids(self, root_pid):
        return [root_pid]

    def open_process(self, pid):
        return ("handle", pid) if int(pid) == self.pid else None

    def close_handle(self, handle):
        self.closed += 1

    def iter_readable_regions(self, handle):
        for base in sorted(self.regions):
            yield base, len(self.regions[base])

    def read_region(self, handle, base, size):
        data = self.regions.get(base)
        return None if data is None else bytes(data[:size])


@pytest.fixture
def fake_backend():
    """把 memlive 的后端换成假实现，用例结束后恢复（不碰真实进程）。"""
    backend = _FakeBackend()
    previous = memlive.set_backend(backend)
    try:
        yield backend
    finally:
        memlive.set_backend(previous)


def test_collector_commands_is_alias_of_patterns(fake_backend):
    default = memlive.MemoryFrameCollector(4000)
    assert default.commands == memlive.WATCH_COMMANDS
    assert default.patterns == tuple(memlive.DEFAULT_PATTERNS)

    legacy = memlive.MemoryFrameCollector(4000, patterns=("16_24_F", b"16_6_2"))
    assert legacy.commands == ("16_24_F", "16_6_2")
    assert legacy.patterns == (b"16_24_F", b"16_6_2")

    extended = memlive.MemoryFrameCollector(4000, commands=memlive.PVP_BENCHMARK_COMMANDS)
    assert extended.commands == memlive.PVP_BENCHMARK_COMMANDS
    assert len(extended.patterns) == 16
    assert b"16_6_25" in extended.patterns

    # 两个都给时以显式 commands 为准（patterns 的默认值不生效）
    both = memlive.MemoryFrameCollector(4000, patterns=("16_24_F",),
                                        commands=memlive.PVP_BATTLE_REVIEW_COMMANDS)
    assert both.commands == memlive.PVP_BATTLE_REVIEW_COMMANDS
    assert b"16_24_F" not in both.patterns


@pytest.mark.parametrize("command", ["16_24_H", "16_6_12"])
def test_extended_commands_actually_scan_review_frames(fake_backend, command):
    """扩展命令表真正的增量：16_24_H 与 16_6_12 只有新常量才搜得到。

    另两条（16_6_25 / 16_6_29）以 16_6_2 为前缀，旧表的字节串搜索本来就会命中它们
    （偶然，不是契约，见下一个用例），所以不放在这里断言。
    """
    body = frame({"_cmd": command, "p": {"r": 1}})
    buffer = b"\x00" * 32 + body + b"\x00" * 32
    assert memlive.scan_buffer(buffer, memlive.WATCH_COMMANDS) == []
    found = memlive.scan_buffer(buffer, memlive.PVP_BENCHMARK_COMMANDS)
    assert len(found) == 1
    assert found[0]["command"] == command
    assert found[0]["message"]["_cmd"] == command

    fake_backend.regions[0x1000] = buffer
    collector = memlive.MemoryFrameCollector(4000, commands=memlive.PVP_BENCHMARK_COMMANDS)
    items = collector.scan_once(full=True)
    assert [item["command"] for item in items] == [command]


@pytest.mark.parametrize("command", ["16_6_25", "16_6_29"])
def test_prefix_covered_review_commands_are_found_by_accident(command):
    """16_6_25 / 16_6_29 以 16_6_2 为前缀：旧表靠字节串搜索本来就能命中（偶然，不是契约）。"""
    body = frame({"_cmd": command, "p": {"r": 1}})
    buffer = b"\x00" * 32 + body + b"\x00" * 32
    found = memlive.scan_buffer(buffer, ("16_6_2",))
    assert len(found) == 1 and found[0]["command"] == command


def test_collector_default_path_still_works(fake_backend):
    """默认路径（不传 commands）行为与以前一致：仍旧只认 WATCH_COMMANDS。"""
    fake_backend.regions[0x1000] = (b"\x00" * 16
                                    + frame({"_cmd": "16_24_H", "p": {"r": 1}})
                                    + b"\x00" * 16)
    collector = memlive.MemoryFrameCollector(4000)
    assert collector.scan_once(full=True) == []


# ================================================================ 2. import：回放文件
def test_import_replay_single_with_own_team_zero(tmp_path):
    """真实形态的 aoqi-battle-replay：ownTeamIds=[0]、win=1 → 我方败。"""
    path = _write(tmp_path / "replay.json", {
        "format": "aoqi-battle-replay", "version": 1, "timeMs": 1795583555189,
        "reports": [_report(battle_id=44626281191, win=1, enemy="龙骑士飞鹰探索")],
        "ownTeamIds": [0],
    })
    out_dir = tmp_path / "bench"
    summary = export.import_inputs([path], _options(out_dir))
    assert summary["created"] == 1 and summary["failed"] == 0
    record = _record_by_key(out_dir, "bi_44626281191")
    assert record["own_team_id"] == 0
    assert record["own_team_source"] == "ownTeamIds"
    assert record["reported_winner"] == 1
    assert record["actual_winner"] == 1 and record["winner"] == 1
    assert record["scene"] is None and record["scene_source"] == "unknown"
    assert record["calibration_ready"] is False
    assert set(_fields(record)) == {"scene", "defender", "attacker_formation_code"}
    # 回放文件没有命令号，协议状态不能谎称已验证
    assert record["source_info"]["kind"] == "aoqi-battle-replay"
    assert record["source_info"]["protocol_verified"] is False
    assert os.path.isfile(record["real_battle_path"])


def test_import_replay_flips_winner_when_own_team_is_one(tmp_path):
    """ownTeamIds=[1] 时胜负要相对我方换算：win=1 → 我方胜（0）。"""
    path = _write(tmp_path / "replay.json", {
        "format": "aoqi-battle-replay", "version": 1, "timeMs": 1795000000000,
        "reports": [_report(battle_id=777001, win=1, own_team=1)],
        "ownTeamIds": [1],
    })
    out_dir = tmp_path / "bench"
    export.import_inputs([path], _options(out_dir))
    record = _record_by_key(out_dir, "bi_777001")
    assert record["own_team_id"] == 1
    assert record["reported_winner"] == 1
    assert record["actual_winner"] == 0

    # 同一份报告、敌方赢（win=0）→ 我方败
    path2 = _write(tmp_path / "replay2.json", {
        "format": "aoqi-battle-replay", "version": 1,
        "reports": [_report(battle_id=777002, win=0, own_team=1)],
        "ownTeamIds": [1],
    })
    export.import_inputs([path2], _options(out_dir))
    assert _record_by_key(out_dir, "bi_777002")["actual_winner"] == 1


def test_import_replay_batch_and_v2_container(tmp_path):
    """批量 reports[] 与 v2 容器（records[] 里每个是 v1 包）都要支持。"""
    batch = _write(tmp_path / "batch.json", {
        "format": "aoqi-battle-replay", "version": 1, "timeMs": 1795000000000,
        "reports": [_report(battle_id=101), _report(battle_id=102)],
        "ownTeamIds": [0],
    })
    v2 = _write(tmp_path / "v2.json", {
        "format": "aoqi-battle-replay", "version": 2,
        "records": [
            {"format": "aoqi-battle-replay", "version": 1, "timeMs": 1795000000001,
             "reports": [_report(battle_id=201)], "ownTeamIds": [0]},
            {"format": "aoqi-battle-replay", "version": 1, "timeMs": 1795000000002,
             "reports": [_report(battle_id=202)], "ownTeamIds": [0]},
        ],
    })
    out_dir = tmp_path / "bench"
    summary = export.import_inputs([str(tmp_path)], _options(out_dir))
    assert summary["failed"] == 0
    keys = sorted(record["record_key"] for record in _records(out_dir))
    assert keys == ["bi_101", "bi_102", "bi_201", "bi_202"]
    assert os.path.isfile(batch) and os.path.isfile(v2)


def test_import_pve_battle_is_skipped(tmp_path):
    """pve=true 的战报不是 PVP 对局，直接跳过、不落盘。"""
    path = _write(tmp_path / "pve.json", {
        "format": "aoqi-battle-replay", "version": 1,
        "reports": [_report(battle_id=301, pve=True)], "ownTeamIds": [0],
    })
    out_dir = tmp_path / "bench"
    summary = export.import_inputs([path], _options(out_dir))
    assert summary["pve"] == 1 and summary["created"] == 0
    assert _records(out_dir) == []


# ================================================================ 3. import：原始消息配对
def test_import_raw_arena_messages_pair_defender_and_code(tmp_path):
    """同一个 JSON 里的 16_24_F + 16_24_E：先入池再配对，配 --code 后校准就绪。"""
    path = _write(tmp_path / "arena.json", {
        "messages": [_defender(), {"_cmd": "16_24_E", "br": _report(battle_id=990001)}]})
    out_dir = tmp_path / "bench"
    summary = export.import_inputs([path], _options(out_dir, code=CODE, scene="arena"))
    assert summary["created"] == 1 and summary["ready"] == 1
    record = _record_by_key(out_dir, "bi_990001")
    assert record["scene"] == "arena" and record["scene_source"] == "explicit"
    assert record["calibration_ready"] is True and _fields(record) == []
    assert record["defender_source"] == "batch:arena.json"
    assert record["opponent"]["matched"] is True
    assert record["opponent"]["match"] == "name"
    assert record["attacker_formation_source"] == "explicit"
    assert record["attacker_formation_self_check"]["decode_ok"] is True
    defender = export.BenchmarkStore(str(out_dir)).read_defender("bi_990001")
    assert defender["uid"] == 200429530
    assert defender["name"] == "对手甲"
    assert "defense_buff" not in defender        # 竞技场守阵不虚构防御之力
    assert len(defender["records"]) == 1
    assert record["calibration_sample_status"] == "ready"
    assert record["calibration_sample_preview"]["actual_winner"] == 0


def test_import_raw_message_derives_scene_from_command_family(tmp_path):
    """不传 --scene 时：16_24_* → arena、16_6_* → rank（并记录置信度）。"""
    arena = _write(tmp_path / "a.json", {"_cmd": "16_24_E", "br": _report(battle_id=401)})
    rank = _write(tmp_path / "r.json", {"_cmd": "16_6_12", "br": _report(battle_id=402)})
    unknown = _write(tmp_path / "u.json", {"_cmd": "126_1", "br": _report(battle_id=403)})
    out_dir = tmp_path / "bench"
    export.import_inputs([arena, rank], _options(out_dir))
    arena_record = _record_by_key(out_dir, "bi_401")
    rank_record = _record_by_key(out_dir, "bi_402")
    assert arena_record["scene"] == "arena"
    assert arena_record["scene_source"] == "command"
    assert arena_record["scene_confidence"] == "medium"
    assert "经典/传奇" in arena_record["scene_note"]
    assert rank_record["scene"] == "rank"
    assert rank_record["scene_confidence"] == "high"
    # 不在已知命令族里 → 结构认识，但场景判不出（不猜）
    export.import_inputs([unknown], _options(out_dir))
    unknown_record = _record_by_key(out_dir, "bi_403")
    assert unknown_record["scene"] is None
    assert "scene" in _fields(unknown_record)


def test_import_rank_defender_keeps_defense_buff(tmp_path):
    """排位 16_6_2 的顶层 bi → defender.defense_buff；命令族推断 rank。"""
    defender = _defender(uid=24088786, name="重楼锁雾", cmd="16_6_2", bi=25)
    path = _write(tmp_path / "rank.json",
                  {"messages": [defender, {"_cmd": "16_6_25", "br": _report(
                      battle_id=500, enemy="重楼锁雾")}]})
    out_dir = tmp_path / "bench"
    export.import_inputs([path], _options(out_dir, code=CODE))
    record = _record_by_key(out_dir, "bi_500")
    assert record["scene"] == "rank"
    assert record["calibration_ready"] is True
    full = export.BenchmarkStore(str(out_dir)).read_defender("bi_500")
    assert full["defense_buff"] == 25
    assert full["message_kind"] == "paiwei_defend"
    assert full["protocol_verified"] is True


def test_import_missing_pieces_degrades_honestly(tmp_path):
    """缺守阵 / 缺阵型码 / 缺场景时：照样入库，但 calibration_ready=False 且缺项精确。"""
    path = _write(tmp_path / "naked.json", {"_cmd": "16_24_E",
                                            "br": _report(battle_id=600)})
    out_dir = tmp_path / "bench"
    export.import_inputs([path], _options(out_dir))
    record = _record_by_key(out_dir, "bi_600")
    assert record["calibration_ready"] is False
    assert set(_fields(record)) == {"defender", "attacker_formation_code"}
    assert record["defender_summary"] is None
    assert record["defender_path"] is None
    assert record["calibration_sample_preview"] is None
    assert record["calibration_sample_status"] == "blocked"
    assert record["defender_source"] == "none"
    assert not os.path.exists(
        os.path.join(str(out_dir), "battles", "bi_600", "defender.json"))
    # 缺阵型码时绝不编造：null + 中文原因 + 上阵信息留档
    assert record["attacker_formation_code"] is None
    assert "无法无歧义还原" in record["attacker_formation_note"]
    summary = record["attacker_summary"]
    assert summary["fighter_count"] == 2
    assert [item["slot"] for item in summary["fighters"]] == [0, 2]
    assert summary["hero_skill"] == 307517
    assert summary["formation_id"] == 17
    reasons = record["missing_reasons"]
    assert set(reasons) == {"defender", "attacker_formation_code"}
    assert "守阵池里没有玩家" in reasons["defender"]


def test_import_explicit_defender_json(tmp_path):
    """--defender-json 显式给守阵（单条），按玩家名配对。"""
    path = _write(tmp_path / "battle.json", {"_cmd": "16_24_E", "br": _report(battle_id=610)})
    defenders = _write(tmp_path / "defender.json", _defender())
    out_dir = tmp_path / "bench"
    export.import_inputs([path], _options(out_dir, code=CODE, scene="arena",
                                          defender_json=defenders))
    record = _record_by_key(out_dir, "bi_610")
    assert record["defender_source"] == "explicit-json"
    assert record["calibration_ready"] is True


def test_import_ambiguous_defender_name_is_not_matched(tmp_path):
    """同名不同 uid 的守阵判为歧义：宁可缺项，也不配错人。"""
    path = _write(tmp_path / "battle.json", {"_cmd": "16_24_E", "br": _report(battle_id=620)})
    pool = export.DefenderPool()
    for uid in (1, 2):
        pool.add(export.normalize_defender(_defender(uid=uid), source="test"))
    summary = export.import_inputs([path], _options(tmp_path / "bench"), pool=pool)
    record = _record_by_key(tmp_path / "bench", "bi_620")
    assert summary["created"] == 1
    assert record["defender_summary"] is None
    assert "歧义" in record["missing_reasons"]["defender"]


def test_import_invalid_explicit_code_is_exit_two(tmp_path):
    """显式 --code 不合法 → 命令行为参数错误（退出码 2），不写任何记录。"""
    path = _write(tmp_path / "battle.json", {"_cmd": "16_24_E", "br": _report(battle_id=630)})
    out_dir = tmp_path / "bench"
    code, output = _run([CLI, "import", "--input", path, "--code", "NOTAQLEGEND",
                         "--out-dir", str(out_dir), "--no-capture-fallback"])
    assert code == 2
    assert "--code" in output
    assert _records(out_dir) == []


# ================================================================ 4. import：抓包 / 已解析
def _amf3_safe(message):
    """AMF3Writer 的 u29 不支持负数：把守阵记录里的 -1 占位改成 0（语义等价于「无关联」）。"""
    payload = json.loads(json.dumps(message))
    for record in (payload.get("p") or {}).get("cl") or []:
        for key in ("sepi", "cepi"):
            if isinstance(record.get(key), int) and record[key] < 0:
                record[key] = 0
    return payload


def _pcapng_bytes(messages, sport=8001, mtu=1400):
    """把一批消息切成以太网帧并封成 pcapng（源端口可指定，默认 8001）。"""
    payload = b"".join(frame(message) for message in messages)
    packets = []
    for offset in range(0, len(payload), mtu):
        chunk = payload[offset:offset + mtu]
        packets.append(ether(ip_tcp("111.231.140.105", "192.168.3.8", sport, 63527,
                                    (1000 + offset) & 0xFFFFFFFF, chunk)))
    return pcapng(packets)


def test_import_pcapng_on_port_8001(tmp_path):
    """抓包解析必须同时吃 8000 与 8001：这里只给 8001。"""
    from aoqi_client.pcap import server_streams

    messages = [_amf3_safe(_defender()), {"_cmd": "16_24_E", "br": _report(battle_id=700)}]
    data = _pcapng_bytes(messages)
    path = tmp_path / "cap.pcapng"
    path.write_bytes(data)
    assert server_streams(data, port=8000) == []
    assert len(server_streams(data, port=(8000, 8001))) == 1

    out_dir = tmp_path / "bench"
    summary = export.import_inputs([str(path)], _options(out_dir, code=CODE))
    assert summary["failed"] == 0 and summary["created"] == 1
    record = _record_by_key(out_dir, "bi_700")
    assert record["source_info"]["kind"] == "pcapng"
    assert record["source_info"]["command"] == "16_24_E"
    assert record["scene"] == "arena"
    assert record["opponent"]["matched"] is True
    assert record["calibration_ready"] is True


def test_import_battle_inspection_json(tmp_path):
    """已解析的 battle-inspection.json 直接复用 battles[]。"""
    first = _write(tmp_path / "battle.json", {"_cmd": "16_24_E", "br": _report(battle_id=710)})
    out_dir = tmp_path / "bench"
    export.import_inputs([first], _options(out_dir))
    inspection = os.path.join(str(out_dir), "battles", "bi_710", "battle-inspection.json")
    assert os.path.isfile(inspection)

    payload = json.load(open(inspection, encoding="utf-8"))
    assert payload["status"] == "found"
    assert payload["actions"] == payload["battles"][0]["actions"]
    copy = _write(tmp_path / "inspection.json", payload)

    defenders = _write(tmp_path / "defender.json", _defender())
    other = tmp_path / "bench2"
    summary = export.import_inputs([copy], _options(other, code=CODE, defender_json=defenders))
    assert summary["created"] == 1 and summary["failed"] == 0
    record = _record_by_key(other, "bi_710")
    assert record["source_info"]["kind"] == "battle-inspection"
    assert record["source_info"]["path"] == os.path.abspath(copy)
    assert record["scene"] == "arena"
    assert record["calibration_ready"] is True


def test_import_dedupes_same_battle_id(tmp_path):
    """同 battle_id 再导入：幂等去重，不覆盖、不重复建目录。"""
    path = _write(tmp_path / "battle.json", {"_cmd": "16_24_E", "br": _report(battle_id=720)})
    out_dir = tmp_path / "bench"
    first = export.import_inputs([path], _options(out_dir))
    assert first["created"] == 1
    record = _record_by_key(out_dir, "bi_720")
    created_at = record["created_at"]
    updated_at = record["updated_at"]

    second = export.import_inputs([path], _options(out_dir))
    assert second["created"] == 0 and second["updated"] == 0 and second["duplicate"] == 1
    again = _record_by_key(out_dir, "bi_720")
    assert again["created_at"] == created_at
    assert again["updated_at"] == updated_at
    assert again["update_count"] == 0
    assert len(_records(out_dir)) == 1
    assert os.listdir(os.path.join(str(out_dir), "battles")) == ["bi_720"]


def test_reimport_backfills_missing_pieces(tmp_path):
    """先缺守阵/阵型码，再补上：同一条记录被「补全」，created_at 不变、update_count 自增。"""
    out_dir = tmp_path / "bench"
    naked = _write(tmp_path / "a.json", {"_cmd": "16_24_E", "br": _report(battle_id=730)})
    export.import_inputs([naked], _options(out_dir))
    before = _record_by_key(out_dir, "bi_730")
    assert before["calibration_ready"] is False

    richer = _write(tmp_path / "b.json", {
        "messages": [_defender(), {"_cmd": "16_24_E", "br": _report(battle_id=730)}]})
    summary = export.import_inputs([richer], _options(out_dir, code=CODE, scene="arena"))
    assert summary["updated"] == 1 and summary["created"] == 0
    after = _record_by_key(out_dir, "bi_730")
    assert after["created_at"] == before["created_at"]
    assert after["update_count"] == 1
    assert after["calibration_ready"] is True
    assert len(after["sources"]) == 2
    assert os.path.isfile(os.path.join(str(out_dir), "battles", "bi_730", "defender.json"))


def test_import_unknown_input_is_warned_not_crashed(tmp_path):
    path = _write(tmp_path / "weird.json", {"hello": "world"})
    out_dir = tmp_path / "bench"
    summary = export.import_inputs([path], _options(out_dir))
    assert summary["created"] == 0 and summary["failed"] == 0
    assert any("不认识的输入结构" in item for item in summary["warnings"])
    # 路径不存在是 IO 错（命令行为退出码 1），不能假装成功
    with pytest.raises(export.ExportError):
        export.import_inputs([str(tmp_path / "nope")], _options(out_dir))


# ================================================================ 4b. 守阵的其它形状
def test_import_defender_json_accepts_arena_merged_shape(tmp_path):
    """--defender-json 支持 arena-merged.json 风格的守阵条目（formation + pets）。"""
    path = _write(tmp_path / "battle.json", {"_cmd": "16_24_E", "br": _report(battle_id=640)})
    merged = _write(tmp_path / "arena-merged.json", {
        "arena": {"classic-zone1": {"top": 50, "defends": [
            {"uid": 200429530, "name": "对手甲", "rank": 1, "rank_source": "rank_list",
             "formation": {"ps": "2181#0#0#0#0#0#0#0#0", "id": 17, "addpi": 1, "hs": 307616},
             "pets": [{"id": 2181, "r": 7381, "n": "鹤隐凡尘·秩序"}]}]}}})
    out_dir = tmp_path / "bench"
    export.import_inputs([path], _options(out_dir, code=CODE, scene="arena",
                                          defender_json=merged))
    record = _record_by_key(out_dir, "bi_640")
    assert record["calibration_ready"] is True
    full = export.BenchmarkStore(str(out_dir)).read_defender("bi_640")
    assert full["uid"] == 200429530 and full["name"] == "对手甲"
    assert full["cf"]["ps"] == "2181#0#0#0#0#0#0#0#0"
    assert list(full["records"]) == ["2181"]
    assert "defense_buff" not in full


def test_import_defender_json_accepts_our_own_defender_file(tmp_path):
    """把本工具写出的 defender.json 再喂回 --defender-json 也能用（records 字典 → cl 列表）。"""
    first = _write(tmp_path / "a.json", {
        "messages": [_defender(uid=777, name="对手乙", cmd="16_6_2", bi=24),
                     {"_cmd": "16_6_12", "br": _report(battle_id=650, enemy="对手乙")}]})
    bench = tmp_path / "bench"
    export.import_inputs([first], _options(bench, code=CODE))
    exported = os.path.join(str(bench), "battles", "bi_650", "defender.json")
    assert os.path.isfile(exported)

    second = _write(tmp_path / "b.json", {"_cmd": "16_6_12",
                                          "br": _report(battle_id=651, enemy="对手乙")})
    other = tmp_path / "bench2"
    export.import_inputs([second], _options(other, code=CODE, defender_json=exported))
    record = _record_by_key(other, "bi_651")
    assert record["scene"] == "rank"
    assert record["calibration_ready"] is True
    full = export.BenchmarkStore(str(other)).read_defender("bi_651")
    assert full["defense_buff"] == 24
    assert full["uid"] == 777


def test_import_wrapped_rival_message(tmp_path):
    """16_6_11 的包装型 p.rival（结构属推断）能归一，但仍标未实证。"""
    message = {"_cmd": "16_6_11",
               "p": {"rival": {"uid": 8888, "n": "对手丙",
                               "cf": {"ps": "2181#0#0#0#0#0#0#0#0", "id": 17, "hs": 307616},
                               "cl": [{"id": 2181, "r": 7381, "sepi": 0, "cepi": 0}]}}}
    defender = export.normalize_defender(message, source="test")
    assert defender["uid"] == 8888
    assert defender["name"] == "对手丙"
    assert defender["protocol_verified"] is False
    assert "待实机抓包复验" in defender["protocol_note"]
    assert list(defender["records"]) == [2181]


# ================================================================ 5. live（假采集器）
class _FakeCollector(object):
    """按轮次吐出预置帧；吐完就返回空列表（模拟内存里没有新帧）。"""

    def __init__(self, rounds):
        self.rounds = list(rounds)
        self.calls = 0
        self.warmed = 0

    def warmup(self):
        self.warmed += 1
        return 0

    def scan_once(self, full=False):
        self.calls += 1
        return self.rounds.pop(0) if self.rounds else []


def _live_args(once=True, seconds=0.0, poll=0.01):
    return SimpleNamespace(pid=None, title=None, poll=poll, seconds=seconds, once=once,
                           no_warmup=True)


def _fake_time():
    state = {"now": 0.0}

    def clock():
        return state["now"]

    def sleep(seconds):
        state["now"] += max(float(seconds), 0.5)

    return clock, sleep


def test_live_defender_then_battle_pairs_and_writes(tmp_path):
    out_dir = tmp_path / "bench"
    collector = _FakeCollector([[
        {"command": "16_24_F", "message": _defender()},
        {"command": "16_24_E", "message": {"_cmd": "16_24_E", "br": _report(battle_id=800)}},
    ]])
    lines = []
    code = export.run_live(_live_args(), _options(out_dir, code=CODE, scene="arena"),
                           collector_factory=lambda session: collector,
                           log=lines.append)
    assert code == 0
    record = _record_by_key(out_dir, "bi_800")
    assert record["calibration_ready"] is True
    assert record["source_info"]["kind"] == "live"
    assert record["defender_source"].startswith("live:")
    assert any("守阵入池" in line for line in lines)
    assert any("新增" in line for line in lines)
    # 原子写不留 .tmp
    leftovers = []
    for root, _dirs, names in os.walk(str(out_dir)):
        leftovers.extend(name for name in names if name.endswith(".tmp"))
    assert leftovers == []


def test_live_battle_before_defender_is_backfilled(tmp_path):
    """战报先到（缺守阵）→ 记 pending；守阵帧到了自动补配成已就绪。"""
    out_dir = tmp_path / "bench"
    collector = _FakeCollector([
        [{"command": "16_24_E", "message": {"_cmd": "16_24_E", "br": _report(battle_id=810)}}],
        [{"command": "16_24_F", "message": _defender()}],
    ])
    clock, sleep = _fake_time()
    lines = []
    code = export.run_live(_live_args(once=False, seconds=1.0),
                           _options(out_dir, code=CODE, scene="arena"),
                           collector_factory=lambda session: collector,
                           log=lines.append, sleep=sleep, clock=clock)
    assert code == 0
    record = _record_by_key(out_dir, "bi_810")
    assert record["calibration_ready"] is True
    assert record["defender_summary"]["uid"] == 200429530
    assert record["update_count"] >= 1
    assert any("补配守阵" in line for line in lines)


def test_live_accepts_review_frames(tmp_path):
    """16_24_H（竞技场回顾）与 16_6_25（排位回顾）都能按结构认出来并落盘。"""
    out_dir = tmp_path / "bench"
    collector = _FakeCollector([[
        {"command": "16_24_H", "message": {"_cmd": "16_24_H", "br": _report(battle_id=820)}},
        {"command": "16_6_25", "message": {"_cmd": "16_6_25", "br": _report(battle_id=821)}},
    ]])
    export.run_live(_live_args(), _options(out_dir, code=CODE),
                    collector_factory=lambda session: collector, log=lambda line: None)
    arena = _record_by_key(out_dir, "bi_820")
    rank = _record_by_key(out_dir, "bi_821")
    assert arena["scene"] == "arena" and rank["scene"] == "rank"
    # 这两条命令没有实机样本：必须如实标未验证
    assert arena["source_info"]["protocol_verified"] is False
    assert rank["source_info"]["protocol_verified"] is False
    assert "待实机抓包复验" in arena["source_info"]["protocol_note"]


def test_live_duplicate_frame_is_idempotent(tmp_path):
    out_dir = tmp_path / "bench"
    battle = {"command": "16_6_2", "message": _defender(cmd="16_6_2", bi=25)}
    frame_item = {"command": "16_24_E", "message": {"_cmd": "16_24_E",
                                                    "br": _report(battle_id=830)}}
    collector = _FakeCollector([[battle, frame_item, frame_item]])
    export.run_live(_live_args(), _options(out_dir, code=CODE, scene="arena"),
                    collector_factory=lambda session: collector, log=lambda line: None)
    assert len(_records(out_dir)) == 1
    assert _record_by_key(out_dir, "bi_830")["update_count"] == 0


def test_live_once_without_pid_skips_real_process(tmp_path):
    """--once + 注入采集器时不去找窗口（测试里没有游戏进程也能跑）。"""
    out_dir = tmp_path / "bench"
    collector = _FakeCollector([[]])
    assert export.run_live(_live_args(), _options(out_dir),
                           collector_factory=lambda session: collector,
                           log=lambda line: None) == 0
    assert _records(out_dir) == []


# ================================================================ 6. watch-dir / status
def test_watch_dir_once_imports_new_files(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    _write(inbox / "a.json", {"_cmd": "16_24_E", "br": _report(battle_id=900)})
    out_dir = tmp_path / "bench"
    lines = []
    args = SimpleNamespace(dir=str(inbox), poll=0.01, seconds=0.0, once=True)
    clock, sleep = _fake_time()
    assert export.run_watch_dir(args, _options(out_dir, code=CODE, scene="arena"),
                                log=lines.append, sleep=sleep, clock=clock) == 0
    assert len(_records(out_dir)) == 1

    # 第二轮：同一个文件（内容/时间都没变）不该再处理
    lines2 = []
    export.run_watch_dir(args, _options(out_dir, code=CODE, scene="arena"),
                         log=lines2.append, sleep=sleep, clock=clock)
    assert len(_records(out_dir)) == 1
    assert not any(line.strip().startswith("新增：") for line in lines2)

    # 新文件出现 → 再进一条
    _write(inbox / "b.json", {"_cmd": "16_6_12", "br": _report(battle_id=901)})
    export.run_watch_dir(args, _options(out_dir, code=CODE),
                         log=lambda line: None, sleep=sleep, clock=clock)
    assert sorted(record["record_key"] for record in _records(out_dir)) == ["bi_900", "bi_901"]


def test_watch_dir_retries_half_written_file(tmp_path):
    """文件还没写完（JSON 不完整）时不当成已处理，下一轮重试。"""
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    target = inbox / "a.json"
    target.write_text('{"_cmd": "16_24_E", "br": ', encoding="utf-8")
    out_dir = tmp_path / "bench"
    args = SimpleNamespace(dir=str(inbox), poll=0.01, seconds=0.0, once=True)
    clock, sleep = _fake_time()
    lines = []
    export.run_watch_dir(args, _options(out_dir, code=CODE, scene="arena"),
                         log=lines.append, sleep=sleep, clock=clock)
    assert _records(out_dir) == []
    assert any("下一轮重试" in line for line in lines)

    _write(target, {"_cmd": "16_24_E", "br": _report(battle_id=905)})
    export.run_watch_dir(args, _options(out_dir, code=CODE, scene="arena"),
                         log=lambda line: None, sleep=sleep, clock=clock)
    assert [record["record_key"] for record in _records(out_dir)] == ["bi_905"]


def test_watch_dir_rejects_non_directory(tmp_path):
    with pytest.raises(export.ExportError):
        export.run_watch_dir(SimpleNamespace(dir=str(tmp_path / "nope"), poll=0.01,
                                            seconds=0.0, once=True), _options(tmp_path))


def test_cli_watch_dir_once(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    _write(inbox / "a.json", {"_cmd": "16_24_E", "br": _report(battle_id=910)})
    out_dir = tmp_path / "bench"
    code, output = _run([CLI, "watch-dir", "--dir", str(inbox), "--once",
                         "--out-dir", str(out_dir), "--code", CODE, "--scene", "arena",
                         "--no-capture-fallback"])
    assert code == 0, output
    assert len(_records(out_dir)) == 1


def test_cli_status_text_and_json(tmp_path):
    out_dir = tmp_path / "bench"
    empty_code, empty_output = _run([CLI, "status", "--out-dir", str(out_dir)])
    assert empty_code == 0
    assert "记录总数：0 场" in empty_output

    path = _write(tmp_path / "battle.json", {
        "messages": [_defender(), {"_cmd": "16_24_E", "br": _report(battle_id=920)}]})
    export.import_inputs([path], _options(out_dir, code=CODE, scene="arena"))
    code, output = _run([CLI, "status", "--out-dir", str(out_dir)])
    assert code == 0
    assert "记录总数：1 场" in output
    assert "校准就绪：1 场" in output
    assert "bi_920" in output

    code, output = _run([CLI, "status", "--out-dir", str(out_dir), "--json"])
    assert code == 0
    payload = json.loads(output)
    assert payload["stats"]["total"] == 1
    assert payload["stats"]["by_scene"]["arena"] == 1
    assert payload["stats"]["calibration_ready"] == 1
    assert payload["index_present"] is True and payload["index_stale"] is False
    assert payload["recent"][0]["record_key"] == "bi_920"


# ================================================================ 7. 端到端闭环
def test_end_to_end_import_sync_and_calibration_cli(tmp_path):
    """import → sync-calibration → tools/pvp_calibration.py validate/list/eval/diagnose 全绿。"""
    batch = _write(tmp_path / "batch.json", {
        "messages": [_defender(), {"_cmd": "16_24_E", "br": _report(battle_id=950)}]})
    bench = tmp_path / "bench"
    calib = tmp_path / "calib"
    code, output = _run([CLI, "import", "--input", batch, "--code", CODE, "--scene", "arena",
                         "--out-dir", str(bench), "--no-capture-fallback",
                         "--sync-calibration", "--calibration-dir", str(calib)])
    assert code == 0, output
    assert "校准同步：新增 1 条" in output
    samples = os.listdir(os.path.join(str(calib), "samples"))
    assert len(samples) == 1

    for command in ("validate", "list", "eval", "diagnose"):
        code, output = _run([CALIB_CLI, command, "--dir", str(calib)])
        assert code == 0, "%s 退出码 %r：%s" % (command, code, output)

    sample = json.load(open(os.path.join(str(calib), "samples", samples[0]), encoding="utf-8"))
    assert sample["scene"] == "arena"
    assert sample["actual_winner"] == 0
    assert sample["attacker_formation_code"] == CODE
    assert os.path.isfile(sample["real_battle_path"])
    assert sample["defender"]["uid"] == 200429530
    assert "air-pvp-export" in sample["tags"]

    from aoqi_sim import pvp_calibration as calib_mod

    notes = []
    real = calib_mod._resolve_real_battle(sample, notes)
    assert real is not None, notes
    assert notes == []
    actions = calib_mod._actions_of(real)
    skills = calib_mod._report_skill_records(actions)
    assert len(skills) == 1 and skills[0]["si"] == 107631
    assert skills[0]["actor"] == "0:1001"

    # 造一个错判，确认 diagnose 真的读到了我们写的 real_battle_path
    diagnosis = calib_mod.diagnose_mispredictions(
        [sample], predictions={sample["sample_id"]: 0.05})
    assert diagnosis["mispredicted"] == 1
    case = diagnosis["cases"][0]
    assert case["sample_diff"]["has_real_battle"] is True
    assert all("real_battle_path 读取失败" not in note for note in case["notes"])


def test_sync_calibration_dry_run_writes_nothing(tmp_path):
    path = _write(tmp_path / "battle.json", {
        "messages": [_defender(), {"_cmd": "16_24_E", "br": _report(battle_id=960)}]})
    bench = tmp_path / "bench"
    calib = tmp_path / "calib"
    export.import_inputs([path], _options(bench, code=CODE, scene="arena"))
    summary = export.sync_calibration(out_dir=str(bench), calibration_dir=str(calib),
                                      dry_run=True, log=lambda line: None)
    assert summary["candidates"] == 1 and summary["created"] == 1
    assert not os.path.exists(str(calib))
    record = _record_by_key(bench, "bi_960")
    assert record["calibration_sync"] is None


def test_sync_calibration_reports_skipped_records(tmp_path):
    bench = tmp_path / "bench"
    path = _write(tmp_path / "battle.json", {"_cmd": "16_24_E",
                                             "br": _report(battle_id=970)})
    export.import_inputs([path], _options(bench))
    summary = export.sync_calibration(out_dir=str(bench),
                                      calibration_dir=str(tmp_path / "calib"),
                                      log=lambda line: None)
    assert summary["total"] == 1 and summary["candidates"] == 0 and summary["skipped"] == 1
    assert not os.path.exists(str(tmp_path / "calib"))


# ================================================================ 8. 阵型码还原（绝不编造）
def _roster(tmp_path, slots, hero=307517):
    decoded = {"ps": [{"p": slot, "r": race} for slot, race in sorted(slots.items())],
               "sc": {"h": {"i": hero}}, "a": 0, "i": 17}
    code = encode_code(decoded)
    return _write(tmp_path / "roster.json",
                  {"pets": [], "formation": {"code": code, "decoded": decode_code(code)}})


def test_roster_formation_is_used_only_on_exact_match(tmp_path):
    """背包阵型与本场逐格一致 + 英雄技一致 → 采信；不一致 → 绝不采信。"""
    battle = {"_cmd": "16_24_E", "br": _report(battle_id=1000)}
    path = _write(tmp_path / "battle.json", battle)
    out_dir = tmp_path / "bench"
    matching = _roster(tmp_path, {0: 7631, 2: 7381})
    export.import_inputs([path], _options(out_dir, roster_path=matching))
    record = _record_by_key(out_dir, "bi_1000")
    assert record["attacker_formation_source"] == "roster_formation"
    assert record["attacker_formation_code"]
    assert record["attacker_formation_self_check"]["decode_ok"] is True
    assert record["attacker_formation_self_check"]["encode_round_trip"] is True
    assert record["attacker_roster_path"] == os.path.abspath(matching)

    other = tmp_path / "bench2"
    wrong = _roster(tmp_path, {0: 7631, 2: 7382})
    export.import_inputs([path], _options(other, roster_path=wrong))
    rejected = _record_by_key(other, "bi_1000")
    assert rejected["attacker_formation_code"] is None
    assert rejected["attacker_formation_source"] == "none"
    assert "不一致" in rejected["attacker_formation_note"]
    assert "attacker_formation_code" in _fields(rejected)


def test_roster_formation_with_wrong_hero_is_rejected(tmp_path):
    path = _write(tmp_path / "battle.json", {"_cmd": "16_24_E", "br": _report(battle_id=1010)})
    out_dir = tmp_path / "bench"
    roster = _roster(tmp_path, {0: 7631, 2: 7381}, hero=399999)
    export.import_inputs([path], _options(out_dir, roster_path=roster))
    record = _record_by_key(out_dir, "bi_1010")
    assert record["attacker_formation_code"] is None
    assert "英雄技" in record["attacker_formation_note"]


def test_explicit_code_wins_over_roster(tmp_path):
    path = _write(tmp_path / "battle.json", {"_cmd": "16_24_E", "br": _report(battle_id=1020)})
    out_dir = tmp_path / "bench"
    wrong = _roster(tmp_path, {0: 7631, 2: 7382})
    export.import_inputs([path], _options(out_dir, code=CODE, roster_path=wrong))
    record = _record_by_key(out_dir, "bi_1020")
    assert record["attacker_formation_code"] == CODE
    assert record["attacker_formation_source"] == "explicit"


def test_same_cell_companions_block_derivation(tmp_path):
    """同格多单位（神使/附属）无法无歧义还原 ps → 宁可置 None。"""
    report = _report(battle_id=1030)
    team = report["or"]["team"][0]
    team["players"][0]["cts"].append(_fighter(1003, 9999, 2, 0, "同格附属", 500, 500))
    path = _write(tmp_path / "battle.json", {"_cmd": "16_24_E", "br": report})
    out_dir = tmp_path / "bench"
    roster = _roster(tmp_path, {0: 7631, 2: 7381})
    export.import_inputs([path], _options(out_dir, roster_path=roster))
    record = _record_by_key(out_dir, "bi_1030")
    assert record["attacker_formation_code"] is None
    assert "同格" in record["attacker_formation_note"]


# ================================================================ 9. 小工具口径
def test_winner_from_report_refuses_ambiguous_values():
    assert export.winner_from_report(1, 0) == (1, "win_team_id")
    assert export.winner_from_report(0, 0) == (0, "win_team_id")
    assert export.winner_from_report(1, 1) == (0, "win_team_id")
    for value in (None, True, False, 2, -1, "x"):
        winner, reason = export.winner_from_report(value, 0)
        assert winner is None and reason


def test_resolve_own_team_is_conservative():
    report = _report()
    assert export.resolve_own_team(report, [])[0] == 0          # 按导出者昵称唯一匹配
    assert export.resolve_own_team(report, [1])[0] == 1          # ownTeamIds 优先
    ambiguous = _report()
    ambiguous["nn"] = "我"
    ambiguous["or"]["team"][1]["players"][0]["name"] = "我"
    team, source, note = export.resolve_own_team(ambiguous, [])
    assert team is None and source == "none" and "多支队伍" in note


def test_resolve_scene_rejects_unknown_explicit_value():
    with pytest.raises(export.ExportError):
        export.resolve_scene("paiwei", "16_24_E")
    scene, source, confidence, note = export.resolve_scene("auto", None)
    assert scene is None and source == "unknown" and "没有命令号" in note


def test_slot_from_xy_matches_engine_convention():
    from aoqi_sim.inputs import slot_from_xy as engine_slot

    for x in range(3):
        for y in range(3):
            assert export.slot_from_xy(x, y) == engine_slot(x, y) == y * 3 + x
    assert export.slot_from_xy(-1, 0) is None
    assert export.slot_from_xy(0, 3) is None
    assert export.slot_from_xy(None, 0) is None


def test_merge_records_only_fills_empty_fields():
    existing = {"record_key": "bi_1", "created_at": "2026-01-01T00:00:00+08:00",
                "updated_at": "2026-01-01T00:00:00+08:00", "update_count": 0,
                "scene": "arena", "actual_winner": 0, "sources": [], "notes": [], "warnings": []}
    incoming = {"scene": "rank", "actual_winner": 1, "attacker_formation_code": "AQxxLEGEND",
                "source_info": {"kind": "live", "path": None, "command": "16_24_E",
                                "reported_time": None}}
    merged, changed = export.merge_records(existing, incoming)
    assert changed is True
    assert merged["scene"] == "arena"                  # 先到的观测优先
    assert merged["actual_winner"] == 0
    assert merged["attacker_formation_code"] == "AQxxLEGEND"   # 空字段被补上
    assert merged["update_count"] == 1
    again, changed_again = export.merge_records(merged, incoming)
    assert changed_again is False


# ================================================================ 10. Schema / 仓库不污染
def test_written_files_conform_to_schema_required_fields(tmp_path):
    schema_path = os.path.join(BENCH_DIR, "schema.json")
    if not os.path.isfile(schema_path):
        pytest.skip("基准目录还没有 schema.json")
    schema = json.load(open(schema_path, encoding="utf-8"))
    definitions = schema["definitions"]
    path = _write(tmp_path / "batch.json", {
        "messages": [_defender(), {"_cmd": "16_24_E", "br": _report(battle_id=1100)}]})
    out_dir = tmp_path / "bench"
    export.import_inputs([path], _options(out_dir, code=CODE, scene="arena"))
    store = export.BenchmarkStore(str(out_dir))
    record = store.read_record("bi_1100")
    defender = store.read_defender("bi_1100")
    index = json.load(open(str(out_dir / "index.json"), encoding="utf-8"))
    for artifact, payload in (("record", record), ("defender", defender), ("index", index)):
        missing = [key for key in definitions[artifact]["required"] if key not in payload]
        assert missing == [], "%s 缺必填字段：%s" % (artifact, missing)
    assert record["kind"] == "air-pvp-benchmark-record"
    assert defender["kind"] == "air-pvp-benchmark-defender"
    assert index["kind"] == "air-pvp-benchmark-index"
    assert record["calibration_ready"] is True
    assert record["missing_fields"] == []
    assert index["stats"]["calibration_ready"] == 1
    assert index["entries"]["bi_1100"]["calibration_ready"] is True


def test_repo_benchmark_dir_keeps_only_spec_files():
    """仓库的 data/pvp_benchmarks 只允许规范文件；测试期间不许产生采集数据。"""
    if BENCH_BATTLES_EXISTED:
        pytest.skip("仓库里本来就有采集数据（本机跑过 live/import），跳过纯净性断言")
    if not os.path.isdir(BENCH_DIR):
        pytest.skip("基准目录还没建")
    names = set(os.listdir(BENCH_DIR))
    assert names <= {"README.md", "schema.json", ".gitignore"}


def test_repo_data_dirs_not_polluted_by_tests():
    assert os.path.exists(os.path.join(BENCH_DIR, "battles")) == BENCH_BATTLES_EXISTED
    assert os.path.exists(CALIB_DIR) == CALIB_EXISTED


def test_export_never_touches_calibration_dir_without_flag(tmp_path):
    """不给 --calibration-dir / --sync-calibration 时，校准目录一个字节都不该写。"""
    path = _write(tmp_path / "batch.json", {
        "messages": [_defender(), {"_cmd": "16_24_E", "br": _report(battle_id=1110)}]})
    bench = tmp_path / "bench"
    export.import_inputs([path], _options(bench, code=CODE, scene="arena"))
    assert not os.path.exists(str(tmp_path / "data"))
    assert not os.path.exists(str(tmp_path / "pvp_calibration"))


# ================================================================ 11. 真实历史战报只读冒烟
def _sha256(path):
    import hashlib

    with open(path, "rb") as stream:
        return hashlib.sha256(stream.read()).hexdigest()


@pytest.mark.skipif(not os.path.isfile(REAL_REPLAY), reason="仓库里没有真实回放样本")
def test_smoke_real_replay_file_is_read_only(tmp_path):
    """output/11-17-manual/11-25-13-22.json：真实 aoqi-battle-replay，只读解析不修改源文件。"""
    before = _sha256(REAL_REPLAY)
    out_dir = tmp_path / "bench"
    summary = export.import_inputs([REAL_REPLAY], _options(out_dir))
    assert summary["failed"] == 0 and summary["created"] == 1
    record = _record_by_key(out_dir, "bi_44626281191")
    assert record["battle_id"] == 44626281191
    assert record["own_team_id"] == 0 and record["own_team_source"] == "ownTeamIds"
    assert record["reported_winner"] == 1 and record["actual_winner"] == 1
    assert record["scene"] is None                       # 回放文件没有命令号，判不出就不猜
    assert "scene" in _fields(record)
    assert record["battle_summary"]["actions"] == 53
    assert record["battle_summary"]["fighters"] == 15
    assert record["attacker_summary"]["fighter_count"] == 8
    assert record["opponent"]["player_name"] == "龙骑士飞鹰探索"
    assert _sha256(REAL_REPLAY) == before                # 源文件一个字节都没动


@pytest.mark.skipif(not os.path.isfile(REAL_PVP1), reason="仓库里没有真实 16_24_E 样本")
def test_smoke_real_pvp_message(tmp_path):
    """output/精灵试用/10-11/pvp1.json：真实 16_24_E，结构识别出 1 场。"""
    before = _sha256(REAL_PVP1)
    out_dir = tmp_path / "bench"
    summary = export.import_inputs([REAL_PVP1], _options(out_dir))
    assert summary["failed"] == 0 and summary["created"] == 1
    record = _record_by_key(out_dir, "bi_43841144533")
    assert record["scene"] == "arena"
    assert record["opponent"]["player_name"] == "HHHINIH"
    assert record["battle_summary"]["actions"] == 177
    assert record["calibration_ready"] is False
    assert set(_fields(record)) == {"defender", "attacker_formation_code"}
    assert _sha256(REAL_PVP1) == before


@pytest.mark.skipif(not os.path.isfile(REAL_HY), reason="仓库里没有 hy.json 样本")
def test_smoke_real_second_pvp_message(tmp_path):
    """hy.json 是第二份真实 16_24_E（同一个账号、不同对手）。"""
    out_dir = tmp_path / "bench"
    export.import_inputs([REAL_HY], _options(out_dir))
    record = _record_by_key(out_dir, "bi_43853703966")
    assert record["opponent"]["player_name"] == "鬼才驱魔天鹰骑"
    assert record["actual_winner"] == 0


# ================================================================ 12. CLI 基本形状
def test_cli_help_lists_all_subcommands():
    code, output = _run([CLI, "--help"])
    assert code == 0
    for name in ("live", "import", "watch-dir", "status", "sync-calibration"):
        assert name in output


def test_cli_sync_calibration_dry_run(tmp_path):
    path = _write(tmp_path / "batch.json", {
        "messages": [_defender(), {"_cmd": "16_24_E", "br": _report(battle_id=1120)}]})
    bench = tmp_path / "bench"
    calib = tmp_path / "calib"
    export.import_inputs([path], _options(bench, code=CODE, scene="arena"))
    code, output = _run([CLI, "sync-calibration", "--out-dir", str(bench),
                         "--calibration-dir", str(calib), "--dry-run"])
    assert code == 0
    assert "可同步 1 场" in output
    assert not os.path.exists(str(calib))
    code, output = _run([CLI, "sync-calibration", "--out-dir", str(bench),
                         "--calibration-dir", str(calib)])
    assert code == 0
    assert "新增 1 条" in output
    assert len(os.listdir(os.path.join(str(calib), "samples"))) == 1


def test_cli_status_on_missing_dir(tmp_path):
    code, output = _run([CLI, "status", "--out-dir", str(tmp_path / "nothing")])
    assert code == 0
    assert "记录总数：0 场" in output
