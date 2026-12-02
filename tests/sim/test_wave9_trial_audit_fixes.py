"""Wave9 精灵试用 6 族核心偏差专项回归（官方原文 + 合成数据）。

覆盖 2026-12-02 Wave9「6 族高频核心精灵输出/机制双向偏差」法医排查锁住的不变量。
本波**没有**生产行为改动（逐族判决见 `docs/research/2026-12-02-Wave9-精灵试用6族核心偏差排查与修复报告.md`：
六族的单击伤害在 ±0 口径下基本成立，Wave7/8 看到的 4~7× 与 −35%~−49% 主要来自「出手次数/存活时长」的节拍差、
重放的 uid 保真缺口与三处设计型实验残差，都不是可泛化的伤害公式缺陷）。
因此本文件锁的是**排查依赖的机制事实**，防止后续改动把它们改坏：

1. 三只通灵技官方原文的逐条解析（究 807319/807335、昆吾 807560/807564）；
2. 「存活属性计数」收魂规则在运行时的**上限**（`min(存活数 × n, max)`）：
   究的规则 3 是「每有1位存活的神无极精灵就获得1点（最多3点）」，
   5 位神无极必须只给 3 点 —— 这是判定 bi_44757542328 记录 16「真机 +3 / 引擎 +9」
   到底是规则 3 算重、还是规则 2（属性克制伤害累计）多触发一次的**判别器**；
3. 昆吾「己阵完整回合结束后，若有任意神火/神草/神水/神无极精灵在完整回合内出手，获得5点」的属性过滤；
4. 伤害统计的 **HP + 灵盾** 同口径（Wave7 的 5.2× 就是把灵盾吸收漏掉造成的假象，口径不能再退回只数 HP）；
5. 皮肤→本体的处理器归属（本波核对的 7 个皮肤全部按 `base_race_id` 回退到本体处理器）。
"""
import json
from pathlib import Path

from aoqi_sim.engine import Engine
from aoqi_sim.handlers import handler_for, load_handlers
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.pvp_calibration import _attack_shield, _attack_total
from tests.sim.simbuild import make_input, make_unit


ROOT = Path(__file__).resolve().parents[2]
LINGCHU = ROOT / "output" / "lingchu.json"

EFFECT = {"shield": {"rate": 0.3, "base": "max_hp"},
          "revive": {"rate": 0.2, "base": "max_hp"},
          "clear": ["无法回血", "疗愈衰减"], "form": True, "extra_turn": True}

# ------------------------------------------------------------------ 官方原文
# 究 7319/7335 的通灵技（807319 本体 / 807335 皮肤），与官方 SkillConfigSimple 逐字一致。
JIU_PSYCHIC = (
    "每集齐14点通灵之魂，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，"
    "获得30%生命值上限的灵盾值（若自身死亡，则改为恢复20%生命值），然后立刻出手1次；\n"
    "通灵之魂收集方式：\n"
    "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
    "2.己阵精灵出手后，全阵每合计令600%攻击伤害触发属性克制，就获得6点通灵之魂；\n"
    "3.己阵完整回合结束后，每有1位存活的神无极精灵就获得1点通灵之魂（最多获得3点；神属性取进入战斗时的状态）")

# 昆吾 7560/7564 的通灵技（807560 本体 / 807564 皮肤）。
KUNWU_PSYCHIC = (
    "每集齐14点通灵之魂，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，"
    "获得30%生命值上限的灵盾值（若自身死亡，则改为恢复20%生命值），然后立刻出手1次；\n"
    "通灵之魂收集方式：\n"
    "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
    "2.己阵完整回合结束后，若有任意神火、神草、神水、神无极精灵在完整回合内出手，获得5点通灵之魂；\n"
    "3.进入战斗时，获得5点通灵之魂")


def _spec(rules, turns=99):
    """只关心收魂规则：触发周期放到 99，保证断言期间不会真触发通灵（避免消耗魂干扰）。"""
    return {"trigger": {"kind": "period", "turns": turns}, "cap": 14,
            "effect": EFFECT, "rules": rules}


def _psychic_unit(rules, element="27", team=0, fid=1, slot=0):
    return make_unit(team, fid, slot, hp=1000000, element=element,
                     psychic={"skill_id": 807335, "spec": _spec(rules), "form": None})


def _engine(units):
    engine = Engine(make_input(units, resources={"0": {}, "1": {}}), {})
    engine.halt_on_end = False
    engine.begin()
    return engine


