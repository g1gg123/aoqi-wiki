"""查看器数据层（合成目录）。"""
import json
import os

import pytest

from aoqi_sim import webdata
from aoqi_sim.webdata import WebDataError


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def checks(*items):
    """items: (key, name, matched, checked)。"""
    return [{"key": k, "name": n, "matched": m, "checked": c, "skipped": {}, "differences": []}
            for k, n, m, c in items]


def make_replay(path, items, **extra):
    data = {"status": "诊断（对照模式）", "battle_id": 1, "checks": checks(*items),
            "damage_samples": [], "log": [], "diagnostics": [], "input": None, "inspection": None}
    data.update(extra)
    write_json(os.path.join(path, "replay.json"), data)


@pytest.fixture
def root(tmp_path):
    r = str(tmp_path)
    run = os.path.join(r, "regress", "r1", "out")
    make_replay(os.path.join(run, "c1"), [("damage_single", "伤害（单目标）", 8, 10), ("vigour", "气势", 5, 5)])
    make_replay(os.path.join(run, "c2"), [("damage_single", "伤害（单目标）", 1, 4), ("vigour", "气势", 3, 6)])
    write_json(os.path.join(run, "summary.json"), {"c1": [8, 10, 9], "c2": [1, 4, 4]})
    make_replay(os.path.join(r, "sim", "one"), [("vigour", "气势", 1, 1)])
    return r


def test_resolve_accepts_inside(root):
    assert webdata.resolve(root, "sim/one") == os.path.join(os.path.realpath(root), "sim", "one")


@pytest.mark.parametrize("bad", ["../x", "sim/../../x", "/etc", "C:/Windows", "C:\\Windows", ""])
def test_resolve_rejects_outside(root, bad):
    with pytest.raises(WebDataError):
        webdata.resolve(root, bad)


def test_list_runs(root):
    runs = webdata.list_runs(root)
    assert [r["path"] for r in runs["regressions"]] == ["regress/r1/out"]
    reg = runs["regressions"][0]
    assert (reg["cases"], reg["exact"], reg["total"], reg["fit"]) == (2, 9, 14, 13)
    assert [r["path"] for r in runs["replays"]] == ["sim/one"]


def test_list_runs_old_summary_has_no_fit(root):
    write_json(os.path.join(root, "regress", "r1", "out", "summary.json"), {"c1": [8, 10], "c2": [1, 4]})
    reg = webdata.list_runs(root)["regressions"][0]
    assert (reg["exact"], reg["total"], reg["fit"]) == (9, 14, None)


def test_list_runs_without_summary(root):
    os.remove(os.path.join(root, "regress", "r1", "out", "summary.json"))
    runs = webdata.list_runs(root)
    reg = runs["regressions"][0]
    assert (reg["exact"], reg["total"], reg["fit"]) == (None, None, None)
    # 没有 summary.json 的分组，其中各场也作为单份重放列出
    assert {r["path"] for r in runs["replays"]} == {"sim/one", "regress/r1/out/c1", "regress/r1/out/c2"}


def test_single_child_without_summary_is_not_regression(root):
    make_replay(os.path.join(root, "solo", "x"), [("vigour", "气势", 1, 1)])
    runs = webdata.list_runs(root)
    assert "solo" not in [r["path"] for r in runs["regressions"]]
    assert "solo/x" in [r["path"] for r in runs["replays"]]


def test_summarize_run(root):
    s = webdata.summarize_run(os.path.join(root, "regress", "r1", "out"))
    assert s["cases"] == ["c1", "c2"]
    assert [m["key"] for m in s["modules"]] == ["damage_single", "vigour"]     # 失分 5 > 3
    first = s["modules"][0]
    assert (first["matched"], first["checked"], first["lost"], first["rate"]) == (9, 14, 5, 0.6429)
    assert [w["case"] for w in first["worst"]] == ["c2", "c1"]
    assert s["matrix"]["c2"]["vigour"] == [3, 6]
    assert s["totals"] == {"exact": 9, "total": 14, "fit": 13}
    assert s["errors"] == {}


def test_summarize_run_bad_case_goes_to_errors(root):
    run = os.path.join(root, "regress", "r1", "out")
    os.makedirs(os.path.join(run, "c3"))
    with open(os.path.join(run, "c3", "replay.json"), "w", encoding="utf-8") as f:
        f.write("{坏")
    s = webdata.summarize_run(run)
    assert s["cases"] == ["c1", "c2"] and "c3" in s["errors"]


