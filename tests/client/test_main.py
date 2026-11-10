import json
import os

import pytest

import client_main as app
from aoqi_client.resources import FetchError
from tests.client.build import binary_data, make_swf, symbol_class

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def read(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return f.read()


START = b"<r><v>1</v><u><f n=\"battleconfig/battleconfig\" v=\"9\"/></u></r>"
MANIFEST = make_swf([binary_data(1, b'<version><f n="library/interfaces" v="2"/>'
                                    b'<f n="pet/petdictionarydata" v="3"/>'
                                    b'<f n="pet/petdictionarydataupdate" v="4"/></version>'),
                     symbol_class([(1, "DocClass_cls")])])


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
    return {"start~": START, "versiondata~1.swf": MANIFEST,
            "library/interfaces~2": read("interfaces.swf"),
            "pet/petdictionarydata~3": upd,          # 基础表也用增量夹具代替
            "pet/petdictionarydataupdate~4": upd,
            "battleconfig/battleconfig~9": read("battleconfig.swf")}


def write_overrides(tmp_path):
    p = tmp_path / "overrides.json"
    p.write_text('{"207605": {"name": "自致血誓"}}', encoding="utf-8")
    return str(p)


def test_run_end_to_end(tmp_path, table):
    logs = []
    code = app.run(FakeDownloader(table), str(tmp_path / "out"), write_overrides(tmp_path), log=logs.append)
    assert code == 0
    data = json.loads((tmp_path / "out" / "lingchu.json").read_text(encoding="utf-8"))
    by_name = {s["name"]: s for s in data["spirits"]}
    assert "月下玫瑰·薇斯佩拉" not in by_name
    assert all(n.startswith("[灵初]") for n in by_name)
    w = by_name["[灵初]万血之冠·薇斯佩拉"]
    assert [(k["category"], k["name"]) for k in w["skills"]][:2] == [("普通技", "荆冠敕令"), ("超杀技", "自致血誓")]
    assert w["skills"][1]["overridden"] is True
    assert data["version"] == "1"
    assert (tmp_path / "out" / "lingchu.xlsx").exists()   # 输出目录不存在时自动创建
    assert "灵初被动" in w["skills"][-1]["entries"]
    assert "灵初被动" in data["entries"] and "\n" in data["entries"]["灵初被动"]["desc"]
    assert isinstance(data["entry_warnings"], list)
    assert any("完成" in line for line in logs)


def test_run_skips_progression_modules(tmp_path, table):
    # 第二期在 NEEDED 中新增的养成模块与本工具无关，不应下载
    fd = FakeDownloader(table)
    assert app.run(fd, str(tmp_path), "无.json", log=lambda s: None) == 0
    assert len(fd.calls) == 6
    assert not any(m in url for url in fd.calls for m in ("petbadge", "astrolabe", "stargod", "sacred"))


def test_run_download_failure(tmp_path, table):
    t = dict(table)
    t["start~"] = FetchError("断网")
    logs = []
    assert app.run(FakeDownloader(t), str(tmp_path), "无.json", log=logs.append) == 1
    assert any("下载失败" in line for line in logs)


def test_run_corrupt_resource(tmp_path, table):
    # Review Focus 1：截断的资源给出可读报错
    t = dict(table)
    t["battleconfig/battleconfig~9"] = table["battleconfig/battleconfig~9"][:5000]
    logs = []
    assert app.run(FakeDownloader(t), str(tmp_path), "无.json", log=logs.append) == 1
    assert any("解析失败" in line for line in logs)


def test_run_bad_overrides(tmp_path, table):
    p = tmp_path / "o.json"
    p.write_text("{坏", encoding="utf-8")
    logs = []
    assert app.run(FakeDownloader(table), str(tmp_path / "out"), str(p), log=logs.append) == 1
    assert any("o.json" in line for line in logs)


def test_run_xlsx_locked_keeps_json(tmp_path, table, monkeypatch):
    # Review Focus 5
    def locked(*a, **k):
        raise PermissionError("被占用")
    monkeypatch.setattr(app, "write_xlsx", locked)
    logs = []
    assert app.run(FakeDownloader(table), str(tmp_path), "无.json", log=logs.append) == 1
    assert (tmp_path / "lingchu.json").exists()
    assert any("关闭" in line for line in logs)


def test_parse_failure_hints_refresh(tmp_path, table):
    t = dict(table)
    t["battleconfig/battleconfig~9"] = table["battleconfig/battleconfig~9"][:5000]
    logs = []
    app.run(FakeDownloader(t), str(tmp_path), "无.json", log=logs.append)
    assert any("--refresh" in line for line in logs)


def test_main_catches_unexpected_errors(monkeypatch, capsys):
    # 审查 Important #1：兜底捕获，不打印原始堆栈
    def boom(*a, **k):
        raise RuntimeError("意外")
    monkeypatch.setattr(app, "run", boom)
    assert app.main([]) == 1
    out = capsys.readouterr().out
    assert "内部错误" in out and "Traceback" not in out


def test_cli_passes_start_option_to_run(monkeypatch):
    """缓存里有多份内容不同的 start.xml 时，--start 要能传到离线读取。"""
    seen = {}
    monkeypatch.setattr(app, "run",
                        lambda d, out, ov, log=print, offline_cache=False, start=None:
                        seen.update(offline=offline_cache, start=start) or 0)
    assert app.main(["--offline-cache", "--start", "start~1.xml"]) == 0
    assert seen == {"offline": True, "start": "start~1.xml"}


def test_default_overrides_relative_to_script(monkeypatch):
    # 审查 Important #3：从其他目录运行时也能找到修正表
    seen = {}
    monkeypatch.setattr(app, "run",
                        lambda d, out, ov, log=print, offline_cache=False, start=None:
                        seen.setdefault("ov", ov) and 0)
    monkeypatch.chdir(os.path.dirname(FIX))
    app.main([])
    assert seen["ov"] == os.path.join(os.path.dirname(os.path.abspath(app.__file__)), "overrides.json")
