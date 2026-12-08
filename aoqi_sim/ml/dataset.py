# -*- coding: utf-8 -*-
"""Parquet 经验池、样本加权、去污染过滤与无泄露切分（周五深度学习 · D1a）。

设计文档：docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md 第 5.1 / 5.2 节

目录约定（统一根 data/ml_datasets/，相对程序目录）
--------------------------------------------------
    data/ml_datasets/
        schema_version.json                     版本号 + 字段说明 + 特征版本
        defenders_index.json                    defender_hash -> 守阵标准化 JSON（离线 100% 可重建）
        sim_rollouts/<week>.parquet             模拟仿真样本
        friday_probes/<week>-probe.parquet      周五新精灵探针样本
        real_pvp/real_battles.parquet           真实玩家战报

三条铁律
--------
1. **防刷分污染**：runaway_rate > 0（单完整回合单只出手 > 5 次）一律不进 clean 视图；
   unsupported_avg 过高的样本同样过滤（阈值可配，默认 2.0）。
2. **样本加权**：real 5.0 / probe 3.0 / sim 1.0 * 0.85^age_weeks（下限 0.15），可选乘 sqrt(seeds)。
3. **无泄露切分**：按 defender_hash 分组或按时间切分，并**显式校验**切分之间 defender_hash 与
   (attacker_sig, defender_hash) 交集为空——同一对攻守阵的不同随机种子绝不跨集合。
"""
from __future__ import annotations

import glob
import hashlib
import json
import math
import os
import shutil
import tempfile
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

DATASET_VERSION = "1.0"
#: 特征版本（与 features.py 的 UNIT_BLOCKS 一一对应；结构变化必须同步改这里）
FEATURE_VERSION = "d1a-1"

#: 样本类型
SOURCE_TYPES = ("sim", "probe", "real")

#: 类别 -> 子目录
CATEGORIES = ("sim_rollouts", "friday_probes", "real_pvp")
CATEGORY_DIRS = {"sim_rollouts": "sim_rollouts", "friday_probes": "friday_probes",
                 "real_pvp": "real_pvp"}

#: 同一 (攻阵, 守阵, 场景, 防御之力) 只保留一条聚合记录
DEDUPE_KEYS = ("attacker_sig", "defender_hash", "scene", "buff_id")

#: 真实战报默认权重；probe 次之；sim 为基础权重并按周衰减
SAMPLE_WEIGHTS = {"real": 5.0, "probe": 3.0, "sim": 1.0}
SIM_WEEK_DECAY = 0.85
SIM_WEIGHT_FLOOR = 0.15
ONE_WEEK_SECONDS = 7.0 * 24.0 * 3600.0

#: clean 视图默认阈值
DEFAULT_MAX_UNSUPPORTED = 2.0
DEFAULT_MAX_RUNAWAY_RATE = 0.0

SCHEMA_FILENAME = "schema_version.json"
DEFENDERS_FILENAME = "defenders_index.json"

#: 统一表结构（名字, pyarrow 类型, 说明）
FIELDS = (
    ("attacker_code", pa.string(), "攻方 AQ...LEGEND 阵型代码（可复现）"),
    ("attacker_sig", pa.string(), "攻方基因签名（无 src 时退化为代码哈希）"),
    ("attacker_affix", pa.int32(), "攻方阵型加成 0-9"),
    ("defender_hash", pa.string(), "守阵标准化 JSON 的 sha1 前 16 位"),
    ("defender_json_ref", pa.string(), "defenders_index.json#<hash>"),
    ("defender_affix", pa.int32(), "守方阵型加成 0-9"),
    ("scene", pa.string(), "场景：排位赛 / 经典竞技场 / 传奇竞技场 / 其他"),
    ("buff_id", pa.int32(), "排位防御之力 id（竞技场与未记录为 null）"),
    ("seeds_count", pa.int32(), "参与聚合的随机种子数"),
    ("win_rate", pa.float32(), "攻方胜率 0-1"),
    ("avg_rounds", pa.float32(), "平均回合数"),
    ("avg_alive", pa.float32(), "攻方平均存活数"),
    ("first_side_rate", pa.float32(), "攻方拿到首大回合先手的比例（未知为 null）"),
    ("runaway_rate", pa.float32(), "刷分场次比例（>0 直接污染）"),
    ("unsupported_avg", pa.float32(), "每场未建模机制（去重）条数"),
    ("source_type", pa.string(), "sim / probe / real"),
    ("sim_engine_version", pa.string(), "产生该样本的引擎或来源标识"),
    ("timestamp", pa.float64(), "采集时间（unix epoch 秒，统一为浮点）"),
    ("week_tag", pa.string(), "周标签，如 2026-12-W2"),
    ("species_ids_json", pa.string(), "攻方本体 race_id 列表 JSON（按新精灵快速过滤/抹除）"),
)

