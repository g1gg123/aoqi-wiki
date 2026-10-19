# -*- coding: utf-8 -*-
"""背包与仓库更新任务的网页入口：包装器 `tools/roster/run_job.py`、`roster_jobs` 与
`/api/roster/jobs` 三条接口。

全部用合成数据与假函数：不读 `capture/`、`output/`、`cache/`，**不真的提权、不起子进程、不抓包**
（`roster_main.main` 与启动 runner 一律注入假函数）。
"""
import base64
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
sys.path.insert(0, os.path.join(ROOT, "tools", "roster"))

from aoqi_sim import roster_jobs, webjobs                                   # noqa: E402
from aoqi_sim.webserver import SimContext, make_server                      # noqa: E402
from tests.sim.test_arena_data import write_json                            # noqa: E402
from tests.sim.test_webserver import WEB_DIR, get                           # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def code_of(text):
    """紧凑文本 → 阵型代码（与 `tests/client/test_formation_code.py` 同一构造方式）。"""
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


CODE = code_of("{ps[{p0r7505}]a1i17}")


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


def read_json(path):
    with open(path, "r", encoding="utf-8") as stream:
        return json.load(stream)


# ---------------------------------------------------------------- validate_request

def test_validate_request_kind_and_code():
    assert roster_jobs.validate_request({"kind": "roster"}) == {"kind": "roster"}
    assert roster_jobs.validate_request({"kind": "roster", "code": ""}) == {"kind": "roster"}
    assert roster_jobs.validate_request({"kind": "roster", "code": "  " + CODE + "\n"}) == {
        "kind": "roster", "code": CODE}


@pytest.mark.parametrize("body", [
    None, [], "不是对象",
    {}, {"kind": "nope"}, {"kind": ""}, {"kind": "arena"},
    {"kind": "roster", "code": 123},
    {"kind": "roster", "code": "AQ…LEGEND"},
    {"kind": "roster", "code": "AQ=AAALEGEND"},
    {"kind": "roster", "code": "XX" + CODE[2:]},
    {"kind": "roster", "code": CODE[:-6]},
])
def test_validate_request_rejects_bad_input(body):
    with pytest.raises(ValueError):
        roster_jobs.validate_request(body)


def test_validate_request_bad_code_message_is_chinese():
    with pytest.raises(ValueError) as excinfo:
        roster_jobs.validate_request({"kind": "roster", "code": "AQ…LEGEND"})
    assert "阵型代码有误" in str(excinfo.value)


# ---------------------------------------------------------------- launch

def test_launch_builds_run_job_args(tmp_path):
    seen = []
    directory = str(tmp_path / "capture" / "roster-jobs")
    command = roster_jobs.launch(str(tmp_path), directory, "20261019-120000",
                                 {"kind": "roster", "code": CODE,
                                  "out": "C:\\别的\\output", "cache": "C:\\别的\\cache",
                                  "capture_dir": "C:\\别的\\capture"},
                                 lambda args, need_admin: seen.append((args, need_admin)))
    assert command[0] == sys.executable
    assert command[1] == os.path.join(str(tmp_path), "tools", "roster", "run_job.py")
    assert flag_value(command, "--job-dir") == os.path.abspath(directory)
    assert flag_value(command, "--job-id") == "20261019-120000"
    assert flag_value(command, "--code") == CODE
    # 三个目录必须透传：查看器按 SimContext 读 output/roster.json，不能写到别处去
    assert flag_value(command, "--out") == "C:\\别的\\output"
    assert flag_value(command, "--cache") == "C:\\别的\\cache"
    assert flag_value(command, "--capture-dir") == "C:\\别的\\capture"
    assert seen == [(command, True)]                     # 背包更新一律要管理员


def test_launch_without_code_has_no_code_flag(tmp_path):
    command = roster_jobs.launch(str(tmp_path), str(tmp_path / "jobs"), "x", {"kind": "roster"},
                                 lambda args, need_admin: None)
    assert "--code" not in command
    assert "--out" not in command and "--cache" not in command and "--capture-dir" not in command
    assert command[2:] == ["--job-dir", os.path.abspath(str(tmp_path / "jobs")), "--job-id", "x"]


# ---------------------------------------------------------------- 启动方式（默认 runner）

