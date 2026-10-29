"""导出奥奇传说 Flash 客户端官方静态资源到 `web/assets/official/`（共用图标 + 布阵界面皮肤）。

只走官方 **Flash 客户端** CDN（`https://aoqi.100bt.com/play/`）：
- 代码/服务资源是 `<路径>~<版本>.swf`；
- **FairyGUI UI 包是 `<路径>.fui`（描述）与 `<路径>@res.fui`（图集），不带版本号**；
  清单里的 `…@res` 条目按 `~版本.swf` 取会 404（t1 调研结论，见
  `docs/research/2026-10-28-官方前端静态资源可行性.md` 第 3 节）。

两条都不涉及 H5 网站、页面立绘或图床。**主人口径（2026-10-28 再次明确）：凡名称或资源路径含
「H5」（不区分大小写）的一律不使用，即使它随 Flash 包发布也不例外**——这类条目直接跳过，历史产物
在每次导出时清掉，职业页 48（官方美术 `幻元通灵H5`）在 manifest 里记为主人要求禁用，前端改文字降级。

用法：
    python tools/fetch_official_ui.py --out web/assets/official
    python tools/fetch_official_ui.py --out web/assets/official --refresh   # 强制重新下载

产物：attr/*.png、job/*.png、petmark/*.png、ui/v3/*.png、manifest.json、README.md。
"""

import argparse
import hashlib
import io
import json
import os
import re
import struct
import sys
import time
import zipfile
import xml.etree.ElementTree as ET

BASE = "https://aoqi.100bt.com/play/"
GENERATOR = "tools/fetch_official_ui.py"
SCHEMA = 1

# 允许 `python tools/fetch_official_ui.py` 直接运行（仓库根目录不在 sys.path 时补上）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
_TOOLS = os.path.dirname(os.path.abspath(__file__))
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

# 需要导出的 FairyGUI 包（描述 + 图集）；版本号来自 versiondata 清单，仅用于记录与追溯
# 只导出被单独核对通过的 v3 布阵界面皮肤；common/icon 三包已按主人口径停用（见 DISABLED_COMMON_ICON）。
PACKAGES = [
    {"key": "ui_v3", "path": "formationpanelv3/formationpanelv3_res", "target": "ui/v3"},
]

# v3 布阵界面里设计用到的元素（图片 id → 说明），id 来自官方 package.xml（见 t1 调研第 9 节）
V3_PICKS = [
    ("i7q32", "bg"),                 # 1500×640 布阵界面底图
    ("i7q358", "阵型暗框"),           # 105×105 空格占位
    ("i7q359", "原色框"),             # 113×113 选中/原色格框
    ("i7q35l", "绿外框"),             # 105×105
    ("i7q35m", "红外框"),             # 105×105
    ("i7q35n", "粉紫外框"),           # 105×105
    ("ir5p68v", "原色75x75头像框"),    # 83×83 头像框
    ("lz0o6an", "椭圆-606"),          # 73×73 头像底
    ("i7q31b", "属性底框"),            # 26×26 属性/职业小标底
    ("i7q3e", "X"),                   # 41×41 禁用遮罩（半透明叉）
    ("dtzw6ds", "组-80-拷贝"),         # 71×21 名字条
    ("i7q33a", "圆角矩形_879_拷贝_3"),  # 126×147 列表卡片底
    ("i7q33b", "圆角矩形_879_拷贝_2"),  # 118×139 列表卡片底（小）
    ("n1t76ci", "职业off"),
    ("n1t76cj", "职业on"),
    ("n1t76cf", "属性off"),
    ("n1t76cg", "属性on"),
    ("n1t76cr", "通灵师off"),
    ("n1t76cs", "通灵师on"),
    ("hajy69k", "品质红"),
    ("hajy69m", "品质深蓝"),
    ("hajy69n", "品质粉紫"),
    ("hajy69o", "品质绿"),
]

# 官方 `JobIcon` 组件（common/icon/jobicon 包内的 11eo50.xml）里控制器的页名；
# 页号 40–48 是「多职业组合」，不是 JobTypeConfigXML 的职业 id（t1 调研第 6 节）
# 主人明确口径：凡名称或资源路径含 H5（不区分大小写）的一律禁用，即使随 Flash 包发布也不例外。
# 注意：这里只针对「资源语义」的 H5 命名/专用资源，与网页 <h5> 标题、HTML5 技术术语无关。
H5_PATTERN = re.compile(r"h5", re.IGNORECASE)
H5_POLICY = ("主人要求：H5 命名或 H5 专用资源一律禁用（即使随 Flash 包发布）；"
             "命中名称或资源路径的条目跳过并从产物中清除")
