# -*- coding: utf-8 -*-
"""t24：多目标不回退选隐身（保留）+ t33：储备转换计入每完整回合 4 次「获得」额度（回退 t24 修正②）。

两处都在 2026-11-04 第二批试用 + t20 只读审计里定位：

- 隐身：多目标证据是 `r7-b4-pair-1/2` #8（诺亚 0:3342 用 207266「攻击 2 位」，`trl` = [白板同队惰性条目、6782 命中]，
  没有回退选隐身 6658）；全员隐身的合法回退看 `r7-b4-solo-1/2` #6（同样 207266，敌方只剩 6658 时照常命中）。
  `r7-b4b-pair-1/2` #8 的 216645 是**单体**技能，只作单体对照（命中可见的 1:3261，6658 未成为目标）。
  引擎原来 `rules/target._visible_or_all` 的 `visible or enemies` 在每个目标位都回退，会多打一下隐身。
- 连携（t33 按官方原文定案）：官方 EntryConfigXML【连携】「在己阵精灵出手后，立刻出手1次（1个完整回合内
  全阵精灵**最多合计获得 4 次**[连携]）」、【连携储备】「下1次出手后，**获得[连携]**；拥有者死亡后会失效」⇒
  储备转换也是一次「获得」，与直接授予**共用**同一份 4 次额度（t24 的「储备不占额度 + 总量保护」口径已回退）；
  储备转换本身仍由「消耗 1 份储备才发 1 次」定界；额度已满时转换＝消耗[连携储备] + **延后获得**（`待发连携` 留身上，下一完整回合 `combo_used` 清零后可被认领，不会丢失）。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.rules import target as target_rules
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

HIDDEN = "隐身"


def make_engine(units):
    engine = Engine(make_input(units), {}, handlers={})
    engine.begin()
    return engine


def add(engine, uid, name, **kwargs):
    engine.add_status(uid, Status(name, "测试", **kwargs), "测试")


def skill(**extra):
    data = {"id": 9001, "multiplier": 1.0, "segments": 1}
    data.update(extra)
    return data


def actor_and_two(engine=None):
    """攻击者 0:1（slot 0）；敌阵 1:2（slot 3，同横排更近）、1:3（slot 4）。"""
    return [make_unit(0, 1, 0), make_unit(1, 2, 3), make_unit(1, 3, 4)]


# ---------------------------------------------------------------- 多目标：1 可见 + 1 隐身


def test_multi_target_skips_hidden_when_a_visible_enemy_exists():
    engine = make_engine(actor_and_two())
    add(engine, "1:3", HIDDEN)
    picked = engine.pick_targets(engine.units["0:1"], skill(), 2)
    assert picked == ["1:2"]                      # 只打可见的那位，不再补隐身


def test_multi_target_never_picks_hidden_even_after_visible_is_excluded():
    engine = make_engine(actor_and_two())
    add(engine, "1:3", HIDDEN)
    owner = engine.units["0:1"]
    assert engine.pick_target(owner, skill(), exclude=("1:2",), allow_hidden_fallback=False) is None
    assert engine.pick_targets(owner, skill(), 2) == ["1:2"]


# ---------------------------------------------------------------- 多目标：开选前全员隐身仍可命中


def test_multi_target_all_hidden_still_hits_hidden_units():
    engine = make_engine(actor_and_two())
    add(engine, "1:2", HIDDEN)
    add(engine, "1:3", HIDDEN)
    picked = engine.pick_targets(engine.units["0:1"], skill(), 2)
    assert picked == ["1:2", "1:3"]               # solo/全员隐身：旧口径，仍能命中隐身


def test_single_hidden_enemy_solo_still_targetable():
    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 3)])
    add(engine, "1:2", HIDDEN)
    owner = engine.units["0:1"]
    assert engine.pick_targets(owner, skill(), 1) == ["1:2"]
    assert engine.pick_target(owner, skill()) == "1:2"


# ---------------------------------------------------------------- 向后兼容：单目标默认不变


def test_single_target_default_still_falls_back_to_hidden():
    engine = make_engine(actor_and_two())
    add(engine, "1:3", HIDDEN)
    owner = engine.units["0:1"]
    # 默认 allow_hidden_fallback=True：可见的 1:2 被排除后退回选隐身（旧行为，单目标路径不变）
    assert engine.pick_target(owner, skill(), True, ("1:2",)) == "1:3"


def test_pick_target_signature_backward_compatible():
    engine = make_engine(actor_and_two())
    owner = engine.units["0:1"]
    old_style = engine.pick_target(owner, skill(), True, ())
    assert old_style == "1:2"
    assert engine.pick_target(owner, skill(), report=True, exclude=()) == old_style


# ---------------------------------------------------------------- rules/target 直接调用默认不变


def test_pick_with_status_direct_call_default_unchanged():
    enemies = [("1:2", 3), ("1:3", 4)]
    # 全员隐身时默认（allow_hidden_fallback=True）退回全部候选，按格子距离选 1:2
    assert target_rules.pick_with_status(0, enemies, set(), {"1:2", "1:3"}) == "1:2"
    # 传 False：不再回退
    assert target_rules.pick_with_status(0, enemies, set(), {"1:2", "1:3"},
                                         allow_hidden_fallback=False) is None
    # 还有可见单位时两种口径一致
    assert target_rules.pick_with_status(0, enemies, set(), {"1:2"},
                                         allow_hidden_fallback=False) == "1:3"


def test_pick_by_rule_direct_call_default_unchanged():
    enemies = [("1:2", 3), ("1:3", 4)]
    power = {"1:2": 1000, "1:3": 2000}
    health = {"1:2": 500, "1:3": 400}
    rule = {"kind": "生命值最少"}
    # 默认：可见为空时退回全部候选（选生命最少的隐身 1:3）
    assert target_rules.pick_by_rule(rule, 0, enemies, {}, {"1:2", "1:3"}, power, set(),
                                     health=health) == "1:3"
    # 传 False：返回 None，不回退
    assert target_rules.pick_by_rule(rule, 0, enemies, {}, {"1:2", "1:3"}, power, set(),
                                     health=health, allow_hidden_fallback=False) is None
    # 有可见单位时两种口径一致
    assert target_rules.pick_by_rule(rule, 0, enemies, {}, {"1:3"}, power, set(),
                                     health=health, allow_hidden_fallback=False) == "1:2"


# ---------------------------------------------------------------- 连携：储备转换**也占**那 4 次「获得」额度
#
# 官方 EntryConfigXML（cache/play/battleconfig/battleconfig~2026103059541472.swf）：
# 【连携】「在己阵精灵出手后，立刻出手1次（1个完整回合内全阵精灵最多合计获得4次[连携]）」、
# 【连携储备】「下1次出手后，获得[连携]；拥有者死亡后会失效」——上限数的是「获得」，
# 储备转换是一次「获得[连携]」，所以它与直接授予共用同一份 4 次额度（t33 按官方原文回退 t24）。


def _combo_engine(team_size=5):
    units = [make_unit(0, 1, 0)]
    units += [make_unit(0, 100 + index, index + 1) for index in range(team_size - 1)]
    units.append(make_unit(1, 9, 0, hp=10 ** 7))
    return make_engine(units)


def _run_normal(engine, uid="0:1"):
    engine.execute(engine.units[uid], "normal", engine.units[uid].spec["skills"]["normal"])


def test_reserve_conversion_uses_the_grant_quota():
    """翻转 t24 的「储备不占额度」：4 次已用完时，储备转换这条**会被拦下**。"""
    engine = _combo_engine()
    engine.combo_used[0] = 4
    add(engine, "0:1", "连携储备", charges=1)
    _run_normal(engine)
    assert engine.pending_extra == []                     # 不再入队
    assert engine.combo_used[0] == 4                      # 额度没被撑大
    assert not engine.statuses.has("0:1", "连携储备")      # 储备仍照原文被消耗
    assert engine.statuses.has("0:1", "待发连携")          # 但那条[连携]被额度拦下、留在身上
    assert any("连携已达 4 次" in (event.get("note") or "") for event in engine.log)


def test_direct_grants_still_cap_at_four():
    engine = _combo_engine()
    for uid in ("0:1", "0:100", "0:101", "0:102", "0:103"):
        add(engine, uid, "待发连携")
    engine._trigger_links(engine.units["0:1"])
    assert len(engine.pending_extra) == 4                 # 第 5 个被拦
    assert engine.combo_used[0] == 4
    assert any("连携已达 4 次" in (event.get("note") or "") for event in engine.log)


def test_three_direct_plus_one_reserve_reaches_four():
    """3 直接授予 + 1 储备转换 = 4 次：允许；再来第 5 次（另一人的待发连携）被拦。"""
    engine = _combo_engine()
    engine.combo_used[0] = 3
    add(engine, "0:1", "连携储备", charges=1)
    _run_normal(engine)
    assert engine.pending_extra == [("0:1", "连携")]       # 第 4 次照常发出
    assert engine.combo_used[0] == 4
    add(engine, "0:102", "待发连携")                       # 第 5 次
    engine._trigger_links(engine.units["0:1"])
    assert engine.pending_extra == [("0:1", "连携")]       # 没有新增
    assert engine.combo_used[0] == 4


def test_reserve_after_four_direct_grants_is_blocked():
    """4 个直接授予之后再来一次储备转换：被 4 次上限拦下。"""
    engine = _combo_engine()
    for uid in ("0:100", "0:101", "0:102", "0:103"):
        add(engine, uid, "待发连携")
    engine._trigger_links(engine.units["0:1"])            # 先用满 4 次额度
    assert len(engine.pending_extra) == 4
    assert engine.combo_used[0] == 4
    add(engine, "0:1", "连携储备", charges=1)
    _run_normal(engine)                                   # 储备照原文被消耗，但这条[连携]被额度拦下
    assert len([item for item in engine.pending_extra if item[1] == "连携"]) == 4
    assert engine.combo_used[0] == 4
    assert not engine.statuses.has("0:1", "连携储备")
    assert engine.statuses.has("0:1", "待发连携")


def test_reserve_conversion_is_bounded_by_charges():
    engine = _combo_engine()
    add(engine, "0:1", "连携储备", charges=1)
    owner = engine.units["0:1"]
    engine.execute(owner, "normal", owner.spec["skills"]["normal"])
    assert engine.pending_extra == [("0:1", "连携")]       # 1 份储备只发 1 次
    engine.pending_extra = []
    engine.execute(owner, "normal", owner.spec["skills"]["normal"])
    assert engine.pending_extra == []                      # 没有第二份储备，不再发
    assert not engine.statuses.has("0:1", "连携储备")


# ------------------------------------------------- 连携在异灵随从之前（阶段一修复 1）
# 真机 67 场 PVP 战报全扫：7532 超杀后共 25 次「本体连携 + 异灵随从」同现，
# 25/25 都是本体连携在先、异灵随从在后（如 bi_44722972598：2188 用 207721 后连携 206877 再异灵 207382）。

def test_link_precedes_pending_alien_follow():
    engine = _combo_engine()
    add(engine, "0:1", "待发连携")
    engine.grant_extra_action("0:100", "随从超杀", "测试")
    engine._trigger_links(engine.units["0:1"])
    kinds = [kind for _uid, kind in engine.pending_extra]
    assert kinds[0] == "连携"
    assert any("随从超杀" in kind for kind in kinds[1:])

def test_links_keep_relative_order_when_inserted():
    engine = _combo_engine()
    engine.grant_extra_action("0:100", "随从超杀", "测试")
    add(engine, "0:101", "待发连携")
    add(engine, "0:102", "待发连携")
    engine._trigger_links(engine.units["0:1"])
    assert engine.pending_extra[0] == ("0:101", "连携")
    assert engine.pending_extra[1] == ("0:102", "连携")
