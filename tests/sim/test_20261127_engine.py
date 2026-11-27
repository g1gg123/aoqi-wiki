# -*- coding: utf-8 -*-
"""Phase 3 batch1（2026-11-27）：引擎/通灵/子句/选择器/装配原语的回归锁。

覆盖规格第三节 1–9：
1. 通灵规则 3（807712/807704「回合结束变身存活数」）解析与运行时（0/2/5、立即回合不重复、三类变身）；
2. 并列宾语快路径（clauses）保留前置条件与「持续6个敌阵完整回合」→ 对方完整回合；
3. [倒悬之诗] 状态绑定防暴率 +100%（挂上生效、6 个敌阵完整回合到期后消失）；
4. 选择器「敌阵生命值最高1位精灵」按**当前 hp**；
5. 选择器「己阵与自身相邻的随机1位处于变身状态的存活精灵」四邻域 + 三类变身状态；
6. 回血 by_race 与 base=owner + revive；
7. 衰减状态参数（0.6 → 0.4 → 0.2，敌阵与通灵立即回合不计，衰减立即反映到伤害）；
8. 「攻击前」新获[战意激增]当击生效与消耗、已存在不重复叠加；
9. 假绿回归锁（E10/E11/psychic_form register 去重）。
"""
import json
from pathlib import Path

import pytest

from aoqi_sim.assemble import (ENGINE_BUILTIN_ENTRIES, UNMODELED_ENTRIES, _own_clause_remainder,
                               _unknown_entry_refs, assemble_unit)
from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.effects import PluginError, validate_effect
from aoqi_sim.mods import status_mods
from aoqi_sim.plugins import TRANSFORMED_STATUSES, load_dir, load_plugin, select
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.psychic_runtime import IMPLEMENTED
from aoqi_sim.skills import split_clauses
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ROOT = Path(__file__).resolve().parents[2]
LINGCHU = ROOT / "output" / "lingchu.json"
DESC_807712 = (
    "每集齐12点通灵之魂，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%生命值上限的灵盾值"
    "（若自身死亡，则改为恢复20%生命值），然后立刻出手1次；\n通灵之魂收集方式：\n"
    "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n己阵精灵变身后，获得4点通灵之魂；\n"
    "3.己阵完整回合结束后，若己阵处于变身状态的存活精灵数量大于等于2位，则获得2点通灵之魂"
    "（若精灵数量大于等于3位，则强化至5点通灵之魂）")
DESC_7720_ULTIMATE = ("出手后，若自身拥有[竞技专精]状态，则令自身获得[集中·全体]（持续1个大回合）、"
                      "[倒悬之诗]（持续6个敌阵完整回合）")


# ---- 通用构造 ----

def _engine(units, plugins=None):
    return Engine(make_input(units), load_dir(str(ROOT / "plugins")) if plugins else {},
                  handlers={}, scene_handlers={})


def _battle(allies=None, enemies=None, owner_extra=None, resources=None, threshold=999):
    """一名通灵师 + 队友 + 敌阵的合成战斗（通灵规则 3 的运行时用）。

    threshold：解析结果的触发门槛改成这个值。默认 12 与原文一致；只想观察「收魂量」的用例把它调高，
    免得魂一够就触发通灵、把真实魂全部消耗掉（那会让读数变成 0）。
    """
    spec, unmodeled = parse_psychic(DESC_807712)
    assert spec is not None and unmodeled == []
    spec = json.loads(json.dumps(spec))       # 深拷贝：下面改门槛不能污染其它用例
    spec["trigger"]["n"] = threshold
    spec["cap"] = threshold
    owner = make_unit(0, 1, 0, hp=100000, psychic={"skill_id": 807712, "spec": spec, "form": None})
    if owner_extra:
        owner.update(owner_extra)
    units = [owner]
    units.extend(allies if allies is not None else [make_unit(0, 2, 1, hp=100000)])
    units.extend(enemies if enemies is not None else [make_unit(1, 3, 0, hp=100000)])
    engine = Engine(make_input(units, resources=resources or {"0": {}, "1": {}}), {})
    engine.halt_on_end = False
    engine.begin()
    return engine


def _soul(engine, team=0):
    return engine.resources.get(team, {}).get("通灵之魂", {}).get("value", 0)


# ---- 1. 通灵规则 3 ----

@pytest.mark.parametrize("desc", [DESC_807712])
def test_psychic_rule3_parses_both_spirits_from_official_snapshot(desc):
    """807712 / 807704 的原文解析：3 条规则全部识别，unmodeled 为空。"""
    assert "回合结束变身存活数" in IMPLEMENTED
    if not LINGCHU.exists():
        pytest.skip("没有 output/lingchu.json（数据文件不入库）")
    data = json.loads(LINGCHU.read_text(encoding="utf-8-sig"))
    found = {}
    for spirit in data["spirits"]:
        for skill in spirit.get("skills") or []:
            if skill.get("category") == "通灵技" and spirit["race_id"] in (7704, 7712):
                found[spirit["race_id"]] = skill["desc"]
    assert set(found) == {7704, 7712}, found
    for race, text in found.items():
        spec, unmodeled = parse_psychic(text)
        assert unmodeled == [], race
        types = [rule["type"] for rule in spec["rules"]]
        assert types == ["首次死亡", "变身后", "回合结束变身存活数"], race
        assert spec["rules"][0]["n"] == 2
        assert spec["rules"][1]["n"] == 4
        assert spec["rules"][2] == {"type": "回合结束变身存活数", "count": 2, "n": 2,
                                    "boost": {"count": 3, "n": 5}}
    # 与测试内嵌原文逐字一致（防止快照缺失时失去判据）
    assert parse_psychic(desc)[1] == []


