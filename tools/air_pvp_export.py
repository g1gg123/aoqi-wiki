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
  protocol_verified=False，并在 note 里写「待实机抓包复验」；**只有**本机已有别的、已标
  protocol_verified 的同类记录时才算交叉证据（不拿「解析成功」自证）。

己方身份与出战阵型码
--------------------
- 排位下行消息（16_6_12 / 16_6_25 / 16_6_29）没有 ownTeamIds、也没有导出者昵称 nn：用
  --own-name / AOQI_OWN_PLAYER_NAMES / <out_dir>/.own_profile.json / 已落盘高置信记录
  这四处合并出的己方玩家名**唯一**反推我方队伍号（own_team_source=own_player_name_match）；
  判不出时对手名留空 + opponent.ambiguous，**绝不把己方昵称写成对手名**。
- 我方出战阵型码（<out_dir>/.active_attack_code.json，推荐页「复制阵型代码」/ 布阵器「导入」
  静默上报）：只有解码后的**主精灵**（排除 ics 契约/召唤、ias 克隆、ibs 后登场）与战报
  own_team 的出战主精灵逐格一致（且英雄技一致）才自动绑定（active_code_verified）；
  不一致拒绑，差异写进 warnings 与 attacker_formation_verify。
- 历史记录用 backfill-code 补录（同样核验；--force 才强制，来源 manual_backfill_forced）。
- 历史守阵用 lookup-defender 按对手昵称回查 capture/*-rank-data.json：只报告文件名、采集时间
  与主精灵重叠度，不自动绑定（守阵可能已换）。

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
import glob
import hashlib
import json
import os
import pathlib
import sys
import threading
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
# 官方资源缓存目录（反编要做本体归组 / 契约归属 / 反向试装配时离线读它，不联网）
DEFAULT_CACHE_DIR = "cache"
# 己方身份白名单（玩家名）：默认读 <out_dir>/.own_profile.json，此外还认环境变量与 --own-name。
OWN_PROFILE_NAME = ".own_profile.json"
OWN_NAMES_ENV = "AOQI_OWN_PLAYER_NAMES"
OWN_PROFILE_KIND = "air-pvp-own-profile"
# 我方当前出战阵型码（推荐页「复制阵型代码」静默上报，live 采集时据此自动绑定）。
ACTIVE_CODE_NAME = ".active_attack_code.json"
ACTIVE_CODE_KIND = "air-pvp-active-attack-code"
ACTIVE_CODE_SCENES = {
    "arena": "arena", "经典竞技场": "arena", "classic": "arena",
    "legend": "legend", "传奇竞技场": "legend",
    "rank": "rank", "排位赛": "rank", "paiwei": "rank",
}
# 阵型码来源口径（record.json 的 attacker_formation_source）。
FORMATION_SOURCE_LABELS = {
    "explicit": "命令行 --code 显式指定",
    "roster_formation": "背包 formation 与本场逐格一致",
    "active_code_verified": "推荐页上报的出战阵型码，经出战单位核验一致",
    "battle_report_reconstructed": "战报 + 背包反编（逐格核验通过）",
    "manual_backfill_verified": "backfill-code 人工补录，经出战单位核验一致",
    "manual_backfill_forced": "backfill-code --force 人工强制绑定（未通过出战单位核验）",
    "none": "没有可用来源",
}
# 守阵来源里「本机历史抓包」的前缀：只有这种来源才做出战单位重叠度核验。
CAPTURE_SOURCE_PREFIX = "capture:"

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


def _split_names(value):
    """「A,B、C」/ 列表 / 单个字符串 → 去重后的玩家名列表（顺序保留）。"""
    items = []
    if isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = [value]
    for item in raw:
        text = _text(item)
        if not text:
            continue
        for part in text.replace("，", ",").replace("、", ",").split(","):
            name = part.strip()
            if name and name not in items:
                items.append(name)
    return items


def _read_json_or_none(path):
    """读 JSON；文件不存在/读不了/不是对象时返回 None（绝不因旁路文件坏掉而中断采集）。"""
    if not path or not os.path.isfile(str(path)):
        return None
    try:
        data = _read_json(path)
    except ExportError:
        return None
    return data if isinstance(data, dict) else None


def own_profile_path(out_dir):
    """己方身份配置文件的绝对路径（默认 <out_dir>/.own_profile.json）。"""
    return os.path.abspath(os.path.join(str(out_dir), OWN_PROFILE_NAME))


def active_code_path(out_dir):
    """我方当前出战阵型码文件的绝对路径（默认 <out_dir>/.active_attack_code.json）。"""
    return os.path.abspath(os.path.join(str(out_dir), ACTIVE_CODE_NAME))


def normalize_scene_key(value):
    """场景别名 → arena / legend / rank；认不出返回 None（不猜）。"""
    text = _text(value)
    if not text:
        return None
    key = ACTIVE_CODE_SCENES.get(text) or ACTIVE_CODE_SCENES.get(text.lower())
    return key


def own_names_from_store(out_dir):
    """从已落盘的高置信记录里补充己方玩家名 → [(name, record_key)]（只读 record.json）。

    判据：`own_team_id` 有值，且 `own_team_source` 是 `ownTeamIds` 或 `exporter_nickname`（这两种
    都不是猜的）；名字取该记录的 `attacker_summary.player_name`。这样只要历史上有一场竞技场
    （`16_24_E` 带导出者昵称）被正确识别过，排位消息就能靠它反推。
    """
    store = BenchmarkStore(out_dir)
    found = []
    seen = set()
    for record in store.list_records():
        if _as_int(record.get("own_team_id")) is None:
            continue
        if record.get("own_team_source") not in ("ownTeamIds", "exporter_nickname"):
            continue
        name = _text((record.get("attacker_summary") or {}).get("player_name"))
        if not name:
            continue
        key = record.get("record_key")
        if name in seen:
            continue
        seen.add(name)
        found.append((name, key))
    return found


def load_own_profile(out_dir, names=None, env=None, verify_records=False):
    """己方身份白名单 → {"names": [...], "sources": [...], "records": [...]}。

    合并四处：`--own-name`（CLI）> 环境变量 `AOQI_OWN_PLAYER_NAMES` > `<out_dir>/.own_profile.json`
    > 已落盘高置信记录的己方昵称（`verify_records=True` 时启用）。
    「己方玩家名」只用于**反推我方队伍号**与**排除己方昵称被当成对手**，绝不写成对手名。
    """
    names = list(names or [])
    sources = []
    merged = []
    for name in _split_names(names):
        if name not in merged:
            merged.append(name)
            if "cli" not in sources:
                sources.append("cli")
    environ = os.environ if env is None else env
    for name in _split_names(environ.get(OWN_NAMES_ENV)):
        if name not in merged:
            merged.append(name)
            if "env" not in sources:
                sources.append("env")
    profile = _read_json_or_none(own_profile_path(out_dir))
    file_names = []
    if isinstance(profile, dict):
        for key in ("names", "player_names", "own_names", "name"):
            file_names.extend(_split_names(profile.get(key)))
    for name in file_names:
        if name not in merged:
            merged.append(name)
            if "profile" not in sources:
                sources.append("profile")
    records = []
    if verify_records:
        try:
            records = own_names_from_store(out_dir)
        except Exception:                              # noqa: BLE001 - 读不了记录只降级
            records = []
    for name, key in records:
        if name not in merged:
            merged.append(name)
            if "verified_records" not in sources:
                sources.append("verified_records")
    return {"names": merged, "sources": sources, "path": own_profile_path(out_dir),
            "profile_present": isinstance(profile, dict),
            "records": [{"name": name, "record_key": key} for name, key in records]}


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
        # capture/ 历史守阵索引（load_capture_defenders 填）：name -> [ {...} ]
        # 只用于「回查不到时如实说明」，绝不拿它做模糊匹配
        self.capture_index = {}
        self.capture_files = []
        self.capture_warnings = []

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

    def lookup_history(self, name, summary=None, owned=None, limit=5):
        """按对手昵称回查 capture/ 历史守阵 → (候选列表, 说明)。

        与 `match()` 的区别：**只做回查与如实标注**，不把「当时的历史快照」当成「本场守阵」直接
        绑定。候选带文件名、采集时间、主精灵重叠度，由调用方决定要不要人工确认。
        """
        player = _text(name)
        result = {"name": player, "candidates": [], "note": None,
                  "files": len(self.capture_files),
                  "warnings": list(self.capture_warnings)}
        if not player:
            result["note"] = "没有对手玩家名，无法回查 capture 历史守阵"
            return [], result
        if name_is_owned(player, owned):
            result["note"] = "对手名 %r 落在己方白名单里，不做历史守阵回查（那是自己的守阵）" % player
            return [], result
        buckets = self.capture_index.get(player) or []
        if not buckets:
            result["note"] = ("capture/ 的 %d 个采集文件里没有玩家 %r 的守阵"
                              % (len(self.capture_files), player))
            return [], result
        opponent_races = set()
        for fighter in (summary or {}).get("fighters") or []:
            flags = fighter.get("identity_flags") or {}
            if flags.get("ics") is True:
                continue
            race = _as_int(fighter.get("race_id"))
            if race:
                opponent_races.add(int(race))
        rows = []
        for item in buckets:
            races = _defend_race_set(item.get("defend"))
            overlap = sorted(races & opponent_races)
            rows.append({
                "name": item.get("name"), "uid": item.get("uid"), "task": item.get("task"),
                "file": item.get("file"), "captured_time": item.get("captured_time"),
                "captured_ms": item.get("captured_ms"), "races": sorted(races),
                "overlap": overlap,
                "overlap_ratio": round(len(overlap) / float(len(races)), 4) if races else 0.0,
                "exact": bool(races and races == opponent_races),
                })
        rows.sort(key=lambda row: (-(row.get("captured_ms") or 0),
                                  -(row.get("overlap_ratio") or 0)))
        result["candidates"] = rows
        return rows[:limit], result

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


def _capture_time_of(path):
    """采集文件的时间戳（毫秒）与可读时间：优先 mtime，其次文件名里的 YYYYMMDD-HHMMSS。"""
    import re

    stamp = None
    match = re.search(r"(20\d{6})-(\d{6})", os.path.basename(str(path)))
    if match:
        try:
            parsed = datetime.datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S")
            stamp = int(parsed.timestamp() * 1000)
        except (ValueError, OSError, OverflowError):
            stamp = None
    try:
        file_ms = int(os.path.getmtime(str(path)) * 1000)
    except OSError:
        file_ms = None
    if stamp is None:
        stamp = file_ms
    return {"ms": stamp, "file_ms": file_ms, "iso": _iso_from_ms(stamp)}


def load_capture_defenders(capture_dir, log=None, owned=None, times=None):
    """从 capture/（arena_rank 的产出）建守阵池；目录不存在时返回空池 + 警告。

    这里只是一个**按 uid / 玩家名精确匹配**的索引，**不做**「按名字回查历史守阵」的启发式：
    对手昵称在 capture/ 里可能对上同名的另一个人，错配比缺失更糟。真正需要「按昵称回查」时走
    `find_capture_defenders()`（它要求同一文件里先有该玩家的守阵，且把文件名与采集时间写进来源）。
    """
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
                file_name = _text(defend.get("file"))
                # 来源写**文件名**（需求口径 defender_source = capture:<filename>；没有文件名时退回任务名），
                # 采集时间另存 captured_time，绝不伪造
                source = "capture:%s" % (file_name or key)
                entry = normalize_defender(message, source=source)
                entry["capture_task"] = key
                if file_name:
                    rel = file_name.split("capture/", 1)[-1].replace("/", os.sep)
                    info = (times or {}).get(file_name) or _capture_time_of(
                        os.path.join(os.path.abspath(capture_dir), rel))
                    entry["capture_file"] = file_name
                    entry["captured_time"] = info.get("iso")
                    entry["captured_ms"] = info.get("ms")
                if owned:
                    entry["owned"] = name_is_owned(defend.get("name"), owned)
                pool.add(entry, source=source)
            except Exception:                      # noqa: BLE001 - 单条坏数据只跳过
                skipped += 1
    if skipped and log:
        log("    守阵兜底：%d 条 capture 守阵无法归一，已跳过" % skipped)
    # 回查用索引：按玩家名归档（同一文件里的守阵快照，带文件名与采集时间）
    try:
        index = _capture_index(capture_dir, owned=owned)
    except Exception:                              # noqa: BLE001 - 索引失败只降级
        index = {"files": [], "defends": [], "warnings": []}
    pool.capture_files = list(index.get("files") or [])
    pool.capture_warnings = list(index.get("warnings") or [])
    for item in index.get("defends") or []:
        name = item.get("name")
        if not name:
            continue
        pool.capture_index.setdefault(name, []).append(item)
    return pool


def _capture_index(capture_dir, owned=None):
    """扫 capture/ 的守阵 → {"files": [...], "defends": [...], "warnings": [...]}（只读）。

    每条守阵带上 `file`（`capture/xxx.json` 显示名）与采集时间，供「按昵称回查」写明来源。
    """
    out = {"files": [], "defends": [], "warnings": []}
    if not capture_dir or not os.path.isdir(capture_dir):
        out["warnings"].append("capture 目录不存在：%s" % capture_dir)
        return out
    try:
        from aoqi_sim import arena
    except Exception as exc:                       # noqa: BLE001
        out["warnings"].append("arena 模块不可用：%s" % exc)
        return out
    try:
        data = arena.load(capture_dir)
    except Exception as exc:                       # noqa: BLE001
        out["warnings"].append("读取 %s 失败：%s" % (capture_dir, exc))
        return out
    out["warnings"].extend("capture：%s" % item for item in (data.get("warnings") or []))
    out["files"] = list(data.get("files") or [])
    cache = {}
    for task in data.get("tasks") or []:
        for defend in task.get("defends") or []:
            if not isinstance(defend, dict):
                continue
            file_name = _text(defend.get("file"))
            if file_name and file_name not in cache:
                rel = file_name.split("capture/", 1)[-1].replace("/", os.sep)
                cache[file_name] = _capture_time_of(os.path.join(
                    os.path.abspath(capture_dir), rel))
            info = cache.get(file_name) or {}
            out["defends"].append({
                "task": task.get("key"), "kind": task.get("kind"),
                "name": _text(defend.get("name")), "uid": _as_int(defend.get("uid")),
                "file": file_name, "captured_time": info.get("iso"),
                "captured_ms": info.get("ms"), "defend": defend,
                "owned": name_is_owned(defend.get("name"), owned) if owned else False,
            })
    return out


def _defend_race_set(defend):
    """守阵的主精灵种族集合（不含同格附属 `cepi`，与 lineup 口径一致）。"""
    races = set()
    for record in (defend or {}).get("pets") or []:
        if not isinstance(record, dict):
            continue
        race = _as_int(record.get("r"))
        if race:
            races.add(int(race))
    return races


def find_capture_defenders(capture_dir, player_name=None, summary=None, owned=None,
                           limit=5):
    """按对手昵称回查 `capture/*-rank-data.json` 里的历史守阵 → (候选列表, 说明)。

    **诚实红线**：capture/ 里的守阵是「当时那一刻」的快照，与战报的守阵未必一致。所以

    - 只按**玩家名精确相等**回查（没有 uid 就对不上，绝不按模糊相似乱配）；
    - 每个候选都列出文件名、采集时间、主精灵种族集合，以及与战报对手出战单位的**重叠度**；
    - 重叠度 100% 才叫「一致」，否则如实标注「不完全一致（守阵可能已换）」，绝不写成已核验。
    - 玩家名落在己方白名单里的守阵一律不当对手（那是自己的守阵）。
    """
    data = _capture_index(capture_dir, owned=owned)
    player = _text(player_name)
    result = {"name": player, "candidates": [], "files": data.get("files") or [],
              "warnings": list(data.get("warnings") or []), "note": None}
    if not player:
        result["note"] = "战报里没有可用的对手玩家名，无法按昵称回查 capture 守阵"
        return [], result
    opponent_races = set()
    for fighter in (summary or {}).get("fighters") or []:
        flags = fighter.get("identity_flags") or {}
        if flags.get("ics") is True:
            continue
        race = _as_int(fighter.get("race_id"))
        if race:
            opponent_races.add(int(race))
    hits = []
    for item in data.get("defends") or []:
        if item["name"] != player:
            continue
        if item.get("owned"):
            continue
        races = _defend_race_set(item.get("defend"))
        overlap = sorted(races & opponent_races)
        ratio = (len(overlap) / float(len(races))) if races else 0.0
        hits.append({
            "name": item["name"], "uid": item["uid"], "task": item["task"],
            "file": item["file"], "captured_time": item["captured_time"],
            "captured_ms": item["captured_ms"], "races": sorted(races),
            "overlap": overlap, "overlap_ratio": round(ratio, 4),
            "exact": bool(races and races == opponent_races),
            "defend": item.get("defend"),
        })
    hits.sort(key=lambda row: (-(row.get("captured_ms") or 0), -(row.get("overlap_ratio") or 0)))
    result["candidates"] = hits
    if not hits:
        result["note"] = ("capture/ 里没有玩家 %r 的守阵（%d 个采集文件里都找不到）"
                          % (player, len(data.get("files") or [])))
    return hits[:limit], result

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


def _last_target_hp(action):
    """一条 action 的 targets → {fighter_id: 报告生命}（只取 fighter 目标，None 目标跳过）。"""
    out = {}
    for target in (action or {}).get("targets") or []:
        if not isinstance(target, dict):
            continue
        if target.get("kind") not in (None, "fighter"):
            continue
        uid = _as_int(target.get("fighter_id"))
        hp = target.get("reported_hp")
        if uid is None or not isinstance(hp, (int, float)):
            continue
        out[uid] = float(hp)
    return out


def final_verdict(battle):
    """按逐条目标生命轨迹推「谁全灭」→ {winner, source, note, consistent, teams}。

    只是一次**交叉核对**：不覆盖战报 `win`，只在两者矛盾时让调用方降级为「未判定」并写明原因。
    「全灭」= 该队所有开场单位最后一次被记录的生命都 <= 0（没有记录的按存活算，宁可判不出）。
    """
    out = {"winner": None, "source": "last_reported_hp", "note": None, "consistent": None,
           "teams": {}}
    fighters = [item for item in (battle or {}).get("fighters") or [] if isinstance(item, dict)]
    if not fighters:
        out["note"] = "战报里没有开场单位快照，无法用终局生命核对"
        return out
    last = {}
    for action in (battle or {}).get("actions") or []:
        if isinstance(action, dict):
            last.update(_last_target_hp(action))
    teams = {}
    for fighter in fighters:
        team = _as_int(fighter.get("team_id"))
        uid = _as_int(fighter.get("fighter_id"))
        if team is None or uid is None:
            continue
        teams.setdefault(team, []).append((uid, last.get(uid)))
    wiped = []
    for team, rows in sorted(teams.items()):
        alive = 0
        unknown = 0
        for uid, hp in rows:
            if hp is None:
                unknown += 1
            elif hp > 0:
                alive += 1
        out["teams"][str(team)] = {"units": len(rows), "alive": alive, "unknown": unknown,
                                   "wiped": bool(rows) and alive == 0 and unknown == 0}
        if out["teams"][str(team)]["wiped"]:
            wiped.append(team)
    if len(wiped) == 1 and len(teams) == 2:
        # 全灭的一方是败者，胜者是另一支队伍（win = 获胜队伍号）
        survivors = [team for team in sorted(teams) if team != wiped[0]]
        out["winner"] = survivors[0]
        out["loser"] = wiped[0]
        out["note"] = ("按终局生命：队伍 %d 全灭，胜者应是队伍 %d"
                       % (wiped[0], survivors[0]))
    elif len(wiped) == 2:
        out["note"] = "按终局生命：双方都被判定为全灭，无法作为胜负依据"
    else:
        out["note"] = "按终局生命：没有队伍全灭（可能记录不完整），无法作为胜负依据"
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


def resolve_own_team(raw, own_team_ids=None, own_names=None):
    """我方队伍号 → (own_team_id, source, note)。

    顺序（只认确定性依据，绝不按「通常队 0 是我方」瞎猜）：

    1. `ownTeamIds`（Air 面板导出文件显式带）；
    2. 导出者昵称 `nn` 与某队玩家名**唯一**相等（面板回放的口径）；
    3. 己方玩家名白名单（`--own-name` / `AOQI_OWN_PLAYER_NAMES` / `.own_profile.json`）
       与某队玩家名**唯一**相等 —— 排位下行消息（`16_6_12` / `16_6_25` / `16_6_29`）
       没有 `nn` 也没有 `ownTeamIds`，这是排位 4 场能反推出我方队伍号的关键依据。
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
    teams = _team_players(raw)
    nickname = _text(raw.get("nn")) if isinstance(raw, dict) else ""
    if nickname:
        matched = [team["team_id"] for team in teams if nickname in team["names"]]
        if len(matched) == 1:
            return matched[0], "exporter_nickname", ("按导出者昵称 %r 唯一匹配到队伍 %d"
                                                     % (nickname, matched[0]))
        if len(matched) > 1:
            return None, "none", "导出者昵称 %r 同时出现在多支队伍里，判不出我方队伍号" % nickname
    names = _split_names(own_names)
    hits = {}
    for name in names:
        for team in teams:
            if name in team["names"]:
                hits.setdefault(team["team_id"], []).append(name)
    if len(hits) == 1:
        team_id = list(hits)[0]
        return (team_id, "own_player_name_match",
                "按己方玩家名 %s 唯一匹配到队伍 %d（本条消息没有 ownTeamIds/nn，用己方白名单反推）"
                % ("、".join(hits[team_id]), team_id))
    if len(hits) > 1:
        return None, "none", ("己方玩家名 %s 同时出现在多支队伍（%s）里，判不出我方队伍号"
                              % ("、".join(names), "、".join(str(key) for key in sorted(hits))))
    if not names:
        if nickname:
            return None, "none", "导出者昵称 %r 不在任何队伍的玩家名里，判不出我方队伍号" % nickname
        return None, "none", ("既没有 ownTeamIds、也没有导出者昵称 nn、也没有己方玩家名白名单"
                              "（--own-name / %s / %s），判不出我方队伍号"
                              % (OWN_NAMES_ENV, OWN_PROFILE_NAME))
    return None, "none", ("己方玩家名白名单（%s）不在任何队伍的玩家名里，判不出我方队伍号"
                          % "、".join(names))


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
    """战报里我方上阵精灵 → attacker_summary（缺阵型码时人工补码的原料）。

    **判不出我方队伍号时返回空列表**（附中文说明）：此前会把两支队伍的单位混进「我方上阵」，
    既污染人工补码的原料，也会让 backfill-code 的出战主精灵核验把对手算成自己。
    """
    fighters = []
    if own_team_id is None:
        return {"team_id": None, "player_name": "", "hero_skill": None, "formation_id": None,
                "fighter_count": 0, "fighters": [],
                "note": "判不出我方队伍号（缺 ownTeamIds 与己方玩家名白名单），不把两支队伍混进我方上阵"}
    for fighter in battle.get("fighters") or []:
        if not isinstance(fighter, dict):
            continue
        if _as_int(fighter.get("team_id")) != int(own_team_id):
            continue
        position = fighter.get("position") or {}
        # battle_report 的 identity_flags 只覆盖 ias/ibs/ics/is；icr（猎手/替身，客户端
        # FighterInfo.isChaser）只在 is_chaser 里 —— 不补进这里，核验就永远看不到 icr 标记，
        # 会把 icr 单位当成同格的第二只主精灵（2026-11-29 实机误拒的根因之一）。
        flags = dict(fighter.get("identity_flags") or {})
        if "icr" not in flags:
            if fighter.get("is_chaser") is not None:
                flags["icr"] = fighter.get("is_chaser")
            elif isinstance(fighter.get("raw"), dict) and "icr" in fighter["raw"]:
                flags["icr"] = fighter["raw"].get("icr")
        fighters.append({
            "fighter_id": _as_int(fighter.get("fighter_id")),
            "race_id": _as_int(fighter.get("race_id")),
            "name": _text(fighter.get("name")),
            "slot": slot_from_xy(position.get("x"), position.get("y")),
            "cell": {"x": _as_int(position.get("x")), "y": _as_int(position.get("y"))},
            "identity_flags": flags,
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


# 图鉴 → {raceId(int): 记录} 的进程内缓存：base_race_of 要 int 键，而官方图鉴是 str 键。
# 键用 id(dict) 并在值里强引用该字典（避免回收后 id 复用），一次进程只会有一两份图鉴。
_DICT_PETS_CACHE = {}


def _dict_pets_by_id(dictionary):
    """官方图鉴（str 键）→ {int(raceId): 记录}；空图鉴返回 {}。"""
    if not isinstance(dictionary, dict) or not dictionary:
        return {}
    key = id(dictionary)
    cached = _DICT_PETS_CACHE.get(key)
    if cached is not None and cached[0] is dictionary:
        return cached[1]
    by_id = {}
    for table_key, record in dictionary.items():
        if not isinstance(record, dict):
            continue
        race = _as_int(record.get("raceId") or table_key)
        if race is None or race <= 0:
            continue
        by_id[int(race)] = record
    _DICT_PETS_CACHE[key] = (dictionary, by_id)
    return by_id


def _base_race_of(dictionary, race):
    """皮肤 raceId → 本体 raceId（沿 groupRaceId 链到根）；图鉴不可用/查不到时原样返回。"""
    value = _as_int(race)
    if value is None:
        return None
    by_id = _dict_pets_by_id(dictionary)
    if not by_id:
        return int(value)
    return formation_code.base_race_of(by_id, int(value))


def _base_slots(slots, dictionary):
    """{格子: raceId} → ({格子: 本体 raceId}, 归一化记录列表)；无图鉴时原样返回。"""
    by_id = _dict_pets_by_id(dictionary)
    if not by_id:
        return dict(slots), []
    out = {}
    normalized = []
    for slot, race in slots.items():
        base = formation_code.base_race_of(by_id, int(race))
        out[slot] = base
        if base != race:
            normalized.append({"slot": slot, "skin": race, "base": base})
    return out, normalized


def _normalization_note(dictionary, report_notes, code_notes=None):
    """皮肤→本体归一化的中文说明（写进 verify 明细，如实记录换了什么）。"""
    code_notes = list(code_notes or [])
    if not _dict_pets_by_id(dictionary):
        return "图鉴不可用：未做皮肤→本体归一化，按战报原始 raceId 直接比对"
    if not report_notes and not code_notes:
        return "图鉴已加载：本场没有需要归一的皮肤号"
    parts = []
    for item in list(report_notes)[:8]:
        parts.append("%d 号格 %s→%s" % (item["slot"], item["skin"], item["base"]))
    for item in code_notes[:4]:
        parts.append("%d 号格代码 %s→%s" % (item["slot"], item["skin"], item["base"]))
    return "战报 raceId 已按图鉴归到本体（皮肤→本体）：" + "、".join(parts)


def _battle_slot_races(summary, dictionary=None):
    """attacker_summary → ({格子: 本体种族}, 问题列表)；同格多单位时判为歧义。

    口径：`ias`（克隆）/`ibs`（后登场）/`icr`（猎手/替身）不占阵型格，一律排除；
    `ics`（契约/召唤）**保留**——背包阵型帧的 `ps` 里契约精灵按独立格写（`a` 关联不一定齐），
    与 `_summary_main_races` 的「主精灵核验」口径不同，这里不能按主精灵过滤。
    有图鉴时先把皮肤 raceId 归到本体，免得「背包阵型写本体、战报写皮肤」被误判成不一致。
    """
    slots = {}
    problems = []
    for fighter in summary.get("fighters") or []:
        flags = fighter.get("identity_flags") or {}
        if any(flags.get(key) is True for key in ("ias", "ibs", "icr")):
            continue
        slot = fighter.get("slot")
        race = fighter.get("race_id")
        if slot is None:
            problems.append("单位 %s 缺少可用坐标（x/y），无法定位格子" % fighter.get("fighter_id"))
            continue
        if race is None or race <= 0:
            problems.append("单位 %s 缺少 raceId，无法写进 ps" % fighter.get("fighter_id"))
            continue
        base = _base_race_of(dictionary, race)
        if slot in slots:
            if slots[slot] != base:
                problems.append("格子 %d 上有多个本体种族（%d 与 %d，通常是同格的神使/附属），"
                                "无法无歧义还原 ps" % (slot, slots[slot], base))
            continue
        slots[slot] = base
    return slots, problems


def _summary_main_races(summary, dictionary=None):
    """attacker_summary 的**出战主精灵**集合 → ({格子: 本体种族}, 问题列表, 归一化记录, 原始格子)。

    「主精灵」= 战报里**不是**契约/召唤精灵（`ics`）、**不是**开战后登场的克隆体（`ias`）或
    天觉一类（`ibs`）、也**不是**猎手/替身类附加单位（`icr`）的单位：这些才是阵型码 `ps` 里
    真正占格的主人。契约/召唤精灵在代码里也占格，但战报分不清它是哪一格契约的；克隆/召唤
    登场与本场猎手/替身更是不占阵型格。所以核验**只比主精灵**（与反编器 `_slots_of_cts` 同一
    口径）；同格多主精灵时判为歧义。

    有图鉴时把战报 raceId 沿 groupRaceId 归到本体（阵型码按规范写本体，战报写的是穿皮肤后
    的 raceId），并把「哪个格子换了什么」放进归一化记录，供 verify 如实留档；无图鉴时平滑
    回退成直接比对。
    """
    slots = {}
    problems = []
    normalized = []
    raw_slots = {}
    for fighter in summary.get("fighters") or []:
        flags = fighter.get("identity_flags") or {}
        if any(flags.get(key) is True for key in ("ias", "ibs", "icr", "ics")):
            continue
        slot = fighter.get("slot")
        race = fighter.get("race_id")
        if slot is None:
            problems.append("单位 %s 缺少可用坐标（x/y），无法定位格子" % fighter.get("fighter_id"))
            continue
        if race is None or race <= 0:
            problems.append("单位 %s 缺少 raceId" % fighter.get("fighter_id"))
            continue
        base = _base_race_of(dictionary, race)
        raw_slots.setdefault(slot, race)
        if base != race:
            normalized.append({"slot": slot, "skin": race, "base": base})
        if slot in slots and slots[slot] != base:
            problems.append("格子 %d 上有多个主精灵本体种族（%d 与 %d），无法无歧义核验"
                            % (slot, slots[slot], base))
            continue
        slots[slot] = base
    return slots, problems, normalized, raw_slots


def formation_main_races(code):
    """阵型码 → (我方主精灵 {格子: 种族}, 解码结果, 问题)；解码失败抛 ExportError。

    主精灵 = `ps` 里没有被 `a`（关联精灵）引用的条目 —— 与 `_formation_slot_races` 同一口径。
    """
    text = _text(code)
    if not text:
        raise ExportError("阵型代码为空", EXIT_INVALID)
    try:
        decoded = formation_code.decode(text)
    except Exception as exc:                       # noqa: BLE001 - 统一成参数错误
        raise ExportError("阵型代码无法解码（%s）：%s" % (type(exc).__name__, exc), EXIT_INVALID)
    return _formation_slot_races(decoded), decoded, []


def verify_code_against_summary(code, summary, dictionary=None, cache_dir=None):
    """阵型码 ↔ 战报我方出战主精灵核验 → (是否一致, 核验明细 dict)。

    **诚实红线**：只有主精灵的「格子→本体种族」逐格完全相同才算一致；不一致、或战报/代码任何
    一侧有歧义（同格多个主精灵、缺坐标、缺 raceId）都算不通过，并把差异逐条写进明细。

    皮肤 vs 本体：阵型码按官方规范写**本体 raceId**，而战报 `cts[].raceId` 是穿皮肤后的
    raceId。图鉴可用时双方都先经 `formation_code.base_race_of` 归到本体再比对（归一化说明
    写进 detail 的 normalized / normalization_note）；图鉴不可用时平滑回退成直接比对。
    """
    detail = {"ok": False, "code_ok": False, "code_slots": {}, "report_slots": {},
              "report_slots_raw": {}, "normalized": [], "normalization_note": None,
              "dictionary_available": None, "diff": [], "problems": [],
              "code_hero": None, "report_hero": None}
    if dictionary is None:
        # 核验本身也要图鉴：调用方没传时走进程内单例（离线读一次 cache/，不联网）
        dictionary, _summoners = official_sources(cache_dir)
    detail["dictionary_available"] = bool(_dict_pets_by_id(dictionary))
    try:
        code_slots, decoded, problems = formation_main_races(code)
    except ExportError as exc:
        detail["problems"].append(str(exc))
        return False, detail
    detail["code_ok"] = True
    code_slots, code_normalized = _base_slots(code_slots, dictionary)
    detail["code_slots"] = dict((str(key), value) for key, value in code_slots.items())
    detail["problems"].extend(problems)
    combo = decoded.get("sc") if isinstance(decoded, dict) else None
    if isinstance(combo, dict) and isinstance(combo.get("h"), dict):
        detail["code_hero"] = _as_int(combo["h"].get("i"))
    report_slots, report_problems, normalized, raw_slots = _summary_main_races(
        summary or {}, dictionary)
    detail["report_slots"] = dict((str(key), value) for key, value in report_slots.items())
    detail["report_slots_raw"] = dict((str(key), value) for key, value in raw_slots.items())
    detail["normalized"] = ([dict(item, side="report") for item in normalized]
                            + [dict(item, side="code") for item in code_normalized])
    detail["normalization_note"] = _normalization_note(dictionary, normalized, code_normalized)
    detail["problems"].extend(report_problems)
    detail["report_hero"] = _as_int((summary or {}).get("hero_skill"))
    for slot in sorted(set(code_slots) | set(report_slots)):
        left, right = code_slots.get(slot), report_slots.get(slot)
        if left != right:
            detail["diff"].append({"slot": slot, "code": left, "report": right,
                                   "report_raw": raw_slots.get(slot)})
    if detail["problems"]:
        return False, detail
    if not report_slots:
        detail["problems"].append("战报里没有可用的我方主精灵，无法核验")
        return False, detail
    if detail["diff"]:
        return False, detail
    if detail["code_hero"] is not None and detail["report_hero"] is not None \
            and detail["code_hero"] != detail["report_hero"]:
        detail["problems"].append("英雄技不一致：代码 %s / 战报 %s"
                                  % (detail["code_hero"], detail["report_hero"]))
        return False, detail
    detail["ok"] = True
    return True, detail


def format_verify_detail(detail):
    """核验明细 → 一行中文（写进 note / 告警）。"""
    detail = detail or {}
    parts = []
    for item in (detail.get("diff") or [])[:6]:
        raw = item.get("report_raw")
        got = item.get("report")
        if raw is not None and raw != got:
            got = "%r（皮肤号 %r）" % (got, raw)
        parts.append("%s 号格 代码=%r 战报=%s" % (item.get("slot"), item.get("code"), got))
    for problem in (detail.get("problems") or [])[:4]:
        parts.append(str(problem))
    note = detail.get("normalization_note")
    if note and (detail.get("normalized") or not detail.get("dictionary_available")):
        parts.append(note)
    return "；".join(parts)


def name_is_owned(value, owned):
    """玩家名是否属于己方白名单（`owned` 可以是名字集合或 {"names": [...]}）。"""
    names = owned.get("names") if isinstance(owned, dict) else owned
    player = _text(value)
    if not player or not names:
        return False
    return player in set(_split_names(names))


def load_active_code(out_dir):
    """读我方当前出战阵型码文件 → dict 或 None（读不了/格式不对都返回 None + 原因）。

    返回 {"code", "scene", "updated_at", "source", "path", "problem"}；`problem` 非空表示文件在
    但内容不可用（调用方照实写进告警，不静默忽略）。
    """
    path = active_code_path(out_dir)
    if not os.path.isfile(path):
        return None
    data = _read_json_or_none(path)
    if not isinstance(data, dict):
        return {"path": path, "problem": "文件不是合法 JSON 对象：%s" % path}
    code = _text(data.get("code"))
    out = {"path": path, "code": code, "scene": data.get("scene"),
           "updated_at": data.get("updated_at"), "source": data.get("source")}
    if not code:
        out["problem"] = "%s 里没有 code 字段" % ACTIVE_CODE_NAME
        return out
    try:
        formation_code.decode(code)
    except Exception as exc:                       # noqa: BLE001
        out["problem"] = ("%s 里的阵型码无法解码（%s：%s）"
                          % (ACTIVE_CODE_NAME, type(exc).__name__, exc))
    return out


def write_active_code(out_dir, code, scene=None, source="web", timestamp=None):
    """写我方当前出战阵型码（原子写）→ 归一后的 payload；非法阵型码抛 ExportError。

    只接受能 `formation_code.decode` 解出的内部格式（AQ…LEGEND）；场景认不出时写 None，
    不猜。服务端（webserver）与命令行共用这一个写入口。
    """
    text = _text(code)
    if not text:
        raise ExportError("缺少阵型代码（code）", EXIT_INVALID)
    try:
        decoded = formation_code.decode(text)
    except Exception as exc:                       # noqa: BLE001
        raise ExportError("阵型代码无法解码（%s）：%s" % (type(exc).__name__, exc), EXIT_INVALID)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "kind": ACTIVE_CODE_KIND,
        "code": text,
        "scene": normalize_scene_key(scene),
        "scene_raw": None if scene is None else str(scene),
        "updated_at": timestamp or _now_iso(),
        "source": _text(source) or "unknown",
        "main_count": len(_formation_slot_races(decoded)),
    }
    _atomic_write_json(active_code_path(out_dir), payload)
    return payload


def resolve_code_from_active(battle_summary, out_dir, scene=None, dictionary=None, cache_dir=None):
    """出战阵型码文件 → (code, source, self_check, note, verify)；不绑定返回 (None, ..., 原因)。

    **一致才绑定**：主精灵格子→本体种族逐格相同（英雄技也一致）才回传 code，来源标
    `active_code_verified`；不一致一律拒绑并把差异写进 note（调用方再落到 warnings）。
    皮肤 vs 本体统一走 `verify_code_against_summary`（内部按图鉴归一，说明写进 verify）。
    """
    info = load_active_code(out_dir)
    if info is None:
        return None, "none", None, "没有 %s（先在推荐页复制我方出战阵型码，或跑 backfill-code 补录）" % ACTIVE_CODE_NAME, None
    if info.get("problem"):
        return None, "none", None, info["problem"], None
    code = info.get("code")
    ok, detail = verify_code_against_summary(code, battle_summary, dictionary=dictionary,
                                             cache_dir=cache_dir)
    if not ok:
        return None, "none", None, (
            "%s 里的阵型码与本场战报我方出战主精灵不一致，拒绝绑定（%s）"
            % (ACTIVE_CODE_NAME, format_verify_detail(detail) or "主精灵集合不同")), detail
    scene_hint = normalize_scene_key(info.get("scene"))
    if scene is not None and scene_hint is not None and scene_hint != scene:
        return None, "none", None, (
            "%s 记录的场景是 %s，与本场 %s 不同，拒绝绑定"
            % (ACTIVE_CODE_NAME, scene_hint, scene)), detail
    check = formation_self_check(code, formation_code.decode(code))
    skin_note = ""
    if detail.get("normalized"):
        skin_note = "（战报皮肤号已按图鉴归到本体 %d 格）" % len(
            [item for item in detail["normalized"] if item.get("side") != "code"])
    note = ("出战阵型码（%s，更新于 %s）与本场我方出战主精灵逐格一致（英雄技 %r），自动绑定%s"
            % (info.get("source") or "unknown", info.get("updated_at") or "未知",
               detail["report_hero"], skin_note))
    return code, "active_code_verified", check, note, detail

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



# ---------------------------------------------------------------- 战报反编我方进攻阵型
#
# 口径（2026-11-29，14 场真实战报逐场核对 + 客户端 SWF 说明）：
#   - `raw.or.team[own].players[0].cts[]` 的 `id` 与 output/roster.json 的 instance_id 相等；
#   - `ias`/`ibs` 真 = 开战后登场/克隆，`icr` 真 = 猎手/替身类附加单位，**都不占阵型格**；
#   - `ics` 真 = 契约/召唤精灵，**占自己的格**（官方对象只写在召唤者的 `a` 里，`ar=1`）；
#   - 战报**没有**阵型加成 `a`、**没有**生效通灵技 `sc.p`、**没有**元能技 `sc.ts`：一律留缺省。


# 官方资源（图鉴 / 召唤表）的**进程内单例**：反编与核验每次都要用，而离线读一遍 SWF 本机约 4.5 秒。
# 所以在 _official_sources 外面加一层缓存：同一个 cache_dir 只解析一次，失败也缓存（不在每帧/每场重试）。
_OFFICIAL_CACHE = {}
_OFFICIAL_CACHE_LOCK = threading.RLock()
# 官方携带表 CarryConfigXML（同一次 load_sources 顺带取出；反编补「同格神使」要用）
_OFFICIAL_CARRY = {}
_CARRY_UNSET = object()


def reset_official_sources(cache_dir=None):
    """清空进程内官方资源缓存（单测用来模拟「重新加载 / 资源不可用」）。"""
    with _OFFICIAL_CACHE_LOCK:
        if cache_dir is None:
            _OFFICIAL_CACHE.clear()
            _OFFICIAL_CARRY.clear()
        else:
            key = os.path.abspath(str(cache_dir))
            _OFFICIAL_CACHE.pop(key, None)
            _OFFICIAL_CARRY.pop(key, None)


def official_sources(cache_dir=None, log=None):
    """离线读官方资源 → (dictionary, summoners)；进程内只解析一次（线程安全）。

    只读本地 `cache/`（`offline_fetch`），**不联网**、不在每帧扫描时重读 SWF。
    `reconstruct_attacker_code`、核验函数与 `LiveSession` 都默认走这里，
    调用方不再需要手动传 dictionary / summoners。
    """
    key = os.path.abspath(str(cache_dir or DEFAULT_CACHE_DIR))
    with _OFFICIAL_CACHE_LOCK:
        cached = _OFFICIAL_CACHE.get(key)
        if cached is not None:
            return cached["dictionary"], cached["summoners"]
        dictionary, summoners = _official_sources(key, log=log)
        _OFFICIAL_CACHE[key] = {"dictionary": dictionary, "summoners": summoners}
        return dictionary, summoners


def official_carry(cache_dir=None):
    """离线读官方携带表 CarryConfigXML（进程内单例；与 official_sources 同一次 load_sources）。

    返回 build_carry 的列表（type 4=神使 / 8=天觉召唤 / 16=书灵）或 None（资源不可用）。
    资源不可用时**不谎报为空表**：调用方按「无法确认，保守不补」处理。
    """
    key = os.path.abspath(str(cache_dir or DEFAULT_CACHE_DIR))
    with _OFFICIAL_CACHE_LOCK:
        value = _OFFICIAL_CARRY.get(key, _CARRY_UNSET)
    if value is _CARRY_UNSET:
        # 还没加载过：走一次 official_sources（它会把携带表写进缓存；失败也写 None，不在每场重试）
        official_sources(key)
        with _OFFICIAL_CACHE_LOCK:
            value = _OFFICIAL_CARRY.setdefault(key, None)
    return value

def _reconstruct_sources(options, warnings=None):
    """Options 上的官方资源 → (dictionary, summoners)；没传时按需离线加载（只读缓存）。

    一次导入/采集里只探测一次（结果缓存在 options 上，进程内另有 official_sources 单例）。
    加载失败只写一条告警并返回 (None, None)：反编照样能做 decode/encode/官方口径自检，
    只是跳过反向试装配、有契约精灵时放弃反编（诚实降级，不拼半成品码）。
    `load_sources=False` 可显式关闭（`--no-load-sources` / 单测想验证降级路径时）。
    """
    dictionary = getattr(options, "dictionary", None)
    summoners = getattr(options, "summoners", None)
    if dictionary is not None and summoners is not None:
        return dictionary, summoners
    if getattr(options, "_reconstruct_probed", False):
        return dictionary, summoners
    if not getattr(options, "load_sources", True):
        return dictionary, summoners
    options._reconstruct_probed = True
    cache_dir = getattr(options, "cache_dir", None) or DEFAULT_CACHE_DIR
    loaded_dictionary, loaded_summoners = official_sources(cache_dir)
    if dictionary is None:
        dictionary = loaded_dictionary
    if summoners is None:
        summoners = loaded_summoners
    options.dictionary = dictionary
    options.summoners = summoners
    if dictionary is None and isinstance(warnings, list):
        note = ("官方资源不可用（%s），战报反编只做 decode/encode 自检，且不尝试有契约精灵的场次"
                % cache_dir)
        if note not in warnings:
            warnings.append(note)
    return dictionary, summoners


def _reconstruct_fail(reason, warnings, missing, source_fields, verify):
    """反编失败 → 统一结构（`code=None`，原因写进 warnings 第一条）。"""
    warnings.insert(0, reason)
    return {"code": None, "decoded": None, "source_fields": source_fields,
            "missing_fields": missing, "warnings": warnings, "verify": verify, "ok": False,
            "source": formation_code.RECONSTRUCT_SOURCE, "failure": reason}


def _newest_pet_update(cache_dir):
    """缓存里最新的一份图鉴增量表（petdictionarydataupdate~*.swf）→ 路径或 None。

    版本清单（start.xml → versiondata）记录的是**上一次联网时**的版本；游戏热更新会在 cache/
    里留下更新的图鉴增量表（本机实测 2026-11-27 的增量表比 start.xml 指向的 11-20 版新）。
    皮肤→本体归一只需要这一张表的 groupRaceId，所以按文件修改时间取最新一份做**补充**；
    不换技能表 / 面板等其他资源，也不改版本清单本身的选择结果。
    """
    pattern = os.path.join(str(cache_dir or DEFAULT_CACHE_DIR), "play", "pet",
                           "petdictionarydataupdate~*.swf")
    candidates = []
    for path in glob.glob(pattern):
        try:
            candidates.append((os.path.getmtime(path), path))
        except OSError:
            continue
    if not candidates:
        return None
    candidates.sort()
    return candidates[-1][1]


def _augment_dictionary(dictionary, interfaces_bytes, cache_dir, log):
    """把缓存里最新的图鉴增量表合并进版本清单图鉴（只补 raceId 记录；失败只降级）。"""
    path = _newest_pet_update(cache_dir)
    if not dictionary or not path or not interfaces_bytes:
        return dictionary
    try:
        from aoqi_client.extract import create_param_names, extract_pets
        names = create_param_names(interfaces_bytes)
        with open(path, "rb") as stream:
            extra = extract_pets(stream.read(), names)
    except Exception as exc:                       # noqa: BLE001 - 增量表坏只降级
        log("  提示：图鉴增量表 %s 解析失败，皮肤→本体按版本清单图鉴处理（%s）"
            % (os.path.basename(path), exc))
        return dictionary
    merged = dict(dictionary)
    changed = 0
    for key, record in extra.items():
        if not isinstance(record, dict):
            continue
        race = _as_int(record.get("raceId") or key)
        if race is None or race <= 0:
            continue
        merged[str(race)] = record
        changed += 1
    if changed:
        log("  图鉴补充：%s 合并 %d 条（皮肤→本体用最新增量表）"
            % (os.path.basename(path), changed))
    return merged


def _official_sources(cache_dir=None, log=None):
    """离线读官方资源 → (dictionary, summoners)；不可用时返回 (None, None) 并把原因写进 log。

    只读 `cache/` 里已经下载好的 SWF（`aoqi_client.resources.offline_fetch`），**不联网**：
    反编只需要图鉴（本体归组）与召唤表（契约归属），拿不到就诚实降级（不做反向试装配、
    有契约精灵时直接放弃反编）。这是**不缓存**的原始读法；正常调用请走 official_sources()。
    """
    log = log or (lambda *_args: None)
    cache_dir = cache_dir or DEFAULT_CACHE_DIR
    try:
        from aoqi_client.resources import offline_fetch
        from aoqi_sim.sources import KEYS, load_sources
        resources = offline_fetch(cache_dir, keys=KEYS, log=lambda *_args: None)
        src = load_sources(resources.files)
    except Exception as exc:                       # noqa: BLE001 - 资源不可用只降级，不中断采集
        log("  提示：官方资源不可用（%s：%s），战报反编只做 decode/encode 自检"
            % (type(exc).__name__, exc))
        return None, None
    dictionary = src.get("dictionary") or None
    dictionary = _augment_dictionary(dictionary, (resources.files or {}).get("interfaces"),
                                     cache_dir, log)
    summoners = ((src.get("summon_coeffs") or {}).get("summoners")) or None
    # 携带表（CarryConfigXML）：反编补「同格神使」时要用；与图鉴同一次解析，不额外读 SWF。
    with _OFFICIAL_CACHE_LOCK:
        _OFFICIAL_CARRY[os.path.abspath(str(cache_dir))] = src.get("carry")
    return dictionary, summoners


# ================================================================ 同格神使补全（SIM-4）
#
# 战报里「同一格两只非 ics/非 ibs 单位」的常见形态是神使（CarryConfigXML type=4）：它不占阵型格、
# 没有独立 ps 条目，旧反编把它排除（icr=真 时归到猎手/替身），于是我方少一只真实单位
# （bi_44822489160 的 0:2236 心动喵游·正理 366 万血）。这里在反编成功后按官方携带表判定第二只是否
# 神使：是就写 ar=2 挂到该格主精灵的 a 上；书灵不创建战斗单位（同一份官方表 type=16 的原文口径），
# 只记 warning；携带表不可用 / 判定不出时保持保守并写 warning，绝不猜。
SAME_SLOT_EXCLUDED_FLAGS = ("ics", "ibs", "ias")


def _battle_fighters_of(battle):
    """战报 → fighters 列表（兼容 battle-inspection 的 battles[0] 与顶层）。"""
    if not isinstance(battle, dict):
        return []
    if isinstance(battle.get("fighters"), list):
        return battle["fighters"]
    for item in battle.get("battles") or []:
        if isinstance(item, dict) and isinstance(item.get("fighters"), list):
            return item["fighters"]
    return []


def _fighter_slot(fighter):
    """战报 fighter → 格子编号（优先显式 slot，其次 position，与 inputs.slot_from_xy 同口径）。"""
    slot = _as_int(fighter.get("slot"))
    if slot is not None:
        return slot
    position = fighter.get("position")
    if isinstance(position, dict):
        return slot_from_xy(position.get("x"), position.get("y"))
    return None


def _same_slot_second_units(battle, own_team_id):
    """战报 → {格号: [fighter, …]}：只收「同格第二只」候选（排除契约/召唤、开战后登场、克隆）。"""
    grouped = {}
    for fighter in _battle_fighters_of(battle):
        if not isinstance(fighter, dict):
            continue
        if _as_int(fighter.get("team_id")) != own_team_id:
            continue
        flags = fighter.get("identity_flags") or {}
        if any(flags.get(name) is True for name in SAME_SLOT_EXCLUDED_FLAGS):
            continue
        slot = _fighter_slot(fighter)
        if slot is None:
            continue
        grouped.setdefault(slot, []).append(fighter)
    return dict((slot, rows) for slot, rows in grouped.items() if len(rows) > 1)


def _carry_kind_of(carry, owner_race, carried_race):
    """官方携带表 → 携带种类（type 4=神使 / 8=天觉召唤 / 16=书灵）；表不可用或查不到返回 None。"""
    from aoqi_sim.carry import carry_kind
    return carry_kind({"carry": carry}, owner_race, carried_race)

def _refresh_reconstruction_verify(result, pets, dictionary, warnings):
    """同格神使写进代码后重算反编自检（decode/往返/官方口径/反向试装配）。"""
    code = formation_code.encode(result["decoded"])
    decoded = formation_code.decode(code)
    verify = dict(result.get("verify") or {})
    verify["decode_ok"] = True
    try:
        verify["encode_round_trip"] = (formation_code.encode(decoded) == code)
    except formation_code.FormationCodeError:
        verify["encode_round_trip"] = False
    try:
        game_obj, game_warnings = formation_code.to_game(decoded)
        parsed = formation_code.game_parse(formation_code.game_encode(game_obj))
        verify["game_parse_ok"] = bool(parsed.get("ok"))
        verify["game_parse_errors"] = list(parsed.get("errors") or [])[:5]
        if game_warnings:
            verify["game_notes"] = list(game_warnings)[:5]
    except Exception as exc:                       # noqa: BLE001 - 自检失败只记录
        verify["game_parse_ok"] = False
        verify["game_parse_error"] = "%s：%s" % (type(exc).__name__, exc)
    ok = bool(verify["decode_ok"] and verify["encode_round_trip"] and verify["game_parse_ok"])
    if dictionary:
        entries = dict((entry.get("p"), entry) for entry in decoded.get("ps") or []
                       if isinstance(entry, dict) and _as_int(entry.get("p")) is not None)
        slot_ok, rows, diff = formation_code._verify_slots_by_build(
            decoded, pets or [], dictionary, entries, warnings,
            unverified_slots=verify.get("unverified_slots") or [])
        verify["build_slots_ok"] = slot_ok
        verify["slot_match"] = rows
        verify["slot_diff"] = diff
        ok = ok and slot_ok
    result.update({"code": code, "decoded": decoded, "verify": verify, "ok": ok})
    return result


def attach_same_slot_carries(result, battle, own_team_id, dictionary=None, carry=None, pets=None):
    """反编结果补「同格神使」→ 已补列表；就地更新 result 的 code/decoded/verify/ok。

    判定依据只有一份：官方 CarryConfigXML（精确 raceId 优先，其次按本体）。
    - type=4（神使）：写 ar=2、a={p: 本格, r: 附属本体}，保留单位；
    - type=16（书灵）：**不创建战斗单位**，只记 warning，不改代码；
    - 其他/查不到/携带表不可用/同格超过 2 只/代码该格没有主精灵：保守不动 + warning。
    """
    warnings = result.setdefault("warnings", [])
    if not result.get("decoded") or not result.get("code"):
        return []
    if carry is None:
        warnings.append("同格附属判定：官方携带表 CarryConfigXML 不可用，保守不补（只按原反编结果）")
        return []
    grouped = _same_slot_second_units(battle, own_team_id)
    if not grouped:
        return []
    ps = dict((_as_int(entry.get("p")), entry) for entry in result["decoded"].get("ps") or []
              if isinstance(entry, dict) and _as_int(entry.get("p")) is not None)
    owned_bases = None
    if isinstance(pets, list) and pets:
        owned_bases = set()
        for pet in pets:
            if not isinstance(pet, dict):
                continue
            base = _base_race_of(dictionary, pet.get("race_id"))
            if base is not None:
                owned_bases.add(base)
    applied = []
    for slot in sorted(grouped):
        fighters = grouped[slot]
        entry = ps.get(slot)
        if entry is None:
            warnings.append("%d 号格战报有 %d 只同格单位，但反编代码这一格没有主精灵，无法补同格附属"
                            % (slot, len(fighters)))
            continue
        if "a" in entry:
            warnings.append("%d 号格反编代码已有契约/召唤关联，不再补同格附属（避免覆盖）" % slot)
            continue
        if len(fighters) > 2:
            warnings.append("%d 号格战报有 %d 只同格候选，无法唯一确定附属，保守不补" % (slot, len(fighters)))
            continue
        owner_base = _as_int(entry.get("r"))
        owner_skin = _as_int(entry.get("f")) or owner_base
        owner = None
        for fighter in fighters:
            race = _as_int(fighter.get("race_id"))
            if race in (owner_base, owner_skin) or _base_race_of(dictionary, race) == owner_base:
                owner = fighter
                break
        if owner is None:
            warnings.append("%d 号格代码主精灵本体 %r 与战报同格的两只都对不上，无法判定主/附"
                            % (slot, owner_base))
            continue
        other = fighters[0] if fighters[0] is not owner else fighters[1]
        kinds = [(owner.get("race_id"), other.get("race_id"))]
        kinds.append((_base_race_of(dictionary, owner.get("race_id")),
                      _base_race_of(dictionary, other.get("race_id"))))
        kind = None
        for owner_race, carried_race in kinds:
            kind = _carry_kind_of(carry, owner_race, carried_race)
            if kind is not None:
                break
        if kind is None:
            warnings.append("%d 号格同格第二只 %s（%s）不在官方携带表里，无法确认为神使，保守不补"
                            % (slot, other.get("name") or other.get("race_id"), other.get("race_id")))
            continue
        if kind == "书灵":
            warnings.append("%d 号格同格第二只 %s 是书灵（CarryConfigXML type=16）：书灵不创建战斗单位，"
                            "不补作战单位" % (slot, other.get("name") or other.get("race_id")))
            continue
        if kind != "神使":
            warnings.append("%d 号格同格第二只 %s 的携带种类是 %s，不是神使，保守不补"
                            % (slot, other.get("name") or other.get("race_id"), kind))
            continue
        carried_base = _base_race_of(dictionary, other.get("race_id"))
        if owned_bases is not None and carried_base not in owned_bases:
            warnings.append("%d 号格同格神使 %s（本体 %s）不在背包快照里，补进代码会让反向试装配无从核对，"
                            "保守不补" % (slot, other.get("name") or other.get("race_id"), carried_base))
            continue
        link = {"p": slot, "r": carried_base}
        skin = _as_int(other.get("race_id"))
        if skin is not None and skin != carried_base:
            link["f"] = skin
        entry["a"] = link
        entry["ar"] = formation_code.GAME_LINK_CARRY
        applied.append({"slot": slot, "owner_race": owner_skin, "carried_race": skin,
                        "carried_base_race": carried_base, "kind": kind,
                        "source": "CarryConfigXML type=4（神使）"})
        warnings.append("%d 号格按官方携带表补同格神使：%s（race %s，本体 %s）ar=2"
                        % (slot, other.get("name") or "", skin, carried_base))
    if applied:
        _refresh_reconstruction_verify(result, pets, dictionary, warnings)
    return applied

def reconstruct_attacker_code(battle, own_team_id, roster_path=None, dictionary=None, summoners=None,
                              log=None, cache_dir=None, carry=None):
    """战报 → 我方进攻阵型码（`formation_code.reconstruct_attacker_formation_code` 的薄包装）。

    `roster_path` 不存在或读不了时返回失败结构（缺背包就无法把实例号换成皮肤 raceId）。
    `dictionary` / `summoners` 没传时默认从本地 cache/ 离线加载（进程内单例）：有契约/召唤
    精灵的场次不再报「召唤表 SummonConfig 不可用」。

    反编成功后按官方 CarryConfigXML 补「同格神使」（SIM-4，见 attach_same_slot_carries）：
    旧口径会把同格第二只神使当成「同格多个主精灵」排除，我方因此少一只真实单位。
    `carry` 没传时同样离线加载；携带表不可用则保守不补并写 warning。
    """
    log = log or (lambda *_args: None)
    roster = _read_json_or_none(roster_path) if roster_path else None
    if not isinstance(roster, dict) or not isinstance(roster.get("pets"), list):
        return _reconstruct_fail("没有可读的背包 JSON（%r）" % (roster_path,), [], [], {},
                                 {"decode_ok": False})
    if dictionary is None or summoners is None:
        loaded_dictionary, loaded_summoners = official_sources(cache_dir, log=log)
        if dictionary is None:
            dictionary = loaded_dictionary
        if summoners is None:
            summoners = loaded_summoners
    result = formation_code.reconstruct_attacker_formation_code(
        battle, own_team_id, roster, dictionary=dictionary, summoners=summoners)
    if result.get("code") is not None and result.get("ok"):
        if carry is None:
            carry = official_carry(cache_dir)
        pets = roster.get("pets") if isinstance(roster, dict) else roster
        result["same_slot_carries"] = attach_same_slot_carries(
            result, battle, own_team_id, dictionary=dictionary, carry=carry,
            pets=pets if isinstance(pets, list) else None)
        for item in result["same_slot_carries"]:
            log("    同格神使补全：%d 号格 %s ← %s（CarryConfigXML type=4）"
                % (item["slot"], item["owner_race"], item["carried_race"]))
    for note in result.get("warnings") or []:
        log("    反编说明：%s" % note)
    return result


def _code_verify_of_reconstruction(result, summary, dictionary=None):
    """反编结果 → `attacker_formation_verify`（与 verify_code_against_summary 同形）。"""
    detail = result.get("verify") or {}
    report_slots, _problems, normalized, raw_slots = _summary_main_races(summary, dictionary)
    verify = {"ok": bool(result.get("ok")),
              "code_ok": bool(detail.get("decode_ok")),
              "code_slots": dict((str(row.get("slot")), row.get("expected"))
                                 for row in detail.get("slot_match") or []),
              "report_slots": dict((str(key), value) for key, value in report_slots.items()),
              "report_slots_raw": dict((str(key), value) for key, value in raw_slots.items()),
              "normalized": [dict(item, side="report") for item in normalized],
              "normalization_note": _normalization_note(dictionary, normalized),
              "dictionary_available": bool(_dict_pets_by_id(dictionary)),
              "diff": list(detail.get("slot_diff") or []),
              "problems": [],
              "code_hero": result.get("hero_skill"),
              "report_hero": _as_int((summary or {}).get("hero_skill")),
              "source": formation_code.RECONSTRUCT_SOURCE,
              "fields": result.get("source_fields"),
              "missing": result.get("missing_fields"),
              "game_parse_ok": detail.get("game_parse_ok"),
              "encode_round_trip": detail.get("encode_round_trip"),
              "build_slots_ok": detail.get("build_slots_ok"),
              "unverified_slots": list(detail.get("unverified_slots") or []),
              "failure": result.get("failure"),
              # SIM-4：按官方携带表补进来的同格神使（写进 record.json 供人工核对）
              "same_slot_carries": list(result.get("same_slot_carries") or [])}
    return verify


# ---------------------------------------------------------------- 我方阵型池（内存被动采集）
def _roster_races(roster_path):
    """背包 JSON → {实例号: raceId}；文件不在/读不了时返回空表（阵型帧会因此留空格）。"""
    data = _read_json_or_none(roster_path) if roster_path else None
    if not isinstance(data, dict) or not isinstance(data.get("pets"), list):
        return {}
    out = {}
    for pet in data["pets"]:
        if not isinstance(pet, dict):
            continue
        instance = _as_int(pet.get("instance_id"))
        race = _as_int(pet.get("race_id"))
        if instance is not None and race is not None:
            out[instance] = race
    return out


class OwnFormationPool(object):
    """实时采集到的我方阵型帧 → 候选阵型码池（与对手守阵池对称，来源标 `live:<cmd>`）。

    诚实口径（2026-11-29）：
      - `2_2_10` / `16_5_0` 两条命令在 capture/ 与 output/ 里**各有 0 条实机样本**，形状只从
        SWF 常量池与字节码读出，所以每个条目的 `protocol_verified` 恒为 False，
        并把「待实机抓包复验」写进 note；
      - 采信条件与 `.active_attack_code.json` 同级：解码后的**主精灵逐格**必须与本场战报
        `own_team` 一致（英雄技也一致）才允许绑定，否则拒绑并把差异写进告警；
      - 同一实例集合的阵型只留最新一份（换阵后旧阵型会被战报核验淘汰，不靠时间猜）。
    """

    def __init__(self, roster_races=None, dictionary=None, log=None):
        self.roster_races = dict(roster_races or {})
        self.dictionary = dictionary
        self.log = log or (lambda *_args: None)
        self.entries = []

    def __len__(self):
        return len(self.entries)

    def accept(self, message, command=None):
        """一帧我方阵型消息 → 入池条目或 None（形状不认识时记一条日志，不入池）。"""
        command = command or (message or {}).get("_cmd")
        records, reason = formation_code.own_formation_from_message(
            message, race_of_instance=self.roster_races.get)
        if not records:
            self.log("    我方阵型帧 %s 无法归一，已跳过：%s" % (command, reason))
            return None
        added = []
        for record in records:
            code, warnings = formation_code.own_formation_code(
                record, self.roster_races, dictionary=self.dictionary)
            if not code:
                for note in warnings:
                    self.log("    我方阵型帧 %s：%s" % (command, note))
                continue
            entry = {"code": code,
                     "source": "live:%s" % command,
                     "formation_id": record.get("id"),
                     "formation_level": record.get("level"),
                     "plan": record.get("plan"),
                     "addpi": record.get("addpi"),
                     "instances": list(record.get("instances") or []),
                     "hero_skill": record.get("hs"),
                     "psychic_skill": record.get("pcs"),
                     "current": bool(record.get("current")),
                     "protocol_verified": formation_code.OWN_FORMATION_PROTOCOL_VERIFIED,
                     "protocol_note": "命令 %s 在 capture/ 与 output/ 里没有实机样本，"
                                      "形状只从 SWF 常量池/字节码读出，待实机抓包复验" % command,
                     "captured_at": _now_iso(),
                     "warnings": list(warnings)}
            # 同一实例集合 + 同一阵型 id 的旧条目被替换（只留最新一份）
            self.entries = [item for item in self.entries
                            if not (item.get("instances") == entry["instances"]
                                    and item.get("formation_id") == entry["formation_id"])]
            self.entries.append(entry)
            added.append(entry)
            self.log("    我方阵型入池：%s（%s，主精灵 %d 格%s）"
                     % (entry["code"][:24] + "…", entry["source"],
                        len(entry["instances"]), "，当前阵型" if entry["current"] else ""))
        return added or None

    def match(self, summary):
        """按本场战报核验 → (entry, verify_detail) 或 (None, 最近一次的核验明细)。

        核验与 `.active_attack_code.json` 走同一个函数：皮肤→本体归一 + icr/ias/ibs/ics 过滤。
        """
        summary = summary or {}
        best = None
        for entry in reversed(self.entries):
            ok, detail = verify_code_against_summary(entry["code"], summary,
                                                     dictionary=self.dictionary)
            if best is None:
                best = (None, detail)
            if ok:
                return entry, detail
        return best


def resolve_attacker_code(explicit_code, summary, scene=None, out_dir=None,
                         active_code=True, roster_path=None, battle=None, own_team_id=None,
                         reconstruct=False, log=None, dictionary=None, summoners=None,
                         own_pool=None):
    """我方进攻阵型码 → (code, source, self_check, note, verify[, reconstruct_result])。

    优先级与边界（**绝不编造**）：

    1. 显式 --code：必须能被 formation_code.decode 解出，否则是参数错误；
    2. `<out_dir>/.active_attack_code.json`（推荐页「复制阵型代码」静默上报的当前出战阵型）：
       只有解码后的**主精灵集合**与本场战报我方出战主精灵逐格相同（且英雄技一致）才采信，
       来源标 `active_code_verified`；不一致**拒绑**并留下中文原因；
    3. 背包 JSON 里 formation.code/decoded（roster_main 抓到的我方阵型）—— 只有它与本场战报
       的**格子→种族**逐格相同、且英雄技一致时才采信：等价于「本场用的就是这套阵型」；
    4. 战报 + 背包反编（`reconstruct=True`，需要 battle 与 own_team_id）：从 `raw.or` 的 cts
        还原站位 / 契约 / 英雄技与阵型 id，再过 decode/encode/官方口径/反向试装配四道自检；
        战报不携带的字段（阵型加成 a、生效通灵技 sc.p、元能技 sc.ts）**一律留缺省**并写进 note，
        来源标 `battle_report_reconstructed`；
    5. 都不满足 → None，原因逐条写进 note（缺通灵技/元素技/阵型加成/契约关系、同格多单位、
        缺坐标…），并把战报里的上阵信息留在 attacker_summary 供人工补码。

    `verify` 只在核验过阵型码时给明细（主精灵集合/差异），其余情况为 None。
    """
    summary = summary or {}

    def reject(note, verify=None):
        return None, "none", None, note, verify

    if explicit_code:
        code = explicit_code.strip()
        try:
            decoded = formation_code.decode(code)
        except Exception as exc:                   # noqa: BLE001 - 统一成参数错误
            raise ExportError("--code 不是合法阵型代码（%s）：%s"
                              % (type(exc).__name__, exc), EXIT_INVALID)
        return code, "explicit", formation_self_check(code, decoded), None, None

    notes = []
    if own_pool is not None and len(own_pool):
        entry, detail = own_pool.match(summary)
        if entry is not None:
            code = entry["code"]
            decoded = formation_code.decode(code)
            check = formation_self_check(code, decoded)
            note = ("内存实采的我方阵型（%s，%s，阵型 %r）与本场出战主精灵逐格一致（英雄技 %r）；"
                    "协议状态：%s"
                    % (entry.get("source"), entry.get("captured_at"),
                       entry.get("formation_id"), detail.get("report_hero"),
                       entry.get("protocol_note")))
            return code, entry.get("source") or "live", check, note, detail
        if detail is not None:
            notes.append("内存池里的 %d 份我方阵型都与本场出战主精灵不一致，拒绑（%s）"
                         % (len(own_pool), format_verify_detail(detail) or "主精灵集合不同"))
    if active_code and out_dir:
        code, source, check, note, detail = resolve_code_from_active(
            summary, out_dir, scene, dictionary=dictionary)
        if code:
            return code, source, check, note, detail
        if note:
            notes.append(note)

    formation, missing_reason = _roster_formation(roster_path)
    if formation is None:
        if reconstruct and battle is not None:
            code, source, check, note, detail, result = resolve_code_from_reconstruction(
                battle, own_team_id, summary, roster_path=roster_path, log=log,
                dictionary=dictionary, summoners=summoners)
            if code:
                return code, source, check, note, detail
            if note:
                notes.append(note)
            return reject('；'.join(notes + [
                '没有 --code，且%s；战报 + 背包反编无法无歧义还原阵型码（%s）'
                % (missing_reason or '背包里没有可用的 formation',
                   result.get("failure") or '自检未通过')]), detail)
        return reject('；'.join(notes + [
            '没有 --code，且%s；战报本身缺少阵型 id / 加成 / 通灵技 / 元素技 / 契约关系，'
            '无法无歧义还原阵型码' % (missing_reason or '背包里没有可用的 formation')]))
    code = _text(formation.get("code"))
    decoded = formation.get("decoded")
    if not code or not isinstance(decoded, dict):
        return reject("；".join(notes + ["背包 formation 没有完整的 code/decoded，无法采信"]))
    if not code.startswith("AQ") or not code.endswith("LEGEND"):
        return reject("；".join(notes + ["背包 formation.code 不是 AQ…LEGEND 格式：%r"
                                         % (code[:24],)]))
    try:
        decoded_again = formation_code.decode(code)
    except Exception as exc:                       # noqa: BLE001
        return reject("；".join(notes + ["背包 formation.code 无法解码（%s：%s）"
                                         % (type(exc).__name__, exc)]))
    roster_slots = _formation_slot_races(decoded_again)
    # 背包阵型与战报可能一侧写本体、一侧写皮肤：两边都经图鉴归到本体再比（无图鉴时原样比对）
    roster_slots, _roster_normalized = _base_slots(roster_slots, dictionary)
    battle_slots, problems = _battle_slot_races(summary, dictionary)
    if problems:
        return reject("；".join(notes + ["战报侧上阵信息不够无歧义："
                                         + "；".join(problems[:4])]))
    if not battle_slots:
        return reject("；".join(notes + ["战报里没有可用的我方上阵单位，无法核对阵型"]))
    if roster_slots != battle_slots:
        diff = []
        for slot in sorted(set(roster_slots) | set(battle_slots)):
            left, right = roster_slots.get(slot), battle_slots.get(slot)
            if left != right:
                diff.append("%d 号格 背包=%r 战报=%r" % (slot, left, right))
        return reject("；".join(notes + [
            "背包阵型与本场战报的格子→种族不一致（%s），本场用的不是这套阵型，不采信背包代码"
            % "；".join(diff[:4])]))
    hero_roster = None
    combo = decoded_again.get("sc")
    if isinstance(combo, dict):
        head = combo.get("h")
        if isinstance(head, dict):
            hero_roster = _as_int(head.get("i"))
    hero_battle = _as_int(summary.get("hero_skill"))
    if hero_roster is not None and hero_battle is not None and hero_roster != hero_battle:
        return reject("；".join(notes + [
            "背包阵型英雄技 %d 与本场战报英雄技 %d 不一致，不采信背包代码"
            % (hero_roster, hero_battle)]))
    check = formation_self_check(code, decoded_again)
    verify = {"ok": True, "code_ok": True,
              "code_slots": dict((str(key), value) for key, value in roster_slots.items()),
              "report_slots": dict((str(key), value) for key, value in battle_slots.items()),
              "diff": [], "problems": [],
              "code_hero": hero_roster, "report_hero": hero_battle}
    return code, "roster_formation", check, (
        "背包 formation 与本场战报逐格一致（英雄技 %r），采信该代码" % (hero_battle,)), verify


def resolve_code_from_reconstruction(battle, own_team_id, summary, roster_path=None, log=None,
                                     dictionary=None, summoners=None):
    """战报 + 背包 → 反编阵型码（**逐格核验通过才采信**）+ 逐字段来源说明。

    这是 `live` / `reparse` 的最后一级兜底（前两级是内存池与 `.active_attack_code.json`）：
    战报里没有阵型加成 / 生效通灵技 / 元能技，这几项只能留缺省并如实写进 note 与
    `attacker_formation_verify.missing`。返回 `(code, source, self_check, note, verify, result)`。
    """
    if log is not None:
        log("    内存池与出战阵型码都没命中，尝试按战报 + 背包反编我方阵型码")
    result = reconstruct_attacker_code(battle, own_team_id, roster_path=roster_path,
                                       dictionary=dictionary, summoners=summoners, log=log)
    if result.get("code") is None or not result.get("ok"):
        verify = _code_verify_of_reconstruction(result, summary, dictionary)
        reason = result.get("failure") or "反编自检未通过"
        return None, "none", None, ("战报反编未能给出可用阵型码：%s" % reason), verify, result
    code = result["code"]
    decoded = result.get("decoded") or formation_code.decode(code)
    check = formation_self_check(code, decoded)
    detail = _code_verify_of_reconstruction(result, summary, dictionary)
    slot_count = len(_formation_slot_races(decoded))
    unverified = detail.get("unverified_slots") or []
    note = ("战报反编：主精灵 %d 格 + 契约/召唤占格与战报 own_team 逐格一致（英雄技 %r）；"
            "来源 battle_report_reconstructed；战报不携带 %s，这些字段留缺省%s"
            % (slot_count, result.get("hero_skill"),
               "、".join(result.get("missing_fields") or []) or "（无缺项）",
               ("；%d 个格子的背包实例缺失，反向试装配跳过（记为未核验）" % len(unverified))
               if unverified else ""))
    return code, formation_code.RECONSTRUCT_SOURCE, check, note, detail, result

# ---------------------------------------------------------------- 记录组装
class Options(object):
    """一次导入 / 采集的公共参数（命令行与库调用共用）。"""

    def __init__(self, out_dir=DEFAULT_OUT_DIR, capture_dir=DEFAULT_CAPTURE_DIR,
                 use_capture_fallback=True, roster_path=DEFAULT_ROSTER, code=None,
                 scene="auto", defense_buff=None, tags=None, sync_calibration=False,
                 calibration_dir=DEFAULT_CALIBRATION_DIR, defender_json=None,
                 own_names=None, active_code=True, own_profile=True, verify_records=True,
                 reconstruct_code=True, dictionary=None, summoners=None, cache_dir=None,
                 load_sources=True):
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
        # 己方身份白名单（CLI/环境变量/配置文件三处合并；只用于反推我方队伍号）
        self.own_names = list(own_names or [])
        self.own_profile = bool(own_profile)
        # 从已落盘的高置信记录补充己方昵称（排位消息没有 nn/ownTeamIds 时靠它反推队伍号）
        self.verify_records = bool(verify_records)
        # 重解析流程里打开：不用「自己」当协议实证（避免自证）
        self.reparsing = False
        # 我方当前出战阵型码（.active_attack_code.json）；False = 本次不读（测试/离线导入可关）
        self.active_code = bool(active_code)
        # 战报 + 背包反编我方阵型码（最后一级兜底；False = 不反编，只用显式码/出战码/背包阵型）
        self.reconstruct_code = bool(reconstruct_code)
        # 官方资源（图鉴 / 召唤表）：反编时用来做本体归组、契约归属与反向试装配；
        # 不传时按需从 <cache_dir> 离线加载（只读缓存，不联网）。
        self.dictionary = dictionary
        self.summoners = summoners
        self.cache_dir = cache_dir
        # 是否允许按需离线加载官方资源（图鉴 / 召唤表）。默认打开：反编要知道契约归属、
        # 核验要把战报皮肤 raceId 归到本体；读的是本地 cache/，而且 official_sources 有
        # 进程内单例（只解析一次），不会在每帧扫描时重读 SWF、也不联网。
        # 显式 False（--no-load-sources / 单测验证降级路径）才跳过。
        self.load_sources = bool(load_sources)
        # 实时采集到的我方阵型池（OwnFormationPool）；live 时由会话创建，其余流程可注入
        self.own_pool = None
        self._own_identity = None

    def own_identity(self):
        """己方身份白名单（CLI / 环境变量 / 配置文件三处合并；只算一次）。"""
        if self._own_identity is None:
            if self.own_profile:
                # verify_records：已落盘的高置信记录（ownTeamIds / 导出者昵称）也补充己方昵称
                self._own_identity = load_own_profile(self.out_dir, self.own_names,
                                                      verify_records=self.verify_records)
            else:
                self._own_identity = {"names": _split_names(self.own_names),
                                      "sources": ["cli"] if self.own_names else [],
                                      "path": own_profile_path(self.out_dir),
                                      "profile_present": False}
        return self._own_identity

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


def _opponent_of(battle, own_team_id, own_names=None):
    """战报里的敌方信息 → {team_id, player_name, player_names, excluded}。

    `own_team_id` 判不出来时**绝不能**把己方玩家名当成对手名：调用方至少要给己方玩家名白名单，
    这里按白名单把「看起来像己方」的队伍排除掉；连白名单也没有时把候选都列出来（name 留空）
    并在 `ambiguous` 说明里讲清楚，绝不猜。
    """
    teams = _team_players((battle or {}).get("raw") or {})
    exclude = {}
    if own_team_id is not None:
        exclude[int(own_team_id)] = "own_team_id"
    else:
        names = _split_names(own_names)
        for team in teams:
            matched = [name for name in names if name in team["names"]]
            if matched:
                exclude[team["team_id"]] = "own_player_name:" + "、".join(matched)
    candidates = [team for team in teams if team["team_id"] not in exclude]
    names = []
    team_id = None
    for team in candidates:
        if team_id is None:
            team_id = team["team_id"]
        for name in team["names"]:
            if name not in names:
                names.append(name)
    out = {"team_id": team_id, "player_name": names[0] if names else "",
           "player_names": names, "uid": None}
    if exclude:
        out["excluded"] = [{"team_id": key, "reason": value} for key, value in sorted(exclude.items())]
    if own_team_id is None and len(candidates) > 1:
        out["ambiguous"] = ("判断不出我方队伍号，%d 支候选队伍都可能是对手；"
                            "只按己方玩家名白名单排除了 %d 支，名字可能不全，请补 --own-name 后重解析"
                            % (len(candidates), len(exclude)))
    return out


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
        "capture_file": defender.get("capture_file"),
        "captured_time": defender.get("captured_time"),
        "capture_task": defender.get("capture_task"),
        "owned": defender.get("owned"),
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


def _reparsing(options):
    """当前是否处于「重解析」流程（重解析不对自己产生协议证据，避免自证）。"""
    return bool(getattr(options, "reparsing", False))

def command_evidence(out_dir, command, exclude_key=None, verified_only=False):
    """某条命令在本机已落盘的真实样本（record.json + battle-inspection.json 都在）→ [record_key]。

    只读、很轻（record.json 约 10KB，战报本体不解析）；用于把 `protocol_verified` 从「拍脑袋」
    升级成「本机确实有这份命令的实机样本」。`verified_only=True` 时只认**已经** protocol_verified
    的记录 —— 重解析回填时用这个口径，避免「一堆尚待复验的同类记录互相当证据」（自证循环）。
    """
    name = _text(command)
    if not name or not out_dir or not os.path.isdir(str(out_dir)):
        return []
    store = BenchmarkStore(out_dir)
    found = []
    for record in store.list_records():
        key = record.get("record_key")
        if exclude_key and key == exclude_key:
            continue
        info = record.get("source_info") or {}
        if _text(info.get("command")) != name:
            continue
        if verified_only and not info.get("protocol_verified"):
            continue
        if store.inspection_path(key).is_file():
            found.append(key)
    return found

def _record_warnings(battle, code_verify, code_note):
    """记录里的 warnings：战报诊断 + 阵型码核验的中文明文（不一致必须留痕）。"""
    items = list((battle or {}).get("diagnostics") or [])[:20]
    detail = code_verify or {}
    if code_verify:
        diff = format_verify_detail(detail)
        if not detail.get("ok"):
            # 明细为空（反编失败这类没有逐格差异的情况）也要留一句中文，不能静默
            text = "阵型码核验不通过：" + (diff or "自检未通过（%s）"
                                          % (detail.get("failure") or "decode/官方口径"))
            if text not in items:
                items.append(text)
    elif code_note:
        text = "阵型码未绑定：" + code_note
        if text not in items:
            items.append(text)
    return items

def build_record(battle, source, options, pool, arena_info=None, warnings=None):
    """单场战报 → (record, inspection_payload, defender)。

    记录**永远**完整生成：缺守阵 / 缺阵型码 / 判不出场景只降级成 calibration_ready=False
    与 missing_fields，不丢数据、不伪造字段。`warnings` 给出时把「拒绑/歧义」这类明文告警追加进去
    （live/导入流程据此打到控制台与摘要，不静默丢掉）。
    """
    source = source or {}
    battle = battle or {}
    raw = battle.get("raw") if isinstance(battle.get("raw"), dict) else {}
    record_key, battle_id = record_key_of(battle, raw)
    command = source.get("command") or battle.get("command")
    identity = options.own_identity() if hasattr(options, "own_identity") else {
        "names": list(getattr(options, "own_names", None) or [])}
    own_names = list(identity.get("names") or [])
    own_team_id, own_source, own_note = resolve_own_team(
        raw, source.get("own_team_ids"), own_names=own_names)
    if own_team_id is not None and own_source == "own_player_name_match" \
            and identity.get("sources"):
        own_note = "%s（白名单来源：%s）" % (own_note, "、".join(identity["sources"]))
    reported = raw.get("win")
    winner, winner_note = winner_from_report(reported, own_team_id)
    verdict = final_verdict(battle)
    verdict["consistent"] = (None if (winner is None or verdict.get("winner") is None)
                              else bool(winner == verdict["winner"]))
    if winner is not None and verdict.get("consistent") is False:
        # 战报 win 与「谁全灭」矛盾：不悄悄改，也不硬写，降级为未判定并留明文原因
        winner_note = ("战报 win=%r 与逐条生命轨迹推出的胜负不一致（%s），按未判定处理"
                       % (reported, verdict.get("note") or "终局生命检查失败"))
        winner = None
    scene, scene_source, scene_conf, scene_note = resolve_scene(
        options.scene, command, arena_info)
    opponent = _opponent_of(battle, own_team_id, own_names=own_names)
    # 己方队伍号判不出来时，候选队伍里可能混着己方：把「候选不唯一」如实写进对手说明
    if own_team_id is None and opponent.get("ambiguous"):
        own_note = (own_note + "；" + opponent["ambiguous"]) if own_note else opponent["ambiguous"]
    defender, defender_how, defender_note = (None, "none", "没有守阵池")
    if pool is not None:
        defender, defender_how, defender_note = pool.match(opponent)
    summary = attacker_summary(battle, own_team_id)
    # 四级优先：显式 --code > 出战阵型码文件 > 背包 formation > 战报 + 背包反编（默认开）。
    # 反编只用「战报里真实发生过的出战单位」还原，战报不携带的字段一律留缺省。
    dictionary, summoners = _reconstruct_sources(options, warnings)
    code, code_source, code_check, code_note, code_verify = resolve_attacker_code(
        options.code, summary, scene=scene, out_dir=getattr(options, "out_dir", None),
        active_code=getattr(options, "active_code", True),
        roster_path=options.roster_path,
        battle=battle, own_team_id=own_team_id,
        reconstruct=bool(getattr(options, "reconstruct_code", True)),
        log=warnings.append if isinstance(warnings, list) else None,
        dictionary=dictionary, summoners=summoners,
        own_pool=getattr(options, "own_pool", None))
    if warnings is not None:
        # 阵型码核验不通过 / 未绑定的原因必须留在明文告警里（不静默吞掉）
        if code_verify and not code_verify.get("ok"):
            detail = format_verify_detail(code_verify)
            if detail:
                warnings.append("阵型码核验不通过：%s" % detail)
        if code is None and code_note:
            # 未绑定的中文原因必须留痕（含上一级「拒绝绑定」的说明），不能因为多了一级兜底就吞掉
            warnings.append("阵型码未绑定：%s" % code_note)
        if own_team_id is None and opponent.get("ambiguous"):
            warnings.append("对手名可能不唯一：%s" % opponent["ambiguous"])
    now = _now_iso()
    created = source.get("time_ms")
    # 协议实证：本机已落盘的同类战报也算证据（不只看写死的常量表），并把证据写进 note
    # 交叉证据：**只认别的已标 protocol_verified 的同类记录**（不拿同类未验证记录互相当证据，
    # 也不拿「解析成功」当协议已验证）；重解析则沿用 record.json 原来的结论，不改历史判断。
    evidence = command_evidence(getattr(options, "out_dir", None), command,
                                exclude_key=record_key, verified_only=True)
    if _reparsing(options):
        verified = bool(source.get("previous_protocol_verified"))
    else:
        verified = bool(evidence) or (command in BATTLE_COMMANDS_VERIFIED if command else False)
    source_info = {
        "kind": source.get("kind") or "unknown",
        "path": source.get("path"),
        "command": command,
        "time_ms": _as_int(created),
        "reported_time": _iso_from_ms(created),
        "imported_at": now,
        "protocol_verified": verified,
        "protocol_note": (("该命令在本机已有其它实机样本：%s" % "、".join(evidence[:3])) if evidence
                          else ("该命令在 capture/ 或 output/ 里有真实样本" if verified
                                else "该命令没有实机样本，形状待实机抓包复验")),
    }
    if evidence:
        source_info["protocol_evidence"] = evidence[:5]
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
        "winner_verdict": verdict,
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
        "attacker_formation_verify": code_verify,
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
        "warnings": _record_warnings(battle, code_verify, code_note if code is None else None),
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
def build_defender_pool(options, log=None, owned=None):
    """显式 --defender-json + capture/ 兜底 → 守阵池（`owned` 给了就把己方守阵标出来）。"""
    pool = DefenderPool()
    if options.defender_json:
        explicit = load_defender_json(options.defender_json, defense_buff=options.defense_buff,
                                      log=log)
        _merge_pools(pool, explicit)
    if options.use_capture_fallback:
        _merge_pools(pool, load_capture_defenders(options.capture_dir, log=log, owned=owned))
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
    # capture 回查索引与采集文件清单也要并过来（否则 lookup_history 拿不到任何历史守阵）
    target.capture_files = list(other.capture_files or [])
    target.capture_warnings = list(other.capture_warnings or [])
    for name, items in (other.capture_index or {}).items():
        target.capture_index.setdefault(name, []).extend(items)
    return target


def _battle_from_inspection(payload):
    """已落盘的 battle-inspection.json → 单场 battle dict（取证不了返回 None）。"""
    if not isinstance(payload, dict):
        return None
    battles = payload.get("battles")
    if not isinstance(battles, list) or not battles:
        return None
    battle = battles[0]
    return battle if isinstance(battle, dict) else None


def _source_from_record(record):
    """用旧记录的 source_info 还原 build_record 需要的 source（不编时间、不编路径）。"""
    info = (record or {}).get("source_info") or {}
    source = {
        "kind": info.get("kind") or "battle-inspection",
        "command": info.get("command"),
        "path": info.get("path"),
        "time_ms": info.get("time_ms"),
        "own_team_ids": [],
        "note": "重解析：从已落盘的 battle-inspection.json 重建（原始采集信息见 sources）",
        "previous_protocol_verified": bool(info.get("protocol_verified")),
    }
    if info.get("note"):
        source["origin_note"] = info["note"]
    return source


def _reparse_keys(store, keys=None):
    """要重解析的 record_key 列表：显式 keys 优先，否则 battles/ 下全部。"""
    if keys:
        wanted = [str(key).strip() for key in keys if str(key or "").strip()]
        missing = [key for key in wanted if not store.record_path(key).is_file()]
        if missing:
            raise ExportError("找不到这些记录：%s" % "、".join(missing), EXIT_INVALID)
        return wanted
    return store.list_keys()


#: 重解析时逐条对比的字段（只列会被重新推导的；守阵/阵型码也在内）
REPARSE_FIELDS = ("scene", "winner", "actual_winner", "own_team_id", "own_team_source",
                  "opponent", "defender_source", "attacker_formation_code",
                  "attacker_formation_source", "missing_fields", "calibration_ready")


def reparse_records(out_dir=DEFAULT_OUT_DIR, options=None, keys=None, pool=None, log=None,
                    **option_kwargs):
    """重解析已落盘的 battle-inspection.json，刷新 record.json（→ index.json）。

    **无损**：战报原文一个字节都不改（只读 battle-inspection.json），只按当前解析规则重算
    own_team_id / actual_winner / opponent / 守阵配对 / 阵型码核验，再把旧的 created_at 与
    sources 链保留下来。返回值逐条列出旧值 → 新值，方便人工核对。
    """
    log = log or _print
    if options is None:
        kwargs = dict(option_kwargs)
        kwargs.setdefault("capture_dir", DEFAULT_CAPTURE_DIR)
        kwargs.setdefault("roster_path", DEFAULT_ROSTER)
        options = Options(out_dir=out_dir, **kwargs)
    options.reparsing = True
    store = BenchmarkStore(out_dir)
    summary = {"out_dir": os.path.abspath(out_dir), "total": 0, "updated": 0, "unchanged": 0,
               "failed": 0, "records": [], "warnings": []}
    keys = _reparse_keys(store, keys)
    if pool is None:
        pool = build_defender_pool(options, log=log, owned=options.own_identity())
    for key in keys:
        old_record = store.read_record(key)
        inspection = store.read_inspection(key)
        battle = _battle_from_inspection(inspection)
        if old_record is None or battle is None:
            summary["failed"] += 1
            summary["warnings"].append(
                "%s：缺 record.json，或 battle-inspection.json 里没有 battles[0]，跳过" % key)
            continue
        summary["total"] += 1
        try:
            record, new_inspection, defender = build_record(
                battle, _source_from_record(old_record), options, pool)
        except Exception as exc:                   # noqa: BLE001 - 单条坏记录不拖垮整批
            summary["failed"] += 1
            summary["warnings"].append("%s：重解析失败（%s：%s）"
                                       % (key, type(exc).__name__, exc))
            continue
        # 保留最早的创建时间与来源链（重解析不是一次新采集）
        record["created_at"] = old_record.get("created_at") or record["created_at"]
        # 已绑定过的阵型码/守阵是**历史事实**，本轮推不出来就原样保留（绝不因为重解析丢数据）
        for field in ("attacker_formation_code", "attacker_formation_source",
                      "attacker_formation_self_check", "attacker_formation_note",
                      "attacker_formation_verify"):
            if record.get(field) is None and old_record.get(field) is not None:
                record[field] = old_record[field]
        if old_record.get("sources"):
            record["sources"] = old_record["sources"]
        record["update_count"] = _as_int(old_record.get("update_count")) or 0
        changed = [field for field in REPARSE_FIELDS
                   if old_record.get(field) != record.get(field)]
        record["updated_at"] = _now_iso() if changed else (
            old_record.get("updated_at") or record["updated_at"])
        if changed:
            record["update_count"] += 1
        elif old_record.get("calibration_sync"):
            record["calibration_sync"] = old_record["calibration_sync"]
        # 守阵：本轮守阵池（capture/ 或 --defender-json）没配上时，保留当年配对到的那份
        # defender.json —— 重解析不是重新采集，绝不能把已配好的守阵丢掉
        keeper = defender or store.read_defender(key)
        if defender is None and keeper is not None:
            record["defender_summary"] = _defender_summary(keeper)
            record["defender_source"] = old_record.get("defender_source") or keeper.get("source")
            record["defender_path"] = "defender.json"
            # 说明也要跟着改：不能让「守阵池里没有…」和已保留的 defender.json 互相矛盾
            source_text = record["defender_source"]
            kept_note = ("守阵配对：本轮守阵池没配上，保留 %s 记录时已配好的守阵（%s）"
                         % (source_text, (keeper or {}).get("name") or (keeper or {}).get("uid")))
            notes = [item for item in (record.get("notes") or [])
                     if not str(item).startswith("守阵配对：")]
            notes.append(kept_note)
            record["notes"] = notes
            if not (record.get("opponent") or {}).get("matched"):
                record["opponent"] = dict(record.get("opponent") or {}, matched=True,
                                          match=old_record.get("opponent", {}).get("match") or "name")
            finalize_record(record, keeper)
        elif keeper is not None:
            record["defender_source"] = keeper.get("source") or record.get("defender_source")
        try:
            store.write(record, new_inspection, keeper)
        except OSError as exc:
            summary["failed"] += 1
            summary["warnings"].append("%s：写入失败（%s）" % (key, exc))
            continue
        summary["records"].append({
            "record_key": key, "changed": changed,
            "calibration_ready": bool(record.get("calibration_ready")),
            "missing_fields": list(record.get("missing_fields") or []),
            "own_team_id": record.get("own_team_id"),
            "own_team_source": record.get("own_team_source"),
            "actual_winner": record.get("actual_winner"),
            "opponent": (record.get("opponent") or {}).get("player_name"),
            "defender_source": record.get("defender_source"),
            "before": dict((field, old_record.get(field)) for field in REPARSE_FIELDS),
            "after": dict((field, record.get(field)) for field in REPARSE_FIELDS),
        })
        if changed:
            summary["updated"] += 1
            log("  %s 已更新：%s" % (key, "、".join(changed)))
        else:
            summary["unchanged"] += 1
    return summary


def refresh_index(out_dir=DEFAULT_OUT_DIR, keys=None):
    """按 battles/*/record.json 重建 index.json（记录本身一个字节都不改）。"""
    store = BenchmarkStore(out_dir)
    rows = {}
    for key in _reparse_keys(store, keys):
        record = store.read_record(key)
        if record is not None:
            rows[key] = _index_entry(record)
    index = {"schema_version": SCHEMA_VERSION, "kind": INDEX_KIND, "updated_at": _now_iso(),
             "stats": _stats(list(rows.values())), "entries": rows}
    _atomic_write_json(store.index_path, index)
    return index


def lookup_capture_defenders(out_dir=DEFAULT_OUT_DIR, options=None, record_key=None,
                             name=None, log=None):
    """按记录/玩家名回查 capture/ 历史守阵 → (候选列表, 说明)。

    只做**回查与如实标注**：候选带文件名、采集时间、主精灵重叠度，`exact=True` 表示
    该历史快照的守阵主精灵集合与战报对手出战主精灵完全一致（仍不等于「本场就是它」，
    因为守阵可能换过，所以只用于人工确认，不自动绑定）。
    """
    log = log or _print
    options = options or Options(out_dir=out_dir)
    store = BenchmarkStore(out_dir)
    summary = {"record_key": record_key, "name": name, "candidates": [], "note": None,
               "attacker_summary": None, "owned": list(options.own_identity().get("names") or [])}
    if record_key:
        record = store.read_record(record_key)
        if record is None:
            raise ExportError("找不到这条记录：%s" % record_key, EXIT_INVALID)
        opponent = record.get("opponent") or {}
        name = _text(name) or _text(opponent.get("player_name"))
        summary["name"] = name
        summary["attacker_summary"] = record.get("attacker_summary")
        summary["scene"] = record.get("scene")
        summary["opponent_team_id"] = opponent.get("team_id")
    summary["name"] = _text(name) or summary.get("name") or ""
    pool = build_defender_pool(options, log=log, owned=options.own_identity())
    candidates, detail = pool.lookup_history(summary["name"],
                                             summary=summary.get("attacker_summary"),
                                             owned=options.own_identity())
    summary["candidates"] = candidates
    summary["note"] = detail.get("note")
    summary["capture_files"] = detail.get("files")
    summary["warnings"] = list(detail.get("warnings") or [])
    return summary, detail

def backfill_formation_code(out_dir=DEFAULT_OUT_DIR, code=None, keys=None, all_missing=False,
                            force=False, options=None, log=None, **option_kwargs):
    """历史记录补录我方进攻阵型码 → 摘要（每场都要过出战主精灵核验）。

    **诚实红线**：只有阵型码解码后的主精灵「格子→种族」与战报 `own_team` 出战主精灵逐格相同
    （且英雄技一致）才自动绑定，来源标 `manual_backfill_verified`；不一致默认**跳过并打印明细**，
    只有显式 `--force` 才绑定，且来源标 `manual_backfill_forced` 并把核验差异写进 warnings。
    """
    log = log or _print
    text = _text(code)
    if not text:
        raise ExportError("backfill-code 需要 --code（AQ…LEGEND）", EXIT_INVALID)
    try:
        decoded = formation_code.decode(text)
    except Exception as exc:                       # noqa: BLE001
        raise ExportError("--code 不是合法阵型代码（%s）：%s" % (type(exc).__name__, exc),
                          EXIT_INVALID)
    if options is None:
        kwargs = dict(option_kwargs)
        kwargs.setdefault("capture_dir", DEFAULT_CAPTURE_DIR)
        kwargs.setdefault("roster_path", DEFAULT_ROSTER)
        options = Options(out_dir=out_dir, code=None, active_code=False, **kwargs)
    store = BenchmarkStore(out_dir)
    summary = {"out_dir": os.path.abspath(out_dir), "code": text, "total": 0,
               "bound": [], "skipped": [], "failed": [], "forced": []}
    if keys and all_missing:
        raise ExportError("--record 与 --all-missing 不能同时用", EXIT_INVALID)
    if keys:
        targets = list(keys)
    elif all_missing:
        targets = [record["record_key"] for record in store.list_records()
                   if record.get("attacker_formation_code") is None]
    else:
        raise ExportError("backfill-code 需要 --record <record_key>（可重复）或 --all-missing",
                          EXIT_INVALID)
    check = formation_self_check(text, decoded)
    slot_count = len(_formation_slot_races(decoded))
    # 补录也要图鉴：阵型码写本体、记录里的 attacker_summary 是战报的皮肤 raceId
    dictionary, _summoners = _reconstruct_sources(options)
    if keys:
        missing = [key for key in targets if not store.record_path(key).is_file()]
        if missing:
            raise ExportError("找不到这些记录：%s" % "、".join(missing), EXIT_INVALID)
    for key in targets:
        record = store.read_record(key)
        if record is None:
            summary["failed"].append({"record_key": key, "reason": "找不到这条记录"})
            continue
        summary["total"] += 1
        battle_summary = record.get("attacker_summary") or {}
        if not battle_summary:
            summary["skipped"].append({"record_key": key,
                                       "reason": "记录里没有 attacker_summary（战报可能没落盘）"})
            continue
        ok, detail = verify_code_against_summary(text, battle_summary, dictionary=dictionary)
        if ok:
            source = "manual_backfill_verified"
            note = ("backfill-code 人工补录：阵型码主精灵与本场战报逐格一致（英雄技 %r）；%s"
                    % (detail.get("report_hero"), detail.get("normalization_note") or ""))
        elif force:
            source = "manual_backfill_forced"
            note = ("backfill-code --force 强制绑定：**未通过**出战主精灵核验（%s）"
                    % (format_verify_detail(detail) or "主精灵集合不同"))
        else:
            reason = format_verify_detail(detail) or "主精灵集合不同"
            summary["skipped"].append({"record_key": key, "reason": reason,
                                      "code_slots": detail.get("code_slots"),
                                      "report_slots": detail.get("report_slots")})
            log("  x %s 跳过：%s" % (key, reason))
            continue
        before = record.get("attacker_formation_code")
        record["attacker_formation_code"] = text
        record["attacker_formation_source"] = source
        record["attacker_formation_self_check"] = check
        record["attacker_formation_note"] = note
        record["attacker_formation_verify"] = detail
        record["update_count"] = (_as_int(record.get("update_count")) or 0) + 1
        record["updated_at"] = _now_iso()
        warnings = list(record.get("warnings") or [])
        if not ok:
            mark = ("阵型码核验不通过（--force 强制绑定）："
                    + (format_verify_detail(detail) or "主精灵集合不同"))
            if mark not in warnings:
                warnings.append(mark)
        record["warnings"] = warnings
        notes = list(record.get("notes") or [])
        if ("阵型码：" + note) not in notes:
            notes.append("阵型码：" + note)
        record["notes"] = notes
        keeper = store.read_defender(key)
        finalize_record(record, keeper)
        try:
            store.write(record, None, keeper)
        except OSError as exc:
            summary["failed"].append({"record_key": key, "reason": "写入失败：%s" % exc})
            continue
        row = {"record_key": key, "previous": before, "source": source,
               "calibration_ready": bool(record.get("calibration_ready")),
               "missing_fields": list(record.get("missing_fields") or [])}
        summary["bound"].append(row)
        if not ok:
            summary["forced"].append(row)
            log("  ! %s 已强制绑定（核验未通过，已写入 warnings）" % key)
        else:
            log("  + %s 已绑定（主精灵 %d 格逐格一致）" % (key, slot_count))
    return summary


def reconstruct_attack_codes(out_dir=DEFAULT_OUT_DIR, keys=None, options=None, log=None,
                             **option_kwargs):
    """对缺阵型码的历史记录按「战报 + 背包」反编并逐格核验后绑定 → 摘要。

    与 `backfill-code` 的区别：backfill 用的是**用户手工复制**的一份代码，本函数用的是
    **每场自己的战报**（站位、契约、英雄技、阵型 id 都从 `raw.or` 读，皮肤种族从背包实例查），
    所以不同场次反编出的代码本来就可能不同（换阵型了）。

    诚实红线：反编自检（decode / encode 往返 / 官方口径 / 反向试装配逐格）**全部通过**才绑定，
    来源标 `battle_report_reconstructed`；任何一项不通过都不写码，只把原因留在摘要里。
    战报不携带的阵型加成 / 生效通灵技 / 元能技**一律留缺省**并写进 note。
    """
    log = log or _print
    store = BenchmarkStore(out_dir)
    if options is None:
        kwargs = dict(option_kwargs)
        kwargs.setdefault("capture_dir", DEFAULT_CAPTURE_DIR)
        kwargs.setdefault("roster_path", DEFAULT_ROSTER)
        kwargs.setdefault("load_sources", True)
        options = Options(out_dir=out_dir, code=None, active_code=False, **kwargs)
    summary = {"out_dir": os.path.abspath(out_dir), "total": 0, "bound": [], "skipped": [],
               "failed": [], "sources_available": None, "warnings": []}
    dictionary, summoners = _reconstruct_sources(options, summary["warnings"])
    summary["sources_available"] = bool(dictionary)
    if keys:
        targets = list(keys)
    else:
        targets = [record["record_key"] for record in store.list_records()
                   if record.get("attacker_formation_code") is None]
    missing = [key for key in targets if not store.record_path(key).is_file()]
    if missing:
        raise ExportError("找不到这些记录：%s" % "、".join(missing), EXIT_INVALID)
    for key in targets:
        record = store.read_record(key)
        if record is None:
            summary["failed"].append({"record_key": key, "reason": "找不到这条记录"})
            continue
        summary["total"] += 1
        inspection = store.read_inspection(key)
        battle = _battle_from_inspection(inspection)
        if battle is None:
            summary["skipped"].append({"record_key": key,
                                       "reason": "battle-inspection.json 缺失或没有 battles[0]"})
            continue
        own_team_id = record.get("own_team_id")
        # 按当前口径重算 attacker_summary（旧记录可能缺 icr 标记 —— 那是 battle_report 后来才补的），
        # 重算不出来（判不出我方队伍号）时退回记录里原有的那份。
        summary_obj = attacker_summary(battle, own_team_id)
        if not summary_obj.get("fighters"):
            summary_obj = record.get("attacker_summary") or summary_obj
        else:
            record["attacker_summary"] = summary_obj
        result = reconstruct_attacker_code(battle, own_team_id,
                                           roster_path=options.roster_path,
                                           dictionary=dictionary, summoners=summoners)
        if result.get("code") is None or not result.get("ok"):
            reason = result.get("failure") or "自检未通过"
            summary["skipped"].append({"record_key": key, "reason": reason,
                                       "notes": list(result.get("warnings") or [])[:6]})
            log("  x %s 跳过：%s" % (key, reason))
            continue
        code = result["code"]
        decoded = result.get("decoded") or formation_code.decode(code)
        check = formation_self_check(code, decoded)
        detail = _code_verify_of_reconstruction(result, summary_obj, dictionary)
        slot_count = len(_formation_slot_races(decoded))
        unverified = detail.get("unverified_slots") or []
        same_slot = list(result.get("same_slot_carries") or [])
        note = ("战报反编：主精灵 %d 格 + 契约/召唤占格与战报 own_team 逐格一致（英雄技 %r）；"
                "战报不携带 %s，这些字段留缺省%s%s"
                % (slot_count, result.get("hero_skill"),
                   "、".join(result.get("missing_fields") or []) or "（无缺项）",
                   ("；%d 个格子的背包实例缺失，反向试装配跳过（记为未核验）" % len(unverified))
                   if unverified else "",
                   ("；按官方携带表补同格神使 %d 只" % len(same_slot)) if same_slot else ""))
        record["attacker_formation_code"] = code
        record["attacker_formation_source"] = formation_code.RECONSTRUCT_SOURCE
        record["attacker_formation_self_check"] = check
        record["attacker_formation_note"] = note
        record["attacker_formation_verify"] = detail
        record["update_count"] = (_as_int(record.get("update_count")) or 0) + 1
        record["updated_at"] = _now_iso()
        notes = list(record.get("notes") or [])
        if ("阵型码：" + note) not in notes:
            notes.append("阵型码：" + note)
        record["notes"] = notes
        reasons = dict(record.get("missing_reasons") or {})
        reasons.pop("attacker_formation_code", None)
        record["missing_reasons"] = reasons
        keeper = store.read_defender(key)
        finalize_record(record, keeper)
        try:
            store.write(record, None, keeper)
        except OSError as exc:
            summary["failed"].append({"record_key": key, "reason": "写入失败：%s" % exc})
            continue
        row = {"record_key": key, "code": code, "slots": slot_count,
               "unverified_slots": list(detail.get("unverified_slots") or []),
               "missing_fields": list(result.get("missing_fields") or []),
               "calibration_ready": bool(record.get("calibration_ready")),
               "still_missing": list(record.get("missing_fields") or [])}
        summary["bound"].append(row)
        log("  + %s 已绑定（主精灵 %d 格逐格一致，缺省项：%s）"
            % (key, slot_count, "、".join(result.get("missing_fields") or []) or "无"))
    return summary

def cmd_reconstruct_attack_codes(args, log=None):
    """reconstruct-attack-codes 子命令：按「战报 + 背包」反编缺码记录。"""
    log = log or _print
    options = Options(out_dir=args.out_dir, capture_dir=DEFAULT_CAPTURE_DIR,
                      roster_path=getattr(args, "roster", DEFAULT_ROSTER), code=None,
                      active_code=False,
                      load_sources=not getattr(args, "no_load_sources", False),
                      cache_dir=getattr(args, "cache_dir", None) or DEFAULT_CACHE_DIR)
    summary = reconstruct_attack_codes(out_dir=args.out_dir, keys=getattr(args, "record", None),
                                       options=options, log=log)
    log("")
    log("反编完成：候选 %d 场（绑定 %d / 跳过 %d / 失败 %d）"
        % (summary["total"], len(summary["bound"]), len(summary["skipped"]),
           len(summary["failed"])))
    log("  官方资源：%s" % ("已加载（图鉴 + 召唤表）" if summary["sources_available"]
                             else "不可用（只做 decode/encode 自检）"))
    ready = sum(1 for row in summary["bound"] if row.get("calibration_ready"))
    log("  其中校准就绪 %d 场（剩下的多半还缺守阵）" % ready)
    for warning in summary["warnings"]:
        log("  提示：%s" % warning)
    if summary["failed"]:
        return EXIT_IO
    if not summary["bound"]:
        return EXIT_INVALID
    return EXIT_OK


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
                batch_warnings = []
                record, inspection, defender = build_record(
                    battle, source, options, pool, arena_info=arena_info,
                    warnings=batch_warnings)
                for item in batch_warnings:
                    _add_warning(summary, "%s：%s" % (os.path.basename(path), item))
                    log("    提示：%s" % item)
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
        # 我方阵型池（2_2_10 / 16_5_0）：形状来自 SWF 常量池，**没有实机样本**，
        # 采信前一律要过「与战报出战主精灵逐格一致」的核验（见 resolve_attacker_code）。
        self.own_formations = OwnFormationPool(roster_races=_roster_races(options.roster_path),
                                               dictionary=getattr(options, "dictionary", None),
                                               log=self.log)
        options.own_pool = self.own_formations
        self.stats = {"frames": 0, "defenders": 0, "arena_info": 0, "battles": 0,
                      "own_formations": 0,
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
        if command in formation_code.OWN_FORMATION_COMMANDS:
            if self.own_formations.accept(message, command):
                self.stats["own_formations"] += 1
            return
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
            battle_warnings = []
            record, inspection, defender = build_record(
                battle, source, self.options, self.pool, arena_info=self.arena_info,
                warnings=battle_warnings)
            action, final = self.store.upsert(record, inspection, defender)
        except OSError as exc:
            self.stats["failed"] += 1
            self.log("    写入失败：%s" % exc)
            return None
        self.stats[action] += 1
        for item in battle_warnings:
            self.log("    提示：%s" % item)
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
    log("  我方阵型帧 %d 条（内存池 %d 份；没有实机样本，只在逐格核验通过时绑定）"
        % (stats.get("own_formations", 0), len(session.own_formations)))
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
    """argparse 结果 → Options（`--own-name` 与 `--no-active-code` 一并带过去）。"""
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
                   defender_json=getattr(args, "defender_json", None),
                   own_names=getattr(args, "own_name", None),
                   active_code=not getattr(args, "no_active_code", False),
                   reconstruct_code=not getattr(args, "no_reconstruct_code", False),
                   cache_dir=getattr(args, "cache_dir", None) or DEFAULT_CACHE_DIR,
                   # 命令行显式打开官方资源加载（图鉴 / 召唤表）；--no-reconstruct-code 时也没必要读
                   load_sources=(not getattr(args, "no_reconstruct_code", False)
                                 and not getattr(args, "no_load_sources", False)))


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


def cmd_reparse(args, log=None):
    """reparse 子命令：重解析已落盘的 battle-inspection.json，刷新 record.json + index.json。"""
    log = log or _print
    options = options_from_args(args)
    summary = reparse_records(out_dir=args.out_dir, options=options,
                              keys=getattr(args, "record", None), log=log)
    log("")
    log("重解析完成：%d 场（更新 %d / 未变 %d / 失败 %d）"
        % (summary["total"], summary["updated"], summary["unchanged"], summary["failed"]))
    for item in summary["records"]:
        before, after = item.get("before") or {}, item.get("after") or {}
        changes = []
        for field in ("own_team_id", "own_team_source", "actual_winner", "opponent",
                      "defender_source", "attacker_formation_source", "calibration_ready"):
            if before.get(field) != after.get(field):
                changes.append("%s：%r → %r" % (field, before.get(field), after.get(field)))
        if changes:
            log("  %s  %s" % (item["record_key"], "；".join(changes)))
    for warning in summary["warnings"]:
        log("  提示：%s" % warning)
    if summary["failed"]:
        return EXIT_IO
    return EXIT_OK


def cmd_refresh_index(args, log=None):
    """refresh-index 子命令：按 record.json 重建 index.json。"""
    log = log or _print
    index = refresh_index(out_dir=args.out_dir, keys=getattr(args, "record", None))
    stats = index.get("stats") or {}
    log("索引已重建：%s" % os.path.abspath(os.path.join(args.out_dir, "index.json")))
    log("  记录 %d 场；校准就绪 %d 场 / 待补 %d 场"
        % (stats.get("total", 0), stats.get("calibration_ready", 0),
           stats.get("calibration_blocked", 0)))
    return EXIT_OK


def cmd_backfill_code(args, log=None):
    """backfill-code 子命令：把历史记录补上我方进攻阵型码（逐场核验出战主精灵）。"""
    log = log or _print
    options = options_from_args(args)
    options.code = None                                # 补录不用导入时的 --code 语义
    options.active_code = False
    summary = backfill_formation_code(
        out_dir=args.out_dir, code=args.code, keys=getattr(args, "record", None),
        all_missing=bool(getattr(args, "all_missing", False)),
        force=bool(getattr(args, "force", False)), options=options, log=log)
    log("")
    log("补录完成：候选 %d 场 / 已绑定 %d 场（其中 --force 强制 %d）/ 跳过 %d 场 / 失败 %d 场"
        % (summary["total"], len(summary["bound"]), len(summary["forced"]),
           len(summary["skipped"]), len(summary["failed"])))
    for item in summary["skipped"]:
        log("  - %s 未通过核验：%s" % (item["record_key"], item.get("reason")))
        code_slots = item.get("code_slots") or {}
        report_slots = item.get("report_slots") or {}
        if code_slots or report_slots:
            log("      代码主精灵：%s" % _slots_text(code_slots))
            log("      战报主精灵：%s" % _slots_text(report_slots))
    for item in summary["failed"]:
        log("  ! %s：%s" % (item["record_key"], item.get("reason")))
    if summary["bound"]:
        ready = [item for item in summary["bound"] if item.get("calibration_ready")]
        log("  其中补录后校准就绪：%d 场" % len(ready))
    if summary["failed"]:
        return EXIT_IO
    if summary["skipped"] and not summary["bound"]:
        return EXIT_INVALID
    return EXIT_OK


def _slots_text(slots):
    """{格子: 种族} → 「0:7629 1:6557 …」（格子按数字升序）。"""
    if not isinstance(slots, dict) or not slots:
        return "—"
    items = sorted(((int(key), value) for key, value in slots.items()), key=lambda row: row[0])
    return " ".join("%d:%s" % (slot, race) for slot, race in items)


def cmd_lookup_defender(args, log=None):
    """lookup-defender 子命令：按记录/玩家名回查 capture/ 历史守阵（只报告，不绑定）。"""
    log = log or _print
    options = options_from_args(args)
    summary, detail = lookup_capture_defenders(
        out_dir=args.out_dir, options=options, record_key=getattr(args, "record", None),
        name=getattr(args, "name", None), log=log)
    log("")
    log("回查：玩家名 %r（己方白名单：%s）"
        % (summary.get("name") or "—", "、".join(summary.get("owned") or []) or "未配置"))
    if summary.get("note"):
        log("  %s" % summary["note"])
    for item in summary.get("candidates") or []:
        mark = "完全一致" if item.get("exact") else "不完全一致（守阵可能已换）"
        log("  - %s（%s） 采集于 %s  %s" % (
            item.get("file") or "—", item.get("task") or "—",
            item.get("captured_time") or "未知时间", mark))
        log("      主精灵：%s" % " ".join(str(race) for race in item.get("races") or []))
        log("      与战报重叠：%d/%d（%.0f%%）" % (
            len(item.get("overlap") or []), len(item.get("races") or []),
            100.0 * (item.get("overlap_ratio") or 0)))
    if not (summary.get("candidates") or []):
        log("  capture/ 里没有可用的历史守阵候选")
    for warning in summary.get("warnings") or []:
        log("  提示：%s" % warning)
    if summary.get("candidates"):
        return EXIT_OK
    return EXIT_INVALID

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
    parser.add_argument("--own-name", action="append", default=None,
                        help="己方玩家名（可重复，或逗号分隔）；排位消息没有 ownTeamIds 时用来反推"
                             "我方队伍号。也可用环境变量 %s 或 <out-dir>/%s"
                        % (OWN_NAMES_ENV, OWN_PROFILE_NAME))
    parser.add_argument("--no-active-code", action="store_true",
                        help="本次不读 %s（不自动绑定我方出战阵型码）" % ACTIVE_CODE_NAME)
    parser.add_argument("--no-reconstruct-code", action="store_true",
                        help="不按「战报 + 背包」反编我方阵型码（默认开启；反编只在内存池与"
                             "出战阵型码都没命中时兜底，且逐格核验通过才绑定）")
    parser.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR,
                        help="官方资源缓存目录（默认 %s；反编做本体归组/契约归属/反向试装配"
                             "时离线读它，不联网）" % DEFAULT_CACHE_DIR)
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

    lookup = sub.add_parser("lookup-defender",
                            help="按记录/玩家名回查 capture/ 历史守阵（只报告候选与来源，不绑定）")
    lookup.add_argument("--out-dir", default=DEFAULT_OUT_DIR,
                        help="基准目录（默认 %s）" % DEFAULT_OUT_DIR)
    lookup.add_argument("--capture-dir", default=DEFAULT_CAPTURE_DIR,
                        help="守阵采集目录（默认 %s）" % DEFAULT_CAPTURE_DIR)
    lookup.add_argument("--record", help="按这条记录里的对手名回查")
    lookup.add_argument("--name", help="直接给对手玩家名（与 --record 二选一，可只给这个）")
    lookup.add_argument("--own-name", action="append", default=None,
                        help="己方玩家名（可重复）；用来排除自己的守阵")
    lookup.set_defaults(func=cmd_lookup_defender, roster=DEFAULT_ROSTER, code=None,
                        no_active_code=True, own_profile=True)

    reparse = sub.add_parser("reparse", help="重解析已落盘的 battle-inspection.json（刷新 record/index）")
    reparse.add_argument("--record", action="append", default=None,
                         help="只重解析这几条 record_key（可重复；默认全部）")
    _add_benchmark_options(reparse, with_defender_json=False)
    reparse.set_defaults(func=cmd_reparse)

    refresh = sub.add_parser("refresh-index", help="按 battles/*/record.json 重建 index.json")
    refresh.add_argument("--out-dir", default=DEFAULT_OUT_DIR,
                         help="基准目录（默认 %s）" % DEFAULT_OUT_DIR)
    refresh.add_argument("--record", action="append", default=None,
                         help="只刷新这几条 record_key（可重复；默认全部）")
    refresh.set_defaults(func=cmd_refresh_index)

    backfill = sub.add_parser("backfill-code",
                              help="给历史记录补录我方进攻阵型码（逐场核验出战主精灵）")
    backfill.add_argument("--out-dir", default=DEFAULT_OUT_DIR,
                          help="基准目录（默认 %s）" % DEFAULT_OUT_DIR)
    backfill.add_argument("--code", required=True,
                          help="我方进攻阵型码（AQ…LEGEND，会先解码校验）")
    backfill.add_argument("--record", action="append", default=None,
                          help="只补这条 record_key（可重复）")
    backfill.add_argument("--all-missing", action="store_true",
                          help="遍历所有缺阵型码的记录，只绑定通过出战主精灵核验的场次")
    backfill.add_argument("--force", action="store_true",
                          help="核验不通过也绑定（来源标 manual_backfill_forced，写明文告警）")
    backfill.add_argument("--roster", default=DEFAULT_ROSTER,
                          help="我方背包 JSON（只在需要时读取，默认 %s）" % DEFAULT_ROSTER)
    backfill.set_defaults(func=cmd_backfill_code)

    reconstruct = sub.add_parser(
        "reconstruct-attack-codes",
        help="按「战报 + 背包」反编缺阵型码的历史记录（逐格核验通过才绑定）")
    reconstruct.add_argument("--out-dir", default=DEFAULT_OUT_DIR,
                             help="基准目录（默认 %s）" % DEFAULT_OUT_DIR)
    reconstruct.add_argument("--record", action="append", default=None,
                             help="只反编这几条 record_key（可重复；默认所有缺码记录）")
    reconstruct.add_argument("--roster", default=DEFAULT_ROSTER,
                             help="我方背包 JSON（默认 %s）" % DEFAULT_ROSTER)
    reconstruct.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR,
                             help="官方资源缓存目录（默认 %s）" % DEFAULT_CACHE_DIR)
    reconstruct.add_argument("--no-load-sources", action="store_true",
                             help="不读官方资源（图鉴/召唤表），只做 decode/encode 自检；"
                                  "有契约精灵的场次会放弃反编")
    reconstruct.set_defaults(func=cmd_reconstruct_attack_codes, scene="auto")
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
