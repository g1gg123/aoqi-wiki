"""Wave8 黛安娜通灵师机制专项回归（合成数据 + 官方快照）。

覆盖 2026-12-02 Wave8 法医核查落地的两件事：

1. **通灵「然后立刻出手1次」的立即回合照常结算「回合内出手」类收魂规则**
   （真机证据：l0-psychic-q1-7200-solo #20、-1/-2 #16、bi_44757602869 #21，pr=4 的立即回合
   结束各自 +2 / +6 / +2 魂）。此前独立模拟在 opener=「通灵立即出手」时一律早退，
   与重放口径（opener=「额外完整回合（战报）」不早退）不一致，导致同一机制两种模式结果不同。
2. **「2 位及以上神速」按不同单位去重（位），不按出手次数**
   （真机证据：7200-1 里 7 个「同一单位一个完整回合出手 2 次」的回合全部只 +2，
   唯一「黛安娜 + 另一只神速两个单位都出手」的 pr4 给 +6）。

同时锁住两条不能被本次改动破坏的性质：

3. 「出手次数表」类规则在立即回合上**仍然早退**（P3-2 自喂养防线，合成探针修前 2631 出手 / 526 次通灵）；
4. 927200 的四条 legend 子句（降魂 / 连携 / 灵力迷惑 / 超杀封印）保持已建模状态与 264 [抵抗之力] 价。
"""
import json
from pathlib import Path

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.psychic_runtime import EXTRA_FULL_TURN_OPENERS, psychic_gaps
from tests.sim.simbuild import make_input, make_unit


ROOT = Path(__file__).resolve().parents[2]
LINGCHU = ROOT / "output" / "lingchu.json"

# 黛安娜 807200/807202 的原文（与 output/lingchu.json 逐字一致；快照缺失时仍可解析）
DIANA_PSYCHIC = (
    "每3个己阵完整回合结束后，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，"
    "获得30%基础生命值上限的灵盾值（若自身死亡，则改为恢复20%基础生命值上限的生命值），然后立刻出手1次；\n"
    "可收集14点通灵之魂，通灵之魂收集方式：\n"
    "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
    "2.己阵精灵完整回合结束后，若有任意1位神速职业精灵在完整回合内出手，则获得2点通灵之魂"
    "（若有2位及以上神速职业精灵在完整回合内出手，则强化至获得6点通灵之魂）")

# 927200 神运技原文（官方 SkillConfigSimple）
DIANA_LEGEND = (
    "1.拥有[灵初被动]；\n"
    "2.出手后，降低敌阵2点通灵之魂；\n"
    "3.通灵时，根据消耗通灵之魂的数量获得额外效果：\n"
    "消耗4点及以上：获得[连携]；\n"
    "消耗8点及以上：令敌阵神通灵师获得[灵力迷惑]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）；\n"
    "消耗12点及以上：令敌阵下1位出手的精灵获得[超杀封印]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）；")

EFFECT = {"shield": {"rate": 0.3, "base": "base_hp"},
          "revive": {"rate": 0.2, "base": "base_hp"},
          "clear": ["无法回血", "疗愈衰减"], "form": True, "extra_turn": True}

DIANA_RULES = [{"type": "首次死亡", "n": 2},
               {"type": "回合内出手", "filter": {"job": "神速"}, "n": 2,
                "boost": {"count": 2, "n": 6}}]


def _spec(rules, turns=99):
    """只关心收魂规则：触发周期放到 99，保证断言期间不会真触发通灵（避免消耗魂干扰）。"""
    return {"trigger": {"kind": "period", "turns": turns}, "cap": 14,
            "effect": EFFECT, "rules": rules}


def _diana(team=0, fid=1, slot=0, job=31, rules=None):
    return make_unit(team, fid, slot, hp=1000000, job=job,
                     psychic={"skill_id": 807202, "spec": _spec(rules or DIANA_RULES), "form": None})


def _engine(units):
    engine = Engine(make_input(units, resources={"0": {}, "1": {}}), {})
    engine.halt_on_end = False
    engine.begin()
    return engine


def _soul(engine, team=0):
    return engine.resources.get(team, {}).get("通灵之魂", {}).get("value", 0) or 0


def _psychic(skill_id):
    """占位通灵技：只为让「敌阵神通灵师」选择器有目标，规则本身不参与断言。"""
    return {"skill_id": skill_id, "spec": {"trigger": {}, "effect": {}, "rules": []}, "form": None}


def _turn_gain(engine, team=0, actors=(), immediate=False):
    """跑一个「己阵完整回合」并返回净收魂量；immediate=True 模拟通灵立即出手那一回合。"""
    engine.turn_actors[team].extend(actors)
    before = _soul(engine, team)
    engine.queue.extra = immediate
    engine.current_turn_opener = "通灵立即出手" if immediate else "regular"
    try:
        engine.end_turn(team)
    finally:
        engine.queue.extra = False
    return _soul(engine, team) - before


