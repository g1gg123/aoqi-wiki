"""导出「灵初」「神运」两代精灵的**立绘海报**（`_L` 位图 → JPG），不是头像。

> 2026-10-28 分工调整：**头像改由 `tools/fetch_flash_avatars.py` 生成**（peticon 的 `_A` 矢量
> Sprite → 透明 PNG，写 `manifest.peticon.index/files`）。本工具只产立绘海报，写进
> `manifest.peticon.posters`，不再占用 `peticon.index`，也不计入头像数量。
> 原因见 `docs/research/2026-10-28-Flash真实头像导出验证.md`：主库 `peticon/peticon<id>` 里
> **没有任何头像符号**（`_A` 出现 0 次），只有 `_L` 立绘与体内 JPEG 位图。

范围（主人追加约束，优先于设计稿）：
- **只处理官方图鉴名称带 `[灵初]` 或 `[神运]` 前缀的本体**，再按官方映射扩展它们的
  皮肤（`groupRaceId` 链到本体）与自由切换形态（`MultipleFormPetConfig.FORM_CONF`）；
- 时代判不出来的一律记 `unknown` 跳过，**不批量处理更早时代**；
- 只用 Flash 客户端 CDN 的 `peticon/peticon<id>~<版本>.swf` / `peticon/split/tinypeticon<id>~<版本>.swf`，
  **不用 H5 官网、页面立绘、专用接口或图床**。

这条老路仍保留：SWF 体内有 `DefineBitsJPEG3/Lossless2` 位图时直接导出（`kind=poster`）；
没有位图时才退回 `tools/swf_shape_svg.py` 的保守矢量导出（绝大多数真实 peticon 解不出来）。

用法：
    python tools/fetch_peticon.py --out web/assets/official
    python tools/fetch_peticon.py --out web/assets/official --limit 20 --dry-run
"""

import argparse
import glob
import json
import os
import re
import sys
import time

_TOOLS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TOOLS)
for _path in (_ROOT, _TOOLS):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from fetch_official_ui import (AssetError, BASE, atomic_write, detect_format, http_fetch,  # noqa: E402
                               sha256_of, write_if_changed)
from swf_shape_svg import (ShapeError, UnsupportedShape, export_best_bitmap,  # noqa: E402
                           export_swf_to_svg)

# 时代判定：只看官方图鉴名称前缀（已核实的官方口径，见设计稿 §7.3）
ERA_PREFIXES = (("[灵初]", "lingchu"), ("[神运]", "shenyun"))
ERA_LABELS = {"lingchu": "灵初", "shenyun": "神运"}

CACHE_PATHS = {
    "interfaces": "library/interfaces",
    "dictionary": "pet/petdictionarydata",
    "dictionary_update": "pet/petdictionarydataupdate",
    "forms": "multipleformpet/multipleformpetservice",
    "petdata": "pet/petdataservice",
}

# `PetIconContainer.calcAvailableFaceId`：faceId ≥ 10000 且不在 `PetIconConfig.AVAILABLE_FACEID_AFTER10000`
# 里时，实际取 `faceId % 10000`（反汇编证据见 docs/research/2026-10-28-官方前端静态资源可行性.md §5.1）
SPECIAL_RES_FLAG = 10000


class PetIconError(AssetError):
    """精灵头像导出失败；消息中文。"""


# ------------------------------------------------------------------ 本地缓存


def latest_cached(cache_dir, path, prefer_version=None):
    """在本地缓存里找 `<path>~<版本>.swf`：优先清单版本，其次取版本号最大的那个。"""
    pattern = os.path.join(cache_dir, "play", *path.split("/")) + "~*.swf"
    candidates = sorted(glob.glob(pattern))
    if not candidates:
        return None, "本地缓存没有 %s" % path
    if prefer_version:
        target = "%s~%s.swf" % (pattern[:-len("~*.swf")], prefer_version)
        if target in candidates:
            return target, None
        return candidates[-1], "缓存里没有清单版本 %s，改用 %s" % (
            prefer_version, os.path.basename(candidates[-1]))
    return candidates[-1], None


