# -*- coding: utf-8 -*-
"""精灵试用「自动选择 契约兽 / 元能技 / 幻元技」与头像↔本体映射单元测试。

结合仓库内真实官方 `peticon/*.png` / `attr/*.png` 合成游戏画面，覆盖：
1. `PetAvatarCatalog` 皮肤↔本体一一对应、名字/简名消歧与阵型代码选技解码；
2. 带 `layerIcons` 四角角标的方形头像匹配与 `SelectTransform` 多尺度 ROI 匹配；
3. `apply_auto_select` 全流程状态机（`spLeading` 滚轮翻找、`spCell` 跨页、`spForm` 扫描、`btnAttribute` 属性识别）；
4. `batch.py` / `verify.py` / `runner.py` / `run_batch.py`（`--auto-select`、`--auto-every-run`、重复场跳过重导）。
"""
import json
import os
from pathlib import Path
import sys

import cv2
import numpy as np
from PIL import Image
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aoqi_client.formation_code import game_encode          # noqa: E402
from tools.trial_auto import auto_select as as_mod          # noqa: E402
from tools.trial_auto import batch as batch_mod             # noqa: E402
from tools.trial_auto import manual_select as ms_mod        # noqa: E402
from tools.trial_auto import pet_avatar as pa_mod           # noqa: E402
from tools.trial_auto import run_batch as run_batch_mod     # noqa: E402
from tools.trial_auto import runner, ui_trial               # noqa: E402


ASSETS_ROOT = ROOT / "web" / "assets" / "official"
PETICON_DIR = ASSETS_ROOT / "peticon"
ATTR_DIR = ASSETS_ROOT / "attr"


def _code(pets, sc=None):
    obj = {"v": 0, "ps": pets, "i": 17, "a": 0}
    if sc is not None:
        obj["sc"] = sc
    return game_encode(obj)


LEFT_CODE = _code([{"p": 0, "r": 5201}, {"p": 2, "r": 7319}])
RIGHT_CODE = _code([{"p": 0, "r": 6521}])


