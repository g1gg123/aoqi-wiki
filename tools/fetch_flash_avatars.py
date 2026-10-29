"""导出灵初 / 神运两代精灵的**真实透明头像**（Flash peticon 的 FORMATION/FANG 符号 Sprite → PNG）。

与 `tools/fetch_peticon.py`（立绘海报）的区别（t1 已用 FFDec 反编译 + 真实导图验证，见
`docs/research/2026-10-28-Flash真实头像导出验证.md`）：

| 产物 | 符号 | 用途 | 形态 |
|---|---|---|---|
| 头像 `kind=icon` | `_A`（`PetIconType.FANG`，客户端请求的 `FORMATION`=`_B` 缺失时的兜底） | 布阵格、精灵库、列表 | 透明 PNG，内容恒 ≈60×60 |
| 立绘 `kind=poster` | `_L`（`PetIconType.LARGE`） | 图鉴/海报位 | JPG/无透明，**不是头像** |

关键事实（都来自反编译原文，不靠文件名猜）：

- `PetIconContainer.getClassName`：`FIGHT→_F`、`LARGE→_L`、`SMALL→_S`、`FANG→_A`、
  `FORMATION→_B`、`NO_POSTER→_N`、`RECTANGLE→_R`；
- `getDefaultClassName`：`FORMATION/FIGHT/SMALL/FANG/RECTANGLE` 找不到时兜底到 `FANG`(`_A`)；
- 头像符号只出现在 `peticon/split/tinypeticon<id>`（`PetIconTinyConfig.isTinyIconAvailible`），
  `_L` 永远走主库 `peticon/peticon<id>`；
- 头像 Sprite 是**纯矢量**，本仓库自写解码器画不出来，必须用便携 FFDec 光栅化（不安装、不改 PATH）。

2026-10-29 起「资源 id」不再等于 raceId：按官方 `PetIconContainer.calcAvailableFaceId` +
`calcChangePetSkinFaceId` 三段算（见 `tools/avatar_face_map.py` 与
`docs/research/2026-10-29-本体皮肤faceId与新品顺序.md`）。清单 `versiondata` 缺席时用客户端
`VersManager.DEFAULT_VERSION="2000"` 拼 URL（官方 CDN 忽略版本号），并用 HEAD 探测确认资源存在——
不再把「清单里没有」当成「官方没有资源」。

用法：

```bash
python tools/fetch_flash_avatars.py --ffdec tmp/ffdec --out web/assets/official
python tools/fetch_flash_avatars.py --out web/assets/official --dry-run      # 只出计划
python tools/fetch_flash_avatars.py --ffdec tmp/ffdec --out web/assets/official --only 7532,7605
python tools/fetch_flash_avatars.py --out web/assets/official --no-probe      # 只认清单（离线）
python tools/fetch_flash_avatars.py --out web/assets/official --report-only   # 只报映射与覆盖
```

没有 `--ffdec` 时只产出计划并标 `blocked`，**一张图都不写**（与 `fetch_flash_native_icons.py` 同一口径）。
"""
import argparse
import csv
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TOOLS = os.path.join(_ROOT, "tools")
for _path in (_ROOT, _TOOLS):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import avatar_face_map as face_map                # noqa: E402  （官方 faceId 三段算法）
import fetch_flash_native_icons as native         # noqa: E402  （复用它的 PNG 解码 + 裁切 + FFDec 常量）
import fetch_official_ui as ui                    # noqa: E402
import fetch_peticon as peticon                   # noqa: E402
import swf_shape_svg as svg                       # noqa: E402

SCHEMA = "aoqi/flash-avatars/1"
AVATAR_SUBDIR = "peticon"

# 客户端请求的头像类型是 FORMATION（`_B`），`_B` 不存在时 `getDefaultClassName` 兜底到 FANG（`_A`）。
# 所以「要哪个符号」按客户端自己的顺序来，绝不按文件名猜。
SYMBOL_CHAIN = ("B", "A")
SYMBOL_TYPES = {"A": "FANG", "B": "FORMATION", "F": "FIGHT", "L": "LARGE",
                "R": "RECTANGLE", "S": "SMALL", "N": "NO_POSTER"}

# 头像内容的期望尺寸（t1 实测：_A 恒 ≈60×60，_R 恒 ≈114×164）。只用于告警，不阻断。
EXPECTED_SIZE = {"A": (60, 60), "B": (60, 60), "R": (114, 164)}
#: 默认渲染倍数：60×60 的设计框 → 240×240 的清晰 PNG（主人反馈 60px 放大后糊）
RENDER_SCALE = 4
#: `blockiness >= 这个值` 就怀疑是「位图放大」而不是「矢量重渲染」
BLOCKINESS_SUSPECT = 0.85
SIZE_TOLERANCE = 6

# 便携渲染器（主人 2026-10-28 批准）：沿用 fetch_flash_native_icons 里登记的同一份官方 Release。
FFDEC_HOME = native.FFDEC_HOME
FFDEC_VERSION = native.FFDEC_VERSION
FFDEC_ZIP = native.FFDEC_ZIP
FFDEC_ZIP_URL = native.FFDEC_ZIP_URL
FFDEC_ZIP_SHA256 = native.FFDEC_ZIP_SHA256

FFDEC_TIMEOUT = 180
MIN_VISIBLE_RATIO = 0.002       # 可见像素（alpha>0）至少占 0.2%：只挡空帧/占位帧
MIN_CANVAS_TRANSPARENT = 0.10   # 低于这个就别指望有透明留白：标「自带实底」，不拒绝

#: 客户端在 `versiondata` 里查不到资源版本时用的兜底版本（`VersManager.DEFAULT_VERSION`）
DEFAULT_VERSION = face_map.DEFAULT_VERSION

#: 探测限速（HEAD 之间停一下，别把 CDN 打疼）
PROBE_DELAY = 0.02


class AvatarError(Exception):
    """头像导出失败；消息一律中文，带具体资源与原因。"""


# ------------------------------------------------------------------ 符号与路径规则


def suffix_of(class_name):
    """`mmo.pet.peticon6855_A` → `A`；不是「单个大写字母后缀」的类名一律返回空串。

    （老资源里还有 `peticon5815_Action*0`、`peticon5480_fla.炎帝进化235_5` 这类命名，不能当头像符号。）
    """
    text = class_name or ""
    if not text.startswith("mmo.pet.peticon"):
        return ""
    head, _, tail = text.rpartition("_")
    if not head or len(tail) != 1 or not tail.isupper():
        return ""
    return tail


def parse_symbols_csv(text):
    """解析 FFDec `-export symbolClass` 的 symbols.csv（`11;"mmo.pet.peticon6855_A"`）。

    返回 {后缀: {"class", "char_id"}}；同名后缀重复时保留先出现的（FFDec 按 id 升序写）。
    """
    out = {}
    for row in csv.reader(text.splitlines(), delimiter=";"):
        if len(row) < 2:
            continue
        class_name = row[-1].strip()
        try:
            char_id = int(row[0])
        except (TypeError, ValueError):
            continue
        suffix = suffix_of(class_name)
        if not suffix or suffix in out:
            continue
        out[suffix] = {"class": class_name, "char_id": char_id}
    return out


def symbols_from_swf(data):
    """从 SWF 字节的 `SymbolClass`/`ExportAssets` 标签直接读符号表（省一次 FFDec 启动）。

    返回结构与 `parse_symbols_csv` 一致：`{后缀: {"class", "char_id"}}`；
    读不出（没有这两个标签、或类名不是 `mmo.pet.peticon*`）时返回 `{}`，由调用方回退 FFDec。
    """
    out = {}
    for char_id, class_name in sorted(face_map.symbol_classes(data).items()):
        suffix = suffix_of(class_name)
        if not suffix or suffix in out:
            continue
        out[suffix] = {"class": class_name, "char_id": char_id}
    return out


def pick_symbol(symbols):
    """按客户端顺序挑头像符号；返回 (后缀, 条目) 或 (None, 中文原因)。"""
    if not symbols:
        return None, "SWF 里没有 SymbolClass 符号"
    for suffix in SYMBOL_CHAIN:
        if suffix in symbols:
            return suffix, symbols[suffix]
    have = "、".join("_%s" % key for key in sorted(symbols))
    return None, "没有布阵可用的头像符号（只有 %s；可用链是 %s）" % (
        have, "/".join("_" + s for s in SYMBOL_CHAIN))


def is_tiny_available(face_id, tiny_ids, tiny_since):
    """`PetIconTinyConfig.isTinyIconAvailible`：命中白名单或 faceId ≥ 2665 才有 split 小图库。"""
    return face_map.is_tiny_available(face_id, tiny_ids, tiny_since)


def avatar_resource_path(icon_id, tiny):
    """头像所在资源：有 split 时 `peticon/split/tinypeticon<id>`，否则主库 `peticon/peticon<id>`。"""
    return face_map.avatar_resource_path(icon_id, tiny)


def _resource_url(resource, version):
    return "%s%s~%s.swf" % (ui.BASE, resource, version)


def _cache_path(resource, version):
    return os.path.join("play", *resource.split("/")) + "~" + version + ".swf"


# ------------------------------------------------------------------ PNG 校验与裁切


def sprite_frame_count(swf_bytes, char_id):
    """从 SWF 的 `DefineSprite` 标签读帧数（不调渲染器，纯解析）。找不到/解析失败返回 None。"""
    try:
        for code, payload in svg.iter_tags(swf_bytes):
            if code != 39 or len(payload) < 4:
                continue
            sprite_id, frames = struct.unpack_from("<HH", payload, 0)
            if sprite_id == char_id:
                return frames
    except Exception:                      # noqa: BLE001  帧数只是元信息，解析不了不影响导出
        return None
    return None


