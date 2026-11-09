"""合计类成本口径的回归锁：格挡之力 / 免疫之力的扣点与门槛都按**分摊后的每段倍率**。

背景（第十七轮 2026-11-09）：官方原文只说「消耗等于本次攻击伤害倍率（的2倍）的[格挡之力]」，
**不定义「本次攻击」是「一段」还是「一次出手的合计总量」**，所以这是口径选择而不是官方定案。
现有数据净向「每段」（`docs/research/2026-11-06-多段倍率补丁-实现.md` §5：`block_power` 5765/5850 →
5775/5865、`immune` 6365/6397 → 6378/6397，唯一净退 `new-10-05-nmn-vs-sbn` −3），但那是**回放同步**
读数、不是机制证据 ⇒ T1（`docs/research/2026-11-09-第十七轮-官方口径审计.md` §4.2）裁定证据不足、
本轮**不实施**「总倍率」档（属主人待裁定项 R3），只把现状口径写成定案并加锁。
本文件的三条锁在「按名义总倍率」的实现下会红（数值见各用例），切换判据见
`docs/research/2026-11-09-第十七轮-引擎机制-实现说明.md` §3。

数值口径：`make_unit` 默认超物攻 600、对手超物防 100 ⇒ 100% 单段 = 500 伤害。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def make_engine(block_power=1000, immune_power=False):
    unit = make_unit(1, 2, 0, hp=10 ** 7)
    units = [make_unit(0, 1, 0, hp=10 ** 7), unit]
    engine = Engine(make_input(units), {})
    engine.halt_on_end = False
    engine.begin()
    engine.add_counter("1:2", "格挡之力", block_power, "测试")
    if immune_power:
        engine.add_status("1:2", Status("免疫之力", "测试", tags=("正面",)), "测试")
    return engine


def attack(engine, multiplier, split_total, segments, applied=None):
    """一次出手分 segments 段打同一目标，每段倍率 = split_total / segments。"""
    skill = {"id": 999, "multiplier": multiplier, "split_total": split_total,
             "count": segments, "clauses": []}
    targets = ["1:2"] * segments
    return engine.execute(engine.units["0:1"], "other", skill, targets=targets,
                          judgments=[{"critical": False, "block": False} for _ in targets],
                          applied=applied or [int(500 * multiplier)] * segments, target_count=1)


def test_three_segments_of_a_900_total_charge_300_each():
    """3 段/1 目标合计 900% ⇒ 每段 300%：门槛 300 点、三段共扣 900 点。

    「按名义总倍率」会每段扣 900 点（第一段就把 1000 点扣到 100、后两段无点可扣），断言会红。
    """
    engine = make_engine(block_power=1000)

    attack(engine, multiplier=3.0, split_total=9.0, segments=3)

    assert engine.counter("1:2", "格挡之力") == 100          # 1000 − 3×300
    assert len([e for e in engine.log if e.get("type") == "伤害"]) == 3


def test_two_segments_of_a_900_total_threshold_and_immune_cost():
    """2 段/1 目标合计 900% ⇒ 每段 450%：格挡门槛 450 点、[免疫之力]兑换 900 点。

    「按名义总倍率」兑换要 1800 点（1000 点不够 ⇒ 不兑换），[免疫之力] 事件会消失 ⇒ 本用例会红。
    """
    engine = make_engine(block_power=1000, immune_power=True)

    attack(engine, multiplier=4.5, split_total=9.0, segments=2)

    exchanges = [e for e in engine.log if e.get("type") == "效果" and e.get("effect") == "免疫之力"]
    assert len(exchanges) == 1
    assert exchanges[0]["cost"] == 900                       # round(4.5 × 200)
    assert engine.counter("1:2", "格挡之力") == 100          # 只兑换一次、不再扣格挡点


def test_single_segment_charges_the_same_total_but_has_a_steeper_threshold():
    """单段 900% 与 3 段 900% 的总扣点相等（900 点），但**单段门槛**不同（900 vs 300）。

    800 点格挡之力时：单段 900% 一点都扣不动（门槛 900），3 段 300% 能扣前两段 600 点。
    「按名义总倍率」下两者都扣不动 800 点，第一条断言会红。
    """
    single = make_engine(block_power=800)
    attack(single, multiplier=9.0, split_total=9.0, segments=1)
    three = make_engine(block_power=800)
    attack(three, multiplier=3.0, split_total=9.0, segments=3)

    assert single.counter("1:2", "格挡之力") == 800          # 900 > 800：不扣、也不格挡
    assert three.counter("1:2", "格挡之力") == 200           # 800 − 300 − 300，第三段 200 < 300
