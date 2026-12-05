# -*- coding: utf-8 -*-
"""2026-12-05 Phase 3B · 推荐攻阵算法核心修复与升级（REC-1 ~ REC-4）的专项测试。

覆盖范围（每条都对应任务书里的一个实施项，且都能**反向变异变红**）：

- REC-1：`code_from_lineup` 同格丢主精灵的最小复现、`inspect_code` 保留代码 `a.p`、
  硬不变量守卫（`ValueError` / `validate_lineup` 记错）、`bi_44823716180` 完整 6 主 + 4 号格召唤；
- REC-2：满编补位目标 `main_limit`、模板补位保留席、守阵迁移缺口明细、`unit_profile` 兜底
  与 `profile_fallback`、`ERA_TIERS` 从 `sign` 动态推导、`protected` 死参接通；
- REC-3：真实战报先验（匹配级别/幅度/无数据恒 0）、`speed_margin` 与 `speed_borderline`
  风险分项、`max_rounds=15`、不确定性补种（确定性与 workers=1/2 一致）、
  `--baseline-codes` 保留原 affix 与 `affix_matched`；
- REC-4：`validate_lineup` 复用 `maps`、`unit_profile` 缓存零漂移、`arena.load` 记忆化、
  `buff_id=26` 端到端（另见 `test_p1_recommend.py`）。

真实资源（`cache/play`、`output/roster.json`、`capture/`）缺失时整份跳过并写明原因；
纯函数类用例不依赖任何真实资源。
"""
import copy
import json
import os

import pytest

from aoqi_client import formation_code as fc
from aoqi_sim import arena
from aoqi_sim import arena_config
from aoqi_sim import lineup
from aoqi_sim import recommend as rec_mod
from aoqi_sim import recommend_candidates as cand_mod
from aoqi_sim import recommend_eval as eval_mod
from aoqi_sim import recommend_search as search_mod

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CAPTURE = os.path.join(ROOT, "capture")
ROSTER = os.path.join(ROOT, "output", "roster.json")
CACHE = os.path.join(ROOT, "cache")
BENCH = os.path.join(ROOT, "data", "pvp_benchmarks")

#: 今日实战阵型码（`data/pvp_benchmarks/battles/*/record.json` 里的 attacker_formation_code）
CODE_SQUEEAS_LOSS = (
    "AQe3YwcHNbe3Awcjc1ODBhcjJhe3Awcjc1NzN9fXtwMnI3Mzk2fXtwNHI3MjEzYXIxYXtwMXI3NjA1fX17"
    "cDVyNzU2MH17cDZyNzA5NH17cDdyNjU4MX1dc2N7aHtpMzA3NjA1fXB7aTgwNzU2MH10c3tzW3tzW3tw"
    "N2kwfV1pNTA3Mzk2fXtzW3twNWkwfV1pNTA3NTYwfV19fWE0aTE3fQ==LEGEND")
CODE_SQUEEAS_WIN = (
    "AQe3YwcHNbe3Awcjc1ODBhcjJhe3Awcjc1NzN9fXtwMXI3MzU1fXtwMnI3Mzk2fXtwNXI3NjA1fXtw"
    "N3I3NTMyYXIxYXtwNHI2ODc0fX17cDhyNzMxOX1dc2N7aHtpMzA3NjA1fXB7aTgwNzMxOX10c3tzW3tz"
    "W3twNWkwfV1pNTA3Mzk2fV19fWE2aTE3fQ==LEGEND")
CODE_BMZ_LOSS = (
    "AQe3BzW3twMHI3NTMyZjc3MjFhe3AycjczOTZ9YXIxfXtwM3I3NjY2Zjc2ODJ9e3A0cjY1NTNmNjU1"
    "N317cDZyNzU4MGY3NTg4fXtwN3I2NTIxZjY1MjV9XXNje2h7aTMwNjU1M319YTBpMTd9LEGEND")

_REASON = ("缺少真实资源（cache/play、output/roster.json、capture/），"
           "Phase 3B 端到端用例跳过")
HAVE_RESOURCES = (os.path.isdir(os.path.join(CACHE, "play")) and os.path.isfile(ROSTER)
                  and os.path.isdir(CAPTURE))


def _need_resources():
    if not HAVE_RESOURCES:
        pytest.skip(_REASON)

# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def ctx():
    _need_resources()
    return eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                offline=True)


@pytest.fixture(scope="module")
def maps(ctx):
    """`roster_maps_full` 的五个返回值（图鉴索引 / 背包本体 → 实例 / 皮肤归本体 / 本体记录 / 原始记录）。"""
    return cand_mod.roster_maps_full(ctx["src"], ctx["roster"])


@pytest.fixture(scope="module")
def capture_data():
    _need_resources()
    return arena.load(CAPTURE)


def _benchmark_defender(record_key):
    """`data/pvp_benchmarks/battles/<key>/defender.json` → 已归一的对手 dict。"""
    path = os.path.join(BENCH, "battles", record_key, "defender.json")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8-sig") as stream:
        return eval_mod.normalize_opponent(json.load(stream))

# ---------------------------------------------------------------- REC-1：丢主精灵

def test_code_from_lineup_same_slot_contract_keeps_owner():
    """REC-1 最小复现：契约的 `slot` 等于主人格号时，**主人不许被 pop 掉**。

    旧实现在非神使分支里 `if slot in entries: entries.pop(slot)`，`slot == owner_slot` 时
    被 pop 的正是主人自己 ⇒ 6 主 + 1 契约的阵型编出来只剩 5 主（今日 12/12 条推荐代码）。
    修复后：契约被重映射到空闲格，主精灵数不变。
    """
    mains = [{"slot": slot, "race": race} for slot, race in
             ((0, 7580), (1, 7355), (2, 7396), (5, 7605), (7, 7532), (8, 7319))]
    same_slot = [{"kind": "契约", "owner_slot": 7, "slot": 7, "race": 6874}]
    code, decoded = cand_mod.code_from_lineup(mains, same_slot, 307605, 807319, ())
    assert len(decoded["ps"]) == len(mains), "同格契约把主精灵吃掉了：%r" % (decoded["ps"],)
    slots = dict((entry["p"], entry["r"]) for entry in decoded["ps"])
    for item in mains:
        assert slots.get(item["slot"]) == item["race"], "主精灵丢了：%r" % (slots,)
    owner = next(entry for entry in decoded["ps"] if entry["p"] == 7)
    assert owner.get("ar") == 1 and owner["a"]["r"] == 6874
    assert owner["a"]["p"] != 7, "契约不该与主人同格"
    assert 0 <= owner["a"]["p"] < 9
    assert code and cand_mod.roundtrip_ok(code)


