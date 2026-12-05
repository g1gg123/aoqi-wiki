# -*- coding: utf-8 -*-
"""Phase 1：多进程缓存评估器 + 模板库攻阵推荐器（单测）。

覆盖：敌方缓存与完整 `pvp_input` 逐场一致、纯内存不落盘、多进程与单进程结果一致、
模板迁移合法性（来源 A 容错 + 来源 B 迁移）、Wilson 区间与稳定性惩罚、阵型代码往返与红线声明、
空/异常边界。

真实资源（`cache/play`、`output/roster.json`、`capture/`）缺失时整份跳过并写明原因，
不伪造通过；所有临时文件都写在 pytest 的 `tmp_path` 里，不污染仓库。
"""
import builtins
import json
import math
import os

import pytest

from aoqi_client import formation_code as fc
from aoqi_sim import arena
from aoqi_sim import arena_config
from aoqi_sim import lineup
from aoqi_sim import recommend
from aoqi_sim import recommend_candidates as cand_mod
from aoqi_sim import recommend_eval as ev
from aoqi_sim.paiwei_buffs import defense_buff_handler

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CAPTURE = os.path.join(ROOT, "capture")
ROSTER = os.path.join(ROOT, "output", "roster.json")
CACHE = os.path.join(ROOT, "cache")
_REASON = ("缺少真实资源（cache/play、output/roster.json、capture/），"
           "Phase 1 端到端单测跳过")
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


#: 测试用守阵的防御之力取样顺序：**从 `arena_config.DEFENSE_BUFF_IDS` 动态取**，不再写死 25/22。
#: 2026-11-27 换季后本赛季是 22 战意强化 / 24 强敌限制 / 26 繁花成阵，旧夹具硬要求 25 与 22
#: 导致 19 条用例长期 skip（「绿着没跑」）。现在按「22 → 24 → 26」优先，每个 id 取第一条满编守阵。
PRIMARY_BUFF_ORDER = (22, 24, 26)


def _buff_order():
    """实际可建模的防御之力 id 顺序：先按 PRIMARY_BUFF_ORDER，再补 DEFENSE_BUFF_IDS 里的其他值。"""
    known = [value for value in PRIMARY_BUFF_ORDER if value in arena_config.DEFENSE_BUFF_IDS]
    extra = [value for value in arena_config.DEFENSE_BUFF_IDS if value not in known]
    return known + sorted(extra)


@pytest.fixture(scope="module")
def opponents(capture_data):
    """排位守阵里**每种可建模防御之力各取一条**满编对手（id 从 DEFENSE_BUFF_IDS 动态取）。"""
    found = {}
    for task in capture_data["tasks"]:
        if task["kind"] != "paiwei":
            continue
        for defend in task["defends"]:
            buff = defend.get("buff_id")
            if buff in arena_config.DEFENSE_BUFF_IDS and buff not in found \
                    and len(defend.get("pets") or ()) >= 6:
                found[buff] = {"defend": defend, "opponent": arena.opponent_of(defend),
                               "task": task}
    return found


@pytest.fixture(scope="module")
def primary_buff(opponents):
    """主用防御之力 id：优先 22（案例最多），其次 24 / 26，最后取任意已抓到的可建模值。"""
    for value in _buff_order():
        if value in opponents:
            return value
    if opponents:
        return sorted(opponents)[0]
    pytest.skip("capture/ 里没有可建模防御之力的排位守阵（%s）"
                % "、".join(str(value) for value in arena_config.DEFENSE_BUFF_IDS))


@pytest.fixture(scope="module")
def arena_opponent(capture_data):
    """一条竞技场守阵（没有防御之力这个概念）。"""
    for task in capture_data["tasks"]:
        if task["kind"] != "arena":
            continue
        for defend in task["defends"]:
            if len(defend.get("pets") or ()) >= 6:
                return {"defend": defend, "opponent": arena.opponent_of(defend), "task": task}
    return None


@pytest.fixture(scope="module")
def sample(ctx, opponents, primary_buff):
    """主用守阵（动态取到的可建模防御之力）+ 缓存 + 4 套真实候选（生成一次，多个用例共用）。"""
    entry = opponents.get(primary_buff)
    if entry is None:
        pytest.skip("capture/ 里没有 buff=%s 的排位守阵" % primary_buff)
    opponent = ev.normalize_opponent(entry["opponent"])
    cache = ev.DefenderCache(ctx, opponent, "排位赛")
    with ev.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent, max_candidates=4)
    codes = [candidate["code"] for candidate in candidates]
    assert codes, "守阵迁移没有生成任何候选：%r" % (stats.get("skipped_reasons"),)
    return {"entry": entry, "opponent": opponent, "cache": cache, "codes": codes,
            "candidates": candidates, "stats": stats, "buff": primary_buff}


def _worker_config(opponent, afix=None):
    return ev.worker_config(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                            opponent=opponent, scene_name="排位赛", affix=afix)


def _left_spec(affix):
    return {"affix": affix, "scene_plugins_off": [], "scene_plugins_add": []}


# ---------------------------------------------------------------- 1. 敌方缓存一致性

@pytest.mark.parametrize("buff", list(_buff_order()))
def test_cached_build_matches_pvp_input(ctx, opponents, buff):
    """缓存评估器与完整 `pvp_input` + `Engine.run` 逐场一致（胜负/回合/存活/防御之力）。

    参数从 `arena_config.DEFENSE_BUFF_IDS` 动态取（换季后自动跟着变），当前 capture 里没有的
    那个 id 才 skip —— 这条门禁从此不会因为「写死的 25 号不存在」而整条不跑。
    """
    entry = opponents.get(buff)
    if entry is None:
        pytest.skip("capture/ 里没有 buff=%d 的排位守阵" % buff)
    opponent = ev.normalize_opponent(entry["opponent"])
    cache = ev.DefenderCache(ctx, opponent, "排位赛")
    assert cache.builds == 1
    with ev.memoized_registry():
        candidates, _stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent, max_candidates=2)
    codes = [candidate["code"] for candidate in candidates]
    assert len(codes) >= 1
    seeds = [0, 1]
    for code in codes[:2]:
        full, _warnings, _formation = lineup.pvp_input(
            ctx["src"], code, ctx["roster"], cache.opponent, "排位赛", ctx["presets"],
            ctx["plugins"], None, ctx["handler_races"], left_spec=_left_spec(cache.affix))
        cached, _warnings2 = ev.build_input(cache, code)
        # 防御之力完整进入战斗输入，并激活对应场景处理器
        expected_handler = defense_buff_handler(buff)
        assert cached["scene"]["handlers"]["1"] == full["scene"]["handlers"]["1"]
        assert expected_handler in cached["scene"]["handlers"]["1"]
        record = cached["sources"]["defense_buff"]["1"]
        assert record == full["sources"]["defense_buff"]["1"]
        assert record["id"] == buff and record["handler"] == expected_handler
        expect = ev.run_seeds(full, seeds, ctx["plugins"])
        actual = ev.run_seeds(cached, seeds, ctx["plugins"])
        assert [(row["winner"], row["rounds"], row["alive"], row["error"]) for row in expect] == \
               [(row["winner"], row["rounds"], row["alive"], row["error"]) for row in actual]


