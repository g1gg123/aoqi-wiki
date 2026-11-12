# -*- coding: utf-8 -*-
"""音织 6722 英雄技 306722「永恒谐奏」技能效果段（真机 new-10-13-jlsy-1 #17/#34）。

口径见 plugins/hero/306722-永恒谐奏.json 的 note：三段有依据（开战条件 / 时点 / 灵盾基数 + [集中·全体]），
以及六项无依据（N0–N6）逐条标推定。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.heroes import HERO_PLUGINS, evaluate_requires
from aoqi_sim.plugins import load_plugin
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

HERO_ID = "英雄技:306722"


def build(units, hero_uid="0:1"):
    """给英雄技授予者挂上 306722 插件，返回引擎。"""
    plugin = load_plugin(HERO_PLUGINS[306722])
    for unit in units:
        if unit["uid"] == hero_uid:
            unit["hero_granter_skill"] = 306722
            unit["plugins"].append({"id": HERO_ID, "plugin": plugin})
    eng = Engine(make_input(units), plugins={HERO_ID: plugin})
    return eng


def _scene():
    granter = make_unit(0, 1, 0, hp=1000, race_id=6722, base_race_id=6722)
    high = make_unit(0, 2, 1, hp=4000, job=24)      # 基础职业神盾
    low = make_unit(0, 3, 2, hp=4000, job=22)       # 基础职业神攻
    enemy = make_unit(1, 9, 0, hp=10 ** 9)
    return [granter, high, low, enemy]


def test_block_power_selector_requires_400_points_and_picks_highest():
    """筛选口径：只选格挡之力 >=400 且点数最高的 1 位；不足 400 的不选。"""
    eng = build(_scene())
    eng.begin()
    eng.begin_round(1)
    eng.add_counter("0:2", "格挡之力", 800, "测试")
    eng.add_counter("0:3", "格挡之力", 200, "测试")
    eng.end_turn(0)
    shields = [(e["unit"], e["value"]) for e in eng.log if e["type"] == "灵盾"]
    assert shields == [("0:2", 2000)], "floor(4000 x 50%%) = 2000：%r" % (shields,)
    assert eng.statuses.has("0:2", "集中·全体")
    assert not eng.statuses.has("0:3", "集中·全体")


def test_only_first_and_third_team_turn_ends_trigger():
    """时点口径：第 1、3 个己阵完整回合结束触发，第 2 个不触发（不是「只触发两次」）。"""
    eng = build(_scene())
    eng.begin()
    eng.begin_round(1)
    eng.add_counter("0:2", "格挡之力", 800, "测试")
    marks = []
    for _ in range(4):
        eng.end_turn(0)
        marks.append(len([e for e in eng.log if e["type"] == "灵盾"]))
        eng.end_turn(1)
    assert marks == [1, 1, 2, 2], "第 1、3 次各给 1 份，第 2、4 次不给：%r" % (marks,)


def test_resets_each_big_round_and_stops_after_third():
    """每个大回合重新从第 1 个己阵完整回合数起（R1）；第 4 个大回合起不再触发（round.lte 3）。"""
    eng = build(_scene())
    eng.begin()
    counts = []
    for round_no in (1, 2, 3, 4):
        eng.begin_round(round_no)
        eng.add_counter("0:2", "格挡之力", 800, "测试")
        before = len([e for e in eng.log if e["type"] == "灵盾"])
        eng.end_turn(0)
        after = len([e for e in eng.log if e["type"] == "灵盾"])
        counts.append(after - before)
        eng.end_turn(1)
    assert counts == [1, 1, 1, 0], "前 3 个大回合各 1 次、第 4 个 0 次：%r" % (counts,)


def test_focus_removed_on_plain_hit():
    """[集中·全体] 只带 remove_on_unblocked_hit：**未格挡未免疫**的那次受击后移除。

    不注入判定时引擎按「格挡之力点数够就自动格挡」处理，那不算「未触发格挡」，所以这里显式
    注入 block=False / immune 侧为假（与真机 action 37「hit=true, block=false」同态）。
    """
    eng = build(_scene())
    eng.begin()
    eng.begin_round(1)
    eng.add_counter("0:2", "格挡之力", 800, "测试")
    eng.end_turn(0)
    assert eng.statuses.has("0:2", "集中·全体")
    attacker = eng.units["1:9"]
    skill = {"id": 207580, "count": 1, "multiplier": 3.0, "damage_word": "攻击伤害"}
    eng.execute(attacker, "ultimate", skill, targets=["0:2"],
                judgments=[{"critical": False, "block": False, "dodge": False}])
    assert not eng.statuses.has("0:2", "集中·全体"), "未格挡未免疫的受击后应移除集中·全体"
    ends = [e for e in eng.log if e.get("type") == "状态结束" and e.get("name") == "集中·全体"]
    assert len(ends) == 1, "应恰好结束 1 次：%r" % (ends,)


def _grant_focus(eng):
    """跑完第 1 个己阵完整回合，让插件给 0:2 发一份 [集中·全体]。"""
    eng.begin()
    eng.begin_round(1)
    eng.add_counter("0:2", "格挡之力", 800, "测试")
    eng.end_turn(0)
    assert eng.statuses.has("0:2", "集中·全体")


def test_focus_survives_blocked_hit():
    """格挡命中：原文只说「若没有触发格挡或免疫才移除」⇒ 格挡那一次**不**移除。

    这条锁的是反向：如果 [集中·全体] 上还挂着 duration{受击,1}，引擎的 _tick 会在每次受击
    都递减，格挡那一次就被吃掉（t13 审查 F1 的真机反例：0:3253 在 action 35/36 格挡命中，
    战报没有 31875 清除串，直到 action 37 未格挡才清）。
    """
    eng = build(_scene())
    _grant_focus(eng)
    skill = {"id": 207580, "count": 1, "multiplier": 3.0, "damage_word": "攻击伤害"}
    eng.execute(eng.units["1:9"], "ultimate", skill, targets=["0:2"],
                judgments=[{"critical": False, "block": True, "dodge": False}])
    assert eng.statuses.has("0:2", "集中·全体"), "格挡命中不应移除 [集中·全体]"
    ends = [e for e in eng.log if e.get("type") == "状态结束" and e.get("name") == "集中·全体"]
    assert ends == [], "格挡那次不该结束 [集中·全体]（带 duration 时会记 reason=到期）：%r" % (ends,)


def test_focus_survives_immune_hit():
    """免疫命中：同样不移除（原文「没有触发格挡或免疫」的另一半）。"""
    eng = build(_scene())
    _grant_focus(eng)
    eng.add_status("0:2", Status("免疫", "测试", tags=("正面",), max_stacks=1,
                                 duration={"unit": "受击", "left": 1}), "测试")
    skill = {"id": 207580, "count": 1, "multiplier": 3.0, "damage_word": "攻击伤害"}
    eng.execute(eng.units["1:9"], "ultimate", skill, targets=["0:2"],
                judgments=[{"critical": False, "block": False, "dodge": False}])
    assert eng.statuses.has("0:2", "集中·全体"), "免疫命中不应移除 [集中·全体]"
    ends = [e for e in eng.log if e.get("type") == "状态结束" and e.get("name") == "集中·全体"]
    assert ends == [], "免疫那次不该结束 [集中·全体]：%r" % (ends,)


def test_shield_uses_target_panel_base_hp_not_max_hp():
    """灵盾基数 = 被辅助者的基础生命值上限（known_base_hp = 面板生命），不是开战 max_hp。"""
    eng = build(_scene())
    eng.begin()
    eng.begin_round(1)
    eng.units["0:2"].max_hp = eng.units["0:2"].max_hp + 100000
    eng.add_counter("0:2", "格挡之力", 800, "测试")
    eng.end_turn(0)
    shields = [e["value"] for e in eng.log if e["type"] == "灵盾"]
    assert shields == [2000], "应仍按面板 4000 x 50%：%r" % (shields,)


def test_requires_needs_five_god_defence_and_attack_units():
    """开战条件：神盾 + 神攻 >= 5 位（按基础职业求和，只数上阵主精灵与契约精灵）。"""
    units = [make_unit(0, n, n - 1, hp=1000, job=24) for n in range(2, 7)]
    units.append(make_unit(0, 7, 6, hp=1000, job=22))
    result = evaluate_requires({"job_sum_gte": {"jobs": {"神盾": 1, "神攻": 1}, "n": 6}}, units, 0)
    assert result["active"] is True
    result = evaluate_requires({"job_sum_gte": {"jobs": {"神盾": 1, "神攻": 1}, "n": 7}}, units, 0)
    assert result["active"] is False
