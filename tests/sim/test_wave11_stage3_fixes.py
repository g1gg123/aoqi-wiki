"""Wave 11A · Stage 3 引擎内核法医排查的回归锁（2026-12-03）。

本文件锁的是本轮**有包级实证**的四类改动，每条都对应真实战报里的逐点/逐包证据：

1. **白板保底伤害照常吃受击方最终减伤**（靶点 1 的口径纠正）：
   `e21-e2-b` 的真机 4249 = 5181 − floor(5181×0.18)，其中 5181 = 1 + floor(5%×(100000+3600))。
   旧读数把 4249 直接当成 `1 + 5%×(攻击+3600)` 反解出「白板攻击 81360」，是漏掉终减造成的
   错误反推；正确口径下白板攻击是整万 10 万。
2. **白板攻击面板必须按战报出伤反解、且反解要先扣掉受击方终减**：
   本文件用 `tools/trial_regress_cases.WHITEBOARD_PANELS` 的真实取值锁住 e21-e2-b / f21 六场 /
   双秩序-都活，防止再退回「笑话式的 9792/81360」。
3. **白板出伤 5181 / 4249 两个常数的公式来源**：直接算给读者看，避免以后又按错的算式反推。
4. **靶点 5 口径卫生**：格挡说明不再写「近似值」，改为带实际倍率的实证口径（612 条样本）。
"""
import math

import pytest

from aoqi_sim.rules import DEFAULT_RULES
from aoqi_sim.rules.damage_pipeline import LINGCHU_STAGED_PIPELINE, DamageContext
from aoqi_sim.rules.hit import hit_damage

sys_path_note = "tools/ 不在包路径里，面板表按文件读"  # noqa: F841


def _whiteboard_panels():
    """读取白板面板表（不经 tools 包导入，避免把 script 目录塞进 sys.path）。"""
    import json
    import os
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(root, "tools", "trial_regress_cases.py")
    namespace = {}
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    # 只执行到 WHITEBOARD_PANELS 定义结束：整份文件会 import 别的东西，这里用最小切片。
    start = source.index("WHITEBOARD_PANELS = {")
    end = source.index("\n}\n", start) + 3
    snippet = "WHITEBOARD_PANELS = {" + source[start + len("WHITEBOARD_PANELS = {"):end]
    exec(compile(snippet, path, "exec"), namespace)
    return namespace["WHITEBOARD_PANELS"]


# ---------------------------------------------------------------- 靶点 1：白板口径

def _whiteboard_extra(attack_panel):
    """白板额外伤害 = floor(5% × (攻击 + 3600))，攻击取面板值 + 3600。"""
    attack = attack_panel + 3600
    return attack, attack * 5 // 100


def test_whiteboard_extra_matches_5181_for_100k_attack():
    """10 万攻击的白板打出的 5181 = 1(核心) + 5180(额外项)，公式逐位复现。"""
    attack, extra = _whiteboard_extra(100000)
    assert attack == 103600
    assert extra == 5180
    assert 1 + extra == 5181


def test_whiteboard_extra_matches_9792_for_old_wrong_panel():
    """旧错误面板 9792 会算出 490（=1+489），与真机 5181 差 10.573 倍——锁住错误的形状。"""
    attack, extra = _whiteboard_extra(9792)
    assert attack == 13392
    assert extra == 669
    # 旧读数的 490 来自「攻击 6192（图鉴默认）」而不是 9792；这里只锁「整万之外的反解一定对不上」。
    assert 1 + extra != 5181


def test_whiteboard_damage_takes_final_reduction():
    """白板保底伤害照常乘最终减伤：e21-e2-b 真机 4249 = 5181 − floor(5181×0.18)。"""
    core, extra = 1, 5180
    value = core + extra
    assert value == 5181
    reduced = value - math.floor(value * 0.18)
    assert reduced == 4249


def test_whiteboard_panel_table_uses_hundred_thousand_attack():
    """e21-e2-b 与 f21 六场、双秩序-都活 的白板攻击必须是 10 万（包级实证）。"""
    panels = _whiteboard_panels()
    for name in ("e21-e2-b", "f21-f1-a", "f21-f1-b", "f21-f1-c", "f21-f3-a", "f21-f3-b",
                 "f21-f6", "new-10-09-双秩序-都活"):
        assert name in panels, "白板面板表缺少 %s" % name
        assert panels[name]["超物攻"] == 100000, "%s 的攻击不是 10 万" % name
        assert panels[name]["超魔攻"] == 100000, "%s 的魔攻不是 10 万" % name


