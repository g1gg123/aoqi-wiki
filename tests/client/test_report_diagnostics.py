# -*- coding: utf-8 -*-
"""D1（U13、U14）：ses 解释、状态显示串与身份变化的可追溯诊断。

只使用合成战报与合成 SkillExecuteXML 快照，不读 capture/、output/，也不联网。
"""
import copy

import pytest

from aoqi_client.battle_report import inspect_messages, inspect_pcap, inspect_streams
from aoqi_client.battle_report_export import render_log, write_inspection
from aoqi_client.pcap import Stream
from tests.client.netbuild import POLICY, ether, frame, ip_tcp, pcapng

# 合成 SkillExecuteXML 快照（真实表只有 7 条返回码；这里只要形状一致）
TABLE = {"1": {"name": "正常执行示例", "effect_id": 3, "type": 1},
         "2": {"name": "技能受限示例", "effect_id": 4, "type": 2},
         "7": {"name": "未标注类型示例", "effect_id": 5, "type": None}}


def report():
    """两方各一个单位、一条出手记录：来源 cn 与目标 tn 各带一条变化记录。"""
    return {
        "ver": 1, "bi": "diagnostics-1", "win": 0,
        "or": {"team": [
            {"id": 0, "players": [{"name": "left", "cts": [
                {"id": 10, "raceId": 6855, "faceId": 6855, "hp": 1000, "maxHp": 1000,
                 "vigour": 100, "x": 2, "y": 0}]}]},
            {"id": 1, "players": [{"name": "right", "cts": [
                {"id": 20, "raceId": 6790, "hp": 1000, "maxHp": 1000,
                 "vigour": 0, "x": 0, "y": 0}]}]}]},
        "fr": [{"rl": [{"cti": 0, "cpn": "left", "cci": 10, "si": 206855, "ses": 1,
                        "csn": 1, "pr": 1, "fbs": True,
                        "cn": {"avg": 0, "rl": [{"t": 1, "o": 1, "cr": 7654, "cf": 7654,
                                                 "cu": "207654", "ca": "24,25"}]},
                        "trl": [{"tti": 1, "tpn": "right", "tci": 20, "ishit": True, "isse": True,
                                 "iscr": False, "isbl": False,
                                 "tn": {"att_hps": "-200", "ahp": 800, "avg": 25,
                                        "rl": [{"t": 6, "o": 2, "ca": "26"}]}}]}]}]}


def battle(raw=None, table=None):
    result = inspect_messages([{"br": raw if raw is not None else report()}], table)
    assert result["status"] == "found"
    return result, result["battles"][0]


def stream(data, gaps=None):
    return Stream(("server", 8000, "client", 1234), data, gaps or [], 0)


# ---- U13：ses 解释来源真实；未知合法/非法/缺表保留原值并诊断，不改执行规则 ----

def test_u13_known_code_is_explained_from_the_table_with_raw_kept():
    _result, b = battle(table=TABLE)
    action = b["actions"][0]
    assert action["execute_code"] == 1                      # 原码照旧
    assert action["raw"]["ses"] == 1                        # raw 里的原值照旧
    explanation = action["skill_execute"]
    assert explanation["code"] == 1 and explanation["legal"] is True
    assert explanation["known"] is True
    assert explanation["name"] == "正常执行示例" and explanation["effect_id"] == 3
    assert explanation["type"] == 1 and explanation["type_name"] == "正常执行"
    assert "SkillExecuteXML" in explanation["source"]


def test_u13_legal_but_unregistered_code_says_unknown_and_keeps_the_raw_value():
    raw = report()
    raw["fr"][0]["rl"][0]["ses"] = 999
    _result, b = battle(raw, TABLE)
    explanation = b["actions"][0]["skill_execute"]
    assert explanation["code"] == 999 and explanation["legal"] is True
    assert explanation["known"] is False
    assert "未知返回码" in explanation["source"] and "999" in explanation["source"]
    assert explanation["name"] is None and explanation["type_name"] is None
    assert b["actions"][0]["execute_code"] == 999


