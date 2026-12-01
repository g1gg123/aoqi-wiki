# -*- coding: utf-8 -*-
"""精灵试用「特殊加成」（`tools/trial_auto/bonus.py`）的单元测试。

像素部分用文字模板合成面板画面；勾选流程用假界面（记录点击、模拟列表滚动与勾选状态）。
不碰真实游戏。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.trial_auto import batch as batch_mod             # noqa: E402
from tools.trial_auto import bonus                          # noqa: E402
from tools.trial_auto import runner, ui_trial               # noqa: E402
from tests.tools.test_trial_auto import FakeDeps, _batch_obj, _experiment  # noqa: E402

LABELS = os.path.join(ROOT, "tools", "trial_auto", "trial_bonus_labels.json")
ROW_GAP = 42


# ---------------------------------------------------------------- 合成面板画面
def _raw_labels():
    with open(LABELS, "r", encoding="utf-8") as stream:
        return json.load(stream)


def _panel_getter(first_row, checked=(), top=190, partial=True):
    """从第 `first_row` 行起画完整露出的行；`partial` 时上下各露半截干扰行。"""
    raw = _raw_labels()
    pixels = {}
    tops = []
    y = top
    while y + bonus.ROW_HEIGHT <= bonus.LIST_BOTTOM:
        tops.append(y)
        y += ROW_GAP
    tops = tops[:len(bonus.BONUS_ROWS) - first_row]

    def paint_row(col, row_index, row_top, clip=None):
        name = bonus.BONUS_COLUMNS[col][row_index]
        spec = bonus._COLUMNS[col]
        for yy in range(row_top, row_top + bonus.ROW_HEIGHT):
            if clip and not (clip[0] <= yy <= clip[1]):
                continue
            pixels[(spec["scan"], yy)] = (120, 100, 60)
        values = raw.get(name)
        if values is None:
            # 尚未采样的新增项（如「繁花成阵」）：填非模板合成灰度，验证按同列邻居推理定位
            values = [90 + ((idx * 17) % 80) for idx in range(bonus.PATCH_W * bonus.PATCH_H)]
        x0 = spec["label"][0]
        for py in range(bonus.PATCH_H):
            for px in range(bonus.PATCH_W):
                gray = int(round(values[py * bonus.PATCH_W + px]))
                for oy in (0, 1):
                    for ox in (0, 1):
                        pixels[(x0 + px * 2 + ox, row_top + 3 + py * 2 + oy)] = (gray, gray, gray)
        if name in checked:
            bx0, _bx1 = spec["box"]
            for yy in range(row_top + 4, row_top + 18):
                for xx in range(bx0 + 6, bx0 + 20):
                    pixels[(xx, yy)] = (230, 200, 40)

    for col in (0, 1):
        col_len = len(bonus.BONUS_COLUMNS[col])
        for index, row_top in enumerate(tops):
            if first_row + index < col_len:
                paint_row(col, first_row + index, row_top)
        if partial and first_row > 0 and first_row - 1 < col_len:
            # 上方只露半截的一行：从列表顶边开始，不算完整行
            paint_row(col, first_row - 1, bonus.LIST_TOP - 22, clip=(bonus.LIST_TOP, 999))

    def get(x, y):
        return pixels.get((x, y), (20, 20, 20))

    return get, tops


@pytest.fixture(scope="module")
def templates():
    return bonus.load_templates(LABELS)


def test_names_are_27_unique_and_top_page_is_first_six_rows():
    assert len(bonus.BONUS_NAMES) == 27
    assert len(set(bonus.BONUS_NAMES)) == 27
    assert len(bonus.BONUS_COLUMNS[0]) == 14
    assert len(bonus.BONUS_COLUMNS[1]) == 13
    assert "战意强化" in bonus.TOP_PAGE and "繁花成阵" in bonus.TOP_PAGE
    assert "多职协同" not in bonus.TOP_PAGE and "溯灵强化" not in bonus.TOP_PAGE
    # 既有 26 项旧模板全部有效，新增「繁花成阵」允许暂未采样
    assert set(_raw_labels()) - {"_说明"} <= set(bonus.BONUS_NAMES)
    assert len(set(bonus.BONUS_NAMES) - (set(_raw_labels()) - {"_说明"})) <= 1


def test_find_rows_skips_partial_rows():
    get, tops = _panel_getter(4)
    assert bonus.find_rows(get, 0) == tops
    assert bonus.find_rows(get, 1) == tops


def test_read_panel_top_page(templates):
    get, tops = _panel_getter(0, checked={"战意强化", "繁花成阵", "格挡阵之力"})
    rows = bonus.read_panel(get, templates)
    names = [row["name"] for row in rows]
    assert names[:6] == list(bonus.BONUS_COLUMNS[0][:6])
    assert names[6:] == list(bonus.BONUS_COLUMNS[1][:6])
    checked = sorted(row["name"] for row in rows if row["checked"])
    assert checked == sorted(["战意强化", "繁花成阵", "格挡阵之力"])
    assert all(row["score"] > 0.99 for row in rows if row["score"] is not None)
    first = rows[0]
    assert bonus.click_point(first) == (bonus.LABEL_CLICK_X[0], tops[0] + bonus.ROW_HEIGHT // 2)


def test_read_panel_bottom_odd_row_scroll_decodes_start(templates):
    # 滚到底部（第 9~14 行）：第 1 列 6 行（末行「溯灵强化」），第 2 列 5 行（末行「同属强化」）
    get, _tops = _panel_getter(8, checked={"溯灵强化", "多职协同"})
    rows = bonus.read_panel(get, templates)
    col0 = [row for row in rows if row["col"] == 0]
    col1 = [row for row in rows if row["col"] == 1]
    assert len(col0) == 6 and len(col1) == 5
    assert col0[0]["name"] == bonus.BONUS_COLUMNS[0][8]
    assert col0[-1]["name"] == "溯灵强化"
    assert col1[-1]["name"] == "同属强化"
    assert sorted(row["name"] for row in rows if row["checked"]) == ["多职协同", "溯灵强化"]


def test_read_panel_rejects_empty_screen(templates):
    with pytest.raises(bonus.BonusError):
        bonus.read_panel(lambda x, y: (20, 20, 20), templates)


def test_load_templates_rejects_missing_when_strict_or_too_many_missing(tmp_path):
    raw = _raw_labels()
    raw.pop("同属干扰")
    path = tmp_path / "labels.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(bonus.BonusError, match="同属干扰"):
        bonus.load_templates(str(path), require_all=True)
    # 缺超过单列上限时即使默认非严格模式也拒绝
    for name in bonus.BONUS_COLUMNS[1][:bonus.MAX_MISSING_TEMPLATES_PER_COL + 1]:
        raw.pop(name, None)
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(bonus.BonusError, match="缺失过多"):
        bonus.load_templates(str(path))


def test_sample_panel_templates_captures_new_label(templates):
    get, _tops = _panel_getter(0)
    sampled = bonus.sample_panel_templates(get, templates=templates)
    assert "繁花成阵" in sampled and len(sampled["繁花成阵"]) == bonus.PATCH_W * bonus.PATCH_H
    assert len(sampled) == 12


def _main_getter(side, entries, empty_box=False):
    x = bonus.MAIN_ENTRY_X[side]
    dark = set()
    for index in range(entries):
        top = 170 + index * 48
        dark.update(range(top, top + 38))
    if empty_box:
        dark.update(range(170, 194))   # 「当前无加成」框只有 24 高
    return lambda xx, yy: (10, 10, 10) if xx == x and yy in dark else (150, 140, 120)


@pytest.mark.parametrize("entries", [0, 1, 3, 4])
def test_main_count(entries):
    assert bonus.main_count(_main_getter("left", entries, empty_box=entries == 0), "left") == entries
    assert bonus.main_count(_main_getter("right", entries), "right") == entries


# ---------------------------------------------------------------- 批次字段
def test_parse_bonus_defaults_and_validates():
    assert bonus.parse_bonus(None) == {"left": [], "right": []}
    assert bonus.parse_bonus({"right": [" 多职协同 "]}) == {"left": [], "right": ["多职协同"]}
    with pytest.raises(ValueError, match="不是特殊加成面板里的名称"):
        bonus.parse_bonus({"left": ["多职协作"]})
    with pytest.raises(ValueError, match="重复"):
        bonus.parse_bonus({"left": ["女性强化", "女性强化"]})
    with pytest.raises(ValueError, match="未知键"):
        bonus.parse_bonus({"both": []})
    with pytest.raises(ValueError):
        bonus.parse_bonus(["多职协同"])


def test_parse_batch_reads_bonus():
    obj = _batch_obj()
    obj["experiments"][0]["bonus"] = {"right": ["战意强化"]}
    parsed = batch_mod.parse_batch(obj)
    assert parsed["experiments"][0]["bonus"] == {"left": [], "right": ["战意强化"]}
    default = batch_mod.parse_batch(_batch_obj())["experiments"][0]["bonus"]
    assert default == {"left": [], "right": []}
    obj["experiments"][0]["bonus"] = {"right": ["乱写"]}
    with pytest.raises(batch_mod.BatchError, match="第 1 条|trial-a"):
        batch_mod.parse_batch(obj)


# ---------------------------------------------------------------- 勾选流程（假界面）
VIEWS = {0: 0, 3: 4, 13: 8}   # 滚动累计格数 → 第一完整行（模拟真机：顶部 0..5、中段 4..9、到底 8..13）


class FakeBonusUi(object):
    def __init__(self, checked=(), broken=()):
        self.checked = set(checked)
        self.broken = set(broken)       # 点了没反应的项
        self.scrolled = 0
        self.opened = False
        self.calls = []

    def _first(self):
        return VIEWS[min(VIEWS, key=lambda k: abs(k - self.scrolled))]

    def open(self, side):
        self.calls.append(("open", side))
        self.opened = True
        self.scrolled = 0                # 每次打开回到顶部
        return True

    def close(self):
        self.calls.append(("close",))
        self.opened = False
        return True

    def read(self):
        assert self.opened
        first = self._first()
        rows = []
        for col in (0, 1):
            col_names = bonus.BONUS_COLUMNS[col]
            for index in range(first, min(first + 6, len(col_names))):
                name = col_names[index]
                rows.append({"name": name, "col": col, "top": 190 + (index - first) * ROW_GAP,
                             "checked": name in self.checked, "score": 1.0})
        return rows

    def count(self, side):
        assert not self.opened
        self.calls.append(("count", side))
        return min(len(self.checked), 4)

    def click(self, x, y):
        first = self._first()
        col = 0 if x == bonus.LABEL_CLICK_X[0] else 1
        index = first + (y - bonus.ROW_HEIGHT // 2 - 190) // ROW_GAP
        name = bonus.BONUS_COLUMNS[col][index]
        self.calls.append(("click", name))
        if name not in self.broken:
            self.checked.symmetric_difference_update({name})

    def scroll(self, notches):
        self.calls.append(("scroll", notches))
        self.scrolled += notches

    def sleep(self, seconds):
        pass


def test_apply_empty_and_already_empty_does_not_open():
    ui = FakeBonusUi()
    report = bonus.apply_bonus(ui, "left", [])
    assert report["verified"] == "count"
    assert ui.calls == [("count", "left")]


def test_apply_top_items_uses_count_without_scroll():
    ui = FakeBonusUi(checked={"强敌限制"})
    report = bonus.apply_bonus(ui, "right", ["战意强化"])
    assert ui.checked == {"战意强化"}
    assert report["verified"] == "count" and report["foreground_scrolls"] == 0
    assert not any(call[0] == "scroll" for call in ui.calls)


def test_apply_bottom_leftover_triggers_full_pass():
    ui = FakeBonusUi(checked={"溯灵强化"})
    report = bonus.apply_bonus(ui, "left", ["战意强化"])
    assert ui.checked == {"战意强化"}
    assert report["verified"] == "full"
    assert report["foreground_scrolls"] == 2
    assert set(report["states"]) == set(bonus.BONUS_NAMES)


def test_apply_bottom_item_scrolls_and_checks():
    ui = FakeBonusUi()
    report = bonus.apply_bonus(ui, "right", ["多职协同", "溯灵强化"])
    assert ui.checked == {"多职协同", "溯灵强化"}
    assert report["verified"] == "full"
    assert [call for call in ui.calls if call[0] == "scroll"] == [("scroll", 3), ("scroll", 7)] \
        or [call for call in ui.calls if call[0] == "scroll"] == [("scroll", 3), ("scroll", 10)]


def test_apply_four_items_full_pass_without_count_check():
    names = ["环境变换", "战意强化", "繁花成阵", "强敌限制"]
    ui = FakeBonusUi()
    report = bonus.apply_bonus(ui, "left", names)
    assert ui.checked == set(names)
    assert report["verified"] == "full"
    # 恰好 4 项时主界面条数分辨不出「有没有第 5 项」，只靠整表核对，不数条数
    assert ("count", "left") not in ui.calls[1:]
    assert ui.calls[-1] == ("close",)


def test_apply_raises_when_click_has_no_effect():
    ui = FakeBonusUi(broken={"战意强化"})
    with pytest.raises(bonus.BonusError, match="战意强化"):
        bonus.apply_bonus(ui, "left", ["战意强化"])


def test_apply_rejects_unknown_name():
    with pytest.raises(bonus.BonusError):
        bonus.apply_bonus(FakeBonusUi(), "left", ["乱写"])


# ---------------------------------------------------------------- 接入单场编排
def test_run_one_applies_bonus_after_imports_before_capture(tmp_path):
    seen = []

    def apply_bonus(side, names):
        seen.append((side, names))
        deps._record("apply_bonus", side)
        return {"side": side, "verified": "count"}

    deps = FakeDeps(apply_bonus=apply_bonus)
    exp = _experiment(bonus={"left": [], "right": ["战意强化"]})
    result = runner.run_one(exp, [8000], deps, str(tmp_path))
    assert result["status"] == "found"
    assert seen == [("left", []), ("right", ["战意强化"])]
    names = [call[0] for call in deps.calls]
    assert names.index("paste_import") < names.index("apply_bonus") < names.index("start_capture")
    assert result["runs"][0]["bonus"]["right"]["verified"] == "count"
    assert result["bonus"] == {"left": [], "right": ["战意强化"]}


def test_run_one_bonus_failure_skips_capture(tmp_path):
    def apply_bonus(side, names):
        raise bonus.BonusError("读不出来")

    deps = FakeDeps(apply_bonus=apply_bonus)
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))
    assert result["status"] == "failed"
    assert result["failure_kind"] == "other"
    assert "特殊加成" in result["reason"] and "读不出来" in result["reason"]
    assert not deps._called("start_capture")


def test_run_one_declared_bonus_without_dep_fails(tmp_path):
    deps = FakeDeps()
    result = runner.run_one(_experiment(bonus={"left": ["女性强化"], "right": []}),
                            [8000], deps, str(tmp_path))
    assert result["status"] == "failed"
    assert "apply_bonus" in result["reason"]
    assert not deps._called("start_capture")


def test_run_one_left_trial_during_bonus_stops(tmp_path):
    def apply_bonus(side, names):
        raise ui_trial.LeftTrial("退到大厅")

    deps = FakeDeps(apply_bonus=apply_bonus)
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))
    assert result["failure_kind"] == "lost"


def test_bonus_panel_state_has_back_step():
    assert ui_trial.STATE_BONUS_PANEL in ui_trial.REQUIRED_STATES
    assert ui_trial._BACK_STEPS[ui_trial.STATE_BONUS_PANEL] == bonus.PANEL_CLOSE