def load_versiondata(cache_dir):
    """取本地最新的 versiondata 清单（没有就报中文错，提示先跑 client_main.py）。"""
    candidates = sorted(glob.glob(os.path.join(cache_dir, "play", "versiondata~*.swf")),
                        key=lambda name: re.sub(r"\D", "", os.path.basename(name)))
    if not candidates:
        raise PetIconError("本地缓存没有资源清单 versiondata~*.swf；"
                          "请先运行 python client_main.py（或 python client_main.py --refresh）")
    from aoqi_client.resources import parse_versiondata
    with open(candidates[-1], "rb") as stream:
        manifest = parse_versiondata(stream.read())
    return manifest, os.path.basename(candidates[-1])


def load_sources(cache_dir, log=print):
    """从本地缓存读图鉴 / 形态表 / 头像配置；缺哪个报哪个（不联网、不依赖 output/）。"""
    from aoqi_client import extract
    from aoqi_client.forms import load_form_conf

    manifest, manifest_name = load_versiondata(cache_dir)
    log("本地清单 %s（%d 条）" % (manifest_name, len(manifest)))
    files, notes = {}, []
    for key, path in CACHE_PATHS.items():
        version = manifest.get(path)
        target, note = latest_cached(cache_dir, path, prefer_version=version)
        if not target:
            raise PetIconError("本地缓存缺少 %s；请先运行 python client_main.py 补齐官方资源"
                              "（或加 --refresh）" % path)
        if note:
            notes.append("%s：%s" % (path, note))
        with open(target, "rb") as stream:
            files[key] = stream.read()

    names = extract.create_param_names(files["interfaces"])
    dictionary = extract.extract_pets(files["dictionary"], names)
    dictionary.update(extract.extract_pets(files["dictionary_update"], names))
    try:
        form_groups = load_form_conf(files["forms"])
    except Exception as exc:
        raise PetIconError("形态表 FORM_CONF 解析失败：%s" % exc)
    whitelist, tiny_set, tiny_since = read_pet_icon_config(files)
    log("图鉴 %d 条；形态组 %d 组；特殊头像 id %d 个"
        % (len(dictionary), len(form_groups), len(whitelist)))
    return {
        "manifest": manifest,
        "manifest_name": manifest_name,
        "dictionary": dictionary,
        "form_groups": form_groups,
        "faceid_whitelist": whitelist,
        "tiny_race_ids": tiny_set,
        "tiny_since": tiny_since,
        "notes": notes,
    }


def read_pet_icon_config(files):
    """读 `PetIconConfig.AVAILABLE_FACEID_AFTER10000` 与 `PetIconTinyConfig` 的三个常量。"""
    from aoqi_client.abc import AbcFile
    from aoqi_client.avm import evaluate_cinit
    from aoqi_client.swf import abc_blocks

    whitelist, tiny_set, tiny_since = [], set(), None
    for data in abc_blocks(files["petdata"]):
        try:
            abc = AbcFile(data)
        except Exception:
            continue
        for instance, cls in zip(abc.instances, abc.classes):
            if abc.name(instance["name"]) != "PetIconConfig":
                continue
            values = evaluate_cinit(abc, cls["cinit"])
            raw = values.get("AVAILABLE_FACEID_AFTER10000") or []
            whitelist = [int(value) for value in raw]
    for data in abc_blocks(files["interfaces"]):
        try:
            abc = AbcFile(data)
        except Exception:
            continue
        for instance, cls in zip(abc.instances, abc.classes):
            if abc.name(instance["name"]) != "PetIconTinyConfig":
                continue
            values = evaluate_cinit(abc, cls["cinit"])
            raw = values.get("RACE_ID_SET") or {}
            tiny_set = {int(key) for key in raw}
            since = values.get("RACE_ID_SINCE_ALWAYS_AVAILIBLE")
            tiny_since = int(since) if since is not None else None
    if not whitelist:
        raise PetIconError("读不到 PetIconConfig.AVAILABLE_FACEID_AFTER10000（无法套用头像 id 规则）")
    return whitelist, tiny_set, tiny_since


# ------------------------------------------------------------------ 候选集合


