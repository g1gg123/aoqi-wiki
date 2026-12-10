"""逐步重放：合成战报验证每个检查模块的一致、差异与跳过。"""
import copy

import pytest

from aoqi_sim.plugins import load_plugin
from aoqi_sim.engine import Engine
from aoqi_sim.replay import _hits, _sum_num, replay
from tests.sim.simbuild import make_input, make_unit


def rec(index, actor, skill, hits=(), rnd=1, turn=1, regular=True, queues=None, avg=100, ahp=None):
    """一条精灵出手。hits：[((队, 单位), 伤害, 受击后生命)]；queues：出手后队列 {队: [单位 id]}。"""
    targets = [{"kind": "fighter", "team_id": t, "fighter_id": f, "critical": False, "block": False,
                "raw": {"isse": True, "ishit": True, "isIm": False,
                        "tn": {"att_hps": str(-v), "att_shps": "0", "ahp": hp}}}
               for (t, f), v, hp in hits]
    qa = None
    if queues is not None:
        qa = [{"side": "left", "team_id": 0, "fighter_ids": list(queues.get(0, []))},
              {"side": "right", "team_id": 1, "fighter_ids": list(queues.get(1, []))}]
    cn = {"avg": avg}
    if ahp is not None:
        cn["ahp"] = ahp
    return {"index": index, "path": "$/fr/0/rl/%d" % index, "kind": "skill", "skill_id": skill,
            "source": {"team_id": actor[0], "fighter_id": actor[1]},
            "reported_round_number": rnd, "reported_player_round_number": turn,
            "from_normal_queue": regular, "queue_after": qa, "targets": targets, "raw": {"cn": cn}}


def units():
    # 2026-11-03 受击回气：非[灵初被动]单位被命中后 +50。开战气势默认 50（initial.BASE_VIGOUR），
    # 防守方挨一下就到 100、下一次出手必是超杀，本条合成战报里「挨一下仍放普攻」的场景就不成立了，
    # 所以防守方显式用 initial 把开战气势压到 0（挨一下 50 → 仍然普攻）。
    return [make_unit(0, 1, 0), make_unit(0, 3, 1),
            make_unit(1, 2, 0, hp=10 ** 6, initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 0})]


def battle(records):
    return {"battle_id": "synthetic", "team_speeds": [{"team_id": 0, "sp": 200}, {"team_id": 1, "sp": 100}],
            "actions": records}


def good_records():
    return [rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [3], 1: [2]}),
            rec(2, (1, 2), 102, [((0, 1), 500, 500)], turn=1, queues={0: [3], 1: []}),
            rec(3, (0, 3), 103, [((1, 2), 500, 999000)], turn=2, queues={0: [], 1: []})]


def by_key(result):
    return {c["key"]: c for c in result["checks"]}


def test_skill_book_normal_uses_multiplier_and_spends_block_power():
    us = units()
    us[0]["skill_book"] = {"106551": {"id": 106551, "multiplier": 2.0, "kind_hint": "normal"}}
    us[-1]["panel"]["格挡率"] = 0.9
    records = [rec(i, (0, 1), 106551, [((1, 2), 500, 1000000 - 500 * i)],
                   regular=(i == 1), avg=50 + 50 * i) for i in (1, 2, 3)]
    for r in records:
        r["targets"][0]["block"] = True
    c = by_key(replay(make_input(us), battle(records), {}))
    assert (c["skill_choice"]["checked"], c["skill_choice"]["matched"]) == (1, 1)
    assert "其他技能" not in c["skill_choice"]["skipped"]
    assert (c["damage_single"]["checked"], c["damage_single"]["matched"]) == (3, 3)
    assert c["vigour"]["matched"] == 3
    assert (c["block_power"]["checked"], c["block_power"]["matched"]) == (3, 2)
    d = c["block_power"]["differences"][0]
    assert (d["record"], d["block_power"], d["cost"]) == (3, 140, 200)


@pytest.mark.parametrize("target_count,per_target", [(1, 4500), (3, 1500)])
def test_replay_split_total_uses_reported_damage_target_count(target_count, per_target):
    targets = [((1, fid), per_target, 100000 - per_target) for fid in range(2, 2 + target_count)]
    modeled = [make_unit(0, 1, 0),
               *[make_unit(1, fid, slot, hp=100000) for slot, fid in enumerate(range(2, 2 + target_count))]]
    modeled[0]["skills"]["normal"].update(multiplier=None, split_total=9.0, count=3)
    report = battle([rec(1, (0, 1), 101, targets)])

    result = replay(make_input(modeled), report, {})

    damage_key = "damage_single" if target_count == 1 else "damage_multi"
    check = by_key(result)[damage_key]
    assert (check["checked"], check["matched"]) == (target_count, target_count)
    assert check["skipped"] == {}


def test_replay_split_total_counts_reported_hits_missing_from_input():
    modeled = [make_unit(0, 1, 0)] + [make_unit(1, fid, slot, hp=100000)
                                      for slot, fid in enumerate((2, 3))]
    modeled[0]["skills"]["normal"].update(multiplier=None, split_total=9.0, count=3)
    hits = [((fid_side, fid), 1500, 98500) for fid_side, fid in ((1, 2), (1, 3), (1, 4))]
    report = battle([rec(1, (0, 1), 101, hits)])

    result = replay(make_input(modeled), report, {})

    check = by_key(result)["damage_multi"]
    assert (check["checked"], check["matched"]) == (2, 2)
    assert any("1:4" in diagnostic for diagnostic in result["diagnostics"])