@pytest.mark.parametrize("value", [True, None, [1], {"code": 1}, "非数字", ""])
def test_u13_illegal_value_is_marked_illegal_and_kept(value):
    raw = report()
    raw["fr"][0]["rl"][0]["ses"] = value
    _result, b = battle(raw, TABLE)
    explanation = b["actions"][0]["skill_execute"]
    assert explanation["legal"] is False
    assert explanation["known"] is False
    assert "非法值" in explanation["source"]
    assert b["actions"][0]["execute_code"] == value          # 原值保留，不猜含义
    assert b["raw"]["fr"][0]["rl"][0]["ses"] == value
    # 执行规则不受影响：解释里不出现成功率/失败概率一类的推断
    assert "概率" not in explanation["source"]
    assert "成功" not in explanation["source"] and "失败" not in explanation["source"]


def test_u13_missing_table_keeps_the_raw_code_and_says_the_table_is_missing():
    result, b = battle()
    assert result["skill_execute_table"] is None
    assert "缺少 SkillExecuteXML 小表" in result["skill_execute_source"]
    explanation = b["actions"][0]["skill_execute"]
    assert explanation["legal"] is True and explanation["known"] is False
    assert "缺少 SkillExecuteXML 小表" in explanation["source"]
    assert b["actions"][0]["execute_code"] == 1


def test_u13_missing_ses_field_is_not_reported_as_an_illegal_value():
    raw = report()
    raw["fr"][0]["rl"][0].pop("ses")
    _result, b = battle(raw, TABLE)
    explanation = b["actions"][0]["skill_execute"]
    assert explanation["code"] is None and explanation["legal"] is None
    assert "没有 ses 字段" in explanation["source"]
    assert b["actions"][0]["execute_code"] is None


def test_u13_table_snapshot_is_recorded_at_top_level_and_on_each_battle():
    result, b = battle(table=TABLE)
    assert result["skill_execute_table"] == TABLE
    assert b["skill_execute_table"] == TABLE
    assert "3 条返回码" in result["skill_execute_source"]
    assert b["skill_execute_source"] == result["skill_execute_source"]


def test_u13_streams_and_pcap_pass_the_table_through_to_the_battle():
    data = POLICY + frame({"_cmd": "br", "br": report()})
    result = inspect_streams([stream(data)], TABLE)
    assert result["skill_execute_table"] == TABLE
    assert result["battles"][0]["actions"][0]["skill_execute"]["name"] == "正常执行示例"

    packet = ether(ip_tcp("10.0.0.1", "10.0.0.2", 8000, 1234, 1, data))
    from_pcap = inspect_pcap(pcapng([packet]), skill_execute=TABLE)
    assert from_pcap["skill_execute_table"] == TABLE
    assert from_pcap["battles"][0]["actions"][0]["skill_execute"]["known"] is True
    # 旧调用（不传小表）照旧工作，只是写清楚缺表
    legacy = inspect_pcap(pcapng([packet]))
    assert "缺少 SkillExecuteXML 小表" in legacy["skill_execute_source"]
    assert legacy["battles"][0]["actions"][0]["execute_code"] == 1


def test_u13_old_call_without_the_table_keeps_every_existing_key():
    result = inspect_messages([{"br": report()}])
    b = result["battles"][0]
    action = b["actions"][0]
    for key in ("index", "path", "kind", "from_normal_queue", "queue_after", "execute_buffer_id",
                "execute_pet_dragon_ids", "source", "skill_id", "execute_code", "display_buffs",
                "reported_round_number", "reported_player_round_number", "player_round_source",
                "targets", "changes", "raw"):
        assert key in action
    assert b["protocol_status"] == "client_mapped_unverified"
    assert b["simulation_ready"] is False


# ---- U14：显示状态出现/清除/未知类型；初始 bfs 格式不同；path/record/UID 可追溯 ----

def display_items(b, where):
    action = b["actions"][0]
    groups = action["display_buffs"] if where == "source" else action["targets"][0]["display_buffs"]
    return [item for group in groups for item in group["items"]]


def test_u14_appear_clear_and_unknown_display_types_are_all_recorded():
    raw = report()
    raw["fr"][0]["rl"][0]["trl"][0]["tn"]["ad_bfs"] = "1_32344_0,0_40130,9_777_extra"
    _result, b = battle(raw)
    items = display_items(b, "target")
    assert [(i["display_type"], i["display_type_name"], i["display_type_known"])
            for i in items] == [(1, "出现", True), (0, "清除", True), (9, "未知显示类型", False)]
    assert [i["display_flag"] for i in items] == [True, False, None]
    assert items[2]["buff_id"] == 777 and items[2]["rest"] == ["extra"]
    assert items[0]["buff_id"] == 32344 and items[0]["rest"] == ["0"]
    assert items[0]["raw"] == "1_32344_0"


