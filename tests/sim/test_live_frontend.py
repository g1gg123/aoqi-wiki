# -*- coding: utf-8 -*-
"""实时对手页（#/live）：纯函数自检 + 页面运行期自检（Node）+ 路由/顶栏/接口接线检查。

后端接口契约见任务 t3（service-dev）：`/api/live/{state,start,stop,detail,config}`。
本文件只跑前端自己的自检与静态接线检查，不启动 web_main.py、不读真实数据。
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


def _selftest(relative, expect):
    proc = subprocess.run([_node(), os.path.join(*relative.split("/"))],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "自检失败：%s\n%s" % (relative, out)
    assert expect in out, out


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/live/data.selftest.mjs）")
def test_live_data_selftest():
    """纯函数：命令号中文名、phase 文案与提示（口径：竞技场要点「查看守阵」、unsupported 不需要管理员）、
    状态卡行、对手列表（新到在前/自动选中）、阵型代码行（原样/本体）、载入试用模拟器右阵、
    下载文件名、轮询间隔（120 项断言）。"""
    _selftest("web/js/live/data.selftest.mjs", "通过 120/120")


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/live/pages.selftest.mjs）")
def test_live_page_runtime_selftest():
    """页面运行期自检（最小 DOM 桩 + fetch 桩）：状态卡与开始/停止监听、1 秒轮询与离开页面停、
    上一拍没回来就跳过、对手列表与自动选中 latest（手动选中后不打断）、九宫格/布阵信息/阵型代码与复制、
    官方配置懒加载与 503 提示、载入试用模拟器敌方、详情失败、空状态指引（竞技场要「查看守阵」、
    排位匹配成功推送）、页面文字里没有 null、客户端快捷下拉框（选 Air/自动识别后分别发
    `{title: "Air奥奇传说"}` 与 `{}`）（107 项断言）。"""
    _selftest("web/js/live/pages.selftest.mjs", "通过 107/107")


def test_live_route_topnav_and_api_helpers():
    """#/live 路由、顶栏入口、NAV_OF 高亮与 5 个接口辅助函数都注册了（原有页面一个不少）。"""
    main = _read("web", "js", "main.js")
    assert '"./live/home.js"' in main and '"live": liveHome' in main
    assert '"live": "live"' in main                       # NAV_OF：顶栏「实时对手」高亮
    for page in ('"sim": simHome', '"trial-replay": trialReplayHome', '"arena": arenaHome',
                 '"data": dataHome'):
        assert page in main, page                         # 旧页面不许被新路由挤掉
    html = _read("web", "index.html")
    assert 'href="#/live"' in html and "实时对手" in html
    for href in ('href="#/sim"', 'href="#/trial-replay"', 'href="#/arena"', 'href="#/data"'):
        assert href in html, href
    api = _read("web", "js", "api.js")
    for name in ("liveState:", "liveStart:", "liveStop:", "liveDetail:", "liveConfig:"):
        assert name in api, name
    for path in ('"/api/live/state"', '"/api/live/start"', '"/api/live/stop"',
                 '"/api/live/detail?key="', '"/api/live/config?key="'):
        assert path in api, path


def test_live_page_contract_and_read_only_wording():
    """页面接线：轮询与停止、载入试用模拟器敌方、复制失败提示、空状态指引、只读说明。"""
    page = _read("web", "js", "live", "home.js")
    for needle in ("api.liveState", "api.liveStart", "api.liveStop", "api.liveDetail", "api.liveConfig",
                   "setTimeout", "clearTimeout", "hashchange", "clearTimeout(timer)",
                   "setSide(1, normalizeSide(liveSide(detail, msg)))", 'location.hash = "#/sim"',
                   "开始监听", "停止监听", "加载官方配置", "复制失败", "下载对手 JSON",
                   "载入试用模拟器敌方", "竞技场", "排位赛", "匹配成功", "点开对手", "查看守阵",
                   "不会主动下发", "开始监听之后", "官方资源不可用", "只显示编号", "只读"):
        assert needle in page, needle
    # DOM 子节点一律走 util 的 el/fill（原生 append/replaceChildren 会把 null 插成文字）
    assert "document.createElement" not in page and "innerHTML" not in page
    # 页面不加载官方资源，也不碰后端工具层
    for gone in ("api.catalog(", "buildIndex(", "loadCatalog(", "tools/", "aoqi_sim", "aoqi_client"):
        assert gone not in page, gone
    # 口径（V2/V3）：竞技场不会主动下发，必须点「查看守阵」；unsupported 不提「需要管理员」
    assert "打开竞技场或排位赛就会自动出现对手" not in page
    assert "竞技场不会主动下发对手阵容" in page
    data = _read("web", "js", "live", "data.js")
    assert "打开竞技场或排位赛就会自动出现对手" not in data
    assert "不需要管理员权限" in data and "仅 Windows" in data
    assert "这台机器不能只读采集游戏窗口" not in data


def test_live_data_module_is_pure_and_has_commands():
    """纯函数模块不碰 DOM/官方资源；命令号表覆盖竞技场与排位赛的四条主要命令。"""
    data = _read("web", "js", "live", "data.js")
    for cmd in ('"16_24_A"', '"16_24_F"', '"16_6_2"', '"16_6_11"'):
        assert cmd in data, cmd
    for name in ("export function cmdLabel", "export function modeLabel", "export function phaseText",
                 "export function stateLines", "export function opponentRows", "export function codeRows",
                 "export function liveSide", "export function downloadName", "export function pollDelay"):
        assert name in data, name
    # 棋盘与配置文案复用排行榜守阵页的纯函数，不再抄一份
    assert 'from "../arena/data.js"' in data
    for gone in ("document.", "window.", "fetch(", "tools/", "assets"):
        assert gone not in data, gone


def test_live_styles_present():
    """状态卡与阵型代码的样式在 app.css 里；棋盘/卡片沿用守阵页的类名。"""
    css = _read("web", "app.css")
    for needle in (".live-status", ".live-code"):
        assert needle in css, needle
    page = _read("web", "js", "live", "home.js")
    for reused in ('class: "arena-list"', 'class: "arena-detail"', "arena-board", "arena-cell",
                   "arena-config-row", "arena-mini"):
        assert reused in page, reused


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/arena/data.selftest.mjs）")
def test_existing_frontend_selftests_unaffected():
    """现有前端自检不受影响（新增页面不改它们的公共部分）。"""
    _selftest("web/js/arena/data.selftest.mjs", "通过 148/148")
    _selftest("web/js/data/pages.selftest.mjs", "通过 92/92")
