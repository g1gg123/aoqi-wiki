# -*- coding: utf-8 -*-
"""新精灵自动探测与一键自动建模：`aoqi_sim/model_jobs.py` + `/api/model/*` + 热重载 + 端到端沙箱。

全部用合成目录与假函数：不联网、不读真实 `plugins/`（热重载用例会临时重载，`finally` 里恢复）、
**不真起 FFDec / dsh 子进程**（模块级注入点 `webserver.MODEL_JOB_RUNNER` 一律换成假 runner）。
唯一真起子进程的是 `tools/model/run_job.py --kind build` 的三条端到端用例——它们跑的是
临时目录 + 假 dsh 脚本（一个普通的 .py，只写 JSON 然后退出）。
"""
import inspect
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from aoqi_sim import assemble, heroes, model_jobs, model_sync, webserver   # noqa: E402
from aoqi_sim.webserver import SimContext, make_server                    # noqa: E402
from tests.sim.test_webserver import WEB_DIR, get                         # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
STATUS = {"selector": "自身身前相邻1位精灵", "reason": "测试用"}


# ---------------------------------------------------------------- 合成环境


def write_json(path, data):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


def read_json(path):
    with open(path, "r", encoding="utf-8") as stream:
        return json.load(stream)


def read_bytes(path):
    with open(path, "rb") as stream:
        return stream.read()


def write_text(path, text):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(text)


def plugin_data(plugin_id, name, *, status="待验证", register=None, races=(900001,),
                companion=None, hero=None, note=None):
    data = {"id": plugin_id, "name": name, "status": status,
            "source": {"kind": "官方天命", "text": "测试用原文"},
            "triggers": [{"when": "开战", "target": "自身",
                          "do": [{"effect": "加状态", "name": "测试状态", "tags": ["正面"],
                                  "duration": {"unit": "受击", "left": 1}}]}]}
    if register is not None:
        data["register"] = [{"races": list(races), "text": register}]
    if companion is not None:
        data["companion"] = companion
    if hero is not None:
        data["hero"] = hero
    if note is not None:
        data["note"] = note
    return data


def write_plugin(path, plugin_id, name, **kwargs):
    data = plugin_data(plugin_id, name, **kwargs)
    write_json(path, data)
    return data


def make_program(tmp_path, *, plugins=True):
    """合成程序目录：plugins/（可关）、cache/、output/lingchu.json、一个源码文件。"""
    program = os.path.join(str(tmp_path), "prog")
    os.makedirs(os.path.join(program, "cache"), exist_ok=True)
    os.makedirs(os.path.join(program, "output"), exist_ok=True)
    if plugins:
        write_plugin(os.path.join(program, "plugins", "entries", "灵初被动.json"),
                     "词条:灵初被动", "灵初被动", status="文档确认")
    write_text(os.path.join(program, "aoqi_sim", "mod.py"), "VALUE = 1\n")
    return program


def lingchu_fixture():
    """两份合成图鉴：900001 有一条未建模天命子句，900002 已覆盖。"""
    def skill(category, skill_id, desc):
        return {"category": category, "skill_id": str(skill_id), "name": category, "desc": desc}

    return {"version": "v-test", "generated_at": "2026-11-24", "spirits": [
        {"race_id": 900001, "name": "测试精灵", "quality": "SS", "skills": [
            skill("普通技", 190001, "攻击1位精灵，造成200%攻击伤害"),
            skill("超杀技", 290001, "攻击1位精灵，造成300%攻击伤害"),
            skill("神运技", 990001, "战斗开始时，随机获得1种效果")]},
        {"race_id": 900002, "name": "已覆盖精灵", "quality": "A", "skills": [
            skill("普通技", 190002, "攻击1位精灵，造成200%攻击伤害"),
            skill("超杀技", 290002, "攻击2位精灵，造成300%攻击伤害"),
            skill("神运技", 990002, "出手后，获得50点气势")]},
    ]}


def scan_state_fixture():
    return {"schema": "aoqi/model-sync/1", "job_id": "20261124-100000", "finished": 1000.0,
            "version": "v-test", "generated_at": "2026-11-24",
            "race_ids": [900001, 900002], "offline_fallback": False,
            "gaps": {"total": 2, "covered": 1, "partial": 0, "unmodeled": 1,
                     "added_races": [900001, 900002],
                     "auto_candidates": [{"race_id": 900001, "name": "测试精灵",
                                          "quality": "SS", "is_new": True,
                                          "clauses": ["天命：战斗开始时，随机获得1种效果"],
                                          "entries": [], "hero_gaps": []}],
                     "manual_only": []}}


def build_program(tmp_path, *, with_lingchu=True, with_state=True, plugins=True):
    """端到端沙箱：程序目录 + 图鉴 + 扫描状态 + 受保护插件 + 源码。"""
    program = make_program(tmp_path, plugins=plugins)
    if with_lingchu:
        write_json(os.path.join(program, "output", "lingchu.json"), lingchu_fixture())
    if with_state:
        job_dir = model_jobs.jobs_dir(os.path.join(program, "cache"))
        os.makedirs(job_dir, exist_ok=True)
        write_json(os.path.join(job_dir, "scan-state.json"), scan_state_fixture())
    return program


def model_context(program):
    """只读资产都在 program 下的 SimContext；loader 一被调用就报错（接口不许加载官方资源）。"""
    def loader():                                       # pragma: no cover - 被调到就是错
        raise AssertionError("建模接口不应加载官方资源（SimContext.src()）")

    return SimContext(program, os.path.join(program, "cache"), 8001, loader=loader,
                      roster_dir=program, capture_dir=program)


def model_server(tmp_path, program, *, auto=False):
    root = os.path.join(str(tmp_path), "output-root")
    os.makedirs(root, exist_ok=True)
    srv = make_server(root, 0, WEB_DIR, program, sim=model_context(program),
                      model_scan_auto=auto)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def serve_thread(srv):
    """起 serve_forever 线程（`shutdown()` 必须等这个循环跑过，否则会一直等下去）。"""
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def post(url, body, origin=None, content_type="application/json"):
    headers = {"Content-Type": content_type}
    if origin:
        headers["Origin"] = origin
    data = (body if isinstance(body, bytes) else json.dumps(body)).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with OPENER.open(request) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class FakeRunner(object):
    """假的启动器：只记录命令行，绝不真起进程。"""

    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, args, need_admin):
        self.calls.append((list(args), need_admin))
        if self.error is not None:
            raise self.error
        return None


