# -*- coding: utf-8 -*-
"""增量补齐新精灵头像（后台任务；**不需要管理员、不弹窗口**）。

规格：`docs/superpowers/specs/2026-11-08-布阵头像自动同步-design.md`（§1 判定口径、§2 官方资源、
§3 后台任务契约、§7 测试与验收）。现状数字：`docs/research/2026-11-08-布阵头像自动同步-现状盘点.md`。

设计要点（一句话版）：

- **只补增量**：计划仍然由 `fetch_flash_avatars.build_plan` 出「每份资源一条」，再用
  `_reusable` 把已一致的 PNG 判成「复用」；因此**不用 `--only`、不用 `--force`、不改渲染倍数**
  （`--only` 只留作只读诊断——实测 `export_avatars(only=…)` 返回的 index 只有本次条目，
  直接 merge 会把 1840 条索引缩水，见规格 §1.3）。
- **同一份资源只渲染一次**：`build_plan` 已按资源分组，多只 raceId 共用一张图时只处理一份。
- **失败不毁清单**：merge 前备份 `manifest.json.bak-avatar`，merge 后校验 index/files 不缩水，
  不通过就用备份原子还原（退出码 6）；渲染失败根本不走到 merge。
- **如实降级**：离线检查不写「已最新」；官方确实没有图的（下载 404 / 没有布阵符号）写中文原因，
  不算整体失败。`checked` / `refresh` 三态都落在报告里。

命令（等价于网页「补齐头像」按钮调的那条）：

```powershell
python tools/sync_new_avatars.py --check-only --job-dir tmp/avatar-check   # 只看缺口，不写产物
python tools/sync_new_avatars.py --check-only --json                       # 机器可读报告
python tools/sync_new_avatars.py --dry-run                                 # 只出渲染计划
python tools/sync_new_avatars.py --ffdec tmp/ffdec --out web/assets/official
python tools/sync_new_avatars.py --force                                   # 绕过 6 小时冷却（手动按钮）
python tools/sync_new_avatars.py --refresh                                 # 允许联网刷新官方资源
python tools/sync_new_avatars.py --only 7666 --check-only                  # 定点诊断（只读）
```

退出码（规格 §3.2，`aoqi_sim/avatar_sync.py` 里有同一张表）：

| 码 | 含义 |
|---|---|
| 0 | 完成（有没有新增都算完成；冷却跳过也算） |
| 1 | 未预期异常 |
| 2 | 参数 / 环境不满足（没有 ffdec.jar、缺官方缓存、缺 manifest.json、非法参数） |
| 3 | 渲染或校验单个资源失败超过阈值（默认 0 份） |
| 4 | 抢不到单飞锁（已有同步在跑） |
| 5 | 官方资源刷新失败**且**缓存也不可用 |
| 6 | 新 manifest 校验不通过（已回滚到备份） |

网页侧读的两个文件（都在 `--job-dir`，默认 `<cache>/avatar-jobs/`）：
`<job-id>.json`（状态）与 `<job-id>.report.json` + `latest.json`（报告）。
"""
import argparse
import datetime
import json
import os
import re
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _path in (_ROOT, _HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import avatar_face_map as face_map                # noqa: E402  （官方 faceId 算法 / 皮肤表）
import fetch_flash_avatars as fa                  # noqa: E402  （复用计划 / 复用判定 / 渲染）
import fetch_official_ui as ui                    # noqa: E402
import fetch_peticon as peticon                   # noqa: E402
from aoqi_sim import avatar_sync                   # noqa: E402
from aoqi_sim import webjobs                       # noqa: E402

SCHEMA = avatar_sync.SCHEMA
KIND = avatar_sync.KIND
SCRIPT = avatar_sync.SCRIPT
DEFAULT_OUT = os.path.join("web", "assets", "official")
DEFAULT_CACHE = "cache"
DEFAULT_FFDEC = os.path.join("tmp", "ffdec")
DEFAULT_JOBS = 4
#: 官方资源刷新的五个键（覆盖 `fetch_peticon.CACHE_PATHS` 全部；`multipleformpet` 是形态表）
REFRESH_KEYS = ("interfaces", "petdictionarydata", "petdictionarydataupdate",
                "petdataservice", "multipleformpet")
#: 这些失败原因属于「官方确实没有」，不算整体失败（只写进 absent / targets 的中文原因）
OFFICIAL_ABSENT_HINTS = ("下载失败", "没有布阵可用的头像符号", "渲染器没有产出", "下载内容不是 SWF")
#: 报告 `targets` 里「本次没渲染」的状态（只读检查）
STATUS_PLANNED = "planned"

_PROGRESS_RE = re.compile(r"^\[(\d+)/(\d+)\]")


# ------------------------------------------------------------------ 日志


class _LogSink(object):
    """把一行中文日志同时写进 `<job-dir>/<job-id>.log` 与调用方给的 `log`（默认 print）。

    日志逐行 flush：网页的「查看日志」随时能看到跑到哪一步（沿用 `tools/roster/run_job.py` 的做法）。
    """

    def __init__(self, path, log=print, quiet=False):
        self.path = path
        self.log = log
        self.quiet = quiet
        try:
            with open(path, "a", encoding="utf-8"):
                pass
        except OSError:
            pass

    def __call__(self, text=""):
        line = str(text)
        try:
            with open(self.path, "a", encoding="utf-8") as stream:
                stream.write(line + "\n")
                stream.flush()
        except OSError:
            pass
        if not self.quiet and self.log is not None:
            self.log(line)


def _stamp(moment):
    value = avatar_sync.number_or_none(moment)
    if value is None:
        return "未知时间"
    return datetime.datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")


def _display_path(path, base=None):
    """报告里给人看的路径：能写成相对路径就写相对（统一 `/`），否则给绝对路径。"""
    text = os.path.abspath(str(path))
    root = os.path.abspath(base or os.getcwd())
    try:
        rel = os.path.relpath(text, root)
    except ValueError:                                  # 跨盘符
        return text.replace(os.sep, "/")
    return text.replace(os.sep, "/") if rel.startswith("..") else rel.replace(os.sep, "/")


# ------------------------------------------------------------------ 官方资源


def attach_skin_index(sources, cache_dir, *, loader=None, log=print):
    """给 `sources` 补客户端皮肤表（换脸规则用）；缺表退化为「原样用自己的 id」并留中文原因。

    与 `fetch_flash_avatars._attach_skin_index` 的差别只有一处：**`loader` 真的会下载**缺失的
    皮肤表（规格 §2.1 第 3 条）。既有工具传的是 `None`，本机实测 `stale=True`。
    """
    if sources.get("skin_index") is not None:
        return sources
    manifest = sources.get("manifest") or {}
    try:
        index, meta = face_map.load_skin_index_from_cache(
            cache_dir, manifest,
            prefer_version=manifest.get(face_map.SKIN_SERVICE_PATH), loader=loader)
    except (face_map.FaceMapError, OSError) as exc:
        sources["skin_index"] = None
        sources.setdefault("notes", []).append(str(exc))
        log("警告：%s（皮肤换脸规则退化为「原样用自己的 id」）" % exc)
        return sources
    sources["skin_index"] = index
    sources["skin_table"] = meta
    if meta.get("stale"):
        note = ("皮肤表缓存版本 %s 与清单登记 %s 不一致，建议重新拉取官方资源"
                % (meta.get("version"), meta.get("declared_version")))
        sources.setdefault("notes", []).append(note)
        log("警告：%s" % note)
    log("客户端皮肤表 %d 组（版本 %s）" % (meta.get("groups", 0), meta.get("version")))
    return sources


def refresh_official(cache_dir, *, online=False, downloader=None, log=print):
    """刷新官方资源（默认**离线**：一个字节都不下载）；返回 `{refresh, error}`。

    `online=False` → `{"refresh": "offline", "error": None}`；
    联网失败不中断（退回缓存继续），`refresh="online-failed"` + 中文 `error`，
    是否算整体失败由调用方按「缓存还能不能读」决定（退出码 5 只在两者都不可用时）。
    """
    if not online:
        return {"refresh": "offline", "error": None}
    from aoqi_client import resources as res
    try:
        if downloader is None:
            downloader = res.Downloader(cache_dir, delay=0.8, retries=3, refresh=True)
        res.fetch_all(downloader, log=log, keys=tuple(REFRESH_KEYS))
    except (res.ResourceError, res.FetchError, OSError) as exc:
        return {"refresh": "online-failed", "error": "联网刷新官方资源失败：%s" % exc}
    except Exception as exc:                            # noqa: BLE001 - 网络栈的异常统一成中文
        return {"refresh": "online-failed",
                "error": "联网刷新官方资源失败：%s: %s" % (type(exc).__name__, exc)}
    return {"refresh": "online", "error": None}


def _default_fetch(cache_dir):
    """默认取文件：官方缓存下载器（带限速与重试），异常统一翻成 `ui.AssetError`。"""
    from aoqi_client.resources import Downloader
    downloader = Downloader(cache_dir, delay=0.8, retries=3)

    def fetch(url):
        try:
            return downloader.get_bytes(url)
        except Exception as exc:                        # noqa: BLE001
            raise ui.AssetError("%s: %s" % (type(exc).__name__, exc))

    return fetch


# ------------------------------------------------------------------ 缺口算账


def compute_gap(sources, manifest, out_dir, *, render_scale=fa.RENDER_SCALE, only=None,
                probe=None, reusable=None):
    """算缺口（规格 §1.1）：返回 `{plan, reuse, todo, new, absent, checks, plan_missing, verify}`。

    判定的唯一执行者是 `fetch_flash_avatars.build_plan` + `_reusable`：
    - `plan` 每份资源一条（`races` 是全部分成员）；`reuse` 是版本/倍数/符号/SHA 全一致的那批；
    - `todo` = 需要处理（渲染或补下载）的资源；`new` 是 A 类候选差集；
    - `absent` 取清单 `peticon.missing`（已被官方判死的不当缺口）；
    - `checks` 是 B/C/D 三类核对结果（PNG 缺文件 / sha256 不符 / faceId 改指），只报告。
    """
    plan, plan_missing = fa.build_plan(sources, only=only, probe=probe, accept_unproven=True)
    previous = avatar_sync.files_map(manifest)
    # 导出器在 `_process` 之前还会把「上次已经用原始 raceId 资源回退过」的条目改回去
    # （`5619001` 这类：客户端算出的 tinypeticon9001 是 404，图在 tinypeticon5619001）。
    # 不跟着这一步，这类条目会被误判成「要重渲染」——实测会多算 1 份（9001）。
    plan = fa._apply_known_fallbacks(plan, previous)      # noqa: SLF001
    reuse, todo = [], []
    is_reusable = reusable or fa._reusable        # noqa: SLF001 - 复用的唯一判定在导出器里
    for entry in plan:
        icon = entry.get("icon_id")
        dest = os.path.join(out_dir, avatar_sync.AVATAR_SUBDIR, "%s.png" % icon)
        record = is_reusable(previous, entry, dest, render_scale)
        (reuse if record else todo).append(entry)
    verify = avatar_sync.verify_avatars(manifest, out_dir)
    checks = []
    for item in verify["missing_files"]:
        checks.append({"race_id": (item["race_ids"] or [None])[0], "reason": "png_missing",
                       "rel": item.get("rel"), "race_ids": item["race_ids"]})
    for item in verify["sha_mismatch"]:
        checks.append({"race_id": (item["race_ids"] or [None])[0], "reason": "sha256_mismatch",
                       "rel": item.get("rel"), "race_ids": item["race_ids"]})
    for item in verify["untracked"]:
        checks.append({"race_id": (item["race_ids"] or [None])[0],
                       "reason": "index_record_missing", "rel": item.get("rel"),
                       "race_ids": item["race_ids"]})
    checks.extend(avatar_sync.face_id_changes(manifest, plan))
    return {
        "plan": plan,
        "reuse": reuse,
        "todo": todo,
        "new": avatar_sync.new_race_ids(plan, manifest),
        "absent": avatar_sync.absent_report(manifest),
        "checks": checks,
        "plan_missing": plan_missing,
        "verify": verify,
        "groups": avatar_sync.group_by_resource(todo),
    }


def _is_official_absent(row, hints=OFFICIAL_ABSENT_HINTS):
    """这条失败是「官方确实没有图」吗（下载 404 / 没有布阵符号 / 渲染器没有产出）。"""
    status = str((row or {}).get("status") or "")
    reason = str((row or {}).get("reason") or "")
    if status == "missing":
        return True
    return status == "unsupported" and any(hint in reason for hint in hints)


def classify_targets(section, todo, *, hints=OFFICIAL_ABSENT_HINTS):
    """把本次 `todo` 资源的处理结果分成「已出图 / 官方确实没有 / 硬失败」。

    返回 `(rendered_resources, hard_failures, absent_rows)`：
    - `rendered` = 真正产出 PNG 的**资源份数**（不是精灵只数）；
    - `hard_failures` 非空就**不写 manifest**（退出码 3）；官方确实没有的只写中文原因。
    """
    files = (section or {}).get("files") or {}
    missing = {}
    for row in (section or {}).get("missing") or []:
        race_id = avatar_sync.race_id_of(row.get("race_id"))
        if race_id is not None:
            missing[race_id] = row
    rendered, hard, absent = 0, [], []
    for entry in todo or []:
        icon = entry.get("icon_id")
        if str(icon) in files:
            rendered += 1
            continue
        races = [avatar_sync.race_id_of(race.get("race_id"))
                 for race in entry.get("races") or []]
        rows = [missing[race] for race in races if race in missing]
        if rows and all(_is_official_absent(row, hints) for row in rows):
            absent.extend(rows)
        else:
            reason = rows[0].get("reason") if rows else "没有产出 PNG，也没有写缺失原因"
            hard.append({"resource": entry.get("resource"), "races": races,
                         "reason": reason})
    return rendered, hard, absent


def build_targets(gap, section=None):
    """报告 `targets`：本次要补的每只精灵一条（`status` / `reason` / `rel`）。

    `section is None` 表示「只读检查」：`status=planned`，没有渲染所以没有 rel。
    """
    index = (section or {}).get("index") or {}
    missing = {}
    for row in (section or {}).get("missing") or []:
        race_id = avatar_sync.race_id_of(row.get("race_id"))
        if race_id is not None:
            missing[race_id] = row
    out = []
    for entry in gap.get("todo") or []:
        for race in entry.get("races") or []:
            race_id = avatar_sync.race_id_of(race.get("race_id"))
            status, reason, rel = STATUS_PLANNED, None, None
            if section is not None:
                if str(race_id) in index:
                    status, rel = "exported", index[str(race_id)]
                elif race_id in missing:
                    status = str(missing[race_id].get("status") or "missing")
                    reason = missing[race_id].get("reason")
                else:
                    status = "not_exported"
                    reason = "导出结果里既没有这只的索引，也没有缺失记录"
            out.append({
                "race_id": race_id,
                "name": race.get("name"),
                "face_id": avatar_sync.race_id_of(race.get("show_face_id")
                                                  or race.get("face_id")),
                "resource": entry.get("resource"),
                "rel": rel,
                "status": status,
                "reason": reason,
            })
    return out


# ------------------------------------------------------------------ 命令行参数


class _ArgumentParser(argparse.ArgumentParser):
    """argparse 的报错是英文；统一加中文前缀（退出码保持 2）。"""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "参数错误：%s\n" % message)


