# -*- coding: utf-8 -*-
"""多目标形态审计工具（`tools/target_shape_audit.py`）的口径层测试。

只测纯函数与分类口径：战报形态提取、展开、分类、汇总、Markdown 渲染、记录并表。
**不依赖真实语料 / 官方资源**：全部用合成 inspection 片段；真实 65 场基线由
`python tools/target_shape_audit.py` 跑，见 `docs/research/2026-11-07-多目标形态审计-工具与基线.md`。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools import target_shape_audit as audit          # noqa: E402


def _target(team, fighter, isse=True, att_hps=None, att_shps=None, kind="fighter"):
    """合成一条战报 target。"""
    tn = {}
    if att_hps is not None:
        tn["att_hps"] = att_hps
    if att_shps is not None:
        tn["att_shps"] = att_shps
    return {"kind": kind, "team_id": team, "fighter_id": fighter, "raw": {"isse": isse, "tn": tn}}


# ---------------------------------------------------------------------------
# 战报侧：段数与形态
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    (None, 0), ([], 0), ([1, 2, 3], 3), (0, 1), (-5, 1), ([-1.0], 1),
    ("-3549580,-3664250", 2), ("", 0), ("-1,", 1), (" -1 , -2 ", 2),
])
def test_num_count(value, expected):
    assert audit._num_count(value) == expected


def test_target_segments_reads_comma_string_segments():
    """真机协议 `tn.att_hps` 是逗号串（每段一个负数），按段数而不是整串 1 段。"""
    assert audit.target_segments(
        _target(1, 3322, att_hps="-3549580,-3664250")) == (True, 2)


def test_target_segments_effective_with_segments():
    assert audit.target_segments(_target(1, 3322, att_hps=[-1, -2])) == (True, 2)


def test_target_segments_effective_without_damage_counts_one():
    """闪避 / 免疫：有效但没有伤害段，按 1 段。"""
    assert audit.target_segments(_target(1, 3322)) == (True, 1)


def test_target_segments_inert_placeholder():
    """惰性占位（isse 假、没有段）不算有效目标。"""
    assert audit.target_segments(_target(0, 3346, isse=False)) == (False, 0)


def test_target_segments_uses_shps_when_hp_missing():
    assert audit.target_segments(_target(1, 3322, att_shps=[1, 2, 3])) == (True, 3)


def test_report_shape_keeps_effective_targets_in_report_order():
    record = {"targets": [
        _target(0, 3346, isse=False),                     # 惰性占位
        _target(1, 3322, att_hps=[-1, -2, -3]),           # 3 段
        _target(1, None, kind="representer", isse=False),  # 玩家层，不算
        _target(1, 3263, att_hps=[-9]),                   # 1 段
    ]}
    assert audit.report_shape(record) == [
        {"uid": "1:3322", "segments": 3},
        {"uid": "1:3263", "segments": 1},
    ]


def test_report_shape_empty_when_ses_skipped():
    """ses == -1 的整条记录只有惰性占位 ⇒ 形态为空。"""
    record = {"targets": [_target(0, 3375, isse=False), _target(1, 3198, isse=False)]}
    assert audit.report_shape(record) == []


def test_report_inert_count_counts_only_fighter_placeholders():
    record = {"targets": [
        _target(0, 3346, isse=False),
        _target(0, 3345, isse=False),
        _target(1, 3322, att_hps=[-1]),
        _target(1, None, kind="representer", isse=False),
    ]}
    assert audit.report_inert_count(record) == 2


def test_expand_repeats_uid_by_segments():
    assert audit.expand([{"uid": "1:3322", "segments": 3}, {"uid": "1:3263", "segments": 1}]) == \
        ["1:3322", "1:3322", "1:3322", "1:3263"]


# ---------------------------------------------------------------------------
# 分类口径
# ---------------------------------------------------------------------------

def test_classify_identical():
    result = audit.classify_shape(["1:3322", "1:3263"],
                                  [{"uid": "1:3322", "segments": 1},
                                   {"uid": "1:3263", "segments": 1}])
    assert result["category"] == "一致"
    assert result["positions_agree"] is True
    assert result["segments_agree"] is True
    assert result["layer"] == "选目标层"


def test_classify_merged_segments_same_total():
    """目标位相同、总段数相同、段数在目标位之间重新分配 ⇒ 并段一致。"""
    result = audit.classify_shape(["1:3322", "1:3322", "1:3263"],
                                  [{"uid": "1:3322", "segments": 1},
                                   {"uid": "1:3263", "segments": 2}])
    assert result["category"] == "并段一致"
    assert result["positions_agree"] is True


def test_classify_segment_count_differs():
    """目标位集合相同、总段数不同 ⇒ 段数不同（段数层，不是选目标层）。"""
    result = audit.classify_shape(["1:3351", "1:3351"],
                                  [{"uid": "1:3351", "segments": 1}])
    assert result["category"] == "段数不同"
    assert result["positions_agree"] is True
    assert result["layer"] == "段数层"


def test_classify_more_positions():
    result = audit.classify_shape(["1:3378", "1:3384", "1:10001"],
                                  [{"uid": "1:3378", "segments": 1}])
    assert result["category"] == "目标位多"
    assert result["positions_agree"] is False


def test_classify_fewer_positions():
    result = audit.classify_shape(["1:3375"],
                                  [{"uid": "1:3375", "segments": 1},
                                   {"uid": "1:3253", "segments": 1}])
    assert result["category"] == "目标位少"
    assert result["positions_agree"] is False


def test_classify_same_size_different_targets():
    result = audit.classify_shape(["0:3258", "0:3388", "0:3259"],
                                  [{"uid": "0:3258", "segments": 1},
                                   {"uid": "0:3259", "segments": 1},
                                   {"uid": "0:3389", "segments": 1}])
    assert result["category"] == "目标位换位"
    assert result["positions_agree"] is False


def test_classify_empty_prediction():
    result = audit.classify_shape([], [{"uid": "1:3375", "segments": 1}])
    assert result["category"] == "目标位少"
    assert result["predicted"] == []


def test_classify_order_does_not_change_mapping():
    """同一目标位顺序不同但 uid→段数 映射相同，按一致处理。"""
    result = audit.classify_shape(["1:3263", "1:3322"],
                                  [{"uid": "1:3322", "segments": 1},
                                   {"uid": "1:3263", "segments": 1}])
    assert result["category"] == "一致"


def test_shape_hint_single_target_multi_segment():
    hint = audit.shape_hint("段数不同", ["1:3375", "1:3375", "1:3375"],
                            [{"uid": "1:3375", "segments": 1}])
    assert "单目标 3 段" in hint


def test_shape_hint_empty_real():
    hint = audit.shape_hint("目标位多", ["1:3378"], [], real_inert=2)
    assert "惰性占位" in hint


def test_shape_hint_agreed_is_empty():
    assert audit.shape_hint("一致", ["1:3378"], [{"uid": "1:3378", "segments": 1}]) == ""


# ---------------------------------------------------------------------------
# 预测：主选目标 + [广域打击] 补选（出手前钩子之后）
# ---------------------------------------------------------------------------

class _Wide(object):
    def __init__(self, value):
        self.params = {"value": value}


class _StubStatuses(object):
    def __init__(self, wide=None, mimic=False):
        self._wide = wide
        self._mimic = mimic

    def has(self, uid, name):
        return (name == "灵力迷惑" and self._mimic) or \
            (name == audit.WIDE_ATTACK_STATUS and self._wide is not None)

    def get(self, uid, name):
        if name == audit.WIDE_ATTACK_STATUS and self._wide is not None:
            return _Wide(self._wide)
        return None

    def names(self, uid):
        return []


class _StubRng(object):
    def __init__(self):
        self.state = "seed"

    def getstate(self):
        return self.state

    def setstate(self, state):
        self.state = state


class _StubUnit(object):
    def __init__(self, uid, team):
        self.uid = uid
        self.team = team
        self.alive = True


class _StubEngine(object):
    """只实现预测路径用到的 `units`/`statuses`/`judge.rng`/`pick_targets`。"""

    def __init__(self, pool=("1:1", "1:2", "1:3", "1:4"), wide=None, mimic=False):
        self.pool = list(pool)
        self.units = {"0:actor": _StubUnit("0:actor", 0), "1:1": _StubUnit("1:1", 1)}
        self.statuses = _StubStatuses(wide=wide, mimic=mimic)
        self.judge = type("Judge", (), {"rng": _StubRng()})()
        self.calls = []

    def pick_targets(self, unit, skill, count, report=True, exclude=(), natural_out=None):
        self.calls.append({"count": count, "exclude": tuple(exclude),
                           "natural_out": natural_out is not None})
        picked = [uid for uid in self.pool if uid not in set(exclude)][:count]
        if natural_out is not None:
            natural_out.extend(picked)
        return picked


def _skill(count=2, no_attack=False):
    return {"id": 207266, "count": count, "no_attack": no_attack}


def test_start_prediction_picks_natural_targets_before_hooks():
    engine = _StubEngine()
    context = audit.start_prediction(engine, engine.units["0:actor"], _skill())
    assert context["targets"] == ["1:1", "1:2"]
    assert context["natural"] == ("1:1", "1:2")
    assert context["selected"] == ["1:1", "1:2"]
    assert context["info"]["wide_present"] is False
    assert engine.judge.rng.state == "seed"       # 预测不吃随机数状态


def test_apply_wide_attack_adds_extra_targets_after_status():
    """出手前拿到 [广域打击·2]：补选 2 位，exclude 用自然目标（F1 口径）。"""
    engine = _StubEngine(wide=2)
    context = audit.start_prediction(engine, engine.units["0:actor"], _skill())
    audit.apply_wide_attack(engine, context)
    assert context["targets"] == ["1:1", "1:2", "1:3", "1:4"]
    assert context["info"]["wide_present"] is True
    assert context["info"]["wide_attack"] == 2
    assert context["info"]["wide_exclude"] == "natural"    # F1 落点：排除集用自然目标
    assert context["info"]["natural_rewritten"] is False
    assert engine.calls[-1] == {"count": 2, "exclude": ("1:1", "1:2"), "natural_out": False}
    assert engine.judge.rng.state == "seed"


def test_apply_wide_attack_without_status_keeps_primary():
    engine = _StubEngine()
    context = audit.start_prediction(engine, engine.units["0:actor"], _skill())
    audit.apply_wide_attack(engine, context)
    assert context["targets"] == ["1:1", "1:2"]
    assert context["info"]["wide_present"] is False
    assert len(engine.calls) == 1


def test_apply_wide_attack_uses_final_targets_when_mimic_rewrote():
    """[灵力迷惑] 改写后最终目标 != 主选目标 ⇒ 退回旧口径（exclude 用最终目标）。"""
    engine = _StubEngine(wide=2, mimic=True)
    context = audit.start_prediction(engine, engine.units["0:actor"], _skill())
    assert context["targets"] == ["0:actor", "0:actor"]
    audit.apply_wide_attack(engine, context)
    assert context["targets"] == ["0:actor", "0:actor", "1:1", "1:2"]
    assert engine.calls[-1]["exclude"] == ("0:actor", "0:actor")
    assert context["info"]["wide_exclude"] == "targets"    # 改写后退回旧口径
    assert context["info"]["natural_rewritten"] is False   # 自然目标仍是改写前的两位


def test_apply_wide_attack_excludes_natural_targets_when_focus_merged():
    """[集中] 把两个自然目标并到同一持有者：排除集仍按自然目标两位算（F1 的核心差异）。"""

    class _FocusEngine(_StubEngine):
        def pick_targets(self, unit, skill, count, report=True, exclude=(), natural_out=None):
            self.calls.append({"count": count, "exclude": tuple(exclude),
                               "natural_out": natural_out is not None})
            if natural_out is not None:
                picked = [uid for uid in self.pool if uid not in set(exclude)][:count]
                natural_out.extend(picked)                 # 自然目标是两个不同单位
                return ["0:holder"] * count                # [集中] 把两位并到同一持有者
            return [uid for uid in self.pool if uid not in set(exclude)][:count]

    engine = _FocusEngine(wide=2)
    context = audit.start_prediction(engine, engine.units["0:actor"], _skill())
    assert context["natural"] == ("1:1", "1:2")
    assert context["selected"] == ["0:holder", "0:holder"]
    audit.apply_wide_attack(engine, context)
    assert context["info"]["natural_rewritten"] is True
    assert context["info"]["wide_exclude"] == "natural"
    assert engine.calls[-1]["exclude"] == ("1:1", "1:2")   # 不是最终目标 ("0:holder", ...)
    assert context["targets"][-2:] == ["1:3", "1:4"]       # 两个自然目标不再被补选


def test_apply_wide_attack_single_target_skill_does_not_extend():
    engine = _StubEngine(wide=2)
    context = audit.start_prediction(engine, engine.units["0:actor"], _skill(count=1))
    audit.apply_wide_attack(engine, context)
    assert context["targets"] == ["1:1"]
    assert context["info"]["wide_present"] is True      # 技能带 [广域打击]，分组照算
    assert context["info"]["wide_attack"] is None


def test_apply_wide_attack_is_idempotent():
    engine = _StubEngine(wide=2)
    context = audit.start_prediction(engine, engine.units["0:actor"], _skill())
    audit.apply_wide_attack(engine, context)
    audit.apply_wide_attack(engine, context)
    assert context["targets"] == ["1:1", "1:2", "1:3", "1:4"]
    assert len(engine.calls) == 2


def test_predict_shape_wrapper():
    engine = _StubEngine(wide=2)
    predicted, info = audit.predict_shape(engine, engine.units["0:actor"], _skill())
    assert predicted == ["1:1", "1:2", "1:3", "1:4"]
    assert info["wide_attack"] == 2


def test_group_of_marks_wide_by_present_flag():
    """段数为 1 但技能带 [广域打击]（wide_attack 为空）也归到「带」。"""
    row = _row("一致", wide=True)
    row["engine"]["wide_attack"] = None
    row["engine"]["wide_present"] = True
    assert audit.group_of(row)["wide"] == "带[广域打击]"


# ---------------------------------------------------------------------------
# 分组、汇总、渲染
# ---------------------------------------------------------------------------

def _row(category, focus=False, wide=False, regular=True, positions_agree=None,
         skill_id=207266):
    record = {
        "battle": "b1",
        "record": 1,
        "skill_id": skill_id,
        "category": category,
        "layer": audit.LAYERS.get(category, ""),
        "from_normal_queue": regular,
        "engine": {"count": 2, "focus": [{"uid": "1:3361", "scope": "横向"}] if focus else [],
                   "wide_attack": 2 if wide else None},
        "positions": {"predicted": [], "real": []},
        "segments": {"predicted": {}, "real": {}},
        "positions_agree": (category in audit.AGREED or category == "段数不同")
        if positions_agree is None else positions_agree,
    }
    return record


def test_group_of():
    row = _row("一致", focus=True, regular=False)
    assert audit.group_of(row) == {"focus": "窗口内", "wide": "不带[广域打击]",
                                   "queue": "额外出手"}


def test_summarize_counts_and_rates():
    rows = [
        _row("一致"),
        _row("并段一致", focus=True),
        _row("段数不同", focus=True),
        _row("目标位多", wide=True),
        _row("不可比", positions_agree=False),
    ]
    summary = audit.summarize(rows)
    assert summary["total"] == 5
    assert summary["comparable"] == 4
    assert summary["agree"] == 2
    assert summary["position_agree"] == 3
    assert summary["counts"]["不可比"] == 1
    assert summary["layers"]["选目标层"] == 3
    assert summary["layers"]["段数层"] == 1
    assert audit.rate(summary) == 50.0
    assert audit.rate(summary, "position_agree") == 75.0
    assert summary["groups"]["wide"]["带[广域打击]"]["total"] == 1
    assert summary["groups"]["queue"].get("额外出手", {}).get("total", 0) == 0


def test_rate_empty_summary_is_zero():
    assert audit.rate(audit.summarize([])) == 0.0


def test_deviation_sort_key_follows_category_order():
    rows = [_row("目标位换位"), _row("段数不同"), _row("目标位多")]
    ordered = sorted(rows, key=audit.deviation_sort_key)
    assert [row["category"] for row in ordered] == ["目标位多", "目标位换位", "段数不同"]


def test_shape_text():
    assert audit._shape_text([], {}) == "（空）"
    assert audit._shape_text(["1:3322", "1:3263"], {"1:3322": 2, "1:3263": 1}) == \
        "1:3322×2 1:3263×1"


def test_render_markdown_has_two_metrics_and_rows():
    rows = [_row("一致"), _row("段数不同", focus=True)]
    summary = audit.summarize(rows)
    summary["reasons"] = {}
    report = {"corpus": "output/battle", "inputs": "tmp/zhanyi/regen", "battles": 1,
              "summary": summary, "deviations": [row for row in rows
                                                 if row["category"] not in audit.AGREED],
              "deviation_total": 1}
    text = audit.render_markdown(report)
    assert "目标位一致率" in text
    assert "形态完全一致率" in text
    assert "| 段数不同 | 段数层 | 1 |" in text
    assert "b1" in text


# ---------------------------------------------------------------------------
# 记录并表：ses == -1、没执行、技能号不同
# ---------------------------------------------------------------------------

def _action(index, skill_id=207266, isse=True, segs=1, kind="skill", regular=True,
            execute_code=1):
    targets = [_target(1, 3322, isse=isse, att_hps=[-1] * segs if isse else None)]
    return {"index": index, "kind": kind, "skill_id": skill_id, "targets": targets,
            "from_normal_queue": regular, "execute_code": execute_code,
            "reported_round_number": 1,
            "source": {"fighter_id": 3342, "team_id": 0}}


def _battle(*actions):
    return {"battle_id": "b1", "actions": list(actions)}


def test_is_skipped_reads_execute_code_and_skill_execute():
    assert audit._is_skipped({"execute_code": -1}) is True
    assert audit._is_skipped({"skill_execute": {"code": -1}}) is True
    assert audit._is_skipped({"execute_code": 1}) is False


def test_join_marks_ses_skipped_uncomparable():
    rows = audit._join(_battle(_action(1, execute_code=-1)), [])
    assert rows[0]["category"] == "不可比"
    assert "ses == -1" in rows[0]["reason"]


def test_join_marks_not_executed_uncomparable():
    rows = audit._join(_battle(_action(1)), [])
    assert rows[0]["category"] == "不可比"
    assert "没有执行" in rows[0]["reason"]


def test_join_marks_skill_mismatch():
    captured = [{"record": 1, "skill_id": 107266, "predicted": ["1:3322"], "engine": {},
                 "from_normal_queue": True}]
    rows = audit._join(_battle(_action(1)), captured)
    assert rows[0]["category"] == "技能号不同"
    assert rows[0]["layer"] == "前置层"


def test_join_classifies_matched_record():
    captured = [{"record": 1, "skill_id": 207266, "predicted": ["1:3322"],
                 "engine": {"count": 1, "focus": [], "wide_attack": None},
                 "from_normal_queue": True}]
    rows = audit._join(_battle(_action(1)), captured)
    assert rows[0]["category"] == "一致"
    assert rows[0]["real_shape"] == [{"uid": "1:3322", "segments": 1}]


def test_join_skips_non_skill_actions():
    rows = audit._join(_battle(_action(1, kind="representer_event")), [])
    assert rows == []


def test_battle_summary_rates():
    rows = [
        dict(_row("一致"), battle="b1"),
        dict(_row("目标位多"), battle="b1"),
        dict(_row("不可比"), battle="b1"),
        dict(_row(audit.SUPPORT_CATEGORY), battle="b1"),
    ]
    table = audit.battle_summary(rows)
    assert table[0]["battle"] == "b1"
    assert table[0]["comparable"] == 2
    assert table[0]["position_rate"] == 50.0
    assert table[0]["shape_rate"] == 50.0
    assert table[0]["uncomparable"] == 1
    assert table[0]["support"] == 1          # 辅助技单列、不进分母


# ---------------------------------------------------------------------------
# 分类口径：`ft=BuffOnly` 辅助技打己方（2026-11-08 第十五轮，不进分母）
# ---------------------------------------------------------------------------

def _own_action(index, skill_id=207435, att_hps=None, isse=True):
    """合成一条「出手者 team 0、目标也是 team 0」的辅助技记录（`qiji+yisa #37` 的形态）。"""
    target = _target(0, 3375, isse=isse, att_hps=att_hps)
    return {"index": index, "kind": "skill", "skill_id": skill_id, "targets": [target],
            "from_normal_queue": True, "execute_code": 1,
            "reported_round_number": 1,
            "source": {"fighter_id": 3357, "team_id": 0}}


def _own_captured(record=1):
    return {"record": record, "skill_id": 207435, "predicted": [],
            "engine": {"count": 1, "focus": [], "wide_attack": None},
            "from_normal_queue": True,
            "official_ft": "伤害",        # 形态技从基技继承的 ft（207435 实测）
            "skill_no_attack": True}      # BuffOnly 在引擎里的落点


def test_buff_only_support_requires_own_targets_and_no_att_hps():
    record = {"targets": [_target(0, 3375)]}                     # 己方、无 att_hps
    assert audit.buff_only_support(record, 0) is True
    record = {"targets": [_target(0, 3375, att_hps=[-1])]}       # 己方但有攻击段
    assert audit.buff_only_support(record, 0) is False
    record = {"targets": [_target(1, 3253)]}                     # 敌方（issfalse 的队友之外）
    assert audit.buff_only_support(record, 0) is False
    record = {"targets": [_target(0, 3375, isse=False)]}         # 惰性占位：不算有效目标
    assert audit.buff_only_support(record, 0) is False
    assert audit.buff_only_support({"targets": []}, 0) is False
    # 混合：一位己方无伤害 + 一位敌方 ⇒ 不是纯辅助（不许把敌方目标一起吞掉）
    record = {"targets": [_target(0, 3375), _target(1, 3253)]}
    assert audit.buff_only_support(record, 0) is False


def test_skill_is_buff_only_reads_ft_and_falls_back_to_no_attack():
    assert audit.skill_is_buff_only({"official_ft": "BuffOnly"}) is True
    assert audit.skill_is_buff_only({"official_ft": "伤害", "skill_no_attack": True}) is True
    assert audit.skill_is_buff_only({"official_ft": "伤害", "skill_no_attack": False}) is False
    assert audit.skill_is_buff_only({"official_ft": "伤害"}) is False
    assert audit.skill_is_buff_only(None) is False


def test_join_marks_buff_only_support_as_its_own_category():
    """`qiji+yisa #37` 形态：引擎 `no_attack` 预测为空、真机是己方被治疗目标 ⇒ 单列、不算「目标位少」。"""
    rows = audit._join(_battle(_own_action(1)), [_own_captured(1)])
    row = rows[0]
    assert row["category"] == audit.SUPPORT_CATEGORY
    assert row["layer"] == ""
    assert "BuffOnly" in row["hint"]
    assert row["real_shape"] == [{"uid": "0:3375", "segments": 1}]


def test_join_keeps_enemy_target_shape_out_of_the_support_category():
    """同样的空预测，但真机目标是敌方 ⇒ 仍是「目标位少」（口径不许放宽到敌方目标）。"""
    captured = {"record": 1, "skill_id": 207266, "predicted": [],
                "engine": {"count": 1, "focus": [], "wide_attack": None},
                "from_normal_queue": True, "official_ft": "伤害", "skill_no_attack": True}
    rows = audit._join(_battle(_action(1)), [captured])
    assert rows[0]["category"] == "目标位少"
    assert rows[0]["layer"] == "选目标层"


def test_join_keeps_own_damage_skill_target_in_denominator():
    """F1（第十六轮）：真机是己方 1 位、无 `att_hps`，但技能侧不是辅助（普通伤害技）⇒ 仍「目标位少」。

    这一格是 `C1=True & C2=False`：`buff_only_support` 成立（己方有效目标 + 无 `att_hps`），但
    `skill_is_buff_only` 为假（official `ft="伤害"`、引擎 `no_attack=False`）。真实语料里这一格有
    11 条（9 条 `目标位换位` + 2 条「一致」）；把 `_join` 里的 `and skill_is_buff_only(item)` 删掉，
    这 11 条会被洗进「辅助技目标」、从分母消失（可比较 5463 → 5452、形态一致 5333 → 5331、
    目标位换位 77 → 68）。本锁就是这一格的判别力。
    """
    captured = {"record": 1, "skill_id": 207435, "predicted": [],
                "engine": {"count": 1, "focus": [], "wide_attack": None},
                "from_normal_queue": True,
                "official_ft": "伤害", "skill_no_attack": False}
    rows = audit._join(_battle(_own_action(1)), [captured])
    assert rows[0]["category"] == "目标位少"
    assert rows[0]["layer"] == "选目标层"
    summary = audit.summarize(rows)
    assert summary["comparable"] == 1          # 留在分母里，没被「辅助技目标」吃掉
    assert summary["support"] == 0


def test_summarize_excludes_support_category_from_denominator():
    rows = [_row("一致"), _row("目标位少"), _row(audit.SUPPORT_CATEGORY)]
    summary = audit.summarize(rows)
    assert summary["total"] == 3
    assert summary["comparable"] == 2          # 辅助技目标不进分母
    assert summary["support"] == 1
    assert summary["counts"][audit.SUPPORT_CATEGORY] == 1
    assert summary["layers"]["选目标层"] == 2  # 一致 + 目标位少；辅助技目标不进层分布
    assert summary["layers"]["段数层"] == 0
    assert summary["groups"]["queue"]["常规出手"]["total"] == 2


def test_render_markdown_records_count_source_and_support_bucket():
    """R10：表头要写「`engine.count` 可能是被 `[强化出手]` 替换后的值」；分类表要列出辅助技。"""
    rows = [_row("一致"), _row(audit.SUPPORT_CATEGORY)]
    summary = audit.summarize(rows)
    summary["reasons"] = {}
    report = {"corpus": "output/battle", "inputs": "tmp/zhanyi/regen", "battles": 1,
              "summary": summary, "deviations": [rows[1]], "deviation_total": 1}
    text = audit.render_markdown(report)
    assert "[强化出手]" in text
    assert "engine.count" in text
    assert "| %s | — | 1 |" % audit.SUPPORT_CATEGORY in text


def test_main_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as excinfo:
        audit.main(["--help"])
    assert excinfo.value.code == 0
    assert "多目标形态审计" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# 独立口径（2026-11-09 第十八轮 H15）：从 trial_input 独立开跑，不读重放同步态
# ---------------------------------------------------------------------------

class _FakeUnit(object):
    def __init__(self, uid, team, alive=True):
        self.uid = uid
        self.team = team
        self.alive = alive


class _FakeEngine(object):
    """只提供 `state_summary` 需要的两件：`units` 与 `statuses.names`。"""

    def __init__(self, units, statuses):
        self.units = {unit.uid: unit for unit in units}
        self.statuses = type("S", (), {"names": staticmethod(lambda uid: statuses.get(uid, []))})()


def _engine_action(round_no, actor, skill_id=207580, count=3, targets=("0:1",), state=None,
            extra=None, wide_attack=None):
    """合成一条引擎独立出手。"""
    return {"round": round_no, "actor": actor, "skill_id": skill_id, "kind": "ultimate",
            "count": count, "repeat": 1, "no_attack": False, "official_ft": "伤害",
            "state": state or {"focus": [], "alive_enemies": ["0:1"], "actor_alive": True},
            "targets": list(targets), "target_count": len(targets),
            "wide_present": wide_attack is not None, "wide_attack": wide_attack,
            "from_queue": True, "extra": extra}


def _skill_record(index, team, fighter, skill_id=207580, round_no=1, targets=None):
    """合成一条战报技能记录；默认打对方 1 号、3 段（与 `_engine_action` 的默认目标对齐）。"""
    return {"index": index, "kind": "skill", "skill_id": skill_id,
            "reported_round_number": round_no, "execute_code": 1,
            "source": {"team_id": team, "fighter_id": fighter},
            "targets": targets if targets is not None
            else [_target(1 - team, 1, att_hps=[-1, -1, -1])]}


def test_state_summary_records_focus_alive_and_actor_alive_as_lists():
    engine = _FakeEngine([_FakeUnit("0:1", 0), _FakeUnit("1:1", 1),
                          _FakeUnit("1:2", 1), _FakeUnit("1:3", 1, alive=False)],
                         {"1:1": ["集中·全体"]})
    state = audit.state_summary(engine, engine.units["0:1"])
    assert state == {"focus": ["1:1(全体)"], "alive_enemies": ["1:1", "1:2"],
                     "actor_alive": True}
    assert audit.state_focus_uids(state) == ["1:1"]
    # JSON round-trip（对账时一边来自落盘 JSON）后仍判定相等
    assert audit.state_summary_equal(state, json.loads(json.dumps(state))) is True


def test_state_summary_equal_missing_side_counts_as_different():
    """缺字段＝不可比，不能当「相同」：否则老 audit.json 会被误判成「真实机制差异」。"""
    state = {"focus": [], "alive_enemies": [], "actor_alive": True}
    assert audit.state_summary_equal(state, None) is False
    assert audit.state_summary_equal(None, state) is False
    assert audit.state_summary_equal(state, dict(state, actor_alive=False)) is False
    assert audit.state_summary_equal(state, dict(state, alive_enemies=["0:9"])) is False
    assert audit.state_summary_equal(state, dict(state, focus=["1:1(全体)"])) is False
    assert audit.state_summary_equal(state, dict(state)) is True


def test_align_independent_matches_by_round_and_actor_in_order():
    records = [_skill_record(1, 1, 1), _skill_record(2, 0, 5, skill_id=107581),
               _skill_record(3, 1, 1)]
    actions = [_engine_action(1, "1:1", targets=("0:1",) * 3),
               _engine_action(1, "0:5", skill_id=107581, count=3, targets=("1:1",) * 3),
               _engine_action(2, "1:1", targets=("0:1",) * 3)]
    rows, extra = audit.align_independent(records, actions)
    assert [row["category"] for row in rows] == ["一致", "一致", "不可比"]
    assert extra == 0
    assert rows[0]["engine_skill_id"] == 207580
    assert rows[2]["reason"] == audit.INDEPENDENT_UNMATCHED


def test_align_independent_counts_skipped_actions_and_requires_same_round():
    """同一出手者跨大回合出现时：**不跨大回合配对**（记录在第 1 大回合、引擎只有第 2 大回合
    的出手 ⇒ 不可比）；配对成功时中间被跳过的引擎出手计入 `extra_actions`。"""
    # 记录在第 1 大回合，引擎同一出手者只有第 2 大回合的出手 ⇒ 不配对
    rows, extra = audit.align_independent(
        [_skill_record(1, 0, 5, round_no=1)],
        [_engine_action(2, "0:5", targets=("1:1",))])
    assert rows[0]["category"] == "不可比"
    assert extra == 0
    # 记录在第 2 大回合，引擎先在第 1 大回合多打一次、第 2 大回合才轮到 ⇒ 多打那次计入 extra
    rows2, extra2 = audit.align_independent(
        [_skill_record(1, 0, 5, round_no=2)],
        [_engine_action(1, "0:5", targets=("1:1",) * 3),
         _engine_action(2, "0:5", targets=("1:1",) * 3)])
    assert rows2[0]["category"] == "一致"
    assert extra2 == 1


def test_align_independent_skips_server_not_executed_records():
    record = _skill_record(7, 1, 1, targets=[])
    record["execute_code"] = -1
    rows, extra = audit.align_independent([record], [_engine_action(1, "1:1")])
    assert rows[0]["category"] == "不可比"
    assert "ses == -1" in rows[0]["reason"]
    assert extra == 0                                # 不消耗引擎出手


def test_align_independent_reports_skill_mismatch_and_support_bucket():
    record = _skill_record(1, 1, 1, skill_id=207580)
    rows, _ = audit.align_independent([record], [_engine_action(1, "1:1", skill_id=107580)])
    assert rows[0]["category"] == "技能号不同"
    # 辅助技：战报目标全在己方、无 att_hps，引擎侧 no_attack ⇒ 单列、不进分母
    support = _skill_record(2, 0, 5, skill_id=207435,
                            targets=[_target(0, 3375, att_hps=None)])
    action = _engine_action(1, "0:5", skill_id=207435, count=1, targets=())
    action["no_attack"] = True
    rows2, _ = audit.align_independent([support], [action])
    assert rows2[0]["category"] == audit.SUPPORT_CATEGORY
    assert audit.summarize(rows2)["comparable"] == 0


def _indep_row(battle="b", record=1, category="一致", skill_id=207580, engine_skill=None,
               count=3, state=None):
    row = {"battle": battle, "record": record, "skill_id": skill_id,
           "category": category, "engine_skill_id": engine_skill if engine_skill else skill_id,
           "engine": {"count": count},
           "engine_state": state or {"focus": [], "alive_enemies": ["0:1"], "actor_alive": True}}
    return row


def _cond_row(battle="b", record=1, category="一致", count=3, state=None):
    return {"battle": battle, "record": record, "category": category,
            "engine_skill_id": 207580, "engine": {"count": count},
            "engine_state": state or {"focus": [], "alive_enemies": ["0:1"], "actor_alive": True}}


def test_compare_independent_three_way_classification():
    independent = [
        _indep_row(record=1, category="一致"),
        _indep_row(record=2, category="目标位换位", engine_skill=107580),      # 技能号不同
        _indep_row(record=3, category="目标位换位", count=4),                  # count 不同
        _indep_row(record=4, category="目标位换位",
                   state={"focus": [], "alive_enemies": ["0:1", "0:2"],
                          "actor_alive": True}),                              # 同步态不同
        _indep_row(record=5, category="目标位换位"),                           # 技能/态全同 ⇒ 机制
        _indep_row(record=6, category="不可比"),
        # 技能与状态**都**不同：按写死的顺序先判「技能与 count 差异」
        _indep_row(record=7, category="目标位换位", engine_skill=107581,
                   state={"focus": [], "alive_enemies": ["0:1", "0:9"], "actor_alive": True}),
    ]
    conditional = [_cond_row(record=1), _cond_row(record=2, category="目标位换位"),
                   _cond_row(record=3, category="目标位换位"), _cond_row(record=4, category="一致"),
                   _cond_row(record=5, category="一致"), _cond_row(record=6, category="不可比"),
                   _cond_row(record=7, category="目标位换位")]
    detail, summary = audit.compare_independent(independent, conditional)
    kinds = [item["kind"] for item in detail]
    assert kinds == [audit.COMPARE_SAME, audit.DIFF_SKILL, audit.DIFF_SKILL,
                     audit.DIFF_STATE, audit.DIFF_MECHANISM, audit.COMPARE_UNCOMPARABLE,
                     audit.DIFF_SKILL]
    assert detail[1]["skill_reason"] == "技能号不同"
    assert detail[2]["skill_reason"] == "count 不同"
    assert summary["kinds"][audit.DIFF_SKILL] == 3
    assert summary["kinds"][audit.DIFF_MECHANISM] == 1
    assert summary["agreement_change"]["条件一致→独立不一致"] == 2   # 状态差异 + 机制差异
    assert summary["agreement_change"]["两侧同分类"] == 3             # 三条技能差异


def test_compare_independent_marks_missing_conditional_record():
    detail, summary = audit.compare_independent([_indep_row()], [])
    assert detail[0]["kind"] == "条件口径缺少该记录"
    assert summary["kinds"]["条件口径缺少该记录"] == 1


def test_independent_functions_do_not_reference_replay():
    """代码依赖点核查：独立口径的函数体里不出现 replay / 同步态 / report_status_record。

    `judgments`/`applied` 只是 `Engine._execute` 的形参名（包装器必须原样转发），
    所以不列入禁止集；它们是否被真正传值由 `from_replay` 自查位在端到端测试里断言。
    """
    import ast

    source = open(os.path.join(ROOT, "tools", "target_shape_audit.py"), encoding="utf-8").read()
    tree = ast.parse(source)
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    forbidden = {"replay", "report_status_record", "sync", "report_status"}
    for name in ("run_independent_input", "align_independent", "compare_independent",
                 "state_summary", "state_summary_equal"):
        node = functions[name]
        used = {sub.id for sub in ast.walk(node) if isinstance(sub, ast.Name)}
        used |= {sub.attr for sub in ast.walk(node) if isinstance(sub, ast.Attribute)}
        assert not (used & forbidden), "%s 引用了 %s" % (name, sorted(used & forbidden))
    # 独立口径不读战报：`run_independent_input` 里不出现 battle / inspection
    node = functions["run_independent_input"]
    used = {sub.id for sub in ast.walk(node) if isinstance(sub, ast.Name)}
    assert not (used & {"battle", "inspection"}), sorted(used & {"battle", "inspection"})
    # 重放只能出现在条件口径函数里（惰性导入，模块顶层不 import）
    assert not any(isinstance(node, ast.ImportFrom) and node.module == "aoqi_sim.replay"
                   for node in tree.body)
    lazy = [node for node in ast.walk(functions["audit_battle"])
            if isinstance(node, ast.ImportFrom) and node.module == "aoqi_sim.replay"]
    assert len(lazy) == 1
    # 观察点：包装 `_execute` 后只读 `current_targets`（引擎自己的最终目标）
    assert "_execute" in {sub.attr for sub in ast.walk(node) if isinstance(sub, ast.Attribute)}
    assert "current_targets" in source


def test_module_imports_without_replay_dependency():
    """把 `aoqi_sim.replay` 设成不可导入后，模块照样能导入并做纯口径计算。"""
    import subprocess

    code = ("import sys; sys.modules['aoqi_sim.replay'] = None\n"
            "import tools.target_shape_audit as audit\n"
            "rows, extra = audit.align_independent([], [])\n"
            "assert rows == [] and extra == 0\n"
            "assert audit.DIFF_KINDS == ('技能与 count 差异', '同步态差异', '真实机制差异')\n"
            "print('ok')\n")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
    assert result.returncode == 0, result.stderr[-800:]
    assert "ok" in result.stdout


def test_independent_audit_runs_end_to_end_without_replay(tmp_path):
    """真实语料的最小端到端：一场小战斗独立开跑 + 对齐（缺语料时跳过）。"""
    inspection = os.path.join(ROOT, "output", "battle", "e21-e1-a", "battle-inspection.json")
    input_path = os.path.join(ROOT, "tmp", "zhanyi", "regen", "e21-e1-a.json")
    if not (os.path.exists(inspection) and os.path.exists(input_path)):
        pytest.skip("缺少 e21-e1-a 的语料或 regen 输入")
    from aoqi_sim.plugins import load_dir
    plugins = load_dir(os.path.join(ROOT, "plugins"))
    rows, run = audit.audit_battle_independent(inspection, input_path, plugins)
    assert run["error"] is None
    assert run["actions"], "引擎独立开跑至少要有一次出手"
    assert rows, "战报里至少有技能记录"
    assert all("category" in row and row["mode"] == "independent" for row in rows)
    # 自查位：独立开跑不应收到重放的 judgments/applied（战报判定/实际扣除）
    assert not any(action["from_replay"] for action in run["actions"])
    summary = audit.summarize(rows)
    assert summary["comparable"] + summary["uncomparable"] + summary["support"] == summary["total"]
    # 报告模板可渲染（含三分类块以外的全部小节）
    for row in rows:
        row["battle"] = "e21-e1-a"
    report = {"corpus": "output/battle", "inputs": "tmp/zhanyi/regen",
              "battles": 1, "summary": summary,
              "battle_table": audit.independent_battle_table(rows),
              "deviations": [], "deviation_total": 0, "runs": {"e21-e1-a": run}}
    text = audit.render_independent_markdown(report)
    assert "独立口径" in text
    assert "e21-e1-a" in text