def measure_png(png_bytes):
    """解 PNG 量透明信息；返回 {width, height, canvas_transparent, visible, opaque_bbox, ...}。"""
    width, height, rgba = native._decode_png_rgba(png_bytes)
    total = width * height
    visible = 0
    transparent = 0
    xmin, ymin, xmax, ymax = width, height, -1, -1
    for y in range(height):
        base = y * width * 4
        for x in range(width):
            alpha = rgba[base + x * 4 + 3]
            if alpha == 0:
                transparent += 1
                continue
            visible += 1
            if x < xmin:
                xmin = x
            if x > xmax:
                xmax = x
            if y < ymin:
                ymin = y
            if y > ymax:
                ymax = y
    bbox = None if xmax < 0 else (xmin, ymin, xmax + 1, ymax + 1)
    return {
        "width": width, "height": height, "pixels": total,
        "visible": visible, "transparent": transparent,
        "visible_ratio": (visible / total) if total else 0.0,
        "canvas_transparent_ratio": (transparent / total) if total else 0.0,
        "bbox": bbox,
    }


def crop_alpha(png_bytes, padding=0):
    """按 alpha 包围盒裁切成紧凑图；返回 (PNG 字节, 裁切信息)。全透明直接报错。"""
    report = measure_png(png_bytes)
    if not report["bbox"]:
        raise AvatarError("渲染结果是全透明（没有任何可见像素）")
    x0, y0, x1, y1 = report["bbox"]
    x0 = max(0, x0 - padding)
    y0 = max(0, y0 - padding)
    x1 = min(report["width"], x1 + padding)
    y1 = min(report["height"], y1 + padding)
    width = x1 - x0
    height = y1 - y0
    if width <= 0 or height <= 0:
        raise AvatarError("alpha 包围盒为空（%s）" % (report["bbox"],))
    _w, _h, rgba = native._decode_png_rgba(png_bytes)
    out = bytearray(width * height * 4)
    for y in range(height):
        src = ((y + y0) * report["width"] + x0) * 4
        out[y * width * 4:(y + 1) * width * 4] = rgba[src:src + width * 4]
    info = {"canvas": [report["width"], report["height"]],
            "bbox": [x0, y0, x1, y1], "width": width, "height": height,
            "visible_ratio": report["visible_ratio"],
            "canvas_transparent_ratio": report["canvas_transparent_ratio"]}
    return svg.encode_png(width, height, bytes(out)), info


def distinct_color_count(png_bytes, stride=3):
    """画布上不同颜色的大致数量（抽样，数到 9 就停）：识别「铺了一整块单色底」。"""
    width, height, rgba = native._decode_png_rgba(png_bytes)
    seen = set()
    for y in range(0, height, stride):
        base = y * width * 4
        for x in range(0, width, stride):
            index = base + x * 4
            if rgba[index + 3] == 0:
                continue
            seen.add(bytes(rgba[index:index + 3]))
            if len(seen) > 8:
                return len(seen)
    return len(seen)


def blockiness(png_bytes, scale):
    """`scale×scale` 单元格内颜色全同的像素占比（「块状度」）。

    真矢量重渲染：边缘有抗锯齿，块状度明显 < 1；把 60px 位图按 scale 倍最近邻放大：几乎每块都纯色，
    块状度接近 1.0。用来客观证明「不是栅格放大器」。
    """
    scale = max(1, int(scale))
    width, height, rgba = native._decode_png_rgba(png_bytes)
    if scale == 1:
        return 0.0
    flat = total = 0
    for y in range(0, height - scale + 1, scale):
        for x in range(0, width - scale + 1, scale):
            base = (y * width + x) * 4
            color = rgba[base:base + 4]
            same = True
            for dy in range(scale):
                row = ((y + dy) * width + x) * 4
                for dx in range(scale):
                    index = row + dx * 4
                    if rgba[index:index + 4] != color:
                        same = False
                        break
                if not same:
                    break
            total += 1
            flat += 1 if same else 0
    return (flat / total) if total else 0.0


def validate_avatar(png_bytes, suffix, name="", scale=1):
    """校验渲染结果像不像真头像；返回 (ok, 告警或原因, 报告)。

    判定口径（2026-10-29 调整，理由见 `docs/research/2026-10-29-本体皮肤头像补全.md` §7）：

    - **硬性拒绝「画不出东西」**：画布全透明，或可见像素不足 0.2%（空帧/占位帧）；
    - **硬性拒绝「整块单色底」**：画布几乎不透明且颜色数 ≤ 4（真·假透明，与整块填色等价）；
    - **不再因为「没有透明留白」拒绝**：少数资源的 `_A` 本身就是**方形实底**（艺术图自带底），
      bbox 裁切后就是那张方图；这类只在 `note` 里标「自带实底」，产物记 `alpha_kind=opaque_plate`；
    - 内容尺寸与 60×60 差得多时只告警（老资源画布大小不统一，例如 752×486 里只有一枚 40×40 的脸）。
    """
    try:
        report = measure_png(png_bytes)
    except Exception as exc:                      # noqa: BLE001  解码失败就是不可用
        return False, "渲染结果不是有效 PNG（%s）" % exc, {}
    if not report["bbox"] or report["visible"] == 0:
        return False, "渲染结果全透明（没有任何可见像素）", report
    if report["visible_ratio"] < MIN_VISIBLE_RATIO:
        return False, ("渲染结果几乎全透明（可见像素 %.2f%%），像是空帧或占位帧"
                       % (report["visible_ratio"] * 100)), report
    expect = EXPECTED_SIZE.get(suffix)
    if expect and scale and int(scale) > 1:
        expect = (expect[0] * int(scale), expect[1] * int(scale))
    tolerance = SIZE_TOLERANCE * max(1, int(scale or 1))
    notes = []
    if report["canvas_transparent_ratio"] < MIN_CANVAS_TRANSPARENT:
        colors = distinct_color_count(png_bytes)
        if colors <= 2:
            return False, ("渲染结果是一整块近单色实心（抽样只有 %d 种颜色），像是铺了背景的假透明"
                           % colors), report
        notes.append("该资源的 _%s 自带实底（画布透明仅 %.1f%%，%d+ 种颜色），不是透明贴图"
                     % (suffix, report["canvas_transparent_ratio"] * 100, colors))
    if expect and report["bbox"]:
        x0, y0, x1, y1 = report["bbox"]
        width, height = x1 - x0, y1 - y0
        if abs(width - expect[0]) > tolerance or abs(height - expect[1]) > tolerance:
            notes.append("%s 的内容尺寸 %d×%d 与期望 %d×%d 差得较多（%s）"
                         % (name or "头像", width, height, expect[0], expect[1], suffix))
    return True, "；".join(notes), report


# ------------------------------------------------------------------ FFDec 渲染器


class FfdecRunner:
    """便携 FFDec 命令行封装：符号表 / Sprite 光栅化。只读缓存、不装环境。"""

    def __init__(self, ffdec_dir, timeout=FFDEC_TIMEOUT, log=print, tmp_tag="jtmp"):
        self.dir = ffdec_dir
        self.timeout = timeout
        self.calls = 0
        self.tmp_tag = tmp_tag
        self._log = log

    @property
    def jar(self):
        return os.path.join(self.dir or "", "ffdec.jar")

    def available(self):
        return bool(self.dir) and os.path.exists(self.jar)

    def _run(self, args):
        if not self.available():
            raise AvatarError("便携渲染器目录里没有 ffdec.jar：%s" % self.dir)
        command = ["java", "-Djava.io.tmpdir=%s" % os.path.join(self.dir, self.tmp_tag),
                   "-jar", self.jar] + list(args)
        self.calls += 1
        try:
            done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=self.timeout)
        except subprocess.TimeoutExpired:
            raise AvatarError("FFDec 超时（%d 秒）：%s" % (self.timeout, " ".join(args[-1:])))
        except OSError as exc:
            raise AvatarError("FFDec 启动失败（%s）；需要本机有 java" % exc)
        if done.returncode != 0:
            tail = (done.stdout or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
            raise AvatarError("FFDec 退出码 %d：%s" % (done.returncode, tail[0]))

    def symbols(self, swf_path):
        """`-export symbolClass` → {后缀: {"class", "char_id"}}。"""
        out_dir = tempfile.mkdtemp(prefix="ffdec-sym-")
        try:
            self._run(["-export", "symbolClass", out_dir, swf_path])
            path = os.path.join(out_dir, "symbols.csv")
            if not os.path.exists(path):
                return {}
            with open(path, encoding="utf-8") as stream:
                return parse_symbols_csv(stream.read())
        finally:
            shutil.rmtree(out_dir, ignore_errors=True)

    def sprite_pngs(self, swf_path, char_ids, zoom=1):
        """`-export sprite` → {字符 id: PNG 字节}（只取第 1 帧）。

        `zoom > 1` 时加 FFDec 的 `-zoom N`：**从矢量直接高倍光栅化**（不是把 60px 位图放大），
        输出画布与内容都是 N 倍，边缘仍是抗锯齿的平滑边。官方 help：
        `-zoom <N>  Apply zoom during export`（`com/jpexs/decompiler/flash/console/help.txt`）。
        """
        out_dir = tempfile.mkdtemp(prefix="ffdec-sprite-")
        try:
            command = []
            if zoom and int(zoom) > 1:
                command += ["-zoom", str(int(zoom))]
            command += ["-format", "sprite:png", "-ignorebackground",
                        "-selectid", ",".join(str(i) for i in char_ids),
                        "-export", "sprite", out_dir, swf_path]
            self._run(command)
            found = {}
            for name in sorted(os.listdir(out_dir)):
                folder = os.path.join(out_dir, name)
                if not os.path.isdir(folder) or not name.startswith("DefineSprite_"):
                    continue
                try:
                    char_id = int(name.split("_")[1])
                except (IndexError, ValueError):
                    continue
                first = os.path.join(folder, "1.png")
                if os.path.exists(first):
                    with open(first, "rb") as stream:
                        found[char_id] = stream.read()
            return found
        finally:
            shutil.rmtree(out_dir, ignore_errors=True)


def renderer_info(runner, ffdec_dir):
    """renderer 段：版本、zip 校验、是否安装（便携版一律「无安装」）。"""
    if runner is None:
        return None
    return {"kind": "ffdec-portable", "dir": ffdec_dir, "home": FFDEC_HOME,
            "version": FFDEC_VERSION, "zip": FFDEC_ZIP, "zip_url": FFDEC_ZIP_URL,
            "zip_sha256": FFDEC_ZIP_SHA256,
            "install": "无（便携版，只放 tmp/ffdec/，用本机已有 java 跑）",
            "command": "java -Djava.io.tmpdir=<ffdec>/jtmp -jar <ffdec>/ffdec.jar "
                       "-format sprite:png -ignorebackground -selectid <ids> -export sprite <临时目录> <swf>",
            "timeout_seconds": runner.timeout if runner else None}


# ------------------------------------------------------------------ 资源存在性探测


_PROBE_SESSION = None


def _probe_session():
    """复用一个 `requests.Session`（连接池）：HEAD 探测上千个 URL 时不用每次重新握手。"""
    global _PROBE_SESSION
    if _PROBE_SESSION is None:
        import requests
        session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=4)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        _PROBE_SESSION = session
    return _PROBE_SESSION


