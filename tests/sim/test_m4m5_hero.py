# -*- coding: utf-8 -*-
"""M4·M5 · F20/F21 二十二项英雄技收口轮（20261120 原文）的**行为锁**。

与 tests/sim/test_20261120_hero.py 的分工：

* 那个文件锁插件 JSON 的字面值（hero.text / requires / target / if / 关键数值），**不跑引擎**；
* 本文件跑引擎，锁 2026-11-24 对账（docs/research/2026-11-24-M4M5英雄技-对账与规格.md）登记为
  「本轮修」的四条**行为级缺口**，以及它们的轴纪律：

  - G1 306553 [裂空炎狱]：「若自身同横排所有精灵都存活，则强化至 200%」——旧实现恒 100%；
  - G2 306840 [时渊之力]：「持续3次出手，全阵共享触发次数」——旧实现每人各 3 层；
  - G3 307602 [赤曜烈阳]：「累计 4 位**不同精灵**释放超杀」——旧实现按合计次数；
  - G4 306996 [流光一刹]：累计口径应为「令 N% 攻击伤害**触发免疫**」——旧实现按任意受击累计。

全部离线合成数据（tests/sim/simbuild）＋官方原文（output/lingchu.json，version 20261120092143360），
不读 e2e 夹具、不依赖 tests/e2e_lingchu、不读 cache/ 与抓包。

口径提醒：本文件「锁住行为」不等于「机制已验证」——22 个英雄技插件与相关词条的 status 仍是
「待验证」，本轮真机 0 场；【推定·待验证】的地方是原文没写、只能择一的分支。
"""
import json
import os

import pytest

from aoqi_sim import inputs
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGINS_DIR = os.path.join(ROOT, "plugins")
LINGCHU_PATH = os.path.join(ROOT, "output", "lingchu.json")

# 本轮四个修复点的官方原文锚（逐字，来自 output/lingchu.json）：
# (类型, 键, 必须逐字出现的片段)。306553 的 200% 强化分支写在**词条**里，其余三条写在技能段里。
TEXT_ANCHORS = [
    ("skill", 306553, "站位最前的3位存活神平衡精灵获得1次[裂空炎狱]"),
    ("entry", "裂空炎狱", "（若自身同横排所有精灵都存活，则强化至200%）"),
    ("skill", 306840, "令己阵神攻精灵获得[时渊之力]（持续3次出手，全阵共享触发次数）"),
    ("skill", 307602, "己阵累计4位不同精灵释放超杀后"),
    ("skill", 306996, "每合计令600%攻击伤害触发免疫"),
]

# 合成 raceId → 图鉴记录（只有 job / attributes / heroSkillNo 参与英雄技判定）。
# 数字本身没有含义，与真实 raceId 无关；职业编号见 aoqi_sim/jobs.py（23/33 神平衡、32 神攻、21 神速、
# 24 神盾、29/39 超级英雄）。
RACES = {
    # 306553：授予者 超级英雄+神平衡、属性 23(神火，与 requires 无关)；4 位神平衡队友
    9101: ("29-23", "23", 306553),
    9110: ("23", "23", 0),
    # 306840：授予者 超级英雄+神攻；另有神攻 2 位 + 神速 1 位 + 神盾 1 位（基础职业 3 种）
    9201: ("29-32", "27", 306840),
    9210: ("32", "27", 0),
    9211: ("21", "27", 0),
    9212: ("24", "27", 0),
    # 307602：授予者 超级英雄+神平衡；4 位队友（属性 23/27 = 神火/神无极）
    9301: ("29-23", "23", 307602),
    9310: ("23", "23", 0),
    9311: ("23", "27", 0),
    # 306996：授予者 超级英雄+神攻；2 位神攻 + 1 位神速（属性 26 神灵 / 27 神无极）
    9401: ("29-32", "26", 306996),
    9410: ("32", "26", 0),
    9411: ("21", "27", 0),
    # 敌方木桩（无关属性/职业）
    9501: ("21", "24", 0),
    9502: ("21", "24", 0),
}


@pytest.fixture(scope="module")
def plugins():
    """真实插件库（plugins/ 全量，与 battle_sim_main.py 同源）。"""
    return load_dir(PLUGINS_DIR)


@pytest.fixture(scope="module")
def catalog():
    with open(LINGCHU_PATH, encoding="utf-8") as stream:
        return json.load(stream)