@pytest.fixture(autouse=True)
def restore_registries():
    """热重载会改模块级注册表：每个用例结束后恢复，避免污染其它测试文件。"""
    plugins = dict(assemble.SPIRIT_PLUGINS)
    on_clause = set(assemble.ON_CLAUSE_PLUGINS)
    requirements = dict(assemble.SPIRIT_REQUIREMENTS)
    companions = dict(assemble.SPIRIT_COMPANIONS)
    companions_obj, requirements_obj = assemble.SPIRIT_COMPANIONS, assemble.SPIRIT_REQUIREMENTS
    hero = dict(heroes.HERO_PLUGINS)
    base_races = assemble._BASE_HANDLER_RACES
    yield
    assemble.SPIRIT_PLUGINS = plugins
    assemble.ON_CLAUSE_PLUGINS = on_clause
    requirements_obj.clear()
    requirements_obj.update(requirements)
    companions_obj.clear()
    companions_obj.update(companions)
    assemble.SPIRIT_REQUIREMENTS = requirements_obj
    assemble.SPIRIT_COMPANIONS = companions_obj
    heroes.HERO_PLUGINS = hero
    assemble._BASE_HANDLER_RACES = base_races


def job_dir_of(program):
    return model_jobs.jobs_dir(os.path.join(program, "cache"))


def write_job_state(program, job_id, kind="scan", **extra):
    state = {"job_id": job_id, "kind": kind, "args": {}, "pid": None,
             "started": time.time(), "finished": time.time(), "exit_code": 0,
             "pending": None}
    state.update(extra)
    write_json(os.path.join(job_dir_of(program), job_id + ".json"), state)
    return state


# ---------------------------------------------------------------- 纯函数：开关 / dsh


def test_jobs_dir_and_vocabulary():
    assert model_jobs.jobs_dir("C:/x/cache") == os.path.abspath(os.path.join("C:/x/cache", "model-jobs"))
    assert set(model_jobs.KINDS) == {"scan", "build"}
    assert model_jobs.KINDS["scan"] and model_jobs.KINDS["build"]
    assert (model_jobs.MIN_TIMEOUT, model_jobs.DEFAULT_TIMEOUT, model_jobs.MAX_TIMEOUT) == (300, 1800, 3600)


@pytest.mark.parametrize("value, expected", [
    (None, True), ("", True), ("1", True), ("0", False), ("false", False), ("OFF", False),
    (" no ", False), ("yes", True)])
def test_auto_scan_enabled(value, expected):
    env = {} if value is None else {model_jobs.AUTO_SCAN_ENV: value}
    assert model_jobs.auto_scan_enabled(env) is expected


def test_dsh_script_path_env_override(tmp_path, monkeypatch):
    assert model_jobs.dsh_script_path({}) == model_jobs.DEFAULT_DSH_SCRIPT
    assert model_jobs.dsh_script_path({model_jobs.DSH_SCRIPT_ENV: "  "}) == model_jobs.DEFAULT_DSH_SCRIPT
    custom = str(tmp_path / "d.py")
    assert model_jobs.dsh_script_path({model_jobs.DSH_SCRIPT_ENV: custom}) == custom
    monkeypatch.setenv(model_jobs.DSH_SCRIPT_ENV, custom)
    assert model_jobs.dsh_script_path() == custom


def test_dsh_availability_matrix(tmp_path):
    script = str(tmp_path / "d.py")
    bridge = str(tmp_path / "dispatch-bridge.json")
    env = {model_jobs.DSH_SCRIPT_ENV: script}
    missing = model_jobs.dsh_availability(env, bridge_path=bridge)
    assert missing["available"] is False and missing["script_present"] is False
    assert "找不到 dsh 派发脚本" in missing["reason"]
    write_text(script, "print(1)\n")
    no_bridge = model_jobs.dsh_availability(env, bridge_path=bridge)
    assert no_bridge["available"] is False and no_bridge["bridge_present"] is False
    assert "网页桥接还没登记" in no_bridge["reason"]
    write_text(bridge, "{}")
    ready = model_jobs.dsh_availability(env, bridge_path=bridge)
    assert ready["available"] is True and ready["reason"] is None
    assert "不启动任何进程" in ready["note"]
    both = model_jobs.dsh_availability({model_jobs.DSH_SCRIPT_ENV: str(tmp_path / "无.py")},
                                       bridge_path=str(tmp_path / "无.json"))
    assert both["available"] is False and "也没有" in both["reason"]


# ---------------------------------------------------------------- 纯函数：参数校验


def test_validate_start_scan_defaults():
    assert model_jobs.validate_start("scan", None) == {"kind": "scan", "offline": False,
                                                       "force": False}
    assert model_jobs.validate_start("scan", {"offline": True, "force": True}) == {
        "kind": "scan", "offline": True, "force": True}


def test_validate_start_build_defaults():
    assert model_jobs.validate_start("build", {}) == {
        "kind": "build", "races": [], "agent_team": False, "timeout": 1800}
    assert model_jobs.validate_start("build", {"races": [7700, 7692, 7700], "agent_team": True,
                                               "timeout": 600}) == {
        "kind": "build", "races": [7700, 7692], "agent_team": True, "timeout": 600}
    assert model_jobs.validate_start("build", {"races": []})["races"] == []


@pytest.mark.parametrize("kind, body", [
    ("nope", {}), ("scan", "不是对象"), ("scan", []),
    ("scan", {"offline": "true"}), ("scan", {"force": 1}),
    ("build", {"races": "7700"}), ("build", {"races": [True]}), ("build", {"races": [0]}),
    ("build", {"races": [7700.5]}), ("build", {"agent_team": "yes"}),
    ("build", {"timeout": 299}), ("build", {"timeout": 3601}), ("build", {"timeout": "1800"}),
])
def test_validate_start_rejects_bad_input(kind, body):
    with pytest.raises(ValueError):
        model_jobs.validate_start(kind, body)


