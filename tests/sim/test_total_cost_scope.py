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


# ---------------------------------------------------------------------------
# 2026-11-09 第十八轮 T2：三条**边界**锁（原来三条是「典型形态」，这三条钉住退化与余量）
# ---------------------------------------------------------------------------


def test_immune_exchange_insufficient_points_falls_back_to_block():
    """**边界①：兑换点数不足** —— 每段 450% 时兑换要 900 点、格挡只要 450 点，800 点时只能格挡。

    2 段/1 目标合计 900% ⇒ 每段 450%。800 点格挡之力：
    - [免疫之力] 兑换门槛 900 > 800 ⇒ **不兑换**（没有「效果 免疫之力」事件、没有[免疫]状态）；
    - 退化成格挡：第 1 段 800 ≥ 450 扣 450；第 2 段 350 < 450 扣不动。
    ⇒ 余额 350。**「按名义总倍率」档**（兑换 1800、格挡门槛 900）下两段都够不着，余额会是 800
    且不产生任何「计数 格挡之力」事件 ⇒ 本用例的双向断言都会红。
    """
    engine = make_engine(block_power=800, immune_power=True)

    attack(engine, multiplier=4.5, split_total=9.0, segments=2)

    exchanges = [e for e in engine.log if e.get("type") == "效果" and e.get("effect") == "免疫之力"]
    assert exchanges == []                                    # 900 > 800：兑换不成立
    assert not engine.statuses.has("1:2", "免疫")
    spent = [e for e in engine.log if e.get("type") == "计数" and e.get("name") == "格挡之力"
             and e.get("source") == "格挡"]
    assert len(spent) == 1                                    # 只有一段扣得动
    assert engine.counter("1:2", "格挡之力") == 350           # 800 − 450


def test_immune_exchange_is_a_knife_edge_at_the_threshold():
    """**边界①的刀口**：899 点差 1 点不兑换、900 点整点兑换（门槛是 `≥` 不是 `>`）。

    「差 1 点」那一侧同时钉住回退方向：没兑换时仍按每段 450 点走格挡扣点（899 − 450 = 449）。
    """
    short = make_engine(block_power=899, immune_power=True)
    attack(short, multiplier=4.5, split_total=9.0, segments=2)
    assert not [e for e in short.log if e.get("effect") == "免疫之力"]
    assert short.counter("1:2", "格挡之力") == 449            # 899 − round(4.5×100)

    exact = make_engine(block_power=900, immune_power=True)
    attack(exact, multiplier=4.5, split_total=9.0, segments=2)
    got = [e for e in exact.log if e.get("effect") == "免疫之力"]
    assert [e["cost"] for e in got] == [900]                  # round(4.5 × 200)
    assert exact.counter("1:2", "格挡之力") == 0              # 兑换后不再扣格挡点


def test_five_segments_interleave_immune_exchange_and_block_threshold():
    """**边界②：≥3 段 × 门槛** —— 5 段/1 目标合计 1000% ⇒ 每段 200%，1300 点格挡之力。

    逐段（每段兑换门槛 400、格挡门槛 200）：
    1. 兑换 400 → 900（兑换成功的段不再扣格挡点）
    2. 兑换 400 → 500
    3. 兑换 400 → 100
    4. 100 < 400 不兑换；格挡门槛 200 > 100 ⇒ 也扣不动
    5. 同上
    ⇒ 兑换 **3 次**、余额 **100**。**「按名义总倍率」档**（兑换 2000、格挡门槛 1000）下
    第 1 段会扣 1000 到 300、之后扣不动 ⇒ 兑换 0 次、余额 300，本用例两条断言都会红。
    """
    engine = make_engine(block_power=1300, immune_power=True)

    attack(engine, multiplier=2.0, split_total=10.0, segments=5)

    exchanges = [e for e in engine.log if e.get("type") == "效果" and e.get("effect") == "免疫之力"]
    assert [e["cost"] for e in exchanges] == [400, 400, 400]   # 只有前三段点位够
    assert [e["segment"] for e in exchanges] == [1, 2, 3]
    assert engine.counter("1:2", "格挡之力") == 100


def test_single_segment_degenerates_and_cannot_discriminate():
    """**边界③：单段退化** —— 单段 900% 时「每段倍率」= 「名义总倍率」，两档口径**同值**。

    这条锁的是「退化形态不能当口径判据」这个事实本身：兑换 1800（= round(9×200)）、
    余额 2000 − 1800 = 200。谁把每段算法换成名义总倍率，本用例都**不会红**（这是有意的），
    但它钉住退化的行为（1800 而非 100），防止「退化时期望值也跟着漂」。
    """
    engine = make_engine(block_power=2000, immune_power=True)

    attack(engine, multiplier=9.0, split_total=9.0, segments=1)

    exchanges = [e for e in engine.log if e.get("type") == "效果" and e.get("effect") == "免疫之力"]
    assert [e["cost"] for e in exchanges] == [1800]            # 与「名义总倍率」档同值
    assert engine.counter("1:2", "格挡之力") == 200
    # 门槛下限 100：9 层[神命启示]时 900 − 900 = 0 → 截到 100（不是 0、也不是负数）
    floor_engine = make_engine(block_power=1000, immune_power=True)
    floor_engine.add_status("1:2", Status("神命启示", "测试", tags=("正面",), stacks=20), "测试")
    attack(floor_engine, multiplier=9.0, split_total=9.0, segments=1)
    floors = [e for e in floor_engine.log if e.get("effect") == "免疫之力"]
    assert [e["cost"] for e in floors] == [100]


