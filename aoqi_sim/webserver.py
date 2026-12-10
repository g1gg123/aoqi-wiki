"""战报重放查看器与试用模拟器的 HTTP 层：只读接口转给 webdata，静态文件来自 web/。只监听 127.0.0.1。

模拟接口（`/api/catalog`、`/api/simulate` 等）由 `SimContext` 提供官方资源：第一次用到时加载并常驻，
加载失败只影响模拟接口（503），查看器不受影响。
"""
import base64
import calendar
import copy
import datetime
import functools
import inspect
import json
import logging
import math
import mimetypes
import os
import re
import secrets
import shutil
import socketserver
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from aoqi_client.formation_code import FormationCodeError, decode, encode
from aoqi_client.gamemsg import MessageError
from aoqi_client.panel import PanelError, template_key
from aoqi_client.pcap import PcapError
from aoqi_client.summon import base_race

from . import arena as arena_mod
from . import arena_config
from . import arena_jobs
from . import avatar_jobs
from . import forms as forms_mod
from . import model_jobs, model_sync
from . import recommend_eval as recommend_eval_mod
from . import recommend_jobs as recommend_jobs_mod
from . import recommend_sweep as recommend_sweep_mod
from . import roster_jobs
from . import trial_replay, webdata, webjobs
from .lineup import (PVP_SCENES, SCENE_LINEUPS, SIDE_NAMES, WHITEBOARD_RACE, LineupError,
                     _summon_pairs, lineup_from_opponent, trial_input)
from .model import PANEL_KEYS
from .trial_replay import TrialReplayError
from .webdata import WebDataError

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png"}
POST_LIMIT = 1024 * 1024                          # POST 请求体上限（规格第四节）
UPLOAD_LIMIT = 32 * 1024 * 1024                  # 试用战报上传请求体上限（32 MB）
UPLOAD_FILES = 20                                 # 每次上传文件数上限
STAGING_TTL = 86400                               # 暂存生命周期（1 天）
STAGING_TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")
TRIAL_SCENE = "精灵试用"
ENCODED_NOTE = "导出代码待游戏验证"
# 抓取任务的启动方式：None = 用各自的 default_runner（都会弹 UAC）；测试里 monkeypatch 成假函数。
# 两个工具都走 pktmon 抓包，所以同一时间只允许一个任务（见 _running_capture_job）。
ARENA_JOB_RUNNER = None
ROSTER_JOB_RUNNER = None

#: Phase 4 推荐/扫榜：规则配置文件路径与任务管理器（测试可注入）
RECOMMEND_RULES_PATH = None
RECOMMEND_MANAGER = None
#: M4：经验池目录（测试可注入 tmp_path）；None = 按 <program_dir>/data/pvp_experience。
RECOMMEND_EXPERIENCE_DIR = None
#: 建任务管理器时是否顺手创建经验池目录：**默认关**（避免只读场景/测试凭空造目录），
#: 真正落盘时 ExperienceLogger 会自己 makedirs。
EXPERIENCE_DIR_AUTOCREATE = False
_RECOMMEND_LOCK = threading.Lock()
_RECOMMEND_MANAGERS = {}
# 头像补齐任务的启动方式：None = avatar_jobs.default_runner（不需要管理员、无窗口）。
# 测试里 monkeypatch 成假函数，**绝不真起 FFDec、不触网**。
AVATAR_JOB_RUNNER = None
# 新精灵自动建模任务的启动方式：None = model_jobs.default_runner（不需要管理员、无窗口）。
# 测试里 monkeypatch 成假函数，**绝不真起子进程、绝不真调 dsh**。
MODEL_JOB_RUNNER = None
# 实时对手采集器单例：None = 第一次用到时按 `aoqi_sim.live.LiveWatcher` 建（**import 时不建线程**）。
# 测试里 monkeypatch 这个模块级变量（或 `_live_watcher`）换成假采集器。
LIVE_WATCHER = None
# 「查 → 建」的串行化：HTTP 层是多线程的，两个请求同时第一次进 `_live_watcher` 不能各建一个采集器
# （那会各起一个后台线程、泄漏一个）。与抓取任务的 `_START_LOCK` 同一写法。
_LIVE_LOCK = threading.Lock()
# 背包/仓库内存自动同步的测试优先钩子（方案 C）：非 None 时一律直接返回它（monkeypatch 注入的假同步）；
# 为 None 时按 (roster_path, cache_dir) 在 _ROSTER_LIVE_BY_KEY 里缓存各自实例，**绝不覆写本变量**，
# 这样多个 make_server（不同 roster_dir/cache_dir）不会串目录。**import 时不建线程**。
ROSTER_LIVE_SYNC = None
_ROSTER_LIVE_BY_KEY = {}
_ROSTER_LIVE_LOCK = threading.Lock()
_LOG = logging.getLogger(__name__)


class RawResponse(object):
    """自定义原始 HTTP 响应（如 CSV/JSONL 文件下载）。"""

    def __init__(self, body, content_type, headers=None, status=200):
        self.body = body
        self.content_type = content_type
        self.headers = headers or {}
        self.status = status


class NotFound(Exception):
    pass


class SimUnavailable(Exception):
    """模拟资源（官方 SWF、插件库等）不可用，对应 HTTP 503。"""


class SimContext(object):
    """试用模拟器的常驻资源：第一次用到时加载，之后复用；加载失败不影响查看器接口。"""

    def __init__(self, program_dir, cache_dir, game_port=8001, loader=None, roster_dir=None, capture_dir=None):
        self.program_dir, self.cache_dir, self.game_port = program_dir, cache_dir, game_port
        # 只读资产可以指向别处（在工作树里运行、资产在另一个目录）：写操作仍只落在 <root>/sim/web/
        self.roster_dir = roster_dir or program_dir
        self.capture_dir = capture_dir or program_dir
        self._loader = loader or self._default_loader
        self._lock = threading.Lock()
        self._loaded = None
        self._plugins = self._presets = self._pairs = None
        self.summon_warning = None
        # 热重载：自动建模写出新插件后，不重启服务就让它生效（见 reload / reload_if_needed）
        self._reload_version = 0
        self._reloaded_job_id = None
        self._last_reloaded_at = None

    def _default_loader(self):
        from aoqi_client.resources import Downloader, fetch_all

        from .sources import KEYS, load_sources
        files = fetch_all(Downloader(self.cache_dir), keys=KEYS).files
        return load_sources(files), files

    def _load(self):
        with self._lock:
            if self._loaded is None:
                try:
                    self._loaded = self._loader()
                except Exception as e:
                    raise SimUnavailable("模拟资源加载失败（需要能访问官方资源或已有缓存）：%s" % e)
            return self._loaded

    def src(self):
        return self._load()[0]

    def loaded_src(self):
        """已经加载好的官方资源；**还没加载过时返回 None**（不触发加载、不抛异常）。

        给「资源可用就顺手多做一点、不可用也绝不能变慢」的接口用（例如 `/api/arena/defend`
        的「只用本体」代码与名字、`/api/formation/encode` 的提示）。
        """
        loaded = self._loaded
        return loaded[0] if loaded else None

    def files(self):
        return self._load()[1]

    def plugins(self):
        if self._plugins is None:
            from .plugins import PluginError, load_dir
            try:
                self._plugins = load_dir(os.path.join(self.program_dir, "plugins"))
            except PluginError as e:
                raise SimUnavailable("插件库加载失败（plugins/ 目录）：%s" % e)
        return self._plugins

    def presets(self):
        if self._presets is None:
            from .presets import PresetError, load_presets
            try:
                self._presets = load_presets(os.path.join(self.program_dir, "presets"))
            except PresetError as e:
                raise SimUnavailable("场景预设加载失败（presets/ 目录）：%s" % e)
        return self._presets

    def handler_races(self):
        from .handlers import load_handlers
        return set(load_handlers())

    def atlas(self):
        from aoqi_client.summon import build_atlas, load_power_coeffs
        swf = (self.files() or {}).get("petdataservice")
        if swf is None:
            raise SimUnavailable("召唤表不可用（缺少 petdataservice）")
        return build_atlas(load_power_coeffs(swf), self.src()["dictionary"])

    def summon_pairs(self):
        """{(主本体, 契约本体)}；召唤表不可用时返回 None（跳过契约合法性检查）并记一次警告。"""
        if self._pairs is None:
            try:
                self._pairs = {(m, c) for m, row in self.atlas()["summoners"].items() for c in row}
            except Exception as e:
                self._pairs = False
                self.summon_warning = "召唤表不可用，跳过契约合法性检查：%s" % e
        return self._pairs or None

    def reload_state(self):
        """热重载的即时状态（网页据此判断「刚写的插件生效了没有」）。"""
        return {"version": self._reload_version, "job_id": self._reloaded_job_id,
                "reloaded_at": self._last_reloaded_at}

    def reload(self, include_sources=True, job_id=None):
        """清掉常驻缓存并**就地重载插件注册表**（自动建模后不用重启网页服务）。

        - `include_sources=True` 时连官方资源一起丢掉（资源版本可能变了，下次调用重新解析）；
        - 插件注册表当场重载：`assemble.reload_spirit_registries` 与 `heroes.reload_hero_registry`，
          新写的 `plugins/spirits|hero|entries` JSON 立刻生效；
        - 目录不存在（测试里的临时 `program_dir`、只起查看器）时**安全回退**到默认插件布局；
        - 重载失败只记警告并保留旧注册表，绝不因为重载失败把服务打挂。
        返回 `reload_state()`。
        """
        from .assemble import reload_spirit_registries
        from .heroes import reload_hero_registry

        program = os.path.abspath(self.program_dir)
        spirits_dir = os.path.join(program, "plugins", "spirits")
        hero_dir = os.path.join(program, "plugins", "hero")
        with self._lock:
            self._plugins = None
            self._presets = None
            self._pairs = None
            self.summon_warning = None
            if include_sources:
                self._loaded = None
            try:
                reload_spirit_registries(spirits_dir if os.path.isdir(spirits_dir) else None)
            except Exception as exc:                      # noqa: BLE001 - 重载失败保留旧注册表
                _LOG.warning("重载精灵插件注册表失败（保留旧注册表）：%s", exc)
            try:
                reload_hero_registry(hero_dir if os.path.isdir(hero_dir) else None)
            except Exception as exc:                      # noqa: BLE001 - 同上
                _LOG.warning("重载英雄技插件注册表失败（保留旧注册表）：%s", exc)
            self._reload_version += 1
            self._reloaded_job_id = job_id
            self._last_reloaded_at = time.time()
            return self.reload_state()

    def reload_if_needed(self, job_id, should_reload):
        """有该重载的新任务、且这个任务还没重载过时自动重载一次；否则只返回当前状态。"""
        if should_reload and job_id and job_id != self._reloaded_job_id:
            return self.reload(include_sources=True, job_id=job_id)
        return self.reload_state()


def _skill_no(pet, field):
    """图鉴里的技能号：取不到或为 0 时返回 None（前端下拉用「不指定」表示）。"""
    try:
        value = int(pet.get(field) or 0)
    except (TypeError, ValueError):
        return None
    return value or None


# ---------------------------------------------------------------- 查询参数与校验

EXTRA_KEY = re.compile(r"^[pa][0-8]$")
ROLE_ALIASES = {"主": "主", "main": "主", "契约": "契约", "contract": "契约", "召唤": "召唤",
                "summon": "召唤", "神使": "神使", "servant": "神使", "书灵": "神使", "link": "link", "天觉召唤": "link"}
# 手工覆盖允许写的字段：与引擎面板字段一致（model.PANEL_KEYS）
OVERRIDE_FIELDS = tuple(PANEL_KEYS)
# 单位插件允许的前缀（与 lineup.UNIT_PLUGIN_PREFIXES 同一口径）；场景插件只能走 scene_plugins_add/off
UNIT_PLUGIN_PREFIXES = ("词条:", "星神:", "星灵:", "元魂:", "精灵:", "子句:")


def _unit_plugin_prefixes():
    """取 lineup 里的前缀表（Lead 维护的同一份规则），取不到时用本模块的兜底表。"""
    from . import lineup
    return tuple(getattr(lineup, "UNIT_PLUGIN_PREFIXES", None) or UNIT_PLUGIN_PREFIXES)


def _flat_query(query):
    """查询参数 → 每项取第一个值（`jobs.parse_filter` 等按字符串读参数）。

    `parse_qs` 给的是「名 → 值列表」；已经是字符串的输入原样保留，所以可以重复调用。
    """
    out = {}
    for key, value in (query or {}).items():
        if isinstance(value, (list, tuple)):
            if value:
                out[key] = value[0]
        else:
            out[key] = value
    return out


def _first(query, name):
    """查询参数取第一个值：`parse_qs` 给的是列表，直接 str() 会带上方括号。"""
    value = (query or {}).get(name)
    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    return value


def _int_arg(query, name, label, low=None, high=None, default=None):
    """查询参数里的整数：缺省返回 default（默认 None）；不是整数或超出范围时报中文 400。"""
    raw = _first(query, name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise WebDataError("%s 应为整数：%s" % (label, raw))
    if low is not None and value < low or high is not None and value > high:
        raise WebDataError("%s 应在 %s～%s 之间：%s" % (label, low, high, value))
    return value


def _json_arg(query, name, label=None):
    """查询参数里的 JSON（字符串）→ 对象/数组；缺省返回 None；不是合法 JSON 时报中文 400。"""
    raw = _first(query, name)
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError) as e:
        raise WebDataError("%s 应为 JSON：%s" % (label or name, e))


def _signature_params(func):
    try:
        return inspect.signature(func).parameters
    except (TypeError, ValueError):
        return {}


def _supported_kwargs(func, wanted):
    """只挑目标函数签名里存在的关键字参数（Lead 并行接线期间的兼容层）。

    旧签名（没有这些参数）时对应的项会被丢掉，调用方据此追加警告，不静默改语义。
    """
    params = _signature_params(func)
    if not params:
        return {}
    if any(item.kind == inspect.Parameter.VAR_KEYWORD for item in params.values()):
        return dict(wanted)
    return {key: value for key, value in wanted.items() if key in params}


def _override_number(value):
    """手工覆盖的单个数值：接受整数、整数值浮点或整数值字符串；拒绝布尔、负数、非整数、NaN/无穷。"""
    if isinstance(value, bool):
        raise ValueError("不能是布尔值")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            value = float(text)
        except ValueError:
            raise ValueError("不是数值：%r" % (value,))
    if isinstance(value, int):
        return value
    if not isinstance(value, float) or not math.isfinite(value):
        raise ValueError("必须是有限数值：%r" % (value,))
    if value < 0:
        raise ValueError("不能为负数：%s" % value)
    if value != int(value):
        raise ValueError("必须是整数：%s" % value)
    return int(value)


def _checked_override(value, where):
    """panel_override 校验：只接受面板字段的有限非负整数；空值表示清除覆盖（不是 0）。"""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("%s 的 panel_override 应为对象" % where)
    out = {}
    for key, raw in value.items():
        if key not in OVERRIDE_FIELDS:
            raise ValueError("%s 的 panel_override 有未知字段 %s（可用：%s）"
                             % (where, key, "、".join(OVERRIDE_FIELDS)))
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue                                  # 空值 = 清除覆盖，不写进面板
        try:
            number = _override_number(raw)
        except ValueError as e:
            raise ValueError("%s 的 panel_override.%s %s" % (where, key, e))
        if number is not None:
            out[key] = number
    return out


def _checked_extras(extras, name):
    """extras 结构与范围校验；返回 (规范化后的 extras, 中文错误列表)。

    只做结构与范围校验（键名、类型、插件清单去重、覆盖数值、方案序号），
    格子是否真的有精灵、身份去重、资格与方案内容由 lineup 的权威校验负责。
    """
    from .scheme import SCHEME_COUNT
    if extras is None:
        return {}, []
    if not isinstance(extras, dict):
        return {}, ["%s：extras 应为对象（现为 %r）" % (name, extras)]
    out, errors = {}, []
    for key, value in extras.items():
        if not isinstance(key, str) or not EXTRA_KEY.match(key):
            errors.append("%s：附加项 %r 的键应为 p0–p8（主精灵）或 a0–a8（关联位）" % (name, key))
            continue
        where = "%s %d 号格%s" % (name, int(key[1:]), "关联位" if key[0] == "a" else "")
        if not isinstance(value, dict):
            errors.append("%s：附加项应为对象（现为 %r）" % (where, value))
            continue
        item = dict(value)
        for field in ("plugins_add", "plugins_remove", "plugins"):
            if field not in item:
                continue
            ids = item[field]
            if not isinstance(ids, list) or not all(isinstance(x, str) and x.strip() for x in ids):
                errors.append("%s 的 %s 应为插件 ID 字符串列表" % (where, field))
                continue
            ids = list(dict.fromkeys(x.strip() for x in ids))               # 同项去重（P01）
            # 种类校验（P01「错误种类拒绝」）：场景插件只能走 scene_plugins_add/off
            for pid in ids:
                if pid.startswith("场景:"):
                    errors.append("%s 的 %s 里的 %s 是场景插件，不能作为单位插件（单位插件只支持 %s 开头的"
                                  "养成/词条插件；场景插件请用 scene_plugins_add/scene_plugins_off）"
                                  % (where, field, pid, "／".join(_unit_plugin_prefixes())))
            item[field] = [pid for pid in ids if not pid.startswith("场景:")]
        if "panel_override" in item:
            try:
                item["panel_override"] = _checked_override(item["panel_override"], where)
            except ValueError as e:
                errors.append(str(e))
        if "schemes" in item:
            schemes = item["schemes"]
            if not isinstance(schemes, list) or len(schemes) > SCHEME_COUNT:
                errors.append("%s 的 schemes 应为最多 %d 项的对象列表" % (where, SCHEME_COUNT))
            elif not all(x is None or isinstance(x, dict) for x in schemes):
                errors.append("%s 的 schemes 里每项应为养成方案对象或 null" % where)
        if "scheme" in item:
            index = item["scheme"]
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < SCHEME_COUNT:
                errors.append("%s 的 scheme 应为 0–%d 的方案序号" % (where, SCHEME_COUNT - 1))
        if "whiteboard" in item and not isinstance(item["whiteboard"], dict):
            errors.append("%s 的 whiteboard 应为面板对象" % where)
        out[key] = item
    return out, errors


def _checked_side(side, team):
    """校验并规范化一方阵容里本轮新增的字段：阵型加成、场景插件开关、单位 extras。

    不合法时抛 LineupError（中文、带左右阵与格号）；合法时返回规范化副本。
    """
    name = SIDE_NAMES[team]
    errors = []
    out = dict(side)
    affix = side.get("affix", 0)
    if isinstance(affix, bool) or not isinstance(affix, int) or not 0 <= affix <= 9:
        errors.append("%s：阵型加成 affix 应为 0–9 的整数（现为 %r）" % (name, affix))
    else:
        out["affix"] = affix
    for field in ("scene_plugins_off", "scene_plugins_add"):
        value = side.get(field) or []
        if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
            errors.append("%s：%s 应为场景插件 ID 字符串列表" % (name, field))
            continue
        out[field] = list(dict.fromkeys(x.strip() for x in value))
    extras, extra_errors = _checked_extras(side.get("extras"), name)
    errors += extra_errors
    out["extras"] = extras
    if errors:
        raise LineupError("布阵不合法", errors)
    return out


def _table_record(src, table):
    """来源清单里的某张配置表记录（`src["provenance"]["tables"]`）。"""
    for record in ((src or {}).get("provenance") or {}).get("tables") or []:
        if isinstance(record, dict) and record.get("table") == table:
            return record
    return None


def _roster_powers(sim):
    """背包导出里的真实等级/战斗力/极限战斗力（按本体合并，多实例取最大值）。

    读不到背包导出时返回 None：前端显示「未知」，不能伪造（图鉴里的默认极限战斗力 100 不采用）。
    """
    try:
        data = _roster_file(sim)
    except (NotFound, WebDataError):
        return None
    dictionary = sim.src().get("dictionary") or {}
    out = {}
    for pet in data.get("pets") or []:
        if not isinstance(pet, dict):
            continue
        try:
            race = int(pet.get("race_id"))
        except (TypeError, ValueError):
            continue
        item = out.setdefault(base_race(race, dictionary), {})
        for field, source in (("level", "level"), ("power", "power"), ("power_max", "power_max")):
            value = pet.get(source)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            item[field] = max(item.get(field) or 0, int(value))
    return out or None


# ================================================================ 官方新品顺序（2026-10-29 t1 调研 §9）
#
# 排序键**全部来自官方图鉴字段**，不按 raceId 猜时间：
#   ① `dictionaryId`：官方图鉴序号（0–9999），数值越大越新。`999` 是官方「未入序」哨兵
#      （全部「(旧)」重复条目、活动/BOSS/副本条目都是它），0 / 缺失 / 脏值同口径排最后。
#   ② `onlineDate`：同批内的官方排期日期。**全库只有 23 条有值**，空串的语义是「常驻、无排期」，
#      不是「最新」——所以它只作同批次键，且空 = 0（同批里没写日期的排在写了日期的后面）。
#   ③ `raceId`：纯兜底，保证同一序号、同一日期（或都为空）时顺序确定。
# 客户端**不读** `dictionaryId`（反编译 0 命中），它是服务器下发的图鉴序号；本顺序是「官方新品优先」的
# 展示口径，不是游戏内排序。只用 `onlineDate` 倒序会出错：7090（2026/2/20）会被顶到 7664（2026-10）前面。
DICTIONARY_SENTINEL = 999
CATALOG_ORDERS = ("freshness", "race")
FRESHNESS_TEXT = "官方新品顺序：图鉴序号（dictionaryId）倒序 → 同批按 onlineDate 倒序 → raceId 倒序"
RACE_ORDER_TEXT = "raceId 升序（旧口径，仅用于对照）"
LEGACY_ORDER_TEXT = "旧数据兜底：整份图鉴没有任何官方图鉴序号（dictionaryId），按 raceId 升序（与原接口一致）"
_ONLINE_DATE_FORMATS = ("%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M", "%Y/%m/%d", "%Y-%m-%d")


