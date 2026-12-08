# -*- coding: utf-8 -*-
"""Phase 4：模式与禁选贯通 lineup / candidates / search / eval / recommend（真实资源）。

真实资源（cache/play、output/roster.json、capture/）缺失时整份跳过并写明原因。
"""
import os

import pytest

from aoqi_client import formation_code as fc
from aoqi_sim import arena
from aoqi_sim import arena_config as ac
from aoqi_sim import lineup
from aoqi_sim import recommend_candidates as cand_mod
from aoqi_sim import recommend_eval as ev
from aoqi_sim import recommend_search as search_mod

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CAPTURE = os.path.join(ROOT, "capture")
ROSTER = os.path.join(ROOT, "output", "roster.json")
CACHE = os.path.join(ROOT, "cache")
HAVE = (os.path.isdir(os.path.join(CACHE, "play")) and os.path.isfile(ROSTER)
        and os.path.isdir(CAPTURE))
pytestmark = pytest.mark.skipif(
    not HAVE, reason="缺少真实资源（cache/play、output/roster.json、capture/），Phase 4 测试跳过")

HEX_RACES = [7532, 6874, 7580, 7573, 7648, 7666]


def _assemblable_bases(ctx, preferred=HEX_RACES):
    """背包里「阵型代码能按本体配对到实例」的本体 raceId，按战斗力降序。

    2026-11-30 起背包里有离线图鉴快照还不认识的新皮肤（7532 的皮肤 7721 在 11-27 的资源里
    没有记录），`formation_code.pets_by_base` 只按图鉴 `groupRaceId` 归本体，这类精灵会被判
    「未拥有」——这是**资源快照晚于背包数据**的数据换代，不是功能回归。用例因此不再写死
    7532 这类编号：优先保留原用例的 HEX_RACES（仍然可解析的部分），不足时按战斗力从背包本体补齐。
    """
    from aoqi_client.formation_code import race_info

    info = race_info(ctx["src"]["dictionary"])
    power = {}
    for pet in ctx["roster"].get("pets") or ():
        race = pet["race_id"]
        base = info[race]["base"] if race in info else race
        if base not in info or base == 166645:          # 图鉴不认识 / 白板精英不能当主精灵
            continue
        power[base] = max(power.get(base, 0), pet.get("power") or 0)
    order = [race for race in preferred if race in power]
    order += sorted((race for race in power if race not in order), key=lambda race: -power[race])
    return order


@pytest.fixture(scope="module")
def ctx():
    return ev.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER, offline=True)


@pytest.fixture(scope="module")
def capture_data():
    return arena.load(CAPTURE)


@pytest.fixture(scope="module")
def legend_opponent(capture_data):
    for task in capture_data["tasks"]:
        if task["scene"] != "传奇竞技场":
            continue
        for defend in task["defends"]:
            return {"opponent": ev.normalize_opponent(arena.opponent_of(defend)),
                    "task": task, "defend": defend}
    pytest.skip("capture/ 里没有传奇守阵")


@pytest.fixture(scope="module")
def classic_opponent(capture_data):
    for task in capture_data["tasks"]:
        if task["scene"] != "经典竞技场":
            continue
        for defend in task["defends"]:
            return {"opponent": ev.normalize_opponent(arena.opponent_of(defend)),
                    "task": task, "defend": defend}
    pytest.skip("capture/ 里没有经典守阵")


def _code(races, hero=None, psychic=None, links=()):
    mains = [{"slot": index, "race": race} for index, race in enumerate(races)]
    return cand_mod.code_from_lineup(mains, links, hero, psychic)[0]


def _skin_of(src, base):
    dictionary = src.get("dictionary") or {}
    records = dict((int(rec.get("raceId") or key), rec) for key, rec in dictionary.items()
                   if isinstance(rec, dict))
    for race in records:
        if race != base and fc.base_race_of(records, race) == base:
            return race
    return None


def _owned_races(roster):
    out = set()
    for pet in (roster or {}).get("pets") or ():
        out.add(pet.get("base_race_id") or pet.get("race_id"))
    return out


# ---------------------------------------------------------------- lineup 硬校验

def test_legend_rejects_six_mains(ctx, legend_opponent):
    code = _code(HEX_RACES)
    decoded = fc.decode(code)
    side = {"formation": {"ps": decoded.get("ps"), "sc": decoded.get("sc", {})},
            "extras": {}, "affix": 0}
    errors = lineup.validate_side(ctx["src"], side, 0, mode="arena_legend")
    assert any("主精灵最多 5 只" in text for text in errors), errors
    # 默认（不给 mode）仍然允许 6 主：向后兼容
    baseline = lineup.validate_side(ctx["src"], side, 0)
    assert not any("主精灵最多 5 只" in text for text in baseline)