def test_u14_display_strings_carry_path_and_target_uid_for_both_sides():
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["bd_bfs"] = "0_40130"
    raw["fr"][0]["rl"][0]["trl"][0]["tn"]["ad_bfs"] = "1_32344"
    _result, b = battle(raw)
    source = b["actions"][0]["display_buffs"][0]
    target = b["actions"][0]["targets"][0]["display_buffs"][0]
    assert source["path"] == "$/br/fr/0/rl/0/cn/bd_bfs"
    assert source["role"] == "来源" and source["role_field"] == "cn"
    assert source["target_uid"] == "0:10"
    assert target["path"] == "$/br/fr/0/rl/0/trl/0/tn/ad_bfs"
    assert target["role"] == "目标" and target["target_uid"] == "1:20"
    assert target["items"][0]["path"] == target["path"]
    assert target["items"][0]["target_uid"] == "1:20"


def test_u14_missing_target_id_keeps_the_display_string_without_a_uid():
    raw = report()
    raw["fr"][0]["rl"][0]["trl"][0].pop("tci")
    raw["fr"][0]["rl"][0]["trl"][0]["tn"]["ad_bfs"] = "1_32344"
    _result, b = battle(raw)
    group = b["actions"][0]["targets"][0]["display_buffs"][0]
    assert group["target_uid"] is None
    assert group["items"][0]["raw"] == "1_32344"          # 可缺失，不编造 UID
    assert group["items"][0]["buff_id"] == 32344


def test_u14_initial_bfs_is_still_an_integer_list_not_a_display_string():
    raw = report()
    raw["or"]["team"][0]["players"][0]["cts"][0]["bfs"] = "1_32344_0,0_40130"
    _result, b = battle(raw)
    fighter = b["fighters"][0]
    # 初始 bfs 走 parse_int_list：两段都转不成整数 → 空列表 + 诊断，绝不按显示前缀解析
    assert fighter["initial_buff_ids"] == []
    assert any("bfs（初始 buffId）" in w for w in inspect_messages([{"br": raw}])["warnings"])
    assert b["actions"][0]["display_buffs"] == []


# ---- U14：身份变化的角色、时机与 before/after；未知单位可定位 ----

def test_u14_identity_observations_have_role_timing_and_before_after():
    _result, b = battle()
    observed = b["identity_observations"]
    assert observed["counts"] == {"transform": 1, "transform_attr": 1}
    assert observed["prediction_supported"] is False
    source, target = observed["events"]
    assert source["record"] == 1 and source["path"].endswith("/cn/rl/0")
    assert source["role"] == "来源" and source["role_field"] == "cn"
    assert source["unit"] == "0:10"
    assert source["timing"] == 1 and source["timing_name"] == "技能前"
    assert source["timing_confirmed"] is True
    assert source["before"]["race_id"] == 6855 and source["after"]["race_id"] == 7654
    assert source["after"]["face_id"] == 7654
    assert source["after"]["effective_super_skill_id"] == 207654
    assert target["record"] == 1 and target["path"].endswith("/trl/0/tn/rl/0")
    assert target["role"] == "目标" and target["role_field"] == "tn"
    assert target["unit"] == "1:20"
    assert target["timing_name"] == "技能后"
    assert target["type"] == 6 and target["before"]["race_type_ids"] == []
    assert target["after"]["race_type_ids"] == [26] and target["after"]["race_id"] == 6790
    assert observed["states"]["0:10"]["race_id"] == 7654


def test_u14_unconfirmed_timing_does_not_update_the_ledger():
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["rl"][0].pop("o")
    _result, b = battle(raw)
    event = b["identity_observations"]["events"][0]
    assert event["timing"] is None and event["timing_confirmed"] is False
    assert "不默认成技能前" in event["timing_note"]
    assert event["after"]["race_id"] == 6855              # 未确认时机不更新台账


