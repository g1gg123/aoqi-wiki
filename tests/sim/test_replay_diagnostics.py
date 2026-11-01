# -*- coding: utf-8 -*-
"""D1/D2（U15、U16）：重放的结构化协议诊断与预测分开。

结构化诊断（`protocol_diagnostics`）只描述战报观察：ses 解释、状态显示串、身份变化 before/after。
它不写进 `log`（九宫格与 foldState 不会把它当成引擎预测状态），也不计入任何一致率。
"""
import copy
import json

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
    fresh["source"]["attack"] = None
    fresh["targets"][0]["buffer_effects"] = []
    fresh["targets"][0]["attack"] = None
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

    # 审查修正 1：只有 buffer_effects、没有 attack 的旧动作会走重映射
    old_with_effects_only = copy.deepcopy(old)
    old_with_effects_only["source"]["buffer_effects"] = []
    old_with_effects_only["targets"][0]["buffer_effects"] = []
    calls.clear()
    protocol_diagnostics({"path": "$/br", "raw": {"or": {}, "fr": []}, "actions": [old_with_effects_only]})
    assert calls == ["$/br"]


def test_record_attack_structure_and_bystanders():
    from aoqi_sim.replay import protocol_diagnostics
    # 构造合成 #48 记录
    targets = [
        # 目标 1：受击，1 段被盾吸收
        {"path": "$/trl/0", "kind": "fighter", "team_id": 1, "fighter_id": 1,
         "effect": True, "hit": True, "critical": False, "block": False, "immunity": False, "counter": False,
         "reported_hp": 3976840, "reported_vigour": 0,
         "attack": {"segments": [{"hp": 0, "shield": -2586830, "vigour": None}], "counter": [],
                    "final_hp": 3976840, "final_vigour": 0, "notes": []}},
        # 目标 2：受击，2 段扣血与盾
        {"path": "$/trl/1", "kind": "fighter", "team_id": 1, "fighter_id": 2,
         "effect": True, "hit": True, "critical": False, "block": False, "immunity": False, "counter": False,
         "reported_hp": 1933775, "reported_vigour": 0,
         "attack": {"segments": [{"hp": 0, "shield": -2458577, "vigour": None},
                                 {"hp": -2041247, "shield": -447689, "vigour": None}], "counter": [],
                    "final_hp": 1933775, "final_vigour": 0, "notes": []}},
    ]
    # 6 个旁观者
    for i in range(3, 9):
        targets.append({"path": "$/trl/%d" % i, "kind": "fighter", "team_id": 1, "fighter_id": i,
                        "effect": False, "hit": False, "attack": None})

    action = {
        "index": 48, "kind": "skill",
        "source": {"team_id": 0, "fighter_id": 3384, "reported_hp": 2552197, "reported_vigour": 0,
                   "attack": {"segments": [{"hp": None, "shield": None, "vigour": -130}]}},
        "targets": targets, "changes": [], "display_buffs": []
    }
    diag = protocol_diagnostics({"actions": [action]})
    rec = diag["records"][0]
    att = rec["attack"]
    assert att is not None
    assert att["actor"] == "0:3384"
    assert att["actor_vigour"] == [-130]
    assert att["actor_final"] == {"hp": 2552197, "vigour": 0}
    assert len(att["targets"]) == 2
    assert att["bystanders"] == 6
    t2 = att["targets"][1]
    assert t2["uid"] == "1:2"
    assert t2["total_hp"] == -2041247
    assert t2["total_shield"] == -2906266
    assert t2["final_hp"] == 1933775
    assert t2["killed"] is False
    assert rec["has_diagnostics"] is True


