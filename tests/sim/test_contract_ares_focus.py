# -*- coding: utf-8 -*-
"""7397 辉金龙皇·阿瑞斯 超杀 207397 的圣盾形态辅助（灵盾，**不含**[集中·全体]）。

背景（第二十一轮 t4 取证，2026-11-11）：真机 new-10-13-jlsy-1 #17/#18 一度被归为「B3 桶：极契约
阿瑞斯 207397 给被辅助者灵盾 + [集中·全体]，导致 #18 三段并段到 0:3256」，并在本文件里按该前提
写了断言。该前提已被推翻：
  1. 官方 7397 的普攻 107397 / 超杀 207397 原文只写「圣盾形态：辅助己阵气势最高的神攻精灵，令其
     获得自身 50%/150% 基础生命值上限的灵盾值」，**没有**[集中·全体]（output/lingchu.json 实查）；
  2. #17 那条灵盾 2,003,863 = floor((4,107,726 − 100,000) × 0.5) 是**音织 6722 的英雄技 306722**
     按被辅助者自身基础生命的 50% 给的（见 tests/sim/test_hero_306722.py），不是阿瑞斯的 150%；
  3. #17/#56 的出手者 0:3375 当时处于[变身契约]（7397→7532），不是 7398 圣盾形态。

因此本文件保留「7397 用 207397 出手会给被辅助者灵盾」与「[集中·全体] 引导敌方多目标技能并段、
受击后清除」两条正确语义，并**新增**一条锁死「7397 的 207397 不给[集中·全体]」的断言。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ARES_SPIRIT = "精灵:7397:阿瑞斯"
FORM_PLUGIN = "精灵:7397:圣盾形态"


def _library():
    return load_dir("plugins")


def test_ares_ult_207397_grants_shield_but_not_focus():
    """7397 本体在圣盾形态下用 207397：给被辅助者灵盾，但**不给**[集中·全体]。"""
    library = _library()
    ares = make_unit(0, 1, 0, hp=4000, race_id=7397, base_race_id=7397, job=24)
    ares["skills"] = {"normal": {"id": 107397, "multiplier": 2.0},
                      "ultimate": {"id": 207397, "multiplier": 2.0}}
    ares["plugins"] = [ARES_SPIRIT, FORM_PLUGIN]
    mate = make_unit(0, 2, 1, hp=1000, job=22)       # 神攻队友
    enemy = make_unit(1, 9, 0, hp=10 ** 9)
    eng = Engine(make_input([ares, mate, enemy]), plugins=library)
    eng.begin()
    eng.begin_round(1)
    eng.units["0:2"].vigour = 100
    # 形态状态：技能号 +1（207397 → 207398）并带 no_attack（见 Engine.skill_for）
    eng.add_status("0:1", Status("圣盾形态", "测试", tags=("正面",), max_stacks=1,
                                 duration={"unit": "大回合", "left": 1},
                                 params={"no_attack": 1, "form_skill_offset": 1}), "测试")
    skill = eng.skill_for(eng.units["0:1"], "ultimate")
    assert skill["id"] == 207398
    eng.execute(eng.units["0:1"], "ultimate", skill)
    shields = [e["value"] for e in eng.log if e["type"] == "灵盾" and e["unit"] == "0:2"]
    # 2026-11-28 实机 xf-1-2 #039 证实按阿瑞斯自身基础生命（base="owner"）算盾：4000 × 150% = 6000
    assert shields == [6000], "floor(4000 × 150%%) = 6000：%r" % (shields,)
    # 关键断言：7397 的原文里没有[集中·全体]，因此这里不能出现集中
    assert not eng.statuses.has("0:2", "集中·全体")
    assert not eng.statuses.has("0:1", "集中·全体")


def test_ares_normal_107397_grants_half_shield_only_in_form():
    """形态下的普攻 107397 → 107398 给 50% 灵盾；不在形态时普攻既不辅助也不给集中。"""
    library = _library()
    ares = make_unit(0, 1, 0, hp=4000, race_id=7397, base_race_id=7397, job=24)
    ares["skills"] = {"normal": {"id": 107397, "multiplier": 2.0},
                      "ultimate": {"id": 207397, "multiplier": 2.0}}
    ares["plugins"] = [ARES_SPIRIT, FORM_PLUGIN]
    mate = make_unit(0, 2, 1, hp=2000, job=22)
    enemy = make_unit(1, 9, 0, hp=10 ** 9)
    eng = Engine(make_input([ares, mate, enemy]), plugins=library)
    eng.begin()
    eng.begin_round(1)
    eng.units["0:2"].vigour = 100
    eng.add_status("0:1", Status("圣盾形态", "测试", tags=("正面",), max_stacks=1,
                                 duration={"unit": "大回合", "left": 1},
                                 params={"no_attack": 1, "form_skill_offset": 1}), "测试")
    skill = eng.skill_for(eng.units["0:1"], "normal")
    assert skill["id"] == 107398
    eng.execute(eng.units["0:1"], "normal", skill)
    shields = [e["value"] for e in eng.log if e["type"] == "灵盾" and e["unit"] == "0:2"]
    # 2026-11-28 实机 xf-1-2 #039 证实按阿瑞斯自身基础生命（base="owner"）算盾：4000 × 50% = 2000
    assert shields == [2000], "floor(4000 × 50%%) = 2000：%r" % (shields,)
    assert not eng.statuses.has("0:2", "集中·全体")


def test_focus_concentrates_enemy_multitarget_attack_and_expires():
    """[集中·全体] 引导敌方多目标技能全部并段，并在受击后清除（引擎既有口径，未改）。"""
    holder = make_unit(0, 1, 0, hp=100000)
    mate1 = make_unit(0, 2, 1, hp=100000)
    mate2 = make_unit(0, 3, 2, hp=100000)
    enemy = make_unit(1, 9, 0, hp=100000)
    eng = Engine(make_input([holder, mate1, mate2, enemy]), plugins={})
    eng.begin()
    eng.begin_round(1)
    eng.add_status("0:1", Status("集中·全体", "测试", tags=("正面",), max_stacks=1,
                                 duration={"unit": "受击", "left": 1}), "测试")
    assert eng.statuses.has("0:1", "集中·全体")
    skill = {"id": 207580, "count": 3, "multiplier": 3.0, "damage_word": "攻击伤害"}
    eng.execute(eng.units["1:9"], "ultimate", skill)
    damages = [e for e in eng.log if e["type"] == "伤害"]
    assert len(damages) == 3
    assert [e["target"] for e in damages] == ["0:1", "0:1", "0:1"]
    assert not eng.statuses.has("0:1", "集中·全体")