# 官方 JobIcon 控制器页 48 的美术叫「幻元通灵H5」→ 禁用；前端按设计改成文字降级
H5_DISABLED_JOB_PAGES = {"48": "幻元通灵H5"}


def is_h5_resource(name, path=""):
    """资源名或资源路径里含 H5（不区分大小写）→ True（主人口径：一律不用）。"""
    return bool(H5_PATTERN.search(name or "")) or bool(H5_PATTERN.search(path or ""))


def cleanup_h5_files(out_dir):
    """删掉输出目录里历史遗留的 H5 命名文件；返回删除的相对路径列表（幂等）。"""
    removed = []
    for root, _dirs, names in os.walk(out_dir):
        for name in names:
            if not H5_PATTERN.search(name):
                continue
            full = os.path.join(root, name)
            try:
                os.remove(full)
            except OSError:
                continue
            removed.append(os.path.relpath(full, out_dir).replace("\\", "/"))
    return sorted(removed)


JOB_PAGE_NAMES = {
    "40": "超级英雄_神召唤师",
    "41": "神召唤师_元素师",
    "42": "超级英雄_元素师",
    "43": "通灵师_元素师",
    "44": "赋能师_通灵师",
    "45": "天觉者",
    "46": "赋能师_神召唤师",
    "47": "幻元师",
    "48": "通灵师_幻元师",
}

FORMAT_MAGIC = [
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpg"),
    (b"GIF8", "gif"),
    (b"PK\x03\x04", "zip"),
    (b"FWS", "swf"),
    (b"CWS", "swf"),
    (b"ZWS", "swf"),
]


# 主人口径（2026-10-28 二次确认）：`common/icon/jobicon`、`common/icon/attributeicon` 是 **H5 端美术**，
# 不是 Flash 布阵面板画的那套（t11 在面板 ABC 里查不到这些路径；面板用的是
# `interact/petattribute_res` 的 jobtype_res/racetype_res 矢量帧）。`common/icon/petmark`
# 同属这一族、无法证明是 Flash 原生美术，按同口径一并停用。停用后不再导出、并清理历史产物。
DISABLED_COMMON_ICON = {
    "attr": {
        "path": "common/icon/attributeicon",
        "reason": "common/icon 是 H5 端美术，Flash 布阵面板不读它（t11 证据）",
        "flash_native_source": "interact/petattribute_res 的 mmo.interacthelper.racetype_res（28 帧）",
    },
    "job": {
        "path": "common/icon/jobicon",
        "reason": "common/icon 是 H5 端美术，Flash 布阵面板不读它（t11 证据）",
        "flash_native_source": "interact/petattribute_res 的 mmo.interacthelper.jobtype_res（48 帧，帧标签 j<职业名>）",
    },
    "petmark": {
        "path": "common/icon/petmark",
        "reason": "与 jobicon/attributeicon 同族，无法证明是 Flash 原生美术（主人口径：无法证明就不用）",
        "flash_native_source": "未定位（peticon/petera_res 3 帧疑似纪元角标，未验证）",
    },
}


def _flash_native_files(out_dir):
    """读 manifest 里 flash_native 已导出的文件（这些是**真·Flash 原生**图标，不能当 H5 清掉）。"""
    path = os.path.join(out_dir, "manifest.json")
    if not os.path.exists(path):
        return set()
    try:
        with open(path, "r", encoding="utf-8") as stream:
            manifest = json.load(stream)
    except ValueError:
        return set()
    section = manifest.get("flash_native") if isinstance(manifest, dict) else None
    files = (section or {}).get("files") or {}
    return set(files)


