# -*- coding: utf-8 -*-
"""R2-A3 灵盾口径与高频强卡机制锁（2026-11-27）。

覆盖四件事：

1. `l3tg-d1` 的「灵盾重复余额误计」**不成立**：战报里同一单位相邻两条记录各出现一次
   `ab_shps=-1_1784291_1` 是**两次真实的「受到伤害后」触发**（先被敌方打、再因[灵力迷惑]自击），
   不是服务端重复打印余额。本条锁住「cn 与 tn 各算一次、跨记录不合并」的计数口径。
2. `l3tg-e1` 的[灵盾之种] 50 万硬编码：原文有、真机零命中，`结算灵盾之种` 不落数值。
3. `7396` [至元御寰] 的三处已知偏差（只认元素极自身出手 / 到期后仍发层 / 每大回合不清空）
   在现行实现里的实际口径。
4. `7546` [死亡复生] 的基数与按份消耗、`7397` [圣盾形态] 的生命周期。
"""
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from aoqi_sim import replay as replay_mod
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENTRY_PLUGINS = load_dir(os.path.join(ROOT, "plugins", "entries"))


# ---- 1. 灵盾获得计数口径：cn 与 tn 各算一次、跨记录不合并 ----

def _record(index, source, cn, targets):
    return {"index": index, "kind": "skill", "source": source,
            "raw": {"cn": cn},
            "targets": [{"kind": "fighter", "team_id": team, "fighter_id": fid,
                         "raw": {"tn": tn}} for team, fid, tn in targets]}


def test_shield_gains_counts_cn_and_tn_separately_without_dedup():
    """同一条记录里 cn 与 tn 的正数项都记；相邻两条记录的同值项**不合并、不去重**。

    l3tg-d1-2 的真实形状：记录 11 目标侧 0:3359 收 -1_1784291_1，记录 12 出手者侧
    0:3359 自己又收一条完全相同的 -1_1784291_1——那是两次独立触发（被敌方打 + 自击）。
    """
    first = _record(11, {"team_id": 1, "fighter_id": 3387}, {},
                    [(0, 3359, {"att_shps": "0", "ab_shps": "-1_1784291_1", "att_hps": "-1819042"})])
    second = _record(12, {"team_id": 0, "fighter_id": 3359}, {"ab_shps": "-1_1784291_1"},
                     [(0, 3359, {}), (1, 3387, {})])
    assert replay_mod._shield_gains(first) == {"0:3359": [1784291.0]}
    assert replay_mod._shield_gains(second) == {"0:3359": [1784291.0]}


def test_close_shield_window_keeps_duplicate_values():
    """窗口对账按**列表**比较：同值出现两次就是两条，不做去重（d1-2 每轮两次真实触发）。"""
    # _handled 只统计挂了「专属处理器或子句翻译插件」的单位；这里用一个最小引擎替身
    unit = SimpleNamespace(spec={"handlers": ["handler:7395"], "plugins": []})
    engine = SimpleNamespace(units={"0:1": unit},
                             log=[{"type": "灵盾", "unit": "0:1", "value": 1784291, "after": 1784291},
                                  {"type": "灵盾", "unit": "0:1", "value": 1784291, "after": 3568582}])
    check = replay_mod._Check("shield", "灵盾获得")
    replay_mod._close_shield_window(engine, ({}, {"0:1": [1784291.0, 1784291.0]}, 0), check)
    assert (check.matched, check.checked) == (1, 1)             # 两条都算，不去重
    single = replay_mod._Check("shield", "灵盾获得")
    replay_mod._close_shield_window(engine, ({}, {"0:1": [1784291.0]}, 0), single)
    assert (single.matched, single.checked) == (0, 1)           # 少一条就判错，不会被去重掩盖


def test_shield_gains_reads_both_ab_and_bb_fields():
    """bb_shps（大回合开始等时机）与 ab_shps 同口径收正数项，负数为消耗不收。"""
    rec = _record(5, {"team_id": 1, "fighter_id": 3225}, {},
                  [(1, 3225, {"bb_shps": "-1_1108270_1", "ab_shps": "-1_-500000_2"})])
    assert replay_mod._shield_gains(rec) == {"1:3225": [1108270.0]}


