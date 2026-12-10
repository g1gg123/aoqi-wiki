# -*- coding: utf-8 -*-
"""aoqi_maa.solver_bridge 单测：假 watcher / 假求解器 / 真落盘（tmp_path）。"""
import json
import os

import pytest

from aoqi_maa.solver_bridge import (
    DISCLAIMER, CounterCache, LiveSession, check_code_in_backpack,
    defender_fingerprint, load_snapshot_from_disk, persist_snapshot,
    race_ids_of_snapshot, roster_status, solve_counter, summarize_snapshot,
)


def make_snapshot(key='abc123', cmd='16_24_F', name='测试对手'):
    return {
        "key": key, "cmd": cmd, "mode": "arena", "uid": 42, "name": name, "power": 999,
        "item": {"uid": 42, "name": name, "cmd": cmd,
                 "formation": {"cf": {"ps": "101#0#0#102#0#0#0#0#202", "zdl": 999}},
                 "pets": [{"id": 101, "r": 7580, "n": "终湮神"},
                          {"id": 102, "r": 6939, "n": "精灵乙", "sepi": 202},
                          {"id": 202, "r": 7573, "n": "契约兽"}]},
        "message": {"_cmd": cmd},
        "formation": {"ps": [], "sc": {}}, "names": {"7580": "终湮神"},
        "warnings": ["示例告警甲"],
    }


GOOD_CODE = 'AQe2ExfQ==LEGEND'


def fake_report(**kw):
    return {'ok': True, 'scene': '传奇竞技场',
            'evaluation': {'solver_backend': 'fake', 'preset': 'fake', 'sim_calls': 7},
            'seconds': 0.01,
            'recommendations': [{'rank': 1, 'formation_code': GOOD_CODE,
                                 'win_rate': 0.87, 'wilson_lower': 0.7, 'wilson_upper': 0.95,
                                 'first_side_rate': 0.9, 'robustness': 0.8,
                                 'source': 'fake', 'rank_score': 1.0, 'avg_rounds': 10.0,
                                 'errors': 0, 'unsupported_avg': 0.0, 'lineup': None}],
            'warnings': ['求解告警示例']}


# ---------------------------------------------------------------- LiveSession
class FakeWatcher(object):
    def __init__(self, snaps=None):
        self._snaps = dict(snaps or {})
        self._public = [{"key": k} for k in self._snaps]
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True
        return {"phase": "watching", "running": True, "snapshots": self._public}

    def stop(self):
        self.stopped = True
        return {"phase": "stopped", "running": False, "snapshots": self._public}

    def state(self):
        return {"phase": "watching", "running": True, "pid": 1,
                "snapshots": self._public, "stats": {"frames": 3},
                "commands": {"16_24_F": 1}, "notes": [], "error": None}

    def snapshot(self, key):
        raw = self._snaps.get(key)
        import copy
        return copy.deepcopy(raw) if raw is not None else None


def test_live_session_start_status_and_get(tmp_path):
    snap = make_snapshot()
    session = LiveSession(watcher=FakeWatcher({'abc123': snap}), snapshots_dir=str(tmp_path))
    status = session.start()
    assert status['live_watcher_running'] is True
    assert status['snapshot_count'] == 1
    assert session.get_snapshot('abc123')['key'] == 'abc123'
    assert session.get_snapshot('missing') is None
    session.stop()


def test_live_session_wait_new_snapshot(tmp_path):
    snap = make_snapshot(key='newkey')
    session = LiveSession(watcher=FakeWatcher({'newkey': snap}), snapshots_dir=str(tmp_path),
                          sleep_fn=lambda _t: None)
    got = session.wait_new_snapshot(set(), timeout=0.0)
    assert got['key'] == 'newkey'
    assert session.wait_new_snapshot({'newkey'}, timeout=0.0) is None


