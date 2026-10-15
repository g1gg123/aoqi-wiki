# -*- coding: utf-8 -*-
"""D1/D2（U15、U16）：重放的结构化协议诊断与预测分开。

结构化诊断（`protocol_diagnostics`）只描述战报观察：ses 解释、状态显示串、身份变化 before/after。
它不写进 `log`（九宫格与 foldState 不会把它当成引擎预测状态），也不计入任何一致率。
"""
import copy

from aoqi_client.protocol import normalize_change_record
from aoqi_sim.replay import CHECKS, protocol_diagnostics, replay, replay_text, summarize
from tests.sim.simbuild import make_input
from tests.sim.test_replay import battle, by_key, good_records, rec, units

TABLE = {"1": {"name": "正常执行示例", "effect_id": 3, "type": 1},
         "2": {"name": "受限示例", "effect_id": 4, "type": 2}}


def with_change(record, number, subject=None, path=None):
    normalized = normalize_change_record(number)
    record["changes"] = [{"path": path or ("%s/cn/rl/0" % record["path"]), "kind": normalized["kind"],
                          "raw": number, "normalized": normalized, "subject": subject}]
    return record


def with_display_buff(record, text="1_32344_0"):
    record["targets"][0]["display_buffs"] = [
        {"field": "ad_bfs", "path": record["path"] + "/trl/0/tn/ad_bfs", "role": "目标",
         "role_field": "tn", "target_uid": "1:2",
         "items": [{"raw": text, "path": record["path"] + "/trl/0/tn/ad_bfs", "display_type": 1,
                    "display_type_name": "出现", "display_type_known": True, "buff_id": 32344,
                    "rest": ["0"], "target_uid": "1:2"}]}]
    return record


def protocol_battle(ses=1, table=True):
    record = rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [3], 1: [2]})
    record["raw"]["ses"] = ses
    record["execute_code"] = ses
    with_change(record, {"t": 1, "o": 1, "cr": 7654, "cf": 7654, "cu": "207654", "ca": "24,25"},
                subject={"role": "来源", "role_field": "cn", "team_id": 0, "fighter_id": 1,
                         "uid": "0:1"})
    with_display_buff(record)
    report = battle([record])
    if table:
        report["skill_execute_table"] = TABLE
    return report


def test_u15_protocol_diagnostics_is_a_separate_key_with_no_prediction_claim():
    result = replay(make_input(units()), protocol_battle(), {})
    diagnostics = result["protocol_diagnostics"]
    assert diagnostics["prediction_supported"] is False
    assert diagnostics["empty"] is False
    assert "不计入预测一致率" in diagnostics["observation_label"]
    assert "不写入 log" in diagnostics["note"]
    assert "不合成" in diagnostics["dimensions_note"]
    assert diagnostics["counts"]["records"] == 1
    assert diagnostics["counts"]["records_with_diagnostics"] == 1
    # 既是独立键，也不复用既有的字符串列表 diagnostics
    assert isinstance(result["diagnostics"], list)
    assert not any(isinstance(item, dict) for item in result["diagnostics"])


def test_u15_each_record_carries_ses_display_and_identity_before_after():
    result = replay(make_input(units()), protocol_battle(), {})
    entry = result["protocol_diagnostics"]["records"][0]
    assert entry["record"] == 1 and entry["path"].endswith("/rl/1")
    assert entry["unit"] == "0:1" and entry["skill_id"] == 101
    assert entry["execute_code"] == 1 and entry["has_diagnostics"] is True
    explanation = entry["skill_execute"]
    assert explanation["known"] is True and explanation["name"] == "正常执行示例"
    assert explanation["type_name"] == "正常执行"
    group = entry["display_buffs"][0]
    assert group["path"].endswith("/trl/0/tn/ad_bfs") and group["target_uid"] == "1:2"
    assert group["items"][0]["display_type_name"] == "出现"
    assert group["items"][0]["buff_id"] == 32344 and group["items"][0]["rest"] == ["0"]
    event = entry["identity_changes"][0]
    assert event["record"] == 1 and event["path"].endswith("/cn/rl/0")
    assert event["role"] == "来源" and event["unit"] == "0:1"
    assert event["timing_name"] == "技能前" and event["timing_confirmed"] is True
    assert event["before"]["race_id"] == 1 and event["after"]["race_id"] == 7654
    assert event["engine_morph"] is False
    assert entry["dimensions"]["targets"][0]["isse"] is True
    assert entry["dimensions"]["ses"] == 1
    assert result["protocol_diagnostics"]["counts"]["display_buff_items"] == 1
    assert result["protocol_diagnostics"]["counts"]["identity_changes"] == 1