def test_locate_hint_and_report_record():
    from aoqi_sim.replay import protocol_diagnostics, replay
    from tests.sim.test_replay import battle, rec, units
    from tests.sim.simbuild import make_input

    battle_rep = {
        "raw": {
            "or": {
                "team": [
                    {"id": 0, "players": [{"ppbf": {"pbid": 220486, "mp": 14, "cp": 0}}]},
                    {"id": 1, "players": []}
                ]
            }
        },
        "actions": [
            {
                "index": 1, "kind": "representer_event", "execute_buffer_id": 220486,
                "source": {"team_id": 0, "fighter_id": None, "buffer_effects": [], "attack": None},
                "changes": [{"raw": {"t": 4, "isse": True, "proa": 0, "prob": 21}}],
                "targets": []
            },
            {
                "index": 2, "kind": "representer_event", "execute_buffer_id": 200076,
                "source": {"team_id": 1, "fighter_id": None, "buffer_effects": [], "attack": None},
                "changes": [], "targets": []
            },
            {
                "index": 3, "kind": "skill",
                "source": {"team_id": 0, "fighter_id": 1, "buffer_effects": [], "attack": None},
                "changes": [], "targets": []
            }
        ]
    }
    diag = protocol_diagnostics(battle_rep)
    records = diag["records"]
    assert records[0]["locate_hint"] == "psychic_deferred"
    assert records[1]["locate_hint"] == "sync_only"
    assert records[2]["locate_hint"] is None

    # 测试通灵执行时打上 report_record，且不修改原有 record
    from tests.sim.simbuild import make_unit
    owner = make_unit(0, 1, 0, name="通灵主", max_hp=1000, hp=1000, vigour=50, speed=100,
                      psychic={"skill_id": 220481, "spec": {
                          "rules": [], "trigger": {"kind": "threshold", "n": 1},
                          "effect": {"clear": [], "shield": {"rate": 0.5, "base": "base_hp"},
                                     "revive": {"rate": 0.2, "base": "base_hp"}}}})
    foe = make_unit(1, 2, 0, name="敌", max_hp=10 ** 7, hp=10 ** 7, vigour=50, speed=90)
    death = rec(1, (1, 2), 102, [((0, 1), 1000, 0)], turn=1, queues={0: [1], 1: []})
    psychic_act = {"index": 2, "path": "$/fr/0/rl/2", "kind": "representer_event",
                   "execute_buffer_id": 220481, "source": {"team_id": 0, "fighter_id": 1},
                   "targets": [{"kind": "fighter", "team_id": 0, "fighter_id": 1,
                                "raw": {"tn": {"ahp": 680014, "ashp": 0}}}],
                   "changes": [{"path": "$/cn/rl/0", "kind": "buff_state_change",
                                "raw": {"t": 4, "prob": 6, "proa": 0, "isse": True}}], "raw": {}}
    extra = rec(3, (0, 1), 101, turn=2, regular=False, hits=[((1, 2), 1, 10 ** 7)], queues={0: [1], 1: []})
    rep = battle([death, psychic_act, extra])
    rep["raw"] = {"or": {"team": [
        {"id": 0, "players": [{"ppbf": {"pbid": 220481, "mp": 14, "cp": 6}, "cts": []}]},
        {"id": 1, "players": [{"cts": []}]}
    ]}}
    scene = make_input([owner, foe], resources={"0": {"闪避灵力": {"value": 1000}}, "1": {}})
    out = replay(scene, rep, {})
    # 查找复生事件：它是通灵触发时由 apply_reported_psychics 产生的
    revived = next(e for e in out["log"] if e.get("type") == "复生" and e.get("unit") == "0:1")
    assert revived.get("report_record") == 2


def test_diag_records_carry_turn_fields():
    """批 4：诊断记录带完整回合字段 round/player_round/regular（只读展示用，不参与预测）。"""
    from aoqi_sim.replay import protocol_diagnostics
    battle_rep = {
        "actions": [
            {"index": 1, "kind": "representer_event", "execute_buffer_id": 200047,
             "source": {"team_id": 0, "fighter_id": None, "buffer_effects": [], "attack": None},
             "changes": [], "targets": [],
             "reported_round_number": 1, "reported_player_round_number": None,
             "from_normal_queue": None},
            {"index": 2, "kind": "skill",
             "source": {"team_id": 0, "fighter_id": 1, "buffer_effects": [], "attack": None},
             "changes": [], "targets": [],
             "reported_round_number": 1, "reported_player_round_number": 1, "from_normal_queue": True},
            {"index": 3, "kind": "skill",
             "source": {"team_id": 0, "fighter_id": 1, "buffer_effects": [], "attack": None},
             "changes": [], "targets": [],
             "reported_round_number": 1, "reported_player_round_number": 1, "from_normal_queue": False},
            {"index": 4, "kind": "skill",
             "source": {"team_id": 1, "fighter_id": 2, "buffer_effects": [], "attack": None},
             "changes": [], "targets": [],
             "reported_round_number": 1, "reported_player_round_number": 1, "from_normal_queue": True},
        ]
    }
    diag = protocol_diagnostics(battle_rep)
    records = diag["records"]
    assert [r["kind"] for r in records] == ["representer_event", "skill", "skill", "skill"]
    assert records[0]["regular"] is None and records[0]["player_round"] is None
    assert records[0]["round"] == 1
    assert records[1]["regular"] is True and records[1]["player_round"] == 1 and records[1]["round"] == 1
    assert records[2]["regular"] is False
    assert records[3]["round"] == 1 and records[3]["player_round"] == 1

    # 战报没给 csn/pr 时照实写 None，不猜
    plain = protocol_diagnostics({"actions": [{"index": 1, "kind": "skill",
                                               "source": {"team_id": 0, "fighter_id": 1},
                                               "changes": [], "targets": []}]})
    assert plain["records"][0]["round"] is None
    assert plain["records"][0]["player_round"] is None
    assert plain["records"][0]["regular"] is None