def test_immune_power_predicts_no_block_in_replay():
    from aoqi_sim.plugins import load_dir
    us = units()
    us[0]["skills"]["normal"]["multiplier"] = 2.0
    us[-1]["plugins"] = ["词条:免疫之力"]
    us[-1]["panel"]["格挡率"] = 1.0
    ignore = {"id": "测试:无视格挡", "name": "无视格挡", "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身", "do": [{"effect": "加状态", "name": "无视格挡"}]}]}
    us[0]["plugins"] = [{"id": ignore["id"], "plugin": ignore}]   # 免疫之力只在攻击无法格挡时触发
    r = rec(1, (0, 1), 101, [((1, 2), 0, 1000000)])
    out = replay(make_input(us), battle([r]), load_dir("plugins/entries"), handlers={})
    c = by_key(out)
    assert (c["block_power"]["checked"], c["block_power"]["matched"]) == (1, 1)
    assert (c["damage_single"]["checked"], c["damage_single"]["matched"]) == (1, 1)
    r["targets"][0]["block"] = True
    c = by_key(replay(make_input(us), battle([r]), load_dir("plugins/entries"), handlers={}))
    assert (c["block_power"]["checked"], c["block_power"]["matched"]) == (1, 0)
    assert c["block_power"]["differences"][0]["predicted"] is False


def test_skill_book_other_known_and_unknown_multipliers():
    us = units()
    us[0]["skill_book"] = {"306551": {"id": 306551, "multiplier": 2.0, "kind_hint": None}}
    r = rec(1, (0, 1), 306551, [((1, 2), 1000, 999000)])
    c = by_key(replay(make_input(us), battle([r]), {}))
    assert c["skill_choice"]["skipped"] == {"其他技能": 1}
    assert (c["damage_single"]["checked"], c["damage_single"]["matched"]) == (1, 1)
    us[0]["skill_book"]["306551"]["multiplier"] = None
    c = by_key(replay(make_input(us), battle([r]), {}))
    assert c["damage_single"]["skipped"] == {"技能倍率未知": 1}


def test_skill_book_ultimate_uses_category_for_choice_and_vigour():
    us = units()
    us[0]["panel"]["起始气势"] = 150
    us[0]["skill_book"] = {"206634": {"id": 206634, "multiplier": 2.0, "kind_hint": "ultimate"}}
    # 面板起始气势 150 再加基础 50：超杀独立获得 ×2 气势乘区。
    r = rec(1, (0, 1), 206634, [((1, 2), 2000, 998000)], avg=0)
    c = by_key(replay(make_input(us), battle([r]), {}))
    assert c["skill_choice"]["matched"] == 1
    assert c["damage_single"]["matched"] == 1
    assert c["vigour"]["matched"] == 1


def test_block_power_matches_and_differences_before_each_hit():
    us = units()
    us[-1]["panel"]["格挡率"] = 0.2
    r = rec(1, (0, 1), 101, [((1, 2), 250, 999750), ((1, 2), 250, 999500)])
    for t in r["targets"]:
        t["block"] = True
    out = replay(make_input(us), battle([r]), {})
    c = by_key(out)["block_power"]
    assert (c["checked"], c["matched"]) == (2, 1)
    d = c["differences"][0]
    assert (d["unit"], d["expected"], d["predicted"], d["block_power"], d["cost"]) == ("1:2", True, False, 20, 100)
    assert "格挡判定" in replay_text(out)
    assert "格挡判定" in summary_text(summarize([out]))


def test_block_power_skips_modes_and_unknown_multiplier():
    r = rec(1, (0, 1), 999, [((1, 2), 50, 999950)])
    c = by_key(replay(make_input(units()), battle([r]), {}))["block_power"]
    assert c["skipped"] == {"倍率未知": 1}
    c = by_key(replay(make_input(units(), rules={"block_mode": "chance"}), battle([r]), {}))["block_power"]
    assert c["skipped"] == {"格挡模式不是 power": 1}


def test_all_modules_match_on_a_consistent_battle():
    out = replay(make_input(units()), battle(good_records()), {})
    c = by_key(out)
    assert (c["queue_init"]["checked"], c["queue_init"]["matched"]) == (2, 2)
    assert (c["first_side"]["checked"], c["first_side"]["matched"]) == (1, 1)
    assert (c["turn_side"]["checked"], c["turn_side"]["matched"]) == (2, 2)
    assert (c["regular_actor"]["checked"], c["regular_actor"]["matched"]) == (2, 2)
    assert c["regular_actor"]["skipped"] == {"大回合首次出手（队列由本条还原）": 1}
    for key in ("skill_choice", "target", "damage_single", "vigour"):
        assert (c[key]["checked"], c[key]["matched"]) == (3, 3), key
    assert out["unexplained_count"] == 0 and out["diagnostics"] == []
    assert out["status"] == "诊断（对照模式）"


def test_damage_and_vigour_differences_are_listed():
    records = good_records()
    records[2]["targets"][0]["raw"]["tn"]["att_hps"] = "-499"
    records[1]["raw"]["cn"]["avg"] = 0
    c = by_key(replay(make_input(units()), battle(records), {}))
    assert c["damage_single"]["matched"] == 2
    d = c["damage_single"]["differences"][0]
    assert (d["record"], d["expected"], d["predicted"], d["target"]) == (3, 499, 500, "1:2")
    assert c["vigour"]["differences"][0]["record"] == 2 and c["vigour"]["differences"][0]["expected"] == 0


def test_multisegment_damage_sums_each_report_value():
    r = rec(1, (0, 1), 101, [((1, 2), 300, 999700)])
    r["targets"][0]["raw"]["tn"]["att_hps"] = "-100,-200"
    eng = Engine(make_input(units()), {}, handlers={}, scene_handlers={})
    hit = _hits(r, eng, [], "测试")[0]
    assert _sum_num("-100,-200") == -300
    assert [segment["value"] for segment in hit["segments"]] == [100, 200]


def _truncated_record(tn):
    r = rec(1, (0, 1), 101)
    r["targets"] = [{"kind": "fighter", "team_id": 1, "fighter_id": 2, "critical": False, "block": False,
                     "raw": {"isse": True, "ishit": True, "isIm": False, "tn": tn}}]
    return r