def install_dictionary_cache(cache_dir, log=print):
    """给 `extract.extract_pets` 套一层 JSON 缓存（按字典 SWF 的 SHA-256 命名）。

    为什么要有这一层：本机 Python 3.8 上 `evaluate_cinit` 解 9 771 条图鉴（深递归 AVM）**偶发**
    解释器级崩溃（同一天实测 0xC0000005 与「TypeError: 'cell' object is not iterable」各若干次，
    与 `CLAUDE.md` 记的 `tests/client` SWF/AVM 深递归崩溃同源）。解析结果只取决于 SWF 字节，
    因此按 SHA-256 缓存成 JSON：命中就完全不走 AVM，命令行也就稳定了（顺带省约 2 秒）。

    缓存坏掉/参数名不一致时静默回退到真解析，不影响正确性。返回被换掉的原始函数（便于还原）。
    """
    import hashlib
    from aoqi_client import extract

    original = extract.extract_pets

    def cached(dict_swf, param_names):
        key = hashlib.sha256(dict_swf).hexdigest()[:32]
        path = os.path.join(cache_dir, "extract-pets-%s.json" % key)
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as stream:
                    data = json.load(stream)
                if list(data.get("param_names") or []) == list(param_names):
                    return data["pets"]
            except (OSError, ValueError, KeyError):
                pass
        pets = original(dict_swf, param_names)          # 真解析（这一步在本机可能崩）
        try:
            os.makedirs(cache_dir, exist_ok=True)
            with open(path, "w", encoding="utf-8") as stream:
                json.dump({"param_names": list(param_names), "pets": pets}, stream,
                          ensure_ascii=False)
        except OSError as exc:
            log("警告：图鉴缓存写不进去（%s），本次忽略" % exc)
        return pets

    extract.extract_pets = cached
    return original


SOURCES_CACHE_SCHEMA = 1


def _cache_fingerprint(cache_dir):
    """给「解析输入」算指纹：只用文件名/大小/mtime，不解析任何 SWF（解析正是会崩的那步）。"""
    import glob
    import hashlib
    items = []
    versiondata = sorted(glob.glob(os.path.join(cache_dir, "play", "versiondata~*.swf")))
    if not versiondata:
        return None
    for path in versiondata:
        stat = os.stat(path)
        items.append([os.path.basename(path), stat.st_size, int(stat.st_mtime)])
    for key in sorted(peticon.CACHE_PATHS):
        rel = peticon.CACHE_PATHS[key]
        pattern = os.path.join(cache_dir, "play", *rel.split("/")) + "~*.swf"
        found = sorted(glob.glob(pattern))
        if not found:
            return None
        for path in found:
            stat = os.stat(path)
            items.append([rel, os.path.basename(path), stat.st_size, int(stat.st_mtime)])
    return hashlib.sha256(json.dumps(items).encode("utf-8")).hexdigest()[:32]


def load_sources_cached(cache_dir, log=print):
    """`peticon.load_sources` 的 JSON 缓存版。

    为什么要有：本机 Python 3.8 上 AVM 解析（`evaluate_cinit` 深递归 + ABC 解码）**偶发**崩——
    同一天实测 `0xC0000005`、`TypeError: 'cell' object is not iterable`、`AvmError: 常量池下标越界`
    各若干次，崩溃点随机出现在 `create_param_names` / `extract_pets` 等纯解析步骤（与
    `CLAUDE.md` 记的 `tests/client` SWF/AVM 深递归崩溃同源，与本单改动无关）。
    解析结果只取决于输入 SWF 字节，所以按「文件名 + 大小 + mtime」指纹缓存成 JSON：
    命中就完全不走 AVM，命令行这才稳定、也快 3–4 秒。指纹变了（换了版本）就重新解析。
    """
    fingerprint = _cache_fingerprint(cache_dir)
    path = os.path.join(cache_dir, "sources-%s.json" % fingerprint) if fingerprint else None
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as stream:
                data = json.load(stream)
            if data.get("schema") == SOURCES_CACHE_SCHEMA:
                data["tiny_race_ids"] = set(data.get("tiny_race_ids") or ())
                data.pop("schema", None)
                log("资源清单/图鉴/形态/头像配置：命中解析缓存 %s" % os.path.basename(path))
                return data
        except (OSError, ValueError):
            pass
    original = install_dictionary_cache(cache_dir, log=log)
    try:
        sources = peticon.load_sources(cache_dir, log=log)
    finally:
        from aoqi_client import extract
        extract.extract_pets = original
    if path and sources.get("manifest") and sources.get("dictionary"):
        try:
            payload = dict(sources)
            payload["tiny_race_ids"] = sorted(payload.get("tiny_race_ids") or ())
            payload["schema"] = SOURCES_CACHE_SCHEMA
            with open(path, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False)
        except (OSError, TypeError, ValueError) as exc:
            log("警告：解析缓存写不进去（%s），本次忽略" % exc)
    return sources


def http_head_probe(url, timeout=15.0, delay=PROBE_DELAY):
    """HEAD 探测官方 CDN 上有没有这个资源：返回 HTTP 状态码（网络异常返回 0）。

    官方 CDN 的特性（t1 实测）：**存在的 id 一律忽略版本号**（`~2000`/任意纯数字/不带版本都 200），
    不存在的 id 返回 404。所以这里只判断「有没有」。
    """
    if delay:
        time.sleep(delay)
    try:
        session = _probe_session()
    except Exception:                        # noqa: BLE001  没有 requests 时退回标准库
        session = None
    try:
        if session is not None:
            return int(session.head(url, timeout=timeout, allow_redirects=True).status_code)
        import urllib.request
        request = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status)
    except Exception as exc:                # noqa: BLE001  网络问题不当成「不存在」
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status:
            return int(status)
        return 0


# ------------------------------------------------------------------ 计划


def _map_rows(sources, only=None):
    """候选 → 官方 faceId 映射行（`tools/avatar_face_map.py`）。"""
    dictionary = sources["dictionary"]
    candidates, _unknown, _bases, _forms = peticon.collect_candidates(
        dictionary, sources["form_groups"])
    rows = face_map.map_candidates(candidates=candidates,
                                   dictionary=dictionary,
                                   skin_index=sources.get("skin_index"),
                                   whitelist=sources.get("faceid_whitelist"),
                                   tiny_ids=sources.get("tiny_race_ids"),
                                   tiny_since=sources.get("tiny_since"))
    if only:
        wanted = {int(value) for value in only}
        rows = [row for row in rows if row["race_id"] in wanted]
    return rows


