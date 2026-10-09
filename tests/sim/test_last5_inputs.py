# -*- coding: utf-8 -*-
"""战报输入对伴生单位的认出（规格第二节）：同格异灵先于神使推断认出，克隆体按同名同阵营认出并取本体面板。

2026-10-09 秩序异灵修正后，恒规秩序龙尊 7355 的异灵也在这里认出（不再按同格神使处理）。
用合成的单位字典直接调用 inputs 中的认出函数（不读取抓包与输出目录）。
"""
from aoqi_sim.inputs import _identify_aliens, _identify_clones, _infer_relations
from aoqi_sim.skills import parse_skill


def _unit(uid, team, slot, race, name="", skills=None, panel=None, relation=None, tags=None):
    return {"uid": uid, "team": team, "fighter_id": uid.split(":")[1], "race_id": race, "base_race_id": race,
            "name": name, "slot": slot, "panel": panel, "skills": skills or {}, "relation": relation,
            "tags": list(tags or []), "plugins": []}


def _alter_skills():
    """秩序 6855 的普攻与超杀（含「异灵：」原文）。"""
    normal = parse_skill("攻击1位精灵，造成200%攻击伤害；\n异灵：攻击1位精灵，造成100%攻击伤害")
    ultimate = parse_skill("攻击3位精灵，造成220%攻击伤害；\n出手后，吸收敌阵2点通灵之魂；\n"
                           "异灵：攻击生命值最少的3位存活精灵，造成110%攻击伤害；\n出手后，降低敌阵2点通灵之魂")
    return {"normal": dict(normal["attack"] or {}, alter=normal["alter"]),
            "ultimate": dict(ultimate["attack"] or {}, alter=ultimate["alter"])}


def test_alien_identified_on_same_cell_before_servant_inference():
    """秩序 6855 同格、种族号 +1 的单位是异灵（不是神使）；另一同格单位仍按起始气势推断为神使。"""
    owner = _unit("0:1", 0, 2, 6855, skills=_alter_skills())
    alien = _unit("0:3", 0, 2, 6856)
    other = _unit("0:4", 0, 2, 9999)
    units, warnings = [owner, alien, other], []
    _identify_aliens(units, warnings)
    assert alien["relation"] == {"kind": "异灵", "owner": "0:1"}
    assert other["relation"] is None
    _infer_relations(units, warnings)
    assert other["relation"] == {"kind": "神使", "owner": "0:1"}
    assert alien["relation"]["kind"] == "异灵"


def test_servant_owner_without_declared_companion_keeps_servant_relation():
    """没有在精灵插件里声明伴生的本体（这里用 1234）：同格单位仍按神使处理。"""
    owner = _unit("0:1", 0, 2, 1234, skills=_alter_skills())
    servant = _unit("0:3", 0, 2, 1235)
    units, warnings = [owner, servant], []
    _identify_aliens(units, warnings)
    assert servant["relation"] is None
    _infer_relations(units, warnings)
    assert servant["relation"] == {"kind": "神使", "owner": "0:1"}


def _dragon_order_skills():
    """恒规秩序龙尊 7355 的普攻与超杀：超杀的「异灵：」前只有换行，没有「；」（规格 A0）。"""
    normal = parse_skill("攻击1位精灵，造成200%攻击伤害；异灵：攻击1位精灵，造成200%攻击伤害")
    ultimate = parse_skill("出手前，若自身有[龙尊权能]状态，则令自身获得2点[秩序龙魂]与1次[秩序灵力]，"
                           "令异灵获得1次[秩序灵力]；\n攻击1位精灵，造成200%攻击伤害；\n"
                           "出手后，降低敌阵6点通灵之魂\n异灵：攻击1位精灵，造成400%攻击伤害；\n"
                           "出手后，降低敌阵3点通灵之魂")
    return {"normal": dict(normal["attack"] or {}, alter=normal["alter"]),
            "ultimate": dict(ultimate["attack"] or {}, alter=ultimate["alter"])}


def test_dragon_order_alien_identified_on_same_cell():
    """恒规秩序龙尊 7355 声明了异灵（2026-10-09 修正）：同格、种族号 +1 的单位是异灵，不再按神使处理。"""
    owner = _unit("0:1", 0, 2, 7355, skills=_dragon_order_skills())
    alien = _unit("0:3", 0, 2, 7356)
    units, warnings = [owner, alien], []
    _identify_aliens(units, warnings)
    assert alien["relation"] == {"kind": "异灵", "owner": "0:1"}
    _infer_relations(units, warnings)
    assert alien["relation"]["kind"] == "异灵"
    assert any("为 0:1 的异灵" in w for w in warnings)


def test_clone_identified_by_name_with_owner_panel_and_front_source():
    """以撒 6777：同阵营、同名、种族不同的单位是克隆体；克隆同横排纵深最浅的敌方同种族精灵，面板取以撒的。"""
    panel = {"生命": 3941591, "超物攻": 1000000, "超魔攻": 900000}
    owner = _unit("0:1", 0, 4, 6777, name="造物铸生·以撒", panel=panel)
    clone = _unit("0:3351", 0, 5, 7532, name="造物铸生·以撒")
    ji_far = _unit("1:8", 1, 7, 7532, name="万始归终·极")
    ji_front = _unit("1:9", 1, 4, 7532, name="万始归终·极")
    units, linked, warnings = [owner, clone, ji_far, ji_front], [], []
    owner_plugins = ["精灵:6777:以撒"]
    owner["plugins"] = owner_plugins
    _identify_clones(units, warnings, linked)
    assert clone["relation"] == {"kind": "克隆", "owner": "0:1", "source": "1:9"}
    assert clone["panel"] == panel and clone["panel"] is not panel
    assert clone["virtual_contract"] == 7396
    assert linked and linked[0]["kind"] == "克隆"


def test_clone_not_identified_for_owner_without_declared_clone_kind():
    """没有声明克隆种类的单位（同名但不是以撒的天命）不认出克隆体。"""
    owner = _unit("0:1", 0, 4, 1234, name="某精灵", panel={"生命": 1000})
    other = _unit("0:3", 0, 5, 7532, name="某精灵")
    units, linked, warnings = [owner, other], [], []
    _identify_clones(units, warnings, linked)
    assert other["relation"] is None and not linked
