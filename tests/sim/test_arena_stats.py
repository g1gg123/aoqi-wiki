# -*- coding: utf-8 -*-
"""守阵精灵出场统计（`aoqi_sim.arena.appearance_stats` 与 `/api/arena/stats`）。

全部用合成数据：不读 `capture/`、`output/`、`cache/`；官方资源用假 loader（只给带 `groupRaceId` 的图鉴）。
"""
import json
import os
import threading
import urllib.parse

import pytest

from aoqi_sim import arena
from aoqi_sim.webserver import SimContext, make_server
from tests.sim.test_arena_data import arena_rank_data, cf, defend, qc_rank_data, record, write_json
from tests.sim.test_webserver import WEB_DIR, get

TASK = "classic-zone1"

# 皮肤 7433 → 本体 6984（两级链之外的单级链，和真实图鉴同形）
SKIN = 7433
BASE = 6984
SECOND = 7577
THIRD = 9002
FOURTH = 7600

DICTIONARY = {
    "7433": {"raceId": SKIN, "groupRaceId": BASE, "orgName": "[炫彩]皮肤名"},
    "6984": {"raceId": BASE, "groupRaceId": 0, "orgName": "雷"},
    "7577": {"raceId": SECOND, "groupRaceId": 0, "orgName": "[图鉴]乙"},
    "9002": {"raceId": THIRD, "groupRaceId": 0, "orgName": "[图鉴]丙"},
}


# ---------------------------------------------------------------- 合成数据

def defend_a():
    """甲：皮肤 7433（带同格附属 7577）+ 9002 同时作主精灵与契约精灵。"""
    pets = [record(1504, race=SKIN, name="皮肤名", cepi=1505),
            record(1505, race=SECOND, name="[灵初]乙"),
            record(1801, race=THIRD, name="[灵初]丙", sepi=1813),
            record(1813, race=THIRD, name="[灵初]丙")]
    return defend(name="甲", uid=101, rank=1, rank_source="rank_list", pets=pets,
                  formation=cf("1504#1801#1813#0#0#0#0#0#0"))


def defend_b():
    """乙：皮肤 7433 + 本体 6984 各一只（同一守阵只算 1 次）+ 契约 7600（记录里没有名字）。"""
    pets = [record(2001, race=SKIN, name="皮肤名"),
            record(2003, race=BASE, name="雷", sepi=2004),
            record(2004, race=FOURTH)]
    return defend(name="乙", uid=102, rank=2, pets=pets, formation=cf("2001#2003#2004#0#0#0#0#0#0"))


def defend_c():
    """丙（排位赛）：7577 当主精灵、7433 当主精灵且带同格附属 7433。"""
    pets = [record(3001, race=SECOND, name="[灵初]乙"),
            record(3002, race=SKIN, name="皮肤名", cepi=3003),
            record(3003, race=SKIN, name="皮肤名")]
    return defend(name="丙", uid=201, rank=1, pets=pets, formation=cf("3001#3002#0#0#0#0#0#0#0"))


def stats_data(tmp_path):
    """三份合成守阵：经典战区 1 两条 + 排位赛一条。"""
    directory = os.path.join(str(tmp_path), "capture")
    write_json(os.path.join(directory, "roster-classic-zone1-rank-data.json"),
               arena_rank_data(job={"name": "竞技场-经典-战区1", "mode": "arena", "field": "classic",
                                    "zone": 1, "top": 50},
                               ranks=[], defends=[defend_a(), defend_b()]))
    write_json(os.path.join(directory, "roster-paiwei-rank-data.json"),
               qc_rank_data(job={"name": "排位赛-传说榜", "mode": "paiwei", "top": 100},
                            ranks=[], defends=[defend_c()]))
    return arena.load(directory)


def base_of(race):
    """假的本体映射：只有皮肤 7433 归到 6984。"""
    return BASE if race == SKIN else race


NAMES = {str(BASE): "雷", str(SECOND): "[图鉴]乙", str(SKIN): "[图鉴]皮肤名"}


def names_of(race):
    return NAMES.get(str(race))


def rows_of(data, task_key=None, base=None, names=None):
    stats = arena.appearance_stats(data, task_key, base_of=base, names=names)
    return stats, dict((row["key"], row) for row in stats["rows"])


# ---------------------------------------------------------------- 纯函数

