# -*- coding: utf-8 -*-
"""关联选择器修复（2026-10-11）的回归：前端行为自检 + 携带三类候选的后端口径。

前端部分用 Node 真实执行 `web/js/sim/link.selftest.mjs`（最小 DOM stub 驱动 editor.js 的
`mountLinkBox` 与 link.js / side.js）；后端部分核对 `/api/carry` 的 `modeled_kinds` 与
`carry.MODELED_KINDS` 是同一份「已建模种类」。

用户口径：界面「神使」是**携带入口的统称**，包含官方 CarryConfigXML 的神使（type 4）、
天觉召唤（8）、书灵（16）三类；主人资格 = 三类里任一类有官方候选；尚未建模的种类照常显示
真实名称与种类，但标「不可用」并禁用设定（`buildable` 只表示养成模板可构建，不等于可设定）。
"""
import os
import shutil
import subprocess

import pytest

from tests.sim.test_fifth_review_webserver import body_of, loader  # noqa: F401 - 复用合成 src 与 HTTP 脚手架
from tests.sim.test_webserver import get, sim_server

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _node():
    return shutil.which("node")


def _read(*parts):
    import io

    with io.open(os.path.join(ROOT, *parts), encoding="utf-8") as stream:
        return stream.read()


@pytest.mark.skipif(_node() is None,
                    reason="环境里没有 node（保留命令：node web/js/sim/link.selftest.mjs）")
def test_R1_R12_关联选择器前端行为自检全部通过():
    import re

    proc = subprocess.run([_node(), os.path.join("web", "js", "sim", "link.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "关联选择器前端自检失败：\n" + out
    hit = re.search(r"^通过 (\d+)/(\d+)$", out, re.M)
    assert hit, "自检没有输出汇总行：\n" + out
    assert hit.group(1) == hit.group(2), "有失败项：\n" + out
    assert int(hit.group(2)) >= 20, "自检用例数变少了：\n" + out


def test_编辑器真的调用_mountLinkBox_而不是自己留一份():
    """逻辑只有一份：编辑器把关联选择器交给 mountLinkBox + link.js 的 buildLinkView，旧 drawLink 闭包已删除。"""
    source = _read("web", "js", "sim", "editor.js")
    assert "mountLinkBox(box, {" in source and "LINK.buildLinkView(" in source
    assert "async function drawLink(" not in source
    for helper in ("carryOptionLabel", "carryOwnerRank", "carryOwnerEligible"):
        assert helper not in source, "候选名称/资格不该在编辑器里再写一份：" + helper


def test_携带入口的三类候选与已建模种类是后端口径():
    """`/api/carry` 三类候选都返回、并给出 modeled_kinds（前端据此禁用天觉召唤/书灵）。"""
    from aoqi_sim.carry import CARRY_KINDS, MODELED_KINDS

    assert CARRY_KINDS["4"]["kind"] == "神使"
    assert CARRY_KINDS["8"]["kind"] == "天觉召唤"
    assert CARRY_KINDS["16"]["kind"] == "书灵"
    assert MODELED_KINDS == ("神使", "天觉召唤", "书灵")
    from aoqi_sim import lineup

    assert lineup.MODELED_KINDS is MODELED_KINDS          # 校验与接口声明同一份，不再各写一份


@pytest.mark.parametrize("type_id, kind", [("4", "神使"), ("8", "天觉召唤"), ("16", "书灵")])
def test_carry_接口给出三类候选与_modeled_kinds(tmp_path, type_id, kind):
    from aoqi_sim.carry import build_carry

    def build():
        src, files = loader()()
        src["dictionary"]["3570"] = {"raceId": 3570, "groupRaceId": 0, "orgName": "[灵初]携带主人"}
        src["carry"] = build_carry([{"c": "3570", "ced": "7577", "type": type_id, "sdes": "官方说明"}],
                                   src["dictionary"])
        return src, files

    srv, base = sim_server(tmp_path, loader=build, program_dir=ROOT)
    try:
        data = body_of(get(base + "/api/carry?owner=3570"))
        assert data["available"] is True
        assert data["modeled_kinds"] == ["神使", "天觉召唤", "书灵"]
        assert [c["kind"] for c in data["candidates"]] == [kind]
        assert [c["kinds"] for c in data["candidates"]] == [[kind]]     # 单种类时 kinds 与 kind 一致
        assert data["candidates"][0]["modeled_races"] == ([7577] if kind == "神使" else [])
        assert data["candidates"][0]["name"] == "[灵初]乙"             # 候选带真实精灵名，不是玩法标签
        assert data["candidates"][0]["label"] in ("携同", "唤梦之湮", "不朽书灵")
    finally:
        srv.shutdown()
        srv.server_close()


def test_同一本体跨两种携带种类时_kinds_不丢信息(tmp_path):
    """按本体合并候选，但不同携带种类不能被合并掉（规格 C）：kinds 按官方 type 4/8/16 排序。"""
    from aoqi_sim.carry import KIND_ORDER, build_carry

    def build():
        src, files = loader()()
        src["dictionary"]["3570"] = {"raceId": 3570, "groupRaceId": 0, "orgName": "[灵初]携带主人"}
        src["carry"] = build_carry([
            {"c": "3570", "ced": "7577", "type": "8", "sdes": "唤梦之湮"},
            {"c": "3570", "ced": "7577", "type": "4", "sdes": "携同"},
        ], src["dictionary"])
        return src, files

    assert KIND_ORDER == ["神使", "天觉召唤", "书灵"]
    srv, base = sim_server(tmp_path, loader=build, program_dir=ROOT)
    try:
        data = body_of(get(base + "/api/carry?owner=3570"))
        assert len(data["candidates"]) == 1                      # 按本体去重
        assert data["candidates"][0]["kinds"] == ["神使", "天觉召唤"]
        assert data["candidates"][0]["kind"] in ("神使", "天觉召唤")   # 兼容字段仍给一个种类
        assert data["candidates"][0]["modeled_races"] == []  # 首行 type8：精确校验拒绝，前端也不得放行
    finally:
        srv.shutdown()
        srv.server_close()


def test_carry_表不可用时也给出_modeled_kinds(tmp_path):
    srv, base = sim_server(tmp_path, loader=loader(carry=False), program_dir=ROOT)
    try:
        data = body_of(get(base + "/api/carry?owner=6982"))
        assert data["available"] is False and data["candidates"] == []
        assert data["modeled_kinds"] == ["神使", "天觉召唤", "书灵"]
        assert "CarryConfigXML" in data["reason"]
    finally:
        srv.shutdown()
        srv.server_close()