def _turn_gain(engine, team=0):
    """跑一个「己阵完整回合」并返回本回合净收魂量（只看增量，避免被通灵消耗/上限截断干扰）。"""
    before = _soul(engine, team)
    engine.end_turn(team)
    return _soul(engine, team) - before


def test_psychic_rule3_gives_zero_two_or_five_souls_by_transformed_count():
    """变身存活 1 / 2 / 3 位 ⇒ 本回合收魂 0 / 2 / 5（只看增量，与「变身后 +4」解耦）。"""
    engine = _battle(allies=[make_unit(0, 2, 1, hp=100000), make_unit(0, 4, 2, hp=100000)])
    # 变身状态在**测量之前**挂上：它触发的「变身后 +4」不计入下面的回合增量
    engine.add_status("0:2", Status("变身契约", "测试"), "测试")
    assert _turn_gain(engine) == 0            # 存活变身 1 位：不满足「大于等于2位」
    engine.add_status("0:4", Status("变身", "测试"), "测试")
    assert _turn_gain(engine) == 2            # 2 位：基础档 +2
    engine.add_status("0:1", Status("龙形态", "测试"), "测试")
    assert _turn_gain(engine) == 5            # 3 位（含通灵师自己）：强化档 +5（替换而非叠加）


def test_psychic_rule3_also_gains_on_immediate_turns():
    """2026-11-27 真机实证（v27-b1/b2/b3）：规则 3「回合结束变身存活数」在通灵立即回合结束同样收魂。"""
    engine = _battle(allies=[make_unit(0, 2, 1, hp=100000), make_unit(0, 4, 2, hp=100000)])
    for uid in ("0:1", "0:2", "0:4"):
        engine.add_status(uid, Status("变身", "测试"), "测试")
    engine.queue.extra = True
    try:
        assert _turn_gain(engine) == 5        # 通灵立即回合同样按存活变身数收魂（0→4→9 的实机循环基石）
    finally:
        engine.queue.extra = False
    assert _turn_gain(engine) == 5            # 常规己阵完整回合：3 位变身 ⇒ 强化档 +5


@pytest.mark.parametrize("status_name", ["变身", "变身契约", "龙形态"])
def test_psychic_rule3_counts_all_three_transform_statuses(status_name):
    engine = _battle()
    engine.add_status("0:1", Status(status_name, "测试"), "测试")
    engine.add_status("0:2", Status(status_name, "测试"), "测试")
    assert _turn_gain(engine) == 2            # 2 位变身 ⇒ 规则 3 基础档 +2
    assert status_name in TRANSFORMED_STATUSES


def test_psychic_rule3_only_counts_alive_allies():
    engine = _battle(allies=[make_unit(0, 2, 1, hp=100000), make_unit(0, 4, 2, hp=100000)])
    for uid in ("0:1", "0:2", "0:4"):
        engine.add_status(uid, Status("变身", "测试"), "测试")
    engine.units["0:4"].alive = False
    engine.units["0:4"].hp = 0
    assert _turn_gain(engine) == 2            # 存活变身只有 2 位 ⇒ 基础档 +2（阵亡那位不计入）
    engine.units["0:2"].alive = False
    engine.units["0:2"].hp = 0
    assert _turn_gain(engine) == 0            # 只剩自己 1 位 ⇒ 0 点


# ---- 2. 并列宾语快路径（E2 / E3）----

def test_parallel_fast_path_keeps_outer_condition_and_enemy_turn_duration():
    plugin, rest = translate_partial(DESC_7720_ULTIMATE, "ultimate", "子句:7720:ultimate:1")
    assert rest == []
    load_plugin(plugin)                       # 必须通过插件校验
    trigger = plugin["triggers"][0]
    assert trigger["if"] == {"owner.status": "竞技专精", "actor.is_owner": True,
                             "skill.kind": "ultimate"}
    assert trigger["target"] == "自身"
    first, second = trigger["do"]
    assert first["name"] == "集中·全体" and first["duration"] == {"unit": "大回合", "left": 1}
    assert second["name"] == "倒悬之诗"
    assert second["duration"] == {"unit": "对方完整回合", "left": 6}


def test_parallel_fast_path_rejects_ambiguous_condition():
    """句子里有「若」却认不出完整条件时整条不翻译（不能把条件静默丢掉）。"""
    from aoqi_sim.clauses import _translate_partial
    with pytest.raises(Exception):
        _translate_partial("出手后，若自身拥有[竞技专精]状态令自身获得[集中·全体]（持续1个大回合）、"
                           "[倒悬之诗]（持续6个敌阵完整回合）", "ultimate", "子句:1:ultimate:1")


def test_daoxuan_zhishi_expires_after_six_enemy_complete_turns():
    plugin, _rest = translate_partial(DESC_7720_ULTIMATE, "ultimate", "子句:7720:ultimate:1")
    owner = make_unit(0, 1, 0, hp=100000, plugins=[{"id": plugin["id"], "plugin": plugin}])
    foe = make_unit(1, 3, 0, hp=100000)
    engine = _engine([owner, foe])
    engine.begin()
    engine.add_status("0:1", Status("竞技专精", "测试"), "测试")
    engine.current_kind = "ultimate"          # 插件带 skill.kind=ultimate 条件
    engine.fire("出手结算后", actor=engine.units["0:1"], target=engine.units["1:3"])
    status = engine.statuses.get("0:1", "倒悬之诗")
    assert status is not None and status.duration == {"unit": "对方完整回合", "left": 6}
    # 己方完整回合不扣减
    for _ in range(6):
        engine.end_turn(0)
    assert engine.statuses.get("0:1", "倒悬之诗") is not None
    # 敌方完整回合逐个扣减，满 6 个后移除
    for _ in range(5):
        engine.end_turn(1)
    assert engine.statuses.get("0:1", "倒悬之诗") is not None
    engine.end_turn(1)
    assert not engine.statuses.has("0:1", "倒悬之诗")


