# -*- coding: utf-8 -*-
"""Phase 1（2026-12-07）exporter 改动的新增回归测试。

覆盖：
  - B5 假神使：icr 猎手不再被当成同格第二只神使（含 identity_flags 漏 icr 的回填口径）；
  - B4 形态/皮肤：战报 raceId 与本场一致时按战报写，背包编号不同也不算错编；
  - B6 独立自检：_independent_code_check 独立 decode/game_parse/build_slots，不复用反编器 expected；
  - C1 opponent.uid：从战报 players[].id 恢复，DefenderPool 走 UID 精确匹配；
  - B7 诊断限流：同类噪音聚合并保留关键告警；
  - D4 守方阵型代码：自动编译 + 独立自检 + 写进 record.json；
  - E5 跨进程锁：_file_lock 可重入、能跨线程/跨进程互斥；
  - A4 affix_source：攻方阵型加成标 unknown 而不是伪装成 0。

全部用 tmp_path / 纯函数，不在仓库 data/ 下写任何东西，也不依赖真实游戏进程。
"""
import json
import os
import sys
import threading
import time
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client.formation_code import encode as encode_code                # noqa: E402
from tools import air_pvp_export as export                                 # noqa: E402


# ---------------------------------------------------------------- 造数据
def _fighter(fid, race, x, y, name, hp=1000, max_hp=1200, vigour=100, ics=False,
             icr=False, ias=False, ibs=False, o_race=None):
    """战报 cts 的一条单位；oRaceId 默认与 raceId 相同（无形态切换）。"""
    return {"id": fid, "raceId": race, "name": name, "hp": hp, "maxHp": max_hp,
            "vigour": vigour, "x": x, "y": y, "shp": 0, "nskill": 100000 + race,
            "uskills": "200000", "ias": ias, "ibs": ibs, "ics": ics, "is": False,
            "attr": "23", "bfs": "", "lvl": 120, "faceId": race, "icr": icr,
            "suskill": 0, "oRaceId": race if o_race is None else o_race,
            "oFaceId": race}


def _battle(cts, battle_id=990123, hero=307517, fm=17):
    """只有一支我方队伍的最小战报（反编器只读 raw.or.team[0].players[0]）。"""
    player = {"id": 11, "name": "我", "nn": "我", "hs": hero, "sp": 9000, "fm": fm,
              "fl": 10, "items": [], "drs": [], "ea": {}, "pcbfs": "",
              "ppbf": {"cp": 0, "mp": 14, "pbid": 220485}, "cts": cts}
    return {"battle_id": battle_id,
            "raw": {"bi": battle_id, "win": 0, "nn": "我",
                    "or": {"team": [{"id": 0, "players": [player]}]}}}


def _roster(pets):
    return {"pets": [{"instance_id": iid, "race_id": race, "name": "p%s" % iid,
                      "power": 100} for iid, race in pets]}


def _dictionary(rows):
    """rows：[(raceId, groupRaceId, 名字)] → 图鉴（键是书写用 raceId）。"""
    out = {}
    for race, base, name in rows:
        out[str(race)] = {"raceId": race, "groupRaceId": base, "orgName": name}
    return out


DICT = _dictionary([
    (7545, 0, "[灵初]圣意解神·赤"),
    (7546, 0, "[灵初]圣意解神·亦"),
    (7547, 7545, "逆时空·解神神女"),
    (7548, 7546, "逆时空·解神神女"),
    (7087, 0, "狐艳天香·希望"),
    (7078, 0, "狐艳天香·希望·本体怪"),
    (6866, 0, "心动喵游·正理"),
    (6862, 0, "心动喵游·正理·本体怪"),
    (7616, 0, "[灵初]天鹰守域·阿瑞斯"),
    (7617, 7616, "纸笔漫境·阿瑞斯"),
])


# ================================================================ B5 假神使
def test_fighter_flags_backfills_icr_from_is_chaser():
    """battle_report 只在 is_chaser 里给 icr；_fighter_flags 必须回填（B5 根因）。"""
    fighter = {"identity_flags": {"ias": False, "ibs": False, "ics": False, "is": False},
               "is_chaser": True}
    assert export._fighter_flags(fighter)["icr"] is True
    assert export._fighter_flags({"identity_flags": {"icr": True}, "is_chaser": False})["icr"] is True
    assert export._fighter_flags({"identity_flags": {}, "raw": {"icr": True}})["icr"] is True


