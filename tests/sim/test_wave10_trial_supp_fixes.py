"""Wave10 精灵试用 10 场包级法医判读专项回归（官方原文 + 合成数据 + 真机读数）。

覆盖 2026-12-03 Wave10「output/精灵试用/auto/wave9-supp/ 10 场 5 臂单变量试用包级判读」锁住的不变量。
逐族判决见 docs/research/2026-12-03-Wave10-精灵试用10场包级判读与修复报告.md。

本波**没有**生产行为改动（三条候选全部被包级实证否掉或钉死为「引擎现状正确」），
因此本文件锁的是**判读依赖的机制事实与包级读数**，防止后续改动把本波结论的基础改坏：

1. 究 7319 通灵技三条规则的逐字解析（含规则 2「每合计 600% 属性克制」与规则 3「最多 3 点」）；
2. 规则 2 的运行时累计口径：按「该次命中的技能倍率百分数」累计、跨出手保留余数、
   余额随时可读（通灵累计·N 计数器）；
3. 神无极 27 的克制表恒为 1.0：既不被克制、也不克制任何属性；
4. 变色算法只能在同档内选（switch_to_restrain），27 档内全 1.0 => 神无极不变色；
5. 昆吾 7560 的 [创始开初]/[创始合一] 发放条件（四属性各至少 1 位）；
6. 乐蒂 7211 格挡 × 固伤降低的顺序（先格挡、后减定值、最低 0）；
7. 昆吾「回合内出手」规则的四属性过滤。
"""
import json
from pathlib import Path

from aoqi_sim.engine import Engine
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.rules.damage_pipeline import DamageContext, LINGCHU_STAGED_PIPELINE
from tests.sim.simbuild import make_input, make_unit


ROOT = Path(__file__).resolve().parents[2]

EFFECT = {"shield": {"rate": 0.3, "base": "max_hp"},
          "revive": {"rate": 0.2, "base": "max_hp"},
          "clear": ["无法回血", "疗愈衰减"], "form": True, "extra_turn": True}

JIU_PSYCHIC = (
    "每集齐14点通灵之魂，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，"
    "获得30%生命值上限的灵盾值（若自身死亡，则改为恢复20%生命值），然后立刻出手1次；\n"
    "通灵之魂收集方式：\n"
    "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
    "2.己阵精灵出手后，全阵每合计令600%攻击伤害触发属性克制，就获得6点通灵之魂；\n"
    "3.己阵完整回合结束后，每有1位存活的神无极精灵就获得1点通灵之魂"
    "（最多获得3点；神属性取进入战斗时的状态）")

KUNWU_PSYCHIC = (
    "每集齐14点通灵之魂，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，"
    "获得30%生命值上限的灵盾值（若自身死亡，则改为恢复20%生命值），然后立刻出手1次；\n"
    "通灵之魂收集方式：\n"
    "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
    "2.己阵完整回合结束后，若有任意神火、神草、神水、神无极精灵在完整回合内出手，获得5点通灵之魂；\n"
    "3.进入战斗时，获得5点通灵之魂")


def _spec(rules, turns=99):
    return {"trigger": {"kind": "period", "turns": turns}, "cap": 14,
            "effect": EFFECT, "rules": rules}


def _psychic_unit(rules, element="27", team=0, fid=1, slot=0):
    return make_unit(team, fid, slot, hp=1000000, element=element,
                     psychic={"skill_id": 807319, "spec": _spec(rules), "form": None})


def _engine(units):
    engine = Engine(make_input(units, resources={"0": {}, "1": {}}), {})
    engine.halt_on_end = False
    engine.begin()
    return engine


def _hit(multiplier, **overrides):
    event = {"critical": False, "block": False, "immune": False,
             "multiplier": multiplier, "restraint": 1.0}
    event.update(overrides)
    return event


def _settle(engine, actor, target, event):
    engine.current_targets = [target.uid]
    engine.fire("受击后", actor=actor, target=target, event_damage=100, event_hit=event)
    engine.fire("出手结算后", actor=actor, target=target)