def test_regress_summary_tool_output_unchanged(root, capsys):
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools"))
    import regress_summary
    run = os.path.join(root, "regress", "r1", "out")
    sys.argv = ["regress_summary.py", run]
    regress_summary.main()
    out = capsys.readouterr().out
    assert out.startswith("场次 2")
    data = json.load(open(os.path.join(run, "module-summary.json"), encoding="utf-8"))
    assert data["order"] == ["伤害（单目标）", "气势"]
    assert data["modules"]["气势"]["lost"] == 3


def _second_run(root):
    run = os.path.join(root, "regress", "r2", "out")
    make_replay(os.path.join(run, "c1"), [("damage_single", "伤害（单目标）", 10, 10), ("vigour", "气势", 5, 5)])
    make_replay(os.path.join(run, "c2"), [("damage_single", "伤害（单目标）", 1, 4), ("vigour", "气势", 1, 6),
                                         ("damage_range", "伤害区间（随机增伤）", 2, 2)])
    make_replay(os.path.join(run, "c4"), [("vigour", "气势", 1, 1)])
    return run


def test_compare_runs(root):
    a = os.path.join(root, "regress", "r1", "out")
    c = webdata.compare_runs(a, _second_run(root))
    rows = [(x["case"], x["key"], x["a"], x["b"]) for x in c["changes"]]
    assert rows[0] == ("c2", "vigour", [3, 6], [1, 6])                  # 退步排最前
    assert ("c1", "damage_single", [8, 10], [10, 10]) in rows
    assert ("c2", "damage_range", None, [2, 2]) in rows
    assert all(x["case"] != "c1" or x["key"] != "vigour" for x in c["changes"])   # 没变化的不列
    assert c["only_a"] == [] and c["only_b"] == ["c4"]
    assert c["a"] == {"exact": 9, "total": 14, "fit": 13}


def test_compare_tool_output_unchanged(root, capsys):
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools"))
    import compare_replay_checks
    a = os.path.join(root, "regress", "r1", "out")
    b = _second_run(root)
    compare_replay_checks.main([a, b])
    lines = capsys.readouterr().out.strip().splitlines()
    assert "c2 伤害（单目标） 1/4 → 1/4" not in lines
    assert "c2 气势 3/6 → 1/6" in lines
    assert "c1 伤害（单目标） 8/10 → 10/10" in lines


UNIT = {"uid": "0:1", "team": 0, "fighter_id": 1, "race_id": 7, "name": "[灵初]甲", "slot": 0,
        "element": "22", "relation": None, "tags": [], "initial": {"max_hp": 100, "hp": 100, "vigour": 50},
        "panel": {"生命": 100, "超物攻": 9}, "skills": {}, "plugins": ["x"]}


def test_load_replay_units_relative_input(root):
    write_json(os.path.join(root, "sim", "inputs", "a.json"), {"units": [UNIT]})
    make_replay(os.path.join(root, "sim", "two"), [], input="../inputs/a.json")
    r = webdata.load_replay(root, os.path.join(root, "sim", "two"), root)
    assert r["units_error"] is None
    assert r["units"] == [{"uid": "0:1", "team": 0, "fighter_id": 1, "race_id": 7, "name": "[灵初]甲",
                           "slot": 0, "element": "22", "relation": None, "tags": [],
                           "initial": {"max_hp": 100, "hp": 100, "vigour": 50}, "max_hp": 100}]
    assert r["checks"] == []


def test_load_replay_team_sides_follow_trial_swap(root):
    # 试用回放输入带 sources.trial_replay：队伍号 → 左右阵，交换左右时相反；其他重放不给
    for name, swap, want in [("s0", False, {"0": "左阵", "1": "右阵"}),
                             ("s1", True, {"0": "右阵", "1": "左阵"})]:
        write_json(os.path.join(root, "sim", "inputs", name + ".json"),
                   {"units": [UNIT], "sources": {"trial_replay": {"swap": swap}}})
        make_replay(os.path.join(root, "sim", name), [], input="../inputs/%s.json" % name)
        assert webdata.load_replay(root, os.path.join(root, "sim", name), root)["team_sides"] == want
    write_json(os.path.join(root, "sim", "inputs", "plain.json"), {"units": [UNIT]})
    make_replay(os.path.join(root, "sim", "plain"), [], input="../inputs/plain.json")
    assert "team_sides" not in webdata.load_replay(root, os.path.join(root, "sim", "plain"), root)


def test_load_replay_units_absolute_input_inside_root(root):
    path = os.path.join(root, "sim", "inputs", "b.json")
    write_json(path, {"units": [UNIT]})
    make_replay(os.path.join(root, "sim", "three"), [], input=path)
    assert webdata.load_replay(root, os.path.join(root, "sim", "three"), root)["units"][0]["uid"] == "0:1"


