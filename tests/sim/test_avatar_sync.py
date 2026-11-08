# -*- coding: utf-8 -*-
"""头像增量同步引擎的离线测试（`aoqi_sim/avatar_sync.py` + `tools/sync_new_avatars.py`）。

覆盖规格 §7.1 的行为清单：缺口（A/B/C/D 四类）、复用、冷却、单飞锁、原子失败、报告字段，
以及「失败不毁旧 manifest」「官方确实没有不算整体失败」「离线不下载」。

全部用临时目录 + 假 sources / 假 fetch / 假 runner / 假时钟：
**不联网、不调 FFDec、不读 `cache/`、不碰真实 `web/assets/official/manifest.json`。**
"""
import hashlib
import json
import os
import struct
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "tools")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import fetch_flash_avatars as fa                                  # noqa: E402
import fetch_official_ui as ui                                    # noqa: E402
import swf_shape_svg as svg                                       # noqa: E402
import sync_new_avatars as sync                                   # noqa: E402  （tools/ 已在 sys.path）
from aoqi_sim import avatar_sync                                   # noqa: E402

NOW = 1762608900.0                       # 固定时钟：2026-11-08 20:15:00 +0800 附近，测试不依赖真实时间


# ------------------------------------------------------------------ 构造工具


def make_png(width=130, height=175, box=(34, 35, 94, 96), color=(200, 120, 60, 255)):
    """合成一张 PNG：画布四周透明、中间一块不透明矩形（模拟 FFDec 导出的头像帧）。"""
    rgba = bytearray(width * height * 4)
    x0, y0, x1, y1 = box
    for y in range(height):
        for x in range(width):
            base = (y * width + x) * 4
            if x0 <= x < x1 and y0 <= y < y1:
                rgba[base:base + 4] = bytes(color)
    return svg.encode_png(width, height, bytes(rgba))


def _swf_bytes(sprite_id=11, frames=1):
    """最小可用 SWF（FWS + 一个 DefineSprite），让帧数解析走真实代码路径。"""
    body = bytes([0x00])
    body += b"\x00\x0c"
    body += b"\x00\x01"
    payload = struct.pack("<HH", sprite_id, frames) + b"\x00\x00"
    body += struct.pack("<H", (39 << 6) | len(payload)) + payload
    body += b"\x00\x00"
    return b"FWS" + bytes([9]) + struct.pack("<I", 8 + len(body)) + body


def pet(race_id, name, group=0):
    return {"orgName": name, "groupRaceId": group}


def sources_with(pets, versions, tiny_ids=None, tiny_since=2665, notes=None):
    """假 sources（结构与 `fetch_peticon.load_sources` 一致，不给皮肤表）。"""
    return {
        "manifest": dict(versions or {}),
        "manifest_name": "versiondata~20261105868999480.swf",
        "dictionary": {str(race_id): info for race_id, info in pets.items()},
        "form_groups": [],
        "faceid_whitelist": [],
        "tiny_race_ids": set(tiny_ids or ()),
        "tiny_since": tiny_since,
        "notes": list(notes or []),
    }


class FakeFetch(object):
    """假取文件：按 URL 给字节；不在表里的按 HTTP 404 抛 `ui.AssetError`（与真实下载器同口径）。"""

    def __init__(self, mapping=None):
        self.mapping = dict(mapping or {})
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        if url not in self.mapping:
            raise ui.AssetError("FetchError: %s 下载失败：HTTP 404" % url)
        return self.mapping[url]


class FakeRunner(object):
    """假渲染器：返回固定 PNG 字节并记录调用次数（`sprite_pngs` 的次数 = 真正渲染的份数）。"""

    def __init__(self, png_bytes=None, raise_error=None):
        self.png = png_bytes if png_bytes is not None else make_png()
        self.raise_error = raise_error
        self.calls = 0
        self.symbol_calls = []
        self.sprite_calls = []
        self.zooms = []

    def available(self):
        return True

    def symbols(self, swf_path):
        self.calls += 1
        self.symbol_calls.append(swf_path)
        return {"A": {"class": "mmo.pet.peticon1_A", "char_id": 11}}

    def sprite_pngs(self, swf_path, char_ids, zoom=1):
        self.calls += 1
        self.sprite_calls.append((swf_path, tuple(char_ids)))
        self.zooms.append(zoom)
        if self.raise_error:
            raise self.raise_error
        return {char_id: self.png for char_id in char_ids}

    @property
    def timeout(self):
        return 180


def write_manifest(out_dir, *, files=None, index=None, missing=None, superseded=None,
                   manifest_name="versiondata~20261022525617420.swf", posters=None):
    """写一份最小 manifest.json（结构与真实文件同构，只保留本功能用到的段）。"""
    os.makedirs(out_dir, exist_ok=True)
    peticon = {
        "schema": fa.SCHEMA,
        "generated_at": "2026-10-29T15:31:16+0800",
        "generator": "tools/fetch_flash_avatars.py",
        "status": "partial",
        "source": {"manifest_name": manifest_name},
        "render": {"scale": 4},
        "files": dict(files or {}),
        "index": dict(index or {}),
        "superseded": dict(superseded or {}),
        "orphan_icons": [],
        "missing": list(missing or []),
    }
    if posters is not None:
        peticon["posters"] = posters
    manifest = {"schema": 1, "generated_at": "2026-10-29T15:31:16+0800",
                "generator": "tools/fetch_flash_avatars.py",
                "peticon": peticon, "files": {}, "maps": {}}
    path = os.path.join(out_dir, "manifest.json")
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=1)
    return path


def add_exported(out_dir, race_id, version, png_bytes, resource=None, icon=None):
    """在 `out_dir` 造一份「上次已导出」的 PNG 与对应记录（让 `_reusable` 认它）。"""
    icon = icon if icon is not None else race_id
    folder = os.path.join(out_dir, "peticon")
    os.makedirs(folder, exist_ok=True)
    rel = "peticon/%d.png" % icon
    path = os.path.join(out_dir, *rel.split("/"))
    with open(path, "wb") as stream:
        stream.write(png_bytes)
    record = {
        "kind": "icon",
        "rel": rel,
        "race_id": race_id,
        "race_ids": [race_id],
        "sha256": hashlib.sha256(png_bytes).hexdigest(),
        "source_version": version,
        "source_path": resource or ("peticon/split/tinypeticon%d" % icon),
        "render_scale": 4,
        "suffix": "A",
    }
    return record, rel