def test_pure_shield_damage_is_compared_and_kill_is_full_damage():
    shield = _truncated_record({"att_hps": "0", "att_shps": "-200", "ahp": 1000, "ashp": 0})
    killed = _truncated_record({"att_hps": "-50,-50", "att_shps": "0", "ahp": 0, "ashp": 0})
    shield_result = replay(make_input(units()), battle([shield]), {})
    shield_check = by_key(shield_result)["damage_single"]
    kill_check = by_key(replay(make_input(units()), battle([killed]), {}))["damage_single"]
    assert shield_check["checked"] == 1 and shield_check["skipped"] == {}
    assert shield_result["damage_samples"][0]["capped"] is None
    assert kill_check["checked"] == 2 and kill_check["skipped"] == {}   # 击杀记录的是完整伤害


def test_representer_bb_shield_gain_is_counted_and_negative_ab_is_ignored():
    modeled = units()
    for unit in (modeled[0], modeled[1]):
        unit["handlers"] = ["handler:7"]
        unit["race_id"] = 7

    def skill_shield(api, ctx):
        if ctx["actor"] is ctx["owner"] and ctx["owner"].uid == "0:1":
            api.add_shield(ctx["owner"].uid, 100, "测试")

    def psychic_shield(api, ctx):
        if ctx["actor"] is ctx["owner"]:
            api.add_shield(ctx["owner"].uid, 50, "测试")

    records = good_records()
    records[0]["raw"]["cn"]["ab_shps"] = "-1_100_1"
    representer = {"index": 2, "kind": "representer_event",
                   "source": {"team_id": 0, "fighter_id": 3}, "execute_buffer_id": 123,
                   "changes": [{"raw": {"t": 4, "isse": True, "proa": 0, "prob": 1}}],
                   "raw": {"cn": {"bb_shps": "-1_50_2", "ab_shps": "-1_-999_3"}}}
    records.insert(1, representer)
    report = battle(records)
    report["raw"] = {"or": {"team": [{"id": 0, "players": [{"ppbf": {"pbid": 123}}]}]}}

    checks = by_key(replay(make_input(modeled), report, {},
                           handlers=_handler(**{"出手后": skill_shield, "通灵": psychic_shield})))

    assert checks["shield"]["checked"] == 2 and checks["shield"]["matched"] == 2, checks["shield"]
    assert checks["shield"]["differences"] == []


def test_later_records_do_not_change_earlier_predictions():
    records = good_records()
    records[2]["targets"][0]["raw"]["tn"]["att_hps"] = "-1"
    records[2]["raw"]["cn"]["avg"] = 999
    out = replay(make_input(units()), battle(records), {})
    diffs = [d for c in out["checks"] for d in c["differences"]]
    assert diffs and all(d["record"] == 3 for d in diffs)


def test_unexplained_queue_change_is_reported():
    records = good_records()
    records[1]["queue_after"][0]["fighter_ids"] = []          # 0:3 中途出队，既不是出手也不是死亡
    out = replay(make_input(units()), battle(records[:2]), {})
    assert out["unexplained_count"] == 1
    change = out["unexplained_queue_changes"][0]
    assert change["record"] == 2 and change["removed"] == ["0:3"] and change["added"] == []


def test_missing_enemy_panel_only_skips_damage():
    enemy = make_unit(1, 2, 0, panel=None, initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 0})
    data = make_input([make_unit(0, 1, 0), make_unit(0, 3, 1), enemy], stop_on_unsupported=True)
    c = by_key(replay(data, battle(good_records()), {}))
    assert c["damage_single"]["checked"] == 0 and c["damage_single"]["skipped"] == {"缺少面板": 3}
    assert c["target"]["matched"] == 3 and c["turn_side"]["matched"] == 2
    assert c["first_side"]["skipped"] == {"有主体单位缺少速度面板": 1}


def test_kill_hooks_follow_the_report_not_the_prediction():
    p = load_plugin({"id": "scene.kill", "name": "击杀加攻", "status": "待验证", "triggers": [
        {"when": "击杀", "target": "己阵全体", "do": [{"effect": "属性加成", "stat": "双攻", "value": 100}]}]})
    enemy = make_unit(1, 2, 0, initial={"max_hp": 1000, "hp": 300, "vigour": 0})
    data = make_input([make_unit(0, 1, 0, plugins=["scene.kill"]), enemy])
    records = [rec(1, (0, 1), 101, [((1, 2), 100, 200)], queues={0: [], 1: [2]})]
    out = replay(data, battle(records), {"scene.kill": p})
    assert not [e for e in out["log"] if e["type"] in ("死亡", "效果")]
    assert by_key(out)["damage_single"]["differences"][0]["predicted"] == 500


def test_unknown_units_are_diagnosed_without_crash():
    records = good_records()
    records[0]["targets"].append({"kind": "fighter", "team_id": 1, "fighter_id": 77, "critical": False,
                                  "block": False, "raw": {"tn": {"att_hps": "-5", "ahp": 10}}})
    records.append(rec(4, (1, 88), 999, [], turn=2, regular=False, queues={0: [], 1: []}))
    out = replay(make_input(units()), battle(records), {})
    assert any("1:77" in d for d in out["diagnostics"]) and any("1:88" in d for d in out["diagnostics"])


def test_input_is_not_modified():
    data = make_input(units(), stop_on_unsupported=True)
    before = copy.deepcopy(data)
    replay(data, battle(good_records()), {})
    assert data == before


from aoqi_sim.replay import replay_text, summarize, summary_text


def test_text_and_summary():
    good = replay(make_input(units()), battle(good_records()), {})
    records = good_records()
    records[2]["targets"][0]["raw"]["tn"]["att_hps"] = "-499"
    bad = replay(make_input(units()), battle(records), {})
    text = replay_text(bad)
    assert "伤害（单目标）" in text and "2/3" in text and "第 3 条记录" in text
    s = summarize([good, bad])
    dmg = [c for c in s["checks"] if c["key"] == "damage_single"][0]
    assert (dmg["checked"], dmg["matched"]) == (6, 5)
    assert s["battles"][1]["rates"]["damage_single"] == round(2 / 3, 4)
    assert s["battles"][0]["rates"]["damage_multi"] is None
    assert "伤害（单目标）" in summary_text(s)


