# -*- coding: utf-8 -*-
"""排行榜守阵数据模块（`aoqi_sim.arena`）：文件发现、两种格式归一、合并、覆盖、守阵→PVP 敌方。

全部用合成数据，不读官方资源、不碰窗口；真实采集样本的形态见
`tools/arena_rank/parse.py` 的 `extract_from_messages` 输出（`tests/test_arena_rank.py` 有确切结构）。
"""
import json
import os

import pytest

from aoqi_sim import arena


# ---------------------------------------------------------------- 合成数据

def record(iid, race=7397, name=None, level=120, power=31000, **extra):
    """一条守阵精灵记录（`cl[]` 的一项，字段与抓包同源）。"""
    rec = {"id": iid, "r": race, "lv": level, "zdl": power, "sepi": -1, "cepi": -1, "srpi": -1}
    if name is not None:
        rec["n"] = name
    rec.update(extra)
    return rec


def cf(ps, power=378431, speed=9344, hs=306362, pcs=806250,
       tsd="507396&1744:0$", addpi=6, **more):
    """守阵的 `cf`（阵型）字段。"""
    out = {"ps": ps, "pcs": pcs, "tsd": tsd, "id": 17, "lv": 10, "hs": hs,
           "hr": True, "addpi": addpi, "zdl": power}
    out.update(more)
    return out


def defend(name="u1", uid=101, rank=1, pets=None, formation=None, rank_source=None, **more):
    """一条守阵（rank-data 的 `arena.defends[]` 形态）。"""
    if pets is None:
        pets = [record(1744 + index, race=7397 + index, name="[灵初]精灵%d" % index)
                for index in range(5)]
    if formation is None:
        formation = cf("1744#1745#1746#1747#1748#0#0#0#0")
    item = {"order": 3, "cmd": "16_24_F", "path": [], "name": name, "uid": uid,
            "context": 0, "speed": 9344, "power": 378431, "formation": formation,
            "pets": pets, "raw": {}}
    if rank is not None:
        item["rank"] = rank
    if rank_source is not None:
        item["rank_source"] = rank_source
    item.update(more)
    return item


def arena_entry(rank, username, **more):
    entry = {"rank": rank, "username": username, "nick_name": "昵称%d" % rank,
             "clothes": "1,2,3", "vip_level": 3, "union_id": 77,
             "union_name": "联盟%d" % rank, "union_icon": 9,
             "nick_name_card": "card%d" % rank, "ever_max_zdl": 500000, "raw": ""}
    entry.update(more)
    return entry


def arena_rank_data(job=None, defends=None, ranks=None, **more):
    """一份竞技场采集结果（rank-data 格式）。"""
    entries = ranks if ranks is not None else [arena_entry(1, "u1")]
    data = {
        "arena": {
            "rank_lists": [{"order": 0, "cmd": "16_24_O", "path": ["p", "z"],
                            "entries": entries, "meta": {"z.zi": 123}}],
            "defends": defends or [],
        },
        "qc": {"rank_lists": [], "defends": []},
        "match_rivals": [], "commands": {"16_24_O": 1}, "warnings": [],
        "source": "pcap",
    }
    if job is not None:
        data["job"] = job
    data.update(more)
    return data


def qc_rank_data(job=None, defends=None, ranks=None, **more):
    entries = ranks if ranks is not None else [{"rank": 1, "username": "q1", "nick_name": "排位昵称",
                                              "score": 2340, "win_rate": 0.5, "tier": 300, "raw": {}}]
    data = {
        "arena": {"rank_lists": [], "defends": []},
        "qc": {
            "rank_lists": [{"order": 0, "cmd": "16_6_10", "path": ["p", "rl"],
                            "entries": entries, "meta": {"ur": 1115}}],
            "defends": defends or [],
        },
        "match_rivals": [], "commands": {"16_6_10": 1}, "warnings": [],
        "source": "pcap",
    }
    if job is not None:
        data["job"] = job
    data.update(more)
    return data


def merged_data(arena_tasks=None, paiwei=None, **more):
    """合并文件（`mem_merge.merge` 输出）格式。"""
    data = {"arena": arena_tasks or {}, "paiwei": paiwei or {}}
    data.update(more)
    return data


