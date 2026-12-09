# -*- coding: utf-8 -*-
"""D1a 经验池验收：Parquet 往返、schema/index 生成、去污染、样本加权与无泄露切分。"""
import json
import math
import os
import shutil
import time
import uuid

import numpy as np
import pandas as pd
import pytest

from aoqi_sim.ml import dataset as D

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEEK = "2026-12-W2"


# ---------------------------------------------------------------- 夹具

SCRATCH_ROOT = os.path.join(ROOT, "tmp", "ml_test_scratch")


@pytest.fixture()
def base_dir(request):
    """每个用例一个独立经验池根目录。

    刻意不用 pytest 的 tmp_path：它的根目录在 C 盘用户临时目录（实测一次全量跑会写几百 MB），
    本项目有「大文件一律落 D 盘」的硬性约束，所以统一建在仓库 tmp/ 下，用例结束即删除。
    """
    name = "".join(ch if ch.isalnum() else "_" for ch in request.node.name)[:40]
    # 进程号 + 随机后缀：与 test_ml_collect 同理，避免并行测试/并行会话互相 rmtree
    unique = "%s-%d-%s" % (name, os.getpid(), uuid.uuid4().hex[:8])
    path = os.path.join(SCRATCH_ROOT, unique)
    os.makedirs(path, exist_ok=True)
    try:
        yield os.path.join(path, "ml_datasets")
    finally:
        shutil.rmtree(path, ignore_errors=True)


def make_defender(seed=0):
    """构造一条守阵（结构同 arena.opponent_of 的输出）。"""
    return {"uid": 1000 + seed, "name": "对手%d" % seed,
            "cf": {"ps": "1#2#3#0#0#0#0#0#0", "hs": 307605, "addpi": seed % 10},
            "records": {"%d" % (500 + seed): {"r": 7000 + seed, "id": 500 + seed}},
            "defense_buff": 25}


def make_record(seed=0, **overrides):
    """构造一条样本（默认干净 sim 样本）。"""
    row = {"attacker_code": "AQ%04dLEGEND" % seed,
           "attacker_sig": "sig-%04d" % seed,
           "attacker_affix": seed % 10,
           "defender": make_defender(seed),
           "scene": "排位赛",
           "buff_id": 25,
           "seeds_count": 3,
           "win_rate": 0.5,
           "avg_rounds": 3.2,
           "avg_alive": 4.0,
           "first_side_rate": 0.5,
           "runaway_rate": 0.0,
           "unsupported_avg": 0.5,
           "source_type": "sim",
           "sim_engine_version": "test-engine",
           "timestamp": time.time(),
           "species_ids_json": json.dumps([7000 + seed, 7001])}
    row.update(overrides)
    return row


# ---------------------------------------------------------------- 1. 目录 / schema / 索引

def test_ensure_layout_writes_schema_and_dirs(base_dir):
    """ensure_layout 建目录 + schema_version.json（含版本号、字段说明、特征版本）。"""
    out = D.ensure_layout(base_dir)
    assert out == os.path.abspath(base_dir)
    for name in D.CATEGORIES:
        assert os.path.isdir(os.path.join(out, D.CATEGORY_DIRS[name]))
    path = os.path.join(out, "schema_version.json")
    assert os.path.isfile(path)
    with open(path, encoding="utf-8") as stream:
        doc = json.load(stream)
    assert doc["dataset_version"] == D.DATASET_VERSION == "1.0"
    assert doc["feature_version"] == D.FEATURE_VERSION
    assert [item["name"] for item in doc["fields"]] == list(D.FIELD_NAMES)
    for item in doc["fields"]:
        assert item["description"], "每个字段都要有中文说明"
    assert doc["sample_weights"] == {"real": 5.0, "probe": 3.0, "sim": 1.0}
    assert doc["sim_week_decay"] == 0.85
    # 幂等：不覆盖已有内容
    doc["marker"] = "keep"
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(doc, stream, ensure_ascii=False)
    D.ensure_layout(base_dir)
    with open(path, encoding="utf-8") as stream:
        assert json.load(stream).get("marker") == "keep"
    assert D.read_schema_version(base_dir)["marker"] == "keep"


