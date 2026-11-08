# -*- coding: utf-8 -*-
"""新精灵头像的自动检查与后台补齐：`aoqi_sim/avatar_jobs.py` 的纯函数 + `/api/avatar/*` 四条接口。

全部用合成数据与假函数：不读真实 `cache/`、`web/assets/official/`、`tmp/ffdec/`，
**不联网、不真起 FFDec、不写真实 manifest**（启动 runner 一律注入假函数）。
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from aoqi_sim import avatar_jobs                                         # noqa: E402
from aoqi_sim.webserver import SimContext, make_server                      # noqa: E402
from tests.sim.test_webserver import WEB_DIR, get                           # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
OLD_NAME = "versiondata~20261022525617420.swf"
NEW_NAME = "versiondata~20261105868999480.swf"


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


def manifest_fixture(index=(5257, 5259), missing=(5648,)):
    return {
        "schema": 1,
        "generated_at": "2026-10-29T15:31:16+0800",
        "peticon": {
            "schema": "aoqi/flash-avatars/1",
            "status": "partial",
            "generated_at": "2026-10-29T15:31:16+0800",
            "generator": "tools/fetch_flash_avatars.py",
            "index": {str(race): "peticon/%s.png" % race for race in index},
            "files": {str(race): {"rel": "peticon/%s.png" % race, "kind": "icon",
                                  "sha256": "0" * 64} for race in index},
            "missing": [{"race_id": race} for race in missing],
            "superseded": {"6528": {"new_rel": "peticon/7405.png"}},
            "orphan_icons": [4, 5],
            "source": {"manifest_name": OLD_NAME},
            "render": {"scale": 4},
            "renderer": {"version": "26.4.0"},
        },
    }


def report_fixture(job_id="20261108-201500", new_candidates=23, rendered=22, exit_code=0):
    return {
        "schema": "aoqi/avatar-sync/1",
        "job_id": job_id,
        "script": "tools/sync_new_avatars.py",
        "started": 1762608900.0,
        "finished": 1762608952.4,
        "duration_s": 52.3,
        "exit_code": exit_code,
        "verdict": {"checked": True, "changed": bool(rendered), "new_candidates": new_candidates,
                    "rendered": rendered, "reused": 1679, "failed": 0,
                    "official_absent": 9, "superseded_added": 0},
        "manifest": {"before": {"index": 1840, "files": 1679},
                     "after": {"index": 1863, "files": 1701}, "written": bool(rendered),
                     "restored": False, "backup": "manifest.json.bak-avatar"},
        "resources": {"refresh": "offline", "changed": False,
                      "manifest_name_before": OLD_NAME, "manifest_name": NEW_NAME,
                      "skin_table": {"version": "2026102266221477",
                                     "declared_version": "2026110565458142", "stale": True},
                      "notes": [], "error": None},
        "targets": [{"race_id": 7666, "status": "exported"}],
        "absent": [{"race_id": race, "reason": "下载失败：HTTP 404"}
                   for race in (5648, 5650, 5652, 5654, 6806, 6808, 7464, 9998, 75999)],
        "checks": [], "warnings": [],
        "log": job_id + ".log",
    }


def make_program(tmp_path, *, manifest=True, jar=True, latest=None, local=NEW_NAME):
    """合成一个「程序目录」：web/assets/official/manifest.json、tmp/ffdec/ffdec.jar、cache/。"""
    program = os.path.join(str(tmp_path), "prog")
    os.makedirs(os.path.join(program, "web", "assets", "official"), exist_ok=True)
    if manifest:
        write_json(os.path.join(program, "web", "assets", "official", "manifest.json"),
                   manifest_fixture())
    os.makedirs(os.path.join(program, "tmp", "ffdec"), exist_ok=True)
    if jar:
        with open(os.path.join(program, "tmp", "ffdec", "ffdec.jar"), "wb") as stream:
            stream.write(b"jar")
    play = os.path.join(program, "cache", "play")
    os.makedirs(play, exist_ok=True)
    for name in (OLD_NAME, local):
        if name:
            with open(os.path.join(play, name), "wb") as stream:
                stream.write(b"swf")
    job_dir = avatar_jobs.jobs_dir(os.path.join(program, "cache"))
    if latest is not None:
        write_json(os.path.join(job_dir, "latest.json"), latest)
    return program


def avatar_context(program):
    """只读资产都在 program 下的 SimContext；loader 一被调用就报错（status 不许加载官方资源）。"""
    def loader():                                       # pragma: no cover - 被调到就是错
        raise AssertionError("头像接口不应加载官方资源（SimContext.src()）")

    return SimContext(program, os.path.join(program, "cache"), 8001, loader=loader,
                      roster_dir=program, capture_dir=program)


def avatar_server(tmp_path, program, *, avatar_auto=True):
    root = os.path.join(str(tmp_path), "output")
    os.makedirs(root, exist_ok=True)
    srv = make_server(root, 0, WEB_DIR, program, sim=avatar_context(program),
                      avatar_auto=avatar_auto)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def post(url, body, origin=None, content_type="application/json"):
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


def flag_value(command, flag):
    return command[command.index(flag) + 1]


def job_dir_of(program):
    return avatar_jobs.jobs_dir(os.path.join(program, "cache"))


def write_job(job_dir, job_id, started, exit_code=0, **extra):
    state = {"job_id": job_id, "kind": "avatar", "args": {}, "pid": None, "started": started,
             "finished": started + 30, "exit_code": exit_code, "pending": None}
    state.update(extra)
    write_json(os.path.join(job_dir, job_id + ".json"), state)
    return state


# ---------------------------------------------------------------- 纯函数：validate_request

def test_validate_request_defaults_and_force():
    assert avatar_jobs.validate_request({}) == {"kind": "sync", "force": False}
    assert avatar_jobs.validate_request({"force": True}) == {"kind": "sync", "force": True}
    assert avatar_jobs.validate_request({"kind": "sync"}) == {"kind": "sync", "force": False}
    assert avatar_jobs.validate_request({"kind": "sync", "force": None}) == {"kind": "sync", "force": False}


@pytest.mark.parametrize("body", [
    None, [], "不是对象",
    {"kind": "nope"}, {"kind": ""}, {"kind": "roster"},
    {"force": "true"}, {"force": 1}, {"force": "yes"},
])
def test_validate_request_rejects_bad_input(body):
    with pytest.raises(ValueError):
        avatar_jobs.validate_request(body)


# ---------------------------------------------------------------- 纯函数：冷却 / 开关 / 版本

def subset(data, keys):
    return {key: data.get(key) for key in keys}


def test_cooldown_matrix(tmp_path):
    now = 1762608900.0

    def fresh(name):
        directory = os.path.join(str(tmp_path), name)
        os.makedirs(directory, exist_ok=True)
        return directory

    empty = avatar_jobs.cooldown(fresh("empty"), hours=6, now=now)
    assert subset(empty, ("active", "until", "hours", "last_job")) == {
        "active": False, "until": None, "hours": 6, "last_job": None}

    near = fresh("near")
    write_job(near, "a", now - 5.9 * 3600)
    cooled = avatar_jobs.cooldown(near, hours=6, now=now)
    assert cooled["active"] is True and cooled["last_job"] == "a"
    assert cooled["until"] == pytest.approx(now - 5.9 * 3600 + 6 * 3600)
    assert cooled["hours"] == 6 and cooled["last_started"] == pytest.approx(now - 5.9 * 3600)

    old = fresh("old")
    write_job(old, "b", now - 6.1 * 3600)
    stale = avatar_jobs.cooldown(old, hours=6, now=now)
    assert stale["active"] is False and stale["last_job"] == "b"

    off = avatar_jobs.cooldown(near, hours=0, now=now)
    assert subset(off, ("active", "until", "hours", "last_job")) == {
        "active": False, "until": None, "hours": 0, "last_job": "a"}

    # 失败也算「上次尝试」：别每页一开就重试
    failed_dir = fresh("failed")
    write_job(failed_dir, "c", now - 600, exit_code=3)
    failed = avatar_jobs.cooldown(failed_dir, hours=6, now=now)
    assert failed["active"] is True and failed["last_job"] == "c"


def test_cooldown_ignores_skipped_state(tmp_path):
    """脚本命中冷却时写的 `skipped: true` 状态不计入冷却，否则会无限顺延。"""
    directory = os.path.join(str(tmp_path), "jobs")
    now = 1762608900.0
    write_job(directory, "real", now - 7 * 3600, exit_code=0)
    write_job(directory, "skip", now - 300, exit_code=0, skipped=True)
    cooled = avatar_jobs.cooldown(directory, hours=6, now=now)
    assert cooled["active"] is False and cooled["last_job"] == "real"


def test_list_jobs_ignores_report_and_latest(tmp_path):
    """任务目录里的 `<id>.report.json` 与 `latest.json` 也是 JSON，不能当第二条任务。"""
    directory = job_dir_of(make_program(tmp_path))
    write_job(directory, "j1", 1762608900.0, exit_code=0)
    write_json(os.path.join(directory, "j1.report.json"), report_fixture("j1"))
    write_json(os.path.join(directory, "latest.json"), report_fixture("j1"))
    write_json(os.path.join(directory, "随便.json"), {"job_id": "随便"})      # 非法 id：整个跳过
    jobs = avatar_jobs.list_jobs(directory, limit=None)
    assert [job["job_id"] for job in jobs] == ["j1"]
    assert jobs[0]["state"] == "已结束"
    assert avatar_jobs.report_of(directory)["job_id"] == "j1"
    assert avatar_jobs.report_of(directory, "j1")["job_id"] == "j1"


def test_cooldown_hours_from_env(monkeypatch, tmp_path):
    directory = os.path.join(str(tmp_path), "jobs")
    write_job(directory, "a", time.time() - 2 * 3600)
    monkeypatch.setenv(avatar_jobs.COOLDOWN_ENV, "1")
    assert avatar_jobs.cooldown(directory)["active"] is False       # 1 小时前就过了冷却
    monkeypatch.setenv(avatar_jobs.COOLDOWN_ENV, "3")
    assert avatar_jobs.cooldown(directory)["active"] is True
    monkeypatch.setenv(avatar_jobs.COOLDOWN_ENV, "不是数字")
    assert avatar_jobs.cooldown(directory)["hours"] == avatar_jobs.DEFAULT_COOLDOWN_HOURS
    monkeypatch.setenv(avatar_jobs.COOLDOWN_ENV, "0")
    assert avatar_jobs.cooldown(directory)["active"] is False        # 0 = 关闭冷却


@pytest.mark.parametrize("value,expected", [
    ("0", False), ("false", False), ("OFF", False), ("no", False), ("No", False),
    ("1", True), ("true", True), ("", True), ("yes", True),
])
def test_auto_enabled_env(monkeypatch, value, expected):
    monkeypatch.setenv(avatar_jobs.AUTO_ENV, value)
    assert avatar_jobs.auto_enabled() is expected


def test_auto_enabled_default_is_on(monkeypatch):
    monkeypatch.delenv(avatar_jobs.AUTO_ENV, raising=False)
    assert avatar_jobs.auto_enabled() is True
    assert avatar_jobs.auto_enabled({}) is True
    assert avatar_jobs.auto_enabled({avatar_jobs.AUTO_ENV: "0"}) is False


def test_version_helpers(tmp_path):
    assert avatar_jobs.version_of(OLD_NAME) == "20261022525617420"
    assert avatar_jobs.version_of("versiondata~abc.swf") is None
    assert avatar_jobs.version_of("别的文件.swf") is None
    assert avatar_jobs.version_is_newer(NEW_NAME, OLD_NAME) is True
    assert avatar_jobs.version_is_newer(OLD_NAME, NEW_NAME) is False
    assert avatar_jobs.version_is_newer(OLD_NAME, OLD_NAME) is False
    assert avatar_jobs.version_is_newer(NEW_NAME, None) is False

    program = make_program(tmp_path)
    assert avatar_jobs.local_version(os.path.join(program, "cache")) == NEW_NAME
    assert avatar_jobs.local_version(str(tmp_path / "不存在")) is None


# ---------------------------------------------------------------- 纯函数：check_reasons / auto_decision

def status_of(manifest=True, newer=True, report=None, jar=True, job=None, cooldown=None):
    return {
        "manifest": ({"manifest_name": OLD_NAME, "status": "partial"} if manifest else None),
        "local": {"versiondata": NEW_NAME if newer else OLD_NAME,
                  "versiondata_is_newer": newer},
        "report": report,
        "renderer": {"jar": jar},
        "job": job,
        "cooldown": cooldown or {"active": False, "until": None, "hours": 6, "last_job": None},
    }


def test_check_reasons_no_manifest():
    reasons = avatar_jobs.check_reasons(status_of(manifest=False))
    assert len(reasons) == 1 and "还没有头像清单" in reasons[0]


def test_check_reasons_local_newer():
    reasons = avatar_jobs.check_reasons(status_of())
    assert len(reasons) == 1
    assert "本地官方清单比头像清单新" in reasons[0]
    assert OLD_NAME in reasons[0] and NEW_NAME in reasons[0]


def test_check_reasons_never_checked():
    reasons = avatar_jobs.check_reasons(status_of(newer=False))
    assert reasons == ["还没跑过检查"]


def test_check_reasons_ignores_partial_status():
    # manifest.status == "partial" 是 9 只官方缺失的常态，不能当门禁
    status = status_of(newer=False)
    status["manifest"]["status"] = "partial"
    assert avatar_jobs.check_reasons(status) == ["还没跑过检查"]
    # 有报告且没有新精灵 → 空列表（不触发）
    status["report"] = {"exit_code": 0, "verdict": {"new_candidates": 0}}
    assert avatar_jobs.check_reasons(status) == []


def test_check_reasons_failed_with_new_candidates():
    reasons = avatar_jobs.check_reasons(status_of(
        newer=False, report={"exit_code": 3, "verdict": {"new_candidates": 23}}))
    assert len(reasons) == 1 and "23 只新精灵但没补齐（退出码 3）" in reasons[0]
    # 补齐成功（退出码 0）就不该再触发，即使报告里记着新精灵只数
    ok = avatar_jobs.check_reasons(status_of(
        newer=False, report={"exit_code": 0, "verdict": {"new_candidates": 23}}))
    assert ok == []


def test_auto_decision_matrix():
    for enabled in (True, False):
        for jar in (True, False):
            for running in (True, False):
                for cooled in (True, False):
                    status = status_of(jar=jar,
                                       job={"job_id": "j", "state": "运行中" if running else "已结束"},
                                       cooldown={"active": cooled, "until": None, "hours": 6})
                    decision = avatar_jobs.auto_decision(status, enabled=enabled)
                    assert decision["should_start"] is bool(enabled and jar and not running and not cooled)
                    assert decision["enabled"] is enabled
                    assert decision["renderer"] is jar
                    assert decision["running"] is running
                    assert decision["reasons"] == avatar_jobs.check_reasons(status)


def test_auto_decision_without_manifest_and_renderer():
    decision = avatar_jobs.auto_decision({"manifest": None, "renderer": {"jar": True}}, enabled=True)
    assert decision["should_start"] is True
    assert len(decision["reasons"]) == 1
    assert avatar_jobs.auto_decision({"manifest": None, "renderer": {"jar": False}},
                                     enabled=True)["should_start"] is False


# ---------------------------------------------------------------- 纯函数：manifest 摘要 / 报告

def test_summarize_manifest_counts():
    info = avatar_jobs.summarize_manifest(manifest_fixture())
    assert info["index"] == 2 and info["files"] == 2 and info["missing"] == 1
    assert info["candidates"] == 3                      # 索引 + 官方缺失
    assert info["superseded"] == 1 and info["orphan_icons"] == 2
    assert info["status"] == "partial"
    assert info["manifest_name"] == OLD_NAME
    assert info["render_scale"] == 4 and info["renderer_version"] == "26.4.0"
    assert info["generator"] == "tools/fetch_flash_avatars.py"


def test_manifest_info_reads_and_caches(tmp_path):
    program = make_program(tmp_path)
    first = avatar_jobs.manifest_info(program)
    assert first["index"] == 2
    assert avatar_jobs.manifest_info(program) is first    # 命中 (path, mtime, size) 缓存
    path = os.path.join(program, "web", "assets", "official", "manifest.json")
    write_json(path, manifest_fixture(index=(5257, 5259, 7666)))
    os.utime(path, (time.time() + 5, time.time() + 5))
    assert avatar_jobs.manifest_info(program)["index"] == 3    # 变了就重读


def test_manifest_info_missing_or_broken(tmp_path):
    program = os.path.join(str(tmp_path), "prog")
    assert avatar_jobs.manifest_info(program) is None
    path = os.path.join(program, "web", "assets", "official", "manifest.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("{ 不是 JSON")
    assert avatar_jobs.manifest_info(program) is None
    # 坏文件之后修好：不能一直留在「读不到」的缓存里
    write_json(path, manifest_fixture())
    assert avatar_jobs.manifest_info(program)["index"] == 2


def test_gap_summary_without_report():
    gap = avatar_jobs.gap_summary(None)
    assert gap["known"] is False
    assert gap["new_candidates"] is None and gap["rendered"] is None      # 不许填 0
    assert gap["absent_race_ids"] is None


def test_gap_summary_truncates_absent_list():
    report = report_fixture()
    report["absent"] = [{"race_id": 1000 + i} for i in range(30)]
    gap = avatar_jobs.gap_summary(report, limit=20)
    assert gap["known"] is True and gap["source"] == "report"
    assert gap["new_candidates"] == 23 and gap["rendered"] == 22
    assert len(gap["absent_race_ids"]) == 20 and gap["absent_race_total"] == 30
    assert gap["checked_at"] and gap["checked_at"].startswith("2025-11-08")


def test_report_of_latest_and_by_id(tmp_path):
    program = make_program(tmp_path)
    directory = job_dir_of(program)
    write_json(os.path.join(directory, "j1.report.json"), report_fixture("j1"))
    assert avatar_jobs.report_of(directory) == report_fixture("j1")
    assert avatar_jobs.report_of(directory, "j1")["job_id"] == "j1"
    assert avatar_jobs.report_of(directory, "j2") is None
    write_json(os.path.join(directory, "latest.json"), report_fixture("j2"))
    assert avatar_jobs.report_of(directory)["job_id"] == "j2"      # latest.json 优先
    with pytest.raises(ValueError):
        avatar_jobs.report_of(directory, "..\\逃逸")


def test_summarize_report_drops_details():
    summary = avatar_jobs.summarize_report(report_fixture())
    assert summary["exit_code"] == 0
    assert summary["verdict"]["rendered"] == 22
    assert summary["checked_at"] and summary["checked_at"].startswith("2025-11-08")
    assert "targets" not in summary and "absent" not in summary
    assert avatar_jobs.summarize_report(None) is None


def test_job_text_chinese():
    assert "正在补齐头像（3/7）" in avatar_jobs.job_text(
        {"state": "运行中", "progress": {"stage": "render", "done": 3, "total": 7}})
    assert avatar_jobs.job_text({"state": "运行中", "progress": {"stage": "parse"}}) == "正在解析图鉴…"
    assert avatar_jobs.job_text({"state": "运行中"}) == "正在检查新精灵头像…"
    assert avatar_jobs.job_text({"state": "已结束", "exit_code": 0}) == "已结束"
    failed = avatar_jobs.job_text({"state": "失败", "exit_code": 3, "error": "渲染失败"})
    assert "渲染失败" in failed and "退出码 3" in failed
    assert avatar_jobs.job_text({"state": "中断"}) == "已中断（进程不在了）"


# ---------------------------------------------------------------- 启动：命令行拼装

def test_launch_builds_sync_command(tmp_path):
    seen = []
    program = make_program(tmp_path)
    directory = job_dir_of(program)
    params = avatar_jobs.paths_for(program, os.path.join(program, "cache"))
    command = avatar_jobs.launch(program, directory, "20261108-201500", params,
                                 lambda args, need_admin: seen.append((list(args), need_admin)))
    assert command[0] == sys.executable
    assert command[1] == os.path.join(program, "tools", "sync_new_avatars.py")
    assert flag_value(command, "--job-dir") == os.path.abspath(directory)
    assert flag_value(command, "--job-id") == "20261108-201500"
    assert flag_value(command, "--out") == avatar_jobs.out_dir(program)
    assert flag_value(command, "--cache") == os.path.join(program, "cache")
    assert flag_value(command, "--ffdec") == os.path.join(program, "tmp", "ffdec")
    assert flag_value(command, "--jobs") == "4"
    assert "--force" not in command and "--refresh" not in command
    # 头像同步不需要管理员：need_admin=False → 默认 runner 用 CREATE_NO_WINDOW，不弹 UAC
    assert seen == [(command, False)]


def test_launch_appends_bare_force_and_refresh(tmp_path):
    seen = []
    program = make_program(tmp_path)
    params = avatar_jobs.paths_for(program, os.path.join(program, "cache"))
    params.update({"force": True, "refresh": True})
    command = avatar_jobs.launch(program, job_dir_of(program), "j1", params,
                                 lambda args, need_admin: seen.append(list(args)))
    assert "--force" in command and "--refresh" in command
    assert seen[0] == command
    # 质量：无值开关追加在末尾，argparse 的 store_true 不会多收一个值
    assert command[-2:] == ["--refresh", "--force"] or command[-2:] == ["--force", "--refresh"]


def test_paths_for_defaults(tmp_path):
    program = make_program(tmp_path)
    paths = avatar_jobs.paths_for(program, os.path.join(program, "cache"))
    assert paths["out"] == os.path.join(program, "web", "assets", "official")
    assert paths["ffdec"] == os.path.join(program, "tmp", "ffdec")
    assert paths["jobs"] == 4


def test_renderer_info_only_checks_jar(tmp_path):
    program = make_program(tmp_path)
    assert avatar_jobs.renderer_info(program, {"renderer_version": "26.4.0"}) == {
        "ffdec_dir": "tmp/ffdec", "jar": True, "version": "26.4.0",
        "note": "只检查 ffdec.jar 是否存在；java 不可用会在任务里以退出码 2 失败"}
    bare = make_program(os.path.join(str(tmp_path), "bare"), jar=False, manifest=False)
    info = avatar_jobs.renderer_info(bare)
    assert info["jar"] is False and info["version"] is None


def test_sources_cache_reports_presence(tmp_path):
    cache = os.path.join(str(tmp_path), "cache")
    os.makedirs(cache, exist_ok=True)
    assert avatar_jobs.sources_cache(cache)["present"] is False
    write_json(os.path.join(cache, "sources-abcdef0123456789.json"), {"schema": 1})
    info = avatar_jobs.sources_cache(cache)
    assert info["present"] is True and info["fingerprint"] == "abcdef0123456789"
    assert "不保证" in info["note"]
    assert avatar_jobs.sources_cache(str(tmp_path / "无此目录"))["present"] is False


# ---------------------------------------------------------------- 接口：status

def test_status_offline_shape(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    calls = []
    monkeypatch.setattr(webserver, "AVATAR_JOB_RUNNER", lambda args, need_admin: calls.append(args))
    program = make_program(tmp_path, latest=report_fixture())
    srv, base = avatar_server(tmp_path, program)
    try:
        status, ctype, body = get(base + "/api/avatar/status")
        data = json.loads(body)
        assert status == 200 and ctype.startswith("application/json")
        assert data["available"] is True
        assert data["manifest"]["index"] == 2 and data["manifest"]["files"] == 2
        assert data["manifest"]["manifest_name"] == OLD_NAME
        assert data["manifest"]["status"] == "partial"
        assert data["local"]["versiondata"] == NEW_NAME
        assert data["local"]["versiondata_is_newer"] is True
        assert data["gap"]["known"] is True and data["gap"]["new_candidates"] == 23
        assert data["gap"]["rendered"] == 22 and data["gap"]["official_absent"] == 9
        assert data["gap"]["absent_race_total"] == 9 and 5648 in data["gap"]["absent_race_ids"]
        assert data["report"]["exit_code"] == 0
        assert data["renderer"]["jar"] is True
        assert data["renderer"]["ffdec_dir"].replace("\\", "/") == "tmp/ffdec"
        assert data["renderer"]["version"] == "26.4.0"
        assert data["cooldown"]["active"] is False and data["cooldown"]["hours"] == 6
        assert data["job"] is None
        assert data["job_dir"].replace("\\", "/").endswith("/cache/avatar-jobs")
        # avatar_auto=True + 有缺口 + 有 FFDec + 不在冷却 + 无任务 → 该自动起
        assert data["auto"]["enabled"] is True and data["auto"]["should_start"] is True
        assert data["auto"]["reasons"] and "本地官方清单比头像清单新" in data["auto"]["reasons"][0]
        # status 本身绝不触发同步：不会落下任何任务状态（只有测试预置的 latest.json）
        assert calls == []
        assert [name for name in os.listdir(job_dir_of(program))
                if name.endswith(".json") and not name.endswith(".report.json")
                and name != "latest.json"] == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_status_without_manifest(tmp_path):
    program = make_program(tmp_path, manifest=False)
    srv, base = avatar_server(tmp_path, program)
    try:
        status, _, body = get(base + "/api/avatar/status")
        data = json.loads(body)
        assert status == 200
        assert data["available"] is False and data["manifest"] is None
        assert data["gap"]["known"] is False and data["gap"]["new_candidates"] is None
        assert any("还没有头像清单" in reason for reason in data["auto"]["reasons"])
        assert data["auto"]["should_start"] is True      # 清单都没有，当然要补（FFDec 在）
    finally:
        srv.shutdown()
        srv.server_close()


def test_status_does_not_load_official_resources(tmp_path):
    """status 只读文件：SimContext 的 loader 一被调用就断言失败（这里能 200 说明没加载）。"""
    program = make_program(tmp_path)
    srv, base = avatar_server(tmp_path, program)
    try:
        assert get(base + "/api/avatar/status")[0] == 200
        assert get(base + "/api/avatar/status")[0] == 200     # 热路径也照常
    finally:
        srv.shutdown()
        srv.server_close()


def test_auto_off_by_default_in_make_server(tmp_path):
    """不传 avatar_auto 的 make_server（pytest 里大量既有用例）默认关闭自动补齐。"""
    program = make_program(tmp_path)
    srv, base = avatar_server(tmp_path, program, avatar_auto=False)
    try:
        status, _, body = get(base + "/api/avatar/status")
        data = json.loads(body)
        assert status == 200
        assert data["auto"]["enabled"] is False
        assert data["auto"]["should_start"] is False
        assert data["auto"]["reasons"]                     # 原因照常给出，只是不会自动起
        assert any("自动补齐已关闭" in note for note in data["notes"])
    finally:
        srv.shutdown()
        srv.server_close()


def test_status_without_renderer_and_with_job(tmp_path):
    program = make_program(tmp_path, jar=False)
    directory = job_dir_of(program)
    write_job(directory, "j1", time.time() - 100, exit_code=None, finished=None, pid=os.getpid())
    srv, base = avatar_server(tmp_path, program)
    try:
        data = json.loads(get(base + "/api/avatar/status")[2])
        assert data["renderer"]["jar"] is False
        assert data["auto"]["should_start"] is False        # 没有 ffdec.jar 就不自动起
        assert data["auto"]["running"] is True              # 活 pid → 运行中
        assert data["job"]["job_id"] == "j1" and data["job"]["state"] == "运行中"
        assert any("没有便携 FFDec" in note for note in data["notes"])
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- 接口：sync / start / log

def test_sync_status_endpoint(tmp_path):
    program = make_program(tmp_path)
    srv, base = avatar_server(tmp_path, program)
    try:
        assert get(base + "/api/avatar/sync")[0] == 404          # 还没有任务
        assert get(base + "/api/avatar/sync?job=nope")[0] == 404
        assert get(base + "/api/avatar/sync?job=..%2Fx")[0] == 400
        write_job(job_dir_of(program), "j1", time.time() - 20, exit_code=0)
        status, _, body = get(base + "/api/avatar/sync")
        data = json.loads(body)
        assert status == 200 and data["job_id"] == "j1"
        assert data["state"] == "已结束" and data["text"] == "已结束"
        assert get(base + "/api/avatar/sync?job=j1")[0] == 200
        assert get(base + "/api/avatar/sync?job=j2")[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_start_writes_placeholder_and_calls_runner(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    calls = []
    monkeypatch.setattr(webserver, "AVATAR_JOB_RUNNER",
                        lambda args, need_admin: calls.append((list(args), need_admin)))
    program = make_program(tmp_path)
    srv, base = avatar_server(tmp_path, program)
    directory = job_dir_of(program)
    try:
        status, data = post(base + "/api/avatar/sync/start", {"force": False})
        assert status == 200 and data["job_id"]
        assert data["state"] == "运行中"
        assert data["progress"] == {"stage": "parse", "done": 0, "total": None}
        job_id = data["job_id"]
        state_path = os.path.join(directory, job_id + ".json")
        assert os.path.isfile(state_path) and not os.path.exists(state_path + ".tmp")
        state = read_json(state_path)
        assert state["pending"] is True and state["pid"] is None and state["finished"] is None
        assert state["kind"] == "sync"
        assert state["args"]["out"] == avatar_jobs.out_dir(program)
        assert state["args"]["cache"] == os.path.join(program, "cache")
        assert state["args"]["ffdec"] == os.path.join(program, "tmp", "ffdec")
        assert state["args"]["force"] is False
        # runner 收到的命令行：job 目录/id + out/cache/ffdec/jobs；不需要管理员
        command, need_admin = calls[0]
        assert need_admin is False
        assert flag_value(command, "--job-id") == job_id
        assert flag_value(command, "--job-dir") == os.path.abspath(directory)
        assert flag_value(command, "--out") == avatar_jobs.out_dir(program)
        assert flag_value(command, "--cache") == os.path.join(program, "cache")
        assert flag_value(command, "--ffdec") == os.path.join(program, "tmp", "ffdec")
        assert "--force" not in command
        # 占位状态（pending）在 120 秒内算「等待提权」→ 已有任务在跑
        status, data = post(base + "/api/avatar/sync/start", {})
        assert status == 400 and "已有头像同步在运行" in data["error"]
        assert data["code"] == "running"
        listed = json.loads(get(base + "/api/avatar/status")[2])
        assert listed["auto"]["running"] is True and listed["job"]["state"] == "等待提权"
    finally:
        srv.shutdown()
        srv.server_close()


def test_start_rejected_when_cooldown_and_force_bypasses(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    calls = []
    monkeypatch.setattr(webserver, "AVATAR_JOB_RUNNER",
                        lambda args, need_admin: calls.append((list(args), need_admin)))
    program = make_program(tmp_path)
    write_job(job_dir_of(program), "20261108-200000", time.time() - 5.9 * 3600, exit_code=0)
    srv, base = avatar_server(tmp_path, program)
    try:
        status, data = post(base + "/api/avatar/sync/start", {})
        assert status == 400 and data["code"] == "cooldown"
        assert "距上次检查不足 6 小时" in data["error"]
        assert "20261108-200000" in data["error"]
        assert calls == []
        # 手动「立即补齐」：force 绕过冷却
        status, data = post(base + "/api/avatar/sync/start", {"force": True})
        assert status == 200 and data["job_id"]
        assert calls and "--force" in calls[0][0]
        assert read_json(os.path.join(job_dir_of(program), data["job_id"] + ".json"))["args"]["force"] is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_start_rejects_foreign_origin(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    calls = []
    monkeypatch.setattr(webserver, "AVATAR_JOB_RUNNER",
                        lambda args, need_admin: calls.append(args))
    program = make_program(tmp_path)
    srv, base = avatar_server(tmp_path, program)
    directory = job_dir_of(program)
    try:
        status, data = post(base + "/api/avatar/sync/start", {}, origin="http://evil.example")
        assert status == 400 and "本机" in data["error"]
        assert calls == []
        assert not os.path.isdir(directory) or os.listdir(directory) == []
        # localhost / 127.0.0.1 都算本机
        assert post(base + "/api/avatar/sync/start", {}, origin="http://localhost:8765")[0] == 200
        assert len(calls) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_start_rejected_without_renderer(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    calls = []
    monkeypatch.setattr(webserver, "AVATAR_JOB_RUNNER",
                        lambda args, need_admin: calls.append(args))
    program = make_program(tmp_path, jar=False)
    srv, base = avatar_server(tmp_path, program)
    try:
        status, data = post(base + "/api/avatar/sync/start", {"force": True})
        assert status == 400 and data["code"] == "no_renderer"
        assert "ffdec.jar" in data["error"]
        assert calls == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_start_rejects_bad_body(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    monkeypatch.setattr(webserver, "AVATAR_JOB_RUNNER", lambda args, need_admin: None)
    program = make_program(tmp_path)
    srv, base = avatar_server(tmp_path, program)
    try:
        for body, needle in (({"kind": "nope"}, "未知的头像同步种类"),
                             ({"force": "true"}, "force 应为布尔值")):
            status, data = post(base + "/api/avatar/sync/start", body)
            assert status == 400 and needle in data["error"], body
        assert not os.path.isdir(job_dir_of(program)) or os.listdir(job_dir_of(program)) == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_start_reports_launch_failure(tmp_path, monkeypatch):
    from aoqi_sim import webserver

    def runner(args, need_admin):
        raise RuntimeError("python 找不到")

    monkeypatch.setattr(webserver, "AVATAR_JOB_RUNNER", runner)
    program = make_program(tmp_path)
    srv, base = avatar_server(tmp_path, program)
    try:
        status, data = post(base + "/api/avatar/sync/start", {"force": True})
        assert status == 400 and data["code"] == "launch"
        assert "启动头像同步失败" in data["error"] and "python 找不到" in data["error"]
        directory = job_dir_of(program)
        names = [name for name in os.listdir(directory) if name.endswith(".json")]
        assert len(names) == 1
        failed = read_json(os.path.join(directory, names[0]))
        assert failed["exit_code"] == -1 and failed["finished"] and "启动失败" in failed["error"]
        # 失败的任务不算「运行中」：还能再发起一次（这里 runner 照旧失败，只要不是 400 running）
        status, data = post(base + "/api/avatar/sync/start", {"force": True})
        assert data.get("code") == "launch"
    finally:
        srv.shutdown()
        srv.server_close()


def test_concurrent_start_only_one_wins(tmp_path, monkeypatch):
    """并发两次 POST 只能成一个：HTTP 层是多线程的，「查 → 定 id → 写占位」必须串行。"""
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
            assert release.wait(10)
        return real_write(directory, job_id, state)

    monkeypatch.setattr(webserver, "_write_job_state", blocking_write)
    monkeypatch.setattr(webserver, "AVATAR_JOB_RUNNER",
                        lambda args, need_admin: calls.append(args))
    program = make_program(tmp_path)
    srv, base = avatar_server(tmp_path, program)
    try:
        result = {}

        def start(key):
            result[key] = post(base + "/api/avatar/sync/start", {"force": True})

        first_thread = threading.Thread(target=start, args=("first",))
        first_thread.start()
        assert entered.wait(10)
        second_thread = threading.Thread(target=start, args=("second",))
        second_thread.start()
        time.sleep(0.5)
        release.set()
        first_thread.join(10)
        second_thread.join(10)
        assert not first_thread.is_alive() and not second_thread.is_alive()
        assert result["first"][0] == 200, result["first"]
        assert result["second"][0] == 400, result["second"]
        assert "已有头像同步在运行" in result["second"][1]["error"]
        assert len(calls) == 1
        directory = job_dir_of(program)
        assert len([name for name in os.listdir(directory) if name.endswith(".json")]) == 1
    finally:
        release.set()
        srv.shutdown()
        srv.server_close()


def test_jobs_log_tail_and_bad_id(tmp_path):
    program = make_program(tmp_path)
    srv, base = avatar_server(tmp_path, program)
    directory = job_dir_of(program)
    try:
        assert get(base + "/api/avatar/sync/log")[0] == 400
        assert get(base + "/api/avatar/sync/log?id=..%2Fx")[0] == 400
        assert get(base + "/api/avatar/sync/log?id=j1")[0] == 404
        assert get(base + "/api/avatar/sync/log?id=j1&lines=abc")[0] == 400
        write_job(directory, "j1", time.time() - 60)
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, "j1.log"), "w", encoding="utf-8") as stream:
            stream.write("第一行\n第二行\n第三行\n")
        status, _, body = get(base + "/api/avatar/sync/log?id=j1&lines=2")
        assert status == 200 and json.loads(body) == {"job_id": "j1", "lines": ["第二行", "第三行"]}
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- 接线与前端自检

def test_frontend_static_wiring():
    """前端接线：更新数据页的「精灵头像」卡、三个页面的自动触发、无刷新换图的监听与接口。"""
    page = open(os.path.join(ROOT, "web", "js", "data", "home.js"), encoding="utf-8").read()
    for needle in ("精灵头像", "立即补齐", "api.avatarStatus", "api.avatarSyncStart",
                   "api.avatarSyncLog", "onManifestReload", "maybeStart", "coverageText",
                   "absentText", "clearInterval"):
        assert needle in page, needle
    assert "document.createElement" not in page and "innerHTML" not in page   # 一律走 util.el/fill
    for relative in (("web", "js", "sim", "home.js"), ("web", "js", "sim", "editor.js")):
        source = open(os.path.join(ROOT, *relative), encoding="utf-8").read()
        for needle in ("maybeStart", "onPageManifestReload", "banner"):
            assert needle in source, (relative, needle)
    assert "avatarSync.maybeStart" in open(os.path.join(ROOT, "web", "js", "main.js"),
                                           encoding="utf-8").read()
    assets = open(os.path.join(ROOT, "web", "js", "assets.js"), encoding="utf-8").read()
    for needle in ("MANIFEST_EVENT", "export async function reloadManifest",
                   "export function onManifestReload",
                   "is-fallback", "没有官方头像，用属性色 + 名字首字占位"):
        assert needle in assets, needle
    api = open(os.path.join(ROOT, "web", "js", "api.js"), encoding="utf-8").read()
    for name in ("avatarStatus:", "avatarSync:", "avatarSyncLog:", "avatarSyncStart:"):
        assert name in api, name
    css = open(os.path.join(ROOT, "web", "app.css"), encoding="utf-8").read()
    for needle in (".asset-sync", ".asset-sync.is-busy", ".asset-sync.is-done", ".asset-sync.is-error"):
        assert needle in css, needle


def test_avatar_routes_and_injection_point_registered():
    """后端接线：四条路由、注入点、与抓包任务不互斥、web_main 按环境变量打开。"""
    source = open(os.path.join(ROOT, "aoqi_sim", "webserver.py"), encoding="utf-8").read()
    for path in ('"/api/avatar/status"', '"/api/avatar/sync"', '"/api/avatar/sync/log"',
                 '"/api/avatar/sync/start"'):
        assert path in source, path
    for helper in ("_avatar_status", "_avatar_job_status", "_avatar_job_log", "_avatar_job_start",
                   "_avatar_job_dir", "AVATAR_JOB_RUNNER", "avatar_auto"):
        assert helper in source, helper
    # 头像同步**不**和抓包任务互斥（不需要 pktmon）：不列入 _running_capture_job
    section = source[source.index("def _running_capture_job"):source.index("_START_LOCK")]
    assert "avatar" not in section.lower()
    jobs = open(os.path.join(ROOT, "aoqi_sim", "avatar_jobs.py"), encoding="utf-8").read()
    for needle in ("tools", "sync_new_avatars.py", "need_admin", "--json", "avatar_sync.cooldown",
                   "valid_job_id"):
        assert needle in jobs, needle
    main = open(os.path.join(ROOT, "web_main.py"), encoding="utf-8").read()
    assert "auto_enabled" in main and "avatar_auto=auto" in main


def test_web_main_auto_follows_env():
    """`web_main.py` 按 AOQI_AVATAR_AUTO_SYNC 计算；make_server 默认关。"""
    import inspect

    from aoqi_sim import webserver

    signature = inspect.signature(webserver.make_server)
    assert signature.parameters["avatar_auto"].default is False


def _node():
    return shutil.which("node")


def _selftest(relative, expect):
    proc = subprocess.run([_node(), os.path.join(*relative.split("/"))],
                          cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "自检失败：%s\n%s" % (relative, out)
    assert expect in out, out


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/avatar-sync.selftest.mjs）")
def test_avatar_sync_selftest():
    """前端纯函数与自动触发条件（78 项断言）。"""
    _selftest("web/js/avatar-sync.selftest.mjs", "通过 78/78")


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/sim/redraw.selftest.mjs）")
def test_redraw_selftest():
    """布阵格/精灵库补图后无刷新换图、布局不跳、筛选与页码不丢（28 项断言）。"""
    _selftest("web/js/sim/redraw.selftest.mjs", "通过 28/28")