def test_t4_event_fields_and_capped():
    from aoqi_sim.replay import protocol_diagnostics
    battle_rep = {
        "actions": [
            {
                "index": 1, "kind": "representer_event",
                "source": {"team_id": 0, "fighter_id": None, "buffer_effects": [], "attack": None},
                "changes": [
                    {
                        "path": "$/fr/0/rl/0/cn/rl/0", "kind": "buff_state_change",
                        "subject": {"role": "来源", "role_field": "cn", "team_id": 0, "fighter_id": None},
                        "raw": {"t": 4, "pbid": 220486, "prob": 5, "proa": 14, "vc": 9, "mp": 14, "isse": False, "o": 2, "changeset": 1}
                    }
                ],
                "targets": []
            },
            {
                "index": 2, "kind": "representer_event",
                "source": {"team_id": 0, "fighter_id": None, "buffer_effects": [], "attack": None},
                "changes": [
                    {
                        "path": "$/fr/0/rl/1/cn/rl/0", "kind": "buff_state_change",
                        "subject": {"role": "来源", "role_field": "cn", "team_id": 0, "fighter_id": None},
                        "raw": {"t": 4, "pbid": 220486, "prob": 18, "proa": 0, "vc": -18, "mp": 14, "isse": True, "o": 2, "changeset": 2}
                    }
                ],
                "targets": []
            },
            {
                "index": 3, "kind": "representer_event",
                "source": {"team_id": 1, "fighter_id": None, "buffer_effects": [], "attack": None},
                "changes": [
                    {
                        "path": "$/fr/0/rl/2/cn/rl/0", "kind": "buff_state_change",
                        "subject": {"role": "来源", "role_field": "cn", "team_id": 1, "fighter_id": None},
                        "raw": {"t": 4, "pbid": 220486, "prob": 10, "proa": 14, "vc": 4, "mp": 14, "isse": False, "o": 2, "changeset": 1}
                    }
                ],
                "targets": []
            }
        ]
    }
    diag = protocol_diagnostics(battle_rep)
    r1_ev = diag["records"][0]["changesets"][0]["events"][0]
    assert r1_ev["t"] == 4
    assert r1_ev["buff_id"] == 220486
    assert r1_ev["old"] == 5
    assert r1_ev["new"] == 14
    assert r1_ev["delta"] == 9
    assert r1_ev["max"] == 14
    assert r1_ev["consumed"] is False
    assert r1_ev["team_id"] == 0
    # 本条 new == max (14)，同队下一条 prob (18) > max (14)，所以 capped 为 True
    assert r1_ev["capped"] is True

    r2_ev = diag["records"][1]["changesets"][0]["events"][0]
    assert r2_ev["consumed"] is True
    assert r2_ev["capped"] is False

    r3_ev = diag["records"][2]["changesets"][0]["events"][0]
    assert r3_ev["team_id"] == 1
    # 队 1 之后没有下一条，所以 capped 为 False
    assert r3_ev["capped"] is False


# ---- T3（A 档实施）：对照官方战斗 SWF 源码的低风险优化 -------------------------------
# 依据 docs/research/2026-11-01-重放器优化差距清单.md 第 6 节；官方源码前缀见
# docs/research/2026-11-01-战斗SWF源码索引.md（I: = interfaces，B: = battle，X: = battleconfig 内嵌 XML）。

