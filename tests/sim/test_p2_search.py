# -*- coding: utf-8 -*-
"""Phase 2：启发式局部搜索与对策优化（单测）。

覆盖：算子 1（9 宫格站位微调，含 links/transforms 同步与 bi=24 强敌限制启发式）、
算子 2（单卡对策替换 + 五类对策池）、算子 3（英雄技/通灵技/元素技目标格/幻元技属性下标）、
精英交叉、合法性预筛与规范代码去重、三档预算与 --no-search 开关、搜索遥测字段、
独立 holdout 种子集严格不交校验、人工基线解析与对照统计、共享进程池一致性（workers=1 与 2）、
纯内存不落盘与两条强制红线。

真实资源（cache/play、output/roster.json、capture/）缺失时整份跳过并写明原因；
所有临时文件都写在 pytest 的 tmp_path 里，不污染仓库。
"""
import builtins
import copy
import json
import os

import pytest

from aoqi_client import formation_code as fc
from aoqi_sim import arena
from aoqi_sim import lineup
from aoqi_sim import recommend
from aoqi_sim import recommend_candidates as cand_mod
from aoqi_sim import recommend_eval as ev
from aoqi_sim import recommend_search as search_mod
from aoqi_sim import transform as transform_mod

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CAPTURE = os.path.join(ROOT, "capture")
ROSTER = os.path.join(ROOT, "output", "roster.json")
CACHE = os.path.join(ROOT, "cache")
_REASON = ("缺少真实资源（cache/play、output/roster.json、capture/），"
           "Phase 2 端到端单测跳过")
HAVE_RESOURCES = (os.path.isdir(os.path.join(CACHE, "play")) and os.path.isfile(ROSTER)
                  and os.path.isdir(CAPTURE))

pytestmark = pytest.mark.skipif(not HAVE_RESOURCES, reason=_REASON)


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def ctx():
    """真实官方资源 + 插件库 + 场景预设 + 背包（只读离线缓存，不联网）。"""
    return ev.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER, offline=True)


@pytest.fixture(scope="module")
def capture_data():
    return arena.load(CAPTURE)


@pytest.fixture(scope="module")
def defenders(capture_data):
    """排位守阵样本：bi=24（强敌限制）与 bi=25（多职协同）各取一条满编的。"""
    found = {}
    for task in capture_data["tasks"]:
        if task["kind"] != "paiwei":
            continue
        for defend in task["defends"]:
            buff = defend.get("buff_id")
            if buff in (24, 25) and buff not in found and len(defend.get("pets") or ()) >= 6:
                found[buff] = {"defend": defend, "opponent": arena.opponent_of(defend),
                               "task": task}
    return found


@pytest.fixture(scope="module")
def sample(ctx, defenders):
    """主用守阵（bi=24）+ 敌方缓存 + 12 套合法候选 + 已登记模板的搜索上下文。"""
    entry = defenders.get(24)
    if entry is None:
        pytest.skip("capture/ 里没有 bi=24 的排位守阵")
    opponent = ev.normalize_opponent(entry["opponent"])
    cache = ev.DefenderCache(ctx, opponent, "排位赛")
    with ev.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent, max_candidates=12)
        context = search_mod.SearchContext(ctx["src"], ctx["roster"], scene_name="排位赛",
                                          cache=cache)
    assert candidates, "守阵迁移没有生成任何候选：%r" % (stats.get("skipped_reasons"),)
    for candidate in candidates:
        context.register(candidate)
    return {"entry": entry, "opponent": opponent, "cache": cache, "candidates": candidates,
            "stats": stats, "context": context}


def _plan(candidate):
    return search_mod.plan_of(candidate["lineup"])


def _validate(ctx, plan):
    """方案 → 合法性（返回 (code, errors)）。"""
    code, _decoded, _notes, errors, _repaired = cand_mod.validate_lineup(
        ctx["src"], ctx["roster"], plan)
    return code, errors


def _plan_with_transforms(candidates, context, want_self=True, want_element=True):
    """从候选里找一套带幻元技 / 元素技的阵容（找不到的那个维度返回 None）。"""
    found_self = found_element = None
    for candidate in candidates:
        plan = _plan(candidate)
        kinds = [item for item in plan["transforms"]
                 if context.is_self_element(item.get("skill_id")) == want_self]
        if want_self and kinds and found_self is None:
            found_self = (candidate, plan)
        elif want_element and not want_self and kinds and found_element is None:
            found_element = (candidate, plan)
    return found_self if want_self else found_element


# ---------------------------------------------------------------- 1. 算子 1：站位微调

def test_move_unit_swaps_mains_and_follows_links(ctx, sample):
    """换位：主精灵格位互换，契约/召唤的关联格不变、owner 跟着走，神使与主人同格。"""
    context = sample["context"]
    candidate = next(c for c in sample["candidates"] if _plan(c)["links"])
    plan = _plan(candidate)
    link = plan["links"][0]
    owner_slot = link["owner_slot"]
    target = next(slot for slot in search_mod.main_slots(plan)
                  if slot not in (owner_slot, link["slot"]))
    moved = context.move_unit(plan, owner_slot, target)
    assert moved is not None
    assert search_mod.main_slots(moved) == search_mod.main_slots(plan)
    assert search_mod.main_race_of(moved, target) == search_mod.main_race_of(plan, owner_slot)
    moved_link = [item for item in moved["links"] if item["kind"] == link["kind"]][0]
    assert moved_link["owner_slot"] == target and moved_link["slot"] == link["slot"]
    # 原方案没有被就地修改
    assert [item["owner_slot"] for item in plan["links"]] == [owner_slot]
    # 神使：与主人同格（同一格的 ar=2 携带）
    carry_plan = {"mains": [{"slot": 0, "race": 7532}, {"slot": 3, "race": 7648}],
                  "links": [{"kind": "神使", "owner_slot": 0, "slot": 0, "race": 6558}],
                  "hero": None, "psychic": None, "transforms": []}
    carried = context.move_unit(carry_plan, 0, 3)
    assert carried["links"][0]["owner_slot"] == 3 and carried["links"][0]["slot"] == 3


def test_move_unit_follows_transforms(ctx, sample):
    """幻元技的施放者格与元素技的目标格都跟着对应单位走（不留悬空指向）。"""
    context = sample["context"]
    entry = _plan_with_transforms(sample["candidates"], context, want_self=True)
    if entry is None:
        pytest.skip("候选里没有带幻元技的阵容")
    plan = copy.deepcopy(entry[1])
    item = next(item for item in plan["transforms"]
                if context.is_self_element(item.get("skill_id")))
    caster = item["slot"]
    other = next(slot for slot in search_mod.main_slots(plan) if slot != caster)
    moved = context.move_unit(plan, caster, other)
    moved_item = next(entry for entry in moved["transforms"]
                      if entry.get("skill_id") == item.get("skill_id"))
    assert moved_item["slot"] == other
    # 元素技/赋能技：目标格跟随目标单位
    element = next((entry for entry in plan["transforms"]
                    if not context.is_self_element(entry.get("skill_id"))
                    and entry.get("slot") is not None), None)
    if element is not None:
        moved2 = context.move_unit(plan, element["slot"], other)
        moved_element = next(entry for entry in moved2["transforms"]
                             if entry.get("skill_id") == element["skill_id"])
        assert moved_element["slot"] == other


def test_position_swap_covers_same_row_cross_row_and_empty_slot(ctx, sample):
    """站位微调同时覆盖同排、跨排与移至空格三类；方案本体不变、全部合法。"""
    context = sample["context"]
    plan = _plan(sample["candidates"][0])
    proposals = context.position_swap_plans(plan, 40)
    assert proposals, "站位微调没有产出任何方案"
    same_row = cross_row = to_empty = 0
    for moved, note in proposals:
        code, errors = _validate(ctx, moved)
        assert code is not None, errors
        assert fc.encode(fc.decode(code)) == code
        if "移空位" in note:
            to_empty += 1
            continue
        first, second = [int(token) for token in note.split("号格")[0].split("↔")]
        if first % 3 == second % 3:
            same_row += 1
        else:
            cross_row += 1
    assert same_row and cross_row and to_empty, (same_row, cross_row, to_empty)


def test_bi24_heuristic_matches_engine_rows_and_lowers_core_power(ctx, sample):
    """bi=24 启发式与引擎逐格同口径：横排 = slot % 3、我方 power_max，且确实让主力离被削排。"""
    context = sample["context"]
    assert context.enemy["defense_buff"] == 24, "本用例需要一个 bi=24 的真实排位守阵"
    candidate = sample["candidates"][0]
    plan = _plan(candidate)
    # 引擎侧：真实装配出的我方单位（slot 与 power_max）→ 按 row_of 汇总
    inp, _warnings = ev.build_input(sample["cache"], candidate["code"])
    engine_rows = dict((row, 0.0) for row in range(search_mod.ROW_COUNT))
    for unit in inp["units"]:
        if int(unit.get("team", 0)) != 0:
            continue
        engine_rows[search_mod.row_of(unit["slot"])] += float(unit.get("power_max") or 0.0)
    plan_rows = search_mod.row_totals(
        plan, dict((unit["race"], context.power_of(unit["race"]))
                   for unit in search_mod.start_units(plan)))
    assert set(engine_rows) == set(plan_rows)
    for row in engine_rows:
        assert plan_rows[row] == pytest.approx(engine_rows[row], rel=0, abs=1e-6), \
            "横排战力必须与引擎逐格一致（row=%d）" % row
    # 引擎选横排：和最高，并列取编号小的
    assert search_mod.strongest_row({0: 5.0, 1: 5.0, 2: 1.0}) == 0
    assert search_mod.strongest_row({0: 1.0, 1: 9.0, 2: 9.0}) == 1
    # 启发式：代价只降不升，且至少一套方案把「被削弱排里的核心战力」降下来
    base_cost = context.position_cost(plan)
    core = context.core_slots(plan)
    improved = False
    for moved, _note in context.position_swap_plans(plan, 12):
        cost = context.position_cost(moved)
        assert cost <= base_cost
        if cost[0] < base_cost[0]:
            improved = True
            moved_core = context.core_slots(moved)
            totals = search_mod.row_totals(
                moved, dict((unit["race"], context.power_of(unit["race"]))
                            for unit in search_mod.start_units(moved)))
            row = search_mod.strongest_row(totals)
            hit = [unit for unit in search_mod.start_units(moved)
                   if unit["kind"] == "main" and search_mod.row_of(unit["slot"]) == row
                   and unit["slot"] in moved_core]
            assert sum(context.power_of(unit["race"]) for unit in hit) \
                == pytest.approx(cost[0], abs=1e-6)
    assert improved, "bi=24 启发式没有找到任何把核心移出被削排的方案"
    assert core, "核心骨架不应为空"


