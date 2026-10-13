"""试用回放：战报单位 ↔ 布阵单位对号（合成数据）。"""
import json

from aoqi_sim import trial_replay
from aoqi_sim.lineup import trial_input
from tests.sim.test_lineup import WB, side, trial_src
from tests.sim.trial_replay_build import battle, fighter


def units_of(left, right):
    inp, _w = trial_input(trial_src(), left, right, "精灵试用", {}, {})
    return inp["units"]


def statuses(result):
    return sorted((r["status"], r["lineup_uid"], r["report_uid"]) for r in result["rows"])


def test_main_link_and_whiteboard_match():
    units = units_of(side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}]),
                     side([{"p": 4, "r": 166645}], {"p4": WB}))
    b = battle([fighter(0, 1, 6982, 0), fighter(0, 2, 7577, 8, ics=True), fighter(1, 3, 166645, 4)])
    result = trial_replay.match_units(trial_src(), units, b)
    assert result["problems"] == []
    assert result["mapping"] == {"0:100": "0:1", "0:208": "0:2", "1:104": "1:3"}


def test_missing_extra_and_slot_conflict():
    units = units_of(side([{"p": 0, "r": 6982}, {"p": 1, "r": 7577}]), side([{"p": 4, "r": 166645}], {"p4": WB}))
    b = battle([fighter(0, 1, 6982, 3), fighter(1, 3, 166645, 4), fighter(1, 9, 7577, 0)])
    result = trial_replay.match_units(trial_src(), units, b)
    kinds = sorted(r["status"] for r in result["rows"])
    assert kinds == ["一致", "冲突", "多余", "缺少"]
    assert len(result["problems"]) == 3
    assert any("格子不同" in p for p in result["problems"])


def test_role_conflict_when_ics_disagrees():
    units = units_of(side([{"p": 0, "r": 6982}]), side([{"p": 4, "r": 166645}], {"p4": WB}))
    b = battle([fighter(0, 1, 6982, 0, ics=True), fighter(1, 3, 166645, 4)])
    result = trial_replay.match_units(trial_src(), units, b)
    assert any("角色不同" in p for p in result["problems"])


def test_skin_matches_base():
    src = trial_src()
    src["dictionary"]["16982"] = dict(src["dictionary"]["6982"], groupRaceId=6982)
    inp, _w = trial_input(src, side([{"p": 0, "r": 6982}]), side([{"p": 4, "r": 166645}], {"p4": WB}),
                          "精灵试用", {}, {})
    b = battle([fighter(0, 1, 16982, 0), fighter(1, 3, 166645, 4)])
    result = trial_replay.match_units(src, inp["units"], b)
    assert result["problems"] == [] and result["mapping"]["0:100"] == "0:1"


def test_exact_race_wins_over_same_base_alien(monkeypatch):
    # 7355 与异灵 7356 本体相同、同格：先按精确 raceId 配本体，异灵进伴生识别
    src = trial_src()
    src["dictionary"]["7355"] = dict(src["dictionary"]["6982"], groupRaceId=0)
    src["dictionary"]["7356"] = dict(src["dictionary"]["6982"], groupRaceId=7355)
    units = [{"uid": "0:100", "team": 0, "slot": 4, "race_id": 7355, "relation": None,
              "skills": {"normal": {"id": 1, "alter": {"id": 2}}, "ultimate": {"id": 3}},
              "companion": {"race_id": 7356, "plugins": []}, "panel": {"生命": 1}, "plugins": []},
             {"uid": "1:104", "team": 1, "slot": 4, "race_id": 166645, "relation": None, "plugins": []}]
    monkeypatch.setitem(trial_replay.SPIRIT_COMPANIONS, 7355, {"kind": "异灵"})
    b = battle([fighter(0, 1, 7355, 4), fighter(0, 2, 7356, 4), fighter(1, 3, 166645, 4)])
    result = trial_replay.match_units(src, units, b)
    assert result["problems"] == []
    assert result["mapping"]["0:100"] == "0:1"
    assert result["companions"] == [{"report_uid": "0:2", "kind": "异灵", "owner": "0:1",
                                     "source": None, "virtual_contract": None}]


def test_tianjue_identified_by_ibs():
    src = trial_src()
    units = [{"uid": "0:100", "team": 0, "slot": 0, "race_id": 6982, "relation": None, "plugins": [],
              "summon": {"uid": "0:7577", "race_id": 7577, "plugins": []}},
             {"uid": "1:104", "team": 1, "slot": 4, "race_id": 166645, "relation": None, "plugins": []}]
    b = battle([fighter(0, 1, 6982, 0), fighter(0, 5, 7577, 8, ibs=True), fighter(1, 3, 166645, 4)])
    result = trial_replay.match_units(src, units, b)
    assert result["problems"] == []
    assert result["companions"][0]["kind"] == "天觉契约" and result["companions"][0]["owner"] == "0:1"


def test_read_report_json_utf16_and_errors(tmp_path):
    msg = {"_cmd": "x", "br": {}}
    data = json.dumps(msg).encode("utf-16")             # Python 的 utf-16 带 BOM
    out = trial_replay.read_report("a.json", data)
    assert out["error"] is not None or out["inspection"] is not None   # 能解码，不报编码错误
    assert "编码" not in (out["error"] or "")
    bad = trial_replay.read_report("b.json", b"\x00\x01not json")
    assert bad["error"] and bad["battles"] == []
    plain = trial_replay.read_report("c.json", b"{\"a\": 1}")
    assert plain["error"] == "没有找到战报"
