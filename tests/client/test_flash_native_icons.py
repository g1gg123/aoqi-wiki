"""Flash 原生职业/属性图标导出工具的离线测试（合成 SWF，不联网、不读 output/）。"""
import json
import os
import struct
import sys
import zlib

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tools import fetch_flash_native_icons as native          # noqa: E402

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


# ------------------------------------------------------------------ 合成 SWF 工具


class BitWriter(object):
    def __init__(self):
        self.bits = []

    def ub(self, value, count):
        for shift in range(count - 1, -1, -1):
            self.bits.append((value >> shift) & 1)

    def sb(self, value, count):
        self.ub(value & ((1 << count) - 1), count)

    def bytes(self):
        out = bytearray()
        for index in range(0, len(self.bits), 8):
            chunk = self.bits[index:index + 8]
            while len(chunk) < 8:
                chunk.append(0)
            value = 0
            for bit in chunk:
                value = (value << 1) | bit
            out.append(value)
        return bytes(out)


def rect_bits(xmin, xmax, ymin, ymax):
    writer = BitWriter()
    nbits = 12
    writer.ub(nbits, 5)
    for value in (xmin, xmax, ymin, ymax):
        writer.sb(value, nbits)
    return writer.bytes()


def shape_payload(shape_id, size=20):
    """一个纯色小方块形状（DefineShape3），只要 ShapeBounds 合理即可。"""
    body = struct.pack("<H", shape_id) + rect_bits(0, size, 0, size)
    body += bytes((1, 0, 200, 30, 30, 255))          # 1 个填充：纯色 RGBA
    body += bytes((0,))                              # 0 条描边
    body += bytes((1, 0))                            # NumFillBits=1、NumLineBits=0
    body += bytes((0x00,))                           # End 记录
    return body


def tag(code, payload):
    if len(payload) < 0x3F:
        return struct.pack("<H", (code << 6) | len(payload)) + payload
    return struct.pack("<H", (code << 6) | 0x3F) + struct.pack("<I", len(payload)) + payload


def frame_label(label):
    return label.encode("utf-8") + b"\x00"


def sprite_payload(sprite_id, frames):
    """frames = [(shape_id, label)]；每帧一个 ShowFrame，按需带 PlaceObject2 + FrameLabel。"""
    body = struct.pack("<HH", sprite_id, len(frames))
    for shape_id, label in frames:
        body += tag(26, struct.pack("<H", 1) + struct.pack("<H", 1) + struct.pack("<H", shape_id)
                    + struct.pack("<6h", 0, 0, 0, 0, 0, 0))
        if label:
            body += tag(43, frame_label(label))
        body += tag(1, b"")
    body += tag(0, b"")
    return body


def symbol_class(pairs):
    body = struct.pack("<H", len(pairs))
    for tag_id, name in pairs:
        body += struct.pack("<H", tag_id) + name.encode("utf-8") + b"\x00"
    return body


def make_swf(tags, version=10):
    # SWF 主体 = RECT(1 字节，nbits=0) + 帧率(2) + 帧数(2) + 标签流；iter_tags 会跳过前 5 字节
    body = b"\x00" + struct.pack("<HH", 12, 1)
    body += b"".join(tag(code, payload) for code, payload in tags)
    body += tag(0, b"")                              # End
    return b"FWS" + bytes((version,)) + struct.pack("<I", 8 + len(body)) + body


def sample_swf():
    """两个图标 Sprite：职业按帧标签、属性按帧号（帧 21–28 = 神草…神幻）。"""
    job_frames = [(1, "j神速"), (2, "j神攻"), (3, "j超级英雄_元素师")]
    attr_frames = [(1, "") for _ in range(28)]
    tags = [
        (2, shape_payload(1)),
        (2, shape_payload(2)),
        (2, shape_payload(3)),
        (39, sprite_payload(279, job_frames)),
        (39, sprite_payload(62, attr_frames)),
        (76, symbol_class([(279, "mmo.interacthelper.jobtype_res1"),
                           (62, "mmo.interacthelper.racetype_res")])),
    ]
    return make_swf(tags)


def png_bytes(width=20, height=18, color=(200, 30, 30, 255)):
    raw = bytearray()
    for _ in range(height):
        raw.append(0)
        raw += bytes(color) * width

    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))


@pytest.fixture
def cached_swf(tmp_path):
    """把合成 SWF 放进假缓存目录，并伪造 versiondata 让工具不去联网。"""
    cache = tmp_path / "cache"
    target = cache / "interact"
    target.mkdir(parents=True)
    (target / "petattribute_res~2025053032506867.swf").write_bytes(sample_swf())
    return str(cache)


