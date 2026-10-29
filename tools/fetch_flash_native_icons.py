"""导出 Flash 原生职业 / 属性图标（纯标准库，Python 3.8）。

来源（t11 已证实的加载链，不靠文件名猜）：
    interact/petattribute_res~<版本>.swf
      ├─ mmo.interacthelper.jobtype_res   （SymbolClass → Sprite，48 帧，帧标签 j<职业名>）
      └─ mmo.interacthelper.racetype_res   （SymbolClass → Sprite，28 帧，帧号 = attributes 编号）

图标是**渐变填充的矢量**（DefineShape3/4）。本仓库自带的解码器画不出来（见
`docs/research/2026-10-28-Flash原生职业属性图标定位.md` §5），所以本工具分两种模式：

1. **有渲染器**：
   - `--ffdec <便携版目录>`（推荐）：调用 `java -jar <目录>/ffdec.jar -export sprite <临时目录> <swf>`
     **一次性导出整份 SWF 的全部 Sprite 帧**，再按 `DefineSprite_<id>_<类名>/<帧号>.png` 映射回计划，
     透明底用「裁掉四周透明边」的方式收成紧凑图（不重绘、不放大）。
   - `--renderer-cmd "<命令模板>"`：逐帧自定义命令，模板里可用 `{swf}` `{outdir}` `{symbol}`
     `{frame}` `{out}`。
   两条路都只认**真实 PNG**（校验魔数、尺寸、SHA-256），失败就记 `failed`/`partial` 并保留原因，
   绝不写占位图、绝不用截图裁图或 H5 图冒充。
2. **没有渲染器**（默认）：只产出**计划**——每帧的来源 URL / 类名 / 帧号 / 帧标签 / 期望尺寸 /
   期望输出名，写进 `flash_native_icons.json` 与 manifest 的 `flash_native` 段，
   `status="blocked"`、中文说明「等主人批准矢量渲染器」。**一张图都不写**。

用法：
    python tools/fetch_flash_native_icons.py --out web/assets/official
    python tools/fetch_flash_native_icons.py --out web/assets/official --renderer-cmd "ffdec -export ..."
    python tools/fetch_flash_native_icons.py --out web/assets/official --dry-run
"""
import argparse
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import zlib

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TOOLS = os.path.join(_ROOT, "tools")
for _path in (_ROOT, _TOOLS):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import fetch_official_ui as ui                       # noqa: E402
import fetch_peticon as peticon                      # noqa: E402
import swf_shape_svg as svg                          # noqa: E402

SCHEMA = "aoqi/flash-native-icons/1"
RESOURCE = "interact/petattribute_res"

# 读出的 SymbolClass → sprite id（帧标签 / 帧号见 §3、§4）。
# t14 实证：同一份 petattribute_res 里有两套职业帧，**30 个帧标签完全相同**：
#   281 = mmo.interacthelper.jobtype_res  —— 客户端代码按这个名字加载；每帧美术把「占位小徽章」
#         烘焙在右下角（超级英雄帧里多一枚金色小天平=神平衡、元素师多一枚青色环、神盾多一枚紫方块）
#   279 = mmo.interacthelper.jobtype_res1 —— 纯徽章，没有那枚占位小徽章
# 主人官方截图里布阵格的主徽章是干净的（7605 的超级英雄右下角没有小天平），所以 job 帧取 279；
# 帧号、帧标签、映射与前端数量顺序都不变，只换像素来源。依据：
# docs/research/2026-10-29-官方布阵职业显示规则.md §2、§3、§5。
SYMBOLS = {
    "job": "mmo.interacthelper.jobtype_res1",
    "attr": "mmo.interacthelper.racetype_res",
}

# 写进 manifest 的来源注记（可审计：一眼看出这批 PNG 是哪个字符、为什么换源）
SOURCE_NOTE = {
    "job": "取自 mmo.interacthelper.jobtype_res1（字符 279，纯徽章）。同名的 jobtype_res（字符 281）"
           "每帧烘焙了占位小徽章，与官方布阵截图不一致，见 docs/research/2026-10-29-官方布阵职业显示规则.md",
    "attr": "取自 mmo.interacthelper.racetype_res（字符 62），帧号 = 官方 attributes 编号",
}