def test_load_replay_units_outside_root(root, tmp_path_factory):
    other = str(tmp_path_factory.mktemp("elsewhere"))
    path = os.path.join(other, "c.json")
    write_json(path, {"units": [UNIT]})
    make_replay(os.path.join(root, "sim", "four"), [], input=path)
    r = webdata.load_replay(root, os.path.join(root, "sim", "four"), root)
    assert r["units"] is None and "不在" in r["units_error"]


def test_load_replay_units_missing(root):
    make_replay(os.path.join(root, "sim", "five"), [], input="nope.json")
    r = webdata.load_replay(root, os.path.join(root, "sim", "five"), root)
    assert r["units"] is None and "找不到" in r["units_error"]


def test_load_replay_without_input_field(root):
    r = webdata.load_replay(root, os.path.join(root, "sim", "one"), root)
    assert r["units"] is None and r["units_error"]


def test_load_replay_missing_file(root):
    with pytest.raises(FileNotFoundError):
        webdata.load_replay(root, os.path.join(root, "sim"), root)


FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "web")


def test_fixture_is_listed_and_loadable():
    runs = webdata.list_runs(FIXTURE)
    assert {r["path"] for r in runs["regressions"]} == {"regress/demo/out", "regress/demo2/out"}
    assert {r["path"] for r in runs["replays"]} == {"sim/single", "old/legacy"}
    data = webdata.load_replay(FIXTURE, webdata.resolve(FIXTURE, "regress/demo/out/case-a"), FIXTURE)
    assert data["units_error"] is None and len(data["units"]) == 4
    assert all("record" in e for e in data["log"])
    assert webdata.compare_runs(webdata.resolve(FIXTURE, "regress/demo/out"),
                                webdata.resolve(FIXTURE, "regress/demo2/out"))["changes"]


def test_load_replay_input_relative_to_root_parent(tmp_path):
    # 命令行生成的 replay.json 常记「output/…」这种相对仓库根的路径；数据根目录是 output 时按其上一级解析
    root = os.path.join(str(tmp_path), "output")
    write_json(os.path.join(root, "inputs", "a.json"), {"units": [UNIT]})
    make_replay(os.path.join(root, "sim", "x"), [], input="output/inputs/a.json")
    r = webdata.load_replay(root, os.path.join(root, "sim", "x"), str(tmp_path / "elsewhere"))
    assert r["units_error"] is None and r["units"][0]["uid"] == "0:1"


def test_compare_runs_missing_module_equals_zero(root):
    run = os.path.join(root, "regress", "r3", "out")
    make_replay(os.path.join(run, "c1"), [("damage_single", "伤害（单目标）", 8, 10), ("vigour", "气势", 5, 5),
                                         ("damage_range", "伤害区间（随机增伤）", 0, 0)])
    make_replay(os.path.join(run, "c2"), [("damage_single", "伤害（单目标）", 1, 4), ("vigour", "气势", 3, 6)])
    c = webdata.compare_runs(os.path.join(root, "regress", "r1", "out"), run)
    assert c["changes"] == []


def test_backfill_attack_success(tmp_path):
    root = str(tmp_path)
    replay_dir = os.path.join(root, "sim", "replay_old")
    insp_path = os.path.join(root, "battle-inspection.json")
    write_json(insp_path, {
        "battles": [{
            "battle_id": 1,
            "actions": [{
                "index": 1, "kind": "skill",
                "source": {
                    "team_id": 0, "fighter_id": 1, "reported_hp": 2000, "reported_vigour": 0,
                    "buffer_effects": [],
                    "attack": {"segments": [{"hp": None, "shield": None, "vigour": -100}], "raw": {"att_vgs": "-100"}}
                },
                "targets": [{
                    "team_id": 1, "fighter_id": 2, "effect": True, "hit": True,
                    "reported_hp": 1500, "buffer_effects": [],
                    "attack": {"segments": [{"hp": -500, "shield": 0, "vigour": None}], "raw": {"att_hps": "-500"}}
                }]
            }]
        }]
    })
    make_replay(replay_dir, [], inspection="battle-inspection.json", battle_id=1, protocol_diagnostics={
        "records": [{"record": 1, "kind": "skill", "unit": "0:1", "team": 0}]
    })
    r = webdata.load_replay(root, replay_dir, root)
    assert r.get("attack_backfilled") is True
    rec = r["protocol_diagnostics"]["records"][0]
    assert rec["attack"] is not None
    assert rec["attack"]["actor"] == "0:1"
    assert rec["attack"]["targets"][0]["total_hp"] == -500
    assert rec["locate_hint"] is None
    assert rec["has_diagnostics"] is True


