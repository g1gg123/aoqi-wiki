"""试用回放：构建输入、编号改写、开战值与开战初值检查（合成数据）。"""
import pytest

from aoqi_sim import trial_replay
from tests.sim.test_lineup import WB, side, trial_src
from tests.sim.trial_replay_build import battle, fighter

LEFT = side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}])
RIGHT = side([{"p": 4, "r": 166645}], {"p4": WB})


def report(**over):
    fs = [fighter(0, 1, 6982, 0, hp=777, max_hp=888, vigour=60), fighter(0, 2, 7577, 8, ics=True),
          fighter(1, 3, 166645, 4, shield=5)]
    return battle(fs)


def test_build_rewrites_uids_and_takes_report_initial():
    inp, match, _w = trial_replay.build_input(trial_src(), LEFT, RIGHT, report(), {}, {})
    by = {u["uid"]: u for u in inp["units"]}
    assert sorted(by) == ["0:1", "0:2", "1:3"]
    assert by["0:2"]["relation"]["owner"] == "0:1"
    assert by["0:1"]["fighter_id"] == 1
    assert by["0:1"]["initial"] == {"max_hp": 888, "hp": 777, "vigour": 60, "shield": 0}
    assert by["1:3"]["initial"]["shield"] == 5
    text = repr(inp)
    assert "0:100" not in text and "0:208" not in text and "1:104" not in text


def test_uid_rewrite_is_two_phase():
    # 战报 fighter_id 恰好等于布阵编号：两阶段替换不能串号
    fs = [fighter(0, 208, 6982, 0), fighter(0, 100, 7577, 8, ics=True), fighter(1, 3, 166645, 4)]
    inp, _m, _w = trial_replay.build_input(trial_src(), LEFT, RIGHT, battle(fs), {}, {})
    by = {u["uid"]: u for u in inp["units"]}
    assert by["0:208"]["race_id"] == 6982 and by["0:100"]["relation"]["owner"] == "0:208"


def test_swap_builds_with_sides_exchanged():
    fs = [fighter(1, 1, 6982, 0), fighter(1, 2, 7577, 8, ics=True), fighter(0, 3, 166645, 4)]
    inp, _m, _w = trial_replay.build_input(trial_src(), LEFT, RIGHT, battle(fs), {}, {}, swap=True)
    assert {u["uid"] for u in inp["units"]} == {"1:1", "1:2", "0:3"}


def test_problems_raise():
    fs = [fighter(0, 1, 6982, 0), fighter(1, 3, 166645, 4)]          # 缺契约
    with pytest.raises(trial_replay.TrialReplayError) as e:
        trial_replay.build_input(trial_src(), LEFT, RIGHT, battle(fs), {}, {})
    assert e.value.details


def test_initial_check_compares_predicted_with_report():
    b = report()
    inp, _m, _w = trial_replay.build_input(trial_src(), LEFT, RIGHT, b, {}, {})
    check = trial_replay.initial_check(inp, b)
    assert check["key"] == "initial" and check["name"] == "开战初值"
    assert check["checked"] >= 3
    diff = [d for d in check["differences"] if d["unit"] == "0:1" and d["field"] == "hp"]
    assert diff and diff[0]["expected"] == 777
    assert set(check) == {"key", "name", "checked", "matched", "skipped", "differences"}


def test_skill_book_written_before_assembly(monkeypatch):
    # 战报用过的非图鉴技能要在装配前进技能簿（否则技能簿子句不翻译），并按布阵编号传给 trial_input
    entry = {"id": 999001, "multiplier": 1.0, "clauses": [], "kind_hint": "normal"}
    monkeypatch.setattr(trial_replay, "skill_book_from_report",
                        lambda src, b, owners=None: {"0:1": {"999001": entry}})
    seen = []
    real = trial_replay.trial_input

    def spy(*args, **kwargs):
        seen.append(kwargs.get("skill_books"))
        return real(*args, **kwargs)

    monkeypatch.setattr(trial_replay, "trial_input", spy)
    inp, _m, _w = trial_replay.build_input(trial_src(), LEFT, RIGHT, report(), {}, {})
    assert seen == [None, {"0:100": {"999001": entry}}]
    by = {u["uid"]: u for u in inp["units"]}
    assert by["0:1"]["skill_book"]["999001"]["id"] == 999001
