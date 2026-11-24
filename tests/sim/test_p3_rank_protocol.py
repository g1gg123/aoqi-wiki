# -*- coding: utf-8 -*-
"""Phase 3：排位赛「本场匹配对手」实时协议（16_6_11 包装型）与极限战斗力 xzdl 的解析契约。

全部合成数据：**不读真实进程、不加载官方资源、不起采集线程**。
证据口径（docs/research/2026-11-09-实时对手-消息口径.md §2.1，2026-11-21 抓包复核）：

- 16_24_F / 16_6_2 在 capture/ 里有真实下行样本 → 解析口径「已实证」；
- 16_6_11 / 16_6_5 / 16_6_6 / 16_6_7 在 9 份 pcapng 里出现 0 次 → 「待实机抓包复验」，
  本文件的 16_6_11 样本是**合成的结构推断样本**，不是抓包证据。
"""
import copy

import pytest

from aoqi_sim import live
from aoqi_sim.opponents import opponent_from_message, opponents_from_messages

PS = "1504#1801#1813#0#0#0#0#0#0"
ARENA_PUBLIC_KEYS = {"key", "cmd", "mode", "uid", "name", "found_at", "power",
                     "formation", "names", "code", "base_applied"}


def records():
    """cl[]：皮肤 + 本体 + 契约精灵（字段名与真实抓包同源），前两条带 xzdl。"""
    return [{"id": 1504, "r": 7433, "n": "皮肤雷", "xzdl": 30400, "sepi": -1, "cepi": -1},
            {"id": 1801, "r": 7600, "n": "问道无极", "sepi": 1813, "cepi": -1},
            {"id": 1813, "r": 7578, "n": "契约精灵", "xzdl": "30500.0",
             "sepi": -1, "cepi": -1}]


def formation(**more):
    out = {"ps": PS, "hs": 307605, "pcs": 807566, "addpi": 6, "zdl": 409707,
           "id": 17, "tsd": ""}
    out.update(more)
    return out


def player(uid=77, name="对手甲", **more):
    out = {"uid": uid, "n": name, "cf": formation(), "cl": records()}
    out.update(more)
    return out


def match_message(rival=None, **more):
    """16_6_11 的**结构推断**形状：p 不是玩家，对手在 p.rival（不是抓包证据）。"""
    out = {"_cmd": "16_6_11", "r": 1, "p": {"rival": player() if rival is None else rival}}
    out.update(more)
    return out


# ---------------------------------------------------------------- 1. 16_6_2 向后兼容

def test_16_6_2_top_level_bi_backward_compatible():
    """消息顶层 bi → defense_buff；单条入口与旧版本一致。

    注意 16_6_2 不在 opponents_from_messages() 的 OPPONENT_COMMANDS（旧契约：批量入口只认
    16_24_F / 16_6_11；排位守阵走单条入口，批量入口按 uid 去重也不该把「看别人守阵」混进来）。
    """
    message = {"_cmd": "16_6_2", "r": 1, "bi": 25, "p": player(uid=24088786)}
    assert opponent_from_message(message)["defense_buff"] == 25
    # 字符串/浮点归一成整数；0、null、非整数 → None（键仍在，表示「没有防御之力」）
    for raw, expected in (("22", 22), (24.0, 24), (0, None), (None, None), ("坏", None),
                          (True, None)):
        message = {"_cmd": "16_6_2", "r": 1, "bi": raw, "p": player(uid=1)}
        assert opponent_from_message(message)["defense_buff"] is expected, raw


def test_16_6_2_and_arena_without_bi_do_not_gain_defense_buff():
    """没有 bi 键时不新增 defense_buff——普通竞技场消息的形状与旧版本完全一致。"""
    paiwei = {"_cmd": "16_6_2", "r": 1, "p": player(uid=5)}
    arena = {"_cmd": "16_24_F", "r": 0, "p": player(uid=7)}
    assert "defense_buff" not in opponent_from_message(paiwei)
    assert "defense_buff" not in opponents_from_messages([arena])[7]
    assert "defense_buff" not in opponent_from_message(arena)
    # payload 已经是玩家对象（实时快照/前端）时同样不新增
    assert "defense_buff" not in opponent_from_message(player(uid=9))