def test_a1_cli_skill_execute_swf_makes_ses_readable(tmp_path):
    """A1 官方证据：`B:battle/fighter/BattleFighter.as:137-143` 用 SkillExecuteXML 的 type 判「技能受限」。

    表早就读成 `src["skill_execute"]`（sources.py），但 `battle_sim_main replay` 没有通道把它传给
    `replay()`，41 场回归 `ses_known` 全为 0。这里用合成的配置 SWF 走一遍真实 CLI。
    """
    from tests.client.build import binary_data, make_swf, symbol_class
    from aoqi_client.extract import SKILL_DESC_XML, SKILL_EXECUTE_XML
    import battle_sim_main
    execute = ('<r><s code="01" nm="正常执行示例" eid="003" type="1"/>'
               '<s code="-1" nm="技能受限，不能发出" eid="000" type="2"/></r>').encode()
    swf_path = tmp_path / "battleconfig.swf"
    swf_path.write_bytes(make_swf([binary_data(1, b'<r><s id="1" skillBaseType="normal"/></r>'),
                                   binary_data(2, execute),
                                   symbol_class([(1, SKILL_DESC_XML), (2, SKILL_EXECUTE_XML)])]))
    input_path, inspection_path = tmp_path / "input.json", tmp_path / "inspection.json"
    input_path.write_text(json.dumps(make_input(units())), encoding="utf-8")
    inspection_path.write_text(json.dumps({"status": "found", "capture_complete": True,
                                          "battles": [protocol_battle(ses=-1, table=False)]}),
                              encoding="utf-8")
    out_dir = tmp_path / "replay-out"

    code = battle_sim_main.main(["replay", "--input", str(input_path),
                                 "--inspection", str(inspection_path),
                                 "--plugins", str(tmp_path / "plugins"),   # 空插件目录，避免读真实插件
                                 "--skill-execute", str(swf_path), "--out", str(out_dir)])

    assert code == 0
    replay_json = json.loads((out_dir / "replay.json").read_text(encoding="utf-8"))
    diagnostics = replay_json["protocol_diagnostics"]
    assert diagnostics["counts"]["ses_present"] == 1
    assert diagnostics["counts"]["ses_known"] == 1
    assert diagnostics["counts"]["ses_missing_table"] == 0
    assert "缺少 SkillExecuteXML 小表" not in diagnostics["skill_execute_source"]
    explanation = diagnostics["records"][0]["skill_execute"]
    assert explanation["name"] == "技能受限，不能发出" and explanation["type"] == 2
    assert explanation["type_name"] == "技能受限（不能发出）"

    # 不给 --skill-execute 时行为不变：仍然只有原码
    out_plain = tmp_path / "replay-plain"
    assert battle_sim_main.main(["replay", "--input", str(input_path),
                                 "--inspection", str(inspection_path),
                                 "--plugins", str(tmp_path / "plugins"), "--out", str(out_plain)]) == 0
    plain = json.loads((out_plain / "replay.json").read_text(encoding="utf-8"))["protocol_diagnostics"]
    assert plain["counts"]["ses_known"] == 0 and plain["counts"]["ses_missing_table"] == 1
    assert "缺少 SkillExecuteXML 小表" in plain["skill_execute_source"]


def test_a1_skill_execute_table_reader_reports_missing_file_without_raising(tmp_path):
    """A1：读不到配置 SWF 时只警告（与 battle_report_main 同口径），ses 继续只保留原码。"""
    from battle_sim_main import _skill_execute_table
    assert _skill_execute_table(None) == (None, None)
    table, note = _skill_execute_table(str(tmp_path / "没有这个文件.swf"))
    assert table is None and "只保留原码" in note


def test_a2_judgement_dimensions_count_only_fighter_targets():
    """A2 官方证据：`I:battle/data/RoundResult.as:76-86`（trl[] 与 prl[] 两套数组）、
    `I:battle/data/SkillResult.as:38`（tci 为空走代表角色常量，玩家层没有受击/命中/免疫语义）。

    1 个精灵目标 + 1 个玩家层目标时：分母只算精灵，玩家层单列，uid 不再拼 0:None。
    """
    from aoqi_sim.replay import _dimensions, _dimensions_summary
    record = {
        "targets": [
            {"kind": "fighter", "team_id": 1, "fighter_id": 2,
             "raw": {"isse": True, "ishit": True, "isIm": False}},
            {"kind": "representer", "team_id": 0, "fighter_id": None,
             "raw": {"tn": {"prob": 5, "proa": 14}}},
        ],
        "execute_code": 1,
    }
    summary = _dimensions_summary(record)
    assert summary["total"] == 1                      # 玩家层不计入分母
    assert summary["counts"]["isse"] == {"true": 1, "false": 0, "unobserved": 0}
    assert summary["majority"] == {"isse": True, "ishit": True, "isIm": False}
    assert summary["outliers"] == []                  # 没有假离群
    assert summary["representer_total"] == 1
    assert "玩家层" in summary["note"] and "RoundResult.as:76-86" in summary["note"]

    dims = _dimensions(record)["targets"]
    assert dims[0]["uid"] == "1:2"
    assert dims[1]["uid"] == "队伍 0 玩家层"           # 旧实现在这里是 0:None
    assert dims[1]["kind"] == "representer"


