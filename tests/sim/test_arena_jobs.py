# -*- coding: utf-8 -*-
"""排行榜守阵的网页抓取入口：`run_job` 包装器、`arena_jobs` 与 `/api/arena/jobs` 三条接口。

全部用合成数据与假函数：不读 `capture/`、`output/`、`cache/`，**不真的提权、不起子进程、不抓包**
（`subprocess.Popen` 与启动 runner 一律注入假函数）。
"""
import datetime
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "tools", "arena_rank"))

from aoqi_sim import arena_jobs, webjobs                                 # noqa: E402
from aoqi_sim.webserver import SimContext, make_server                   # noqa: E402
from tests.sim.test_arena_data import write_json                         # noqa: E402
from tests.sim.test_webserver import WEB_DIR, get                        # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def flag_value(command, flag):
    """命令行里 `--flag` 后面的值（断言用；不存在时报错，正是要的效果）。"""
    return command[command.index(flag) + 1]


def post(url, body, origin=None, content_type="application/json"):
    """POST JSON（可选带 Origin 头）；返回 (状态码, 解析后的 JSON)。"""
    headers = {"Content-Type": content_type}
    if origin:
        headers["Origin"] = origin
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with OPENER.open(request) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class FakeProcess(object):
    """假的 `subprocess.Popen`：给出两行输出与退出码，不真的起进程。"""

    def __init__(self, lines, code=0):
        self.stdout = [line + "\n" for line in lines]
        self._code = code

    def wait(self):
        return self._code


def read_json(path):
    with open(path, "r", encoding="utf-8") as stream:
        return json.load(stream)


# ---------------------------------------------------------------- build_command

def test_build_command_pilot_sweep_all_fill_missing_dry_run():
    from arena_rank import run_job

    command = run_job.build_command("pilot", "capture/")
    assert command[0] == sys.executable and command[1].endswith("rank_capture.py")
    assert command[2] == "auto" and flag_value(command, "--mode") == "arena"
    assert flag_value(command, "--field") == "classic" and flag_value(command, "--zone") == "1"
    assert flag_value(command, "--top") == "5" and flag_value(command, "--out") == "capture/"
    for flag in ("--parse", "--no-prompt", "--start-delay"):
        assert flag in command

    command = run_job.build_command("sweep_all", "capture/", only="legend")
    assert command[1].endswith("sweep_all.py")
    assert flag_value(command, "--out") == "capture/" and flag_value(command, "--only") == "legend"
    assert "--only" not in run_job.build_command("sweep_all", "capture/")

    command = run_job.build_command("fill_missing", "capture/")
    assert command[1].endswith("fill_missing.py") and flag_value(command, "--data") == "capture/"

    command = run_job.build_command("dry_run", "capture/")
    assert command[1].endswith("sweep_all.py") and command[-1] == "--dry-run"


def test_build_command_single_task():
    from arena_rank import run_job

    command = run_job.build_command("task", "capture/", task="legend-zone2")
    assert flag_value(command, "--mode") == "arena"
    assert flag_value(command, "--field") == "legend" and flag_value(command, "--zone") == "2"
    assert flag_value(command, "--top") == "50"
    assert "--ranks" not in command
    for flag in ("--parse", "--no-prompt", "--start-delay"):
        assert flag in command

    command = run_job.build_command("task", "capture/", task="paiwei")
    assert flag_value(command, "--mode") == "paiwei" and flag_value(command, "--top") == "100"
    assert "--field" not in command and "--zone" not in command

    command = run_job.build_command("task", "capture/", task="classic-zone3", ranks=" 1-5,8 ", top="20")
    assert flag_value(command, "--ranks") == "1-5,8" and flag_value(command, "--top") == "20"