def build_plan(sources, limit=None, only=None, probe=None, accept_unproven=False):
    """把图鉴候选变成导出计划：返回 (计划条目, 直接判 missing 的条目)。

    每条计划对应**一份资源**（`peticon/split/tinypeticon<id>`），`races` 是「都显示这张图」的
    raceId 列表——同一张图被多只共用时只渲染一次。

    资源 id 来自官方 faceId 算法（`tools/avatar_face_map.py`），**不再要求等于 raceId**：
    - 清单（`versiondata`）里有登记版本 → 用它；
    - 清单里没有 → 用客户端兜底的 `DEFAULT_VERSION`（2000）；
    - 给了 `probe`（HEAD 探测函数）时：清单缺席的条目先探一次，404 才记 missing，
      并给它一次「原始 raceId 资源」的回退机会（`% 10000` 的别名，t1 §6.4 规则 1）；
    - `accept_unproven=True`（批量导出用）：清单缺席且没探测时**照常排进计划**，
      存在性交给下载结果判定（下载 404 才写 missing）——比再跑一轮 HEAD 快得多；
      为 False 时保持旧离线口径：清单没有就记 missing 并写明「本次未做 HEAD 探测」。
    """
    manifest = sources["manifest"] or {}
    rows = _map_rows(sources, only=only)
    plan, missing = [], []
    for group in face_map.group_rows_by_resource(rows):
        races = group["races"]
        primary = races[0]
        client_resource = group["resource"]
        version = manifest.get(client_resource)
        version_source = "manifest"
        if not version:
            version = DEFAULT_VERSION
            version_source = "default_2000"
        entry = {
            "resource": client_resource,
            "client_resource": client_resource,
            "icon_id": group["icon_id"],
            "client_icon_id": group["icon_id"],
            "version": version,
            "version_source": version_source,
            "url": _resource_url(client_resource, version),
            "cache_path": _cache_path(client_resource, version),
            "races": races,
            "race_id": min(race["race_id"] for race in races),
            "era": primary["era"],
            "role": primary["role"],
            "name": primary["name"],
            "face_id": primary["face_id"],
            "show_face_id": primary["show_face_id"],
            "face_id_source": primary["face_id_source"],
            "group_id": primary["group_id"],
            "fallback": False,
            "probe_primary": None,
            "probe_fallback": None,
        }
        if version_source == "default_2000":
            if probe is None and accept_unproven:
                # 批量导出：存在性交给下载判定（下载 404 会写 missing，带真实 URL）
                plan.append(entry)
                continue
            if probe is None:
                # 没探测能力时只认清单：清单缺席一律记 missing（旧离线口径，如实标注没探测）
                main_key = "peticon/peticon%d" % entry["icon_id"]
                split_key = "peticon/split/tinypeticon%d" % entry["icon_id"]
                missing.extend(_missing_rows(entry, (
                    "官方清单里没有 %s（客户端按 tiny 规则取这条；主库 %s=%s、小图库 %s=%s；"
                    "本次未做 HEAD 探测）"
                    % (client_resource, main_key, manifest.get(main_key) or "无",
                       split_key, manifest.get(split_key) or "无"))))
                continue
            code = probe(entry["url"])
            entry["probe_primary"] = code
            if code == 404:
                raw = primary.get("raw_resource")
                if raw and raw != client_resource:
                    raw_version = manifest.get(raw) or DEFAULT_VERSION
                    raw_url = _resource_url(raw, raw_version)
                    entry["probe_fallback"] = probe(raw_url)
                    if entry["probe_fallback"] == 200:
                        entry.update({
                            "resource": raw, "icon_id": face_map.resource_icon_id(raw),
                            "version": raw_version,
                            "version_source": "manifest" if manifest.get(raw) else "default_2000",
                            "url": raw_url, "cache_path": _cache_path(raw, raw_version),
                            "fallback": True, "face_id_source": "raw_race_id_fallback",
                        })
                        for race in races:
                            if race["resource"] == client_resource:
                                race["face_id_source"] = "raw_race_id_fallback"
                if not entry["fallback"]:
                    missing.extend(_missing_rows(entry, (
                        "客户端请求的资源不存在（HEAD %s）：%s；原始 id 也没有可用资源"
                        % (entry["probe_primary"], entry["url"]))))
                    continue
        plan.append(entry)
    if limit is not None:
        plan = plan[:limit]
    return plan, missing


def _missing_rows(entry, reason):
    """一条缺失按 raceId 展开（报告要逐只点名，不能只报资源）。"""
    out = []
    for race in entry["races"]:
        out.append({"race_id": race["race_id"], "era": race["era"], "role": race["role"],
                    "name": race["name"], "icon_id": entry["icon_id"],
                    "face_id": race["face_id"], "show_face_id": race["show_face_id"],
                    "resource": race["resource"], "status": "missing",
                    "face_id_source": race["face_id_source"], "reason": reason,
                    "probed_url": entry["url"]})
    return out


def pick_preflight(plan):
    """门禁样本：灵初本体、神运本体、皮肤/形态各一只（按计划顺序取前三类）。"""
    wanted = [("lingchu", "base"), ("shenyun", "base"), ("lingchu", "skin"),
              ("shenyun", "skin"), ("shenyun", "form"), ("lingchu", "form")]
    picked, seen = [], set()
    for era, role in wanted:
        for entry in plan:
            if (entry["era"], entry["role"]) == (era, role) and entry["race_id"] not in seen:
                picked.append(entry)
                seen.add(entry["race_id"])
                break
        if len(picked) >= 3:
            break
    if len(picked) < 3:
        for entry in plan:
            if len(picked) >= 3:
                break
            if entry["race_id"] not in seen:
                picked.append(entry)
                seen.add(entry["race_id"])
    return picked


# ------------------------------------------------------------------ 主流程


def _reusable(previous, entry, dest_path, render_scale=RENDER_SCALE):
    """上一次的产物还能不能复用（同资源版本、同渲染倍数、同符号、文件 SHA 一致）。"""
    if not previous or not os.path.exists(dest_path):
        return None
    record = previous.get(str(entry["icon_id"]))
    if not record or record.get("kind") != "icon":
        return None
    if record.get("source_version") != entry["version"]:
        return None
    if int(record.get("render_scale") or 1) != int(render_scale or 1):
        return None
    if record.get("source_path") and record.get("source_path") != entry["resource"]:
        return None
    try:
        with open(dest_path, "rb") as stream:
            digest = ui.sha256_of(stream.read())
    except OSError:
        return None
    if digest != record.get("sha256"):
        return None
    return record


def _bucket(stats, era):
    return stats.setdefault(era or "unknown", {
        "bases": 0, "skins": 0, "forms": 0, "avatar": 0, "missing": 0,
        "unsupported": 0, "reused": 0, "symbols": {}})


def export_avatars(out_dir, cache_dir="cache", ffdec_dir=None, runner=None, fetch=None,
                   limit=None, dry_run=False, refresh=False, padding=0,
                   delay=0.8, retries=3, timeout=FFDEC_TIMEOUT, force=False,
                   preflight=True, only=None, sources=None, probe=None, jobs=1,
                   render_scale=RENDER_SCALE, log=print):
    """主流程：读缓存/清单 → 官方 faceId 映射 → 计划 → 门禁样本 → 批量导出 → 返回 peticon 段。

    `sources` 只给测试注入用（正常从本地缓存读）；`runner` / `fetch` / `probe` 同理；
    `probe=None` 表示不探测（只认清单，离线行为）。
    """
    _CALLS_TOTAL[0] = 0
    if sources is None:
        sources = load_sources_cached(cache_dir, log=log)
        _attach_skin_index(sources, cache_dir, log=log)

    # 渲染器校验放在计划和 HEAD 探测**之前**：缺 --ffdec 时立刻报中文错，不去探 1800 个 URL。
    if not dry_run:
        if runner is None and not ffdec_dir:
            raise AvatarError("没有矢量渲染器：头像 Sprite 是矢量，本仓库解码器画不出来。"
                              "请加 --ffdec tmp/ffdec（便携版 FFDec，不安装）后重跑。")
        if runner is None:
            runner = FfdecRunner(ffdec_dir, timeout=timeout, log=log)
        if not runner.available():
            raise AvatarError("便携渲染器目录里没有 ffdec.jar：%s（应放在 tmp/ffdec/）" % ffdec_dir)

    plan, missing = build_plan(sources, limit=limit, only=only, probe=probe,
                               accept_unproven=True)
    previous, previous_index, previous_superseded = _previous_peticon(out_dir)
    plan = _apply_known_fallbacks(plan, previous)
    stats = {}
    for entry in plan:
        for race in entry["races"]:
            bucket = _bucket(stats, race["era"])
            bucket[{"base": "bases", "skin": "skins", "form": "forms"}[race["role"]]] += 1
    for row in missing:
        _bucket(stats, row["era"])["missing"] += 1
    rows = _map_rows(sources, only=only)
    log("候选 %d 只（本体 %d / 皮肤 %d / 形态 %d）→ 资源 %d 份（清单登记 %d、清单缺席 %d → 按 "
        "DEFAULT_VERSION=%s 拼 URL 后由%s判定）；已判缺失 %d 只"
        % (len(rows),
           sum(1 for row in rows if row["role"] == "base"),
           sum(1 for row in rows if row["role"] == "skin"),
           sum(1 for row in rows if row["role"] == "form"),
           len(plan),
           sum(1 for entry in plan if entry["version_source"] == "manifest"),
           sum(1 for entry in plan if entry["version_source"] != "manifest"),
           DEFAULT_VERSION, "HEAD 探测" if probe is not None else "下载结果",
           len(missing)))

    files = {}
    warnings = []
    results = {}

    if dry_run:
        log("（--dry-run：只出计划，不下载、不调渲染器、不写文件）")
        return _section(sources, plan, missing, files={}, stats=stats, warnings=warnings,
                        renderer=None, status="dry-run", log=log, rows=rows,
                        previous_index=previous_index, previous_superseded=previous_superseded,
                       out_dir=out_dir, render_scale=render_scale)

    if fetch is None:
        from aoqi_client.resources import Downloader
        downloader = Downloader(cache_dir, delay=delay, retries=retries, refresh=refresh)

        def fetch(url):
            try:
                return downloader.get_bytes(url)
            except Exception as exc:           # noqa: BLE001  Downloader 的异常统一成中文
                raise ui.AssetError("%s: %s" % (type(exc).__name__, exc))

    order = list(plan)
    gate = pick_preflight(plan) if preflight else []

    # 门禁：灵初本体、神运本体、皮肤/形态各一只先跑；任何一只不合格就整体中止，
    # 不写 index（避免「批量跑完才发现符号选错/没有 alpha」）。门禁始终串行。
    if gate:
        for entry in gate:
            _process(entry, out_dir, cache_dir, runner, fetch, previous, files, stats, warnings,
                     results, padding, force, log, "[门禁] %s %s %s" % (
                         entry["icon_id"], entry["era"], entry["role"]),
                     render_scale=render_scale)
        if not _gate_passed(gate, results):
            raise AvatarError("门禁样本未通过（灵初/神运本体 + 皮肤/形态各一只必须导出真透明头像）：%s"
                              % _gate_failure_text(gate, results))
        log("门禁通过：%d 份资源（%s）" % (len(gate),
                                     "、".join(str(item["icon_id"]) for item in gate)))

    pending = [entry for entry in order
               if entry["icon_id"] not in files
               and not all(results.get(race["race_id"], {}).get("status") == "exported"
                           for race in entry["races"])]
    if jobs and jobs > 1 and len(pending) > 1:
        _process_parallel(pending, jobs, out_dir, cache_dir, ffdec_dir, timeout, fetch,
                          previous, files, stats, warnings, results, padding, force, log,
                          delay=delay, retries=retries, refresh=refresh,
                          render_scale=render_scale)
    else:
        for index, entry in enumerate(order):
            if entry["icon_id"] in files:
                continue
            if all(results.get(race["race_id"], {}).get("status") == "exported"
                   for race in entry["races"]):
                continue
            label = "[%d/%d] %s %s %s" % (index + 1, len(order), entry["icon_id"],
                                          entry["era"], entry["role"])
            _process(entry, out_dir, cache_dir, runner, fetch, previous, files, stats, warnings,
                     results, padding, force, log, label, render_scale=render_scale)

    for entry in plan:
        for race in entry["races"]:
            record = results.get(race["race_id"])
            if record and record["status"] != "exported":
                missing.append(record)
    failures = [record for record in results.values() if record["status"] != "exported"]
    if not files:
        status = "blocked"
    elif failures:
        status = "partial"
    else:
        status = "exported"
    unknown = peticon.collect_candidates(sources["dictionary"], sources["form_groups"])[1]
    race_index, aliases = _race_index(files)
    section = _section(sources, plan, missing, files=files, stats=stats, warnings=warnings,
                       renderer=renderer_info(runner, ffdec_dir), status=status,
                       padding=padding, unknown=unknown, failures=len(failures),
                       race_index=race_index, aliases=aliases, log=log, rows=rows,
                       previous_index=previous_index, previous_superseded=previous_superseded,
                       out_dir=out_dir, render_scale=render_scale)
    section["ffdec_calls"] = runner.calls + _CALLS_TOTAL[0]
    return section