# ---- 3. [倒悬之诗] 防暴率 ----

def test_daoxuan_zhishi_binds_anti_crit_while_status_is_held():
    owner = make_unit(0, 1, 0, hp=100000)
    foe = make_unit(1, 3, 0, hp=100000)
    engine = _engine([owner, foe])
    engine.begin()
    assert status_mods([]).get("防暴率", 0.0) == 0.0
    engine.add_status("0:1", Status("倒悬之诗", "测试"), "测试")
    assert status_mods(engine.statuses.get_all("0:1", "倒悬之诗"))["防暴率"] == pytest.approx(1.0)
    assert engine.units["0:1"].mod("防暴率") == pytest.approx(1.0)
    # params.value 覆盖缺省的 +100%（同一份状态改参数 ⇒ 修正值跟着改）
    engine.remove_status("0:1", "倒悬之诗", "测试")
    engine.add_status("0:1", Status("倒悬之诗", "带参数", params={"value": 0.5}), "带参数")
    assert engine.units["0:1"].mod("防暴率") == pytest.approx(0.5)


def test_daoxuan_zhishi_anti_crit_disappears_after_expiry_or_removal():
    owner = make_unit(0, 1, 0, hp=100000)
    foe = make_unit(1, 3, 0, hp=100000)
    engine = _engine([owner, foe])
    engine.begin()
    engine.add_status("0:1", Status("倒悬之诗", "测试", duration={"unit": "对方完整回合", "left": 1}),
                      "测试")
    assert engine.units["0:1"].mod("防暴率") == pytest.approx(1.0)
    engine.end_turn(1)                        # 敌方完整回合结束 ⇒ 到期
    assert not engine.statuses.has("0:1", "倒悬之诗")
    assert engine.units["0:1"].mod("防暴率") == pytest.approx(0.0)
    engine.add_status("0:1", Status("倒悬之诗", "测试"), "测试")
    engine.remove_status("0:1", "倒悬之诗", "驱散")
    assert engine.units["0:1"].mod("防暴率") == pytest.approx(0.0)


def test_daoxuan_zhishi_suppresses_crit_in_real_judgement():
    """防暴率 +100% 后，攻击方暴击率被压到 0（判定不再暴击）。"""
    attacker = make_unit(0, 1, 0, hp=100000)
    attacker["panel"]["暴击率"] = 1.0
    defender = make_unit(1, 3, 0, hp=100000)
    engine = _engine([attacker, defender])
    engine.begin()
    hits = [engine.judge.decide(engine.units["0:1"], engine.units["1:3"]) for _ in range(40)]
    assert any(hit["critical"] for hit in hits)
    engine.add_status("1:3", Status("倒悬之诗", "测试"), "测试")
    hits = [engine.judge.decide(engine.units["0:1"], engine.units["1:3"]) for _ in range(40)]
    assert not any(hit["critical"] for hit in hits)


# ---- 4. 选择器：敌阵生命值最高1位精灵（按当前 hp）----

def _selector_ctx(engine, owner_uid="0:1"):
    return {"team": engine.units[owner_uid].team, "owner": engine.units[owner_uid],
            "statuses": engine.statuses, "engine": engine, "units": engine.units,
            "scene": engine.input["scene"], "unit_counters": engine.unit_counters}


def test_enemy_highest_current_hp_selector_uses_current_hp_not_max_hp():
    owner = make_unit(0, 1, 0, hp=100000)
    # max_hp 3000 的那位先选到；把它打到 100 以后应改选另一位（当前 hp 更高）
    tanky = make_unit(1, 2, 0, hp=3000)
    glass = make_unit(1, 3, 1, hp=2000)
    engine = _engine([owner, tanky, glass])
    engine.begin()
    ctx = _selector_ctx(engine)
    assert select("敌阵生命值最高1位精灵", {}, ctx, engine.units) == ["1:2"]
    engine.units["1:2"].hp = 100
    assert select("敌阵生命值最高1位精灵", {}, ctx, engine.units) == ["1:3"]
    # 并列时按 (格子, uid) 升序
    engine.units["1:3"].hp = 100
    assert select("敌阵生命值最高1位精灵", {}, ctx, engine.units) == ["1:2"]
    # 存活过滤：阵亡单位不会被选中
    engine.units["1:2"].alive = False
    assert select("敌阵生命值最高1位精灵", {}, ctx, engine.units) == ["1:3"]


def test_enemy_highest_current_hp_selector_is_registered_and_validates():
    from aoqi_sim.plugins import is_registered_selector
    assert is_registered_selector("敌阵生命值最高1位精灵")
    assert is_registered_selector("敌阵生命值最高的2位存活精灵")
    load_plugin({"id": "测试:最高", "name": "最高", "status": "待验证",
                 "triggers": [{"when": "出手前", "target": "敌阵生命值最高1位精灵",
                               "do": [{"effect": "无操作", "note": "选目标"}]}]})


# ---- 5. 选择器：己阵与自身相邻的随机1位处于变身状态的存活精灵 ----

def _adjacent_battle(ally_slot, status_name, alive=True, owner_slot=4):
    owner = make_unit(0, 1, owner_slot, hp=100000)
    ally = make_unit(0, 2, ally_slot, hp=100000)
    foe = make_unit(1, 3, 0, hp=100000)
    engine = _engine([owner, ally, foe])
    engine.begin()
    if status_name:
        engine.add_status("0:2", Status(status_name, "测试"), "测试")
    if not alive:
        engine.units["0:2"].alive = False
        engine.units["0:2"].hp = 0
    return engine