# ---------------------------------------------------------------- 2. 包装型对手消息

def test_match_rival_is_collected_by_uid():
    got = opponents_from_messages([match_message()])
    assert list(got) == [77]
    opponent = got[77]
    assert opponent["cf"] == formation()
    assert opponent["records"][1504]["r"] == 7433          # records 仍是原始记录
    # 批量入口的返回形状是既有契约（与 `arena.opponent_of()` 逐键相同，
    # `tests/sim/test_arena_data.py` 有精确断言）：包装型消息只解出对手本身，不挂元信息
    assert set(opponent) == {"uid", "name", "cf", "records"}


def test_match_rival_is_converted_by_opponent_from_message():
    opponent = opponent_from_message(match_message())
    assert opponent["uid"] == 77 and opponent["name"] == "对手甲"
    assert opponent["cf"]["ps"] == PS
    assert opponent["records"][1801]["n"] == "问道无极"
    assert opponent["message_kind"] == "paiwei_match_rival"
    assert opponent["protocol_verified"] is False
    assert "待实机抓包复验" in opponent["protocol_note"]


def test_match_rival_fallbacks_and_priority():
    # 第 2 优先：p.r 是玩家对象（16_6_2 顶层 r 是响应码，不在 p 里，不会被误用）
    message = {"_cmd": "16_6_11", "r": 1, "p": {"r": player(uid=8)}}
    assert list(opponents_from_messages([message])) == [8]
    assert opponents_from_messages([message])[8]["records"][1504]["r"] == 7433
    # 第 3 优先：p 下任意含 cf+cl 的子 dict
    message = {"_cmd": "16_6_11", "r": 1, "p": {"someone": player(uid=9)}}
    assert list(opponents_from_messages([message])) == [9]
    # 优先级：rival > r > 子 dict
    message = {"_cmd": "16_6_11", "p": {"rival": player(uid=10), "r": player(uid=11),
                                        "someone": player(uid=12)}}
    assert list(opponents_from_messages([message])) == [10]
    # rival 是 list：取第一个有可用 uid 的
    message = {"_cmd": "16_6_11", "p": {"rival": [{"n": "无 uid"}, player(uid=13)]}}
    assert list(opponents_from_messages([message])) == [13]


def test_match_command_legacy_player_shape_still_works():
    """16_6_11 的旧写法（p 就是玩家）必须保持可用：旧仓库与 tests/sim/test_opponents.py 都在用。"""
    message = {"_cmd": "16_6_11", "r": 1, "p": player(uid=7)}
    got = opponents_from_messages([message])
    assert got[7]["records"][1504]["r"] == 7433
    assert set(got[7]) == {"uid", "name", "cf", "records"}      # 批量入口恒为旧形状
    assert opponent_from_message(message)["uid"] == 7
    # 命令本身没有样本 → 即使形状走的是旧 p 路径，也不能声称已实证
    assert opponent_from_message(message)["protocol_verified"] is False


# ---------------------------------------------------------------- 3. live 公开入口出快照

def test_live_opponent_payloads_finds_match_rival_and_builds_snapshot():
    message = copy.deepcopy(match_message())
    payloads = live.opponent_payloads(message)
    assert len(payloads) == 1 and payloads[0]["uid"] == 77
    raw = live.build_snapshot(payloads[0], message, "16_6_11", found_at=12.5)
    assert raw["uid"] == 77 and raw["name"] == "对手甲"
    assert raw["cmd"] == "16_6_11" and raw["mode"] == "paiwei"
    assert raw["found_at"] == 12.5 and raw["power"] == 409707
    assert [entry["r"] for entry in raw["formation"]["ps"]] == [7433, 7600, 7578]
    assert raw["message_kind"] == "paiwei_match_rival"
    assert raw["protocol_verified"] is False
    assert "待实机抓包复验" in raw["protocol_note"]
    public = live.public_snapshot(raw)
    assert public["cmd"] == "16_6_11" and public["uid"] == 77
    assert public["protocol_verified"] is False
    assert "待实机抓包复验" in public["protocol_note"]
    assert public["message_kind"] == "paiwei_match_rival"
    assert "pets" not in public and "message" not in public and "item" not in public