def test_a2_only_player_layer_targets_give_no_majority():
    """A2：只有玩家层目标时不给「多数派」结论（三项计数都是 0，取任何一个都是臆断）。"""
    from aoqi_sim.replay import _dimensions_summary
    record = {"targets": [{"kind": "representer", "team_id": 1, "fighter_id": None, "raw": {}}]}
    summary = _dimensions_summary(record)
    assert summary["total"] == 0 and summary["representer_total"] == 1
    assert summary["majority"] == {"isse": None, "ishit": None, "isIm": None}
    assert summary["outliers"] == []
    assert summary["note"].startswith("判定维度只统计精灵目标")


def test_a2_fighter_target_missing_fighter_id_stays_a_fighter_target():
    """审查反例：`kind == "fighter"` 却缺 `fighter_id` 的目标是残缺的精灵目标，不是玩家层。

    `aoqi_client/battle_report.py` 对缺 `tci` 的目标本来就有诊断（「客户端按 int.MAX_VALUE 处理」），
    这类目标必须留在判定分母里，也不能被标成「队伍 N 玩家层」（否则会被静默剔除）。
    """
    from aoqi_sim.replay import _dimensions, _dimensions_summary
    record = {
        "targets": [
            {"kind": "fighter", "team_id": 1, "fighter_id": None,
             "raw": {"isse": True, "ishit": False, "isIm": False}},
            {"kind": "representer", "team_id": 0, "fighter_id": None, "raw": {}},
        ],
        "execute_code": 1,
    }
    summary = _dimensions_summary(record)
    assert summary["total"] == 1                      # 残缺的精灵目标仍计入分母
    assert summary["representer_total"] == 1          # 只有 kind=representer 才算玩家层
    assert summary["counts"]["ishit"] == {"true": 0, "false": 1, "unobserved": 0}

    dims = _dimensions(record)["targets"]
    assert dims[0]["uid"] == "队伍 1 目标（缺 fighter_id）"
    assert "玩家层" not in dims[0]["uid"]
    assert dims[1]["uid"] == "队伍 0 玩家层"


def test_a2_legacy_target_without_kind_falls_back_to_the_old_criterion():
    """审查反例：真旧产物没有 `kind` 字段时才回退旧判据「缺 fighter_id 且带队伍号」。"""
    from aoqi_sim.replay import _dimensions, _dimensions_summary
    record = {
        "targets": [
            {"team_id": 1, "fighter_id": None, "raw": {}},                  # 旧判据：玩家层
            {"team_id": 1, "fighter_id": 2,
             "raw": {"isse": True, "ishit": True, "isIm": False}},          # 旧判据：精灵
        ],
        "execute_code": None,
    }
    summary = _dimensions_summary(record)
    assert summary["total"] == 1 and summary["representer_total"] == 1
    dims = _dimensions(record)["targets"]
    assert dims[0]["uid"] == "队伍 1 玩家层"
    assert dims[1]["uid"] == "1:2"


def test_target_subject_label_is_shared_with_dimensions_batch_list():
    """t8 M2：批次列表（`_collect_record_changesets`）与判定维度必须用同一套目标叫法。

    `kind=fighter` 却缺 `fighter_id` 的目标在两处都要叫「队伍 N 目标（缺 fighter_id）」，
    既不能一处叫玩家层、一处叫目标，也不能被算进 `representer_total`。
    """
    from aoqi_sim.replay import _collect_record_changesets, _dimensions, _dimensions_summary
    record = {
        "index": 1, "path": "$/fr/0/rl/0", "kind": "skill",
        "execute_code": 1,
        "targets": [{
            "kind": "fighter", "team_id": 1, "fighter_id": None, "raw": {},
            "display_buffs": [{"field": "ad_bfs", "phase": "结算后", "items": [
                {"raw": "1_30098_2", "display_type": 1, "buff_id": 30098, "changeset": 2}]}],
            "buffer_effects": [{"phase": "结算后", "kind": "状态数值", "buff_id": 30098,
                                "value": 1, "changeset": 2, "raw": "30098_1_2"}],
        }],
    }
    groups, unbatched, _notes = _collect_record_changesets(record)
    subjects = {ev["subject"] for group in groups for ev in group["events"]}
    subjects |= {ev["subject"] for ev in unbatched}
    assert subjects == {"队伍 1 目标（缺 fighter_id）"}

    dims = _dimensions(record)["targets"]
    assert [t["uid"] for t in dims] == ["队伍 1 目标（缺 fighter_id）"]
    summary = _dimensions_summary(record)
    assert summary["total"] == 1 and summary["representer_total"] == 0