# ---------------------------------------------------------------- 纯函数：状态 / 报告


def test_job_state_renames_pending_to_starting(tmp_path):
    state = {"job_id": "j1", "kind": "scan", "started": time.time(), "pending": True,
             "pid": None, "finished": None, "exit_code": None}
    assert model_jobs.job_state(state) == "启动中"
    state.update({"pid": 1, "pending": None})
    assert model_jobs.job_state(state, alive_fn=lambda pid: True) == "运行中"
    assert model_jobs.job_state(state, alive_fn=lambda pid: False) == "中断"
    state.update({"finished": time.time(), "exit_code": 0})
    assert model_jobs.job_state(state) == "已结束"
    state.update({"exit_code": 6})
    assert model_jobs.job_state(state) == "失败"


def test_list_jobs_ignores_summary_and_report_files(tmp_path):
    program = make_program(tmp_path)
    directory = job_dir_of(program)
    os.makedirs(directory, exist_ok=True)
    write_json(os.path.join(directory, "scan-state.json"), {"race_ids": []})
    write_json(os.path.join(directory, "latest-scan.json"), {"job_id": "scan-state"})
    write_json(os.path.join(directory, "j1.report.json"), {"job_id": "j1", "kind": "scan"})
    write_job_state(program, "j1", "scan")
    write_job_state(program, "j2", "build", started=time.time() + 10)
    jobs = model_jobs.list_jobs(directory, limit=None)
    assert [item["job_id"] for item in jobs] == ["j2", "j1"]
    assert model_jobs.list_jobs(directory, limit=1)[0]["job_id"] == "j2"
    assert model_jobs.running_job(jobs) is None


def test_job_text_and_summary(tmp_path):
    running = {"job_id": "j1", "kind": "build", "state": "运行中",
               "progress": {"stage": "dsh"}}
    assert model_jobs.job_text(running) == "正在dsh 自动建模…"
    assert model_jobs.job_text({"state": "启动中"}) == "正在启动（等子进程接管）…"
    assert "退出码 6" in model_jobs.job_text({"state": "失败", "exit_code": 6, "error": "门禁"})
    assert model_jobs.job_text({"state": "已结束"}) == "已结束"
    summary = model_jobs.job_summary(dict(running, pid=1, started=1.0))
    assert summary["job_id"] == "j1" and summary["text"] == "正在dsh 自动建模…"
    assert model_jobs.job_summary(None) is None


def test_report_of_and_summaries(tmp_path):
    directory = os.path.join(str(tmp_path), "jobs")
    report = {"schema": model_sync.SCHEMA, "kind": "scan", "job_id": "j1", "started": 10.0,
              "finished": 20.0, "exit_code": 0, "changed": True,
              "resources": {"version": "v2", "version_before": "v1", "offline_fallback": True,
                            "lingchu_written": True},
              "added_races": [7700], "new_spirits": [{"race_id": 7700, "name": "新"}],
              "gaps": {"total": 2, "covered": 1, "partial": 0, "unmodeled": 1,
                       "auto_candidates": 1, "manual_only": 0}}
    write_json(os.path.join(directory, "j1.report.json"), report)
    # 没有 latest-scan.json 时退到「最新一份 kind 匹配的 <id>.report.json」
    assert model_jobs.report_of(directory)["job_id"] == "j1"
    assert model_jobs.report_of(directory, "j1")["job_id"] == "j1"
    assert model_jobs.report_of(directory, None, "scan")["job_id"] == "j1"
    assert model_jobs.report_of(directory, None, "build") is None
    with pytest.raises(ValueError):
        model_jobs.report_of(directory, "../x")
    summary = model_jobs.summarize_scan(report)
    assert summary["version"] == "v2" and summary["auto_candidates"] == 1
    assert summary["checked_at"] and summary["offline_fallback"] is True
    assert model_jobs.summarize_scan(None) is None


def test_summarize_build_and_scan_state_summary():
    report = {"kind": "build", "job_id": "b1", "started": 1.0, "finished": 2.0, "exit_code": 0,
              "changed": True, "reloaded_needed": True,
              "targets": [{"race_id": 7700, "name": "新"}],
              "added_files": ["plugins/spirits/SS/7700-新.json"], "modified_files": [],
              "dsh": {"session_id": "s-1"},
              "gates": {"scope": {"ok": True}, "static": {"ok": True},
                        "pytest": {"ok": True, "skipped": True}, "coverage": {"ok": True}},
              "before_after": {"auto_candidates_before": 1, "auto_candidates_after": 0}}
    summary = model_jobs.summarize_build(report)
    assert summary["reloaded_needed"] is True and summary["dsh_session_id"] == "s-1"
    assert summary["gates"] == {"scope": True, "static": True, "pytest": True, "coverage": True}
    assert summary["added_files"] == ["plugins/spirits/SS/7700-新.json"]
    state = scan_state_fixture()
    state["finished"] = 1000.0
    scan = model_jobs.scan_state_summary(state)
    assert scan["race_ids"] == 2 and scan["auto_candidates"] == 1
    assert scan["covered"] == 1 and scan["unmodeled"] == 1
    assert model_jobs.scan_state_summary(None) is None


