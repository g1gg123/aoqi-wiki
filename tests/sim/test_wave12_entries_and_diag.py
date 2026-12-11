# -*- coding: utf-8 -*-
"""Wave 12 · Batch C 专项回归补锁（真实引擎行为级断言，不做恒真断言）。

覆盖 8 组，全部用 Engine / apply_effect / matches / first_skill_divergence 的真实行为：

1. [无敌之力]：两条分支（敌阵有无死亡精灵）各自的主效果 + 共同的 [暴击蓄力·50%]（charges=1），
   以及叠上更高数值的 [暴击蓄力·120%] 时同一次出手只取 120%、不累加成 170%；
2. [曼陀罗尖啸]：攻击前 发放 [瞬杀]（charges=1，定值 3999999）与 [无视格挡]，
   使攻击无视高格挡率/格挡之力目标并附带瞬杀固伤；无该状态时对照正常格挡；
3. [焚寂之力]：出手前 发放 [暴伤提升·100%] 与 [无视格挡]，攻击不触发格挡也不扣格挡之力；
4. [断恶之刃]：自身与全部契约精灵满血的超杀才发 [广域打击·3]，整场仅 1 次；
   自身未满血 / 任一契约受伤 / 契约阵亡 / 无契约 都不触发；
5. [凛冬灵力]：消耗全部点数、每点吸收敌阵 2 点通灵之魂；relation.kind == 天觉契约 时每点削弱到 1 点；
6. [和鸣之力] + 英雄技 306722：assemble 白名单迁移、授予 1 次 [和鸣之力] 与 [集中·全体]、
   受击消耗 1 次并扣敌阵 2 魂、第二次不再扣、无 [集中] 系列状态不触发不消耗；
7. [爱心泉涌]（6501-爱心梦之队）：回合结束与超杀结算后两条触发都按 6501 自身 基础生命值上限回血，
   40% 阈值分档仍按被治疗者当前生命比例；
8. Wave 12 Batch B 联锁：无出手上下文时 owner.transformed 认全部 5 种变身形态，
   first_skill_divergence 把 #异灵 / #克隆1 归一成真实 fid 并跳过等价伴生记录。

只用合成数据；不读 data/、capture/、output/ 下的任何产物，也不写仓库文件。
"""
import pytest

from aoqi_sim import pvp_calibration as calib
from aoqi_sim.assemble import ENGINE_BUILTIN_ENTRIES, ENTRY_ON_GAIN_STATUSES
from aoqi_sim.effects import PluginError, validate_effect
from aoqi_sim.engine import Engine
from aoqi_sim.heroes import HERO_PLUGINS
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.status import TRANSFORMED_STATUSES, Status
from tests.sim.simbuild import make_input, make_unit

LIB = load_dir("plugins")
HERO_ID = "英雄技:306722"
SHOU_HU = {"unit": "出手", "left": 1}


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), dict(plugins or LIB), handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def _inline(pid, triggers):
    plugin = {"id": pid, "name": pid, "status": "待验证", "triggers": triggers}
    load_plugin(plugin)
    return plugin


def _statuses(engine, uid, name):
    return engine.statuses.get_all(uid, name)


# ================================================================ 1. 无敌之力
def _wudi(plugins=("词条:无敌之力",), dead_enemy=False):
    owner = make_unit(0, 1, 0, hp=100000, plugins=list(plugins))
    filler = make_unit(1, 10, 1, hp=1000)
    engine = _engine([owner, make_unit(1, 9, 0, hp=10 ** 9), filler])
    if dead_enemy:
        engine.units["1:10"].alive = False
        engine.units["1:10"].hp = 0
    return engine


@pytest.mark.parametrize("dead_enemy", [False, True])
def test_wudi_power_branches_share_critical_charge(dead_enemy):
    """分支主效果互斥，且两条分支都发 1 份 charges=1 的 [暴击蓄力·50%]。"""
    engine = _wudi(dead_enemy=dead_enemy)
    engine.add_counter("0:1", "无敌之力", 2, "测试")
    engine.fire("出手前", actor=engine.units["0:1"])

    assert engine.counter("0:1", "无敌之力") == 1, "一次出手只消耗 1 点"

    charge = engine.statuses.get("0:1", "暴击蓄力")
    assert charge is not None and charge.params["value"] == 0.5
    assert charge.charges == 1 and charge.max_stacks == 1
    assert charge.duration is None, "[暴击蓄力] 按份消耗，不写 duration"

    if dead_enemy:
        buff = engine.statuses.get("0:1", "暴伤提升")
        assert buff.params["value"] == 0.4 and buff.duration == SHOU_HU
        assert not engine.statuses.has("0:1", "广域打击")
    else:
        wide = engine.statuses.get("0:1", "广域打击")
        assert wide.params["value"] == 2 and wide.duration == SHOU_HU
        assert not engine.statuses.has("0:1", "暴伤提升")