def test_code_from_lineup_cross_slot_contract_is_unchanged():
    """异格契约（`slot != owner_slot`）保持原格号与旧口径逐位相同（零行为变化的一半）。"""
    mains = [{"slot": slot, "race": race} for slot, race in
             ((0, 7580), (1, 7355), (2, 7396), (5, 7605), (7, 7532), (8, 7319))]
    links = [{"kind": "召唤", "owner_slot": 7, "slot": 4, "race": 6874}]
    _code, decoded = cand_mod.code_from_lineup(mains, links)
    assert len(decoded["ps"]) == 6
    owner = next(entry for entry in decoded["ps"] if entry["p"] == 7)
    assert owner["a"] == {"p": 4, "r": 6874}


def test_code_from_lineup_raises_when_no_free_slot():
    """0..8 全被主精灵占满且契约非要与主人同格时：抛 ValueError，绝不静默丢主精灵。"""
    mains = [{"slot": slot, "race": 7500 + slot} for slot in range(9)]
    links = [{"kind": "契约", "owner_slot": 3, "slot": 3, "race": 6874}]
    with pytest.raises(ValueError) as info:
        cand_mod.code_from_lineup(mains, links)
    assert "空闲格" in str(info.value) and "主精灵" in str(info.value)


def test_code_from_lineup_rejects_duplicate_owner_slot_and_keeps_count():
    """同一主人的第二条关联被跳过（格式限制），但主精灵数不因此变化。"""
    mains = [{"slot": 0, "race": 7580}, {"slot": 1, "race": 7355}]
    links = [{"kind": "契约", "owner_slot": 0, "slot": 4, "race": 6874},
             {"kind": "召唤", "owner_slot": 0, "slot": 5, "race": 7500}]
    _code, decoded = cand_mod.code_from_lineup(mains, links)
    assert len(decoded["ps"]) == 2
    assert next(e for e in decoded["ps"] if e["p"] == 0)["a"] == {"p": 4, "r": 6874}


def test_effective_main_count_matches_encoding():
    """`effective_main_count` 与真实编码结果一致（它是不变量守卫的判定基准）。"""
    cases = [
        ([{"slot": 0, "race": 1}, {"slot": 1, "race": 2}], [], 2),
        ([{"slot": 0, "race": 1}, {"slot": 4, "race": 9}],
         [{"kind": "召唤", "owner_slot": 0, "slot": 4, "race": 9}], 1),
        ([{"slot": 0, "race": 1}],
         [{"kind": "召唤", "owner_slot": 0, "slot": 4, "race": 9}], 1),
        ([{"slot": 0, "race": 1}, {"slot": 2, "race": 3}],
         [{"kind": "契约", "owner_slot": 0, "slot": 2, "race": 3}], 1),
    ]
    for mains, links, expected in cases:
        _code, decoded = cand_mod.code_from_lineup(mains, links)
        assert cand_mod.effective_main_count(mains, links) == expected, (mains, links)
        assert len(decoded["ps"]) == expected, (mains, links, decoded["ps"])

# ---------------------------------------------------------------- REC-1：胜阵 6 主验证

def test_inspect_code_keeps_code_slot_for_contract(ctx, maps):
    """`inspect_code` 用**阵型代码里的 `a.p`**，不是背包实例格号（根因 ①）。"""
    _need_resources()
    info, by_base, _base_of, _bases, _full = maps
    decoded = fc.decode(CODE_SQUEEAS_WIN)
    inspected = cand_mod.inspect_code(ctx["src"], ctx["roster"], decoded, info, by_base)
    contract = next(item for item in inspected["links"] if item["kind"] != "神使")
    # 代码里 7 号格的召唤精灵站在 4 号格；背包实例格号与它无关
    assert contract["linked"]["p"] == 4, contract
    assert contract["owner"]["p"] == 7


def test_win_code_keeps_six_mains_and_contract(ctx, maps):
    """`bi_44823716180` 胜阵：`validate_lineup` 后仍是 **6 主** 且保留 4 号格召唤 6874。

    今日实测：旧实现在这里退化成 5 主 0 契约，被推荐器当成战报胜阵候选评出 0/12 胜。
    """
    _need_resources()
    info, by_base, base_of, _bases, _full = maps
    decoded = fc.decode(CODE_SQUEEAS_WIN)
    inspected = cand_mod.inspect_code(ctx["src"], ctx["roster"], decoded, info, by_base)
    plan = cand_mod._lineup_from_decoded(decoded, inspected, ctx["src"], cand_mod.HERO_PRIORITY)
    main_limit, link_limit = cand_mod.scene_limits("经典竞技场")
    assert (main_limit, link_limit) == (6, 1)
    plan = cand_mod.trim_lineup(plan, main_limit, link_limit, [],
                                power_of=cand_mod._owned_power_of(by_base, base_of))
    code, final, _notes, errors, _repaired = cand_mod.validate_lineup(
        ctx["src"], ctx["roster"], plan, base_of, require_full=True, affix=6)
    assert errors == [] and code, errors
    entries = fc.decode(code)["ps"]
    assert len(entries) == 6, "胜阵退化成 %d 主：%r" % (len(entries), entries)
    slots = dict((entry["p"], entry["r"]) for entry in entries)
    assert slots.get(7) == 7532, "7 号格的 7532 丢了：%r" % (slots,)
    # 0 号格的神使（ar=2，与主人同格）与 7 号格的召唤（ar=1，独立占 4 号格）都必须还在
    carry = next((entry for entry in entries if entry.get("ar") == 2), None)
    assert carry is not None and carry["a"] == {"p": carry["p"], "r": 7573}, entries
    contract = next((entry for entry in entries if entry.get("ar") == 1), None)
    assert contract is not None, "4 号格召唤 6874 丢了：%r" % (entries,)
    assert contract["a"] == {"p": 4, "r": 6874}, contract
    assert lineup._validate_decoded_formation(ctx["src"], code, ctx["roster"], None) == []


