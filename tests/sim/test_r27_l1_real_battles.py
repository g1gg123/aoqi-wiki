# -*- coding: utf-8 -*-
"""r27 两批 L1 真机实验（r27-l1-remaining 23 场 + r27-l1-dodge-q1 12 场）实证回归锁。"""
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def _start_engine(units, **scene):
    engine = Engine(make_input(units, **scene), {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def test_r27_whiteboard_dodge_grants_zero_vigour():
    """L1-普攻受击超杀气势 Q1 后半（l1-dodge-wb-7268-1/2/3）：非灵初/白板真闪避气势 +0，命中 +50。"""
    attacker = make_unit(0, 1, 0, hp=10 ** 6, race_id=7602)
    wb = make_unit(1, 2, 0, hp=10 ** 8, race_id=166645, vigour=50)
    wb["panel"]["闪避率"] = 1.0
    engine = _start_engine([attacker, wb])

    # 未满 100 时真闪避：气势保持 50（+0）
    engine.strike("0:1", "1:2", 1.0, "测试闪避", judgment={"dodge": True, "critical": False, "block": False})
    assert engine.units["1:2"].vigour == 50

    # 100 态真闪避仍保持 100（+0），对照真命中从 50 -> 100（+50）
    engine.strike("0:1", "1:2", 1.0, "测试命中", judgment={"dodge": False, "critical": False, "block": False})
    assert engine.units["1:2"].vigour == 100
    engine.strike("0:1", "1:2", 1.0, "测试再闪", judgment={"dodge": True, "critical": False, "block": False})
    assert engine.units["1:2"].vigour == 100


def test_r27_dodge_triggers_generic_after_hit_and_target_skip():
    """L1-闪避灵力与战略闪避 Q2（l1-dodge-afterhit-6861-1/2/3）：真闪避触发通用「受击后」，挂隐身并使后继选目标跳格。"""
    u6861 = make_unit(0, 1, 3, hp=3573718, race_id=6861)
    u7397 = make_unit(1, 2, 0, hp=5055526, race_id=7397)
    u6761 = make_unit(1, 3, 1, hp=4216359, race_id=6761)
    engine = _start_engine([u6861, u7397, u6761])

    triggered = []

    def on_after_hit(api, ctx):
        if ctx["event_hit"].get("dodged") and not triggered:
            triggered.append(ctx["actor"].uid)
            api.add_status(ctx["actor"].uid, Status("隐身", "926861", tags=("正面",),
                                                    duration={"unit": "对方完整回合", "left": 8}), "926861")

    api = HandlerAPI(engine, "0:1")
    api.on("受击后", on_after_hit)
    engine.handler_bindings.append(api)

    # 闪避前 6861@(0,1) 默认选同排前排 7397@(0,0)
    assert engine.pick_target(engine.units["0:1"], {}) == "1:2"

    # 7397 攻击 6861 被闪避：仍触发通用「受击后」给 7397 挂[隐身]
    engine.strike("1:2", "0:1", 2.0, "测试闪避受击后",
                  judgment={"dodge": True, "critical": False, "block": False})
    assert triggered == ["1:2"]
    assert engine.statuses.has("1:2", "隐身")
    # 7397 隐身后 6861 下一次选目标跳过 7397@(0,0) 改打 6761@(1,0)
    assert engine.pick_target(engine.units["0:1"], {}) == "1:3"


def test_r27_block_power_one_time_pool_never_refills():
    """L1-格挡之力与免疫之力 Q1（l1-block-refill-100 & dagger）：开战池 948 跨大回合不恢复，耗尽后永不再格挡。"""
    attacker = make_unit(0, 1, 0, hp=10 ** 8, race_id=166645)
    defender = make_unit(1, 2, 0, hp=10 ** 8, race_id=7397)
    defender["panel"]["格挡率"] = 1.58
    defender["panel"]["闪避率"] = 0.0
    attacker["panel"]["破击率"] = 0.0
    attacker["panel"]["命中率"] = 1.0
    engine = _start_engine([attacker, defender])

    # 初始池 = floor(1.58 * 600) = 948
    assert engine.counter("1:2", "格挡之力") == 948

    # 前 9 次 100% 攻击全部格挡（948 -> 48），跨多个大回合也不回满或小额恢复
    blocks = []
    for rnd in range(1, 13):
        engine.round = rnd
        engine._refill_powers()
        engine.strike("0:1", "1:2", 1.0, "测试格挡")
        last_dmg = [e for e in engine.log if e.get("type") == "伤害"][-1]
        blocks.append(bool(last_dmg.get("block")))

    assert blocks[:9] == [True] * 9
    assert blocks[9:] == [False, False, False]
    assert engine.counter("1:2", "格挡之力") == 48


def test_r27_coordinated_dodge_orthogonal_4way_only():
    """L1-闪避灵力与战略闪避 Q1（r27-l1-dodge-q1）：[联袂闪避] 仅正交四向相邻（o-x/o-y）+500%，对角（diag）与不相邻（none）+0。"""
    for ally_slot, expected_bonus in ((1, 5.0), (3, 5.0), (4, 0.0), (7, 0.0)):
        u6940 = make_unit(0, 1, 0, hp=3618938, race_id=6940)
        u6917 = make_unit(0, 2, ally_slot, hp=3618938, race_id=6917)
        enemy = make_unit(1, 3, 0, hp=3618938, race_id=7261)
        engine = _start_engine([u6940, u6917, enemy], resources={"0": {"闪避灵力": {"value": 300}}, "1": {}})
        engine.add_status("0:1", Status("联袂闪避", "6940", tags=("正面",)), "6940")
        engine.add_status("0:2", Status("战略闪避", "6917", tags=("正面",)), "6917")
        assert engine._dodge_bonus(engine.units["0:1"]) == expected_bonus, f"slot={ally_slot}"
