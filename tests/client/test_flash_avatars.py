# -*- coding: utf-8 -*-
"""`tools/fetch_flash_avatars.py` 的离线测试。

覆盖（对应 t2 验收）：
- 符号选择：FORMATION(`_B`) 优先、缺失兜底 FANG(`_A`)、只有 `_R/_S` 时如实判 unsupported；
- 路径规则：`peticon/split/tinypeticon<id>`（tiny 可用）/ 主库 `peticon/peticon<id>`；
- 透明 PNG：真 alpha、按包围盒裁切、铺底的假透明会被拒；
- 映射：index 键是 raceId、指向 `peticon/<iconId>.png`，files 键是 iconId 且 kind=icon；
- 缺失：清单没条目 / 下载失败 / 没符号 / 渲染器没产出 都写真实中文原因；
- 门禁：三只样本不合格时整体中止；
- 幂等：第二次运行不重新下载、不重新渲染、产物字节不变；
- 时代过滤：没有 [灵初]/[神运] 前缀的条目一律跳过；
- FFDec 超时 / 退出码 / 启动失败 都转成中文错误。
"""
import json
import os
import struct
import subprocess
import sys

import pytest

_TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import fetch_flash_avatars as fa  # noqa: E402
import fetch_official_ui as ui    # noqa: E402
import swf_shape_svg as svg       # noqa: E402


# ------------------------------------------------------------------ 构造工具


def make_png(width=130, height=175, box=(34, 35, 94, 96), color=(200, 120, 60, 255),
             opaque=False):
    """合成一张 PNG：画布四周透明、中间一块不透明矩形（模拟 FFDec 导出的头像帧）。"""
    rgba = bytearray(width * height * 4)
    x0, y0, x1, y1 = box
    for y in range(height):
        for x in range(width):
            base = (y * width + x) * 4
            inside = x0 <= x < x1 and y0 <= y < y1
            if inside or opaque:
                r, g, b, a = color
                rgba[base:base + 4] = bytes((r, g, b, a))
    return svg.encode_png(width, height, bytes(rgba))


def pet(race_id, name, group=0):
    return {"orgName": name, "groupRaceId": group}


def sources_with(pets, manifest, whitelist=None, tiny_ids=None, tiny_since=2665):
    return {
        "manifest": manifest,
        "manifest_name": "versiondata~test.swf",
        "dictionary": {str(race_id): info for race_id, info in pets.items()},
        "form_groups": [],
        "faceid_whitelist": whitelist or [],
        "tiny_race_ids": set(tiny_ids or ()),
        "tiny_since": tiny_since,
        "unknown": None,
        "notes": [],
    }


class FakeFetch:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        if url not in self.mapping:
            raise ui.AssetError("下载失败：%s（HTTP 404）" % url)
        return self.mapping[url]


class FakeRunner:
    """假渲染器：按 swf 路径给符号表与 PNG 字节，并记录调用次数。"""

    def __init__(self, symbols_by_version=None, pngs_by_version=None, default_symbols=None,
                 default_png=None):
        self.symbols_by_version = symbols_by_version or {}
        self.pngs_by_version = pngs_by_version or {}
        self.default_symbols = default_symbols
        self.default_png = default_png if default_png is not None else make_png()
        self.calls = 0
        self.symbol_calls = []
        self.sprite_calls = []
        self.zooms = []

    @staticmethod
    def _version(swf_path):
        name = os.path.basename(swf_path)
        return name.rsplit("~", 1)[-1].replace(".swf", "") if "~" in name else name

    def available(self):
        return True

    def symbols(self, swf_path):
        self.calls += 1
        self.symbol_calls.append(swf_path)
        version = self._version(swf_path)
        if version in self.symbols_by_version:
            return self.symbols_by_version[version]
        if self.default_symbols is not None:
            return self.default_symbols
        return {"A": {"class": "mmo.pet.peticon%s_A" % version, "char_id": 11}}

    def sprite_pngs(self, swf_path, char_ids, zoom=1):
        self.calls += 1
        self.sprite_calls.append((swf_path, tuple(char_ids)))
        self.zooms.append(zoom)
        version = self._version(swf_path)
        png = self.pngs_by_version.get(version, self.default_png)
        return {char_id: png for char_id in char_ids}

    @property
    def timeout(self):
        return 180


def symbol_map(version, suffixes=("A",)):
    out = {}
    for index, suffix in enumerate(suffixes):
        out[suffix] = {"class": "mmo.pet.peticon%d_%s" % (version, suffix),
                       "char_id": 11 + index}
    return out


# ------------------------------------------------------------------ 符号与规则


def test_suffix_of_reads_only_this_family():
    assert fa.suffix_of("mmo.pet.peticon6855_A") == "A"
    assert fa.suffix_of("mmo.pet.peticon6855_F") == "F"
    assert fa.suffix_of("peticon5480_fla.炎帝进化235_5") == ""
    assert fa.suffix_of("mmo.pet.peticon5815_Action*0") == ""
    assert fa.suffix_of("") == ""


def test_parse_symbols_csv():
    text = '11;"mmo.pet.peticon6855_A"\n8;"mmo.pet.peticon6855_F"\n5;"mmo.pet.peticon6855_R"\n'
    symbols = fa.parse_symbols_csv(text)
    assert symbols["A"] == {"class": "mmo.pet.peticon6855_A", "char_id": 11}
    assert sorted(symbols) == ["A", "F", "R"]
    # 重复后缀只保留第一个；非本族类名忽略
    text2 = '1;"mmo.pet.peticon1_A"\n2;"mmo.pet.peticon1_A"\n3;"foo.bar_B"\n'
    assert fa.parse_symbols_csv(text2) == {"A": {"class": "mmo.pet.peticon1_A", "char_id": 1}}
    assert fa.parse_symbols_csv("") == {}


