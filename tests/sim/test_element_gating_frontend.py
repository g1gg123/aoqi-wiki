# -*- coding: utf-8 -*-
"""元能技按上阵元素师授予与多幻元技前端回归测试。

调用 Node 真实执行前端自检脚本 `web/js/sim/element-gating.selftest.mjs`，并核验前端代码结构约束。
"""
import io
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _node():
    return shutil.which("node")


def _read(*parts):
    with io.open(os.path.join(ROOT, *parts), encoding="utf-8") as stream:
        return stream.read()


@pytest.mark.skipif(_node() is None,
                    reason="环境里没有 node（保留命令：node web/js/sim/element-gating.selftest.mjs）")
def test_元能技与幻元技前端行为自检全部通过():
    proc = subprocess.run([_node(), os.path.join("web", "js", "sim", "element-gating.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "元能技/幻元技前端自检失败：\n" + out
    import re

    hit = re.search(r"^通过 (\d+)/(\d+)$", out, re.M)
    assert hit, "自检没有输出汇总行：\n" + out
    assert hit.group(1) == hit.group(2), "有失败项：\n" + out
    assert int(hit.group(2)) >= 6, "自检用例数变少了：\n" + out


def test_前端无写死技能号与raceId():
    for rel in [
        os.path.join("web", "js", "sim", "side.js"),
        os.path.join("web", "js", "sim", "editor.js"),
        os.path.join("web", "js", "sim", "grid.js"),
        os.path.join("web", "js", "sim", "meta.js"),
        os.path.join("web", "js", "sim", "pvp.js"),
    ]:
        source = _read(rel)
        for hardcoded in ["507396", "506496", "7396", "7447", "7560", "6496"]:
            assert hardcoded not in source, "%s 中包含写死的编号 %s" % (rel, hardcoded)


def test_编辑器向网格传入幻元技属性覆盖():
    source = _read("web", "js", "sim", "editor.js")
    assert "elementOverrides" in source, "editor.js 未计算或传递 elementOverrides"
    assert "renderGrid(" in source and "elementOverrides" in source


def test_PVP对手展示支持多条幻元技():
    source = _read("web", "js", "sim", "pvp.js")
    assert "self_elements" in source, "pvp.js 未处理 extra.self_elements 列表"


@pytest.mark.skipif(_node() is None,
                    reason="环境里没有 node（保留命令：node web/js/sim/editor-rail.selftest.mjs）")
def test_编辑器左侧官方头像图标栏自检全部通过():
    proc = subprocess.run([_node(), os.path.join("web", "js", "sim", "editor-rail.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "编辑器左侧图标栏自检失败：\n" + out
    assert "通过 1/1" in out, out