def test_change_record_subject_keeps_the_documented_old_heuristic():
    """t8 L1：变化记录的主体 dict 没有 `kind` 字段，只能沿用「缺 fighter_id 就当玩家层」的旧启发式。

    这条把行为钉住：`_subject()` 不写 kind，所以批次列表里变化记录的主体仍按旧判据显示，
    与 `targets[]` 容器（带 kind）是**有意**不同——真要分开得先在映射层补 kind。
    """
    from aoqi_sim.replay import _collect_record_changesets
    record = {
        "index": 1, "path": "$/fr/0/rl/0", "kind": "skill", "targets": [],
        "changes": [
            # 主体：缺 fighter_id 且带队伍号 → 旧启发式当玩家层
            {"path": "$/fr/0/rl/0/cn/rl/0", "kind": "buff_state_change",
             "raw": {"t": 4, "changeset": 1},
             "normalized": {"changeset": 1, "timing": 2},
             "subject": {"role": "目标", "role_field": "tn", "team_id": 1, "fighter_id": None,
                         "player_id": None, "uid": None}},
            # 主体：uid 现成 → 直接用 uid
            {"path": "$/fr/0/rl/0/cn/rl/1", "kind": "value_update",
             "raw": {"t": 6, "changeset": 2},
             "normalized": {"changeset": 2, "timing": 2},
             "subject": {"role": "来源", "role_field": "cn", "team_id": 0, "fighter_id": 1,
                         "player_id": None, "uid": "0:1"}},
        ],
    }
    groups, _unbatched, _notes = _collect_record_changesets(record)
    subjects = {ev["subject"] for group in groups for ev in group["events"]}
    assert subjects == {"队伍 1 玩家层", "0:1"}


def test_a3_first_side_observation_reports_sp_without_touching_the_check():
    """A3 官方证据：`I:battle/data/PlayerInfo.as:31-33,59-68` 定义玩家层 sp，但 battle SWF 里
    没有任何 sp 使用点 → 「sp 高者先手」是推断（索引 U13）。所以只加观察字段，判定仍看引擎队列。
    """
    records = [rec(1, (0, 1), 101, [((1, 2), 500, 999500)], rnd=1, turn=1, queues={0: [3], 1: [2]}),
               rec(2, (1, 2), 102, [((0, 1), 500, 500)], rnd=1, turn=1, queues={0: [3], 1: []}),
               rec(3, (0, 3), 103, [((1, 2), 500, 999000)], rnd=2, turn=2, queues={0: [], 1: []})]
    result = replay(make_input(units()), battle(records), {})
    checks = by_key(result)
    observed = result["first_side_observations"]
    assert observed["totals"] == {"0": 200, "1": 100} and observed["top"] == 0 and observed["tie"] is False
    assert observed["comparable"] == 2 and observed["consistent"] == 2
    assert "U13" in observed["note"] and "不参与先手判定" in observed["note"]
    # 逐大回合明细：大回合 1、2 的首条技能记录都是队伍 0
    assert [item["round"] for item in observed["rounds"]] == [1, 2]
    assert all(item["report_team"] == 0 and item["consistent"] is True for item in observed["rounds"])
    # 先手方 check 的判定口径不变（仍用引擎队列）：两个大回合都检验了
    assert checks["first_side"]["checked"] == 2
    assert not checks["first_side"]["differences"]


def test_a3_sp_observation_never_guesses_on_tie_or_missing():
    """A3：sp 平手或缺值时不给顶队，也不臆断「谁先手」。"""
    from aoqi_sim.replay import _sp_observation
    tie = _sp_observation([{"team_id": 0, "sp": 100}, {"team_id": 1, "sp": 100}])
    assert tie["top"] is None and tie["tie"] is True and tie["totals"] == {"0": 100, "1": 100}
    missing = _sp_observation([{"team_id": 0, "sp": None}, {"team_id": 1, "sp": 100}])
    assert missing["top"] is None and missing["tie"] is False and missing["missing"] == [0]
    non_boolean = _sp_observation([{"team_id": 0, "sp": True}, {"team_id": 1, "sp": 100}])
    assert non_boolean["missing"] == [0] and non_boolean["top"] is None
    assert _sp_observation(None)["sp"] == [] and _sp_observation([])["totals"] == {}