def test_live_ingest_match_rival_without_starting_thread():
    """用 LiveWatcher.ingest（不调 start）验证采集链路会收包装型对手。"""
    watcher = live.LiveWatcher()
    keys = watcher.ingest(match_message(), found_at=3.0)
    assert len(keys) == 1
    state = watcher.state()
    assert state["snapshots"][0]["uid"] == 77
    assert state["snapshots"][0]["protocol_verified"] is False
    assert state["commands"] == {"16_6_11": 1}
    assert watcher._thread is None


# ---------------------------------------------------------------- 4. 实证标记诚实性

def test_verified_commands_claim_verified():
    # 16_24_F：单条与批量入口都是「已实证」
    arena = {"_cmd": "16_24_F", "r": 0, "p": player(uid=5)}
    assert opponent_from_message(arena)["protocol_verified"] is True
    assert "待实机抓包复验" not in opponent_from_message(arena)["protocol_note"]
    # 批量入口只回旧形状：实证元信息不挂在它上面（由单条入口与 live 快照提供）
    assert set(opponents_from_messages([arena])[5]) == {"uid", "name", "cf", "records"}
    # 16_6_2：只有单条入口（批量入口的 OPPONENT_COMMANDS 不含它，旧契约）
    paiwei = {"_cmd": "16_6_2", "r": 0, "p": player(uid=5)}
    assert opponent_from_message(paiwei)["protocol_verified"] is True
    assert "待实机抓包复验" not in opponent_from_message(paiwei)["protocol_note"]


@pytest.mark.parametrize("cmd", ["16_6_5", "16_6_6", "16_6_7", "16_24_E"])
def test_zero_sample_commands_never_claim_verified(cmd):
    message = {"_cmd": cmd, "r": 1, "p": player(uid=3)}
    opponent = opponent_from_message(message)
    assert opponent["protocol_verified"] is False
    assert "待实机抓包复验" in opponent["protocol_note"]


def test_match_command_marks_unverified_with_note():
    opponent = opponent_from_message(match_message())
    assert opponent["protocol_verified"] is False
    assert "16_6_11" in opponent["protocol_note"]
    assert "待实机抓包复验" in opponent["protocol_note"]


def test_live_protocol_meta_matches_packet_evidence():
    meta = live.protocol_meta("16_6_2")
    assert meta["message_kind"] == "paiwei_defend"
    assert meta["protocol_verified"] is True
    assert "已实证" in meta["protocol_note"] and "16_6_2 100" in meta["protocol_note"]
    assert live.protocol_meta("16_24_F")["protocol_verified"] is True
    assert live.protocol_meta("16_6_11")["protocol_verified"] is False
    assert "待实机抓包复验" in live.protocol_meta("16_6_11")["protocol_note"]
    assert live.protocol_meta("16_6_5")["protocol_verified"] is False
    assert live.protocol_meta("未知命令")["protocol_verified"] is False
    assert live.protocol_meta(None)["message_kind"] == "unknown_command"


