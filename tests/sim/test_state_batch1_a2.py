"""专用状态第 1 批 A2：15 只精灵的最后一条子句（精确装配 + 关键机制合成测试）。"""
from pathlib import Path

import pytest

from aoqi_sim.assemble import SPIRIT_PLUGINS, assemble_unit
from aoqi_sim.clauses import translate, translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin, select
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


REPO_ROOT = Path(__file__).resolve().parents[2]
ENTRY_PLUGINS = load_dir(str(REPO_ROOT / "plugins" / "entries"))
SPIRIT_PLUGIN_DATA = load_dir(str(REPO_ROOT / "plugins" / "spirits"))


# (本体 raceId, 品质, 技能类别, 最后一条未建模子句原文)
CLAUSES = [
    (6996, "S", "ultimate", "若自身有[免疫]（不计算全阵共享的[免疫]），则强化至造成600%攻击伤害"),
    (7001, "S", "legend", "若携带契约精灵，则额外令契约精灵获得[终答智慧]"),
    (7012, "S", "ultimate", "出手后，根据当前大回合释放超杀的次数获得额外效果：\n"
                            "第1次：令己阵生命值上限最高的2位精灵获得400点[格挡之力]（可触发3次）"
                            "与x点灵盾值（x等于目标持有的[格挡之力]乘以5000；可触发3次）"),
    (7061, "SSS", "ultimate", "出手后，获得自身250%基础生命值上限的灵盾值、[集中·纵向]与[沉梦初醒]"
                              "（上述所有效果可触发3次）"),
    (7090, "S", "ultimate", "出手前，有25%概率获得[瞬杀]（持续1次攻击；若己阵没有使用男性精灵，"
                            "则触发概率提升至100%）"),
    (7096, "SSS", "legend", "前3个大回合开始时，获得1次[暴击蓄力·300%]，令自身拥有的灵盾值提升至200万点"),
    (7110, "SSS", "legend", "若己阵使用女性精灵大于等于7位，则前3个大回合开始时获得以下效果"
                            "（持续3个敌阵完整回合；若灵初生神位于第1纵列，则强化至持续6个敌阵完整回合）：\n"
                            "敌阵完整回合结束后，令己阵生命值比例少于等于灵初生神的随机1位其他精灵"
                            "恢复自身38%基础生命值上限的生命值"),
    (7188, "S", "legend", "进入战斗时，若己阵使用神攻职业精灵数量少于等于1位，则第1个大回合开始时，"
                          "灵初白骑士获得[净邪断魄]和[隐身]（持续1个大回合）"),
    (7217, "S", "ultimate", "出手前，令自身所在横排站位最前的神速精灵获得1次[圣庭之种]（可触发3次）"),
    (7237, "SP", "legend", "进入战斗时，若自身有[龙尊权能]状态，则令己阵使用的所有精灵获得以下效果：\n"
                           "每个大回合首次出手后，获得1点[圣裁灵力]，然后根据己阵拥有[圣裁灵力]的点数触发效果：\n"
                           "拥有1~4点：获得2点通灵之魂；\n"
                           "拥有5~6点：令极限战斗力最低的1位其他存活精灵获得1次[连携]；\n"
                           "（[圣裁灵力]点数将在每个大回合开始时清空）"),
    (7253, "SS", "legend", "进入战斗时，若己阵使用精灵的神属性种类大于等于6种，"
                           "则令己阵生命值上限最高1位精灵获得[色彩同调]"),
    (7346, "S", "legend", "拥有5次[危机信号]"),
    (7395, "A", "ultimate", "出手后，获得[集中·全体]与[执辉圣骑]（持续3个敌阵完整回合，可触发3次）"),
    (7396, "SSS", "legend", "前3个大回合开始时，获得以下效果：己阵完整回合结束后，"
                            "存活的灵初元素极获得1层[无极灵力]与自身25%基础生命值上限的灵盾值"
                            "（持续3个己阵完整回合）"),
    (7514, "SSS", "legend", "进入战斗时，若己阵使用与自身相同神属性的其他精灵数量大于等于4位，"
                            "则获得[净穹灵力]与[固伤提升·4500]"),
]


A2_ENTRY_IDS = frozenset(("词条:危机信号", "词条:沉梦初醒", "词条:终答智慧",
                          "词条:净邪断魄", "词条:圣庭之种", "词条:色彩同调", "词条:同调灵力",
                          "词条:执辉圣骑", "词条:无极灵力", "词条:净穹灵力", "词条:至元御寰"))


def _unit(race, source, clause, *, skills=None, plugins=()):
    normal = {"id": 100 + race, "count": 1, "multiplier": 2.0, "clauses": []}
    ultimate = {"id": 200 + race, "count": 1, "multiplier": 2.0, "clauses": []}
    if source == "ultimate":
        ultimate["clauses"] = [clause]
    return {"uid": "0:%d" % race, "team": 0, "fighter_id": race, "race_id": race,
            "base_race_id": race, "name": "合成精灵%d" % race, "slot": 1,
            "panel": {"生命": 1000000, "速度": 100, "超物攻": 1000, "超魔攻": 500,
                      "超物防": 100, "超魔防": 100, "暴击率": 0.5,
                      "防暴率": 0, "格挡率": 0, "破击率": 0, "起始气势": 0},
            "skills": skills or {"normal": normal, "ultimate": ultimate},
            "relation": None, "plugins": list(plugins), "tags": [], "initial": None}


