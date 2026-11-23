"""梦蝶华舞·潘多拉 7618 超杀「攻击目标及目标相邻的2位精灵，合计造成900%攻击伤害」。

用户 2026-10-28 说明（界面格子号 = slot + 1，右列 1/2/3 是第 1 纵列）：
1. 打 3 号位且它没有相邻队友：吃满 900%；
2. 打 5 号位，相邻的 4、8 在：三位各 300%；
3. 打 5 号位，相邻的 4、6、8 都在：随机两位陪 5 号，各 300%；
4. 打 2 或 3 号位，两位相邻：各 450%。
"""
from aoqi_sim import model
from aoqi_sim.engine import Engine
from aoqi_sim.rules import target as target_rules
from aoqi_sim.skills import parse_skill
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

TEXT = "攻击目标及目标相邻的2位精灵，合计造成900%攻击伤害"


def _skill():
    skill = {"id": 207618, "clauses": []}
    skill.update(parse_skill(TEXT)["attack"])
    return skill


def _engine(enemy_labels, attacker_slot=4, seed=0):
    """攻方 1 只默认放 4 号格（slot 4）；守方按界面格子号上阵，uid 为「1:<格子号>」。"""
    units = [make_unit(0, 1, attacker_slot, hp=10 ** 6)] + [
        make_unit(1, label, label - 1, hp=10 ** 7) for label in enemy_labels]
    engine = Engine(make_input(units, seed=seed), {})
    engine.begin()
    return engine


def _pick_natural(engine):
    """无 [集中] 干扰，直接按攻方站位自然选出默认目标及其相邻目标。"""
    skill = _skill()
    return engine.pick_targets(engine.units["0:1"], skill, skill["count"])


def test_parse_skeleton():
    attack = parse_skill(TEXT)["attack"]
    assert attack["count"] == 3
    assert attack["split_total"] == 9.0
    assert attack["target_rule"] == {"kind": "目标及相邻", "count": 2}
    assert "目标及相邻" in model.TARGET_RULE_KINDS
    assert "目标及相邻" in target_rules.IMPLEMENTED_KINDS


def test_case1_lonely_target_alone():
    """打 3 号位（row=2），相邻的 2、6 号都空：只打 1 位。"""
    assert _pick_natural(_engine([4, 5, 8, 3], attacker_slot=2)) == ["1:3"]


def test_case2_center_with_two_neighbours():
    """打 5 号位（row=1），相邻在场的是 4、8：三位。"""
    assert sorted(_pick_natural(_engine([4, 5, 8, 3], attacker_slot=1))) == ["1:4", "1:5", "1:8"]


def test_case3_center_with_three_neighbours_takes_row_first():
    """打 5 号位（row=1），4、6、8 都在：**同一横排**的 4、6 先入选，8（上下方向）只在横排不足时补位。

    2026-11-23 口径修正（captain 裁定）：相邻候选先取「同一横排（y 相同）的其他格、按横向格距」，
    不足时再补「同一纵列紧挨着的上下两格」；不再对候选做随机抽样。
    依据：e2e 的 7618 用例（敌阵 slot 3/4/5，slot 3 → 4、5 各 300%，需 3 段）与用户 2026-10-28 的
    「打 5 号位、上下相邻的 4 号与 8 号都在 → 三位各 300%」两种站位必须同时成立。
    """
    for seed in range(4):                       # 不再吃随机数：换种子结果相同
        picked = _pick_natural(_engine([4, 5, 8, 6], attacker_slot=1, seed=seed))
        assert picked[0] == "1:5", picked
        assert sorted(picked) == ["1:4", "1:5", "1:6"], picked


def test_case4_two_adjacent_front_units():
    """打 2 号位（row=1）或 3 号位（row=2），两人相邻：都是这两位。"""
    assert sorted(_pick_natural(_engine([4, 8, 2, 3], attacker_slot=1))) == ["1:2", "1:3"]
    assert sorted(_pick_natural(_engine([4, 8, 2, 3], attacker_slot=2))) == ["1:2", "1:3"]


def test_not_adjacent_across_columns_diagonally():
    """斜对角不算相邻：打 5 号位（row=1）时 1、3、7、9 号不会被选中。"""
    assert _pick_natural(_engine([1, 3, 5, 7, 9], attacker_slot=1)) == ["1:5"]


def test_hidden_neighbour_skipped():
    """相邻精灵带[隐身]时跳过（用户 2026-10-28 确认）：打 5 号位，4 号隐身，只剩 8 号陪。"""
    engine = _engine([4, 5, 8, 3], attacker_slot=1)
    engine.add_status("1:4", Status("隐身", "测试", tags=("正面",)), "测试")
    assert sorted(_pick_natural(engine)) == ["1:5", "1:8"]


def test_total_split_by_actual_hits():
    """900% 按实际受击人数平分：1 位吃满，2 位各 450%。"""
    for labels, attacker_slot, expected in (([4, 5, 8, 3], 2, 9.0), ([4, 8, 2, 3], 1, 4.5)):
        engine = _engine(labels, attacker_slot=attacker_slot)
        targets = _pick_natural(engine)
        engine.execute(engine.units["0:1"], "ultimate", _skill(), targets=targets,
                       judgments=[{"critical": False, "block": False} for _target in targets])
        hits = [item for item in engine.log if item["type"] == "伤害"]
        assert len(hits) == len(targets)
        assert {item["components"]["multiplier"] for item in hits} == {expected}


def test_focus_merges_all_natural_adjacent_targets():
    """2026-11-18/19 真机 4/4 实证（207618）：[集中·全体] 下自然 3 位全部逐位改写并段到持有者。"""
    engine = _engine([4, 5, 8, 3], attacker_slot=1)
    engine.add_status("1:3", Status("集中·全体", "测试", tags=("正面",)), "测试")
    assert _pick_natural(engine) == ["1:3", "1:3", "1:3"]
