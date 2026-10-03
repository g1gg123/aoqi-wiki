from aoqi_sim.assemble import assemble_unit
from tests.sim.simbuild import make_unit

JI = ("1.拥有[灵初被动]； 2.拥有免疫气势降低效果，[受伤降低·30%]； 3.前3个大回合开始时，获得以下效果：己阵完整回合结束后，"
      "存活的灵初元素极获得1层[无极灵力]与自身25%基础生命值上限的灵盾值（持续3个己阵完整回合）")
LIB = {"词条:灵初被动", "词条:受伤降低", "词条:免疫气势降低", "词条:免疫"}


def _unit(race, normal_clauses=(), ult_clauses=()):
    u = make_unit(1, 9, 0, race_id=race)
    u["skills"]["normal"]["clauses"] = list(normal_clauses)
    u["skills"]["ultimate"]["clauses"] = list(ult_clauses)
    return u


def test_owned_entries_attached_and_rest_listed():
    u = _unit(1, ult_clauses=["出手后，获得[战意]"])
    out = assemble_unit(u, JI, LIB, ())
    assert u["plugins"] == ["词条:灵初被动", "词条:免疫气势降低", {"id": "词条:受伤降低", "params": {"value": 0.3}}]
    assert out["entries"] == []
    assert out["clauses"] == ["超杀：出手后，获得[战意]", "天命：" + JI.split("； 3.")[1]]


def test_translatable_clauses_become_inline_plugins_after_entries():
    u = _unit(1, ult_clauses=["出手后，获得50点气势", "出手后，获得[战意]"])
    out = assemble_unit(u, "1.拥有[灵初被动]； 2.进入战斗时，获得60%基础生命值上限的灵盾值", LIB, ())
    assert u["plugins"][0] == "词条:灵初被动"
    assert [p["id"] for p in u["plugins"][1:]] == ["子句:1:ultimate:1", "子句:1:legend:2"]
    assert u["plugins"][1]["plugin"]["triggers"][0]["do"] == [{"effect": "改气势", "value": 50}]
    assert out["clauses"] == ["超杀：出手后，获得[战意]"]


def test_handled_unit_clauses_not_translated():
    u = _unit(7396, ult_clauses=["出手后，获得50点气势"])
    out = assemble_unit(u, JI, LIB, (7396,))
    assert not any(isinstance(p, dict) and "plugin" in p for p in u["plugins"])
    assert out["clauses"] == ["超杀：出手后，获得50点气势"]


def test_handler_takes_legend_clauses():
    u = _unit(7396)
    out = assemble_unit(u, JI, LIB, (7396,))
    assert u["handlers"] == ["handler:7396"]
    assert out["clauses"] == []
    assert "词条:灵初被动" in u["plugins"]


def test_unknown_owned_entry_listed():
    u = _unit(1)
    out = assemble_unit(u, "1.拥有[灵初被动]和[龙尊觉醒]", LIB, ())
    assert u["plugins"] == ["词条:灵初被动"] and out["entries"] == ["龙尊觉醒"]


def test_immune_hits_param():
    u = _unit(1)
    assemble_unit(u, "2.拥有[免疫]（持续1次受击）", LIB, ())
    assert u["plugins"] == [{"id": "词条:免疫", "params": {"hits": 1}}]
    u = _unit(1)
    out = assemble_unit(u, "2.拥有[免疫]", LIB, ())
    assert u["plugins"] == [] and out["entries"] == ["免疫"]


def test_dragon_emperor_tag_added_once():
    u = _unit(1)
    u["tags"] = ["精英"]                        # 已有标签保留，追加在后面
    assemble_unit(u, "1.拥有[灵初被动]", LIB, ())
    assert u["tags"] == ["精英"]
    assemble_unit(u, "2.拥有[灵初被动]和[龙尊觉醒]", LIB, ())
    assemble_unit(u, "2.拥有[灵初被动]和[龙尊觉醒]", LIB, ())
    assert u["tags"] == ["精英", "龙尊"]


def test_stargod_ids_attached_without_duplicating():
    u = _unit(1)
    u["plugins"] = ["星神:天煞孤星"]              # 已挂过的不再重复
    out = assemble_unit(u, "", LIB, (), ("星神:天煞孤星", "星神:气贯星河"))
    assert u["plugins"] == ["星神:天煞孤星", "星神:气贯星河"]
    assert out == {"clauses": [], "entries": []}


def test_solid_defense_param_in_wan():
    lib = set(LIB) | {"词条:坚固防御"}
    u = _unit(1)
    assemble_unit(u, "1.拥有[灵初被动]； 2.拥有[坚固防御·200]", lib, ())
    assert {"id": "词条:坚固防御", "params": {"value": 2000000.0}} in u["plugins"]


def test_skill_book_clauses_in_insertion_order():
    u = _unit(1)
    u["skill_book"] = {"106551": {"id": 106551, "kind_hint": "normal", "clauses": [
        "出手后，获得[连击]", "出手后，获得[战意]"]},
        "106550": {"id": 106550, "kind_hint": None, "clauses": ["出手前，获得50点气势"]}}
    out = assemble_unit(u, "拥有[免疫之力]", {"词条:免疫之力"}, ())
    assert u["plugins"][0] == "词条:免疫之力"
    assert [p["id"] for p in u["plugins"][1:]] == ["子句:1:106551:1", "子句:1:106550:1"]
    assert u["plugins"][1]["plugin"]["triggers"][0]["if"] == {"actor.is_owner": True, "skill.id": 106551}
    assert out == {"clauses": ["技能106551：出手后，获得[战意]"], "entries": []}


def test_handled_skill_book_clauses_not_translated():
    u = _unit(7396)
    u["skill_book"] = {"106551": {"id": 106551, "kind_hint": "normal",
                                  "clauses": ["出手后，获得[连击]"]}}
    out = assemble_unit(u, "", LIB, (7396,))
    assert u["plugins"] == []
    assert out["clauses"] == ["技能106551：出手后，获得[连击]"]