@pytest.mark.parametrize("kind,kwargs", [
    ("nope", {}),
    ("pilot", {"only": "classic"}),
    ("sweep_all", {"only": "nope"}),
    ("sweep_all", {"task": "paiwei"}),
    ("task", {}),
    ("task", {"task": "nope"}),
    ("task", {"task": "paiwei", "ranks": "1;a"}),
    ("task", {"task": "paiwei", "ranks": "1 到 3"}),
    ("task", {"task": "paiwei", "top": "0"}),
    ("task", {"task": "paiwei", "top": "101"}),
    ("task", {"task": "paiwei", "top": "abc"}),
])
def test_build_command_rejects_bad_params(kind, kwargs):
    from arena_rank import run_job

    with pytest.raises(ValueError):
        run_job.build_command(kind, "capture/", **kwargs)


def test_kind_tables_of_run_job_and_arena_jobs_match():
    """两处种类表必须一一对应，否则网页选得出、包装器不认识。"""
    from arena_rank import run_job

    assert tuple(arena_jobs.KINDS) == tuple(run_job.KINDS)


# ---------------------------------------------------------------- run_job.main

def test_run_job_requires_admin_for_capture_kinds(tmp_path, monkeypatch):
    from arena_rank import run_job

    monkeypatch.setattr(run_job.capture, "is_admin", lambda: False)

    def boom(*args, **kwargs):
        raise AssertionError("非管理员不应该起子进程")

    monkeypatch.setattr(run_job.subprocess, "Popen", boom)
    job_dir = tmp_path / "jobs"
    code = run_job.main(["--job-dir", str(job_dir), "--job-id", "20261018-120000",
                         "--kind", "pilot", "--out", "capture/"])
    assert code == 2
    state = read_json(str(job_dir / "20261018-120000.json"))
    assert state["exit_code"] == 2 and state["finished"] and state["admin"] is False
    assert "管理员" in state["error"] and state["pid"] == os.getpid()
    assert state["command"][0] == sys.executable and state["log"] == "20261018-120000.log"
    log = (job_dir / "20261018-120000.log").read_text(encoding="utf-8")
    assert "管理员" in log and "开始" in log
    assert not (job_dir / "20261018-120000.json.tmp").exists()


def test_run_job_dry_run_writes_state_and_log(tmp_path, monkeypatch):
    from arena_rank import run_job

    monkeypatch.setattr(run_job.capture, "is_admin", lambda: False)
    seen = {}

    def fake_popen(command, **kwargs):
        seen["command"], seen["kwargs"] = command, kwargs
        return FakeProcess(["第一行", "第二行"])

    monkeypatch.setattr(run_job.subprocess, "Popen", fake_popen)
    job_dir = tmp_path / "jobs"
    code = run_job.main(["--job-dir", str(job_dir), "--job-id", "20261018-120000",
                         "--kind", "dry_run", "--out", "capture/"])
    assert code == 0
    state = read_json(str(job_dir / "20261018-120000.json"))
    assert state["exit_code"] == 0 and state["finished"] and state["pid"] == os.getpid()
    assert state["kind"] == "dry_run" and state["command"][-1] == "--dry-run"
    assert state["args"]["out"] == "capture/"
    lines = (job_dir / "20261018-120000.log").read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("==== ") and "开始" in lines[0]
    assert lines[-1] == "==== 退出码 0 ===="
    assert "第一行" in lines and "第二行" in lines
    assert seen["command"][1].endswith("sweep_all.py")   # 子进程跑的是抓取脚本，不是包装器自己
    assert seen["kwargs"]["cwd"] == run_job.ROOT
    assert seen["kwargs"]["env"]["PYTHONUNBUFFERED"] == "1"
    assert seen["kwargs"]["env"]["PYTHONIOENCODING"] == "utf-8"


