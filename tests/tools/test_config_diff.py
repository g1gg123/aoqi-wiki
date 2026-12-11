# -*- coding: utf-8 -*-
"""tools/config_diff + aoqi_client.snapshot 的 SkillConfigSimple 纳入与旧快照兼容（2026-12-11）。

覆盖：①旧快照无 SkillConfigSimple 表时优雅跳过（不把整表算新增、不崩）；
②两侧都有该表时 Markdown 分列「新增技能 / 占位转正 / 文案修订」；
③相同快照零差异；④真 battleconfig SWF 集成（缓存缺失自动跳过）。
"""
from pathlib import Path

import pytest

from aoqi_client import snapshot as snap_mod

ROOT = Path(__file__).resolve().parent.parent.parent
NEW_BATTLECONFIG = ROOT / "cache" / "play" / "battleconfig" / "battleconfig~261211937064821.swf"


def _row(name, desc):
    return {"raw": {"name": name, "desc": desc},
            "normalized": {"name": name, "desc": desc}}


def _snap(rows_by_table):
    tables = {name: snap_mod.table_snapshot(rows) for name, rows in rows_by_table.items()}
    return snap_mod.build_snapshot(tables, source={"label": "t"})


def _basic():
    return {"107602": _row("龙君焰普攻", "攻击1位精灵，造成200%攻击伤害")}


def test_missing_skill_simple_in_old_snapshot_is_skipped():
    old = _snap({"SkillDescConfigXML": _basic()})
    new = _snap({"SkillDescConfigXML": _basic(),
                 "SkillConfigSimple": {"107705": _row("沧启洪流", "攻击1位精灵，造成200%攻击伤害")}})
    diff = snap_mod.diff_snapshots(old, new)
    assert any("SkillConfigSimple" in w and "跳过" in w for w in diff["warnings"]), diff["warnings"]
    assert [t["table"] for t in diff["tables"]] == [], diff["tables"]
    assert diff["totals"] == {"added": 0, "removed": 0, "changed": 0}
    md = snap_mod.render_diff(diff)
    assert "已跳过" in md


def test_skill_simple_groups_added_turned_revised():
    old_rows = {
        "107705": _row("沧启洪流", "出手后，获得[集中·全体]，获得自身25%基础生命值上限的灵盾值"),
        "207713": _row("", "？？"),
    }
    new_rows = {
        "107705": _row("沧启洪流", "出手后，获得自身50%基础生命值上限的灵盾值"),
        "207713": _row("怒海神临", "出手后，获得自身75%基础生命值上限的灵盾值"),
        "999999": _row("新技能", "全新登场"),
    }
    old = _snap({"SkillConfigSimple": old_rows})
    new = _snap({"SkillConfigSimple": new_rows})
    diff = snap_mod.diff_snapshots(old, new)
    assert diff["totals"] == {"added": 1, "removed": 0, "changed": 2}, diff["totals"]
    md = snap_mod.render_diff(diff)
    assert "### 新增技能" in md and "999999" in md
    assert "### 占位转正" in md and "207713" in md
    assert "### 文案修订" in md and "107705" in md
    # 转正条目不能落进修订组（分列互斥）
    turned_section = md.split("### 文案修订")[0]
    assert "207713" in turned_section.split("### 占位转正")[-1]


def test_identical_snapshots_zero_diff():
    snap = _snap({"SkillDescConfigXML": _basic()})
    diff = snap_mod.diff_snapshots(snap, snap)
    assert diff["identical"] is True
    assert "零差异" in snap_mod.render_diff(diff)


@pytest.mark.skipif(not NEW_BATTLECONFIG.exists(), reason="本地缓存没有 12-11 battleconfig SWF")
def test_snapshot_includes_skill_simple_from_real_swf():
    from tools.config_diff import build_snapshot_from_swf
    snap = build_snapshot_from_swf(str(NEW_BATTLECONFIG), label="t", all_tables=True)
    table = snap["tables"]["SkillConfigSimple"]
    assert table["count"] > 10000, table["count"]
    row = table["rows"]["107705"]  # 7704 通灵形态改版后：50% 灵盾、无[集中·全体]
    assert "50%" in row["normalized"]["desc"]
    assert "集中·全体" not in row["normalized"]["desc"]
    row713 = table["rows"]["107713"]
    assert "75%" in row713["normalized"]["desc"]
