# -*- coding: utf-8 -*-
"""引擎输出逐步记录相关测试（giver、边界标记、段号、免疫、不扰动比对）。"""
import json
import os
import pytest

from aoqi_sim.engine import Engine, SimulationError
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

HERE = os.path.dirname(os.path.abspath(__file__))
BASELINE_PATH = os.path.join(HERE, "fixtures", "sim-records", "log-baseline.json")

NEW_EVENT_TYPES = ("完整回合开始", "完整回合结束", "出手结束")
NEW_FIELDS = (
    "giver", "segment", "immune", "immune_via", "immune_cost", "immune_status_source",
    "nullified", "power_ignored", "shared_pool", "opener", "opener_source",
    "team_turn", "queues",
)


def project(log):
    """不扰动比对用的投影：去掉新增事件类型与新增字段，并整体重编 seq。"""
    out = []
    for event in log:
        if event.get("type") in NEW_EVENT_TYPES:
            continue
        item = {key: value for key, value in event.items() if key not in NEW_FIELDS and key != "seq"}
        item["seq"] = len(out) + 1
        out.append(item)
    return out


def scenarios():
    """合成测试场景：basic、status_shield、plugin_trigger。"""
    # basic：双方各 1 只，max_rounds=2（覆盖开战、大回合开始/结束、常规出手、超杀）
    u0_basic = make_unit(0, 1, 0, hp=5000, pa=500, pd=100, speed=200, start_vigour=100)
    u1_basic = make_unit(1, 2, 0, hp=5000, pa=500, pd=100, speed=100, start_vigour=0)
    inp_basic = make_input([u0_basic, u1_basic], max_rounds=2)

    # status_shield：一方技能带内联插件（when: 出手后，target: 自身，加状态与加灵盾），另一方带回血，max_rounds=2
    p_shield_status = {
        "id": "inline_ss", "name": "护盾状态", "status": "待验证",
        "triggers": [{
            "when": "出手后", "target": "自身",
            "do": [
                {"effect": "加状态", "name": "测试强化", "duration": {"unit": "出手", "left": 2}},
                {"effect": "加灵盾", "value": 500},
            ],
        }],
    }
    p_heal = {
        "id": "inline_heal", "name": "回血", "status": "待验证",
        "triggers": [{
            "when": "受击后", "target": "自身",
            "do": [{"effect": "回血", "value": 200}],
        }],
    }
    u0_ss = make_unit(0, 1, 0, hp=5000, pa=500, pd=100, speed=200,
                      plugins=[{"id": "inline_ss", "plugin": p_shield_status}])
    u1_ss = make_unit(1, 2, 0, hp=5000, pa=500, pd=100, speed=100,
                      plugins=[{"id": "inline_heal", "plugin": p_heal}])
    inp_ss = make_input([u0_ss, u1_ss], max_rounds=2)

    # plugin_trigger：受击方带 when: 受击 的插件（覆盖插件触发器与嵌套 获得状态后）
    p_on_hit = {
        "id": "p_on_hit", "name": "受击触发", "status": "待验证",
        "triggers": [
            {
                "when": "受击", "target": "自身",
                "do": [{"effect": "加状态", "name": "反击蓄力"}],
            },
            {
                "when": "获得状态后",
                "if": {"event.status": "反击蓄力"},
                "target": "自身",
                "do": [{"effect": "加状态", "name": "蓄力就绪"}],
            },
        ],
    }
    u0_pt = make_unit(0, 1, 0, hp=5000, pa=500, pd=100, speed=200)
    u1_pt = make_unit(1, 2, 0, hp=5000, pa=500, pd=100, speed=100,
                      plugins=[{"id": "p_on_hit", "plugin": p_on_hit}])
    inp_pt = make_input([u0_pt, u1_pt], max_rounds=2)

    return {
        "basic": (inp_basic, {}),
        "status_shield": (inp_ss, {}),
        "plugin_trigger": (inp_pt, {}),
    }


