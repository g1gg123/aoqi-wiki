"""技能建模第 3 轮：集中范围、组合次数限制、新条件/选择器/积木、「回血后」时机，
以及路因加德 7573、乐蒂 7211、阿瑞斯 7397 的精灵插件（合成数据）。"""
import os

import pytest

from aoqi_sim.assemble import SPIRIT_PLUGINS
from aoqi_sim.clauses import translate_partial
from aoqi_sim.effects import apply_effect
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import PluginError, load_dir, load_plugin, select
from aoqi_sim.rules import target as target_rules
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SPIRITS = load_dir(os.path.join(ROOT, "plugins", "spirits"))


def _engine(units, plugins=None):
    eng = Engine(make_input(units), plugins or {}, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    return eng


def _plugin(pid, triggers):
    return {pid: load_plugin({"id": pid, "name": pid, "status": "待验证", "triggers": triggers})}


# ---- 集中范围 ----

def test_focus_row_only_redirects_attacks_on_same_row():
    # 格子：横排 = slot % 3。持有者在 slot 3（横排 0），默认目标 slot 0 同横排 → 改为持有者
    enemies = [("e0", 0), ("e3", 3), ("e1", 1)]
    assert target_rules.pick_with_status(0, enemies, {"e3": "横向"}, set()) == "e3"
    # 攻击方在横排 1，默认目标 e1（横排 1）与持有者不同横排 → 不改写
    assert target_rules.pick_with_status(1, enemies, {"e3": "横向"}, set()) == "e1"


def test_focus_column_only_redirects_attacks_on_same_column():
    enemies = [("e0", 0), ("e1", 1), ("e3", 3)]
    # 持有者 e1 纵深 0；默认目标 e0 纵深 0 → 改为 e1
    assert target_rules.pick_with_status(0, enemies, {"e1": "纵向"}, set()) == "e1"
    # 持有者 e3 纵深 1，默认目标 e0 纵深 0 → 不改写
    assert target_rules.pick_with_status(0, enemies, {"e3": "纵向"}, set()) == "e0"


def test_focus_whole_still_overrides_everything():
    enemies = [("e0", 0), ("e5", 5)]
    assert target_rules.pick_with_status(0, enemies, {"e5": "全体"}, set()) == "e5"
    assert target_rules.pick_with_status(0, enemies, {"e5"}, set()) == "e5"


# ---- 组合次数限制 ----

def test_limit_per_round_and_per_battle_together():
    plugins = _plugin("p", [{"when": "大回合开始", "target": "自身",
                             "do": [{"effect": "改计数", "name": "次数", "value": 1}],
                             "limit": {"per_round": 1, "per_battle": 2}}])
    me = make_unit(0, 1, 0)
    me["plugins"] = ["p"]
    eng = _engine([me, make_unit(1, 2, 0)], plugins)
    eng.begin()
    for n in (1, 2, 3):
        eng.begin_round(n)
        eng.begin_round(n)                       # 同一大回合再触发一次：被每回合 1 次挡住
    assert eng.counter("0:1", "次数") == 2       # 共 2 次


def test_limit_group_is_shared_across_triggers():
    triggers = [{"when": "大回合开始", "target": "自身", "do": [{"effect": "改计数", "name": "a", "value": 1}],
                 "limit": {"per_battle": 3, "group": "g"}},
                {"when": "大回合开始", "target": "自身", "do": [{"effect": "改计数", "name": "b", "value": 1}],
                 "limit": {"per_battle": 3, "group": "g"}}]
    me = make_unit(0, 1, 0)
    me["plugins"] = ["p"]
    eng = _engine([me, make_unit(1, 2, 0)], _plugin("p", triggers))
    eng.begin()
    for n in (1, 2, 3):
        eng.begin_round(n)
    assert eng.counter("0:1", "a") + eng.counter("0:1", "b") == 3


def test_limit_validation_rejects_unknown_keys():
    with pytest.raises(PluginError):
        _plugin("p", [{"when": "开战", "target": "自身", "do": [{"effect": "改计数", "name": "a", "value": 1}],
                       "limit": {"group": "g"}}])
    with pytest.raises(PluginError):
        _plugin("p", [{"when": "开战", "target": "自身", "do": [{"effect": "改计数", "name": "a", "value": 1}],
                       "limit": {"per_battle": 1, "foo": 1}}])


# ---- 条件 ----

def _team(extra_mine=(), **kw):
    me = make_unit(0, 1, 4, **kw)
    units = [me] + list(extra_mine) + [make_unit(1, 9, 0)]
    return me, units


def test_team_dead_count_and_has_other_race_conditions():
    mate = make_unit(0, 2, 0, race_id=7580)
    me, units = _team([mate], race_id=7573)
    me["base_race_id"] = 7573
    triggers = [{"when": "开战", "if": {"team.has_other_race": [7573, 7580]}, "target": "自身",
                 "do": [{"effect": "改计数", "name": "有", "value": 1}]},
                {"when": "大回合开始", "if": {"team.dead_count_gte": 1}, "target": "自身",
                 "do": [{"effect": "改计数", "name": "死", "value": 1}]},
                {"when": "大回合开始", "if": {"team.dead_count_lt": 1}, "target": "自身",
                 "do": [{"effect": "改计数", "name": "活", "value": 1}]}]
    me["plugins"] = ["p"]
    eng = _engine(units, _plugin("p", triggers))
    eng.begin()
    assert eng.counter("0:1", "有") == 1
    eng.begin_round(1)
    eng.units["0:2"].alive = False
    eng.begin_round(2)
    assert (eng.counter("0:1", "活"), eng.counter("0:1", "死")) == (1, 1)


def test_has_other_race_ignores_owner_itself():
    me, units = _team(race_id=7573)
    me["plugins"] = ["p"]
    eng = _engine(units, _plugin("p", [{"when": "开战", "if": {"team.has_other_race": [7573]}, "target": "自身",
                                        "do": [{"effect": "改计数", "name": "有", "value": 1}]}]))
    eng.begin()
    assert eng.counter("0:1", "有") == 0


def test_resist_power_and_counter_eq_conditions():
    me, units = _team()
    me["panel"]["抵抗之力"] = 200
    triggers = [{"when": "开战", "if": {"owner.resist_power_gte": 200}, "target": "自身",
                 "do": [{"effect": "改计数", "name": "抵抗", "value": 5}]},
                {"when": "开战", "if": {"owner.counter_eq": {"name": "抵抗", "value": 5}}, "target": "自身",
                 "do": [{"effect": "改计数", "name": "等于", "value": 1}]}]
    me["plugins"] = ["p"]
    eng = _engine(units, _plugin("p", triggers))
    eng.begin()
    assert (eng.counter("0:1", "抵抗"), eng.counter("0:1", "等于")) == (5, 1)


def test_contract_race_in_condition():
    me = make_unit(0, 1, 0)
    contract = make_unit(0, 2, 1, race_id=7397, relation={"kind": "契约", "owner": "0:1"})
    me["plugins"] = ["p"]
    eng = _engine([me, contract, make_unit(1, 9, 0)],
                  _plugin("p", [{"when": "开战", "if": {"owner.contract_race_in": [7397]}, "target": "自身及契约精灵",
                                 "do": [{"effect": "改计数", "name": "契约", "value": 1}]}]))
    eng.begin()
    assert (eng.counter("0:1", "契约"), eng.counter("0:2", "契约")) == (1, 1)


def test_first_element_ult_round_condition_counts_per_element():
    a = make_unit(0, 1, 0, element="23")
    b = make_unit(0, 2, 1, element="23")
    c = make_unit(0, 3, 2, element="22")
    a["plugins"] = ["p"]
    eng = _engine([a, b, c, make_unit(1, 9, 0, hp=10 ** 9)],
                  _plugin("p", [{"when": "出手结算后", "if": {"actor.side": "己阵", "actor.first_element_ult_round": True},
                                 "target": "自身", "do": [{"effect": "改计数", "name": "点", "value": 1}]}]))
    eng.begin()
    eng.begin_round(1)
    for uid in ("0:1", "0:2", "0:3"):            # 神火两次（只算第一次）+ 神水一次
        u = eng.units[uid]
        eng.execute(u, "ultimate", u.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
    assert eng.counter("0:1", "点") == 2
    eng.begin_round(2)
    u = eng.units["0:2"]
    eng.execute(u, "ultimate", u.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
    assert eng.counter("0:1", "点") == 3          # 新大回合重新计


# ---- 选择器 ----

def test_row_and_column_cross_selector_includes_self():
    units = [make_unit(0, n, slot) for n, slot in ((1, 4), (2, 1), (3, 3), (4, 0), (5, 7))] + [make_unit(1, 9, 0)]
    eng = _engine(units)
    ctx = {"owner": eng.units["0:1"], "team": 0}
    # slot 4：横排 1（slot 1、7）、纵深 1（slot 3）
    # 含自身（试用 ledi-vs-vspl：乐蒂两次超杀后自己复活两次）
    assert select("己阵同横排和同纵列", {}, ctx, eng.units) == ["0:2", "0:3", "0:1", "0:5"]


def test_highest_vigour_attacker_and_preferred_attacker_power_selectors():
    # 职业编码 22 = 神攻、21 = 神速、24 = 神盾（jobs.base_job）
    a = make_unit(0, 1, 0, job=22, power_max=30000)
    b = make_unit(0, 2, 1, job=22, power_max=32000)
    c = make_unit(0, 3, 2, job=24, power_max=40000)
    eng = _engine([a, b, c, make_unit(1, 9, 0)])
    eng.units["0:1"].vigour, eng.units["0:2"].vigour = 150, 100
    ctx = {"owner": eng.units["0:3"], "team": 0}
    assert select("己阵气势最高神攻", {}, ctx, eng.units) == ["0:1"]
    assert select("己阵优先神攻极限战斗力最高1位", {}, ctx, eng.units) == ["0:2"]
    eng.units["0:1"].alive = eng.units["0:2"].alive = False   # 没有存活神攻：谁也不选（trial-27 B1）
    assert select("己阵优先神攻极限战斗力最高1位", {}, ctx, eng.units) == []
    assert select("己阵气势最高神攻", {}, ctx, eng.units) == []


# ---- 积木与时机 ----

def test_counter_set_and_raise_max_hp():
    me = make_unit(0, 1, 0, hp=1000)
    eng = _engine([me, make_unit(1, 9, 0)])
    eng.begin()
    ctx = {"owner": eng.units["0:1"], "team": 0}
    apply_effect(eng, {"effect": "改计数", "name": "x", "value": 4}, ["0:1"], ctx, "测试")
    apply_effect(eng, {"effect": "改计数", "name": "x", "value": 0, "set": True}, ["0:1"], ctx, "测试")
    assert eng.counter("0:1", "x") == 0
    apply_effect(eng, {"effect": "生命上限提升", "rate": 1.0}, ["0:1"], ctx, "测试")
    assert (eng.units["0:1"].hp, eng.units["0:1"].max_hp) == (2000, 2000)


def test_raise_max_hp_skipped_when_report_snapshot_exists_at_start():
    me = make_unit(0, 1, 0, hp=1000, initial={"max_hp": 5000, "hp": 5000, "vigour": 50})
    me["plugins"] = ["p"]
    eng = _engine([me, make_unit(1, 9, 0)],
                  _plugin("p", [{"when": "开战", "target": "自身", "do": [{"effect": "生命上限提升", "rate": 1.0}]}]))
    eng.begin()
    assert eng.units["0:1"].max_hp == 5000


def test_revive_given_to_ally_uses_source_base_hp():
    giver = make_unit(0, 1, 0, hp=3000)
    ally = make_unit(0, 2, 1, hp=1000)
    eng = _engine([giver, ally, make_unit(1, 9, 0)])
    eng.begin()
    effect = {"effect": "加状态", "name": "死亡复生", "charges": 1, "params": {"hp_rate": 0.5}}
    ctx = {"owner": eng.units["0:1"], "team": 0}
    apply_effect(eng, effect, ["0:2"], ctx, "测试")
    apply_effect(eng, effect, ["0:2"], ctx, "测试")   # 两次获得：次数累加
    for _ in range(2):
        eng._apply_damage(eng.units["1:9"], eng.units["0:2"], 10 ** 6, "测试", {})
        assert eng.units["0:2"].alive and eng.units["0:2"].hp == 1000   # 来源 3000×50% 截断到上限 1000
    eng._apply_damage(eng.units["1:9"], eng.units["0:2"], 10 ** 6, "测试", {})
    assert not eng.units["0:2"].alive


def test_after_heal_timing_fires_for_healed_unit():
    me = make_unit(0, 1, 0, hp=1000)
    me["plugins"] = ["p"]
    eng = _engine([me, make_unit(1, 9, 0)],
                  _plugin("p", [{"when": "回血后", "if": {"target.is_owner": True}, "target": "自身",
                                 "do": [{"effect": "改计数", "name": "回血", "value": 1}]}]))
    eng.begin()
    eng.units["0:1"].hp = 500
    eng.heal("0:1", 100, "测试")
    eng.heal("0:1", 0, "测试")                   # 回血量为 0：不触发
    assert eng.counter("0:1", "回血") == 1


# ---- 翻译器 ----

def test_translator_conditional_branches_share_whole_limit():
    clause = ("出手后，若己阵死亡的精灵数量大于等于1位，则令己阵生命值最低的6位精灵恢复自身30%基础生命值上限的生命值，"
              "否则令己阵与自身同横排和同纵列的精灵获得[死亡复生·40%]（上述所有效果可触发6次）")
    plugin, rest = translate_partial(clause, "ultimate", "t")
    assert rest == []
    load_plugin(plugin)
    then, other = plugin["triggers"]
    assert then["if"]["team.dead_count_gte"] == 1 and other["if"]["team.dead_count_lt"] == 1
    assert then["limit"] == other["limit"] == {"per_battle": 6, "group": "上述所有效果"}
    assert other["target"] == "己阵同横排和同纵列"


def test_translator_new_statuses_and_subjects():
    plugin, rest = translate_partial("进入战斗时，若自身有[龙尊权能]状态，获得[终湮灵力]与[全伤提升·3000]", "legend", "t")
    assert rest == [] and plugin["triggers"][0]["do"][0]["name"] == "终湮灵力"
    plugin, rest = translate_partial("进入战斗时，若自身拥有的[抵抗之力]大于等于200点，则额外获得[生命补给·1000000]",
                                     "legend", "t")
    assert rest == [] and plugin["triggers"][0]["if"] == {"owner.resist_power_gte": 200}
    plugin, rest = translate_partial("若携带契约精灵，则在进入战斗时召唤契约精灵，并令自身与自身的契约精灵获得"
                                     "[固伤提升·2000]、[固伤降低·2000]", "legend", "t")
    assert rest == [] and plugin["triggers"][0]["target"] == "自身及契约精灵"


def test_else_branch_without_inverse_condition_is_not_translated():
    plugin, rest = translate_partial("出手后，若自身当前生命值大于等于50%，则获得[伤害提升·10%]，否则获得[受伤降低·10%]",
                                     "ultimate", "t")
    assert len(plugin["triggers"]) == 1 and rest == ["否则获得[受伤降低·10%]"]


# ---- 精灵插件 ----

def test_spirit_plugins_registered_and_loadable():
    for race in (7573, 7211, 7397):
        for pid, _ in SPIRIT_PLUGINS[race]:
            assert pid in SPIRITS


def _with_spirit(pid, unit):
    unit["plugins"] = [pid]
    return {pid: SPIRITS[pid]}


def test_luingade_7573_focus_and_hp_with_other_luingade():
    me = make_unit(0, 1, 0, hp=1000, race_id=7573)
    plugins = _with_spirit("精灵:7573:路因加德", me)
    mate = make_unit(0, 2, 1, race_id=7580)
    eng = _engine([me, mate, make_unit(1, 9, 0)], plugins)
    eng.begin()
    u = eng.units["0:1"]
    assert (u.hp, u.max_hp) == (2000, 2000)
    assert eng.statuses.has("0:1", "集中·全体")
    eng.remove_status("0:1", "集中·全体", "测试")
    u.hp = 1000
    eng.heal("0:1", 10, "测试")
    assert eng.statuses.has("0:1", "集中·全体")


def test_luingade_7573_alone_gets_nothing_at_start():
    me = make_unit(0, 1, 0, hp=1000, race_id=7573)
    eng = _engine([me, make_unit(1, 9, 0)], _with_spirit("精灵:7573:路因加德", me))
    eng.begin()
    assert eng.units["0:1"].max_hp == 1000 and not eng.statuses.has("0:1", "集中·全体")


def test_ledi_song_points_grant_link_at_three_and_reserve_at_six():
    ledi = make_unit(0, 1, 0, element="21")
    plugins = _with_spirit("精灵:7211:乐颂灵愿", ledi)
    mates = [make_unit(0, n, n - 1, element=str(20 + n)) for n in range(2, 7)]   # 22–26
    eng = _engine([ledi] + mates + [make_unit(1, 9, 0, hp=10 ** 9)], plugins)
    eng.rules["combo_trigger"] = "self"
    eng.begin()
    eng.begin_round(1)
    for n, uid in enumerate(["0:1", "0:2", "0:3", "0:4", "0:5", "0:6"], 1):
        u = eng.units[uid]
        eng.execute(u, "ultimate", u.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
        if n == 3:
            assert eng.statuses.has("0:1", "待发连携")
    assert eng.counter("0:1", "乐颂灵愿") == 6
    assert eng.statuses.has("0:1", "回气储备")
    eng.begin_round(2)
    assert eng.counter("0:1", "乐颂灵愿") == 0


def test_ares_7397_legend_shield_limit_and_ult_support():
    ares = make_unit(0, 1, 0, hp=4000, job=24)
    plugins = {pid: SPIRITS[pid] for pid in ("精灵:7397:圣盾形态", "精灵:7397:阿瑞斯")}
    ares["plugins"] = ["精灵:7397:圣盾形态", "精灵:7397:阿瑞斯"]   # 与装配顺序一致：圣盾辅助先于天命变身
    mate = make_unit(0, 2, 1, hp=1000, job=22, power_max=30000)
    eng = _engine([ares, mate, make_unit(1, 9, 0, hp=10 ** 9)], plugins)
    eng.begin()
    for n in range(1, 6):
        eng.begin_round(n)
        u = eng.units["0:1"]
        eng.execute(u, "ultimate", u.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
        eng.execute(u, "ultimate", u.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])  # 同回合第二次
        eng.end_round()
    shields = [e for e in eng.log if e["type"] == "灵盾" and e["unit"] == "0:1"]
    assert [e["value"] for e in shields] == [3000, 3000, 3000]      # 每回合 1 次、共 3 次
    # 三次超杀给神攻队友各一份[死亡复生·50%]，按份保存（规格 2026-10-20 通用缺口第 1 批 T15；
    # 旧断言是合并成一份 charges=3，正是本次要修掉的「多份共用最后一次参数」行为）
    revives = eng.statuses.get_all("0:2", "死亡复生")
    assert len(revives) == 3
    assert all(item.charges == 1 and item.params["base_hp"] == 4000 for item in revives)
    # 同回合第二次超杀时阿瑞斯在圣盾形态（只有前 3 个大回合会变身）：辅助气势最高神攻，
    # 2026-11-28 实机 xf-1-2 #039 证实按阿瑞斯自身基础生命（base="owner"）150% 算盾：4000 × 150% = 6000
    assert [e["value"] for e in eng.log if e["type"] == "灵盾" and e["unit"] == "0:2"] == [6000] * 3


# ---- 极 7532：继承契约天命、变身为契约精灵 ----

def _ji_units():
    ji = make_unit(0, 1, 0, hp=4000, race_id=7535, base_race_id=7532)
    ji["skills"] = {"normal": {"id": 107535, "multiplier": 2.0}, "ultimate": {"id": 207535, "multiplier": 4.0}}
    ares = make_unit(0, 2, 1, hp=3000, race_id=7397, base_race_id=7397, job=24,
                     relation={"kind": "召唤", "owner": "0:1"})
    ares["skills"] = {"normal": {"id": 107397, "multiplier": 2.0}, "ultimate": {"id": 207397, "multiplier": 2.0}}
    return ji, ares


def test_inherit_contract_copies_skills_and_legend_but_not_progression():
    from aoqi_sim.inputs import _inherit_contract
    ji, ares = _ji_units()
    ji["plugins"] = ["精灵:7532:极", "词条:灵初被动"]
    ares["plugins"] = ["星神:天煞孤星", "精灵:7397:圣盾形态", "精灵:7397:阿瑞斯", "词条:灵初被动",
                       {"id": "词条:受伤降低", "params": {"value": 0.4}}]   # 圣盾辅助不继承（trial-27 B1/A1）
    library = load_dir(os.path.join(ROOT, "plugins"))
    out = {"0:1": {"entries": []}, "0:2": {"entries": []}}
    _inherit_contract(ji, [ji, ares], library, out)
    inherited = [p for p in ji["plugins"] if isinstance(p, dict)]
    assert [p["id"] for p in inherited] == ["继承:0:2:精灵:7397:阿瑞斯", "继承:0:2:词条:受伤降低"]
    assert inherited[1]["params"] == {"value": 0.4}
    triggers = inherited[0]["plugin"]["triggers"]
    skill_triggers = [t for t in triggers if "skill.kind" in t["if"]]
    assert skill_triggers and all(t["if"]["owner.transformed"] is True for t in skill_triggers)
    legend = [t for t in triggers if "skill.kind" not in t["if"]]
    assert legend and all("owner.transformed" not in t["if"] for t in legend)
    for p in inherited:
        load_plugin(p["plugin"])


def test_inherit_contract_is_idempotent_across_two_assemblies():
    """同一份单位被装配两遍时，继承插件不得重复追加（2026-11-29 真实 PVP：敌阵极的
    开战灵盾被复制两份，引擎 8,513,732 = 2 × 战报 4,256,866）。

    变异思路：去掉 `_inherit_contract` 里 `new_id in existing` 的守卫，本测试立刻红。
    """
    from aoqi_sim.inputs import _inherit_contract
    ji, ares = _ji_units()
    ji["plugins"] = ["精灵:7532:极", "词条:灵初被动"]
    ares["plugins"] = ["精灵:7397:阿瑞斯", {"id": "词条:受伤降低", "params": {"value": 1}}]
    library = load_dir(os.path.join(ROOT, "plugins"))
    out = {"0:1": {"entries": []}, "0:2": {"entries": []}}
    _inherit_contract(ji, [ji, ares], library, out)
    first_ids = [p["id"] for p in ji["plugins"] if isinstance(p, dict)]
    assert first_ids.count("继承:0:2:词条:受伤降低") == 1
    _inherit_contract(ji, [ji, ares], library, out)             # 第二遍装配
    second_ids = [p["id"] for p in ji["plugins"] if isinstance(p, dict)]
    assert second_ids == first_ids                                # 不重复追加
    assert second_ids.count("继承:0:2:词条:受伤降低") == 1


def test_inherit_contract_skipped_for_other_contracts():
    from aoqi_sim.inputs import _inherit_contract
    ji, other = _ji_units()
    other["race_id"] = other["base_race_id"] = 7396
    other["plugins"] = ["精灵:7397:阿瑞斯"]
    ji["plugins"] = []
    _inherit_contract(ji, [ji, other], load_dir(os.path.join(ROOT, "plugins")), {"0:1": {"entries": []}})
    assert ji["plugins"] == []


def test_ji_transforms_into_contract_for_one_link_action():
    ji, ares = _ji_units()
    plugins = _with_spirit("精灵:7532:极", ji)
    eng = _engine([ji, ares, make_unit(1, 9, 0, hp=10 ** 9)], plugins)
    eng.begin()
    eng.begin_round(1)
    u = eng.units["0:1"]
    u.vigour = 130
    eng.execute(u, "ultimate", eng.skill_for(u, "ultimate"), targets=["1:9"], applied=[0])
    assert eng.statuses.has("0:1", "变身契约") and eng.statuses.has("0:1", "回气储备")
    assert eng.skill_for(u, "ultimate")["id"] == 207397            # 变身期间用契约的技能
    eng._drain_extra()                                              # 连携：回气储备补到 100 → 契约超杀
    acts = [e for e in eng.log if e["type"] == "出手" and e["actor"] == "0:1"]
    assert [(e["skill_id"], e["extra"]) for e in acts] == [(207535, None), (207397, "连携")]
    # [变身契约]目前仍按「结束后变回」处理（E 系列 D 只改属性切换，不改持续时机）：e6「恶」记录 9 的
    # 额外普攻按原文可能仍在变身内，但把状态延长到整个额外出手链会让 10-07 奇迹队等旧场次回归退步
    # （逐点相等 1261→1258），故未启用，留给验收方决定。
    assert not eng.statuses.has("0:1", "变身契约")
    assert eng.skill_for(u, "ultimate")["id"] == 207535
    shields = [e["value"] for e in eng.log if e["type"] == "灵盾" and e["unit"] == "0:1"]
    assert shields == [4000]                                        # 变身出手时自身超杀效果不再触发


def test_ares_shield_form_does_not_attack_and_uses_form_skill():
    ares = make_unit(0, 1, 0, hp=4000, job=24)
    ares["skills"] = {"normal": {"id": 107397, "multiplier": 2.0}, "ultimate": {"id": 207397, "multiplier": 2.0}}
    plugins = {pid: SPIRITS[pid] for pid in ("精灵:7397:圣盾形态", "精灵:7397:阿瑞斯")}
    ares["plugins"] = ["精灵:7397:圣盾形态", "精灵:7397:阿瑞斯"]
    mate = make_unit(0, 2, 1, hp=1000, job=22)
    eng = _engine([ares, mate, make_unit(1, 9, 0, hp=10 ** 9)], plugins)
    eng.begin()
    eng.begin_round(1)
    u = eng.units["0:1"]
    eng.execute(u, "ultimate", eng.skill_for(u, "ultimate"))          # 第一次：照常攻击，出手后进入圣盾形态
    assert eng.statuses.has("0:1", "圣盾形态")
    form_skill = eng.skill_for(u, "ultimate")
    assert form_skill["id"] == 207398 and form_skill["no_attack"] is True
    hits_before = sum(1 for e in eng.log if e["type"] == "伤害")
    eng.execute(u, "ultimate", form_skill)                             # 第二次（同回合）：不攻击，只辅助神攻
    assert sum(1 for e in eng.log if e["type"] == "伤害") == hits_before
    # 2026-11-28 实机 xf-1-2 #039 证实按阿瑞斯自身基础生命（base="owner"）150% 算盾：4000 × 150% = 6000
    assert [e["value"] for e in eng.log if e["type"] == "灵盾" and e["unit"] == "0:2"] == [6000]


def test_first_and_rest_target_multipliers():
    from aoqi_sim.skills import parse_skill
    parsed = parse_skill("攻击2位精灵，对首位攻击目标造成400%攻击伤害，对其他攻击目标造成200%攻击伤害；出手后，获得[连击]")
    assert parsed["attack"]["count"] == 2
    assert (parsed["attack"]["multiplier"], parsed["attack"]["rest_multiplier"]) == (4.0, 2.0)
    assert parsed["clauses"] == ["出手后，获得[连击]"]
    me = make_unit(0, 1, 0, pa=600)
    eng = _engine([me, make_unit(1, 8, 0, hp=10 ** 9, pd=100, md=100), make_unit(1, 9, 1, hp=10 ** 9, pd=100, md=100)])
    eng.begin()
    skill = {"id": 207238, "multiplier": 4.0, "rest_multiplier": 2.0, "count": 2}
    no_crit = {"critical": False, "block": False}
    hits = eng.execute(eng.units["0:1"], "ultimate", skill, targets=["1:8", "1:9"],
                       judgments=[dict(no_crit), dict(no_crit)], applied=[0, 0])
    assert hits[0] == 2 * hits[1]
