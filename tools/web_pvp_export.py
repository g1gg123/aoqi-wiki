# -*- coding: utf-8 -*-
"""PVP 战报基准导出的 HTTP 层（/api/pvp-export/*）：线程安全控制器 + 零侵入挂载。

本模块**不修改** aoqi_sim/webserver.py 一行：attach_pvp_export(server, manager)
通过继承包装 server.RequestHandlerClass，只拦 /api/pvp-export 前缀，其余请求
（静态资源、/api/live/*、/api/sim/* 等）原样交回 super().do_GET() / super().do_POST()；
并把 server.server_close() 包一层，关闭服务时自动优雅停止 live 与 watch-dir 后台线程
（不泄漏线程）。

复用关系（禁止重复造轮子）
----------------------------
所有落盘、去重、合并、场景/胜负判定、守阵配对、校准集同步**全部调用**
tools/air_pvp_export.py（Options / BenchmarkStore / LiveSession / import_inputs /
sync_calibration / status_report / finalize_record / validate_explicit_code 等），
本模块只做「HTTP 参数校验 + 线程管理 + 状态聚合 + 摘要素材」，不另写一套业务逻辑。

线程安全
--------
- live 与 watch-dir 各自一个 threading.Event 控制停止：运行中再次 start 抛 HTTP 409
  （中文说明），stop 幂等；
- 基准目录的写入经 _LockedStore 串行（index.json 是「读-改-写」，两个采集线程
  同时 upsert 会互相覆盖）；
- 事件日志用 collections.deque(maxlen=...) 只保留最近若干条，接口一次读一份快照。

安全校验
--------
- record_key 必须匹配 ^[A-Za-z0-9._-]+$ 且不含 ..（防目录穿越）；
- 上传的原始文件体每个与合计都不超过 32 MB；JSON 请求体上限按 base64 膨胀放宽到 48 MB；
- 非法 JSON / 缺必填字段 / 非法 scene / 非法阵型码 / 非法路径一律 HTTP 400 + 中文错误；
- 本地导入路径只接受普通文件且后缀在 air_pvp_export.SUPPORTED_SUFFIXES 里。

接口一览（全部只读本地文件，不上传任何数据）
--------------------------------------------
GET  /api/pvp-export/status
GET  /api/pvp-export/records
GET  /api/pvp-export/records/<record_key>
GET  /api/pvp-export/capture-defenders
POST /api/pvp-export/records/<record_key>/patch
POST /api/pvp-export/live/start | /live/stop
POST /api/pvp-export/import
POST /api/pvp-export/watch/start | /watch/stop
POST /api/pvp-export/sync-calibration
"""
import base64
import binascii
import collections
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools import air_pvp_export as export                       # noqa: E402

API_PREFIX = "/api/pvp-export"
RECORD_KEY_RE = re.compile(r"^[A-Za-z0-9._-]+$")
MAX_UPLOAD_BYTES = 32 * 1024 * 1024          # 上传原始文件体上限（与试用战报上传同口径）
MAX_REQUEST_BYTES = 48 * 1024 * 1024         # 请求体上限：base64 比原文大 1/3，留一点余量
EVENTS_LIMIT = 60                            # 每个采集器保留的最近事件条数
RECORDS_LIMIT_DEFAULT = 200
RECORDS_LIMIT_MAX = 1000
MAX_UPLOAD_FILES = 20                       # 一次上传的文件数上限（与试用回放同口径）
CAPTURE_LIMIT_DEFAULT = 30
CAPTURE_LIMIT_MAX = 200
LIVE_POLL_RANGE = (0.2, 60.0)
WATCH_POLL_RANGE = (0.5, 300.0)
DEFAULT_TITLE = "Air奥奇传说"

WINNER_TEXT = {0: "我方胜", 1: "敌方胜"}
SCENE_QUERY_VALUES = ("all",) + export.CALIBRATION_SCENES + ("unknown",)
READY_QUERY_VALUES = ("all", "ready", "incomplete")

NOTICES = (
    "只读内存扫描：只用 PROCESS_VM_READ 读 Air奥奇传说 的下行帧，不写内存、不注入、不点击、"
    "不发送上行包，游戏一个字节都不会被改。",
    "只存本机：战报与守阵只落在本机 data/pvp_benchmarks/（已在 .gitignore 里整份忽略），"
    "不入库、不外发。",
    "4 条回顾命令 16_6_25 / 16_24_H / 16_6_12 / 16_6_29 尚未实机验证（没有实机样本），"
    "落盘记录一律 protocol_verified=false 并标注「待实机抓包复验」。",
    "已知限制：defender.json 的 records 键在 JSON 里必然是字符串（原消息是整数实例号），"
    "回读时会尽量转回整数，构造样本时按整数键取用。",
)


class PvpExportError(Exception):
    """HTTP 层错误：message 是中文原因，status 是对应状态码（400/404/409/500）。"""

    def __init__(self, message, status=400):
        Exception.__init__(self, message)
        self.status = int(status)


# ---------------------------------------------------------------- 小工具
def _now_iso():
    """当前本地时间（带时区、秒精度），与 air_pvp_export 的 created_at 同格式。"""
    return datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()


def _clock_text():
    """事件行前缀：本机时间 HH:MM:SS。"""
    return time.strftime("%H:%M:%S")


def _as_int(value):
    """尽量转 int；缺失、布尔、非数字返回 None（不把缺失当 0）。"""
    if value is None or isinstance(value, bool) or value == "":
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value == int(value) else None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        try:
            number = float(text)
        except ValueError:
            return None
        return int(number) if number == int(number) else None


def _text(value):
    """尽量转非空字符串；其他返回空串。"""
    return value.strip() if isinstance(value, str) and value.strip() else ""


def _first(query, name, default=None):
    """查询参数取第一个值（parse_qs 的 list）；缺失或空串返回默认值。"""
    values = (query or {}).get(name)
    if isinstance(values, list):
        for value in values:
            if value is None:
                continue
            if isinstance(value, str) and value == "":
                continue
            return value
        return default
    return default if values is None else values


def _bool_of(value, default=False, name="参数"):
    """宽松布尔：true/false、1/0、yes/no、on/off；其他抛 400（不悄悄当成 False）。"""
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    raise PvpExportError("%s 应为布尔值（true/false）：%r" % (name, value), 400)


def _float_of(value, name, default, low, high):
    """数值参数 -> float，并做区间校验；非法抛 400（中文写明范围）。"""
    if value is None or value == "":
        return float(default)
    if isinstance(value, bool):
        raise PvpExportError("%s 应为数字：%r" % (name, value), 400)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise PvpExportError("%s 应为数字：%r" % (name, value), 400)
    if number < low or number > high:
        raise PvpExportError("%s 应在 %s ~ %s 之间：%r" % (name, low, high, value), 400)
    return number


def _int_of(value, name, default, low, high):
    """整型参数 -> int，并做区间校验。"""
    if value is None or value == "":
        return int(default)
    if isinstance(value, bool):
        raise PvpExportError("%s 应为整数：%r" % (name, value), 400)
    number = _as_int(value)
    if number is None:
        raise PvpExportError("%s 应为整数：%r" % (name, value), 400)
    if number < low or number > high:
        raise PvpExportError("%s 应在 %d ~ %d 之间：%r" % (name, low, high, value), 400)
    return number


def _tags_of(body):
    """请求体里的 tags：字符串或字符串列表 -> 去重后的非空字符串列表。"""
    value = (body or {}).get("tags")
    if value is None or value == "":
        return []
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list):
        raise PvpExportError("tags 应为字符串或字符串列表", 400)
    out = []
    for item in items:
        if item is None or item == "":
            continue
        if not isinstance(item, str):
            raise PvpExportError("tags 里的每一项都应为字符串：%r" % (item,), 400)
        text = item.strip()
        if text and text not in out:
            out.append(text)
    return out


def record_key_is_valid(key):
    """record_key 白名单：字母/数字/点/下划线/减号，且不含 ..（防目录穿越）。"""
    text = str(key or "")
    if not text or text in (".", "..") or ".." in text or "/" in text or "\\" in text:
        return False
    return bool(RECORD_KEY_RE.match(text))


def _scene_label(scene):
    return export.SCENE_LABELS.get(scene or "unknown", "未判定")


def _winner_label(winner):
    return WINNER_TEXT.get(winner, "未判定")


def _missing_labels(fields):
    return [export.MISSING_LABELS.get(field, field) for field in (fields or [])]