def _translated(clause, source, plugin_id="batch2.inline", **kwargs):
    plugin, leftovers = translate_partial(clause, source, plugin_id, **kwargs)
    assert plugin is not None and not leftovers
    load_plugin(plugin)
    return plugin


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), plugins or {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    return engine


def _inline(plugin, owner, **given):
    """把内联插件挂到单位上并返回「词条库 + 该插件」的注册表；given 是插件参数。"""
    item = {"id": plugin["id"], "plugin": plugin}
    if given:
        item["params"] = given
    owner.setdefault("plugins", []).append(item)
    return dict(ENTRY_PLUGINS, **{plugin["id"]: load_plugin(plugin)})


def _assemble_inline(unit, desc=""):
    """按装配器翻译天命/超杀：返回第一个内联插件，并保留它依赖的 A2 词条插件。"""
    result = assemble_unit(unit, desc, set(ENTRY_PLUGINS), ())
    assert result["clauses"] == [] and result["entries"] == []
    inline = [item for item in unit["plugins"]
              if isinstance(item, dict) and "plugin" in item]
    entries = [item for item in unit["plugins"]
               if isinstance(item, str) and item in A2_ENTRY_IDS]
    unit["plugins"] = entries + list(inline)
    return inline[0]["plugin"]


@pytest.mark.parametrize("race,quality,source,clause", CLAUSES)
def test_every_last_a2_spirit_clause_is_covered_by_exact_assembly(race, quality, source, clause):
    unit = _unit(race, source, clause)
    desc = clause if source == "legend" else ""
    result = assemble_unit(unit, desc, set(ENTRY_PLUGINS), ())
    assert result["clauses"] == []
    assert result["entries"] == []


def test_a2_entry_plugins_are_loadable_with_expected_ids():
    assert A2_ENTRY_IDS <= set(ENTRY_PLUGINS)


# ---- 6996 以世：条件强化攻击倍率 ----

def test_yishi_boost_multiplier_uses_unshared_immunity_only():
    clause = CLAUSES[0][3]
    plugin = _translated(clause, "ultimate", multiplier=4.0)
    unit = _unit(6996, "ultimate", clause)
    registry = _inline(plugin, unit)
    engine = _engine([unit, make_unit(1, 2, 0, hp=10 ** 9)], registry)
    engine.begin()
    engine.add_status("0:6996", Status("免疫", "共享", tags=("正面",), shared_key="池"), "共享")
    engine.execute(engine.units["0:6996"], "ultimate",
                   {"id": 206996, "count": 1, "multiplier": 4.0}, targets=["1:2"],
                   judgments=[{"critical": False, "block": False, "dodge": False}])
    assert not any(e.get("effect") == "强化倍率" for e in engine.log)

    own = _unit(6996, "ultimate", clause)
    registry = _inline(plugin, own)
    engine2 = _engine([own, make_unit(1, 2, 0, hp=10 ** 9)], registry)
    engine2.begin()
    engine2.add_status("0:6996", Status("免疫", "自身", tags=("正面",),
                                        duration={"unit": "受击", "left": 1}), "自身")
    engine2.execute(engine2.units["0:6996"], "ultimate",
                    {"id": 206996, "count": 1, "multiplier": 4.0}, targets=["1:2"],
                    judgments=[{"critical": False, "block": False, "dodge": False}])
    assert any(e.get("effect") == "强化倍率" and e.get("value") == pytest.approx(2.0)
               for e in engine2.log)
    hit = [e for e in engine2.log if e["type"] == "伤害"][-1]
    assert hit["value"] > 0


def test_boost_clause_without_multiplier_context_stays_untranslated():
    assert translate(CLAUSES[0][3], "ultimate", "x") is None


# ---- 7001 帝一鸣：契约精灵获得[终答智慧] ----

def test_diyiming_contract_gains_zhongda_zhihui_and_instant_kill():
    plugin = _translated(CLAUSES[1][3], "legend")
    owner = make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}])
    contract = make_unit(0, 2, 1, relation={"kind": "契约", "owner": "0:1"},
                         plugins=["词条:终答智慧"])
    registry = dict(ENTRY_PLUGINS, **{plugin["id"]: load_plugin(plugin)})
    engine = _engine([owner, contract, make_unit(1, 3, 0, hp=10 ** 9)], registry)
    engine.begin()
    assert engine.statuses.has("0:2", "终答智慧")
    engine.strike("1:3", "0:2", 1.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=0)
    assert not engine.statuses.has("0:2", "瞬杀")
    engine.add_status("0:2", Status("免疫", "测试", tags=("正面",),
                                    duration={"unit": "受击", "left": 1}), "测试")
    engine.strike("1:3", "0:2", 1.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=0)
    assert engine.statuses.has("0:2", "瞬杀")


# ---- 7012 拉斐尔：分档灵盾按目标格挡之力换算 ----

