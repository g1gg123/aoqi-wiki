# -*- coding: utf-8 -*-
"""R2-A2-2：灵初被动「受到的非直接伤害降为 0」。

## 官方原文与范围（定案口径）

词条「灵初被动」（battleconfig `EntryConfigXML`，type 2）第 1 行：

> 免疫初级负面效果、控制技，**受到的非直接伤害降为0**

「非直接伤害」的官方范围是客户端 `BufferConsts.BUFF_HARM_SOURCE`（状态表 `bhs` 字段）那一族
——43 个来源名（爆炸/烧伤/冻伤/电伤/中毒/**溅射**/…/反弹/痛苦/…），共 502 条状态、50 种来源。
见 `docs/research/机制手册/L1-灵初被动.md` §7.4。

## 引擎里实际存在的通道（本轮全仓审计结论）

| 通道 | 引擎入口 | 是否「非直接伤害」族 | 本文件锁的行为 |
| --- | --- | --- | --- |
| 直接攻击 | `Engine.strike` → `_apply_damage`（`damage_type="直接"`） | 否 | 照常承伤 |
| 毁灭伤害 | `Engine.destroy`/`destroy_rate` → `_apply_damage`（`"毁灭"`） | **否（A 级真机证据）** | **照常承伤**（不经归零） |
| 溅射伤害 | `Engine.splash` → `_apply_damage`（`"溅射"`） | **是**（`bhs` 里的「溅射」） | 灵初持有者**降为 0** |
| 献祭生命 | `effects` 里直接改 `unit.hp` | 否（自身代价，不是「受到伤害」） | 不受影响 |

## 真机门禁校准（F1–F4，2026-11-26）

* 95 场门禁回放日志里的伤害事件分布：**直接 6385 段 / 毁灭 463 段 / 溅射 0 段**；
* 因此「只给溅射加归零」对 F1–F4 **逐点零变化**（实测 1597/2146、1696/2245、2277/3168 与改前一致），
  **没有任何退步**；
* 反过来，如果把归零写进 `destroy` 或 `_apply_damage`（也就是让毁灭伤害也归零），463 段毁灭伤害会
  全部归零 —— 与真机 e1-a/e1-b 直接冲突（灵初 7573 被 207156 毁灭打掉 1,769,592 = 白板 2,158,038
  的 0.82 倍），门禁会成批退步。**所以毁灭伤害明确不归零**，这条边界写在
  `Engine.NON_DIRECT_DAMAGE_TYPES` 与 `Engine.splash` 的注释里。
"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

SOURCE = "测试"


def _engine(with_passive, extra=()):
    """0:1 打 1:2；with_passive 决定受击方是否带[灵初被动]。"""
    # 攻方必须双攻不等，否则引擎判不出伤害类型（`attack_kind` 缺失）；与本文件主题无关
    attacker = make_unit(0, 1, 0, hp=10 ** 6, pa=10 ** 6, ma=10 ** 5, speed=200)
    target = make_unit(1, 2, 0, hp=10 ** 6, pa=10, ma=10, pd=1000, md=1000, speed=1)
    engine = Engine(make_input([attacker, target] + list(extra), rules={"restraint": "off"}), {})
    engine.halt_on_end = False          # 单元测试直接调结算函数，不要在全灭时抛 _BattleOver
    engine.begin()
    if with_passive:
        engine.add_status("1:2", Status("灵初被动", SOURCE, tags=("灵初", "正面")), SOURCE)
    return engine


def test_splash_is_nullified_by_lingchu_passive():
    """灵初被动持有者受到溅射伤害 → 降为 0（不扣盾、不扣血）。"""
    engine = _engine(with_passive=True)
    target = engine.units["1:2"]
    engine.add_shield("1:2", 500000, SOURCE)
    shield_before, hp_before = target.shield, target.hp
    amount = engine.splash("0:1", "1:2", rate=0.5, source=SOURCE)
    assert amount == 0
    assert (target.shield, target.hp) == (shield_before, hp_before)


def test_splash_full_damage_on_non_lingchu_target():
    """非灵初目标照常承伤（对照组，证明归零只对持有者生效）。"""
    engine = _engine(with_passive=False)
    target = engine.units["1:2"]
    amount = engine.splash("0:1", "1:2", rate=0.5, source=SOURCE)
    assert amount == 500000
    assert target.hp == 500000


def test_direct_attack_ignores_lingchu_passive():
    """直接攻击伤害不受影响（归零只覆盖非直接伤害通道）。"""
    engine = _engine(with_passive=True)
    target = engine.units["1:2"]
    value = engine.strike("0:1", "1:2", 1.0, SOURCE, judgment={"critical": False, "block": False})
    assert value and value > 0
    assert target.hp < 10 ** 6


def test_destroy_damage_is_not_nullified():
    """**已确认特例边界**：毁灭伤害不属于「非直接伤害」族，打灵初照常结算（A 级真机 e1-a/e1-b）。"""
    engine = _engine(with_passive=True)
    target = engine.units["1:2"]
    engine.destroy("0:1", "1:2", 300000, SOURCE)
    assert target.hp == 700000


def test_destroy_rate_also_not_nullified():
    """按倍率结算的毁灭伤害（`destroy_rate`）同样不归零。"""
    engine = _engine(with_passive=True)
    target = engine.units["1:2"]
    engine.destroy_rate("0:1", "1:2", 1.0, SOURCE)
    assert target.hp < 10 ** 6


def test_splash_nullified_still_emits_zero_damage_event():
    """归零也发一条 value=0 的伤害事件，记录侧能看到「这次被归零」而不是凭空少一段。"""
    engine = _engine(with_passive=True)
    engine.splash("0:1", "1:2", rate=0.5, source=SOURCE)
    events = [event for event in engine.log
              if event.get("type") == "伤害" and event.get("damage_type") == "溅射"]
    assert len(events) == 1
    assert events[0]["value"] == 0
    assert any("灵初被动" in note for note in events[0].get("notes") or [])


def test_splash_on_dead_target_is_noop():
    """目标已阵亡时不结算（既有行为不变）。"""
    engine = _engine(with_passive=True)
    engine.destroy("0:1", "1:2", 10 ** 9, SOURCE)
    assert not engine.units["1:2"].alive
    assert engine.splash("0:1", "1:2", rate=0.5, source=SOURCE) is None


@pytest.mark.parametrize("damage_type, expected", (
    ("溅射", True),
    ("毁灭", False),
    ("直接", False),
    (None, False),
))
def test_non_direct_damage_type_whitelist(damage_type, expected):
    """白名单只含「溅射」：毁灭/直接/未知一律不归零（口径写死在常量里，可审）。"""
    engine = _engine(with_passive=True)
    assert engine._lingchu_nullifies(engine.units["1:2"], damage_type) is expected