def _record_row(record):
    """record.json -> 列表/表格用的一行（不含上万字的 action 原文）。"""
    record = record or {}
    opponent = record.get("opponent") if isinstance(record.get("opponent"), dict) else {}
    defender = record.get("defender_summary") if isinstance(record.get("defender_summary"), dict) else {}
    missing = list(record.get("missing_fields") or [])
    source_info = record.get("source_info") if isinstance(record.get("source_info"), dict) else {}
    attacker = record.get("attacker_summary") if isinstance(record.get("attacker_summary"), dict) else {}
    return {
        "record_key": record.get("record_key"),
        "battle_id": record.get("battle_id"),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "update_count": record.get("update_count"),
        "scene": record.get("scene"),
        "scene_label": _scene_label(record.get("scene")),
        "scene_source": record.get("scene_source"),
        "scene_confidence": record.get("scene_confidence"),
        "winner": record.get("winner"),
        "winner_label": _winner_label(record.get("winner")),
        "winner_source": record.get("winner_source"),
        "opponent": {"uid": opponent.get("uid"), "name": opponent.get("name"),
                     "player_name": opponent.get("player_name"),
                     "matched": bool(opponent.get("matched"))},
        "opponent_name": opponent.get("player_name") or opponent.get("name") or "",
        "player_name": attacker.get("player_name") or "",
        "defender": {"matched": bool(defender), "uid": defender.get("uid"),
                     "name": defender.get("name"), "source": defender.get("source"),
                     "defense_buff": defender.get("defense_buff"),
                     "records": defender.get("records"),
                     "formation_id": defender.get("formation_id"),
                     "hero_skill": defender.get("hero_skill")},
        "attacker_formation_code": record.get("attacker_formation_code"),
        "attacker_formation_code_present": record.get("attacker_formation_code") is not None,
        "attacker_formation_source": record.get("attacker_formation_source"),
        "calibration_ready": bool(record.get("calibration_ready")),
        "missing_fields": missing,
        "missing_labels": _missing_labels(missing),
        "missing_notes": list(record.get("missing_notes") or []),
        "source_kind": source_info.get("kind"),
        "command": source_info.get("command"),
        "protocol_verified": source_info.get("protocol_verified"),
        "tags": list(record.get("tags") or []),
        "notes": list(record.get("notes") or []),
        "calibration_sync": record.get("calibration_sync"),
    }


class _LockedStore(object):
    """把 BenchmarkStore 的写入串行化（读操作直接转发）。

    同一进程里 live 与 watch-dir 可能同时入库，而 index.json 是「读 -> 改 -> 写」：
    不串行会互相覆盖索引（记录文件本身有原子写保护）。

    **E5（2026-12-07）：进程内锁之外还要跨进程锁。** CLI 的 `air_pvp_export live` 与这个 web
    服务会同时往同一个基准目录写，`self._lock` 只在本进程内有效。这里在进程内锁里再包一层
    `export._file_lock(<benchmark_dir>/index.json)`（Windows `msvcrt.locking` / POSIX `flock`，
    同进程可重入），把「读-改-写」整段互斥掉；`BenchmarkStore.update_index` 自己也加锁，
    两层是幂等的（同一路径可重入，不会自己锁死）。
    """

    def __init__(self, store, lock):
        self._store = store
        self._lock = lock

    def __getattr__(self, name):
        return getattr(self._store, name)

    def _cross_process_lock(self):
        """跨进程锁（E5）：锁文件与 index.json 同级（目录由 `_FileLock` 自己建）。"""
        path = getattr(self._store, "index_path", None)
        if path is None:
            return _null_context()
        return export._file_lock(str(path))

    def write(self, record, inspection, defender):
        with self._lock:
            with self._cross_process_lock():
                return self._store.write(record, inspection, defender)

    def upsert(self, record, inspection, defender):
        with self._lock:
            with self._cross_process_lock():
                return self._store.upsert(record, inspection, defender)

    def update_index(self, record):
        with self._lock:
            with self._cross_process_lock():
                return self._store.update_index(record)


def _null_context():
    """空上下文（store 没有 index_path 时的兜底）。"""
    import contextlib
    return contextlib.nullcontext()