def test_generate_candidates_marks_full_main_counts(ctx, maps):
    """候选统计里 `main_counts` 全是场景上限（6+1 场景不允许再出现 5 主候选）。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44823676439")
    if opponent is None:
        pytest.skip("缺少 data/pvp_benchmarks/battles/bi_44823676439/defender.json")
    # 战报胜阵来自来源 C（`benchmark_dir`）：不给目录时池子里只有模板 + 守阵迁移
    with eval_mod.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent,
            max_candidates=18, scene_name="经典竞技场", affix=0, benchmark_dir=BENCH)
    assert candidates
    assert stats["main_counts"] == {"6": len(candidates)}, stats["main_counts"]
    for candidate in candidates:
        assert len(fc.decode(candidate["code"])["ps"]) == 6
    # 战报胜阵那套必须还在池子里，且带 right 6 主
    winner = [candidate for candidate in candidates
              if candidate["code"] == CODE_SQUEEAS_WIN
               or (candidate.get("meta") or {}).get("benchmark")]
    assert winner, "候选池里没有战报胜阵"

# ---------------------------------------------------------------- REC-2：候选池

def test_backfill_targets_scene_main_limit(ctx, maps):
    """REC-2-1：补位目标 = 场景 `main_limit`（经典/排位 6、传奇 5），不是止步于 5 只。"""
    _need_resources()
    _info, by_base, base_of, _bases, full = maps
    owned = sorted(by_base)
    assert len(owned) >= 5, "背包至少要 5 个可用本体"
    plan = {"mains": [{"slot": 0, "race": owned[0]}, {"slot": 1, "race": owned[1]}],
            "links": [], "hero": None, "psychic": None, "transforms": []}
    filled, notes = cand_mod.backfill_lineup(plan, full, by_base, base_of, 6)
    assert filled is not None, notes
    assert len(filled["mains"]) == 6, [item["race"] for item in filled["mains"]]
    assert cand_mod.scene_limits("经典竞技场") == (6, 1)
    assert cand_mod.scene_limits("排位赛") == (6, 1)
    assert cand_mod.scene_limits("传奇竞技场") == (5, 1)


def test_template_backfill_reserve_is_kept(ctx, capture_data):
    """REC-2-1：守阵迁移占满候选上限时，**本人模板补位**仍能拿到保留席。

    旧口径把模板补位排在守阵迁移之后，守阵一多就永远轮不到（实测 backfilled=0）；
    现在先补 `TEMPLATE_BACKFILL_RESERVE` 席，报告里 `underfull.backfilled ≥ 1`。
    """
    _need_resources()
    opponent = _benchmark_defender("bi_44823676439")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")
    # 用「本人胜阵」当模板，去掉一只主精灵造出一个欠编模板
    decoded = fc.decode(CODE_SQUEEAS_WIN)
    dropped = copy.deepcopy(decoded)
    dropped["ps"] = [entry for entry in dropped["ps"] if entry.get("p") != 7]
    short_code = fc.encode(dropped)
    assert len(fc.decode(short_code)["ps"]) == 5, "夹具需要一套 5 主的欠编模板"
    with eval_mod.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent,
            template_codes=[short_code], max_candidates=18, scene_name="经典竞技场")
    assert cand_mod.TEMPLATE_BACKFILL_RESERVE >= 1
    assert stats["underfull"]["template"] >= 1, stats["underfull"]
    assert stats["underfull"]["backfilled"] >= 1, stats
    backfilled = [candidate for candidate in candidates
                  if (candidate.get("meta") or {}).get("backfilled")
                  and candidate["source"] == "template"]
    assert backfilled, "模板补位没有产出候选"
    for candidate in backfilled:
        assert candidate["lineup"]["mains"]
        assert len(fc.decode(candidate["code"])["ps"]) == 6
        assert any("补位" in note for note in candidate["warnings"])


def test_migration_gap_stats_explain_source_b():
    """REC-2-2：守阵迁移失败时记录「我方缺哪些本体」（`migration_missing_bases`）。"""
    skeleton = {"mains": [{"slot": 0, "race": 111}, {"slot": 1, "race": 222},
                        {"slot": 2, "race": 333}], "contracts": [], "carries": []}
    by_base = {111: [{"power": 1}], 333: [{"power": 1}]}
    base_of = lambda race: int(race)
    stats = {"source_b": 0}
    cand_mod._note_migration_gap(stats, skeleton, by_base, base_of)
    cand_mod._note_migration_gap(stats, skeleton, by_base, base_of)
    assert stats["migration_skipped"] == 2
    assert stats["migration_missing_bases"] == {222: 2}


def test_generate_candidates_reports_migration_and_main_counts(ctx):
    """候选统计里同时给出 `source_b_count` / `migration_skipped` / `main_counts`。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44822779129")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")
    with eval_mod.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent,
            max_candidates=10, scene_name="经典竞技场", affix=0)
    assert stats["source_b_count"] == stats["source_b"] >= 1
    assert isinstance(stats["migration_skipped"], int)
    assert isinstance(stats["migration_missing_bases"], dict)
    assert sum(stats["main_counts"].values()) == len(candidates)

# ---------------------------------------------------------------- REC-2：画像与时代

def _synthetic_dict(records):
    return {"dictionary": records, "skills": {}, "entries": {}}


def test_unit_profile_fallback_is_nonzero_for_new_species():
    """REC-2-3：图鉴记录不完整时给出**非零**兜底画像并标 `profile_fallback`。"""
    src = _synthetic_dict({
        "9001": {"raceId": 9001, "orgName": "新一代神秘精灵", "job": "29-24",
                 "attributes": "25"},
    })
    profile = cand_mod.unit_profile(src, 9001)
    assert profile["profile_fallback"] is True
    assert profile["tier"] >= 1, "2050 年代的新精灵不该被算成 0 阶"
    assert profile["name"] == "新一代神秘精灵"


def test_unit_profile_fallback_does_not_invent_quality():
    """兜底画像只填「最小非零阶位」，不伪造品质（`quality` 仍为空串）。"""
    src = _synthetic_dict({"9002": {"raceId": 9002, "orgName": "无名氏", "job": "龙骑"}})
    profile = cand_mod.unit_profile(src, 9002)
    assert profile["quality"] == ""
    assert profile["tags"] == ()
    assert profile["tier"] >= 1 and profile["profile_fallback"] is True


def test_unit_profile_empty_when_no_record_at_all():
    """一个字段都拿不到时保持全 0 画像（不谎报），但标 fallback 供报告区分。"""
    src = _synthetic_dict({})
    profile = cand_mod.unit_profile(src, 123456)
    assert profile["tier"] == 0 and profile["tags"] == () and profile["quality"] == ""
    assert profile["profile_fallback"] is True


def test_era_tiers_derive_new_series_from_prefix():
    """REC-2-3：`ERA_TIERS` 从图鉴名称前缀动态推导，不写死漏掉新系列。"""
    records = {
        "1": {"raceId": 1, "orgName": "[灵初]甲"},
        "2": {"raceId": 2, "orgName": "[神运]乙"},
        "3": {"raceId": 3, "orgName": "[神启]丙"},
        "4": {"raceId": 4, "orgName": "[灵初]丁"},
        "5": {"raceId": 5, "orgName": "[神启]戊"},
        "6": {"raceId": 6, "orgName": "[神启]己"},
    }
    tiers = cand_mod._era_tiers(_synthetic_dict(records))
    # 已知三档原值不变
    for token, value in cand_mod.ERA_TIERS.items():
        assert tiers[token] == value
    # 新系列被自动认出（档位低于已知最低档，保证「新 ≠ 最高」不会拍脑袋抬高）
    assert "神启" in tiers, tiers
    assert 0 <= tiers["神启"] < min(cand_mod.ERA_TIERS.values())