def _load_baseline():
    if not os.path.exists(BASELINE_PATH):
        pytest.fail("基线文件尚未生成：%s" % BASELINE_PATH)
    with open(BASELINE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.mark.parametrize("name", ["basic", "status_shield", "plugin_trigger"])
def test_log_projection_matches_baseline(name):
    baseline = _load_baseline()
    inp, plugins = scenarios()[name]
    result = Engine(inp, plugins).run()
    assert project(result["log"]) == baseline[name]


@pytest.mark.parametrize("name", ["basic", "status_shield", "plugin_trigger"])
def test_seq_is_contiguous(name):
    inp, plugins = scenarios()[name]
    result = Engine(inp, plugins).run()
    assert [e["seq"] for e in result["log"]] == list(range(1, len(result["log"]) + 1))


def test_fixture_has_no_new_event_types():
    assert os.path.exists(BASELINE_PATH), "基线文件不存在"
    with open(BASELINE_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    for name, events in data.items():
        for e in events:
            assert e.get("type") not in NEW_EVENT_TYPES, "基线被污染：含新事件类型 %s" % e.get("type")
            for field in NEW_FIELDS:
                assert field not in e, "基线被污染：含新字段 %s" % field


# ---- 任务 1.2：giver 栈测试 ----

def test_giver_from_skill_settlement():
    """技能结算期间的伤害与气势事件 giver 记出手者。"""
    u0 = make_unit(0, 1, 0, speed=200)
    u1 = make_unit(1, 2, 0, hp=5000, speed=100)
    eng = Engine(make_input([u0, u1], max_rounds=1), {})
    res = eng.run()
    hits = [e for e in res["log"] if e.get("type") == "伤害" and e.get("actor") == "0:1"]
    assert len(hits) >= 1
    assert hits[0]["giver"] == "0:1"
    vigours = [e for e in res["log"] if e.get("type") == "气势" and e.get("source") == "出手" and e.get("unit") == "0:1"]
    assert len(vigours) >= 1
    assert vigours[0]["giver"] == "0:1"


def test_giver_from_plugin_trigger():
    """受击触发器压受击方为 giver，嵌套结束后回退到出手者。"""
    p_hit = {
        "id": "p_hit", "name": "受击加状态", "status": "待验证",
        "triggers": [{
            "when": "受击", "target": "自身",
            "do": [{"effect": "加状态", "name": "受击反制"}],
        }],
    }
    p_act = {
        "id": "p_act", "name": "出手后加状态", "status": "待验证",
        "triggers": [{
            "when": "出手后", "target": "自身",
            "do": [{"effect": "加状态", "name": "出手强化"}],
        }],
    }
    u0 = make_unit(0, 1, 0, speed=200, plugins=[{"id": "p_act", "plugin": p_act}])
    u1 = make_unit(1, 2, 0, hp=5000, speed=100, plugins=[{"id": "p_hit", "plugin": p_hit}])
    eng = Engine(make_input([u0, u1], max_rounds=1), {})
    res = eng.run()
    hit_status = [e for e in res["log"] if e.get("type") == "状态" and e.get("name") == "受击反制"]
    assert len(hit_status) >= 1
    assert hit_status[0]["giver"] == "1:2"
    assert hit_status[0]["giver"] != "0:1"
    act_status = [e for e in res["log"] if e.get("type") == "状态" and e.get("name") == "出手强化"]
    assert len(act_status) >= 1
    assert act_status[0]["giver"] == "0:1"


def test_giver_from_status_entry_opening():
    """词条开战附带效果压状态持有者为 giver。"""
    u0 = make_unit(0, 1, 0)
    u1 = make_unit(1, 2, 0)
    plugin = {
        "id": "词条:测试词条", "name": "测试词条", "status": "待验证",
        "triggers": [{
            "when": "开战", "if": {}, "target": "自身", "filter": {},
            "do": [{"effect": "加状态", "name": "词条状态"}],
        }],
    }
    eng = Engine(make_input([u0, u1]), {"词条:测试词条": plugin})
    eng._activate_status_entry("0:1", "测试词条")
    events = [e for e in eng.log if e.get("type") == "状态" and e.get("name") == "词条状态"]
    assert len(events) == 1
    assert events[0]["giver"] == "0:1"


def test_giver_null_for_engine_rule():
    """引擎自身系统规则栈空时 giver 为 None，非白名单事件不带 giver 键。"""
    eng = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {})
    eng.change_vigour("0:1", 10, "测试系统")
    eng.add_shield("0:1", 100, "测试系统")
    vigour_events = [e for e in eng.log if e.get("type") == "气势"]
    shield_events = [e for e in eng.log if e.get("type") == "灵盾"]
    assert len(vigour_events) == 1
    assert "giver" in vigour_events[0]
    assert vigour_events[0]["giver"] is None
    assert len(shield_events) == 1
    assert "giver" in shield_events[0]
    assert shield_events[0]["giver"] is None
    assert eng.giver_stack == []
    eng.begin_round(1)
    round_begin_events = [e for e in eng.log if e.get("type") == "大回合开始"]
    assert len(round_begin_events) == 1
    assert "giver" not in round_begin_events[0]


def test_status_remembers_giver():
    """Status 对象记录发放时的 giver。"""
    eng = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {})
    s1 = Status("测试状态1", "测试")
    eng.add_status("1:2", s1, "测试")
    assert getattr(s1, "giver", None) is None
    s2 = Status("测试状态2", "测试")
    with eng._giver_scope("0:1"):
        eng.add_status("1:2", s2, "测试")
    assert getattr(s2, "giver", None) == "0:1"


