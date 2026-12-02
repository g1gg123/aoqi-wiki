# -*- coding: utf-8 -*-
"""龙枢王者·极 6362 收魂处理器的合成数据测试。

覆盖（任务书 t6 ④ 的 8 个题目 + 装配/注册/零影响守卫）：
1. 开战不发放[恒灭之境]（发放由英雄技 306362 插件负责；处理器只放行引擎减免）；
2. 超杀出手后己阵 +2 通灵之魂；
3. 己阵有 1 层[恒灭之境]时 +2 被减到 +1（走引擎 `change_resource`，不重复实现）；
4. 非超杀不加；
5. 持有者阵亡后不触发；
6. 重放按战报播种魂数不二次减免（播种是直接写资源，只减后续获得）；
7. [复生·Ⅲ] 不触发，整场只留一条 unsupported 记录；
8. 多层[恒灭之境]层数相加、最低减到 0；
另加：装配侧只把超杀整句留在未建模（[复生·Ⅲ] 未实现）、已覆盖清单留空、
注册与皮肤回退、无关 raceId 零影响。

原文（官方技能表，输入 `sources.unmodeled["1:3198"].clauses` 同一原文）：
    超杀：出手后，令己阵生命值最低的2位精灵获得[复生·Ⅲ]（可触发3次），并获得2点通灵之魂
    天命：[恒灭之境]：每次获得通灵之魂前，减少1点通灵之魂
"""
import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import SOUL_GAIN_REDUCERS, Engine
from aoqi_sim.handlers import handler_for, load_handlers
from tests.sim.simbuild import make_input, make_unit

SOURCE = "处理器 龙枢王者·极 race6362"
NO_CRIT = {"critical": False, "block": False, "dodge": False}
SOUL = "通灵之魂"
HENGMIE = "恒灭之境"
SUPER_CLAUSE = "出手后，令己阵生命值最低的2位精灵获得[复生·Ⅲ]（可触发3次），并获得2点通灵之魂"
LEGEND_926362 = "；".join([
    "免疫初级负面效果，受到的反弹伤害降为0",
    "攻击满气势的目标，不会增加目标气势",
    "免疫气势降低效果，受到的非直接伤害降为0",
    "大回合开始时，触发[时光回溯]（持续4个大回合）",
    "[时光回溯]：触发时，若自身死亡则获得[复生·Ⅲ]，否则获得气势50点",
    "[复生·Ⅲ]：解除无法回血效果，并恢复一定生命值（恢复数值等于效果来源精灵的100%生命值上限）",
    "[恒灭之境]：每次获得通灵之魂前，减少1点通灵之魂",
])


# ---- 构造工具 ----

def longji(handlers=None, **extra):
    """本体 6362：默认挂装配侧会写的 handler:6362；handlers=[] 时是「实施前」的对照组。"""
    return make_unit(0, 1, 0, hp=10 ** 7, race_id=6362, base_race_id=6362,
                     handlers=["handler:6362"] if handlers is None else handlers, **extra)


def battle(handler=True, layer=0, seed_soul=None):
    """6362（0:1）+ 队友（0:2）+ 敌人（1:3）；克制关掉，只留本机制的影响。"""
    owner = longji(handlers=None if handler else [])
    ally = make_unit(0, 2, 1, hp=10 ** 7)
    enemy = make_unit(1, 3, 0, hp=10 ** 9)
    engine = Engine(make_input([owner, ally, enemy], rules={"restraint": "off"}), {})
    engine.begin()
    if layer:
        engine.resources[0][HENGMIE] = {"value": layer, "max": None}
    if seed_soul is not None:
        # 重放的播种口径（replay.py）：直接把战报 cp 写进资源，不经 change_resource
        engine.resources[0][SOUL] = {"value": seed_soul, "max": None}
        engine.psychic_souls_from_report = {0}
    return engine


def soul(engine, team=0):
    return engine.resources.get(team, {}).get(SOUL, {}).get("value", 0)


def act(engine, uid="0:1", kind="ultimate", target="1:3"):
    unit = engine.units[uid]
    return engine.execute(unit, kind, unit.spec["skills"][kind], targets=[target],
                          judgments=[dict(NO_CRIT)])