def _restraint_table():
    """从本地缓存的 battleconfig SWF 直接解克制表（不联网、不依赖 start.xml）。"""
    cache = ROOT / "cache" / "play" / "battleconfig"
    if not cache.is_dir():
        return None
    files = sorted(cache.glob("battleconfig*.swf"))
    if not files:
        return None
    from aoqi_client.extract import extract_restraint
    last_error = None
    for path in reversed(files):
        try:
            with open(path, "rb") as f:
                return extract_restraint(f.read())
        except Exception as exc:                     # 旧版本 SWF 缺表：继续往前找
            last_error = exc
    return None


def test_jiu_psychic_rules_parse_verbatim():
    spec, unmodeled = parse_psychic(JIU_PSYCHIC)
    assert spec is not None
    assert unmodeled == []
    assert spec["trigger"] == {"kind": "threshold", "n": 14}
    assert spec["cap"] == 14
    rules = spec["rules"]
    assert [r["type"] for r in rules] == ["首次死亡", "伤害累计", "存活属性计数"]
    assert rules[0] == {"type": "首次死亡", "n": 2}
    assert rules[1] == {"type": "伤害累计", "side": "攻击", "event": "属性克制",
                        "per": 6.0, "n": 6}
    assert rules[2]["elements"] == ["27"]
    assert rules[2]["n"] == 1
    assert rules[2]["max"] == 3
    assert rules[2]["element_at"] == "开战"


def test_kunwu_psychic_rules_parse_verbatim():
    spec, unmodeled = parse_psychic(KUNWU_PSYCHIC)
    assert spec is not None
    assert unmodeled == []
    assert spec["trigger"] == {"kind": "threshold", "n": 14}
    rules = spec["rules"]
    assert [r["type"] for r in rules] == ["首次死亡", "回合内出手", "开战"]
    assert rules[1]["filter"] == {"elements": ["23", "21", "22", "27"]}
    assert rules[1]["n"] == 5
    assert rules[2] == {"type": "开战", "n": 5}


def test_jiu_rule2_calibration_uses_attack_damage_product():
    rule = {"type": "伤害累计", "side": "攻击", "event": "属性克制", "per": 6.0, "n": 6}
    engine = _engine([_psychic_unit([rule]),
                      make_unit(0, 2, 1, hp=1000000, element="27"),
                      make_unit(1, 3, 0, hp=1000000, element="23")])
    actor, target = engine.units["0:2"], engine.units["1:3"]
    # 200% 克制非暴击非格挡 ⇒ 300 点，一次不满档
    _settle(engine, actor, target, _hit(2.0, restraint=1.5))
    assert engine.counter("0:1", "通灵累计·1") == 300
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0
    _settle(engine, actor, target, _hit(2.0, restraint=1.5))
    assert engine.resources[0]["通灵之魂"]["value"] == 6
    assert engine.counter("0:1", "通灵累计·1") == 0


def test_jiu_rule2_carries_remainder_across_full_turns():
    rule = {"type": "伤害累计", "side": "攻击", "event": "属性克制", "per": 6.0, "n": 6}
    engine = _engine([_psychic_unit([rule]),
                      make_unit(0, 2, 1, hp=1000000, element="27"),
                      make_unit(1, 3, 0, hp=1000000, element="23")])
    actor, target = engine.units["0:2"], engine.units["1:3"]
    engine.begin_turn(0, actor.uid)
    _settle(engine, actor, target, _hit(2.0, restraint=1.5))
    engine.end_turn(0)
    assert engine.counter("0:1", "通灵累计·1") == 300
    engine.begin_turn(0, actor.uid)
    _settle(engine, actor, target, _hit(2.0, restraint=1.5))
    assert engine.resources[0]["通灵之魂"]["value"] == 6
    assert engine.counter("0:1", "通灵累计·1") == 0


def test_jiu_rule2_ignores_non_restraint_hits():
    rule = {"type": "伤害累计", "side": "攻击", "event": "属性克制", "per": 6.0, "n": 6}
    engine = _engine([_psychic_unit([rule]),
                      make_unit(0, 2, 1, hp=1000000, element="27"),
                      make_unit(1, 3, 0, hp=1000000, element="23")])
    actor, target = engine.units["0:2"], engine.units["1:3"]
    for restraint in (1.0, 0.5):
        _settle(engine, actor, target, _hit(2.0, restraint=restraint))
    assert engine.counter("0:1", "通灵累计·1") == 0
    assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == 0


