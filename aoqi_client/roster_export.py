"""把精灵属性、仓库待点开清单与阵型站位写成 JSON 与 Excel。"""
import datetime
import json

from openpyxl import Workbook
from openpyxl.styles import Alignment

from aoqi_client.export import _fill_sheet, _safe
from aoqi_client.formation_code import slot_of

PET_COLUMNS = [
    ("实例ID", "instance_id", 8), ("名字", "name", 26), ("raceId", "race_id", 8),
    ("本体raceId", "base_race_id", 10), ("本体名", "base_name", 26), ("品质", "quality", 6),
    ("来源", "source", 6),
    ("等级", "level", 6), ("战斗力", "power", 9), ("极限战斗力", "power_max", 10),
    ("生命", "hp", 10), ("速度", "speed", 7), ("超物攻", "super_phy_atk", 9),
    ("超物防", "super_phy_def", 9), ("超魔攻", "super_mag_atk", 9), ("超魔防", "super_mag_def", 9),
    ("暴击率", "crit", 8), ("防暴率", "anti_crit", 8), ("命中率", "hit", 8), ("闪避率", "evade", 8),
    ("破击率", "strike", 8), ("格挡率", "block", 8),
    ("强化之力", "strengthen_power", 9), ("抵抗之力", "resist_power", 9),
    ("星神", "stargod", 50), ("天迹星轮", "astrolabe", 50), ("源兽神觉", "shenjue", 22),
    ("元魂", "badge", 50), ("最后抓取", "last_seen", 20),
]
PERCENT_KEYS = {"crit", "anti_crit", "hit", "evade", "strike", "block"}
# 有养成解码结果时，这四列显示摘要；否则退回原始编码
SUMMARY_KEYS = {"stargod", "astrolabe", "shenjue", "badge"}
SLOT_STATS = [("战斗力", "power"), ("生命", "hp"), ("速度", "speed"), ("超物攻", "super_phy_atk"),
              ("超物防", "super_phy_def"), ("超魔攻", "super_mag_atk"), ("超魔防", "super_mag_def"),
              ("强化之力", "strengthen_power"), ("抵抗之力", "resist_power")]
DETAIL_HEADER = ["实例ID", "精灵", "类别", "序号", "名称", "等级", "状态", "生效", "效果"]


def _bytes_to_hex(v):
    if isinstance(v, (bytes, bytearray)):
        return v.hex()
    raise TypeError(repr(v))


def _brief(pet):
    return {"instance_id": pet["instance_id"], "name": pet["name"]} if pet else None


def _slot_json(s):
    out = dict(s)
    out["pet"] = _brief(s["pet"])
    out["link_pet"] = _brief(s["link_pet"])
    return out


def iso_time(ts):
    return datetime.datetime.fromtimestamp(ts).isoformat(timespec="seconds") if ts is not None else None


def write_json(path, pets, slots, code, decoded, version, source, captured_at, warnings, now=None, history=None,
               warehouse_pending=None):
    """history 为历次抓包来源列表（合并导出时传入，含本次）；不传则不写该字段。"""
    now = now or datetime.datetime.now()
    data = {
        "source": source,
        "captured_at": iso_time(captured_at),
        "generated_at": now.isoformat(timespec="seconds"),
        "resource_version": version,
        "count": len(pets),
        "pets": pets,
        "formation": None if slots is None else {
            "code": code, "decoded": decoded, "slots": [_slot_json(s) for s in slots]},
        "warnings": warnings,
    }
    if history is not None:
        data["history"] = history
    if warehouse_pending is not None:
        data["warehouse_pending"] = warehouse_pending
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=_bytes_to_hex)


def _pet_name(s):
    if s["base_race_id"] is None:
        return "空"
    return s["pet"]["name"] if s["pet"] else "未拥有"


def _link_text(s):
    if not s["link_type"]:
        return ""
    if s["link_pet"]:
        return s["link_pet"]["name"]
    return "%s（未拥有）" % s["link_name"]


def _slot_row(s):
    pet = s["pet"] or {}
    return ([s["slot"], "第%d行第%d列" % (s["row"], s["col"]),
             s["base_race_id"] if s["base_race_id"] is not None else "", s["base_name"], _pet_name(s),
             pet.get("instance_id", ""), s["link_type"], _link_text(s), "；".join(s["notes"])]
            + [pet.get(k, "") for _, k in SLOT_STATS])


