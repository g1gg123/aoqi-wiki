# -*- coding: utf-8 -*-
"""兰德斯（本体 race6248，皮肤 6250/6252/6254）神运天命 926248 的[潮汐之力]处理器测试。

依据 `docs/research/2026-11-02-兰德斯6248神运天命-实施规格.md` §7 的测试矩阵（T1–T16），
变异实验记录见 `docs/research/2026-11-02-兰德斯6248神运天命-实现.md`。

逐字原文（天命 926248，客户端 SkillConfigSimple9999.as:1523-1526）：
    2.受伤减少60%；
    3.拥有1次[潮汐之力]，每次通灵后获得1次[潮汐之力]；
    [潮汐之力]：己阵精灵受到攻击前，若未处于变身状态，则消耗1点[潮汐之力]变身为无极神虾
    （下1次出手前解除）并获得80万点灵盾值；
"""
import math

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import DEATH_CLEARED_STATUSES, Engine
from aoqi_sim.handlers import handler_for, load_handlers
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

SOURCE = "处理器 兰德斯 race6248"
NO_CRIT = {"critical": False, "block": False, "dodge": False}
SHIELD = 800000
# 通灵技 806248「终海沧澜」的收集方式（客户端 SkillConfigSimple9999.as:1487-1489，逐字）
EFFECT_806248 = ("化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%基础生命值上限的灵盾值"
                 "（若自身死亡，则改为恢复20%基础生命值上限的生命值），然后立刻出手1次")
PSYCHIC_806248 = ("每集齐10点通灵之魂，触发通灵：%s；\n可收集10点通灵之魂，通灵之魂收集方式：\n"
                  "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
                  "2.己阵精灵变身后，获得3点通灵之魂；\n"
                  "3.己阵处于变身状态的精灵，完整出手后获得2点通灵之魂，受到攻击后获得1点通灵之魂"
                  % EFFECT_806248)


# ---- 构造工具 ----

def landes(element="27", handlers=None, hp=10 ** 7, fid=1, slot=0, **extra):
    """本体 6248：默认挂上装配侧会写的 handler:6248；handlers=[] 时是「实施前」的对照组。"""
    return make_unit(0, fid, slot, hp=hp, element=element, race_id=6248, base_race_id=6248,
                     handlers=["handler:6248"] if handlers is None else handlers, **extra)


def battle(ally_element="21", owner_element="27", handler=True, psychic=None):
    """6248（0:1）+ 队友（0:2）+ 敌人（1:3）。克制表关掉，只保留本机制的影响。"""
    owner = landes(element=owner_element, handlers=None if handler else [])
    ally = make_unit(0, 2, 1, hp=10 ** 7, element=ally_element)
    enemy = make_unit(1, 3, 0, hp=10 ** 9, element="22")
    if psychic is not None:
        spec, unmodeled = parse_psychic(psychic)
        assert spec is not None and unmodeled == []
        owner["psychic"] = {"skill_id": 806248, "spec": spec, "form": None}
    engine = Engine(make_input([owner, ally, enemy], rules={"restraint": "off"},
                               resources={"0": {}, "1": {}}), {})
    engine.begin()
    return engine


def strike(engine, target="0:2", actor="1:3", multiplier=1.0):
    """一次命中（固定不暴击、不格挡、不闪避），返回引擎预测的伤害。"""
    return engine.strike(actor, target, multiplier, "测试", judgment=dict(NO_CRIT))


def tide(engine, uid="0:1"):
    return engine.statuses.get(uid, "潮汐之力")


def morph(engine, uid="0:2"):
    return engine.statuses.get(uid, "变身")


def soul(engine, team=0):
    return engine.resources[team].get("通灵之魂", {}).get("value", 0)


def act(engine, uid="0:2", target="1:3"):
    unit = engine.units[uid]
    return engine.execute(unit, "normal", unit.spec["skills"]["normal"], targets=[target],
                          judgments=[dict(NO_CRIT)])


# ---- T1/T2 充能 ----