# ------------------------------------------------------------------ 计划（无渲染器）


def test_plan_lists_job_labels_and_attributes(tmp_path, cached_swf, monkeypatch):
    monkeypatch.setattr(native.peticon, "load_versiondata",
                        lambda cache_dir: ({"interact/petattribute_res": "2025053032506867"}, ""))
    payload = native.export(str(tmp_path / "out"), cache_dir=cached_swf,
                            log=lambda *a: None)
    rels = [item["rel"] for item in payload["plan"]]
    assert "job/神速.png" in rels and "job/神攻.png" in rels
    assert "job/超级英雄_元素师.png" in rels, "双职按帧标签命名，不能拍平成单职"
    assert "attr/神水.png" in rels and "attr/神幻.png" in rels
    assert payload["status"] == "blocked"
    assert payload["files"] == {}
    job = [p for p in payload["plan"] if p["rel"] == "job/神速.png"][0]
    assert job["frame"] == 1 and job["frame_label"] == "j神速"
    assert job["symbol"] == "mmo.interacthelper.jobtype_res1" and job["sprite_id"] == 279
    attr = [p for p in payload["plan"] if p["rel"] == "attr/神水.png"][0]
    assert attr["frame"] == 22 and attr["attribute_id"] == 22


def test_plan_writes_no_images_and_merges_manifest(tmp_path, cached_swf, monkeypatch):
    monkeypatch.setattr(native.peticon, "load_versiondata",
                        lambda cache_dir: ({"interact/petattribute_res": "2025053032506867"}, ""))
    out = str(tmp_path / "out")
    payload = native.export(out, cache_dir=cached_swf, log=lambda *a: None)
    native.merge_into_manifest(out, payload)
    assert not os.path.exists(os.path.join(out, "job"))
    assert not os.path.exists(os.path.join(out, "attr"))
    plan = json.load(open(os.path.join(out, "flash_native_icons.json"), encoding="utf-8"))
    assert plan["status"] == "blocked" and plan["files"] == {}
    assert plan["plan"] and plan["missing"], "每帧都要记 missing 与原因"
    assert any("渲染器" in note for note in plan["reasons"])
    manifest = json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8"))
    assert manifest["flash_native"]["status"] == "blocked"
    assert manifest["flash_native"]["plan_count"] == len(payload["plan"])


def test_usage_error_message(tmp_path, cached_swf, monkeypatch, capsys):
    monkeypatch.setattr(native.peticon, "load_versiondata",
                        lambda cache_dir: ({"interact/petattribute_res": "2025053032506867"}, ""))
    code = native.main(["--out", str(tmp_path / "out"), "--cache", cached_swf])
    assert code == 0
    out = capsys.readouterr().out
    assert "阻塞" in out and "渲染器" in out


# ------------------------------------------------------------------ 有渲染器


def fake_renderer(tmp_path, mode="ok"):
    """假渲染器：按命令模板参数写出 PNG（mode=garbage 时写非 PNG 内容）。"""
    script = tmp_path / "fake_renderer.py"
    script.write_text(
        "import sys\n"
        "out = sys.argv[-1]\n"
        "if %r == 'garbage':\n"
        "    open(out, 'wb').write(b'not a png')\n"
        "else:\n"
        "    open(out, 'wb').write(%r)\n"
        % (mode, png_bytes()), encoding="utf-8")
    return '"%s" "%s" {out}' % (sys.executable, script)


def test_renderer_exports_png_and_records_sha(tmp_path, cached_swf, monkeypatch):
    monkeypatch.setattr(native.peticon, "load_versiondata",
                        lambda cache_dir: ({"interact/petattribute_res": "2025053032506867"}, ""))
    out = str(tmp_path / "out")
    payload = native.export(out, cache_dir=cached_swf, renderer_cmd=fake_renderer(tmp_path),
                            log=lambda *a: None)
    assert payload["status"] == "exported", payload["reasons"]
    assert payload["files"], "有渲染器时必须真的落盘"
    entry = payload["files"]["job/神速.png"]
    assert entry["width"] == 20 and entry["height"] == 18
    assert entry["sha256"] and os.path.exists(os.path.join(out, "job", "神速.png"))
    assert entry["source_url"].startswith("https://aoqi.100bt.com/play/interact/petattribute_res~")
    # 幂等：重跑不重写（mtime 不变）
    before = os.path.getmtime(os.path.join(out, "job", "神速.png"))
    native.export(out, cache_dir=cached_swf, renderer_cmd=fake_renderer(tmp_path),
                  log=lambda *a: None)
    assert os.path.getmtime(os.path.join(out, "job", "神速.png")) == before


