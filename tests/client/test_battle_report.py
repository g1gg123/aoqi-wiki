"""只使用合成战报验证协议处理；不提交真实账号抓包。"""
import copy
import pytest

from aoqi_client.battle_report import inspect_messages, inspect_streams
from aoqi_client.pcap import Stream
from tests.client.netbuild import POLICY, frame


def report():
    return {
        "ver": 1, "bi": "synthetic-1", "win": 0,
        "or": {"team": [
            {"id": 0, "players": [{"name": "left", "fm": 17, "cts": [
                {"id": 10, "raceId": 6510, "hp": 1000, "maxHp": 1000,
                 "vigour": 100, "x": 2, "y": 0}]}]},
            {"id": 1, "players": [{"name": "right", "cts": [
                {"id": 20, "raceId": 6790, "hp": 1000, "maxHp": 1000,
                 "vigour": 0, "x": 0, "y": 0}]}]}]},
        "fr": [{"rl": [{"cti": 0, "cpn": "left", "cci": 10,
            "si": 207510, "ses": 1, "csn": 1, "cn": {"avg": 0},
            "trl": [{"tti": 1, "tpn": "right", "tci": 20,
                     "ishit": True, "iscr": False, "isbl": False,
                     "tn": {"att_hps": "-200", "ahp": 800, "avg": 25}}]}]}]}


def stream(data, gaps=None):
    return Stream(("server", 8000, "client", 1234), data, gaps or [], 0)


def test_nested_activity_battle_retains_raw_and_field_paths():
    raw = report()
    result = inspect_messages([{"_cmd": "activity_custom", "data": {"br": raw},
                                "unrelated_secret": "must-not-be-exported"}])
    assert result["status"] == "found"
    battle = result["battles"][0]
    assert battle["path"] == "$/data/br"
    assert battle["protocol_status"] == "client_mapped_unverified"
    assert battle["raw"] == raw
    assert "unrelated_secret" not in str(result)
    assert len(battle["fighters"]) == 2
    assert battle["fighters"][0]["team_id"] == 0
    assert battle["fighters"][0]["fighter_id"] == 10
    action = battle["actions"][0]
    assert action["source"]["fighter_id"] == 10
    assert action["skill_id"] == 207510
    assert action["targets"][0]["reported_hp"] == 800
    assert action["targets"][0]["critical"] is False
    assert action["path"] == "$/data/br/fr/0/rl/0"
    # 显示用战报没有契约关系和完整面板，不能据此宣称可独立模拟。
    assert battle["simulation_ready"] is False


def test_direct_report_and_multiple_battles_keep_order():
    second = report()
    second["bi"] = "synthetic-2"
    result = inspect_messages([report(), {"_cmd": "17_7", "br": second}])
    assert [b["battle_id"] for b in result["battles"]] == ["synthetic-1", "synthetic-2"]


def test_failure_response_is_not_a_complete_battle():
    result = inspect_messages([{"_cmd": "2_3_1", "br": {"2r": 28}}])
    assert result["status"] == "not_found"
    assert result["battles"] == []
    assert result["warnings"]


@pytest.mark.parametrize("version", [None, 0, 2, "1", True])
def test_unknown_version_is_preserved_without_normalizing(version):
    raw = report()
    raw["ver"] = version
    result = inspect_messages([{"br": raw}])
    battle = result["battles"][0]
    assert battle["protocol_status"] == "unsupported_version"
    assert battle["raw"] == raw
    assert battle["actions"] == []
    assert result["warnings"]


@pytest.mark.parametrize("change", ["missing_rounds", "bad_teams", "bad_targets"])
def test_malformed_known_version_does_not_silently_drop_data(change):
    raw = report()
    if change == "missing_rounds":
        raw["fr"][0].pop("rl")
    elif change == "bad_teams":
        raw["or"]["team"] = "bad"
    else:
        raw["fr"][0]["rl"][0]["trl"] = "bad"
    result = inspect_messages([{"br": raw}])
    assert result["battles"][0]["protocol_status"] == "invalid_structure"
    assert result["battles"][0]["raw"] == raw
    assert result["warnings"]


def test_object_reference_cycle_is_bounded():
    message = {"br": report()}
    message["self"] = message
    result = inspect_messages([message])
    assert len(result["battles"]) == 1


def test_report_inspection_does_not_modify_input():
    raw = report()
    before = copy.deepcopy(raw)
    inspect_messages([{"br": raw}])
    assert raw == before