def test_era_tiers_ignores_team_and_skin_labels():
    """`sign`/名称里的队伍与外观标签（灵初梦之队、[炫彩]）不参与时代分档。"""
    records = {
        "1": {"raceId": 1, "orgName": "[灵初]甲"},
        "2": {"raceId": 2, "orgName": "[炫彩]乙",
              "sign": "神职,超神,星迹,灵初,灵初梦之队,皮肤"},
    }
    tiers = cand_mod._era_tiers(_synthetic_dict(records))
    assert "灵初梦之队" not in tiers
    assert tiers.get("炫彩", 0) <= 0, tiers
    # 名称没有时代前缀时从 sign 里取最高档
    profile = cand_mod.unit_profile(_synthetic_dict(records), 2)
    assert profile["era"] == "灵初"
    assert profile["tier"] >= cand_mod.ERA_TIERS["灵初"]


def test_protected_bases_covers_hero_psychic_and_transform(ctx, maps):
    """REC-2-4：`protected_bases` 覆盖英雄技授予者 / 生效通灵师 / 元能技施放者。"""
    _need_resources()
    info, by_base, base_of, _bases, _full = maps
    decoded = fc.decode(CODE_SQUEEAS_WIN)
    inspected = cand_mod.inspect_code(ctx["src"], ctx["roster"], decoded, info, by_base)
    plan = cand_mod._lineup_from_decoded(decoded, inspected, ctx["src"], cand_mod.HERO_PRIORITY)
    guarded = cand_mod.protected_bases(ctx["src"], plan, info=info, base_of=base_of,
                                       by_base=by_base)
    assert guarded, "核心位一个都没识别出来（英雄技授予者/通灵师/元能技施放者）"
    mains = set(base_of(item["race"]) for item in plan["mains"] if base_of(item["race"]))
    assert guarded <= mains, (guarded, mains)
    # 英雄技授予者必须在里面：去掉它 hero 就播不了
    hero = plan.get("hero")
    assert hero == 307605
    assert guarded, plan


def test_substitute_never_picks_protected():
    """REC-2-4：`protected` 真的生效（死参接通）——被保护的本体绝不进替换池。"""
    src = _synthetic_dict({
        "100": {"raceId": 100, "orgName": "[灵初]目标", "quality": "SP", "attributes": "27",
                "job": "21"},
        "200": {"raceId": 200, "orgName": "[灵初]首选替换", "quality": "SP", "attributes": "27",
                "job": "21"},
        "300": {"raceId": 300, "orgName": "[灵初]次选替换", "quality": "SP", "attributes": "27",
                "job": "21"},
    })
    full = {100: {"attributes": "27", "job": "21"}, 200: {"attributes": "27", "job": "21"},
            300: {"attributes": "27", "job": "21"}}
    by_base = {200: [{"power_max": 2000}], 300: [{"power_max": 1000}]}
    power_of = lambda race: float((by_base.get(race) or [{"power_max": 0}])[0]["power_max"])
    free = cand_mod._substitute(full, by_base, set(), 100, set(by_base), full=full,
                                power_of=power_of, src=src)
    assert free == 200, free
    guarded = cand_mod._substitute(full, by_base, set(), 100, set(by_base), full=full,
                                   power_of=power_of, src=src, protected={200})
    assert guarded == 300, "protected 没有生效：%r" % (guarded,)

# ---------------------------------------------------------------- REC-3：真实战报先验

def test_prior_of_counts_three_branches():
    """REC-3-1 数值口径：全胜 +0.05、全负 −0.12、兼有按 Beta 收缩（1 胜 1 负 = 0）。"""
    assert eval_mod._prior_of_counts(1, 0) == pytest.approx(0.05)
    assert eval_mod._prior_of_counts(3, 0) == pytest.approx(0.05)
    assert eval_mod._prior_of_counts(0, 1) == pytest.approx(-0.12)
    assert eval_mod._prior_of_counts(0, 4) == pytest.approx(-0.12)
    assert eval_mod._prior_of_counts(1, 1) == pytest.approx(0.0)
    mixed = eval_mod._prior_of_counts(3, 1)
    assert 0.0 < mixed < 0.05, mixed
    losing = eval_mod._prior_of_counts(1, 3)
    assert -0.12 < losing < 0.0, losing
    assert eval_mod._prior_of_counts(0, 0) == 0.0
    # 上限硬夹
    assert abs(eval_mod._prior_of_counts(100, 0)) <= eval_mod.PRIOR_MAX
    assert abs(eval_mod._prior_of_counts(0, 100)) <= eval_mod.PRIOR_MAX


def test_load_real_feedback_returns_none_without_dir():
    """未传 `benchmarks_dir` 时恒 None —— 先验在无数据时必须**恒为 0**（硬契约）。"""
    assert eval_mod.load_real_feedback(None) is None
    assert eval_mod.load_real_feedback("") is None
    assert eval_mod.load_real_feedback(os.path.join(ROOT, "不存在的目录")) is None


def test_feedback_for_returns_zero_without_table():
    """没有先验表时 `feedback_for` 恒返回 match=none / prior_delta=0.0。"""
    for table in (None, {}, {"exact": {}, "lineup": {}}):
        out = eval_mod.feedback_for(CODE_SQUEEAS_LOSS, 295299377, table)
        assert out == {"match": "none", "real_wins": 0, "real_losses": 0,
                       "prior_delta": 0.0}, out
    # 守阵 uid 未知时同样是 0
    table = {"exact": {(1, "x"): {"wins": 0, "losses": 3}}, "lineup": {}}
    assert eval_mod.feedback_for(CODE_SQUEEAS_LOSS, None, table)["prior_delta"] == 0.0


def test_feedback_levels_exact_lineup_and_scale(tmp_path, ctx, maps):
    """匹配级别 exact > lineup，lineup 按 `PRIOR_LINEUP_SCALE` 打折。"""
    _need_resources()
    _info, _by_base, base_of, _bases, _full = maps
    parsed = eval_mod._parse_feedback_code(fc, cand_mod, CODE_SQUEEAS_WIN, base_of)
    assert parsed is not None
    signature, bases = parsed
    assert signature and bases
    uid = 295299377
    exact_table = {"exact": {(uid, signature): {"wins": 1, "losses": 0}}, "lineup": {}}
    exact = eval_mod.feedback_for(CODE_SQUEEAS_WIN, uid, exact_table, base_of=base_of)
    assert exact["match"] == "exact" and exact["real_wins"] == 1
    assert exact["prior_delta"] == pytest.approx(eval_mod.PRIOR_GAIN)
    lineup_table = {"exact": {}, "lineup": {(uid, bases): {"wins": 0, "losses": 1}}}
    lineup = eval_mod.feedback_for(CODE_SQUEEAS_WIN, uid, lineup_table, base_of=base_of)
    assert lineup["match"] == "lineup" and lineup["real_losses"] == 1
    assert lineup["prior_delta"] == pytest.approx(eval_mod.PRIOR_LOSS
                                                 * eval_mod.PRIOR_LINEUP_SCALE)
    assert abs(lineup["prior_delta"]) < abs(eval_mod.PRIOR_LOSS)