def test_tide_charge_starts_with_one():
    """T1「拥有1次[潮汐之力]」：开战 1 点。"""
    engine = battle()
    status = tide(engine)
    assert status is not None
    assert status.stacks == 1
    assert status.source == SOURCE


def test_tide_charge_gains_one_per_own_psychic():
    """T2「每次通灵后获得1次[潮汐之力]」：只算持有者自己的通灵，队友/敌阵通灵不加。"""
    engine = battle()
    engine.trigger_psychic(0, "0:1", "测试")
    assert tide(engine).stacks == 2
    engine.trigger_psychic(0, "0:1", "测试")
    assert tide(engine).stacks == 3
    engine.trigger_psychic(0, "0:2", "测试")     # 队友通灵
    engine.trigger_psychic(1, "1:3", "测试")     # 敌阵通灵
    assert tide(engine).stacks == 3


# ---- T3–T7 受击变身 ----

def test_morph_on_hit_consumes_charge_and_applies_shield():
    """T3 己阵精灵受击前：耗 1 点、挂变身为无极神虾（属性 27）、获 80 万灵盾。敌阵目标不触发。"""
    engine = battle()
    ally = engine.units["0:2"]
    dealt = strike(engine)
    assert dealt and dealt > 0
    status = morph(engine)
    assert status is not None
    assert status.source == SOURCE
    assert status.params.get("morph_kind") == "潮汐之力"
    assert status.params.get("origin_element") == "21"
    assert tide(engine) is None                     # 1 → 0，整份移除（不能透支）
    assert ally.shield == SHIELD - dealt
    assert ally.element == "27"                     # 战报 ca=27（神无极）
    # 敌阵单位被命中时不触发
    assert strike(engine, target="1:3", actor="0:2") is not None
    assert morph(engine, "1:3") is None
    assert engine.units["1:3"].shield == 0


def test_owner_itself_can_morph_on_hit():
    """T3 自身受击：6248 也是「己阵精灵」，同样变身吃盾（战报 f21-e13 记录 57 是 4856 形态）。"""
    engine = battle()
    owner = engine.units["0:1"]
    dealt = strike(engine, target="0:1")
    assert dealt and dealt > 0
    assert morph(engine, "0:1") is not None
    assert owner.shield == SHIELD - dealt
    assert owner.element == "27"                    # 本来就是神无极，不产生属性变化
    assert tide(engine) is None


@pytest.mark.parametrize("name,params", [("变身", {"morph_kind": "别的来源"}),
                                         ("变身契约", {}), ("龙形态", {})])
def test_morph_skipped_when_target_already_transformed(name, params):
    """T4「若未处于变身状态」：三类变身状态（变身/变身契约/龙形态）任一在场都不再变身。"""
    engine = battle()
    ally = engine.units["0:2"]
    engine.add_status("0:2", Status(name, "测试", params=params), "测试")
    assert strike(engine) is not None
    assert tide(engine).stacks == 1                 # 没扣充能
    assert ally.shield == 0                         # 没给盾
    assert all(status.source != SOURCE for status in engine.statuses.get_all("0:2", "变身"))


def test_morph_consumes_only_one_charge_per_morph():
    """T5 每次变身恰耗 1 点：变身期间再受击不扣；解除后再扣 1 点；充能耗尽后不再变身。"""
    engine = battle()
    ally = engine.units["0:2"]
    engine.trigger_psychic(0, "0:1", "测试")
    assert tide(engine).stacks == 2
    assert strike(engine) is not None
    assert tide(engine).stacks == 1
    assert strike(engine) is not None               # 变身期间：不扣点
    assert tide(engine).stacks == 1
    engine.remove_status("0:2", "变身", "测试")      # 解除（模拟出手前解除）
    assert strike(engine) is not None
    assert engine.statuses.stacks("0:1", "潮汐之力") == 0   # 恰好用掉最后 1 点
    assert morph(engine, "0:2") is not None
    engine.remove_status("0:2", "变身", "测试")
    shield = ally.shield
    assert strike(engine) is not None               # 充能 0：不再变身、不再加盾
    assert morph(engine, "0:2") is None
    assert ally.shield < shield                     # 只有扣减，没有新的 80 万