def test_appearance_stats_single_task(tmp_path):
    data = stats_data(tmp_path)
    stats, rows = rows_of(data, TASK, base=base_of, names=names_of)
    assert stats["total_defends"] == 2 and stats["total_pets"] == 7 and stats["distinct"] == 4
    assert [row["key"] for row in stats["rows"]] == [BASE, SECOND, FOURTH, THIRD]   # 次数降序，同数按 key 升序

    base = rows[BASE]
    # 甲里 7433（皮肤）与 1801 都算本体 6984：同一条守阵只记 1 次，所以是 2 而不是 3
    assert base["count"] == 2 and base["rate"] == 1.0
    assert base["name"] == "雷"                                       # names 优先（图鉴 orgName）
    assert base["roles"] == {"主精灵": 2, "契约精灵": 0, "同格附属": 0}
    assert base["skins"] == [{"race_id": SKIN, "name": "皮肤名", "count": 2},
                             {"race_id": BASE, "name": "雷", "count": 1}]
    assert base["tasks"] == {}                                        # 单个任务不给 tasks

    second = rows[SECOND]
    assert second["count"] == 1 and second["rate"] == 0.5
    assert second["name"] == "[图鉴]乙" and second["roles"] == {"主精灵": 0, "契约精灵": 0, "同格附属": 1}

    # 9002 在甲里既是主精灵（1801）又是契约精灵（1813）：count 只加 1，两个身份各记 1
    third = rows[THIRD]
    assert third["count"] == 1 and third["roles"] == {"主精灵": 1, "契约精灵": 1, "同格附属": 0}

    # 记录里没有名字、图鉴也查不到 → 用 raceId，不伪造
    assert rows[FOURTH]["name"] == "7600" and rows[FOURTH]["roles"]["契约精灵"] == 1


def test_appearance_stats_all_tasks(tmp_path):
    data = stats_data(tmp_path)
    stats, rows = rows_of(data, None, base=base_of, names=names_of)
    assert stats["total_defends"] == 3 and stats["total_pets"] == 10 and stats["distinct"] == 4
    assert [row["key"] for row in stats["rows"]] == [BASE, SECOND, FOURTH, THIRD]
    assert rows[BASE]["count"] == 3 and rows[BASE]["rate"] == 1.0
    # 同一玩家出现在两个任务里算两份；tasks 只列出现过的任务
    assert rows[BASE]["tasks"] == {TASK: 2, "paiwei": 1}
    assert rows[BASE]["roles"] == {"主精灵": 3, "契约精灵": 0, "同格附属": 1}
    assert rows[SECOND]["tasks"] == {TASK: 1, "paiwei": 1}
    assert rows[SECOND]["roles"] == {"主精灵": 1, "契约精灵": 0, "同格附属": 1}
    assert rows[THIRD]["tasks"] == {TASK: 1}


def test_appearance_stats_by_race_without_base_mapping(tmp_path):
    data = stats_data(tmp_path)
    stats, rows = rows_of(data, None)
    assert stats["total_defends"] == 3
    assert [row["key"] for row in stats["rows"]] == [SKIN, SECOND, BASE, FOURTH, THIRD]
    assert rows[SKIN]["count"] == 3 and rows[SKIN]["rate"] == 1.0
    assert rows[SKIN]["name"] == "皮肤名"                             # 没有 names 时用记录里的 n
    assert rows[SKIN]["roles"] == {"主精灵": 3, "契约精灵": 0, "同格附属": 1}
    assert rows[SKIN]["skins"] == []                                  # 按 raceId 统计不给外观归并
    assert rows[BASE]["count"] == 1 and rows[BASE]["name"] == "雷"


def test_appearance_stats_skin_name_falls_back_to_dictionary():
    """记录里没有名字时，外观名退回图鉴 orgName（再没有才用 raceId）。"""
    item = defend(name="丁", uid=103, rank=1, pets=[record(4001, race=SKIN)],
                  formation=cf("4001#0#0#0#0#0#0#0#0"))
    data = {"tasks": [{"key": TASK, "defends": [item]}]}
    stats, rows = rows_of(data, TASK, base=base_of, names=names_of)
    assert stats["total_pets"] == 1
    assert rows[BASE]["name"] == "雷"
    assert rows[BASE]["skins"] == [{"race_id": SKIN, "name": "[图鉴]皮肤名", "count": 1}]


