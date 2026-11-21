import base64
import json
import os

import pytest

import roster_main as app
from aoqi_client.capture import CaptureError
from aoqi_client.resources import FetchError
from tests.client.build import binary_data, make_swf, symbol_class
from tests.client.netbuild import POLICY, frame, pcapng, server_segments

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
START = b"<r><v>1</v><u></u></r>"
MANIFEST = make_swf([binary_data(1, b'<version><f n="library/interfaces" v="2"/>'
                                    b'<f n="pet/petdictionarydata" v="3"/>'
                                    b'<f n="pet/petdictionarydataupdate" v="4"/>'
                                    b'<f n="petbadge/petbadgeservice" v="5"/><f n="astrolabe/astrolabeservice" v="6"/>'
                                    b'<f n="stargodv3/stargodservice" v="7"/>'
                                    b'<f n="sacredequipment/sacredequipmentservice" v="8"/></version>'),
                     symbol_class([(1, "DocClass_cls")])])
FP = "4461586#5040#0#6264#0#7559#0#1490#170856#480715#938921#543486"


def read(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return f.read()


def code_of(text):
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


class FakeDownloader:
    def __init__(self, table):
        self.table, self.calls = table, []

    def get_bytes(self, url, cache=True):
        self.calls.append(url)
        for key, value in self.table.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise FetchError("没有 " + url)


@pytest.fixture(scope="module")
def table():
    upd = read("petdictionarydataupdate.swf")
    return {"start~": START, "versiondata~1.swf": MANIFEST, "library/interfaces~2": read("interfaces.swf"),
            "pet/petdictionarydata~3": upd, "pet/petdictionarydataupdate~4": upd,
            "petbadge/petbadgeservice~5": read("petbadgeservice.swf"),
            "astrolabe/astrolabeservice~6": read("astrolabeservice.swf"),
            "stargodv3/stargodservice~7": read("stargodservice.swf"),
            "sacredequipment/sacredequipmentservice~8": read("sacredequipmentservice.swf")}


def raw_pet(iid, name, rid, zdl, fp=FP):
    return {"id": iid, "n": name, "r": rid, "lv": 120, "zdl": zdl, "xzdl": zdl - 1000, "fp": fp,
            "fep": "0.97#2.18#2.34#0.40#0.38#1.58", "sgs": "", "astrolabe": "", "shenjue": "", "badge": ""}


def write_pcap(tmp_path, pets):
    data = POLICY + frame({"_cmd": "logOK"}) + frame({"_cmd": "2_1_10", "pl": pets})
    p = tmp_path / "cap.pcapng"
    p.write_bytes(pcapng(server_segments(data, 700)))
    return str(p)


def write_messages(tmp_path, *messages):
    data = POLICY + b"".join(frame(message) for message in messages)
    p = tmp_path / "cap.pcapng"
    p.write_bytes(pcapng(server_segments(data, 700)))
    return str(p)


PETS = [raw_pet(1, "月下玫瑰·薇斯佩拉", 7606, 30000), raw_pet(2, "神秘精灵", 99999, 31000)]


def test_run_end_to_end(tmp_path, table):
    logs = []
    pcap = write_pcap(tmp_path, PETS)
    code = code_of("{ps[{p0ar2r7605a{p0r7605}}{p4r12345}]}")
    out = tmp_path / "out"
    fd = FakeDownloader(table)
    assert app.run(pcap, code, fd, str(out), log=logs.append) == 0
    d = json.loads((out / "roster.json").read_text(encoding="utf-8"))
    assert [p["instance_id"] for p in d["pets"]] == [2, 1]               # 按战斗力降序
    rose = d["pets"][1]
    assert (rose["base_race_id"], rose["base_name"], rose["quality"]) == (7605, "[灵初]万血之冠·薇斯佩拉", "至臻")
    assert rose["hp"] == 4461586 and rose["speed"] == 1490
    slots = d["formation"]["slots"]
    assert slots[0]["pet"]["name"] == "月下玫瑰·薇斯佩拉" and slots[0]["link_type"] == "神使"
    assert slots[4]["pet"] is None
    assert any("99999" in w for w in d["warnings"]) and any("12345" in w for w in d["warnings"])
    assert (out / "roster.xlsx").exists()
    assert any("阵型 2 格（已匹配 1，未拥有 1）" in line for line in logs)
    assert fd.calls and not any("battleconfig" in url for url in fd.calls)


def test_run_with_only_warehouse_view_records_source_and_history(tmp_path, table):
    logs = []
    raw = raw_pet(40, "仓库精灵", 7606, 28000)
    pcap = write_messages(tmp_path, {"_cmd": "2_1_R", "r": 1, "p": raw})
    assert app.run(pcap, None, FakeDownloader(table), str(tmp_path), log=logs.append) == 0
    d = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))
    assert d["pets"][0]["instance_id"] == 40 and d["pets"][0]["source"] == "仓库"
    assert d["history"][-1]["pack"] == 0 and d["history"][-1]["warehouse"] == 1
    assert d["history"][-1]["count"] == 1
    assert any("完成：精灵 1 只（本次背包 0、仓库 1）" in line for line in logs)