# attributes 21–28 = 灵初/神运实际使用的 8 种神属性（aoqi_sim/jobs.py::ELEMENT_NAMES）
ATTRIBUTE_NAMES = {21: "神草", 22: "神水", 23: "神火", 24: "神暗",
                   25: "神光", 26: "神灵", 27: "神无极", 28: "神幻"}

# 便携渲染器（主人 2026-10-28 批准）：JPEXS Free Flash Decompiler 便携版，只放 tmp/ffdec/，
# 用本机已有 Java 跑，不安装、不改 PATH。这些是官方 Release 的坐标，导出时记进计划文件。
FFDEC_HOME = "https://github.com/jindrapetrik/jpexs-decompiler"
FFDEC_VERSION = "26.4.0"
FFDEC_ZIP = "ffdec_26.4.0.zip"
FFDEC_ZIP_SHA256 = "56ce960aeafc7caf034e2052ba49f878a883f7c7ca690da6eeffca9587b5e4b9"
FFDEC_ZIP_URL = ("https://github.com/jindrapetrik/jpexs-decompiler/releases/download/"
                 "version26.4.0/ffdec_26.4.0.zip")

TAG_FRAME_LABEL = 43
TAG_SHOW_FRAME = 1
TAG_END = 0


class FlashNativeError(Exception):
    """导出失败；消息一律中文，带具体帧与原因。"""


def sprite_dir(payload):
    """解析 DefineSprite 的显示列表，返回 {帧号: [标签名]}（只关心 FrameLabel）。"""
    pos = 4                                  # spriteId(2) + frameCount(2)
    frame = 1
    labels = {}
    while pos + 2 <= len(payload):
        code_len = struct.unpack_from("<H", payload, pos)[0]
        code = code_len >> 6
        length = code_len & 0x3F
        pos += 2
        if length == 0x3F:
            if pos + 4 > len(payload):
                break
            length = struct.unpack_from("<I", payload, pos)[0]
            pos += 4
        body = payload[pos:pos + length]
        pos += length
        if code == TAG_END:
            break
        if code == TAG_SHOW_FRAME:
            frame += 1
        elif code == TAG_FRAME_LABEL and body:
            end = body.find(b"\x00")
            labels[frame] = body[:end].decode("utf-8", "replace")
    return labels


def symbol_ids(data):
    """SymbolClass → {类名: 标签 id}。"""
    out = {}
    for code, payload in svg.iter_tags(data):
        if code != 76:
            continue
        count = struct.unpack_from("<H", payload, 0)[0]
        pos = 2
        for _ in range(count):
            tag_id = struct.unpack_from("<H", payload, pos)[0]
            pos += 2
            end = payload.index(b"\x00", pos)
            out[payload[pos:end].decode("utf-8", "replace")] = tag_id
            pos = end + 1
    return out


def frame_size(payload):
    """从 DefineSprite 第一帧里取子形状的 ShapeBounds，换算成 px（1 px = 20 twips）。"""
    pos = 4
    first = []
    frame = 1
    while pos + 2 <= len(payload):
        code_len = struct.unpack_from("<H", payload, pos)[0]
        code = code_len >> 6
        length = code_len & 0x3F
        pos += 2
        if length == 0x3F:
            if pos + 4 > len(payload):
                break
            length = struct.unpack_from("<I", payload, pos)[0]
            pos += 4
        body = payload[pos:pos + length]
        pos += length
        if code == TAG_END or frame > 1:
            break
        if code == TAG_SHOW_FRAME:
            frame += 1
        elif code in (26, 70) and len(body) >= 3:
            flags = body[0]
            offset = 3                        # Depth(2) 之后
            if flags & 0x02:                  # HasCharacter
                offset += 2
            if flags & 0x04:                  # HasMatrix：读 RECT 太麻烦，跳过
                pass
            elif offset <= len(body):
                char_id = struct.unpack_from("<H", body, offset - 2)[0] if flags & 0x02 else None
                if char_id:
                    first.append(char_id)
    return first