def _apply_known_fallbacks(plan, previous):
    """上一次已经用「原始 raceId 资源」回退过的条目，这次直接按回退后的资源开始（保证幂等）。

    `5619001` 这类：客户端算出的 `tinypeticon9001` 是 404，图在 `tinypeticon5619001`。
    上一次的记录里 `face_id_fallback=true` + `client_resource` 指向 404 那条，这里据此把计划改过去。
    """
    if not previous:
        return plan
    by_client = {}
    for record in previous.values():
        if not isinstance(record, dict):
            continue
        client = record.get("client_resource")
        if client and record.get("face_id_fallback") and client != record.get("resource"):
            by_client[client] = record
    if not by_client:
        return plan
    for entry in plan:
        if str(entry["icon_id"]) in previous:
            continue
        record = by_client.get(entry["resource"]) or by_client.get(entry.get("client_resource"))
        if not record:
            continue
        version = record.get("source_version") or DEFAULT_VERSION
        entry.update({
            "resource": record["resource"],
            "icon_id": face_map.resource_icon_id(record["resource"]),
            "version": version,
            "version_source": record.get("version_source") or "default_2000",
            "url": _resource_url(record["resource"], version),
            "cache_path": _cache_path(record["resource"], version),
            "fallback": True,
            "face_id_source": "raw_race_id_fallback",
        })
        for race in entry["races"]:
            race["face_id_source"] = "raw_race_id_fallback"
    return plan


def _attach_skin_index(sources, cache_dir, log=print):
    """给 sources 补 `skin_index`（客户端皮肤表）；缺表则 None + 中文原因，不猜。"""
    if sources.get("skin_index") is not None:
        return sources
    manifest = sources.get("manifest") or {}
    try:
        loader = None
        index, meta = face_map.load_skin_index_from_cache(
            cache_dir, manifest, prefer_version=manifest.get(face_map.SKIN_SERVICE_PATH),
            loader=loader)
    except face_map.FaceMapError as exc:
        sources["skin_index"] = None
        sources.setdefault("notes", []).append(str(exc))
        log("警告：%s（皮肤换脸规则退化为「原样用自己的 id」）" % exc)
        return sources
    sources["skin_index"] = index
    sources["skin_table"] = meta
    if meta.get("stale"):
        note = ("皮肤表缓存版本 %s 与清单登记 %s 不一致，建议重新拉取官方资源"
                % (meta.get("version"), meta.get("declared_version")))
        sources.setdefault("notes", []).append(note)
        log("警告：%s" % note)
    log("客户端皮肤表 %d 组（版本 %s）" % (meta.get("groups", 0), meta.get("version")))
    return sources


def _race_index(files):
    """index：每个**显示这张图**的 raceId 都登记；同一图标被多只共用时列出 race_ids。"""
    race_index = {}
    aliases = {}
    for key, record in files.items():
        races = record.get("race_ids") or [record.get("race_id")]
        for race_id in races:
            race_index[str(race_id)] = record["rel"]
        aliases[key] = sorted(int(race_id) for race_id in races)
    return race_index, aliases


def _process(entry, out_dir, cache_dir, runner, fetch, previous, files, stats, warnings,
             results, padding, force, log, label="", render_scale=RENDER_SCALE):
    """处理一份资源：取缓存 SWF → 挑符号 → FFDec 高倍导出 → 裁切校验 → 写 PNG。

    `render_scale` 交给 FFDec 的 `-zoom N`：**矢量直接高倍光栅化**，不是把 60px 位图放大。
    """
    icon = entry["icon_id"]
    rel = "%s/%d.png" % (AVATAR_SUBDIR, icon)
    dest = os.path.join(out_dir, *rel.split("/"))
    if not force:
        kept = _reusable(previous, entry, dest, render_scale)
        if kept:
            kept = dict(kept)
            kept = _refresh_frames(kept, os.path.join(cache_dir, entry["cache_path"]))
            kept = _backfill_alpha(kept, dest)
            kept.update(_entry_fields(entry))
            files[str(icon)] = kept
            for race in entry["races"]:
                _bucket(stats, race["era"])["avatar"] += 1
                _bucket(stats, race["era"])["reused"] += 1
                results[race["race_id"]] = {"race_id": race["race_id"], "status": "exported",
                                            "icon_id": icon, "rel": rel, "reused": True}
            bucket = _bucket(stats, entry["era"])
            bucket["symbols"][kept.get("suffix", "?")] = \
                bucket["symbols"].get(kept.get("suffix", "?"), 0) + 1
            log("%s 复用已有 %s（SHA 一致，跳过渲染）" % (label, rel))
            return
    swf_path = os.path.join(cache_dir, entry["cache_path"])
    try:
        data = fetch(entry["url"])
    except ui.AssetError as exc:
        fallback = entry.get("client_resource") or entry["resource"]
        raw = (entry.get("races") or [{}])[0].get("raw_resource")
        if (not entry.get("fallback")) and raw and raw != fallback:
            # t1 §6.4 规则 1：`% 10000` 后的 id 没资源时，回退原始 raceId 的资源（我方补救口径）
            raw_version = DEFAULT_VERSION
            raw_url = _resource_url(raw, raw_version)
            try:
                data = fetch(raw_url)
            except ui.AssetError as exc2:
                _record_failure(entry, results, stats, warnings, "missing",
                                "下载失败：%s；回退原始 id %s 也失败：%s" % (exc, raw_url, exc2))
                return
            entry = dict(entry)
            entry.update({"resource": raw, "icon_id": face_map.resource_icon_id(raw),
                          "url": raw_url, "cache_path": _cache_path(raw, raw_version),
                          "version": raw_version, "version_source": "default_2000",
                          "fallback": True, "face_id_source": "raw_race_id_fallback"})
            for race in entry["races"]:
                race["face_id_source"] = "raw_race_id_fallback"
            icon = entry["icon_id"]
            rel = "%s/%d.png" % (AVATAR_SUBDIR, icon)
            dest = os.path.join(out_dir, *rel.split("/"))
            swf_path = os.path.join(cache_dir, entry["cache_path"])
            warnings.append("%s 用原始 raceId 的资源回退：%s" % (label, raw))
        else:
            _record_failure(entry, results, stats, warnings, "missing", "下载失败：%s" % exc)
            return
    if ui.detect_format(data) != "swf":
        _record_failure(entry, results, stats, warnings, "missing",
                        "下载内容不是 SWF（实际 %s）" % ui.detect_format(data))
        return
    os.makedirs(os.path.dirname(swf_path), exist_ok=True)
    ui.write_if_changed(swf_path, data)

    try:
        symbols = symbols_from_swf(data)
        if not symbols:
            symbols = runner.symbols(swf_path)          # 兜底：老资源用 ExportAssets/无类名时问 FFDec
        suffix, picked = pick_symbol(symbols)
        if not suffix:
            _record_failure(entry, results, stats, warnings, "unsupported", picked)
            return
        frames = sprite_frame_count(data, picked["char_id"])
        pngs = runner.sprite_pngs(swf_path, [picked["char_id"]], zoom=render_scale)
        raw_png = pngs.get(picked["char_id"])
        if not raw_png:
            _record_failure(entry, results, stats, warnings, "unsupported",
                            "渲染器没有产出 %s 的 PNG" % picked["class"])
            return
        ok, note, _report = validate_avatar(raw_png, suffix, entry["name"],
                                            scale=render_scale)
        if not ok:
            _record_failure(entry, results, stats, warnings, "unsupported", note)
            return
        cropped, info = crop_alpha(raw_png, padding=padding)
    except (AvatarError, native.FlashNativeError) as exc:
        _record_failure(entry, results, stats, warnings, "unsupported", str(exc))
        return
    if note:
        warnings.append("%s %s %s" % (label, entry["name"], note))

    size = ui.png_size(cropped)
    if not size:
        _record_failure(entry, results, stats, warnings, "unsupported", "裁切产物不是 PNG")
        return
    scale = max(1, int(render_scale or 1))
    roughness = round(blockiness(cropped, scale), 4) if scale > 1 else 0.0
    if scale > 1 and roughness >= BLOCKINESS_SUSPECT:
        warnings.append("%s %s 的块状度 %.2f 偏高，疑似位图放大而非矢量重渲染，请复核"
                        % (label, entry["name"], roughness))
    # 原始尺寸：优先沿用上一次「1 倍」记录里量过的宽高（精确），否则按倍数折算
    old = (previous or {}).get(str(icon)) or {}
    if old.get("width") and int(old.get("render_scale") or 1) == 1:
        base_width, base_height = int(old["width"]), int(old["height"])
    else:
        base_width = int(round(size[0] / float(scale)))
        base_height = int(round(size[1] / float(scale)))
    changed = ui.write_if_changed(dest, cropped)
    record = _entry_fields(entry)
    record.update({
        "kind": "icon",
        "rel": rel,
        "symbol": picked["class"],
        "suffix": suffix,
        "symbol_type": SYMBOL_TYPES.get(suffix, ""),
        "char_id": picked["char_id"],
        "sprite_frames": frames if frames is not None else 1,
        "exported_frame": 1,
        "width": size[0],
        "height": size[1],
        "base_width": base_width,
        "base_height": base_height,
        "render_scale": scale,
        "blockiness": roughness,
        "canvas": info["canvas"],
        "alpha_bbox": info["bbox"],
        "alpha_kind": ("opaque_plate" if info.get("canvas_transparent_ratio", 0) < MIN_CANVAS_TRANSPARENT
                       else "transparent"),
        "canvas_transparent_ratio": round(info.get("canvas_transparent_ratio", 0), 4),
        "sha256": ui.sha256_of(cropped),
        "bytes": len(cropped),
        "source_url": entry["url"],
        "export": "FFDec Sprite 光栅化（-zoom %d，矢量直接高倍）+ alpha 包围盒裁切（padding=%d）"
                  % (scale, padding),
    })
    files[str(icon)] = record
    for race in entry["races"]:
        _bucket(stats, race["era"])["avatar"] += 1
        results[race["race_id"]] = {"race_id": race["race_id"], "status": "exported",
                                    "icon_id": icon, "rel": rel, "reused": False,
                                    "changed": changed, "symbol": picked["class"]}
    bucket = _bucket(stats, entry["era"])
    bucket["symbols"][suffix] = bucket["symbols"].get(suffix, 0) + 1
    log("%s → %s %d×%d（%s%s）" % (label, rel, size[0], size[1],
                                  picked["class"].rsplit(".", 1)[-1],
                                  "" if changed else "，内容未变"))


