# -*- coding: utf-8 -*-
"""Wave 15（2026-12-04）F2：7319/7335「究·[克制降魂]」累计口径回归锁。

背景（实证见 docs/research/2026-12-04-Wave15-灵初底层机制全库取证与PVP精度优化报告.md §3 与
RULE_STATUS「通灵师克制降魂」）：aoqi_sim/engine.py 原先在「闪避早退之后、暴击/格挡判定之前」
只把**技能倍率**加进 current_restrained_multiplier，而插件 plugins/spirits/SP/7319-究克制降魂.json
的 per 是 2.0。Wave 15 全库取证（15 场 / 392 次究出手，12 笔判别样本）显示真机按
「技能倍率 × 属性克制 × 暴击倍率 × 格挡倍率」累加：12/12 命中 −3，纯倍率口径 12/12 冲突，
与 Wave 10 已钉死的「属性克制 600% 收魂」（psychic_runtime._attack_damage_points）同一乘区口径。

本文件锁住八件事：
1. 克制 1.5 × 暴击 2.0 × 非格挡 200% ⇒ 6.0 / 2.0 = −3 魂（bi_44723417995 同构）；
2. 同上但被格挡（×0.5）⇒ 3.0 / 2.0 = −1 魂；
3. 克制 1.5 × 非暴击 × 非格挡 100% ⇒ 1.5 < 2.0，不扣魂；
4. 非克制（1.0 / 0.5）× 暴击 200% 一律不扣魂（克制系数只做门控，不进数值）；
5. 闪避段不累计（injected dodge 走引擎的早退路径，不产生累计）；
6. 同一次完整出手多段累加到同一个合计、只在出手末取整一次；余数不跨出手；
7. 浮点防误截断：四段累计 5.999999999999999 仍精确取整到 3（朴素 floor 会给 2）；
8. 自定义 scene.rules 的 crit_factor / block_factor 生效。
"""
import math
import os

from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SPIRITS = load_dir(os.path.join(ROOT, "plugins", "spirits"))
DRAIN_ID = "精灵:7319:克制降魂"
SOUL = "通灵之魂"

# 属性克制表（scene.restraint）：coeffs[攻方属性][受击方属性]
#   21（神火）打 22（神草）= 1.5 克制；打 23（神水）= 1.0 不克制；打 24 = 0.5 被克制
TABLE = {"coeffs": {"21": {"22": 1.5, "23": 1.0, "24": 0.5}}, "weak": 0.8, "strong": 1.2}


