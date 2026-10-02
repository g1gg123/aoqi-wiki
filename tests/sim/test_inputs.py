import json

import pytest

from aoqi_client.panel import parse_base_stats, sacred_plans
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import (from_report, hero_entry, lineup_from_input, load_lineup, save_lineup,
                             skill_entry, slot_from_xy)
from aoqi_sim.model import normalize_input
from tests.client.test_panel import EQUIP_NAMES, GIFT_NAMES, PROP_NAMES, STAGE, STAR, XML
from tests.client.test_progression import CFG, RAW

HERO_DESC = "属性效果：己阵精灵增加全属性25000点、生命50000点，伤害提升25%，受伤减少20%；"
SKILLS = {"306260": {"name": "彗矢天狩", "desc": HERO_DESC},
          "106982": {"name": "普攻", "desc": "攻击1位精灵，造成100%伤害"},
          "206982": {"name": "超杀", "desc": "攻击1位精灵，造成200%伤害"},
          "100713": {"name": "疾风", "desc": "冲天疾风破"}}


def src_stub():
    return {"skills": SKILLS, "cfg": CFG, "base": parse_base_stats(XML, PROP_NAMES), "gift_names": GIFT_NAMES,
            "equip_names": EQUIP_NAMES, "star_plans": sacred_plans(STAR), "stage_plans": sacred_plans(STAGE)}


def fighter(team, fid, x, y, hp, nskill, uskills, shp=0.0):
    return {"team_id": team, "fighter_id": fid, "race_id": 6982, "name": "单位%s" % fid, "hp": hp, "max_hp": hp,
            "vigour": 150, "position": {"x": x, "y": y},
            "raw": {"nskill": nskill, "uskills": uskills, "shp": shp}}


def battle():
    return {"battle_id": 1, "raw": {"or": {"team": [{"id": 0, "players": [{"hs": 306260}]},
                                                    {"id": 1, "players": [{"hs": 0}]}]}},
            "fighters": [fighter(0, 2102, 0, 0, 4511586.0, 106982, "206982"),
                         fighter(1, 5, 1, 2, 12050000.0, 100713, "200713,200714", shp=800000.0)]}


def test_slot_from_xy_matches_formation_ps():
    # 灵初路因加德第三阵：ps 第 n 项的单位在战报坐标 (x, y)，n = y*3 + x
    assert [slot_from_xy(x, y) for x, y in [(0, 0), (2, 0), (0, 1), (1, 1), (2, 1), (0, 2), (1, 2), (2, 2)]] == \
        [0, 2, 3, 4, 5, 6, 7, 8]


def test_skill_and_hero_entries():
    src = src_stub()
    assert skill_entry(src, "206982") == {"id": 206982, "multiplier": 2.0}
    assert skill_entry(src, "200713,200714") == {"id": 200713, "multiplier": None}
    assert skill_entry(src, 0) == {"id": None, "multiplier": None}
    assert hero_entry(src, 306260) == {"skill_id": 306260, "stats": 25000, "hp": 50000, "damage_up": 0.25,
                                       "damage_taken_down": 0.2, "parsed": True}
    assert hero_entry(src, 0) is None
    assert hero_entry(src, 999)["parsed"] is False


def test_from_report_builds_valid_input_with_recomputed_panel():
    raw = dict(RAW, ip="120#0#0#0#0#0#0#120#100#100#100#100", lv=120, r=6982)
    inp, warnings = from_report(src_stub(), battle(), {2102: raw})
    out, _ = normalize_input(inp)
    me, boss = out["units"]
    assert me["uid"] == "0:2102" and me["slot"] == 0 and me["panel"]["生命"] == 4461586
    assert me["skills"]["ultimate"] == {"id": 206982, "multiplier": 2.0}
    assert boss["slot"] == 7 and boss["panel"] is None and boss["initial"]["shield"] == 800000.0
    assert out["heroes"]["0"]["stats"] == 25000 and out["heroes"]["1"] is None
    assert warnings == ["队 1 单位 5（单位5）没有面板，涉及它的伤害将标记为不支持"]
    assert out["sources"]["kind"] == "report"


def test_from_report_uses_enemy_panel_override():
    panel = {"生命": 3000000, "速度": 1500, "超物攻": 900000, "超魔攻": 1, "超物防": 400000, "超魔防": 300000}
    inp, warnings = from_report(src_stub(), battle(), {}, enemy_panel_overrides={"5": panel})
    assert inp["units"][1]["panel"] == panel and inp["units"][0]["panel"] is None


def test_lineup_round_trip_and_engine_runs(tmp_path):
    inp, _ = from_report(src_stub(), battle(), {}, enemy_panel_overrides={})
    lineup = lineup_from_input(inp)
    assert [u["uid"] for u in lineup["units"]] == ["1:5"] and lineup["hero"] is None
    path = tmp_path / "enemy.json"
    save_lineup(str(path), lineup)
    assert load_lineup(str(path)) == json.loads(path.read_text(encoding="utf-8"))
    result = Engine(dict(inp, scene=dict(inp["scene"], max_rounds=1)), {}).run()
    assert result["reason"] == "回合上限" and result["unsupported"]


def test_load_lineup_rejects_wrong_team(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"version": 1, "units": [{"team": 0}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="只能包含队伍 1"):
        load_lineup(str(path))
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="格式不对"):
        load_lineup(str(path))