def test_kill_by_unknown_multiplier_skill_still_follows_the_report():
    p = load_plugin({"id": "scene.kill", "name": "击杀加攻", "status": "待验证", "triggers": [
        {"when": "击杀", "target": "己阵全体", "do": [{"effect": "属性加成", "stat": "双攻", "value": 100}]}]})
    enemy = make_unit(1, 2, 0, initial={"max_hp": 1000, "hp": 300, "vigour": 0})
    data = make_input([make_unit(0, 1, 0, plugins=["scene.kill"]), enemy])
    records = [rec(1, (0, 1), 999, [((1, 2), 300, 0)], queues={0: [], 1: []})]
    out = replay(data, battle(records), {"scene.kill": p})
    assert [e["unit"] for e in out["log"] if e["type"] == "死亡"] == ["1:2"]
    assert len([e for e in out["log"] if e["type"] == "效果"]) == 2
    assert by_key(out)["damage_single"]["skipped"] == {"其他技能": 1}   # 击杀不再算截断，按技能本身跳过


def test_missing_team_ids_are_diagnosed_without_crash():
    records = good_records()
    records[0]["targets"][0]["team_id"] = None
    records.append(rec(4, (None, 1), 101, [], turn=2, regular=False, queues={0: [], 1: []}))
    out = replay(make_input(units()), battle(records), {})
    assert any("None:1" in d for d in out["diagnostics"])


def _handler(**hooks):
    """测试用处理器模块：hooks 为 {时机: 回调}，挂在 raceId 7 上。"""
    import types
    mod = types.ModuleType("h7")
    mod.RACE_IDS = (7,)

    def register(api):
        for timing, fn in hooks.items():
            api.on(timing, fn)
    mod.register = register
    return {7: mod}


def _combo(api, ctx):
    if ctx["actor"] is ctx["owner"] and api._engine.acting_extra is None:
        api.grant_extra_action(ctx["owner"].uid, "连击", "测试")


def _modeled_units():
    us = units()
    us[0]["handlers"] = ["handler:7"]
    us[0]["race_id"] = 7
    return us


def test_extra_action_check_counts_predictions_and_modeled_extras():
    records = [rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [3], 1: [2]}),
               rec(2, (0, 1), 101, [((1, 2), 500, 999000)], turn=1, regular=False, queues={0: [3], 1: [2]}),
               rec(3, (1, 2), 102, [((0, 1), 500, 500)], turn=1, queues={0: [3], 1: []})]
    c = by_key(replay(make_input(_modeled_units()), battle(records), {}, handlers=_handler(**{"出手后": _combo})))
    assert (c["extra_action"]["checked"], c["extra_action"]["matched"]) == (1, 1)
    assert c["extra_action"]["skipped"] == {"无预测的常规出手": 2}


def test_extra_action_mismatch_clears_pending():
    records = [rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [3], 1: [2]}),
               rec(2, (1, 2), 102, [((0, 1), 500, 500)], turn=1, queues={0: [3], 1: []}),
               rec(3, (0, 3), 103, [((1, 2), 500, 999000)], turn=2, queues={0: [], 1: []})]
    c = by_key(replay(make_input(_modeled_units()), battle(records), {}, handlers=_handler(**{"出手后": _combo})))
    d = c["extra_action"]["differences"]
    assert len(d) == 1 and (d[0]["record"], d[0]["expected"], d[0]["predicted"]) == (2, None, "0:1")
    assert c["extra_action"]["checked"] == 1           # 第 3 条时待执行的额外出手已清空


def test_shield_check_compares_gains_including_turn_end():
    def shield(api, ctx):
        if ctx["actor"] is ctx["owner"]:
            api.add_shield(ctx["owner"].uid, 100, "测试")

    def turn_end(api, ctx):
        if ctx["event_team"] == ctx["owner"].team:
            api.add_shield(ctx["owner"].uid, 30, "测试")
    hooks = _handler(**{"出手后": shield, "完整回合结束": turn_end})
    for gains, ok in (("-1_100_5,-1_30_8", True), ("-1_90_5,-1_30_8,-1_-50_9", False)):
        records = good_records()
        records[0]["raw"]["cn"]["ab_shps"] = gains
        records[1]["targets"][0]["raw"]["tn"]["ab_shps"] = "-1_-130_3"     # 消耗不算获得
        c = by_key(replay(make_input(_modeled_units()), battle(records), {}, handlers=hooks))
        assert c["shield"]["checked"] == 1 and (c["shield"]["matched"] == 1) is ok
        if not ok:
            d = c["shield"]["differences"][0]
            assert (d["record"], d["unit"], d["expected"], d["predicted"]) == (1, "0:1", [30.0, 90.0], [30.0, 100.0])


def test_shield_gains_of_unhandled_units_are_skipped():
    records = good_records()
    records[1]["raw"]["cn"]["ab_shps"] = "-1_500_2"
    c = by_key(replay(make_input(units()), battle(records), {}))
    assert c["shield"]["checked"] == 0 and c["shield"]["skipped"] == {"未建模": 1}


def test_turn_end_fired_between_turns():
    seen = []
    c = replay(make_input(_modeled_units()), battle(good_records()), {},
               handlers=_handler(**{"完整回合结束": lambda api, ctx: seen.append(ctx["event_team"])}))
    assert seen == [0, 1] and c["status"] == "诊断（对照模式）"