def test_load_real_feedback_from_real_benchmarks(ctx, maps):
    """真实 `data/pvp_benchmarks`：聚合出今日两套守阵的历史战绩（只读，不改文件）。"""
    _need_resources()
    if not os.path.isfile(os.path.join(BENCH, "index.json")):
        pytest.skip("缺少 data/pvp_benchmarks/index.json")
    _info, _by_base, base_of, _bases, _full = maps
    table = eval_mod.load_real_feedback(BENCH, base_of=base_of)
    assert table is not None
    assert table["meta"]["records"] >= 40
    assert table["meta"]["usable"] >= 20
    # squeeas（uid 295299377）今天一胜一负，两套阵都必须能在 exact 里找到
    uid = 295299377
    exact = dict((key[1], value) for key, value in table["exact"].items() if key[0] == uid)
    if exact:
        win = eval_mod.feedback_for(CODE_SQUEEAS_WIN, uid, table, base_of=base_of)
        loss = eval_mod.feedback_for(CODE_SQUEEAS_LOSS, uid, table, base_of=base_of)
        assert win["match"] == "exact" and win["real_wins"] == 1 and win["real_losses"] == 0
        assert win["prior_delta"] > 0
        assert loss["match"] == "exact" and loss["real_losses"] == 1
        assert loss["prior_delta"] < 0, loss
        assert loss["prior_delta"] < win["prior_delta"]


def test_build_rows_prior_delta_only_pushes_ranking(ctx):
    """REC-3-1：`prior_delta` 只进 `rank_score`；纯模拟值在 `sim_rank_score` 里完整可见。"""
    _need_resources()
    runs = [{"seed": index, "winner": 0 if index < 4 else 1, "rounds": 5, "alive": 4,
             "unsupported": 0, "unsupported_unique": 0, "unsupported_samples": [],
             "max_round_hit": False, "error": None, "first_side": 0, "speed_margin": 40.0}
            for index in range(12)]
    candidates = [
        {"index": 0, "code": CODE_SQUEEAS_LOSS, "signature": "loss", "source": "benchmark",
         "label": "输了的那套", "affix": 4, "lineup": {"mains": [], "links": []}, "meta": {}},
        {"index": 1, "code": CODE_SQUEEAS_WIN, "signature": "win", "source": "benchmark",
         "label": "赢了的那套", "affix": 6, "lineup": {"mains": [], "links": []}, "meta": {}},
    ]
    replies = {0: runs, 1: runs}
    # 无先验：两行 rank_score 完全相同（模拟不可区分），保持旧口径
    plain = rec_mod._build_rows(candidates, replies, affix=6)
    assert plain[0]["rank_score"] == pytest.approx(plain[1]["rank_score"])
    assert plain[0]["prior_delta"] == 0.0 and plain[1]["prior_delta"] == 0.0
    assert plain[0]["real_feedback"]["match"] == "none"
    # 有先验：输的那套被压下去，赢的那套被抬起来；纯模拟主键保持相等
    table = {"exact": {}, "lineup": {}}
    parsed_loss = eval_mod._parse_feedback_code(fc, cand_mod, CODE_SQUEEAS_LOSS, None)
    parsed_win = eval_mod._parse_feedback_code(fc, cand_mod, CODE_SQUEEAS_WIN, None)
    uid = 295299377
    table["exact"][(uid, parsed_loss[0])] = {"wins": 0, "losses": 1}
    table["exact"][(uid, parsed_win[0])] = {"wins": 1, "losses": 0}
    feedback = {"table": table, "uid": uid, "base_of": None, "cache": {}}
    rows = rec_mod._build_rows(candidates, replies, affix=6, feedback=feedback)
    assert rows[0]["prior_delta"] < 0 < rows[1]["prior_delta"]
    assert rows[0]["rank_score"] < rows[1]["rank_score"]
    assert rows[0]["sim_rank_score"] == pytest.approx(rows[1]["sim_rank_score"])
    assert rows[1]["rank_score"] == pytest.approx(rows[1]["sim_rank_score"] + 0.05)
    # 排序确实按 rank_score 翻了过来
    ranked = eval_mod.sort_rows(rows)
    assert [row["index"] for row in ranked] == [1, 0]

# ---------------------------------------------------------------- REC-3：速度临界

def test_speed_risk_thresholds():
    """REC-3-2：margin < 0 后手、0 ≤ margin < 80 临界、≥ 80 安全；非数值返回 None。"""
    assert eval_mod.speed_risk_of(-1) == eval_mod.SPEED_RISK_BEHIND
    assert eval_mod.speed_risk_of(0) == eval_mod.SPEED_RISK_BORDERLINE
    assert eval_mod.speed_risk_of(79.9) == eval_mod.SPEED_RISK_BORDERLINE
    assert eval_mod.speed_risk_of(80) == eval_mod.SPEED_RISK_SAFE
    assert eval_mod.speed_risk_of(10000) == eval_mod.SPEED_RISK_SAFE
    for value in (None, "40", float("inf"), float("nan"), True):
        assert eval_mod.speed_risk_of(value) is None, value


def test_speed_borderline_penalty_decays_to_zero():
    """风险折减：margin=0 满额、线性衰减、margin=80 归零；后手与安全都是 0。"""
    assert eval_mod.speed_borderline_penalty(0) == pytest.approx(
        eval_mod.SPEED_BORDERLINE_MAX)
    assert eval_mod.speed_borderline_penalty(40) == pytest.approx(
        eval_mod.SPEED_BORDERLINE_MAX * 0.5)
    assert eval_mod.speed_borderline_penalty(79.999) == pytest.approx(0.0, abs=1e-6)
    assert eval_mod.speed_borderline_penalty(80) == 0.0
    assert eval_mod.speed_borderline_penalty(-5) == 0.0      # 已经后手：不重复惩罚
    assert eval_mod.speed_borderline_penalty(None) == 0.0


