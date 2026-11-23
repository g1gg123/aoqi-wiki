# -*- coding: utf-8 -*-
"""第十七轮 T3（插件/词条层）：官方原文可直接定案的补正与行为锁。

三项补正（出处与逐句作用域见 `docs/research/2026-11-09-第十七轮-官方口径审计.md`）：

1. **7573 天命门同时约束「开战」与「回血后」两条效果**（§5.1）。官方原文 927573「灵初小路因天命技」：
   `tmp/decompiled/battleconfig/scripts/mmo/battleconfig/data/direct/SkillConfigSimple9999.as:14807-14810`
   （`desc` 在 `:14809`）——「进入战斗时，若己阵使用了灵初路因加德，**则获得以下效果**：A；B」，
   B =「自身恢复生命值后，获得[集中·全体]（持续2个敌阵完整回合）」仍在「以下效果」列表内 ⇒ 门同时约束。
   真机证据（2026-11-09 第十七轮 T7 复算，95 份 battle-inspection 逐场逐单位：`output/battle/**` 65 份 +
   精灵试用 30 份）：门关（队里恰好 1 只 7573、无 7580）7 个单位 / 14 次回血 `31875` **0 次（A）**；
   门开（队里有 7580）**24 候选 / 23 开战持有**（`fighter.raw.bfs` 含 31875；唯一例外 `e21-恶` `1:3383`——同队另有
   7573 `1:3385` 与 7580 `1:3384`，它的 `bfs=500074` 不含 31875、整场 0 回血，是**开战门反例，原因未明，B**）/
   回血 **13 行 42 条**，42 条**同记录内有该单位 `31875` 显示项**（口径=同一记录内出现，**不是独立准确率**：
   来源侧 `cn` 21 条 + 目标侧 `tn` 21 条，都在回血那一侧的 `ad_bfs` 上）。
2. **[光之奇迹] 的时长与 c 边界**（§5.2.2）。官方原文 207266「圣迹破晓」`SkillConfigSimple9999.as:11491-11494`：
   `[光之奇迹]：出手前，若可触发额外效果，则获得[广域打击·2]（持续1次出手）；攻击2位精灵，造成220%攻击伤害；`
   ⇒ c=1 → 2 有官方原文；c=2 → 4 只是规格推定（B，`2026-10-08-奇迹五王机制规格.md` §1 第 5 条 / §2）。
3. **[强化出手] 的 multiplier / split_total 关系**（§5.2.1）。官方原文 6515 / 6521 的 `SkillConfigSimple9999.as:4169`
   / `:4173`。行为锁已在 `tests/sim/test_psychic_finish_a.py`，本文件只钉「插件里 `multiplier × count == split_total`、
   note 写明引擎按 `split_total` 分发」——防止下一轮把 `multiplier` 当独立口径。
"""
import io
import json
import os

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_miracle import (ALL_PLUGINS, ARUI, LONGYAN, NUOYA, TIANSHENG, XIUER,  # noqa: F401
                                    _act, _engine as _miracle_engine, _five, _king)

SPIRITS = load_dir("plugins/spirits")
MIRACLE_PLUGINS = load_dir("plugins/miracle")
LUIN = "精灵:7573:路因加德"
FOCUS = "集中·全体"
WIDE = "广域打击"


def _raw(path):
    """插件 JSON 原文（`load_plugin` 校验 note 但不把它带进返回值，文案类的锁只能读原始文件）。"""
    with io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                              path), "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


# ---------------------------------------------------------------- 7573 天命门