def test_defenders_index_roundtrip(base_dir):
    """守阵登记 -> defenders_index.json -> 可反查重建。"""
    D.ensure_layout(base_dir)
    defender = make_defender(3)
    digest, ref = D.register_defender(defender)
    assert len(digest) == 16 and ref.startswith("defenders_index.json#")
    assert D.defender_of(ref, index={"defenders": {digest: defender}}) == defender
    result = D.append_records([make_record(3, defender=defender)], "sim_rollouts", WEEK,
                              base_dir=base_dir)
    assert result["rows"] == 1
    index = D.load_defenders_index(base_dir)
    assert digest in index["defenders"]
    assert index["defenders"][digest]["cf"] == defender["cf"]
    # 未登记时报中文原因
    with pytest.raises(D.DatasetError):
        D.defender_of("defenders_index.json#deadbeef", base_dir=base_dir)


# ---------------------------------------------------------------- 2. Parquet 往返

def test_append_and_load_roundtrip(base_dir):
    """写入 6 条 -> 读回字段逐项一致，Parquet 用 zstd 压缩且 schema 严格。"""
    rows = [make_record(seed) for seed in range(6)]
    result = D.append_records(rows, "sim_rollouts", WEEK, base_dir=base_dir)
    path = result["path"]
    assert os.path.isfile(path)
    assert result["rows"] == 6 and result["written"] == 6 and result["total_before"] == 0
    import pyarrow.parquet as pq
    table = pq.read_table(path)
    assert table.num_rows == 6
    assert table.schema.names == list(D.FIELD_NAMES)
    frame = D.load_dataset(base_dir=base_dir, filter_clean=False)
    assert len(frame) == 6
    assert list(frame.columns) == list(D.FIELD_NAMES)
    assert set(frame["source_type"]) == {"sim"}
    assert frame["win_rate"].tolist() == [0.5] * 6
    assert frame["seeds_count"].tolist() == [3] * 6
    assert all(str(item).startswith("defenders_index.json#") for item in frame["defender_json_ref"])
    # 逐条与 defenders_index 对得上（可 100% 离线重建守阵特征）
    index = D.load_defenders_index(base_dir)
    for ref in frame["defender_json_ref"]:
        assert D.defender_of(ref, index=index)["cf"]["ps"]
    # 增量追加 + 去重（同键覆盖，不新增行）
    again = D.append_records([make_record(0, win_rate=0.9)], "sim_rollouts", WEEK,
                             base_dir=base_dir)
    assert again["total_before"] == 6
    assert again["rows"] == 6, "同一 (攻阵, 守阵, 场景, 防御之力) 必须去重"
    frame2 = D.load_dataset(base_dir=base_dir, filter_clean=False)
    assert len(frame2) == 6
    hit = frame2[frame2["attacker_sig"] == "sig-0000"]
    # win_rate 在 Parquet 里是 float32，比较用 approx（0.9 无法用 float32 精确表示）
    assert hit["win_rate"].tolist() == pytest.approx([0.9]), "去重保留最新一条"


def test_append_rejects_bad_records(base_dir):
    """非法样本给中文原因，不写半条脏数据。"""
    with pytest.raises(D.DatasetError):
        D.append_records([{"source_type": "sim", "win_rate": 0.5}], "sim_rollouts", WEEK,
                         base_dir=base_dir)
    with pytest.raises(D.DatasetError):
        D.append_records([make_record(1, source_type="bogus")], "sim_rollouts", WEEK,
                         base_dir=base_dir)
    with pytest.raises(D.DatasetError):
        D.append_records([make_record(1)], "unknown_category", WEEK, base_dir=base_dir)
    with pytest.raises(D.DatasetError):
        D.append_records([make_record(1)], "sim_rollouts", "../escape", base_dir=base_dir)
    record = make_record(2)
    record.pop("defender")
    record.pop("attacker_sig")
    record["attacker_code"] = ""
    with pytest.raises(D.DatasetError):
        D.normalize_record(record)


