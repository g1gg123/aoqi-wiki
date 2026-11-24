# -*- coding: utf-8 -*-
"""新精灵自动建模的**后台任务包装器**：扫描建模缺口 / 调 dsh 生成插件 / 三道门禁 / 自动回滚。

用法（一般不用手敲，网页 `/api/model/{scan,build}/start` 会拉起本脚本）：

    python tools/model/run_job.py --job-dir cache/model-jobs --job-id 20261124-153000 --kind scan
    python tools/model/run_job.py --job-dir cache/model-jobs --job-id 20261124-160000 --kind build --races 7700

两种任务：

- `--kind scan`：刷新官方资源（联网，失败退回本地缓存）→ 必要时重新导出 `output/lingchu.json`
  → 用 `lingchu_status` + `model_sync.classify_gaps` 算出「可自动建模」与「只能人工」两类缺口
  → 写 `scan-state.json` / `latest-scan.json` / `<job-id>.report.json`；
- `--kind build`：按扫描状态挑目标精灵 → 备份插件与源码 → 生成建模说明书（`<job-id>.prompt.md`）
  → 调 `dsh_dispatch.py` 让 dsh 写「待验证」JSON 插件 → 跑**三道独立门禁**，任何一道不过立刻回滚。

三道门禁（互相独立，按顺序）：

1. **写面审计**（`model_sync.audit_changes`）：只许新增/修改 `plugins/{entries,hero}/*.json` 与
   `plugins/spirits/<品质>/<种族号>-*.json`、`status` 必须是「待验证」、不许删现有插件、
   不许动「文档确认/实战验证」、不许动任何源码；唯一例外是「文件不是合法 JSON」——那种情况交给
   门禁 2 的静态加载去失败（端到端用例 2 就是这么规定的），其余越界一律按门禁 1 处理；
2. **静态加载 + 快速 pytest**：`plugins.load_dir` / `assemble.build_spirit_registry` /
   `heroes.build_hero_registry` 都要能读出来，再跑 `tests/sim/test_plugins.py` 等四个回归文件；
3. **覆盖率零退步**：重新加载新插件后重算缺口，原先「已覆盖」的精灵不许变成有缺口，
   目标精灵的缺口总数只许减少。

退出码见 `aoqi_sim/model_sync.py` 顶部的表（0 完成 / 2 前置条件 / 3 写面越界 / 4 已有人在跑 /
5 资源不可用 / 6 门禁不过 / 7 dsh 失败，全部**已回滚**）。
"""
import argparse
import os
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim import assemble, heroes, model_jobs, model_sync, webjobs   # noqa: E402
from aoqi_sim import plugins as plugins_mod                             # noqa: E402

#: 报告里的脚本名（网页按它显示来源）
SCRIPT = "tools/model/run_job.py"
#: 门禁 2 要跑的回归测试（相对程序目录）
PYTEST_FILES = ("tests/sim/test_plugins.py", "tests/sim/test_spirit_registry.py",
                "tests/sim/test_lingchu_status.py", "tests/sim/test_assemble.py")
#: 给 dsh 的样例插件数量与每条最大字符数（说明书别写太长）
SAMPLE_PLUGINS = 2
SAMPLE_CHARS = 1600
#: dsh 自己有 `--timeout`，外面再留一点收尾时间
DISPATCH_GRACE = 120


class CoverageError(Exception):
    """插件库 / 图鉴装配失败（覆盖率算不出来）。"""


# ------------------------------------------------------------------ 基础小工具


class _ArgumentParser(argparse.ArgumentParser):
    """argparse 默认的报错是英文；这里统一加中文前缀（保持退出码 2）。"""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "参数错误：%s\n" % message)


class _Tee(object):
    """把写入同时发给原控制台与日志文件（网页读日志，控制台给人看）。"""

    def __init__(self, stream, log):
        self.stream = stream
        self.log = log

    def write(self, text):
        self.stream.write(text)
        self.log.write(text)
        self.log.flush()
        return len(text)

    def flush(self):
        try:
            self.stream.flush()
        except ValueError:                              # 控制台被关掉
            pass
        self.log.flush()

    def isatty(self):
        return False

    @property
    def encoding(self):
        return getattr(self.stream, "encoding", "utf-8")


def parse_races(text):
    """`--races 7700,7692` → `[7700, 7692]`（非数字 / 非正数抛 `ValueError`）。"""
    if text in (None, ""):
        return []
    out = []
    for part in str(text).split(","):
        item = part.strip()
        if not item:
            continue
        try:
            race = int(item)
        except ValueError:
            raise ValueError("races 里的种族号应为整数：%s（写法：--races 7700,7692）" % item)
        if race <= 0:
            raise ValueError("races 里的种族号应为正整数：%s" % item)
        if race not in out:
            out.append(race)
    return out


def make_context(args):
    """命令行参数 → 任务上下文（纯函数，测试可直接用）。"""
    job_dir = os.path.abspath(args.job_dir)
    program = os.path.abspath(args.program_dir or ROOT)
    cache = os.path.abspath(args.cache or os.path.join(program, "cache"))
    out = os.path.abspath(args.out or os.path.join(program, "output"))
    ctx = {
        "kind": args.kind, "job_id": args.job_id, "job_dir": job_dir,
        "program_dir": program, "cache": cache, "out": out,
        "dsh_script": args.dsh_script or model_jobs.dsh_script_path(),
        "timeout": int(args.timeout or model_jobs.DEFAULT_TIMEOUT),
        "agent_team": bool(args.agent_team), "offline": bool(args.offline),
        "force": bool(args.force), "races": parse_races(args.races),
        "skip_pytest": bool(args.skip_pytest), "started": time.time(),
    }
    ctx["state_path"] = model_sync.state_path(job_dir, ctx["job_id"])
    ctx["log_path"] = os.path.join(job_dir, ctx["job_id"] + ".log")
    ctx["prompt_path"] = os.path.join(job_dir, ctx["job_id"] + ".prompt.md")
    ctx["backup_dir"] = os.path.join(job_dir, ctx["job_id"] + ".backup")
    return ctx


def _base_state(ctx):
    """状态文件骨架（字段与 `webjobs` 完全一致 + `progress`/`command`）。"""
    return {"job_id": ctx["job_id"], "kind": ctx["kind"],
            "args": {"races": list(ctx.get("races") or ()), "offline": ctx.get("offline"),
                     "force": ctx.get("force"), "agent_team": ctx.get("agent_team"),
                     "timeout": ctx.get("timeout")},
            "pid": os.getpid(), "started": ctx["started"], "finished": None,
            "exit_code": None, "log": ctx["job_id"] + ".log", "progress": None,
            "command": ctx.get("command")}


def save_state(ctx, **fields):
    """写状态文件（原子；网页按它显示运行中 / 失败）。"""
    state = dict(ctx.get("state") or _base_state(ctx))
    state.update(fields)
    ctx["state"] = state
    webjobs.write_state(ctx["state_path"], state)
    return state


