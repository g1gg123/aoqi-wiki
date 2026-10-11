# -*- coding: utf-8 -*-
"""tools/regen_trial_inputs.py：第二次装配（带手工养成插件）失败时不得留下第一次装配的半成品输入。

第五点复验的 89 场回归里，t3-5、trial-11-2 的第二次装配撞上本机偶发进程异常，
第一次装配写下的文件（不含手工插件）被留下当作新输入重放，逐点相等因此掉了 44 段。
"""
import importlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _tool():
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    try:
        return importlib.import_module("regen_trial_inputs")
    finally:
        sys.path.pop(0)


def test_第二次装配失败时删除半成品输出(tmp_path, monkeypatch):
    tool = _tool()
    old = {"units": [{"uid": "0:1", "plugins": ["词条:灵初被动"]}], "sources": {}}
    old_path = tmp_path / "old.json"
    old_path.write_text(json.dumps(old), encoding="utf-8")
    calls = []

    def fake_generate(code, insp, n, out, extra):
        calls.append(extra)
        if len(calls) == 1:                      # 第一次装配成功，并多出一个需要去掉的星神插件
            new = {"units": [{"uid": "0:1", "plugins": ["词条:灵初被动", "星神:诛敌不息"]}]}
            with open(out, "w", encoding="utf-8") as stream:
                json.dump(new, stream)
            return new
        raise RuntimeError("偶发进程异常")       # 第二次（带 --unit-plugin）失败

    monkeypatch.setattr(tool, "_generate", fake_generate)
    out_root = tmp_path / "inputs"
    monkeypatch.setattr(tool, "CASES", [("case-1", str(old_path), "insp.json", 1)])
    monkeypatch.setattr(sys, "argv", ["regen_trial_inputs.py", ROOT, str(out_root)])
    tool.main()

    assert len(calls) == 2 and "--unit-plugin" in calls[1]
    assert not (out_root / "case-1.json").exists(), "失败的场次留下了不含手工插件的半成品输入"
    report = json.loads((out_root / "regen-report.json").read_text(encoding="utf-8"))
    assert "error" in report["case-1"]