def collect_plan(data):
    """生成计划：每一帧一条（职业先按帧标签命名，属性按帧号 + 神属性名命名）。"""
    ids = symbol_ids(data)
    sprites = {}
    for code, payload in svg.iter_tags(data):
        if code == 39:
            sprites[struct.unpack_from("<H", payload, 0)[0]] = payload
    plan = []
    for kind, class_name in SYMBOLS.items():
        sprite_id = ids.get(class_name)
        if sprite_id is None:
            raise FlashNativeError("官方资源里没有类 %s（可能是版本变了）" % class_name)
        payload = sprites.get(sprite_id)
        if payload is None:
            raise FlashNativeError("类 %s 指向的 Sprite %d 不存在" % (class_name, sprite_id))
        frames = struct.unpack_from("<H", payload, 2)[0]
        labels = sprite_dir(payload)
        for frame in range(1, frames + 1):
            label = labels.get(frame, "")
            if kind == "job":
                if not label.startswith("j"):
                    continue                  # 没标签的帧是空帧/复用帧，不导出
                name = label[1:]
                rel = "job/%s.png" % ui.safe_name(name)
                title = name
            else:
                attribute_id = frame
                name = ATTRIBUTE_NAMES.get(attribute_id, "属性_%d" % attribute_id)
                if attribute_id not in ATTRIBUTE_NAMES:
                    continue                  # 只导灵初/神运实际使用的 21–28
                rel = "attr/%s.png" % ui.safe_name(name)
                title = name
            plan.append({"kind": kind, "symbol": class_name, "sprite_id": sprite_id,
                         "frame": frame, "frame_label": label, "name": title,
                         "rel": rel, "attribute_id": frame if kind == "attr" else None})
    return plan


def _decode_png_rgba(data):
    """解 PNG（8 位 RGB/RGBA，过滤 0–4）→ (宽, 高, RGBA 字节)。够用于 FFDec 产物。"""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise FlashNativeError("不是 PNG：魔数 %s" % data[:8].hex())
    pos = 8
    width = height = depth = color = None
    idat = b""
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        payload = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, height, depth, color = struct.unpack(">IIBB", payload[:10])
        elif kind == b"IDAT":
            idat += payload
        elif kind == b"IEND":
            break
    if depth != 8 or color not in (2, 6):
        raise FlashNativeError("PNG 格式未支持：位深 %s、颜色类型 %s" % (depth, color))
    channels = 4 if color == 6 else 3
    raw = zlib.decompress(idat)
    stride = width * channels
    rows = []
    prev = bytearray(stride)
    offset = 0
    for _ in range(height):
        ftype = raw[offset]
        offset += 1
        line = bytearray(raw[offset:offset + stride])
        offset += stride
        if ftype == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else (b if pb <= pc else c))) & 0xFF
        rows.append(bytes(line))
        prev = line
    rgba = bytearray()
    for row in rows:
        if channels == 4:
            rgba += row
        else:
            for i in range(0, len(row), 3):
                rgba += row[i:i + 3] + b"\xff"
    return width, height, bytes(rgba)


def trim_transparent(data, padding=0):
    """裁掉四周透明像素，返回新的 PNG 字节；没有透明信息就原样返回。"""
    width, height, rgba = _decode_png_rgba(data)
    xmin, ymin, xmax, ymax = width, height, -1, -1
    for y in range(height):
        base = y * width * 4
        for x in range(width):
            if rgba[base + x * 4 + 3]:
                if x < xmin:
                    xmin = x
                if x > xmax:
                    xmax = x
                if y < ymin:
                    ymin = y
                if y > ymax:
                    ymax = y
    if xmax < 0:
        raise FlashNativeError("PNG 全透明，不能当图标")
    x0 = max(0, xmin - padding)
    y0 = max(0, ymin - padding)
    x1 = min(width - 1, xmax + padding)
    y1 = min(height - 1, ymax + padding)
    crop_w = x1 - x0 + 1
    crop_h = y1 - y0 + 1
    if (crop_w, crop_h) == (width, height):
        return data
    out = bytearray()
    for y in range(y0, y1 + 1):
        base = (y * width + x0) * 4
        out += rgba[base:base + crop_w * 4]
    return svg.encode_png(crop_w, crop_h, bytes(out))