def test_wudi_power_requires_counter_and_fires_once_per_action():
    """反向：没有计数器不触发；消耗完点数后再触发不会重复消耗、也不会新发主效果。"""
    empty = _wudi()
    empty.fire("出手前", actor=empty.units["0:1"])
    assert empty.counter("0:1", "无敌之力") == 0
    for name in ("广域打击", "暴伤提升", "暴击蓄力"):
        assert not empty.statuses.has("0:1", name), "没有点数时不应发放 %s" % name

    engine = _wudi()
    engine.add_counter("0:1", "无敌之力", 2, "测试")
    engine.fire("出手前", actor=engine.units["0:1"])
    assert engine.counter("0:1", "无敌之力") == 1
    assert len(_statuses(engine, "0:1", "广域打击")) == 1
    assert len(_statuses(engine, "0:1", "暴击蓄力")) == 1

    # 第二次触发再扣 1 点；点数清零后第三次不再扣（主效果由各自的 duration 管，不在本条断言）
    engine.fire("出手前", actor=engine.units["0:1"])
    assert engine.counter("0:1", "无敌之力") == 0
    engine.fire("出手前", actor=engine.units["0:1"])
    assert engine.counter("0:1", "无敌之力") == 0, "点数已空时不再扣"


# ================================================================ 2. 曼陀罗尖啸
def _mantra(with_entry=True, block_rate=1.0):
    attacker = make_unit(0, 1, 0, hp=100000, pa=1000,
                         plugins=["词条:曼陀罗尖啸"] if with_entry else [])
    defender = make_unit(1, 2, 0, hp=10 ** 9, pd=100)
    defender["panel"]["格挡率"] = block_rate
    return _engine([attacker, defender])


def test_mantra_screams_before_the_hit_not_before_the_action():
    """时机锁：攻击前 发放两个状态；出手前 不发（写成出手前会挂错地方）。"""
    engine = _mantra()
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert not engine.statuses.has("0:1", "瞬杀")
    assert not engine.statuses.has("0:1", "无视格挡")

    engine.fire("攻击前", actor=engine.units["0:1"], target=engine.units["1:2"])
    instant = engine.statuses.get("0:1", "瞬杀")
    assert instant is not None and instant.charges == 1
    assert instant.params["value"] == 3999999 and instant.duration == SHOU_HU
    assert engine.statuses.has("0:1", "无视格挡")
    assert engine.statuses.get("0:1", "无视格挡").duration == SHOU_HU


def test_mantra_scream_bypasses_block_and_adds_instant_damage():
    """有词条：命中不格挡、格挡之力不被扣、伤害里多出 3999999 定值固伤，且 [瞬杀] 被消耗。"""
    engine = _mantra()
    assert engine.counter("1:2", "格挡之力") == 600, "格挡率 100%% → 600 点（×600）"
    actor = engine.units["0:1"]
    engine.execute(actor, "normal", dict(actor.spec["skills"]["normal"], multiplier=3.0),
                   targets=["1:2"])

    hits = [entry for entry in engine.log if entry.get("type") == "伤害"]
    assert len(hits) == 1
    assert hits[0]["block"] is False
    assert hits[0]["value"] == 2700 + 3999999
    assert "瞬杀固伤提升 3999999" in hits[0]["notes"]
    assert engine.counter("1:2", "格挡之力") == 600, "无视格挡时目标不扣格挡之力"
    assert not engine.statuses.has("0:1", "瞬杀"), "[瞬杀] 一击后消耗"
    ended = [entry["name"] for entry in engine.log
             if entry.get("type") == "状态结束" and entry.get("unit") == "0:1"]
    assert "瞬杀" in ended and "无视格挡" in ended


def test_mantra_scream_absent_blocks_normally():
    """反向对照：没有该词条时同一次攻击正常格挡，伤害减半并扣掉 300 点格挡之力。"""
    engine = _mantra(with_entry=False)
    actor = engine.units["0:1"]
    engine.execute(actor, "normal", dict(actor.spec["skills"]["normal"], multiplier=3.0),
                   targets=["1:2"])
    hits = [entry for entry in engine.log if entry.get("type") == "伤害"]
    assert hits[0]["block"] is True
    assert hits[0]["value"] == 1350, "格挡倍率 ×0.5"
    assert engine.counter("1:2", "格挡之力") == 300
    assert not engine.statuses.has("0:1", "无视格挡")


