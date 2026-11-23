# -*- coding: utf-8 -*-
"""官方静态资源导出管线的测试：全部用合成样本，不联网、不读 output/ 与 capture/。

覆盖：
1. `tools/fetch_official_ui.py`：FairyGUI 包（描述 + 图集）解析、页号映射、格式魔数纠正、
   内容校验失败的中文报错、原子写入与重复运行不重写、manifest 结构。
2. `tools/swf_shape_svg.py`：合成 DefineShape4 → SVG（纯色/描边落地）；渐变、自校验不符一律跳过。
3. `tools/fetch_peticon.py`：时代判定（[灵初]/[神运] 前缀）、groupRaceId/FORM_CONF 扩展、
   faceId 规则、清单缺席记 missing（不下载）、上限与 dry-run、manifest 合并。
"""

import io
import json
import os
import struct
import sys
import zipfile
import zlib

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for path in (ROOT, os.path.join(ROOT, "tools"), os.path.join(ROOT, "tests", "client")):
    if path not in sys.path:
        sys.path.insert(0, path)

import fetch_official_ui as ui  # noqa: E402
import fetch_peticon as peticon  # noqa: E402
import swf_shape_svg as svg  # noqa: E402
from build import make_swf, symbol_class, tag  # noqa: E402


# ------------------------------------------------------------------ 合成素材