def merged_bucket(field, zone, top, defends):
    return {"field": field, "zone": zone, "top": top, "defends": defends}


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


def load_capture(tmp_path, files):
    """把 {相对路径: 数据} 写进 <tmp>/capture 并 load 合并视图。"""
    directory = os.path.join(str(tmp_path), "capture")
    for name, data in files.items():
        write_json(os.path.join(directory, name), data)
    return arena.load(directory)


# ---------------------------------------------------------------- 任务表

def test_tasks_table_covers_seven_jobs():
    keys = [task["key"] for task in arena.TASKS]
    assert keys == ["classic-zone1", "classic-zone2", "classic-zone3",
                    "legend-zone1", "legend-zone2", "legend-zone3", "paiwei"]
    by_key = {task["key"]: task for task in arena.TASKS}
    assert by_key["classic-zone1"]["zone_name"] == "希望"
    assert by_key["legend-zone3"]["zone_name"] == "誓约"
    assert by_key["classic-zone1"]["scene"] == "经典竞技场"
    assert by_key["legend-zone2"]["scene"] == "传奇竞技场"
    assert by_key["paiwei"]["scene"] == "排位赛"
    assert by_key["classic-zone1"]["top"] == 50 and by_key["paiwei"]["top"] == 100
    assert all(task["name"] for task in arena.TASKS)


# ---------------------------------------------------------------- discover

def test_discover_recognizes_both_formats_and_warns_unknown(tmp_path):
    directory = os.path.join(str(tmp_path), "capture")
    write_json(os.path.join(directory, "roster-1-rank-data.json"), arena_rank_data())
    write_json(os.path.join(directory, "mem-merged.json"), merged_data())
    write_json(os.path.join(directory, "raw-messages", "001.json"), {"_cmd": "16_24_O"})
    write_json(os.path.join(directory, "坏-rank-data.json"), {"foo": 1})
    with open(os.path.join(directory, "坏文件-rank-data.json"), "w", encoding="utf-8") as stream:
        stream.write("{不是 JSON")
    get = arena.discover(directory)
    files = {item["name"]: item for item in get["files"]}
    assert "capture/roster-1-rank-data.json" in files
    assert "capture/mem-merged.json" in files
    # raw-messages 里的逐条消息、非采集 json 不能当数据
    assert not any("raw-messages" in name for name in files)
    assert files["capture/roster-1-rank-data.json"]["format"] == "rank-data"
    assert files["capture/mem-merged.json"]["format"] == "merged"
    assert files["capture/坏-rank-data.json"]["format"] == "unknown"
    assert files["capture/坏文件-rank-data.json"]["error"]
    assert any("坏文件-rank-data.json" in warning for warning in get["warnings"])
    assert files["capture/roster-1-rank-data.json"]["size"] > 0
    assert isinstance(files["capture/roster-1-rank-data.json"]["mtime"], int)


def test_discover_missing_directory_returns_empty(tmp_path):
    get = arena.discover(os.path.join(str(tmp_path), "不存在"))
    assert get["files"] == [] and get["warnings"]


# ---------------------------------------------------------------- load / 合并

def test_load_merges_all_files_into_seven_tasks(tmp_path):
    first = arena_rank_data(
        job={"name": "竞技场-经典-战区1", "mode": "arena", "field": "classic", "zone": 1, "top": 5},
        defends=[defend("u1", 101, rank=1, rank_source="rank_list")],
        ranks=[arena_entry(1, "u1"), arena_entry(2, "u2")])
    second = arena_rank_data(
        job={"mode": "arena", "field": "classic", "zone": 1, "top": 5},
        defends=[defend("u1", 101, rank=2, rank_source="click_plan")],
        ranks=[arena_entry(2, "u2")])
    paiwei = qc_rank_data(job={"mode": "paiwei", "top": 3},
                          defends=[defend("q1", 201, rank=1, rank_source="rank_list")])
    data = load_capture(tmp_path, {
        "roster-a-rank-data.json": first,
        "roster-b-rank-data.json": second,
        "roster-c-rank-data.json": paiwei,
    })
    assert len(data["tasks"]) == 7
    tasks = {task["key"]: task for task in data["tasks"]}
    classic = tasks["classic-zone1"]
    assert classic["top"] == 5
    # 同名守阵按优先级合并：rank 非空且 rank_source=rank_list 优先
    assert len(classic["defends"]) == 1
    assert classic["defends"][0]["rank"] == 1
    assert classic["defends"][0]["rank_source"] == "rank_list"
    assert classic["coverage"]["top"] == 5
    assert classic["coverage"]["got"] == 1
    assert classic["coverage"]["missing"] == [2, 3, 4, 5]
    assert len(classic["sources"]) == 2
    assert tasks["paiwei"]["defends"][0]["name"] == "q1"
    assert tasks["legend-zone1"]["defends"] == [] and tasks["legend-zone1"]["coverage"]["got"] == 0


