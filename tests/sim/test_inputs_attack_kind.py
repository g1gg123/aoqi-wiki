# -*- coding: utf-8 -*-
"""R2-A1-1：我方 PVP 背包路径（`inputs._roster_unit`）补齐 `attack_kind`。

背景（E1 闭环）：`lineup._fill_attack_kind` 原先只在**对手/模板**两条路径接入，
我方 PVP 背包（`inputs.from_formation` → `_roster_unit`）漏接。于是背包里双攻相等的
强卡（真实代表：7629「问道无生·极」，图鉴 job `26-23` = 物理神召唤师+物理神平衡、
双攻同值）在引擎里落到「双攻相等判不出伤害类型 → 整段伤害不结算」，
`unsupported` 里出现「无法判断伤害类型」。

本文件锁四件事：
1. 面板双攻相等 + 图鉴职业可判 → 补 `attack_kind`；
2. 面板双攻不等 → **不覆盖**（既有「较高者为准」口径逐位不变）；
3. 单位已显式声明 `attack_kind` → 不覆盖；
4. 补到的单位进入 `Engine.run()` 实战正常出伤、`unsupported` 不含伤害类型缺失。
"""
import pytest

from aoqi_sim import inputs, lineup
from aoqi_sim.engine import Engine
from tests.client.test_progression import CFG
from tests.sim.simbuild import make_input, make_unit

# 官方 JobTypeConfigXML 子集（真实资源原值；7629 为物理召唤师 + 物理神平衡）
JOB_TYPES = {
    "21": {"nm": "物理神速", "type": "3"},
    "23": {"nm": "物理神平衡", "type": "3"},
    "26": {"nm": "物理神召唤师", "type": "3"},
    "32": {"nm": "魔法神攻", "type": "4"},
}

# 7629「问道无生·极」真实图鉴字段（groupRaceId 7532，本文件按本体 7532 记录装配）
DICTIONARY = {
    "7532": {"raceId": 7532, "orgName": "问道无生·极", "job": "26-23", "attributes": "27",
             "canSeeinBook": 1, "groupRaceId": 0},
    "7629": {"raceId": 7629, "orgName": "问道无生·极", "job": "26-23", "attributes": "27",
             "canSeeinBook": 1, "groupRaceId": 7532},
}


def roster_pet(race_id=7629, instance_id=9001, power_max=29600):
    """背包导出的一只精灵（字段与 `output/roster.json` 的 pets 项一致的最小集）。"""
    return {"instance_id": instance_id, "race_id": race_id, "name": "问道无生·极",
            "power": power_max, "power_max": power_max,
            # 背包导出的面板字段名与 PANEL_FROM_ROSTER 一致（hp/speed/super_*_atk…）
            "hp": 5000, "speed": 120, "super_phy_atk": 700, "super_mag_atk": 700,
            "super_phy_def": 100, "super_mag_def": 100, "crit": 0.1, "anti_crit": 0.1,
            "hit": 0.0, "evade": 0.0, "strike": 0.1, "block": 0.1,
            "raw": {}}


def test_roster_unit_fills_attack_kind_for_equal_attacks():
    """双攻相等 + 图鉴职业 26-23（物理）→ attack_kind == "物"。"""
    src = {"dictionary": DICTIONARY, "job_types": JOB_TYPES, "cfg": CFG}
    warnings = []
    unit = inputs._roster_unit(src, roster_pet(), 0, warnings, cfg_out={})
    assert unit["attack_kind"] == "物"
    assert warnings == []


def test_roster_unit_keeps_panel_decided_attack_kind():
    """面板双攻不等时**不补**（既有口径：伤害类型按面板较高者，逐位不变）。"""
    src = {"dictionary": DICTIONARY, "job_types": JOB_TYPES, "cfg": CFG}
    pet = roster_pet()
    # 面板字段走 _roster_unit 的 PANEL_FROM_ROSTER 映射（键名与背包导出一致）
    pet["super_phy_atk"], pet["super_mag_atk"] = 900, 100
    unit = inputs._roster_unit(src, pet, 0, [])
    assert "attack_kind" not in unit


def test_roster_unit_keeps_explicit_attack_kind():
    """单位已显式声明 attack_kind 时不被图鉴职业改写。"""
    src = {"dictionary": DICTIONARY, "job_types": JOB_TYPES, "cfg": CFG}
    unit = inputs._roster_unit(src, roster_pet(), 0, [])
    unit["attack_kind"] = "魔"
    lineup._fill_attack_kind(src, unit)
    assert unit["attack_kind"] == "魔"


def test_roster_unit_unknown_job_does_not_guess():
    """图鉴职业判不出（job 缺失/未知）时不猜。"""
    src = {"dictionary": {"7532": {"raceId": 7532, "job": "99-97"},
                          "7629": {"raceId": 7629, "job": "99-97", "groupRaceId": 7532}},
           "job_types": JOB_TYPES, "cfg": CFG}
    unit = inputs._roster_unit(src, roster_pet(), 0, [])
    assert "attack_kind" not in unit


def test_roster_unit_feeds_engine_without_unsupported():
    """补到 attack_kind 的背包单位进入 Engine.run() 实战：正常出伤、unsupported 不含伤害类型缺失。"""
    src = {"dictionary": DICTIONARY, "job_types": JOB_TYPES, "cfg": CFG}
    mine = inputs._roster_unit(src, roster_pet(), 0, [])
    assert mine["attack_kind"] == "物"
    mine.update({"team": 0, "skills": {"normal": {"id": 1, "multiplier": 1.0},
                                       "ultimate": {"id": 2, "multiplier": 1.0}}})
    # 背包面板的键经 PANEL_FROM_ROSTER 映射后落在 unit["panel"]，这里直接确认能算出生命
    assert mine["panel"]["生命"] == 5000
    target = make_unit(1, 2, 0, hp=2000, pa=10, ma=20, pd=100, md=100, speed=1)
    engine = Engine(make_input([mine, target], max_rounds=3, rules={"restraint": "off"}), {})
    result = engine.run()
    assert result["rounds"] >= 1
    messages = [item["message"] for item in result["unsupported"]]
    assert not any("attack_kind" in message or "伤害类型" in message for message in messages), messages
    damage = [event for event in result["log"]
              if event.get("type") == "伤害" and event.get("actor") == mine["uid"]]
    assert damage and {event["kind"] for event in damage} == {"物"}


@pytest.mark.parametrize("job, expected", (("26-23", "物"), ("32", "魔")))
def test_fill_attack_kind_matches_official_job(job, expected):
    """与 lineup 侧同源：官方 JobTypeConfigXML 的 type 决定物/魔。"""
    src = {"dictionary": {"7532": {"raceId": 7532, "job": job}}, "job_types": JOB_TYPES}
    unit = {"uid": "0:1", "race_id": 7532, "panel": {"超物攻": 500, "超魔攻": 500}}
    lineup._fill_attack_kind(src, unit)
    assert unit["attack_kind"] == expected