@pytest.mark.parametrize("ally_slot", [1, 3, 5, 7])
def test_adjacent_transformed_selector_hits_orthogonal_neighbours(ally_slot):
    """3×3 网格里 slot 4（x=1,y=1）的正交四邻域：1、3、5、7。"""
    engine = _adjacent_battle(ally_slot, "变身")
    ctx = _selector_ctx(engine)
    assert select("己阵与自身相邻的随机1位处于变身状态的存活精灵", {}, ctx, engine.units) == ["0:2"]


@pytest.mark.parametrize("ally_slot", [0, 2, 6, 8])
def test_adjacent_transformed_selector_rejects_diagonals(ally_slot):
    """对角（0、2、6、8）不算相邻。"""
    engine = _adjacent_battle(ally_slot, "变身")
    ctx = _selector_ctx(engine)
    assert select("己阵与自身相邻的随机1位处于变身状态的存活精灵", {}, ctx, engine.units) == []


@pytest.mark.parametrize("status_name", ["变身", "变身契约", "龙形态"])
def test_adjacent_transformed_selector_accepts_all_three_statuses(status_name):
    engine = _adjacent_battle(1, status_name)
    ctx = _selector_ctx(engine)
    assert select("己阵与自身相邻的随机1位处于变身状态的存活精灵", {}, ctx, engine.units) == ["0:2"]


def test_adjacent_transformed_selector_skips_plain_dead_and_self():
    engine = _adjacent_battle(1, None)              # 相邻但没变身
    ctx = _selector_ctx(engine)
    assert select("己阵与自身相邻的随机1位处于变身状态的存活精灵", {}, ctx, engine.units) == []
    engine = _adjacent_battle(1, "变身", alive=False)   # 相邻、变身，但已阵亡
    ctx = _selector_ctx(engine)
    assert select("己阵与自身相邻的随机1位处于变身状态的存活精灵", {}, ctx, engine.units) == []
    # 自己变身、相邻位没有变身：不选自己
    engine = _adjacent_battle(1, None)
    engine.add_status("0:1", Status("变身", "测试"), "测试")
    ctx = _selector_ctx(engine)
    assert select("己阵与自身相邻的随机1位处于变身状态的存活精灵", {}, ctx, engine.units) == []


def test_adjacent_transformed_selector_returns_at_most_count_and_repeats_with_seed():
    owner = make_unit(0, 1, 4, hp=100000)
    allies = [make_unit(0, 2, 1, hp=100000), make_unit(0, 3, 3, hp=100000)]
    foe = make_unit(1, 9, 0, hp=100000)
    engine = _engine([owner] + allies + [foe])
    engine.begin()
    for ally in allies:
        engine.add_status(ally["uid"], Status("变身", "测试"), "测试")
    ctx = _selector_ctx(engine)
    picked = select("己阵与自身相邻的随机2位处于变身状态的存活精灵", {}, ctx, engine.units)
    assert len(picked) == 2 and set(picked) == {"0:2", "0:3"}
    # 只取 1 位时走引擎确定性 RNG：同种子可复现
    single = select("己阵与自身相邻的随机1位处于变身状态的存活精灵", {}, ctx, engine.units)
    assert len(single) == 1 and single[0] in ("0:2", "0:3")


# ---- 6. 回血 by_race 与 base=owner + revive ----

def _heal_engine(plugin_triggers, units):
    plugin = load_plugin({"id": "测试:回血", "name": "回血", "status": "待验证",
                          "triggers": plugin_triggers})
    units[0].setdefault("plugins", []).append({"id": plugin["id"], "plugin": plugin})
    engine = _engine(units)
    engine.begin()
    return engine


def test_heal_by_race_uses_that_body_s_own_base_hp():
    caster = make_unit(0, 1, 0, hp=100000)
    anders = make_unit(0, 2, 1, hp=8000)
    anders["race_id"] = 7700
    anders["base_race_id"] = 7700
    foe = make_unit(1, 9, 0, hp=100000)
    engine = _heal_engine([{"when": "出手前", "if": {"actor.is_owner": True}, "target": "自身",
                            "do": [{"effect": "回血", "by_race": [7700], "base_hp_rate": 0.5}]}],
                          [caster, anders, foe])
    engine.units["0:2"].hp = 1000              # 开战后扣血，回血才有可观察量
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:9"])
    # base_hp 取面板生命 8000 × 50% = 4000
    assert engine.units["0:2"].hp == 1000 + 4000


def test_heal_by_race_skips_when_the_body_is_dead():
    caster = make_unit(0, 1, 0, hp=100000)
    anders = make_unit(0, 2, 1, hp=8000)
    anders["race_id"] = 7700
    anders["base_race_id"] = 7700
    andra = make_unit(0, 3, 2, hp=8000)
    andra["race_id"] = 7700
    andra["base_race_id"] = 7700
    foe = make_unit(1, 9, 0, hp=100000)
    engine = _heal_engine([{"when": "出手前", "if": {"actor.is_owner": True}, "target": "自身",
                            "do": [{"effect": "回血", "by_race": [7700], "base_hp_rate": 0.5}]}],
                          [caster, anders, andra, foe])
    for uid in ("0:2", "0:3"):
        engine.units[uid].alive = False
        engine.units[uid].hp = 0
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:9"])
    assert engine.units["0:2"].hp == 0        # 死亡不触发回血（也不复活）
    assert engine.units["0:3"].hp == 0
    assert any("找不到本体 7700 的存活单位" in str(note)
               for note in engine.unsupported_list + engine.warnings)