def test_reload_candidate_matrix(tmp_path):
    directory = os.path.join(str(tmp_path), "jobs")
    os.makedirs(directory, exist_ok=True)
    assert model_jobs.reload_candidate(directory) is None
    write_json(os.path.join(directory, "latest-build.json"),
               {"kind": "build", "job_id": "b1", "exit_code": 0, "finished": 20.0,
                "added_files": ["plugins/spirits/SS/1-x.json"], "changed": True})
    candidate = model_jobs.reload_candidate(directory, {"version": 0, "job_id": None})
    assert candidate["job_id"] == "b1" and candidate["kind"] == "build"
    assert model_jobs.reload_candidate(directory, {"job_id": "b1"}) is None
    write_json(os.path.join(directory, "latest-build.json"),
               {"kind": "build", "job_id": "b2", "exit_code": 6, "finished": 30.0,
                "added_files": ["plugins/spirits/SS/1-x.json"]})
    assert model_jobs.reload_candidate(directory) is None      # 失败的任务不触发重载
    write_json(os.path.join(directory, "latest-scan.json"),
               {"kind": "scan", "job_id": "s1", "exit_code": 0, "finished": 40.0,
                "added_races": [7700]})
    assert model_jobs.reload_candidate(directory)["job_id"] == "s1"
    write_json(os.path.join(directory, "latest-scan.json"),
               {"kind": "scan", "job_id": "s2", "exit_code": 0, "finished": 50.0})
    assert model_jobs.reload_candidate(directory) is None    # 最新一次扫描没变化 → 不重载


def test_status_summary_shape(tmp_path):
    program = build_program(tmp_path)
    directory = job_dir_of(program)
    write_json(os.path.join(directory, "latest-build.json"),
               {"kind": "build", "job_id": "b1", "exit_code": 0, "finished": 20.0,
                "added_files": ["plugins/spirits/SS/1-x.json"]})
    status = model_jobs.status_summary(program, os.path.join(program, "cache"), enabled=False,
                                       running=None, reload_state={"version": 2, "job_id": None},
                                       environ={model_jobs.DSH_SCRIPT_ENV: str(tmp_path / "无.py")})
    assert status["auto_scan_enabled"] is False
    assert status["dsh"]["available"] is False
    assert status["scan"]["known"] is True and status["scan"]["state"]["race_ids"] == 2
    assert status["last_build"]["job_id"] == "b1"
    assert status["reload"]["version"] == 2
    assert any("自动探测已关闭" in text for text in status["notes"])
    assert any("dsh" in text or "派发脚本" in text for text in status["notes"])
    assert any("尚未热重载" in text for text in status["notes"])
    assert status["job_dir"] == os.path.abspath(directory)
    empty = model_jobs.status_summary(program, os.path.join(program, "cache"), enabled=True,
                                      running=None, environ={model_jobs.DSH_SCRIPT_ENV: "x"})
    assert empty["running"] is None and empty["kinds"] == model_jobs.KINDS


def test_status_summary_scan_gaps_detail(tmp_path):
    """`scan.gaps` 把缺口明细逐条透出（前端数据页要列「可一键 / 需人工」两张清单）。

    有 `scan-state.json` 时原样给出两条清单（条目结构 = `model_sync.classify_gaps`）；
    没有时是两个空列表——**不能省略键**（前端直接读，缺键会 TypeError）。
    """
    program = build_program(tmp_path)
    status = model_jobs.status_summary(program, os.path.join(program, "cache"), enabled=True,
                                       running=None, environ={model_jobs.DSH_SCRIPT_ENV: "x"})
    fixture = scan_state_fixture()["gaps"]
    assert status["scan"]["gaps"]["auto_candidates"] == fixture["auto_candidates"]
    assert status["scan"]["gaps"]["manual_only"] == fixture["manual_only"] == []
    # 已有字段一个都不能少（只追加，不改）
    for key in ("known", "state", "report"):
        assert key in status["scan"], key

    bare = build_program(tmp_path / "bare", with_state=False)
    fresh = model_jobs.status_summary(bare, os.path.join(bare, "cache"), enabled=True,
                                      running=None, environ={model_jobs.DSH_SCRIPT_ENV: "x"})
    assert fresh["scan"]["gaps"] == {"auto_candidates": [], "manual_only": []}
    assert fresh["scan"]["known"] is False and fresh["scan"]["state"] is None


# ---------------------------------------------------------------- 纯函数：启动命令行


def test_launch_scan_command(tmp_path):
    program = make_program(tmp_path)
    runner = FakeRunner()
    command = model_jobs.launch(program, os.path.join(program, "cache"), "j1", "scan",
                                {"out": os.path.join(program, "output"), "offline": True,
                                 "force": True}, runner=runner)
    assert runner.calls == [(command, False)]
    assert os.path.join("tools", "model", "run_job.py") in command[1]
    assert command[command.index("--kind") + 1] == "scan"
    assert command[command.index("--cache") + 1] == os.path.join(program, "cache")
    assert command[command.index("--program-dir") + 1] == os.path.abspath(program)
    assert "--offline" in command and "--force" in command


def test_launch_build_command(tmp_path):
    program = make_program(tmp_path)
    runner = FakeRunner()
    command = model_jobs.launch(program, os.path.join(program, "cache"), "j2", "build",
                                {"out": os.path.join(program, "output"), "races": [7700, 7692],
                                 "timeout": 600, "agent_team": True,
                                 "dsh_script": "C:/x/d.py"}, runner=runner)
    assert command[command.index("--kind") + 1] == "build"
    assert command[command.index("--races") + 1] == "7700,7692"
    assert command[command.index("--timeout") + 1] == "600"
    assert command[command.index("--dsh-script") + 1] == "C:/x/d.py"
    assert "--agent-team" in command and "--offline" not in command


# ---------------------------------------------------------------- HTTP 接口