def test_u15_explicit_table_argument_explains_ses_without_the_inspection_snapshot():
    report = protocol_battle(table=False)
    result = replay(make_input(units()), report, {}, skill_execute=TABLE)
    entry = result["protocol_diagnostics"]["records"][0]
    assert entry["skill_execute"]["known"] is True
    assert "缺少" not in entry["skill_execute"]["source"]
    # 战报快照优先于显式参数：这里战报没有快照，才用传进来的表
    assert "缺少 SkillExecuteXML 小表" not in result["protocol_diagnostics"]["skill_execute_source"]


def test_u15_unknown_and_illegal_codes_are_counted_without_guessing():
    unknown = replay(make_input(units()), protocol_battle(ses=999), {})
    entry = unknown["protocol_diagnostics"]["records"][0]
    assert entry["skill_execute"]["known"] is False and entry["skill_execute"]["legal"] is True
    assert "未知返回码" in entry["skill_execute"]["source"]
    assert unknown["protocol_diagnostics"]["counts"]["ses_unknown"] == 1

    illegal = replay(make_input(units()), protocol_battle(ses=True), {})
    entry = illegal["protocol_diagnostics"]["records"][0]
    assert entry["skill_execute"]["legal"] is False and entry["execute_code"] is True
    assert illegal["protocol_diagnostics"]["counts"]["ses_illegal"] == 1

    missing = replay(make_input(units()), protocol_battle(ses=None, table=False), {})
    assert "缺少 SkillExecuteXML 小表" in missing["protocol_diagnostics"]["skill_execute_source"]


def test_u15_old_battle_without_new_fields_is_empty_and_does_not_crash():
    result = replay(make_input(units()), battle(good_records()), {})
    diagnostics = result["protocol_diagnostics"]
    assert diagnostics["empty"] is True
    assert diagnostics["counts"]["records_with_diagnostics"] == 0
    assert all(entry["skill_execute"] is None for entry in diagnostics["records"])
    assert "缺少 SkillExecuteXML 小表" in diagnostics["skill_execute_source"]
    text = replay_text(result)
    assert "协议诊断（战报观察" not in text          # 空诊断不刷冗余行
    assert "观察同步（按战报同步的元数据，不计入一致率）" not in text


def test_u15_legacy_change_without_subject_locates_the_owner_by_path():
    """旧检查结果没有 subject：唯一匹配的目标路径按「目标」记，否则回退施放者并写清楚。"""
    record = rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [3], 1: [2]})
    record["targets"][0]["path"] = record["path"] + "/trl/0"
    with_change(record, {"t": 1, "o": 2, "cr": 7654}, path="%s/trl/0/tn/rl/0" % record["path"])
    result = replay(make_input(units()), battle([record]), {})
    event = result["protocol_diagnostics"]["records"][0]["identity_changes"][0]
    assert event["record"] == 1 and event["path"].endswith("/trl/0/tn/rl/0")
    assert event["unit"] == "1:2" and event["role"] == "目标"
    assert "唯一目标" in event["subject_note"]
    assert any("唯一目标" in d and "trl/0/tn/rl/0" in d for d in result["diagnostics"])

    fallback = rec(2, (0, 1), 101, [((1, 2), 500, 999000)], turn=2, queues={0: [3], 1: []})
    with_change(fallback, {"t": 1, "o": 1, "cr": 7654}, path="%s/trl/9/tn/rl/0" % fallback["path"])
    other = replay(make_input(units()), battle([fallback]), {})
    entry = other["protocol_diagnostics"]["records"][0]["identity_changes"][0]
    assert entry["unit"] == "0:1" and entry["role"] == "来源"
    assert "按施放者记录" in entry["subject_note"] and entry["path"].endswith("/trl/9/tn/rl/0")