def test_defender_cache_reuses_and_does_not_pollute(ctx, sample):
    """敌方装配只做一次，且缓存对象在多场/多候选之间不被改动（无跨场污染）。"""
    cache = sample["cache"]
    before_units = json.dumps(cache.enemy_units, sort_keys=True, default=str)
    before_summary = json.dumps(cache.summary(), sort_keys=True, default=str)
    codes = sample["codes"]
    first = ev.run_seeds(ev.build_input(cache, codes[0])[0], [0, 1], ctx["plugins"])
    for code in codes[1:]:
        ev.run_seeds(ev.build_input(cache, code)[0], [0, 1], ctx["plugins"])
    again = ev.run_seeds(ev.build_input(cache, codes[0])[0], [0, 1], ctx["plugins"])
    assert [(row["winner"], row["rounds"], row["alive"]) for row in first] == \
           [(row["winner"], row["rounds"], row["alive"]) for row in again]
    assert json.dumps(cache.enemy_units, sort_keys=True, default=str) == before_units
    assert json.dumps(cache.summary(), sort_keys=True, default=str) == before_summary
    assert cache.builds == 1


def test_defense_buff_survives_raw_capture_and_message_form(ctx, sample):
    """守阵能直接从 `capture/` 原始 JSON（`buff_id`）与抓包消息（顶层 `bi`）读入且不丢防御之力。

    2026-12-05：断言的 id 改成**取夹具实际选中的那个**（`sample["buff"]`，从
    `arena_config.DEFENSE_BUFF_IDS` 动态选），不再写死 25。
    """
    buff = sample["buff"]
    defend = sample["entry"]["defend"]
    assert defend.get("buff_id") == buff
    raw = ev.normalize_opponent(defend)
    assert raw["defense_buff"] == buff
    assert raw["cf"] and raw["records"]
    message = {"_cmd": "16_6_2", "bi": buff, "p": {"uid": 7, "n": "甲",
                                                 "cf": dict(defend["formation"]),
                                                 "cl": defend["pets"]}}
    normalized = ev.normalize_opponent(message)
    assert normalized["defense_buff"] == buff
    assert normalized["uid"] == 7
    # defensive_buff=None 表示「排位守阵但没记录」，键缺失表示「竞技场没有这个概念」
    assert ev.normalize_opponent({"uid": 1, "cf": {}, "records": [], "bi": None})["defense_buff"] is None
    assert "defense_buff" not in ev.normalize_opponent({"uid": 1, "cf": {}, "records": []})
    # 字符串/浮点编号也要认
    assert ev.normalize_opponent({"uid": 1, "cf": {}, "records": {}, "buff_id": "22"})["defense_buff"] == 22


# ---------------------------------------------------------------- 2. 纯内存（不落盘）

def test_evaluation_writes_no_files(ctx, sample, tmp_path, monkeypatch):
    """批量评估全程不写任何文件（尤其没有 `battle-*.json`）。"""
    writes = []
    real_open = builtins.open

    def spy(file, mode="r", *args, **kwargs):
        if any(flag in str(mode) for flag in ("w", "a", "x", "+")):
            writes.append(str(file))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.chdir(str(tmp_path))
    jobs = [{"index": index, "code": code, "affix": None, "seeds": [0]}
            for index, code in enumerate(sample["codes"])]
    with ev.JobRunner(_worker_config(sample["opponent"]), 1) as runner:
        runner.use_context(ctx, sample["cache"])
        replies = runner.run(jobs)
    assert len(replies) == len(jobs)
    assert writes == []
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == []
    assert not [name for name in os.listdir(ROOT) if name.startswith("battle-")]


# ---------------------------------------------------------------- 3. 多进程 Worker 池

def test_workers_two_equals_workers_one(ctx, sample):
    """workers=2 与 workers=1 的逐场结果、聚合统计与排序完全一致；每个 Worker 只加载一次。"""
    codes = sample["codes"]
    jobs = [{"index": index, "code": code, "affix": None, "seeds": [0, 1]}
            for index, code in enumerate(codes)]
    config = _worker_config(sample["opponent"])
    with ev.JobRunner(config, 1) as runner:
        runner.use_context(ctx, sample["cache"])
        single = runner.run(jobs)
        primed = ev.worker_state()
    with ev.JobRunner(config, 2) as runner:
        multi = runner.run(jobs)
    assert [reply["runs"] for reply in single] == [reply["runs"] for reply in multi]
    assert [ev.aggregate_runs(reply["runs"]) for reply in single] == \
           [ev.aggregate_runs(reply["runs"]) for reply in multi]
    single_rows = ev.sort_rows([{"index": reply["index"], "signature": str(reply["index"]),
                                 "stats": ev.aggregate_runs(reply["runs"])} for reply in single])
    multi_rows = ev.sort_rows([{"index": reply["index"], "signature": str(reply["index"]),
                                "stats": ev.aggregate_runs(reply["runs"])} for reply in multi])
    assert [row["index"] for row in single_rows] == [row["index"] for row in multi_rows]
    # 就地执行复用父进程已加载的资源：不再重复加载
    assert primed["resource_loads"] == 0 and primed["primed"] is True
    # 每个 Worker 进程只加载一次资源、只装配一次敌方
    workers = {}
    for reply in multi:
        workers[reply["worker"]["pid"]] = reply["worker"]
    assert 1 <= len(workers) <= 2
    assert all(item["resource_loads"] == 1 for item in workers.values())
    assert all(item["defender_builds"] == 1 for item in workers.values())
    assert sum(int(item["candidates_built"]) for item in workers.values()) == len(jobs)


# ---------------------------------------------------------------- 4. 模板迁移合法性

def test_source_a_templates_and_error_tolerance(ctx, sample, tmp_path):
    """来源 A：有效阵型代码收下、皮肤号归本体；垃圾行/伪造 raceId 记跳过原因而不崩。"""
    good = sample["codes"][:2]
    fake = cand_mod.code_from_lineup([{"slot": 0, "race": 999999}])[0]
    path = tmp_path / "codes.txt"
    path.write_text("\n".join(good + ["这不是阵型代码", fake, ""]) + "\n", encoding="utf-8")
    codes, _errors = cand_mod.load_template_codes(str(path))
    assert codes == good + [fake]
    with ev.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], template_codes=codes, max_candidates=20,
            capture_dir=None, include_capture=False)
    assert stats["source_a"] == 2 and len(candidates) == 2
    assert stats["skipped"] == 1
    assert candidates[0]["roundtrip_ok"]
    for candidate in candidates:
        assert lineup._validate_decoded_formation(ctx["src"], candidate["code"], ctx["roster"], None) == []


def test_template_skin_race_is_normalized_to_base(ctx, sample):
    """模板里的皮肤 raceId 会归到本体：候选仍能按背包认领实例并通过合法性校验。"""
    info, by_base, base_of, bases = cand_mod.roster_maps(ctx["src"], ctx["roster"])
    decoded = fc.decode(sample["codes"][0])
    skin = None
    for pet in ctx["roster"]["pets"]:
        base = base_of(pet["race_id"])
        if base == pet["race_id"]:
            continue
        if any(entry.get("r") == base for entry in decoded["ps"]):
            skin = pet
            break
    if skin is None:
        pytest.skip("这套候选的本体都没有可用的皮肤实例")
    base = base_of(skin["race_id"])
    swapped = json.loads(json.dumps(decoded))
    for entry in swapped["ps"]:
        if entry.get("r") == base:
            entry["r"] = skin["race_id"]
            break
    code = fc.encode(swapped)
    with ev.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], template_codes=[code], max_candidates=1,
            capture_dir=None, include_capture=False)
    assert candidates, stats.get("skipped_reasons")
    races = [entry["r"] for entry in fc.decode(candidates[0]["code"])["ps"]]
    assert base in races and skin["race_id"] not in races
    assert lineup._validate_decoded_formation(ctx["src"], candidates[0]["code"], ctx["roster"], None) == []