def build_case(tmp_path, *, pets, versions, exported=(), missing=(), manifest_name=None,
               name="official"):
    """造一个完整的假环境：产物目录 + 假 manifest + 假 FFDec 目录 + 假 sources。"""
    out_dir = str(tmp_path / name)
    cache_dir = str(tmp_path / "cache")
    ffdec_dir = str(tmp_path / "ffdec")
    os.makedirs(ffdec_dir, exist_ok=True)
    open(os.path.join(ffdec_dir, "ffdec.jar"), "wb").close()
    png = make_png()
    files, index = {}, {}
    for race_id in exported:
        resource = "peticon/split/tinypeticon%d" % race_id
        record, rel = add_exported(out_dir, race_id, versions[resource], png)
        files[str(race_id)] = record
        index[str(race_id)] = rel
    write_manifest(out_dir, files=files, index=index, missing=missing,
                   manifest_name=manifest_name or "versiondata~20261022525617420.swf")
    return {
        "out": out_dir, "cache": cache_dir, "ffdec": ffdec_dir,
        "jobs": str(tmp_path / "jobs"), "sources": sources_with(pets, versions),
        "png": png,
    }


def read_json(path):
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def read_bytes(path):
    with open(path, "rb") as stream:
        return stream.read()


def sha_of(path):
    with open(path, "rb") as stream:
        return hashlib.sha256(stream.read()).hexdigest()


def run(case, argv, *, fetch=None, runner=None, now=None, sources=None, pid_alive=None):
    """跑一次命令行；默认把假 sources 注入（不解析真实缓存）。"""
    base = ["--out", case["out"], "--cache", case["cache"], "--ffdec", case["ffdec"],
            "--job-dir", case["jobs"], "--job-id", "20261108-201500", "--quiet"]
    return sync.main(base + list(argv), fetch=fetch, runner=runner, now=now or (lambda: NOW),
                     log=lambda *a: None, sources=sources if sources is not None else case["sources"],
                     pid_alive=pid_alive)


def latest(case):
    return read_json(os.path.join(case["jobs"], "latest.json"))


def state_of(case, job_id="20261108-201500"):
    return read_json(os.path.join(case["jobs"], job_id + ".json"))


# ------------------------------------------------------------------ 纯函数：清单摘要与缺口


def test_manifest_summary_counts(tmp_path):
    out = str(tmp_path / "official")
    write_manifest(out, files={"1": {"rel": "peticon/1.png"}}, index={"1": "peticon/1.png"},
                   missing=[{"race_id": 5, "name": "x", "reason": "下载失败"}],
                   superseded={"2": {"old_rel": "peticon/2.png"}})
    manifest, why = avatar_sync.load_manifest(out)
    assert why is None
    summary = avatar_sync.manifest_summary(manifest)
    assert summary["index"] == 1 and summary["files"] == 1
    assert summary["missing"] == 1 and summary["superseded"] == 1
    assert summary["render_scale"] == 4
    assert avatar_sync.manifest_summary(None) is None
    # 读不到清单：给中文原因，不伪造空清单
    data, why = avatar_sync.load_manifest(str(tmp_path / "nope"))
    assert data is None and "读不到" in why


def test_new_race_ids_skips_indexed_and_absent():
    manifest = {"peticon": {"index": {"7001": "peticon/7001.png"},
                            "missing": [{"race_id": 5555}]}}
    plan = [{"races": [{"race_id": 7001}, {"race_id": 5555}, {"race_id": 9002}]}]
    assert avatar_sync.new_race_ids(plan, manifest) == [9002]
    assert avatar_sync.missing_race_ids(manifest) == [5555]
    assert avatar_sync.absent_report(manifest) == [
        {"race_id": 5555, "name": None, "reason": None}]


def test_verify_avatars_reports_missing_and_sha_mismatch(tmp_path):
    out = str(tmp_path / "official")
    png = make_png()
    files, index = {}, {}
    record, rel = add_exported(out, 7001, "v1", png)
    files["7001"], index["7001"] = record, rel
    # 7002：文件缺失；7003：文件在但 sha256 与记录不符
    files["7002"] = {"kind": "icon", "rel": "peticon/7002.png", "sha256": "x", "race_ids": [7002]}
    index["7002"] = "peticon/7002.png"
    record3, rel3 = add_exported(out, 7003, "v1", png)
    record3["sha256"] = "0" * 64
    files["7003"], index["7003"] = record3, rel3
    # 7004：index 指向 files 里没有的记录
    index["7004"] = "peticon/9999.png"
    verify = avatar_sync.verify_avatars({"peticon": {"files": files, "index": index}}, out)
    assert verify["checked"] == 3
    assert [item["rel"] for item in verify["missing_files"]] == ["peticon/7002.png"]
    assert [item["rel"] for item in verify["sha_mismatch"]] == ["peticon/7003.png"]
    assert [item["rel"] for item in verify["untracked"]] == ["peticon/9999.png"]
    # 文件都读不了时进 missing_files（不抛异常、不算 sha 不符）
    def unreadable(path):
        raise OSError("模拟读失败")

    broken = avatar_sync.verify_avatars(
        {"peticon": {"files": files, "index": index}}, out,
        exists=lambda path: True, read_bytes=unreadable)
    assert broken["checked"] == 3 and len(broken["missing_files"]) == 3


def test_face_id_changes_flags_rewritten_rel():
    manifest = {"peticon": {"index": {"6528": "peticon/6528.png"}}}
    plan = [{"icon_id": 7405, "races": [{"race_id": 6528}]},
            {"icon_id": 7532, "races": [{"race_id": 7532}]}]
    changes = avatar_sync.face_id_changes(manifest, plan)
    assert changes == [{"race_id": 6528, "reason": "face_id_changed",
                        "was": "peticon/6528.png", "now": "peticon/7405.png"}]


