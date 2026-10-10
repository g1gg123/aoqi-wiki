# -*- coding: utf-8 -*-
"""C2/T08：重放的观察同步与预测分开（合成战报）。

观察同步只登记协议里的身份／技能／属性变化，不驱动引擎的变身钩子，也不增加任何一致项。
"""
from aoqi_client.protocol import normalize_change_record
from aoqi_sim.replay import CHECKS, replay, replay_text, summarize
from tests.sim.simbuild import make_input
from tests.sim.test_replay import battle, by_key, good_records, rec, units


def with_change(record, number, path=None, changeset=3):
    """给一条出手记录挂上一条变化记录（规范化字段走 protocol 的同一入口）。"""
    normalized = normalize_change_record(number)
    record["changes"] = [{"path": path or ("%s/cn/rl/0" % record["path"]),
                          "kind": normalized["kind"], "raw": number, "normalized": normalized}]
    return record


def identity_battle(extra_change=None, extra_record=1):
    records = good_records()
    number = {"t": 1, "o": 1, "changeset": 3, "cr": 7654, "cf": 7654, "cn": 107654,
              "cu": "207654", "scu": 307654, "ca": "24,25"}
    with_change(records[0], number)
    if extra_change is not None:
        with_change(records[extra_record], extra_change)
    return records


def test_t08_observation_sync_never_counts_towards_any_rate():
    result = replay(make_input(units()), battle(identity_battle()), {})
    check = by_key(result)["observation_sync"]
    assert (check["checked"], check["matched"]) == (0, 0)
    assert check["differences"] == []
    observed = result["observation_sync"]
    assert observed["prediction_supported"] is False
    assert observed["counts"] == {"transform": 1}
    assert len(observed["events"]) == 1
    entry = observed["events"][0]
    assert entry["record"] == 1 and entry["unit"] == "0:1"
    assert entry["timing"] == 1 and entry["timing_confirmed"] is True
    assert entry["path"].endswith("/cn/rl/0")
    assert "不计入一致率" in check["name"]
    # 其他模块的一致率不受影响
    assert by_key(result)["damage_single"]["checked"] == 3


def test_t08_observation_does_not_trigger_engine_morph_hooks():
    result = replay(make_input(units()), battle(identity_battle()), {})
    assert not [e for e in result["log"] if e.get("type") == "变身"]
    assert result["observation_sync"]["engine_morph_matched"] == 0
    assert result["observation_sync"]["unpredicted"] == 1        # 没有预测能力
    assert not any("没有可确认的时机" in d for d in result["diagnostics"])   # 时机是 o=1，已确认


def test_t08_repeated_observation_records_are_idempotent():
    """跨行动记录重复出现也保留；只对同一记录的重复载荷去重。"""
    number = {"t": 1, "o": 1, "changeset": 3, "cr": 7654}
    records = [rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [3], 1: [2]}),
               rec(2, (0, 1), 101, [((1, 2), 500, 999000)], turn=2, queues={0: [3], 1: []})]
    with_change(records[0], number)
    with_change(records[1], dict(number))                          # 同一单位、同一变化再来一次
    result = replay(make_input(units()), battle(records), {})
    events = result["observation_sync"]["events"]
    assert [e["record"] for e in events] == [1, 2]
    assert result["observation_sync"]["duplicate_skipped"] == 0


def test_t08_unknown_timing_is_recorded_as_unconfirmed():
    number = {"t": 1, "cr": 7654}                                  # 没有 o
    result = replay(make_input(units()), battle(identity_battle(number)), {})
    entry = result["observation_sync"]["events"][-1]
    assert entry["timing"] is None and entry["timing_confirmed"] is False
    assert "不默认成技能前" in entry["timing_note"]
    assert any("没有可确认的时机" in d for d in result["diagnostics"])
    assert by_key(result)["observation_sync"]["checked"] == 0