def test_same_slot_excludes_icr_chaser():
    """同格 icr 猎手不再进「第二只」候选（否则会被携带表判成神使）。"""
    grouped = export._same_slot_second_units({"fighters": [
        {"team_id": 0, "race_id": 7087, "slot": 4, "identity_flags": {},
         "position": {"x": 1, "y": 1}, "is_chaser": False},
        {"team_id": 0, "race_id": 6866, "slot": 4, "identity_flags": {},
         "position": {"x": 1, "y": 1}, "is_chaser": True},
    ]}, 0)
    assert grouped == {}
    grouped2 = export._same_slot_second_units({"fighters": [
        {"team_id": 0, "race_id": 7087, "slot": 4, "identity_flags": {},
         "position": {"x": 1, "y": 1}, "is_chaser": False},
        {"team_id": 0, "race_id": 7573, "slot": 4, "identity_flags": {},
         "position": {"x": 1, "y": 1}, "is_chaser": False},
    ]}, 0)
    assert 4 in grouped2 and len(grouped2[4]) == 2


def test_same_slot_excluded_flags_contains_icr():
    """B5 的常量契约：icr 必须在排除表里。"""
    assert "icr" in export.SAME_SLOT_EXCLUDED_FLAGS
    for name in ("ics", "ibs", "ias"):
        assert name in export.SAME_SLOT_EXCLUDED_FLAGS


# ================================================================ B4 形态/皮肤
def test_reported_form_race_same_base_takes_reported():
    """raceId 与 oRaceId 同本尊 → 取实际出战的 raceId（形态切换）。"""
    base_of = {7545: 7545, 7546: 7546, 7547: 7545, 7548: 7546}
    race, note = export.formation_code._reported_form_race(7547, 7546, base_of)
    assert race == 7546
    assert note and "分属不同本尊" in note
    race2, note2 = export.formation_code._reported_form_race(7547, 7545, base_of)
    assert race2 == 7547 and note2 and "形态切换" in note2


def test_reported_form_race_keeps_original_when_temp_form():
    """战报 raceId 是临时号（不同本尊）时退回 oRaceId。"""
    base_of = {7616: 7616, 7617: 7616, 713: 713}
    race, note = export.formation_code._reported_form_race(713, 7617, base_of)
    assert race == 7617 and note
    assert export.formation_code._reported_form_race(7617, 7617, base_of) == (7617, None)
    assert export.formation_code._reported_form_race(7617, None, base_of) == (7617, None)


def test_reconstruct_uses_report_race_when_roster_is_another_pet():
    """B4：背包是另一只同名皮肤（7548）时，阵型码必须写战报的 7547/本体 7545。"""
    cts = [_fighter(2180, 7547, 0, 0, "逆时空·解神神女")]
    battle = _battle(cts, hero=307434)
    roster = _roster([(2180, 7548)])
    result = export.formation_code.reconstruct_attacker_formation_code(
        battle, 0, roster, dictionary=DICT, summoners={})
    assert result["code"] is not None, result.get("failure")
    decoded = export.formation_code.decode(result["code"])
    entry = decoded["ps"][0]
    assert entry["r"] == 7545 and entry.get("f") == 7547
    joined = " ".join(result["warnings"])
    assert "不是同一只" in joined


def test_reconstruct_records_form_switched_slot_as_unverified():
    """背包那只与本场不是同一只 → 反向试装配记「未核验」，不判失败。"""
    cts = [_fighter(2180, 7547, 0, 0, "逆时空·解神神女")]
    battle = _battle(cts, hero=307434)
    roster = _roster([(2180, 7548)])
    result = export.formation_code.reconstruct_attacker_formation_code(
        battle, 0, roster, dictionary=DICT, summoners={})
    verify = result["verify"]
    assert verify["form_switched_slots"] == [0]
    assert result["ok"] is True


# ================================================================ B6 独立自检
def _summary_of(cts, team=0):
    fighters = []
    for item in cts:
        flags = {"ias": item["ias"], "ibs": item["ibs"], "ics": item["ics"],
                 "is": item["is"], "icr": item["icr"]}
        fighters.append({"fighter_id": item["id"], "race_id": item["raceId"],
                         "team_id": team, "name": item["name"],
                         "slot": item["y"] * 3 + item["x"],
                         "identity_flags": flags})
    return {"team_id": team, "hero_skill": 307434, "fighters": fighters}