def test_run_without_code(tmp_path, table):
    pcap = write_pcap(tmp_path, PETS)
    assert app.run(pcap, None, FakeDownloader(table), str(tmp_path), log=lambda s: None) == 0
    d = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))
    assert d["formation"] is None


def test_run_lists_unowned_lingchu_warehouse_items(tmp_path, table):
    logs = []
    present = raw_pet(1, "月下玫瑰·薇斯佩拉", 7606, 30000)
    warehouse = {"_cmd": "2_1_S", "es": [
        {"id": 1, "n": "已在背包", "ri": 7606, "lv": 120},
        {"id": 10, "n": "[灵初]待点开", "ri": 7606, "lv": 125}],
        "ns": [{"id": 11, "n": "普通仓库精灵", "ri": 99999, "lv": 80}]}
    pcap = write_messages(tmp_path, {"_cmd": "2_1_10", "pl": [present]}, warehouse)
    assert app.run(pcap, None, FakeDownloader(table), str(tmp_path), log=logs.append) == 0
    d = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))
    assert d["warehouse_pending"]["pets"] == [{
        "instance_id": 10, "name": "[灵初]待点开", "race_id": 7606,
        "base_name": "[灵初]万血之冠·薇斯佩拉", "level": 125, "elite": True}]
    assert any("仓库中还有 1 只灵初精灵没有完整数据" in line for line in logs)
    assert any("[灵初]待点开（125）" in line for line in logs)


def test_run_bad_code(tmp_path, table):
    logs = []
    assert app.run("不存在.pcapng", "AQxx", FakeDownloader(table), str(tmp_path), log=logs.append) == 1
    assert any("阵型代码有误" in line for line in logs)


def test_run_missing_pcap(tmp_path, table):
    logs = []
    assert app.run(str(tmp_path / "无.pcapng"), None, FakeDownloader(table), str(tmp_path), log=logs.append) == 1
    assert any("读取抓包失败" in line for line in logs)


def test_run_no_pet_list(tmp_path, table):
    p = tmp_path / "c.pcapng"
    p.write_bytes(pcapng(server_segments(POLICY + frame({"_cmd": "x"}), 500)))
    logs = []
    assert app.run(str(p), None, FakeDownloader(table), str(tmp_path), log=logs.append) == 1
    assert any("重新登录" in line for line in logs)


def test_run_download_failure(tmp_path, table):
    t = dict(table)
    t["start~"] = FetchError("断网")
    logs = []
    assert app.run(write_pcap(tmp_path, PETS), None, FakeDownloader(t), str(tmp_path), log=logs.append) == 1
    assert any("资源下载失败" in line for line in logs)


def test_run_corrupt_dictionary(tmp_path, table):
    t = dict(table)
    t["library/interfaces~2"] = table["library/interfaces~2"][:3000]
    logs = []
    assert app.run(write_pcap(tmp_path, PETS), None, FakeDownloader(t), str(tmp_path), log=logs.append) == 1
    assert any("--refresh" in line for line in logs)