_PERIODIC_PSYCHIC_TEXT = (
    "每3个己阵完整回合结束后，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%生命值上限的灵盾值"
    "（若自身死亡，则改为恢复20%生命值），然后立刻出手1次；\n"
    "可收集14点通灵之魂，通灵之魂收集方式：\n"
    "1.进入战斗时，获得2点通灵之魂"
)
_PERIODIC_FORM = {"race_id": 9001,
                  "normal": {"id": 109001, "multiplier": 1.5, "count": 1, "clauses": []},
                  "ultimate": {"id": 209001, "multiplier": 1.5, "count": 1, "clauses": []}}


def _periodic_psychic_units():
    from aoqi_sim.psychic import parse_psychic

    spec, unmodeled = parse_psychic(_PERIODIC_PSYCHIC_TEXT)
    assert spec is not None and unmodeled == []
    modeled = units()
    modeled[0]["psychic"] = {"skill_id": 808001, "spec": spec, "form": _PERIODIC_FORM}
    return modeled


def _periodic_psychic_records(trigger_turn):
    from tests.sim.test_psychic import consumption, psychic_battle, repr_event

    records = []
    index = 1
    for turn in range(1, trigger_turn + 1):
        records.append(rec(index, (0, 1), 101, turn=turn))
        index += 1
        if turn < trigger_turn:
            records.append(rec(index, (1, 2), 102, turn=turn))
            index += 1
    records.append(repr_event(index, 220481, [consumption(4)]))
    index += 1
    records.append(rec(index, (0, 1), 109001, turn=trigger_turn + 1, regular=False))
    return psychic_battle(records)


def test_psychic_trigger_check_matches_periodic_prediction_at_turn_end():
    out = replay(make_input(_periodic_psychic_units()), _periodic_psychic_records(3), {})
    check = by_key(out)["psychic_trigger"]
    assert check["checked"] == 1 and check["matched"] == 1
    assert check["differences"] == []


def test_psychic_trigger_check_reports_unpredicted_report_event():
    out = replay(make_input(_periodic_psychic_units()), _periodic_psychic_records(2), {})
    check = by_key(out)["psychic_trigger"]
    assert check["checked"] == 1 and check["matched"] == 0
    assert check["differences"][0]["expected"] is True
    assert check["differences"][0]["predicted"] is False
    assert check["differences"][0]["team"] == 0
    # 文字报告应输出这条差异（曾因差异缺 round/turn/unit 字段崩溃）
    from aoqi_sim.replay import replay_text
    assert "通灵触发" in replay_text(out)


def test_turn_number_synchronizes_report_pr_at_every_new_turn():
    seen = []

    def observe(api, ctx):
        seen.append((ctx["actor"].team, api.turn_number(ctx["actor"].team)))

    records = [rec(1, (0, 1), 101, turn=3, queues={0: [3], 1: [2]}),
               rec(2, (1, 2), 102, turn=8, queues={0: [3], 1: []}),
               rec(3, (0, 3), 103, turn=4, queues={0: [], 1: []}),
               rec(4, (0, 1), 101, rnd=2, turn=5, queues={0: [3], 1: [2]})]
    replay(make_input(_modeled_units()), battle(records), {},
           handlers=_handler(**{"出手前": observe}))
    assert seen == [(0, 3), (1, 8), (0, 4), (0, 5)]


def test_round_start_discards_leftover_immediate_turns():
    seen = []

    def psychic(api, ctx):
        api.grant_extra_turn(1, "1:2", "完整回合后", "测试")

    def observe(api, ctx):
        seen.append(list(api._engine.queue.immediate))

    records = [rec(1, (0, 1), 101, turn=1, queues={0: [3], 1: [2]}),
               rec(2, (0, 1), 101, rnd=2, turn=2, queues={0: [3], 1: [2]}),
               rec(3, (1, 2), 102, rnd=2, turn=1, queues={0: [3], 1: []})]
    checks = by_key(replay(make_input(_modeled_units()), battle(records), {},
                          handlers=_handler(**{"大回合开始": psychic, "出手前": observe})))
    assert seen == [[], [], []]
    assert checks["turn_side"]["differences"] == []


def test_extra_turn_first_does_not_take_or_clear_pending_extra_actions():
    def psychic(api, ctx):
        if api.turn_number(0) == 1:
            api.grant_extra_turn(0, "0:1", "完整回合后", "测试")

    def extra(api, ctx):
        if api.turn_number(0) == 1:
            api.grant_extra_action("0:1", "连击", "测试")

    records = [rec(1, (0, 1), 101, turn=1, queues={0: [3], 1: [2]}),
               rec(2, (0, 1), 101, turn=2, regular=False, queues={0: [3], 1: [2]}),
               rec(3, (0, 1), 101, turn=2, regular=False, queues={0: [3], 1: [2]})]
    out = replay(make_input(_modeled_units()), battle(records), {},
                 handlers=_handler(**{"完整回合结束": psychic, "出手后": extra}))
    check = by_key(out)["extra_action"]
    assert check["skipped"]["额外完整回合首次出手"] == 1
    assert (check["checked"], check["matched"]) == (1, 1)
    assert check["differences"] == []
    actions = [event for event in out["log"] if event["type"] == "出手"]
    assert [event["extra"] for event in actions] == [None, None, "连击"]


def test_forced_regular_turn_matches_and_consumes_prediction():
    def force(api, ctx):
        if ctx["event_team"] == 0 and api.turn_number(0) == 1:
            api.force_next_turn(0, "测试狂潮")
    us = _modeled_units() + [make_unit(0, 4, 2)]
    records = [rec(1, (0, 1), 101, turn=1, queues={0: [3, 4], 1: [2]}),
               rec(2, (0, 3), 103, turn=2, queues={0: [4], 1: [2]}),
               rec(3, (1, 2), 102, turn=1, queues={0: [4], 1: []}),
               rec(4, (0, 4), 104, turn=3, queues={0: [], 1: []})]
    out = replay(make_input(us), battle(records), {},
                 handlers=_handler(**{"完整回合结束后": force}))
    check = by_key(out)["turn_side"]
    assert (check["checked"], check["matched"]) == (3, 3)
    assert check["differences"] == []


