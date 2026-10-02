from aoqi_sim.compare import compare, injected_judgements, regular_sequence, report_actions
from aoqi_sim.engine import Engine
from aoqi_sim.rules.judge import Judge
from tests.sim.simbuild import make_input, make_unit


def act(index, actor, skill, target, value, rn=1, prn=1, critical=False, block=False):
    return {"index": index, "kind": "skill", "skill_id": skill, "reported_round_number": rn,
            "reported_player_round_number": prn,
            "source": {"team_id": actor[0], "fighter_id": actor[1]},
            "targets": [{"team_id": target[0], "fighter_id": target[1], "critical": critical, "block": block,
                         "raw": {"tn": {"att_hps": str(-value), "att_shps": "0"}}},
                        {"team_id": 9, "fighter_id": 9, "raw": {"tn": {"ahp": 1}}}]}


def duel_report(last_value=1000, critical=False):
    return {"actions": [
        {"index": 0, "kind": "representer_event", "source": None, "targets": []},
        act(1, (0, 1), 101, (1, 2), 500, prn=1),
        act(2, (1, 2), 102, (0, 1), 500, prn=1),
        act(3, (0, 1), 201, (1, 2), last_value, rn=2, prn=1, critical=critical)]}


def run(report):
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    return Engine(data, {}, judge=Judge(injected=injected_judgements(report))).run()


def test_report_actions_and_injection():
    acts = report_actions(duel_report())
    assert [(a["actor"], a["skill_id"], a["hits"][0]["value"]) for a in acts] == [
        ("0:1", 101, 500), ("1:2", 102, 500), ("0:1", 201, 1000)]
    assert len(acts[0]["hits"]) == 1                       # 没有伤害字段的目标记录不算命中
    inj = injected_judgements(duel_report(critical=True))
    assert inj[("0:1", "1:2", 2)] == {"critical": True, "block": False}


def test_compare_equal():
    report = duel_report()
    out = compare(run(report), report)
    assert out["status"] == "equal_observations" and out["first_difference"] is None
    assert out["simulated_actions"] == out["reported_actions"] == 3


def test_compare_numeric_difference():
    report = duel_report(last_value=999)
    out = compare(run(report), report)
    d = out["first_difference"]
    assert out["status"] == "diverged" and d["action"] == 3 and d["category"] == "数值偏差"
    assert d["simulated"]["hits"][0]["value"] == 1000 and d["reported"]["hits"][0]["value"] == 999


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
    data = make_input([make_unit(0, 1, 0, normal=None), make_unit(1, 2, 0)])
    result = Engine(data, {}).run()
    out = compare(result, duel_report())
    assert out["first_difference"]["category"] == "不支持"
    assert out["first_unsupported"]["message"] == "技能 101 的伤害倍率未知"


def test_regular_sequence_takes_first_actor_per_side():
    report = {"actions": [act(1, (0, 1), 101, (1, 2), 1, prn=1), act(2, (0, 3), 103, (1, 2), 1, prn=1),
                          act(3, (1, 2), 102, (0, 1), 1, prn=1), act(4, (0, 3), 103, (1, 2), 1, prn=2)]}
    assert regular_sequence(report) == [(1, 1, 0, "0:1"), (1, 1, 1, "1:2"), (1, 2, 0, "0:3")]