# ---------------------------------------------------------------- 控制器
class PvpExportManager(object):
    """PVP 战报基准导出的服务控制器：状态聚合 + 线程管理 + 参数校验。

    所有路径都在构造时固定下来（测试全部传 tmp_path）：

    - benchmark_dir：基准目录（默认 <程序目录>/data/pvp_benchmarks）；
    - calibration_dir：校准集目录（默认 <程序目录>/data/pvp_calibration）；
    - capture_dir：**已经带 capture 后缀**的抓包目录（<capture_dir>/capture）；
    - roster_path：背包 JSON（<roster_dir>/output/roster.json）。
    """

    def __init__(self, benchmark_dir=None, calibration_dir=None, capture_dir=None,
                 roster_path=None, collector_factory=None, viewer_live_probe=None,
                 max_body_bytes=MAX_REQUEST_BYTES, events_limit=EVENTS_LIMIT):
        self.benchmark_dir = os.path.abspath(benchmark_dir or os.path.join(
            ROOT, "data", "pvp_benchmarks"))
        self.calibration_dir = os.path.abspath(calibration_dir or os.path.join(
            ROOT, "data", "pvp_calibration"))
        self.capture_dir = os.path.abspath(capture_dir or os.path.join(ROOT, "capture"))
        self.roster_path = os.path.abspath(roster_path or os.path.join(
            ROOT, "output", "roster.json"))
        self.max_body_bytes = int(max_body_bytes)
        self.collector_factory = collector_factory
        self.viewer_live_probe = viewer_live_probe

        self._store = export.BenchmarkStore(self.benchmark_dir)
        self._lock = threading.RLock()          # 状态与事件（可重入：start 内部会记事件）
        self._write_lock = threading.RLock()    # 基准目录写入（index.json 读改写）
        self._locked_store = _LockedStore(self._store, self._write_lock)
        self._shutdown = False

        # —— live ——
        self._live_thread = None
        self._live_stop = None
        self._live_collector = None
        self._live_session = None
        self._live_pool = None
        self._live_info = {}
        self._live_pid = None
        self._live_title = None
        self._live_started_at = None
        self._live_stopped_at = None
        self._live_last_scan_at = None
        self._live_last_error = None
        self._live_rounds = 0
        self._live_events = collections.deque(maxlen=max(1, int(events_limit)))

        # —— watch-dir ——
        self._watch_thread = None
        self._watch_stop = None
        self._watch_info = {}
        self._watch_pool = None
        self._watch_started_at = None
        self._watch_stopped_at = None
        self._watch_last_scan_at = None
        self._watch_last_error = None
        self._watch_rounds = 0
        self._watch_seen = {}
        self._watch_attempts = {}
        self._watch_processed = 0
        self._watch_exported = 0
        self._watch_duplicate = 0
        self._watch_ready = 0
        self._watch_failed = 0
        self._watch_events = collections.deque(maxlen=max(1, int(events_limit)))

    # ------------------------------------------------------------ 生命周期
    def shutdown(self):
        """优雅停止两个后台线程（幂等，server.server_close() 会调用）。"""
        self._shutdown = True
        result = {}
        try:
            result["live"] = self.stop_live()
        except Exception as exc:                       # noqa: BLE001 - 关闭不能卡住
            result["live_error"] = str(exc)
        try:
            result["watch"] = self.stop_watch()
        except Exception as exc:                       # noqa: BLE001
            result["watch_error"] = str(exc)
        return result

    def _live_alive(self):
        thread = self._live_thread
        return bool(thread is not None and thread.is_alive())

    def _watch_alive(self):
        thread = self._watch_thread
        return bool(thread is not None and thread.is_alive())

    # ------------------------------------------------------------ 事件 / 探针
    def _push_event(self, events, text):
        """往环形日志里记一条（带 HH:MM:SS 前缀）。"""
        text = str(text or "").strip()
        if not text:
            return
        line = "%s %s" % (_clock_text(), text)
        with self._lock:
            events.append(line)

    def _live_log(self, line):
        self._push_event(self._live_events, line)

    def _watch_log(self, line):
        self._push_event(self._watch_events, line)

    def _set_live_error(self, text):
        with self._lock:
            self._live_last_error = str(text)
        self._push_event(self._live_events, "错误：%s" % text)

    def _set_watch_error(self, text):
        with self._lock:
            self._watch_last_error = str(text)
        self._push_event(self._watch_events, "错误：%s" % text)

    def _viewer_live(self):
        """查看器 /api/live 采集器状态（由 attach_pvp_export 注入探针）。"""
        probe = self.viewer_live_probe
        if not callable(probe):
            return {"available": False, "running": False,
                    "note": "没有挂载查看器 /api/live 采集器探针，无法判断它是否在运行"}
        try:
            data = probe() or {}
        except Exception as exc:                       # noqa: BLE001 - 只读探测失败不影响本页
            return {"available": False, "running": False, "note": "读取 /api/live 状态失败：%s" % exc}
        if not isinstance(data, dict):
            data = {"running": bool(data)}
        out = {"available": True, "running": bool(data.get("running"))}
        out.update(dict((key, value) for key, value in data.items() if key != "running"))
        # 如实说明：两边都是只读内存采集，互不锁进程（同一批下行帧会各收一遍）
        out["concurrency_note"] = ("两者都是只读内存采集（PROCESS_VM_READ），互不锁进程："
                                   "可以同时开，只是同一批下行帧会被各收一遍。")
        return out

    # ------------------------------------------------------------ 请求参数
    def _require_key(self, key):
        text = str(key or "").strip()
        if not text:
            raise PvpExportError("缺少记录键（record_key）", 400)
        if not record_key_is_valid(text):
            raise PvpExportError(
                "记录键不合法（只允许字母、数字、点、下划线、减号，且不能含 .. 或路径分隔符）：%r"
                % (key,), 400)
        return text

    def _scene_of(self, body, name="scene", default="auto"):
        """场景参数：auto / arena / legend / rank（导入与采集的口径）。"""
        value = (body or {}).get(name)
        text = _text(value)
        if not text:
            return default
        if text not in export.SCENE_CHOICES:
            raise PvpExportError("%s 只能是 %s：%r"
                                 % (name, "、".join(export.SCENE_CHOICES), text), 400)
        return text

    def _check_code(self, text):
        """阵型码严格校验（formation_code.decode）；错误文案去掉 CLI 的 --code 前缀。"""
        try:
            return export.validate_explicit_code(text)
        except export.ExportError as exc:
            message = str(exc).replace("--code 不是合法阵型代码", "阵型码不是合法代码")
            raise PvpExportError(message, 400)

    def _code_of(self, body, name="code"):
        """我方阵型码：非空时先经 formation_code.decode 严格校验（非法 400）。"""
        text = _text((body or {}).get(name))
        if not text:
            return None
        self._check_code(text)
        return text

    def _options(self, scene="auto", code=None, tags=None, sync_calibration=False,
                 use_capture_fallback=True, defender_json=None):
        """一组采集/导入参数 -> export.Options（路径全部是本管理器的绝对路径）。"""
        return export.Options(
            out_dir=self.benchmark_dir,
            capture_dir=self.capture_dir,
            use_capture_fallback=bool(use_capture_fallback),
            roster_path=self.roster_path,
            code=code,
            scene=scene or "auto",
            tags=["web"] + list(tags or []),
            sync_calibration=bool(sync_calibration),
            calibration_dir=self.calibration_dir,
            defender_json=defender_json,
        )

    # ------------------------------------------------------------ GET /status
    def status(self):
        """GET /api/pvp-export/status：路径、统计摘要、两个采集器状态与诚实说明。"""
        report = export.status_report(self.benchmark_dir)
        stats = report.get("stats") or {}
        missing = stats.get("missing") or {}
        summary = {
            "total": stats.get("total", 0),
            "by_scene": dict(stats.get("by_scene") or {}),
            "by_scene_labels": dict(
                (key, _scene_label(key)) for key in (stats.get("by_scene") or {})),
            "calibration_ready": stats.get("calibration_ready", 0),
            "calibration_blocked": stats.get("calibration_blocked", 0),
            "missing": dict(missing),
            "missing_labels": dict(
                (export.MISSING_LABELS.get(field, field), count)
                for field, count in missing.items()),
            "by_source": dict(stats.get("by_source") or {}),
            "by_scene_confidence": dict(stats.get("by_scene_confidence") or {}),
            "exists": bool(report.get("exists")),
            "index_present": bool(report.get("index_present")),
            "index_stale": bool(report.get("index_stale")),
            "recent": list(report.get("recent") or [])[:8],
            "warnings": list(report.get("warnings") or []),
        }
        viewer = self._viewer_live()
        return {
            "benchmark_dir": self.benchmark_dir,
            "calibration_dir": self.calibration_dir,
            "capture_dir": self.capture_dir,
            "roster_path": self.roster_path,
            "index_path": os.path.join(self.benchmark_dir, "index.json"),
            "summary": summary,
            "live": self.live_state(),
            "watch": self.watch_state(),
            "viewer_live_running": bool(viewer.get("running")),
            "viewer_live": viewer,
            "notices": list(NOTICES),
            "limits": {
                "max_upload_bytes": MAX_UPLOAD_BYTES,
                "records_limit_default": RECORDS_LIMIT_DEFAULT,
                "records_limit_max": RECORDS_LIMIT_MAX,
                "live_poll": list(LIVE_POLL_RANGE),
                "watch_poll": list(WATCH_POLL_RANGE),
                "capture_limit_default": CAPTURE_LIMIT_DEFAULT,
            },
            "generated_at": _now_iso(),
        }

    # ------------------------------------------------------------ GET /records
    def records(self, query=None):
        """GET /api/pvp-export/records：筛选 + 时间倒序 + 总数。"""
        scene = _text(_first(query, "scene", "all")) or "all"
        if scene not in SCENE_QUERY_VALUES:
            raise PvpExportError("scene 只能是 %s：%r" % ("、".join(SCENE_QUERY_VALUES), scene), 400)
        ready = _text(_first(query, "ready", "all")) or "all"
        if ready not in READY_QUERY_VALUES:
            raise PvpExportError("ready 只能是 %s：%r" % ("、".join(READY_QUERY_VALUES), ready), 400)
        keyword = _text(_first(query, "q", ""))
        limit = _int_of(_first(query, "limit"), "limit", RECORDS_LIMIT_DEFAULT,
                        1, RECORDS_LIMIT_MAX)
        needle = keyword.lower()
        matched = []
        for record in self._store.list_records():
            row = _record_row(record)
            if scene != "all":
                value = row.get("scene") if row.get("scene") in export.CALIBRATION_SCENES \
                    else "unknown"
                if value != scene:
                    continue
            if ready == "ready" and not row.get("calibration_ready"):
                continue
            if ready == "incomplete" and row.get("calibration_ready"):
                continue
            if needle:
                haystack = [row.get("record_key"), row.get("battle_id"), row.get("opponent_name"),
                            row.get("player_name"), (row.get("defender") or {}).get("name"),
                            row.get("command")]
                if not any(needle in str(item).lower() for item in haystack
                           if item not in (None, "")):
                    continue
            matched.append(row)
        matched.sort(key=lambda item: (str(item.get("created_at") or ""),
                                       str(item.get("record_key") or "")), reverse=True)
        rows = matched[:limit]
        return {
            "benchmark_dir": self.benchmark_dir,
            "filters": {"scene": scene, "ready": ready, "q": keyword, "limit": limit},
            "total": len(matched),
            "shown": len(rows),
            "records": rows,
        }

    # ------------------------------------------------------------ GET /records/<key>
    def record_detail(self, key, query=None):
        """GET /api/pvp-export/records/<record_key>：记录 + 守阵 + 战报摘要。"""
        key = self._require_key(key)
        record = self._store.read_record(key)
        if record is None:
            raise PvpExportError("找不到这条基准记录：%s（可能还没导入，或目录已被清理）" % key, 404)
        include = _bool_of(_first(query, "include_inspection"), False, "include_inspection")
        summary, inspection = self._inspection_summary(key, record)
        payload = {
            "record_key": key,
            "record": record,
            "defender": self._store.read_defender(key),
            "battle_summary": summary,
            "attacker_summary": record.get("attacker_summary"),
            "defender_summary": record.get("defender_summary"),
            "record_dir": str(self._store.battle_dir(key)),
            "links": {
                "viewer_replay": None,
                "note": ("查看器没有直接打开 battle-inspection.json 的重放路由；本页用 "
                         "battle_summary 给出回合/行动/参战单位概览，完整文件可加 "
                         "?include_inspection=1 取回。"),
            },
        }
        if include:
            payload["inspection"] = inspection
        return payload

    def _inspection_summary(self, key, record):
        """battle-inspection.json -> 精简概览（不把数 MB 的 raw 塞给页面）。"""
        path = self._store.inspection_path(key)
        stored = record.get("battle_summary") if isinstance(record.get("battle_summary"), dict) else {}
        attacker = record.get("attacker_summary") if isinstance(record.get("attacker_summary"), dict) else {}
        fallback = {
            "available": False,
            "path": "battle-inspection.json",
            "size_bytes": None,
            "rounds": None,
            "round_count": None,
            "player_rounds": None,
            "actions": stored.get("actions"),
            "fighters": stored.get("fighters"),
            "action_counts": stored.get("action_counts") or {},
            "units": list(attacker.get("fighters") or []),
            "unit_total": len(attacker.get("fighters") or []),
            "action_preview": [],
            "action_preview_total": 0,
            "protocol_status": record.get("protocol_status"),
            "reported_winner": record.get("reported_winner"),
            "judgment_dimensions": None,
            "unknown_report_units": [],
            "warnings": [],
            "note": "没有 battle-inspection.json（或读不出来），只显示 record.json 里已统计的计数。",
        }
        if not path.is_file():
            return fallback, None
        try:
            size = path.stat().st_size
        except OSError:
            size = None
        try:
            with open(str(path), encoding="utf-8-sig") as stream:
                data = json.load(stream)
        except (OSError, ValueError) as exc:
            fallback["size_bytes"] = size
            fallback["note"] = "battle-inspection.json 读取失败：%s" % exc
            return fallback, None
        if not isinstance(data, dict):
            fallback["size_bytes"] = size
            fallback["note"] = "battle-inspection.json 不是 JSON 对象，只显示 record.json 的计数。"
            return fallback, data
        battles = [item for item in (data.get("battles") or []) if isinstance(item, dict)]
        battle = battles[0] if battles else {}
        actions = [item for item in (battle.get("actions") or []) if isinstance(item, dict)]
        fighters = [item for item in (battle.get("fighters") or []) if isinstance(item, dict)]
        rounds = []
        player_rounds = []
        for action in actions:
            number = _as_int(action.get("reported_round_number"))
            if number is not None:
                rounds.append(number)
            number = _as_int(action.get("reported_player_round_number"))
            if number is not None:
                player_rounds.append(number)
        units = []
        for fighter in fighters[:40]:
            position = fighter.get("position") if isinstance(fighter.get("position"), dict) else {}
            units.append({
                "fighter_id": _as_int(fighter.get("fighter_id")),
                "race_id": _as_int(fighter.get("race_id")),
                "name": _text(fighter.get("name")),
                "team_id": _as_int(fighter.get("team_id")),
                "player_name": _text(fighter.get("player_name")),
                "slot": export.slot_from_xy(position.get("x"), position.get("y")),
                "hp": fighter.get("hp"),
                "max_hp": fighter.get("max_hp"),
                "vigour": fighter.get("vigour"),
            })
        preview = []
        for action in actions[:40]:
            source = action.get("source") if isinstance(action.get("source"), dict) else {}
            preview.append({
                "index": _as_int(action.get("index")),
                "kind": action.get("kind"),
                "team_id": _as_int(source.get("team_id")),
                "fighter_id": _as_int(source.get("fighter_id")),
                "player_name": _text(source.get("player_name")),
                "skill_id": _as_int(action.get("skill_id")),
                "round": _as_int(action.get("reported_round_number")),
                "player_round": _as_int(action.get("reported_player_round_number")),
                "targets": len(action.get("targets") or []),
            })
        summary = dict(fallback)
        summary.update({
            "available": True,
            "size_bytes": size,
            "status": data.get("status"),
            "command": data.get("command") or battle.get("command"),
            "battle_id": data.get("battle_id") if data.get("battle_id") is not None
            else battle.get("battle_id"),
            "protocol_status": battle.get("protocol_status") or fallback.get("protocol_status"),
            "rounds": max(rounds) if rounds else None,
            "round_count": len(set(rounds)) if rounds else None,
            "player_rounds": max(player_rounds) if player_rounds else None,
            "actions": len(actions) if actions else stored.get("actions"),
            "fighters": len(fighters) if fighters else stored.get("fighters"),
            "action_counts": battle.get("action_counts") or stored.get("action_counts") or {},
            "units": units,
            "unit_total": len(fighters),
            "action_preview": preview,
            "action_preview_total": len(actions),
            "reported_winner": battle.get("reported_winner"),
            "judgment_dimensions": battle.get("judgment_dimensions"),
            "unknown_report_units": list(battle.get("unknown_report_units") or [])[:12],
            "warnings": list(data.get("warnings") or [])[:12],
            "note": "只提炼计数、参战单位与行动概览；完整文件用 ?include_inspection=1 取回。",
        })
        return summary, data

    # ------------------------------------------------------------ POST patch
    def patch_record(self, key, body):
        """POST /api/pvp-export/records/<record_key>/patch：人工补录并重算就绪状态。"""
        key = self._require_key(key)
        if body is None:
            body = {}
        if not isinstance(body, dict):
            raise PvpExportError("请求体应为 JSON 对象", 400)
        with self._write_lock:
            record = self._store.read_record(key)
            if record is None:
                raise PvpExportError("找不到这条基准记录：%s（可能还没导入，或目录已被清理）" % key,
                                     404)
            defender = self._store.read_defender(key)
            changes = []
            # —— 场景 ——
            if "scene" in body:
                value = body.get("scene")
                if value is None or value == "":
                    record["scene"] = None
                    record["scene_source"] = "manual"
                    record["scene_confidence"] = "unknown"
                    record["scene_note"] = "人工清空（web 补录）"
                    changes.append("清空场景")
                else:
                    if not isinstance(value, str) or value not in export.CALIBRATION_SCENES:
                        raise PvpExportError(
                            "scene 只能是 %s 或 null：%r"
                            % ("、".join(export.CALIBRATION_SCENES), value), 400)
                    record["scene"] = value
                    record["scene_source"] = "manual"
                    record["scene_confidence"] = "explicit"
                    record["scene_note"] = "人工补录（web）：explicit %s" % value
                    changes.append("场景=%s" % _scene_label(value))
            # —— 胜负 ——
            if "actual_winner" in body:
                value = body.get("actual_winner")
                if value is None or value == "":
                    record["actual_winner"] = None
                    record["winner"] = None
                    record["winner_source"] = "manual"
                    changes.append("清空胜负")
                else:
                    number = _as_int(value)
                    if isinstance(value, bool) or number not in (0, 1):
                        raise PvpExportError(
                            "actual_winner 只能是 0（我方胜）/ 1（敌方胜）或 null：%r"
                            % (value,), 400)
                    record["actual_winner"] = number
                    record["winner"] = number
                    record["winner_source"] = "manual"
                    changes.append("胜负=%s" % _winner_label(number))
            # —— 我方阵型码 ——
            if "attacker_formation_code" in body:
                value = body.get("attacker_formation_code")
                text = _text(value)
                if not text:
                    record["attacker_formation_code"] = None
                    record["attacker_formation_source"] = "manual"
                    record["attacker_formation_self_check"] = None
                    record["attacker_formation_note"] = "人工清空（web 补录）"
                    changes.append("清空阵型码")
                else:
                    decoded = self._check_code(text)
                    record["attacker_formation_code"] = text
                    record["attacker_formation_source"] = "manual"
                    record["attacker_formation_self_check"] = export.formation_self_check(
                        text, decoded)
                    record["attacker_formation_note"] = "人工补录（web）：formation_code.decode 通过"
                    changes.append("阵型码=%s..." % text[:12])
            # —— 守阵（直接给对象）：先解析守阵，下面 defense_buff 才作用在新守阵上 ——
            payload = body.get("defender")
            if payload not in (None, "", {}):
                if not isinstance(payload, dict):
                    raise PvpExportError(
                        "defender 应为守阵对象（{uid, name, cf, cl/records} 或 arena 守阵条目）", 400)
                try:
                    defender = export.defender_from_entry(payload, source="manual")
                except Exception as exc:               # noqa: BLE001 - 单条坏守阵按 400
                    raise PvpExportError("守阵无法归一（%s：%s）"
                                         % (type(exc).__name__, exc), 400)
                changes.append("守阵=%s" % (defender.get("name") or defender.get("uid")))
            # —— 从 capture/ 关联历史守阵（同样要排在 defense_buff 之前） ——
            uid = _as_int(body.get("capture_defender_uid"))
            name = _text(body.get("capture_defender_name"))
            if body.get("capture_defender_uid") not in (None, "") and uid is None:
                raise PvpExportError("capture_defender_uid 应为整数：%r"
                                     % (body.get("capture_defender_uid"),), 400)
            if uid is not None or name:
                defender = self._capture_defender(uid, name)
                changes.append("关联 capture 守阵=%s"
                               % (defender.get("name") or defender.get("uid")))
            # —— 防御之力（排位才有；单次 PATCH 里可以跟守阵一起给） ——
            if "defense_buff" in body:
                value = body.get("defense_buff")
                if value is None or value == "":
                    if defender is not None and "defense_buff" in defender:
                        defender.pop("defense_buff", None)
                        changes.append("清空防御之力")
                else:
                    number = _as_int(value)
                    if isinstance(value, bool) or number is None or not (1 <= number <= 9999):
                        raise PvpExportError(
                            "defense_buff 应为 null 或 1~9999 的整数：%r" % (value,), 400)
                    if defender is None:
                        raise PvpExportError(
                            "这条记录还没有守阵，先补录/关联守阵再设置防御之力", 400)
                    defender["defense_buff"] = number
                    changes.append("防御之力=%d" % number)
            # —— 备注 / 标签 ——
            if "notes" in body:
                value = body.get("notes")
                items = [value] if isinstance(value, str) else value
                if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
                    raise PvpExportError("notes 应为字符串或字符串列表", 400)
                notes = list(record.get("notes") or [])
                added = 0
                for item in items:
                    text = item.strip()
                    if text and text not in notes:
                        notes.append(text)
                        added += 1
                record["notes"] = notes
                changes.append("备注 +%d" % added)
            if "tags" in body:
                tags = ["air-pvp-export"]
                for tag in _tags_of({"tags": body.get("tags")}):
                    if tag not in tags:
                        tags.append(tag)
                record["tags"] = tags
                changes.append("标签=%d 个" % len(tags))
            if not changes:
                detail = self.record_detail(key)
                detail["patch"] = {"changed": [], "note": "请求里没有需要修改的字段"}
                return detail
            record["updated_at"] = _now_iso()
            record["update_count"] = (_as_int(record.get("update_count")) or 0) + 1
            export.finalize_record(record, defender)
            self._store.write(record, None, defender)
        detail = self.record_detail(key)
        detail["patch"] = {"changed": changes, "updated_at": record.get("updated_at"),
                           "calibration_ready": bool(record.get("calibration_ready")),
                           "missing_fields": list(record.get("missing_fields") or [])}
        return detail

    def _capture_data(self):
        """读 capture/（arena 模块的 7 任务口径）；不可用抛 400/500。"""
        try:
            from aoqi_sim import arena
        except Exception as exc:                       # noqa: BLE001
            raise PvpExportError("守阵库模块不可用（aoqi_sim.arena）：%s" % exc, 500)
        try:
            return arena.load(self.capture_dir)
        except Exception as exc:                       # noqa: BLE001
            raise PvpExportError("读取 capture/ 失败：%s：%s"
                                 % (type(exc).__name__, exc), 500)

    def _capture_matches(self, uid=None, name=None):
        """在 capture 的守阵库里按 uid（优先）或玩家名精确匹配 -> [(task, item)]。"""
        data = self._capture_data()
        matches = []
        for task in data.get("tasks") or []:
            for item in task.get("defends") or []:
                if not isinstance(item, dict):
                    continue
                item_uid = _as_int(item.get("uid"))
                if uid is not None:
                    if item_uid == uid:
                        matches.append((task, item))
                elif name and _text(item.get("name")) == name:
                    matches.append((task, item))
        return matches

    def _capture_defender(self, uid=None, name=None):
        """capture 里的一条守阵 -> 归一后的 defender（排位补防御之力）。"""
        if uid is None and not name:
            raise PvpExportError("需要 capture_defender_uid 或 capture_defender_name", 400)
        matches = self._capture_matches(uid=uid, name=name)
        if not matches:
            raise PvpExportError(
                "capture/ 里没有找到匹配的守阵（uid=%r，玩家名=%r）；"
                "先在「更新数据 -> 抓取守阵」里采到它" % (uid, name), 400)
        if len(matches) > 1 and uid is None:
            labels = []
            for task, item in matches[:6]:
                labels.append("%s（%s）" % (_text(item.get("name")) or "—",
                                           task.get("name") or task.get("key")))
            raise PvpExportError("按玩家名匹配到 %d 条守阵，请改用 uid 精确关联：%s"
                                 % (len(matches), "；".join(labels)), 400)
        task, item = matches[0]
        try:
            defender = export.defender_from_entry(
                item, source="capture:%s" % (task.get("key") or "?"))
        except Exception as exc:                       # noqa: BLE001
            raise PvpExportError("capture 守阵无法归一（%s：%s）"
                                 % (type(exc).__name__, exc), 400)
        if task.get("kind") == "paiwei":
            buff = _as_int(item.get("buff_id"))
            if buff is not None and 1 <= buff <= 9999:
                defender["defense_buff"] = buff
        return defender

    # ------------------------------------------------------------ GET capture-defenders
    def capture_defenders(self, query=None):
        """GET /api/pvp-export/capture-defenders：可关联的历史守阵候选。"""
        keyword = _text(_first(query, "q", ""))
        limit = _int_of(_first(query, "limit"), "limit", CAPTURE_LIMIT_DEFAULT,
                        1, CAPTURE_LIMIT_MAX)
        data = self._capture_data()
        needle = keyword.lower()
        rows = []
        for task in data.get("tasks") or []:
            kind = task.get("kind")
            for item in task.get("defends") or []:
                if not isinstance(item, dict):
                    continue
                uid = _as_int(item.get("uid"))
                name = _text(item.get("name"))
                haystack = "%s %s" % (uid if uid is not None else "", name)
                if needle and needle not in haystack.lower():
                    continue
                formation = item.get("formation") if isinstance(item.get("formation"), dict) else {}
                power = _as_int(formation.get("zdl"))
                if power is None:
                    power = _as_int(item.get("power"))
                row = {
                    "uid": uid,
                    "name": name,
                    "scene": task.get("scene"),
                    "task": task.get("key"),
                    "task_name": task.get("name"),
                    "kind": kind,
                    "power": power,
                    "pet_count": len(item.get("pets") or []),
                    "rank": _as_int(item.get("rank")),
                    "file": item.get("file"),
                }
                if kind == "paiwei":
                    row["defense_buff"] = _as_int(item.get("buff_id"))
                rows.append(row)
        return {
            "capture_dir": self.capture_dir,
            "q": keyword,
            "limit": limit,
            "total": len(rows),
            "shown": len(rows[:limit]),
            "items": rows[:limit],
            "warnings": list(data.get("warnings") or [])[:10],
            "note": ("只读列出 capture/ 里已抓到的守阵，供人工补录时按 uid 关联；"
                     "排位守阵的防御之力来自 16_6_2 消息顶层的 bi。"),
        }

    # ------------------------------------------------------------ POST import
    def _decode_upload(self, item, index):
        """一条上传（{name, content_base64|content_text}） -> (原文件名, bytes)。"""
        if not isinstance(item, dict):
            raise PvpExportError("files[%d] 应为对象（{name, content_base64}）" % index, 400)
        name = _text(item.get("name")) or _text(item.get("filename")) or "upload-%d" % index
        suffix = os.path.splitext(name)[1].lower()
        if suffix not in export.SUPPORTED_SUFFIXES:
            raise PvpExportError(
                "文件 %r 的扩展名不支持（允许 %s）"
                % (name, "、".join(export.SUPPORTED_SUFFIXES)), 400)
        encoded = item.get("content_base64")
        if encoded is not None:
            if not isinstance(encoded, str):
                raise PvpExportError("文件 %r 的 content_base64 应为字符串" % name, 400)
            text = encoded.strip()
            if text.startswith("data:") and "," in text:
                text = text.split(",", 1)[1]
            if len(text) > MAX_UPLOAD_BYTES * 2:
                raise PvpExportError("文件 %r 超过上传上限 32 MB" % name, 400)
            try:
                content = base64.b64decode(text.encode("ascii"), validate=True)
            except (binascii.Error, ValueError, UnicodeEncodeError):
                raise PvpExportError("文件 %r 的 base64 内容不合法" % name, 400)
        elif item.get("content_text") is not None:
            text = item.get("content_text")
            if not isinstance(text, str):
                raise PvpExportError("文件 %r 的 content_text 应为字符串" % name, 400)
            content = text.encode("utf-8")
        else:
            raise PvpExportError("文件 %r 缺少 content_base64 / content_text" % name, 400)
        if len(content) > MAX_UPLOAD_BYTES:
            raise PvpExportError("文件 %r 为 %.1f MB，超过上限 32 MB"
                                 % (name, len(content) / 1048576.0), 400)
        return name, content

    @staticmethod
    def _safe_upload_name(name, index):
        """上传名 -> 落盘安全名（只留字母数字与 ._-；重名由调用方按序号建子目录避免）。"""
        base = os.path.basename(str(name or "").replace("\\", "/"))
        cleaned = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in base)
        if not cleaned or cleaned in (".", ".."):
            cleaned = "upload-%d.json" % index
        stem, suffix = os.path.splitext(cleaned)
        if len(stem) > 60:                     # Windows 路径上限：长名字只截主干、保留后缀
            cleaned = stem[:60] + suffix
        return cleaned

    def import_files(self, body):
        """POST /api/pvp-export/import：上传文件 / 本地路径 -> 基准库。"""
        if body is None:
            body = {}
        if not isinstance(body, dict):
            raise PvpExportError("请求体应为 JSON 对象", 400)
        uploads = []
        items = body.get("files")
        if items is not None:
            if not isinstance(items, list):
                raise PvpExportError("files 应为上传文件对象列表", 400)
            for index, item in enumerate(items):
                uploads.append(self._decode_upload(item, index))
        if body.get("content_base64") is not None or body.get("content_text") is not None:
            single = {"name": body.get("filename") or body.get("name")}
            if body.get("content_base64") is not None:
                single["content_base64"] = body.get("content_base64")
            else:
                single["content_text"] = body.get("content_text")
            uploads.append(self._decode_upload(single, len(uploads)))
        local_path = _text(body.get("local_path"))
        if not uploads and not local_path:
            raise PvpExportError(
                "没有可导入的内容：请给 files / content_base64 / content_text / local_path", 400)
        scene = self._scene_of(body)
        code = self._code_of(body)
        sync_calibration = _bool_of(body.get("sync_calibration"), False, "sync_calibration")
        use_capture_fallback = _bool_of(body.get("use_capture_fallback"), True,
                                        "use_capture_fallback")
        tags = _tags_of(body)

        paths = []
        if local_path:
            path = os.path.abspath(local_path)
            if not os.path.isfile(path):
                raise PvpExportError("本地路径不是普通文件或不存在：%s" % local_path, 400)
            suffix = os.path.splitext(path)[1].lower()
            if suffix not in export.SUPPORTED_SUFFIXES:
                raise PvpExportError(
                    "本地文件扩展名不支持（允许 %s）：%s"
                    % ("、".join(export.SUPPORTED_SUFFIXES), path), 400)
            paths.append(path)
        if len(uploads) > MAX_UPLOAD_FILES:
            raise PvpExportError("一次最多上传 %d 个文件（这次给了 %d 个）；"
                                 "可以分批导入或直接填本地路径" % (MAX_UPLOAD_FILES, len(uploads)), 400)
        if uploads:
            total = sum(len(content) for _name, content in uploads)
            if total > MAX_UPLOAD_BYTES:
                raise PvpExportError("上传内容合计 %.1f MB，超过上限 32 MB"
                                     % (total / 1048576.0), 400)

        tmpdir = None
        lines = []
        try:
            defender_json = None
            raw_defender = body.get("defender_json")
            if raw_defender is not None and raw_defender != "":
                if isinstance(raw_defender, (dict, list)):
                    payload = raw_defender
                elif isinstance(raw_defender, str):
                    try:
                        payload = json.loads(raw_defender)
                    except ValueError as exc:
                        raise PvpExportError("defender_json 不是合法 JSON：%s" % exc, 400)
                else:
                    raise PvpExportError("defender_json 应为对象、数组或 JSON 文本", 400)
                tmpdir = tempfile.mkdtemp(prefix="aoqi-pvp-import-")
                defender_json = os.path.join(tmpdir, "defender.json")
                with open(defender_json, "w", encoding="utf-8") as stream:
                    json.dump(payload, stream, ensure_ascii=False)
            if uploads:
                if tmpdir is None:
                    tmpdir = tempfile.mkdtemp(prefix="aoqi-pvp-import-")
                for index, (name, content) in enumerate(uploads):
                    # 每个上传单独一个子目录：既能避免同名覆盖，又能让 record 里的来源文件名
                    # （air_pvp_export 用 basename 记 source）保持用户看到的原名
                    folder = os.path.join(tmpdir, "%02d" % index)
                    os.makedirs(folder, exist_ok=True)
                    target = os.path.join(folder, self._safe_upload_name(name, index))
                    with open(target, "wb") as stream:
                        stream.write(content)
                    paths.append(target)
            options = self._options(scene=scene, code=code, tags=tags,
                                    sync_calibration=sync_calibration,
                                    use_capture_fallback=use_capture_fallback,
                                    defender_json=defender_json)
            pool = export.build_defender_pool(options, log=lines.append)
            summary = export.import_inputs(paths, options, log=lines.append,
                                           store=self._locked_store, pool=pool)
        finally:
            if tmpdir:
                shutil.rmtree(tmpdir, ignore_errors=True)

        errors = [line.strip() for line in lines
                  if "失败" in line or "无法" in line or "不合法" in line]
        return {
            "benchmark_dir": self.benchmark_dir,
            "files": summary.get("files", 0),
            "sources": summary.get("sources", 0),
            "added": summary.get("created", 0),
            "updated": summary.get("updated", 0),
            "duplicate": summary.get("duplicate", 0),
            "pve": summary.get("pve", 0),
            "failed": summary.get("failed", 0),
            "ready": summary.get("ready", 0),
            "incomplete": summary.get("blocked", 0),
            "errors": errors[:20],
            "warnings": list(summary.get("warnings") or [])[:20],
            "records": list(summary.get("records") or []),
            "sync": summary.get("sync"),
            "uploaded": [name for name, _content in uploads],
            "local_path": local_path or None,
            "log": lines[-60:],
        }

    # ------------------------------------------------------------ POST sync-calibration
    def sync_calibration(self, body):
        """POST /api/pvp-export/sync-calibration：把就绪记录同步进校准集（默认 dry-run）。"""
        if body is None:
            body = {}
        if not isinstance(body, dict):
            raise PvpExportError("请求体应为 JSON 对象", 400)
        dry_run = _bool_of(body.get("dry_run"), True, "dry_run")
        scene = _text(body.get("scene")) or None
        if scene is not None and scene not in export.CALIBRATION_SCENES:
            raise PvpExportError("scene 只能是 %s：%r"
                                 % ("、".join(export.CALIBRATION_SCENES), scene), 400)
        lines = []
        with self._write_lock:
            summary = export.sync_calibration(
                out_dir=self.benchmark_dir, calibration_dir=self.calibration_dir,
                scene=scene, dry_run=dry_run, log=lines.append)
        return {
            "dry_run": bool(summary.get("dry_run")),
            "benchmark_dir": self.benchmark_dir,
            "calibration_dir": summary.get("calibration_dir") or self.calibration_dir,
            "scene": scene,
            "total": summary.get("total", 0),
            "candidates": summary.get("candidates", 0),
            "added": summary.get("created", 0),
            "duplicate": summary.get("duplicate", 0),
            "skipped_not_ready": summary.get("skipped", 0),
            "invalid": summary.get("invalid", 0),
            "details": {"samples": list(summary.get("samples") or []),
                        "errors": list(summary.get("errors") or [])},
            "log": lines[-40:],
            "note": ("dry_run=true：只校验与统计，没有创建/写入校准目录"
                     if summary.get("dry_run") else
                     "已写入校准集：%s" % (summary.get("calibration_dir") or self.calibration_dir)),
        }

    # ------------------------------------------------------------ live
    def live_state(self):
        """/status 里的 live 块（纯读，不触发任何扫描）。"""
        with self._lock:
            stats = dict(self._live_session.stats) if self._live_session is not None else {}
            info = dict(self._live_info or {})
            events = list(self._live_events)
            rounds = self._live_rounds
            last_scan = self._live_last_scan_at
            last_error = self._live_last_error
            started = self._live_started_at
            stopped = self._live_stopped_at
            pending = len(self._live_session.pending) if self._live_session is not None else 0
            pool = self._live_pool
        return {
            "running": self._live_alive(),
            "started_at": started,
            "stopped_at": stopped,
            "pid": self._live_pid,
            "window_title": self._live_title,
            "poll": info.get("poll"),
            "scene": info.get("scene"),
            "code": info.get("code"),
            "auto_sync_calibration": bool(info.get("auto_sync_calibration")),
            "no_warmup": bool(info.get("no_warmup")),
            "use_capture_fallback": bool(info.get("use_capture_fallback", True)),
            "defender_cache_count": len(pool) if pool is not None else 0,
            "pending_battles_count": pending,
            "exported_count": int(stats.get("created") or 0) + int(stats.get("updated") or 0),
            "duplicate_count": int(stats.get("duplicate") or 0),
            "ready_count": int(stats.get("ready") or 0),
            "blocked_count": int(stats.get("blocked") or 0),
            "frames": int(stats.get("frames") or 0),
            "battles": int(stats.get("battles") or 0),
            "defenders": int(stats.get("defenders") or 0),
            "paired_pending": int(stats.get("paired_pending") or 0),
            "rounds": rounds,
            "stats": stats,
            "last_scan_at": last_scan,
            "last_error": last_error,
            "recent_events": events,
        }

    def _make_collector(self, pid, title, poll, session):
        """建采集器：注入 collector_factory(info) 时完全交给它（测试用）。"""
        info = {"pid": pid, "title": title, "poll": poll,
                "commands": tuple(export.COLLECT_COMMANDS)}
        factory = self.collector_factory
        if callable(factory):
            return factory(info)
        from aoqi_client import memlive
        return memlive.MemoryFrameCollector(pid, commands=export.COLLECT_COMMANDS,
                                            poll=poll, log=session.log)

    def start_live(self, body):
        """POST /api/pvp-export/live/start：启动实时只读采集（运行中再 start -> 409）。"""
        if body is None:
            body = {}
        if not isinstance(body, dict):
            raise PvpExportError("请求体应为 JSON 对象", 400)
        title = _text(body.get("title")) or DEFAULT_TITLE
        pid = _as_int(body.get("pid"))
        if body.get("pid") not in (None, "") and pid is None:
            raise PvpExportError("pid 应为整数：%r" % (body.get("pid"),), 400)
        if pid is not None and pid <= 0:
            raise PvpExportError("pid 应为正整数：%r" % (pid,), 400)
        poll = _float_of(body.get("poll"), "poll", 1.0, *LIVE_POLL_RANGE)
        scene = self._scene_of(body)
        code = self._code_of(body)
        auto_sync = _bool_of(body.get("auto_sync_calibration"), False, "auto_sync_calibration")
        no_warmup = _bool_of(body.get("no_warmup"), False, "no_warmup")
        use_capture_fallback = _bool_of(body.get("use_capture_fallback"), True,
                                        "use_capture_fallback")
        tags = _tags_of(body)
        options = self._options(scene=scene, code=code, tags=tags,
                                sync_calibration=auto_sync,
                                use_capture_fallback=use_capture_fallback)
        # 0) 先挡「已在运行」：重入不浪费一次窗口查找，也不会清掉上一次的事件日志
        with self._lock:
            if self._shutdown:
                raise PvpExportError("服务正在关闭，不能再启动采集", 409)
            if self._live_alive():
                raise PvpExportError(
                    "实时采集已在运行（%s 起）：请先停止，再重新启动"
                    % (self._live_started_at or "刚才"), 409)
            self._live_events.clear()
        # 1) 再解析窗口/进程（找不到就是 400，不留下半个线程）
        hit_title = title
        if pid is None:
            try:
                pid, hit_title = export.resolve_game_pid(title)
            except export.ExportError as exc:
                raise PvpExportError(str(exc), 400)
            if not pid:
                raise PvpExportError(
                    "找不到游戏窗口（试过 %r）：请先启动 %s，或直接填写进程 PID"
                    % (hit_title, title), 400)
        # 2) 守阵池 + 采集器 + 一次会话（都在状态锁外准备好）
        pool = export.build_defender_pool(options, log=self._live_log)
        session = export.LiveSession(self._locked_store, options, pool, log=self._live_log)
        try:
            collector = self._make_collector(pid, hit_title, poll, session)
        except Exception as exc:                       # noqa: BLE001 - 内存采集不可用
            raise PvpExportError("无法启动内存采集（%s：%s）：请确认是 Windows 且游戏已启动"
                                 % (type(exc).__name__, exc), 400)
        stop = threading.Event()
        with self._lock:
            if self._shutdown:
                raise PvpExportError("服务正在关闭，不能再启动采集", 409)
            if self._live_alive():                     # 极端并发：准备期间被别人抢先启动
                raise PvpExportError(
                    "实时采集已在运行（%s 起）：请先停止，再重新启动"
                    % (self._live_started_at or "刚才"), 409)
            self._live_pool = pool
            self._live_session = session
            self._live_collector = collector
            self._live_stop = stop
            self._live_info = {"title": title, "poll": poll, "scene": scene, "code": code,
                               "auto_sync_calibration": auto_sync, "no_warmup": no_warmup,
                               "use_capture_fallback": use_capture_fallback, "tags": tags}
            self._live_pid = pid
            self._live_title = hit_title
            self._live_started_at = _now_iso()
            self._live_stopped_at = None
            self._live_last_scan_at = None
            self._live_last_error = None
            self._live_rounds = 0
            thread = threading.Thread(
                target=self._live_loop,
                args=(collector, session, stop, poll, no_warmup),
                name="pvp-export-live", daemon=True)
            self._live_thread = thread
            thread.start()
            self._push_event(self._live_events,
                             "启动实时采集：pid=%s（%s），每 %.2fs 一扫%s"
                             % (pid, hit_title, poll, "，跳过预热" if no_warmup else ""))
        return self.live_state()

    def _live_loop(self, collector, session, stop, poll, no_warmup):
        """采集线程：主动轮询（便于 stop 与单测），单轮异常只记不退出。"""
        rounds = 0
        try:
            if not no_warmup:
                try:
                    old = collector.warmup()
                    self._push_event(self._live_events,
                                     "预热：内存里已有的旧帧 %s 条（不计入本次）" % old)
                except Exception as exc:               # noqa: BLE001 - 预热失败不致命
                    self._push_event(self._live_events, "预热失败（继续）：%s" % exc)
            while not stop.is_set():
                full = (rounds % 4 == 0)
                try:
                    items = collector.scan_once(full=full) or []
                except Exception as exc:               # noqa: BLE001 - 单轮失败不退出
                    self._set_live_error("扫描异常：%s" % exc)
                    items = []
                for item in items:
                    try:
                        session.on_frame(item)
                    except Exception as exc:           # noqa: BLE001
                        self._set_live_error("处理帧失败：%s" % exc)
                try:
                    session.retry_pending()
                except Exception as exc:               # noqa: BLE001
                    self._set_live_error("补配守阵失败：%s" % exc)
                rounds += 1
                with self._lock:
                    self._live_rounds = rounds
                    self._live_last_scan_at = _now_iso()
                stop.wait(poll)
        except BaseException as exc:                   # noqa: BLE001 - 线程不许静默消失
            self._set_live_error("采集线程异常退出：%s：%s" % (type(exc).__name__, exc))
        finally:
            with self._lock:
                self._live_stopped_at = _now_iso()
            self._push_event(self._live_events, "实时采集已停止")

    def stop_live(self):
        """POST /api/pvp-export/live/stop：幂等停止实时采集。"""
        with self._lock:
            thread = self._live_thread
            stop = self._live_stop
            if thread is None or not thread.is_alive():
                if stop is not None:
                    stop.set()
                return self.live_state()
            if stop is not None:
                stop.set()
            self._push_event(self._live_events, "收到停止请求，等待当前扫描结束...")
        thread.join(8.0)
        with self._lock:
            if not thread.is_alive():
                self._live_thread = None
                self._live_stop = None
                self._live_collector = None
        return self.live_state()

    # ------------------------------------------------------------ watch-dir
    def watch_state(self):
        """/status 里的 watch 块。"""
        with self._lock:
            info = dict(self._watch_info or {})
            events = list(self._watch_events)
            rounds = self._watch_rounds
            last_scan = self._watch_last_scan_at
            last_error = self._watch_last_error
            started = self._watch_started_at
            stopped = self._watch_stopped_at
            processed = self._watch_processed
            exported = self._watch_exported
            duplicate = self._watch_duplicate
            ready = self._watch_ready
            failed = self._watch_failed
            seen = len(self._watch_seen)
            pool = self._watch_pool
        return {
            "running": self._watch_alive(),
            "started_at": started,
            "stopped_at": stopped,
            "watch_dir": info.get("watch_dir"),
            "poll": info.get("poll"),
            "scene": info.get("scene"),
            "code": info.get("code"),
            "auto_sync_calibration": bool(info.get("auto_sync_calibration")),
            "use_capture_fallback": bool(info.get("use_capture_fallback", True)),
            "defender_cache_count": len(pool) if pool is not None else 0,
            "processed_count": processed,
            "exported_count": exported,
            "duplicate_count": duplicate,
            "ready_count": ready,
            "failed_count": failed,
            "seen_count": seen,
            "rounds": rounds,
            "last_scan_at": last_scan,
            "last_error": last_error,
            "recent_events": events,
        }

    def start_watch(self, body):
        """POST /api/pvp-export/watch/start：监听导出目录（运行中再 start -> 409）。"""
        if body is None:
            body = {}
        if not isinstance(body, dict):
            raise PvpExportError("请求体应为 JSON 对象", 400)
        watch_dir = _text(body.get("watch_dir"))
        if not watch_dir:
            raise PvpExportError("watch_dir 必填：要监听的导出目录", 400)
        watch_dir = os.path.abspath(watch_dir)
        if not os.path.isdir(watch_dir):
            raise PvpExportError("watch_dir 不是已存在的目录：%s" % watch_dir, 400)
        poll = _float_of(body.get("poll"), "poll", 2.0, *WATCH_POLL_RANGE)
        scene = self._scene_of(body)
        code = self._code_of(body)
        auto_sync = _bool_of(body.get("auto_sync_calibration"), False, "auto_sync_calibration")
        use_capture_fallback = _bool_of(body.get("use_capture_fallback"), True,
                                        "use_capture_fallback")
        tags = _tags_of(body)
        options = self._options(scene=scene, code=code, tags=tags,
                                sync_calibration=auto_sync,
                                use_capture_fallback=use_capture_fallback)
        with self._lock:
            if self._shutdown:
                raise PvpExportError("服务正在关闭，不能再启动监听", 409)
            if self._watch_alive():
                raise PvpExportError(
                    "目录监听已在运行（%s 起）：请先停止，再重新启动"
                    % (self._watch_started_at or "刚才"), 409)
            self._watch_events.clear()
        pool = export.build_defender_pool(options, log=self._watch_log)
        stop = threading.Event()
        with self._lock:
            if self._shutdown:
                raise PvpExportError("服务正在关闭，不能再启动监听", 409)
            if self._watch_alive():                    # 极端并发：准备期间被别人抢先启动
                raise PvpExportError(
                    "目录监听已在运行（%s 起）：请先停止，再重新启动"
                    % (self._watch_started_at or "刚才"), 409)
            self._watch_pool = pool
            self._watch_stop = stop
            self._watch_info = {"watch_dir": watch_dir, "poll": poll, "scene": scene,
                                "code": code, "auto_sync_calibration": auto_sync,
                                "use_capture_fallback": use_capture_fallback, "tags": tags}
            self._watch_started_at = _now_iso()
            self._watch_stopped_at = None
            self._watch_last_scan_at = None
            self._watch_last_error = None
            self._watch_rounds = 0
            self._watch_seen = {}
            self._watch_attempts = {}
            self._watch_processed = 0
            self._watch_exported = 0
            self._watch_duplicate = 0
            self._watch_ready = 0
            self._watch_failed = 0
            thread = threading.Thread(
                target=self._watch_loop, args=(watch_dir, options, pool, stop, poll),
                name="pvp-export-watch", daemon=True)
            self._watch_thread = thread
            thread.start()
            self._push_event(self._watch_events,
                             "启动目录监听：%s，每 %.2fs 一扫" % (watch_dir, poll))
        return self.watch_state()

    def _watch_loop(self, watch_dir, options, pool, stop, poll):
        """监听循环：新出现或大小/修改时间变化的文件走一遍 import 流水线。"""
        rounds = 0
        try:
            while not stop.is_set():
                try:
                    names = sorted(os.listdir(watch_dir))
                except OSError as exc:
                    self._set_watch_error("读取目录失败：%s" % exc)
                    names = []
                for name in names:
                    path = os.path.join(watch_dir, name)
                    if not os.path.isfile(path):
                        continue
                    lower = name.lower()
                    if lower.endswith(export.SKIPPED_SUFFIXES) \
                            or not lower.endswith(export.SUPPORTED_SUFFIXES):
                        continue
                    try:
                        info = os.stat(path)
                    except OSError:
                        continue
                    stamp = (int(info.st_size), int(info.st_mtime))
                    if self._watch_seen.get(path) == stamp:
                        continue
                    lines = []

                    def log(line, _lines=lines):
                        _lines.append(line)
                        self._watch_log(line)

                    summary = export.import_inputs([path], options, log=log,
                                                   store=self._locked_store, pool=pool)
                    if summary.get("failed") and not summary.get("files"):
                        attempts = self._watch_attempts.get(path, 0) + 1
                        self._watch_attempts[path] = attempts
                        if attempts <= 2:
                            self._watch_log("文件可能还没写完，下一轮重试（第 %d 次）：%s"
                                            % (attempts, name))
                        continue
                    self._watch_seen[path] = stamp
                    with self._lock:
                        self._watch_processed += 1
                        self._watch_exported += int(summary.get("created") or 0) \
                            + int(summary.get("updated") or 0)
                        self._watch_duplicate += int(summary.get("duplicate") or 0)
                        self._watch_ready += int(summary.get("ready") or 0)
                        self._watch_failed += int(summary.get("failed") or 0)
                rounds += 1
                with self._lock:
                    self._watch_rounds = rounds
                    self._watch_last_scan_at = _now_iso()
                stop.wait(poll)
        except BaseException as exc:                   # noqa: BLE001
            self._set_watch_error("监听线程异常退出：%s：%s" % (type(exc).__name__, exc))
        finally:
            with self._lock:
                self._watch_stopped_at = _now_iso()
            self._push_event(self._watch_events, "目录监听已停止")

    def stop_watch(self):
        """POST /api/pvp-export/watch/stop：幂等停止目录监听。"""
        with self._lock:
            thread = self._watch_thread
            stop = self._watch_stop
            if thread is None or not thread.is_alive():
                if stop is not None:
                    stop.set()
                return self.watch_state()
            if stop is not None:
                stop.set()
            self._push_event(self._watch_events, "收到停止请求，等待当前一轮结束...")
        thread.join(8.0)
        with self._lock:
            if not thread.is_alive():
                self._watch_thread = None
                self._watch_stop = None
        return self.watch_state()

    # ------------------------------------------------------------ 路由
    @staticmethod
    def _parts(path):
        text = str(path or "")
        if text.startswith(API_PREFIX):
            text = text[len(API_PREFIX):]
        return [segment for segment in text.split("/") if segment]

    def handle_get(self, path, query=None):
        """GET 路由（path 可以是完整路径，也可以是 /api/pvp-export 之后的部分）。"""
        from urllib.parse import unquote
        parts = self._parts(path)
        if parts == ["status"]:
            return self.status()
        if parts == ["records"]:
            return self.records(query)
        if len(parts) == 2 and parts[0] == "records":
            return self.record_detail(unquote(parts[1]), query)
        if parts == ["capture-defenders"]:
            return self.capture_defenders(query)
        raise PvpExportError("未知接口：%s" % (path or "/"), 404)

    def handle_post(self, path, body=None, query=None):
        """POST 路由。"""
        from urllib.parse import unquote
        parts = self._parts(path)
        if parts == ["live", "start"]:
            return self.start_live(body)
        if parts == ["live", "stop"]:
            return self.stop_live()
        if parts == ["watch", "start"]:
            return self.start_watch(body)
        if parts == ["watch", "stop"]:
            return self.stop_watch()
        if parts == ["import"]:
            return self.import_files(body)
        if parts == ["sync-calibration"]:
            return self.sync_calibration(body)
        if len(parts) == 3 and parts[0] == "records" and parts[2] == "patch":
            return self.patch_record(unquote(parts[1]), body)
        raise PvpExportError("未知接口：%s" % (path or "/"), 404)