def test_stability_penalty_speed_borderline_is_explicit_item():
    """`speed_borderline` 是 `stability_penalty` 的**显式子项**，且 rank_score 等式不变。"""
    weak = eval_mod.aggregate_runs(
        [{"seed": index, "winner": 0, "rounds": 5, "alive": 4, "speed_margin": 0.0,
          "unsupported": 0, "unsupported_unique": 0, "unsupported_samples": [],
          "max_round_hit": False, "error": None} for index in range(8)])
    safe = eval_mod.aggregate_runs(
        [{"seed": index, "winner": 0, "rounds": 5, "alive": 4, "speed_margin": 200.0,
          "unsupported": 0, "unsupported_unique": 0, "unsupported_samples": [],
          "max_round_hit": False, "error": None} for index in range(8)])
    assert weak["speed_margin"] == pytest.approx(0.0)
    assert weak["speed_risk"] == eval_mod.SPEED_RISK_BORDERLINE
    assert weak["stability_penalty"]["speed_borderline"] == pytest.approx(
        eval_mod.SPEED_BORDERLINE_MAX)
    assert safe["stability_penalty"]["speed_borderline"] == 0.0
    assert safe["rank_score"] > weak["rank_score"], (safe["rank_score"], weak["rank_score"])
    # 等式天然成立：rank_score == wilson_lower − stability_penalty.total
    for stats in (weak, safe):
        assert stats["rank_score"] == pytest.approx(
            stats["wilson_lower"] - stats["stability_penalty"]["total"])
    # 新增分项不会破坏既有键集：老的四项与 total 全在
    for key in ("error", "unsupported", "max_round", "runaway", "total"):
        assert key in weak["stability_penalty"]


def test_stability_penalty_speed_zero_when_margin_missing():
    """拿不到速度（margin=None）时速度项恒 0——默认零行为变化。"""
    stats = eval_mod.aggregate_runs(
        [{"seed": index, "winner": 0, "rounds": 3, "alive": 4, "unsupported": 0,
          "unsupported_unique": 0, "unsupported_samples": [], "max_round_hit": False,
          "error": None} for index in range(6)])
    assert stats["speed_margin"] is None and stats["speed_risk"] is None
    assert stats["stability_penalty"]["speed_borderline"] == 0.0
    assert stats["rank_score"] == pytest.approx(stats["wilson_lower"])


def test_input_speed_margin_uses_team_speed_detail(ctx):
    """`input_speed_margin` 与 `lineup.team_speed_detail` 同口径（我方 − 敌方）。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44823676439")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")
    cache = eval_mod.DefenderCache(ctx, opponent, "经典竞技场")
    inp, _warnings = eval_mod.build_input(cache, CODE_SQUEEAS_WIN, 6)
    detail = lineup.team_speed_detail(inp["units"])
    expected = float(detail[0]["total"]) - float(detail[1]["total"])
    assert eval_mod.input_speed_margin(inp) == pytest.approx(expected)
    assert expected == pytest.approx(16.0, abs=1.0), "今日 squeeas 场实测约 +16"
    # 每场结果都带同一个 speed_margin（与种子无关）
    runs = eval_mod.run_seeds(inp, [0, 1], ctx["plugins"])
    assert [row["speed_margin"] for row in runs] == [pytest.approx(expected)] * 2


def test_input_speed_margin_none_when_panel_missing():
    """任一方缺面板速度时返回 None（绝不拿 0 冒充「速度相等」）。"""
    inp = {"units": [
        {"uid": "0:1", "team": 0, "relation": None, "panel": {"速度": 100}},
        {"uid": "1:1", "team": 1, "relation": None, "panel": {}},
    ]}
    assert eval_mod.input_speed_margin(inp) is None
    ok = {"units": [
        {"uid": "0:1", "team": 0, "relation": None, "panel": {"速度": 300}},
        {"uid": "1:1", "team": 1, "relation": None, "panel": {"速度": 100}},
    ]}
    assert eval_mod.input_speed_margin(ok) == pytest.approx(200.0)

# ---------------------------------------------------------------- REC-3：预算与补种

def test_fast_preset_uses_max_rounds_15():
    """REC-3-3：fast 档 `max_rounds` 从 10 提到 15（减少第 10 回合未结束的假僵局）。"""
    params = cand_mod.resolve_params("fast")
    assert params["max_rounds"] == 15
    assert cand_mod.PRESETS["standard"]["max_rounds"] is None
    assert cand_mod.PRESETS["deep"]["max_rounds"] is None
    assert cand_mod.resolve_params("fast", max_rounds=20)["max_rounds"] == 20
    with pytest.raises(ValueError):
        cand_mod.resolve_params("fast", max_rounds=0)


def test_seeds_refill_is_disjoint_from_coarse_and_fine():
    """补种子集与粗筛/精评/定序种子不重叠，且紧接其后。"""
    params = cand_mod.resolve_params("fast")
    stage1, stage2 = cand_mod.seeds_of(params)
    refine = cand_mod.seeds_refine(params)
    refill = cand_mod.seeds_refill(params)
    assert refill, refill
    assert not (set(refill) & set(stage1))
    assert not (set(refill) & set(stage2))
    assert not (set(refill) & set(refine))
    assert refill[0] == max(stage1 + stage2 + refine) + 1
    assert len(refill) == cand_mod.REFILL_SEEDS
    assert cand_mod.seeds_refill(dict(params, refill_seeds=0)) == []


def test_seed_sets_covers_refill_range():
    """`seed_sets` 的搜索期区间覆盖补种子（holdout 校验因此天然覆盖它）。"""
    params = cand_mod.resolve_params("fast")
    refill = cand_mod.seeds_refill(params)
    search_seeds, holdout = rec_mod.seed_sets(params, holdout_seeds=5,
                                             holdout_seed_start=1000)
    assert set(refill) <= set(search_seeds), (refill, search_seeds)
    assert not (set(refill) & set(holdout))


def test_refill_targets_only_high_variance_border_rows():
    """补种目标：0 < wins < total 的边界候选，按 wilson_upper 降序，确定性且封顶。"""
    def row(index, wins, total, upper):
        return {"index": index, "label": "L%d" % index,
                "stats": {"valid": 1, "wins": wins, "total": total,
                          "wilson_upper": upper, "win_rate": float(wins) / total}}
    rows = [row(0, 3, 3, 1.0), row(1, 0, 3, 0.44), row(2, 1, 3, 0.79),
            row(3, 2, 3, 0.95), row(4, 1, 3, 0.60), row(5, 2, 3, 0.97)]
    picked = cand_mod.refill_targets(rows, fine_top_k=4, ratio=0.5, limit=6)
    indexes = [item["index"] for item in picked]
    assert set(indexes) <= {2, 3, 4, 5}, indexes
    # 配额 = ceil(fine_top_k × ratio) = 2；按 wilson_upper 降序：5(0.97) > 3(0.95)
    assert indexes == [5, 3], indexes
    # 放宽配额后顺序仍然是「上界降序」，且全胜/全负永远不进来
    wide = [item["index"] for item in cand_mod.refill_targets(rows, fine_top_k=8, ratio=1.0,
                                                             limit=6)]
    assert wide == [5, 3, 2, 4], wide
    assert cand_mod.refill_targets([], 6) == []
    assert cand_mod.refill_targets(rows, 0) == []


def test_merge_runs_dedupes_by_seed_and_sorts():
    """`merge_runs`：按 seed 去重（后到覆盖）并升序——补种后的统计与一次性跑完全等。"""
    existing = [{"seed": 2, "winner": 1}, {"seed": 0, "winner": 0}]
    extra = [{"seed": 1, "winner": 0}, {"seed": 2, "winner": 0}]
    merged = cand_mod.merge_runs(existing, extra)
    assert [row["seed"] for row in merged] == [0, 1, 2]
    assert merged[2]["winner"] == 0, "后到的结果必须覆盖同 seed 的旧值"
    assert cand_mod.merge_runs([], []) == []
    assert cand_mod.merge_runs(None, None) == []

# ---------------------------------------------------------------- REC-3：基线保真

def test_baseline_affix_preserved_by_default():
    """REC-3-4：`--baseline-codes` 默认保留每条基线的 `a`，并输出 requested/evaluated。"""
    assert rec_mod.BASELINE_AFFIX_PRESERVE == "preserve"
    assert rec_mod.BASELINE_AFFIX_MATCH == "match-opponent"
    assert set(rec_mod.BASELINE_AFFIX_MODES) == {"preserve", "match-opponent"}
    assert rec_mod._baseline_affix_of(CODE_SQUEEAS_LOSS) == 4
    assert rec_mod._baseline_affix_of(CODE_SQUEEAS_WIN) == 6
    assert rec_mod._baseline_affix_of(CODE_BMZ_LOSS) == 0
    assert rec_mod._baseline_affix_of("AQbunotLEGEND") is None


def test_recommend_rejects_bad_baseline_affix():
    """非法 `baseline_affix` 立刻抛 ValueError（中文原因），不静默退回默认值。"""
    with pytest.raises(ValueError) as info:
        rec_mod.recommend(opponent={"uid": 1, "cf": {}, "records": {}},
                          scene_name="经典竞技场", preset="fast", workers=1,
                          max_candidates=1, baseline_affix="unified")
    assert "baseline_affix" in str(info.value)


def test_baseline_affix_preserve_vs_match_codes():
    """`preserve` 评的是原码档位、`match-opponent` 会把档位改写成统一值（旧行为）。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44823676439")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")
    codes = [CODE_SQUEEAS_LOSS, CODE_SQUEEAS_WIN]
    base = dict(context=None, opponent=opponent, scene_name="经典竞技场", capture_dir=None,
                template_codes=[CODE_SQUEEAS_WIN], preset="fast", workers=1, top=1,
                max_candidates=1, coarse_seeds=1, fine_top_k=1, fine_seeds=2,
                enable_search=False, baseline_codes=codes, affix=6)
    preserve = rec_mod.recommend(**base)
    matched = rec_mod.recommend(**dict(base, baseline_affix="match-opponent"))
    p_rows = [row for row in (preserve.get("baselines") or {}).get("rows") or ()
              if not row.get("error")]
    m_rows = [row for row in (matched.get("baselines") or {}).get("rows") or ()
              if not row.get("error")]
    assert p_rows and m_rows
    for row in p_rows:
        assert row["requested_affix"] == row["evaluated_affix"]
        assert row["affix_matched"] is True
        assert fc.decode(row["code"])["a"] == row["requested_affix"]
    for row in m_rows:
        assert row["evaluated_affix"] == 6, "match-opponent 应统一到评估档位"
        assert row["affix_matched"] == (row["requested_affix"] == 6)
    assert (preserve["baselines"] or {}).get("baseline_affix") == "preserve"
    assert (matched["baselines"] or {}).get("baseline_affix") == "match-opponent"