def test_no_charge_no_morph():
    """T6 充能为 0 时受击不变身、不给盾。"""
    engine = battle()
    engine.remove_status("0:1", "潮汐之力", "测试")
    assert strike(engine) is not None
    assert morph(engine, "0:2") is None
    assert engine.units["0:2"].shield == 0


def test_shield_absorbs_same_hit():
    """T7 80 万灵盾在本次扣伤之前生效：本次命中的伤害全部由盾吃下，生命不变。"""
    engine = battle()
    ally = engine.units["0:2"]
    hp = ally.hp
    dealt = strike(engine)
    assert dealt and 0 < dealt < SHIELD
    assert ally.hp == hp
    assert ally.shield == SHIELD - dealt


# ---- T8/T9 出手前解除与属性恢复 ----

def test_morph_clears_before_own_action_and_restores_element():
    """T8「（下1次出手前解除）」：出手开始就解除，本次出手按原属性结算，属性回到原值。"""
    engine = battle()
    ally = engine.units["0:2"]
    assert strike(engine) is not None
    assert ally.element == "27" and morph(engine, "0:2") is not None
    act(engine)
    assert morph(engine, "0:2") is None
    assert ally.element == "21"
    log = engine.log
    cleared = next(i for i, e in enumerate(log)
                   if e.get("type") == "状态结束" and e.get("name") == "变身")
    restored = next(i for i, e in enumerate(log)
                    if e.get("type") == "效果" and e.get("effect") == "属性变化"
                    and e.get("from") == "27" and e.get("to") == "21")
    damage = max(i for i, e in enumerate(log) if e.get("type") == "伤害")
    assert cleared < damage and restored < damage   # 解除与恢复都在本次伤害结算之前


def test_morph_clear_ignores_other_sources_morph():
    """T8 只解除本处理器发放的那一份，别处的[变身]不动。"""
    engine = battle()
    engine.add_status("0:2", Status("变身", "别的来源"), "别的来源")
    act(engine)
    assert engine.statuses.has("0:2", "变身")


def test_element_restore_does_not_clobber_external_change():
    """T9 变身期间属性被别的机制改写时不回写（D3），并留一条诊断。"""
    engine = battle()
    ally = engine.units["0:2"]
    assert strike(engine) is not None
    engine.change_element("0:2", "25", "外部机制")
    act(engine)
    assert morph(engine, "0:2") is None             # 本处理器的那份照常解除
    assert ally.element == "25"                     # 别人的改写不覆盖
    assert any("属性" in item["message"] for item in engine.unsupported_list)


# ---- T10 806248 能识别变身状态 ----

def test_morph_status_is_recognized_by_806248_rules():
    """T10 状态名必须是引擎的 `变身`：806248「变身后 +3」「变身状态受击 +1」都要立刻结算。"""
    engine = battle(psychic=PSYCHIC_806248)
    assert strike(engine) is not None
    gains = [event["after"] - event["before"] for event in engine.log
             if event.get("type") == "阵营资源" and event.get("team") == 0
             and event.get("resource") == "通灵之魂"]
    assert gains == [3, 1]                          # 变身后 +3、受到攻击后 +1
    assert soul(engine) == 4
    # 出手开始已解除：本次出手不再算「处于变身状态」，没有 +2
    act(engine)
    assert soul(engine) == 4


# ---- T11 常驻受伤减少 ----

def test_taken_reduction_is_permanent_60pct():
    """T11「2.受伤减少60%」：常驻、只作用于持有者，连续两击与跨大回合都生效。"""
    engine = battle()
    plain = battle(handler=False)
    assert engine.units["0:1"].mod("受伤减少") == pytest.approx(0.6)
    assert plain.units["0:1"].mod("受伤减少") == 0
    first = strike(engine, target="0:1")
    baseline = strike(plain, target="0:1")
    assert first == math.floor(baseline * 0.4)
    engine.begin_round(1)
    engine.end_round()
    engine.begin_round(2)
    assert engine.units["0:1"].mod("受伤减少") == pytest.approx(0.6)
    second = strike(engine, target="0:1")
    baseline2 = strike(plain, target="0:1")
    assert second == math.floor(baseline2 * 0.4)


