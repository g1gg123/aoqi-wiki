"""子句翻译器（合成文本，句式取自官方技能描述）。"""
import pytest

from aoqi_sim.clauses import translate
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin
from tests.sim.simbuild import make_input, make_unit


def tr(clause, source="ultimate"):
    p = translate(clause, source, "子句:1:%s:1" % source)
    if p is not None:
        load_plugin(p)                             # 翻译结果必须能通过插件校验
    return p


def only(p):
    assert len(p["triggers"]) == 1
    return p["triggers"][0]


def test_after_action_extra_and_kind_condition():
    t = only(tr("出手后，获得[二段连击]"))
    assert t["when"] == "出手结算后"
    assert t["if"] == {"actor.is_owner": True, "skill.kind": "ultimate"}
    assert t["do"] == [{"effect": "额外出手", "kind": "二段连击"}]
    assert only(tr("出手后，获得1次[连携]", "legend"))["if"] == {"actor.is_owner": True}


@pytest.mark.parametrize("head,cond", [
    ("进入战斗时", {}), ("大回合开始时", {}),
    ("前3个大回合开始时", {"round.lte": 3}), ("第2个大回合开始时", {"round.lte": 2, "round.gte": 2})])
def test_round_timings(head, cond):
    t = only(tr("%s，获得30%%基础生命值上限的灵盾值" % head, "legend"))
    assert t["if"] == cond
    assert t["do"] == [{"effect": "加灵盾", "base_hp_rate": 0.3}]


def test_status_with_duration_limit_and_cost():
    t = only(tr("出手后，获得[免疫]（持续1次受击；可触发3次）"))
    assert t["limit"] == {"per_battle": 3}
    assert t["do"] == [{"effect": "加状态", "name": "免疫", "tags": ["正面"], "max_stacks": 1,
                        "duration": {"unit": "受击", "left": 1}}]
    t = only(tr("出手后，令目标获得[灵力枷锁]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）"))
    assert t["target"] == "目标"
    assert t["do"][0]["cost"] == {"kind": "抵抗之力", "value": 264}
    assert t["do"][0]["duration"] == {"unit": "出手", "left": 1}
    t = only(tr("进入战斗时，令己阵所有精灵获得[全伤提升·3000]（需消耗目标100点[强化之力]，否则失效）", "legend"))
    assert t["target"] == "己阵全体"
    assert t["do"][0]["params"] == {"value": 3000.0}
    assert t["do"][0]["cost"] == {"kind": "强化之力", "value": 100}


def test_params_charges_and_stacking():
    t = only(tr("前3个大回合开始时，获得1次[死亡复生·100%]", "legend"))
    assert t["do"][0]["params"] == {"hp_rate": 1.0} and t["do"][0]["charges"] == 1
    assert only(tr("进入战斗时，获得[受伤降低·20%]", "legend"))["do"][0]["params"] == {"value": 0.2}
    assert "max_stacks" not in only(tr("出手后，获得[伤害提升·10%]（可叠加）"))["do"][0]


def test_war_spirit_gain():
    """[战意激增·X%] 翻成带百分数参数的状态（倍率增加由引擎读取，见 RULE_STATUS「战意激增」）。"""
    t = only(tr("出手前，获得[战意激增·300%]"))
    assert t["when"] == "出手前" and t["target"] == "自身"
    assert t["do"] == [{"effect": "加状态", "name": "战意激增", "tags": ["灵初", "正面"], "max_stacks": 1,
                        "params": {"value": 3.0}}]
    assert tr("出手前，获得[战意激增·300]") is None      # 百分数写法不对


def test_multiple_segments_and_selectors():
    p = tr("出手后，获得50点气势，并令目标获得[受伤提升·40%]（目标可消耗88点[抵抗之力]令该效果无效）")
    assert [t["target"] for t in p["triggers"]] == ["自身", "目标"]
    p = tr("出手后，恢复自身50%基础生命值上限的生命值，获得[连击]")
    assert only(p)["do"] == [{"effect": "回血", "base_hp_rate": 0.5}, {"effect": "额外出手", "kind": "连击"}]


@pytest.mark.parametrize("clause", [
    "出手后，若自身拥有[连携]，则获得2点通灵之魂",            # 条件
    "出手后，获得[热血焚火]",                                # 不认识的状态
    "出手前，令目标获得[灵力枷锁]",                          # 出手前没有目标
    "出手后，获得[免疫]（持续1次攻击）",                      # 不支持的持续方式
    "出手后，令目标获得[灵力枷锁]（持续3个己阵完整回合）",      # 计数方与对象阵营不一致
    "出手后，令己阵所有精灵获得自身50%基础生命值上限的灵盾值",  # 灵盾基数是来源精灵
    "出手后，令己阵所有精灵获得1次[死亡复生·50%]",            # 复生基数是来源精灵
    "出手后，获得[受伤降低·30]",                              # 百分数写法不对
    "出手后，获得[固伤提升·1200]（持续2次出手），获得50点气势（可触发3次）",  # 限制不明确
    "攻击后，获得[连击]",                                     # 不认识的时机
    "[光之奇迹]：\n出手前，获得[连击]",                        # 多段
    "获得[连击]",                                             # 没有时机
    "出手后，获得[暴伤提升·100%]与[无视格挡]（持续1次完整出手）",
])
def test_rejected(clause):
    assert tr(clause) is None