def _only_type(text):
    """`--only 7666,7667` → `[7666, 7667]`；空值返回 None（只读诊断用）。"""
    if text in (None, ""):
        return None
    values = []
    for part in str(text).replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            values.append(int(part))
        except ValueError:
            raise argparse.ArgumentTypeError("--only 里有不是整数的 raceId：%s" % part)
    return values or None


def _build_parser():
    parser = _ArgumentParser(
        description="增量补齐新精灵头像（只补缺口；不需要管理员、不弹窗口）")
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help="产物目录（manifest.json 与 peticon/ 所在，默认 %s）" % DEFAULT_OUT)
    parser.add_argument("--cache", default=DEFAULT_CACHE,
                        help="官方 SWF 缓存目录（默认 %s）" % DEFAULT_CACHE)
    parser.add_argument("--ffdec", dest="ffdec", default=DEFAULT_FFDEC,
                        help="便携版 FFDec 目录（含 ffdec.jar，默认 %s；缺失则退出码 2）"
                             % DEFAULT_FFDEC)
    parser.add_argument("--jobs", type=int, default=DEFAULT_JOBS,
                        help="并发路数（默认 %d；1 = 串行）" % DEFAULT_JOBS)
    parser.add_argument("--render-scale", dest="render_scale", type=int, default=fa.RENDER_SCALE,
                        help="渲染倍数（默认 %d，**不要改**：改了会让已有产物全部失效）"
                             % fa.RENDER_SCALE)
    parser.add_argument("--check-only", dest="check_only", action="store_true",
                        help="只算账：不下载、不渲染、不写 manifest / PNG（报告照写）")
    parser.add_argument("--check", dest="check_only", action="store_true",
                        help=argparse.SUPPRESS)          # 兼容别名
    parser.add_argument("--dry-run", dest="dry_run", action="store_true",
                        help="只出计划：不下载、不渲染、不写文件（打印逐份资源）")
    parser.add_argument("--refresh", action="store_true",
                        help="允许联网刷新官方资源（默认离线，只用本地缓存）")
    parser.add_argument("--force", action="store_true",
                        help="忽略冷却（网页「立即补齐」用）；**不是**导出器的 --force")
    parser.add_argument("--only", type=_only_type, default=None,
                        help="只处理这些 raceId（逗号分隔）。**只读诊断用**："
                             "写清单必须跑完整增量，否则会把索引缩水")
    parser.add_argument("--max-failed", dest="max_failed", type=int, default=0,
                        help="允许几份资源渲染失败（默认 0；超了就不写 manifest，退出码 3）")
    parser.add_argument("--job-dir", dest="job_dir", default=None,
                        help="任务目录（状态 / 日志 / 报告 / 锁；默认 <cache>/avatar-jobs）")
    parser.add_argument("--job-id", dest="job_id", default=None,
                        help="任务 id（只允许数字、字母、下划线、连字符；默认按时间生成）")
    parser.add_argument("--json", action="store_true", help="把报告 JSON 打到标准输出")
    parser.add_argument("--quiet", action="store_true", help="不往标准输出打进度（日志照写）")
    return parser