def test_load_merged_format_and_single_file(tmp_path):
    bucket = merged_bucket("classic", 2, 3, {
        "甲": defend("甲", 301, rank=1, rank_source="rank_list"),
        "乙": defend("乙", 302, rank=None, rank_source="click_plan"),
    })
    data = load_capture(tmp_path, {
        "mem-merged.json": merged_data({"classic-zone2": bucket}),
    })
    task = {item["key"]: item for item in data["tasks"]}["classic-zone2"]
    assert task["field"] == "classic" and task["zone"] == 2 and task["top"] == 3
    # 没有 rank 的守阵按名字去排行榜里找回名次：合成榜没有它 → 保持 None，进缺名次
    ranked = [item for item in task["defends"] if item["rank"] is not None]
    assert [item["name"] for item in ranked] == ["甲"]
    assert task["coverage"]["got"] == 1
    # 只读单文件
    single = arena.load(os.path.join(str(tmp_path), "capture"), "capture/mem-merged.json")
    assert len(single["tasks"]) == 7
    assert {item["key"] for item in single["tasks"] if item["defends"]} == {"classic-zone2"}


def test_load_rank_entries_prefer_complete_and_drop_synthetic(tmp_path):
    synthetic = arena_entry(1, "u1", synthetic=True, ever_max_zdl=None)
    complete = arena_entry(1, "u1", ever_max_zdl=888888, nick_name="真昵称")
    data = load_capture(tmp_path, {
        "a-rank-data.json": arena_rank_data(
            job={"mode": "arena", "field": "classic", "zone": 1, "top": 1},
            ranks=[synthetic], defends=[defend("u1", 101, rank=1)]),
        "b-rank-data.json": arena_rank_data(
            job={"mode": "arena", "field": "classic", "zone": 1, "top": 1},
            ranks=[complete], defends=[]),
    })
    task = {item["key"]: item for item in data["tasks"]}["classic-zone1"]
    assert len(task["ranks"]) == 1
    assert task["ranks"][0]["ever_max_zdl"] == 888888
    assert task["ranks"][0]["nick_name"] == "真昵称"
    # 名次超过 top 的榜单条目不保留
    data = load_capture(tmp_path, {
        "c-rank-data.json": arena_rank_data(
            job={"mode": "arena", "field": "classic", "zone": 2, "top": 2},
            ranks=[arena_entry(1, "a"), arena_entry(2, "b"), arena_entry(3, "c")]),
    })
    task = {item["key"]: item for item in data["tasks"]}["classic-zone2"]
    assert [entry["rank"] for entry in task["ranks"]] == [1, 2]


def test_load_links_defend_rank_by_player_name(tmp_path):
    data = load_capture(tmp_path, {
        "roster-x-rank-data.json": arena_rank_data(
            job={"mode": "arena", "field": "classic", "zone": 1, "top": 2},
            ranks=[arena_entry(1, "甲"), arena_entry(2, "乙")],
            defends=[defend("乙", 302, rank=None)]),
    })
    task = {item["key"]: item for item in data["tasks"]}["classic-zone1"]
    merged = {item["name"]: item for item in task["defends"]}
    assert merged["乙"]["rank"] == 2
    assert merged["乙"]["rank_source"] == "rank_list"
    assert task["coverage"]["rank_linked"] == 1


