import datetime
import json

from openpyxl import load_workbook

from aoqi_client.formation_code import ui_pos
from aoqi_client.roster_export import write_json, write_xlsx


def pet(iid, name, power, hp=1000, speed=100):
    return {"instance_id": iid, "name": name, "race_id": 6982, "base_race_id": 6974, "base_name": "本体",
            "quality": "SS", "level": 120, "power": power, "power_max": power - 100, "hp": hp,
            "speed": speed, "super_phy_atk": 1, "super_phy_def": 2, "super_mag_atk": 3,
            "super_mag_def": 4, "crit": 0.97, "anti_crit": 2.18, "hit": 2.34, "evade": 0.4,
            "strike": 0.38, "block": 1.58, "stargod": "66:8:66", "astrolabe": "0:1",
            "shenjue": "1042#1#12|8:7", "badge": "615:7", "fp_all": {"生命": hp},
            "raw": {"id": iid, "blob": b"\x01\x02"}}


A = pet(2102, "雍华绮羽·女帝", 31750, hp=4461586, speed=1490)
B = pet(1420, "罪犯克星·王者\x07", 31050)


def slot(n, base=None, p=None, link_type="", link_pet=None, link_name="", notes=None):
    row, col = ui_pos(n)
    return {"slot": n, "row": row + 1, "col": col + 1, "base_race_id": base,
            "base_name": "本体%s" % base if base else "", "pet": p, "link_type": link_type,
            "link_base_race_id": 1 if link_type else None, "link_name": link_name,
            "link_pet": link_pet, "notes": notes or []}


SLOTS = [slot(0, 6974, A, "神使", None, "[灵初]使者"), slot(1), slot(2, 6496, B),
         slot(3, 7580, None, notes=["未拥有"]), slot(4), slot(5),
         slot(6, 6506, A, "召唤", B), slot(7), slot(8, 6486, B, notes=["由 6 号格召唤"])]


def test_write_json_with_formation(tmp_path):
    p = tmp_path / "roster.json"
    write_json(str(p), [A, B], SLOTS, "AQxLEGEND", {"ps": []}, "2026", "cap.pcapng", 1790863108.5,
               ["w1"], now=datetime.datetime(2026, 10, 1, 22, 0, 0))
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["count"] == 2 and d["resource_version"] == "2026" and d["source"] == "cap.pcapng"
    assert d["generated_at"] == "2026-10-01T22:00:00"
    assert d["captured_at"] == datetime.datetime.fromtimestamp(1790863108.5).isoformat(timespec="seconds")
    assert d["pets"][0]["hp"] == 4461586 and d["pets"][0]["raw"]["blob"] == "0102"
    f = d["formation"]
    assert f["code"] == "AQxLEGEND" and f["decoded"] == {"ps": []}
    assert f["slots"][0]["pet"] == {"instance_id": 2102, "name": "雍华绮羽·女帝"}
    assert f["slots"][6]["link_pet"] == {"instance_id": 1420, "name": "罪犯克星·王者\x07"}
    assert d["warnings"] == ["w1"]


def test_write_json_without_formation(tmp_path):
    p = tmp_path / "roster.json"
    write_json(str(p), [A], None, None, None, "v", "x", None, [])
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["formation"] is None and d["captured_at"] is None


def test_write_xlsx_pets_only(tmp_path):
    p = tmp_path / "roster.xlsx"
    write_xlsx(str(p), [A, B])
    wb = load_workbook(str(p))
    assert wb.sheetnames == ["精灵属性"]
    ws = wb["精灵属性"]
    header = [c.value for c in ws[1]]
    assert header[:3] == ["实例ID", "名字", "raceId"] and header[-1] == "元魂" and len(header) == 25
    row = {h: c for h, c in zip(header, ws[2])}
    assert row["生命"].value == 4461586 and row["速度"].value == 1490
    assert row["暴击率"].value == 0.97 and row["暴击率"].number_format == "0%"
    assert ws["B3"].value == "罪犯克星·王者"              # 控制字符已清除
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref
    assert ws.max_row == 3


def test_write_xlsx_formation_sheets(tmp_path):
    p = tmp_path / "roster.xlsx"
    write_xlsx(str(p), [A, B], SLOTS)
    wb = load_workbook(str(p))
    assert wb.sheetnames == ["精灵属性", "阵型站位", "阵型网格"]
    ws = wb["阵型站位"]
    assert ws.max_row == 10
    header = [c.value for c in ws[1]]
    rows = [{h: c.value for h, c in zip(header, r)} for r in ws.iter_rows(min_row=2)]
    assert rows[0]["界面位置"] == "第1行第3列" and rows[0]["关联类型"] == "神使"
    assert rows[0]["关联精灵"] == "[灵初]使者（未拥有）" and rows[0]["生命"] == 4461586
    assert rows[1]["精灵"] == "空" and rows[3]["精灵"] == "未拥有" and rows[3]["备注"] == "未拥有"
    assert rows[6]["关联精灵"] == "罪犯克星·王者"
    grid = wb["阵型网格"]
    assert grid["A1"].value.startswith("雍华绮羽·女帝\n生命 4461586\n速度 1490")   # 6 号格在左上角
    assert "召唤：罪犯克星·王者" in grid["A1"].value
    assert grid["C1"].value.endswith("神使：[灵初]使者（未拥有）")              # 0 号格在右上角
    assert grid["B1"].value == "本体7580（未拥有）"                             # 3 号格
    assert grid["B2"].value == "空"                                             # 4 号格