def test_api_model_status(tmp_path):
    program = build_program(tmp_path)
    srv, base = model_server(tmp_path, program)
    try:
        status, _, body = get(base + "/api/model/status")
        data = json.loads(body)
        assert status == 200
        for key in ("auto_scan_enabled", "dsh", "running", "scan", "last_build", "reload",
                    "notes", "jobs", "kinds", "job_dir"):
            assert key in data, key
        assert data["auto_scan_enabled"] is False      # make_server 默认关
        assert data["scan"]["state"]["race_ids"] == 2
        assert data["reload"]["version"] == 0
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_model_status_auto_reloads_new_plugin(tmp_path):
    """最新一次成功的建模还没重载时，status 会顺手热重载并把 job_id 记下来。"""
    program = build_program(tmp_path)
    write_plugin(os.path.join(program, "plugins", "spirits", "SS", "900001-自动.json"),
                 "精灵:900001:自动", "自动", status="待验证",
                 register="战斗开始时，随机获得1种效果", races=(900001,))
    write_json(os.path.join(job_dir_of(program), "latest-build.json"),
               {"kind": "build", "job_id": "b9", "exit_code": 0, "finished": time.time(),
                "added_files": ["plugins/spirits/SS/900001-自动.json"], "changed": True})
    srv, base = model_server(tmp_path, program)
    try:
        status, _, body = get(base + "/api/model/status")
        data = json.loads(body)
        assert status == 200
        assert data["reload"]["version"] == 1 and data["reload"]["job_id"] == "b9"
        assert 900001 in assemble.SPIRIT_PLUGINS
        assert model_jobs.reload_candidate(job_dir_of(program), data["reload"]) is None
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_model_sync_and_log(tmp_path):
    program = build_program(tmp_path, with_state=False)
    srv, base = model_server(tmp_path, program)
    directory = job_dir_of(program)
    try:
        assert get(base + "/api/model/sync")[0] == 404
        assert get(base + "/api/model/sync?job=..%2Fx")[0] == 400
        assert get(base + "/api/model/sync?job=unknown")[0] == 404
        write_job_state(program, "j1", "scan", exit_code=0, progress={"stage": "done"})
        status, _, body = get(base + "/api/model/sync?job=j1")
        data = json.loads(body)
        assert status == 200 and data["job_id"] == "j1" and data["state"] == "已结束"
        assert data["text"] == "已结束" and data["reload"]["version"] == 0
        assert get(base + "/api/model/sync/log")[0] == 400
        assert get(base + "/api/model/sync/log?id=j1")[0] == 404
        assert get(base + "/api/model/sync/log?id=j1&lines=abc")[0] == 400
        write_text(os.path.join(directory, "j1.log"), "第一行\n第二行\n第三行\n")
        status, _, body = get(base + "/api/model/sync/log?id=j1&lines=2")
        assert json.loads(body) == {"job_id": "j1", "lines": ["第二行", "第三行"]}
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_model_scan_start_and_mutex(tmp_path, monkeypatch):
    program = build_program(tmp_path, with_state=False)
    runner = FakeRunner()
    monkeypatch.setattr(webserver, "MODEL_JOB_RUNNER", runner)
    srv, base = model_server(tmp_path, program)
    try:
        status, data = post(base + "/api/model/scan/start", {"offline": True})
        assert status == 200 and data["kind"] == "scan" and data["state"] == "启动中"
        command = runner.calls[0][0]
        assert runner.calls[0][1] is False
        assert "--kind" in command and command[command.index("--kind") + 1] == "scan"
        assert "--offline" in command
        state_path = os.path.join(job_dir_of(program), data["job_id"] + ".json")
        state = read_json(state_path)
        assert state["kind"] == "scan" and state["pending"] is True
        assert state["args"]["cache"] == os.path.abspath(os.path.join(program, "cache"))
        # 第二次：已有任务在跑 → 中文 400（互斥只看建模任务，不与抓包任务混）
        status, again = post(base + "/api/model/scan/start", {})
        assert status == 400 and "已有建模任务在运行" in again["error"]
        assert again["code"] == "running"
        assert len(runner.calls) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_model_build_start_requires_dsh(tmp_path, monkeypatch):
    """没有 dsh（且没注入假 runner）时：中文 400 + code=no_dsh，绝不真起进程。"""
    program = build_program(tmp_path)
    monkeypatch.setattr(webserver, "MODEL_JOB_RUNNER", None)
    monkeypatch.setenv(model_jobs.DSH_SCRIPT_ENV, str(tmp_path / "没有这个脚本.py"))
    srv, base = model_server(tmp_path, program)
    try:
        status, data = post(base + "/api/model/build/start", {})
        assert status == 400 and data["code"] == "no_dsh"
        assert "找不到 dsh 派发脚本" in data["error"]
        assert not os.path.isdir(job_dir_of(program)) or \
            not [n for n in os.listdir(job_dir_of(program)) if n.endswith(".json")
                 and n not in ("scan-state.json", "latest-scan.json", "latest-build.json")]
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_model_build_start_with_injected_runner(tmp_path, monkeypatch):
    program = build_program(tmp_path)
    runner = FakeRunner()
    monkeypatch.setattr(webserver, "MODEL_JOB_RUNNER", runner)
    monkeypatch.setenv(model_jobs.DSH_SCRIPT_ENV, str(tmp_path / "没有这个脚本.py"))
    srv, base = model_server(tmp_path, program)
    try:
        status, data = post(base + "/api/model/build/start",
                            {"races": [900001], "agent_team": True, "timeout": 600})
        assert status == 200 and data["kind"] == "build"
        command = runner.calls[0][0]
        assert command[command.index("--races") + 1] == "900001"
        assert command[command.index("--timeout") + 1] == "600"
        assert "--agent-team" in command
        status, data = post(base + "/api/model/build/start", {"timeout": 100})
        assert status == 400 and data["code"] == "bad_args"
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_model_origin_check_and_reload(tmp_path, monkeypatch):
    program = build_program(tmp_path)
    monkeypatch.setattr(webserver, "MODEL_JOB_RUNNER", FakeRunner())
    srv, base = model_server(tmp_path, program)
    try:
        status, data = post(base + "/api/model/scan/start", {}, origin="http://evil.example")
        assert status == 400 and "只接受本机页面发起抓取" in data["error"]
        status, data = post(base + "/api/model/reload", {}, origin="http://localhost:8765")
        assert status == 200 and data["reload"]["version"] == 1 and data["notes"]
        status, data = post(base + "/api/model/reload", {})
        assert status == 200 and data["reload"]["version"] == 2
        assert data["reload"]["reloaded_at"] is not None
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_model_without_sim_is_503(tmp_path):
    """只起查看器（sim=None）时建模接口一律 503，但 status 仍可读（只读文件）。"""
    root = os.path.join(str(tmp_path), "output-root")
    os.makedirs(root, exist_ok=True)
    program = make_program(tmp_path)
    srv = make_server(root, 0, WEB_DIR, program)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        assert get(base + "/api/model/status")[0] == 200
        assert post(base + "/api/model/scan/start", {})[0] == 503
        assert post(base + "/api/model/reload", {})[0] == 503
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- 启动自动探测