def run_ffdec(ffdec_dir, swf_path, log=print):
    """跑便携版 FFDec：一次性导出全部 Sprite 帧到一个临时目录，返回 (目录, 版本说明)。"""
    jar = os.path.join(ffdec_dir, "ffdec.jar")
    if not os.path.exists(jar):
        raise FlashNativeError("便携渲染器目录里没有 ffdec.jar：%s" % ffdec_dir)
    out_dir = tempfile.mkdtemp(prefix="ffdec-export-")
    tmp_dir = os.path.join(ffdec_dir, "jtmp")
    os.makedirs(tmp_dir, exist_ok=True)
    command = ['java', '-Djava.io.tmpdir=' + tmp_dir, '-jar', jar,
               '-export', 'sprite', out_dir, swf_path]
    log("渲染：%s" % " ".join(command[:4]) + " … -export sprite <临时目录> <swf>")
    try:
        done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=900)
    except Exception as exc:                       # noqa: BLE001
        raise FlashNativeError("FFDec 执行失败：%s" % exc)
    if done.returncode != 0:
        tail = done.stdout.decode("utf-8", "replace")[-400:]
        raise FlashNativeError("FFDec 退出码 %s：%s" % (done.returncode, tail))
    return out_dir


def collect_ffdec_frames(export_dir, plan):
    """把 FFDec 的 `DefineSprite_<id>_<类名>/<帧号>.png` 映射回计划里的 rel。"""
    found = {}
    for item in plan:
        candidates = [name for name in os.listdir(export_dir)
                      if name.startswith("DefineSprite_%d" % item["sprite_id"])]
        if not candidates:
            continue
        folder = os.path.join(export_dir, candidates[0])
        path = os.path.join(folder, "%d.png" % item["frame"])
        if os.path.exists(path):
            found[item["rel"]] = path
    return found


def ensure_cache(cache_dir, refresh=False, log=print):
    """缓存里没有 interact/petattribute_res 就按官方清单下载一次（Flash CDN，串行）。"""
    manifest, _ = peticon.load_versiondata(cache_dir)
    version = manifest.get(RESOURCE)
    if not version:
        raise FlashNativeError("官方清单里没有 %s" % RESOURCE)
    url = ui.BASE + RESOURCE + "~" + version + ".swf"
    dest = os.path.join(cache_dir, *RESOURCE.split("/")) + "~" + version + ".swf"
    if os.path.exists(dest) and not refresh:
        return dest, url, version
    log("下载 %s" % url)
    raw = ui.http_fetch(url)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as stream:
        stream.write(raw)
    return dest, url, version


def _run_renderer(template, swf_path, symbol, frame, out_path, outdir):
    """执行一条渲染命令，返回 (ok, 说明)。只认真实 PNG。"""
    command = template.format(swf=swf_path, symbol=symbol, frame=frame,
                              out=out_path, outdir=outdir)
    try:
        done = subprocess.run(command, shell=True, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=180)
    except Exception as exc:                       # noqa: BLE001 - 渲染器可能根本不存在
        return False, "渲染命令执行失败：%s" % exc
    if not os.path.exists(out_path):
        return False, "渲染命令没有产出 %s（退出码 %s）：%s" % (
            os.path.basename(out_path), done.returncode,
            done.stdout.decode("utf-8", "replace")[-200:])
    raw = open(out_path, "rb").read()
    if ui.detect_format(raw) != "png":
        return False, "渲染产物不是 PNG（魔数 %s）" % raw[:8].hex()
    return True, ""