def test_load_links_defend_rank_by_nick_name_when_username_is_uid(tmp_path):
    """实抓 16_24_O 的 username 是数字 UID，玩家名在 nick_name（名片末段同）；
    后端合并时也要按昵称把没名次的守阵关联回榜单。"""
    entry = {"rank": 1, "username": "218482499", "nick_name": "凡潇李",
             "nick_name_card": "185@只求念头通达@218482499@凡潇李", "ever_max_zdl": 417668}
    data = load_capture(tmp_path, {
        "roster-y-rank-data.json": arena_rank_data(
            job={"mode": "arena", "field": "classic", "zone": 1, "top": 1},
            ranks=[entry], defends=[defend("凡潇李", 101, rank=None)]),
    })
    task = {item["key"]: item for item in data["tasks"]}["classic-zone1"]
    defend_item = task["defends"][0]
    assert defend_item["rank"] == 1
    assert defend_item["rank_source"] == "rank_list"
    assert task["coverage"]["rank_linked"] == 1


def test_load_carries_paiwei_buff_id_across_versions(tmp_path):
    """两份排位采集同一玩家：选中的旧版本没记录防御之力，另一份有 → 带过来。

    竞技场守阵不加 `buff_id` 键（区分「竞技场没有这个概念」与「排位旧数据缺记录」）。
    """
    first = qc_rank_data(
        job={"mode": "paiwei", "top": 3},
        defends=[defend("q1", 201, rank=1, rank_source="rank_list")])
    second = qc_rank_data(
        job={"mode": "paiwei", "top": 3},
        defends=[defend("q1", 201, rank=2, rank_source="click_plan", buff_id=25)])
    classic = arena_rank_data(
        job={"mode": "arena", "field": "classic", "zone": 1, "top": 5},
        defends=[defend("甲", 101, rank=1, rank_source="rank_list")])
    data = load_capture(tmp_path, {
        "roster-a-rank-data.json": first,
        "roster-b-rank-data.json": second,
        "roster-c-rank-data.json": classic,
    })
    tasks = {item["key"]: item for item in data["tasks"]}
    paiwei = tasks["paiwei"]["defends"][0]
    assert paiwei["name"] == "q1" and paiwei["rank"] == 1
    assert paiwei["rank_source"] == "rank_list"
    assert paiwei["buff_id"] == 25
    assert "buff_id" not in tasks["classic-zone1"]["defends"][0]


def test_load_warns_when_versions_disagree_on_buff_id(tmp_path):
    """两份数据的防御之力不同：以优先的那份为准，并记一条中文警告。"""
    first = qc_rank_data(
        job={"mode": "paiwei", "top": 3},
        defends=[defend("q1", 201, rank=1, rank_source="rank_list", buff_id=22)])
    second = qc_rank_data(
        job={"mode": "paiwei", "top": 3},
        defends=[defend("q1", 201, rank=2, rank_source="click_plan", buff_id=25)])
    data = load_capture(tmp_path, {"a-rank-data.json": first, "b-rank-data.json": second})
    task = {item["key"]: item for item in data["tasks"]}["paiwei"]
    assert task["defends"][0]["buff_id"] == 22
    assert any("玩家 q1 的防御之力两份数据不一致（22 / 25），按优先的那份取 22" in warning
               for warning in data["warnings"])


def test_detail_and_defend_summary_paiwei_defense_buff(tmp_path):
    data = load_capture(tmp_path, {
        "roster-paiwei-rank-data.json": qc_rank_data(
            job={"mode": "paiwei", "top": 3},
            defends=[defend("q1", 201, rank=1, rank_source="rank_list", buff_id=25),
                     defend("q2", 202, rank=2, rank_source="rank_list")]),
        "roster-classic-rank-data.json": arena_rank_data(
            job={"mode": "arena", "field": "classic", "zone": 1, "top": 5},
            defends=[defend("甲", 101, rank=1, rank_source="rank_list")]),
    })
    tasks = {item["key"]: item for item in data["tasks"]}
    # 排位任务每条守阵都有这个键；旧数据没记录时为 None
    assert [item.get("buff_id") for item in tasks["paiwei"]["defends"]] == [25, None]
    assert "buff_id" not in tasks["classic-zone1"]["defends"][0]

    assert arena.detail(data, "paiwei", uid=201)["extra"]["defense_buff"] == 25
    assert arena.detail(data, "paiwei", uid=202)["extra"]["defense_buff"] is None
    assert "defense_buff" not in arena.detail(data, "classic-zone1", uid=101)["extra"]

    view = {item["name"]: item for item in arena.task_view(data, "paiwei")["defends"]}
    assert view["q1"]["buff_id"] == 25 and view["q2"]["buff_id"] is None
    assert "buff_id" not in arena.task_view(data, "classic-zone1")["defends"][0]