def test_run_job_wrapper_failure_still_writes_state(tmp_path, monkeypatch):
    from arena_rank import run_job

    monkeypatch.setattr(run_job.capture, "is_admin", lambda: True)

    def boom(*args, **kwargs):
        raise OSError("进程起不来")

    monkeypatch.setattr(run_job.subprocess, "Popen", boom)
    job_dir = tmp_path / "jobs"
    code = run_job.main(["--job-dir", str(job_dir), "--job-id", "20261018-120000", "--kind", "sweep_all"])
    assert code == 1
    state = read_json(str(job_dir / "20261018-120000.json"))
    assert state["exit_code"] == 1 and state["finished"] and "进程起不来" in state["error"]
    log = (job_dir / "20261018-120000.log").read_text(encoding="utf-8")
    assert "进程起不来" in log


def test_run_job_rejects_bad_job_id(tmp_path, monkeypatch):
    from arena_rank import run_job

    monkeypatch.setattr(run_job.capture, "is_admin", lambda: True)
    job_dir = tmp_path / "jobs"
    code = run_job.main(["--job-dir", str(job_dir), "--job-id", "..%2f坏", "--kind", "sweep_all"])
    assert code == 2
    assert not (tmp_path / "..%2f坏.json").exists()


# ---------------------------------------------------------------- validate_request / 小工具

def test_validate_request_normalizes_and_rejects():
    assert arena_jobs.validate_request({"kind": "sweep_all", "only": "classic"}) == {
        "kind": "sweep_all", "only": "classic"}
    assert arena_jobs.validate_request({"kind": "task", "task": "paiwei",
                                        "ranks": " 1-5, 8 ", "top": "30"}) == {
        "kind": "task", "task": "paiwei", "ranks": "1-5,8", "top": 30}
    assert arena_jobs.validate_request({"kind": "dry_run"}) == {"kind": "dry_run"}
    assert arena_jobs.validate_request({"kind": "task", "task": "classic-zone1",
                                        "top": 100})["top"] == 100
    for body in ({"kind": "nope"}, {"kind": "sweep_all", "only": "nope"}, {"kind": "task"},
                 {"kind": "task", "task": "nope"}, {"kind": "task", "task": "paiwei", "ranks": "1;a"},
                 {"kind": "task", "task": "paiwei", "top": "0"},
                 {"kind": "task", "task": "paiwei", "top": "101"}, {"kind": "task", "task": "paiwei", "top": "1.5"},
                 {"kind": "task", "task": "paiwei", "top": True}, "不是对象", None, []):
        with pytest.raises(ValueError):
            arena_jobs.validate_request(body)


def test_validate_request_empty_top_and_ranks_are_absent():
    params = arena_jobs.validate_request({"kind": "task", "task": "paiwei", "ranks": "", "top": ""})
    assert params == {"kind": "task", "task": "paiwei"}


def test_new_job_id_uses_local_time():
    assert arena_jobs.new_job_id(datetime.datetime(2026, 10, 18, 11, 30, 5)) == "20261018-113005"
    stamp = time.mktime(datetime.datetime(2026, 10, 18, 9, 5, 4).timetuple())
    assert arena_jobs.new_job_id(stamp) == "20261018-090504"


def test_pid_alive_basics():
    assert arena_jobs.pid_alive(os.getpid()) is True
    assert arena_jobs.pid_alive(None) is False
    assert arena_jobs.pid_alive("坏") is False
    assert arena_jobs.pid_alive(-1) is False
    assert arena_jobs.pid_alive(0) is False


# ---------------------------------------------------------------- list_jobs / log_tail / launch

def _write_states(directory):
    """六种状态各写一份（started 递增，方便断言排序）。"""
    now = time.time()
    rows = [
        ("a", {"finished": now, "exit_code": 0, "pid": 111}, now - 100),
        ("b", {"finished": now, "exit_code": 2, "pid": 112}, now - 90),
        ("c", {"finished": None, "exit_code": None, "pid": 222}, now - 80),
        ("d", {"finished": None, "exit_code": None, "pid": 333}, now - 70),
        ("e", {"finished": None, "exit_code": None, "pid": None, "pending": True}, now - 60),
        ("f", {"finished": None, "exit_code": None, "pid": None, "pending": True}, now - 1000),
    ]
    for job_id, extra, started in rows:
        state = {"job_id": job_id, "kind": "task", "args": {"kind": "task", "task": "paiwei"},
                 "started": started}
        state.update(extra)
        write_json(os.path.join(directory, job_id + ".json"), state)
    with open(os.path.join(directory, "坏.json"), "w", encoding="utf-8") as stream:
        stream.write("{不是 JSON")
    with open(os.path.join(directory, "note.txt"), "w", encoding="utf-8") as stream:
        stream.write("不是状态文件")