def test_t08_t6_only_records_the_attribute_change():
    number = {"t": 6, "o": 2, "ca": "26"}
    result = replay(make_input(units()), battle(identity_battle(number, extra_record=2)), {})
    kinds = result["observation_sync"]["counts"]
    assert kinds == {"transform": 1, "transform_attr": 1}
    attr = [e for e in result["observation_sync"]["events"] if e["type"] == 6][0]
    assert attr["race_type_ids"] == [26] and attr["race_id"] is None
    assert attr["timing_name"] == "技能后"
    assert attr["unit"] == "0:3"


def test_t08_engine_morph_event_is_reported_next_to_the_observation():
    """引擎自己产生过变身事件时（由机制触发），观察同步把它标出来做对照。"""
    from aoqi_sim.engine import Engine, MORPH_STATUS
    from aoqi_sim.status import Status

    data = make_input(units())
    engine = Engine(data, {}, handlers={}, scene_handlers={})
    engine.begin()
    engine.add_status("0:1", Status(MORPH_STATUS, "测试",
                                    params={"source": "1:2", "revert": None}), "测试")
    result = replay(make_input(units()), battle(identity_battle()), {},
                    handlers={})
    assert result["observation_sync"]["engine_morph_matched"] == 0     # 重放自己不提前注入状态


def test_t08_checks_include_the_observation_module_without_a_rate():
    keys = [key for key, _ in CHECKS]
    assert keys[-1] == "observation_sync"
    result = replay(make_input(units()), battle(good_records()), {})
    check = by_key(result)["observation_sync"]
    assert (check["checked"], check["matched"]) == (0, 0)
    text = replay_text(result)
    assert "观察同步（按战报同步的元数据，不计入一致率）" not in text      # 没有事件时不刷行
    observed = replay(make_input(units()), battle(identity_battle()), {})
    assert "观察同步（按战报同步的元数据，不计入一致率）" in replay_text(observed)


def test_t08_observation_is_stable_across_two_runs():
    first = replay(make_input(units()), battle(identity_battle()), {})["observation_sync"]
    second = replay(make_input(units()), battle(identity_battle()), {})["observation_sync"]
    assert first == second


# ---- D1 追加：观察事件带角色；协议诊断不改变汇总指标与 observation_sync ----

def test_d1_observation_events_carry_the_role_of_the_source_record():
    """带 subject 的观察按「来源 cn / 目标 tn」记角色；缺 subject 的旧结果写明主人怎么定的。"""
    records = identity_battle()
    records[0]["changes"][0]["subject"] = {"role": "来源", "role_field": "cn", "team_id": 0,
                                           "fighter_id": 1, "uid": "0:1"}
    result = replay(make_input(units()), battle(records), {})
    entry = result["observation_sync"]["events"][0]
    assert entry["role"] == "来源" and entry["role_field"] == "cn"
    assert entry["subject"]["uid"] == "0:1"
    assert entry["record"] == 1 and entry["path"].endswith("/cn/rl/0")
    assert entry["engine_morph"] is False and entry["timing_confirmed"] is True

    legacy = replay(make_input(units()), battle(identity_battle()), {})["observation_sync"]["events"][0]
    assert legacy["role"] == "来源" and "没有 subject" in legacy["subject_note"]


def test_d1_protocol_diagnostics_do_not_touch_the_summary_metrics():
    records = identity_battle()
    records[0]["raw"]["ses"] = 1
    records[0]["execute_code"] = 1
    report = battle(records)
    report["skill_execute_table"] = {"1": {"name": "正常执行示例", "effect_id": 3, "type": 1}}
    with_diag = replay(make_input(units()), report, {})
    without = replay(make_input(units()), battle(identity_battle()), {})

    assert with_diag["protocol_diagnostics"]["empty"] is False
    assert with_diag["protocol_diagnostics"]["prediction_supported"] is False
    assert summarize([with_diag])["checks"] == summarize([without])["checks"]
    assert with_diag["log"] == without["log"]
    check = by_key(with_diag)["observation_sync"]
    assert (check["checked"], check["matched"]) == (0, 0)
    assert "不计入预测一致率" in with_diag["protocol_diagnostics"]["observation_label"]
    text = replay_text(with_diag)
    assert "协议诊断（战报观察，不计入预测一致率）" in text