def set_progress(ctx, stage, done=None, total=None):
    """只更新进度（不动 finished / exit_code）。"""
    return save_state(ctx, progress={"stage": stage, "done": done, "total": total})


def _report_skeleton(ctx, kind):
    return {"schema": model_sync.SCHEMA, "kind": kind, "job_id": ctx["job_id"], "script": SCRIPT,
            "started": ctx["started"], "finished": None, "duration_s": None, "exit_code": None,
            "changed": False, "warnings": [], "notes": []}


def finish_report(report, exit_code, now=None, warnings=()):
    """收尾报告：写 `finished` / `duration_s` / `exit_code`，追加警告（去重保序）。"""
    finished = time.time() if now is None else float(now)
    report["finished"] = finished
    started = model_sync.float_or_none(report.get("started"))
    report["duration_s"] = round(finished - started, 1) if started is not None else None
    report["exit_code"] = int(exit_code)
    for text in warnings or ():
        if text and text not in report["warnings"]:
            report["warnings"].append(text)
    return report


def save_report(ctx, report):
    """写 `<job-id>.report.json`，再复制一份到 `latest-scan.json` / `latest-build.json`。"""
    job_path = model_sync.report_path(ctx["job_dir"], ctx["job_id"])
    model_sync.write_json_atomic(job_path, report)
    latest = (model_sync.latest_scan_path(ctx["job_dir"]) if report.get("kind") == "scan"
              else model_sync.latest_build_path(ctx["job_dir"]))
    model_sync.write_json_atomic(latest, report)
    return {"report": os.path.basename(job_path), "latest": os.path.basename(latest)}


def _finish(ctx, report, exit_code, warnings=(), finalize=True, write_report=True, error=None):
    """收尾：写报告与状态并返回退出码（`finalize=False` 给「build 里内嵌跑 scan」用）。

    `error` 给了就用它当状态里的中文原因（抢锁失败要写「已有精灵建模任务在跑」，不能只写「已有任务在跑」）。
    """
    finish_report(report, exit_code, warnings=warnings)
    if write_report:
        save_report(ctx, report)
    if finalize:
        message = error if error is not None else (
            None if exit_code == 0 else model_sync.EXIT_TEXT.get(exit_code, "任务失败"))
        save_state(ctx, finished=report["finished"], exit_code=exit_code, error=message,
                   progress={"stage": "done"} if exit_code == 0 else ctx.get("progress"))
    return exit_code


# ------------------------------------------------------------------ 官方资源与图鉴


def fetch_sources(cache_dir, offline=False, log=print):
    """取官方资源 → `(src, meta)`；meta 有 `refresh` / `offline_fallback` / `warnings` / `error`。

    先按 `aoqi_sim/sources.KEYS` 在线拉（与 `client_main`、网页共用同一份 cache），
    失败退回本地缓存（`offline_fetch`，不再联网取 start.xml）；两者都不可用时返回 `(None, meta)`
    （调用方退出码 5）。
    """
    from aoqi_client.resources import (Downloader, FetchError, ResourceError, fetch_all,
                                       offline_fetch)
    from aoqi_sim.sources import KEYS, load_sources

    meta = {"refresh": "offline" if offline else "online", "offline_fallback": False,
            "warnings": [], "error": None, "version": None}
    if not offline:
        try:
            fetched = fetch_all(Downloader(cache_dir), keys=KEYS)
            meta["version"] = getattr(fetched, "version", None)
            return load_sources(fetched.files), meta
        except (FetchError, ResourceError, OSError) as exc:
            meta["offline_fallback"] = True
            meta["warnings"].append("在线拉取官方资源失败（%s），改用本地缓存" % exc)
            log("警告：在线拉取官方资源失败（%s），改用本地缓存" % exc)
    try:
        fetched = offline_fetch(cache_dir, keys=KEYS)
        meta["version"] = getattr(fetched, "version", None)
        return load_sources(fetched.files), meta
    except Exception as exc:                                 # noqa: BLE001 - 资源不可用是正常分支
        meta["error"] = "本地缓存也不可用：%s" % exc
        return None, meta


def current_races(lingchu):
    """图鉴里的全部 race_id（升序）。"""
    return model_sync.int_list(spirit.get("race_id")
                               for spirit in (lingchu or {}).get("spirits") or ()
                               if isinstance(spirit, dict))


def added_races_between(previous_ids, lingchu):
    """相对上次快照新增的 race_id（`previous_ids` 为空 = 没有可比对的旧快照 → 返回空列表）。

    第一次扫描**不把全部精灵算作新增**（否则一键建模会把 190 只全丢给 dsh）；真要看「自上次导出
    以来新增了哪些」，用 `tools/newest_lingchu.py --since`。
    """
    if not previous_ids:
        return []
    old = set(model_sync.int_list(previous_ids))
    return [race for race in current_races(lingchu) if race not in old]


def load_lingchu(out_dir):
    """读 `<out>/lingchu.json`；读不到返回 None（不伪造）。"""
    data = model_sync.read_json(os.path.join(out_dir, "lingchu.json"))
    return data if isinstance(data, dict) and data.get("spirits") else None


def refresh_lingchu(ctx, log=print):
    """刷新 `output/lingchu.json`（复用 `client_main` 的导出核心逻辑）。

    先把它备份到任务目录（`<job-id>.lingchu.before.json`）；导出后读回来校验，
    读不出来（写坏了）就**原样恢复备份**，绝不留下坏图鉴。返回 `(lingchu, meta)`。
    """
    out_dir = ctx["out"]
    target = os.path.join(out_dir, "lingchu.json")
    backup = os.path.join(ctx["job_dir"], ctx["job_id"] + ".lingchu.before.json")
    meta = {"written": False, "restored": False, "backup": None, "error": None,
            "warnings": [], "version": None}
    old = model_sync.read_json(target)
    old = old if isinstance(old, dict) and old.get("spirits") else None
    if old is not None:
        try:
            os.makedirs(os.path.dirname(backup), exist_ok=True)
            shutil.copy2(target, backup)
            meta["backup"] = backup
        except OSError as exc:
            meta["warnings"].append("图鉴备份失败（继续导出）：%s" % exc)
    code = 1
    try:
        import client_main
        from aoqi_client.resources import Downloader

        code = client_main.run(Downloader(ctx["cache"]), out_dir,
                               os.path.join(ROOT, "overrides.json"), log=log,
                               offline_cache=bool(ctx["offline"]))
    except Exception as exc:                                 # noqa: BLE001 - 导出失败要能恢复
        meta["error"] = "刷新图鉴失败：%s" % exc
    data = model_sync.read_json(target)
    if not isinstance(data, dict) or not data.get("spirits"):
        if not meta.get("error"):
            meta["error"] = "刷新后读不出 output/lingchu.json（退出码 %s）" % code
        if meta.get("backup") and os.path.isfile(meta["backup"]):
            try:
                shutil.copy2(meta["backup"], target)
                meta["restored"] = True
            except OSError as exc:
                meta["warnings"].append("恢复图鉴备份失败：%s" % exc)
        return old, meta
    meta["written"] = True
    meta["version"] = data.get("version")
    if code != 0:
        meta["warnings"].append("图鉴导出退出码 %s（JSON 已写出，可能只是 xlsx 被 Excel 占用）" % code)
    return data, meta


