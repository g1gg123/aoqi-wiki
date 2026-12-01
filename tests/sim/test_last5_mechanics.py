# -*- coding: utf-8 -*-
"""灵初最后五只的机制测试（合成数据，逐条对应规格 `2026-10-08-最后五只与奇迹修正机制规格.md` 的证据）。

伴生单位（克隆体、异灵，第二节）、变身为某单位（第三节 B1/B2）、圣剑形态（第四节）。
单位的技能与天命用真实原文装配（`last5_real_texts`），战斗状态用合成的面板与位置。
"""
import os

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.rules.order import queue_members
from aoqi_sim.skills import parse_skill
from aoqi_sim.status import Status
from tests.sim.last5_real_texts import REAL_TEXTS
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGINS = {}
PLUGINS.update(load_dir(os.path.join(ROOT, "plugins", "entries")))
PLUGINS.update(load_dir(os.path.join(ROOT, "plugins", "spirits")))
TABLE = {"coeffs": {"21": {"21": 1, "22": 1.3, "23": 1.3}, "22": {"21": 0.7, "22": 1, "23": 1.3},
                    "10021": {"10022": 1.3}}, "weak": 0.7, "strong": 1.3}
JOB_ATTACK = 22        # 神攻（图鉴 job 个位 2）
JOB_SPEED = 21         # 神速（个位 1）
JOB_BALANCE = 23       # 神平衡（个位 3）