def _process_parallel(pending, jobs, out_dir, cache_dir, ffdec_dir, timeout, fetch,
                      previous, files, stats, warnings, results, padding, force, log,
                      cache_dir_=None, delay=0.15, retries=3, refresh=False,
                      render_scale=RENDER_SCALE):
    """并发导出（`--jobs N`）：每个线程自己一份下载器 + 一份 FFDec 运行器，结果加锁合并。

    官方 CDN 单次 GET 约 3–5 秒，FFDec 每次约 1 秒，串行跑 1688 份要两小时；并发 4–6 路能压到
    20 分钟量级。写文件按资源 id 互不重叠（一份资源只处理一次），所以不需要额外互斥；
    `files/stats/warnings/results` 的合并用一把锁。
    """
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from aoqi_client.resources import Downloader

    lock = threading.Lock()
    total = len(pending)
    done = [0]

    def worker(index, entry):
        tag = "jtmp-%d" % (threading.get_ident() % 1000)
        local_runner = FfdecRunner(ffdec_dir, timeout=timeout, log=log, tmp_tag=tag)
        if fetch is not None:
            local_fetch = fetch
        else:
            downloader = Downloader(cache_dir, delay=delay, retries=retries, refresh=refresh)

            def local_fetch(url, _d=downloader):
                try:
                    return _d.get_bytes(url)
                except Exception as exc:      # noqa: BLE001
                    raise ui.AssetError("%s: %s" % (type(exc).__name__, exc))
        l_files, l_results, l_stats, l_warnings = {}, {}, {}, []
        label = "[%d/%d] %s %s %s" % (index + 1, total, entry["icon_id"],
                                      entry["era"], entry["role"])
        _process(entry, out_dir, cache_dir, local_runner, local_fetch, previous,
                 l_files, l_stats, l_warnings, l_results, padding, force, log, label,
                 render_scale=render_scale)
        with lock:
            done[0] += 1
            if done[0] % 100 == 0:
                log("…已处理 %d/%d 份资源" % (done[0], total))
            files.update(l_files)
            results.update(l_results)
            warnings.extend(l_warnings)
            for era, bucket in l_stats.items():
                target = _bucket(stats, era)
                for key in ("bases", "skins", "forms", "avatar", "missing",
                            "unsupported", "reused"):
                    target[key] = target.get(key, 0) + bucket.get(key, 0)
                for symbol, count in (bucket.get("symbols") or {}).items():
                    target["symbols"][symbol] = target["symbols"].get(symbol, 0) + count
            if local_runner.calls:
                _CALLS_TOTAL[0] += local_runner.calls

    log("并发导出：%d 份资源，%d 路" % (total, jobs))
    with ThreadPoolExecutor(max_workers=max(1, int(jobs))) as pool:
        futures = [pool.submit(worker, index, entry) for index, entry in enumerate(pending)]
        for future in futures:
            future.result()


#: 并发模式下的 FFDec 调用总数（`FfdecRunner` 每线程一个，最后汇总）
_CALLS_TOTAL = [0]


def _entry_fields(entry):
    """`files[...]` 里与映射有关的字段（展示 raceId / 实际 faceId / 共享关系 / 版本来源）。"""
    races = entry["races"]
    return {
        "race_id": entry["race_id"],
        "race_ids": sorted(race["race_id"] for race in races),
        "races": [{"race_id": race["race_id"], "name": race["name"], "era": race["era"],
                   "role": race["role"], "face_id": race["face_id"],
                   "show_face_id": race["show_face_id"],
                   "dictionary_id": race.get("dictionary_id"),
                   "online_date": race.get("online_date") or "",
                   "face_id_source": race["face_id_source"]} for race in races],
        "face_id": entry["face_id"],
        "show_face_id": entry["show_face_id"],
        "face_id_source": entry["face_id_source"],
        "group_id": entry["group_id"],
        "era": entry["era"],
        "role": entry["role"],
        "name": entry["name"],
        "resource": entry["resource"],
        "client_resource": entry.get("client_resource") or entry["resource"],
        "source_path": entry["resource"],
        "source_version": entry["version"],
        "version_source": entry["version_source"],
        "face_id_fallback": bool(entry.get("fallback")),
    }


def _record_failure(entry, results, stats, warnings, status, reason):
    """把一份资源的失败按 raceId 展开写进 missing 统计（报告要逐只点名）。"""
    for race in entry["races"]:
        _bucket(stats, race["era"])[status] += 1
        results[race["race_id"]] = {"race_id": race["race_id"], "era": race["era"],
                                    "role": race["role"], "name": race["name"],
                                    "icon_id": entry["icon_id"], "status": status,
                                    "reason": reason,
                                    "face_id": race["face_id"],
                                    "show_face_id": race["show_face_id"],
                                    "resource": entry["resource"]}
    warnings.append("%s %s %s" % (entry["resource"], entry["name"], reason))


def _backfill_alpha(record, png_path):
    """复用旧条目时补齐 alpha 字段（旧 manifest 没有 alpha_kind / canvas_transparent_ratio）。"""
    if record.get("alpha_kind") and record.get("canvas_transparent_ratio") is not None:
        return record
    try:
        with open(png_path, "rb") as stream:
            report = measure_png(stream.read())
    except Exception:                      # noqa: BLE001  读不了就不补，不影响导出
        return record
    updated = dict(record)
    updated.setdefault("alpha_kind", "transparent")
    updated["canvas_transparent_ratio"] = round(report["canvas_transparent_ratio"], 4)
    return updated


def _refresh_frames(record, swf_path):
    """复用旧条目时，用缓存 SWF 校对 `sprite_frames`（只读元信息，不重新渲染）。"""
    try:
        with open(swf_path, "rb") as stream:
            data = stream.read()
    except OSError:
        return record
    frames = sprite_frame_count(data, record.get("char_id") or 0)
    if frames is None or frames == record.get("sprite_frames"):
        return record
    updated = dict(record)
    updated["sprite_frames"] = frames
    return updated


def _gate_passed(gate, results):
    return bool(gate) and all(
        all(results.get(race["race_id"], {}).get("status") == "exported" for race in entry["races"])
        for entry in gate)


def _gate_failure_text(gate, results):
    parts = []
    for entry in gate:
        bad = [race["race_id"] for race in entry["races"]
               if results.get(race["race_id"], {}).get("status") != "exported"]
        if bad:
            got = results.get(bad[0]) or {}
            parts.append("%s %s" % (entry["icon_id"], "失败（%s）" % (got.get("reason") or "未处理")))
        else:
            parts.append("%s 通过" % entry["icon_id"])
    return "；".join(parts)


def _previous_peticon(out_dir):
    """读现有 manifest：已验证的头像条目（kind=icon）、旧 raceId → 路径索引、旧的 superseded 留档。"""
    path = os.path.join(out_dir, "manifest.json")
    if not os.path.exists(path):
        return {}, {}, {}
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except ValueError:
        return {}, {}, {}
    section = data.get("peticon") or {}
    files = {key: value for key, value in (section.get("files") or {}).items()
             if isinstance(value, dict) and value.get("kind") == "icon"}
    index = {key: value for key, value in (section.get("index") or {}).items()
             if isinstance(value, str) and value.endswith(".png")}
    superseded = {key: value for key, value in (section.get("superseded") or {}).items()
                  if isinstance(value, dict)}
    return files, index, superseded