def test_live_session_falls_back_to_disk(tmp_path):
    snap = make_snapshot(key='diskkey')
    persist_snapshot(snap, snapshots_dir=str(tmp_path))
    session = LiveSession(watcher=FakeWatcher({}), snapshots_dir=str(tmp_path))
    got = session.get_snapshot('diskkey')
    assert got['key'] == 'diskkey'
    assert load_snapshot_from_disk('diskkey', snapshots_dir=str(tmp_path))['key'] == 'diskkey'


def test_summarize_snapshot_extracts_fields():
    out = summarize_snapshot(make_snapshot())
    assert out['snapshot_key'] == 'abc123'
    assert out['cmd'] == '16_24_F'
    assert out['uid'] == 42
    assert out['name'] == '测试对手'
    assert out['power'] == 999
    assert out['defense_buff'] is None  # 竞技场没有防御之力，不编造
    pets = out['summary_pets']
    assert pets[0] == {'slot': 0, 'race_id': 7580, 'name': '终湮神', 'identity': '主精灵'}
    assert any(p['race_id'] == 6939 and p['identity'] == '主精灵' for p in pets)
    assert any(p['race_id'] == 7573 and p['identity'] == '契约精灵' for p in pets)
    assert '示例告警甲' in out['unmodeled_warnings']




# ---------------------------------------------------------------- 真实落盘形态回归（Step4）
def make_real_snapshot():
    # 脱敏最小化版：与 output/maa_agent/snapshots/125ad7fe0d78.json 同构
    # （item.formation 即 cf，ps 为实例号串；pets 含 sepi/cepi 指向）。
    return {
        "key": "125ad7fe0d78", "cmd": "16_24_F", "mode": "arena",
        "uid": 223199244, "name": "神之王灵S", "power": 345966,
        "item": {
            "uid": 223199244, "name": "神之王灵S", "cmd": "16_24_F",
            "formation": {"ps": "730#996#0#1016#817#0#555#604#0", "zdl": 345966},
            "pets": [
                {"id": 730, "r": 7721, "n": "道隐无名·极", "sepi": 604, "cepi": -1},
                {"id": 996, "r": 7712, "n": "怒海覆宙·兰德斯", "sepi": -1, "cepi": -1},
                {"id": 1016, "r": 7738, "n": "金乌曜世·黄金", "sepi": -1, "cepi": -1},
                {"id": 817, "r": 7584, "n": "月蚀神·路因加德", "sepi": -1, "cepi": 777},
                {"id": 777, "r": 7575, "n": "蚀月者·路因加德", "sepi": -1, "cepi": -1},
                {"id": 555, "r": 7442, "n": "浪滩小憩·龙神", "sepi": -1, "cepi": -1},
                {"id": 604, "r": 7397, "n": "辉金龙皇·阿瑞斯", "sepi": -1, "cepi": -1},
            ],
        },
        "formation": {"ps": [], "sc": {}},
        "message": {"_cmd": "16_24_F"},
        "names": {}, "warnings": [],
    }


def test_summarize_real_livewatcher_shape_not_empty():
    out = summarize_snapshot(make_real_snapshot())
    pets = out["summary_pets"]
    assert pets, "真实落盘形态不应再摘要为空（Step4 回归锁）"
    assert out["snapshot_key"] == "125ad7fe0d78"
    assert out["power"] == 345966
    assert out["name"] == "神之王灵S"
    by_race = {p["race_id"]: p for p in pets}
    assert by_race[7721]["slot"] == 0 and by_race[7721]["identity"] == "主精灵"
    assert by_race[7584]["slot"] == 4 and by_race[7584]["identity"] == "主精灵"
    assert by_race[7575]["identity"] == "同格附属" and by_race[7575]["owner_slot"] == 4
    assert by_race[7397]["identity"] == "契约精灵" and by_race[7397]["slot"] == 7
    assert len(pets) == 7  # 6 站位 + 1 同格附属
    assert race_ids_of_snapshot(make_real_snapshot()) == [7721, 7712, 7738, 7584, 7442, 7397]