def test_gain_block_power():
    assert only(tr("出手后，获得400点[格挡之力]"))["do"] == [
        {"effect": "改计数", "name": "格挡之力", "value": 400}]
    assert only(tr("出手后，获得400点[格挡之力]（可触发3次）"))["limit"] == {"per_battle": 3}
    for note in ("持续1次受击", "可叠加", "需消耗目标100点[强化之力]，否则失效"):
        assert tr("出手后，获得400点[格挡之力]（%s）" % note) is None


@pytest.mark.parametrize("head", ["出手前", "出手后"])
def test_skill_book_clause_uses_skill_id(head):
    p = translate(head + "，获得[连击]", "normal", "x", skill_id=106551)
    assert only(p)["if"] == {"actor.is_owner": True, "skill.id": 106551}
    load_plugin(p)


@pytest.mark.parametrize("head", ["进入战斗时", "大回合开始时", "前3个大回合开始时", "第2个大回合开始时"])
def test_skill_book_rejects_non_action_timing(head):
    assert translate(head + "，获得[连击]", "normal", "x", skill_id=106551) is None


def test_skill_book_block_power_and_execution():
    me = make_unit(0, 1, 0)
    me["skill_book"] = {"106551": {"id": 106551, "multiplier": 1.0, "kind_hint": "normal",
                                  "clauses": ["出手后，获得1100点[格挡之力]"]}}
    assemble_unit(me, "", (), ())
    assert me["plugins"][0]["plugin"]["triggers"][0]["do"] == [
        {"effect": "改计数", "name": "格挡之力", "value": 1100}]
    e = Engine(make_input([me, make_unit(1, 2, 0, hp=10 ** 9)]), {}, handlers={}, scene_handlers={})
    e.begin()
    u = e.units["0:1"]
    e.execute(u, "normal", me["skills"]["normal"])
    assert e.counter(u.uid, "格挡之力") == 0
    e.execute(u, "normal", me["skill_book"]["106551"])
    assert e.counter(u.uid, "格挡之力") == 1100
    e.execute(u, "normal", me["skills"]["normal"])
    assert e.counter(u.uid, "格挡之力") == 1100


def test_after_action_vigour_survives_ultimate_reset():
    p = tr("出手后，获得50点气势")
    me = make_unit(0, 1, 0, start_vigour=100, plugins=[{"id": p["id"], "plugin": p}])
    e = Engine(make_input([me, make_unit(1, 2, 0, hp=10 ** 9)]), {}, handlers={}, scene_handlers={})
    e.begin()
    u = e.units["0:1"]
    u.vigour = 100
    e.execute(u, "ultimate", me["skills"]["ultimate"])
    assert u.vigour == 50                         # 超杀清零后再获得 50
    e.execute(u, "normal", me["skills"]["normal"])
    assert u.vigour == 100                        # 普攻 +50，子句只对超杀生效


def test_solid_defense_scaled_to_points():
    t = only(tr("进入战斗时，获得[坚固防御·30]", "legend"))
    assert t["do"][0]["params"] == {"value": 300000.0}


def test_partial_translation_keeps_known_parts():
    from aoqi_sim.clauses import translate_partial
    clause = "出手后，获得1100点[格挡之力]，并获得[集中·全体]（受到攻击后，若没有触发格挡或免疫，则移除[集中·全体]）"
    p, rest = translate_partial(clause, "normal", "x", skill_id=106983)
    assert p["triggers"][0]["do"] == [{"effect": "改计数", "name": "格挡之力", "value": 1100}]
    assert p["triggers"][0]["if"] == {"actor.is_owner": True, "skill.id": 106983}
    assert rest == ["并获得[集中·全体]（受到攻击后，若没有触发格挡或免疫，则移除[集中·全体]）"]
    p, rest = translate_partial("出手前，获得200点[格挡之力]与1次[暴击蓄力·300%]", "normal", "x", skill_id=1)
    assert p["triggers"][0]["do"] == [{"effect": "改计数", "name": "格挡之力", "value": 200}]
    assert rest == ["1次[暴击蓄力·300%]"]


@pytest.mark.parametrize("clause", [
    "出手前，若攻击神盾精灵，则获得[战意激增·450%]，否则获得[二段连击]",      # 整体条件
    "出手后，获得[连击]，获得[暴击蓄力·50%]（可触发3次）",                    # 丢掉的部分带次数限制
    "出手后，获得[暴击蓄力·50%]",                                             # 没有可翻译的部分
])
def test_partial_translation_rejects_whole(clause):
    from aoqi_sim.clauses import translate_partial
    assert translate_partial(clause, "ultimate", "x") == (None, [clause])


def test_partial_translation_same_as_translate_when_complete():
    from aoqi_sim.clauses import translate_partial
    p, rest = translate_partial("出手后，获得[连击]", "ultimate", "子句:1:ultimate:1")
    assert rest == [] and p == tr("出手后，获得[连击]")
