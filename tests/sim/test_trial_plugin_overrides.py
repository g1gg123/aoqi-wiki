# -*- coding: utf-8 -*-
"""`TRIAL_PLUGIN_OVERRIDES`（试用时手动卸下的养成插件）与 regen 的参数合并。

规格：docs/research/2026-10-16-冥皇偏差修正规格.md 任务一。
全部用合成数据，不读真实 output/。
"""
import importlib
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _tool():
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    try:
        return importlib.import_module("regen_trial_inputs")
    finally:
        sys.path.pop(0)


def _cases():
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    try:
        return importlib.import_module("trial_regress_cases")
    finally:
        sys.path.pop(0)


# ------------------------------------------------------------------ 解析与合并

def test_解析插件参数():
    tool = _tool()
    assert tool.parse_plugin_arg("0:3285=-星神:诛敌不息") == ("0:3285", "remove", "星神:诛敌不息")
    assert tool.parse_plugin_arg(" 0:3306=星神:神圣守护 ") == ("0:3306", "add", "星神:神圣守护")
    for bad in ("0:3285", "3285=-星神:诛敌不息", "0:3285=", "a:b=星神:诛敌不息"):
        with pytest.raises(ValueError):
            tool.parse_plugin_arg(bad)


def test_覆盖表参数按场次取():
    tool = _tool()
    cases = _cases()
    assert tool.override_args("trial-28-d") == [
        "--unit-plugin", "0:3285=-星神:诛敌不息", "--unit-plugin", "0:3306=-星神:诛敌不息"]
    assert tool.override_args("trial-29-qycy") == []
    assert cases.TRIAL_PLUGIN_OVERRIDES["trial-28-d"] == [
        "0:3285=-星神:诛敌不息", "0:3306=-星神:诛敌不息"]


def test_参数对与项列表互转():
    tool = _tool()
    assert tool.plugin_args(["0:3285=-星神:诛敌不息"]) == ["--unit-plugin", "0:3285=-星神:诛敌不息"]
    assert tool.split_plugin_args(["--unit-plugin", "0:3285=-星神:诛敌不息"]) == \
        ["0:3285=-星神:诛敌不息"]
    for bad in (["--unit-plugin"], ["0:3285=-星神:诛敌不息"], ["--other", "x"]):
        with pytest.raises(ValueError):
            tool.split_plugin_args(bad)


def test_合并插件参数_同一项不重复():
    tool = _tool()
    merged, notes = tool.merge_plugin_args(
        ["--unit-plugin", "0:3285=-星神:诛敌不息"],
        ["--unit-plugin", "0:3285=-星神:诛敌不息"])
    assert merged == ["--unit-plugin", "0:3285=-星神:诛敌不息"]
    assert notes == []


def test_合并插件参数_冲突时以覆盖表为准并提示():
    tool = _tool()
    merged, notes = tool.merge_plugin_args(
        ["--unit-plugin", "0:3285=-星神:诛敌不息"],
        ["--unit-plugin", "0:3285=星神:诛敌不息", "--unit-plugin", "0:3279=星神:神圣守护"])
    assert merged == ["--unit-plugin", "0:3285=-星神:诛敌不息",
                      "--unit-plugin", "0:3279=星神:神圣守护"]
    assert len(notes) == 1 and "覆盖表" in notes[0] and "诛敌不息" in notes[0]