def test_raphael_first_tier_grants_block_power_and_shield_from_it():
    plugin = _translated(CLAUSES[2][3], "ultimate")
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1)
    registry = _inline(plugin, owner)
    high = make_unit(0, 2, 1, hp=5000, pa=1, ma=1)
    low = make_unit(0, 3, 2, hp=100, pa=1, ma=1)
    engine = _engine([owner, high, low, make_unit(1, 4, 0, hp=10 ** 6)], registry)
    engine.begin()
    engine.execute(engine.units["0:1"], "ultimate", {"id": 207012, "count": 1, "multiplier": 2.0},
                   targets=["1:4"], judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.counter("0:2", "格挡之力") == 400
    assert engine.units["0:2"].shield == 400 * 5000
    assert engine.counter("0:3", "格挡之力") == 0
    assert engine.units["0:3"].shield == 0


def test_raphael_second_tier_grants_souls_instead():
    clause = "出手后，根据当前大回合释放超杀的次数获得额外效果：\n第2次及以上：获得4点通灵之魂"
    unit = _unit(7012, "ultimate", clause)
    result = assemble_unit(unit, "", set(ENTRY_PLUGINS), ())
    assert result["clauses"] == []
    plugin = [item["plugin"] for item in unit["plugins"]
              if isinstance(item, dict) and "plugin" in item][0]
    assert plugin["triggers"][0]["if"]["owner.actions_round_gte"] == {"gte": 2,
                                                                     "skill_kind": "ultimate"}


# ---- 7061 盖西瑞：沉梦初醒的两种到期条件 ----

def test_gaseirui_chenmeng_chuxing_expires_after_four_enemy_turns():
    plugin = _translated(CLAUSES[3][3], "ultimate")
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1)
    registry = _inline(plugin, owner)
    engine = _engine([owner, make_unit(1, 2, 0, hp=10 ** 6)], registry)
    engine.begin()
    engine.execute(engine.units["0:1"], "ultimate", {"id": 207061, "count": 1, "multiplier": 2.0},
                   targets=["1:2"], judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.statuses.get("0:1", "沉梦初醒").charges == 4
    assert engine.statuses.has("0:1", "集中·纵向")
    assert engine.units["0:1"].shield == 2500
    for _ in range(3):
        engine.end_turn(1)
    assert engine.statuses.has("0:1", "沉梦初醒")
    engine.end_turn(1)
    assert not engine.statuses.has("0:1", "沉梦初醒")
    assert not engine.statuses.has("0:1", "集中·纵向")
    assert engine.units["0:1"].shield == 0


def test_gaseirui_chenmeng_chuxing_expires_after_two_large_hits_including_shield():
    owner = make_unit(0, 1, 0, hp=10 ** 9, pa=1, ma=1, plugins=["词条:沉梦初醒"])
    foe = make_unit(1, 2, 0, hp=10 ** 9, pa=10 ** 7)
    engine = _engine([owner, foe], dict(ENTRY_PLUGINS))
    engine.begin()
    engine.add_status("0:1", Status("沉梦初醒", "测试", charges=4, tags=("灵初", "正面")), "测试")
    engine.units["0:1"].shield = 3 * 10 ** 6
    engine.strike("1:2", "0:1", 2.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False},
                  applied_value=1.8 * 10 ** 6)
    assert engine.statuses.has("0:1", "沉梦初醒")      # 单次 180 万 + 灵盾 180 万 = 360 万，未达 400 万
    engine.strike("1:2", "0:1", 2.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False},
                  applied_value=2.2 * 10 ** 6)
    assert not engine.statuses.has("0:1", "沉梦初醒")   # 第二段 220 万 + 灵盾 120 万，两段累计达标
    assert engine.units["0:1"].shield == 0


# ---- 7090 莉莉丝：概率瞬杀随阵容提高 ----

def test_lilith_instant_kill_chance_rises_without_male_allies():
    plugin = _translated(CLAUSES[4][3], "ultimate")
    boost = plugin["triggers"][0]["do"][0]["params"]
    assert boost["chance"] == pytest.approx(0.25)
    assert boost["chance_if"]["if"] == {"owner.team_sex_count_lte": {"sex": "男", "count": 0}}
    assert boost["chance_if"]["chance"] == pytest.approx(1.0)


def test_lilith_full_female_team_always_triggers_instant_kill():
    plugin = _translated(CLAUSES[4][3], "ultimate")
    owner = make_unit(0, 1, 0, sex="女")
    registry = _inline(plugin, owner)
    ally = make_unit(0, 2, 1, sex="女")
    foe = make_unit(1, 3, 0, hp=10 ** 9, pd=0)
    engine = _engine([owner, ally, foe], registry, seed=7)
    engine.begin()
    engine.execute(engine.units["0:1"], "ultimate", {"id": 207090, "count": 1, "multiplier": 2.0},
                   targets=["1:3"], judgments=[{"critical": False, "block": False, "dodge": False}])
    hit = [e for e in engine.log if e["type"] == "伤害"][-1]
    assert any("概率瞬杀" in note and "触发" in note and "未触发" not in note
               for note in hit["notes"])

    male_owner = make_unit(0, 4, 0, sex="男")
    registry = _inline(plugin, male_owner)
    engine2 = _engine([male_owner, make_unit(0, 5, 1, sex="男"),
                       make_unit(1, 6, 0, sex="男", hp=10 ** 9, pd=0)], registry, seed=7)
    engine2.begin()
    engine2.execute(engine2.units["0:4"], "ultimate",
                    {"id": 207090, "count": 1, "multiplier": 2.0}, targets=["1:6"],
                    judgments=[{"critical": False, "block": False, "dodge": False}])
    hit2 = [e for e in engine2.log if e["type"] == "伤害"][-1]
    assert any("概率瞬杀" in note and "未触发" in note for note in hit2["notes"])