def _dictionary_seq(value):
    """官方图鉴序号 → 排序用整数：`999` 哨兵与 0/缺失/脏值一律 0（排最后），其余原样。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    if number == DICTIONARY_SENTINEL or number < 0:
        return 0
    return number


def _online_date_ms(text):
    """官方排期日期 → epoch 毫秒（UTC 口径，与机器时区无关）；空 = 0；解析不了 = 0。"""
    raw = str(text or "").strip()
    if not raw:
        return 0
    for fmt in _ONLINE_DATE_FORMATS:
        try:
            stamp = datetime.datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return calendar.timegm(stamp.timetuple()) * 1000
    return 0


def _freshness_of(pet, race):
    """图鉴一条记录 → 官方新品顺序键 `[dictionary_id, online_date_ms, race_id]`（大在前）。"""
    did = _dictionary_seq((pet or {}).get("dictionaryId"))
    date_text = str((pet or {}).get("onlineDate") or "").strip()
    return [did, _online_date_ms(date_text), int(race)], date_text


def _catalog_order(query):
    """`?sort=` → 排序口径（默认官方新品顺序；`race` 保留旧 raceId 升序，未知值 400）。"""
    raw = str(query.get("sort") or "").strip() or "freshness"
    if raw not in CATALOG_ORDERS:
        raise WebDataError("sort 只支持 freshness（官方新品顺序，默认）或 race（raceId 升序）：%s" % raw)
    return raw


def _catalog_order_meta(order_by, pets, fallback=None):
    """响应里的排序声明：口径、三层键、哨兵值，以及排不了序的官方字段（不静默当 0）。"""
    warnings = []
    for pet in pets:
        text = str(pet.get("online_date") or "").strip()
        if text and not pet.get("online_date_ms"):
            warnings.append("raceId %s 的 onlineDate「%s」无法按官方格式解析，同批次键按空日期处理"
                            % (pet.get("race_id"), text))
    if fallback == "legacy_race":
        text = LEGACY_ORDER_TEXT
    elif order_by == "freshness":
        text = FRESHNESS_TEXT
    else:
        text = RACE_ORDER_TEXT
    return {"by": order_by, "primary": "dictionary_id", "secondary": "online_date",
            "tertiary": "race_id", "descending": order_by == "freshness" and not fallback,
            "sentinel_dictionary_id": DICTIONARY_SENTINEL, "fallback": fallback, "text": text,
            "warnings": warnings[:20], "warning_count": len(warnings)}


def _catalog_row(src, race, powers, job_types, configs, dictionary, scheme_mod):
    """图鉴一条记录 → 布阵格与精灵库共用的显示元信息（保持旧字段兼容，只做新增）。

    `element` 是属性编号（旧字段）；`element_name` / `element_known` 是布阵格要显示的中文全称与
    「是否认得」；职业同时给旧字段（`job_codes` / `job_groups` / `base_job` / `attack`）与显示口径
    `special_jobs`（**全部**特殊职业，按官方名称去重别名）、`dual_groups`（双职只作补充标签）。

    `job_names` 是**官方原名**（筛选与配置核对依赖它，不能改）；`job_display_names` 是游戏界面
    显示名（按 `jobs.display_job_name` 逐个编号映射，例如 19/20 显示「元素师」），精灵库副标题用它。

    `dictionary_id` / `online_date` / `online_date_ms` / `freshness` 是官方新品顺序的三个输入
    （见上方 `DICTIONARY_SENTINEL` 段）：`dictionary_id` 保留官方原值（999 = 未入序哨兵），
    `freshness` 是归一化后的 `[序号, 日期毫秒, raceId]`；前端只按后端给好的顺序渲染，
    不再自行按 raceId 排序。
    """
    from . import jobs
    from .transform import self_element_skill_no, element_skill_no
    pet = dictionary.get(str(race)) or {}
    freshness, date_text = _freshness_of(pet, race)
    name = pet.get("orgName") or pet.get("name") or ""
    info = jobs.pet_jobs(pet.get("job"), job_types)
    shown = jobs.display_jobs(pet.get("job"), job_types)
    base = int(pet.get("groupRaceId") or 0) or race
    element = pet.get("attributes")
    cfg = src.get("cfg")
    # 形态（自由切换）：分组读官方 FORM_CONF；皮肤按本体显示形态（6577 是 6576 的皮肤 → 显示「空」）。
    # `form_identity` = 组内最小 raceId，供前端「同一形态组算同一本体」的去重；不在组里为 null。
    form_groups = src.get("form_groups") or []
    form_race = race if forms_mod.form_identity(race, form_groups) is not None else base
    forms = forms_mod.forms_of(form_race, form_groups)
    entry = {"race_id": race, "base_race_id": base, "name": name,
             "form": forms_mod.form_label(form_race, form_groups),
             "forms": [{"race_id": item["race_id"], "label": item["label"]} for item in forms],
             "form_identity": forms_mod.form_identity(form_race, form_groups),
             "element": element, "element_name": jobs.element_name(element),
             "element_known": jobs.element_name(element) is not None,
             "job": pet.get("job"), "sex": pet.get("sex"),
             "has_template5": template_key(race, dictionary) in configs,
             "is_whiteboard": race == WHITEBOARD_RACE,
             "psychic_skill": _skill_no(pet, "psychicsSkillNo"),
             "hero_skill": _skill_no(pet, "heroSkillNo"),
             # 元能技（元素技/赋能技，官方类型 0/1）与幻元技（官方类型 2）技能号
             "element_skill": element_skill_no(src, race),
             "self_element_skill": self_element_skill_no(src, race),
             "job_codes": info["codes"], "job_groups": info["groups"], "attack": info["attack"],
             "base_job": shown["base"], "base_job_known": shown["base"] is not None,
             "job_names": info["names"],
             "job_display_names": [jobs.display_job_name(code, job_types) for code in info["codes"]],
             "special_jobs": shown["special"],
             "special_names": shown["special_names"], "dual_groups": shown["dual"],
             "job_known": shown["known"], "unknown_job_codes": shown["unknown"],
             "stargod_slot_max_level": _int_of(pet.get("stargodSlotMaxLevel")),
             "astrolabe_slot_count": len(scheme_mod.astrolabe_slots(src, race, cfg)),
             "badge_slot_count": len(scheme_mod.badge_slots(src, race, cfg)),
             # 官方新品顺序（t1 调研 §9）：`dictionary_id` 是**官方原值**（999 = 「未入序」哨兵），
             # `freshness` 是归一化后的三段排序键；前端只读 `freshness`/后端排好的顺序。
             "dictionary_id": _int_of(pet.get("dictionaryId")), "online_date": date_text,
             "online_date_ms": freshness[1], "freshness": freshness}
    if powers and base in powers:
        entry.update(powers[base])                      # level/power/power_max：只有背包单位有真实值
    return entry


def _dictionary_has_sequence(dictionary):
    """整份图鉴里是否存在任何官方图鉴序号（`dictionaryId` 归一化后非 0）。

    兜底判断必须看**过滤前**的全量图鉴：只有整份数据都没有序号（纯旧数据 / 合成数据）时才算
    「没有谁更新可言」，这时才退回原接口的 raceId 升序。某个筛选子集恰好全是哨兵（例如 `?q=旧`）
    不代表整份数据没有序号——子集仍按全量 freshness 排序，筛选结果才是全量顺序的子序列。
    """
    for pet in (dictionary or {}).values():
        if _dictionary_seq((pet or {}).get("dictionaryId")):
            return True
    return False


def _catalog(sim, query):
    """图鉴里全部 [灵初] 记录（含白板），默认按**官方新品顺序**（新出在前）。

    排序口径见 `_freshness_of`：`dictionaryId` 倒序（999 哨兵 → 0 排最后）→ 同批 `onlineDate` 倒序
    → `raceId` 倒序；`?sort=race` 保留旧的 raceId 升序（对照用）。**整份图鉴一条官方序号都没有**
    （旧数据 / 合成数据，见 `_dictionary_has_sequence`）时退回原接口的 raceId 升序，并在
    `order.fallback` 里写明；筛选/搜索出来的子集永远按全量 freshness 顺序取，所以一定是全量的子序列。
    前端精灵库直接照这个顺序渲染，自己不再排序，所以搜索/筛选/翻页后顺序始终一致。

    支持 P04 的三组职业多选（`base`/`special`/`dual`）+ 属性（`element`）+ 搜索（`q`）筛选；
    每只精灵带官方职业编号、命中分组、攻击类型与养成槽位数量（完整槽位明细走 /api/progression）。
    背包导出可读时合并真实等级与战斗力，读不到就不给这几个字段（前端显示未知）。

    `race=1,2,3` 时按指定 raceId 精确返回（**不限于 [灵初]**）：布阵格要显示皮肤、PVP 对手这类
    不在灵初列表里的单位，前端用它按实际 race 取属性/职业/名称，拿不到才是「未知」。
    """
    from . import jobs
    from . import scheme as scheme_mod
    src = sim.src()
    raw_races = str(query.get("race") or "").strip()
    if raw_races:
        try:
            wanted = [int(x) for x in raw_races.split(",") if x.strip()]
        except ValueError:
            raise WebDataError("race 应为逗号分隔的 raceId 整数：%s" % raw_races)
        dictionary = src.get("dictionary") or {}
        missing = [r for r in wanted if str(r) not in dictionary]
        if missing and len(missing) == len(set(wanted)):
            raise NotFound("图鉴里没有 raceId %s" % "、".join(str(x) for x in missing))
        configs = (src.get("ideals") or {}).get("PET_CONFIGS") or {}
        powers = _roster_powers(sim)
        found = [race for race in sorted(set(wanted)) if str(race) in dictionary]
        pets = [_catalog_row(src, race, powers, src.get("job_types"), configs, dictionary, scheme_mod)
                for race in found]
        # 批量取时个别 race 不存在不算整体失败：如实列出 `missing`，界面显示「缺少图鉴资料」
        return {"pets": pets, "groups": jobs.profession_options(src.get("job_types")),
                "filter": {"race": sorted(set(wanted))}, "requested": sorted(set(wanted)),
                "missing": sorted(set(missing)), "order": _catalog_order_meta("race", pets)}
    order_by = _catalog_order(query)                    # 未知 sort → 400（不静默换口径）
    try:
        condition = jobs.parse_filter(_flat_query(query))
    except ValueError as e:
        raise WebDataError(str(e))                      # 未知分组名 → 400 中文错误
    job_types = src.get("job_types")
    configs = (src.get("ideals") or {}).get("PET_CONFIGS") or {}
    dictionary = src.get("dictionary") or {}
    elements = set(condition["element"]) if condition["element"] else None
    powers = _roster_powers(sim)
    pets = []
    for key, pet in dictionary.items():
        name = pet.get("orgName") or ""
        if not name.startswith("[灵初]"):
            continue
        race = int(key)
        info = jobs.pet_jobs(pet.get("job"), job_types)
        if not jobs.match_filter(info, base=condition["base"], special=condition["special"],
                                 dual=condition["dual"], elements=elements, element=pet.get("attributes"),
                                 text=condition["text"], name=name):
            continue
        pets.append(_catalog_row(src, race, powers, job_types, configs, dictionary, scheme_mod))
    if order_by == "race":
        pets.sort(key=lambda p: p["race_id"])
        fallback = None
    elif not _dictionary_has_sequence(dictionary):
        # 旧数据 / 合成数据：整份图鉴没有一条官方图鉴序号，也就没有「谁更新」可言。
        # 这时退回原接口的 raceId 升序（确定性、不猜时间），避免把老调用方的顺序整个倒过来。
        # 注意判断的是**过滤前**的整份图鉴：筛选结果全是哨兵（如 ?q=旧）仍按 freshness 排序。
        pets.sort(key=lambda p: p["race_id"])
        fallback = "legacy_race"
    else:
        # 三段键都在 `freshness` 里（raceId 兜底），所以排序结果完全确定；同键不可能重复
        pets.sort(key=lambda p: tuple(p["freshness"]), reverse=True)
        fallback = None
    return {"pets": pets, "groups": jobs.profession_options(job_types),
            "filter": {"base": condition["base"], "special": condition["special"],
                       "dual": condition["dual"], "element": condition["element"] or [],
                       "q": condition["text"]},
            "order": _catalog_order_meta(order_by, pets, fallback)}


def _int_of(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _carry_reason(src):
    """携带表不可用时的中文原因（读来源清单里的提取状态，不猜）。"""
    record = _table_record(src, "CarryConfigXML")
    if record is None:
        return "官方携带关系表 CarryConfigXML 不可用（资源缺失或解析失败），无法给出神使候选"
    detail = str(record.get("note") or record.get("status") or "不可用")
    return "官方携带关系表 CarryConfigXML 不可用：%s" % detail


def _carry(sim, owner):
    """官方携带关系（CarryConfigXML）候选：主人 → 可携带的神使/天觉召唤/书灵（P11）。

    携带表不可用时 `available=false` + 原因，**不回退全图鉴**；没有合法候选时给空数组 + 原因。
    资格按主人原值精确命中配置（`carry.carry_candidates`），候选按本体合并皮肤并判断是否可构建
    （有图鉴记录与养成模板 5），缺模板时 buildable=false + 原因。

    候选里三类（神使 / 天觉召唤 / 书灵）都保留并各带 `kind`；`modeled_kinds` 是**已建模**的种类
    （`carry.MODELED_KINDS`，与 `lineup` 的校验同一份），前端据此禁用尚未建模的种类——
    `buildable` 只表示养成模板可构建，不能当作「可设定」。
    """
    from .carry import MODELED_KINDS, carry_candidates, carry_kind, carry_support_reason
    src = sim.src()
    dictionary = src.get("dictionary") or {}
    try:
        owner_id = int(owner)
    except (TypeError, ValueError):
        raise WebDataError("owner 应为 raceId 整数：%s" % owner)
    if str(owner_id) not in dictionary:
        raise NotFound("图鉴里没有 raceId %s" % owner_id)
    owner_base = base_race(owner_id, dictionary)
    rows = carry_candidates(src, owner_id, dictionary)
    if rows is None:
        return {"owner": owner_id, "owner_base": owner_base, "candidates": [],
                "available": False, "reason": _carry_reason(src),
                "modeled_kinds": list(MODELED_KINDS)}
    configs = (src.get("ideals") or {}).get("PET_CONFIGS") or {}
    candidates = []
    for item in rows:
        base = int(item["base_race_id"])
        pet = dictionary.get(str(base))
        entry = {"base_race_id": base, "races": list(item.get("races") or []),
                 "kind": item.get("kind"), "kinds": list(item.get("kinds") or []),
                 "label": item.get("label"), "desc": item.get("desc") or "",
                 "gimmick": item.get("gimmick") or "", "name": item.get("name") or ""}
        # 与提交校验采用同一次精确 race/type 判定，不能由聚合 kinds 推断某个皮肤可用。
        entry["modeled_races"] = [race for race in entry["races"]
                                  if carry_support_reason(src, owner_id, race) is None]
        entry["support_reason"] = (None if entry["modeled_races"] else
                                   carry_support_reason(src, owner_id, entry["races"][0]))
        if pet is None:
            entry.update({"buildable": False, "reason": "图鉴里没有 raceId %d（无法构建）" % base})
        else:
            key = template_key(base, dictionary)
            if key not in configs:
                entry.update({"buildable": False, "reason": "缺少养成模板 5（模板键 %s）" % key})
            else:
                entry.update({"buildable": True, "reason": None})
        candidates.append(entry)
    reason = None if candidates else "官方携带表里没有 raceId %s 的可携带精灵" % owner_id
    return {"owner": owner_id, "owner_base": owner_base, "candidates": candidates,
            "available": True, "reason": reason, "modeled_kinds": list(MODELED_KINDS)}


# 星灵位置：配置里的 kind（含「专属星灵」）→ 界面位置名
ASTROLABE_POSITIONS = {"核心": "核心", "连结": "连结", "星灵": "星灵", "专属星灵": "星灵"}
COLOR_NOTE = ("星神颜色来自官方道具品质（`aoqi_sim/stargod_color.py`，证据：Sgsv3Config 的 "
              "STAR_GOD_NAME_COLORS 与 StarGodItem 品质枚举、推荐红星/推荐星神/礼包点名的编号集合）；"
              "离线缓存里没有依据的编号一律「未分类」并给 reason，不按名字猜")


def _presets_with_scheme(src, race_id, cfg):
    """官方预设入口 + 结构化方案（P08「应用预设」用）。

    `scheme` 是可直接套用的结构化方案（与 /api/unit-preview 同结构）；没有官方配方、或本轮还没实现
    该模板的编码链（目前只核对过模板 5）时给 `available=false` + 中文 `reason` + `scheme=null`，
    **不 500、也不谎报可应用**（V18）。
    """
    from . import scheme as scheme_mod
    presets = []
    for item in scheme_mod.official_presets(src, race_id):
        entry = dict(item)
        entry["scheme"] = None
        entry["scheme_reason"] = None
        if entry.get("available") is False:
            entry["scheme_reason"] = entry.get("reason") or "没有养成配方"
            presets.append(entry)
            continue
        try:
            codes = scheme_mod.preset_codes(src, race_id, entry["template_id"])["codes"]
            entry["scheme"] = scheme_mod.scheme_from_codes(src, race_id, codes, cfg)
        except Exception as e:                                   # noqa: BLE001 - 配置残缺/模板未实现时降级
            detail = "；".join(getattr(e, "details", None) or [str(e)])
            entry["available"] = False
            entry["reason"] = detail
            entry["scheme"] = None
            entry["scheme_reason"] = detail
        presets.append(entry)
    return presets


def _keep_astrolabe_entry(item):
    """星灵的灵初时代口径：只保留「星灵·」前缀、已建模项与显式保留的旧条目。"""
    from . import progression_catalog
    name = str(item.get("name") or "")
    if name.startswith(progression_catalog.LINGCHU_STAR_PREFIX):
        return True
    if name in progression_catalog.KEPT_OLD_STARS:
        return True
    return bool(item.get("plugin"))


def _progression(sim, race):
    """该精灵的养成槽位、可选条目与官方预设（P08 选择区）。

    条目分类用 `progression_catalog.catalog`（modeled/plugin/lingchu），槽位口径与颜色用
    `scheme.stargod_entries/astrolabe_entries/badge_entries`（颜色有官方品质证据，缺依据给原因）；
    `lingchu=False` 是灵初时代以前的条目（仍返回，前端折叠）；星灵只保留灵初时代口径。
    """
    from . import progression_catalog
    from . import scheme as scheme_mod
    src = sim.src()
    cfg = src.get("cfg")
    dictionary = src.get("dictionary") or {}
    try:
        race_id = int(race)
    except (TypeError, ValueError):
        raise WebDataError("race_id 应为 raceId 整数：%s" % race)
    if str(race_id) not in dictionary:
        raise NotFound("图鉴里没有 raceId %s" % race_id)
    details = {"星神": {x["id"]: x for x in scheme_mod.stargod_entries(cfg)},
               "星灵": {x["id"]: x for x in scheme_mod.astrolabe_entries(cfg)},
               "元魂": {x["id"]: x for x in scheme_mod.badge_entries(cfg)}}
    items = progression_catalog.catalog(cfg, sim.plugins())
    entries = {"stargod": [], "astrolabe": [], "badge": []}
    unmodeled = []
    colors = {}
    for item in items:
        source = item["source"]
        if source == "星灵" and not _keep_astrolabe_entry(item):
            continue
        conf = details[source].get(item["id"]) or {}
        levels = list(conf.get("levels") or [])
        modeled = bool(item["category"] == "战斗效果" and item["plugin"])
        color = conf.get("color") or scheme_mod.UNCLASSIFIED_COLOR
        if source == "星神":
            colors[color] = colors.get(color, 0) + 1        # 颜色分类只对星神有依据
        row = {"id": item["id"], "name": item["name"], "level": conf.get("max_level"),
               "levels": levels, "effect": item["effect"] or "", "props": item["props"] or {},
               "modeled": modeled, "plugin": item["plugin"], "color": color,
               "quality": conf.get("quality"), "color_reason": conf.get("color_reason"),
               "category": item["category"], "lingchu": item["category"] != "灵初前",
               "reason": item["reason"] or None, "shared": item.get("shared")}
        if source == "星神":
            row["selectable"] = bool(int(item["id"]) in scheme_mod.SELECTABLE_STARGOD_IDS)
        if not conf:
            row["reason"] = row["reason"] or "配置条目表里没有编号 %s" % item["id"]
            row["color_reason"] = row["color_reason"] or COLOR_NOTE
        if source == "星灵":
            row["position"] = conf.get("slot_role") or ASTROLABE_POSITIONS.get(
                conf.get("kind") or "", conf.get("kind") or "星灵")
            row["basic"] = conf.get("basic") or ""
            row["twinkle_desc"] = conf.get("twinkle_desc") or ""
            row["exclusive"] = bool(conf.get("exclusive"))
        if source == "元魂":
            row["kind"] = conf.get("kind") or "通用"
        entries[{"星神": "stargod", "星灵": "astrolabe", "元魂": "badge"}[source]].append(row)
        if item["category"] == "战斗效果" and not item["plugin"]:
            unmodeled.append({"source": source, "id": item["id"], "name": item["name"],
                              "reason": item["reason"] or "未建模"})
    slot_details = {"stargod": scheme_mod.stargod_slots(src, race_id, cfg),
                    "astrolabe": scheme_mod.astrolabe_slots(src, race_id, cfg),
                    "badge": scheme_mod.badge_slots(src, race_id, cfg)}
    # 星迹·核心／连结基座：不是**可选**条目（`entries.astrolabe` 里没有它们，位置在 slot_details），
    # 但界面的「基础结构（始终计入面板）」一行要显示它们的名称与基础数值（规格 §2.3）。
    base_entries = {x["id"]: x for x in scheme_mod.astrolabe_entries(cfg)}
    astrolabe_bases = []
    for did in (scheme_mod.ASTROLABE_BASE_IDS["核心"], scheme_mod.ASTROLABE_BASE_IDS["连结"]):
        entry = base_entries.get(did) or {}
        astrolabe_bases.append({"id": did, "name": entry.get("name") or ("编号 %d" % did),
                                "kind": entry.get("kind") or "", "basic": entry.get("basic") or "",
                                "slot_role": entry.get("slot_role") or ""})
    return {"race_id": race_id,
            # 界面口径：星神槽数量、星轮位置名数组、元魂槽数量；结构化明细在 slot_details 里
            "slots": {"stargod": len(slot_details["stargod"]),
                      "astrolabe": [x.get("kind") for x in slot_details["astrolabe"]],
                      "badge": len(slot_details["badge"])},
            "slot_details": slot_details,
            # 星轮闪耀上限（用户 2026-10-12 确认）：每个位置的**实际许可**编号与可编辑性，
            # 前端候选按它过滤，不再「全条目下拉再靠后端拒绝」。
            "astrolabe_limit": scheme_mod.ASTROLABE_TWINKLE_LIMIT,
            "astrolabe_positions": scheme_mod.astrolabe_allowed(src, race_id, cfg),
            "astrolabe_bases": astrolabe_bases,
            "entries": entries,
            "presets": _presets_with_scheme(src, race_id, cfg),
            "unmodeled": unmodeled,
            # value/note 说明「没有官方依据时的取值与原因」，counts 是实际分类分布，每条 entry.color 是真值
            "colors": {"value": scheme_mod.UNCLASSIFIED_COLOR, "reason": COLOR_NOTE,
                       "note": COLOR_NOTE, "counts": colors}}



def _scene_list(sim):
    """场景列表：精灵试用 + 预设里存在的 PVP 场景（与 lineup 的场景校验一致）。"""
    presets = sim.presets() or {}
    scenes = [{"name": TRIAL_SCENE, "lineup": SCENE_LINEUPS[TRIAL_SCENE],
               "plugins": {"0": [], "1": []}}]
    for name in PVP_SCENES:
        preset = presets.get(name)
        if preset is None:
            continue
        scene = preset.get("scene") or {}
        plugins = scene.get("plugins") or {}
        scenes.append({"name": name, "lineup": scene.get("lineup") or SCENE_LINEUPS.get(name),
                       "plugins": {"0": list(plugins.get("0") or []), "1": list(plugins.get("1") or [])}})
    return {"scenes": scenes}


def _plugin_list(sim, kind):
    """可增减的插件列表：kind=养成 → 星神/星灵/元魂，kind=场景 → 场景插件。

    场景插件的 id 前缀是 **`scene.`**（插件库与预设里就是 `scene.shenyunsiling-4` 这种写法），
    旧写法 `场景:` 也一并放行；单位插件用养成/词条前缀。两处前缀与 `lineup._is_scene_plugin` 保持一致。
    """
    from .lineup import _is_scene_plugin

    if kind not in ("养成", "场景"):
        raise WebDataError("kind 只能是 养成 或 场景：%s" % kind)
    plugins = sim.plugins() or {}
    if kind == "场景":
        items = [{"id": pid, "name": plugin.get("name"), "status": plugin.get("status")}
                 for pid, plugin in plugins.items() if _is_scene_plugin(pid)]
    else:
        prefixes = ("星神:", "星灵:", "元魂:")
        items = [{"id": pid, "name": plugin.get("name"), "status": plugin.get("status")}
                 for pid, plugin in plugins.items()
                 if pid.startswith(prefixes) and not _is_scene_plugin(pid)]
    items.sort(key=lambda item: item["id"])
    return {"plugins": items}


def _hero_skills(sim, query=None):
    """图鉴灵初记录里非 0 的英雄技，去重后按技能号升序。

    可选 `team`（本方上阵主体及格号）给出后，按 P03 附 `granted_by`（合法授予者说明）
    与 `qualified`（当前上阵是否有合法授予者；没给 team 时为 null，表示无法判定）。
    """
    src = sim.src()
    skills = src.get("skills") or {}
    entries = _team_entries(query or {}, src.get("dictionary") or {})
    granted = {}
    if entries is not None:
        from .lineup import hero_candidates, hero_grantor_entries
        raw_entries = []
        for entry in entries:
            item = {"p": entry["slot"], "r": entry["race_id"]}
            for key in ("a", "ar", "relation_kind"):
                if key in entry:
                    item[key] = entry[key]
            raw_entries.append(item)
        granted, _all_skills = hero_candidates(src, hero_grantor_entries(raw_entries))
    ids = []
    for pet in (src.get("dictionary") or {}).values():
        if not (pet.get("orgName") or "").startswith("[灵初]"):
            continue
        try:
            sid = int(pet.get("heroSkillNo") or 0)
        except (TypeError, ValueError):
            continue
        if sid and sid not in ids:
            ids.append(sid)
    out = []
    for sid in sorted(ids):
        item = skills.get(str(sid)) or {}
        row = {"id": sid, "name": item.get("name") or "未知", "desc": item.get("desc") or ""}
        if entries is not None:
            # 旧调用（不带 team）保持原有字段，只有给了上阵主体才附资格信息（P03）
            row.update({"granted_by": list(granted.get(sid) or []), "qualified": sid in granted})
        out.append(row)
    return {"skills": out}


def _skill_names(sim, query):
    """按技能号查名称（阵容卡把英雄技/通灵技/元能技号显示成名称用）。

    `ids` 是逗号分隔的技能号，最多 50 个；查不到的技能号不出现在结果里，前端退回显示技能号。
    """
    raw = str((query or {}).get("ids") or "")
    ids = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit() and part not in ids:
            ids.append(part)
    if len(ids) > 50:
        raise WebDataError("一次最多查询 50 个技能号")
    skills = sim.src().get("skills") or {}
    names = {}
    for sid in ids:
        item = skills.get(sid) or {}
        if item.get("name"):
            names[sid] = item["name"]
    return {"names": names}


def _hero_source_entries(rows):
    """阵型 `ps` → 英雄技候选的入口条目（保留 `a`/`ar`，独立契约/召唤才能展开）。

    主条目的格号必须 0–8、raceId 必须是整数（`bool` 不算）：畸形条目直接跳过，
    不能让它以越界格号冒充授予者。
    """
    from .lineup import _is_slot

    out = []
    for entry in rows or ():
        if not isinstance(entry, dict):
            continue
        race = entry.get("r")
        if not _is_slot(entry.get("p")) or isinstance(race, bool) or not isinstance(race, int):
            continue
        row = {"p": entry["p"], "r": race}
        for key in ("a", "ar", "relation_kind"):
            if key in entry:
                row[key] = entry[key]
        out.append(row)
    return out


def _hero_candidates_for(sim, query):
    """当前上阵的**合法英雄技候选**（P03 唯一权威口径）：按 `lineup.hero_candidates` 从整个图鉴算。

    前端以前只从 `/api/catalog`（只列 `[灵初]` 记录）推算候选，非灵初授予者
    （例如 `[神运]苍鹰掠空·阿瑞斯` 5972 授予的 305972）看不到，于是把合法原值误标成「原值无资格」
    （浏览器验收第 4 条）。这里按与后端校验**同一套规则**给出候选与授予者。

    入参二选一：
    - `code=<阵型代码>`：PVP 我方按代码解出的站位算（与 `pvp_input` 的校验同源）；
    - `formation=<JSON>`：试用按请求里的 `formation.ps` 算。
    返回 `{"list": [{"id", "name", "desc", "granters": [{"slot", "name"}]}],
          "unqualified": [{"id", "name", "granters"}]}`。
    """
    from .lineup import hero_candidates, hero_grantor_entries

    src = sim.src()
    skills = src.get("skills") or {}
    dictionary = src.get("dictionary") or {}
    code = _first(query, "code")
    entries = []
    if code:
        decoded = decode(code)
        entries = _hero_source_entries(decoded.get("ps"))
    else:
        formation = _json_arg(query, "formation", "formation")
        if not isinstance(formation, dict):
            raise WebDataError("请给 code（PVP 阵型代码）或 formation（试用阵容 JSON）之一")
        entries = _hero_source_entries(formation.get("ps"))
    entries = hero_grantor_entries(entries)

    def skill_row(sid, where):
        item = skills.get(str(sid)) or {}
        return {"id": int(sid), "name": item.get("name") or "未知", "desc": item.get("desc") or "",
                "granters": [{"slot": slot, "name": name} for slot, name in sorted(where)]}

    granted, all_skills = hero_candidates(src, entries)
    out = []
    for sid, where in sorted(granted.items()):
        out.append(skill_row(sid, _granter_slots(src, entries, sid, dictionary) or []))
    unqualified = []
    for sid, names in sorted(all_skills.items()):
        if sid in granted:
            continue
        item = skills.get(str(sid)) or {}
        unqualified.append({"id": int(sid), "name": item.get("name") or "未知",
                            "holders": list(names)})
    return {"list": out, "unqualified": unqualified,
            "note": "候选按 lineup.hero_candidates 从整个图鉴判定（不限 [灵初] 记录）"}


def _granter_slots(src, entries, sid, dictionary):
    """某个合法英雄技的授予者（格号 + 名称），与 `hero_candidates` 的判定一致。"""
    from .jobs import hero_grantor
    from .lineup import _base_of, _pet_of

    out = []
    for entry in entries:
        race = entry.get("r")
        pet = _pet_of(src, race)
        base_pet = _pet_of(src, _base_of(src, race))
        try:
            skill = int(pet.get("heroSkillNo") or base_pet.get("heroSkillNo") or 0)
        except (TypeError, ValueError):
            skill = 0
        if skill != int(sid):
            continue
        job = pet.get("job") or base_pet.get("job")
        ok, _why = hero_grantor(job, skill, src.get("job_types"))
        if ok:
            name = pet.get("orgName") or base_pet.get("orgName") or str(race)
            out.append((entry.get("p", -1), name))
    return out


def _element_skills(sim):
    """元能技、赋能技与**幻元技**选项；modeled=false 表示只建模了一部分，`unmodeled_reason` 给中文原因。

    除两个硬编码集合（`inputs.ELEMENT_SKILLS` / `ELEMENT_EMPOWERMENT_SKILLS`）外，官方转换技表里
    **被图鉴精灵持有**的元素技/赋能技也列出来（`modeled=false`）：否则元素师的元能技下拉会没有候选
    （规格 2026-10-19 A2）。

    `self_skills` 是官方 `TransformSkillConfig` 里类型 2（幻元技）的条目：`attributes` 的下标就是
    阵型代码 / 对手 `tsd` 里的 `i`，`name` 用 `jobs.ELEMENT_NAMES`；`holders` 是持有它的本体 raceId
    （皮肤归本体）。前端按这一份判定与候选，**不写死技能号与属性表**（规格 2026-10-12 第 3.3 节）。
    """
    from . import jobs
    from .inputs import ELEMENT_EMPOWERMENT_SKILLS, ELEMENT_SKILLS
    from .transform import (self_element_holders, element_skill_holders, transform_skill,
                            transform_type, element_skill_attribute)
    src = sim.src()
    skills = src.get("skills") or {}
    ele_holders = element_skill_holders(src)
    out = []
    # 硬编码集合之外，官方转换技表里**被图鉴精灵持有**的元素技/赋能技也要列出来（规格 A2）：
    # 未建模的写 unmodeled_reason，前端据此显示「未完全建模：<原因>」。
    known = set(ELEMENT_SKILLS) | set(ELEMENT_EMPOWERMENT_SKILLS)
    for sid in sorted(known | set(ele_holders)):
        skill = ELEMENT_SKILLS.get(sid) or {}
        item = skills.get(str(sid)) or {}
        transform = transform_skill(src, sid) or {}
        official_type = transform_type(src, sid)
        # 2026-11-24：通用元素技（ELEMENT_SKILLS）、专用元素技插件与赋能技都算已建模；
        # 幻元技走 self_skills（配置驱动），这里也不应报未建模。
        modeled = bool((sid in ELEMENT_SKILLS and not skill.get("unmodeled"))
                       or sid in ELEMENT_EMPOWERMENT_SKILLS
                       or official_type == 2)
        # 未建模原因：硬编码表里有 unmodeled 的写那段文字；不在两个硬编码集合里的按官方类型给中文原因
        if sid in ELEMENT_SKILLS:
            unmodeled_reason = skill.get("unmodeled")
        elif sid in ELEMENT_EMPOWERMENT_SKILLS or official_type == 2:
            unmodeled_reason = None
        elif official_type == 0:
            unmodeled_reason = "只按官方配置改属性，其余效果未建模"
        elif official_type == 1:
            unmodeled_reason = "赋能效果未建模"
        else:
            unmodeled_reason = "不在官方转换技配置里，效果未建模"
        elem = element_skill_attribute(src, sid)
        elem_name = jobs.element_name(elem) if elem is not None else None
        name = item.get("name") or transform.get("name") or "未知"
        out.append({"id": sid, "name": name, "modeled": bool(modeled),
                    "unmodeled_reason": unmodeled_reason,
                    "holders": list(ele_holders.get(sid) or []),
                    "type": official_type, "element": elem, "element_name": elem_name})
    holders = self_element_holders(src)
    self_skills = []
    for skill_id, item in (src.get("transform_skills") or {}).items():
        if not isinstance(item, dict) or item.get("type") != 2:
            continue
        number = item.get("id")
        attributes = [{"index": index, "element": str(element), "name": jobs.element_name(element)}
                      for index, element in enumerate(item.get("attributes") or [])]
        self_skills.append({"id": number, "name": item.get("name") or "未知",
                            "modeled": True,
                            "attributes": attributes, "holders": list(holders.get(number) or [])})
    self_skills.sort(key=lambda row: row["id"] if isinstance(row["id"], int) else 0)
    return {"skills": out, "self_skills": self_skills}


def _summoners(sim, src):
    """召唤表（SummonConfig 正系数，皮肤归本体）→ {主人本体(int): {契约本体(int): 系数}}。

    优先用 `src["summon_coeffs"]`（Lead 接线），缺失时退回 SimContext.atlas()；
    两种来源的键都可能是字符串（合成数据常见），统一转成 int，避免契约列表里 raceId 变字符串。
    """
    atlas = src.get("summon_coeffs")
    if not (isinstance(atlas, dict) and atlas.get("summoners") is not None):
        atlas = sim.atlas()
    out = {}
    for owner, row in (atlas.get("summoners") or {}).items():
        try:
            owner_id = int(owner)
        except (TypeError, ValueError):
            continue
        bucket = out.setdefault(owner_id, {})
        for contract, coeff in (row or {}).items():
            try:
                bucket[int(contract)] = coeff
            except (TypeError, ValueError):
                continue
    return out


def _summoner_rank_of(src, race_base, summoners):
    """召唤师资格（P10）：0=官方神召唤师且有正系数召唤关系，1=其他有官方召唤关系的主体，None=无。"""
    from . import jobs
    if race_base not in summoners:
        return None
    job = ((src.get("dictionary") or {}).get(str(race_base)) or {}).get("job")
    return 0 if jobs.summoner_rank(job, src.get("job_types")) == 0 else 1


def _team_entries(query, dictionary):
    """`team` 参数 → [{"slot", "race_id", 可选关联字段}]（按格号升序）；没有给时返回 None。

    接受 [{"p": 0, "r": 6982}, …]、[6982, 7577]（按下标当格号）或 {"ps": […]}/{"units": […]}
    三种写法；格号与 raceId 不合法时报中文 400。dict 条目里的 a/ar/relation_kind 原样保留，
    供英雄技候选按主精灵与独立契约/召唤的同一口径展开。
    """
    raw = _json_arg(query, "team", "team")
    if raw is None or str(raw).strip() in ("0", "1"):
        return None                                     # 只给了阵营号时没有上阵主体列表
    if isinstance(raw, dict):
        raw = raw.get("ps") if raw.get("ps") is not None else raw.get("units")
    if not isinstance(raw, list):
        raise WebDataError("team 应为上阵主体数组（[{p, r}, …] 或 [raceId, …]）")
    out = []
    for index, item in enumerate(raw):
        if isinstance(item, dict):
            place = item.get("p", item.get("slot", index))
            race = item.get("r", item.get("race_id"))
        elif isinstance(item, bool) or not isinstance(item, (int, str)):
            raise WebDataError("team 第 %d 项应为 {p, r} 或 raceId：%r" % (index + 1, item))
        else:
            place, race = index, item
        try:
            place, race = int(place), int(race)
        except (TypeError, ValueError):
            raise WebDataError("team 第 %d 项的格号与 raceId 应为整数：%r" % (index + 1, item))
        if not 0 <= place <= 8:
            raise WebDataError("team 第 %d 项的格号应在 0–8：%d" % (index + 1, place))
        if str(race) not in dictionary:
            raise WebDataError("team 第 %d 项的 raceId %s 不在图鉴" % (index + 1, race))
        row = {"slot": place, "race_id": race}
        if isinstance(item, dict):
            for key in ("a", "ar", "relation_kind"):
                if key in item:
                    row[key] = item[key]
        out.append(row)
    out.sort(key=lambda row: row["slot"])
    return out


def _default_owner(sim, src, query, contract):
    """建议主人（P10）：契约精灵由 `contract` 给出，主人只从 `team`（本方上阵主体）里选。

    只认官方召唤关系（SummonConfig 正系数，皮肤归本体）；官方神召唤师优先，其余按格号稳定排序。
    无法判断（缺 contract 或 team、上阵主体里没有合法关系）时返回 (None, 中文原因)。
    """
    dictionary = src.get("dictionary") or {}
    contract_id = _int_arg(query, "contract", "contract（契约精灵 raceId）")
    if contract_id is None:
        return None, "未提供 contract（契约精灵 raceId）或 team（本方上阵主体及格号），无法给出建议主人"
    if str(contract_id) not in dictionary:
        raise NotFound("图鉴里没有 raceId %s" % contract_id)
    entries = _team_entries(query, dictionary)
    if entries is None:
        return None, "未提供 team（本方上阵主体及格号），无法按格号给出建议主人"
    summoners = _summoners(sim, src)
    contract_base = base_race(contract_id, dictionary)
    candidates = []
    for entry in entries:
        owner_base = base_race(entry["race_id"], dictionary)
        if contract_base not in (summoners.get(owner_base) or {}):
            continue
        rank = _summoner_rank_of(src, owner_base, summoners)
        candidates.append({"race_id": entry["race_id"], "base_race_id": owner_base, "slot": entry["slot"],
                           "rank": 1 if rank is None else rank,
                           "name": (dictionary.get(str(owner_base)) or {}).get("orgName") or ""})
    if not candidates:
        return None, "上阵主体里没有能召唤 raceId %s（本体 %s）的官方召唤关系" % (contract_id, contract_base)
    candidates.sort(key=lambda row: (row["rank"], row["slot"], row["base_race_id"]))
    return candidates[0], None


def _summon(sim, owner, query=None):
    """该本体允许的契约精灵（读召唤表）；并给出召唤师资格与建议主人（P10）。

    `contract`/`team` 是可选参数，只影响 `default_owner`；不传时旧调用行为不变。
    """
    src = sim.src()
    try:
        owner_id = int(owner)
    except (TypeError, ValueError):
        raise WebDataError("owner 应为 raceId 整数：%s" % owner)
    dictionary = src.get("dictionary") or {}
    if str(owner_id) not in dictionary:
        raise NotFound("图鉴里没有 raceId %s" % owner_id)
    owner_base = base_race(owner_id, dictionary)
    summoners = _summoners(sim, src)
    row = summoners.get(owner_base) or {}
    contracts = []
    for race, coeff in sorted(row.items()):
        pet = dictionary.get(str(race)) or {}
        contracts.append({"race_id": race, "name": pet.get("orgName") or "", "coeff": coeff})
    default_owner, reason = _default_owner(sim, src, query or {}, owner_id)
    return {"owner": owner_base, "contracts": contracts,
            "summoner_rank": _summoner_rank_of(src, owner_base, summoners),
            "default_owner": default_owner, "reason": reason}


# 技能展示：普攻、超杀、天命之外的专属技能字段（图鉴记录里的非 0 技能号）
EXTRA_SKILL_FIELDS = (("psychicsSkillNo", "通灵技"), ("heroSkillNo", "英雄技"),
                      ("dragonJobSkillNo", "龙尊技"), ("transformSkillNo", "变身技"),
                      ("ultSuperSkillNo", "超杀强化技"), ("yuanLiSkillNo", "元力技"),
                      ("largeSkillNo", "大型技能"))
SCHEME_SOURCES = ("stargod", "astrolabe", "badge", "sacred")


def _skill_modeled(src, skill_id):
    """技能是否已建模的保守判定：技能要出现在官方技能分类表 SkillDescConfigXML 里。"""
    table = src.get("skill_class")
    if not table:
        return False, "官方技能分类表 SkillDescConfigXML 不可用，无法判定技能 %s 是否已建模" % skill_id
    if str(skill_id) not in table and skill_id not in table:
        return False, "技能 %s 不在官方技能分类表里，按未建模处理" % skill_id
    return True, None


def _skill_row(src, skill_id, unknown, where, text_key="desc"):
    item = (src.get("skills") or {}).get(str(skill_id)) or {}
    modeled, reason = _skill_modeled(src, skill_id)
    if reason:
        unknown[where] = reason
    row = {"id": skill_id, "name": item.get("name") or None, text_key: item.get("desc") or "",
           "modeled": modeled}
    return row


def _skills(src, pet, unknown):
    """普攻/超杀/天命与已具备的专属技能；取不到或未建模都在 unknown 里写明原因。"""
    out = {}
    for key, field, label in (("normal", "norSkillNo", "普攻"), ("super", "ultSkillNo", "超杀")):
        skill_id = _skill_no(pet, field)
        if skill_id is None:
            out[key] = None
            unknown["skills.%s" % key] = "图鉴记录没有%s技能号" % label
            continue
        out[key] = _skill_row(src, skill_id, unknown, "skills.%s.modeled" % key)
    legend_id = _skill_no(pet, "legendSkillNo")
    if legend_id is None:
        out["legend"] = None
        unknown["skills.legend"] = "图鉴记录没有天命技号"
    else:
        out["legend"] = _skill_row(src, legend_id, unknown, "skills.legend.modeled", text_key="text")
    extras = []
    for field, kind in EXTRA_SKILL_FIELDS:
        skill_id = _skill_no(pet, field)
        if skill_id is None:
            continue
        row = _skill_row(src, skill_id, unknown, "skills.%s.modeled" % field)
        row["kind"] = kind
        extras.append(row)
    out["extras"] = extras
    return out


def _skill_texts(skills):
    """单位预览的 skills 结构 → 技能原文列表（普攻/超杀/天命/专属，按显示顺序）。"""
    texts = []
    for key in ("normal", "super", "legend"):
        row = skills.get(key)
        if not isinstance(row, dict):
            continue
        text = row.get("desc") if row.get("desc") is not None else row.get("text")
        if text:
            texts.append(text)
    for row in skills.get("extras") or []:
        if not isinstance(row, dict):
            continue
        text = row.get("desc") if row.get("desc") is not None else row.get("text")
        if text:
            texts.append(text)
    return texts


def _skill_terms(src, skills, unknown):
    """技能原文里的方括号词条 → (terms, terms_missing)；官方词条表不可用时只写原因（规格 2026-10-19 第 2 节）。"""
    entries = src.get("entries") or {}
    if not entries:
        unknown["terms"] = "官方词条表不可用，技能词条不能展开"
        return {}, []
    from .terms import term_table
    return term_table(_skill_texts(skills), entries, src.get("buffer_catalog"))


def _catalog_index(items):
    """养成条目清单 → {插件 ID: 条目}，用于装备区判定 modeled/plugin。"""
    return {("%s:%s" % (item["source"], item["name"])): item for item in items}


def _equipment(src, codes, catalog_items, unknown):
    """当前生效编码 → 结构化装备（星神/星轮/元魂/源兽神觉）；解码失败只记原因，不抛。"""
    from aoqi_client.progression import decode_astrolabe, decode_badge, decode_stargod
    from . import scheme as scheme_mod
    cfg = src.get("cfg")
    index = _catalog_index(catalog_items or [])

    def mark(entry, pid):
        item = index.get(pid)
        if item is None:
            entry["modeled"] = False
            entry["plugin"] = None
            unknown["equipment.%s" % pid] = "养成条目清单里没有 %s（配置与清单不一致）" % pid
            return
        entry["modeled"] = bool(item["category"] == "战斗效果" and item["plugin"])
        entry["plugin"] = item["plugin"]

    def decode(kind, fn, code):
        if not code:
            return []
        try:
            items, _warnings = fn(code, cfg)
            return items
        except Exception as e:                      # noqa: BLE001 - 配置残缺时按空处理并记原因
            unknown["equipment.%s" % kind] = "%s编码无法解析：%s" % (kind, e)
            return []

    out = {"stargod": [], "astrolabe": [], "badge": [], "sacred": None}
    from .stargod_color import color_of
    for item in decode("stargod", decode_stargod, codes.get("stargod")):
        entry = {"id": item["id"], "name": item.get("name") or "", "level": item.get("level"),
                 "star_id": item.get("star_id"), "active": item.get("active"),
                 "effect": item.get("effect") or "",
                 "color": color_of(item["id"], item.get("name"))}
        mark(entry, "星神:%s" % entry["name"])
        out["stargod"].append(entry)
    astrolabe_cfg = getattr(cfg, "astrolabe", None) or {}
    for item in decode("astrolabe", decode_astrolabe, codes.get("astrolabe")):
        conf = astrolabe_cfg.get(item["id"]) or astrolabe_cfg.get(str(item["id"])) or {}
        kind = item.get("kind") or conf.get("kind") or "星灵"
        # 位置索引按编码里的**原始段号**（空段不前移）；`counted` 是「是否占**闪耀**名额」
        # （官方编码第三段 = 1，且不是核心/连结基座），两段写法按未闪耀处理（规格 §1.3/§1.4）。
        base = kind in ("核心", "连结")
        twinkled = bool(item.get("twinkle")) and not base
        entry = {"id": item["id"], "name": item.get("name") or conf.get("name") or "",
                 "position": ASTROLABE_POSITIONS.get(kind, kind), "lit": bool(item.get("lit")),
                 "twinkle": item.get("twinkle"), "twinkled": twinkled,
                 "position_index": int(item.get("segment") or 1) - 1,
                 "base": base, "counted": twinkled,
                 "exclusive": bool(conf.get("exclusive")) if conf.get("exclusive") is not None
                 else (kind == "专属星灵"),
                 "effect": item.get("effect") or conf.get("basic") or ""}
        mark(entry, "星灵:%s" % entry["name"])
        out["astrolabe"].append(entry)
    for item in decode("badge", decode_badge, codes.get("badge")):
        exclusive = item.get("category") == "专属元魂"
        entry = {"id": item["id"], "name": item.get("name") or "",
                 "kind": "专属" if exclusive else "通用", "level": item.get("level"),
                 "exclusive_active": bool(item.get("active")) if exclusive else None,
                 "effect": item.get("effect") or ""}
        mark(entry, "元魂:%s" % entry["name"])
        out["badge"].append(entry)
    head = codes.get("sacred")
    if head:
        parts = str(head).split("#")
        star_level = stage_level = None
        if len(parts) == 3:
            stars = (src.get("star_plans") or {}).get(parts[1]) or {}
            stages = (src.get("stage_plans") or {}).get(parts[2]) or {}
            star_level = max(int(x) for x in stars) if stars else None
            stage_level = max(int(x) for x in stages) if stages else None
        else:
            unknown["equipment.sacred"] = "源兽神觉编码 %r 不是「源兽ID#星级方案#阶级方案」" % head
        out["sacred"] = {"id": head, "name": None, "star_level": star_level, "stage_level": stage_level}
        unknown["equipment.sacred.name"] = "源兽神觉配置只有方案编号与星级/阶数，没有源兽名称表"
    return out


def _merge_scheme(base, top):
    """两个方案叠加：`top` 里显式给出的来源替换 `base` 的对应来源（None 表示沿用）。"""
    if base is None:
        return top
    if top is None:
        return base
    out = dict(base)
    for key in SCHEME_SOURCES:
        if top.get(key) is not None:
            out[key] = top[key]
    return out


def _preview_scheme(src, race_id, query, extras_item):
    """预览请求里的养成方案：`progression`（覆盖编码或方案结构）+ `scheme`（序号或方案）。

    返回 (生效方案或 None, 是否真的带了方案)；方案不合法时抛 LineupError（中文逐条原因）。
    """
    from . import scheme as scheme_mod
    cfg = src.get("cfg")
    scheme_value = None
    raw_scheme = _first(query, "scheme")
    if raw_scheme is not None and str(raw_scheme).strip() != "":
        text = str(raw_scheme).strip()
        if text.isdigit():
            index = int(text)
            if not 0 <= index < scheme_mod.SCHEME_COUNT:
                raise WebDataError("scheme 应为 0–%d 的方案序号：%s"
                                   % (scheme_mod.SCHEME_COUNT - 1, raw_scheme))
            extras_item["schemes"] = scheme_mod.normalize_schemes(extras_item.get("schemes"))
            extras_item["scheme"] = index
        else:
            scheme_value = _json_arg({"scheme": raw_scheme}, "scheme")
    progression = _json_arg(query, "progression", "progression")
    if progression is not None and not isinstance(progression, dict):
        raise WebDataError("progression 应为对象：养成方案结构或养成编码")
    if isinstance(scheme_value, list):
        extras_item["schemes"] = scheme_mod.normalize_schemes(scheme_value)
        extras_item.setdefault("scheme", 0)
    elif isinstance(scheme_value, dict):
        extras_item["schemes"] = scheme_mod.normalize_schemes([scheme_value])
        extras_item.setdefault("scheme", 0)
    if not extras_item.get("schemes") and progression is None:
        return None, False
    schemes = scheme_mod.normalize_schemes(extras_item.get("schemes"))
    index = scheme_mod.active_index(extras_item)
    if not 0 <= index < scheme_mod.SCHEME_COUNT:
        raise WebDataError("scheme 应为 0–%d 的方案序号" % (scheme_mod.SCHEME_COUNT - 1))
    base = None
    if progression is not None:
        values = [value for value in progression.values() if value is not None]
        if values and all(isinstance(value, str) for value in values):
            # 「覆盖编码」：只替换给了非空编码的来源，空字符串表示沿用基础来源（模板 5／背包）。
            # 要显式卸空某个来源，请用结构化方案里的空数组（schemes[].stargod = []）。
            # 非空但解析不出的星轮编码**不能当成「没给」**（否则会被静默丢成基础来源）：
            # 先按同一份配额规则报中文原因。
            quota = scheme_mod.astrolabe_quota_from_code(progression.get("astrolabe"), src, race_id, cfg)
            if quota.get("unparsed"):
                raise LineupError("养成覆盖编码不合法", list(quota["errors"]))
            base = scheme_mod.scheme_from_codes(src, race_id, progression, cfg)
        else:
            base = scheme_mod.normalize_scheme(progression)
    merged = _merge_scheme(base, schemes[index])
    # 先把**生效方案**写回 extras 再校验：方案不合法时（超限草稿等）调用方仍能拿到这一份真实装备，
    # 界面据此显示「已装备 X/3，超过上限」并逐颗卸下，不回退成基础来源
    schemes[index] = merged
    extras_item["schemes"] = schemes
    extras_item["scheme"] = index
    errors = scheme_mod.validate_scheme(merged, src, race_id, cfg)
    if errors:
        raise LineupError("养成方案不合法", errors)
    return merged, any(merged.get(key) is not None for key in SCHEME_SOURCES)



def _preview_extras(extras_arg, key, name):
    """预览的 extras：既接受单个单位的 extras（Lead v2），也接受按格号键控的写法（旧契约）。"""
    if extras_arg is None:
        return {}
    if not isinstance(extras_arg, dict):
        raise WebDataError("extras 应为对象（单个单位的 extras 或 {p0/a0: extras}）")
    if extras_arg and all(isinstance(k, str) and EXTRA_KEY.match(k) for k in extras_arg):
        extras, errors = _checked_extras(extras_arg, name)
    else:
        extras, errors = _checked_extras({key: extras_arg}, name)
    if errors:
        raise LineupError("单位 extras 不合法", errors)
    return extras


def _side_units(src, side, team, plugins):
    """调用统一的单位构建入口：优先 `lineup.side_build`（4 元组，info 按 uid 为键）。

    `side_build` 是 P06/P08 的统一有效值入口；它不在时退回旧 `lineup.side_units`（3 元组），
    此时 info 为空 dict，由本模块的过渡实现给出 overridden/panel_source。
    """
    from . import lineup
    builder = getattr(lineup, "side_build", None) or getattr(lineup, "side_units")
    params = _signature_params(builder)
    kwargs = {"plugins": plugins} if ("plugins" in params or
                                      any(p.kind == inspect.Parameter.VAR_KEYWORD
                                          for p in params.values())) else {}
    result = builder(src, side, team, **kwargs)
    if isinstance(result, tuple) and len(result) >= 4:
        return result[0], result[1], result[2], result[3] or {}
    return result[0], result[1], result[2], {}


def _preview_fallback(src, plugins, unit, codes, item, unknown):
    """`lineup.side_units` 尚未返回 info 时的过渡实现（Lead 接线后不再走这里）。"""
    from .progression_plugins import progression_items
    items, unmodeled, warnings = progression_items(codes, src.get("cfg"), plugins)
    ids = [x.get("id") if isinstance(x, dict) else x for x in items]
    panel = dict(unit.get("panel") or {})
    overridden = dict(panel)
    for key, value in (item.get("panel_override") or {}).items():
        if value is not None:
            overridden[key] = value
    return {"panel": panel, "overridden": overridden, "plugins": ids, "unmodeled": unmodeled,
            "warnings": list(warnings)}


def _preview_pvp_instance(sim, src, race_id, base_race_id, explicit, where):
    """PVP 预览：解析这次预览要用**哪一个背包实例**（与运行同一套选择规则）。

    - 显式 `instance_id`：必须属于该本体（沿 `groupRaceId` 归一），否则报中文错误；
    - 不显式给：按 `formation_code.pets_by_base` 的既有规则取**战斗力最高**的实例，
      也就是 `from_formation` 在同样请求下会选中的那一只，保证预览与运行同源。
    返回 (实例记录 或 None, 中文说明 或 None)；背包读不到时返回 (None, 原因)。
    """
    from aoqi_client.formation_code import pets_by_base, race_info

    info = race_info(src.get("dictionary") or {})
    try:
        pets = list((_roster_file(sim) or {}).get("pets") or [])
    except (NotFound, WebDataError) as e:
        return None, "%s：%s" % (where, e)
    by_base = pets_by_base(pets, info)
    if explicit is not None:
        chosen = [p for p in pets if p.get("instance_id") == explicit]
        if not chosen:
            raise WebDataError("%s：背包里没有实例 %s" % (where, explicit))
        if int(base_race_id) not in [_base_of_race(info, p.get("race_id")) for p in chosen]:
            raise WebDataError("%s：背包里实例 %s 的本体不是 %s（PVP 实例必须属于该本体）"
                               % (where, explicit, base_race_id))
        return chosen[0], None
    group = by_base.get(int(base_race_id)) or []
    if not group:
        return None, "%s：背包里没有本体 %s 的实例，无法按背包预览（PVP 预览必须用真实背包实例）" % (where, base_race_id)
    return max(group, key=lambda p: p.get("power") or 0), None


def _base_of_race(info, race_id):
    item = info.get(race_id) or {}
    return item.get("base") or race_id


def _preview_carried(units, src):
    """预览包含未上场的天觉与书灵资料，保持初始战斗单位列表不变。"""
    from .carry import carry_kind
    result = [(unit, {}) for unit in units]
    for owner in units:
        for field in ("summon", "book_spec"):
            linked = owner.get(field)
            if isinstance(linked, dict):
                result.append((linked, {"carry_kind": carry_kind(src, owner["race_id"], linked["race_id"]),
                                       "owner_uid": owner["uid"], "book_effects": owner.get("book_effects") or []}))
    return result


def _preview_opponent_unit(sim, src, race_id, explicit_uid, payload, plugins, query=None):
    """按**对手抓包重建的单位**预览（PVP 右阵）：与 `/api/simulate` 的敌方同一套 `lineup_from_opponent`。

    以前 PVP 分支不区分 `team`，右阵也去背包找实例，于是 `GET /api/unit-preview?team=1&scene=排位赛`
    报 404「实例 xxx 没有被构建出来」，首页右阵的「全阵速度」有 4/6 只算不出来（先手不可信）。
    返回 (unit, codes, info, warnings)；没有对手消息或该单位不在其中时报中文原因。
    """
    from . import lineup as lineup_mod

    # 注意：查询串里的 `uid` 是**对手 UID**（用于取对手消息），不是单位 id；
    # 要指定具体单位用 `instance_id`（与左阵同一参数名）。
    opponent = _opponent_of(sim, payload, query)
    if opponent is None:
        return None, {}, {}, ["右阵预览需要对手抓包或排行榜守阵：请带 ?pcap=<文件名>&uid=<对手UID>，"
                              "或 ?arena_task=<任务>&arena_uid=<对手UID>（先从抓包/排行榜导入敌方）"]
    _formation, units, progressions, _extra, warnings = lineup_mod.lineup_from_opponent(src, opponent)
    from .inputs import hero_entry
    lineup_mod.fill_initial(src, units, hero_entry(src, _extra.get("hero_skill")) if _extra.get("hero_skill") else None)
    wanted = int(race_id)
    candidates = _preview_carried(units, src)
    picked = [u for u, _detail in candidates if u.get("race_id") == wanted
              and (explicit_uid is None or u.get("fighter_id") == explicit_uid)]
    if not picked:
        return None, {}, {}, list(warnings) + ["右阵预览：对手阵容里没有 raceId %s 的单位" % race_id]
    unit = picked[0]
    codes = (progressions or {}).get(unit["uid"]) or {}
    info = {"panel": unit.get("panel"), "overridden": unit.get("panel"),
            "panel_source": {}, "override": {}, "scheme_used": None, "unmodeled": [],
            "warnings": list(warnings)}
    info.update(next((detail for candidate, detail in candidates if candidate is unit), {}))
    return unit, codes, info, list(warnings)


def _preview_pvp_unit(sim, src, race_id, base_race_id, explicit, key, item, team, slot, plugins, side=None):
    """按**真实背包实例**预览（PVP）：与 `/api/simulate` 共用 `from_formation` 的同一条链路。

    返回 (unit, codes, info, warnings)。实例不存在/不在某个本体时由调用方转成错误或空态。
    """
    from aoqi_client.formation_code import encode, pets_by_base, race_info

    from . import lineup as lineup_mod
    from .inputs import from_formation
    from .model import uid_of

    pet, reason = _preview_pvp_instance(sim, src, race_id, base_race_id, explicit, "PVP 预览")
    if pet is None:
        return None, {}, {}, [reason]
    extras = {pet["instance_id"]: item}
    code = encode(side["formation"]) if side and side.get("formation") else encode({"v": 0, "sc": {}, "ps": [{"p": slot, "r": race_id}]})
    choices = dict(((side or {}).get("pvp") or {}).get("instance_choice") or {})
    choices[int(base_race_id)] = pet["instance_id"]
    lineup = {"version": 1, "units": [], "hero": None, "sources": {"kind": "preview"}}
    panel_info = {}
    inp, warnings = from_formation(src, code, _roster_file(sim), lineup, choices,
                                   scene=None, entry_ids=set(), handler_races=(), plugins=plugins,
                                   extras=extras, panel_info=panel_info)
    lineup_mod.fill_initial(src, inp["units"], (inp.get("heroes") or {}).get("0"))
    candidates = _preview_carried(inp["units"], src)
    found = [u for u, _detail in candidates if u.get("uid") == uid_of(0, pet["instance_id"])]
    if not found:
        return None, {}, {}, list(warnings) + ["PVP 预览：实例 %s 没有被构建出来" % pet["instance_id"]]
    unit = found[0]
    detail = panel_info.get(pet["instance_id"]) or {}
    codes = detail.get("codes") or {}
    info = {"panel": detail.get("panel"), "overridden": unit.get("panel"),
            "panel_source": detail.get("panel_source") or {}, "override": detail.get("override") or {},
            "scheme_used": detail.get("scheme_used"), "unmodeled": [], "warnings": []}
    info.update(next((detail for candidate, detail in candidates if candidate is unit), {}))
    return unit, codes, info, list(warnings)


def _opponent_of(sim, payload, query=None):
    """从预览请求里取出对手消息（与 `/api/simulate` 同一个 `_resolve_opponent` 口径）。

    右阵预览是 GET，所以对手参数既可以从请求体的 `right.pvp` 取，也可以从查询串取：
    抓包是 `pcap`/`uid`/`port`；排行榜守阵是 `arena_task`/`arena_uid`/`arena_name`/`arena_file`。
    没有任何来源时返回 None（调用方给「右阵预览需要……」的中文原因）。
    """
    right = payload.get("right") if isinstance(payload, dict) else None
    right_pvp = (right or {}).get("pvp") if isinstance(right, dict) else None
    ref = dict(right_pvp) if isinstance(right_pvp, dict) else {}
    query = query or {}
    arena_ref = {}
    for key, target in (("arena_task", "task"), ("arena_file", "file"),
                        ("arena_uid", "uid"), ("arena_name", "name")):
        value = _first(query, key)
        if value not in (None, ""):
            arena_ref[target] = value
    if arena_ref:
        ref["arena"] = arena_ref
    if not (isinstance(ref.get("pcap"), str) and ref.get("pcap")):
        pcap = _first(query, "pcap")
        if pcap not in (None, ""):
            ref["pcap"] = pcap
    if ref.get("uid") is None:
        uid = _first(query, "uid")
        if uid not in (None, ""):
            ref["uid"] = _int_arg(query, "uid", "uid")
    if ref.get("port") is None:
        port = _first(query, "port")
        if port not in (None, ""):
            ref["port"] = _int_arg(query, "port", "port")
    has_arena = isinstance(ref.get("arena"), dict) and bool(ref["arena"])
    has_pcap = isinstance(ref.get("pcap"), str) and bool(ref["pcap"])
    uid_ok = isinstance(ref.get("uid"), int) and not isinstance(ref.get("uid"), bool)
    if not has_arena and not (has_pcap and uid_ok):
        return None
    return _resolve_opponent(sim, ref)


def _draft_quota(src, race_id, base_codes, item, cfg):
    """按「基础来源编码 → 当前方案的 astrolabe 替换」算**最终生效**的星轮配额（草稿判定用）。"""
    from . import scheme as scheme_mod
    item = item if isinstance(item, dict) else {}
    schemes = scheme_mod.normalize_schemes(item.get("schemes"))
    index = scheme_mod.active_index(item)
    scheme = schemes[index] if 0 <= index < len(schemes) else scheme_mod.normalize_scheme(None)
    codes = dict(base_codes or {})
    if scheme.get("astrolabe") is not None:
        codes = scheme_mod.scheme_codes(scheme, codes, src, race_id, cfg)
    return scheme_mod.astrolabe_quota_from_code(codes.get("astrolabe"), src, race_id, cfg)


def _quota_draft_response(sim, src, race_id, codes, item, scheme_errors, team, slot, role,
                          scene, base_race_id, instance_id, warnings, read_only=False):
    """星轮超出闪耀上限（或闪耀未点亮）时的**超限草稿**响应（规格 §1.5）。

    返回 200 但没有有效面板：`valid=false`、`panel/overridden/initial` 全为 None，`errors` 是逐条
    中文原因，`equipment` / `scheme` / `astrolabe_quota` 仍**完整**给出真实装备与每个位置，
    供界面显示「闪耀星灵 X/3，超过上限」并逐颗取消闪耀。请求不会被静默截断，也不会用旧面板冒充可运行配置。
    """
    from . import jobs as jobs_mod
    from . import progression_catalog
    from . import scheme as scheme_mod
    cfg = src.get("cfg")
    dictionary = src.get("dictionary") or {}
    plugins = sim.plugins()
    pet = dictionary.get(str(race_id)) or {}
    quota = _draft_quota(src, race_id, codes, item, cfg)
    schemes = scheme_mod.normalize_schemes((item or {}).get("schemes"))
    index = scheme_mod.active_index(item or {})
    if 0 <= index < len(schemes):
        codes = scheme_mod.scheme_codes(schemes[index], dict(codes or {}), src, race_id, cfg)
    errors = []
    for message in list(scheme_errors or []) + list(quota["errors"]):
        if message not in errors:
            errors.append(message)
    if not errors:
        errors.append("%s闪耀星灵 %d/%d，超过上限，请先取消闪耀到 %d 颗以内"
                      % (scheme_mod.ASTROLABE_QUOTA_PREFIX, quota["used"], quota["limit"],
                         quota["limit"]))
    unknown = {}
    catalog_items = progression_catalog.catalog(cfg, plugins)
    job_info = jobs_mod.pet_jobs(pet.get("job"), src.get("job_types"))
    shown = jobs_mod.display_jobs(pet.get("job"), src.get("job_types"))
    element = pet.get("attributes")
    for field in ("生命", "速度", "开战生命", "战斗力", "极限战斗力", "天赋", "level"):
        unknown[field] = "配置超限，没有有效面板：先把闪耀星灵取消到 3 颗以内再预览（取消闪耀不会卸下星灵）"
    active_scheme = scheme_mod.scheme_from_codes(src, race_id, codes, cfg, empty_as_unloaded=True)
    skills = _skills(src, pet, unknown)
    terms, terms_missing = _skill_terms(src, skills, unknown)
    return {"race_id": race_id, "team": team, "slot": slot, "role": role, "scene": scene,
            "base_race_id": base_race_id, "instance_id": instance_id,
            "valid": False, "over_limit": bool(quota["over"]), "errors": errors,
            "panel": None, "overridden": None, "initial": None,
            "panel_source": "配置超限，仅供查看", "override_sources": {},
            "unknown_reasons": unknown, "level": None, "power": None, "power_max": None,
            "talent": None, "gifts": None,
            "name": pet.get("orgName") or "", "element": element,
            "element_name": jobs_mod.element_name(element),
            "job": pet.get("job"), "attack": job_info["attack"], "base_job": shown["base"],
            "job_codes": job_info["codes"], "job_groups": job_info["groups"],
            "special_jobs": shown["special"], "special_names": shown["special_names"],
            "dual_groups": shown["dual"], "job_known": shown["known"], "sex": pet.get("sex"),
            "equipment": _equipment(src, codes, catalog_items, unknown),
            "skills": skills, "terms": terms, "terms_missing": terms_missing,
            "plugins": [], "unmodeled": [], "warnings": list(warnings or []),
            "template_key": template_key(race_id, dictionary),
            "slots": {"stargod": scheme_mod.stargod_slots(src, race_id, cfg),
                      "astrolabe": scheme_mod.astrolabe_slots(src, race_id, cfg),
                      "badge": scheme_mod.badge_slots(src, race_id, cfg)},
            "astrolabe_positions": scheme_mod.astrolabe_allowed(src, race_id, cfg),
            "astrolabe_limit": scheme_mod.ASTROLABE_TWINKLE_LIMIT,
            "astrolabe_quota": quota,
            "scheme": active_scheme, "scheme_used": None, "scheme_drafts": [],
            "quota_enforced": True, "read_only": bool(read_only),
            "carry_kind": None, "book_effects": []}


def _unit_preview(sim, query, race, payload=None):
    """单位预览：模板 5／背包面板 + 当前养成方案 + 手工覆盖 + 插件（布阵器与精灵设置页用）。

    旧调用（只传 race_id）行为不变：模板 5 面板 + 自动装配的养成插件，没有模板 5 → 404。
    新参数：team/slot/role/base_race_id/scene/extras/scheme/progression/side；与 /api/simulate
    共用同一条构建链路。提供 side 时按当前阵容取指定格与关联，天觉与书灵从嵌套资料中取，
    分别说明召唤条件与给予主人的效果；没有 side 的旧请求沿用独立预览。
    """
    from . import jobs as jobs_mod
    from . import progression_catalog
    from . import scheme as scheme_mod
    from .sources import template_panel
    src = sim.src()
    plugins = sim.plugins()
    cfg = src.get("cfg")
    dictionary = src.get("dictionary") or {}
    try:
        race_id = int(race)
    except (TypeError, ValueError):
        raise WebDataError("race_id 应为 raceId 整数：%s" % race)
    if str(race_id) not in dictionary:
        raise NotFound("图鉴里没有 raceId %s" % race_id)
    team = _int_arg(query, "team", "team（0 左阵 / 1 右阵）", 0, 1)
    team = 0 if team is None else team
    slot = _int_arg(query, "slot", "slot", 0, 8)
    slot = 0 if slot is None else slot
    role = None
    raw_role = _first(query, "role")
    if raw_role not in (None, ""):
        role = ROLE_ALIASES.get(str(raw_role))
        if role is None:
            raise WebDataError("role 只能是 main/link（或 主/契约/召唤/神使）：%s" % raw_role)
    scene = None
    raw_scene = _first(query, "scene")
    if raw_scene not in (None, ""):
        scene = str(raw_scene)
        known = [item["name"] for item in _scene_list(sim).get("scenes") or []]
        if scene not in known:
            raise WebDataError("未知场景：%s（可用：%s）" % (scene, "、".join(known)))
    side_context = _json_arg(query, "side", "当前阵容")
    if side_context is not None and not isinstance(side_context, dict):
        raise WebDataError("当前阵容 side 应为对象")
    owner_slot = _int_arg(query, "owner_slot", "owner_slot", 0, 8)
    key = ("a%d" % slot
           if role == "link" and side_context is not None else "p%d" % slot)
    extras = _preview_extras(_json_arg(query, "extras", "extras"), key, SIDE_NAMES[team])
    item = dict(extras.get(key) or {})
    given_scheme = False
    scheme_errors = []
    if ("schemes" in item or "scheme" in item or _first(query, "progression")
            or _first(query, "scheme")):
        try:
            _merged, given_scheme = _preview_scheme(src, race_id, query, item)
        except LineupError as e:
            # 方案本身不合法：先记下来。星灵超限要能显示成「可修正草稿」，其余错误照旧 400。
            scheme_errors = list(e.details)
            given_scheme = True
    if item:
        extras[key] = item
    pet = dictionary.get(str(race_id)) or {}
    base_race_id = _int_arg(query, "base_race_id", "base_race_id")
    if base_race_id is None:
        base_race_id = int(pet.get("groupRaceId") or 0) or race_id
    is_whiteboard = race_id == WHITEBOARD_RACE
    is_pvp = scene in PVP_SCENES
    explicit_instance = _int_arg(query, "instance_id", "instance_id")
    template = None
    pvp_unit = None
    is_opponent_preview = False
    warnings = []
    used_instance_id = None
    if is_pvp and not is_whiteboard and team == 1:
        if side_context is not None and payload is None:
            payload = {"right": side_context}
        # PVP 右阵是抓包导入的对手：面板必须从对手记录重建（不能去背包找实例，那会 404）。
        pvp_unit, codes, info, extra_warnings = _preview_opponent_unit(
            sim, src, race_id, explicit_instance, payload, plugins, query)
        if pvp_unit is None:
            raise NotFound("；".join(extra_warnings) or "右阵预览无法构建单位")
        unit_info = info
        units = [pvp_unit]
        progressions = {pvp_unit["uid"]: codes}
        info = {pvp_unit["uid"]: info}
        warnings = list(warnings) + extra_warnings
        used_instance_id = pvp_unit.get("fighter_id")
        is_opponent_preview = True
        template = None
    elif is_pvp and not is_whiteboard:
        # PVP 我方：预览必须与运行同源——用**真实背包实例**（与运行同一套选择规则），
        # 不能拿模板 5 面板冒充背包（Codex 验收 F03）。
        pvp_unit, codes, info, extra_warnings = _preview_pvp_unit(
            sim, src, race_id, base_race_id, explicit_instance, key, item, team, slot, plugins, side_context)
        if pvp_unit is None:
            raise NotFound("；".join(extra_warnings) or "PVP 预览无法构建单位")
        unit_info = info
        units = [pvp_unit]
        progressions = {pvp_unit["uid"]: codes}
        # `info` 在下面按 uid 取值，所以这里必须按同一种形状（uid → 明细）挂上去，
        # 否则会退回过渡实现 `_preview_fallback` 并多出一条「尚未返回 info」的假警告。
        info = {pvp_unit["uid"]: info}
        warnings = list(warnings) + extra_warnings
        used_instance_id = pvp_unit.get("fighter_id")
        template = None
    elif is_whiteboard:
        if not isinstance(item.get("whiteboard"), dict):
            # 既有行为：只传 race_id 的白板没有养成模板 5；给了 whiteboard 面板设置才能预览
            raise NotFound("raceId %s 是白板精英，没有养成模板 5；请先提供 extras.whiteboard 面板设置" % race_id)
    else:
        template = template_panel(src, race_id, 5, wildcard_converted=False)
        if template.get("panel") is None:
            raise NotFound("raceId %s 没有养成模板 5：%s"
                           % (race_id, "；".join(template.get("warnings") or [])))
    # ---- 星轮闪耀上限（用户 2026-10-12 确认的产品规则）：超限或「闪耀未点亮」一律返回
    # **可修正草稿**（无有效面板），不静默截断、不丢基座、不拿旧面板冒充可运行配置（规格 §1.5）。
    # 对手抓包单位是只读观察数据（工具里没有编辑入口，也不该改写真实战报数据）：如实计数并标注
    # `read_only=true`，超限仍然返回无有效面板的草稿，正式模拟也会拒绝。
    if pvp_unit is not None:
        pvp_codes = progressions.get(pvp_unit["uid"]) or {}
        pvp_quota = scheme_mod.astrolabe_quota_from_code(pvp_codes.get("astrolabe"), src, race_id, cfg)
        if pvp_quota["draft"] or pvp_quota.get("unparsed"):
            return _quota_draft_response(sim, src, race_id, pvp_codes, {}, scheme_errors, team, slot,
                                         role, scene, base_race_id, used_instance_id,
                                         warnings + [x for x in pvp_quota["errors"]],
                                         read_only=is_opponent_preview)
    elif not is_whiteboard and not is_opponent_preview:
        # 试用／模板 5：先按「模板编码 → 当前方案替换」算最终星轮编码，超限直接给草稿，
        # 不去构建面板（也不会走到 side_build 的拒绝上）。
        base_codes = (template or {}).get("codes") or {}
        draft = _draft_quota(src, race_id, base_codes, item, cfg)
        if draft["draft"] or draft.get("unparsed"):
            return _quota_draft_response(sim, src, race_id, base_codes, item, scheme_errors, team, slot,
                                         role, scene, base_race_id, used_instance_id, warnings)
    if scheme_errors:
        raise LineupError("养成方案不合法", scheme_errors)
    if pvp_unit is None:
        side = copy.deepcopy(side_context) if side_context is not None else {
            "formation": {"ps": [{"p": slot, "r": race_id}]}, "extras": {}, "affix": 0,
            "scene_plugins_off": [], "scene_plugins_add": [], "pvp": None}
        side.setdefault("extras", {}).update(extras)
        units, progressions, warnings, info = _side_units(src, side, team, plugins)
        warnings = list(warnings)
    if not units:
        raise NotFound("raceId %s 无法构建预览单位" % race_id)
    unit = units[0]
    if side_context is not None and not is_pvp:
        from .model import uid_of
        wanted_uid = uid_of(team, (200 if role == "link" else 100) + slot)
        detail = info.get(wanted_uid) or {}
        unit = next((u for u in units if u["uid"] == wanted_uid), None) or detail.get("unit")
        if not isinstance(unit, dict) or unit.get("race_id") != race_id:
            raise NotFound("当前阵容里没有该位置的预览精灵（raceId %s）" % race_id)
    codes = (progressions or {}).get(unit["uid"]) or {}
    unknown = {}
    unit_info = info.get(unit["uid"]) if isinstance(info, dict) else None
    using_fallback = not isinstance(unit_info, dict)
    if using_fallback:
        unit_info = _preview_fallback(src, plugins, unit, codes, item, unknown)
        warnings = list(warnings) + ["lineup.side_build 尚未返回该单位的 info（Lead 接线中）："
                                     "overridden/panel_source 由本模块按面板与覆盖推算"]
    info_panel = unit_info.get("panel")
    info_overridden = unit_info.get("overridden")
    # panel 保持旧口径：基础来源的面板，不含当前养成方案与手工覆盖。
    # PVP 的基础来源是**真实背包实例**（unit.panel 已含 server 面板），试用是模板 5（panel=None）。
    if is_whiteboard or is_pvp:
        base_panel = dict(info_panel) if isinstance(info_panel, dict) else dict(unit.get("panel") or {})
    elif template is not None and isinstance(template.get("panel"), dict):
        base_panel = dict(template["panel"])
    else:
        base_panel = dict(unit.get("panel") or {})
    if isinstance(info_overridden, dict):
        overridden = dict(info_overridden)                 # lineup 统一链路给出的最终面板
    elif isinstance(info_panel, dict):
        overridden = dict(info_panel)
    else:
        overridden = dict(unit.get("panel") or base_panel)
        if item.get("panel_override"):
            warnings = list(warnings) + ["lineup 没有返回覆盖后的面板（面板为空），本次预览按基础面板显示"]
    override = unit_info.get("override") if isinstance(unit_info.get("override"), dict) else {}
    if not override:
        override = item.get("panel_override") or {}
    scheme_used = unit_info.get("scheme_used")
    if scheme_used is None and using_fallback and given_scheme and item.get("schemes"):
        # 过渡实现拿不到 lineup 的 scheme_used：按请求里给的方案判断主来源
        scheme_used = item["schemes"][scheme_mod.active_index(item)]
    base_label = "对手抓包" if is_opponent_preview else ("背包" if is_pvp else "模板5")
    if override:
        panel_source = "手工覆盖"
    elif scheme_used:
        panel_source = "当前养成方案"
    else:
        panel_source = base_label
    override_sources = {}
    for field in PANEL_KEYS:
        if field in override:
            override_sources[field] = "手工覆盖"
        elif scheme_used and overridden.get(field) != base_panel.get(field):
            override_sources[field] = "当前养成"
        else:
            override_sources[field] = "模板" if base_label == "模板5" else base_label
    initial = unit.get("initial")
    if initial is None:
        from . import lineup as lineup_mod
        lineup_mod.fill_initial(src, [unit], None)
        initial = unit.get("initial")
    if initial is None:
        unknown["initial"] = "面板生命为 0，无法计算开战状态（白板请提供 whiteboard 面板设置）"
    powers = _roster_powers(sim)
    # 对手的战斗力/等级不能用我方背包记录冒充
    roster_power = None if is_opponent_preview else ((powers or {}).get(base_race_id) if is_pvp else None)
    level = codes.get("level")
    if roster_power and roster_power.get("level") is not None:
        level = roster_power["level"]
    if level is None:
        unknown["level"] = "养成编码里没有等级（白板没有养成模板）"
    for field, label in (("power", "战斗力"), ("power_max", "极限战斗力")):
        value = roster_power.get(field) if roster_power else None
        if value is None:
            if is_opponent_preview:
                unknown[field] = "对手抓包记录里没有%s（不按我方背包或图鉴默认值冒充）" % label
            elif not is_pvp:
                unknown[field] = ("当前按模板 5 预览，没有真实%s记录（图鉴里的默认极限战斗力 100 不采用；"
                                  "PVP 场景才会读背包导出）" % label)
            else:
                unknown[field] = "背包导出（output/roster.json）里没有该精灵的真实%s" % label
    job_info = jobs_mod.pet_jobs(pet.get("job"), src.get("job_types"))
    shown_jobs = jobs_mod.display_jobs(pet.get("job"), src.get("job_types"))
    gifts = codes.get("gifts") or None
    if gifts is None:
        unknown["talent"] = "养成编码里没有天赋档位（只有模板 5 的编码带 gifts；白板没有模板）"
    catalog_items = progression_catalog.catalog(cfg, plugins)
    active_scheme = scheme_mod.scheme_from_codes(src, race_id, codes, cfg, empty_as_unloaded=True)
    if all(active_scheme.get(key) is None for key in SCHEME_SOURCES) and given_scheme and item.get("schemes"):
        active_scheme = item["schemes"][scheme_mod.active_index(item)]
    # 已装配的养成插件（与 simulate 同一份清单）+ 手动增减插件；未建模名由装配阶段的同一函数给出
    from .progression_plugins import progression_items
    prog_items, prog_unmodeled, prog_warnings = progression_items(codes, cfg, plugins)
    plugin_ids = [entry.get("id") if isinstance(entry, dict) else entry for entry in prog_items]
    for pid in item.get("plugins") or []:
        if pid not in plugin_ids:
            plugin_ids.append(pid)
    unmodeled = unit_info.get("unmodeled") or prog_unmodeled
    warnings = list(warnings) + [w for w in prog_warnings if w not in warnings]
    skills = _skills(src, pet, unknown)
    terms, terms_missing = _skill_terms(src, skills, unknown)
    result = {"race_id": race_id, "team": team, "slot": slot, "role": role, "scene": scene,
              "base_race_id": base_race_id, "instance_id": used_instance_id,
              "panel": base_panel, "overridden": overridden, "panel_source": panel_source,
              "override_sources": override_sources, "unknown_reasons": unknown,
              "initial": ({"hp": initial.get("hp"), "max_hp": initial.get("max_hp"),
                           "vigour": initial.get("vigour")} if initial else None),
              "level": level, "power": (roster_power or {}).get("power"),
              "power_max": (roster_power or {}).get("power_max"),
              "talent": gifts, "gifts": gifts,
              "name": pet.get("orgName") or "", "element": pet.get("attributes"),
              "element_name": jobs_mod.element_name(pet.get("attributes")),
              "job": pet.get("job"), "attack": job_info["attack"], "base_job": shown_jobs["base"],
              "job_codes": job_info["codes"], "job_groups": job_info["groups"],
              "special_jobs": shown_jobs["special"], "special_names": shown_jobs["special_names"],
              "dual_groups": shown_jobs["dual"], "job_known": shown_jobs["known"],
              "sex": pet.get("sex"),
              # 星轮闪耀上限的当前状态（装备一览与星轮卡片共用同一份计数）
              "astrolabe_limit": scheme_mod.ASTROLABE_TWINKLE_LIMIT,
              "astrolabe_quota": scheme_mod.astrolabe_quota_from_code(
                  (codes or {}).get("astrolabe"), src, race_id, cfg),
              "astrolabe_positions": scheme_mod.astrolabe_allowed(src, race_id, cfg),
              "valid": True, "quota_enforced": True,
              "read_only": bool(is_opponent_preview), "errors": [],
              # 未启用方案里的问题只作草稿诊断（可以保留修正，但不能切换成有效配置）
              "scheme_drafts": list(unit_info.get("scheme_drafts") or []),
              "equipment": _equipment(src, codes, catalog_items, unknown),
              "skills": skills, "terms": terms, "terms_missing": terms_missing,
              "plugins": plugin_ids,
              "unmodeled": unmodeled, "warnings": list(warnings),
              "template_key": unit.get("trial_template") or template_key(race_id, dictionary),
              "slots": {"stargod": scheme_mod.stargod_slots(src, race_id, cfg),
                        "astrolabe": scheme_mod.astrolabe_slots(src, race_id, cfg),
                        "badge": scheme_mod.badge_slots(src, race_id, cfg)},
              "presets": scheme_mod.official_presets(src, race_id),
              "scheme": active_scheme}
    carry_kind = unit_info.get("carry_kind")
    result["carry_kind"] = carry_kind
    result["book_effects"] = list(unit.get("book_effects") or [])
    if carry_kind == "天觉召唤":
        result["carry_note"] = "待召唤：开战时主人有[龙尊权能]且己阵有空格，才召唤到编号最大的空格；使用自身面板和养成。"
    elif carry_kind == "书灵":
        result["initial"] = None
        result["carry_note"] = "书灵给主人提供效果，不作为战斗单位上场。"
        owner = next((u for u in units if u.get("uid") == unit_info.get("owner_uid")), {})
        result["book_effects"] = list(owner.get("book_effects") or unit_info.get("book_effects") or [])
    elif unit.get("summon"):
        result["carry_note"] = "携带天觉召唤：开战时有[龙尊权能]且己阵有空格才召唤到编号最大的空格。"
    elif unit.get("book_race"):
        result["carry_note"] = "携带书灵：效果施加给本精灵，书灵不上场。"
    return result


def _roster_file(sim):
    """读取背包导出原始 JSON；没有文件时提示先运行 roster_main.py。"""
    path = os.path.join(sim.roster_dir, "output", "roster.json")
    if not os.path.isfile(path):
        raise NotFound("找不到背包导出，请先运行 roster_main.py 导出背包")
    try:
        with open(path, encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except (OSError, ValueError) as e:
        raise WebDataError("背包导出读取失败：%s" % e)
    if not isinstance(data, dict):
        raise WebDataError("背包导出应为对象：%s" % path)
    return data


def _roster(sim):
    """背包精灵摘要（实例 ID、种族、**本体**、名称、战斗力）。

    `base_race_id` 由服务端按图鉴 `groupRaceId` 链算出（与 `_preview_pvp_instance`/`from_formation`
    同一套 `race_info`）：背包多是皮肤（如 6986 逆时空·殛战神女 → 本体 6984），前端图鉴只有灵初本体，
    自己归不了组，PVP 实例下拉会把皮肤实例漏掉（复验 R11）。官方资源读不到时不给该字段，前端按原 raceId。
    """
    pets_file = _roster_file(sim).get("pets") or []
    info = {}
    try:
        from aoqi_client.formation_code import race_info

        info = race_info(sim.src().get("dictionary") or {})
    except Exception:                                    # 资源加载失败只影响归组，不影响背包列表
        info = {}
    pets = []
    for pet in pets_file:
        row = {"instance_id": pet.get("instance_id"), "race_id": pet.get("race_id"),
               "name": pet.get("name"), "power_max": pet.get("power_max") or pet.get("power")}
        if info:
            row["base_race_id"] = _base_of_race(info, pet.get("race_id"))
        pets.append(row)
    return {"pets": pets}


def _captures(sim):
    """capture/ 下的抓包文件，按修改时间倒序。"""
    directory = os.path.join(sim.capture_dir, "capture")
    files = []
    if os.path.isdir(directory):
        for name in os.listdir(directory):
            if not name.endswith(".pcapng"):
                continue
            full = os.path.join(directory, name)
            if not os.path.isfile(full):
                continue
            info = os.stat(full)
            files.append({"name": name, "size": info.st_size, "mtime": int(info.st_mtime)})
    files.sort(key=lambda item: (-item["mtime"], item["name"]))
    return {"files": files}


def _opponent_messages(sim, name, port):
    """按接口规则定位并解析抓包里的对手消息，返回 {uid: 对手}。"""
    if not name or "/" in name or "\\" in name or not name.endswith(".pcapng"):
        raise WebDataError("抓包文件名不合法：%s" % name)
    path = os.path.join(sim.capture_dir, "capture", name)
    if not os.path.isfile(path):
        raise NotFound("找不到抓包：%s" % name)
    if port in (None, ""):
        game_port = sim.game_port
    else:
        try:
            game_port = int(port)
        except (TypeError, ValueError):
            raise WebDataError("port 应为整数：%s" % port)
    from .opponents import opponents_from_pcap
    try:
        found = opponents_from_pcap(path, game_port)
    except (PcapError, MessageError, ValueError) as e:
        raise WebDataError("抓包无法解析：%s" % e)
    if not found:
        raise NotFound("抓包中没有对手阵容（16_24_F/16_6_11）")
    return found


def _opponents(sim, name, port):
    """解析抓包里的对手阵容消息，返回只读的 formation 表示。"""
    out = []
    for uid, opp in _opponent_messages(sim, name, port).items():
        formation, _units, _p, extra, warnings = lineup_from_opponent(sim.src(), opp)
        out.append({"uid": uid, "name": opp.get("name"), "formation": formation, "extra": extra,
                    "warnings": warnings, "names": _formation_names(sim.src(), formation)})
    return {"opponents": out}


# ---------------------------------------------------------------- 排行榜守阵（#/arena）

def _arena_capture_dir(sim):
    """排行榜守阵数据目录：与 /api/captures 同一口径（<程序目录>/capture/）。"""
    if sim is None:
        raise SimUnavailable("服务未启用模拟功能")
    return os.path.join(sim.capture_dir, "capture")


def _arena_data(sim, name=None):
    """读 capture/ 下的采集文件并合并；name 为空 = 合并全部。"""
    directory = _arena_capture_dir(sim)
    try:
        return arena_mod.load(directory, name)
    except arena_mod.ArenaPathError as e:
        raise WebDataError(str(e))
    except KeyError as e:
        raise NotFound("找不到采集文件：%s" % (e.args[0] if e.args else name))


def _arena_index(sim):
    """GET /api/arena/index：文件清单 + 7 个任务摘要 + 警告。"""
    directory = _arena_capture_dir(sim)
    data = _arena_data(sim)
    return {"capture_dir": os.path.abspath(directory),
            "files": data["files"],
            "tasks": [arena_mod.task_summary(data, key) for key in arena_mod.TASK_KEYS],
            "warnings": data["warnings"]}


def _arena_task(sim, task, file=None):
    """GET /api/arena/task：某任务的榜单与守阵摘要（defends 不带原始记录）。"""
    if not isinstance(task, str) or not task:
        raise WebDataError("缺少任务参数 task（7 个任务之一：%s）" % "、".join(arena_mod.TASK_KEYS))
    if task not in arena_mod.TASK_BY_KEY:
        raise WebDataError("未知任务：%s（可用：%s）" % (task, "、".join(arena_mod.TASK_KEYS)))
    data = _arena_data(sim, file)
    item = next(entry for entry in data["tasks"] if entry["key"] == task)
    if file is not None and not item["sources"]:
        raise NotFound("该文件没有任务「%s」的采集数据" % arena_mod.task_spec(task)["name"])
    view = arena_mod.task_view(data, task)
    view["warnings"] = data["warnings"]
    return view


def _arena_uid(value, label="uid"):
    """arena 的 uid 参数（查询串是字符串）：缺省 None，非法报中文 400。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise WebDataError("%s 应为整数：%s" % (label, value))
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise WebDataError("%s 应为整数：%s" % (label, value))