def test_independent_code_check_flags_wrong_base():
    """独立自检必须真实检出「代码本体与战报本体不同」（历史错编的形状）。"""
    cts = [_fighter(2212, 713, 0, 0, "纸笔漫境·阿瑞斯")]
    summary = _summary_of(cts)
    pets = _roster([(2212, 7617)])["pets"]
    dictionary = _dictionary([(713, 713, "小天"), (7616, 0, "[灵初]天鹰守域·阿瑞斯"),
                              (7617, 7616, "纸笔漫境·阿瑞斯")])
    wrong = encode_code({"ps": [{"p": 0, "r": 7616, "f": 7617}],
                        "sc": {"h": {"i": 307434}}, "a": 0, "i": 17})
    check = export._independent_code_check(wrong, summary, dictionary, pets=pets)
    assert check["ok"] is False
    assert check["diff"] and check["diff"][0]["slot"] == 0
    assert check["diff"][0]["code"] == 7616 and check["diff"][0]["report"] == 713
    right = encode_code({"ps": [{"p": 0, "r": 713}],
                        "sc": {"h": {"i": 307434}}, "a": 0, "i": 17})
    assert export._independent_code_check(right, summary, dictionary, pets=pets)["ok"] is True


def test_independent_code_check_does_not_trust_reconstructor_expected():
    """B6 的核心：code_slots 来自独立装配，不是反编器自己的 slot_match。"""
    cts = [_fighter(1, 7087, 0, 0, "甲")]
    summary = _summary_of(cts)
    pets = _roster([(1, 7087)])["pets"]
    # 代码写的是 9001（背包里没有这只），装配回九宫格时那一格自然是空的 —— 差异仍要报出来
    dictionary = _dictionary([(7087, 0, "狐艳天香·希望"), (9001, 0, "别的精灵")])
    code = encode_code({"ps": [{"p": 0, "r": 9001}],
                        "sc": {"h": {"i": 307434}}, "a": 0, "i": 17})
    check = export._independent_code_check(code, summary, dictionary, pets=pets)
    assert check["ok"] is False
    assert check["diff"] and check["diff"][0]["slot"] == 0
    assert check["diff"][0]["report"] == 7087
    assert check["ok"] is False
    result = {"code": code, "ok": True, "hero_skill": 307434,
              "verify": {"decode_ok": True, "slot_match": [], "build_slots_ok": True},
              "_roster_pets": pets}
    detail = export._code_verify_of_reconstruction(result, summary, dictionary)
    assert detail["ok"] is False
    assert detail["independent"]["diff"]


def test_independent_code_check_handles_report_ics_slots():
    """战报里的契约/召唤精灵（ics）占自己的格，不能被判成「代码多出来的一格」。"""
    # 契约精灵在战报里用 ics 标记占 2 号格（x=2,y=0）；主精灵口径把它排除，独立自检用 _report_link_slots 补回来
    cts = [_fighter(1, 7087, 0, 0, "甲"),
           _fighter(2, 6866, 2, 0, "契约", ics=True)]
    summary = _summary_of(cts)
    pets = _roster([(1, 7087), (2, 6866)])["pets"]
    dictionary = _dictionary([(7087, 0, "狐艳天香·希望"), (6866, 0, "心动喵游·正理")])
    code = encode_code({"ps": [{"p": 0, "r": 7087},
                                {"p": 2, "r": 6866}],
                        "sc": {"h": {"i": 307434}}, "a": 0, "i": 17})
    check = export._independent_code_check(code, summary, dictionary, pets=pets)
    assert check["diff"] == [], check["diff"]
    assert check["ok"] is True


# ================================================================ C1 opponent.uid
def test_opponent_uid_comes_from_players_id():
    """C1：players[].id 是数字 UID，必须恢复进 opponent.uid。"""
    player = {"id": 313404410, "name": "对手甲", "nn": "对手甲", "hs": 307616,
              "fm": 17, "cts": []}
    battle = {"raw": {"or": {"team": [
        {"id": 0, "players": [{"id": 361215214, "name": "我", "cts": []}]},
        {"id": 1, "players": [player]},
    ]}}}
    opponent = export._opponent_of(battle, 0)
    assert opponent["uid"] == 313404410
    assert opponent["player_uids"] == [313404410]
    assert opponent["player_name"] == "对手甲"