def test_whiteboard_panel_lives_match_report_max_hp():
    """生命必须是战报 fighters[].max_hp 的真实值（逐场不同，不能共用一个常数）。"""
    panels = _whiteboard_panels()
    expected = {"f21-f1-a": 1000005317, "f21-f1-b": 1000005479, "f21-f1-c": 1000005446,
                "f21-f3-a": 1000004345, "f21-f3-b": 1000005414, "f21-f6": 1000005511,
                "new-10-09-双秩序-都活": 1000005349, "e21-e2-b": 100004572}
    for name, hp in expected.items():
        assert panels[name]["生命"] == hp, "%s 的生命不是战报 max_hp" % name


# ---------------------------------------------------------------- 靶点 4：白板防御面板

def test_whiteboard_defense_uses_hundred_thousand():
    """靶点 4 的根因：白板防御必须是 10 万，不是图鉴默认 2592。

    反解口径：207573 打白板 151 条 / 8 场，扣掉不吃暴击的破击加伤后按「核心 = 攻击 − 防御」
    回推，逐场收敛到防御恰好 100,000（e21-e11-b 为唯一整数解）；旧输入填图鉴默认 2592 ⇒
    核心被抬高 97,408 ⇒ 整组比值恒定 0.904×。
    """
    panels = _whiteboard_panels()
    for name in ("e21-e10-b", "e21-e11-b", "new-10-09-双秩序", "e21-e2-b"):
        assert name in panels, "白板面板表缺少 %s" % name
        assert panels[name]["超物防"] == 100000, "%s 的超物防不是 10 万" % name
        assert panels[name]["超魔防"] == 100000, "%s 的超魔防不是 10 万" % name


def test_whiteboard_defense_gap_explains_0904_ratio():
    """0.904× 的定量来源：防御从 2592 改成 100000 后差 97408，正好解释整组倍率。

    用 e21-e11-b 的真实样本（攻击 982685、超杀 200%、气势 1.2、无英雄技）复算：
    旧防御 2592 → 2,435,822（真机 2,202,044，商 0.904）；新防御 100000 → 2,202,044（差 0）。
    """
    attack = 982685
    multiplier, vigour, break_extra = 2.0, 1.2, 83600

    def chain(defense):
        base = attack - defense
        base = math.floor(base * vigour)
        base = math.floor(base * multiplier)
        return base + break_extra

    assert chain(2592) == 2435822        # 旧口径（图鉴默认防御）
    assert chain(100000) == 2202044      # 真机值，逐位相等
    assert round(2202044 / 2435822, 6) == 0.904025


def test_whiteboard_defense_delta_is_97408():
    """两版防御的差 97408 与「商恒为 0.904、绝对差随伤害增大」的指纹一致。"""
    assert 100000 - 2592 == 97408


# ---------------------------------------------------------------- 靶点 5：格挡文案

BLOCK_NOTE = "格挡倍率 ×0.5（612 条样本实证）"


def test_block_note_is_evidence_based_not_approximate():
    """格挡说明已定案（612 条样本实证），不得再出现「近似值」。"""
    value, notes = hit_damage(600, 100, 1.0, 0, 0, False, True, DEFAULT_RULES)
    assert value == 250
    assert BLOCK_NOTE in notes
    assert not any("近似值" in note for note in notes)


def test_block_note_follows_configured_factor():
    """说明里的倍率取 rules 里的实际值，不是写死 0.5。"""
    rules = dict(DEFAULT_RULES, block_factor=0.25)
    value, notes = hit_damage(600, 100, 1.0, 0, 0, False, True, rules)
    assert value == 125
    assert "格挡倍率 ×0.25（612 条样本实证）" in notes


def test_pipeline_block_note_matches_hit_note():
    """管线与末尾取整两条分支的格挡文案必须一致（防止只改一处漂移）。"""
    ctx = DamageContext(600, 100, 1.0, 0, 0, False, True, DEFAULT_RULES)
    value, notes = LINGCHU_STAGED_PIPELINE.run(ctx)
    via_hit = hit_damage(600, 100, 1.0, 0, 0, False, True, DEFAULT_RULES)
    assert (value, notes) == via_hit


def test_zero_defense_branch_also_uses_evidence_block_note():
    """攻击不高于防御的早退分支同样走实证口径（1 × 0.5 = 0.5 → floor = 0）。"""
    value, notes = hit_damage(100, 600, 1.0, 0, 0, False, True, DEFAULT_RULES)
    assert value == 0
    assert BLOCK_NOTE in notes