def test_load_infers_task_from_filename_without_job(tmp_path):
    data = load_capture(tmp_path, {
        "roster-20261017-101010-classic-zone2-rank-data.json": arena_rank_data(
            defends=[defend("u1", 101, rank=1)]),
        "roster-20261017-101111-paiwei-rank-data.json": qc_rank_data(
            defends=[defend("q1", 201, rank=1)]),
        "sweep-all-2-rank-data.json": arena_rank_data(defends=[defend("u9", 909, rank=1)]),
    })
    tasks = {item["key"]: item for item in data["tasks"]}
    assert [item["name"] for item in tasks["classic-zone2"]["defends"]] == ["u1"]
    assert [item["name"] for item in tasks["paiwei"]["defends"]] == ["q1"]
    assert any("sweep-all-2-rank-data.json" in warning and "归" in warning
               for warning in data["warnings"])


def test_load_bad_file_records_warning_not_crash(tmp_path):
    directory = os.path.join(str(tmp_path), "capture")
    os.makedirs(directory)
    with open(os.path.join(directory, "坏-rank-data.json"), "w", encoding="utf-8") as stream:
        stream.write("{不是 JSON")
    data = arena.load(directory)
    assert len(data["tasks"]) == 7
    assert any("坏-rank-data.json" in warning for warning in data["warnings"])
    assert any(item["error"] for item in data["files"] if item["name"].endswith("坏-rank-data.json"))


def test_load_rejects_name_outside_capture(tmp_path):
    load_capture(tmp_path, {"a-rank-data.json": arena_rank_data()})
    directory = os.path.join(str(tmp_path), "capture")
    for name in ("../x.json", "a-rank-data.json/../../x.json", "不存在.json"):
        with pytest.raises((ValueError, KeyError)):
            arena.load(directory, name)


# ---------------------------------------------------------------- 守阵 → 轻量阵型 / 对手消息

def lineup_like_defend():
    """与 `tests/sim/test_lineup.py` 同形的守阵：主精灵带契约与同格附属。"""
    pets = [
        record(11, race=6982, name="[灵初]甲", sepi=12, cepi=13),
        record(12, race=7577, name="[灵初]乙", srpi=11),
        record(13, race=7577, name="[灵初]丙"),
        record(14, race=9002, name="[灵初]丁", srpi=12),   # 不在站位里：不应进阵型
    ]
    return defend("合成对手", 77, rank=1, rank_source="rank_list",
                  pets=pets, formation=cf("11#0#0#0#0#0#0#0#12", hs=306362, pcs=806250,
                                          tsd="507396&12:0$", addpi=6, zdl=123456))


def test_formation_of_board_companion_names_and_sc():
    item = lineup_like_defend()
    formation, names, warnings = arena.formation_of(item)
    assert warnings == []
    # 契约精灵占自己的格子；同格附属挂在主人条目上（与 lineup_from_opponent 完全同形）
    assert formation == {
        "ps": [{"p": 0, "r": 6982, "ar": 2, "a": {"p": 0, "r": 7577}},
               {"p": 8, "r": 7577}],
        "sc": {"h": {"i": 306362}, "p": {"i": 806250}},
    }
    assert names["6982"] == "[灵初]甲" and names["7577"] in ("[灵初]乙", "[灵初]丙")
    # 可以编码成游戏阵型代码再解回（前端「复制阵型代码」用的就是它）
    from aoqi_client.formation_code import decode, encode
    assert decode(encode(formation)) == formation