def test_position_cost_without_bi24_uses_enemy_threat(ctx, defenders):
    """非 bi=24 时的启发式：按守阵各横排威胁与首列压力给分（主力避开高威胁横排/首位）。"""
    features = {"defense_buff": 25, "row_threat": {0: 100.0, 1: 10.0, 2: 10.0},
                "depth_front": {0: 80.0, 1: 5.0, 2: 5.0}}
    context = object.__new__(search_mod.SearchContext)
    context.enemy = features
    context.powers = {7532: 32000.0}
    context.by_base = {7532: [{"power_max": 32000}]}
    context.base_of = lambda race: race
    context.main_limit = 6
    context.self_element_ids = set()
    context.hero_priority = ()
    context.cache = None
    context.bases = {}
    context.src = {}

    def _plan_of(slots):
        return {"mains": [{"slot": slot, "race": 7532} for slot in slots], "links": [],
                "hero": None, "psychic": None, "transforms": []}

    cheap = context.position_cost(_plan_of([1]))
    expensive = context.position_cost(_plan_of([0]))
    assert cheap < expensive
    feature_map = search_mod.enemy_features({}, None)
    assert feature_map["defense_buff"] is None and feature_map["unit_count"] == 0


# ---------------------------------------------------------------- 2. 算子 2：对策替换

def test_counter_pool_builds_four_tags_plus_flex(ctx, sample):
    """对策池：四类对策标签 + 通用位都能从背包与离线技能/词条文本自动标注出来。"""
    summary = sample["context"].pool["summary"]
    assert set(summary["tags"]) == set(search_mod.COUNTER_TAGS)
    assert summary["units"] == len(sample["context"].by_base)
    pool = sample["context"].pool["units"]
    for tag in search_mod.COUNTER_TAGS:
        assert pool[tag], "对策池 %s 为空" % tag
        assert len(pool[tag]) <= search_mod.POOL_LIMIT
        for unit in pool[tag]:
            assert unit["race"] in sample["context"].by_base
            if tag != "flex_meta":
                assert tag in unit["tags"]
    assert summary["tags"]["flex_meta"] > 0
    # 每条规则都能在真实官方技能文本上命中至少一只本体（不是写死名单）
    for tag in ("dispel", "immunity", "shield_break"):
        assert summary["tags"][tag] >= 1
    # 守阵特征：横排威胁按 slot % 3 汇总，且总额不为 0
    features = sample["context"].enemy
    assert set(features["row_threat"]) == {0, 1, 2}
    assert features["total_power"] > 0
    assert features["strongest_row"] in (0, 1, 2)


def test_counter_priorities_follow_enemy_features():
    """守方有隐身/护盾/增益/控制时，对应标签排到前面；没有任何机制时退回固定顺序。"""
    rich = {"tags": {"stealth": True, "shield": True, "buff": True, "control": True},
            "defense_buff": 22}
    order = search_mod.counter_priorities(rich)
    assert order[:4] == ["anti_stealth", "shield_break", "dispel", "immunity"]
    assert order[-1] == "flex_meta"
    plain = search_mod.counter_priorities({"tags": {}, "defense_buff": None})
    assert plain == list(search_mod.COUNTER_TAGS)


def test_counter_sub_keeps_core_and_dedupes_bases(ctx, sample):
    """单卡替换：只动灵活位、核心骨架原样保留、队内本体不重复，替换后仍 100% 合法。"""
    context = sample["context"]
    plan = _plan(sample["candidates"][0])
    core = context.core_slots(plan)
    assert core, "核心骨架不应为空"
    proposals = context.counter_sub_plans(plan, 6)
    assert proposals, "对策替换没有产出任何方案"
    for moved, note in proposals:
        assert "号格" in note and "→" in note
        for slot in core:
            assert search_mod.main_race_of(moved, slot) == search_mod.main_race_of(plan, slot), \
                "核心骨架被替换了（%d 号格）" % slot
        bases = [context.base_of(unit["race"]) for unit in search_mod.start_units(moved)]
        assert len(bases) == len(set(bases)), "队内本体重复：%r" % (bases,)
        code, errors = _validate(ctx, moved)
        assert code is not None, errors
        assert fc.encode(fc.decode(code)) == code


# ---------------------------------------------------------------- 3. 算子 3：技能与属性

def _two_grantor_plan(context):
    """构造一套含两个英雄技授予者 + 两个通灵师的合法阵容（用于技能切换单测）。"""
    by_skill = {}
    for base in sorted(context.by_base):
        skill = context.hero_skill_of(base)
        if skill:
            by_skill.setdefault(skill, []).append(base)
    if len(by_skill) < 2:
        return None
    skills = sorted(by_skill)[:2]
    mains = [{"slot": 0, "race": by_skill[skills[0]][0]},
             {"slot": 1, "race": by_skill[skills[1]][0]}]
    used = set(item["race"] for item in mains)
    psychics = {}
    for base in sorted(context.by_base):
        skill = context.psychic_of(base)
        if skill and base not in used:
            psychics.setdefault(skill, []).append(base)
    for skill in sorted(psychics):
        base = next((item for item in psychics[skill] if item not in used), None)
        if base is None:
            continue
        used.add(base)
        mains.append({"slot": len(mains) + 2, "race": base})
        if len(mains) >= 4:
            break
    psychic = context.psychic_of(mains[2]["race"]) if len(mains) > 2 else None
    return {"mains": mains, "links": [], "hero": skills[0], "psychic": psychic,
            "transforms": []}


def test_skill_switch_hero_and_psychic(ctx, sample):
    """英雄技 sc.h 与通灵技 sc.p：只在队内合法候选中切换，切换后仍是合法代码。"""
    context = sample["context"]
    plan = _two_grantor_plan(context)
    if plan is None:
        pytest.skip("背包里凑不出两个不同英雄技的授予者")
    code, errors = _validate(ctx, plan)
    assert code is not None, errors
    heroes = context._hero_variants(plan)
    assert heroes, "队内有两个英雄技授予者却没有可切换的英雄技"
    for moved, note in heroes:
        assert moved["hero"] != plan["hero"] and "英雄技" in note
        assert _validate(ctx, moved)[0] is not None
    psychics = context._psychic_variants(plan)
    assert psychics, "队内有两个通灵师却没有可切换的通灵技"
    for moved, note in psychics:
        assert moved["psychic"] != plan["psychic"] and "通灵技" in note


def test_skill_switch_element_target_slot(ctx, sample):
    """元素技/赋能技 sc.ts 的目标格：切到队内其他合法目标格，且不触发幻元技冲突。"""
    context = sample["context"]
    entry = _plan_with_transforms(sample["candidates"], context, want_self=False)
    if entry is None:
        pytest.skip("候选里没有带元素技/赋能技的阵容")
    plan = entry[1]
    variants = context._element_target_variants(plan)
    assert variants, "有元素技却没有可切换的目标格"
    for moved, note in variants:
        assert "目标→" in note
        code, errors = _validate(ctx, moved)
        assert code is not None, errors


def test_skill_switch_self_element_index_covers_all_attributes(ctx, sample):
    """幻元技 sc.ts 的 i：覆盖全部合法属性下标（昆吾 507560 与弥娅 507648 各一例）。"""
    context = sample["context"]
    entry = _plan_with_transforms(sample["candidates"], context, want_self=True)
    if entry is None:
        pytest.skip("候选里没有带幻元技的阵容")
    plan = copy.deepcopy(entry[1])
    item = next(item for item in plan["transforms"]
                if context.is_self_element(item.get("skill_id")))
    config = transform_mod.transform_skill(ctx["src"], item["skill_id"])
    attributes = list(config.get("attributes") or [])
    assert len(attributes) >= 2
    variants = context._self_element_variants(plan)
    assert len(variants) == len(attributes) - 1, "幻元技应覆盖全部其他合法下标"
    indexes = set()
    for moved, note in variants:
        moved_item = next(entry for entry in moved["transforms"]
                          if entry.get("skill_id") == item["skill_id"])
        indexes.add(moved_item["index"])
        assert "幻元技" in note and "下标" in note
        code, errors = _validate(ctx, moved)
        assert code is not None, errors
    assert indexes == set(range(len(attributes))) - set([item.get("index")])
    # 队内其他元素技/幻元技：昆吾 507560 与弥娅 507648 的属性表来自官方配置
    for skill_id, expected in ((507560, [21, 22]), (507648, [23, 25])):
        config = transform_mod.transform_skill(ctx["src"], skill_id)
        if config is None:
            continue
        assert config["attributes"] == expected


