from aoqi_sim.compare import compare, injected_judgements, regular_sequence, report_actions
from aoqi_sim.engine import Engine
from aoqi_sim.rules.judge import Judge
from tests.sim.simbuild import make_input, make_unit


def act(index, actor, skill, target, value, rn=1, prn=1, critical=False, block=False, regular=True):
    return {"index": index, "kind": "skill", "skill_id": skill, "reported_round_number": rn,
            "reported_player_round_number": prn, "from_normal_queue": regular,
            "source": {"team_id": actor[0], "fighter_id": actor[1]},
            "targets": [{"team_id": target[0], "fighter_id": target[1], "critical": critical, "block": block,
                         "raw": {"tn": {"att_hps": str(-value), "att_shps": "0"}}},
                        {"team_id": 9, "fighter_id": 9, "raw": {"tn": {"ahp": 1}}}]}


def duel_report(last_value=1500, critical=False):
    # 2026-11-03 受击回气：挨打的一方 +50。开战气势 50 的 1:2 挨一下就到 100，
    # 它那一次出手是超杀（202 = make_unit(1, 2) 的超杀技，倍率压到 1.0 让数值仍是 500）；
    # 0:1 挨了反手一击后气势 150，超杀带 1.5 倍气势加成 → 1500。
    return {"actions": [
        {"index": 0, "kind": "representer_event", "source": None, "targets": []},
        act(1, (0, 1), 101, (1, 2), 500, prn=1),
        act(2, (1, 2), 202, (0, 1), 500, prn=1),
        act(3, (0, 1), 201, (1, 2), last_value, rn=2, prn=1, critical=critical)]}


def run(report):
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0, ultimate=1.0)],
                      rules={"restraint": "off"})
    return Engine(data, {}, judge=Judge(injected=injected_judgements(report))).run()


def test_report_actions_and_injection():
    acts = report_actions(duel_report())
    # 1:2 挨了一下就到 100，按超杀 202 记；0:1 挨反手后 150，超杀 201 带 1.5 倍气势加成 → 1500
    assert [(a["actor"], a["skill_id"], a["hits"][0]["value"]) for a in acts] == [
        ("0:1", 101, 500), ("1:2", 202, 500), ("0:1", 201, 1500)]
    assert len(acts[0]["hits"]) == 1                       # 没有伤害字段的目标记录不算命中
    inj = injected_judgements(duel_report(critical=True))
    assert inj[("0:1", "1:2", 2)] == {"critical": True, "block": False}


def test_compare_equal():
    report = duel_report()
    out = compare(run(report), report)
    assert out["status"] == "equal_observations" and out["first_difference"] is None
    assert out["simulated_actions"] == out["reported_actions"] == 3


def test_compare_numeric_difference():
    report = duel_report(last_value=1499)
    out = compare(run(report), report)
    d = out["first_difference"]
    assert out["status"] == "diverged" and d["action"] == 3 and d["category"] == "数值偏差"
    assert d["simulated"]["hits"][0]["value"] == 1500 and d["reported"]["hits"][0]["value"] == 1499


def test_compare_rule_difference_and_count():
    report = duel_report()
    report["actions"][2]["source"]["fighter_id"] = 1
    report["actions"][2]["source"]["team_id"] = 0
    out = compare(run(duel_report()), report)
    assert out["first_difference"]["category"] == "规则偏差" and out["first_difference"]["detail"] == "出手者不同"
    short = {"actions": duel_report()["actions"][:3]}
    out = compare(run(duel_report()), short)
    assert out["first_difference"]["detail"].startswith("出手次数不同")


def test_compare_marks_unsupported_before_difference():
    data = make_input([make_unit(0, 1, 0, normal=None), make_unit(1, 2, 0)], rules={"restraint": "off"})
    result = Engine(data, {}).run()
    out = compare(result, duel_report())
    assert out["first_difference"]["category"] == "不支持"
    assert out["first_unsupported"]["message"] == "技能 101 的伤害倍率未知"