def test_group_by_resource_merges_races():
    plan = [{"icon_id": 7682, "resource": "peticon/split/tinypeticon7682",
             "races": [{"race_id": 7681}, {"race_id": 7682}]},
            {"icon_id": 7666, "resource": "peticon/split/tinypeticon7666",
             "races": [{"race_id": 7666}]}]
    groups = avatar_sync.group_by_resource(plan)
    assert [group["icon_id"] for group in groups] == [7682, 7666]
    assert groups[0]["races"] == [7681, 7682]


# ------------------------------------------------------------------ 纯函数：冷却与单飞锁


def test_cooldown_matrix():
    now = NOW
    fresh = [{"job_id": "a", "started": now - 300, "exit_code": 0}]
    assert avatar_sync.cooldown("/nowhere", hours=6, now=now, states=[])["active"] is False
    cool = avatar_sync.cooldown("/nowhere", hours=6, now=now, states=fresh)
    assert cool["active"] is True and cool["last_job"] == "a"
    assert abs(cool["until"] - (now - 300 + 6 * 3600)) < 1e-6
    old = [{"job_id": "a", "started": now - 6.1 * 3600}]
    assert avatar_sync.cooldown("/nowhere", hours=6, now=now, states=old)["active"] is False
    # hours=0 关闭冷却；失败任务也参与冷却
    assert avatar_sync.cooldown("/nowhere", hours=0, now=now, states=fresh)["active"] is False
    failed = [{"job_id": "b", "started": now - 60, "exit_code": 3}]
    assert avatar_sync.cooldown("/nowhere", hours=6, now=now, states=failed)["active"] is True
    # 「冷却跳过」自己写的状态不计入（否则每开一页就顺延）
    skipped = [{"job_id": "c", "started": now - 60, "skipped": True}]
    assert avatar_sync.cooldown("/nowhere", hours=6, now=now, states=skipped)["active"] is False
    # 本次任务自己的状态要排除
    mine = [{"job_id": "mine", "started": now}]
    assert avatar_sync.cooldown("/nowhere", hours=6, now=now, states=mine,
                                exclude_ids=("mine",))["active"] is False


def test_cooldown_env_override_and_bad_value():
    hours, warning = avatar_sync.cooldown_hours({})
    assert hours == 6.0 and warning is None
    assert avatar_sync.cooldown_hours({avatar_sync.COOLDOWN_ENV: "0"}) == (0.0, None)
    hours, warning = avatar_sync.cooldown_hours({avatar_sync.COOLDOWN_ENV: "abc"})
    assert hours == 6.0 and "不是数字" in warning
    hours, warning = avatar_sync.cooldown_hours({avatar_sync.COOLDOWN_ENV: "-2"})
    assert hours == 6.0 and "负数" in warning


def test_cooldown_reads_states_from_disk(tmp_path):
    job_dir = str(tmp_path / "jobs")
    avatar_sync.atomic_write_json(os.path.join(job_dir, "20261108-100000.json"),
                                  {"job_id": "20261108-100000", "started": NOW - 120,
                                   "exit_code": 0})
    # 报告文件与 latest.json 不是状态文件，不能被当成「上次任务」
    avatar_sync.atomic_write_json(os.path.join(job_dir, "20261108-100001.report.json"),
                                  {"job_id": "x", "started": NOW})
    avatar_sync.atomic_write_json(os.path.join(job_dir, "latest.json"), {"job_id": "y"})
    cool = avatar_sync.cooldown(job_dir, hours=6, now=NOW)
    assert cool["active"] is True and cool["last_job"] == "20261108-100000"


def test_acquire_lock_blocks_live_pid_and_takes_over_dead(tmp_path):
    job_dir = str(tmp_path / "jobs")
    first = avatar_sync.acquire_lock(job_dir, "job-a", pid=111, now=NOW,
                                     pid_alive=lambda pid: True)
    assert first["held"] is True and first["took_over"] is False and first["error"] is False
    held = avatar_sync.acquire_lock(job_dir, "job-b", pid=222, now=NOW,
                                    pid_alive=lambda pid: int(pid) == 111)
    assert held["held"] is False and "已有同步在跑" in held["reason"]
    assert held["error"] is False
    stale = avatar_sync.acquire_lock(job_dir, "job-b", pid=222, now=NOW,
                                     pid_alive=lambda pid: False)
    assert stale["held"] is True and stale["took_over"] is True
    assert "接管" in stale["reason"]
    assert read_json(avatar_sync.lock_path(job_dir))["pid"] == 222
    # 建锁本身失败（磁盘/权限）不是「有人在跑」，要能和 4 区分开
    def broken(path, flags):
        raise PermissionError(13, "拒绝访问")

    failed = avatar_sync.acquire_lock(str(tmp_path / "other"), "job-c", pid=333,
                                      opener=broken)
    assert failed["held"] is False and failed["error"] is True
    assert "建锁失败" in failed["reason"]


def test_release_lock_only_own_pid(tmp_path):
    job_dir = str(tmp_path / "jobs")
    avatar_sync.acquire_lock(job_dir, "job-a", pid=111, now=NOW, pid_alive=lambda pid: True)
    assert avatar_sync.release_lock(job_dir, pid=222) is False      # 别人的锁不动
    assert os.path.exists(avatar_sync.lock_path(job_dir))
    assert avatar_sync.release_lock(job_dir, pid=111) is True
    assert not os.path.exists(avatar_sync.lock_path(job_dir))
    assert avatar_sync.release_lock(job_dir, pid=111) is False      # 再释放一次不报错


def test_renderer_state(tmp_path):
    folder = str(tmp_path / "ffdec")
    state = avatar_sync.renderer_state(folder)
    assert state["jar"] is False and "ffdec.jar" in state["reason"]
    os.makedirs(folder)
    open(os.path.join(folder, "ffdec.jar"), "wb").close()
    assert avatar_sync.renderer_state(folder)["jar"] is True
    assert avatar_sync.renderer_state(folder)["reason"] is None