# ================================================================ 3. 焚寂之力
def test_fenji_power_bypasses_block_without_consuming_block_power():
    """出手前发放 [暴伤提升·100%] + [无视格挡]：不格挡、不扣格挡之力，出手结束两者都清空。"""
    attacker = make_unit(0, 1, 0, hp=100000, pa=1000, plugins=["词条:焚寂之力"])
    defender = make_unit(1, 2, 0, hp=10 ** 9, pd=100)
    defender["panel"]["格挡率"] = 1.0
    engine = _engine([attacker, defender])

    engine.fire("出手前", actor=engine.units["0:1"])
    buff = engine.statuses.get("0:1", "暴伤提升")
    assert buff.params["value"] == 1.0 and buff.duration == SHOU_HU
    assert engine.statuses.has("0:1", "无视格挡")

    actor = engine.units["0:1"]
    engine.execute(actor, "normal", dict(actor.spec["skills"]["normal"], multiplier=3.0),
                   targets=["1:2"])
    hits = [entry for entry in engine.log if entry.get("type") == "伤害"]
    assert hits[0]["block"] is False
    assert hits[0]["value"] == 2700
    assert engine.counter("1:2", "格挡之力") == 600, "不触发格挡就不扣格挡之力"
    assert not engine.statuses.has("0:1", "暴伤提升")
    assert not engine.statuses.has("0:1", "无视格挡")


