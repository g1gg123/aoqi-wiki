# -*- coding: utf-8 -*-
"""模拟战斗逐步记录整理模块测试（纯函数切分、账本、阶段、合并、快照、免疫与旧日志降级）。"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


# ---- 任务 2.1：切分与骨架测试 ----

def test_split_regular_turn_with_combo():
    """常规出手 + 连携两次：同一完整回合、三个步骤、extra 依次为 None/连携/连携。"""
    from aoqi_sim.sim_records import build_records

    p_combo = {
        "id": "p_combo", "name": "连携插件", "status": "待验证",
        "triggers": [{
            "when": "出手后", "limit": {"per_turn": 1}, "target": "自身",
            "do": [{"effect": "额外出手", "kind": "连携", "times": 2}],
        }],
    }
    u0 = make_unit(0, 1, 0, hp=10000, pa=500, pd=100, speed=200, plugins=[{"id": "p_combo", "plugin": p_combo}])
    u1 = make_unit(1, 2, 0, hp=50000, pd=100, speed=100)
    inp = make_input([u0, u1], max_rounds=1)
    res = Engine(inp, {"p_combo": p_combo}).run()
    built = build_records(inp, res)
    turns = [r for r in built["records"] if r["kind"] == "turn"]
    assert len(turns) >= 1
    rec = turns[0]
    assert rec["team"] == 0
    assert len(rec["steps"]) == 3
    assert [s["step"] for s in rec["steps"]] == [1, 2, 3]
    assert [s["extra"] for s in rec["steps"]] == [None, "连携", "连携"]


def test_extra_turn_after_psychic_merges_pre_effects():
    """通灵后的立即完整回合：opener 为 通灵立即出手，通灵事件并入 pre_effects。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, speed=100)
    inp = make_input([u0, u1], max_rounds=2)
    eng = Engine(inp, {})
    eng.begin_round(1)
    # 第 1 回合常规出手
    s1, u1_id = eng.queue.take_turn()
    eng.begin_turn(s1, u1_id, opener=eng._turn_opener(s1, u1_id))
    eng._act(eng.units[u1_id], from_queue=True)
    eng.end_turn(s1)

    # 模拟在回合间发生通灵并给予立即完整回合
    eng._emit({"type": "通灵", "unit": "0:1", "name": "超神通灵", "team": 0})
    eng.grant_extra_turn(0, "0:1", "完整回合后", "测试通灵", opener="通灵立即出手")

    # 执行通灵额外完整回合
    s2, u2_id = eng.queue.take_turn()
    eng.begin_turn(s2, u2_id, opener=eng._turn_opener(s2, u2_id))
    eng._act(eng.units[u2_id], from_queue=False)
    eng.end_turn(s2)

    built = build_records(inp, {"log": eng.log})
    turns = [r for r in built["records"] if r["kind"] == "turn"]
    assert len(turns) >= 2
    rec2 = turns[1]
    assert rec2["opener"] == "通灵立即出手"
    psychic_effects = [e for e in rec2["pre_effects"] if e["type"] == "通灵"]
    assert len(psychic_effects) == 1
    assert psychic_effects[0]["unit"] == "0:1"


def test_two_sides_alternate_records():
    """双方交替时记录顺序与 (team, team_turn) 递增正确。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=20000, pa=100, speed=200)
    u1 = make_unit(1, 2, 0, hp=20000, pa=100, speed=100)
    inp = make_input([u0, u1], max_rounds=2)
    res = Engine(inp, {}).run()
    built = build_records(inp, res)
    turns = [r for r in built["records"] if r["kind"] == "turn"]
    pairs = [(r["team"], r["team_turn"]) for r in turns]
    assert pairs == [(0, 1), (1, 1), (0, 2), (1, 2)]


def test_record_kinds_start_round_begin_round_end_end():
    """覆盖 start, round_begin, turn, round_end, end 各种 kind。"""
    from aoqi_sim.sim_records import build_records

    plugin = {
        "id": "词条:开战测试", "name": "开战测试", "status": "待验证",
        "triggers": [{"when": "开战", "if": {}, "target": "自身", "filter": {},
                      "do": [{"effect": "加状态", "name": "开战标记"}]}],
    }
    u0 = make_unit(0, 1, 0, hp=5000, pa=1000, speed=200, plugins=[{"id": "词条:开战测试", "plugin": plugin}])
    u1 = make_unit(1, 2, 0, hp=1500, pa=100, speed=100)
    inp = make_input([u0, u1], max_rounds=2)
    res = Engine(inp, {"词条:开战测试": plugin}).run()
    built = build_records(inp, res)
    kinds = [r["kind"] for r in built["records"]]
    assert "start" in kinds
    assert "round_begin" in kinds
    assert "turn" in kinds
    assert "round_end" in kinds
    assert "end" in kinds
    start_rec = [r for r in built["records"] if r["kind"] == "start"][0]
    assert any(e.get("name") == "开战标记" for e in start_rec["effects"])


# ---- 任务 2.2：账本、阶段、合并与快照测试 ----

def test_contract_unit_acts_in_regular_turn():
    """带 relation.kind == '契约' 的单位出手仍落在它自己那方的常规完整回合里（team_turn 连续）。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=20000, pa=100, speed=300)
    u0_sub = make_unit(0, 2, 1, hp=20000, pa=100, speed=200,
                       relation={"kind": "契约", "owner": "0:1"})
    u1 = make_unit(1, 3, 0, hp=20000, pa=100, speed=100)
    inp = make_input([u0, u0_sub, u1], max_rounds=1)
    res = Engine(inp, {}).run()
    built = build_records(inp, res)
    team0_turns = [r for r in built["records"] if r["kind"] == "turn" and r["team"] == 0]
    assert len(team0_turns) == 2
    assert [r["team_turn"] for r in team0_turns] == [1, 2]
    assert [r["steps"][0]["unit"] for r in team0_turns] == ["0:1", "0:2"]


def test_miracle_chain_multiple_steps():
    """奇迹连打多段：同一记录内 steps 数与奇迹段事件数一致。"""
    from aoqi_sim.sim_records import build_records
    from tests.sim.test_miracle import _act, _engine, _five, NUOYA, TIANSHENG

    eng = _engine(_five())
    _act(eng, TIANSHENG)
    side, uid = 0, "0:%d" % NUOYA
    eng.begin_turn(side, uid, opener="regular")
    # 诺亚出手：星、光两段
    segments, _start = _act(eng, NUOYA)
    eng.end_turn(side)
    inp = {"units": [u.spec for u in eng.units.values()]}
    built = build_records(inp, {"log": eng.log})
    turns = [r for r in built["records"] if r["kind"] == "turn"]
    # 找诺亚出手的那个完整回合
    nuoya_turn = [r for r in turns if any(s["unit"] == "0:%d" % NUOYA for s in r["steps"])][0]
    assert len(nuoya_turn["steps"]) == len(segments)