def test_list_jobs_states_and_sorting(tmp_path):
    directory = str(tmp_path)
    _write_states(directory)
    jobs = arena_jobs.list_jobs(directory, lambda pid: pid == 222)
    # 排序：开始时间倒序（坏文件跳过、非 .json 忽略、.tmp 不算）
    assert [job["job_id"] for job in jobs] == ["e", "d", "c", "b", "a", "f"]
    states = dict((job["job_id"], job["state"]) for job in jobs)
    assert states == {"a": "已结束", "b": "失败", "c": "运行中", "d": "中断",
                      "e": "等待提权", "f": arena_jobs.NOT_STARTED}
    assert arena_jobs.running_job(jobs)["job_id"] == "e"
    assert [job["job_id"] for job in arena_jobs.list_jobs(directory, lambda pid: False, limit=2)] == ["e", "d"]
    assert arena_jobs.list_jobs(str(tmp_path / "没有这个目录"), lambda pid: True) == []


def test_running_job_none_when_all_finished(tmp_path):
    directory = str(tmp_path)
    write_json(os.path.join(directory, "a.json"),
               {"job_id": "a", "kind": "pilot", "started": time.time(), "finished": time.time(),
                "exit_code": 1, "pid": 111})
    jobs = arena_jobs.list_jobs(directory, lambda pid: True)
    assert jobs[0]["state"] == "失败" and arena_jobs.running_job(jobs) is None


def test_log_tail_and_path_guard(tmp_path):
    directory = str(tmp_path)
    with open(os.path.join(directory, "j1.log"), "w", encoding="utf-8") as stream:
        stream.write("一\n二\n三\n四\n")
    assert arena_jobs.log_tail(directory, "j1", 2) == ["三", "四"]
    assert arena_jobs.log_tail(directory, "j1") == ["一", "二", "三", "四"]
    assert arena_jobs.log_tail(directory, "j1", None) == ["一", "二", "三", "四"]
    with open(os.path.join(directory, "j2.log"), "w", encoding="utf-8") as stream:
        stream.write("\n".join(str(index) for index in range(600)))
    assert len(arena_jobs.log_tail(directory, "j2", 999)) == 500
    with pytest.raises(ValueError):
        arena_jobs.log_tail(directory, "../x", 5)
    with pytest.raises(ValueError):
        arena_jobs.log_tail(directory, "..", 5)
    with pytest.raises(ValueError):
        arena_jobs.log_tail(directory, "", 5)
    with pytest.raises(ValueError):
        arena_jobs.log_tail(directory, "j1", "abc")
    with pytest.raises(FileNotFoundError):
        arena_jobs.log_tail(directory, "nope", 5)
    with pytest.raises(ValueError):
        arena_jobs.log_tail(directory, "没有这个任务", 5)   # 中文 id 也不合法（只允许 ASCII 安全字符）