def cleanup_disabled_common_icon(out_dir):
    """删掉历史导出的 common/icon 产物；**放过 flash_native 段里登记的原生图标**（幂等）。"""
    keep = _flash_native_files(out_dir)
    removed = []
    for key, spec in DISABLED_COMMON_ICON.items():
        folder = {"attr": "attr", "job": "job", "petmark": "petmark"}[key]
        full = os.path.join(out_dir, folder)
        if not os.path.isdir(full):
            continue
        for name in sorted(os.listdir(full)):
            path = os.path.join(full, name)
            if not os.path.isfile(path):
                continue
            rel = "%s/%s" % (folder, name)
            if rel in keep:
                continue
            try:
                os.remove(path)
            except OSError:
                continue
            removed.append(rel)
        if not keep:
            try:
                os.rmdir(full)
            except OSError:
                pass
    return sorted(removed)


class AssetError(Exception):
    """导出失败；消息一律中文，带具体资源与原因。"""


# ------------------------------------------------------------------ 基础工具


def sha256_of(data):
    return hashlib.sha256(data).hexdigest()


def detect_format(data):
    """按文件魔数判真实格式；扩展名不可信（官方包里就有扩展名与内容不一致的情况）。"""
    for magic, name in FORMAT_MAGIC:
        if data.startswith(magic):
            return name
    return "unknown"


def png_size(data):
    """读 PNG 的宽高（IHDR）；不是 PNG 返回 None。"""
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) < 24:
        return None
    width, height = struct.unpack_from(">II", data, 16)
    return width, height