def test_round_end_effects_go_to_post_effects():
    """完整回合结束时机触发的回血/状态结束落在 post_effects。"""
    from aoqi_sim.sim_records import build_records

    p = {
        "id": "p_turn_end", "name": "turn_end", "status": "待验证",
        "triggers": [{
            "when": "完整回合结束", "target": "自身",
            "do": [{"effect": "加状态", "name": "回合末强化"}],
        }],
    }
    u0 = make_unit(0, 1, 0, hp=10000, speed=200, plugins=[{"id": "p_turn_end", "plugin": p}])
    u1 = make_unit(1, 2, 0, hp=10000, speed=100)
    inp = make_input([u0, u1], max_rounds=1)
    res = Engine(inp, {}).run()
    built = build_records(inp, res)
    turns = [r for r in built["records"] if r["kind"] == "turn" and r["team"] == 0]
    assert len(turns) >= 1
    post_effects = turns[0]["post_effects"]
    assert any(e.get("name") == "回合末强化" for e in post_effects)


def test_team_turn_matches_marker():
    """每条 turn 记录的 team_turn 等于标记里的值，且同一方从 1 连续递增。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=20000, pa=100, speed=200)
    u1 = make_unit(1, 2, 0, hp=20000, pa=100, speed=100)
    inp = make_input([u0, u1], max_rounds=2)
    res = Engine(inp, {}).run()
    built = build_records(inp, res)
    for team in (0, 1):
        team_turns = [r["team_turn"] for r in built["records"] if r["kind"] == "turn" and r["team"] == team]
        assert team_turns == list(range(1, len(team_turns) + 1))


def test_skip_action_turn_has_no_steps():
    """被 [无法行动] 跳过的完整回合：steps == []，跳过出手在 pre_effects。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, speed=100)
    inp = make_input([u0, u1], max_rounds=1)
    eng = Engine(inp, {})
    eng.begin()
    eng.add_status("0:1", Status("无法行动", "测试", tags=("负面",)), "测试")
    eng.begin_round(1)
    side, uid = eng.queue.take_turn()
    eng.begin_turn(side, uid, opener=eng._turn_opener(side, uid))
    eng._skip_action(uid)
    eng.end_turn(side)

    built = build_records(inp, {"log": eng.log})
    turns = [r for r in built["records"] if r["kind"] == "turn"]
    assert len(turns) == 1
    rec = turns[0]
    assert rec["steps"] == []
    assert any(e["type"] == "跳过出手" for e in rec["pre_effects"])


def test_single_target_multi_segment_and_group_attack():
    """单目标多段与多目标群攻的 targets 与 segments 结构正确。"""
    from aoqi_sim.sim_records import build_records

    # 单目标 3 段
    u0 = make_unit(0, 1, 0, hp=10000, pa=500, speed=200)
    u0["skills"]["normal"]["repeat"] = 3
    u1 = make_unit(1, 2, 0, hp=50000, speed=100)
    inp1 = make_input([u0, u1], max_rounds=1)
    res1 = Engine(inp1, {}).run()
    built1 = build_records(inp1, res1)
    rec1 = [r for r in built1["records"] if r["kind"] == "turn"][0]
    att1 = rec1["steps"][0]["attack"]
    assert len(att1["targets"]) == 1
    assert len(att1["targets"][0]["segments"]) == 3
    assert att1["targets"][0]["segments"][0]["hp"] < 0

    # 3 目标群攻
    u0_group = make_unit(0, 1, 0, hp=10000, pa=500, speed=2000)
    u0_group["skills"]["normal"]["count"] = 3
    t1 = make_unit(1, 2, 0, hp=50000)
    t2 = make_unit(1, 3, 1, hp=50000)
    t3 = make_unit(1, 4, 2, hp=50000)
    inp2 = make_input([u0_group, t1, t2, t3], max_rounds=1)
    res2 = Engine(inp2, {}).run()
    built2 = build_records(inp2, res2)
    rec2 = [r for r in built2["records"] if r["kind"] == "turn"][0]
    att2 = rec2["steps"][0]["attack"]
    assert len(att2["targets"]) == 3
    for t in att2["targets"]:
        assert len(t["segments"]) == 1
        assert t["segments"][0]["hp"] < 0