def test_stream_decodes_complete_frames_and_counts_ignored_flags():
    data = POLICY + frame({"_cmd": "logOK", "n": "private"})
    data += frame(b"N3unknown", flag=0) + frame({"_cmd": "2_3_1", "br": report()})
    result = inspect_streams([stream(data)])
    assert result["status"] == "found"
    assert result["capture_complete"] is True
    assert result["commands"] == {"logOK": 1, "2_3_1": 1}
    assert result["ignored_flags"] == {"0": 1}
    assert result["battles"][0]["frame_offset"] > len(POLICY)


def test_truncated_tail_marks_capture_incomplete_even_after_found_battle():
    data = frame({"_cmd": "2_3_1", "br": report()}) + frame({"_cmd": "tail"})[:-3]
    result = inspect_streams([stream(data)])
    assert result["capture_complete"] is False
    assert result["status"] == "incomplete_capture"
    assert result["battles"]
    assert result["warnings"]


def test_gap_and_failed_amf_frame_are_not_silently_ignored():
    data = POLICY + frame({"_cmd": "head"}) + frame(b"\x11")
    result = inspect_streams([stream(data, [(len(data) - 1, len(data))])])
    assert result["status"] == "incomplete_capture"
    assert result["capture_complete"] is False
    assert result["warnings"]


def test_no_battle_is_a_diagnostic_result_not_success():
    result = inspect_streams([stream(frame({"_cmd": "2_1_10", "pl": []}))])
    assert result["status"] == "not_found"
    assert result["battles"] == []
    assert result["commands"] == {"2_1_10": 1}


def test_truncated_pcap_container_is_not_reported_complete():
    from aoqi_client.battle_report import inspect_pcap
    from tests.client.netbuild import pcapng, ip_tcp, ether
    data = frame({"_cmd": "2_3_1", "br": report()})
    packet = ether(ip_tcp("10.0.0.1", "10.0.0.2", 8000, 1234, 1, data))
    raw = pcapng([packet, packet])[:-3]
    result = inspect_pcap(raw)
    assert result["status"] == "incomplete_capture"
    assert result["capture_complete"] is False
    assert result["battles"]


def test_shared_fighter_ids_across_teams_and_multiple_targets_are_not_merged():
    raw = report()
    raw["or"]["team"][1]["players"][0]["cts"][0]["id"] = 10
    raw["fr"][0]["rl"][0]["trl"].append({"tti": 1, "tci": 10, "tn": {"ahp": 700}})
    result = inspect_messages([raw])
    battle = result["battles"][0]
    assert [(f["team_id"], f["fighter_id"]) for f in battle["fighters"]] == [(0, 10), (1, 10)]
    assert len(battle["actions"][0]["targets"]) == 2


def test_br_wrapper_does_not_hide_nested_valid_report():
    result = inspect_messages([{"br": {"data": {"br": report()}}}])
    assert result["status"] == "found"
    assert result["battles"][0]["path"] == "$/br/data/br"


def test_snaplen_truncation_marks_capture_incomplete_on_frame_boundary():
    import struct
    from aoqi_client.battle_report import inspect_pcap
    from tests.client.netbuild import pcapng, ip_tcp, ether, _block
    head = frame({"br": report()})
    packet = ether(ip_tcp("10.0.0.1", "10.0.0.2", 8000, 1234, 1,
                          head + frame({"_cmd": "tail"})))
    captured = packet[:54 + len(head)]
    container = pcapng([]) + _block(6, struct.pack("<IIIII", 0, 0, 0,
                                                  len(captured), len(packet)) + captured)
    result = inspect_pcap(container)
    assert result["status"] == "incomplete_capture"
    assert result["battles"]
    assert any("截短" in w for w in result["warnings"])


def test_short_packet_block_preserves_earlier_diagnostics_without_crash():
    from aoqi_client.battle_report import inspect_pcap
    from tests.client.netbuild import pcapng, ip_tcp, ether, _block
    packet = ether(ip_tcp("10.0.0.1", "10.0.0.2", 8000, 1234, 1,
                          frame({"br": report()})))
    result = inspect_pcap(pcapng([packet]) + _block(6, b""))
    assert result["status"] == "incomplete_capture"
    assert result["battles"]
    assert result["warnings"]