def test_run_bad_slot_structure(tmp_path, table):
    logs = []
    code = code_of("{ps[{p9r7605}]}")
    assert app.run(write_pcap(tmp_path, PETS), code, FakeDownloader(table), str(tmp_path), log=logs.append) == 1
    assert any("0–8" in line for line in logs)


def test_run_xlsx_locked_keeps_json(tmp_path, table, monkeypatch):
    def locked(*a, **k):
        raise PermissionError("被占用")
    monkeypatch.setattr(app, "write_xlsx", locked)
    logs = []
    assert app.run(write_pcap(tmp_path, PETS), None, FakeDownloader(table), str(tmp_path), log=logs.append) == 1
    assert (tmp_path / "roster.json").exists() and any("关闭" in line for line in logs)


def test_main_requires_admin_without_pcap(capsys):
    assert app.main([], admin=lambda: False) == 1
    assert "管理员" in capsys.readouterr().out


def test_main_bad_code_fails_before_capture(capsys):
    called = []
    assert app.main(["--code", "坏代码"], admin=lambda: True, capture=lambda d: called.append(d)) == 1
    assert called == [] and "阵型代码有误" in capsys.readouterr().out


def test_main_captures_then_runs(monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(app, "run", lambda pcap, code, d, out, **kw: seen.update(pcap=pcap, out=out) or 0)
    assert app.main(["--capture-dir", "cap", "--out", "o"], admin=lambda: True,
                    capture=lambda d: os.path.join(d, "x.pcapng")) == 0
    assert seen == {"pcap": os.path.join("cap", "x.pcapng"), "out": "o"}
    assert "--pcap" in capsys.readouterr().out


def test_main_capture_error(capsys):
    def fail(d):
        raise CaptureError("拒绝访问")
    assert app.main([], admin=lambda: True, capture=fail) == 1
    assert "抓包失败：拒绝访问" in capsys.readouterr().out


def test_main_pcap_skips_admin_check(monkeypatch):
    monkeypatch.setattr(app, "run", lambda pcap, code, d, out, **kw: 0)
    assert app.main(["--pcap", "a.pcapng"], admin=lambda: False) == 0


def test_main_keyboard_interrupt(capsys):
    def interrupted(d):
        raise KeyboardInterrupt
    assert app.main([], admin=lambda: True, capture=interrupted) == 1
    assert "已取消" in capsys.readouterr().out


def test_main_catches_unexpected_errors(monkeypatch, capsys):
    def boom(*a, **k):
        raise RuntimeError("意外")
    monkeypatch.setattr(app, "run", boom)
    assert app.main(["--pcap", "a"]) == 1
    out = capsys.readouterr().out
    assert "内部错误" in out and "Traceback" not in out


def test_default_dirs_relative_to_script(monkeypatch, tmp_path):
    # 审查（上调为 Important）：管理员 PowerShell 默认在 system32，默认目录不能跟着当前目录走
    here = os.path.dirname(os.path.abspath(app.__file__))
    seen = {}
    monkeypatch.setattr(app, "run", lambda pcap, code, d, out, **kw: seen.update(cache=d.cache_dir, out=out) or 0)
    monkeypatch.chdir(str(tmp_path))
    caps = []
    assert app.main([], admin=lambda: True, capture=lambda d: caps.append(d) or "x.pcapng") == 0
    assert seen == {"cache": os.path.join(here, "cache"), "out": os.path.join(here, "output")}
    assert caps == [os.path.join(here, "capture")]


# 雍华绮羽·女帝的真实养成编码与服务器分项特殊属性
EMPRESS = {"sgs": "66:8:66#65:8:65#67:8:67#69:8:69#76:8:76#86:8:86#70:8:70#74:8:80",
           "astrolabe": "0:1|1:1#357:1:1|1:1#353:1:0|1:1#351:1:1|1:1#355:1:0|420:1:1",
           "shenjue": "1042#1#12|8:7", "badge": "615:7#403:1|616:7#404:1",
           "sgep": "0.66#0.88#0.00#0.00#0.00#0.88", "bep": "0.21#0.28#0.28#0.28#0.28#0.28",
           "aep": "0.00#0.92#0.00#0.00#0.00#0.32"}


def test_run_decodes_progression(tmp_path, table):
    logs = []
    pets = [dict(raw_pet(2102, "雍华绮羽·女帝", 7606, 31750), **EMPRESS), raw_pet(2, "神秘精灵", 99999, 100)]
    pcap = write_pcap(tmp_path, pets)
    assert app.run(pcap, None, FakeDownloader(table), str(tmp_path), log=logs.append) == 0
    d = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))
    e = d["pets"][0]
    assert (e["strengthen_power"], e["resist_power"]) == (100, 84)
    assert e["progression"]["summary"]["shenjue"] == "神·通灵师源兽 星8 阶7"
    assert d["pets"][1]["strengthen_power"] == 0                  # 没有养成编码的精灵
    assert any("养成自检不一致 0 只" in line for line in logs)


