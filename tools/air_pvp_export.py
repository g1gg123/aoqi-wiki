# -*- coding: utf-8 -*-
"""Air奥奇传说 竞技场 / 排位 战报自动采集与基准导出（CLI + 可复用库）。

用途
----
把「Air奥奇传说」里打完的竞技场 / 传奇竞技场 / 排位赛战报，配上对手守阵与我方
进攻阵型码，落盘到**专门的基准目录**（默认 `data/pvp_benchmarks`），再一键同步进
`tools/pvp_calibration.py` 的真实 PVP 校准集。

三条采集入口（都只读，绝不修改游戏、不修改 Air 奥奇传说.exe）：

1. `live`      —— 被动扫 Air 进程内存里的下行明文帧（复用 `aoqi_client.memlive`），
   打的时候自动配对、自动落盘；
2. `import`    —— 离线导入 Air 面板「导出」的 `aoqi-battle-replay`（`.json` /
   `.aoqireplay`）、原始下行消息 JSON、`.pcapng` 抓包（**端口 8000 与 8001 都解析**）、
   已解析的 `battle-inspection.json`；
3. `watch-dir` —— 盯住用户的导出目录，Air 面板一点「导出」就自动入库。

诚实原则（硬要求，不因方便而让步）
--------------------------------
战报里**没有**对手攻防面板、**没有** scene、**没有**我方阵型码；能拿到的只有 battle_id、
双方上阵精灵与行动流、对手玩家名。所以：

- 缺对手守阵、缺我方阵型码、判不出场景时，记录**照样完整入库**，但
  calibration_ready=False 且 missing_fields 逐项写明缺什么；
- **绝不**伪造对手面板、**绝不**臆造阵型码、**绝不**猜测 scene；
- 没有实机样本的命令（16_6_25 / 16_24_H / 16_6_12 / 16_6_29）一律
  protocol_verified=False，并在 note 里写「待实机抓包复验」。

目录结构（--out-dir）
--------------------
::

    <out_dir>/
    ├── index.json                      # 原子写索引：schema_version, updated_at, stats, entries
    └── battles/
        └── <record_key>/               # record_key = "bi_<battle_id>" 或 "fp_<sha256前16位>"
            ├── record.json             # 基准记录元数据（含 calibration_ready / missing_fields）
            ├── battle-inspection.json  # battle_report.inspect_messages 的规范化结果
            └── defender.json           # 配对到的对手守阵（没配对到时没有这个文件）

所有 JSON 都是原子写（.tmp → flush → fsync → os.replace），UTF-8、indent=2、
ensure_ascii=False。

real_battle_path 与 battle-inspection.json 的关系（重要）
--------------------------------------------------------
aoqi_sim.pvp_calibration._resolve_real_battle() 读文件时只认 {"actions": [...]}
（或 {"battle": {"actions": [...]}} / 裸列表），**不认** {"battles": [...]}；而
aoqi_sim.sources.load_battle()（battle_sim_main from-report --inspection）只认
status + battles[]。所以本工具写出的 battle-inspection.json 是**同一份文件同时满足两边的超集**：

- 顶层 status / battles[] / warnings：与 battle_report_export.write_inspection 的形状一致，
  from-report --inspection 可直接复用；
- 顶层 actions：与 battles[0].actions **逐字相同**（pvp_calibration 的 real_battle_path
  契约要求 actions 在顶层）。

代价是这份文件会带两份 actions（真实一场约 1.3MB → 2.1MB）。这是为了让「同一份落盘文件
既是重放输入、又是诊断输入」而不改 aoqi_sim 任何一行代码。

退出码
------
0 正常；1 读写失败（文件读不了、目录建不了、找不到游戏进程）；2 参数或解析错误。
"""
import argparse
import datetime
import hashlib
import json
import os
import pathlib
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client import battle_report, formation_code, memlive             # noqa: E402
from aoqi_client.gamemsg import decode_messages                            # noqa: E402
from aoqi_client.pcap import server_streams                                # noqa: E402
from aoqi_sim import opponents as opponents_mod                            # noqa: E402

SCHEMA_VERSION = 1
RECORD_KIND = "air-pvp-benchmark-record"
INDEX_KIND = "air-pvp-benchmark-index"
DEFENDER_KIND = "air-pvp-benchmark-defender"
INSPECTION_KIND = "air-pvp-benchmark-inspection"
REPLAY_FORMAT = "aoqi-battle-replay"

DEFAULT_OUT_DIR = os.path.join("data", "pvp_benchmarks")
DEFAULT_CAPTURE_DIR = "capture"
DEFAULT_ROSTER = os.path.join("output", "roster.json")
DEFAULT_CALIBRATION_DIR = os.path.join("data", "pvp_calibration")

# 与 aoqi_sim.pvp_calibration 的 SCENES 一一对应；"unknown" 只在本工具内部表示「判不出」。
CALIBRATION_SCENES = ("arena", "legend", "rank")
SCENE_LABELS = {"arena": "经典竞技场", "legend": "传奇竞技场", "rank": "排位赛",
                "unknown": "未判定"}
SCENE_CHOICES = ("auto",) + CALIBRATION_SCENES

# 守阵（对手阵容）命令；16_6_0 是「我方守阵」，**绝不能**当对手，故意不在表里。
DEFENDER_COMMANDS = ("16_24_F", "16_6_2", "16_6_11")
# 可能携带战报的命令（真正的判定仍按 or+fr 结构，命令只是加速线索）。
BATTLE_COMMANDS = ("16_24_E", "16_6_12", "16_6_25", "16_6_29", "16_24_H")
# 有真实下行样本的战报命令：16_24_E（output/精灵试用/10-11/pvp1.json、hy.json 两份）。
BATTLE_COMMANDS_VERIFIED = ("16_24_E",)
# 竞技场主信息（记录战区/模式线索用，不直接决定 scene）。
ARENA_INFO_COMMANDS = ("16_24_A",)
# 端口：2026-10-09 起主端口是 8001，但历史抓包多是 8000 —— 两个都要解析，绝不能漏 8001。
PCAP_PORTS = (8000, 8001)
# 内存里扫的命令表 = 实时对手的既有口径 + 战报回顾/战斗结果 4 条。
COLLECT_COMMANDS = memlive.PVP_BENCHMARK_COMMANDS

MISSING_LABELS = {
    "scene": "场景（arena/legend/rank 判不出）",
    "actual_winner": "胜负（win / ownTeamIds 不足以判定）",
    "defender": "对手守阵（没抓到 16_24_F / 16_6_2）",
    "attacker_formation_code": "我方进攻阵型码",
}
# status 的精简口径：缺 <中文>(<字段>) N 场
MISSING_SHORT = {
    "scene": "场景(scene)",
    "actual_winner": "胜负(actual_winner)",
    "defender": "守阵(defender)",
    "attacker_formation_code": "阵型码(attacker_formation_code)",
}
# 一个导入最多收集多少条提示（去重后），避免把战报逐目标的诊断刷满屏幕
WARNING_LIMIT = 40
# 指纹用于 record_key 与去重，不参与任何业务判断。
RECORD_KEY_BI_PREFIX = "bi_"
RECORD_KEY_FP_PREFIX = "fp_"
FINGERPRINT_LENGTH = 16
SUPPORTED_SUFFIXES = (".json", ".aoqireplay", ".pcapng", ".pcap")
SKIPPED_SUFFIXES = (".etl",)
PCAPNG_MAGIC = b"\x0a\x0d\x0d\x0a"
# 一条战报最多能有多少个初始单位（防御性上限，防坏数据把内存打爆）。
MAX_FIGHTERS = 64
MAX_BATTLE_SCAN_DEPTH = 4
# 复制的临时文件后缀（与 data/pvp_benchmarks/.gitignore 的 *.tmp 对应）。
TEMP_SUFFIX = ".tmp"

EXIT_OK = 0
EXIT_IO = 1
EXIT_INVALID = 2


class ExportError(Exception):
    """命令行层的错误（带退出码）。"""

    def __init__(self, message, code=EXIT_INVALID):
        Exception.__init__(self, message)
        self.code = code


# ---------------------------------------------------------------- 小工具
def _now_iso():
    """当前本地时间（带时区、秒精度）。"""
    return datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()


def _iso_from_ms(value):
    """毫秒时间戳 → ISO 字符串；非法或缺失返回 None（不编时间）。"""
    number = _as_int(value)
    if number is None or number <= 0:
        return None
    try:
        return datetime.datetime.fromtimestamp(number / 1000.0).astimezone().replace(
            microsecond=0).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _as_int(value):
    """尽量转 int；缺失、布尔、非数字返回 None（不把缺失当 0）。"""
    if value is None or isinstance(value, bool) or value == "":
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value == int(value) else None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return None


def _text(value):
    """尽量转非空字符串；其他返回空串。"""
    return value.strip() if isinstance(value, str) and value.strip() else ""


def _jsonable(value, active=None):
    """JSON 安全值：bytes 转 base64 包裹、检测循环引用、其余原样。"""
    import base64

    active = set() if active is None else active
    if isinstance(value, bytes):
        return {"_encoding": "base64", "data": base64.b64encode(value).decode("ascii")}
    if isinstance(value, (dict, list, tuple)):
        if id(value) in active:
            return None
        active.add(id(value))
        try:
            if isinstance(value, dict):
                return dict((str(key), _jsonable(item, active)) for key, item in value.items())
            return [_jsonable(item, active) for item in value]
        finally:
            active.discard(id(value))
    return value