def test_launch_builds_run_job_args(tmp_path):
    seen = []
    directory = str(tmp_path / "capture" / "arena-jobs")
    command = arena_jobs.launch(str(tmp_path), directory, "20261018-113000",
                                {"kind": "sweep_all", "only": "legend", "top": 50, "out": "capture"},
                                lambda args, need_admin: seen.append((args, need_admin)))
    assert command[0] == sys.executable
    assert command[1] == os.path.join(str(tmp_path), "tools", "arena_rank", "run_job.py")
    assert flag_value(command, "--job-dir") == os.path.abspath(directory)
    assert flag_value(command, "--job-id") == "20261018-113000"
    assert flag_value(command, "--kind") == "sweep_all" and flag_value(command, "--only") == "legend"
    assert flag_value(command, "--top") == "50" and flag_value(command, "--out") == "capture"
    assert seen == [(command, True)]                     # 全量要管理员

    seen[:] = []
    arena_jobs.launch(str(tmp_path), directory, "x", {"kind": "dry_run"}, 
                      lambda args, need_admin: seen.append((args, need_admin)))
    assert seen[0][1] is False                           # 只预览不需要管理员


# ---------------------------------------------------------------- 启动方式（默认 runner）

def test_power_shell_quote_escapes_and_wraps_spaces():
    assert arena_jobs.power_shell_quote("普通参数") == "'普通参数'"
    assert arena_jobs.power_shell_quote("带'引号") == "'带''引号'"
    # -ArgumentList 的元素会拼成命令行：带空格的路径要自己再包一层双引号
    assert arena_jobs.power_shell_quote("C:\\带 空格\\run_job.py", for_arguments=True) \
        == "'\"C:\\带 空格\\run_job.py\"'"
    # -FilePath / -WorkingDirectory 直接收路径，不能加这层双引号（否则 PowerShell 把 "C 当盘符）
    assert arena_jobs.power_shell_quote("C:\\带 空格", for_arguments=False) == "'C:\\带 空格'"


def test_default_runner_builds_start_process_command(tmp_path, monkeypatch):
    """提权命令：`-ArgumentList` 用逗号分隔的数组（本机实测：单个引号串会被当成空串而报错）。"""
    seen = {}

    class Result(object):
        returncode = 0

    def fake_run(command, **kwargs):
        seen["command"], seen["kwargs"] = command, kwargs
        return Result()

    # 默认 runner 的实现已搬到 aoqi_sim/webjobs.py（两个工具共用），所以打在那边
    monkeypatch.setattr(webjobs.subprocess, "run", fake_run)
    runner = arena_jobs.default_runner(str(tmp_path))
    runner(["C:\\Python 3.8\\python.exe", "C:\\带 空格\\run_job.py", "--job-dir", "C:\\cap"], True)
    assert seen["command"][:3] == ["powershell", "-NoProfile", "-Command"]
    assert seen["kwargs"]["timeout"] == 60
    text = seen["command"][3]
    assert text.startswith("Start-Process -FilePath 'C:\\Python 3.8\\python.exe' -ArgumentList ")
    assert "\"'C:\\带 空格\\run_job.py'\"" not in text           # 带空格的参数不能只包单引号
    assert "'\"C:\\带 空格\\run_job.py\"'" in text
    assert text.endswith("-WorkingDirectory '%s' -Verb RunAs -WindowStyle Minimized" % tmp_path)
    assert "'--job-dir','C:\\cap'" in text


def test_default_runner_raises_when_elevation_refused(tmp_path, monkeypatch):
    class Result(object):
        returncode = 1

    monkeypatch.setattr(webjobs.subprocess, "run", lambda command, **kwargs: Result())
    with pytest.raises(RuntimeError) as excinfo:
        arena_jobs.default_runner(str(tmp_path))(["python", "run_job.py"], True)
    assert "提权" in str(excinfo.value)


def test_default_runner_popen_branch_is_windowless(tmp_path, monkeypatch):
    """不需要管理员（dry_run）：静默起进程，不弹黑窗口。"""
    seen = {}

    def fake_popen(args, **kwargs):
        seen["args"], seen["kwargs"] = args, kwargs
        return object()

    monkeypatch.setattr(webjobs.subprocess, "Popen", fake_popen)
    runner = arena_jobs.default_runner(str(tmp_path))
    runner(["python", "run_job.py", "--kind", "dry_run"], False)
    assert seen["args"] == ["python", "run_job.py", "--kind", "dry_run"]
    assert seen["kwargs"]["cwd"] == os.path.abspath(str(tmp_path))
    assert seen["kwargs"]["creationflags"] == (0x08000000 if os.name == "nt" else 0)