def test_giver_stack_balanced_after_error():
    """发生异常时 giver 栈正常出栈恢复空状态。"""
    attacker = make_unit(0, 1, 0, speed=1000)
    attacker["skills"]["normal"]["target_rule"] = {"kind": "战力最高"}
    eng = Engine(make_input([attacker, make_unit(1, 2, 0)], stop_on_unsupported=True), {})
    with pytest.raises(SimulationError):
        eng.run()
    assert eng.giver_stack == []


# ---- 任务 1.3：边界标记与 opener 测试 ----

def test_turn_markers_pair_and_numbering():
    """完整回合开始/完整回合结束成对出现，同一 team 的 team_turn 递增且成对一致。"""
    u0 = make_unit(0, 1, 0, hp=10000, pa=100, pd=100, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, pa=100, pd=100, speed=100)
    eng = Engine(make_input([u0, u1], max_rounds=2), {})
    res = eng.run()
    markers = [e for e in res["log"] if e.get("type") in ("完整回合开始", "完整回合结束")]
    assert len(markers) == 8  # 双方各 2 回合，共 4 对 = 8 条
    by_team = {0: [], 1: []}
    for m in markers:
        by_team[m["team"]].append(m)
    for team in (0, 1):
        list_m = by_team[team]
        assert len(list_m) == 4
        assert [m["type"] for m in list_m] == ["完整回合开始", "完整回合结束", "完整回合开始", "完整回合结束"]
        assert [m["team_turn"] for m in list_m] == [1, 1, 2, 2]


def test_turn_marker_team_turn_matches_engine():
    """完整回合开始时的 team_turn 与触发时的 eng.team_turns[team] + 1 一致。"""
    recorded = []
    p = {
        "id": "p_turn_spy", "name": "turn_spy", "status": "待验证",
        "triggers": [{
            "when": "完整回合开始", "target": "自身",
            "do": [{"effect": "加状态", "name": "回合开始标记"}],
        }],
    }
    u0 = make_unit(0, 1, 0, hp=10000, speed=200, plugins=[{"id": "p_turn_spy", "plugin": p}])
    u1 = make_unit(1, 2, 0, hp=10000, speed=100)
    eng = Engine(make_input([u0, u1], max_rounds=1), {})
    res = eng.run()
    start_events = [e for e in res["log"] if e.get("type") == "完整回合开始" and e.get("team") == 0]
    assert len(start_events) >= 1
    assert start_events[0]["team_turn"] == 1


def test_hand_end_follows_each_action():
    """出手与出手结束一一对应，出手结束记录出手后的队列快照。"""
    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, speed=100)
    eng = Engine(make_input([u0, u1], max_rounds=1), {})
    res = eng.run()
    acts = [e for e in res["log"] if e.get("type") == "出手"]
    hand_ends = [e for e in res["log"] if e.get("type") == "出手结束"]
    assert len(acts) == len(hand_ends)
    for act, end in zip(acts, hand_ends):
        assert act["actor"] == end["actor"]
        assert act["skill_id"] == end["skill_id"]
        assert "queues" in end
        assert set(end["queues"].keys()) == {"0", "1"}
        assert isinstance(end["queues"]["0"], list)
        assert isinstance(end["queues"]["1"], list)


def test_hand_end_per_miracle_segment():
    """奇迹连打的每个奇迹段各自有一对出手与出手结束。"""
    from tests.sim.test_miracle import _engine, _five, _act, TIANSHENG, NUOYA
    eng = _engine(_five())
    _act(eng, TIANSHENG)
    # 诺亚出手：星、光两段
    segments, start = _act(eng, NUOYA)
    acts = [e for e in eng.log[start:] if e.get("type") == "出手"]
    ends = [e for e in eng.log[start:] if e.get("type") == "出手结束"]
    assert len(segments) == 2
    assert len(acts) == 2
    assert len(ends) == 2