# ---------------------------------------------------------------------------
# 2026-11-15 eng-guards：**不注入判定**的独立模拟锁
# ---------------------------------------------------------------------------
# 上面 7 条都走 attack() → execute(judgments=..., applied=...)，strike() 会把
# `injected=True` 写进判定，engine.py 三处 `not j["injected"]` 的格挡之力门槛分支
# 从未执行（只是重放同步路径在覆盖结果）。下面三条不传 judgments / decision /
# applied，让引擎原生判定与原生伤害结算，逐段验证门槛用的是**分摊后的每段倍率**。
#
# 注意：不传 target_count —— 独立模拟里 targets 的段数就是 split_total 的分母
# （engine.py: `denominator = len(targets) if target_count is None else target_count`）。
# 若照 attack() 传 target_count=1，3 段会被当成「1 个目标分 3 倍」，每段都是名义总倍率。


def attack_native(engine, multiplier, split_total, segments):
    """一次出手分 segments 段打同一目标；判定、伤害、扣点全部由引擎原生计算。"""
    skill = {"id": 999, "multiplier": multiplier, "split_total": split_total,
             "count": segments, "clauses": []}
    targets = ["1:2"] * segments
    return engine.execute(engine.units["0:1"], "other", skill, targets=targets)


def native_hits(engine):
    """取本次出手的伤害事件，并确认它们都走的是非注入判定。"""
    hits = [e for e in engine.log if e.get("type") == "伤害"]
    assert all(e.get("injected") is False for e in hits), hits
    return hits


def test_native_block_threshold_uses_per_segment_multiplier_400_pool():
    """用例 A：400 点池、3 段各 100% ⇒ 门槛 100，逐段 400/300/200 都够，三段全格挡。

    若门槛被变异成名义总倍率 3.0（300 点）：第 1 段 400 ≥ 300、扣 100 剩 300；
    第 2 段 300 ≥ 300、扣 100 剩 200；第 3 段 200 < 300 ⇒ 格挡结果变成
    [True, True, False]（第 3 段仍会按「点数够就自动消耗」扣 100，但格挡断言已经不同）。
    本用例不注入判定，直接钉住 engine.py 三处 `not j["injected"]` 的门槛分支。
    """
    engine = make_engine(block_power=400)

    attack_native(engine, multiplier=1.0, split_total=3.0, segments=3)

    hits = native_hits(engine)
    assert len(hits) == 3
    assert [e["segment"] for e in hits] == [1, 2, 3]
    assert engine.current_action_multiplier == 1.0
    assert [e["block"] for e in hits] == [True, True, True]
    assert engine.counter("1:2", "格挡之力") == 100


def test_native_block_threshold_uses_per_segment_multiplier_1000_pool():
    """用例 B-1000：1000 点池、3 段各 300% ⇒ 门槛 300，三段全格挡、余额 100。

    若门槛被变异成名义总倍率 9.0（900）：第 1 段 1000 ≥ 900 后扣 300 剩 700，
    第 2/3 段 700、400 都 < 900 ⇒ 格挡结果变成 [True, False, False]（扣点仍按
    「点数够就自动消耗」继续，但格挡断言已经 fail）。
    """
    engine = make_engine(block_power=1000)

    attack_native(engine, multiplier=3.0, split_total=9.0, segments=3)

    hits = native_hits(engine)
    assert len(hits) == 3
    assert [e["segment"] for e in hits] == [1, 2, 3]
    assert engine.current_action_multiplier == 3.0
    assert [e["block"] for e in hits] == [True, True, True]
    assert engine.counter("1:2", "格挡之力") == 100


def test_native_block_threshold_stops_at_third_segment_800_pool():
    """用例 B-800：800 点池、3 段各 300% ⇒ 前两段格挡 [True, True, False]、余额 200。

    若门槛被变异成名义总倍率 9.0（900）：三段都是 800/500/200 < 900 ⇒
    格挡结果变成 [False, False, False]（扣点仍按「点数够就自动消耗」继续，
    但格挡断言已经 fail）。
    """
    engine = make_engine(block_power=800)

    attack_native(engine, multiplier=3.0, split_total=9.0, segments=3)

    hits = native_hits(engine)
    assert len(hits) == 3
    assert [e["segment"] for e in hits] == [1, 2, 3]
    assert engine.current_action_multiplier == 3.0
    assert [e["block"] for e in hits] == [True, True, False]
    assert engine.counter("1:2", "格挡之力") == 200