def test_default_runner_window_stays_visible(tmp_path, monkeypatch):
    """背包更新要在控制台里按回车，所以提权窗口是 `-WindowStyle Normal`（不是最小化）。"""
    seen = {}

    class Result(object):
        returncode = 0

    def fake_run(command, **kwargs):
        seen["command"], seen["kwargs"] = command, kwargs
        return Result()

    monkeypatch.setattr(webjobs.subprocess, "run", fake_run)
    runner = roster_jobs.default_runner(str(tmp_path))
    runner(["C:\\Python 3.8\\python.exe", "C:\\带 空格\\run_job.py", "--job-id", "x"], True)
    text = seen["command"][3]
    assert text.startswith("Start-Process -FilePath 'C:\\Python 3.8\\python.exe' -ArgumentList ")
    assert text.endswith("-WorkingDirectory '%s' -Verb RunAs -WindowStyle Normal" % tmp_path)
    assert seen["kwargs"]["timeout"] == 60


def test_default_runner_raises_when_elevation_refused(tmp_path, monkeypatch):
    class Result(object):
        returncode = 1

    monkeypatch.setattr(webjobs.subprocess, "run", lambda command, **kwargs: Result())
    with pytest.raises(RuntimeError) as excinfo:
        roster_jobs.default_runner(str(tmp_path))(["python", "run_job.py"], True)
    assert "提权" in str(excinfo.value)


# ---------------------------------------------------------------- 包装器 main

def test_roster_argv_passes_only_given_flags():
    from roster import run_job

    class Args(object):
        code, out, cache, pcap, capture_dir = None, None, None, None, None

    assert run_job.roster_argv(Args()) == []
    Args.code, Args.pcap = CODE, "capture\\x.pcapng"
    assert run_job.roster_argv(Args()) == ["--code", CODE, "--pcap", "capture\\x.pcapng"]


def test_run_job_requires_admin_for_capture(tmp_path, monkeypatch):
    from roster import run_job

    monkeypatch.setattr(run_job.capture, "is_admin", lambda: False)

    def boom(*args, **kwargs):
        raise AssertionError("非管理员不应该真的跑 roster_main")

    monkeypatch.setattr(run_job.roster_main, "main", boom)
    job_dir = tmp_path / "jobs"
    code = run_job.main(["--job-dir", str(job_dir), "--job-id", "20261019-120000", "--code", CODE])
    assert code == 2
    state = read_json(str(job_dir / "20261019-120000.json"))
    assert state["exit_code"] == 2 and state["finished"] and state["admin"] is False
    assert "管理员" in state["error"] and state["pid"] == os.getpid()
    assert state["kind"] == "roster" and state["args"]["code"] == CODE
    assert state["command"][1].endswith("roster_main.py")
    assert state["log"] == "20261019-120000.log"
    log = (job_dir / "20261019-120000.log").read_text(encoding="utf-8")
    assert "管理员" in log and "开始" in log
    assert not (job_dir / "20261019-120000.json.tmp").exists()


def test_run_job_with_pcap_does_not_require_admin(tmp_path, monkeypatch):
    """给了 --pcap 只是解析本地抓包，不需要管理员（与 roster_main.py --pcap 一致）。"""
    from roster import run_job

    monkeypatch.setattr(run_job.capture, "is_admin", lambda: False)
    seen = {}

    def fake_main(argv, admin=None, capture=None):
        seen["argv"] = argv
        print("读取抓包……")
        return 0

    monkeypatch.setattr(run_job.roster_main, "main", fake_main)
    job_dir = tmp_path / "jobs"
    code = run_job.main(["--job-dir", str(job_dir), "--job-id", "e2e-1",
                         "--pcap", "capture/x.pcapng", "--out", str(tmp_path / "output")])
    assert code == 0
    assert seen["argv"] == ["--out", str(tmp_path / "output"), "--pcap", "capture/x.pcapng"]
    state = read_json(str(job_dir / "e2e-1.json"))
    assert state["exit_code"] == 0 and state["admin"] is False
    assert "管理员" not in (job_dir / "e2e-1.log").read_text(encoding="utf-8")