# ---- P1 免疫初级负面 ----

def test_immunity_blocks_primary_debuff():
    """P1「免疫初级负面效果」：初级+负面、控制两类挂不上；高级负面照常。"""
    engine = battle()
    assert engine.add_status("0:1", Status("合成初级负面", "测试", tags=("初级", "负面")), "测试") == "immune"
    assert engine.add_status("0:1", Status("合成控制", "测试", tags=("控制",)), "测试") == "immune"
    assert not engine.statuses.has("0:1", "合成初级负面")
    assert engine.add_status("0:1", Status("合成高级负面", "测试", tags=("高级", "负面")), "测试") == "added"
    # 只作用于持有者：队友不免疫
    assert engine.add_status("0:2", Status("合成初级负面", "测试", tags=("初级", "负面")), "测试") == "added"


# ---- T13/T14 形态与阵亡边界（U6/U7） ----

def test_psychic_form_keeps_tide_charge():
    """T13（U6 推断）：通灵形态 6249 共用天命 926248，形态期间通灵照发 1 点。"""
    engine = battle()
    engine.units["0:1"].spec["race_id"] = 6249      # 通灵形态：同一单位换形态，base_race_id 仍是 6248
    engine.trigger_psychic(0, "0:1", "测试")
    assert tide(engine).stacks == 2


def test_owner_death_stops_tide():
    """T14（U7 保守口径）：6248 阵亡后不再变身、不再耗点。"""
    engine = battle()
    engine.units["0:1"].alive = False
    engine.units["0:1"].hp = 0
    assert strike(engine) is not None
    assert morph(engine, "0:2") is None
    assert engine.units["0:2"].shield == 0
    assert engine.statuses.stacks("0:1", "潮汐之力") == 1


# ---- D4 阵亡边界：when_dead 注册口径与「持有者阵亡后队友变身清理」 ----
#
# 规格 §3.2 与实现的一处差异：`出手开始` 的解除回调带 `when_dead=True`。它只做清理、不发放任何效果；
# 若跟随「持有者阵亡就跳过」（when_dead=False），队友身上的 `变身` 会永久残留、持续给 806248 送 +2/+1。
# 受击侧仍是 when_dead=False（U7 保守口径：阵亡后不再变身/不再耗点）。
# 场景证据：`tmp/t4_verify/s4_d4.log` / `t10_d4.log` 的 A–D 四段。


def kill(engine, uid="0:1"):
    """把单位直接置为阵亡（只影响存活判定，不经过伤害/死亡清理路径；U7 的边界场景用）。"""
    unit = engine.units[uid]
    unit.alive = False
    unit.hp = 0


def test_action_start_cleanup_runs_after_owner_death():
    """D4（when_dead=True 的必要性）：6248 阵亡后队友身上的潮汐变身仍在 ⇒ 队友下一次「出手开始」
    仍要解除变身并恢复原属性。

    引擎 `fire()` 对已阵亡持有者的回调默认跳过，只有 `when_dead=True` 才执行；少了它，变身会永久残留、
    持续给 806248 送 +2/+1（证据 `tmp/t4_verify/s4_d4.log` 场景 A）。
    """
    engine = battle()
    ally = engine.units["0:2"]
    assert strike(engine) is not None
    assert morph(engine, "0:2") is not None and ally.element == "27"
    kill(engine, "0:1")                              # 持有者阵亡，队友的变身仍在
    assert morph(engine, "0:2") is not None
    act(engine, "0:2")                               # 队友普攻开始 → 清理回调
    assert morph(engine, "0:2") is None              # when_dead=True：回调照常执行
    assert ally.element == "21"                      # 属性恢复为原值
    log = engine.log
    cleared = next(i for i, e in enumerate(log)
                   if e.get("type") == "状态结束" and e.get("unit") == "0:2"
                   and e.get("name") == "变身" and e.get("source") == SOURCE)
    damage = max(i for i, e in enumerate(log) if e.get("type") == "伤害")
    assert cleared < damage                          # 解除发生在队友本次伤害结算之前


