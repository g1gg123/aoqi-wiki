# -*- coding: utf-8 -*-
"""第五点验收 V24（P04/P11）：职业表与携带表从离线缓存解析，配置来源清单记录两张表的提取状态。

只读离线缓存（本工作树 `tmp/recon-cache/play/`，或主仓库只读 `cache/play/`），不联网、不刷新资源。
缓存不可用时用 `pytest.mark.skipif` 明确跳过并写出原因，**不伪造通过**。
"""
import glob
import os

import pytest

from aoqi_client.extract import (CARRY_XML, JOB_TYPE_XML, ExtractError, extract_carry_rows,
                                 extract_job_types)
from aoqi_client.resources import NEEDED
from aoqi_sim.sources import load_sources
from tests.client.build import make_swf, symbol_class

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))))                  # 主仓库根目录（只读）
CACHE_ROOTS = [os.path.join(ROOT, ".worktree", "product-improvements", "tmp", "recon-cache"),
               os.path.join(ROOT, "cache")]                        # 本工作树缓存 → 主仓库只读缓存


def _cache_play_dir():
    """能在离线缓存里凑齐全部资源时返回该缓存根目录，否则 None（不猜、不下载）。"""
    for cache in CACHE_ROOTS:
        play = os.path.join(cache, "play")
        missing = []
        for path in NEEDED.values():
            if not glob.glob(os.path.join(play, *path.split("/")) + "~*.swf"):
                missing.append(path)
        if not missing:
            return cache
    return None


CACHE = _cache_play_dir()
PLAY = os.path.join(CACHE, "play") if CACHE else None
CACHE_REASON = "离线缓存不可用（先看 %s）" % "、".join(CACHE_ROOTS)
NO_BATTLE_CONFIG = pytest.mark.skipif(CACHE is None, reason=CACHE_REASON)


def _newest(paths):
    """测试只读缓存里的多个版本：取修改时间最新的那份（这里不做生产版本决策）。"""
    return max(paths, key=lambda path: (os.path.getmtime(path), os.path.basename(path)))


def _battleconfig():
    found = glob.glob(os.path.join(PLAY, "battleconfig", "battleconfig~*.swf"))
    assert found, PLAY
    with open(_newest(found), "rb") as stream:
        return stream.read()


@pytest.fixture(scope="module")
def offline_src():
    """用离线缓存里的全部资源装配一份真实 src（含 provenance）；只读、不联网。"""
    if CACHE is None:
        pytest.skip(CACHE_REASON)
    files = {}
    for key, path in NEEDED.items():
        found = glob.glob(os.path.join(PLAY, *path.split("/")) + "~*.swf")
        with open(_newest(found), "rb") as stream:
            files[key] = stream.read()
    from aoqi_client import provenance

    snapshot = provenance.snapshot(note="显式离线缓存（第五点 V24 验收，只读）")
    return load_sources(files, provenance=snapshot)


# ------------------------------------------------------------------ 官方职业表

@NO_BATTLE_CONFIG
def test_官方职业表能解析出43行():
    rows = extract_job_types(_battleconfig())
    assert len(rows) == 43
    assert rows["21"]["nm"] == "物理神速" and rows["31"]["nm"] == "魔法神速"
    assert rows["21"]["type"] == "3" and rows["31"]["type"] == "4"
    assert rows["16"]["nm"] == "神职BOSS"
    assert rows["30"]["nm"] == "备用7"


@NO_BATTLE_CONFIG
@pytest.mark.parametrize("code, name", [
    ("21", "物理神速"), ("31", "魔法神速"), ("22", "物理神攻"), ("32", "魔法神攻"),
    ("23", "物理神平衡"), ("33", "魔法神平衡"), ("24", "物理神盾"), ("34", "魔法神盾"),
    ("26", "物理神召唤师"), ("36", "魔法神召唤师"), ("28", "物理神通灵师"), ("38", "魔法神通灵师"),
    ("29", "物理超级英雄"), ("39", "魔法超级英雄"), ("40", "物理天觉者"),
    ("17", "物理赋能师"), ("18", "魔法赋能师"), ("19", "物理五行师"), ("20", "魔法五行师"),
])
def test_官方职业表的编号名称(code, name):
    assert extract_job_types(_battleconfig())[code]["nm"] == name