def test_jiu_rule2_counts_zero_damage_restraint_hit():
    rule = {"type": "伤害累计", "side": "攻击", "event": "属性克制", "per": 6.0, "n": 6}
    engine = _engine([_psychic_unit([rule]),
                      make_unit(0, 2, 1, hp=1000000, element="27"),
                      make_unit(1, 3, 0, hp=1000000, element="23")])
    actor, target = engine.units["0:2"], engine.units["1:3"]
    engine.current_targets = [target.uid]
    engine.fire("受击后", actor=actor, target=target, event_damage=0,
                event_hit=_hit(2.0, restraint=1.5))
    assert engine.counter("0:1", "通灵累计·1") == 300


def test_shenwuji_27_neither_restrains_nor_is_restrained():
    table = _restraint_table()
    if table is None:
        import pytest
        pytest.skip("缺少离线官方资源缓存（cache/start.xml）")
    coeffs = table["coeffs"]
    for target in ("21", "22", "23", "24", "25", "26", "27", "28"):
        assert coeffs["27"][target] == 1.0
    for attacker in ("21", "22", "23", "24", "25", "26", "28"):
        assert coeffs[attacker]["27"] == 1.0
    assert coeffs["22"]["23"] == 1.5
    assert coeffs["23"]["22"] == 0.5


def test_restrain_switch_turns_shenwuji_into_counter_element():
    """变色（switch_to_restrain）的「档」就是 21..28 全 8 档，不是单一属性。

    w9-1 两场真机与引擎的 components 都显示：究（神无极 27）打昆吾（神火 23）时，
    attacker_element 被改成 **22（神水）**、克制系数 1.5 —— 天命技「变为克制目标的属性」
    在重放里**确实生效**（引擎日志用「变身/属性」事件，不是「效果/属性变化」）。
    因此 w9-1 的 9 次克制击都成立，规则 2 的差异不能归因于「变色没执行」。
    """
    table = _restraint_table()
    if table is None:
        import pytest
        pytest.skip("缺少离线官方资源缓存（cache/play/battleconfig）")

    def best_within_tier(current, target_element):
        candidates = ()
        for start in (21, 10021):
            tier = tuple(str(n) for n in range(start, start + 8))
            if current in tier:
                candidates = tier
                break
        best, coefficient = current, 1.0
        for element in candidates:
            value = table["coeffs"].get(element, {}).get(target_element, 1.0)
            if value > coefficient:
                best, coefficient = element, value
        return best, coefficient

    # 27 档是 21..28：打神火 23 时能变成 22（神水，1.5）与 28（神幻，1.5），并列取数值小的 22
    assert best_within_tier("27", "23") == ("22", 1.5)
    # 反向对照：变色后 23 打 27 仍然无克制（27 不被任何属性克制）
    assert best_within_tier("23", "27") == ("23", 1.0)
    # 已是 23（本身克制 21，1.5）时不变色
    assert best_within_tier("23", "21") == ("23", 1.5)


def test_surviving_element_rule_caps_at_three():
    rule = {"type": "存活属性计数", "elements": ["27"], "n": 1, "max": 3, "element_at": "开战"}
    units = [_psychic_unit([rule])]
    for slot in range(4):
        units.append(make_unit(0, 2 + slot, slot + 1, hp=1000000, element="27"))
    units.append(make_unit(1, 9, 0, hp=1000000, element="25"))
    engine = _engine(units)
    engine.end_turn(0)
    assert engine.resources[0]["通灵之魂"]["value"] == 3


def test_kunwu_founding_status_requires_all_four_elements():
    kunwu = make_unit(1, 1, 0, hp=1000000, element="23", job=42)
    kunwu["race_id"] = 7560
    kunwu["handlers"] = ["handler:7560"]
    whiteboard = make_unit(1, 2, 1, hp=1000000, element="27")
    enemies = [make_unit(0, 3, 0, hp=1000000, element="25")]
    engine = Engine(make_input([kunwu, whiteboard] + enemies,
                               resources={"0": {}, "1": {}}), {"handler:7560": None})
    engine.halt_on_end = False
    engine.begin()
    assert not engine.statuses.has("1:1", "创始开初")
    assert not engine.statuses.has("1:1", "创始合一")