def test_u15_observation_of_a_unit_outside_the_input_is_traceable():
    record = rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [3], 1: [2]})
    with_change(record, {"t": 1, "o": 1, "cr": 7654},
                subject={"role": "目标", "role_field": "tn", "team_id": 1, "fighter_id": 99,
                         "uid": "1:99"})
    result = replay(make_input(units()), battle([record]), {})
    event = result["protocol_diagnostics"]["records"][0]["identity_changes"][0]
    assert event["unit"] == "1:99" and event["role"] == "目标"
    assert event["before"] is None and event["after"] is None
    assert "不在输入中" in event["unit_note"]
    assert any("1:99" in d for d in result["diagnostics"])
    assert result["observation_sync"]["events"][0]["unit"] == "1:99"


def test_u15_diagnostics_never_drive_the_engine_or_the_log():
    """同一场战斗：带协议观察与不带协议观察的重放结果必须完全一致（log 与各模块一致率）。"""
    plain = battle(good_records())
    observed_records = copy.deepcopy(good_records())
    with_change(observed_records[0], {"t": 1, "o": 1, "cr": 7654, "cu": "207654", "ca": "24,25"},
                subject={"role": "来源", "role_field": "cn", "team_id": 0, "fighter_id": 1,
                         "uid": "0:1"})
    with_display_buff(observed_records[0])
    observed_records[0]["raw"]["ses"] = 1
    observed_records[0]["execute_code"] = 1
    observed = battle(observed_records)
    observed["skill_execute_table"] = TABLE

    before = replay(make_input(units()), plain, {})
    after = replay(make_input(units()), observed, {})
    assert after["log"] == before["log"]                       # 观察不进 log（foldState/九宫格看不到）
    assert not any("skill_execute" in event or "protocol_diagnostics" in event
                   for event in after["log"])
    for key in ("damage_single", "damage_multi", "vigour", "skill_choice", "target",
                "queue_init", "first_side", "observation_sync"):
        assert by_key(after)[key] == by_key(before)[key]
    assert after["checks"] == before["checks"]
    assert summarize([after])["checks"] == summarize([before])["checks"]
    assert by_key(after)["observation_sync"]["checked"] == 0
    assert by_key(after)["observation_sync"]["matched"] == 0


def test_u15_replay_text_appends_a_readable_diagnostics_section():
    text = replay_text(replay(make_input(units()), protocol_battle(ses=999), {}))
    assert "协议诊断（战报观察，不计入预测一致率）" in text
    assert "SkillExecuteXML：调用方传入的 SkillExecuteXML 快照（2 条返回码）" in text
    assert "ses 原值 999" in text and "未知返回码" in text
    assert "状态显示串" in text and "buffId 32344" in text
    assert "身份变化" in text and "before" in text and "after" in text
    assert "不合成「攻击成功/必定失败」" in text
    assert "ses 已知 0 / 未知 1 / 非法 0" in text


def test_u15_module_level_builder_is_usable_without_running_a_battle():
    report = protocol_battle()
    diagnostics = protocol_diagnostics(report, TABLE, [])
    assert diagnostics["records"][0]["record"] == 1
    assert diagnostics["skill_execute_source"] == "调用方传入的 SkillExecuteXML 快照（2 条返回码）"
    empty = protocol_diagnostics({"actions": []}, None, None)
    assert empty["records"] == [] and empty["empty"] is True
    assert "缺少 SkillExecuteXML 小表" in empty["skill_execute_source"]


def test_u15_check_module_order_and_zero_rate_for_observation_stay_unchanged():
    keys = [key for key, _ in CHECKS]
    assert keys[-1] == "observation_sync"
    result = replay(make_input(units()), protocol_battle(), {})
    check = by_key(result)["observation_sync"]
    assert (check["checked"], check["matched"], check["differences"]) == (0, 0, [])
    assert "不计入一致率" in check["name"]
    summary = summarize([result])
    assert all(c["matched"] <= c["checked"] for c in summary["checks"])
    observed = [c for c in summary["checks"] if c["key"] == "observation_sync"][0]
    assert (observed["checked"], observed["matched"]) == (0, 0)