# ------------------------------------------------------------------ 缺口分类与门禁


def groups_of_dictionary(dictionary):
    """图鉴字典 → 实战 raceId → 本体 groupRaceId（忽略空值与零），与 `battle_sim_main` 同口径。"""
    groups = {}
    for race, pet in (dictionary or {}).items():
        if not isinstance(pet, dict):
            continue
        try:
            group = int(pet.get("groupRaceId") or 0)
        except (TypeError, ValueError):
            continue
        if not group:
            continue
        try:
            groups[int(race)] = group
        except (TypeError, ValueError):
            continue
    return groups


def reload_registries(program_dir):
    """按程序目录重载插件注册表（临时目录没有 `plugins/spirits` 时回退默认布局）。"""
    program = os.path.abspath(program_dir)
    spirits = os.path.join(program, "plugins", "spirits")
    hero = os.path.join(program, "plugins", "hero")
    stats = assemble.reload_spirit_registries(spirits if os.path.isdir(spirits) else None)
    stats["hero"] = len(heroes.reload_hero_registry(hero if os.path.isdir(hero) else None))
    return stats


def coverage_gaps(lingchu, src, program_dir, added_races=(), reload_registry=True):
    """重载插件注册表后跑 `lingchu_status` + `classify_gaps`；缺图鉴时返回 None。"""
    if not isinstance(lingchu, dict) or not lingchu.get("spirits"):
        return None
    from aoqi_sim.inputs import ELEMENT_EMPOWERMENT_SKILLS, ELEMENT_PLUGIN_SKILLS, ELEMENT_SKILLS
    from aoqi_sim.lingchu_status import lingchu_status

    program = os.path.abspath(program_dir)
    if reload_registry:
        reload_registries(program)
    plugins_dir = os.path.join(program, "plugins")
    try:
        plugins = plugins_mod.load_dir(plugins_dir) if os.path.isdir(plugins_dir) else {}
    except Exception as exc:                                 # noqa: BLE001 - 插件坏了要能报出来
        raise CoverageError("插件库加载失败（plugins/ 目录）：%s" % exc)
    from aoqi_sim.handlers import load_handlers

    entry_ids = {pid for pid in plugins if pid.startswith(("词条:", "星神:", "星灵:", "元魂:"))}
    handler_races = set(load_handlers())
    status = lingchu_status(lingchu, entry_ids, handler_races,
                            groups_of_dictionary((src or {}).get("dictionary")),
                            almighty=(src or {}).get("almighty"), sources=src)
    # 2026-11-24：通用元素技（ELEMENT_SKILLS）与幻元技（官方类型 2）也算已建模，
    # 否则 14 条灵初技能会被误报成「只能人工」的元素技缺口。
    gaps = model_sync.classify_gaps(lingchu, status, hero_plugins=heroes.HERO_PLUGINS,
                                    element_skill_ids=set(ELEMENT_SKILLS) | set(ELEMENT_PLUGIN_SKILLS),
                                    empowerment_skill_ids=ELEMENT_EMPOWERMENT_SKILLS,
                                    self_element_skill_ids=model_sync.self_element_skill_ids(src),
                                    added_races=added_races)
    return {"status": status, "gaps": gaps, "entry_ids": len(entry_ids),
            "handler_races": len(handler_races), "plugins": len(plugins)}


def gap_index(gaps):
    """缺口分类 → `{race_id: {clauses, entries, hero, manual, total}}`（退步校验用）。"""
    index = {}
    for item in (gaps or {}).get("auto_candidates") or ():
        if not isinstance(item, dict):
            continue
        race = model_sync.int_or_none(item.get("race_id"))
        if race is None:
            continue
        entry = index.setdefault(race, {"clauses": 0, "entries": 0, "hero": 0, "manual": 0})
        entry["clauses"] = len(item.get("clauses") or ())
        entry["entries"] = len(item.get("entries") or ())
        entry["hero"] = len(item.get("hero_gaps") or ())
    for item in (gaps or {}).get("manual_only") or ():
        if not isinstance(item, dict):
            continue
        race = model_sync.int_or_none(item.get("race_id"))
        if race is None:
            continue
        entry = index.setdefault(race, {"clauses": 0, "entries": 0, "hero": 0, "manual": 0})
        entry["manual"] = len(item.get("reasons") or ())
    for entry in index.values():
        entry["total"] = entry["clauses"] + entry["entries"] + entry["hero"] + entry["manual"]
    return index


def coverage_regressions(before_gaps, after_gaps, targets=()):
    """覆盖率零退步校验（门禁 3 的纯函数部分）。

    - 退步 1（旧精灵）：`before` 里没有任何缺口（= 已覆盖）的 race，`after` 里有缺口了；
    - 退步 2（目标）：目标 race 的缺口总数 `after > before`。

    任一快照缺失（缺图鉴 / 缺官方资源）时 `skipped=True` 且不算失败——临时目录里没法算覆盖率，
    但也不该假装通过。
    """
    if not isinstance(before_gaps, dict) or not isinstance(after_gaps, dict):
        return {"ok": True, "skipped": True, "regressions": [], "targets": [],
                "reason": "没有可比的缺口快照（缺图鉴或官方资源），跳过覆盖率校验",
                "counts_before": None, "counts_after": None}
    old, new = gap_index(before_gaps), gap_index(after_gaps)
    problems = []
    for race in sorted(new):
        entry = new[race]
        if race in old or not entry["total"]:
            continue
        problems.append({"race_id": race, "kind": "旧精灵退步",
                         "reason": "race%d 原先已覆盖，现在有 %d 条缺口" % (race, entry["total"])})
    rows = []
    for item in targets or ():
        race = model_sync.int_or_none(item.get("race_id") if isinstance(item, dict) else item)
        if race is None:
            continue
        before = (old.get(race) or {}).get("total", 0)
        after = (new.get(race) or {}).get("total", 0)
        rows.append({"race_id": race, "before": before, "after": after})
        if after > before:
            problems.append({"race_id": race, "kind": "目标缺口变多",
                             "reason": "race%d 的缺口从 %d 条变成 %d 条" % (race, before, after)})
    return {"ok": not problems, "skipped": False,
            "reason": None if problems else "覆盖率没有退步",
            "regressions": problems, "targets": rows,
            "counts_before": {key: before_gaps.get(key)
                              for key in ("total", "covered", "partial", "unmodeled")},
            "counts_after": {key: after_gaps.get(key)
                             for key in ("total", "covered", "partial", "unmodeled")}}