def test_run_self_check_mismatch_counted(tmp_path, table):
    logs = []
    bad = dict(raw_pet(2102, "雍华绮羽·女帝", 7606, 31750), **dict(EMPRESS, bep="0#0#0#0#0#0"))
    assert app.run(write_pcap(tmp_path, [bad]), None, FakeDownloader(table), str(tmp_path), log=logs.append) == 0
    assert any("养成自检不一致 1 只" in line for line in logs)
    assert any("元魂特殊属性与服务器不一致" in line for line in logs)


def test_run_config_failure_keeps_phase1_output(tmp_path, table):
    t = dict(table)
    t["petbadge/petbadgeservice~5"] = make_swf([binary_data(1, b"<x/>"), symbol_class([(1, "Other")])])
    logs = []
    pets = [dict(raw_pet(2102, "雍华绮羽·女帝", 7606, 31750), **EMPRESS)]
    assert app.run(write_pcap(tmp_path, pets), None, FakeDownloader(t), str(tmp_path), log=logs.append) == 0
    d = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))
    assert "progression" not in d["pets"][0] and d["pets"][0]["hp"] == 4461586
    assert any("养成配置加载失败" in w for w in d["warnings"])
    assert (tmp_path / "roster.xlsx").exists()


def test_run_progression_download_failure_falls_back(tmp_path, table):
    # 养成模块下载失败（例如游戏改了模块路径）时，第一期功能照常输出
    t = dict(table)
    t["stargodv3/stargodservice~7"] = FetchError("404")
    logs = []
    pets = [dict(raw_pet(2102, "雍华绮羽·女帝", 7606, 31750), **EMPRESS)]
    assert app.run(write_pcap(tmp_path, pets), None, FakeDownloader(t), str(tmp_path), log=logs.append) == 0
    d = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))
    assert d["pets"][0]["hp"] == 4461586 and "progression" not in d["pets"][0]
    assert any("养成配置下载失败" in w for w in d["warnings"])
    assert not any("养成自检" in line for line in logs)


def test_summary_printed_after_warnings(tmp_path, table):
    # 审查 Important 3：大量 warning 时汇总行不能被刷到上面去
    logs = []
    pets = [raw_pet(1, "神秘精灵", 99999, 100)]
    assert app.run(write_pcap(tmp_path, pets), None, FakeDownloader(table), str(tmp_path), log=logs.append) == 0
    w_idx = max(i for i, line in enumerate(logs) if "99999" in line)
    s_idx = [i for i, line in enumerate(logs) if line.startswith("完成：")][0]
    assert s_idx > w_idx


def test_run_merges_into_previous_export(tmp_path, table):
    first = write_pcap(tmp_path, PETS)
    assert app.run(first, None, FakeDownloader(table), str(tmp_path), log=lambda s: None) == 0
    second_dir = tmp_path / "second"
    second_dir.mkdir()
    updated = dict(raw_pet(1, "月下玫瑰·薇斯佩拉", 7606, 35000))
    second = write_pcap(second_dir, [updated, raw_pet(3, "新精灵", 7606, 20000)])
    logs = []
    assert app.run(second, None, FakeDownloader(table), str(tmp_path), log=logs.append) == 0
    d = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))
    assert [p["instance_id"] for p in d["pets"]] == [2, 1, 3]          # 旧顺序保留，新精灵追加在末尾
    assert d["pets"][1]["power"] == 35000                              # 抓到的精灵更新为新数据
    assert d["count"] == 3 and len(d["history"]) == 2
    assert all(p["last_seen"] for p in d["pets"])
    assert any("更新 1，新增 1），保留未抓到的 1 只" in line for line in logs)