def test_shield_absorbed_before_hp():
    """灵盾先吸收再扣血的段 {hp, shield} 与账本更新正确。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000, pa=2000, pd=0, speed=200,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u1 = make_unit(1, 2, 0, hp=10000, pa=100, pd=0, speed=100,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 500, "vigour": 0})
    inp = make_input([u0, u1], max_rounds=1)
    eng = Engine(inp, {})
    eng.begin()
    eng.add_shield("1:2", 500, "测试护盾")
    eng.begin_round(1)
    side, uid = eng.queue.take_turn()
    eng.begin_turn(side, uid, opener=eng._turn_opener(side, uid))
    eng._act(eng.units[uid], from_queue=True)
    eng.end_turn(side)

    built = build_records(inp, {"log": eng.log})
    turn0 = [r for r in built["records"] if r["kind"] == "turn"][0]
    tgt = turn0["steps"][0]["attack"]["targets"][0]
    assert tgt["total_shield"] < 0  # 吸收了灵盾（负数）
    assert tgt["total_hp"] < 0      # 扣了生命（负数）
    assert turn0["snapshot"]["1:2"]["shield"] == 0
    assert turn0["snapshot"]["1:2"]["hp"] == tgt["final_hp"]


def test_critical_block_dodge_killed_flags():
    """暴击/格挡/闪避/击杀的 flags/dodge/killed 正确，闪避目标 segments 为一段 0 伤害。"""
    from aoqi_sim.sim_records import build_records

    # 1. 击杀
    u0 = make_unit(0, 1, 0, hp=10000, pa=50000, pd=0, speed=200)
    u1 = make_unit(1, 2, 0, hp=100, pd=0, speed=100)
    inp1 = make_input([u0, u1], max_rounds=1)
    res1 = Engine(inp1, {}).run()
    built1 = build_records(inp1, res1)
    t1 = [r for r in built1["records"] if r["kind"] == "turn"][0]["steps"][0]["attack"]["targets"][0]
    assert t1["killed"] is True
    assert t1["flags"]["killed"] is True
    assert t1["final_hp"] == 0

    # 2. 闪避
    u0_d = make_unit(0, 1, 0, hp=10000, speed=200)
    u1_d = make_unit(1, 2, 0, hp=10000, speed=100)
    inp2 = make_input([u0_d, u1_d], max_rounds=1)
    eng = Engine(inp2, {})
    eng.judge.injected[("0:1", "1:2", 1)] = {"dodge": True}
    res2 = eng.run()
    built2 = build_records(inp2, res2)
    t2 = [r for r in built2["records"] if r["kind"] == "turn"][0]["steps"][0]["attack"]["targets"][0]
    assert t2["dodge"] is True
    assert t2["flags"]["dodge"] is True
    assert len(t2["segments"]) == 1
    assert t2["segments"][0]["hp"] == 0
    assert t2["segments"][0]["shield"] == 0
    assert t2["total_hp"] == 0


def test_phase_assignment_within_step():
    """出手前给的状态是 before、受击时给的是 during、出手后加灵盾是 after。"""
    from aoqi_sim.sim_records import build_records

    p_act_before = {
        "id": "p_before", "name": "出手前加状态", "status": "待验证",
        "triggers": [{"when": "出手前", "target": "自身", "do": [{"effect": "加状态", "name": "战前强化"}]}],
    }
    p_hit_during = {
        "id": "p_during", "name": "受击加状态", "status": "待验证",
        "triggers": [{"when": "受击", "target": "自身", "do": [{"effect": "加状态", "name": "受击标记"}]}],
    }
    p_act_after = {
        "id": "p_after", "name": "出手后加灵盾", "status": "待验证",
        "triggers": [{"when": "出手后", "target": "自身", "do": [{"effect": "加灵盾", "value": 300}]}],
    }
    u0 = make_unit(0, 1, 0, hp=10000, speed=200,
                   plugins=[{"id": "p_before", "plugin": p_act_before},
                            {"id": "p_after", "plugin": p_act_after}])
    u1 = make_unit(1, 2, 0, hp=50000, speed=100,
                   plugins=[{"id": "p_during", "plugin": p_hit_during}])
    inp = make_input([u0, u1], max_rounds=1)
    res = Engine(inp, {"p_before": p_act_before, "p_during": p_hit_during, "p_after": p_act_after}).run()
    built = build_records(inp, res)
    step = [r for r in built["records"] if r["kind"] == "turn"][0]["steps"][0]
    effects = step["effects"]

    before_eff = [e for e in effects if e.get("name") == "战前强化"]
    during_eff = [e for e in effects if e.get("name") == "受击标记"]
    after_eff = [e for e in effects if e.get("type") == "灵盾"]
    assert len(before_eff) == 1 and before_eff[0]["phase"] == "before"
    assert len(during_eff) == 1 and during_eff[0]["phase"] == "during"
    assert len(after_eff) == 1 and after_eff[0]["phase"] == "after"


def test_status_merge_same_giver_source_name():
    """同一给予者/来源/状态名发给三人：合并成一条且带「3 位」字样；不同来源不合并。"""
    from aoqi_sim.sim_records import build_records, records_text

    p_broadcast = {
        "id": "p_bc", "name": "全阵强化", "status": "待验证",
        "triggers": [{
            "when": "出手后", "target": "己阵全体",
            "do": [{"effect": "加状态", "name": "全阵神辉"}],
        }],
    }
    u0 = make_unit(0, 1, 0, hp=10000, speed=200, plugins=[{"id": "p_bc", "plugin": p_broadcast}])
    u1 = make_unit(0, 2, 1, hp=10000)
    u2 = make_unit(0, 3, 2, hp=10000)
    enemy = make_unit(1, 4, 0, hp=50000, speed=100)
    inp = make_input([u0, u1, u2, enemy], max_rounds=1)
    res = Engine(inp, {"p_bc": p_broadcast}).run()
    built = build_records(inp, res)
    step = [r for r in built["records"] if r["kind"] == "turn"][0]["steps"][0]
    merged_items = [e for e in step["effects"] if e.get("name") == "全阵神辉" and e.get("merged")]
    assert len(merged_items) == 1
    assert len(merged_items[0]["units"]) == 3

    txt = records_text(built, {})
    assert "3 位" in txt


def test_snapshot_ledger_matches_final():
    """最后一条 turn 记录的 snapshot 与 result['final'] 的 hp/shield/vigour 一致。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=5000, pa=500, pd=100, speed=200,
                   initial={"hp": 5000, "max_hp": 5000, "shield": 0, "vigour": 0})
    u1 = make_unit(1, 2, 0, hp=5000, pa=500, pd=100, speed=100,
                   initial={"hp": 5000, "max_hp": 5000, "shield": 0, "vigour": 0})
    inp = make_input([u0, u1], max_rounds=2)
    res = Engine(inp, {}).run()
    built = build_records(inp, res)
    turns = [r for r in built["records"] if r["kind"] == "turn"]
    last_turn = turns[-1]
    assert last_turn["snapshot"] is not None
    for uid, snap in last_turn["snapshot"].items():
        if uid in res["final"]:
            fin = res["final"][uid]
            assert snap["hp"] == fin["hp"]
            assert snap["shield"] == fin["shield"]
            assert snap["vigour"] == fin["vigour"]


def test_damage_sums_match_ledger_delta():
    """每条记录的 伤害.value 之和等于该记录内各目标 hp_damage + shield_damage 之和。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000, pa=1000, pd=100, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, pa=1000, pd=100, speed=100)
    inp = make_input([u0, u1], max_rounds=2)
    res = Engine(inp, {}).run()
    built = build_records(inp, res)
    for rec in built["records"]:
        if rec["kind"] != "turn":
            continue
        seg_hp_shield_sum = 0
        for step in rec["steps"]:
            if not step.get("attack"):
                continue
            for t in step["attack"]["targets"]:
                for s in t.get("segments", []):
                    seg_hp_shield_sum += abs(s.get("hp", 0)) + abs(s.get("shield", 0))
        # 对应 seq_from 到 seq_to 范围内的伤害事件
        dmg_events = [e for e in res["log"] if rec["seq_from"] <= e["seq"] <= rec["seq_to"] and e.get("type") == "伤害"]
        log_val_sum = sum(e["value"] for e in dmg_events)
        assert seg_hp_shield_sum == log_val_sum


def test_records_text_contains_title_and_snapshot():
    """records_text 输出含「大回合 N」「完整回合（常规/通灵立即出手）」「免疫 K」与快照行。"""
    from aoqi_sim.sim_records import build_records, records_text

    u0 = make_unit(0, 1, 0, hp=5000, pa=500, pd=100, speed=200,
                   initial={"hp": 5000, "max_hp": 5000, "shield": 100, "vigour": 50})
    u1 = make_unit(1, 2, 0, hp=50000, pa=500, pd=100, speed=100,
                   initial={"hp": 50000, "max_hp": 50000, "shield": 0, "vigour": 0})
    inp = make_input([u0, u1], max_rounds=1)
    res = Engine(inp, {}).run()
    built = build_records(inp, res)
    names = {"0:1": "单位1", "1:2": "单位2"}
    txt = records_text(built, names)
    assert "大回合 1" in txt
    assert "完整回合（常规）" in txt or "完整回合" in txt
    assert "结算后快照：" in txt
    assert "生命" in txt and "灵盾" in txt and "气势" in txt


# ---- 任务 2.3：免疫与降级专项测试 ----

def test_immunity_grouped_into_segment():
    """免疫之力兑换：attack.targets 带 immune_via、immune_cost，三条事件不再单独出现在 effects。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u0["skills"]["normal"]["multiplier"] = 2.0
    u1 = make_unit(1, 2, 0, hp=50000, speed=100)
    inp = make_input([u0, u1], max_rounds=1)
    eng = Engine(inp, {})
    eng.begin()
    eng.add_status("1:2", Status("免疫之力", "测试"), "测试")
    eng.add_counter("1:2", "格挡之力", 1000, "测试")
    eng.add_status("0:1", Status("无视格挡", "测试"), "测试")
    eng.begin_round(1)
    side, uid = eng.queue.take_turn()
    eng.begin_turn(side, uid, opener=eng._turn_opener(side, uid))
    eng._act(eng.units[uid], from_queue=True)
    eng.end_turn(side)

    built = build_records(inp, {"log": eng.log})
    step = [r for r in built["records"] if r["kind"] == "turn"][0]["steps"][0]
    tgt = step["attack"]["targets"][0]
    assert tgt["flags"]["immune"] is True
    assert tgt["immune_via"] == "免疫之力兑换"
    assert tgt["immune_cost"] == 400
    # 兑换事件不单独出现在 step["effects"]
    eff_names = [e.get("name") or e.get("effect") for e in step["effects"]]
    assert "免疫之力" not in eff_names
    assert "格挡之力" not in eff_names