def test_run_job_success_writes_state_and_log(tmp_path, monkeypatch):
    from roster import run_job

    monkeypatch.setattr(run_job.capture, "is_admin", lambda: True)
    seen = {}

    def fake_main(argv, admin=None, capture=None):
        seen["argv"], seen["admin"] = argv, admin
        print("抓包已开始（端口 8000）")
        return 0

    monkeypatch.setattr(run_job.roster_main, "main", fake_main)
    out = tmp_path / "输出"
    job_dir = tmp_path / "jobs"
    original = sys.stdout
    code = run_job.main(["--job-dir", str(job_dir), "--job-id", "20261019-120000",
                         "--code", CODE, "--out", str(out), "--pcap", "capture/x.pcapng"])
    assert code == 0
    assert seen["argv"] == ["--code", CODE, "--out", str(out), "--pcap", "capture/x.pcapng"]
    assert seen["admin"]() is True                       # 已确认过管理员，不再让 roster_main 自己判
    state = read_json(str(job_dir / "20261019-120000.json"))
    assert state["exit_code"] == 0 and state["finished"] and state["admin"] is True
    lines = (job_dir / "20261019-120000.log").read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("==== ") and "开始" in lines[0]
    assert "抓包已开始（端口 8000）" in lines
    assert lines[-1] == "==== 退出码 0 ===="
    assert sys.stdout is original                        # 跑完把 stdout 还原（tee 只活在任务里）


def test_run_job_failed_exit_code_is_recorded(tmp_path, monkeypatch):
    from roster import run_job

    monkeypatch.setattr(run_job.capture, "is_admin", lambda: True)
    monkeypatch.setattr(run_job.roster_main, "main", lambda argv, admin=None, capture=None: 1)
    job_dir = tmp_path / "jobs"
    assert run_job.main(["--job-dir", str(job_dir), "--job-id", "j1"]) == 1
    state = read_json(str(job_dir / "j1.json"))
    assert state["exit_code"] == 1 and state["finished"]
    assert "退出码 1" in (job_dir / "j1.log").read_text(encoding="utf-8")


def test_run_job_wrapper_failure_still_writes_state(tmp_path, monkeypatch):
    from roster import run_job

    monkeypatch.setattr(run_job.capture, "is_admin", lambda: True)

    def boom(argv, admin=None, capture=None):
        raise OSError("输出目录不可写")

    monkeypatch.setattr(run_job.roster_main, "main", boom)
    job_dir = tmp_path / "jobs"
    code = run_job.main(["--job-dir", str(job_dir), "--job-id", "j1"])
    assert code == 1
    state = read_json(str(job_dir / "j1.json"))
    assert state["exit_code"] == 1 and state["finished"] and "输出目录不可写" in state["error"]
    assert "输出目录不可写" in (job_dir / "j1.log").read_text(encoding="utf-8")


def test_run_job_rejects_bad_job_id(tmp_path, monkeypatch):
    from roster import run_job

    monkeypatch.setattr(run_job.capture, "is_admin", lambda: True)
    job_dir = tmp_path / "jobs"
    code = run_job.main(["--job-dir", str(job_dir), "--job-id", "..%2f坏"])
    assert code == 2
    # 非法 id 一个文件都不写（写下去会落到任务目录之外），任务目录也不建
    assert not (tmp_path / "..%2f坏.json").exists()
    assert not job_dir.exists()


# ---------------------------------------------------------------- 接口