def test_representer_event_is_not_reported_as_a_fighter_attack():
    raw = report()
    action = raw["fr"][0]["rl"][0]
    action.pop("cci")
    action.pop("si")
    action["orrt"] = 2
    action["epbi"] = 500073
    action["eps"] = ""
    result = inspect_messages([raw])
    event = result["battles"][0]["actions"][0]
    assert event["kind"] == "representer_event"
    assert event["execute_buffer_id"] == 500073
    assert result["battles"][0]["action_counts"] == {"representer_event": 1}


def test_source_final_numbers_and_summon_change_are_retained_in_mapping():
    raw = report()
    action = raw["fr"][0]["rl"][0]
    action["cn"] = {"ahp": 950, "avg": 0,
                    "rl": [{"t": 3, "ti": 0, "ci": 30, "pn": "left", "o": 2}]}
    event = inspect_messages([raw])["battles"][0]["actions"][0]
    assert event["source"]["reported_hp"] == 950
    assert event["changes"][0]["kind"] == "summon"
    assert event["changes"][0]["path"] == "$/fr/0/rl/0/cn/rl/0"
    assert event["changes"][0]["raw"]["ci"] == 30


@pytest.mark.parametrize("invalid_type", [[], {}, True])
def test_bad_change_type_preserves_raw_battle_as_invalid_structure(invalid_type):
    raw = report()
    raw["fr"][0]["rl"][0]["cn"] = {"rl": [{"t": invalid_type}]}
    result = inspect_messages([raw])
    assert result["battles"][0]["protocol_status"] == "invalid_structure"
    assert result["battles"][0]["raw"] == raw
    assert result["warnings"]


def queue_report():
    raw = report()
    raw["or"]["team"][0]["players"][0]["sp"] = 8412
    raw["or"]["team"][1]["players"][0]["sp"] = 7998
    first = raw["fr"][0]["rl"][0]
    first.update({"fbs": True, "pr": 1, "seqa": [], "seqb": [20]})
    second = {"cti": 1, "cpn": "right", "cci": 20, "si": 206790, "ses": 1, "csn": 1, "pr": 1,
              "cn": {"avg": 50}, "seqa": [], "seqb": [], "trl": []}
    raw["fr"][0]["rl"].append(second)
    raw["fr"][0]["rl"].append({"orrt": 2, "cti": 0, "csn": 1, "epbi": 200047, "trl": [], "prl": []})
    return raw


def test_queue_fields_and_team_speeds_are_mapped():
    battle = inspect_messages([queue_report()])["battles"][0]
    first, second, rep = battle["actions"]
    assert first["from_normal_queue"] is True and second["from_normal_queue"] is False
    assert first["queue_after"] == [{"side": "left", "team_id": 0, "fighter_ids": []},
                                    {"side": "right", "team_id": 1, "fighter_ids": [20]}]
    assert rep["from_normal_queue"] is None and rep["queue_after"] is None
    assert battle["team_speeds"] == [{"team_id": 0, "sp": 8412}, {"team_id": 1, "sp": 7998}]
    assert not any(x.startswith("行动队列") for x in battle["limitations"])


def test_fbs_presence_is_recorded_because_absence_means_an_extra_action():
    """A5 官方证据：`I:battle/data/RoundResult.as:44,120-123`。

    客户端默认 `_bIsFromNormalQueue = false`，只有 `hasOwnProperty("fbs")` 时才覆盖 →
    **缺省（不写 fbs）= 额外出手**。映射层除了 `from_normal_queue`，还要显式记下「有没有写」，
    否则 `fbs 缺省` 与 `fbs=false` 在产物里无法区分。
    """
    battle = inspect_messages([queue_report()])["battles"][0]
    first, second, rep = battle["actions"]
    assert first["fbs_present"] is True and first["fbs_raw"] is True
    assert second["fbs_present"] is False and second["fbs_raw"] is None
    assert second["from_normal_queue"] is False          # 缺省 → 额外出手（判定方向不变）
    assert rep["fbs_present"] is None and rep["fbs_raw"] is None   # 代表记录不带 fbs