def test_pick_symbol_follows_client_chain():
    both = {"B": {"class": "mmo.pet.peticon1_B", "char_id": 1},
            "A": {"class": "mmo.pet.peticon1_A", "char_id": 2}}
    assert fa.pick_symbol(both)[0] == "B"          # 客户端先要 FORMATION
    only_a = {"A": {"class": "mmo.pet.peticon1_A", "char_id": 2}}
    assert fa.pick_symbol(only_a)[0] == "A"        # _B 缺失 → 兜底 FANG
    suffix, reason = fa.pick_symbol({"R": {"class": "mmo.pet.peticon1_R", "char_id": 3}})
    assert suffix is None and "_R" in reason and "没有布阵可用" in reason
    assert fa.pick_symbol({})[0] is None


def test_tiny_rule_and_resource_path():
    assert fa.is_tiny_available(2665, set(), 2665) is True
    assert fa.is_tiny_available(2664, set(), 2665) is False
    assert fa.is_tiny_available(1010, {1010}, 2665) is True     # 命中 RACE_ID_SET 白名单
    assert fa.is_tiny_available(None, set(), 2665) is False
    assert fa.avatar_resource_path(7560, True) == "peticon/split/tinypeticon7560"
    assert fa.avatar_resource_path(1010, False) == "peticon/peticon1010"


# ------------------------------------------------------------------ 计划


def test_build_plan_marks_missing_and_keeps_real_reason(tmp_path):
    pets = {
        7560: pet(7560, "[灵初]创始开初·昆吾"),
        5224: pet(5224, "[神运]无上今绝·无敌"),
        9999: pet(9999, "[神运]没有资源的家伙"),
        1234: pet(1234, "无时代前缀的旧精灵"),
    }
    manifest = {
        "peticon/split/tinypeticon7560": "2026102266221477",
        "peticon/split/tinypeticon5224": "2025061999178002",
    }
    sources = sources_with(pets, manifest)
    plan, missing = fa.build_plan(sources)
    planned = {entry["race_id"]: entry for entry in plan}
    assert sorted(planned) == [5224, 7560]
    assert planned[7560]["url"] == (
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~2026102266221477.swf")
    assert planned[7560]["cache_path"] == (
        os.path.join("play", "peticon", "split", "tinypeticon7560~2026102266221477.swf"))
    reasons = {entry["race_id"]: entry["reason"] for entry in missing}
    assert list(reasons) == [9999]
    assert "官方清单里没有" in reasons[9999] and "tinypeticon9999" in reasons[9999]
    # 判不出时代的一律跳过：既不在计划里，也不算 missing
    assert 1234 not in planned and 1234 not in reasons


def test_build_plan_uses_main_library_below_tiny_since():
    pets = {1010: pet(1010, "[神运]老时代本体")}
    manifest = {"peticon/peticon1010": "111", "peticon/split/tinypeticon1010": "222"}
    plan, missing = fa.build_plan(sources_with(pets, manifest, tiny_since=2665))
    assert not missing
    assert plan[0]["resource"] == "peticon/peticon1010"


def test_build_plan_only_filter():
    pets = {7560: pet(7560, "[灵初]甲"), 7569: pet(7569, "[灵初]乙")}
    manifest = {"peticon/split/tinypeticon7560": "1", "peticon/split/tinypeticon7569": "2"}
    plan, _missing = fa.build_plan(sources_with(pets, manifest), only=[7569])
    assert [entry["race_id"] for entry in plan] == [7569]


# ------------------------------------------------------------------ 真实导出流程


def _three_pets():
    return {
        7560: pet(7560, "[灵初]创始开初·昆吾"),
        5224: pet(5224, "[神运]无上今绝·无敌"),
        5284: pet(5284, "[神运]幸运星星·不休", group=5262),
        5262: pet(5262, "[神运]不朽天命·我自不休"),
    }


def _three_sources(extra_manifest=None):
    manifest = {
        "peticon/split/tinypeticon7560": "v7560",
        "peticon/split/tinypeticon5224": "v5224",
        "peticon/split/tinypeticon5284": "v5284",
        "peticon/split/tinypeticon5262": "v5262",
    }
    if extra_manifest:
        manifest.update(extra_manifest)
    return sources_with(_three_pets(), manifest)


def _swf_bytes(sprite_id=11, frames=1):
    """造一份最小可用 SWF（FWS + 一个 DefineSprite），让帧数解析走真实代码路径。"""
    body = bytes([0x00])                              # RECT：nbits = 0（1 字节）
    body += b"\x00\x0c"                               # frameRate 12.0
    body += b"\x00\x01"                               # frameCount 1
    payload = struct.pack("<HH", sprite_id, frames) + b"\x00\x00"   # spriteId, 帧数, End
    body += struct.pack("<H", (39 << 6) | len(payload)) + payload
    body += b"\x00\x00"                               # 主时间轴 End
    return b"FWS" + bytes([9]) + struct.pack("<I", 8 + len(body)) + body


def test_export_writes_transparent_icon_and_index(tmp_path):
    out = str(tmp_path / "official")
    fetch = FakeFetch({
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5224~v5224.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5284~v5284.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5262~v5262.swf": _swf_bytes(),
    })
    runner = FakeRunner()
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                                sources=_three_sources(), log=lambda *a: None)
    assert section["status"] == "exported"
    assert section["index"] == {"7560": "peticon/7560.png",
                                "5224": "peticon/5224.png",
                                "5284": "peticon/5284.png",
                                "5262": "peticon/5262.png"}
    entry = section["files"]["7560"]
    assert entry["kind"] == "icon"
    assert entry["rel"] == "peticon/7560.png"
    assert entry["suffix"] == "A" and entry["symbol_type"] == "FANG"
    assert entry["symbol"] == "mmo.pet.peticonv7560_A"
    assert entry["sprite_frames"] == 1 and entry["exported_frame"] == 1
    assert entry["source_url"].endswith("tinypeticon7560~v7560.swf")
    assert entry["sha256"] == ui.sha256_of(open(os.path.join(out, "peticon", "7560.png"), "rb").read())
    assert entry["width"] == 60 and entry["height"] == 61     # 130x175 画布 → bbox 裁切
    assert section["totals"]["avatar"] == 4
    assert section["stats"]["lingchu"]["avatar"] == 1
    assert section["stats"]["shenyun"]["avatar"] == 3
    assert section["ffdec_calls"] == runner.calls
    # 落盘的是裁切后的紧凑图（内容铺满），透明信息来自原始画布——两者关系在这里核对
    data = open(os.path.join(out, "peticon", "5224.png"), "rb").read()
    width, height, rgba = fa.native._decode_png_rgba(data)
    assert (width, height) == (60, 61)
    assert rgba[((height // 2) * width + width // 2) * 4 + 3] == 255
    raw_report = fa.measure_png(make_png())
    assert raw_report["bbox"] == (34, 35, 94, 96)
    assert raw_report["canvas_transparent_ratio"] > 0.5
    assert fa.measure_png(data)["canvas_transparent_ratio"] == 0.0
    assert section["avatar_rule"]["symbol_chain"] == ["_B", "_A"]
    assert "poster" in section["avatar_rule"]["poster_is_not_icon"]


def test_index_registers_aliased_race_ids(tmp_path):
    """faceId ≥ 10000 的别名（如 166974 → 6974）与本体共用一个 PNG，但 index 两个 raceId 都要有。"""
    out = str(tmp_path / "official")
    pets = {
        6974: pet(6974, "[灵初]神预天命·女帝"),
        166974: pet(166974, "[灵初]神预天命·女帝"),
        5224: pet(5224, "[神运]无上今绝·无敌"),
        5284: pet(5284, "[神运]幸运星星·不休", group=5262),
        5262: pet(5262, "[神运]不朽天命·我自不休"),
    }
    manifest = {
        "peticon/split/tinypeticon6974": "v6974",
        "peticon/split/tinypeticon5224": "v5224",
        "peticon/split/tinypeticon5284": "v5284",
        "peticon/split/tinypeticon5262": "v5262",
    }
    fetch = FakeFetch({
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon6974~v6974.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5224~v5224.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5284~v5284.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5262~v5262.swf": _swf_bytes(),
    })
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=FakeRunner(), fetch=fetch,
                                sources=sources_with(pets, manifest), preflight=False,
                                log=lambda *a: None)
    assert section["index"]["6974"] == "peticon/6974.png"
    assert section["index"]["166974"] == "peticon/6974.png"
    assert sorted(section["files"]["6974"]["race_ids"]) == [6974, 166974]
    assert section["files"]["6974"]["race_id"] in (6974, 166974)


def test_export_uses_backup_symbol_when_formation_missing(tmp_path):
    out = str(tmp_path / "official")
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf":
                       _swf_bytes()})
    runner = FakeRunner()

    def symbols(swf_path):
        return {"A": {"class": "mmo.pet.peticon7560_A", "char_id": 11}}

    runner.symbols = symbols
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                                sources=_three_sources(), only=[7560], preflight=False,
                                log=lambda *a: None)
    assert section["files"]["7560"]["suffix"] == "A"
    assert section["stats"]["lingchu"]["symbols"] == {"A": 1}