def gate_static(program_dir):
    """门禁 2 的静态部分：插件库、精灵注册表、英雄技注册表都能正常读出来。"""
    program = os.path.abspath(program_dir)
    plugins_dir = os.path.join(program, "plugins")
    result = {"ok": False, "reason": None, "plugins": None, "spirits": None, "hero": None}
    try:
        plugins = plugins_mod.load_dir(plugins_dir) if os.path.isdir(plugins_dir) else {}
        spirits, _ = assemble.build_spirit_registry(os.path.join(plugins_dir, "spirits"))
        hero = heroes.build_hero_registry(os.path.join(plugins_dir, "hero"))
    except Exception as exc:                                 # noqa: BLE001 - 坏插件就是门禁不过
        result["reason"] = "静态加载失败：%s" % exc
        return result
    result.update({"ok": True, "plugins": len(plugins), "spirits": len(spirits),
                   "hero": len(hero), "reason": "插件库与注册表都能正常加载"})
    return result


def gate_pytest(program_dir, skip=False, run=None, timeout=900):
    """门禁 2 的回归测试：默认**开启**，只在临时目录自测时用 `--skip-pytest` 关掉。

    程序目录里没有这几个测试文件（临时沙箱）时自动跳过并记明原因，不假装跑过。
    """
    if skip:
        return {"ok": True, "skipped": True, "reason": "已按 --skip-pytest 跳过回归测试"}
    program = os.path.abspath(program_dir)
    missing = [rel for rel in PYTEST_FILES if not os.path.isfile(os.path.join(program, *rel.split("/")))]
    if missing:
        return {"ok": True, "skipped": True,
                "reason": "程序目录里没有回归测试文件（%s），跳过 pytest 门禁"
                          % "、".join(missing[:2])}
    command = [sys.executable, "-m", "pytest"] + list(PYTEST_FILES) + [
        "-q", "-p", "no:cacheprovider"]
    runner = run or subprocess.run
    try:
        proc = runner(command, cwd=program, capture_output=True, text=True,
                      encoding="utf-8", errors="replace", timeout=timeout)
    except Exception as exc:                                 # noqa: BLE001 - 起不来也要算门禁不过
        return {"ok": False, "skipped": False, "command": command,
                "reason": "回归测试没跑起来：%s" % exc}
    output = ((getattr(proc, "stdout", "") or "") + (getattr(proc, "stderr", "") or ""))
    tail = output.strip().splitlines()[-8:]
    ok = int(getattr(proc, "returncode", 1)) == 0
    return {"ok": ok, "skipped": False, "command": command,
            "exit_code": int(getattr(proc, "returncode", 1)),
            "reason": "回归测试全部通过" if ok else
                      "回归测试失败（退出码 %s）" % getattr(proc, "returncode", "未知"),
            "tail": tail}


def gate_coverage(ctx, lingchu, src, targets, before_gaps):
    """门禁 3：重载新插件后重算缺口，原先已覆盖的不许退步、目标缺口只许减少。"""
    try:
        after = coverage_gaps(lingchu, src, ctx["program_dir"], reload_registry=True)
    except CoverageError as exc:
        return {"ok": False, "skipped": False, "gaps_after": None, "regressions": [],
                "reason": "重新加载新插件后覆盖率算不出来：%s" % exc}
    if after is None:
        return {"ok": True, "skipped": True, "gaps_after": None, "regressions": [],
                "reason": "没有图鉴快照，跳过覆盖率校验"}
    result = coverage_regressions(before_gaps, after["gaps"], targets)
    result["gaps_after"] = after["gaps"]
    result["after_counts"] = model_sync.gap_counts(after["gaps"])
    return result


def select_targets(scan_state, races=None):
    """从扫描状态挑本次要自动建模的精灵：默认全部可自动建模的，`races` 只取交集（新号在前）。"""
    cared = set(model_sync.int_list(races))
    targets = []
    for item in ((scan_state or {}).get("gaps") or {}).get("auto_candidates") or ():
        if not isinstance(item, dict):
            continue
        race = model_sync.int_or_none(item.get("race_id"))
        if race is None or (cared and race not in cared):
            continue
        targets.append({"race_id": race, "name": item.get("name") or "",
                        "quality": item.get("quality") or "",
                        "clauses": list(item.get("clauses") or ()),
                        "entries": list(item.get("entries") or ()),
                        "hero_gaps": list(item.get("hero_gaps") or ())})
    targets.sort(key=lambda item: item["race_id"], reverse=True)
    return targets


# ------------------------------------------------------------------ 建模说明书


def _first_json(root):
    """目录里第一个 .json（按路径排序，稳定）。"""
    if not os.path.isdir(root):
        return None
    for folder, dirs, names in os.walk(root):
        dirs.sort()
        for name in sorted(names):
            if name.endswith(".json"):
                return os.path.join(folder, name)
    return None


def sample_plugins(program_dir, limit=SAMPLE_PLUGINS, max_chars=SAMPLE_CHARS):
    """挑 1~2 个同类已有插件给 dsh 当字段样例（精灵插件 → 英雄技插件 → 词条插件）。"""
    program = os.path.abspath(program_dir)
    out = []
    for label, parts in (("精灵插件", ("plugins", "spirits")),
                         ("英雄技插件", ("plugins", "hero")),
                         ("词条插件", ("plugins", "entries"))):
        if len(out) >= limit:
            break
        path = _first_json(os.path.join(program, *parts))
        if path is None:
            continue
        try:
            with open(path, "r", encoding="utf-8-sig") as stream:
                text = stream.read()
        except OSError:
            continue
        text = text.strip()
        if len(text) > max_chars:
            text = text[:max_chars] + "\n…（样例已截断）"
        out.append({"kind": label,
                    "path": os.path.relpath(path, program).replace(os.sep, "/"),
                    "text": text})
    return out


def _entry_doc(lingchu, names):
    """词条说明（lingchu.entries 里的官方原文）；拿不到就写「官方没有说明」。"""
    table = (lingchu or {}).get("entries") or {}
    out = []
    for name in names:
        item = table.get(name) if isinstance(table, dict) else None
        desc = ""
        if isinstance(item, dict):
            desc = item.get("desc") or ""
        elif isinstance(item, str):
            desc = item
        out.append((name, desc.strip()))
    return out