def test_a3_sp_observation_accumulates_any_team_id_like_sp_first():
    """t13 low#3：`_sp_observation` 的累加口径与 `_sp_first` 一致（任意队伍号，不写死 0/1）。

    以前只累加 team 0/1，非常规队伍号（例如 2/3）会被静默丢掉：`totals` 空、`top` 给不出，
    但 `_sp_first`（同一份 `team_speeds`）能给结论——两者对同一份数据说法不一致。
    """
    from aoqi_sim.replay import _sp_first, _sp_observation
    odd = [{"team_id": 2, "sp": 300}, {"team_id": 3, "sp": 100}]
    assert _sp_first(odd) == 2                       # 判定口径（引擎队列之外的旧帮手）
    observed = _sp_observation(odd)
    assert observed["totals"] == {"2": 300, "3": 100}
    assert observed["top"] == 2 and observed["tie"] is False
    assert observed["missing"] == []

    # 多玩家同队照旧求和；缺值队伍进 missing（按队号去重）
    summed = _sp_observation([{"team_id": 2, "sp": 100}, {"team_id": 2, "sp": 200},
                              {"team_id": 3, "sp": None}, {"team_id": 3, "sp": None}])
    assert summed["totals"] == {"2": 300} and summed["missing"] == [3] and summed["top"] is None

    # 三队并列时与 `_sp_first` 一样不给结论（必须恰好两队且不并列）
    three = _sp_observation([{"team_id": 2, "sp": 300}, {"team_id": 3, "sp": 100},
                             {"team_id": 4, "sp": 50}])
    assert len(three["totals"]) == 3 and three["top"] is None and three["tie"] is False
    assert _sp_first([{"team_id": 2, "sp": 300}, {"team_id": 3, "sp": 100},
                      {"team_id": 4, "sp": 50}]) is None


def test_a3_sp_observation_does_not_change_first_side_check():
    """t13 low#3：观察字段扩到任意队伍号后，`first_side` 的判据与数字必须一行不变。"""
    records = [rec(1, (0, 1), 101, [((1, 2), 500, 999500)], rnd=1, turn=1, queues={0: [3], 1: [2]}),
               rec(2, (1, 2), 102, [((0, 1), 500, 500)], rnd=1, turn=1, queues={0: [3], 1: []})]
    standard = battle(records)
    unusual = battle(records)
    unusual["team_speeds"] = [{"team_id": 2, "sp": 100}, {"team_id": 3, "sp": 200}]

    result_standard = replay(make_input(units()), standard, {})
    result_unusual = replay(make_input(units()), unusual, {})
    check_standard = by_key(result_standard)["first_side"]
    check_unusual = by_key(result_unusual)["first_side"]
    assert (check_standard["checked"], check_standard["matched"]) == \
        (check_unusual["checked"], check_unusual["matched"])
    # 观察字段自己认得这两个非常规队号（以前会当成「没有 sp」）
    assert result_unusual["first_side_observations"]["totals"] == {"2": 100, "3": 200}
    assert result_unusual["first_side_observations"]["top"] == 3


def test_a4_protocol_fields_explains_dead_ashp_field_with_this_battle_counts():
    """A4 官方证据：`I:battle/data/SkillNumResult.as:163` 把 ashp 存进 _nFinalSp，
    但全库没有 finalSp 读取点（只有 :618 的 finalHp/finalPower）→ ashp 是死字段，不是灵盾余额。
    """
    from aoqi_sim.replay import protocol_diagnostics
    record = rec(1, (0, 1), 101, [((1, 2), 500, 999500)])
    record["raw"]["cn"]["ashp"] = 0
    record["targets"][0]["raw"]["tn"]["ashp"] = 7
    second = rec(2, (1, 2), 102, [((0, 1), 500, 999500)])
    second["raw"]["cn"]["ashp"] = 0

    diagnostics = protocol_diagnostics(battle([record, second]))
    counts = diagnostics["counts"]
    assert counts["ashp_present"] == 3 and counts["ashp_nonzero"] == 1
    fields = {item["key"]: item for item in diagnostics["protocol_fields"]}
    assert {"ashp", "pr", "display_changeset", "fbs", "orrt", "si", "counter", "shield"} <= set(fields)
    assert fields["ashp"]["count"] == 3 and fields["ashp"]["nonzero"] == 1
    assert "死字段" in fields["ashp"]["name"] and "SkillNumResult.as:163" in fields["ashp"]["text"]
    # t13：同步层已不再用 ashp 覆盖引擎灵盾，文案必须写清（而不是继续写「只标注」）
    assert "同步层已不使用它" in fields["ashp"]["text"]
    assert "ashp与灵盾同步-影响面实测" in fields["ashp"]["text"]
    assert fields["pr"]["status"] == "已确认" and fields["si"]["status"] == "推断"