def official_desc(catalog, skill_id):
    """output/lingchu.json 里该技能号的官方 desc（逐字）。"""
    for spirit in catalog.get("spirits") or ():
        for skill in spirit.get("skills") or ():
            if str(skill.get("skill_id")) == str(skill_id):
                return skill.get("desc") or ""
    raise AssertionError("output/lingchu.json 里没有技能 %s" % skill_id)


def _src(skill_id):
    """合成资源：官方技能原文 + 合成图鉴记录（英雄技装配只读 desc / dictionary）。"""
    return {"skills": {str(skill_id): {"desc": official_desc_cached(skill_id),
                                        "name": "技能%d" % skill_id}},
            "dictionary": {str(race): {"groupRaceId": 0, "attributes": element, "job": job,
                                       "heroSkillNo": hero, "orgName": "合成%d" % race}
                           for race, (job, element, hero) in RACES.items()}}


_CATALOG = {}


def official_desc_cached(skill_id):
    if not _CATALOG:
        with open(LINGCHU_PATH, encoding="utf-8") as stream:
            _CATALOG.update(json.load(stream))
    return official_desc(_CATALOG, skill_id)


def hero_unit(team, fid, slot, race, hp=5000000, pa=1000000, ma=900000, power=30000):
    """一只带合成图鉴记录的单位。双攻取不同值（相等时引擎判不出伤害类型、不打伤害）。"""
    unit = make_unit(team, fid, slot, hp=hp, pa=pa, ma=ma, speed=100, start_vigour=0)
    unit["race_id"] = race
    job, element, _hero = RACES[race]
    unit["element"] = element
    unit["job"] = job
    # 极限战斗力：选择器「己阵优先神攻极限战斗力最高1位」按它选人
    unit["power_max"] = power
    return unit


def dummy(team, fid, slot, hp=20000000):
    return hero_unit(team, fid, slot, 9501 if slot % 2 == 0 else 9502, hp=hp,
                     pa=1000, ma=900, power=1000)