def build_prompt(targets, lingchu, gaps, program_dir, samples=None):
    """生成给 dsh 的建模说明书：技能原文 + 缺口清单 + 硬约束 + 样例 + 红线。

    `targets` 是 `select_targets` 的结果；`lingchu` 用来取官方技能原文与词条说明；
    `gaps` 提供人工项（只作提示，明确告诉 dsh **不要**碰元素技 / 通灵技 / 龙尊）。
    """
    program = os.path.abspath(program_dir)
    by_race = {}
    for spirit in (lingchu or {}).get("spirits") or ():
        if isinstance(spirit, dict):
            race = model_sync.int_or_none(spirit.get("race_id"))
            if race is not None:
                by_race[race] = spirit
    manual = {}
    for item in (gaps or {}).get("manual_only") or ():
        if isinstance(item, dict):
            race = model_sync.int_or_none(item.get("race_id"))
            if race is not None:
                manual[race] = item.get("reasons") or []
    lines = ["# 自动建模任务：新精灵技能插件", "",
             "工作目录：`%s`" % program,
             "你要把下面这些精灵**未建模**的技能效果补成 `plugins/` 下的 JSON 插件。",
             "这是「档位 A 自动建模」：脚本会先备份、跑完审写面，任何一条硬约束被违反都会**自动回滚**，白干一场。",
             "", "## 一、硬约束（违反任何一条都会被回滚）", "",
             "1. 只允许新增 / 修改这三类文件：`plugins/entries/*.json`、"
             "`plugins/spirits/<品质>/<种族号>-<名字>.json`、`plugins/hero/*.json`；",
             "2. `plugins/spirits/` 根目录下不许直接放 JSON（必须落在品质子目录：A / S / SS / SSS / SP / 通用）；",
             "3. 不许删除任何现有插件；不许改动 `status` 是「文档确认」「实战验证」的插件；",
             "4. 不许改任何 `.py` / `.js` / `.css` / `.html` / 测试 / 文档文件"
             "（脚本会比对源码 sha256，一改就回滚）；",
             "5. 每个新插件的 `\"status\"` 必须是 `\"待验证\"`；字段与取值必须过 "
             "`aoqi_sim/plugins.py` 的校验（id / name / status / source / triggers 必填，"
             "triggers 非空，effect / when / target / if 只认已支持的取值）；",
             "6. 只写官方原文里的机制，不臆造；拿不准的写进 `note`（以「待验证：」开头），"
             "不要为了凑覆盖率硬翻译。",
             "", "## 二、目标精灵（%d 只）" % len(targets)]
    for target in targets:
        race = target["race_id"]
        spirit = by_race.get(race) or {}
        lines += ["", "### race%d %s（%s）" % (race, target.get("name") or spirit.get("name") or "",
                                              target.get("quality") or spirit.get("quality") or "?")]
        if target.get("clauses"):
            lines.append("- 未建模子句（天命 / 普攻 / 超杀）：")
            lines += ["  - `%s`" % clause for clause in target["clauses"]]
        if target.get("entries"):
            lines.append("- 未建模词条：")
            for name, desc in _entry_doc(lingchu, target["entries"]):
                lines.append("  - `%s`%s" % (name, ("（官方说明：%s）" % desc) if desc
                                                  else "（官方词条表里没有说明，只有名字）"))
        if target.get("hero_gaps"):
            lines.append("- 英雄技缺口（写成 `plugins/hero/<技能号>-<名字>.json`，"
                         "顶层加 `hero` 段）：")
            for item in target["hero_gaps"]:
                lines.append("  - 技能号 `%s`「%s」技能效果：`%s`"
                             % (item.get("skill_id"), item.get("name") or "", item.get("desc") or ""))
        if manual.get(race):
            lines.append("- **只能人工的项（本次不要碰）**：")
            lines += ["  - %s" % reason for reason in manual[race][:6]]
        lines.append("- 官方技能原文：")
        for skill in spirit.get("skills") or ():
            if not isinstance(skill, dict):
                continue
            desc = (skill.get("desc") or "").replace("\n", " ").strip()
            lines.append("  - [%s] %s `%s`：%s"
                         % (skill.get("category") or "", skill.get("skill_id") or "",
                            skill.get("name") or "", desc or "（原文为空）"))
    lines += ["", "## 三、同类插件样例（照这个字段结构写，别照抄内容）"]
    picked = sample_plugins(program) if samples is None else list(samples)
    if not picked:
        lines.append("（本机还没有可参考的插件）")
    for item in picked:
        lines += ["", "### %s：`%s`" % (item.get("kind"), item.get("path")), "",
                  "```json", item.get("text") or "", "```"]
    lines += ["", "## 四、验收（脚本会自动跑）", "",
              "1. 写面审计：只允许上述三类文件、`status` 必须是「待验证」、不许碰源码与受保护插件；",
              "2. 静态加载 + 回归测试：`python -m pytest tests/sim/test_plugins.py "
              "tests/sim/test_spirit_registry.py tests/sim/test_lingchu_status.py "
              "tests/sim/test_assemble.py -q` 必须全绿；",
              "3. 覆盖率零退步：原先「已覆盖」的精灵不许变成有缺口，目标精灵的缺口数只能减少。",
              "", "写完后不要再跑别的命令，直接给出简短总结（新增了哪些文件、覆盖了哪些缺口）。", ""]
    return "\n".join(lines)


# ------------------------------------------------------------------ dsh 派发


def dispatch_command(script, program_dir, prompt_path, out_json, title, timeout=None,
                     agent_team=False):
    """拼 `dsh_dispatch.py` 的命令行（纯函数，测试直接断言）。

    `--no-agent-team` 是默认（单智能体，省上下文）；`--agent-team` 才开智能体团队。
    """
    return [sys.executable, os.path.abspath(script),
            "--cwd", os.path.abspath(program_dir),
            "--title", title,
            "--prompt-file", os.path.abspath(prompt_path),
            "--timeout", str(int(timeout or model_jobs.DEFAULT_TIMEOUT)),
            "--cancel-on-timeout",
            "--out", os.path.abspath(out_json),
            "--agent-team" if agent_team else "--no-agent-team"]


class _CallableLog(object):
    """把 `print` 风格的可调用对象包成可写流（run_job 内部一律传 `log=print`）。"""

    def __init__(self, func):
        self.func = func

    def write(self, text):
        if text:
            self.func(text.rstrip("\r\n"))
        return len(text or "")

    def flush(self):
        return None


def _log_stream(log):
    """`log`（None / 可写流 / print 风格可调用）→ 可写流。"""
    if log is None:
        return sys.stdout
    if hasattr(log, "write"):
        return log
    return _CallableLog(log)