def test_export_accepts_formation_symbol_when_present(tmp_path):
    out = str(tmp_path / "official")

    def symbols(swf_path):
        return {"B": {"class": "mmo.pet.peticon7560_B", "char_id": 7},
                "A": {"class": "mmo.pet.peticon7560_A", "char_id": 11}}

    runner = FakeRunner()
    runner.symbols = symbols
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf":
                       _swf_bytes()})
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                                sources=_three_sources(), only=[7560], preflight=False,
                                log=lambda *a: None)
    assert section["files"]["7560"]["suffix"] == "B"
    assert section["files"]["7560"]["char_id"] == 7


def test_export_reports_download_failure_as_missing(tmp_path):
    out = str(tmp_path / "official")
    fetch = FakeFetch({})                     # 全部 404
    runner = FakeRunner()
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                                sources=_three_sources(), only=[7560], preflight=False,
                                log=lambda *a: None)
    assert section["index"] == {} and section["files"] == {}
    item = section["missing"][0]
    assert item["status"] == "missing" and "下载失败" in item["reason"]
    assert section["totals"]["missing"] == 1
    assert not os.path.exists(os.path.join(out, "peticon", "7560.png"))


def test_export_reports_unsupported_when_no_avatar_symbol(tmp_path):
    out = str(tmp_path / "official")

    def symbols(swf_path):
        return {"R": {"class": "mmo.pet.peticon7560_R", "char_id": 5},
                "S": {"class": "mmo.pet.peticon7560_S", "char_id": 2}}

    runner = FakeRunner()
    runner.symbols = symbols
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf":
                       _swf_bytes()})
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                                sources=_three_sources(), only=[7560], preflight=False,
                                log=lambda *a: None)
    item = section["missing"][0]
    assert item["status"] == "unsupported" and "_R" in item["reason"]
    assert section["index"] == {}


def test_export_rejects_opaque_canvas_as_fake_alpha(tmp_path):
    out = str(tmp_path / "official")
    runner = FakeRunner(default_png=make_png(opaque=True))
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf":
                       _swf_bytes()})
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                                sources=_three_sources(), only=[7560], preflight=False,
                                log=lambda *a: None)
    item = section["missing"][0]
    assert item["status"] == "unsupported"
    assert "假透明" in item["reason"]
    assert not os.path.exists(os.path.join(out, "peticon", "7560.png"))


def test_export_is_idempotent(tmp_path):
    out = str(tmp_path / "official")
    os.makedirs(out)
    ui.write_manifest(out, {"schema": 1, "files": {}, "maps": {}})
    fetch = FakeFetch({
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5224~v5224.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5284~v5284.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5262~v5262.swf": _swf_bytes(),
    })
    runner = FakeRunner()
    first = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                              sources=_three_sources(), log=lambda *a: None)
    fa.merge_into_manifest(out, first)
    png_before = open(os.path.join(out, "peticon", "7560.png"), "rb").read()
    calls_before = len(fetch.calls)
    runner.calls = 0

    second = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                               sources=_three_sources(), log=lambda *a: None)
    assert len(fetch.calls) == calls_before          # 不再下载
    assert runner.calls == 0                          # 不再渲染
    assert second["stats"]["lingchu"]["reused"] == 1
    for icon in ("7560", "5224", "5284", "5262"):
        assert second["files"][icon]["sha256"] == first["files"][icon]["sha256"]
    assert open(os.path.join(out, "peticon", "7560.png"), "rb").read() == png_before