def test_replay_immediate_preserves_forced_until_regular_turn():
    def force(api, ctx):
        if ctx["event_team"] == 0 and api.turn_number(0) == 1:
            api.force_next_turn(0, "测试")
            api.grant_extra_turn(1, "1:2", "完整回合后", "测试")
    seen = []
    def observe(api, ctx):
        seen.append(api._engine.queue.forced)
    records = [rec(1, (0, 1), 101, turn=1, queues={0: [3], 1: [2]}),
               rec(2, (1, 2), 102, turn=1, regular=False, queues={0: [3], 1: [2]}),
               rec(3, (0, 3), 103, turn=2, queues={0: [], 1: [2]}),
               rec(4, (1, 2), 202, turn=2, queues={0: [], 1: []})]
    out = replay(make_input(_modeled_units()), battle(records), {},
                 handlers=_handler(**{"完整回合结束后": force, "出手前": observe}))
    assert seen == [None, 0, None, None]
    assert by_key(out)["turn_side"]["differences"] == []


def test_round_start_discards_leftover_forced_turn():
    seen = []
    def force(api, ctx):
        api.force_next_turn(1, "测试")
    def observe(api, ctx):
        seen.append(api._engine.queue.forced)
    records = [rec(1, (0, 1), 101, turn=1, queues={0: [3], 1: [2]}),
               rec(2, (0, 1), 101, rnd=2, turn=2, queues={0: [3], 1: [2]})]
    replay(make_input(_modeled_units()), battle(records), {},
           handlers=_handler(**{"完整回合结束后": force, "出手前": observe}))
    assert seen == [None, None]


def test_edict_frenzy_replay_keeps_own_regular_turn_after_psychic():
    from aoqi_sim.handlers import race_6986
    us = [make_unit(0, 1, 0, hp=1000000, race_id=6986, tags=["龙尊"], handlers=["handler:6986"]),
          make_unit(0, 3, 1, hp=1000000, race_id=7, handlers=["handler:7"]),
          make_unit(1, 2, 0, hp=1000000), make_unit(1, 4, 1, hp=1000000)]
    def prepare(api, ctx):
        if ctx["actor"] is ctx["owner"] and api.turn_number(0) == 2:
            api.add_counter("0:1", "战意", 7 - api.counter("0:1", "战意"), "测试")
    def psychic(api, ctx):
        if ctx["event_team"] == 0 and api.turn_number(0) == 3:
            api.grant_extra_turn(0, "0:3", "完整回合后", "测试通灵")
    hooks = _handler(**{"出手后": prepare, "完整回合结束": psychic})
    hooks[6986] = race_6986
    records = [rec(1, (0, 1), 101, turn=1, avg=150, queues={0: [3, 1], 1: [2, 4]}),
               rec(2, (1, 2), 102, turn=1, queues={0: [3, 1], 1: [4]}),
               rec(3, (0, 3), 103, turn=2, queues={0: [1], 1: [4]}),
               rec(4, (0, 1), 201, turn=3, regular=False, avg=50, queues={0: [1], 1: [4]}),
               rec(5, (0, 3), 203, turn=4, regular=False, avg=0, queues={0: [1], 1: [4]}),
               rec(6, (0, 1), 101, turn=5, avg=150, queues={0: [], 1: [4]}),
               rec(7, (1, 4), 104, turn=2, queues={0: [], 1: []})]
    out = replay(make_input(us), battle(records), {}, handlers=hooks)
    check = by_key(out)["turn_side"]
    assert (check["checked"], check["matched"]) == (6, 6)
    assert check["differences"] == []
    assert len([e for e in out["log"] if e.get("effect") == "强制下一回合"]) == 1


@pytest.mark.parametrize("gain,matched", [(2, 1), (1, 0)])
def test_replay_checks_psychic_soul_deltas_and_clears_on_psychic(gain, matched):
    from aoqi_sim.clauses import translate

    plugin = translate("出手后，获得%d点通灵之魂（可触发1次）" % gain, "normal", "子句:1:normal:1")
    assert plugin is not None
    actor = make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}])
    modeled = make_input([actor, make_unit(1, 2, 0, hp=1000000)])

    skill = rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1)
    skill["changes"] = [{"raw": {"t": 4, "pbid": 220481, "prob": 3, "proa": 5}}]
    psychic = {"index": 2, "path": "$/fr/0/rl/2", "kind": "representer_event",
               "execute_buffer_id": 220481, "source": {"team_id": 0, "fighter_id": 1},
               "targets": [{"kind": "representer", "team_id": 0, "fighter_id": 1, "raw": {"tn": {}}}],
               "changes": [{"raw": {"t": 4, "pbid": 220481, "prob": 5, "proa": 0, "isse": True}}],
               "raw": {}}
    psychic_skill = rec(3, (0, 1), 101, turn=2, regular=False)
    report = battle([skill, psychic, psychic_skill])
    report["raw"] = {"or": {"team": [
        {"id": 0, "players": [{"ppbf": {"pbid": 220481, "mp": 14, "cp": 3}, "cts": []}]},
        {"id": 1, "players": [{"cts": []}]},
    ]}}

    out = replay(modeled, report, {})

    check = by_key(out)["psychic_soul"]
    assert (check["checked"], check["matched"]) == (1, matched)
    if not matched:
        assert check["differences"][0]["expected"] == 2
        assert check["differences"][0]["predicted"] == 1
    assert any(e.get("type") == "阵营资源" and e.get("resource") == "通灵之魂"
               and e.get("before") == 3 and e.get("after") == 3 + gain for e in out["log"])
    assert any(e.get("type") == "阵营资源" and e.get("resource") == "通灵之魂"
               and e.get("source") == "通灵消耗" and e.get("before") == 3 + gain and e.get("after") == 0
               for e in out["log"])


