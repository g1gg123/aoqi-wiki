# -*- coding: utf-8 -*-
"""第五点 Codex 修复复验 R08–R11 的前端回归：用 Node 执行 `web/js/sim/reverify.selftest.mjs` 的真实模块行为断言。"""
import io
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _node():
    return shutil.which("node")


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/sim/reverify.selftest.mjs）")
def test_R08_R11_前端行为自检全部通过():
    proc = subprocess.run([_node(), os.path.join("web", "js", "sim", "reverify.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "前端自检失败：\n" + out
    assert "通过 8/8" in out, out


def _read(*parts):
    with io.open(os.path.join(ROOT, *parts), encoding="utf-8") as stream:
        return stream.read()


def test_R10_编辑器的阵容改动走_hero_js():
    """乱序响应的保护逻辑在 hero.js（上面的 Node 自检驱动它）；编辑器必须真的用它，不能再自己写一份。"""
    source = _read("web", "js", "sim", "editor.js")
    assert "createHeroChange(" in source and "createHeroTracker(" in source
    assert "async function change(" not in source


def test_R11_单位设置预览与另存绑定实例():
    source = _read("web", "js", "sim", "unit.js")
    assert "instance_id: state.previewInstance" in source
    assert "state.previewInstance !== instanceNow()" in source       # 换实例后旧快照不能用于「从当前装备另存」
