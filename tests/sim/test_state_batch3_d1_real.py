# -*- coding: utf-8 -*-
"""专用状态第 3 批 D1 验收：8 只用「规格附录的真实原文」整段装配，并检查需要的状态/词条/精灵插件
确实挂上或会在运行时发放（对应规格「硬性规则」第 3 条）。

`d1_real_texts.REAL_TEXTS` 与规格附录逐字一致（含换行）。装配走真实入口的取文方式：
普攻/超杀 `skills.parse_skill`、天命整段 `assemble.assemble_unit`。
"""
import pytest

from aoqi_sim.assemble import ENGINE_ENTRIES, _handler_covered_clauses
from aoqi_sim.engine import Engine
from aoqi_sim.lingchu_status import spirit_status
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.status import Status
from tests.sim.d1_real_texts import RACES, REAL_TEXTS, attach_real, real_unit
from tests.sim.simbuild import make_input, make_unit

ENTRY_PLUGINS = load_dir("plugins/entries")
ALL_PLUGINS = load_dir("plugins")
SPIRIT_PLUGINS = load_dir("plugins/spirits")


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), plugins or dict(ALL_PLUGINS), handlers={},
                    scene_handlers={})
    engine.halt_on_end = False
    return engine


def _ids(unit):
    return [item if isinstance(item, str) else item.get("id") for item in unit["plugins"]]


def _inline(unit, plugin_id):
    for item in unit["plugins"]:
        if isinstance(item, dict) and item.get("id") == plugin_id:
            return item["plugin"]
    raise AssertionError("缺少内联插件 %s：%s" % (plugin_id, _ids(unit)))


@pytest.mark.parametrize("race", RACES)
def test_real_text_assembles_without_unmodeled_clause_or_entry(race):
    """附录原文整段装配后，未建模子句与未建模词条都必须为空。"""
    unit = real_unit(race)
    out = attach_real(unit, race, ENTRY_PLUGINS)
    assert out["clauses"] == []
    assert out["entries"] == []


def test_engine_entries_only_holds_engine_managed_entries():
    """本批状态不能靠 ENGINE_ENTRIES 隐藏：它仍只放引擎统一处理的词条。"""
    assert ENGINE_ENTRIES == frozenset(("龙尊觉醒",))
    for name in ("免疫", "影月幽华", "龙威断业", "焚烬封魔", "钥启神光", "抢占先机", "生灵赐福"):
        assert name not in ENGINE_ENTRIES


@pytest.mark.parametrize("race", RACES)
def test_real_text_plugins_are_valid(race):
    """该精灵挂上的内联译文与精灵插件都能通过插件校验。"""
    unit = real_unit(race)
    attach_real(unit, race, ENTRY_PLUGINS)
    inline = [item for item in unit["plugins"] if isinstance(item, dict) and "plugin" in item]
    for item in inline:
        load_plugin(item["plugin"])
    assert REAL_TEXTS[race]["legend"]


# ---- 6862 正理：「生命值最少」选目标 ----