def test_source_b_migration_produces_legal_candidates(ctx, sample):
    """来源 B：守阵迁移出的候选 100% 通过 lineup 规则与 pvp_input 装配校验。"""
    opponent = sample["opponent"]
    with ev.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent, max_candidates=40)
    assert 20 <= len(candidates) <= 40, stats
    assert stats["source_b"] >= stats["count"] == 40
    possessed = set(cand_mod.roster_maps(ctx["src"], ctx["roster"])[1])
    for candidate in candidates:
        assert candidate["roundtrip_ok"]
        assert fc.encode(fc.decode(candidate["code"])) == candidate["code"]
        assert lineup._validate_decoded_formation(
            ctx["src"], candidate["code"], ctx["roster"], None) == []
        decoded = fc.decode(candidate["code"])
        races = [entry["r"] for entry in decoded["ps"]]
        assert len(races) == len(set(races)), "本体去重必须成立：%r" % (races,)
        for entry in decoded["ps"]:
            assert entry["r"] in possessed
            link = entry.get("a")
            if isinstance(link, dict):
                assert link["r"] in possessed
    # 抽 3 套用完整 pvp_input 装配，确认合法性门禁不是只过了第一道
    for candidate in candidates[:3]:
        inp, _warnings, _formation = lineup.pvp_input(
            ctx["src"], candidate["code"], ctx["roster"], sample["opponent"], "排位赛",
            ctx["presets"], ctx["plugins"], None, ctx["handler_races"])
        assert inp["units"]
        assert any(unit["team"] == 0 for unit in inp["units"])


# ---------------------------------------------------------------- 5. Wilson 与稳定性惩罚

def _wilson_rows(wins, total, errors=0, unsupported_unique=0, max_round_hits=0):
    rows = []
    for index in range(total):
        rows.append({"seed": index, "winner": 0 if index < wins else 1, "rounds": 3,
                     "reason": "全灭", "alive": 4, "unsupported": unsupported_unique,
                     "unsupported_unique": unsupported_unique, "unsupported_samples": [],
                     "max_round_hit": index < max_round_hits, "error": None})
    for index in range(wins, wins + errors):
        if index < total:
            rows[index]["error"] = "RuntimeError：合成异常"
    return rows


@pytest.mark.parametrize("wins,total,low,high", [
    (0, 10, 0.0, 0.277533),
    (10, 10, 0.722467, 1.0),
    (5, 10, 0.236593, 0.763407),
    (1, 3, 0.061492, 0.792340),
    (3, 4, 0.300642, 0.954413),
])
def test_wilson_interval_values(wins, total, low, high):
    """Wilson 95% 区间的数值精度（与常规统计表一致，6 位小数内）。"""
    got_low, got_high = ev.wilson_interval(wins, total)
    assert got_low == pytest.approx(low, abs=1e-6)
    assert got_high == pytest.approx(high, abs=1e-6)


def test_wilson_interval_edges():
    """0/0 安全返回 (0, 0)；k>N 夹到 N；区间恒在 [0, 1] 内且 low ≤ high。"""
    assert ev.wilson_interval(0, 0) == (0.0, 0.0)
    assert ev.wilson_interval(5, 0) == (0.0, 0.0)
    assert ev.wilson_interval(9, 5)[0] == pytest.approx(ev.wilson_interval(5, 5)[0], abs=1e-12)
    for total in range(1, 12):
        for wins in range(total + 1):
            low, high = ev.wilson_interval(wins, total)
            assert 0.0 <= low <= high <= 1.0
            assert low <= float(wins) / total <= high
    stats = ev.aggregate_runs([])
    assert stats["total"] == 0 and stats["win_rate"] == 0.0
    assert stats["wilson_lower"] == 0.0 and stats["wilson_upper"] == 0.0


def test_stability_penalty_lowers_rank():
    """errors > 0、场均不支持机制高、打满回合比例高时惩罚生效并拉低排序。

    Round 2（2026-11-26）量纲重标定后的期望值：
    - 报错仍是硬护栏（绝对满额，1/5 场 = 0.8）；
    - 不支持机制按「0.4 场胜率 / 场均 1 条、封顶 4 场」折算，再乘本样本量的单场量纲
      （10 颗种子 = 0.06841），所以 6 条/场 = 2.4 场胜率；
    - 僵局按「0.8 场胜率 / 场、封顶 16 场」折算，10 场全僵局 = 8 场胜率。
    """
    clean = ev.aggregate_runs(_wilson_rows(6, 10))
    errored = ev.aggregate_runs(_wilson_rows(6, 10, errors=2))
    unsupported = ev.aggregate_runs(_wilson_rows(6, 10, unsupported_unique=6))
    stalemate = ev.aggregate_runs(_wilson_rows(6, 10, max_round_hits=10))
    step = ev.one_win_step(10)
    assert clean["stability_penalty"]["total"] == 0.0
    assert errored["stability_penalty"]["error"] == pytest.approx(ev.ERROR_PENALTY * 0.2)
    assert unsupported["stability_penalty"]["wins_equivalent"]["unsupported"] == pytest.approx(2.4)
    assert unsupported["stability_penalty"]["unsupported"] == pytest.approx(2.4 * step)
    assert stalemate["stability_penalty"]["wins_equivalent"]["max_round"] == pytest.approx(8.0)
    assert stalemate["stability_penalty"]["max_round"] == pytest.approx(8.0 * step)
    for row in (errored, unsupported, stalemate):
        assert row["rank_score"] < clean["rank_score"]
        assert row["rank_score"] == pytest.approx(row["wilson_lower"]
                                                 - row["stability_penalty"]["total"])
    rows = [{"index": index, "signature": str(index), "stats": stats}
            for index, stats in enumerate((errored, unsupported, stalemate, clean))]
    ranked = ev.sort_rows(rows)
    assert ranked[0]["index"] == 3                    # 干净的那套排第一
    assert ranked[-1]["index"] == 0                   # 报错的那套排最后


def test_stability_penalty_scales_with_wilson_sample_step():
    """Round 2 量纲校准：非致命惩罚以「一场胜负的 Wilson 增量」为尺子。

    - 6 颗种子下 1 场偶发僵局的罚分**必须严格小于** 3/6 → 4/6 的那一步；
    - 同一条「场均 1 条不支持机制」在 6 颗与 30 颗种子下都只值 0.4 场胜负（量纲不漂移）；
    - 报错与刷分仍是硬护栏：1/20 场报错 = 0.2，任何非致命项都压不过它。
    """
    stats_6 = ev.aggregate_runs(_wilson_rows(3, 6, max_round_hits=1))
    stats_clean = ev.aggregate_runs(_wilson_rows(3, 6))
    step_3_to_4 = ev.wilson_interval(4, 6)[0] - ev.wilson_interval(3, 6)[0]
    assert stats_clean["stability_penalty"]["total"] == 0.0
    assert 0.0 < stats_6["stability_penalty"]["total"] < step_3_to_4
    assert stats_6["stability_penalty"]["wins_equivalent"]["max_round"] == pytest.approx(
        ev.MAX_ROUND_WINS_PER_RUN)
    assert stats_6["stability_penalty"]["one_win_step"] == pytest.approx(ev.one_win_step(6))
    # 同一个「1 条 unsupported」在两种样本量下都折算 0.4 场胜负，但绝对罚分随样本量变小
    few = ev.stability_penalty({"total": 6, "unsupported_avg": 1.0})
    many = ev.stability_penalty({"total": 30, "unsupported_avg": 1.0})
    assert few["wins_equivalent"]["unsupported"] == pytest.approx(
        many["wins_equivalent"]["unsupported"])
    assert few["unsupported"] > many["unsupported"] > 0.0
    assert many["unsupported"] < ev.one_win_step(30)
    # 硬护栏：报错/刷分保持旧口径的绝对满额
    errored = ev.stability_penalty({"total": 20, "errors": 1})
    assert errored["error"] == pytest.approx(ev.ERROR_PENALTY * 0.05)
    runaway = ev.stability_penalty({"total": 10, "runaway_rate": 0.5})
    assert runaway["runaway"] == pytest.approx(ev.RUNAWAY_PENALTY * 0.5)