def era_of(name):
    """按官方图鉴名称前缀判时代；判不出返回 None（调用方记 unknown，不猜）。"""
    text = name or ""
    for prefix, era in ERA_PREFIXES:
        if text.startswith(prefix):
            return era
    return None


def base_root(race_id, dictionary):
    """沿 `groupRaceId` 链找到本体（防环、最多 8 层）。"""
    current = str(race_id)
    seen = set()
    for _ in range(8):
        item = dictionary.get(current)
        if not item:
            return None
        group = item.get("groupRaceId") or 0
        try:
            group = int(group)
        except (TypeError, ValueError):
            group = 0
        if not group or group == int(current):
            return int(current)
        if group in seen:
            return int(current)
        seen.add(group)
        current = str(group)
    return int(current)


def collect_candidates(dictionary, form_groups):
    """返回 (candidates, unknown_sample, era_base_count)。

    candidates: {raceId: {"era", "name", "role", "base"}}；role ∈ base/skin/form。
    """
    bases = {}
    for key, item in dictionary.items():
        try:
            race_id = int(key)
        except (TypeError, ValueError):
            continue
        era = era_of(item.get("orgName"))
        if era:
            bases[race_id] = era

    candidates = {}
    for race_id, era in bases.items():
        candidates[race_id] = {"era": era, "name": dictionary[str(race_id)].get("orgName") or "",
                               "role": "base", "base": race_id}

    # 皮肤：groupRaceId 链回本体，本体属于两代才算（皮肤自己的名字通常没有时代前缀）
    for key, item in dictionary.items():
        try:
            race_id = int(key)
        except (TypeError, ValueError):
            continue
        if race_id in candidates:
            continue
        root = base_root(race_id, dictionary)
        if root in bases:
            candidates[race_id] = {"era": bases[root], "name": item.get("orgName") or "",
                                   "role": "skin", "base": root}

    # 形态：FORM_CONF 同组归同一只；组里只要有一个已确定时代的成员，整组跟着走
    form_added = 0
    for group in form_groups or []:
        members = []
        for value in group:
            try:
                members.append(int(value))
            except (TypeError, ValueError):
                continue
        eras = {candidates[member]["era"] for member in members if member in candidates}
        if len(eras) > 1:
            continue  # 同组跨时代：宁可不动（官方数据异常，记警告由调用方汇总）
        if not eras:
            continue
        era = eras.pop()
        for member in members:
            if member in candidates:
                continue
            item = dictionary.get(str(member))
            if not item:
                continue  # 图鉴里没有这个 raceId：不凭空造条目
            candidates[member] = {"era": era, "name": item.get("orgName") or "",
                                  "role": "form", "base": None}
            form_added += 1
    # 形态组里的皮肤（groupRaceId → 形态成员）也要跟着进来
    for key, item in dictionary.items():
        try:
            race_id = int(key)
        except (TypeError, ValueError):
            continue
        if race_id in candidates:
            continue
        root = base_root(race_id, dictionary)
        if root in candidates and candidates[root]["role"] in ("form", "skin"):
            candidates[race_id] = {"era": candidates[root]["era"], "name": item.get("orgName") or "",
                                   "role": "skin", "base": candidates[root]["base"] or root}

    unknown = []
    for key, item in dictionary.items():
        try:
            race_id = int(key)
        except (TypeError, ValueError):
            continue
        if race_id in candidates:
            continue
        unknown.append({"race_id": race_id, "name": item.get("orgName") or ""})
    return candidates, unknown, len(bases), form_added


def icon_id_for(race_id, whitelist):
    """`peticon<id>` 里的 id：faceId 规则（≥10000 且不在白名单 → 取模 10000）。

    图鉴没有逐只皮肤的 faceId 字段，`PetDictionaryDataItem.headIconId` 返回的就是 raceId，
    所以这里用 raceId 当 faceId 候选；真实皮肤 id 是否等于 raceId 由「清单里有没有该条目」验证。
    """
    if race_id >= SPECIAL_RES_FLAG and race_id not in whitelist:
        return race_id % SPECIAL_RES_FLAG
    return race_id


def probe_icon(manifest, icon_id):
    """在官方 versiondata 清单里找条目；返回 (资源路径, 版本) 或 (None, None)。"""
    for pattern in ("peticon/peticon%d", "peticon/split/tinypeticon%d"):
        path = pattern % icon_id
        version = manifest.get(path)
        if version:
            return path, version
    return None, None