# ---- 7096 奈非利塔：灵盾提升至 200 万 ----

def test_nephilita_raises_shield_to_two_million_only_when_lower():
    plugin = _translated(CLAUSES[5][3], "legend")
    owner = make_unit(0, 1, 0)
    registry = _inline(plugin, owner)
    engine = _engine([owner, make_unit(1, 2, 0)], registry)
    engine.begin()
    engine.begin_round(1)
    assert engine.units["0:1"].shield == 2000000
    engine.units["0:1"].shield = 3000000
    engine.begin_round(2)
    assert engine.units["0:1"].shield == 3000000


# ---- 7110 希里欧斯：女性阵容的随机治疗 ----

def test_hilod_heals_lowest_ratio_ally_each_enemy_turn_end():
    unit = _unit(7110, "legend", CLAUSES[6][3])
    unit["panel"]["生命"] = 1000
    unit["sex"] = "女"
    unit["slot"] = 0                                   # 第 1 纵列最前排（纵列编号修正后 = 格子 0/1/2）
    plugin = _assemble_inline(unit, CLAUSES[6][3])
    # 第 1 个触发器在「大回合开始」各挂一份独立计时；第 2 个在敌阵完整回合结束后逐份触发回血
    assert [t["when"] for t in plugin["triggers"]] == ["大回合开始", "完整回合结束后"]
    timer_effect = plugin["triggers"][0]["do"][0]
    assert timer_effect["params"]["独立计时的完整回合数"] == 3
    assert timer_effect["slot_boost"] == {
        "params": {"独立计时的完整回合数": 6}, "owner.slot_in": [0, 1, 2]}
    registry = dict(ENTRY_PLUGINS, **{plugin["id"]: load_plugin(plugin)})
    females = [make_unit(0, n, n, sex="女", hp=1000) for n in range(2, 9)]
    engine = _engine([unit] + females + [make_unit(1, 9, 0, hp=1000)], registry)
    engine.begin()
    unit_state = engine.units["0:7110"]
    unit_state.hp = 500                                # 治疗条件是「比例不高于持有者」
    for state in engine.units.values():
        if state.team == 0:
            state.hp = 1000
    engine.units["0:3"].hp = 100
    unit_state.hp = 500
    engine.begin_round(1)
    assert engine.statuses.has("0:7110", "疗愈衰减") is False
    engine.end_turn(1)
    # 一份计时只回一次（第 1 纵列那份共 6 个敌阵完整回合）
    assert engine.units["0:3"].hp == 100 + 380
    assert engine.statuses.get_all("0:7110", "效果·计时")[0].params["独立计时的完整回合数"] == 5
    engine.end_turn(1)
    assert engine.units["0:3"].hp == 100 + 380 + 380
    assert engine.statuses.get_all("0:7110", "效果·计时")[0].params["独立计时的完整回合数"] == 4


def test_hilod_non_first_column_keeps_three_enemy_turns():
    unit = _unit(7110, "legend", CLAUSES[6][3])
    unit["panel"]["生命"] = 1000
    unit["sex"] = "女"
    unit["slot"] = 4                                   # 第 2 纵列（格子 3/4/5），不是强化纵列，不强化
    plugin = _assemble_inline(unit, CLAUSES[6][3])
    assert plugin["triggers"][0]["do"][0]["params"]["独立计时的完整回合数"] == 3


def test_hilod_condition_requires_seven_female_allies():
    plugin = _translated(CLAUSES[6][3], "legend")
    owner = make_unit(0, 1, 0)
    registry = _inline(plugin, owner)
    females = [make_unit(0, n, n, sex="女") for n in range(2, 8)]
    engine = _engine([owner] + females + [make_unit(1, 9, 0)], registry)
    engine.begin()
    engine.units["0:2"].hp = 1
    engine.begin_round(1)
    engine.end_turn(1)
    assert engine.units["0:2"].hp == 1        # 只有 6 位女性，不触发


def test_hilod_first_column_gets_longer_duration():
    plugin = _translated(CLAUSES[6][3], "legend")
    assert [t["when"] for t in plugin["triggers"]] == ["大回合开始", "完整回合结束后"]
    assert plugin["triggers"][1]["if"]["event.side"] == "敌阵"
    assert plugin["triggers"][1]["if"]["owner.status"] == "效果·计时"
    assert "第1纵列（纵深0，即最前排，对应格子编号 0/1/2）额外挂一份加长计时" in plugin["note"]
    owner = make_unit(0, 1, 0, sex="女")               # slot 0 = 第 1 纵列（格子 0/1/2）
    registry = _inline(plugin, owner)
    females = [make_unit(0, n, n, sex="女") for n in range(2, 9)]
    engine = _engine([owner] + females + [make_unit(1, 9, 0)], registry)
    engine.begin()
    engine.begin_round(1)
    assert engine.statuses.get_all("0:1", "效果·计时")[0].params["独立计时的完整回合数"] == 6
    engine.end_turn(1)
    assert engine.statuses.has("0:1", "疗愈衰减") is False


# ---- 7188 白骑士：净邪断魄与隐身 ----