def test_preflight_aborts_batch_when_sample_fails(tmp_path):
    out = str(tmp_path / "official")
    # 门禁会挑到 7560（灵初本体）；让它产出铺底的不透明图 → 整体中止
    runner = FakeRunner(default_png=make_png(opaque=True))
    fetch = FakeFetch({
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5224~v5224.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5284~v5284.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon5262~v5262.swf": _swf_bytes(),
    })
    with pytest.raises(fa.AvatarError) as excinfo:
        fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                          sources=_three_sources(), log=lambda *a: None)
    assert "门禁" in str(excinfo.value)
    assert not os.path.exists(os.path.join(out, "peticon", "5262.png"))


def test_dry_run_writes_nothing(tmp_path):
    out = str(tmp_path / "official")
    fetch = FakeFetch({})
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir=None, fetch=fetch, sources=_three_sources(),
                                dry_run=True, log=lambda *a: None)
    assert section["status"] == "dry-run"
    assert section["index"] == {} and section["files"] == {}
    assert fetch.calls == []
    assert not os.path.exists(os.path.join(out, "peticon"))


def test_export_without_renderer_reports_chinese_reason(tmp_path):
    with pytest.raises(fa.AvatarError) as excinfo:
        fa.export_avatars(str(tmp_path), ffdec_dir=None, fetch=FakeFetch({}),
                          sources=_three_sources(), log=lambda *a: None)
    assert "--ffdec" in str(excinfo.value) and "矢量" in str(excinfo.value)


def test_export_with_missing_ffdec_jar(tmp_path):
    empty = tmp_path / "ffdec-empty"
    empty.mkdir()
    with pytest.raises(fa.AvatarError) as excinfo:
        fa.export_avatars(str(tmp_path), ffdec_dir=str(empty), fetch=FakeFetch({}),
                          sources=_three_sources(), log=lambda *a: None)
    assert "ffdec.jar" in str(excinfo.value)


# ------------------------------------------------------------------ manifest 合并


# ------------------------------------------------------------------ 高倍渲染（t7）


def _plate_png(size=240, colors=6):
    """合成一张 size×size 的多色不透明图（当作「矢量高倍渲染」的替身）。"""
    rgba = bytearray(size * size * 4)
    palette = [(20 + 30 * i, 240 - 25 * i, 60 + 20 * i, 255) for i in range(colors)]
    band = max(1, size // colors)
    for y in range(size):
        for x in range(size):
            base = (y * size + x) * 4
            rgba[base:base + 4] = bytes(palette[min(colors - 1, x // band)])
    return svg.encode_png(size, size, bytes(rgba))


def _nearest_upscale(png_bytes, scale):
    """把一张图按 scale 倍最近邻放大（这就是「栅格放大器」，块状度应接近 1）。"""
    width, height, rgba = fa.native._decode_png_rgba(png_bytes)
    big_w, big_h = width * scale, height * scale
    out = bytearray(big_w * big_h * 4)
    for y in range(big_h):
        src_row = (y // scale) * width * 4
        for x in range(big_w):
            src = src_row + (x // scale) * 4
            dst = (y * big_w + x) * 4
            out[dst:dst + 4] = rgba[src:src + 4]
    return svg.encode_png(big_w, big_h, bytes(out))


def test_render_scale_defaults_to_four_and_is_passed_to_ffdec(tmp_path):
    out = str(tmp_path / "official")
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf":
                       _swf_bytes()})
    runner = FakeRunner()
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec",
                                runner=runner, fetch=fetch, sources=_three_sources(),
                                only=[7560], preflight=False, log=lambda *a: None)
    assert fa.RENDER_SCALE == 4
    assert runner.zooms == [4]                        # 默认就按 4 倍让 FFDec 渲染
    assert section["render"]["scale"] == 4
    assert section["render"]["ffdec_option"] == "-zoom 4"
    assert section["files"]["7560"]["render_scale"] == 4


def test_render_scale_one_keeps_legacy_behavior(tmp_path):
    out = str(tmp_path / "official")
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf":
                       _swf_bytes()})
    runner = FakeRunner()
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec",
                                runner=runner, fetch=fetch, sources=_three_sources(),
                                only=[7560], preflight=False, render_scale=1,
                                log=lambda *a: None)
    assert runner.zooms == [1]
    assert section["files"]["7560"]["render_scale"] == 1
    assert section["render"]["ffdec_option"] == "无"


def test_render_records_scaled_size_and_base_size(tmp_path):
    out = str(tmp_path / "official")
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf":
                       _swf_bytes()})
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec",
                                runner=FakeRunner(default_png=_plate_png(240, 6)), fetch=fetch,
                                sources=_three_sources(), only=[7560], preflight=False,
                                log=lambda *a: None)
    entry = section["files"]["7560"]
    assert (entry["width"], entry["height"]) == (240, 240)
    assert (entry["base_width"], entry["base_height"]) == (60, 60)     # 原尺寸按倍数折算
    assert entry["render_scale"] == 4
    assert "blockiness" in entry
    # 索引路径与 kind 不变（前端不用改）
    assert section["index"]["7560"] == "peticon/7560.png"
    assert entry["kind"] == "icon"
    assert "-zoom 4" in entry["export"]


def test_reuse_requires_same_render_scale(tmp_path):
    out = str(tmp_path / "official")
    os.makedirs(out)
    ui.write_manifest(out, {"schema": 1, "files": {}, "maps": {}})
    url = "https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf"
    fetch = FakeFetch({url: _swf_bytes()})
    sources = _three_sources()
    first = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec",
                              runner=FakeRunner(default_png=_plate_png(240, 6)), fetch=fetch,
                              sources=sources, only=[7560], preflight=False, log=lambda *a: None)
    fa.merge_into_manifest(out, first)
    runner = FakeRunner(default_png=_plate_png(240, 6))
    second = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec",
                               runner=runner, fetch=fetch, sources=sources, only=[7560],
                               preflight=False, log=lambda *a: None)
    assert second["stats"]["lingchu"]["reused"] == 1        # 同倍数 → 复用
    assert runner.calls == 0
    third = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec",
                              runner=FakeRunner(default_png=_plate_png(60, 6)), fetch=fetch,
                              sources=sources, only=[7560], preflight=False, render_scale=1,
                              log=lambda *a: None)
    assert third["files"]["7560"]["render_scale"] == 1      # 换倍数 → 重新渲染，不复用 4 倍的图
    assert (third["files"]["7560"]["width"], third["files"]["7560"]["height"]) == (60, 60)