def run_dispatch(command, log=None, cwd=None, timeout=None, spawn=None):
    """跑 dsh 派发脚本：stdout/stderr 实时进日志（UTF-8），返回 `{exit_code, timed_out, seconds, error}`。

    **不用 shell=True**；Windows 上加 `CREATE_NO_WINDOW`（不弹黑框）。超时用
    `threading.Timer` 兜底（dsh 自己也有 `--timeout`，这里只防它卡死在收尾阶段）。
    """
    stream = _log_stream(log)
    flags = 0x08000000 if os.name == "nt" else 0
    launcher = spawn or subprocess.Popen
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    started = time.time()
    try:
        proc = launcher(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        creationflags=flags, env=env, universal_newlines=True,
                        encoding="utf-8", errors="replace", bufsize=1)
    except OSError as exc:
        return {"exit_code": -1, "timed_out": False, "seconds": 0.0,
                "error": "启动 dsh 派发脚本失败：%s" % exc}
    state = {"timed_out": False}

    def _kill():
        state["timed_out"] = True
        try:
            proc.kill()
        except OSError:
            pass

    timer = None
    if timeout:
        timer = threading.Timer(max(1.0, float(timeout)), _kill)
        timer.daemon = True
        timer.start()
    code = -1
    try:
        for line in iter(proc.stdout.readline, ""):
            stream.write(line)
            stream.flush()
        code = proc.wait()
    finally:
        if timer is not None:
            timer.cancel()
        try:
            proc.stdout.close()
        except (OSError, AttributeError):
            pass
    return {"exit_code": code, "timed_out": state["timed_out"],
            "seconds": round(time.time() - started, 1), "error": None}


def read_dispatch_result(out_json):
    """解析 dsh 的 `--out` JSON → `{session_id, channel, seconds, status}`；读不到返回 None。"""
    data = model_sync.read_json(out_json)
    if not isinstance(data, dict):
        return None
    return {"session_id": data.get("session_id"), "channel": data.get("channel"),
            "seconds": data.get("seconds"), "status": data.get("status"),
            "web_url": data.get("web_url"), "errors": list(data.get("errors") or ())}


# ------------------------------------------------------------------ 两个任务


def run_scan(ctx, log=print, finalize=True, write_report=True):
    """`--kind scan`：刷新官方资源与图鉴 → 分类建模缺口 → 写状态 / 报告 / `scan-state.json`。"""
    report = _report_skeleton(ctx, "scan")
    set_progress(ctx, "resources")
    src, meta = fetch_sources(ctx["cache"], offline=ctx["offline"], log=log)
    report["resources"] = {"refresh": meta["refresh"],
                           "offline_fallback": bool(meta["offline_fallback"]),
                           "version_before": None, "version": meta.get("version"),
                           "lingchu_written": False, "backup": None,
                           "warnings": list(meta["warnings"]), "error": meta.get("error")}
    if src is None:
        report["notes"].append("官方资源不可用（联网与本地缓存都失败），扫描中止")
        return _finish(ctx, report, model_sync.EXIT_RESOURCES, finalize=finalize,
                       write_report=write_report)
    job_dir = ctx["job_dir"]
    state_file = model_sync.scan_state_path(job_dir)
    old_state = model_sync.read_json(state_file)
    old_state = old_state if isinstance(old_state, dict) else None
    old_lingchu = load_lingchu(ctx["out"])
    report["resources"]["version_before"] = (old_lingchu or {}).get("version")
    need_refresh = (ctx["force"] or old_lingchu is None
                    or (meta.get("version") and old_lingchu.get("version") != meta.get("version")))
    lingchu = old_lingchu
    if need_refresh:
        set_progress(ctx, "lingchu")
        refreshed, refresh_meta = refresh_lingchu(ctx, log=log)
        report["resources"]["lingchu_written"] = bool(refresh_meta.get("written"))
        report["resources"]["backup"] = refresh_meta.get("backup")
        report["resources"]["warnings"].extend(refresh_meta.get("warnings") or ())
        if refresh_meta.get("error"):
            report["resources"]["error"] = refresh_meta["error"]
        if refreshed is not None:
            lingchu = refreshed
    if lingchu is None:
        report["notes"].append("没有 output/lingchu.json，也没有刷新成功：先跑一次 python client_main.py")
        return _finish(ctx, report, model_sync.EXIT_RESOURCES, finalize=finalize,
                       write_report=write_report)
    report["resources"]["version"] = lingchu.get("version")
    previous_ids = None
    if old_state is not None and old_state.get("race_ids"):
        previous_ids = old_state.get("race_ids")
    elif old_lingchu is not None:
        previous_ids = [spirit.get("race_id") for spirit in old_lingchu.get("spirits") or ()
                        if isinstance(spirit, dict)]
    added = added_races_between(previous_ids, lingchu)
    report["added_races"] = added
    new_set = set(added)
    report["new_spirits"] = [{"race_id": race, "name": spirit.get("name") or "",
                              "quality": spirit.get("quality") or ""}
                             for spirit in lingchu.get("spirits") or ()
                             if isinstance(spirit, dict)
                             for race in [model_sync.int_or_none(spirit.get("race_id"))]
                             if race in new_set]
    set_progress(ctx, "scan")
    try:
        coverage = coverage_gaps(lingchu, src, ctx["program_dir"], added_races=added)
    except CoverageError as exc:
        report["notes"].append(str(exc))
        return _finish(ctx, report, model_sync.EXIT_PRECONDITION, finalize=finalize,
                       write_report=write_report)
    gaps = coverage["gaps"]
    report["gaps"] = model_sync.gap_counts(gaps)
    report["plugins"] = {"entry_ids": coverage["entry_ids"],
                         "handler_races": coverage["handler_races"],
                         "plugins": coverage["plugins"]}
    state = {"schema": model_sync.SCHEMA, "job_id": ctx["job_id"], "finished": time.time(),
             "version": lingchu.get("version"), "generated_at": lingchu.get("generated_at"),
             "race_ids": current_races(lingchu), "gaps": gaps,
             "offline_fallback": bool(meta["offline_fallback"])}
    model_sync.write_json_atomic(state_file, state)
    report["changed"] = bool(added) or bool(report["resources"]["lingchu_written"])
    if meta["offline_fallback"]:
        report["notes"].append("离线扫描：新增判定只相对上次扫描，可能漏掉联网才知道的新精灵")
    if not previous_ids:
        report["notes"].append("这是第一份扫描快照：不把全部精灵算作新增（下次起才算）")
    counts = report["gaps"]
    report["notes"].append("建模状态：%s；可自动建模 %s 只、只能人工 %s 只"
                           % (_state_line(counts), counts.get("auto_candidates"),
                              counts.get("manual_only")))
    return _finish(ctx, report, model_sync.EXIT_OK, finalize=finalize,
                   write_report=write_report)


def _state_line(counts):
    """「总数 / 已覆盖 / 部分 / 未建模」一行中文。"""
    return "总数 %s、已覆盖 %s、部分 %s、未建模 %s" % (
        counts.get("total"), counts.get("covered"), counts.get("partial"), counts.get("unmodeled"))


def _rollback(ctx, report, audit, reason):
    """回滚并写进报告（门禁 1 / dsh 失败共用）。"""
    result = model_sync.rollback_plugins(ctx["program_dir"], ctx["backup_dir"],
                                         audit.get("added"), audit.get("modified"),
                                         deleted_files=audit.get("deleted"),
                                         code_changes=audit.get("code_changes"))
    report["rollback"] = result
    report["notes"].append(reason)
    if not result["ok"]:
        report["warnings"].extend(result["errors"])
    return result