def test_formation_of_zero_skill_and_bad_ps_warns():
    item = lineup_like_defend()
    item["formation"] = cf("11#0#0#0#0#0#0#0#0", hs=0, pcs=0, tsd="", addpi=0)
    formation, _names, warnings = arena.formation_of(item)
    assert "h" not in formation["sc"] and "p" not in formation["sc"]
    item["formation"] = cf("11#0#0")
    formation, _names, warnings = arena.formation_of(item)
    assert any("ps" in warning for warning in warnings)
    assert formation["ps"] == []


def test_formation_of_missing_record_warns_but_keeps_rest():
    item = lineup_like_defend()
    item["pets"] = [record(11, race=6982, name="[灵初]甲")]
    formation, _names, warnings = arena.formation_of(item)
    assert [entry["p"] for entry in formation["ps"]] == [0]
    assert any("12" in warning for warning in warnings)


def test_opponent_of_matches_opponents_from_messages_shape():
    from aoqi_sim.opponents import opponents_from_messages
    item = lineup_like_defend()
    opponent = arena.opponent_of(item)
    assert set(opponent) == {"uid", "name", "cf", "records"}
    assert opponent["uid"] == 77 and opponent["name"] == "合成对手"
    assert opponent["cf"]["ps"] == item["formation"]["ps"]
    assert set(opponent["records"]) == {11, 12, 13, 14}
    # 与真实抓包解析出来的对手同构（lineup_from_opponent / pvp_input 可直接吃）
    raw_message = {"_cmd": "16_24_F", "p": {"uid": 77, "n": "合成对手",
                                            "cf": item["formation"], "cl": item["pets"]}}
    assert opponent == opponents_from_messages([raw_message])[77]


# ---------------------------------------------------------------- 单条查询 / 详情

def detail_data(tmp_path):
    data = load_capture(tmp_path, {
        "roster-a-rank-data.json": arena_rank_data(
            job={"name": "竞技场-经典-战区1", "mode": "arena", "field": "classic",
                 "zone": 1, "top": 5},
            ranks=[arena_entry(1, "合成对手"), arena_entry(2, "别人")],
            defends=[lineup_like_defend()]),
    })
    return data


def test_defend_lookup_by_uid_or_name(tmp_path):
    data = detail_data(tmp_path)
    assert arena.defend(data, "classic-zone1", uid=77)["name"] == "合成对手"
    assert arena.defend(data, "classic-zone1", name="合成对手")["uid"] == 77
    assert arena.defend(data, "classic-zone1", uid=123456) is None
    assert arena.defend(data, "classic-zone1") is None          # 没给 uid/name
    with pytest.raises(KeyError):
        arena.defend(data, "不存在的任务", uid=77)


def test_detail_includes_extra_code_pets_and_identity(tmp_path):
    data = detail_data(tmp_path)
    detail = arena.detail(data, "classic-zone1", uid=77)
    assert detail["task"]["key"] == "classic-zone1"
    assert detail["rank"] == 1 and detail["name"] == "合成对手" and detail["uid"] == 77
    assert detail["power"] == 123456 and detail["speed"] == 9344
    assert detail["file"] == "capture/roster-a-rank-data.json"
    assert detail["extra"] == {"affix": 6, "hero_skill": 306362, "psychic_skill": 806250,
                               "element_skill_id": 507396, "tsd": "507396&12:0$"}
    assert detail["names"]["6982"] == "[灵初]甲"
    # 阵型代码现在是**游戏能导入**的官方对象（2026-10-18 规格）：不再等于内部 `formation`
    from aoqi_client.formation_code import game_parse
    parsed = game_parse(detail["code"])
    assert parsed["ok"] is True and parsed["errors"] == []
    assert parsed["object"]["v"] == 0 and parsed["object"]["i"] == 17 and parsed["object"]["a"] == 6
    assert parsed["object"]["sc"] == {"h": {"i": 306362}, "p": {"i": 806250},
                                      "ts": {"s": [{"s": [{"p": 8, "i": 0}], "i": 507396}]}}
    # 没有 base_of（官方资源不可用）时按记录原样给代码，并写明没有换算本体
    assert detail["base_applied"] is False and "code_skin_off" not in detail
    by_id = {pet["instance_id"]: pet for pet in detail["pets"]}
    assert by_id[11]["slot"] == 0 and by_id[11]["contract"] is False and by_id[11]["companion_to"] is None
    assert by_id[12]["contract"] is True and by_id[12]["slot"] == 8       # 契约精灵占 8 号格
    assert by_id[13]["companion_to"] == 0 and by_id[13]["slot"] == 0      # 同格附属
    assert by_id[11]["level"] == 120 and by_id[11]["power"] == 31000
    # 合成数据里 11 号精灵同时写了 sepi=12 与 cepi=13：官方先判召唤，只导出召唤，给一条中文提示
    assert detail["warnings"] == ["精灵 11 同时有契约/召唤与同格附属记录，按官方规则只导出召唤"]