def test_live_public_snapshot_keeps_verified_json_contract():
    """已实证命令保持旧 JSON 键集合（tests/sim/test_live.py:1181 锁定的契约）；未实证才追加。"""
    verified = live.public_snapshot({"cmd": "16_6_2", "uid": 1, "power": 10})
    assert set(verified) == ARENA_PUBLIC_KEYS
    assert "protocol_verified" not in verified
    unverified = live.public_snapshot({"cmd": "16_6_11", "uid": 1, "power": 10,
                                       "power_max": 999, "pet_power_max": {7433: 30400}})
    assert set(unverified) == ARENA_PUBLIC_KEYS | {"power_max", "pet_power_max",
                                                   "message_kind", "protocol_verified",
                                                   "protocol_note"}
    assert unverified["protocol_verified"] is False
    assert unverified["power_max"] == 999
    assert unverified["pet_power_max"] == {7433: 30400}
    assert "待实机抓包复验" in unverified["protocol_note"]


# ---------------------------------------------------------------- 5. xzdl 极限战斗力

def test_xzdl_extracted_at_formation_and_pet_level():
    message = {"_cmd": "16_6_2", "r": 1, "p": {
        "uid": 1, "n": "甲", "cf": formation(xzdl=999999),
        "cl": [{"id": 1, "r": 7001, "xzdl": 30400},
               {"id": 2, "r": 7002, "xzdl": "30500.0"},
               {"id": 3, "r": 7003, "xzdl": 0},
               {"id": 4, "r": 7004}]}}
    opponent = opponent_from_message(message)
    assert opponent["power_max"] == 999999
    assert opponent["power_max_by_race"] == {7001: 30400, 7002: 30500, 7003: 0}
    # records 的键与值形状都不变：值仍是 cl[] 里的原始记录
    assert opponent["records"][1] == {"id": 1, "r": 7001, "xzdl": 30400}
    item = live.item_from_message(message["p"], message=message, cmd="16_6_2")
    assert item["power_max"] == 999999
    assert item["power_max_by_race"] == {7001: 30400, 7002: 30500, 7003: 0}


def test_xzdl_numeric_strings_and_floats_are_normalized():
    message = {"_cmd": "16_24_F", "p": {"uid": 1, "cf": {"ps": PS, "xzdl": "999999.0"},
                                        "cl": [{"id": 1, "r": 7001, "xzdl": "30400"},
                                               {"id": 2, "r": 7002, "xzdl": 30500.0}]}}
    opponent = opponent_from_message(message)
    assert opponent["power_max"] == 999999
    assert opponent["power_max_by_race"] == {7001: 30400, 7002: 30500}
    item = live.item_from_message(message["p"], message=message, cmd="16_24_F")
    assert item["power_max"] == 999999
    assert item["power_max_by_race"] == {7001: 30400, 7002: 30500}


def test_xzdl_missing_and_malformed_fall_back_safely():
    message = {"_cmd": "16_6_2", "p": {
        "uid": 1, "cf": {"ps": PS, "xzdl": "坏值"},
        "cl": [{"id": 1, "r": 7001, "xzdl": "坏值"},
               {"id": 2, "r": 7002, "xzdl": None},
               {"id": 3, "r": 7003, "xzdl": True},
               {"id": 4, "r": 7004, "xzdl": ""},
               {"id": 5, "r": 7005, "xzdl": float("nan")},
               {"id": 6, "xzdl": 30400}]}}                 # 缺 r：不能编造 raceId
    opponent = opponent_from_message(message)
    assert opponent["power_max"] is None
    assert opponent["power_max_by_race"] == {}
    item = live.item_from_message(message["p"], message=message, cmd="16_6_2")
    assert item["power_max"] is None
    assert item["power_max_by_race"] == {}


def test_xzdl_absent_does_not_change_legacy_fields():
    """没有 xzdl 时既有字段与旧版本逐个相等；新增字段回退 None / {}。"""
    plain_records = [{"id": 1504, "r": 7433, "n": "皮肤雷"},
                     {"id": 1801, "r": 7600, "n": "问道无极"},
                     {"id": 1813, "r": 7578, "n": "契约精灵"}]
    payload = player(cl=plain_records)
    item = live.item_from_message(payload)
    assert item["uid"] == 77 and item["name"] == "对手甲"
    assert item["formation"] == formation()
    assert item["pets"] == plain_records
    assert item["speed"] is None and item["cmd"] is None
    assert item["power_max"] is None and item["power_max_by_race"] == {}
    opponent = opponent_from_message(payload)
    assert opponent["records"] == {record["id"]: record for record in plain_records}
    assert opponent["power_max"] is None and opponent["power_max_by_race"] == {}