def test_pvp_input_legend_hard_rejects_six_mains(ctx, legend_opponent):
    # 六只本体都必须能在背包里配到实例（资源快照晚于背包时的皮肤见 _assemblable_bases）
    code = _code(_assemblable_bases(ctx)[:6])
    with pytest.raises(lineup.LineupError) as excinfo:
        lineup.pvp_input(ctx["src"], code, ctx["roster"], legend_opponent["opponent"],
                         "传奇竞技场", ctx["presets"], ctx["plugins"], None,
                         ctx["handler_races"], mode="arena_legend")
    assert any("主精灵最多 5 只" in text for text in excinfo.value.details)


def test_pvp_input_mode_scene_mismatch(ctx, classic_opponent):
    code = _code(HEX_RACES[:2])
    with pytest.raises(lineup.LineupError) as excinfo:
        lineup.pvp_input(ctx["src"], code, ctx["roster"], classic_opponent["opponent"],
                         "经典竞技场", ctx["presets"], ctx["plugins"], None,
                         ctx["handler_races"], mode="ranked")
    assert "模式与场景不一致" in str(excinfo.value)


def test_decoded_bans_species_skin_and_hero_psychic(ctx):
    code = _code(HEX_RACES[:3])
    errors = lineup._validate_decoded_formation(ctx["src"], code, ctx["roster"], None,
                                                mode="arena_legend",
                                                bans={"banned_species": [7532]})
    assert any("banned_species" in text and "7532" in text for text in errors), errors

    skin = _skin_of(ctx["src"], 7532)
    assert skin is not None
    # 禁用皮肤 → 本体同样被拦（皮肤→本体归并）
    errors = lineup._validate_decoded_formation(ctx["src"], code, ctx["roster"], None,
                                                bans={"banned_species": [skin]})
    assert any("banned_species" in text for text in errors), errors

    hero_code = _code([7605], hero=307605)
    errors = lineup._validate_decoded_formation(ctx["src"], hero_code, ctx["roster"], None,
                                                bans={"banned_heroes": [307605]})
    assert any("banned_heroes" in text for text in errors), errors

    psychic_code = _code([7648], psychic=807648)
    errors = lineup._validate_decoded_formation(ctx["src"], psychic_code, ctx["roster"], None,
                                                bans={"banned_psychics": [807648]})
    assert any("banned_psychics" in text for text in errors), errors


def test_sanitize_bans_never_substitutes_base_already_in_lineup():
    """禁用位原地替换时不能选中**后排还在阵里**的同一本体（否则代码必然重复上阵）。

    2026-12-02 真实背包命中过：`used` 只累计前序格位时，1 号格的禁用位换成了 5 号格的本体。
    """
    from aoqi_sim.recommend_candidates import _sanitize_bans

    _mode, _rule, bans = lineup._resolve_mode(None, {"banned_species": [100]})
    full = {100: {"name": "禁用本体", "attributes": "1", "job": "1"},
            200: {"name": "可用替换", "attributes": "2", "job": "2"},
            300: {"name": "后排本体", "attributes": "3", "job": "3"}}
    by_base = {100: [{"power": 10}], 200: [{"power": 20}], 300: [{"power": 30}]}
    current = {"mains": [{"slot": 0, "race": 100}, {"slot": 4, "race": 300}],
               "links": [], "hero": None, "psychic": None, "transforms": []}
    notes = []
    _sanitize_bans(object(), current, bans, lambda race: race, by_base, full, notes,
                   full=full, power_of=lambda race: {100: 10, 200: 20, 300: 30}[race])
    races = [item["race"] for item in current["mains"]]
    assert races == [200, 300], notes
    assert any("禁用名单" in note for note in notes), notes


# ---------------------------------------------------------------- 候选生成

def test_candidates_legend_bans_are_fully_legal(ctx):
    with ev.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, max_candidates=8,
            scene_name="传奇竞技场", mode="arena_legend",
            bans={"banned_species": [7532, _skin_of(ctx["src"], 7532)],
                  "banned_heroes": [307605], "banned_psychics": [807648]})
    assert candidates, stats
    for candidate in candidates:
        plan = candidate["lineup"]
        assert len(plan["mains"]) <= 5, plan
        races = [item["race"] for item in plan["mains"]] + [item["race"] for item in plan["links"]]
        assert 7532 not in races
        assert plan["hero"] != 307605
        assert plan["psychic"] != 807648
        assert candidate["roundtrip_ok"]


