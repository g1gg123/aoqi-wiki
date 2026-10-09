# -*- coding: utf-8 -*-
"""灵初奇迹五王机制（规格第一节证据与第二、三节）：段序、共缔、额外效果次数 c、各奇迹效果、气势、连打串、重放。

五王按真实原文装配（tests/sim/miracle_real_texts.py）；蜜蕊可 7282 没有附录原文，只作为奇迹团队成员（标签）参与。
战斗用白板敌人（hp 很大，不会中途结束）。
"""
import pytest

from aoqi_sim import miracle
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import _add_noah_hero_skill
from aoqi_sim.plugins import load_dir
from aoqi_sim.replay import replay
from aoqi_sim.skills import parse_skill, split_clauses
from aoqi_sim.status import Status
from tests.sim.miracle_real_texts import REAL_TEXTS
from tests.sim.simbuild import make_input, make_unit

ALL_PLUGINS = load_dir("plugins")
ENTRY_PLUGINS = load_dir("plugins/entries")
# 测试用的最小克制表：属性 23 克制 22 时可以变为 21（自身档内）
TABLE = {"coeffs": {"21": {"22": 1.5}}, "weak": 0.8, "strong": 1.2}
TIANSHENG, NUOYA, ARUI, MIRUI, LONGYAN, XIUER = 7271, 7266, 7272, 7282, 7269, 7268


def _king(race, slot, hp=10 ** 7, pa=1000, element="21", team=0):
    """一只按真实原文装配的五王：普攻骨架来自原文，超杀按句拆开（由奇迹机制覆盖），天命挂上插件。"""
    texts = REAL_TEXTS[race]
    unit = make_unit(team, race, slot, hp=hp, pa=pa, pd=100, md=100, race_id=race, base_race_id=race,
                     element=element)
    unit["skills"]["normal"] = {"id": 100000 + race, "multiplier": 2.0, "count": 1, "clauses": []}
    unit["skills"]["normal"].update(parse_skill(texts["normal"])["attack"] or {})
    unit["skills"]["ultimate"] = {"id": 200000 + race, "multiplier": 1.0, "count": 1,
                                  "clauses": split_clauses(texts["ultimate"])}
    assemble_unit(unit, texts["legend"], set(ENTRY_PLUGINS), ())
    return unit


def _mirui(slot, hp=10 ** 7, element="21"):
    """蜜蕊可：奇迹团队成员（标签），没有奇迹、没有附录原文，只参与选人。"""
    unit = make_unit(0, MIRUI, slot, hp=hp, race_id=MIRUI, base_race_id=MIRUI, element=element)
    unit["tags"] = [miracle.TEAM_TAG]
    return unit


def _enemy(hp=10 ** 9, element="22"):
    return make_unit(1, 9, 0, hp=hp, pa=10, pd=0, md=0, race_id=1, base_race_id=1, element=element)


def _five(hp=10 ** 7, nuoya_hp=None, arui_hp=None, element="21"):
    """帝释天、诺亚、阿瑞斯、蜜蕊可、龙炎、修尔 + 白板敌人（与规格第一节阵容一致）。"""
    return [_king(TIANSHENG, 0, hp=hp, element=element),
            _king(NUOYA, 1, hp=nuoya_hp or hp, element=element),
            _king(ARUI, 2, hp=arui_hp or hp, element=element),
            _mirui(3, hp=hp, element=element),
            _king(LONGYAN, 4, hp=hp, element=element),
            _king(XIUER, 5, hp=hp, element=element),
            _enemy()]