def _previous_avatar_files(out_dir):
    return _previous_peticon(out_dir)[0]


def _posters_section(out_dir):
    """取现有 manifest 里的 poster 段：优先新结构 `peticon.posters`，否则把旧的 files/index 迁过去。"""
    path = os.path.join(out_dir, "manifest.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except ValueError:
        return None
    section = data.get("peticon") or {}
    if isinstance(section.get("posters"), dict):
        return section["posters"]
    files = section.get("files") or {}
    index = section.get("index") or {}
    legacy = {key: value for key, value in files.items()
              if isinstance(value, dict) and value.get("kind") != "icon"}
    if not legacy:
        return None
    return {"kind": "poster", "files": legacy,
            "index": {key: value for key, value in index.items()
                      if str(value) in {item.get("rel") for item in legacy.values()}},
            "stats": section.get("stats"), "missing": section.get("missing") or [],
            "generated_at": section.get("generated_at"),
            "generator": section.get("generator"),
            "note": "旧批次从 peticon SWF 体内位图导出的立绘海报（JPEG，无透明通道）；"
                    "它们是**立绘**，不是头像，不计入真实头像数量"}


def _superseded(previous_index, race_index, orphans=None):
    """旧映射被官方 faceId 改写的条目（例如 6528 的图应从 6528 换成 7405），留档不静默。

    两个来源：① 上一次 manifest 的 index 与本轮不同；② 磁盘上没被引用、但名字是某个 raceId 的旧图
    （旧口径 faceId = raceId，所以 `peticon/6528.png` 就是「6528 当年那张」）。
    """
    out = {}
    for race_id, rel in sorted((race_index or {}).items(), key=lambda kv: int(kv[0])):
        old = (previous_index or {}).get(race_id)
        if old and old != rel:
            out[race_id] = {"old_rel": old, "new_rel": rel,
                            "reason": "官方 calcChangePetSkinFaceId 与实际资源不符：按客户端算法改成组内最新 id"}
    for key, info in sorted((orphans or {}).items(), key=lambda kv: int(kv[0])):
        if key in out:
            continue
        new_rel = (race_index or {}).get(key)
        if new_rel and new_rel != info["rel"]:
            out[key] = {"old_rel": info["rel"], "new_rel": new_rel,
                        "reason": "旧 faceId 映射（faceId = raceId）已被官方 calcChangePetSkinFaceId 改写；"
                                  "旧图保留在 peticon/orphan_icons，不进 index"}
    return out


def _merged_superseded(previous_superseded, previous_index, race_index, orphans=None):
    """旧映射被官方 faceId 改写的留档：本轮的差异 + 历史留档（append-only，不丢旧记录）。"""
    merged = dict(previous_superseded or {})
    merged.update(_superseded(previous_index or {}, race_index or {}, orphans))
    return dict(sorted(merged.items(), key=lambda kv: int(kv[0])))


def _orphan_icons(out_dir, files):
    """磁盘上有、但当前 index/files 不再引用的头像 PNG（旧 faceId 映射被改写后留下的图）。

    这些图**不删**（它们是那只皮肤自己世代的美术，删了不可恢复），但要登记原因，
    免得「1688 个文件 / 1679 条记录」对不上账。
    """
    if not out_dir:
        return {}
    folder = os.path.join(out_dir, AVATAR_SUBDIR)
    if not os.path.isdir(folder):
        return {}
    referenced = {record.get("rel") for record in (files or {}).values() if isinstance(record, dict)}
    out = {}
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".png"):
            continue
        rel = "%s/%s" % (AVATAR_SUBDIR, name)
        if rel in referenced:
            continue
        out[name.split(".")[0]] = {
            "rel": rel,
            "reason": "旧 faceId 映射已被官方 calcChangePetSkinFaceId 改写；文件保留备用，不进 index",
        }
    return out


def _section(sources, plan, missing, files, stats, warnings, renderer, status,
             padding=0, unknown=None, failures=0, race_index=None, aliases=None,
             log=print, rows=None, previous_index=None, previous_superseded=None,
             out_dir=None, render_scale=RENDER_SCALE):
    """组装 manifest 的 peticon 段（index 只放真头像）。"""
    files = dict(files)
    for key, record in files.items():
        record = dict(record)
        record["race_ids"] = sorted(int(x) for x in (record.get("race_ids") or
                                                     (aliases or {}).get(key) or
                                                     [record.get("race_id")]))
        record.setdefault("exported_frame", 1)
        record.setdefault("sprite_frames", 1)
        files[key] = record
    rows = rows or []
    probe_stats = {"probed": 0, "ok": 0, "not_found": 0, "unknown": 0}
    for entry in plan:
        code = entry.get("probe_primary")
        if code is None:
            continue
        probe_stats["probed"] += 1
        if code == 200:
            probe_stats["ok"] += 1
        elif code == 404:
            probe_stats["not_found"] += 1
        else:
            probe_stats["unknown"] += 1
    face_sources = face_map.face_id_report(rows)
    section = {
        "schema": SCHEMA,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "generator": "tools/fetch_flash_avatars.py",
        "status": status,
        "source": {
            "base": ui.BASE, "kind": "flash-cdn-peticon-split",
            "manifest_name": sources.get("manifest_name"),
            "faceid_rule": {
                "algorithm": "calcAvailableFaceId → calcChangePetSkinFaceId → "
                             "PetIconTinyConfig.isTinyIconAvailible(faceId) 选 split/主库；"
                             "URL 用改写后的 showFaceId",
                "available_face": "faceId >= %d 且不在 PetIconConfig.AVAILABLE_FACEID_AFTER10000 "
                                  "里时取 %% 10000" % face_map.SPECIAL_RES_FLAG,
                "skin_face": "sign 含「皮肤」且 iconInfo 含 # 且皮肤组非空 → 取组内 raceId 最大者"
                             "（sign 含「双形态」不改写）",
                "skin_table": dict(sources.get("skin_table") or {}),
                "version_fallback": "versiondata 查不到版本 → VersManager.DEFAULT_VERSION=%s"
                                    % DEFAULT_VERSION,
                "provenance": dict(face_map.SOURCE),
            },
            "faceid_whitelist": sources.get("faceid_whitelist"),
            "tiny_since": sources.get("tiny_since"),
            "tiny_rule": "peticon/split/tinypeticon<id> 仅在 faceId >= tiny_since 或命中 RACE_ID_SET 时有",
            "probe": dict(probe_stats, method="HEAD" if probe_stats["probed"] else "下载",
                          note=("清单缺席的条目先用 HEAD 探测客户端真实 URL"
                                if probe_stats["probed"] else
                                "未单独探测：资源存在性由下载结果决定（404 会写进 missing 并带 URL）")),
        },
        "era_rule": "只处理官方图鉴名称带 [灵初] / [神运] 前缀的本体，并按 groupRaceId / FORM_CONF 扩展皮肤与形态；"
                    "判不出时代的一律跳过",
        "avatar_rule": {
            "requested_type": "FORMATION（布阵格/精灵库方头像）",
            "symbol_chain": ["_%s" % s for s in SYMBOL_CHAIN],
            "symbol_types": dict(SYMBOL_TYPES),
            "why": "t1 反编译 PetIconContainer.getClassName/getDefaultClassName：FORMATION→_B，"
                   "_B 缺失时兜底 FANG=_A；IconAdjustment.addIconSquare 用 FANG，FANG_SIZE=60",
            "expected_size": {"_A": [60, 60], "_R": [114, 164]},
            "crop": "按 alpha 包围盒裁切（padding=%d）" % padding,
            "render_scale": int(render_scale or 1),
            "render_how": ("FFDec -zoom %d：从 _A 矢量直接高倍光栅化（不是把 60px 位图放大）；"
                           "FFDec help 原文：-zoom <N> Apply zoom during export" % int(render_scale or 1)),
            "poster_is_not_icon": "peticon/<id>.jpg 是 _L 立绘位图，kind=poster，不计入 index / 头像数量",
            "symbol_lookup": "优先自己解析 SWF 的 SymbolClass/ExportAssets（省一次 FFDec），"
                             "解析不出再问 FFDec",
        },
        "renderer": renderer,
        "render": {
            "scale": int(render_scale or 1),
            "ffdec_option": ("-zoom %d" % int(render_scale or 1)) if int(render_scale or 1) > 1 else "无",
            "design_size": {"_A": [60, 60]},
            "output_hint": "约 %d×%d 的内容（设计框 60×60 的 %d 倍）"
                           % (60 * int(render_scale or 1), 60 * int(render_scale or 1),
                              int(render_scale or 1)),
            "blockiness_rule": ("块状度 = scale×scale 单元格内纯色的占比：真矢量重渲染明显 < 1，"
                                "位图最近邻放大接近 1；>= %.2f 会写 warning 提示复核" % BLOCKINESS_SUSPECT),
        },
        "stats": dict(sorted(stats.items())),
        "face_id_sources": face_sources,
        "face_id_source_text": dict(face_map.FACE_ID_SOURCE_TEXT),
        "files": dict(sorted(files.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else kv[0])),
        # 前端只查这张小表：raceId → 本地相对路径（只登记验证过的透明头像 PNG）
        "index": dict(sorted((race_index or {}).items(), key=lambda kv: int(kv[0]))),
        "superseded": _merged_superseded(previous_superseded, previous_index, race_index,
                                        _orphan_icons(out_dir, files)),
        "orphan_icons": _orphan_icons(out_dir, files),
        "missing": sorted(missing, key=lambda item: int(item.get("race_id") or 0)),
        "warnings": warnings,
    }
    summary = {}
    for text in warnings:
        key = text.split(" ", 2)[-1][:60]
        summary[key] = summary.get(key, 0) + 1
    section["warnings_summary"] = dict(sorted(summary.items(), key=lambda kv: -kv[1])[:20])
    if unknown:
        section["unknown"] = {
            "count": len(unknown),
            "sample": unknown[:50],
            "note": "图鉴名称没有 [灵初]/[神运] 前缀、也不是两代本体/皮肤/形态的条目，一律跳过，不猜时代",
        }
    total_avatar = sum(bucket.get("avatar", 0) for bucket in stats.values())
    target_results = {}
    for race_id in (7532, 7605, 6705, 6874, 6984):
        row = face_map.lookup(rows, race_id)
        if not row:
            continue
        rel = (race_index or {}).get(str(race_id))
        target_results[str(race_id)] = {"name": row["name"], "face_id": row["face_id"],
                                        "show_face_id": row["show_face_id"],
                                        "resource": row["resource"],
                                        "face_id_source": row["face_id_source"],
                                        "rel": rel, "exported": bool(rel)}
    section["totals"] = {
        "candidates": len(rows),
        "with_resource": sum(len(entry["races"]) for entry in plan),
        "unique_resources": len(plan),
        "avatar": total_avatar,
        "unique_icons": len(files),
        "missing": sum(bucket.get("missing", 0) for bucket in stats.values()),
        "unsupported": sum(bucket.get("unsupported", 0) for bucket in stats.values()),
        "reused": sum(bucket.get("reused", 0) for bucket in stats.values()),
        "failed_this_run": failures,
        "status_reason": ("全部候选都有可用头像" if not failures else
                          "%d 个候选确实没有可用头像（见 missing：下载 404 或该资源没有 _A 符号），"
                          "其余已导出" % failures),
        "note": "avatar = 索引条数（可显示的 raceId）；unique_icons = PNG 份数；poster 另计，见 peticon.posters",
        "named_targets": target_results,
    }
    log("真实头像 %d 条索引 / %d 份 PNG（灵初索引 %d、神运索引 %d）；缺条目 %d、不支持 %d、复用 %d"
        % (total_avatar, len(files),
           stats.get("lingchu", {}).get("avatar", 0),
           stats.get("shenyun", {}).get("avatar", 0),
           section["totals"]["missing"], section["totals"]["unsupported"],
           section["totals"]["reused"]))
    return section