def test_screenshot_1_representer_event_and_changesets():
    # 复现截图 #1 样例：代表事件 epbi=200047，批次 1 召唤登场、批次 2 出现 30098、批次 3 玩家层清除 200047
    action = {
        "index": 1, "path": "$/br/fr/0/rl/0", "kind": "representer_event",
        "execute_buffer_id": 200047,
        "source": {"team_id": 1, "fighter_id": None},
        "execute_code": None, "skill_execute": None, "skill_id": None,
        "changes": [
            {"path": "$/br/fr/0/rl/0/trl/0/tn/rl/0", "kind": "summon",
             "raw": {"t": 3, "changeset": 1, "o": 2, "ci": 7, "ti": 1},
             "normalized": {"t": 3, "timing": 2, "changeset": 1, "fighter_id": 7, "team_id": 1},
             "subject": {"role": "目标", "uid": "1:7", "team_id": 1, "fighter_id": 7}}
        ],
        "display_buffs": [],
        "targets": [
            {"path": "$/br/fr/0/rl/0/trl/0", "kind": "fighter", "team_id": 1, "fighter_id": 7,
             "hit": True, "critical": False, "block": False, "immunity": False, "effect": True,
             "raw": {"isse": True, "ishit": True, "isIm": False},
             "display_buffs": [
                 {"field": "ad_bfs", "phase": "结算后", "role": "目标", "target_uid": "1:7",
                  "items": [{"raw": "1_30098_2", "display_type": 1, "display_type_name": "出现",
                             "display_type_known": True, "buff_id": 30098, "changeset": 2, "rest": ["2"]}]}
             ], "buffer_effects": []},
            {"path": "$/br/fr/0/rl/0/prl/0", "kind": "representer", "team_id": 1, "player_id": 1,
             "hit": None, "critical": None, "block": None, "immunity": None, "effect": False,
             "raw": {"isse": False},
             "display_buffs": [
                 {"field": "ad_bfs", "phase": "结算后", "role": "目标", "target_uid": None,
                  "player_id": 1,
                  "items": [{"raw": "0_200047_3", "display_type": 0, "display_type_name": "清除",
                             "display_type_known": True, "buff_id": 200047, "changeset": 3, "rest": ["3"]}]}
             ], "buffer_effects": []}
        ]
    }
    battle_obj = {"actions": [action]}
    res = protocol_diagnostics(battle_obj)
    rec = res["records"][0]

    # 记录头断言：无 "1:None"
    assert rec["unit"] is None
    assert rec["team"] == 1
    assert rec["execute_buffer_id"] == 200047

    # 批次分组断言：恰好 3 批，结算后，批次号 1, 2, 3
    assert len(rec["changesets"]) == 3
    cs1, cs2, cs3 = rec["changesets"]
    assert cs1["changeset"] == 1 and cs1["phase"] == "结算后" and cs1["events"][0]["type"] == "变化记录"
    assert cs1["events"][0]["kind"] == "summon"
    assert cs1["events"][0]["t"] == 3
    assert cs1["events"][0]["subject"] == "1:7"
    assert cs2["changeset"] == 2 and cs2["phase"] == "结算后" and cs2["events"][0]["type"] == "状态出现"
    assert cs2["events"][0]["buff_id"] == 30098
    assert cs3["changeset"] == 3 and cs3["phase"] == "结算后" and cs3["events"][0]["type"] == "状态清除"
    assert cs3["events"][0]["buff_id"] == 200047
    assert cs3["events"][0]["subject"] == "队伍 1 玩家层"


