"""阵型代码赋能技与精灵元素技（合成数据）。"""
import base64
import copy
import json
from types import SimpleNamespace

import pytest

from aoqi_client.formation_code import FormationCodeError
from battle_sim_main import cmd_coverage, cmd_from_report, main as sim_main
from aoqi_sim.effects import PluginError
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import from_formation, from_report
from aoqi_sim.model import normalize_input
from aoqi_sim.plugins import load_dir, load_plugin, matches, select
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_inputs import (LINEUP, ROSTER, formation_src, roster_pet, src_stub)


EXAMPLE_TEXT = ("{v0ps[{ar1p0r6913a{p3r6919}}{p1r6898}{p4r7067}{p5r6917}]"
                "sc{h{i306913}p{i806898}ts{s[{s[{p4i0}]i506917}]}}a0i17}")


def formation_code(text):
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


def report_fighter(team, fid, race, slot):
    return {"team_id": team, "fighter_id": fid, "race_id": race, "name": "单位%s" % fid,
            "hp": 10000000, "max_hp": 10000000, "vigour": 50,
            "position": {"x": slot % 3, "y": slot // 3},
            "raw": {"attr": "21", "nskill": 100001, "uskills": "200001", "shp": 0}}


def report_battle(fighters):
    return {"battle_id": 9, "raw": {"or": {"team": [
        {"id": 0, "players": [{"hs": 306913}]}, {"id": 1, "players": [{"hs": 0}]},
    ]}}, "fighters": fighters}


def dictionary_for(groups):
    """groups 是 raceId 到本体 raceId 的映射。"""
    return {str(race): {"raceId": race, "groupRaceId": base, "orgName": "精灵%d" % race}
            for race, base in groups.items()}


def ability_library():
    return load_dir("plugins")


def test_from_report_code_maps_example_grid_and_records_active_skills():
    code = formation_code(EXAMPLE_TEXT)
    dictionary = dictionary_for({race: race for race in (6913, 6919, 6898, 7067, 6917, 9000)})
    src = dict(src_stub(), dictionary=dictionary)
    battle = report_battle([
        report_fighter(0, 10, 6913, 0), report_fighter(0, 11, 6919, 3),
        report_fighter(0, 12, 6898, 1), report_fighter(0, 13, 7067, 4),
        report_fighter(0, 14, 6917, 5), report_fighter(1, 90, 9000, 8),
    ])

    inp, warnings = from_report(src, battle, {}, formation_code=code, plugins=ability_library())
    units = {unit["uid"]: unit for unit in inp["units"]}

    assert units["0:13"]["plugins"] == [
        {"id": "元素技:506917", "params": {"caster": "0:14"}}]
    assert inp["sources"]["formation_code"] == {
        "code": code, "hero_skill": 306913, "psychic_skill": 806898,
        # 生效通灵技号归一后的值（规格 2026-10-20 通用缺口第 1 批 T11：代码原值另存 psychic_skill）
        "psychic_skill_bound": 806898,
        "element_skills": [{"skill_id": 506917, "caster_uid": "0:14", "target_uid": "0:13"}],
    }
    assert inp["scene"]["active_psychic"]["0"] == 806898
    assert not any("我方元能技未提供" in warning for warning in warnings)
    Engine(inp, ability_library(), handlers={}, scene_handlers={}).begin()


def test_from_report_code_pairs_duplicate_base_races_by_slots_and_warns_unmatched():
    text = ("{v0ps[{p0r6913}{p3r6913}{p4r7067}{p5r6917}{p8r9999}]"
            "sc{h{i306913}p{i806898}ts{s[{s[{p4i0}]i506917}]}}}")
    code = formation_code(text)
    src = dict(src_stub(), dictionary=dictionary_for({
        6913: 6913, 7901: 6913, 7902: 6913, 7067: 7067, 6917: 6917,
        8000: 8000, 9000: 9000,
    }))
    battle = report_battle([
        report_fighter(0, 102, 7902, 3), report_fighter(0, 101, 7901, 0),
        report_fighter(0, 103, 7067, 4), report_fighter(0, 104, 6917, 5),
        report_fighter(0, 105, 8000, 6), report_fighter(1, 90, 9000, 8),
    ])

    inp, warnings = from_report(src, battle, {}, formation_code=code, plugins=ability_library())

    assert inp["sources"]["formation_code"]["element_skills"] == [
        {"skill_id": 506917, "caster_uid": "0:104", "target_uid": "0:103"}]
    # 2026-11-23：同一本体多只、且两边数量相等时配对由位置唯一确定，不再记警告；
    # 只有数量不一致（真的对不上人）时才提示。
    assert not any("依次配对" in warning for warning in warnings), warnings
    assert any("代码格 8" in warning and "9999" in warning for warning in warnings)
    assert any("战报单位 0:105" in warning and "8000" in warning for warning in warnings)


def test_from_report_code_decode_error_is_not_ignored():
    with pytest.raises(FormationCodeError, match="阵型代码"):
        from_report(src_stub(), report_battle([report_fighter(0, 10, 6913, 0),
                                              report_fighter(1, 90, 9000, 8)]), {},
                    formation_code="不是阵型代码")


def test_from_code_routes_empowerment_and_element_conversion_through_same_rules():
    src = dict(formation_src(), dictionary=dictionary_for({6917: 6917, 7067: 7067, 7505: 7505, 9000: 9000}))
    roster = {"pets": [roster_pet(17, 6917), roster_pet(67, 7067), roster_pet(5, 7505)]}
    library = ability_library()
    empowerment = formation_code(
        "{v0ps[{p4r7067}{p5r6917}]sc{h{i306913}p{i806898}ts{s[{s[{p4i0}]i506917}]}}}")
    inp, _ = from_formation(src, empowerment, roster, LINEUP, plugins=library)
    target = next(unit for unit in inp["units"] if unit["team"] == 0 and unit["slot"] == 4)
    assert {item["id"] for item in target["plugins"]} >= {"元素技:506917"}
    assert next(item for item in target["plugins"] if item["id"] == "元素技:506917")["params"] == {
        "caster": "0:17"}
    assert inp["sources"]["formation_code"]["code"] == empowerment

    element = formation_code("{v0ps[{p4r7505}]sc{ts{s[{s[{p4i0}]i507006}]}}}")
    converted, _ = from_formation(src, element, roster, LINEUP, plugins=library)
    transformed = next(unit for unit in converted["units"] if unit["team"] == 0)
    assert transformed["element"] == "26"
    engine = Engine(converted, library, handlers={}, scene_handlers={})
    engine.begin()
    assert engine.units[transformed["uid"]].zone_mods()["元素活化"]["伤害提升"] == pytest.approx(0.1)


def test_from_report_code_keeps_legacy_element_conversion_behavior():
    code = formation_code("{v0ps[{p4r7505}]sc{ts{s[{s[{p4i0}]i507006}]}}}")
    dictionary = dictionary_for({7505: 7505, 9000: 9000})
    dictionary["7505"]["attributes"] = "21"
    src = dict(src_stub(), dictionary=dictionary)
    battle = report_battle([report_fighter(0, 75, 7505, 4), report_fighter(1, 90, 9000, 8)])

    inp, _ = from_report(src, battle, {}, formation_code=code, plugins=ability_library())
    target = next(unit for unit in inp["units"] if unit["team"] == 0)

    assert target["element"] == "26"
    engine = Engine(inp, ability_library(), handlers={}, scene_handlers={})
    engine.begin()
    assert engine.units[target["uid"]].zone_mods()["元素活化"]["伤害提升"] == pytest.approx(0.1)


def test_from_code_records_explicitly_unmodeled_element_skills_and_reason():
    src = dict(formation_src(), dictionary=dictionary_for({7096: 7096, 7100: 7100, 9000: 9000}))
    roster = {"pets": [roster_pet(96, 7096), roster_pet(100, 7100)]}
    code = formation_code("{v0ps[{p4r7100}{p5r7096}]sc{ts{s[{s[{p4i0}]i507096}]}}}")

    inp, warnings = from_formation(src, code, roster, LINEUP, plugins=ability_library())

    # 2026-11-23（F19）：507096 已由 plugins/element/507096-奈非利塔.json 实现，不再记未建模，
    # 改为把插件挂到所选目标（params.caster 写施放者 uid，没有施放者时为 None）。
    assert not any("507096" in warning and "未建模" in warning for warning in warnings), warnings
    source_unit = inp["sources"]["unmodeled"]["0:96"]
    assert not any("己阵下1位存活的精灵" in entry for entry in source_unit["entries"]), source_unit
    attached = [item if isinstance(item, str) else item.get("id")
                for unit in inp["units"] for item in unit.get("plugins") or []]
    assert "元素技:507096" in attached, attached


def test_unmatched_unmodeled_skill_uses_explicit_source_record_without_a_fake_unit(tmp_path):
    src = dict(formation_src(), dictionary=dictionary_for({1234: 1234, 9000: 9000}))
    code = formation_code("{v0ps[{p4r1234}]sc{ts{s[{s[{p4i0}]i500001}]}}}")

    inp, warnings = from_formation(src, code, {"pets": []}, LINEUP, plugins=ability_library())

    assert any("代码格 4" in warning and "1234" in warning for warning in warnings)
    assert inp["sources"]["unmodeled"]["formation_code"]["items"] == [{
        "skill_id": 500001, "race_id": 1, "text": "元素技 500001 未建模"}]
    input_path = tmp_path / "input.json"
    input_path.write_text(json.dumps(inp, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "coverage"
    cmd_coverage(SimpleNamespace(input=[str(input_path)], lingchu=None, progression=False, out=str(out)))
    assert "元素技 500001 未建模" in (out / "coverage.txt").read_text(encoding="utf-8")


def test_from_report_command_accepts_code_and_rejects_invalid_code_before_loading_sources(capsys):
    with pytest.raises(SystemExit) as result:
        sim_main(["from-report", "--help"])
    assert result.value.code == 0
    assert "--code" in capsys.readouterr().out
    with pytest.raises(FormationCodeError, match="阵型代码"):
        cmd_from_report(SimpleNamespace(out="unused.json", code="不是阵型代码"), None)


def plugin_input(plugin_id, units, caster, **scene):
    owner = next(unit for unit in units if unit["uid"] == "0:1")
    owner["plugins"] = [{"id": plugin_id, "params": {"caster": caster}}]
    inp = make_input(units, **scene)
    return normalize_input(inp)[0]


def test_506917_grants_round_statuses_and_turns_ultimate_into_dodge_power():
    owner = make_unit(0, 1, 0, hp=100000000)
    caster = make_unit(0, 2, 4)
    enemy = make_unit(1, 9, 1, hp=100000000)
    inp = plugin_input("元素技:506917", [owner, caster, enemy], "0:2")
    engine = Engine(inp, ability_library(), handlers={}, scene_handlers={})
    engine.begin()
    engine.begin_round(1)
    assert engine.statuses.has("0:1", "联袂闪避")
    assert engine.statuses.has("0:1", "幽忆灵力")

    engine.execute(engine.units["0:1"], "ultimate", {"id": 200001, "multiplier": 1.0, "count": 1},
                   targets=["1:9"])

    assert engine.resources[0]["闪避灵力"]["value"] == 600
    assert not engine.statuses.has("0:1", "幽忆灵力")


def test_507011_accumulates_immune_multiplier_and_locks_enemy_in_caster_slot():
    owner = make_unit(0, 1, 0, hp=100000000)
    caster = make_unit(0, 2, 4)
    enemy = make_unit(1, 9, 4, hp=100000000)
    inp = plugin_input("元素技:507011", [owner, caster, enemy], "0:2")
    engine = Engine(inp, ability_library(), handlers={}, scene_handlers={})
    engine.begin()
    engine.fire("受击后", actor=engine.units["1:9"], target=engine.units["0:1"],
                event_hit={"immune": True, "multiplier": 10.0})

    assert engine.counter("0:1", "玄皇之力累计") == 1000
    assert engine.statuses.has("1:9", "灵力枷锁")


def test_506919_accumulates_dodge_multiplier_and_selects_two_living_attackers():
    owner = make_unit(0, 1, 0, hp=100000000)
    caster = make_unit(0, 2, 4)
    attacker_a = make_unit(0, 3, 1, job=32)
    attacker_b = make_unit(0, 4, 2, job=22)
    defender = make_unit(1, 9, 0, hp=100000000)
    inp = plugin_input("元素技:506919", [owner, caster, attacker_a, attacker_b, defender], "0:2")
    engine = Engine(inp, ability_library(), handlers={}, scene_handlers={})
    engine.begin()
    engine.fire("受击后", actor=engine.units["1:9"], target=engine.units["0:1"],
                event_hit={"dodged": True, "multiplier": 6.0})

    assert engine.counter("0:1", "冥皇之力累计") == 600
    granted = [uid for uid in ("0:3", "0:4") if engine.statuses.has(uid, "全伤提升")]
    assert len(granted) == 2
    assert all(engine.statuses.get(uid, "全伤提升").params["value"] == 1500 for uid in granted)


def test_506861_counts_four_targets_and_applies_both_shields_once():
    owner = make_unit(0, 1, 0, hp=100000000)
    caster = make_unit(0, 2, 4, hp=100000000)
    enemies = [make_unit(1, fid, slot, hp=100000000) for fid, slot in zip((9, 10, 11, 12), range(4))]
    inp = plugin_input("元素技:506861", [owner, caster] + enemies, "0:2")
    engine = Engine(inp, ability_library(), handlers={}, scene_handlers={})
    engine.begin()
    engine.execute(engine.units["0:1"], "normal", {"id": 100001, "multiplier": 0.0, "count": 1},
                   targets=["1:9", "1:10", "1:11", "1:12"])

    assert engine.units["0:1"].shield == 2000000
    assert engine.units["0:2"].shield == 2000000
    assert engine.statuses.has("0:2", "集中·全体")
    assert engine.input["units"][0]["plugins"][0]["id"] == "元素技:506861"


def test_506699_counts_three_actions_in_the_complete_turn_and_reduces_enemy_souls_once():
    owner = make_unit(0, 1, 0, hp=100000000)
    caster = make_unit(0, 2, 4)
    enemy = make_unit(1, 9, 1, hp=100000000)
    inp = plugin_input("元素技:506699", [owner, caster, enemy], "0:2",
                       resources={"1": {"通灵之魂": {"value": 10, "max": 10}}})
    engine = Engine(inp, ability_library(), handlers={}, scene_handlers={})
    engine.begin()
    engine.begin_round(1)
    for _ in range(3):
        engine.execute(engine.units["0:1"], "normal", {"id": 100001, "multiplier": 0.0, "count": 1},
                       targets=["1:9"])

    assert engine.resources[1]["通灵之魂"]["value"] == 5
    assert engine.turn_actors[0].count("0:1") == 3


def test_506694_grants_vigour_and_contract_supply_from_round_two():
    owner = make_unit(0, 1, 0, start_vigour=0, relation={"kind": "召唤", "owner": "0:2"})
    caster = make_unit(0, 2, 4)
    enemy = make_unit(1, 9, 1)
    inp = plugin_input("元素技:506694", [owner, caster, enemy], "0:2")
    engine = Engine(inp, ability_library(), handlers={}, scene_handlers={})
    engine.begin()
    assert engine.units["0:1"].vigour == 80
    assert engine.statuses.has("0:1", "永久气势补给")

    engine.begin_round(2)

    assert engine.units["0:1"].vigour == 110


def test_element_plugin_selectors_conditions_and_hit_multiplier_validation():
    library = ability_library()
    assert {"施放者", "敌阵与施放者同格", "己阵随机2位神攻"} <= set(
        __import__("aoqi_sim.plugins", fromlist=["SELECTORS"]).SELECTORS)
    owner = make_unit(0, 1, 0, relation={"kind": "召唤", "owner": "0:2"})
    caster = make_unit(0, 2, 4)
    attacker_a = make_unit(0, 3, 1, job=12)
    attacker_b = make_unit(0, 4, 2, job=22)
    attacker_c = make_unit(0, 5, 3, job=32)
    attacker = make_unit(1, 9, 4)
    units = [owner, caster, attacker_a, attacker_b, attacker_c, attacker]
    engine = Engine(normalize_input(make_input(units))[0], library,
                    handlers={}, scene_handlers={})
    engine.begin()
    ctx = {"owner": engine.units["0:1"], "team": 0, "params": {"caster": "0:2"},
           "engine": engine, "event_target_count": 4, "unit_counters": engine.unit_counters}
    assert select("施放者", {}, ctx, engine.units) == ["0:2"]
    assert select("敌阵与施放者同格", {}, ctx, engine.units) == ["1:9"]
    assert matches({"owner.is_contract_of_caster": True}, ctx)
    assert matches({"event.target_count_gte": 4}, ctx)
    assert matches({"owner.actions_turn_gte": 1}, dict(ctx, owner=engine.units["0:1"])) is False
    selected = select("己阵随机2位神攻", {}, ctx, engine.units)
    assert len(selected) == 2 and set(selected) <= {"0:3", "0:4", "0:5"}
    second_engine = Engine(normalize_input(make_input(copy.deepcopy(units)))[0], library,
                           handlers={}, scene_handlers={})
    second_ctx = dict(ctx, engine=second_engine)
    assert select("己阵随机2位神攻", {}, second_ctx, second_engine.units) == selected

    for key in ("event.target_count_gte", "owner.actions_turn_gte"):
        invalid_condition = {"id": "测试:条件", "name": "条件", "status": "待验证",
                             "triggers": [{"when": "开战", "if": {key: 0}, "target": "自身",
                                           "do": [{"effect": "改计数", "name": "a", "value": 1}]}]}
        with pytest.raises(PluginError, match=key):
            load_plugin(invalid_condition)

    plugin = {"id": "测试:受击计数", "name": "受击计数", "status": "待验证", "params": {},
              "triggers": [{"when": "受击后", "target": "自身", "do": [
                  {"effect": "改计数", "name": "累计", "value": 0,
                   "value_from_hit": "not_a_multiplier"}]}]}
    with pytest.raises(PluginError, match="value_from_hit"):
        load_plugin(plugin)
    plugin["triggers"][0]["do"][0]["value_from_hit"] = "multiplier_pct"
    assert load_plugin(plugin)["id"] == "测试:受击计数"


# ---------------------------------------------------------------- 元能技候选补全（规格 2026-10-19 A）

UNKNOWN_ELEMENT_SKILL = 505568      # 官方类型 0，但不在 ELEMENT_SKILLS 里（真实资源里有 17 个同类技能）
UNKNOWN_EMPOWER_SKILL = 506999      # 官方类型 1，但不在 ELEMENT_EMPOWERMENT_SKILLS 里


class _Sim(object):
    """`_element_skills` 只需要 `src()`。"""

    def __init__(self, src):
        self._src = src

    def src(self):
        return self._src


def element_skill_src():
    return {
        "dictionary": {
            "7100": {"raceId": 7100, "orgName": "[灵初]甲", "groupRaceId": 0,
                     "transformSkillNo": UNKNOWN_ELEMENT_SKILL},
            "7101": {"raceId": 7101, "orgName": "[灵初]乙", "groupRaceId": 0,
                     "transformSkillNo": UNKNOWN_EMPOWER_SKILL},
        },
        "skills": {"505568": {"name": "灵初王者阿瑞斯元素技"}},
        "transform_skills": {
            UNKNOWN_ELEMENT_SKILL: {"id": UNKNOWN_ELEMENT_SKILL, "name": "官方转换技名", "desc": "",
                                    "type": 0, "effects": ["ARR_RACE_TYPE:21:ALL:"], "attributes": []},
            UNKNOWN_EMPOWER_SKILL: {"id": UNKNOWN_EMPOWER_SKILL, "name": "官方赋能技名", "desc": "",
                                    "type": 1, "effects": ["ENERGIZE::ALL:"], "attributes": []},
        },
    }


def test_element_skills_lists_official_holders_outside_hardcoded_sets():
    """`_element_skills` 要列出官方持有、但不在两个硬编码集合里的元能技（modeled=False + 原因）。"""
    from aoqi_sim.webserver import _element_skills
    rows = {s["id"]: s for s in _element_skills(_Sim(element_skill_src()))["skills"]}

    row = rows[UNKNOWN_ELEMENT_SKILL]
    assert row["modeled"] is False
    assert row["unmodeled_reason"] == "只按官方配置改属性，其余效果未建模"
    assert row["holders"] == [7100] and row["type"] == 0 and row["element"] == "21"
    assert row["name"] == "灵初王者阿瑞斯元素技"            # 技能表名称优先

    empower = rows[UNKNOWN_EMPOWER_SKILL]
    assert empower["modeled"] is False and empower["unmodeled_reason"] == "赋能效果未建模"
    assert empower["type"] == 1 and empower["holders"] == [7101]

    # 硬编码条目：部分建模的写那段文字，完全建模的是 None
    # 2026-11-23（F19）：507395 的灵盾段已由 plugins/element/507395-白起.json 实现
    assert rows[507395]["modeled"] is True and rows[507395]["unmodeled_reason"] is None
    assert rows[507495]["modeled"] is True and rows[507495]["unmodeled_reason"] is None
    assert rows[506917]["modeled"] is True and rows[506917]["unmodeled_reason"] is None


def test_507616_模型化后给己阵神草单位挂元素活化():
    """507616（灵初王者阿瑞斯元素技）在 ELEMENT_SKILLS 里，装配后给己阵神草单位挂[元素活化]。"""
    from aoqi_sim.inputs import ELEMENT_SKILLS
    assert ELEMENT_SKILLS[507616]["element"] == "21"
    assert ELEMENT_SKILLS[507616]["target"] == "己阵神草"

    src = dict(formation_src(), dictionary=dictionary_for({7100: 7100, 7101: 7101}))
    src["dictionary"]["7100"]["attributes"] = "21"          # 神草（代码格 4，元素技目标）
    src["dictionary"]["7101"]["attributes"] = "23"          # 神火
    roster = {"pets": [roster_pet(100, 7100), roster_pet(101, 7101)]}
    code = formation_code("{v0ps[{p4r7100}{p5r7101}]sc{ts{s[{s[{p4i0}]i507616}]}}}")

    inp, _warnings = from_formation(src, code, roster, LINEUP, plugins=ability_library())
    units = [unit for unit in inp["units"] if unit["team"] == 0]
    target = next(unit for unit in units if unit["slot"] == 4)
    other = next(unit for unit in units if unit["slot"] == 5)

    assert target["element"] == "21"
    assert any(str(item.get("id", "")).startswith("元素技:507616") for item in target["plugins"])
    assert not any(str(item.get("id", "")).startswith("元素技:507616") for item in other["plugins"])
    assert inp["sources"]["formation_code"]["element_skills"] == [
        {"skill_id": 507616, "caster_uid": None, "target_uid": target["uid"]}]

    engine = Engine(inp, ability_library(), handlers={}, scene_handlers={})
    engine.begin()
    assert engine.units[target["uid"]].zone_mods()["元素活化"]["伤害提升"] == pytest.approx(0.1)


def test_未知类型0元素技只改属性不挂插件并记未建模():
    """不在 ELEMENT_SKILLS 里的官方类型 0 元素技：按官方属性改属性、不挂插件、记未建模。"""
    src = dict(formation_src(), dictionary=dictionary_for({7100: 7100, 7101: 7101}))
    src["dictionary"]["7100"]["attributes"] = "23"
    src["dictionary"]["7100"]["transformSkillNo"] = UNKNOWN_ELEMENT_SKILL
    src["dictionary"]["7101"]["attributes"] = "21"
    src["transform_skills"] = element_skill_src()["transform_skills"]
    roster = {"pets": [roster_pet(100, 7100), roster_pet(101, 7101)]}
    code = formation_code("{v0ps[{p4r7100}{p5r7101}]sc{ts{s[{s[{p4i0}]i505568}]}}}")

    inp, warnings = from_formation(src, code, roster, LINEUP, plugins=ability_library())
    units = [unit for unit in inp["units"] if unit["team"] == 0]
    target = next(unit for unit in units if unit["slot"] == 4)
    other = next(unit for unit in units if unit["slot"] == 5)

    assert target["element"] == "21"                        # 按官方 ARR_RACE_TYPE:21 改属性
    assert any("元素技 505568 只按官方配置改属性，其余效果未建模" in w for w in warnings)
    assert not any(str(item.get("id", "")).startswith("元素技:505568") for item in target["plugins"])
    # 同为神草的另一只也不挂[元素活化]（未建模的类型 0 不产生插件）
    assert other["element"] == "21"
    assert not any(isinstance(item, dict) and item.get("name") == "元素活化" for item in other["plugins"])
    labels = [entry for row in inp["sources"]["unmodeled"].values()
              for entry in (row.get("entries") or [])]
    assert any("元素技 505568 只按官方配置改属性" in label for label in labels)


def test_对手未知类型0元素技只改属性并改警告文字():
    """对手阵容同样口径：未知类型 0 按官方属性改属性、不挂插件，警告写「只按官方配置改属性」。"""
    from aoqi_sim.lineup import lineup_from_opponent
    from tests.sim.test_lineup import opponent, opp_src, raw

    src = opp_src()
    src["dictionary"]["6982"]["attributes"] = "23"
    src["dictionary"]["6982"]["transformSkillNo"] = UNKNOWN_ELEMENT_SKILL
    src["transform_skills"] = element_skill_src()["transform_skills"]

    _formation, units, _progressions, extra, warnings = lineup_from_opponent(
        src, opponent("11#0#0#0#0#0#0#0#0", [raw(11)], tsd="505568&11:0$"))

    assert extra["element_skill"] == (UNKNOWN_ELEMENT_SKILL, "1:11")
    assert units[0]["element"] == "21"
    assert any("对手元能技 505568 只按官方配置改属性，其余效果未建模" in w for w in warnings)
    assert not any("对手元能技 505568 未建模" in w for w in warnings)