def test_cache_state_picks_newest_versiondata(tmp_path):
    cache = str(tmp_path / "cache")
    missing = avatar_sync.cache_state(cache)
    assert missing["present"] is False and "不存在" in missing["reason"]
    os.makedirs(cache)
    for name in ("versiondata~20260930468207480.swf", "versiondata~20261105868999480.swf",
                 "start~1.xml"):
        open(os.path.join(cache, name), "wb").close()
    state = avatar_sync.cache_state(cache)
    assert state["present"] is True
    assert state["versiondata"] == "versiondata~20261105868999480.swf"
    assert state["version"] == "20261105868999480"
    assert state["reason"] is None
    # 只看文件在不在：注入 listdir 也能测「目录在但没有清单」
    empty = str(tmp_path / "empty")
    os.makedirs(empty)
    assert avatar_sync.cache_state(empty)["present"] is False
    assert "versiondata" in avatar_sync.cache_state(empty)["reason"]


# ------------------------------------------------------------------ 纯函数：原子写、报告、校验


def test_atomic_write_keeps_old_file_when_replace_fails(tmp_path):
    path = str(tmp_path / "data.json")
    avatar_sync.atomic_write_json(path, {"v": 1})
    before = read_bytes(path)

    def boom(src, dst):
        raise OSError("模拟 replace 失败")

    with pytest.raises(OSError):
        avatar_sync.atomic_write_json(path, {"v": 2}, replace=boom)
    assert read_bytes(path) == before                                  # 旧文件原样
    assert not [name for name in os.listdir(str(tmp_path)) if ".tmp-" in name]


def test_report_roundtrip_sets_latest(tmp_path):
    job_dir = str(tmp_path / "jobs")
    report = avatar_sync.new_report("20261108-201500", NOW)
    report["verdict"]["checked"] = True
    names = avatar_sync.write_report(job_dir, report)
    assert names == {"report": "20261108-201500.report.json", "latest": "latest.json"}
    assert avatar_sync.read_report(job_dir)["job_id"] == "20261108-201500"
    assert avatar_sync.read_report(job_dir, "20261108-201500")["verdict"]["checked"] is True
    assert avatar_sync.read_report(job_dir, "nope") is None
    assert avatar_sync.read_report(str(tmp_path / "empty")) is None


def test_report_has_spec_fields(tmp_path):
    """报告字段名必须与规格 §3.6 一致（网页按这些名字消费，不自创）。"""
    report = avatar_sync.new_report("20261108-201500", NOW)
    assert sorted(report) == ["absent", "checks", "duration_s", "exit_code", "finished",
                              "job_id", "log", "manifest", "resources", "schema", "script",
                              "started", "targets", "verdict", "warnings"]
    assert sorted(report["verdict"]) == ["changed", "checked", "failed", "new_candidates",
                                         "official_absent", "rendered", "reused",
                                         "superseded_added"]
    assert sorted(report["manifest"]) == ["after", "backup", "before", "restored", "written"]
    assert sorted(report["resources"]) == ["changed", "error", "manifest_name",
                                           "manifest_name_before", "notes", "refresh",
                                           "skin_table"]


def test_validate_section_accepts_growth_and_superseded_rewrite():
    before = {"peticon": {"index": {"1": "peticon/1.png", "2": "peticon/2.png"},
                          "files": {"1": {"rel": "peticon/1.png"},
                                    "2": {"rel": "peticon/2.png"}}},
              "posters": {"a": {}}}
    after = {"peticon": {"index": {"1": "peticon/1.png", "2": "peticon/7405.png",
                                   "3": "peticon/3.png"},
                         "files": {"1": {"rel": "peticon/1.png"},
                                   "2": {"rel": "peticon/7405.png"},
                                   "3": {"rel": "peticon/3.png"}}},
             "posters": {"a": {}}}
    assert avatar_sync.validate_section(before, after) == []
    # superseded 明确记录了改指 → 键没了也不算丢
    rewritten = {"peticon": {"index": {"1": "peticon/1.png", "2": "peticon/7405.png"},
                             "files": {"1": {"rel": "peticon/1.png"},
                                       "2": {"rel": "peticon/7405.png"}},
                             "superseded": {"2": {"old_rel": "peticon/2.png"}}},
                 "posters": {"a": {}}}
    rewritten["peticon"]["index"].pop("2")
    assert avatar_sync.validate_section(before, rewritten) == []


def test_validate_section_detects_losses():
    before = {"peticon": {"index": {"1": "peticon/1.png"}, "files": {"1": {"rel": "peticon/1.png"}}},
              "posters": {"a": {}}}
    shrunk = {"peticon": {"index": {}, "files": {}}}
    problems = avatar_sync.validate_section(before, shrunk)
    assert any("index 少了 1 条" in text for text in problems)
    assert any("缩水" in text for text in problems)
    assert any("posters" in text for text in problems)
    dangling = {"peticon": {"index": {"1": "peticon/1.png", "9": "peticon/9.png"},
                            "files": {"1": {"rel": "peticon/1.png"}}},
                "posters": {"a": {}}}
    assert any("指向 files 里没有" in text
               for text in avatar_sync.validate_section(before, dangling))
    assert avatar_sync.validate_section(before, []) == ["新清单读不出来（不是对象）"]
    assert avatar_sync.validate_section(before, {}) == [
        "新清单没有 peticon 段（头像索引会整段丢失）"]


def test_backup_and_restore_manifest(tmp_path):
    out = str(tmp_path / "official")
    path = write_manifest(out, files={}, index={})
    original = read_bytes(path)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump({"peticon": {"index": {}}}, stream)
    backup = avatar_sync.backup_manifest(out)
    assert backup == avatar_sync.backup_path(out)
    assert read_bytes(backup) == read_bytes(path)
    avatar_sync.restore_manifest(out, backup)
    assert read_bytes(path) == read_bytes(backup)
    assert avatar_sync.backup_manifest(str(tmp_path / "nope")) is None
    with pytest.raises(FileNotFoundError):
        avatar_sync.restore_manifest(out, str(tmp_path / "missing.bak"))
    assert original                                                  # 只是确认原始字节存在


