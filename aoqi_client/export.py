"""把灵初精灵数据写成 JSON 与 Excel。"""
import datetime
import json

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

SOURCE = "https://aoqi.100bt.com/play/"


ENTRY_TYPES = {"1": "专属", "2": "通用"}


def write_json(path, spirits, version, warnings, now=None, entries=None, entry_warnings=None,
               provenance=None):
    now = now or datetime.datetime.now()
    data = {
        "source": SOURCE,
        "version": version,
        "generated_at": now.isoformat(timespec="seconds"),
        "count": len(spirits),
        "spirits": spirits,
        "warnings": warnings,
        "entries": entries or {},
        "entry_warnings": entry_warnings or [],
    }
    if provenance is not None:
        # 来源清单只在调用方提供时追加：既有顶层 version 仍是版本清单版本，不与覆盖版本混用
        data["provenance"] = provenance
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _safe(v):
    # Excel 不接受部分控制字符
    return ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v


def _raw_official(skill):
    """官方表里的原始属性（含未知属性）压成一行，便于在 Excel 里直接核对。"""
    raw = (skill.get("raw") or {}).get("SkillDescConfigXML") or {}
    attrs = raw.get("attributes")
    if not attrs:
        return "—"
    return json.dumps(attrs, ensure_ascii=False, sort_keys=True)


def _fill_sheet(ws, header, rows, widths, wrap_col=None):
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append([_safe(v) for v in row])
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    if wrap_col:
        for (cell,) in ws.iter_rows(min_row=2, min_col=wrap_col, max_col=wrap_col):
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def write_xlsx(path, spirits, entries=None):
    wb = Workbook()
    overview = wb.active
    overview.title = "精灵总览"
    _fill_sheet(
        overview,
        ["raceId", "名字", "称号", "精灵名", "品质", "形态", "获取方式", "技能数"],
        [[s["race_id"], s["name"], s["title"], s["spirit"], s["quality"], s["form"],
          s["obtain"], len(s["skills"])] for s in spirits],
        widths=[10, 30, 16, 14, 8, 14, 30, 8],
    )
    _fill_sheet(
        wb.create_sheet("技能表"),
        ["raceId", "名字", "序号", "分类", "技能ID", "技能名", "描述", "人工修正",
         "官方类别", "官方表", "攻击距离", "伤害类型", "类别来源", "技能位冲突", "名字来源", "原文来源",
         "官方原值"],
        [[s["race_id"], s["name"], n, k["category"], k["skill_id"], k["name"], k["desc"],
          "是" if k["overridden"] else "",
          k.get("official_class") or "—", k.get("official_source") or "无官方分类",
          k.get("attack_range") or "—", k.get("damage_kind") or "未知",
          k.get("kind_source") or "—", "是" if k.get("slot_conflict") else "",
          k.get("name_source") or "—", k.get("desc_source") or "—",
          _raw_official(k)]
         for s in spirits for n, k in enumerate(s["skills"], 1)],
        widths=[10, 30, 6, 12, 10, 22, 100, 8, 22, 18, 10, 10, 34, 12, 10, 10, 60],
        wrap_col=7,
    )
    if entries is not None:
        _fill_sheet(
            wb.create_sheet("词条表"),
            ["词条", "基础词条", "参数", "类型", "说明", "引用来源"],
            [[name, e["base"], e["arg"], ENTRY_TYPES.get(e["type"], e["type"]), e["desc"],
              "、".join(e["referenced_by"])] for name, e in entries.items()],
            widths=[22, 18, 10, 8, 100, 30],
            wrap_col=5,
        )
    wb.save(path)