def test_stability_penalty_big_stalemate_still_suppressed():
    """大比例僵局与频繁报错仍被有效压制（不是只把惩罚调小）。"""
    clean = ev.aggregate_runs(_wilson_rows(5, 6))
    stalemate = ev.aggregate_runs(_wilson_rows(5, 6, max_round_hits=6))
    noisy = ev.aggregate_runs(_wilson_rows(5, 6, errors=3, unsupported_unique=6))
    for row in (stalemate, noisy):
        assert row["rank_score"] < clean["rank_score"]
        assert row["stability_penalty"]["total"] > 0.1
    rows = [{"index": 0, "signature": "a", "stats": stalemate},
            {"index": 1, "signature": "b", "stats": clean}]
    ranked = ev.sort_rows(rows)
    assert ranked[0]["index"] == 1, ranked


def test_one_win_step_monotone_and_safe():
    """one_win_step 随样本量单调变小；0/1 场都有确定有限值。"""
    values = [ev.one_win_step(total) for total in (6, 10, 30, 96, 300)]
    assert all(value > 0.0 for value in values)
    assert values == sorted(values, reverse=True)
    assert ev.one_win_step(0) == pytest.approx(ev.one_win_step(1))
    assert ev.one_win_step(1) == pytest.approx(ev.wilson_interval(1, 1)[0])


def test_ordering_survives_one_soft_penalty_on_small_sample():
    """6 颗种子：3/6 胜含 1 场僵局仍排在 2/6 胜无僵局之前（旧口径会被反超）。"""
    def make(wins, hits):
        stats = ev.aggregate_runs(_wilson_rows(wins, 6, max_round_hits=hits))
        return {"index": wins * 10 + hits, "signature": str(wins * 10 + hits), "stats": stats}
    with_penalty = make(3, 1)
    below = make(2, 0)
    assert with_penalty["stats"]["rank_score"] > below["stats"]["rank_score"]
    ranked = ev.sort_rows([below, with_penalty])
    assert ranked[0]["index"] == with_penalty["index"]


def test_sort_key_prefers_fewer_rounds_and_more_alive():
    """同胜率同下界时：回合少、存活多、签名稳定的排在前面（平局可复现）。"""
    def stats(rounds, alive):
        row = ev.aggregate_runs(_wilson_rows(5, 10))
        row["avg_rounds"] = rounds
        row["avg_alive"] = alive
        return row
    rows = [{"index": 0, "signature": "b", "stats": stats(5.0, 3.0)},
            {"index": 1, "signature": "a", "stats": stats(3.0, 3.0)},
            {"index": 2, "signature": "c", "stats": stats(3.0, 5.0)}]
    ranked = ev.sort_rows(rows)
    assert [row["index"] for row in ranked] == [2, 1, 0]
    assert [row["rank"] for row in ranked] == [1, 2, 3]


# ---------------------------------------------------------------- 6. 代码往返 + 红线

def test_recommend_report_codes_and_disclaimers(ctx, sample, tmp_path):
    """recommend() 的端到端报告：Top-N 阵型代码往返 100%、复验全过、两条红线原样出现。"""
    cache = sample["cache"]
    with ev.memoized_registry():
        report = recommend.recommend(
            context=ctx, opponent=sample["opponent"], scene_name="排位赛",
            capture_dir=CAPTURE, preset="fast", workers=1, top=3, max_candidates=5,
            coarse_seeds=2, fine_top_k=2, fine_seeds=3, verify=True, verify_seeds=1)
    assert report["ok"] is True
    assert report["disclaimers"] == list(recommend.DISCLAIMERS)
    assert report["top"], report
    for row in report["top"]:
        assert row["code_roundtrip_ok"] is True
        assert fc.encode(fc.decode(row["formation_code"])) == row["formation_code"]
        assert 0.0 <= row["wilson_lower"] <= row["win_rate"] is not None
        assert row["rank_score"] == pytest.approx(row["wilson_lower"]
                                                 - row["stability_penalty"]["total"])
    assert report["verify"]["all_ok"], report["verify"]
    assert report["verify"]["pvp_input_ok"] == len(report["top"])
    assert report["verify"]["code_roundtrip_ok"] == len(report["top"])
    assert report["evaluation"]["worker_processes"] >= 1
    # R2-B1：僵局/刷分观测字段在公开行里直接可读（新增键，既有字段不变）
    for row in report["rows"]:
        assert "max_round_hits" in row and "runaway_runs" in row and "runaway_rate" in row
        assert "unsupported_unique" in row and "valid" in row
    assert report["evaluation"]["candidates_built"] >= 1
    text = recommend.format_report(report, top=3)
    for line in recommend.DISCLAIMERS:
        assert line in text
    assert "Wilson" in text and "AQ" in text
    payload = json.dumps(report, ensure_ascii=False)
    for line in recommend.DISCLAIMERS:
        assert line in payload
    # 报告的守阵摘要带着场景与防御之力（id 取夹具实际选中的那个）
    assert report["opponent"]["defense_buff"] == sample["buff"]
    assert report["opponent"]["scene"] == "排位赛"
    path = recommend.write_report(report, str(tmp_path / "report.json"))
    assert os.path.isfile(path)


def test_disclaimer_texts_are_frozen():
    """两条强制红线声明的原文（改文案等于违约，锁死）。"""
    assert recommend.DISCLAIMERS == (
        "模拟参考（Wilson 95% 置信区间 + 相对排序），不承诺真实胜率",
        "星灵/星神/养成方案不随阵型代码自动同步")


# ---------------------------------------------------------------- 8. Phase 0 口径对齐

def _empty_defender(buff=22):
    """ps 全是 -1、没有任何精灵记录的守阵（Phase 0 空阵营的最小复现）。

    默认 22：本赛季 `arena_config.DEFENSE_BUFF_IDS` 里必定存在的值，不依赖上赛季的 25。
    """
    return {"uid": 1, "name": "空阵", "cf": {"ps": "#".join(["-1"] * 9)},
            "records": {}, "defense_buff": buff}


def test_empty_defender_raises_lineup_error(ctx, sample):
    """敌方装配后没有任何有效单位：DefenderCache 就抛 LineupError，与 pvp_input 右阵口径一致。"""
    opponent = ev.normalize_opponent(_empty_defender())
    with pytest.raises(lineup.LineupError) as info:
        ev.DefenderCache(ctx, opponent, "排位赛")
    message = str(info.value)
    assert "右阵装配失败" in message and "没有任何有效单位" in message
    with pytest.raises(lineup.LineupError) as full:
        lineup.pvp_input(ctx["src"], sample["codes"][0], ctx["roster"], opponent, "排位赛",
                         ctx["presets"], ctx["plugins"], None, ctx["handler_races"])
    assert "没有任何有效单位" in str(full.value)


def test_empty_attacker_raises_lineup_error(ctx, sample):
    """我方阵型代码里没有任何上阵精灵：build_input 抛 LineupError（与 pvp_input 同一调用）。"""
    cache = sample["cache"]
    empty_code = fc.encode({"v": 0, "sc": {}, "ps": []})
    with pytest.raises(lineup.LineupError) as info:
        ev.build_input(cache, empty_code)
    assert "左阵" in str(info.value) and "没有任何有效单位" in str(info.value)
    with pytest.raises(lineup.LineupError) as full:
        lineup.pvp_input(ctx["src"], empty_code, ctx["roster"], cache.opponent, "排位赛",
                         ctx["presets"], ctx["plugins"], None, ctx["handler_races"])
    assert "没有任何有效单位" in str(full.value)