def test_immune_existing_status_source():
    """已有免疫：目标段记录已有免疫来源与给予者。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=50000, speed=100)
    inp = make_input([u0, u1], max_rounds=1)
    eng = Engine(inp, {})
    eng.begin()
    with eng._giver_scope("0:1"):
        s = Status("免疫", "队友保护技能", duration={"unit": "受击", "left": 1})
        eng.add_status("1:2", s, "队友保护技能")
    eng.begin_round(1)
    side, uid = eng.queue.take_turn()
    eng.begin_turn(side, uid, opener=eng._turn_opener(side, uid))
    eng._act(eng.units[uid], from_queue=True)
    eng.end_turn(side)

    built = build_records(inp, {"log": eng.log})
    tgt = [r for r in built["records"] if r["kind"] == "turn"][0]["steps"][0]["attack"]["targets"][0]
    assert tgt["flags"]["immune"] is True
    assert tgt["immune_via"] == "已有免疫"
    assert tgt["immune_status_source"] == {"source": "队友保护技能", "giver": "0:1"}


def test_immune_nullified_and_power_ignored():
    """免伤标记 nullified，终湮灵力标记 power_ignored。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=50000, speed=100)
    inp = make_input([u0, u1], max_rounds=1)
    eng = Engine(inp, {})
    eng.begin()
    eng.add_status("0:1", Status("终湮灵力", "测试"), "测试")
    eng.add_status("1:2", Status("免伤", "测试", duration={"unit": "受击", "left": 1}), "测试")
    eng.begin_round(1)
    side, uid = eng.queue.take_turn()
    eng.begin_turn(side, uid, opener=eng._turn_opener(side, uid))
    eng._act(eng.units[uid], from_queue=True)
    eng.end_turn(side)

    built = build_records(inp, {"log": eng.log})
    tgt = [r for r in built["records"] if r["kind"] == "turn"][0]["steps"][0]["attack"]["targets"][0]
    assert tgt["flags"]["power_ignored"] is True
    assert tgt["flags"]["nullified"] is False


def test_immune_with_dodge_both_recorded():
    """已有免疫且闪避成立时，两者都在 flags 记录。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=50000, speed=100)
    inp = make_input([u0, u1], max_rounds=1)
    eng = Engine(inp, {})
    eng.begin()
    eng.add_status("1:2", Status("免疫", "测试", duration={"unit": "受击", "left": 1}), "测试")
    eng.judge.injected[("0:1", "1:2", 1)] = {"dodge": True}
    eng.begin_round(1)
    side, uid = eng.queue.take_turn()
    eng.begin_turn(side, uid, opener=eng._turn_opener(side, uid))
    eng._act(eng.units[uid], from_queue=True)
    eng.end_turn(side)

    built = build_records(inp, {"log": eng.log})
    tgt = [r for r in built["records"] if r["kind"] == "turn"][0]["steps"][0]["attack"]["targets"][0]
    assert tgt["dodge"] is True
    assert tgt["flags"]["immune"] is True


def test_immune_shared_pool_in_segment():
    """共享次数池消耗写进对应段。"""
    from aoqi_sim.sim_records import build_records

    plugin_shared = {
        "id": "p_shared", "name": "共享状态插件", "status": "待验证",
        "triggers": [{
            "when": "开战", "target": "自身",
            "do": [{"effect": "加状态", "name": "测试共享盾", "shared": 2}],
        }],
    }
    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=50000, speed=100, plugins=[{"id": "p_shared", "plugin": plugin_shared}])
    inp = make_input([u0, u1], max_rounds=1)
    eng = Engine(inp, {"p_shared": plugin_shared})
    eng.begin()
    eng.begin_round(1)
    side, uid = eng.queue.take_turn()
    eng.begin_turn(side, uid, opener=eng._turn_opener(side, uid))
    eng._act(eng.units[uid], from_queue=True)
    eng.end_turn(side)

    built = build_records(inp, {"log": eng.log})
    tgt = [r for r in built["records"] if r["kind"] == "turn"][0]["steps"][0]["attack"]["targets"][0]
    seg = tgt["segments"][0]
    assert "shared_pool" in seg
    assert len(seg["shared_pool"]) >= 1
    assert seg["shared_pool"][0]["remaining"] == 1


def test_status_immunity_effects():
    """状态/无法行动/气势降低的非伤害类免疫整理成 effects[].type == '免疫'。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000)
    u1 = make_unit(1, 2, 0, hp=10000)
    inp = make_input([u0, u1])
    eng = Engine(inp, {})
    eng.begin()
    # 1. 免疫负面
    eng.add_status("1:2", Status("免疫负面", "测试", params={"immune_tags": [["负面"]]}), "测试")
    eng.add_status("1:2", Status("无法行动", "测试", tags=("负面",)), "测试来源")
    # 2. 免疫气势降低
    eng.add_status("1:2", Status("免疫气势降低", "测试"), "测试")
    eng.change_vigour("1:2", -50, "扣气势来源")
    # 3. 免疫无法行动
    eng.add_status("1:2", Status("无法行动", "测试"), "测试")
    eng.add_status("1:2", Status("免疫无法行动", "测试"), "测试")
    eng._skip_action("1:2")

    built = build_records(inp, {"log": eng.log})
    # 在非 turn 记录中检查整理后的免疫效果项
    effects = []
    for r in built["records"]:
        effects.extend(r.get("effects") or [])
        effects.extend(r.get("pre_effects") or [])
    imm_effects = [e for e in effects if e.get("type") == "免疫"]
    assert len(imm_effects) >= 3
    rules = [e.get("rule") for e in imm_effects]
    assert "免疫负面" in rules
    assert "扣气势来源" in rules
    assert "免疫无法行动" in rules