def _paste_icon(canvas_rgb: np.ndarray, icon_path: Path, box, add_badges: bool = False) -> None:
    x, y, w, h = [int(v) for v in box]
    with Image.open(icon_path) as im:
        rgba = np.asarray(im.convert("RGBA").resize((w, h), Image.BILINEAR), dtype=np.uint8)
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    bg = canvas_rgb[y:y + h, x:x + w].astype(np.float32)
    fg = rgba[:, :, :3].astype(np.float32)
    blended = np.clip(fg * alpha + bg * (1.0 - alpha), 0, 255).astype(np.uint8)
    if add_badges:
        # 模拟 layerIcons 四角遮挡角标（属性角标、阶级、试用、“皮”字标记）
        c = max(8, w // 4)
        cv2.circle(blended, (c // 2 + 2, c // 2 + 2), c // 2, (255, 210, 30), -1)
        cv2.rectangle(blended, (w - c, 0), (w - 1, c), (40, 210, 240), -1)
        cv2.rectangle(blended, (0, h - c), (c, h - 1), (220, 60, 60), -1)
        cv2.rectangle(blended, (w - c, h - c), (w - 1, h - 1), (60, 220, 120), -1)
    canvas_rgb[y:y + h, x:x + w] = blended


def _synthetic_catalog() -> pa_mod.PetAvatarCatalog:
    """用仓库真实 peticon/attr 构造无需读大 SWF 的轻量目录（含本体、皮肤与双转化技）。"""
    pets = {
        "5201": {"id": 5201, "raceId": 5201, "groupRaceId": 0, "orgName": "[神运]时运天神·诺亚", "faceId": 5201, "transformSkillNo": 502737},
        "5202": {"id": 5202, "raceId": 5202, "groupRaceId": 5201, "orgName": "末日之光·诺亚", "faceId": 5202},
        "5203": {"id": 5203, "raceId": 5203, "groupRaceId": 5201, "orgName": "圣光教皇·诺亚", "faceId": 5203},
        "7319": {"id": 7319, "raceId": 7319, "groupRaceId": 0, "orgName": "[灵初]太始归虚·究", "faceId": 7335, "transformSkillNo": 502900},
        "7335": {"id": 7335, "raceId": 7335, "groupRaceId": 7319, "orgName": "[灵初]万灵神冕·究", "faceId": 7335},
        "6521": {"id": 6521, "raceId": 6521, "groupRaceId": 0, "orgName": "[灵初]潮海奇航·尼莫妮", "faceId": 6550},
        "6550": {"id": 6550, "raceId": 6550, "groupRaceId": 6521, "orgName": "[灵初]影帆启航·尼莫妮", "faceId": 6550},
        "6984": {"id": 6984, "raceId": 6984, "groupRaceId": 0, "orgName": "[灵初]天雷战神·雷", "faceId": 6986},
        "6986": {"id": 6986, "raceId": 6986, "groupRaceId": 6984, "orgName": "[灵初]殛灭战神·雷", "faceId": 6986},
        "7078": {"id": 7078, "raceId": 7078, "groupRaceId": 0, "orgName": "[灵初]破晓希望·夏因", "faceId": 7087},
        "7087": {"id": 7087, "raceId": 7087, "groupRaceId": 7078, "orgName": "[灵初]终愿希望·夏因", "faceId": 7087},
        "7237": {"id": 7237, "raceId": 7237, "groupRaceId": 0, "orgName": "[灵初]天刑圣裁·龙尊", "faceId": 7249},
        "7249": {"id": 7249, "raceId": 7249, "groupRaceId": 7237, "orgName": "[灵初]天刑圣裁·龙尊皮肤", "faceId": 7249},
    }
    ts = {
        502737: {"id": 502737, "name": "元素技示例", "desc": "", "type": 0, "effects": ["ARR_RACE_TYPE:26:ALL:"], "attributes": []},
        502900: {"id": 502900, "name": "幻元技示例", "desc": "", "type": 2, "effects": ["21,23"], "attributes": [21, 23]},
    }
    return pa_mod.PetAvatarCatalog(
        pets=pets,
        manifest=None,
        icon_root=ASSETS_ROOT,
        attr_dir=ATTR_DIR,
        transform_skills=ts,
    )


def _fighter(team, fid, race, slot, ics=None, ias=None, ibs=None):
    return {
        "team_id": team,
        "fighter_id": fid,
        "race_id": race,
        "max_hp": 1000000,
        "position": {"x": slot % 3, "y": slot // 3},
        "identity_flags": {"ias": ias, "ibs": ibs, "ics": ics, "is": None},
    }


def _parse_payload(fighters):
    return {
        "status": "found",
        "inspection": {
            "status": "found",
            "capture_complete": True,
            "battles": [{
                "fighters": fighters,
                "raw": {"or": {"team": [{"id": 1, "players": [{}]}, {"id": 2, "players": [{}]}]}},
            }],
        },
        "battles": [{"index": 1, "selectable": True}],
    }


# ============================================================ 1. 头像↔本体目录与视觉匹配
def test_catalog_skin_to_base_mapping_and_name_resolution():
    cat = _synthetic_catalog()
    assert cat.base_race_of(5202) == 5201
    assert cat.canonical_name(5203) == "[神运]时运天神·诺亚"
    assert cat.resolve_face_to_base(5202) == 5201
    assert set(cat.avatar_fids_for(5201)) >= {5201, 5202, 5203}

    assert cat.resolve_pet(5202) == 5201
    assert cat.resolve_pet("5203") == 5201
    assert cat.resolve_pet("末日之光·诺亚") == 5201
    assert cat.resolve_pet("夏因") == 7078  # 唯一后缀简名

    # 若新增另一只同后缀宠物则简名应报不唯一
    dup = pa_mod.PetAvatarCatalog(
        pets={
            "5201": {"id": 5201, "raceId": 5201, "groupRaceId": 0, "orgName": "[神运]时运天神·诺亚"},
            "9991": {"id": 9991, "raceId": 9991, "groupRaceId": 0, "orgName": "[灵初]新王·诺亚"},
        },
        icon_root=ASSETS_ROOT,
        attr_dir=ATTR_DIR,
    )
    with pytest.raises(pa_mod.PetAvatarError, match="不唯一"):
        dup.resolve_pet("诺亚")


def test_default_offline_catalog_loads_when_cache_available():
    assert (ROOT / "cache" / "play").is_dir()
    cat = pa_mod.PetAvatarCatalog.load_default(project_root=ROOT, cache_dir=ROOT / "cache")
    assert cat.base_race_of(5202) == 5201
    assert cat.base_race_of(5203) == 5201
    assert cat.resolve_pet("[神运]时运天神·诺亚") == 5201
    assert cat.resolve_pet("[灵初]影帆启航·尼莫妮") == 6521
    assert 5202 in cat.avatar_fids_for(5201)
    # 跨代共用皮肤名「末日之光·诺亚」应主动提示对应多个本体，不瞎猜
    with pytest.raises(pa_mod.PetAvatarError, match="对应多个本体"):
        cat.resolve_pet("末日之光·诺亚")


def test_decode_formation_auto_targets_extracts_all_three_categories():
    cat = _synthetic_catalog()
    code = _code(
        pets=[
            {"p": 0, "r": 5201, "ar": 1, "a": {"p": 1, "r": 6550}},   # 契约兽（皮肤6550 -> 本体6521）
            {"p": 2, "r": 7319},
            {"p": 4, "r": 7078, "ar": 2, "a": {"p": 4, "r": 6984}},   # 神使(ar=2) 不算契约兽
        ],
        sc={
            "ts": {
                "s": [
                    {"i": 502737, "s": [{"p": 4, "i": 0}]},  # 5201 的元素技打到 4 号格 (7078)
                    {"i": 502900, "s": [{"p": 2, "i": 1}]},  # 7319 的幻元技选下标 1 (23=神火)
                ]
            }
        },
    )
    decoded = cat.decode_formation_auto_targets(code)
    assert len(decoded["summons"]) == 1
    assert decoded["summons"][0]["owner_base"] == 5201
    assert decoded["summons"][0]["summonee_base"] == 6521

    assert len(decoded["transforms"]) == 1
    assert decoded["transforms"][0]["caster_base"] == 5201
    assert decoded["transforms"][0]["target_base"] == 7078

    assert len(decoded["self_transforms"]) == 1
    assert decoded["self_transforms"][0]["caster_base"] == 7319
    assert decoded["self_transforms"][0]["attr_index"] == 1
    assert decoded["self_transforms"][0]["attr_name"] == "神火"


def test_corner_masked_matching_handles_skin_and_badges_and_multiscale_roi():
    cat = _synthetic_catalog()
    frame = np.full((560, 960, 3), (38, 52, 84), dtype=np.uint8)
    # 槽位 0 放诺亚皮肤 5202 + 四角角标，槽位 1 放龙尊 7249 + 角标
    _paste_icon(frame, PETICON_DIR / "5202.png", (360, 140, 79, 79), add_badges=True)
    _paste_icon(frame, PETICON_DIR / "7249.png", (480, 140, 79, 79), add_badges=True)
    # 阵型盘 ROI 内放 66x66 诺亚皮肤 5203 + 角标（供 scan_avatar_roi 扫描，归回本体 5201）
    _paste_icon(frame, PETICON_DIR / "5203.png", (510, 260, 66, 66), add_badges=True)

    hits = cat.match_slots(
        frame,
        [(360, 140, 79, 79), (480, 140, 79, 79)],
        candidate_races=[5201],
        min_score=0.55,
    )
    assert hits[0] is not None
    assert hits[0]["face_id"] == 5202
    assert hits[0]["base_race_id"] == 5201
    assert hits[0]["score"] >= 0.70
    assert hits[1] is None

    roi_hit = cat.scan_avatar_roi(
        frame,
        as_mod.TRANSFORM_FORM_ROI,
        target_races=[5201],
        scales=(54, 60, 66, 74),
        min_score=0.55,
    )
    assert roi_hit is not None
    assert roi_hit["base_race_id"] == 5201
    assert roi_hit["face_id"] == 5203
    assert abs(roi_hit["center"][0] - 543) <= 3
    assert abs(roi_hit["center"][1] - 293) <= 3


# ============================================================ 2. 合成弹窗状态机 E2E 测试
class _FakeAutoSelectUi:
    """模拟游戏内 FormationPanel + SelectSummon / SelectTransform / SelectSelfTransform 弹窗。"""

    def __init__(self, click_tol=18):
        self.click_tol = click_tol
        self.state = "setup"
        self.entered_sides = []
        self.ensured_setup = 0
        self.clicks = []
        self.scrolls = []
        self.leading_offset = 0
        self.summon_page = 0
        self.selected_summon = None
        self.selected_transform_target = None
        self.selected_self_attr = None

        self.leaders = [6986, 7087, 7249, 7335, 5201]  # 5201 需要往下滑才能看见！
        self.summon_page0 = [6986, 7087, 7249] + [None] * 9
        # 第 2 页放尼莫妮皮肤 6550（第 5 格 idx=4），带角标！
        self.summon_page1 = [6986, 7087, 7249, 7335, 6550] + [None] * 7

    def enter_lineup(self, side):
        self.entered_sides.append(side)
        self.state = "lineup"
        return True

    def ensure_setup(self):
        self.ensured_setup += 1
        self.state = "setup"
        return True

    def _hit(self, xy, target):
        return abs(xy[0] - target[0]) <= self.click_tol and abs(xy[1] - target[1]) <= self.click_tol

    def scroll(self, xy, notches):
        self.scrolls.append((xy, notches))
        if notches < 0:
            self.leading_offset = min(len(self.leaders) - 4, self.leading_offset + 1)

    def click(self, xy):
        self.clicks.append((self.state, xy))
        if self.state == "lineup":
            if self._hit(xy, as_mod.SIDEBAR_COORDS[ms_mod.ITEM_CONTRACT]):
                self.state = "summon"
                self.leading_offset = 0
                self.summon_page = 0
                return
            if self._hit(xy, as_mod.SIDEBAR_COORDS[ms_mod.ITEM_ELEMENT]):
                self.state = "transform"
                self.leading_offset = 0
                return
            if self._hit(xy, as_mod.SIDEBAR_COORDS[ms_mod.ITEM_ILLUSION]):
                self.state = "self_transform"
                self.leading_offset = 0
                return

        if self._hit(xy, as_mod.MODAL_CLOSE):
            self.state = "lineup"
            return

        if self.state in ("summon", "transform", "self_transform"):
            # 点击 spLeading 可见行仅更新选中不关弹窗
            for i, pt in enumerate(as_mod.LEADING_CLICK_POINTS):
                if self._hit(xy, pt):
                    return

        if self.state == "summon":
            if self._hit(xy, as_mod.SUMMON_NEXT_PAGE):
                self.summon_page = min(1, self.summon_page + 1)
                return
            if self._hit(xy, as_mod.SUMMON_PREV_PAGE):
                self.summon_page = max(0, self.summon_page - 1)
                return
            for i, pt in enumerate(as_mod.SUMMON_CELL_CLICKS):
                if self._hit(xy, pt):
                    cells = self.summon_page0 if self.summon_page == 0 else self.summon_page1
                    self.selected_summon = (self.summon_page, i, cells[i])
                    self.state = "lineup"  # 官方点完自动关
                    return

        elif self.state == "transform":
            # 目标 7078 在 spForm ROI (510, 260) 中心 (540, 290)
            if self._hit(xy, (540, 290)):
                self.selected_transform_target = 7078
                self.state = "lineup"
                return

        elif self.state == "self_transform":
            for i, pt in enumerate(as_mod.SELF_ATTR_CLICKS):
                if self._hit(xy, pt):
                    self.selected_self_attr = i
                    self.state = "lineup"
                    return

    def capture(self) -> np.ndarray:
        frame = np.full((560, 960, 3), (32, 46, 78), dtype=np.uint8)
        if self.state == "lineup":
            # 模拟九宫格与背景特征区分于弹窗
            cv2.rectangle(frame, (220, 90), (540, 480), (45, 90, 150), -1)
            return frame

        # 弹窗共用的深色浮层 + spLeading 列表（加轻微噪点防被当成空白）
        cv2.rectangle(frame, (220, 90), (860, 500), (20, 28, 48), -1)
        vis_leaders = self.leaders[self.leading_offset:self.leading_offset + 4]
        for i, rid in enumerate(vis_leaders):
            _paste_icon(frame, PETICON_DIR / ("%d.png" % rid), as_mod.LEADING_ICON_BOXES[i], add_badges=True)

        if self.state == "summon":
            cells = self.summon_page0 if self.summon_page == 0 else self.summon_page1
            for i, rid in enumerate(cells):
                if rid is not None:
                    _paste_icon(frame, PETICON_DIR / ("%d.png" % rid), as_mod.SUMMON_CELL_BOXES[i], add_badges=True)
        elif self.state == "transform":
            _paste_icon(frame, PETICON_DIR / "7087.png", (510, 260, 60, 60), add_badges=True)
            _paste_icon(frame, PETICON_DIR / "6986.png", (420, 180, 60, 60), add_badges=True)
        elif self.state == "self_transform":
            # 0 格放原属性神草，1 格放神水，2 格放神火
            _paste_icon(frame, ATTR_DIR / "神草.png", as_mod.SELF_ATTR_BOXES[0])
            _paste_icon(frame, ATTR_DIR / "神水.png", as_mod.SELF_ATTR_BOXES[1])
            _paste_icon(frame, ATTR_DIR / "神火.png", as_mod.SELF_ATTR_BOXES[2])
        return frame


def test_apply_auto_select_drives_all_three_panels_with_scroll_and_pagination():
    cat = _synthetic_catalog()
    ui = _FakeAutoSelectUi()
    code = _code(
        pets=[
            {"p": 0, "r": 5201, "ar": 1, "a": {"p": 1, "r": 6550}},
            {"p": 2, "r": 7319},
            {"p": 4, "r": 7078},
        ],
        sc={
            "ts": {
                "s": [
                    {"i": 502737, "s": [{"p": 4, "i": 0}]},
                    {"i": 502900, "s": [{"p": 2, "i": 1}]},
                ]
            }
        },
    )
    logs = []
    spec = as_mod.parse_auto_select("left")["left"]
    counts = as_mod.apply_auto_select(ui, "left", spec, code=code, catalog=cat, exp_name="t1", log=logs.append)

    assert counts == {"契约兽": 1, "元能技": 1, "幻元技": 1}
    assert ui.entered_sides == ["left"]
    assert ui.ensured_setup == 1
    assert ui.scrolls  # 5201 在第 5 格，触发了向下滚动 spLeading
    assert ui.selected_summon == (1, 4, 6550)   # 翻到第 2 页并命中尼莫妮皮肤 6550
    assert ui.selected_transform_target == 7078 # 命中阵型盘内夏因
    assert ui.selected_self_attr == 2           # 命中神火图标（第 2 格索引 2）
    assert any("契约兽" in m and "尼莫妮" in m for m in logs)
    assert any("元能技" in m and "夏因" in m for m in logs)
    assert any("幻元技" in m and "神火" in m for m in logs)


def test_pixels_to_rgb_viewport_crops_bgra_bytes():
    w, h = 970, 600
    bgra = np.zeros((h, w, 4), dtype=np.uint8)
    # 视口内 (ox=5, oy=31) 放一个 BGR=(10, 20, 30) 像素
    bgra[31 + 12, 5 + 34] = [10, 20, 30, 255]
    rgb = as_mod.pixels_to_rgb_viewport((w, h, bgra.tobytes()), offset=(5, 31))
    assert rgb.shape == (560, 960, 3)
    assert tuple(rgb[12, 34]) == (30, 20, 10)


# ============================================================ 3. batch / runner / CLI 集成
def test_batch_and_cli_auto_select_parsing_and_inheritance():
    raw_batch = {
        "name": "auto-sel-batch",
        "auto_select": "left",
        "auto_select_every_run": True,
        "experiments": [
            {"name": "exp-inherit", "left_code": LEFT_CODE, "right_code": RIGHT_CODE},
            {"name": "exp-override", "left_code": LEFT_CODE, "right_code": RIGHT_CODE,
             "auto_select": {"right": {"契约兽": {"6521": "5201"}, "幻元技": "神火"}},
             "auto_select_every_run": False},
        ],
    }
    parsed = batch_mod.parse_batch(raw_batch)
    assert parsed["auto_select_every_run"] is True
    assert parsed["experiments"][0]["auto_select"]["left"]["items"] == list(ms_mod.MANUAL_SELECT_ITEMS)
    assert parsed["experiments"][0]["auto_select_every_run"] is True

    exp1_auto = parsed["experiments"][1]["auto_select"]
    assert "left" not in exp1_auto
    assert exp1_auto["right"]["items"] == ["契约兽", "幻元技"]
    assert parsed["experiments"][1]["auto_select_every_run"] is False

    # CLI 覆盖叠加
    merged = as_mod.apply_cli_auto_select(parsed, cli_specs=["right:元能技"], every_run=True)
    assert set(merged["experiments"][1]["auto_select"]["right"]["items"]) == {"契约兽", "元能技", "幻元技"}
    assert merged["experiments"][1]["auto_select_every_run"] is True

    with pytest.raises(batch_mod.BatchError, match="只能是"):
        batch_mod.parse_batch({
            "name": "bad",
            "experiments": [{"name": "e1", "left_code": LEFT_CODE, "right_code": RIGHT_CODE, "auto_select": "mid"}],
        })


def test_runner_executes_auto_select_and_handles_repeat_skip(tmp_path):
    events = []

    class FakeClicker:
        def click(self, x, y):
            events.append(("click", (x, y)))

    def paste_import(side, code):
        events.append(("import", side))
        return True

    def apply_auto_select(side, spec, code=None, exp_name=None):
        events.append(("auto", side, list(spec["items"])))
        return {"契约兽": 1, "元能技": 0, "幻元技": 0}

    battle_data = _parse_payload([
        _fighter(1, 1, 5201, 0, ics=False),
        _fighter(1, 2, 7319, 2, ics=False),
        _fighter(2, 3, 6521, 0, ics=False),
    ])
    deps = runner.Deps(
        clicker=FakeClicker(),
        paste_import=paste_import,
        import_ok=lambda: True,
        start_capture=lambda ports: "raw/fake.pcapng",
        stop_capture=lambda: "pcap",
        wait_state=lambda state, timeout=1.0: True,
        goto_trial_setup=lambda: True,
        discard_raw=lambda p: None,
        parse=lambda name, data, ports: battle_data,
        base_of=lambda r: r,
        sleep=lambda s: True,
        log=lambda _m: None,
        apply_auto_select=apply_auto_select,
    )
    batch = batch_mod.parse_batch({
        "name": "auto-repeat-test",
        "auto_select": "left",
        "experiments": [{"name": "r1", "left_code": LEFT_CODE, "right_code": RIGHT_CODE, "repeat": 2}],
    })
    out = runner.run_batch(batch, deps, str(tmp_path))
    assert len(out["results"]) == 2
    assert all(r["status"] == "found" for r in out["results"]), out["results"]
    # 第 1 场：导入 left + right -> auto_select left；第 2 场：跳过重导 left，保留已自动选好的状态
    assert events.count(("import", "left")) == 1
    assert events.count(("import", "right")) == 2
    assert events.count(("auto", "left", list(ms_mod.MANUAL_SELECT_ITEMS))) == 1


def test_runner_explicit_contract_rule_relaxes_link_mismatch_only(tmp_path):
    # 当 auto_select.rules.契约兽 显式覆写了契约兽时，允许战报带实际所选契约兽通过
    events = []

    class FakeClicker:
        def click(self, x, y):
            events.append((x, y))

    battle_with_extra_link = _parse_payload([
        _fighter(1, 1, 5201, 0, ics=False),
        _fighter(1, 2, 7319, 2, ics=False),
        _fighter(1, 9, 6521, 1, ics=True),
        _fighter(2, 3, 6521, 0, ics=False),
    ])
    deps = runner.Deps(
        clicker=FakeClicker(),
        paste_import=lambda side, code: True,
        import_ok=lambda: True,
        start_capture=lambda ports: "raw/fake.pcapng",
        stop_capture=lambda: "pcap",
        wait_state=lambda state, timeout=1.0: True,
        goto_trial_setup=lambda: True,
        discard_raw=lambda p: None,
        parse=lambda name, data, ports: battle_with_extra_link,
        base_of=lambda r: r,
        sleep=lambda s: True,
        log=lambda _m: None,
        apply_auto_select=lambda side, spec, code=None, exp_name=None: {"契约兽": 1, "元能技": 0, "幻元技": 0},
    )
    batch = batch_mod.parse_batch({
        "name": "override-contract",
        "experiments": [{
            "name": "e1",
            "left_code": LEFT_CODE,
            "right_code": RIGHT_CODE,
            "auto_select": {"left": {"契约兽": {"5201": "6521"}}},
        }],
    })
    res = runner.run_one(batch["experiments"][0], [8000], deps, str(tmp_path))
    assert res["status"] == "found", res.get("reason")


def test_run_batch_cli_dry_run_with_auto_select(tmp_path, capsys):
    batch_file = tmp_path / "b.json"
    batch_file.write_text(json.dumps({
        "name": "cli-auto-dry",
        "experiments": [{"name": "e1", "left_code": LEFT_CODE, "right_code": RIGHT_CODE}],
    }, ensure_ascii=False), encoding="utf-8")

    rc = run_batch_mod.main([
        "--batch", str(batch_file),
        "--out", str(tmp_path / "out"),
        "--auto-select", "left:契约兽,幻元技",
        "--auto-every-run",
        "--dry-run",
    ])
    captured = capsys.readouterr()
    assert rc == 0
    assert "导入后自动选技" in captured.out
    assert "左阵：契约兽、幻元技（按代码）" in captured.out


def test_uncached_caster_500000_rule_works_for_single_leader_and_rejects_ambiguous():
    cat = _synthetic_catalog()
    # 7999 不在图鉴和 peticon/ 里，仅在阵型里上阵且持有 507999 赋能 6984(雷)
    code = _code(
        pets=[{"p": 0, "r": 7999}, {"p": 4, "r": 6984}],
        sc={"ts": {"s": [{"i": 507999, "s": [{"p": 4, "i": 0}]}]}},
    )
    decoded = cat.decode_formation_auto_targets(code)
    assert len(decoded["transforms"]) == 1
    assert decoded["transforms"][0]["caster_race"] == 7999
    assert decoded["transforms"][0]["target_base"] == 6984

    class SingleLeaderTransformUi:
        def __init__(self, two_leaders=False):
            self.two_leaders = two_leaders
            self.state = "setup"
            self.clicked_target = None

        def enter_lineup(self, _side):
            self.state = "lineup"
            return True

        def ensure_setup(self):
            self.state = "setup"
            return True

        def click(self, xy):
            if self.state == "lineup":
                self.state = "transform"
            elif self.state == "transform" and abs(xy[0] - 540) <= 15 and abs(xy[1] - 290) <= 15:
                self.clicked_target = 6984
                self.state = "lineup"

        def scroll(self, _xy, _notches):
            pass

        def capture(self):
            frame = np.full((560, 960, 3), (32, 46, 78), dtype=np.uint8)
            if self.state == "transform":
                cv2.rectangle(frame, (220, 90), (860, 500), (20, 28, 48), -1)
                # 仅第 0 格有噪点头像表示单宿主；two_leaders=True 时第 1 格也放另一个宿主
                cv2.circle(frame, (as_mod.LEADING_ICON_BOXES[0][0] + 30, as_mod.LEADING_ICON_BOXES[0][1] + 30), 22, (200, 180, 90), -1)
                if self.two_leaders:
                    _paste_icon(frame, PETICON_DIR / "7249.png", as_mod.LEADING_ICON_BOXES[1])
                _paste_icon(frame, PETICON_DIR / "6986.png", (510, 260, 60, 60), add_badges=True)
            return frame

    logs = []
    spec = as_mod.parse_auto_select({"left": ["元能技"]})["left"]
    counts = as_mod.apply_auto_select(SingleLeaderTransformUi(two_leaders=False), "left", spec,
                                      code=code, catalog=cat, log=logs.append)
    assert counts["元能技"] == 1
    assert any("默认首项" in msg for msg in logs)

    with pytest.raises(as_mod.AutoSelectError, match="多名宿主"):
        as_mod.apply_auto_select(SingleLeaderTransformUi(two_leaders=True), "left", spec,
                                 code=code, catalog=cat)


def test_match_slots_handles_light_bg_alpha_and_tr_badge():
    cat = _synthetic_catalog()
    canvas = np.full((560, 960, 3), (38, 42, 48), dtype=np.uint8)
    box = as_mod.SUMMON_CELL_BOXES[1]
    bx, by, bw, bh = box
    # 浅灰卡牌底 + 7686 类透明边距头像 + 右上角大型圆形“灵”角标 + 4px 位移
    cv2.rectangle(canvas, (bx - 10, by - 10), (bx + bw + 10, by + bh + 10), (212, 214, 218), -1)
    shifted = (bx + 4, by - 4, bw, bh)
    _paste_icon(canvas, PETICON_DIR / "6986.png", shifted, add_badges=False)
    cv2.circle(canvas, (shifted[0] + int(bw * 0.78), shifted[1] + int(bh * 0.22)), int(bw * 0.21), (12, 16, 26), -1)

    hits = cat.match_slots(canvas, as_mod.SUMMON_CELL_BOXES, candidate_races=[6984], min_score=0.70)
    assert hits[1] is not None
    assert hits[1]["base_race_id"] == 6984
    assert hits[1]["score"] >= 0.70


def test_allow_lone_summoners_warns_instead_of_blocking(tmp_path, capsys):
    lone_code = _code([{"p": 0, "r": 6561}])  # 召唤师但代码没写契约 a
    pets = {"6561": {"id": 6561, "raceId": 6561, "groupRaceId": 0, "orgName": "[灵初]圣绽希望·夏因", "job": "26"},
            # 右阵代码里的 6521 也要在图鉴里，否则新的「图鉴存在性」硬预检会先拦住
            "6521": {"id": 6521, "raceId": 6521, "groupRaceId": 0,
                     "orgName": "[灵初]影帆启航·尼莫妮", "job": "28-23"}}
    batch = batch_mod.parse_batch({
        "name": "lone-summoner",
        "experiments": [{"name": "e1", "left_code": lone_code, "right_code": RIGHT_CODE}],
    })
    src = {"dictionary": pets, "heroSkills": {}}

    rc_block, lines_block = run_batch_mod.resource_precheck(batch, src, allow_lone_summoners=False)
    assert rc_block == 2
    assert any("--allow-lone-summoners" in line for line in lines_block)

    rc_allow, lines_allow = run_batch_mod.resource_precheck(batch, src, allow_lone_summoners=True)
    assert rc_allow == 0
    assert any(line.startswith("警告：") for line in lines_allow)


def test_decode_formation_element_skill_targeting_summonee_slot():
    cat = _synthetic_catalog()
    # 5201 在 0 号位并赋能召唤出来的 4 号位契约兽 6521（契约主在 2 号位 7078）
    code = _code(
        pets=[
            {"p": 0, "r": 5201},
            {"p": 2, "r": 7078, "ar": 1, "a": {"p": 4, "r": 6521}},
        ],
        sc={"ts": {"s": [{"i": 502737, "s": [{"p": 4, "i": 0}]}]}},
    )
    decoded = cat.decode_formation_auto_targets(code)
    assert len(decoded["summons"]) == 1
    assert decoded["summons"][0]["summonee_base"] == 6521
    assert len(decoded["transforms"]) == 1
    assert decoded["transforms"][0]["caster_base"] == 5201
    assert decoded["transforms"][0]["target_slot"] == 4
    assert decoded["transforms"][0]["target_base"] == 6521


class _MultiCasterUi(_FakeAutoSelectUi):
    """记录 spLeading 真实当前激活宿主（支持粘滞记住上次选中、滚动不改变选中、重画高亮边框）。"""

    def __init__(self, leaders, persist_selection: bool = False):
        super().__init__()
        self.leaders = list(leaders)
        self.persist_selection = persist_selection
        self.active_leader_idx = 0
        self.element_actions = []
        self.illusion_actions = []

    def click(self, xy):
        self.clicks.append((self.state, xy))
        if self.state == "lineup":
            if self._hit(xy, as_mod.SIDEBAR_COORDS[ms_mod.ITEM_ELEMENT]):
                self.state = "transform"
                self.leading_offset = 0
                if not self.persist_selection:
                    self.active_leader_idx = 0
                return
            if self._hit(xy, as_mod.SIDEBAR_COORDS[ms_mod.ITEM_ILLUSION]):
                self.state = "self_transform"
                self.leading_offset = 0
                if not self.persist_selection:
                    self.active_leader_idx = 0
                return

        if self._hit(xy, as_mod.MODAL_CLOSE):
            self.state = "lineup"
            return

        if self.state in ("transform", "self_transform"):
            for i, pt in enumerate(as_mod.LEADING_CLICK_POINTS):
                if self._hit(xy, pt) and self.leading_offset + i < len(self.leaders):
                    self.active_leader_idx = self.leading_offset + i
                    return

        if self.state == "transform":
            # 7087 在 (510, 260) -> (540, 290)；6986 在 (420, 180) -> (450, 210)
            for center, tgt_race in (((540, 290), 7087), ((450, 210), 6986)):
                if self._hit(xy, center):
                    self.element_actions.append((self.leaders[self.active_leader_idx], tgt_race))
                    self.state = "lineup"
                    return
        elif self.state == "self_transform":
            for i, pt in enumerate(as_mod.SELF_ATTR_CLICKS):
                if self._hit(xy, pt):
                    self.illusion_actions.append((self.leaders[self.active_leader_idx], i))
                    self.state = "lineup"
                    return

    def capture(self) -> np.ndarray:
        frame = super().capture()
        if self.state in ("transform", "self_transform"):
            vis_slot = self.active_leader_idx - self.leading_offset
            if 0 <= vis_slot < len(as_mod.LEADING_ICON_BOXES):
                x, y, w, h = as_mod.LEADING_ICON_BOXES[vis_slot]
                cv2.rectangle(frame, (max(0, x - 3), max(0, y - 3)), (x + w + 3, y + h + 3), (255, 230, 80), 3)
        return frame


def _multi_caster_catalog() -> pa_mod.PetAvatarCatalog:
    cat = _synthetic_catalog()
    pets = dict(cat.dictionary)
    pets["6984"] = {**pets["6984"], "transformSkillNo": 506984}
    pets["7237"] = {**pets["7237"], "transformSkillNo": 507237}
    ts = dict(cat.transform_skills)
    ts[506984] = {"id": 506984, "name": "元能技2", "desc": "", "type": 0, "effects": ["ARR_RACE_TYPE:26:ALL:"], "attributes": []}
    ts[507237] = {"id": 507237, "name": "幻元技2", "desc": "", "type": 2, "effects": ["21,23"], "attributes": [21, 23]}
    return pa_mod.PetAvatarCatalog(
        pets=pets, manifest=None, icon_root=ASSETS_ROOT, attr_dir=ATTR_DIR, transform_skills=ts,
    )


def test_multi_element_casters_disambiguate_and_click_scrolled_or_zero_slot():
    cat = _multi_caster_catalog()
    spec = as_mod.parse_auto_select("left")["left"]

    # Case A：两个元能师同时在场，仅第 2 个施法，且先配后排 [6984] 再配首位 [5201]（粘滞选框仍应切回 idx=0）
    code_dual = _code(
        pets=[{"p": 0, "r": 5201}, {"p": 1, "r": 6984}, {"p": 2, "r": 7078}, {"p": 3, "r": 6986}],
        sc={"ts": {"s": [{"i": 506984, "s": [{"p": 2, "i": 0}]}, {"i": 502737, "s": [{"p": 3, "i": 0}]}]}},
    )
    ui_sticky = _MultiCasterUi(leaders=[5201, 6984, 7078], persist_selection=True)
    counts = as_mod.apply_auto_select(ui_sticky, "left", spec, code=code_dual, catalog=cat)
    assert counts["元能技"] == 2
    assert ui_sticky.element_actions == [(6984, 7087), (5201, 6986)]

    # Case B：目标元能师在 spLeading 第 5 格，向下滚动到可见第 0 格时仍必须点击（滚动不改变原激活项 7078）
    code_scroll = _code(
        pets=[{"p": 0, "r": 6984}, {"p": 1, "r": 7078}, {"p": 2, "r": 7237}, {"p": 3, "r": 6521}, {"p": 4, "r": 7319}],
        sc={"ts": {"s": [{"i": 506984, "s": [{"p": 1, "i": 0}]}]}},
    )
    ui_scroll = _MultiCasterUi(leaders=[7078, 7237, 6521, 7319, 6984], persist_selection=True)
    as_mod.apply_auto_select(ui_scroll, "left", spec, code=code_scroll, catalog=cat)
    assert ui_scroll.scrolls
    assert ui_scroll.element_actions == [(6984, 7087)]


def test_multi_illusion_casters_select_distinct_casters_and_attributes():
    cat = _multi_caster_catalog()
    spec = as_mod.parse_auto_select("left")["left"]
    code = _code(
        pets=[{"p": 0, "r": 7319}, {"p": 1, "r": 7237}],
        sc={"ts": {"s": [{"i": 507237, "s": [{"p": 1, "i": 1}]}, {"i": 502900, "s": [{"p": 0, "i": 0}]}]}},
    )
    ui = _MultiCasterUi(leaders=[7319, 7237], persist_selection=True)
    counts = as_mod.apply_auto_select(ui, "left", spec, code=code, catalog=cat)
    assert counts["幻元技"] == 2
    # 7237 位于 slot 1 -> 属性23=神火(idx=2)；7319 位于 slot 0 -> 属性21=神草(idx=0)
    assert ui.illusion_actions == [(7237, 2), (7319, 0)]


def test_contract_summonee_and_attach_unit_resolve_element_and_illusion_casters():
    cat = _synthetic_catalog()
    # 主精灵 5201(502737) 与召唤契约兽皮肤 6986(本体6984，技能号 506984 按 500000+6984 推算) 同时施放元能技，
    # 另有神使附属精灵(ar=2) 7335(本体7319，技能 502900) 施放幻元技
    code = _code(
        pets=[
            {"p": 0, "r": 5201},
            {"p": 1, "r": 7078, "ar": 1, "a": {"p": 4, "r": 6986}},
            {"p": 2, "r": 6521, "ar": 2, "a": {"p": 2, "r": 7335}},
        ],
        sc={
            "ts": {
                "s": [
                    {"i": 502737, "s": [{"p": 4, "i": 0}]},
                    {"i": 506984, "s": [{"p": 1, "i": 0}]},
                    {"i": 502900, "s": [{"p": 2, "i": 1}]},
                ]
            }
        },
    )
    decoded = cat.decode_formation_auto_targets(code)
    assert [t["caster_base"] for t in decoded["transforms"]] == [5201, 6984]
    assert decoded["transforms"][1]["caster_slot"] == 4
    assert decoded["self_transforms"][0]["caster_base"] == 7319
    assert sorted(decoded["formation_bases"]) == [5201, 6521, 6984, 7078, 7319]


def test_shorthand_without_caster_rejects_when_multiple_hosts_present():
    cat = _synthetic_catalog()
    spec = as_mod.parse_auto_select({"right": {"元能技": "夏因"}})["right"]
    ui = _MultiCasterUi(leaders=[5201, 6984])
    with pytest.raises(as_mod.AutoSelectError, match="多名宿主"):
        as_mod.apply_auto_select(ui, "right", spec, code=_code([{"p": 0, "r": 5201}, {"p": 1, "r": 6984}, {"p": 2, "r": 7078}]), catalog=cat)


def _multi_hero_catalog() -> pa_mod.PetAvatarCatalog:
    cat = _synthetic_catalog()
    pets = dict(cat.dictionary)
    pets["5201"] = {**pets["5201"], "job": "29", "heroSkillNo": 305201}
    pets["6984"] = {**pets["6984"], "job": "39-22", "heroSkillNo": 306984}
    pets["7078"] = {**pets["7078"], "job": "29-21", "heroSkillNo": 307078}
    pets["7237"] = {**pets["7237"], "job": "29", "heroSkillNo": 307237}
    pets["6521"] = {**pets["6521"], "job": "29", "heroSkillNo": 306521}
    # 非超级英雄但历史遗留 heroSkillNo != 0（job="7"）不得被误算作超级英雄候选
    pets["7319"] = {**pets["7319"], "job": "7", "heroSkillNo": 307319}
    return pa_mod.PetAvatarCatalog(
        pets=pets,
        manifest=None,
        icon_root=ASSETS_ROOT,
        attr_dir=ATTR_DIR,
        transform_skills=dict(cat.transform_skills),
    )


class _MultiHeroUi(_FakeAutoSelectUi):
    """模拟 ActionHero 左侧头像（42,138,39,39）与 HeroSelectPanel（Rect 2..4 张卡 + unshift 重排 / Sq 5+ 张卡）。"""

    def __init__(self, heroes, active_hero, centered_rect: bool = True):
        super().__init__()
        self.all_heroes = list(heroes)
        self.active_hero = active_hero
        self.centered_rect = centered_rect
        self.panel_list = []

    def _ordered_heroes(self):
        return [self.active_hero] + [h for h in self.all_heroes if h != self.active_hero]

    def _rect_boxes(self, n):
        ox, oy, scale = 98.0625, 68.75, 0.875
        if self.centered_rect:
            total_w = 160 * n + 29 * (n - 1)
            start_x = 452.5 - total_w / 2.0
        else:
            start_x = 69.0
        boxes = []
        for i in range(n):
            fx = start_x + 189 * i + 10
            fy = 107 + 24
            boxes.append((
                round(ox + fx * scale),
                round(oy + fy * scale),
                round(140 * scale),
                round(226 * scale),
            ))
        return boxes

    def click(self, xy):
        self.clicks.append((self.state, xy))
        if self.state == "lineup":
            if self._hit(xy, as_mod.SIDEBAR_COORDS[as_mod.ITEM_HERO]):
                if len(self.all_heroes) > 1:
                    self.state = "hero_sq" if len(self.all_heroes) > 4 else "hero_rect"
                    self.panel_list = self._ordered_heroes()
                return
        if self._hit(xy, as_mod.HERO_RECT_MODAL_CLOSE) or self._hit(xy, as_mod.HERO_SQ_MODAL_CLOSE):
            self.state = "lineup"
            return
        if self.state == "hero_rect":
            for i, (bx, by, bw, bh) in enumerate(self._rect_boxes(len(self.panel_list))):
                if bx <= xy[0] <= bx + bw and by <= xy[1] <= by + bh:
                    self.active_hero = self.panel_list[i]
                    self.state = "lineup"
                    return
        elif self.state == "hero_sq":
            for i, pt in enumerate(as_mod.HERO_SQ_CLICK_POINTS[:len(self.panel_list)]):
                if self._hit(xy, pt):
                    self.active_hero = self.panel_list[i]
                    self.state = "lineup"
                    return

    def capture(self) -> np.ndarray:
        frame = np.full((560, 960, 3), (32, 46, 78), dtype=np.uint8)
        if self.state == "lineup":
            cv2.rectangle(frame, (220, 90), (540, 480), (45, 90, 150), -1)
            _paste_icon(frame, PETICON_DIR / ("%d.png" % self.active_hero), as_mod.HERO_SIDEBAR_BOX, add_badges=False)
            return frame
        if self.state == "hero_rect":
            cv2.rectangle(frame, (110, 80), (850, 470), (26, 34, 58), -1)
            for box in self._rect_boxes(len(self.panel_list)):
                x, y, w, h = box
                cv2.rectangle(frame, (x, y), (x + w, y + h), (90, 110, 150), 2)
        elif self.state == "hero_sq":
            cv2.rectangle(frame, (95, 50), (870, 500), (24, 30, 52), -1)
            for i, rid in enumerate(self.panel_list):
                _paste_icon(frame, PETICON_DIR / ("%d.png" % rid), as_mod.HERO_SQ_ICON_BOXES[i], add_badges=False)
        return frame


def test_decode_formation_multi_hero_and_filter_non_hero_jobs():
    cat = _multi_hero_catalog()
    code = _code(
        pets=[
            {"p": 0, "r": 5201},
            {"p": 1, "r": 7319},  # job="7"，非超级英雄
            {"p": 2, "r": 6521, "ar": 1, "a": {"p": 4, "r": 6986}},  # 契约位超级英雄皮肤 6986 -> 本体 6984
            {"p": 5, "r": 7087},  # 本体 7078
        ],
        sc={"h": {"i": 307078}},
    )
    decoded = cat.decode_formation_auto_targets(code)
    assert decoded["hero_peers"] == [5201, 6521, 6984, 7078]
    assert 7319 not in decoded["hero_peers"]
    assert len(decoded["heroes"]) == 1
    assert decoded["heroes"][0]["hero_base"] == 7078
    assert decoded["heroes"][0]["skill_id"] == 307078


def test_multi_hero_selection_covers_rect_probe_and_sq_grid():
    cat = _multi_hero_catalog()
    spec = as_mod.parse_auto_select("left")["left"]

    # Case A：已在侧栏激活正确超级英雄（零弹窗点击直接跳过）
    code_2 = _code([{"p": 0, "r": 5201}, {"p": 1, "r": 6984}], sc={"h": {"i": 306984}})
    ui_ok = _MultiHeroUi(heroes=[5201, 6984], active_hero=6984)
    counts_ok = as_mod.apply_auto_select(ui_ok, "left", spec, code=code_2, catalog=cat)
    assert counts_ok[as_mod.ITEM_HERO] == 1
    assert ui_ok.active_hero == 6984
    assert not any(c[0] == "lineup" and ui_ok._hit(c[1], as_mod.SIDEBAR_COORDS[as_mod.ITEM_HERO]) for c in ui_ok.clicks)

    # Case B：3 名超级英雄（初始误选 5201，目标 7078，覆盖 centered 与 left-aligned + unshift 重排）
    code_3 = _code([{"p": 0, "r": 5201}, {"p": 1, "r": 6984}, {"p": 2, "r": 7078}], sc={"h": {"i": 307078}})
    for centered in (True, False):
        ui_3 = _MultiHeroUi(heroes=[5201, 6984, 7078], active_hero=5201, centered_rect=centered)
        counts_3 = as_mod.apply_auto_select(ui_3, "left", spec, code=code_3, catalog=cat)
        assert counts_3[as_mod.ITEM_HERO] == 1
        assert ui_3.active_hero == 7078

    # Case C：5 名超级英雄触发 SelectSoloPetSq 方形头像直接命中
    code_5 = _code(
        [{"p": 0, "r": 5201}, {"p": 1, "r": 6984}, {"p": 2, "r": 7078}, {"p": 3, "r": 7237}, {"p": 4, "r": 6521}],
        sc={"h": {"i": 307237}},
    )
    ui_5 = _MultiHeroUi(heroes=[5201, 6984, 7078, 7237, 6521], active_hero=5201)
    counts_5 = as_mod.apply_auto_select(ui_5, "left", spec, code=code_5, catalog=cat)
    assert counts_5[as_mod.ITEM_HERO] == 1
    assert ui_5.active_hero == 7237


def test_explicit_hero_skill_rule_and_cli_parsing():
    cat = _multi_hero_catalog()
    parsed = as_mod.parse_auto_select({"left": {"英雄技": 307078, "元能技": {"5201": "6984"}}})
    assert parsed["left"]["items"] == ["英雄技", "元能技"]
    plan = as_mod.resolve_side_actions(parsed["left"], _code([{"p": 0, "r": 5201}, {"p": 1, "r": 7078}, {"p": 2, "r": 6984}]), cat)
    assert plan[as_mod.ITEM_HERO][0]["hero_base"] == 7078
    assert plan[as_mod.ITEM_HERO][0]["skill_id"] == 307078

    cli = as_mod.parse_cli_auto_select(["left:英雄技,元能技"])
    assert cli["left"]["items"] == ["英雄技", "元能技"]
