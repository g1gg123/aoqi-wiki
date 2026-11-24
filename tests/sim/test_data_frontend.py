# -*- coding: utf-8 -*-
"""更新数据页（#/data）：纯函数自检 + 页面运行期自检（Node）+ 路由/接口/静态接线检查。

第 4 张卡「新精灵检测与自动建模」的自检在 web/js/model-sync.selftest.mjs（纯函数与挂载控制器），
页面级渲染与按钮状态在 web/js/data/pages.selftest.mjs。"""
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


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/data/jobs.selftest.mjs）")
def test_data_jobs_selftest():
    """纯函数：工具名与提醒文案、背包请求体、合并任务列表、运行中判定、完成/失败横幅（40 项断言）。"""
    _selftest("web/js/data/jobs.selftest.mjs", "通过 40/40")


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/data/pages.selftest.mjs）")
def test_data_page_runtime_selftest():
    """页面运行期自检（最小 DOM 桩 + fetch 桩）：两张工具卡与表单默认态、两个请求体、
    轮询与运行中/已完成/失败状态、合并任务表、任务目录、日志尾部、连点只认最后一次、
    离开页面停轮询、页面文字里没有 null；第 4 张「新精灵检测与自动建模」卡的状态摘要、
    缺口明细（NEW 标）、三个按钮的禁用态与请求体、运行中阶段与日志、点选任务看日志（92 项断言）。"""
    _selftest("web/js/data/pages.selftest.mjs", "通过 92/92")


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/model-sync.selftest.mjs）")
def test_model_sync_selftest():
    """新精灵检测与自动建模的纯函数 + 挂载控制器（113 项断言）：缺口计数与明细、可建模判定、
    提示条四态（运行中 / 刚热加载 / 有缺口 / 零噪音）、建模摘要、3 秒轮询与 dispose 清理。"""
    _selftest("web/js/model-sync.selftest.mjs", "通过 114/114")


def test_data_route_registered_and_home_entry():
    """主页第四个入口 + #/data 路由注册。"""
    main = _read("web", "js", "main.js")
    assert '"./data/home.js"' in main and '"data": dataHome' in main
    runs = _read("web", "js", "runs.js")
    assert "#/data" in runs and "▶ 更新数据" in runs
    # 首页原来的三个入口一个都不能少
    for href in ("#/trial-replay", "#/arena", "#/sim"):
        assert href in runs, href


def test_data_page_api_helpers_and_routes():
    """三条背包更新接口 + webserver 路由与注入点。"""
    api = _read("web", "js", "api.js")
    for name in ("rosterJobs:", "rosterJobLog:", "rosterJobStart:"):
        assert name in api, name
    server = _read("aoqi_sim", "webserver.py")
    for path in ('"/api/roster/jobs"', '"/api/roster/jobs/log"', '"/api/roster/jobs/start"'):
        assert path in server, path
    for helper in ("_roster_jobs_index", "_roster_jobs_log", "_roster_jobs_start", "_roster_job_dir"):
        assert helper in server, helper
    assert "ROSTER_JOB_RUNNER" in server and "ARENA_JOB_RUNNER" in server
    # 两处抓包共用 pktmon：同一时间只允许一个任务（跨两个任务目录判断）
    assert "_running_capture_job" in server
    assert "roster-jobs" in server and "arena-jobs" in server


def test_data_page_static_wiring():
    """页面静态接线：两张卡、提醒文案、两个开始按钮、轮询与日志区。"""
    page = _read("web", "js", "data", "home.js")
    for needle in ("更新排行榜守阵", "更新背包和仓库灵初精灵", "UAC", "clearInterval",
                   "api.arenaJobs", "api.arenaJobStart", "api.arenaJobLog",
                   "api.rosterJobs", "api.rosterJobStart", "api.rosterJobLog",
                   "同一时间只能跑一个任务", "点此刷新数据"):
        assert needle in page, needle
    # DOM 子节点一律走 util 的 el/fill（原生 append/replaceChildren 会把 null 插成文字）
    assert "document.createElement" not in page and "innerHTML" not in page
    jobs = _read("web", "js", "data", "jobs.js")
    for needle in ("按回车", "并入已有导出", "阵型代码应以 AQ 开头"):
        assert needle in jobs, needle
    # 样式：两张卡与日志区的类名都在 CSS 里
    css = _read("web", "app.css")
    for needle in (".data-cards", ".data-card", ".job-log"):
        assert needle in css, needle


def test_model_card_static_wiring():
    """第 4 张卡与 model-sync 的静态接线：接口名、无 DOM 字符串注入、样式类、两个模拟页挂载。"""
    api = _read("web", "js", "api.js")
    for name in ("modelStatus:", "modelJob:", "modelLog:", "startModelScan:",
                 "startModelBuild:", "reloadModel:"):
        assert name in api, name
    server = _read("aoqi_sim", "webserver.py")
    for path in ('"/api/model/status"', '"/api/model/sync"', '"/api/model/sync/log"',
                 '"/api/model/scan/start"', '"/api/model/build/start"', '"/api/model/reload"'):
        assert path in server, path
    page = _read("web", "js", "data", "home.js")
    for needle in ("新精灵检测与自动建模", "立即扫描新精灵", "一键自动建模", "热重载插件",
                   "启用智能体团队协作", "api.modelStatus", "api.startModelScan",
                   "api.startModelBuild", "api.reloadModel", "api.modelLog",
                   "http://127.0.0.1:3080", "clearInterval"):
        assert needle in page, needle
    # 红线：一律走 util 的 el/fill，不写 DOM 字符串、不直接造元素
    for source in (page, _read("web", "js", "model-sync.js"),
                   _read("web", "js", "sim", "home.js"), _read("web", "js", "sim", "editor.js")):
        assert "document.createElement" not in source and "innerHTML" not in source
        assert "insertAdjacentHTML" not in source and "outerHTML" not in source
    css = _read("web", "app.css")
    for needle in (".model-gaps", ".model-gap-list", ".data-new", ".model-job-row",
                   ".asset-sync.is-warn", ".asset-sync.is-muted"):
        assert needle in css, needle
    for relative in (("web", "js", "sim", "home.js"), ("web", "js", "sim", "editor.js")):
        source = _read(*relative)
        for needle in ("mountModelBanner", "modelSyncBar"):
            assert needle in source, (relative, needle)


def test_roster_wrapper_window_stays_visible():
    """包装器调用 roster_main（行为与命令行一致）；提权窗口必须可见，所以样式在 roster_jobs 里定。"""
    runner = _read("tools", "roster", "run_job.py")
    assert "roster_main.main(" in runner
    assert "is_admin" in runner                           # 非管理员直接写失败状态
    # 输出同时进日志与控制台（用户要在窗口里看着提示按回车）
    assert "_Tee" in runner and "sys.stdout" in runner
    assert "roster_argv(args)" in runner                  # 只透传给了的参数
    module = _read("aoqi_sim", "roster_jobs.py")
    assert 'window_style="Normal"' in module
    webjobs = _read("aoqi_sim", "webjobs.py")
    assert 'window_style="Minimized"' in webjobs          # 守阵抓取仍是最小化
    assert "run_job" in _read("tools", "roster", "__init__.py")


def test_data_page_spec_and_plan_exist():
    """设计与计划文档落盘（后续接手的人能看到口径）。"""
    spec = _read("docs", "superpowers", "specs", "2026-10-19-更新数据页-design.md")
    assert "更新数据页" in spec and "roster-jobs" in spec and "WindowStyle" in spec
    plan = _read("docs", "superpowers", "plans", "2026-10-19-更新数据页.md")
    assert "python -m pytest -q" in plan
