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


def fake_replay(inp, b, plugins, handlers=None, skill_execute=None):
    if b["battle_id"] == "boom":
        raise RuntimeError("故意失败")
    return {"battle_id": b["battle_id"],
            "checks": [{"key": "target", "name": "选目标", "checked": 2, "matched": 1, "skipped": {},
                        "differences": []}],
            "damage_samples": [{"action_index": 0, "actor": "0:1", "target": "1:3", "skill_id": 1,
                                "actual": 10, "predicted": 10, "skip": None, "critical": False,
                                "block": False, "notes": [], "components": {"攻防差": 5}}],
            "unexplained_count": 0}


def recording_ctx(seen):
    """把 replay 收到的 skill_execute 记下来（A1：ctx.src 里的 SkillExecuteXML 要传到 replay）。"""
    c = ctx()

    def spy(inp, b, plugins, handlers=None, skill_execute=None):
        seen.append(skill_execute)
        return fake_replay(inp, b, plugins, handlers=handlers)

    c.replay = spy
    return c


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


def test_study_passes_skill_execute_table_from_src(tmp_path):
    """A1：官方证据 BattleFighter.as:137-143 用 SkillExecuteXML 的 type 判「技能受限」。

    表已由 sources.py 读成 src["skill_execute"]，此前没往 replay() 传，导致 41 场回归
    ses_known 全为 0；研究跑批同样要把它带进去。
    """
    seen = []
    table = {"1": {"name": "正常执行示例", "effect_id": 3, "type": 1},
             "-1": {"name": "技能受限，不能发出", "effect_id": 0, "type": 2}}
    c = recording_ctx(seen)
    c.src["skill_execute"] = table
    trial_replay.run_study(str(tmp_path), "带表", sources("a"), LEFT, RIGHT, False, c)
    assert seen == [table]

    # ctx.src 没有表（旧资源）时传入 None，replay 照旧只保留原码
    seen.clear()
    trial_replay.run_study(str(tmp_path), "无表", sources("b"), LEFT, RIGHT, False, recording_ctx(seen))
    assert seen == [None]


def test_skill_execute_of_treats_a_non_dict_src_as_no_table():
    """t13 low#1：`ctx.src` 不是 dict 时按「没有表」处理，不抛 AttributeError。

    以前写的是 `(getattr(ctx, "src", None) or {}).get("skill_execute")`：一旦 `ctx.src`
    被塞进非 dict（传错对象、或将来换容器），`.get` 就直接崩。缺表只是少一层 ses 解释，
    不该让整场研究失败——所以判据收进 `_skill_execute_of`，这里逐种形态钉住。
    """

    class NotADict(object):
        def get(self, key):                     # 故意提供一个「会失败」的 get
            raise AssertionError("非 dict 的 ctx.src 不该被调用 get()")

    table = {"1": {"name": "正常执行", "effect_id": 3, "type": 1}}
    c = trial_replay.Context()
    c.src = {"skill_execute": table}
    assert trial_replay._skill_execute_of(c) == table

    c.src = {"skill_execute": None}
    assert trial_replay._skill_execute_of(c) is None

    c.src = {}
    assert trial_replay._skill_execute_of(c) is None

    c.src = None
    assert trial_replay._skill_execute_of(c) is None

    c.src = NotADict()
    assert trial_replay._skill_execute_of(c) is None

    # 没有 src 属性的上下文（老调用方）同样按「没有表」处理
    class Bare(object):
        pass

    assert trial_replay._skill_execute_of(Bare()) is None