def merge_into_manifest(out_dir, section):
    """把头像段合并进 manifest.json：覆盖头像相关键，保留 poster 段与 UI 段（原子写）。"""
    path = os.path.join(out_dir, "manifest.json")
    if not os.path.exists(path):
        raise AvatarError("找不到 %s；请先运行 python tools/fetch_official_ui.py --out %s"
                          % (path, out_dir))
    try:
        with open(path, encoding="utf-8") as stream:
            manifest = json.load(stream)
    except ValueError as exc:
        raise AvatarError("已有 manifest.json 不是有效 JSON（%s）" % exc)
    posters = _posters_section(out_dir)
    section = dict(section)
    if posters:
        section["posters"] = posters
    manifest["peticon"] = section
    ui.write_if_changed(path, json.dumps(manifest, ensure_ascii=False, indent=2,
                                         sort_keys=True).encode("utf-8"))
    return path


# ------------------------------------------------------------------ 报告（不写产物）


def face_map_report(sources):
    """纯报告：候选 → 官方 faceId 映射的汇总（`--report-only` 用，不下载不渲染）。"""
    rows = _map_rows(sources)
    groups = face_map.group_rows_by_resource(rows)
    report = {
        "candidates": len(rows),
        "unique_resources": len(groups),
        "by_era_role": {},
        "face_id_sources": face_map.face_id_report(rows),
        "renamed": [row for row in rows if row["show_face_id"] != row["face_id"]],
        "shared": [{"resource": group["resource"],
                    "race_ids": sorted(race["race_id"] for race in group["races"])}
                   for group in groups if len(group["races"]) > 1],
        "skin_table": dict(sources.get("skin_table") or {}),
        "named_targets": {},
    }
    for row in rows:
        key = "%s/%s" % (row.get("era"), row.get("role"))
        bucket = report["by_era_role"].setdefault(key, {"candidates": 0, "renamed": 0})
        bucket["candidates"] += 1
        if row["show_face_id"] != row["face_id"]:
            bucket["renamed"] += 1
    for race_id in (7532, 7605, 6705, 6874, 6984):
        row = face_map.lookup(rows, race_id)
        if row:
            report["named_targets"][str(race_id)] = row
    return report


# ------------------------------------------------------------------ 命令行


def _parse_only(text):
    """`--only 7560,6855` → [7560, 6855]；空返回 None。"""
    if not text:
        return None
    values = []
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        try:
            values.append(int(part))
        except ValueError:
            raise AvatarError("--only 里有不是整数的 raceId：%s" % part)
    return values or None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="导出灵初/神运真实透明头像（Flash peticon 的 FORMATION/FANG 符号 Sprite → PNG）")
    parser.add_argument("--out", default=os.path.join("web", "assets", "official"),
                        help="输出目录（通常 web/assets/official）")
    parser.add_argument("--cache", default="cache", help="官方 SWF 缓存目录（默认 cache）")
    parser.add_argument("--ffdec", dest="ffdec_dir", default=None,
                        help="便携版 FFDec 目录（含 ffdec.jar，通常 tmp/ffdec）；不给则只出计划")
    parser.add_argument("--refresh", action="store_true", help="忽略缓存，重新下载 SWF")
    parser.add_argument("--force", action="store_true", help="忽略已有产物，全部重新渲染")
    parser.add_argument("--limit", type=int, default=None, help="只处理前 N 份资源（调试用）")
    parser.add_argument("--only", default=None,
                        help="只处理这些 raceId（逗号分隔，调试/定点重跑用）")
    parser.add_argument("--dry-run", action="store_true", help="只出计划，不下载不渲染不写文件")
    parser.add_argument("--report-only", dest="report_only", action="store_true",
                        help="只打印官方 faceId 映射汇总，不下载不渲染不写文件")
    parser.add_argument("--no-preflight", dest="preflight", action="store_false",
                        help="跳过门禁样本（不推荐）")
    parser.add_argument("--probe", dest="probe", action="store_true",
                        help="先用 HEAD 探测客户端真实 URL（存在性判定；默认不探，"
                             "直接下载，404 也算证明）")
    parser.add_argument("--padding", type=int, default=0, help="裁切后四周留白像素（默认 0）")
    parser.add_argument("--render-scale", dest="render_scale", type=int, default=RENDER_SCALE,
                        help="渲染倍数（FFDec -zoom，默认 %d：60×60 设计框 → 约 %d×%d）"
                             % (RENDER_SCALE, 60 * RENDER_SCALE, 60 * RENDER_SCALE))
    parser.add_argument("--delay", type=float, default=0.8, help="每次下载前的等待秒数（限速）")
    parser.add_argument("--jobs", type=int, default=1,
                        help="并发路数（默认 1=串行；4–6 能把两小时压到 20 分钟量级）")
    parser.add_argument("--probe-delay", type=float, default=PROBE_DELAY,
                        help="每次 HEAD 探测之间的等待秒数")
    parser.add_argument("--retries", type=int, default=3, help="下载重试次数")
    parser.add_argument("--ffdec-timeout", type=int, default=FFDEC_TIMEOUT,
                        help="单次 FFDec 调用的超时秒数（默认 180）")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    log = (lambda *a, **k: None) if args.quiet else (lambda msg: print(msg, flush=True))

    try:
        if args.report_only:
            sources = load_sources_cached(args.cache, log=log)
            _attach_skin_index(sources, args.cache, log=log)
            report = face_map_report(sources)
            print(json.dumps(report, ensure_ascii=False, indent=1))
            return 0
        probe = None
        if args.probe:
            def probe(url, _delay=args.probe_delay):
                return http_head_probe(url, delay=_delay)
        section = export_avatars(args.out, cache_dir=args.cache, ffdec_dir=args.ffdec_dir,
                                 limit=args.limit, dry_run=args.dry_run, refresh=args.refresh,
                                 padding=args.padding, delay=args.delay, retries=args.retries,
                                 timeout=args.ffdec_timeout, force=args.force,
                                 preflight=args.preflight, probe=probe,
                                 jobs=args.jobs, render_scale=args.render_scale,
                                 only=_parse_only(args.only), log=log)
        if args.dry_run:
            log("（--dry-run：只出计划，未写 manifest）")
            return 0
        path = merge_into_manifest(args.out, section)
    except (AvatarError, ui.AssetError, peticon.PetIconError, face_map.FaceMapError) as exc:
        print("导出失败：%s" % exc, file=sys.stderr)
        return 1
    log("真实头像段落已写入 %s" % path)
    totals = section.get("totals") or {}
    print("完成：真实透明头像 %d 条索引 / %d 份 PNG（灵初 %d、神运 %d）；"
          "缺条目 %d、不支持 %d、复用 %d；poster 另计"
          % (totals.get("avatar", 0), totals.get("unique_icons", 0),
             section["stats"].get("lingchu", {}).get("avatar", 0),
             section["stats"].get("shenyun", {}).get("avatar", 0),
             totals.get("missing", 0), totals.get("unsupported", 0),
             totals.get("reused", 0)))
    for race_id, info in sorted((totals.get("named_targets") or {}).items()):
        print("  点名目标 %s %s → face_id %s / %s（%s）"
              % (race_id, info["name"], info["show_face_id"], info["resource"],
                 "已导出" if info["exported"] else "未导出"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