# ---------------------------------------------------------------- 1. 立即回合收魂


def test_immediate_turn_opener_is_not_a_full_turn_opener():
    """判定口径本身：通灵立即出手**不在** EXTRA_FULL_TURN_OPENERS 里（它与额外完整回合不同）。"""
    assert "通灵立即出手" not in EXTRA_FULL_TURN_OPENERS
    assert "额外完整回合（战报）" in EXTRA_FULL_TURN_OPENERS


def test_diana_speed_rule_collects_on_psychic_immediate_turn():
    """真机 A 级证据：通灵立即回合（pr=4）结束照常按「神速出手」+2。

    l0-psychic-q1-7200-solo #19/#20（立刻出手 + [连携] 两次 107201，pr 都是 4）在 #20 记录 +2；
    l0-psychic-q1-7200-1/-2 #16（pr=4）+6；bi_44757602869 #21（pr=4）+2。
    """
    engine = _engine([_diana(), make_unit(0, 2, 1, job=21), make_unit(1, 9, 0)])
    assert _turn_gain(engine, actors=["0:2"], immediate=True) == 2
    assert _turn_gain(engine, actors=["0:2"], immediate=False) == 2      # 常规完整回合同样 +2


def test_boost_tier_also_applies_on_immediate_turn():
    """立即回合里两个不同神速单位出手 ⇒ 强化档 +6（与常规回合同口径）。"""
    engine = _engine([_diana(), make_unit(0, 2, 1, job=21), make_unit(0, 3, 2, job=31),
                      make_unit(1, 9, 0)])
    assert _turn_gain(engine, actors=["0:2", "0:3"], immediate=True) == 6


def test_speed_count_dedupes_same_unit_double_action():
    """真机 A 级证据（7200-1）：同一单位一个完整回合出手 2 次只算 1 位 ⇒ +2，不是 +6。"""
    engine = _engine([_diana(), make_unit(0, 2, 1, job=21), make_unit(1, 9, 0)])
    assert _turn_gain(engine, actors=["0:2", "0:2"], immediate=False) == 2


def test_speed_count_needs_two_distinct_units_for_boost():
    """7200-1 的对照组：黛安娜 + 另一只神速两个单位都出手的那一回合给 +6。"""
    engine = _engine([_diana(), make_unit(0, 2, 1, job=21), make_unit(1, 9, 0)])
    assert _turn_gain(engine, actors=["0:1", "0:2"], immediate=False) == 6


def test_non_speed_unit_does_not_trigger_the_rule():
    """非神速职业（神攻 40-22、异灵无 job）不计入；异灵是伴生单位，job 为 None。"""
    engine = _engine([_diana(), make_unit(0, 2, 1, job="40-22"),
                      make_unit(0, 3, 2, relation={"kind": "异灵", "owner": "0:1"}),
                      make_unit(1, 9, 0)])
    assert _turn_gain(engine, actors=["0:2", "0:3"], immediate=False) == 0


def test_sub_job_codes_still_count_as_speed():
    """复合职业里的 21/31 成分（26-21 神召唤师+神速、38-31 神通灵师+神速）都要算神速。"""
    engine = _engine([_diana(), make_unit(0, 2, 1, job="26-21"), make_unit(1, 9, 0)])
    assert _turn_gain(engine, actors=["0:2"], immediate=False) == 2


# ---------------------------------------------------------------- 2. 自喂养防线不回归


def test_threshold_psychic_keeps_immediate_turn_conservative():
    """阈值型通灵师在立即回合仍不收魂（本轮无真机样本，口径不改；锁住证据范围）。

    周期型与阈值型的「己阵完整回合结束后」是同一句话，但本轮只有周期型（黛安娜）有真机铁证，
    所以立即回合收魂只对周期型开放；阈值型保持 2026-11-25 P3-2 的保守口径。
    """
    spec = _spec(DIANA_RULES)
    spec["trigger"] = {"kind": "threshold", "n": 12}
    unit = make_unit(0, 1, 0, hp=1000000, job=31,
                     psychic={"skill_id": 807564, "spec": spec, "form": None})
    engine = _engine([unit, make_unit(0, 2, 1, job=21), make_unit(1, 9, 0)])
    assert _turn_gain(engine, actors=["0:2"], immediate=True) == 0
    assert _turn_gain(engine, actors=["0:2"], immediate=False) == 2


def test_action_count_table_still_skips_immediate_turns():
    """P3-2 防线：出手次数表在立即回合上仍然不收魂（否则 6631 会自喂养到事件上限）。"""
    rules = [{"type": "出手次数表", "table": {1: 3, 2: 4, "max": 2}}]
    engine = _engine([_diana(rules=rules), make_unit(0, 2, 1, job=21), make_unit(1, 9, 0)])
    assert _turn_gain(engine, actors=["0:2"], immediate=True) == 0
    assert _turn_gain(engine, actors=["0:2"], immediate=False) == 3