def test_turn_marker_positions():
    """完整回合开始在 fire 钩子之前，完整回合结束在回合末效果之后。"""
    p = {
        "id": "p_turn_hook", "name": "turn_hook", "status": "待验证",
        "triggers": [
            {"when": "完整回合开始", "target": "自身", "do": [{"effect": "加状态", "name": "回合首标记"}]},
            {"when": "完整回合结束后", "target": "自身", "do": [{"effect": "加状态", "name": "回合末标记"}]},
        ],
    }
    u0 = make_unit(0, 1, 0, hp=10000, speed=200, plugins=[{"id": "p_turn_hook", "plugin": p}])
    u1 = make_unit(1, 2, 0, hp=10000, speed=100)
    eng = Engine(make_input([u0, u1], max_rounds=1), {})
    res = eng.run()
    seqs = {e["type"] if e["type"] != "状态" else ("状态", e["name"]): e["seq"] for e in res["log"]
            if e["type"] in ("完整回合开始", "完整回合结束") or (e["type"] == "状态" and e.get("name") in ("回合首标记", "回合末标记"))}
    assert seqs["完整回合开始"] < seqs[("状态", "回合首标记")]
    assert seqs[("状态", "回合末标记")] < seqs["完整回合结束"]


def test_opener_regular_and_immediate_extra_turn():
    """常规回合 opener 为 regular，完整回合后立即额外回合记录相应 opener 与 source。"""
    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, speed=100)
    eng = Engine(make_input([u0, u1], max_rounds=1), {})
    # 在第 1 回合正常开始前 grant_extra_turn
    eng.begin_round(1)
    side, uid = eng.queue.take_turn()
    eng.begin_turn(side, uid, opener=eng._turn_opener(side, uid))
    assert eng.log[-1]["type"] == "完整回合开始"
    assert eng.log[-1]["opener"] == "regular"
    assert eng.log[-1]["opener_source"] is None
    # 模拟给予额外完整回合
    eng.grant_extra_turn(0, "0:1", "完整回合后", "测试来源")
    side_ex, uid_ex = eng.queue.take_turn()
    eng.begin_turn(side_ex, uid_ex, opener=eng._turn_opener(side_ex, uid_ex))
    ex_start = [e for e in eng.log if e.get("type") == "完整回合开始"][-1]
    assert ex_start["opener"] == "完整回合后额外完整回合"
    assert ex_start["opener_source"] == "测试来源"


def test_opener_grand_round_phases():
    """大回合初与大回合末额外回合分别产生对应 opener。"""
    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, speed=100)
    eng = Engine(make_input([u0, u1], max_rounds=1), {})
    eng.begin_round(1)
    eng.grant_extra_turn(0, "0:1", "大回合初", "测试大回合初")
    eng.grant_extra_turn(0, "0:1", "大回合末", "测试大回合末")
    # 取第一个回合（大回合初插在队首）
    side1, uid1 = eng.queue.take_turn()
    eng.begin_turn(side1, uid1, opener=eng._turn_opener(side1, uid1))
    start1 = [e for e in eng.log if e.get("type") == "完整回合开始"][-1]
    assert start1["opener"] == "大回合初额外完整回合"
    assert start1["opener_source"] == "测试大回合初"
    # 取最后一个回合（大回合末追加在队尾）
    while True:
        s, u = eng.queue.take_turn()
        if s is None:
            break
        eng.begin_turn(s, u, opener=eng._turn_opener(s, u))
    end_start = [e for e in eng.log if e.get("type") == "完整回合开始"][-1]
    assert end_start["opener"] == "大回合末额外完整回合"
    assert end_start["opener_source"] == "测试大回合末"


def test_opener_take_priority():
    """带抢占先机的单位在立即完整回合 opener 为 抢占先机。"""
    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, speed=100)
    eng = Engine(make_input([u0, u1], max_rounds=1), {})
    eng.add_status("0:1", Status("抢占先机", "测试"), "测试")
    eng.begin_round(1)
    side, uid = eng.queue.take_turn()
    eng.begin_turn(side, uid, opener=eng._turn_opener(side, uid))
    first_turn = [e for e in eng.log if e.get("type") == "完整回合开始"][0]
    assert first_turn["opener"] == "抢占先机"
    assert first_turn["opener_source"] == "抢占先机"


def test_plugin_timing_complete_turn_start_unchanged():
    """插件 when: 完整回合开始 的触发器调用次数与行为不与新日志类型冲突。"""
    p = {
        "id": "p_turn_cnt", "name": "turn_cnt", "status": "待验证",
        "triggers": [{
            "when": "完整回合开始", "target": "自身",
            "do": [{"effect": "改计数", "name": "完整回合计数", "value": 1}],
        }],
    }
    u0 = make_unit(0, 1, 0, hp=10000, speed=200, plugins=[{"id": "p_turn_cnt", "plugin": p}])
    u1 = make_unit(1, 2, 0, hp=10000, speed=100)
    eng = Engine(make_input([u0, u1], max_rounds=1), {})
    res = eng.run()
    # 1 轮 2 个回合，0:1 经历 2 个完整回合开始时机（自身回合与对方回合）
    assert eng.unit_counters[("0:1", "完整回合计数")] == 2