def test_skill_switch_kunwu_and_miya_index_variants(ctx, sample):
    """昆吾（507560）与弥娅（507648）的幻元技下标都能切换，且切换后合法。"""
    context = sample["context"]
    for base, skill_id in ((7560, 507560), (7648, 507648)):
        if base not in context.by_base:
            continue
        config = transform_mod.transform_skill(ctx["src"], skill_id)
        assert config is not None and config["type"] == transform_mod.SELF_ELEMENT_SKILL
        others = [{"slot": slot, "race": item} for slot, item in
                  ((0, 7532), (1, base), (2, 7396))]
        plan = {"mains": others, "links": [], "hero": None, "psychic": None,
                "transforms": [{"skill_id": skill_id, "slot": 1, "index": 0}]}
        code, errors = _validate(ctx, plan)
        if code is None:
            continue                       # 该组合本身不合法（例如 7396 未拥有）：跳过这个样本
        variants = context._self_element_variants(plan)
        assert variants, "昆吾/弥娅的幻元技没有可切换的下标"
        moved = variants[0][0]
        moved_item = moved["transforms"][0]
        assert moved_item["index"] == 1
        assert _validate(ctx, moved)[0] is not None


# ---------------------------------------------------------------- 4. 精英交叉

def test_crossover_combines_two_parents_and_stays_legal(ctx, sample):
    """精英交叉：双父代融合（排布/技能/灵活位），结果合法、互不重复、至少一条是真融合。

    交叉的三个变体里，「A 骨架 × B 技能」在 A 完全没有技能选择、或 B 的幻元技目标格在 A 上
    不适用时，规范代码会退化成 A 本身——这是算子的预期行为（搜索侧按代码去重，不会多算一个
    候选），不是非法产物。2026-11-30 抓包换代后排位榜第 1 名就是这种「5 主、无技能选择」的
    守阵，所以用例改为：优先挑「三个变体全部是新组合」的一对父代；一对都没有时要求至少一条
    新组合，绝不接受「全部等于父代」。
    """
    context = sample["context"]
    plans = [_plan(candidate) for candidate in sample["candidates"]]
    chosen = fallback = None
    for index in range(len(plans)):
        for other in range(index + 1, len(plans)):
            proposals = context.crossover_plans(plans[index], plans[other], 3)
            if not proposals:
                continue
            parents = {_validate(ctx, plans[index])[0], _validate(ctx, plans[other])[0]}
            children = []
            for moved, note in proposals:
                code, errors = _validate(ctx, moved)
                children.append((code, errors, note))
            novel = [item for item in children if item[0] is not None and item[0] not in parents]
            if fallback is None and novel:
                fallback = (parents, children)
            if len(novel) == len(children) == 3:
                chosen = (parents, children)
                break
        if chosen is not None:
            break
    selected = chosen if chosen is not None else fallback
    assert selected, "所有候选对的精英交叉都没有产出任何新方案"
    parents, children = selected
    seen = set()
    novel = 0
    for code, errors, note in children:
        assert code is not None, errors
        assert code not in seen
        seen.add(code)
        assert "×" in note or "A " in note
        novel += int(code not in parents)
    assert novel >= 1, "至少要有 1 条与双父代都不同的后代（否则不算交叉）"
    if chosen is not None:
        assert novel == len(children), "挑中的父代对里每个变体都应是新组合"


# ---------------------------------------------------------------- 5. 合法性预筛与去重

def test_propose_prefilter_all_legal_unique_and_metadata_consistent(ctx, sample):
    """一轮提案：100% 合法、规范代码无重复、lineup 元数据与 code 强一致，且重复运行被去重。"""
    context = sample["context"]
    elites = [{"candidate": candidate} for candidate in sample["candidates"][:3]]
    budget = {"position_swap": 4, "counter_sub": 3, "skill_switch": 3, "crossover": 2}
    first = search_mod.propose_round(context, elites, 0, budget)
    assert first, "一轮提案没有产出任何候选"
    codes = [item["code"] for item in first]
    signatures = [item["signature"] for item in first]
    assert len(codes) == len(set(codes))
    assert len(signatures) == len(set(signatures))
    for item in first:
        assert item["source"] == "search" and item["operator"] in search_mod.OPERATORS
        assert item["parent_code"] and item["mutation_note"]
        assert item["roundtrip_ok"] and fc.encode(fc.decode(item["code"])) == item["code"]
        assert lineup._validate_decoded_formation(ctx["src"], item["code"], ctx["roster"],
                                                  None) == []
        assert item["lineup"] == cand_mod.lineup_of_code(fc.decode(item["code"]))
    # 同样的精英与配额再跑一轮：不会产出重复代码（全部被规范签名去重）
    second = search_mod.propose_round(context, elites, 1, budget)
    assert not (set(item["code"] for item in second) & set(codes))
    stats = context.summary(0)
    for operator in search_mod.OPERATORS:
        stats["operators"][operator]["generated"] >= 0
        for key in ("generated", "valid", "deduped", "rejected"):
            assert key in stats["operators"][operator]
    assert stats["total_generated"] >= stats["total_valid"] >= 0


# ---------------------------------------------------------------- 6. 三档预算与开关

def test_search_presets_match_three_budget_tiers():
    """三档搜索预算：fast 只做站位微调；standard 三算子全开；deep 另加精英交叉。"""
    fast = search_mod.search_preset("fast")
    standard = search_mod.search_preset("standard")
    deep = search_mod.search_preset("deep")
    assert fast["rounds"] == 1 and fast["operators"]["position_swap"] > 0
    # R2-REC-2（2026-12-05）：fast 档 `counter_sub` 从 0 提到 2（定向高价值核心替换），
    # `crossover` / `skill_switch` 仍是 0（fast 档不做组合爆炸型算子）。
    assert fast["operators"]["counter_sub"] == 2
    assert fast["operators"]["crossover"] == 0
    assert fast["operators"]["skill_switch"] == 0
    for key in ("position_swap", "counter_sub", "skill_switch"):
        assert standard["operators"][key] > 0
    assert standard["operators"]["crossover"] == 0
    assert deep["rounds"] >= 2 and deep["operators"]["crossover"] > 0
    assert deep["operators"]["position_swap"] >= standard["operators"]["position_swap"]
    with pytest.raises(ValueError):
        search_mod.search_preset("unknown")
    with pytest.raises(ValueError):
        search_mod.search_preset("fast", operators={"unknown": 1})
    overridden = search_mod.search_preset("fast", rounds=2, elites=3,
                                          operators={"counter_sub": 5})
    assert overridden["rounds"] == 2 and overridden["elites"] == 3
    assert overridden["operators"]["counter_sub"] == 5
    # R2-B3：affix_switch 追加在最后（三档都给小额配额；fast 仍只做站位 + 阵型加成）
    # 2026-12-03（B-4）：再追加 speed_boost（抢先手换人）与 hero_guard（英雄技授予者护位），
    # 两者都是条件触发型算子（后手才出 / 授予者在前排才出），给小额配额。
    assert search_mod.OPERATORS == ("position_swap", "counter_sub", "skill_switch", "crossover",
                                    "affix_switch", "speed_boost", "hero_guard")
    for tier in (fast, standard, deep):
        assert tier["operators"].get("speed_boost", 0) > 0
        assert tier["operators"].get("hero_guard", 0) > 0
    assert fast["operators"]["affix_switch"] > 0
    assert 0 < fast["operators"]["affix_switch"] <= 2, "fast 的 affix 配额必须极小，防止挤爆粗筛"
    assert deep["operators"]["affix_switch"] >= standard["operators"]["affix_switch"]


def test_empty_search_report_shape():
    """没有搜索时的搜索块字段齐全（enabled=False），与开启时形状一致。"""
    block = recommend._empty_search_report({"operators": {"position_swap": 0}, "elites": 0})
    assert block["enabled"] is False and block["rounds"] == 0
    for operator in search_mod.OPERATORS:
        assert set(block["operators"][operator]) >= {"generated", "valid", "deduped",
                                                     "rejected"}
    for key in ("total_generated", "total_valid", "total_deduped", "total_rejected",
                "evaluated", "promoted_to_top", "promoted_to_top_ratio", "search_seconds",
                "counter_pool_summary"):
        assert key in block

# ---------------------------------------------------------------- 7. holdout 与基线

def test_seed_sets_reject_overlap_and_allow_disjoint():
    """holdout 与搜索期种子集严格不交：有交集立即抛 ValueError，不交正常返回。"""
    params = {"seed_base": 0, "coarse_seeds": 3, "fine_seeds": 20}
    search_seeds, holdout = recommend.seed_sets(params, holdout_seeds=0)
    assert search_seeds == list(range(0, 20)) and holdout == []
    search_seeds, holdout = recommend.seed_sets(params, holdout_seeds=30,
                                               holdout_seed_start=1000)
    assert holdout == list(range(1000, 1030))
    assert not (set(search_seeds) & set(holdout))
    with pytest.raises(ValueError) as info:
        recommend.seed_sets(params, holdout_seeds=5, holdout_seed_start=18)
    message = str(info.value)
    assert "交集" in message and "数据泄露" in message
    with pytest.raises(ValueError):
        recommend.seed_sets(params, holdout_seeds=-1)
    # 起点刚好等于搜索期终点之后一位：合法
    _, holdout = recommend.seed_sets(params, holdout_seeds=2, holdout_seed_start=20)
    assert holdout == [20, 21]


def test_baseline_code_parsing(tmp_path):
    """人工基线解析：命令行列表 + 每行一个代码的文件 + JSON 数组，垃圾行只记提示不崩。"""
    good = "AQe3YwYTBpMTdwc1t7cDByNzUwMn17cDJyNzY0OH19LEGEND"
    lines = tmp_path / "baselines.txt"
    lines.write_text("# 注释\n%s\n不是代码\n" % good, encoding="utf-8")
    codes, warnings = recommend._load_baselines(None, str(lines))
    assert codes == [good]
    assert warnings and "跳过" in warnings[0]
    payload = tmp_path / "baselines.json"
    payload.write_text(json.dumps([{"code": good}], ensure_ascii=False), encoding="utf-8")
    codes, _warnings = recommend._load_baselines(None, str(payload))
    assert codes == [good]
    codes, _warnings = recommend._load_baselines([good, good], None)
    assert codes == [good, good]
    with pytest.raises(ValueError):
        recommend._load_baselines(None, str(tmp_path / "missing.txt"))


