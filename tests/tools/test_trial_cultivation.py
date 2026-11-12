# -*- coding: utf-8 -*-
"""精灵试用「养成方案」切换（`tools/trial_auto/cultivation.py`）的单元测试。

覆盖规格 `docs/research/2026-10-26-试用跑批养成方案切换与阵型加成修复-规格.md` A 部分：

- 9 个格子的「配」坐标、方案页签/养成页签坐标；
- 颜色判定（蓝色方案、金色养成、灰色未选、深色标题不误判、恰好 1 个才算打开）；
- 批次字段 `cultivation` / `cultivation_scheme` 的解析与报错；
- `apply_cultivation` 的完整流程（假界面记录点击、按点击更新假像素）；
- 接入 `runner` 单场编排（次序、失败分类、结果进 manifest）。

像素用合成画面构造，界面用假对象，不碰真实游戏。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client.formation_code import game_encode                 # noqa: E402
from tests.tools.test_trial_auto import FakeDeps, _batch_obj, _experiment  # noqa: E402
from tools.trial_auto import batch as batch_mod                   # noqa: E402
from tools.trial_auto import cultivation                         # noqa: E402
from tools.trial_auto import manual_check, runner, run_batch, ui_trial  # noqa: E402

VIEWPORT = (960, 560)
WHITEBOARD_RACE = 166645
# A1 实测颜色
SCHEME_BLUE = (150, 183, 223)
SCHEME_GRAY = (191, 182, 153)
PRESET_GOLD_A = (151, 118, 40)
PRESET_GOLD_B = (175, 142, 50)
PRESET_GRAY = (150, 144, 146)
PRESET_DARK_TITLE = (110, 93, 61)      # 左边「基础方案」深色标题，不是页签


# ---------------------------------------------------------------- 合成画面
def _pixels(blocks=(), fill=(40, 40, 40), size=5, width=VIEWPORT[0], height=VIEWPORT[1]):
    """BGRA 画面：整块填 `fill`，`blocks` 是 `[(x, y, (r, g, b)), ...]` 的 size×size 色块。"""
    data = bytearray(bytes((fill[2], fill[1], fill[0], 255)) * (width * height))
    border = size // 2
    for x, y, color in blocks:
        for yy in range(y - border, y - border + size):
            for xx in range(x - border, x - border + size):
                if not (0 <= xx < width and 0 <= yy < height):
                    continue
                index = (yy * width + xx) * 4
                data[index:index + 3] = bytes((color[2], color[1], color[0]))
    return width, height, bytes(data)


def _scheme_blocks(selected=None, color=SCHEME_BLUE):
    blocks = []
    for number in cultivation.SCHEME_NUMBERS:
        blocks.append(cultivation.scheme_point(number)
                      + (color if number == selected else SCHEME_GRAY,))
    return blocks


def _preset_blocks(selected=None):
    blocks = []
    for name in cultivation.CULTIVATION_NAMES:
        blocks.append(cultivation.preset_point(name)
                      + (PRESET_GOLD_A if name == selected else PRESET_GRAY,))
    return blocks


# 假界面用同一份 BGRA 画面：点击后按坐标重画色块，read() 真的走 read_panel 的像素判定
PANEL_BG = (40, 40, 40)
_CANVAS_FILL = bytes((PANEL_BG[2], PANEL_BG[1], PANEL_BG[0], 255)) * (VIEWPORT[0] * VIEWPORT[1])


def _new_canvas():
    return bytearray(_CANVAS_FILL)


def _paint_block(canvas, x, y, color):
    """在画面上画 5×5 色块（与 `block_color` 的取样块一致）。"""
    for yy in range(y - 2, y + 3):
        for xx in range(x - 2, x + 3):
            index = (yy * VIEWPORT[0] + xx) * 4
            canvas[index:index + 3] = bytes((color[2], color[1], color[0]))


# ================================================================ 坐标
def test_slot_points_all_nine():
    expected = {
        0: (492, 195), 1: (492, 309), 2: (492, 424),
        3: (379, 195), 4: (379, 309), 5: (379, 424),
        6: (264, 195), 7: (264, 309), 8: (264, 424),
    }
    assert dict((slot, cultivation.slot_point(slot)) for slot in range(9)) == expected


@pytest.mark.parametrize("slot", [-1, 9, 1.5, "0", True, None])
def test_slot_point_rejects_invalid(slot):
    with pytest.raises(ValueError):
        cultivation.slot_point(slot)


def test_scheme_and_preset_points():
    assert [cultivation.scheme_point(number)[0] for number in cultivation.SCHEME_NUMBERS] \
        == [344, 425, 506, 588, 669, 749]
    assert [cultivation.scheme_point(number)[1] for number in cultivation.SCHEME_NUMBERS] \
        == [103] * 6
    assert cultivation.preset_point("至尊") == (539, 146)
    assert cultivation.preset_point("完美") == (623, 146)
    assert cultivation.preset_point("超完美") == (707, 146)
    with pytest.raises(ValueError):
        cultivation.scheme_point(0)
    with pytest.raises(ValueError):
        cultivation.preset_point("乱写")


@pytest.mark.parametrize("number", [0, 7, 1.0, True, "1", None])
def test_scheme_point_rejects_non_int(number):
    # True 在 Python 里等于 1、1.0 也等于 1：方案号必须是**非布尔的整数**
    with pytest.raises(ValueError):
        cultivation.scheme_point(number)
    assert cultivation.is_scheme_number(1) is True
    assert cultivation.is_scheme_number(True) is False
    assert cultivation.is_scheme_number(1.0) is False


# ================================================================ 颜色判定
def test_scheme_blue_detection():
    pixels = _pixels(_scheme_blocks(selected=3))
    assert cultivation.read_schemes(pixels) == [False, False, True, False, False, False]
    assert cultivation.read_panel(pixels)["scheme"] == 3


def test_preset_gold_gray_and_dark_title():
    # 金色选中：两种实测金色都认
    for gold in (PRESET_GOLD_A, PRESET_GOLD_B):
        blocks = [cultivation.preset_point("超完美") + (gold,)]
        assert cultivation.is_preset_selected(_pixels(blocks), "超完美") is True
    # 未选中的灰色不认
    blocks = [cultivation.preset_point("完美") + (PRESET_GRAY,)]
    assert cultivation.is_preset_selected(_pixels(blocks), "完美") is False
    # 「基础方案」深色标题（R - B 只有 49）即使出现在页签位置也不能当成金色
    blocks = [cultivation.preset_point("至尊") + (PRESET_DARK_TITLE,)]
    assert cultivation.is_preset_selected(_pixels(blocks), "至尊") is False


def test_read_panel_requires_exactly_one_blue():
    # 恰好 1 个蓝色：面板已打开，scheme 就是它
    assert cultivation.read_panel(_pixels(_scheme_blocks(selected=1)))["scheme"] == 1
    # 0 个蓝色：没打开
    assert cultivation.read_panel(_pixels(_scheme_blocks()))["scheme"] is None
    # 2 个蓝色：也判没打开（不能猜是哪一只的方案）
    two = _scheme_blocks(selected=1)
    two.append(cultivation.scheme_point(4) + (SCHEME_BLUE,))
    assert cultivation.read_panel(_pixels(two))["scheme"] is None


def test_read_panel_preset_single_gold():
    assert cultivation.read_panel(_pixels(_preset_blocks(selected="完美")))["preset"] == "完美"
    assert cultivation.read_panel(_pixels(_preset_blocks()))["preset"] is None
    two = _preset_blocks(selected="完美")
    two.extend(cultivation.preset_point("至尊") + (PRESET_GOLD_B,) for _ in (0,))
    assert cultivation.read_panel(_pixels(two))["preset"] is None


def test_read_panel_out_of_bounds_is_not_selected():
    # 画面比坐标小（截图失败之类）时不能抛异常，按「都没选中」处理
    pixels = _pixels(width=10, height=10)
    panel = cultivation.read_panel(pixels)
    assert panel["scheme"] is None and panel["preset"] is None
    assert panel["schemes"] == [False] * 6


def test_read_panel_uses_content_offset():
    # 窗口像素 → 内容坐标的偏移（标题栏/边框）要转过去
    offset = (11, 23)
    blocks = [(cultivation.scheme_point(2)[0] + offset[0],
               cultivation.scheme_point(2)[1] + offset[1], SCHEME_BLUE)]
    pixels = _pixels(blocks)
    assert cultivation.read_panel(pixels, offset=offset)["scheme"] == 2
    assert cultivation.read_panel(pixels, offset=(0, 0))["scheme"] is None


# ================================================================ 批次字段
def test_parse_cultivation_forms():
    assert cultivation.parse_cultivation(None) == {"left": None, "right": None}
    assert cultivation.parse_cultivation("超完美") == {"left": "超完美", "right": "超完美"}
    assert cultivation.parse_cultivation(" 完美 ") == {"left": "完美", "right": "完美"}
    assert cultivation.parse_cultivation({"left": "至尊"}) == {"left": "至尊", "right": None}
    assert cultivation.parse_cultivation({"left": None, "right": "超完美"}) == \
        {"left": None, "right": "超完美"}


@pytest.mark.parametrize("value", [
    5, 1.5, True, [], "无敌", {"both": "超完美"}, {"left": "乱写"}, {"left": 3},
])
def test_parse_cultivation_rejects_bad_values(value):
    with pytest.raises(ValueError):
        cultivation.parse_cultivation(value)


def test_parse_batch_reads_cultivation_and_scheme():
    obj = _batch_obj()
    obj["cultivation_scheme"] = 3
    obj["experiments"][0]["cultivation"] = "超完美"
    parsed = batch_mod.parse_batch(obj)
    assert parsed["cultivation_scheme"] == 3
    assert parsed["experiments"][0]["cultivation"] == {"left": "超完美", "right": "超完美"}

    default = batch_mod.parse_batch(_batch_obj())
    assert default["cultivation_scheme"] == 6
    assert default["experiments"][0]["cultivation"] == {"left": None, "right": None}


def test_parse_batch_rejects_bad_cultivation_with_experiment_and_value():
    obj = _batch_obj()
    obj["experiments"][0]["cultivation"] = "无敌"
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    message = str(info.value)
    assert "第 1 条" in message and "无敌" in message

    obj["experiments"][0]["cultivation"] = 5
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    message = str(info.value)
    assert "第 1 条" in message and "5" in message


@pytest.mark.parametrize("scheme", [0, 7, -1, True, "6", 1.5, [1], {}])
def test_parse_batch_rejects_bad_cultivation_scheme(scheme):
    obj = _batch_obj()
    obj["cultivation_scheme"] = scheme
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    assert "cultivation_scheme" in str(info.value)


@pytest.mark.parametrize("scheme", [1, 2, 3, 4, 5, 6])
def test_parse_batch_accepts_cultivation_scheme_range(scheme):
    obj = _batch_obj()
    obj["cultivation_scheme"] = scheme
    assert batch_mod.parse_batch(obj)["cultivation_scheme"] == scheme


def test_setting_text():
    assert cultivation.setting_text({"left": "超完美", "right": None}) == \
        "左阵 超完美、右阵 不动（方案 6）"
    assert cultivation.setting_text({"left": None, "right": "完美"}, 3) == \
        "左阵 不动、右阵 完美（方案 3）"


# ================================================================ 代码 → 要切的格子
def _code(pets):
    return game_encode({"v": 0, "ps": pets, "i": 17, "a": 0})


def test_slots_to_configure_keeps_main_and_link_skips_attach_and_whiteboard():
    code = _code([
        {"p": 0, "r": 6400},
        {"p": 2, "r": WHITEBOARD_RACE},                          # 白板：没有养成模板
        {"p": 4, "r": 6401, "ar": 2, "a": {"r": 6402}},          # 同格附属：没有单独的卡
        {"p": 6, "r": 6403, "ar": 1, "a": {"p": 7, "r": 6404}},  # 契约/召唤：占 7 号格
    ])
    assert cultivation.slots_to_configure(code) == [(0, 6400), (4, 6401), (6, 6403), (7, 6404)]


def test_slots_to_configure_invalid_code_is_empty():
    assert cultivation.slots_to_configure("不是代码") == []


# ================================================================ 切换流程（假界面）
class FakeCultivationUi(object):
    """记录点击、按点击更新面板状态的假界面（每个格子各自一套方案/养成）。"""

    def __init__(self, schemes=None, presets=None, fail_open=0, broken_schemes=(),
                 broken_presets=(), extra_gold=(), enter_ok=True, close_panel_ok=True,
                 close_lineup_ok=True, scheme_presets=None):
        self.schemes = dict(schemes or {})
        # {(格, 方案号): 养成页签}：游戏里每个方案各有自己的养成页签，切方案时连带切换
        self.scheme_presets = dict(scheme_presets or {})
        self.presets = dict(presets or {})
        self.fail_open = fail_open
        self.broken_schemes = set(broken_schemes)
        self.broken_presets = set(broken_presets)
        self.extra_gold = set(extra_gold)
        self.enter_ok = enter_ok
        self.close_panel_ok = close_panel_ok
        self.close_lineup_ok = close_lineup_ok
        self.opened = False
        self.slot = None
        self.calls = []
        self.clicks = []
        self.canvas = _new_canvas()

    def _repaint(self):
        """按当前面板状态重画假像素（只有打开面板时才有页签色块）。"""
        self.canvas = _new_canvas()
        if not self.opened:
            return
        scheme = self.schemes.get(self.slot, cultivation.DEFAULT_SCHEME)
        preset = self.presets.get(self.slot, "超完美")
        _paint_block(self.canvas, *cultivation.scheme_point(scheme), color=SCHEME_BLUE)
        for name in cultivation.CULTIVATION_NAMES:
            if name == preset or name in self.extra_gold:
                _paint_block(self.canvas, *cultivation.preset_point(name), color=PRESET_GOLD_A)

    def enter_lineup(self, side):
        self.calls.append(("enter_lineup", side))
        return self.enter_ok

    def close_lineup(self):
        self.calls.append(("close_lineup",))
        return self.close_lineup_ok

    def close_panel(self):
        self.calls.append(("close_panel", self.slot))
        self.opened = False
        self._repaint()
        return self.close_panel_ok

    def click(self, x, y):
        self.clicks.append((x, y))
        for slot in range(9):
            if (x, y) == cultivation.slot_point(slot):
                if self.fail_open > 0:      # 模拟「配」点了没反应
                    self.fail_open -= 1
                    return
                self.opened, self.slot = True, slot
                self.calls.append(("open", slot))
                self._repaint()
                return
        if not self.opened:
            return
        for number in cultivation.SCHEME_NUMBERS:
            if (x, y) == cultivation.scheme_point(number):
                self.calls.append(("scheme", number))
                if number not in self.broken_schemes:
                    self.schemes[self.slot] = number
                    if (self.slot, number) in self.scheme_presets:
                        self.presets[self.slot] = self.scheme_presets[(self.slot, number)]
                    self._repaint()
                return
        for name in cultivation.CULTIVATION_NAMES:
            if (x, y) == cultivation.preset_point(name):
                self.calls.append(("preset", name))
                if name not in self.broken_presets:
                    self.presets[self.slot] = name
                    self._repaint()
                return

    def read(self):
        self.calls.append(("read",))
        return cultivation.read_panel((VIEWPORT[0], VIEWPORT[1], bytes(self.canvas)))


def _clicks_at(ui, point):
    return sum(1 for click in ui.clicks if click == point)


def test_apply_preset_none_does_nothing():
    ui = FakeCultivationUi()
    report = cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]),
                                           None, 6)
    # 规格 A4 第 1 步：preset 为 None 时报告只有 side/preset/slots 三项
    assert report == {"side": "left", "preset": None, "slots": []}
    assert ui.calls == [] and ui.clicks == []


def test_apply_already_target_does_not_click_tabs():
    ui = FakeCultivationUi(schemes={0: 6}, presets={0: "超完美"})
    code = _code([{"p": 0, "r": 6400}])
    report = cultivation.apply_cultivation(ui, "left", code, "超完美", 6)
    assert report["slots"] == [{"slot": 0, "race": 6400, "scheme_before": 6,
                                "preset_before": "超完美", "clicked": ["配", "关闭"]}]
    assert ui.clicks == [cultivation.slot_point(0)]
    assert not any(call[0] in ("scheme", "preset") for call in ui.calls)


def test_apply_rechecks_preset_after_switching_scheme():
    # 2026-10-26 验收发现：方案 3 已是超完美、方案 6 是完美。切到方案 6 后必须按新状态再点超完美，
    # 不能因为打开时读到「超完美」就跳过
    ui = FakeCultivationUi(schemes={0: 3}, presets={0: "超完美"}, scheme_presets={(0, 6): "完美"})
    report = cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6)
    assert ui.schemes[0] == 6 and ui.presets[0] == "超完美"
    entry = report["slots"][0]
    assert entry["preset_before"] == "超完美"
    assert entry["clicked"] == ["配", "方案6", "超完美", "关闭"]


def test_apply_switches_scheme_and_preset():
    ui = FakeCultivationUi(schemes={4: 2}, presets={4: "完美"})
    code = _code([{"p": 4, "r": 6400}])
    report = cultivation.apply_cultivation(ui, "right", code, "超完美", 5)
    assert report["side"] == "right" and report["scheme"] == 5
    assert ui.schemes[4] == 5 and ui.presets[4] == "超完美"
    assert _clicks_at(ui, cultivation.scheme_point(5)) == 1
    assert _clicks_at(ui, cultivation.preset_point("超完美")) == 1
    entry = report["slots"][0]
    assert entry["scheme_before"] == 2 and entry["preset_before"] == "完美"
    assert entry["clicked"] == ["配", "方案5", "超完美", "关闭"]
    assert ("enter_lineup", "right") in ui.calls and ("close_lineup",) in ui.calls


def test_apply_skips_whiteboard_and_attach():
    code = _code([
        {"p": 0, "r": 6400},
        {"p": 2, "r": WHITEBOARD_RACE},
        {"p": 4, "r": 6401, "ar": 2, "a": {"r": 6402}},
        {"p": 6, "r": 6403, "ar": 1, "a": {"p": 7, "r": 6404}},
    ])
    ui = FakeCultivationUi()
    report = cultivation.apply_cultivation(ui, "left", code, "超完美", 6)
    assert [entry["slot"] for entry in report["slots"]] == [0, 4, 6, 7]
    opened = [call[1] for call in ui.calls if call[0] == "open"]
    assert opened == [0, 4, 6, 7]
    for skipped in (2,):
        assert _clicks_at(ui, cultivation.slot_point(skipped)) == 0


def test_apply_retries_open_once():
    ui = FakeCultivationUi(schemes={0: 6}, presets={0: "超完美"}, fail_open=1)
    report = cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]),
                                           "超完美", 6)
    assert report["slots"][0]["slot"] == 0
    assert _clicks_at(ui, cultivation.slot_point(0)) == 2      # 第一次没反应，重点一次
    assert report["slots"][0]["clicked"] == ["配", "配", "关闭"]


def test_apply_open_failure_raises_after_retry():
    ui = FakeCultivationUi(fail_open=2)
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6)
    message = str(info.value)
    assert "左阵" in message and "0 号格" in message and "配" in message
    assert _clicks_at(ui, cultivation.slot_point(0)) == 2


def test_apply_scheme_failure_retries_then_raises():
    ui = FakeCultivationUi(broken_schemes={5})
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 5)
    message = str(info.value)
    assert "左阵" in message and "方案 5" in message
    assert _clicks_at(ui, cultivation.scheme_point(5)) == 2


def test_apply_preset_failure_retries_then_raises():
    # 初始养成不是目标（「完美」），点「超完美」没反应：重点 1 次后报错
    ui = FakeCultivationUi(presets={0: "完美"}, broken_presets={"超完美"})
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "right", _code([{"p": 0, "r": 6400}]), "超完美", 6)
    message = str(info.value)
    assert "右阵" in message and "超完美" in message
    assert _clicks_at(ui, cultivation.preset_point("超完美")) == 2


def test_apply_preset_other_tab_gold_is_failure():
    # 点了之后目标变金、但另一个还是金色：状态不对，重试后报错
    ui = FakeCultivationUi(extra_gold={"至尊"})
    with pytest.raises(cultivation.CultivationError):
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6)


def test_apply_close_panel_failure_raises():
    ui = FakeCultivationUi(schemes={0: 6}, presets={0: "超完美"}, close_panel_ok=False)
    with pytest.raises(cultivation.CultivationError, match="关闭养成方案面板"):
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6)


def test_apply_close_lineup_failure_raises():
    ui = FakeCultivationUi(schemes={0: 6}, presets={0: "超完美"}, close_lineup_ok=False)
    with pytest.raises(cultivation.CultivationError, match="关闭布阵页"):
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6)


def test_apply_enter_lineup_failure_raises():
    ui = FakeCultivationUi(enter_ok=False)
    with pytest.raises(cultivation.CultivationError, match="布阵页"):
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6)
    assert ui.clicks == []


@pytest.mark.parametrize("preset,scheme", [("乱写", 6), ("超完美", 0), ("超完美", 7),
                                           ("超完美", True), ("超完美", 1.0)])
def test_apply_rejects_bad_arguments(preset, scheme):
    ui = FakeCultivationUi()
    with pytest.raises(cultivation.CultivationError):
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), preset, scheme)
    assert ui.clicks == []


def test_apply_code_without_units_only_enters_and_leaves_lineup():
    ui = FakeCultivationUi()
    report = cultivation.apply_cultivation(ui, "left", "坏代码", "超完美", 6)
    assert report["slots"] == [] and ui.clicks == []
    assert ("enter_lineup", "left") in ui.calls and ("close_lineup",) in ui.calls


# ================================================================ 接入单场编排
def _cultivation_log(scheme=6, preset="超完美", slots=None):
    return {"side": "left", "preset": preset, "scheme": scheme, "slots": slots or []}


def test_run_one_applies_cultivation_after_imports_before_bonus(tmp_path):
    seen = []
    deps = FakeDeps()

    def apply_cultivation(side, code, preset, scheme):
        seen.append((side, code, preset, scheme))
        deps._record("apply_cultivation", side)
        return _cultivation_log(scheme, preset)

    def apply_bonus(side, names):
        deps._record("apply_bonus", side)
        return {"side": side, "verified": "count"}

    deps.apply_cultivation = apply_cultivation
    deps.apply_bonus = apply_bonus
    exp = _experiment(cultivation={"left": "超完美", "right": None})
    result = runner.run_one(exp, [8000], deps, str(tmp_path))

    assert result["status"] == "found"
    assert seen == [("left", exp["left_code"], "超完美", 6)]
    names = [call[0] for call in deps.calls]
    assert names.index("paste_import") < names.index("apply_cultivation")
    assert names.index("apply_cultivation") < names.index("apply_bonus")
    assert names.index("apply_bonus") < names.index("start_capture")
    assert result["runs"][0]["cultivation"]["left"]["preset"] == "超完美"
    assert result["cultivation"] == {"left": "超完美", "right": None}


def test_run_one_passes_cultivation_scheme(tmp_path):
    seen = []
    deps = FakeDeps()
    deps.apply_cultivation = lambda side, code, preset, scheme: seen.append(
        (side, preset, scheme)) or _cultivation_log()
    result = runner.run_one(_experiment(cultivation={"right": "完美"}), [8000], deps,
                            str(tmp_path), cultivation_scheme=3)
    assert result["status"] == "found"
    assert seen == [("right", "完美", 3)]


def test_run_one_declared_cultivation_without_dep_fails(tmp_path):
    deps = FakeDeps()
    result = runner.run_one(_experiment(cultivation={"left": "超完美", "right": None}),
                            [8000], deps, str(tmp_path))
    assert result["status"] == "failed"
    assert result["failure_kind"] == "other"
    assert result["reason"] == "实验声明了养成方案，但没有注入 apply_cultivation，无法设置"
    assert not deps._called("start_capture")


def test_run_one_cultivation_failure_skips_capture(tmp_path):
    deps = FakeDeps()

    def apply_cultivation(side, code, preset, scheme):
        raise cultivation.CultivationError("读不出面板")

    deps.apply_cultivation = apply_cultivation
    result = runner.run_one(_experiment(cultivation={"left": "超完美", "right": None}),
                            [8000], deps, str(tmp_path))
    assert result["status"] == "failed"
    assert result["failure_kind"] == "other"
    assert "设置我方养成方案失败" in result["reason"]
    assert "读不出面板" in result["reason"]
    assert not deps._called("start_capture")


def test_run_one_right_cultivation_failure_mentions_opponent(tmp_path):
    deps = FakeDeps()
    deps.apply_cultivation = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        cultivation.CultivationError("面板不对"))
    result = runner.run_one(_experiment(cultivation={"right": "至尊"}), [8000], deps,
                            str(tmp_path))
    assert "设置对手养成方案失败" in result["reason"]
    assert not deps._called("start_capture")


def test_run_one_cultivation_left_trial_stops(tmp_path):
    deps = FakeDeps()

    def apply_cultivation(*_args, **_kwargs):
        raise ui_trial.LeftTrial("退到大厅")

    deps.apply_cultivation = apply_cultivation
    result = runner.run_one(_experiment(cultivation={"left": "超完美"}), [8000], deps,
                            str(tmp_path))
    assert result["failure_kind"] == "lost"


def test_run_one_cultivation_aborted_stops(tmp_path):
    deps = FakeDeps()

    def apply_cultivation(*_args, **_kwargs):
        raise runner.Aborted("检测到 ESC")

    deps.apply_cultivation = apply_cultivation
    result = runner.run_one(_experiment(cultivation={"left": "超完美"}), [8000], deps,
                            str(tmp_path))
    assert result["failure_kind"] == "aborted"
    assert result["aborted"] is True


def test_run_one_cultivation_without_declaration_does_not_call(tmp_path):
    deps = FakeDeps()
    deps.apply_cultivation = lambda *_args, **_kwargs: pytest.fail("没声明养成时不该调用")
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))
    assert result["status"] == "found"


def test_run_one_cultivation_must_return_to_setup(tmp_path):
    deps = FakeDeps()
    deps.apply_cultivation = lambda side, code, preset, scheme: _cultivation_log()
    waits = {"count": 0}

    def wait_state(name, timeout):
        if name == ui_trial.STATE_TRIAL_SETUP:
            waits["count"] += 1
            return waits["count"] == 1      # 只放过最开始那一次，设完养成后判失败
        return True

    deps.wait_state = wait_state
    result = runner.run_one(_experiment(cultivation={"left": "超完美"}), [8000], deps,
                            str(tmp_path))
    assert result["status"] == "failed"
    assert "养成方案" in result["reason"] and "摆阵主界面" in result["reason"]


def test_batch_manifest_records_cultivation(tmp_path):
    batch = batch_mod.parse_batch({
        "name": "养成批次",
        "cultivation_scheme": 4,
        "experiments": [{"name": "trial-a",
                         "left_code": _code([{"p": 0, "r": 6400}, {"p": 2, "r": 6401}]),
                         "right_code": _code([{"p": 0, "r": 6402}]),
                         "cultivation": {"left": "超完美", "right": "完美"}}],
    })
    deps = FakeDeps()
    deps.apply_cultivation = lambda side, code, preset, scheme: _cultivation_log(scheme, preset)
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert outcome["results"][0]["status"] == "found"
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["cultivation_scheme"] == 4
    entry = manifest["experiments"][0]
    assert entry["cultivation"] == {"left": "超完美", "right": "完美"}
    run = entry["runs"][0]
    assert run["cultivation"]["left"]["scheme"] == 4
    assert run["cultivation"]["right"]["preset"] == "完美"


# ================================================================ 启动确认与 dry run
def test_setup_lines_print_cultivation_per_experiment():
    batch = batch_mod.parse_batch({
        "name": "养成批次",
        "cultivation_scheme": 3,
        "experiments": [
            {"name": "e1", "left_code": _code([{"p": 0, "r": 6400}]),
             "right_code": _code([{"p": 0, "r": 6402}]), "cultivation": "超完美"},
            {"name": "e2", "left_code": _code([{"p": 0, "r": 6400}]),
             "right_code": _code([{"p": 0, "r": 6402}])},
        ],
    })
    text = "\n".join(run_batch._setup_lines(batch))
    assert "e1：左阵 超完美、右阵 超完美（方案 3）" in text
    assert "e2：左阵 不动、右阵 不动（方案 3）" in text


def test_dry_run_prints_cultivation(tmp_path, capsys, monkeypatch):
    # 2026-11-12：--dry-run 现在会离线读缓存做资源级预检，但**仍然不联网**
    monkeypatch.setattr(run_batch, "fetch_all",
                        lambda *_a, **_k: pytest.fail("--dry-run 不许联网"))
    monkeypatch.setattr(run_batch, "_load_src_offline", lambda _dir: ({"dictionary": {}}, None))
    path = tmp_path / "batch.json"
    path.write_text(json.dumps({
        "name": "养成批次",
        "cultivation_scheme": 5,
        "experiments": [{"name": "e1", "left_code": _code([{"p": 0, "r": 6400}]),
                         "right_code": _code([{"p": 0, "r": 6402}]),
                         "cultivation": {"left": "完美"}}],
    }, ensure_ascii=False), encoding="utf-8")
    code = run_batch.main(["--batch", str(path), "--out", str(tmp_path / "out"), "--dry-run"])
    text = capsys.readouterr().out
    assert code == 0
    assert "左阵 完美、右阵 不动（方案 5）" in text


# ================================================================ manual_check 参数
def test_parse_cultivation_args():
    side, preset, code, scheme = manual_check._parse_cultivation_args(
        ["left", "超完美", "AQxxLEGEND"])
    assert (side, preset, code, scheme) == ("left", "超完美", "AQxxLEGEND", 6)
    assert manual_check._parse_cultivation_args(
        ["right", "至尊", "AQxxLEGEND", "3"]) == ("right", "至尊", "AQxxLEGEND", 3)
    for bad in (["up", "超完美", "c"], ["left", "无敌", "c"], ["left", "超完美"],
                ["left", "超完美", "c", "0"], ["left", "超完美", "c", "7"],
                ["left", "超完美", "c", "x"]):
        with pytest.raises(ValueError):
            manual_check._parse_cultivation_args(bad)
