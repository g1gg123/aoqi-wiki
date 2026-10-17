# -*- coding: utf-8 -*-
"""arena_rank 调研原型的单元测试。

只测纯函数（排行榜/守阵提取、宏展开、点击序列生成），不碰真实游戏窗口与抓包。
"""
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
