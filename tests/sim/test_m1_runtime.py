# -*- coding: utf-8 -*-
"""M1（F1-F10）运行时测试：翻译后的插件由 Engine / 命令入口真实执行（合成数据 + 离线缓存）。"""
import json
from types import SimpleNamespace

import pytest

import battle_sim_main as app
from aoqi_sim import carry_runtime
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.mods import CAPS, enhanced_destroy_reduction, status_mods
from aoqi_sim.plugins import load_plugin
from aoqi_sim.skills import parse_skill
from aoqi_sim.status import Status, StatusBook
from tests.sim.simbuild import make_input, make_unit


def _engine(*units, registry=None):
    return Engine(make_input(list(units)), registry or {}, handlers={}, scene_handlers={})


def _translated(clause, source, plugin_id, owner):
    plugin, leftovers = translate_partial(clause, source, plugin_id)
    assert plugin is not None and leftovers == []
    plugin = dict(plugin)
    plugin["id"] = plugin_id
    load_plugin(plugin)
    owner.setdefault("plugins", []).append({"id": plugin_id, "plugin": plugin})
    return plugin


class _FixedRng(object):
    """固定随机数：0.0 必成功、0.9 必失败（概率上限 100%/30% 等）。"""

    def __init__(self, value):
        self.value = value

    def random(self):
        return self.value

    def sample(self, pool, count):
        return list(pool)[:count]


# ---- F1：菲娜娜 6686 合计倍率按实际段数平分 ----

def test_f1_engine_divides_total_by_actual_segments():
    owner = make_unit(0, 1, 0, hp=1000000, pa=1000)
    enemy_a = make_unit(1, 2, 0, hp=1000000)
    enemy_b = make_unit(1, 3, 3, hp=1000000)
    engine = _engine(owner, enemy_a, enemy_b)
    engine.begin()
    skill = dict(parse_skill("攻击各横排最靠前的敌人，合计造成900%攻击伤害")["attack"],
                 id=206686)
    judgments = [{"critical": False, "block": False, "dodge": False}] * 2
    engine.execute(engine.units["0:1"], "ultimate", skill, targets=["1:2", "1:3"],
                   judgments=judgments)
    assert engine.current_action_multiplier == pytest.approx(4.5)   # 2 段分 900%


