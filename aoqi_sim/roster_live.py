"""背包与仓库精灵内存自动同步（方案 C）：只读内存常驻服务，把 2_1_10 / 2_1_R / 2_1_S 增量合并进 output/roster.json。

与实时对手（aoqi_sim.live）相反：本服务**不调用 warmup() 丢旧帧**——用户通常先登录游戏再开查看器，
首次附着必须消费内存里现存的背包帧。采集器自身按 (pid, 地址, 内容哈希) 去重，后续轮次只吐新帧。

写盘口径（与 roster_main 的 pktmon 路径互不覆盖）：
- 同目录临时文件 + flush/fsync + os.replace，路径级锁串行；
- 写入前总是重读磁盘 roster.json 再用 roster_merge.merge_pets 并入（pktmon 刚写过的数据不丢）；
- history 里 source 记 "memlive"，自动同步追加的条目最多保留最近 50 条；
- 只写 roster.json，**绝不写 roster.xlsx**（全仓库没人读它，且可免 Excel 占用锁）。

解码口径：首次真正捕获到新记录时才惰性加载 cache/ 本地缓存（图鉴 + 养成配置，纯离线不联网）；
缓存缺失只把 phase 置 error 并提示先运行资源同步，不阻塞查看器启动。
"""
import datetime
import hashlib
import json
import os
import threading
import time

from aoqi_client.gamemsg import extract_pet_records_from_messages, parse_pet
from aoqi_client.roster_merge import MergeError, load_previous, merge_history, merge_pets

def _bytes_to_hex(value):
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    raise TypeError(repr(value))


def _slot_json(slot):
    out = dict(slot)
    pet = out.get("pet")
    out["pet"] = {"instance_id": pet["instance_id"], "name": pet["name"]} if pet else None
    link = out.get("link_pet")
    out["link_pet"] = {"instance_id": link["instance_id"], "name": link["name"]} if link else None
    return out

DEFAULT_POLL_SECONDS = 4.0
DEFAULT_IDLE_POLL_SECONDS = 10.0
DEFAULT_DEBOUNCE_SECONDS = 1.5
DEFAULT_FULL_EVERY = 6
DEFAULT_SCAN_NOW_TIMEOUT = 2.0
AUTO_ENV = "AOQI_ROSTER_LIVE_AUTO"
ROSTER_COMMANDS = ("2_1_10", "2_1_R", "2_1_S")
PHASES = ("stopped", "waiting_game", "watching", "scanning", "unsupported", "error")
HISTORY_LIMIT = 50
MANUAL_REFRESH_SECONDS = 3600

_WRITE_LOCKS = {}
_WRITE_LOCKS_GUARD = threading.Lock()


def _now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _parse_iso(text):
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        return datetime.datetime.fromisoformat(text.strip())
    except ValueError:
        return None


def auto_enabled(environ=None):
    """自动开启开关：未设或非 0/false/off/no 时为 True（与头像/建模同口径）。"""
    env = os.environ if environ is None else environ
    raw = env.get(AUTO_ENV)
    if raw is None:
        return True
    return str(raw).strip().lower() not in ("0", "false", "off", "no")


def _write_lock_for(path):
    key = os.path.abspath(path)
    with _WRITE_LOCKS_GUARD:
        lock = _WRITE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _WRITE_LOCKS[key] = lock
        return lock