SLOT4_CODE = ("AQe3YwcHNbe3Axcjc1ODBhcjJhe3Axcjc1NzN9fXtwNHI3Mzk2fXtwNXI3MzU1"
              "fXtwN3I3MjEzYXIxYXtwMnI3NjA1fX17cDhyNzMxOX1dc2N7aHtpMzA3NjA1"
              "fXB7aTgwNzMxOX10c3tzW3tzW3twMmkwfV1pNTA3Mzk2fV19fWE2aTE3fQ==LEGEND")


def _write_roster(tmp_path, pets):
    path = tmp_path / "roster.json"
    path.write_text(json.dumps({"pets": pets}, ensure_ascii=False), encoding="utf-8")
    return str(path)


def test_check_code_in_backpack_slot4_vs_real_roster_shape(tmp_path):
    # 与真实 output/roster.json 同构：本体号 + 皮肤号共存，
    # 7580 本体只有皮肤实例(7588)但在背包 → 应判背包（兼容皮肤）。
    path = _write_roster(tmp_path, [
        {"race_id": 7588, "base_race_id": 7580, "name": "星光入怀·路因加德", "source": "背包"},
        {"race_id": 7574, "base_race_id": 7573, "name": "逆时空·终湮灵", "source": "背包"},
        {"race_id": 7396, "base_race_id": 7396, "name": "至元御寰·极", "source": "背包"},
        {"race_id": 7355, "base_race_id": 7355, "name": "秩序", "source": "仓库"},
        {"race_id": 7214, "base_race_id": 7213, "name": "龙尊", "source": "背包"},
        {"race_id": 7631, "base_race_id": 7605, "name": "薇斯佩拉", "source": "背包"},
    ])
    out = check_code_in_backpack(SLOT4_CODE, roster_path=path)
    assert out["formation_code_valid"] is True
    by_base = {p["base_race_id"]: p["status"] for p in out["pets"]}
    assert by_base[7580] == "背包"   # 皮肤兼容：代码本体号查到背包皮肤实例
    assert by_base[7573] == "背包"
    assert by_base[7396] == "背包"
    assert by_base[7213] == "背包"   # 代码 7213 → 本体 7213 的背包实例 race_id=7214
    assert by_base[7355] == "仓库"
    assert by_base[7319] == "未拥有"
    assert out["summary"] == {"背包": 5, "仓库": 1, "未拥有": 1}
    assert 7355 in out["missing_in_backpack"] and 7319 in out["missing_in_backpack"]
    assert out["ok"] is False  # 不全在背包 → ok=False（导入会被游戏拒）


def test_check_code_in_backpack_skin_race_id_in_code(tmp_path):
    # 代码里直接写皮肤 race_id 时，也要经 base_race_id 回本体判背包。
    from aoqi_client.formation_code import encode
    code = encode({"ps": [{"p": 1, "r": 7588}], "sc": {}})
    path = _write_roster(tmp_path, [
        {"race_id": 7588, "base_race_id": 7580, "name": "皮肤实例", "source": "背包"},
    ])
    out = check_code_in_backpack(code, roster_path=path)
    assert out["pets"][0]["status"] == "背包"
    assert out["pets"][0]["base_race_id"] == 7580
    assert out["ok"] is True


def test_check_code_in_backpack_errors(tmp_path):
    bad = check_code_in_backpack("NOT_A_CODE", roster_path=str(tmp_path / "r.json"))
    assert bad["ok"] is False and bad["formation_code_valid"] is False
    assert bad["error"]
    missing = check_code_in_backpack(SLOT4_CODE, roster_path=str(tmp_path / "nope.json"))
    assert missing["ok"] is False and "roster" in (missing["error"] or "")


def test_summarize_empty_snapshot_does_not_crash():
    out = summarize_snapshot({})
    assert out['summary_pets'] == []
    assert out['unmodeled_warnings']  # 有降级提示


