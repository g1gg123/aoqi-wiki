# -*- coding: utf-8 -*-
"""实时对手：只读采集游戏下行消息，抽出对手阵容快照（`#/live` 页面的服务层）。

数据源是 `aoqi_client/memlive.py` 的内存帧采集器（`MemoryFrameCollector`，由采集端实现）。
本模块**在 import 时什么都不碰**：不 import 采集器、不建 Windows 句柄、不起线程；
`LiveWatcher.start()` 才起后台线程，采集器本身也是延迟 import（测试用 `collector_factory` 注入假采集器）。

一条对手快照 = 消息树里任何形如「`cf` 是带 `ps` 的 dict + `cl` 是 list[dict]」的结构
（递归深度不超过 4 层，通常嵌在 `p` 里；竞技场一次会带多个对手，所以每个结构各算一条）。
**例外**：`16_6_0` 的 `dinfo.p` 是玩家自己的守阵（本机抓包实测：键与 `16_6_2.p` 完全相同，
只能靠命令号/自身 uid 区分，见 `docs/research/2026-11-09-实时对手-消息口径.md` §3.2），
所以 `16_6_0` 只用来记下自身 uid、**不产快照**，之后遇到同 uid 的结构也跳过。

同一份响应在进程内存里常有多份副本，按解码后的 canonical JSON（`sort_keys=True`）去重；
快照 key 就是这份 canonical JSON 的 sha1 前 12 位（同一条响应天然同 key）。

与采集器的接口（capture 端的 `MemoryFrameCollector` 已经按这个形状实现）：

- `MemoryFrameCollector(root_pid=..., poll=..., log=...)`，属性 `pid`、`stats`
  （`{"scans","frames","regions","bytes","denied"}` 累计计数）；
- `warmup()` 必须先调一次（把内存里已有的旧帧登记为「见过」）；
- `scan_once()` 返回新帧列表，每条是 `{"message": 解码后的消息 dict, "digest": ..., "pid": ...}`；
  也接受直接给消息 dict、或 `{"messages": [...]}`；
- `stop(timeout=...)` 幂等释放。

并发口径（2026-11-09 验收 V1）：`start()`/`stop()` 由 `_lifecycle` 串行化，重复 `start()` 幂等；
`start()` 发现上一次的采集线程还活着（例如 `warmup()` 卡住时按了停止）时最多等 `restart_wait` 秒，
仍活着就**返回当前状态、不起第二份采集**；`stop()` 等采集线程真正退出后再清 `_thread`，超过
`stop_timeout`（默认 3 秒，HTTP 请求不能长时间挂着）就保留 `_thread`。两种「线程还在收尾」的提示
都只进 `notes`（临时字段 `_pending_note`），**不写 `error`**——`error` 只留给真实采集错误；
线程真正退出时提示与 `_thread` 一起清掉（2026-11-09 复验 V7）。`_stop` 事件每次 `start()` 新建一个，
旧线程只会看它自己那个，不会被下一次开始「复活」。
"""
import copy
import hashlib
import inspect
import json
import threading
import time
from collections import OrderedDict

# 默认自动识别（后端 `find_window(None)` 同时找 Air 与 My 两套标题；None = 不限定标题子串）
DEFAULT_TITLE = None
AUTO_TITLE_LABEL = "自动识别（My/Air）"
# 递归深度上限：消息 → p → 子结构 …（竞技场 `16_24_A` 的对手会再嵌一层）
MAX_DEPTH = 4
# 关注命令（与 `aoqi_client/memlive.WATCH_COMMANDS` 同一口径；这里复制一份，避免 import 依赖）
WATCH_COMMANDS = ("16_24_A", "16_24_E", "16_24_F", "16_24_L", "16_24_O",
                  "16_6_0", "16_6_2", "16_6_5", "16_6_6", "16_6_7", "16_6_10", "16_6_11")
# 命令前缀 → 玩法；不在表里的算 other（仍然可能是对手阵容，按结构抽）
COMMAND_MODES = (("16_24", "arena"), ("16_6", "paiwei"))
# 命令实证状态（证据见 docs/research/2026-11-09-实时对手-消息口径.md §2.1 与 2026-11-21
# 抓包复核）：True = capture/ 里有真实下行样本（16_24_A 9 / 16_24_F 120 / 16_24_L 2 /
# 16_24_O 6 / 16_6_0 1 / 16_6_2 100 / 16_6_10 25）；False = 0 条样本。
# 16_6_11 的 p.rival 形状目前只有客户端常量/结构推断，必须标「待实机抓包复验」。
VERIFIED_COMMANDS = frozenset(("16_24_A", "16_24_F", "16_24_L", "16_24_O",
                               "16_6_0", "16_6_2", "16_6_10"))
COMMAND_KINDS = {"16_24_A": "arena_info", "16_24_E": "arena_challenge",
                 "16_24_F": "arena_defend", "16_24_L": "arena_top5",
                 "16_24_O": "arena_rank", "16_6_0": "paiwei_self",
                 "16_6_2": "paiwei_defend", "16_6_5": "paiwei_match",
                 "16_6_6": "paiwei_match", "16_6_7": "paiwei_match",
                 "16_6_10": "paiwei_rank", "16_6_11": "paiwei_match_rival"}
MATCH_RIVAL_NOTE = ("16_6_11 匹配成功消息的 p.rival 形状来自客户端常量/结构推断，"
                    "待实机抓包复验")
