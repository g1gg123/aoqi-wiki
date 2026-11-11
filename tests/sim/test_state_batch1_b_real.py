# -*- coding: utf-8 -*-
"""B 验收：12 只用「规格附录的真实原文」整段装配，并检查需要的状态/词条插件确实挂上或运行时发放。

`b1_real_texts.REAL_TEXTS` 与规格附录逐字一致（含换行）。装配走真实入口的取文方式：
普攻/超杀 `skills.parse_skill`、天命整段 `assemble.assemble_unit`。
"""
import pytest

from aoqi_sim.assemble import ENGINE_ENTRIES
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin
from tests.sim.b1_real_texts import RACES, REAL_TEXTS, attach_real, real_unit
from tests.sim.simbuild import make_input, make_unit

ENTRY_PLUGINS = load_dir("plugins/entries")
ALL_PLUGINS = load_dir("plugins")


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), plugins or dict(ALL_PLUGINS), handlers={},
                    scene_handlers={})
    engine.halt_on_end = False
    return engine


def _plugin_ids(unit):
    return [item if isinstance(item, str) else item.get("id") for item in unit["plugins"]]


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
    for name in ("魔术变幻", "月相轮转", "强化消除", "铁驭征伐", "孤灯寻秘",
                 "命运领域·空", "命运领域·诛", "命运领域·降", "命运领域·劫"):
        assert name not in ENGINE_ENTRIES


# ---- 竞技专精一族（6527、6606、6906、7133、7267、7411）：原文里都有[竞技模式] ----

