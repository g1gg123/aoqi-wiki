"""`hit_tick="per_segment"` 回退路径的回归锁（2026-11-09 第十八轮 T2）。

**为什么要有这个文件**：第十七轮把「持续N次受击」的消耗单位从「每段」改成「每次出手 × 每个目标」
（`hit_tick` 默认 `per_action`，定案 A），并把 `hit_tick="per_segment"` 留作**一键回退**。
回退开关本身是产品里唯一能翻回旧口径的入口，如果哪天它被写坏（分支变成死代码、默认值被顺手改掉、
或扣点溢出到别的事件上），单元测试之外的东西（95 场门禁）才会发现，代价太大 ⇒ 这里补三条轻量锁。

**三条锁各管一段**：
1. `test_default_rule_is_per_action`：默认值不许被静默改掉（改默认 = 否掉第十七轮定案）。
2. `test_rollback_switch_is_live`：开关必须真的能改变受击计数结果（否则是死代码）。
3. `test_rollback_switch_does_not_leak_into_damage_events`：没有受击计数状态时，两种口径的
   **伤害事件流逐字段相同**（回退只该动计数，不该动伤害/气势/免疫）。

**整场逐位相同的证据不在这里**（单元测试跑不动 95 场，且 `output/` 与 `tmp/` 不在仓库里）：
可复跑脚本 `tmp/round18/impl-evidence/r18_replay_scan.py` + `r18_compare_roots.py`，做法是
建两个只差一个字的代码根——`onlyt3`（= 合并树但把 T2 的三个产品文件换回第十六轮收尾 091daec）
与 `seg`（= 合并树 + `hit_tick="per_segment"`）——逐场比对 19 个检查模块与日志指纹，
实测 **95 场 0 差异、门禁同为 52856/56416**（`fingerprint_sha256=c0ec560b…`，
明细见 `docs/research/2026-11-09-第十八轮-证据与锁-实现说明.md` §4）。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.rules import DEFAULT_RULES
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def make_engine(rules=None):
    units = [make_unit(0, 1, 0, hp=10 ** 7), make_unit(1, 2, 0, hp=10 ** 7)]
    engine = Engine(make_input(units, rules=rules or {}), {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def attack(engine, targets, skill=None):
    skill = skill or {"id": 999, "multiplier": 1.0, "split_total": 3.0, "clauses": []}
    return engine.execute(engine.units["0:1"], "other", skill, targets=list(targets),
                          judgments=[{"critical": False, "block": False} for _ in targets],
                          applied=[500] * len(targets), target_count=1)


def norm(log):
    """摘掉 seq 与 record（含时间序）后的日志，用于「逐字段相同」比对。

    唯一的规范化：伤害事件的 `shared_pool` 字段在两种口径下分别是 `None` 与 `[]`（都是「没有共享池」），
    统一成 `[]`；这是已知唯一差异，见实现说明 §4.3。
    """
    out = []
    for event in log:
        item = {k: v for k, v in event.items() if k not in ("seq", "record")}
        if item.get("shared_pool") is None:
            item["shared_pool"] = []
        out.append(item)
    return out


def test_default_rule_is_per_action():
    """默认值必须是 `per_action`：它承载第十七轮 A 级定案，改它等于回退机制。"""
    assert DEFAULT_RULES["hit_tick"] == "per_action"


def test_rollback_switch_is_live():
    """开关必须真的能改结果：3 段打同一目标、「持续5次受击」⇒ 按出手剩 4、按段剩 2。"""
    acts = {}
    for rule in ("per_action", "per_segment"):
        engine = make_engine(rules={"hit_tick": rule})
        engine.add_status("1:2", Status("测试受击计数", "测试",
                                        duration={"unit": "受击", "left": 5}), "测试")
        attack(engine, ["1:2", "1:2", "1:2"])
        acts[rule] = engine.statuses.get("1:2", "测试受击计数").duration["left"]
    assert acts == {"per_action": 4, "per_segment": 2}


def test_rollback_switch_does_not_leak_into_damage_events():
    """没有受击计数状态时，两种口径的日志逐字段相同（回退不该动伤害/气势/免疫）。"""
    logs = {}
    for rule in ("per_action", "per_segment"):
        engine = make_engine(rules={"hit_tick": rule})
        attack(engine, ["1:2", "1:2", "1:2"])
        logs[rule] = norm(engine.log)
    assert logs["per_action"] == logs["per_segment"]
    # 反向自检：同一断言对「真有一条 1 次受击的[免疫]」的日志必须不成立，否则功能等于没测到
    # （按出手：3 段全部免疫；按段：只有第 1 段免疫 ⇒ 伤害事件的 immune 字段不同）
    with_status = {}
    for rule in ("per_action", "per_segment"):
        engine = make_engine(rules={"hit_tick": rule})
        engine.add_status("1:2", Status("免疫", "测试", tags=("正面",),
                                        duration={"unit": "受击", "left": 1}), "测试")
        attack(engine, ["1:2", "1:2", "1:2"])
        with_status[rule] = [e.get("immune") for e in norm(engine.log)
                             if e.get("type") == "伤害"]
    assert with_status["per_action"] == [True, True, True]
    assert with_status["per_segment"] == [True, False, False]