def _arena_defend(sim, task, uid=None, name=None, file=None):
    """GET /api/arena/defend：单条守阵详情（阵型/名字/代码/精灵表）。

    「只用本体」的代码与名字要按图鉴 `groupRaceId` 算本体，所以只在官方资源**已经加载过**时
    顺手换算（`loaded_src` 不触发加载）：没加载就按记录原样返回，这个接口必须秒开。
    """
    if not isinstance(task, str) or not task:
        raise WebDataError("缺少任务参数 task（7 个任务之一：%s）" % "、".join(arena_mod.TASK_KEYS))
    if task not in arena_mod.TASK_BY_KEY:
        raise WebDataError("未知任务：%s（可用：%s）" % (task, "、".join(arena_mod.TASK_KEYS)))
    uid_value = _arena_uid(uid)
    player_name = name if isinstance(name, str) and name else None
    if uid_value is None and player_name is None:
        raise WebDataError("需要 uid 或玩家名 name")
    base_of = name_of = None
    if sim is not None and hasattr(sim, "loaded_src"):
        dictionary = (sim.loaded_src() or {}).get("dictionary") or {}
        if dictionary:
            base_of = _memo(functools.partial(arena_config.base_race, dictionary))
            name_of = _memo(functools.partial(_arena_name_of, dictionary))
    data = _arena_data(sim, file)
    detail = arena_mod.detail(data, task, uid=uid_value, name=player_name,
                              base_of=base_of, name_of=name_of)
    if detail is None:
        summary = arena_mod.task_summary(data, task)
        raise NotFound("该名次还没有抓到守阵（%s）" % arena_mod.missing_ranks_text(summary["coverage"]))
    return detail