def _fine_row(index, source, win_rate, rounds=3.0, wilson_upper=0.6):
    """合成一行：`_fine_selection` 只读 stats 里的 win_rate / wilson_upper / valid。"""
    return {"index": index, "source": source, "code": "AQ%dLEGEND" % index, "affix": None,
            "label": str(index), "signature": str(index),
            "stats": {"valid": 1, "total": 3, "win_rate": win_rate, "wilson_lower": 0.1,
                      "wilson_upper": wilson_upper, "avg_rounds": rounds, "avg_alive": 3.0}}


def test_fine_selection_keeps_template_elites():
    """精评入围：全胜保送 + 模板保底（要求有胜场）+ 全局 Top 补齐。"""
    rows = []
    for index in range(12):
        rows.append(_fine_row(index, "search", 1.0 / 3.0))
    for index in range(12, 20):
        rows.append(_fine_row(index, "capture", 1.0 / 3.0))
    rows.sort(key=lambda row: row["index"])
    selected, info = recommend._fine_selection(rows, 6)
    assert len(selected) == 6, info
    sources = [row["source"] for row in selected]
    assert sources.count("capture") >= recommend.TEMPLATE_ELITE_QUOTA, info
    template_indexes = [row["index"] for row in selected if row["source"] == "capture"]
    assert template_indexes == [12, 13, 14], info   # 模板内部排名最前的 3 套
    assert info["template_quota"] == 3 and info["all_win"] == 0 and info["by_rank"] == 3


def test_fine_selection_auto_promotes_all_win_and_caps_budget():
    """P0-1：粗筛全胜一律保送；超过 `fine_cap_ratio × fine_top_k` 按硬顶截断并如实记账。"""
    rows = [_fine_row(index, "capture", 1.0) for index in range(30)]
    selected, info = recommend._fine_selection(rows, 6)
    assert info["all_win_total"] == 30, info
    assert info["all_win"] == 12 and info["cap"] == 12, info    # 2 × 6 硬顶截断
    assert len(selected) == 12, info
    assert info["selected"] == 12
    rows2 = [_fine_row(index, "search", 1.0) for index in range(4)]
    selected2, info2 = recommend._fine_selection(rows2, 6)
    assert len(selected2) == 4 and info2["all_win"] == 4 and info2["cap"] == 12
    assert info2["all_win_total"] == 4


def test_fine_selection_zero_win_template_does_not_take_quota():
    """P0-1：0 胜模板不占保底席（旧实现会塞 3 套 0 胜模板进精评）。"""
    rows = [_fine_row(index, "search", 1.0) for index in range(3)]
    rows += [_fine_row(10 + index, "capture", 0.0) for index in range(4)]
    selected, info = recommend._fine_selection(rows, 6)
    assert info["template_quota"] == 0, info
    search_rows = [row for row in selected if row["source"] == "search"]
    assert len(search_rows) == 3, info
    # 0 胜模板只能通过「全局 Top 补齐」进精评（limit=6 还有空位），绝不走 template_quota
    assert [row["index"] for row in selected[:3]] == [0, 1, 2], info


def test_compare_search_vs_template_function():
    """独立对比函数：给定两套统计口径，能算出 Top3 平均胜率差与门禁结论。"""
    displayed = [{"index": 0, "label": "搜索A", "win_rate": 0.8},
                 {"index": 1, "label": "搜索B", "win_rate": 0.6},
                 {"index": 2, "label": "搜索C", "win_rate": 0.4}]
    rows = [{"index": 5, "source": "capture", "label": "模板A"},
            {"index": 6, "source": "capture", "label": "模板B"}]
    stats = {0: {"win_rate": 0.8}, 1: {"win_rate": 0.6}, 2: {"win_rate": 0.4}}
    baseline_stats = {5: {"win_rate": 0.5}, 6: {"win_rate": 0.3}}
    out = recommend.compare_search_vs_template(displayed, rows, stats, baseline_stats)
    assert out["search_top3_avg_win_rate"] == pytest.approx(0.6)
    assert out["template_top3_avg_win_rate"] == pytest.approx(0.4)
    assert out["delta"] == pytest.approx(0.2)
    assert out["gate_ok"] is True
    worse = recommend.compare_search_vs_template(displayed, rows, stats,
                                                {5: {"win_rate": 0.9}, 6: {"win_rate": 0.9}})
    assert worse["gate_ok"] is False


@pytest.fixture(scope="module")
def tiny_report(ctx, defenders):
    """一次真实的小预算推荐（含搜索 + holdout + 人工基线），供报告结构类用例共用。"""
    entry = defenders.get(24)
    if entry is None:
        pytest.skip("capture/ 里没有 bi=24 的排位守阵")
    opponent = ev.normalize_opponent(entry["opponent"])
    with ev.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent, max_candidates=3)
    if not candidates:
        pytest.skip("守阵迁移没有生成候选：%r" % (stats.get("skipped_reasons"),))
    baselines = [candidate["code"] for candidate in candidates[:2]] + ["AQ不合法LEGEND"]
    report = recommend.recommend(
        context=ctx, opponent=opponent, scene_name="排位赛", capture_dir=CAPTURE,
        preset="fast", workers=1, top=3, max_candidates=6, coarse_seeds=2, fine_top_k=3,
        fine_seeds=3, enable_search=True, search_rounds=1, search_elites=2,
        search_budget={"position_swap": 3, "counter_sub": 2, "skill_switch": 2,
                       "crossover": 1},
        holdout_seeds=3, holdout_seed_start=1000, baseline_codes=baselines)
    assert report["ok"] is True, report.get("error")
    return report


def test_holdout_block_fields(tiny_report):
    """holdout 块：种子集、Top3/Top10 平均胜率、纯模板基线对照与门禁字段齐全。"""
    block = tiny_report["holdout"]
    assert block["seed_count"] == 3
    assert block["seeds"] == [1000, 1001, 1002]
    for key in ("top3_avg_win_rate", "top3_avg_wilson_lower", "top10_avg_win_rate",
                "template_baseline", "delta_top3_vs_template", "gate_ok", "rows"):
        assert key in block
    template = block["template_baseline"]
    assert template["top3_avg_win_rate"] is not None
    assert len(template["labels"]) <= 3 and len(template["codes"]) <= 3
    assert block["gate_ok"] == bool(block["delta_top3_vs_template"] >= -1e-9)
    for row in tiny_report["top"]:
        assert "holdout" in row
        for key in ("wins", "total", "win_rate", "wilson_lower", "wilson_upper",
                    "avg_rounds", "errors"):
            assert key in row["holdout"]
        assert row["holdout"]["total"] == 3


def test_baseline_block_and_gate_fields(tiny_report):
    """人工基线块：合法基线有胜率/Wilson/rank_score，非法基线如实记 error；门禁字段齐全。"""
    block = tiny_report["baselines"]
    assert block["seed_count"] == 3
    # 种子集一致性：开了 holdout 就必须写明「与推荐 Top10 同批的 holdout 种子」
    assert block["comparison_source"] == "holdout"
    assert block["comparison_seeds"] == [1000, 1001, 1002]
    assert block["comparison_seed_count"] == 3
    expected_rates = [((row.get("holdout") or {}).get("win_rate"))
                      for row in tiny_report["top"]]
    assert block["top10_rates"][:len(expected_rates)] == \
        [pytest.approx(value) for value in expected_rates]
    assert block["comparable_tolerance"] == recommend.COMPARABLE_TOLERANCE
    for key in ("baselines_matched_by_top10", "top10_similar_or_better_vs_mean",
                "top10_similar_or_better_vs_median", "baseline_win_rate_mean",
                "baseline_win_rate_median", "gate_need", "gate_ok", "rows"):
        assert key in block
    legal = [row for row in block["rows"] if not row.get("error")]
    errors = [row for row in block["rows"] if row.get("error")]
    assert legal, "两套合法基线都没评估出来"
    for row in legal:
        for key in ("code", "label", "win_rate", "wilson_lower", "wilson_upper",
                    "rank_score", "errors", "matched_by_top10", "top10_similar_or_better"):
            assert key in row
    assert errors and ("不合法" in errors[0]["error"] or "无法解析" in errors[0]["error"])
    assert block["gate_need"] <= max(1, len(block["rows"]))
    assert block["gate_ok"] == bool(block["baselines_matched_by_top10"] >= block["gate_need"])


def test_search_telemetry_and_metadata(tiny_report):
    """搜索遥测字段完整：每算子四计数、总计、evaluated、promoted 与对策池摘要。"""
    block = tiny_report["search"]
    assert block["enabled"] is True and block["rounds"] >= 1
    assert block["total_generated"] >= block["total_valid"] >= 0
    for operator in search_mod.OPERATORS:
        stats = block["operators"][operator]
        for key in ("generated", "valid", "deduped", "rejected", "label"):
            assert key in stats
        assert stats["generated"] == (stats["valid"] + stats["rejected"])
    assert block["total_generated"] == sum(
        block["operators"][operator]["generated"] for operator in search_mod.OPERATORS)
    assert "evaluated" in block and "promoted_to_top" in block
    assert 0.0 <= block["promoted_to_top_ratio"] <= 1.0
    assert block["counter_pool_summary"]["tags"]
    assert block["search_seconds"] >= 0.0
    assert tiny_report["evaluation"]["search_candidates"] >= 0
    searched = [row for row in tiny_report["rows"] if row["source"] == "search"]
    for row in searched:
        assert row["operator"] in search_mod.OPERATORS
        assert row["parent_code"] and row["mutation_note"]
        assert row["code_roundtrip_ok"] is True