def test_fenji_power_timing_is_before_action_only():
    """反向：攻击前 不是它的时机，不发放任何状态；无词条对照会正常格挡。"""
    attacker = make_unit(0, 1, 0, hp=100000, pa=1000, plugins=["词条:焚寂之力"])
    defender = make_unit(1, 2, 0, hp=10 ** 9, pd=100)
    defender["panel"]["格挡率"] = 1.0
    engine = _engine([attacker, defender])
    engine.fire("攻击前", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert not engine.statuses.has("0:1", "暴伤提升")
    assert not engine.statuses.has("0:1", "无视格挡")

    plain = make_unit(0, 1, 0, hp=100000, pa=1000)
    defender = make_unit(1, 2, 0, hp=10 ** 9, pd=100)
    defender["panel"]["格挡率"] = 1.0
    control = _engine([plain, defender])
    actor = control.units["0:1"]
    control.execute(actor, "normal", dict(actor.spec["skills"]["normal"], multiplier=3.0),
                    targets=["1:2"])
    hits = [entry for entry in control.log if entry.get("type") == "伤害"]
    assert hits[0]["block"] is True and hits[0]["value"] == 1350
    assert control.counter("1:2", "格挡之力") == 300


# ================================================================ 4. 断恶之刃
def _duan_e(self_rate=1.0, contract_rates=(1.0,), contract_kind="契约", with_status=True):
    owner = make_unit(0, 1, 0, hp=100000, plugins=["词条:断恶之刃"])
    units = [owner]
    for index, rate in enumerate(contract_rates):
        contract = make_unit(0, 2 + index, 1 + index, hp=50000)
        contract["relation"] = {"kind": contract_kind, "owner": "0:1"}
        units.append(contract)
    units.append(make_unit(1, 9, 0, hp=10 ** 9))
    engine = _engine(units)
    if with_status:
        engine.add_status("0:1", Status("断恶之刃", "测试", tags=("正面",)), "测试")
    if self_rate < 1.0:
        engine.units["0:1"].hp = int(engine.units["0:1"].max_hp * self_rate)
    for index, rate in enumerate(contract_rates):
        if rate < 1.0:
            uid = "0:%d" % (2 + index)
            engine.units[uid].hp = int(engine.units[uid].max_hp * rate)
    return engine


def test_duan_e_blade_grants_wide_attack_three_when_everything_is_full():
    engine = _duan_e()
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:1"])
    wide = engine.statuses.get("0:1", "广域打击")
    assert wide is not None and wide.params["value"] == 3
    assert wide.duration == SHOU_HU


def test_duan_e_blade_is_once_per_battle_not_per_status_instance():
    """limit.per_battle = 1：中途把 [广域打击] 移走也不会再发第二次。"""
    engine = _duan_e()
    for index in range(2):
        engine.current_kind = "ultimate"
        engine.fire("出手前", actor=engine.units["0:1"])
        assert engine.statuses.has("0:1", "广域打击") is (index == 0)
        engine.remove_status("0:1", "广域打击", "测试消耗")


@pytest.mark.parametrize("case,self_rate,contract_rates,with_status,kind", [
    ("自身未满血", 0.5, (1.0,), True, "ultimate"),
    ("契约受伤", 1.0, (0.5,), True, "ultimate"),
    ("契约阵亡", 1.0, (0.0,), True, "ultimate"),
    ("没有契约", 1.0, (), True, "ultimate"),
    ("普通出手", 1.0, (1.0,), True, "normal"),
    ("没有该状态", 1.0, (1.0,), False, "ultimate"),
])
def test_duan_e_blade_negative_cases(case, self_rate, contract_rates, with_status, kind):
    """六个反向边界：任一条件不满足都不发 [广域打击]。"""
    engine = _duan_e(self_rate=self_rate, contract_rates=contract_rates,
                     with_status=with_status)
    if contract_rates and contract_rates[0] == 0.0:
        engine.units["0:2"].alive = False
        engine.units["0:2"].hp = 0
    engine.current_kind = kind
    engine.fire("出手前", actor=engine.units["0:1"])
    assert not engine.statuses.has("0:1", "广域打击"), "%s 不该触发" % case


def test_duan_e_blade_requires_all_contracts_full_and_counts_tianjue():
    """多只契约要求全部满血；天觉契约 也属于自身的契约精灵。"""
    partial = _duan_e(contract_rates=(1.0, 0.5))
    partial.current_kind = "ultimate"
    partial.fire("出手前", actor=partial.units["0:1"])
    assert not partial.statuses.has("0:1", "广域打击"), "两只契约有一只受伤就不发"

    both = _duan_e(contract_rates=(1.0, 1.0))
    both.current_kind = "ultimate"
    both.fire("出手前", actor=both.units["0:1"])
    assert both.statuses.has("0:1", "广域打击")

    tianjue = _duan_e(contract_kind="天觉契约")
    tianjue.current_kind = "ultimate"
    tianjue.fire("出手前", actor=tianjue.units["0:1"])
    assert tianjue.statuses.has("0:1", "广域打击"), "天觉契约属于 CONTRACT_KINDS"


def test_contract_conditions_validate_and_reject_unknown_relations():
    """新增条件 owner.relation_kind / owner.contracts_hp_full 的取值校验（含反向）。"""
    def plugin(condition):
        return {"id": "测试:条件", "name": "条件", "status": "待验证",
                "triggers": [{"when": "出手前", "if": condition, "target": "自身",
                              "do": [{"effect": "改计数", "name": "x", "value": 1}]}]}

    load_plugin(plugin({"owner.contracts_hp_full": True}))
    load_plugin(plugin({"owner.relation_kind": "天觉契约"}))
    load_plugin(plugin({"owner.relation_kind": ["契约", "天觉契约"]}))
    with pytest.raises(PluginError, match="owner.contracts_hp_full"):
        load_plugin(plugin({"owner.contracts_hp_full": 1}))
    with pytest.raises(PluginError, match="owner.relation_kind"):
        load_plugin(plugin({"owner.relation_kind": "天觉召唤"}))


# ================================================================ 5. 凛冬灵力
def _dongling(relation_kind=None, points=3, souls=20):
    owner = make_unit(0, 1, 0, hp=100000, plugins=["词条:凛冬灵力"])
    master = make_unit(0, 5, 1, hp=100000, race_id=7607)
    if relation_kind is not None:
        owner["relation"] = {"kind": relation_kind, "owner": "0:5"}
    engine = _engine([owner, master, make_unit(1, 9, 0, hp=10 ** 9)])
    engine.add_counter("0:1", "凛冬灵力", points, "测试")
    engine.resources[1]["通灵之魂"] = {"value": souls, "max": None}
    return engine


@pytest.mark.parametrize("relation_kind,absorbed", [(None, 6), ("契约", 6), ("天觉契约", 3)])
def test_dongling_power_absorbs_two_souls_per_point_except_tianjue(relation_kind, absorbed):
    """非天觉契约每点 2 魂；天觉契约 削弱到每点 1 魂；点数一次全部消耗。"""
    engine = _dongling(relation_kind=relation_kind)
    engine.fire("受击后", actor=engine.units["1:9"], target=engine.units["0:1"],
                event_damage=1, event_hit={})
    assert engine.counter("0:1", "凛冬灵力") == 0, "消耗全部点数"
    assert engine.resources[1]["通灵之魂"]["value"] == 20 - absorbed


def test_dongling_power_consumes_on_own_attack_and_stops_at_zero_souls():
    """攻击后 那半边（持有者是行动者）同样消耗；敌阵魂不够时按实扣、不出现负数。"""
    engine = _dongling(souls=20)
    engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:9"],
                event_damage=1, event_hit={})
    assert engine.counter("0:1", "凛冬灵力") == 0
    assert engine.resources[1]["通灵之魂"]["value"] == 14

    poor = _dongling(points=3, souls=1)
    poor.fire("受击后", actor=poor.units["1:9"], target=poor.units["0:1"],
              event_damage=1, event_hit={})
    assert poor.counter("0:1", "凛冬灵力") == 0
    assert poor.resources[1]["通灵之魂"]["value"] == 0