def _atomic_write_text(path, text):
    """原子写文本：同目录 .tmp → flush → fsync → os.replace（UTF-8 / LF）。"""
    target = pathlib.Path(path)
    if target.parent and not target.parent.is_dir():
        target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + TEMP_SUFFIX)
    try:
        with open(str(temporary), "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
        os.replace(str(temporary), str(target))
    finally:
        if temporary.exists():
            try:
                os.remove(str(temporary))
            except OSError:
                pass
    return str(target)


def _atomic_write_json(path, payload):
    """原子写 JSON（UTF-8、indent=2、ensure_ascii=False、allow_nan=False）。"""
    text = json.dumps(_jsonable(payload), ensure_ascii=False, indent=2, allow_nan=False)
    return _atomic_write_text(path, text + "\n")


def _read_json(path):
    """读 JSON；读不了抛 ExportError（退出码 1）。"""
    try:
        with open(str(path), encoding="utf-8-sig") as stream:
            return json.load(stream)
    except OSError as exc:
        raise ExportError("读取 %s 失败：%s" % (path, exc), EXIT_IO)
    except ValueError as exc:
        raise ExportError("解析 %s 失败（不是合法 JSON）：%s" % (path, exc), EXIT_INVALID)


def _fingerprint(payload):
    """内容指纹：规范化 JSON 的 sha256 前 16 位（只用于 record_key / 去重）。"""
    text = json.dumps(_jsonable(payload), sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:FINGERPRINT_LENGTH]


def _prepare_stdout():
    """Windows 控制台默认不是 UTF-8：尽量切到 UTF-8，失败时忽略。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _print(text=""):
    print(text)


def _add_warning(summary, text):
    """往摘要里记一条提示：去重、限量（战报逐目标的诊断很容易上百条）。"""
    warnings = summary.setdefault("warnings", [])
    if not text or text in warnings:
        return
    if len(warnings) < WARNING_LIMIT:
        warnings.append(text)
    elif len(warnings) == WARNING_LIMIT:
        warnings.append("……还有更多提示被折叠（上限 %d 条）" % WARNING_LIMIT)
    summary["warning_total"] = summary.get("warning_total", 0) + 1


# ---------------------------------------------------------------- 对手守阵归一化
def _records_to_cl(payload):
    """records 字典 → cl 列表（让 opponents 的既有口径统一处理两种形状）。"""
    if not isinstance(payload, dict) or "cl" in payload:
        return payload
    records = payload.get("records")
    if not isinstance(records, dict):
        return payload
    rows = []
    for key, record in records.items():
        if not isinstance(record, dict):
            continue
        row = dict(record)
        if "id" not in row:
            instance = _as_int(key)
            if instance is None:
                continue
            row["id"] = instance
        rows.append(row)
    out = dict(payload)
    out["cl"] = rows
    return out


def normalize_defender(payload, source="unknown", captured_at=None, defense_buff=None):
    """任意对手守阵入参 → 统一形状 {uid, name, cf, records, source, captured_at, ...}。

    接受：{uid, name, cf, cl}（16_24_F / 16_6_2 的 p）、{uid, name, cf, records}、
    {_cmd, p}、包装型 {_cmd, p: {rival}}。records 的键尽量转回 int（downstream
    lineup_from_opponent 用 records.get(int(实例id)) 取记录）；落盘后 JSON 键必然是字符串，
    这是 JSON 本身的限制（README「已知限制」有写）。

    defense_buff 只在显式覆盖或原消息真的带 bi 时出现：**竞技场守阵不虚构防御之力**。
    """
    if not isinstance(payload, dict):
        raise ValueError("对手守阵应为对象（{uid, name, cf, cl/records}）")
    normalized = _records_to_cl(payload)
    opponent = opponents_mod.opponent_from_message(normalized)
    records = {}
    for key, value in (opponent.get("records") or {}).items():
        instance = _as_int(key)
        if instance is not None:
            records[instance] = value
    out = {
        "schema_version": SCHEMA_VERSION,
        "kind": DEFENDER_KIND,
        "uid": _as_int(opponent.get("uid")),
        "name": _text(opponent.get("name")),
        "cf": opponent.get("cf") if isinstance(opponent.get("cf"), dict) else {},
        "records": records,
        "source": source,
        "captured_at": captured_at or _now_iso(),
    }
    if defense_buff is not None:
        out["defense_buff"] = int(defense_buff)
    elif "defense_buff" in opponent:
        out["defense_buff"] = opponent.get("defense_buff")
    for key in ("power_max", "power_max_by_race"):
        if key in opponent:
            out[key] = opponent[key]
    for key in ("message_kind", "protocol_verified", "protocol_note"):
        if key in opponent:
            out[key] = opponent[key]
    return out


def _defend_entries(value, depth=0):
    """递归找出「守阵条目」：有 formation+pets（arena 归一形态）或 cf+cl/records。"""
    if depth > 5:
        return
    if isinstance(value, dict):
        if "formation" in value and "pets" in value:
            yield value
            return
        if isinstance(value.get("cf"), dict) and ("cl" in value or "records" in value):
            yield value
            return
        for child in value.values():
            for item in _defend_entries(child, depth + 1):
                yield item
    elif isinstance(value, list):
        for child in value:
            for item in _defend_entries(child, depth + 1):
                yield item


def defender_from_entry(entry, source="explicit-json", defense_buff=None):
    """守阵条目（arena 形态或消息形态）→ 归一后的守阵 dict。"""
    if isinstance(entry, dict) and "formation" in entry and "pets" in entry:
        from aoqi_sim import arena

        message = arena.opponent_of(entry)
        return normalize_defender(message, source=source, defense_buff=defense_buff)
    return normalize_defender(entry, source=source, defense_buff=defense_buff)


class DefenderPool(object):
    """会话内的对手守阵池：按 uid 与玩家名双重索引，保留最新一条。

    match() 只做**确定性**匹配：uid（战报里没有，但 live 侧可能先给）优先，其次玩家名
    **精确**相等；同名多 uid 时判为歧义、不外配（宁可缺项，也不配错人）。
    """

    def __init__(self):
        self.by_uid = {}
        self.by_name = {}
        self.added = 0
        self.warnings = []

    def add(self, defender, source=None):
        """登记一条守阵；返回归一后的 dict（非法入参抛 ValueError）。"""
        entry = dict(defender)
        if source:
            entry["source"] = source
        uid = _as_int(entry.get("uid"))
        name = _text(entry.get("name"))
        if uid is None and not name:
            raise ValueError("守阵既没有 uid 也没有玩家名，无法索引")
        if uid is not None:
            self.by_uid[int(uid)] = entry
        if name:
            bucket = self.by_name.setdefault(name, {})
            bucket[uid if uid is not None else name] = entry
        self.added += 1
        return entry

    def __len__(self):
        return len(self.by_uid) or len(self.by_name)

    def names(self):
        """池里的玩家名（排序）。"""
        return sorted(self.by_name)

    def match(self, opponent):
        """对手信息 → (守阵, 命中方式, 说明)；匹配不到返回 (None, "none", 原因)。"""
        opponent = opponent or {}
        uid = _as_int(opponent.get("uid"))
        if uid is not None and int(uid) in self.by_uid:
            return self.by_uid[int(uid)], "uid", None
        name = _text(opponent.get("player_name")) or _text(opponent.get("name"))
        if not name:
            return None, "none", "战报里没有可用的对手玩家名，无法配对守阵"
        bucket = self.by_name.get(name) or {}
        if len(bucket) == 1:
            return list(bucket.values())[0], "name", None
        if len(bucket) > 1:
            uids = sorted(str(key) for key in bucket if isinstance(key, int))
            return None, "none", ("玩家名 %r 对应 %d 个不同 uid（%s），判为歧义、不外配守阵"
                                  % (name, len(bucket), "、".join(uids) or "未知"))
        return None, "none", ("守阵池里没有玩家 %r（需要先查看该玩家守阵，或补 --defender-json）"
                              % name)


def load_capture_defenders(capture_dir, log=None):
    """从 capture/（arena_rank 的产出）建守阵池；目录不存在时返回空池 + 警告。"""
    pool = DefenderPool()
    if not capture_dir:
        return pool
    if not os.path.isdir(capture_dir):
        pool.warnings.append("守阵兜底目录不存在，跳过：%s" % capture_dir)
        return pool
    try:
        from aoqi_sim import arena
    except Exception as exc:                       # noqa: BLE001 - 模块不可用只降级
        pool.warnings.append("arena 模块不可用，跳过 capture 守阵兜底：%s" % exc)
        return pool
    try:
        data = arena.load(capture_dir)
    except Exception as exc:                       # noqa: BLE001 - 采集文件坏不拖垮导入
        pool.warnings.append("读取 %s 失败（跳过守阵兜底）：%s" % (capture_dir, exc))
        return pool
    for warning in data.get("warnings") or []:
        pool.warnings.append("capture：%s" % warning)
    skipped = 0
    for task in data.get("tasks") or []:
        key = task.get("key")
        for defend in task.get("defends") or []:
            try:
                message = arena.opponent_of(defend)
                source = "capture:%s" % key
                pool.add(normalize_defender(message, source=source), source=source)
            except Exception:                      # noqa: BLE001 - 单条坏数据只跳过
                skipped += 1
    if skipped and log:
        log("    守阵兜底：%d 条 capture 守阵无法归一，已跳过" % skipped)
    return pool


def load_defender_json(path, defense_buff=None, log=None):
    """--defender-json → 守阵池。支持单条守阵、列表、arena-merged / rank-data 结构。"""
    pool = DefenderPool()
    payload = _read_json(path)
    total = 0
    failed = 0
    for entry in _defend_entries(payload):
        total += 1
        try:
            defender = defender_from_entry(entry, source="explicit-json", defense_buff=defense_buff)
            pool.add(defender, source="explicit-json")
        except Exception as exc:                   # noqa: BLE001 - 单条坏数据只跳过
            failed += 1
            if log:
                log("    --defender-json：第 %d 条守阵无法归一，已跳过（%s）" % (total, exc))
    if total == 0:
        pool.warnings.append("--defender-json 里没有找到任何守阵条目：%s" % path)
    elif failed and log:
        log("    --defender-json：%d/%d 条守阵无法归一" % (failed, total))
    return pool


# ---------------------------------------------------------------- 场景 / 胜负
def scene_from_command(command):
    """命令族 → 场景：16_6_* = 排位赛，16_24_* = 竞技场（经典/传奇命令族区分不了）。"""
    cmd = _text(command)
    if cmd.startswith("16_6"):
        return "rank"
    if cmd.startswith("16_24"):
        return "arena"
    return None


def resolve_scene(explicit, command, arena_info=None):
    """场景判定 → (scene, scene_source, scene_confidence, scene_note)。

    优先级：显式 --scene（explicit）> 命令族（command）> 判不出（None）。
    **绝不会**把「判不出」悄悄写成 arena：只有命令族是 16_24_* 时才记 arena，
    并在 note 里写明「经典/传奇由命令行族区分不了」。
    """
    if explicit and explicit != "auto":
        if explicit not in CALIBRATION_SCENES:
            raise ExportError("--scene 只能是 %s 或 auto：%r"
                              % ("、".join(CALIBRATION_SCENES), explicit), EXIT_INVALID)
        return explicit, "explicit", "explicit", "用户显式指定 --scene %s" % explicit
    guess = scene_from_command(command)
    if guess == "rank":
        return "rank", "command", "high", "命令 %s 属于排位赛（16_6_*）" % command
    if guess == "arena":
        zone = _arena_zone_clue(arena_info)
        note = "命令 %s 属于竞技场（16_24_*）；经典/传奇由命令行族区分不了" % command
        if zone is not None:
            note += "，已记录 16_24_A 战区线索 %r（未据此判定经典/传奇，避免臆测）" % (zone,)
        elif not arena_info:
            note += "，本次没收 16_24_A 战区线索"
        return "arena", "command", "medium", note
    if command:
        return None, "unknown", "unknown", "命令 %r 不在已知的竞技场/排位命令族里，判不出 scene" % command
    return None, "unknown", "unknown", "输入里没有命令号（例如 Air 面板导出的回放文件），判不出 scene"


def _arena_zone_clue(arena_info):
    """从 16_24_A 里取「战区/模式」原始线索值（只记录，不解释语义）。"""
    if not isinstance(arena_info, dict):
        return None
    for key in ("curz", "zone", "z", "field"):
        if key in arena_info:
            return {key: arena_info.get(key)}
    return None


def arena_info_subset(message):
    """16_24_A → 标量线索子集（丢掉 p 这类大结构），只用于记录、不参与判定。"""
    if not isinstance(message, dict):
        return {}
    out = {}
    for key, value in message.items():
        if key in ("p", "_cmd"):
            continue
        if isinstance(value, (int, float, str, bool)) or value is None:
            out[key] = value
    return out


def winner_from_report(reported, own_team_id):
    """战报胜负 → (actual_winner, source)；判不出返回 (None, 原因)。

    win 是**获胜队伍号**（真实样本 output/11-17-manual/11-25-13-22.json：ownTeamIds=[0]、
    win=1，队 0 全灭 —— 见 docs/research/2026-11-25-战报11-25-13-22剖析.md §0）。
    actual_winner 一律换算成 0=我方胜 / 1=敌方胜（pvp_calibration 的口径）。
    """
    if reported is None:
        return None, "战报没有 win 字段"
    if isinstance(reported, bool):
        return None, ("win 是布尔值 %r：无法区分「获胜队伍号」与「我方是否获胜」，按未判定处理"
                      % (reported,))
    number = _as_int(reported)
    if number is None:
        return None, "win 不是整数：%r" % (reported,)
    if number not in (0, 1):
        return None, "win=%r 不是 0/1，按未判定处理" % (reported,)
    if own_team_id is None:
        return None, "判不出我方队伍号（ownTeamIds 缺失且昵称对不上队伍）"
    return (0 if number == int(own_team_id) else 1), "win_team_id"


def _team_players(raw):
    """战报 or.team[] → [{team_id, names: [...], players: [...]}]。"""
    teams = []
    initial = raw.get("or") if isinstance(raw, dict) else None
    if not isinstance(initial, dict):
        return teams
    for index, team in enumerate(initial.get("team") or []):
        if not isinstance(team, dict):
            continue
        team_id = _as_int(team.get("id"))
        if team_id is None:
            team_id = index
        names = []
        players = []
        for player in team.get("players") or []:
            if not isinstance(player, dict):
                continue
            players.append(player)
            name = _text(player.get("name")) or _text(player.get("nn"))
            if name and name not in names:
                names.append(name)
        teams.append({"team_id": team_id, "names": names, "players": players})
    return teams


def resolve_own_team(raw, own_team_ids=None):
    """我方队伍号 → (own_team_id, source, note)。

    顺序：ownTeamIds（Air 面板导出文件显式带）> 导出者昵称 nn 与某队玩家名**唯一**相等。
    两处都没有/不唯一时返回 None 并说明原因（绝不按「通常队 0 是我方」瞎猜）。
    """
    ids = []
    for value in own_team_ids or []:
        number = _as_int(value)
        if number is not None and number not in ids:
            ids.append(number)
    if ids:
        if len(ids) > 1:
            return ids[0], "ownTeamIds", "ownTeamIds 里有多项（%r），取第一项 %d" % (ids, ids[0])
        return ids[0], "ownTeamIds", None
    nickname = _text(raw.get("nn")) if isinstance(raw, dict) else ""
    if not nickname:
        return None, "none", "既没有 ownTeamIds 也没有导出者昵称 nn，判不出我方队伍号"
    matched = [team["team_id"] for team in _team_players(raw) if nickname in team["names"]]
    if len(matched) == 1:
        return matched[0], "exporter_nickname", ("按导出者昵称 %r 唯一匹配到队伍 %d"
                                                 % (nickname, matched[0]))
    if not matched:
        return None, "none", "导出者昵称 %r 不在任何队伍的玩家名里，判不出我方队伍号" % nickname
    return None, "none", "导出者昵称 %r 同时出现在多支队伍里，判不出我方队伍号" % nickname


# ---------------------------------------------------------------- 我方阵型码
def slot_from_xy(x, y):
    """战报坐标 → 格子编号（与 aoqi_sim.inputs.slot_from_xy 同一口径：n = y*3 + x）。"""
    number_x, number_y = _as_int(x), _as_int(y)
    if number_x is None or number_y is None:
        return None
    if not (0 <= number_x <= 2 and 0 <= number_y <= 2):
        return None
    return number_y * 3 + number_x


def attacker_summary(battle, own_team_id):
    """战报里我方上阵精灵 → attacker_summary（缺阵型码时人工补码的原料）。"""
    fighters = []
    for fighter in battle.get("fighters") or []:
        if not isinstance(fighter, dict):
            continue
        if own_team_id is not None and _as_int(fighter.get("team_id")) != int(own_team_id):
            continue
        position = fighter.get("position") or {}
        fighters.append({
            "fighter_id": _as_int(fighter.get("fighter_id")),
            "race_id": _as_int(fighter.get("race_id")),
            "name": _text(fighter.get("name")),
            "slot": slot_from_xy(position.get("x"), position.get("y")),
            "cell": {"x": _as_int(position.get("x")), "y": _as_int(position.get("y"))},
            "identity_flags": fighter.get("identity_flags") or {},
            "hp": fighter.get("hp"), "max_hp": fighter.get("max_hp"),
            "vigour": fighter.get("vigour"),
        })
    fighters = fighters[:MAX_FIGHTERS]
    player = {}
    for team in _team_players(battle.get("raw") or {}):
        if own_team_id is None or team["team_id"] != int(own_team_id):
            continue
        if team["players"]:
            player = team["players"][0]
    return {
        "team_id": None if own_team_id is None else int(own_team_id),
        "player_name": _text(player.get("name")) or _text(player.get("nn")),
        "hero_skill": _as_int(player.get("hs")),
        "formation_id": _as_int(player.get("fm")),
        "fighter_count": len(fighters),
        "fighters": fighters,
        "note": ("这是从战报提取的原始上阵信息（格子按 n = y*3 + x），不能直接当阵型码使用；"
                 "缺阵型 id / 阵型加成 / 通灵技 / 元素技 / 契约关系时绝不拼码。"),
    }


def _roster_formation(roster_path):
    """读背包 JSON 里的 formation（roster_main 抓到的我方阵型，含完整 code/decoded）。"""
    if not roster_path or not os.path.isfile(roster_path):
        return None, None
    try:
        data = _read_json(roster_path)
    except ExportError:
        return None, None
    if not isinstance(data, dict):
        return None, None
    formation = data.get("formation")
    if not isinstance(formation, dict):
        return None, "背包 JSON 存在但没有 formation（roster_main 未带阵型代码抓包）"
    return formation, None


def _formation_slot_races(decoded):
    """formation_code.decode() 结果 → {格子: 种族}（只看顶层 ps，被 a 引用的条目除外）。"""
    if not isinstance(decoded, dict):
        return {}
    entries = [entry for entry in (decoded.get("ps") or []) if isinstance(entry, dict)]
    linked = set()
    for entry in entries:
        link = entry.get("a")
        if isinstance(link, dict) and _as_int(link.get("p")) is not None:
            linked.add((_as_int(link.get("p")), _as_int(link.get("r"))))
    out = {}
    for entry in entries:
        slot = _as_int(entry.get("p"))
        race = _as_int(entry.get("r"))
        if slot is None or race is None:
            continue
        if (slot, race) in linked:
            continue
        out[slot] = race
    return out


def _battle_slot_races(summary):
    """attacker_summary → ({格子: 种族}, 问题列表)；同格多单位时判为歧义。"""
    slots = {}
    problems = []
    for fighter in summary.get("fighters") or []:
        slot = fighter.get("slot")
        race = fighter.get("race_id")
        if slot is None:
            problems.append("单位 %s 缺少可用坐标（x/y），无法定位格子" % fighter.get("fighter_id"))
            continue
        if race is None or race <= 0:
            problems.append("单位 %s 缺少 raceId，无法写进 ps" % fighter.get("fighter_id"))
            continue
        if slot in slots:
            if slots[slot] != race:
                problems.append("格子 %d 上有多个种族（%d 与 %d，通常是同格的神使/附属），"
                                "无法无歧义还原 ps" % (slot, slots[slot], race))
            continue
        slots[slot] = race
    return slots, problems


def formation_self_check(code, decoded):
    """阵型码自检：decode ↔ encode 往返 + 官方对象/官方代码（to_game → game_encode → game_parse）。

    存进样本的是**内部格式**（formation_code.decode 能解的 AQ…LEGEND，pvp_calibration 就用它
    校验）；官方格式只用来证明「这个阵型游戏也认」，不作为样本字段。
    """
    out = {"decode_ok": True, "encode_round_trip": None, "game_parse_ok": None}
    try:
        out["encode_round_trip"] = (formation_code.encode(decoded) == code.strip())
    except Exception as exc:                       # noqa: BLE001 - 自检失败只记录
        out["encode_error"] = "%s：%s" % (type(exc).__name__, exc)
    try:
        obj, _warnings = formation_code.to_game(decoded)
        game_code = formation_code.game_encode(obj)
        parsed = formation_code.game_parse(game_code)
        out["game_parse_ok"] = bool(parsed.get("ok"))
        out["game_parse_errors"] = list(parsed.get("errors") or [])[:5]
    except Exception as exc:                       # noqa: BLE001 - 自检失败只记录
        out["game_parse_error"] = "%s：%s" % (type(exc).__name__, exc)
    return out


def resolve_attacker_code(explicit_code, battle, own_team_id, roster_path):
    """我方进攻阵型码 → (code, source, self_check, note, summary)。

    优先级与边界（**绝不编造**）：

    1. 显式 --code：必须能被 formation_code.decode 解出，否则是参数错误；
    2. 背包 JSON 里 formation.code/decoded（roster_main 抓到的我方阵型）—— 只有它与本场战报
       的**格子→种族**逐格相同、且英雄技一致时才采信：等价于「本场用的就是这套阵型」；
    3. 都不满足 → None，原因逐条写进 note（缺通灵技/元素技/阵型加成/契约关系、同格多单位、
       缺坐标…），并把战报里的上阵信息留在 attacker_summary 供人工补码。
    """
    summary = attacker_summary(battle, own_team_id)
    if explicit_code:
        code = explicit_code.strip()
        try:
            decoded = formation_code.decode(code)
        except Exception as exc:                   # noqa: BLE001 - 统一成参数错误
            raise ExportError("--code 不是合法阵型代码（%s）：%s"
                              % (type(exc).__name__, exc), EXIT_INVALID)
        return code, "explicit", formation_self_check(code, decoded), None, summary

    formation, missing_reason = _roster_formation(roster_path)
    if formation is None:
        return None, "none", None, (
            "没有 --code，且%s；战报本身缺少阵型 id / 加成 / 通灵技 / 元素技 / 契约关系，"
            "无法无歧义还原阵型码" % (missing_reason or "背包里没有可用的 formation")), summary
    code = _text(formation.get("code"))
    decoded = formation.get("decoded")
    if not code or not isinstance(decoded, dict):
        return None, "none", None, "背包 formation 没有完整的 code/decoded，无法采信", summary
    if not code.startswith("AQ") or not code.endswith("LEGEND"):
        return None, "none", None, ("背包 formation.code 不是 AQ…LEGEND 格式：%r"
                                    % (code[:24],)), summary
    try:
        decoded_again = formation_code.decode(code)
    except Exception as exc:                       # noqa: BLE001
        return None, "none", None, ("背包 formation.code 无法解码（%s：%s）"
                                    % (type(exc).__name__, exc)), summary
    roster_slots = _formation_slot_races(decoded_again)
    battle_slots, problems = _battle_slot_races(summary)
    if problems:
        return None, "none", None, "战报侧上阵信息不够无歧义：" + "；".join(problems[:4]), summary
    if not battle_slots:
        return None, "none", None, "战报里没有可用的我方上阵单位，无法核对阵型", summary
    if roster_slots != battle_slots:
        diff = []
        for slot in sorted(set(roster_slots) | set(battle_slots)):
            left, right = roster_slots.get(slot), battle_slots.get(slot)
            if left != right:
                diff.append("%d 号格 背包=%r 战报=%r" % (slot, left, right))
        return None, "none", None, (
            "背包阵型与本场战报的格子→种族不一致（%s），本场用的不是这套阵型，不采信背包代码"
            % "；".join(diff[:4])), summary
    hero_roster = None
    combo = decoded_again.get("sc")
    if isinstance(combo, dict):
        head = combo.get("h")
        if isinstance(head, dict):
            hero_roster = _as_int(head.get("i"))
    hero_battle = _as_int(summary.get("hero_skill"))
    if hero_roster is not None and hero_battle is not None and hero_roster != hero_battle:
        return None, "none", None, ("背包阵型英雄技 %d 与本场战报英雄技 %d 不一致，不采信背包代码"
                                    % (hero_roster, hero_battle)), summary
    check = formation_self_check(code, decoded_again)
    return code, "roster_formation", check, (
        "背包 formation 与本场战报逐格一致（英雄技 %r），采信该代码" % (hero_battle,)), summary


# ---------------------------------------------------------------- 记录组装
class Options(object):
    """一次导入 / 采集的公共参数（命令行与库调用共用）。"""

    def __init__(self, out_dir=DEFAULT_OUT_DIR, capture_dir=DEFAULT_CAPTURE_DIR,
                 use_capture_fallback=True, roster_path=DEFAULT_ROSTER, code=None,
                 scene="auto", defense_buff=None, tags=None, sync_calibration=False,
                 calibration_dir=DEFAULT_CALIBRATION_DIR, defender_json=None):
        self.out_dir = out_dir
        self.capture_dir = capture_dir
        self.use_capture_fallback = bool(use_capture_fallback)
        self.roster_path = roster_path
        self.code = code
        self.scene = scene or "auto"
        self.defense_buff = defense_buff
        self.tags = list(tags or [])
        self.sync_calibration = bool(sync_calibration)
        self.calibration_dir = calibration_dir
        self.defender_json = defender_json

    def roster_abspath(self):
        """背包 JSON 的绝对路径；文件不存在时 None（不把不存在的路径写进样本）。"""
        if self.roster_path and os.path.isfile(self.roster_path):
            return os.path.abspath(self.roster_path)
        return None

    def battle_dir(self, record_key):
        return os.path.join(os.path.abspath(self.out_dir), "battles", record_key)

    def inspection_abspath(self, record_key):
        return os.path.join(self.battle_dir(record_key), "battle-inspection.json")


def record_key_of(battle, raw):
    """战报 → (record_key, battle_id)。bi 缺失时退回内容指纹（仍然可去重）。"""
    battle_id = _as_int((battle or {}).get("battle_id"))
    if battle_id is not None:
        return RECORD_KEY_BI_PREFIX + str(battle_id), battle_id
    return RECORD_KEY_FP_PREFIX + _fingerprint(raw), None


def _opponent_of(battle, own_team_id):
    """战报里的敌方信息 → {team_id, player_name, player_names}（战报没有敌方 uid）。"""
    names = []
    team_id = None
    for team in _team_players((battle or {}).get("raw") or {}):
        if own_team_id is not None and team["team_id"] == int(own_team_id):
            continue
        if team_id is None:
            team_id = team["team_id"]
        for name in team["names"]:
            if name not in names:
                names.append(name)
    return {"team_id": team_id, "player_name": names[0] if names else "",
            "player_names": names, "uid": None}


def _defender_summary(defender):
    """守阵 → 记录里的摘要（不复制整份养成记录，避免 record.json 变大）。"""
    if not isinstance(defender, dict):
        return None
    records = defender.get("records")
    formation = defender.get("cf") if isinstance(defender.get("cf"), dict) else {}
    return {
        "uid": _as_int(defender.get("uid")),
        "name": _text(defender.get("name")),
        "records": len(records) if isinstance(records, dict) else 0,
        "formation_ps": formation.get("ps"),
        "formation_id": _as_int(formation.get("id")),
        "hero_skill": _as_int(formation.get("hs")),
        "defense_buff": defender.get("defense_buff"),
        "source": defender.get("source"),
        "captured_at": defender.get("captured_at"),
        "protocol_verified": defender.get("protocol_verified"),
    }


def _defender_for_sample(defender):
    """守阵 → 校准样本里的 defender（只留 pvp_calibration 认的字段）。"""
    if not isinstance(defender, dict):
        return None
    out = {"uid": _as_int(defender.get("uid")), "name": _text(defender.get("name")),
           "cf": defender.get("cf") if isinstance(defender.get("cf"), dict) else {},
           "records": {}}
    records = defender.get("records")
    if isinstance(records, dict):
        for key, value in records.items():
            instance = _as_int(key)
            if instance is not None:
                out["records"][instance] = value
    if "defense_buff" in defender:
        # 排位才有防御之力；竞技场守阵不写这个键（不虚构）
        out["defense_buff"] = defender.get("defense_buff")
    return out


def sample_of(record, defender):
    """基准记录 + 守阵 → 符合 aoqi_sim.pvp_calibration SCHEMA v1 的样本。"""
    sample = {
        "scene": record.get("scene"),
        "attacker_formation_code": record.get("attacker_formation_code"),
        "actual_winner": record.get("actual_winner"),
        "defender": _defender_for_sample(defender),
        "real_battle_path": record.get("real_battle_path"),
        "recorded_at": record.get("created_at") or _now_iso(),
        "tags": list(record.get("tags") or []),
    }
    roster = record.get("attacker_roster_path")
    if roster:
        sample["attacker_roster_path"] = roster
    notes = ["air_pvp_export：record_key=%s" % record.get("record_key"),
             "来源=%s" % ((record.get("source_info") or {}).get("kind") or "unknown")]
    if record.get("scene_source"):
        notes.append("scene_source=%s" % record["scene_source"])
    if record.get("scene_confidence"):
        notes.append("scene_confidence=%s" % record["scene_confidence"])
    notes.extend(record.get("notes") or [])
    sample["notes"] = "；".join(item for item in notes if item)
    return sample


def _sample_preview(record, defender):
    """记录里的样本预览：只给关键字段 + 守阵摘要（完整守阵在 defender.json）。"""
    summary = _defender_summary(defender)
    return {
        "scene": record.get("scene"),
        "attacker_formation_code": record.get("attacker_formation_code"),
        "actual_winner": record.get("actual_winner"),
        "defender": summary,
        "real_battle_path": record.get("real_battle_path"),
        "attacker_roster_path": record.get("attacker_roster_path"),
        "recorded_at": record.get("created_at"),
        "tags": list(record.get("tags") or []),
        "note": "预览里的 defender 只是摘要；完整守阵在 defender.json，同步时由 sync-calibration 展开",
    }


def finalize_record(record, defender):
    """按当前字段重算 missing_fields / calibration_ready / 样本预览（合并后也要调用）。"""
    record["defender_summary"] = _defender_summary(defender) if defender else record.get(
        "defender_summary")
    missing = []
    notes = []
    if record.get("scene") is None:
        missing.append("scene")
    if record.get("actual_winner") is None:
        missing.append("actual_winner")
    if not record.get("defender_summary"):
        missing.append("defender")
    if record.get("attacker_formation_code") is None:
        missing.append("attacker_formation_code")
    reasons = dict(record.get("missing_reasons") or {})
    for field in list(reasons):
        if field not in missing:                   # 已经补上的字段不留旧原因
            reasons.pop(field, None)
    for field in missing:
        if not reasons.get(field):
            reasons[field] = "缺少该字段（没有可用的来源）"
        notes.append("%s：%s" % (MISSING_LABELS.get(field, field), reasons[field]))
    record["missing_reasons"] = reasons
    record["missing_fields"] = missing
    record["missing_notes"] = notes
    record["calibration_ready"] = not missing
    record["calibration_sample_status"] = "ready" if not missing else "blocked"
    record["calibration_sample_preview"] = _sample_preview(record, defender) if defender else None
    return record


def build_record(battle, source, options, pool, arena_info=None):
    """单场战报 → (record, inspection_payload, defender)。

    记录**永远**完整生成：缺守阵 / 缺阵型码 / 判不出场景只降级成 calibration_ready=False
    与 missing_fields，不丢数据、不伪造字段。
    """
    source = source or {}
    battle = battle or {}
    raw = battle.get("raw") if isinstance(battle.get("raw"), dict) else {}
    record_key, battle_id = record_key_of(battle, raw)
    command = source.get("command") or battle.get("command")
    own_team_id, own_source, own_note = resolve_own_team(raw, source.get("own_team_ids"))
    reported = raw.get("win")
    winner, winner_note = winner_from_report(reported, own_team_id)
    scene, scene_source, scene_conf, scene_note = resolve_scene(
        options.scene, command, arena_info)
    opponent = _opponent_of(battle, own_team_id)
    defender, defender_how, defender_note = (None, "none", "没有守阵池")
    if pool is not None:
        defender, defender_how, defender_note = pool.match(opponent)
    code, code_source, code_check, code_note, summary = resolve_attacker_code(
        options.code, battle, own_team_id, options.roster_path)
    now = _now_iso()
    created = source.get("time_ms")
    source_info = {
        "kind": source.get("kind") or "unknown",
        "path": source.get("path"),
        "command": command,
        "time_ms": _as_int(created),
        "reported_time": _iso_from_ms(created),
        "imported_at": now,
        "protocol_verified": command in BATTLE_COMMANDS_VERIFIED if command else False,
        "protocol_note": ("该命令在 capture/ 或 output/ 里有真实样本" if command in BATTLE_COMMANDS_VERIFIED
                          else "该命令没有实机样本，形状待实机抓包复验"),
    }
    if source.get("note"):
        source_info["note"] = source["note"]
    missing_reasons = {}
    if scene is None:
        missing_reasons["scene"] = scene_note
    if winner is None:
        missing_reasons["actual_winner"] = winner_note
    if defender is None:
        missing_reasons["defender"] = defender_note
    if code is None:
        missing_reasons["attacker_formation_code"] = code_note
    notes = []
    if scene_note:
        notes.append("scene：%s" % scene_note)
    if own_note:
        notes.append("我方队伍号：%s" % own_note)
    if defender_note:
        notes.append("守阵配对：%s" % defender_note)
    record = {
        "schema_version": SCHEMA_VERSION,
        "kind": RECORD_KIND,
        "record_key": record_key,
        "battle_id": battle_id,
        "battle_id_source": "bi" if battle_id is not None else "fingerprint",
        "created_at": now,
        "updated_at": now,
        "update_count": 0,
        "sources": [source_info],
        "source_info": source_info,
        "scene": scene,
        "scene_source": scene_source,
        "scene_confidence": scene_conf,
        "scene_note": scene_note,
        "winner": winner,
        "actual_winner": winner,
        "winner_source": "win_team_id" if winner is not None else "unresolved",
        "reported_winner": reported,
        "own_team_id": own_team_id,
        "own_team_source": own_source,
        "opponent": dict(opponent, matched=defender is not None, match=defender_how),
        "defender_source": (defender.get("source") if defender else "none"),
        "defender_path": "defender.json" if defender else None,
        "defender_summary": _defender_summary(defender),
        "attacker_formation_code": code,
        "attacker_formation_source": code_source,
        "attacker_formation_self_check": code_check,
        "attacker_formation_note": code_note,
        "attacker_summary": summary,
        "attacker_roster_path": options.roster_abspath(),
        "real_battle_path": options.inspection_abspath(record_key),
        "battle_inspection_path": "battle-inspection.json",
        "battle_summary": {
            "command": command,
            "fighters": len(battle.get("fighters") or []),
            "actions": len(battle.get("actions") or []),
            "action_counts": battle.get("action_counts") or {},
            "team_speeds": battle.get("team_speeds") or [],
            "protocol_status": battle.get("protocol_status"),
            "reported_winner": reported,
            "pve": raw.get("pve"),
        },
        "protocol_status": battle.get("protocol_status"),
        "pve": raw.get("pve"),
        "tags": ["air-pvp-export"] + list(options.tags),
        "notes": notes,
        "missing_reasons": missing_reasons,
        "warnings": (battle.get("diagnostics") or [])[:20],
        "calibration_sync": None,
    }
    finalize_record(record, defender)
    inspection = inspection_payload(battle, record, source)
    return record, inspection, defender


def inspection_payload(battle, record, source):
    """battle_report 的规范化结果 + 顶层 actions（real_battle_path 契约要求）。"""
    payload = {
        "schema_version": SCHEMA_VERSION,
        "kind": INSPECTION_KIND,
        "status": "found",
        "battles": [battle],
        "actions": battle.get("actions") or [],
        "warnings": list(battle.get("diagnostics") or []),
        "record_key": record.get("record_key"),
        "battle_id": record.get("battle_id"),
        "source": (source or {}).get("path"),
        "command": (source or {}).get("command"),
        "judgment_dimensions": battle.get("judgment_dimensions") or {},
        "skill_execute_source": battle.get("skill_execute_source"),
        "note": ("battles[0] 是 battle_report.inspect_messages 的规范化结果（from-report "
                 "--inspection 可直接用）；顶层 actions 与 battles[0].actions 逐字相同，"
                 "是 aoqi_sim.pvp_calibration 的 real_battle_path 契约要求的形状。"),
    }
    return payload


# ---------------------------------------------------------------- 基准目录存储
def _index_entry(record):
    """记录 → index.json 里的摘要（只放查索引要用的字段）。"""
    source_info = record.get("source_info") or {}
    battle = record.get("battle_summary") or {}
    opponent = record.get("opponent") or {}
    return {
        "record_key": record.get("record_key"),
        "battle_id": record.get("battle_id"),
        "scene": record.get("scene"),
        "scene_source": record.get("scene_source"),
        "scene_confidence": record.get("scene_confidence"),
        "winner": record.get("winner"),
        "own_team_id": record.get("own_team_id"),
        "opponent": {"uid": opponent.get("uid"), "name": opponent.get("name"),
                     "player_name": opponent.get("player_name"),
                     "matched": bool(opponent.get("matched"))},
        "defender_source": record.get("defender_source"),
        "attacker_formation_code_present": record.get("attacker_formation_code") is not None,
        "calibration_ready": bool(record.get("calibration_ready")),
        "missing_fields": list(record.get("missing_fields") or []),
        "source_kind": source_info.get("kind") or "unknown",
        "source_path": source_info.get("path"),
        "command": source_info.get("command"),
        "tags": list(record.get("tags") or []),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "fighters": battle.get("fighters"),
        "actions": battle.get("actions"),
        "pve": record.get("pve"),
    }


def _stats(rows):
    """统计（records 与 index entries 都能吃：字段名兼容）。"""
    total = len(rows)
    by_scene = dict((key, 0) for key in ("arena", "legend", "rank", "unknown"))
    ready = 0
    missing = {}
    by_source = {}
    by_confidence = {}
    for row in rows:
        scene = row.get("scene")
        by_scene[scene if scene in CALIBRATION_SCENES else "unknown"] += 1
        if row.get("calibration_ready"):
            ready += 1
        for field in row.get("missing_fields") or []:
            missing[field] = missing.get(field, 0) + 1
        kind = row.get("source_kind") or (row.get("source_info") or {}).get("kind") or "unknown"
        by_source[kind] = by_source.get(kind, 0) + 1
        confidence = row.get("scene_confidence") or "unknown"
        by_confidence[confidence] = by_confidence.get(confidence, 0) + 1
    return {"total": total, "by_scene": by_scene, "calibration_ready": ready,
            "calibration_blocked": total - ready, "missing": missing,
            "by_source": by_source, "by_scene_confidence": by_confidence}


class BenchmarkStore(object):
    """基准目录读写：index.json + battles/<record_key>/{record,inspection,defender}.json。

    写入全部原子（.tmp → os.replace）；同一 record_key 再次导入时：
    - 没有任何新信息 → "duplicate"（不覆盖、不报错）；
    - 补到了原来缺的字段（守阵 / 阵型码 / 场景 / 胜负）→ "updated"（合并，保留 created_at）。
    """

    def __init__(self, root=DEFAULT_OUT_DIR):
        self.root = pathlib.Path(root)

    @property
    def index_path(self):
        return self.root / "index.json"

    @property
    def battles_dir(self):
        return self.root / "battles"

    def battle_dir(self, record_key):
        return self.battles_dir / record_key

    def record_path(self, record_key):
        return self.battle_dir(record_key) / "record.json"

    def inspection_path(self, record_key):
        return self.battle_dir(record_key) / "battle-inspection.json"

    def defender_path(self, record_key):
        return self.battle_dir(record_key) / "defender.json"

    def ensure(self):
        """建目录（只在真正要写的时候调用）。"""
        self.battles_dir.mkdir(parents=True, exist_ok=True)
        return self

    # —— 读 ——
    def load_index(self):
        if not self.index_path.is_file():
            return {"schema_version": SCHEMA_VERSION, "kind": INDEX_KIND, "updated_at": None,
                    "stats": _stats([]), "entries": {}}
        try:
            data = _read_json(self.index_path)
        except ExportError:
            return {"schema_version": SCHEMA_VERSION, "kind": INDEX_KIND, "updated_at": None,
                    "stats": _stats([]), "entries": {}}
        if not isinstance(data, dict):
            return {"schema_version": SCHEMA_VERSION, "kind": INDEX_KIND, "updated_at": None,
                    "stats": _stats([]), "entries": {}}
        if not isinstance(data.get("entries"), dict):
            data["entries"] = {}
        return data

    def read_record(self, record_key):
        path = self.record_path(record_key)
        if not path.is_file():
            return None
        try:
            data = _read_json(path)
        except ExportError:
            return None
        return data if isinstance(data, dict) else None

    def read_defender(self, record_key):
        path = self.defender_path(record_key)
        if not path.is_file():
            return None
        try:
            data = _read_json(path)
        except ExportError:
            return None
        return data if isinstance(data, dict) else None

    def read_inspection(self, record_key):
        path = self.inspection_path(record_key)
        if not path.is_file():
            return None
        try:
            data = _read_json(path)
        except ExportError:
            return None
        return data if isinstance(data, dict) else None

    def list_keys(self):
        """battles/ 下的 record_key（按名字排序）。"""
        if not self.battles_dir.is_dir():
            return []
        keys = []
        for name in sorted(os.listdir(str(self.battles_dir))):
            if (self.battles_dir / name / "record.json").is_file():
                keys.append(name)
        return keys

    def list_records(self):
        """全部 record.json（读不出来的跳过），按 (created_at, record_key) 排序。"""
        records = []
        for key in self.list_keys():
            record = self.read_record(key)
            if record is not None:
                records.append(record)
        records.sort(key=lambda item: (str(item.get("created_at") or ""),
                                       str(item.get("record_key") or "")))
        return records

    # —— 写 ——
    def _write_record(self, record):
        return _atomic_write_json(self.record_path(record["record_key"]), record)

    def _write_inspection(self, record_key, inspection):
        return _atomic_write_json(self.inspection_path(record_key), inspection)

    def _write_defender(self, record_key, defender):
        return _atomic_write_json(self.defender_path(record_key), defender)

    def update_index(self, record):
        """把一条记录写进索引并重算统计（原子写）。"""
        index = self.load_index()
        entries = index.get("entries") or {}
        entries[record["record_key"]] = _index_entry(record)
        index.update({"schema_version": SCHEMA_VERSION, "kind": INDEX_KIND,
                      "updated_at": _now_iso(), "stats": _stats(list(entries.values())),
                      "entries": entries})
        _atomic_write_json(self.index_path, index)
        return index

    def write(self, record, inspection, defender):
        """把一条记录的三份文件落盘并更新索引。"""
        self.ensure()
        key = record["record_key"]
        defender = defender or None
        if defender is None:
            # 之前配对到过守阵、这次没有（例如先收战报再单独补数据）→ 保留旧守阵文件
            defender = self.read_defender(key)
        if defender is None and self.defender_path(key).is_file():
            try:
                os.remove(str(self.defender_path(key)))
            except OSError:
                pass
        if defender is not None:
            self._write_defender(key, defender)
        if inspection is not None:
            self._write_inspection(key, inspection)
        record["defender_summary"] = _defender_summary(defender)
        record["defender_path"] = "defender.json" if defender is not None else None
        finalize_record(record, defender)
        self._write_record(record)
        self.update_index(record)
        return record

    def upsert(self, record, inspection, defender):
        """新增或合并一条记录 → (action, record)。action 是 created/updated/duplicate。"""
        key = record["record_key"]
        existing = self.read_record(key)
        if existing is None:
            return "created", self.write(record, inspection, defender)
        merged, changed = merge_records(existing, record)
        old_defender = self.read_defender(key)
        merged_defender = defender or old_defender
        merged["defender_summary"] = _defender_summary(merged_defender)
        finalize_record(merged, merged_defender)
        if not changed and merged.get("calibration_ready") == existing.get("calibration_ready") \
                and merged.get("missing_fields") == existing.get("missing_fields"):
            return "duplicate", existing
        return "updated", self.write(merged, inspection, merged_defender)


def merge_records(existing, incoming):
    """同 record_key 的两次观测合并 → (merged, changed)。

    原则：**先到的观测优先**，后到的只补空（守阵 / 阵型码 / 场景 / 胜负 / 队伍号），
    并把来源追加进 sources；created_at 保留最早，update_count 自增。
    """
    merged = dict(existing)
    changed = False
    for field in ("scene", "scene_source", "scene_confidence", "scene_note", "actual_winner",
                  "winner", "winner_source", "attacker_formation_code",
                  "attacker_formation_source", "attacker_formation_self_check",
                  "attacker_formation_note", "own_team_id", "own_team_source",
                  "attacker_roster_path"):
        if merged.get(field) is None and incoming.get(field) is not None:
            merged[field] = incoming[field]
            changed = True
    if not merged.get("defender_summary") and incoming.get("defender_summary"):
        merged["defender_summary"] = incoming["defender_summary"]
        merged["defender_source"] = incoming.get("defender_source")
        changed = True
    if not merged.get("opponent") or not (merged.get("opponent") or {}).get("matched"):
        if (incoming.get("opponent") or {}).get("matched"):
            merged["opponent"] = incoming["opponent"]
            changed = True
    sources = list(merged.get("sources") or [])
    incoming_source = incoming.get("source_info") or {}
    signature = (incoming_source.get("kind"), incoming_source.get("path"),
                 incoming_source.get("command"), incoming_source.get("reported_time"))
    seen = set((item.get("kind"), item.get("path"), item.get("command"), item.get("reported_time"))
               for item in sources)
    if signature not in seen:
        sources.append(incoming_source)
        merged["sources"] = sources
        merged["source_info"] = incoming_source
        changed = True
    for field in ("notes", "warnings"):
        values = list(merged.get(field) or [])
        for item in incoming.get(field) or []:
            if item not in values:
                values.append(item)
                changed = True
        merged[field] = values
    if changed:
        merged["updated_at"] = _now_iso()
        merged["update_count"] = _as_int(merged.get("update_count")) + 1
    return merged, changed


# ---------------------------------------------------------------- 输入识别
def _looks_pcapng(path):
    """按文件头判断 pcapng（不只看后缀）。"""
    try:
        with open(str(path), "rb") as stream:
            return stream.read(4) == PCAPNG_MAGIC
    except OSError:
        return False


def expand_inputs(inputs):
    """--input（文件或目录，可重复）→ 文件列表（目录递归、按名字排序）。"""
    files = []
    skipped = []
    for item in inputs or []:
        if os.path.isdir(item):
            for root, _dirs, names in os.walk(item):
                for name in sorted(names):
                    lower = name.lower()
                    if lower.endswith(SKIPPED_SUFFIXES):
                        skipped.append(os.path.join(root, name))
                        continue
                    if lower.endswith(SUPPORTED_SUFFIXES):
                        files.append(os.path.join(root, name))
        elif os.path.isfile(item):
            files.append(item)
        else:
            raise ExportError("输入不存在：%s" % item, EXIT_IO)
    return files, skipped


def classify_json(data):
    """JSON 内容 → 输入种类（replay / inspection / messages / message / report / ...）。"""
    if isinstance(data, dict):
        if data.get("format") == REPLAY_FORMAT:
            return "replay"
        if isinstance(data.get("battles"), list):
            return "inspection"
        if isinstance(data.get("messages"), list):
            return "messages"
        if "_cmd" in data or "br" in data:
            return "message"
        if "or" in data and "fr" in data:
            return "report"
        return "unknown"
    if isinstance(data, list):
        if not data:
            return "unknown"
        if any(isinstance(item, dict) and ("_cmd" in item or "br" in item) for item in data):
            return "messages"
        if any(isinstance(item, dict) and "or" in item and "fr" in item for item in data):
            return "reports"
        if any(isinstance(item, dict) and isinstance(item.get("battles"), list) for item in data):
            return "inspections"
        return "unknown"
    return "unknown"


def _may_hold_battle(value, depth=0):
    """结构线索：任意一层出现 or+fr 或 br 就交给 battle_report 判定。"""
    if depth > MAX_BATTLE_SCAN_DEPTH:
        return False
    if isinstance(value, dict):
        if "or" in value and "fr" in value:
            return True
        if isinstance(value.get("br"), dict):
            return True
        for child in value.values():
            if isinstance(child, (dict, list)) and _may_hold_battle(child, depth + 1):
                return True
        return False
    if isinstance(value, list):
        for child in value:
            if isinstance(child, (dict, list)) and _may_hold_battle(child, depth + 1):
                return True
    return False


def _replay_sources(data, path, result):
    """aoqi-battle-replay（v1 单包 + v2 records[] 容器）→ sources。"""
    bundles = []
    if isinstance(data.get("reports"), list):
        bundles.append(data)
    for record in data.get("records") or []:
        if isinstance(record, dict) and isinstance(record.get("reports"), list):
            bundles.append(record)
    if not bundles:
        result["warnings"].append("回放文件里没有 reports/records（version=%r）：%s"
                                  % (data.get("version"), path))
        return
    for bundle in bundles:
        own_ids = bundle.get("ownTeamIds") or []
        time_ms = bundle.get("timeMs")
        version = bundle.get("version")
        for report in bundle.get("reports") or []:
            if not isinstance(report, dict):
                continue
            result["sources"].append({
                "kind": "aoqi-battle-replay",
                "command": None,
                "messages": [{"_cmd": REPLAY_FORMAT, "br": report}],
                "own_team_ids": own_ids,
                "time_ms": time_ms,
                "path": path,
                "note": "Air 面板导出的回放（format=%s version=%r ownTeamIds=%r）"
                        % (REPLAY_FORMAT, version, own_ids),
            })


def _message_sources(messages, path, kind, result):
    """一批下行消息 → sources（有战报的才留，守阵另行返回给调用方）。"""
    for message in messages:
        if not isinstance(message, dict):
            continue
        command = message.get("_cmd") if isinstance(message.get("_cmd"), str) else None
        if command in DEFENDER_COMMANDS:
            result["defenders"].append(message)
        if _may_hold_battle(message):
            result["sources"].append({"kind": kind, "command": command,
                                      "messages": [message], "own_team_ids": [],
                                      "time_ms": None, "path": path, "note": None})


def load_input(path):
    """一个输入文件 → {"path", "kind", "sources", "defenders", "warnings"}。"""
    result = {"path": os.path.abspath(path), "kind": None, "sources": [], "defenders": [],
              "warnings": []}
    if _looks_pcapng(path):
        result["kind"] = "pcapng"
        try:
            with open(str(path), "rb") as stream:
                data = stream.read()
        except OSError as exc:
            raise ExportError("读取 %s 失败：%s" % (path, exc), EXIT_IO)
        try:
            streams = server_streams(data, port=PCAP_PORTS)
        except Exception as exc:                   # noqa: BLE001 - 坏抓包只算解析失败
            result["warnings"].append("解析 pcapng 失败：%s：%s" % (type(exc).__name__, exc))
            return result
        if not streams:
            result["warnings"].append("没有找到端口 %d/%d 的下行流（请确认实际连接端口）"
                                      % PCAP_PORTS)
            return result
        messages = []
        for index, stream in enumerate(streams):
            try:
                decoded, warnings = decode_messages(stream)
            except Exception as exc:               # noqa: BLE001
                result["warnings"].append("下行流 %d 解码失败（已跳过）：%s" % (index, exc))
                continue
            result["warnings"].extend(warnings)
            messages.extend(message for _start, _end, message in decoded)
        _message_sources(messages, result["path"], "pcapng", result)
        return result

    data = _read_json(path)
    kind = classify_json(data)
    result["kind"] = kind
    if kind == "replay":
        _replay_sources(data, result["path"], result)
    elif kind == "messages":
        _message_sources(data if isinstance(data, list) else data.get("messages") or [],
                         result["path"], "raw-message", result)
    elif kind == "message":
        _message_sources([data], result["path"], "raw-message", result)
    elif kind in ("report", "reports"):
        reports = data if isinstance(data, list) else [data]
        for report in reports:
            result["sources"].append({
                "kind": "report", "command": None,
                "messages": [{"_cmd": "report", "br": report}],
                "own_team_ids": [], "time_ms": None, "path": result["path"],
                "note": "没有命令号的裸战报（判不出 scene）",
            })
    elif kind in ("inspection", "inspections"):
        battles = data.get("battles") if isinstance(data, dict) else [
            item for item in data if isinstance(item, dict)]
        for battle in battles or []:
            if isinstance(battle, dict):
                result["sources"].append({
                    "kind": "battle-inspection", "command": battle.get("command"),
                    "battle": battle, "own_team_ids": [], "time_ms": None,
                    "path": result["path"], "note": "已解析的 battle-inspection.json",
                })
    else:
        result["warnings"].append("不认识的输入结构（既不是回放、也不是消息/战报/检查结果）：%s"
                                  % path)
    return result


def source_battles(source, log=None):
    """一个 source → 战报列表（已解析的直接用，未解析的跑 battle_report.inspect_messages）。"""
    battle = source.get("battle")
    if isinstance(battle, dict):
        return [battle], []
    messages = source.get("messages") or []
    if not messages:
        return [], ["来源里没有消息"]
    try:
        result = battle_report.inspect_messages(messages)
    except Exception as exc:                       # noqa: BLE001 - 单条坏战报不拖垮整批
        return [], ["battle_report.inspect_messages 失败：%s：%s" % (type(exc).__name__, exc)]
    battles = [item for item in result.get("battles") or [] if isinstance(item, dict)]
    warnings = list(result.get("warnings") or [])
    return battles, warnings


# ---------------------------------------------------------------- 校准集对接
def _calibration_api():
    """惰性 import aoqi_sim.pvp_calibration（缺模块时给中文错误，不 import 期崩）。"""
    try:
        from aoqi_sim.pvp_calibration import CalibrationError, CalibrationStore, validate_sample
    except Exception as exc:                       # noqa: BLE001
        raise ExportError("无法装载 aoqi_sim.pvp_calibration（%s：%s）"
                          % (type(exc).__name__, exc), EXIT_IO)
    return CalibrationError, CalibrationStore, validate_sample


def sync_record(bench_store, record, calibration_dir, dry_run=False):
    """一条基准记录 → 校准集样本。返回 (状态, 错误列表, 结果 dict)。

    dry_run=True 时**不写任何文件**（连校准目录都不建）：只做校验并按指纹判断"会新增还是重复"。
    """
    CalibrationError, CalibrationStore, validate_sample = _calibration_api()
    key = record.get("record_key")
    defender = bench_store.read_defender(key)
    if defender is None:
        return "invalid", ["defender.json 缺失（记录说已就绪，但文件不在）"], {}
    if bench_store.read_inspection(key) is None:
        return "invalid", ["battle-inspection.json 缺失"], {}
    path = record.get("real_battle_path")
    if not path or not os.path.isfile(path):
        return "invalid", ["real_battle_path 指向的文件不存在：%r" % (path,)], {}
    sample = sample_of(record, defender)
    errors = validate_sample(sample)
    if errors:
        return "invalid", ["%s：%s" % (item.get("field") or "样本", item.get("message"))
                           for item in errors], {}
    if dry_run:
        from aoqi_sim.pvp_calibration import ensure_valid

        normalized = ensure_valid(sample)
        store = CalibrationStore(calibration_dir)
        exists = store.path_of(normalized["fingerprint"]).exists()
        return ("duplicate" if exists else "created"), [], {
            "sample_id": normalized["sample_id"], "fingerprint": normalized["fingerprint"],
            "created": not exists, "path": str(store.path_of(normalized["fingerprint"])),
            "dry_run": True}
    try:
        result = CalibrationStore(calibration_dir).add(sample)
    except CalibrationError as exc:
        return "invalid", [str(exc)], {}
    return ("created" if result.get("created") else "duplicate"), [], result


def sync_calibration(out_dir=DEFAULT_OUT_DIR, calibration_dir=DEFAULT_CALIBRATION_DIR,
                     scene=None, dry_run=False, log=None):
    """把基准目录里 calibration_ready 的记录批量同步到校准集 → 统计 dict。

    先 validate_sample 再 CalibrationStore.add（原子写、同指纹去重）；
    dry_run=True 时**只校验与统计，不写任何文件**。
    """
    log = log or _print
    if scene is not None and scene not in CALIBRATION_SCENES:
        raise ExportError("--scene 只能是 %s：%r"
                          % ("、".join(CALIBRATION_SCENES), scene), EXIT_INVALID)
    bench_store = BenchmarkStore(out_dir)
    records = bench_store.list_records()
    summary = {"out_dir": os.path.abspath(out_dir),
               "calibration_dir": os.path.abspath(calibration_dir), "dry_run": bool(dry_run),
               "total": len(records), "candidates": 0, "created": 0, "duplicate": 0,
               "skipped": 0, "invalid": 0, "errors": [], "samples": []}
    for record in records:
        ready = bool(record.get("calibration_ready"))
        if not ready:
            summary["skipped"] += 1
            continue
        if scene is not None and record.get("scene") != scene:
            summary["skipped"] += 1
            continue
        summary["candidates"] += 1
        key = record.get("record_key")
        status, errors, result = sync_record(bench_store, record, calibration_dir,
                                             dry_run=dry_run)
        if status == "invalid":
            summary["invalid"] += 1
            summary["errors"].append("%s：%s" % (key, "；".join(errors)))
            log("  ✗ %s 无法同步：%s" % (key, "；".join(errors)))
            continue
        summary[status] += 1
        summary["samples"].append({"record_key": key, "status": status,
                                   "sample_id": (result or {}).get("sample_id"),
                                   "fingerprint": (result or {}).get("fingerprint")})
        if not dry_run:
            record["calibration_sync"] = {
                "synced_at": _now_iso(),
                "calibration_dir": os.path.abspath(calibration_dir),
                "dry_run": False,
                "status": status,
                "sample_id": (result or {}).get("sample_id"),
                "fingerprint": (result or {}).get("fingerprint"),
                "path": (result or {}).get("path"),
            }
            try:
                bench_store.write(record, None, None)
            except OSError as exc:
                summary["errors"].append("%s：回写 calibration_sync 失败：%s" % (key, exc))
    return summary


# ---------------------------------------------------------------- 状态诊断
def status_report(out_dir=DEFAULT_OUT_DIR):
    """基准目录统计与缺口诊断 → dict（--json 直接输出它）。"""
    bench_store = BenchmarkStore(out_dir)
    records = bench_store.list_records()
    stats = _stats(records)
    recent = []
    for record in sorted(records, key=lambda item: str(item.get("updated_at") or ""),
                         reverse=True)[:12]:
        opponent = record.get("opponent") or {}
        recent.append({
            "record_key": record.get("record_key"),
            "scene": record.get("scene"),
            "scene_label": SCENE_LABELS.get(record.get("scene") or "unknown", "未判定"),
            "winner": record.get("winner"),
            "calibration_ready": bool(record.get("calibration_ready")),
            "missing_fields": list(record.get("missing_fields") or []),
            "opponent": opponent.get("player_name") or opponent.get("name"),
            "updated_at": record.get("updated_at"),
            "source_kind": (record.get("source_info") or {}).get("kind"),
        })
    index = bench_store.load_index()
    index_entries = index.get("entries") or {}
    index_present = bench_store.index_path.is_file()
    # 没记录也没索引 = 全新的空目录，不算「索引过期」
    stale = (len(index_entries) != len(records)) if index_present else bool(records)
    return {
        "schema_version": SCHEMA_VERSION,
        "out_dir": os.path.abspath(out_dir),
        "exists": os.path.isdir(out_dir),
        "index_path": os.path.abspath(str(bench_store.index_path)),
        "index_present": index_present,
        "index_stale": bool(stale),
        "battles_dir": os.path.abspath(str(bench_store.battles_dir)),
        "stats": stats,
        "recent": recent,
        "warnings": (["index.json 与 battles/ 不一致（%d 条索引 / %d 条记录），"
                      "下一次导入会重建" % (len(index_entries), len(records))]
                     if stale else []),
    }


def format_status_text(report):
    """status 的人类可读输出（-q 之外都走它）。"""
    stats = report["stats"]
    lines = []
    lines.append("基准目录：%s%s" % (report["out_dir"], "" if report["exists"] else "（尚未创建）"))
    lines.append("记录总数：%d 场" % stats["total"])
    lines.append("分场景：%s" % "、".join(
        "%s %d" % (SCENE_LABELS[key], stats["by_scene"].get(key, 0))
        for key in ("arena", "legend", "rank", "unknown")))
    lines.append("校准就绪：%d 场 / 待补：%d 场" % (stats["calibration_ready"],
                                                 stats["calibration_blocked"]))
    if stats["missing"]:
        parts = []
        for field in ("defender", "attacker_formation_code", "scene", "actual_winner"):
            count = stats["missing"].get(field, 0)
            if count:
                parts.append("缺%s %d 场" % (MISSING_SHORT.get(field, field), count))
        for field, count in sorted(stats["missing"].items()):
            if field not in ("defender", "attacker_formation_code", "scene", "actual_winner"):
                parts.append("缺%s %d 场" % (field, count))
        lines.append("待补缺项：%s" % "、".join(parts))
    else:
        lines.append("待补缺项：无")
    if stats["by_source"]:
        lines.append("来源分布：%s" % "、".join("%s %d" % (key, value)
                                          for key, value in sorted(stats["by_source"].items())))
    confidence = stats.get("by_scene_confidence") or {}
    if confidence:
        lines.append("场景置信度：%s" % "、".join("%s %d" % (key, value)
                                            for key, value in sorted(confidence.items())))
    if report["recent"]:
        lines.append("最近记录：")
        for item in report["recent"]:
            winner = {0: "我方胜", 1: "敌方胜"}.get(item["winner"], "胜负未定")
            state = "就绪" if item["calibration_ready"] else "待补（%s）" % "、".join(
                item["missing_fields"])
            lines.append("  - %s  %s  %s  %s  对手：%s  %s" % (
                item["record_key"], item["scene_label"], winner, state,
                item["opponent"] or "未知", item["updated_at"] or ""))
    for warning in report["warnings"]:
        lines.append("提示：%s" % warning)
    if not report["exists"]:
        lines.append("（目录里还没有任何记录；先跑 live / import / watch-dir 采集）")
    return "\n".join(lines)


# ---------------------------------------------------------------- 导入流水线
def build_defender_pool(options, log=None):
    """显式 --defender-json + capture/ 兜底 → 守阵池。"""
    pool = DefenderPool()
    if options.defender_json:
        explicit = load_defender_json(options.defender_json, defense_buff=options.defense_buff,
                                      log=log)
        _merge_pools(pool, explicit)
    if options.use_capture_fallback:
        _merge_pools(pool, load_capture_defenders(options.capture_dir, log=log))
    return pool


def _merge_pools(target, other):
    """把 other 里的守阵并入 target（保持「最新一条」语义）。"""
    if other is None:
        return target
    seen = set()
    entries = list((other.by_uid or {}).values())
    for bucket in (other.by_name or {}).values():
        entries.extend(bucket.values())
    for entry in entries:
        marker = (entry.get("uid"), entry.get("name"), entry.get("captured_at"))
        if marker in seen:
            continue
        seen.add(marker)
        try:
            target.add(entry, source=entry.get("source"))
        except ValueError:
            continue
    target.warnings.extend(other.warnings)
    return target


def _summarize_import(summary, log):
    """统一的导入摘要打印。"""
    log("")
    log("导入完成：文件 %d 个（跳过 .etl %d 个）；战报来源 %d 条"
        % (summary["files"], summary["skipped_files"], summary["sources"]))
    log("  新增 %d 场 / 补全 %d 场 / 重复 %d 场 / PVE 跳过 %d 场 / 失败 %d 场"
        % (summary["created"], summary["updated"], summary["duplicate"],
           summary["pve"], summary["failed"]))
    log("  校准就绪 %d 场 / 待补 %d 场" % (summary["ready"], summary["blocked"]))
    if summary.get("sync"):
        sync = summary["sync"]
        log("  校准同步：新增 %d 条 / 重复 %d 条 / 跳过(未就绪) %d 条 / 非法 %d 条"
            % (sync["created"], sync["duplicate"], sync["skipped"], sync["invalid"]))
    total = summary.get("warning_total") or len(summary["warnings"])
    if summary["warnings"]:
        log("  提示 %d 条（去重后显示 %d 条）：" % (total, min(len(summary["warnings"]), 8)))
        for warning in summary["warnings"][:8]:
            log("    - %s" % warning)


def import_inputs(inputs, options, log=None, store=None, pool=None, arena_info=None):
    """import 流水线：输入文件 → 战报 → 记录 → （可选）校准集。"""
    log = log or _print
    store = store or BenchmarkStore(options.out_dir)
    if pool is None:
        pool = build_defender_pool(options, log=log)
    files, skipped = expand_inputs(inputs)
    summary = {"files": 0, "sources": 0, "created": 0, "updated": 0, "duplicate": 0,
               "skipped_files": len(skipped), "failed": 0, "pve": 0, "ready": 0,
               "blocked": 0, "warnings": [], "error_codes": [], "records": []}
    if not files:
        summary["warnings"].append("没有可导入的文件（支持 %s）" % "、".join(SUPPORTED_SUFFIXES))
        return summary
    for index, path in enumerate(files, 1):
        log("[%d/%d] %s" % (index, len(files), path))
        try:
            loaded = load_input(path)
        except ExportError as exc:
            summary["failed"] += 1
            summary["error_codes"].append(exc.code)
            log("    失败：%s" % exc)
            continue
        summary["files"] += 1
        for warning in loaded["warnings"]:
            _add_warning(summary, "%s：%s" % (os.path.basename(path), warning))
            log("    提示：%s" % warning)
        # 同批守阵先入池：同一个 pcapng / JSON 里的 16_24_F 与战报要能互相配对
        batch = 0
        for message in loaded["defenders"]:
            try:
                entry = normalize_defender(message, source="batch:%s" % os.path.basename(path))
            except Exception as exc:               # noqa: BLE001 - 单条坏守阵只跳过
                _add_warning(summary, "%s：守阵无法归一（%s）"
                             % (os.path.basename(path), exc))
                continue
            try:
                pool.add(entry, source=entry.get("source"))
                batch += 1
            except ValueError:
                continue
        if batch:
            log("    同批守阵：%d 条" % batch)
        for source in loaded["sources"]:
            summary["sources"] += 1
            battles, warnings = source_battles(source, log=log)
            for warning in warnings:
                _add_warning(summary, "%s：%s" % (os.path.basename(path), warning))
            if warnings:
                log("    战报解析提示 %d 条（逐条见 record.json 的 warnings 字段）" % len(warnings))
            for battle in battles:
                raw = battle.get("raw") if isinstance(battle.get("raw"), dict) else {}
                if raw.get("pve") is True:
                    summary["pve"] += 1
                    log("    跳过 PVE 战报（battle_id=%r）" % (battle.get("battle_id"),))
                    continue
                record, inspection, defender = build_record(battle, source, options, pool,
                                                            arena_info=arena_info)
                try:
                    action, final = store.upsert(record, inspection, defender)
                except OSError as exc:
                    summary["failed"] += 1
                    summary["error_codes"].append(EXIT_IO)
                    log("    写入失败：%s" % exc)
                    continue
                summary[action] += 1
                summary["records"].append({"record_key": final.get("record_key"),
                                           "action": action,
                                           "calibration_ready": bool(final.get("calibration_ready")),
                                           "missing_fields": list(final.get("missing_fields") or [])})
                if final.get("calibration_ready"):
                    summary["ready"] += 1
                else:
                    summary["blocked"] += 1
                log("    %s：%s（%s）%s" % (
                    {"created": "新增", "updated": "补全", "duplicate": "重复"}[action],
                    final.get("record_key"),
                    SCENE_LABELS.get(final.get("scene") or "unknown", "未判定"),
                    "校准就绪" if final.get("calibration_ready") else
                    "待补：%s" % "、".join(final.get("missing_fields") or [])))
                if options.sync_calibration and final.get("calibration_ready"):
                    _sync_after_import(summary, store, final, options, log)
    return summary


def _sync_after_import(summary, store, record, options, log):
    """--sync-calibration：记录刚落盘就立刻同步进校准集。"""
    sync = summary.setdefault("sync", {"created": 0, "duplicate": 0, "skipped": 0,
                                       "invalid": 0, "errors": []})
    status, errors, result = sync_record(store, record, options.calibration_dir)
    if status == "invalid":
        sync["invalid"] += 1
        sync["errors"].append("%s：%s" % (record.get("record_key"), "；".join(errors)))
        log("      校准同步失败：%s" % "；".join(errors))
        return
    sync[status] += 1
    record["calibration_sync"] = {
        "synced_at": _now_iso(), "calibration_dir": os.path.abspath(options.calibration_dir),
        "dry_run": False, "status": status,
        "sample_id": (result or {}).get("sample_id"),
        "fingerprint": (result or {}).get("fingerprint"),
        "path": (result or {}).get("path"),
    }
    try:
        store.write(record, None, None)
    except OSError as exc:
        sync["errors"].append("%s：回写 calibration_sync 失败：%s"
                              % (record.get("record_key"), exc))
    log("      校准同步：%s（%s）" % (status, (result or {}).get("sample_id")))


# ---------------------------------------------------------------- live 实时采集
def resolve_game_pid(title=None):
    """找游戏（登录器）进程 → (pid, 命中的标题)。--title 优先，否则先 Air 再 memlive 默认表。"""
    candidates = []
    if title:
        candidates = [title]
    else:
        candidates.append("Air奥奇传说")
        for item in memlive.default_game_titles():
            if item not in candidates:
                candidates.append(item)
    tried = []
    for candidate in candidates:
        tried.append(candidate)
        try:
            pid = memlive.find_window_pid(candidate)
        except memlive.MemLiveError as exc:
            raise ExportError("内存采集不可用：%s" % exc, EXIT_IO)
        if pid:
            return int(pid), candidate
    return None, tried


def validate_explicit_code(code):
    """--code 先校验（快失败）：解不出来直接按参数错误退出。"""
    if not code:
        return None
    try:
        return formation_code.decode(code.strip())
    except Exception as exc:                       # noqa: BLE001 - 统一成参数错误
        raise ExportError("--code 不是合法阵型代码（%s）：%s" % (type(exc).__name__, exc),
                          EXIT_INVALID)


class LiveSession(object):
    """live 的一帧一帧处理：守阵入池、战区线索、战报落盘、缺守阵的记录等后续补配。"""

    def __init__(self, store, options, pool, log=None):
        self.store = store
        self.options = options
        self.pool = pool
        self.log = log or _print
        self.arena_info = {}
        # record_key -> {"battle":…, "source":…}：战报先到、守阵后到时留在这里补配
        self.pending = {}
        self.stats = {"frames": 0, "defenders": 0, "arena_info": 0, "battles": 0,
                      "created": 0, "updated": 0, "duplicate": 0, "ready": 0,
                      "blocked": 0, "pve": 0, "failed": 0, "paired_pending": 0}

    # —— 帧入口 ——
    def on_frame(self, item):
        """采集器给的一条帧条目（{command, message, ...}）。"""
        self.stats["frames"] += 1
        message = item.get("message") if isinstance(item, dict) else None
        if not isinstance(message, dict):
            return
        command = item.get("command") or message.get("_cmd")
        if command in DEFENDER_COMMANDS:
            self._accept_defender(message, command)
        if command in ARENA_INFO_COMMANDS:
            self.arena_info.update(arena_info_subset(message))
            self.stats["arena_info"] += 1
        if command in BATTLE_COMMANDS or _may_hold_battle(message):
            self._accept_battle(message, command)

    # —— 守阵 ——
    def _accept_defender(self, message, command):
        try:
            entry = normalize_defender(message, source="live:%s" % command)
        except Exception as exc:                   # noqa: BLE001 - 坏守阵只记一笔
            self.stats["failed"] += 1
            self.log("    守阵帧 %s 无法归一，已跳过：%s" % (command, exc))
            return
        try:
            self.pool.add(entry, source=entry.get("source"))
        except ValueError as exc:
            self.stats["failed"] += 1
            self.log("    守阵帧 %s 无法索引，已跳过：%s" % (command, exc))
            return
        self.stats["defenders"] += 1
        self.log("    守阵入池：%s（%s，%d 条记录）"
                 % (entry.get("name") or entry.get("uid"), command,
                    len(entry.get("records") or {})))
        self.retry_pending()

    # —— 战报 ——
    def _accept_battle(self, message, command):
        battles, warnings = source_battles({"messages": [message], "command": command})
        for warning in warnings:
            self.log("    战报解析提示：%s" % warning)
        if not battles:
            # 实机验证要的线索：命令收到了、但里面没有战报结构（或版本不支持）
            note = ""
            if command in memlive.PVP_BATTLE_REVIEW_COMMANDS:
                note = "（该命令没有实机样本，这条线索请记进验收记录）"
            self.log("    %s 帧里没有识别到战报结构%s" % (command or "未知命令", note))
            return
        for battle in battles:
            raw = battle.get("raw") if isinstance(battle.get("raw"), dict) else {}
            if raw.get("pve") is True:
                self.stats["pve"] += 1
                self.log("    跳过 PVE 战报（battle_id=%r）" % (battle.get("battle_id"),))
                continue
            self.stats["battles"] += 1
            source = {"kind": "live", "command": command, "path": None,
                      "own_team_ids": [], "time_ms": None,
                      "note": "内存实时采集（%s）" % command}
            self._store_battle(battle, source)

    def _store_battle(self, battle, source):
        try:
            record, inspection, defender = build_record(battle, source, self.options, self.pool,
                                                        arena_info=self.arena_info)
            action, final = self.store.upsert(record, inspection, defender)
        except OSError as exc:
            self.stats["failed"] += 1
            self.log("    写入失败：%s" % exc)
            return None
        self.stats[action] += 1
        if final.get("calibration_ready"):
            self.stats["ready"] += 1
        else:
            self.stats["blocked"] += 1
            if "defender" in (final.get("missing_fields") or []):
                self.pending[final.get("record_key")] = {"battle": battle, "source": source}
        self.log("    %s：%s（%s）%s" % (
            {"created": "新增", "updated": "补全", "duplicate": "重复"}.get(action, action),
            final.get("record_key"),
            SCENE_LABELS.get(final.get("scene") or "unknown", "未判定"),
            "校准就绪" if final.get("calibration_ready")
            else "待补：%s" % "、".join(final.get("missing_fields") or [])))
        if self.options.sync_calibration and final.get("calibration_ready"):
            status, errors, result = sync_record(self.store, final, self.options.calibration_dir)
            if status == "invalid":
                self.log("      校准同步失败：%s" % "；".join(errors))
            else:
                final["calibration_sync"] = {
                    "synced_at": _now_iso(),
                    "calibration_dir": os.path.abspath(self.options.calibration_dir),
                    "dry_run": False, "status": status,
                    "sample_id": (result or {}).get("sample_id"),
                    "fingerprint": (result or {}).get("fingerprint"),
                    "path": (result or {}).get("path"),
                }
                try:
                    self.store.write(final, None, None)
                except OSError as exc:
                    self.log("      回写 calibration_sync 失败：%s" % exc)
                self.log("      校准同步：%s（%s）" % (status, (result or {}).get("sample_id")))
        return final

    # —— 战报先到、守阵后到 ——
    def retry_pending(self):
        """守阵来了之后，把手头缺守阵的记录重算一遍（能补就补、不能补就继续等）。"""
        if not self.pending:
            return
        for key in list(self.pending):
            item = self.pending[key]
            try:
                record, inspection, defender = build_record(
                    item["battle"], item["source"], self.options, self.pool,
                    arena_info=self.arena_info)
            except OSError as exc:
                self.log("    补配失败：%s" % exc)
                continue
            if defender is None:
                continue
            try:
                action, final = self.store.upsert(record, inspection, defender)
            except OSError as exc:
                self.log("    补配写入失败：%s" % exc)
                continue
            self.stats["paired_pending"] += 1
            if final.get("calibration_ready"):
                self.stats["ready"] += 1
                self.stats["blocked"] = max(0, self.stats["blocked"] - 1)
            del self.pending[key]
            self.log("    补配守阵：%s（%s）%s" % (
                final.get("record_key"), action,
                "校准就绪" if final.get("calibration_ready")
                else "仍待补：%s" % "、".join(final.get("missing_fields") or [])))
            if self.options.sync_calibration and final.get("calibration_ready"):
                status, errors, result = sync_record(self.store, final,
                                                     self.options.calibration_dir)
                if status != "invalid":
                    final["calibration_sync"] = {
                        "synced_at": _now_iso(),
                        "calibration_dir": os.path.abspath(self.options.calibration_dir),
                        "dry_run": False, "status": status,
                        "sample_id": (result or {}).get("sample_id"),
                        "fingerprint": (result or {}).get("fingerprint"),
                        "path": (result or {}).get("path"),
                    }
                    try:
                        self.store.write(final, None, None)
                    except OSError:
                        pass


def run_live(args, options, collector_factory=None, log=None, sleep=None, clock=None):
    """live 主循环：**主动轮询**（不用采集器的后台线程），便于 Ctrl+C 收尾与单测注入。"""
    log = log or _print
    sleep = sleep or time.sleep
    clock = clock or time.time
    store = BenchmarkStore(options.out_dir)
    pool = build_defender_pool(options, log=log)
    for warning in pool.warnings:
        log("  提示：%s" % warning)
    session = LiveSession(store, options, pool, log=log)
    if collector_factory is None:
        pid = args.pid
        title = args.title
        if not pid:
            pid, hit = resolve_game_pid(args.title)
            if not pid:
                raise ExportError("找不到游戏窗口（试过 %r）：请先启动 Air奥奇传说，或用 --pid 指定进程"
                                  % (hit,), EXIT_IO)
            title = hit
        log("监听进程：pid=%s%s" % (pid, ("（%s）" % title) if title else ""))
        collector = memlive.MemoryFrameCollector(pid, commands=COLLECT_COMMANDS,
                                                poll=args.poll, log=log)
    else:
        collector = collector_factory(session)
    if not args.once and not args.no_warmup:
        try:
            old = collector.warmup()
        except Exception as exc:                   # noqa: BLE001 - 预热失败不致命
            old = 0
            log("  预热失败（继续）：%s" % exc)
        log("预热：内存里已有的旧帧 %s 条（不计入本次）；搜索命令 %d 条"
            % (old, len(COLLECT_COMMANDS)))
    rounds = 0
    if args.once:
        log("单次扫描（--once，不预热：内存里已有的帧也会被当新帧处理）")
        try:
            items = collector.scan_once(full=True) or []
        except Exception as exc:                   # noqa: BLE001
            raise ExportError("扫描失败：%s" % exc, EXIT_IO)
        for item in items:
            session.on_frame(item)
        session.retry_pending()
        rounds = 1
    else:
        deadline = clock() + args.seconds if args.seconds else None
        try:
            while True:
                full = (rounds % 4 == 0)
                try:
                    items = collector.scan_once(full=full) or []
                except Exception as exc:           # noqa: BLE001 - 单轮失败不退出
                    log("  扫描异常（继续）：%s" % exc)
                    items = []
                for item in items:
                    session.on_frame(item)
                session.retry_pending()
                rounds += 1
                if deadline is not None and clock() >= deadline:
                    break
                sleep(args.poll)
        except KeyboardInterrupt:
            log("收到 Ctrl+C，停止监听")
    stats = session.stats
    log("")
    log("采集结束：扫描 %d 轮、帧 %d 条、守阵 %d 条、战区线索 %d 次、战报 %d 场"
        % (rounds, stats["frames"], stats["defenders"], stats["arena_info"], stats["battles"]))
    log("  新增 %d / 补全 %d / 重复 %d / PVE 跳过 %d / 失败 %d"
        % (stats["created"], stats["updated"], stats["duplicate"], stats["pve"], stats["failed"]))
    log("  校准就绪 %d 场 / 待补 %d 场（其中 %d 条靠后续守阵补配成功）"
        % (stats["ready"], stats["blocked"], stats["paired_pending"]))
    if session.pending:
        log("  还有 %d 条记录在等守阵：%s" % (len(session.pending),
                                            "、".join(sorted(session.pending)[:6])))
        log("  提示：进游戏点开这些对手的「查看守阵」，或事后用 import --defender-json 补上")
    return EXIT_OK


# ---------------------------------------------------------------- watch-dir 目录监听
def run_watch_dir(args, options, log=None, sleep=None, clock=None):
    """盯住导出目录：新出现或大小/修改时间变化的文件就走一遍 import 流水线。"""
    log = log or _print
    sleep = sleep or time.sleep
    clock = clock or time.time
    directory = args.dir
    if not os.path.isdir(directory):
        raise ExportError("--dir 不是目录：%s" % directory, EXIT_IO)
    store = BenchmarkStore(options.out_dir)
    pool = build_defender_pool(options, log=log)
    log("监听目录：%s" % os.path.abspath(directory))
    log("  只处理 %s；%s 无法解析、直接跳过"
        % ("、".join(SUPPORTED_SUFFIXES), "、".join(SKIPPED_SUFFIXES)))
    seen = {}
    attempts = {}
    totals = {"rounds": 0, "files": 0, "created": 0, "updated": 0, "duplicate": 0,
              "ready": 0, "failed": 0}
    deadline = clock() + args.seconds if args.seconds else None
    try:
        while True:
            try:
                names = sorted(os.listdir(directory))
            except OSError as exc:
                raise ExportError("读取目录 %s 失败：%s" % (directory, exc), EXIT_IO)
            for name in names:
                path = os.path.join(directory, name)
                if not os.path.isfile(path):
                    continue
                lower = name.lower()
                if lower.endswith(SKIPPED_SUFFIXES) or not lower.endswith(SUPPORTED_SUFFIXES):
                    continue
                try:
                    info = os.stat(path)
                except OSError:
                    continue
                stamp = (int(info.st_size), int(info.st_mtime))
                if seen.get(path) == stamp:
                    continue
                log("[%s] %s" % (totals["rounds"] + 1, name))
                summary = import_inputs([path], options, log=log, store=store, pool=pool)
                if summary["failed"] and not summary["files"]:
                    attempts[path] = attempts.get(path, 0) + 1
                    if attempts[path] <= 2:
                        log("    文件可能还没写完，下一轮重试（第 %d 次）" % attempts[path])
                    continue
                seen[path] = stamp
                totals["files"] += 1
                totals["created"] += summary["created"]
                totals["updated"] += summary["updated"]
                totals["duplicate"] += summary["duplicate"]
                totals["ready"] += summary["ready"]
                totals["failed"] += summary["failed"]
            totals["rounds"] += 1
            if args.once:
                break
            if deadline is not None and clock() >= deadline:
                break
            sleep(args.poll)
    except KeyboardInterrupt:
        log("收到 Ctrl+C，停止监听目录")
    log("")
    log("监听结束：扫描 %d 轮、处理文件 %d 个（新增 %d 场 / 补全 %d 场 / 重复 %d 场 / 就绪 %d 场 / 失败 %d）"
        % (totals["rounds"], totals["files"], totals["created"], totals["updated"],
           totals["duplicate"], totals["ready"], totals["failed"]))
    return EXIT_OK


# ---------------------------------------------------------------- 子命令
def _exit_of(summary):
    """导入摘要 → 退出码：有 IO 错给 1，有解析/参数错给 2，否则 0。"""
    codes = summary.get("error_codes") or []
    if EXIT_IO in codes:
        return EXIT_IO
    if codes:
        return EXIT_INVALID
    return EXIT_OK


def options_from_args(args):
    """argparse 结果 → Options。"""
    return Options(out_dir=getattr(args, "out_dir", DEFAULT_OUT_DIR),
                   capture_dir=getattr(args, "capture_dir", DEFAULT_CAPTURE_DIR),
                   use_capture_fallback=not getattr(args, "no_capture_fallback", False),
                   roster_path=getattr(args, "roster", DEFAULT_ROSTER),
                   code=getattr(args, "code", None),
                   scene=getattr(args, "scene", "auto"),
                   defense_buff=getattr(args, "defense_buff", None),
                   tags=getattr(args, "tag", None),
                   sync_calibration=getattr(args, "sync_calibration", False),
                   calibration_dir=getattr(args, "calibration_dir", DEFAULT_CALIBRATION_DIR),
                   defender_json=getattr(args, "defender_json", None))


def cmd_import(args, log=None):
    """import 子命令。"""
    log = log or _print
    options = options_from_args(args)
    validate_explicit_code(options.code)
    summary = import_inputs(args.input, options, log=log)
    _summarize_import(summary, log)
    return _exit_of(summary)


def cmd_live(args, log=None):
    """live 子命令。"""
    log = log or _print
    options = options_from_args(args)
    validate_explicit_code(options.code)
    return run_live(args, options, log=log)


def cmd_watch_dir(args, log=None):
    """watch-dir 子命令。"""
    log = log or _print
    options = options_from_args(args)
    validate_explicit_code(options.code)
    return run_watch_dir(args, options, log=log)


def cmd_status(args, log=None):
    """status 子命令。"""
    log = log or _print
    report = status_report(args.out_dir)
    if args.json:
        log(json.dumps(_jsonable(report), ensure_ascii=False, indent=2))
    else:
        log(format_status_text(report))
    return EXIT_OK


def cmd_sync_calibration(args, log=None):
    """sync-calibration 子命令。"""
    log = log or _print
    summary = sync_calibration(out_dir=args.out_dir, calibration_dir=args.calibration_dir,
                               scene=args.scene, dry_run=args.dry_run, log=log)
    log("")
    log("基准目录：%s" % summary["out_dir"])
    log("校准目录：%s%s" % (summary["calibration_dir"], "（--dry-run：不写任何文件）"
                            if summary["dry_run"] else ""))
    log("记录总数 %d 场：可同步 %d 场 / 未就绪跳过 %d 场"
        % (summary["total"], summary["candidates"], summary["skipped"]))
    if summary["dry_run"]:
        log("  将新增 %d 条 / 已存在 %d 条 / 非法 %d 条（--dry-run 未写盘）"
            % (summary["created"], summary["duplicate"], summary["invalid"]))
    else:
        log("  新增 %d 条 / 重复 %d 条 / 非法 %d 条"
            % (summary["created"], summary["duplicate"], summary["invalid"]))
    for error in summary["errors"]:
        log("  ✗ %s" % error)
    if summary["dry_run"]:
        log("  提示：--dry-run 只校验与统计，没有写入校准集，也没有回写 record.json")
    if summary["invalid"]:
        return EXIT_INVALID
    if summary["errors"]:                          # 只有读写失败会走到这里（非法样本已单列）
        return EXIT_IO
    return EXIT_OK


# ---------------------------------------------------------------- argparse
def _add_benchmark_options(parser, with_defender_json=False):
    """三条采集入口共用的参数。"""
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR,
                        help="基准目录（默认 %s）" % DEFAULT_OUT_DIR)
    parser.add_argument("--capture-dir", default=DEFAULT_CAPTURE_DIR,
                        help="守阵兜底目录（arena_rank 的 capture/，默认 %s）" % DEFAULT_CAPTURE_DIR)
    parser.add_argument("--no-capture-fallback", action="store_true",
                        help="不用 capture/ 的守阵兜底")
    parser.add_argument("--roster", default=DEFAULT_ROSTER,
                        help="我方背包 JSON（默认 %s；用来核对/还原阵型码）" % DEFAULT_ROSTER)
    parser.add_argument("--code", help="手动指定我方进攻阵型码（AQ…LEGEND，会先校验）")
    parser.add_argument("--scene", choices=SCENE_CHOICES, default="auto",
                        help="场景：auto（按命令族推断）/ arena / legend / rank")
    parser.add_argument("--tag", action="append", default=[], help="记录标签（可重复）")
    parser.add_argument("--sync-calibration", action="store_true",
                        help="记录就绪时立刻同步进校准集")
    parser.add_argument("--calibration-dir", default=DEFAULT_CALIBRATION_DIR,
                        help="校准集目录（默认 %s）" % DEFAULT_CALIBRATION_DIR)
    if with_defender_json:
        parser.add_argument("--defender-json",
                            help="显式守阵 JSON（单条守阵，或 arena-merged.json 风格）")
        parser.add_argument("--defense-buff", type=int,
                            help="排位防御之力 id（显式覆盖 defender.defense_buff）")


def build_parser():
    """命令行解析器。"""
    parser = argparse.ArgumentParser(
        prog="air_pvp_export",
        description="Air奥奇传说 竞技场/排位 战报自动采集与基准导出（只读、不修改游戏）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="退出码：0 正常；1 读写失败（含找不到游戏进程）；2 参数或解析错误。\n"
               "子命令：live（内存实时）/ import（导入导出文件或抓包）/ watch-dir（目录监听）"
               "/ status（统计诊断）/ sync-calibration（同步校准集）。")
    sub = parser.add_subparsers(dest="command", metavar="command")

    live = sub.add_parser("live", help="实时监听 Air 奥奇传说内存，自动配对并落盘")
    live.add_argument("--title", help="窗口标题关键字（默认先试 Air奥奇传说，再走 memlive 默认表）")
    live.add_argument("--pid", type=int, help="直接指定进程 PID（跳过窗口查找）")
    live.add_argument("--poll", type=float, default=1.0, help="扫描间隔秒（默认 1.0）")
    live.add_argument("--seconds", type=float, default=0.0, help="运行秒数；0 = 一直跑到 Ctrl+C")
    live.add_argument("--once", action="store_true", help="只扫一次就退出（调试/测试用）")
    live.add_argument("--no-warmup", action="store_true", help="跳过初始预热")
    _add_benchmark_options(live, with_defender_json=False)
    live.set_defaults(func=cmd_live, no_capture_fallback=False)

    importer = sub.add_parser("import", help="导入 Air 导出文件 / 抓包 / 战报 JSON")
    importer.add_argument("--input", action="append", required=True,
                          help="输入文件或目录（可重复；支持 .json/.aoqireplay/.pcapng/.pcap）")
    _add_benchmark_options(importer, with_defender_json=True)
    importer.set_defaults(func=cmd_import)

    watcher = sub.add_parser("watch-dir", help="监听导出目录，Air 面板一点导出就自动入库")
    watcher.add_argument("--dir", required=True, help="要监听的目录")
    watcher.add_argument("--poll", type=float, default=2.0, help="扫描间隔秒（默认 2.0）")
    watcher.add_argument("--seconds", type=float, default=0.0, help="运行秒数；0 = 一直跑到 Ctrl+C")
    watcher.add_argument("--once", action="store_true", help="只扫一次就退出")
    _add_benchmark_options(watcher, with_defender_json=False)
    watcher.set_defaults(func=cmd_watch_dir)

    status = sub.add_parser("status", help="查看基准目录统计与缺口诊断")
    status.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="基准目录（默认 %s）" % DEFAULT_OUT_DIR)
    status.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    status.set_defaults(func=cmd_status)

    sync = sub.add_parser("sync-calibration", help="把就绪记录批量同步进 pvp_calibration")
    sync.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="基准目录（默认 %s）" % DEFAULT_OUT_DIR)
    sync.add_argument("--calibration-dir", default=DEFAULT_CALIBRATION_DIR,
                      help="校准集目录（默认 %s）" % DEFAULT_CALIBRATION_DIR)
    sync.add_argument("--scene", choices=CALIBRATION_SCENES, help="只同步该场景")
    sync.add_argument("--dry-run", action="store_true", help="只校验与统计，不写任何文件")
    sync.set_defaults(func=cmd_sync_calibration)
    return parser


def main(argv=None):
    """命令行入口 → 退出码。"""
    _prepare_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return EXIT_OK
    try:
        return args.func(args)
    except ExportError as exc:
        _print("错误：%s" % exc)
        return exc.code
    except KeyboardInterrupt:
        _print("已中止")
        return EXIT_OK
    except OSError as exc:
        _print("读写失败：%s" % exc)
        return EXIT_IO


if __name__ == "__main__":
    sys.exit(main())