def test_make_server_model_scan_auto_default_off(tmp_path, monkeypatch):
    program = build_program(tmp_path, with_state=False)
    runner = FakeRunner()
    monkeypatch.setattr(webserver, "MODEL_JOB_RUNNER", runner)
    signature = inspect.signature(webserver.make_server)
    assert signature.parameters["model_scan_auto"].default is False
    root = os.path.join(str(tmp_path), "output-root")
    os.makedirs(root, exist_ok=True)
    srv = serve_thread(make_server(root, 0, WEB_DIR, program, sim=model_context(program)))
    try:
        time.sleep(0.3)
        assert runner.calls == []
        assert not os.path.isdir(job_dir_of(program)) or not os.listdir(job_dir_of(program))
    finally:
        srv.shutdown()
        srv.server_close()


def test_make_server_model_scan_auto_triggers_once(tmp_path, monkeypatch):
    program = build_program(tmp_path, with_state=False)
    runner = FakeRunner()
    monkeypatch.setattr(webserver, "MODEL_JOB_RUNNER", runner)
    root = os.path.join(str(tmp_path), "output-root")
    os.makedirs(root, exist_ok=True)
    srv = serve_thread(make_server(root, 0, WEB_DIR, program, sim=model_context(program),
                                   model_scan_auto=True))
    try:
        deadline = time.time() + 5.0
        while time.time() < deadline and not runner.calls:
            time.sleep(0.05)
        assert len(runner.calls) == 1
        command = runner.calls[0][0]
        assert command[command.index("--kind") + 1] == "scan"
        jobs = model_jobs.list_jobs(job_dir_of(program), limit=None)
        assert len(jobs) == 1 and jobs[0]["kind"] == "scan"
        time.sleep(0.3)                                 # 只触发一次，不许重复
        assert len(runner.calls) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_make_server_model_scan_auto_without_sim_is_noop(tmp_path, monkeypatch):
    runner = FakeRunner()
    monkeypatch.setattr(webserver, "MODEL_JOB_RUNNER", runner)
    program = make_program(tmp_path)
    root = os.path.join(str(tmp_path), "output-root")
    os.makedirs(root, exist_ok=True)
    srv = serve_thread(make_server(root, 0, WEB_DIR, program, sim=None, model_scan_auto=True))
    try:
        time.sleep(0.3)
        assert runner.calls == []
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- 真实热重载


def test_sim_context_reload_hot_applies_new_plugins(tmp_path):
    """临时 plugins/ 下写新精灵与新英雄技 → reload() → 同一进程内立刻生效（不重启服务）。"""
    program = build_program(tmp_path, with_lingchu=False, with_state=False)
    spirit_path = os.path.join(program, "plugins", "spirits", "SS", "900001-热重载.json")
    write_plugin(spirit_path, "精灵:900001:热重载", "热重载精灵", status="待验证",
                 register="战斗开始时，随机获得1种效果", races=(900001,),
                 companion={"kind": "异灵"})
    write_plugin(os.path.join(program, "plugins", "hero", "306999-热重载.json"),
                 "英雄技:306999", "热重载英雄技", status="待验证",
                 hero={"skill_id": 306999, "text": "出手后，获得[新状态]"})
    sim = model_context(program)
    companions_id, requirements_id = id(assemble.SPIRIT_COMPANIONS), id(assemble.SPIRIT_REQUIREMENTS)
    assert 900001 not in assemble.SPIRIT_PLUGINS
    assert 306999 not in heroes.HERO_PLUGINS
    state = sim.reload(include_sources=True, job_id="j1")
    assert state["version"] == 1 and state["job_id"] == "j1"
    assert state["reloaded_at"] is not None
    assert [plugin_id for plugin_id, _ in assemble.SPIRIT_PLUGINS[900001]] == ["精灵:900001:热重载"]
    assert assemble.SPIRIT_COMPANIONS[900001]["kind"] == "异灵"
    # dict 引用必须不变（inputs / trial_replay 在 import 时就拿走了）
    assert id(assemble.SPIRIT_COMPANIONS) == companions_id
    assert id(assemble.SPIRIT_REQUIREMENTS) == requirements_id
    assert heroes.HERO_PLUGINS[306999]["name"] == "热重载英雄技"
    assert assemble._BASE_HANDLER_RACES is None
    plugin_ids = set(sim.plugins())
    assert {"精灵:900001:热重载", "英雄技:306999", "词条:灵初被动"} <= plugin_ids
    assert sim.reload_if_needed("j1", True)["version"] == 1        # 同一个任务不重复重载
    assert sim.reload_if_needed("j2", True)["version"] == 2
    assert sim.reload_if_needed("j3", False)["version"] == 2
    assert sim.reload_state() == {"version": 2, "job_id": "j2",
                                  "reloaded_at": sim.reload_state()["reloaded_at"]}


def test_sim_context_reload_without_plugins_dir_falls_back(tmp_path):
    """程序目录里没有 plugins/ 时回退到默认布局（读仓库自己的插件），不能抛错。"""
    program = make_program(tmp_path, plugins=False)
    sim = model_context(program)
    state = sim.reload()
    assert state["version"] == 1
    assert isinstance(assemble.SPIRIT_PLUGINS, dict) and assemble.SPIRIT_PLUGINS


# ---------------------------------------------------------------- 端到端：run_job --kind build