def _gradient_png(size=240):
    """逐像素变化的图（模拟真矢量渲染的抗锯齿边：4×4 单元格里颜色不纯）。"""
    rgba = bytearray(size * size * 4)
    for y in range(size):
        for x in range(size):
            base = (y * size + x) * 4
            rgba[base:base + 4] = bytes(((x * 7) % 256, (y * 5) % 256, (x + y) % 256, 255))
    return svg.encode_png(size, size, bytes(rgba))


def test_blockiness_separates_vector_render_from_nearest_upscale():
    source = _plate_png(60, 6)
    nearest = _nearest_upscale(source, 4)
    assert fa.blockiness(nearest, 4) >= 0.9         # 位图放大：几乎每块纯色
    assert fa.blockiness(_gradient_png(240), 4) < 0.9   # 高倍渲染：单元格里颜色不纯
    assert fa.blockiness(source, 1) == 0.0


def test_validate_avatar_uses_scaled_expectation():
    ok, note, _report = fa.validate_avatar(_plate_png(240, 6), "A", "测试", scale=4)
    assert ok and "期望 240×240" not in note         # 4 倍时期望跟着放大
    ok, note, _report = fa.validate_avatar(_plate_png(60, 6), "A", "测试", scale=4)
    assert ok and "期望 240×240" in note             # 只有 1 倍大小 → 提醒但不拒绝


def test_ffdec_command_includes_zoom_before_export(tmp_path, monkeypatch):
    jar = tmp_path / "ffdec.jar"
    jar.write_bytes(b"stub")
    runner = fa.FfdecRunner(str(tmp_path), timeout=5)
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)

        class Done:
            returncode = 0
            stdout = b"ok"

        out_dir = command[-2]
        folder = os.path.join(out_dir, "DefineSprite_11_mmo.pet.peticon7_A")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "1.png"), "wb") as stream:
            stream.write(_plate_png(240, 6))
        return Done()

    monkeypatch.setattr(fa.subprocess, "run", fake_run)
    runner.sprite_pngs(str(tmp_path / "a.swf"), [11], zoom=4)
    command = calls[-1]
    assert "-zoom" in command and command[command.index("-zoom") + 1] == "4"
    assert command.index("-zoom") < command.index("-export")


def test_merge_keeps_posters_separate_from_index(tmp_path):
    out = str(tmp_path / "official")
    os.makedirs(out)
    ui.write_manifest(out, {"schema": 1, "files": {}, "maps": {}})
    section = {
        "schema": fa.SCHEMA, "status": "exported", "generated_at": "t", "generator": "g",
        "stats": {"lingchu": {"avatar": 1}}, "warnings": [], "missing": [],
        "files": {"7560": {"kind": "icon", "rel": "peticon/7560.png", "race_id": 7560}},
        "index": {"7560": "peticon/7560.png"},
        "posters": {"kind": "poster", "files": {"5220": {"rel": "peticon/5220.jpg"}},
                    "index": {"5220": "peticon/5220.jpg"}},
    }
    fa.merge_into_manifest(out, section)
    saved = json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8"))
    assert saved["peticon"]["index"] == {"7560": "peticon/7560.png"}
    assert saved["peticon"]["files"].keys() == {"7560"}
    assert saved["peticon"]["posters"]["files"]["5220"]["rel"] == "peticon/5220.jpg"
    # 老 UI 段不受影响
    assert saved["schema"] == 1


def test_merge_migrates_legacy_poster_entries(tmp_path):
    out = str(tmp_path / "official")
    os.makedirs(out)
    ui.write_manifest(out, {"schema": 1, "files": {}, "maps": {}})
    path = os.path.join(out, "manifest.json")
    data = json.load(open(path, encoding="utf-8"))
    data["peticon"] = {
        "files": {"5220": {"kind": "poster", "rel": "peticon/5220.jpg", "race_id": 5220}},
        "index": {"5220": "peticon/5220.jpg"},
        "stats": {"shenyun": {"poster": 1}},
        "generated_at": "old", "generator": "tools/fetch_peticon.py",
    }
    open(path, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False))
    section = {"schema": fa.SCHEMA, "status": "exported", "generated_at": "t",
               "generator": "g", "stats": {}, "warnings": [], "missing": [],
               "files": {"7560": {"kind": "icon", "rel": "peticon/7560.png", "race_id": 7560}},
               "index": {"7560": "peticon/7560.png"}}
    fa.merge_into_manifest(out, section)
    saved = json.load(open(path, encoding="utf-8"))
    assert saved["peticon"]["index"] == {"7560": "peticon/7560.png"}
    posters = saved["peticon"]["posters"]
    assert posters["files"]["5220"]["rel"] == "peticon/5220.jpg"
    assert "不是头像" in posters["note"]


def test_merge_requires_manifest(tmp_path):
    with pytest.raises(fa.AvatarError) as excinfo:
        fa.merge_into_manifest(str(tmp_path), {"files": {}})
    assert "fetch_official_ui.py" in str(excinfo.value)


# ------------------------------------------------------------------ FFDec 调用


def test_ffdec_reports_timeout_in_chinese(tmp_path, monkeypatch):
    jar = tmp_path / "ffdec.jar"
    jar.write_bytes(b"stub")
    runner = fa.FfdecRunner(str(tmp_path), timeout=5)

    def boom(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="java", timeout=5)

    monkeypatch.setattr(fa.subprocess, "run", boom)
    with pytest.raises(fa.AvatarError) as excinfo:
        runner.symbols(str(tmp_path / "a.swf"))
    assert "超时" in str(excinfo.value) and "5" in str(excinfo.value)


