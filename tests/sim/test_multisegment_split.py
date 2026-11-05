"""「合计造成 N%」按段平分：重放路径（applied 不为 None）段数多于目标数时分母取段数。

定案依据：`docs/research/2026-11-05-7580缺口-判读.md` §5.2（1 个目标 1 段 = 全额 900%，同一目标 2 段
= 每段 450%）与 f21-f3-c #13/#22（1 个目标 2 段，各约 450%）；补丁实现见
`docs/research/2026-11-06-多段倍率补丁-实现.md`。

数值口径：`make_unit` 默认超物攻 600、对手超物防 100 ⇒ 倍率 100% 的单段伤害是 500，
所以 900% = 4500、450% = 2250、300% = 1500。
"""
import pytest

from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit

SKILL = {"id": 999, "multiplier": 3.0, "split_total": 9.0, "count": 3, "clauses": []}


def kinds(log, t):
    return [e for e in log if e["type"] == t]


def make_engine(enemy_count=1, hp=10 ** 6):
    units = [make_unit(0, 1, 0, hp=hp)] + [
        make_unit(1, fid, slot, hp=hp) for slot, fid in enumerate(range(2, 2 + enemy_count))]
    engine = Engine(make_input(units), {})
    engine.begin()
    return engine


def replay_attack(engine, targets, applied, target_count, skill=None):
    """按重放口径出手：targets 是逐段的目标（同一目标可重复），applied 是每段的战报值。"""
    return engine.execute(
        engine.units["0:1"], "other", dict(skill or SKILL), targets=list(targets),
        judgments=[{"critical": False, "block": False} for _ in targets],
        applied=list(applied), target_count=target_count)


def test_replay_one_target_two_segments_splits_the_total_in_half():
    """1 个目标 2 段：合计 900% 按段平分 ⇒ 每段 450%（f21-f3-c #13/#22 的形状）。"""
    engine = make_engine(1)

    predicted = replay_attack(engine, ["1:2", "1:2"], [2250, 2250], 1)

    assert predicted == [2250, 2250]
    assert [event["value"] for event in kinds(engine.log, "伤害")] == [2250, 2250]
    assert engine.units["1:2"].hp == 10 ** 6 - 4500


def test_replay_one_target_one_segment_keeps_the_full_total():
    """1 个目标 1 段：900% 是总伤害，单段承担全额（r9-7580 的 112 条样本就是这一档）。"""
    engine = make_engine(1)

    predicted = replay_attack(engine, ["1:2"], [4500], 1)

    assert predicted == [4500]


def test_replay_three_targets_one_segment_each_keeps_a_third_each():
    """3 个目标各 1 段：每段 300%（分母 3 = 目标数 = 段数，与改前一致）。"""
    engine = make_engine(3)

    predicted = replay_attack(engine, ["1:2", "1:3", "1:4"], [1500, 1500, 1500], 3)

    assert predicted == [1500, 1500, 1500]


def test_replay_same_target_twice_on_two_targets_splits_by_segments():
    """2 个目标各 2 段（段数 4 > 目标数 2）：分母取 4 ⇒ 每段 225%。"""
    engine = make_engine(2)

    predicted = replay_attack(engine, ["1:2", "1:2", "1:3", "1:3"], [1125] * 4, 2)

    assert predicted == [1125, 1125, 1125, 1125]


def test_replay_segments_fewer_than_targets_keeps_the_reported_target_count():
    """段数不多于目标数时保持原分母（2 段 / 战报 3 个目标 ⇒ 每段 300%），不写死段数。"""
    engine = make_engine(2)

    predicted = replay_attack(engine, ["1:2", "1:3"], [1500, 1500], 3)

    assert predicted == [1500, 1500]


def test_replay_does_not_rewrite_current_target_count():
    """分母改写只作用于倍率：current_target_count 仍是战报里的受击目标数（1），不是段数（3）。"""
    engine = make_engine(1)

    predicted = replay_attack(engine, ["1:2", "1:2", "1:2"], [1500, 1500, 1500], 1)

    assert predicted == [1500, 1500, 1500]
    assert engine.current_target_count == 1
    assert engine.current_targets == ["1:2", "1:2", "1:2"]


def test_non_replay_path_ignores_the_segment_count():
    """非重放（applied 为 None）不吃这条改写：给了 target_count 就仍按它当分母（独立模拟口径不变）。"""
    engine = make_engine(2)

    predicted = engine.execute(engine.units["0:1"], "other", dict(SKILL),
                               targets=["1:2", "1:2"], target_count=1)

    assert predicted == [4500, 4500]


def test_non_replay_auto_targeting_still_splits_by_targets():
    """非重放且不传 target_count：分母仍是 targets 数量（2 个目标 ⇒ 每段 450%），与改前一致。"""
    engine = make_engine(2)

    predicted = engine.execute(engine.units["0:1"], "other", dict(SKILL), targets=["1:2", "1:3"])

    assert predicted == [2250, 2250]


def test_skill_without_split_total_is_unchanged():
    """没有 split_total 的技能不受影响：倍率仍取 skill["multiplier"]（300%），段数不参与。"""
    engine = make_engine(1)
    skill = {"id": 998, "multiplier": 3.0, "count": 3, "clauses": []}

    predicted = replay_attack(engine, ["1:2", "1:2"], [1500, 1500], 1, skill=skill)

    assert predicted == [1500, 1500]


def test_placeholder_segment_with_zero_target_count_counts_as_one_segment():
    """免疫/闪避段（战报没有带伤害字段的目标 ⇒ 分母 0、段数按 1 段兜底）：按 1 段处理，单段承担全额。

    这类段的战报值是 0（免疫/闪避），倍率只影响预测值与「免疫之力/格挡之力」的消耗阈值，
    所以按「1 个目标 1 段 = 全额」给 900%，不当成未知倍率。
    """
    engine = make_engine(1)

    predicted = replay_attack(engine, ["1:2"], [0], 0)

    assert predicted == [4500]
    events = kinds(engine.log, "伤害")
    assert [event["predicted"] for event in events] == [4500]
    assert [event["value"] for event in events] == [0]        # 扣血仍按战报值 0


@pytest.mark.parametrize("target_count", [0, None])
def test_empty_targets_on_replay_path_do_not_divide_by_zero(target_count):
    """没有目标时分母是 0：不除零，倍率记未知 None，返回空预测。"""
    engine = make_engine(1)

    predicted = engine.execute(engine.units["0:1"], "other", dict(SKILL), targets=[], applied=[],
                               target_count=target_count)

    assert predicted == []
    assert kinds(engine.log, "伤害") == []