def build(skill_id, units, plugins, team=0, soul=(0, 8)):
    """装配英雄技并开战；返回 (engine, 装配摘要)。"""
    src = _src(skill_id)
    warnings = []
    info = inputs._add_hero_skill_effects(skill_id, units, team=team, src=src, warnings=warnings)
    hero = inputs.hero_entry(src, skill_id)
    heroes = {"0": None, "1": None}
    heroes[str(team)] = hero
    scene = {"resources": {str(side): {"通灵之魂": {"value": value, "max": 20}}
                           for side, value in enumerate(soul)}}
    engine = Engine(make_input(units, heroes=heroes, **scene), dict(plugins),
                    handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine, info


def act(engine, uid, kind="normal"):
    """让单位完整出手一次（Engine.execute）。"""
    unit = engine.units[uid]
    engine.execute(unit, kind, unit.spec["skills"][kind])


def destroys(engine):
    """日志里的毁灭伤害（目标, 数值）。"""
    return [(event.get("target"), event.get("value")) for event in engine.log
            if event.get("type") == "伤害" and event.get("damage_type") == "毁灭"]


def kill(engine, uid, by_uid):
    """把单位打到阵亡（定点伤害，按当前生命+灵盾结算）。"""
    unit = engine.units[uid]
    engine.strike(by_uid, uid, 1.0, "行为锁", applied_value=unit.hp + unit.shield + 1)


def soul(engine, team):
    return engine.resources[team]["通灵之魂"]["value"]


def pools(engine, name=None):
    """当前共享池的剩余次数（可按状态名过滤）。"""
    return [pool["remaining"] for pool in engine.shared_status_pools.values()
            if name is None or pool["name"] == name]


# ---------------------------------------------------------------- 原文锚

@pytest.mark.parametrize("kind,key,fragment", TEXT_ANCHORS)
def test_m4m5_official_text_anchor(catalog, kind, key, fragment):
    """修复点的官方原文必须逐字含该片段（原文漂移时先停，不要凭空改实现）。"""
    if kind == "skill":
        text = official_desc(catalog, key)
    else:
        text = ((catalog.get("entries") or {}).get(key) or {}).get("desc") or ""
    assert fragment in text, text


# ---------------------------------------------------------------- G1 · 306553 裂空炎狱

def _rift_flame_party():
    """5 位神平衡（满足 requires）+ 授予者 slot 0；同横轴 x=0 的队友在 slot 3（另一纵深）。"""
    return [hero_unit(0, 1, 0, 9101), hero_unit(0, 2, 1, 9110), hero_unit(0, 3, 2, 9110),
            hero_unit(0, 4, 3, 9110), hero_unit(0, 5, 4, 9110),
            dummy(1, 9, 0), dummy(1, 10, 1)]


def test_g1_rift_flame_200pct_when_same_row_all_alive(plugins):
    """原文「若自身同横排所有精灵都存活，则强化至200%」：同横排全存活 ⇒ 2 × 双攻最大值。

    2,100,000 = 2 × 1,050,000（面板 1,000,000 + 英雄技属性 +50,000）；旧实现在同一构型只有 1,050,000。
    """
    engine, info = build(306553, _rift_flame_party(), plugins)
    assert info["active"] is True, info
    engine.begin_round(1)
    assert engine.has_status("0:1", "裂空炎狱")
    act(engine, "0:1")
    assert destroys(engine) == [("1:9", 2100000)]


def test_g1_rift_flame_100pct_when_same_row_mate_died(plugins):
    """同横轴（x = slot % 3）有一位队友阵亡 ⇒ 退回 100%（1,050,000）。"""
    engine, _info = build(306553, _rift_flame_party(), plugins)
    engine.begin_round(1)
    kill(engine, "0:4", "1:9")                   # 0:4 在 slot 3 = 与授予者同 x
    assert not engine.units["0:4"].alive
    act(engine, "0:1")
    assert destroys(engine) == [("1:9", 1050000)]


def test_g1_rift_flame_axis_is_x_not_depth(plugins):
    """轴纪律：同横排按 x = slot % 3。同纵深（slot 1 = x 1）的队友阵亡不影响 200% 分支。

    B1/B2/B3 待主人裁定前一律按 x 轴；裁定后只改条件实现，不改插件字段。
    """
    engine, _info = build(306553, _rift_flame_party(), plugins)
    engine.begin_round(1)
    kill(engine, "0:2", "1:9")                   # 0:2 在 slot 1 = 与授予者不同 x
    act(engine, "0:1")
    assert destroys(engine) == [("1:9", 2100000)]


# ---------------------------------------------------------------- G2 · 306840 时渊之力

def _time_abyss_party():
    """神攻 3 位（含授予者）+ 神速 1 + 神盾 1 ⇒ 基础职业 3 种，满足 requires。"""
    return [hero_unit(0, 1, 0, 9201), hero_unit(0, 2, 1, 9210), hero_unit(0, 3, 2, 9210),
            hero_unit(0, 4, 3, 9211), hero_unit(0, 5, 4, 9212),
            dummy(1, 9, 0), dummy(1, 10, 1)]


def _time_abyss_three_uses(engine):
    """3 位神攻各出手 1 次，正好用完「全阵共享」的 3 次额度。"""
    for uid in ("0:1", "0:2", "0:3"):
        act(engine, uid)


def test_g2_time_abyss_shares_three_uses_across_team(plugins):
    """原文「持续3次出手，全阵共享触发次数」：3 次额度属于整个阵营，用完时全阵[时渊之力]一起消失。

    旧实现每人各 3 层 ⇒ 3 位神攻共 9 次；本条锁「第 4 次出手不再降魂」。
    """
    engine, info = build(306840, _time_abyss_party(), plugins)
    assert info["active"] is True, info
    engine.begin_round(1)
    assert [uid for uid in sorted(engine.units) if engine.has_status(uid, "时渊之力")] \
        == ["0:1", "0:2", "0:3"]
    assert pools(engine, "时渊之力") == [3]
    assert soul(engine, 1) == 8
    _time_abyss_three_uses(engine)
    assert soul(engine, 1) == 5                  # 每次出手降 1 魂（四档「≥1 目标」档）
    assert pools(engine, "时渊之力") == []        # 池归零后整池移除
    assert not any(engine.has_status(uid, "时渊之力") for uid in ("0:1", "0:2", "0:3"))
    act(engine, "0:1")
    assert soul(engine, 1) == 5                  # 额度用完：第 4 次出手不再降魂


def test_g2_time_abyss_pool_not_consumed_by_incoming_hits(plugins):
    """共享池的扣次单位是「出手」：持有者挨打（受击）不消耗全阵额度。

    旧 shared 池只在「受击」/「受到攻击」时机扣次，直接给 306840 挂 shared 会让神攻精灵
    挨一次打就平白消耗一次全阵额度，因此池记录扣次单位（shared_unit）。
    """
    engine, _info = build(306840, _time_abyss_party(), plugins)
    engine.begin_round(1)
    engine.strike("1:9", "0:1", 1.0, "行为锁", applied_value=0)
    assert pools(engine, "时渊之力") == [3]
    assert engine.has_status("0:1", "时渊之力")
    _time_abyss_three_uses(engine)
    assert soul(engine, 1) == 5


# ---------------------------------------------------------------- G3 · 307602 赤曜烈阳

def _solar_party():
    return [hero_unit(0, 1, 0, 9301), hero_unit(0, 2, 1, 9310), hero_unit(0, 3, 2, 9310),
            hero_unit(0, 4, 3, 9311), hero_unit(0, 5, 4, 9310),
            dummy(1, 9, 0), dummy(1, 10, 1)]


def test_g3_same_actor_four_ultimates_do_not_trigger(plugins):
    """原文「己阵累计 4 位**不同精灵**释放超杀」：同一只连放 4 次超杀不算（旧实现会触发）。"""
    engine, info = build(307602, _solar_party(), plugins)
    assert info["active"] is True, info
    engine.begin_round(1)
    for _ in range(4):
        act(engine, "0:1", "ultimate")
    assert engine.counter("0:1", "己阵超杀次数") == 1
    assert not engine.has_status("0:1", "赤曜烈阳")


def test_g3_four_distinct_actors_trigger(plugins):
    """4 位不同精灵各放 1 次超杀 ⇒ 计数 4、授予者拿到[赤曜烈阳]（持续 4 个己阵完整回合）。"""
    engine, _info = build(307602, _solar_party(), plugins)
    engine.begin_round(1)
    for uid in ("0:1", "0:2", "0:3"):
        act(engine, uid, "ultimate")
    assert engine.counter("0:1", "己阵超杀次数") == 3
    assert not engine.has_status("0:1", "赤曜烈阳")
    act(engine, "0:4", "ultimate")
    assert engine.counter("0:1", "己阵超杀次数") == 4
    assert engine.has_status("0:1", "赤曜烈阳")


# ---------------------------------------------------------------- G4 · 306996 流光一刹

def _light_party():
    """神灵/神无极 ≥4 位；神攻 3 位（授予者 power 30000、0:2 40000、0:3 20000）。"""
    return [hero_unit(0, 1, 0, 9401, power=30000), hero_unit(0, 2, 1, 9410, power=40000),
            hero_unit(0, 3, 2, 9410, power=20000), hero_unit(0, 4, 3, 9411, power=10000),
            dummy(1, 9, 0, hp=50000000), dummy(1, 10, 1, hp=50000000)]


def _give_immune(engine, uid):
    """给单位挂 1 次[免疫]（持续 1 次受击），让下一次命中变成「触发免疫」。"""
    engine.add_status(uid, Status("免疫", "行为锁", charges=1,
                                  duration={"unit": "受击", "left": 1}), "行为锁")


def test_g4_accumulator_only_counts_immune_hits(plugins):
    """原文「每合计令 600% 攻击伤害**触发免疫**」：200% × 3 次免疫命中才达标。

    旧实现挂在「受击后」，任意受击都累计（一次 600% 非免疫命中就会触发）。
    """
    engine, info = build(306996, _light_party(), plugins)
    assert info["active"] is True, info
    assert engine.counter("0:1", "累计受击倍率(免疫)") == 0
    for expected in (200, 400):
        _give_immune(engine, "0:2")
        engine.strike("1:9", "0:2", 2.0, "行为锁", applied_value=1000)
        assert engine.counter("0:1", "累计受击倍率(免疫)") == expected
        assert not engine.has_status("0:1", "免疫")
    _give_immune(engine, "0:2")
    engine.strike("1:9", "0:2", 2.0, "行为锁", applied_value=1000)
    assert engine.counter("0:1", "累计受击倍率(免疫)") == 0        # 达标后扣掉 600
    assert engine.has_status("0:1", "免疫")                        # 「令己阵灵初以世获得[免疫]」
    # 「令己阵极限战斗力最高的 1 位神攻精灵获得 1 次[战意激增·200%]」：0:2 的 power_max 最高
    assert engine.has_status("0:2", "战意激增")
    assert engine.statuses.get("0:2", "战意激增").params == {"value": 2.0}
    assert not engine.has_status("0:1", "战意激增")


def test_g4_non_immune_hit_does_not_accumulate(plugins):
    """未被[免疫]吃掉的 600% 命中不累计（旧实现在同一构型立刻触发）。"""
    engine, _info = build(306996, _light_party(), plugins)
    engine.strike("1:9", "0:2", 6.0, "行为锁", applied_value=1000)
    assert engine.counter("0:1", "累计受击倍率(免疫)") == 0
    assert not engine.has_status("0:1", "免疫")
    assert not any(engine.has_status(uid, "战意激增") for uid in engine.units)