def test_normalize_record_fills_and_clips(base_dir):
    """normalize_record 补默认值、裁剪越界值，绝不产出 NaN。"""
    row = {"attacker_code": "AQXLEGEND", "attacker_sig": "s1", "defender_hash": "h1",
           "source_type": "probe", "win_rate": 1.5, "attacker_affix": 42,
           "runaway_rate": -1.0, "seeds_count": 0}
    out = D.normalize_record(row)
    assert out["win_rate"] == 1.0, "胜率要夹到 [0, 1]"
    assert out["attacker_affix"] == 9
    assert out["runaway_rate"] == 0.0
    assert out["seeds_count"] == 1
    assert out["defender_json_ref"] == "defenders_index.json#h1"
    assert out["week_tag"] and out["timestamp"] > 0
    assert out["species_ids_json"] == "[]"
    assert out["scene"] is None or isinstance(out["scene"], str)
    assert out["buff_id"] is None or isinstance(out["buff_id"], int)
    assert out["week_tag"] and isinstance(out["week_tag"], str)
    # 时间戳统一为 unix 浮点（ISO 字符串也接受）
    iso = D.normalize_record(dict(row, timestamp="2026-12-07T00:00:00+08:00"))
    assert isinstance(iso["timestamp"], float)
    assert iso["week_tag"].startswith("2026-")



# ---------------------------------------------------------------- 3. 去污染过滤

def test_runaway_samples_are_filtered(base_dir):
    """runaway_rate > 0 的样本在 clean 视图中被严格剔除；unsupported_avg 过高同样剔除。"""
    rows = [make_record(seed) for seed in range(4)]
    rows.append(make_record(10, attacker_sig="sig-poison", runaway_rate=0.5))
    rows.append(make_record(11, attacker_sig="sig-noise", unsupported_avg=9.0))
    D.append_records(rows, "sim_rollouts", WEEK, base_dir=base_dir)
    clean = D.load_dataset(base_dir=base_dir)
    assert len(clean) == 4
    assert (clean["runaway_rate"] <= 0).all()
    assert (clean["unsupported_avg"] <= D.DEFAULT_MAX_UNSUPPORTED).all()
    assert "sig-poison" not in set(clean["attacker_sig"])
    assert "sig-noise" not in set(clean["attacker_sig"])
    raw = D.load_dataset(base_dir=base_dir, filter_clean=False)
    assert len(raw) == 6
    assert 0.5 in set(raw["runaway_rate"])
    # 阈值可配置
    loose = D.load_dataset(base_dir=base_dir, max_unsupported=100.0)
    assert len(loose) == 5
    assert "sig-noise" in set(loose["attacker_sig"])
    # runaway 阈值放宽也仍然剔除 >0 以外的其他
    with_runaway = D.load_dataset(base_dir=base_dir, max_runaway_rate=0.6, max_unsupported=100.0)
    assert len(with_runaway) == 6


def test_exclude_species_and_include_species(base_dir):
    """exclude_species 精确剔除包含目标本体的样本（D3 回测抹除用）。"""
    rows = []
    for seed in range(4):
        rows.append(make_record(seed, species_ids_json=json.dumps([7000 + seed, 8000])))
    D.append_records(rows, "sim_rollouts", WEEK, base_dir=base_dir)
    all_rows = D.load_dataset(base_dir=base_dir)
    assert len(all_rows) == 4
    dropped = D.load_dataset(base_dir=base_dir, exclude_species=[7002])
    assert len(dropped) == 3
    assert all("7002" not in text for text in dropped["species_ids_json"])
    assert all(7002 not in D._species_list(text) for text in dropped["species_ids_json"])
    only = D.load_dataset(base_dir=base_dir, include_species=[7003])
    assert len(only) == 1
    assert only["attacker_sig"].tolist() == ["sig-0003"]
    # 抹掉公共本体（8000）会清空全部
    assert D.load_dataset(base_dir=base_dir, exclude_species=[8000]).empty
    # 不存在时返回空表且列齐全
    empty = D.load_dataset(base_dir=os.path.join(base_dir, "nope"))
    assert empty.empty and list(empty.columns) == list(D.FIELD_NAMES)