# ---- 2. [灵盾之种] 的 50 万不落数值 ----

def test_shield_seed_consumes_status_without_granting_500k():
    """原文「受到攻击后，令攻击者获得50万点灵盾值」真机零命中 ⇒ 只消耗状态、不落数值、记诊断。"""
    owner = make_unit(0, 1, 0, hp=10 ** 6, pa=1, ma=1)
    attacker = make_unit(1, 2, 0, hp=10 ** 6, pa=1, ma=1)
    engine = Engine(make_input([owner, attacker]), dict(ENTRY_PLUGINS))
    engine.begin()
    engine.add_status("0:1", Status("灵盾之种", "测试", charges=1, tags=("灵初", "负面")), "测试")
    engine.strike("1:2", "0:1", 1.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=100)
    assert engine.units["1:2"].shield == 0
    assert not engine.statuses.has("0:1", "灵盾之种")
    assert any(e.get("type") == "不支持" and "灵盾之种" in str(e.get("message", ""))
               for e in engine.log)


# ---- 3. 7396 [至元御寰] 的三处口径 ----

def _element_extreme_engine():
    """0:1 = 7396（层数持有者），0:2/0:3 各持一份 [至元御寰]（给予者 = 0:1），1:9 白板。"""
    units = [make_unit(0, 1, 0, hp=10 ** 6), make_unit(0, 2, 1, hp=10 ** 6),
             make_unit(0, 3, 2, hp=10 ** 6), make_unit(1, 9, 0, hp=10 ** 7)]
    engine = Engine(make_input(units, rules={"restraint": "off"}), dict(ENTRY_PLUGINS))
    engine.begin()
    engine.begin_round(1)
    engine.add_status("0:1", Status("无极灵力", "测试", stacks=1, max_stacks=6,
                                    tags=("灵初", "正面"),
                                    params={"clear_on_round": True}), "测试")
    for uid in ("0:2", "0:3"):
        engine.add_status(uid, Status("至元御寰", "测试", params={"caster": "0:1"}), "测试")
    return engine


def _act(engine, uid, skill_id):
    engine.execute(engine.units[uid], "normal", {"id": skill_id, "multiplier": 1.0, "count": 1},
                   targets=["1:9"], judgments=[{"critical": False, "block": False, "dodge": False}],
                   applied=[100])


def test_zhiyuan_yuhuan_any_holder_grants_one_layer_per_round():
    """原文「大回合内首次出手后，令灵初元素极获得1层[无极灵力]」：受益者固定是元素极（状态给予者），
    触发者是**任何持有者**；每个持有者本大回合各 1 层，同一持有者第二次出手不再发。"""
    engine = _element_extreme_engine()
    _act(engine, "0:2", 2001)
    assert engine.statuses.stacks("0:1", "无极灵力") == 2
    _act(engine, "0:3", 2002)
    assert engine.statuses.stacks("0:1", "无极灵力") == 3      # 两个持有者各 1 层
    _act(engine, "0:2", 2003)
    assert engine.statuses.stacks("0:1", "无极灵力") == 3      # 同一持有者本大回合不再发


def test_zhiyuan_yuhuan_stops_granting_after_expiry():
    """状态到期后触发器不再生效（旧口径不检查 owner.status，会白拿层数）。"""
    engine = _element_extreme_engine()
    engine.remove_status("0:2", "至元御寰", "到期")
    engine.begin_round(2)                                        # 新大回合，per_round 额度归零
    engine.add_status("0:1", Status("无极灵力", "测试", stacks=1, max_stacks=6,
                                    tags=("灵初", "正面"),
                                    params={"clear_on_round": True}), "测试")
    _act(engine, "0:2", 2004)
    assert engine.statuses.stacks("0:1", "无极灵力") == 1        # 到期后不再发层