def test_unowned_codes_raise_lineup_error(ctx, sample):
    """阵型代码里的精灵一只都不在背包：装配期就报中文原因，不留 team0 units=0 的空输入。"""
    info, by_base, _base_of, _bases = cand_mod.roster_maps(ctx["src"], ctx["roster"])
    unowned = sorted({race for race, record in info.items() if record["base"] not in by_base})
    assert unowned, "图鉴里居然没有未拥有的本体？"
    code = cand_mod.code_from_lineup([{"slot": 0, "race": unowned[0]}])[0]
    with pytest.raises(lineup.LineupError) as info2:
        ev.build_input(sample["cache"], code)
    assert "左阵" in str(info2.value) and "没有任何有效单位" in str(info2.value)
    with pytest.raises(lineup.LineupError):
        lineup.pvp_input(ctx["src"], code, ctx["roster"], sample["cache"].opponent, "排位赛",
                         ctx["presets"], ctx["plugins"], None, ctx["handler_races"])


# ---------------------------------------------------------------- 9. affix 覆写与防御之力 0

def test_affix_override_flows_to_rows_and_verify(ctx, sample):
    """--affix 覆写：报告行、评估、复验都用同一个生效加成（不再回落到守阵加成）。"""
    report = recommend.recommend(
        context=ctx, opponent=sample["opponent"], scene_name="排位赛", capture_dir=None,
        template_codes=[sample["codes"][0], sample["codes"][1]], preset="fast", workers=1,
        top=2, max_candidates=2, coarse_seeds=1, fine_top_k=1, fine_seeds=2,
        affix=7, verify=True, verify_seeds=1)
    assert report["params"]["affix"] == 7
    assert sample["cache"].affix == 6, "守阵本身的加成是 6，覆写值必须与它不同才有判别力"
    assert report["top"], report
    assert all(row["affix"] == 7 for row in report["top"])
    assert all(row["formation_code"] for row in report["top"])
    assert report["verify"]["all_ok"] is True, report["verify"]
    assert report["verify"]["affix"] == 7
    # 生效加成真的进了战斗输入：affix=7 与守阵自带的 6 在场景里不同
    cached, _warnings = ev.build_input(sample["cache"], report["top"][0]["code"], 7)
    assert cached["scene"]["formation_affix"]["0"] == 7
    assert cached["scene"]["formation_affix"]["1"] == 6


def test_defense_buff_26_end_to_end(ctx, capture_data):
    """防御之力 **26（繁花成阵）** 端到端透传：守阵 → 推荐 → 战斗输入 → 场景处理器。

    2026-12-05：本赛季排位守阵以 26 为主流（今日 184 条守阵里 26×66），但旧夹具写死
    `buff_id in (25, 22)` 让 19 条用例长期 skip，26 号从未被测过。这条用例从 `capture/`
    里真实取一条 26 号守阵，逐层断言：

    1. `normalize_opponent` 保留 26（不被 `_defense_buff_int` 吞掉）；
    2. `DefenderCache` 把 `scene:繁花成阵` 挂到**守方**（阵营 1）；
    3. 战斗输入的 `sources.defense_buff["1"]` 带 id=26 与处理器名；
    4. 与完整 `pvp_input` 逐场一致（缓存评估器没有偷工减料）。
    """
    if 26 not in arena_config.DEFENSE_BUFF_IDS:
        pytest.skip("当前赛季的 DEFENSE_BUFF_IDS 里没有 26（换季了）")
    entry = None
    for task in capture_data["tasks"]:
        if task["kind"] != "paiwei":
            continue
        for defend in task["defends"]:
            if defend.get("buff_id") == 26 and len(defend.get("pets") or ()) >= 6:
                entry = {"defend": defend, "opponent": arena.opponent_of(defend),
                         "task": task}
                break
        if entry is not None:
            break
    if entry is None:
        pytest.skip("capture/ 里没有 buff=26 的满编排位守阵")
    opponent = ev.normalize_opponent(entry["opponent"])
    assert opponent["defense_buff"] == 26
    cache = ev.DefenderCache(ctx, opponent, "排位赛")
    assert defense_buff_handler(26) == "scene:繁花成阵"
    with ev.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent, max_candidates=2)
    assert candidates, stats.get("skipped_reasons")
    code = candidates[0]["code"]
    cached, _warnings = ev.build_input(cache, code)
    assert "scene:繁花成阵" in cached["scene"]["handlers"]["1"]
    record = cached["sources"]["defense_buff"]["1"]
    assert record["id"] == 26 and record["handler"] == "scene:繁花成阵"
    full, _warnings2, _formation = lineup.pvp_input(
        ctx["src"], code, ctx["roster"], cache.opponent, "排位赛", ctx["presets"],
        ctx["plugins"], None, ctx["handler_races"],
        left_spec={"affix": cache.affix, "scene_plugins_off": [], "scene_plugins_add": []})
    assert cached["scene"]["handlers"]["1"] == full["scene"]["handlers"]["1"]
    expect = ev.run_seeds(full, [0], ctx["plugins"])
    actual = ev.run_seeds(cached, [0], ctx["plugins"])
    assert [(row["winner"], row["rounds"], row["error"]) for row in expect] == \
           [(row["winner"], row["rounds"], row["error"]) for row in actual]

def test_defense_buff_zero_is_normalized_to_none(ctx, sample):
    """bi / defense_buff / buff_id 里的 0（含 "0"、0.0）归一为 None，不误报「不是本赛季的防御之力」。"""
    for value in (0, "0", 0.0, None, "", -0):
        opponent = ev.normalize_opponent({"uid": 1, "name": "甲", "cf": {"ps": "1#0#0#0#0#0#0#0#0"},
                                          "records": {}, "bi": value})
        assert opponent["defense_buff"] is None, value
    assert ev._defense_buff_int(25) == 25
    assert ev._defense_buff_int("25") == 25
    assert ev._defense_buff_int(25.0) == 25
    assert ev._defense_buff_int(0) is None
    # 键优先级与 Phase 0 的 opponents._defense_buff_of 一致：bi > defense_buff > buff_id
    merged = ev.normalize_opponent({"uid": 1, "cf": {}, "records": {},
                                     "bi": 25, "defense_buff": 22, "buff_id": 24})
    assert merged["defense_buff"] == 25
    # 0 号防御之力：不告警、不挂场景处理器、来源记录 id 为 None
    raw = dict(sample["entry"]["defend"])
    raw["buff_id"] = 0
    cache = ev.DefenderCache(ctx, ev.normalize_opponent(raw), "排位赛")
    assert cache.opponent["defense_buff"] is None
    inp, warnings = ev.build_input(cache, sample["codes"][0])
    assert not [text for text in warnings if "不是本赛季的防御之力" in text]
    assert inp["sources"]["defense_buff"]["1"]["id"] is None
    assert inp["scene"]["handlers"]["1"] == []


# ---------------------------------------------------------------- 10. 修复链路与元数据同步

def _find_repair(src, roster, owned, kind):
    """找一个能被该种关联修复触发的最小阵容（1 主 + 1 关联）。"""
    summoners = ((src.get("summon_coeffs") or {}).get("summoners") or {})
    for owner in owned[:16]:
        for child in owned[:16]:
            if owner == child:
                continue
            if kind == "契约" and owner in summoners and child in summoners.get(owner, ()):
                continue                       # 合法配对，留给负例筛选
            lineup_data = {"mains": [{"slot": 0, "race": owner}],
                           "links": [{"kind": kind, "owner_slot": 0,
                                      "slot": 0 if kind == "神使" else 4, "race": child}],
                           "hero": None, "psychic": None, "transforms": []}
            result = cand_mod.validate_lineup(src, roster, lineup_data)
            if result[0] and any("已去掉" in note for note in result[2]):
                return lineup_data, result
    return None, None