def _grid_text(s):
    if s["base_race_id"] is None:
        return "空"
    if s["pet"]:
        lines = [s["pet"]["name"], "生命 %s" % s["pet"].get("hp"), "速度 %s" % s["pet"].get("speed")]
    else:
        lines = ["%s（未拥有）" % s["base_name"]]
    if s["link_type"]:
        lines.append("%s：%s" % (s["link_type"], _link_text(s)))
    return "\n".join(lines)


def _pet_value(p, key):
    prog = p.get("progression")
    if key in SUMMARY_KEYS and prog:
        return prog["summary"][key]
    return p.get(key)


def _yes(flag):
    return "是" if flag else "否"


def _astrolabe_state(it):
    text = "已点亮" if it["lit"] else "未点亮"
    if it["twinkle"] is not None:
        text += "、已闪耀" if it["twinkle"] else "、未闪耀"
    return text


def _detail_rows(pets):
    rows = []
    for p in pets:
        prog = p.get("progression")
        if not prog:
            continue
        head = [p["instance_id"], p["name"]]
        for it in prog["stargod"]:
            rows.append(head + ["星神", it["index"], it["name"], it["level"], it["star_name"],
                                _yes(it["active"]), it["effect"]])
        for it in prog["astrolabe"]:
            rows.append(head + ["天迹星轮", it["segment"], it["name"], "", _astrolabe_state(it),
                                _yes(it["active"]), it["effect"]])
        sj = prog["shenjue"]
        if sj:
            rows.append(head + ["源兽神觉", 1, sj["name"], "", "星%d 阶%d" % (sj["star_level"], sj["stage_level"]),
                                "", sj["effect"]])
        for it in prog["badge"]:
            exclusive = it["category"] == "专属元魂"
            rows.append(head + ["元魂", it["slot"], it["name"], "" if exclusive else it["level"],
                                "专属" if exclusive else "", _yes(it["active"]), it["effect"]])
    return rows


def write_xlsx(path, pets, slots=None, warehouse_pending=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "精灵属性"
    _fill_sheet(ws, [c[0] for c in PET_COLUMNS],
                [[_pet_value(p, k) for _, k, _ in PET_COLUMNS] for p in pets],
                widths=[c[2] for c in PET_COLUMNS])
    for idx, (_, key, _) in enumerate(PET_COLUMNS, 1):
        if key in PERCENT_KEYS:
            for (cell,) in ws.iter_rows(min_row=2, min_col=idx, max_col=idx):
                cell.number_format = "0%"
    if warehouse_pending and warehouse_pending.get("pets"):
        _fill_sheet(wb.create_sheet("仓库待点开"), ["实例ID", "名字", "本体名", "等级", "精英"],
                    [[p.get("instance_id"), p.get("name"), p.get("base_name"), p.get("level"),
                      _yes(p.get("elite"))] for p in warehouse_pending["pets"]],
                    widths=[10, 28, 30, 8, 8])
    if any(p.get("progression") for p in pets):
        _fill_sheet(wb.create_sheet("养成明细"), DETAIL_HEADER, _detail_rows(pets),
                    widths=[8, 26, 10, 6, 24, 6, 18, 6, 70], wrap_col=9)
    if slots is not None:
        _fill_sheet(wb.create_sheet("阵型站位"),
                    ["格子", "界面位置", "本体raceId", "本体名", "精灵", "实例ID", "关联类型", "关联精灵",
                     "备注"] + [t for t, _ in SLOT_STATS],
                    [_slot_row(s) for s in slots],
                    widths=[6, 12, 10, 26, 26, 8, 8, 26, 30, 9, 10, 7, 9, 9, 9, 9, 9, 9])
        grid = wb.create_sheet("阵型网格")
        by_slot = {s["slot"]: s for s in slots}
        for r in range(3):
            grid.row_dimensions[r + 1].height = 75
            for c in range(3):
                cell = grid.cell(row=r + 1, column=c + 1, value=_safe(_grid_text(by_slot[slot_of(r, c)])))
                cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        for col in "ABC":
            grid.column_dimensions[col].width = 30
    wb.save(path)