def _arena_defend_config(sim, task, uid=None, name=None, file=None):
    """GET /api/arena/defend-config：守阵详情的官方配置（加成文字/技能名称/逐只配置）。

    取守阵的方式与 `/api/arena/defend` 完全相同；官方资源只在**这个**接口里按需加载，
    资源不可用时抛 `SimUnavailable`（503），前端据此退回只显示编号。
    """
    if not isinstance(task, str) or not task:
        raise WebDataError("缺少任务参数 task（7 个任务之一：%s）" % "、".join(arena_mod.TASK_KEYS))
    if task not in arena_mod.TASK_BY_KEY:
        raise WebDataError("未知任务：%s（可用：%s）" % (task, "、".join(arena_mod.TASK_KEYS)))
    uid_value = _arena_uid(uid)
    player_name = name if isinstance(name, str) and name else None
    if uid_value is None and player_name is None:
        raise WebDataError("需要 uid 或玩家名 name")
    data = _arena_data(sim, file)
    item = arena_mod.defend(data, task, uid=uid_value, name=player_name)
    if item is None:
        summary = arena_mod.task_summary(data, task)
        raise NotFound("该名次还没有抓到守阵（%s）" % arena_mod.missing_ranks_text(summary["coverage"]))
    src = sim.src()
    from . import progression_catalog
    try:
        catalog_items = progression_catalog.catalog(src.get("cfg"), sim.plugins())
    except Exception:                                          # noqa: BLE001 - 清单不可用时装备条目按未建模
        catalog_items = []
    return arena_config.defend_config(src, item, catalog_items, _equipment, _skills,
                                      kind=arena_mod.TASK_BY_KEY[task]["kind"])