def png_bytes(width=32, height=32, rgba=(10, 20, 30, 255)):
    """生成一张合法的纯色 PNG（不依赖 Pillow）。"""
    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    raw = b"".join(b"\x00" + bytes(rgba) * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def jpeg_bytes():
    """最小的 JPEG 头（只用于「扩展名与魔数不一致」的判定，不要求能解码）。"""
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


PACKAGE_XML = """<packageDescription id="pkg" name="pkg">
  <resources>
    <component id="c1" name="Icon" path="/" size="32,32"/>
    <image id="i1" name="attr_1" path="/res/" size="32,32"/>
    <image id="i2" name="幻元通灵H5" path="/res/" size="32,32"/>
    <image id="i3" name="attr_2" path="/res/" size="32,32"/>
  </resources>
</packageDescription>"""

COMPONENT_XML = """<component size="32,32">
  <controller name="vs" pages="0,,1,,2," selected="1"/>
  <displayList>
    <image id="n1" name="n1" src="i1" xy="0,0"><gearDisplay controller="vs" pages="1"/></image>
    <image id="n2" name="n2" src="i3" xy="0,0"><gearDisplay controller="vs" pages="2"/></image>
  </displayList>
</component>"""


def package_xml_for(entries, component_id="c1"):
    """按 [(图片 id, 官方资源名)] 或 [(id, 名, 资源路径)] 拼一个 FairyGUI 的 package.xml。"""
    lines = ['<packageDescription id="pkg" name="pkg">', "  <resources>"]
    lines.append('    <component id="%s" name="Icon" path="/" size="32,32"/>' % component_id)
    for row in entries:
        item_id, name = row[0], row[1]
        path = row[2] if len(row) > 2 else "/res/"
        lines.append('    <image id="%s" name="%s" path="%s" size="32,32"/>' % (item_id, name, path))
    lines.append("  </resources>")
    lines.append("</packageDescription>")
    return "\n".join(lines)


def fui_zip(package_xml=PACKAGE_XML, component_xml=COMPONENT_XML, extra=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        if package_xml is not None:
            archive.writestr("package.xml", package_xml)
        if component_xml is not None:
            archive.writestr("11eo50.xml", component_xml)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def atlas_zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class FakeFetch(object):
    """按 URL 返回预置内容，并记录调用次数（证明「缺条目时不会去下载」）。"""

    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        if url not in self.mapping:
            raise ui.AssetError("测试里没有准备这个 URL：%s" % url)
        value = self.mapping[url]
        if isinstance(value, Exception):
            raise value
        return value

    def count(self, keyword):
        return sum(1 for url in self.calls if keyword in url)


def manifest_info():
    return {
        "start_version": "20260000000000000",
        "overrides": {},
        "manifest": {"common/icon/attributeicon": "111", "common/icon/jobicon": "222",
                     "common/icon/petmark": "333", "formationpanelv3/formationpanelv3_res": "444"},
        "start_url": "https://example.invalid/play/start~1.xml",
        "versiondata_url": "https://example.invalid/play/versiondata~1.swf",
    }


def standard_fetch(extra_ui=None):
    """假数据：现在只导 v3 一个包（common/icon 三包已按主人口径停用）。"""
    mapping = {}
    for spec in ui.PACKAGES:
        path = spec["path"]
        entries = [(item_id, name) for item_id, name in ui.V3_PICKS]
        extra = {"i7q30.xml": '<component size="1136,640"/>'} if spec["key"] == "ui_v3" else None
        mapping[ui.BASE + path + ".fui"] = fui_zip(
            package_xml=package_xml_for(entries), component_xml=None, extra=extra)
        mapping[ui.BASE + path + "@res.fui"] = atlas_zip({
            row[0] + ".png": png_bytes(32, 32, (index * 40 % 255, 10, 20, 255))
            for index, row in enumerate(entries)
        })
    mapping.update(extra_ui or {})
    return mapping


# ------------------------------------------------------------------ 位/形状编码


class BitWriter(object):
    def __init__(self):
        self.bits = []

    def write(self, value, width):
        for shift in range(width - 1, -1, -1):
            self.bits.append((value >> shift) & 1)

    def write_sb(self, value, width):
        self.write(value & ((1 << width) - 1), width)

    def align(self):
        while len(self.bits) % 8:
            self.bits.append(0)

    def align(self):
        while len(self.bits) % 8:
            self.bits.append(0)

    def align(self):
        while len(self.bits) % 8:
            self.bits.append(0)

    def tobytes(self):
        bits = list(self.bits)
        while len(bits) % 8:
            bits.append(0)
        out = bytearray()
        for index in range(0, len(bits), 8):
            byte = 0
            for bit in bits[index:index + 8]:
                byte = (byte << 1) | bit
            out.append(byte)
        return bytes(out)


def rect_bits(value, nbits, writer):
    """RECT 是位打包的，但规范要求 RECT 之后按字节对齐（解析端会 align）。"""
    writer.write(nbits, 5)
    for item in value:
        writer.write_sb(int(item), nbits)
    writer.align()


def shape4_payload(shape_id, bounds, fills, lines, records, line2=True):
    """按 SWF 规范拼一个 DefineShape4 标签内容（供解码器自测）。

    样式表是多字节小端字段、逐字节对齐，所以直接用 bytes 拼；只有形状记录是位打包的。
    """
    writer = BitWriter()
    rect_bits(bounds, 16, writer)
    rect_bits(bounds, 16, writer)   # EdgeBounds
    styles = bytearray()
    styles += bytes([0])            # 标志位
    styles += bytes([len(fills)])
    for rgba in fills:
        styles += bytes([0x00])     # 纯色填充
        styles += bytes(bytearray(rgba))
    styles += bytes([len(lines)])
    for rgba, width in lines:
        styles += struct.pack("<H", width)
        if line2:
            styles += struct.pack("<H", 0)   # Cap/Join/HasFill/... 全 0
        styles += bytes(bytearray(rgba))
    return struct.pack("<H", shape_id) + writer.tobytes() + bytes(styles) + records.tobytes()


def square_records(size, fill_index=1, line_index=0):
    """一个 style-change（moveTo + fillStyle1 [+ lineStyle]）加 4 条直边，围成正方形。"""
    writer = BitWriter()
    writer.write(1, 1)              # TypeFlag
    writer.write(0, 1)              # StateNewStyles
    writer.write(1 if line_index else 0, 1)   # StateLineStyle
    writer.write(1, 1)              # StateFillStyle1
    writer.write(0, 1)              # StateFillStyle0
    writer.write(1, 1)              # StateMoveTo
    writer.write(15, 5)
    writer.write_sb(0, 15)
    writer.write_sb(0, 15)
    writer.write(1, 5)              # 填充索引位宽
    writer.write(fill_index, 1)
    if line_index:
        writer.write(1, 5)          # 描边索引位宽
        writer.write(line_index, 1)
    for delta_x, delta_y in ((size, 0), (0, size), (-size, 0), (0, -size)):
        writer.write(1, 1)          # 是边
        writer.write(1, 1)          # 直边
        writer.write(15, 4)         # NumBits
        writer.write(1, 1)          # GeneralLineFlag
        writer.write_sb(delta_x, 15)
        writer.write_sb(delta_y, 15)
    writer.write(0, 1)              # TypeFlag=0（End）
    writer.write(0, 5)
    return writer


def peticon_swf(size=800, bounds=None, rgba=(200, 100, 50, 255), fills=None,
                lines=None, records=None, symbol="mmo.pet.peticon1_F"):
    bounds = bounds or (0, size, 0, size)
    fills = fills if fills is not None else [rgba]
    lines = lines or []
    records = records or square_records(size)
    payload = shape4_payload(1, bounds, fills, lines, records, line2=True)
    return make_swf([tag(83, payload), symbol_class([(1, symbol)])])


# ------------------------------------------------------------------ 1. 小工具


def test_detect_format_and_png_size():
    assert ui.detect_format(png_bytes(4, 4)) == "png"
    assert ui.detect_format(jpeg_bytes()) == "jpg"
    assert ui.detect_format(b"FWS\x0a") == "swf"
    assert ui.detect_format(b"<html>404</html>") == "unknown"
    assert ui.png_size(png_bytes(7, 5)) == (7, 5)
    assert ui.png_size(jpeg_bytes()) is None


def test_safe_name_keeps_chinese_and_strips_illegal_chars():
    assert ui.safe_name("幻元通灵H5") == "幻元通灵H5"
    assert ui.safe_name("a/b:c*?d") == "a_b_c_d"
    assert ui.safe_name("  ") == "未命名"


def test_write_if_changed_is_idempotent(tmp_path):
    path = os.path.join(str(tmp_path), "x.bin")
    assert ui.write_if_changed(path, b"abc") is True
    before = os.stat(path).st_mtime_ns
    assert ui.write_if_changed(path, b"abc") is False
    assert os.stat(path).st_mtime_ns == before
    assert ui.write_if_changed(path, b"abcd") is True
    assert open(path, "rb").read() == b"abcd"


# ------------------------------------------------------------------ 2. UI 导出


def test_export_writes_icons_maps_and_manifest(tmp_path):
    out = str(tmp_path / "official")
    fetch = FakeFetch(standard_fetch())
    manifest = ui.export(fetch, out, manifest_info(), log=lambda *a: None)

    # common/icon 三包整族停用：一个 attr/job/petmark 文件都不该出现
    for folder in ("attr", "job", "petmark"):
        assert not os.path.exists(os.path.join(out, folder)), folder
    assert all(not key.startswith(("attr/", "job/", "petmark/")) for key in manifest["files"])
    disabled = manifest["common_icon_disabled"]
    assert set(disabled["packages"]) == {"attr", "job", "petmark"}
    assert all(spec["reason"] and spec["flash_native_source"] for spec in disabled["packages"].values())
    assert manifest["h5_policy"]["banned"] is True
    assert os.path.exists(os.path.join(out, "ui", "v3", "bg.png"))
    assert os.path.exists(os.path.join(out, "ui", "v3"))

    assert manifest["schema"] == ui.SCHEMA
    assert manifest["source"]["kind"] == "flash-cdn"
    assert manifest["source"]["start_version"] == "20260000000000000"
    assert manifest["maps"]["attr_pages"] == {} and manifest["maps"]["job_pages"] == {}
    assert manifest["maps"]["job_pages_disabled"] == {}
    ui_files = [key for key in manifest["files"] if key.startswith("ui/v3/")]
    assert ui_files, "v3 布阵界面皮肤必须还在"
    entry = manifest["files"]["ui/v3/红外框.png"]
    assert entry["format"] == "png"
    assert (entry["width"], entry["height"]) == (32, 32)
    assert entry["source_url"].endswith("formationpanelv3_res@res.fui")
    assert len(entry["sha256"]) == 64
    assert manifest["missing"] == [] and manifest["warnings"] == []
    # 只下载了 v3 一个包的描述与图集，没有多余请求
    assert fetch.count(".fui") == 2


def test_common_icon_packages_are_disabled():
    """common/icon 三包（jobicon/attributeicon/petmark）不再出现在导出列表里。"""
    assert [spec["key"] for spec in ui.PACKAGES] == ["ui_v3"]
    assert set(ui.DISABLED_COMMON_ICON) == {"attr", "job", "petmark"}
    for key, spec in ui.DISABLED_COMMON_ICON.items():
        assert spec["path"].startswith("common/icon/"), key
        assert "H5" in spec["reason"] or "无法证明" in spec["reason"], key
        assert spec["flash_native_source"], key


def test_export_removes_common_icon_dirs(tmp_path):
    """历史导出的 attr/job/petmark 目录必须被清掉，而且重跑不恢复。"""
    out = str(tmp_path / "official")
    for folder in ("attr", "job", "petmark"):
        os.makedirs(os.path.join(out, folder))
        open(os.path.join(out, folder, "job_21.png" if folder == "job" else "x.png"), "wb").write(b"old")
    manifest = ui.export(FakeFetch(standard_fetch()), out, manifest_info(), log=lambda *a: None)
    for folder in ("attr", "job", "petmark"):
        assert not os.path.exists(os.path.join(out, folder)), folder
    removed = manifest["common_icon_disabled"]["removed"]
    assert "job/job_21.png" in removed and "attr/x.png" in removed and "petmark/x.png" in removed
    again = ui.export(FakeFetch(standard_fetch()), out, manifest_info(), log=lambda *a: None)
    assert again["common_icon_disabled"]["removed"] == []

def test_export_rejects_non_zip_payload(tmp_path):
    out = str(tmp_path / "official")
    mapping = standard_fetch()
    mapping[ui.BASE + "formationpanelv3/formationpanelv3_res.fui"] = b"<!DOCTYPE html><html>404</html>"
    with pytest.raises(ui.AssetError) as excinfo:
        ui.export(FakeFetch(mapping), out, manifest_info(), log=lambda *a: None)
    message = str(excinfo.value)
    assert "不是 ZIP" in message
    assert not os.path.exists(os.path.join(out, "ui", "v3", "红外框.png"))


def test_export_reports_missing_package_xml(tmp_path):
    out = str(tmp_path / "official")
    mapping = standard_fetch()
    mapping[ui.BASE + "formationpanelv3/formationpanelv3_res.fui"] = fui_zip(package_xml=None)
    with pytest.raises(ui.AssetError) as excinfo:
        ui.export(FakeFetch(mapping), out, manifest_info(), log=lambda *a: None)
    assert "package.xml" in str(excinfo.value)


def test_export_normalises_extension_by_magic(tmp_path):
    """图集里叫 `<id>.png` 但内容其实是 JPEG 时，按真实格式落成 .jpg 并如实记录。"""
    out = str(tmp_path / "official")
    mapping = standard_fetch()
    mapping = standard_fetch()
    atlas = {}
    for index, (item_id, _name) in enumerate(ui.V3_PICKS):
        atlas[item_id + ".png"] = jpeg_bytes() if index == 1 else png_bytes(32, 32)
    mapping[ui.BASE + "formationpanelv3/formationpanelv3_res@res.fui"] = atlas_zip(atlas)
    manifest = ui.export(FakeFetch(mapping), out, manifest_info(), log=lambda *a: None)
    jpeg_keys = [key for key, entry in manifest["files"].items() if entry["format"] == "jpg"]
    assert jpeg_keys, "内容其实是 JPEG 的条目要按真实格式落盘"
    key = jpeg_keys[0]
    assert os.path.exists(os.path.join(out, *key.split("/")))
    assert not os.path.exists(os.path.join(out, os.path.dirname(key), os.path.splitext(os.path.basename(key))[0] + ".png"))


def test_export_cleans_historical_h5_files(tmp_path):
    """上一轮留下的 H5 命名文件必须被清掉，不能只跳过新导出。"""
    out = str(tmp_path / "official")
    os.makedirs(os.path.join(out, "job"))
    stale = os.path.join(out, "job", "幻元通灵H5.png")
    open(stale, "wb").write(png_bytes(32, 32))
    stale2 = os.path.join(out, "job", "something_h5_extra.png")
    open(stale2, "wb").write(png_bytes(32, 32))
    keep = os.path.join(out, "job", "job_1.png")
    open(keep, "wb").write(b"keep-me")

    manifest = ui.export(FakeFetch(standard_fetch()), out, manifest_info(), log=lambda *a: None)

    assert not os.path.exists(stale) and not os.path.exists(stale2)
    # 整个 job 目录属于停用的 common/icon，连非 H5 的历史文件也一并清掉
    assert not os.path.exists(keep), "停用目录里的历史文件也要清"
    removed = manifest["h5_policy"]["removed"]
    assert "job/幻元通灵H5.png" in removed and "job/something_h5_extra.png" in removed
    # 再跑一遍：没有可清的，removed 为空（幂等）
    again = ui.export(FakeFetch(standard_fetch()), out, manifest_info(), log=lambda *a: None)
    assert again["h5_policy"]["removed"] == []


def test_ui_manifest_run_keeps_flash_native_section(tmp_path):
    """先跑原生图标工具、再跑 UI 工具，flash_native 段落不能被冲掉。"""
    out = str(tmp_path / "official")
    seeded = {"schema": ui.SCHEMA, "files": {}, "maps": {}, "missing": [], "warnings": [],
              "flash_native": {"status": "blocked", "plan_count": 38, "exported": 0}}
    ui.write_manifest(out, seeded)
    manifest = ui.export(FakeFetch(standard_fetch()), out, manifest_info(), log=lambda *a: None)
    ui.write_manifest(out, manifest)
    saved = json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8"))
    assert saved["flash_native"]["status"] == "blocked"
    assert saved["flash_native"]["plan_count"] == 38
    assert any(key.startswith("ui/v3/") for key in saved["files"])


def test_ui_cleanup_keeps_flash_native_files(tmp_path):
    """真实场景：先跑原生图标工具、再跑 UI 工具，job/attr 里的原生图不能被当 H5 清掉。"""
    out = str(tmp_path / "official")
    os.makedirs(os.path.join(out, "job"))
    os.makedirs(os.path.join(out, "attr"))
    native_files = {}
    for rel in ("job/神速.png", "attr/神水.png"):
        path = os.path.join(out, *rel.split("/"))
        open(path, "wb").write(png_bytes(32, 32))
        native_files[rel] = {"kind": "job", "name": rel.split("/")[1][:-4]}
    # 旧 H5 残留
    open(os.path.join(out, "job", "job_21.png"), "wb").write(b"h5-old")
    ui.write_manifest(out, {"schema": ui.SCHEMA, "files": {}, "maps": {},
                            "missing": [], "warnings": [],
                            "flash_native": {"status": "exported", "files": native_files}})
    manifest = ui.export(FakeFetch(standard_fetch()), out, manifest_info(), log=lambda *a: None)
    assert os.path.exists(os.path.join(out, "job", "神速.png")), "原生图标必须保留"
    assert os.path.exists(os.path.join(out, "attr", "神水.png"))
    assert not os.path.exists(os.path.join(out, "job", "job_21.png")), "旧 H5 残留要清掉"
    assert "job/job_21.png" in manifest["common_icon_disabled"]["removed"]


def test_h5_helpers_still_skip_and_clean(tmp_path):
    """H5 判定/清理助手继续有效（common/icon 停用后它们仍是第二道闸）。"""
    assert ui.is_h5_resource("幻元通灵H5") is True
    assert ui.is_h5_resource("神速") is False
    assert ui.is_h5_resource("attr_3", "/res/h5/") is True
    out = str(tmp_path / "x")
    os.makedirs(os.path.join(out, "ui"))
    open(os.path.join(out, "ui", "abc_h5.png"), "wb").write(b"1")
    assert ui.cleanup_h5_files(out) == ["ui/abc_h5.png"]
    assert ui.cleanup_h5_files(out) == []

def test_export_second_run_does_not_rewrite(tmp_path):
    out = str(tmp_path / "official")
    fetch = FakeFetch(standard_fetch())
    ui.export(fetch, out, manifest_info(), log=lambda *a: None)
    first = manifest_check = None
    path = os.path.join(out, "ui", "v3", "bg.png")
    mtime = os.stat(path).st_mtime_ns
    manifest = ui.export(FakeFetch(standard_fetch()), out, manifest_info(), log=lambda *a: None)
    assert os.stat(path).st_mtime_ns == mtime
    assert "written_at" not in manifest["files"]["ui/v3/bg.png"]
    ui.write_manifest(out, manifest)
    second = json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8"))
    assert second["files"]["ui/v3/bg.png"]["sha256"] == manifest["files"]["ui/v3/bg.png"]["sha256"]


def test_ui_manifest_run_keeps_existing_peticon_section(tmp_path):
    """先跑头像工具、再跑 UI 工具时，不能把 peticon 段落冲掉。"""
    out = str(tmp_path / "official")
    os.makedirs(out)
    seeded = {"schema": 1, "files": {}, "maps": {}, "peticon": {"files": {"101": {"rel": "peticon/101.svg"}}}}
    ui.write_manifest(out, seeded)
    manifest = ui.export(FakeFetch(standard_fetch()), out, manifest_info(), log=lambda *a: None)
    ui.write_manifest(out, manifest)
    saved = json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8"))
    assert saved["peticon"]["files"]["101"]["rel"] == "peticon/101.svg"
    assert "fetch_peticon.py" in saved["peticon"]["note"]
    assert any(key.startswith("ui/v3/") for key in saved["files"])


def test_write_readme_bans_h5_resources(tmp_path):
    out = str(tmp_path / "official")
    path = ui.write_readme(out)
    text = open(path, encoding="utf-8").read()
    assert "百田" in text and "不对外分发" in text
    # 主人口径：H5 命名/专用资源一律禁用，不再保留「随 Flash 包就保留」的例外说法
    assert "一律禁用" in text
    assert "不是从 H5 网站抓的" not in text
    assert "common/icon" in text and "一律不用" in text
    assert "flash_native_icons.json" in text
    # 原生图标现在有 job/attr，但 petmark 必须仍然不存在
    assert "| `petmark/`" not in text
    assert "Flash 原生职业图标" in text and "Flash 原生属性图标" in text
    assert "--ffdec" in text


# ------------------------------------------------------------------ 3. 形状 → SVG


def test_shape_export_solid_square():
    data = peticon_swf(size=800, rgba=(10, 120, 200, 255))
    result = svg.export_swf_to_svg(data)
    assert result["empty"] is False
    assert result["symbol"] == "mmo.pet.peticon1_F"
    assert '<path' in result["svg"] and "fill=\"#0a78c8\"" in result["svg"]
    assert result["width"] == pytest.approx(40, abs=0.5)
    assert result["height"] == pytest.approx(40, abs=0.5)
    # 四周闭合：4 条边 → 一条 M…L…L…L…L…Z
    assert result["svg"].count("L") >= 4 and "Z" in result["svg"]


def test_shape_export_with_stroke():
    data = peticon_swf(size=800, lines=[((0, 0, 0, 255), 20)],
                       records=square_records(800, line_index=1))
    result = svg.export_swf_to_svg(data)
    assert result["empty"] is False
    assert "stroke-width=\"1\"" in result["svg"]


def test_shape_gradient_is_skipped_with_warning():
    writer = BitWriter()
    rect_bits((0, 800, 0, 800), 16, writer)
    rect_bits((0, 800, 0, 800), 16, writer)
    writer.write(0, 8)
    writer.align()
    writer.write(1, 8)
    writer.write(0x10, 8)  # linearGradient：不支持
    for _ in range(8):
        writer.write(0, 8)
    writer.write(0, 8)
    writer.bits.extend(square_records(800).bits)
    payload = struct.pack("<H", 1) + writer.tobytes()
    data = make_swf([tag(83, payload), symbol_class([(1, "mmo.pet.peticon9_F")])])
    result = svg.export_swf_to_svg(data)
    assert result["empty"] is True
    assert any("渐变" in text or "0x10" in text for text in result["warnings"])


def test_shape_self_check_rejects_geometry_mismatch():
    """声明的 ShapeBounds 与画出来的几何差很多时，必须拒绝出图（不能画错）。"""
    data = peticon_swf(size=800, bounds=(0, 8000, 0, 8000))
    result = svg.export_swf_to_svg(data)
    assert result["empty"] is True
    assert any("自校验失败" in text for text in result["warnings"])


def test_shape_without_symbol_raises():
    data = make_swf([tag(83, shape4_payload(1, (0, 800, 0, 800), [(1, 2, 3, 255)], [],
                                            square_records(800)))])
    with pytest.raises(svg.ShapeError) as excinfo:
        svg.export_swf_to_svg(data)
    assert "符号" in str(excinfo.value)


def test_pick_symbol_prefers_formation_suffix():
    symbols = [svg.Symbol(1, "mmo.pet.peticon1_L"), svg.Symbol(2, "mmo.pet.peticon1_B")]
    symbol, why = svg.pick_symbol(symbols)
    assert symbol.char_id == 2 and "_B" in why


# ------------------------------------------------------------------ 4. 精灵头像候选集合


def dictionary_fixture():
    return {
        "101": {"orgName": "[灵初]甲", "groupRaceId": 0},
        "102": {"orgName": "甲的皮肤", "groupRaceId": 101},
        "103": {"orgName": "[灵初]乙（形态）", "groupRaceId": 0},
        "201": {"orgName": "[神运]丙", "groupRaceId": 0},
        "202": {"orgName": "丙的旧皮肤", "groupRaceId": 201},
        "301": {"orgName": "无前缀的老精灵", "groupRaceId": 0},
        "302": {"orgName": "老精灵皮肤", "groupRaceId": 301},
        "401": {"orgName": "[灵初]丁（另一形态）", "groupRaceId": 0},
    }


def test_collect_candidates_expands_skins_and_forms():
    candidates, unknown, bases, forms = peticon.collect_candidates(
        dictionary_fixture(), [[101, 103]])
    assert bases == 4                      # 101/103/201/401，都是带前缀的本体
    assert forms == 0                      # 103 已经是本体，不重复计
    assert candidates[101]["era"] == "lingchu" and candidates[101]["role"] == "base"
    assert candidates[102]["era"] == "lingchu" and candidates[102]["role"] == "skin"
    assert candidates[202]["era"] == "shenyun"
    assert 301 not in candidates and 302 not in candidates
    assert any(item["race_id"] in (301, 302) for item in unknown)


def test_form_group_pulls_in_unnamed_member():
    candidates, _unknown, _bases, forms = peticon.collect_candidates(
        dictionary_fixture(), [[101, 401, 999]])
    assert 999 not in candidates           # 图鉴里没有 999，不能凭空造
    assert forms == 0
    dictionary = dictionary_fixture()
    dictionary["999"] = {"orgName": "某个无前缀形态", "groupRaceId": 0}
    candidates, _unknown, _bases, forms = peticon.collect_candidates(dictionary, [[101, 401, 999]])
    assert forms == 1 and candidates[999]["role"] == "form"
    assert candidates[999]["era"] == "lingchu"


def test_icon_id_rule_uses_modulo_except_whitelist():
    whitelist = [130355, 6013001]
    assert peticon.icon_id_for(7580, whitelist) == 7580
    assert peticon.icon_id_for(130355, whitelist) == 130355
    assert peticon.icon_id_for(5999001, whitelist) == 9001
    assert peticon.icon_id_for(9001, []) == 9001


def test_probe_icon_prefers_normal_then_tiny():
    manifest = {"peticon/peticon5": "111", "peticon/split/tinypeticon5": "222",
                "peticon/split/tinypeticon6": "333"}
    assert peticon.probe_icon(manifest, 5) == ("peticon/peticon5", "111")
    assert peticon.probe_icon(manifest, 6) == ("peticon/split/tinypeticon6", "333")
    assert peticon.probe_icon(manifest, 7) == (None, None)


def peticon_sources(manifest=None, whitelist=None):
    return {
        "manifest": manifest if manifest is not None else {
            "peticon/peticon101": "111", "peticon/peticon102": "112",
        },
        "manifest_name": "versiondata~test.swf",
        "dictionary": dictionary_fixture(),
        "form_groups": [],
        "faceid_whitelist": whitelist or [],
        "tiny_race_ids": set(),
        "tiny_since": 2665,
        "notes": [],
    }


def test_export_peticon_writes_svg_and_records_missing(tmp_path):
    out = str(tmp_path / "official")
    mapping = {
        ui.BASE + "peticon/peticon101~111.swf": peticon_swf(size=800),
        ui.BASE + "peticon/peticon102~112.swf": peticon_swf(size=800),
    }
    fetch = FakeFetch(mapping)
    section = peticon.export_peticon(fetch, out, peticon_sources(), log=lambda *a: None)

    assert os.path.exists(os.path.join(out, "peticon", "101.svg"))
    assert io.open(os.path.join(out, "peticon", "101.svg"), encoding="utf-8").read().startswith("<?xml")
    assert section["files"]["101"]["rel"] == "peticon/101.svg"
    assert section["files"]["101"]["era"] == "lingchu"
    assert section["index"] == {"101": "peticon/101.svg", "102": "peticon/102.svg"}
    status_by_race = {item["race_id"]: item["status"] for item in section["missing"]}
    assert status_by_race[201] == "missing"        # 清单里没有 peticon 条目 → 不下载
    assert status_by_race[401] == "missing"
    assert section["stats"]["lingchu"]["exported"] == 2
    assert section["stats"]["shenyun"]["missing"] == 2   # 201 本体 + 202 皮肤
    assert fetch.count("201") == 0 and fetch.count("401") == 0
    assert section["unknown"]["count"] >= 2


def test_export_peticon_limit_and_dry_run(tmp_path):
    out = str(tmp_path / "official")
    mapping = {ui.BASE + "peticon/peticon101~111.swf": peticon_swf(size=800),
               ui.BASE + "peticon/peticon102~112.swf": peticon_swf(size=800)}
    section = peticon.export_peticon(FakeFetch(mapping), out, peticon_sources(),
                                     log=lambda *a: None, limit=1)
    statuses = [item["status"] for item in section["missing"]]
    assert statuses.count("not_attempted") == 1

    out2 = str(tmp_path / "official2")
    fetch = FakeFetch(mapping)
    section = peticon.export_peticon(fetch, out2, peticon_sources(), log=lambda *a: None,
                                     dry_run=True)
    assert fetch.calls == []                       # dry-run 不下载
    assert not os.path.exists(os.path.join(out2, "peticon"))
    assert section["files"] == {}


def test_export_peticon_unsupported_shape_is_reported(tmp_path):
    out = str(tmp_path / "official")
    mapping = {ui.BASE + "peticon/peticon101~111.swf": peticon_swf(size=800, bounds=(0, 8000, 0, 8000)),
               ui.BASE + "peticon/peticon102~112.swf": b"<html>not swf</html>"}
    section = peticon.export_peticon(FakeFetch(mapping), out, peticon_sources(), log=lambda *a: None)
    statuses = {item["race_id"]: item["status"] for item in section["missing"]}
    assert statuses[101] == "unsupported"
    assert statuses[102] == "missing"
    assert section["stats"]["lingchu"]["unsupported"] == 1
    assert not os.path.exists(os.path.join(out, "peticon", "101.svg"))


def test_merge_into_manifest_keeps_ui_section(tmp_path):
    out = str(tmp_path / "official")
    os.makedirs(out)
    base = {"schema": 1, "files": {"attr/attr_1.png": {"sha256": "x"}}, "maps": {"attr": {}}}
    ui.write_manifest(out, base)
    section = {"files": {"101": {"rel": "peticon/101.svg"}}, "missing": [], "stats": {}}
    peticon.merge_into_manifest(out, section)
    merged = json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8"))
    assert merged["peticon"]["files"]["101"]["rel"] == "peticon/101.svg"
    assert merged["files"]["attr/attr_1.png"]["sha256"] == "x"


def test_merge_into_manifest_requires_existing_manifest(tmp_path):
    out = str(tmp_path / "empty")
    os.makedirs(out)
    with pytest.raises(peticon.PetIconError) as excinfo:
        peticon.merge_into_manifest(out, {"files": {}})
    assert "fetch_official_ui.py" in str(excinfo.value)


def test_load_versiondata_reports_missing_cache(tmp_path):
    with pytest.raises(peticon.PetIconError) as excinfo:
        peticon.load_versiondata(str(tmp_path))
    assert "client_main.py" in str(excinfo.value)


# ------------------------------------------------------------------ 5. 位图（海报）导出


def png_pixels(data):
    """极简 PNG 解码：只认 8 位 RGBA + 过滤 0（本模块自己产出的格式）。"""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width = height = None
    idat = b""
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        payload = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, height = struct.unpack(">II", payload[:8])
        elif kind == b"IDAT":
            idat += payload
        elif kind == b"IEND":
            break
    raw = zlib.decompress(idat)
    stride = width * 4
    rows = []
    for row in range(height):
        base = row * (stride + 1)
        assert raw[base] == 0, "只支持过滤 0"
        rows.append(raw[base + 1:base + 1 + stride])
    return width, height, rows


def lossless2_payload(width, height, pixels, char_id=7):
    """构造 DefineBitsLossless2(format 5, 32 位预乘 ARGB) 的标签内容。"""
    raw = b"".join(bytes(pixel) for pixel in pixels)
    return (struct.pack("<HBHH", char_id, 5, width, height) + zlib.compress(raw))


def lossless_palette_payload(width, height, palette, indices, char_id=8):
    """构造 DefineBitsLossless(format 3, 8 位调色板) 的标签内容。"""
    table = b"".join(bytes((r, g, b)) for r, g, b in palette)
    table += b"\x00" * ((4 - len(table) % 4) % 4)
    stride = ((width + 3) // 4) * 4
    rows = bytearray()
    for row in range(height):
        line = bytes(indices[row * width:(row + 1) * width])
        rows += line + b"\x00" * (stride - width)
    return (struct.pack("<HBHHB", char_id, 3, width, height, len(palette) - 1)
            + table + zlib.compress(bytes(rows)))


def jpeg_with_sof(width, height):
    """造一个只有 SOF 的假 JPEG（够本模块读尺寸；不要求能解码）。"""
    sof = struct.pack(">BHH", 8, height, width) + b"\x01\x01\x11\x00"
    return b"\xff\xd8" + b"\xff\xc0" + struct.pack(">H", len(sof) + 2) + sof + b"\xff\xd9"


def jpeg3_payload(width, height, alpha=b"", char_id=9):
    image = jpeg_with_sof(width, height)
    return (struct.pack("<HI", char_id, len(image)) + image + zlib.compress(alpha or b"\x00"))


def test_decode_lossless2_keeps_alpha_and_unpremultiplies():
    # 文件里是预乘 ARGB：A=128、R=128、G=64、B=32 → 反预乘后约为 (255, 127, 63, 128)
    payload = lossless2_payload(2, 1, [(128, 128, 64, 32), (0, 0, 0, 0)])
    bitmap = svg.decode_lossless(payload, True)
    assert (bitmap.width, bitmap.height) == (2, 1)
    assert bitmap.rgba[3] == 128
    assert bitmap.rgba[0] == 255 and bitmap.rgba[1] in (127, 128)
    assert bitmap.rgba[7] == 0, "全透明像素保持 alpha=0"
    data = svg.encode_png(bitmap.width, bitmap.height, bitmap.rgba)
    width, height, rows = png_pixels(data)
    assert (width, height) == (2, 1)
    assert rows[0][:4] == bitmap.rgba[:4]


def test_decode_lossless_palette():
    payload = lossless_palette_payload(3, 2, [(255, 0, 0), (0, 255, 0)],
                                       [0, 1, 0, 1, 0, 1])
    bitmap = svg.decode_lossless(payload, False)
    assert (bitmap.width, bitmap.height) == (3, 2)
    assert bitmap.rgba[:4] == bytes((255, 0, 0, 255))
    assert bitmap.rgba[4:8] == bytes((0, 255, 0, 255))


def test_export_best_bitmap_prefers_portrait_jpeg():
    data = make_swf([tag(35, jpeg3_payload(240, 260)), symbol_class([(9, "mmo.pet.peticon1_B")])])
    result = svg.export_best_bitmap(data)
    assert result["empty"] is False
    assert result["ext"] == "jpg" and result["kind"] == "poster"
    assert (result["width"], result["height"]) == (240, 260)
    assert result["data"].startswith(b"\xff\xd8")
    assert any("alpha" in note for note in result["warnings"])


def test_export_best_bitmap_ignores_banner_and_tiny_icons():
    """只有横幅（超长宽比）和 21×21 小图时，不算头像，返回 empty。"""
    wide = make_swf([tag(21, struct.pack("<H", 5) + jpeg_with_sof(1200, 300))])
    assert svg.export_best_bitmap(wide)["empty"] is True
    tiny = make_swf([tag(35, jpeg3_payload(21, 21))])
    assert svg.export_best_bitmap(tiny)["empty"] is True


def test_fetch_peticon_writes_poster_and_index(tmp_path):
    out = str(tmp_path / "official")
    swf = make_swf([tag(35, jpeg3_payload(240, 260)), symbol_class([(9, "mmo.pet.peticon101_B")])])
    mapping = {ui.BASE + "peticon/peticon101~111.swf": swf,
               ui.BASE + "peticon/peticon102~112.swf": swf}
    section = peticon.export_peticon(FakeFetch(mapping), out, peticon_sources(), log=lambda *a: None)
    assert section["index"]["101"] == "peticon/101.jpg"
    assert section["files"]["101"]["kind"] == "poster"
    assert section["files"]["101"]["format"] == "jpg"
    assert os.path.exists(os.path.join(out, "peticon", "101.jpg"))
    assert section["stats"]["lingchu"]["poster"] == 2


def test_fetch_peticon_cleans_orphan_files(tmp_path):
    out = str(tmp_path / "official")
    os.makedirs(os.path.join(out, "peticon"))
    orphan = os.path.join(out, "peticon", "999.svg")
    open(orphan, "wb").write(b"<svg/>")
    swf = make_swf([tag(35, jpeg3_payload(240, 260))])
    mapping = {ui.BASE + "peticon/peticon101~111.swf": swf,
               ui.BASE + "peticon/peticon102~112.swf": swf}
    peticon.export_peticon(FakeFetch(mapping), out, peticon_sources(), log=lambda *a: None)
    assert not os.path.exists(orphan), "上一轮遗留、这一轮不产出的文件要清掉"