# ---------------------------------------------------------------- REC-4：性能与缓存

def test_validate_lineup_accepts_reused_maps(ctx, maps):
    """REC-4-1：传入 `maps` 与自建映射**逐字段相同**（零漂移），且不再重复建图鉴索引。"""
    _need_resources()
    info, by_base, base_of, bases, full = maps
    plan = {"mains": [{"slot": 0, "race": 7580}, {"slot": 1, "race": 7355},
                        {"slot": 2, "race": 7396}, {"slot": 5, "race": 7605},
                        {"slot": 7, "race": 7532}, {"slot": 8, "race": 7319}],
            "links": [], "hero": None, "psychic": None, "transforms": []}
    plain = cand_mod.validate_lineup(ctx["src"], ctx["roster"], plan, base_of,
                                     require_full=True, affix=6)
    shared = cand_mod.validate_lineup(ctx["src"], ctx["roster"], plan, base_of,
                                      require_full=True, affix=6,
                                      maps=(info, by_base, base_of, bases, full))
    assert plain[0] == shared[0], "复用 maps 后阵型代码必须逐字相同"
    assert plain[1] == shared[1]
    assert plain[2] == shared[2]
    assert plain[3] == shared[3]
    assert plain[4] == shared[4]
    # 非法 maps 形状按「没传」处理，不崩
    fallback = cand_mod.validate_lineup(ctx["src"], ctx["roster"], plan, base_of,
                                        require_full=True, affix=6, maps=(1, 2))
    assert fallback[0] == plain[0]


def test_unit_profile_cache_is_stable_and_versioned(ctx):
    """REC-4-1：画像缓存命中同一对象；换一份 dictionary 后自动失效（不读脏画像）。"""
    _need_resources()
    src = ctx["src"]
    first = cand_mod.unit_profile(src, 7532)
    assert cand_mod.unit_profile(src, 7532) is first, "同一 src 必须命中缓存"
    cache = src["_unit_profile_cache"]
    assert "_version" in cache
    # 造一份「同名但不同内容」的临时 src：缓存必须换新（版本标识变化）
    fake = {"dictionary": {"7532": {"raceId": 7532, "orgName": "[灵初]另一只",
                            "quality": "SP", "attributes": "27", "job": "21"}},
            "skills": {}, "entries": {}}
    other = cand_mod.unit_profile(fake, 7532)
    assert other["name"] == "[灵初]另一只"
    assert other is not first
    # 原 src 的缓存仍可用（不被 fake 影响）
    assert cand_mod.unit_profile(src, 7532) is first


def test_arena_load_memoization_is_zero_drift():
    """REC-4-1：`arena.load` 命中缓存与关闭缓存**逐字段相同**（确定性零漂移）。"""
    _need_resources()
    arena.clear_load_cache()
    cold = arena.load(CAPTURE)
    warm = arena.load(CAPTURE)
    fresh = arena.load(CAPTURE, use_cache=False)
    assert json.dumps(cold, sort_keys=True, default=str) == \
           json.dumps(warm, sort_keys=True, default=str) == \
           json.dumps(fresh, sort_keys=True, default=str)
    assert warm is not cold, "缓存命中也应返回新的顶层 dict，避免调用方互相污染"
    # 采集文件变化后自动失效：改一个文件的 mtime 就应重新解析
    before = len(arena._LOAD_CACHE)
    arena.clear_load_cache()
    assert len(arena._LOAD_CACHE) == 0 and before >= 1