SCHEMA = pa.schema([(name, kind) for name, kind, _desc in FIELDS])
FIELD_NAMES = tuple(name for name, _kind, _desc in FIELDS)
_INT_FIELDS = ("attacker_affix", "defender_affix", "buff_id", "seeds_count")
_FLOAT_FIELDS = ("win_rate", "avg_rounds", "avg_alive", "first_side_rate", "runaway_rate",
                 "unsupported_avg", "timestamp")


class DatasetError(ValueError):
    """经验池读写/切分不合法（中文原因，可直接展示）。"""


# ---------------------------------------------------------------- 路径与版本

def default_base_dir():
    """仓库根下的 data/ml_datasets（绝对路径）。"""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(root, "data", "ml_datasets")


def week_tag_of(timestamp=None, weeks_ago=0):
    """unix 时间戳 -> 周标签（ISO 周，如 2026-12-W2；按自然周，周一为起点）。"""
    if timestamp is None:
        timestamp = time.time()
    moment = datetime.fromtimestamp(float(timestamp) - float(weeks_ago) * ONE_WEEK_SECONDS,
                                    tz=timezone.utc)
    iso = moment.isocalendar()
    return "%04d-%02d-W%02d" % (iso[0], iso[1], iso[2])


def _timestamp_of(value):
    """float / int / ISO 字符串 -> unix epoch 秒（无法解析时返回 None）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        out = float(value)
        return out if math.isfinite(out) else None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def schema_document():
    """schema_version.json 的内容（版本号 + 字段说明 + 特征版本）。"""
    return {
        "dataset_version": DATASET_VERSION,
        "feature_version": FEATURE_VERSION,
        "created_by": "aoqi_sim.ml.dataset",
        "compression": "zstd",
        "dedupe_keys": list(DEDUPE_KEYS),
        "fields": [{"name": name, "type": str(kind), "description": desc}
                   for name, kind, desc in FIELDS],
        "categories": list(CATEGORIES),
        "sample_weights": dict(SAMPLE_WEIGHTS),
        "sim_week_decay": SIM_WEEK_DECAY,
        "sim_weight_floor": SIM_WEIGHT_FLOOR,
        "clean_filter": {"max_runaway_rate": DEFAULT_MAX_RUNAWAY_RATE,
                         "max_unsupported_avg": DEFAULT_MAX_UNSUPPORTED},
        "notes": [
            "first_side_rate / avg_rounds / avg_alive 未知时写 null（读出来是 NaN），不伪造 0",
            "defender_json_ref 指向 defenders_index.json 的键，保证任意记录都能离线重建守阵特征",
        ],
    }


def _atomic_write_text(path, text):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=directory, delete=False,
                                         suffix=".tmp")
    try:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    finally:
        handle.close()
    os.replace(handle.name, path)


def ensure_layout(base_dir=None):
    """建立经验池目录结构与 schema_version.json（幂等；已存在不覆盖）。"""
    base = os.path.abspath(base_dir or default_base_dir())
    for name in CATEGORIES:
        os.makedirs(os.path.join(base, CATEGORY_DIRS[name]), exist_ok=True)
    path = os.path.join(base, SCHEMA_FILENAME)
    if not os.path.isfile(path):
        _atomic_write_text(path, json.dumps(schema_document(), ensure_ascii=False, indent=2) + "\n")
    return base


def read_schema_version(base_dir=None):
    """读 schema_version.json（不存在返回 None）。"""
    path = os.path.join(os.path.abspath(base_dir or default_base_dir()), SCHEMA_FILENAME)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8-sig") as stream:
        return json.load(stream)


# ---------------------------------------------------------------- 守阵索引

def defender_canonical(defender):
    """守阵 -> 可哈希的标准化 dict（只保留复现特征必需的三段：阵型、记录、防御之力）。"""
    if isinstance(defender, dict):
        formation = defender.get("cf")
        if formation is None:
            formation = defender.get("formation")
        records = defender.get("records")
        if records is None:
            records = defender.get("pets") or defender.get("cl") or {}
        buff = defender.get("defense_buff", defender.get("buff_id"))
        out = {"uid": defender.get("uid"), "name": defender.get("name"),
               "cf": formation, "records": records}
        if buff is not None:
            out["defense_buff"] = buff
        return out
    raise DatasetError("守阵应为 dict：%r" % (type(defender).__name__,))


def defender_hash(defender):
    """守阵 -> 稳定哈希（标准化 JSON 的 sha1 前 16 位）。"""
    payload = json.dumps(defender_canonical(defender), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), default=str)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def load_defenders_index(base_dir=None):
    """读 defenders_index.json（不存在返回 {"version", "defenders": {}}）。"""
    path = os.path.join(os.path.abspath(base_dir or default_base_dir()), DEFENDERS_FILENAME)
    if not os.path.isfile(path):
        return {"version": DATASET_VERSION, "defenders": {}}
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or not isinstance(data.get("defenders"), dict):
        return {"version": DATASET_VERSION, "defenders": {}}
    return data


def save_defenders_index(index, base_dir=None):
    """写 defenders_index.json（原子写）。"""
    base = ensure_layout(base_dir)
    payload = {"version": DATASET_VERSION,
               "updated_at": datetime.now(timezone.utc).isoformat(),
               "defenders": index.get("defenders") or {}}
    _atomic_write_text(os.path.join(base, DEFENDERS_FILENAME),
                       json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    return os.path.join(base, DEFENDERS_FILENAME)


def register_defender(defender, index=None):
    """登记守阵 -> (hash, ref)；已登记且内容一致时不重复写。"""
    canonical = defender_canonical(defender)
    digest = defender_hash(canonical)
    index = index if index is not None else {"version": DATASET_VERSION, "defenders": {}}
    index.setdefault("defenders", {})[digest] = canonical
    return digest, "%s#%s" % (DEFENDERS_FILENAME, digest)


def defender_of(ref, index=None, base_dir=None):
    """defender_json_ref -> 守阵 dict（离线重建守阵特征的唯一入口）。"""
    index = index if index is not None else load_defenders_index(base_dir)
    key = str(ref)
    if "#" in key:
        key = key.split("#", 1)[1]
    defender = (index.get("defenders") or {}).get(key)
    if defender is None:
        raise DatasetError("守阵索引里没有 %s（defenders_index.json 不完整）" % (key,))
    return defender

# ---------------------------------------------------------------- 记录归一与写入

def _coerce_int(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _coerce_float(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _code_signature(code):
    """阵型代码 -> 稳定签名（没有 src/roster 时 attacker_sig 的退化口径）。"""
    payload = hashlib.sha1(str(code or "").encode("utf-8")).hexdigest()[:16]
    return "code:%s" % payload


def normalize_record(record):
    """一条样本 -> 严格符合 SCHEMA 的 dict（字段缺失按 None，数值做类型与范围收敛）。"""
    if not isinstance(record, dict):
        raise DatasetError("样本应为 dict：%r" % (type(record).__name__,))
    out = {}
    for name in FIELD_NAMES:
        out[name] = record.get(name)
    for name in ("attacker_code", "attacker_sig", "defender_hash", "scene", "source_type",
                 "sim_engine_version", "week_tag"):
        value = out.get(name)
        out[name] = None if value is None else str(value)
    if not out.get("attacker_code"):
        raise DatasetError("样本缺少 attacker_code")
    if not out.get("source_type"):
        raise DatasetError("样本缺少 source_type（sim / probe / real）")
    if out["source_type"] not in SOURCE_TYPES:
        raise DatasetError("source_type 只能是 %s，收到 %r"
                           % ("、".join(SOURCE_TYPES), out["source_type"]))
    if not out.get("attacker_sig"):
        out["attacker_sig"] = _code_signature(out["attacker_code"])
    if not out.get("defender_hash"):
        raise DatasetError("样本缺少 defender_hash（先 register_defender 或用 defender 字段）")
    if not out.get("defender_json_ref"):
        out["defender_json_ref"] = "%s#%s" % (DEFENDERS_FILENAME, out["defender_hash"])
    for name in _INT_FIELDS:
        out[name] = _coerce_int(out.get(name))
    for name in _FLOAT_FIELDS:
        out[name] = _coerce_float(out.get(name))
    if out.get("timestamp") is None:
        out["timestamp"] = float(time.time())
    if not out.get("week_tag"):
        out["week_tag"] = week_tag_of(out["timestamp"])
    win = _coerce_float(out.get("win_rate"), None)
    if win is None:
        raise DatasetError("样本缺少 win_rate（或不是有限数值）")
    out["win_rate"] = float(min(1.0, max(0.0, win)))
    if out.get("seeds_count") is None:
        out["seeds_count"] = 1
    out["seeds_count"] = max(1, int(out["seeds_count"]))
    for name in ("runaway_rate", "unsupported_avg"):
        if out.get(name) is None:
            out[name] = 0.0
        out[name] = float(max(0.0, out[name]))
    species = out.get("species_ids_json")
    if species is None:
        out["species_ids_json"] = "[]"
    elif not isinstance(species, str):
        out["species_ids_json"] = json.dumps(list(species or []), ensure_ascii=False)
    else:
        try:
            json.loads(species)
        except ValueError:
            raise DatasetError("species_ids_json 不是合法 JSON：%r" % (species,))
    for name in ("attacker_affix", "defender_affix"):
        value = out.get(name)
        out[name] = None if value is None else int(min(9, max(0, value)))
    buff = out.get("buff_id")
    out["buff_id"] = None if buff is None else int(buff)
    return out


def record_key(record):
    """去重键（同一攻守阵 + 场景 + 防御之力只保留最新一条）。"""
    return tuple(record.get(name) for name in DEDUPE_KEYS)


def _partition_path(base_dir, category, partition_name):
    if category not in CATEGORIES:
        raise DatasetError("category 只能是 %s，收到 %r" % ("、".join(CATEGORIES), category))
    name = str(partition_name or "").strip()
    if not name:
        raise DatasetError("partition_name 不能为空")
    for bad in ("/", "\\", "..", ":"):
        if bad in name:
            raise DatasetError("partition_name 不能包含 %r：%r" % (bad, name))
    if not name.endswith(".parquet"):
        name += ".parquet"
    return os.path.join(os.path.abspath(base_dir), CATEGORY_DIRS[category], name)


def _read_table(path):
    if not os.path.isfile(path):
        return None
    try:
        return pq.read_table(path)
    except Exception as exc:                                   # noqa: BLE001 - 坏文件按错误抛出
        raise DatasetError("Parquet 读取失败：%s（%s）" % (path, exc))


def _write_table(table, path):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("wb", dir=directory, delete=False, suffix=".tmp")
    handle.close()
    try:
        pq.write_table(table, handle.name, compression="zstd")
        os.replace(handle.name, path)
    finally:
        if os.path.exists(handle.name):
            try:
                os.unlink(handle.name)
            except OSError:                                    # pragma: no cover - 清理失败不致命
                pass
    return path


def _to_table(rows):
    """规范化后的 dict 列表 -> pyarrow Table（严格按 SCHEMA 建表）。"""
    columns = dict((name, [row.get(name) for row in rows]) for name in FIELD_NAMES)
    return pa.table(columns, schema=SCHEMA)


def append_records(records, category, partition_name, base_dir=None, defenders=None,
                   dedupe=True):
    """增量追加样本到某个分区（原子写入 + schema 校验 + 去重合并）。

    参数
    ----
    records：样本 dict 列表；可带 defender（原始守阵 dict），本函数会自动登记进
        defenders_index.json 并把 defender_hash / defender_json_ref 写全。
    category：sim_rollouts / friday_probes / real_pvp。
    partition_name：分区文件名（不含目录；自动补 .parquet）。
    dedupe：True 时按 DEDUPE_KEYS 去重并保留最新一条。

    返回 {"path", "rows", "written", "skipped", "total_before"}。
    """
    base = ensure_layout(base_dir)
    path = _partition_path(base, category, partition_name)
    index = load_defenders_index(base)
    index_changed = False
    for key, value in (defenders or {}).items():
        index.setdefault("defenders", {})[str(key)] = value
        index_changed = True
    rows = []
    skipped = 0
    for record in records or ():
        if not isinstance(record, dict):
            skipped += 1
            continue
        item = dict(record)
        defender = item.pop("defender", None)
        if defender is not None:
            digest, ref = register_defender(defender, index)
            index_changed = True
            item.setdefault("defender_hash", digest)
            item.setdefault("defender_json_ref", ref)
        elif item.get("defender_hash") and not item.get("defender_json_ref"):
            item["defender_json_ref"] = "%s#%s" % (DEFENDERS_FILENAME, item["defender_hash"])
        item = normalize_record(item)
        rows.append(item)
    if index_changed:
        save_defenders_index(index, base)
    old = _read_table(path)
    total_before = int(old.num_rows) if old is not None else 0
    if old is not None and old.num_rows:
        frame = pd.concat([old.to_pandas(), pd.DataFrame(rows)], ignore_index=True)
        if dedupe:
            frame = frame.drop_duplicates(subset=list(DEDUPE_KEYS), keep="last")
        combined = frame.to_dict("records")
    else:
        combined = rows
        if dedupe and combined:
            frame = pd.DataFrame(combined)
            frame = frame.drop_duplicates(subset=list(DEDUPE_KEYS), keep="last")
            combined = frame.to_dict("records")
    table = _to_table([normalize_record(row) for row in combined])
    _write_table(table, path)
    return {"path": path, "rows": int(table.num_rows), "written": len(rows),
            "skipped": skipped, "total_before": total_before}


def partitions_of(base_dir=None, categories=None):
    """列出分区文件（按类别过滤；返回 [(类别, 路径)]）。"""
    base = os.path.abspath(base_dir or default_base_dir())
    names = []
    for category in (categories or CATEGORIES):
        if category not in CATEGORIES:
            raise DatasetError("未知类别：%r" % (category,))
        names.append(category)
    out = []
    for category in names:
        pattern = os.path.join(base, CATEGORY_DIRS[category], "**", "*.parquet")
        for path in sorted(glob.glob(pattern, recursive=True)):
            out.append((category, path))
    return out


# ---------------------------------------------------------------- 读取与过滤

def _species_list(text):
    try:
        value = json.loads(text or "[]")
    except ValueError:
        return []
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            continue
    return out


def load_dataset(base_dir=None, categories=None, filter_clean=True, max_unsupported=None,
                 max_runaway_rate=None, exclude_species=None, include_species=None,
                 attach_weights=False, use_seeds=True, reference_time=None):
    """读经验池 -> pandas DataFrame（可选 clean 过滤、抹除指定精灵、附样本权重）。

    参数
    ----
    categories：只读哪些类别（缺省全部：sim_rollouts / friday_probes / real_pvp）。
    filter_clean：严格过滤 runaway_rate > max_runaway_rate（默认 0）与
        unsupported_avg > max_unsupported（默认 2.0）的样本，防止模型学会卡模拟器漏洞刷分。
    exclude_species：为 D3「模拟历史周五回测」提供一键干净过滤——出现在
        species_ids_json 里的样本整条丢弃（人为抹掉某核心的全部历史样本）。
    include_species：只保留包含这些本体的样本（可选；与 exclude_species 互斥）。
    """
    base = ensure_layout(base_dir)
    tables = []
    for _category, path in partitions_of(base, categories):
        table = _read_table(path)
        if table is not None and table.num_rows:
            tables.append(table)
    if not tables:
        return pd.DataFrame(columns=list(FIELD_NAMES))
    frame = pa.concat_tables(tables).to_pandas()
    frame = frame.reindex(columns=list(FIELD_NAMES))
    if filter_clean:
        limit_runaway = (DEFAULT_MAX_RUNAWAY_RATE if max_runaway_rate is None
                         else float(max_runaway_rate))
        limit_unsupported = (DEFAULT_MAX_UNSUPPORTED if max_unsupported is None
                             else float(max_unsupported))
        runaway = frame["runaway_rate"].fillna(0.0)
        unsupported = frame["unsupported_avg"].fillna(0.0)
        frame = frame[(runaway <= limit_runaway) & (unsupported <= limit_unsupported)]
    if exclude_species:
        banned = set(int(item) for item in exclude_species)
        mask = [not (set(_species_list(text)) & banned) for text in frame["species_ids_json"]]
        frame = frame[np.asarray(mask, dtype=bool)] if len(frame) else frame
    if include_species:
        wanted = set(int(item) for item in include_species)
        mask = [bool(set(_species_list(text)) & wanted) for text in frame["species_ids_json"]]
        frame = frame[np.asarray(mask, dtype=bool)] if len(frame) else frame
    frame = frame.reset_index(drop=True)
    if attach_weights and len(frame):
        frame["sample_weight"] = compute_sample_weights(
            frame, reference_time=reference_time, use_seeds=use_seeds)
    return frame


# ---------------------------------------------------------------- 样本加权

def compute_sample_weights(frame, reference_time=None, use_seeds=True,
                           sim_decay=SIM_WEEK_DECAY, floor=SIM_WEIGHT_FLOOR):
    """样本权重：real 5.0 / probe 3.0 / sim 1.0 * sim_decay^age_weeks（下限 floor）。

    age_weeks = (reference_time - timestamp) / 7 天，负值按 0（未来时间戳不放大权重）。
    use_seeds=True 时再乘 sqrt(seeds_count)（多种子聚合样本信噪比更高）。
    参考时间缺省取该批次最大 timestamp（最新一批样本的 sim 权重恰好 = 1.0）。
    """
    if len(frame) == 0:
        return np.zeros(0, dtype=np.float64)
    timestamps = pd.to_numeric(frame["timestamp"], errors="coerce").astype(float)
    if reference_time is None:
        reference = float(timestamps.max()) if timestamps.notna().any() else time.time()
    else:
        reference = float(reference_time)
    seeds = pd.to_numeric(frame["seeds_count"], errors="coerce").fillna(1.0).astype(float)
    seeds = seeds.clip(lower=1.0)
    out = np.zeros(len(frame), dtype=np.float64)
    source = frame["source_type"].astype(str)
    for position in range(len(frame)):
        kind = source.iat[position]
        base = float(SAMPLE_WEIGHTS.get(kind, SAMPLE_WEIGHTS["sim"]))
        if kind == "sim":
            moment = timestamps.iat[position]
            if moment != moment:                              # NaN
                age_weeks = 0.0
            else:
                age_weeks = max(0.0, (reference - float(moment)) / ONE_WEEK_SECONDS)
            base = float(SAMPLE_WEIGHTS["sim"]) * (float(sim_decay) ** age_weeks)
            base = max(float(floor), base)
        if use_seeds:
            base *= math.sqrt(float(seeds.iat[position]))
        out[position] = base
    return out


# ---------------------------------------------------------------- 无泄露切分

def _check_no_leakage(parts):
    """校验切分之间 defender_hash 与 (attacker_sig, defender_hash) 交集为空。"""
    names = list(parts)
    defenders = dict((name, set(parts[name]["defender_hash"].astype(str))) for name in names)
    pairs = dict((name, set(zip(parts[name]["attacker_sig"].astype(str),
                                parts[name]["defender_hash"].astype(str)))) for name in names)
    for i, left in enumerate(names):
        for right in names[i + 1:]:
            shared = defenders[left] & defenders[right]
            if shared:
                raise DatasetError("切分泄露：%s 与 %s 共享 %d 个 defender_hash（示例 %s）"
                                   % (left, right, len(shared), sorted(shared)[:3]))
            shared_pairs = pairs[left] & pairs[right]
            if shared_pairs:
                raise DatasetError("切分泄露：%s 与 %s 共享 %d 对 (attacker_sig, defender_hash)"
                                   "（示例 %s）" % (left, right, len(shared_pairs),
                                                    sorted(shared_pairs)[:3]))
    return True


def split_by_defender_group(frame, val_ratio=0.15, test_ratio=0.15, seed=42,
                            group_key="defender_hash"):
    """按守阵严格分组切分 -> {"train", "val", "test"}（GroupShuffleSplit 语义）。

    同一个 defender_hash 只会落在其中一个集合里，因此同一对攻守阵的不同随机种子
    不会跨集合；返回前会显式校验交集为空（不通过直接抛 DatasetError）。
    """
    if len(frame) == 0:
        raise DatasetError("经验池为空，无法切分")
    val_ratio = float(val_ratio)
    test_ratio = float(test_ratio)
    if not 0.0 <= val_ratio < 1.0 or not 0.0 <= test_ratio < 1.0:
        raise DatasetError("val_ratio / test_ratio 必须在 [0, 1) 内")
    if val_ratio + test_ratio >= 1.0:
        raise DatasetError("val_ratio + test_ratio 必须小于 1")
    groups = sorted(set(frame[group_key].astype(str)))
    if len(groups) < 3:
        raise DatasetError("守阵分组数不足（%d 个），无法切出 train/val/test" % (len(groups),))
    rng = np.random.RandomState(int(seed))
    order = rng.permutation(len(groups))
    total = len(groups)
    n_test = int(round(total * test_ratio))
    n_val = int(round(total * val_ratio))
    if test_ratio > 0 and n_test == 0:
        n_test = 1
    if val_ratio > 0 and n_val == 0:
        n_val = 1
    if n_test + n_val >= total:
        raise DatasetError("守阵分组数不足（%d 个）以切出 val=%d / test=%d"
                           % (total, n_val, n_test))
    test_group = [groups[index] for index in order[:n_test]]
    val_group = [groups[index] for index in order[n_test:n_test + n_val]]
    keys = frame[group_key].astype(str)
    parts = {
        "test": frame[keys.isin(test_group)].reset_index(drop=True),
        "val": frame[keys.isin(val_group)].reset_index(drop=True),
        "train": frame[~keys.isin(test_group + val_group)].reset_index(drop=True),
    }
    for name in ("train", "val", "test"):
        if parts[name].empty:
            raise DatasetError("切分后 %s 为空（守阵分组数 %d）" % (name, total))
    _check_no_leakage(parts)
    return parts


def split_by_time(frame, cutoff_timestamp, group_key="defender_hash"):
    """按时间切分 -> {"train": ts < cutoff, "test": ts >= cutoff}（历史周训 / 本周验证）。

    同样校验两部分 defender_hash 与 (attacker_sig, defender_hash) 交集为空。
    """
    if len(frame) == 0:
        raise DatasetError("经验池为空，无法切分")
    cutoff = _timestamp_of(cutoff_timestamp)
    if cutoff is None:
        raise DatasetError("cutoff_timestamp 不是合法时间：%r" % (cutoff_timestamp,))
    timestamps = pd.to_numeric(frame["timestamp"], errors="coerce")
    parts = {
        "train": frame[timestamps < cutoff].reset_index(drop=True),
        "test": frame[timestamps >= cutoff].reset_index(drop=True),
    }
    for name in ("train", "test"):
        if parts[name].empty:
            raise DatasetError("按 %s 切分后 %s 为空（cutoff=%s）"
                               % (week_tag_of(cutoff), name, cutoff))
    _check_no_leakage(parts)
    return parts

# ---------------------------------------------------------------- 真实战报导入

#: 战报场景标记 -> 本项目场景名
REAL_SCENE_NAMES = {"rank": "排位赛", "ranked": "排位赛", "paiwei": "排位赛",
                    "arena": "经典竞技场", "classic": "经典竞技场",
                    "legend": "传奇竞技场", "传奇竞技场": "传奇竞技场",
                    "排位赛": "排位赛", "经典竞技场": "经典竞技场"}


def default_benchmark_dir():
    """仓库根下的 data/pvp_benchmarks（绝对路径）。"""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(root, "data", "pvp_benchmarks")


def _read_json(path):
    with open(path, encoding="utf-8-sig") as stream:
        return json.load(stream)


#: 进程级 `SpeciesFeatureBank(src, {})` 缓存（2026-12-08，D1a-fix）。
#:
#: `_attacker_species` 原先在**每一只 fighter 的循环体内**新建一次 `SpeciesFeatureBank`，
#: 而建这个簿等于把整份图鉴索引（数千只本体）重建一遍 —— 单条战报 1.6~2.9 s、55 条真实
#: 战报累计 84 s，是 `--import-real` 端到端耗时的唯一瓶颈（实测：仿真只占 25 s）。
#: 改成按 `id(src)` 缓存后，整批导入只建一次索引。
_SPECIES_BASE_BANK_CACHE = {}


def _species_base_bank(src):
    """按 `src` 对象复用一份空背包的 `SpeciesFeatureBank`（拿 `base_of` 归体用）。"""
    key = id(src)
    cached = _SPECIES_BASE_BANK_CACHE.get(key)
    if cached is not None and cached[0] is src:
        return cached[1]
    from .features import SpeciesFeatureBank

    bank = SpeciesFeatureBank(src, {})
    # 只保留最近一份：调用方几乎总是用同一个 context 的 src
    _SPECIES_BASE_BANK_CACHE.clear()
    _SPECIES_BASE_BANK_CACHE[key] = (src, bank)
    return bank


def _attacker_species(record, src=None):
    """战报 attacker_summary.fighters -> 攻方本体 race_id 列表（去重保序）。"""
    out = []
    fighters = ((record.get("attacker_summary") or {}).get("fighters")) or []
    bank = None
    if src:
        try:
            bank = _species_base_bank(src)                 # 索引只建一次，不再逐 fighter 重建
        except Exception:                                  # noqa: BLE001 - 归体失败按原值
            bank = None
    for fighter in fighters:
        if not isinstance(fighter, dict):
            continue
        race = _coerce_int(fighter.get("race_id"))
        if race is None:
            continue
        if bank is not None:
            try:
                race = bank.base_of(race) or race
            except Exception:                              # noqa: BLE001 - 单只归体失败按原值
                pass
        if race not in out:
            out.append(int(race))
    return out


def _real_record_of(record, defender, defender_digest, src=None, roster=None):
    """一条真实战报 -> 经验池样本（无法确定的关键字段按 None，绝不伪造）。"""
    code = record.get("attacker_formation_code")
    if not code:
        attack_summary = record.get("attacker_summary") or {}
        code = attack_summary.get("formation_code")
    if not code:
        raise DatasetError("战报缺少 attacker_formation_code")
    signature = None
    if src and roster is not None:
        try:
            from .features import resolve_genome
            signature = resolve_genome(code, roster, src).signature()
        except Exception:                                      # noqa: BLE001 - 解析失败退化
            signature = None
    scene = REAL_SCENE_NAMES.get(str(record.get("scene") or "").strip(), None)
    if scene is None:
        scene = REAL_SCENE_NAMES.get(str(record.get("scene_note") or "").strip(), None)
    if scene is None:
        scene = "其他"
    buff = None
    for source in (defender, record.get("opponent"),
                   record.get("defender_summary"), record.get("defender_formation")):
        if isinstance(source, dict):
            for key in ("defense_buff", "buff_id", "bi"):
                value = _coerce_int(source.get(key))
                if value is not None:
                    buff = value
                    break
        if buff is not None:
            break
    own_team = _coerce_int(record.get("own_team_id"))
    winner = _coerce_int(record.get("winner"))
    win_rate = None
    if own_team is not None and winner is not None:
        win_rate = 1.0 if winner == own_team else 0.0
    timestamp = _timestamp_of(record.get("created_at")) or _timestamp_of(
        record.get("updated_at")) or time.time()
    battle = record.get("battle_summary") or {}
    return {
        "attacker_code": str(code),
        "attacker_sig": signature,
        "attacker_affix": _coerce_int((record.get("attacker_formation") or {}).get("a")),
        "defender_hash": defender_digest,
        "defender_json_ref": "%s#%s" % (DEFENDERS_FILENAME, defender_digest),
        "defender_affix": _coerce_int((defender or {}).get("cf", {}).get("addpi")
                                      if isinstance((defender or {}).get("cf"), dict) else None),
        "scene": scene,
        "buff_id": buff,
        "seeds_count": 1,
        "win_rate": win_rate,
        "avg_rounds": None,
        "avg_alive": None,
        "first_side_rate": None,
        "runaway_rate": 0.0,
        "unsupported_avg": 0.0,
        "source_type": "real",
        "sim_engine_version": "real:%s" % (record.get("battle_id") or record.get("record_key")),
        "timestamp": float(timestamp),
        "week_tag": week_tag_of(timestamp),
        "species_ids_json": json.dumps(_attacker_species(record, src), ensure_ascii=False),
    }


def import_real_pvp_benchmarks(bench_dir=None, base_dir=None, include_unready=False,
                               src=None, roster=None, max_records=None, dry_run=False):
    """扫 data/pvp_benchmarks 的真实战报，导入 real_pvp/real_battles.parquet。

    只认 record.json + defender.json 齐全且 calibration_ready=True 的样本（默认）；
    单条战报解析失败只记原因、不中断整批（返回统计里能看到逐条原因）。

    返回 {"scanned", "imported", "skipped", "reasons", "path", "rows", "records"}。
    """
    bench = os.path.abspath(bench_dir or default_benchmark_dir())
    battles = os.path.join(bench, "battles")
    stats = {"scanned": 0, "imported": 0, "skipped": 0, "reasons": {}, "path": None,
             "rows": 0, "records": []}
    if not os.path.isdir(battles):
        stats["reasons"]["battles_dir_missing"] = 1
        return stats
    index = load_defenders_index(base_dir)
    rows = []
    for name in sorted(os.listdir(battles)):
        folder = os.path.join(battles, name)
        if not os.path.isdir(folder):
            continue
        stats["scanned"] += 1
        record_path = os.path.join(folder, "record.json")
        defender_path = os.path.join(folder, "defender.json")
        if not os.path.isfile(record_path):
            stats["reasons"]["record_missing"] = stats["reasons"].get("record_missing", 0) + 1
            stats["skipped"] += 1
            continue
        try:
            record = _read_json(record_path)
        except (OSError, ValueError) as exc:
            stats["reasons"]["record_unreadable"] = stats["reasons"].get("record_unreadable", 0) + 1
            stats["skipped"] += 1
            continue
        if not include_unready and not record.get("calibration_ready"):
            stats["reasons"]["not_calibration_ready"] = (
                stats["reasons"].get("not_calibration_ready", 0) + 1)
            stats["skipped"] += 1
            continue
        if not os.path.isfile(defender_path):
            stats["reasons"]["defender_missing"] = stats["reasons"].get("defender_missing", 0) + 1
            stats["skipped"] += 1
            continue
        try:
            defender = _read_json(defender_path)
        except (OSError, ValueError):
            stats["reasons"]["defender_unreadable"] = (
                stats["reasons"].get("defender_unreadable", 0) + 1)
            stats["skipped"] += 1
            continue
        try:
            digest, _ref = register_defender(defender, index)
            row = _real_record_of(record, defender, digest, src=src, roster=roster)
            if row.get("win_rate") is None:
                raise DatasetError("战报缺少 winner / own_team_id")
        except (DatasetError, ValueError, TypeError, KeyError) as exc:
            reason = "invalid:%s" % (exc,)
            stats["reasons"][reason] = stats["reasons"].get(reason, 0) + 1
            stats["skipped"] += 1
            continue
        rows.append(row)
        stats["records"].append({"record_key": record.get("record_key"),
                                 "defender_hash": digest, "scene": row["scene"],
                                 "win_rate": row["win_rate"]})
        if max_records is not None and len(rows) >= int(max_records):
            break
    if dry_run:
        stats["imported"] = len(rows)
        stats["rows"] = len(rows)
        return stats
    if rows:
        result = append_records(rows, "real_pvp", "real_battles", base_dir=base_dir,
                                defenders=index.get("defenders"))
        save_defenders_index(index, base_dir)
        stats["path"] = result["path"]
        stats["rows"] = result["rows"]
    stats["imported"] = len(rows)
    # 同一 (攻阵, 守阵, 场景, 防御之力) 的多场战报会按 DEDUPE_KEYS 折叠成一条聚合记录，
    # 这里显式把差额记下来，避免「导入 55 条但只有 53 行」看起来像丢数据。
    stats["deduped"] = max(0, int(stats["imported"]) - int(stats["rows"]))
    return stats


__all__ = [
    "CATEGORIES", "DATASET_VERSION", "DEFAULT_MAX_RUNAWAY_RATE", "DEFAULT_MAX_UNSUPPORTED",
    "DEDUPE_KEYS", "DEFENDERS_FILENAME", "DatasetError", "FEATURE_VERSION", "FIELDS",
    "FIELD_NAMES", "SAMPLE_WEIGHTS", "SCHEMA", "SIM_WEEK_DECAY", "SIM_WEIGHT_FLOOR",
    "SOURCE_TYPES", "append_records", "compute_sample_weights", "default_base_dir",
    "default_benchmark_dir", "defender_hash", "defender_of", "ensure_layout",
    "import_real_pvp_benchmarks", "load_dataset", "load_defenders_index", "normalize_record",
    "partitions_of", "read_schema_version", "record_key", "register_defender",
    "save_defenders_index", "schema_document", "split_by_defender_group", "split_by_time",
    "week_tag_of",
]