MODES = ("arena", "paiwei", "other")
STATE_PHASES = ("stopped", "starting", "watching", "error", "unsupported")
# 采集器统计键：前 5 个是既有契约；`undecoded`（命中命令串但没解出帧）与
# `warm_regions`（当前温热块数）是 2026-11-26 新增的观测项，只增不改。
STAT_KEYS = ("scans", "frames", "regions", "bytes", "denied", "undecoded", "warm_regions")
# 已见帧 digest 的上限：内存副本很多，只留最近这些（防止长时间运行无限涨）
MAX_SEEN_FRAMES = 4000
# `stop()` 超时（`warmup()` 还没返回）时的收尾提示：只进 `notes`（临时字段 `_pending_note`），
# 不写 `error`——它不是采集错误，线程退出后应当自己消失。`error` 只留给真实采集错误。
STOPPING_NOTE = ("采集线程还在收尾（正在预热或扫描游戏内存，最多再等几秒）；"
                 "已停止记录新快照，请稍后再点「开始监听」")
# 旧线程还活着时点「开始」：同样只进 `notes`，线程退出后自动消失
RESTART_NOTE = ("上一次采集的线程还在收尾（正在预热或扫描游戏内存），没有开始新的采集；"
                "请稍后再点「开始监听」")


class _Unavailable(Exception):
    """实时采集在当前环境不可用（缺模块/平台不支持）→ phase="unsupported"。"""


# ---------------------------------------------------------------- 小工具

def _as_int(value):
    """尽量转 int；转不了返回 None（AMF3 解出的数字常是 float）。口径同 `arena._as_int`。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    return None


def _as_number(value):
    """尽量转数值（极限战斗力 `xzdl`）：缺失/非法返回 None；bool 不当数字。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return _finite_number(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            try:
                return _finite_number(float(text))
            except ValueError:
                return None
    return None


def _finite_number(value):
    """NaN/inf → None；整数值的 float 转 int，其余原样。"""
    if value != value or value in (float("inf"), float("-inf")):
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _power_max_by_race(records):
    """`cl[]` 原始记录里的 `xzdl` → `{raceId: 极限战斗力}`（与 opponents 同一口径）。

    raceId 取记录的 `r`（种族 id），不是 `id`（实例 id）；缺失/null/非数字的记录跳过。
    这是并行字段，`pets` / `records` 的原有形状完全不变。
    """
    out = {}
    if not isinstance(records, list):
        return out
    for record in records:
        if not isinstance(record, dict):
            continue
        race = _as_int(record.get("r"))
        power = _as_number(record.get("xzdl"))
        if race is None or power is None:
            continue
        out[race] = power
    return out


def canonical_json(value):
    """解码后结构的规范化 JSON：同一份响应不管内存里有多少副本都是同一串。"""
    return json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)


def snapshot_key(value):
    """快照 key：canonical JSON 的 sha1 前 12 位。"""
    text = value if isinstance(value, str) else canonical_json(value)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def mode_of(cmd):
    """命令前缀 → `arena` / `paiwei` / `other`。"""
    text = cmd if isinstance(cmd, str) else ""
    for prefix, mode in COMMAND_MODES:
        if text.startswith(prefix):
            return mode
    return "other"


def protocol_meta(cmd):
    """命令 → 诚实元信息 `{"message_kind", "protocol_verified", "protocol_note"}`。

    与 `aoqi_sim/opponents.protocol_meta` 同一口径：只有 capture/ 里真有下行样本的
    命令才给 True（16_24_F / 16_6_2 等）；16_6_11 与 0 样本命令给 False，note 明确写
    「待实机抓包复验」。未知命令（含没有 _cmd 的调用）同样不能声称已实证。
    """
    kind = COMMAND_KINDS.get(cmd, "unknown_command")
    verified = cmd in VERIFIED_COMMANDS
    if verified:
        note = ("已实证：capture/ 的 9 份 pcapng 里有该命令的真实下行样本"
                "（16_24_A 9、16_24_F 120、16_24_L 2、16_24_O 6、16_6_0 1、"
                "16_6_2 100、16_6_10 25 条；"
                "见 docs/research/2026-11-09-实时对手-消息口径.md §2.1）")
    elif cmd == "16_6_11":
        note = MATCH_RIVAL_NOTE
    elif isinstance(cmd, str) and cmd:
        note = "命令 %s 在 capture/ 里没有真实下行样本，结构未实证，待实机抓包复验" % cmd
    else:
        note = "没有 _cmd 或命令不在已知表里：无法判断消息来源，待实机抓包复验"
    return {"message_kind": kind, "protocol_verified": verified, "protocol_note": note}


def _is_opponent_payload(node):
    """「`cf` 是带 `ps` 的 dict + `cl` 是 list[dict]」= 一条对手阵容。"""
    if not isinstance(node, dict):
        return False
    formation = node.get("cf")
    records = node.get("cl")
    if not isinstance(formation, dict) or "ps" not in formation:
        return False
    return isinstance(records, list) and any(isinstance(record, dict) for record in records)


def opponent_payloads(node, depth=0, found=None):
    """消息树里所有「cf + cl」结构（同一节点只收一次；深度超过 `MAX_DEPTH` 不再往下找）。

    命中后不再往这个节点内部递归：`cf.ps` 是字符串、`cl` 是记录列表，内部不会再有同一条阵容。
    """
    if found is None:
        found = []
    if isinstance(node, dict):
        if _is_opponent_payload(node):
            found.append(node)
            return found
        if depth >= MAX_DEPTH:
            return found
        for value in node.values():
            opponent_payloads(value, depth + 1, found)
    elif isinstance(node, list):
        if depth >= MAX_DEPTH:
            return found
        for value in node:
            opponent_payloads(value, depth + 1, found)
    return found


