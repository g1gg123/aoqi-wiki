# -*- coding: utf-8 -*-
"""配置快照与稳定差异比较（规格 E3）。

只做两件事：
1. `build_snapshot` 把若干内嵌配置表整理成**可序列化、可重跑**的快照，每行同时保留原始属性
   与规范化字段，并带上各自的资源版本/指纹；
2. `diff_snapshots` 从两个明确快照做**稳定比较**：列新增/删除/字段变更（原始值与规范值分开），
   按表名与技能号排序。

边界：
- 时间戳（`generated_at`）、本地路径、mtime **不计业务差异**，只在 `source` 段落里展示；
- 相同快照必须输出零差异（`identical=True`、`tables=[]`）；
- 本模块是纯函数，不读文件、不联网。
"""
import datetime
import json

SCHEMA_VERSION = 1

# 旧快照可能没有的新表：任一侧缺失时优雅跳过（只提示，不把整表算成新增/删除）
OPTIONAL_TABLES = frozenset(("SkillConfigSimple",))


def table_snapshot(rows, count=None, diagnostics=None, repairs=None, note=None):
    """一张表 → {rows, count, diagnostics, repairs, note}。

    rows 形如 {键: {"raw": {原始属性}, "normalized": {规范化字段}}}；键保持原样（字符串），
    排序在比较与渲染时统一处理，避免"遍历顺序"变成结果的一部分。
    """
    return {
        "rows": {str(k): v for k, v in (rows or {}).items()},
        "count": len(rows or {}) if count is None else count,
        "diagnostics": list(diagnostics or []),
        "repairs": list(repairs or []),
        "note": note,
    }


def skill_table_snapshot(report):
    """`protocol.parse_skill_desc_report` 的结果 → 表快照。"""
    rows = {}
    raw_rows = report.get("raw_rows") or {}
    for key, normalized in (report.get("rows") or {}).items():
        raw = (raw_rows.get(key) or {}).get("attributes")
        rows[str(key)] = {"raw": dict(raw or {}), "normalized": dict(normalized or {})}
    return table_snapshot(rows, diagnostics=report.get("diagnostics"),
                          repairs=report.get("repairs"), note=report.get("source"))


def rows_snapshot(rows, raw_of=None, normalized_of=None):
    """通用行快照：rows 为 {键: 原始记录}，raw_of/normalized_of 决定两列的取值。"""
    out = {}
    for key, record in (rows or {}).items():
        raw = raw_of(record) if raw_of else record
        normalized = normalized_of(record) if normalized_of else record
        out[str(key)] = {"raw": dict(raw or {}), "normalized": dict(normalized or {})}
    return table_snapshot(out)


def build_snapshot(tables, source=None, note=None, now=None, generated_at=None):
    """表快照 + 来源信息 → 快照文档。`schema_version` 是本快照格式自己的版本号。"""
    now = now or datetime.datetime.now()
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at or now.isoformat(timespec="seconds"),
        "note": note,
        "source": dict(source or {}),
        "tables": {str(name): table for name, table in (tables or {}).items()},
    }


def _key_order(key):
    """键排序：整数键（技能号、返回码）按数值，其余按字符串，保证稳定且可读。"""
    try:
        return (0, int(str(key)), "")
    except (TypeError, ValueError):
        return (1, 0, str(key))


def _sorted_keys(mapping):
    return sorted((mapping or {}).keys(), key=_key_order)


def diff_rows(a_rows, b_rows):
    """两个表的行集合 → (新增, 删除, 变更)。行内按 raw/normalized 两组字段比较。"""
    added = [k for k in _sorted_keys(b_rows) if k not in (a_rows or {})]
    removed = [k for k in _sorted_keys(a_rows) if k not in (b_rows or {})]
    changed = []
    for key in _sorted_keys(a_rows):
        if key not in (b_rows or {}):
            continue
        old, new = a_rows[key] or {}, b_rows[key] or {}
        fields = []
        for group in ("raw", "normalized"):
            old_group, new_group = old.get(group) or {}, new.get(group) or {}
            for field in sorted(set(old_group) | set(new_group)):
                before, after = old_group.get(field), new_group.get(field)
                if before != after:
                    fields.append({"field": "%s.%s" % (group, field), "a": before, "b": after})
        if fields:
            changed.append({"key": key, "fields": fields})
    return added, removed, changed


def diff_snapshots(a, b):
    """两个快照 → 差异结果。只比较表内容；时间戳与本地路径不参与判断。"""
    a = a or {}
    b = b or {}
    a_tables, b_tables = a.get("tables") or {}, b.get("tables") or {}
    tables, totals = [], {"added": 0, "removed": 0, "changed": 0}
    warnings = []
    for name in sorted(set(a_tables) | set(b_tables), key=str):
        if name not in a_tables or name not in b_tables:
            if name in OPTIONAL_TABLES:
                warnings.append("旧快照缺少表 %s（新版 snapshot 已纳入），该表已跳过对比；"
                                "用新版 snapshot 重做两侧快照可得全量技能文案对比" % name)
                continue
            missing_in = "a" if name not in a_tables else "b"
            other = b_tables.get(name) or a_tables.get(name) or {}
            keys = _sorted_keys(other.get("rows") or {})
            entry = {"table": name, "missing_in": missing_in,
                     "added": keys if missing_in == "a" else [],
                     "removed": keys if missing_in == "b" else [],
                     "changed": [], "counts": {"added": len(keys) if missing_in == "a" else 0,
                                               "removed": len(keys) if missing_in == "b" else 0,
                                               "changed": 0}}
            totals["added"] += entry["counts"]["added"]
            totals["removed"] += entry["counts"]["removed"]
            tables.append(entry)
            continue
        added, removed, changed = diff_rows((a_tables[name] or {}).get("rows") or {},
                                            (b_tables[name] or {}).get("rows") or {})
        counts = {"added": len(added), "removed": len(removed), "changed": len(changed)}
        totals["added"] += counts["added"]
        totals["removed"] += counts["removed"]
        totals["changed"] += counts["changed"]
        if added or removed or changed:
            tables.append({"table": name, "missing_in": None, "added": added, "removed": removed,
                           "changed": changed, "counts": counts})
    if a.get("schema_version") != b.get("schema_version"):
        warnings.append("两个快照的 schema_version 不同（%r / %r），差异结果仅供参考"
                        % (a.get("schema_version"), b.get("schema_version")))
    identical = not tables and not warnings
    return {
        "identical": identical,
        "totals": totals,
        "tables": tables,
        "warnings": warnings,
        "source": {"a": _source_summary(a), "b": _source_summary(b)},
        "note": "只比较表内容的原始值与规范值；时间戳、本地路径与 mtime 不计业务差异",
    }