def test_hit_after_owner_death_does_not_morph_or_consume():
    """U7 保守口径（受击回调不挂 when_dead）：6248 阵亡后再受击不变身、不耗点、不给盾。

    与 D4 的清理口径相对：阵亡后不再产生新的变身，场上残留的变身只能靠「出手开始」清理
    （证据 `tmp/t4_verify/s4_d4.log` 场景 B）。这里先补 1 点充能，让「不耗点」可观测。
    """
    engine = battle()
    engine.trigger_psychic(0, "0:1", "测试")
    assert tide(engine).stacks == 2
    kill(engine, "0:1")
    assert strike(engine) is not None
    assert morph(engine, "0:2") is None
    assert engine.units["0:2"].shield == 0
    assert tide(engine).stacks == 2                  # 没有扣点


def _known_handler_bindings(engine):
    """读 `engine.handler_bindings` 里 6248 持有者的回调表：{时机: [(回调名, when_dead)]}。

    同一单位将来若挂上别的处理器（各自一个 `HandlerAPI`），这里**合并**它们的回调：
    本测试只关心已知回调在不在、when_dead 位对不对，不关心表里还有谁。
    """
    bound = {}
    for api in engine.handler_bindings:
        if api.owner_uid != "0:1":
            continue
        for timing, items in api.callbacks.items():
            bound.setdefault(timing, []).extend((fn.__name__, when_dead) for fn, when_dead in items)
    return bound


def _assert_known_handler_bindings(engine):
    """只锁已知时机上的已知回调与 when_dead 位；无关的额外回调/时机一律不影响。"""
    bound = _known_handler_bindings(engine)
    expected = {"开战": [("on_start", False)], "通灵": [("on_psychic", True)],
                "受击": [("on_hit", False)], "出手开始": [("on_action_start", True)]}
    for timing, items in expected.items():
        assert timing in bound, "缺少时机 %s 的回调" % timing
        for name, when_dead in items:
            flags = [flag for fn_name, flag in bound[timing] if fn_name == name]
            assert flags == [when_dead], "%s 时机的 %s when_dead 位不是 %r（实际 %r）" % (
                timing, name, when_dead, flags)


def test_handler_registration_when_dead_flags():
    """D4 注册表口径：只锁「已知时机上的已知回调」的名称与 when_dead 位（不再整表相等）。

    整表相等会让「以后新增任何无关回调」都误红（工程债 ④）；这里改成逐项锁定四条已知口径：
    `出手开始`=True（只做清理）、`受击`=False（U7 阵亡后不再变身/耗点）、
    `通灵`=True（通灵师阵亡仍通灵）、`开战`=False；其它时机或同名以外的额外回调不影响本测试。
    「when_dead=True → False」的变异仍会红（apply 侧的行为另有
    `test_action_start_cleanup_runs_after_owner_death` 锁住）。
    """
    _assert_known_handler_bindings(battle())


def _noop_callback(api, ctx):
    """注册表硬化测试用的无关回调（不做任何事）。"""


def test_handler_registration_tolerates_unrelated_callbacks(monkeypatch):
    """工程债 ④ 的反向锁：新增无关回调（同占已知时机 / 新时机）时旧整表相等会误红，现在必须绿。

    用 `monkeypatch` 在 `race_6248.register` 外面再挂两个无关回调——不碰产品代码；
    同时断言注入确实生效（否则这条测试就是空跑）。
    """
    from aoqi_sim.handlers import race_6248

    original = race_6248.register

    def register_with_extra(api):
        original(api)
        api.on("受击", _noop_callback)              # 已在的时机上多挂一个无关回调
        api.on("完整回合结束", _noop_callback)       # 全新时机

    monkeypatch.setattr(race_6248, "register", register_with_extra)
    engine = battle()

    bound = _known_handler_bindings(engine)
    assert bound["受击"] == [("on_hit", False), ("_noop_callback", False)]
    assert bound["完整回合结束"] == [("_noop_callback", False)]
    _assert_known_handler_bindings(engine)