def test_u14_unknown_unit_is_locatable_by_record_and_path():
    raw = report()
    raw["fr"][0]["rl"][0]["trl"][0].pop("tti")
    raw["fr"][0]["rl"][0]["trl"][0].pop("tci")
    result, b = battle(raw)
    event = [e for e in b["identity_observations"]["events"] if e["type"] == 6][0]
    assert event["unit"] is None and event["before"] is None and event["after"] is None
    assert event["record"] == 1 and event["path"].endswith("/tn/rl/0")
    assert "无法定位单位" in event["unit_note"]
    assert any("缺少可用的队伍号/单位号" in w and "/tn/rl/0" in w for w in result["warnings"])


# ---- D1：四个判定维度并列展示，但不合成结论 ----

def test_d1_judgment_dimensions_are_separate_and_never_combined():
    result, b = battle(table=TABLE)
    dimensions = b["judgment_dimensions"]
    assert set(["isse", "ishit", "isIm", "ses", "note"]) <= set(dimensions)
    assert "受击" in dimensions["isse"] and "命中" in dimensions["ishit"]
    assert "免疫" in dimensions["isIm"] and "返回码" in dimensions["ses"]
    assert "四个维度互相独立" in dimensions["note"] and "不合成" in dimensions["note"]
    assert "概率" not in json_text(dimensions)
    assert result["judgment_dimensions"]["note"] == dimensions["note"]
    target = b["actions"][0]["targets"][0]
    assert target["hit"] is True and target["effect"] is True and target["immunity"] is None


# ---- D2：battle-log.txt 追加可读诊断段 ----

def test_d2_battle_log_appends_readable_ses_display_and_identity_sections(tmp_path):
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["bd_bfs"] = "0_40130"
    raw["fr"][0]["rl"][0]["trl"][0]["tn"]["ad_bfs"] = "9_777_extra"
    result = inspect_messages([{"br": raw}], TABLE)
    log = render_log(result)
    assert "ses 原值 1" in log and "正常执行示例" in log
    assert "状态显示串" in log and "$/br/fr/0/rl/0/cn/bd_bfs" in log
    assert "清除（buffId=40130" in log
    assert "未知显示类型" in log and "9_777_extra" in log
    assert "身份变化：第 1 条记录" in log
    assert "before" in log and "after" in log and "raceId=7654" in log
    assert "战报观察，不计入任何一致率" in log
    # 既有段落仍然保留
    assert "奥奇传说战报检查" in log and "客户端把 or/of 都写进 orgFaceId" in log

    write_inspection(str(tmp_path), result)
    written = (tmp_path / "battle-log.txt").read_text(encoding="utf-8")
    assert "协议诊断（战报观察，不计入任何一致率" in written
    assert "SkillExecuteXML：调用方传入的 SkillExecuteXML 快照" in written


def test_d2_battle_log_without_battles_keeps_the_old_layout():
    result = inspect_messages([{"_cmd": "2_3_1", "br": {"2r": 28}}])
    log = render_log(result)
    assert "协议诊断（战报观察" not in log
    assert log.startswith("奥奇传说战报检查\n状态：not_found")


def json_text(value):
    import json
    return json.dumps(value, ensure_ascii=False, default=str)


