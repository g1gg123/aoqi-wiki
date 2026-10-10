# -*- coding: utf-8 -*-
"""配置来源清单：schema、资源指纹、版本选择依据、表级提取状态与可序列化快照。

设计边界（规格 E1）：

- 只描述「这份数据是从哪个资源、哪个版本、按什么依据选出来的」，不推断机制；
- **不使用文件 mtime、也不用「最大文件名」当已确认的最新版本**；离线文件没给版本清单时
  版本写 None 并把依据标成「离线文件未提供版本，版本未知」，指纹仍可确定；
- `start.xml` 的热更新覆盖项优先于 versiondata 清单，依据逐条记录；
- 既有顶层 `version`（版本清单版本）语义不变，schema_version 是本清单自己的版本号。

本模块是纯函数，不读文件、不联网；sha256 与大小只从传入的字节算。
"""
import datetime
import hashlib
import json
import re

SCHEMA_VERSION = 1

# 版本选择依据（写进每条资源记录，调用方不得把文件名推断当成官方覆盖版本）
BASIS_OVERRIDE = "热更新覆盖（start.xml）"
BASIS_MANIFEST = "版本清单（versiondata）"
BASIS_EXPLICIT = "显式版本"
BASIS_FILENAME = "文件名推断"
BASIS_UNKNOWN = "离线文件未提供版本，版本未知"
# 数据来源
SOURCE_ONLINE = "线上 fetch"
SOURCE_OFFLINE = "显式离线输入"

# `xxx~1234567.swf` 这种文件名只能推断版本，不能当成官方覆盖版本
_FILENAME_VERSION = re.compile(r"~(\d+)\.swf$", re.I)


def sha256(data):
    """字节 → 十六进制 SHA-256；None 时返回 None（不编造指纹）。"""
    if data is None:
        return None
    return hashlib.sha256(data).hexdigest()


def version_from_filename(path):
    """从 `~版本.swf` 文件名解析版本 → (版本, 依据)；解析不出时 (None, 未提供版本)。"""
    match = _FILENAME_VERSION.search(str(path or ""))
    if match:
        return match.group(1), BASIS_FILENAME
    return None, BASIS_UNKNOWN


def resource_record(key, path, data=None, url=None, version=None, version_basis=None,
                    source=SOURCE_ONLINE, extra=None):
    """一条资源来源记录：key、逻辑路径、最终 URL、有效版本、选择依据、指纹与大小。"""
    if version is None and version_basis is None:
        version, version_basis = version_from_filename(path)
    record = {
        "key": key,
        "path": path,
        "url": url,
        "version": version,
        "version_basis": version_basis,
        "source": source,
        "sha256": sha256(data),
        "size": None if data is None else len(data),
    }
    if extra:
        record.update(extra)
    return record


def offline_records(files, paths=None, versions=None, urls=None, source=SOURCE_OFFLINE):
    """离线 files（{key: bytes}）→ 资源来源记录列表。

    `versions` 显式给出时依据记「显式版本」；否则按文件名推断；文件名里也没有版本号时
    版本留 None、依据写「离线文件未提供版本，版本未知」，**不用 mtime 冒充版本**。
    """
    paths = paths or {}
    versions = versions or {}
    urls = urls or {}
    records = []
    for key in sorted(files or {}):
        path = paths.get(key) or key
        if key in versions and versions[key] not in (None, ""):
            version, basis = versions[key], BASIS_EXPLICIT
        else:
            version, basis = version_from_filename(path)
        records.append(resource_record(key, path, files[key], urls.get(key), version, basis,
                                       source=source))
    return records


def table_record(name, status, symbol=None, resource_key=None, rows=None, diagnostics=None,
                 repairs=None, note=None):
    """一张内嵌配置表的提取状态：表名、资源键、行数、提取状态、告警与修复记录。"""
    record = {
        "table": name,
        "symbol": symbol,
        "resource_key": resource_key,
        "status": status,
        "rows": rows,
        "diagnostics": list(diagnostics or []),
        "repairs": list(repairs or []),
        "note": note,
    }
    return record


def snapshot(resources=None, tables=None, note=None, now=None, manifest_version=None):
    """资源记录 + 表记录 → 可序列化来源清单（顶层 version 语义不混进 schema_version）。

    `manifest_version` 是本次实际使用的版本清单（versiondata）版本号；离线且没有清单时为 None。
    """
    now = now or datetime.datetime.now()
    return {
        "schema_version": SCHEMA_VERSION,
        "manifest_version": manifest_version,
        "generated_at": now.isoformat(timespec="seconds"),
        "note": note,
        "resources": list(resources or []),
        "tables": list(tables or []),
    }


def summarize(snap):
    """来源清单 → Markdown 摘要（人读，放进导出 JSON 与验收文档，不只写终端）。"""
    lines = ["## 配置来源清单（schema %s）" % (snap or {}).get("schema_version"),
             "", "版本清单（versiondata）版本：%s" % ((snap or {}).get("manifest_version") or "未知"),
             ""]
    if (snap or {}).get("note"):
        lines += [str(snap["note"]), ""]
    lines.append("| key | 逻辑路径 | 有效版本 | 选择依据 | SHA-256 | 大小 |")
    lines.append("|---|---|---|---|---|---|")
    for item in (snap or {}).get("resources") or []:
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            item.get("key"), item.get("path"), item.get("version") or "未知",
            item.get("version_basis") or "—",
            (item.get("sha256") or "—")[:16], item.get("size")))
    lines += ["", "| 表 | 资源键 | 提取状态 | 行数 | 说明 |", "|---|---|---|---|---|"]
    for item in (snap or {}).get("tables") or []:
        lines.append("| %s | %s | %s | %s | %s |" % (
            item.get("table"), item.get("resource_key") or "—", item.get("status"),
            item.get("rows") if item.get("rows") is not None else "—",
            item.get("note") or "—"))
    repairs = [r for item in (snap or {}).get("tables") or [] for r in item.get("repairs") or []]
    if repairs:
        lines += ["", "已知坏数据修复记录："]
        for item in repairs:
            lines.append("- %s：规则 %s，修复 %s 处（%s）" % (
                item.get("table"), item.get("rule"), item.get("count"), item.get("origin")))
    return "\n".join(lines) + "\n"


def dumps(snap):
    """稳定序列化（键排序），便于两次快照直接比对，不受时间戳与本地路径影响。"""
    return json.dumps(snap, ensure_ascii=False, sort_keys=True, indent=2)