def test_morph_survives_death():
    """U9 已知口径（记录现状，不当 bug）：`变身` 不随死亡清除——引擎 `DEATH_CLEARED_STATUSES` 只清
    `连携储备`/`隐身`；阵亡单位不会再受击/出手，实际影响面≈0。

    这里走真实伤害路径（`engine.destroy`）让死亡清理逻辑跑完，而不是直接把 alive 置 False。
    """
    engine = battle()
    assert strike(engine) is not None
    assert morph(engine, "0:2") is not None
    assert "变身" not in DEATH_CLEARED_STATUSES
    engine.destroy("1:3", "0:2", 10 ** 9, "测试")    # 打穿 80 万灵盾与 10^7 生命，触发死亡清理
    ally = engine.units["0:2"]
    assert not ally.alive
    assert morph(engine, "0:2") is not None          # 变身仍在（U9）
    assert ally.element == "27"                      # 属性也停在变身值，不恢复


# ---- T15/T16 注册与皮肤 ----

def _assemble(race_id, base_race_id=None):
    unit = make_unit(0, 1, 0, race_id=race_id)
    if base_race_id is not None:
        unit["base_race_id"] = base_race_id
    unit["skills"] = {"normal": {"id": 100000 + race_id, "clauses": []},
                      "ultimate": {"id": 200000 + race_id, "clauses": []}}
    assemble_unit(unit, "", (), tuple(load_handlers()))
    return unit["handlers"]


def test_handler_is_discovered_for_base_race_and_skins():
    """T15 6248 与归一本体的皮肤 6250/6252/6254 经现有发现机制挂载；其它 raceId 不注册。"""
    registry = load_handlers()
    module = registry[6248]
    assert module.RACE_IDS == (6248,)
    assert module.BASE_RACE_IDS == (6248,)
    assert module.TRANSLATE_SKILLS is True
    for race_id in (6249, 6250, 6252, 6254):
        assert race_id not in registry
    assert handler_for({"race_id": 6248, "base_race_id": 6248}, registry) is module
    assert handler_for({"race_id": 6250, "base_race_id": 6248}, registry) is module
    assert handler_for({"race_id": 6249, "base_race_id": 6249}, registry) is None
    assert handler_for({"race_id": 9001, "base_race_id": 9001}, registry) is None
    # 装配链：本体与皮肤都写 handler:6248，无关 raceId 不写
    assert _assemble(6248, 6248) == ["handler:6248"]
    for skin in (6250, 6252, 6254):
        assert _assemble(skin, 6248) == ["handler:6248"]
    assert _assemble(9001, 9001) == []


def test_skin_uses_the_same_handler():
    """T15 皮肤（race_id 6250、base_race_id 6248）在运行时同样获得潮汐之力与受伤减少。"""
    skin = make_unit(0, 1, 0, hp=10 ** 7, element="22", race_id=6250, base_race_id=6248,
                     handlers=["handler:6248"])
    ally = make_unit(0, 2, 1, hp=10 ** 7, element="21")
    enemy = make_unit(1, 3, 0, hp=10 ** 9, element="22")
    engine = Engine(make_input([skin, ally, enemy], rules={"restraint": "off"}), {})
    engine.begin()
    assert engine.statuses.stacks("0:1", "潮汐之力") == 1
    assert engine.units["0:1"].mod("受伤减少") == pytest.approx(0.6)
    assert strike(engine) is not None
    assert engine.statuses.has("0:2", "变身")
    assert engine.units["0:2"].element == "27"