def test_real_zhengli_ultimate_uses_lowest_health_rule():
    unit = real_unit(6862)
    out = attach_real(unit, 6862, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "精灵:6862:正理" in _ids(unit)
    assert unit["skills"]["ultimate"]["count"] == 2
    assert unit["skills"]["ultimate"]["multiplier"] == 2.2
    assert unit["skills"]["ultimate"]["target_rule"] == {"kind": "生命值最少"}


# ---- 6643 女娲：优先隐身、[生灵赐福]的天命反应 ----

def test_real_weaver_prefers_hidden_and_reacts_to_seed_trigger():
    unit = real_unit(6643)
    out = attach_real(unit, 6643, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    # 天命「优先攻击隐身状态的精灵」写进普攻与超杀骨架（没有生成插件）
    assert unit["skills"]["normal"]["target_rule"] == {"kind": "优先隐身"}
    assert unit["skills"]["ultimate"]["target_rule"] == {"kind": "优先隐身"}
    hidden = _inline(unit, "子句:6643:legend:4")
    assert hidden["triggers"][0]["when"] == "获得状态后"
    assert hidden["triggers"][0]["if"] == {"event.status": "生灵赐福", "target.side": "己阵",
                                           "owner.race_in": [6643]}
    gain = hidden["triggers"][0]["do"][0]
    assert gain["name"] == "隐身" and gain["duration"] == {"unit": "双方完整回合", "left": 2}
    link = _inline(unit, "子句:6643:legend:5")
    assert link["triggers"][0]["do"][0]["count"] == 3                # 累计 3 次触发
    assert link["triggers"][0]["do"][0]["effects"][0]["times"] == 2  # 获得 2 次[连携]


# ---- 6833 光明王：契约精灵按职业拿[隐身]或定值灵盾 ----

def test_real_light_king_contract_effects_and_open_condition():
    unit = real_unit(6833)
    out = attach_real(unit, 6833, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    contract = _inline(unit, "子句:6833:legend:2")
    assert [trigger["when"] for trigger in contract["triggers"]] == ["开战", "开战"]
    assert [trigger["target"] for trigger in contract["triggers"]] == [
        "自身神速或神攻契约精灵", "自身神平衡或神盾契约精灵"]
    assert contract["triggers"][0]["do"][0]["name"] == "隐身"
    assert contract["triggers"][0]["do"][0]["duration"] == {"unit": "大回合", "left": 1}
    assert contract["triggers"][1]["do"][0] == {"effect": "加灵盾", "value": 1000000}
    opened = _inline(unit, "子句:6833:legend:3")
    assert opened["triggers"][0]["when"] == "开战"
    assert opened["triggers"][0]["do"][0]["name"] == "隐身"
    extra = opened["triggers"][1]
    assert extra["if"]["owner.has_contract"] is True
    assert extra["target"] == "敌阵同横排首位"
    assert extra["do"][0]["name"] == "格挡之力" and extra["do"][0]["value"] == -800


# ---- 6989 影月：[免疫]强化与[影月幽华] ----

def test_real_yingyue_conditional_immunity_and_hua_timer():
    unit = real_unit(6989)
    out = attach_real(unit, 6989, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    immunity = _inline(unit, "词条:免疫")
    assert [trigger["if"] for trigger in immunity["triggers"]] == [
        {"team.race_in": [6984, 6986, 7433]}, {"team.no_race_in": [6984, 6986, 7433]}]
    assert [trigger["do"][0]["duration"]["left"] for trigger in immunity["triggers"]] == [2, 1]
    assert "词条:影月幽华" in _ids(unit)
    gain = _inline(unit, "子句:6989:ultimate:1")["triggers"][0]
    effect = gain["do"][0]
    assert effect["name"] == "影月幽华·计时"
    assert effect["params_from_count"] == {"status": "免疫之力", "field": "独立计时的完整回合数",
                                           "side": "己阵"}
    legend = _inline(unit, "子句:6989:legend:3")["triggers"][0]
    assert legend["if"] == {"round.lte": 3}
    assert legend["do"][0]["params"] == {"独立计时的完整回合数": 3}


# ---- 7004 炎龙侠：[焚烬封魔]与站位选项 ----

def test_real_fire_dragon_seal_and_position_options():
    unit = real_unit(7004)
    out = attach_real(unit, 7004, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:焚烬封魔" in _ids(unit)
    seal = _inline(unit, "子句:7004:ultimate:1")["triggers"][0]
    assert seal["target"] == "自身与己阵下1位相同神属性存活精灵"
    assert seal["do"][0]["name"] == "焚烬封魔"
    assert "duration" not in seal["do"][0]                    # 「持续1次攻击」由词条在攻击后移除
    first = _inline(unit, "子句:7004:legend:3")
    assert first["triggers"][0]["if"]["owner.slot_in"] == [0, 1, 2, 3, 4, 5]
    assert first["triggers"][1]["if"]["owner.slot_in"] == [6, 7, 8]     # 「未获得的选项」
    other = _inline(unit, "子句:7004:legend:4")
    assert other["triggers"][0]["if"]["owner.slot_in"] == [6, 7, 8]
    assert other["triggers"][0]["do"][0] == {"effect": "提升技能倍率", "kind": "ultimate",
                                             "value": 3.0}
    assert other["triggers"][1]["if"]["owner.slot_in"] == [0, 1, 2, 3, 4, 5]


# ---- 7257 撼空龙皇：[断业标记]、[龙威断业]与无视防御 ----

def test_real_dragon_emperor_mark_and_longwei():
    unit = real_unit(7257)
    out = attach_real(unit, 7257, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:龙威断业" in _ids(unit)
    assert unit["skills"]["normal"]["target_rule"] == {"kind": "优先状态", "status": "断业标记"}
    mark = _inline(unit, "子句:7257:ultimate:1")["triggers"][0]
    assert mark["target"] == "敌阵生命值上限最高1位存活精灵"
    assert mark["do"][0]["params"]["remove_on_death"] is True
    # 20261120：这条原文由精灵插件覆盖（不再产内联子句）；仍是独立计时实例，3 个己阵完整回合
    longwei_id = "精灵:7257:龙威断业"
    assert longwei_id in _ids(unit)
    assert longwei_id in SPIRIT_PLUGINS
    longwei = SPIRIT_PLUGINS[longwei_id]["triggers"][0]
    assert longwei["do"][0]["name"] == "龙威断业·计时"
    assert longwei["do"][0]["params"] == {"独立计时的完整回合数": 3}
    legend = _inline(unit, "子句:7257:legend:3")["triggers"][0]
    assert [effect["key"] for effect in legend["do"]] == ["无视防御", "无视格挡"]
    assert legend["do"][0]["value"] == 1.0
    assert legend["do"][0]["when"] == {"target.status": "断业标记"}


# ---- 7495 启：[抢占先机]与[钥启神光] ----

def test_real_qi_key_and_contract_boot():
    unit = real_unit(7495)
    out = attach_real(unit, 7495, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:钥启神光" in _ids(unit)
    boot = _inline(unit, "子句:7495:legend:2")["triggers"][0]
    assert boot["if"] == {"owner.has_contract": True}
    assert boot["target"] == "自身契约精灵"
    assert boot["do"][0]["name"] == "抢占先机"
    shield = _inline(unit, "子句:7495:ultimate:2")["triggers"][0]
    assert shield["do"][0]["effect"] == "加灵盾"
    assert shield["do"][1]["name"] == "钥启神光" and shield["do"][1]["charges"] == 1
    assert shield["limit"] == {"per_battle": 3}               # 「与1次[钥启神光]（可触发3次）」共用
    charges = _inline(unit, "子句:7495:legend:3")["triggers"][0]
    assert charges["if"] == {"owner.has_contract": True, "round.lte": 3}
    assert charges["do"][0]["name"] == "钥启神光"


# ---- 6984 雷：处理器覆盖（同本体 6986）+ 第 2 次超杀暴击蓄力 ----

def test_real_war_god_is_covered_by_its_handler():
    covered = _handler_covered_clauses(6986)
    assert "出手后，令自身获得50点气势" in covered
    assert "出手后，获得50点气势" in covered
    assert "第2次：获得1次[暴击蓄力·100%]" in covered
    assert "第3次及以后：获得1次[连击]" in covered
    assert any("第1次：获得3点[战意]" in text for text in covered)
    unit = real_unit(6984)
    out = attach_real(unit, 6984, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert [item for item in unit["plugins"] if isinstance(item, str)] == ["词条:灵初被动"]

    # 真实入口：6984 与 6986 同本体同原文时走 6986 的处理器，超杀与普攻子句由处理器覆盖、不计未建模
    texts = {race: (REAL_TEXTS[6984]["legend"], REAL_TEXTS[6984]["normal"],
                    REAL_TEXTS[6984]["ultimate"]) for race in (6984, 6986)}
    spirit = {"race_id": 6984, "name": "殛灭战神·雷", "quality": "SP", "skills": [
        {"category": "普通技", "desc": REAL_TEXTS[6984]["normal"]},
        {"category": "超杀技", "desc": REAL_TEXTS[6984]["ultimate"]},
        {"category": "神运技", "desc": REAL_TEXTS[6984]["legend"]}]}
    status = spirit_status(spirit, set(ENTRY_PLUGINS), (6986,), {6984: 6984, 6986: 6984},
                           texts_of=lambda race: texts[race])
    assert status["handler_race_id"] == 6986
    assert status["clauses"] == [] and status["entries"] == []
    assert status["state"] == "已覆盖"


def test_real_war_god_handler_grants_second_ultimate_charge():
    from aoqi_sim.handlers import load_handlers

    unit = real_unit(6984)
    attach_real(unit, 6984, ENTRY_PLUGINS)
    engine = Engine(make_input([unit, make_unit(1, 9, 0)]), dict(ALL_PLUGINS),
                    handlers=load_handlers(), scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    engine.add_status("0:6984", Status("龙尊权能", "测试", tags=("正面",)), "测试")
    engine.begin_round(1)
    owner = engine.units["0:6984"]
    ultimate = unit["skills"]["ultimate"]
    engine.execute(owner, "ultimate", ultimate, targets=["1:9"])
    engine.execute(owner, "ultimate", ultimate, targets=["1:9"])
    assert [event["value"] for event in engine.log if event.get("effect") == "暴击蓄力"] == [1.0]
    engine.execute(owner, "ultimate", ultimate, targets=["1:9"])
    assert engine.peek_extra() != (None, None)
