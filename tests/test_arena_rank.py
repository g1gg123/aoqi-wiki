# -*- coding: utf-8 -*-
"""arena_rank 调研原型的单元测试。

只测纯函数（排行榜/守阵提取、宏展开、点击序列生成、job/source 落盘、补漏缺口与合并），
不碰真实游戏窗口与抓包：抓包/点击/解码一律换成假的。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "tools", "arena_rank"))


def _arena_rank_messages():
    rank_entries = [
        {"rank": 1, "username": "alpha", "nickName": "甲", "zdl": 100},
        {"rank": 2, "username": "beta", "nickName": "乙", "zdl": 90},
        {"rank": 3, "username": "gamma", "nickName": "丙", "zdl": 80},
        {"rank": 4, "username": "delta", "nickName": "丁", "zdl": 70},
        {"rank": 5, "username": "epsilon", "nickName": "戊", "zdl": 60},
    ]
    formation = {"ps": "1,2,3", "zdl": 123456, "id": 9, "lv": 1}
    pets = [{"id": index, "r": 7000 + index, "n": "精灵%d" % index,
             "sgs": "1:2", "astrolabe": "3:4", "shenjue": "5:6", "badge": "7:8"}
            for index in range(1, 8)]
    return [
        {"_cmd": "16_24_A", "p": {"zi": 7}, "r": 1},
        {"_cmd": "16_24_O", "p": {"zi": 11, "sn": "希望战区", "pl": rank_entries}},
        {"_cmd": "16_24_F", "p": {"uid": 1001.0, "n": "beta", "sp": 5000,
                                  "cf": formation, "cl": pets}},
        {"_cmd": "16_24_F", "p": {"uid": 1002.0, "n": "gamma", "sp": 4000,
                                  "cf": formation, "cl": pets}},
        {"_cmd": "16_24_L", "p": {"t": 1, "pl": rank_entries[:3]}},
    ]


def _qc_messages():
    rank_entries = [
        {"rank": index, "username": "q%d" % index, "s": 2000 - index, "clothes": "1,2"}
        for index in range(1, 6)
    ]
    formation = {"ps": "4,5,6", "zdl": 999}
    pets = [{"id": index, "r": 7100 + index} for index in range(1, 8)]
    return [
        {"_cmd": "16_6_10", "p": {"pl": rank_entries, "hd": 1}},
        {"_cmd": "16_6_2", "p": {"uid": 7, "n": "q3", "cf": formation, "cl": pets}},
        {"_cmd": "16_6_11", "p": {"rival": {"n": "对手", "cf": formation, "cl": pets}}},
    ]


def _paiwei_defend_messages(buffs):
    """排位守阵消息列表：`buffs` 逐条给出消息顶层 `bi` 的取值（None 表示不带 `bi` 键）。"""
    formation = {"ps": "4,5,6", "zdl": 999}
    pets = [{"id": index, "r": 7100 + index} for index in range(1, 8)]
    messages = []
    for index, buff in enumerate(buffs):
        message = {"_cmd": "16_6_2", "p": {"uid": 100 + index, "n": "玩家%d" % index,
                                           "cf": formation, "cl": pets}}
        if buff is not None:
            message["bi"] = buff
        messages.append(message)
    return messages


def test_extract_arena_rank_list_and_defends():
    from arena_rank import parse

    result = parse.extract_from_messages(_arena_rank_messages())
    assert len(result["arena"]["rank_lists"]) == 2
    zone_list = result["arena"]["rank_lists"][0]
    assert zone_list["cmd"] == "16_24_O"
    assert len(zone_list["entries"]) == 5
    assert zone_list["entries"][0]["rank"] == 1
    assert zone_list["entries"][0]["username"] == "alpha"
    assert zone_list["meta"]["p.zi"] == 11
    assert len(result["arena"]["defends"]) == 2
    defend = result["arena"]["defends"][0]
    assert defend["name"] == "beta"
    assert defend["uid"] == 1001
    assert defend["context"] == 0
    assert defend["rank"] == 2
    assert defend["formation"]["ps"] == "1,2,3"
    assert len(defend["pets"]) == 7
    assert defend["pets"][0]["sgs"] == "1:2"


def test_extract_qc_and_match_rival():
    from arena_rank import parse

    result = parse.extract_from_messages(_qc_messages())
    assert len(result["qc"]["rank_lists"]) == 1
    assert len(result["qc"]["defends"]) == 1
    defend = result["qc"]["defends"][0]
    assert defend["name"] == "q3"
    assert defend["rank"] == 3
    assert len(defend["pets"]) == 7
    assert len(result["match_rivals"]) == 1
    assert result["match_rivals"][0]["has_formation"] is True


def test_find_rank_lists_requires_enough_entries():
    from arena_rank import parse

    message = {"_cmd": "16_24_O", "p": {"pl": [{"rank": 1, "username": "a"},
                                                {"rank": 2, "username": "b"}]}}
    assert parse.find_rank_lists(message) == []
    bigger = {"_cmd": "16_24_O",
              "p": {"pl": [{"rank": index, "username": "u%d" % index} for index in range(1, 6)]}}
    assert len(parse.find_rank_lists(bigger)) == 1


def test_find_formations_requires_both_cf_and_cl():
    from arena_rank import parse

    assert parse.find_formations({"_cmd": "16_24_F", "p": {"cf": {"ps": "1"}, "cl": []}}) == []
    assert len(parse.find_formations(
        {"_cmd": "16_24_F", "p": {"cf": {"ps": "1"}, "cl": [{"id": 1}]}})) == 1


def test_coverage_summary_text():
    from arena_rank import parse

    result = parse.extract_from_messages(_arena_rank_messages())
    text = parse.coverage_summary(result)
    assert "竞技场" in text
    assert "16_24_O" in text
    assert "抓到守阵 2 条" in text


def test_qc_defend_buff_id_parsed_from_bi():
    """排位守阵的防御之力取同一条 16_6_2 消息顶层的 `bi`（规格 2026-10-26 第 2、3 节）。"""
    from arena_rank import parse

    result = parse.extract_from_messages(_paiwei_defend_messages([25, 22.0]))
    assert [item["buff_id"] for item in result["qc"]["defends"]] == [25, 22]
    assert result["warnings"] == []
    # 消息顶层没有 bi → None（键仍在）
    result = parse.extract_from_messages(_paiwei_defend_messages([None]))
    assert result["qc"]["defends"][0]["buff_id"] is None
    assert result["warnings"] == []
    # 0 与负数原样保留，不做特殊解释
    result = parse.extract_from_messages(_paiwei_defend_messages([0, -1]))
    assert [item["buff_id"] for item in result["qc"]["defends"]] == [0, -1]


def test_qc_defend_bi_explicit_null_is_treated_as_missing():
    """消息顶层 `bi: null` 按「没有 bi」处理：buff_id 为 None，不记警告。"""
    from arena_rank import parse

    messages = _paiwei_defend_messages([None])
    messages[0]["bi"] = None
    result = parse.extract_from_messages(messages)
    assert result["qc"]["defends"][0]["buff_id"] is None
    assert result["warnings"] == []


def test_qc_defend_buff_id_rejects_non_integer_bi():
    from arena_rank import parse

    result = parse.extract_from_messages(_paiwei_defend_messages(["25", True, 2.5]))
    assert [item["buff_id"] for item in result["qc"]["defends"]] == [None, None, None]
    assert [item["cmd"] for item in result["qc"]["defends"]] == ["16_6_2"] * 3
    warnings = result["warnings"]
    assert len(warnings) == 3
    assert "第 0 条消息（16_6_2）的 bi 不是整数：'25'" in warnings[0]
    assert "第 1 条消息（16_6_2）的 bi 不是整数：True" in warnings[1]
    assert "第 2 条消息（16_6_2）的 bi 不是整数：2.5" in warnings[2]


def test_arena_defend_has_no_buff_id_even_with_bi():
    """竞技场 16_24_F 即使顶层带 bi 也不加 buff_id（区分「没有这个概念」与「旧数据缺记录」）。"""
    from arena_rank import parse

    messages = _arena_rank_messages()
    messages[2]["bi"] = 25
    result = parse.extract_from_messages(messages)
    assert len(result["arena"]["defends"]) == 2
    for defend in result["arena"]["defends"]:
        assert "buff_id" not in defend


def test_coverage_summary_paiwei_defense_buff_distribution():
    from arena_rank import parse

    # 按出现次数降序；次数相同按 id 升序
    result = parse.extract_from_messages(_paiwei_defend_messages([25, 25, 22, None]))
    text = parse.coverage_summary(result)
    assert "排位赛防御之力：25×2、22×1、未记录×1" in text
    result = parse.extract_from_messages(_paiwei_defend_messages([25, 22, 24]))
    assert "排位赛防御之力：22×1、24×1、25×1" in parse.coverage_summary(result)


def test_coverage_summary_without_paiwei_defends_has_no_buff_line():
    from arena_rank import parse

    text = parse.coverage_summary(parse.extract_from_messages(_arena_rank_messages()))
    assert "排位赛防御之力" not in text


def test_macro_flatten_repeat():
    from arena_rank import macro

    steps = macro.flatten_steps([
        {"action": "click", "x": 1, "y": 2},
        {"action": "repeat", "times": 2, "steps": [
            {"action": "click", "x": 3, "y": 4},
            {"action": "wait", "delay_ms": 10},
        ]},
    ])
    assert len(steps) == 5
    assert sum(1 for step in steps if step["action"] == "click") == 3
    with pytest.raises(ValueError):
        macro.flatten_steps([{"action": "repeat", "times": 3,
                             "steps": [{"action": "wait"}],
                             "limit": 1}], limit=2)


def test_make_macro_builds_rows_and_pages():
    from arena_rank import make_macro

    spec = {
        "name": "test",
        "points": {"defend": [100, 200], "defend_dy": 30, "close": [900, 50], "next": [800, 500]},
        "timing": {"open_ms": 10, "after_close_ms": 20, "after_next_ms": 30},
        "plan": [
            {"kind": "rows", "count": 2, "note": "置顶"},
            {"kind": "next"},
            {"kind": "rows", "count": 3},
        ],
    }
    built = make_macro.build_steps(spec, client_size=[960, 540])
    assert built["client_size"] == [960, 540]
    clicks = [step for step in built["steps"] if step["action"] == "click"]
    # 2 行 + 1 下一页 + 3 行 = 6 次点击；其中行点击各带一次关闭，所以行点击 5 次、关闭 5 次
    row_clicks = [step for step in clicks if "查看守阵" in (step.get("note") or "")]
    assert len(row_clicks) == 5
    assert row_clicks[1]["y"] == 230
    next_clicks = [step for step in clicks if "下一页" in (step.get("note") or "")]
    assert len(next_clicks) == 1
    with pytest.raises(ValueError):
        make_macro.build_steps({"plan": [{"kind": "rows", "count": 1}]})


def test_parse_real_capture_if_present():
    """主仓库 capture/ 里有 2026-10-12 的竞技场对手抓包时，做一次真实解析回归。"""
    from arena_rank import parse

    pcap = os.path.join(ROOT, "capture", "roster-20261012-122454.pcapng")
    if not os.path.exists(pcap):
        pytest.skip("没有 capture/roster-20261012-122454.pcapng（抓包含账号数据，不入库）")
    messages, _warnings, _incomplete = parse.decode_pcap(pcap, [8000, 8001])
    result = parse.extract_from_messages(messages)
    defends = result["arena"]["defends"]
    assert defends, "真实抓包里应当能解出一条 16_24_F 守阵"
    assert defends[0]["formation"]["ps"]
    assert len(defends[0]["pets"]) == 7


def _arena_entry(rank, username):
    """按 16_24_O 的确切条目格式（'|' 分隔 10 字段）造一条。"""
    return "|".join([str(rank), username, "昵称%d" % rank, "1,2,3", "3", "77",
                     "联盟%d" % rank, "9", "card%d" % rank, "500000"])


def test_arena_16_24_o_exact_schema():
    """16_24_O：p.z.ext10 / ext11_50 / ext51_100 三条 '#' 串，条目 '|' 分隔 10 字段。"""
    from arena_rank import parse

    ext10 = "#".join(_arena_entry(rank, "u%d" % rank) for rank in range(1, 11))
    ext11_50 = "#".join(_arena_entry(rank, "u%d" % rank) for rank in range(11, 51))
    ext51_100 = "#".join(_arena_entry(rank, "u%d" % rank) for rank in range(51, 101))
    messages = [
        {"_cmd": "16_24_O",
         "p": {"z": {"zi": 123, "ext10": ext10, "ext11_50": ext11_50, "ext51_100": ext51_100}}},
        {"_cmd": "16_24_F", "p": {"uid": 1001, "n": "u37",
                                  "cf": {"ps": "1,2", "zdl": 123456}, "cl": [{"id": 1}]}},
    ]
    result = parse.extract_from_messages(messages)
    lists = result["arena"]["rank_lists"]
    assert len(lists) == 1
    entries = lists[0]["entries"]
    assert len(entries) == 100
    assert [entry["rank"] for entry in entries] == list(range(1, 101))
    assert entries[0]["username"] == "u1"
    assert entries[0]["nick_name"] == "昵称1"
    assert entries[36]["username"] == "u37"
    assert entries[99]["ever_max_zdl"] == 500000
    assert lists[0]["meta"]["z.zi"] == 123
    defends = result["arena"]["defends"]
    assert len(defends) == 1
    assert defends[0]["name"] == "u37"
    assert defends[0]["context"] == 0
    assert defends[0]["rank"] == 37
    assert "榜单 100 人" in parse.coverage_summary(result)


def test_qc_16_6_10_exact_schema_pages():
    """16_6_10：p.rl 每页 4 条（n/name/sc/wr/s/isk），名次按页顺序累计。"""
    from arena_rank import parse

    def page(start):
        return {"_cmd": "16_6_10", "p": {"ur": 1115, "s": 2340, "rl": [
            {"n": "q%d" % index, "name": "昵称%d" % index, "sc": 2000 - index,
             "wr": 0.5, "s": 300, "isk": 1}
            for index in range(start, start + 4)
        ]}}

    messages = [page(1), page(5),
                {"_cmd": "16_6_2", "p": {"n": "q5", "cf": {"ps": "3,4"},
                                         "cl": [{"id": index} for index in range(1, 8)]}}]
    result = parse.extract_from_messages(messages)
    lists = result["qc"]["rank_lists"]
    assert len(lists) == 2
    assert [entry["rank"] for entry in lists[0]["entries"]] == [1, 2, 3, 4]
    assert [entry["rank"] for entry in lists[1]["entries"]] == [5, 6, 7, 8]
    assert lists[1]["entries"][0]["username"] == "q5"
    assert lists[1]["entries"][0]["nick_name"] == "昵称5"
    defends = result["qc"]["defends"]
    assert len(defends) == 1
    assert defends[0]["context"] == 1
    assert defends[0]["rank"] == 5
    assert len(defends[0]["pets"]) == 7


def test_validate_expected_and_coverage_total():
    """目标核对清单：按目标人数检查榜单/守阵条数；覆盖统计带合计行。"""
    from arena_rank import parse

    messages = [
        {"_cmd": "16_24_O",
         "p": {"z": {"ext10": "#".join(_arena_entry(rank, "u%d" % rank) for rank in range(1, 11)),
                     "ext11_50": "#".join(_arena_entry(rank, "u%d" % rank) for rank in range(11, 51)),
                     "ext51_100": "#".join(_arena_entry(rank, "u%d" % rank) for rank in range(51, 101))}}},
        {"_cmd": "16_24_F", "p": {"uid": 1, "n": "u1", "cf": {"ps": "1"}, "cl": [{"id": 1}]}},
    ]
    result = parse.extract_from_messages(messages)
    checks = parse.validate_expected(result, arena_top=1)
    assert len(checks) == 3
    assert all(ok for ok, _text in checks)
    checks_large = parse.validate_expected(result, arena_top=200)
    assert any(not ok for ok, _text in checks_large)
    summary = parse.coverage_summary(result)
    assert "合计：" in summary
    assert "竞技场榜单 100 人" in summary


def test_mem_merge_union_by_name_and_missing_ranks():
    """多次内存采集结果按玩家名合并，并报告缺失名次。"""
    from arena_rank import mem_merge

    results = [
        ("a.json", {"job": {"mode": "arena", "field": "classic", "zone": 1, "top": 3},
                    "arena": {"defends": [{"name": "A", "rank": 1},
                                          {"name": "B", "rank": 2}]}}),
        ("b.json", {"job": {"mode": "arena", "field": "classic", "zone": 1, "top": 3},
                    "arena": {"defends": [{"name": "B", "rank": 2},
                                          {"name": "C", "rank": 3}]}}),
        ("c.json", {"job": {"mode": "paiwei", "top": 2},
                    "qc": {"defends": [{"name": "Q1", "rank": 1}]}}),
    ]
    merged, report = mem_merge.merge(results)
    assert len(merged["arena"]["classic-zone1"]["defends"]) == 3
    assert any("3/3 条守阵" in line for line in report)
    assert any("完整" in line for line in report)
    assert merged["paiwei"]["paiwei"]["defends"]["Q1"]["rank"] == 1
    assert any("缺名次 [2]" in line for line in report)


def test_mem_merge_carries_paiwei_buff_id():
    """合并两份排位数据：优先的那份没有防御之力时带上另一份的；两份不同以优先的为准。"""
    from arena_rank import mem_merge

    def rank_data(defend):
        return {"job": {"mode": "paiwei", "top": 3}, "qc": {"defends": [defend]}}

    first = rank_data({"name": "Q1", "rank": 1, "rank_source": "rank_list"})
    second = rank_data({"name": "Q1", "rank": 2, "rank_source": "click_plan", "buff_id": 25})
    merged, _report = mem_merge.merge([("a.json", first), ("b.json", second)])
    chosen = merged["paiwei"]["paiwei"]["defends"]["Q1"]
    assert chosen["rank"] == 1 and chosen["buff_id"] == 25
    assert "buff_id" not in first["qc"]["defends"][0], "不改输入"

    first = rank_data({"name": "Q1", "rank": 1, "rank_source": "rank_list", "buff_id": 22})
    merged, _report = mem_merge.merge([("a.json", first), ("b.json", second)])
    assert merged["paiwei"]["paiwei"]["defends"]["Q1"]["buff_id"] == 22


def test_mem_capture_recover_frame_with_injected_decoder():
    """内存采集的核心纯函数：从内存片段里按帧头回溯出完整帧（注入假解码器，不依赖真实进程）。"""
    import struct

    from arena_rank import mem_capture

    body = b"\x0a" + b"\x00" * 20 + b"16_24_F" + b"\x00" * 5
    frame = struct.pack(">I", len(body) + 1) + b"\x01" + body
    buffer = b"junk-data" * 200 + frame + b"tail-data" * 200
    hit = buffer.find(b"16_24_F")

    def fake_decode(raw):
        if raw[:1] == b"\x0a":
            return {"_cmd": "16_24_F"}
        raise ValueError("不是帧")

    recovered = mem_capture.recover_frame(buffer, hit, decode_fn=fake_decode)
    assert recovered == frame
    items = mem_capture.scan_buffer(buffer, decode_fn=fake_decode)
    assert len(items) == 1
    assert items[0]["command"] == "16_24_F"
    assert items[0]["frame"] == frame


def test_plan_arena_ranks_fill_and_paiwei_fill():
    """补漏计划：只点指定名次，页数按名次换算。"""
    from arena_rank import sweep, ui

    arena_plan = sweep.plan_arena_ranks("classic", 1, [3, 7, 12])
    actions = _plan_clicks(arena_plan)
    # 导航 5 + 第3名 2 + 打开更多排名 1 + 第7名 2 + 第12名 2 + 收尾 3
    assert len(actions) == 15
    notes = [step.get("note") for step in actions]
    assert "查看第 3 名守阵" in notes and "查看第 7 名守阵" in notes
    assert "查看第 12 名守阵" in notes
    third = [step for step in actions if step.get("note") == "查看第 3 名守阵"][0]
    assert (third["x"], third["y"]) == ui.ARENA_TOP_DEFEND_CELLS[1]
    seventh = [step for step in actions if step.get("note") == "查看第 7 名守阵"][0]
    assert (seventh["x"], seventh["y"]) == (ui.ARENA_GRID_XS[1], ui.ARENA_GRID_YS[0])

    paiwei_plan = sweep.plan_paiwei_ranks([2, 5, 9])
    actions = _plan_clicks(paiwei_plan)
    # 导航 3 + 第2名 2 + 翻到第2页 1 + 第5名 2 + 翻到第3页 1 + 第9名 2 + 收尾 2
    assert len(actions) == 13
    assert len([step for step in paiwei_plan if step["kind"] == "page"]) == 2


def _plan_clicks(plan):
    return [step for step in plan if step["kind"] in ("click", "page")]


def test_plan_arena_top50_counts_and_coordinates():
    from arena_rank import sweep, ui

    plan = sweep.plan_arena("legend", 1, 50)
    clicks = _plan_clicks(plan)
    # 导航 5 次 + 前 5 名 10 次 + 更多排名 1 次 + 翻页 4 次 + 45 名 90 次 + 收尾 3 次
    assert len(clicks) == 113
    for step in clicks:
        assert 0 <= step["x"] < ui.VIEWPORT[0]
        assert 0 <= step["y"] < ui.VIEWPORT[1]
    expects = [step.get("expect") for step in clicks]
    assert "arena" in expects and "arena_rank" in expects
    assert "arena_detail" in expects and "arena_defend" in expects
    assert expects.count("arena_defend") == 50
    page_steps = [step for step in plan if step["kind"] == "page"]
    assert len(page_steps) == 4
    assert all(step.get("indicator") for step in page_steps)
    assert all(step.get("expect") == "arena_more" for step in page_steps)    # 起点必须在大厅点「每周竞技」
    assert (clicks[0]["x"], clicks[0]["y"]) == ui.LOBBY_WEEKLY_ARENA


def test_plan_arena_small_top_only_first_five():
    from arena_rank import sweep

    plan = sweep.plan_arena("classic", 2, 5)
    assert len(_plan_clicks(plan)) == 18
    assert all(step.get("expect") != "arena_defend" for step in plan[len(plan) - 3:])


def test_plan_paiwei_top100_counts_and_coordinates():
    from arena_rank import sweep, ui

    plan = sweep.plan_paiwei(100)
    clicks = _plan_clicks(plan)
    # 导航 3 次 + 100 守阵 + 100 关闭 + 24 次翻页 + 收尾 2 次
    assert len(clicks) == 229
    assert [step.get("expect") for step in clicks].count("paiwei_defend") == 100
    page_steps = [step for step in plan if step["kind"] == "page"]
    assert len(page_steps) == 24
    assert all(step.get("expect") == "paiwei_rank" for step in page_steps)
    for step in clicks:
        assert 0 <= step["x"] < ui.VIEWPORT[0]
        assert 0 <= step["y"] < ui.VIEWPORT[1]


def test_run_plan_dry_run_does_not_touch_window():
    from arena_rank import sweep

    plan = sweep.plan_arena("classic", 1, 5)
    executed, failures = sweep.run_plan(plan, dry_run=True, log=lambda _message: None)
    assert (executed, failures) == (0, 0)


def test_state_probes_loaded():
    from arena_rank import ui

    for state in ("lobby", "arena", "arena_rank", "arena_detail", "arena_defend",
                  "arena_more", "paiwei_main", "paiwei_rank", "paiwei_defend",
                  "player_info"):
        assert state in ui.STATE_PROBES, "缺少界面指纹：%s" % state
        assert len(ui.STATE_PROBES[state]) >= 3


def test_sweep_all_jobs():
    from arena_rank import sweep_all

    jobs = sweep_all.build_jobs(None, 50, 100)
    names = [job["name"] for job in jobs]
    assert len(jobs) == 7
    assert "竞技场-经典-战区1" in names
    assert "竞技场-传奇-战区3" in names
    assert names[-1].startswith("排位赛")
    assert sweep_all.build_jobs("paiwei", 50, 100)[0]["mode"] == "paiwei"
    assert len(sweep_all.build_jobs("classic", 50, 100)) == 3


def test_background_activate_posts_activate_and_focus(monkeypatch):
    """后台点击前的伪激活：只投递 WM_ACTIVATE + WM_SETFOCUS，不碰真实前台。"""
    from arena_rank import ui

    posted = []

    class FakeUser32(object):
        @staticmethod
        def PostMessageW(hwnd, message, wparam, lparam):
            posted.append((hwnd, message, wparam, lparam))
            return 1

    monkeypatch.setattr(ui, "user32", FakeUser32)
    ui.background_activate(1234)
    assert posted == [(1234, ui.WM_ACTIVATE, ui.WA_ACTIVE, 0),
                      (1234, ui.WM_SETFOCUS, 0, 0)]


def test_mem_auto_build_jobs_full_or_fill():
    """自动补漏：缺一半以上就整区重扫，缺得少就只补名次。"""
    from arena_rank import mem_auto

    gaps = [
        {"mode": "arena", "field": "classic", "zone": 1, "top": 50,
         "missing": list(range(1, 51))},
        {"mode": "arena", "field": "legend", "zone": 2, "top": 50,
         "missing": [3, 7, 12]},
        {"mode": "paiwei", "top": 100, "missing": list(range(1, 101))},
    ]
    jobs = mem_auto.build_jobs(gaps)
    assert len(jobs) == 3
    assert jobs[0] == ["--mode", "arena", "--field", "classic", "--zone", "1",
                       "--top", "50"]
    assert jobs[1][:8] == ["--mode", "arena", "--field", "legend", "--zone", "2",
                           "--top", "50"]
    assert jobs[1][8] == "--ranks" and jobs[1][9] == "3,7,12"
    assert jobs[2] == ["--mode", "paiwei", "--top", "100"]


def test_mem_sweep_rank_map_from_qc_pages():
    """排位赛排行榜按「第几页」还原每个玩家的名次，用于给守阵关联名次。"""
    from arena_rank import mem_sweep

    class Args(object):
        mode = "paiwei"
        field = None
        zone = None

    records = [
        {"_cmd": "16_6_10", "_page": 1,
         "p": {"rl": [{"n": "a"}, {"n": "b"}, {"n": "c"}, {"n": "d"}]}},
        {"_cmd": "16_6_10", "_page": 2,
         "p": {"rl": [{"n": "e"}, {"n": "f"}, {"n": "g"}, {"n": "h"}]}},
    ]
    rank_map = mem_sweep._build_rank_map(records, Args())
    assert rank_map["a"] == 1
    assert rank_map["d"] == 4
    assert rank_map["e"] == 5
    assert rank_map["h"] == 8


def test_mem_sweep_apply_ranks_matches_by_name():
    """有排行榜时按玩家名挂名次；没有排行榜时按点击计划顺序兜底。"""
    from arena_rank import mem_sweep

    class Args(object):
        mode = "arena"
        field = "classic"
        zone = 1

    result = {"arena": {"defends": [{"name": "u7"}, {"name": "u2"}],
                        "rank_lists": []},
              "qc": {"defends": [], "rank_lists": []}}
    records = [
        {"_cmd": "16_24_O",
         "p": {"z": {"ext10": "#".join(_arena_entry(rank, "u%d" % rank)
                                       for rank in range(1, 11))}}},
        {"_cmd": "16_24_F", "p": {"n": "u7"}, "_plan_rank": 1},
        {"_cmd": "16_24_F", "p": {"n": "u2"}, "_plan_rank": 2},
    ]
    assigned = mem_sweep._apply_ranks(result, records, Args())
    assert assigned == 2
    by_name = {defend["name"]: defend for defend in result["arena"]["defends"]}
    assert by_name["u7"]["rank"] == 7 and by_name["u7"]["rank_source"] == "rank_list"
    assert by_name["u2"]["rank"] == 2


def test_mem_sweep_apply_ranks_falls_back_to_click_plan():
    from arena_rank import mem_sweep

    class Args(object):
        mode = "arena"
        field = "classic"
        zone = 1

    result = {"arena": {"defends": [{"name": "x"}, {"name": "y"}],
                        "rank_lists": []},
              "qc": {"defends": [], "rank_lists": []}}
    records = [
        {"_cmd": "16_24_F", "p": {"n": "x"}, "_plan_rank": 1},
        {"_cmd": "16_24_F", "p": {"n": "y"}, "_plan_rank": 2},
    ]
    assigned = mem_sweep._apply_ranks(result, records, Args())
    assert assigned == 2
    ranks = [defend["rank"] for defend in result["arena"]["defends"]]
    assert ranks == [1, 2]
    assert result["arena"]["rank_lists"], "应合成一个榜单保证覆盖统计完整"


# ---------------------------------------------------------------------------
# rank_capture：job/source 落盘、--ranks 计划（纯函数，不抓包不点击）
# ---------------------------------------------------------------------------


def test_rank_capture_build_job_names_and_defaults():
    from arena_rank import rank_capture

    job = rank_capture.build_job("arena", "classic", 1, 5)
    assert job == {"name": "竞技场-经典-战区1", "mode": "arena",
                   "field": "classic", "zone": 1, "top": 5}
    assert rank_capture.build_job("arena", "legend", 3, None)["name"] == "竞技场-传奇-战区3"
    assert rank_capture.build_job("arena", "classic", 1, None)["top"] == 50
    assert rank_capture.build_job("paiwei", None, None, None)["top"] == 100

    fill = rank_capture.build_job("arena", "classic", 1, None, [3, 7, 12])
    assert fill["name"] == "竞技场-经典-战区1-补漏"
    assert fill["top"] == 50
    assert fill["ranks"] == [3, 7, 12]
    paiwei_fill = rank_capture.build_job("paiwei", None, None, None, [5, 9])
    assert paiwei_fill["name"] == "排位赛-传说榜-补漏"
    assert paiwei_fill["field"] is None and paiwei_fill["zone"] is None
    assert paiwei_fill["ranks"] == [5, 9]

    with pytest.raises(ValueError):
        rank_capture.build_job("arena", None, None, None)
    with pytest.raises(ValueError):
        rank_capture.build_job("arena", "classic", 4, None)


def test_rank_capture_parse_ranks_validates_range():
    from arena_rank import rank_capture

    assert rank_capture.parse_ranks(None, "arena") is None
    assert rank_capture.parse_ranks("", "arena") is None
    assert rank_capture.parse_ranks("3,7,12", "arena") == [3, 7, 12]
    assert rank_capture.parse_ranks("12，7,7", "arena") == [7, 12]   # 中文逗号 + 去重
    assert rank_capture.parse_ranks("3,,", "paiwei") == [3]
    assert rank_capture.parse_ranks("2000", "paiwei") == [2000]
    for text, mode in (("0", "arena"), ("101", "arena"), ("2001", "paiwei"),
                       ("abc", "arena"), ("3,-1", "arena")):
        with pytest.raises(ValueError):
            rank_capture.parse_ranks(text, mode)


def test_rank_capture_build_plan_uses_rank_plans():
    from arena_rank import rank_capture, sweep

    plan = rank_capture.build_plan("arena", "classic", 1, 50, [3, 7, 12])
    assert plan == sweep.plan_arena_ranks("classic", 1, [3, 7, 12])
    notes = [step.get("note") for step in plan]
    assert "查看第 3 名守阵" in notes and "查看第 12 名守阵" in notes
    assert rank_capture.build_plan("paiwei", None, None, 100, [5]) == sweep.plan_paiwei_ranks([5])
    assert rank_capture.build_plan("arena", "classic", 1, 5, None) == sweep.plan_arena("classic", 1, 5)
    assert rank_capture.build_plan("paiwei", None, None, None, None) == sweep.plan_paiwei(100)


def test_rank_capture_build_result_writes_job_and_source():
    from arena_rank import rank_capture

    job = rank_capture.build_job("arena", "classic", 1, 5)
    result = rank_capture.build_result(_arena_rank_messages(), "capture/roster-1.pcapng",
                                       [8000], incomplete=False,
                                       warnings=["解码警告"], job=job)
    assert result["source"] == "pcap"
    assert result["job"] == job
    assert result["pcap"] == "capture/roster-1.pcapng"
    assert result["ports"] == [8000]
    assert result["incomplete"] is False
    assert "解码警告" in result["warnings"]
    assert result["arena"]["defends"], "原有解析结果要保留"

    listen = rank_capture.build_result(_qc_messages(), "capture/roster-2.pcapng", [8000, 8001])
    assert listen["source"] == "pcap"
    assert "job" not in listen, "listen 只写 source，不写 job"


def test_rank_capture_write_result_and_analysis_path(tmp_path):
    from arena_rank import rank_capture

    assert (rank_capture.analysis_path("capture/roster-20261018-101010.pcapng")
            == "capture/roster-20261018-101010-rank-data.json")
    job = rank_capture.build_job("paiwei", None, None, None)
    result = rank_capture.build_result(_qc_messages(), "capture/roster-2.pcapng", [8000], job=job)
    out = os.path.join(str(tmp_path), "sub", "roster-2-rank-data.json")
    assert rank_capture.write_result(out, result) == out
    with open(out, "r", encoding="utf-8") as stream:
        loaded = json.load(stream)
    assert loaded["source"] == "pcap"
    assert loaded["job"]["name"] == "排位赛-传说榜"
    assert loaded["job"]["top"] == 100
    assert loaded["job"]["field"] is None and loaded["job"]["zone"] is None
    assert loaded["qc"]["defends"]


def test_rank_capture_auto_dry_run_with_ranks_prints_plan(capsys):
    from arena_rank import rank_capture

    assert rank_capture.main(["auto", "--mode", "arena", "--field", "classic", "--zone", "1",
                              "--ranks", "3,7,12", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "查看第 3 名守阵" in out and "查看第 12 名守阵" in out
    assert "查看第 6 名守阵" not in out
    assert "查看第 1 名守阵" not in out


def test_rank_capture_auto_dry_run_rejects_bad_arguments(capsys):
    from arena_rank import rank_capture

    assert rank_capture.main(["auto", "--mode", "arena", "--field", "classic", "--zone", "1",
                              "--ranks", "0,3", "--dry-run"]) == 2
    assert "名次" in capsys.readouterr().out
    assert rank_capture.main(["auto", "--mode", "arena", "--zone", "1", "--dry-run"]) == 2
    assert "field" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# sweep_all：解析结果带 job 与 source（抓包/点击/解码全部换成假的）
# ---------------------------------------------------------------------------


def test_sweep_all_run_one_writes_source_and_job(tmp_path, monkeypatch):
    from arena_rank import sweep_all

    pcap = os.path.join(str(tmp_path), "roster-20261018-101010.pcapng")
    etl = os.path.join(str(tmp_path), "roster-20261018-101010.etl")

    def fake_stop(etl_path, pcap_path=None, log=print):
        with open(pcap, "wb") as stream:
            stream.write(b"\x01\x02")
        return pcap

    monkeypatch.setattr(sweep_all.capture, "default_paths", lambda out_dir: (etl, pcap))
    monkeypatch.setattr(sweep_all.capture, "start_capture", lambda etl_path, ports: etl_path)
    monkeypatch.setattr(sweep_all.capture, "stop_capture", fake_stop)
    monkeypatch.setattr(sweep_all.sweep, "run_plan",
                        lambda plan, log=print, **kwargs: (1, 0))
    monkeypatch.setattr(sweep_all.parse, "decode_pcap",
                        lambda path, ports: (_arena_rank_messages(), [], False))

    job = {"name": "竞技场-经典-战区1", "mode": "arena",
           "field": "classic", "zone": 1, "top": 5}
    out_pcap, data_json, failures, duplicates = sweep_all.run_one(job, str(tmp_path), [8000])
    assert (out_pcap, failures, duplicates) == (pcap, 0, 0)
    assert data_json and os.path.exists(data_json)
    with open(data_json, "r", encoding="utf-8") as stream:
        loaded = json.load(stream)
    assert loaded["source"] == "pcap"
    assert loaded["job"] == job
    assert loaded["arena"]["defends"]


def test_sweep_all_dry_run_keeps_seven_tasks(capsys):
    from arena_rank import sweep_all

    assert sweep_all.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    for name in ("竞技场-经典-战区1", "竞技场-传奇-战区3", "排位赛"):
        assert name in out
    assert "合计 7 个战区/榜单" in out
    assert sweep_all.main(["--only", "classic", "--dry-run"]) == 0
    classic = capsys.readouterr().out
    assert "竞技场-经典-战区2" in classic
    assert "竞技场-传奇-战区1" not in classic


# ---------------------------------------------------------------------------
# fill_missing：扫描 / 缺口 / 合并 / 合并文件结构 / dry-run
# ---------------------------------------------------------------------------


def _rank_data(job, arena_defends=None, arena_ranks=None, qc_defends=None, qc_ranks=None):
    """造一份 rank-data（arena.rank_lists/defends、qc.*）；job 为 None 时不写 job。"""

    def section(defends, ranks):
        lists = []
        if ranks:
            lists.append({"order": 0, "cmd": "X", "path": [], "entries": list(ranks), "meta": {}})
        return {"rank_lists": lists, "defends": list(defends or [])}

    data = {"source": "memory",
            "arena": section(arena_defends, arena_ranks),
            "qc": section(qc_defends, qc_ranks),
            "warnings": []}
    if job:
        data["job"] = dict(job)
    return data


def _write_json(path, data):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


def test_fill_missing_scan_reads_rank_data_and_merged(tmp_path):
    from arena_rank import fill_missing

    data_dir = str(tmp_path)
    rank_data = os.path.join("deep", "mem-arena-classic-zone1-top5-rank-data.json")
    _write_json(os.path.join(data_dir, rank_data),
                _rank_data({"mode": "arena", "field": "classic", "zone": 1, "top": 5},
                           arena_defends=[{"name": "u1", "rank": 1, "order": 1}]))
    _write_json(os.path.join(data_dir, "mem-merged.json"), {
        "arena": {"classic-zone2": {"field": "classic", "zone": 2, "top": 3,
                                    "defends": {"u9": {"name": "u9", "rank": 1}}}},
        "paiwei": {"paiwei": {"top": 2, "defends": {"q1": {"name": "q1", "rank": 1}}}},
    })
    with open(os.path.join(data_dir, "broken-rank-data.json"), "w", encoding="utf-8") as stream:
        stream.write("{不是 JSON")
    _write_json(os.path.join(data_dir, "unknown-rank-data.json"), {"hello": 1})
    _write_json(os.path.join(data_dir, "notes.json"), {"hello": 1})
    _write_json(os.path.join(data_dir, "raw-messages", "0001-16_24_F.json"), {"_cmd": "16_24_F"})

    sources, warnings = fill_missing.scan(data_dir)
    assert len(sources) == 2
    by_path = dict((source["path"], source) for source in sources)
    assert by_path[rank_data]["format"] == "rank-data"
    assert by_path["mem-merged.json"]["format"] == "merged"
    keys = set()
    for source in sources:
        keys.update(source["tasks"].keys())
    assert keys == {"classic-zone1", "classic-zone2", "paiwei"}
    assert by_path["mem-merged.json"]["tasks"]["paiwei"]["top"] == 2
    text = "\n".join(warnings)
    assert "broken-rank-data.json" in text and "读不了" in text
    assert "unknown-rank-data.json" in text and "结构不认识" in text
    assert "notes.json" not in text and "0001-16_24_F.json" not in text


def test_fill_missing_scan_guesses_task_from_filename(tmp_path):
    from arena_rank import fill_missing

    data_dir = str(tmp_path)
    _write_json(os.path.join(data_dir, "mem-arena-classic-zone3-top5-rank-data.json"),
                _rank_data(None, arena_defends=[{"name": "u3", "rank": 1}]))
    _write_json(os.path.join(data_dir, "mem-paiwei-top8-rank-data.json"),
                _rank_data(None, qc_defends=[{"name": "q1", "rank": 1}]))
    _write_json(os.path.join(data_dir, "mystery-rank-data.json"),
                _rank_data(None, arena_defends=[{"name": "u1", "rank": 1}]))

    sources, warnings = fill_missing.scan(data_dir)
    found = dict((os.path.basename(source["path"]), sorted(source["tasks"].keys()))
                 for source in sources)
    assert found["mem-arena-classic-zone3-top5-rank-data.json"] == ["classic-zone3"]
    assert found["mem-paiwei-top8-rank-data.json"] == ["paiwei"]
    assert "mystery-rank-data.json" not in found
    assert any("mystery-rank-data.json" in line and "猜不出" in line for line in warnings)


def test_fill_missing_scan_keeps_top5_and_older_full_batches(tmp_path):
    """top5 试点与旧 top50 都要留给补漏合并，不能按时间顶掉。"""
    from arena_rank import fill_missing

    data_dir = str(tmp_path)
    _write_json(os.path.join(data_dir, "roster-20261018-105327-rank-data.json"),
                _rank_data({"mode": "arena", "field": "classic", "zone": 1, "top": 50},
                           arena_defends=[{"name": "旧", "rank": 1}]))
    _write_json(os.path.join(data_dir, "roster-20261024-234116-rank-data.json"),
                _rank_data({"mode": "arena", "field": "classic", "zone": 1, "top": 5},
                           arena_defends=[{"name": "新", "rank": 1}]))
    sources, _warnings = fill_missing.scan(data_dir)
    assert {source["path"] for source in sources} == {
        "roster-20261018-105327-rank-data.json", "roster-20261024-234116-rank-data.json"}


def test_fill_missing_merge_priority_and_rank_recovery():
    from arena_rank import fill_missing

    sources = [
        {"path": "a.json", "format": "rank-data", "job": None, "tasks": {"classic-zone1": {
            "top": 5,
            "ranks": [{"rank": 1, "username": "A"}, {"rank": 2, "username": "B"},
                      {"rank": 5, "username": "D"}],
            "defends": [{"name": "A", "rank": None},
                        {"name": "B", "rank": 2, "rank_source": "click_plan"},
                        {"name": "C", "rank": 4, "rank_source": "click_plan"},
                        {"name": "D", "rank": None}]}}},
        {"path": "b.json", "format": "rank-data", "job": None, "tasks": {"classic-zone1": {
            "top": 23,
            "ranks": [{"rank": 3, "username": "A", "nick_name": "甲"}],
            "defends": [{"name": "A", "rank": 3, "rank_source": "click_plan"},
                        {"name": "B", "rank": 2, "rank_source": "rank_list"},
                        {"name": "C", "rank": None}]}}},
    ]
    merged = fill_missing.merge_results(sources)
    bucket = merged["classic-zone1"]
    assert bucket["top"] == 23, "top 取各来源最大值"
    defends = bucket["defends"]
    assert defends["A"]["rank"] == 3 and defends["A"]["rank_source"] == "click_plan"
    assert defends["B"]["rank_source"] == "rank_list", "rank_list 优先于 click_plan"
    assert defends["C"]["rank"] == 4, "rank 非空优先，不被后面的空 rank 覆盖"
    assert defends["D"]["rank"] == 5, "rank 为空时按玩家名去榜单里找回"
    assert defends["D"]["rank_source"] == "rank_list"
    assert bucket["sources"] == ["a.json", "b.json"]


def test_fill_missing_merge_carries_paiwei_buff_id():
    """补漏合并：选中的旧版本没有防御之力时，把被淘汰那份的 buff_id 带过来（不改输入）。"""
    from arena_rank import fill_missing

    def source(path, defend):
        return {"path": path, "format": "rank-data", "job": None,
                "tasks": {"paiwei": {"top": 3, "ranks": [], "defends": [defend]}}}

    merged = fill_missing.merge_results([
        source("a.json", {"name": "Q1", "rank": 1, "rank_source": "rank_list"}),
        source("b.json", {"name": "Q1", "rank": 2, "rank_source": "click_plan", "buff_id": 25}),
    ])
    chosen = merged["paiwei"]["defends"]["Q1"]
    assert chosen["rank"] == 1 and chosen["buff_id"] == 25
    assert fill_missing.build_merged(merged)["paiwei"]["paiwei"]["defends"]["Q1"]["buff_id"] == 25
    # 两份都有且不同：以优先的那份为准
    merged = fill_missing.merge_results([
        source("a.json", {"name": "Q1", "rank": 1, "rank_source": "rank_list", "buff_id": 22}),
        source("b.json", {"name": "Q1", "rank": 2, "rank_source": "click_plan", "buff_id": 25}),
    ])
    assert merged["paiwei"]["defends"]["Q1"]["buff_id"] == 22


def test_fill_missing_gaps_cover_seven_tasks():
    from arena_rank import fill_missing

    assert len(fill_missing.TASKS) == 7
    names = [task["name"] for task in fill_missing.TASKS]
    assert names[0] == "经典·战区1（希望）"
    assert "传奇·战区3（誓约）" in names
    assert names[-1] == "排位赛·传说榜"

    merged = fill_missing.merge_results([
        {"path": "a.json", "format": "rank-data", "job": None, "tasks": {"classic-zone1": {
            "top": 5, "ranks": [],
            "defends": [{"name": "A", "rank": 1}, {"name": "B", "rank": 2}]}}},
    ])
    gap_list = fill_missing.gaps(merged)
    assert [gap["key"] for gap in gap_list] == [task["key"] for task in fill_missing.TASKS]
    assert gap_list[0]["top"] == 5
    assert gap_list[0]["have"] == [1, 2]
    assert gap_list[0]["missing"] == [3, 4, 5]
    others = dict((gap["key"], gap) for gap in gap_list)
    assert others["classic-zone2"]["top"] == 50
    assert others["classic-zone2"]["missing"] == list(range(1, 51))
    assert others["paiwei"]["top"] == 100
    assert others["paiwei"]["missing"] == list(range(1, 101))


def test_fill_missing_build_merged_matches_mem_merge(tmp_path):
    from arena_rank import fill_missing, mem_merge

    data_dir = str(tmp_path)
    files = [
        ("a-rank-data.json",
         _rank_data({"mode": "arena", "field": "classic", "zone": 1, "top": 5},
                    arena_defends=[{"name": "A", "rank": 1, "rank_source": "click_plan"},
                                   {"name": "B", "rank": 2, "rank_source": "click_plan"}],
                    arena_ranks=[{"rank": 1, "username": "A"}, {"rank": 2, "username": "B"}])),
        ("b-rank-data.json",
         _rank_data({"mode": "arena", "field": "classic", "zone": 1, "top": 8},
                    arena_defends=[{"name": "B", "rank": 2, "rank_source": "rank_list"},
                                   {"name": "C", "rank": 3, "rank_source": "click_plan"}])),
        ("c-rank-data.json",
         _rank_data({"mode": "arena", "field": "legend", "zone": 3, "top": 3},
                    arena_defends=[{"name": "D", "rank": 1, "rank_source": "click_plan"}])),
        ("d-rank-data.json",
         _rank_data({"mode": "paiwei", "top": 4},
                    qc_defends=[{"name": "Q", "rank": 1, "rank_source": "click_plan"},
                                {"name": "R", "rank": 2, "rank_source": "click_plan"}])),
    ]
    results = []
    for name, data in files:
        _write_json(os.path.join(data_dir, name), data)
        results.append((name, data))

    sources, _warnings = fill_missing.scan(data_dir)
    built = fill_missing.build_merged(fill_missing.merge_results(sources))
    expected, _report = mem_merge.merge(results)
    assert built == expected, "arena-merged.json 结构必须与 mem_merge 输出一致"
    assert set(built["arena"]) == {"classic-zone1", "legend-zone3"}
    assert set(built["paiwei"]) == {"paiwei"}
    assert built["arena"]["classic-zone1"]["top"] == 8
    assert built["arena"]["classic-zone1"]["field"] == "classic"
    assert built["arena"]["classic-zone1"]["zone"] == 1
    assert built["paiwei"]["paiwei"]["top"] == 4
    assert set(built["paiwei"]["paiwei"]["defends"]) == {"Q", "R"}


def test_fill_missing_report_lines_and_click_counts():
    from arena_rank import fill_missing

    merged = fill_missing.merge_results([
        {"path": "a.json", "format": "rank-data", "job": None, "tasks": {"classic-zone1": {
            "top": 5, "ranks": [],
            "defends": [{"name": "A", "rank": 1}, {"name": "B", "rank": 2}]}}},
    ])
    gap_list = fill_missing.gaps(merged)
    counts = dict((gap["key"], fill_missing.click_count(gap))
                  for gap in gap_list if gap["missing"])
    assert counts["classic-zone1"] == 14          # 导航 5 + 3 名 × 2 + 收尾 3
    assert counts["paiwei"] == 229                # 与 plan_paiwei(100) 的点击数一致
    text = "\n".join(fill_missing.report(gap_list, counts))
    assert "经典·战区1（希望）：已抓 2/5，缺名次 3~5，将执行 14 次点击" in text
    assert "排位赛·传说榜：已抓 0/100，缺名次 1~100，将执行 229 次点击" in text
    assert "合计：覆盖 2/355 条守阵，缺 353 条" in text
    assert "将执行" not in "\n".join(fill_missing.report(gap_list))


def test_fill_missing_apply_ranks_by_name_and_click_order():
    from arena_rank import fill_missing

    result = {
        "arena": {"rank_lists": [{"entries": [{"rank": 7, "username": "u7"}]}],
                  "defends": [{"order": 10, "name": "u7"},
                              {"order": 11, "name": "u2"},
                              {"order": 12, "name": "u3"}]},
        "qc": {"rank_lists": [], "defends": []},
    }
    stats = fill_missing.apply_ranks(result, "arena", "classic", 2, [2, 7])
    by_name = dict((item["name"], item) for item in result["arena"]["defends"])
    assert by_name["u7"]["rank"] == 7 and by_name["u7"]["rank_source"] == "rank_list"
    assert by_name["u2"]["rank"] == 2 and by_name["u2"]["rank_source"] == "click_plan"
    assert by_name["u3"].get("rank") is None
    assert stats == {"rank_list": 1, "click_plan": 1, "unranked": 1}
    for item in result["arena"]["defends"]:
        assert item["mode"] == "arena" and item["field"] == "classic" and item["zone"] == 2

    paiwei = {"qc": {"rank_lists": [], "defends": [{"order": 1, "name": "q5"}]},
              "arena": {"rank_lists": [], "defends": []}}
    stats = fill_missing.apply_ranks(paiwei, "paiwei", None, None, [5])
    assert paiwei["qc"]["defends"][0]["rank"] == 5
    assert paiwei["qc"]["defends"][0]["mode"] == "paiwei"
    assert "field" not in paiwei["qc"]["defends"][0]
    assert stats == {"rank_list": 0, "click_plan": 1, "unranked": 0}


def test_fill_missing_apply_ranks_ignores_out_of_plan_rank_list():
    """排位赛只翻到第 2 页时 parse 的名次从 1 开始累计（错位）：不在本次点击名单里的
    榜单名次不能信，要退回点击顺序。"""
    from arena_rank import fill_missing

    result = {"qc": {"rank_lists": [{"entries": [{"rank": 1, "username": "q5"},
                                                  {"rank": 2, "username": "q9"}]}],
                     "defends": [{"order": 1, "name": "q5"}, {"order": 2, "name": "q9"}]},
              "arena": {"rank_lists": [], "defends": []}}
    stats = fill_missing.apply_ranks(result, "paiwei", None, None, [5, 9])
    by_name = dict((item["name"], item) for item in result["qc"]["defends"])
    assert by_name["q5"]["rank"] == 5 and by_name["q5"]["rank_source"] == "click_plan"
    assert by_name["q9"]["rank"] == 9 and by_name["q9"]["rank_source"] == "click_plan"
    assert stats == {"rank_list": 0, "click_plan": 2, "unranked": 0}


def test_fill_missing_dry_run_writes_nothing(tmp_path, capsys):
    from arena_rank import fill_missing

    data_dir = str(tmp_path)
    _write_json(os.path.join(data_dir, "a-rank-data.json"),
                _rank_data({"mode": "arena", "field": "classic", "zone": 1, "top": 3},
                           arena_defends=[{"name": "A", "rank": 1}, {"name": "B", "rank": 2}]))
    before = sorted(os.listdir(data_dir))
    assert fill_missing.main(["--data", data_dir, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "读取 1 份采集数据" in out
    assert "经典·战区1（希望）：已抓 2/3，缺名次 3，将执行 10 次点击" in out
    assert "排位赛·传说榜：已抓 0/100" in out
    assert "--dry-run" in out
    assert sorted(os.listdir(data_dir)) == before, "dry-run 不能写文件"


def _patch_fill_runtime(monkeypatch, data_dir, pcap_path, decode_fn):
    """把补漏运行要用到的抓包/点击/解码全换成假的（decode_fn(path, ports) → (messages, warnings, incomplete)）。"""
    from arena_rank import capture as capture_module
    from arena_rank import parse, sweep

    monkeypatch.setattr(capture_module, "is_admin", lambda: True)
    monkeypatch.setattr(capture_module, "default_paths",
                        lambda out_dir: (os.path.join(data_dir, "x.etl"), pcap_path))
    monkeypatch.setattr(capture_module, "start_capture", lambda etl, ports: etl)
    monkeypatch.setattr(capture_module, "stop_capture",
                        lambda etl, pcap=None, log=print: pcap_path)
    monkeypatch.setattr(sweep, "ensure_lobby", lambda title=None, log=print, timeout=60.0: True)
    monkeypatch.setattr(sweep, "run_plan", lambda plan, log=print, **kwargs: (2, 0))
    monkeypatch.setattr(parse, "decode_pcap", decode_fn)


def _fill_messages():
    return [
        {"_cmd": "16_24_O", "p": {"z": {"ext10": "#".join(
            _arena_entry(rank, "u%d" % rank) for rank in range(1, 11))}}},
        {"_cmd": "16_24_F", "p": {"uid": 1, "n": "u2", "cf": {"ps": "1"}, "cl": [{"id": 1}]}},
        {"_cmd": "16_24_F", "p": {"uid": 2, "n": "u3", "cf": {"ps": "2"}, "cl": [{"id": 2}]}},
    ]


def test_fill_missing_run_fill_writes_fill_file(tmp_path, monkeypatch):
    """单任务补漏：抓包→解析→挂名次（榜单名字优先）→写 fill-<时间>-<task>.json。"""
    from arena_rank import fill_missing

    data_dir = str(tmp_path)
    pcap_path = os.path.join(data_dir, "roster-fake.pcapng")
    with open(pcap_path, "wb") as stream:
        stream.write(b"\x01\x02")
    _patch_fill_runtime(monkeypatch, data_dir, pcap_path,
                        lambda path, ports: (_fill_messages(), [], False))

    merged = fill_missing.merge_results([{"path": "a.json", "format": "rank-data", "job": None,
                                          "tasks": {"classic-zone1": {
                                              "top": 3, "ranks": [],
                                              "defends": [{"name": "A", "rank": 1}]}}}])
    gap_list = fill_missing.gaps(merged)
    written, warnings = fill_missing.run_fill(gap_list[:1], data_dir, [8000])
    assert warnings == []
    assert len(written) == 1
    assert written[0]["path"].startswith("fill-") and written[0]["path"].endswith("-classic-zone1.json")
    assert written[0]["tasks"]["classic-zone1"]["defends"], "写出的补漏单要能再次被合并读入"

    fill_files = [name for name in os.listdir(data_dir) if name.startswith("fill-")]
    assert len(fill_files) == 1
    with open(os.path.join(data_dir, fill_files[0]), "r", encoding="utf-8") as stream:
        fill_data = json.load(stream)
    assert fill_data["source"] == "pcap"
    assert fill_data["job"]["task"] == "classic-zone1"
    assert fill_data["job"]["ranks"] == [2, 3]
    assert fill_data["job"]["top"] == 3
    ranks = dict((item["name"], item["rank"]) for item in fill_data["arena"]["defends"])
    assert ranks == {"u2": 2, "u3": 3}


def test_fill_missing_main_writes_all_tasks_and_merged(tmp_path, monkeypatch):
    """管理员运行：7 个任务都按缺口跑（这里第一个任务抓到守阵，其余返回空）。"""
    from arena_rank import fill_missing

    data_dir = str(tmp_path)
    _write_json(os.path.join(data_dir, "a-rank-data.json"),
                _rank_data({"mode": "arena", "field": "classic", "zone": 1, "top": 3},
                           arena_defends=[{"name": "A", "rank": 1}],
                           arena_ranks=[{"rank": 1, "username": "A"}]))
    pcap_path = os.path.join(data_dir, "roster-fake.pcapng")
    with open(pcap_path, "wb") as stream:
        stream.write(b"\x01\x02")
    state = {"first": True}

    def fake_decode(path, ports):
        if state["first"]:
            state["first"] = False
            return (_fill_messages(), [], False)
        return ([], [], False)

    _patch_fill_runtime(monkeypatch, data_dir, pcap_path, fake_decode)

    assert fill_missing.main(["--data", data_dir, "--start-delay", "0"]) == 0
    fill_files = sorted(name for name in os.listdir(data_dir) if name.startswith("fill-"))
    assert len(fill_files) == 7
    for key in fill_missing.TASK_KEYS:
        assert any(name.endswith("-%s.json" % key) for name in fill_files)

    with open(os.path.join(data_dir, "arena-merged.json"), "r", encoding="utf-8") as stream:
        merged = json.load(stream)
    assert set(merged) == {"arena", "paiwei"}
    assert set(merged["arena"]) == {"classic-zone1", "classic-zone2", "classic-zone3",
                                    "legend-zone1", "legend-zone2", "legend-zone3"}
    zone1 = merged["arena"]["classic-zone1"]
    assert zone1["top"] == 3 and zone1["field"] == "classic" and zone1["zone"] == 1
    assert set(zone1["defends"]) == {"A", "u2", "u3"}
    assert zone1["defends"]["u2"]["rank"] == 2
    assert merged["paiwei"]["paiwei"]["top"] == 100
    assert merged["paiwei"]["paiwei"]["defends"] == {}


# ---------------------------------------------------------------- 没有排行榜响应时按点击顺序还原名次

def test_apply_click_plan_ranks_rebuilds_ranks_and_synthetic_list():
    """客户端缓存时抓不到 16_24_O：守阵按点击顺序编号，并合成榜单让覆盖统计可用。"""
    from arena_rank import rank_capture

    result = {"job": {"mode": "arena", "field": "classic", "zone": 1, "top": 5},
              "warnings": [],
              "arena": {"rank_lists": [], "defends": [
                  {"order": 10, "cmd": "16_24_F", "name": "u1", "rank": None},
                  {"order": 11, "cmd": "16_24_F", "name": "u2", "rank": None},
                  {"order": 12, "cmd": "16_24_F", "name": "u3", "rank": None}]},
              "qc": {"rank_lists": [], "defends": []}}
    changed, warning = rank_capture.apply_click_plan_ranks(result, "arena")
    assert changed is True and "点击顺序" in warning
    assert [item["rank"] for item in result["arena"]["defends"]] == [1, 2, 3]
    assert all(item["rank_source"] == "click_plan" for item in result["arena"]["defends"])
    lists = result["arena"]["rank_lists"]
    assert len(lists) == 1 and lists[0]["meta"]["synthetic_from_plan"] is True
    assert [entry["rank"] for entry in lists[0]["entries"]] == [1, 2, 3]
    assert [entry["username"] for entry in lists[0]["entries"]] == ["u1", "u2", "u3"]
    assert any("16_24_O" in text for text in result["warnings"])


def test_apply_click_plan_ranks_respects_given_ranks_and_real_list():
    from arena_rank import rank_capture

    result = {"job": {"mode": "paiwei", "top": 8}, "warnings": [],
              "arena": {"rank_lists": [], "defends": []},
              "qc": {"rank_lists": [], "defends": [{"name": "q3"}, {"name": "q8"}]}}
    assert rank_capture.apply_click_plan_ranks(result, "paiwei", [3, 8])[0] is True
    assert [item["rank"] for item in result["qc"]["defends"]] == [3, 8]

    # 有真实榜单时不覆盖（名次/rank_source 保持解析结果）
    real = {"job": {}, "warnings": [],
            "arena": {"rank_lists": [{"entries": [{"rank": 1, "username": "u1"}]}],
                      "defends": [{"name": "u1"}]},
            "qc": {"rank_lists": [], "defends": []}}
    assert rank_capture.apply_click_plan_ranks(real, "arena")[0] is False
    assert real["arena"]["defends"][0].get("rank") is None
    assert len(real["arena"]["rank_lists"]) == 1


def test_parse_and_report_applies_click_plan_when_no_rank_list(tmp_path, monkeypatch):
    from arena_rank import parse, rank_capture

    messages = [{"_cmd": "16_24_F", "p": {"uid": index, "n": "u%d" % index,
                                          "cf": {"ps": "1"}, "cl": [{"id": index}]}}
                for index in (1, 2)]
    monkeypatch.setattr(parse, "decode_pcap", lambda path, ports: (messages, [], False))
    pcap = os.path.join(str(tmp_path), "roster-x.pcapng")
    with open(pcap, "wb") as stream:
        stream.write(b"x")
    job = {"mode": "arena", "field": "classic", "zone": 1, "top": 2}
    out = rank_capture._parse_and_report(pcap, [8000], job=job, mode="arena")
    with open(out, "r", encoding="utf-8") as stream:
        data = json.load(stream)
    assert [item["rank"] for item in data["arena"]["defends"]] == [1, 2]
    assert data["arena"]["rank_lists"][0]["meta"]["synthetic_from_plan"] is True
    assert data["job"]["zone"] == 1


def test_validate_expected_does_not_count_click_plan_list_as_response():
    """2026-10-24 试点：没收到 16_24_O、名次按点击顺序还原，核对不能再报「收到排行榜响应」通过。"""
    from arena_rank import parse, rank_capture

    result = {"job": {"mode": "arena", "field": "classic", "zone": 1, "top": 2},
              "warnings": [],
              "arena": {"rank_lists": [], "defends": [
                  {"order": 1, "cmd": "16_24_F", "name": "u1", "rank": None},
                  {"order": 2, "cmd": "16_24_F", "name": "u2", "rank": None}]},
              "qc": {"rank_lists": [], "defends": []}}
    rank_capture.apply_click_plan_ranks(result, "arena")
    checks = parse.validate_expected(result, arena_top=2)
    response_ok, response_text = checks[0]
    assert response_ok is False
    assert "没有收到竞技场排行榜响应" in response_text
    assert "点击顺序还原 2 人" in response_text
    # 人数核对注明是还原的；守阵本身是全的：条数核对照常通过
    assert "其中 2 人按点击顺序还原" in checks[1][1]
    assert checks[-1][0] is True

    summary = parse.coverage_summary(result)
    assert "抓到守阵 0 条" not in summary
    assert "按点击顺序还原名次的守阵 2 条" in summary
    assert "没有收到排行榜响应" in summary

    qc = {"job": {"mode": "paiwei", "top": 1}, "warnings": [],
          "arena": {"rank_lists": [], "defends": []},
          "qc": {"rank_lists": [], "defends": [{"name": "q1", "rank": None}]}}
    rank_capture.apply_click_plan_ranks(qc, "paiwei")
    ok, text = parse.validate_expected(qc, qc_top=1)[0]
    assert ok is False and "没有收到排位赛传说榜响应" in text


def test_arena_close_coordinates_calibrated():
    """2026-10-18 实机校准的关闭/离开坐标（防止回退成打不到的 879,69 旧值）。"""
    from arena_rank import sweep, ui

    assert ui.ARENA_DETAIL_CLOSE == (872, 30)
    assert ui.ARENA_RANK_CLOSE == (915, 39)
    assert ui.ARENA_LEAVE == (912, 42)
    buttons = dict(sweep.STATE_CLOSE_BUTTONS)
    assert buttons["arena_detail"] == (872, 30)
    assert buttons["arena_more"] == (872, 30)
    assert buttons["arena_rank"] == (915, 39)
    assert buttons["arena"] == (912, 42)


# ---------------------------------------------------------------- 中止/连续失败后自动回大厅

def _patch_run_plan_env(monkeypatch, click_ok=False, esc_after=None, lobby_at_start=True):
    """把 run_plan 用到的窗口/状态/点击全换成假的，返回调用计数器。"""
    from arena_rank import sweep, ui, win32

    calls = {"recover": 0, "clicks": 0, "esc": 0}

    monkeypatch.setattr(ui, "game_window", lambda title=None: (11, 22, (960, 560)))
    monkeypatch.setattr(ui, "wait_until_restored",
                        lambda hwnd, timeout=600.0, log=None: True)
    monkeypatch.setattr(ui, "wait_for_state",
                        lambda hwnd, state, timeout=20.0, poll=0.45, log=None:
                        (lobby_at_start and state == "lobby", 0.0))
    monkeypatch.setattr(ui, "escape_pressed", lambda: esc_after is not None)
    monkeypatch.setattr(ui, "sleep", lambda seconds, log=None, abort_check=True: True)
    monkeypatch.setattr(ui, "save_current", lambda hwnd, state: "tmp/fake.bmp")
    monkeypatch.setattr(ui, "match_state",
                        lambda hwnd, state, pixels=None, required=4: False)
    monkeypatch.setattr(ui, "require_viewport", lambda size: None)
    monkeypatch.setattr(win32, "client_size", lambda hwnd: (960, 560))
    monkeypatch.setattr(win32, "window_title", lambda hwnd: "测试窗口")

    class FakeClicker(object):
        def __init__(self, target):
            self.target = target

        def click(self, x, y):
            calls["clicks"] += 1

    monkeypatch.setattr(ui, "Clicker", FakeClicker)
    monkeypatch.setattr(sweep, "_do_click_step",
                        lambda clicker, hwnd, step, log: (click_ok, 0.0))
    monkeypatch.setattr(sweep, "_turn_page", lambda clicker, hwnd, step, log: click_ok)
    monkeypatch.setattr(sweep, "recover_after_abort",
                        lambda *args, **kwargs: calls.__setitem__(
                            "recover", calls["recover"] + 1) or True)
    return calls


def _fake_plan(count):
    return [{"kind": "click", "x": 10, "y": 20, "wait": 0.0, "note": "步骤%d" % index,
             "expect": "arena", "retry": True, "timeout": 0.01}
            for index in range(1, count + 1)]


def test_run_plan_aborts_after_consecutive_failures_and_recovers(monkeypatch):
    """连续 3 步状态校验失败就中止（防止点击链跑偏后继续乱点），并尝试回大厅。"""
    from arena_rank import sweep

    calls = _patch_run_plan_env(monkeypatch, click_ok=False)
    executed, failures = sweep.run_plan(_fake_plan(6), log=lambda *a: None)
    assert executed == 3 and failures == 3
    assert calls["recover"] == 1


def test_run_plan_does_not_abort_on_occasional_failure(monkeypatch):
    """偶尔失败会重置连续计数：失败-成功-失败…不触发中止。"""
    from arena_rank import sweep

    calls = _patch_run_plan_env(monkeypatch, click_ok=False)
    results = iter([False, True, False, True, False, True])
    monkeypatch.setattr(sweep, "_do_click_step",
                        lambda clicker, hwnd, step, log: (next(results), 0.0))
    executed, failures = sweep.run_plan(_fake_plan(6), log=lambda *a: None,
                                        max_consecutive_failures=2)
    assert executed == 6 and failures == 3
    assert calls["recover"] == 0


def test_run_plan_saves_one_shot_set_per_state(monkeypatch, tmp_path):
    """--shot-dir：每个界面只存档一次（多帧），给「界面改版后批量重建指纹」用。"""
    from arena_rank import sweep, ui

    _patch_run_plan_env(monkeypatch, click_ok=True)
    saved = []
    monkeypatch.setattr(
        ui, "save_current",
        lambda hwnd, state, directory=None: saved.append((state, directory))
        or "%s/%s.bmp" % (directory, state))

    plan = _fake_plan(4)
    plan[0]["expect"] = "arena"
    plan[1]["expect"] = "arena"                 # 同状态第二次出现：不再重复拍
    plan[2]["expect"] = "arena_rank"
    plan[3]["expect"] = "arena_detail"
    sweep.run_plan(plan, log=lambda *a: None, shot_dir=str(tmp_path), shot_frames=2)

    assert [item[0] for item in saved] == [
        "arena", "arena-1", "arena_rank", "arena_rank-1", "arena_detail", "arena_detail-1"]
    assert all(item[1] == str(tmp_path) for item in saved)


def test_run_plan_no_verify_clicks_and_shoots_without_state_checks(monkeypatch, tmp_path):
    """--no-verify（巡游拍照）：不校验界面，按固定节奏点击 + 拍图，用于批量重建指纹。"""
    from arena_rank import sweep, ui

    calls = _patch_run_plan_env(monkeypatch, click_ok=False)
    saved = []
    sleeps = []
    monkeypatch.setattr(ui, "save_current",
                        lambda hwnd, state, directory=None: saved.append(state) or "x")
    monkeypatch.setattr(ui, "sleep", lambda seconds, log=None, abort_check=True:
                        sleeps.append(seconds) or True)

    executed, failures = sweep.run_plan(_fake_plan(2), log=lambda *a: None,
                                        shot_dir=str(tmp_path), verify=False)
    assert (executed, failures) == (2, 0)       # 不校验 → 不会因为假界面失败
    assert calls["clicks"] == 2
    assert saved == ["arena", "arena-1"]        # 同状态只拍一组
    assert sleeps                                 # 每步都有固定等待


def test_run_plan_shots_for_steps_without_expect(monkeypatch, tmp_path):
    """没有预期界面的步骤（比如「打开菜单」）用 step-NN 命名，别污染成状态名。"""
    from arena_rank import sweep, ui

    _patch_run_plan_env(monkeypatch, click_ok=True)
    saved = []
    monkeypatch.setattr(ui, "save_current",
                        lambda hwnd, state, directory=None: saved.append(state) or "x")
    plan = _fake_plan(1)
    plan[0].pop("expect")
    sweep.run_plan(plan, log=lambda *a: None, shot_dir=str(tmp_path))
    assert saved == ["step-01", "step-01-1"]


def test_run_plan_names_failed_step_shots_as_unknown(monkeypatch, tmp_path):
    """校验失败的步骤也可能拍到目标界面，但不能冒充好样本：文件名带 unknown-步骤号。"""
    from arena_rank import sweep, ui

    _patch_run_plan_env(monkeypatch, click_ok=False)
    saved = []
    monkeypatch.setattr(ui, "save_current",
                        lambda hwnd, state, directory=None: saved.append(state) or "x")
    sweep.run_plan(_fake_plan(1), log=lambda *a: None, shot_dir=str(tmp_path))
    assert saved == ["unknown-01-arena", "unknown-01-arena-1"]


def test_run_plan_without_shot_dir_takes_no_screenshots(monkeypatch):
    from arena_rank import sweep, ui

    _patch_run_plan_env(monkeypatch, click_ok=True)
    saved = []
    monkeypatch.setattr(
        ui, "save_current",
        lambda hwnd, state, directory=None: saved.append(state) or None)
    sweep.run_plan(_fake_plan(2), log=lambda *a: None)
    assert saved == []


def test_run_plan_survives_screenshot_failure(monkeypatch, tmp_path):
    """截图失败只记日志，不影响点击流程。"""
    from arena_rank import sweep, ui

    calls = _patch_run_plan_env(monkeypatch, click_ok=True)

    def boom(hwnd, state, directory=None):
        raise OSError("磁盘满了")

    monkeypatch.setattr(ui, "save_current", boom)
    executed, failures = sweep.run_plan(_fake_plan(2), log=lambda *a: None,
                                        shot_dir=str(tmp_path))
    assert executed == 2 and failures == 0


def test_run_plan_esc_aborts_and_recovers(monkeypatch):
    """ESC 中止时也尽力清场回大厅。"""
    from arena_rank import sweep, ui

    calls = _patch_run_plan_env(monkeypatch, click_ok=True)
    monkeypatch.setattr(ui, "escape_pressed", lambda: True)
    executed, _failures = sweep.run_plan(_fake_plan(3), log=lambda *a: None)
    assert executed == 0
    assert calls["recover"] == 1


def test_recover_after_abort_skips_when_already_lobby(monkeypatch):
    from arena_rank import sweep, ui

    called = {"lobby": 0}
    monkeypatch.setattr(ui, "game_window", lambda title=None: (11, 22, (960, 560)))
    monkeypatch.setattr(ui, "match_state",
                        lambda hwnd, state, pixels=None, required=4: state == "lobby")
    monkeypatch.setattr(sweep, "ensure_lobby",
                        lambda *a, **k: called.__setitem__("lobby", called["lobby"] + 1) or True)
    assert sweep.recover_after_abort(log=lambda *a: None) is True
    assert called["lobby"] == 0


def test_recover_after_abort_cleans_unknown_page(monkeypatch):
    """停在未知页面（例如误点进精英关卡）时调用 ensure_lobby 清场。"""
    from arena_rank import sweep, ui

    monkeypatch.setattr(ui, "game_window", lambda title=None: (11, 22, (960, 560)))
    monkeypatch.setattr(ui, "match_state",
                        lambda hwnd, state, pixels=None, required=4: False)
    monkeypatch.setattr(sweep, "ensure_lobby", lambda *a, **k: True)
    assert sweep.recover_after_abort(log=lambda *a: None) is True
    assert sweep.recover_after_abort(log=lambda *a: None) is True


# ---------------------------------------------------------------- 16_24_O 实抓字段：username 是 UID

def test_16_24_o_links_defend_by_nick_name_when_username_is_uid():
    """实抓 2026-10-18：16_24_O 条目 `username` 是数字 UID、玩家名在 `nick_name`（名片末段同），
    守阵消息 `n` 是昵称，必须按昵称关联名次（此前只比 username，5 条守阵全挂不上 rank）。"""
    from arena_rank import parse

    entries = []
    for rank in range(1, 11):
        entries.append("|".join([
            str(rank), str(100000 + rank), "玩家%d" % rank, "1,2,3", "6", "7",
            "联盟%d" % rank, "9", "100@称号@%d@玩家%d" % (100000 + rank, rank)]))
    messages = [
        {"_cmd": "16_24_O", "p": {"z": {"ext10": "#".join(entries)}}},
        {"_cmd": "16_24_F", "p": {"uid": 1, "n": "玩家7", "cf": {"ps": "1"},
                                  "cl": [{"id": 1}]}},
    ]
    result = parse.extract_from_messages(messages)
    defend = result["arena"]["defends"][0]
    assert defend["rank"] == 7
    assert defend["rank_source"] == "rank_list"
    assert defend["context"] == 0


# ---------------------------------------------------------------- 重复守阵去重（更多排名翻页客户端 bug）

def test_dedupe_defends_removes_repeated_players_and_warns():
    from arena_rank import rank_capture

    result = {
        "arena": {"rank_lists": [], "defends": [
            {"uid": 1, "name": "甲"}, {"uid": 2, "name": "乙"},
            {"uid": 1, "name": "甲"}, {"uid": 2, "name": "乙"}]},
        "qc": {"rank_lists": [], "defends": [{"name": "丙"}, {"name": "丙"}]},
        "warnings": [],
    }
    removed, warning = rank_capture.dedupe_defends(result)
    assert removed == 3
    assert [item["uid"] for item in result["arena"]["defends"]] == [1, 2]
    assert [item["name"] for item in result["qc"]["defends"]] == ["丙"]
    assert "重复守阵" in warning and "前 14 名" in warning
    assert result["warnings"] == [warning]


def test_dedupe_defends_keeps_clean_result_untouched():
    from arena_rank import rank_capture

    result = {"arena": {"rank_lists": [], "defends": [{"uid": 1}, {"uid": 2}]},
              "qc": {"rank_lists": [], "defends": []}, "warnings": []}
    removed, warning = rank_capture.dedupe_defends(result)
    assert (removed, warning) == (0, None)
    assert len(result["arena"]["defends"]) == 2
    assert result["warnings"] == []


# ---------------------------------------------------------------- 补漏跳过被客户端 bug 挡住的竞技场名次

def _arena_gap(missing):
    return {"key": "classic-zone1", "name": "经典·战区1（希望）", "mode": "arena",
            "field": "classic", "zone": 1, "top": 50, "have": [], "missing": list(missing),
            "defends": {}}


def test_clickable_missing_splits_arena_ranks_over_14():
    from arena_rank import fill_missing

    ok, blocked = fill_missing.clickable_missing(_arena_gap([3, 4, 15, 16, 50]))
    assert ok == [3, 4]
    assert blocked == [15, 16, 50]


def test_clickable_missing_keeps_paiwei_untouched():
    from arena_rank import fill_missing

    gap = {"key": "paiwei", "name": "排位赛·传说榜", "mode": "paiwei",
           "field": None, "zone": None, "top": 100, "have": [], "missing": [5, 60],
           "defends": {}}
    ok, blocked = fill_missing.clickable_missing(gap)
    assert ok == [5, 60] and blocked == []


def test_plan_for_empty_when_all_arena_ranks_blocked():
    from arena_rank import fill_missing

    assert fill_missing.plan_for(_arena_gap([15, 20, 50])) == []
    plan = fill_missing.plan_for(_arena_gap([2, 15]))
    assert plan and fill_missing.click_count(_arena_gap([2, 15])) > 0


# ---------------------------------------------------------------- 界面指纹 v2（抗活动换图）
# 2026-10-24：大厅指纹点原来全落在顶部活动横幅上，活动一换就判不出大厅。
# 改成「常驻区 + 块平均色 + 分层门槛」，旧格式仍按原规则解读。

def _probe_pixels(width, height, color=(0, 0, 0), patches=None):
    """造一张纯色 BGRA 自上而下图；patches 给 {(x, y): (r, g, b)} 改单个像素。"""
    bits = bytearray(bytes((color[2], color[1], color[0], 255)) * (width * height))
    for point, value in (patches or {}).items():
        x, y = point
        index = (y * width + x) * 4
        bits[index] = value[2]
        bits[index + 1] = value[1]
        bits[index + 2] = value[0]
        bits[index + 3] = 255
    return width, height, bytes(bits)


def _probe_checkerboard(width, height, cell, first, second):
    """造棋盘格：相邻 cell×cell 方块交替两色（模拟文字/图标边缘的高对比块）。"""
    bits = bytearray(width * height * 4)
    for y in range(height):
        for x in range(width):
            value = first if ((x // cell) + (y // cell)) % 2 == 0 else second
            index = (y * width + x) * 4
            bits[index] = value[2]
            bits[index + 1] = value[1]
            bits[index + 2] = value[0]
            bits[index + 3] = 255
    return width, height, bytes(bits)


def test_parse_state_probes_v2():
    from arena_rank import ui

    raw = {"version": 2, "offset": [8, 31], "states": {
        "lobby": {"required": 5, "points": [[10, 20, [1, 2, 3], 22, 12],
                                            [30, 40, [4, 5, 6]]]}}}
    specs, flat = ui.parse_state_probes(raw)
    assert specs["lobby"]["required"] == 5
    # 省略的容差/size 回落到 36 / 1（size=1 与旧的单像素算法一致）
    assert specs["lobby"]["points"] == [(10, 20, (1, 2, 3), 22, 12),
                                        (30, 40, (4, 5, 6), 36, 1)]
    assert flat["lobby"] == specs["lobby"]["points"]


def test_parse_state_probes_legacy_keeps_old_rules():
    from arena_rank import ui

    raw = {"arena": [[1, 2, [10, 20, 30], 30], [3, 4, [40, 50, 60], 30]]}
    specs, flat = ui.parse_state_probes(raw)
    assert specs["arena"]["required"] == 2          # 旧行为 min(4, 点数)
    assert specs["arena"]["points"] == [(1, 2, (10, 20, 30), 30, 1),
                                        (3, 4, (40, 50, 60), 30, 1)]
    assert flat["arena"] == specs["arena"]["points"]


def test_parse_state_probes_ignores_broken_entries():
    from arena_rank import ui

    raw = {"version": 2, "states": {"lobby": {"points": [[1, 2], "坏点", [3, 4, [5, 6, 7]]]}}}
    specs, flat = ui.parse_state_probes(raw)
    assert specs["lobby"]["points"] == [(3, 4, (5, 6, 7), 36, 1)]
    assert flat["lobby"] == specs["lobby"]["points"]


def test_block_color_single_pixel_and_average():
    from arena_rank import ui

    pixels = _probe_pixels(8, 8, (10, 20, 30), {(0, 0): (200, 100, 50)})
    assert ui.block_color(pixels, 0, 0, 1, (0, 0)) == (200, 100, 50)
    assert ui.block_color(pixels, 4, 4, 2, (0, 0)) == (10, 20, 30)
    # (1,1) 的 2×2 块覆盖了那个亮点：平均色把角标/文字这类局部变化摊平
    assert ui.block_color(pixels, 1, 1, 2, (0, 0)) == (57, 40, 35)
    assert ui.block_color(pixels, 0, 0, 4, (0, 0)) is None      # 半个块出界
    assert ui.block_color(pixels, 9, 9, 1, (0, 0)) is None


def test_match_state_uses_block_average(monkeypatch):
    from arena_rank import ui

    original = ui.STATE_SPECS
    ui.STATE_SPECS = {"probe_test": {"required": 1,
                                    "points": [(4, 4, (10, 20, 30), 10, 2)]}}
    try:
        same = _probe_pixels(16, 16, (10, 20, 30), {(0, 0): (255, 255, 255)})
        assert ui.match_state(None, "probe_test", pixels=same, offset=(0, 0)) is True
        other = _probe_pixels(16, 16, (200, 0, 0))
        assert ui.match_state(None, "probe_test", pixels=other, offset=(0, 0)) is False
        assert ui.match_state(None, "probe_missing", pixels=same, offset=(0, 0)) is None
    finally:
        ui.STATE_SPECS = original


def test_match_state_skips_out_of_bounds_points():
    from arena_rank import ui

    original = ui.STATE_SPECS
    # 一个越界点（不计入总数）+ 一个命中点 → 1/1 命中
    ui.STATE_SPECS = {"probe_test": {"required": 2,
                                    "points": [(100, 100, (1, 2, 3), 4, 8),
                                               (4, 4, (10, 20, 30), 10, 2)]}}
    try:
        pixels = _probe_pixels(16, 16, (10, 20, 30))
        assert ui.probe_state(None, "probe_test", pixels=pixels, offset=(0, 0)) == (1, 1, 2)
        # 门槛 2 > 有效点 1 → 不通过（与原实现 min(required, len) 的边界一致）
        assert ui.match_state(None, "probe_test", pixels=pixels, offset=(0, 0)) is False
        assert ui.match_state(None, "probe_test", pixels=pixels, offset=(0, 0),
                              required=1) is True
    finally:
        ui.STATE_SPECS = original


def test_match_state_fails_when_every_group_is_out_of_bounds():
    from arena_rank import ui

    original = ui.STATE_SPECS
    ui.STATE_SPECS = {"probe_test": {
        "required": 1,
        "points": [(100, 100, (1, 2, 3), 4, 8), (200, 200, (1, 2, 3), 4, 8)],
        "groups": [(1, 1), (1, 1)]}}
    try:
        pixels = _probe_pixels(16, 16, (10, 20, 30))
        assert ui.probe_state(None, "probe_test", pixels=pixels, offset=(0, 0)) == (0, 0, 1)
        assert ui.match_state(None, "probe_test", pixels=pixels, offset=(0, 0)) is False
    finally:
        ui.STATE_SPECS = original


def test_probe_state_reports_zero_without_probe():
    from arena_rank import ui

    assert ui.probe_state(None, "probe_missing", pixels=(1, 1, b"\0\0\0\0")) == (0, 0, 0)


def test_require_state_assume_lobby_continues(monkeypatch):
    from arena_rank import ui

    logs = []
    monkeypatch.setattr(ui, "wait_for_state", lambda *args, **kwargs: (False, 3.0))
    monkeypatch.setattr(ui, "probe_state", lambda *args, **kwargs: (2, 10, 6))
    monkeypatch.setattr(ui, "save_current", lambda *args, **kwargs: None)

    assert ui.require_state(1, "lobby", log=logs.append, assume=False) is False
    assert any("2/10" in line for line in logs), logs
    assert ui.require_state(1, "lobby", log=logs.append, assume=True) is True


def test_calibrate_block_stats_preserves_spread_for_decreasing_colors():
    from arena_rank import calibrate_states

    bits = bytearray(12 * 12 * 4)
    bits[2] = 120       # 第一个像素的红色最大；旧实现只更新 min，没更新 max
    bits[6] = 119       # 第二个继续递减，随后全部为 0
    _average, spread = calibrate_states.block_stats((12, 12, bytes(bits)), 6, 6, 12)
    assert spread == 120


def test_calibrate_pick_points_only_in_safe_regions():
    from arena_rank import calibrate_states

    frames = [_probe_pixels(960, 560, (30, 40, 50)),
              _probe_pixels(960, 560, (30, 40, 50))]
    points = calibrate_states.pick_points(frames, want=8, size=12, offset=(0, 0))
    assert 0 < len(points) <= 8
    for x, y, color, tolerance, size in points:
        assert calibrate_states.in_safe_region(x, y), (x, y)
        assert tuple(color) == (30, 40, 50)
        assert size == 12


def test_calibrate_pick_points_drops_unstable_frames():
    from arena_rank import calibrate_states

    frames = [_probe_pixels(960, 560, (0, 0, 0)),
              _probe_pixels(960, 560, (255, 255, 255))]
    assert calibrate_states.pick_points(frames, want=8, size=12, offset=(0, 0)) == []


def test_calibrate_pick_points_skips_high_contrast_blocks(monkeypatch):
    from arena_rank import calibrate_states

    monkeypatch.setattr(calibrate_states, "SAFE_REGIONS", ((0, 0, 64, 64),))
    checker = _probe_checkerboard(64, 64, 6, (0, 0, 0), (255, 255, 255))
    assert calibrate_states.pick_points([checker], want=4, size=12, offset=(0, 0)) == []


def test_calibrate_required_for_points():
    from arena_rank import calibrate_states

    assert calibrate_states.required_for(0) == 0
    assert calibrate_states.required_for(3) == 3
    assert calibrate_states.required_for(10) == 5
    assert calibrate_states.required_for(14) == 6


def test_merge_state_points_upgrades_legacy_file():
    from arena_rank import calibrate_states

    raw = {"arena": [[1, 2, [10, 20, 30], 30]]}
    merged = calibrate_states.merge_state_points(
        raw, "lobby", [[10, 520, [1, 2, 3], 22, 12]], required=1)
    assert merged["version"] == 2
    assert merged["states"]["lobby"] == {"required": 1,
                                         "points": [[10, 520, [1, 2, 3], 22, 12]]}
    assert merged["states"]["arena"]["required"] == 1
    assert merged["states"]["arena"]["points"] == [[1, 2, [10, 20, 30], 30, 1]]


def test_parse_state_probes_groups():
    from arena_rank import ui

    raw = {"version": 2, "states": {"lobby": {
        "required": 3,
        "points": [[1, 1, [1, 1, 1], 10, 1], [2, 2, [2, 2, 2], 10, 1],
                   [3, 3, [3, 3, 3], 10, 1]],
        "groups": [{"required": 1, "count": 1}, {"required": 2, "count": 2}]}}}
    specs, _flat = ui.parse_state_probes(raw)
    assert specs["lobby"]["groups"] == [(1, 1), (2, 2)]
    assert specs["lobby"]["required"] == 3
    # 没有 groups 的旧 v2 内容：整体当一组
    raw["states"]["lobby"].pop("groups")
    specs, _flat = ui.parse_state_probes(raw)
    assert specs["lobby"]["groups"] == [(3, 3)]


def test_match_state_requires_every_group():
    from arena_rank import ui

    original = ui.STATE_SPECS
    # 两组：左侧区一个点、底部区一个点。竞技场页面若只有底部栏，必须判不出大厅。
    ui.STATE_SPECS = {"probe_test": {
        "required": 2,
        "points": [(4, 4, (10, 20, 30), 10, 2), (18, 18, (200, 0, 0), 10, 1)],
        "groups": [(1, 1), (1, 1)]}}
    try:
        only_first = _probe_pixels(20, 20, (10, 20, 30))
        assert ui.probe_state(None, "probe_test", pixels=only_first, offset=(0, 0))[0] == 1
        assert ui.match_state(None, "probe_test", pixels=only_first, offset=(0, 0)) is False
        both = _probe_pixels(20, 20, (10, 20, 30), {(18, 18): (200, 0, 0)})
        assert ui.match_state(None, "probe_test", pixels=both, offset=(0, 0)) is True
    finally:
        ui.STATE_SPECS = original


def test_calibrate_region_groups():
    from arena_rank import calibrate_states

    # 2026-10-24 第二次失效之后：大厅只在图标中心的小框里取点，按「左侧栏 / 底部栏」两区分组。
    # 左侧「每周竞技」1 个点、底部栏 3 个点（落在不同图标框里也算同一区）。
    points = [[38, 212, [1, 2, 3], 30, 8], [156, 528, [1, 2, 3], 30, 8],
              [272, 524, [1, 2, 3], 30, 8], [810, 524, [1, 2, 3], 30, 8]]
    assert calibrate_states.region_groups(points) == [
        {"required": 1, "count": 1}, {"required": 1, "count": 3}]
    assert calibrate_states.region_groups([]) == []
    # 旧白名单里的场景背景位置（草地、左侧栏空隙）不再算常驻区
    assert not calibrate_states.in_safe_region(216, 480)
    assert not calibrate_states.in_safe_region(48, 360)


def test_calibrate_regions_for_state():
    from arena_rank import calibrate_states

    assert calibrate_states.regions_for("lobby") == calibrate_states.LOBBY_REGIONS
    assert calibrate_states.regions_for(" lobby" + chr(13)) == calibrate_states.LOBBY_REGIONS
    assert calibrate_states.regions_for("arena_detail") == calibrate_states.FULL_REGIONS
    assert calibrate_states.zones_for("lobby") == calibrate_states.LOBBY_ZONES
    assert calibrate_states.zones_for("arena") == (calibrate_states.FULL_REGIONS,)
    # 大厅每个取点框都在图标上：小框，不是大片区域
    for left, top, right, bottom in calibrate_states.LOBBY_REGIONS:
        assert right - left <= 20 and bottom - top <= 20


def test_calibrate_pick_points_rejects_negative_matches():
    from arena_rank import calibrate_states

    regions = ((0, 0, 40, 20), (40, 0, 80, 20))
    # 目标界面两块都是同一色；反例界面左块同色（两个界面共有）、右块不同 → 只能挑右块
    target = _probe_pixels(80, 20, (100, 100, 100))
    negative = bytearray(_probe_pixels(80, 20, (100, 100, 100))[2])
    for y in range(20):
        for x in range(40, 80):
            index = (y * 80 + x) * 4
            negative[index:index + 3] = bytes((0, 0, 0))
    negative = (80, 20, bytes(negative))
    points = calibrate_states.pick_points([target, target], want=8, size=8,
                                          offset=(0, 0), regions=regions, min_gap=8)
    assert any(x < 40 for x, *_rest in points)
    points = calibrate_states.pick_points([target, target], want=8, size=8,
                                          offset=(0, 0), regions=regions, min_gap=8,
                                          negatives=[negative])
    assert points and all(x >= 40 for x, *_rest in points)


def test_calibrate_pick_points_multi_frame_allows_high_contrast_icons():
    from arena_rank import calibrate_states

    # 图标本身对比高：单帧没法验证稳定，仍按旧上限拒绝；多帧稳定就可以用
    checker = _probe_checkerboard(64, 64, 4, (0, 0, 0), (255, 255, 255))
    regions = ((0, 0, 64, 64),)
    assert calibrate_states.pick_points([checker], want=4, size=8, offset=(0, 0),
                                        regions=regions) == []
    assert calibrate_states.pick_points([checker, checker], want=4, size=8,
                                        offset=(0, 0), regions=regions)


def test_lobby_probes_ignore_scene_background():
    from arena_rank import ui

    # 当前指纹文件里的大厅点：只要图标框里的颜色对，背景整片换掉（换地图）仍判大厅；
    # 图标框里颜色全不对（竞技场之类整屏 UI）就判不出。
    spec = ui.STATE_SPECS["lobby"]
    offset = (8, 31)
    patches = {}
    for x, y, color, _tolerance, size in spec["points"]:
        half = size // 2
        for dy in range(-half, size - half):
            for dx in range(-half, size - half):
                patches[(x + offset[0] + dx, y + offset[1] + dy)] = color
    for background in ((0, 0, 0), (255, 255, 255), (90, 160, 60)):
        scene = _probe_pixels(976, 599, background, patches)
        assert ui.match_state(None, "lobby", pixels=scene, offset=offset) is True
    plain = _probe_pixels(976, 599, (1, 2, 3))
    assert ui.match_state(None, "lobby", pixels=plain, offset=offset) is False


def test_rebuild_states_in_groups_frames(tmp_path):
    from arena_rank import rebuild_from_shots

    for name in ("lobby.bmp", "lobby-1.bmp", "arena.bmp",
                 "unknown-05-arena_detail.bmp", "readme.txt"):
        (tmp_path / name).write_bytes(b"BM")
    groups = rebuild_from_shots.states_in(str(tmp_path))
    assert set(groups) == {"lobby", "arena"}
    # 同状态多帧按文件名排序（lobby-1.bmp 在 lobby.bmp 前），校验失败的 unknown 不参与
    assert [os.path.basename(path) for path in groups["lobby"]] == [
        "lobby-1.bmp", "lobby.bmp"]
    assert [os.path.basename(path) for path in groups["arena"]] == ["arena.bmp"]


def test_rebuild_states_in_strips_timestamp(tmp_path):
    from arena_rank import rebuild_from_shots

    # ui.save_current 存的文件名带 6 位时间戳：arena-230145.bmp / arena-1-230145.bmp
    # （2026-10-24 没去掉时间戳，arena-1 被当成另一个界面、同界面第 2 帧成了反例）
    for name in ("arena-230145.bmp", "arena-1-230145.bmp", "arena_defend-230435.bmp",
                 "step-01-230141.bmp", "step-01-1-230141.bmp"):
        (tmp_path / name).write_bytes(b"BM")
    groups = rebuild_from_shots.states_in(str(tmp_path))
    assert set(groups) == {"arena", "arena_defend", "step-01"}
    assert len(groups["arena"]) == 2
    assert rebuild_from_shots.shot_of(str(tmp_path / "arena-1-230145.bmp")) == "230145"
    assert rebuild_from_shots.shot_of(str(tmp_path / "lobby-1.bmp")) == ""


def _two_state_specs():
    # 界面 a：(2,2) 红；界面 b：(2,2) 蓝
    return {"a": {"required": 1, "points": [(2, 2, (200, 0, 0), 10, 1)], "groups": [(1, 1)]},
            "b": {"required": 1, "points": [(2, 2, (0, 0, 200), 10, 1)], "groups": [(1, 1)]}}


def test_rebuild_relabel_moves_and_drops_wrong_shots():
    from arena_rank import rebuild_from_shots, ui

    red = _probe_pixels(5, 5, (200, 0, 0))
    blue = _probe_pixels(5, 5, (0, 0, 200))
    grey = _probe_pixels(5, 5, (90, 90, 90))
    original = ui.STATE_SPECS
    ui.STATE_SPECS = _two_state_specs()
    try:
        logs = []
        labelled = rebuild_from_shots.relabel(
            {"a": [("1", red), ("2", blue), ("3", grey)],   # 第 2 帧其实是 b；第 3 帧谁都不认
             "b": [("4", grey)]},                          # b 的指纹一帧都不认：可能失效，按文件名留着
            offset=(0, 0), log=logs.append)
    finally:
        ui.STATE_SPECS = original
    assert [shot for shot, _ in labelled["a"]] == ["1"]
    assert sorted(shot for shot, _ in labelled["b"]) == ["2", "4"]
    assert any("改归" in line for line in logs)
    assert any("疑似拍错" in line for line in logs)


def test_rebuild_requires_two_shots(tmp_path, capsys):
    from arena_rank import calibrate_states, rebuild_from_shots

    # 只有一次拍摄（两帧同一时间戳）的界面不重建：拍错了也会互相「印证」
    probes = tmp_path / "probes.json"
    probes.write_text('{"version": 2, "offset": [0, 0], "states": {'
                      '"lobby": {"required": 1, "points": [[1, 1, [1, 2, 3], 10, 1]]}, '
                      '"paiwei_defend": {"required": 1, "points": [[1, 1, [250, 0, 0], 10, 1]]}}}',
                      encoding="utf-8")
    from arena_rank import ui
    shots = tmp_path / "shots"
    shots.mkdir()
    for name in ("paiwei_defend-230306.bmp", "paiwei_defend-1-230306.bmp"):
        (shots / name).write_bytes(b"BM")
    original = calibrate_states.read_bmp
    saved = ui.STATE_SPECS, ui.STATE_PROBES       # main 会按 --file 换掉内存里的指纹
    calibrate_states.read_bmp = lambda path: _probe_pixels(40, 40, (50, 60, 70))
    try:
        code = rebuild_from_shots.main([str(shots), "--file", str(probes), "--offset", "0,0"])
    finally:
        calibrate_states.read_bmp = original
        ui.STATE_SPECS, ui.STATE_PROBES = saved
    assert code == 0
    assert "只有 1 次拍摄" in capsys.readouterr().out
    # 指纹文件没被改写（还是测试开头写的那份）
    assert probes.read_text(encoding="utf-8").count("250") == 1


def test_rebuild_states_in_ignores_missing_directory(tmp_path):
    from arena_rank import rebuild_from_shots

    assert rebuild_from_shots.states_in(str(tmp_path / "不存在")) == {}


def test_calibrate_normalize_state():
    from arena_rank import calibrate_states

    # 交互输入（set /p）会带尾随回车/空格：不清洗就会写成 "arena_detail\r" 这种废状态名
    assert calibrate_states.normalize_state("arena_detail\r") == "arena_detail"
    assert calibrate_states.normalize_state("  lobby  ") == "lobby"
    assert calibrate_states.normalize_state("") == ""
    assert calibrate_states.normalize_state(None) == ""


def test_merge_state_points_writes_groups():
    from arena_rank import calibrate_states

    groups = [{"required": 1, "count": 1}]
    merged = calibrate_states.merge_state_points(
        {}, "lobby", [[1, 1, [1, 1, 1], 22, 12]], required=1, groups=groups)
    assert merged["states"]["lobby"]["groups"] == groups
    assert calibrate_states.group_required_for(0) == 0
    assert calibrate_states.group_required_for(2) == 1
    assert calibrate_states.group_required_for(12) == 5


def test_sweep_all_lobby_gate_passes_assume_flag(monkeypatch):
    from arena_rank import sweep_all

    calls = {}

    def fake_gate(hwnd, state, **kwargs):
        calls.update(kwargs)
        return False

    monkeypatch.setattr(sweep_all.ui, "require_state", fake_gate)
    monkeypatch.setattr(sweep_all.capture, "is_admin", lambda: True)
    monkeypatch.setattr(sweep_all.win32, "find_window", lambda *args, **kwargs: 1)
    monkeypatch.setattr(sweep_all.ui, "wait_until_restored", lambda *args, **kwargs: True)
    monkeypatch.setattr(sweep_all.win32, "client_size", lambda *args, **kwargs: (960, 560))
    monkeypatch.setattr(sweep_all.ui, "require_viewport", lambda *args, **kwargs: None)

    assert sweep_all.main([]) == 2
    assert calls["assume"] is False
    calls.clear()
    assert sweep_all.main(["--assume-lobby"]) == 2
    assert calls["assume"] is True


def test_sweep_all_assume_lobby_runs_jobs(monkeypatch, tmp_path):
    from arena_rank import sweep_all

    monkeypatch.setattr(sweep_all.ui, "require_state", lambda *args, **kwargs: True)
    monkeypatch.setattr(sweep_all.ui, "wait_for_state",
                        lambda *args, **kwargs: (True, 0.0))
    monkeypatch.setattr(sweep_all.capture, "is_admin", lambda: True)
    monkeypatch.setattr(sweep_all.win32, "find_window", lambda *args, **kwargs: 1)
    monkeypatch.setattr(sweep_all.ui, "wait_until_restored", lambda *args, **kwargs: True)
    monkeypatch.setattr(sweep_all.win32, "client_size", lambda *args, **kwargs: (960, 560))
    monkeypatch.setattr(sweep_all.ui, "require_viewport", lambda *args, **kwargs: None)
    monkeypatch.setattr(sweep_all, "run_one",
                        lambda job, out, ports, raw=None, assume_lobby=False,
                        shot_dir=None: (None, None, 0, 0))
    monkeypatch.setattr(sweep_all.time, "sleep", lambda *args: None)

    code = sweep_all.main(["--only", "paiwei", "--start-delay", "0",
                           "--out", str(tmp_path)])
    assert code == 0
    assert (tmp_path / "sweep-all-summary.json").exists()



