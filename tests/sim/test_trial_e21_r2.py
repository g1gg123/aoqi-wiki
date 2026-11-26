# -*- coding: utf-8 -*-
"""E 系列第 2 轮（2026-10-21）修复规格 R1～R3 的口径测试。全部使用合成数据。

- R1：[灵初被动]的大回合开始「回满气势」把气贯星河的额外 20 点并入恢复目标（100+20=120），
  不是在回满之后叠加（否则 140）。
- R2：[抢占先机]的立即回合在战报里也写在队首；比较队列时要把立即回合并进去。
- R3：克隆体只复制普攻/超杀/天命，不带本体的超级英雄、天觉召唤、龙形态；面板取本体并跟着
  模板识别后的最终面板更新。
"""
import copy
import os

from aoqi_sim.engine import Engine
from aoqi_sim.inputs import _attach_almighty, _identify_clones, sync_clone_panels
from aoqi_sim.plugins import load_dir
from aoqi_sim.rules.order import TurnQueue
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIB = load_dir(os.path.join(ROOT, "plugins"))


# ---------------------------------------------------------------- R1 气贯星河并入灵初回满目标


def _qiguan_input(with_passive):
    me = make_unit(0, 1, 0, hp=1000000)
    me["speed"] = 100
    me["plugins"] = [{"id": "星神:气贯星河", "params": {"gain": 20}}]
    if with_passive:
        me["plugins"].append("词条:灵初被动")
    return make_input([me, make_unit(1, 9, 0, hp=1000000)])


def test_qiguan_merges_into_lingchu_restore_target():
    """E 第 2 轮 R1：第 2 大回合气势 = 100+20 = 120，不是 100+20+20 = 140。"""
    engine = Engine(_qiguan_input(True), LIB, handlers={})
    engine.begin()
    engine.begin_round(1)
    engine.units["0:1"].vigour = 0                    # 第 1 大回合末气势清零（超杀后）
    engine.begin_round(2)
    assert engine.units["0:1"].vigour == 120
    events = [event for event in engine.log
              if event["type"] == "气势" and event.get("unit") == "0:1" and event.get("round") == 2]
    assert sum(event["after"] - event["before"] for event in events) == 120


def test_qiguan_keeps_additive_trigger_for_non_lingchu():
    """非灵初单位没有回满气势，保留原来的独立 +20（没有战报样本，维持旧行为）。"""
    engine = Engine(_qiguan_input(False), LIB, handlers={})
    engine.begin()
    engine.begin_round(1)
    engine.units["0:1"].vigour = 0
    engine.begin_round(2)
    assert engine.units["0:1"].vigour == 20


def test_qiguan_does_not_lower_existing_vigour():
    """已经 120 / 130 的单位保持原值（战报 e11-b #15/#16、e11-a #17 的 120/130）。"""
    for start in (120, 130):
        engine = Engine(_qiguan_input(True), LIB, handlers={})
        engine.begin()
        engine.begin_round(1)
        engine.units["0:1"].vigour = start
        engine.begin_round(2)
        assert engine.units["0:1"].vigour == start


def test_qiguan_plugin_declares_restore_bonus_and_condition():
    plugin = LIB["星神:气贯星河"]
    assert plugin["restore_vigour_bonus"] == "$gain" and plugin["params"]["gain"] == 20
    trigger = plugin["triggers"][0]
    assert trigger["if"] == {"round.gte": 2, "owner.no_status": "灵初被动"}  # 灵初走恢复目标，不重复触发


# ---------------------------------------------------------------- R2 [抢占先机] 队列快照


def test_snapshot_include_immediate_merges_front_in_execution_order():
    """立即回合按执行顺序并入该方队首：战报 seqa/seqb 把[抢占先机]的额外回合写在队首。"""
    queue = TurnQueue()
    queue.queues = {0: ["0:a", "0:b"], 1: ["1:c"]}
    queue.grant_now(0, "0:x")
    queue.grant_now(1, "1:y")
    queue.grant_now(0, "0:z")
    assert queue.snapshot() == {0: ["0:a", "0:b"], 1: ["1:c"]}
    assert queue.snapshot(include_immediate=True) == {
        0: ["0:x", "0:z", "0:a", "0:b"], 1: ["1:y", "1:c"]}


def test_preempt_turn_is_immediate_and_keeps_regular_slot():
    """大回合开始获得[抢占先机]：立即回合排在常规队列之前，常规队列里仍保留本单位的位置。"""
    from aoqi_sim.status import Status
    engine = Engine(make_input([make_unit(0, 1, 0, hp=1000000, speed=100),
                                make_unit(1, 9, 0, hp=1000000, speed=90)]), LIB, handlers={})
    engine.begin()
    engine.add_status("0:1", Status("抢占先机", "测试"), "测试")
    engine.begin_round(1)
    # immediate 是 (阵营, uid, advance) 三元组。advance 只在「该单位不是本方常规队列队首」时为 False
    # （真·插队，见 engine.begin_round 的注释与 test_order_queue）；这里 0:1 就是队首 ⇒ advance=True。
    assert [(side, uid) for side, uid, _advance in engine.queue.immediate] == [(0, "0:1")]
    assert [advance for _side, _uid, advance in engine.queue.immediate] == [True]
    assert engine.queue.snapshot()[0].count("0:1") == 1
    assert engine.queue.snapshot(include_immediate=True)[0][0] == "0:1"