def test_a4_unclassified_orrt_value_is_recorded_with_official_semantics():
    """A4 官方证据：`I:battle/data/RoundResult.as:52-59` —— orrt == 1 或缺失走普通记录，
    其余任何值都走代表记录；本实现只认 2，所以只把原值写进诊断，不改 kind 判定。
    """
    from aoqi_sim.replay import protocol_diagnostics
    record = rec(1, (0, 1), 101, [((1, 2), 500, 999500)])
    record["kind"] = "unclassified"
    record["raw"]["orrt"] = 3
    diagnostics = protocol_diagnostics(battle([record]))
    assert diagnostics["counts"]["records_unclassified"] == 1
    assert diagnostics["records"][0]["orrt_raw"] == 3
    orrt_note = [item for item in diagnostics["protocol_fields"] if item["key"] == "orrt"][0]
    assert "其余任何值都走代表记录" in orrt_note["text"] and "unclassified 记录 1 条" in orrt_note["text"]
    # 普通技能记录不带 orrt_raw（避免每行都塞一个无用字段）
    assert protocol_diagnostics(battle(good_records()))["records"][0]["orrt_raw"] is None


def test_a5_fbs_absence_means_extra_action_and_presence_is_recorded():
    """A5 官方证据：`I:battle/data/RoundResult.as:44,120-123` —— 默认 `_bIsFromNormalQueue = false`，
    只有 `hasOwnProperty("fbs")` 时才覆盖 → 不写 fbs 就是额外出手（判定方向已正确，这里只显式化）。
    """
    from aoqi_sim.replay import protocol_diagnostics
    explicit = rec(1, (0, 1), 101, [((1, 2), 500, 999500)], regular=True)
    explicit["raw"]["fbs"] = True
    implicit = rec(2, (1, 2), 102, [((0, 1), 500, 999500)], regular=False)
    implicit["raw"].pop("fbs", None)                  # 官方写法：干脆不写 fbs
    battles = battle([explicit, implicit])

    diagnostics = protocol_diagnostics(battles)
    first, second = diagnostics["records"]
    assert first["regular"] is True and first["fbs_present"] is True and first["fbs_raw"] is True
    assert second["regular"] is False and second["fbs_present"] is False and second["fbs_raw"] is None
    # 判定不变：regular 仍等价于「fbs is True」，fbs_present / fbs_raw 只进诊断
    assert first["regular"] is (first["fbs_raw"] is True)
    assert second["regular"] is (second["fbs_raw"] is True)
    # 非布尔 fbs：判定仍按 is True 走「额外出手」，原值照录
    odd = rec(3, (0, 1), 101, [((1, 2), 500, 999500)], regular=False)
    odd["raw"]["fbs"] = 1
    odd_entry = protocol_diagnostics(battle([odd]))["records"][0]
    assert odd_entry["fbs_present"] is True and odd_entry["fbs_raw"] == 1
    assert odd_entry["regular"] is False


def test_a5_fbs_fields_prefer_the_mapped_values_over_raw():
    """审查补测：检查结果里已经带 `fbs_present`/`fbs_raw` 时，直接用映射层的值。

    映射层（`aoqi_client/battle_report.py`）已经把「有没有写」算好了；重放只读它，不再按 raw 重算，
    否则映射层将来把判定换掉时两边会打架。raw 与映射值不一致时以映射值为准（诊断只做观察）。
    """
    from aoqi_sim.replay import _fbs_fields, protocol_diagnostics
    record = rec(1, (0, 1), 101, [((1, 2), 500, 999500)], regular=False)
    record["raw"]["fbs"] = True                     # raw 说「写了 true」
    record["fbs_present"] = True                    # 映射层说「写了 false」——以它为准
    record["fbs_raw"] = False
    assert _fbs_fields(record, record["raw"]) == (True, False)
    entry = protocol_diagnostics(battle([record]))["records"][0]
    assert entry["fbs_present"] is True and entry["fbs_raw"] is False
    assert entry["regular"] is False                # regular 仍是映射层的 from_normal_queue

    # 代表记录（带 kind 但非 skill）不落这两个字段，即使 raw 里意外出现 fbs
    representer = {"index": 2, "path": "$/fr/0/rl/2", "kind": "representer_event",
                   "source": {"team_id": 0}, "targets": [], "raw": {"fbs": True}}
    present, raw_value = _fbs_fields(representer, representer["raw"])
    assert present is None and raw_value is None

