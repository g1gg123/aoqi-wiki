from aoqi_sim.clauses import translate
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.plugins import load_plugin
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
    assert u["plugins"][:3] == ["词条:灵初被动", "词条:免疫气势降低",
                                {"id": "词条:受伤降低", "params": {"value": 0.3}}]
    # 天命的「前3个大回合开始时」分句在本批（A2）里也能整句翻译（元素极 7396）
    assert u["plugins"][3]["id"] == "子句:1:legend:3"
    assert out["entries"] == []
    assert out["clauses"] == ["超杀：出手后，获得[战意]"]


def test_translatable_clauses_become_inline_plugins_after_entries():
    u = _unit(1, ult_clauses=["出手后，获得50点气势", "出手后，获得[战意]"])
    out = assemble_unit(u, "1.拥有[灵初被动]； 2.进入战斗时，获得60%基础生命值上限的灵盾值", LIB, ())
    assert u["plugins"][0] == "词条:灵初被动"
    assert [p["id"] for p in u["plugins"][1:]] == ["子句:1:ultimate:1", "子句:1:legend:2"]
    assert u["plugins"][1]["plugin"]["triggers"][0]["do"] == [{"effect": "改气势", "value": 50}]
    assert out["clauses"] == ["超杀：出手后，获得[战意]"]


def test_assemble_uses_caster_base_for_mirui_heals_in_both_translation_paths():
    heal = "出手后，令己阵生命值最低的1位精灵恢复自身30%基础生命值上限的生命值"
    shield = "出手后，令己阵生命值最低的1位存活精灵获得自身30%基础生命值上限的灵盾值"

    for race, uses_caster_base in ((7282, True), (6799, False)):
        unit = _unit(race, ult_clauses=[heal])
        unit["base_race_id"] = race
        unit["skill_book"] = {"300": {"id": 300, "kind_hint": "ultimate", "clauses": [shield]}}

        assemble_unit(unit, "", set(), ())

        inline = [item["plugin"] for item in unit["plugins"]
                  if isinstance(item, dict) and "plugin" in item]
        assert len(inline) == 2
        for plugin in inline:
            effect = plugin["triggers"][0]["do"][0]
            assert effect.get("base") == ("owner" if uses_caster_base else None)


def test_assemble_translates_the_enemy_psychic_charm_tier():
    header = "通灵时，根据消耗通灵之魂的数量获得额外效果："
    supported = "消耗8点及以上：自身获得[连击]"
    charm = ("消耗12点及以上：令敌阵神通灵师获得[灵力迷惑]（持续1次出手，"
             "目标可消耗264点[抵抗之力]令该效果无效）")
    legend = header + "\n消耗4点及以上：获得[连携]；" + supported + "；" + charm
    unit = make_unit(0, 1, 0)

    result = assemble_unit(unit, legend, set(), ())

    translated = [item["plugin"] for item in unit["plugins"]
                  if isinstance(item, dict) and "plugin" in item]
    assert [item["triggers"][0]["if"]["event.psychic_consumed_gte"] for item in translated] == [4, 8, 12]
    assert translated[0]["triggers"][0]["if"] == {
        "actor.is_owner": True, "event.psychic_consumed_gte": 4}
    assert translated[2]["triggers"][0]["target"] == "敌阵神通灵师"
    assert translated[2]["triggers"][0]["do"][0]["name"] == "灵力迷惑"
    assert translated[2]["triggers"][0]["do"][0]["cost"] == {"kind": "抵抗之力", "value": 264}
    assert result["clauses"] == []


def test_assemble_does_not_rewrite_psychic_tier_without_header_context():
    clause = "消耗8点及以上：获得[连携]"
    unit = make_unit(0, 1, 0)

    result = assemble_unit(unit, clause, set(), ())

    assert not any(isinstance(item, dict) and "plugin" in item for item in unit["plugins"])
    assert result["clauses"] == ["天命：" + clause]