FAKE_DISPATCH_HEAD = '''# -*- coding: utf-8 -*-
"""假 dsh 派发脚本：只写文件，不联网、不起 dsh。"""
import json
import os
import sys

argv = sys.argv
program = argv[argv.index("--cwd") + 1]
out = argv[argv.index("--out") + 1]
TEXT = "战斗开始时，随机获得1种效果"


def write_ok_plugin(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump({
            "id": "精灵:900001:自动建模测试",
            "name": "自动建模测试",
            "status": "待验证",
            "source": {"kind": "官方天命", "text": TEXT},
            "register": [{"races": [900001], "text": TEXT}],
            "triggers": [{"when": "开战", "target": "自身", "do": [
                {"effect": "加状态", "name": "测试状态", "tags": ["正面"],
                 "duration": {"unit": "受击", "left": 1}}]}],
        }, stream, ensure_ascii=False)
'''

FAKE_OK = FAKE_DISPATCH_HEAD + '''
write_ok_plugin(os.path.join(program, "plugins", "spirits", "SS", "900001-自动建模.json"))
os.makedirs(os.path.dirname(out), exist_ok=True)
with open(out, "w", encoding="utf-8") as stream:
    json.dump({"status": "completed", "session_id": "fake-session",
               "channel": "web-bridge", "seconds": 1.5}, stream, ensure_ascii=False)
print("假 dsh：已写出 1 个插件")
sys.exit(0)
'''

FAKE_BROKEN = FAKE_DISPATCH_HEAD + '''
path = os.path.join(program, "plugins", "spirits", "SS", "900001-坏掉了.json")
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w", encoding="utf-8") as stream:
    stream.write("{ 这不是 JSON")
os.makedirs(os.path.dirname(out), exist_ok=True)
with open(out, "w", encoding="utf-8") as stream:
    json.dump({"status": "completed", "session_id": "fake-broken"}, stream, ensure_ascii=False)
sys.exit(0)
'''

FAKE_SCOPE = FAKE_DISPATCH_HEAD + '''
write_ok_plugin(os.path.join(program, "plugins", "spirits", "SS", "900001-自动建模.json"))
with open(os.path.join(program, "aoqi_sim", "mod.py"), "w", encoding="utf-8") as stream:
    stream.write("VALUE = 999\\n")
protected = os.path.join(program, "plugins", "entries", "灵初被动.json")
with open(protected, "r", encoding="utf-8") as stream:
    data = json.load(stream)
data["note"] = "被 dsh 偷偷改了"
with open(protected, "w", encoding="utf-8") as stream:
    json.dump(data, stream, ensure_ascii=False)
os.makedirs(os.path.dirname(out), exist_ok=True)
with open(out, "w", encoding="utf-8") as stream:
    json.dump({"status": "completed", "session_id": "fake-scope"}, stream, ensure_ascii=False)
sys.exit(0)
'''


def fake_script(tmp_path, text, name="fake_dispatch.py"):
    path = os.path.join(str(tmp_path), name)
    write_text(path, text)
    return path


def run_build(program, script, job_id="20261124-120000", extra=()):
    command = [sys.executable, os.path.join(ROOT, "tools", "model", "run_job.py"),
               "--job-dir", job_dir_of(program), "--job-id", job_id, "--kind", "build",
               "--program-dir", program, "--cache", os.path.join(program, "cache"),
               "--out", os.path.join(program, "output"), "--dsh-script", script,
               "--skip-pytest", "--timeout", "300"] + list(extra)
    proc = subprocess.run(command, cwd=program, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)
    return proc, job_dir_of(program)


def test_run_job_build_success_keeps_files(tmp_path):
    program = build_program(tmp_path)
    script = fake_script(tmp_path, FAKE_OK)
    proc, directory = run_build(program, script)
    output = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, output
    plugin_path = os.path.join(program, "plugins", "spirits", "SS", "900001-自动建模.json")
    assert os.path.isfile(plugin_path)
    assert read_json(plugin_path)["status"] == "待验证"
    report = read_json(os.path.join(directory, "latest-build.json"))
    assert report["kind"] == "build" and report["exit_code"] == 0
    assert report["changed"] is True and report["reloaded_needed"] is True
    assert report["added_files"] == ["plugins/spirits/SS/900001-自动建模.json"]
    assert report["dsh"]["session_id"] == "fake-session"
    assert report["dsh"]["channel"] == "web-bridge"
    assert report["dsh_session_id"] == "fake-session"
    assert report["gates"]["scope"]["ok"] is True
    assert report["gates"]["static"]["ok"] is True
    assert report["gates"]["pytest"]["skipped"] is True
    assert report["gates"]["coverage"]["ok"] is True
    assert report["before_after"]["targets"] == [{"race_id": 900001, "before": 1, "after": 0}]
    assert report["before_after"]["auto_candidates_after"] == 0
    # 扫描状态同步更新：目标精灵不再是「可自动建模」缺口
    state = read_json(os.path.join(directory, "scan-state.json"))
    assert state["gaps"]["auto_candidates"] == []
    assert state["build_job_id"] == "20261124-120000"
    # 状态文件收尾 + 日志
    job_state = read_json(os.path.join(directory, "20261124-120000.json"))
    assert job_state["exit_code"] == 0 and job_state["finished"]
    assert os.path.isfile(os.path.join(directory, "20261124-120000.log"))
    assert os.path.isfile(os.path.join(directory, "20261124-120000.prompt.md"))


def test_run_job_build_broken_json_fails_gate2_and_rolls_back(tmp_path):
    program = build_program(tmp_path)
    script = fake_script(tmp_path, FAKE_BROKEN)
    before_mod = read_bytes(os.path.join(program, "aoqi_sim", "mod.py"))
    proc, directory = run_build(program, script, job_id="20261124-121000")
    output = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 6, output
    broken = os.path.join(program, "plugins", "spirits", "SS", "900001-坏掉了.json")
    assert not os.path.exists(broken)                       # 已回滚
    assert read_bytes(os.path.join(program, "aoqi_sim", "mod.py")) == before_mod
    report = read_json(os.path.join(directory, "latest-build.json"))
    assert report["exit_code"] == 6
    assert report["gates"]["static"]["ok"] is False
    assert "静态加载失败" in report["gates"]["static"]["reason"]
    assert report["rollback"]["deleted"] == ["plugins/spirits/SS/900001-坏掉了.json"]
    job_state = read_json(os.path.join(directory, "20261124-121000.json"))
    assert job_state["exit_code"] == 6 and job_state["error"]