def run_build(ctx, log=print):
    """`--kind build`：挑目标 → 备份 → 写说明书 → 调 dsh → 三道门禁（不过就回滚）。"""
    report = _report_skeleton(ctx, "build")
    script = ctx.get("dsh_script") or model_jobs.dsh_script_path()
    out_json = os.path.join(ctx["job_dir"], ctx["job_id"] + ".dispatch.json")
    report["dsh"] = {"script": script, "out": out_json, "command": None, "session_id": None,
                     "channel": None, "seconds": None, "exit_code": None, "timed_out": False,
                     "error": None}
    report["gates"] = {"scope": None, "static": None, "pytest": None, "coverage": None}
    if not os.path.isfile(script):
        report["notes"].append("找不到 dsh 派发脚本：%s（可用 --dsh-script 或环境变量 %s 指定）"
                               % (script, model_jobs.DSH_SCRIPT_ENV))
        return _finish(ctx, report, model_sync.EXIT_PRECONDITION)
    state_file = model_sync.scan_state_path(ctx["job_dir"])
    scan_state = model_sync.read_json(state_file)
    if not isinstance(scan_state, dict) or not isinstance(scan_state.get("gaps"), dict):
        report["notes"].append("还没有扫描状态，先跑一次扫描")
        code = run_scan(ctx, log=log, finalize=False, write_report=False)
        if code != 0:
            report["notes"].append("扫描失败（退出码 %d），本次不建模" % code)
            return _finish(ctx, report, code)
        scan_state = model_sync.read_json(state_file)
    if not isinstance(scan_state, dict):
        report["notes"].append("扫描后仍然读不到 scan-state.json，放弃本次建模")
        return _finish(ctx, report, model_sync.EXIT_PRECONDITION)
    targets = select_targets(scan_state, ctx["races"])
    report["targets"] = [{"race_id": item["race_id"], "name": item["name"],
                          "quality": item["quality"]} for item in targets]
    if not targets:
        report["notes"].append("当前没有需要自动建模的精灵%s"
                               % ("（指定的种族号都不在可自动建模清单里）" if ctx["races"] else ""))
        return _finish(ctx, report, model_sync.EXIT_OK)
    lingchu = load_lingchu(ctx["out"])
    src, res_meta = None, {"warnings": [], "offline_fallback": True}
    if lingchu is not None:
        src, res_meta = fetch_sources(ctx["cache"], offline=True, log=log)
        report["warnings"].extend(res_meta.get("warnings") or ())
    before_gaps = None
    if lingchu is not None:
        set_progress(ctx, "coverage")
        try:
            snapshot = coverage_gaps(lingchu, src, ctx["program_dir"],
                                     added_races=(scan_state.get("gaps") or {}).get("added_races") or ())
            before_gaps = snapshot["gaps"] if snapshot else None
        except CoverageError as exc:
            report["warnings"].append("建模前覆盖率快照失败（覆盖率校验会跳过）：%s" % exc)
    set_progress(ctx, "snapshot")
    backup_dir = ctx["backup_dir"]
    if os.path.isdir(backup_dir):
        shutil.rmtree(backup_dir, ignore_errors=True)
    before = model_sync.snapshot_tree(ctx["program_dir"], backup_dir=backup_dir)
    report["snapshot"] = {"plugins": before["counts"]["plugins"],
                          "protected": before["counts"]["protected"],
                          "code": before["counts"]["code"], "backup": backup_dir}
    set_progress(ctx, "prompt")
    prompt = build_prompt(targets, lingchu, before_gaps or scan_state.get("gaps"),
                          ctx["program_dir"])
    os.makedirs(os.path.dirname(ctx["prompt_path"]), exist_ok=True)
    with open(ctx["prompt_path"], "w", encoding="utf-8") as stream:
        stream.write(prompt)
    report["prompt"] = {"path": ctx["prompt_path"], "chars": len(prompt),
                        "targets": len(targets)}
    title = "自动建模：%s" % "、".join("%s(race%d)" % (item["name"] or "未命名", item["race_id"])
                                     for item in targets[:4])
    if len(targets) > 4:
        title += " 等 %d 只" % len(targets)
    command = dispatch_command(script, ctx["program_dir"], ctx["prompt_path"], out_json, title,
                               timeout=ctx["timeout"], agent_team=ctx["agent_team"])
    report["dsh"]["command"] = command
    ctx["command"] = command
    save_state(ctx, command=command)
    set_progress(ctx, "dsh")
    log("==== 调用 dsh 自动建模（超时 %d 秒，%d 只精灵）====" % (ctx["timeout"], len(targets)))
    outcome = run_dispatch(command, log=log, cwd=ctx["program_dir"],
                           timeout=ctx["timeout"] + DISPATCH_GRACE)
    report["dsh"].update({"exit_code": outcome["exit_code"], "timed_out": outcome["timed_out"],
                          "seconds": outcome["seconds"], "error": outcome.get("error")})
    parsed = read_dispatch_result(out_json)
    if parsed:
        report["dsh"].update({"session_id": parsed.get("session_id"),
                              "channel": parsed.get("channel")})
        report["dsh_session_id"] = parsed.get("session_id")
    after = model_sync.snapshot_tree(ctx["program_dir"])
    audit = model_sync.audit_changes(before, after, ctx["program_dir"])
    changed = bool(audit["added"] or audit["modified"] or audit["deleted"]
                   or audit["code_changes"])
    report["changed"] = changed
    if outcome["exit_code"] != 0 or outcome.get("error"):
        report["dsh"]["error"] = outcome.get("error") or "dsh 退出码 %s" % outcome["exit_code"]
        if changed:
            _rollback(ctx, report, audit, "dsh 没有正常结束，已回滚残余修改")
        report["notes"].append("dsh 执行%s（退出码 %s）"
                               % ("超时" if outcome["timed_out"] else "失败", outcome["exit_code"]))
        return _finish(ctx, report, model_sync.EXIT_DSH_FAILED)
    hard = [item for item in audit["violations"] if item.get("rule") != "json"]
    report["gates"]["scope"] = {"ok": not hard, "violations": audit["violations"],
                                "added": audit["added"], "modified": audit["modified"],
                                "deleted": audit["deleted"],
                                "code_changes": audit["code_changes"],
                                "reason": "写面审计通过" if not hard else "写面越界"}
    if hard:
        _rollback(ctx, report, audit, "写面越界，已回滚（门禁 1）")
        return _finish(ctx, report, model_sync.EXIT_SCOPE_VIOLATION)
    set_progress(ctx, "static")
    static = gate_static(ctx["program_dir"])
    report["gates"]["static"] = static
    if not static["ok"]:
        _rollback(ctx, report, audit, "静态加载失败，已回滚（门禁 2）")
        return _finish(ctx, report, model_sync.EXIT_GATE_FAILED)
    set_progress(ctx, "pytest")
    tests = gate_pytest(ctx["program_dir"], skip=ctx["skip_pytest"])
    report["gates"]["pytest"] = tests
    if not tests["ok"]:
        _rollback(ctx, report, audit, "回归测试失败，已回滚（门禁 2）")
        return _finish(ctx, report, model_sync.EXIT_GATE_FAILED)
    set_progress(ctx, "coverage")
    coverage = gate_coverage(ctx, lingchu, src, targets, before_gaps)
    after_gaps = coverage.pop("gaps_after", None)
    report["gates"]["coverage"] = coverage
    report["before_after"] = {
        "counts_before": coverage.get("counts_before"),
        "counts_after": coverage.get("counts_after"),
        "targets": coverage.get("targets"),
        "auto_candidates_before": len((before_gaps or {}).get("auto_candidates") or ()),
        "auto_candidates_after": len((after_gaps or {}).get("auto_candidates") or ()),
    }
    if not coverage["ok"]:
        _rollback(ctx, report, audit, "覆盖率退步，已回滚（门禁 3）")
        return _finish(ctx, report, model_sync.EXIT_GATE_FAILED)
    report["added_files"] = audit["added"]
    report["modified_files"] = audit["modified"]
    report["reloaded_needed"] = bool(changed)
    if after_gaps is not None and isinstance(scan_state, dict):
        merged = dict(scan_state)
        merged.update({"schema": model_sync.SCHEMA, "gaps": after_gaps,
                       "version": (lingchu or {}).get("version"),
                       "generated_at": (lingchu or {}).get("generated_at"),
                       "race_ids": current_races(lingchu), "build_job_id": ctx["job_id"],
                       "refreshed_at": time.time()})
        model_sync.write_json_atomic(state_file, merged)
    if changed:
        report["notes"].append("三道门禁全过：新增 %d 个、修改 %d 个插件文件；页面会自动热重载"
                               % (len(audit["added"]), len(audit["modified"])))
    else:
        report["notes"].append("dsh 没有写出任何插件（目标精灵已无缺口，视为收敛）")
    report["notes"].append("覆盖率：%s → %s"
                           % (report["before_after"]["counts_before"],
                              report["before_after"]["counts_after"]))
    return _finish(ctx, report, model_sync.EXIT_OK)