def test_validate_lineup_repairs_carry(ctx, sample):
    """同格携带（神使）不合法时真的去掉它（旧实现是死分支），且修复后元数据与代码一致。"""
    _info, by_base, _base_of, _bases = cand_mod.roster_maps(ctx["src"], ctx["roster"])
    lineup_data, result = _find_repair(ctx["src"], ctx["roster"], sorted(by_base), "神使")
    assert result, "背包里找不到可构造的非法神使配对"
    code, decoded, notes, errors, repaired = result
    assert errors == []
    assert any("已去掉同格携带" in note for note in notes), notes
    assert repaired["links"] == []
    assert repaired == cand_mod.lineup_of_code(decoded)
    assert lineup._validate_decoded_formation(ctx["src"], code, ctx["roster"], None) == []
    candidate = cand_mod._candidate(code, decoded, "capture", "修复样例", {}, notes)
    assert candidate["lineup"] == repaired


def test_validate_lineup_repairs_contract(ctx, sample):
    """契约/召唤不在召唤表时真的去掉它，且修复后元数据与代码一致。"""
    _info, by_base, _base_of, _bases = cand_mod.roster_maps(ctx["src"], ctx["roster"])
    lineup_data, result = _find_repair(ctx["src"], ctx["roster"], sorted(by_base), "契约")
    assert result, "背包里找不到可构造的非法契约配对"
    code, decoded, notes, errors, repaired = result
    assert errors == []
    assert any("已去掉契约/召唤" in note for note in notes), notes
    assert repaired["links"] == []
    assert repaired == cand_mod.lineup_of_code(decoded)
    assert lineup._validate_decoded_formation(ctx["src"], code, ctx["roster"], None) == []


def test_candidate_metadata_matches_code(ctx, sample):
    """所有候选的 lineup 元数据都能由最终阵型代码反推（修复后不残留旧字段）。"""
    for candidate in sample["candidates"]:
        decoded = fc.decode(candidate["code"])
        assert candidate["lineup"] == cand_mod.lineup_of_code(decoded)
        stages = [item["skill_id"] for item in candidate["lineup"]["transforms"]]
        decoded_stages = [item.get("i") for item in
                          ((decoded.get("sc") or {}).get("ts") or {}).get("s") or ()]
        assert stages == decoded_stages
        assert candidate["lineup"]["hero"] == ((decoded.get("sc") or {}).get("h") or {}).get("i")
        assert candidate["lineup"]["psychic"] == ((decoded.get("sc") or {}).get("p") or {}).get("i")


# ---------------------------------------------------------------- 7. 空/异常边界

def test_empty_candidates_report_is_graceful(ctx, sample):
    """全部模板非法 + 没有采集目录：返回 ok=False 的空报告，格式化与红线都不崩。"""
    report = recommend.recommend(context=ctx, opponent=sample["opponent"], scene_name="排位赛",
                                 template_codes=["AQ不合法LEGEND"], preset="fast",
                                 workers=1, capture_dir=None, max_candidates=5)
    assert report["ok"] is False
    assert report["rows"] == [] and report["top"] == []
    assert report["disclaimers"] == list(recommend.DISCLAIMERS)
    text = recommend.format_report(report)
    for line in recommend.DISCLAIMERS:
        assert line in text
    assert "没有" in text


def test_arena_opponent_without_defense_buff(ctx, arena_opponent):
    """竞技场守阵没有防御之力：不写 sources.defense_buff、不挂场景处理器，照常能跑。"""
    if arena_opponent is None:
        pytest.skip("capture/ 里没有竞技场守阵")
    opponent = ev.normalize_opponent(arena_opponent["opponent"])
    assert "defense_buff" not in opponent
    cache = ev.DefenderCache(ctx, opponent, arena_opponent["task"]["scene"])
    with ev.memoized_registry():
        candidates, _stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent, max_candidates=1)
    assert candidates
    inp, _warnings = ev.build_input(cache, candidates[0]["code"])
    assert "defense_buff" not in (inp.get("sources") or {})
    assert inp["scene"]["handlers"]["1"] == []
    runs = ev.run_seeds(inp, [0], ctx["plugins"])
    assert runs[0]["error"] is None


def test_resolve_params_rejects_bad_values():
    assert cand_mod.resolve_params("standard")["preset"] == "standard"
    params = cand_mod.resolve_params("fast", max_candidates=7, coarse_seeds=2, fine_seeds=5,
                                     fine_top_k=3, seed_base=100, top=2)
    assert params["max_candidates"] == 7 and params["fine_top_k"] == 3 and params["top"] == 2
    stage1, stage2 = cand_mod.seeds_of(params)
    assert stage1 == [100, 101] and stage2 == [102, 103, 104]
    for kwargs in ({"preset": "unknown"}, {"coarse_seeds": 0}, {"fine_seeds": 1, "coarse_seeds": 3},
                   {"max_candidates": 0}, {"fine_top_k": -1}):
        with pytest.raises(ValueError):
            cand_mod.resolve_params(kwargs.pop("preset", "standard"), **kwargs)


def test_memoized_registry_restores_functions(ctx):
    """记忆化只在 with 块内生效，退出后原函数逐个还原（不改全局）。"""
    original = {"race_info": lineup.race_info, "_base_of": lineup._base_of,
                "_identity_of": lineup._identity_of}
    with ev.memoized_registry():
        assert lineup.race_info is not original["race_info"]
        assert lineup._base_of is not original["_base_of"]
        with ev.memoized_registry():
            pass
        assert lineup.race_info is not original["race_info"]       # 嵌套时仍生效
    for name, function in original.items():
        assert getattr(lineup, name) is function


def test_legend_scene_trims_to_five_mains(ctx, capture_data):
    """传奇竞技场是 5+1：6 主守阵迁移过来要裁到 5 主，裁完仍能通过 pvp_input 装配。"""
    task = next((item for item in capture_data["tasks"] if item["key"] == "legend-zone2"), None)
    if task is None or not task["defends"]:
        pytest.skip("capture/ 里没有传奇竞技场守阵")
    defend = next((item for item in task["defends"] if len(item.get("pets") or ()) >= 6), None)
    if defend is None:
        pytest.skip("传奇竞技场没有满编守阵")
    opponent = ev.normalize_opponent(arena.opponent_of(defend))
    with ev.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent,
            max_candidates=10, scene_name="传奇竞技场")
    assert candidates, stats.get("skipped_reasons")
    assert max(len(candidate["lineup"]["mains"]) for candidate in candidates) <= 5
    for candidate in candidates:
        assert lineup._validate_decoded_formation(
            ctx["src"], candidate["code"], ctx["roster"], None) == []
    cache = ev.DefenderCache(ctx, opponent, "传奇竞技场")
    for candidate in candidates[:2]:
        ev.build_input(cache, candidate["code"])
    inp, _warnings, _formation = lineup.pvp_input(
        ctx["src"], candidates[0]["code"], ctx["roster"], opponent, "传奇竞技场",
        ctx["presets"], ctx["plugins"], None, ctx["handler_races"])
    mains = [unit for unit in inp["units"] if unit["team"] == 0 and not unit.get("relation")]
    assert len(mains) <= 5


