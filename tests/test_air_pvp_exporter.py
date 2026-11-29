# -*- coding: utf-8 -*-
"""tools/air_pvp_export.py（战报基准导出）与 memlive 命令表扩展的测试。

全部用 tmp_path：**绝不**在仓库的 data/ 下写任何东西（与 tests/sim/test_p3_pvp_calibration.py
同一条红线）。真实历史战报的冒烟测试只**只读**，文件不存在就 skip。
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client import formation_code, memlive                            # noqa: E402
from aoqi_client.formation_code import decode as decode_code, encode as encode_code  # noqa: E402
from tests.client.netbuild import ether, frame, ip_tcp, pcapng             # noqa: E402
from tools import air_pvp_export as export                                # noqa: E402

# 本机主机名是中文，urllib 的代理探测会调 socket.getfqdn 抛 UnicodeDecodeError：一律走空代理 opener
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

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
    assert memlive.PVP_OWN_FORMATION_COMMANDS == ("2_2_10", "16_5_0")
    assert memlive.PVP_BENCHMARK_COMMANDS == (
        memlive.WATCH_COMMANDS + memlive.PVP_BATTLE_REVIEW_COMMANDS
        + memlive.PVP_OWN_FORMATION_COMMANDS)
    assert len(memlive.PVP_BENCHMARK_COMMANDS) == 18
    assert len(set(memlive.PVP_BENCHMARK_COMMANDS)) == 18
    # 前 16 条仍是 16_*（既有口径不变），后 2 条是我方阵型命令（2_2_10 / 16_5_0）
    assert all(command.startswith("16_") for command in memlive.PVP_BENCHMARK_COMMANDS[:16])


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
    assert len(extended.patterns) == 18
    assert b"16_6_25" in extended.patterns
    assert b"2_2_10" in extended.patterns and b"16_5_0" in extended.patterns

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

    # 「不一致」要用**不同本体**：7382 是 7355 的异灵形态（同一本体），按本体归一后不算不同。
    # 这里换成 7616（阿瑞斯，本体 7616），本场战报里根本没有它。
    other = tmp_path / "bench2"
    wrong = _roster(tmp_path, {0: 7631, 2: 7616})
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


# ================================================================ 10. 我方阵型帧（2_2_10 / 16_5_0）
def _own_formation_frame(ps="2176#1444#2188#0#0#0#0#0#0", **kwargs):
    """我方阵型帧：形状按 SWF 字节码（FormationData.setFormationInfos 的 fis/cfid/fl），

    但**没有实机样本**——本仓库 capture/ 与 output/ 里 2_2_10 / 16_5_0 出现 0 次。"""
    item = {"id": 17, "lv": 10, "ps": ps, "hs": 306553, "addpi": 6}
    item.update(kwargs)
    return {"_cmd": "2_2_10", "cfid": 17, "fl": 10, "fis": [item]}


def test_own_formation_commands_are_extension_only():
    """两条我方阵型命令只进扩展表：WATCH_COMMANDS 不变，扩展表追加在末尾。"""
    assert memlive.PVP_OWN_FORMATION_COMMANDS == ("2_2_10", "16_5_0")
    assert not set(memlive.PVP_OWN_FORMATION_COMMANDS) & set(memlive.WATCH_COMMANDS)
    assert memlive.PVP_BENCHMARK_COMMANDS[-2:] == memlive.PVP_OWN_FORMATION_COMMANDS


def test_own_formation_frame_parser_needs_known_shape(tmp_path):
    """形状不认识时宁可返回 None + 中文原因，绝不猜。"""
    records, reason = formation_code.own_formation_from_message({"_cmd": "16_24_F"})
    assert records is None and "不是我方阵型命令" in reason
    records, reason = formation_code.own_formation_from_message({"_cmd": "2_2_10", "fis": []})
    assert records is None and "形状与 SWF 字节码不符" in reason
    records, reason = formation_code.own_formation_from_message(
        {"_cmd": "2_2_10", "fis": [{"id": 17, "ps": "1#2#3"}]})
    assert records is None and "9 项" in reason


def test_own_formation_frame_becomes_valid_code():
    """能读出的帧 → 标准 AQ…LEGEND 代码（官方口径自检通过）。"""
    races = {2176: 7396, 1444: 6557, 2188: 7629}
    records, reason = formation_code.own_formation_from_message(
        _own_formation_frame(), race_of_instance=races.get)
    assert reason is None and len(records) == 1
    assert records[0]["instances"] == [2176, 1444, 2188]
    assert records[0]["current"] is True and records[0]["addpi"] == 6
    code, warnings = formation_code.own_formation_code(records[0], races)
    assert code and code.startswith("AQ") and code.endswith("LEGEND")
    decoded = formation_code.decode(code)
    assert [(e["p"], e["r"]) for e in decoded["ps"]] == [(0, 7396), (1, 6557), (2, 7629)]
    assert decoded["sc"] == {"h": {"i": 306553}}
    assert decoded["a"] == 6 and decoded["i"] == 17
    assert warnings == []


def test_own_formation_pool_requires_slot_level_match(tmp_path):
    """内存池只在「主精灵逐格一致」时才给码；不一致时拒绑并给中文原因。"""
    races = {2176: 7396, 1444: 6557, 2188: 7629}
    pool = export.OwnFormationPool(roster_races=races)
    assert pool.accept(_own_formation_frame()) is not None
    assert len(pool) == 1 and pool.entries[0]["protocol_verified"] is False
    assert "待实机抓包复验" in pool.entries[0]["protocol_note"]
    def _normalized(fid, race, x, y):
        """battle_report 规范化后的出战单位（attacker_summary 读的就是这份形状）。"""
        return {"fighter_id": fid, "team_id": 0, "race_id": race, "name": str(fid),
                "position": {"x": x, "y": y},
                "identity_flags": {"ias": False, "ibs": False, "ics": False, "is": False}}

    battle = {"fighters": [_normalized(2176, 7396, 0, 0), _normalized(1444, 6557, 1, 0),
                           _normalized(2188, 7629, 2, 0)],
              "raw": {"or": {"team": [{"players": [{"name": "我", "hs": 306553}]}]}}}
    matching = export.attacker_summary(battle, 0)
    code, source, check, note, detail = export.resolve_attacker_code(
        None, matching, active_code=False, own_pool=pool)
    assert code is not None and source == "live:2_2_10"
    assert detail["ok"] is True and check["game_parse_ok"] is True
    assert "内存实采" in note and "协议状态" in note
    # 换一个格子（主精灵不一致）→ 拒绑
    other = dict(matching)
    other["fighters"] = [dict(item, slot=(item["slot"] + 3) % 9) for item in matching["fighters"]]
    code, source, note, _detail = None, None, None, None
    code, source, _check, note, detail = export.resolve_attacker_code(
        None, other, active_code=False, own_pool=pool)
    assert code is None and source == "none"
    assert "内存池里" in note and "不一致" in note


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


# ================================================================ 13. 排位解析 / 守阵回查 / 阵型码绑定
def _rank_report(battle_id=990100, win=0, own_team=0, own_name="JKjk1520", enemy="对手甲",
                 own_mains=None, enemy_mains=None, wipe=None):
    """排位战报：**没有 nn、也没有 ownTeamIds**（16_6_12/25/29 的真实形状）。

    `own_mains` / `enemy_mains` 是 [(格号, raceId, 是否契约)]；`wipe` 给 "own" / "enemy" 时把那一方
    的所有单位终局生命写成 0（用来核对「终局生命 → 胜负」的交叉检查）。
    """
    own_mains = own_mains or [(2, 7381, False)]
    enemy_mains = enemy_mains or [(0, 7616, False)]
    def units(prefix, rows):
        return [_fighter(prefix + index, race, slot % 3, slot // 3, "U%d" % index, ics=ics)
                for index, (slot, race, ics) in enumerate(rows)]

    own = {"id": 11, "name": own_name, "nn": own_name, "hs": 307517, "sp": 9000, "fm": 17,
           "fl": 10, "items": [], "drs": [], "ea": {}, "pcbfs": "",
           "cts": units(1001, own_mains)}
    other = {"id": 12, "name": enemy, "nn": enemy, "hs": 307616, "sp": 8000, "fm": 17,
             "fl": 10, "items": [], "drs": [], "ea": {}, "pcbfs": "",
             "cts": units(2001, enemy_mains)}
    if own_team == 0:
        teams = [{"id": 0, "players": [own]}, {"id": 1, "players": [other]}]
    else:
        teams = [{"id": 0, "players": [other]}, {"id": 1, "players": [own]}]
    targets = []
    for unit in own["cts"] + other["cts"]:
        team_id = 0 if unit["id"] >= 1000 and unit["id"] < 2000 else 1
        if own_team == 1:
            team_id = 1 - team_id
        dead = (wipe == "own" and team_id == 0) or (wipe == "enemy" and team_id == 1)
        targets.append({"tci": unit["id"], "tti": team_id, "tpi": 1, "tpn": "x",
                        "isIm": False, "isse": True, "iscr": False, "ishit": True,
                        "issb": False, "isbl": False,
                        "tn": {"ahp": 0 if dead else 500, "avg": 100}})
    return {
        "ver": 1, "bi": battle_id, "win": win, "pve": False, "nn": "", "un": "10001", "lun": "",
        "or": {"sn": "", "team": teams},
        "fr": [{"bfn": 0, "isf": 0, "pr": 0, "pbn": "", "pan": "", "rl": [
            {"isor": False, "epbi": 200047, "cti": 0, "cci": 1001, "cpn": own_name,
             "csn": 1, "eps": [], "orrt": 1, "si": 107631, "prl": [], "trl": targets}]}],
    }


def test_rank_report_infers_own_team_from_own_names():
    """排位消息没有 ownTeamIds / nn：按己方白名单反推我方队伍号，绝不把己方昵称当对手。"""
    report = _rank_report()
    team, source, note = export.resolve_own_team(report, [], own_names=["JKjk1520"])
    assert team == 0 and source == "own_player_name_match" and "队伍 0" in note
    opponent = export._opponent_of({"raw": report}, team, own_names=["JKjk1520"])
    assert opponent["player_name"] == "对手甲"
    assert "JKjk1520" not in opponent["player_names"]
    assert opponent["excluded"] == [{"team_id": 0, "reason": "own_team_id"}]


def test_rank_report_without_own_names_never_uses_own_nickname():
    """连白名单都没有时：宁可判不出对手，也不能把己方玩家名写成对手名。"""
    report = _rank_report()
    team, source, note = export.resolve_own_team(report, [], own_names=[])
    assert team is None and source == "none"
    assert "ownTeamIds" in note and "白名单" in note
    opponent = export._opponent_of({"raw": report}, None, own_names=[])
    # 两支队伍都可能是对手：不做判断，但把歧义如实写出来（不拼成一个「对手名」）
    assert opponent["ambiguous"]
    assert opponent["team_id"] == 0


def test_rank_winner_matches_final_verdict():
    """win 是获胜队伍号：own=0 时 win=0 → 我方胜；win=1 → 敌方胜。"""
    for win, own_team, expected in ((0, 0, 0), (1, 0, 1), (1, 1, 0), (0, 1, 1)):
        report = _rank_report(win=win, own_team=own_team,
                              wipe="enemy" if win == own_team else "own")
        team, _source, _note = export.resolve_own_team(report, [], own_names=["JKjk1520"])
        assert team == own_team
        winner, reason = export.winner_from_report(report["win"], team)
        assert winner == expected and reason == "win_team_id"


def test_final_verdict_detects_wipe_direction():
    battle = {"fighters": [{"team_id": 0, "fighter_id": 1001},
                           {"team_id": 1, "fighter_id": 2001}],
              "actions": [{"targets": [{"kind": "fighter", "fighter_id": 1001,
                                       "reported_hp": 0},
                                      {"kind": "fighter", "fighter_id": 2001,
                                       "reported_hp": 500}]}]}
    verdict = export.final_verdict(battle)
    assert verdict["winner"] == 1 and verdict["loser"] == 0
    assert verdict["teams"]["0"]["wiped"] is True
    # 没有全灭记录时判不出（宁可判不出，也不瞎猜）
    calm = export.final_verdict({"fighters": [{"team_id": 0, "fighter_id": 1}], "actions": []})
    assert calm["winner"] is None and calm["note"]


def test_build_record_downgrades_contradictory_winner(tmp_path):
    """战报 win 与终局生命矛盾时：不写错胜负，降级为未判定并留明文原因。"""
    report = _rank_report(battle_id=990120, win=0, own_team=0, wipe="own")
    path = _write(tmp_path / "rank.json", {"_cmd": "16_6_12", "br": report})
    out_dir = tmp_path / "bench"
    export.Options  # noqa: B018 - 明确用到 Options
    options = export.Options(out_dir=str(out_dir), capture_dir=str(tmp_path / "none"),
                             use_capture_fallback=False,
                             roster_path=str(tmp_path / "none.json"),
                             own_names=["JKjk1520"], active_code=False, own_profile=False)
    export.import_inputs([path], options)
    record = _record_by_key(out_dir, "bi_990120")
    assert record["own_team_id"] == 0
    assert record["reported_winner"] == 0
    assert record["winner_verdict"]["winner"] == 1
    assert record["winner_verdict"]["consistent"] is False
    assert record["actual_winner"] is None
    assert "不一致" in record["missing_reasons"]["actual_winner"]


def _rank_capture(tmp_path, name="对手甲", uid=200429530, races=(7616, 7617), when="20261127-184628"):
    """造一份最简 capture rank-data（排位守阵）。"""
    pets = [{"id": 3000 + index, "r": race, "n": "P%d" % index, "xzdl": 30000,
             "sepi": 0, "cepi": 0} for index, race in enumerate(races)]
    ps = "#".join(str(3000 + index) for index in range(len(pets))) + "#0" * (9 - len(pets))
    data = {
        "source": "pcap",
        "job": {"name": "排位赛-传说榜前100", "mode": "paiwei", "top": 100},
        "qc": {"rank_lists": [], "defends": [{
            "order": 1, "cmd": "16_6_2", "path": ["p"], "name": name, "uid": uid,
            "formation": {"ps": ps, "id": 17, "addpi": 1, "hs": 307616, "zdl": 400000},
            "pets": pets, "buff_id": 25, "rank": 1, "rank_source": "rank_list"}]},
    }
    capture = tmp_path / "capture"
    capture.mkdir(exist_ok=True)
    _write(capture / ("roster-%s-rank-data.json" % when), data)
    return str(capture)


def test_capture_history_lookup_marks_source_and_overlap(tmp_path):
    """按对手昵称回查 capture 历史守阵：带文件名、采集时间与主精灵重叠度，绝不自动绑定。"""
    capture = _rank_capture(tmp_path)
    pool = export.load_capture_defenders(capture)
    assert len(pool.capture_files) == 1
    summary = {"fighters": [{"race_id": 7616, "slot": 0, "identity_flags": {}},
                             {"race_id": 7617, "slot": 1, "identity_flags": {}}]}
    rows, detail = pool.lookup_history("对手甲", summary=summary)
    assert len(rows) == 1
    row = rows[0]
    assert row["file"].endswith("roster-20261127-184628-rank-data.json")
    assert row["captured_time"] == "2026-11-27T18:46:28+08:00"
    assert row["exact"] is True and row["overlap_ratio"] == 1.0
    assert detail["note"] is None
    # 名字对不上时如实说「没有」，不做模糊匹配
    empty, detail2 = pool.lookup_history("另一个玩家", summary=summary)
    assert empty == [] and "没有玩家" in detail2["note"]
    # 己方白名单里的名字一律不当对手
    own, detail3 = pool.lookup_history("对手甲", summary=summary, owned=["对手甲"])
    assert own == [] and "己方白名单" in detail3["note"]


def test_find_capture_defenders_reports_partial_overlap(tmp_path):
    """历史守阵与战报重叠不足时：exact=False，仍如实列出文件与比例。"""
    capture = _rank_capture(tmp_path, races=(7616, 7000))
    rows, detail = export.find_capture_defenders(
        capture, player_name="对手甲",
        summary={"fighters": [{"race_id": 7616, "slot": 0, "identity_flags": {}}]})
    assert len(rows) == 1 and rows[0]["exact"] is False
    assert rows[0]["overlap"] == [7616] and rows[0]["overlap_ratio"] == 0.5
    assert detail["name"] == "对手甲"


def test_own_profile_file_and_env_supply_own_names(tmp_path, monkeypatch):
    """--own-name / 环境变量 / .own_profile.json 三处合并（并且去重保序）。"""
    bench = tmp_path / "bench"
    bench.mkdir()
    _write(bench / export.OWN_PROFILE_NAME, {"names": ["甲", "乙"]})
    monkeypatch.setenv(export.OWN_NAMES_ENV, "丙,甲")
    info = export.load_own_profile(str(bench), ["丁"])
    assert info["names"] == ["丁", "丙", "甲", "乙"]
    assert info["sources"] == ["cli", "env", "profile"]
    assert info["profile_present"] is True


def test_own_names_can_come_from_verified_records(tmp_path):
    """已落盘的高置信记录（ownTeamIds / 导出者昵称）也补充己方昵称。"""
    path = _write(tmp_path / "arena.json", {
        "messages": [_defender(), {"_cmd": "16_24_E", "br": _report(battle_id=1310)}]})
    bench = tmp_path / "bench"
    export.import_inputs([path], _options(bench, code=CODE, scene="arena"))
    names = export.own_names_from_store(str(bench))
    assert [name for name, _key in names] == ["我"]
    info = export.load_own_profile(str(bench), verify_records=True)
    assert "verified_records" in info["sources"] and "我" in info["names"]


def test_active_code_binds_only_when_main_units_match(tmp_path):
    """出战阵型码：主精灵逐格一致才自动绑定，不一致拒绑并给出差异。"""
    bench = tmp_path / "bench"
    bench.mkdir()
    report = _rank_report(battle_id=1320, own_mains=[(2, 7381, False)])
    summary = export.attacker_summary({"fighters": [
        {"team_id": 0, "fighter_id": 1001, "race_id": 7381, "name": "乙",
         "position": {"x": 2, "y": 0}, "identity_flags": {}}]}, 0)
    good = encode_code({"ps": [{"p": 2, "r": 7381}], "sc": {"h": {"i": 307517}}, "a": 0, "i": 17})
    export.write_active_code(str(bench), good, scene="rank", source="test")
    code, source, check, note, detail = export.resolve_code_from_active(summary, str(bench), "rank")
    assert code == good and source == "active_code_verified" and check["decode_ok"] is True
    assert detail["ok"] is True and note
    # 换了站位（0 号格）就不一致：拒绑，并点名差异
    summary_wrong = export.attacker_summary({"fighters": [
        {"team_id": 0, "fighter_id": 1001, "race_id": 7381, "name": "乙",
         "position": {"x": 0, "y": 0}, "identity_flags": {}}]}, 0)
    code2, source2, _check2, note2, detail2 = export.resolve_code_from_active(
        summary_wrong, str(bench), "rank")
    assert code2 is None and source2 == "none"
    assert detail2["ok"] is False and detail2["diff"]
    assert "不一致" in note2 and "拒绝绑定" in note2
    # 契约/召唤精灵（ics）不参与主精灵核验：它出现与否都不影响判定
    summary_ics = export.attacker_summary({"fighters": [
        {"team_id": 0, "fighter_id": 1001, "race_id": 7381, "name": "乙",
         "position": {"x": 2, "y": 0}, "identity_flags": {}},
        {"team_id": 0, "fighter_id": 1002, "race_id": 6521, "name": "丙",
         "position": {"x": 0, "y": 0}, "identity_flags": {"ics": True}}]}, 0)
    ok3, _d3 = export.verify_code_against_summary(good, summary_ics)
    assert ok3 is True
    assert summary["team_id"] == 0 and report["win"] == 0


def test_active_code_scene_mismatch_is_refused(tmp_path):
    """上报的代码记录的是竞技场，本场是排位 → 拒绑（场景不符宁可缺项）。"""
    bench = tmp_path / "bench"
    bench.mkdir()
    code = encode_code({"ps": [{"p": 2, "r": 7381}], "sc": {"h": {"i": 307517}}, "a": 0, "i": 17})
    export.write_active_code(str(bench), code, scene="arena", source="test")
    summary = export.attacker_summary({"fighters": [
        {"team_id": 0, "fighter_id": 1001, "race_id": 7381, "name": "乙",
         "position": {"x": 2, "y": 0}, "identity_flags": {}}]}, 0)
    got, source, _check, note, _detail = export.resolve_code_from_active(
        summary, str(bench), "rank")
    assert got is None and source == "none" and "场景" in note


def test_active_code_post_rejects_bad_code(tmp_path):
    with pytest.raises(export.ExportError):
        export.write_active_code(str(tmp_path), "NOT-A-CODE", scene="arena")
    assert not os.path.exists(export.active_code_path(str(tmp_path)))


def test_reparse_refreshes_rank_records(tmp_path):
    """reparse：旧记录（己方昵称被当成对手）→ 反推出 own_team_id 与胜负。"""
    bench = tmp_path / "bench"
    bench.mkdir()
    report = _rank_report(battle_id=1330, win=0, own_team=0)
    export.Options
    options = export.Options(out_dir=str(bench), capture_dir=str(tmp_path / "none"),
                             use_capture_fallback=False,
                             roster_path=str(tmp_path / "none.json"), active_code=False,
                             own_profile=False)
    path = _write(tmp_path / "rank.json", {"_cmd": "16_6_12", "br": report})
    export.import_inputs([path], options, )
    record = _record_by_key(bench, "bi_1330")
    # 模拟旧版本解析结果：没有 own_team_id、对手名是己方昵称
    record.update({"own_team_id": None, "own_team_source": "none", "actual_winner": None,
                   "winner": None,
                   "opponent": {"team_id": 0, "player_name": "JKjk1520",
                                "player_names": ["JKjk1520", "对手甲"], "uid": None,
                                "matched": False, "match": "none"}})
    export.finalize_record(record, export.BenchmarkStore(str(bench)).read_defender("bi_1330"))
    export.BenchmarkStore(str(bench)).write(record, None, None)
    summary = export.reparse_records(out_dir=str(bench), own_names=["JKjk1520"],
                                     active_code=False, own_profile=False)
    assert summary["total"] == 1 and summary["updated"] == 1 and summary["failed"] == 0
    refreshed = _record_by_key(bench, "bi_1330")
    assert refreshed["own_team_id"] == 0
    assert refreshed["own_team_source"] == "own_player_name_match"
    assert refreshed["actual_winner"] == 0
    assert refreshed["opponent"]["player_name"] == "对手甲"
    assert "JKjk1520" not in refreshed["opponent"]["player_names"]
    # index.json 也一起刷新（摘要里带的就是 0 = 我方胜）
    index = json.load(open(str(bench / "index.json"), encoding="utf-8"))
    assert index["entries"]["bi_1330"]["winner"] == 0


def test_reparse_keeps_existing_defender_and_creation_time(tmp_path):
    """重解析不丢当年配对到的守阵，也不改 created_at（它不是一次新采集）。"""
    path = _write(tmp_path / "arena.json", {
        "messages": [_defender(), {"_cmd": "16_24_E", "br": _report(battle_id=1340)}]})
    bench = tmp_path / "bench"
    export.import_inputs([path], _options(bench, code=CODE, scene="arena"))
    before = _record_by_key(bench, "bi_1340")
    summary = export.reparse_records(out_dir=str(bench), capture_dir=str(tmp_path / "none"),
                                     use_capture_fallback=False, active_code=False,
                                     own_profile=False, code=CODE)
    after = _record_by_key(bench, "bi_1340")
    assert summary["failed"] == 0
    assert after["created_at"] == before["created_at"]
    assert after["defender_summary"]["name"] == "对手甲"
    assert after["defender_source"] == before["defender_source"]
    assert after["calibration_ready"] is True


def test_refresh_index_rebuilds_from_records(tmp_path):
    path = _write(tmp_path / "arena.json", {
        "messages": [_defender(), {"_cmd": "16_24_E", "br": _report(battle_id=1350)}]})
    bench = tmp_path / "bench"
    export.import_inputs([path], _options(bench, code=CODE, scene="arena"))
    os.remove(str(bench / "index.json"))
    index = export.refresh_index(str(bench))
    assert index["entries"]["bi_1350"]["calibration_ready"] is True
    assert json.load(open(str(bench / "index.json"), encoding="utf-8"))["stats"]["total"] == 1


def test_backfill_code_single_and_all_missing(tmp_path):
    """backfill-code：只绑定通过主精灵核验的场次；--force 才强制并留明文告警。"""
    bench = tmp_path / "bench"
    bench.mkdir()
    # 两场：一场我方主精灵是 7381@2，一场是 7616@0
    options = export.Options(out_dir=str(bench), capture_dir=str(tmp_path / "none"),
                             use_capture_fallback=False,
                             roster_path=str(tmp_path / "none.json"), active_code=False,
                             own_profile=False, own_names=["JKjk1520"])
    path_a = _write(tmp_path / "a.json", {"_cmd": "16_6_12", "br": _rank_report(
        battle_id=1360, own_mains=[(2, 7381, False)])})
    path_b = _write(tmp_path / "b.json", {"_cmd": "16_6_12", "br": _rank_report(
        battle_id=1361, own_mains=[(0, 7616, False)])})
    export.import_inputs([path_a, path_b], options)
    code = encode_code({"ps": [{"p": 2, "r": 7381}], "sc": {"h": {"i": 307517}}, "a": 0, "i": 17})
    summary = export.backfill_formation_code(out_dir=str(bench), code=code, all_missing=True,
                                             own_profile=False)
    bound = [item["record_key"] for item in summary["bound"]]
    skipped = [item["record_key"] for item in summary["skipped"]]
    assert bound == ["bi_1360"] and skipped == ["bi_1361"]
    record = _record_by_key(bench, "bi_1360")
    assert record["attacker_formation_code"] == code
    assert record["attacker_formation_source"] == "manual_backfill_verified"
    assert record["calibration_ready"] is False          # 守阵还缺（本场没配 capture）
    assert "attacker_formation_code" not in record["missing_fields"]
    other = _record_by_key(bench, "bi_1361")
    assert other["attacker_formation_code"] is None
    # --force 才绑定，并把核验差异写进 warnings
    forced = export.backfill_formation_code(out_dir=str(bench), code=code,
                                            keys=["bi_1361"], force=True,
                                            own_profile=False)
    assert [item["record_key"] for item in forced["bound"]] == ["bi_1361"]
    forced_record = _record_by_key(bench, "bi_1361")
    assert forced_record["attacker_formation_source"] == "manual_backfill_forced"
    assert any("核验不通过" in item for item in forced_record["warnings"])
    # 单条模式 + 不存在的记录 → 参数错误
    with pytest.raises(export.ExportError):
        export.backfill_formation_code(out_dir=str(bench), code=code,
                                       keys=["bi_nope"], own_profile=False)


def test_backfill_code_cli_all_missing(tmp_path):
    bench = tmp_path / "bench"
    bench.mkdir()
    options = export.Options(out_dir=str(bench), capture_dir=str(tmp_path / "none"),
                             use_capture_fallback=False,
                             roster_path=str(tmp_path / "none.json"), active_code=False,
                             own_profile=False, own_names=["JKjk1520"])
    path = _write(tmp_path / "a.json", {"_cmd": "16_6_12", "br": _rank_report(
        battle_id=1370, own_mains=[(2, 7381, False)])})
    export.import_inputs([path], options)
    code = encode_code({"ps": [{"p": 2, "r": 7381}], "sc": {"h": {"i": 307517}}, "a": 0, "i": 17})
    exit_code, output = _run([CLI, "backfill-code", "--out-dir", str(bench), "--code", code,
                              "--all-missing"])
    assert exit_code == 0, output
    assert "已绑定 1 场" in output



# ================================================================ 14. 出战阵型码 API（服务端）与活采集自动绑定
def _sea_new(tmp_path):
    """最小查看器服务（tmp 基准目录）+ 起线程；调用方负责 close()。"""
    import threading
    import web_main

    holder = {}
    server = web_main.create_server(
        port=0, root=str(tmp_path / "out"), cache=str(tmp_path / "cache"),
        roster_dir=str(tmp_path), capture_dir=str(tmp_path),
        benchmark_dir=str(tmp_path / "bench"), calibration_dir=str(tmp_path / "calib"),
        pvp_export=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    holder["server"] = server
    holder["base"] = "http://127.0.0.1:%d" % server.server_address[1]
    return holder


def _json_call(base, path, method="GET", body=None, headers=None):
    import urllib.request
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = dict(headers or {})
    if data is not None:
        headers.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with OPENER.open(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw}


def test_active_code_api_get_post_and_validation(tmp_path):
    """GET/POST /api/pvp/active-attack-code：读写 .active_attack_code.json，坏码 400、外站 400。"""
    holder = _sea_new(tmp_path)
    try:
        base = holder["base"]
        status, data = _json_call(base, "/api/pvp/active-attack-code")
        assert status == 200 and data["available"] is False and data["code"] is None
        status, data = _json_call(base, "/api/pvp/active-attack-code", "POST", {"code": "NOT-AQ"})
        assert status == 400 and "阵型代码" in data["error"]
        status, data = _json_call(base, "/api/pvp/active-attack-code", "POST",
                                  {"code": CODE}, {"Origin": "http://evil.example"})
        assert status == 400
        status, data = _json_call(base, "/api/pvp/active-attack-code", "POST",
                                  {"code": CODE, "scene": "arena", "source": "test"})
        assert status == 200 and data["code"] == CODE and data["scene"] == "arena"
        target = tmp_path / "bench" / ".active_attack_code.json"
        assert target.is_file()
        payload = json.load(open(str(target), encoding="utf-8"))
        assert payload["code"] == CODE and payload["source"] == "test"
        status, data = _json_call(base, "/api/pvp/active-attack-code")
        assert status == 200 and data["available"] is True and data["code"] == CODE
    finally:
        holder["server"].shutdown()
        holder["server"].server_close()


def test_active_code_api_unknown_path_is_404(tmp_path):
    """没挂 PVP 导出管理器时：未知 /api 路径照旧 404（新接口不吞别的路由）。"""
    holder = _sea_new(tmp_path)
    try:
        status, data = _json_call(holder["base"], "/api/pvp/active-attack-code-nope")
        assert status == 404
    finally:
        holder["server"].shutdown()
        holder["server"].server_close()


def test_live_session_binds_active_code_only_when_verified(tmp_path):
    """live 采集：出战阵型码与战报我方主精灵一致才绑定，不一致拒绑并留明文告警。"""
    out_dir = tmp_path / "bench"
    out_dir.mkdir()
    code = encode_code({"ps": [{"p": 2, "r": 7381}], "sc": {"h": {"i": 307517}}, "a": 0, "i": 17})
    export.write_active_code(str(out_dir), code, scene="arena", source="test")
    collector = _FakeCollector([[
        {"command": "16_24_F", "message": _defender()},
        {"command": "16_24_E", "message": {"_cmd": "16_24_E",
                                           "br": _report(battle_id=8200)}},
    ]])
    lines = []
    export.run_live(_live_args(), export.Options(
        out_dir=str(out_dir), capture_dir=str(tmp_path / "none"), use_capture_fallback=False,
        roster_path=str(tmp_path / "none.json"), own_profile=False),
        collector_factory=lambda session: collector, log=lines.append)
    record = _record_by_key(out_dir, "bi_8200")
    assert record["attacker_formation_code"] == code
    assert record["attacker_formation_source"] == "active_code_verified"
    assert record["calibration_ready"] is True


def test_live_session_refuses_mismatched_active_code(tmp_path):
    """出战阵型码与战报我方主精灵不一致：拒绑、留告警、仍照常落盘。"""
    out_dir = tmp_path / "bench"
    out_dir.mkdir()
    other = encode_code({"ps": [{"p": 5, "r": 7616}], "sc": {"h": {"i": 307517}}, "a": 0, "i": 17})
    export.write_active_code(str(out_dir), other, scene="arena", source="test")
    collector = _FakeCollector([[
        {"command": "16_24_F", "message": _defender()},
        {"command": "16_24_E", "message": {"_cmd": "16_24_E",
                                           "br": _report(battle_id=8210)}},
    ]])
    lines = []
    export.run_live(_live_args(), export.Options(
        out_dir=str(out_dir), capture_dir=str(tmp_path / "none"), use_capture_fallback=False,
        roster_path=str(tmp_path / "none.json"), own_profile=False),
        collector_factory=lambda session: collector, log=lines.append)
    record = _record_by_key(out_dir, "bi_8210")
    assert record["attacker_formation_code"] is None
    assert record["attacker_formation_source"] == "none"
    assert "attacker_formation_code" in record["missing_fields"]
    assert any("阵型码" in item for item in record["warnings"])
    assert any("拒绝绑定" in line for line in lines)


def test_reparse_cli_refreshes_rank_records(tmp_path):
    """reparse --own-name 命令行：4 场排位式的旧记录被修复（不再把己方昵称当对手）。"""
    bench = tmp_path / "bench"
    bench.mkdir()
    options = export.Options(out_dir=str(bench), capture_dir=str(tmp_path / "none"),
                             use_capture_fallback=False,
                             roster_path=str(tmp_path / "none.json"), active_code=False,
                             own_profile=False)
    path = _write(tmp_path / "rank.json", {"_cmd": "16_6_12", "br": _rank_report(
        battle_id=8220, win=1, own_team=0)})
    export.import_inputs([path], options)
    code, output = _run([CLI, "reparse", "--out-dir", str(bench),
                         "--own-name", "JKjk1520", "--no-active-code"])
    assert code == 0, output
    assert "重解析完成" in output
    record = _record_by_key(bench, "bi_8220")
    assert record["own_team_id"] == 0
    assert record["own_team_source"] == "own_player_name_match"
    assert record["opponent"]["player_name"] == "对手甲"


def test_backfill_code_cli_skips_unverified_with_reason(tmp_path):
    """backfill-code CLI：不匹配的场次跳过并打印主精灵明细，退出码 2。"""
    bench = tmp_path / "bench"
    bench.mkdir()
    options = export.Options(out_dir=str(bench), capture_dir=str(tmp_path / "none"),
                             use_capture_fallback=False,
                             roster_path=str(tmp_path / "none.json"), active_code=False,
                             own_profile=False, own_names=["JKjk1520"])
    path = _write(tmp_path / "rank.json", {"_cmd": "16_6_12", "br": _rank_report(
        battle_id=8230, own_mains=[(0, 7616, False)])})
    export.import_inputs([path], options)
    code = encode_code({"ps": [{"p": 2, "r": 7381}], "sc": {"h": {"i": 307517}}, "a": 0, "i": 17})
    exit_code, output = _run([CLI, "backfill-code", "--out-dir", str(bench), "--code", code,
                              "--all-missing"])
    assert exit_code == 2, output
    assert "未通过核验" in output and "战报主精灵" in output


# ================================================================ 15. 2026-11-29 实机两处缺陷回归
#
# Bug 1：阵型码按规范写本体 raceId，战报 cts[].raceId 是穿皮肤后的皮肤 raceId；同格还会有
#        icr=True 的猎手/替身附加单位。核验函数既没把皮肤归到本体、也没过滤 icr，导致 100% 正确
#        的真实攻阵码被误拒（实机 bi_44701251259 / bi_44700865792）。
# Bug 2：live（CLI 与 Web）调反编时没加载 cache/ 里的图鉴与 SummonConfig，含契约精灵的场次全部
#        报「召唤表 SummonConfig 不可用」。
def _summary_fighter(fid, race, x, y, ias=False, ibs=False, ics=False, icr=False, team=0):
    """battle_report 的 fighter 形状（position + identity_flags + is_chaser）。"""
    return {"team_id": team, "fighter_id": fid, "race_id": race, "name": "U%d" % fid,
            "position": {"x": x, "y": y},
            "identity_flags": {"ias": ias, "ibs": ibs, "ics": ics, "is": False},
            "is_chaser": icr, "hp": 100, "max_hp": 100, "vigour": 100}


def _fake_pet_dictionary():
    """10 只精灵的最小图鉴：皮肤 → 本体的 groupRaceId 链（数字与实机误拒场一致）。"""
    rows = [(7532, 0), (7721, 7532), (7605, 0), (7631, 7605), (7580, 0), (7588, 7580),
            (7355, 0), (7381, 7355), (7382, 7355), (7319, 0), (7335, 7319), (6877, 0),
            (6567, 0), (6569, 6567)]
    return dict((str(race), {"raceId": race, "groupRaceId": group}) for race, group in rows)


def test_verify_normalizes_skin_and_filters_icr():
    """实机 Bug 1 回归：本体 raceId 的阵型码 vs 皮肤 raceId 的战报 + 同格 icr 猎手 → 核验通过。"""
    summary = export.attacker_summary({"fighters": [
        _summary_fighter(2188, 7721, 0, 0),                 # 0 号格：皮肤 7721（本体 7532）
        _summary_fighter(2208, 7631, 1, 0),                 # 1 号格：皮肤 7631（本体 7605）
        _summary_fighter(2207, 7588, 0, 1),                 # 3 号格：皮肤 7588（本体 7580）
        _summary_fighter(2210, 7382, 1, 1, icr=True),       # 4 号格：猎手/替身，不占格
        _summary_fighter(2181, 7381, 1, 1),                 # 4 号格：皮肤 7381（本体 7355）
        _summary_fighter(2092, 6877, 0, 2, ics=True),       # 契约/召唤精灵，不进主精灵核验
        _summary_fighter(2138, 7335, 1, 2),                 # 7 号格：皮肤 7335（本体 7319）
    ]}, 0)
    # battle_report 只在 is_chaser 里给 icr；attacker_summary 必须把它补进 identity_flags
    icr_row = [row for row in summary["fighters"] if row["fighter_id"] == 2210][0]
    assert icr_row["identity_flags"]["icr"] is True

    code = encode_code({"ps": [{"p": 0, "r": 7532}, {"p": 1, "r": 7605}, {"p": 3, "r": 7580},
                               {"p": 4, "r": 7355}, {"p": 7, "r": 7319}],
                        "sc": {"h": {"i": 307605}}, "a": 0, "i": 17})
    ok, detail = export.verify_code_against_summary(code, summary,
                                                    dictionary=_fake_pet_dictionary())
    assert ok is True
    assert detail["dictionary_available"] is True
    assert detail["report_slots"] == {"0": 7532, "1": 7605, "3": 7580, "4": 7355, "7": 7319}
    assert detail["report_slots_raw"]["0"] == 7721 and detail["report_slots_raw"]["4"] == 7381
    # icr 单位不会被记成同格的第二只主精灵
    assert [item for item in detail["normalized"] if item["slot"] == 4][0]["skin"] == 7381
    assert {item["slot"] for item in detail["normalized"]} == {0, 1, 3, 4, 7}
    assert "皮肤→本体" in detail["normalization_note"]


def test_verify_still_refuses_different_base_after_normalization():
    """归一化之后本体或格子不同仍必须严格拒绑（不许拿皮肤号模糊放过）。"""
    summary = export.attacker_summary({"fighters": [_summary_fighter(1, 7721, 0, 0)]}, 0)
    dictionary = _fake_pet_dictionary()
    # 本体不同：7721 归到 7532，代码写 7605 → 拒绑，差异里同时带本体与皮肤号
    code = encode_code({"ps": [{"p": 0, "r": 7605}], "sc": {"h": {"i": 307605}}, "a": 0, "i": 17})
    ok, detail = export.verify_code_against_summary(code, summary, dictionary=dictionary)
    assert ok is False and detail["diff"]
    assert detail["diff"][0]["report"] == 7532 and detail["diff"][0]["report_raw"] == 7721
    # 格子不同：本体 7532 写到 1 号格 → 同样拒绑
    code2 = encode_code({"ps": [{"p": 1, "r": 7532}], "sc": {"h": {"i": 307605}}, "a": 0, "i": 17})
    ok2, detail2 = export.verify_code_against_summary(code2, summary, dictionary=dictionary)
    assert ok2 is False and detail2["diff"]


def test_verify_falls_back_to_raw_compare_without_dictionary(monkeypatch):
    """图鉴不可用时的平滑回退：不做归一，按原始 raceId 直接比对（皮肤号会因此对不上）。"""
    monkeypatch.setattr(export, "official_sources", lambda *args, **kwargs: (None, None))
    summary = export.attacker_summary({"fighters": [_summary_fighter(1, 7721, 0, 0)]}, 0)
    code = encode_code({"ps": [{"p": 0, "r": 7532}], "sc": {"h": {"i": 307605}}, "a": 0, "i": 17})
    ok, detail = export.verify_code_against_summary(code, summary)
    assert ok is False
    assert detail["dictionary_available"] is False
    assert "图鉴不可用" in detail["normalization_note"]


def test_official_sources_is_process_singleton(monkeypatch):
    """官方资源在进程内只离线解析一次（live 每帧都核验也不能反复读 SWF）。"""
    export.reset_official_sources()
    calls = []

    def fake_official_sources(cache_dir=None, log=None):
        calls.append(cache_dir)
        return {"7532": {"raceId": 7532}}, {"7532": {}}

    monkeypatch.setattr(export, "_official_sources", fake_official_sources)
    try:
        first = export.official_sources("cache-singleton")
        second = export.official_sources("cache-singleton")
        assert first[0] is second[0] and first[1] is second[1]
        assert len(calls) == 1
        # 同一路径不同写法（末尾斜杠）也命中同一份缓存
        assert export.official_sources("cache-singleton")[0] is first[0]
        assert len(calls) == 1
    finally:
        export.reset_official_sources()


def _contract_battle(battle_id=9001):
    """一场只有 1 主精灵 + 1 契约精灵的最小战报（raw.or 形状，反编器直接吃）。"""
    def cts(iid, race, x, y, **flags):
        row = {"id": iid, "raceId": race, "x": x, "y": y,
               "ias": False, "ibs": False, "ics": False, "icr": False}
        row.update(flags)
        return row

    return {"battle_id": battle_id, "raw": {"or": {"team": [
        {"id": 0, "players": [{"name": "我", "hs": 307605, "fm": 17, "cts": [
            cts(11, 7532, 0, 0),
            cts(12, 6569, 1, 0, ics=True),
        ]}]},
        {"id": 1, "players": [{"name": "对手"}]},
    ]}}}


def test_reconstruct_attacker_code_defaults_to_offline_summon_config(tmp_path, monkeypatch):
    """Bug 2 回归：不传 dictionary/summoners，反编默认走离线资源（含契约精灵也能归属）。"""
    roster_path = _write(tmp_path / "roster.json", {"pets": [
        {"instance_id": 11, "race_id": 7532},
        {"instance_id": 12, "race_id": 6569},
    ]})
    monkeypatch.setattr(export, "official_sources",
                        lambda *args, **kwargs: (_fake_pet_dictionary(), {7532: {6567: 1.0}}))
    result = export.reconstruct_attacker_code(_contract_battle(), 0, roster_path=roster_path)
    assert result["ok"] is True and result["code"]
    assert "SummonConfig" not in (result.get("failure") or "")
    decoded = formation_code.decode(result["code"])
    by_slot = dict((entry["p"], entry) for entry in decoded["ps"])
    assert by_slot[0]["r"] == 7532
    assert by_slot[0]["a"] == {"p": 1, "r": 6567, "f": 6569}


def test_live_session_defaults_to_offline_summon_config(tmp_path, monkeypatch):
    """live 路径同样默认离线加载（Web 启动的 Options 不传 load_sources 也能反编）。"""
    out_dir = tmp_path / "bench"
    out_dir.mkdir()
    roster_path = _write(tmp_path / "roster.json", {"pets": [
        {"instance_id": 1001, "race_id": 7631},
        {"instance_id": 1002, "race_id": 7381},
    ]})
    monkeypatch.setattr(export, "official_sources",
                        lambda *args, **kwargs: (_fake_pet_dictionary(), {7355: {7605: 1.0}}))
    collector = _FakeCollector([[
        {"command": "16_24_E", "message": {"_cmd": "16_24_E", "br": _report(battle_id=8300)}},
    ]])
    export.run_live(_live_args(), export.Options(
        out_dir=str(out_dir), capture_dir=str(tmp_path / "none"), use_capture_fallback=False,
        roster_path=roster_path, own_profile=False),
        collector_factory=lambda session: collector, log=[])
    record = _record_by_key(out_dir, "bi_8300")
    assert record["attacker_formation_source"] == "battle_report_reconstructed"
    assert record["attacker_formation_code"]
    assert record["attacker_formation_verify"]["dictionary_available"] is True


def test_reconstruct_attacker_code_auto_loads_real_cache():
    """实机口径：不传任何官方资源，直接从 cache/ 离线读图鉴与 SummonConfig 反编含契约战报。"""
    cache_dir = os.path.join(ROOT, "cache")
    battle_path = os.path.join(BENCH_DIR, "battles", "bi_44640524400", "battle-inspection.json")
    roster = os.path.join(ROOT, "output", "roster.json")
    if not (os.path.isdir(cache_dir) and os.path.isfile(battle_path) and os.path.isfile(roster)):
        pytest.skip("没有真实战报 / 背包 / 官方资源缓存，跳过")
    inspection = json.load(open(battle_path, encoding="utf-8-sig"))
    result = export.reconstruct_attacker_code(inspection["battles"][0], 0, roster_path=roster)
    assert result["ok"] is True
    assert result["code"].startswith("AQ") and result["code"].endswith("LEGEND")
    assert "SummonConfig" not in (result.get("failure") or "")
