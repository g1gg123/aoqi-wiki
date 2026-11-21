"""L6 12 场真机实证落地的防回归锁（2026-11-22）。

口径与证据
- [灵力枷锁]：`l6-02-double-lock-stack`（`44568031309` / `44568042208`，2/2 逐位一致）
  R0 右阵 7185+6575 开战连挂 2 份给左阵白板（抵抗 0），R1 `#06` `ses=-1`、R2 `#14` `ses=-1`
  且 `cn.ad=['0_40099_1']`、R3 `#22` `ses=1` 正常出手 ⇒ **按份独立存储与消耗**：一次跳过只吃 1 份
  （证伪合并/刷新）。持枷锁触发[死亡复生]后保留、复生后下一次出手照常跳过：`l6-03-lock-revive`
  （`44568056189`/`44568062001`）R1 `#05` 7683 击杀 7266 触发 `ab_hps=-1_3842847_2`，紧接 `#06`
  `7266` `ses=-1` + `cn.ad=['0_40099_2']`、`avg=130` 不变。
- 抵抗 264 门槛：`l6-01-resist-double-lock`（`44567992093`/`44568014077`）第 1 把锁被抵消、第 2 把
  点数耗尽挂上；第 18 轮 `j9-lock-resist264` 反向对照（够则两次挂锁 0 被锁）。
- [超杀封印]：气势按普攻增长、不清零（`l6-04` R1 `#13` 7396 在 `avg=130` 下 `107396`）；
  `l6-06-seal-6371-n2`（`44568124587`/`44568136300`）R1 `#01→#02` 与 R3 `#07→#08` 两次超杀各封 1 次，
  R2/R4/R5+ 正常超杀 ⇒ 「持续 1 回合，可触发 2 次」= `limit.per_battle=2` + 每次发放只挡 1 次出手。
"""
from aoqi_sim.effects import apply_effect
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin
from aoqi_sim.status import PIECE_WISE, Status, StatusBook
from tests.sim.simbuild import make_input, make_unit

SHACKLE = "灵力枷锁"
SEAL = "超杀封印"