def test_run_job_build_scope_violation_rolls_back(tmp_path):
    program = build_program(tmp_path)
    script = fake_script(tmp_path, FAKE_SCOPE)
    mod_path = os.path.join(program, "aoqi_sim", "mod.py")
    protected = os.path.join(program, "plugins", "entries", "灵初被动.json")
    before_mod, before_protected = read_bytes(mod_path), read_bytes(protected)
    proc, directory = run_build(program, script, job_id="20261124-122000")
    output = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 3, output
    assert read_bytes(mod_path) == before_mod
    assert read_bytes(protected) == before_protected
    assert not os.path.exists(os.path.join(program, "plugins", "spirits", "SS",
                                           "900001-自动建模.json"))
    report = read_json(os.path.join(directory, "latest-build.json"))
    assert report["exit_code"] == 3
    rules = {item["rule"] for item in report["gates"]["scope"]["violations"]}
    # 改源码 → code、改受保护插件 → protected（顺带 content：那个插件不是「待验证」）
    assert {"code", "protected"} <= rules
    assert report["rollback"]["ok"] is True


def test_run_job_build_no_targets_is_ok(tmp_path):
    """扫描状态里没有可自动建模的精灵：写报告「没有需要建模的」并正常结束（不调 dsh）。"""
    program = build_program(tmp_path)
    state_path = os.path.join(job_dir_of(program), "scan-state.json")
    state = scan_state_fixture()
    state["gaps"]["auto_candidates"] = []
    write_json(state_path, state)
    script = fake_script(tmp_path, FAKE_OK)
    proc, directory = run_build(program, script, job_id="20261124-123000")
    assert proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")
    report = read_json(os.path.join(directory, "latest-build.json"))
    assert report["targets"] == [] and report["changed"] is False
    assert any("没有需要自动建模的精灵" in text for text in report["notes"])
    assert not os.path.exists(os.path.join(program, "plugins", "spirits", "SS",
                                           "900001-自动建模.json"))


def test_run_job_scan_without_resources_is_5(tmp_path):
    """离线扫描、缓存里又没有官方资源：写中文原因 + 退出码 5（不是崩溃）。"""
    program = make_program(tmp_path)
    directory = job_dir_of(program)
    command = [sys.executable, os.path.join(ROOT, "tools", "model", "run_job.py"),
               "--job-dir", directory, "--job-id", "20261124-130000", "--kind", "scan",
               "--program-dir", program, "--cache", os.path.join(program, "cache"),
               "--out", os.path.join(program, "output"), "--offline"]
    proc = subprocess.run(command, cwd=program, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)
    output = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 5, output
    report = read_json(os.path.join(directory, "latest-scan.json"))
    assert report["exit_code"] == 5
    assert report["resources"]["error"]
    assert any("官方资源不可用" in text for text in report["notes"])
    state = read_json(os.path.join(directory, "20261124-130000.json"))
    assert state["exit_code"] == 5 and state["error"] == "官方资源不可用"
    assert not os.path.exists(model_sync.lock_path(directory))


def test_run_job_build_locked_and_bad_job_id(tmp_path):
    program = build_program(tmp_path)
    script = fake_script(tmp_path, FAKE_OK)
    directory = job_dir_of(program)
    os.makedirs(directory, exist_ok=True)
    model_sync.write_json_atomic(model_sync.lock_path(directory),
                                 {"pid": os.getpid(), "kind": "model", "started": time.time()})
    proc, _ = run_build(program, script, job_id="20261124-124000")
    assert proc.returncode == 4, (proc.stdout or "") + (proc.stderr or "")
    state = read_json(os.path.join(directory, "20261124-124000.json"))
    assert state["exit_code"] == 4 and "已有精灵建模任务在跑" in state["error"]
    bad = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "model", "run_job.py"),
                          "--job-dir", directory, "--job-id", "../逃逸", "--kind", "scan"],
                         cwd=program, capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=120)
    assert bad.returncode == 2 and "任务 id 不合法" in ((bad.stdout or "") + (bad.stderr or ""))
    assert not os.path.exists(os.path.join(os.path.dirname(directory), "逃逸.json"))


# ---------------------------------------------------------------- 接线


def test_model_routes_and_injection_point_registered():
    source = open(os.path.join(ROOT, "aoqi_sim", "webserver.py"), encoding="utf-8").read()
    for path in ('"/api/model/status"', '"/api/model/sync"', '"/api/model/sync/log"',
                 '"/api/model/scan/start"', '"/api/model/build/start"', '"/api/model/reload"'):
        assert path in source, path
    for helper in ("MODEL_JOB_RUNNER", "_model_status", "_model_job_status", "_model_job_log",
                   "_model_job_start", "_model_reload", "_model_dirs", "_START_LOCK",
                   "_start_model_auto_scan"):
        assert helper in source, helper
    # 建模任务不和抓包任务互斥（不需要 pktmon）：_running_capture_job 里不许出现 model
    section = source[source.index("def _running_capture_job"):source.index("_START_LOCK")]
    assert "model" not in section.lower()
    main = open(os.path.join(ROOT, "web_main.py"), encoding="utf-8").read()
    assert "auto_scan_enabled" in main and "model_scan_auto=model_auto" in main
    assert "AOQI_MODEL_AUTO_SCAN" in main
    jobs = open(os.path.join(ROOT, "aoqi_sim", "model_jobs.py"), encoding="utf-8").read()
    for needle in ("tools", "model", "run_job.py", "need_admin", "AUTO_SCAN_ENV",
                   "dsh_dispatch.py", "reload_candidate"):
        assert needle in jobs, needle
    sync = open(os.path.join(ROOT, "aoqi_sim", "model_sync.py"), encoding="utf-8").read()
    for needle in ("classify_gaps", "audit_changes", "rollback_plugins", "snapshot_tree",
                   "待验证", "文档确认", "实战验证"):
        assert needle in sync, needle
    assert "import tools" not in sync and "from tools" not in sync