def test_覆盖表_场次都在用例清单里且都是去掉插件():
    cases = _cases()
    tool = _tool()
    names = {case[0] for case in cases.CASES}
    assert cases.TRIAL_PLUGIN_OVERRIDES, "覆盖表为空"
    # F 系列之后（2026-10-21）：覆盖表除 trial-28～31 的「诛敌不息」外，还收录了 F 系列 f21 场次
    # 手动卸下的「气贯星河」（规格 S3，依据第二节 F2/F3 的气势记录）。断言从只允许诛敌不息放宽为
    # 「去掉操作 + (单位, 插件) 在已知集合里」，保留「不被误写成加上」与「不收录预期外的项」两条保护。
    allowed = {
        ("0:3285", "星神:诛敌不息"), ("0:3306", "星神:诛敌不息"),
        ("0:3384", "星神:气贯星河"), ("1:3384", "星神:气贯星河"),
    }
    for name, specs in cases.TRIAL_PLUGIN_OVERRIDES.items():
        assert name in names, "覆盖表里有不在用例清单里的场次：%s" % name
        assert specs, "%s 的覆盖项为空" % name
        for spec in specs:
            uid, op, pid = tool.parse_plugin_arg(spec)
            assert op == "remove", "%s 的 %s 不是去掉操作" % (name, spec)
            assert (uid, pid) in allowed, "%s 收录了预期外的单位/插件：%s" % (name, spec)


# ------------------------------------------------------------------ main() 接线

def _write_old(tmp_path):
    old = {"units": [{"uid": "0:3285", "plugins": ["星神:诛敌不息"]},
                     {"uid": "0:3282", "plugins": []}], "sources": {}}
    path = tmp_path / "old.json"
    path.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    return old, path


def test_第一次装配就带上覆盖表参数(tmp_path, monkeypatch):
    """覆盖表要进 base_args：第一次装配就传，_plugin_args 的差集才不会把它补回来。"""
    tool = _tool()
    old, old_path = _write_old(tmp_path)
    seen = []

    def fake_generate(code, insp, n, out, extra):
        seen.append(list(extra))
        new = {"units": [{"uid": "0:3285", "plugins": []}, {"uid": "0:3282", "plugins": []}],
               "sources": {}}
        with open(out, "w", encoding="utf-8") as stream:
            json.dump(new, stream)
        return new

    monkeypatch.setattr(tool, "_generate", fake_generate)
    monkeypatch.setattr(tool, "CASES", [("case-o", str(old_path), "insp.json", 1)])
    monkeypatch.setattr(tool, "TRIAL_PLUGIN_OVERRIDES", {"case-o": ["0:3285=-星神:诛敌不息"]})
    monkeypatch.setattr(sys, "argv", ["regen_trial_inputs.py", str(tmp_path), str(tmp_path / "out")])
    tool.main()

    first = seen[0]
    assert first[first.index("--unit-plugin") + 1] == "0:3285=-星神:诛敌不息", "第一次装配没带覆盖表"
    # 旧输入多出的诛敌不息会被 _plugin_args 当成手工插件补回来，合并时被覆盖表否掉
    assert all(spec != "星神:诛敌不息" or first[first.index(spec) - 1] == "--unit-plugin"
               for spec in first), first
    report = json.loads((tmp_path / "out" / "regen-report.json").read_text(encoding="utf-8"))
    assert report["case-o"]["override_args"] == ["--unit-plugin", "0:3285=-星神:诛敌不息"]
    assert any("覆盖表" in note for note in report["case-o"]["override_notes"]), report["case-o"]


def test_没有覆盖项的场次不传多余参数(tmp_path, monkeypatch):
    tool = _tool()
    _old, old_path = _write_old(tmp_path)
    seen = []

    def fake_generate(code, insp, n, out, extra):
        seen.append(list(extra))
        new = {"units": [{"uid": "0:3285", "plugins": []}, {"uid": "0:3282", "plugins": []}],
               "sources": {}}
        with open(out, "w", encoding="utf-8") as stream:
            json.dump(new, stream)
        return new

    monkeypatch.setattr(tool, "_generate", fake_generate)
    monkeypatch.setattr(tool, "CASES", [("case-plain", str(old_path), "insp.json", 1)])
    monkeypatch.setattr(tool, "TRIAL_PLUGIN_OVERRIDES", {})
    monkeypatch.setattr(sys, "argv", ["regen_trial_inputs.py", str(tmp_path), str(tmp_path / "out")])
    tool.main()

    assert "--affix" in seen[0]
    assert "--unit-plugin" not in seen[0], seen[0]