# ---------------------------------------------------------------- 真实 16_6_11（2026-12-10 实抓样本，脱敏最小化）
def make_real_16611_snapshot():
    # 与 output/maa_agent/poc/paiwei_match_messages.json 的真实 16_6_11 同构：
    # 顶层 cl 是 60 字节字符串（陷阱！绝不当精灵表），对手在 p={uid,n,sp,isd,cf,cl,fts}。
    pets = [
        {"id": 2311, "r": 7698, "n": "[灵初]果宝特攻·魔霸天王", "sepi": -1, "cepi": -1},
        {"id": 2290, "r": 7600, "n": "[炫彩]霞月金弦·路因加德", "sepi": -1, "cepi": 2287},
        {"id": 2291, "r": 7606, "n": "月下玫瑰·薇斯佩拉", "sepi": -1, "cepi": -1},
        {"id": 2300, "r": 7662, "n": "绒线絮语·弥娅", "sepi": -1, "cepi": -1},
        {"id": 2172, "r": 7721, "n": "道隐无名·极", "sepi": 1807, "cepi": -1},
        {"id": 1807, "r": 6877, "n": "厨魂激燃·诺亚", "sepi": -1, "cepi": -1},
        {"id": 1890, "r": 7338, "n": "静海聆潮·雷", "sepi": -1, "cepi": -1},
        {"id": 2287, "r": 7604, "n": "月华皎皎·路因加德", "sepi": -1, "cepi": -1},
    ]
    msg = {"_cmd": "16_6_11", "ai": False, "bi": 24,
           "cl": "0@6;7;5479;5612;5621;5622&3211;3212;3213;3214;3215;3216;5393",
           "isk": True, "lmt": 1796910421995.0, "r": 1, "rn": "秋芷ovo",
           "rs": 31, "ruid": 71889878, "score": 3160,
           "p": {"uid": 71889878, "n": "秋芷ovo", "sp": 9152, "isd": True,
                 "cf": {"ps": "2311#2290#2291#0#2300#2172#1807#0#1890", "zdl": 405664},
                 "cl": pets, "fts": [{"p": 7, "ti": 2}]}}
    return {"cmd": "16_6_11", "mode": "paiwei", "message": msg}


def test_summarize_real_16611_eight_pets_and_no_old_warning():
    from aoqi_maa.solver_bridge import _opponent_of
    snap = make_real_16611_snapshot()
    assert isinstance(snap["message"]["cl"], str) and len(snap["message"]["cl"]) == 60  # 陷阱前提
    out = summarize_snapshot(snap)
    assert out["name"] == "秋芷ovo" and out["uid"] == 71889878
    assert out["power"] == 405664 and out["defense_buff"] == 24 and out["score"] == 3160
    assert len(out["summary_pets"]) == 8  # 7 站位（含契约兽占格）+ 1 同格附属
    assert [p["race_id"] for p in out["summary_pets"]] == [7698, 7600, 7604, 7606, 7662, 7721, 6877, 7338]
    assert any(p["race_id"] == 6877 and p["identity"] == "契约精灵" for p in out["summary_pets"])
    assert any(p["race_id"] == 7604 and p["identity"] == "同格附属" for p in out["summary_pets"])
    assert "站位精灵记录缺失" not in out["unmodeled_warnings"]
    assert not any("16_6_11" in w and "核验" in w for w in out["unmodeled_warnings"])
    assert race_ids_of_snapshot(snap) == [7698, 7600, 7606, 7662, 7721, 6877, 7338]
    opp = _opponent_of(snap)
    assert opp["uid"] == 71889878 and opp["name"] == "秋芷ovo" and opp["defense_buff"] == 24
    assert len(opp["records"]) == 8 and opp["cf"]["ps"].startswith("2311#2290#")