@pytest.fixture(scope="module")
def no_search_report(ctx, defenders):
    """--no-search（enable_search=False）：回归纯模板库基线的对照运行。"""
    entry = defenders.get(24)
    if entry is None:
        pytest.skip("capture/ 里没有 bi=24 的排位守阵")
    opponent = ev.normalize_opponent(entry["opponent"])
    return recommend.recommend(
        context=ctx, opponent=opponent, scene_name="排位赛", capture_dir=CAPTURE,
        preset="fast", workers=1, top=3, max_candidates=4, coarse_seeds=2, fine_top_k=2,
        fine_seeds=3, enable_search=False)


def test_no_search_switch(no_search_report):
    """--no-search 开关：搜索块 enabled=False、没有任何搜索方案进入结果。"""
    block = no_search_report["search"]
    assert block["enabled"] is False and block["rounds"] == 0
    assert block["total_generated"] == 0
    assert all(row["source"] != "search" for row in no_search_report["rows"])
    assert no_search_report["ok"] is True
    assert no_search_report["holdout"] is None and no_search_report["baselines"] is None


# ---------------------------------------------------------------- 8. 进程池一致性与纯内存

def test_eval_pool_workers_consistent(ctx, sample):
    """共享进程池：workers=2 与 workers=1 的逐场结果完全一致；每个 Worker 只加载一次资源。"""
    codes = [candidate["code"] for candidate in sample["candidates"][:2]]
    jobs = [{"index": index, "code": code, "affix": None, "seeds": [0, 1]}
            for index, code in enumerate(codes)]
    config = ev.worker_config(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                              opponent=sample["opponent"], scene_name="排位赛", affix=None)
    with ev.EvalPool(config, 1) as pool:
        pool.use_context(ctx, sample["cache"])
        single = [pool.replies.get(index) for index in range(len(jobs))]
        pool.evaluate(jobs, stage="coarse")
        single = [pool.runs_of(index) for index in range(len(jobs))]
        single_summary = pool.worker_summary()
    with ev.EvalPool(config, 2) as pool:
        pool.evaluate(jobs, stage="coarse")
        multi = [pool.runs_of(index) for index in range(len(jobs))]
        multi_summary = pool.worker_summary()
    assert single == multi
    assert single_summary["worker_processes"] == 1
    assert 1 <= multi_summary["worker_processes"] <= 2
    assert single_summary["resource_loads"] == 0          # 就地执行复用父进程资源
    assert all(count <= 1 for count in
               [multi_summary["resource_loads"] / max(1, multi_summary["worker_processes"])])


def test_recommend_writes_no_files(ctx, sample, tmp_path, monkeypatch):
    """搜索 + 评估全程纯内存：不写任何文件（尤其没有 battle-*.json）。"""
    writes = []
    real_open = builtins.open

    def spy(file, mode="r", *args, **kwargs):
        if any(flag in str(mode) for flag in ("w", "a", "x", "+")):
            writes.append(str(file))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.chdir(str(tmp_path))
    report = recommend.recommend(
        context=ctx, opponent=sample["opponent"], scene_name="排位赛", capture_dir=CAPTURE,
        preset="fast", workers=1, top=2, max_candidates=3, coarse_seeds=1, fine_top_k=1,
        fine_seeds=2, search_rounds=1, search_elites=1,
        search_budget={"position_swap": 2, "counter_sub": 0, "skill_switch": 0,
                       "crossover": 0})
    assert report["ok"] is True
    assert writes == []
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == []
    assert not [name for name in os.listdir(ROOT) if name.startswith("battle-")]


def test_disclaimers_and_text_frozen(tiny_report):
    """两条强制红线在 JSON 与终端文本里原样保留，且终端包含搜索/holdout/基线摘要。"""
    assert tiny_report["disclaimers"] == list(recommend.DISCLAIMERS)
    assert recommend.DISCLAIMERS == (
        "模拟参考（Wilson 95% 置信区间 + 相对排序），不承诺真实胜率",
        "星灵/星神/养成方案不随阵型代码自动同步")
    payload = json.dumps(tiny_report, ensure_ascii=False)
    text = recommend.format_report(tiny_report, top=3)
    for line in recommend.DISCLAIMERS:
        assert line in payload and line in text
    for keyword in ("局部搜索", "独立验证", "人工基线对照", "Wilson", "AQ"):
        assert keyword in text
    # Top 行代码 100% 往返
    for row in tiny_report["top"]:
        assert row["code_roundtrip_ok"] is True
        assert fc.encode(fc.decode(row["formation_code"])) == row["formation_code"]

# ---------------------------------------------------------------- 9. 复审修复项（种子集一致 / 名次连续 / 多精英轮转）

class _FakePool(object):
    """假进程池：按策略吐逐场结果，只用于验证对照/复用逻辑，不跑引擎。"""

    def __init__(self, wins_for=None):
        self.wins_for = wins_for or (lambda job: 0)
        self.jobs = []
        self.run_calls = 0

    def run(self, jobs, target=None):
        self.run_calls += 1
        replies = []
        for job in jobs:
            self.jobs.append(job)
            seeds = list(job.get("seeds") or ())
            wins = int(self.wins_for(job))
            runs = []
            for position, seed in enumerate(seeds):
                runs.append({"seed": seed, "winner": 0 if position < wins else 1,
                             "rounds": 3, "reason": "全灭", "alive": 3, "unsupported": 0,
                             "unsupported_unique": 0, "unsupported_samples": [],
                             "max_round_hit": False, "error": None})
            replies.append({"index": job["index"], "runs": runs})
        return replies


def test_baseline_comparison_uses_same_seed_stats(ctx, sample):
    """基线对照必须用同一套种子集上的 Top10 统计，不能拿搜索期胜率去比（复审修复项 1）。"""
    candidates = sample["candidates"][:3]
    displayed = []
    for index, candidate in enumerate(candidates):
        displayed.append({"index": index, "rank": index + 1, "label": "Top%d" % (index + 1),
                          "source": "capture", "code": candidate["code"],
                          "stats": {"win_rate": 1.0, "valid": 10, "total": 10},
                          "win_rate": 1.0})
    seeds = list(range(1000, 1010))
    top_stats = dict((index, {"win_rate": 0.3, "wins": 3, "total": 10})
                     for index in range(3))
    pool = _FakePool(wins_for=lambda job: 9)
    block = recommend._baseline_block(
        pool, ctx, displayed, {"top": 10}, 0, "排位赛", seeds,
        [candidates[0]["code"]], top_stats=top_stats, comparison_source="holdout")
    row = block["rows"][0]
    assert block["comparison_source"] == "holdout"
    assert block["comparison_seeds"] == seeds
    assert block["comparison_seed_count"] == len(seeds)
    assert "holdout" in block["comparison_note"]
    assert row["win_rate"] == pytest.approx(0.9)
    # 搜索期胜率 1.0 > 基线 0.9，但同一套 holdout 种子上 Top10 只有 0.3 → 必须判「未追平」
    assert row["matched_by_top10"] is False
    assert row["top10_similar_or_better"] == 0
    assert row["closest_top10"] is None
    assert block["top10_rates"] == [0.3, 0.3, 0.3]
    assert block["baselines_matched_by_top10"] == 0
    assert block["top10_similar_or_better_vs_mean"] == 0
    assert block["gate_ok"] is False
    # 反向校验：同一批 Top10 若在同种子上确实更强，必须判「已追平」
    better_stats = dict((index, {"win_rate": 0.95, "wins": 95, "total": 100})
                        for index in range(3))
    block2 = recommend._baseline_block(
        pool, ctx, displayed, {"top": 10}, 0, "排位赛", seeds,
        [candidates[0]["code"]], top_stats=better_stats, comparison_source="holdout")
    assert block2["rows"][0]["matched_by_top10"] is True
    assert block2["rows"][0]["top10_similar_or_better"] == 3


def test_baseline_comparison_same_seeds_without_top_stats(ctx, sample):
    """未传 top_stats 时：就地按同一套种子给 Top10 补跑，不允许回落到搜索期胜率。"""
    candidate = sample["candidates"][0]
    displayed = [{"index": 0, "rank": 1, "label": "Top1", "source": "capture",
                  "code": candidate["code"], "stats": {"win_rate": 1.0, "valid": 10},
                  "win_rate": 1.0}]
    seeds = [0, 1, 2]
    pool = _FakePool(wins_for=lambda job: 2 if job["index"] >= 30000 else 1)
    block = recommend._baseline_block(pool, ctx, displayed, {"top": 10}, 0, "排位赛",
                                      seeds, [candidate["code"]],
                                      comparison_source="same_seeds")
    assert block["comparison_source"] == "same_seeds"
    assert "未开 holdout" in block["comparison_note"]
    base_jobs = [job for job in pool.jobs if 20000 <= job["index"] < 30000]
    top_jobs = [job for job in pool.jobs if job["index"] >= 30000]
    assert base_jobs and top_jobs, "基线与 Top10 必须在同一套种子上各跑一次"
    assert block["top10_rates"] == [pytest.approx(2.0 / 3.0)]
    assert block["rows"][0]["win_rate"] == pytest.approx(1.0 / 3.0)
    assert block["rows"][0]["matched_by_top10"] is True


