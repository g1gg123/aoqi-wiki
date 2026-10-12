# -*- coding: utf-8 -*-
"""布阵信息与装备界面优化的前端回归（规格 §3–§5，验收 U01–U11）。

1) 用 Node 执行 `web/js/sim/quota.selftest.mjs`：真实模块行为断言（renderGrid 真实渲染、
   元信息合并、三颗上限计数、原子替换、超限草稿文案），不是源码字符串匹配；
2) 再断言前端真的把这些入口接上（编辑器传 meta、单位设置用 quota、候选按位置许可过滤）。
"""
import io
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _node():
    return shutil.which("node")


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/sim/quota.selftest.mjs）")
def test_U01_U11_前端行为自检全部通过():
    proc = subprocess.run([_node(), os.path.join("web", "js", "sim", "quota.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "前端自检失败：\n" + out
    assert "通过 11/11" in out, out


def _read(*parts):
    with io.open(os.path.join(ROOT, *parts), encoding="utf-8") as stream:
        return stream.read()


def test_U01_U03_布阵格接入元信息且不在格子里逐只请求():
    grid = _read("web", "js", "sim", "grid.js")
    assert "elementLine(meta)" in grid and "specialLine(meta)" in grid     # 属性/基础 + 全部特殊职业
    assert "metaOf(o.meta" in grid                                          # 元信息由调用方传入
    assert "api.unitPreview" not in grid and "fetch(" not in grid           # 渲染阶段不发请求
    editor = _read("web", "js", "sim", "editor.js")
    assert "meta: metaIndex" in editor and "ensureSideMeta()" in editor
    home = _read("web", "js", "sim", "home.js")
    assert "meta: metaIndex" in home and "ensureMeta(metaIndex" in home


def test_U07_U11_单位设置用配额与位置许可():
    unit = _read("web", "js", "sim", "unit.js")
    assert "quotaFrom(preview" in unit and "canAddStar(q)" in unit
    assert "astrolabe_positions" in unit and "starCandidates(" in unit
    assert "setStarAt(" in unit and "removeStarAt(" in unit and "clearStars(" in unit
    assert "查看完整效果" in unit                                            # 展开详情不靠 hover
    assert "sim-equip-cards" in unit                                        # 分组卡片布局
    assert "配置超限，仅供查看" in unit                                       # 超限草稿的明确状态
    css = _read("web", "app.css")
    assert "minmax(240px, 1fr)" in css                                      # 装备卡自适应网格
    assert "min(880px, calc(100vw - 32px))" in css                           # 弹窗宽度上限
    assert ".sim-unit .unit-meta" in css                                     # 格子多层信息


def test_首页中间列限宽_长文案不能把阵卡挤爆():
    """回归：中间操作列曾经是 `auto`，长文案会把左右阵卡挤成一条竖线、右卡顶出视口。

    现在列宽必须写死上限（`minmax(0, 300px)`），首页只渲染最多两条短原因、完整原因进按钮提示。
    """
    css = _read("web", "app.css")
    assert "minmax(0, 300px)" in css, "中间列没有限宽，长文案会再次把阵卡挤爆"
    assert ".sim-mid" in css and ".sim-reasons" in css
    home = _read("web", "js", "sim", "home.js")
    assert '"sim-mid"' in home and '"sim-reasons"' in home
    assert "reasons.slice(0, 2)" in home, "中间列必须只显示前两条短原因"
    assert "sim-sides" in home
    assert "quotaText(quota)" not in home, "首页不该再把后端整段长文案塞进中间列"
