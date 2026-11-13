# -*- coding: utf-8 -*-
"""精灵试用「养成方案」切换（`tools/trial_auto/cultivation.py`）的单元测试。

覆盖规格 `docs/research/2026-10-26-试用跑批养成方案切换与阵型加成修复-规格.md` A 部分：

- 9 个格子的「配」坐标、方案页签/养成页签坐标；
- 颜色判定（蓝色方案、金色养成、灰色未选、深色标题不误判、恰好 1 个才算打开）；
- 批次字段 `cultivation` / `cultivation_scheme` 的解析与报错；
- `apply_cultivation` 的完整流程（假界面记录点击、按点击更新假像素）；
- 接入 `runner` 单场编排（次序、失败分类、结果进 manifest）。

2026-11-13 增补（主人指示）：切不到「超完美」不再停批——

- 默认兜底：面板打不开 / 方案页签没变蓝 / 养成页签状态不对时不抛异常，记一条中文警告
  （哪侧、哪格、哪一步、读到的像素判定）后按「超完美」继续下一格与下一场；
- 严格开关 `--cultivation-strict` / 批次字段 `cultivation_strict`：打开时与 2026-11-13
  之前逐位一致（同样的中文失败原因、同样判本场失败）；
- 兜底只管界面态判定，进不了布阵页、关不掉面板/布阵页、参数非法仍然硬失败；
- 留痕进 `manifest.cultivation_fallbacks`，同一场同一侧日志只记一条汇总。

2026-11-13 第二轮（t11，修 t4 的 F1/F2/F4）：

- 兜底时**无条件关一次面板**：读不出状态（`scheme_before` 为 None）也可能是面板真的开着，
  模态面板会吃掉后续格子的点击（t4 modal2 实测），所以先关再继续；关不掉按硬失败；
- 警告前缀 `cultivation.FALLBACK_PREFIX`（「养成兜底：」）被锁住，改掉就让测试变红；
- 用例条数口径（t4 F2 更正）：HEAD 收集 **80** 条 → 兜底实现后 **101** 条（+21）→
  本轮 F1 修复后 **106** 条（+5）。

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
                 close_lineup_ok=True, scheme_presets=None, fail_open_slots=(),
                 unreadable_slots=()):
        self.schemes = dict(schemes or {})
        # {(格, 方案号): 养成页签}：游戏里每个方案各有自己的养成页签，切方案时连带切换
        self.scheme_presets = dict(scheme_presets or {})
        self.presets = dict(presets or {})
        self.fail_open = fail_open
        # 这些格子点「配」永远打不开（面板打不开的兜底测试用，不消耗 fail_open 次数）
        self.fail_open_slots = set(fail_open_slots)
        # 这些格子「面板其实开了、但像素读不出」（t4 F1 的 modal2 场景：读回全是灰）
        self.unreadable_slots = set(unreadable_slots)
        self.unreadable = False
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
        """按当前面板状态重画假像素（只有打开面板时才有页签色块）。

        `unreadable` 为真 = 面板真的开着、但截图里读不出任何页签颜色（像素判定「没打开」）。
        """
        self.canvas = _new_canvas()
        if not self.opened or self.unreadable:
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
        self.unreadable = False
        self._repaint()
        return self.close_panel_ok

    def click(self, x, y):
        self.clicks.append((x, y))
        for slot in range(9):
            if (x, y) == cultivation.slot_point(slot):
                if self.opened:
                    # 真机上养成方案面板是模态的：面板开着时点别格的「配」会被面板吃掉
                    # （t4 F1 / modal2 实测：这一吞导致后一格记「成功」而游戏里其实没切）
                    self.calls.append(("swallowed", slot))
                    return
                if slot in self.fail_open_slots:   # 这一格永远打不开面板
                    return
                if self.fail_open > 0:      # 模拟「配」点了没反应
                    self.fail_open -= 1
                    return
                self.opened, self.slot = True, slot
                # 面板真的开了，但这一格的像素读不出（读回全是灰 = 判定「没打开」）
                self.unreadable = slot in self.unreadable_slots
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
    # 严格模式（2026-11-13 之前的旧行为）：面板打不开就报错、不继续
    ui = FakeCultivationUi(fail_open=2)
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6,
                                      strict=True)
    message = str(info.value)
    assert "左阵" in message and "0 号格" in message and "配" in message
    assert _clicks_at(ui, cultivation.slot_point(0)) == 2


def test_apply_scheme_failure_retries_then_raises():
    ui = FakeCultivationUi(broken_schemes={5})
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 5,
                                      strict=True)
    message = str(info.value)
    assert "左阵" in message and "方案 5" in message
    assert _clicks_at(ui, cultivation.scheme_point(5)) == 2


def test_apply_preset_failure_retries_then_raises():
    # 初始养成不是目标（「完美」），点「超完美」没反应：重点 1 次后报错
    ui = FakeCultivationUi(presets={0: "完美"}, broken_presets={"超完美"})
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "right", _code([{"p": 0, "r": 6400}]), "超完美", 6,
                                      strict=True)
    message = str(info.value)
    assert "右阵" in message and "超完美" in message
    assert _clicks_at(ui, cultivation.preset_point("超完美")) == 2


def test_apply_preset_other_tab_gold_is_failure():
    # 点了之后目标变金、但另一个还是金色：状态不对，重试后报错
    ui = FakeCultivationUi(extra_gold={"至尊"})
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6,
                                      strict=True)
    assert "状态不对" in str(info.value)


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


# ================================================================ 兜底（主人 2026-11-13 指示）
def test_apply_open_failure_falls_back_to_ultra_and_keeps_going():
    """默认（strict=False）：面板打不开不再抛异常，记警告后按「超完美」继续下一格。

    - 不抛 CultivationError，报告带 fallback / fallback_slots（留痕）；
    - 点击次数与旧严格行为完全一样（只多点那些「配」，不额外点页签）；
    - 警告写清哪侧、哪格、哪一步、读到的像素判定（蓝色 0 个 = 面板没打开）；
    - 下一格照常切换。
    """
    code = _code([{"p": 0, "r": 6400}, {"p": 4, "r": 6401}])
    ui = FakeCultivationUi(schemes={4: 2}, presets={4: "完美"}, fail_open_slots={0})
    logs = []
    report = cultivation.apply_cultivation(ui, "left", code, "超完美", 6, log=logs.append)

    assert report["fallback"] is True
    assert [entry["slot"] for entry in report["slots"]] == [0, 4]
    assert report["slots"][0]["fallback"] is True
    assert report["slots"][0]["fallback_step"] == cultivation.STEP_OPEN_PANEL
    assert report["slots"][0]["fallback_preset"] == "超完美"
    assert report["slots"][1].get("fallback", False) is False
    # 第二格真的切成方案 6 + 超完美
    assert ui.schemes[4] == 6 and ui.presets[4] == "超完美"
    # 警告一条（每侧汇总），写明侧/格/步骤/像素判定
    warnings = [line for line in logs if line.startswith("警告：")]
    assert len(warnings) == 1
    text = warnings[0]
    assert "左阵" in text and "0 号格" in text and "面板打不开" in text
    assert "超完美" in text and "蓝色方案页签 无" in text
    # 逐格留痕也要真的写进报告（静默兜底会让这两条断言变红）
    single = report["fallback_slots"][0]["warning"]
    assert "左阵" in single and "0 号格" in single and "面板打不开" in single
    assert "像素判定：" in single and "蓝色方案页签" in single
    assert _clicks_at(ui, cultivation.slot_point(0)) == 2      # 与旧行为一样点 2 次
    # 打不开的那一格不点任何页签
    assert _clicks_at(ui, cultivation.preset_point("超完美")) == 1   # 只有第二格点过


def test_apply_wrong_preset_tab_falls_back_with_warning():
    """默认：养成页签点了状态不对（另一个还是金色）也不抛，留痕后按「超完美」继续。"""
    ui = FakeCultivationUi(extra_gold={"至尊"})
    logs = []
    report = cultivation.apply_cultivation(ui, "right", _code([{"p": 0, "r": 6400}]),
                                           "超完美", 6, log=logs.append)
    assert report["fallback"] is True
    entry = report["fallback_slots"][0]
    assert entry["slot"] == 0 and entry["step"] == cultivation.STEP_PRESET_TAB
    assert entry["preset"] == "超完美"
    assert "金色养成页签 至尊" in entry["decision"]
    assert "养成页签状态不对" in entry["warning"]
    text = "\n".join(logs)
    assert "右阵" in text and "超完美" in text and "养成页签状态不对" in text
    assert _clicks_at(ui, cultivation.preset_point("超完美")) == 2


def test_apply_scheme_tab_failure_falls_back():
    """默认：方案页签点了没变蓝也走兜底（同属「切不到」的界面态判定）。"""
    ui = FakeCultivationUi(broken_schemes={5})
    logs = []
    report = cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]),
                                           "超完美", 5, log=logs.append)
    assert report["fallback_slots"][0]["step"] == cultivation.STEP_SCHEME_TAB
    assert "蓝色方案页签 6" in report["fallback_slots"][0]["decision"]
    assert ui.close_panel_ok is True


def test_apply_fallback_always_closes_panel_even_when_state_unreadable():
    """t4 F1（medium）：面板其实已开、只是像素读不出时，兜底也必须先关一次面板。

    模态面板会吃掉后续格子的点击（t4 modal2.out 实测：0 号格变了、4 号格报告成功却仍是原样）。
    这里用假界面复现：0 号格的「配」真的打开了面板但 read() 读不出 → 兜底留痕，
    然后必须发出关闭点击；4 号格才不会被模态面板吞掉，点击序列与状态都能对上。
    """
    code = _code([{"p": 0, "r": 6400}, {"p": 4, "r": 6401}])
    ui = FakeCultivationUi(schemes={4: 2}, presets={4: "完美"}, unreadable_slots={0})
    logs = []
    report = cultivation.apply_cultivation(ui, "left", code, "超完美", 6, log=logs.append)

    # 0 号格走兜底、留痕写清「面板打不开」；读到的状态是 None（像素判定「无蓝色」）
    entry = report["fallback_slots"][0]
    assert entry["slot"] == 0 and entry["step"] == cultivation.STEP_OPEN_PANEL
    assert "蓝色方案页签 无" in entry["decision"]
    # 关键：即使 scheme_before 是 None，也必须发一次关闭并记进 clicked
    assert report["slots"][0]["scheme_before"] is None
    assert report["slots"][0]["clicked"] == ["配", "配", "关闭"]
    assert ("close_panel", 0) in ui.calls
    # 关闭之后 4 号格才点得到：面板确实被关掉，第二格不是「被吞掉还报成功」
    assert ui.opened is False
    assert [call[1] for call in ui.calls if call[0] == "open"] == [0, 4]
    # 被模态吞掉的只有 0 号格那次重试（面板当时真的开着）；4 号格一次都没被吞
    swallowed = [call[1] for call in ui.calls if call[0] == "swallowed"]
    assert swallowed == [0]
    assert ui.schemes[4] == 6 and ui.presets[4] == "超完美"
    assert report["slots"][1]["clicked"] == ["配", "方案6", "超完美", "关闭"]


def test_apply_strict_mode_does_not_click_close_panel():
    """严格模式（t4 验收第 3 条）：仍抛同型错误，且**不额外点关闭**（与 2026-11-13 之前逐位一致）。"""
    # 面板打不开：严格模式直接抛，一次关闭都不点
    ui = FakeCultivationUi(fail_open=2)
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6,
                                      strict=True)
    assert str(info.value) == ("左阵 0 号格：点了 2 次「配」都没打开养成方案面板"
                              "（6 个方案页签里蓝色不是恰好 1 个）")
    assert not any(call[0] == "close_panel" for call in ui.calls)
    # 「面板其实开着但读不出」：严格模式同样不关（旧行为就是直接失败、停批）
    ui = FakeCultivationUi(unreadable_slots={0})
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6,
                                      strict=True)
    assert "都没打开养成方案面板" in str(info.value)
    assert not any(call[0] == "close_panel" for call in ui.calls)
    # 养成页签状态不对：严格模式也不点关闭
    ui = FakeCultivationUi(extra_gold={"至尊"})
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6,
                                      strict=True)
    assert "养成页签状态不对" in str(info.value)
    assert not any(call[0] == "close_panel" for call in ui.calls)

def test_apply_fallback_close_panel_failure_is_hard_failure():
    """兜底时关不掉面板：按硬失败抛与既有同型的 CultivationError（消息逐字相同）。"""
    ui = FakeCultivationUi(close_panel_ok=False, unreadable_slots={0})
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6)
    assert str(info.value) == "左阵 0 号格：关闭养成方案面板后没有回到布阵页"
    assert ("close_panel", 0) in ui.calls      # 确实试过关闭


def test_apply_fallback_unreadable_logs_one_summary_with_prefix():
    """警告前缀「养成兜底：」被锁住（t4 F4：去掉/改写前缀必须让测试变红）。"""
    ui = FakeCultivationUi(unreadable_slots={0})
    logs = []
    cultivation.apply_cultivation(ui, "right", _code([{"p": 0, "r": 6400}]), "超完美", 6,
                                  log=logs.append)
    warnings = [line for line in logs if line.startswith("警告：")]
    assert len(warnings) == 1
    assert warnings[0].startswith("警告：" + cultivation.FALLBACK_PREFIX)
    assert cultivation.FALLBACK_PREFIX == "养成兜底："


def test_fallback_prefix_is_single_source_of_truth():
    """单格警告与每侧汇总都必须带同一个前缀常量（不能一处改一处漏）。"""
    single = cultivation.fallback_warning("left", 0, cultivation.STEP_OPEN_PANEL,
                                          "超完美", cultivation.CultivationError("x"))
    summary = cultivation.fallback_summary("left", "超完美", [
        {"slot": 0, "step": cultivation.STEP_OPEN_PANEL, "decision": "读不到"}])
    assert single.startswith(cultivation.FALLBACK_PREFIX)
    assert summary.startswith(cultivation.FALLBACK_PREFIX)
    assert cultivation.FALLBACK_PREFIX == "养成兜底："

def test_apply_open_failure_raises_after_retry_in_strict_mode():
    """严格开关打开：与 2026-11-13 之前逐位一致（报错文字、点击次数都不变）。"""
    ui = FakeCultivationUi(fail_open=2)
    with pytest.raises(cultivation.CultivationError) as info:
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6,
                                      strict=True)
    assert str(info.value) == ("左阵 0 号格：点了 2 次「配」都没打开养成方案面板"
                              "（6 个方案页签里蓝色不是恰好 1 个）")
    # 严格模式抛的是普通 CultivationError（不是内部用来区分兜底的 StepError）
    assert not isinstance(info.value, cultivation.StepError)
    assert type(info.value) is cultivation.CultivationError
    assert _clicks_at(ui, cultivation.slot_point(0)) == 2


def test_apply_hard_failures_still_raise_with_fallback_on():
    """兜底只管「切不到」：进不了布阵页、关不掉面板/布阵页仍然抛 CultivationError。"""
    with pytest.raises(cultivation.CultivationError, match="布阵页"):
        cultivation.apply_cultivation(FakeCultivationUi(enter_ok=False), "left",
                                      _code([{"p": 0, "r": 6400}]), "超完美", 6)
    ui = FakeCultivationUi(schemes={0: 6}, presets={0: "超完美"}, close_panel_ok=False)
    with pytest.raises(cultivation.CultivationError, match="关闭养成方案面板"):
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6)
    ui = FakeCultivationUi(schemes={0: 6}, presets={0: "超完美"}, close_lineup_ok=False)
    with pytest.raises(cultivation.CultivationError, match="关闭布阵页"):
        cultivation.apply_cultivation(ui, "left", _code([{"p": 0, "r": 6400}]), "超完美", 6)
    # 参数非法照旧（兜底不会把非法养成名称/方案号放过）
    with pytest.raises(cultivation.CultivationError, match="不合法"):
        cultivation.apply_cultivation(FakeCultivationUi(), "left",
                                      _code([{"p": 0, "r": 6400}]), "乱写", 6)


def test_panel_decision_text():
    panel = cultivation.read_panel(
        _pixels(_scheme_blocks(selected=3) + _preset_blocks(selected="完美")))
    assert cultivation.panel_decision(panel) == (
        "蓝色方案页签 3；金色养成页签 完美；方案判定 3；养成判定 完美")
    assert cultivation.panel_decision(None) == (
        "蓝色方案页签 读不到；金色养成页签 读不到；方案判定 无；养成判定 无")
    assert cultivation.fallback_preset("至尊") == "超完美"


def test_fallback_summary_one_line_per_side():
    entries = [{"slot": 0, "step": cultivation.STEP_OPEN_PANEL,
                "decision": cultivation.panel_decision(None)}]
    text = cultivation.fallback_summary("right", "超完美", entries)
    assert "右阵" in text and "1 格" in text and "0 号格" in text and "超完美" in text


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
def test_parse_batch_reads_cultivation_strict():
    """批次字段 cultivation_strict：缺省 False（兜底）；给了必须是布尔值。"""
    assert batch_mod.parse_batch(_batch_obj())["cultivation_strict"] is False
    obj = _batch_obj()
    obj["cultivation_strict"] = True
    assert batch_mod.parse_batch(obj)["cultivation_strict"] is True
    obj["cultivation_strict"] = False
    assert batch_mod.parse_batch(obj)["cultivation_strict"] is False
    for bad in ("true", 1, 0, [], {}):
        obj["cultivation_strict"] = bad
        with pytest.raises(batch_mod.BatchError) as info:
            batch_mod.parse_batch(obj)
        assert "cultivation_strict" in str(info.value)


def test_parse_batch_cultivation_strict_independent_of_scheme():
    """严格开关与方案号是两个字段：只写 scheme 不会顺带打开严格模式。"""
    obj = _batch_obj(cultivation_scheme=3)
    parsed = batch_mod.parse_batch(obj)
    assert parsed["cultivation_scheme"] == 3 and parsed["cultivation_strict"] is False


def test_resolve_cultivation_strict_precedence():
    """命令行 `--cultivation-strict` 优先于批次；批次优先于默认值。"""
    assert run_batch.resolve_cultivation_strict({"cultivation_strict": True}, False) is True
    assert run_batch.resolve_cultivation_strict({"cultivation_strict": False}, True) is True
    assert run_batch.resolve_cultivation_strict({"cultivation_strict": True}, None) is True
    assert run_batch.resolve_cultivation_strict({"cultivation_strict": False}, None) is False
    # 批次里完全没这个键（旧批次文件）→ 默认兜底
    assert run_batch.resolve_cultivation_strict({"experiments": []}, None) is False


def test_run_one_real_apply_cultivation_fallback_keeps_batch_going(tmp_path):
    """端到端：真 `apply_cultivation` 走兜底时，`run_one` 仍判 found、继续抓包与核对。

    这条把「不再抛异常中断整批」锁在编排层：假界面面板打不开 -> 记警告 -> 按超完美继续
    -> runner 不进失败分支 -> 战报核对通过 -> 整条实验 found。
    """
    ui = FakeCultivationUi(fail_open_slots={0})
    code = _code([{"p": 0, "r": 6400}, {"p": 2, "r": 6401}])
    logs = []
    deps = FakeDeps()
    deps.apply_cultivation = lambda side, exp_code, preset, scheme: (
        cultivation.apply_cultivation(ui, side, exp_code, preset, scheme, log=logs.append))
    exp = _experiment(cultivation={"left": "超完美", "right": None},
                      left_code=code, right_code=_code([{"p": 0, "r": 6402}]))
    result = runner.run_one(exp, [8000], deps, str(tmp_path))

    assert result["status"] == "found", result["reason"]
    assert deps._called("start_capture") and deps._called("parse")
    left = result["runs"][0]["cultivation"]["left"]
    assert left["fallback"] is True
    assert [item["slot"] for item in left["fallback_slots"]] == [0]
    assert any(line.startswith("警告：") for line in logs)
    # 另一格（2 号格）照常打开与关闭面板（没有被前一格的兜底带偏）
    opened = [call[1] for call in ui.calls if call[0] == "open"]
    assert opened == [2]
    assert _clicks_at(ui, cultivation.slot_point(2)) == 1
    assert ("close_panel", 2) in ui.calls


def test_run_one_strict_mode_fails_and_stops_like_before(tmp_path):
    """严格开关（旧行为）：同一套假界面下 `run_one` 判失败、不开抓包。"""
    ui = FakeCultivationUi(fail_open_slots={0})
    code = _code([{"p": 0, "r": 6400}])
    deps = FakeDeps()
    deps.apply_cultivation = lambda side, exp_code, preset, scheme: (
        cultivation.apply_cultivation(ui, side, exp_code, preset, scheme, strict=True))
    exp = _experiment(cultivation={"left": "超完美", "right": None}, left_code=code,
                      right_code=_code([{"p": 0, "r": 6402}]))
    result = runner.run_one(exp, [8000], deps, str(tmp_path))

    assert result["status"] == "failed"
    assert result["failure_kind"] == "other"
    assert "设置我方养成方案失败" in result["reason"]
    assert "都没打开养成方案面板" in result["reason"]
    assert not deps._called("start_capture")

def test_batch_manifest_records_cultivation_fallback(tmp_path):
    """兜底留痕进 manifest：哪一场、哪一侧、哪一格、哪一步、警告正文都写得出来。"""
    batch = batch_mod.parse_batch({
        "name": "兜底批次",
        "experiments": [{"name": "trial-a",
                         "left_code": _code([{"p": 0, "r": 6400}, {"p": 2, "r": 6401}]),
                         "right_code": _code([{"p": 0, "r": 6402}]),
                         "cultivation": {"left": "超完美", "right": None}}],
    })
    deps = FakeDeps()

    def apply_cultivation(side, code, preset, scheme):
        entry = {"slot": 0, "race": 6400, "step": cultivation.STEP_OPEN_PANEL,
                 "preset": "超完美",
                 "reason": "左阵 0 号格：点了 2 次「配」都没打开养成方案面板",
                 "decision": cultivation.panel_decision(None),
                 "warning": "养成兜底：左阵 0 号格 面板打不开（声明「超完美」）：…"}
        return {"side": side, "preset": preset, "scheme": scheme, "slots": [],
                "fallback": True, "fallback_slots": [entry]}

    deps.apply_cultivation = apply_cultivation
    outcome = runner.run_batch(batch, deps, str(tmp_path))
    # 兜底不改变「成功」判定：战报核对通过就仍是 found，整批不停
    assert outcome["results"][0]["status"] == "found"
    assert outcome["stopped"] is False
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["cultivation_strict"] is False
    entries = manifest["cultivation_fallbacks"]
    assert len(entries) == 1
    assert entries[0]["side"] == "left" and entries[0]["slot"] == 0
    assert entries[0]["step"] == cultivation.STEP_OPEN_PANEL
    assert "左阵 0 号格" in entries[0]["warning"] and "超完美" in entries[0]["warning"]


def test_manifest_without_fallback_has_empty_list(tmp_path):
    """没走兜底时 manifest.cultivation_fallbacks 是空列表（不能是 null 或缺键）。"""
    batch = batch_mod.parse_batch(_batch_obj(names=("trial-a",)))
    deps = FakeDeps()
    deps.apply_cultivation = lambda side, code, preset, scheme: _cultivation_log()
    runner.run_batch(batch, deps, str(tmp_path))
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["cultivation_fallbacks"] == []
    assert manifest["cultivation_strict"] is False


def test_manifest_strict_flag_records_true(tmp_path):
    batch = batch_mod.parse_batch(_batch_obj(cultivation_strict=True))
    deps = FakeDeps()
    runner.run_batch(batch, deps, str(tmp_path))
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["cultivation_strict"] is True


def test_build_deps_passes_cultivation_strict(monkeypatch):
    """真机依赖里 `apply_cultivation` 要把严格开关带给真实实现（缺省 = 兜底）。"""
    captured = {}
    seen = []

    class _Stop(Exception):
        pass

    def _fake_deps(**kwargs):
        captured.update(kwargs)
        raise _Stop()

    monkeypatch.setattr(run_batch.runner, "Deps", _fake_deps)
    monkeypatch.setattr(cultivation, "apply_cultivation",
                        lambda *args, **kwargs: seen.append(kwargs.get("strict")))
    for strict, expected in ((None, False), (True, True)):
        with pytest.raises(_Stop):
            run_batch._build_deps(None, None, "out", "wm_char", lambda _m: None,
                                  {"dictionary": {}}, cultivation_strict=strict)
        captured["apply_cultivation"]("left", _code([{"p": 0, "r": 6400}]), "超完美", 6)
        assert seen[-1] is expected


def test_summary_lines_lists_cultivation_fallbacks():
    """跑批汇总里要列出兜底条数与每处位置（切不到不再悄悄发生）。"""
    outcome = {"results": [
        {"name": "trial-a", "status": "found", "reason": None,
         "cultivation": {"left": {"side": "left", "preset": "超完美", "scheme": 6,
                                  "slots": [], "fallback": True,
                                  "fallback_slots": [
                                      {"slot": 0, "step": cultivation.STEP_OPEN_PANEL,
                                       "warning": "养成兜底：左阵 0 号格 面板打不开"}]}}},
    ], "stopped": False, "stop_reason": None, "unrun": []}
    text = "\n".join(run_batch.summary_lines(outcome))
    assert "养成兜底 1 处" in text and "超完美" in text
    assert "trial-a：左阵 0 号格 面板打不开" in text
    empty = "\n".join(run_batch.summary_lines(
        {"results": [{"name": "x", "status": "found"}], "stopped": False,
         "stop_reason": None, "unrun": []}))
    assert "养成兜底" not in empty


def test_runner_cultivation_fallbacks_shape():
    """`runner.cultivation_fallbacks` 只取走了兜底的侧，并带上场次与实验名。"""
    results = [
        {"name": "trial-a", "experiment": "exp-a",
         "cultivation": {"left": {"fallback": True, "fallback_slots": [
             {"slot": 2, "step": cultivation.STEP_PRESET_TAB, "warning": "w1"}]},
                         "right": {"fallback": False, "fallback_slots": []}}},
        {"name": "trial-b", "experiment": "exp-b", "cultivation": None},
        {"name": "trial-c", "experiment": "exp-c",
         "cultivation": {"right": {"fallback": True, "fallback_slots": [
             {"slot": 0, "step": cultivation.STEP_SCHEME_TAB, "warning": "w2"}]}}},
    ]
    entries = runner.cultivation_fallbacks(results)
    assert [(item["run"], item["side"], item["slot"]) for item in entries] == [
        ("trial-a", "left", 2), ("trial-c", "right", 0)]
    assert entries[0]["experiment"] == "exp-a" and entries[0]["warning"] == "w1"

def test_setup_lines_print_cultivation_strict_mode():
    """启动确认里要写清「切不到时」到底走兜底还是旧严格行为。"""
    fallback = "\n".join(run_batch._setup_lines(batch_mod.parse_batch(_batch_obj())))
    strict = "\n".join(run_batch._setup_lines(
        batch_mod.parse_batch(_batch_obj(cultivation_strict=True))))
    assert "兜底" in fallback and "按「超完美」继续" in fallback
    assert "--cultivation-strict" in fallback
    assert "旧严格行为" in strict and "兜底" not in strict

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


def test_dry_run_other_failure_exit_codes_unchanged(tmp_path, capsys, monkeypatch):
    """兜底不碰其它失败路径：代码非法仍 1、白板没声明仍 2、资源预检问题仍 2。"""
    monkeypatch.setattr(run_batch, "fetch_all",
                        lambda *_a, **_k: pytest.fail("--dry-run 不许联网"))
    monkeypatch.setattr(run_batch, "_load_src_offline", lambda _dir: ({"dictionary": {}}, None))
    # 代码非法：预检不过 -> 退出码 1（与 2026-11-13 之前一致）
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"name": "坏代码批次", "experiments": [
        {"name": "e1", "left_code": "坏代码", "right_code": _code([{"p": 0, "r": 6402}])}
    ]}, ensure_ascii=False), encoding="utf-8")
    assert run_batch.main(["--batch", str(bad), "--out", str(tmp_path / "o"), "--dry-run"]) == 1
    # 白板代码但批次没声明 whiteboard：批次解析就拒绝 -> 退出码 2
    white = tmp_path / "white.json"
    white.write_text(json.dumps({"name": "白板批次", "experiments": [
        {"name": "e1", "left_code": _code([{"p": 0, "r": 6400}]),
         "right_code": _code([{"p": 4, "r": WHITEBOARD_RACE}])}
    ]}, ensure_ascii=False), encoding="utf-8")
    assert run_batch.main(["--batch", str(white), "--out", str(tmp_path / "o"),
                           "--dry-run"]) == 2
    assert "whiteboard" in capsys.readouterr().out

def test_dry_run_prints_cultivation_strict_from_cli(tmp_path, capsys, monkeypatch):
    """`--cultivation-strict` 在 dry run 里也要打印出来（启动前就知道会不会严格失败）。"""
    monkeypatch.setattr(run_batch, "fetch_all",
                        lambda *_a, **_k: pytest.fail("--dry-run 不许联网"))
    monkeypatch.setattr(run_batch, "_load_src_offline", lambda _dir: ({"dictionary": {}}, None))
    path = tmp_path / "batch.json"
    path.write_text(json.dumps({
        "name": "养成批次",
        "experiments": [{"name": "e1", "left_code": _code([{"p": 0, "r": 6400}]),
                         "right_code": _code([{"p": 0, "r": 6402}]),
                         "cultivation": "超完美"}],
    }, ensure_ascii=False), encoding="utf-8")
    base = ["--batch", str(path), "--out", str(tmp_path / "out"), "--dry-run"]
    assert run_batch.main(base) == 0
    fallback_out = capsys.readouterr().out
    assert "养成切不到时：兜底" in fallback_out
    assert "--cultivation-strict" in fallback_out
    assert run_batch.main(base + ["--cultivation-strict"]) == 0
    strict_out = capsys.readouterr().out
    assert "养成切不到时：旧严格行为" in strict_out
    assert "养成切不到时：兜底" not in strict_out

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