def _built(units, plugins):
    eng = Engine(make_input(units), plugins, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    return eng


def _luin_engine(mates, hp=1000):
    """一只 7573（插件挂上）+ 指定队友 + 一个打不死的白板敌人。"""
    me = make_unit(0, 1, 0, hp=hp, race_id=7573, base_race_id=7573)
    me["plugins"] = [LUIN]
    return _built([me] + list(mates) + [make_unit(1, 9, 0, hp=10 ** 9)],
                  {LUIN: SPIRITS[LUIN]})


def test_luin_gate_closed_heal_does_not_grant_focus():
    """门关（队里只有这一只 7573、没有 7580）：回血后**不**获得[集中·全体]。

    真机对照：`docs/research/2026-11-08-第十六轮-N2离线取证.md` §2.2 的 7 场（如 `new-10-06-xym-vs-xly+3垫子`
    记录 #12 / #26 两次自身超杀回血，`31875` 整场 0 次）。旧插件（回血触发没有门）在这里会发[集中·全体] ⇒ 红。
    """
    eng = _luin_engine([make_unit(0, 2, 1, race_id=6400, base_race_id=6400)])
    unit = eng.units["0:1"]
    assert not eng.statuses.has("0:1", FOCUS)          # 开战门：队友不是 7573/7580
    assert unit.max_hp == 1000                        # 生命上限提升也没有
    unit.hp = 500                                     # 先掉血，回血才不会因为满血而变成 0 增益
    eng.heal("0:1", 10, "测试")
    assert unit.hp == 510                             # 回血确实发生了（不是「没回血所以没发」）
    assert not eng.statuses.has("0:1", FOCUS)


@pytest.mark.parametrize("mate_race", [7573, 7580])
def test_luin_gate_open_heal_grants_focus_for_two_opponent_rounds(mate_race):
    """门开（队里有另一只 7573，或有 7580）：回血后照常获得[集中·全体]（持续2个敌阵完整回合）。"""
    eng = _luin_engine([make_unit(0, 2, 1, race_id=mate_race, base_race_id=mate_race)])
    status = eng.statuses.get("0:1", FOCUS)
    assert status is not None and status.duration == {"unit": "对方完整回合", "left": 2}
    eng.remove_status("0:1", FOCUS, "测试")            # 开战那份先清掉，只看「回血后」这一支
    eng.units["0:1"].hp = 500
    eng.heal("0:1", 10, "测试")
    status = eng.statuses.get("0:1", FOCUS)
    assert status is not None, "门开时回血后必须获得[集中·全体]"
    assert status.duration == {"unit": "对方完整回合", "left": 2}


def test_luin_plugin_gates_both_effects_with_the_same_condition():
    """官方原文「若…则获得以下效果：A；B」⇒ 两条 trigger 的条件必须相同（T1 §5.1.2 S3–S5）。"""
    triggers = SPIRITS[LUIN]["triggers"]
    assert [t["when"] for t in triggers] == ["开战", "回血后"]
    for trigger in triggers:
        assert trigger["if"].get("team.has_other_race") == [7573, 7580]
    assert triggers[1]["if"].get("target.is_owner") is True


# ---------------------------------------------------------------- [光之奇迹]

def _spy_wide(eng):
    """记录每次发放[广域打击]的（持有者, 数值, 持续时间），返回列表。"""
    added = []
    original = eng.add_status

    def spy(uid, status, source):
        if status.name == WIDE:
            added.append((uid, status.params.get("value"), dict(status.duration or {})))
        return original(uid, status, source)

    eng.add_status = spy
    return added


def _hit_targets(eng, start):
    return {event.get("target") for event in eng.log[start:]
            if event.get("type") == "伤害" and event.get("actor") == "0:%d" % NUOYA}


def test_guang_c1_grants_wide_attack_2_for_one_action():
    """c=1（本段是首段或末段）⇒ [广域打击] 数值 2、持续 1 次出手，本次出手后就被消耗。

    官方原文直给「获得[广域打击·2]（持续1次出手）」。目标位：光骨架 count=2 + 补选 2 = 4。
    """
    nuoya = _king(NUOYA, 0)
    enemies = [make_unit(1, 10 + i, i, hp=10 ** 9, pd=0, md=0, element="22") for i in range(6)]
    eng = _built([nuoya] + enemies, dict(ALL_PLUGINS))
    eng.begin_round(1)
    added = _spy_wide(eng)
    segments, start = _act(eng, NUOYA)
    assert segments == [("光", 1)]
    assert added == [("0:%d" % NUOYA, 2, {"unit": "出手", "left": 1})]
    assert len(_hit_targets(eng, start)) == 4
    assert not eng.statuses.has("0:%d" % NUOYA, WIDE)   # 「持续1次出手」：本次出手结束即消失


def test_guang_c2_grants_wide_attack_4_only_when_light_is_the_last_segment():
    """c=2（末段 + 自己的专属奇迹且持有 ≥4 种）⇒ [广域打击] 数值 4。

    **c=2 → 4 没有官方原文**，是规格推定（B）：原文只写「获得[广域打击·2]」，[奇迹连打] 词条说明写
    「两种条件分别满足时将触发双倍额外效果」，据此按 2×c 记 4。
    """
    nuoya = _king(NUOYA, 0)
    others = [_king(race, index + 1) for index, race in enumerate((TIANSHENG, ARUI, LONGYAN, XIUER))]
    enemies = [make_unit(1, 10 + i, i, hp=10 ** 9, pd=0, md=0, element="22") for i in range(6)]
    eng = _built(others + [nuoya] + enemies, dict(ALL_PLUGINS))
    eng.begin_round(1)
    for race in (TIANSHENG, ARUI, LONGYAN, XIUER):
        _act(eng, race)                                 # 四王先共缔 ⇒ 光成为末段
    added = _spy_wide(eng)
    segments, start = _act(eng, NUOYA)
    assert segments == [("星", 1), ("灵", 0), ("炎", 0), ("影", 0), ("光", 2)]
    assert added == [("0:%d" % NUOYA, 4, {"unit": "出手", "left": 1})]
    assert len(_hit_targets(eng, start)) == 6           # 2 + 4
    assert not eng.statuses.has("0:%d" % NUOYA, WIDE)


def test_guang_chain_c_values_follow_the_b_and_first_last_boundaries():
    """c 的边界（规格第一/五条）：首段记 1、末段记 1、首末同段只记 1、自身专属且持有 ≥4 种再加 1。"""
    eng = _miracle_engine(_five())
    assert _act(eng, NUOYA)[0] == [("光", 1)]           # 首末同段：只记 1
    eng = _miracle_engine(_five())
    for race in (TIANSHENG, ARUI, LONGYAN, XIUER):
        _act(eng, race)
    # 星首段 1、灵/炎/影非首末且非自己的 0、光末段（自己的且持有 5 种）1+1=2
    assert _act(eng, NUOYA)[0] == [("星", 1), ("灵", 0), ("炎", 0), ("影", 0), ("光", 2)]


def test_guang_plugin_marks_c2_as_spec_inference_not_official_text():
    """插件的两条 trigger 只按 `miracle.extra_eq` 1 / 2 发放 2 / 4，且 note 必须写明 4 是规格推定（B）。"""
    plugin = MIRACLE_PLUGINS["奇迹:光"]
    triggers = plugin["triggers"]
    assert [t["when"] for t in triggers] == ["出手前", "出手前"]
    assert [t["if"]["miracle.extra_eq"] for t in triggers] == [1, 2]
    assert all(t["if"]["skill.miracle"] == "光" for t in triggers)
    values = [t["do"][0]["params"]["value"] for t in triggers]
    durations = [t["do"][0]["duration"] for t in triggers]
    assert values == [2, 4]
    assert durations == [{"unit": "出手", "left": 1}] * 2
    note = _raw("plugins/miracle/光.json")["note"]
    assert "官方原文" in note and "规格推定" in note and "c=2 → 4" in note


# ---------------------------------------------------------------- [强化出手]

@pytest.mark.parametrize("plugin_id,rate,per_segment,count", [
    ("精灵:6515:强化出手", 3.0, 1.0, 3),
    ("精灵:6521:强化出手", 4.5, 1.5, 3),
])
def test_qianghua_multiplier_times_count_equals_split_total(plugin_id, rate, per_segment, count):
    """「合计造成 N%」的唯一口径是 `split_total`；`multiplier` 只是没有 split_total 时的兜底。

    引擎按 `split_total / 实际段数` 分发（`aoqi_sim/engine.py:1668`），`multiplier` 不是独立的「每段」声明。
    行为锁见 `tests/sim/test_psychic_finish_a.py:123-142`（替换下一次攻击、`count==3`、纵列、
    `split_total==rate`、`multiplier==rate/3`、出手后状态消失）。
    """
    effect = SPIRITS[plugin_id]["triggers"][0]["do"][0]
    skill = effect.get("skill") or effect["params"]["skill"]
    assert (skill["split_total"], skill["multiplier"], skill["count"]) == (rate, per_segment, count)
    assert skill["multiplier"] * skill["count"] == skill["split_total"]
    note = _raw("plugins/spirits/%s/%s.json" % ("SS" if plugin_id.startswith("精灵:6515") else "SSS",
                                               plugin_id.split(":")[1] + "-尼莫妮"))["note"]
    assert "split_total" in note and "兜底" in note