def engine(units, **scene):
    scene.setdefault("restraint", TABLE)
    eng = Engine(make_input(units, **scene), PLUGINS, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    return eng


def assembled(race, team, slot, fid, **extra):
    """按附录原文装配一只单位：技能号按图鉴约定（普攻 1xxxxx、超杀 2xxxxx），再整段装配（含异灵模板）。"""
    texts = REAL_TEXTS[race]
    unit = make_unit(team, fid, slot, race_id=race, base_race_id=race, **extra)
    unit["skills"]["normal"]["id"] = 100000 + race
    unit["skills"]["ultimate"]["id"] = 200000 + race
    for kind in ("normal", "ultimate"):
        parsed = parse_skill(texts[kind])
        unit["skills"][kind].update(parsed["attack"] or {})
        unit["skills"][kind]["clauses"] = parsed["clauses"]
        if parsed.get("alter") is not None:
            unit["skills"][kind]["alter"] = parsed["alter"]
    assemble_unit(unit, texts["legend"], PLUGINS, ())
    return unit


def act(eng, uid, kind):
    """一次出手（不经过回合循环）：按 skill_for 取技能，并处理出手后排队的额外出手，与 _play_round 一致。"""
    unit = eng.units[uid]
    start = len(eng.log)
    eng.execute(unit, kind, eng.skill_for(unit, kind))
    eng._drain_extra()
    return eng.log[start:]


def morph_engine_with_souls():
    """变身测试用：敌阵有 10 点通灵之魂，便于验证「出手后降低敌阵 2 点」。"""
    owner = assembled(6658, 0, 0, 1, hp=5000, pa=1000, pd=800, ma=900, md=700, element="23")
    noya = make_unit(1, 6, 6, race_id=7266, base_race_id=7266, hp=10 ** 9, job=JOB_ATTACK, element="22",
                     skills={"normal": {"id": 107266, "multiplier": 2.0},
                             "ultimate": {"id": 207266, "multiplier": 2.2, "count": 2}})
    return engine([owner, noya], resources={"0": {}, "1": {"通灵之魂": {"value": 10, "max": None}}})


def states(eng, *specs):
    """开战后的战斗状态对象（UnitState）：辅助函数里的规格字典按 uid 换成状态对象。"""
    return [eng.units[spec["uid"]] for spec in specs]


def events(log, **match):
    return [e for e in log if all(e.get(k) == v for k, v in match.items())]


def has_source(log, prefix):
    return [e for e in log if str(e.get("source", "")).startswith(prefix)]


# ---- 以撒 6777：克隆体（规格第二节 A1）----

def clone_engine(extra_owner=None):
    """以撒在 4 号格（第二横排）；同横排的敌方：1 号格的极（纵深最浅，应被克隆）、7 号格的极（纵深更深）；
    3 号格的极在别的横排，不应被选中。"""
    owner = assembled(6777, 0, 4, 1, hp=5000, pa=1000, pd=800, ma=900, md=700, **(extra_owner or {}))
    ally = make_unit(0, 2, 0, hp=1000)
    ji = make_unit(1, 9, 1, race_id=7532, base_race_id=7532, hp=8000, plugins=["精灵:7532:极"],
                   skills={"normal": {"id": 107532, "multiplier": 2.0},
                           "ultimate": {"id": 207532, "multiplier": 2.0}})
    far = make_unit(1, 8, 7, race_id=7532, base_race_id=7532, hp=8000, skills=dict(ji["skills"]))
    other = make_unit(1, 7, 3, race_id=7532, base_race_id=7532, hp=8000, skills=dict(ji["skills"]))
    eng = engine([owner, ally, ji, far, other])
    return (eng,) + tuple(states(eng, owner, ji))


def test_clone_copies_front_enemy_of_same_row_with_owner_panel():
    """克隆同横排（slot % 3）纵深最浅的敌方精灵；面板取以撒的，技能取被克隆者的（207532）。"""
    eng, owner, ji = clone_engine()
    clone = eng.units["0:1#克隆"]
    assert clone.spec["relation"] == {"kind": "克隆", "owner": owner.uid, "source": ji.uid}
    assert clone.spec["skills"]["ultimate"]["id"] == 207532
    assert clone.spec["panel"] == owner.spec["panel"]
    assert clone.max_hp == owner.max_hp
    assert clone in queue_members(eng.units.values())          # 克隆体在常规队列里正常出手


def test_clone_attack_kind_follows_source():
    """克隆体的攻击类型跟随被克隆者，数值取以撒面板对应的攻击（精灵试用 trial-35：克隆物理的阿特拉斯 4 种情况逐点相等）。"""
    from aoqi_sim.damage import clone_attack_kind
    assert clone_attack_kind({"panel": {"超物攻": 2, "超魔攻": 1}}) == "物"
    assert clone_attack_kind({"panel": {"超物攻": 1, "超魔攻": 2}}) == "魔"
    assert clone_attack_kind({"job": "24"}) == "物" and clone_attack_kind({"job": "29-33"}) == "魔"
    eng, owner, ji = clone_engine()
    assert eng.units["0:1#克隆"].spec.get("attack_kind") == clone_attack_kind(ji.spec)


def test_clone_placed_at_owner_plus_one_wrapping():
    """克隆落在「本体 slot + 1 起、越界回绕」的首个空位：己阵占用 0 与 4，本体在 4，故落 5。

    2026-12-01 口径（Phase 2 全量实证：22 组真实战报克隆事件 22/22 命中）：旧断言「最靠前空位」
    在 23 场 PVP 上 0/22。这里同步成实测规则，保留原用例的其余语义。
    """
    eng, owner, ji = clone_engine()
    assert eng.units["0:1#克隆"].slot == 5


def test_only_strongest_of_same_race_clones():
    """同时上阵多位以撒时，只有极限战斗力最高的一位克隆。"""
    weak = assembled(6777, 0, 5, 3, hp=5000, power_max=50)
    strong = assembled(6777, 0, 4, 1, hp=5000, power_max=100)
    ji = make_unit(1, 9, 1, race_id=7532, base_race_id=7532, hp=8000,
                   skills={"normal": {"id": 107532, "multiplier": 2.0}, "ultimate": {"id": 207532, "multiplier": 2.0}})
    eng = engine([strong, weak, ji])
    clones = [u for u in eng.units.values() if (u.spec.get("relation") or {}).get("kind") == "克隆"]
    assert [c.spec["relation"]["owner"] for c in clones] == [strong["uid"]]


def test_clone_of_ji_takes_virtual_element_contract_shield():
    """克隆极：带虚拟契约元素极 7396，超杀拿自身 200% 基础生命灵盾（不变身、不拿连携）。"""
    eng, owner, ji = clone_engine()
    clone = eng.units["0:1#克隆"]
    assert clone.spec["virtual_contract"] == 7396
    before = clone.shield
    act(eng, clone.uid, "ultimate")
    assert clone.shield - before == 2 * 5000                 # 基础生命 = 以撒的面板生命 5000


def test_clone_shield_from_owner_ultimate_then_owner_when_clone_dead():
    """以撒超杀：克隆体存活时令克隆体获得自身 60% 基础生命的灵盾；克隆体死亡则改为令自身获得。"""
    eng, owner, ji = clone_engine()
    clone = eng.units["0:1#克隆"]
    act(eng, owner.uid, "ultimate")
    assert clone.shield == 3000 and owner.shield == 0
    clone.alive, clone.hp = False, 0
    act(eng, owner.uid, "ultimate")
    assert owner.shield == 3000


def test_clone_wound_destroys_source_then_stops_after_source_dies():
    """[造物之力]：克隆体每次受到攻击后，令克隆对象受到克隆体 50% 双攻最大值的毁灭伤害；克隆对象死后不再触发。"""
    eng, owner, ji = clone_engine()
    clone = eng.units["0:1#克隆"]
    eng.strike(ji.uid, clone.uid, 1.0, "测试")
    assert has_source(eng.log, "插件 词条:造物之力")
    assert all(e.get("target") == ji.uid for e in has_source(eng.log, "插件 词条:造物之力")
               if e.get("type") == "伤害")
    ji.alive, ji.hp = False, 0
    mark = len(eng.log)
    eng.strike(ji.uid, clone.uid, 1.0, "测试")
    assert not has_source(eng.log[mark:], "插件 词条:造物之力")


# ---- 秩序 6855：异灵（规格第二节 A2）----

def alien_engine():
    owner = assembled(6855, 0, 2, 1, hp=5000, pa=1000, pd=800, ma=900, md=700)
    ally = make_unit(0, 2, 0, hp=3000)
    enemy = make_unit(1, 9, 0, hp=10 ** 9, element="22")
    eng = engine([owner, ally, enemy])
    return (eng,) + tuple(states(eng, owner, ally))


def test_alien_created_on_owner_cell_and_not_in_queue():
    """异灵与秩序同格（不占新格），relation 为异灵，不进常规队列。"""
    eng, owner, ally = alien_engine()
    alien = eng.units["0:1#异灵"]
    assert alien.spec["relation"] == {"kind": "异灵", "owner": owner.uid}
    assert alien.slot == owner.slot
    assert alien not in queue_members(eng.units.values())


def test_replay_sync_ignores_zero_hp_of_alien_in_target_listing():
    """战报把同格异灵列在目标列表里时生命记为 0（与同格神使同一种表示），重放同步不能因此判它死亡。"""
    from aoqi_sim.replay import _sync
    eng, owner, ally = alien_engine()
    alien = eng.units["0:1#异灵"]
    hp = alien.hp
    _sync(eng, alien.uid, {"ahp": 0, "ashp": 0, "avg": 0}, [], "测试")
    assert alien.alive and alien.hp == hp


def test_alien_is_not_an_attack_target():
    """异灵不会被选为攻击目标（trial-32-D 白板两次都没选它）。"""
    eng, owner, ally = alien_engine()
    alien = eng.units["0:1#异灵"]
    assert not eng._attackable(alien)
    assert eng._attackable(owner)


def test_alien_inherits_owner_progression_and_entry_plugins():
    """异灵继承秩序的养成插件与天命词条（如[固伤提升·1200]），不继承秩序自己的精灵插件、技能子句、[异灵超杀]
    与[灵初被动]（精灵试用 trial-35：异灵破击率、固伤提升、随机增伤都与秩序一致；2026-11-06 第九轮 t20：
    异灵不是灵初，打满气势目标 +50 的 64 条 0 反例）。"""
    eng, owner, ally = alien_engine()
    pid = lambda item: item if isinstance(item, str) else item.get("id")
    owner_ids = [pid(x) for x in owner.spec["plugins"]]
    alien_ids = [pid(x) for x in eng.units["0:1#异灵"].spec["plugins"]]
    expected = [x for x in owner_ids if x.startswith(("星神:", "元魂:", "星轮:", "词条:"))
                and x not in ("词条:异灵超杀", "词条:灵初被动")]
    assert expected and all(x in alien_ids for x in expected)
    assert "词条:异灵超杀" not in alien_ids
    assert "词条:灵初被动" not in alien_ids
    assert "词条:灵初被动" in owner_ids
    assert not any(x.startswith(("精灵:", "子句:6855")) for x in alien_ids)


def test_alien_uses_alter_skills_and_targets_lowest_health():
    """异灵技能取「异灵：」原文：普攻 100%，超杀 3 位生命值最少 110% 并带降魂。"""
    eng, owner, ally = alien_engine()
    ultimate = eng.units["0:1#异灵"].spec["skills"]["ultimate"]
    assert ultimate["count"] == 3 and ultimate["multiplier"] == 1.1
    assert ultimate["target_rule"] == {"kind": "生命值最少"}


def test_alien_ultimate_follows_first_owner_action_and_keeps_vigour():
    """秩序首次出手后获得 1 次[异灵超杀]，异灵随即超杀（排在该出手之后），不消耗异灵自己的气势。"""
    eng, owner, ally = alien_engine()
    alien = eng.units["0:1#异灵"]
    alien.vigour = 77
    log = act(eng, owner.uid, "normal")
    owner_actions = [i for i, e in enumerate(log) if e.get("type") == "出手" and e.get("actor") == owner.uid]
    alien_actions = [i for i, e in enumerate(log) if e.get("type") == "出手" and e.get("actor") == alien.uid]
    assert len(alien_actions) == 1 and alien_actions[0] > owner_actions[0]
    assert log[alien_actions[0]]["extra"] == "异灵超杀"
    assert alien.vigour == 77
    assert eng.statuses.get(owner.uid, "异灵超杀") is None        # 消耗掉唯一的一次


def test_alien_gets_second_ultimate_after_three_team_turns_once_per_turn():
    """3 个己阵完整回合后再获得 1 次[异灵超杀]；同一己阵完整回合内最多触发 1 次。"""
    eng, owner, ally = alien_engine()
    for _ in range(3):
        eng.end_turn(0)
    assert eng.statuses.get(owner.uid, "异灵超杀").charges == 1
    eng.add_status(owner.uid, Status("异灵超杀", "测试", charges=1, tags=("灵初",)), "测试")
    log = act(eng, ally.uid, "normal") + act(eng, ally.uid, "normal")
    assert len([e for e in log if e.get("type") == "出手" and e.get("extra") == "异灵超杀"]) == 1


# ---- 星冕圣王 6658：变身为敌方精灵（规格第三节 B1）----

def morph_engine(enemy_row=None):
    owner = assembled(6658, 0, 0, 1, hp=5000, pa=1000, pd=800, ma=900, md=700, element="23")
    noya = make_unit(1, 6, 6, race_id=7266, base_race_id=7266, hp=10 ** 9, job=JOB_ATTACK, element="22",
                     skills={"normal": {"id": 107266, "multiplier": 2.0},
                             "ultimate": {"id": 207266, "multiplier": 2.2, "count": 2}})
    balance = make_unit(1, 7, 3, race_id=7000, base_race_id=7000, hp=10 ** 9, job=JOB_BALANCE, element="22")
    row_other = make_unit(1, 8, 1, race_id=7001, base_race_id=7001, hp=10 ** 9, job=JOB_ATTACK, element="22")
    enemies = [noya, balance, row_other] if enemy_row is None else enemy_row
    eng = engine([owner] + enemies)
    return (eng, eng.units[owner["uid"]], eng.units.get(noya["uid"]))


def test_morph_target_is_last_god_attack_or_speed_in_same_row():
    """目标：敌阵与自身同横排纵深最大的神攻或神速（这里是 6 号格的诺亚，神平衡 3 号格不算）。"""
    eng, owner, noya = morph_engine()
    act(eng, owner.uid, "ultimate")
    assert eng.statuses.get(owner.uid, "变身").params["source"] == noya.uid


def test_morph_falls_back_to_attack_target_when_no_match():
    """同横排没有神攻/神速时变身为本次攻击目标（这里唯一的敌人是神平衡，也是攻击目标）。"""
    balance = make_unit(1, 7, 3, race_id=7000, base_race_id=7000, hp=10 ** 9, job=JOB_BALANCE, element="22")
    eng, owner, _ = morph_engine(enemy_row=[balance])
    act(eng, owner.uid, "ultimate")
    assert eng.statuses.get(owner.uid, "变身").params["source"] == balance["uid"]


def test_morph_then_link_uses_source_skill_and_reverts_at_round_end():
    """变身后获得气势 100 与 1 次[连携]：连携立即以诺亚的超杀（207266）出手，本大回合结束变回。"""
    eng, owner, noya = morph_engine()
    log = act(eng, owner.uid, "ultimate")
    skill_ids = [e["skill_id"] for e in events(log, type="出手", actor=owner.uid)]
    assert skill_ids == [206658, 207266]                     # 本体超杀 → 连携（来源诺亚的超杀）
    assert eng.skill_for(owner, "ultimate")["id"] == 207266
    eng.end_round()
    assert eng.skill_for(owner, "ultimate")["id"] == 206658
    assert not eng.statuses.has(owner.uid, "变身")


def test_morph_element_change_and_psychic_drain_while_morphed():
    """变身期间（天命第 2 句）：每次出手前变为克制首位攻击目标的属性，出手后降低敌阵 2 点通灵之魂。"""
    eng = morph_engine_with_souls()
    owner, noya = eng.units["0:1"], eng.units["1:6"]
    act(eng, owner.uid, "ultimate")                            # 超杀变身，连携用诺亚的超杀
    before = eng.resources[1]["通灵之魂"]["value"]
    log = act(eng, owner.uid, "normal")                        # 变身期间的普攻：变色并降魂
    assert events(log, effect="属性变化", unit=owner.uid)
    assert eng.resources[1]["通灵之魂"]["value"] == before - 2


def test_morph_own_ultimate_effect_limited_once_per_round():
    """「上述所有效果每个大回合仅触发1次，且无法被变身精灵使用」：同一大回合第二次超杀不再变身。"""
    eng, owner, noya = morph_engine()
    act(eng, owner.uid, "ultimate")
    eng.end_morph(owner.uid, "测试")                          # 模拟已变回本体，但仍在本大回合内
    log = act(eng, owner.uid, "ultimate")
    assert not events(log, type="变身")


def test_star_crown_removes_block_power_of_same_row_enemy_and_gives_link_reserve():
    """[星冕之力]：己阵完整回合结束后，同横排格挡之力最多的敌人减少 400；不足 400 时自身获得 1 次[连携储备]。"""
    eng, owner, noya = morph_engine()
    balance = eng.units["1:7"]
    eng.add_counter(balance.uid, "格挡之力", 500, "测试")
    eng.end_turn(0)
    assert eng.counter(balance.uid, "格挡之力") == 100
    assert not eng.statuses.has(owner.uid, "连携储备")
    eng.end_turn(0)
    assert eng.counter(balance.uid, "格挡之力") == 0
    assert eng.statuses.get(owner.uid, "连携储备") is not None


# ---- 黯轨巡弋 7152：死后令己阵下 1 位变身（规格第三节 B2）----

def dark_engine(owner_slot=3, ally_slots=(5,)):
    owner = assembled(7152, 0, owner_slot, 1, hp=5000, pa=1000, pd=800, ma=900, md=700)
    allies = [make_unit(0, 10 + index, slot, hp=3000, skills={"normal": {"id": 100100, "multiplier": 1.0},
                                                             "ultimate": {"id": 200100, "multiplier": 2.0}})
              for index, slot in enumerate(ally_slots)]
    enemy = make_unit(1, 9, 0, hp=10 ** 9, element="22", job=JOB_SPEED)
    eng = engine([owner] + allies + [enemy])
    return (eng, states(eng, owner)[0], states(eng, *allies))


def die(eng, owner, killer_uid="1:9"):
    owner.alive, owner.hp = False, 0
    eng.fire("首次死亡", actor=eng.units[killer_uid], target=owner)


def test_death_transforms_next_alive_ally_by_slot_order():
    """首次死亡：格子编号往后找的下一位存活精灵变身，并获得 1 次[连携储备]与 1 次[回气储备]。"""
    eng, owner, allies = dark_engine(owner_slot=3, ally_slots=(5, 1))
    die(eng, owner)
    target = allies[0]                                          # 格子 5（3 号格之后最近的存活）
    assert eng.statuses.get(target.uid, "变身").params["source"] == owner.uid
    assert eng.statuses.has(target.uid, "连携储备") and eng.statuses.has(target.uid, "回气储备")
    assert not eng.statuses.has(allies[1].uid, "变身")


def test_death_wraps_around_to_front_when_no_later_slot():
    """没有格子编号更大的存活精灵时从格子 0 继续往后找（待验证）。"""
    eng, owner, allies = dark_engine(owner_slot=8, ally_slots=(1,))
    die(eng, owner)
    assert eng.statuses.get(allies[0].uid, "变身").params["source"] == owner.uid


def test_transformed_ally_uses_source_skill_until_its_action_ends_then_link_uses_own():
    """苍芜变身后的第一次出手用 7152 的超杀（207152），出手结束即变回；连携储备的连携用自己的超杀。"""
    eng, owner, allies = dark_engine(owner_slot=3, ally_slots=(5,))
    die(eng, owner)
    ally = allies[0]
    own_ultimate = ally.spec["skills"]["ultimate"]["id"]
    log = act(eng, ally.uid, "ultimate")
    ids = [e["skill_id"] for e in events(log, type="出手", actor=ally.uid)]
    assert ids[0] == 207152 and ids[-1] == own_ultimate
    assert not eng.statuses.has(ally.uid, "变身")
    assert eng.statuses.has(eng.units["1:9"].uid, "灵力枷锁")   # 变身用的超杀同样触发 7152 的分档（#63）


def test_dark_tier_first_ultimate_binds_latch_on_target():
    """超杀分档「第1次」：本大回合第 1 次超杀后，目标获得[灵力枷锁]（持续1次出手，可消耗264点[抵抗之力]无效）。"""
    eng, owner, allies = dark_engine()
    act(eng, owner.uid, "ultimate")
    enemy = eng.units["1:9"]
    latch = eng.statuses.get(enemy.uid, "灵力枷锁")
    assert latch is not None and latch.duration == {"unit": "出手", "left": 1}


def test_dark_normal_prefers_actionable_enemy():
    """「优先攻击1位可以行动的精灵」：没有无法行动状态的敌人优先（前排的被灵力枷锁锁住，改打后排的）。"""
    owner = assembled(7152, 0, 3, 1, hp=5000)
    front = make_unit(1, 8, 0, hp=10 ** 9, element="22")          # 同横排、纵深最浅，平时的默认目标
    back = make_unit(1, 9, 6, hp=10 ** 9, element="22")
    eng = engine([owner, front, back])
    owner, front, back = states(eng, owner, front, back)
    assert eng.pick_target(owner, owner.spec["skills"]["normal"]) == front.uid
    eng.add_status(front.uid, Status("灵力枷锁", "测试", duration={"unit": "出手", "left": 1}, tags=("灵初",)), "测试")
    assert eng.pick_target(owner, owner.spec["skills"]["normal"]) == back.uid


# ---- 神剑重锋 7434：圣剑形态（规格第四节）----

def dragon_engine():
    owner = assembled(7434, 0, 0, 1, hp=5000, pa=1000, pd=800, ma=900, md=700)
    ally = make_unit(0, 2, 1, hp=3000)
    enemy = make_unit(1, 9, 0, hp=10 ** 9, element="22")
    eng = engine([owner, ally, enemy])
    return (eng,) + tuple(states(eng, owner, ally, enemy))


def test_dragon_ultimate_turns_to_permanent_sword_form_and_links_into_it():
    """超杀（非形态）：永久变为圣剑形态，并获得 1 次[回气储备]与 1 次[连携]，连携立即以形态技能 207435 出手。"""
    eng, owner, ally, enemy = dragon_engine()
    log = act(eng, owner.uid, "ultimate")
    form = eng.statuses.get(owner.uid, "圣剑形态")
    assert form is not None and form.duration is None
    assert form.params == {"no_attack": 1, "form_skill_offset": 1}
    assert [e["skill_id"] for e in events(log, type="出手", actor=owner.uid)] == [207434, 207435]


def test_dragon_form_assists_highest_vigour_ally_and_does_not_attack():
    """圣剑形态：普攻 107435 只辅助己阵气势最高的一位（[暴击蓄力·50%]），超杀 207435 给 [暴击蓄力·100%]，都不攻击。"""
    eng, owner, ally, enemy = dragon_engine()
    act(eng, owner.uid, "ultimate")                             # 形态 207435 的 100% 辅助在连携中发生
    assert eng.statuses.get(ally.uid, "暴击蓄力").params["value"] == 1.0
    log = act(eng, owner.uid, "normal")
    assert [e["skill_id"] for e in events(log, type="出手", actor=owner.uid)] == [107435]
    assert not events(log, type="伤害", actor=owner.uid)
    assert sorted(s.params["value"] for s in eng.statuses.get_all(ally.uid, "暴击蓄力")) == [0.5, 1.0]


def test_dragon_nonform_ultimate_does_not_assist_by_clause():
    """圣剑形态的辅助子句只在形态技能出手时生效：207434（非形态）出手本身不给 [暴击蓄力]。"""
    eng, owner, ally, enemy = dragon_engine()
    eng.execute(owner, "ultimate", eng.skill_for(owner, "ultimate"))
    assert not eng.statuses.has(ally.uid, "暴击蓄力")


def test_dragon_form_ultimate_still_heals_lowest_two_allies():
    """形态超杀（207435）照常执行原超杀的「令己阵生命值最低的2位精灵恢复自身30%基础生命值上限的生命值」。"""
    eng, owner, ally, enemy = dragon_engine()
    act(eng, owner.uid, "ultimate")                             # 进入形态（连携已用形态超杀出手）
    owner.hp = 1000
    ally.hp = 2000
    act(eng, owner.uid, "ultimate")                             # 形态超杀：不攻击，只回血
    assert owner.hp == 1000 + 1500 and owner.hp > ally.hp - 1000