def item_from_message(payload, message=None, cmd=None):
    """含 `cf`/`cl` 的字典 → `arena` 守阵条目形状。

    返回 `{"uid","name","formation"(cf),"pets"(cl),"speed","cmd","power_max",
    "power_max_by_race"}`；消息**顶层**有 `bi`（排位赛的防御之力）时多一个 `buff_id`
    （值可为 None）。`power_max` 是阵型级 `cf.xzdl`（极限战斗力），`power_max_by_race`
    是精灵级 `cl[].xzdl`（键是记录的 `r`，不是实例 `id`）；两者缺失/非法都回 None / {}，
    不改变 `formation` / `pets` 的既有形状。`message` 是整个解码消息，用来兜底
    `_cmd`/`speed`/`bi`；`payload` 已经是整条消息时也可以只传它。
    """
    if not isinstance(payload, dict):
        raise ValueError("对手阵容结构应为对象")
    source = message if isinstance(message, dict) else {}
    uid = _as_int(payload.get("uid"))
    if uid is None:
        uid = _as_int(payload.get("id"))
    name = payload.get("n")
    if not isinstance(name, str) or not name:
        fallback = payload.get("name")
        name = fallback if isinstance(fallback, str) else ""
    speed = _as_int(payload.get("speed"))
    if speed is None:
        speed = _as_int(payload.get("sp"))
    if speed is None:
        speed = _as_int(source.get("speed"))
    command = cmd if isinstance(cmd, str) and cmd else source.get("_cmd")
    if not isinstance(command, str):
        command = None
    formation = payload.get("cf") if isinstance(payload.get("cf"), dict) else {}
    records = payload.get("cl")
    pets = [record for record in records if isinstance(record, dict)] if isinstance(records, list) else []
    item = {"uid": uid, "name": name, "formation": formation, "pets": pets,
            "speed": speed, "cmd": command,
            "power_max": _as_number(formation.get("xzdl")),
            "power_max_by_race": _power_max_by_race(pets)}
    if "bi" in source:
        item["buff_id"] = _as_int(source.get("bi"))
    return item


def _encode_code(item):
    """守阵条目 → (游戏能导入的阵型代码或 None, warnings)；失败只记原因，不抛。"""
    from . import arena

    try:
        from aoqi_client.formation_code import game_encode

        obj, warnings = arena.game_formation_of(item, skin=True)
        return game_encode(obj), list(warnings)
    except Exception as exc:                              # noqa: BLE001 - 只影响「复制代码」
        return None, ["阵型代码生成失败：%s" % exc]


def empty_slots_as_zero(formation):
    """`cf.ps` 里的 -1 空位 → 0（官方两种写法都是空位，语义相同）。

    真实「查看守阵」消息里空格既可能是 0 也可能是 -1；`arena.formation_of` / `game_formation_of`
    只把 0 当空格，-1 会被当成「记录缺失」逐格告警（真实抓包里约 18.5% 的解析告警都是这种噪音）。
    这里只归一 -1（精确匹配 `#` 分隔后的单个词），其他负数/非数字原样保留，真实异常照旧报警；
    返回新 dict（不改调用方传进来的原始消息），没有 -1 时原样返回。
    """
    if not isinstance(formation, dict):
        return formation
    ps = formation.get("ps")
    if not isinstance(ps, str) or "-1" not in ps.split("#"):
        return formation
    slots = ["0" if part.strip() == "-1" else part for part in ps.split("#")]
    normalized = dict(formation)
    normalized["ps"] = "#".join(slots)
    return normalized


def build_snapshot(payload, message=None, cmd=None, found_at=None):
    """一条「cf + cl」结构 → 内部快照（含原始消息、精灵记录与轻量棋盘）。

    内部快照的 `item` 是 `arena` 守阵条目形状（详情/试用模拟器敌方都用它）；
    `formation` 是给前端棋盘用的轻量形状（与 `arena.formation_of` 同形）。
    没有官方资源，所以 `code` 按记录原样编码、`base_applied` 恒为 False
    （服务层在官方资源**已经加载过**时，详情会另给本体版）。
    """
    from . import arena

    item = item_from_message(payload, message=message, cmd=cmd)
    # 快照里的阵型把 -1 空位归一成 0：详情/配置/阵型代码这条链路都不再逐格报无害告警
    # （原始消息仍原样保存在 `message` 里，下载 JSON 时能看到真实写法）。
    item["formation"] = empty_slots_as_zero(item.get("formation"))
    light, names, warnings = arena.formation_of(item)
    code, code_warnings = _encode_code(item)
    warnings = list(warnings) + list(code_warnings)
    power = _as_int((item.get("formation") or {}).get("zdl"))
    if power is None:
        power = _as_int(item.get("power"))
    power_max = _as_number((item.get("formation") or {}).get("xzdl"))
    if power_max is None:
        power_max = _as_number(item.get("power_max"))
    meta = protocol_meta(item.get("cmd"))
    return {"key": snapshot_key(payload),
            "cmd": item.get("cmd"),
            "mode": mode_of(item.get("cmd")),
            "uid": item.get("uid"),
            "name": item.get("name") or "",
            "found_at": found_at,
            "power": power,
            "power_max": power_max,
            "pet_power_max": dict(item.get("power_max_by_race") or {}),
            "message_kind": meta["message_kind"],
            "protocol_verified": meta["protocol_verified"],
            "protocol_note": meta["protocol_note"],
            "item": item,
            "message": message if isinstance(message, dict) else {},
            "formation": light,
            "names": names,
            "code": code,
            "base_applied": False,
            "warnings": warnings}