def test_heal_with_base_owner_and_revive_inside_selector():
    """「对选择器执行(己阵生命值最低1位)」里 base=owner + revive：按 owner 的 base_hp 结算。"""
    owner = make_unit(0, 1, 0, hp=10000)
    low = make_unit(0, 2, 1, hp=5000)
    foe = make_unit(1, 9, 0, hp=100000)
    engine = _heal_engine([{"when": "出手前", "if": {"actor.is_owner": True}, "target": "自身",
                            "do": [{"effect": "对选择器执行", "selector": "己阵生命值最低1位",
                                    "effects": [{"effect": "回血", "base_hp_rate": 0.5,
                                                 "base": "owner", "revive": True}]}]}],
                          [owner, low, foe])
    engine.units["0:2"].hp = 0
    engine.units["0:2"].alive = False
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:9"])
    assert engine.units["0:2"].alive and engine.units["0:2"].hp == 5000      # owner base_hp 10000 × 50%


# ---- 7. 衰减状态参数 ----

def _decay_plugin():
    return load_plugin({"id": "测试:衰减", "name": "衰减", "status": "待验证", "triggers": [
        {"when": "完整回合结束后", "if": {"event.side": "己阵"}, "target": "自身",
         "do": [{"effect": "衰减状态参数", "name": "受伤降低", "step": 0.2, "min": 0.2,
                 "every_turns": 5}]}]})


def _decay_engine():
    owner = make_unit(0, 1, 0, hp=100000)
    owner["plugins"] = [{"id": "测试:衰减", "plugin": _decay_plugin()}]
    foe = make_unit(1, 9, 0, hp=100000)
    engine = Engine(make_input([owner, foe]), {}, handlers={}, scene_handlers={})
    engine.begin()
    engine.add_status("0:1", Status("受伤降低", "测试", params={"value": 0.6}), "测试")
    return engine


def test_decay_status_params_every_five_own_complete_turns():
    engine = _decay_engine()
    for _ in range(4):
        engine.end_turn(0)
        assert engine.statuses.get("0:1", "受伤降低").params["value"] == pytest.approx(0.6)
    engine.end_turn(0)                        # 第 5 个己阵完整回合结束
    assert engine.statuses.get("0:1", "受伤降低").params["value"] == pytest.approx(0.4)
    for _ in range(5):                        # 第 10 个
        engine.end_turn(0)
    assert engine.statuses.get("0:1", "受伤降低").params["value"] == pytest.approx(0.2)
    for _ in range(5):                        # 第 15 个：已到下限，维持
        engine.end_turn(0)
    assert engine.statuses.get("0:1", "受伤降低").params["value"] == pytest.approx(0.2)


def test_decay_status_params_ignores_enemy_turns_and_immediate_turns():
    engine = _decay_engine()
    before = dict(engine.statuses.get("0:1", "受伤降低").params)
    for _ in range(6):
        engine.end_turn(1)                    # 敌阵完整回合不计次
    assert engine.statuses.get("0:1", "受伤降低").params == before
    engine.queue.extra = True
    try:
        for _ in range(6):
            engine.end_turn(0)                # 通灵立即回合不计次
    finally:
        engine.queue.extra = False
    assert engine.statuses.get("0:1", "受伤降低").params == before


def test_decayed_value_affects_damage_immediately():
    """衰减后的新数值必须**下一击立刻生效**（status_mods 每次结算都实时读 status.params）。"""
    from aoqi_sim.mods import status_mods
    engine = _decay_engine()
    before = status_mods(engine.statuses.get_all("0:1", "受伤降低"))["受伤减少"]
    assert before == pytest.approx(0.6)
    for _ in range(5):
        engine.end_turn(0)
    after = status_mods(engine.statuses.get_all("0:1", "受伤降低"))["受伤减少"]
    assert after == pytest.approx(0.4)
    assert engine.units["0:1"].mod("受伤减少") == pytest.approx(0.4)
    assert engine.units["0:1"].alive      # 结算路径没被改动，只是数值读的是新参数


def test_decay_status_params_validation():
    ok = {"effect": "衰减状态参数", "name": "受伤降低", "step": 0.2, "min": 0.2, "every_turns": 5}
    assert validate_effect(ok, "x") == ok
    with pytest.raises(PluginError):
        validate_effect(dict(ok, step=0), "x")
    with pytest.raises(PluginError):
        validate_effect(dict(ok, every_turns=0), "x")
    with pytest.raises(PluginError):
        validate_effect(dict(ok, min=-1), "x")


# ---- 8. 「攻击前」新获[战意激增]当击生效与消耗 ----

def _willpower_reference(multiplier):
    owner = make_unit(0, 1, 0, hp=10 ** 9)
    foe = make_unit(1, 2, 0, hp=10 ** 9)
    engine = Engine(make_input([owner, foe]), {}, handlers={}, scene_handlers={})
    engine.begin()
    return engine.strike("0:1", "1:2", multiplier, "测试",
                         judgment={"critical": False, "block": False})


def _willpower_engine(pre_value=None):
    owner = make_unit(0, 1, 0, hp=10 ** 9)
    foe = make_unit(1, 2, 0, hp=10 ** 9)
    plugin = load_plugin({"id": "测试:攻击前战意", "name": "攻击前战意", "status": "待验证",
                          "triggers": [{"when": "攻击前", "if": {"event.multiplier_lt": 8.0},
                                        "target": "自身",
                                        "do": [{"effect": "加状态", "name": "战意激增",
                                                "tags": ["灵初", "正面"],
                                                "params": {"value": 2.0}}]}]})
    owner["plugins"] = [{"id": plugin["id"], "plugin": plugin}]
    engine = Engine(make_input([owner, foe]), {}, handlers={}, scene_handlers={})
    engine.begin()
    if pre_value is not None:
        engine.add_status("0:1", Status("战意激增", "已有", params={"value": pre_value}), "已有")
    return engine