# ---------------------------------------------------------------- 详情：只用精灵本体

# 合成图鉴：皮肤 → 本体
BASE_RACES = {9001: 9000, 9011: 9010, 9021: 9020, 9031: 9030, 9041: 9040}
BASE_NAMES = {9000: "甲本体", 9010: "附属本体", 9020: "契约本体", 9030: "乙本体", 9040: "未知本体"}


def skins_defend(extra=(), ps="21#24#0#0#0#0#0#0#22"):
    """三只都是皮肤：主精灵 9001（外观 9002）+ 同格附属 9011 + 契约精灵 9021（主人 9031）。"""
    pets = [record(21, race=9001, name="甲皮肤", fr=9002, cepi=23),
            record(23, race=9011, name="附属皮肤"),
            record(24, race=9031, name="乙皮肤", sepi=22),
            record(22, race=9021, name="契约皮肤")]
    pets.extend(extra)
    return defend("皮肤对手", 88, rank=1, rank_source="rank_list",
                  pets=pets, formation=cf(ps, hs=306362, pcs=806250, tsd="", addpi=6))


def skins_detail(tmp_path, **more):
    data = load_capture(tmp_path, {
        "roster-a-rank-data.json": arena_rank_data(
            job={"mode": "arena", "field": "classic", "zone": 1, "top": 5},
            ranks=[arena_entry(1, "皮肤对手")],
            defends=[skins_defend(**more)]),
    })
    return data


def test_detail_base_applied_writes_base_code_and_names(tmp_path):
    """给了 `base_of`/`name_of`：代码里全是本体、没有 `f`，名字也换成本体名。"""
    from aoqi_client.formation_code import game_parse

    data = skins_detail(tmp_path)
    plain = arena.detail(data, "classic-zone1", uid=88)
    detail = arena.detail(data, "classic-zone1", uid=88, base_of=BASE_RACES.get,
                          name_of=BASE_NAMES.get)
    assert plain["base_applied"] is False and "code_skin_off" not in plain
    assert detail["base_applied"] is True and "code_skin_off" not in detail
    # formation（棋盘与模拟器右阵用的轻量阵型）保持记录原值，不换本体
    assert detail["formation"] == plain["formation"]
    assert detail["formation"]["ps"] == [{"p": 0, "r": 9001, "ar": 2, "a": {"p": 0, "r": 9011}},
                                         {"p": 1, "r": 9031},
                                         {"p": 8, "r": 9021}]
    # 没有 base_of 时代码照记录原样（皮肤 + faceId），作为资源不可用时的退路
    plain_ps = game_parse(plain["code"])["object"]["ps"]
    assert plain_ps[0]["r"] == 9001 and plain_ps[0]["f"] == 9002
    # 本体版本：主精灵与同格附属、召唤精灵的 r 全是本体，且没有任何 f（含 a 里）
    parsed = game_parse(detail["code"])
    assert parsed["ok"] is True and parsed["errors"] == []
    entries = parsed["object"]["ps"]
    assert [(entry["p"], entry["r"]) for entry in entries] == [(0, 9000), (1, 9030)]
    for entry in entries:
        assert "f" not in entry and "f" not in entry["a"]
    assert entries[0]["a"] == {"p": 0, "r": 9010} and entries[1]["a"] == {"p": 8, "r": 9020}
    # 名字：names 的键覆盖记录 raceId，值换成本体名
    assert detail["names"]["9001"] == "甲本体"
    assert detail["names"]["9011"] == "附属本体" and detail["names"]["9021"] == "契约本体"
    assert detail["names"]["9031"] == "乙本体"
    assert plain["names"]["9001"] == "甲皮肤"
    rows = {pet["instance_id"]: pet for pet in detail["pets"]}
    assert rows[21]["name"] == "甲本体" and rows[21]["base_race_id"] == 9000
    assert rows[23]["name"] == "附属本体" and rows[23]["base_race_id"] == 9010
    assert rows[24]["name"] == "乙本体" and rows[24]["base_race_id"] == 9030
    assert rows[22]["name"] == "契约本体" and rows[22]["base_race_id"] == 9020


