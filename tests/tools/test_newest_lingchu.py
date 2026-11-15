# -*- coding: utf-8 -*-
"""tests for tools/newest_lingchu.py（纯函数与命令行，不联网、不读真实资源）。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tools import newest_lingchu  # noqa: E402


def _skill(skill_id, name, desc="", entries=None, category="普通技", **extra):
    item = {"category": category, "skill_id": skill_id, "name": name, "desc": desc,
            "entries": list(entries or [])}
    item.update(extra)
    return item


def _lingchu(spirits, entries=None, version="v1", generated="2026-01-01T00:00:00"):
    return {"version": version, "generated_at": generated, "count": len(spirits),
            "spirits": spirits, "entries": entries or {}}


SPIRITS = [
    {"race_id": 7001, "name": "[灵初]旧·甲", "quality": "A", "form": "",
     "skills": [_skill("107001", "普攻")]},
    {"race_id": 7003, "name": "[灵初]新·丙", "quality": "SS", "form": "",
     "skills": [_skill("107003", "普攻"), _skill("207003", "超杀", "出手后获得[星辉予愿]",
                                                   entries=["星辉予愿"])]},
    {"race_id": 7002, "name": "[灵初]中·乙", "quality": "SSS", "form": "同名第2形态",
     "skills": [_skill("107002", "普攻")]},
]


def test_newest_spirits_sorts_by_race_id_desc():
    """「最新」的判据 = race_id 最大，不看列表顺序。"""
    lingchu = _lingchu(SPIRITS)
    ids = [s["race_id"] for s in newest_lingchu.newest_spirits(lingchu)]
    assert ids == [7003, 7002, 7001]


def test_newest_spirits_limit_and_empty():
    assert [s["race_id"] for s in newest_lingchu.newest_spirits(_lingchu(SPIRITS), 2)] == [7003, 7002]
    assert newest_lingchu.newest_spirits(_lingchu([]), 3) == []
    assert newest_lingchu.newest_spirits({}, 3) == []


def test_race_id_of_rejects_bad_value():
    """race_id 读不出时抛 ValueError，不静默当 0。"""
    with pytest.raises(ValueError):
        newest_lingchu.race_id_of({"name": "坏记录", "race_id": "abc"})
    with pytest.raises(ValueError):
        newest_lingchu.race_id_of({"name": "缺记录"})


def test_roster_race_ids_tolerates_both_keys():
    roster = {"pets": [{"race_id": 7003}, {"raceId": "7002"}, {"race_id": None}, {"x": 1}]}
    assert newest_lingchu.roster_race_ids(roster) == {7003, 7002}


def test_spirit_lines_flags_missing_skill_and_entry():
    entries = {"星辉予愿": {"desc": "x"}}
    lines = newest_lingchu.spirit_lines(SPIRITS[1], entries, {7001})
    assert lines[0].startswith("race7003 ")
    joined = "\n".join(lines)
    assert "背包：无" in joined          # 7003 不在 roster 里
    missing_skill = newest_lingchu.spirit_lines(
        {"race_id": 7010, "name": "[灵初]坏", "skills": [
            {"category": "普通技", "skill_id": "999", "name": "未找到", "desc": "",
             "entries": [], "slot_conflict": True}]})
    joined = "\n".join(missing_skill)
    assert "技能缺失" in joined and "技能位冲突" in joined


def test_spirit_lines_reports_missing_entries():
    lines = newest_lingchu.spirit_lines(SPIRITS[2], {})
    joined = "\n".join(lines)
    assert "同名第2形态" in joined


def test_render_header_mentions_version_and_count():
    lines = newest_lingchu.render(_lingchu(SPIRITS), limit=2, roster={"pets": [{"race_id": 7003}]})
    assert "3 只灵初本体" in lines[0] and "v1" in lines[0]
    joined = "\n".join(lines)
    assert "race7003" in joined and "race7002" in joined and "race7001" not in joined
    assert "背包：有" in joined


def test_cli_prints_newest_and_exit_codes(tmp_path, capsys):
    path = tmp_path / "lingchu.json"
    path.write_text(json.dumps(_lingchu(SPIRITS), ensure_ascii=False), encoding="utf-8")
    code = newest_lingchu.main(["--lingchu", str(path), "--limit", "2"])
    out = capsys.readouterr().out
    assert code == 0 and "race7003" in out and "race7001" not in out

    missing = tmp_path / "nope.json"
    assert newest_lingchu.main(["--lingchu", str(missing)]) == 1

    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"spirits": []}), encoding="utf-8")
    assert newest_lingchu.main(["--lingchu", str(empty)]) == 2


def test_added_since_reports_new_and_removed():
    """新增/消失按 race_id 集合算，不看名字顺序；新增按 race_id 降序。"""
    old = _lingchu([SPIRITS[0], SPIRITS[2]])          # 7001, 7002
    new = _lingchu([SPIRITS[1], SPIRITS[2]])          # 7003, 7002
    added, removed = newest_lingchu.added_since(old, new)
    assert [s["race_id"] for s in added] == [7003]
    assert [s["race_id"] for s in removed] == [7001]


def test_added_since_without_previous_returns_empty():
    assert newest_lingchu.added_since(None, _lingchu(SPIRITS)) == ([], [])


def test_render_updates_without_previous_says_so():
    """没有上一份导出时要说明，不能静默当成「没有新增」。"""
    lines = newest_lingchu.render_updates(None, _lingchu(SPIRITS))
    assert any("没有可比对的上一份图鉴导出" in line for line in lines)


def test_render_updates_lists_both_directions():
    lines = newest_lingchu.render_updates(_lingchu([SPIRITS[0]]), _lingchu([SPIRITS[1]]))
    joined = "\n".join(lines)
    assert "新增 1 只" in joined and "消失 1 只" in joined
    assert "+ race7003" in joined and "- race7001" in joined


def test_cli_since_prints_comparison(tmp_path, capsys):
    cur = tmp_path / "new.json"
    cur.write_text(json.dumps(_lingchu([SPIRITS[0], SPIRITS[1]]), ensure_ascii=False),
                   encoding="utf-8")
    old = tmp_path / "old.json"
    old.write_text(json.dumps(_lingchu([SPIRITS[0], SPIRITS[2]]), ensure_ascii=False),
                   encoding="utf-8")
    assert newest_lingchu.main(["--lingchu", str(cur), "--since", str(old), "--limit", "1"]) == 0
    out = capsys.readouterr().out
    assert "新增 1 只" in out and "+ race7003" in out


def test_cli_since_unreadable_is_not_fatal(tmp_path, capsys):
    cur = tmp_path / "new.json"
    cur.write_text(json.dumps(_lingchu(SPIRITS), ensure_ascii=False), encoding="utf-8")
    assert newest_lingchu.main(["--lingchu", str(cur), "--since", str(tmp_path / "nope.json")]) == 0
    out = capsys.readouterr().out
    assert "读不到上一份图鉴" in out and "race7003" in out


def test_cli_roster_missing_is_not_fatal(tmp_path, capsys):
    """背包文件读不到只提示，不影响图鉴列出（退出码仍是 0）。"""
    path = tmp_path / "lingchu.json"
    path.write_text(json.dumps(_lingchu(SPIRITS), ensure_ascii=False), encoding="utf-8")
    assert newest_lingchu.main(["--lingchu", str(path), "--roster", str(tmp_path / "nope.json")]) == 0
    out = capsys.readouterr().out
    assert "读不到背包" in out and "race7003" in out