# ------------------------------------------------------------------ 缺口算账（用真 build_plan + 真 _reusable）


def test_compute_gap_reports_new_and_absent(tmp_path):
    versions = {"peticon/split/tinypeticon7001": "v7001",
                "peticon/split/tinypeticon9002": "v9002"}
    case = build_case(tmp_path, pets={7001: pet(7001, "[灵初]老精灵"),
                                      9002: pet(9002, "[灵初]新精灵")},
                      versions=versions, exported=[7001],
                      missing=[{"race_id": 5555, "name": "官方没有", "reason": "下载失败：HTTP 404"}])
    manifest, _ = avatar_sync.load_manifest(case["out"])
    gap = sync.compute_gap(case["sources"], manifest, case["out"])
    assert [race["race_id"] for entry in gap["plan"] for race in entry["races"]] == [7001, 9002]
    assert len(gap["reuse"]) == 1 and len(gap["todo"]) == 1
    assert gap["new"] == [9002]
    assert gap["absent"] == [{"race_id": 5555, "name": "官方没有",
                              "reason": "下载失败：HTTP 404"}]
    assert gap["checks"] == []
    assert [group["races"] for group in gap["groups"]] == [[9002]]


def test_compute_gap_shares_one_resource_for_many_races(tmp_path):
    case = build_case(tmp_path, pets={6974: pet(6974, "[灵初]神预天命·女帝"),
                                      166974: pet(166974, "[灵初]神预天命·女帝")},
                      versions={}, exported=[])
    manifest, _ = avatar_sync.load_manifest(case["out"])
    gap = sync.compute_gap(case["sources"], manifest, case["out"])
    assert len(gap["plan"]) == 1                     # 一份资源
    assert len(gap["todo"]) == 1
    assert sorted(group["races"][0] for group in gap["groups"]) == [6974]
    assert gap["new"] == [6974, 166974]              # 两只精灵


def test_compute_gap_flags_png_missing_and_sha_mismatch(tmp_path):
    versions = {"peticon/split/tinypeticon7001": "v7001",
                "peticon/split/tinypeticon7002": "v7002",
                "peticon/split/tinypeticon7003": "v7003"}
    pets = {7001: pet(7001, "[灵初]甲"), 7002: pet(7002, "[灵初]乙"),
            7003: pet(7003, "[灵初]丙")}
    case = build_case(tmp_path, pets=pets, versions=versions, exported=[7001, 7002, 7003])
    # 7002 的 PNG 删掉（B 类）；7003 改写内容（C 类）
    os.unlink(os.path.join(case["out"], "peticon", "7002.png"))
    with open(os.path.join(case["out"], "peticon", "7003.png"), "wb") as stream:
        stream.write(make_png(color=(10, 20, 30, 255)))
    manifest, _ = avatar_sync.load_manifest(case["out"])
    gap = sync.compute_gap(case["sources"], manifest, case["out"])
    reasons = sorted(item["reason"] for item in gap["checks"])
    assert reasons == ["png_missing", "sha256_mismatch"]
    # 这两类都会进 todo（`_reusable` 判不出来），也就是会被重新渲染修好
    assert sorted(entry["icon_id"] for entry in gap["todo"]) == [7002, 7003]
    assert gap["new"] == []


# ------------------------------------------------------------------ 命令行：只读检查


def test_check_only_writes_nothing_but_report(tmp_path):
    versions = {"peticon/split/tinypeticon7001": "v7001",
                "peticon/split/tinypeticon9002": "v9002"}
    case = build_case(tmp_path, pets={7001: pet(7001, "[灵初]老精灵"),
                                      9002: pet(9002, "[灵初]新精灵")},
                      versions=versions, exported=[7001])
    manifest_path = os.path.join(case["out"], "manifest.json")
    before_hash, before_mtime = sha_of(manifest_path), os.stat(manifest_path).st_mtime_ns
    code = run(case, ["--check-only"], fetch=lambda url: pytest.fail("只读检查不该下载"))
    assert code == avatar_sync.EXIT_OK
    report = latest(case)
    assert report["verdict"]["checked"] is True
    assert report["verdict"]["changed"] is False
    assert report["verdict"]["new_candidates"] == 1
    assert report["verdict"]["reused"] == 1
    assert report["verdict"]["rendered"] == 0
    assert [item["status"] for item in report["targets"]] == ["planned"]
    assert not os.path.exists(os.path.join(case["out"], "peticon", "9002.png"))
    assert sha_of(manifest_path) == before_hash
    assert os.stat(manifest_path).st_mtime_ns == before_mtime
    assert not os.path.exists(avatar_sync.lock_path(case["jobs"]))    # 锁用完就放
    assert state_of(case)["exit_code"] == 0
    assert state_of(case)["progress"]["stage"] == "done"