def safe_name(name):
    """把官方资源名变成安全的文件名：只清 Windows 非法字符与首尾空白，中文保留。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip().strip(".")
    return cleaned or "未命名"


def atomic_write(path, data):
    """先写 `.tmp` 再 `os.replace`，避免半截文件。"""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as stream:
        stream.write(data)
    os.replace(tmp, path)


def write_if_changed(path, data):
    """内容没变就不动文件（重复运行不产生无意义改动）；返回是否写入。"""
    if os.path.exists(path):
        with open(path, "rb") as stream:
            if stream.read() == data:
                return False
    atomic_write(path, data)
    return True


def http_fetch(url, session=None, timeout=15, retries=3, delay=0.8, sleep=time.sleep, log=None):
    """带 UA、超时、重试与限速的单次下载；返回 bytes。失败抛中文 AssetError。"""
    import requests

    from aoqi_client.resources import UA

    session = session or requests.Session()
    last = None
    for attempt in range(retries + 1):
        if attempt:
            pause = min(2 ** (attempt - 1), 4)
            if log:
                log("    重试第 %d 次（等待 %d 秒）：%s" % (attempt, pause, url))
            sleep(pause)
        if delay:
            sleep(delay)  # 串行限速：每次请求前都等，绝不并发
        try:
            response = session.get(url, timeout=timeout, headers={"User-Agent": UA})
            if response.status_code != 200:
                raise AssetError("HTTP %d" % response.status_code)
            return response.content
        except AssetError as exc:
            last = exc
        except Exception as exc:  # requests 的网络异常统一成中文
            last = AssetError("%s: %s" % (type(exc).__name__, exc))
    raise AssetError("下载失败：%s（%s）" % (url, last))


# ------------------------------------------------------------------ 官方清单


def fetch_manifest(fetch, log=print):
    """取 start.xml 与 versiondata，返回 {start_version, overrides, manifest, urls}。"""
    stamp = int(time.time() * 1000)
    start_url = "%sstart~%d.xml" % (BASE, stamp)
    try:
        start_bytes = fetch(start_url)
    except AssetError as exc:
        raise AssetError("取资源版本清单失败（start.xml）：%s" % exc)
    try:
        text = start_bytes.decode("utf-8", "replace").lstrip("\ufeff \r\n\t")
        root = ET.fromstring(text)
    except Exception as exc:
        raise AssetError("start.xml 解析失败：%s" % exc)
    version = (root.findtext("v") or "").strip()
    if not version:
        raise AssetError("start.xml 缺少版本号 <v>")
    overrides = {f.get("n"): f.get("v") for f in root.iter("f") if f.get("n") and f.get("v")}
    versiondata_url = "%sversiondata~%s.swf" % (BASE, version)
    try:
        from aoqi_client.resources import parse_versiondata
        manifest = parse_versiondata(fetch(versiondata_url))
    except AssetError:
        raise
    except Exception as exc:
        raise AssetError("versiondata 解析失败：%s" % exc)
    log("官方清单版本 %s（热更新覆盖 %d 项，清单 %d 条）" % (version, len(overrides), len(manifest)))
    return {"start_version": version, "overrides": overrides, "manifest": manifest,
            "start_url": start_url, "versiondata_url": versiondata_url}


def resolve_version(info, path):
    """清单/热更里的版本号；两处都没有返回 None（不猜）。"""
    return info["overrides"].get(path) or info["manifest"].get(path)


# ------------------------------------------------------------------ FairyGUI 包


def read_zip(data, label):
    """校验 ZIP 魔数并解析；不合法抛中文错误（CDN 偶尔返回 200 的 HTML 错误页）。"""
    if detect_format(data) != "zip":
        raise AssetError("%s 不是 ZIP（实际格式 %s，前 8 字节 %r）"
                         % (label, detect_format(data), data[:8]))
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise AssetError("%s 的 ZIP 结构损坏：%s" % (label, exc))


def parse_package_xml(archive, label):
    """读 FairyGUI 包的 package.xml → (原始 bytes, {id: {kind,name,path,size}})。"""
    try:
        raw = archive.read("package.xml")
    except KeyError:
        raise AssetError("%s 缺少 package.xml（不是 FairyGUI 资源包）" % label)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise AssetError("%s 的 package.xml 不是有效 XML：%s" % (label, exc))
    items = {}
    for node in root.iter():
        if node.tag not in ("component", "image", "font", "movieclip", "atlas", "sound"):
            continue
        item_id = node.get("id")
        if not item_id:
            continue
        items[item_id] = {"kind": node.tag, "name": node.get("name") or item_id,
                          "path": node.get("path") or "", "size": node.get("size") or ""}
    if not items:
        raise AssetError("%s 的 package.xml 里没有任何资源条目" % label)
    return raw, items


def component_images(archive, items, component_id, label):
    """解析组件 XML 里 `<image src=...><gearDisplay pages=...>` → {页码: 图片名}。

    官方 `JobIcon`/`AttributeIcon` 就是靠控制器页号选图，前端必须按页号查而不是按 id 拼。
    """
    try:
        text = archive.read(component_id + ".xml").decode("utf-8", "replace")
    except KeyError:
        raise AssetError("%s 缺少组件 %s.xml（无法建立页号映射）" % (label, component_id))
    pages = {}
    pattern = re.compile(r'<image\b[^>]*src="([^"]+)"[^>]*>\s*<gearDisplay[^>]*pages="([^"]*)"')
    for src, page_list in pattern.findall(text):
        name = items.get(src, {}).get("name")
        if not name:
            continue
        for page in page_list.split(","):
            page = page.strip()
            if page.isdigit():
                pages.setdefault(page, name)
    if not pages:
        raise AssetError("%s 的组件 %s 里没有可用的页号映射" % (label, component_id))
    return pages


def collect_images(archive, items, picks=None, skipped=None):
    """从图集包里取图片条目 → [{id, name, data, format, size}]。

    picks 为 None 时导出全部 image；否则只导出 [(id, 输出名)] 里点名的条目。
    **名称或资源路径含 H5 的条目一律跳过**（主人口径），跳过的条目追加进 `skipped`。
    """
    wanted = None
    if picks is not None:
        wanted = {item_id: out_name for item_id, out_name in picks}
    out = []
    for item_id, meta in sorted(items.items()):
        if meta["kind"] != "image":
            continue
        if wanted is not None and item_id not in wanted:
            continue
        if is_h5_resource(meta["name"], meta.get("path")):
            if skipped is not None:
                skipped.append({"id": item_id, "name": meta["name"],
                                "path": meta.get("path") or "", "reason": H5_POLICY})
            continue
        try:
            data = archive.read(item_id + ".png")
        except KeyError:
            # 官方导出工具偶尔不写扩展名或写别的扩展名，按 id 前缀找一次
            candidates = [n for n in archive.namelist() if os.path.splitext(n)[0] == item_id]
            if not candidates:
                raise AssetError("图集里找不到图片 %s（%s）" % (item_id, meta["name"]))
            data = archive.read(candidates[0])
        fmt = detect_format(data)
        if fmt not in ("png", "jpg", "gif"):
            raise AssetError("图片 %s（%s）的实际格式是 %s，不是位图" % (item_id, meta["name"], fmt))
        out.append({"id": item_id, "name": wanted[item_id] if wanted else meta["name"],
                    "official_name": meta["name"], "data": data, "format": fmt,
                    "size": png_size(data) if fmt == "png" else None,
                    "declared_size": meta["size"]})
    if wanted is not None:
        missing = [item_id for item_id in wanted if item_id not in {item["id"] for item in out}]
        if missing:
            raise AssetError("官方包缺少点名要导出的图片 id：%s" % "、".join(sorted(missing)))
    return out


# ------------------------------------------------------------------ 主流程


def export(ui_fetch, out_dir, info, log=print, readme=True):
    """导出全部共用资源并写 manifest；返回 manifest dict。

    `ui_fetch(url)` 是可注入的下载函数（测试用假实现，不联网）。
    """
    os.makedirs(out_dir, exist_ok=True)
    files = {}
    packages = []
    warnings = []
    maps = {"ui": {}, "job_pages": {}, "attr_pages": {}, "job_pages_disabled": {}}
    generated_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    h5_skipped = []
    # 先清历史产物：只跳过新导出、让旧文件留着等于没禁
    h5_removed = cleanup_h5_files(out_dir)
    # common/icon 那批 H5 美术整体停用：历史目录一并清掉（重跑也不会回来）
    common_icon_removed = cleanup_disabled_common_icon(out_dir)
    for rel in common_icon_removed:
        log("  清除 H5 美术 %s" % rel)
    for rel in h5_removed:
        log("  清除 H5 命名资源 %s" % rel)

    for spec in PACKAGES:
        path = spec["path"]
        desc_url = BASE + path + ".fui"
        atlas_url = BASE + path + "@res.fui"
        log("下载 %s" % desc_url)
        try:
            desc_bytes = ui_fetch(desc_url)
            log("下载 %s" % atlas_url)
            atlas_bytes = ui_fetch(atlas_url)
        except AssetError as exc:
            raise AssetError("包 %s 下载失败：%s" % (path, exc))
        desc_zip = read_zip(desc_bytes, path + ".fui")
        atlas_zip = read_zip(atlas_bytes, path + "@res.fui")
        desc_xml, items = parse_package_xml(desc_zip, path + ".fui")
        picks = V3_PICKS if spec["key"] == "ui_v3" else None
        images = collect_images(atlas_zip, items, picks, skipped=h5_skipped)

        for image in images:
            rel = "%s/%s.%s" % (spec["target"], safe_name(image["name"]), image["format"])
            dest = os.path.join(out_dir, *rel.split("/"))
            changed = write_if_changed(dest, image["data"])
            entry = {
                "sha256": sha256_of(image["data"]),
                "bytes": len(image["data"]),
                "format": image["format"],
                "package": path,
                "official_name": image["official_name"],
                "source_url": atlas_url,
                "declared_size": image["declared_size"],
            }
            if image["size"]:
                entry["width"], entry["height"] = image["size"]
            if changed:
                entry["written_at"] = generated_at
            files[rel] = entry
            bucket = {"attr": "attr", "job": "job", "petmark": "petmark", "ui_v3": "ui"}[spec["key"]]
            maps[bucket][image["official_name"]] = rel
            log("  %-46s %s%s" % (rel, image["format"], "" if changed else "（未变化，跳过写入）"))

        packages.append({
            "key": spec["key"],
            "path": path,
            "version": resolve_version(info, path),
            "desc_url": desc_url, "desc_bytes": len(desc_bytes), "desc_sha256": sha256_of(desc_bytes),
            "atlas_url": atlas_url, "atlas_bytes": len(atlas_bytes),
            "atlas_sha256": sha256_of(atlas_bytes),
            "resource_count": len(items), "exported_images": len(images),
        })
        if spec["key"] == "ui_v3":
            # 组件 XML 也留下（布局证据；web 端不用，但报告与后续实现要查）
            for comp_id, label in (("i7q30", "FormationPanel"),):
                try:
                    xml_bytes = desc_zip.read(comp_id + ".xml")
                except KeyError:
                    warnings.append("v3 包缺少组件 %s.xml" % comp_id)
                    continue
                rel = "ui/v3/layout/%s.xml" % label
                files[rel] = {"sha256": sha256_of(xml_bytes), "bytes": len(xml_bytes),
                              "format": "xml", "package": path, "official_name": comp_id,
                              "source_url": desc_url}
                write_if_changed(os.path.join(out_dir, *rel.split("/")), xml_bytes)

    manifest = {
        "schema": SCHEMA,
        "generator": GENERATOR,
        "generated_at": generated_at,
        "source": {
            "base": BASE,
            "kind": "flash-cdn",
            "start_version": info["start_version"],
            "start_url": info["start_url"],
            "versiondata_url": info["versiondata_url"],
        },
        "packages": packages,
        "files": dict(sorted(files.items())),
        "maps": maps,
        "missing": [],
        "warnings": warnings,
        # 主人口径：common/icon 是 H5 端美术，整族停用；记录禁用原因、Flash 原生替代来源、清掉了哪些文件
        "common_icon_disabled": {
            "policy": "主人口径（2026-10-28）：common/icon 的 jobicon/attributeicon（及同族 petmark）"
                      "是 H5 端美术，不是 Flash 布阵面板实际绘制的那套，一律不用",
            "packages": {key: dict(spec) for key, spec in DISABLED_COMMON_ICON.items()},
            "removed": common_icon_removed,
            "flash_native_status": "待渲染（见 tools/fetch_flash_native_icons.py 与 t11 报告）",
        },
        # 主人口径：H5 命名/专用资源一律禁用；这里记录跳过了哪些、清了哪些、哪一页改文字降级
        "h5_policy": {
            "banned": True,
            "rule": H5_POLICY,
            "scope": "资源名称与资源路径（不区分大小写）；不涉及网页 <h5> 标题或 HTML5 技术术语",
            "skipped": h5_skipped,
            "removed": h5_removed,
            "job_pages_disabled": dict(sorted(maps["job_pages_disabled"].items())),
        },
    }
    return manifest


def write_manifest(out_dir, manifest):
    """写 manifest.json；已有 `peticon` / `flash_native` 段落（其他工具产出）原样保留，避免互相覆盖。"""
    path = os.path.join(out_dir, "manifest.json")
    merged = dict(manifest)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as stream:
                snapshot = json.load(stream)
        except ValueError:
            snapshot = {}
        if isinstance(snapshot, dict) and snapshot.get("flash_native") and "flash_native" not in merged:
            merged["flash_native"] = snapshot["flash_native"]
    if "peticon" not in merged and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as stream:
                existing = json.load(stream)
        except ValueError:
            existing = {}
        if isinstance(existing, dict) and existing.get("peticon"):
            kept = dict(existing["peticon"])
            kept["note"] = ("该段落来自上一次 tools/fetch_peticon.py 的运行，未随本次 UI 导出刷新；"
                            "要更新请重新运行 fetch_peticon.py")
            merged["peticon"] = kept
    data = json.dumps(merged, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    write_if_changed(path, data)
    return path


README = """# 官方静态资源（离线自用）