@NO_BATTLE_CONFIG
def test_官方职业表缺表时报错而不是伪造():
    empty = make_swf([symbol_class([])])
    with pytest.raises(ExtractError):
        extract_job_types(empty)
    with pytest.raises(ExtractError):
        extract_carry_rows(empty)


# ------------------------------------------------------------------ 官方携带关系表

@NO_BATTLE_CONFIG
def test_携带表83行且类型只含携同唤梦之湮不朽书灵():
    from collections import Counter

    rows = extract_carry_rows(_battleconfig())
    assert len(rows) == 83
    kinds = Counter(row["type"] for row in rows)
    assert set(kinds) == {"4", "8", "16"}                 # 4 携同、8 唤梦之湮、16 不朽书灵
    assert sum(kinds.values()) == 83 and all(v > 0 for v in kinds.values())
    assert all(row["c"] and row["ced"] for row in rows)


@NO_BATTLE_CONFIG
def test_终湮神到终湮灵的真实携带行():
    rows = extract_carry_rows(_battleconfig())
    hits = [row for row in rows if "7580" in row["c"].split("#") and "7573" in row["ced"].split("#")]
    assert len(hits) == 1, hits
    row = hits[0]
    assert row["type"] == "8" and "唤梦之湮" in row["sdes"]
    assert "7582" in row["c"].split("#") and "7574" in row["ced"].split("#")   # 本体与皮肤都在表里
    assert "100%全属性" in row["sdes"]


@NO_BATTLE_CONFIG
def test_携带表缺表时报错而不是伪造():
    with pytest.raises(ExtractError):
        extract_carry_rows(make_swf([symbol_class([])]))


# ------------------------------------------------------------------ 装配与来源清单

@NO_BATTLE_CONFIG
def test_真实来源装配职业与携带并记录两张表状态(offline_src):
    from collections import Counter

    src = offline_src
    assert len(src["job_types"]) == 43
    # src["carry"] 是配置行列表（不是按主人索引的字典）
    rows = [row for row in src["carry"] if 7580 in row["carriers"]]
    assert rows, "配置里应有终湮神 7580 的携带行"
    assert any(7573 in row["carried"] for row in rows)
    assert {row["type"] for row in rows if 7573 in row["carried"]} == {"天觉召唤"}
    assert Counter(row["type_id"] for row in src["carry"]) == {"4": 49, "8": 20, "16": 14}

    tables = {item["table"]: item for item in src["provenance"]["tables"]}
    for name, rows_count in (("JobTypeConfigXML", 43), ("CarryConfigXML", 83)):
        assert tables[name]["status"] == "已提取", tables[name]
        assert tables[name]["rows"] == rows_count
        assert tables[name]["resource_key"] == "battleconfig"
        assert tables[name]["symbol"] in (JOB_TYPE_XML, CARRY_XML)
    # 第四点的技能分类与执行码表继续可用（V24：已有能力不能回退）
    assert src["skill_class"] and src["skill_execute"]
    assert tables["SkillDescConfigXML"]["status"] == "已提取"
    assert tables["SkillExecuteXML"]["status"] == "已提取"


@NO_BATTLE_CONFIG
def test_来源清单写进快照后可序列化(offline_src):
    import json

    from aoqi_client.provenance import summarize

    text = summarize(offline_src["provenance"])
    assert "JobTypeConfigXML" in text and "CarryConfigXML" in text and "| 43 |" in text
    assert json.loads(json.dumps(offline_src["provenance"], ensure_ascii=False))