def _arena_qc_buffs(sim):
    """GET /api/arena/qc-buffs：排位防御之力名称表（榜单列表的「防御之力」列用）。

    `/api/arena/task` 不加载官方资源（必须秒开），名称另由这个接口按需加载；
    资源不可用抛 `SimUnavailable`（503），表缺失时 `available` 为假，前端都退回只显示编号。
    """
    table = (sim.src() or {}).get("qc_buffs")
    if table is None:
        return {"available": False, "buffs": {},
                "note": "官方排位防御之力表不可用（qualifyingcompetitionservice 缺失或解析失败）"}
    buffs = {}
    for key, row in table.items():
        if not isinstance(row, dict):
            continue
        buff_id = arena_config._int_of(row.get("id", key))
        if buff_id is None:
            continue
        buffs[str(buff_id)] = {"id": buff_id, "name": row.get("name"), "desc": row.get("desc")}
    return {"available": True, "buffs": buffs, "source": "官方 QCBuffConfig"}


# ---------------------------------------------------------------- 实时对手（#/live）

def _live_max_snapshots(default=20):
    """实时对手快照保留条数：`AOQI_LIVE_MAX_SNAPSHOTS` 可选覆盖。

    默认 20 是既有契约（`LiveWatcher(max_snapshots=20)`，测试也锁了默认值）；
    环境变量只在显式设置且为正整数时生效，非法值一律回落默认值。
    """
    raw = os.environ.get("AOQI_LIVE_MAX_SNAPSHOTS", "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _live_watcher(sim=None, title=None, reset_title=False):
    """实时对手采集器（模块级单例）：测试里 monkeypatch `LIVE_WATCHER` 换成假采集器。

    只读采集游戏内存，不需要 `SimContext`（官方资源只在详情/配置里按需加载）；
    `title` 只在「还没有采集器」或「采集器没在跑」时生效（运行中不改监听窗口）。
    `title` 省略/为 None = **自动识别**（`find_window(None)` 同时找 Air奥奇传说 与 My奥奇传说Pro），
    这时 `reset_title=True` 会让已有采集器切回自动识别（StubWatcher 没有 `reset_title` 就跳过）。
    「查 → 建」在 `_LIVE_LOCK` 里串行：并发请求只会建出一个采集器（`LiveWatcher()` 本身很轻，
    但两个线程各建一个就会各起一个后台线程、泄漏一个）。
    """
    global LIVE_WATCHER
    with _LIVE_LOCK:
        if LIVE_WATCHER is None:
            from .live import LiveWatcher

            LIVE_WATCHER = LiveWatcher(title_part=title, max_snapshots=_live_max_snapshots())
            return LIVE_WATCHER
        watcher = LIVE_WATCHER
    if title:
        setter = getattr(watcher, "set_title", None)
        if callable(setter):
            setter(title)                                   # 运行中会被 LiveWatcher 忽略
        else:
            state = watcher.state() if hasattr(watcher, "state") else {}
            if not state.get("running"):
                watcher.title_part = title
    elif reset_title and title is None:
        resetter = getattr(watcher, "reset_title", None)
        if callable(resetter):
            resetter()                                      # 切回自动识别（运行中同样被忽略）
    return watcher


def _live_state(sim):
    """GET /api/live/state：采集器的纯状态（不起线程、不加载官方资源）。"""
    return _live_watcher(sim).state()


def _live_start(sim, body, headers=None):
    """POST /api/live/start：开始采集（已在跑就直接返回当前状态，不报错）。

    `title` 省略或为 None = 自动识别（Air奥奇传说 / My奥奇传说Pro），并让已有采集器切回自动识别；
    给了 `title` 就必须是去空白后非空的字符串，否则中文 400。
    """
    _check_local_origin(headers)
    title = body.get("title") if isinstance(body, dict) else None
    if title is not None and (not isinstance(title, str) or not title.strip()):
        raise WebDataError("title 应为非空字符串（可省略，默认自动识别 Air奥奇传说 / My奥奇传说Pro）")
    if title is None:
        watcher = _live_watcher(sim, None, reset_title=True)
    else:
        watcher = _live_watcher(sim, title.strip())
    return watcher.start()


def _live_stop(sim, body, headers=None):
    """POST /api/live/stop：停止采集（幂等）。"""
    _check_local_origin(headers)
    return _live_watcher(sim).stop()


def _roster_live_paths(sim=None, program_dir=None):
    """按 sim/program_dir 算 (roster_path, cache_dir)，口径与 SimContext 一致。"""
    roster_dir = getattr(sim, "roster_dir", None) or program_dir
    cache_dir = getattr(sim, "cache_dir", None) or os.path.join(os.path.abspath(program_dir or "."), "cache")
    roster_path = os.path.join(os.path.abspath(roster_dir), "output", "roster.json")
    return roster_path, os.path.abspath(cache_dir)


def _roster_live_sync(sim=None, program_dir=None):
    """背包内存同步实例（实例隔离）：测试钩子优先；为 None 时按 (roster_path, cache_dir) 缓存各自实例。
    ROSTER_LIVE_SYNC 非 None 直接返回它（多 server 共用注入的假同步是测试预期）；
    为 None 时**不覆写模块级变量**，只在 _ROSTER_LIVE_BY_KEY 里查/建，两个不同目录的 server 互不串扰。
    **建对象本身不启线程**（start 才起）。
    """
    if ROSTER_LIVE_SYNC is not None:
        return ROSTER_LIVE_SYNC
    roster_path, cache_dir = _roster_live_paths(sim, program_dir)
    key = (roster_path, cache_dir)
    with _ROSTER_LIVE_LOCK:
        sync = _ROSTER_LIVE_BY_KEY.get(key)
        if sync is None:
            from .roster_live import RosterLiveSync
            sync = RosterLiveSync(roster_path, cache_dir)
            _ROSTER_LIVE_BY_KEY[key] = sync
        return sync


def _roster_live_state(sim, program_dir=None):
    """GET /api/roster/live：纯状态（不触发扫描、不加载官方资源，秒返）。"""
    return _roster_live_sync(sim, program_dir).state()


def _roster_live_start(sim, body, headers=None, program_dir=None):
    """POST /api/roster/live/start：启动常驻同步（幂等）。"""
    _check_local_origin(headers)
    return _roster_live_sync(sim, program_dir).start()


def _roster_live_stop(sim, body, headers=None, program_dir=None):
    """POST /api/roster/live/stop：暂停常驻同步（幂等）。"""
    _check_local_origin(headers)
    return _roster_live_sync(sim, program_dir).stop()


def _roster_live_scan(sim, body, headers=None, program_dir=None):
    """POST /api/roster/live/scan：立即扫一次（3 秒硬超时）；返回 {ok, synced, reason, state}。"""
    _check_local_origin(headers)
    return _roster_live_sync(sim, program_dir).scan_now(timeout=3.0)


def _roster_live_before_recommend(sim, program_dir=None):
    """发起推荐/求解前快扫兜底（best-effort，绝不抛、绝不阻塞任务创建）。

    触发条件（规格 §4.4.3）：同步处于运行态（watching/waiting_game），**或**现有 roster.json
    已过期（>2 天）；已手动暂停（stopped）且快照不旧时不扫。同步成功扫到新数据时记一条日志，
    未开游戏/超时/失败都只记日志后继续用现有 roster.json。
    """
    try:
        sync = _roster_live_sync(sim, program_dir)
        state = sync.state() if hasattr(sync, "state") else {}
        phase = (state or {}).get("phase")
        stale = False
        gen = _parse_roster_generated_at(state)
        if gen is not None and (time.time() - gen) > 2 * 86400:
            stale = True
        if phase not in ("watching", "waiting_game") and not stale:
            return None
        if phase == "unsupported":
            return None
        result = sync.scan_now(timeout=2.0)
        if isinstance(result, dict) and result.get("synced"):
            _LOG.info("发起推荐前已从游戏内存同步最新背包：%s", result.get("state", {}).get("last_summary") or "")
            return result
        _LOG.info("发起推荐前内存快扫未同步到新数据（%s），继续使用现有 roster.json",
                  (result or {}).get("reason") if isinstance(result, dict) else result)
        return result
    except Exception as exc:  # noqa: BLE001 - 兜底失败绝不中断推荐
        _LOG.info("发起推荐前内存快扫失败（忽略，继续用现有 roster.json）：%s", exc)
        return None


def _parse_roster_generated_at(state):
    """state.roster_generated_at（ISO 字符串）→ epoch 秒；解析不了返回 None。"""
    import datetime as _dt
    text = (state or {}).get("roster_generated_at")
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        return _dt.datetime.fromisoformat(text.strip()).timestamp()
    except ValueError:
        return None


def _live_snapshot(watcher, key):
    """按 key 取实时快照；参数非法 400、找不到 404。"""
    if not isinstance(key, str) or not key.strip():
        raise WebDataError("缺少快照 key（key）")
    raw = watcher.snapshot(key.strip())
    if raw is None:
        raise NotFound("找不到这条实时对手快照：%s（服务重启或超出保留条数后会被丢掉）" % key.strip())
    return raw


def _live_kind(raw):
    """快照 → `arena` 的任务种类：排位赛才有防御之力（`buff_id`），其余按竞技场。"""
    return "paiwei" if (raw or {}).get("mode") == "paiwei" else "arena"


def _live_loaded_src(sim):
    """已经加载好的官方资源（不触发加载）；没有/不可用时返回 None。"""
    if sim is None or not hasattr(sim, "loaded_src"):
        return None
    try:
        return sim.loaded_src() or None
    except Exception:                                       # noqa: BLE001 - 资源探测失败按不可用
        return None


def _live_detail(sim, key):
    """GET /api/live/detail：快照 + 与 `/api/arena/defend` 同构的详情 + 可塞进右阵的对手消息。

    官方资源**已经加载过**时顺手把名字/代码换成本体（`base_applied: true`），没加载就按
    记录原样返回——这个接口必须秒开，不因为看一眼实时对手去联网下载资源。
    """
    raw = _live_snapshot(_live_watcher(sim), key)
    base_of = name_of = None
    src = _live_loaded_src(sim)
    dictionary = (src or {}).get("dictionary") or {}
    if dictionary:
        base_of = _memo(functools.partial(arena_config.base_race, dictionary))
        name_of = _memo(functools.partial(_arena_name_of, dictionary))
    item = raw.get("item") or {}
    # 详情与 `/api/arena/defend` 同构：棋盘、名字、加成、代码、精灵表都由 `arena.item_detail` 统一定
    detail = arena_mod.item_detail(item, kind=_live_kind(raw), base_of=base_of, name_of=name_of)
    from .live import public_snapshot

    return {"snapshot": public_snapshot(raw), "detail": detail,
            "message": {"uid": raw.get("uid"), "name": raw.get("name") or "",
                        "cf": item.get("formation") or {},
                        "cl": item.get("pets") or []}}


def _live_config(sim, key):
    """GET /api/live/config：与 `/api/arena/defend-config` 同构的官方配置 + 本体版阵型代码。

    官方资源不可用抛 `SimUnavailable`（503）；`code_base` 是「只用本体」的阵型代码，
    `base_applied` 表示名字与代码是否已经按本体换算（资源可用时为 True）。
    """
    raw = _live_snapshot(_live_watcher(sim), key)
    if sim is None:
        raise SimUnavailable("服务未启用模拟功能")
    src = sim.src()
    from . import progression_catalog

    try:
        catalog_items = progression_catalog.catalog(src.get("cfg"), sim.plugins())
    except Exception:                                       # noqa: BLE001 - 清单不可用按未建模
        catalog_items = []
    item = raw.get("item") or {}
    kind = _live_kind(raw)
    config = arena_config.defend_config(src, item, catalog_items, _equipment, _skills, kind=kind)
    dictionary = src.get("dictionary") or {}
    base_of = _memo(functools.partial(arena_config.base_race, dictionary)) if dictionary else None
    code_base = None
    if base_of is not None:
        try:
            from aoqi_client.formation_code import game_encode

            obj, warnings = arena_mod.game_formation_of(item, skin=False, base_of=base_of)
            config["warnings"].extend(warnings)
            code_base = game_encode(obj)
        except Exception as exc:                            # noqa: BLE001 - 只影响复制代码
            config["warnings"].append("本体版阵型代码生成失败：%s" % exc)
    config["warnings"] = list(dict.fromkeys(config["warnings"]))
    config["code_base"] = code_base
    config["base_applied"] = base_of is not None
    return config


# ---------------------------------------------------------------- 推荐攻阵（Phase 4）

def _recommend_rules_path(program_dir):
    """禁选配置持久化路径（测试可注入 RECOMMEND_RULES_PATH）。"""
    return RECOMMEND_RULES_PATH or arena_config.default_rules_path(program_dir)


def _recommend_rules_get(program_dir):
    try:
        view = arena_config.rules_view(path=_recommend_rules_path(program_dir))
    except arena_config.ModeRuleError as exc:
        raise WebDataError(str(exc))
    # M4：一次加载即知可用后端（与 GET /api/recommend/solvers 同一份数据，前端不必多打一次）
    view["solvers"] = _recommend_solvers()
    return view


def _recommend_solvers():
    """GET /api/recommend/solvers：当前 Python 环境里各求解器后端的可用性。

    **不抛异常**（除了参数无关的意外）：缺 ortools/pymoo/ribs 的默认 Python 3.8 环境里，
    这个接口要照常 200，只是把对应后端的 `available` 标成 False 并把中文安装提示带出去。
    """
    import sys

    try:
        from . import solver as solver_pkg

        report = solver_pkg.dependency_report()
    except Exception as exc:                             # noqa: BLE001 - 缺依赖也只降级
        report = {"ortools": False, "pymoo": False, "ribs": False, "missing": [],
                  "hint": "求解器包不可用：%s" % (exc,)}
    hint = str(report.get("hint") or "")
    rows = []
    #: 2026-12-07：旧版局部搜索已移除，能力表只列新求解器后端（kind 恒为 solver）。
    for name, deps, note in (
            ("pymoo", ("pymoo", "ortools"), "pymoo NSGA-II 多目标进化（单守阵破阵 / 环境池）"),
            ("pymoo_ga", ("pymoo", "ortools"), "pymoo GA 单目标进化（单守阵破阵）"),
            ("map_elites", ("ribs", "ortools"), "pyribs MAP-Elites 质量多样性（环境池互补阵容包）"),
            ("pyribs", ("ribs", "ortools"), "pyribs 的别名（与 map_elites 同一后端）")):
        missing = [item for item in deps if not report.get(item)]
        rows.append({"solver": name, "available": not missing, "kind": "solver",
                     "requires": list(deps), "missing": missing, "note": note})
    return {
        "ok": True,
        "available": True,
        "python": {"version": sys.version.split()[0],
                   "executable": sys.executable},
        "dependencies": {key: bool(report.get(key))
                         for key in ("ortools", "pymoo", "ribs")},
        "missing": list(report.get("missing") or ()),
        "hint": hint,
        "solvers": rows,
        "defaults": {"recommend": recommend_jobs_mod.DEFAULT_SOLVER,
                     "sweep": recommend_jobs_mod.DEFAULT_SOLVER},
        # 两条红线的原样声明（前端在求解器面板上也照样展示一次）
        "redlines": list(arena_config.REDLINES),
        "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
        "experience": {"default_subdir": os.path.join("data", "pvp_experience"),
                       "collect_default": ("solver" if any(row["available"] for row in rows)
                                           else "off")},
    }


def _recommend_rules_post(body, headers, program_dir):
    """POST /api/recommend/rules：更新一个模式的禁用名单（落盘 JSON）。"""
    _check_local_origin(headers)
    if not isinstance(body, dict):
        raise WebDataError("请求体应为 JSON 对象")
    try:
        mode = arena_config.normalize_mode(body.get("mode"))
        ban = arena_config.BanList(body.get("banned_species"), body.get("banned_heroes"),
                                   body.get("banned_psychics"))
        path = _recommend_rules_path(program_dir)
        arena_config.save_mode_bans(mode, ban.banned_species, ban.banned_heroes,
                                    ban.banned_psychics, path=path)
        view = arena_config.rules_view(path=path)
    except arena_config.ModeRuleError as exc:
        raise WebDataError(str(exc))
    view["updated"] = {"mode": mode, "bans": ban.to_dict()}
    return view


def _recommend_capture_dir(sim, program_dir):
    base = getattr(sim, "capture_dir", None) if sim is not None else None
    return os.path.join(os.path.abspath(base or program_dir), "capture")


def _recommend_arena_data(sim, program_dir, file_name=None):
    directory = _recommend_capture_dir(sim, program_dir)
    try:
        return arena_mod.load(directory, name=file_name)
    except (KeyError, OSError, ValueError) as exc:
        raise WebDataError("读取守阵库失败（%s）：%s" % (directory, exc))


def _recommend_opponents(sim, program_dir, flat):
    """GET /api/recommend/opponents：184 守阵库列表（模式过滤 + 模糊搜索 + 分页）。"""
    mode = recommend_sweep_mod.normalize_sweep_mode(flat.get("mode"), default="all")
    query = flat.get("q") or flat.get("query") or ""
    limit = _int_arg(flat, "limit", "limit", low=1, high=500, default=50)
    offset = _int_arg(flat, "offset", "offset", low=0, default=0)
    file_name = flat.get("file") or None
    data = _recommend_arena_data(sim, program_dir, file_name)
    rows = []
    for task in data.get("tasks") or ():
        if mode != recommend_sweep_mod.MODE_ALL:
            if arena_config.mode_of_scene(task.get("scene")) != mode:
                continue
        for defend in task.get("defends") or ():
            summary = recommend_sweep_mod.opponent_summary(task, defend)
            if not recommend_sweep_mod._match_query(summary, query):
                continue
            try:
                light, names, _warnings = arena_mod.formation_of(defend)
            except Exception:                               # noqa: BLE001 - 单条坏数据不拖垮列表
                light, names = {"ps": [], "sc": {}}, {}
            summary["formation"] = light
            summary["names"] = names
            summary["pets_count"] = len(defend.get("pets") or ())
            rows.append(summary)
    rows.sort(key=lambda item: (item.get("task") or "", item.get("rank") is None,
                                item.get("rank") if item.get("rank") is not None else 10 ** 6,
                                str(item.get("opponent_id"))))
    total = len(rows)
    page = rows[offset:offset + limit]
    return {"ok": True, "available": True, "mode": mode,
            "mode_label": recommend_sweep_mod.mode_label(mode),
            "query": query, "total": total, "limit": limit, "offset": offset,
            "count": len(page), "opponents": page,
            "by_mode": _recommend_mode_counts(data),
            "rules": arena_config.mode_presets(),
            "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
            "redlines": list(arena_config.REDLINES), "warnings": list(data.get("warnings") or ())}


def _recommend_mode_counts(data):
    counts = {}
    for task in data.get("tasks") or ():
        key = arena_config.SCENE_MODES.get(task.get("scene"))
        if key is None:
            continue
        counts[key] = counts.get(key, 0) + len(task.get("defends") or ())
    return counts


def _recommend_live_opponent(sim):
    """GET /api/recommend/live-opponent：当前最新实时守阵（只读，无数据返回 available=false）。"""
    watcher = _live_watcher(sim)
    state = watcher.state() if hasattr(watcher, "state") else {}
    latest = (state or {}).get("latest")
    empty = {"ok": True, "available": False, "reason": "还没有实时守阵快照：先在 #/live 开始监听并查看对手守阵",
             "mode": None, "scene": None, "defense_buff": None, "bi": None,
             "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
             "redlines": list(arena_config.REDLINES)}
    if not latest:
        return empty
    try:
        raw = watcher.snapshot(latest)
    except Exception:                                      # noqa: BLE001 - 快照过期按无数据
        raw = None
    if not isinstance(raw, dict):
        return empty
    item = raw.get("item") or {}
    live_mode = raw.get("mode")
    mode = {"paiwei": arena_config.MODE_RANKED,
            "arena": arena_config.MODE_ARENA_CLASSIC}.get(live_mode)
    scene = arena_config.scene_of_mode(mode) if mode else None
    buff = recommend_eval_mod._as_int(item.get("buff_id")) if live_mode == "paiwei" else None
    message = {"uid": raw.get("uid"), "name": raw.get("name") or "",
               "cf": item.get("formation") or {}, "cl": item.get("pets") or []}
    opponent = message
    try:
        opponent = recommend_eval_mod.normalize_opponent(
            dict(message, defense_buff=buff) if buff is not None else message)
    except (TypeError, ValueError):                        # noqa: BLE001 - 结构异常时退回原始消息
        opponent = message
    return {"ok": True, "available": True, "fingerprint": raw.get("key"),
            "updated_at": raw.get("found_at"), "live_mode": live_mode,
            "mode": mode, "mode_label": arena_config.mode_label(mode) if mode else None,
            "scene": scene, "defense_buff": buff, "bi": buff,
            "uid": raw.get("uid"), "name": raw.get("name") or "",
            "cmd": raw.get("cmd"), "power": raw.get("power"),
            "status": "新守阵" if (state or {}).get("latest") == latest else "已更新",
            "formation": raw.get("formation") or {"ps": [], "sc": {}},
            "names": raw.get("names") or {},
            "opponent": opponent,
            "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
            "redlines": list(arena_config.REDLINES)}


def _recommend_context(sim):
    """用 SimContext 已加载的资源拼一份 recommend_eval 的 context（不重复解析 SWF）。"""
    if sim is None:
        raise SimUnavailable("服务未启用模拟功能，无法运行推荐任务")
    src = sim.src()
    roster_path = os.path.join(os.path.abspath(sim.roster_dir), "output", "roster.json")
    roster = recommend_eval_mod.load_roster(roster_path)
    return {"src": src, "plugins": sim.plugins(), "presets": sim.presets(),
            "roster": roster, "handler_races": sim.handler_races(),
            "summon_pairs": _summon_pairs(src),
            "cache_dir": sim.cache_dir, "program_dir": sim.program_dir,
            "roster_path": roster_path, "offline": True, "load_seconds": 0.0}


def _recommend_experience_dir(program_dir):
    """经验池目录：测试可注入 RECOMMEND_EXPERIENCE_DIR；否则 <program_dir>/data/pvp_experience。"""
    if RECOMMEND_EXPERIENCE_DIR:
        return os.path.abspath(RECOMMEND_EXPERIENCE_DIR)
    directory = os.path.join(os.path.abspath(program_dir), "data", "pvp_experience")
    if EXPERIENCE_DIR_AUTOCREATE:
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError:                                   # noqa: BLE001 - 建不了就交给落盘时再试
            pass
    return directory


def _recommend_manager(sim, program_dir):
    """推荐/扫榜任务管理器（按目录隔离缓存；测试可注入 RECOMMEND_MANAGER）。"""
    if RECOMMEND_MANAGER is not None:
        return RECOMMEND_MANAGER
    capture = _recommend_capture_dir(sim, program_dir)
    roster_dir = os.path.abspath(getattr(sim, "roster_dir", None) or program_dir)
    roster_path = os.path.join(roster_dir, "output", "roster.json")
    key = (id(sim), os.path.abspath(program_dir), capture, roster_path)
    with _RECOMMEND_LOCK:
        manager = _RECOMMEND_MANAGERS.get(key)
        if manager is None:
            manager = recommend_jobs_mod.JobManager(
                context_factory=(lambda: _recommend_context(sim)),
                capture_dir=capture, program_dir=program_dir, roster_path=roster_path,
                rules_path=_recommend_rules_path(program_dir),
                experience_dir=_recommend_experience_dir(program_dir))
            _RECOMMEND_MANAGERS[key] = manager
        return manager


def _recommend_jobs_list(sim, program_dir, flat, default_kind=None):
    kind = flat.get("kind") or default_kind
    limit = _int_arg(flat, "limit", "limit", low=1, high=200, default=20)
    manager = _recommend_manager(sim, program_dir)
    return {"ok": True, "jobs": manager.list(kind=kind, limit=limit),
            "running": [item["job_id"] for item in manager.running()],
            "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
            "redlines": list(arena_config.REDLINES)}


def _recommend_job_get(sim, program_dir, job_id):
    manager = _recommend_manager(sim, program_dir)
    job = manager.get(job_id)
    if job is None:
        raise NotFound("找不到推荐任务：%s" % job_id)
    return job


def _reject_unknown_solver(body, kind):
    """显式给了不认识的 solver → 400，绝不静默换成默认后端。

    旧版局部搜索（模板扫榜 / 爬山）已整体删除。前端 localStorage 里残留的旧值或旧脚本
    仍可能把它传上来：这里要给出可读原因（中文），而不是悄悄用 pymoo 跑出另一套结果。
    """
    if not isinstance(body, dict):
        return
    value = body.get("solver")
    if value is None or not str(value).strip():
        return
    text = str(value).strip().lower()
    choices = (recommend_jobs_mod.SWEEP_SOLVERS if kind == "sweep"
               else recommend_jobs_mod.RECOMMEND_SOLVERS)
    if text in choices:
        return
    raise WebDataError("求解器后端 %r 不受支持；旧版局部搜索已移除，请使用 pymoo"
                       "（可选：%s）" % (value, "、".join(choices)))


def _recommend_job_start(sim, body, headers, program_dir, kind):
    _check_local_origin(headers)
    _reject_unknown_solver(body, kind)
    # 方案 C：发起推荐/求解前先做一次 2 秒内存快扫兜底（best-effort，不阻塞）。
    _roster_live_before_recommend(sim, program_dir)
    manager = _recommend_manager(sim, program_dir)
    try:
        if kind == "sweep":
            job = manager.start_sweep(body)
        else:
            job = manager.start_recommend(body)
    except recommend_jobs_mod.JobError as exc:
        raise WebDataError(str(exc))
    except (arena_config.ModeRuleError, recommend_sweep_mod.SweepError, ValueError) as exc:
        raise WebDataError(str(exc))
    return job


def _recommend_job_cancel(sim, program_dir, job_id, headers):
    _check_local_origin(headers)
    manager = _recommend_manager(sim, program_dir)
    job = manager.cancel(job_id)
    if job is None:
        raise NotFound("找不到推荐任务：%s" % job_id)
    return {"ok": True, "job": job}


def _recommend_build_gaps(sim, program_dir, body):
    """POST /api/recommend/build-gaps：攻阵（lineup / formation_code）+ 可选守阵 → 养成差异。"""
    if not isinstance(body, dict):
        raise WebDataError("请求体应为 JSON 对象")
    roster_path = os.path.join(os.path.abspath(getattr(sim, "roster_dir", None) or program_dir),
                              "output", "roster.json")
    try:
        result = recommend_jobs_mod.analyze_build_gaps(
            attacker=body.get("lineup"), code=body.get("formation_code") or body.get("code"),
            opponent=body.get("opponent"), roster_path=roster_path,
            mode=body.get("mode"), bans=body.get("bans"))
    except (ValueError, arena_config.ModeRuleError) as exc:
        raise WebDataError(str(exc))
    return result


def _recommend_formation_code(sim, body):
    """POST /api/recommend/formation-code：lineup → AQ…LEGEND + 往返校验。"""
    if not isinstance(body, dict):
        raise WebDataError("请求体应为 JSON 对象")
    code = body.get("code")
    try:
        if code:
            from aoqi_client.formation_code import game_encode, game_parse, to_game
            raw_code = str(code).strip()
            decoded = decode(raw_code)
            obj, _warnings = to_game(decoded)
            normalized = game_encode(obj)
            parsed = game_parse(raw_code)
            roundtrip = bool(recommend_jobs_mod.cand_mod.roundtrip_ok(raw_code) and parsed.get("ok"))
            return {"ok": True, "formation_code": normalized,
                    "input_code": raw_code,
                    "normalized_code": normalized, "code_roundtrip_ok": roundtrip,
                    "game_errors": list(parsed.get("errors") or ()),
                    "lineup": recommend_candidates_lineup(decoded),
                    "redlines": list(arena_config.REDLINES),
                    "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
                    "note": arena_config.REDLINE_PROGRESSION}
        lineup = body.get("lineup")
        if not isinstance(lineup, dict):
            raise WebDataError("需要 lineup（{mains, links, hero, psychic, transforms}）或 code")
        mains = lineup.get("mains") or []
        if not isinstance(mains, list) or not mains:
            raise WebDataError("lineup.mains 不能为空")
        affix = body.get("affix", lineup.get("affix", 0))
        if isinstance(affix, bool) or not isinstance(affix, int) or not 0 <= affix <= 9:
            raise WebDataError("affix 应为 0–9 的整数")
        code_out, decoded = recommend_jobs_mod.cand_mod.code_from_lineup(
            mains, lineup.get("links") or (), lineup.get("hero"), lineup.get("psychic"),
            lineup.get("transforms") or (), affix=affix)
    except (ValueError, TypeError) as exc:
        if isinstance(exc, WebDataError):
            raise
        raise WebDataError("阵型代码生成失败：%s" % exc)
    except Exception as exc:                                # noqa: BLE001 - 编解码失败给人话
        raise WebDataError("阵型代码生成失败：%s：%s" % (type(exc).__name__, exc))
    return {"ok": True, "formation_code": code_out,
            "normalized_code": code_out,
            "code_roundtrip_ok": recommend_jobs_mod.cand_mod.roundtrip_ok(code_out),
            "lineup": recommend_candidates_lineup(decoded),
            "redlines": list(arena_config.REDLINES),
            "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
            "note": arena_config.REDLINE_PROGRESSION}


def recommend_candidates_lineup(decoded):
    """解码结构 → 公开阵容元数据（沿用 recommend_candidates.lineup_of_code 的口径）。"""
    try:
        return recommend_jobs_mod.cand_mod.lineup_of_code(decoded)
    except Exception:                                       # noqa: BLE001 - 元数据只作展示
        return None


# ---------------------------------------------------------------- 新精灵头像的自动检查与后台补齐

class AvatarJobError(WebDataError):
    """头像接口的 400：带一个 `code`（`cooldown` / `no_renderer` / `running` / `launch`）供前端区分。"""

    def __init__(self, message, code=None):
        super(AvatarJobError, self).__init__(message)
        self.code = code


def _avatar_dirs(sim, program_dir):
    """头像相关的三个目录：程序目录（out/ffdec）、缓存目录、任务目录（`<cache>/avatar-jobs`）。

    `sim` 为 None（只起查看器、不启用模拟）时按 `program_dir` 推：缓存目录就当 `<程序目录>/cache`，
    这样 `/api/avatar/status` 在没有 SimContext 的测试里也能跑（它不加载官方资源）。
    """
    program = os.path.abspath(sim.program_dir if sim is not None else program_dir)
    cache = os.path.abspath(sim.cache_dir) if sim is not None else os.path.join(program, "cache")
    job_dir = _avatar_job_dir(sim) if sim is not None else avatar_jobs.jobs_dir(cache)
    return {"program": program, "cache": cache, "job_dir": job_dir}


def _avatar_job_dir(sim):
    """头像任务目录（规格 §8.6 的命名）：`<SimContext.cache_dir>/avatar-jobs`。"""
    if sim is None:
        return None
    return avatar_jobs.jobs_dir(sim.cache_dir)


def _hours_text(hours):
    """冷却小时数 → 中文（6 → 「6」，1.5 → 「1.5」）。"""
    value = float(hours or 0)
    return "%d" % value if value.is_integer() else ("%g" % value)


def _avatar_status(sim, program_dir, auto=False):
    """GET /api/avatar/status：只读三个东西（manifest.json、`latest.json`、`ffdec.jar` 存在性）。

    **不加载官方资源**（不碰 `SimContext.src()`，那条路要联网/解析 4 秒），**绝不触发同步**。
    """
    dirs = _avatar_dirs(sim, program_dir)
    manifest = avatar_jobs.manifest_info(dirs["program"])
    local_name = avatar_jobs.local_version(dirs["cache"])
    report = avatar_jobs.report_of(dirs["job_dir"])
    jobs = avatar_jobs.list_jobs(dirs["job_dir"], avatar_jobs.pid_alive, limit=None)
    running = avatar_jobs.running_job(jobs)
    current = running or (jobs[0] if jobs else None)
    status = {
        "available": manifest is not None,
        "manifest": manifest,
        "local": {"versiondata": local_name,
                  "versiondata_is_newer": avatar_jobs.version_is_newer(
                      local_name, (manifest or {}).get("manifest_name")),
                  "sources_cache": avatar_jobs.sources_cache(dirs["cache"])},
        "gap": avatar_jobs.gap_summary(report),
        "report": avatar_jobs.summarize_report(report),
        "renderer": avatar_jobs.renderer_info(dirs["program"], manifest),
        "cooldown": avatar_jobs.cooldown(dirs["job_dir"]),
        "job": avatar_jobs.job_summary(current),
        "job_dir": os.path.abspath(dirs["job_dir"]),
        "notes": [],
    }
    notes = status["notes"]
    if manifest is None:
        notes.append("manifest.json 读不到：页面没有官方头像可用（界面按 CSS + 文字降级）")
    if not status["renderer"]["jar"]:
        notes.append("本机没有便携 FFDec（%s/ffdec.jar），无法后台补齐头像" % status["renderer"]["ffdec_dir"])
    if not auto:
        notes.append("自动补齐已关闭（本服务未启用，或环境变量 AOQI_AVATAR_AUTO_SYNC=0）；可用手动补齐")
    if status["local"]["sources_cache"].get("present"):
        notes.append(status["local"]["sources_cache"].get("note"))
    status["auto"] = avatar_jobs.auto_decision(status, enabled=bool(auto))
    return status


def _avatar_job_status(sim, program_dir, job_id=None):
    """GET /api/avatar/sync：一条任务的运行状态（缺 `job` 用最近一条 / 正在跑的那条）。"""
    dirs = _avatar_dirs(sim, program_dir)
    jobs = avatar_jobs.list_jobs(dirs["job_dir"], avatar_jobs.pid_alive, limit=None)
    if job_id not in (None, ""):
        text = str(job_id)
        if not webjobs.JOB_ID_RE.match(text):
            raise WebDataError("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % job_id)
        entry = next((item for item in jobs if item.get("job_id") == text), None)
        if entry is None:
            raise NotFound("找不到头像同步任务：%s" % text)
    else:
        entry = avatar_jobs.running_job(jobs) or (jobs[0] if jobs else None)
        if entry is None:
            raise NotFound("还没有头像同步任务")
    return avatar_jobs.job_summary(entry)


def _avatar_job_log(sim, program_dir, job_id, lines=None):
    """GET /api/avatar/sync/log：日志尾部（id 非法 400、日志不存在 404）。"""
    if not job_id:
        raise WebDataError("缺少任务 id（id）")
    dirs = _avatar_dirs(sim, program_dir)
    try:
        tail = avatar_jobs.log_tail(dirs["job_dir"], job_id, lines)
    except ValueError as exc:
        raise WebDataError(str(exc))
    return {"job_id": job_id, "lines": tail}


def _avatar_job_start(sim, body, headers=None):
    """POST /api/avatar/sync/start：写占位状态 → **不提权**启动 `tools/sync_new_avatars.py`。

    HTTP 层是多线程的，「查有没有任务在跑 → 定 id → 写占位」在 `_START_LOCK` 里串行；
    「冷却中 / 已有任务在跑 / 环境不满足」都在**起进程之前**用中文 400 拒绝（带 `code`）。
    跨进程的单飞由脚本自己的 `<job-dir>/sync.lock` 保证。
    """
    _check_local_origin(headers)
    if sim is None:
        raise SimUnavailable("服务未启用模拟功能")
    try:
        params = avatar_jobs.validate_request(body)
    except ValueError as exc:                            # 参数不合法 → 中文 400（不是 500）
        raise WebDataError(str(exc))
    dirs = _avatar_dirs(sim, None)
    renderer = avatar_jobs.renderer_info(dirs["program"])
    if not renderer["jar"]:
        raise AvatarJobError("本机没有便携 FFDec（%s/ffdec.jar），无法补齐头像"
                             % renderer["ffdec_dir"], code="no_renderer")
    directory = dirs["job_dir"]
    with _START_LOCK:
        jobs = avatar_jobs.list_jobs(directory, avatar_jobs.pid_alive, limit=None)
        current = avatar_jobs.running_job(jobs)
        if current is not None:
            raise AvatarJobError("已有头像同步在运行（%s，%s）"
                                 % (current.get("job_id"), current.get("state")), code="running")
        cooled = avatar_jobs.cooldown(directory)
        if cooled.get("active") and not params.get("force"):
            started = cooled.get("last_started") or 0
            when = time.strftime("%m-%d %H:%M", time.localtime(started)) if started else "—"
            raise AvatarJobError("距上次检查不足 %s 小时（上次 %s，%s），如需立即检查请点『立即补齐』"
                                 % (_hours_text(cooled.get("hours")), cooled.get("last_job") or "—", when),
                                 code="cooldown")
        os.makedirs(directory, exist_ok=True)
        base_id = avatar_jobs.new_job_id(time.time())
        job_id, index = base_id, 1
        while os.path.exists(os.path.join(directory, job_id + ".json")):
            index += 1
            job_id = "%s-%d" % (base_id, index)
        pending_args = avatar_jobs.paths_for(dirs["program"], dirs["cache"])
        pending_args["force"] = bool(params.get("force"))
        placeholder = webjobs.pending_state(job_id, params["kind"], pending_args)
        placeholder["progress"] = {"stage": "parse", "done": 0, "total": None}
        _write_job_state(directory, job_id, placeholder)
    runner = AVATAR_JOB_RUNNER or avatar_jobs.default_runner(dirs["program"])
    try:
        avatar_jobs.launch(dirs["program"], directory, job_id, pending_args, runner)
    except Exception as exc:                             # noqa: BLE001 - 起进程失败一律中文 400
        _write_job_state(directory, job_id, dict(placeholder, finished=time.time(),
                                                 exit_code=-1, error="启动失败：%s" % exc))
        raise AvatarJobError("启动头像同步失败：%s" % exc, code="launch")
    return {"job_id": job_id, "state": "运行中", "progress": placeholder["progress"]}


# ---------------------------------------------------------------- 抓取任务（#/data 的「更新数据」页）

def _arena_job_dir(sim):
    """守阵抓取的任务目录：`<capture_dir>/capture/arena-jobs/`（与采集文件同一口径）。"""
    return os.path.join(_arena_capture_dir(sim), "arena-jobs")


def _roster_job_dir(sim):
    """背包/仓库更新的任务目录：`<capture_dir>/capture/roster-jobs/`（与守阵任务并列）。"""
    return os.path.join(_arena_capture_dir(sim), "roster-jobs")


def _write_job_state(directory, job_id, state):
    """写任务状态文件：先写 `.tmp` 再 `os.replace`（与 run_job.py 同一口径）。"""
    webjobs.write_state(os.path.join(directory, job_id + ".json"), state)


def _running_capture_job(sim):
    """正在跑的抓包任务 → `(任务, 工具名)`；没有就是 `(None, None)`。

    先看守阵、再看背包更新。两处都用 pktmon（全局只有一个抓包会话），
    所以两个工具共用一个「同一时间只允许一个任务」的判断。
    `limit=None`：互斥要看全部任务，不能被列表的「最近 20 条」截断。
    """
    for directory, module, label in ((_arena_job_dir(sim), arena_jobs, "守阵抓取"),
                                     (_roster_job_dir(sim), roster_jobs, "背包更新")):
        current = module.running_job(module.list_jobs(directory, module.pid_alive, limit=None))
        if current is not None:
            return current, label
    return None, None


# 两个工具的 start 都是「先查有没有任务在跑，再写占位状态」：HTTP 层是多线程的
# （`ThreadingHTTPServer`），这一段必须串行——否则两次并发 POST 会同时通过检查、
# 甚至算出同一个任务 id，最后两个抓包进程抢同一份状态文件（两次 UAC、两个 pktmon 会话）。
# 锁只包「查 → 定 id → 写占位」；提权启动（可能等 UAC 几十秒）在锁外，第二次请求
# 会看到刚写下的占位状态并拿到 400。
_START_LOCK = threading.Lock()

# 提权超时（UAC 弹窗还开着）：任务没被标成失败，状态留在「等待提权」，
# 用户随后点「是」仍会启动——这条提示同时写进状态文件供日志/排查用。
UAC_TIMEOUT_NOTE = "等待管理员确认超时（UAC 弹窗还没点）：任务仍算等待提权，若你随后点了『是』会照常启动"


def _reserve_job(sim, module, directory, params):
    """在锁里占位一个任务：返回 `(job_id, 占位状态)`；已经有任务在跑就抛 400。"""
    with _START_LOCK:
        current, label = _running_capture_job(sim)
        if current is not None:
            raise WebDataError("已有抓取任务在运行（%s，%s，%s）"
                               % (current.get("job_id"), label, current.get("state")))
        os.makedirs(directory, exist_ok=True)
        base_id = module.new_job_id(time.time())
        job_id, index = base_id, 1
        while os.path.exists(os.path.join(directory, job_id + ".json")):
            index += 1
            job_id = "%s-%d" % (base_id, index)
        placeholder = webjobs.pending_state(job_id, params["kind"], params)
        _write_job_state(directory, job_id, placeholder)
        return job_id, placeholder


def _arena_jobs_index(sim):
    """GET /api/arena/jobs：种类表 + 7 个任务 + 最近任务 + 正在跑的那个。"""
    directory = _arena_job_dir(sim)
    jobs = arena_jobs.list_jobs(directory, arena_jobs.pid_alive)
    return {"kinds": arena_jobs.KINDS,
            "tasks": [{"key": task["key"], "name": task["name"]} for task in arena_mod.TASKS],
            "jobs": jobs,
            "running": arena_jobs.running_job(jobs),
            "job_dir": os.path.abspath(directory),
            "warnings": []}


def _arena_jobs_log(sim, job_id, lines=None):
    """GET /api/arena/jobs/log：日志尾部（id 非法 400、日志不存在 404）。"""
    if not job_id:
        raise WebDataError("缺少任务 id（id）")
    try:
        tail = arena_jobs.log_tail(_arena_job_dir(sim), job_id, lines)
    except ValueError as exc:
        raise WebDataError(str(exc))
    return {"job_id": job_id, "lines": tail}


def _pvp_benchmark_dir(program_dir, server=None):
    """PVP 基准目录：优先服务上挂的 PVP 管理器，其次 <程序目录>/data/pvp_benchmarks。

    管理器（`/api/pvp-export/*`）可能被配置到别的目录（测试全部是 tmp_path），出战阵型码必须
    和它落在同一个目录里，否则 live 采集读不到推荐页刚上报的代码。
    """
    manager = getattr(server, "pvp_export_manager", None) if server is not None else None
    directory = getattr(manager, "benchmark_dir", None)
    if directory:
        return os.path.abspath(directory)
    return os.path.join(os.path.abspath(program_dir), "data", "pvp_benchmarks")


def _active_code_module():
    """惰性 import tools/air_pvp_export.py（读写出战阵型码只走它这一处）。"""
    try:
        from tools import air_pvp_export as export
    except Exception as exc:                           # noqa: BLE001
        raise WebDataError("阵型码状态模块不可用（tools/air_pvp_export.py）：%s" % exc)
    return export


def _pvp_active_code_get(program_dir, server=None):
    """GET /api/pvp/active-attack-code：读我方当前出战阵型码（没有文件时 code=null）。"""
    export = _active_code_module()
    directory = _pvp_benchmark_dir(program_dir, server)
    info = export.load_active_code(directory)
    if info is None:
        return {"available": False, "code": None, "scene": None, "updated_at": None,
                "source": None, "path": export.active_code_path(directory),
                "note": "还没有上报过我方出战阵型码（在推荐页点「复制阵型代码」即可静默上报）"}
    payload = {"available": bool(info.get("code")) and not info.get("problem"),
               "code": info.get("code"), "scene": info.get("scene"),
               "updated_at": info.get("updated_at"), "source": info.get("source"),
               "path": info.get("path")}
    if info.get("problem"):
        payload["problem"] = info["problem"]
    return payload


def _pvp_active_code_post(program_dir, body, headers=None, server=None):
    """POST /api/pvp/active-attack-code：写入我方当前出战阵型码（带格式校验）。"""
    _check_local_origin(headers)
    export = _active_code_module()
    if not isinstance(body, dict):
        raise WebDataError("请求体应为 JSON 对象")
    code = body.get("code")
    scene = body.get("scene")
    source = body.get("source") or "web"
    if not isinstance(code, str) or not code.strip():
        raise WebDataError("缺少阵型代码 code")
    if scene is not None and not isinstance(scene, str):
        raise WebDataError("scene 应为字符串或 null：%r" % (scene,))
    try:
        payload = export.write_active_code(_pvp_benchmark_dir(program_dir, server), code,
                                          scene=scene, source=source)
    except export.ExportError as exc:
        raise WebDataError(str(exc))
    return {"ok": True, "code": payload["code"], "scene": payload["scene"],
            "updated_at": payload["updated_at"], "source": payload["source"],
            "path": export.active_code_path(_pvp_benchmark_dir(program_dir, server)),
            "note": "已记录为「我方当前出战阵型码」；live 采集新战报时会核验出战主精灵，一致才自动绑定"}

def _check_local_origin(headers):
    """抓取只接受本机页面发起：请求头有 `Origin` 时校验主机名。"""
    origin = headers.get("Origin") if headers else None
    if not origin:
        return
    if urlparse(origin).hostname in ("127.0.0.1", "localhost", "::1"):
        return
    raise WebDataError("只接受本机页面发起抓取")


def _arena_jobs_start(sim, body, headers=None):
    """POST /api/arena/jobs/start：写占位状态 → 提权启动 run_job.py。

    提权仍由用户在 Windows 弹窗里确认（网页不能替用户点 UAC）；启动失败把占位状态改成失败。
    """
    _check_local_origin(headers)
    directory = _arena_job_dir(sim)
    try:
        params = arena_jobs.validate_request(body)
    except ValueError as exc:                           # 参数不合法 → 中文 400（不是 500）
        raise WebDataError(str(exc))
    params["out"] = os.path.abspath(_arena_capture_dir(sim))
    job_id, placeholder = _reserve_job(sim, arena_jobs, directory, params)
    runner = ARENA_JOB_RUNNER or arena_jobs.default_runner(sim.program_dir)
    try:
        arena_jobs.launch(sim.program_dir, directory, job_id, params, runner)
    except subprocess.TimeoutExpired:                   # UAC 还没点：不当作失败，名额继续占着
        _write_job_state(directory, job_id, dict(placeholder, error=UAC_TIMEOUT_NOTE))
        return {"job_id": job_id, "state": "等待提权", "note": UAC_TIMEOUT_NOTE}
    except Exception as exc:                            # noqa: BLE001 - 提权被取消/失败都回中文 400
        _write_job_state(directory, job_id, dict(placeholder, finished=time.time(),
                                                 exit_code=-1, error=str(exc)))
        raise WebDataError("启动抓取失败：%s" % exc)
    return {"job_id": job_id,
            "state": "运行中" if params["kind"] == "dry_run" else "等待提权"}


# ---------------------------------------------------------------- 背包与仓库更新任务（#/data 的工具卡 2）

def _roster_jobs_index(sim):
    """GET /api/roster/jobs：种类表 + 最近任务 + 正在跑的那个。"""
    directory = _roster_job_dir(sim)
    jobs = roster_jobs.list_jobs(directory, roster_jobs.pid_alive)
    return {"kinds": roster_jobs.KINDS,
            "jobs": jobs,
            "running": roster_jobs.running_job(jobs),
            "job_dir": os.path.abspath(directory)}


def _roster_jobs_log(sim, job_id, lines=None):
    """GET /api/roster/jobs/log：日志尾部（id 非法 400、日志不存在 404）。"""
    if not job_id:
        raise WebDataError("缺少任务 id（id）")
    try:
        tail = roster_jobs.log_tail(_roster_job_dir(sim), job_id, lines)
    except ValueError as exc:
        raise WebDataError(str(exc))
    return {"job_id": job_id, "lines": tail}


def _roster_jobs_start(sim, body, headers=None):
    """POST /api/roster/jobs/start：写占位状态 → 提权启动 `tools/roster/run_job.py`。

    提权仍由用户在 Windows 弹窗里确认（网页不能替用户点 UAC）；启动失败把占位状态改成失败。
    输出目录/缓存目录/抓包目录都按 `SimContext` 的口径传下去：写出的 `output/roster.json`
    就是查看器读的那一份。
    """
    _check_local_origin(headers)
    directory = _roster_job_dir(sim)
    try:
        params = roster_jobs.validate_request(body)
    except ValueError as exc:                           # 参数不合法（含阵型代码有误）→ 中文 400
        raise WebDataError(str(exc))
    params["out"] = os.path.abspath(os.path.join(sim.roster_dir, "output"))
    params["cache"] = os.path.abspath(sim.cache_dir)
    params["capture_dir"] = os.path.abspath(_arena_capture_dir(sim))
    job_id, placeholder = _reserve_job(sim, roster_jobs, directory, params)
    runner = ROSTER_JOB_RUNNER or roster_jobs.default_runner(sim.program_dir)
    try:
        roster_jobs.launch(sim.program_dir, directory, job_id, params, runner)
    except subprocess.TimeoutExpired:                   # UAC 还没点：不当作失败，名额继续占着
        _write_job_state(directory, job_id, dict(placeholder, error=UAC_TIMEOUT_NOTE))
        return {"job_id": job_id, "state": "等待提权", "note": UAC_TIMEOUT_NOTE}
    except Exception as exc:                            # noqa: BLE001 - 提权被取消/失败都回中文 400
        _write_job_state(directory, job_id, dict(placeholder, finished=time.time(),
                                                 exit_code=-1, error=str(exc)))
        raise WebDataError("启动更新失败：%s" % exc)
    return {"job_id": job_id, "state": "等待提权"}


# ---------------------------------------------------------------- 新精灵自动探测与一键自动建模

class ModelJobError(WebDataError):
    """建模接口的 400：带一个 `code`（`running` / `no_dsh` / `launch` / `bad_args`）供前端区分。"""

    def __init__(self, message, code=None):
        super(ModelJobError, self).__init__(message)
        self.code = code


def _model_dirs(sim, program_dir):
    """建模相关的目录：程序目录、缓存目录、任务目录（`<缓存>/model-jobs`）、图鉴输出目录。

    `sim` 为 None（只起查看器、不启用模拟）时按 `program_dir` 推：缓存目录就当
    `<程序目录>/cache`，这样 `/api/model/status` 在没有 SimContext 的测试里也能跑
    （它只读文件，不加载官方资源）。
    """
    program = os.path.abspath(sim.program_dir if sim is not None else program_dir)
    cache = os.path.abspath(sim.cache_dir) if sim is not None else os.path.join(program, "cache")
    return {"program": program, "cache": cache, "job_dir": model_jobs.jobs_dir(cache),
            "out": os.path.join(program, "output")}


def _model_jobs_list(directory, limit=20):
    """建模任务列表（`limit=None` 看全部，互斥判定要用全部）。"""
    return model_jobs.list_jobs(directory, model_jobs.pid_alive, limit=limit)


def _model_running(directory):
    """正在跑的建模任务（没有就是 None）。"""
    return model_jobs.running_job(_model_jobs_list(directory, limit=None))


def _reload_state_of(sim):
    return sim.reload_state() if sim is not None else None


def _model_status(sim, program_dir, auto=False):
    """GET /api/model/status：只读扫描状态 / 报告 / dsh 可用性；顺带把该热重载的重载掉。

    **不加载官方资源**（不碰 `SimContext.src()`）、**绝不触发扫描**；唯一副作用是
    「最新一次成功的扫描/建模还没重载」时调一次 `sim.reload_if_needed`（清缓存 + 重载注册表）。
    """
    dirs = _model_dirs(sim, program_dir)
    reload_state = _reload_state_of(sim)
    pending = model_jobs.reload_candidate(dirs["job_dir"], reload_state)
    if pending is not None and sim is not None:
        sim.reload_if_needed(pending["job_id"], True)
        reload_state = _reload_state_of(sim)
    return model_jobs.status_summary(dirs["program"], dirs["cache"], enabled=bool(auto),
                                     running=_model_running(dirs["job_dir"]),
                                     reload_state=reload_state)


def _model_job_status(sim, program_dir, job_id=None):
    """GET /api/model/sync：一条任务的运行状态（缺 `job` 用正在跑的那条 / 最近一条）。"""
    dirs = _model_dirs(sim, program_dir)
    jobs = _model_jobs_list(dirs["job_dir"], limit=None)
    if job_id not in (None, ""):
        text = str(job_id)
        if not webjobs.JOB_ID_RE.match(text):
            raise WebDataError("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % job_id)
        entry = next((item for item in jobs if item.get("job_id") == text), None)
        if entry is None:
            raise NotFound("找不到建模任务：%s" % text)
    else:
        entry = model_jobs.running_job(jobs) or (jobs[0] if jobs else None)
        if entry is None:
            raise NotFound("还没有建模任务")
    summary = model_jobs.job_summary(entry)
    if sim is not None and entry.get("finished") \
            and model_sync.int_or_none(entry.get("exit_code")) == 0:
        pending = model_jobs.reload_candidate(dirs["job_dir"], sim.reload_state())
        if pending is not None and pending["job_id"] == entry.get("job_id"):
            sim.reload_if_needed(pending["job_id"], True)
    summary["reload"] = _reload_state_of(sim)
    return summary


def _model_job_log(sim, program_dir, job_id, lines=None):
    """GET /api/model/sync/log：日志尾部（id 非法 400、日志不存在 404）。"""
    if not job_id:
        raise WebDataError("缺少任务 id（id）")
    dirs = _model_dirs(sim, program_dir)
    try:
        tail = model_jobs.log_tail(dirs["job_dir"], job_id, lines)
    except ValueError as exc:
        raise WebDataError(str(exc))
    return {"job_id": job_id, "lines": tail}


def _reserve_model_job(dirs, params):
    """在 `_START_LOCK` 里占位一个建模任务：返回 `(job_id, 占位状态, 参数)`。

    HTTP 层是多线程的，「查有没有任务在跑 → 定 id → 写占位」必须串行，否则两次并发 POST
    会算出同一个任务 id、抢同一份状态文件。建模任务**只和自己互斥**：抓包任务要 pktmon +
    管理员，与建模互不影响，所以这里不查 `_running_capture_job`。
    """
    directory = dirs["job_dir"]
    with _START_LOCK:
        current = _model_running(directory)
        if current is not None:
            raise ModelJobError("已有建模任务在运行（%s，%s）"
                                % (current.get("job_id"), current.get("state")), code="running")
        os.makedirs(directory, exist_ok=True)
        base_id = model_jobs.new_job_id(time.time())
        job_id, index = base_id, 1
        while os.path.exists(os.path.join(directory, job_id + ".json")):
            index += 1
            job_id = "%s-%d" % (base_id, index)
        args = dict(params, out=dirs["out"], cache=dirs["cache"])
        placeholder = webjobs.pending_state(job_id, params["kind"], args)
        placeholder["progress"] = {"stage": "resources" if params["kind"] == "scan"
                                   else "snapshot"}
        _write_job_state(directory, job_id, placeholder)
    return job_id, placeholder, args


def _model_job_start(sim, kind, body, headers=None):
    """POST /api/model/{scan,build}/start：写占位状态 → **不提权**启动 `tools/model/run_job.py`。

    「已有任务在跑 / 参数不合法 / 没有 dsh」都在**起进程之前**用中文 400 拒绝（带 `code`）。
    测试注入 `MODEL_JOB_RUNNER` 时跳过 dsh 可用性检查（既不读用户主目录，也不起进程）。
    """
    _check_local_origin(headers)
    if sim is None:
        raise SimUnavailable("服务未启用模拟功能")
    try:
        params = model_jobs.validate_start(kind, body)
    except ValueError as exc:
        raise ModelJobError(str(exc), code="bad_args")
    dirs = _model_dirs(sim, None)
    dsh = model_jobs.dsh_availability()
    if kind == "build" and MODEL_JOB_RUNNER is None and not dsh["available"]:
        raise ModelJobError(dsh["reason"] or "本机没有可用的 dsh 派发脚本", code="no_dsh")
    job_id, placeholder, args = _reserve_model_job(dirs, params)
    runner = MODEL_JOB_RUNNER or model_jobs.default_runner(dirs["program"])
    try:
        command = model_jobs.launch(dirs["program"], dirs["cache"], job_id, kind, args,
                                    runner=runner)
    except Exception as exc:                              # noqa: BLE001 - 起进程失败一律中文 400
        _write_job_state(dirs["job_dir"], job_id,
                         dict(placeholder, finished=time.time(), exit_code=-1,
                              error="启动失败：%s" % exc))
        raise ModelJobError("启动建模任务失败：%s" % exc, code="launch")
    return {"job_id": job_id, "kind": kind, "state": "启动中", "params": params,
            "command": command, "dsh": dsh}


def _model_reload(sim, headers=None):
    """POST /api/model/reload：立刻清缓存并重载插件注册表（自动建模后的手动按钮）。"""
    _check_local_origin(headers)
    if sim is None:
        raise SimUnavailable("服务未启用模拟功能")
    state = sim.reload(include_sources=True)
    return {"reload": state,
            "notes": ["已清掉常驻缓存并重载插件注册表；官方资源在下次调用模拟接口时重新解析"]}


# ---------------------------------------------------------------- 出场统计（#/arena/stats）

def _arena_dict_record(dictionary, race_id):
    """图鉴记录：键可能是字符串也可能是整数，两种都试。"""
    table = dictionary or {}
    record = table.get(str(race_id))
    if record is None:
        record = table.get(race_id)
    return record if isinstance(record, dict) else None


def _arena_name_of(dictionary, race_id):
    """图鉴 `orgName`（本体名/皮肤名）；查不到返回 None（调用方退回记录里的名字）。"""
    record = _arena_dict_record(dictionary, race_id)
    name = record.get("orgName") if record else None
    return name if isinstance(name, str) and name else None


def _memo(func):
    """单参数函数加结果缓存（一次请求内使用）。"""
    cache = {}

    def wrapper(key):
        if key not in cache:
            cache[key] = func(key)
        return cache[key]
    return wrapper


def _arena_stats(sim, task, group, file=None):
    """GET /api/arena/stats：守阵精灵出场次数与出场率（按本体或按记录 raceId）。

    `group=base` 需要官方资源；资源不可用时退回 `race` 并在 `notes` 里写明原因。
    """
    if not task or task == "all":
        task_key = None
    elif task in arena_mod.TASK_BY_KEY:
        task_key = task
    else:
        raise WebDataError("未知任务：%s（可用：all 或 %s）" % (task, "、".join(arena_mod.TASK_KEYS)))
    if not group:
        group = "base"
    if group not in ("base", "race"):
        raise WebDataError("统计口径（group）只能是 base（按本体）或 race（按记录 raceId）：%s" % group)
    data = _arena_data(sim, file)
    notes = []
    base_of = names = None
    if group == "base":
        try:
            src = sim.src()
        except Exception as exc:                        # noqa: BLE001 - 任何加载异常都退回 race
            notes.append("官方资源不可用，按记录 raceId 统计（皮肤未归并）：%s" % exc)
            group = "race"
        else:
            dictionary = (src or {}).get("dictionary") or {}
            # 按 raceId 缓存：base_race 每次都会把整本图鉴重建索引，上千只精灵逐只调用要几十秒
            base_of = _memo(functools.partial(arena_config.base_race, dictionary))
            names = _memo(functools.partial(_arena_name_of, dictionary))
    stats = arena_mod.appearance_stats(data, task_key, base_of=base_of, names=names)
    view = {"task": task_key or "all",
            "task_name": "全部任务" if task_key is None else arena_mod.task_spec(task_key)["name"],
            "group": group, "notes": notes}
    view.update(stats)
    return view


def _arena_opponent(sim, ref):
    """right.pvp.arena → opponents.py 同构的对手消息。"""
    if not isinstance(ref, dict):
        raise WebDataError("right.pvp.arena 应为对象")
    task = ref.get("task")
    if not isinstance(task, str) or task not in arena_mod.TASK_BY_KEY:
        raise WebDataError("右阵排行榜守阵的 task 应为 7 个任务之一：%s"
                           % "、".join(arena_mod.TASK_KEYS))
    file = ref.get("file")
    if file is not None and not isinstance(file, str):
        raise WebDataError("right.pvp.arena.file 应为字符串")
    uid = _arena_uid(ref.get("uid"), "right.pvp.arena.uid")
    player_name = ref.get("name") if isinstance(ref.get("name"), str) and ref.get("name") else None
    if uid is None and player_name is None:
        raise WebDataError("right.pvp.arena 需要 uid 或玩家名 name")
    data = _arena_data(sim, file)
    item = arena_mod.defend(data, task, uid=uid, name=player_name)
    if item is None:
        summary = arena_mod.task_summary(data, task)
        raise NotFound("排行榜守阵里没有该玩家的守阵（%s）；%s"
                       % (player_name or uid, arena_mod.missing_ranks_text(summary["coverage"])))
    return arena_mod.opponent_of(item)


def _resolve_opponent(sim, pvp):
    """right.pvp → 对手消息：排行榜守阵（arena）优先于抓包（pcap），再次是实时对手消息。"""
    if not isinstance(pvp, dict):
        pvp = {}
    arena_ref = pvp.get("arena")
    if arena_ref is not None:
        if not isinstance(arena_ref, dict):
            raise WebDataError("right.pvp.arena 应为对象")
        return _arena_opponent(sim, arena_ref)
    pcap = pvp.get("pcap")
    if isinstance(pcap, str) and pcap:
        uid = pvp.get("uid")
        if isinstance(uid, bool) or not isinstance(uid, int):
            raise WebDataError("PVP 敌方需要对手 UID right.pvp.uid")
        found = _opponent_messages(sim, pcap, pvp.get("port"))
        opponent = found.get(uid)
        if opponent is None:
            raise NotFound("抓包中没有该对手：%s" % uid)
        return opponent
    message = pvp.get("message")
    if message is not None:
        # 实时对手（#/live）的 `message`：{uid, name, cf, cl}，前端「载入试用模拟器敌方」直接塞进来
        from .opponents import opponent_from_message

        try:
            return opponent_from_message(message)
        except ValueError as exc:
            raise WebDataError(str(exc))
    raise WebDataError("PVP 敌方需要抓包、排行榜守阵或实时对手消息来源"
                       "（right.pvp.pcap / right.pvp.arena / right.pvp.message）")


def _formation_names(src, formation):
    """阵容里各 raceId 的图鉴名称（对手常用皮肤记录，前端的灵初图鉴里查不到）。"""
    dictionary = src.get("dictionary") or {}
    names = {}
    for entry in (formation or {}).get("ps") or []:
        for race in (entry.get("r"), (entry.get("a") or {}).get("r")):
            pet = dictionary.get(str(race)) if race is not None else None
            if pet and pet.get("orgName"):
                names[str(race)] = pet["orgName"]
    return names


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write_json(path, data):
    """先写临时文件再替换，避免中断时留下半个文件。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, default=str)
    os.replace(tmp, path)


def _run_dir(root, name):
    """运行目录：sim/web/runs/<名>，同名已存在时加 -2、-3…（必须落在 root 内）。"""
    rel = "sim/web/runs/%s" % name
    path = webdata.resolve(root, rel)
    counter = 2
    while os.path.exists(path):
        rel = "sim/web/runs/%s-%d" % (name, counter)
        path = webdata.resolve(root, rel)
        counter += 1
    return rel, path


def _battle_row(result, seed):
    """一场的运行结果 → 落盘的 battle-<i>.json。"""
    if result is None:
        return None
    return {"seed": seed, "winner": result.get("winner"), "reason": result.get("reason"),
            "rounds": result.get("rounds"), "log": result.get("log") or [],
            "unsupported": result.get("unsupported") or [], "final": result.get("final") or {}}


def _simulate(sim, root, body):
    """POST /api/simulate：构建输入、批量运行、逐场与汇总落盘，返回规格第三节的结果结构。"""
    from .batch import run_batch
    from .lineup import trial_input
    n = body.get("n", 10)
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 200:
        raise WebDataError("n 应为 1–200 的整数")
    seed = body.get("seed")
    if seed is None:
        seed = int(time.time())
    elif isinstance(seed, bool) or not isinstance(seed, int):
        raise WebDataError("seed 应为整数或 null")
    scene_name = body.get("scene")
    if not isinstance(scene_name, str) or not scene_name:
        raise WebDataError("缺少场景 scene")
    plugins = sim.plugins()
    enemy_formation = None
    if scene_name == TRIAL_SCENE:
        left, right = body.get("left"), body.get("right")
        if not isinstance(left, dict) or not isinstance(right, dict):
            raise WebDataError("精灵试用需要 left 与 right 两方阵容")
        left = _checked_side(left, 0)               # 新增字段（extras/阵型加成/场景插件）先做结构与范围校验
        right = _checked_side(right, 1)
        pairs = sim.summon_pairs()
        inp, warnings = trial_input(sim.src(), left, right, scene_name, sim.presets(), plugins,
                                    sim.handler_races(), pairs)
        if sim.summon_warning and sim.summon_warning not in warnings:
            warnings.append(sim.summon_warning)     # 召唤表不可用时契约合法性检查被跳过
    else:
        inp, warnings, enemy_formation = _pvp_simulate(sim, body, scene_name, plugins)
    rel, run_dir = _run_dir(root, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(run_dir, exist_ok=True)
    _write_json(os.path.join(run_dir, "input.json"), inp)

    def on_battle(i, result, error):
        row = _battle_row(result, seed + i)
        _write_json(os.path.join(run_dir, "battle-%d.json" % i),
                    row if row is not None else {"error": error, "seed": seed + i})

    out = run_batch(inp, plugins, n, seed, on_battle=on_battle)
    data = {"run": rel, "scene": scene_name, "n": n, "seed": seed,
            "summary": out["summary"], "units": out["units"], "battles": out["battles"],
            "warnings": warnings}
    if enemy_formation is not None:
        data["enemy_formation"] = enemy_formation
    _write_json(os.path.join(run_dir, "summary.json"), data)
    return data


def _pvp_simulate(sim, body, scene_name, plugins):
    """PVP：left.pvp = {code, instance_choice?}、right.pvp = {arena:{...}} 或 {pcap, uid, port?}。

    P01：左阵的阵型加成、场景插件增删与单位 extras 一并传进 `pvp_input`（不传时行为与以前一致）；
    右阵仍沿用抓包/排行榜守阵导入的加成，我方修改不影响敌方。校验在调用前完成，非法请求不会建运行目录。
    """
    from .lineup import pvp_input
    left, right = body.get("left"), body.get("right")
    if not isinstance(left, dict) or not isinstance(right, dict):
        raise WebDataError("PVP 需要 left 与 right 两方阵容")
    left = _checked_side(left, 0)
    left_pvp = left.get("pvp") if isinstance(left.get("pvp"), dict) else {}
    right_pvp = right.get("pvp") if isinstance(right.get("pvp"), dict) else {}
    code = left_pvp.get("code")
    if not isinstance(code, str) or not code.strip():
        raise WebDataError("PVP 我方需要阵型代码 left.pvp.code")
    opponent = _resolve_opponent(sim, right_pvp)      # arena 优先，其次 pcap；都没有时中文 400
    roster = _roster_file(sim)
    wanted = {"left_spec": left}
    kwargs = _supported_kwargs(pvp_input, wanted)
    if "left_spec" not in kwargs:
        # 旧形态：按 left_extras + 三个兼容参数传；签名里没有的项会被丢掉并记警告
        kwargs.update(_supported_kwargs(pvp_input, {
            "left_extras": left.get("extras") or {}, "left_affix": left.get("affix", 0),
            "left_scene_off": left.get("scene_plugins_off") or [],
            "left_scene_add": left.get("scene_plugins_add") or []}))
    inp, warnings, formation = pvp_input(sim.src(), code, roster, opponent, scene_name, sim.presets(),
                                         plugins, left_pvp.get("instance_choice"), sim.handler_races(),
                                         **kwargs)
    missing = [name for name in ("left_affix", "left_scene_off", "left_scene_add")
               if name not in kwargs and "left_spec" not in kwargs]
    if missing and (left.get("affix", 0) or left.get("scene_plugins_off") or left.get("scene_plugins_add")):
        warnings.append("lineup.pvp_input 尚未支持 %s，本次左阵该项已忽略（接线中）" % "、".join(missing))
    return inp, warnings, formation


def _sim_battle(sim, root, run, index):
    """GET /api/sim-battle：读某场运行的回放数据（units 字段同查看器 /api/replay）。"""
    if sim is None:
        raise SimUnavailable("服务未启用模拟功能")
    if not isinstance(run, str) or not run.startswith("sim/web/runs/"):
        raise WebDataError("run 必须是 sim/web/runs/ 下的相对路径：%s" % run)
    try:
        number = int(index)
    except (TypeError, ValueError):
        raise WebDataError("i 应为场次序号整数：%s" % index)
    run_dir = webdata.resolve(root, run)
    path = os.path.join(run_dir, "battle-%d.json" % number)
    if not os.path.isfile(path):
        raise NotFound("找不到运行场次：%s/%d" % (run, number))
    try:
        data = _read_json(path)
    except (OSError, ValueError) as e:
        raise WebDataError("场次文件读取失败：%s" % e)
    if data.get("error") is not None:
        raise NotFound("该场运行失败：%s" % data["error"])
    units = []
    raw = []
    inp = None                                          # 整个 input.json 对象：整理战斗记录要读它（units 之外还有 scene/version）
    input_path = os.path.join(run_dir, "input.json")
    if os.path.isfile(input_path):
        try:
            inp = _read_json(input_path)
            raw = inp.get("units") or []
        except (OSError, ValueError, AttributeError):
            inp = None
            raw = []
        for unit in raw:
            item = {key: unit.get(key) for key in webdata.UNIT_FIELDS}
            item["max_hp"] = _unit_max_hp(unit)
            units.append(item)
    # 伴生单位（异灵、克隆体）运行中才生成，不在输入里：按「伴生」事件补上格子与名称，九宫格才能放到对应格
    known = {u["uid"]: u for u in units}
    for e in data.get("log") or []:
        uid = e.get("unit")
        if e.get("type") != "伴生" or not uid or uid in known:
            continue
        owner = known.get(e.get("owner")) or {}
        item = {key: None for key in webdata.UNIT_FIELDS}
        item.update({"uid": uid, "team": int(str(uid).split(":")[0]), "race_id": e.get("race_id"),
                     "slot": e.get("slot"), "tags": ["伴生"],
                     "name": "%s（%s）" % (owner.get("name") or e.get("owner"), e.get("kind") or "伴生"),
                     "relation": {"kind": e.get("kind"), "owner": e.get("owner")},
                     "max_hp": owner.get("max_hp")})
        if e.get("kind") == "天觉契约":
            source_owner = next((u for u in raw if u.get("uid") == e.get("owner")), {})
            summon = source_owner.get("summon")
            if isinstance(summon, dict):
                item = {key: copy.deepcopy(summon.get(key)) for key in webdata.UNIT_FIELDS}
                item.update({"uid": uid, "team": int(str(uid).split(":")[0]), "slot": e.get("slot"),
                             "relation": {"kind": "天觉契约", "owner": e.get("owner")},
                             "max_hp": (summon.get("initial") or {}).get("max_hp") or _unit_max_hp(summon)})
        units.append(item)
        known[uid] = item
    out = {"units": units, "log": data.get("log") or [], "winner": data.get("winner"),
           "reason": data.get("reason"), "unsupported": data.get("unsupported") or []}
    _attach_sim_records(sim, inp, data, out)
    return out


def _replay_sim_records(sim, root, replay_dir, program_dir, data):
    """重放（含试用回放单场）也注入战斗记录：输入文件按 load_replay 的同一套规则找。"""
    if not data.get("log"):
        return
    inp = None
    try:
        path, _error = webdata._find_input(root, replay_dir, program_dir, data.get("input"))
        if path is not None:
            inp = _read_json(path)
    except (OSError, ValueError, AttributeError):
        inp = None
    _attach_sim_records(sim, inp, data, data)


def _attach_sim_records(sim, inp, data, out):
    """战斗记录：现场用输入 + 本场日志整理，写进 out 的 sim_records/sim_records_note/sim_records_skill_names。

    试用模拟单场与重放（/api/replay）共用；不写回文件，整理失败只写说明，不挡住回放。
    """
    sim_records = None
    sim_records_note = None
    if inp is not None:
        try:
            from .sim_records import build_records
            sim_records = build_records(inp, data)
        except Exception as e:                          # 整理失败不能挡住回放：旧运行缺字段也要能看
            sim_records_note = "战斗记录生成失败：%s" % e
    else:
        sim_records_note = "缺少 input.json，无法生成战斗记录"
    # 战斗记录里用到的技能名（形状同 /api/replay 注入的 skill_names；资源的表可能是字符串键或整数键）
    sim_records_skill_names = {}
    if sim_records:
        try:
            skill_ids = set()
            for rec in sim_records.get("records") or []:
                for step in rec.get("steps") or []:
                    if step.get("skill_id") is not None:
                        skill_ids.add(step["skill_id"])
            skills = (sim.src().get("skills") or {}) if sim is not None else {}
            for sid in skill_ids:
                key = str(sid)
                # 资源的技能表键可能是字符串或整数（见 /api/skill-names 的同款降级）
                item = skills.get(sid) or skills.get(key) or (skills.get(int(key)) if key.isdigit() else None)
                if item and item.get("name"):
                    sim_records_skill_names[key] = item["name"]
        except Exception:                               # 资源不可用等：技能名缺失不影响记录显示
            sim_records_skill_names = {}
    out["sim_records"] = sim_records
    out["sim_records_note"] = sim_records_note
    out["sim_records_skill_names"] = sim_records_skill_names


def _unit_max_hp(unit):
    """回放九宫格用的生命上限：面板生命优先，白板等面板记 0 时退回开战生命上限。"""
    panel = unit.get("panel") or {}
    hp = panel.get("生命")
    if not hp:
        hp = (unit.get("initial") or {}).get("max_hp")
    return hp


def _sim_summary(root, run):
    """GET /api/sim-summary：读某次运行的 summary.json（即 /api/simulate 的返回体）。"""
    if not isinstance(run, str) or not run.startswith("sim/web/runs/"):
        raise WebDataError("run 必须是 sim/web/runs/ 下的相对路径：%s" % run)
    path = os.path.join(webdata.resolve(root, run), "summary.json")
    if not os.path.isfile(path):
        raise NotFound("找不到运行结果：%s" % run)
    try:
        return _read_json(path)
    except (OSError, ValueError) as e:
        raise WebDataError("运行结果读取失败：%s" % e)


def _sim_runs(root):
    """历次模拟运行（读各运行的 summary.json），按修改时间倒序。"""
    base = webdata.resolve(root, "sim/web/runs")
    runs = []
    if os.path.isdir(base):
        for name in sorted(os.listdir(base)):
            path = os.path.join(base, name, "summary.json")
            if not os.path.isfile(path):
                continue
            try:
                data = _read_json(path)
            except (OSError, ValueError):
                continue
            runs.append({"run": "sim/web/runs/%s" % name, "mtime": int(os.stat(path).st_mtime),
                         "scene": data.get("scene"), "n": data.get("n"),
                         "wins": (data.get("summary") or {}).get("wins")})
    runs.sort(key=lambda item: (-item["mtime"], item["run"]))
    return {"runs": runs}


LINEUP_SLOTS = 5


def _lineup_path(root):
    return webdata.resolve(root, "sim/web/lineups.json")


def _lineups_get(root):
    """读取已保存阵容；没有文件时返回 5 个空槽。"""
    path = _lineup_path(root)
    empty = {"left": [None] * LINEUP_SLOTS, "right": [None] * LINEUP_SLOTS}
    if not os.path.isfile(path):
        return empty
    try:
        data = _read_json(path)
    except (OSError, ValueError) as e:
        raise WebDataError("阵容文件读取失败：%s" % e)
    out = {}
    for key in ("left", "right"):
        value = data.get(key)
        out[key] = list(value) if isinstance(value, list) else list(empty[key])
    return out


def _lineups_post(root, body):
    """保存阵容：左右各 5 项，每项是阵容对象或 null。"""
    data = {}
    for key in ("left", "right"):
        value = body.get(key)
        if not isinstance(value, list) or len(value) != LINEUP_SLOTS:
            raise WebDataError("%s 应为 %d 项的列表（每项是阵容或 null）" % (key, LINEUP_SLOTS))
        data[key] = value
    _write_json(_lineup_path(root), data)
    return data


def _formation_decode(body):
    code = body.get("code")
    if not isinstance(code, str) or not code.strip():
        raise WebDataError("缺少阵型代码 code")
    return {"formation": decode(code)}


def _formation_encode(sim, body):
    """项目内部阵型 → 阵型代码。

    `code` 保持原来的内部宽松编码（PVP 镜像等逻辑依赖它）；`game_code` 是**游戏能导入**的
    官方算法版本（`to_game` + `game_encode`），只写精灵本体（`r` 换本体、不写 `f`），
    `game_warnings` 给出规范化与自检提示。官方资源不可用时按原编号写出并给一条提示。
    """
    from aoqi_client.formation_code import game_encode, game_parse, to_game

    formation = body.get("formation")
    if not isinstance(formation, dict):
        raise WebDataError("缺少阵容 formation")
    affix = body.get("affix")
    warnings = []
    base_of = None
    if sim is not None:
        try:                                                  # 资源加载失败不该让「导出代码」失败
            dictionary = sim.src().get("dictionary") or {}
        except Exception:                                     # noqa: BLE001 - 含 SimUnavailable
            dictionary = {}
        if dictionary:
            base_of = _memo(functools.partial(arena_config.base_race, dictionary))
    if base_of is None:
        warnings.append("官方资源不可用，代码里的精灵按原编号写出（可能是皮肤）")
    obj, game_warnings = to_game(formation, affix=affix, base_of=base_of)
    game_code = game_encode(obj)
    check = game_parse(game_code)
    warnings = warnings + list(game_warnings) + list(check["errors"])
    return {"code": encode(formation), "game_code": game_code, "game_warnings": warnings,
            "note": ENCODED_NOTE}


def _replays_dir(root):
    path = webdata.resolve(root, "sim/web/trial-replays")
    os.makedirs(path, exist_ok=True)
    return path


def _staging_dir(root):
    path = os.path.join(_replays_dir(root), "_staging")
    os.makedirs(path, exist_ok=True)
    return path


def _get_staging(root, token):
    if not isinstance(token, str) or not STAGING_TOKEN_RE.fullmatch(token):
        raise WebDataError("暂存令牌无效")
    s_dir = os.path.join(_staging_dir(root), token)
    if not os.path.isdir(s_dir):
        raise NotFound("暂存已过期，请重新导入")
    return s_dir


def _trial_replay_inspect(sim, root, body):
    files = body.get("files") or []
    captures = body.get("captures") or []
    if not files and not captures:
        raise WebDataError("files 与 captures 至少提供一个")
    if not isinstance(files, list) or not isinstance(captures, list):
        raise WebDataError("files 和 captures 应为列表")
    if len(files) + len(captures) > UPLOAD_FILES:
        raise WebDataError("上传文件总数不能超过 %d 个" % UPLOAD_FILES)

    token = secrets.token_hex(16)
    st_dir = os.path.join(_staging_dir(root), token)
    os.makedirs(st_dir, exist_ok=True)

    meta_files = []
    files_out = []
    file_idx = 0

    skill_execute = None
    if sim is not None:
        try:
            skill_execute = sim.src().get("skill_execute")
        except Exception:
            pass

    for item in files:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or ("file_%d" % file_idx)
        b64_data = item.get("data")
        raw_bytes = None
        if b64_data is not None:
            try:
                raw_bytes = base64.b64decode(b64_data)
            except Exception:
                files_out.append({
                    "name": name,
                    "error": "文件内容不是合法的 base64",
                    "battles": [],
                })
                file_idx += 1
                continue
        else:
            files_out.append({
                "name": name,
                "error": "缺少文件数据",
                "battles": [],
            })
            file_idx += 1
            continue

        bin_name = "f%d.bin" % file_idx
        with open(os.path.join(st_dir, bin_name), "wb") as f:
            f.write(raw_bytes)

        report_res = trial_replay.read_report(name, raw_bytes, ports=(8000, 8001), skill_execute=skill_execute)
        insp = report_res.get("inspection")
        if insp:
            insp_name = "i%d.json" % file_idx
            with open(os.path.join(st_dir, insp_name), "w", encoding="utf-8") as f:
                json.dump(insp, f, ensure_ascii=False)

        b_list = []
        for b in report_res.get("battles") or []:
            b_item = dict(b)
            b_item["key"] = "%d:%d" % (file_idx, b["index"])
            b_list.append(b_item)

        meta_files.append({
            "file_idx": file_idx,
            "name": name,
            "bin": bin_name,
            "insp": "i%d.json" % file_idx if insp else None,
        })

        files_out.append({
            "name": name,
            "error": report_res.get("error"),
            "battles": b_list,
        })
        file_idx += 1

    for name in captures:
        if not isinstance(name, str):
            continue
        if not name or "/" in name or "\\" in name or not name.endswith(".pcapng"):
            raise WebDataError("抓包文件名不合法：%s" % name)
        if sim is None:
            raise SimUnavailable("服务未启用模拟功能")
        pcap_path = os.path.join(sim.capture_dir, "capture", name)
        if not os.path.isfile(pcap_path):
            raise NotFound("找不到抓包：%s" % name)

        with open(pcap_path, "rb") as f:
            raw_bytes = f.read()

        bin_name = "f%d.bin" % file_idx
        with open(os.path.join(st_dir, bin_name), "wb") as f:
            f.write(raw_bytes)

        report_res = trial_replay.read_report(name, raw_bytes, ports=(8000, 8001), skill_execute=skill_execute)
        insp = report_res.get("inspection")
        if insp:
            insp_name = "i%d.json" % file_idx
            with open(os.path.join(st_dir, insp_name), "w", encoding="utf-8") as f:
                json.dump(insp, f, ensure_ascii=False)

        b_list = []
        for b in report_res.get("battles") or []:
            b_item = dict(b)
            b_item["key"] = "%d:%d" % (file_idx, b["index"])
            b_list.append(b_item)

        meta_files.append({
            "file_idx": file_idx,
            "name": name,
            "bin": bin_name,
            "insp": "i%d.json" % file_idx if insp else None,
        })

        files_out.append({
            "name": name,
            "error": report_res.get("error"),
            "battles": b_list,
        })
        file_idx += 1

    with open(os.path.join(st_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump({"files": meta_files}, f, ensure_ascii=False)

    return {"token": token, "files": files_out}


def _trial_replay_match(sim, root, body):
    token = body.get("token")
    st_dir = _get_staging(root, token)
    keys = body.get("keys")
    if not isinstance(keys, list) or not keys:
        raise WebDataError("缺少待检查场次 keys")
    left = body.get("left")
    right = body.get("right")
    swap = bool(body.get("swap", False))

    if sim is None:
        raise SimUnavailable("服务未启用模拟功能")

    inp_lineup = None
    lineup_exc = None
    try:
        l_side, r_side = (right, left) if swap else (left, right)
        inp_lineup, _ = trial_input(sim.src(), l_side, r_side, "精灵试用", sim.presets(), sim.plugins(),
                                    handler_races=sim.handler_races(), summon_pairs=sim.summon_pairs())
    except LineupError as e:
        lineup_exc = e

    battles_out = []
    for key in keys:
        if not isinstance(key, str) or ":" not in key:
            raise WebDataError("场次 key 不合法：%s" % key)
        parts = key.split(":", 1)
        try:
            f_idx = int(parts[0])
            b_idx = int(parts[1])
        except ValueError:
            raise WebDataError("场次 key 不合法：%s" % key)

        insp_file = os.path.join(st_dir, "i%d.json" % f_idx)
        if not os.path.isfile(insp_file):
            raise NotFound("找不到该场战报：%s" % key)
        with open(insp_file, encoding="utf-8") as f:
            insp = json.load(f)

        battles = insp.get("battles") or []
        if b_idx < 1 or b_idx > len(battles):
            raise NotFound("战报场次超出范围：%s" % key)
        b = battles[b_idx - 1]

        fighters = b.get("fighters") or []
        actions = b.get("actions") or []
        if insp.get("capture_complete") is False:
            raise WebDataError("第 %s 场不可用：抓包不完整" % key)
        if not fighters or not actions:
            raise WebDataError("第 %s 场不可用：战报缺少初始单位或行动记录" % key)

        if lineup_exc is not None:
            battles_out.append({
                "key": key,
                "battle_id": b.get("battle_id"),
                "rows": [],
                "problems": list(lineup_exc.details),
                "error": str(lineup_exc),
            })
        else:
            try:
                m = trial_replay.match_units(sim.src(), inp_lineup["units"], b)
                battles_out.append({
                    "key": key,
                    "battle_id": b.get("battle_id"),
                    "rows": m["rows"],
                    "problems": m["problems"],
                    "error": None,
                })
            except Exception as e:
                battles_out.append({
                    "key": key,
                    "battle_id": b.get("battle_id"),
                    "rows": [],
                    "problems": [str(e)],
                    "error": str(e),
                })

    return {"battles": battles_out}


def _trial_replay_run(sim, root, program_dir, body):
    token = body.get("token")
    st_dir = _get_staging(root, token)
    name = body.get("name")
    if not isinstance(name, str) or not trial_replay.NAME_RE.fullmatch(name):
        raise WebDataError("研究名只允许中文、字母、数字、-、_（1–60 个字符，不能以 _ 开头）")
    keys = body.get("keys")
    if not isinstance(keys, list) or not keys:
        raise WebDataError("缺少待运行场次 keys")
    left = body.get("left")
    right = body.get("right")
    swap = bool(body.get("swap", False))

    if sim is None:
        raise SimUnavailable("服务未启用模拟功能")

    meta_file = os.path.join(st_dir, "meta.json")
    meta_map = {}
    if os.path.isfile(meta_file):
        try:
            with open(meta_file, encoding="utf-8") as f:
                for item in json.load(f).get("files") or []:
                    meta_map[item.get("file_idx")] = item.get("name")
        except Exception:
            pass

    sources = []
    for key in keys:
        if not isinstance(key, str) or ":" not in key:
            raise WebDataError("场次 key 不合法：%s" % key)
        parts = key.split(":", 1)
        try:
            f_idx = int(parts[0])
            b_idx = int(parts[1])
        except ValueError:
            raise WebDataError("场次 key 不合法：%s" % key)

        insp_file = os.path.join(st_dir, "i%d.json" % f_idx)
        if not os.path.isfile(insp_file):
            raise NotFound("找不到该场战报：%s" % key)
        with open(insp_file, encoding="utf-8") as f:
            insp = json.load(f)

        battles = insp.get("battles") or []
        if b_idx < 1 or b_idx > len(battles):
            raise NotFound("战报场次超出范围：%s" % key)
        b = battles[b_idx - 1]

        fighters = b.get("fighters") or []
        actions = b.get("actions") or []
        if insp.get("capture_complete") is False:
            raise WebDataError("第 %s 场不可用：抓包不完整" % key)
        if not fighters or not actions:
            raise WebDataError("第 %s 场不可用：战报缺少初始单位或行动记录" % key)

        file_name = meta_map.get(f_idx) or ("f%d.bin" % f_idx)
        sources.append({"file": file_name, "battle": b})

    ctx = trial_replay.Context()
    ctx.src = sim.src()
    ctx.plugins = sim.plugins()
    ctx.presets = sim.presets()
    ctx.handler_races = sim.handler_races()
    ctx.summon_pairs = sim.summon_pairs()
    ctx.code_version = lambda: trial_replay.git_version(program_dir)

    replays_root = _replays_dir(root)
    study_data = trial_replay.run_study(replays_root, name, sources, left, right, swap, ctx)
    shutil.rmtree(st_dir, ignore_errors=True)
    return {"study": study_data, "path": "sim/web/trial-replays/%s" % study_data["name"]}


def _trial_replay_rerun(sim, root, program_dir, body):
    study_name = body.get("study")
    replays_root = _replays_dir(root)
    existing = [s["name"] for s in trial_replay.list_studies(replays_root)]
    if not study_name or study_name not in existing:
        raise NotFound("找不到研究：%s" % study_name)

    mode = body.get("mode")
    name = body.get("name")
    left = body.get("left")
    right = body.get("right")
    swap = body.get("swap")

    if sim is None:
        raise SimUnavailable("服务未启用模拟功能")

    ctx = trial_replay.Context()
    ctx.src = sim.src()
    ctx.plugins = sim.plugins()
    ctx.presets = sim.presets()
    ctx.handler_races = sim.handler_races()
    ctx.summon_pairs = sim.summon_pairs()
    ctx.code_version = lambda: trial_replay.git_version(program_dir)

    study_data = trial_replay.rerun_study(replays_root, study_name, mode, ctx, name,
                                          left=left, right=right, swap=swap)
    return {"study": study_data, "path": "sim/web/trial-replays/%s" % study_data["name"]}


def _trial_replays_list(root):
    replays_root = _replays_dir(root)
    return {"studies": trial_replay.list_studies(replays_root)}


def _trial_replay_samples(root, flat):
    study_name = flat.get("study")
    if not study_name:
        raise WebDataError("缺少参数 study")
    replays_root = _replays_dir(root)
    existing = [s["name"] for s in trial_replay.list_studies(replays_root)]
    if study_name not in existing:
        raise NotFound("找不到研究：%s" % study_name)

    study_dir = os.path.join(replays_root, study_name)
    samples = trial_replay.load_samples(study_dir)
    samples = trial_replay.filter_samples(
        samples,
        actor=flat.get("actor"),
        target=flat.get("target"),
        skill=flat.get("skill"),
        result=flat.get("result"),
        crit=flat.get("crit"),
        block=flat.get("block"),
    )

    fmt = flat.get("format") or "json"
    if fmt == "json":
        return {"samples": samples}
    elif fmt == "csv":
        csv_text = trial_replay.samples_csv(samples)
        encoded_fn = urllib.parse.quote(study_name)
        headers = {
            "Content-Disposition": "attachment; filename*=UTF-8''%s-samples.csv" % encoded_fn
        }
        return RawResponse(csv_text, "text/csv; charset=utf-8", headers)
    elif fmt == "jsonl":
        jsonl_text = trial_replay.samples_jsonl(samples)
        encoded_fn = urllib.parse.quote(study_name)
        headers = {
            "Content-Disposition": "attachment; filename*=UTF-8''%s-samples.jsonl" % encoded_fn
        }
        return RawResponse(jsonl_text, "application/x-ndjson; charset=utf-8", headers)
    else:
        raise WebDataError("不支持的格式：%s" % fmt)


def _inject_replay_names(sim, data):
    """从诊断和行动中提取 buffId、raceId、skillId，从 SimContext.src 查询名称并注入。"""
    if not isinstance(data, dict):
        return data
    if sim is None:
        data["names_note"] = "服务未启用模拟功能，未注入名称"
        return data

    try:
        src = sim.src()
    except Exception as e:
        data["names_note"] = "模拟资源不可用，未注入名称：%s" % e
        return data

    def _safe_int(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    try:
        buff_ids = set()
        race_ids = set()
        skill_ids = set()

        # 从行动与诊断收集 ID
        for a in data.get("actions") or []:
            if isinstance(a, dict):
                if a.get("skill_id") is not None:
                    skill_ids.add(str(a["skill_id"]))
                if a.get("execute_buffer_id") is not None:
                    bid = _safe_int(a["execute_buffer_id"])
                    if bid is not None and bid > 0:
                        buff_ids.add(bid)

        diag = data.get("protocol_diagnostics") or {}
        for r in diag.get("records") or []:
            if not isinstance(r, dict):
                continue
            if r.get("skill_id") is not None:
                skill_ids.add(str(r["skill_id"]))
            if r.get("execute_buffer_id") is not None:
                bid = _safe_int(r["execute_buffer_id"])
                if bid is not None and bid > 0:
                    buff_ids.add(bid)
            for cs in r.get("changesets") or []:
                for ev in cs.get("events") or []:
                    if ev.get("buff_id") is not None:
                        bid = _safe_int(ev["buff_id"])
                        if bid is not None and bid > 0:
                            buff_ids.add(bid)
                    raw_ev = ev.get("raw") if isinstance(ev.get("raw"), dict) else {}
                    if raw_ev.get("pbid") is not None:
                        bid = _safe_int(raw_ev["pbid"])
                        if bid is not None and bid > 0:
                            buff_ids.add(bid)
            for ub in r.get("unbatched") or []:
                if ub.get("buff_id") is not None:
                    bid = _safe_int(ub["buff_id"])
                    if bid is not None and bid > 0:
                        buff_ids.add(bid)
                raw_ub = ub.get("raw") if isinstance(ub.get("raw"), dict) else {}
                if raw_ub.get("pbid") is not None:
                    bid = _safe_int(raw_ub["pbid"])
                    if bid is not None and bid > 0:
                        buff_ids.add(bid)
            for g in r.get("display_buffs") or []:
                for it in g.get("items") or []:
                    if it.get("buff_id") is not None:
                        bid = _safe_int(it["buff_id"])
                        if bid is not None and bid > 0:
                            buff_ids.add(bid)
            for ic in r.get("identity_changes") or []:
                for block in (ic.get("before"), ic.get("after")):
                    if isinstance(block, dict):
                        if block.get("race_id") is not None:
                            race_ids.add(str(block["race_id"]))
                        if block.get("normal_skill_id") is not None:
                            skill_ids.add(str(block["normal_skill_id"]))
                        if block.get("effective_super_skill_id") is not None:
                            skill_ids.add(str(block["effective_super_skill_id"]))

        # 1. 注入状态名称
        catalog = src.get("buffer_catalog")
        if isinstance(catalog, dict):
            buffer_names = {}
            for bid in buff_ids:
                row = catalog.get(bid) or catalog.get(str(bid))
                if row:
                    buffer_names[str(bid)] = {
                        "name": row.get("name"),
                        "name_source": row.get("name_source"),
                        "effect": row.get("effect"),
                        "desc": row.get("desc"),
                        "layer": row.get("layer"),
                        "hidden": row.get("hidden"),
                    }
            data["buffer_names"] = buffer_names
        else:
            data["names_note"] = "状态表不可用，未注入状态名称"

        # 2. 注入种族名称（按规格优先取图鉴 orgName，没有再用 name）
        dictionary = src.get("dictionary") or {}
        race_names = {}
        for rid in race_ids:
            p = dictionary.get(rid) or (dictionary.get(int(rid)) if rid.isdigit() else None)
            if p:
                rname = p.get("orgName") or p.get("name")
                if rname:
                    race_names[rid] = rname
        data["race_names"] = race_names

        # 3. 注入技能名称
        skills = src.get("skills") or {}
        skill_names = {}
        for sid in skill_ids:
            s = skills.get(sid) or (skills.get(int(sid)) if sid.isdigit() else None)
            if s and s.get("name"):
                skill_names[sid] = s["name"]
        data["skill_names"] = skill_names
    except Exception as e:
        data["names_note"] = "名称注入失败：%s" % e

    return data


def _trial_replay_lineup(root, flat):
    study_name = flat.get("study")
    if not study_name or not isinstance(study_name, str):
        raise WebDataError("缺少参数 study")
    if not trial_replay.NAME_RE.fullmatch(study_name):
        raise WebDataError("研究名不合法：%s" % study_name)
    replays_root = _replays_dir(root)
    study_file = os.path.join(replays_root, study_name, "study.json")
    if not os.path.isfile(study_file):
        raise NotFound("找不到研究：%s" % study_name)
    try:
        data = _read_json(study_file)
    except Exception as e:
        raise WebDataError("读取 study.json 失败：%s" % e)
    if not isinstance(data, dict) or "left" not in data or "right" not in data:
        raise WebDataError("study.json 缺少阵容字段（left/right）")
    return {"left": data["left"], "right": data["right"], "swap": data.get("swap", False)}


def make_handler(root, web_dir, program_dir, sim=None, avatar_auto=False, model_scan_auto=False,
                 server_holder=None):
    def current_server():
        """当前服务实例（由 make_server 事后反填；直接调用 make_handler 时是 None）。"""
        return (server_holder or {}).get("server")

    def param(query, name):
        values = query.get(name)
        if not values or not values[0]:
            raise WebDataError("缺少参数 %s" % name)
        return values[0]

    def existing_dir(rel, need_replay):
        path = webdata.resolve(root, rel)
        marker = os.path.join(path, "replay.json") if need_replay else path
        if not (os.path.isdir(path) and os.path.exists(marker)):
            raise NotFound("找不到：%s" % rel)
        return path

    def need_sim():
        if sim is None:
            raise SimUnavailable("服务未启用模拟功能")
        return sim

    def api(path, query):
        flat = _flat_query(query)                    # 查询参数统一取第一个值，下游按字符串读
        if path == "/api/runs":
            return webdata.list_runs(root)
        if path == "/api/summary":
            rel = param(query, "run")
            result = webdata.summarize_run(existing_dir(rel, False))
            result["run"] = rel
            return result
        if path == "/api/compare":
            a, b = param(query, "a"), param(query, "b")
            result = webdata.compare_runs(existing_dir(a, False), existing_dir(b, False))
            result["a"]["path"], result["b"]["path"] = a, b
            return result
        if path == "/api/replay":
            rel = param(query, "path")
            replay_dir = existing_dir(rel, True)
            replay_res = webdata.load_replay(root, replay_dir, program_dir)
            _replay_sim_records(sim, root, replay_dir, program_dir, replay_res)
            return _inject_replay_names(sim, replay_res)
        if path == "/api/catalog":
            return _catalog(need_sim(), flat)
        if path == "/api/presets":
            return _scene_list(need_sim())
        if path == "/api/plugins":
            return _plugin_list(need_sim(), param(query, "kind"))
        if path == "/api/hero-skills":
            return _hero_skills(need_sim(), flat)
        if path == "/api/skill-names":
            return _skill_names(need_sim(), flat)
        if path == "/api/hero-candidates":
            return _hero_candidates_for(need_sim(), flat)
        if path == "/api/element-skills":
            return _element_skills(need_sim())
        if path == "/api/summon":
            return _summon(need_sim(), param(query, "owner"), flat)
        if path == "/api/carry":
            return _carry(need_sim(), param(query, "owner"))
        if path == "/api/progression":
            return _progression(need_sim(), param(query, "race_id"))
        if path == "/api/unit-preview":
            # GET 没有请求体：右阵的对手参数从查询串取（pcap/uid/port）
            return _unit_preview(need_sim(), flat, param(query, "race_id"), None)
        if path == "/api/roster":
            return _roster(need_sim())
        if path == "/api/captures":
            return _captures(need_sim())
        if path == "/api/opponents":
            port = query.get("port")
            return _opponents(need_sim(), param(query, "pcap"), port[0] if port else None)
        if path == "/api/arena/index":
            return _arena_index(need_sim())
        if path == "/api/arena/task":
            return _arena_task(need_sim(), _first(flat, "task"), _first(flat, "file"))
        if path == "/api/arena/defend":
            return _arena_defend(need_sim(), _first(flat, "task"), _first(flat, "uid"),
                                 _first(flat, "name"), _first(flat, "file"))
        if path == "/api/arena/defend-config":
            return _arena_defend_config(need_sim(), _first(flat, "task"), _first(flat, "uid"),
                                        _first(flat, "name"), _first(flat, "file"))
        if path == "/api/arena/qc-buffs":
            return _arena_qc_buffs(need_sim())
        if path == "/api/arena/jobs":
            return _arena_jobs_index(need_sim())
        if path == "/api/arena/jobs/log":
            return _arena_jobs_log(need_sim(), _first(flat, "id"), _first(flat, "lines"))
        if path == "/api/roster/live":
            return _roster_live_state(sim, program_dir)
        if path == "/api/roster/jobs":
            return _roster_jobs_index(need_sim())
        if path == "/api/roster/jobs/log":
            return _roster_jobs_log(need_sim(), _first(flat, "id"), _first(flat, "lines"))
        # 新精灵头像：status 只读文件（不加载官方资源、绝不触发同步）；sync 查运行状态；log 是日志尾部
        if path == "/api/avatar/status":
            return _avatar_status(sim, program_dir, avatar_auto)
        if path == "/api/avatar/sync/log":
            return _avatar_job_log(sim, program_dir, _first(flat, "id"), _first(flat, "lines"))
        if path == "/api/avatar/sync":
            return _avatar_job_status(sim, program_dir, _first(flat, "job"))
        # 新精灵自动建模（档位 A）：status 只读文件（不加载官方资源、绝不触发扫描）
        if path == "/api/model/status":
            return _model_status(sim, program_dir, model_scan_auto)
        if path == "/api/model/sync/log":
            return _model_job_log(sim, program_dir, _first(flat, "id"), _first(flat, "lines"))
        if path == "/api/model/sync":
            return _model_job_status(sim, program_dir, _first(flat, "job"))
        if path == "/api/arena/stats":
            return _arena_stats(need_sim(), _first(flat, "task"), _first(flat, "group"),
                                _first(flat, "file"))
        # 推荐攻阵（Phase 4）：规则/守阵库/实时守阵/异步任务/养成差异/阵型代码
        if path == "/api/recommend/rules":
            return _recommend_rules_get(program_dir)
        if path == "/api/recommend/opponents":
            return _recommend_opponents(sim, program_dir, flat)
        if path == "/api/recommend/live-opponent":
            return _recommend_live_opponent(sim)
        # M4：求解器能力列表。**必须排在 startswith("/api/recommend/jobs/") 之前**——
        # 那个前缀分支会把任何 "/api/recommend/jobs/..." 当成任务查询，一旦这里的顺序反了，
        # "/api/recommend/solvers" 就会被错判成「找不到推荐任务」的 404。
        if path == "/api/recommend/solvers":
            return _recommend_solvers()
        if path == "/api/recommend/jobs":
            return _recommend_jobs_list(sim, program_dir, flat, default_kind="recommend")
        if path.startswith("/api/recommend/jobs/"):
            return _recommend_job_get(sim, program_dir, path[len("/api/recommend/jobs/"):])
        if path == "/api/recommend/sweep/jobs":
            return _recommend_jobs_list(sim, program_dir, flat, default_kind="sweep")
        if path.startswith("/api/recommend/sweep/jobs/"):
            return _recommend_job_get(sim, program_dir,
                                      path[len("/api/recommend/sweep/jobs/"):])
        # 我方出战阵型码（推荐页静默上报 → live 采集时核验绑定；纯本地文件，不加载官方资源）
        if path == "/api/pvp/active-attack-code":
            return _pvp_active_code_get(program_dir, current_server())
        # 实时对手（#/live）：采集只读内存，不需要 SimContext；详情/配置才按需用官方资源
        if path == "/api/live/state":
            return _live_state(sim)
        if path == "/api/live/detail":
            return _live_detail(sim, _first(flat, "key"))
        if path == "/api/live/config":
            return _live_config(sim, _first(flat, "key"))
        if path == "/api/sim-battle":
            return _sim_battle(sim, root, param(query, "run"), param(query, "i"))
        if path == "/api/sim-runs":
            return _sim_runs(root)
        if path == "/api/sim-summary":
            return _sim_summary(root, param(query, "run"))
        if path == "/api/lineups":
            return _lineups_get(root)
        if path == "/api/trial-replays":
            return _trial_replays_list(root)
        if path == "/api/trial-replay/samples":
            return _trial_replay_samples(root, flat)
        if path == "/api/trial-replay/lineup":
            return _trial_replay_lineup(root, flat)
        raise NotFound("未知接口：%s" % path)

    def post_api(path, body, headers=None):
        if path == "/api/formation/decode":
            return _formation_decode(body)
        if path == "/api/formation/encode":
            return _formation_encode(sim, body)
        if path == "/api/recommend/rules":
            return _recommend_rules_post(body, headers, program_dir)
        if path == "/api/recommend/build-gaps":
            return _recommend_build_gaps(sim, program_dir, body)
        if path == "/api/recommend/formation-code":
            return _recommend_formation_code(sim, body)
        if path == "/api/recommend/jobs":
            return _recommend_job_start(sim, body, headers, program_dir, "recommend")
        if path.startswith("/api/recommend/jobs/") and path.endswith("/cancel"):
            job_id = path[len("/api/recommend/jobs/"):-len("/cancel")]
            return _recommend_job_cancel(sim, program_dir, job_id, headers)
        if path == "/api/recommend/sweep/jobs":
            return _recommend_job_start(sim, body, headers, program_dir, "sweep")
        if path.startswith("/api/recommend/sweep/jobs/") and path.endswith("/cancel"):
            job_id = path[len("/api/recommend/sweep/jobs/"):-len("/cancel")]
            return _recommend_job_cancel(sim, program_dir, job_id, headers)
        if path == "/api/arena/jobs/start":
            return _arena_jobs_start(need_sim(), body, headers)
        if path == "/api/roster/live/start":
            return _roster_live_start(sim, body, headers, program_dir)
        if path == "/api/roster/live/stop":
            return _roster_live_stop(sim, body, headers, program_dir)
        if path == "/api/roster/live/scan":
            return _roster_live_scan(sim, body, headers, program_dir)
        if path == "/api/roster/jobs/start":
            return _roster_jobs_start(need_sim(), body, headers)
        if path == "/api/avatar/sync/start":
            return _avatar_job_start(sim, body, headers)
        if path == "/api/model/scan/start":
            return _model_job_start(sim, "scan", body, headers)
        if path == "/api/model/build/start":
            return _model_job_start(sim, "build", body, headers)
        if path == "/api/model/reload":
            return _model_reload(sim, headers)
        if path == "/api/pvp/active-attack-code":
            return _pvp_active_code_post(program_dir, body, headers, current_server())
        if path == "/api/live/start":
            return _live_start(sim, body, headers)
        if path == "/api/live/stop":
            return _live_stop(sim, body, headers)
        if path == "/api/simulate":
            return _simulate(need_sim(), root, body)
        if path == "/api/lineups":
            return _lineups_post(root, body)
        if path == "/api/trial-replay/inspect":
            return _trial_replay_inspect(sim, root, body)
        if path == "/api/trial-replay/match":
            return _trial_replay_match(need_sim(), root, body)
        if path == "/api/trial-replay/run":
            return _trial_replay_run(need_sim(), root, program_dir, body)
        if path == "/api/trial-replay/rerun":
            return _trial_replay_rerun(need_sim(), root, program_dir, body)
        raise NotFound("未知接口：%s" % path)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):          # 不刷屏
            pass

        def _send(self, code, ctype, body, headers=None):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if headers:
                for k, v in headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code, obj):
            self._send(code, TYPES[".json"], json.dumps(obj, ensure_ascii=False, default=str))

        def _fail(self, e):
            """异常 → HTTP 状态码：模拟资源不可用 503，布阵/路径/代码/养成编码问题 400，找不到 404。"""
            if isinstance(e, (LineupError, TrialReplayError)):
                self._json(400, {"error": str(e), "details": list(e.details)})
            elif isinstance(e, (WebDataError, FormationCodeError, PanelError,
                               arena_config.ModeRuleError, recommend_jobs_mod.JobError,
                               recommend_sweep_mod.SweepError)):
                payload = {"error": str(e)}
                code = getattr(e, "code", None)        # 头像同步用它区分 cooldown/no_renderer/launch
                if code:
                    payload["code"] = code
                self._json(400, payload)
            elif isinstance(e, (NotFound, FileNotFoundError)):
                self._json(404, {"error": str(e)})
            elif isinstance(e, SimUnavailable):
                self._json(503, {"error": str(e)})
            elif isinstance(e, ValueError):
                self._json(500, {"error": "JSON 解析失败：%s" % e})
            else:
                self._json(500, {"error": "服务器内部错误：%s" % e})

        def _read_body(self, limit=POST_LIMIT):
            """读取并解析 POST 请求体：只接受 limit 以内的 JSON 对象。"""
            length = self.headers.get("Content-Length")
            try:
                size = int(length)
            except (TypeError, ValueError):
                raise WebDataError("请求体过大或缺少长度")
            if size < 0 or size > limit:
                # 先读掉（有上限）再回 400：没读完就回复时 Windows 客户端偶尔收到「连接被中断」
                if 0 < size <= limit * 8:
                    self.rfile.read(size)
                self.close_connection = True
                raise WebDataError("请求体过大或缺少长度")
            ctype = self.headers.get("Content-Type") or ""
            if "application/json" not in ctype:
                raise WebDataError("请求体应为 application/json")
            try:
                data = json.loads(self.rfile.read(size).decode("utf-8") if size else "")
            except (UnicodeDecodeError, ValueError) as e:
                raise WebDataError("请求体不是合法的 JSON：%s" % e)
            if not isinstance(data, dict):
                raise WebDataError("请求体应为 JSON 对象")
            return data

        def do_GET(self):
            url = urlparse(self.path)
            if url.path.startswith("/api/"):
                try:
                    res = api(url.path, parse_qs(url.query))
                    if isinstance(res, RawResponse):
                        self._send(res.status, res.content_type, res.body, res.headers)
                    else:
                        self._json(200, res)
                except Exception as e:               # 统一在 _fail 里映射状态码，避免连接被直接断开
                    self._fail(e)
                return
            self._static(url.path)

        def do_POST(self):
            url = urlparse(self.path)
            if not url.path.startswith("/api/"):
                self._json(404, {"error": "未知接口：%s" % url.path})
                return
            try:
                limit = UPLOAD_LIMIT if url.path == "/api/trial-replay/inspect" else POST_LIMIT
                body = self._read_body(limit=limit)
                self._json(200, post_api(url.path, body, self.headers))
            except Exception as e:
                self._fail(e)

        def _static(self, path):
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            # 浏览器把中文文件名和保留字符都发成百分号编码（如 `%E9%98%B5%E5%9E%8B`），
            # 这里只解一次：unquote 不会把 `+` 当空格（unquote_plus 才会），也不做二次解码；
            # 解完仍交给 webdata.resolve 做「不许 .. / 不许绝对路径 / 不许越界」的约束。
            rel = unquote(rel)
            try:
                full = webdata.resolve(web_dir, rel)
            except WebDataError:
                self._send(404, "text/plain; charset=utf-8", "找不到")
                return
            if not os.path.isfile(full):
                self._send(404, "text/plain; charset=utf-8", "找不到")
                return
            ext = os.path.splitext(full)[1].lower()
            ctype = TYPES.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
            with open(full, "rb") as f:
                self._send(200, ctype, f.read())        # _send 已带 Cache-Control: no-store，刷新即生效

    return Handler


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False                  # 端口被占用时必须绑定失败（web_main 据此报错退出）
    daemon_threads = True

    def server_bind(self):
        """绑定端口，但不做主机名反向解析。

        标准库 HTTPServer.server_bind 会调用 socket.getfqdn(host)；本机主机名是中文（「暗影精灵」），
        Windows 的反向解析返回 GBK 字节，Python 按 UTF-8 解码会抛 UnicodeDecodeError，服务直接起不来。
        server_name 只用于日志，这里直接用地址，避免依赖反向解析。
        """
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


def _clean_staging(root):
    """服务启动时清理修改时间超过 STAGING_TTL 的暂存目录。"""
    try:
        replays_root = webdata.resolve(root, "sim/web/trial-replays")
        staging_root = os.path.join(replays_root, "_staging")
        if os.path.isdir(staging_root):
            now = time.time()
            for name in os.listdir(staging_root):
                sub = os.path.join(staging_root, name)
                if os.path.isdir(sub):
                    try:
                        mtime = os.path.getmtime(sub)
                        if now - mtime > STAGING_TTL:
                            shutil.rmtree(sub, ignore_errors=True)
                    except OSError:
                        pass
    except Exception:
        pass


def _start_model_auto_scan(sim, program_dir, delay=0.1):
    """服务绑定端口后，起一个 daemon 线程异步扫一次新精灵（失败只记警告）。

    **默认不跑**：只有 `make_server(..., model_scan_auto=True)`（即 `web_main.py` 读到环境变量
    `AOQI_MODEL_AUTO_SCAN` 不是 0）且 `sim` 存在时才进来。线程里复用 `_model_job_start` 的
    参数校验、互斥与占位逻辑，所以「扫描失败 / 已有任务在跑 / 没有官方资源」都不会影响服务启动。
    """
    def run():
        try:
            if delay:
                time.sleep(delay)
            _model_job_start(sim, "scan", {"force": False, "offline": False}, None)
        except Exception as exc:                          # noqa: BLE001 - 自动探测不许影响服务
            _LOG.warning("新精灵自动探测没有启动：%s", exc)

    thread = threading.Thread(target=run, name="aoqi-model-auto-scan", daemon=True)
    thread.start()
    return thread


def make_server(root, port, web_dir, program_dir, sim=None, avatar_auto=False,
                model_scan_auto=False, roster_live_auto=False):
    """起服务。

    `avatar_auto` / `model_scan_auto` 默认都是 **False**：只有 `web_main.py` 按环境变量算过之后才传 True。
    这样 pytest 里任何 `make_server(...)`（大量既有用例）拿到的都是「关」，不会有人不小心起 FFDec
    进程或 dsh 子进程；要测自动触发的用例显式传 True 并注入假 runner。
    `model_scan_auto=True` 且给了 `sim` 时，绑定端口成功后在后台扫一次（daemon 线程，异常只记警告）。
    """
    _clean_staging(root)
    # handler 在 server 之前建好，所以用一个小字典把 server 反填给它（出战阵型码要读
    # 服务上的 PVP 管理器目录，测试里那是一个 tmp_path）
    holder = {}
    server = _Server(("127.0.0.1", port),
                     make_handler(root, web_dir, program_dir, sim, avatar_auto=avatar_auto,
                                  model_scan_auto=model_scan_auto, server_holder=holder))
    holder["server"] = server
    if model_scan_auto and sim is not None:
        _start_model_auto_scan(sim, program_dir)
    if roster_live_auto:
        try:
            server.roster_live_sync = _roster_live_sync(sim, program_dir)
            server.roster_live_sync.start()
        except Exception as exc:
            _LOG.warning("背包内存自动同步没有启动：%s", exc)
    elif ROSTER_LIVE_SYNC is not None:
        # 测试注入的假同步挂在 server 上，便于 close 时停对应实例（钩子优先、关哪个停哪个）。
        server.roster_live_sync = ROSTER_LIVE_SYNC
    _orig_close = server.server_close
    def _close_with_roster_live():
        sync = getattr(server, "roster_live_sync", None) or ROSTER_LIVE_SYNC
        if sync is not None:
            try:
                sync.stop(timeout=2.0)
            except Exception:
                pass
        _orig_close()
    server.server_close = _close_with_roster_live
    return server