def roster_server(tmp_path):
    """带 capture_dir/roster_dir=tmp_path 的模拟服务（任务目录落在临时目录）。"""
    root = os.path.join(str(tmp_path), "output")
    os.makedirs(root, exist_ok=True)
    ctx = SimContext(str(tmp_path), str(tmp_path / "cache"), 8001,
                     loader=lambda: ({"dictionary": {}}, {}),
                     roster_dir=str(tmp_path), capture_dir=str(tmp_path))
    srv = make_server(root, 0, WEB_DIR, str(tmp_path), sim=ctx)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def test_roster_jobs_endpoints(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    calls = []
    monkeypatch.setattr(webserver, "ROSTER_JOB_RUNNER",
                        lambda args, need_admin: calls.append((args, need_admin)))
    srv, base = roster_server(tmp_path)
    directory = os.path.join(str(tmp_path), "capture", "roster-jobs")
    try:
        status, _, data = get(base + "/api/roster/jobs")
        listed = json.loads(data)
        assert status == 200 and listed["jobs"] == [] and listed["running"] is None
        assert set(listed["kinds"]) == set(roster_jobs.KINDS)
        assert listed["job_dir"].replace("\\", "/").endswith("/capture/roster-jobs")

        status, data = post(base + "/api/roster/jobs/start", {"kind": "roster", "code": CODE})
        assert status == 200 and data["state"] == "等待提权" and data["job_id"]
        job_id = data["job_id"]
        state_path = os.path.join(directory, job_id + ".json")
        assert os.path.isfile(state_path) and not os.path.exists(state_path + ".tmp")
        state = read_json(state_path)
        assert state["pending"] is True and state["pid"] is None and state["finished"] is None
        assert state["args"]["kind"] == "roster" and state["args"]["code"] == CODE
        # 输出/缓存/抓包目录按 SimContext 的口径传给包装器（写出的 roster.json 就是查看器读的那份）
        assert state["args"]["out"].replace("\\", "/").endswith("/output")
        assert state["args"]["capture_dir"].replace("\\", "/").endswith("/capture")
        assert calls and calls[0][1] is True             # 背包更新一律要管理员
        assert flag_value(calls[0][0], "--job-id") == job_id
        assert flag_value(calls[0][0], "--code") == CODE
        assert calls[0][0][1].replace("\\", "/").endswith("/tools/roster/run_job.py")
        # 三个目录必须进**命令行**（不是只写在占位状态里）：包装器要按它们写 output/roster.json
        assert flag_value(calls[0][0], "--out") == state["args"]["out"]
        assert flag_value(calls[0][0], "--cache") == state["args"]["cache"]
        assert flag_value(calls[0][0], "--capture-dir") == state["args"]["capture_dir"]
        assert flag_value(calls[0][0], "--out").replace("\\", "/").endswith("/output")

        status, _, body = get(base + "/api/roster/jobs")
        listed = json.loads(body)
        assert listed["jobs"][0]["job_id"] == job_id
        assert listed["jobs"][0]["state"] == "等待提权"   # 假 runner 不写 pid：还是占位状态
        assert listed["running"]["job_id"] == job_id

        # 已有任务在运行 → 400（带本机 Origin 也照样拒绝）
        status, data = post(base + "/api/roster/jobs/start", {"kind": "roster"},
                            origin="http://127.0.0.1:8765")
        assert status == 400 and "已有抓取任务在运行" in data["error"]

        # 日志：文件还不存在 → 404；id 穿越 / 非法参数 / 缺参数 → 400
        assert get(base + "/api/roster/jobs/log?id=" + job_id)[0] == 404
        assert get(base + "/api/roster/jobs/log?id=../x")[0] == 400
        assert get(base + "/api/roster/jobs/log")[0] == 400
        assert get(base + "/api/roster/jobs/log?id=%s&lines=abc" % job_id)[0] == 400
        with open(os.path.join(directory, job_id + ".log"), "w", encoding="utf-8") as stream:
            stream.write("第一行\n第二行\n")
        status, _, body = get(base + "/api/roster/jobs/log?id=%s&lines=1" % job_id)
        assert status == 200 and json.loads(body) == {"job_id": job_id, "lines": ["第二行"]}
    finally:
        srv.shutdown()
        srv.server_close()


def test_roster_start_rejects_bad_request(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    calls = []
    monkeypatch.setattr(webserver, "ROSTER_JOB_RUNNER",
                        lambda args, need_admin: calls.append(args))
    srv, base = roster_server(tmp_path)
    directory = os.path.join(str(tmp_path), "capture", "roster-jobs")
    try:
        for body, needle in (({"kind": "nope"}, "未知的更新种类"),
                             ({}, "未知的更新种类"),
                             ({"kind": "roster", "code": "AQ…LEGEND"}, "阵型代码有误"),
                             ({"kind": "roster", "code": 5}, "阵型代码应为字符串")):
            status, data = post(base + "/api/roster/jobs/start", body)
            assert status == 400, body
            assert needle in data["error"], data
        assert calls == []                                # 校验不过就不提权、不写占位状态
        assert not os.path.isdir(directory) or os.listdir(directory) == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_roster_start_rejects_foreign_origin(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    calls = []
    monkeypatch.setattr(webserver, "ROSTER_JOB_RUNNER",
                        lambda args, need_admin: calls.append(args))
    srv, base = roster_server(tmp_path)
    directory = os.path.join(str(tmp_path), "capture", "roster-jobs")
    try:
        status, data = post(base + "/api/roster/jobs/start", {"kind": "roster"},
                            origin="http://evil.example")
        assert status == 400 and "本机" in data["error"]
        assert calls == []
        assert not os.path.isdir(directory) or os.listdir(directory) == []
        # localhost 也算本机
        status, data = post(base + "/api/roster/jobs/start", {"kind": "roster"},
                            origin="http://localhost:8765")
        assert status == 200 and data["job_id"]
        assert len(calls) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_roster_start_reports_launch_failure(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    state = {"fail": True}

    def runner(args, need_admin):
        assert need_admin is True
        if state["fail"]:
            raise RuntimeError("提权被取消或失败")

    monkeypatch.setattr(webserver, "ROSTER_JOB_RUNNER", runner)
    srv, base = roster_server(tmp_path)
    try:
        status, data = post(base + "/api/roster/jobs/start", {"kind": "roster"})
        assert status == 400 and "提权被取消或失败" in data["error"]
        directory = os.path.join(str(tmp_path), "capture", "roster-jobs")
        files = [name for name in os.listdir(directory) if name.endswith(".json")]
        assert len(files) == 1
        failed = read_json(os.path.join(directory, files[0]))
        assert failed["exit_code"] == -1 and failed["finished"] and "提权" in failed["error"]
        status, _, body = get(base + "/api/roster/jobs")
        assert json.loads(body)["jobs"][0]["state"] == "失败"
        # 失败的任务不算「运行中」：还能再发起一次
        state["fail"] = False
        status, data = post(base + "/api/roster/jobs/start", {"kind": "roster"})
        assert status == 200 and data["state"] == "等待提权"
    finally:
        srv.shutdown()
        srv.server_close()


def test_both_tools_share_one_capture_slot(tmp_path, monkeypatch):
    """两处都用 pktmon：任一个在跑，另一个的 start 都要 400（写明在跑的是哪个工具）。"""
    from aoqi_sim import webserver

    monkeypatch.setattr(webserver, "ARENA_JOB_RUNNER", lambda args, need_admin: None)
    monkeypatch.setattr(webserver, "ROSTER_JOB_RUNNER", lambda args, need_admin: None)
    srv, base = roster_server(tmp_path)
    arena_dir = os.path.join(str(tmp_path), "capture", "arena-jobs")
    roster_dir = os.path.join(str(tmp_path), "capture", "roster-jobs")
    try:
        # 先起守阵抓取（dry_run：占位状态就是「等待提权」）
        status, first = post(base + "/api/arena/jobs/start", {"kind": "dry_run"})
        assert status == 200 and first["job_id"]
        status, data = post(base + "/api/roster/jobs/start", {"kind": "roster"})
        assert status == 400 and "已有抓取任务在运行" in data["error"]
        assert "守阵抓取" in data["error"]
        assert not os.path.isdir(roster_dir) or os.listdir(roster_dir) == []

        # 把守阵任务标成已结束 → 背包更新可以跑
        path = os.path.join(arena_dir, first["job_id"] + ".json")
        done = read_json(path)
        done.update({"finished": time.time(), "exit_code": 0})
        write_json(path, done)
        status, data = post(base + "/api/roster/jobs/start", {"kind": "roster"})
        assert status == 200 and data["job_id"]

        # 背包更新在跑 → 守阵抓取被拒，并写明是「背包更新」
        status, data = post(base + "/api/arena/jobs/start", {"kind": "dry_run"})
        assert status == 400 and "已有抓取任务在运行" in data["error"] and "背包更新" in data["error"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_concurrent_start_only_one_wins(tmp_path, monkeypatch):
    """并发两次 POST 只能成一个：HTTP 层是多线程的，「查 → 写占位」必须串行。

    把占位状态的写入卡住（模拟第一条还在「查完、还没落盘」的那一瞬间），第二条必须在锁上等，
    等第一条落下占位状态后拿到 400。没有 `_START_LOCK` 时两条都会通过检查 → 两次 200、两次启动。
    """
    from aoqi_sim import webserver

    entered = threading.Event()
    release = threading.Event()
    calls = []
    real_write = webserver._write_job_state
    first = {"done": False}

    def blocking_write(directory, job_id, state):
        if not first["done"]:
            first["done"] = True
            entered.set()
            assert release.wait(10)                      # 卡在「已经查完、正在写占位」的窗口里
        return real_write(directory, job_id, state)

    def runner(args, need_admin):
        calls.append(args)

    monkeypatch.setattr(webserver, "_write_job_state", blocking_write)
    monkeypatch.setattr(webserver, "ROSTER_JOB_RUNNER", runner)
    srv, base = roster_server(tmp_path)
    try:
        result = {}

        def start(key):
            result[key] = post(base + "/api/roster/jobs/start", {"kind": "roster"})

        first_thread = threading.Thread(target=start, args=("first",))
        first_thread.start()
        assert entered.wait(10)                          # 第一条已经过了检查，正卡在写占位状态
        second_thread = threading.Thread(target=start, args=("second",))
        second_thread.start()
        time.sleep(0.5)                                  # 让第二个请求走到锁上（没走到也不影响结论）
        release.set()
        first_thread.join(10)
        second_thread.join(10)
        assert not first_thread.is_alive() and not second_thread.is_alive()

        assert result["first"][0] == 200, result["first"]
        assert result["second"][0] == 400, result["second"]
        assert "已有抓取任务在运行" in result["second"][1]["error"]
        assert len(calls) == 1                           # 只启动了一次（不会两个 pktmon 会话互掐）
        directory = os.path.join(str(tmp_path), "capture", "roster-jobs")
        assert len([name for name in os.listdir(directory) if name.endswith(".json")]) == 1
    finally:
        release.set()
        srv.shutdown()
        srv.server_close()


def test_uac_timeout_keeps_slot_and_pending_state(tmp_path, monkeypatch):
    """UAC 弹窗还没点（提权调用 60 秒超时）不算「启动失败」：名额继续占着，状态留在等待提权。

    否则用户过了 60 秒才点「是」，进程照样起来，而页面已经放开按钮 → 能再点一次 → 两个抓包任务。
    """
    from aoqi_sim import webserver

    def runner(args, need_admin):
        raise webserver.subprocess.TimeoutExpired(args, 60)

    monkeypatch.setattr(webserver, "ROSTER_JOB_RUNNER", runner)
    srv, base = roster_server(tmp_path)
    directory = os.path.join(str(tmp_path), "capture", "roster-jobs")
    try:
        status, data = post(base + "/api/roster/jobs/start", {"kind": "roster"})
        assert status == 200 and data["state"] == "等待提权" and "超时" in data["note"]
        state = read_json(os.path.join(directory, data["job_id"] + ".json"))
        assert state["pending"] is True and state["finished"] is None and state["pid"] is None
        assert "超时" in state["error"]                   # 提示只作记录，不改状态判定
        # 名额还在：第二次 start 仍然 400
        status, data = post(base + "/api/roster/jobs/start", {"kind": "roster"})
        assert status == 400 and "已有抓取任务在运行" in data["error"]
        status, _, body = get(base + "/api/roster/jobs")
        assert json.loads(body)["running"]["state"] == "等待提权"
    finally:
        srv.shutdown()
        srv.server_close()


def test_bad_job_id_writes_nothing_outside_job_dir(tmp_path, monkeypatch, capsys):
    """非法任务 id 不写任何文件：状态/日志路径是用 id 拼的，写下去会落到任务目录之外。"""
    from roster import run_job

    monkeypatch.setattr(run_job.capture, "is_admin", lambda: True)
    base_dir = tmp_path / "上级"
    base_dir.mkdir()
    job_dir = base_dir / "jobs"
    code = run_job.main(["--job-dir", str(job_dir), "--job-id", "..\\逃逸"])
    assert code == 2
    out = capsys.readouterr()
    assert "不合法" in (out.err + out.out)
    assert not job_dir.exists()                          # 连任务目录都不建
    assert sorted(os.listdir(str(base_dir))) == []       # 上级目录里没有 逃逸.json / 逃逸.log
    assert not (tmp_path / "逃逸.json").exists() and not (tmp_path / "逃逸.log").exists()


def test_job_id_regex_rejects_trailing_newline():
    """`$` 会放过结尾一个换行，任务 id 用 `\\Z` 卡死。"""
    assert webjobs.JOB_ID_RE.match("a-1") is not None
    assert webjobs.JOB_ID_RE.match("a-1\n") is None
    assert webjobs.JOB_ID_RE.match("..\\逃逸") is None
    assert webjobs.JOB_ID_RE.match("a/b") is None