def _source_summary(snap):
    """快照来源摘要（版本与指纹），只展示、不参与是否有差异的判断。"""
    source = dict((snap or {}).get("source") or {})
    source.pop("mtime", None)
    source.pop("path", None)
    source["generated_at"] = (snap or {}).get("generated_at")
    source["tables"] = {name: (table or {}).get("count")
                        for name, table in ((snap or {}).get("tables") or {}).items()}
    return source


def _is_placeholder_turned(row):
    """旧行 name/desc 为空或占位「？？」→ 新行填正文（≠真新增，单列展示）。"""
    for field in row.get("fields") or []:
        if not field.get("field", "").endswith((".name", ".desc")):
            continue
        before = field.get("a")
        if before in (None, "") or "？？" in str(before):
            return True
    return False


def _render_skill_simple(item, limit):
    """SkillConfigSimple 专列：新增 / 占位转正 / 文案修订三分（行数守 limit）。"""
    lines = []
    if item.get("missing_in"):
        lines.append("只在一侧存在（%s 侧缺失）。" % item["missing_in"])
    if item["added"]:
        lines.append("### 新增技能（%d）" % len(item["added"]))
        lines.append("新增：%s" % "、".join(map(str, _clip(item["added"], limit))))
    turned, revised = [], []
    for row in item["changed"]:
        (turned if _is_placeholder_turned(row) else revised).append(row)
    def _line(row):
        parts = []
        for f in row["fields"]:
            if f["field"].startswith("normalized."):
                parts.append("%s：%r → %r" % (f["field"][len("normalized."):],
                                             _short(f["a"]), _short(f["b"])))
        return "- %s：%s" % (row["key"], "；".join(parts) or "（仅 raw 变化，见 JSON）")
    for title, group in (("占位转正（？？→正文）", turned), ("文案修订", revised)):
        if not group:
            continue
        lines.append("### %s（%d）" % (title, len(group)))
        shown = group if limit is None or len(group) <= limit else group[:limit]
        lines.extend(_line(row) for row in shown)
        if len(shown) < len(group):
            lines.append("……（其余 %d 项见 JSON）" % (len(group) - len(shown)))
    if item["removed"]:
        lines.append("删除：%s" % "、".join(map(str, _clip(item["removed"], limit))))
    return lines


def _short(value):
    text = "" if value is None else str(value)
    return text if len(text) <= 140 else text[:140] + "……"


def render_diff(diff, limit=None):
    """差异 → Markdown 文本；相同快照写成「零差异」。"""
    lines = ["# 配置快照差异", ""]
    if diff.get("identical"):
        lines.append("两个快照完全一致：零差异。")
    else:
        total = diff["totals"]
        lines.append("合计：新增 %d、删除 %d、字段变更 %d。" % (
            total["added"], total["removed"], total["changed"]))
    for item in diff.get("warnings") or []:
        lines.append("- 警告：%s" % item)
    lines += ["", "| 表 | 新增 | 删除 | 字段变更 |", "|---|---|---|---|"]
    for item in diff.get("tables") or []:
        counts = item["counts"]
        lines.append("| %s | %d | %d | %d |" % (item["table"], counts["added"], counts["removed"],
                                                counts["changed"]))
    for item in diff.get("tables") or []:
        lines += ["", "## %s" % item["table"]]
        if item["table"] == "SkillConfigSimple":
            lines += _render_skill_simple(item, limit)
            continue
        if item.get("missing_in"):
            lines.append("只在一侧存在（%s 侧缺失）。" % item["missing_in"])
        if item["added"]:
            lines.append("新增：%s" % "、".join(map(str, _clip(item["added"], limit))))
        if item["removed"]:
            lines.append("删除：%s" % "、".join(map(str, _clip(item["removed"], limit))))
        changed = list(item["changed"])
        shown = changed if limit is None or len(changed) <= limit else changed[:limit]
        for row in shown:
            fields = "；".join("%s：%r → %r" % (f["field"], f["a"], f["b"]) for f in row["fields"])
            lines.append("- %s：%s" % (row["key"], fields))
        if len(shown) < len(changed):
            lines.append("……（其余 %d 项见 JSON）" % (len(changed) - len(shown)))
    lines += ["", "来源（版本与指纹，仅展示）：", "```json",
              json.dumps(diff.get("source"), ensure_ascii=False, sort_keys=True, indent=2), "```"]
    return "\n".join(lines) + "\n"


def _clip(items, limit):
    if limit is None or len(items) <= limit:
        return list(items)
    return list(items[:limit]) + ["……（其余 %d 项见 JSON）" % (len(items) - limit)]