def test_detail_base_name_falls_back_without_dictionary_name(tmp_path):
    """`name_of` 查不到本体名（或没给）：退回同一本体的记录名，最后用 `str(本体)`，不抛异常。"""
    data = skins_detail(tmp_path, extra=[record(25, race=9000, name="甲本体"),
                                        record(26, race=9041)],
                        ps="21#24#25#26#0#0#0#0#22")
    detail = arena.detail(data, "classic-zone1", uid=88, base_of=BASE_RACES.get,
                          name_of=lambda race: None)
    assert detail["base_applied"] is True
    # 9001 的本体 9000 自己也在阵上（记录名「甲本体」）：用同本体的记录名
    assert detail["names"]["9001"] == "甲本体"
    assert detail["names"]["9000"] == "甲本体"
    # 本体 9010 在阵上没有记录：退回本条的记录名
    assert detail["names"]["9011"] == "附属皮肤"
    # 记录里连名字都没有（9041）：最后退回 str(本体)
    assert detail["names"]["9041"] == "9040"
    rows = {pet["instance_id"]: pet for pet in detail["pets"]}
    assert rows[26]["name"] == "9040" and rows[26]["base_race_id"] == 9040


def test_detail_missing_returns_none_and_reports_reason(tmp_path):
    data = detail_data(tmp_path)
    assert arena.detail(data, "classic-zone1", uid=999) is None
    summary = arena.task_summary(data, "classic-zone1")
    assert summary["coverage"]["missing"] == [2, 3, 4, 5]
    text = arena.missing_ranks_text(summary["coverage"])
    assert "2" in text and "缺" in text


def test_detail_element_skill_parsing():
    assert arena.element_skill_id("507396&12:0$") == 507396
    assert arena.element_skill_id("$507560&1317:0") == 507560
    assert arena.element_skill_id("") is None
    assert arena.element_skill_id(None) is None
    assert arena.element_skill_id("坏格式") is None


# ---------------------------------------------------------------- 多批次保留与数据安全

CLASSIC1 = {"name": "竞技场-经典-战区1", "mode": "arena", "field": "classic", "zone": 1, "top": 5}


def _batch_dir(tmp_path, files, pcaps=()):
    directory = os.path.join(str(tmp_path), "capture")
    for name, data in files.items():
        write_json(os.path.join(directory, name), data)
    for name in pcaps:
        with open(os.path.join(directory, name), "wb") as stream:
            stream.write(b"pcap")
    return directory


def test_new_top5_batch_does_not_supersede_or_delete_older_capture(tmp_path):
    """top5 试点不能把旧 top50 从合并视图和磁盘上顶掉。"""
    directory = _batch_dir(tmp_path, {
        "roster-20261018-105327-rank-data.json": arena_rank_data(
            job=dict(CLASSIC1, top=50), defends=[defend("旧", 1, rank=1)]),
        "roster-20261024-234116-rank-data.json": arena_rank_data(
            job=CLASSIC1, defends=[defend("新", 2, rank=1)]),
    }, pcaps=("roster-20261018-105327.pcapng", "roster-20261018-105327.etl"))
    task = {item["key"]: item for item in arena.load(directory)["tasks"]}["classic-zone1"]
    assert sorted(item["name"] for item in task["defends"]) == ["新", "旧"]
    assert task["top"] == 50
    for keep in ("roster-20261018-105327-rank-data.json",
                 "roster-20261018-105327.pcapng", "roster-20261018-105327.etl",
                 "roster-20261024-234116-rank-data.json"):
        assert os.path.isfile(os.path.join(directory, keep)), keep