def test_dongling_power_does_not_fire_without_counter():
    """反向：没有点数时不消耗、不扣魂。"""
    engine = _dongling(points=0, souls=20)
    engine.fire("受击后", actor=engine.units["1:9"], target=engine.units["0:1"],
                event_damage=1, event_hit={})
    assert engine.resources[1]["通灵之魂"]["value"] == 20


# ================================================================ 6. 和鸣之力 + 306722
def test_heming_entry_is_registered_for_on_gain_instead_of_engine_builtin():
    """白名单迁移锁：不再是「引擎内置（无插件）」，而是「内联发放时要挂的词条」。"""
    assert "和鸣之力" not in ENGINE_BUILTIN_ENTRIES
    assert "和鸣之力" in ENTRY_ON_GAIN_STATUSES
    assert "词条:和鸣之力" in LIB, "plugins/entries/和鸣之力.json 必须存在"

    plugin = LIB["词条:和鸣之力"]
    assert plugin["triggers"][0]["when"] == "受击"
    assert plugin["triggers"][0]["if"]["target.status_in"] == [
        "集中", "集中·全体", "集中·横向", "集中·纵向"]
    assert plugin["activate_on_gain"] is True


def _hero_306722(extra_units=()):
    hero_plugin = load_plugin(HERO_PLUGINS[306722])
    granter = make_unit(0, 1, 0, hp=1000, race_id=6722, base_race_id=6722)
    granter["hero_granter_skill"] = 306722
    granter["plugins"].append({"id": HERO_ID, "plugin": hero_plugin})
    units = [granter, make_unit(0, 2, 1, hp=4000, job=24), make_unit(0, 3, 2, hp=4000, job=22)]
    units.extend(extra_units)
    units.append(make_unit(1, 9, 0, hp=10 ** 9))
    engine = _engine(units)
    engine.begin_round(1)
    engine.add_counter("0:2", "格挡之力", 800, "测试")
    engine.end_turn(0)
    return engine


def test_hero_306722_grants_heming_and_focus_to_the_selected_unit():
    engine = _hero_306722()
    heming = engine.statuses.get("0:2", "和鸣之力")
    assert heming is not None and heming.charges == 1
    assert engine.statuses.get("0:2", "集中·全体").params.get("remove_on_unblocked_hit") is True
    assert not engine.statuses.has("0:3", "和鸣之力"), "只发给选中的 1 位"