# ---------------------------------------------------------------- 6. 畸形输入健壮降级

def test_malformed_wrapped_messages_are_skipped_not_crashing():
    assert opponents_from_messages([{"_cmd": "16_6_11", "p": []}]) == {}
    assert opponents_from_messages([{"_cmd": "16_6_11", "p": {"rival": "不是对象"}}]) == {}
    assert opponents_from_messages([{"_cmd": "16_6_11", "p": {"r": 1}}]) == {}
    assert opponents_from_messages([{"_cmd": "16_6_11", "p": {"rival": []}}]) == {}
    # p 不是对象、消息不是对象、cl 不是 list 时也都不抛
    assert opponents_from_messages([{"_cmd": "16_24_F", "p": "x"}]) == {}
    broken_cl = opponents_from_messages([{"_cmd": "16_24_F", "p": {"uid": 1, "cl": 5}}])
    assert broken_cl[1]["records"] == {} and broken_cl[1]["cf"] == {}
    assert opponents_from_messages([None, 3, "x"]) == {}


def test_opponent_from_message_keeps_legacy_value_error_texts():
    with pytest.raises(ValueError, match="对手消息应为对象"):
        opponent_from_message([])
    with pytest.raises(ValueError, match="没有可用的 uid"):
        opponent_from_message({"_cmd": "16_6_11", "p": {"rival": {"n": "无 uid",
                                                                  "cf": formation(),
                                                                  "cl": records()}}})
    with pytest.raises(ValueError, match="没有可用的 uid"):
        opponent_from_message({"_cmd": "16_6_11", "p": {"r": 1}})
    with pytest.raises(ValueError, match="cf（阵容）应为对象"):
        opponent_from_message({"_cmd": "16_6_11", "p": {"rival": {"uid": 1, "cf": [],
                                                                  "cl": []}}})
    with pytest.raises(ValueError, match="cl（精灵记录）应为列表"):
        opponent_from_message({"_cmd": "16_6_11", "p": {"rival": {"uid": 1,
                                                                  "cf": formation(),
                                                                  "cl": 5}}})


def test_uid_types_and_response_code_r_are_not_misused():
    # 字符串数字照旧转 int
    assert opponent_from_message({"_cmd": "16_6_2", "p": {"uid": "7", "cf": {},
                                                          "cl": []}})["uid"] == 7
    # bool / None → 「没有可用的 uid」；非法字符串 → 「不是整数」（旧文案逐字不变）
    for bad in (True, None):
        with pytest.raises(ValueError, match="没有可用的 uid"):
            opponent_from_message({"_cmd": "16_6_2", "p": {"uid": bad, "cf": {}, "cl": []}})
    with pytest.raises(ValueError, match="uid 不是整数"):
        opponent_from_message({"_cmd": "16_6_2", "p": {"uid": "x", "cf": {}, "cl": []}})
    # 16_6_2 顶层 r 是响应码；p.r 是数字时也不能当玩家
    assert opponents_from_messages([{"_cmd": "16_6_2", "r": 1, "p": {"r": 1}}]) == {}
    with pytest.raises(ValueError, match="没有可用的 uid"):
        opponent_from_message({"_cmd": "16_6_2", "r": 1, "p": {"r": 1}})


def test_only_opponent_commands_are_collected():
    assert opponents_from_messages([{"_cmd": "16_6_2", "p": player(uid=1)}]) == {}
    got = opponents_from_messages([{"_cmd": "16_24_F", "p": player(uid=2)},
                                   match_message()])
    assert list(got) == [2, 77]