def test_regular_sequence_keeps_only_regular_actions():
    report = {"actions": [act(1, (0, 1), 101, (1, 2), 1, prn=1), act(2, (0, 3), 103, (1, 2), 1, prn=1, regular=False),
                          act(3, (1, 2), 102, (0, 1), 1, prn=1), act(4, (0, 3), 103, (1, 2), 1, prn=2)]}
    assert regular_sequence(report) == [(1, 1, 0, "0:1"), (1, 1, 1, "1:2"), (1, 2, 0, "0:3")]
    assert report_actions(report)[1]["from_queue"] is False and report_actions(report)[0]["turn"] == 1


def hits_act(index, actor, skill, hits, rn=1, prn=1):
    """一条出手记录，targets 按顺序给出全部直接伤害目标：hits = [((队, 单位), 伤害), ...]。"""
    return {"index": index, "kind": "skill", "skill_id": skill, "reported_round_number": rn,
            "reported_player_round_number": prn,
            "source": {"team_id": actor[0], "fighter_id": actor[1]},
            "targets": [{"team_id": t[0], "fighter_id": t[1], "critical": False, "block": False,
                         "raw": {"tn": {"att_hps": str(-value), "att_shps": "0"}}} for t, value in hits]}


def sim_log(hits):
    """合成一段模拟日志：一次出手 + 按顺序的全部直接伤害。"""
    log = [{"type": "出手", "seq": 1, "actor": "0:1", "skill_id": 101}]
    for n, (uid, value) in enumerate(hits, 2):
        log.append({"type": "伤害", "seq": n, "actor": "0:1", "target": uid, "value": value, "source": "技能 101"})
    return {"log": log}


def test_compare_matches_all_hits_in_order():
    report = {"actions": [hits_act(1, (0, 1), 101, [((1, 2), 500), ((1, 3), 700)])]}
    out = compare(sim_log([("1:2", 500), ("1:3", 700)]), report)
    assert out["status"] == "equal_observations" and out["first_difference"] is None


def test_compare_second_target_difference_is_rule_difference():
    report = {"actions": [hits_act(1, (0, 1), 101, [((1, 2), 500), ((1, 3), 700)])]}
    out = compare(sim_log([("1:2", 500), ("1:4", 700)]), report)
    d = out["first_difference"]
    assert d["action"] == 1 and d["category"] == "规则偏差" and d["detail"] == "目标不同"


def test_compare_second_value_difference_is_numeric_difference():
    report = {"actions": [hits_act(1, (0, 1), 101, [((1, 2), 500), ((1, 3), 700)])]}
    out = compare(sim_log([("1:2", 500), ("1:3", 699)]), report)
    d = out["first_difference"]
    assert d["action"] == 1 and d["category"] == "数值偏差" and d["detail"] == "伤害不同"


def test_compare_extra_hit_is_target_difference():
    report = {"actions": [hits_act(1, (0, 1), 101, [((1, 2), 500)])]}
    out = compare(sim_log([("1:2", 500), ("1:3", 700)]), report)
    assert out["first_difference"]["category"] == "规则偏差"
    assert out["first_difference"]["detail"] == "目标不同"


def test_compare_declares_checked_and_unchecked_fields():
    out = compare(sim_log([]), {"actions": []})
    assert any("出手者" in x for x in out["checked_fields"])
    assert any("技能" in x for x in out["checked_fields"])
    assert any("目标" in x for x in out["checked_fields"])
    assert any("数值" in x for x in out["checked_fields"])
    for key in ("回合号", "气势", "护盾", "死亡"):
        assert any(key in x for x in out["unchecked_fields"]), key
    assert any("没有伤害字段" in x for x in out["unchecked_fields"])


def test_report_actions_sums_multi_segment_damage():
    from aoqi_sim.compare import report_actions
    battle = {"actions": [{"kind": "skill", "source": {"team_id": 0, "fighter_id": 1}, "skill_id": 1,
                           "targets": [{"team_id": 1, "fighter_id": 2, "raw": {"tn": {
                               "att_hps": "0,0,-410313,-423982", "att_shps": "-5"}}}]}]}
    assert report_actions(battle)[0]["hits"][0]["value"] == 834300