def test_check_only_json_prints_spec_report(tmp_path, capsys):
    versions = {"peticon/split/tinypeticon7001": "v7001"}
    case = build_case(tmp_path, pets={7001: pet(7001, "[灵初]老精灵")},
                      versions=versions, exported=[7001])
    code = sync.main(["--out", case["out"], "--cache", case["cache"], "--ffdec", case["ffdec"],
                      "--job-dir", case["jobs"], "--job-id", "20261108-201500",
                      "--check-only", "--json"], now=lambda: NOW, sources=case["sources"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema"] == avatar_sync.SCHEMA
    assert payload["verdict"]["checked"] is True
    assert payload["manifest"]["before"]["index"] == 1


def test_dry_run_prints_plan_and_writes_nothing(tmp_path):
    versions = {"peticon/split/tinypeticon9002": "v9002"}
    case = build_case(tmp_path, pets={9002: pet(9002, "[灵初]新精灵")}, versions=versions)
    manifest_path = os.path.join(case["out"], "manifest.json")
    before = read_bytes(manifest_path)
    code = run(case, ["--dry-run"], fetch=lambda url: pytest.fail("dry-run 不该下载"))
    assert code == 0
    report = latest(case)
    assert report["verdict"]["checked"] is True and report["verdict"]["rendered"] == 0
    assert read_bytes(manifest_path) == before
    assert not os.path.exists(os.path.join(case["out"], "peticon", "9002.png"))


# ------------------------------------------------------------------ 命令行：增量同步


def test_sync_renders_only_gap_and_reuses_existing(tmp_path):
    versions = {"peticon/split/tinypeticon7001": "v7001",
                "peticon/split/tinypeticon9002": "v9002"}
    case = build_case(tmp_path, pets={7001: pet(7001, "[灵初]老精灵"),
                                      9002: pet(9002, "[灵初]新精灵")},
                      versions=versions, exported=[7001])
    old_png = os.path.join(case["out"], "peticon", "7001.png")
    old_bytes = read_bytes(old_png)
    new_url = "https://aoqi.100bt.com/play/peticon/split/tinypeticon9002~v9002.swf"
    fetch = FakeFetch({new_url: _swf_bytes()})
    runner = FakeRunner()
    manifest_path = os.path.join(case["out"], "manifest.json")
    old_manifest = read_bytes(manifest_path)
    code = run(case, [], fetch=fetch, runner=runner)
    assert code == avatar_sync.EXIT_OK
    report = latest(case)
    assert report["verdict"]["checked"] is True
    assert report["verdict"]["changed"] is True
    assert report["verdict"]["new_candidates"] == 1
    assert report["verdict"]["rendered"] == 1
    assert report["verdict"]["reused"] == 1
    assert report["verdict"]["failed"] == 0
    assert report["manifest"]["written"] is True
    assert report["manifest"]["before"]["index"] == 1
    assert report["manifest"]["after"]["index"] == 2
    assert report["manifest"]["after"]["files"] == 2
    assert report["manifest"]["backup"].endswith("manifest.json.bak-avatar")
    assert [item["status"] for item in report["targets"]] == ["exported"]
    assert report["targets"][0]["rel"] == "peticon/9002.png"
    # 旧 PNG 一个字节都没动；新 PNG 写出来了；只渲染了新的一份资源
    assert read_bytes(old_png) == old_bytes
    assert os.path.exists(os.path.join(case["out"], "peticon", "9002.png"))
    assert len(runner.sprite_calls) == 1
    assert fetch.calls == [new_url]
    manifest = read_json(manifest_path)
    assert sorted(manifest["peticon"]["index"]) == ["7001", "9002"]
    assert manifest["peticon"]["files"]["9002"]["sha256"] == hashlib.sha256(
        read_bytes(os.path.join(case["out"], "peticon", "9002.png"))).hexdigest()
    # 备份是 merge 之前的旧清单，状态文件收尾为「已结束」
    assert read_bytes(os.path.join(case["out"], "manifest.json.bak-avatar")) == old_manifest
    assert state_of(case)["exit_code"] == 0
    assert state_of(case)["finished"] is not None


def test_no_gap_exits_zero_and_keeps_manifest(tmp_path):
    versions = {"peticon/split/tinypeticon7001": "v7001"}
    case = build_case(tmp_path, pets={7001: pet(7001, "[灵初]老精灵")},
                      versions=versions, exported=[7001])
    manifest_path = os.path.join(case["out"], "manifest.json")
    before_hash, before_mtime = sha_of(manifest_path), os.stat(manifest_path).st_mtime_ns
    runner = FakeRunner()
    code = run(case, [], fetch=lambda url: pytest.fail("没有缺口不该下载"), runner=runner)
    assert code == avatar_sync.EXIT_OK
    report = latest(case)
    assert report["verdict"]["checked"] is True
    assert report["verdict"]["changed"] is False
    assert report["verdict"]["rendered"] == 0
    assert report["verdict"]["reused"] == 1
    assert report["manifest"]["written"] is False
    assert runner.calls == 0
    assert sha_of(manifest_path) == before_hash
    assert os.stat(manifest_path).st_mtime_ns == before_mtime


def test_render_failure_keeps_old_manifest(tmp_path):
    versions = {"peticon/split/tinypeticon7001": "v7001",
                "peticon/split/tinypeticon9002": "v9002"}
    case = build_case(tmp_path, pets={7001: pet(7001, "[灵初]老精灵"),
                                      9002: pet(9002, "[灵初]新精灵")},
                      versions=versions, exported=[7001])
    manifest_path = os.path.join(case["out"], "manifest.json")
    before = read_bytes(manifest_path)
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon9002~v9002.swf":
                       _swf_bytes()})
    runner = FakeRunner(raise_error=fa.AvatarError("FFDec 退出码 1：模拟渲染失败"))
    code = run(case, [], fetch=fetch, runner=runner)
    assert code == avatar_sync.EXIT_RENDER_FAILED
    assert read_bytes(manifest_path) == before                      # 旧清单一个字节没动
    report = latest(case)
    assert report["manifest"]["written"] is False
    assert report["verdict"]["checked"] is True
    text = " ".join(report["warnings"])
    assert "失败" in text
    state = state_of(case)
    assert state["exit_code"] == avatar_sync.EXIT_RENDER_FAILED
    assert "FFDec" in (state["error"] or "")