def test_changeset_phase_order_and_interleaved_numbers():
    # 阶段排序断言：结算前（批次 5）必须排在结算后（批次 2）前面
    action = {
        "index": 2, "path": "$/br/fr/0/rl/1", "kind": "skill",
        "source": {"team_id": 0, "fighter_id": 10},
        "changes": [], "display_buffs": [],
        "targets": [{
            "path": "$/br/fr/0/rl/1/trl/0", "kind": "fighter", "team_id": 1, "fighter_id": 20,
            "raw": {"isse": True, "ishit": True, "isIm": False},
            "display_buffs": [
                {"field": "bd_bfs", "phase": "结算前", "role": "目标", "target_uid": "1:20",
                 "items": [{"raw": "1_401_5", "buff_id": 401, "changeset": 5, "display_type": 1,
                            "display_type_name": "出现", "display_type_known": True, "rest": ["5"]}]},
                {"field": "ad_bfs", "phase": "结算后", "role": "目标", "target_uid": "1:20",
                 "items": [{"raw": "0_401_2", "buff_id": 401, "changeset": 2, "display_type": 0,
                            "display_type_name": "清除", "display_type_known": True, "rest": ["2"]}]}
            ],
            "buffer_effects": []
        }]
    }
    res = protocol_diagnostics({"actions": [action]})
    rec = res["records"][0]
    assert len(rec["changesets"]) == 2
    assert rec["changesets"][0]["phase"] == "结算前" and rec["changesets"][0]["changeset"] == 5
    assert rec["changesets"][1]["phase"] == "结算后" and rec["changesets"][1]["changeset"] == 2


def test_dimensions_summary_outliers():
    from aoqi_sim.replay import _dimensions_summary
    # 9 个受击目标，其中 8 个命中受击，1 个 ishit=False（未命中）
    targets = []
    for i in range(1, 9):
        targets.append({
            "kind": "fighter", "team_id": 1, "fighter_id": i,
            "raw": {"isse": True, "ishit": True, "isIm": False}
        })
    targets.append({
        "kind": "fighter", "team_id": 1, "fighter_id": 9,
        "raw": {"isse": True, "ishit": False, "isIm": False}
    })
    rec = {"targets": targets}
    summary = _dimensions_summary(rec)
    assert summary["total"] == 9
    assert summary["counts"]["ishit"]["true"] == 8
    assert summary["counts"]["ishit"]["false"] == 1
    assert summary["majority"]["ishit"] is True
    assert len(summary["outliers"]) == 1
    assert summary["outliers"][0]["uid"] == "1:9"
    assert summary["outliers"][0]["ishit"] is False
    assert summary["outliers_more"] == 0



def test_old_inspection_is_remapped_from_raw_for_diagnostics(monkeypatch):
    # 研究目录里的旧检查结果缺批次号：诊断按原始 or/fr 重新映射，预测用的 actions 不动
    import aoqi_client.battle_report as br
    old = {"index": 1, "path": "$/fr/0/rl/0", "kind": "fighter_action",
           "source": {"team_id": 0, "fighter_id": 1}, "targets": [
               {"kind": "fighter", "team_id": 1, "fighter_id": 2, "raw": {},
                "display_buffs": [{"field": "ad_bfs", "items": [
                    {"raw": "1_30098_2", "display_type": 1, "buff_id": 30098}]}]}]}
    fresh = copy.deepcopy(old)
    fresh["source"]["buffer_effects"] = []
    fresh["targets"][0]["buffer_effects"] = []
    fresh["targets"][0]["display_buffs"][0]["phase"] = "结算后"
    fresh["targets"][0]["display_buffs"][0]["items"][0]["changeset"] = 2
    calls = []

    def fake_mapped(raw, path, diagnostics=None, skill_execute=None):
        calls.append(path)
        return [], [fresh]

    monkeypatch.setattr(br, "_mapped", fake_mapped)
    report = {"path": "$/br", "raw": {"or": {}, "fr": []}, "actions": [old]}
    res = protocol_diagnostics(report)
    assert calls == ["$/br"]
    cs = res["records"][0]["changesets"]
    assert [(g["phase"], g["changeset"]) for g in cs] == [("结算后", 2)]
    assert report["actions"][0] is old          # 原记录未被改写

    # 已是新映射时不重新映射；没有原始战报时照旧
    calls.clear()
    protocol_diagnostics({"raw": {"or": {}, "fr": []}, "actions": [fresh]})
    protocol_diagnostics({"actions": [old]})
    assert calls == []
