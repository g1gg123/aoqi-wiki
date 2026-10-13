"""试用回放研究：保存、失败隔离、重跑、样本导出（合成数据，替换 replay）。"""
import csv
import io
import json
import os

import pytest

from aoqi_sim import trial_replay
from tests.sim.test_lineup import WB, side, trial_src
from tests.sim.trial_replay_build import battle, fighter

LEFT = side([{"p": 0, "r": 6982}])
RIGHT = side([{"p": 4, "r": 166645}], {"p4": WB})


def ok_battle(bid):
    return battle([fighter(0, 1, 6982, 0), fighter(1, 3, 166645, 4)], battle_id=bid)


def fake_replay(inp, b, plugins, handlers=None):
    if b["battle_id"] == "boom":
        raise RuntimeError("故意失败")
    return {"battle_id": b["battle_id"],
            "checks": [{"key": "target", "name": "选目标", "checked": 2, "matched": 1, "skipped": {},
                        "differences": []}],
            "damage_samples": [{"action_index": 0, "actor": "0:1", "target": "1:3", "skill_id": 1,
                                "actual": 10, "predicted": 10, "skip": None, "critical": False,
                                "block": False, "notes": [], "components": {"攻防差": 5}}],
            "unexplained_count": 0}


def ctx():
    c = trial_replay.Context()
    c.src, c.plugins, c.presets, c.handler_races, c.summon_pairs, c.handlers = trial_src(), {}, {}, (), None, None
    c.replay = fake_replay
    c.code_version = lambda: {"commit": "abc", "dirty": False, "reason": None}
    return c


def sources(*ids):
    return [{"file": "%s.json" % i, "battle": ok_battle(i)} for i in ids]


def test_run_study_layout_and_isolation(tmp_path):
    study = trial_replay.run_study(str(tmp_path), "研究1", sources("a", "boom", "c"), LEFT, RIGHT, False, ctx())
    root = tmp_path / "研究1"
    assert study["name"] == "研究1"
    assert [b["status"] for b in study["battles"]] == ["完成", "运行失败", "完成"]
    assert (root / "battles" / "01-a" / "replay.json").is_file()
    assert not (root / "battles" / "02-boom" / "replay.json").exists()
    r = json.loads((root / "battles" / "01-a" / "replay.json").read_text("utf-8"))
    assert r["checks"][-1]["key"] == "initial" and r["input"] == "input.json"
    summary = json.loads((root / "summary.json").read_text("utf-8"))
    assert summary["failed"][0]["battle_dir"] == "02-boom"
    assert any(c["key"] == "initial" for c in summary["checks"])
    lines = (root / "damage-samples.jsonl").read_text("utf-8").splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["battle_dir"] == "01-a"
    assert not [p for p in os.listdir(tmp_path) if p.startswith(".tmp")]
    # 回归格式汇总：失败场次不计
    totals = json.loads((root / "battles" / "summary.json").read_text("utf-8"))
    assert totals == {"01-a": [1, 1, 1], "03-c": [1, 1, 1]}


def test_damage_totals_same_as_regress():
    samples = [{"actual": 10, "predicted": 10, "skip": None},
               {"actual": 12, "predicted": 10, "skip": None, "range": [9, 13]},
               {"actual": 20, "predicted": 10, "skip": None, "range": [9, 13]},
               {"actual": 5, "predicted": None, "skip": None},
               {"actual": 5, "predicted": 5, "skip": "缺少面板"}]
    assert trial_replay.damage_totals(samples) == [1, 3, 2]


def test_same_name_gets_suffix_and_bad_name(tmp_path):
    trial_replay.run_study(str(tmp_path), "x", sources("a"), LEFT, RIGHT, False, ctx())
    second = trial_replay.run_study(str(tmp_path), "x", sources("a"), LEFT, RIGHT, False, ctx())
    assert second["name"] == "x-2"
    with pytest.raises(trial_replay.TrialReplayError):
        trial_replay.run_study(str(tmp_path), "../逃逸", sources("a"), LEFT, RIGHT, False, ctx())


def test_match_problem_fails_whole_study_and_cleans(tmp_path):
    bad = [{"file": "b.json", "battle": battle([fighter(0, 1, 6982, 5), fighter(1, 3, 166645, 4)])}]
    with pytest.raises(trial_replay.TrialReplayError) as e:
        trial_replay.run_study(str(tmp_path), "坏", bad, LEFT, RIGHT, False, ctx())
    assert e.value.details[0].startswith("第 1 场")
    assert os.listdir(tmp_path) == []


def test_rerun_modes(tmp_path):
    trial_replay.run_study(str(tmp_path), "原", sources("a"), LEFT, RIGHT, False, ctx())
    again = trial_replay.rerun_study(str(tmp_path), "原", "code", ctx(), "重跑")
    assert again["parent"] == "原" and again["left"] == LEFT
    right2 = side([{"p": 4, "r": 166645}], {"p4": WB}, affix=3)
    changed = trial_replay.rerun_study(str(tmp_path), "原", "lineup", ctx(), "换阵", left=LEFT, right=right2)
    assert changed["right"]["affix"] == 3
    with pytest.raises(trial_replay.TrialReplayError):
        trial_replay.rerun_study(str(tmp_path), "原", "别的", ctx(), "y")
    names = [s["name"] for s in trial_replay.list_studies(str(tmp_path))]
    assert set(names) == {"原", "重跑", "换阵"}


def test_filter_and_csv():
    samples = [{"battle_dir": "01-a", "actor": "0:1", "target": "1:3", "skill_id": 1, "actual": 10,
                "predicted": 10, "skip": None, "critical": True, "block": False, "notes": ["甲"],
                "components": {"攻防差": 5}},
               {"battle_dir": "01-a", "actor": "0:1", "target": "1:3", "skill_id": 2, "actual": 9,
                "predicted": 10, "skip": None, "critical": False, "block": False, "notes": [],
                "components": {"暴击": 2}},
               {"battle_dir": "01-a", "actor": "1:3", "target": "0:1", "skill_id": 1, "actual": 3,
                "predicted": None, "skip": "缺少面板", "critical": False, "block": False, "notes": [],
                "components": None}]
    f = trial_replay.filter_samples
    assert len(f(samples, result="match")) == 1 and len(f(samples, result="mismatch")) == 1
    assert len(f(samples, result="skip")) == 1 and len(f(samples, crit="1")) == 1
    assert len(f(samples, actor="0:1", skill="2")) == 1
    text = trial_replay.samples_csv(samples)
    assert text.startswith("﻿")
    rows = list(csv.reader(io.StringIO(text[1:])))
    assert rows[0][-2:] == ["乘区:攻防差", "乘区:暴击"] or rows[0][-2:] == ["乘区:暴击", "乘区:攻防差"]
    assert rows[1][rows[0].index("暴击")] == "是"
    assert rows[3][rows[0].index("比值")] == ""


def test_git_version_failure():
    def boom(*a, **k):
        raise OSError("没有 git")
    v = trial_replay.git_version(".", runner=boom)
    assert v["commit"] is None and "没有 git" in v["reason"]


def test_name_rejects_leading_underscore():
    # 列表跳过 _ 开头的目录，这类研究名存下来会看不到
    from aoqi_sim.trial_replay import NAME_RE
    assert NAME_RE.fullmatch("研究-1_a")
    assert not NAME_RE.fullmatch("_staging")
    assert not NAME_RE.fullmatch("a" * 61)