def test_rollback_when_new_index_shrinks(tmp_path, monkeypatch):
    versions = {"peticon/split/tinypeticon7001": "v7001",
                "peticon/split/tinypeticon9002": "v9002"}
    case = build_case(tmp_path, pets={7001: pet(7001, "[灵初]老精灵"),
                                      9002: pet(9002, "[灵初]新精灵")},
                      versions=versions, exported=[7001])
    manifest_path = os.path.join(case["out"], "manifest.json")
    before = read_bytes(manifest_path)

    def fake_export(*args, **kwargs):
        return {"schema": fa.SCHEMA, "status": "exported",
                "files": {"9002": {"kind": "icon", "rel": "peticon/9002.png",
                                   "race_id": 9002, "race_ids": [9002], "sha256": "x"}},
                "index": {}, "missing": [], "warnings": [], "superseded": {},
                "stats": {}, "totals": {"failed_this_run": 0}}

    monkeypatch.setattr(sync.fa, "export_avatars", fake_export)
    code = run(case, [], fetch=lambda url: _swf_bytes(), runner=FakeRunner())
    assert code == avatar_sync.EXIT_VALIDATION
    report = latest(case)
    assert report["manifest"]["restored"] is True
    assert report["manifest"]["written"] is False
    assert read_bytes(manifest_path) == before                       # 已回滚到 backup
    assert os.path.exists(os.path.join(case["out"], "manifest.json.bak-avatar"))
    assert any("缩水" in text or "少了" in text for text in report["warnings"])
    assert any("缩水" in text or "少了" in text for text in [state_of(case)["error"] or ""])


def test_missing_ffdec_exits_two_with_chinese_reason(tmp_path):
    versions = {"peticon/split/tinypeticon9002": "v9002"}
    case = build_case(tmp_path, pets={9002: pet(9002, "[灵初]新精灵")}, versions=versions)
    os.unlink(os.path.join(case["ffdec"], "ffdec.jar"))
    manifest_path = os.path.join(case["out"], "manifest.json")
    before = read_bytes(manifest_path)
    code = run(case, [], fetch=lambda url: pytest.fail("没有渲染器不该下载"))
    assert code == avatar_sync.EXIT_PRECONDITION
    assert read_bytes(manifest_path) == before
    report = latest(case)
    assert report["verdict"]["checked"] is False
    assert any("ffdec.jar" in text for text in report["warnings"])
    assert "ffdec.jar" in (state_of(case)["error"] or "")


def test_official_absent_404_is_not_hard_failure(tmp_path):
    """下载 404 的只写中文原因，不拦住别的资源；门禁样本全是能过的。"""
    versions = {"peticon/split/tinypeticon7001": "v7001",
                "peticon/split/tinypeticon9002": "v9002",
                "peticon/split/tinypeticon9003": "v9003",
                "peticon/split/tinypeticon9004": "v9004"}
    pets = {7001: pet(7001, "[灵初]老精灵"), 9002: pet(9002, "[灵初]新甲"),
            9003: pet(9003, "[灵初]新乙"), 9004: pet(9004, "[灵初]新丙")}
    case = build_case(tmp_path, pets=pets, versions=versions, exported=[7001])
    fetch = FakeFetch({
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon9002~v9002.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon9003~v9003.swf": _swf_bytes(),
    })                                      # 9004 没给 → 404（门禁只取前 3 份，取不到它）
    code = run(case, [], fetch=fetch, runner=FakeRunner())
    assert code == avatar_sync.EXIT_OK
    report = latest(case)
    assert report["verdict"]["failed"] == 0
    assert report["verdict"]["rendered"] == 2
    assert report["verdict"]["changed"] is True
    absent = {item["race_id"]: item["reason"] for item in report["absent"]}
    assert 9004 in absent and "404" in absent[9004]
    manifest = read_json(os.path.join(case["out"], "manifest.json"))
    assert sorted(manifest["peticon"]["index"]) == ["7001", "9002", "9003"]
    assert [row["race_id"] for row in manifest["peticon"]["missing"]] == [9004]


# ------------------------------------------------------------------ 命令行：锁 / 冷却 / 参数


def test_lock_blocks_second_run(tmp_path):
    versions = {"peticon/split/tinypeticon9002": "v9002"}
    case = build_case(tmp_path, pets={9002: pet(9002, "[灵初]新精灵")}, versions=versions)
    os.makedirs(case["jobs"], exist_ok=True)
    avatar_sync.atomic_write_json(avatar_sync.lock_path(case["jobs"]),
                                  {"pid": 4242, "job_id": "20261108-190000", "started": NOW})
    manifest_path = os.path.join(case["out"], "manifest.json")
    before = read_bytes(manifest_path)
    code = run(case, [], fetch=lambda url: pytest.fail("抢不到锁不该动网络"),
               pid_alive=lambda pid: True)
    assert code == avatar_sync.EXIT_LOCKED
    assert read_bytes(manifest_path) == before
    report = latest(case)
    assert report["verdict"]["checked"] is False
    assert any("已有同步在跑" in text for text in report["warnings"] + [state_of(case)["error"]])


def test_stale_lock_is_taken_over(tmp_path):
    versions = {"peticon/split/tinypeticon7001": "v7001"}
    case = build_case(tmp_path, pets={7001: pet(7001, "[灵初]老精灵")},
                      versions=versions, exported=[7001])
    os.makedirs(case["jobs"], exist_ok=True)
    avatar_sync.atomic_write_json(avatar_sync.lock_path(case["jobs"]),
                                  {"pid": 4242, "job_id": "20261108-190000", "started": NOW})
    code = run(case, [], pid_alive=lambda pid: False)
    assert code == avatar_sync.EXIT_OK
    assert any("接管" in text for text in latest(case)["warnings"])
    assert not os.path.exists(avatar_sync.lock_path(case["jobs"]))


