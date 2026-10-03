import math

import pytest

from aoqi_client.avm import Call
from aoqi_client.panel import PanelError
from aoqi_sim.initial import (hero_bonus, initial_state, legend_hp_rate, parse_stage_buffs,
                              reconcile)
from aoqi_sim.sources import expected_initial, team_heroes

from tests.client.test_panel import EQUIP_NAMES, GIFT_NAMES, PROP_NAMES, STAGE, STAR, XML
from tests.client.test_progression import CFG
from aoqi_client.panel import parse_base_stats, sacred_plans

HERO_DESC = ("属性效果：己阵精灵获得超物攻、超魔攻、超物防、超魔防、生命值提升50000点，伤害提升25%，受伤降低20%；"
             "技能效果：……")


def test_parse_stage_buffs_keeps_unknown_codes():
    effects, unknown = parse_stage_buffs("40121:1:200#73329:1:55#40110:1:80#73306:1:1#坏")
    assert effects == {"生命上限率": 2.0, "终湮降临结束阈值": 55, "暴击率": 0.8}
    assert unknown == ["73306:1:1", "坏"]
    assert parse_stage_buffs(None) == ({}, [])


def test_parse_stage_defense_fixed_reduction():
    assert parse_stage_buffs("40130:1:50000") == ({"双防降低定值": 50000.0}, [])


def test_hero_and_legend_text():
    assert hero_bonus(HERO_DESC) == {"stats": 50000, "hp": 50000, "damage_up": 0.25, "damage_taken_down": 0.2}
    # 神运死令英雄技的写法：全属性不计入生命
    assert hero_bonus("属性效果：己阵精灵增加全属性25000点、生命50000点，伤害提升25%，受伤减少20%；") == {
        "stats": 25000, "hp": 50000, "damage_up": 0.25, "damage_taken_down": 0.2}
    assert hero_bonus("没有属性效果") is None
    assert legend_hp_rate("1.拥有[灵初被动]；3.生命值和生命上限提升60%；") == 0.6
    assert legend_hp_rate("") == 0.0


def test_initial_state_order_matches_real_report():
    """龙炎 7148：先乘关卡 200%，再乘天命技 60%，最后加英雄技定值。"""
    panel = {"生命": 3938182, "超物攻": 1, "超魔攻": 2, "超物防": 3, "超魔防": 4, "起始气势": 80}
    s = initial_state(panel, 2.0, 0.6, 50000)
    t = initial_state(panel, 0.05, 0, 50000, 25000)
    assert t["max_hp"] == 4135091 + 50000 and t["stats"]["超物攻"] == 25001
    assert s["max_hp"] == s["hp"] == 18953273
    assert s["vigour"] == 130
    assert s["stats"] == {"超物攻": 50001, "超魔攻": 50002, "超物防": 50003, "超魔防": 50004}
    assert initial_state({"生命": 3984109, "超物攻": 0, "超魔攻": 0, "超物防": 0, "超魔防": 0},
                         2.0, 0, 50000)["max_hp"] == 12002327


def fighter(team, fid, hp, vigour=130, shp=0.0):
    return {"team_id": team, "fighter_id": fid, "race_id": 1, "name": "x", "hp": float(hp),
            "max_hp": float(hp), "vigour": vigour, "raw": {"shp": shp}}


def test_reconcile_statuses():
    expected = {(0, 1): {"max_hp": 10, "hp": 10, "vigour": 130},
                (1, 2): {"max_hp": 20, "hp": 20, "vigour": 50},
                (1, 9): {"max_hp": 1, "hp": 1, "vigour": 50}}
    rows, summary = reconcile(expected, [fighter(0, 1, 10), fighter(1, 2, 21, 50), fighter(1, 3, 5)])
    assert [r["status"] for r in rows] == ["match", "mismatch", "missing_input"]
    assert rows[1]["diff"] == {"max_hp": -1, "hp": -1}
    assert summary["unreported_inputs"] == [[1, 9]] and summary["all_match"] is False
    rows, summary = reconcile({(0, 1): expected[(0, 1)]}, [fighter(0, 1, 10)])
    assert summary["all_match"] is True


def _src(strengthen=5):
    recipe = ["120", "3#1#1#1#1#1#1#3#2#2#2#2", "", "", "", "65,67", "70", "", "",
              "", "615:7#403:1|616:7#404:1", "", "0:1|1:1#357:1:1", "", "1042#1#12", ""]
    return {
        "dictionary": {"6982": {"groupRaceId": 0, "legendSkillNo": 927148}, "7000": {"groupRaceId": 0}},
        "skills": {"307148": {"name": "狮魂震岳", "desc": HERO_DESC},
                   "927148": {"name": "天命技", "desc": "3.生命值和生命上限提升60%；"}},
        "cfg": CFG,
        "base": parse_base_stats(XML, PROP_NAMES),
        "gift_names": GIFT_NAMES, "equip_names": EQUIP_NAMES,
        "star_plans": sacred_plans(STAR), "stage_plans": sacred_plans(STAGE),
        "ideals": {"PET_CONFIGS": {"6982": recipe}},
        "formations": {"1": {"id": 9, "heroSkill": 307148, "pets": [
            {"id": 4, "r": 6982, "n": "敌", "strengthenId": strengthen, "buff": "40121:1:200#73306:1:1"}]}},
    }