def test_assemble_translates_own_action_alias_but_preserves_unsupported_tiers():
    header = "通灵时，根据消耗通灵之魂的数量获得额外效果："
    unsupported = "消耗8点及以上：自身下1次出手获得强化：攻击1纵列精灵，合计造成450%攻击伤害"
    legend = header + "\n消耗4点及以上：自身获得[连击]；" + unsupported
    unit = make_unit(0, 1, 0)

    result = assemble_unit(unit, legend, set(), ())

    translated = [item["plugin"] for item in unit["plugins"]
                  if isinstance(item, dict) and "plugin" in item]
    assert translated[0]["triggers"][0]["if"]["event.psychic_consumed_gte"] == 4
    assert translated[0]["triggers"][0]["do"] == [{"effect": "额外出手", "kind": "连击"}]
    assert result["clauses"] == ["天命：" + unsupported]


def test_assemble_handles_both_official_psychic_consumption_groups():
    header = "通灵时，根据消耗通灵之魂的数量获得额外效果："
    groups = (
        (header + "\n消耗4点及以上：获得[连携]；"
         "消耗8点及以上：令敌阵神通灵师获得[灵力迷惑]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）；"
         "消耗12点及以上：令敌阵下1位出手的精灵获得[超杀封印]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）",
         "连携"),
        (header + "\n消耗4点及以上：自身获得[连击]；"
         "消耗8点及以上：自身下1次出手获得强化：攻击1纵列精灵，合计造成450%攻击伤害；"
         "消耗12点及以上：令己阵生命值最低的2位精灵（包含死亡精灵）恢复自身30%基础生命值上限的生命值",
         "连击"),
    )
    for legend, extra_kind in groups:
        unit = make_unit(0, 1, 0)
        result = assemble_unit(unit, legend, set(), ())
        translated = [item["plugin"] for item in unit["plugins"]
                      if isinstance(item, dict) and "plugin" in item]
        thresholds = [plugin["triggers"][0]["if"]["event.psychic_consumed_gte"] for plugin in translated]
        expected = ([4, 8, 12] if "敌阵神通灵师" in legend else [4, 12])
        assert thresholds == expected
        assert translated[0]["triggers"][0]["do"] == [
            {"effect": "额外出手", "kind": extra_kind}]
        expected_leftovers = ([] if "敌阵下1位出手" in legend else
                              legend.split("；")[2:] if "敌阵神通灵师" in legend
                              else legend.split("；")[1:2])
        assert result["clauses"] == ["天命：" + clause for clause in expected_leftovers]


def test_unknown_owned_entry_listed():
    u = _unit(1)
    out = assemble_unit(u, "1.拥有[灵初被动]和[龙尊觉醒]", LIB, ())
    assert u["plugins"] == ["词条:灵初被动"] and out["entries"] == []
    assert "龙尊" in u["tags"]


def test_immune_hits_param():
    u = _unit(1)
    assemble_unit(u, "2.拥有[免疫]（持续1次受击）", LIB, ())
    assert u["plugins"] == [{"id": "词条:免疫", "params": {"hits": 1}}]
    u = _unit(1)
    out = assemble_unit(u, "2.拥有[免疫]", LIB, ())
    assert u["plugins"] == [] and out["entries"] == ["免疫"]


def test_immune_hits_param_allows_following_condition():
    """「若己阵使用灵初战神，则强化至持续2次受击」：改成开战时的两条互斥触发器（D1 起已建模）。"""
    u = _unit(1)
    out = assemble_unit(u, "拥有[免疫]（持续1次受击；若己阵使用灵初战神，则强化至持续2次受击）", LIB, ())
    assert out["entries"] == []
    assert len(u["plugins"]) == 1 and u["plugins"][0]["id"] == "词条:免疫"
    plugin = u["plugins"][0]["plugin"]
    load_plugin(plugin)
    strong, weak = plugin["triggers"]
    assert strong["if"] == {"team.race_in": [6984, 6986, 7433]}
    assert strong["do"][0]["duration"] == {"unit": "受击", "left": 2}
    assert weak["if"] == {"team.no_race_in": [6984, 6986, 7433]}
    assert weak["do"][0]["duration"] == {"unit": "受击", "left": 1}