# ------------------------------------------------------------------ 导出


def export_peticon(fetch, out_dir, sources, log=print, limit=None, dry_run=False):
    """按候选集合导出 SVG；返回 peticon 段落（写进 manifest.json）。"""
    dictionary = sources["dictionary"]
    manifest = sources["manifest"]
    whitelist = sources["faceid_whitelist"]
    candidates, unknown, era_base_count, form_added = collect_candidates(
        dictionary, sources["form_groups"])

    stats = {}
    for era in ERA_LABELS:
        stats[era] = {"bases": 0, "skins": 0, "forms": 0, "exported": 0, "poster": 0,
                      "missing": 0, "unsupported": 0, "not_attempted": 0}
    for item in candidates.values():
        bucket = stats[item["era"]]
        bucket["bases" if item["role"] == "base" else
               ("skins" if item["role"] == "skin" else "forms")] += 1

    files, missing, warnings = {}, [], list(sources.get("notes") or [])
    attempted = 0
    for race_id in sorted(candidates):
        item = candidates[race_id]
        era = item["era"]
        icon_id = icon_id_for(race_id, whitelist)
        path, version = probe_icon(manifest, icon_id)
        record = {"race_id": race_id, "era": era, "name": item["name"], "role": item["role"],
                  "icon_id": icon_id, "base_race_id": item["base"]}
        if not path:
            record["status"] = "missing"
            record["reason"] = "官方清单里没有 peticon/peticon%d 或 peticon/split/tinypeticon%d" % (
                icon_id, icon_id)
            missing.append(record)
            stats[era]["missing"] += 1
            continue
        record["source_path"] = path
        record["source_version"] = version
        record["source_url"] = "%s%s~%s.swf" % (BASE, path, version)
        if dry_run:
            record["status"] = "not_attempted"
            stats[era]["not_attempted"] += 1
            missing.append(record)
            continue
        if limit is not None and attempted >= limit:
            record["status"] = "not_attempted"
            record["reason"] = "本次运行设了 --limit %d，未尝试" % limit
            stats[era]["not_attempted"] += 1
            missing.append(record)
            continue
        attempted += 1
        try:
            data = fetch(record["source_url"])
        except AssetError as exc:
            record["status"] = "missing"
            record["reason"] = "下载失败：%s" % exc
            missing.append(record)
            stats[era]["missing"] += 1
            continue
        if detect_format(data) != "swf":
            record["status"] = "missing"
            record["reason"] = "下载内容不是 SWF（实际格式 %s）" % detect_format(data)
            missing.append(record)
            stats[era]["missing"] += 1
            continue
        # 先走位图（peticon 里的精灵海报），再退回矢量 SVG
        bitmap = export_best_bitmap(data)
        if not bitmap["empty"]:
            rel = "peticon/%d.%s" % (icon_id, bitmap["ext"])
            payload = bitmap["data"]
            write_if_changed(os.path.join(out_dir, *rel.split("/")), payload)
            files[str(icon_id)] = {
                "race_id": race_id, "era": era, "role": item["role"],
                "rel": rel, "sha256": sha256_of(payload), "bytes": len(payload),
                "format": bitmap["ext"], "kind": bitmap["kind"],
                "source_bitmap": bitmap["source"], "width": bitmap["width"],
                "height": bitmap["height"],
                "source_url": record["source_url"], "source_path": path,
                "source_version": version,
            }
            record["status"] = "exported"
            record["file"] = rel
            record["kind"] = bitmap["kind"]
            stats[era]["exported"] += 1
            if bitmap["kind"] == "poster":
                stats[era]["poster"] = stats[era].get("poster", 0) + 1
            warnings.extend("%s：%s" % (record["source_path"], note)
                            for note in bitmap["warnings"][:2])
            log("  导出 %-24s %s（%s %d×%d）"
                % (rel, item["name"], bitmap["kind"], bitmap["width"], bitmap["height"]))
            continue
        try:
            result = export_swf_to_svg(data)
        except (ShapeError, UnsupportedShape) as exc:
            record["status"] = "unsupported"
            record["reason"] = "位图与矢量都没解出来：矢量导出异常 %s" % exc
            missing.append(record)
            stats[era]["unsupported"] += 1
            continue
        warnings.extend("%s：%s" % (record["source_path"], text) for text in result["warnings"][:3])
        if result["empty"] or not result.get("svg"):
            record["status"] = "unsupported"
            sample = result["warnings"][0] if result["warnings"] else "无可绘制几何"
            record["reason"] = "所有形状都被跳过：%s" % sample
            missing.append(record)
            stats[era]["unsupported"] += 1
            continue
        rel = "peticon/%d.svg" % icon_id
        payload = result["svg"].encode("utf-8")
        write_if_changed(os.path.join(out_dir, *rel.split("/")), payload)
        files[str(icon_id)] = {
            "race_id": race_id, "era": era, "role": item["role"],
            "rel": rel, "sha256": sha256_of(payload), "bytes": len(payload),
            "format": "svg", "symbol": result["symbol"],
            "width": result["width"], "height": result["height"],
            "source_url": record["source_url"], "source_path": path,
            "source_version": version,
        }
        record["status"] = "exported"
        record["file"] = rel
        stats[era]["exported"] += 1
        log("  导出 %-24s %s" % (rel, item["name"]))

    # 原因汇总（按前 60 字归类，便于报告统计「卡在哪一种结构上」）
    summary = {}
    for item in missing:
        key = (item.get("reason") or "")[:60]
        summary[key] = summary.get(key, 0) + 1
    # 清掉上一轮遗留、这一轮不再产出的**海报**文件（换命名/换规则后不留孤儿）。
    # 只清 .jpg/.svg：`peticon/<raceId>.png` 是 tools/fetch_flash_avatars.py 的真实头像，绝不能删。
    produced = {info["rel"].split("/", 1)[1] for info in files.values()}
    peticon_dir = os.path.join(out_dir, "peticon")
    if os.path.isdir(peticon_dir):
        for name in os.listdir(peticon_dir):
            path = os.path.join(peticon_dir, name)
            if not os.path.isfile(path) or name in produced or name == "README.md":
                continue
            if not name.lower().endswith((".jpg", ".jpeg", ".svg")):
                continue
            os.remove(path)
            log("  清理遗留海报 %s" % name)

    unknown_sample = unknown[:50]
    section = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "generator": "tools/fetch_peticon.py",
        "source": {"base": BASE, "kind": "flash-cdn", "manifest_name": sources["manifest_name"],
                   "faceid_rule": "faceId >= %d 且不在 PetIconConfig.AVAILABLE_FACEID_AFTER10000 里时取 %% 10000"
                                  % SPECIAL_RES_FLAG,
                   "faceid_whitelist": whitelist,
                   "tiny_since": sources["tiny_since"],
                   "tiny_rule": "peticon/split/tinypeticon<id> 仅在 raceId >= tiny_since 或属于 RACE_ID_SET 时有"},
        "era_rule": "只处理官方图鉴名称带 [灵初] / [神运] 前缀的本体，并按 groupRaceId / FORM_CONF 扩展皮肤与形态",
        "stats": stats,
        "files": dict(sorted(files.items())),
        # 前端只查这张小表：raceId → 本地相对路径（导入成功才有条目）
        "index": {str(info["race_id"]): info["rel"] for info in files.values()},
        "missing": missing,
        "warnings_summary": dict(sorted(summary.items(), key=lambda kv: -kv[1])[:20]),
        "unknown": {"count": len(unknown), "sample": unknown_sample,
                    "note": "图鉴名称没有 [灵初]/[神运] 前缀且不是两代本体/皮肤/形态的条目，一律跳过，不猜时代"},
        "warnings": warnings,
    }
    log("候选 %d 只（本体 %d、形态新增 %d）；导出 %d；缺条目 %d；不支持 %d"
        % (len(candidates), era_base_count, form_added, len(files),
           sum(1 for item in missing if item.get("status") == "missing"),
           sum(1 for item in missing if item.get("status") == "unsupported")))
    return section