def _engine(units, souls=12, restraint=None, rules=None):
    """建一场合成对局：队 1 带 12 点通灵之魂，队 0 的持有者挂 7319 克制降魂插件。"""
    resources = {"0": {}, "1": {SOUL: {"value": souls}}}
    eng = Engine(make_input(units, restraint=restraint or TABLE, resources=resources,
                            rules=rules or {}),
                 {DRAIN_ID: SPIRITS[DRAIN_ID]}, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    return eng


def _owner():
    return make_unit(0, 1, 0, race_id=7319, element="21", plugins=[DRAIN_ID])


def _enemy(fid, slot, element, hp=10 ** 9):
    return make_unit(1, fid, slot, element=element, hp=hp)


def _hit(eng, targets, judgments, multiplier=2.0, skill_id=207320):
    """打一次超杀：judgments 与 targets 一一对应（critical / block / dodge 由它注入）。"""
    return eng.execute(eng.units["0:1"], "ultimate",
                       {"id": skill_id, "multiplier": multiplier},
                       targets=list(targets), judgments=list(judgments))


def _souls(eng):
    return eng.resources[1][SOUL]["value"]


def test_plugin_per_is_two_souls_per_threshold():
    """契约锁：插件仍按每 2.0 倍率扣 1 点（per 被改动会让下面所有断言失去意义）。"""
    drain = SPIRITS[DRAIN_ID]["triggers"][0]["do"][0]
    assert drain["effect"] == "按克制倍率降魂"
    assert drain["per"] == 2.0


def test_restrained_critical_hit_drains_three_souls():
    """① 克制 1.5 × 暴击 2.0 × 非格挡 200% ⇒ 6.0 / 2.0 = 3 点（bi_44723417995 同构）。"""
    eng = _engine([_owner(), _enemy(9, 0, "22")])
    _hit(eng, ["1:9"], [{"critical": True, "block": False}])
    assert eng.current_restrained_multiplier == 6.0
    assert _souls(eng) == 9                     # 12 − 3
    # 纯倍率口径（旧实现）只会是 2.0 ⇒ 扣 1 点，与 12 笔判别样本 12/12 冲突
    assert math.floor(2.0 / 2.0) == 1


def test_blocked_restrained_critical_hit_drains_one_soul():
    """② 被格挡再乘 0.5 ⇒ 3.0 / 2.0 = 1 点。"""
    eng = _engine([_owner(), _enemy(9, 0, "22")])
    _hit(eng, ["1:9"], [{"critical": True, "block": True}])
    assert eng.current_restrained_multiplier == 3.0
    assert _souls(eng) == 11                    # 12 − 1


def test_restrained_non_critical_hit_below_threshold_does_not_drain():
    """③ 克制 1.5 × 非暴击 × 非格挡 100% ⇒ 1.5 < 2.0，不扣魂。"""
    eng = _engine([_owner(), _enemy(9, 0, "22")])
    _hit(eng, ["1:9"], [{"critical": False, "block": False}], multiplier=1.0)
    assert eng.current_restrained_multiplier == 1.5
    assert _souls(eng) == 12


def test_non_restrained_critical_hits_never_accumulate():
    """④ 克制系数 1.0 与 0.5 都不进累计器（只做 > 1 的门控）。"""
    eng = _engine([_owner(), _enemy(9, 0, "23"), _enemy(8, 1, "24")])
    _hit(eng, ["1:9", "1:8"], [{"critical": True}, {"critical": True}])
    assert eng.current_restrained_multiplier == 0.0
    assert _souls(eng) == 12


def test_dodged_segment_does_not_accumulate():
    """⑤ 闪避段走 return 0 的早退，不累计（即便倍率与克制都满足）。"""
    eng = _engine([_owner(), _enemy(9, 0, "22")])
    result = _hit(eng, ["1:9"], [{"critical": True, "block": False, "dodge": True}])
    assert result == [0]
    assert eng.current_restrained_multiplier == 0.0
    assert _souls(eng) == 12


def test_multi_segment_accumulates_once_and_remainder_does_not_cross_actions():
    """⑥ 两段各 1.5 ⇒ 3.0 / 2.0 = 1 点；下一次出手独立复位，余数不跨出手。"""
    eng = _engine([_owner(), _enemy(9, 0, "22"), _enemy(8, 1, "22"), _enemy(7, 2, "23")])
    _hit(eng, ["1:9", "1:8"], [{"critical": False}, {"critical": False}], multiplier=1.0)
    assert eng.current_restrained_multiplier == 3.0
    assert _souls(eng) == 11                    # 12 − 1（两段合并成整档，不是各扣一次）
    # 第二次出手打不克制/被克制的目标：累计器复位，且不产生新的扣魂
    _hit(eng, ["1:7"], [{"critical": True, "block": False}])
    assert eng.current_restrained_multiplier == 0.0
    assert _souls(eng) == 11


def test_float_boundary_is_not_truncated_to_lower_tier():
    """⑦ 四段累计 5.999999999999999（数学上 6.0）仍精确取整到 3，朴素 floor 会给 2。"""
    # 1.0 × 0.6 克制… 用克制 1.2：两段暴击(2.4×2) + 两段格挡(0.6×2) = 6.0
    table = {"coeffs": {"21": {"22": 1.2}}, "weak": 0.8, "strong": 1.2}
    eng = _engine([_owner(), _enemy(9, 0, "22"), _enemy(8, 1, "22"),
                   _enemy(7, 2, "22"), _enemy(6, 3, "22")], restraint=table)
    _hit(eng, ["1:9", "1:8", "1:7", "1:6"],
         [{"critical": True, "block": False}, {"critical": True, "block": False},
          {"critical": False, "block": True}, {"critical": False, "block": True}],
         multiplier=1.0)
    total = eng.current_restrained_multiplier
    assert total == 5.999999999999999
    assert math.floor(total / 2.0) == 2          # 修复前（没有 round 保护）会少扣一整档
    assert math.floor(round(total / 2.0, 9)) == 3
    assert _souls(eng) == 9                      # 12 − 3


def test_custom_crit_and_block_factors_are_used():
    """⑧ scene.rules 的 crit_factor / block_factor 参与累计（不是写死的 2.0 / 0.5）。"""
    eng = _engine([_owner(), _enemy(9, 0, "22")], rules={"crit_factor": 3.0, "block_factor": 0.25})
    _hit(eng, ["1:9"], [{"critical": True, "block": False}])
    assert eng.current_restrained_multiplier == 9.0       # 2.0 × 1.5 × 3.0
    assert _souls(eng) == 8                                # 12 − floor(9.0 / 2.0) = 8
    _hit(eng, ["1:9"], [{"critical": True, "block": True}])
    assert eng.current_restrained_multiplier == 2.25      # 9.0 × 0.25
    assert _souls(eng) == 7                                # 8 − floor(2.25 / 2.0) = 7


def test_willpower_bonus_does_not_inflate_restrained_drain():
    """⑨ [战意激增] 只增加伤害倍率、不计入克制降魂（bi_44723417995 #43 同构）。"""
    eng = _engine([_owner(), _enemy(9, 0, "22")])
    eng.add_status("0:1", Status("战意激增", "测试", tags=("正面",), params={"value": 4.5}), "测试")
    # 2.0 + 4.5 = 6.5：若误计入[战意激增]，6.5 × 1.5 × 0.5 = 4.875 ⇒ 扣 2 魂；
    # 实机 #43 0 扣魂（2.0 × 1.5 × 0.5 = 1.5 < 2.0）
    dmg = _hit(eng, ["1:9"], [{"critical": False, "block": True}], multiplier=2.0)
    assert dmg and dmg[0] > 0
    assert eng.current_restrained_multiplier == 1.5
    assert _souls(eng) == 12