def test_opponent_uid_requires_unique_candidate():
    """判不出我方队伍号（多支候选）时不猜 UID。"""
    def player(uid, name):
        return {"id": uid, "name": name, "cts": []}
    battle = {"raw": {"or": {"team": [
        {"id": 0, "players": [player(11, "甲")]},
        {"id": 1, "players": [player(22, "乙")]},
    ]}}}
    opponent = export._opponent_of(battle, None)
    assert opponent["uid"] is None
    assert opponent["player_uids"] == [11, 22]
    assert "ambiguous" in opponent


def test_defender_pool_matches_by_uid_even_with_same_name():
    """C1 的目标：同名不同 uid 的守阵靠 UID 精确匹配，不再判歧义。"""
    pool = export.DefenderPool()
    pool.add({"uid": 111, "name": "同名", "cf": {}, "records": {}})
    pool.add({"uid": 222, "name": "同名", "cf": {}, "records": {}})
    assert pool.match({"player_name": "同名"})[0] is None
    matched, how, note = pool.match({"player_name": "同名", "uid": 222})
    assert matched is not None and how == "uid" and note is None


# ================================================================ B7 诊断限流
def test_diagnostics_are_grouped_by_category():
    """同类噪音聚合成一行，且关键告警排在最前。"""
    battle = {"diagnostics": [
        "$/br/fr/0/rl/%d/prl/0：目标记录缺少 tci（客户端按 int.MAX_VALUE 处理）" % index
        for index in range(40)
    ]}
    code_verify = {"ok": False, "diff": [], "failure": "自检未通过"}
    items = export._record_warnings(battle, code_verify, None)
    assert items[0].startswith("阵型码核验不通过：")
    joined = "\n".join(items)
    assert "同类诊断另有" in joined
    assert len(items) < 10, items


def test_diagnostics_keep_key_categories_not_truncated():
    """关键类别（阵型码/守阵/编译/装配/背包）一条都不许被噪音挤出。"""
    battle = {"diagnostics": ["守阵配对：重要告警 A", "装配：重要告警 B"] + [
        "$/br/fr/0/rl/%d/prl/0：目标记录缺少 tci" % index for index in range(60)
    ]}
    items = export._record_warnings(battle, None, None)
    assert "守阵配对：重要告警 A" in items
    assert "装配：重要告警 B" in items


def test_diagnostics_category_strips_indices():
    """路径里的下标被剥掉，同类才能归到一起。"""
    left = export._diagnostic_category("$/br/fr/0/rl/3/prl/0：目标记录缺少 tci")
    right = export._diagnostic_category("$/br/fr/0/rl/99/prl/1：目标记录缺少 tci")
    assert left == right


# ================================================================ D4 守方阵型
def _defender_payload(ps, records, uid=222, name="对手", addpi=6, hs=307434):
    return {"uid": uid, "name": name,
            "cf": {"ps": ps, "id": 17, "addpi": addpi, "hs": hs, "pcs": 0, "tsd": ""},
            "records": {str(key): value for key, value in records.items()}}


def test_defender_formation_code_compiles_and_verifies():
    """D4：守阵 → 游戏能导入的阵型代码 + 独立自检全过。"""
    defender = _defender_payload("7545#0#0#0#0#0#0#0#0",
                                 {7545: {"id": 7545, "r": 7545, "n": "甲"}})
    result = export.defender_formation_code(defender, dictionary=DICT)
    assert result["code"], result["warnings"]
    assert result["ok"] is True, result["verify"]
    verify = result["verify"]
    assert verify["decode_ok"] is True and verify["game_parse_ok"] is True
    assert verify["diff"] == [] and verify["problems"] == []
    assert verify["code_slots"]["0"] == 7545
    decoded = export.formation_code.decode(result["code"])
    assert decoded["a"] == 6 and decoded["i"] == 17


def test_defender_formation_code_keeps_skin_numbers():
    """有图鉴时守阵代码按本体写 r、皮肤写 f（与官方导出一致）。"""
    defender = _defender_payload("7547#0#0#0#0#0#0#0#0",
                                 {7547: {"id": 7547, "r": 7547, "n": "解神神女"}})
    result = export.defender_formation_code(defender, dictionary=DICT)
    assert result["ok"] is True
    decoded = export.formation_code.decode(result["code"])
    # 守方代码按游戏自己的导出形态写：r 保留形态号、f 写皮肤（与记录 fr 相同时省略）
    assert decoded["ps"][0]["r"] == 7547


def test_defender_formation_code_without_position_degrades():
    """守阵没有 cf.ps 时返回 code=None 并如实写明原因（不崩、不编）。"""
    result = export.defender_formation_code({"uid": 1, "name": "x", "cf": {}, "records": {}},
                                            dictionary=DICT)
    assert result["code"] is None
    assert result["verify"]["problems"]