def _soul(engine, team=0):
    return (engine.resources.get(team, {}).get("通灵之魂") or {}).get("value", 0) or 0


def _turn_gain(engine, team=0, actors=()):
    """跑一个常规「己阵完整回合」并返回净收魂量。"""
    engine.turn_actors[team].extend(actors)
    before = _soul(engine, team)
    engine.queue.extra = False
    engine.current_turn_opener = "regular"
    engine.end_turn(team)
    return _soul(engine, team) - before


# ------------------------------------------------------- 1. 通灵技官方原文解析


def test_jiu_psychic_rules_parse_verbatim():
    """究的通灵技三条收魂规则逐条解析（第三条是「神无极存活计数」上限 3）。

    这条锁的意义：bi_44757542328 记录 16 真机 +3、引擎 +9。若规则 3 的上限被改坏，
    +9 会被误判成「规则 3 算重」；实测规则 3 封顶 3（见下一组运行时测试），
    故 +9 = 规则 3（+3）+ 规则 2「属性克制伤害累计」（+6），定位落在规则 2。
    """
    spec, unmodeled = parse_psychic(JIU_PSYCHIC)
    assert unmodeled == []
    assert spec["trigger"] == {"kind": "threshold", "n": 14}
    assert spec["cap"] == 14
    assert spec["rules"][0] == {"type": "首次死亡", "n": 2}
    assert spec["rules"][1] == {"type": "伤害累计", "side": "攻击", "event": "属性克制",
                                "per": 6.0, "n": 6}
    assert spec["rules"][2] == {"type": "存活属性计数", "elements": ["27"], "n": 1,
                                "max": 3, "element_at": "开战"}


def test_kunwu_psychic_rules_parse_verbatim():
    """昆吾的通灵技：规则 2 是「四属性任一出手 +5」，规则 3 是开战 +5。"""
    spec, unmodeled = parse_psychic(KUNWU_PSYCHIC)
    assert unmodeled == []
    assert spec["trigger"] == {"kind": "threshold", "n": 14}
    assert spec["rules"][0] == {"type": "首次死亡", "n": 2}
    assert spec["rules"][1] == {"type": "回合内出手",
                                "filter": {"elements": ["23", "21", "22", "27"]}, "n": 5}
    assert spec["rules"][2] == {"type": "开战", "n": 5}


def test_jiu_and_kunwu_capped_at_fourteen_souls():
    """两只都是「每集齐14点触发通灵」，显示上限同为 14（不是 12/16）。"""
    for text in (JIU_PSYCHIC, KUNWU_PSYCHIC):
        spec, _ = parse_psychic(text)
        assert spec["trigger"]["kind"] == "threshold"
        assert spec["trigger"]["n"] == 14
        assert spec["cap"] == 14


# --------------------------------------------------- 2. 存活属性计数（规则 3）运行时

SURVIVING_RULE = [{"type": "存活属性计数", "elements": ["27"], "n": 1, "max": 3,
                   "element_at": "开战"}]


def test_surviving_element_rule_caps_at_three():
    """5 位存活神无极只给 3 点（`min(5 × 1, 3)`）——上限是硬约束。

    这是本波判别「+9 从哪来」的关键：规则 3 封顶 3，永远不可能单独给出 9。
    """
    units = [_psychic_unit(SURVIVING_RULE)]
    units += [make_unit(0, 2 + i, 1 + i, element="27") for i in range(4)]
    units.append(make_unit(1, 9, 0))
    assert _turn_gain(_engine(units)) == 3


def test_surviving_element_rule_scales_below_cap():
    """2 位存活神无极给 2 点（未到上限时按存活数线性给）。"""
    units = [_psychic_unit(SURVIVING_RULE), make_unit(0, 2, 1, element="27"),
             make_unit(1, 9, 0)]
    assert _turn_gain(_engine(units)) == 2


def test_surviving_element_rule_ignores_other_elements():
    """非神无极（神光 25）不计入；只有神光时该回合 +0。"""
    units = [_psychic_unit(SURVIVING_RULE, element="25"),
             make_unit(0, 2, 1, element="25"), make_unit(0, 3, 2, element="25"),
             make_unit(1, 9, 0)]
    assert _turn_gain(_engine(units)) == 0


# ------------------------------------------- 3. 昆吾「四属性任一出手 +5」的属性过滤