def test_white_knight_gets_states_with_at_most_one_attacker():
    plugin = _translated(CLAUSES[7][3], "legend")
    # 「己阵使用神攻职业精灵数量少于等于1位」= 神攻职业人数 ≤ 1（含自身），不是「神攻人数 < 全部人数」
    assert plugin["triggers"][0]["if"] == {
        "team.job_count_cmp": {"left": ["神攻"], "op": "lte", "right": 1},
        "round.gte": 1, "round.lte": 1}
    assert plugin["triggers"][0]["when"] == "大回合开始"
    # 末尾的「（持续1个大回合）」只属于[隐身]；[净邪断魄]是永久词条状态
    assert "duration" not in plugin["triggers"][0]["do"][0]
    assert plugin["triggers"][0]["do"][1]["duration"] == {"unit": "大回合", "left": 1}
    owner = make_unit(0, 1, 0, job=21, hp=1000)
    registry = _inline(plugin, owner)
    engine = _engine([owner, make_unit(0, 2, 1, job=24), make_unit(1, 3, 0)], registry)
    engine.begin()
    engine.begin_round(1)
    assert engine.statuses.has("0:1", "净邪断魄")
    assert engine.statuses.has("0:1", "隐身")
    assert engine.statuses.get("0:1", "净邪断魄").duration is None
    engine.begin_round(4)
    assert engine.statuses.has("0:1", "净邪断魄")        # 永久：后面的大回合仍在


def test_white_knight_states_fail_with_two_attackers():
    plugin = _translated(CLAUSES[7][3], "legend")
    owner = make_unit(0, 1, 0, job=22)
    registry = _inline(plugin, owner)
    engine = _engine([owner, make_unit(0, 2, 1, job=22), make_unit(1, 3, 0)], registry)
    engine.begin()
    engine.begin_round(1)
    assert not engine.statuses.has("0:1", "净邪断魄")


def test_jingxie_duanpo_triggers_at_team_action_six():
    owner = make_unit(0, 1, 0, plugins=["词条:净邪断魄"])
    mates = [make_unit(0, n, n) for n in range(2, 4)]
    engine = _engine([owner] + mates + [make_unit(1, 9, 8, hp=10 ** 9)], dict(ENTRY_PLUGINS))
    engine.begin()
    engine.begin_round(1)
    engine.add_status("0:1", Status("净邪断魄", "测试", tags=("灵初", "正面")), "测试")
    skill = {"id": 101, "count": 1, "multiplier": 1.0}
    for index in range(5):
        actor = engine.units["0:%d" % (2 + index % 2)]
        engine.execute(actor, "normal", skill, targets=["1:9"], applied=[0])
    assert engine.pending_extra == []
    engine.execute(engine.units["0:2"], "normal", skill, targets=["1:9"], applied=[0])
    # 「首次达到 6 时获得 1 次[连携]」：本次出手结算后立即排入一次连携出手（同一次出手里就被消费）
    assert ("0:1", "连携") in engine.pending_extra
    assert engine.statuses.has("0:1", "回气储备")


# ---- 7217 卡雅：圣庭之种 ----

def test_kaya_grants_seed_to_frontmost_speed_ally_in_row():
    plugin = _translated(CLAUSES[8][3], "ultimate")
    trigger = plugin["triggers"][0]
    assert trigger["target"] == "自身横排最前神速"
    assert trigger["limit"] == {"per_battle": 3}
    assert trigger["do"][0]["name"] == "圣庭之种"
    assert trigger["do"][0]["gain_counter"] == "获得·圣庭之种"
    assert trigger["do"][0]["duration"] == {"unit": "受击", "left": 99}
    owner = make_unit(0, 1, 3, pa=1, ma=1)
    registry = dict(ENTRY_PLUGINS, **{plugin["id"]: load_plugin(plugin)})
    owner["plugins"].append({"id": plugin["id"], "plugin": plugin})
    owner["plugins"].append({"id": "词条:圣庭之种", "params": {"caster": "0:1"}})
    front = make_unit(0, 2, 0, job=21)
    behind = make_unit(0, 3, 6, job=21)
    other = make_unit(0, 4, 1, job=21)
    for mate in (front, behind, other):
        mate["plugins"].append({"id": "词条:圣庭之种", "params": {"caster": "0:1"}})
    engine = _engine([owner, front, behind, other, make_unit(1, 9, 0, hp=10 ** 6)], registry)
    engine.begin()
    engine.execute(engine.units["0:1"], "ultimate", {"id": 207217, "count": 1, "multiplier": 2.0},
                   targets=["1:9"], judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.statuses.has("0:2", "圣庭之种")
    assert engine.statuses.has("0:2", "免伤")
    assert engine.statuses.get("0:2", "圣庭之种").charges == 1
    assert not engine.statuses.has("0:3", "圣庭之种")


def _seed_engine(caster_alive=True):
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1)
    owner["plugins"] = [{"id": "词条:圣庭之种", "params": {"caster": "0:2"}}]
    caster = make_unit(0, 2, 1, hp=5000000, pa=1, ma=1)
    foe = make_unit(1, 3, 0, hp=10 ** 6)
    engine = _engine([owner, caster, foe], dict(ENTRY_PLUGINS))
    engine.begin()
    engine.unit_counters[("0:1", "获得·圣庭之种")] = 0
    engine.add_status("0:1", Status("圣庭之种", "词条:圣庭之种", charges=1,
                                    tags=("灵初", "正面")), "词条:圣庭之种")
    engine.unit_counters[("0:1", "获得·圣庭之种")] = 1
    if not caster_alive:
        engine.units["0:2"].alive, engine.units["0:2"].hp = False, 0
    return engine, engine.units["0:2"]