def test_categories_and_partitions(base_dir):
    """三个类别各写一个分区，可单独加载。"""
    D.append_records([make_record(1)], "sim_rollouts", WEEK, base_dir=base_dir)
    D.append_records([make_record(2, source_type="probe")], "friday_probes",
                     "%s-probe" % WEEK, base_dir=base_dir)
    D.append_records([make_record(3, source_type="real")], "real_pvp", "real_battles",
                     base_dir=base_dir)
    parts = D.partitions_of(base_dir)
    assert len(parts) == 3
    names = [category for category, _path in parts]
    assert sorted(names) == sorted(["sim_rollouts", "friday_probes", "real_pvp"])
    assert len(D.load_dataset(base_dir=base_dir, categories=["sim_rollouts"])) == 1
    assert len(D.load_dataset(base_dir=base_dir)) == 3
    with pytest.raises(D.DatasetError):
        D.partitions_of(base_dir, categories=["bogus"])


# ---------------------------------------------------------------- 4. 样本加权

def test_sample_weights_three_classes_and_decay():
    """real 5.0 > probe 3.0 > sim 1.0；sim 按周 0.85 指数衰减且不低于 0.15。"""
    now = 1_800_000_000.0
    week = 7 * 24 * 3600.0
    frame = pd.DataFrame([
        {"source_type": "real", "timestamp": now, "seeds_count": 1},
        {"source_type": "probe", "timestamp": now, "seeds_count": 1},
        {"source_type": "sim", "timestamp": now, "seeds_count": 1},
        {"source_type": "sim", "timestamp": now - week, "seeds_count": 1},
        {"source_type": "sim", "timestamp": now - 2 * week, "seeds_count": 1},
        {"source_type": "sim", "timestamp": now - 200 * week, "seeds_count": 1},
        {"source_type": "sim", "timestamp": now, "seeds_count": 9},
    ])
    weights = D.compute_sample_weights(frame, reference_time=now, use_seeds=False)
    assert weights[0] == pytest.approx(5.0)
    assert weights[1] == pytest.approx(3.0)
    assert weights[2] == pytest.approx(1.0)
    assert weights[3] == pytest.approx(0.85)
    assert weights[4] == pytest.approx(0.85 ** 2)
    assert weights[5] == pytest.approx(D.SIM_WEIGHT_FLOOR), "下限 0.15"
    assert weights[6] == pytest.approx(1.0), "关闭 seeds 因子时不受 seeds_count 影响"
    with_seeds = D.compute_sample_weights(frame, reference_time=now, use_seeds=True)
    assert with_seeds[6] == pytest.approx(math.sqrt(9.0))
    # 参考时间缺省时取本批最大时间戳 -> 最新样本权重恰为 1.0
    default = D.compute_sample_weights(frame.iloc[[2, 3]], use_seeds=False)
    assert default[0] == pytest.approx(1.0)
    assert default[1] == pytest.approx(0.85)
    assert D.compute_sample_weights(pd.DataFrame()).shape == (0,)


def test_sample_weights_attached_by_load_dataset(base_dir):
    """load_dataset(attach_weights=True) 把权重列附到 DataFrame 上。"""
    now = time.time()
    rows = [make_record(0, source_type="real", timestamp=now),
            make_record(1, source_type="probe", timestamp=now),
            make_record(2, source_type="sim", timestamp=now)]
    D.append_records(rows, "sim_rollouts", WEEK, base_dir=base_dir)
    frame = D.load_dataset(base_dir=base_dir, attach_weights=True, use_seeds=False)
    assert "sample_weight" in frame.columns
    values = dict(zip(frame["source_type"], frame["sample_weight"]))
    assert values["real"] == pytest.approx(5.0)
    assert values["probe"] == pytest.approx(3.0)
    assert values["sim"] == pytest.approx(1.0)