def export(out_dir, cache_dir="cache/play", refresh=False, renderer_cmd=None,
           ffdec_dir=None, padding=1, dry_run=False, limit=None, log=print):
    """主流程：读 SWF → 生成计划 →（有渲染器时）逐帧导出 → 写 flash_native_icons.json。"""
    swf_path, url, version = ensure_cache(cache_dir, refresh=refresh, log=log)
    data = open(swf_path, "rb").read()
    plan = collect_plan(data)
    if limit:
        plan = plan[:limit]
    log("计划 %d 帧（职业 %d、属性 %d）来自 %s"
        % (len(plan), len([p for p in plan if p["kind"] == "job"]),
           len([p for p in plan if p["kind"] == "attr"]), url))

    files = {}
    reasons = []
    status = "blocked"
    renderer_info = None
    if ffdec_dir and not dry_run:
        export_dir = run_ffdec(ffdec_dir, swf_path, log=log)
        renderer_info = {"kind": "ffdec-portable", "home": FFDEC_HOME, "version": FFDEC_VERSION,
                         "zip": FFDEC_ZIP, "zip_url": FFDEC_ZIP_URL,
                         "zip_sha256": FFDEC_ZIP_SHA256, "install": "无（便携版，只放 tmp/ffdec/）"}
        status = "exported"
        found = collect_ffdec_frames(export_dir, plan)
        for item in plan:
            path = found.get(item["rel"])
            if not path:
                status = "partial"
                reasons.append("帧 %d（%s）渲染器没有产出" % (item["frame"], item["name"]))
                continue
            raw = open(path, "rb").read()
            try:
                raw = trim_transparent(raw, padding=padding)
            except FlashNativeError as exc:
                status = "partial"
                reasons.append("帧 %d（%s）透明裁剪失败：%s" % (item["frame"], item["name"], exc))
                continue
            size = ui.png_size(raw)
            if not size or size[0] < 8 or size[1] < 8:
                status = "partial"
                reasons.append("帧 %d（%s）尺寸可疑：%s" % (item["frame"], item["name"], size))
                continue
            dest = os.path.join(out_dir, *item["rel"].split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            ui.write_if_changed(dest, raw)
            files[item["rel"]] = {"kind": item["kind"], "name": item["name"],
                                  "frame": item["frame"], "frame_label": item["frame_label"],
                                  "symbol": item["symbol"], "sprite_id": item["sprite_id"],
                                  "source_url": url, "sha256": ui.sha256_of(raw),
                                  "bytes": len(raw), "width": size[0], "height": size[1],
                                  "source_note": SOURCE_NOTE[item["kind"]],
                                  "export": "ffdec 帧导出 + 透明裁剪（padding=%d）" % padding}
            log("  导出 %-26s 帧 %2d（%s）%d×%d" % (item["rel"], item["frame"], item["name"],
                                                  size[0], size[1]))
    elif not renderer_cmd:
        reasons.append("没有矢量渲染器：本工具只能产出计划。Flash 原生图标是渐变填充的矢量 "
                       "DefineShape3/4，本仓库解码器画不出来（t8/t11 已证伪多轮）。"
                       "请主人批准安装 FFDec 或用其它成熟渲染器后加 --renderer-cmd 重跑。")
    elif dry_run:
        status = "dry-run"
    else:
        status = "exported"
        tmp_dir = tempfile.mkdtemp(prefix="flash-native-")
        for item in plan:
            out_path = os.path.join(tmp_dir, "%s_%s_%d.png" % (item["kind"], item["symbol"].rsplit(".", 1)[-1], item["frame"]))
            ok, note = _run_renderer(renderer_cmd, swf_path, item["symbol"], item["frame"],
                                     out_path, tmp_dir)
            if not ok:
                status = "partial"
                reasons.append("帧 %d（%s）导出失败：%s" % (item["frame"], item["name"], note))
                continue
            raw = open(out_path, "rb").read()
            size = ui.png_size(raw)
            if not size or size[0] < 8 or size[1] < 8:
                status = "partial"
                reasons.append("帧 %d（%s）产出的 PNG 尺寸可疑：%s" % (item["frame"], item["name"], size))
                continue
            dest = os.path.join(out_dir, *item["rel"].split("/"))
            ui.write_if_changed(dest, raw)
            files[item["rel"]] = {"kind": item["kind"], "name": item["name"],
                                  "frame": item["frame"], "frame_label": item["frame_label"],
                                  "symbol": item["symbol"], "sprite_id": item["sprite_id"],
                                  "source_url": url, "sha256": ui.sha256_of(raw),
                                  "bytes": len(raw), "width": size[0], "height": size[1],
                                  "source_note": SOURCE_NOTE[item["kind"]]}
            log("  导出 %-24s 帧 %2d（%s）%d×%d" % (item["rel"], item["frame"], item["name"], size[0], size[1]))

    sprite_ids = {}
    for item in plan:
        sprite_ids.setdefault(item["kind"], item["sprite_id"])
    payload = {
        "schema": SCHEMA,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": {"resource": RESOURCE, "version": version, "url": url,
                   "sha256": ui.sha256_of(data), "bytes": len(data),
                   "symbols": SYMBOLS, "sprite_ids": sprite_ids,
                   "notes": dict(SOURCE_NOTE)},
        "status": status,
        "renderer": renderer_info or ({"kind": "custom-cmd", "command": renderer_cmd}
                                      if renderer_cmd else None),
        "plan": plan,
        "files": dict(sorted(files.items())),
        "reasons": reasons,
        "missing": [{"rel": item["rel"], "frame": item["frame"], "name": item["name"],
                     "reason": "等渲染器（见 reasons）"} for item in plan
                    if item["rel"] not in files],
    }
    plan_path = os.path.join(out_dir, "flash_native_icons.json")
    ui.write_if_changed(plan_path, json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8"))
    log("计划写入 %s（status=%s，产物 %d 个）" % (plan_path, status, len(files)))
    return payload


def merge_into_manifest(out_dir, payload):
    """把 flash_native 段合并进 manifest.json（保留 files/maps/peticon 等既有段落）。"""
    path = os.path.join(out_dir, "manifest.json")
    manifest = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as stream:
            manifest = json.load(stream)
    manifest["flash_native"] = {
        "schema": payload["schema"],
        "status": payload["status"],
        "source": payload["source"],
        "renderer": payload["renderer"],
        "plan_count": len(payload["plan"]),
        "exported": len(payload["files"]),
        "files": payload["files"],
        "reasons": payload["reasons"],
        "missing": payload["missing"],
    }
    ui.write_if_changed(path, json.dumps(manifest, ensure_ascii=False, indent=1,
                                         sort_keys=True).encode("utf-8"))
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description="导出 Flash 原生职业/属性图标（无渲染器时只出计划）")
    parser.add_argument("--out", required=True, help="输出目录（通常 web/assets/official）")
    parser.add_argument("--cache", default="cache/play", help="官方 SWF 缓存目录")
    parser.add_argument("--refresh", action="store_true", help="忽略缓存，重新下载")
    parser.add_argument("--renderer-cmd", default=None,
                        help="逐帧渲染命令模板，可用 {swf} {symbol} {frame} {out} {outdir}")
    parser.add_argument("--ffdec", dest="ffdec_dir", default=None,
                        help="便携版 FFDec 目录（含 ffdec.jar），一次性导出全部 Sprite 帧")
    parser.add_argument("--padding", type=int, default=1,
                        help="透明裁剪后四周留白像素（默认 1）")
    parser.add_argument("--dry-run", action="store_true", help="只生成计划，不调用渲染器")
    parser.add_argument("--limit", type=int, default=None, help="只处理前 N 帧（调试用）")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    log = (lambda *a, **k: None) if args.quiet else print
    try:
        payload = export(args.out, cache_dir=args.cache, refresh=args.refresh,
                         renderer_cmd=args.renderer_cmd, ffdec_dir=args.ffdec_dir,
                         padding=args.padding, dry_run=args.dry_run,
                         limit=args.limit, log=log)
    except (FlashNativeError, ui.AssetError, peticon.PetIconError) as exc:
        print("失败：%s" % exc, file=sys.stderr)
        return 1
    merge_into_manifest(args.out, payload)
    if payload["status"] == "blocked":
        print("阻塞：Flash 原生图标需要矢量渲染器（本仓库解码器画不出来）。已产出计划 %d 帧；"
              "等主人批准渲染器后加 --renderer-cmd 重跑。" % len(payload["plan"]))
    elif payload["status"] == "partial":
        print("部分完成：%d 帧里有 %d 帧失败，原因见 flash_native_icons.json"
              % (len(payload["plan"]), len(payload["missing"])))
    else:
        print("完成：导出 %d 帧 → %s" % (len(payload["files"]), args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