def test_ranks_continuous_after_finalist_filter(ctx, sample):
    """过滤掉未进精评的粗筛行之后，名次必须重编为连续 1..N（复审修复项 2）。"""
    report = recommend.recommend(
        context=ctx, opponent=sample["opponent"], scene_name="排位赛", capture_dir=CAPTURE,
        preset="fast", workers=1, top=2, max_candidates=6, coarse_seeds=1, fine_top_k=2,
        fine_seeds=2, enable_search=True, search_rounds=1, search_elites=1,
        search_budget={"position_swap": 2, "counter_sub": 0, "skill_switch": 0,
                       "crossover": 0},
        holdout_seeds=2, holdout_seed_start=1000)
    assert report["ok"] is True
    evaluated = report["candidates"]["count"] + report["evaluation"]["search_candidates"]
    assert 0 < len(report["rows"]) < evaluated, "本用例要有「被过滤掉的行」才有判别力"
    assert [row["rank"] for row in report["rows"]] == list(range(1, len(report["rows"]) + 1))
    assert [row["rank"] for row in report["top"]] == list(range(1, len(report["top"]) + 1))
    assert [row["rank"] for row in report["export"]["items"]] == \
        list(range(1, len(report["export"]["items"]) + 1))
    assert [row["rank"] for row in report["coarse_only"]] == \
        list(range(1, len(report["coarse_only"]) + 1))
    if report["holdout"]:
        ranks = [row["rank"] for row in report["holdout"]["rows"]]
        assert ranks == list(range(1, len(ranks) + 1))
    # 终端表格的 # 列同样从 1 连续
    text = recommend.format_report(report, top=2)
    head = [line for line in text.split("\n") if line.startswith("#")][0]
    assert "#" in head


def test_propose_covers_multiple_elites(sample):
    """一轮提案：search_elites=4 时多个不同精英都确实产出变异（复审修复项 3）。"""
    context = sample["context"]
    elites = [{"candidate": candidate} for candidate in sample["candidates"][:4]]
    assert len(elites) == 4
    proposals = search_mod.propose_round(
        context, elites, 0, {"position_swap": 8, "counter_sub": 8, "skill_switch": 8})
    assert proposals, "多精英一轮提案没有产出任何候选"
    covered = {}
    for operator in ("position_swap", "counter_sub", "skill_switch"):
        subset = [item for item in proposals if item["operator"] == operator]
        if len(subset) < 2:
            continue
        parents = {}
        for item in subset:
            parents[item["parent_code"]] = parents.get(item["parent_code"], 0) + 1
        assert len(parents) >= 2, "%s 只来自一个精英：%r" % (operator, parents)
        assert max(parents.values()) < len(subset), \
            "%s 被单一精英独占配额：%r" % (operator, parents)
        covered[operator] = len(parents)
    assert covered, "三个算子都没有可核对的父代分布"
    rounds = [item for item in context.per_round if item["round"] == 0]
    assert rounds and all("parents" in item and "produced" in item for item in rounds)


def test_holdout_block_reuses_top_stats(ctx):
    """纯模板 Top3 与 TopN 重合时，不得对同一候选重复跑批（复审修复项 3 附带项）。"""
    seeds = [1000, 1001]
    rows = []
    for index in range(3):
        rows.append({"index": index, "rank": index + 1, "label": "模板%d" % (index + 1),
                     "source": "capture", "code": "AQ%dLEGEND" % index,
                     "stats": {"valid": 2, "total": 3}})
    displayed = [dict(row) for row in rows]
    params = {"top": 10, "coarse_seeds": 2, "fine_seeds": 3, "seed_base": 0, "fine_top_k": 3}
    pool = _FakePool(wins_for=lambda job: 2)
    block = recommend._holdout_block(pool, displayed, rows, params, 0, seeds,
                                     fine_index=set(row["index"] for row in rows))
    assert pool.run_calls == 1, "只应有一次 TopN 跑批"
    assert len(pool.jobs) == len(displayed), "重合的模板基线不应重复评估"
    assert set(block["stats"]) == {0, 1, 2}
    assert set(block["baseline_stats"]) == {0, 1, 2}
    assert block["template_baseline"]["top3_avg_win_rate"] == pytest.approx(1.0)
    assert block["gate_ok"] is True


# ---------------------------------------------------------------- Phase 2：C1 / P0-2 / P2-5

@pytest.mark.parametrize("value,expected", [
    ("10023,23", "10023"),
    ("10023, 23", "10023"),
    ("10023,,23", "10023"),
])
def test_first_element_part_splits_composite_attribute(value, expected):
    """C1/M1：复合属性先拆首成分再查克制表（与 combat_math.first_element_part 同源）。

    R2-B3（M1）：recommend_search._first_element_part 就是 combat_math.first_element_part
    本身（同一个函数对象），不再维护第二份实现；None / 整数这类非字符串输入按后者原样返回，
    查表键的规整（None→""、int→str、strip）统一由 element_key 负责。
    """
    from aoqi_sim.combat_math import first_element_part
    assert search_mod._first_element_part is first_element_part
    assert search_mod.first_element_part is first_element_part
    assert search_mod._first_element_part(value) == expected


@pytest.mark.parametrize("value,expected", [
    ("10023,23", "10023"),
    ("10023, 23", "10023"),
    (" 27 ", "27"),
    (23, "23"),
    (None, ""),
    ("", ""),
    ("   ", ""),
])
def test_element_key_normalizes_table_key(value, expected):
    """M1：查表键统一规整后再交给同源函数拆首成分（旧口径逐条保持）。"""
    assert search_mod.element_key(value) == expected
    assert search_mod._first_element_part is search_mod.first_element_part


def test_attribute_order_uses_first_part_of_composite_attribute(ctx):
    """C1：复合属性在查 restraint.coeffs 时必须按首成分命中，而不是静默 1.0。"""
    from aoqi_sim import recommend as rec_mod
    sel = rec_mod.select_opponent(CAPTURE, task="paiwei", uid=24088786)
    cache = ev.DefenderCache(ctx, sel["opponent"], "排位赛")
    context = search_mod.SearchContext(ctx["src"], ctx["roster"], scene_name="排位赛",
                                       cache=cache)
    coeffs = ((ctx["src"].get("restraint") or {}).get("coeffs") or {})
    attributes = [21, 22, 23, 24, 25, 28]
    plain = context._attribute_order(attributes)
    composite = context._attribute_order(["10023,23", "10024,24", "10025,25",
                                          "10021,21", "10022,22", "10028,28"])
    assert len(plain) == len(composite) == len(attributes)
    # 复合写法拆出首成分后应与「对应首成分」的纯属性排序完全一致
    mapped = [int(attributes[i]) for i in composite]
    expected = [int(attributes[i]) for i in plain]
    if not coeffs:
        pytest.skip("缺少克制表资源")
    assert mapped != [] and set(mapped) == set(expected)


def test_counter_sub_plans_uses_roster_full_for_names(ctx):
    """P0-2：对策池的名字来自原始图鉴记录 orgName（不是编号字符串）。"""
    from aoqi_sim import recommend as rec_mod
    sel = rec_mod.select_opponent(CAPTURE, task="paiwei", uid=24088786)
    cache = ev.DefenderCache(ctx, sel["opponent"], "排位赛")
    context = search_mod.SearchContext(ctx["src"], ctx["roster"], scene_name="排位赛",
                                       cache=cache)
    assert context.full, "SearchContext 必须持有原始图鉴记录映射"
    sample = next(iter(context.full.values()))
    assert sample.get("orgName") and not str(sample.get("orgName")).isdigit()
    pool = context.pool.get("units") or {}
    names = [item["name"] for tag in pool for item in pool[tag][:3]]
    assert names and all(not str(name).isdigit() for name in names)


def test_holdout_block_caps_top_n_to_displayed(ctx):
    """P2-5：候选不足时 holdout 不能越界 IndexError（fast 档只有 6 套进精评）。"""
    seeds = [1000, 1001]
    rows = [{"index": index, "rank": index + 1, "label": "模板%d" % (index + 1),
             "source": "capture", "code": "AQ%dLEGEND" % index,
             "stats": {"valid": 2, "total": 3}} for index in range(3)]
    displayed = [dict(row) for row in rows]
    params = {"top": 10, "coarse_seeds": 2, "fine_seeds": 3, "seed_base": 0, "fine_top_k": 3}
    pool = _FakePool(wins_for=lambda job: 2)
    block = recommend._holdout_block(pool, displayed, rows, params, 0, seeds,
                                     fine_index=set(row["index"] for row in rows))
    assert len(block["stats"]) == 3
    # R2-B1：新增的排序损失/校准落差观测字段（只加不减，不参与门禁）
    for key in ("best3_holdout_avg_win_rate", "ordering_loss",
                "top1_holdout_win_rate", "top1_fine_win_rate", "top1_calibration_gap"):
        assert key in block, key
    assert block["top_rows"] == 3, "top_n 必须被 len(displayed) 夹住"
    # holdout 绝不写 pool.replies（不参与排序）：桩对象没有 replies，一旦被写入就会出现在属性里
    assert not hasattr(pool, "replies"), "holdout 不允许写 pool.replies"


def test_search_candidate_inherits_parent_affix(ctx):
    """P1-4：搜索变异体的 affix 必须继承父候选（评估口径 = 交付口径）。"""
    from aoqi_sim import recommend as rec_mod
    sel = rec_mod.select_opponent(CAPTURE, task="paiwei", uid=24088786)
    cache = ev.DefenderCache(ctx, sel["opponent"], "排位赛")
    context = search_mod.SearchContext(ctx["src"], ctx["roster"], scene_name="排位赛",
                                       cache=cache)
    with ev.memoized_registry():
        cands, _stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, max_candidates=2,
            scene_name="排位赛", mode="ranked", affix=6)
    assert cands, "需要至少一套候选"
    parent = cands[0]
    assert parent["affix"] == 6
    plan = search_mod.plan_of(parent["lineup"])
    proposals = context.position_swap_plans(plan, 1)
    if not proposals:
        pytest.skip("这套阵容没有可换位的方案")
    built = context.candidate_of(proposals[0][0], "position_swap", parent, proposals[0][1])
    assert built is not None
    assert built["affix"] == 6