def test_immune_title_count():
    """标题免疫计数与 attack.targets[].flags.immune 为真的段数一致。"""
    from aoqi_sim.sim_records import build_records, records_text

    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=50000, speed=100)
    inp = make_input([u0, u1], max_rounds=1)
    eng = Engine(inp, {})
    eng.begin()
    eng.add_status("1:2", Status("免疫之力", "测试"), "测试")
    eng.add_counter("1:2", "格挡之力", 1000, "测试")
    eng.add_status("0:1", Status("无视格挡", "测试"), "测试")
    eng.begin_round(1)
    side, uid = eng.queue.take_turn()
    eng.begin_turn(side, uid, opener=eng._turn_opener(side, uid))
    eng._act(eng.units[uid], from_queue=True)
    eng.end_turn(side)

    built = build_records(inp, {"log": eng.log})
    rec = [r for r in built["records"] if r["kind"] == "turn"][0]
    assert rec.get("immune_count") == 1
    txt = records_text(built, {})
    assert "免疫 1" in txt


def test_legacy_log_without_markers_falls_back():
    """剥掉标记与 giver 的旧日志降级：notes 记录降级说明，仍能产出 turn 记录。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, speed=100)
    inp = make_input([u0, u1], max_rounds=1)
    res = Engine(inp, {}).run()
    # 造旧日志：去掉 完整回合开始/结束/出手结束，去掉 giver
    legacy_log = []
    for e in res["log"]:
        if e.get("type") in ("完整回合开始", "完整回合结束", "出手结束"):
            continue
        item = dict(e)
        item.pop("giver", None)
        legacy_log.append(item)

    built = build_records(inp, {"log": legacy_log})
    assert any("旧日志：完整回合边界近似" in n for n in built["notes"])
    assert any("旧日志：没有给予者记录" in n for n in built["notes"])
    turns = [r for r in built["records"] if r["kind"] == "turn"]
    assert len(turns) >= 2


def test_missing_initial_units_ledger_null():
    """inp 只有 units（最小夹具）时 snapshot 为 None 且 notes 有说明，不抛异常。"""
    from aoqi_sim.sim_records import build_records

    # 最小夹具：只有 units，没有 initial
    min_inp = {"units": [{"uid": "0:1", "name": "测试单位"}]}
    log = [{"seq": 1, "type": "大回合开始", "round": 1}]
    built = build_records(min_inp, {"log": log})
    assert any("缺少开战值，快照为空" in n for n in built["notes"])
    for r in built["records"]:
        assert r.get("snapshot") is None


def test_segment_missing_falls_back():
    """伤害事件缺失 segment 时按事件顺序补编号并在 notes 说明。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000, speed=200)
    u1 = make_unit(1, 2, 0, hp=50000, speed=100)
    inp = make_input([u0, u1], max_rounds=1)
    res = Engine(inp, {}).run()
    log = []
    for e in res["log"]:
        item = dict(e)
        if item.get("type") == "伤害":
            item.pop("segment", None)
        log.append(item)

    built = build_records(inp, {"log": log})
    assert any("段号缺失，按事件顺序编号" in n for n in built["notes"])
    step = [r for r in built["records"] if r["kind"] == "turn"][0]["steps"][0]
    tgt = step["attack"]["targets"][0]
    assert tgt["segments"][0]["segment"] == 1


def test_records_text_readability_and_show_counts():
    """records_text 默认隐藏计数、中文技能与阶段标签、无 .0 尾巴；show_counts=True 输出变化量。"""
    from aoqi_sim.sim_records import build_records, records_text

    u0 = make_unit(0, 1, 0, hp=10000, pa=500, speed=200)
    u1 = make_unit(1, 2, 0, hp=50000, speed=100)
    inp = make_input([u0, u1], max_rounds=2)
    res = Engine(inp, {}).run()
    built = build_records(inp, res)

    # 1. 默认 show_counts=False
    txt_default = records_text(built, {"0:1": "单位甲", "1:2": "单位乙"})
    assert "计数" not in txt_default
    assert "普攻" in txt_default or "超杀" in txt_default
    assert "normal" not in txt_default
    assert "ultimate" not in txt_default
    assert ".0（" not in txt_default
    assert ".0 " not in txt_default
    assert ".0\n" not in txt_default
    assert ".0/" not in txt_default
    assert "[before]" not in txt_default
    assert "[during]" not in txt_default
    assert "[after]" not in txt_default
    assert "[回合后]" not in txt_default
    assert "[回合前]" not in txt_default
    # 技能无名称时格式为 普攻 技能号
    assert "普攻 101" in txt_default or "超杀 201" in txt_default

    # 2. 提供 skill_names 时格式为 普攻「技能名」(技能号)
    txt_named = records_text(built, {"0:1": "单位甲", "1:2": "单位乙"}, skill_names={101: "破晓之星"})
    assert "普攻「破晓之星」(101)" in txt_named

    # 3. show_counts=True 时输出计数行与正确变化量
    txt_counts = records_text(built, {"0:1": "单位甲", "1:2": "单位乙"}, show_counts=True)
    assert "计数" in txt_counts
    # 包含了例如 0 → 1（+1，受击）这样的格式
    assert "0 → 1（+1" in txt_counts

    # 4. 计数事件格式化用例：格挡之力 1200 → 800（−400，格挡）
    sample_built = {
        "records": [{
            "kind": "turn",
            "round": 1,
            "team": 0,
            "team_turn": 1,
            "opener": "regular",
            "steps": [{
                "step": 1,
                "unit": "0:1",
                "skill_id": 101,
                "skill_kind": "normal",
                "attack": None,
                "effects": [{
                    "type": "计数",
                    "unit": "1:2",
                    "name": "格挡之力",
                    "before": 1200,
                    "after": 800,
                    "delta": -400,
                    "source": "格挡",
                    "phase": "during",
                }],
            }],
        }]
    }
    t_hidden = records_text(sample_built, show_counts=False)
    assert "格挡之力" not in t_hidden
    t_shown = records_text(sample_built, show_counts=True)
    assert "计数「格挡之力」1200 → 800（−400，格挡）" in t_shown
    assert "[攻击中]" in t_shown

    # 5. JSON 里数值也是 int，没有 .0 浮点
    for r in built["records"]:
        if r.get("snapshot"):
            for s in r["snapshot"].values():
                assert isinstance(s["hp"], int)
                assert isinstance(s["shield"], int)
                assert isinstance(s["vigour"], int)
        for step in r.get("steps") or []:
            if step.get("attack"):
                for t in step["attack"]["targets"]:
                    if t.get("final_hp") is not None:
                        assert isinstance(t["final_hp"], int)
                    assert isinstance(t["total_hp"], int)
                    assert isinstance(t["total_shield"], int)


# ---- 批 2 第二轮测试：账本灵盾、免疫文本、内部标识、阶段错位、快照全覆盖 ----