def test_ffdec_reports_exit_code_and_missing_java(tmp_path, monkeypatch):
    jar = tmp_path / "ffdec.jar"
    jar.write_bytes(b"stub")
    runner = fa.FfdecRunner(str(tmp_path), timeout=5)

    class Done:
        returncode = 2
        stdout = b"boom"

    monkeypatch.setattr(fa.subprocess, "run", lambda *a, **k: Done())
    with pytest.raises(fa.AvatarError) as excinfo:
        runner.symbols(str(tmp_path / "a.swf"))
    assert "退出码 2" in str(excinfo.value)

    def no_java(*args, **kwargs):
        raise OSError("java not found")

    monkeypatch.setattr(fa.subprocess, "run", no_java)
    with pytest.raises(fa.AvatarError) as excinfo:
        runner.symbols(str(tmp_path / "a.swf"))
    assert "启动失败" in str(excinfo.value)


def test_ffdec_parses_symbols_csv_and_sprite_dirs(tmp_path, monkeypatch):
    jar = tmp_path / "ffdec.jar"
    jar.write_bytes(b"stub")
    runner = fa.FfdecRunner(str(tmp_path), timeout=5)
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)

        class Done:
            returncode = 0
            stdout = b"ok"

        if "symbolClass" in command:
            out_dir = command[-2]
            os.makedirs(out_dir, exist_ok=True)
            with open(os.path.join(out_dir, "symbols.csv"), "w", encoding="utf-8") as stream:
                stream.write('11;"mmo.pet.peticon7_A"\n')
        else:
            out_dir = command[-2]
            folder = os.path.join(out_dir, "DefineSprite_11_mmo.pet.peticon7_A")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "1.png"), "wb") as stream:
                stream.write(make_png())
        return Done()

    monkeypatch.setattr(fa.subprocess, "run", fake_run)
    symbols = runner.symbols(str(tmp_path / "a.swf"))
    assert symbols["A"]["char_id"] == 11
    pngs = runner.sprite_pngs(str(tmp_path / "a.swf"), [11])
    assert set(pngs) == {11}
    sprite_command = calls[-1]
    assert "-ignorebackground" in sprite_command
    assert sprite_command.index("-ignorebackground") < sprite_command.index("-export")
    assert runner.calls == 2


def test_measure_and_crop_alpha():
    png = make_png(100, 120, box=(10, 20, 40, 80))
    report = fa.measure_png(png)
    assert report["bbox"] == (10, 20, 40, 80)
    assert report["canvas_transparent_ratio"] > 0.5
    cropped, info = fa.crop_alpha(png)
    assert (info["width"], info["height"]) == (30, 60)
    assert fa.measure_png(cropped)["bbox"] == (0, 0, 30, 60)
    with pytest.raises(fa.AvatarError):
        fa.crop_alpha(make_png(box=(0, 0, 0, 0)))


def test_sprite_frame_count_reads_define_sprite():
    assert fa.sprite_frame_count(_swf_bytes(sprite_id=11, frames=1), 11) == 1
    assert fa.sprite_frame_count(_swf_bytes(sprite_id=11, frames=3), 11) == 3
    assert fa.sprite_frame_count(_swf_bytes(sprite_id=11, frames=1), 99) is None
    assert fa.sprite_frame_count(b"not a swf", 11) is None      # 解析不了返回 None，不影响导出


def test_export_records_multiframe_sprite_but_exports_frame_one(tmp_path):
    out = str(tmp_path / "official")
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf":
                       _swf_bytes(sprite_id=11, frames=3)})
    runner = FakeRunner()
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                                sources=_three_sources(), only=[7560], preflight=False,
                                log=lambda *a: None)
    entry = section["files"]["7560"]
    assert entry["sprite_frames"] == 3 and entry["exported_frame"] == 1


def test_validate_avatar_reports_size_drift_but_passes():
    ok, note, report = fa.validate_avatar(make_png(300, 300, box=(10, 10, 80, 80)), "A")
    assert ok is True and "期望 60×60" in note
    assert report["bbox"] == (10, 10, 80, 80)


# ------------------------------------------------------------------ 与 fetch_peticon 的分工


def test_fetch_peticon_merge_keeps_avatar_index(tmp_path):
    """先跑头像、再跑立绘海报：海报进 posters，头像的 index/files 不被冲掉。"""
    import fetch_peticon as peticon

    out = str(tmp_path / "official")
    os.makedirs(out)
    ui.write_manifest(out, {"schema": 1, "files": {}, "maps": {}})
    path = os.path.join(out, "manifest.json")
    data = json.load(open(path, encoding="utf-8"))
    data["peticon"] = {
        "files": {"7560": {"kind": "icon", "rel": "peticon/7560.png", "race_id": 7560}},
        "index": {"7560": "peticon/7560.png"},
        "stats": {"lingchu": {"avatar": 1}},
        "missing": [],
        "generated_at": "avatar-run", "generator": "tools/fetch_flash_avatars.py",
    }
    open(path, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False))
    poster_section = {
        "files": {"5220": {"kind": "poster", "rel": "peticon/5220.jpg", "race_id": 5220}},
        "index": {"5220": "peticon/5220.jpg"},
        "stats": {"shenyun": {"poster": 1}},
        "missing": [{"race_id": 5201, "status": "missing"}],
        "generated_at": "poster-run", "generator": "tools/fetch_peticon.py",
    }
    peticon.merge_into_manifest(out, poster_section)
    saved = json.load(open(path, encoding="utf-8"))["peticon"]
    assert saved["index"] == {"7560": "peticon/7560.png"}
    assert saved["files"]["7560"]["kind"] == "icon"
    assert saved["posters"]["files"]["5220"]["rel"] == "peticon/5220.jpg"
    assert saved["posters"]["stats"] == {"shenyun": {"poster": 1}}
    assert saved["stats"] == {"lingchu": {"avatar": 1}}      # 头像统计不被海报统计覆盖