def test_battle_report_buffer_effects_and_phase():
    from aoqi_client.battle_report import inspect_messages
    raw = {
        "ver": 1, "bi": "test-b-eff", "win": 0,
        "or": {"team": [{"id": 0, "players": [{"name": "P0", "cts": [{"id": 1, "raceId": 100}]}]},
                        {"id": 1, "players": [{"name": "P1", "cts": [{"id": 2, "raceId": 200}]}]}]},
        "fr": [{"rl": [{
            "cti": 0, "cci": 1, "si": 101, "csn": 1, "pr": 1,
            "cn": {
                "bd_bfs": "1_101_1",
                "bb_hps": "-1_100_1",
                "ab_vgs": "30098_50_2",
            },
            "trl": [{
                "tti": 1, "tci": 2, "tpi": 999, "tpn": "P1", "isse": True,
                "tn": {
                    "ad_bfs": "0_200047_3",
                    "ab_shps": "-1_1195232_3",
                }
            }],
            "prl": [{
                "tti": 1, "tpi": 888, "tpn": "P1-rep", "isse": False,
                "tn": {
                    "ad_bfs": "0_200141_4"
                }
            }]
        }]}]
    }
    result = inspect_messages([{"br": raw}])
    action = result["battles"][0]["actions"][0]

    # 检查来源 display_buffs 的 phase
    assert action["display_buffs"][0]["field"] == "bd_bfs"
    assert action["display_buffs"][0]["phase"] == "结算前"

    # 检查来源 buffer_effects
    src_eff = action["source"]["buffer_effects"]
    assert len(src_eff) == 2
    assert src_eff[0]["field"] == "bb_hps" and src_eff[0]["phase"] == "结算前" and src_eff[0]["kind"] == "生命"
    assert src_eff[0]["buff_id"] == -1 and src_eff[0]["value"] == 100 and src_eff[0]["changeset"] == 1
    assert src_eff[1]["field"] == "ab_vgs" and src_eff[1]["phase"] == "结算后" and src_eff[1]["kind"] == "气势"

    # 检查目标 trl 映射字段
    target = action["targets"][0]
    assert target["player_id"] == 999
    assert target["display_buffs"][0]["phase"] == "结算后"
    tar_eff = target["buffer_effects"]
    assert len(tar_eff) == 1
    assert tar_eff[0]["field"] == "ab_shps" and tar_eff[0]["phase"] == "结算后" and tar_eff[0]["kind"] == "灵盾"
    assert tar_eff[0]["value"] == 1195232 and tar_eff[0]["changeset"] == 3

    # 检查代表事件目标 prl
    rep_target = action["targets"][1]
    assert rep_target["kind"] == "representer"
    assert rep_target["player_id"] == 888
    assert rep_target["display_buffs"][0]["phase"] == "结算后"


def test_battle_report_attack_mapping():
    from aoqi_client.battle_report import inspect_messages
    raw = {
        "ver": 1, "bi": "test-attack-map", "win": 0,
        "or": {"team": [{"id": 0, "players": [{"name": "P0", "cts": [{"id": 1, "raceId": 100}]}]},
                        {"id": 1, "players": [{"name": "P1", "cts": [{"id": 2, "raceId": 200}]}]}]},
        "fr": [{"rl": [{
            "cti": 0, "cci": 1, "si": 207580, "csn": 1, "pr": 1,
            "cn": {
                "att_vgs": "-130",
                "ahp": 2552197,
                "avg": 0,
            },
            "trl": [
                {
                    "tti": 1, "tci": 2, "isse": True, "ishit": True,
                    "tn": {
                        "att_hps": "0,-2041247",
                        "att_shps": "-2458577",
                        "ahp": 1933775,
                        "avg": 0,
                    }
                },
                {
                    "tti": 1, "tci": 3, "isse": False, "ishit": False,
                    "tn": {
                        "ahp": 500000,
                        "avg": 50,
                    }
                }
            ]
        }]}]
    }
    result = inspect_messages([{"br": raw}])
    action = result["battles"][0]["actions"][0]

    # 1. 来源 attack 检查
    src_attack = action["source"]["attack"]
    assert src_attack is not None
    assert src_attack["raw"] == {"att_vgs": "-130"}
    assert src_attack["final_hp"] == 2552197
    assert src_attack["final_vigour"] == 0
    assert len(src_attack["segments"]) == 1
    assert src_attack["segments"][0] == {"hp": None, "shield": None, "vigour": -130}

    # 2. 目标 1 段对齐检查（att_hps 2 段、att_shps 1 段）
    tgt1_attack = action["targets"][0]["attack"]
    assert tgt1_attack is not None
    assert tgt1_attack["final_hp"] == 1933775
    assert len(tgt1_attack["segments"]) == 2
    assert tgt1_attack["segments"][0] == {"hp": 0, "shield": -2458577, "vigour": None}
    assert tgt1_attack["segments"][1] == {"hp": -2041247, "shield": None, "vigour": None}
    assert any("att_hps 2 段、att_shps 1 段" in n for n in tgt1_attack["notes"])

    # 3. 目标 2 无攻击字段，attack 为 None
    assert action["targets"][1]["attack"] is None
    assert action["targets"][1]["reported_hp"] == 500000



def test_battle_report_attack_equal_segments_no_note():
    """段数相同（另一字段缺失）时不写「按段号对齐」。"""
    from aoqi_client.battle_report import _attack_diagnostics
    att = _attack_diagnostics({"att_hps": "0,-5", "att_shps": "-1,-2", "ahp": 9}, "$/tn", [])
    assert att["notes"] == []
    assert len(att["segments"]) == 2