def public_snapshot(raw):
    """内部快照 → `GET /api/live/state` 里的轻量一项（不带 `pets` 表与原始消息）。

    **未实证命令**（16_6_11 等 0 样本命令，见 `protocol_meta`）额外追加
    `message_kind` / `protocol_verified` / `protocol_note` 与极限战斗力
    `power_max` / `pet_power_max`，让页面能诚实显示「待实机抓包复验」；
    **已实证命令**（16_24_F / 16_6_2 等）保持原有键集合不变——
    `/api/live/state` 的 JSON 形状被现有测试锁定（tests/sim/test_live.py:1181），
    不能因为加元信息改变它（实证状态在 build_snapshot 与 /api/live/detail 里仍可读到）。
    """
    raw = raw or {}
    meta = protocol_meta(raw.get("cmd"))
    snapshot = {"key": raw.get("key"),
                "cmd": raw.get("cmd"),
                "mode": raw.get("mode"),
                "uid": raw.get("uid"),
                "name": raw.get("name") or "",
                "found_at": raw.get("found_at"),
                "power": raw.get("power"),
                "formation": copy.deepcopy(raw.get("formation") or {"ps": [], "sc": {}}),
                "names": dict(raw.get("names") or {}),
                "code": raw.get("code"),
                "base_applied": bool(raw.get("base_applied"))}
    if not meta["protocol_verified"]:
        protocol_verified = raw.get("protocol_verified")
        snapshot["power_max"] = raw.get("power_max")
        snapshot["pet_power_max"] = dict(raw.get("pet_power_max") or {})
        snapshot["message_kind"] = raw.get("message_kind") or meta["message_kind"]
        snapshot["protocol_verified"] = (False if protocol_verified is None
                                         else protocol_verified)
        snapshot["protocol_note"] = raw.get("protocol_note") or meta["protocol_note"]
    return snapshot


def _ps_count(value):
    """`cf.ps` 的项数（「#」分隔）；不是字符串返回 None（诊断用，正式解析在 `arena._split_ids`）。"""
    if not isinstance(value, str):
        return None
    return len(value.split("#"))


def _formation_without_records(node, depth=0, found=None):
    """消息树里「`cf` 带 `ps`、但 `cl` 是空列表」的结构（诊断静默丢弃用）。

    正常阵容要求 `cl` 非空（`_is_opponent_payload`），空 `cl` 的消息既不产快照、
    也走不到 `_records_without_formation`（它同样要求 `cl` 里有 dict）——
    以前这种消息只剩一个命令计数，页面看不到任何原因。
    """
    if found is None:
        found = []
    if isinstance(node, dict):
        formation = node.get("cf")
        records = node.get("cl")
        if (isinstance(formation, dict) and "ps" in formation
                and isinstance(records, list) and not records):
            found.append(node)
            return found
        if depth >= MAX_DEPTH:
            return found
        for value in node.values():
            _formation_without_records(value, depth + 1, found)
    elif isinstance(node, list):
        if depth >= MAX_DEPTH:
            return found
        for value in node:
            _formation_without_records(value, depth + 1, found)
    return found


def _records_without_formation(node, depth=0, found=None):
    """消息树里「有 `cl` 精灵记录、却没有可用 `cf.ps`」的结构（诊断「残缺消息」用）。

    深度与 `opponent_payloads()` 同口径；正常的阵容（`_is_opponent_payload` 为真）不再往里找。
    """
    if found is None:
        found = []
    if isinstance(node, dict):
        if _is_opponent_payload(node):
            return found
        records = node.get("cl")
        if isinstance(records, list) and any(isinstance(record, dict) for record in records):
            found.append(node)
        if depth >= MAX_DEPTH:
            return found
        for value in node.values():
            _records_without_formation(value, depth + 1, found)
    elif isinstance(node, list):
        if depth >= MAX_DEPTH:
            return found
        for value in node:
            _records_without_formation(value, depth + 1, found)
    return found


def _import_memlive():
    """延迟 import 采集模块（测试里 monkeypatch 这个函数注入假模块）。"""
    from aoqi_client import memlive

    return memlive


def _accepts_full(func):
    """`func` 是否接受 `full` 参数（含 `**kwargs`）？拿不到签名就当不接受。"""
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


def _auto_title_text():
    """自动识别模式下提示里的窗口标题说明（与 `AUTO_TITLE_LABEL` 同一口径）。"""
    return "自动识别 Air奥奇传说 / My奥奇传说Pro"


# ---------------------------------------------------------------- 采集器