# ------------------------------------------------------------------ 主流程


class _Job(object):
    """一次同步的上下文：状态文件 + 报告 + 日志 + 注入的副作用。

    副作用全部可注入：`fetch`（取文件）、`runner`（渲染器）、`now`（时钟）、`sources`（解析结果）、
    `pid_alive`（判活）。测试靠它们做到**不联网、不起 FFDec、不碰真实 manifest**。
    """

    def __init__(self, args, *, job_id, job_dir, out_dir, cache_dir, started, clock, sink,
                 fetch=None, runner=None, sources=None, pid_alive=None):
        self.args = args
        self.job_id = job_id
        self.job_dir = job_dir
        self.out_dir = out_dir
        self.cache_dir = cache_dir
        self.started = started
        self.clock = clock
        self.sink = sink
        self.fetch = fetch
        self.runner = runner
        self.sources = sources
        self.pid_alive = pid_alive
        self.report = avatar_sync.new_report(job_id, started)
        self.report["log"] = job_id + ".log"
        self.state = {
            "job_id": job_id,
            "kind": KIND,
            "args": {"check_only": bool(args.check_only), "dry_run": bool(args.dry_run),
                     "refresh": bool(args.refresh), "force": bool(args.force),
                     "jobs": int(args.jobs), "render_scale": int(args.render_scale),
                     "ffdec": args.ffdec, "out": out_dir, "cache": cache_dir,
                     "only": args.only},
            "pid": os.getpid(),
            "started": started,
            "finished": None,
            "exit_code": None,
            "pending": False,
            "progress": {"stage": "refresh" if args.refresh else "parse",
                         "done": 0, "total": None},
            "report": avatar_sync.report_name(job_id),
            "log": job_id + ".log",
            "error": None,
        }
        self._saved = False

    # ---------------------------------------------------------- 状态与报告
    def progress(self, stage, done=None, total=None):
        self.state["progress"] = {"stage": stage,
                                  "done": int(done) if done is not None else 0,
                                  "total": int(total) if total is not None else None}
        try:
            avatar_sync.write_state(self.job_dir, self.state)
        except OSError as exc:                     # 状态写不进去不该把同步搞挂
            self.log("警告：写任务状态失败（%s），继续" % exc)

    def render_log(self, text=""):
        """渲染期的日志：顺便把 `[i/n] …` 解析成进度。

        两种导出路径的标签格式一致（`_process` 里统一打 `[i/n]`）：
        并发时 n = 待处理份数（与报告 `rendered` 的量级一致），串行时 n = 计划份数（含复用跳过的），
        所以进度语义是「已处理 i/n 份资源」，不冒充「已渲染」。
        """
        self.sink(text)
        match = _PROGRESS_RE.match(str(text))
        if not match:
            return
        done, total = int(match.group(1)), int(match.group(2))
        current = self.state.get("progress") or {}
        if current.get("done") == done:
            return
        if done <= 3 or done % 10 == 0 or done == total:
            self.progress("render", done, total)

    def log(self, text=""):
        self.sink(text)

    def save(self, exit_code, error=None):
        """落状态 + 报告（原子写），返回退出码；只会真正执行一次。"""
        if self._saved:
            return exit_code
        self._saved = True
        finished = self.clock()
        self.state["finished"] = finished
        self.state["exit_code"] = int(exit_code)
        self.state["error"] = error
        self.state["progress"] = dict(self.state.get("progress") or {"stage": "done"},
                                      stage="done")
        avatar_sync.finish_report(self.report, exit_code, finished,
                                  warnings=[error] if error else ())
        self.log("==== 退出码 %d（%s） ====" % (int(exit_code),
                                             avatar_sync.EXIT_TEXT.get(int(exit_code), "")))
        try:
            avatar_sync.write_state(self.job_dir, self.state)
            avatar_sync.write_report(self.job_dir, self.report)
        except OSError as exc:
            self.log("警告：写任务状态/报告失败（%s）" % exc)
        if self.args.json:
            print(json.dumps(self.report, ensure_ascii=False, indent=1))
        return int(exit_code)

    # ---------------------------------------------------------- 各阶段
    def run(self):
        if not self._cooldown_ok():
            return self.save(avatar_sync.EXIT_OK)
        renderer = avatar_sync.renderer_state(self.args.ffdec)
        if not (self.args.check_only or self.args.dry_run) and not renderer["jar"]:
            self.log(renderer["reason"])
            return self.save(avatar_sync.EXIT_PRECONDITION, renderer["reason"])
        manifest, why = avatar_sync.load_manifest(self.out_dir)
        before = avatar_sync.manifest_summary(manifest)
        self.report["manifest"]["before"] = before
        if manifest is None:
            reason = "还没有头像清单：%s（旧头像与页面照常，只是这次没法核对/补齐）" % why
            self.log(reason)
            return self.save(avatar_sync.EXIT_PRECONDITION, reason)
        self.report["resources"]["manifest_name_before"] = before.get("manifest_name")
        self.report["verdict"]["official_absent"] = before.get("missing") or 0
        self.report["absent"] = avatar_sync.absent_report(manifest)

        sources, failure = self._load_sources()
        if failure is not None:
            code, reason = failure
            self.log(reason)
            return self.save(code, reason)

        try:
            gap = self._plan(sources, manifest)
        except (fa.AvatarError, face_map.FaceMapError, peticon.PetIconError, OSError,
                ValueError) as exc:
            reason = "算缺口失败（官方资源或头像清单有问题）：%s" % exc
            self.log(reason)
            return self.save(avatar_sync.EXIT_PRECONDITION, reason)
        todo = gap["todo"]
        if self.args.check_only or self.args.dry_run:
            for entry in todo:
                self.log("待补齐 %s（%s，%d 只）：%s"
                         % (entry.get("resource"), entry.get("name"),
                            len(entry.get("races") or []),
                            "、".join(str(race.get("race_id")) for race in entry["races"])))
            note = ("（没有下载、没有渲染、没有写 manifest）" if not self.args.refresh
                    else "（没有渲染、没有写 manifest；官方资源按 --refresh 刷新过）")
            self.log("%s：%d 只新精灵、%d 份资源待补齐、%d 份可复用、%d 只官方确实没有%s"
                     % ("只读检查完成" if self.args.check_only else "渲染计划已出",
                        len(gap["new"]), len(todo), len(gap["reuse"]), len(gap["absent"]),
                        note))
            self.report["verdict"]["checked"] = True
            return self.save(avatar_sync.EXIT_OK)
        if not todo:
            self.report["verdict"]["checked"] = True
            self.log("检查完成：没有需要补齐的新精灵（复用 %d 份；官方确实没有 %d 只）"
                     % (len(gap["reuse"]), len(gap["absent"])))
            return self.save(avatar_sync.EXIT_OK)
        return self._render_and_merge(sources, manifest, gap)

    # ---------------------------------------------------------- 冷却
    def _cooldown_ok(self):
        if self.args.force or self.args.check_only or self.args.dry_run:
            return True
        cool = avatar_sync.cooldown(self.job_dir, now=self.clock(),
                                   exclude_ids=(self.job_id,))
        if cool.get("warning"):
            self.log("警告：%s" % cool["warning"])
            self.report["warnings"].append(cool["warning"])
        if not cool["active"]:
            return True
        text = ("冷却中：上次任务 %s 开始于 %s，距现在不足 %g 小时；本次跳过"
                "（需要立即检查请加 --force）"
                % (cool.get("last_job") or "未知", _stamp(cool.get("last_started")),
                   cool["hours"]))
        # 「跳过」也要留状态给网页看，但不能算进下一次冷却（否则每开一页就顺延）
        self.state["skipped"] = True
        self.report["verdict"]["checked"] = False
        self.report["warnings"].append(text)
        self.log(text)
        return False

    # ---------------------------------------------------------- 官方资源
    def _load_sources(self):
        """返回 `(sources, None)` 或 `(None, (退出码, 中文原因))`。"""
        refresh = refresh_official(self.cache_dir, online=bool(self.args.refresh), log=self.log)
        self.report["resources"]["refresh"] = refresh["refresh"]
        if refresh.get("error"):
            self.report["resources"]["error"] = refresh["error"]
            self.report["warnings"].append(refresh["error"])
            self.log(refresh["error"])
        if self.sources is not None:            # 测试注入：跳过解析与皮肤表
            return self.sources, None
        try:
            sources = fa.load_sources_cached(self.cache_dir, log=self.log)
        except (peticon.PetIconError, face_map.FaceMapError, OSError, ValueError) as exc:
            cache = avatar_sync.cache_state(self.cache_dir)
            detail = ("；%s" % cache["reason"] if not cache["present"]
                      else "（本地清单 %s）" % cache["versiondata"])
            reason = "读不出来官方资源缓存：%s%s" % (exc, detail)
            if refresh["refresh"] == "online-failed":
                return None, (avatar_sync.EXIT_RESOURCES, reason + "（联网刷新也失败了）")
            return None, (avatar_sync.EXIT_PRECONDITION, reason)
        loader = None
        if self.args.refresh:
            loader = self.fetch or _default_fetch(self.cache_dir)
        attach_skin_index(sources, self.cache_dir, loader=loader, log=self.log)
        return sources, None

    # ---------------------------------------------------------- 计划
    def _plan(self, sources, manifest):
        self.progress("plan")
        self.report["resources"]["manifest_name"] = sources.get("manifest_name")
        self.report["resources"]["skin_table"] = dict(sources.get("skin_table") or {}) or None
        self.report["resources"]["notes"] = list(sources.get("notes") or [])
        before_name = self.report["resources"]["manifest_name_before"]
        name = sources.get("manifest_name")
        # `changed` 只表示「这次联网刷新真的换掉了官方资源」；离线检查永远是 false
        # （离线时缓存清单比 manifest 新也写 false，区别体现在 manifest_name_before/name 上）
        self.report["resources"]["changed"] = bool(
            self.report["resources"]["refresh"] == "online" and before_name and name
            and before_name != name)
        gap = compute_gap(sources, manifest, self.out_dir,
                          render_scale=int(self.args.render_scale), only=self.args.only)
        self.report["verdict"]["new_candidates"] = len(gap["new"])
        self.report["verdict"]["reused"] = len(gap["reuse"])
        self.report["checks"] = list(gap["checks"])
        self.report["targets"] = build_targets(gap, None)
        for row in gap["plan_missing"]:
            text = "%s（%s）：%s" % (row.get("name"), row.get("race_id"), row.get("reason"))
            if text not in self.report["warnings"]:
                self.report["warnings"].append(text)
        self.log("计划 %d 份资源：可复用 %d 份、待处理 %d 份；候选里新精灵 %d 只；"
                 "官方确实没有 %d 只；清单核对 %d 处"
                 % (len(gap["plan"]), len(gap["reuse"]), len(gap["todo"]),
                    len(gap["new"]), len(gap["absent"]), len(gap["checks"])))
        if gap["checks"]:
            reasons = {}
            for item in gap["checks"]:
                reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
            self.log("清单核对明细：%s" % "、".join("%s %d 处" % (key, value)
                                                for key, value in sorted(reasons.items())))
        return gap

    # ---------------------------------------------------------- 渲染 + 合并
    def _render_and_merge(self, sources, manifest, gap):
        todo = gap["todo"]
        self.progress("render", 0, len(todo))
        try:
            section = fa.export_avatars(
                self.out_dir, cache_dir=self.cache_dir, ffdec_dir=self.args.ffdec,
                runner=self.runner, fetch=self.fetch or _default_fetch(self.cache_dir),
                sources=sources, jobs=int(self.args.jobs),
                render_scale=int(self.args.render_scale), preflight=True, force=False,
                only=None, probe=None, log=self.render_log)
        except (fa.AvatarError, ui.AssetError, peticon.PetIconError, face_map.FaceMapError,
                OSError) as exc:
            reason = "渲染失败：%s" % exc
            self.log(reason)
            self.report["verdict"]["checked"] = True
            return self.save(avatar_sync.EXIT_RENDER_FAILED, reason)
        rendered, hard, absent_rows = classify_targets(section, todo)
        self.report["verdict"]["rendered"] = rendered
        self.report["verdict"]["failed"] = len(hard)
        self.report["targets"] = build_targets(gap, section)
        for row in absent_rows:
            text = "官方确实没有头像：%s（%s）——%s" % (row.get("name"), row.get("race_id"),
                                                   row.get("reason"))
            if text not in self.report["warnings"]:
                self.report["warnings"].append(text)
        if len(hard) > int(self.args.max_failed):
            reason = ("%d 份资源渲染失败（允许 %d 份），本次不写 manifest，旧头像照常显示：%s"
                      % (len(hard), int(self.args.max_failed),
                         "；".join(str(item.get("reason")) for item in hard[:3])))
            self.log(reason)
            self.report["verdict"]["checked"] = True
            return self.save(avatar_sync.EXIT_RENDER_FAILED, reason)
        self.progress("merge")
        return self._merge(manifest, section, gap)

    def _merge(self, manifest, section, gap):
        before = self.report["manifest"]["before"] or {}
        try:
            backup = avatar_sync.backup_manifest(self.out_dir)
        except OSError as exc:
            reason = "备份 manifest 失败（%s），本次不写清单" % exc
            self.log(reason)
            return self.save(avatar_sync.EXIT_RENDER_FAILED, reason)
        if backup:
            self.report["manifest"]["backup"] = _display_path(backup, _ROOT)
        try:
            fa.merge_into_manifest(self.out_dir, section)
        except (fa.AvatarError, ui.AssetError, OSError) as exc:
            reason = "写 manifest 失败（旧清单原样保留）：%s" % exc
            self.log(reason)
            return self.save(avatar_sync.EXIT_RENDER_FAILED, reason)
        after, why = avatar_sync.load_manifest(self.out_dir)
        problems = avatar_sync.validate_section(manifest, after)
        if problems:
            restored = True
            try:
                avatar_sync.restore_manifest(self.out_dir, backup)
            except (OSError, FileNotFoundError) as exc:
                restored = False
                problems.append("还原备份也失败了：%s" % exc)
            self.report["manifest"]["restored"] = restored
            self.report["manifest"]["written"] = False
            back, _ = avatar_sync.load_manifest(self.out_dir)
            self.report["manifest"]["after"] = avatar_sync.manifest_summary(back)
            reason = ("新头像清单校验不通过，%s：%s"
                      % ("已还原旧清单" if restored else "还原失败（请手工用备份恢复）",
                         "；".join(problems)))
            self.log(reason)
            self.report["verdict"]["checked"] = True
            return self.save(avatar_sync.EXIT_VALIDATION, reason)
        summary = avatar_sync.manifest_summary(after)
        self.report["manifest"]["written"] = True
        self.report["manifest"]["after"] = summary
        self.report["verdict"]["checked"] = True
        grew = bool((summary or {}).get("index", 0) > (before.get("index") or 0)
                    or (summary or {}).get("files", 0) > (before.get("files") or 0))
        self.report["verdict"]["changed"] = grew
        self.report["verdict"]["official_absent"] = (summary or {}).get("missing") or 0
        self.report["absent"] = avatar_sync.absent_report(after)
        old_superseded = set(avatar_sync.peticon_section(manifest).get("superseded") or {})
        new_superseded = set(avatar_sync.peticon_section(after).get("superseded") or {})
        self.report["verdict"]["superseded_added"] = len(new_superseded - old_superseded)
        self.log("完成：新增 %d 只精灵、补齐 %d 张头像（复用 %d 张）；官方确实没有 %d 只；"
                 "索引 %s → %s、PNG 份数 %s → %s"
                 % (len(gap["new"]), self.report["verdict"]["rendered"],
                    self.report["verdict"]["reused"], self.report["verdict"]["official_absent"],
                    before.get("index"), (summary or {}).get("index"),
                    before.get("files"), (summary or {}).get("files")))
        return self.save(avatar_sync.EXIT_OK)