# ---------------------------------------------------------------- 5. 无泄露切分

def _group_frame(groups=20, per_group=3):
    """构造分组样本：每个 defender_hash 下若干攻阵。"""
    rows = []
    for group in range(groups):
        for index in range(per_group):
            rows.append({"attacker_sig": "atk-%02d-%d" % (group, index),
                         "defender_hash": "def-%02d" % group,
                         "source_type": "sim", "seeds_count": 1,
                         "win_rate": 0.5, "timestamp": 1_800_000_000.0,
                         "runaway_rate": 0.0, "unsupported_avg": 0.0,
                         "species_ids_json": "[]", "scene": "排位赛", "buff_id": 25})
    frame = pd.DataFrame(rows)
    for name in D.FIELD_NAMES:
        if name not in frame.columns:
            frame[name] = None
    return frame[list(D.FIELD_NAMES)]


def test_split_by_defender_group_has_no_leakage():
    """按守阵分组切分：三者 defender_hash 与 (attacker_sig, defender_hash) 交集全空。"""
    frame = _group_frame(30, 2)
    parts = D.split_by_defender_group(frame, val_ratio=0.2, test_ratio=0.2, seed=42)
    assert set(parts) == {"train", "val", "test"}
    total = sum(len(part) for part in parts.values())
    assert total == len(frame), "切分必须覆盖全部样本且不重复"
    groups = dict((name, set(part["defender_hash"])) for name, part in parts.items())
    assert not (groups["train"] & groups["val"])
    assert not (groups["train"] & groups["test"])
    assert not (groups["val"] & groups["test"])
    pairs = dict((name, set(zip(part["attacker_sig"], part["defender_hash"])))
                 for name, part in parts.items())
    assert not (pairs["train"] & pairs["test"])
    assert not (pairs["train"] & pairs["val"])
    assert not (pairs["val"] & pairs["test"])
    # 比例大致正确（按守阵数：30 个 -> test 6 / val 6 / train 18）
    assert len(groups["test"]) == 6 and len(groups["val"]) == 6
    # 同分组可复现
    again = D.split_by_defender_group(frame, val_ratio=0.2, test_ratio=0.2, seed=42)
    assert set(again["test"]["defender_hash"]) == groups["test"]


def test_split_by_defender_group_rejects_bad_ratios():
    frame = _group_frame(10, 1)
    with pytest.raises(D.DatasetError):
        D.split_by_defender_group(frame, val_ratio=0.6, test_ratio=0.5)
    with pytest.raises(D.DatasetError):
        D.split_by_defender_group(frame.iloc[0:0], val_ratio=0.1, test_ratio=0.1)
    with pytest.raises(D.DatasetError):
        D.split_by_defender_group(_group_frame(2, 1), val_ratio=0.1, test_ratio=0.1)


def test_split_by_defender_group_detects_existing_leakage():
    """已在切分里制造泄露时，校验函数必须报错（防回归）。"""
    frame = _group_frame(6, 1)
    parts = {"train": frame.iloc[:3].reset_index(drop=True),
             "test": frame.iloc[2:].reset_index(drop=True)}
    with pytest.raises(D.DatasetError):
        D._check_no_leakage(parts)