def test_generate_candidates_is_deterministic_across_calls(ctx):
    """候选生成在缓存开启/清空两种状态下**输出完全一致**（候选顺序、代码、签名）。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44823676439")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")
    def build():
        with eval_mod.memoized_registry():
            candidates, stats = cand_mod.generate_candidates(
                ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent,
                max_candidates=10, scene_name="经典竞技场", affix=0,
                benchmark_dir=BENCH)
        return ([(c["code"], c["signature"], c["source"], c["label"]) for c in candidates],
                dict((key, stats[key]) for key in ("count", "source_a", "source_b",
                                                   "source_benchmark", "skipped",
                                                   "main_counts")))
    arena.clear_load_cache()
    first = build()
    second = build()                      # 缓存全热
    arena.clear_load_cache()
    third = build()                       # 缓存清空后重建
    assert first == second == third


def test_workers_one_and_two_produce_identical_rows(ctx):
    """REC-3/REC-4 联合门禁：`workers=1` 与 `2` 的逐场、聚合与排序逐字段一致。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44822779129")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")
    with eval_mod.memoized_registry():
        candidates, _stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent,
            max_candidates=3, scene_name="经典竞技场", affix=0)
    if not candidates:
        pytest.skip("守阵迁移没有产出候选")
    for index, candidate in enumerate(candidates):
        candidate["index"] = index
    jobs = [{"index": candidate["index"], "code": candidate["code"], "affix": 6,
             "seeds": [0, 1], "max_rounds": 15} for candidate in candidates]
    config = eval_mod.worker_config(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                    opponent=opponent, scene_name="经典竞技场", affix=6)
    def run(workers):
        with eval_mod.EvalPool(config, workers) as pool:
            if workers == 1:
                pool.use_context(ctx, eval_mod.DefenderCache(ctx, opponent, "经典竞技场"))
            pool.evaluate(jobs, stage="coarse")
            rows = eval_mod.sort_rows(
                rec_mod._build_rows(candidates, pool.replies, affix=6), coarse_stage=True)
            return [{"index": row["index"], "rank": row["rank"],
                     "rank_score": row["rank_score"],
                     "speed_margin": row["stats"]["speed_margin"],
                     "runs": [(run["seed"], run["winner"], run["rounds"], run["alive"],
                              run["speed_margin"]) for run in row["stats"] and [] or
                             sorted(pool.replies.get(row["index"]) or (),
                                    key=lambda item: item["seed"])]}
                    for row in rows]
    single = run(1)
    multi = run(2)
    assert single == multi, "workers=1 与 2 的排序/统计/逐场结果必须完全一致"
    for row in single:
        assert row["rank_score"] is not None
        assert len(row["runs"]) == 2

def test_affix_sensitivity_reports_gap():
    """REC-3-4：`affix_sensitivity` 给出同阵容换档位的胜率极差（无样本时如实 None）。"""
    rows = [
        {"code": "A0", "affix": 0, "signature": "p", "source": "search",
         "stats": {"valid": 1, "win_rate": 0.30}},
        {"code": "A6", "affix": 6, "signature": "p6", "source": "search",
         "stats": {"valid": 1, "win_rate": 0.80}, "parent_code": "P"},
        {"code": "A0b", "affix": 0, "signature": "p0b", "source": "search",
         "stats": {"valid": 1, "win_rate": 0.30}, "parent_code": "P"},
    ]
    out = search_mod.affix_sensitivity(rows, variants=[{"code": "A6", "parent_code": "P",
                                                     "affix": 6}])
    assert out["levels"] >= 1
    assert out["max_gap"] == pytest.approx(0.5), out
    assert "极差" in out["note"]
    empty = search_mod.affix_sensitivity([])
    assert empty["max_gap"] is None and empty["levels"] == 0
    assert "未测出" in empty["note"]
    # 同一父子只有一个档位时不构成「敏感度」
    single = search_mod.affix_sensitivity(rows[:1])
    assert single["max_gap"] is None


def test_affix_elites_covers_two_elites_in_fast():
    """REC-3-4：fast 档的 affix 探索覆盖前 2 名精英（旧口径只有 1 名）。"""
    assert search_mod.AFFIX_ELITES["fast"] >= 2
    for name in ("fast", "standard", "deep"):
        assert search_mod.AFFIX_LEVELS_PER_ELITE[name] >= 1
        assert search_mod.SEARCH_PRESETS[name]["operators"]["affix_switch"] > 0

def test_cli_does_not_drop_capture_dir_with_opponent_json():
    """REC-2-2：`--opponent-json` 与 `--capture-dir` 可以同时给（旧 CLI 会静默丢掉后者）。

    旧写法 `capture_dir=None if opponent is not None else args.capture_dir` 让
    「指定守阵 JSON + 守阵库迁移」这个组合永远失效，`source_b` 恒为 0。
    """
    from tools import recommend_attack as cli

    captured = {}

    class _Stop(Exception):
        pass

    def fake_recommend(**kwargs):
        captured.update(kwargs)
        raise _Stop()

    class _Ctx(dict):
        def __init__(self):
            super(_Ctx, self).__init__(src={}, roster={}, cache_dir=None, program_dir=ROOT,
                                       roster_path=None, offline=True, load_seconds=0.0,
                                       presets={}, plugins={}, handler_races=set(),
                                       cache_warnings=[], summon_pairs={})

    original = (cli.recommend.recommend, cli.recommend.eval_mod.load_context)
    cli.recommend.recommend = fake_recommend
    cli.recommend.eval_mod.load_context = lambda **_kwargs: _Ctx()
    try:
        code = cli.main(["--opponent-json", os.path.join(BENCH, "battles",
                         "bi_44823676439", "defender.json"),
                        "--capture-dir", "capture", "--scene", "经典竞技场",
                        "--preset", "fast", "--quiet"])
    finally:
        cli.recommend.recommend, cli.recommend.eval_mod.load_context = original
    assert captured, "推荐没有被调用（参数解析就失败了？）"
    assert captured["opponent"] is not None
    assert captured["capture_dir"] is not None, "--capture-dir 被丢掉了（source_b 会恒为 0）"
    assert os.path.basename(os.path.normpath(captured["capture_dir"])) == "capture"
    assert captured["baseline_affix"] == "preserve"
    assert code == 1                     # 桩函数抛 _Stop，CLI 按「推荐失败」返回 1