def _engine(units, restraint=TABLE):
    eng = Engine(make_input(units, restraint=restraint), dict(ALL_PLUGINS), handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    eng.begin_round(1)
    return eng


def _act(eng, race, team=0):
    """让该精灵执行一次超杀（不经队列）：返回本次的奇迹段 [(奇迹名, c)] 与日志起点。"""
    u = eng.units["%d:%d" % (team, race)]
    start = len(eng.log)
    eng.execute(u, "ultimate", u.spec["skills"]["ultimate"])
    segments = [(e["miracle"], e["extra"]) for e in eng.log[start:] if e.get("type") == "奇迹段"]
    return segments, start


def _next_round(eng):
    eng.end_round()
    eng.begin_round(eng.round + 1)


# ---- 额外效果次数 c 与段技能（规格第一节第 5 条、第二节第 3 条，纯函数）----

@pytest.mark.parametrize("index,total,name,own,held,expected", [
    (0, 1, "星", "星", 1, 1),          # 只有一段：首末同段只算 1 次
    (0, 2, "星", "光", 2, 1),          # 首段、非自己的
    (1, 2, "光", "光", 2, 1),          # 末段、自己的、种类不够 4
    (3, 4, "炎", "炎", 4, 2),          # 第 1 大回合龙炎：末段 + 自己的且 ≥4 种
    (3, 5, "炎", "炎", 5, 1),          # 第 2 大回合龙炎：非首末的自己的
    (1, 5, "光", "星", 5, 0),          # 非首末的他人的
    (4, 5, "影", "影", 5, 2),          # 修尔：末段 + 自己的
    (2, 5, "灵", "灵", 3, 0),          # 非首末、种类 < 4 的自己的
])
def test_extra_count(index, total, name, own, held, expected):
    assert miracle.extra_count(index, total, name, own, held) == expected


def test_build_segment_skill_keeps_caster_id_and_takes_source_skeleton():
    base = {"id": 207269, "multiplier": None, "count": 1, "clauses": ["x"], "target_rule": {"kind": "x"}}
    seg = miracle.build_segment_skill(base, "光")
    assert seg["id"] == 207269 and seg["miracle"] == "光"
    assert seg["count"] == 2 and seg["multiplier"] == 2.2
    assert "target_rule" not in seg               # 原骨架的选目标规则不沿用
    assert base == {"id": 207269, "multiplier": None, "count": 1, "clauses": ["x"],
                    "target_rule": {"kind": "x"}}  # 原条目不被修改


# ---- 段序、共缔与额外效果次数（规格第一节 1～5 条）----

def test_segment_order_follows_release_table_and_c_values():
    eng = _engine(_five())
    assert _act(eng, TIANSHENG)[0] == [("星", 1)]                                  # 帝释天先出手：只有星
    assert _act(eng, NUOYA)[0] == [("星", 1), ("光", 1)]                           # 诺亚：星、光
    assert _act(eng, ARUI)[0] == [("星", 1), ("光", 0), ("灵", 1)]                 # 阿瑞斯：星、光、灵
    assert _act(eng, LONGYAN)[0] == [("星", 1), ("光", 0), ("灵", 0), ("炎", 2)]   # 龙炎末段炎 c=2
    assert _act(eng, XIUER)[0] == [("星", 1), ("光", 0), ("灵", 0), ("炎", 0), ("影", 2)]


def test_second_round_every_king_has_five_segments_and_c_for_own_middle_segment():
    eng = _engine(_five())
    for race in (TIANSHENG, NUOYA, ARUI, LONGYAN, XIUER):
        _act(eng, race)
    _next_round(eng)
    assert _act(eng, TIANSHENG)[0] == [("星", 2), ("光", 0), ("灵", 0), ("炎", 0), ("影", 1)]
    assert _act(eng, LONGYAN)[0] == [("星", 1), ("光", 0), ("灵", 0), ("炎", 1), ("影", 1)]   # 炎非首末，c=1


def test_bond_gives_miracles_to_kings_only_not_to_mirui():
    eng = _engine(_five())
    assert eng.miracle_held.get("0:%d" % MIRUI) is None
    _act(eng, TIANSHENG)
    assert eng.miracle_release[0] == ["星"]
    for race in (NUOYA, ARUI, LONGYAN, XIUER):
        assert "星" in eng.miracle_held["0:%d" % race]          # 共缔后己阵其他五王都拿到星
    assert eng.miracle_held.get("0:%d" % MIRUI) is None         # 蜜蕊可不获得奇迹
    assert [e["miracle"] for e in eng.log if e.get("effect") == "奇迹共缔"] == ["星"]


def test_bond_fires_once_per_unit_even_if_act_twice():
    eng = _engine(_five())
    _act(eng, TIANSHENG)
    _act(eng, TIANSHENG)
    bonds = [e for e in eng.log if e.get("effect") == "奇迹共缔" and e.get("unit") == "0:%d" % TIANSHENG]
    assert len(bonds) == 1


def test_star_bonus_scales_with_c():
    eng = _engine(_five())
    added = []
    original = eng.add_status

    def spy(uid, status, source):
        if status.name == "战意激增":
            added.append(status.params.get("value"))
        return original(uid, status, source)

    eng.add_status = spy
    for race in (TIANSHENG, NUOYA, ARUI, LONGYAN, XIUER):        # 第 1 大回合：五王各超杀一次完成共缔
        _act(eng, race)
    added.clear()
    _next_round(eng)
    _act(eng, TIANSHENG)                                          # 第 2 大回合星段：首段 + 自己的且 5 种 → c=2：1000%
    assert added == [10.0]
    added.clear()
    _act(eng, NUOYA)                                              # 诺亚的星段：首段，非自己的 → c=1：500%
    assert added == [5.0]


def test_guang_wide_attack_bonus_scales_with_c():
    """[广域打击·2]按 c 放大：c=1 时加 2 个目标，c=2（光位于末段且持有 ≥4 种）时加 4 个。"""
    eng = _engine(_five())
    added = []
    original = eng.add_status

    def spy(uid, status, source):
        if status.name == "广域打击":
            added.append((uid, status.params.get("value")))
        return original(uid, status, source)

    eng.add_status = spy
    _act(eng, TIANSHENG)
    _act(eng, NUOYA)                                              # 光段 c=1：广域打击 2
    assert added == [("0:%d" % NUOYA, 2)]
    added.clear()
    eng2 = _engine(_five())
    eng2.add_status = spy
    for race in (TIANSHENG, ARUI, LONGYAN, XIUER):                # 诺亚最后共缔，光成为末段
        _act(eng2, race)
    added.clear()
    _act(eng2, NUOYA)
    assert added == [("0:%d" % NUOYA, 4)]


def test_mirui_is_not_a_miracle_holder_and_chain_plan_is_empty():
    eng = _engine(_five())
    assert eng.miracle_plan(eng.units["0:%d" % MIRUI]) == []
    assert _act(eng, MIRUI)[0] == []


def test_xiuer_shadow_chain_shares_dodge_pool_and_lowers_block_power():
    """[影之奇迹]：c=2 时闪避率提升只发一份，共享受击次数仍为 1（规格第一节第 2 条，旧值为 2）；目标的格挡之力降低 200。"""
    eng = _engine(_five())
    for race in (TIANSHENG, NUOYA, ARUI, LONGYAN):
        _act(eng, race)
    eng.add_counter("1:9", "格挡之力", 5000, "测试")              # 足够的格挡之力，扣减不被截到 0
    _, start = _act(eng, XIUER)                                   # 影段在末段且持有 5 种 → c=2
    pools = [pool for pool in eng.shared_status_pools.values() if pool["name"] == "闪避率提升"]
    assert [pool["remaining"] for pool in pools] == [1]
    # 额外效果执行 c=2 次，两次各占「闪避」组的一次额度（计数键为 (插件下标, ("group", 组名), 计数范围)）
    used = sum(value for key, value in eng.counters.items() if len(key) >= 2 and key[1] == ("group", "闪避"))
    assert used == 2
    # 目标的格挡之力：影段出手前扣 200（其他段的攻击各自消耗格挡之力，不在这里比较最终值）
    lowered = [e for e in eng.log[start:] if e.get("type") == "计数" and e.get("name") == "格挡之力"
               and e.get("unit") == "1:9" and e["after"] - e["before"] == -200]
    assert len(lowered) == 1


def test_bond_also_triggers_on_first_death_and_only_once():
    eng = _engine(_five())
    xiuer = eng.units["0:%d" % XIUER]
    xiuer.alive, xiuer.hp = False, 0
    eng.fire("首次死亡", actor=None, target=xiuer)                # 首次死亡后共缔（先到者）
    assert eng.miracle_release[0] == ["影"]
    assert "影" in eng.miracle_held["0:%d" % TIANSHENG]
    eng.fire("首次死亡", actor=None, target=xiuer)                # 只触发一次
    assert eng.miracle_release[0] == ["影"]


def test_longyan_destroys_once_then_three_hundred_twice_when_c_is_two():
    eng = _engine(_five())
    for race in (TIANSHENG, NUOYA, ARUI):
        _act(eng, race)
    _, start = _act(eng, LONGYAN)
    destroy = [e["value"] for e in eng.log[start:] if e.get("type") == "伤害" and e.get("damage_type") == "毁灭"]
    assert destroy == [1000, 3000, 3000]                          # 100% 一次，300% 两次（c=2）


def test_arui_shield_uses_caster_base_hp_and_goes_to_highest_hp_king():
    eng = _engine(_five(arui_hp=2 * 10 ** 7))
    for race in (TIANSHENG, NUOYA):
        _act(eng, race)
    _act(eng, ARUI)                                               # 阿瑞斯灵段 c=1
    arui = eng.units["0:%d" % ARUI]
    assert arui.shield == 2 * 10 ** 7                             # 施放者（阿瑞斯）100% 基础生命值上限
    assert eng.statuses.has(arui.uid, "集中·全体")


def test_foreign_middle_ling_segment_gives_no_shield():
    eng = _engine(_five())
    for race in (TIANSHENG, NUOYA, ARUI, LONGYAN, XIUER):
        _act(eng, race)
    before = {uid: unit.shield for uid, unit in eng.units.items()}
    _next_round(eng)
    _act(eng, NUOYA)                                              # 诺亚的链：灵段在中间、非自己的 → c=0
    assert {uid: unit.shield - before[uid] for uid, unit in eng.units.items()} == {
        uid: 0 for uid in eng.units}


def test_vigour_is_100_between_segments_and_zero_after_last():
    eng = _engine(_five())
    _act(eng, TIANSHENG)
    _, start = _act(eng, NUOYA)                                   # 星、光两段
    vig = [(e["before"], e["after"], e["source"]) for e in eng.log[start:] if e.get("type") == "气势"]
    assert (0, 100, "奇迹连打") in vig                             # 首段结束后回到 100
    assert vig[-1][1] == 0 and vig[-1][2] == "出手"                  # 末段照常清零
    assert eng.units["0:%d" % NUOYA].vigour == 0


def test_chain_is_contiguous_no_other_actions_inserted():
    eng = _engine(_five())
    for race in (TIANSHENG, NUOYA, ARUI):
        _act(eng, race)
    _, start = _act(eng, LONGYAN)
    actors = [e["actor"] for e in eng.log[start:] if e.get("type") == "出手"]
    assert actors == ["0:%d" % LONGYAN] * 4                       # 4 段连续，中间没有其他单位出手


def test_original_ultimate_clause_not_repeated_by_translation():
    """原超杀子句不再按自身技能触发：战意激增只由奇迹段加一次，超杀没有子句插件。"""
    eng = _engine(_five())
    _act(eng, TIANSHENG)
    assert len([e for e in eng.log if e.get("type") == "状态" and e.get("name") == "战意激增"]) == 1
    tiansheng = eng.units["0:%d" % TIANSHENG]
    assert not [binding for binding in eng.bindings if binding[2] == tiansheng.uid
                and str(binding[0]["id"]).startswith("子句:%d:ultimate" % TIANSHENG)]


def test_round_ultimate_counter_counts_each_segment():
    eng = _engine(_five())
    _act(eng, TIANSHENG)
    _act(eng, NUOYA)
    assert eng.unit_counters[("0:%d" % NUOYA, "本大回合超杀次数")] == 2


# ---- 天命与英雄技 ----

def test_element_change_each_segment_changes_and_reverts_then_consumed_once():
    """[元素变化·进攻]（规格第一节第 3 条）：连打的每一段出手前都按本段首位目标变色，本段结束即变回；
    整串结束后才消耗 1 次（旧实现是整串共用一次变色，串结束才变回）。"""
    eng = _engine(_five(element="23"))
    _act(eng, TIANSHENG)                                          # 第 1 大回合：帝释天先共缔（只有星）
    nuoya = eng.units["0:%d" % NUOYA]
    eng.remove_status(nuoya.uid, "元素变化·进攻", "测试")          # 去掉第 1 大回合开始时发的那一份，只留测试的 1 次
    eng.add_status(nuoya.uid, Status("元素变化·进攻", "测试", charges=1, tags=("正面",)), "测试")
    _, start = _act(eng, NUOYA)                                   # 诺亚的链：星、光两段
    events = eng.log[start:]
    acts = [i for i, e in enumerate(events) if e.get("type") == "出手"]
    changes = [i for i, e in enumerate(events) if e.get("effect") == "属性变化"]
    assert len(acts) == 2 and len(changes) == 4                   # 每段一次变色、一次变回
    assert acts[0] < changes[0] < changes[1] < acts[1]            # 第 1 段：出手后变色，段结束即变回
    assert acts[1] < changes[2] < changes[3]                      # 第 2 段：重新变色，段结束再变回
    assert events[changes[1]]["to"] == "23" and events[changes[3]]["to"] == "23"
    assert nuoya.element == "23"
    ended = [i for i, e in enumerate(events) if e.get("type") == "状态结束" and e.get("name") == "元素变化·进攻"]
    assert len(ended) == 1 and ended[0] > changes[3]              # 整串结束后才消耗掉唯一的一次
    assert eng.statuses.get(nuoya.uid, "元素变化·进攻") is None


def test_element_change_three_rounds_gives_each_target_three_charges():
    eng = _engine(_five())
    for _ in range(3):
        _next_round(eng)                                          # 进入第 2、3、4 大回合
    for race in (TIANSHENG, NUOYA, XIUER):
        assert eng.statuses.get("0:%d" % race, "元素变化·进攻").charges == 3   # 第 1～3 大回合各 1 次
    assert eng.statuses.get("0:%d" % ARUI, "元素变化·进攻") is None
    assert eng.statuses.get("0:%d" % MIRUI, "元素变化·进攻") is None


def test_flame_dragon_revives_dead_king_before_ally_action_and_grants_link():
    eng = _engine(_five())
    longyan = eng.units["0:%d" % LONGYAN]
    # 龙炎天命「前3个大回合开始时，获得1次[炽煌不熄]」已在第 1 大回合开始时发放 1 次
    assert eng.statuses.get(longyan.uid, "炽煌不熄").charges == 1
    nuoya = eng.units["0:%d" % NUOYA]
    nuoya.alive, nuoya.hp, nuoya.vigour = False, 0, 100
    xiuer = eng.units["0:%d" % XIUER]
    eng.execute(xiuer, "normal", xiuer.spec["skills"]["normal"], targets=["1:9"])
    assert nuoya.alive and nuoya.hp == nuoya.max_hp // 2          # 恢复自身 50% 基础生命值上限
    assert eng.statuses.get(longyan.uid, "炽煌不熄") is None      # 消耗持有者 1 次（唯一一次）
    assert eng.statuses.get(longyan.uid, "炽煌·待发") is None     # 本次标记已移除
    assert (nuoya.uid, "连携") in eng.pending_extra               # 获得 1 次[连携]：排队待执行的额外出手


def test_flame_dragon_needs_full_vigour_dead_king():
    eng = _engine(_five())
    longyan = eng.units["0:%d" % LONGYAN]
    nuoya = eng.units["0:%d" % NUOYA]
    nuoya.alive, nuoya.hp, nuoya.vigour = False, 0, 99            # 气势不满：不触发
    xiuer = eng.units["0:%d" % XIUER]
    eng.execute(xiuer, "normal", xiuer.spec["skills"]["normal"], targets=["1:9"])
    assert not nuoya.alive
    assert eng.statuses.get(longyan.uid, "炽煌不熄").charges == 1  # 没有消耗


def test_noah_hero_skill_needs_five_team_members_and_sets_element_and_power():
    units = _five()
    kings_and_mirui = [u for u in units if u["team"] == 0]
    _add_noah_hero_skill(307266, [u for u in kings_and_mirui if u["base_race_id"] != MIRUI][:4])
    assert all("英雄技:307266:奇迹团队" not in [p if isinstance(p, str) else p.get("id")
                                                for p in u["plugins"]] for u in kings_and_mirui)
    _add_noah_hero_skill(307266, kings_and_mirui)                  # 6 位团队成员（含蜜蕊可，按本体计）
    eng = _engine(units)
    for u in kings_and_mirui:
        assert eng.units[u["uid"]].element == "27"                 # 永久变为神无极
        assert eng.units[u["uid"]].panel["强化之力"] == 220        # 获得 220 点强化之力（面板上限）
    assert eng.units["1:9"].element == "22"                        # 敌方不受影响


# ---- 重放：段串对应战报连续记录 ----

def _rec(index, actor, skill, targets=(), regular=True, rnd=1, turn=1, avg=100):
    tg = [{"kind": "fighter", "team_id": t, "fighter_id": f, "critical": False, "block": False,
           "raw": {"isse": True, "ishit": True, "isIm": False,
                   "tn": {"att_hps": str(-v), "att_shps": "0", "ahp": hp}}}
          for (t, f), v, hp in targets]
    return {"index": index, "path": "$/fr/0/rl/%d" % index, "kind": "skill", "skill_id": skill,
            "source": {"team_id": actor[0], "fighter_id": actor[1]}, "reported_round_number": rnd,
            "reported_player_round_number": turn, "from_normal_queue": regular, "queue_after": None,
            "targets": tg, "raw": {"cn": {"avg": avg}}}


def test_replay_maps_consecutive_records_to_chain_segments():
    units = [_king(TIANSHENG, 0), _king(NUOYA, 1), _enemy()]
    battle = {"battle_id": "miracle", "team_speeds": [], "actions": [
        _rec(1, (0, TIANSHENG), 200000 + TIANSHENG, [((1, 9), 1000, 10 ** 9 - 1000)]),
        _rec(2, (0, NUOYA), 200000 + NUOYA, [((1, 9), 1000, 10 ** 9 - 2000)], regular=True, turn=2),
        _rec(3, (0, NUOYA), 200000 + NUOYA, [((1, 9), 1000, 10 ** 9 - 3000)], regular=False, turn=2),
    ]}
    result = replay(make_input(units), battle, dict(ALL_PLUGINS))
    segs = [(e["unit"], e["miracle"], e["index"], e["total"]) for e in result["log"] if e.get("type") == "奇迹段"]
    assert segs == [("0:%d" % TIANSHENG, "星", 1, 1), ("0:%d" % NUOYA, "星", 1, 2),
                    ("0:%d" % NUOYA, "光", 2, 2)]
    assert not [d for d in result["diagnostics"] if "奇迹连打" in d]


def test_replay_reports_missing_chain_segment():
    units = [_king(TIANSHENG, 0), _king(NUOYA, 1), _enemy()]
    battle = {"battle_id": "miracle", "team_speeds": [], "actions": [
        _rec(1, (0, TIANSHENG), 200000 + TIANSHENG, [((1, 9), 1000, 10 ** 9 - 1000)]),
        _rec(2, (0, NUOYA), 200000 + NUOYA, [((1, 9), 1000, 10 ** 9 - 2000)], regular=True, turn=2),
    ]}
    result = replay(make_input(units), battle, dict(ALL_PLUGINS))
    assert [d for d in result["diagnostics"] if "奇迹连打段数与战报不一致（引擎 2 段，战报只有 1 段）" in d]


def test_replay_reports_extra_record_beyond_chain_plan():
    """战报里同一施放者的超杀比引擎段序多一条：多出的记录按普通出手执行，并记诊断（不开新的段串）。"""
    units = [_king(TIANSHENG, 0), _king(NUOYA, 1), _enemy()]
    battle = {"battle_id": "miracle", "team_speeds": [], "actions": [
        _rec(1, (0, TIANSHENG), 200000 + TIANSHENG, [((1, 9), 1000, 10 ** 9 - 1000)]),
        _rec(2, (0, NUOYA), 200000 + NUOYA, [((1, 9), 1000, 10 ** 9 - 2000)], regular=True, turn=2),
        _rec(3, (0, NUOYA), 200000 + NUOYA, [((1, 9), 1000, 10 ** 9 - 3000)], regular=False, turn=2),
        _rec(4, (0, NUOYA), 200000 + NUOYA, [((1, 9), 1000, 10 ** 9 - 4000)], regular=False, turn=2),
    ]}
    result = replay(make_input(units), battle, dict(ALL_PLUGINS))
    assert [d for d in result["diagnostics"] if "奇迹连打段数多于战报前一串" in d]
    segs = [e["miracle"] for e in result["log"] if e.get("type") == "奇迹段" and e["unit"] == "0:%d" % NUOYA]
    assert segs == ["星", "光"]                                  # 只有两段，第 4 条不再开新串