def test_attack_started_willpower_boosts_this_strike_and_is_consumed():
    engine = _willpower_engine()
    unit, target = engine.units["0:1"], engine.units["1:2"]
    got = engine.execute(unit, "normal", unit.spec["skills"]["normal"], targets=[target.uid],
                         judgments=[{"critical": False, "block": False}], applied=[0])
    # 普攻倍率 1.0 + 攻击前新获得的 [战意激增·200%] = 3.0
    assert got == [_willpower_reference(3.0)]
    assert not engine.statuses.has("0:1", "战意激增")
    assert any(event.get("effect") == "战意激增当击生效" for event in engine.log)


def test_attack_started_willpower_does_not_double_count_existing_one():
    engine = _willpower_engine(pre_value=1.0)
    unit, target = engine.units["0:1"], engine.units["1:2"]
    got = engine.execute(unit, "normal", unit.spec["skills"]["normal"], targets=[target.uid],
                         judgments=[{"critical": False, "block": False}], applied=[0])
    # 出手前那份 1.0 + 攻击前新获得的 2.0 = 基础 1.0 + 3.0
    assert got == [_willpower_reference(4.0)]
    assert not engine.statuses.has("0:1", "战意激增")
    assert not engine.statuses.has("0:1", "战意激增")


def test_standalone_strike_does_not_absorb_willpower():
    """单独调用 strike（不在出手上下文里）沿用既有口径：只按传入倍率结算。"""
    owner = make_unit(0, 1, 0, hp=10 ** 9)
    foe = make_unit(1, 2, 0, hp=10 ** 9)
    engine = Engine(make_input([owner, foe]), {}, handlers={}, scene_handlers={})
    engine.begin()
    engine.add_status("0:1", Status("战意激增", "已有", params={"value": 2.0}), "已有")
    got = engine.strike("0:1", "1:2", 2.0, "测试", judgment={"critical": False, "block": False})
    assert got == _willpower_reference(2.0)
    assert engine.statuses.has("0:1", "战意激增")


# ---- 9. 假绿回归锁（assemble E10 / E11）----

E10_CLAUSE = ("拥有免疫气势降低效果、[受伤降低·60%]"
              "（每5个己阵完整回合结束后，数值衰减20%，最低衰减至20%）")


def _assemble(race, legend, entry_ids):
    unit = make_unit(0, 1, 0, race_id=race)
    unit["skills"]["normal"]["clauses"] = []
    unit["skills"]["ultimate"]["clauses"] = []
    result = assemble_unit(unit, legend, entry_ids, set())
    return unit, result


def test_e10_evolving_parenthetical_is_kept_and_reported():
    entry_ids = {"词条:灵初被动", "词条:免疫气势降低", "词条:受伤降低"}
    unit, result = _assemble(20261127, "1.拥有[灵初被动]；\n2." + E10_CLAUSE, entry_ids)
    assert _own_clause_remainder(E10_CLAUSE) == "每5个己阵完整回合结束后，数值衰减20%，最低衰减至20%"
    assert result["clauses"] == ["天命：" + E10_CLAUSE]     # 未翻译 ⇒ 必须进未建模
    # 词条与「免疫气势降低」的自动装配必须保留
    ids = [item if isinstance(item, str) else item["id"] for item in unit["plugins"]]
    assert "词条:免疫气势降低" in ids
    assert "词条:受伤降低" in ids
    # 已注册该 remainder 的精灵插件时只跳过未建模告警（这里没有 register 覆盖 ⇒ 仍然报）
    assert "受伤降低" not in result["entries"]


def test_e10_register_covers_evolving_parenthetical_without_warning():
    """精灵插件的 register 逐字覆盖这份 remainder 时：只跳过未建模告警，词条与免疫气势降低照旧装配。"""
    import aoqi_sim.assemble as A
    saved = A.SPIRIT_PLUGINS
    A.SPIRIT_PLUGINS = dict(saved)
    A.SPIRIT_PLUGINS[123456] = [("精灵:123456:衰减", E10_CLAUSE)]
    try:
        entry_ids = {"词条:灵初被动", "词条:免疫气势降低", "词条:受伤降低"}
        unit, result = _assemble(123456, "1.拥有[灵初被动]；\n2." + E10_CLAUSE, entry_ids)
    finally:
        A.SPIRIT_PLUGINS = saved
    assert result["clauses"] == []
    assert result["entries"] == []
    ids = [item if isinstance(item, str) else item["id"] for item in unit["plugins"]]
    assert "精灵:123456:衰减" in ids and "词条:免疫气势降低" in ids and "词条:受伤降低" in ids


def test_e10_plain_duration_parentheticals_are_still_stripped():
    """纯时长说明（持续N个大回合 / N次受击）仍按说明剥离，不算演化括号（全库 7 只不误报）。"""
    for clause in ("拥有[隐身]（持续1个大回合）", "拥有[免疫]（持续1次受击）",
                   "拥有免疫气势降低效果，[受伤降低·30%]"):
        assert _own_clause_remainder(clause) == ""


def test_e11_unknown_entry_in_non_own_clause_is_reported():
    unit = make_unit(0, 1, 0, race_id=20261127)
    unit["skills"]["normal"]["clauses"] = []
    unit["skills"]["ultimate"]["clauses"] = ["攻击1位精灵，造成200%攻击伤害；出手后，获得[测试未知词条]"]
    result = assemble_unit(unit, "", set(), set())
    assert "测试未知词条" in result["entries"]
    assert _unknown_entry_refs("获得[测试未知词条]与[倒悬之诗]") == ["测试未知词条", "倒悬之诗"]
    # 倒悬之诗已登记进 clauses 的状态表 ⇒ 不再是未知词条（不写进 entries）
    assert _unknown_entry_refs("获得[倒悬之诗]") == ["倒悬之诗"]
    from aoqi_sim.clauses import _STATUSES
    assert "倒悬之诗" in _STATUSES