@pytest.mark.parametrize("race", (6527, 6606, 6906, 7133, 7267, 7411))
def test_real_arena_spirits_own_arena_mode_entry(race):
    unit = real_unit(race)
    out = attach_real(unit, race, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:竞技模式" in _plugin_ids(unit)


def test_real_magician_gains_seven_magic_shifts_only_in_pvp():
    """6527：开战有[竞技专精]时获得 7 次[魔术变幻]，精灵试用（非 PVP）不发。"""
    for pvp, expected in ((True, 7), (False, None)):
        unit = real_unit(6527)
        out = attach_real(unit, 6527, ENTRY_PLUGINS)
        assert out["clauses"] == [] and out["entries"] == []
        engine = _engine([unit, make_unit(1, 9, 0)], pvp=pvp)
        engine.begin()
        if expected is None:
            assert not engine.statuses.has("0:6527", "魔术变幻")
            continue
        status = engine.statuses.get("0:6527", "魔术变幻")
        assert status is not None and status.charges == 7
        assert "词条:魔术变幻" in _plugin_ids(unit)


def test_real_priest_gains_moon_phase_only_in_pvp():
    """6606：获得[月相轮转]（永久），非 PVP 不发。"""
    for pvp in (True, False):
        unit = real_unit(6606)
        attach_real(unit, 6606, ENTRY_PLUGINS)
        engine = _engine([unit, make_unit(1, 9, 0)], pvp=pvp)
        engine.begin()
        assert engine.statuses.has("0:6606", "月相轮转") is pvp


def test_real_king_and_pope_attach_their_spirit_plugins():
    """6906/7133：[血冠之力]/[信仰之力]的点数由精灵插件发放。"""
    for race, plugin_id in ((6906, "精灵:6906:血冠之力"), (7133, "精灵:7133:信仰之力")):
        unit = real_unit(race)
        out = attach_real(unit, race, ENTRY_PLUGINS)
        assert out["clauses"] == [] and out["entries"] == []
        assert plugin_id in _plugin_ids(unit)


def test_real_chariot_and_hermit_gain_their_statuses_in_pvp():
    """7267：获得[铁驭征伐]（持续 7 个己阵完整回合）；7411：双攻 +20 万与[孤灯寻秘]。"""
    unit = real_unit(7267)
    attach_real(unit, 7267, ENTRY_PLUGINS)
    engine = _engine([unit, make_unit(1, 9, 0)], pvp=True)
    engine.begin()
    iron = engine.statuses.get("0:7267", "铁驭征伐")
    assert iron is not None and iron.duration == {"unit": "完整回合", "left": 7}

    unit = real_unit(7411)
    attach_real(unit, 7411, ENTRY_PLUGINS)
    engine = _engine([unit, make_unit(1, 9, 0)], pvp=True)
    engine.begin()
    lamp = engine.statuses.get("0:7411", "孤灯寻秘")
    assert lamp is not None and lamp.duration == {"unit": "完整回合", "left": 12}
    base = real_unit(7411)
    plain = _engine([base, make_unit(1, 9, 0)], pvp=False)
    plain.begin()
    assert engine.units["0:7411"].stat("超物攻") - plain.units["0:7411"].stat("超物攻") == 200000


# ---- 我自不休四形态（6576/6581/6586/6591）：命运领域 ----

@pytest.mark.parametrize("race,domain", [
    (6576, "命运领域·空"), (6581, "命运领域·诛"),
    (6586, "命运领域·降"), (6591, "命运领域·劫"),
])
def test_real_buxiu_gains_its_own_domain_only(race, domain):
    """有[龙尊权能]（龙尊觉醒）时获得自己的领域，并挂上对应词条插件。"""
    unit = real_unit(race)
    out = attach_real(unit, race, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:" + domain in _plugin_ids(unit)
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    assert engine.statuses.has("0:%d" % race, domain)
    for other in ("命运领域·空", "命运领域·诛", "命运领域·降", "命运领域·劫"):
        if other != domain:
            assert not engine.statuses.has("0:%d" % race, other)


def test_real_buxiu_ultimate_is_one_row_two_targets():
    """6581 我自不休超杀 206581：官方 `SkillConfigSimple9999.as:4823-4825` 原文是
    「攻击1横排2位精灵，合计造成600%攻击伤害」⇒ 整段装配后必须带横排规则、count=2、
    合计 600% 按 2 位分摊（每位 300%）。缺这条规则就退化成无约束的默认选目标，
    正是第二十轮桶 A 的 `new-10-05-nmn-vs-sbn` #19 与 `new-10-05-尼莫妮vs女帝` #18。
    400% 档（6576/6591）同形，一起锁。
    """
    for race, total in ((6581, 6.0), (6576, 4.0)):
        unit = real_unit(race)
        out = attach_real(unit, race, ENTRY_PLUGINS)
        assert out["clauses"] == [] and out["entries"] == []
        ultimate = unit["skills"]["ultimate"]
        assert ultimate["count"] == 2, race
        assert ultimate["split_total"] == total and ultimate["multiplier"] == total / 2, race
        assert ultimate["target_rule"] == {"kind": "横排"}, race


# ---- 女仆助力（6933/7523）----

def test_real_maid_spirits_attach_their_plugins_and_need_the_king():
    """己阵有本体 6909/7517 时双方各得一份[女仆助力·X]，没有王者时两份都不发。"""
    for race, king, status in ((6933, 6909, "女仆助力·伊丽莎白"),
                               (7523, 7517, "女仆助力·洛世琦")):
        unit = real_unit(race)
        out = attach_real(unit, race, ENTRY_PLUGINS)
        assert out["clauses"] == [] and out["entries"] == []
        assert "精灵:%d:女仆助力" % race in _plugin_ids(unit)
        king_unit = make_unit(0, king, 1, race_id=king, base_race_id=king)
        engine = _engine([unit, king_unit, make_unit(1, 9, 0)])
        engine.begin()
        assert engine.statuses.has("0:%d" % race, status)
        assert engine.statuses.has("0:%d" % king, status)
        alone = _engine([real_unit(race), make_unit(1, 9, 0)])
        alone.begin()
        assert not alone.statuses.has("0:%d" % race, status)


@pytest.mark.parametrize("race", RACES)
def test_real_text_plugins_are_valid(race):
    """该精灵挂上的内联译文与精灵插件都能通过插件校验。"""
    unit = real_unit(race)
    attach_real(unit, race, ENTRY_PLUGINS)
    inline = [item for item in unit["plugins"] if isinstance(item, dict) and "plugin" in item]
    assert inline, "该精灵至少应有一个可翻译的内联子句"
    for item in inline:
        load_plugin(item["plugin"])
    assert REAL_TEXTS[race]["legend"]


def test_real_hermit_semicolon_condition_continues_after_attack():
    """「出手后，A；若X，则B」：分号后无时机头的条件句沿用「出手后」（用户 2026-10-08 确认统一处理）。"""
    unit = real_unit(7411)
    attach_real(unit, 7411, ENTRY_PLUGINS)
    inline = [item["plugin"] for item in unit["plugins"]
              if isinstance(item, dict) and "plugin" in item
              and item["plugin"]["source"]["text"].startswith("若自身拥有[竞技专精]状态，则额外令己阵")]
    assert len(inline) == 1
    assert {trigger["when"] for trigger in inline[0]["triggers"]} == {"出手结算后"}