def test_renderer_garbage_marks_partial_and_writes_nothing(tmp_path, cached_swf, monkeypatch):
    monkeypatch.setattr(native.peticon, "load_versiondata",
                        lambda cache_dir: ({"interact/petattribute_res": "2025053032506867"}, ""))
    out = str(tmp_path / "out")
    payload = native.export(out, cache_dir=cached_swf,
                            renderer_cmd=fake_renderer(tmp_path, mode="garbage"),
                            log=lambda *a: None)
    assert payload["status"] == "partial"
    assert payload["files"] == {}, "渲染器产物不是 PNG 时绝不能入库"
    assert payload["missing"] and any("不是 PNG" in note for note in payload["reasons"])
    assert not os.path.exists(os.path.join(out, "job"))


def test_missing_symbol_reports_chinese_error(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    (cache / "interact").mkdir(parents=True)
    (cache / "interact" / "petattribute_res~1.swf").write_bytes(
        make_swf([(2, shape_payload(1))]))
    monkeypatch.setattr(native.peticon, "load_versiondata",
                        lambda cache_dir: ({"interact/petattribute_res": "1"}, ""))
    with pytest.raises(native.FlashNativeError) as info:
        native.export(str(tmp_path / "out"), cache_dir=str(cache), log=lambda *a: None)
    assert "没有类" in str(info.value)

# ------------------------------------------------------------------ 便携 FFDec 路径


def test_trim_transparent_crops_padding():
    """四周透明边要被裁掉（图标本体不动，不放大不重绘）。"""
    width, height = 12, 10
    rgba = bytearray()
    for y in range(height):
        for x in range(width):
            inside = 3 <= x <= 6 and 2 <= y <= 5
            rgba += bytes((200, 30, 30, 255)) if inside else bytes((0, 0, 0, 0))
    data = __import__("tools.swf_shape_svg", fromlist=["x"]).encode_png(width, height, bytes(rgba))
    trimmed = native.trim_transparent(data, padding=0)
    w, h, out = native._decode_png_rgba(trimmed)
    assert (w, h) == (4, 4), "裁完应正好是图标本体 4×4"
    assert out[:4] == bytes((200, 30, 30, 255))


def test_trim_transparent_rejects_blank():
    blank = __import__("tools.swf_shape_svg", fromlist=["x"]).encode_png(
        4, 4, b"\x00" * 64)
    with pytest.raises(native.FlashNativeError) as info:
        native.trim_transparent(blank)
    assert "全透明" in str(info.value)


def test_collect_ffdec_frames_maps_sprite_folders(tmp_path):
    """FFDec 的 DefineSprite_<id>_<类名>/<帧号>.png 要能映射回计划。"""
    export = tmp_path / "export"
    (export / "DefineSprite_279_mmo.interacthelper.jobtype_res1").mkdir(parents=True)
    (export / "DefineSprite_62_mmo.interacthelper.racetype_res").mkdir(parents=True)
    (export / "DefineSprite_279_mmo.interacthelper.jobtype_res1" / "21.png").write_bytes(png_bytes())
    (export / "DefineSprite_62_mmo.interacthelper.racetype_res" / "22.png").write_bytes(png_bytes())
    plan = [{"rel": "job/神速.png", "sprite_id": 279, "frame": 21},
            {"rel": "attr/神水.png", "sprite_id": 62, "frame": 22},
            {"rel": "job/神攻.png", "sprite_id": 279, "frame": 22}]
    found = native.collect_ffdec_frames(str(export), plan)
    assert set(found) == {"job/神速.png", "attr/神水.png"}


def test_export_with_fake_ffdec_writes_trimmed_pngs(tmp_path, cached_swf, monkeypatch):
    """假 FFDec：造出带透明边的帧 → 导出后应被裁紧、记账来源与 SHA。"""
    monkeypatch.setattr(native.peticon, "load_versiondata",
                        lambda cache_dir: ({"interact/petattribute_res": "2025053032506867"}, ""))
    padded = png_bytes(width=30, height=30)   # 全不透明，裁剪无变化，但流程要通
    export_dir = tmp_path / "ffdec-out"
    (export_dir / "DefineSprite_279_mmo.interacthelper.jobtype_res1").mkdir(parents=True)
    (export_dir / "DefineSprite_62_mmo.interacthelper.racetype_res").mkdir(parents=True)
    for frame in (1, 2, 3):
        (export_dir / "DefineSprite_279_mmo.interacthelper.jobtype_res1" / ("%d.png" % frame)).write_bytes(padded)
    out = str(tmp_path / "out")
    monkeypatch.setattr(native, "run_ffdec", lambda ffdec_dir, swf_path, log=print: str(export_dir))
    payload = native.export(out, cache_dir=cached_swf, ffdec_dir=str(tmp_path / "ffdec"),
                            log=lambda *a: None)
    assert payload["status"] == "partial"        # 属性帧没产物 → partial，不假装成功
    assert "job/神速.png" in payload["files"]
    entry = payload["files"]["job/神速.png"]
    assert entry["width"] == 30 and entry["height"] == 30
    assert entry["source_url"].startswith("https://aoqi.100bt.com/play/interact/petattribute_res~")
    assert payload["renderer"]["version"] == native.FFDEC_VERSION
    assert payload["renderer"]["zip_sha256"] == native.FFDEC_ZIP_SHA256
    assert any("渲染器没有产出" in note for note in payload["reasons"])


# ------------------------------------------------------------------ 官方帧来源（t14/t15：279 纯徽章）


def test_job_frames_come_from_pure_badge_sprite(tmp_path, cached_swf, monkeypatch):
    """职业帧必须取 jobtype_res1（字符 279 纯徽章），不能沿用烘焙了占位徽章的 jobtype_res（281）。

    t14 证据：同一份 petattribute_res 里 281/279 的 30 个帧标签完全相同，但 281 每帧把「占位小徽章」
    烘焙进美术（超级英雄多一枚金色小天平=神平衡），与主人官方布阵截图不一致。
    """
    monkeypatch.setattr(native.peticon, "load_versiondata",
                        lambda cache_dir: ({"interact/petattribute_res": "2025053032506867"}, ""))
    assert native.SYMBOLS["job"] == "mmo.interacthelper.jobtype_res1"
    assert native.SYMBOLS["attr"] == "mmo.interacthelper.racetype_res"
    note = native.SOURCE_NOTE["job"]
    assert "279" in note and "281" in note and ("占位" in note or "小徽章" in note)

    payload = native.export(str(tmp_path / "out"), cache_dir=cached_swf, log=lambda *a: None)
    assert payload["source"]["sprite_ids"] == {"job": 279, "attr": 62}
    job = [p for p in payload["plan"] if p["kind"] == "job"][0]
    assert job["sprite_id"] == 279 and job["symbol"] == "mmo.interacthelper.jobtype_res1"


def test_shipped_manifest_job_icons_are_from_279():
    """已入库的 30 张 job PNG 必须全部记着 sprite_id=279 + 来源注记（可审计，防止又换回 281）。"""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    manifest_path = os.path.join(root, "web", "assets", "official", "manifest.json")
    if not os.path.exists(manifest_path):
        pytest.skip("没有已入库的资源清单（web/assets/official/manifest.json）")
    manifest = json.load(open(manifest_path, encoding="utf-8"))
    files = manifest["flash_native"]["files"]
    jobs = {rel: entry for rel, entry in files.items() if rel.startswith("job/")}
    assert len(jobs) == 30, "官方职业帧共 30 个（23 单职 + 7 双职）"
    assert {entry["sprite_id"] for entry in jobs.values()} == {279}
    assert {entry["symbol"] for entry in jobs.values()} == {"mmo.interacthelper.jobtype_res1"}
    assert all("279" in entry["source_note"] for entry in jobs.values())
    # 帧标签与帧号必须还是官方那套（换源只换像素，不动映射）
    assert jobs["job/元素师.png"]["frame"] == 19 and jobs["job/元素师.png"]["frame_label"] == "j元素师"
    assert jobs["job/通灵师.png"]["frame"] == 28
    assert jobs["job/超级英雄.png"]["frame"] == 29
    assert jobs["job/神平衡.png"]["frame"] == 23
    assert jobs["job/超级英雄_元素师.png"]["frame"] == 42
    # 279 与 281 的帧 48 帧标签语序不同（279 是「幻元师_通灵师」）：换源后文件名跟着 279 走，
    # 前端按**帧号**取图，所以不影响映射；这里把差异钉住，避免有人以为文件名变了就是映射变了。
    assert jobs["job/幻元师_通灵师.png"]["frame"] == 48
    assert jobs["job/幻元师_通灵师.png"]["frame_label"] == "j幻元师_通灵师"
    # 属性图标仍取 racetype_res（字符 62），帧号 = attributes 编号
    attrs = {rel: entry for rel, entry in files.items() if rel.startswith("attr/")}
    assert len(attrs) == 8 and {entry["sprite_id"] for entry in attrs.values()} == {62}
    assert attrs["attr/神无极.png"]["frame"] == 27