# ================================================================ A4 affix_source
def test_reconstruct_marks_affix_source_unknown():
    """A4：战报不携带 addpi，反编必须标 unknown（不伪装成「已验证的 0」）。"""
    cts = [_fighter(1, 7087, 0, 0, "甲")]
    battle = _battle(cts, hero=307434)
    result = export.formation_code.reconstruct_attacker_formation_code(
        battle, 0, _roster([(1, 7087)]), dictionary=DICT, summoners={})
    assert result["affix_source"] == "unknown"
    assert "a" in (result["source_fields"] or {})
    assert "unknown" in result["source_fields"]["a"]
    assert result["decoded"]["a"] == 0
    assert any("addpi" in item for item in result["missing_fields"])


# ================================================================ E5 跨进程锁
def test_file_lock_is_reentrant(tmp_path):
    """同一进程同一路径可重入（嵌套调用不会自己锁死）。"""
    path = os.path.join(str(tmp_path), "index.json")
    with export._file_lock(path):
        with export._file_lock(path):
            pass
    assert os.path.isfile(path + export.LOCK_SUFFIX)


def test_file_lock_blocks_other_threads(tmp_path):
    """锁被持有时另一个线程必须等待（跨进程互斥的同进程回归）。"""
    path = os.path.join(str(tmp_path), "index.json")
    order = []
    started = threading.Event()

    def hold():
        with export._file_lock(path):
            started.set()
            time.sleep(0.25)
            order.append("holder-done")

    holder = threading.Thread(target=hold)
    holder.start()
    started.wait(5)
    with export._file_lock(path):
        order.append("second")
    holder.join(5)
    assert order == ["holder-done", "second"]


def test_update_index_survives_concurrent_writers(tmp_path):
    """两个线程并发 upsert 不同记录，索引不能丢条目（E5 的进程内回归）。"""
    store = export.BenchmarkStore(str(tmp_path))
    store.ensure()
    errors = []

    def writer(index):
        try:
            record = {"record_key": "bi_%d" % index, "battle_id": index,
                      "scene": "arena", "winner": 0, "calibration_ready": False}
            store.update_index(record)
        except Exception as exc:                   # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert not errors
    entries = store.load_index().get("entries") or {}
    assert len(entries) == 8, sorted(entries)


# ================================================================ A5 预热回收
def _frame(command, message=None):
    return {"command": command, "message": message or {"_cmd": command}}


def test_restore_warmup_snapshots_keeps_latest_per_command():
    """A5：预热回收只认快照型命令，且同一命令只留最新一条。"""
    session = SimpleNamespace(seen=[])
    session.on_frame = session.seen.append
    frames = [_frame("16_24_F", {"_cmd": "16_24_F", "seq": 1}),
              _frame("16_24_F", {"_cmd": "16_24_F", "seq": 2}),
              _frame("16_6_2", {"_cmd": "16_6_2", "seq": 3}),
              _frame("16_6_25", {"_cmd": "16_6_25", "seq": 4})]
    applied = export._restore_warmup_snapshots(session, frames)
    assert applied == ["16_24_F", "16_6_2"]
    assert [item["message"]["seq"] for item in session.seen] == [2, 3]
    assert all(item["command"] != "16_6_25" for item in session.seen)


def test_restore_warmup_snapshots_never_replays_battles():
    """A5 红线：战报命令一条都不许从预热里重放。"""
    session = SimpleNamespace(seen=[])
    session.on_frame = session.seen.append
    frames = [_frame("16_6_12"), _frame("16_24_H"), _frame("16_6_29"), _frame("16_6_25")]
    assert export._restore_warmup_snapshots(session, frames) == []
    assert session.seen == []


def test_restore_warmup_snapshots_survives_bad_frames():
    """单条坏帧只跳过，不影响其它帧（采集主循环不能被它打断）。"""
    session = SimpleNamespace(seen=[])

    def on_frame(item):
        if item["message"].get("boom"):
            raise RuntimeError("boom")
        session.seen.append(item)
    session.on_frame = on_frame
    frames = [_frame("16_24_F", {"_cmd": "16_24_F", "boom": True}),
              _frame("16_6_2", {"_cmd": "16_6_2"})]
    applied = export._restore_warmup_snapshots(session, frames, log=lambda *_a: None)
    assert applied == ["16_6_2"]
    assert len(session.seen) == 1