def _changed_key(pet):
    # 比对口径：去掉 last_seen 及 enrich 恒定补齐的养成字段（strengthen/resist/progression），
    # 避免「刚 enrich 过 vs 磁盘旧值」这类噪声把每次轮询都判成有变化；raw 与面板字段才是实质内容。
    clone = {k: v for k, v in (pet or {}).items()
             if k not in ("last_seen", "strengthen_power", "resist_power", "progression")}
    try:
        text = json.dumps(clone, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = repr(clone)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _import_memlive():
    from aoqi_client import memlive
    return memlive


def _default_supported():
    try:
        return bool(_import_memlive().is_supported())
    except Exception:
        return False


def _default_finder(title_part):
    module = _import_memlive()
    finder = getattr(module, "find_window", None)
    if callable(finder):
        return finder(title_part)
    pid = module.find_window_pid(title_part)
    return {"pid": pid, "title": ""} if pid else None


def _default_collector_factory(root_pid, commands):
    module = _import_memlive()
    return module.MemoryFrameCollector(root_pid=root_pid, commands=tuple(commands))


def _accepts_full(func):
    import inspect
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return False
    for parameter in signature.parameters.values():
        if parameter.name == "full":
            return True
        if parameter.kind == inspect.Parameter.VAR_KEYWORD:
            return True
    return False


class _OfflineDecoder(object):
    """离线解码器：只读 cache/ 本地缓存（不联网），首次捕获时惰性构建。"""

    def __init__(self, cache_dir):
        self.cache_dir = os.path.abspath(cache_dir) if cache_dir else cache_dir
        self._info = None
        self._files = None
        self._version = None

    def _load(self):
        if self._info is not None:
            return
        from aoqi_client.extract import create_param_names, extract_pets
        from aoqi_client.formation_code import race_info
        from aoqi_client.resources import offline_fetch
        from roster_main import DICT_KEYS, PROG_KEYS
        log = lambda *a, **k: None
        try:
            res = offline_fetch(self.cache_dir, keys=DICT_KEYS + PROG_KEYS, log=log)
        except Exception:
            res = offline_fetch(self.cache_dir, keys=DICT_KEYS, log=log)
        names = create_param_names(res.files["interfaces"])
        dict_pets = extract_pets(res.files["petdictionarydata"], names)
        dict_pets.update(extract_pets(res.files["petdictionarydataupdate"], names))
        self._info = race_info(dict_pets)
        self._files = res.files
        self._version = res.version

    @property
    def version(self):
        self._load()
        return self._version

    def enriched_pets(self, pets):
        self._load()
        from roster_main import decode_progression, enrich
        warnings = []
        enrich(pets, self._info, warnings)
        decode_progression(pets, self._files, warnings)
        return warnings

    def warehouse_pending(self, warehouse, pets):
        self._load()
        from roster_main import warehouse_pending as _pending
        return _pending(warehouse, pets, self._info)


class RosterLiveSync(object):
    """背包/仓库内存自动同步服务（线程安全；start/stop 幂等；scan_now 不抛、带硬超时）。

    注入点（单测友好）：collector_factory(root_pid, commands) / decoder_factory(cache_dir) /
    supported() / finder(title_part) -> {"pid","title"} | None。
    """

    def __init__(self, roster_path, cache_dir, title_part=None,
                 poll=DEFAULT_POLL_SECONDS, idle_poll=DEFAULT_IDLE_POLL_SECONDS,
                 debounce=DEFAULT_DEBOUNCE_SECONDS,
                 collector_factory=None, decoder_factory=None,
                 supported=None, finder=None, clock=time.time, log=None):
        self.roster_path = os.path.abspath(roster_path)
        self.cache_dir = os.path.abspath(cache_dir) if cache_dir else cache_dir
        self.title_part = title_part.strip() if (isinstance(title_part, str) and title_part.strip()) else None
        self.poll = max(0.01, float(poll)) if poll is not None else DEFAULT_POLL_SECONDS
        self.idle_poll = max(0.01, float(idle_poll)) if idle_poll is not None else DEFAULT_IDLE_POLL_SECONDS
        try:
            self.debounce = max(0.0, float(debounce))
        except (TypeError, ValueError):
            self.debounce = DEFAULT_DEBOUNCE_SECONDS
        self._collector_factory = collector_factory or _default_collector_factory
        self._decoder_factory = decoder_factory or (lambda cache_dir: _OfflineDecoder(cache_dir))
        self._supported_fn = supported if callable(supported) else _default_supported
        self._finder = finder if callable(finder) else _default_finder
        self._clock = clock if callable(clock) else time.time
        self._log = log if callable(log) else (lambda text: None)
        self._lock = threading.RLock()
        self._lifecycle = threading.RLock()
        self._scan_lock = threading.Lock()
        self._wake = threading.Event()
        # 扫描序号 + 条件：_run 每完成一拍扫描/探测就自增并通知，scan_now 据此等到下一拍完成。
        self._cond = threading.Condition(self._lock)
        self._scan_seq = 0
        self._force_full = False
        self._thread = None
        self._stop_event = None
        self._collector = None
        self._decoder = None
        self._phase = "stopped"
        self._pid = None
        self._window_title = None
        self._running = False
        self._error = None
        self._notes = []
        self._last_scan_at = None
        self._last_sync_at = None
        self._last_summary = None
        self._stats = {"scans": 0, "frames": 0, "writes": 0, "updated": 0,
                       "added": 0, "pack_seen": 0, "warehouse_seen": 0}
        self._pack_hashes = set()
        self._multi_pack_note = False
        self._pending = []
        self._pending_warehouse = None
        self._pending_since = None

    def _supported(self):
        try:
            return bool(self._supported_fn())
        except Exception:
            return False

    def _multi_pack_text(self):
        return ("冷启动检测到多份历史背包帧；若刚调整过星神/装备，请在游戏里打开背包"
                "或切换界面一次，系统会自动同步最新一帧")

    def state(self):
        """纯状态（可直接 JSON 序列化）：不触发扫描、不加载官方资源、秒返。"""
        roster_generated_at, roster_count, pending_count = None, None, None
        try:
            old = load_previous(self.roster_path)
        except MergeError:
            old = None
        if old is not None:
            roster_generated_at = old.get("generated_at") or old.get("captured_at")
            roster_count = len(old.get("pets") or [])
            pending_count = len((old.get("warehouse_pending") or {}).get("pets") or [])
        elif not os.path.exists(self.roster_path):
            roster_count, pending_count = 0, 0
        with self._lock:
            notes = list(self._notes)
            if self._multi_pack_note and not any("多份历史背包帧" in n for n in notes):
                notes.append(self._multi_pack_text())
            return {"phase": self._phase if self._phase in PHASES else "stopped",
                    "supported": self._supported(),
                    "auto_enabled": auto_enabled(),
                    "pid": self._pid,
                    "window_title": self._window_title,
                    "roster_path": self.roster_path,
                    "poll_seconds": self.poll,
                    "last_scan_at": self._last_scan_at,
                    "last_sync_at": self._last_sync_at,
                    "roster_generated_at": roster_generated_at,
                    "roster_count": roster_count,
                    "warehouse_pending_count": pending_count,
                    "session_stats": dict(self._stats),
                    "last_summary": self._last_summary,
                    "notes": notes,
                    "error": self._error}

    def _set_error(self, text):
        with self._lock:
            self._phase = "error"
            self._error = text
        try:
            self._log("背包内存同步失败：%s" % text)
        except Exception:
            pass

    def start(self):
        """启动常驻同步（幂等）：已在跑直接返回；不支持时 phase=unsupported。"""
        with self._lifecycle:
            with self._lock:
                if self._running:
                    return self.state()
                if not self._supported():
                    self._phase = "unsupported"
                    return self.state()
                if self._phase == "unsupported":
                    self._phase = "stopped"
                self._error = None
                stop_event = threading.Event()
                self._stop_event = stop_event
                self._running = True
                self._phase = "waiting_game"
                thread = threading.Thread(target=self._run, args=(stop_event,),
                                          name="roster-live-sync", daemon=True)
                self._thread = thread
            self._wake.clear()
            with self._lock:
                self._force_full = False
            thread.start()
        return self.state()

    def stop(self, timeout=3.0):
        """停止常驻同步（幂等）：唤醒线程并等它真正退出。"""
        with self._lifecycle:
            with self._lock:
                thread = self._thread
                if self._stop_event is not None:
                    self._stop_event.set()
                self._running = False
                if self._phase not in ("error", "unsupported"):
                    self._phase = "stopped"
            self._wake.set()
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=max(0.0, float(timeout)))
            with self._lock:
                if thread is not None and not thread.is_alive():
                    if self._thread is thread:
                        self._thread = None
                    self._stop_event = None
                    self._collector = None
                    if self._phase not in ("error", "unsupported"):
                        self._phase = "stopped"
        self._flush_pending(manual=False)
        return self.state()

    def scan_now(self, timeout=DEFAULT_SCAN_NOW_TIMEOUT):
        """立即扫一轮（不抛，硬超时）：无游戏 -> no_game；超时 -> timeout。"""
        try:
            limit = max(0.05, float(timeout))
        except (TypeError, ValueError):
            limit = DEFAULT_SCAN_NOW_TIMEOUT
        result = {}

        def work():
            try:
                result.update(self._scan_now_inner(timeout=limit))
            except Exception as exc:
                result.update({"ok": False, "synced": False, "reason": "error", "error": str(exc)})

        worker = threading.Thread(target=work, name="roster-live-scan-now", daemon=True)
        worker.start()
        worker.join(limit)
        if worker.is_alive() or "ok" not in result:
            return {"ok": False, "synced": False, "reason": "timeout", "state": self.state()}
        result.setdefault("state", self.state())
        return result

    def _scan_now_inner(self, timeout=DEFAULT_SCAN_NOW_TIMEOUT):
        with self._scan_lock:
            with self._lock:
                phase = self._phase
                running = self._running
            if phase == "error":
                return {"ok": False, "synced": False, "reason": "error", "state": self.state()}
            if running and phase in ("watching", "waiting_game"):
                # 真实唤醒：记下当前序号 -> 置强制全扫 -> 唤醒后台线程 -> 等序号推进（受总超时约束，
                # 由 scan_now 的外层 join 兜底超时）；等到后若仍无 PID 说明在等游戏（秒返 no_game）。
                with self._cond:
                    before_seq = self._scan_seq
                    self._force_full = True
                self._wake.set()
                with self._cond:
                    self._cond.wait_for(lambda: self._scan_seq > before_seq,
                                      timeout=max(0.0, float(timeout)))
                with self._lock:
                    pid = self._pid
                if pid is None:
                    return {"ok": True, "synced": False, "reason": "no_game", "state": self.state()}
                self._flush_pending(manual=True)
                with self._lock:
                    synced = self._stats.get("writes", 0) > 0 or self._last_sync_at is not None
                return {"ok": True, "synced": bool(synced), "reason": "scanned", "state": self.state()}
            found = self._find_game()
            if found is None:
                return {"ok": True, "synced": False, "reason": "no_game", "state": self.state()}
            pid, title = found
            self._note_pack_reset()
            collector = self._make_collector(pid, title)
            if collector is None:
                return {"ok": True, "synced": False, "reason": "no_game", "state": self.state()}
            was_running = running
            try:
                self._scan_with_collector(collector, full=True)
                synced = bool(self._flush_pending(manual=True))
            finally:
                if not was_running:
                    self._close_collector(collector)
                    with self._lock:
                        self._collector = None
                        self._pid = None
                        self._window_title = None
                        if self._phase == "scanning":
                            self._phase = "stopped"
            return {"ok": True, "synced": synced,
                    "reason": "scanned" if synced else "no_change", "state": self.state()}

    def _find_game(self):
        try:
            found = self._finder(self.title_part)
        except Exception:
            return None
        if isinstance(found, dict):
            pid = found.get("pid")
            try:
                pid = int(pid) if pid is not None else None
            except (TypeError, ValueError):
                pid = None
            if pid:
                title = found.get("title")
                return pid, title if isinstance(title, str) and title.strip() else None
            return None
        try:
            return (int(found), None) if found else None
        except (TypeError, ValueError):
            return None

    def _make_collector(self, pid, title=None):
        collector = self._collector_factory(pid, ROSTER_COMMANDS)
        with self._lock:
            self._collector = collector
            self._pid = int(getattr(collector, "pid", None) or pid)
            if title:
                self._window_title = title
        return collector

    def _close_collector(self, collector):
        stop = getattr(collector, "stop", None)
        if callable(stop):
            try:
                stop(timeout=2.0)
            except TypeError:
                try:
                    stop()
                except Exception:
                    pass
            except Exception:
                pass

    def _note_pack_reset(self):
        with self._lock:
            self._pack_hashes = set()
            self._multi_pack_note = False

    def _advance_scan_seq(self):
        """后台线程完成一拍扫描/探测后自增序号并通知等待中的 scan_now（持 _lock 调用）。"""
        with self._cond:
            self._scan_seq += 1
            self._cond.notify_all()

    def _sleep_or_stop(self, stop_event, seconds):
        """在 _wake 上睡满 seconds；被 scan_now/stop 唤醒后清 _wake 并报告是否应停。返回 True=应停。"""
        self._wake.wait(max(0.0, float(seconds)))
        self._wake.clear()
        return stop_event.is_set()

    def _run(self, stop_event):
        collector = None
        try:
            while not stop_event.is_set():
                if collector is None:
                    found = self._find_game()
                    if found is None:
                        with self._lock:
                            if not stop_event.is_set():
                                self._phase = "waiting_game"
                                self._pid = None
                                self._window_title = None
                        self._advance_scan_seq()
                        if self._sleep_or_stop(stop_event, self.idle_poll):
                            break
                        continue
                    pid, title = found
                    self._note_pack_reset()
                    try:
                        collector = self._make_collector(pid, title)
                    except Exception as exc:
                        self._set_error("创建内存采集器失败：%s" % exc)
                        return
                    with self._lock:
                        self._phase = "watching"
                ticks = 0
                while not stop_event.is_set():
                    ticks += 1
                    with self._lock:
                        force = self._force_full
                        self._force_full = False
                    full = force or (ticks == 1) or (ticks % max(1, DEFAULT_FULL_EVERY) == 1)
                    try:
                        frames = self._scan_once(collector, full=full)
                    except Exception:
                        self._close_collector(collector)
                        collector = None
                        with self._lock:
                            self._collector = None
                            self._pid = None
                            self._window_title = None
                            if not stop_event.is_set():
                                self._phase = "waiting_game"
                                self._error = None
                        self._advance_scan_seq()
                        break
                    self._absorb_frames(frames)
                    self._advance_scan_seq()
                    if self._sleep_or_stop(stop_event, self.poll):
                        break
                    # 正常睡满到期走防抖判定；被 scan_now 唤醒时序号已推进，由其接续手动落盘。
                    self._maybe_flush()
        except Exception as exc:
            if not stop_event.is_set():
                self._set_error("内存自动同步失败：%s" % exc)
        finally:
            if collector is not None:
                self._close_collector(collector)
            with self._lock:
                self._collector = None
                self._running = False
                if self._thread is threading.current_thread():
                    self._thread = None
                if self._phase not in ("error", "unsupported"):
                    self._phase = "stopped"
                self._pid = None
                self._window_title = None

    def _scan_once(self, collector, full=False):
        scan = getattr(collector, "scan_once", None)
        if not callable(scan):
            scan = getattr(collector, "poll", None)
        if not callable(scan):
            raise RuntimeError("采集器没有 scan_once()/poll() 方法")
        batch = scan(full=True) if (full and _accepts_full(scan)) else scan()
        if isinstance(batch, dict):
            for key in ("messages", "items", "frames"):
                if isinstance(batch.get(key), list):
                    return batch[key]
            return []
        return batch if isinstance(batch, list) else []

    def _scan_with_collector(self, collector, full=True):
        return self._absorb_frames(self._scan_once(collector, full=full))

    def _absorb_frames(self, frames):
        packs, messages = [], []
        for item in frames or ():
            msg = item.get("message") if isinstance(item, dict) else item
            if isinstance(msg, dict):
                messages.append(msg)
                if msg.get("_cmd") == "2_1_10":
                    packs.append(msg)
        absorbed_any = False
        hashes = set()
        for msg in packs:
            try:
                text = json.dumps(msg.get("pl"), sort_keys=True, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                text = repr(msg.get("pl"))
            hashes.add(hashlib.sha1(text.encode("utf-8")).hexdigest())
        with self._lock:
            self._stats["frames"] += len(messages)
            self._stats["scans"] += 1
            self._last_scan_at = _now_iso()
            if self._phase not in ("error", "unsupported"):
                self._phase = "watching"
            if len(hashes) >= 2:
                self._pack_hashes = set(hashes)
                self._multi_pack_note = True
            elif packs:
                self._pack_hashes = set(hashes)
                self._multi_pack_note = False
        if not messages:
            return
        records, warehouse, warnings = extract_pet_records_from_messages(messages)
        if not records and warehouse is None:
            if warnings:
                with self._lock:
                    for w in warnings[-3:]:
                        if w not in self._notes:
                            self._notes.append(w)
            return
        with self._lock:
            for raw, source in records:
                self._pending.append((raw, source))
                self._stats["pack_seen" if source == "背包" else "warehouse_seen"] += 1
            if warehouse is not None:
                self._pending_warehouse = warehouse
            # 防抖续窗：每吸收到新帧都把到期时刻往后推 debounce，窗口内多批只攒不写。
            self._pending_since = time.time()
            absorbed_any = True
            for w in warnings:
                if w not in self._notes:
                    self._notes.append(w)
        return absorbed_any

    def _maybe_flush(self, stop_event=None):
        # 防抖到期：自首次入缓冲已过 debounce 才落盘。本拍若又吸到新帧，
        # 下一拍空转时（无新帧）自然到期，把窗口内的多批合并为一次写盘。
        with self._lock:
            due = self._pending_since is not None and (time.time() - self._pending_since) >= self.debounce
            has = bool(self._pending or self._pending_warehouse is not None)
        if due and has:
            self._flush_pending(manual=False)

    def _get_decoder(self):
        with self._lock:
            if self._decoder is None:
                self._decoder = self._decoder_factory(self.cache_dir)
            return self._decoder

    def _flush_pending(self, manual=False):
        with self._lock:
            pending = list(self._pending)
            warehouse = self._pending_warehouse
            self._pending = []
            self._pending_warehouse = None
            self._pending_since = None
        if not pending and warehouse is None:
            return False
        with _write_lock_for(self.roster_path):
            try:
                return self._write_merged(pending, warehouse, manual=manual)
            except MergeError as exc:
                self._set_error(str(exc) + "。已有背包数据未被覆盖，请修复 output/roster.json 后再开启同步。")
                return False
            except Exception as exc:
                self._set_error("写入背包数据失败：%s" % exc)
                return False

    def _enrich(self, pets):
        decoder = self._get_decoder()
        method = getattr(decoder, "enriched_pets", None)
        if callable(method):
            return list(method(pets) or [])
        from roster_main import enrich
        warnings = []
        enrich(pets, getattr(decoder, "info", None) or {}, warnings)
        return warnings

    def _pending_for(self, warehouse, pets):
        decoder = self._get_decoder()
        method = getattr(decoder, "warehouse_pending", None)
        if callable(method):
            return method(warehouse, pets)
        from roster_main import warehouse_pending as _pending
        return _pending(warehouse, pets, getattr(decoder, "info", None) or {})

    def _write_json_atomic(self, merged_sorted, formation, code, decoded, version, source, seen_at,
                           history, new_pending_obj, warnings):
        # 顶层审查修复：直接在内存中构造与 roster_export.write_json 同构的 dict 并一次落盘，
        # 不再导入 roster_export（其顶层会拉 openpyxl 冷导入，Windows 下可能 >2s 拖垮冷启动快扫），
        # 也不再二次 load/dump 临时文件。captured_at 口径：write_json(captured_at=None)->None 时回退 seen_at，
        # 与原 _write_json_atomic 的回退行为一致。history/warehouse_pending 为 None 时不写该字段（同 write_json）。
        out_dir = os.path.dirname(self.roster_path)
        os.makedirs(out_dir, exist_ok=True)
        tmp_path = os.path.join(out_dir, ".roster.json.%d.%d.tmp" % (os.getpid(), threading.get_ident() % 100000))
        try:
            slot_rows = formation.get("slots") if isinstance(formation, dict) else None
            data = {
                "source": source,
                "captured_at": seen_at,
                "generated_at": seen_at,
                "resource_version": version,
                "count": len(merged_sorted),
                "pets": merged_sorted,
                "formation": None if slot_rows is None else {
                    "code": code, "decoded": decoded,
                    "slots": [_slot_json(s) for s in slot_rows]},
                "warnings": warnings,
            }
            if history is not None:
                data["history"] = history
            if new_pending_obj is not None:
                data["warehouse_pending"] = new_pending_obj
            with open(tmp_path, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2, default=_bytes_to_hex)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_path, self.roster_path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def _write_merged(self, pending, warehouse, manual=False):
        new_pets = []
        for raw, source in pending:
            pet, _w = parse_pet(raw)
            pet["source"] = source
            new_pets.append(pet)
        order, latest = [], {}
        for pet in new_pets:
            iid = pet.get("instance_id")
            if iid not in latest:
                order.append(iid)
            latest[iid] = pet
        new_pets = [latest[iid] for iid in order]
        if not new_pets and warehouse is None:
            return False
        warnings_extra = self._enrich(new_pets) if new_pets else []
        seen_at = _now_iso()
        old = load_previous(self.roster_path)
        old_by_id = {p.get("instance_id"): p for p in (old or {}).get("pets") or []}
        content_changed = False
        for pet in new_pets:
            cur = old_by_id.get(pet.get("instance_id"))
            if cur is None or _changed_key(cur) != _changed_key(pet):
                content_changed = True
                break
        new_pending_obj, pending_changed = None, False
        if warehouse is not None:
            preview, _st = merge_pets(list((old or {}).get("pets") or []), new_pets, seen_at,
                                      (old or {}).get("captured_at") if old else None)
            # _pending_for 假解码器没有 info 时退回本体自身：把 preview 的 base_name 映射补进 info，
            # 保证「带 [灵初] 前缀的本体」过滤与真实图鉴口径一致（单测假解码器走这条）。
            base_info = {}
            for _p in preview:
                try:
                    base_info[int(_p.get("base_race_id"))] = {"name": _p.get("base_name") or ""}
                except (TypeError, ValueError):
                    pass
            decoder_obj = self._get_decoder()
            if not getattr(decoder_obj, "info", None) and not callable(getattr(decoder_obj, "warehouse_pending", None)):
                decoder_obj.info = base_info  # type: ignore[attr-defined]
            new_pending_obj = {"captured_at": seen_at, "pets": self._pending_for(warehouse, preview)}
            pending_changed = ((old or {}).get("warehouse_pending") or {}).get("pets") != new_pending_obj["pets"]
        elif old is not None and (old.get("warehouse_pending") or {}).get("pets"):
            got = {p.get("instance_id") for p in new_pets}
            kept = [it for it in old["warehouse_pending"].get("pets") or [] if it.get("instance_id") not in got]
            new_pending_obj = dict(old["warehouse_pending"])
            new_pending_obj["pets"] = kept
            pending_changed = kept != (old["warehouse_pending"].get("pets") or [])
        refresh_only = False
        if manual and not content_changed and not pending_changed and old is not None:
            gen = _parse_iso(old.get("generated_at") or old.get("captured_at"))
            from_pack = any(s == "背包" for _r, s in pending)
            age = (datetime.datetime.now() - gen).total_seconds() if gen else None
            # 解析不出时间不等于过期：磁盘时间不可读时不要为了刷新而写盘（避免无变化也涨 mtime）。
            refresh_only = bool(from_pack and age is not None and age >= MANUAL_REFRESH_SECONDS)
        if not content_changed and not pending_changed and not refresh_only and old is not None:
            return False
        if old is not None:
            merged, stats = merge_pets(old.get("pets") or [], new_pets, seen_at, old.get("captured_at"))
            history = merge_history(old)
            if content_changed or pending_changed:
                history = history + [{"source": "memlive", "captured_at": seen_at, "count": len(new_pets),
                                      "pack": sum(1 for p in new_pets if p.get("source") == "背包"),
                                      "warehouse": sum(1 for p in new_pets if p.get("source") == "仓库")}]
                # 只裁 memlive 条目：pktmon 历史原样保留且顺序不变（按出现序插入新条目）。
                mem_pos = [i for i, h in enumerate(history) if h.get("source") == "memlive"]
                if len(mem_pos) > HISTORY_LIMIT:
                    drop = set(mem_pos[:len(mem_pos) - HISTORY_LIMIT])
                    history = [h for i, h in enumerate(history) if i not in drop]
            formation = old.get("formation") if isinstance(old.get("formation"), dict) else None
            slots = formation
            code = formation.get("code") if formation else None
            decoded = formation.get("decoded") if formation else None
            source = old.get("source")
            version = old.get("resource_version")
        else:
            merged, stats = merge_pets([], new_pets, seen_at, None)
            history = [{"source": "memlive", "captured_at": seen_at, "count": len(new_pets),
                        "pack": sum(1 for p in new_pets if p.get("source") == "背包"),
                        "warehouse": sum(1 for p in new_pets if p.get("source") == "仓库")}]
            slots = code = decoded = None
            source = "memlive"
            version = None
            try:
                version = getattr(self._get_decoder(), "version", None)
            except Exception:
                version = None
        if new_pending_obj is None and old is not None:
            new_pending_obj = old.get("warehouse_pending")
        merged_sorted = sorted(merged, key=lambda p: p.get("power") or 0, reverse=True)
        self._write_json_atomic(merged_sorted, slots, code, decoded, version, source, seen_at,
                                history, new_pending_obj, list(warnings_extra))
        summary = "本次更新 %d 只、新增 %d 只（背包 %d / 仓库 %d），保留未变动 %d 只" % (
            stats.get("updated", 0), stats.get("added", 0),
            sum(1 for p in new_pets if p.get("source") == "背包"),
            sum(1 for p in new_pets if p.get("source") == "仓库"), stats.get("kept", 0))
        with self._lock:
            self._stats["writes"] += 1
            self._stats["updated"] += int(stats.get("updated", 0))
            self._stats["added"] += int(stats.get("added", 0))
            self._last_sync_at = seen_at
            self._last_summary = summary
            if self._phase == "error":
                self._phase = "watching" if self._pid else "waiting_game"
                self._error = None
        return True