def test_sacred_seed_grants_aegis_on_gain_and_link_after_first_action():
    engine, caster = _seed_engine()
    assert engine.statuses.has("0:1", "免伤")
    engine.execute(engine.units["0:1"], "normal", engine.units["0:1"].spec["skills"]["normal"],
                   targets=["1:3"], applied=[0])
    # 效果来源（卡雅 0:2）拿到 1 次连携：出手结算后先落成[待发连携]，随后被引擎取走排进待执行出手
    assert ("0:2", "连携") in engine.pending_extra
    assert not engine.statuses.has("0:1", "圣庭之种")


def test_sacred_seed_revives_caster_when_dead():
    engine, caster = _seed_engine(caster_alive=False)
    engine.execute(engine.units["0:1"], "normal", engine.units["0:1"].spec["skills"]["normal"],
                   targets=["1:3"], applied=[0])
    assert caster.alive and caster.hp == 1000000
    assert not engine.statuses.has("0:1", "圣庭之种")


# ---- 7237 双生圣龙·白：「拥有5~6点：…」分档行不当作拥有[X]句式 ----

def test_dragon_white_legend_registers_link_clauses_without_gaps():
    unit = _unit(7237, "legend", CLAUSES[9][3])
    result = assemble_unit(unit, CLAUSES[9][3], set(ENTRY_PLUGINS), ())
    assert result["clauses"] == [] and result["entries"] == []
    registered = [text for _pid, text in SPIRIT_PLUGINS.get(7237, ())]
    assert any("拥有5~6点" in text for text in registered)


# ---- 7253 缪斯：色彩同调与同调灵力 ----

def test_muse_legend_grants_color_harmony_to_highest_hp_ally():
    plugin = _translated(CLAUSES[10][3], "legend")
    owner = make_unit(0, 1, 0, element="25")
    registry = _inline(plugin, owner)
    high = make_unit(0, 2, 1, hp=5000)
    mates = [make_unit(0, n, n, element=element, hp=100)
             for n, element in zip(range(3, 8), ("21", "22", "23", "24", "26"))]
    engine = _engine([owner, high] + mates + [make_unit(1, 9, 0)], registry)
    engine.begin()
    assert engine.statuses.has("0:2", "色彩同调")
    engine.begin_round(1)
    assert engine.statuses.has("0:2", "集中·横向")
    assert engine.statuses.stacks("0:2", "同调灵力") == 3


def test_tongdiao_lingli_switches_element_and_shields_before_attack():
    owner = make_unit(0, 1, 0, hp=1000, pd=10, md=10, plugins=["词条:同调灵力"])
    owner["element"] = "21"
    foe = make_unit(1, 2, 0, hp=10 ** 6)
    foe["element"] = "23"
    engine = _engine([owner, foe], dict(ENTRY_PLUGINS))
    engine.begin()
    engine.add_status("0:1", Status("同调灵力", "测试", stacks=3, max_stacks=3,
                                    tags=("灵初", "正面")), "测试")
    engine.strike("1:2", "0:1", 1.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=1)
    assert engine.units["0:1"].shield == 299     # 300 点灵盾先垫上，被本次 1 点伤害扣掉 1
    assert engine.statuses.stacks("0:1", "同调灵力") == 2


# ---- 7346 塔梨：危机信号 ----

def _crisis_engine(hits=None):
    owner = make_unit(0, 1, 3,
                      plugins=[{"id": "词条:危机信号", "params": {"hits": hits}} if hits is not None
                               else "词条:危机信号"])
    foe = make_unit(1, 2, 3, hp=10 ** 9)
    attacker = make_unit(0, 4, 0)
    engine = _engine([owner, attacker, foe], dict(ENTRY_PLUGINS))
    engine.begin()
    assert engine.statuses.has("0:1", "危机信号")       # 开战即持有
    assert engine.statuses.get("0:1", "危机信号").charges == (hits if hits is not None else 5)
    return engine


def test_crisis_signal_removes_immunity_before_aegis():
    engine = _crisis_engine()
    engine.add_status("1:2", Status("免疫", "测试", tags=("正面",),
                                    duration={"unit": "受击", "left": 1}), "测试")
    engine.add_status("1:2", Status("免伤", "测试", tags=("正面",),
                                    duration={"unit": "受击", "left": 1}), "测试")
    engine.strike("0:4", "0:1", 1.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=100)
    assert not engine.statuses.has("1:2", "免疫")
    assert engine.statuses.has("1:2", "免伤")
    assert engine.statuses.get("0:1", "危机信号").charges == 4


def test_crisis_signal_removes_aegis_when_no_immunity():
    engine = _crisis_engine()
    engine.add_status("1:2", Status("免伤", "测试", tags=("正面",),
                                    duration={"unit": "受击", "left": 1}), "测试")
    engine.strike("0:4", "0:1", 1.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=100)
    assert not engine.statuses.has("1:2", "免伤")
    assert engine.statuses.get("0:1", "危机信号").charges == 4


