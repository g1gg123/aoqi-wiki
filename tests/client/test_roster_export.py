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


def test_write_json_includes_warehouse_pending(tmp_path):
    p = tmp_path / "roster.json"
    pending = {"captured_at": "2026-10-03T10:00:00", "pets": [{"instance_id": 5}]}
    write_json(str(p), [A], None, None, None, "v", "x", None, [], warehouse_pending=pending)
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["warehouse_pending"] == pending


def test_write_xlsx_pets_only(tmp_path):
    p = tmp_path / "roster.xlsx"
    write_xlsx(str(p), [A, B])
    wb = load_workbook(str(p))
    assert wb.sheetnames == ["精灵属性"]
    ws = wb["精灵属性"]
    header = [c.value for c in ws[1]]
    assert header[:3] == ["实例ID", "名字", "raceId"] and header[-2:] == ["元魂", "最后抓取"] and len(header) == 29
    assert header[6] == "来源" and header[22:24] == ["强化之力", "抵抗之力"]
    row = {h: c for h, c in zip(header, ws[2])}
    assert row["来源"].value is None
    assert row["生命"].value == 4461586 and row["速度"].value == 1490
    assert row["暴击率"].value == 0.97 and row["暴击率"].number_format == "0%"
    assert ws["B3"].value == "罪犯克星·王者"              # 控制字符已清除
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref
    assert ws.max_row == 3
    assert row["星神"].value == "66:8:66"                    # 没有养成解码时显示原始编码
    assert row["强化之力"].value is None


def test_write_xlsx_warehouse_pending_sheet(tmp_path):
    p = tmp_path / "roster.xlsx"
    pending = {"captured_at": "2026-10-03T10:00:00", "pets": [
        {"instance_id": 5, "name": "待点开", "base_name": "[灵初]本体", "level": 125, "elite": True},
        {"instance_id": 6, "name": "普通精灵", "base_name": "本体", "level": 80, "elite": False},
    ]}
    write_xlsx(str(p), [A], warehouse_pending=pending)
    wb = load_workbook(str(p))
    assert "仓库待点开" in wb.sheetnames
    ws = wb["仓库待点开"]
    assert [c.value for c in ws[1]] == ["实例ID", "名字", "本体名", "等级", "精英"]
    assert [[c.value for c in row] for row in ws.iter_rows(min_row=2)] == [
        [5, "待点开", "[灵初]本体", 125, "是"], [6, "普通精灵", "本体", 80, "否"]]
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref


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


PROG = {
    "stargod": [{"index": 1, "id": 74, "name": "神罡霸体", "level": 8, "star_id": 80, "star_name": "万变红星",
                 "effect": "增加格挡率:88%", "props": {"格挡率": 0.88}, "active": True}],
    "astrolabe": [{"segment": 1, "id": 0, "name": "星迹·核心", "kind": "核心", "lit": True, "twinkle": None,
                   "active": True, "effect": "全属性率+0.15", "props": {}},
                  {"segment": 2, "id": 353, "name": "星灵·闪避与强化", "kind": "星灵", "lit": True,
                   "twinkle": False, "active": False, "effect": "闪避率+60%，[强化之力]+150点", "props": {}}],
    "badge": [{"slot": 2, "category": "元魂", "id": 616, "name": "神盾·锤炼技巧", "level": 7,
               "effect": "[抵抗之力]+84点，[强化之力]+100点", "props": {}, "active": True},
              {"slot": 2, "category": "专属元魂", "id": 404, "name": "通灵师元魂-小攻大防", "level": None,
               "effect": "超物攻、超魔攻+3600", "props": {}, "active": True}],
    "shenjue": {"id": 1042, "name": "神·通灵师源兽", "star_plan": 1, "stage_plan": 12, "star_level": 8,
                "stage_level": 7, "effect": "拥有疾风鸟的效果"},
    "strengthen_power": 100, "resist_power": 84,
    "summary": {"stargod": "神罡霸体8(万变红星)", "astrolabe": "未闪耀：星灵·闪避与强化",
                "shenjue": "神·通灵师源兽 星8 阶7", "badge": "神盾·锤炼技巧7+通灵师元魂-小攻大防"},
}


def with_prog(p):
    return dict(p, progression=PROG, strengthen_power=100, resist_power=84)


def test_write_xlsx_progression(tmp_path):
    p = tmp_path / "roster.xlsx"
    write_xlsx(str(p), [with_prog(A), B], SLOTS)
    wb = load_workbook(str(p))
    assert wb.sheetnames == ["精灵属性", "养成明细", "阵型站位", "阵型网格"]
    ws = wb["精灵属性"]
    header = [c.value for c in ws[1]]
    row = {h: c.value for h, c in zip(header, ws[2])}
    assert (row["强化之力"], row["抵抗之力"]) == (100, 84)
    assert row["星神"] == "神罡霸体8(万变红星)" and row["源兽神觉"] == "神·通灵师源兽 星8 阶7"
    assert row["天迹星轮"] == "未闪耀：星灵·闪避与强化" and row["元魂"] == "神盾·锤炼技巧7+通灵师元魂-小攻大防"
    d = wb["养成明细"]
    assert [c.value for c in d[1]] == ["实例ID", "精灵", "类别", "序号", "名称", "等级", "状态", "生效", "效果"]
    rows = [[c.value for c in r] for r in d.iter_rows(min_row=2)]
    assert len(rows) == 6                                     # 只有 A 带养成解码
    assert rows[0] == [2102, "雍华绮羽·女帝", "星神", 1, "神罡霸体", 8, "万变红星", "是", "增加格挡率:88%"]
    assert rows[1][2:8] == ["天迹星轮", 1, "星迹·核心", None, "已点亮", "是"]
    assert rows[2][6:8] == ["已点亮、未闪耀", "否"]
    assert rows[3][2:8] == ["源兽神觉", 1, "神·通灵师源兽", None, "星8 阶7", None]
    assert rows[4][2:8] == ["元魂", 2, "神盾·锤炼技巧", 7, None, "是"]
    assert rows[5][4:7] == ["通灵师元魂-小攻大防", None, "专属"]
    s = wb["阵型站位"]
    sh = [c.value for c in s[1]]
    assert sh[-2:] == ["强化之力", "抵抗之力"]


def test_write_json_includes_progression(tmp_path):
    p = tmp_path / "roster.json"
    write_json(str(p), [with_prog(A)], None, None, None, "v", "x", None, [])
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["pets"][0]["strengthen_power"] == 100
    assert d["pets"][0]["progression"]["shenjue"]["stage_level"] == 7