def test_owned_status_entries_build_permanent_inline_plugins():
    u = _unit(1)
    out = assemble_unit(u, "拥有[固伤提升·1200]；拥有[隐身]；拥有1次[死亡复生·50%]", set(), ())
    assert out["entries"] == []
    plugins = {item["id"]: item["plugin"] for item in u["plugins"]}
    assert set(plugins) == {"词条:固伤提升", "词条:隐身", "词条:死亡复生"}
    for plugin in plugins.values():
        load_plugin(plugin)
        trigger = plugin["triggers"][0]
        assert trigger["when"] == "开战" and trigger["target"] == "自身"
        effect = trigger["do"][0]
        assert effect["effect"] == "加状态" and "duration" not in effect
    expected = translate("进入战斗时，获得[固伤提升·1200]", "legend", "对照")
    assert plugins["词条:固伤提升"]["triggers"][0]["do"] == expected["triggers"][0]["do"]
    assert plugins["词条:隐身"]["triggers"][0]["do"] == [
        {"effect": "加状态", "name": "隐身", "tags": ["正面"], "max_stacks": 1}]
    assert plugins["词条:死亡复生"]["triggers"][0]["do"] == [
        {"effect": "加状态", "name": "死亡复生", "tags": ["正面"], "max_stacks": 1,
         "params": {"hp_rate": 0.5}, "charges": 1}]


def test_entry_name_with_percent_suffix_uses_existing_parameter_plugin():
    u = _unit(1)
    out = assemble_unit(u, "拥有免疫气势降低效果，[受伤降低30%]", {"词条:受伤降低"}, ())
    assert u["plugins"] == [{"id": "词条:受伤降低", "params": {"value": 0.3}}]
    assert out["entries"] == []


def test_owned_block_power_builds_counter_inline_plugin():
    u = _unit(1)
    out = assemble_unit(u, "拥有[免疫之力]与400点[格挡之力]", {"词条:免疫之力"}, ())
    assert out["entries"] == []
    assert u["plugins"][0] == "词条:免疫之力"
    assert u["plugins"][1]["id"] == "词条:格挡之力"
    assert u["plugins"][1]["plugin"]["triggers"][0]["do"] == [
        {"effect": "改计数", "name": "格挡之力", "value": 400}]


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


def test_progression_plugin_ids_are_not_reattached_with_a_different_representation():
    u = _unit(1)
    u["plugins"] = [{"id": "元魂:觉醒减伤", "params": {"value": 0.05}}]
    assemble_unit(u, "", LIB, (), ("元魂:觉醒减伤",))
    assert u["plugins"] == [{"id": "元魂:觉醒减伤", "params": {"value": 0.05}}]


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
    assert [p["id"] for p in u["plugins"][1:]] == ["子句:1:106551:1"]
    assert u["plugins"][1]["plugin"]["triggers"][0]["if"] == {"actor.is_owner": True, "skill.id": 106551}
    assert out == {"clauses": ["技能106551：出手后，获得[战意]",
                               "技能106550：出手前，获得50点气势（不按普攻/超杀翻译：类别未确定）"],
                   "entries": []}


def test_skill_book_without_a_confirmed_kind_is_not_translated_as_normal():
    """kind_hint 为 None（官方非攻击基类或类别未确定）时不再默认按普攻翻译，只留未建模原因。"""
    u = _unit(1)
    u["skill_book"] = {"106550": {"id": 106550, "kind_hint": None,
                                  "kind_source": "官方 skillBaseType=召唤技（不是普攻/超杀基类）",
                                  "clauses": ["出手前，获得50点气势"]}}
    out = assemble_unit(u, "", set(), ())
    assert u["plugins"] == []                        # 没有内联子句插件，也没有默认普攻骨架
    assert out["clauses"] == [
        "技能106550：出手前，获得50点气势"
        "（不按普攻/超杀翻译：官方 skillBaseType=召唤技（不是普攻/超杀基类））"]


def test_generic_entry_keeps_duration_from_clause():
    # 「拥有[隐身]（持续1个大回合）」按原句持续 1 个大回合，不是永久
    u = make_unit(0, 1, 0)
    assemble_unit(u, "拥有[隐身]（持续1个大回合）", set(), ())
    plugin = [p["plugin"] for p in u["plugins"] if isinstance(p, dict) and p["id"] == "词条:隐身"][0]
    assert plugin["triggers"][0]["do"][0]["duration"] == {"unit": "大回合", "left": 1}


def test_generic_entry_with_unknown_annotation_is_unmodeled():
    u = make_unit(0, 1, 0)
    out = assemble_unit(u, "拥有[隐身]（持续1个大回合；若己阵使用灵初战神，则强化至持续2个大回合）", set(), ())
    assert "隐身" in out["entries"]