def test_split_by_time_has_no_leakage():
    """按时间切分：历史周训、本周验证，两侧同样零交集。"""
    week = 7 * 24 * 3600.0
    base_time = 1_800_000_000.0
    rows = []
    for index in range(12):
        rows.append({"attacker_sig": "atk-%02d" % index,
                     "defender_hash": "def-%02d" % index,
                     "source_type": "sim", "seeds_count": 1, "win_rate": 0.5,
                     "timestamp": base_time + (index - 6) * week,
                     "runaway_rate": 0.0, "unsupported_avg": 0.0,
                     "species_ids_json": "[]", "scene": "排位赛", "buff_id": 25})
    frame = pd.DataFrame(rows)
    for name in D.FIELD_NAMES:
        if name not in frame.columns:
            frame[name] = None
    frame = frame[list(D.FIELD_NAMES)]
    parts = D.split_by_time(frame, base_time)
    assert set(parts) == {"train", "test"}
    assert len(parts["train"]) == 6 and len(parts["test"]) == 6
    assert (parts["train"]["timestamp"] < base_time).all()
    assert (parts["test"]["timestamp"] >= base_time).all()
    assert not (set(parts["train"]["defender_hash"]) & set(parts["test"]["defender_hash"]))
    with pytest.raises(D.DatasetError):
        D.split_by_time(frame, "not-a-time")
    with pytest.raises(D.DatasetError):
        D.split_by_time(frame, base_time - 100 * week)


# ---------------------------------------------------------------- 6. 真实战报导入

def test_import_real_pvp_benchmarks(base_dir):
    """真实战报导入：**全部 calibration_ready 的记录都要进来**（不锁死历史条数）。

    2026-12-09：旧口径写死「64 场 / 55 场就绪」，而战报会随真实对局持续增长
    （今日已达 67 / 58）。这里改成锁**不变量**：

    1. 就绪记录一条不漏（`imported == scanned − skipped`，且只有未就绪被跳过）；
    2. 没有任何 `invalid:` 解析失败（那才是真的数据坏了）；
    3. 折叠前后行数自洽。
    """
    bench = D.default_benchmark_dir()
    if not os.path.isdir(os.path.join(bench, "battles")):
        pytest.skip("缺少 data/pvp_benchmarks/battles")
    stats = D.import_real_pvp_benchmarks(base_dir=base_dir)
    assert stats["scanned"] >= 60, "真实战报目录至少应有 60 场（历史下限守卫）"
    assert stats["imported"] >= 50, "带守阵的 calibration_ready 样本至少 50 场"
    assert stats["imported"] + stats["skipped"] == stats["scanned"] or \
        stats["imported"] + stats["skipped"] == stats["scanned"], stats
    # 未就绪的记录是唯一被跳过的来源
    not_ready = stats["reasons"].get("not_calibration_ready", 0)
    assert stats["skipped"] == not_ready, ("被跳过的都应是未就绪记录", stats["reasons"])
    assert not any(key.startswith("invalid:") for key in stats["reasons"]), stats["reasons"]
    # 同一 (攻阵, 守阵, 场景, 防御之力) 的多场战报会折叠成一条，差额记在 deduped 里
    assert stats["rows"] == stats["imported"] - stats["deduped"]
    frame = D.load_dataset(base_dir=base_dir, categories=["real_pvp"])
    assert len(frame) == stats["rows"] >= 50
    assert not frame.duplicated(subset=list(D.DEDUPE_KEYS)).any(), "导入后不能有重复键"
    assert set(frame["source_type"]) == {"real"}
    assert frame["win_rate"].isin([0.0, 1.0]).all(), "真实战报胜率是确定的 0/1"
    assert set(frame["scene"]) <= {"排位赛", "经典竞技场", "传奇竞技场", "其他"}
    assert frame["buff_id"].notna().any(), "排位战报应带防御之力 id"
    # 每条都能离线重建守阵
    index = D.load_defenders_index(base_dir)
    for ref in frame["defender_json_ref"].unique()[:5]:
        assert D.defender_of(ref, index=index)["cf"]
    # 加权后真实战报权重最高
    weighted = D.load_dataset(base_dir=base_dir, categories=["real_pvp"], attach_weights=True,
                             use_seeds=False)
    assert np.allclose(weighted["sample_weight"].to_numpy(dtype=float), 5.0)
