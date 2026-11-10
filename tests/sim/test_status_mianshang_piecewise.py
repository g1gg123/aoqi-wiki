"""同源多份[免伤]：按份存储、按份消耗（L3-叠加 Q1a，A−；第十九轮 2026-11-10 改）。

口径与证据
- 官方词条[免伤]「受到的攻击伤害降为0」，状态时长写成「持续1次受击」（`plugins/entries/免伤.json`）。
- 真实试用 `l3fin-s1-1` / `l3fin-s1-3`（开组）：7213 开战给契约 7238 两份[免伤]，战报 rec9、rec11 两次
  独立受击都是 0 伤害（`tmp/l3-next/stack-shared-final-analysis.md` §2.1）⇒ 两份独立、各挡一次；关组
  `l3ss-s1-off-1` 只有 1 份时第二次受击掉血。
- 改前引擎的合并（层数/次数相加 + 持续时间取长）把两份并成一份：第一次受击就把整份吃掉、第二次受击掉血，
  与本轮定案不符。改后两份各存一份、各自计时，一次「受击」/「受到攻击」只吃掉一份（先获得的先用）——
  这是本轮**唯一**的行为改动，其余同名状态（[免疫]、无极灵力…）仍按原规则合并（最后一个用例钉住）。
"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.status import PIECE_WISE, Status, StatusBook
from tests.sim.simbuild import make_input, make_unit

MIANSHANG = "免伤"


def make_engine(units=None, **scene):
    units = units or [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    engine = Engine(make_input(units, **scene), {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def grant(engine, uid, name=MIANSHANG, left=1, source="测试"):
    return engine.add_status(uid, Status(name, source, tags=("正面",),
                                         duration={"unit": "受击", "left": left}), source)


def pieces(engine, uid, name=MIANSHANG):
    """该单位身上该名字的份数（改后多份各自成实例）。"""
    return engine.statuses.get_all(uid, name)


def lefts(engine, uid, name=MIANSHANG):
    return [s.duration["left"] for s in pieces(engine, uid, name)]


def attack(engine, targets, judgments=None):
    """一次出手（targets 逐段；同一目标重复 = 多段）。返回本段预测伤害列表。"""
    judgments = judgments or [{"critical": False, "block": False} for _ in targets]
    return engine.execute(engine.units["0:1"], "normal", {"id": 101, "multiplier": 1.0},
                          targets=list(targets), judgments=judgments)


def last_hit(engine):
    return [event for event in engine.log if event.get("type") == "伤害"][-1]


def test_two_pieces_each_block_one_hit():
    """两份同源[免伤]：第一次受击只消耗一份、第二份仍在，第二次受击仍被挡下（Q1a 的最小形态）。"""
    engine = make_engine()
    target = engine.units["1:2"].uid
    grant(engine, target)
    grant(engine, target)
    assert len(pieces(engine, target)) == 2 and lefts(engine, target) == [1, 1]

    attack(engine, [target])
    assert last_hit(engine)["nullified"] is True and last_hit(engine)["predicted"] == 0
    assert len(pieces(engine, target)) == 1          # 只吃掉一份（改前这里是 0）

    attack(engine, [target])
    assert last_hit(engine)["nullified"] is True     # 第二次受击照样被挡下（改前这里掉血）
    assert pieces(engine, target) == []

    attack(engine, [target])
    assert last_hit(engine)["nullified"] is False and last_hit(engine)["predicted"] > 0


def test_pieces_keep_their_own_duration():
    """两份时长不同：各自持有剩余次数，逐份消耗；不是合并成 max 后一起到期。"""
    engine = make_engine()
    target = engine.units["1:2"].uid
    grant(engine, target, left=1)
    grant(engine, target, left=2)
    assert lefts(engine, target) == [1, 2]

    attack(engine, [target])                         # 先获得（剩 1 次）的那份先用掉
    assert lefts(engine, target) == [2]
    assert pieces(engine, target)[0].duration == {"unit": "受击", "left": 2}

    attack(engine, [target])
    assert lefts(engine, target) == [1] and last_hit(engine)["nullified"] is True

    attack(engine, [target])
    assert pieces(engine, target) == [] and last_hit(engine)["nullified"] is True
    # 3 次受击全被挡下；合并成「max(1,2)=2、两份层数相加」时只有 2 次


def test_flash_dodge_still_consumes_one_piece():
    """闪避也计 1 次受击 ⇒ 照常吃掉一份（现状锁，与 RULE_STATUS「免伤」/持续单位口径一致）。"""
    engine = make_engine()
    target = engine.units["1:2"].uid
    grant(engine, target)
    grant(engine, target)

    attack(engine, [target], judgments=[{"critical": False, "block": False, "dodge": True}])

    assert len(pieces(engine, target)) == 1


def test_immuned_hit_consumes_no_piece():
    """被[免疫]优先挡下的那次受击不消耗任何一份[免伤]（两份都留着）。"""
    engine = make_engine()
    target = engine.units["1:2"].uid
    grant(engine, target)
    grant(engine, target)
    grant(engine, target, name="免疫")

    attack(engine, [target])

    assert last_hit(engine)["immune"] is True
    assert len(pieces(engine, target)) == 2 and lefts(engine, target) == [1, 1]
    assert not engine.statuses.has(target, "免疫")   # 免疫自己照常消耗


def test_terminal_power_hit_consumes_no_piece():
    """[终湮灵力]绕过的那次受击不消耗任何一份[免伤]（两份都留着）。"""
    engine = make_engine()
    actor, target = engine.units["0:1"].uid, engine.units["1:2"].uid
    grant(engine, target)
    grant(engine, target)
    engine.add_status(actor, Status("终湮灵力", "测试", tags=("正面",)), "测试")

    attack(engine, [target])

    assert len(pieces(engine, target)) == 2 and lefts(engine, target) == [1, 1]


def test_single_piece_preserve_is_unchanged():
    """单份时的「被[免疫]挡下不消耗、闪避照常消耗」逐位不变（engine.py `_tick` 改成逐份挂起后的口径锁）。

    改前 `_tick` 只挂起首份；单份时「首份 = 全份」，所以这里在改前改后都必须是 2 → 1。
    """
    engine = make_engine()
    target = engine.units["1:2"].uid
    grant(engine, target, left=2)
    grant(engine, target, name="免疫")

    attack(engine, [target])                          # 免疫优先挡下
    assert lefts(engine, target) == [2]

    attack(engine, [target])                          # 这次真正由[免伤]挡下 → 吃掉一次
    assert lefts(engine, target) == [1] and last_hit(engine)["nullified"] is True


def test_pieces_are_not_merged_again():
    """防回归守卫：三份[免伤]必须是三个独立实例，`add` 每次都返回 added，不叠层也不取长。"""
    book = StatusBook()
    for left in (1, 3, 1):
        outcome = book.add("u", Status(MIANSHANG, "s", tags=("正面",),
                                       duration={"unit": "受击", "left": left}))
        assert outcome == ("added", MIANSHANG)
    found = book.get_all("u", MIANSHANG)
    assert [s.duration["left"] for s in found] == [1, 3, 1]
    assert [s.stacks for s in found] == [1, 1, 1]

    # 一次受击只吃一份，其余原样（含各自的剩余次数）
    assert book.tick("u", "受击") == [MIANSHANG]
    assert [s.duration["left"] for s in book.get_all("u", MIANSHANG)] == [3, 1]


def test_other_hit_statuses_still_merge():
    """边界锁：[免疫]（同样「持续1次受击」）仍按原规则合并成一份，别的状态不受本次改动影响。"""
    book = StatusBook()
    for _ in range(2):
        book.add("u", Status("免疫", "s", tags=("正面",), duration={"unit": "受击", "left": 1}))
    found = book.get_all("u", "免疫")
    assert len(found) == 1 and found[0].duration == {"unit": "受击", "left": 1}
    assert "免疫" not in PIECE_WISE and MIANSHANG in PIECE_WISE