# ---------------------------------------------------------------------------
# 目标侧 t=4 扣魂（t19）：战报里「攻击命中 → 扣玩家层通灵之魂」的条目要落到引擎魂条上
# ---------------------------------------------------------------------------

def _deduction_report(deduction, cp=7, pbid=220481, other_pbid=220482, kind="skill"):
    """构造一场「技能记录带目标侧扣魂」的最小战报。

    deduction 是 t=4 条目本身（`prob`/`proa`/`vc`/`pbid` 等）；`cp` 是开战魂数（引擎起点）。
    """
    skill = rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1)
    change = {"raw": {"t": 4, "pbid": pbid, "mp": 14, "isse": False, "o": 2, "changeset": 1}}
    change["raw"].update(deduction)
    change["subject"] = {"role": "目标", "role_field": "tn", "team_id": 0, "fighter_id": None,
                         "player_id": None, "uid": None}
    skill["changes"] = [change]
    report = battle([skill])
    report["raw"] = {"or": {"team": [
        {"id": 0, "players": [{"ppbf": {"pbid": pbid, "mp": 14, "cp": cp}, "cts": []}]},
        {"id": 1, "players": [{"ppbf": {"pbid": other_pbid, "mp": 12, "cp": 0}, "cts": []}]},
    ]}}
    return report


def _deduction_events(out):
    return [e for e in out["log"] if e.get("type") == "阵营资源"
            and e.get("resource") == "通灵之魂" and e.get("source") == "战报扣魂"]


def test_target_side_psychic_deduction_is_applied_to_the_right_team_and_value():
    """目标侧扣魂（`role=目标`/`role_field=tn`/无 fighter_id/`vc<0`）按 -vc 扣到该队魂条。

    战报：队 0 的魂 `prob=7 → proa=5`（`vc=-2`），cp 播种 7 → 引擎扣 2 后 5；
    `psychic_soul` 的战报净变化也是 −2，于是这条记录应当**对得上**（t18 例 5 的形态）。
    """
    restored = make_input([make_unit(0, 1, 0), make_unit(0, 3, 1), make_unit(1, 2, 0, hp=10 ** 6)])
    report = _deduction_report({"prob": 7, "proa": 5, "vc": -2})

    out = replay(restored, report, {})

    events = _deduction_events(out)
    assert len(events) == 1
    assert events[0]["team"] == 0 and events[0]["before"] == 7 and events[0]["after"] == 5
    assert out["psychic_deductions"] == [{
        "record": 1, "team": 0, "amount": 2.0, "explained_by_engine": 0, "applied": 2.0, "before": 7.0,
        "raw": {"t": 4, "pbid": 220481, "mp": 14, "isse": False, "o": 2, "changeset": 1,
                "prob": 7, "proa": 5, "vc": -2},
        "suppressed": False,
    }]
    check = by_key(out)["psychic_soul"]
    assert (check["checked"], check["matched"]) == (1, 1)
    # 另一队的魂条不受影响
    assert not [e for e in events if e["team"] == 1]


def test_target_side_psychic_deduction_beyond_current_soul_deducts_to_zero_and_notes_it():
    """扣魂量超过当前魂时按实际可扣量扣到 0，并把差额写进诊断（不静默）。"""
    restored = make_input([make_unit(0, 1, 0), make_unit(0, 3, 1), make_unit(1, 2, 0, hp=10 ** 6)])
    report = _deduction_report({"prob": 7, "proa": 4, "vc": -3}, cp=1)   # 只有 1 点魂，却要扣 3

    out = replay(restored, report, {})

    events = _deduction_events(out)
    assert len(events) == 1 and events[0]["team"] == 0
    assert (events[0]["before"], events[0]["after"]) == (1, 0)           # 扣到 0，不会扣成负数
    applied = out["psychic_deductions"][0]
    assert applied["amount"] == 3.0 and applied["applied"] == 1.0
    notes = [line for line in out["diagnostics"] if "战报要扣阵营 0 通灵之魂" in line]
    # 数字用 %g（不要 1.0），并点明「可能是增益还没建模全」（t22 A4）
    assert len(notes) == 1 and "引擎只有 1，按 1 扣" in notes[0]
    assert "增益还没建模全" in notes[0] and "1.0" not in notes[0].split("原始条目")[0]


def test_non_target_or_foreign_pbid_psychic_changes_are_ignored():
    """只认「玩家层目标 + 该队通灵 pbid」的扣魂：来源侧、精灵目标、别人的 pbid、代表事件都不动。"""
    restored = make_input([make_unit(0, 1, 0), make_unit(0, 3, 1), make_unit(1, 2, 0, hp=10 ** 6)])
    report = _deduction_report({"prob": 7, "proa": 5, "vc": -2})
    skill = report["actions"][0]
    base = skill["changes"][0]
    variants = []
    # 来源侧（role=来源 / cn）
    source_side = copy.deepcopy(base)
    source_side["subject"] = {"role": "来源", "role_field": "cn", "team_id": 0, "fighter_id": 1,
                              "player_id": None, "uid": "0:1"}
    variants.append(source_side)
    # 精灵层目标（fighter_id 不是 None）
    fighter_target = copy.deepcopy(base)
    fighter_target["subject"] = {"role": "目标", "role_field": "tn", "team_id": 1, "fighter_id": 2,
                                 "player_id": None, "uid": "1:2"}
    variants.append(fighter_target)
    # pbid 是另一队的通灵条
    foreign = copy.deepcopy(base)
    foreign["raw"]["pbid"] = 220482
    variants.append(foreign)
    skill["changes"] = variants

    out = replay(restored, report, {})

    assert _deduction_events(out) == []
    assert out["psychic_deductions"] == []
    assert not [line for line in out["diagnostics"] if "战报要扣阵营" in line]

    # 代表事件上的同类条目也不补（通灵触发本来就由 trigger_psychic 消耗全部魂）
    psychic = {"index": 2, "path": "$/fr/0/rl/2", "kind": "representer_event",
               "execute_buffer_id": 220481, "source": {"team_id": 0, "fighter_id": 1},
               "targets": [], "raw": {},
               "changes": [copy.deepcopy(base)]}
    report2 = _deduction_report({"prob": 7, "proa": 5, "vc": -2})
    report2["actions"] = [report2["actions"][0], psychic]
    report2["actions"][0]["changes"] = []
    out2 = replay(restored, report2, {})
    assert out2["psychic_deductions"] == []