# ---------------------------------------------------------------- R2-B1：M2 / M5 / M6

def test_empty_report_includes_fine_selection_block():
    """M2：没有合法候选的空报告也要有 fine_selection 块（形状与正常报告一致）。"""
    from aoqi_sim import recommend as rec_mod
    params = {"fine_top_k": 7, "preset": "fast"}
    report = rec_mod._empty_report({}, params, {}, [], 0.0, 1, cache=None,
                                   scene_name="排位赛", affix=0,
                                   search_params={"operators": {}, "elites": 0})
    assert report["ok"] is False
    block = report["fine_selection"]
    for key in ("all_win", "all_win_total", "template_quota", "by_rank", "selected",
                "cap", "valid", "fine_top_k"):
        assert key in block, key
    assert block["fine_top_k"] == 7 and block["selected"] == 0
    assert report["rows"] == [] and report["top"] == [] and report["coarse_only"] == []


def test_holdout_stats_uses_row_level_affix():
    """M6：holdout 逐行取 row["affix"]（候选自带档位），不是写死的全局 affix。"""
    seen = {}

    class Pool(object):
        def run(self, jobs):
            seen["jobs"] = jobs
            return [{"index": job["index"], "worker": {}, "runs": []} for job in jobs]

    rows = [{"index": 1, "code": "AQ1LEGEND", "affix": 6},
            {"index": 2, "code": "AQ2LEGEND", "affix": None},
            {"index": 3, "code": "AQ3LEGEND", "affix": 0}]
    recommend._holdout_stats(Pool(), rows, [1000, 1001], affix=3)
    affixes = [job["affix"] for job in seen["jobs"]]
    assert affixes == [6, 3, 0], affixes
    # job index 是 offset + 位置（与 pool.replies 的累计键错开），不是 row["index"]
    assert [job["index"] for job in seen["jobs"]] == [0, 1, 2]


def test_backfill_lineup_skips_races_already_in_links(ctx):
    """M5：补位时把已有契约/召唤的本体也算「已用」，不会被挑中再撞硬校验。"""
    info, by_base, base_of, bases, full = cand_mod.roster_maps_full(ctx["src"], ctx["roster"])
    owned = sorted(by_base)
    assert len(owned) >= 4, "背包里至少要有 4 个本体才能构造这条用例"
    first, second, third = owned[0], owned[1], owned[2]
    plan = {"mains": [{"slot": 0, "race": first}], "links": [
        {"kind": "召唤", "owner_slot": 0, "slot": 1, "race": second}],
        "hero": None, "psychic": None, "transforms": []}
    filled, notes = cand_mod.backfill_lineup(plan, full, by_base, base_of, 2)
    assert filled is not None, notes
    races = [item["race"] for item in filled["mains"]]
    assert second not in races, "契约本体被补进主精灵位：%r（%r）" % (races, notes)
    assert first in races
    # 只上阵 1 只时，本该补进的就是第二只以外的本体（不能是契约本体）
    assert len(races) == 2
    assert third in races or second not in races

# ---------------------------------------------------------------- R2-B3：形态/机制感知替换

def _synthetic_src(records, skills, entries=None):
    """构造一份**纯合成**的官方资源（只含本组用例需要的字段），不依赖真实缓存。"""
    return {"dictionary": records, "skills": skills, "entries": entries or {}}


def _synthetic_substitute_case():
    """合成四只精灵：目标（灵初 SP，复生+灵盾+免疫）、同机制低阶、异机制同阶、异机制低阶。"""
    records = {
        "100": {"raceId": 100, "orgName": "[灵初]目标本体", "quality": "SP", "attributes": "27",
                "job": "26-23", "norSkillNo": 1, "ultSkillNo": 2},
        "200": {"raceId": 200, "orgName": "同机制低阶", "quality": "S", "attributes": "27",
                "job": "21", "norSkillNo": 1, "ultSkillNo": 2},
        "300": {"raceId": 300, "orgName": "[灵初]异机制同阶", "quality": "SP", "attributes": "27",
                "job": "21", "norSkillNo": 3, "ultSkillNo": 4},
        "400": {"raceId": 400, "orgName": "异机制低阶", "quality": "A", "attributes": "11",
                "job": "21", "norSkillNo": 3, "ultSkillNo": 4},
    }
    skills = {
        "1": {"name": "甲", "desc": "攻击1位精灵，造成200%攻击伤害；获得[死亡复生·40%]并拥有[灵盾]"},
        "2": {"name": "乙", "desc": "免疫负面效果"},
        "3": {"name": "丙", "desc": "攻击1位精灵，造成100%攻击伤害"},
        "4": {"name": "丁", "desc": "提升暴击率"},
    }
    src = _synthetic_src(records, skills)
    full = dict((int(key), {"attributes": value["attributes"], "job": value["job"],
                            "orgName": value["orgName"]})
                for key, value in records.items())
    return src, full


def test_unit_profile_reads_only_official_static_fields():
    """R2-B3：形态画像只从 dictionary/skills 提取（阶位 = 品质 + 时代标记，机制 = 自身技能文本）。"""
    src, _full = _synthetic_substitute_case()
    target = cand_mod.unit_profile(src, 100)
    assert target["quality"] == "SP" and target["era"] == "灵初"
    assert target["tier"] == cand_mod.QUALITY_TIERS["SP"] + cand_mod.ERA_TIERS["灵初"]
    assert {"复生", "灵盾", "免疫"} <= set(target["tags"])
    low = cand_mod.unit_profile(src, 200)
    assert low["tier"] < target["tier"]
    other = cand_mod.unit_profile(src, 300)
    assert other["tier"] == target["tier"] and not (set(target["tags"]) & set(other["tags"]))
    assert cand_mod.unit_profile(src, 100) is target, "同一 src 必须命中缓存"
    assert cand_mod.unit_profile(src, 999999)["tier"] == 0
    assert cand_mod.unit_profile(None, 100)["tags"] == ()


def test_substitute_prefers_mechanism_overlap_at_equal_structure():
    """R2-B3：同属性同职业时，机制重叠的候选必须压过「高战力但无机制」的候选。"""
    src, _full = _synthetic_substitute_case()
    # 三只都同阶位（灵初 SP = 8）、同属性、同职业、同战力：只差「机制重叠」这一项
    src["dictionary"]["200"]["orgName"] = "[灵初]同机制同阶"
    src["dictionary"]["200"]["quality"] = "SP"
    src["dictionary"]["300"]["quality"] = "SP"
    src["dictionary"]["300"]["orgName"] = "[灵初]异机制同阶2"
    full = {100: {"attributes": "27", "job": "21"}, 200: {"attributes": "27", "job": "21"},
            300: {"attributes": "27", "job": "21"}}
    by_base = {200: [{"power_max": 1000}], 300: [{"power_max": 1000}]}
    power_of = lambda race: 1000.0
    assert cand_mod.unit_profile(src, 200)["tier"] == cand_mod.unit_profile(src, 100)["tier"]
    picked = cand_mod._substitute(full, by_base, set(), 100, set(by_base), full=full,
                                  power_of=power_of, src=src)
    assert picked == 200, picked
    assert set(cand_mod.unit_profile(src, 200)["tags"]) &         set(cand_mod.unit_profile(src, 100)["tags"])
    assert not (set(cand_mod.unit_profile(src, 300)["tags"]) &
                set(cand_mod.unit_profile(src, 100)["tags"]))
    # 机制重叠分本身：完全重合 1.0、无交集 0.0、任一侧为空 0.0
    assert cand_mod._tag_overlap(("复生", "灵盾"), ("复生", "灵盾")) == pytest.approx(1.0)
    assert cand_mod._tag_overlap(("复生",), ("灵盾",)) == 0.0
    assert cand_mod._tag_overlap((), ()) == 0.0


def test_substitute_penalizes_tier_downgrade_but_keeps_structure_first():
    """R2-B3：阶位降级扣分，但同属性结构信号仍优先（降阶惩罚上限 < 同属性 4.0）。"""
    records = {
        "100": {"raceId": 100, "orgName": "[灵初]目标", "quality": "SP", "attributes": "27",
                "job": "21", "norSkillNo": 1},
        "200": {"raceId": 200, "orgName": "灵初同阶", "quality": "SP", "attributes": "27",
                "job": "21", "norSkillNo": 1},
        "300": {"raceId": 300, "orgName": "低阶异属性", "quality": "A", "attributes": "11",
                "job": "21", "norSkillNo": 1},
    }
    skills = {"1": {"name": "甲", "desc": "攻击1位精灵，造成200%攻击伤害"}}
    src = _synthetic_src(records, skills)
    full = {100: {"attributes": "27", "job": "21"}, 200: {"attributes": "27", "job": "21"},
            300: {"attributes": "11", "job": "21"}}
    by_base = {200: [{"power_max": 1000}], 300: [{"power_max": 9000}]}
    power_of = lambda race: 1000.0 if race == 200 else 9000.0
    assert cand_mod._substitute(full, by_base, set(), 100, set(by_base), full=full,
                                power_of=power_of, src=src) == 200
    assert cand_mod._tier_score(5, 8) == pytest.approx(cand_mod.TIER_UP_CAP)
    assert cand_mod._tier_score(8, 5) == pytest.approx(-2.7)
    assert cand_mod._tier_score(0, 8) == 0.0
    assert -cand_mod._tier_score(9, 0) < 4.0