# ---------------------------------------------------------------- 接口

def jobs_server(tmp_path):
    """带 capture_dir=tmp_path 的模拟服务（`<capture_dir>/capture/arena-jobs/` 落在临时目录）。"""
    root = os.path.join(str(tmp_path), "output")
    os.makedirs(root, exist_ok=True)
    ctx = SimContext(str(tmp_path), str(tmp_path / "cache"), 8001,
                     loader=lambda: ({"dictionary": {}}, {}),
                     roster_dir=str(tmp_path), capture_dir=str(tmp_path))
    srv = make_server(root, 0, WEB_DIR, str(tmp_path), sim=ctx)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def test_arena_jobs_endpoints(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    calls = []
    monkeypatch.setattr(webserver, "ARENA_JOB_RUNNER",
                        lambda args, need_admin: calls.append((args, need_admin)))
    srv, base = jobs_server(tmp_path)
    directory = os.path.join(str(tmp_path), "capture", "arena-jobs")
    try:
        status, _, data = get(base + "/api/arena/jobs")
        listed = json.loads(data)
        assert status == 200 and listed["jobs"] == [] and listed["running"] is None
        assert len(listed["tasks"]) == 7 and listed["job_dir"].replace("\\", "/").endswith("/capture/arena-jobs")
        assert set(listed["kinds"]) == set(arena_jobs.KINDS)

        status, data = post(base + "/api/arena/jobs/start", {"kind": "dry_run"})
        assert status == 200 and data["state"] == "运行中" and data["job_id"]
        job_id = data["job_id"]
        state_path = os.path.join(directory, job_id + ".json")
        assert os.path.isfile(state_path)
        state = read_json(state_path)
        assert state["pending"] is True and state["pid"] is None and state["finished"] is None
        assert state["args"]["kind"] == "dry_run"
        assert calls and calls[0][1] is False            # 只预览不需要管理员
        assert flag_value(calls[0][0], "--job-id") == job_id
        assert flag_value(calls[0][0], "--out").replace("\\", "/").endswith("/capture")
        assert not os.path.exists(state_path + ".tmp")

        status, _, body = get(base + "/api/arena/jobs")
        listed = json.loads(body)
        assert listed["jobs"][0]["job_id"] == job_id
        # 假 runner 不写 pid：占位状态仍是「等待提权」
        assert listed["jobs"][0]["state"] == "等待提权"
        assert listed["running"]["job_id"] == job_id

        # 已有任务在运行 → 400（本机 Origin 也照样拒绝第二次启动）
        status, data = post(base + "/api/arena/jobs/start", {"kind": "dry_run"},
                            origin="http://127.0.0.1:8765")
        assert status == 400 and "已有抓取任务在运行" in data["error"]

        # 日志：文件还不存在 → 404；id 穿越/非法参数 → 400
        assert get(base + "/api/arena/jobs/log?id=" + job_id)[0] == 404
        assert get(base + "/api/arena/jobs/log?id=../x")[0] == 400
        assert get(base + "/api/arena/jobs/log")[0] == 400
        assert get(base + "/api/arena/jobs/log?id=%s&lines=abc" % job_id)[0] == 400
        with open(os.path.join(directory, job_id + ".log"), "w", encoding="utf-8") as stream:
            stream.write("第一行\n第二行\n")
        status, _, body = get(base + "/api/arena/jobs/log?id=%s&lines=1" % job_id)
        assert status == 200 and json.loads(body) == {"job_id": job_id, "lines": ["第二行"]}

        # 参数不合法（校验先于「已有任务」判断）
        assert post(base + "/api/arena/jobs/start", {"kind": "nope"})[0] == 400
        assert post(base + "/api/arena/jobs/start", {"kind": "task"})[0] == 400
        assert post(base + "/api/arena/jobs/start", {"kind": "task", "task": "nope"})[0] == 400
        assert post(base + "/api/arena/jobs/start", {"kind": "task", "task": "paiwei",
                                                     "ranks": "1;a"})[0] == 400
        assert post(base + "/api/arena/jobs/start", {"kind": "task", "task": "paiwei",
                                                     "top": "500"})[0] == 400
    finally:
        srv.shutdown()
        srv.server_close()


def test_arena_jobs_start_rejects_foreign_origin(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    calls = []
    monkeypatch.setattr(webserver, "ARENA_JOB_RUNNER",
                        lambda args, need_admin: calls.append(args))
    srv, base = jobs_server(tmp_path)
    directory = os.path.join(str(tmp_path), "capture", "arena-jobs")
    try:
        status, data = post(base + "/api/arena/jobs/start", {"kind": "dry_run"},
                            origin="http://evil.example")
        assert status == 400 and "本机" in data["error"]
        assert calls == []                                # 外站页面既没启动也没写占位状态
        assert not os.path.isdir(directory) or os.listdir(directory) == []
        # localhost 也算本机
        status, data = post(base + "/api/arena/jobs/start", {"kind": "dry_run"},
                            origin="http://localhost:8765")
        assert status == 200 and data["job_id"]
        assert len(calls) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_arena_jobs_start_reports_launch_failure(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    state = {"fail": True}

    def runner(args, need_admin):
        assert need_admin is True                         # 全量抓取要管理员
        if state["fail"]:
            raise RuntimeError("提权被取消或失败")

    monkeypatch.setattr(webserver, "ARENA_JOB_RUNNER", runner)
    srv, base = jobs_server(tmp_path)
    try:
        status, data = post(base + "/api/arena/jobs/start", {"kind": "sweep_all", "only": "classic"})
        assert status == 400 and "提权被取消或失败" in data["error"]
        directory = os.path.join(str(tmp_path), "capture", "arena-jobs")
        files = [name for name in os.listdir(directory) if name.endswith(".json")]
        assert len(files) == 1
        failed = read_json(os.path.join(directory, files[0]))
        assert failed["exit_code"] == -1 and failed["finished"] and "提权" in failed["error"]
        status, _, body = get(base + "/api/arena/jobs")
        assert json.loads(body)["jobs"][0]["state"] == "失败"
        # 失败的任务不算「运行中」：还能再发起一次
        state["fail"] = False
        status, data = post(base + "/api/arena/jobs/start", {"kind": "sweep_all"})
        assert status == 200 and data["state"] == "等待提权"
    finally:
        srv.shutdown()
        srv.server_close()


def test_arena_jobs_same_second_gets_suffix(tmp_path, monkeypatch):
    """同一秒内连开两次：第二次的 id 带 `-2`（把第一次的任务标成已结束再开）。"""
    from aoqi_sim import webserver

    monkeypatch.setattr(webserver, "ARENA_JOB_RUNNER", lambda args, need_admin: None)
    monkeypatch.setattr(webserver.arena_jobs, "new_job_id", lambda now: "20261018-120000")
    srv, base = jobs_server(tmp_path)
    try:
        status, first = post(base + "/api/arena/jobs/start", {"kind": "dry_run"})
        assert status == 200 and first["job_id"] == "20261018-120000"
        directory = os.path.join(str(tmp_path), "capture", "arena-jobs")
        # 把第一条标成已结束，解除「已有任务在运行」
        path = os.path.join(directory, "20261018-120000.json")
        done = read_json(path)
        done.update({"finished": time.time(), "exit_code": 0})
        write_json(path, done)
        status, second = post(base + "/api/arena/jobs/start", {"kind": "dry_run"})
        assert status == 200 and second["job_id"] == "20261018-120000-2"
        assert os.path.isfile(os.path.join(directory, "20261018-120000-2.json"))
    finally:
        srv.shutdown()
        srv.server_close()


def test_validate_request_rejects_kind_param_mismatch():
    """种类与参数不匹配时在启动前拒绝（与 build_command 同口径）。"""
    import pytest
    from aoqi_sim import arena_jobs
    for body in ({"kind": "pilot", "top": 5}, {"kind": "pilot", "ranks": "1-5"},
                 {"kind": "fill_missing", "only": "classic"}, {"kind": "sweep_all", "task": "paiwei"}):
        with pytest.raises(ValueError):
            arena_jobs.validate_request(body)
    assert arena_jobs.validate_request({"kind": "dry_run", "only": "paiwei"})["only"] == "paiwei"


def test_air_client_flags_passthrough_end_to_end(tmp_path, monkeypatch):
    """Air奥奇传说 选项（title / foreground / assume_lobby）从请求校验、launch 到 run_job 全链路透传。"""
    from arena_rank import run_job

    params = arena_jobs.validate_request({
        "kind": "sweep_all",
        "only": "paiwei",
        "title": "  Air奥奇传说  ",
        "foreground": True,
        "assume_lobby": True,
    })
    assert params["title"] == "Air奥奇传说"
    assert params["foreground"] is True
    assert params["assume_lobby"] is True

    # 非法 title 拒绝
    with pytest.raises(ValueError):
        arena_jobs.validate_request({"kind": "pilot", "title": "Air\nBad"})
    with pytest.raises(ValueError):
        arena_jobs.validate_request({"kind": "pilot", "title": "A" * 65})

    launched = {}

    def fake_runner(command, need_admin):
        launched["command"] = command
        launched["need_admin"] = need_admin

    cmd = arena_jobs.launch(str(tmp_path), str(tmp_path / "jobs"), "20261121-183000", params, fake_runner)
    assert launched["need_admin"] is True
    assert flag_value(cmd, "--title") == "Air奥奇传说"
    assert flag_value(cmd, "--foreground") == "1"
    assert flag_value(cmd, "--assume-lobby") == "1"

    # build_command 对抓取任务透传，对 dry_run 忽略
    for kind, extra in (("pilot", {}), ("sweep_all", {"only": "classic"}),
                        ("task", {"task": "paiwei"}), ("fill_missing", {})):
        sub = run_job.build_command(kind, "capture/", title="Air奥奇传说",
                                    foreground=True, assume_lobby=True, **extra)
        assert flag_value(sub, "--title") == "Air奥奇传说"
        assert "--foreground" in sub and "--assume-lobby" in sub

    dry = run_job.build_command("dry_run", "capture/", title="Air奥奇传说",
                                foreground=True, assume_lobby=True)
    assert "--title" not in dry and "--foreground" not in dry and "--assume-lobby" not in dry

    # run_job.main 既接受 --foreground 1 也接受无值开关 --foreground
    monkeypatch.setattr(run_job.capture, "is_admin", lambda: True)
    seen = {}

    def fake_popen(command, **kwargs):
        seen["command"] = command
        return FakeProcess(["ok"])

    monkeypatch.setattr(run_job.subprocess, "Popen", fake_popen)
    job_dir = tmp_path / "jobs"
    code = run_job.main(["--job-dir", str(job_dir), "--job-id", "20261121-183001",
                         "--kind", "pilot", "--out", "capture/",
                         "--title", "Air奥奇传说", "--foreground", "1", "--assume-lobby", "1"])
    assert code == 0
    assert flag_value(seen["command"], "--title") == "Air奥奇传说"
    assert "--foreground" in seen["command"] and "--assume-lobby" in seen["command"]
    state = read_json(str(job_dir / "20261121-183001.json"))
    assert state["args"]["title"] == "Air奥奇传说"
    assert state["args"]["foreground"] is True
    assert state["args"]["assume_lobby"] is True