def duel(units=None, **scene):
    units = units or [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    engine = Engine(make_input(units, **scene), {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def grant(engine, uid, name=SHACKLE, left=1, source="测试", tags=("灵初", "负面")):
    return engine.add_status(uid, Status(name, source, tags=tags,
                                         duration={"unit": "出手", "left": left}), source)


def pieces(engine, uid, name=SHACKLE):
    return engine.statuses.get_all(uid, name)


def events(engine, type_, **conds):
    return [event for event in engine.log if event.get("type") == type_
            and all(event.get(key) == value for key, value in conds.items())]


# ---------------------------------------------------------------- 1. 灵力枷锁按份叠加（L6-02）


def test_shackle_piecewise_stacks_skip_twice():
    """L6-02 Q3-a（A，2/2）：开战挂 2 份 → 跳过 2 次 → 第 3 次正常出手，每次只吃 1 份。

    实证 `l6-02`：R1 `#06` `ses=-1`、R2 `#14` `ses=-1` + `cn.ad=['0_40099_1']`、R3 `#22` `ses=1`。
    """
    engine = duel([make_unit(0, 1, 0, hp=10 ** 7), make_unit(1, 2, 0, hp=10 ** 7)])
    target = "1:2"
    grant(engine, target)
    grant(engine, target)
    assert len(pieces(engine, target)) == 2
    assert [s.duration["left"] for s in pieces(engine, target)] == [1, 1]

    engine._play_round(1)
    assert len(events(engine, "跳过出手", unit=target, reason=SHACKLE)) == 1
    assert len(pieces(engine, target)) == 1           # 只消耗最早 1 份（改前会被合并成 1 份）
    assert not any(event.get("type") == "出手" and event.get("actor") == target
                   for event in engine.log)

    engine._play_round(2)
    assert len(events(engine, "跳过出手", unit=target, reason=SHACKLE)) == 2
    assert pieces(engine, target) == []

    engine._play_round(3)
    assert any(event.get("type") == "出手" and event.get("actor") == target
               and event.get("round") == 3 for event in engine.log)


def test_shackle_pieces_stored_separately_in_status_book():
    """按份建模的存储锁：两次 add 各存一份，一次「出手」tick 只吃一份（含剩余次数各自保留）。"""
    book = StatusBook()
    for left in (1, 2):
        outcome = book.add("u", Status(SHACKLE, "s", tags=("灵初", "负面"),
                                       duration={"unit": "出手", "left": left}))
        assert outcome == ("added", SHACKLE)
    found = book.get_all("u", SHACKLE)
    assert len(found) == 2 and [s.duration["left"] for s in found] == [1, 2]
    assert SHACKLE in PIECE_WISE and "免伤" in PIECE_WISE

    assert book.tick("u", "出手") == [SHACKLE]
    assert [s.duration["left"] for s in book.get_all("u", SHACKLE)] == [2]
    assert book.tick("u", "出手") == [] and [s.duration["left"] for s in book.get_all("u", SHACKLE)] == [1]
    assert book.tick("u", "出手") == [SHACKLE] and not book.has("u", SHACKLE)


def test_super_seal_is_not_piecewise():
    """边界锁：[超杀封印] 仍按同名合并（不是按份），本次改建只放开[灵力枷锁]。"""
    book = StatusBook()
    for _ in range(2):
        book.add("u", Status(SEAL, "s", tags=("灵初", "负面"),
                             duration={"unit": "出手", "left": 1}))
    found = book.get_all("u", SEAL)
    assert len(found) == 1 and found[0].duration == {"unit": "出手", "left": 1}
    assert SEAL not in PIECE_WISE


# ---------------------------------------------------------------- 2. 死亡复生保留枷锁（L6-03）


def test_shackle_preserved_after_death_revive():
    """L6-03 Q3-b（A，2/2）：持[灵力枷锁]被击杀触发[死亡复生·100%]后保留枷锁，下一次出手照常跳过。"""
    engine = duel([make_unit(0, 1, 4, hp=10 ** 7), make_unit(1, 2, 0, hp=3842847)])
    target = "1:2"
    engine.add_status(target, Status("死亡复生", "测试", charges=1, params={"hp_rate": 1.0}), "测试")
    grant(engine, target)
    engine.units[target].vigour = 130

    engine.destroy("0:1", target, 5_000_000, "致命")
    unit = engine.units[target]
    assert unit.alive is True and unit.hp == 3842847   # 复生按 100% 基础生命
    assert unit.vigour == 130                          # 气势不变
    assert len(pieces(engine, target)) == 1            # 枷锁严格保留

    engine._play_round(1)
    skipped = events(engine, "跳过出手", unit=target)
    assert len(skipped) == 1 and skipped[0]["reason"] == SHACKLE
    assert pieces(engine, target) == []


# ---------------------------------------------------------------- 3. 抵抗之力 264 门槛（L6-01）


def test_shackle_resist_264_threshold_negates_or_applies():
    """L6-01 Q1（A）：抵抗 264 抵消第 1 把锁，同回合第 2 把点数不足挂上并跳过，下一大回合回满再抵消。"""
    target = make_unit(1, 2, 0, hp=10 ** 7)
    target["panel"]["抵抗之力"] = 264
    engine = duel([make_unit(0, 1, 0), target])
    effect = {"effect": "加状态", "name": SHACKLE, "tags": ["灵初", "负面"],
              "duration": {"unit": "出手", "left": 1},
              "cost": {"kind": "抵抗之力", "value": 264}}
    ctx = {"owner": engine.units["0:1"], "team": 0}

    apply_effect(engine, effect, ["1:2"], ctx, "测试")        # 够 ⇒ 「令该效果无效」
    assert not engine.statuses.has("1:2", SHACKLE)
    assert engine.powers[("1:2", "抵抗之力")] == 0

    apply_effect(engine, effect, ["1:2"], ctx, "测试")        # 不够 ⇒ 照常挂上
    assert len(pieces(engine, "1:2")) == 1
    assert engine.powers[("1:2", "抵抗之力")] == 0            # 付不起不扣点
    paid = [event for event in engine.log if event.get("type") == "消耗"
            and event.get("what") == "抵抗之力"]
    assert [event["paid"] for event in paid] == [True, False]

    assert engine._skip_action("1:2") is True
    assert not engine.statuses.has("1:2", SHACKLE)

    engine.begin_round(2)                                     # 抵抗之力每大回合回满
    assert engine.powers[("1:2", "抵抗之力")] == 264
    apply_effect(engine, effect, ["1:2"], ctx, "测试")
    assert not engine.statuses.has("1:2", SHACKLE)


# ---------------------------------------------------------------- 4. 超杀封印（L6-04 / l6-06）


def test_super_seal_forces_normal_and_keeps_vigour():
    """L6-04 / L6-05（A）：满气势持[超杀封印]改放普攻，气势按普攻增长且不清零，出手后封印到期。

    `l6-04` R1 `#13`：6699 封 7396 → `#13` 在 `avg=130` 下被迫放 `107396`（普攻）且 `avg=130` 不归零；
    `l6-05` R2–R6 `6532` 连续挡下、气势不归零。本锁用 130 起手（BASE_VIGOUR 50 + 起始气势 80）。
    """
    engine = duel([make_unit(0, 1, 0, hp=10 ** 7), make_unit(1, 2, 0, hp=10 ** 7, start_vigour=80)],
                  challenger=1)                              # 右阵先手：右阵出手前不会被受击加气
    target = "1:2"
    assert engine.units[target].vigour == 130
    grant(engine, target, name=SEAL, tags=("灵初", "负面"))
    engine._play_round(1)

    acted = [event for event in engine.log if event.get("type") == "出手" and event.get("actor") == target]
    assert acted and acted[0]["kind"] == "normal"
    assert [event for event in engine.log if event.get("type") == "效果"
            and event.get("effect") == SEAL]
    vigour = [event for event in engine.log if event.get("type") == "气势" and event.get("unit") == target]
    assert [(event["before"], event["after"]) for event in vigour][0] == (130, 180)
    assert all(event["after"] != 0 for event in vigour)
    assert not engine.statuses.has(target, SEAL)

    engine._play_round(2)                                     # 封印到期后照常放超杀
    acted = [event for event in engine.log if event.get("type") == "出手"
             and event.get("actor") == target and event.get("round") == 2]
    assert acted and acted[0]["kind"] == "ultimate"


def test_super_seal_per_battle_limit_two_charges():
    """L6-06 Q2（A）：206371「持续 1 回合，可触发 2 次」= 整场限触发 2 次、每次只挡 1 次出手。"""
    plugin = load_plugin({
        "id": "p",
        "name": "6371 永业归初",
        "status": "待验证",
        "triggers": [{
            "when": "出手结算后",
            "if": {"actor.is_owner": True},
            "target": "敌阵首位",
            "limit": {"per_battle": 2},
            "do": [{"effect": "加状态", "name": SEAL, "tags": ["灵初", "负面"], "max_stacks": 1,
                    "duration": {"unit": "出手", "left": 1}}],
        }],
    })
    actor = make_unit(0, 1, 0, hp=10 ** 7, plugins=["p"])
    target = make_unit(1, 2, 0, hp=10 ** 7, start_vigour=130)
    engine = Engine(make_input([actor, target]), {"p": plugin}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()

    for index in range(3):
        engine.execute(engine.units["0:1"], "ultimate",
                       engine.units["0:1"].spec["skills"]["ultimate"])
        assert len(events(engine, "状态", unit="1:2", name=SEAL)) == min(index + 1, 2)
        if index < 2:
            assert engine.statuses.has("1:2", SEAL)
            assert engine.choose_kind(engine.units["1:2"]) == "normal"   # 封住这次超杀
            engine.execute(engine.units["1:2"], "normal",
                           engine.units["1:2"].spec["skills"]["normal"])
            assert not engine.statuses.has("1:2", SEAL)                  # 出手后到期
        else:
            assert not engine.statuses.has("1:2", SEAL)                  # 第 3 次不再触发
            assert engine.choose_kind(engine.units["1:2"]) == "ultimate"


# ---------------------------------------------------------------- 5. 免疫无法行动（按份只吃 1 份）


def test_shackle_immune_no_action_consumes_one_piece():
    """共享口径锁：持[免疫无法行动]时不跳过出手，且同一次完整出手只消耗 1 份[灵力枷锁]。"""
    engine = duel([make_unit(0, 1, 0, hp=10 ** 7), make_unit(1, 2, 0, hp=10 ** 7)])
    target = "1:2"
    grant(engine, target)
    grant(engine, target)
    engine.add_status(target, Status("免疫无法行动", "测试"), "测试")

    engine._play_round(1)
    assert not events(engine, "跳过出手", unit=target)
    assert events(engine, "免疫", unit=target, what=SHACKLE)
    assert any(event.get("type") == "出手" and event.get("actor") == target for event in engine.log)
    assert len(pieces(engine, target)) == 1                     # 只吃 1 份（不是两份一起吃光）

    engine._play_round(2)
    assert not events(engine, "跳过出手", unit=target) and pieces(engine, target) == []
    engine._play_round(3)
    assert any(event.get("type") == "出手" and event.get("actor") == target
               and event.get("round") == 3 for event in engine.log)