本目录由 `tools/fetch_official_ui.py` 从**奥奇传说 Flash 客户端官方 CDN**
（`https://aoqi.100bt.com/play/`）导出，供本机前端页面离线使用。

## 版权与用途

- 资源版权归**百田 / 奥奇传说**所有；这里只做本机自用（同一游戏的数据工具界面），
  **不对外分发、不用于商业用途、不重新发布**。
- 全部来源都是 Flash 客户端的 FairyGUI 资源包（`*.fui` / `*@res.fui`），
  **没有使用 H5 官网、页面立绘或图床**。逐文件的来源 URL 与 SHA-256 见 `manifest.json`。

## 关于 H5 命名/专用资源（一律禁用）

按主人要求：**凡名称或资源路径含「H5」（不区分大小写）的一律不使用**，即使它随 Flash 包发布也不例外。
这类条目在导出时直接跳过，历史产物每次导出都会清掉，`manifest.json` 的 `h5_policy` 里逐条记录。
（这一条只针对资源命名，与网页 `<h5>` 标题、HTML5 技术术语无关。）

## 关于 `common/icon` 三包（**整族停用**，2026-10-28）

`common/icon/jobicon`、`common/icon/attributeicon`、`common/icon/petmark` 是**H5 端美术**，
不是 Flash 布阵面板实际绘制的那套（t11 在面板 ABC 里查不到这些路径；面板画的是
`interact/petattribute_res` 里 `jobtype_res` / `racetype_res` 的**矢量帧**）。
按主人口径这三包**一律不用**：不再导出，本目录里旧的那批已被删掉，
`manifest.json` 的 `common_icon_disabled` 记原因与「Flash 原生替代来源」。