def test_wuji_lingli_layers_clear_every_big_round():
    """原文「每个大回合开始时层数清空」：状态带 clear_on_round 参数，由 Engine.begin_round 整份移除。"""
    engine = _element_extreme_engine()
    assert engine.statuses.stacks("0:1", "无极灵力") == 1
    engine.begin_round(2)
    assert not engine.statuses.has("0:1", "无极灵力")


# ---- 4. 7546 [死亡复生] 的基数与按份消耗 ----

def test_revive_keeps_one_piece_per_gain_and_uses_own_rate():
    """两份 [死亡复生·50%] 各存一份：每次死亡只消耗一份、按自身 hp_rate 与来源基础生命结算。"""
    owner = make_unit(0, 1, 0, hp=1000000, pa=1, ma=1)
    foe = make_unit(1, 2, 0, hp=10 ** 7, pa=10 ** 6, ma=10 ** 6)
    engine = Engine(make_input([owner, foe], rules={"restraint": "off"}), dict(ENTRY_PLUGINS))
    engine.begin()
    engine.add_status("0:1", Status("死亡复生", "天命", charges=1, params={"hp_rate": 0.5}), "天命")
    engine.add_status("0:1", Status("死亡复生", "超杀", charges=1, params={"hp_rate": 0.5}), "超杀")
    assert len(engine.statuses.get_all("0:1", "死亡复生")) == 2
    unit = engine.units["0:1"]
    unit.hp = 100
    engine.strike("1:2", "0:1", 10.0, "测试",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=10 ** 6)
    assert unit.hp == 500000
    assert len(engine.statuses.get_all("0:1", "死亡复生")) == 1


def test_revive_base_prefers_giver_panel_when_given_by_other_unit():
    """「恢复值 = 效果来源精灵基础生命值上限的指定比例」：来源是**其他单位**时按来源面板生命。"""
    holder = make_unit(0, 1, 0, hp=3000000, pa=1, ma=1)   # 上限够大，不被 min(max_hp, …) 截断
    giver = make_unit(0, 2, 1, hp=4000000, pa=1, ma=1)
    foe = make_unit(1, 3, 0, hp=10 ** 7, pa=10 ** 6, ma=10 ** 6)
    engine = Engine(make_input([holder, giver, foe], rules={"restraint": "off"}), dict(ENTRY_PLUGINS))
    engine.begin()
    status = Status("死亡复生", "测试来源", charges=1, params={"hp_rate": 0.5})
    # 效果来源（给予者）由 `_giver_scope` 压栈后在 add_status 里写进 Status.giver
    with engine._giver_scope("0:2"):
        engine.add_status("0:1", status, "测试来源")
    unit = engine.units["0:1"]
    unit.hp = 100
    engine.strike("1:3", "0:1", 10.0, "测试",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=10 ** 6)
    assert unit.hp == 2000000        # 0.5 × 给予者面板 4,000,000，不是持有者 0.5 × 1,000,000


# ---- 5. 7397 [圣盾形态] 的生命周期 ----

def test_shield_form_replaces_skill_and_expires_at_big_round_end():
    """形态状态带 form_skill_offset/no_attack：技能号 +1 且不攻击；「持续1个大回合」在本大回合末到期。"""
    owner = make_unit(0, 1, 0, hp=10 ** 6, ultimate=2.0)
    foe = make_unit(1, 9, 0, hp=10 ** 7)
    engine = Engine(make_input([owner, foe], rules={"restraint": "off"}), dict(ENTRY_PLUGINS))
    engine.begin()
    engine.begin_round(1)
    engine.add_status("0:1", Status("圣盾形态", "测试", tags=("正面",), max_stacks=1,
                                    duration={"unit": "大回合", "left": 1},
                                    params={"no_attack": 1, "form_skill_offset": 1}), "测试")
    skill = engine.skill_for(engine.units["0:1"], "normal")
    assert skill["id"] == 102 and skill.get("no_attack") is True      # 101（普攻）+ 形态偏移 1
    engine.end_round()
    assert not engine.statuses.has("0:1", "圣盾形态")