def test_candidates_legend_are_full_five_mains(ctx):
    """P1-3：传奇 5+1 的候选必须满编 5 主（欠编只能补位或丢弃，绝不静默收下 4 主残阵）。"""
    with ev.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, max_candidates=6,
            scene_name="传奇竞技场", mode="arena_legend")
    assert candidates, stats
    for candidate in candidates:
        assert len(candidate["lineup"]["mains"]) == 5, (candidate["label"], candidate["lineup"])
        assert candidate["roundtrip_ok"], candidate["label"]
    # 欠编观测字段必须存在（本批守阵都是 5+1 满编时计数就是 0，字段不能缺）
    assert set(("capture", "template", "backfilled")) <= set(stats.get("underfull") or {})


def test_validate_lineup_require_full_rejects_underfull_legend(ctx):
    """P1-3：require_full=True 时 4 主在传奇 5+1 下直接判不合法，且不改动既有（默认）口径。"""
    _info, by_base, _base_of, _bases, _full = cand_mod.roster_maps_full(ctx["src"], ctx["roster"])
    owned = sorted(by_base)
    if len(owned) < 4:
        pytest.skip("背包本体不足 4 只")
    plan = {"mains": [{"slot": index, "race": race} for index, race in enumerate(owned[:4])],
            "links": [], "hero": None, "psychic": None, "transforms": []}
    code, _decoded, notes, errors, repaired = cand_mod.validate_lineup(
        ctx["src"], ctx["roster"], plan, mode="arena_legend", require_full=True)
    assert code is None and errors, notes
    assert any("满编" in text for text in errors), errors
    assert len(repaired["mains"]) == 4
    # 不给 require_full 时保持旧行为（欠编门禁只在生成侧强制），避免影响 hand 校验路径
    code2, _decoded2, _notes2, errors2, _rep2 = cand_mod.validate_lineup(
        ctx["src"], ctx["roster"], plan, mode="arena_legend")
    assert code2 is not None, errors2


def test_validate_lineup_trims_and_substitutes_banned(ctx):
    """6 主先按传奇上限裁到 5，再把禁用本体安全替换掉（两条理由都要在 notes 里）。

    禁用对象取**战斗力最高**的那只本体：裁剪按战斗力保留前 5 ⇒ 被禁的那只一定留在阵里，
    `_sanitize_bans` 必须真的替换（否则就可能出现「裁剪刚好把被禁的那只删掉了、只留一条
    裁剪原因的假通过」——2026-11-30 的 7532 就是这种数据换代造成的假通过）。
    """
    races = _assemblable_bases(ctx)[:6]
    plan = {"mains": [{"slot": index, "race": race} for index, race in enumerate(races)],
            "links": [], "hero": None, "psychic": None, "transforms": []}
    code, decoded, notes, errors, repaired = cand_mod.validate_lineup(
        ctx["src"], ctx["roster"], plan, mode="arena_legend",
        bans={"banned_species": [races[0]]})
    assert code is not None, errors
    assert len(repaired["mains"]) <= 5
    assert races[0] not in [item["race"] for item in repaired["mains"]]
    assert any("禁用名单" in note for note in notes), notes
    assert cand_mod.roundtrip_ok(code)


def test_scene_limits_mode_override():
    assert cand_mod.scene_limits(None, mode="arena_legend") == (5, 1)
    assert cand_mod.scene_limits("传奇竞技场") == (5, 1)
    assert cand_mod.scene_limits("经典竞技场") == (6, 1)


# ---------------------------------------------------------------- 搜索

def test_search_context_excludes_banned(ctx, legend_opponent):
    banned = _assemblable_bases(ctx)[0]          # 背包里真实可上阵的本体（见 _assemblable_bases）
    cache = ev.DefenderCache(ctx, legend_opponent["opponent"], "传奇竞技场",
                             mode="arena_legend")
    with ev.memoized_registry():
        context = search_mod.SearchContext(ctx["src"], ctx["roster"],
                                           scene_name="传奇竞技场", cache=cache,
                                           mode="arena_legend",
                                           bans={"banned_species": [banned],
                                                 "banned_heroes": [307605],
                                                 "banned_psychics": [807648]})
    pool = search_mod.build_counter_pool(ctx["src"], ctx["roster"],
                                         bans={"banned_species": [banned]})
    races = [unit["race"] for tag in search_mod.COUNTER_TAGS
             for unit in pool["units"].get(tag) or ()]
    assert banned not in races
    plan = {"mains": [{"slot": 0, "race": banned}, {"slot": 1, "race": 7648}],
            "links": [], "hero": None, "psychic": None, "transforms": []}
    # 变异输入里带被禁精灵时，候选预筛会做安全替换（禁止只是「不能产出它」，不是「拒绝整条方案」）
    candidate = context.candidate_of(plan, "position_swap")
    assert candidate is not None
    races = [item["race"] for item in candidate["lineup"]["mains"]]
    assert banned not in races and len(races) <= 5
    variants = context._hero_variants({"mains": [{"slot": 0, "race": 7605}], "links": [],
                                       "hero": None, "psychic": None, "transforms": []})
    assert all(item.get("hero") != 307605 for item, _note in variants)