class LiveWatcher(object):
    """实时对手采集器：后台线程扫描游戏内存帧 → 抽快照；线程安全，异常只改状态不崩服务。

    - `start()` 起后台线程，`phase` 先 `starting`（找窗口 + 预热，可能 10–20 秒），之后 `watching`；
    - `stop()` 幂等；`state()` 线程安全返回纯状态（可直接 JSON 序列化）；
    - `snapshot(key)` 给原始快照（含 `cf`/`cl` 拼成的 `item` 与原始消息）；
    - 采集器异常 → `phase="error"` + 中文 `error`（服务照常跑）；平台/模块不支持 → `unsupported`；
    - `is_supported()` 转发 `aoqi_client.memlive.is_supported()`（缺模块时 False，不抛）。
    """

    def __init__(self, title_part=DEFAULT_TITLE, poll=0.5, max_snapshots=20,
                 collector_factory=None, clock=time.time, log=None, window_timeout=15.0,
                 stop_timeout=3.0, restart_wait=2.0, full_scan_every=2.0):
        # `title_part` 为空（None / 空串 / 全空白）= 自动识别 Air 与 My 两套窗口标题；
        # `self._title` 只是给人看的说明，真实窗口标题由 `_create_collector` 回填
        self.title_part = title_part.strip() if (isinstance(title_part, str)
                                                and title_part.strip()) else None
        self._title = self.title_part or AUTO_TITLE_LABEL
        try:
            self.poll = max(0.05, float(poll))
        except (TypeError, ValueError):
            self.poll = 0.5
        try:
            self.max_snapshots = max(1, int(max_snapshots))
        except (TypeError, ValueError):
            self.max_snapshots = 20
        try:
            self.window_timeout = max(0.0, float(window_timeout))
        except (TypeError, ValueError):
            self.window_timeout = 15.0
        try:
            # 每隔这么久做一次全量扫描（采集器 `scan_once(full=True)` 能扫到不在热点里的旧地址）；
            # 采集器不支持 `full` 参数时就一直按无参调用（100% 兼容旧采集器/假采集器）
            self.full_scan_every = max(0.0, float(full_scan_every))
        except (TypeError, ValueError):
            self.full_scan_every = 2.0
        try:
            # `stop()` 等采集线程退出的上限：warmup 可能要十几秒，但 HTTP 请求不能长时间挂着，
            # 超时就把收尾提示写进 notes、`_thread` 保留（`start()` 因此不会起第二份采集）
            self.stop_timeout = max(0.0, float(stop_timeout))
        except (TypeError, ValueError):
            self.stop_timeout = 3.0
        try:
            # `start()` 发现上一次的线程还在收尾时，最多等这么久；还活着就返回当前状态、不起新线程
            self.restart_wait = max(0.0, float(restart_wait))
        except (TypeError, ValueError):
            self.restart_wait = 2.0
        self._factory = collector_factory
        self._clock = clock if callable(clock) else time.time
        self._log = log if callable(log) else (lambda text: None)
        self._lock = threading.RLock()                     # 状态数据
        self._lifecycle = threading.RLock()                # start()/stop() 的「查→改→起/停」串行化
        self._stop = threading.Event()
        self._thread = None
        self._collector = None
        self._phase = "stopped"
        self._pid = None
        self._started_at = None
        self._last_frame_at = None
        self._stats = dict((key, 0) for key in STAT_KEYS)
        self._commands = {}
        self._order = []                                   # 快照 key，新到在前
        self._raw = {}                                     # key → 内部快照
        self._seen_keys = set()                            # 去重：同一份响应的多份内存副本
        self._seen_frames = OrderedDict()                  # 去重：采集器给的帧 digest（保序裁剪）
        self._latest = None
        self._notes = []
        self._error = None
        self._self_uids = set()                            # `16_6_0` 里看到的**自己**的 uid
        self._noted_defects = set()                        # 已提示过的残缺消息（(命令, 原因)），不刷屏
        # 临时提示（收尾/拒绝重开）：只出现在 `state()["notes"]` 里，不进 `error`；
        # 采集线程真正退出时清掉，避免「线程早退了、页面还挂着过期提示」
        self._pending_note = None

    # ------------------------------------------------------------ 公共方法

    def is_supported(self):
        """当前环境能否只读采集游戏内存（转发 `aoqi_client.memlive.is_supported()`）。"""
        try:
            module = _import_memlive()
        except Exception:                                  # noqa: BLE001 - 缺模块 = 不支持
            return False
        check = getattr(module, "is_supported", None)
        if not callable(check):
            return False
        try:
            return bool(check())
        except Exception:                                  # noqa: BLE001 - 探测失败按不支持算
            return False

    def set_title(self, title):
        """换监听窗口标题（只在没运行时生效；运行中忽略）。

        - `None` = 切回自动识别（`find_window(None)` 同时找 Air 与 My）；
        - 空白字符串保持原值不变（老行为，避免误把用户输入的空格当成清空）；
        - 非空字符串保存去空白后的标题。
        """
        with self._lock:
            if self._phase in ("starting", "watching"):
                return self.state()
            if title is None:
                self.title_part = None
                self._title = AUTO_TITLE_LABEL
            elif isinstance(title, str):
                if not title.strip():
                    return self.state()
                self.title_part = title.strip()
                self._title = self.title_part
            else:
                return self.state()
        return self.state()

    def reset_title(self):
        """切回自动识别（等价于 `set_title(None)`）。"""
        return self.set_title(None)

    def start(self):
        """开始采集：已在跑就直接返回当前状态；旧线程还在收尾时先等一会儿，**绝不**起第二份。

        `start()`/`stop()` 的生命周期操作由 `_lifecycle` 串行化：并发点开始/停止只会有一个真正生效，
        其余拿到一致的状态。旧线程（例如 warmup 卡住时按了停止）还活着时，本方法最多等
        `restart_wait` 秒；仍 alive 就返回当前状态并把原因写进 `notes`（不是 `error`），
        不会 `_stop.clear()` 复活它。
        """
        with self._lifecycle:
            with self._lock:
                # 已经在跑（或正在预热）：立即返回当前状态，不 join、不改任何东西
                if self._thread is not None and self._phase in ("starting", "watching"):
                    return self.state()
            old = self._thread
            if old is not None and old is not threading.current_thread():
                if old.is_alive():
                    old.join(timeout=self.restart_wait)
                if old.is_alive():
                    with self._lock:
                        self._pending_note = RESTART_NOTE     # 只进 notes，线程退出后自动消失
                    return self.state()
                with self._lock:
                    if self._thread is old:
                        self._thread = None
                    self._pending_note = None
            with self._lock:
                self._stop = threading.Event()             # 每次会话一个新事件：旧线程只看它自己那个
                stop_event = self._stop
                self._phase = "starting"
                self._error = None
                self._pending_note = None
                self._pid = None
                self._title = self.title_part or AUTO_TITLE_LABEL
                self._started_at = self._clock()
                self._last_frame_at = None
                self._notes = []
                self._stats = dict((key, 0) for key in STAT_KEYS)
                self._commands = {}
                self._order = []
                self._raw = {}
                self._seen_keys = set()
                self._seen_frames = OrderedDict()
                self._latest = None
                self._self_uids = set()
                self._noted_defects = set()
                thread = threading.Thread(target=self._run, args=(stop_event,), name="live-watcher")
                thread.daemon = True
                self._thread = thread
            thread.start()
        return self.state()

    def stop(self):
        """停止采集（幂等）：等采集线程真正退出后再清 `_thread`；超时保留线程并写清原因。

        采集线程可能在 `warmup()`（真实进程可能十几秒）里，没法立刻中断，所以只等 `stop_timeout`：
        超时就把收尾提示写进 `notes`（临时字段 `_pending_note`，**不是 `error`**）并**保留** `_thread`
        （`start()` 据此拒绝起第二份采集）；线程真正退出时自己会清掉 `_thread` 与这条提示。
        `error` 只记录真实采集错误，用户主动停止时保持 None。
        """
        with self._lifecycle:
            with self._lock:
                thread = self._thread
                self._stop.set()
                self._phase = "stopped"
                self._error = None
                self._pending_note = None                  # 先清上一次的收尾提示（本次重新判断）
            if thread is None:
                return self.state()
            if thread is not threading.current_thread():
                thread.join(timeout=self.stop_timeout)
            alive = thread.is_alive()
            with self._lock:
                if not alive:
                    if self._thread is thread:
                        self._thread = None
                    self._pending_note = None
                else:
                    self._pending_note = STOPPING_NOTE
            return self.state()

    def state(self):
        """纯状态（线程安全、不含内部对象；可直接 JSON 序列化）。"""
        with self._lock:
            phase = self._phase if self._phase in STATE_PHASES else "stopped"
            snapshots = [public_snapshot(self._raw[key]) for key in self._order if key in self._raw]
            notes = list(self._notes)
            if self._pending_note:
                # 收尾/拒绝重开的临时提示只挂在 notes 里；线程退出（`_run` 的 finally）后自动消失
                notes.append(self._pending_note)
            return {"running": phase in ("starting", "watching"),
                    "phase": phase,
                    "pid": self._pid,
                    "title": self._title,
                    "started_at": self._started_at,
                    "last_frame_at": self._last_frame_at,
                    "stats": dict(self._stats),
                    "commands": dict(self._commands),
                    "snapshots": snapshots,
                    "latest": self._latest,
                    "notes": notes,
                    "error": self._error}

    def snapshot(self, key):
        """按 key 取原始快照（含 `item`/`formation`/`names`/`code`/原始消息）；没有返回 None。"""
        if not isinstance(key, str) or not key:
            return None
        with self._lock:
            raw = self._raw.get(key)
            return copy.deepcopy(raw) if raw is not None else None

    def ingest(self, message, found_at=None):
        """喂一条已解码的消息，返回这条消息新增的快照 key 列表（重复的副本不算）。

        公开出来是为了让「推送模式」（采集器 `on_frame` 回调）与测试都能直接用，
        不依赖后台线程。
        """
        now = self._clock() if found_at is None else found_at
        added = []
        with self._lock:
            self._ingest(message, now, added)
        return added

    # ------------------------------------------------------------ 内部：状态

    def _fail(self, text, phase="error"):
        """记中文错误并进入终态（不抛、不影响服务的其他接口）。

        真实采集错误才写 `error`；收尾类的临时提示由 `_pending_note` 单独管理，这里顺手清掉。
        """
        with self._lock:
            self._phase = phase
            self._error = text
            self._pending_note = None
        try:
            self._log("实时对手采集失败：%s" % text)
        except Exception:                                  # noqa: BLE001 - 日志失败绝不影响状态
            pass

    def _merge_stats(self, stats):
        """采集器的累计计数合并进来（取各项最大值，denied 等只增不减）。"""
        if not isinstance(stats, dict):
            return
        with self._lock:
            for key in STAT_KEYS:
                value = _as_int(stats.get(key))
                if value is not None and value > self._stats.get(key, 0):
                    self._stats[key] = value

    # ------------------------------------------------------------ 内部：线程

    def _run(self, stop_event):
        collector = None
        try:
            collector = self._create_collector(stop_event)
            if collector is None:
                return
            with self._lock:
                self._collector = collector
                pid = _as_int(getattr(collector, "pid", None))
                if pid is not None:
                    self._pid = pid
            warmup = getattr(collector, "warmup", None)
            if callable(warmup):
                warmup()                                    # 旧帧登记为「见过」，不计入（可能 10–20 秒）
            if stop_event.is_set():
                return
            with self._lock:
                if stop_event.is_set():                    # 校验与置位在同一把锁里，避免「停止中又变 watching」
                    return
                self._phase = "watching"
                pid = _as_int(getattr(collector, "pid", None))
                if pid is not None:
                    self._pid = pid
                self._notes.append("已开始监听游戏下行消息：只统计开始监听之后新收到的消息"
                                   "（更早的旧帧会被跳过）——竞技场请重新点一次「查看守阵」，"
                                   "排位赛请重新匹配")
            last_full = self._clock()                      # 预热已经全扫过一轮，从这里重新计时
            self._loop(collector, stop_event, last_full)
        except _Unavailable as exc:
            self._fail(str(exc), phase="unsupported")
        except Exception as exc:                            # noqa: BLE001 - 采集异常不崩服务
            self._fail("实时采集失败：%s" % exc)
        finally:
            if collector is not None:
                try:
                    collector.stop(timeout=2.0)
                except Exception:                           # noqa: BLE001 - 关闭失败不影响状态
                    pass
            with self._lock:
                self._collector = None
                if self._thread is threading.current_thread():
                    self._thread = None
                    # 线程自己退出了：收尾/拒绝重开这类临时提示不再挂着（真实错误 `_error` 不动）
                    self._pending_note = None
                if self._phase in ("starting", "watching") and stop_event.is_set():
                    self._phase = "stopped"

    def _create_collector(self, stop_event):
        """建采集器：注入的工厂优先；否则找窗口 → 起 `MemoryFrameCollector`。

        找窗口优先用模块的 `find_window(title_part)`（返回 `{"pid","title",...}` 或 None，
        `title_part` 为 None 时同时识别 Air 与 My 两套标题），回退旧的 `find_window_pid(title_part)`。
        找到真实窗口后把它实际的标题回填进 `state()["title"]`，页面上显示的就不是猜的说明。
        """
        if self._factory is not None:
            return self._factory()
        try:
            module = _import_memlive()
        except Exception as exc:                            # noqa: BLE001 - 缺模块 = 不支持
            raise _Unavailable("实时采集模块不可用（aoqi_client/memlive.py 缺失或导入失败）：%s" % exc)
        supported = getattr(module, "is_supported", None)
        if not callable(supported) or not supported():
            raise _Unavailable("实时采集不可用：当前系统不是 Windows（只能读取本机游戏进程内存）")
        find_window = getattr(module, "find_window", None)
        find_pid = getattr(module, "find_window_pid", None)
        collector_class = getattr(module, "MemoryFrameCollector", None)
        if collector_class is None or (not callable(find_window) and not callable(find_pid)):
            raise _Unavailable("实时采集模块缺少 find_window()/find_window_pid()/MemoryFrameCollector()")
        deadline = (self._started_at or self._clock()) + self.window_timeout
        while not stop_event.is_set():
            pid, window_title = self._find_window_pid(find_window, find_pid)
            if pid is not None:
                with self._lock:
                    self._pid = pid
                    if isinstance(window_title, str) and window_title.strip():
                        self._title = window_title.strip()
                return collector_class(root_pid=pid, poll=self.poll, log=self._log)
            remaining = deadline - self._clock()
            if remaining <= 0:
                self._fail(self._window_note("找不到游戏窗口（%s）：请先启动游戏登录器再点开始"))
                return None
            with self._lock:
                if not self._notes:
                    self._notes.append(self._window_note("正在等待游戏窗口（%s）…"))
            stop_event.wait(min(self.poll, max(0.05, remaining)))
        return None

    def _find_window_pid(self, find_window, find_pid):
        """找窗口 → `(pid, 真实窗口标题或 None)`。

        模块给了 `find_window` 就只用它（找不到再回退 `find_window_pid` 会让每轮多枚举一次窗口，
        且两套实现可能各找各的）；`find_window` 抛异常按「暂时没找到」处理，继续等窗口。
        """
        if callable(find_window):
            try:
                found = find_window(self.title_part)
            except Exception as exc:                        # noqa: BLE001 - 找窗口失败只影响这一轮
                self._log("按窗口标题查找失败（继续等待）：%s" % exc)
                return None, None
            if isinstance(found, dict):
                pid = _as_int(found.get("pid"))
                if pid is not None:
                    title = found.get("title")
                    return pid, title if isinstance(title, str) else None
                return None, None
            pid = _as_int(found)                            # 兼容只返回 pid 的实现
            return pid, None
        if not callable(find_pid):
            return None, None
        return _as_int(find_pid(self.title_part)), None

    def _window_note(self, template):
        """等待/找不到窗口的中文提示：自动识别时写清认的是哪两套标题。"""
        if self.title_part:
            return template % ("标题包含「%s」" % self.title_part)
        return template % _auto_title_text()

    def _loop(self, collector, stop_event, last_full=None):
        """主循环：按 `poll` 秒拉一次新帧；没有新帧就空转（游戏没开=一直空，不算错）。

        每隔 `full_scan_every` 秒让采集器做一次全量扫描（`scan_once(full=True)`），
        扫到热点区域学不到、平时被跳过的旧地址；采集器不接受 `full` 参数就照旧无参调用。
        """
        while not stop_event.is_set():
            now = self._clock()
            if last_full is None:
                last_full = now                          # 直接调用没给起点：从这一轮开始计时
            want_full = (now - last_full) >= self.full_scan_every
            try:
                frames = self._scan(collector, full=want_full)
            except Exception as exc:                        # noqa: BLE001 - 读内存失败 → 终态
                self._fail("读取游戏内存失败（请确认游戏/登录器正在运行，且与本查看器是同一个 "
                           "Windows 用户、同一权限级别）：%s" % exc)
                return
            if want_full:
                # 与 memlive 采集线程同一口径：按「扫完的时刻」重新计时。
                # 5GB 进程一轮 full 要数秒，用扫描开始前的 now 会每轮都 full，
                # 0.5 秒的热点快拍被饿死（竞技场 16_24_F 常错过黄金窗口的主因之一）。
                last_full = self._clock()
            self._absorb_stats(collector)
            if frames:
                with self._lock:
                    self._last_frame_at = now
                    for frame in frames:
                        self._absorb(frame, now)
            stop_event.wait(self.poll)

    def _scan(self, collector, full=False):
        """采集器的一轮新帧：`scan_once()`（拉模式）或 `poll()`；也接受 `{"messages": [...]}`。

        只有 `full` 为真且采集器**真的接受** `full` 参数时才传 `full=True`，否则无参调用
        （无参 `FakeCollector.scan_once(self)` 与旧采集器都照常工作）。
        """
        scan = getattr(collector, "scan_once", None)
        if not callable(scan):
            scan = getattr(collector, "poll", None)
        if not callable(scan):
            raise RuntimeError("采集器没有 scan_once()/poll() 方法")
        batch = scan(full=True) if (full and _accepts_full(scan)) else scan()
        if isinstance(batch, dict):
            for key in ("stats", "counters"):
                self._merge_stats(batch.get(key))
            for key in ("messages", "items", "frames"):
                if isinstance(batch.get(key), list):
                    return batch[key]
            return []
        return batch if isinstance(batch, list) else []

    def _remember_self(self, payloads):
        """`16_6_0` → 记下自己的 uid（`dinfo.p` 或 `p`，键与对手消息完全相同）。

        如果之前已经把这条自身守阵当成对手收进来了（比如先收到别的命令），顺手把同 uid 的快照撤掉，
        免得页面第一屏是自己。
        """
        for payload in payloads:
            uid = _as_int(payload.get("uid"))
            if uid is None:
                uid = _as_int(payload.get("id"))
            if uid is None or uid in self._self_uids:
                continue
            self._self_uids.add(uid)
            self._drop_uid(uid)
            self._notes.append("已识别自己的守阵（uid %s）：不会当成对手显示" % uid)

    def _drop_uid(self, uid):
        """撤掉某个 uid 的快照（调用方持锁）。"""
        dropped = [key for key in self._order if (self._raw.get(key) or {}).get("uid") == uid]
        if not dropped:
            return
        for key in dropped:
            self._order.remove(key)
            self._raw.pop(key, None)
        if self._latest in dropped:
            self._latest = self._order[0] if self._order else None

    def _note_bad_formation(self, payloads, cmd):
        """`cf.ps` 不是 9 项（棋盘还原不了）：记一条中文诊断，同一命令同一原因只记一次。"""
        for payload in payloads:
            formation = payload.get("cf") if isinstance(payload.get("cf"), dict) else {}
            count = _ps_count(formation.get("ps"))
            if count == 9:
                continue
            reason = ("cf.ps 不是「#」分隔的字符串" if count is None
                      else "cf.ps 只有 %d 项" % count)
            self._note_defect(cmd, "ps", "收到 %s 的阵容但 %s（不是 9 项），棋盘可能无法还原"
                              % (cmd, reason))
            return

    def _note_missing_formation(self, message, cmd):
        """阵型残缺的诊断（不刷屏）：缺 `cf.ps`，或 `cf.ps` 有值但 `cl` 为空。"""
        if not isinstance(cmd, str) or cmd not in WATCH_COMMANDS:
            return
        if _records_without_formation(message):
            self._note_defect(cmd, "missing",
                              "收到 %s 的精灵记录但缺 cf.ps（可能是改版消息），已跳过" % cmd)
            return
        if _formation_without_records(message):
            self._note_defect(cmd, "empty_records",
                              "收到 %s 的阵型（cf.ps 有值）但精灵记录 cl 为空，已跳过" % cmd)

    def _note_defect(self, cmd, reason, text):
        """把一条诊断写进 `notes`；同一（命令, 原因）只在本次会话里记一次。"""
        key = (cmd, reason)
        if key in self._noted_defects:
            return
        self._noted_defects.add(key)
        self._notes.append(text)

    def _absorb_stats(self, collector):
        stats = getattr(collector, "stats", None)
        if callable(stats):
            try:
                stats = stats()
            except Exception:                               # noqa: BLE001 - 统计失败不影响采集
                return
        self._merge_stats(stats)

    def _absorb(self, frame, now):
        """一条采集帧：先按 digest 去重，再把消息交给 `_ingest`。"""
        message = frame
        digest = None
        pid = None
        if isinstance(frame, dict):
            digest = frame.get("digest")
            pid = _as_int(frame.get("pid"))
            if isinstance(frame.get("message"), dict):
                message = frame["message"]
        if isinstance(digest, str) and digest:
            if digest in self._seen_frames:
                return
            self._seen_frames[digest] = True
            # 保序裁剪：丢掉最早见过的 digest（`set` 切片会丢顺序，这里用 OrderedDict）
            while len(self._seen_frames) > MAX_SEEN_FRAMES:
                self._seen_frames.popitem(last=False)
        if pid is not None:
            self._pid = pid
        self._ingest(message, now, None)

    def _ingest(self, message, now, added):
        """消息 → 快照（调用方持锁）：按 canonical JSON 去重，最多留 `max_snapshots` 条。"""
        if not isinstance(message, dict):
            return
        cmd = message.get("_cmd")
        cmd = cmd if isinstance(cmd, str) and cmd else "?"
        payloads = opponent_payloads(message)
        if cmd != "?" and (cmd in WATCH_COMMANDS or payloads):
            self._commands[cmd] = self._commands.get(cmd, 0) + 1
        if cmd == "16_6_0":
            # `16_6_0` 的 `dinfo.p` 是**玩家自己的守阵**（本机抓包实测：与 `16_6_2.p` 键完全相同，
            # 只能靠命令号/自身 uid 区分），不能当对手，只把自身 uid 记下来
            self._remember_self(payloads)
            return
        if payloads:
            self._note_bad_formation(payloads, cmd)
        else:
            self._note_missing_formation(message, cmd)
        for payload in payloads:
            try:
                raw = build_snapshot(payload, message, cmd if cmd != "?" else None, now)
            except Exception as exc:                        # noqa: BLE001 - 单条失败不影响其他
                self._notes.append("一条对手阵容解析失败：%s" % exc)
                continue
            if raw["uid"] is not None and raw["uid"] in self._self_uids:
                continue                                    # 别的命令里混进自己的守阵时也不显示
            # 去重口径（V5：按**内容**而不是只按 uid）：key 来自整条结构的 canonical JSON
            # （含 uid/name/cf/cl）——同一份响应在内存里的多份副本只留一条；同一个对手换了阵
            # 就是新的 key（能看到换阵）；uid 相同但内容不同的多条各自保留，不会互相覆盖。
            key = raw["key"]
            if key in self._seen_keys:
                continue                                    # 同一份响应的另一份内存副本
            self._seen_keys.add(key)
            self._raw[key] = raw
            self._order.insert(0, key)
            self._latest = key
            if added is not None:
                added.append(key)
            if len(self._order) > self.max_snapshots:
                dropped = self._order[self.max_snapshots:]
                del self._order[self.max_snapshots:]
                for old in dropped:
                    self._raw.pop(old, None)
                    # 同步清掉去重键：否则被挤出后「再点一次同一个守阵」永远不再出现
                    # （payload 相同 → key 相同 → 被 _seen_keys 吞掉，页面毫无反应）。
                    self._seen_keys.discard(old)
