"""「持续N次受击」的消耗单位：每次出手 × 每个目标（第十七轮 2026-11-09 定案 A）。

口径与证据：
- 官方原文只写「持续N次受击」（`SkillConfigSimple9999.as:7577`），不定义多段粒度；
- 离线语料判到 B+：L3-2a（a1 三场：1 份[免疫]挡下同一出手两段 ⇒ 按出手 3/3、按段 0/3）、
  l3nr-a1（m=1 窗口两段被同一份[免疫]挡下，按段预测的混合形态 0/3）、l3nr-c2（2 份恰好挡 2 次出手）；
- 与「持续N次攻击」= 按出手（`aoqi_sim/clauses.py:447` 一带）以及 `_on_hit_vigour` 的「受击按出手计」一致；
- 95 场真实战报里「同一目标多段」只有 131 条、`isIm` 形态全是 (False, False)、混合形态 0 条
  （`tmp/round17/impl-engine/scan_report_immunity.py`），所以战报侧不区分两种口径，判据只能靠 l3nr 试用。

回退：规则项 `hit_tick="per_segment"` 一键回到旧口径（本文件最后一个用例把它钉住）。
"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.effects import apply_effect
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def make_engine(units=None, plugins=None, **scene):
    units = units or [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    engine = Engine(make_input(units, **scene), plugins or {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def attack(engine, targets, judgments=None):
    """一次出手，targets 是逐段目标（同一目标可重复 = 多段）。"""
    judgments = judgments or [{"critical": False, "block": False} for _ in targets]
    return engine.execute(engine.units["0:1"], "normal",
                          {"id": 101, "multiplier": 1.0}, targets=list(targets), judgments=judgments)


def hit_flags(engine):
    seen = []
    engine.immune_observer = lambda actor, target, event_hit, expected, skill, segment: seen.append(
        (target.uid, event_hit["immune"]))
    return seen


def hit_left(engine, uid, name="测试受击计数"):
    status = engine.statuses.get(uid, name)
    return None if status is None else status.duration["left"]


def grant_shared(engine, targets, count, name="免疫", duration=None, source="共享来源"):
    effect = {"effect": "加状态", "name": name, "tags": ["正面"], "shared": count}
    if duration is not None:
        effect["duration"] = duration
    apply_effect(engine, effect, targets, {"team": 0, "owner": engine.units["0:1"]}, source)


def pool_values(engine):
    return {key: pool["remaining"] for key, pool in engine.shared_status_pools.items()}


def test_one_immune_covers_every_segment_of_one_action():
    """1 份[免疫]（持续1次受击）挡下同一出手的全部段：旧口径只挡第 1 段（l3nr-a1 三场 3/3）。"""
    engine = make_engine()
    target = engine.units["1:2"]
    engine.add_status(target.uid, Status("免疫", "测试", tags=("正面",),
                                         duration={"unit": "受击", "left": 1}), "测试")
    seen = hit_flags(engine)

    attack(engine, [target.uid, target.uid])

    assert seen == [(target.uid, True), (target.uid, True)]
    assert not engine.statuses.has(target.uid, "免疫")      # 出手末才消耗，刚好 1 次


def test_hit_duration_ticks_once_per_action_not_per_segment():
    """同一出手同一目标 3 段只扣 1 次「持续N次受击」（旧口径扣 3 次、状态直接到期）。"""
    engine = make_engine()
    target = engine.units["1:2"]
    engine.add_status(target.uid, Status("测试受击计数", "测试",
                                         duration={"unit": "受击", "left": 3}), "测试")

    attack(engine, [target.uid, target.uid, target.uid])

    assert hit_left(engine, target.uid) == 2


def test_hit_duration_ticks_once_for_each_target():
    """不同目标各自扣 1 次：2 段给 1:2、1 段给 1:3 ⇒ 两个目标各 3 → 2。"""
    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(1, 3, 1)])
    engine.add_status("1:2", Status("测试受击计数", "测试", duration={"unit": "受击", "left": 3}), "测试")
    engine.add_status("1:3", Status("测试受击计数", "测试", duration={"unit": "受击", "left": 3}), "测试")

    attack(engine, ["1:2", "1:2", "1:3"])

    assert hit_left(engine, "1:2") == 2
    assert hit_left(engine, "1:3") == 2


def test_shared_pool_counts_once_per_action_and_expires_for_all_holders():
    """全阵共享「受击次数」池按出手 × 目标扣：3 段同一目标只扣 1 次，池耗尽才移除全体持有者的状态。"""
    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(1, 3, 1)])
    grant_shared(engine, ["1:2", "1:3"], 2, duration={"unit": "受击", "left": 1})
    seen = hit_flags(engine)

    attack(engine, ["1:2", "1:2", "1:2"])

    assert seen == [("1:2", True), ("1:2", True), ("1:2", True)]   # 旧口径第 3 段就不再免疫
    assert pool_values(engine) == {("共享来源", 1): 1}
    assert all(engine.statuses.has(uid, "免疫") for uid in ("1:2", "1:3"))

    attack(engine, ["1:2"])

    assert pool_values(engine) == {}
    assert not any(engine.statuses.has(uid, "免疫") for uid in ("1:2", "1:3"))


def test_dodged_segments_still_count_as_one_received_hit():
    """闪避仍计 1 次受击，但同样按出手只扣 1 次（旧口径闪避段各扣一次）。"""
    engine = make_engine()
    target = engine.units["1:2"]
    engine.add_status(target.uid, Status("测试受击计数", "测试",
                                         duration={"unit": "受击", "left": 3}), "测试")
    engine.add_status(target.uid, Status("免疫", "测试", tags=("正面",),
                                         duration={"unit": "受击", "left": 1}), "测试")

    attack(engine, [target.uid, target.uid],
           judgments=[{"critical": False, "block": False, "dodge": True},
                      {"critical": False, "block": False, "dodge": True}])

    assert hit_left(engine, target.uid) == 2
    assert not engine.statuses.has(target.uid, "免疫")


def test_terminal_power_hit_does_not_consume_immune_or_nullify():
    """被[终湮灵力]绕过的段不消耗[免疫]/[免伤]（每一段都绕过，出手末也不扣）。"""
    engine = make_engine()
    actor, target = engine.units["0:1"], engine.units["1:2"]
    engine.add_status(actor.uid, Status("终湮灵力", "测试", tags=("正面",)), "测试")
    engine.add_status(target.uid, Status("免疫", "测试", tags=("正面",),
                                         duration={"unit": "受击", "left": 1}), "测试")
    engine.add_status(target.uid, Status("免伤", "测试", tags=("正面",),
                                         duration={"unit": "受击", "left": 2}), "测试")

    attack(engine, [target.uid, target.uid])

    assert engine.statuses.has(target.uid, "免疫")
    assert hit_left(engine, target.uid, "免伤") == 2


def test_shared_pool_residual_lands_on_the_last_segment_event():
    """共享池剩余次数只在**该目标本次出手最后一段**的事件上回填（旧口径每段各回填一次）。"""
    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(1, 3, 1)])
    grant_shared(engine, ["1:2", "1:3"], 2, duration={"unit": "受击", "left": 1})

    attack(engine, ["1:2", "1:2", "1:2"])
    hits = [event for event in engine.log if event.get("type") == "伤害"]

    assert len(hits) == 3
    assert not hits[0].get("shared_pool")
    assert not hits[1].get("shared_pool")
    assert hits[2]["shared_pool"][0]["remaining"] == 1
    assert hits[2]["shared_pool"][0]["index"] == 1


def test_standalone_strike_still_consumes_one_per_call():
    """出手之外的单独 `strike`（插件直接结算、重放逐段调用）自成一次出手：每次扣 1 次。"""
    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(1, 3, 1)])
    target = engine.units["1:2"]
    engine.add_status(target.uid, Status("测试受击计数", "测试",
                                         duration={"unit": "受击", "left": 3}), "测试")
    grant_shared(engine, ["1:2", "1:3"], 2, duration={"unit": "受击", "left": 1})

    engine.strike("0:1", target.uid, 1.0, "测试", segment=1)

    assert hit_left(engine, target.uid) == 2
    hit = [event for event in engine.log if event.get("type") == "伤害"][-1]
    assert hit["shared_pool"][0]["remaining"] == 1


def test_hook_death_keeps_the_old_cell_of_no_tick():
    """「受击」钩子里被打死的那一段，旧代码早退、不递减「受击」；按出手扣时显式跳过该目标。"""
    killer = {"id": "p_kill", "name": "受击自毁", "status": "待验证",
              "triggers": [{"when": "受击", "if": {"target.is_owner": True}, "target": "自身",
                            "do": [{"effect": "毁灭伤害", "value": 99999999}]}]}
    target = make_unit(1, 2, 0, hp=1000, plugins=[{"id": "p_kill", "plugin": killer}])
    engine = make_engine([make_unit(0, 1, 0), target], {"p_kill": killer})
    engine.add_status(target["uid"], Status("测试受击计数", "测试",
                                            duration={"unit": "受击", "left": 3}), "测试")

    attack(engine, [target["uid"]])

    assert not engine.units[target["uid"]].alive
    assert hit_left(engine, target["uid"]) == 3


def test_status_granted_after_the_last_hit_is_not_consumed_by_this_action():
    """本次受击之后才挂上的「持续N次受击」不在出手末被凭空扣一次（单段受击 + 受击后钩子）。

    旧口径同样碰不到它（按段扣发生在「受击后」钩子之前），所以这是 D 类锁：防止「把扣点挪到出手末」后
    把出手之后新挂的状态立刻吃掉（没有这道过滤时本用例会是 left=1）。
    """
    grant = {"id": "p_grant", "name": "受击后给目标挂受击状态", "status": "待验证",
             "triggers": [{"when": "受击后", "if": {"target.is_owner": False}, "target": "目标",
                           "do": [{"effect": "加状态", "name": "测试受击计数", "tags": ["正面"],
                                   "duration": {"unit": "受击", "left": 2}}]}]}
    engine = make_engine([make_unit(0, 1, 0, plugins=[{"id": "p_grant", "plugin": grant}]),
                          make_unit(1, 2, 0)], {"p_grant": grant})

    attack(engine, ["1:2"])

    assert hit_left(engine, "1:2") == 2


def test_shared_pool_created_after_the_last_hit_is_not_consumed_by_this_action():
    """本次受击之后**新建**的共享受击池不在出手末被扣一次（`only_pools` 过滤，第十七轮 T7 补锁）。

    同 `test_status_granted_after_the_last_hit_is_not_consumed_by_this_action` 的思路，只是对象换成
    「全阵共享的受击次数池」：池在「受击后」钩子里才建立，出手末的按出手扣只扣「最后一段受击结算完时已在」
    的池（`_note_hit_baseline` 快照），所以这里必须还是 2。去掉 `only_pools` 过滤后本用例会是 1。
    """
    grant = {"id": "p_shared_after", "name": "受击后新建共享池", "status": "待验证",
             "triggers": [{"when": "受击后", "if": {"target.is_owner": False}, "target": "目标",
                           "do": [{"effect": "加状态", "name": "测试共享盾", "tags": ["正面"],
                                   "shared": 2, "duration": {"unit": "受击", "left": 1}}]}]}
    engine = make_engine([make_unit(0, 1, 0, plugins=[{"id": "p_shared_after", "plugin": grant}]),
                          make_unit(1, 2, 0)], {"p_shared_after": grant})

    attack(engine, ["1:2"])

    assert engine.statuses.has("1:2", "测试共享盾")        # 池建起来了，状态也挂上了
    assert list(pool_values(engine).values()) == [2]     # 但出手末不扣它
    assert engine.statuses.get("1:2", "测试共享盾").duration == {"unit": "受击", "left": 1}


def test_per_segment_rule_restores_the_old_caliber():
    """回退项 `hit_tick="per_segment"`：回到「每段各扣一次」（HEAD 行为）。"""
    engine = make_engine(rules={"hit_tick": "per_segment"})
    target = engine.units["1:2"]
    engine.add_status(target.uid, Status("免疫", "测试", tags=("正面",),
                                         duration={"unit": "受击", "left": 1}), "测试")
    engine.add_status(target.uid, Status("测试受击计数", "测试",
                                         duration={"unit": "受击", "left": 4}), "测试")
    seen = hit_flags(engine)

    attack(engine, [target.uid, target.uid, target.uid])

    assert seen == [(target.uid, True), (target.uid, False), (target.uid, False)]
    assert hit_left(engine, target.uid) == 1          # 4 − 3 段


def test_unknown_hit_tick_value_is_rejected():
    with pytest.raises(Exception):
        make_engine(rules={"hit_tick": "per_hit"})
