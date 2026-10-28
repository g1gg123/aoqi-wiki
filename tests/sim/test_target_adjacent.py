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


def _engine(enemy_labels, seed=0):
    """攻方 1 只放 4 号格（slot 4）；守方按界面格子号上阵，uid 为「1:<格子号>」。"""
    units = [make_unit(0, 1, 4, hp=10 ** 6)] + [
        make_unit(1, label, label - 1, hp=10 ** 7) for label in enemy_labels]
    engine = Engine(make_input(units, seed=seed), {})
    engine.begin()
    return engine


def _pick(engine, focus_label):
    """用[集中·全体]把默认目标固定在 focus_label 号位，返回选出的目标。"""
    engine.add_status("1:%d" % focus_label, Status("集中·全体", "测试", tags=("正面",)), "测试")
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
    """打 3 号位，相邻的 2、6 号都空：只打 1 位。"""
    assert _pick(_engine([4, 5, 8, 3]), 3) == ["1:3"]


def test_case2_center_with_two_neighbours():
    """打 5 号位，相邻在场的是 4、8：三位。"""
    assert sorted(_pick(_engine([4, 5, 8, 3]), 5)) == ["1:4", "1:5", "1:8"]


def test_case3_center_with_three_neighbours_picks_two_at_random():
    """打 5 号位，4、6、8 都在：随机两位陪 5 号；换种子能选到不同组合。"""
    seen = set()
    for seed in range(12):
        picked = _pick(_engine([4, 5, 8, 6], seed=seed), 5)
        assert picked[0] == "1:5" and len(picked) == 3
        assert set(picked[1:]) <= {"1:4", "1:6", "1:8"}
        seen.add(tuple(sorted(picked[1:])))
    assert len(seen) >= 2


def test_case4_two_adjacent_front_units():
    """打 2 号位或 3 号位，两人相邻：都是这两位。"""
    assert sorted(_pick(_engine([4, 8, 2, 3]), 2)) == ["1:2", "1:3"]
    assert sorted(_pick(_engine([4, 8, 2, 3]), 3)) == ["1:2", "1:3"]


def test_not_adjacent_across_columns_diagonally():
    """斜对角不算相邻：打 5 号位时 1、3、7、9 号不会被选中。"""
    assert _pick(_engine([1, 3, 5, 7, 9]), 5) == ["1:5"]


def test_hidden_neighbour_skipped():
    """相邻精灵带[隐身]时跳过（用户 2026-10-28 确认）：打 5 号位，4 号隐身，只剩 8 号陪。"""
    engine = _engine([4, 5, 8, 3])
    engine.add_status("1:4", Status("隐身", "测试", tags=("正面",)), "测试")
    assert sorted(_pick(engine, 5)) == ["1:5", "1:8"]


def test_total_split_by_actual_hits():
    """900% 按实际受击人数平分：1 位吃满，2 位各 450%。"""
    for labels, focus, expected in (([4, 5, 8, 3], 3, 9.0), ([4, 8, 2, 3], 2, 4.5)):
        engine = _engine(labels)
        targets = _pick(engine, focus)
        engine.execute(engine.units["0:1"], "ultimate", _skill(), targets=targets,
                       judgments=[{"critical": False, "block": False} for _target in targets])
        hits = [item for item in engine.log if item["type"] == "伤害"]
        assert len(hits) == len(targets)
        assert {item["components"]["multiplier"] for item in hits} == {expected}
