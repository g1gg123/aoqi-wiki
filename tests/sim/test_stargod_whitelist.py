# -*- coding: utf-8 -*-
"""星神白名单与预设模板测试（需求一、二）。

验证：
1. SELECTABLE_STARGOD_IDS 恰为 39 个，包含 23/24/62/65/79/80，不含 29、41、1；
2. stargod_color 对 84/86/89/92 给「红」、91 给「金」，证据写明截图；
3. official_presets 只有完美/超完美两项；
4. _progression 返回的 entries.stargod 每行带 selectable 且与白名单一致。
"""
from aoqi_sim.scheme import (
    GOLD_SELECTABLE_STARGOD_IDS,
    PRESET_TEMPLATES,
    PURPLE_SELECTABLE_STARGOD_IDS,
    RED_SELECTABLE_STARGOD_IDS,
    SELECTABLE_STARGOD_IDS,
    official_presets,
)
from aoqi_sim.stargod_color import classify
from aoqi_sim.webserver import _progression
from tests.client.test_progression import CFG
from tests.sim.test_trial_mode import RECIPE


def test_selectable_stargod_ids_whitelist():
    assert len(SELECTABLE_STARGOD_IDS) == 39
    assert len(RED_SELECTABLE_STARGOD_IDS) == 20
    assert len(GOLD_SELECTABLE_STARGOD_IDS) == 17
    assert len(PURPLE_SELECTABLE_STARGOD_IDS) == 2
    # 包含指定编号
    for expected_id in (23, 24, 62, 65, 79, 80):
        assert expected_id in SELECTABLE_STARGOD_IDS, "必须包含编号 %d" % expected_id
    # 不含旧金星 29、星元 41、碎片 1
    for excluded_id in (29, 41, 1):
        assert excluded_id not in SELECTABLE_STARGOD_IDS, "不应包含编号 %d" % excluded_id


def test_stargod_color_classification():
    for red_id in (84, 86, 89, 92):
        info = classify(red_id)
        assert info["color"] == "红"
        assert info["quality"] == 6
        assert "截图" in info["reason"]
    gold_info = classify(91)
    assert gold_info["color"] == "金"
    assert gold_info["quality"] == 5
    assert "截图" in gold_info["reason"]


def test_official_presets_only_wanmei_and_chao_wanmei():
    assert list(PRESET_TEMPLATES.keys()) == ["完美", "超完美"]
    assert PRESET_TEMPLATES["完美"] == 2
    assert PRESET_TEMPLATES["超完美"] == 3

    set_table = {
        "2": {"name": "完美极品", "contains": "等级+超凡入圣天赋+满最高源兽+满传说石+推荐金星+满最高元魂+推荐星迹+源兽神觉满星满阶"},
        "3": {"name": "超完美极品", "contains": "等级+超凡入圣天赋+满最高源兽+满传说石+推荐红星+满最高元魂+推荐星迹+源兽神觉满星满阶"},
    }
    src = {
        "ideals": {"SET": set_table, "PET_CONFIGS": {"6982": RECIPE}},
        "dictionary": {"6982": {"raceId": 6982}},
    }
    presets = official_presets(src, 6982)
    assert len(presets) == 2
    keys = [p["key"] for p in presets]
    assert keys == ["完美", "超完美"]
    assert presets[0]["name"] == "完美极品" and presets[0]["template_id"] == 2
    assert presets[1]["name"] == "超完美极品" and presets[1]["template_id"] == 3
    assert presets[0]["available"] is True
    assert presets[1]["available"] is True


def test_progression_stargod_selectable_field():
    class SimStub:
        def __init__(self, s):
            self._src = s

        def src(self):
            return self._src

        def plugins(self):
            return []

    set_table = {
        "2": {"name": "完美极品", "contains": "完美"},
        "3": {"name": "超完美极品", "contains": "超完美"},
    }
    import copy
    custom_cfg = copy.deepcopy(CFG)
    custom_cfg.stargod[1] = {"name": "小碎片", "levels": {}}
    custom_cfg.stargod[41] = {"name": "小星元", "levels": {}}
    custom_cfg.stargod[79] = {"name": "万变金星", "levels": {8: {"desc": "万变金星", "props": ""}}}

    src = {
        "dictionary": {
            "6982": {
                "raceId": 6982,
                "groupRaceId": 0,
                "orgName": "[灵初]女帝",
                "stargodSlotMaxLevel": 8,
                "astrolabeDefine": "0|1#357|1#353|1#351|1#355|420",
                "recBadgeIdStr": "615#403|616#404",
            }
        },
        "ideals": {"SET": set_table, "PET_CONFIGS": {"6982": RECIPE}},
        "cfg": custom_cfg,
    }
    sim = SimStub(src)
    prog = _progression(sim, 6982)
    stargod_entries = prog["entries"]["stargod"]
    assert len(stargod_entries) > 0

    # 每行都包含 selectable 字段，且与白名单完全一致
    for row in stargod_entries:
        assert "selectable" in row, "星神条目 %r 缺少 selectable 字段" % (row.get("name"),)
        assert isinstance(row["selectable"], bool)
        assert row["selectable"] == (row["id"] in SELECTABLE_STARGOD_IDS)

    # 包含白名单条目与白名单外条目（不删行）
    by_id = {row["id"]: row for row in stargod_entries}
    assert by_id[66]["selectable"] is True
    assert by_id[65]["selectable"] is True
    assert by_id[80]["selectable"] is True
    assert by_id[79]["selectable"] is True
    assert by_id[1]["selectable"] is False        # 碎片未删除但 selectable 为 False
    assert by_id[41]["selectable"] is False       # 星元未删除但 selectable 为 False


def test_frontend_stargod_color_picker_cascade():
    """验证前端 unit.js 中星神下拉已优化为两级联动（先选颜色，再具体选星神）。"""
    import io
    import os
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with io.open(os.path.join(root, "web", "js", "sim", "unit.js"), encoding="utf-8") as f:
        src = f.read()

    assert "export const STARGOD_COLOR_OPTIONS" in src
    assert "colorSelect" in src
    assert "sim-stargod-color-select" in src
    assert "sim-stargod-select" in src
    assert "buildStargodOptions(pool, allEntries, value, parts, colorFilter)" in src
    # 检查 DOM 组装顺序：colorSelect 位于 select 之前
    color_idx = src.find("colorSelect,")
    select_idx = src.find("select,", color_idx)
    assert color_idx != -1 and select_idx != -1 and color_idx < select_idx