def main(argv=None, *, fetch=None, runner=None, now=None, log=print, sources=None,
         pid_alive=None):
    """命令行入口。返回退出码（规格 §3.2）；`__main__` 里 `sys.exit(main())`。

    注入点（测试靠它们做到不联网、不起 FFDec、不碰真实 manifest）：
    - `fetch(url) -> bytes`：默认官方缓存下载器；
    - `runner`：默认 `fetch_flash_avatars.FfdecRunner(ffdec_dir)`；
    - `now()`：默认 `time.time`（冷却与报告时间戳）；
    - `sources`：默认从 `--cache` 解析（给了就跳过解析，测试用假 sources）；
    - `pid_alive(pid)`：默认 `aoqi_sim.webjobs.pid_alive`（判锁是否还被持有）。
    """
    args = _parse_args(argv)
    clock = now or time.time
    started = clock()
    job_id = args.job_id or webjobs.new_job_id(clock())
    # 任务 id 一定要**先**校验：状态/日志/报告/锁的路径都用它拼（防目录穿越）
    if not avatar_sync.valid_job_id(job_id):
        sys.stderr.write("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s\n" % job_id)
        return avatar_sync.EXIT_PRECONDITION
    if int(args.render_scale) != int(fa.RENDER_SCALE):
        sys.stderr.write("--render-scale 只能是 %d：换倍数会让已有的 PNG 全部失效"
                         "（规格 §1.3）\n" % fa.RENDER_SCALE)
        return avatar_sync.EXIT_PRECONDITION
    out_dir = os.path.abspath(args.out)
    cache_dir = os.path.abspath(args.cache)
    job_dir = (os.path.abspath(args.job_dir) if args.job_dir
               else os.path.abspath(os.path.join(cache_dir, "avatar-jobs")))
    try:
        os.makedirs(job_dir, exist_ok=True)
    except OSError as exc:
        sys.stderr.write("建任务目录失败（%s）：%s\n" % (job_dir, exc))
        return avatar_sync.EXIT_PRECONDITION
    sink = _LogSink(os.path.join(job_dir, job_id + ".log"), log=log,
                    quiet=bool(args.quiet or args.json))
    job = _Job(args, job_id=job_id, job_dir=job_dir, out_dir=out_dir, cache_dir=cache_dir,
               started=started, clock=clock, sink=sink, fetch=fetch, runner=runner,
               sources=sources, pid_alive=pid_alive)
    if args.only and not (args.check_only or args.dry_run):
        reason = ("--only 只能用于只读诊断：export_avatars(only=…) 返回的 index 只有本次处理的条目，"
                  "直接 merge 会把 1840 条索引缩水（规格 §1.3）。诊断请用 --check-only --only，"
                  "补齐请直接跑完整增量同步。")
        sink(reason)
        return job.save(avatar_sync.EXIT_PRECONDITION, reason)
    sink("==== 头像增量同步 %s 开始（%s） ====" % (job_id, _stamp(started)))
    try:
        avatar_sync.write_state(job_dir, job.state)
    except OSError as exc:
        sink("警告：写任务状态失败（%s），继续" % exc)
    lock = avatar_sync.acquire_lock(job_dir, job_id, pid=os.getpid(), now=started,
                                    pid_alive=pid_alive)
    if not lock["held"]:
        sink("跳过：%s" % lock["reason"])
        code = (avatar_sync.EXIT_PRECONDITION if lock.get("error")
                else avatar_sync.EXIT_LOCKED)
        return job.save(code, lock["reason"])
    if lock.get("took_over"):
        sink(lock["reason"])
        job.report["warnings"].append(lock["reason"])
    try:
        return job.run()
    except Exception as exc:                            # noqa: BLE001 - 未预期异常也要留痕
        reason = "同步头像失败：%s: %s" % (type(exc).__name__, exc)
        sink(reason)
        return job.save(avatar_sync.EXIT_UNEXPECTED, reason)
    finally:
        avatar_sync.release_lock(job_dir, pid=os.getpid())


def _parse_args(argv):
    return _build_parser().parse_args(argv)


if __name__ == "__main__":
    sys.exit(main())