def soul_events(engine):
    return [event for event in engine.log
            if event.get("type") == "阵营资源" and event.get("resource") == SOUL]


# ---- 1. 开战资源口径 ----

def test_battle_start_does_not_grant_hengmie_layer():
    """开战**不**发放[恒灭之境]：层数由英雄技 306362 插件按「每大回合第 3 次超杀」发放。

    理由（证据见 docs/research/2026-11-05-6362收魂-实现.md §2）：regen 口径下插件把层 1/2 放在
    f21-e13 的记录 #13/#47、f21-e14-e15 的 #17/#63，与战报玩家层 220458 的显示记录逐条相同；
    处理器再发 1 层会重复并把减免提前到第 1 条记录之前（战报 #8/#10 的 +3/+3 都是原值）。
    """
    engine = battle()
    assert soul(engine) == 0
    assert engine.resources[0].get(HENGMIE) is None
    assert engine.resources[1].get(HENGMIE) is None
    # 减免能力本身在引擎里（不重复实现）
    assert SOUL_GAIN_REDUCERS == (HENGMIE,)


# ---- 2. 超杀 +2 ----

def test_ultimate_after_action_grants_two_soul_to_own_team():
    """超杀「并获得2点通灵之魂」：6362 自己超杀后己阵 +2，来源是本处理器。"""
    engine = battle()
    act(engine)
    assert soul(engine, 0) == 2
    events = soul_events(engine)
    assert events and events[-1]["source"] == SOURCE
    assert events[-1]["team"] == 0
    # 同一次超杀只结算一次
    act(engine)
    assert soul(engine, 0) == 4


def test_non_ultimate_action_grants_nothing():
    """非超杀不加：普攻结算后不加魂。"""
    engine = battle()
    act(engine, kind="normal")
    assert soul(engine, 0) == 0
    assert soul_events(engine) == []


def test_other_units_ultimate_grants_nothing():
    """只有持有者自己的超杀加魂：队友与敌阵超杀都不加（敌阵加的是敌阵自己的资源）。"""
    engine = battle()
    act(engine, uid="0:2", target="1:3")
    act(engine, uid="1:3", target="0:2")
    assert soul(engine, 0) == 0
    assert soul(engine, 1) == 0


# ---- 3. 被[恒灭之境]减到 1 ----

def test_layer_reduces_gain_to_one():
    """己阵有 1 层[恒灭之境]：+2 先减 1，实得 +1（引擎 change_resource 的既有减免）。"""
    engine = battle(layer=1)
    act(engine)
    assert soul(engine, 0) == 1
    event = soul_events(engine)[-1]
    assert event["reduced"] == 1
    assert event["reducer"] == HENGMIE
    assert event["before"] == 0 and event["after"] == 1


# ---- 5. 阵亡后不触发 ----

def test_owner_death_stops_the_gain():
    """持有者阵亡后不再触发（注册不带 when_dead）：亡者出手与队友超杀都不再加魂。"""
    engine = battle()
    engine.destroy("1:3", "0:1", 10 ** 9, "测试")       # 打穿 10^7 生命，触发死亡清理
    assert not engine.units["0:1"].alive
    act(engine, uid="0:1")                              # 亡者「出手」：出手结算后不触发
    act(engine, uid="0:2", target="1:3")                # 队友超杀
    assert soul(engine, 0) == 0
    # 注册口径：出手结算后 的 when_dead 为 False（与 6248 的受击侧同一保守口径）
    callbacks = engine.handler_bindings[0].callbacks["出手结算后"]
    assert [(fn.__name__, when_dead) for fn, when_dead in callbacks] == [("on_action_settled", False)]


# ---- 6. 重放播种不二次减免 ----

def test_replay_seeded_souls_are_not_reduced():
    """重放按战报 cp 播种魂数是直接写资源、不经 change_resource ⇒ 不被[恒灭之境]再减一次；
    之后的 +2 获得照常按层数减免。"""
    engine = battle(layer=1, seed_soul=7)
    assert soul(engine, 0) == 7                         # 播种值原样
    act(engine)
    assert soul(engine, 0) == 8                         # 7 + (2 − 1)
    event = soul_events(engine)[-1]
    assert event["before"] == 7 and event["reduced"] == 1