def test_real_16611_bare_message_and_top_level_fallbacks():
    from aoqi_maa.solver_bridge import _opponent_of
    msg = make_real_16611_snapshot()["message"]
    out = summarize_snapshot(msg)  # 原始消息本身直接喂入
    assert (out["name"], out["uid"], out["power"], out["defense_buff"]) == ("秋芷ovo", 71889878, 405664, 24)
    assert len(out["summary_pets"]) == 8
    opp = _opponent_of(msg)
    assert opp["defense_buff"] == 24 and len(opp["records"]) == 8
    # p 缺 uid/n 时用顶层 ruid/rn 兜底。
    import copy
    msg2 = copy.deepcopy(msg)
    msg2["p"]["uid"], msg2["p"]["n"] = None, ""
    out2 = summarize_snapshot({"message": msg2})
    assert out2["uid"] == 71889878 and out2["name"] == "秋芷ovo"


# ---------------------------------------------------------------- CounterCache
def test_counter_cache_atomic_roundtrip(tmp_path):
    cache = CounterCache(str(tmp_path / 'counter_cache.json'))
    assert cache.get('fp1') is None
    cache.put('fp1', {'snapshot_key': 'abc123', 'candidates': [{'formation_code': GOOD_CODE}]})
    assert os.path.exists(cache.path)
    with open(cache.path, encoding='utf-8') as fh:
        data = json.load(fh)
    assert data['entries']['fp1']['snapshot_key'] == 'abc123'
    fresh = CounterCache(str(tmp_path / 'counter_cache.json'))
    assert fresh.get('fp1')['candidates'][0]['formation_code'] == GOOD_CODE
    # 不留半成品临时文件。
    leftovers = [n for n in os.listdir(str(tmp_path)) if n.endswith('.tmp')]
    assert leftovers == []


def test_counter_cache_corrupt_file_treated_as_empty(tmp_path):
    path = tmp_path / 'counter_cache.json'
    path.write_text('not json', encoding='utf-8')
    cache = CounterCache(str(path))
    assert cache.get('anything') is None


def test_fingerprint_prefers_snapshot_key():
    assert defender_fingerprint(make_snapshot(key='k9')) == 'k9'
    fp = defender_fingerprint({'uid': 1, 'cf': {'ps': '1#0'}, 'records': {}})
    assert fp.startswith('fp-')


# ---------------------------------------------------------------- solve_counter
def test_solve_counter_ok_and_disclaimer(tmp_path):
    cache = CounterCache(str(tmp_path / 'counter_cache.json'))
    def solver(opponent, scene_name=None, mode=None, budget=None, top_k=3):
        assert scene_name == '传奇竞技场'  # arena + legend 默认口径
        assert mode == 'arena_legend'
        assert budget == 'fast'
        return fake_report()
    out = solve_counter(make_snapshot(), budget='fast', counter_cache=cache, solver_fn=solver)
    assert out['ok'] is True
    assert out['candidates'][0]['formation_code'] == GOOD_CODE
    assert out['candidates'][0]['win_rate'] == 0.87
    assert out['candidates'][0]['wilson_ci_95'] == [0.7, 0.95]
    assert out['candidates'][0]['first_rate'] == 0.9
    assert out['disclaimer'] == DISCLAIMER
    assert '不承诺真实胜率' in out['disclaimer']
    assert '求解告警示例' in out['risk_flags']
    assert '示例告警甲' in out['risk_flags']
    assert cache.get('abc123') is not None  # 已写克制缓存


def test_solve_counter_instant_cache_hit_skips_solver(tmp_path):
    cache = CounterCache(str(tmp_path / 'counter_cache.json'))
    first = solve_counter(make_snapshot(), budget='instant', counter_cache=cache,
                          solver_fn=lambda *a, **k: fake_report())
    assert first['ok'] is True and first['cache_hit'] is False

    def boom(*a, **k):
        raise AssertionError('命中缓存时不该再调求解器')
    second = solve_counter(make_snapshot(), budget='instant', counter_cache=cache, solver_fn=boom)
    assert second['ok'] is True
    assert second['cache_hit'] is True
    assert second['candidates'][0]['formation_code'] == GOOD_CODE


