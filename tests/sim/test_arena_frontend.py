# -*- coding: utf-8 -*-
"""排行榜守阵页面（#/arena、#/arena/stats）：纯函数自检 + 页面运行期自检（Node）+ 接线静态检查。"""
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
    """棋盘/覆盖率/榜单行/配置文案/抓取任务/出场统计等纯函数行为（133 项断言）。"""
    proc = subprocess.run([_node(), os.path.join("web", "js", "arena", "data.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "守阵页纯函数自检失败：\n" + out
    assert "通过 148/148" in out, out


def test_arena_route_registered_and_home_entry():
    main = _read("web", "js", "main.js")
    assert '"./arena/home.js"' in main and '"arena": arenaHome' in main
    assert "#/arena" in _read("web", "js", "runs.js")


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/arena/pages.selftest.mjs）")
def test_arena_pages_runtime_selftest():
    """页面运行期自检（最小 DOM 桩 + fetch 桩）：统计页渲染与排序、守阵页的「更新数据」入口、
    守阵详情的本体换算三态（加载中/换算后/资源不可用）。抓取面板已搬到 #/data（见 test_data_frontend）。"""
    proc = subprocess.run([_node(), os.path.join("web", "js", "arena", "pages.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "守阵页面运行期自检失败：\n" + out
    assert "通过 36/36" in out, out


def test_formation_code_exports_use_game_code():
    """试用模拟器导出与试用实验单都复制 `game_code`（游戏能导入的那一份）。"""
    editor = _read("web", "js", "sim", "editor.js")
    assert "data.game_code || data.code" in editor
    assert "data.game_warnings || []" in editor
    assert "api.encodeCode(side.formation, side.affix)" in editor
    result = _read("web", "js", "sim", "result.js")
    assert "data.game_code || data.code" in result
    assert "data.game_warnings" in result and "阵型代码提示：" in result
    # 内部宽松编码（PVP 镜像）不改
    assert "encodeFormation" in _read("web", "js", "sim", "side.js")
    api = _read("web", "js", "api.js")
    assert "affix === undefined || affix === null ? { formation } : { formation, affix }" in api


def test_arena_home_only_base_code_and_names():
    """守阵页只有一份代码（本体代码）：按钮按 base_applied + configState 决定可用性与灰字提示。"""
    page = _read("web", "js", "arena", "home.js")
    assert "code_skin_off" not in page and "复制（去皮肤）" not in page
    # 配置还在加载（base_applied 为假）时按钮禁用并提示正在换算本体
    assert "复制阵型代码（换算本体中…）" in page and "configState" in page
    # 资源不可用（配置接口失败）时按钮可用，并说明名称与代码可能含皮肤
    assert "官方资源不可用：名称与代码按记录原样，可能含皮肤" in page
    assert "游戏导入时按本体匹配你的背包精灵；没有的精灵会空着。" in page
    # 名字只显示本体名：棋盘删掉「本体：…」，名称列用配置里的本体名（页面不再调 nameWithBase）
    assert "本体：" not in page and "conf.base_name" in page and "nameWithBase" not in page
    # 配置成功后第一次详情不是本体版本时会再取一次详情，用第二次的结果渲染
    assert "!detail.base_applied" in page and page.count("api.arenaDefend(") >= 2
    server = _read("aoqi_sim", "webserver.py")
    # 资源已加载才顺手换算本体（loaded_src 不触发加载，/api/arena/defend 仍秒开）
    assert "sim.loaded_src()" in server
    assert "base_applied" in _read("aoqi_sim", "arena.py")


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


def test_arena_jobs_entry_helpers_routes_and_panel():
    """抓取任务的后端三条接口不变；抓取面板已搬到「更新数据」页（#/data），守阵页只留一个链接。"""
    api = _read("web", "js", "api.js")
    for name in ("arenaJobs:", "arenaJobStart:", "arenaJobLog:"):
        assert name in api, name
    server = _read("aoqi_sim", "webserver.py")
    for path in ('"/api/arena/jobs"', '"/api/arena/jobs/log"', '"/api/arena/jobs/start"'):
        assert path in server, path
    for helper in ("_arena_jobs_index", "_arena_jobs_log", "_arena_jobs_start", "_arena_job_dir"):
        assert helper in server, helper
    page = _read("web", "js", "arena", "home.js")
    assert "#/data" in page and "更新数据" in page and "updateLink" in page
    # 面板与轮询都搬走了：守阵页不再有抓取表单、开关与定时器
    for gone in ("jobsPanel", "收起抓取面板", "clearInterval"):
        assert gone not in page, gone
    for gone in ("api.arenaJobs", "api.arenaJobStart", "api.arenaJobLog"):
        assert gone not in page, gone


def test_sim_home_accepts_arena_enemy_source():
    """模拟器右阵：预览查询串带 arena_*，来源校验接受 arena/message，卡片显示来源标签与入口。"""
    home = _read("web", "js", "sim", "home.js")
    assert "opponentQuery" in home and "arena_task" in home and "arena_uid" in home
    # Phase 0：实时对手消息（#/live 载入）也是合法右阵来源，不再只认 pcap/arena
    assert "rightPvp.pcap || rightPvp.arena || rightPvp.message" in home
    assert "实时对手：" in home and "sourceLabel" in home
    assert "从排行榜导入" in home and 'location.hash = "#/arena"' in home
    assert "sourceLabel(side.pvp)" in home
    # 实时对手没有 GET 预览参数（整条消息只能随 POST /api/simulate 走）
    assert "if (pvp.message) return {};" in home
    # 开始战斗的请求体原样带场景与两方 Side（right 里含 pvp.message / 防御之力）
    assert "const body2 = { scene: st.scene, left: sideOf(0), right: sideOf(1), n: st.n, seed: st.seed };" in home
    # 预览缓存键要包含对手来源，否则换对手后仍复用旧面板
    assert "JSON.stringify(opp)" in home


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/live/p0.selftest.mjs）")
def test_live_pvp_entry_selftest():
    """实时对手 → PVP 模拟入口的纯函数自检：场景识别与防御之力 bi 透传（20 项）。"""
    proc = subprocess.run([_node(), os.path.join("web", "js", "live", "p0.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "实时对手 PVP 入口自检失败：\n" + out
    assert "通过 20/20" in out, out


def test_live_page_loads_pvp_scene_and_defense_buff():
    """#/live 载入模拟：自动带场景（排位赛/竞技场）与防御之力 bi，一键跳 #/sim。"""
    data = _read("web", "js", "live", "data.js")
    page = _read("web", "js", "live", "home.js")
    # 场景识别：排位赛固定、竞技场沿用传奇/默认经典
    assert "export function sceneFor" in data
    assert '"排位赛"' in data and '"经典竞技场"' in data and '"传奇竞技场"' in data
    # 防御之力：/api/live/detail 的 message 不带 16_6_2 的 bi，由 detail.extra.defense_buff 补进 message
    assert "defense_buff" in data and "msg.defense_buff" in data
    # 页面一次写入场景 + 右阵（不能先跳转再设场景，否则模拟首页仍按旧场景校验）
    assert "sceneFor(snap && snap.mode, getState().scene)" in page
    assert "setState({ scene, right: loaded })" in page
    assert "liveSide(detail, msg)" in page
    assert "载入试用模拟器敌方" in page
    # 与后端契约一致：POST /api/simulate 的 right.pvp.message 由 opponent_from_message 解析
    server = _read("aoqi_sim", "webserver.py")
    assert 'pvp.get("message")' in server and "opponent_from_message(message)" in server


def test_arena_side_helper_matches_sim_side_shape():
    """arenaSide 出来的结构能直接交给 normalizeSide（formation/extras/affix/pvp 字段齐全）。"""
    source = _read("web", "js", "arena", "data.js")
    for key in ("formation:", "affix:", "extras:", "scene_plugins_off:", "scene_plugins_add:", "pvp:"):
        assert key in source, key


def test_arena_stats_page_route_and_helpers():
    """出场统计页：新路由 + 接口 + 统计页用到的纯函数与返回守阵页链接。"""
    main = _read("web", "js", "main.js")
    assert '"./arena/stats.js"' in main and '"arena/stats": arenaStats' in main
    api = _read("web", "js", "api.js")
    assert "arenaStats:" in api and "/api/arena/stats" in api
    server = _read("aoqi_sim", "webserver.py")
    assert '"/api/arena/stats"' in server and "appearance_stats" in server
    page = _read("web", "js", "arena", "stats.js")
    assert "api.arenaStats" in page and "返回守阵页" in page and "#/arena/stats" in page
    for helper in ("percentText", "sortStats", "skinText", "taskCountsText"):
        assert helper in page, helper
    # 守阵页工具栏给出入口（带上当前 task 与 file）
    home = _read("web", "js", "arena", "home.js")
    assert "精灵出场统计" in home and "#/arena/stats" in home