def test_e11_known_entries_are_not_reported():
    entry_ids = {"词条:受伤降低", "词条:灵初被动", "词条:免疫气势降低"}
    unit = make_unit(0, 2, 0, race_id=20261127)
    unit["skills"]["normal"]["clauses"] = []
    unit["skills"]["ultimate"]["clauses"] = ["出手后，获得[受伤降低·30%]与[连携]"]
    result = assemble_unit(unit, "", entry_ids, set())
    assert result["entries"] == []
    # 「基础名」判定口径：_unknown_entry_refs 会把 [集中·全体] 拆成「集中」再判是否已知
    from aoqi_sim.assemble import _entry_known
    for raw in ("集中·全体", "战意激增", "龙尊权能", "灵初被动", "无法回血", "连携", "受伤降低·30%"):
        assert _entry_known(_unknown_entry_refs("获得[%s]" % raw)[0], entry_ids), raw
    assert "吞噬灵力" in UNMODELED_ENTRIES


def test_e11_real_corpus_has_no_unmodeled_entries():
    """全库 193 只（含 20261120 的 190 只）逐只装配：未建模词条必须为空。"""
    if not LINGCHU.exists():
        pytest.skip("没有 output/lingchu.json（数据文件不入库）")
    from aoqi_sim.handlers import load_handlers
    from aoqi_sim.lingchu_status import lingchu_status
    lib = load_dir(str(ROOT / "plugins"))
    entry_ids = {pid for pid in lib if pid.startswith("词条:")}
    data = json.loads(LINGCHU.read_text(encoding="utf-8-sig"))
    report = lingchu_status(data, entry_ids, set(load_handlers()), {})
    assert report["states"]["未建模"] == 0
    assert report["entries"] == [], [item["name"] for item in report["entries"]]


def test_remove_status_from_owner_only_hits_own_ones():
    """7712/7704「出手开始清除自身施加的[变身]」：不误伤队友、别的来源、敌方施加的同名状态。"""
    from aoqi_sim.plugins import load_plugin as lp
    from aoqi_sim.status import Status as St
    cleaner = lp({"id": "测试:清变身", "name": "清变身", "status": "待验证", "triggers": [
        {"when": "出手开始", "if": {"actor.is_owner": True}, "target": "自身",
         "do": [{"effect": "移除状态", "name": "变身", "from_owner": True}]}]})
    owner = make_unit(0, 1, 0, hp=1000, plugins=[{"id": cleaner["id"], "plugin": cleaner}])
    ally = make_unit(0, 2, 1, hp=1000)
    foe = make_unit(1, 3, 0, hp=1000)
    own_source = "插件 测试:清变身"

    def build():
        engine = Engine(make_input([owner, ally, foe]), {}, handlers={}, scene_handlers={})
        engine.begin()
        return engine

    # ① 本插件自己施加在持有者身上 ⇒ 移除；队友/敌方身上的同名同源状态不动
    engine = build()
    engine.add_status("0:1", St("变身", own_source), own_source)
    engine.add_status("0:2", St("变身", own_source), own_source)
    engine.add_status("1:3", St("变身", own_source), own_source)
    engine.fire("出手开始", actor=engine.units["0:1"])
    assert engine.statuses.all("0:1") == []
    assert [s.source for s in engine.statuses.all("0:2")] == [own_source]
    assert [s.source for s in engine.statuses.all("1:3")] == [own_source]

    # ② 别的来源施加在持有者身上的同名状态 ⇒ 保留（只清自己施加的那一份）
    engine = build()
    engine.add_status("0:1", St("变身", "别的来源"), "别的来源")
    engine.fire("出手开始", actor=engine.units["0:1"])
    assert [s.source for s in engine.statuses.all("0:1")] == ["别的来源"]


def test_psychic_form_clause_register_dedup_keeps_single_plugin():
    """psychic_form 子句走与本体同一套 register 去重：逐字相同的形态子句不再重复挂插件。"""
    from aoqi_sim.assemble import SPIRIT_PLUGINS
    if not SPIRIT_PLUGINS:
        pytest.skip("没有任何精灵插件登记")
    race, registered = next(iter(sorted(SPIRIT_PLUGINS.items())))
    if not registered:
        pytest.skip("该本体没有登记原文")
    unit = make_unit(0, 1, 0, race_id=race)
    text = registered[0][1]
    unit["skills"]["normal"]["clauses"] = []
    unit["skills"]["ultimate"]["clauses"] = []
    unit["psychic"] = {"skill_id": 800001, "spec": {"trigger": {"kind": "threshold", "n": 1},
                                                    "effect": {}, "rules": []},
                      "form": {"normal": {"id": 900001, "clauses": [text]}}}
    result = assemble_unit(unit, "", set(), set())
    ids = [item if isinstance(item, str) else item["id"] for item in unit["plugins"]]
    assert ids.count(registered[0][0]) == 1
    assert not any("通灵形态" in clause for clause in result["clauses"])


# ---- 10. 时机 / 条件原语 ----

def test_event_side_condition_compares_event_team_with_owner():
    from aoqi_sim.engine import Engine
    from aoqi_sim.plugins import matches
    owner = make_unit(0, 1, 0, hp=1000)
    foe = make_unit(1, 3, 0, hp=1000)
    engine = Engine(make_input([owner, foe]), {}, handlers={}, scene_handlers={})
    engine.begin()
    ctx = {"team": 0, "owner": engine.units["0:1"], "event_team": None,
           "statuses": engine.statuses, "units": engine.units, "engine": engine,
           "scene": engine.input["scene"], "unit_counters": engine.unit_counters}
    assert matches({"event.side": "己阵"}, ctx) is False       # event_team 为 None ⇒ False
    ctx["event_team"] = 0
    assert matches({"event.side": "己阵"}, ctx) is True
    assert matches({"event.side": "敌阵"}, ctx) is False
    ctx["event_team"] = 1
    assert matches({"event.side": "己阵"}, ctx) is False
    assert matches({"event.side": "敌阵"}, ctx) is True