def test_cooldown_blocks_without_force(tmp_path):
    versions = {"peticon/split/tinypeticon7001": "v7001",
                "peticon/split/tinypeticon9002": "v9002"}
    case = build_case(tmp_path, pets={7001: pet(7001, "[灵初]老精灵"),
                                      9002: pet(9002, "[灵初]新精灵")},
                      versions=versions, exported=[7001])
    os.makedirs(case["jobs"], exist_ok=True)
    avatar_sync.atomic_write_json(
        os.path.join(case["jobs"], "20261108-190000.json"),
        {"job_id": "20261108-190000", "started": NOW - 3600, "finished": NOW - 3500,
         "exit_code": 0})
    manifest_path = os.path.join(case["out"], "manifest.json")
    before = read_bytes(manifest_path)
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon9002~v9002.swf":
                       _swf_bytes()})
    code = run(case, [], fetch=fetch, runner=FakeRunner())
    assert code == avatar_sync.EXIT_OK
    report = latest(case)
    assert report["verdict"]["checked"] is False                      # 没检查到就说没检查到
    assert any("冷却" in text for text in report["warnings"])
    assert fetch.calls == []
    assert read_bytes(manifest_path) == before
    assert state_of(case).get("skipped") is True                      # 跳过不参与下一次冷却
    # --force 才真跑
    code = run(case, ["--force"], fetch=fetch, runner=FakeRunner())
    assert code == avatar_sync.EXIT_OK
    assert latest(case)["verdict"]["checked"] is True
    assert os.path.exists(os.path.join(case["out"], "peticon", "9002.png"))


def test_job_id_validated_before_paths(tmp_path):
    case = build_case(tmp_path, pets={7001: pet(7001, "[灵初]老精灵")},
                      versions={"peticon/split/tinypeticon7001": "v7001"}, exported=[7001])
    jobs = str(tmp_path / "escape")
    code = sync.main(["--out", case["out"], "--cache", case["cache"], "--ffdec", case["ffdec"],
                      "--job-dir", jobs, "--job-id", "..\\逃逸", "--check-only"],
                     now=lambda: NOW, log=lambda *a: None, sources=case["sources"])
    assert code == avatar_sync.EXIT_PRECONDITION
    assert not os.path.exists(jobs)                                   # 一个文件都没写
    assert not [name for name in os.listdir(str(tmp_path)) if "逃逸" in name]


def test_render_scale_change_is_refused(tmp_path):
    case = build_case(tmp_path, pets={7001: pet(7001, "[灵初]老精灵")},
                      versions={"peticon/split/tinypeticon7001": "v7001"}, exported=[7001])
    code = sync.main(["--out", case["out"], "--cache", case["cache"], "--ffdec", case["ffdec"],
                      "--job-dir", case["jobs"], "--render-scale", "2"],
                     now=lambda: NOW, log=lambda *a: None, sources=case["sources"])
    assert code == avatar_sync.EXIT_PRECONDITION
    assert not os.path.exists(case["jobs"])


def test_only_is_refused_for_write_and_allowed_for_check(tmp_path):
    versions = {"peticon/split/tinypeticon7001": "v7001",
                "peticon/split/tinypeticon9002": "v9002",
                "peticon/split/tinypeticon9003": "v9003"}
    pets = {7001: pet(7001, "[灵初]老精灵"), 9002: pet(9002, "[灵初]新甲"),
            9003: pet(9003, "[灵初]新乙")}
    case = build_case(tmp_path, pets=pets, versions=versions, exported=[7001])
    manifest_path = os.path.join(case["out"], "manifest.json")
    before = read_bytes(manifest_path)
    code = run(case, ["--only", "9002"], fetch=lambda url: pytest.fail("拒绝时不下载"))
    assert code == avatar_sync.EXIT_PRECONDITION
    assert read_bytes(manifest_path) == before
    assert any("缩水" in text for text in latest(case)["warnings"])
    # 只读诊断可以限定 raceId
    code = run(case, ["--check-only", "--only", "9002"])
    assert code == avatar_sync.EXIT_OK
    report = latest(case)
    assert report["verdict"]["new_candidates"] == 1
    assert [item["race_id"] for item in report["targets"]] == [9002]


def test_missing_manifest_exits_two(tmp_path):
    case = build_case(tmp_path, pets={9002: pet(9002, "[灵初]新精灵")},
                      versions={"peticon/split/tinypeticon9002": "v9002"})
    os.unlink(os.path.join(case["out"], "manifest.json"))
    code = run(case, ["--check-only"])
    assert code == avatar_sync.EXIT_PRECONDITION
    assert any("还没有头像清单" in text for text in latest(case)["warnings"])


def test_refresh_offline_never_downloads():
    class Spy(object):
        def __init__(self):
            self.calls = []

        def get_bytes(self, url, cache=True):
            self.calls.append(url)
            raise AssertionError("离线时不该下载")

    spy = Spy()
    assert sync.refresh_official("cache", online=False, downloader=spy) == {
        "refresh": "offline", "error": None}
    assert spy.calls == []


def test_refresh_online_failure_degrades_with_chinese_reason(tmp_path):
    from aoqi_client import resources as res

    class Failing(object):
        def get_bytes(self, url, cache=True):
            raise res.FetchError("HTTP 500")

    out = sync.refresh_official(str(tmp_path), online=True, downloader=Failing(),
                                log=lambda *a: None)
    assert out["refresh"] == "online-failed"
    assert "联网刷新官方资源失败" in out["error"]


def test_classify_targets_separates_official_absence_from_hard_failure():
    todo = [{"icon_id": 1, "resource": "r1", "races": [{"race_id": 11}]},
            {"icon_id": 2, "resource": "r2", "races": [{"race_id": 22}]},
            {"icon_id": 3, "resource": "r3", "races": [{"race_id": 33}]}]
    section = {"files": {"1": {"rel": "peticon/1.png"}},
               "missing": [{"race_id": 22, "status": "missing",
                            "reason": "下载失败：FetchError: …HTTP 404"},
                           {"race_id": 33, "status": "unsupported",
                            "reason": "FFDec 超时（180 秒）"}]}
    rendered, hard, absent = sync.classify_targets(section, todo)
    assert rendered == 1
    assert [row["race_id"] for row in absent] == [22]
    assert hard[0]["races"] == [33] and "FFDec" in hard[0]["reason"]


def test_build_targets_marks_not_exported():
    gap = {"todo": [{"icon_id": 9, "resource": "r", "races": [
        {"race_id": 99, "name": "x", "show_face_id": 99}]}]}
    assert sync.build_targets(gap, None)[0]["status"] == "planned"
    rows = sync.build_targets(gap, {"index": {}, "missing": []})
    assert rows[0]["status"] == "not_exported" and rows[0]["reason"]