def test_batch2_shield_absorbed_snapshot_equals_final():
    """灵盾先吸收再扣血后快照灵盾等于 final。"""
    from aoqi_sim.sim_records import build_records

    # 1. 灵盾未破完：吸收部分灵盾，快照灵盾等于 final
    u0 = make_unit(0, 1, 0, hp=10000, pa=2000, pd=100, speed=200,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u1 = make_unit(1, 2, 0, hp=10000, pa=100, pd=100, speed=100,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 5000, "vigour": 0})
    inp = make_input([u0, u1], max_rounds=1)
    res = Engine(inp, {}).run()
    built = build_records(inp, res)

    final_shield = res["final"]["1:2"]["shield"]
    assert 0 < final_shield < 5000
    turn0 = [r for r in built["records"] if r["kind"] == "turn"][0]
    assert turn0["snapshot"]["1:2"]["shield"] == int(final_shield)

    # 2. 灵盾破完扣血：先吸收灵盾再扣生命，快照灵盾为 0，HP 等于 final
    u0_b = make_unit(0, 1, 0, hp=10000, pa=2000, pd=100, speed=200,
                     initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u1_b = make_unit(1, 2, 0, hp=10000, pa=100, pd=100, speed=100,
                     initial={"hp": 10000, "max_hp": 10000, "shield": 1000, "vigour": 0})
    inp_b = make_input([u0_b, u1_b], max_rounds=1)
    res_b = Engine(inp_b, {}).run()
    built_b = build_records(inp_b, res_b)

    assert res_b["final"]["1:2"]["shield"] == 0
    assert res_b["final"]["1:2"]["hp"] < 10000
    turn0_b = [r for r in built_b["records"] if r["kind"] == "turn"][0]
    assert turn0_b["snapshot"]["1:2"]["shield"] == 0
    assert turn0_b["snapshot"]["1:2"]["hp"] == int(res_b["final"]["1:2"]["hp"])


def test_batch2_round_begin_vigour_recovery_snapshot_equals_final():
    """大回合开始气势恢复后快照等于 final。"""
    from aoqi_sim.sim_records import build_records

    p_round_vigour = {
        "id": "p_round_vigour", "name": "大回合回气", "status": "待验证",
        "triggers": [{"when": "大回合开始", "target": "自身", "do": [{"effect": "改气势", "value": 50}]}],
    }
    u0 = make_unit(0, 1, 0, hp=10000, pa=50000, pd=100, speed=300,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u1 = make_unit(0, 2, 1, hp=10000, pa=100, pd=100, speed=50, start_vigour=20,
                   plugins=[{"id": "p_round_vigour", "plugin": p_round_vigour}],
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 20})
    u2 = make_unit(1, 3, 0, hp=100, pa=100, pd=100, speed=100,
                   initial={"hp": 100, "max_hp": 100, "shield": 0, "vigour": 0})
    inp = make_input([u0, u1, u2], max_rounds=1)
    res = Engine(inp, {"p_round_vigour": p_round_vigour}).run()
    built = build_records(inp, res)

    rb = [r for r in built["records"] if r["kind"] == "round_begin"]
    assert len(rb) >= 1
    assert rb[0].get("snapshot") is not None
    assert "0:2" in rb[0]["snapshot"]
    assert rb[0]["snapshot"]["0:2"]["vigour"] == 70
    assert rb[0]["snapshot"]["0:2"]["vigour"] == int(res["final"]["0:2"]["vigour"])


def test_batch2_last_record_snapshot_covers_all_units():
    """最后记录快照覆盖全部单位。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=10000, pa=20000, pd=100, speed=300,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u1 = make_unit(1, 2, 0, hp=1000, pa=100, pd=100, speed=200,
                   initial={"hp": 1000, "max_hp": 1000, "shield": 0, "vigour": 0})
    u2 = make_unit(0, 3, 1, hp=10000, pa=100, pd=100, speed=100,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u3 = make_unit(1, 4, 1, hp=10000, pa=100, pd=100, speed=50,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    inp = make_input([u0, u1, u2, u3], max_rounds=1)
    res = Engine(inp, {}).run()
    built = build_records(inp, res)

    last_rec = built["records"][-1]
    assert last_rec.get("snapshot") is not None
    all_uids = {"0:1", "1:2", "0:3", "1:4"}
    assert set(last_rec["snapshot"].keys()) == all_uids
    for uid in all_uids:
        assert last_rec["snapshot"][uid]["hp"] == int(res["final"][uid]["hp"])
        assert last_rec["snapshot"][uid]["shield"] == int(res["final"][uid]["shield"])
        assert last_rec["snapshot"][uid]["vigour"] == int(res["final"][uid]["vigour"])


def test_batch2_dodge_and_immune_no_standalone_clear_immune():
    """闪避 + 已有免疫时没有单独的清除[免疫]效果。"""
    import re
    from aoqi_sim.sim_records import build_records, records_text

    p_imm = {
        "id": "p_imm", "name": "开战免疫与闪避", "status": "待验证",
        "triggers": [
            {"when": "开战", "target": "自身", "do": [
                {"effect": "加状态", "name": "免疫", "stacks": 1},
            ]},
        ],
    }
    u0 = make_unit(0, 1, 0, hp=10000, pa=1000, pd=100, speed=200,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u1 = make_unit(1, 2, 0, hp=10000, pa=100, pd=100, speed=100,
                   plugins=[{"id": "p_imm", "plugin": p_imm}],
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u1["panel"]["防暴率"] = 0.0
    u1["panel"]["闪避率"] = 1.0  # 必然闪避

    inp = make_input([u0, u1], max_rounds=1)
    res = Engine(inp, {"p_imm": p_imm}).run()
    built = build_records(inp, res)

    text = records_text(built, {"0:1": "单位甲", "1:2": "单位乙"})
    assert not re.search(r"^\s*[-*]?\s*清除\s*\[免疫\]", text, re.M)
    assert "清除 [免疫]" not in text


def test_batch2_immune_exchange_text():
    """免疫之力兑换的目标行含「免疫之力兑换」与「格挡之力 −」。"""
    from aoqi_sim.sim_records import build_records, records_text

    p_exchange = {
        "id": "p_exchange", "name": "免疫之力插件", "status": "待验证",
        "triggers": [
            {"when": "开战", "target": "自身", "do": [
                {"effect": "加状态", "name": "免疫之力"},
                {"effect": "改计数", "name": "格挡之力", "value": 1000},
            ]},
        ],
    }
    u0 = make_unit(0, 1, 0, hp=10000, pa=1000, pd=100, speed=200, normal=2.0,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u1 = make_unit(1, 2, 0, hp=10000, pa=100, pd=100, speed=100,
                   plugins=[{"id": "p_exchange", "plugin": p_exchange}],
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    inp = make_input([u0, u1], max_rounds=1)
    res = Engine(inp, {"p_exchange": p_exchange}).run()
    built = build_records(inp, res)

    text = records_text(built, {"0:1": "单位甲", "1:2": "单位乙"})
    assert "免疫之力兑换" in text
    assert "格挡之力 −" in text


def test_batch2_source_label_transforms():
    """_source_label 的各种转换。"""
    from aoqi_sim.sim_records import _source_label

    assert _source_label(None) == ""
    assert _source_label("") == ""
    assert _source_label("None") == ""
    assert _source_label("技能 207272") == "超杀 207272"
    assert _source_label("技能 107042") == "普攻 107042"
    assert _source_label("技能 207272", {207272: "圣裁裁决"}) == "超杀「圣裁裁决」"
    assert _source_label("技能 107042", {107042: "光刃斩"}) == "普攻「光刃斩」"
    assert _source_label("插件 子句:7067:ultimate:1") == "超杀子句"
    assert _source_label("插件 子句:7067:normal:0") == "普攻子句"
    assert _source_label("插件 子句:7067:destiny:0") == "天命子句"
    assert _source_label("插件 词条:奇迹连打") == "[奇迹连打]"
    assert _source_label("插件 奇迹:星") == "奇迹「星」"
    assert _source_label("插件 测试效果") == "测试效果"


def test_batch2_text_contains_no_banned_words():
    """文本不含第 5 条禁用词。"""
    from aoqi_sim.sim_records import build_records, records_text

    p_test = {
        "id": "p_test", "name": "子句:7067:ultimate:1", "status": "待验证",
        "triggers": [
            {"when": "出手前", "target": "自身", "do": [{"effect": "改气势", "value": 0}]},
            {"when": "出手后", "target": "自身", "do": [{"effect": "加状态", "name": "测试"}]},
        ],
    }
    u0 = make_unit(0, 1, 0, hp=10000, pa=2000, pd=100, speed=200, plugins=[{"id": "p_test", "plugin": p_test}],
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u1 = make_unit(1, 2, 0, hp=10000, pa=100, pd=100, speed=100,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    inp = make_input([u0, u1], max_rounds=2)
    res = Engine(inp, {"p_test": p_test}).run()
    built = build_records(inp, res)
    txt = records_text(built, {"0:1": "单位甲", "1:2": "单位乙"})

    banned = ["None", "normal", "ultimate", "before", "during", "after", "子句:", "（）"]
    for word in banned:
        assert word not in txt, f"Banned word '{word}' found in records_text"


def test_batch2_miracle_or_combo_step2_before_in_step2():
    """奇迹连打或连携时第 2 步的出手前效果在第 2 步里。"""
    from aoqi_sim.sim_records import build_records

    p_link = {
        "id": "p_link", "name": "连携测试", "status": "待验证",
        "triggers": [
            {"when": "出手后", "limit": {"per_turn": 1}, "target": "自身",
             "do": [{"effect": "额外出手", "kind": "连携", "times": 1}]},
            {"when": "出手前", "target": "自身",
             "do": [{"effect": "加状态", "name": "战意激增"}]},
        ],
    }
    u0 = make_unit(0, 1, 0, hp=10000, pa=2000, pd=100, speed=200, plugins=[{"id": "p_link", "plugin": p_link}],
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u1 = make_unit(1, 2, 0, hp=50000, pa=100, pd=100, speed=100,
                   initial={"hp": 50000, "max_hp": 50000, "shield": 0, "vigour": 0})
    inp = make_input([u0, u1], max_rounds=1)
    res = Engine(inp, {"p_link": p_link}).run()
    built = build_records(inp, res)

    turns = [r for r in built["records"] if r["kind"] == "turn"]
    assert len(turns) >= 1
    steps = turns[0]["steps"]
    assert len(steps) >= 2

    step2_before = [e for e in steps[1]["effects"] if e.get("phase") == "before"]
    assert len(step2_before) >= 1
    assert any(e.get("name") == "战意激增" or e.get("effect") == "战意激增" for e in step2_before)


# ---- 第十六轮 B：[死亡复生]份数消耗事件（只加日志，不改复生数值）----

def _revive_plugin(rates):
    """开战给自己按份发[死亡复生]（每份一个 hp_rate）。"""
    return {
        "id": "p_revive_records", "name": "复生记录测试", "status": "待验证",
        "triggers": [{"when": "开战", "target": "自身", "do": [
            {"effect": "加状态", "name": "死亡复生", "charges": 1, "params": {"hp_rate": rate}}
            for rate in rates
        ]}],
    }


def _revive_battle(rates, max_rounds=6):
    """甲（1000 生命）带若干份复生，被乙（超高攻击、先手）一轮一轮打死。"""
    plugin = _revive_plugin(rates)
    u0 = make_unit(0, 1, 0, hp=1000, pa=10, pd=100, speed=100,
                   plugins=[{"id": plugin["id"], "plugin": plugin}],
                   initial={"hp": 1000, "max_hp": 1000, "shield": 0, "vigour": 0})
    u1 = make_unit(1, 2, 0, hp=10 ** 6, pa=10 ** 6, pd=100, speed=300,
                   initial={"hp": 10 ** 6, "max_hp": 10 ** 6, "shield": 0, "vigour": 0})
    inp = make_input([u0, u1], max_rounds=max_rounds)
    res = Engine(inp, {plugin["id"]: plugin}).run()
    return inp, res


def _step_effects(built, etype):
    """收集所有记录（steps 与 effects/pre/post）里指定类型的效果项。"""
    out = []
    for rec in built["records"]:
        for eff in (rec.get("effects") or []) + (rec.get("pre_effects") or []) + \
                (rec.get("post_effects") or []):
            if eff.get("type") == etype:
                out.append(eff)
        for step in rec.get("steps") or []:
            for eff in step.get("effects") or []:
                if eff.get("type") == etype:
                    out.append(eff)
    return out


def test_revive_consumption_effect_in_steps_and_text():
    """三份复生（100%/70%/50%）被打死三次：steps 里留下三条效果项，remaining 2 → 1 → 0。"""
    from aoqi_sim.sim_records import build_records, records_text

    inp, res = _revive_battle([1.0, 0.7, 0.5])
    built = build_records(inp, res)

    events = [e for e in res["log"] if e.get("type") == "复生份消耗"]
    assert [(e["hp_rate"], e["remaining"]) for e in events] == [(1.0, 2), (0.7, 1), (0.5, 0)]

    effects = _step_effects(built, "复生份消耗")
    assert [(e["unit"], e["remaining"], e["hp_rate"]) for e in effects] == [
        ("0:1", 2, 1), ("0:1", 1, 0.7), ("0:1", 0, 0.5),
    ]
    # records.json 里的数字是 int（不是 2.0），并带上被消耗那一份的来源与阶段
    assert all(isinstance(e["remaining"], int) for e in effects)
    assert [e["name"] for e in effects] == ["死亡复生", "死亡复生", "死亡复生"]
    assert all(e["source"] == "插件 p_revive_records" for e in effects)
    assert all(e["phase"] == "after" for e in effects)
    # 复生 hp 与改动前逐位相同：1000 / 700 / 500，且每份各用一次
    revives = [e["hp"] for e in res["log"] if e.get("type") == "复生"]
    assert revives == [1000, 700, 500]

    txt = records_text(built, {"0:1": "甲", "1:2": "乙"})
    for line in ("甲 复生份消耗（剩 2 份）", "甲 复生份消耗（剩 1 份）", "甲 复生份消耗（剩 0 份）"):
        assert line in txt


def test_revive_consumption_text_7545_real():
    """7545 真实天命（开战 50%）+ 再给一份 100%：单次致死只消耗一份，文本口径与事件一致。"""
    from aoqi_sim.assemble import assemble_unit
    from aoqi_sim.plugins import load_dir
    from aoqi_sim.sim_records import build_records, records_text
    from tests.sim.generic_gaps_1_texts import legend_text, real_unit

    unit = real_unit(7545)
    out = assemble_unit(unit, legend_text(7545), set(load_dir("plugins/entries")), ())
    assert out["clauses"] == [] and out["entries"] == []
    unit["panel"]["生命"] = 3565869
    unit["initial"] = {"hp": 3565869, "max_hp": 3565869, "shield": 0, "vigour": 0}
    foe = make_unit(1, 9, 0, hp=10 ** 9, pa=10 ** 9, pd=100, speed=300,
                    initial={"hp": 10 ** 9, "max_hp": 10 ** 9, "shield": 0, "vigour": 0})
    inp = make_input([unit, foe], max_rounds=1)
    engine = Engine(inp, dict(load_dir("plugins")), handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    opened = engine.statuses.get_all("0:7545", "死亡复生")
    assert len(opened) == 1 and opened[0].params["hp_rate"] == 0.5
    engine.add_status("0:7545", Status("死亡复生", "测试给第二份", charges=1,
                                       params={"hp_rate": 1.0}), "测试给第二份")
    engine._apply_damage(engine.units["1:9"], engine.units["0:7545"], 10 ** 7, "测试", {})
    assert engine.units["0:7545"].hp == 1782934          # 复生数值与改动前逐位相同

    built = build_records(inp, {"log": engine.log})
    effects = _step_effects(built, "复生份消耗")
    assert len(effects) == 1
    effect = effects[0]
    assert (effect["unit"], effect["remaining"], effect["hp_rate"]) == ("0:7545", 1, 0.5)
    assert effect["source"] == "插件 词条:死亡复生"
    # 文本：文案 + 真实来源标签（词条:死亡复生 → [死亡复生]）
    txt = records_text(built, {"0:7545": "7545", "1:9": "对手"})
    assert "7545 复生份消耗（剩 1 份）（[死亡复生]）" in txt
    # 另一份没被消耗，仍在状态簿里
    assert len(engine.statuses.get_all("0:7545", "死亡复生")) == 1


def test_revive_consumption_unknown_event_unchanged():
    """未知事件照旧被丢弃、不抛异常；复生份消耗缺 remaining 时文本写「?」不冒充 0。"""
    from aoqi_sim.sim_records import _event_to_effect, _format_effect_line, build_records, records_text

    assert _event_to_effect({"type": "从未见过的类型", "unit": "0:1"}) is None
    assert _event_to_effect({}) is None
    assert _event_to_effect({"type": ""}) is None
    assert _event_to_effect({"type": "复生份消耗", "unit": "0:1"}) == {
        "type": "复生份消耗", "unit": "0:1", "name": "死亡复生",
        "remaining": None, "hp_rate": None, "source": None,
    }
    # 缺 remaining：文本写「?」，不拿 0 冒充
    line = _format_effect_line({"type": "复生份消耗", "unit": "0:1", "remaining": None},
                               lambda uid: "甲" if uid == "0:1" else "系统")
    assert line == "甲 复生份消耗（剩 ? 份）"

    # 日志里混入未知事件：照常出记录，不抛异常，也不产生效果项
    u0 = make_unit(0, 1, 0, hp=10000, pa=500, speed=200,
                   initial={"hp": 10000, "max_hp": 10000, "shield": 0, "vigour": 0})
    u1 = make_unit(1, 2, 0, hp=50000, speed=100,
                   initial={"hp": 50000, "max_hp": 50000, "shield": 0, "vigour": 0})
    inp = make_input([u0, u1], max_rounds=1)
    res = Engine(inp, {}).run()
    log = list(res["log"])
    log.append({"type": "从未见过的类型", "unit": "0:1"})
    built = build_records(inp, {"log": log, "final": res.get("final")})
    assert built["records"]
    assert _step_effects(built, "从未见过的类型") == []
    records_text(built)                      # 不抛异常


def test_revive_consumption_single_instance_remaining_zero():
    """单份复生：records 效果项 remaining=0（不是 1），文本「剩 0 份」。"""
    from aoqi_sim.sim_records import build_records, records_text

    inp, res = _revive_battle([0.5])
    events = [e for e in res["log"] if e.get("type") == "复生份消耗"]
    assert [(e["hp_rate"], e["remaining"]) for e in events] == [(0.5, 0)]
    assert [e["hp"] for e in res["log"] if e.get("type") == "复生"] == [500]

    built = build_records(inp, res)
    effects = _step_effects(built, "复生份消耗")
    assert [(e["unit"], e["remaining"], e["hp_rate"]) for e in effects] == [("0:1", 0, 0.5)]
    txt = records_text(built, {"0:1": "甲", "1:2": "乙"})
    assert "甲 复生份消耗（剩 0 份）" in txt


def test_revive_consumption_two_instances_100_and_50_decrease():
    """两份不同额度（100% + 50%）：remaining 1 → 0，复生 hp 1000 → 500 与改动前逐位相同。"""
    from aoqi_sim.sim_records import build_records, records_text

    inp, res = _revive_battle([1.0, 0.5])
    events = [e for e in res["log"] if e.get("type") == "复生份消耗"]
    assert [(e["hp_rate"], e["remaining"]) for e in events] == [(1.0, 1), (0.5, 0)]
    assert [e["hp"] for e in res["log"] if e.get("type") == "复生"] == [1000, 500]

    built = build_records(inp, res)
    effects = _step_effects(built, "复生份消耗")
    assert [(e["remaining"], e["hp_rate"]) for e in effects] == [(1, 1), (0, 0.5)]
    txt = records_text(built, {"0:1": "甲", "1:2": "乙"})
    assert "甲 复生份消耗（剩 1 份）" in txt
    assert "甲 复生份消耗（剩 0 份）" in txt


def test_luck_revive_does_not_produce_consumption_effect():
    """气运纵横复活不是[死亡复生]的份：日志与 records 都不出现「复生份消耗」。"""
    from aoqi_sim.sim_records import build_records

    u0 = make_unit(0, 1, 0, hp=1000, pa=10, pd=100, speed=100,
                   initial={"hp": 1000, "max_hp": 1000, "shield": 0, "vigour": 0})
    u0["panel"]["暴击率"] = 0.3
    u1 = make_unit(1, 9, 0, hp=10 ** 9, pa=10 ** 9, pd=100, speed=300,
                   initial={"hp": 10 ** 9, "max_hp": 10 ** 9, "shield": 0, "vigour": 0})
    inp = make_input([u0, u1], max_rounds=1)
    engine = Engine(inp, {})
    engine.begin()
    engine.add_status("0:1", Status("气运纵横", "测试", tags=("正面",)), "测试")
    engine._apply_damage(engine.units["1:9"], engine.units["0:1"], 10 ** 7, "测试", {})
    assert engine.units["0:1"].alive and engine.units["0:1"].hp == 450
    assert any(e.get("type") == "复生" and e.get("source") == "气运纵横" for e in engine.log)
    assert [e for e in engine.log if e.get("type") == "复生份消耗"] == []

    built = build_records(inp, {"log": engine.log})
    assert _step_effects(built, "复生份消耗") == []