def _battle():
    return {"raw": {"or": {"team": [{"id": 0, "players": [{"hs": 307148}]},
                                   {"id": 1, "players": [{"hs": 307148}]}]}},
            "fighters": [fighter(0, 11, 0), fighter(1, 4, 0)]}


ROSTER = {"pets": [
    {"instance_id": 11, "race_id": 7000, "name": "我", "hp": 1000, "speed": 1, "super_phy_atk": 1,
     "super_mag_atk": 1, "super_phy_def": 1, "super_mag_def": 1, "raw": {"sgs": "66:8:66"}},
    {"instance_id": 12, "race_id": 7000, "name": "没上场", "hp": 1, "speed": 1, "super_phy_atk": 1,
     "super_mag_atk": 1, "super_phy_def": 1, "super_mag_def": 1, "raw": {}}]}


def test_expected_initial_combines_sources():
    expected, ctx = expected_initial(_src(), _battle(), ROSTER, 1)
    assert set(expected) == {(0, 11), (1, 4)}                # 没上场的背包精灵不进入预期
    assert expected[(0, 11)]["max_hp"] == 1000 + 50000      # 背包面板已含养成，只加英雄技
    assert expected[(0, 11)]["vigour"] == 130               # 气贯星河 起始气势 +80
    enemy = ctx["units"][(1, 4)]
    assert enemy["legend_hp_rate"] == 0.6 and enemy["unknown_buffs"] == ["73306:1:1"]
    assert expected[(1, 4)]["max_hp"] == math.floor(math.floor(enemy["panel"]["生命"] * 3) * 1.6) + 50000
    assert ctx["heroes"][1]["bonus"]["hp"] == 50000
    # 测试配置里没有万变金星 79：缺配置要报出来，不能静默
    assert len(ctx["warnings"]) == 1 and "79" in ctx["warnings"][0]


def test_expected_initial_rejects_unsupported_template():
    with pytest.raises(PanelError):
        expected_initial(_src(strengthen=6), _battle(), ROSTER, 1)
    with pytest.raises(PanelError):
        expected_initial(_src(), _battle(), ROSTER, 2)


def test_team_heroes():
    assert team_heroes(_battle()) == {0: 307148, 1: 307148}
    assert team_heroes({}) == {}


@pytest.mark.parametrize("desc,rate", [
    ("1.拥有[灵初被动]； 2.拥有[坚固防御·200]、生命值与生命上限提升200%", 2.0),
    ("3.拥有生命值和生命值上限提升200%，[生命补给·50%]", 2.0),
    ("2.拥有免疫气势降低效果，生命和生命值上限提升65%", 0.65),
    ("3.第1个大回合开始时，获得生命值和生命上限提升40%（每使用1位女性精灵就令该数值提升10%，上限100%)", 0.0),
    ("3.进入战斗时，若己阵使用了灵初路因加德，则获得以下效果：\n获得生命与生命上限提升100%", 0.0),
])
def test_legend_hp_rate_wordings(desc, rate):
    assert legend_hp_rate(desc) == rate


def test_book_spirit_rate_applied_before_stage():
    from aoqi_sim.initial import companion_hp_rate
    assert companion_hp_rate(6764, 7346) == 0.5
    assert companion_hp_rate(6764, 6761) == 0.0 and companion_hp_rate(6764, None) == 0.0
    stats = {"超物攻": 1, "超魔攻": 1, "超物防": 1, "超魔防": 1, "起始气势": 80}
    state = initial_state(dict(stats, 生命=4053101), stage_hp_rate=2.0, hero_hp=50000, book_rate=0.5)
    assert state["max_hp"] == 18288953            # 刷关战报：再无世间·薄伽丘 + 塔梨
    assert initial_state(dict(stats, 生命=4523524), hero_hp=50000, book_rate=0.5)["max_hp"] == 6835286


@pytest.mark.parametrize("anti_crit,expected", [(2.18, 5271406), (2.0, 5271406), (1.94, 4217125), (None, 4217125)])
def test_anti_crit_threshold_hp_bonus_after_hero(anti_crit, expected):
    panel = {"生命": 4167125, "超物攻": 1, "超魔攻": 1, "超物防": 1, "超魔防": 1}
    if anti_crit is not None:
        panel["防暴率"] = anti_crit
    assert initial_state(panel, hero_hp=50000)["max_hp"] == expected   # 刷关战报：甜蜜餐车·爱心 218%


def test_anti_crit_bonus_after_legend_and_hero():
    panel = {"生命": 4625968, "防暴率": 2.18, "超物攻": 1, "超魔攻": 1, "超物防": 1, "超魔防": 1}
    assert initial_state(panel, legend_rate=0.3, hero_hp=50000)["max_hp"] == 7579697   # 宅宅天堂·哆啦