# ---- 7. [复生·Ⅲ] / [时光回溯]（2026-12-02 由「未建模」改为已实现）----

def test_revive_clause_heals_two_lowest_alive_immediately():
    """超杀里的[复生·Ⅲ]：即时治疗己阵存活里生命值最低的 2 位，恢复量 = 来源 100% 生命值上限。

    2026-12-02 真机定标（bi_44723024834 #126：6363 用 206363 给 1:6887 / 1:7115 各 +746222，
    746222 = 6363 当场生命值上限；两人都是**存活**单位 ⇒ 即时回血，不是挂「死亡复生」状态）。
    旧契约断言「[复生·Ⅲ] 不触发 + unsupported 只报一次」已被该样本推翻。
    """
    engine = battle()
    owner, ally = engine.units["0:1"], engine.units["0:2"]
    owner.hp, ally.hp = 1, 2
    act(engine)
    assert owner.hp == owner.max_hp                   # 1 + 来源 max_hp，截到上限
    assert ally.hp == ally.max_hp                     # 2 + 来源 max_hp，截到上限
    assert soul(engine, 0) == 2                       # +2 照常结算
    assert not [item for item in engine.unsupported_list if "复生·Ⅲ" in item["message"]]
    assert engine.unit_counters[("0:1", "超杀复生次数")] == 1


def test_revive_clause_skips_dead_allies_and_caps_at_three():
    """「己阵生命值最低的2位」只取存活单位（#126 两位都是存活，无阵亡样本可区分）；
    「可触发3次」按整场计：第 4 次超杀不再治疗。"""
    engine = battle()
    engine.destroy("1:3", "0:2", 10 ** 9, "测试")
    assert not engine.units["0:2"].alive
    engine.units["0:1"].hp = 1
    for _ in range(4):
        act(engine)
    assert engine.units["0:2"].alive is False          # 阵亡队友不会被选中
    assert engine.unit_counters[("0:1", "超杀复生次数")] == 3   # 上限 3 次
    assert soul(engine, 0) == 8                        # +2 照常结算 4 次


def test_time_trace_round_start_gives_vigour_or_revives():
    """天命 3 [时光回溯]：大回合开始存活 +50 气势；阵亡则按[复生·Ⅲ]复活到自身 100% 生命值上限。

    真机直证 bi_44723024834： #8 R1 开始 130→180；#55 R2 开始已阵亡 → 复活到 746222；
    #106 R3 开始 180→230。整场至多 4 次（「持续4个大回合」）。
    """
    engine = battle()
    owner = engine.units["0:1"]
    before = owner.vigour
    engine.begin_round(2)
    assert owner.vigour == before + 50
    owner.alive = False
    owner.hp = 0
    engine.begin_round(3)
    assert owner.alive is True
    assert owner.hp == owner.max_hp
    assert engine.unit_counters[("0:1", "时光回溯次数")] == 2


# ---- 8. 层数相加、最低减到 0 ----

@pytest.mark.parametrize("layer,gain,expected,reduced", [
    (1, 2, 1, 1),
    (2, 2, 0, 2),
    (3, 2, 0, 2),          # 只减掉这次获得的 2 点，不会把魂减成负数
])
def test_layers_add_up_and_clamp_at_zero(layer, gain, expected, reduced):
    """多层[恒灭之境]的减免相加（层数存在阵营资源里），最低减到 0。"""
    engine = battle()
    engine.resources[0][HENGMIE] = {"value": layer, "max": None}
    engine.change_resource(0, SOUL, gain, "测试")
    assert soul(engine, 0) == expected
    assert soul_events(engine)[-1]["reduced"] == reduced


# ---- 装配侧：未建模/审计/已覆盖 ----