def test_crisis_signal_removes_block_power_or_keeps_charge():
    engine = _crisis_engine()
    engine.add_counter("1:2", "格挡之力", 1000, "测试")
    engine.strike("0:4", "0:1", 1.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=100)
    assert engine.counter("1:2", "格挡之力") == 600
    assert engine.statuses.get("0:1", "危机信号").charges == 4
    engine.unit_counters[("1:2", "格挡之力")] = 0
    engine.strike("0:4", "0:1", 1.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=100)
    assert engine.statuses.get("0:1", "危机信号").charges == 4     # 三项都做不了，不消耗


# ---- 7395 白起：执辉圣骑 ----

def test_baiqi_ultimate_grants_focus_and_reactive_entry():
    unit = _unit(7395, "ultimate", CLAUSES[12][3])
    plugin = _assemble_inline(unit)
    registry = dict(ENTRY_PLUGINS, **{plugin["id"]: load_plugin(plugin)})
    engine = _engine([unit, make_unit(1, 2, 0, hp=10 ** 6)], registry)
    engine.begin()
    engine.execute(engine.units["0:7395"], "ultimate",
                   {"id": 207395, "count": 1, "multiplier": 2.0}, targets=["1:2"],
                   judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.statuses.has("0:7395", "集中·全体")
    assert engine.statuses.has("0:7395", "执辉圣骑")
    assert engine.statuses.get("0:7395", "执辉圣骑").duration == {"unit": "对方完整回合", "left": 3}


def test_zhihui_shengqi_shields_or_heals_by_hp_ratio():
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1, plugins=["词条:执辉圣骑"])
    engine = _engine([owner, make_unit(1, 2, 0, hp=10 ** 6)], dict(ENTRY_PLUGINS))
    engine.begin()
    engine.add_status("0:1", Status("执辉圣骑", "测试", tags=("灵初", "正面")), "测试")
    engine.strike("1:2", "0:1", 1.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=100)
    assert engine.units["0:1"].shield == 500
    engine.units["0:1"].shield = 0
    engine.strike("1:2", "0:1", 1.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=700)
    assert engine.units["0:1"].hp == 500


# ---- 7396 元素极：无极灵力 ----

def test_element_extreme_legend_heals_and_stacks_power_each_allied_turn():
    """前 3 个大回合各挂一份「持续3个己阵完整回合」的[无极灵力]；效果期间每个己阵完整回合结束后加 1 层与 25% 灵盾。

    第 4 批之后：原文「每个大回合开始时层数清空」已实现（状态参数 clear_on_round，G2），
    所以每个大回合开始层数归零，只剩该大回合内各计时实例新加的层；灵盾照常累加。
    """
    unit = _unit(7396, "legend", CLAUSES[13][3])
    unit["panel"]["生命"] = 1000
    plugin = _assemble_inline(unit, CLAUSES[13][3])
    registry = dict(ENTRY_PLUGINS, **{plugin["id"]: load_plugin(plugin)})
    engine = _engine([unit, make_unit(1, 9, 0, hp=10 ** 6)], registry)
    engine.begin()
    engine.begin_round(1)
    timers = engine.statuses.get_all("0:7396", "无极灵力·计时")
    assert [t.params["独立计时的完整回合数"] for t in timers] == [3]
    engine.end_turn(0)                                    # 第 1 个己阵完整回合结束后：第 1 份触发
    assert engine.statuses.stacks("0:7396", "无极灵力") == 1
    assert engine.units["0:7396"].shield == 250
    engine.begin_round(2)                                 # 第 4 批之后：新大回合开始层数清空
    assert not engine.statuses.has("0:7396", "无极灵力")
    engine.end_turn(0)                                    # 第 2 个己阵完整回合结束后：两份各触发一次
    assert engine.statuses.stacks("0:7396", "无极灵力") == 2
    assert engine.units["0:7396"].shield == 250 + 500
    engine.begin_round(3)
    assert not engine.statuses.has("0:7396", "无极灵力")
    engine.end_turn(0)                                    # 第 3 个己阵完整回合结束后：三份各触发一次
    assert engine.statuses.stacks("0:7396", "无极灵力") == 3
    assert engine.statuses.has("0:7396", "瞬杀")           # 达到 3 层时给[瞬杀]
    engine.begin_round(4)
    engine.end_turn(0)                                    # 第 1 份已到期（3 个完整回合），只剩后两份
    assert engine.statuses.stacks("0:7396", "无极灵力") == 2
    assert engine.units["0:7396"].shield == 250 + 500 + 750 + 500


def test_wuji_lingli_rewards_at_three_and_six_stacks():
    owner = make_unit(0, 1, 0, plugins=["词条:无极灵力"])
    engine = _engine([owner, make_unit(1, 2, 0, hp=10 ** 6)], dict(ENTRY_PLUGINS))
    engine.begin()
    engine.begin_round(1)
    engine.add_status("0:1", Status("无极灵力", "测试", stacks=3, max_stacks=6,
                                    tags=("灵初", "正面")), "测试")
    assert engine.statuses.has("0:1", "瞬杀")
    engine.remove_status("0:1", "无极灵力", "测试")
    engine.add_status("0:1", Status("无极灵力", "测试", stacks=6, max_stacks=6,
                                    tags=("灵初", "正面")), "测试")
    assert engine.statuses.has("1:2", "灵力枷锁")
    assert engine.statuses.has("1:2", "灵力枷锁")
    engine.begin_round(2)
    assert engine.counter("0:1", "无极三层已结算") == 0