def test_bad_candidate_does_not_break_batch(ctx, sample):
    """单套候选装配失败只记自己那几场 error，不影响同批其他候选，并被排序压到最后。"""
    bad_code = cand_mod.code_from_lineup([{"slot": 0, "race": 999999}])[0]
    jobs = [{"index": 0, "code": bad_code, "affix": None, "seeds": [0, 1]},
            {"index": 1, "code": sample["codes"][0], "affix": None, "seeds": [0, 1]}]
    with ev.JobRunner(_worker_config(sample["opponent"]), 1) as runner:
        runner.use_context(ctx, sample["cache"])
        replies = runner.run(jobs)
    assert len(replies) == 2
    assert [run["error"] for run in replies[0]["runs"]] == [replies[0]["error"]] * 2
    assert replies[0]["error"] and "装配失败" in replies[0]["error"]
    assert not any(run["error"] for run in replies[1]["runs"])
    bad_stats = ev.aggregate_runs(replies[0]["runs"])
    assert bad_stats["errors"] == 2 and bad_stats["valid"] == 0
    assert bad_stats["win_rate"] == 0.0 and bad_stats["wilson_lower"] == 0.0
    rows = ev.sort_rows([{"index": 0, "signature": "bad", "stats": bad_stats,
                          "rank_score": bad_stats["rank_score"]},
                         {"index": 1, "signature": "ok",
                          "stats": ev.aggregate_runs(replies[1]["runs"])}])
    assert [row["index"] for row in rows] == [1, 0]


def test_trim_lineup_helpers():
    """裁员助手：超上限的主精灵与失主关联都被去掉，且不动原对象。"""
    lineup_data = {"mains": [{"slot": 0, "race": 1}, {"slot": 1, "race": 2}, {"slot": 2, "race": 3}],
                   "links": [{"kind": "神使", "owner_slot": 0, "slot": 0, "race": 9},
                             {"kind": "契约", "owner_slot": 2, "slot": 3, "race": 8}],
                   "hero": None, "psychic": None, "transforms": []}
    notes = []
    trimmed = cand_mod.trim_lineup(lineup_data, 2, 1, notes)
    assert [item["slot"] for item in trimmed["mains"]] == [0, 1]
    assert trimmed["links"] == [lineup_data["links"][0]]
    assert len(lineup_data["mains"]) == 3 and len(lineup_data["links"]) == 2
    assert notes
    assert cand_mod.scene_limits("传奇竞技场") == (5, 1)
    assert cand_mod.scene_limits("排位赛") == (6, 1)
    assert cand_mod.scene_limits("精灵试用") == (None, None)


def test_trim_lineup_preserves_carry_alongside_contract():
    """神使（同格携带）不占契约/召唤配额：1 契约 + 1 神使在 link_limit=1 下必须同时保留。"""
    lineup_data = {
        "mains": [{"slot": i, "race": 100 + i} for i in range(6)],
        "links": [
            {"kind": "契约", "owner_slot": 0, "slot": 6, "race": 201},
            {"kind": "神使", "owner_slot": 1, "slot": 1, "race": 202},
        ],
        "hero": None, "psychic": None, "transforms": [],
    }
    notes = []
    trimmed = cand_mod.trim_lineup(lineup_data, 6, 1, notes)
    assert len(trimmed["mains"]) == 6
    assert [item["kind"] for item in trimmed["links"]] == ["契约", "神使"]
    assert not notes
    # 若真有 2 个契约/召唤 + 1 个神使，只裁掉多余的契约/召唤，神使仍保留
    lineup_two = dict(lineup_data, links=lineup_data["links"] + [
        {"kind": "召唤", "owner_slot": 2, "slot": 7, "race": 203},
    ])
    notes2 = []
    trimmed2 = cand_mod.trim_lineup(lineup_two, 6, 1, notes2)
    assert [item["kind"] for item in trimmed2["links"]] == ["契约", "神使"]
    assert any("契约/召唤" in note for note in notes2)


def test_ranked_candidates_prefer_full_six_plus_one_over_legend_five_plus_one(ctx):
    """排位赛（6+1）生成候选时：优先排位/满编 6 主阵，不能被 5+1 传奇模板挤占。"""
    with ev.memoized_registry():
        cands, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE,
            max_candidates=18, mode="ranked")
    assert len(cands) == 18, stats
    assert all(len(c["lineup"]["mains"]) == 6 for c in cands), [
        (c["label"], len(c["lineup"]["mains"])) for c in cands
    ]
    assert all("传奇" not in c["label"] for c in cands)


def test_sort_key_zero_win_rate_prefers_longer_survival_rounds():
    """全败（win_rate==0）时：撑更多回合的排在 1 回合被秒的残编阵前面。"""
    def zero_stats(rounds):
        row = ev.aggregate_runs(_wilson_rows(0, 6))
        row["avg_rounds"] = rounds
        return row
    rows = [
        {"index": 0, "signature": "wiped", "stats": zero_stats(1.0)},
        {"index": 1, "signature": "fought", "stats": zero_stats(5.0)},
    ]
    ranked = ev.sort_rows(rows)
    assert [row["index"] for row in ranked] == [1, 0]


def test_code_helpers_roundtrip_and_signature():
    """code_from_lineup / signature_of / roundtrip_ok 的纯函数行为。"""
    code, decoded = cand_mod.code_from_lineup(
        [{"slot": 0, "race": 7505}, {"slot": 1, "race": 7580}],
        links=[{"kind": "契约", "owner_slot": 1, "slot": 2, "race": 7573}],
        hero=306260, psychic=808001, transforms=[{"skill_id": 507396, "slot": 0}])
    assert fc.encode(fc.decode(code)) == code
    assert fc.game_parse(code)["ok"] is True
    assert cand_mod.roundtrip_ok(code) is True
    assert decoded["ps"] == [{"p": 0, "r": 7505},
                             {"p": 1, "r": 7580, "ar": 1, "a": {"p": 2, "r": 7573}}]
    assert decoded["sc"]["ts"]["s"] == [{"s": [{"p": 0, "i": 0}], "i": 507396}]
    assert cand_mod.signature_of(decoded) == cand_mod.signature_of(fc.decode(code))
    assert "h:306260" in cand_mod.signature_of(decoded)
    with pytest.raises(ValueError):
        cand_mod.code_from_lineup([{"slot": 9, "race": 7505}])


# ---------------------------------------------------------------- Phase 2：P0-1 / P0-2 / P1-3 / P1-4

def test_sort_key_coarse_stage_uses_upper_bound_only_as_tiebreak():
    """P0-1：coarse_stage 只在并列层用 wilson_upper；默认口径完全不变。"""
    low_upper = {"index": 0, "signature": "a", "source": "capture",
                 "stats": {"valid": 1, "total": 3, "win_rate": 1.0, "wilson_lower": 0.4385,
                           "wilson_upper": 0.70, "avg_rounds": 5.0, "avg_alive": 3.0}}
    high_upper = {"index": 1, "signature": "b", "source": "capture",
                  "stats": {"valid": 1, "total": 3, "win_rate": 1.0, "wilson_lower": 0.4385,
                            "wilson_upper": 0.90, "avg_rounds": 9.0, "avg_alive": 3.0}}
    # 默认排序：回合少的在前（low_upper 更快）
    assert [r["index"] for r in ev.sort_rows([high_upper, low_upper])] == [0, 1]
    # 粗筛期：上界更高的排在前面（同样的 wilson_lower，样本更不像 3 场运气）
    assert [r["index"] for r in ev.sort_rows([high_upper, low_upper], coarse_stage=True)] == [1, 0]
    # 非粗筛期不允许因为 upper 改变排序键
    assert ev.sort_key(high_upper) == ev.sort_key(high_upper, coarse_stage=False)


def test_signature_of_includes_formation_affix():
    """P1-4：signature 首位纳入阵型加成 a，同阵不同加成必须区分。"""
    _code0, decoded0 = cand_mod.code_from_lineup([{"slot": 0, "race": 7505}], affix=0)
    _code7, decoded7 = cand_mod.code_from_lineup([{"slot": 0, "race": 7505}], affix=7)
    zero = cand_mod.signature_of(decoded0)
    seven = cand_mod.signature_of(decoded7)
    assert zero != seven
    assert zero.startswith("a0|") and seven.startswith("a7|")
    assert cand_mod.signature_of(fc.decode(_code0)) == zero