# ---------------------------------------------------------------- 评估

def test_defender_cache_mode_scene_consistency(ctx, legend_opponent):
    with pytest.raises(ValueError):
        ev.DefenderCache(ctx, legend_opponent["opponent"], "排位赛", mode="arena_legend")
    cache = ev.DefenderCache(ctx, legend_opponent["opponent"], "传奇竞技场",
                             mode="arena_legend")
    assert cache.summary()["mode"] == "arena_legend"
    assert cache.summary()["scene"] == "传奇竞技场"


def test_build_input_legend_rejects_six_mains(ctx, legend_opponent):
    cache = ev.DefenderCache(ctx, legend_opponent["opponent"], "传奇竞技场",
                             mode="arena_legend")
    with pytest.raises(lineup.LineupError):
        ev.build_input(cache, _code(_assemblable_bases(ctx)[:6]), mode="arena_legend")


def test_defense_buff_only_in_ranked(ctx, classic_opponent):
    opponent = dict(classic_opponent["opponent"], defense_buff=25)
    cache = ev.DefenderCache(ctx, opponent, "经典竞技场", mode="arena_classic")
    inp, _warnings = ev.build_input(cache, _code(HEX_RACES[:2]), mode="arena_classic")
    assert "defense_buff" not in (inp.get("sources") or {})


# ---------------------------------------------------------------- 推荐端到端

def test_solver_legend_bans_end_to_end(ctx, legend_opponent):
    """2026-12-07：端到端走新求解器（旧版 recommend() 已删除），**传奇 5+1** 禁选口径。

    2026-12-08（Phase 2B）：原用例传的是 `task="paiwei", mode="ranked"`——排位赛是 **6+1**，
    而断言却要求 `len(mains) <= 5`，两者自相矛盾（求解器按 ranked 规则合法地给出了 6 主，
    测试却按传奇上限判它失败）。现在改用 `legend_opponent` 从 `capture/` 里挑一条**传奇竞技场**
    守阵、按 `mode="arena_legend"`（5+1）求解，`<= 5` 才是这条用例真正要锁的口径。
    """
    from aoqi_sim.solver import runner as runner_mod

    report = runner_mod.solve_single(
        context=ctx, opponent=legend_opponent["opponent"], scene_name="传奇竞技场",
        mode="arena_legend", preset="fast", workers=1, top=1, max_sim_calls=40,
        pop_size=6, n_gen=1, coarse_seeds=1, fine_top_k=1, fine_seeds=1,
        refine_top_k=1, refine_seeds=0,
        banned_species=(7532,), banned_heroes=(307605,))
    assert len(report["recommendations"]) >= 1, report.get("warnings")
    assert report["redlines"]
    assert report["wilson_reference_only"] is True
    assert "模拟参考，不承诺真实胜率" in report["redlines"]
    assert "星灵/星神/养成方案不随阵型代码自动同步" in report["redlines"]
    for row in report["recommendations"]:
        assert len(row["lineup"]["mains"]) <= 5
        if row["lineup"].get("hero") is not None:
            assert row["lineup"]["hero"] != 307605
        fc.decode(row["formation_code"])


# ---------------------------------------------------------------- CLI 参数

def test_solve_pvp_cli_mode_and_bans_arguments():
    """旧 tools/recommend_attack.py 已删除，禁选参数现在归 tools/solve_pvp.py。"""
    import sys as _sys

    here = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "tools")
    if here not in _sys.path:
        _sys.path.insert(0, here)
    import solve_pvp

    args = solve_pvp.build_parser().parse_args(
        ["--mode", "legend", "--ban-species", "7532", "7433", "--ban-heroes", "307605",
         "--ban-psychics", "807648", "--no-saved-bans"])
    assert args.mode == "legend"
    assert args.ban_species == [7532, 7433]
    assert args.ban_heroes == [307605]
    assert args.ban_psychics == [807648]
    assert args.no_saved_bans is True