def test_non_boolean_fbs_is_kept_raw_and_noted_in_diagnostics():
    """A5：非布尔 fbs 只加诊断、不改判定；文案按 AS3 的 Boolean 转换规则如实写。

    官方把它赋给 `Boolean`：0/NaN/null/空串为 false（额外出手，与本实现一致），
    非 0 数字与非空串为 true（常规队列，与本实现相反）——所以文案必须点名这一点。
    """
    raw = queue_report()
    raw["fr"][0]["rl"][1]["fbs"] = 1
    battle = inspect_messages([raw])["battles"][0]
    second = battle["actions"][1]
    assert second["fbs_present"] is True and second["fbs_raw"] == 1
    assert second["from_normal_queue"] is False           # 仍按「额外出手」处理
    note = [line for line in battle["diagnostics"] if "fbs" in line and "不是布尔" in line]
    assert len(note) == 1
    text = note[0]
    # AS3 语义写全：Boolean(0)=false、非 0 数字/非空串=true；两种口径在哪些取值上相反要说明
    assert "Boolean" in text and "AS3" in text
    assert "非 0 数字与非空串为 true" in text
    assert "常规队列" in text and "相反" in text
    # 原值必须被点名（`%r` 渲染出来是 1）：这条以前写成 `"%r" % 1 in text or " 1 " in text`，
    # 前半句恒真（子串 "1" 一定在），等于什么都没测。
    assert "的值 1 不是布尔" in text


def test_queue_side_inferred_from_the_other_side_when_one_queue_is_always_empty():
    raw = queue_report()
    battle = inspect_messages([raw])["battles"][0]
    assert battle["actions"][1]["queue_after"][0]["team_id"] == 0   # seqa 全程为空，由 seqb 推断


def test_queue_side_unknown_when_ids_are_shared_across_teams():
    raw = queue_report()
    raw["or"]["team"][1]["players"][0]["cts"][0]["id"] = 10
    for rec in raw["fr"][0]["rl"][:2]:
        rec["seqa"], rec["seqb"] = [10], [10]
    battle = inspect_messages([raw])["battles"][0]
    assert battle["actions"][0]["queue_after"][0]["team_id"] is None
    assert battle["actions"][0]["queue_after"][1]["team_id"] is None
    assert any(x.startswith("行动队列") for x in battle["limitations"])


def test_missing_queue_fields_stay_null_without_limitation():
    battle = inspect_messages([report()])["battles"][0]
    assert battle["actions"][0]["queue_after"] is None
    assert battle["actions"][0]["from_normal_queue"] is False
    assert battle["team_speeds"] == [{"team_id": 0, "sp": None}, {"team_id": 1, "sp": None}]
    assert not any(x.startswith("行动队列") for x in battle["limitations"])


def test_malformed_queue_is_invalid_structure():
    raw = queue_report()
    raw["fr"][0]["rl"][0]["seqa"] = "1,2"
    battle = inspect_messages([raw])["battles"][0]
    assert battle["protocol_status"] == "invalid_structure"


# ---- D1：ses 小表是可选的；身份台账与判定维度只增键，不改既有键 ----

def test_default_call_without_the_skill_execute_table_still_maps_the_report():
    result = inspect_messages([{"br": report()}])
    battle = result["battles"][0]
    assert result["skill_execute_table"] is None
    assert "缺少 SkillExecuteXML 小表" in result["skill_execute_source"]
    assert battle["skill_execute_source"] == result["skill_execute_source"]
    assert battle["actions"][0]["skill_execute"]["known"] is False
    assert battle["actions"][0]["execute_code"] == 1
    observed = battle["identity_observations"]
    assert observed["events"] == [] and observed["counts"] == {}
    assert observed["prediction_supported"] is False
    assert "不计入任何一致率" in observed["note"]
    # 没有变化记录时台账只有初始单位状态（不驱动引擎，只供 before/after 对照）
    assert observed["states"]["0:10"]["race_id"] == 6510
    assert observed["states"]["1:20"]["source"] == "初始单位（or.team[].players[].cts[]）"
    assert "不合成" in battle["judgment_dimensions"]["note"]


def test_identity_observations_do_not_change_actions_or_the_raw_report():
    raw = report()
    raw["fr"][0]["rl"][0]["trl"][0]["tn"]["rl"] = [{"t": 1, "o": 2, "cr": 7654}]
    before = copy.deepcopy(raw)
    battle = inspect_messages([{"br": raw}])["battles"][0]
    assert raw == before                                   # 观察不修改原始战报
    assert battle["actions"][0]["targets"][0]["reported_hp"] == 800
    event = battle["identity_observations"]["events"][0]
    assert event["role"] == "目标" and event["role_field"] == "tn"
    assert event["timing_name"] == "技能后" and event["timing_confirmed"] is True
    assert event["after"]["race_id"] == 7654
    # 出手记录本身不受观察影响：没有新增的执行规则或判定结论
    action = battle["actions"][0]
    assert action["targets"][0]["hit"] is True and action["kind"] == "skill"