# ------------------------------------------------------------------ manifest 合并


def merge_into_manifest(out_dir, section):
    """把**立绘海报**段落合并进 `manifest.json`（保持 UI 与头像段不变，原子写）。

    2026-10-28 起分工变了：`peticon/index`、`peticon/files` 留给 `tools/fetch_flash_avatars.py`
    导出的**真实透明头像**（`kind=icon` 的 PNG）。本工具的产物是 `_L` 立绘位图，写进
    `peticon.posters`，不再占用 index（否则前端会把海报当头像，海报数也会被当成头像完成量）。
    只有 manifest 里还没有任何头像条目时，才保持旧结构（兼容老脚本与老测试）。
    """
    path = os.path.join(out_dir, "manifest.json")
    manifest = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as stream:
                manifest = json.load(stream)
        except ValueError as exc:
            raise PetIconError("已有 manifest.json 不是有效 JSON（%s）；"
                              "请先重新运行 tools/fetch_official_ui.py" % exc)
    else:
        raise PetIconError("找不到 %s；请先运行 python tools/fetch_official_ui.py --out %s"
                          % (path, out_dir))
    existing = manifest.get("peticon") or {}
    avatar_files = {key: value for key, value in (existing.get("files") or {}).items()
                    if isinstance(value, dict) and value.get("kind") == "icon"}
    avatar_rels = {value.get("rel") for value in avatar_files.values()}
    merged = dict(section)
    merged["posters"] = {
        "kind": "poster",
        "files": dict(sorted((section.get("files") or {}).items())),
        "index": dict(sorted((section.get("index") or {}).items())),
        "stats": section.get("stats") or {},
        "missing": section.get("missing") or [],
        "generated_at": section.get("generated_at"),
        "generator": section.get("generator"),
        "note": "这些是 peticon SWF 体内位图导出的立绘海报（JPEG，无透明通道）；"
                "**不是头像**，不计入 peticon.index，也不计入真实头像数量。"
                "真实透明头像见 peticon.index / peticon.files（kind=icon，"
                "由 tools/fetch_flash_avatars.py 生成）",
    }
    if avatar_files:
        # 已有头像产物：海报只进 posters，头像相关的键原样保留
        merged["files"] = avatar_files
        merged["index"] = {key: value for key, value in (existing.get("index") or {}).items()
                           if value in avatar_rels}
        for key in ("stats", "missing", "unknown", "generated_at", "generator", "era_rule",
                    "status", "totals", "avatar_rule", "renderer", "ffdec_calls"):
            if key in existing:
                merged[key] = existing[key]
    manifest["peticon"] = merged
    data = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    write_if_changed(path, data)
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description="导出灵初/神运两代精灵头像（矢量 SWF → SVG）")
    parser.add_argument("--out", default=os.path.join("web", "assets", "official"))
    parser.add_argument("--cache", default="cache", help="本地缓存目录（默认 cache）")
    parser.add_argument("--refresh", action="store_true", help="忽略缓存，强制重新下载 SWF")
    parser.add_argument("--delay", type=float, default=0.8, help="每次请求前的等待秒数")
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--limit", type=int, default=None,
                        help="本次最多下载导出多少只（默认不限；用于小样本试验）")
    parser.add_argument("--dry-run", action="store_true", help="只统计覆盖/缺失，不下载不导出")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    log = (lambda *a: None) if args.quiet else (lambda msg: print(msg, flush=True))

    from aoqi_client.resources import Downloader

    downloader = Downloader(args.cache, delay=args.delay, retries=args.retries,
                            refresh=args.refresh)

    def fetch(url):
        try:
            return downloader.get_bytes(url)
        except Exception as exc:
            raise AssetError("%s（%s）" % (type(exc).__name__, exc))

    try:
        sources = load_sources(args.cache, log=log)
        section = export_peticon(fetch, args.out, sources, log=log,
                                 limit=args.limit, dry_run=args.dry_run)
        if args.dry_run:
            log("（--dry-run：只统计，不写 manifest）")
            return 0
        path = merge_into_manifest(args.out, section)
    except PetIconError as exc:
        print("导出失败：%s" % exc, file=sys.stderr)
        return 1
    log("头像段落已写入 %s" % path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