# ---------------------------------------------------------------- HTTP 包装
def _is_pvp_export_path(path):
    """只拦 /api/pvp-export 与 /api/pvp-export/...（其余一律交回原 handler）。"""
    text = str(path or "")
    if not text.startswith(API_PREFIX):
        return False
    rest = text[len(API_PREFIX):]
    return rest == "" or rest.startswith("/")


def _read_json_body(handler, limit):
    """读并解析 POST JSON 体；错误统一为 400 中文（不依赖基类的私有方法）。"""
    headers = handler.headers
    length = headers.get("Content-Length")
    try:
        size = int(length) if length is not None else 0
    except (TypeError, ValueError):
        raise PvpExportError("请求体过大或缺少长度", 400)
    if size < 0 or size > limit:
        if 0 < size <= limit * 4:
            try:
                handler.rfile.read(size)
            except Exception:                          # noqa: BLE001 - 先读掉再回复
                pass
        handler.close_connection = True
        raise PvpExportError("请求体过大（上限 %.0f MB）" % (limit / 1048576.0), 400)
    if size == 0:
        return {}
    ctype = headers.get("Content-Type") or ""
    if "application/json" not in ctype.lower():
        raise PvpExportError("请求体应为 application/json", 400)
    raw = handler.rfile.read(size)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PvpExportError("请求体不是合法的 JSON：%s" % exc, 400)
    if not isinstance(data, dict):
        raise PvpExportError("请求体应为 JSON 对象", 400)
    return data