KUNWU_TURN_RULE = [{"type": "回合内出手",
                    "filter": {"elements": ["23", "21", "22", "27"]}, "n": 5}]


def test_kunwu_turn_actor_rule_accepts_each_of_four_elements():
    """神火 23 / 神草 21 / 神水 22 / 神无极 27 任一出手都给 +5。"""
    for element in ("23", "21", "22", "27"):
        units = [_psychic_unit(KUNWU_TURN_RULE, element="23"),
                 make_unit(0, 2, 1, element=element), make_unit(1, 9, 0, element="25")]
        assert _turn_gain(_engine(units), actors=["0:2"]) == 5, element


def test_kunwu_turn_actor_rule_rejects_other_elements():
    """只有神光 25 出手时不给魂（昆吾的规则不覆盖神光）。"""
    units = [_psychic_unit(KUNWU_TURN_RULE, element="23"),
             make_unit(0, 2, 1, element="25"), make_unit(1, 9, 0, element="25")]
    assert _turn_gain(_engine(units), actors=["0:2"]) == 0


# --------------------------------------------------- 4. 伤害统计必须含「灵盾」


def test_damage_caliber_counts_shield_absorption():
    """同口径 = HP 伤害 + 灵盾吸收。只有灵盾吸收时也必须非 0。

    Wave7 §2.3 把黛安娜的「5.2×」算出来，就是因为只数了 `total_hp`、漏掉灵盾吸收；
    这一条防止口径退回「只数 HP」。数据取 bi_44757602869 #31/#32 真实两段（HP 伤害 0）。
    """
    attack = {"segments": [{"hp": 0, "shield": -598509}, {"hp": 0, "shield": -610085}]}
    assert _attack_total(attack) == 0
    assert _attack_shield(attack) == 1208594


def test_damage_caliber_sums_hp_and_shield_segments():
    """混合段：HP 与灵盾分别累加，口径互不吞并。"""
    attack = {"segments": [{"hp": -1000, "shield": -250}, {"hp": -500, "shield": 0}]}
    assert _attack_total(attack) == -1500
    assert _attack_shield(attack) == 250


# ------------------------------------------------- 5. 皮肤→本体 的处理器归属


def test_skin_inherits_base_handler_through_base_race_id():
    """昆吾皮肤 7564 靠 `base_race_id` 回退到本体 7560 的处理器（不能漏挂）。

    本波核对的 7 个皮肤（7214/7335/7721/7535/7564/6877/7596）都靠这条路径归属本体；
    带 `base_race_id` 时必须拿到本体处理器，不带时**不猜**（返回 None，由装配侧显式归一）。
    """
    registry = load_handlers()
    assert 7560 in registry
    assert handler_for({"race_id": 7560}, registry) is registry[7560]
    assert handler_for({"race_id": 7564, "base_race_id": 7560}, registry) is registry[7560]
    assert handler_for({"race_id": 7564}, registry) is None


# ------------------------------------------- 6. 官方快照：六族本体技能倍率（有快照时跑）


def test_audited_family_skill_multipliers_match_official_snapshot():
    """六族本体的普攻/超杀倍率逐条对齐官方快照（皮肤按同文本复制同一倍率）。

    `output/lingchu.json` 是快照；缺失时跳过（不在单测里下载资源）。
    """
    if not LINGCHU.exists():
        return
    data = json.loads(LINGCHU.read_text(encoding="utf-8"))
    skills = {}
    for spirit in data.get("spirits") or []:
        for skill in spirit.get("skills") or []:
            skills[(spirit.get("race_id"), str(skill.get("skill_id")))] = (skill.get("desc") or "")
    # (race, skill, 必须出现的倍率片段)
    cases = [
        (7560, "107560", "造成100%攻击伤害"),
        (7560, "207560", "造成100%攻击伤害"),
        (7532, "107532", "造成200%攻击伤害"),
        (7532, "207532", "造成400%攻击伤害"),
        (7580, "207580", "合计造成900%攻击伤害"),
        (7211, "107211", "造成200%攻击伤害"),
        (6874, "106874", "造成110%攻击伤害"),
        (6874, "206874", "造成220%攻击伤害"),
        (7213, "107213", None),
    ]
    checked = 0
    for race, skill_id, fragment in cases:
        desc = skills.get((race, skill_id))
        if desc is None:
            continue
        if fragment is not None:
            assert fragment in desc, (race, skill_id, desc[:80])
        checked += 1
    assert checked >= 6