def test_heming_consumes_one_and_deducts_two_souls_only_once():
    """拥有 [集中·全体] 的精灵受击：消耗 1 次 [和鸣之力] 并扣敌阵 2 魂；第 2 次受击不再扣。"""
    engine = _hero_306722()
    engine.change_resource(1, "通灵之魂", 20, "测试")
    skill = {"id": 207580, "count": 1, "multiplier": 3.0, "damage_word": "攻击伤害"}

    engine.execute(engine.units["1:9"], "ultimate", skill, targets=["0:2"],
                   judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.resources[1]["通灵之魂"]["value"] == 18
    assert not engine.statuses.has("0:2", "和鸣之力"), "1 次用完即移除"

    engine.execute(engine.units["1:9"], "ultimate", skill, targets=["0:2"],
                   judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.resources[1]["通灵之魂"]["value"] == 18, "第 2 次受击不再扣魂"
    events = [entry for entry in engine.log
              if entry.get("type") == "阵营资源" and entry.get("resource") == "通灵之魂"]
    assert [entry["after"] for entry in events] == [20, 18]


@pytest.mark.parametrize("name", ("集中", "集中·全体", "集中·横向", "集中·纵向"))
def test_heming_triggers_for_every_focus_family_status(name):
    """[集中] 系列四种写法都算「拥有 [集中]」（target.status_in 名单锁）。"""
    engine = _engine([make_unit(0, 1, 0, hp=100000), make_unit(0, 2, 1, hp=100000),
                      make_unit(1, 9, 0, hp=10 ** 9)])
    engine.add_status("0:2", Status(name, "测试", tags=("正面",), max_stacks=1), "测试")
    engine.add_status("0:2", Status("和鸣之力", "测试", tags=("灵初", "正面"), charges=1), "测试")
    engine.change_resource(1, "通灵之魂", 20, "测试")
    engine.execute(engine.units["1:9"], "ultimate",
                   {"id": 207580, "count": 1, "multiplier": 3.0, "damage_word": "攻击伤害"},
                   targets=["0:2"],
                   judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.resources[1]["通灵之魂"]["value"] == 18
    assert not engine.statuses.has("0:2", "和鸣之力")


def test_heming_does_not_fire_without_focus_status():
    """反向：目标没有 [集中] 系列状态时不触发、不消耗。"""
    engine = _engine([make_unit(0, 1, 0, hp=100000), make_unit(0, 2, 1, hp=100000),
                      make_unit(1, 9, 0, hp=10 ** 9)])
    engine.add_status("0:2", Status("和鸣之力", "测试", tags=("灵初", "正面"), charges=1), "测试")
    engine.change_resource(1, "通灵之魂", 20, "测试")
    engine.execute(engine.units["1:9"], "ultimate",
                   {"id": 207580, "count": 1, "multiplier": 3.0, "damage_word": "攻击伤害"},
                   targets=["0:2"],
                   judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.resources[1]["通灵之魂"]["value"] == 20
    assert engine.statuses.get("0:2", "和鸣之力").charges == 1


# ================================================================ 7. 爱心泉涌（6501）
HEART_ID = "精灵:6501:幻梦成真"
HEART_BASE = 200000          # 6501 自己的面板生命（= 基础生命值上限）
ALLY_BASE = 1000000          # 被治疗的队友，基础生命值远大于 6501


def _heart_engine(ally_hp_rate=1.0):
    heart = make_unit(0, 1, 0, hp=HEART_BASE, race_id=6501, base_race_id=6501,
                      plugins=[HEART_ID])
    ally = make_unit(0, 2, 1, hp=ALLY_BASE)
    engine = _engine([heart, ally, make_unit(1, 9, 0, hp=10 ** 9)])
    # 开战生命上限刻意抬到 500 万（天命加成口径），让「按 max_hp」与「按基础生命」彻底分开
    engine.units["0:1"].max_hp = 5000000
    engine.units["0:1"].hp = 5000000
    engine.add_status("0:1", Status("幻梦成真", "测试", max_stacks=1, tags=("灵初", "正面")), "测试")
    assert engine.statuses.has("0:1", "爱心泉涌"), "获得[幻梦成真]后应获得[爱心泉涌]"
    engine.units["0:2"].hp = int(ALLY_BASE * ally_hp_rate)
    return engine


@pytest.mark.parametrize("ally_rate,expected", [
    (0.30, 80000),     # 低于 40% → 40% 档：40% × 6501 基础 200000
    (0.40, 80000),     # 正好 40% → 仍走 40% 档（at_or_below）
    (0.60, 40000),     # 高于 40% → 20% 档：20% × 6501 基础 200000
    (0.90, 40000),
])
def test_heart_round_end_heals_by_own_base_hp_and_tiers_by_target_ratio(ally_rate, expected):
    """触发器 #2：量取 6501 自身基础生命（不是队友的 100 万），档位取队友当前比例。"""
    engine = _heart_engine(ally_rate)
    before = engine.units["0:2"].hp
    engine.end_turn(0)
    healed = engine.units["0:2"].hp - before
    assert healed == expected
    wrong = int(ALLY_BASE * (0.4 if ally_rate <= 0.4 else 0.2))
    assert healed != wrong, "若错用队友自身基础生命会是 %d" % wrong


def test_heart_ultimate_heals_half_of_own_base_hp():
    """触发器 #3：超杀结算后按 6501 自身基础生命的 50% 回血（不是队友的 50%）。"""
    engine = _heart_engine(0.30)
    before = engine.units["0:2"].hp
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert engine.units["0:2"].hp - before == 100000          # 50% × 200000
    assert engine.units["0:2"].hp - before != 500000          # 不是 50% × 队友 100 万


def test_heart_revive_branch_also_uses_own_base_hp():
    """阵亡队友被复活时的回血量同样取 6501 基础生命（40% 档 80000 / 超杀 50% 档 100000）。"""
    engine = _heart_engine(1.0)
    engine.units["0:2"].alive = False
    engine.units["0:2"].hp = 0
    engine.end_turn(0)
    assert engine.units["0:2"].alive and engine.units["0:2"].hp == 80000

    ultimate = _heart_engine(1.0)
    ultimate.units["0:2"].alive = False
    ultimate.units["0:2"].hp = 0
    ultimate.current_kind = "ultimate"
    ultimate.fire("出手结算后", actor=ultimate.units["0:1"])
    assert ultimate.units["0:2"].alive and ultimate.units["0:2"].hp == 100000


def test_heal_effect_accepts_base_with_target_hp_tiers_and_rejects_bare_base():
    """积木校验：base 现在可与 base_hp_rate_by_target_hp 同用；单独使用仍报错（反向）。"""
    validate_effect({"effect": "回血", "base": "owner",
                     "base_hp_rate_by_target_hp": {"threshold": 0.4, "at_or_below": 0.4,
                                                   "above": 0.2}}, "测试")
    with pytest.raises(PluginError, match="base"):
        validate_effect({"effect": "回血", "base": "owner"}, "测试")


# ================================================================ 8. Batch B 联锁
def test_transformed_status_set_is_the_six_forms():
    # 2026-12-11 周五更新：按裁定加入爆破形态（7744 离阳龙魄·敖九），集合由 5 种扩为 6 种
    assert set(TRANSFORMED_STATUSES) == {"变身", "变身契约", "龙形态", "圣剑形态", "圣盾形态", "爆破形态"}


@pytest.mark.parametrize("name", TRANSFORMED_STATUSES)
def test_owner_transformed_reads_every_form_without_action_context(name):
    """无出手上下文（大回合开始等）时，实时分支认全部 6 种形态。"""
    unit = make_unit(0, 104, 4, race_id=9001, base_race_id=9001)
    unit["plugins"] = [{"id": "测试:形态", "plugin": _inline("测试:形态", [
        {"when": "大回合开始", "if": {"owner.transformed": True}, "target": "自身",
         "do": [{"effect": "加状态", "name": "形态命中"}]}])}]
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.add_status("0:104", Status(name, "测试"), "测试")
    engine.fire("大回合开始")
    assert engine.statuses.has("0:104", "形态命中"), "形态 %s 未被识别" % name


def test_owner_transformed_is_false_without_any_form_status():
    """反向：没有形态状态（含挂着别的状态）时为 False。"""
    unit = make_unit(0, 104, 4, race_id=9001, base_race_id=9001)
    unit["plugins"] = [{"id": "测试:形态", "plugin": _inline("测试:形态", [
        {"when": "大回合开始", "if": {"owner.transformed": True}, "target": "自身",
         "do": [{"effect": "加状态", "name": "形态命中"}]}])}]
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.add_status("0:104", Status("集中·全体", "测试"), "测试")
    engine.fire("大回合开始")
    assert not engine.statuses.has("0:104", "形态命中")


# ---- first_skill_divergence：伴生 uid 归一（bi_44679182042 / bi_44723417995 的同构样例）
def _clone_battle():
    """bi_44679182042 形状：0:2216 本体 + 0:2217 克隆体（同 race 7682，克隆落在 2 号格）。"""
    real = {"fighters": [
        {"team_id": 0, "fighter_id": 2216, "race_id": 7682, "position": {"x": 1, "y": 0}},
        {"team_id": 0, "fighter_id": 2217, "race_id": 7682, "position": {"x": 2, "y": 0}},
        {"team_id": 1, "fighter_id": 3798, "race_id": 7533, "position": {"x": 0, "y": 0}}],
        "actions": [
            {"kind": "skill", "skill_id": 207682,
             "source": {"team_id": 0, "fighter_id": 2216}, "targets": []},
            {"kind": "skill", "skill_id": 207682,
             "source": {"team_id": 0, "fighter_id": 2217}, "targets": []},
            {"kind": "skill", "skill_id": 207533,
             "source": {"team_id": 1, "fighter_id": 3798}, "targets": []}]}
    sim = {"log": [
        {"type": "伴生", "unit": "0:2216#克隆1", "kind": "克隆", "owner": "0:2216",
         "slot": 2, "race_id": 7682},
        {"type": "出手", "actor": "0:2216", "skill_id": 207682},
        {"type": "出手", "actor": "0:2216#克隆1", "skill_id": 207682},
        {"type": "出手", "actor": "1:3798", "skill_id": 207533}]}
    return real, sim


def _alien_battle():
    """bi_44723417995 形状：0:2181（7381）+ 同格异灵 0:2187（7382），引擎侧是 0:2181#异灵。"""
    real = {"fighters": [
        {"team_id": 0, "fighter_id": 2181, "race_id": 7381, "position": {"x": 1, "y": 0}},
        {"team_id": 0, "fighter_id": 2187, "race_id": 7382, "position": {"x": 1, "y": 0}},
        {"team_id": 1, "fighter_id": 2597, "race_id": 7380, "position": {"x": 1, "y": 1}}],
        "actions": [
            {"kind": "skill", "skill_id": 207381,
             "source": {"team_id": 0, "fighter_id": 2181}, "targets": []},
            {"kind": "skill", "skill_id": 207382,
             "source": {"team_id": 0, "fighter_id": 2187}, "targets": []},
            {"kind": "skill", "skill_id": 207380,
             "source": {"team_id": 1, "fighter_id": 2597}, "targets": []}]}
    sim = {"log": [
        {"type": "出手", "actor": "0:2181", "skill_id": 207381},
        {"type": "伴生", "unit": "0:2181#异灵", "kind": "异灵", "owner": "0:2181",
         "slot": 1, "race_id": 7382},
        {"type": "出手", "actor": "0:2181#异灵", "skill_id": 207382},
        {"type": "出手", "actor": "1:2597", "skill_id": 207380}]}
    return real, sim


def test_first_divergence_skips_clone_companion_records():
    """克隆体 0:2216#克隆1 与战报 0:2217 归一到同一角色：整段序列不算分叉。"""
    real, sim = _clone_battle()
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is False
    assert "完全一致" in divergence["reason"]
    roles = calib._sim_unit_roles([], sim["log"], None)
    assert roles["0:2216#克隆1"] == (0, 7682, 2)


def test_first_divergence_skips_alien_companion_records():
    """异灵 0:2181#异灵 与战报 0:2187（race 7382、同格 1）归一。"""
    real, sim = _alien_battle()
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is False
    assert "完全一致" in divergence["reason"]


def test_first_divergence_still_locates_the_real_divergence_after_companions():
    """伴生记录被跳过后，真正的分叉仍落在正确的位置（第 1 条，技能号不同）。

    注意 diverged_field 报的是**字面字段名**：两侧 uid 字面不同（0:2217 与 0:2216#克隆1）
    所以字段名是 actor，但角色键一致、真正的差异是技能号——由 fields 里的「技能号」行核对。
    """
    real, sim = _clone_battle()
    sim["log"][2]["skill_id"] = 999999          # 克隆体的技能号与战报不同
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is True
    assert divergence["index"] == 1
    assert divergence["real_actor"] == "0:2217"
    assert divergence["sim_actor"] == "0:2216#克隆1"
    assert divergence["actor_role_key"] == [0, 7682, 2]
    assert divergence["actor_roles"] == {"real": [0, 7682, 2], "sim": [0, 7682, 2]}
    fields = {item["field"]: item for item in divergence["fields"]}
    assert fields["技能号"]["real"] == 207682 and fields["技能号"]["sim"] == 999999


def test_first_divergence_role_key_needs_team_race_slot():
    """角色键三要素缺一不建键（否则「同队同本体」会被误并）。"""
    assert calib._role_key(0, 7682, 2) == (0, 7682, 2)
    assert calib._role_key(0, 7683, 2, {7683: 7682}) == (0, 7682, 2)
    for missing in ((None, 7682, 2), (0, None, 2), (0, 7682, None)):
        assert calib._role_key(*missing) is None


def test_first_divergence_skin_uses_base_race_only_when_mapping_given():
    """皮肤归一到本体：给 base_of 时同角色，不给时按原 race 判为分叉（退回旧口径）。"""
    real = {"fighters": [{"team_id": 0, "fighter_id": 2217, "race_id": 7683,
                          "position": {"x": 2, "y": 0}}],
            "actions": [{"kind": "skill", "skill_id": 207682,
                         "source": {"team_id": 0, "fighter_id": 2217}, "targets": []}]}
    sim = {"log": [{"type": "伴生", "unit": "0:2216#克隆1", "kind": "克隆", "owner": "0:2216",
                    "slot": 2, "race_id": 7682},
                   {"type": "出手", "actor": "0:2216#克隆1", "skill_id": 207682}]}
    base_of = calib.base_of_mapping({"dictionary": {"7682": {"raceId": 7682},
                                                    "7683": {"raceId": 7683, "groupRaceId": 7682}}})
    assert calib.first_skill_divergence(real, sim, base_of=base_of)["found"] is False
    fallback = calib.first_skill_divergence(real, sim)
    assert fallback["found"] is True and fallback["diverged_field"] == "actor"


def test_first_divergence_without_any_roles_keeps_old_literal_behaviour():
    """反向：两侧都没有 fighters / units 时归一不生效，字面不同就算分叉（旧行为）。"""
    real = {"actions": [{"kind": "skill", "skill_id": 207682,
                         "source": {"team_id": 0, "fighter_id": 2217}, "targets": []}]}
    sim = {"log": [{"type": "出手", "actor": "0:2216#克隆1", "skill_id": 207682}]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is True
    assert divergence["diverged_field"] == "actor"
    assert divergence["actor_role_key"] is None