def test_export_codes_reports_affix_match():
    """P1-4：导出块给出 affix_in_code / affix_evaluated / affix_match。"""
    code, _decoded = cand_mod.code_from_lineup([{"slot": 0, "race": 7505}], affix=6)
    good = {"rank": 1, "label": "a", "code": code, "affix": 6, "roundtrip_ok": True}
    bad = {"rank": 2, "label": "b", "code": code, "affix": 0, "roundtrip_ok": True}
    block = recommend._export_codes([good, bad])
    assert block["affix_match"] == 1
    items = dict((item["rank"], item) for item in block["items"])
    assert items[1]["affix_in_code"] == 6 and items[1]["affix_match"] is True
    assert items[2]["affix_match"] is False


def test_public_row_carries_affix_match():
    """P1-4：公开行带 affix_match，前端与报告都能自查口径是否贯通。"""
    code, _decoded = cand_mod.code_from_lineup([{"slot": 0, "race": 7505}], affix=0)
    row = {"index": 0, "rank": 1, "label": "x", "source": "template", "code": code,
           "affix": 0, "signature": "s", "roundtrip_ok": True,
           "stats": {"valid": 1, "total": 3, "win_rate": 1.0,
                     "wilson_lower": 0.4, "wilson_upper": 0.9}}
    assert recommend.public_row(row)["affix_match"] is True
    assert recommend.public_row(dict(row, affix=6))["affix_match"] is False


def test_substitute_prefers_same_attribute_over_higher_power():
    """P0-2：同属性候选必须击败战力更高的异属性候选（旧实现评分恒 0 → 退化成战力最高）。"""
    full = {100: {"attributes": "27", "job": "26-23", "orgName": "目标"},
            200: {"attributes": "27", "job": "21", "orgName": "同属性低战力"},
            300: {"attributes": "11", "job": "21", "orgName": "异属性高战力"}}
    by_base = {200: [{"power_max": 1000}], 300: [{"power_max": 9000}]}
    power_of = lambda race: 1000.0 if race == 200 else 9000.0
    picked = cand_mod._substitute(full, by_base, set(), 100, set(by_base),
                                  full=full, power_of=power_of)
    assert picked == 200


def test_substitute_falls_back_to_power_when_target_unknown():
    """P0-2：目标本体不在图鉴（无属性/职业）时退回战力优先，且结果确定。"""
    full = {200: {"attributes": "27", "job": "21"}, 300: {"attributes": "11", "job": "21"}}
    by_base = {200: [{"power_max": 1000}], 300: [{"power_max": 9000}]}
    power_of = lambda race: 1000.0 if race == 200 else 9000.0
    first = cand_mod._substitute(full, by_base, set(), 999999, set(by_base),
                                 full=full, power_of=power_of)
    second = cand_mod._substitute(full, by_base, set(), 999999, set(by_base),
                                  full=full, power_of=power_of)
    assert first == second == 300


def test_substitute_respects_used_and_protected():
    """P0-2：已用本体与受保护本体都不会被再次选中。"""
    full = {100: {"attributes": "27", "job": "21"},
            200: {"attributes": "27", "job": "21"},
            300: {"attributes": "27", "job": "21"}}
    by_base = {200: [{"power_max": 9000}], 300: [{"power_max": 1000}]}
    power_of = lambda race: 9000.0 if race == 200 else 1000.0
    picked = cand_mod._substitute(full, by_base, {200}, 100, set(by_base),
                                  full=full, power_of=power_of)
    assert picked == 300
    assert cand_mod._substitute(full, by_base, set(), 100, set(by_base),
                                full=full, power_of=power_of,
                                protected={200}) == 300


def test_lineup_from_skeleton_keeps_carry_same_base_as_main(ctx):
    """P0-2：同格神使可与主精灵同本体（seat_used / carry_used 拆开）；两只同本体神使仍去重。"""
    _info, by_base, _base_of, _bases, _full = cand_mod.roster_maps_full(ctx["src"], ctx["roster"])
    owned = sorted(by_base)
    if not owned:
        pytest.skip("背包没有本体")
    base = owned[0]
    skeleton = {"mains": [{"slot": 0, "race": base}], "contracts": [],
                "carries": [{"owner_slot": 0, "slot": 0, "race": base},
                            {"owner_slot": 0, "slot": 1, "race": base}],
                "hero": None, "psychic": None, "affix": 0}
    with ev.memoized_registry():
        lineup, notes = cand_mod.lineup_from_skeleton(ctx["src"], ctx["roster"], skeleton)
    assert lineup is not None, notes
    assert [item["race"] for item in lineup["mains"]] == [base]
    carry_races = [item["race"] for item in lineup["links"] if item["kind"] == "神使"]
    # 主精灵 + 同本体神使可以共存；第二只同本体神使仍被去重
    assert carry_races == [base], notes
    assert any("另一只神使本体重复" in text for text in notes), notes


def test_generate_candidates_rejects_underfull_template_and_backfills(ctx):
    """P1-3：来源 A 的 4 主残阵在 6+1 不得静默收下；补位后必须满编且记账。"""
    info, by_base, base_of, _bases, full = cand_mod.roster_maps_full(ctx["src"], ctx["roster"])
    owned = sorted(by_base)
    if len(owned) < 4:
        pytest.skip("背包本体不足 4 只")
    residual = cand_mod.code_from_lineup(
        [{"slot": 0, "race": owned[0]}, {"slot": 2, "race": owned[1]},
         {"slot": 4, "race": owned[2]}, {"slot": 6, "race": owned[3]}])[0]
    with ev.memoized_registry():
        cands, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], template_codes=[residual], max_candidates=5,
            capture_dir=None, include_capture=False, scene_name="排位赛", mode="ranked")
    assert stats["underfull"]["template"] == 1, stats
    for candidate in cands:
        assert len(candidate["lineup"]["mains"]) == 6, candidate["label"]
    if not cands:
        pytest.skip("背包可用本体不足以补位到 6 主")
    assert stats["underfull"]["backfilled"] >= 1, stats


def test_generate_candidates_legend_backfills_or_trims_to_five(ctx):
    """P1-3：传奇 5+1 下 4 主欠编会被拦下并补位到 5 主。"""
    info, by_base, base_of, _bases, full = cand_mod.roster_maps_full(ctx["src"], ctx["roster"])
    owned = sorted(by_base)
    if len(owned) < 4:
        pytest.skip("背包本体不足 4 只")
    residual = cand_mod.code_from_lineup(
        [{"slot": 0, "race": owned[0]}, {"slot": 2, "race": owned[1]},
         {"slot": 4, "race": owned[2]}, {"slot": 6, "race": owned[3]}])[0]
    with ev.memoized_registry():
        cands, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], template_codes=[residual], max_candidates=5,
            capture_dir=None, include_capture=False, scene_name="传奇竞技场",
            mode="arena_legend")
    assert stats["underfull"]["template"] == 1, stats
    for candidate in cands:
        assert len(candidate["lineup"]["mains"]) == 5, candidate["label"]


def test_generate_candidates_never_emits_residual_lineup(ctx):
    """P1-3：任何模式的候选都必须满编（绝不允许把 4 主残阵放进 6+1 候选池）。"""
    with ev.memoized_registry():
        cands, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, max_candidates=18,
            scene_name="排位赛", mode="ranked")
    assert cands, stats
    for candidate in cands:
        assert len(candidate["lineup"]["mains"]) == 6, (
            candidate["label"], len(candidate["lineup"]["mains"]))