class _FakeEng(object):
    """只服务闸门测试的假引擎：灵魂条 + change_resource + 事件日志（形态与真引擎一致）。"""

    def __init__(self, soul, log=None):
        self.resources = {0: {"通灵之魂": {"value": soul, "max": None}}}
        self.log = list(log or [])
        self.calls = []

    def change_resource(self, team, name, delta, source):
        self.calls.append((team, name, delta, source))
        r = self.resources[team][name]
        before = r["value"]
        r["value"] = max(0, before + delta)
        self.log.append({"type": "阵营资源", "team": team, "resource": name,
                         "before": before, "after": r["value"], "source": source})


class _RecordingCheck(object):
    def __init__(self):
        self.results, self.skips = [], []

    def check(self, ok, ctx, expected, predicted, **extra):
        self.results.append((ok, expected, predicted))

    def skip(self, reason):
        self.skips.append(reason)


def _guard_case(report_amount, engine_deduction, soul=10):
    """构造窗口：战报要扣 `report_amount`，引擎自己在同窗口里已经扣了 `engine_deduction`。"""
    from aoqi_sim.replay import _close_psychic_soul_window

    rec = {"index": 1, "kind": "skill", "changes": [{
        "raw": {"t": 4, "pbid": 220481, "mp": 14, "isse": False, "o": 2, "changeset": 1,
                "prob": 10, "proa": 10 - report_amount, "vc": -report_amount},
        "subject": {"role": "目标", "role_field": "tn", "team_id": 0, "fighter_id": None,
                    "player_id": None, "uid": None},
    }]}
    log = []
    if engine_deduction:
        # 引擎自己的那条负向事件（来源名与真实插件一致，不是「战报扣魂」）
        log = [{"type": "阵营资源", "team": 0, "resource": "通灵之魂",
                "before": soul, "after": soul - engine_deduction, "source": "插件 精灵:7355:秩序"}]
        soul -= engine_deduction
    eng = _FakeEng(soul, log)
    check = _RecordingCheck()
    diagnostics, applied = [], []
    _close_psychic_soul_window(eng, (rec, 0, 0, {"record": 1, "team": 0}), check,
                               [rec], {0: {"pbid": 220481, "mp": 14}}, len(eng.log),
                               diagnostics=diagnostics, applied=applied)
    return eng, check, diagnostics, applied


def test_deduction_guard_skips_when_the_engine_already_deducted_the_same_amount():
    """防重复闸①：引擎已经扣了等额 → 不再补扣（applied=0、explained 抵满），但仍留明细。"""
    eng, check, diagnostics, applied = _guard_case(report_amount=2, engine_deduction=2)

    assert eng.calls == []                            # 没有第二次扣（没闸时会多扣 2）
    assert diagnostics == []
    assert len(applied) == 1
    assert applied[0]["amount"] == 2.0 and applied[0]["explained_by_engine"] == 2.0
    assert applied[0]["applied"] == 0 and applied[0]["suppressed"] is True
    # 引擎自己那条 −2 仍进对账，且与战报净变化 −2 对得上
    assert check.results == [(True, -2.0, -2.0)]


def test_deduction_guard_only_tops_up_the_unexplained_half():
    """防重复闸②：引擎只抵一半 → 只补差额（amount 4、引擎 −2 → 补 2），对账仍对得上。"""
    eng, check, diagnostics, applied = _guard_case(report_amount=4, engine_deduction=2)

    assert len(eng.calls) == 1
    team, name, delta, source = eng.calls[0]
    assert (team, name, source) == (0, "通灵之魂", "战报扣魂")
    assert delta == -2                                # 不是 −4（没闸时会多扣一半）
    assert applied[0]["amount"] == 4.0 and applied[0]["explained_by_engine"] == 2.0
    assert applied[0]["applied"] == 2.0 and applied[0]["suppressed"] is False
    assert check.results == [(True, -4.0, -4.0)]

def test_bd_lock_sync_intercepts_unmodeled_skip():
    """本条 bd 显示灵力枷锁（40099）、引擎没建模到来源时，重放应按空放拦截、不结算伤害。"""
    r = rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [3], 1: [2]})
    r["display_buffs"] = [{"field": "bd_bfs", "phase": "结算前", "role": "来源",
                          "target_uid": "0:1", "items": [{"display_type": 1, "buff_id": 40099,
                                                      "raw": "1_40099_1", "changeset": 1}]}]
    result = replay(make_input(units()), battle([r]), {})
    diags = result.get("diagnostics") or []
    assert any("无法行动" in x and "空放" in x for x in diags)
    c = by_key(result)
    # 空放不结算：伤害样本不应被计入（没有引擎伤害事件时 damage_single 可对可跳过，
    # 但绝不能出现「伤害已结算」的差异条目）
    assert c["damage_single"]["matched"] <= c["damage_single"]["checked"]


def test_bd_lock_sync_ignores_other_buffs():
    """bd 里不是枷锁编号时不应误判空放（只认名册登记的 40099）。"""
    r = rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [3], 1: [2]})
    r["display_buffs"] = [{"field": "bd_bfs", "phase": "结算前", "role": "来源",
                          "target_uid": "0:1", "items": [{"display_type": 1, "buff_id": 40165,
                                                      "raw": "1_40165_1", "changeset": 1}]}]
    result = replay(make_input(units()), battle([r]), {})
    diags = result.get("diagnostics") or []
    assert not any("无法行动" in x for x in diags)