def test_fetch_peticon_cleanup_never_deletes_avatar_png(tmp_path):
    """海报工具的“清理遗留产物”只删 jpg/svg，绝不能删头像 PNG。"""
    import fetch_peticon as peticon

    out = str(tmp_path / "official")
    os.makedirs(os.path.join(out, "peticon"))
    avatar = os.path.join(out, "peticon", "7560.png")
    with open(avatar, "wb") as stream:
        stream.write(b"\x89PNG\r\n\x1a\n fake")
    ui.write_manifest(out, {"schema": 1, "files": {}, "maps": {}})

    swf = _swf_bytes()                                       # 合法 SWF，但没有位图/可画形状
    fetch = FakeFetch({ui.BASE + "peticon/peticon101~111.swf": swf})
    pets = {101: pet(101, "[灵初]测试本体")}
    manifest = {"peticon/peticon101": "111"}
    peticon.export_peticon(fetch, out, sources_with(pets, manifest), log=lambda *a: None)
    assert os.path.exists(avatar)                             # 头像没被删


# ------------------------------------------------------------------ 命令行


def test_main_reports_failure_without_renderer(tmp_path, capsys, monkeypatch):
    """没有 --ffdec 时立刻报中文错、退出码 1。

    这里把 `peticon.load_sources` 与皮肤表装载换成空夹具：命令行这条路径不该依赖真实 cache/
    （本机 Python 3.8 + 大 SWF 深递归偶发解释器级崩溃，见 CLAUDE.md；单元测试不背这个负担）。
    """
    monkeypatch.setattr(fa.peticon, "load_sources",
                        lambda cache_dir, log=print: sources_with({}, {}))
    monkeypatch.setattr(fa, "_attach_skin_index",
                        lambda sources, cache_dir, log=print: sources)
    code = fa.main(["--out", str(tmp_path), "--cache", str(tmp_path / "cache"), "--quiet"])
    assert code == 1
    assert "导出失败" in capsys.readouterr().err


def test_parse_only():
    assert fa._parse_only(None) is None
    assert fa._parse_only("7560, 5224") == [7560, 5224]
    with pytest.raises(fa.AvatarError):
        fa._parse_only("7560,abc")


# ------------------------------------------------------------------ 官方 faceId 映射（t2）


def _skin_sources(pets, manifest, groups=(), **kwargs):
    """带客户端皮肤表的 sources（`groups`: [[(raceId, raceIdNeed), ...], ...]）。"""
    import avatar_face_map as afm

    sources = sources_with(pets, manifest, **kwargs)
    sources["skin_index"] = afm.SkinIndex(
        [{"id": index, "name": "组%d" % index, "show": True,
          "availablePets": [{"no": i, "raceId": race, "raceIdNeed": base}
                            for i, (race, base) in enumerate(members)]}
         for index, members in enumerate(groups, start=1)])
    return sources


def _skin_pet(race_id, name, sign="皮肤", icon="1#9", group=0):
    return {"orgName": name, "sign": sign, "iconInfo": icon, "groupRaceId": group}


def test_build_plan_probes_client_url_with_default_version():
    """清单里没有 → 用客户端兜底的 ~2000 拼 URL，HEAD 200 就进计划（不再判 missing）。"""
    pets = {7532: pet(7532, "[灵初]万始归终·极"),
            7605: pet(7605, "[灵初]万血之冠·薇斯佩拉")}
    probed = []

    def probe(url):
        probed.append(url)
        return 200

    plan, missing = fa.build_plan(sources_with(pets, {}), probe=probe)
    assert not missing
    planned = {entry["icon_id"]: entry for entry in plan}
    assert sorted(planned) == [7532, 7605]
    assert planned[7532]["version"] == fa.DEFAULT_VERSION == "2000"
    assert planned[7532]["version_source"] == "default_2000"
    assert planned[7532]["url"] == (
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon7532~2000.swf")
    assert planned[7532]["probe_primary"] == 200
    assert sorted(probed) == sorted(planned[key]["url"] for key in planned)


def test_build_plan_manifest_version_wins_without_probing():
    pets = {7560: pet(7560, "[灵初]创始开初·昆吾")}
    calls = []
    plan, _missing = fa.build_plan(
        sources_with(pets, {"peticon/split/tinypeticon7560": "2026102266221477"}),
        probe=lambda url: calls.append(url) or 200)
    assert plan[0]["version_source"] == "manifest"
    assert plan[0]["version"] == "2026102266221477"
    assert calls == []                                  # 清单里有版本 → 不浪费一次 HEAD


def test_build_plan_head_404_marks_missing_per_race():
    pets = {6493: pet(6493, "[神运]王牌本体"),
            5648: _skin_pet(5648, "王牌·球魂", "神运,皮肤", group=6493)}

    def probe(url):
        return 404 if "tinypeticon5648" in url else 200

    plan, missing = fa.build_plan(sources_with(pets, {}), probe=probe)
    assert [entry["icon_id"] for entry in plan] == [6493]
    item = [row for row in missing if row["race_id"] == 5648][0]
    assert item["status"] == "missing"
    assert "HEAD 404" in item["reason"] and "tinypeticon5648" in item["reason"]


def test_build_plan_falls_back_to_raw_race_id_resource():
    """5619001 → 客户端要 tinypeticon9001（404），原始 id 有货 → 用原始 id 并标注来源。"""
    pets = {6494: pet(6494, "[神运]水漾本体"),
            5619001: _skin_pet(5619001, "水漾夏夜", "神运,皮肤", group=6494)}

    def probe(url):
        return 200 if "tinypeticon5619001" in url else 404

    plan, missing = fa.build_plan(sources_with(pets, {}), probe=probe)
    entries = {entry["icon_id"]: entry for entry in plan}
    assert sorted(entries) == [5619001]
    entry = entries[5619001]
    assert entry["resource"] == "peticon/split/tinypeticon5619001"
    assert entry["client_resource"] == "peticon/split/tinypeticon9001"
    assert entry["face_id_source"] == "raw_race_id_fallback"
    assert entry["races"][0]["face_id_source"] == "raw_race_id_fallback"
    assert [row["race_id"] for row in missing] == [6494]      # 本体自己的资源被 404


def test_build_plan_keeps_skin_group_face_id():
    """皮肤换脸：7606（月下玫瑰）按组内最新 7631 取资源，index 记 7606。"""
    pets = {7605: pet(7605, "[灵初]万血之冠·薇斯佩拉"),
            7606: _skin_pet(7606, "月下玫瑰·薇斯佩拉", "灵初,皮肤", group=7605),
            7631: _skin_pet(7631, "小小女王·薇斯佩拉", "灵初,皮肤", group=7605)}
    sources = _skin_sources(pets, {}, groups=[[(7606, 7605), (7631, 7605)]])
    plan, _missing = fa.build_plan(sources, probe=lambda url: 200)
    planned = {entry["icon_id"]: entry for entry in plan}
    assert sorted(planned) == [7605, 7631]              # 7606 与 7631 共用一份资源
    merged = planned[7631]
    assert merged["show_face_id"] == 7631
    assert sorted(race["race_id"] for race in merged["races"]) == [7606, 7631]
    assert merged["face_id_source"] == "skin_group"


def test_export_shared_resource_renders_once_and_indexes_every_race(tmp_path):
    out = str(tmp_path / "official")
    pets = {6974: pet(6974, "[灵初]神预天命·女帝"),
            166974: pet(166974, "[灵初]神预天命·女帝")}
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon6974~2000.swf":
                       _swf_bytes()})
    runner = FakeRunner()
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                                sources=sources_with(pets, {}), probe=lambda url: 200,
                                preflight=False, log=lambda *a: None)
    assert sorted(section["index"]) == ["166974", "6974"]
    assert section["index"]["166974"] == section["index"]["6974"] == "peticon/6974.png"
    assert len(runner.sprite_calls) == 1                # 一份资源只渲染一次
    assert section["totals"]["unique_icons"] == 1
    assert section["totals"]["avatar"] == 2             # 但索引是两条
    assert sorted(section["files"]["6974"]["race_ids"]) == [6974, 166974]