def test_appearance_stats_empty_and_unknown_task(tmp_path):
    data = stats_data(tmp_path)
    empty = arena.appearance_stats({"tasks": [{"key": TASK, "defends": []}]}, TASK)
    assert empty == {"total_defends": 0, "total_pets": 0, "distinct": 0, "rows": []}
    with pytest.raises(KeyError):
        arena.appearance_stats(data, "nope")


def test_appearance_stats_unknown_task_is_key_error(tmp_path):
    data = stats_data(tmp_path)
    for key in ("nope", "", "classic-zone9"):
        with pytest.raises(KeyError):
            arena.appearance_stats(data, key)


# ---------------------------------------------------------------- 接口

def stats_server(tmp_path, loader=None):
    root = os.path.join(str(tmp_path), "output")
    os.makedirs(root, exist_ok=True)
    ctx = SimContext(str(tmp_path), str(tmp_path / "cache"), 8001,
                     loader=loader or (lambda: ({"dictionary": DICTIONARY}, {})),
                     roster_dir=str(tmp_path), capture_dir=str(tmp_path))
    srv = make_server(root, 0, WEB_DIR, str(tmp_path), sim=ctx)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def test_arena_stats_endpoint_by_base(tmp_path):
    stats_data(tmp_path)
    srv, base = stats_server(tmp_path)
    try:
        status, ctype, body = get(base + "/api/arena/stats?task=%s" % TASK)
        data = json.loads(body)
        assert status == 200 and ctype.startswith("application/json")
        assert data["task"] == TASK and data["task_name"] == "经典·战区1（希望）"
        assert data["group"] == "base" and data["notes"] == []
        assert data["total_defends"] == 2 and data["total_pets"] == 7 and data["distinct"] == 4
        first = data["rows"][0]
        assert first["key"] == BASE and first["name"] == "雷" and first["rate"] == 1.0
        assert first["skins"][0] == {"race_id": SKIN, "name": "皮肤名", "count": 2}
        assert first["roles"] == {"主精灵": 2, "契约精灵": 0, "同格附属": 0}

        # 缺省 task = 全部任务
        status, _, body = get(base + "/api/arena/stats")
        data = json.loads(body)
        assert status == 200 and data["task"] == "all" and data["task_name"] == "全部任务"
        assert data["total_defends"] == 3
        assert data["rows"][0]["tasks"] == {TASK: 2, "paiwei": 1}

        # 按记录 raceId：不需要资源
        status, _, body = get(base + "/api/arena/stats?group=race")
        data = json.loads(body)
        assert status == 200 and data["group"] == "race" and data["rows"][0]["key"] == SKIN
        assert data["rows"][0]["name"] == "皮肤名" and data["rows"][0]["skins"] == []

        # 参数不合法
        assert get(base + "/api/arena/stats?group=xx")[0] == 400
        assert get(base + "/api/arena/stats?task=nope")[0] == 400
        assert get(base + "/api/arena/stats?task=%s&file=../x.json" % TASK)[0] == 400
    finally:
        srv.shutdown()
        srv.server_close()


def test_arena_stats_falls_back_to_race_when_resources_unavailable(tmp_path):
    stats_data(tmp_path)

    def broken():
        raise OSError("断网")

    srv, base = stats_server(tmp_path, loader=broken)
    try:
        status, _, body = get(base + "/api/arena/stats?task=%s" % TASK)
        data = json.loads(body)
        assert status == 200 and data["group"] == "race"
        assert data["notes"] and "官方资源不可用" in data["notes"][0]
        assert data["rows"][0]["key"] == SKIN                     # 退回按记录 raceId
    finally:
        srv.shutdown()
        srv.server_close()


def test_arena_stats_single_file_source(tmp_path):
    """数据源沿用 file 参数：只读指定文件时样本数只算那个文件。"""
    stats_data(tmp_path)
    srv, base = stats_server(tmp_path)
    try:
        status, _, body = get(base + "/api/arena/stats?task=all&file=" +
                              urllib.parse.quote("capture/roster-paiwei-rank-data.json"))
        data = json.loads(body)
        assert status == 200 and data["total_defends"] == 1
        assert [row["key"] for row in data["rows"]] == [BASE, SECOND]
        assert get(base + "/api/arena/stats?file=" +
                   urllib.parse.quote("capture/不存在.json"))[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()