def test_zhiyuan_yuhuan_element_skill_grants_domain_status():
    from aoqi_sim.inputs import ELEMENT_SKILLS, _element_skill_plugin

    skill = ELEMENT_SKILLS[507396]
    assert not skill.get("unmodeled")
    plugin = _element_skill_plugin(507396, "0:1", skill)["plugin"]
    assert plugin["triggers"][0]["do"][1]["name"] == "至元御寰"
    assert plugin["triggers"][0]["do"][1]["duration"] == {"unit": "大回合", "left": 3}


# ---- 7514 光龙：净穹灵力 ----

def test_light_dragon_legend_requires_four_same_element_allies():
    plugin = _translated(CLAUSES[14][3], "legend")
    owner = make_unit(0, 1, 1, element="25")
    registry = _inline(plugin, owner)
    same = [make_unit(0, n, n) for n in range(2, 6)]
    for unit in same:
        unit["element"] = "25"
    other = make_unit(0, 6, 6, element="23")
    engine = _engine([owner] + same + [other, make_unit(1, 9, 8)], registry)
    engine.begin()
    assert engine.statuses.has("0:1", "净穹灵力")
    assert engine.statuses.get("0:1", "固伤提升").params["value"] == 4500

    fewer = make_unit(0, 7, 1, element="25")
    registry = _inline(plugin, fewer)
    engine2 = _engine([fewer, make_unit(0, 8, 2, element="25"), make_unit(0, 9, 3, element="25"),
                       make_unit(1, 10, 8)], registry)
    engine2.begin()
    assert not engine2.statuses.has("0:7", "净穹灵力")


def test_jingqiong_lingli_removes_dodge_and_block_power_with_round_caps():
    owner = make_unit(0, 1, 0, hp=10 ** 9, pa=1, ma=1, plugins=["词条:净穹灵力"])
    engine = _engine([owner, make_unit(1, 2, 0, hp=10 ** 12, pd=0)], dict(ENTRY_PLUGINS),
                     resources={"0": {}, "1": {"闪避灵力": {"value": 5000}}})
    engine.begin()
    engine.add_status("0:1", Status("净穹灵力", "测试", tags=("灵初", "正面")), "测试")
    engine.add_counter("1:2", "格挡之力", 5000, "测试")
    engine.strike("0:1", "1:2", 1.0, "合成攻击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=1)
    assert engine.resources[1]["闪避灵力"]["value"] == 4400
    assert engine.counter("1:2", "格挡之力") == 3300
    engine.strike("0:1", "1:2", 1.0, "合成攻击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=1)
    assert engine.resources[1]["闪避灵力"]["value"] == 4400
    assert engine.counter("1:2", "格挡之力") == 3200
    engine.begin_round(2)
    engine.strike("0:1", "1:2", 1.0, "合成攻击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=1)
    assert engine.resources[1]["闪避灵力"]["value"] == 3800
    assert engine.counter("1:2", "格挡之力") == 1500


# ---- 通用新增能力 ----

def test_tier_line_action_accepts_trailing_colon():
    plugin = _translated(CLAUSES[2][3], "ultimate")
    assert plugin["triggers"][0]["limit"] == {"per_battle": 3}


def test_conditional_entry_action_uses_round_timing():
    plugin = _translated(CLAUSES[7][3], "legend")
    trigger = plugin["triggers"][0]
    assert trigger["when"] == "大回合开始"
    assert trigger["if"]["team.job_count_cmp"] == {"left": ["神攻"], "op": "lte", "right": 1}
    assert trigger["if"]["round.gte"] == trigger["if"]["round.lte"] == 1


def test_split_attack_phrases_merge_into_target_rule():
    from aoqi_sim.skills import parse_skill

    parsed = parse_skill("攻击敌阵极限战斗力最高1位精灵，造成300%攻击伤害")
    assert parsed["attack"]["target_rule"] == {"kind": "战力最高"}
    assert parsed["attack"]["multiplier"] == 3.0
    assert parsed["clauses"] == []


def test_row_frontmost_speed_selector_prefers_shallowest_in_row():
    owner = make_unit(0, 1, 3)
    front = make_unit(0, 2, 0, job=21)
    behind = make_unit(0, 3, 6, job=21)
    other_row = make_unit(0, 4, 1, job=21)
    other_job = make_unit(0, 5, 2, job=22)
    engine = _engine([owner, front, behind, other_row, other_job, make_unit(1, 9, 8)])
    engine.begin()
    chosen = select("自身横排最前神速", {},
                    {"team": 0, "owner": engine.units["0:1"]}, engine.units)
    assert chosen == ["0:2"]
    engine.units["0:2"].alive = False
    chosen = select("自身横排最前神速", {},
                    {"team": 0, "owner": engine.units["0:1"]}, engine.units)
    assert chosen == ["0:3"]


def test_same_slot_selector_picks_enemy_with_identical_slot():
    owner = make_unit(0, 1, 3)
    engine = _engine([owner, make_unit(1, 2, 3), make_unit(1, 3, 4)])
    engine.begin()
    assert select("目标同格子编号", {}, {"team": 0, "owner": engine.units["0:1"]},
                  engine.units) == ["1:2"]