def make_pvp_handler(base_cls, manager):
    """生成包了一层 /api/pvp-export 的 handler 类（其余请求原样委托）。"""
    from urllib.parse import parse_qs, urlparse

    class PvpExportHandler(base_cls):
        """继承原 handler：只多拦 /api/pvp-export*，别的路由一个字都不改。"""

        def do_GET(self):
            if _is_pvp_export_path(urlparse(self.path).path):
                self._pvp_export_handle("GET")
                return
            return base_cls.do_GET(self)

        def do_POST(self):
            if _is_pvp_export_path(urlparse(self.path).path):
                self._pvp_export_handle("POST")
                return
            return base_cls.do_POST(self)

        def _pvp_export_handle(self, method):
            status = 200
            payload = None
            try:
                url = urlparse(self.path)
                query = parse_qs(url.query, keep_blank_values=True)
                if method == "GET":
                    payload = manager.handle_get(url.path, query)
                else:
                    body = _read_json_body(self, manager.max_body_bytes)
                    payload = manager.handle_post(url.path, body, query)
            except PvpExportError as exc:
                status, payload = exc.status, {"error": str(exc)}
            except Exception as exc:                   # noqa: BLE001 - 不让连接被断开
                status = 500
                payload = {"error": "服务器内部错误：%s：%s" % (type(exc).__name__, exc)}
            self._pvp_export_send(status, payload)

        def _pvp_export_send(self, status, payload):
            data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

    PvpExportHandler.__name__ = "PvpExportHandler"
    PvpExportHandler.__qualname__ = "PvpExportHandler"
    return PvpExportHandler