def test_super_clause_stays_unmodeled_and_no_clause_is_claimed_covered():
    """HANDLER_COVERED_CLAUSES 留空：超杀整句（[复生·Ⅲ] 未实现）继续留在未建模清单，
    7 条天命子句进「处理器覆盖未审计」——半句实现不写成已覆盖。"""
    unit = {"uid": "1:3198", "team": 1, "fighter_id": 3198, "race_id": 6362, "base_race_id": 6362,
            "name": "龙枢王者·极", "slot": 4, "panel": None, "relation": None, "plugins": [],
            "tags": [], "initial": None,
            "skills": {"normal": {"id": 106362, "multiplier": 1.0, "clauses": []},
                       "ultimate": {"id": 206362, "multiplier": 2.0, "clauses": [SUPER_CLAUSE]}}}
    audit = []
    result = assemble_unit(unit, LEGEND_926362, (), tuple(load_handlers()), audit_handlers=audit)
    assert unit["handlers"] == ["handler:6362"]
    assert result["handler_race_id"] == 6362
    assert result["handler_covered"] == []
    assert result["clauses"] == ["超杀：%s" % SUPER_CLAUSE]
    # 天命子句一条都没有被 6362 处理器实现：全部留在审计清单里（含 [恒灭之境]）
    assert result["handler_unaudited"] == [
        "免疫初级负面效果，受到的反弹伤害降为0",
        "攻击满气势的目标，不会增加目标气势",
        "免疫气势降低效果，受到的非直接伤害降为0",
        "大回合开始时，触发[时光回溯]（持续4个大回合）",
        "[时光回溯]：触发时，若自身死亡则获得[复生·Ⅲ]，否则获得气势50点",
        "[复生·Ⅲ]：解除无法回血效果，并恢复一定生命值（恢复数值等于效果来源精灵的100%生命值上限）",
        "[恒灭之境]：每次获得通灵之魂前，减少1点通灵之魂",
    ]
    assert result["entries"] == []


def test_handler_is_discovered_for_base_race_and_skins():
    """注册：6362 在注册表里，皮肤经 BASE_RACE_IDS 回退；无关 raceId 不注册。"""
    registry = load_handlers()
    module = registry[6362]
    assert module.RACE_IDS == (6362,)
    assert module.BASE_RACE_IDS == (6362,)
    assert module.TRANSLATE_SKILLS is True
    assert module.HANDLER_COVERED_CLAUSES == ()
    assert handler_for({"race_id": 6362, "base_race_id": 6362}, registry) is module
    assert handler_for({"race_id": 6363, "base_race_id": 6362}, registry) is module
    assert handler_for({"race_id": 9001, "base_race_id": 9001}, registry) is None
    # 装配链：本体与同本体皮肤都写 handler:6362，无关 raceId 不写
    for race_id, base_race_id in ((6362, 6362), (6363, 6362)):
        unit = make_unit(0, 1, 0, race_id=race_id)
        unit["base_race_id"] = base_race_id
        unit["skills"] = {"normal": {"id": 106362, "clauses": []},
                          "ultimate": {"id": 206362, "clauses": []}}
        assemble_unit(unit, "", (), tuple(registry))
        assert unit["handlers"] == ["handler:6362"]
    unrelated = make_unit(0, 1, 0, race_id=9001)
    unrelated["skills"] = {"normal": {"id": 109001, "clauses": []},
                           "ultimate": {"id": 209001, "clauses": []}}
    assemble_unit(unrelated, "", (), tuple(registry))
    assert unrelated["handlers"] == []


def test_skin_uses_the_same_handler():
    """皮肤（race 6363、base 6362）运行时同样在超杀后 +2。"""
    skin = make_unit(0, 1, 0, hp=10 ** 7, race_id=6363, base_race_id=6362, handlers=["handler:6362"])
    ally = make_unit(0, 2, 1, hp=10 ** 7)
    enemy = make_unit(1, 3, 0, hp=10 ** 9)
    engine = Engine(make_input([skin, ally, enemy], rules={"restraint": "off"}), {})
    engine.begin()
    act(engine, kind="ultimate")
    assert soul(engine, 0) == 2


def test_other_races_unaffected():
    """零影响守卫：没有 6362 的阵营，任何超杀都不加魂。"""
    plain = make_unit(0, 1, 0, hp=10 ** 7, race_id=7433)
    other = make_unit(0, 2, 1, hp=10 ** 7, race_id=7560, handlers=["handler:7560"])
    enemy = make_unit(1, 3, 0, hp=10 ** 9)
    engine = Engine(make_input([plain, other, enemy], rules={"restraint": "off"}), {})
    engine.begin()
    act(engine, kind="ultimate")
    act(engine, uid="0:2", target="1:3")
    assert soul(engine, 0) == 0
    assert soul(engine, 1) == 0