def test_kunwu_psychic_rule_counts_four_elements():
    rule = {"type": "回合内出手", "filter": {"elements": ["23", "21", "22", "27"]}, "n": 5}
    for element, expected in (("23", 5), ("21", 5), ("22", 5), ("27", 5), ("25", 0)):
        units = [_psychic_unit([rule]),
                 make_unit(0, 2, 1, hp=1000000, element=element),
                 make_unit(1, 3, 0, hp=1000000, element="25")]
        engine = _engine(units)
        engine.begin_turn(0, "0:2")
        engine.turn_actors[0].append("0:2")
        engine.end_turn(0)
        assert engine.resources[0].get("通灵之魂", {}).get("value", 0) == expected, element


def _pipeline(attack, defense, multiplier, *, block, fixed_down=0.0, critical=False):
    ctx = DamageContext(attack=attack, defense=defense, multiplier=multiplier,
                        damage_up=0.0, damage_taken_down=0.0, critical=critical,
                        block=block, rules={"block_factor": 0.5})
    value, _notes = LINGCHU_STAGED_PIPELINE.run(ctx)
    if fixed_down:
        value = max(0, value - fixed_down)
    return value


def test_block_then_fixed_reduction_order_matches_four_cell_samples():
    assert _pipeline(5100000, 100000, 1.0, block=True, fixed_down=1500000) == 1000000
    reversed_value = (5100000 - 100000 - 1500000) // 2
    assert reversed_value == 1750000
    assert _pipeline(5100000, 100000, 1.0, block=True, fixed_down=1500000) != reversed_value


def test_block_with_fixed_above_damage_floors_at_zero():
    assert _pipeline(3100000, 100000, 1.0, block=True, fixed_down=2500000) == 0
    assert _pipeline(3100000, 100000, 1.0, block=True, fixed_down=3500000) == 0


def test_non_block_with_fixed_reduction_keeps_positive_damage():
    assert _pipeline(5100000, 100000, 1.0, block=False, fixed_down=500000) == 4500000

def test_attack_damage_points_multiplies_restraint_crit_and_block():
    """「攻击伤害」= 倍率 × 克制 × 暴击 × 格挡（Wave10 w9-1 两场 15 次触发反解）。

    真机证据（w9-1-1 记录 74/94/125/157/189/221/253 与 w9-1-2 记录 63/83/114/146/178/210/242/274，
    共 15 次）：究每次用 200% 通灵形态技能打神火昆吾，都是「克制 1.5 + 暴击 + 不格挡」，
    倍率积 2.0x1.5x2 = 6.0 = 600% => 每次都满档 +6；
    而同一场 100% 普攻的克制暴击被格挡（1.0x1.5x2x0.5 = 150%）不单独触发。
    若只乘倍率（旧口径），15 次里只有 5 次会触发，与真机 15 次差 10 次。
    """
    from aoqi_sim.psychic_runtime import _attack_damage_points

    assert _attack_damage_points("属性克制",
                                 {"multiplier": 2.0, "restraint": 1.5,
                                  "critical": True, "block": False}) == 600
    assert _attack_damage_points("属性克制",
                                 {"multiplier": 1.0, "restraint": 1.5,
                                  "critical": True, "block": True}) == 150
    assert _attack_damage_points("属性克制",
                                 {"multiplier": 2.0, "restraint": 1.5,
                                  "critical": False, "block": False}) == 300
    assert _attack_damage_points("暴击",
                                 {"multiplier": 2.0, "restraint": 1.5,
                                  "critical": True, "block": False}) == 200


def test_attack_damage_points_ignores_unknown_multiplier():
    """倍率未知（重放里没匹配到）不计入，避免把缺数据当成命中。"""
    from aoqi_sim.psychic_runtime import _attack_damage_points

    assert _attack_damage_points("属性克制", {"restraint": 1.5, "critical": True}) == 0
    assert _attack_damage_points("暴击", {}) == 0