# ------------------------------------------------------------------ 入口


def _argument_parser():
    parser = _ArgumentParser(description="新精灵自动建模的后台任务包装器（扫描 / dsh 建模 / 三道门禁）")
    parser.add_argument("--job-dir", required=True, help="任务目录（状态、日志、报告、快照都写这里）")
    parser.add_argument("--job-id", required=True, help="任务 id，形如 20261124-153000")
    parser.add_argument("--kind", required=True, choices=("scan", "build"),
                        help="scan = 扫描建模缺口；build = 调 dsh 自动建模")
    parser.add_argument("--cache", default=None, help="官方资源缓存目录（默认程序目录下的 cache）")
    parser.add_argument("--out", default=None, help="图鉴与产物目录（默认程序目录下的 output）")
    parser.add_argument("--program-dir", default=None, help="程序目录（默认本脚本上两级）")
    parser.add_argument("--dsh-script", default=None,
                        help="dsh 派发脚本路径（默认取 AOQI_DSH_DISPATCH_SCRIPT 或内置默认值）")
    parser.add_argument("--timeout", type=int, default=model_jobs.DEFAULT_TIMEOUT,
                        help="建模超时秒数（默认 %d）" % model_jobs.DEFAULT_TIMEOUT)
    parser.add_argument("--races", default=None, help="只建这些种族号，逗号分隔")
    parser.add_argument("--agent-team", action="store_true",
                        help="交给 dsh 时开智能体团队模式（默认单智能体）")
    parser.add_argument("--offline", action="store_true", help="扫描只用本地缓存，不联网")
    parser.add_argument("--force", action="store_true", help="扫描不看版本也重新导出图鉴")
    parser.add_argument("--skip-pytest", action="store_true",
                        help="跳过门禁 2 的回归测试（只在临时目录自测时用）")
    return parser


def _locked_exit(ctx, lock):
    """抢不到锁也留痕（网页要看到中文原因，别停在「启动中」）。"""
    report = _report_skeleton(ctx, ctx["kind"])
    reason = lock.get("reason") or "已有任务在跑"
    report["notes"].append(reason)
    code = model_sync.EXIT_LOCKED if not lock.get("error") else model_sync.EXIT_UNEXPECTED
    return _finish(ctx, report, code, error=reason)


def main(argv=None):
    parser = _argument_parser()
    args = parser.parse_args(argv)
    if not webjobs.JOB_ID_RE.match(str(args.job_id or "")):
        print("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % args.job_id,
              file=sys.stderr)
        return model_sync.EXIT_PRECONDITION
    try:
        ctx = make_context(args)
    except ValueError as exc:
        print("参数错误：%s" % exc, file=sys.stderr)
        return model_sync.EXIT_PRECONDITION
    os.makedirs(ctx["job_dir"], exist_ok=True)
    lock = model_sync.acquire_lock(ctx["job_dir"], pid=os.getpid(), alive_fn=webjobs.pid_alive)
    if not lock["held"]:
        return _locked_exit(ctx, lock)
    code = model_sync.EXIT_UNEXPECTED
    original = sys.stdout
    try:
        save_state(ctx)
        with open(ctx["log_path"], "a", encoding="utf-8") as log_stream:
            if hasattr(original, "reconfigure"):
                original.reconfigure(errors="replace")
            sys.stdout = _Tee(original, log_stream)
            try:
                print("==== %s 开始（任务 %s，程序目录 %s）===="
                      % (ctx["kind"], ctx["job_id"], ctx["program_dir"]))
                code = (run_scan(ctx) if ctx["kind"] == "scan" else run_build(ctx))
            finally:
                sys.stdout = original
    except BaseException as exc:                       # noqa: BLE001 - 含 argparse 的 SystemExit
        code = (exc.code if isinstance(exc, SystemExit)
                and isinstance(exc.code, int) and not isinstance(exc.code, bool) else 1)
        try:
            report = _report_skeleton(ctx, ctx["kind"])
            report["notes"].append("运行失败：%s: %s" % (type(exc).__name__, exc))
            _finish(ctx, report, code)
        except Exception as inner:                     # noqa: BLE001 - 收尾再失败也只能记日志
            print("写失败状态也失败了：%s" % inner, file=sys.stderr)
    finally:
        sys.stdout = original
        model_sync.release_lock(model_sync.lock_path(ctx["job_dir"]), pid=os.getpid())
    code = code if isinstance(code, int) and not isinstance(code, bool) else (0 if code else 1)
    print("==== 退出码 %d（%s）====" % (code, model_sync.EXIT_TEXT.get(code, "未知")))
    return code


if __name__ == "__main__":
    sys.exit(main())