def test_other_races_unaffected():
    """T16 零影响守卫：没有 6248 的阵营不被挂潮汐、不变身、不给盾、没有受伤减少。"""
    plain = make_unit(0, 1, 0, hp=10 ** 7, element="21", race_id=7433)
    other = make_unit(0, 2, 1, hp=10 ** 7, element="21", race_id=7560, handlers=["handler:7560"])
    enemy = make_unit(1, 3, 0, hp=10 ** 9, element="22")
    engine = Engine(make_input([plain, other, enemy], rules={"restraint": "off"}), {})
    engine.begin()
    assert not any(status.name == "潮汐之力"
                   for uid in engine.units for status in engine.statuses.all(uid))
    assert engine.units["0:1"].mod("受伤减少") == 0
    assert engine.units["0:2"].mod("受伤减少") == 0
    assert strike(engine, target="0:1") is not None
    assert strike(engine, target="0:2") is not None
    for uid in ("0:1", "0:2"):
        assert not engine.statuses.has(uid, "变身")
        assert engine.units[uid].shield == 0


# ---- 覆盖率口径：只登记真正实现了的原句 ----

LEGEND_926248 = "\n".join([
    "1.免疫初级负面效果，受到的反弹伤害降为0；攻击满气势的目标，不会增加目标气势；",
    "2.受伤减少60%；",
    "3.拥有1次[潮汐之力]，每次通灵后获得1次[潮汐之力]；",
    "[潮汐之力]：己阵精灵受到攻击前，若未处于变身状态，则消耗1点[潮汐之力]变身为无极神虾"
    "（下1次出手前解除）并获得80万点灵盾值；",
    "[复生·Ⅲ]：解除无法回血效果，并恢复一定生命值（恢复数值等于效果来源精灵的100%生命值上限）；",
    "[连携]：在己阵精灵出手后，立刻出手1次",
])


def test_covered_clauses_are_verbatim_and_exclusions_stay_audited():
    """HANDLER_COVERED_CLAUSES 逐字命中（防手打错字），且排除项仍留在审计清单里（不做数字美容）。"""
    unit = make_unit(0, 1, 0, race_id=6248)
    unit["base_race_id"] = 6248
    unit["skills"] = {"normal": {"id": 106248, "clauses": []},
                      "ultimate": {"id": 206248, "clauses": []}}
    audit = []
    result = assemble_unit(unit, LEGEND_926248, (), tuple(load_handlers()), audit_handlers=audit)
    assert unit["handlers"] == ["handler:6248"]
    # 真实现了的 3 句不再进审计
    assert "拥有1次[潮汐之力]，每次通灵后获得1次[潮汐之力]" not in audit
    assert "受伤减少60%" not in audit
    assert not any(clause.startswith("[潮汐之力]：") for clause in audit)
    # 排除项与只做了一半的句子必须继续出现在审计清单里
    assert audit == ["免疫初级负面效果，受到的反弹伤害降为0",          # 反弹伤害降为0 未建模
                     "攻击满气势的目标，不会增加目标气势",              # 空操作，未建模
                     "[复生·Ⅲ]：解除无法回血效果，并恢复一定生命值"
                     "（恢复数值等于效果来源精灵的100%生命值上限）",   # 6249，排除
                     "[连携]：在己阵精灵出手后，立刻出手1次"]          # 6249，排除
    # 效果在处理器里，词条仍如实记为未建模（规格 §3.4 的代价）
    assert result["entries"] == ["潮汐之力"]
    assert result["clauses"] == []
    # 审计模式下返回值带处理器元数据（规格 2026-11-03-6248可审计目录 §4.1）
    assert result["handler_race_id"] == 6248
    assert result["handler_covered"] == [
        "拥有1次[潮汐之力]，每次通灵后获得1次[潮汐之力]",
        "[潮汐之力]：己阵精灵受到攻击前，若未处于变身状态，则消耗1点[潮汐之力]变身为无极神虾"
        "（下1次出手前解除）并获得80万点灵盾值",
        "受伤减少60%",
    ]
    assert result["handler_unaudited"] == audit
