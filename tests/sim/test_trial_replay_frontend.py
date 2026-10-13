# -*- coding: utf-8 -*-
"""试用回放前端自检与集成测试：驱动 Node 纯函数自检，验证前端路由、接口与 DOM 安全约束。"""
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


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/trial-replay/samples.selftest.mjs）")
def test_trial_replay_samples_selftest():
    """用 Node 执行 samples.selftest.mjs，断言纯函数自检全部通过。"""
    script_path = os.path.join("web", "js", "trial-replay", "samples.selftest.mjs")
    proc = subprocess.run([_node(), script_path],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "前端自检失败：\n" + out
    assert "试用回放样本表自检通过" in out, out


def test_main_routes_include_trial_replay():
    """验证 main.js 注册了 trial-replay 与 trial-replay/study 路由。"""
    src = _read("web", "js", "main.js")
    assert '"trial-replay": trialReplayHome' in src
    assert '"trial-replay/study": trialReplayStudy' in src


def test_api_includes_trial_replay_endpoints():
    """验证 api.js 封装了试用回放的全部 6 个接口。"""
    src = _read("web", "js", "api.js")
    for name in ("trialInspect", "trialMatch", "trialRun", "trialRerun", "trialStudies", "trialSamples"):
        assert name in src, "api.js 缺少方法：%s" % name


def test_runs_includes_trial_replay_link():
    """验证首页 runs.js 包含试用回放入口。"""
    src = _read("web", "js", "runs.js")
    assert "#/trial-replay" in src
    assert "试用回放" in src


def test_no_inner_html_in_trial_replay_frontend():
    """约束验证：试用回放前端模块一律使用 DOM 工具，禁止使用 innerHTML。"""
    for file_name in ("samples.js", "home.js", "study.js"):
        content = _read("web", "js", "trial-replay", file_name)
        assert "innerHTML" not in content, "%s 中不应出现 innerHTML" % file_name