def test_solve_counter_no_candidates_is_structured_error(tmp_path):
    cache = CounterCache(str(tmp_path / 'counter_cache.json'))
    out = solve_counter(make_snapshot(), budget='fast', counter_cache=cache,
                        solver_fn=lambda *a, **k: {'ok': False, 'recommendations': []})
    assert out['ok'] is False
    assert out['error_code'] == 'no_legal_candidates'
    assert out['candidates'] == []
    assert out['disclaimer'] == DISCLAIMER


def test_solve_counter_solver_exception_is_structured_error(tmp_path):
    cache = CounterCache(str(tmp_path / 'counter_cache.json'))
    def bad(*a, **k):
        raise RuntimeError('求解器炸了')
    out = solve_counter(make_snapshot(), budget='fast', counter_cache=cache, solver_fn=bad)
    assert out['ok'] is False
    assert out['error_code'] == 'solver_failed'
    assert '求解器炸了' in out['error']


def test_solve_counter_empty_snapshot_error(tmp_path):
    cache = CounterCache(str(tmp_path / 'counter_cache.json'))
    out = solve_counter({}, budget='fast', counter_cache=cache, solver_fn=lambda *a, **k: fake_report())
    assert out['ok'] is False
    assert out['error_code'] == 'snapshot_not_found'


def test_solve_counter_bad_budget_error(tmp_path):
    cache = CounterCache(str(tmp_path / 'counter_cache.json'))
    out = solve_counter(make_snapshot(), budget='ludicrous', counter_cache=cache,
                        solver_fn=lambda *a, **k: fake_report())
    assert out['ok'] is False
    assert out['error_code'] == 'solver_failed'


def test_roster_status_readonly_missing(tmp_path):
    info = roster_status(str(tmp_path / 'nope.json'))
    assert info['exists'] is False
    assert info['pet_count'] is None


def test_roster_status_readonly_existing(tmp_path):
    path = tmp_path / 'roster.json'
    path.write_text(json.dumps({'pets': [{'id': 1}, {'id': 2}]}), encoding='utf-8')
    info = roster_status(str(path))
    assert info['exists'] is True
    assert info['pet_count'] == 2


def test_json_safe_opponent_converts_records_dict_to_cl_list():
    from aoqi_maa.solver_bridge import _json_safe_opponent

    opp = {
        'uid': 42,
        'name': '对手甲',
        'cf': {'ps': '101#102'},
        'records': {101: {'id': 101, 'r': 7532}, 102: {'id': 102, 'r': 6874}},
        'defense_buff': 25,
    }
    payload = _json_safe_opponent(opp)
    assert 'records' not in payload
    assert payload['defense_buff'] == 25
    assert isinstance(payload['cl'], list) and len(payload['cl']) == 2
    assert {item['id'] for item in payload['cl']} == {101, 102}


def test_resolve_solver_python_prefers_env_override(tmp_path, monkeypatch):
    from aoqi_maa import solver_bridge

    fake_py = tmp_path / 'fake_python.exe'
    fake_py.write_text('', encoding='utf-8')
    monkeypatch.setenv('AOQI_SOLVER_PYTHON', str(fake_py))
    assert solver_bridge._resolve_solver_python() == str(fake_py)


def test_opponent_of_preserves_records_dict_pets():
    from aoqi_maa.solver_bridge import _opponent_of

    opp_in = {
        'uid': 42,
        'name': '对手乙',
        'cf': {'ps': '101#102'},
        'records': {101: {'id': 101, 'r': 7532}, 102: {'id': 102, 'r': 6874}},
        'defense_buff': 25,
    }
    opp_out = _opponent_of(opp_in)
    assert opp_out['cf'].get('ps') == '101#102'
    assert set(opp_out['records'].keys()) == {101, 102}
    assert opp_out.get('defense_buff') == 25
