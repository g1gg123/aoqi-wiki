# -*- coding: utf-8 -*-
"""排位守阵防御之力补齐脚本（`tools/arena_rank/backfill_buff.py`）的合成数据测试。

抓包一律用 `tests/client/netbuild.py` 现场构造（AMF3 + 下行帧 + 最小 pcapng，
写法参考 `tests/client/test_gamemsg.py`），不读 `capture/`、`output/`、`cache/`；
真实抓包的重解析由验收人做（规格 `docs/research/2026-10-26-排位守阵防御之力-规格.md` 第 8、10.1 节）。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "tools", "arena_rank"))

from tests.client.netbuild import POLICY, frame, pcapng, server_segments  # noqa: E402


# ---------------------------------------------------------------- 合成抓包

def defend_message(uid, name, bi, has_bi=True):
    """一条 `16_6_2` 守阵消息（`bi` 是消息顶层的防御之力 id）。"""
    message = {"_cmd": "16_6_2", "p": {"uid": uid, "n": name}}
    if has_bi:
        message["bi"] = bi
    return message


def scenario_messages():
    """3 条 `16_6_2`（bi 25/22/24）+ 1 条插在中间的 `16_24_F`（用来验证 order 失配后按 uid 退回）。"""
    return [
        defend_message(1, "甲", 25),
        {"_cmd": "16_24_F", "p": {"uid": 2, "n": "乙", "cf": {"ps": "1"},
                                  "cl": [{"id": 1, "r": 7000}]}},
        defend_message(2, "乙", 22),
        defend_message(3, "丙", 24),
    ]


def write_pcap(capture_dir, name, messages):
    """把消息编码成下行帧写一份最小 pcapng（开头的跨域策略文本与真实抓包一致）。"""
    os.makedirs(capture_dir, exist_ok=True)
    data = POLICY + b"".join(frame(message) for message in messages)
    path = os.path.join(capture_dir, name + ".pcapng")
    with open(path, "wb") as stream:
        stream.write(pcapng(server_segments(data, 400)))
    return path


# ---------------------------------------------------------------- 合成采集数据

def rank_data(pcap="capture/roster-test.pcapng", orders=(0, 1, 99)):
    """一份不带 `buff_id` 的排位 rank-data。

    `orders` 故意让 3 条守阵分别走「order 命中」「order 指向 16_24_F（失配）」「order 越界」。
    """
    pets = [{"id": 1, "r": 7000, "lv": 120, "zdl": 30000}]
    formation = {"ps": "1#0#0#0#0#0#0#0#0", "hs": 0, "pcs": 0, "tsd": "", "addpi": 3, "zdl": 30000}
    defends = []
    for index, (uid, name) in enumerate(((1, "甲"), (2, "乙"), (3, "丙"))):
        defends.append({"order": orders[index], "cmd": "16_6_2", "name": name, "uid": uid,
                        "rank": index + 1, "rank_source": "rank_list",
                        "formation": dict(formation), "pets": [dict(item) for item in pets],
                        "raw": {}})
    data = {"arena": {"rank_lists": [], "defends": []},
            "qc": {"rank_lists": [], "defends": defends},
            "match_rivals": [], "commands": {"16_6_2": 3}, "warnings": [],
            "source": "pcap"}
    if pcap is not None:
        data["pcap"] = pcap
    return data


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


def read_bytes(path):
    with open(path, "rb") as stream:
        return stream.read()


def capture_dir_of(tmp_path):
    return os.path.join(str(tmp_path), "capture")


def buff_ids(path):
    with open(path, "r", encoding="utf-8") as stream:
        data = json.load(stream)
    return [item.get("buff_id") for item in data["qc"]["defends"]]


# ---------------------------------------------------------------- 纯函数

def test_backfill_rank_data_fills_and_does_not_mutate_input():
    from arena_rank import backfill_buff

    data = rank_data()
    new_data, stats, warnings = backfill_buff.backfill_rank_data(data, scenario_messages())
    assert stats == {"defends": 3, "filled": 3, "existing": 0, "unfilled": 0}
    assert [item["buff_id"] for item in new_data["qc"]["defends"]] == [25, 22, 24]
    assert [item["rank"] for item in new_data["qc"]["defends"]] == [1, 2, 3]
    assert "buff_id" not in data["qc"]["defends"][0], "不改输入"
    assert warnings == []


def test_match_message_prefers_order_then_falls_back_to_uid_or_name():
    from arena_rank import backfill_buff

    messages = scenario_messages()
    # order 命中
    defend = {"order": 0, "uid": 1, "name": "甲"}
    assert backfill_buff.message_buff(backfill_buff.match_message(defend, messages)[0]) == 25
    # order 指向 16_24_F：核对失败 → 按 uid 退回
    defend = {"order": 1, "uid": 2, "name": "乙"}
    assert backfill_buff.message_buff(backfill_buff.match_message(defend, messages)[0]) == 22
    # order 越界 → 按 uid 退回
    defend = {"order": 99, "uid": 3, "name": "丙"}
    assert backfill_buff.message_buff(backfill_buff.match_message(defend, messages)[0]) == 24
    # uid 都缺时按玩家名
    defend = {"order": None, "uid": None, "name": "丙"}
    assert backfill_buff.message_buff(backfill_buff.match_message(defend, messages)[0]) == 24


def test_match_message_ambiguous_and_missing():
    from arena_rank import backfill_buff

    ambiguous = [defend_message(7, "q", 25), defend_message(7, "q", 22)]
    message, reason = backfill_buff.match_message({"uid": 7, "name": "q"}, ambiguous)
    assert message is None and "bi 不一致" in reason
    # bi 一致的多条可以填
    same = [defend_message(7, "q", 25), defend_message(7, "q", 25)]
    assert backfill_buff.message_buff(backfill_buff.match_message({"uid": 7}, same)[0]) == 25
    # 没有该玩家
    message, reason = backfill_buff.match_message({"uid": 404, "name": "不存在"}, ambiguous)
    assert message is None and "找不到" in reason
    # bi 缺失/显式 null → 没有可用值
    empty = [defend_message(8, "r", None), defend_message(9, "s", 25, has_bi=False)]
    assert backfill_buff.message_buff(backfill_buff.match_message({"uid": 8}, empty)[0]) is None
    assert backfill_buff.message_buff(backfill_buff.match_message({"uid": 9}, empty)[0]) is None


def test_build_buff_index_marks_conflicts():
    from arena_rank import backfill_buff

    index, warnings = backfill_buff.build_buff_index([
        defend_message(1, "甲", 25), defend_message(1, "甲", 22),
        defend_message(2, "乙", 24), defend_message(None, "丙", 22)])
    assert index["uid"][1] is None and ("uid", 1) in index["conflicts"]
    assert index["uid"][2] == 24 and index["name"]["丙"] == 22
    assert len(warnings) == 1 and "不一致" in warnings[0]


def test_backfill_merged_dict_and_list_shapes_and_arena_untouched():
    from arena_rank import backfill_buff

    index, _warnings = backfill_buff.build_buff_index(scenario_messages())
    data = {
        "arena": {"classic-zone1": {"field": "classic", "zone": 1, "top": 5,
                                    "defends": {"甲": {"uid": 1, "name": "甲", "rank": 1}}}},
        "paiwei": {"paiwei": {"top": 3, "defends": {
            "甲": {"uid": 1, "name": "甲", "rank": 1},
            "乙": {"uid": 2, "name": "乙", "rank": 2, "buff_id": 99},   # 已有不同值：不覆盖
            "丁": {"uid": 404, "name": "丁", "rank": 3},                # 抓包里没有：未能补
        }}},
    }
    new_data, stats, warnings = backfill_buff.backfill_merged(data, index)
    assert stats == {"defends": 3, "filled": 1, "existing": 1, "unfilled": 1}
    assert new_data["paiwei"]["paiwei"]["defends"]["甲"]["buff_id"] == 25
    assert new_data["paiwei"]["paiwei"]["defends"]["乙"]["buff_id"] == 99
    assert "buff_id" not in new_data["paiwei"]["paiwei"]["defends"]["丁"]
    assert data["paiwei"]["paiwei"]["defends"]["甲"].get("buff_id") is None, "不改输入"
    assert new_data["arena"] == data["arena"], "arena 段不动"
    assert isinstance(new_data["paiwei"]["paiwei"]["defends"], dict), "dict 形状保留"
    assert any("已有 99，与抓包的 22 不同" in item for item in warnings)
    assert any("丁 未能补齐" in item for item in warnings)

    listed = {"paiwei": {"paiwei": {"top": 3, "defends": [{"uid": 3, "name": "丙", "rank": 3}]}}}
    new_listed, stats, _warnings = backfill_buff.backfill_merged(listed, index)
    assert stats["filled"] == 1
    assert isinstance(new_listed["paiwei"]["paiwei"]["defends"], list)
    assert new_listed["paiwei"]["paiwei"]["defends"][0]["buff_id"] == 24


# ---------------------------------------------------------------- 命令行：真跑 / 幂等 / 备份

def test_backfill_main_dry_run_write_backup_and_idempotent(tmp_path, capsys):
    from arena_rank import backfill_buff

    capture_dir = capture_dir_of(tmp_path)
    write_pcap(capture_dir, "roster-test", scenario_messages())
    path = os.path.join(capture_dir, "roster-test-rank-data.json")
    write_json(path, rank_data())
    before = read_bytes(path)

    # --dry-run：只统计与打印，不写文件、不写备份
    assert backfill_buff.main(["--capture-dir", capture_dir, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "roster-test-rank-data.json：已补 3 条 / 排位守阵 3 条 / 已有 0 条 / 未能补 0 条" in out
    assert "排位赛防御之力：22×1、24×1、25×1" in out
    assert "--dry-run" in out
    assert read_bytes(path) == before
    assert not os.path.exists(path + ".bak-buff")

    # 真跑：写入 buff_id、留备份、其他字段不变
    assert backfill_buff.main(["--capture-dir", capture_dir]) == 0
    capsys.readouterr()
    data = json.loads(read_bytes(path).decode("utf-8"))
    assert [item["buff_id"] for item in data["qc"]["defends"]] == [25, 22, 24]
    assert [item["rank"] for item in data["qc"]["defends"]] == [1, 2, 3]
    assert data["qc"]["defends"][0]["pets"] == rank_data()["qc"]["defends"][0]["pets"]
    assert "甲" in read_bytes(path).decode("utf-8"), "JSON 用 ensure_ascii=False"
    assert os.path.isfile(path + ".bak-buff")
    assert read_bytes(path + ".bak-buff") == before

    # 再跑一遍：幂等（已补 0 条、文件字节不变）
    after = read_bytes(path)
    assert backfill_buff.main(["--capture-dir", capture_dir]) == 0
    out = capsys.readouterr().out
    assert "已补 0 条 / 排位守阵 3 条 / 已有 3 条 / 未能补 0 条" in out
    assert read_bytes(path) == after
    assert read_bytes(path + ".bak-buff") == before, "备份已存在就不再覆盖"
    assert not [name for name in os.listdir(capture_dir) if name.endswith(".tmp")], "原子写不留 .tmp"


def test_pcap_companion_file_is_found_without_pcap_field(tmp_path):
    """没有 `pcap` 字段时按同目录同名补 `.pcapng`。"""
    from arena_rank import backfill_buff

    capture_dir = capture_dir_of(tmp_path)
    write_pcap(capture_dir, "roster-test", scenario_messages())
    path = os.path.join(capture_dir, "roster-test-rank-data.json")
    write_json(path, rank_data(pcap=None))
    assert backfill_buff.main(["--capture-dir", capture_dir]) == 0
    assert buff_ids(path) == [25, 22, 24]


# ---------------------------------------------------------------- 命令行：合并文件

def test_backfill_main_fills_merged_file_dict_and_list(tmp_path, capsys):
    from arena_rank import backfill_buff

    capture_dir = capture_dir_of(tmp_path)
    write_pcap(capture_dir, "roster-test", scenario_messages())
    write_json(os.path.join(capture_dir, "roster-test-rank-data.json"), rank_data())
    dict_shape = {
        "arena": {"classic-zone1": {"field": "classic", "zone": 1, "top": 5,
                                    "defends": {"甲": {"uid": 1, "name": "甲", "rank": 1}}}},
        "paiwei": {"paiwei": {"top": 3, "defends": {
            "甲": {"uid": 1, "name": "甲", "rank": 1},
            "乙": {"uid": 2, "name": "乙", "rank": 2, "buff_id": 99},
        }}},
    }
    dict_path = os.path.join(capture_dir, "mem-merged.json")
    write_json(dict_path, dict_shape)
    list_shape = {"paiwei": {"paiwei": {"top": 3,
                                        "defends": [{"uid": 3, "name": "丙", "rank": 3}]}}}
    list_path = os.path.join(capture_dir, "arena-merged.json")
    write_json(list_path, list_shape)

    assert backfill_buff.main(["--capture-dir", capture_dir]) == 0
    out = capsys.readouterr().out
    assert "mem-merged.json：已补 1 条 / 排位守阵 2 条 / 已有 1 条 / 未能补 0 条" in out
    assert "arena-merged.json：已补 1 条 / 排位守阵 1 条 / 已有 0 条 / 未能补 0 条" in out
    assert "玩家 乙 的防御之力已有 99，与抓包的 22 不同，未覆盖" in out

    merged = json.loads(read_bytes(dict_path).decode("utf-8"))
    assert isinstance(merged["paiwei"]["paiwei"]["defends"], dict)
    assert merged["paiwei"]["paiwei"]["defends"]["甲"]["buff_id"] == 25
    assert merged["paiwei"]["paiwei"]["defends"]["乙"]["buff_id"] == 99
    assert merged["arena"] == dict_shape["arena"], "arena 段不动"
    assert os.path.isfile(dict_path + ".bak-buff")
    listed = json.loads(read_bytes(list_path).decode("utf-8"))
    assert isinstance(listed["paiwei"]["paiwei"]["defends"], list)
    assert listed["paiwei"]["paiwei"]["defends"][0]["buff_id"] == 24


# ---------------------------------------------------------------- 命令行：退出码

def test_missing_pcap_skips_file_and_exits_2(tmp_path, capsys):
    from arena_rank import backfill_buff

    capture_dir = capture_dir_of(tmp_path)
    path = os.path.join(capture_dir, "roster-test-rank-data.json")
    write_json(path, rank_data(pcap="capture/不存在.pcapng"))
    before = read_bytes(path)
    assert backfill_buff.main(["--capture-dir", capture_dir]) == 2
    out = capsys.readouterr().out
    assert "找不到抓包" in out and "未能补 3 条" in out
    assert read_bytes(path) == before
    assert not os.path.exists(path + ".bak-buff")


def test_no_paiwei_data_exits_3(tmp_path, capsys):
    from arena_rank import backfill_buff

    capture_dir = capture_dir_of(tmp_path)
    write_json(os.path.join(capture_dir, "pilot-rank-data.json"),
               {"arena": {"rank_lists": [], "defends": [{"name": "甲", "rank": 1}]},
                "qc": {"rank_lists": [], "defends": []}})
    assert backfill_buff.main(["--capture-dir", capture_dir]) == 3
    assert "没找到含排位守阵的采集文件" in capsys.readouterr().out


def test_unreadable_pcap_exits_1(tmp_path, capsys):
    from arena_rank import backfill_buff

    capture_dir = capture_dir_of(tmp_path)
    os.makedirs(capture_dir, exist_ok=True)
    with open(os.path.join(capture_dir, "坏.pcapng"), "wb") as stream:
        stream.write("这不是 pcapng".encode("utf-8"))
    write_json(os.path.join(capture_dir, "roster-test-rank-data.json"),
               rank_data(pcap="坏.pcapng"))
    assert backfill_buff.main(["--capture-dir", capture_dir]) == 1
    out = capsys.readouterr().out
    assert "读不了抓包" in out


def test_arena_jobs_directories_are_skipped(tmp_path):
    """抓取任务目录里的状态/日志文件不会被当成采集数据。"""
    from arena_rank import backfill_buff

    capture_dir = capture_dir_of(tmp_path)
    write_pcap(capture_dir, "roster-test", scenario_messages())
    path = os.path.join(capture_dir, "roster-test-rank-data.json")
    write_json(path, rank_data())
    jobs = os.path.join(capture_dir, "arena-jobs", "x-rank-data.json")
    write_json(jobs, rank_data())

    rank_data_files, merged_files = backfill_buff.discover_files(capture_dir)
    assert rank_data_files == [path] and merged_files == []


def test_backfill_rank_data_keeps_existing_different_value_and_warns():
    """rank-data 路径：已有不同的 buff_id 不覆盖，记中文警告。"""
    from arena_rank import backfill_buff

    data = rank_data()
    data["qc"]["defends"][0]["buff_id"] = 7
    new_data, stats, warnings = backfill_buff.backfill_rank_data(data, scenario_messages())
    assert [item["buff_id"] for item in new_data["qc"]["defends"]] == [7, 22, 24]
    assert stats == {"defends": 3, "filled": 2, "existing": 1, "unfilled": 0}
    assert any("甲" in line and "未覆盖" in line for line in warnings), warnings


def test_backfill_merged_keeps_unknown_entries_and_does_not_add_name():
    """合并文件：list 里认不出的条目原样保留；dict 里缺 name 的条目按键匹配但不写入 name。"""
    from arena_rank import backfill_buff

    # 丁没有 uid：索引按玩家名建，合并文件里的条目也只有字典键能对上
    index, _ = backfill_buff.build_buff_index(
        scenario_messages() + [{"_cmd": "16_6_2", "p": {"n": "丁"}, "bi": 25}])
    data = {"paiwei": {"paiwei": {"top": 100, "defends": {"丁": {"rank": 1}}}},
            "arena": {}}
    new_data, stats, _warnings = backfill_buff.backfill_merged(data, index)
    defend = new_data["paiwei"]["paiwei"]["defends"]["丁"]
    assert defend == {"rank": 1, "buff_id": 25}
    assert stats["filled"] == 1

    data = {"paiwei": {"paiwei": {"top": 100, "defends": ["坏条目", {"uid": 2, "name": "乙"}]}}}
    new_data, _stats, _warnings = backfill_buff.backfill_merged(data, index)
    assert new_data["paiwei"]["paiwei"]["defends"] == ["坏条目", {"uid": 2, "name": "乙", "buff_id": 22}]
