# -*- coding: utf-8 -*-
"""排行榜守阵页面（#/arena）：纯函数自检（Node）+ 页面/接口接线静态检查。"""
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


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/arena/data.selftest.mjs）")
def test_arena_data_selftest():
    """棋盘/覆盖率/榜单行/配置文案/载入模拟器敌方等纯函数行为（91 项断言）。"""
    proc = subprocess.run([_node(), os.path.join("web", "js", "arena", "data.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "守阵页纯函数自检失败：\n" + out
    assert "通过 91/91" in out, out


def test_arena_route_registered_and_home_entry():
    main = _read("web", "js", "main.js")
    assert '"./arena/home.js"' in main and '"arena": arenaHome' in main
    assert "#/arena" in _read("web", "js", "runs.js")


def test_arena_page_adds_config_endpoint_and_does_not_load_official_resources():
    """页面仍不调 catalog/buildIndex（详情不加载官方资源），配置另走 /api/arena/defend-config。"""
    page = _read("web", "js", "arena", "home.js")
    assert "api.arenaIndex" in page and "api.arenaTask" in page and "api.arenaDefend" in page
    assert "api.arenaDefendConfig" in page
    assert "api.catalog(" not in page and "buildIndex(" not in page and "loadCatalog(" not in page
    # 拿不到官方资源时退回编号显示，并给一行中文说明
    assert "官方资源不可用（" in page and "只显示编号" in page
    # 载入试用模拟器敌方：设场景 → 规范化右阵 → 跳 #/sim
    assert "setState({ scene: task.scene })" in page
    assert "setSide(1, normalizeSide(arenaSide(detail, task)))" in page
    assert 'location.hash = "#/sim"' in page
    # 空数据时给中文指引（管理员试点/全量）
    assert "pilot_run.cmd" in page and "sweep_all_run.cmd" in page


def test_arena_api_helpers_and_routes_registered():
    api = _read("web", "js", "api.js")
    for name in ("arenaIndex", "arenaTask", "arenaDefend", "arenaDefendConfig"):
        assert name + ":" in api, name
    server = _read("aoqi_sim", "webserver.py")
    for path in ('"/api/arena/index"', '"/api/arena/task"', '"/api/arena/defend"',
                 '"/api/arena/defend-config"'):
        assert path in server, path
    for helper in ("_resolve_opponent", "_arena_opponent", "_arena_data", "_arena_defend_config"):
        assert helper in server


def test_sim_home_accepts_arena_enemy_source():
    """模拟器右阵：预览查询串带 arena_*，来源校验接受 arena，卡片显示排行榜标签与入口。"""
    home = _read("web", "js", "sim", "home.js")
    assert "opponentQuery" in home and "arena_task" in home and "arena_uid" in home
    assert "rightPvp.pcap || rightPvp.arena" in home
    assert "从排行榜导入" in home and 'location.hash = "#/arena"' in home
    assert "pvpLabel(side.pvp)" in home
    # 预览缓存键要包含对手来源，否则换对手后仍复用旧面板
    assert "JSON.stringify(opp)" in home


def test_arena_side_helper_matches_sim_side_shape():
    """arenaSide 出来的结构能直接交给 normalizeSide（formation/extras/affix/pvp 字段齐全）。"""
    source = _read("web", "js", "arena", "data.js")
    for key in ("formation:", "affix:", "extras:", "scene_plugins_off:", "scene_plugins_add:", "pvp:"):
        assert key in source, key