def test_export_records_named_targets_and_superseded(tmp_path):
    """旧映射被官方 faceId 改写时要留档（6528 → 7405 这类）。"""
    out = str(tmp_path / "official")
    os.makedirs(out)
    ui.write_manifest(out, {"schema": 1, "files": {}, "maps": {}})
    path = os.path.join(out, "manifest.json")
    data = json.load(open(path, encoding="utf-8"))
    data["peticon"] = {
        "files": {"6528": {"kind": "icon", "rel": "peticon/6528.png", "race_id": 6528,
                           "sha256": "old", "source_version": "v6528",
                           "source_path": "peticon/split/tinypeticon6528"}},
        "index": {"6528": "peticon/6528.png"},
    }
    open(path, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False))
    pets = {6493: pet(6493, "[神运]慵懒浮梦·奈非利塔"),
            6528: _skin_pet(6528, "慵懒浮梦·奈非利塔", "神运,皮肤", group=6493),
            7532: pet(7532, "[灵初]万始归终·极")}
    sources = _skin_sources(pets, {}, groups=[[(6528, 6493), (7405, 6493)]])
    fetch = FakeFetch({
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon7405~2000.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon7532~2000.swf": _swf_bytes(),
        "https://aoqi.100bt.com/play/peticon/split/tinypeticon6493~2000.swf": _swf_bytes(),
    })
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=FakeRunner(), fetch=fetch,
                                sources=sources, probe=lambda url: 200, preflight=False,
                                log=lambda *a: None)
    assert section["index"]["6528"] == "peticon/7405.png"
    assert section["superseded"]["6528"]["old_rel"] == "peticon/6528.png"
    assert "calcChangePetSkinFaceId" in section["superseded"]["6528"]["reason"]
    targets = section["totals"]["named_targets"]
    assert targets["7532"]["exported"] is True
    assert targets["7532"]["show_face_id"] == 7532
    assert section["source"]["faceid_rule"]["skin_face"]
    assert section["face_id_sources"]["skin_group"] == 1


def test_export_accepts_opaque_plate_avatar_with_alpha_kind(tmp_path):
    """少数资源的 `_A` 本身就是方形实底（艺术图自带底）：接受，并标 alpha_kind=opaque_plate。

    （对比 `test_export_rejects_opaque_canvas_as_fake_alpha`：那个是整块单色，属于铺底假透明。）
    """
    out = str(tmp_path / "official")

    def plate_png():
        size = 60
        rgba = bytearray(size * size * 4)
        palette = [(220, 60, 60, 255), (60, 200, 90, 255), (70, 110, 230, 255), (240, 220, 80, 255)]
        for y in range(size):
            for x in range(size):
                base = (y * size + x) * 4
                color = palette[(0 if y < size // 2 else 2) + (0 if x < size // 2 else 1)]
                rgba[base:base + 4] = bytes(color)
        return svg.encode_png(size, size, bytes(rgba))

    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon7560~v7560.swf":
                       _swf_bytes()})
    runner = FakeRunner(default_png=plate_png())
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec",
                                runner=runner, fetch=fetch, sources=_three_sources(),
                                only=[7560], preflight=False, log=lambda *a: None)
    entry = section["files"]["7560"]
    assert entry["alpha_kind"] == "opaque_plate"
    assert entry["canvas_transparent_ratio"] == 0.0
    assert entry["width"] == 60 and entry["height"] == 60
    assert any("自带实底" in text for text in section["warnings"])


def test_export_uses_symbol_class_from_swf_without_ffdec_symbol_call(tmp_path):
    """SWF 自带 SymbolClass 时不再调 FFDec 的 symbolClass（省一次 JVM 启动）。"""
    import avatar_face_map as afm

    out = str(tmp_path / "official")
    pets = {7532: pet(7532, "[灵初]万始归终·极")}
    swf = afm.build_symbol_class_swf([("mmo.pet.peticon7532_A", 11)], sprite_id=11)
    fetch = FakeFetch({"https://aoqi.100bt.com/play/peticon/split/tinypeticon7532~2000.swf": swf})
    runner = FakeRunner()
    section = fa.export_avatars(out, cache_dir=str(tmp_path / "cache"), ffdec_dir="tmp/ffdec", runner=runner, fetch=fetch,
                                sources=sources_with(pets, {}), probe=lambda url: 200,
                                preflight=False, log=lambda *a: None)
    assert runner.symbol_calls == []                    # 没问 FFDec 要符号表
    assert section["files"]["7532"]["symbol"] == "mmo.pet.peticon7532_A"
    assert section["files"]["7532"]["char_id"] == 11