# ---------------------------------------------------------------- 3. 官方原文与 927200


def test_rule_status_records_wave8_findings():
    """机制台账（RULE_STATUS）要留下本波的两条判据，避免下一轮又按「按次数累加」或「立即回合不收魂」回退。"""
    from aoqi_sim.rules import RULE_STATUS
    assert "通灵立即回合收魂" in RULE_STATUS
    assert "周期型通灵师" in RULE_STATUS["通灵立即回合收魂"]
    assert "按位不按次" in RULE_STATUS["通灵收集R2强化档"]


def test_diana_psychic_text_parses_without_unmodeled():
    """807200/807202 原文解析：周期 3、上限 14、两条规则，无未建模子句。"""
    spec, unmodeled = parse_psychic(DIANA_PSYCHIC)
    assert unmodeled == []
    assert spec["trigger"] == {"kind": "period", "turns": 3}
    assert spec["cap"] == 14
    assert spec["rules"][0] == {"type": "首次死亡", "n": 2}
    assert spec["rules"][1] == {"type": "回合内出手", "filter": {"job": "神速"}, "n": 2,
                                "boost": {"count": 2, "n": 6}}
    assert spec["effect"]["extra_turn"] is True and spec["effect"]["form"] is True
    assert psychic_gaps(DIANA_PSYCHIC)[1] == []


def test_diana_snapshot_text_matches_embedded_copy():
    """快照里的 7190/7200 通灵技原文解析结果与内嵌副本一致（快照缺失时跳过）。"""
    if not LINGCHU.is_file():
        pytest.skip("缺少 output/lingchu.json（官方技能表快照）")
    data = json.loads(LINGCHU.read_text(encoding="utf-8-sig"))
    found = []
    for spirit in data["spirits"]:
        if spirit.get("race_id") not in (7190, 7200):
            continue
        for skill in spirit.get("skills") or ():
            if skill.get("category") == "通灵技":
                found.append((spirit["race_id"], skill["desc"]))
    assert len(found) == 2, found
    for race, desc in found:
        spec, unmodeled = parse_psychic(desc)
        assert unmodeled == [], race
        assert spec["rules"][1]["boost"] == {"count": 2, "n": 6}, race


def test_diana_legend_927200_models_all_four_clauses():
    """927200 四条 legend 子句仍在（R-28「封印子句未建模」已过期，不能按它回退）。"""
    unit = make_unit(0, 1, 0, race_id=7200, base_race_id=7200)
    assemble_unit(unit, DIANA_LEGEND, set(), ())
    # 装配结果是 [{"id":…, "plugin": {…}}]（pvp_input 里会被拍平，这里兼容两种形态）
    ids, by_text = [], {}
    for item in unit["plugins"]:
        if not isinstance(item, dict):
            continue
        plugin = item.get("plugin") if isinstance(item.get("plugin"), dict) else item
        ids.append(plugin.get("id"))
        by_text[str((plugin.get("source") or {}).get("text") or "")] = plugin
    for suffix in (":legend:2", ":legend:3", ":legend:4", ":legend:5"):
        assert any(isinstance(i, str) and i.endswith("7200" + suffix) for i in ids), (suffix, ids)
    charm = next(p for t, p in by_text.items() if "灵力迷惑" in t)
    seal = next(p for t, p in by_text.items() if "超杀封印" in t)
    assert charm["triggers"][0]["do"][0]["cost"] == {"kind": "抵抗之力", "value": 264}
    assert seal["triggers"][0]["do"][0]["cost"] == {"kind": "抵抗之力", "value": 264}
    assert charm["triggers"][0]["if"]["event.psychic_consumed_gte"] == 8
    assert seal["triggers"][0]["if"]["event.psychic_consumed_gte"] == 12


def _charm_hits(resist):
    """敌方唯一神通灵师在给定 [抵抗之力] 下会不会中 [灵力迷惑]（以及被扣了多少）。"""
    owner = make_unit(0, 1, 0, race_id=7200, base_race_id=7200)
    assemble_unit(owner, DIANA_LEGEND, set(), ())
    target = make_unit(1, 7, 0, element="21", psychic=_psychic(800020))
    engine = _engine([owner, target, make_unit(0, 2, 1)])
    engine.powers[("1:7", "抵抗之力")] = resist
    engine.fire("通灵", actor=engine.units["0:1"], event_psychic=8)
    return engine.statuses.has("1:7", "灵力迷惑"), engine.powers[("1:7", "抵抗之力")]


def test_resist_power_264_blocks_charm_but_263_does_not():
    """264 点 [抵抗之力] 是硬门槛：付得起就无效且扣光；差 1 点仍然中招、一点都不扣。"""
    assert _charm_hits(264) == (False, 0)
    assert _charm_hits(263) == (True, 263)
    assert _charm_hits(0) == (True, 0)