# ---------------------------------------------------------------- R3 克隆体不继承本体专属能力


def _input_unit(uid, team, slot, race, name="", panel=None, relation=None):
    return {"uid": uid, "team": team, "fighter_id": uid.split(":")[1], "race_id": race,
            "base_race_id": race, "name": name, "slot": slot, "panel": panel,
            "skills": {}, "relation": relation, "tags": [], "plugins": []}


def test_identify_clones_drops_owner_only_fields():
    """克隆体在 from-report 路径也要去掉超级英雄/天觉召唤/龙形态/通灵技（R3 e11-b 0:3386）。"""
    owner = _input_unit("0:1", 0, 4, 6777, name="造物铸生·以撒", panel={"生命": 4191850})
    clone = _input_unit("0:3351", 0, 5, 7580, name="造物铸生·以撒")
    clone.update({"almighty": {"form": 7581}, "summon": {"uid": "x"},
                  "form_skills": {"normal": {}, "ultimate": {}}, "psychic": {"skill_id": 1},
                  "book_effects": []})
    units, linked, warnings = [owner, clone], [], []
    _identify_clones(units, warnings, linked)
    assert clone["relation"]["kind"] == "克隆" and clone["relation"]["owner"] == "0:1"
    for field in ("almighty", "summon", "form_skills", "psychic", "book_effects"):
        assert field not in clone, field
    assert clone["panel"] == {"生命": 4191850} and clone["panel"] is not owner["panel"]


def test_assemble_does_not_reattach_almighty_to_clone():
    """装配阶段按 raceId 重新挂龙尊原文时，克隆体要跳过（否则龙形态/抢占先机又回来了）。"""
    src = {"almighty": {7580: {"hero": "x", "summon": "y", "psychic": "z", "form": 7581}},
           "dictionary": {"7581": {"norSkillNo": 107581, "ultSkillNo": 207581}},
           "skills": {107581: {"desc": "普攻"}, 207581: {"desc": "超杀"}}}
    clone = _input_unit("0:2", 0, 1, 7580, name="克隆", relation={"kind": "克隆", "owner": "0:1"})
    clone["base_race_id"] = 7580
    _attach_almighty(src, clone)
    assert "almighty" not in clone and "form_skills" not in clone
    real = _input_unit("1:2", 1, 1, 7580, name="本体")
    real["base_race_id"] = 7580
    _attach_almighty(src, real)
    assert real["almighty"]["form"] == 7581 and real["form_skills"]["normal"]["id"] == 107581


def test_sync_clone_panels_follows_owner_final_panel():
    """模板识别重建本体面板后，克隆体面板跟着换（灵盾基数 0.6×4,191,850 = 2,515,110）。"""
    owner = _input_unit("0:1", 0, 4, 6777, name="以撒", panel={"生命": 4191850})
    clone = _input_unit("0:2", 0, 5, 7580, name="克隆", panel={"生命": 3941591},
                        relation={"kind": "克隆", "owner": "0:1"})
    other = _input_unit("0:3", 0, 6, 6982, name="其他", panel={"生命": 123})
    sync_clone_panels([owner, clone, other])
    assert clone["panel"] == {"生命": 4191850} and clone["panel"] is not owner["panel"]
    assert other["panel"] == {"生命": 123}


def test_clone_does_not_enter_dragon_form_without_almighty():
    """没有 almighty/form_skills 的克隆体在大回合 2/3 不会变身、不会获得[抢占先机]。"""
    clone = make_unit(0, 1, 0, hp=1000000, race_id=7580, tags=["克隆", "龙尊"])
    clone["relation"] = {"kind": "克隆", "owner": "0:9"}
    owner = make_unit(0, 9, 1, hp=1000000, race_id=6777)
    engine = Engine(make_input([clone, owner, make_unit(1, 8, 0, hp=1000000)]), LIB, handlers={})
    engine.begin()
    engine.begin_round(2)
    assert not engine.statuses.has("0:1", "龙形态")
    assert not engine.statuses.has("0:1", "抢占先机")


# ---------------------------------------------------------------- R6 刚阵亡持有者的[待发连携]只在重放放行


def _fresh_dead_link_engine(allow):
    from aoqi_sim.status import Status
    a = make_unit(0, 1, 0, hp=1000000)
    b = make_unit(0, 2, 1, hp=1000000)
    eng = Engine(make_input([a, b, make_unit(1, 9, 0, hp=1000000)]), plugins=LIB)
    eng.begin()
    eng.add_status("0:2", Status("待发连携", "合成"), "合成")
    eng.units["0:2"].alive = False
    eng.deaths_this_action = {"0:2"}
    eng.links_allow_fresh_dead = allow
    eng._trigger_links(eng.units["0:1"])
    return eng


def test_fresh_dead_link_holder_skipped_in_pure_simulation():
    # 纯模拟：阵亡单位不会被战报复活，不排连携、不占每完整回合 4 次的额度（E 系列第 2 轮验收）
    eng = _fresh_dead_link_engine(False)
    assert eng.pending_extra == []
    assert eng.combo_used[0] == 0
    assert eng.statuses.has("0:2", "待发连携")


def test_fresh_dead_link_holder_queued_in_replay():
    eng = _fresh_dead_link_engine(True)
    assert eng.pending_extra == [("0:2", "连携")]
    assert eng.combo_used[0] == 1