## 目录

| 目录 | 内容 |
|---|---|
| `ui/v3/` | 最新布阵界面（formationpanelv3）的底图、格框、头像框、筛选开关、品质色底 + 1 份布局 XML；**已单独逐张核对过**，保留 |
| `job/` | **Flash 原生职业图标**（`tools/fetch_flash_native_icons.py` 生成）：从 `interact/petattribute_res` 的 `jobtype_res` 按帧标签导出，文件名就是帧标签去掉前缀 `j`（`神速`、`神攻`、`超级英雄_元素师`…共 30 张，透明 PNG） |
| `attr/` | **Flash 原生属性图标**：`racetype_res` 帧 21–28 导出（`神草`、`神水`…`神幻` 共 8 张，透明 PNG） |
| `peticon/` | 精灵立绘 `peticon/<raceId>.jpg`（`tools/fetch_peticon.py` 生成，详见其 README） |
| `flash_native_icons.json` | 原生图标的导出记录：来源 URL/版本/SHA-256、逐帧 sprite+帧号+帧标签、渲染器（便携版 FFDec）版本与 zip 的 SHA-256 |

> 已停用、本目录**不存在**：`petmark/`（H5 美术）。`job/`、`attr/` 现在是**真·Flash 原生**矢量渲染产物
> （便携版 JPEXS FFDec 26.4.0 离线渲染 + 透明裁剪），不再是原来的 H5 美术。