def attach_pvp_export(server, manager, viewer_live_probe=None):
    """把 /api/pvp-export/* 无侵入挂到这个 server 上（可重复调用）。

    - 包装 server.RequestHandlerClass（继承，不替换原类）；
    - 包装 server.server_close()：关闭时先 manager.shutdown() 再关 socket；
    - viewer_live_probe 用于在 /status 里如实报告查看器 /api/live 是否也在采集。
    """
    if viewer_live_probe is not None:
        manager.viewer_live_probe = viewer_live_probe
    base = server.RequestHandlerClass
    if getattr(base, "_pvp_export_manager", None) is manager:
        server.pvp_export_manager = manager
        return manager
    handler = make_pvp_handler(base, manager)
    handler._pvp_export_manager = manager
    server.RequestHandlerClass = handler
    if not getattr(server, "_pvp_export_close_wrapped", False):
        original_close = server.server_close

        def _close():
            try:
                manager.shutdown()
            finally:
                original_close()

        server.server_close = _close
        server._pvp_export_close_wrapped = True
    server.pvp_export_manager = manager
    return manager


__all__ = ["API_PREFIX", "MAX_UPLOAD_BYTES", "PvpExportError", "PvpExportManager",
           "attach_pvp_export", "make_pvp_handler", "record_key_is_valid"]