def test_run_carries_pending_without_list_and_removes_captured_instances(tmp_path, table):
    first_dir = tmp_path / "first"
    first_dir.mkdir()
    first = write_messages(first_dir, {"_cmd": "2_1_S", "es": [
        {"id": 10, "n": "灵初甲", "ri": 7606, "lv": 120},
        {"id": 11, "n": "灵初乙", "ri": 7606, "lv": 121}], "ns": []},
        {"_cmd": "2_1_R", "r": 1, "p": raw_pet(99, "已有完整精灵", 7606, 10000)})
    assert app.run(first, None, FakeDownloader(table), str(tmp_path), log=lambda s: None) == 0
    original = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))["warehouse_pending"]
    second_dir = tmp_path / "second"
    second_dir.mkdir()
    second = write_messages(second_dir, {"_cmd": "2_1_R", "r": 1,
                                         "p": raw_pet(10, "灵初甲", 7606, 28000)})
    assert app.run(second, None, FakeDownloader(table), str(tmp_path), log=lambda s: None) == 0
    d = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))
    assert d["warehouse_pending"]["captured_at"] == original["captured_at"]
    assert [p["instance_id"] for p in d["warehouse_pending"]["pets"]] == [11]


def test_run_replace_overwrites(tmp_path, table):
    assert app.run(write_pcap(tmp_path, PETS), None, FakeDownloader(table), str(tmp_path), log=lambda s: None) == 0
    one = tmp_path / "one"
    one.mkdir()
    pcap = write_pcap(one, [raw_pet(3, "新精灵", 7606, 20000)])
    assert app.run(pcap, None, FakeDownloader(table), str(tmp_path), log=lambda s: None, replace=True) == 0
    d = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))
    assert [p["instance_id"] for p in d["pets"]] == [3]


def test_run_refuses_to_overwrite_unreadable_export(tmp_path, table):
    (tmp_path / "roster.json").write_text("{坏", encoding="utf-8")
    logs = []
    assert app.run(write_pcap(tmp_path, PETS), None, FakeDownloader(table), str(tmp_path), log=logs.append) == 1
    assert (tmp_path / "roster.json").read_text(encoding="utf-8") == "{坏"
    assert any("--replace" in line for line in logs)


def test_main_passes_replace(monkeypatch):
    seen = {}
    monkeypatch.setattr(app, "run", lambda pcap, code, d, out, **kw: seen.update(kw) or 0)
    assert app.main(["--pcap", "a.pcapng", "--replace"], admin=lambda: False) == 0
    assert seen == {"replace": True}


def test_roster_captures_and_reads_port_8001_for_air_aoqi(tmp_path, monkeypatch):
    from aoqi_client.gamemsg import PET_LIST_CMD
    from tests.client.netbuild import ether, frame, ip_tcp, pcapng

    pkt = ether(ip_tcp("124.222.112.146", "192.168.3.8", 8001, 61695, 1, frame({"_cmd": PET_LIST_CMD, "pl": PETS})))
    pcap_path = tmp_path / "air-8001.pcapng"
    pcap_path.write_bytes(pcapng([pkt]))
    pets, warnings, _ts, _wh = app.load_pets(str(pcap_path))
    assert len(pets) == len(PETS) and warnings == []

    captured = {}

    def fake_capture(out_dir, ports=None):
        captured["ports"] = ports
        return str(pcap_path)

    monkeypatch.setattr(app, "run", lambda pcap, code, d, out, **kw: 0)
    assert app.main([], admin=lambda: True, capture=fake_capture) == 0
    assert captured["ports"] == (8000, 8001)