## 重新生成

```bash
python tools/fetch_official_ui.py --out web/assets/official                        # v3 皮肤（沿用 cache/）
python tools/fetch_flash_native_icons.py --out web/assets/official --ffdec tmp/ffdec  # 原生职业/属性图标
python tools/fetch_peticon.py --out web/assets/official                            # 精灵立绘（灵初 / 神运）
```

便携版渲染器只放 `tmp/ffdec/`（zip 与 SHA-256 见 `flash_native_icons.json`），不安装、不改 PATH；
不带 `--ffdec` 时工具只产出计划并标 `blocked`，**不会写出假图**。

`manifest.json` 缺失或读不出来时，前端按设计走 CSS 兜底（`web/js/assets.js`）。
"""


def write_readme(out_dir):
    path = os.path.join(out_dir, "README.md")
    write_if_changed(path, README.encode("utf-8"))
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description="导出官方 Flash 静态资源（共用图标 + 布阵皮肤）")
    parser.add_argument("--out", default=os.path.join("web", "assets", "official"),
                        help="输出目录（默认 web/assets/official）")
    parser.add_argument("--cache", default="cache", help="本地缓存目录（默认 cache）")
    parser.add_argument("--refresh", action="store_true", help="忽略缓存，强制重新下载")
    parser.add_argument("--delay", type=float, default=0.8, help="每次请求前的等待秒数（默认 0.8）")
    parser.add_argument("--timeout", type=float, default=15.0, help="单次请求超时秒数（默认 15）")
    parser.add_argument("--retries", type=int, default=3, help="失败重试次数（默认 3）")
    parser.add_argument("--quiet", action="store_true", help="少打印")
    args = parser.parse_args(argv)
    log = (lambda *a: None) if args.quiet else (lambda msg: print(msg, flush=True))

    from aoqi_client.resources import Downloader

    downloader = Downloader(args.cache, delay=args.delay, retries=args.retries,
                            refresh=args.refresh)

    def ui_fetch(url):
        # 走 aoqi_client 的缓存下载器：带 UA、超时、重试、限速、原子写缓存
        try:
            return downloader.get_bytes(url)
        except Exception as exc:
            raise AssetError("%s（%s）" % (type(exc).__name__, exc))

    try:
        info = fetch_manifest(ui_fetch, log=log)
        manifest = export(ui_fetch, args.out, info, log=log)
        manifest_path = write_manifest(args.out, manifest)
        write_readme(args.out)
    except AssetError as exc:
        print("导出失败：%s" % exc, file=sys.stderr)
        return 1
    total = len(manifest["files"])
    total_bytes = sum(entry["bytes"] for entry in manifest["files"].values())
    log("完成：%d 个文件，%.1f KB；清单 %s" % (total, total_bytes / 1024.0, manifest_path))
    if manifest["warnings"]:
        for warning in manifest["warnings"]:
            log("警告：%s" % warning)
    return 0


if __name__ == "__main__":
    sys.exit(main())