def test_backfill_attack_missing_inspection(tmp_path):
    root = str(tmp_path)
    replay_dir = os.path.join(root, "sim", "replay_missing_insp")
    make_replay(replay_dir, [], inspection="non-existent.json", battle_id=1, protocol_diagnostics={
        "records": [{"record": 1, "kind": "skill", "unit": "0:1", "team": 0}]
    })
    r = webdata.load_replay(root, replay_dir, root)
    assert r.get("attack_backfilled") is not True
    assert "attack_note" in r
    assert "旧版重放结果：攻击结算无法补齐" in r["attack_note"]
    assert r["protocol_diagnostics"]["records"][0].get("attack") is None


def test_backfill_attack_already_has_attack(tmp_path):
    root = str(tmp_path)
    replay_dir = os.path.join(root, "sim", "replay_has_attack")
    make_replay(replay_dir, [], inspection="some.json", battle_id=1, protocol_diagnostics={
        "records": [{"record": 1, "kind": "skill", "unit": "0:1", "team": 0, "attack": None}]
    })
    r = webdata.load_replay(root, replay_dir, root)
    assert "attack_backfilled" not in r
    assert "attack_note" not in r


def test_backfill_turns_success(tmp_path):
    root = str(tmp_path)
    replay_dir = os.path.join(root, "sim", "replay_old_turns")
    insp_path = os.path.join(root, "battle-inspection.json")
    write_json(insp_path, {
        "battles": [{
            "battle_id": 1,
            "actions": [
                {"index": 1, "kind": "skill", "reported_round_number": 1,
                 "reported_player_round_number": 2, "from_normal_queue": True,
                 "source": {"team_id": 0, "fighter_id": 1}, "targets": [], "changes": []},
                {"index": 2, "kind": "representer_event", "reported_round_number": 1,
                 "reported_player_round_number": None, "from_normal_queue": None,
                 "source": {"team_id": 0, "fighter_id": None}, "targets": [], "changes": []},
            ]
        }]
    })
    make_replay(replay_dir, [], inspection="battle-inspection.json", battle_id=1, protocol_diagnostics={
        "records": [{"record": 1, "kind": "skill", "unit": "0:1", "team": 0, "attack": None},
                    {"record": 2, "kind": "representer_event", "unit": None, "team": 0, "attack": None}]
    })
    r = webdata.load_replay(root, replay_dir, root)
    assert r.get("turns_backfilled") is True
    assert "turns_note" not in r
    rec = r["protocol_diagnostics"]["records"][0]
    assert rec["round"] == 1 and rec["player_round"] == 2 and rec["regular"] is True
    rep = r["protocol_diagnostics"]["records"][1]
    assert rep["round"] == 1 and rep["player_round"] is None and rep["regular"] is None


def test_backfill_turns_missing_inspection(tmp_path):
    root = str(tmp_path)
    replay_dir = os.path.join(root, "sim", "replay_turns_missing")
    make_replay(replay_dir, [], inspection="non-existent.json", battle_id=1, protocol_diagnostics={
        "records": [{"record": 1, "kind": "skill", "unit": "0:1", "team": 0, "attack": None}]
    })
    r = webdata.load_replay(root, replay_dir, root)
    assert r.get("turns_backfilled") is not True
    assert r["turns_note"] == "旧版重放结果缺少完整回合字段，协议诊断按记录逐条显示（找不到战报检查文件：non-existent.json）"
    assert r["protocol_diagnostics"]["records"][0].get("player_round") is None


def test_backfill_turns_already_has_player_round(tmp_path):
    root = str(tmp_path)
    replay_dir = os.path.join(root, "sim", "replay_turns_ok")
    make_replay(replay_dir, [], inspection="some.json", battle_id=1, protocol_diagnostics={
        "records": [{"record": 1, "kind": "skill", "unit": "0:1", "team": 0, "attack": None,
                     "round": 2, "player_round": 1, "regular": True}]
    })
    r = webdata.load_replay(root, replay_dir, root)
    assert "turns_backfilled" not in r
    assert "turns_note" not in r


def test_backfill_turns_no_matching_record(tmp_path):
    root = str(tmp_path)
    replay_dir = os.path.join(root, "sim", "replay_turns_nomatch")
    insp_path = os.path.join(root, "battle-inspection.json")
    write_json(insp_path, {"battles": [{"battle_id": 1, "actions": [
        {"index": 9, "kind": "skill", "reported_round_number": 1, "reported_player_round_number": 1,
         "from_normal_queue": True, "source": {"team_id": 0, "fighter_id": 1}, "targets": [], "changes": []}]}]})
    make_replay(replay_dir, [], inspection="battle-inspection.json", battle_id=1, protocol_diagnostics={
        "records": [{"record": 1, "kind": "skill", "unit": "0:1", "team": 0, "attack": None}]
    })
    r = webdata.load_replay(root, replay_dir, root)
    assert r.get("turns_backfilled") is not True
    assert "没有对应记录" in r["turns_note"]