def test_f1_engine_single_segment_takes_full_total():
    owner = make_unit(0, 1, 0, hp=1000000, pa=1000)
    engine = _engine(owner, make_unit(1, 2, 0, hp=1000000))
    engine.begin()
    skill = dict(parse_skill("攻击各横排最靠前的敌人，合计造成900%攻击伤害")["attack"],
                 id=206686)
    engine.execute(engine.units["0:1"], "ultimate", skill, targets=["1:2"],
                   judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.current_action_multiplier == pytest.approx(9.0)


# ---- F2：龙尊通灵技两种原文都真实执行 ----

def _almighty_owner(psychic_text):
    owner = make_unit(0, 1, 0, hp=1000000, tags=["龙尊"])
    owner["almighty"] = {"hero": "基础效果：己阵精灵增加生命50000点",
                         "summon": carry_runtime.SUMMON_TEXT,
                         "psychic": psychic_text, "form": 7581}
    owner["form_skills"] = {"normal": {"id": 107581, "multiplier": 3, "count": 3},
                            "ultimate": {"id": 207581, "multiplier": 3, "count": 3}}
    owner["summon"] = make_unit(0, 2, 8, hp=500000)
    return owner


@pytest.mark.parametrize("psychic_index", [0, 1])
def test_f2_dragon_psychic_runs_for_new_and_legacy_text(psychic_index):
    owner = _almighty_owner(carry_runtime.PSYCHIC_TEXTS[psychic_index])
    engine = _engine(owner, make_unit(1, 9, 0, hp=10**9))
    engine.begin()
    assert not any("龙尊通灵技" in item["message"] for item in engine.unsupported_list)
    child = next(u for u in engine.units.values()
                 if (u.spec.get("relation") or {}).get("kind") == "天觉契约")
    child.hp = 1
    engine.begin_round(2)
    assert engine.statuses.has("0:1", "龙形态")
    # 恢复其100%基础生命值上限：按天觉面板生命（不含超级英雄生命定值）
    assert child.alive and child.hp == 1 + engine.known_base_hp(child.uid)
    assert engine.statuses.has("0:1", "抢占先机")


# ---- F3：coverage --offline-cache ----

def test_f3_coverage_sources_offline_uses_offline_fetch(monkeypatch):
    calls = {}

    def offline(cache, keys=None, start=None, **kwargs):
        calls.update(cache=cache, keys=keys, start=start)
        return SimpleNamespace(files={})

    monkeypatch.setattr(app, "offline_fetch", offline)
    monkeypatch.setattr(app, "fetch_all", lambda *a, **k: pytest.fail("离线模式不许联网"))
    monkeypatch.setattr(app, "load_sources", lambda files: {"dictionary": {}})
    extra = app._coverage_sources("合成缓存", offline_cache=True, start="start.xml")
    assert calls == {"cache": "合成缓存", "keys": app.KEYS, "start": "start.xml"}
    assert extra["group_of"] == {}


def test_f3_coverage_sources_default_keeps_fetch_all(monkeypatch):
    seen = []

    def fetch(downloader, keys=None):
        seen.append(keys)
        return SimpleNamespace(files={})

    monkeypatch.setattr(app, "Downloader", lambda cache: "下载器")
    monkeypatch.setattr(app, "fetch_all", fetch)
    monkeypatch.setattr(app, "offline_fetch", lambda *a, **k: pytest.fail("默认路径不读离线缓存"))
    monkeypatch.setattr(app, "load_sources", lambda files: {"dictionary": {}})
    app._coverage_sources("合成缓存")
    assert seen == [app.KEYS]


def test_f3_cmd_coverage_lingchu_offline_passes_cache_flags(monkeypatch, tmp_path):
    captured = {}

    def coverage_sources(cache, offline_cache=False, start=None):
        captured.update(cache=cache, offline_cache=offline_cache, start=start)
        return {"group_of": {}, "almighty": None, "sources": None}

    monkeypatch.setattr(app, "_coverage_sources", coverage_sources)
    monkeypatch.setattr(app, "load_dir", lambda path: {})
    lingchu = tmp_path / "lingchu.json"
    lingchu.write_text(json.dumps({"spirits": [
        {"race_id": 1, "name": "合成", "quality": "S", "skills": [
            {"category": "普通技", "desc": "攻击1位精灵，造成100%攻击伤害"}]}]},
        ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "status"
    assert app.main(["coverage", "--lingchu", str(lingchu), "--offline-cache",
                     "--start", "start.xml", "--cache", str(tmp_path / "cache"),
                     "--plugins", str(tmp_path / "plugins"), "--out", str(out)]) == 0
    assert captured == {"cache": str(tmp_path / "cache"), "offline_cache": True,
                        "start": "start.xml"}
    assert (out / "lingchu-status.json").exists()


def test_f3_cmd_coverage_progression_offline_reads_cache(monkeypatch, tmp_path):
    calls = []

    def offline(cache, keys=None, start=None, **kwargs):
        calls.append((cache, keys, start))
        return SimpleNamespace(files={})

    monkeypatch.setattr(app, "offline_fetch", offline)
    monkeypatch.setattr(app, "fetch_all", lambda *a, **k: pytest.fail("离线模式不许联网"))
    monkeypatch.setattr(app, "load_sources", lambda files: {"cfg": "合成配置"})
    monkeypatch.setattr(app, "load_dir", lambda path: {})
    monkeypatch.setattr(app, "catalog", lambda cfg, plugins: [])
    monkeypatch.setattr(app, "progression_summary", lambda items: {"total": 0})
    monkeypatch.setattr(app, "progression_summary_text", lambda items: "养成条目清单：0 条\n")
    out = tmp_path / "prog"
    assert app.main(["coverage", "--progression", "--offline-cache", "--start", "start.xml",
                     "--cache", str(tmp_path / "cache"), "--plugins", str(tmp_path / "plugins"),
                     "--out", str(out)]) == 0
    assert calls == [(str(tmp_path / "cache"), app.KEYS, "start.xml")]
    assert (out / "progression-status.json").exists()


# ---- F7：前6个己阵完整回合的灵盾 + 满血额外[固伤提升] ----

def test_f7_pre_team_turns_runtime_and_hp_full_extra():
    owner = make_unit(0, 1, 0, hp=1000)
    _translated("前6个己阵完整回合结束后，获得自身25%基础生命值上限的灵盾值，"
                "若自身满血，则额外获得[固伤提升·1250]（持续1次完整出手）",
                "legend", "m1.f7", owner)
    engine = _engine(owner, make_unit(1, 2, 0))
    engine.begin()
    for _ in range(6):
        engine.end_turn(0)
    assert engine.units["0:1"].shield == 1500          # 6 × 25% × 面板生命 1000
    assert engine.counter("0:1", "应未触发") == 0
    assert len(engine.statuses.get_all("0:1", "固伤提升")) == 6   # 满血每回合各发一份
    engine.units["0:1"].hp = 900                       # 第 7 个完整回合：超出前 6 个 + 不满血
    engine.end_turn(0)
    assert engine.units["0:1"].shield == 1500
    assert len(engine.statuses.get_all("0:1", "固伤提升")) == 6


# ---- F8：夏因 6561 契约治疗 / 存活计数 / 回气储备 ----

F8_CLAUSE = ("若携带契约精灵，则在每4个己阵完整回合结束后，"
             "令自身与自身的契约精灵中生命比例较低的1位（包含死亡精灵）恢复自身30%基础生命值上限的生命值"
             "（可触发5次），且自身每累计存活6个己阵完整回合，令自身的契约精灵获得1次[回气储备]（可触发2次）")


def _f8_engine(contract_alive=True):
    owner = make_unit(0, 1, 0, hp=10000)
    contract = make_unit(0, 2, 3, hp=1000, relation={"kind": "契约", "owner": "0:1"})
    _translated(F8_CLAUSE, "legend", "m1.f8", owner)
    engine = _engine(owner, contract, make_unit(1, 3, 0))
    engine.begin()
    if not contract_alive:
        engine.units["0:2"].alive = False
        engine.units["0:2"].hp = 0
    return engine


def test_f8_heals_every_four_own_turns_and_counts_alive_turns():
    engine = _f8_engine()
    for _ in range(3):
        engine.end_turn(0)
    assert engine.counter("0:1", "存活完整回合") == 3
    assert engine.units["0:2"].hp == 1000                 # 不是每回合治疗
    engine.units["0:2"].hp = 500                          # 契约精灵生命比例更低
    engine.end_turn(0)
    assert engine.counter("0:1", "存活完整回合") == 4
    assert engine.units["0:2"].hp == 800                  # +30% × 契约精灵面板生命 1000
    engine.end_turn(0)
    engine.end_turn(0)
    assert engine.counter("0:1", "存活完整回合") == 6
    assert engine.statuses.has("0:2", "回气储备")         # 第 6 个存活完整回合：第 1 次
    for _ in range(6):
        engine.end_turn(0)
    assert engine.counter("0:1", "存活完整回合") == 12
    assert engine.statuses.get("0:2", "回气储备").charges == 2   # 第 12 个：第 2 次


def test_f8_revives_dead_contract_with_dead_contract_condition():
    engine = _f8_engine(contract_alive=False)
    # 死亡契约仍算「携带契约精灵」：第 4 个己阵完整回合结束时复活并治疗
    for _ in range(4):
        engine.end_turn(0)
    contract = engine.units["0:2"]
    assert contract.alive and contract.hp == 300          # 30% × 契约精灵面板生命 1000


def test_f8_dead_owner_does_not_count_alive_turns():
    engine = _f8_engine()
    engine.units["0:1"].alive = False
    engine.units["0:1"].hp = 0
    engine.end_turn(0)
    assert engine.counter("0:1", "存活完整回合") == 0


# ---- F9：果宝战神 7690 同纵列治疗按施放者基础生命 ----

def test_f9_column_heal_uses_caster_base_hp():
    clause = "出手后，令己阵同纵列精灵中生命值最低的2位恢复自身50%基础生命值上限的生命值（可触发3次）"
    owner = make_unit(0, 1, 0, hp=2000, pa=600, ma=100, ultimate=2.0)
    owner.update({"race_id": 7690, "base_race_id": 7690})
    owner["skills"]["ultimate"]["id"] = 207690
    owner["skills"]["ultimate"]["clauses"] = [clause]
    result = assemble_unit(owner, "", set(), ())
    assert result["clauses"] == []
    ally = make_unit(0, 2, 1, hp=3000)
    engine = _engine(owner, ally, make_unit(1, 3, 0))
    engine.halt_on_end = False
    engine.begin()
    assert engine.units["0:2"].hp == 3000
    engine.units["0:2"].hp = 100
    engine.execute(engine.units["0:1"], "ultimate", engine.units["0:1"].spec["skills"]["ultimate"],
                   targets=["1:3"],
                   judgments=[{"critical": False, "block": False, "dodge": False}])
    # 治疗量 = 施放者面板生命 2000 的 50%：100 + 1000（若按被治疗者 3000 会是 100 + 1500）
    assert engine.units["0:2"].hp == 1100


# ---- F10.1：6761 新文本共用单次 220 点强化之力 ----

NEW_6761 = ("进入战斗时，令自身获得自身200%基础生命值上限的灵盾值，"
            "令自身同横排使用的精灵中双防最大值最低的其他1位精灵获得自身100%基础生命值上限的灵盾值，"
            "防暴率提升200%（持续1个大回合），[伤害提升·40%]（需消耗目标220点[强化之力]，否则失效）")


def _atlas_engine(power):
    owner = make_unit(0, 1, 0, hp=1000, pd=100, md=100)
    protected = make_unit(0, 2, 3, hp=1000, pd=10, md=10)
    other = make_unit(0, 3, 6, hp=1000, pd=500, md=500)
    protected["panel"]["强化之力"] = power
    _translated(NEW_6761, "legend", "m1.f10", owner)
    engine = _engine(owner, protected, other, make_unit(1, 4, 0))
    engine.begin()
    return engine


def test_f10_1_atlas_single_220_covers_all_three_effects():
    engine = _atlas_engine(220)
    assert engine.units["0:1"].shield == 2000              # 自身 200% 面板生命
    assert engine.units["0:2"].shield == 1000              # 施放者 100% 面板生命
    assert engine.powers[("0:2", "强化之力")] == 0          # 三项共用一次 220
    anti = engine.statuses.get("0:2", "防暴率提升")
    assert anti is not None and anti.params == {"value": 2.0}
    assert anti.duration == {"unit": "大回合", "left": 1}
    damage = engine.statuses.get("0:2", "伤害提升")
    assert damage is not None and damage.params == {"value": 0.4}
    assert not engine.statuses.has("0:3", "伤害提升")       # 双防更高的队友没被选中


def test_f10_1_atlas_insufficient_power_grants_nothing():
    engine = _atlas_engine(219)
    assert engine.units["0:2"].shield == 0
    assert engine.powers[("0:2", "强化之力")] == 219
    assert not engine.statuses.has("0:2", "防暴率提升")
    assert not engine.statuses.has("0:2", "伤害提升")


# ---- F10.2：7210 敌阵同横排全体 ----

def test_f10_2_enemy_same_row_whole_runtime():
    owner = make_unit(0, 1, 0)
    same_row_a = make_unit(1, 2, 0)
    same_row_b = make_unit(1, 3, 3)
    other_row = make_unit(1, 4, 1)
    _translated("进入战斗时，令敌阵同横排所有精灵获得2次[幻奏迷心]", "legend", "m1.f102", owner)
    engine = _engine(owner, same_row_a, same_row_b, other_row)
    engine.begin()
    for uid in ("1:2", "1:3"):
        status = engine.statuses.get(uid, "幻奏迷心")
        assert status is not None and status.charges == 2
    assert not engine.statuses.has("1:4", "幻奏迷心")


# ---- F10.3：7261 格挡之力条件 ----

def test_f10_3_block_power_gate_runtime():
    owner = make_unit(0, 1, 0)
    _translated("出手前，若自身拥有的[格挡之力]大于等于400点，则获得[瞬杀]（持续1次攻击）",
                "ultimate", "m1.f103", owner)
    engine = _engine(owner, make_unit(1, 2, 0))
    engine.begin()
    engine.add_counter("0:1", "格挡之力", 400, "测试")
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:1"])
    assert engine.statuses.has("0:1", "瞬杀")
    engine.remove_status("0:1", "瞬杀", "测试")
    engine.unit_counters[("0:1", "格挡之力")] = 399
    engine.fire("出手前", actor=engine.units["0:1"])
    assert not engine.statuses.has("0:1", "瞬杀")


# ---- F10.4：7698 可叠加回合数 ----

def test_f10_4_baomeng_duration_stacks_at_runtime():
    owner = make_unit(0, 1, 0, hp=1000)
    owner["skills"]["ultimate"] = {"id": 207698, "multiplier": 2.0, "count": 1}
    _translated("出手后，恢复自身60%基础生命值上限的生命值，"
                "并获得[爆浆魔能]（持续3个己阵完整回合，可叠加回合数；上述所有效果可触发3次）",
                "ultimate", "m1.f104", owner)
    engine = _engine(owner, make_unit(1, 2, 0, hp=10**6))
    engine.begin()
    engine.units["0:1"].hp = 500
    for _ in range(2):
        engine.current_kind = "ultimate"
        engine.fire("出手结算后", actor=engine.units["0:1"])
    assert engine.units["0:1"].hp == 1000                   # 两次各回 60% × 面板生命 1000（封顶）
    status = engine.statuses.get("0:1", "爆浆魔能")
    assert status is not None and status.duration == {"unit": "完整回合", "left": 6}


# ---- F10.5：7700 纵列条件 / 概率 / 成功额度 / 击杀强化 ----

def test_f10_5_slot_column_branches_runtime():
    left_col = make_unit(0, 1, 1)                           # 第 1 纵列（格子 0/1/2）
    other_col = make_unit(0, 2, 3)                          # 第 2 纵列
    _translated("出手前，若自身在第1纵列，则获得[无视格挡]（持续1次完整出手），"
                "否则获得[广域打击·1]（持续1次出手）", "ultimate", "m1.f105a", left_col)
    _translated("出手前，若自身在第1纵列，则获得[无视格挡]（持续1次完整出手），"
                "否则获得[广域打击·1]（持续1次出手）", "ultimate", "m1.f105b", other_col)
    engine_a = _engine(left_col, make_unit(1, 3, 0))
    engine_a.begin()
    engine_a.current_kind = "ultimate"
    engine_a.fire("出手前", actor=engine_a.units["0:1"])
    assert engine_a.statuses.has("0:1", "无视格挡")
    assert not engine_a.statuses.has("0:1", "广域打击")

    engine_b = _engine(other_col, make_unit(1, 4, 0))
    engine_b.begin()
    engine_b.current_kind = "ultimate"
    engine_b.fire("出手前", actor=engine_b.units["0:2"])
    assert engine_b.statuses.has("0:2", "广域打击")
    assert not engine_b.statuses.has("0:2", "无视格挡")


def test_f10_5_probability_respects_success_only_quota():
    owner = make_unit(0, 1, 0)
    plugin = load_plugin({"id": "m1.quota", "name": "成功额度", "status": "待验证",
                          "triggers": [{"when": "受击后", "if": {"actor.is_owner": True},
                                        "target": "目标", "limit": {"per_round": 2, "success": True},
                                        "do": [{"effect": "概率执行", "chance": 0.5, "effects": [
                                            {"effect": "改计数", "name": "成功次数", "value": 1}]}]}]})
    owner["plugins"].append({"id": "m1.quota", "plugin": plugin})
    engine = _engine(owner, make_unit(1, 2, 0))
    engine.begin()
    engine.judge.rng = _FixedRng(0.9)          # 概率失败
    for _ in range(5):
        engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert engine.counter("1:2", "成功次数") == 0    # 失败不消耗额度也不计数
    engine.judge.rng = _FixedRng(0.1)          # 概率成功
    for _ in range(5):
        engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert engine.counter("1:2", "成功次数") == 2    # 每个大回合最多成功 2 次


def test_f10_5_probability_end_to_end_and_kill_boost():
    owner = make_unit(0, 1, 0)
    _translated("攻击后，有30%概率令目标获得1次[光影轮回之门]"
                "（若击杀目标，则强化至100%；每个大回合可成功触发2次）",
                "legend", "m1.f105p", owner)
    engine = _engine(owner, make_unit(1, 2, 0))
    engine.begin()
    engine.judge.rng = _FixedRng(0.9)
    engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert not engine.statuses.has("1:2", "光影轮回之门")
    engine.judge.rng = _FixedRng(0.1)
    engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert engine.statuses.has("1:2", "光影轮回之门")


def test_f10_5_kill_boost_upgrades_chance_to_100_percent():
    """积木层：[概率执行].chance_if 在 target.alive 为 false 时把 30% 换成 100%。"""
    from aoqi_sim.effects import apply_effect
    owner = make_unit(0, 1, 0)
    dead = make_unit(1, 2, 0)
    engine = _engine(owner, dead)
    engine.begin()
    engine.units["1:2"].alive = False
    engine.units["1:2"].hp = 0
    engine.judge.rng = _FixedRng(0.9)          # 基础 30% 会失败
    effect = {"effect": "概率执行", "chance": 0.3,
              "chance_if": {"if": {"target.alive": False}, "chance": 1.0},
              "effects": [{"effect": "加状态", "name": "光影轮回之门", "tags": ["灵初", "正面"],
                           "charges": 1}]}
    ctx = {"team": 0, "owner": engine.units["0:1"], "target": engine.units["1:2"],
           "statuses": engine.statuses, "units": engine.units, "engine": engine,
           "round": engine.round, "kind": None}
    apply_effect(engine, effect, ["1:2"], ctx, "测试")
    assert engine.statuses.has("1:2", "光影轮回之门")     # 击杀目标 → 100% 命中
    engine.remove_status("1:2", "光影轮回之门", "测试")
    engine.units["1:2"].alive = True
    engine.units["1:2"].hp = 1000
    apply_effect(engine, effect, ["1:2"], ctx, "测试")
    assert not engine.statuses.has("1:2", "光影轮回之门")  # 目标存活 → 30% 失败


def test_f10_5_kill_boost_reaches_killed_target_through_execute():
    """真实 927700：这一击打死目标后，「受击后」仍要把[光影轮回之门]发给刚阵亡的目标。

    引擎的选择器默认过滤死亡单位（受击后不在「击杀/首次死亡」的 allow_dead 里），
    这里锁定 Engine.fire 对「击杀强化概率」触发器的放行，并顺带验证成功额度只计 1 次。
    """
    owner = make_unit(0, 1, 0, hp=10 ** 7, pa=10 ** 6)
    enemy = make_unit(1, 2, 0, hp=10)
    _translated("攻击后，有30%概率令目标获得1次[光影轮回之门]"
                "（若击杀目标，则强化至100%；每个大回合可成功触发2次）", "legend", "m1.f105k", owner)
    engine = _engine(owner, enemy)
    engine.halt_on_end = False
    engine.begin()
    engine.judge.rng = _FixedRng(0.9)          # 存活目标：30% 会失败；击杀分支强化为 100%
    engine.execute(engine.units["0:1"], "normal", {"id": 107700, "count": 1, "multiplier": 2.0},
                   targets=["1:2"])
    assert not engine.units["1:2"].alive, "这一击应当击杀目标"
    assert engine.statuses.has("1:2", "光影轮回之门")
    gains = [event for event in engine.log if event.get("type") == "状态"
             and event.get("name") == "光影轮回之门" and event.get("unit") == "1:2"]
    assert len(gains) == 1
    # 同一大回合还剩 1 次成功额度：再触发一次成功、第三次被额度挡住
    engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:2"])
    engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:2"])
    gains = [event for event in engine.log if event.get("type") == "状态"
             and event.get("name") == "光影轮回之门" and event.get("unit") == "1:2"]
    assert len(gains) == 2


def test_f10_5_kill_boost_quota_counts_only_successes_through_fire():
    """真实 927700：「每个大回合可成功触发2次」只在成功时消耗，跨大回合重置。"""
    owner = make_unit(0, 1, 0)
    enemy = make_unit(1, 2, 0)
    _translated("攻击后，有30%概率令目标获得1次[光影轮回之门]"
                "（若击杀目标，则强化至100%；每个大回合可成功触发2次）", "legend", "m1.f105q", owner)
    engine = _engine(owner, enemy)
    engine.begin()
    engine.judge.rng = _FixedRng(0.9)          # 存活目标 30% 失败；被击杀后强化 100% 必成功

    def fired():
        engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:2"])

    def gains():
        return [event for event in engine.log if event.get("type") == "状态"
                and event.get("name") == "光影轮回之门" and event.get("unit") == "1:2"]

    fired()                                     # 目标存活：概率失败，不获得、不消耗额度
    assert not engine.statuses.has("1:2", "光影轮回之门")
    assert gains() == []
    engine.units["1:2"].alive = False
    engine.units["1:2"].hp = 0
    for _ in range(3):
        fired()                                 # 击杀分支：前两次成功，第三次额度用完
    assert len(gains()) == 2
    assert engine.statuses.has("1:2", "光影轮回之门")
    engine.begin_round(2)                       # 新大回合：成功额度重置
    fired()
    assert len(gains()) == 3


# ---- F10.6：M1 Iteration 1 缺陷修复 ----
# 缺陷 1：[防暴率提升]/[受伤减少] 补进 status.VALUE_KEYED（按「名称 + 数值」各存一份），并让
#         stack_duration 不被 VALUE_KEYED 的「限时各存一份」分支提前截走。
# 缺陷 2：[受伤降低] 与 [受伤减少] 共用 60% 上限（原来各截一次会叠到 1.2 / 0.9）。

# 7698 天命第 3 条原文（output/lingchu.json）：受击前获得 60% 受伤减少与 60% 防暴率提升，持续 4 次受击
NEW_7698 = "受到攻击前，获得[受伤减少·60%]与防暴率提升60%（持续4次受击；每个大回合仅触发1次）"


def test_f10_6_value_keyed_registers_anti_crit_and_taken_reduction():
    from aoqi_sim.status import VALUE_KEYED
    assert "防暴率提升" in VALUE_KEYED and "受伤减少" in VALUE_KEYED
    # 原有条目一个不少（改动只增不减）
    assert {"伤害提升", "受伤降低", "受伤提升", "伤害降低", "暴伤提升", "固伤提升", "固伤降低",
            "全伤提升", "闪避率提升", "暴击蓄力"} <= VALUE_KEYED


def _atlas_7698_engine():
    """6761（slot 0）天命 + 7698（slot 3、同横排、双防最低、220 点强化之力）+ 150% 暴击的敌人。"""
    atlas = make_unit(0, 1, 0, hp=1000, pd=100, md=100)
    _translated(NEW_6761, "legend", "m1.f106.atlas", atlas)
    dragon = make_unit(0, 2, 3, hp=1000, pd=10, md=10)      # slot 3 → slot % 3 == 0，与 6761 同横排
    dragon["panel"]["强化之力"] = 220
    _translated(NEW_7698, "legend", "m1.f106.7698", dragon)
    attacker = make_unit(1, 9, 0, hp=10 ** 7, pa=1000)
    attacker["panel"]["暴击率"] = 1.5                        # 150% 暴击率
    engine = _engine(atlas, dragon, attacker)
    engine.halt_on_end = False
    engine.begin()
    engine.judge.rng = _FixedRng(0.50)                      # 50% 以下的暴击率都要判「不出暴击」
    return engine


def test_f10_6_7698_keeps_atlas_200_anti_crit_and_no_crit():
    engine = _atlas_7698_engine()
    dragon = engine.units["0:2"]
    assert engine.powers[("0:2", "强化之力")] == 0          # 6761 三项共用一次 220
    assert dragon.mod("防暴率") == pytest.approx(2.0)        # 6761 给的 200%（1 个大回合）
    engine.execute(engine.units["1:9"], "normal",
                   {"id": 109009, "count": 1, "multiplier": 1.0}, targets=["0:2"])
    # 7698 天命按数值另存一份 60%：6761 的 200% 没有被覆盖，两份并存
    anti = engine.statuses.get_all("0:2", "防暴率提升")
    assert len(anti) == 2
    by_value = {round(item.params["value"], 6): item for item in anti}
    assert sorted(by_value) == [0.6, 2.0]
    assert by_value[2.0].duration == {"unit": "大回合", "left": 1}
    assert by_value[0.6].duration["unit"] == "受击"
    assert dragon.mod("防暴率") == pytest.approx(2.6)        # 2.0 + 0.6，且不低于 2.0
    assert dragon.mod("防暴率") >= 2.0
    assert dragon.mod("受伤减少") == pytest.approx(0.6)      # 7698 自己的 60%（只叠上限内）
    hit = [event for event in engine.log if event.get("type") == "伤害"][-1]
    assert hit["critical"] is False                          # 2.6 防暴率把 150% 暴击率抵消到 0


def test_f10_6_status_book_keeps_distinct_taken_reduction_values():
    """[受伤减少·60%] 与 [受伤减少·30%] 是两份 VALUE_KEYED 实例，合计仍按 60% 上限截断。"""
    book = StatusBook()
    for source, value in (("7698天命", 0.6), ("测试", 0.3)):
        book.add("u", Status("受伤减少", source, tags=("灵初", "正面"),
                             params={"value": value}, duration={"unit": "受击", "left": 4}))
    found = book.get_all("u", "受伤减少")
    assert len(found) == 2                                   # 不同数值各存一份，不合并成 0.6 × 2 层
    assert sorted(item.params["value"] for item in found) == [0.3, 0.6]
    assert status_mods(book.all("u"))["受伤减少"] == pytest.approx(0.6)


def test_f10_6_value_keyed_permanent_still_merges_layers():
    """VALUE_KEYED 的永久条目行为不变：同名同值同源重得叠层（[防暴率提升] 也不例外）。"""
    book = StatusBook()
    for _ in range(2):
        book.add("u", Status("防暴率提升", "6761天命", tags=("灵初", "正面"),
                             params={"value": 0.6}))
    found = book.get_all("u", "防暴率提升")
    assert len(found) == 1 and found[0].stacks == 2
    assert status_mods(book.all("u"))["防暴率"] == pytest.approx(1.2)


@pytest.mark.parametrize("lower", [0.6, 0.3])
def test_f10_6_status_mods_caps_lower_and_reduce_together(lower):
    mods = status_mods([Status("受伤减少", "7698天命", params={"value": 0.6}),
                        Status("受伤降低", "测试", params={"value": lower})])
    assert mods["受伤减少"] == pytest.approx(0.6)             # 0.6+0.6=1.2、0.6+0.3=0.9 都截到 60%
    assert CAPS["受伤降低"] == 0.6 and CAPS["受伤减少"] == 0.6  # 单名上限仍然保留


@pytest.mark.parametrize("lower", [0.6, 0.3])
def test_f10_6_engine_caps_lower_and_reduce_together(lower):
    engine = _engine(make_unit(0, 1, 0), make_unit(1, 2, 0))
    engine.add_status("1:2", Status("受伤减少", "7698天命", tags=("灵初", "正面"),
                                    params={"value": 0.6}), "7698天命")
    engine.add_status("1:2", Status("受伤降低", "测试", tags=("灵初", "正面"),
                                    params={"value": lower}), "测试")
    assert len(engine.statuses.get_all("1:2", "受伤减少")) == 1
    assert len(engine.statuses.get_all("1:2", "受伤降低")) == 1
    assert engine.units["1:2"].mod("受伤减少") == pytest.approx(0.6)


def test_f10_6_element_activation_stays_outside_the_shared_cap():
    """[元素活化] 的 10% 不属于 [受伤降低]/[受伤减少] 的 60%，叠加与乘区口径都不变。"""
    statuses = [Status("受伤降低", "a", params={"value": 0.6}),
                Status("受伤减少", "b", params={"value": 0.6}),
                Status("元素活化", "c")]
    assert status_mods(statuses)["受伤减少"] == pytest.approx(0.7)
    assert status_mods(statuses)["伤害提升"] == pytest.approx(0.1)
    assert status_mods(statuses, zoned=True) == {"受伤减少": pytest.approx(0.6)}


def test_f10_6_enhanced_destroy_reduction_reads_lower_only():
    """强化受伤降低只取 [受伤降低] 本身（仍按 60% 上限），不被 [受伤减少] 抬高。"""
    statuses = [Status("强化受伤降低", "书灵", tags=("灵初", "正面")),
                Status("受伤降低", "测试", params={"value": 0.6}),
                Status("受伤减少", "7698天命", params={"value": 0.6})]
    assert enhanced_destroy_reduction(statuses) == pytest.approx(0.6)


@pytest.mark.parametrize("lower,solid,expected", [
    (0.6, 2000000, 2000000), (0.3, 2000000, 2000000),
    (0.6, None, 4000000), (0.3, None, 4000000)])
def test_f10_6_capped_taken_reduction_keeps_10m_hit_nonzero(lower, solid, expected):
    """1000 万攻击伤害：60% 上限后 400 万；再减 [坚固防御·200]（200 万）得 200 万，而不是 0。"""
    attacker = make_unit(0, 1, 0, hp=10 ** 8, pa=10 ** 7)
    target = make_unit(1, 2, 0, hp=10 ** 8, pd=0)            # 攻击 1000 万、防御 0 → 核心 1000 万
    engine = _engine(attacker, target)
    engine.add_status("1:2", Status("受伤减少", "7698天命", tags=("灵初", "正面"),
                                    params={"value": 0.6}), "7698天命")
    engine.add_status("1:2", Status("受伤降低", "测试", tags=("灵初", "正面"),
                                    params={"value": lower}), "测试")
    if solid is not None:
        engine.add_status("1:2", Status("坚固防御", "7698天命", tags=("灵初", "正面"),
                                        params={"value": solid}), "7698天命")
    assert engine.units["1:2"].mod("受伤减少") == pytest.approx(0.6)
    hp = engine.units["1:2"].hp
    value = engine.strike("0:1", "1:2", 1.0, "测试",
                          judgment={"critical": False, "block": False})
    assert value == expected
    assert engine.units["1:2"].hp == hp - expected


def test_f10_6_runtime_7698_grants_60_then_capped_with_lower():
    """7698 天命译文在受击前发放[受伤减少·60%]，与[受伤降低·30%]合计截到 60%：
    1000 万攻击 → 400 万，再减 [坚固防御·200]（200 万）→ 200 万（未修时是 900 万减伤 → 0）。"""
    target = make_unit(0, 2, 0, hp=10 ** 8, pd=0)
    _translated(NEW_7698, "legend", "m1.f106.7698rt", target)
    attacker = make_unit(1, 9, 0, hp=10 ** 8, pa=10 ** 7)
    engine = _engine(target, attacker)
    engine.add_status("0:2", Status("受伤降低", "测试", tags=("灵初", "正面"),
                                    params={"value": 0.3}), "测试")
    engine.add_status("0:2", Status("坚固防御", "7698天命", tags=("灵初", "正面"),
                                    params={"value": 2000000}), "7698天命")
    assert not engine.statuses.has("0:2", "受伤减少")        # 还在「攻击前」之前
    hp = engine.units["0:2"].hp
    value = engine.strike("1:9", "0:2", 1.0, "测试",
                          judgment={"critical": False, "block": False})
    assert engine.statuses.has("0:2", "受伤减少")            # 受击前由 7698 天命译文发放
    assert engine.units["0:2"].mod("受伤减少") == pytest.approx(0.6)
    assert value == 2000000
    assert engine.units["0:2"].hp == hp - 2000000


def test_f10_6_stack_duration_not_bypassed_on_value_keyed():
    """VALUE_KEYED + stack_duration：「可叠加回合数」在「限时各存一份」之前生效。"""
    book = StatusBook()
    for _ in range(2):
        book.add("u", Status("受伤减少", "测试", tags=("灵初", "正面"),
                             params={"value": 0.3},
                             duration={"unit": "完整回合", "left": 2}, stack_duration=True))
    found = book.get_all("u", "受伤减少")
    assert len(found) == 1                                   # 合成一份，不是两份独立实例
    assert found[0].duration == {"unit": "完整回合", "left": 4}  # 剩余回合数相加，没被 VALUE_KEYED 分支截走
    # 层数与剩余回合一起累加；status_mods 按「值 × 层数」汇总，与两份独立实例的 0.3+0.3 等价
    assert status_mods(book.all("u"))["受伤减少"] == pytest.approx(0.6)

    # 没设 stack_duration 的 VALUE_KEYED 限时状态仍各存一份、各自计时（原口径不变）
    plain = StatusBook()
    for _ in range(2):
        plain.add("u", Status("受伤减少", "测试", tags=("灵初", "正面"),
                              params={"value": 0.3}, duration={"unit": "完整回合", "left": 2}))
    assert len(plain.get_all("u", "受伤减少")) == 2
    assert [item.duration["left"] for item in plain.get_all("u", "受伤减少")] == [2, 2]