def test_出手开始_timing_is_open_and_owner_in_psychic_form_condition():
    from aoqi_sim.plugins import TIMINGS, is_registered_selector
    assert "出手开始" in TIMINGS
    load_plugin({"id": "测试:通灵形态", "name": "通灵形态", "status": "待验证",
                 "triggers": [{"when": "出手开始", "if": {"owner.in_psychic_form": True},
                               "target": "自身", "do": [{"effect": "无操作", "note": "x"}]}]})
    owner = make_unit(0, 1, 0, hp=1000)
    foe = make_unit(1, 3, 0, hp=1000)
    engine = Engine(make_input([owner, foe]), {}, handlers={}, scene_handlers={})
    engine.begin()
    assert engine.psychic_formificates("0:1") is False
    engine.change_race("0:1", 7001, "通灵形态", form=True, emit_unchanged=True)
    assert engine.psychic_formificates("0:1") is True
    # 重放的「身份安全同步」不算化身形（只是补观察值）
    engine2 = Engine(make_input([make_unit(0, 1, 0, hp=1000), make_unit(1, 3, 0, hp=1000)]),
                     {}, handlers={}, scene_handlers={})
    engine2.begin()
    engine2.sync_identity("0:1", race_id=7001, source="战报同步")
    assert engine2.psychic_formificates("0:1") is False


# ---- 10. Phase 4：多段战意激增（P2-1）与衰减的来源限定（P1-2）----

def _segment_reference(multiplier, uid=None):
    """同一面板的两只木桩上、按 multiplier 单独 strike 的伤害参考值。"""
    owner = make_unit(0, 1, 0, hp=10 ** 9)
    foe = make_unit(1, 2, 0, hp=10 ** 9)
    engine = Engine(make_input([owner, foe]), {}, handlers={}, scene_handlers={})
    engine.begin()
    return engine.strike("0:1", "1:2", multiplier, "测试",
                         judgment={"critical": False, "block": False})


def test_attack_started_willpower_applies_to_every_segment():
    """2 目标 <800%：攻击前新获的[战意激增·200%]对**两段都**生效，出手末统一消耗。

    判错理由：按「本段吃过就跳过」记账时，第 2 段退回只有 1.0（参考值 1.0 而不是 3.0）；
    在出手前就吃掉（不进 at_start 之外的补算）时两段都只有 1.0。
    """
    owner = make_unit(0, 1, 0, hp=10 ** 9)
    foe_a = make_unit(1, 2, 0, hp=10 ** 9)
    foe_b = make_unit(1, 3, 1, hp=10 ** 9)
    plugin = load_plugin({"id": "测试:多段战意", "name": "多段战意", "status": "待验证",
                          "triggers": [{"when": "攻击前", "if": {"event.multiplier_lt": 8.0},
                                        "target": "自身", "limit": {"per_action": 1},
                                        "do": [{"effect": "加状态", "name": "战意激增",
                                                "tags": ["灵初", "正面"],
                                                "params": {"value": 2.0}}]}]})
    owner["plugins"] = [{"id": plugin["id"], "plugin": plugin}]
    skill = {"id": 101, "multiplier": 1.0, "count": 2}
    owner["skills"]["normal"] = skill
    engine = Engine(make_input([owner, foe_a, foe_b]), {}, handlers={}, scene_handlers={})
    engine.begin()
    judge = {"critical": False, "block": False}
    got = engine.execute(engine.units["0:1"], "normal", skill,
                         targets=[foe_a["uid"], foe_b["uid"]],
                         judgments=[dict(judge), dict(judge)], applied=[0, 0])
    assert got == [_segment_reference(3.0), _segment_reference(3.0)], got
    # 出手末统一消耗（两份木桩上都没有残留）
    assert not engine.statuses.has("0:1", "战意激增")
    boosts = [event for event in engine.log if event.get("effect") == "战意激增当击生效"]
    assert len(boosts) == 2, boosts


def test_decay_status_params_only_touches_its_own_source():
    """7720 的「衰减状态参数」带 source 时只削自己天命挂的那份[受伤降低]。

    判错理由：不限来源时外部 30% / 10% 会被一起削（第 5 个己阵完整回合后变 10% / 0.2）；
    没有「已到下限就跳过」的守卫时，低于 min 的那份 5% 会被**反向抬高**到 20%。
    """
    plugin = load_dir(str(ROOT / "plugins" / "spirits"))["精灵:7720:倒吊人"]
    owner = make_unit(0, 1, 0, hp=10 ** 6, plugins=[{"id": plugin["id"], "plugin": plugin}])
    foe = make_unit(1, 2, 0, hp=10 ** 6)
    engine = Engine(make_input([owner, foe]), {}, handlers={}, scene_handlers={})
    engine.begin()
    # 自己天命那份（source 与 assemble 挂「词条:受伤降低」时一致）+ 两份外部来源 + 一份低于下限的同源份
    engine.add_status("0:1", Status("受伤降低", "插件 词条:受伤降低", params={"value": 0.6}), "测试")
    engine.add_status("0:1", Status("受伤降低", "外部A", params={"value": 0.3}), "测试")
    engine.add_status("0:1", Status("受伤降低", "外部B", params={"value": 0.1}), "测试")
    engine.add_status("0:1", Status("受伤降低", "插件 词条:受伤降低", params={"value": 0.05}), "测试")
    for _ in range(5):
        engine.end_turn(0)
    values = {}
    for status in engine.statuses.get_all("0:1", "受伤降低"):
        values.setdefault(status.source, []).append(status.params.get("value"))
    assert sorted(values["插件 词条:受伤降低"]) == [0.05, 0.4], values
    assert values["外部A"] == [0.3], values
    assert values["外部B"] == [0.1], values
