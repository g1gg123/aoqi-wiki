"""重放日志的战报记录号与差异上限（合成数据）。"""
from aoqi_sim import replay as replay_mod
from aoqi_sim.replay import replay
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_replay import battle, good_records, rec


def _units():
    return [make_unit(0, 1, 0), make_unit(0, 3, 1), make_unit(1, 2, 0, hp=10 ** 6)]


def test_every_log_event_has_record():
    result = replay(make_input(_units()), battle(good_records()), {})
    assert result["log"]
    assert all("record" in e for e in result["log"])


def test_opening_events_have_no_record_and_actions_have_their_own():
    result = replay(make_input(_units()), battle(good_records()), {})
    opening = [e for e in result["log"] if e["type"] == "开战"]
    assert opening and all(e["record"] is None for e in opening)
    actions = [e for e in result["log"] if e["type"] == "出手"]
    assert [e["record"] for e in actions] == [1, 2, 3]
    for e in result["log"]:
        if e["type"] == "伤害":
            assert e["record"] in (1, 2, 3)


def test_max_diffs_is_500():
    assert replay_mod.MAX_DIFFS == 500


def test_check_keeps_more_than_20_differences():
    check = replay_mod._Check("x", "测试")
    for i in range(30):
        check.check(False, {"record": i}, 1, 2)
    assert len(check.result()["differences"]) == 30