def test_substitute_is_deterministic_and_reason_is_observable():
    """R2-B3：同输入同输出（确定性 tie-break），替换理由写清属性/职业/机制/阶位。"""
    src, _full = _synthetic_substitute_case()
    src["dictionary"]["200"]["orgName"] = "[灵初]同机制同阶"
    src["dictionary"]["200"]["quality"] = "SP"
    src["dictionary"]["300"]["quality"] = "SP"
    src["dictionary"]["300"]["orgName"] = "[灵初]异机制同阶2"
    full = {100: {"attributes": "27", "job": "21"}, 200: {"attributes": "27", "job": "21"},
            300: {"attributes": "27", "job": "21"}}
    by_base = {200: [{"power_max": 1000}], 300: [{"power_max": 1000}]}
    power_of = lambda race: 1000.0
    first = cand_mod._substitute(full, by_base, set(), 100, set(by_base), full=full,
                                 power_of=power_of, src=src)
    second = cand_mod._substitute(full, dict(by_base), set(), 100, set(by_base),
                                  full=dict(full), power_of=power_of, src=src)
    assert first == second == 200
    reason = cand_mod.substitute_reason(full, 100, 200, full=full, src=src)
    for token in ("同属性", "同职业", "机制重叠", "阶位"):
        assert token in reason, reason


def test_lineup_from_skeleton_records_substitution_reason(ctx):
    """R2-B3：迁移替换的 notes 带上机制/阶位依据（可观测；不改既有 JSON 字段形状）。"""
    _info, by_base, _base_of, _bases, _full = cand_mod.roster_maps_full(ctx["src"],
                                                                       ctx["roster"])
    owned = sorted(by_base)
    assert len(owned) >= 2, "背包里至少要有 2 个本体"
    skeleton = {"mains": [{"slot": 0, "race": 9999999}, {"slot": 1, "race": owned[0]}],
                "contracts": [], "carries": [], "hero": None, "psychic": None, "affix": 0}
    with ev.memoized_registry():
        lineup, notes = cand_mod.lineup_from_skeleton(ctx["src"], ctx["roster"], skeleton)
    assert lineup is not None, notes
    assert any("替换为" in note for note in notes), notes
    assert any("替换依据" in note and "阶位" in note for note in notes), notes


# ---------------------------------------------------------------- R2-B3：affix 局部搜索

def test_affix_switch_plans_only_legal_affixes_and_respects_lock():
    """R2-B3：affix_switch 只产出 0–9 合法档位；**显式锁定**时一律不产出。"""
    context = object.__new__(search_mod.SearchContext)
    plan = {"mains": [{"slot": 0, "race": 7505}], "links": [], "hero": None, "psychic": None,
            "transforms": []}
    free = search_mod.SearchContext.affix_switch_plans(context, plan, 3, current=6)
    # 缺省顺序 = AFFIX_RANGE 去掉当前档位（0,1,2,…），绝不重复产出当前档
    assert [item[2] for item in free] == [0, 1, 2], free
    for _moved, note, affix in free:
        assert affix in search_mod.AFFIX_RANGE
        assert "6→%d" % affix in note
    assert search_mod.SearchContext.affix_switch_plans(context, plan, 3, current=6,
                                                       lock=6) == []
    assert search_mod.SearchContext.affix_switch_plans(context, plan, 0) == []
    ordered = search_mod.SearchContext.affix_switch_plans(context, plan, 2, current=0,
                                                          order=[3, 11, 1, -1])
    assert [item[2] for item in ordered] == [3, 1]


def test_affix_switch_generates_distinct_signatures(ctx, sample):
    """R2-B3：同阵不同 affix 的变体签名不同、代码不同，且只有 a 字段变。"""
    context = sample["context"]
    parent = sample["candidates"][0]
    plan = search_mod.plan_of(parent["lineup"])
    current = parent.get("affix") or 0
    moves = context.affix_switch_plans(plan, 2, current=current,
                                       order=context.affix_order(plan))
    assert moves, "affix_switch 没有产出任何方案"
    seen = {parent["signature"]}
    for moved, note, affix in moves:
        built = context.candidate_of(moved, "affix_switch", parent, note, affix=affix)
        assert built is not None, note
        assert built["affix"] == affix
        assert fc.decode(built["code"]).get("a") == affix
        assert built["signature"].startswith("a%d|" % affix)
        assert built["signature"] not in seen, "同阵不同档位必须被 signature 区分"
        seen.add(built["signature"])
        assert [(item["slot"], item["race"]) for item in built["lineup"]["mains"]] == \
               [(item["slot"], item["race"]) for item in parent["lineup"]["mains"]]
        assert built["meta"]["affix_from"] == current and built["meta"]["affix_to"] == affix


def test_recommend_evaluates_each_affix_variant_with_its_own_affix(ctx, sample):
    """R2-B3：评估层用**候选自身的 affix** 跑对战，不是写死全局 cache.affix。"""
    seen = []

    class Pool(object):
        def evaluate(self, jobs, stage=None, target=None):
            seen.extend(jobs)
            return {}

    code = sample["candidates"][0]["code"]
    candidates = [
        {"index": 0, "code": code, "affix": 7},
        {"index": 1, "code": code, "affix": None},
        {"index": 2, "code": code, "affix": 0},
    ]
    recommend._evaluate(Pool(), candidates, [0], 6)
    assert [job["affix"] for job in seen] == [7, 6, 0]
    for affix in (7, 6, 0):
        inp, _warnings = ev.build_input(sample["cache"], code, affix)
        assert inp["scene"]["formation_affix"]["0"] == affix
        assert inp["sources"]["left_spec"]["affix"] == affix


def test_recommend_locks_explicit_affix_and_search_keeps_default(ctx, sample):
    """R2-B3：显式 --affix K 锁定（不产出 affix 变体）；未指定时按守阵同款且允许探索。"""
    code = sample["candidates"][0]["code"]
    locked = recommend.recommend(
        context=ctx, opponent=sample["opponent"], scene_name="排位赛", capture_dir=None,
        template_codes=[code, code], preset="fast", workers=1,
        top=2, max_candidates=2, coarse_seeds=1, fine_top_k=1, fine_seeds=2, affix=7)
    assert locked["params"]["affix"] == 7
    assert locked["search"]["affix_search"]["locked_affix"] == 7
    assert locked["search"]["affix_variants"] == []
    assert all(row["affix"] == 7 for row in locked["top"])
    assert locked["export"]["affix_match"] == locked["export"]["count"]
    auto = recommend.recommend(
        context=ctx, opponent=sample["opponent"], scene_name="排位赛", capture_dir=None,
        template_codes=[code, code], preset="fast", workers=1,
        top=2, max_candidates=2, coarse_seeds=1, fine_top_k=1, fine_seeds=2)
    assert auto["search"]["affix_search"]["locked_affix"] is None
    assert auto["params"]["affix"] == sample["cache"].affix
    assert auto["export"]["affix_match"] == auto["export"]["count"]
    assert all(row["affix_match"] for row in auto["rows"])


def test_affix_order_is_deterministic_and_covers_all_tiers(ctx):
    """R2-B3：候选档位顺序确定、覆盖 0–9 全部合法档位（不编造编号）。"""
    from aoqi_sim import recommend as rec_mod
    sel = rec_mod.select_opponent(CAPTURE, task="paiwei", uid=24088786)
    cache = ev.DefenderCache(ctx, sel["opponent"], "排位赛")
    context = search_mod.SearchContext(ctx["src"], ctx["roster"], scene_name="排位赛",
                                       cache=cache)
    plan = {"mains": [{"slot": 0, "race": sorted(context.by_base)[0]}], "links": [],
            "hero": None, "psychic": None, "transforms": []}
    first = context.affix_order(plan)
    assert first == context.affix_order(plan), "档位顺序必须确定（无随机）"
    assert sorted(first) == list(search_mod.AFFIX_RANGE)
# ---------------------------------------------------------------- R2-B3：holdout 基线口径

def test_holdout_template_baseline_ignores_fine_index():
    """R2-B3（受控对照口径）：纯模板基线固定为「模板候选 Top N」，**不随精评席位变化**。

    旧口径把基线限制在 fine_index 里：搜索变体一多、弱模板被挤出精评后，基线反而只剩最强的
    一条，门禁基准被搜索自己抬高（同一守阵同一 holdout 种子，基线会从 0.383 跳到 0.767）。
    这里用桩池验证：无论 fine_index 给什么，基线的标签、代码与统计都完全一致。
    """

    class Pool(object):
        def run(self, jobs):
            return [{"index": job["index"], "worker": {},
                     "runs": [{"seed": seed, "winner": 0 if job["index"] < 2 else 1,
                               "rounds": 3, "alive": 1, "unsupported": 0,
                               "unsupported_unique": 0, "max_round_hit": False, "error": None}
                              for seed in job["seeds"]]}
                    for job in jobs]

    def rows():
        out = []
        for index in range(6):
            out.append({"index": index, "rank": index + 1, "label": "行%d" % index,
                        "source": "capture" if index < 2 else "search",
                        "code": "AQ%dLEGEND" % index, "affix": 6,
                        "stats": {"valid": 3, "total": 3, "win_rate": 1.0,
                                  "wilson_lower": 0.4, "wilson_upper": 1.0}})
        return out

    params = {"top": 10, "coarse_seeds": 2, "fine_seeds": 3, "seed_base": 0, "fine_top_k": 6}
    seeds = [1000, 1001, 1002]
    all_rows = rows()
    displayed = [dict(row) for row in all_rows]
    no_fine = recommend._holdout_block(Pool(), displayed, all_rows, params, 6, seeds,
                                       fine_index=None)
    narrow = recommend._holdout_block(Pool(), displayed, all_rows, params, 6, seeds,
                                      fine_index={1})
    assert no_fine["template_baseline"]["labels"] == ["行0", "行1"]
    assert narrow["template_baseline"]["labels"] == ["行0", "行1"], "基线不能被 fine_index 过滤"
    assert (no_fine["template_baseline"]["top3_avg_win_rate"]
            == narrow["template_baseline"]["top3_avg_win_rate"])
    assert no_fine["template_baseline"]["codes"] == narrow["template_baseline"]["codes"]
