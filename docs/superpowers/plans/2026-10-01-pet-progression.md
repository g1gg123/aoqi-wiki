# 养成信息解码与强化/抵抗之力（第二期）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把每只精灵的星神、天迹星轮、源兽神觉、元魂编码解成名称、等级和状态，按客户端的算法算出强化之力和抵抗之力，并加入 JSON 和 Excel（摘要列 + 「养成明细」表）。

**Architecture:**

- 新增 `progconfig`：从 4 个官方服务模块中读出配置，包括 3 份内嵌 XML 和 1 份代码常量；
- 新增 `progression`：用纯函数完成解码、生效判断、强化/抵抗计算，以及与服务器分项特殊属性的自检；
- `roster_main` 在图鉴之后调用这两个模块。养成模块下载或解析失败时只记 warning，第一期功能照常输出；
- `roster_export` 增加列和明细表。

**Tech Stack:** Python 3.8 标准库（xml.etree、re、math）、openpyxl、pytest。不新增依赖。

**Spec:** `docs/superpowers/specs/2026-10-01-pet-progression-design.md`

## Global Constraints

- 兼容 Python 3.8：不用 `list[int]` 这类运行时泛型注解，不用 `match` 语句，不用 `str.removeprefix`。
- 代码注释、日志、报错信息一律使用简体中文。
- 不新增第三方依赖。
- 养成模块路径固定为：`petbadge/petbadgeservice`、`astrolabe/astrolabeservice`、`stargodv3/stargodservice`、`sacredequipment/sacredequipmentservice`。对应的 `NEEDED` 键名分别是 `petbadgeservice`、`astrolabeservice`、`stargodservice`、`sacredequipmentservice`。
- 强化之力 = floor(「强化之力」+「强化之力装备」)，抵抗之力同理；只累加 `active` 为 True 的项。
- 自检对应关系：星神 ↔ `sgep`，元魂 ↔ `bep`，天迹星轮 ↔ `aep`；容差为 0.005。
- 养成配置下载失败或加载失败时，**不退出**：记 warning，第一期的输出照常生成。
- **不提交任何真实抓包**；新增的 4 个模块夹具是官方公开的静态资源，可以提交。
- 每个任务完成后运行全部测试：`python -m pytest -q`，必须全部通过。

## Review Focus

- 养成模块下载失败（游戏改了模块路径，或者网络错误）：第一期输出照常生成，并有 warning。Task 5 的 `test_run_progression_download_failure_falls_back` 覆盖。
- 编号为 0 的空槽（星神空槽、没有专属元魂）：跳过，不报「找不到编号」。Task 3 的 `test_decode_stargod_empty_slot_and_unknown`、`test_decode_badge` 覆盖。
- 游戏改了编码格式（段数变化、出现非整数）：只记 warning，不让整个程序崩溃。Task 3 的 `test_bad_formats_only_warn` 覆盖。
- 精灵带有传说石：强化/抵抗可能算少了，要提示使用者。Task 3 的 `test_decode_pet_warnings_prefixed_and_lss` 覆盖。
- 星神是用「万变红星」或「万变金星」转化来的：名称取转化后的星神，并标出实际装备的星。Task 3 的 `test_decode_stargod` 和 `test_summary` 覆盖。

---

### Task 1: 资源清单新增 4 个养成模块

**Files:**
- Modify: `aoqi_client/resources.py`（`NEEDED`）
- Modify: `client_main.py`（调用 `fetch_all` 时传 `keys`）
- Test: `tests/client/test_resources.py`、`tests/client/test_main.py`

**Interfaces:**
- Produces: `resources.NEEDED` 新增键 `petbadgeservice`、`astrolabeservice`、`stargodservice`、`sacredequipmentservice`；`client_main.KEYS`（它只下载这 4 个资源：interfaces、petdictionarydata、petdictionarydataupdate、battleconfig）。

- [ ] **Step 1: 改测试**

用下面的内容整体替换 `tests/client/test_resources.py`。改动有两处：`MANIFEST_XML` 加上 4 个模块；`test_fetch_all` 断言会下载全部 8 个资源。

```python
import pytest
import requests

from aoqi_client.resources import (BASE, Downloader, FetchError, ResourceError, fetch_all,
                                   parse_start, parse_versiondata, resolve)
from tests.client.build import binary_data, make_swf, symbol_class

START = """
<r><t>open</t><v>20260930468207480</v><m />
<u><f n="battleconfig/battleconfig" v="260930372598462" /><f n="skin/a1" v="9" /></u></r>"""

MANIFEST_XML = ('﻿<?xml version="1.0" encoding="utf-8"?>\n<version releaseDate="20260930">'
                '<f n="library/interfaces" v="11" s="1"/><f n="pet/petdictionarydata" v="22"/>'
                '<f n="pet/petdictionarydataupdate" v="33"/><f n="battleconfig/battleconfig" v="44"/>'
                '<f n="petbadge/petbadgeservice" v="55"/><f n="astrolabe/astrolabeservice" v="66"/>'
                '<f n="stargodv3/stargodservice" v="77"/><f n="sacredequipment/sacredequipmentservice" v="88"/>'
                '</version>')


def versiondata_swf():
    return make_swf([binary_data(1, MANIFEST_XML.encode("utf-8")),
                     symbol_class([(1, "mmo.versiondata.DocClass_cls")])], sig=b"CWS")


def test_parse_start_with_bom_and_whitespace():
    # Review Focus 2
    v, overrides = parse_start(START)
    assert v == "20260930468207480"
    assert overrides == {"battleconfig/battleconfig": "260930372598462", "skin/a1": "9"}


def test_parse_start_missing_version():
    with pytest.raises(ResourceError):
        parse_start("<r><u/></r>")
    with pytest.raises(ResourceError):
        parse_start("不是 XML")


def test_parse_versiondata():
    m = parse_versiondata(versiondata_swf())
    assert m["library/interfaces"] == "11" and m["battleconfig/battleconfig"] == "44"


def test_parse_versiondata_without_manifest():
    with pytest.raises(ResourceError):
        parse_versiondata(make_swf([binary_data(1, b"<other/>")]))


def test_resolve_prefers_override():
    m = {"battleconfig/battleconfig": "44", "pet/petdictionarydata": "22"}
    o = {"battleconfig/battleconfig": "260930372598462"}
    assert resolve("battleconfig/battleconfig", o, m) == BASE + "battleconfig/battleconfig~260930372598462.swf"
    assert resolve("pet/petdictionarydata", o, m) == BASE + "pet/petdictionarydata~22.swf"
    with pytest.raises(ResourceError):
        resolve("library/nothing", o, m)


class Resp:
    def __init__(self, status, content):
        self.status_code, self.content = status, content


class Session:
    def __init__(self, results):
        self.results, self.calls = list(results), []

    def get(self, url, timeout=None, headers=None):
        self.calls.append(url)
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class Clock:
    def __init__(self):
        self.now, self.sleeps = 0.0, []

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += s

    def clock(self):
        return self.now


def make(tmp_path, results, **kw):
    c, s = Clock(), Session(results)
    return Downloader(str(tmp_path), session=s, sleep=c.sleep, clock=c.clock, **kw), s, c


def test_downloader_caches_by_url_path(tmp_path):
    d, s, _ = make(tmp_path, [Resp(200, b"FWS-data")])
    url = BASE + "pet/petdictionarydata~22.swf"
    assert d.get_bytes(url) == b"FWS-data"
    assert (tmp_path / "play" / "pet" / "petdictionarydata~22.swf").read_bytes() == b"FWS-data"
    assert d.get_bytes(url) == b"FWS-data" and len(s.calls) == 1


def test_downloader_no_cache_flag(tmp_path):
    d, s, _ = make(tmp_path, [Resp(200, b"a"), Resp(200, b"b")])
    url = BASE + "start~1.xml"
    assert d.get_bytes(url, cache=False) == b"a"
    assert d.get_bytes(url, cache=False) == b"b"
    assert not list(tmp_path.rglob("*.xml"))


def test_downloader_retry_and_give_up(tmp_path):
    d, s, c = make(tmp_path, [requests.ConnectionError("断"), Resp(404, b"")] + [requests.Timeout("慢")] * 2, delay=0)
    with pytest.raises(FetchError):
        d.get_bytes(BASE + "x~1.swf")
    assert len(s.calls) == 4
    assert [x for x in c.sleeps if x >= 1] == [1, 2, 4]
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_downloader_refresh(tmp_path):
    f = tmp_path / "play" / "x~1.swf"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"CWS-old")
    d, _, _ = make(tmp_path, [Resp(200, b"CWS-new")], refresh=True)
    assert d.get_bytes(BASE + "x~1.swf") == b"CWS-new"


class FakeDownloader:
    def __init__(self, table):
        self.table, self.calls = table, []

    def get_bytes(self, url, cache=True):
        self.calls.append((url, cache))
        for key, value in self.table.items():
            if key in url:
                return value
        raise FetchError("没有 " + url)


def test_fetch_all():
    fd = FakeDownloader({
        "start~": START.encode("utf-8"),
        "versiondata~20260930468207480.swf": versiondata_swf(),
        "library/interfaces~11": b"I", "pet/petdictionarydata~22": b"P",
        "pet/petdictionarydataupdate~33": b"U", "battleconfig/battleconfig~260930372598462": b"B",
        "petbadge/petbadgeservice~55": b"1", "astrolabe/astrolabeservice~66": b"2",
        "stargodv3/stargodservice~77": b"3", "sacredequipment/sacredequipmentservice~88": b"4",
    })
    res = fetch_all(fd, now_ms=1234, log=lambda s: None)
    assert res.files == {"interfaces": b"I", "petdictionarydata": b"P",
                         "petdictionarydataupdate": b"U", "battleconfig": b"B",
                         "petbadgeservice": b"1", "astrolabeservice": b"2",
                         "stargodservice": b"3", "sacredequipmentservice": b"4"}
    assert res.version == "20260930468207480"
    assert fd.calls[0] == (BASE + "start~1234.xml", False)
    assert res.urls["battleconfig"].endswith("battleconfig~260930372598462.swf")


def test_fetch_all_only_requested_keys():
    fd = FakeDownloader({
        "start~": START.encode("utf-8"),
        "versiondata~20260930468207480.swf": versiondata_swf(),
        "library/interfaces~11": b"I", "pet/petdictionarydata~22": b"P",
        "pet/petdictionarydataupdate~33": b"U",
    })
    res = fetch_all(fd, now_ms=1, log=lambda s: None,
                    keys=("interfaces", "petdictionarydata", "petdictionarydataupdate"))
    assert res.files == {"interfaces": b"I", "petdictionarydata": b"P", "petdictionarydataupdate": b"U"}
    assert not any("battleconfig" in url for url, _ in fd.calls)


def test_non_swf_200_response_is_not_cached(tmp_path):
    # 审查 Important #2：CDN 返回 200 的错误页不能写入缓存
    d, s, _ = make(tmp_path, [Resp(200, b"<html>error</html>")] * 4, delay=0)
    with pytest.raises(FetchError, match="SWF"):
        d.get_bytes(BASE + "pet/x~1.swf")
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_non_swf_check_skips_xml(tmp_path):
    d, _, _ = make(tmp_path, [Resp(200, b"<r/>")])
    assert d.get_bytes(BASE + "start~1.xml", cache=False) == b"<r/>"
```

用下面的内容整体替换 `tests/client/test_main.py`。改动有两处：`FakeDownloader` 记录每次调用；新增 `test_run_skips_progression_modules`。

```python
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


def test_default_overrides_relative_to_script(monkeypatch):
    # 审查 Important #3：从其他目录运行时也能找到修正表
    seen = {}
    monkeypatch.setattr(app, "run", lambda d, out, ov, log=print: seen.setdefault("ov", ov) and 0)
    monkeypatch.chdir(os.path.dirname(FIX))
    app.main([])
    assert seen["ov"] == os.path.join(os.path.dirname(os.path.abspath(app.__file__)), "overrides.json")
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest -q tests/client/test_resources.py tests/client/test_main.py`
Expected: 1 failed（`test_fetch_all`，`res.files` 里缺少 4 个新键），其余通过。

- [ ] **Step 3: 在 `NEEDED` 中加入 4 个模块**

用下面的内容整体替换 `aoqi_client/resources.py`：

```python
"""资源版本解析（start.xml + versiondata）与带缓存的下载器。"""
import os
import time
import xml.etree.ElementTree as ET
from collections import namedtuple
from urllib.parse import urlparse

import requests

from aoqi_client.swf import SwfError, binary_blobs

BASE = "https://aoqi.100bt.com/play/"
NEEDED = {
    "interfaces": "library/interfaces",
    "petdictionarydata": "pet/petdictionarydata",
    "petdictionarydataupdate": "pet/petdictionarydataupdate",
    "battleconfig": "battleconfig/battleconfig",
    # 养成配置（星神 / 天迹星轮 / 源兽神觉 / 元魂）
    "petbadgeservice": "petbadge/petbadgeservice",
    "astrolabeservice": "astrolabe/astrolabeservice",
    "stargodservice": "stargodv3/stargodservice",
    "sacredequipmentservice": "sacredequipment/sacredequipmentservice",
}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

Resources = namedtuple("Resources", "files version urls")


class ResourceError(Exception):
    pass


class FetchError(Exception):
    pass


def parse_start(text):
    """返回 (版本清单版本号, 热更新覆盖表 {路径: 版本})。"""
    try:
        root = ET.fromstring(text.lstrip("﻿ \r\n\t"))
    except ET.ParseError as e:
        raise ResourceError("start.xml 不是有效的 XML：%s" % e)
    version = (root.findtext("v") or "").strip()
    if not version:
        raise ResourceError("start.xml 缺少 <v> 版本号")
    overrides = {f.get("n"): f.get("v") for f in root.iter("f") if f.get("n") and f.get("v")}
    return version, overrides


def parse_versiondata(swf_bytes):
    """从 versiondata SWF 内嵌的 <version> XML 读出 {路径: 版本}。"""
    try:
        blobs = binary_blobs(swf_bytes)
    except SwfError as e:
        raise ResourceError("版本清单 SWF 损坏：%s" % e)
    for blob in blobs.values():
        text = blob.decode("utf-8", "replace").lstrip("﻿")
        if "<version" not in text[:300]:
            continue
        try:
            root = ET.fromstring(text)
        except ET.ParseError as e:
            raise ResourceError("版本清单 XML 无效：%s" % e)
        return {f.get("n"): f.get("v") for f in root.iter("f") if f.get("n") and f.get("v")}
    raise ResourceError("版本清单 SWF 中没有 <version> 数据")


def resolve(path, overrides, manifest):
    version = overrides.get(path) or manifest.get(path)
    if not version:
        raise ResourceError("版本清单中找不到资源 %s" % path)
    return "%s%s~%s.swf" % (BASE, path, version)


class Downloader:
    def __init__(self, cache_dir, delay=0.5, retries=3, refresh=False,
                 session=None, sleep=time.sleep, clock=time.monotonic):
        self.cache_dir = cache_dir
        self.delay = delay
        self.retries = retries
        self.refresh = refresh
        self.session = session or requests.Session()
        self.sleep = sleep
        self.clock = clock
        self._last = None

    def get_bytes(self, url, cache=True):
        path = os.path.join(self.cache_dir, *urlparse(url).path.strip("/").split("/"))
        if cache and not self.refresh and os.path.exists(path):
            with open(path, "rb") as f:
                return f.read()
        data = self._download(url)
        if cache:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"  # 先写临时文件再替换，避免残缺缓存
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        return data

    def _download(self, url):
        last_err = None
        for attempt in range(self.retries + 1):
            if attempt:
                self.sleep(2 ** (attempt - 1))  # 1s、2s、4s
            self._throttle()
            try:
                r = self.session.get(url, timeout=15, headers={"User-Agent": UA})
                if r.status_code != 200:
                    raise FetchError("HTTP %d" % r.status_code)
                # CDN 偶尔返回 200 的错误页：.swf 内容必须带 SWF 签名，否则不缓存、按失败重试
                if url.endswith(".swf") and r.content[:3] not in (b"FWS", b"CWS", b"ZWS"):
                    raise FetchError("返回内容不是 SWF 文件")
                return r.content
            except (requests.RequestException, FetchError) as e:
                last_err = e
        raise FetchError("%s 下载失败：%s" % (url, last_err))

    def _throttle(self):
        if self._last is not None:
            wait = self.delay - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = self.clock()


def fetch_all(downloader, now_ms=None, log=print, keys=None):
    """按 start.xml → versiondata → 各资源 的顺序下载，返回 Resources。

    keys 为 NEEDED 中的键名列表，只下载这些资源；为 None 时全部下载。
    """
    stamp = now_ms if now_ms is not None else int(time.time() * 1000)
    start = downloader.get_bytes("%sstart~%d.xml" % (BASE, stamp), cache=False)
    version, overrides = parse_start(start.decode("utf-8", "replace"))
    log("资源版本：%s（热更新覆盖 %d 项）" % (version, len(overrides)))
    manifest = parse_versiondata(downloader.get_bytes("%sversiondata~%s.swf" % (BASE, version)))
    files, urls = {}, {}
    for key, path in NEEDED.items():
        if keys is not None and key not in keys:
            continue
        urls[key] = resolve(path, overrides, manifest)
        log("下载 %s" % urls[key])
        files[key] = downloader.get_bytes(urls[key])
    return Resources(files, version, urls)
```

- [ ] **Step 4: 运行测试，确认 client_main 受到影响**

Run: `python -m pytest -q tests/client/test_resources.py tests/client/test_main.py`
Expected: `test_resources` 全部通过；`test_main` 有 6 个失败。原因是 `client_main` 会去下载全部 `NEEDED`，而夹具的版本清单里没有这 4 个养成模块。

- [ ] **Step 5: `client_main` 只取自己需要的资源**

用下面的内容整体替换 `client_main.py`：

```python
"""解析奥奇传说客户端资源，导出 [灵初] 本体精灵的技能表（JSON + Excel）。"""
import argparse
import os
import sys

from aoqi_client.abc import AbcError
from aoqi_client.avm import AvmError
from aoqi_client.export import write_json, write_xlsx
from aoqi_client.extract import ExtractError, create_param_names, extract_pets, extract_skills
from aoqi_client.lingchu import build_spirits, load_overrides, missing_skills
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all
from aoqi_client.swf import SwfError

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = ("interfaces", "petdictionarydata", "petdictionarydataupdate", "battleconfig")


def run(downloader, out_dir, overrides_path, log=print):
    try:
        res = fetch_all(downloader, log=log, keys=KEYS)
    except (FetchError, ResourceError) as e:
        log("资源下载失败：%s" % e)
        return 1

    try:
        names = create_param_names(res.files["interfaces"])
        pets = extract_pets(res.files["petdictionarydata"], names)
        pets.update(extract_pets(res.files["petdictionarydataupdate"], names))
        skills = extract_skills(res.files["battleconfig"])
        overrides = load_overrides(overrides_path)
        spirits = build_spirits(pets, skills, overrides)
    except (SwfError, AbcError, AvmError, ExtractError, ValueError) as e:
        log("解析失败：%s（如果是缓存文件损坏，可加 --refresh 重新下载）" % e)
        return 1
    log("图鉴记录 %d 条，技能 %d 个，名称修正 %d 条" % (len(pets), len(skills), len(overrides)))
    if not spirits:
        log("警告：没有筛选出任何 [灵初] 本体，资源结构可能已变化")
        return 1
    warnings = missing_skills(spirits)

    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "lingchu.json")
    xlsx_path = os.path.join(out_dir, "lingchu.xlsx")
    write_json(json_path, spirits, res.version, warnings)
    code = 0
    try:
        write_xlsx(xlsx_path, spirits)
    except PermissionError:
        log("无法写入 %s：文件可能正被 Excel 打开，请关闭后重新运行" % xlsx_path)
        code = 1

    forms = len({s["name"] for s in spirits if s["form"]})
    fixed = sum(1 for s in spirits for k in s["skills"] if k["overridden"])
    log("完成：%d 条 [灵初] 本体（%d 个名字，同名多形态 %d 组），人工修正 %d 处，未找到技能 %d 个" % (
        len(spirits), len({s["name"] for s in spirits}), forms, fixed, len(warnings)))
    for w in warnings:
        log("  未找到技能 %s（%s %s）" % (w["skill_id"], w["name"], w["field"]))
    log("输出：%s%s" % (json_path, "" if code else "，" + xlsx_path))
    return code


def main(argv=None):
    # Windows 控制台可能是 GBK，遇到无法编码的字符时替换，不让程序崩溃
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="解析奥奇传说客户端资源，导出 [灵初] 精灵技能表")
    p.add_argument("--refresh", action="store_true", help="忽略缓存，重新下载资源")
    p.add_argument("--delay", type=float, default=0.5, help="两次请求之间的最小间隔（秒）")
    p.add_argument("--out", default="output", help="输出目录")
    p.add_argument("--cache", default="cache", help="缓存目录")
    p.add_argument("--overrides", default=os.path.join(HERE, "overrides.json"),
                   help="手动名称修正表（默认为程序目录下的 overrides.json）")
    a = p.parse_args(argv)
    try:
        return run(Downloader(a.cache, delay=a.delay, refresh=a.refresh), a.out, a.overrides)
    except Exception as e:  # 兜底：资源结构变化等意外情况，给出可读提示而不是堆栈
        print("内部错误：%s: %s（可尝试加 --refresh 重新下载；如仍失败，说明资源结构可能已变化）"
              % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 6: 运行全部测试并提交**

Run: `python -m pytest -q`
Expected: 173 passed

```bash
git add aoqi_client/resources.py client_main.py tests/client/test_resources.py tests/client/test_main.py
git commit -m "feat: 资源清单新增 4 个养成模块，client_main 只下载所需资源"
```

---

### Task 2: 养成配置读取（progconfig）

**Files:**
- Create: `tests/client/fixtures/petbadgeservice.swf`、`astrolabeservice.swf`、`stargodservice.swf`、`sacredequipmentservice.swf`
- Create: `aoqi_client/progconfig.py`
- Test: `tests/client/test_progconfig.py`

**Interfaces:**
- Consumes: `swf.binary_blobs`、`swf.abc_blocks`、`abc.AbcFile`、`avm.evaluate_cinit`（现有代码）。
- Produces:
  - `ConfigError(Exception)`；
  - `ProgConfig(badge, astrolabe, stargod, shenjue)`，4 个 dict 的键都是 int 编号：
    - `badge`：`{id: {"name", "type": int, "effect", "props", "levels": {lv: {"name", "effect", "props"}}}}`；
    - `astrolabe`：`{id: {"name", "kind", "basic", "twinkle_desc", "twinkle_props"}}`，`kind` 取值为「核心」「连结」「星灵」「专属星灵」；
    - `stargod`：`{id: {"name", "levels": {lv: {"props", "desc"}}}}`；
    - `shenjue`：`{id: {"name", "desc"}}`；
  - `load_config(files) -> ProgConfig`，其中 `files` 必须包含 4 个养成模块的键。

- [ ] **Step 1: 准备夹具**

从本机缓存复制 4 个模块（缓存中的文件名带版本号）。缓存是第一期运行 `roster_main.py` 时生成的；如果没有，先运行一次 `python roster_main.py --pcap capture/pets.pcapng`。不过 Task 5 之前程序还不会下载这 4 个模块，这时可以改用下面这条命令单独下载：`python -c "from aoqi_client.resources import Downloader, fetch_all; fetch_all(Downloader('cache'), keys=('petbadgeservice','astrolabeservice','stargodservice','sacredequipmentservice'))"`。

```bash
for m in petbadge/petbadgeservice astrolabe/astrolabeservice stargodv3/stargodservice sacredequipment/sacredequipmentservice; do cp "$(ls cache/play/$m~*.swf | head -1)" "tests/client/fixtures/$(basename $m).swf"; done
ls -la tests/client/fixtures
```

Expected: 新增 4 个文件，大小约为 31KB、41KB、244KB、38KB。

- [ ] **Step 2: 写失败的测试 `tests/client/test_progconfig.py`**

```python
import os

import pytest

from aoqi_client.progconfig import ConfigError, load_config
from tests.client.build import binary_data, make_swf, symbol_class

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
MODULES = ("petbadgeservice", "astrolabeservice", "stargodservice", "sacredequipmentservice")


def read(name):
    with open(os.path.join(FIX, name + ".swf"), "rb") as f:
        return f.read()


@pytest.fixture(scope="module")
def files():
    return {m: read(m) for m in MODULES}


@pytest.fixture(scope="module")
def cfg(files):
    return load_config(files)


def test_badge(cfg):
    b = cfg.badge[616]
    assert b["name"] == "神盾·锤炼技巧" and b["type"] == 0
    assert b["levels"][7]["name"] == "7级神盾·锤炼技巧"
    assert "抵抗之力+84#强化之力+100" in b["levels"][7]["props"]
    assert "[强化之力]+100点" in b["levels"][7]["effect"]
    ex = cfg.badge[403]
    assert (ex["name"], ex["type"], ex["props"], ex["levels"]) == ("通灵师元魂-减伤速度", 1, "速度+10", {})
    assert ex["effect"] == "减伤+5%，速度+10"


def test_astrolabe(cfg):
    assert cfg.astrolabe[0]["kind"] == "核心" and cfg.astrolabe[0]["name"] == "星迹·核心"
    assert cfg.astrolabe[1]["kind"] == "连结" and cfg.astrolabe[1]["basic"] == "全属性率+0.03"
    t = cfg.astrolabe[353]
    assert (t["name"], t["kind"], t["twinkle_props"]) == ("星灵·闪避与强化", "星灵", "闪避率+0.60#强化之力+150")
    assert t["twinkle_desc"] == "闪避率+60%，[强化之力]+150点"
    assert cfg.astrolabe[420]["kind"] == "专属星灵" and cfg.astrolabe[420]["name"] == "星灵·女帝"


def test_stargod(cfg):
    g = cfg.stargod[67]
    assert g["name"] == "有如神助" and g["levels"][8]["props"] == "暴击率+0.66"
    assert "{" not in g["levels"][8]["desc"] and "66%" in g["levels"][8]["desc"]
    assert cfg.stargod[80]["name"] == "万变红星"
    assert cfg.stargod[1]["levels"] == {}           # 碎片类条目没有等级


def test_shenjue(cfg):
    assert cfg.shenjue[1042]["name"] == "神·通灵师源兽"
    assert "疾风鸟" in cfg.shenjue[1042]["desc"]
    assert len(cfg.shenjue) > 50


def test_missing_xml(files):
    broken = dict(files, petbadgeservice=make_swf([binary_data(1, b"<x/>"), symbol_class([(1, "Other")])]))
    with pytest.raises(ConfigError, match="petbadgeservice 中找不到 PetBadgeConfig_sXMLClass"):
        load_config(broken)


def test_bad_xml(files):
    swf = make_swf([binary_data(1, b"<config><s"), symbol_class([(1, "a.Sgsv3Config_sXMLClass")])])
    with pytest.raises(ConfigError, match="不是有效的 XML"):
        load_config(dict(files, stargodservice=swf))


def test_missing_shenjue_table(files):
    with pytest.raises(ConfigError, match="SACRED_EQUIPMENT_CONFIG"):
        load_config(dict(files, sacredequipmentservice=files["petbadgeservice"]))
```

- [ ] **Step 3: 运行测试，确认失败**

Run: `python -m pytest -q tests/client/test_progconfig.py`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.progconfig'`

- [ ] **Step 4: 实现 `aoqi_client/progconfig.py`**

```python
"""从 4 个服务模块中读出养成配置：元魂、天迹星轮、星神（内嵌 XML）与源兽神觉（代码常量）。"""
import re
import xml.etree.ElementTree as ET

from aoqi_client.abc import AbcFile
from aoqi_client.avm import evaluate_cinit
from aoqi_client.swf import abc_blocks, binary_blobs

ASTROLABE_KINDS = {"0": "核心", "1": "连结"}


class ConfigError(Exception):
    pass


class ProgConfig(object):
    """四张配置表，键都是 int 编号。字段说明见设计文档 4.2。"""

    def __init__(self, badge, astrolabe, stargod, shenjue):
        self.badge = badge
        self.astrolabe = astrolabe
        self.stargod = stargod
        self.shenjue = shenjue


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _xml(swf_bytes, suffix, module):
    for name, data in binary_blobs(swf_bytes).items():
        if name.endswith(suffix):
            try:
                return ET.fromstring(data)
            except ET.ParseError as e:
                raise ConfigError("%s 中的 %s 不是有效的 XML：%s" % (module, suffix, e))
    raise ConfigError("%s 中找不到 %s，资源结构可能已变化" % (module, suffix))


def _clean_desc(s):
    """星神描述里的数值写在花括号中，如 增加暴击率:{66%}。"""
    return re.sub(r"[{}]", "", s or "")


def parse_badge(root):
    out = {}
    for s in root.iter("s"):
        did = _int(s.get("defineId"))
        if did is None:
            continue
        levels = {}
        for l in s.iter("l"):
            lv = _int(l.get("level"))
            if lv is not None:
                levels[lv] = {"name": l.get("name") or "", "effect": l.get("effectDesc") or "",
                              "props": l.get("propsStr") or ""}
        out[did] = {"name": s.get("name") or "", "type": _int(s.get("type")) or 0,
                    "effect": s.get("effectDesc") or "", "props": s.get("propsStr") or "",
                    "levels": levels}
    return out


def parse_astrolabe(root):
    out = {}
    for s in root.iter("s"):
        did = _int(s.get("defineId"))
        if did is None:
            continue
        kind = ASTROLABE_KINDS.get(s.get("locatedTypeId"))
        if kind is None:
            kind = "专属星灵" if s.get("exclusive") == "1" else "星灵"
        out[did] = {"name": s.get("name") or "", "kind": kind, "basic": s.get("basicBuff") or "",
                    "twinkle_desc": s.get("twinkleBuff") or "",
                    "twinkle_props": s.get("twinkleProps") or ""}
    return out


def parse_stargod(root):
    out = {}
    for s in root.iter("s"):
        did = _int(s.get("defineId"))
        if did is None:
            continue
        levels = {}
        for l in s.iter("l"):
            lv = _int(l.get("level"))
            if lv is not None:
                levels[lv] = {"props": l.get("battleProperty") or "", "desc": _clean_desc(l.get("desc"))}
        out[did] = {"name": s.get("name") or "", "levels": levels}
    return out


def parse_shenjue(swf_bytes, module):
    for data in abc_blocks(swf_bytes):
        abc = AbcFile(data)
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != "SE_SacredEquipmentConfig":
                continue
            table = evaluate_cinit(abc, cl["cinit"]).get("SACRED_EQUIPMENT_CONFIG")
            if not isinstance(table, dict):
                break
            out = {}
            for rec in table.values():
                did = _int(rec.get("id")) if isinstance(rec, dict) else None
                if did is not None:
                    out[did] = {"name": str(rec.get("name") or ""), "desc": str(rec.get("desc") or "")}
            return out
    raise ConfigError("%s 中找不到 SE_SacredEquipmentConfig.SACRED_EQUIPMENT_CONFIG，资源结构可能已变化" % module)


def load_config(files):
    """files：fetch_all 返回的 Resources.files，需含 4 个养成模块。"""
    return ProgConfig(
        badge=parse_badge(_xml(files["petbadgeservice"], "PetBadgeConfig_sXMLClass", "petbadgeservice")),
        astrolabe=parse_astrolabe(_xml(files["astrolabeservice"], "AstrolabeConfig_sXMLClass",
                                       "astrolabeservice")),
        stargod=parse_stargod(_xml(files["stargodservice"], "Sgsv3Config_sXMLClass", "stargodservice")),
        shenjue=parse_shenjue(files["sacredequipmentservice"], "sacredequipmentservice"),
    )
```

- [ ] **Step 5: 运行测试，确认通过**

Run: `python -m pytest -q tests/client/test_progconfig.py`
Expected: 7 passed

- [ ] **Step 6: 运行全部测试并提交**

```bash
python -m pytest -q
git add aoqi_client/progconfig.py tests/client/test_progconfig.py tests/client/fixtures/petbadgeservice.swf tests/client/fixtures/astrolabeservice.swf tests/client/fixtures/stargodservice.swf tests/client/fixtures/sacredequipmentservice.swf
git commit -m "feat: 读取元魂、天迹星轮、星神、源兽神觉配置"
```

---

### Task 3: 养成解码与强化/抵抗计算（progression）

**Files:**
- Create: `aoqi_client/progression.py`
- Test: `tests/client/test_progression.py`

**Interfaces:**
- Consumes: `progconfig.ProgConfig`（Task 2）。
- Produces:
  - `parse_props(s) -> Dict[str, float]`；
  - `decode_stargod(code, cfg)`、`decode_astrolabe(code, cfg)`、`decode_badge(code, cfg)` 都返回 `(items, warnings)`；
  - `decode_shenjue(code, cfg) -> (info | None, warnings)`；
  - `decode_pet(raw, cfg) -> (prog, warnings)`，其中 `prog` 的键为 `stargod, astrolabe, badge, shenjue, strengthen_power, resist_power, summary`，`summary` 的键为 `stargod, astrolabe, shenjue, badge`。各项的字段见设计文档 4.3。
  - 自检 warning 的文字中一定含有「特殊属性与服务器不一致」，Task 5 靠这几个字统计不一致的精灵数。

- [ ] **Step 1: 写失败的测试 `tests/client/test_progression.py`**

（`CFG` 中的条目都摘自 2026-10-01 的真实配置；`RAW` 是雍华绮羽·女帝的真实编码和服务器分项特殊属性。）

```python
from aoqi_client.progconfig import ProgConfig
from aoqi_client.progression import (decode_astrolabe, decode_badge, decode_pet, decode_shenjue,
                                     decode_stargod, parse_props)


def lv7(name, effect, props):
    return {7: {"name": "7级" + name, "effect": effect, "props": props}}


def trace(name, kind, desc, props, basic="全属性率+0.02"):
    return {"name": name, "kind": kind, "basic": basic, "twinkle_desc": desc, "twinkle_props": props}


def star(name, props, desc):
    return {"name": name, "levels": {8: {"props": props, "desc": desc}}}


# 摘自 2026-10-01 的真实配置（雍华绮羽·女帝用到的条目）
CFG = ProgConfig(
    badge={
        615: {"name": "神盾·夯实基础", "type": 0, "effect": "", "props": "",
              "levels": lv7("神盾·夯实基础", "超物攻、超魔攻+28800，超物防、超魔防+21600，生命+64800",
                            "超物攻+28800#超魔攻+28800#超物防+21600#超魔防+21600#生命+64800")},
        616: {"name": "神盾·锤炼技巧", "type": 0, "effect": "", "props": "",
              "levels": lv7("神盾·锤炼技巧",
                            "暴击率+21%，防暴率、命中率、闪避率、破击率、格挡率+28%，[抵抗之力]+84点，[强化之力]+100点",
                            "暴击率+0.21#防暴率+0.28#命中率+0.28#闪避率+0.28#破击率+0.28#格挡率+0.28"
                            "#抵抗之力+84#强化之力+100")},
        403: {"name": "通灵师元魂-减伤速度", "type": 1, "effect": "减伤+5%，速度+10", "props": "速度+10",
              "levels": {}},
        404: {"name": "通灵师元魂-小攻大防", "type": 1, "effect": "超物攻、超魔攻+3600，超物防、超魔防+7200",
              "props": "超物攻+3600#超魔攻+3600#超物防+7200#超魔防+7200", "levels": {}},
    },
    astrolabe={
        0: trace("星迹·核心", "核心", "", "", basic="全属性率+0.15"),
        1: trace("星迹·连结", "连结", "", "", basic="全属性率+0.03"),
        357: trace("星灵·生命", "星灵", "生命+20%", "生命率+0.2"),
        353: trace("星灵·闪避与强化", "星灵", "闪避率+60%，[强化之力]+150点", "闪避率+0.60#强化之力+150"),
        351: trace("星灵·防暴", "星灵", "防暴率+60%", "防暴率+0.60"),
        355: trace("星灵·格挡", "星灵", "格挡率+60%", "格挡率+0.60"),
        420: trace("星灵·女帝", "专属星灵", "生命+15%，防暴率+32%，格挡率+32%",
                   "生命率+0.15#防暴率+0.32#格挡率+0.32", basic="全属性率+0.05"),
    },
    stargod={
        66: star("气贯星河", "起始气势+80", "增加起始气势:80"),
        65: star("神圣魔魂", "魔攻率+0.34#超魔攻率+0.17", "增加超魔攻值:17%,增加魔攻值:34%"),
        67: star("有如神助", "暴击率+0.66", "增加暴击率:66%"),
        69: star("天煞孤星", "null", "攻击1位目标后……"),
        76: star("戍御圣躯", "防暴率+0.88", "增加防暴率:88%"),
        86: star("守御圣印", "超物防率+0.24#超魔防率+0.24", "提升超物防和超魔防:24%"),
        70: star("神圣命魂", "生命率+0.36", "增加生命值:36%"),
        74: star("神罡霸体", "格挡率+0.88", "增加格挡率:88%"),
        80: star("万变红星", "null", "可以选择变成任意红色星神，只能装备在万变格"),
    },
    shenjue={1042: {"name": "神·通灵师源兽", "desc": "可由通灵师专属源兽突破，拥有疾风鸟的效果。"}},
)

RAW = {"id": 2102, "n": "雍华绮羽·女帝",
       "sgs": "66:8:66#65:8:65#67:8:67#69:8:69#76:8:76#86:8:86#70:8:70#74:8:80",
       "astrolabe": "0:1|1:1#357:1:1|1:1#353:1:0|1:1#351:1:1|1:1#355:1:0|420:1:1",
       "shenjue": "1042#1#12|8:7", "badge": "615:7#403:1|616:7#404:1",
       "sgep": "0.66#0.88#0.00#0.00#0.00#0.88", "bep": "0.21#0.28#0.28#0.28#0.28#0.28",
       "aep": "0.00#0.92#0.00#0.00#0.00#0.32", "lss": ""}


def test_parse_props():
    assert parse_props("暴击率+0.21#强化之力+100#暴击率+0.04") == {"暴击率": 0.25, "强化之力": 100.0}
    assert parse_props("null") == {} and parse_props("") == {} and parse_props(None) == {}
    assert parse_props("速度+-5#坏片段") == {"速度": -5.0}


def test_decode_stargod():
    items, w = decode_stargod(RAW["sgs"], CFG)
    assert w == [] and len(items) == 8
    assert (items[2]["name"], items[2]["level"], items[2]["props"]) == ("有如神助", 8, {"暴击率": 0.66})
    assert items[7]["star_id"] == 80 and items[7]["star_name"] == "万变红星"
    assert items[0]["star_name"] == "" and items[0]["effect"] == "增加起始气势:80"
    assert items[3]["props"] == {}                                   # 天煞孤星只有特效


def test_decode_stargod_empty_slot_and_unknown():
    items, w = decode_stargod("0:0:0#999:8:999#67:3:67", CFG)
    assert [it["index"] for it in items] == [2, 3]
    assert items[0]["name"] == "未知(999)" and items[1]["props"] == {}
    assert any("999" in x for x in w) and any("没有 3 级" in x for x in w)


def test_decode_astrolabe():
    items, w = decode_astrolabe(RAW["astrolabe"], CFG)
    assert w == [] and len(items) == 10           # 核心 + 4×(连结+星灵) + 专属星灵
    core = items[0]
    assert (core["kind"], core["twinkle"], core["active"], core["effect"]) == ("核心", None, True, "全属性率+0.15")
    life = items[2]
    assert (life["name"], life["segment"], life["twinkle"], life["props"]) == ("星灵·生命", 2, True, {"生命率": 0.2})
    dodge = items[4]
    assert (dodge["name"], dodge["lit"], dodge["twinkle"], dodge["active"], dodge["props"]) == \
        ("星灵·闪避与强化", True, False, False, {})
    assert dodge["effect"] == "闪避率+60%，[强化之力]+150点"
    assert items[-1]["kind"] == "专属星灵" and items[-1]["segment"] == 6


def test_decode_badge():
    items, w = decode_badge(RAW["badge"], CFG)
    assert w == []
    assert [(it["slot"], it["category"], it["name"], it["level"]) for it in items] == [
        (1, "元魂", "神盾·夯实基础", 7), (1, "专属元魂", "通灵师元魂-减伤速度", None),
        (2, "元魂", "神盾·锤炼技巧", 7), (2, "专属元魂", "通灵师元魂-小攻大防", None)]
    assert items[2]["props"]["强化之力"] == 100 and items[1]["props"] == {"速度": 10.0}
    items, _ = decode_badge("616:7#0:0|0:0", CFG)
    assert [it["name"] for it in items] == ["神盾·锤炼技巧"]


def test_decode_shenjue():
    info, w = decode_shenjue(RAW["shenjue"], CFG)
    assert w == [] and info["name"] == "神·通灵师源兽"
    assert (info["star_plan"], info["stage_plan"], info["star_level"], info["stage_level"]) == (1, 12, 8, 7)
    assert decode_shenjue("", CFG) == (None, [])
    info, w = decode_shenjue("7#1#1|1:1", CFG)
    assert info["name"] == "未知(7)" and w


def test_bad_formats_only_warn():
    assert decode_stargod("66:x", CFG)[0] == [] and "星神编码格式不对" in decode_stargod("66:x", CFG)[1][0]
    assert decode_astrolabe("0:1:1:1", CFG)[0] == []
    assert decode_badge("615:7#403:1#404:1", CFG)[0] == []
    assert decode_shenjue("1042#1|8:7", CFG)[0] is None


def test_decode_pet_powers_and_self_check():
    prog, w = decode_pet(RAW, CFG)
    assert w == []
    assert (prog["strengthen_power"], prog["resist_power"]) == (100, 84)
    assert prog["shenjue"]["name"] == "神·通灵师源兽" and len(prog["stargod"]) == 8


def test_decode_pet_self_check_mismatch():
    prog, w = decode_pet(dict(RAW, aep="0.00#0.50#0.00#0.00#0.00#0.32", sgep="坏"), CFG)
    assert len(w) == 1 and "天迹星轮特殊属性与服务器不一致" in w[0] and "雍华绮羽·女帝（实例 2102）" in w[0]


def test_equipment_variant_counts_and_floor():
    cfg = ProgConfig(badge={}, astrolabe={}, shenjue={},
                     stargod={6: star("星星之火", "闪避率+0.03#强化之力装备+8.6#抵抗之力装备+0.5", "")})
    prog, _ = decode_pet({"sgs": "6:8:6", "badge": "", "astrolabe": ""}, cfg)
    assert (prog["strengthen_power"], prog["resist_power"]) == (8, 0)


def test_decode_pet_warnings_prefixed_and_lss():
    prog, w = decode_pet(dict(RAW, badge="999:1#0:0", lss="1:2"), CFG)
    assert any(x.startswith("雍华绮羽·女帝（实例 2102）：元魂编号 999") for x in w)
    assert any("传说石" in x for x in w)
    assert prog["resist_power"] == 0


def test_summary():
    s = decode_pet(RAW, CFG)[0]["summary"]
    assert s["stargod"] == ("气贯星河8、神圣魔魂8、有如神助8、天煞孤星8、戍御圣躯8、守御圣印8、神圣命魂8、"
                            "神罡霸体8(万变红星)")
    assert s["astrolabe"] == "闪耀：星灵·生命、星灵·防暴、星灵·女帝；未闪耀：星灵·闪避与强化、星灵·格挡"
    assert s["shenjue"] == "神·通灵师源兽 星8 阶7"
    assert s["badge"] == "神盾·夯实基础7+通灵师元魂-减伤速度；神盾·锤炼技巧7+通灵师元魂-小攻大防"


def test_summary_partial():
    raw = {"sgs": "", "astrolabe": "1:1#357:1:1", "shenjue": "", "badge": "0:0#403:1"}
    s = decode_pet(raw, CFG)[0]["summary"]
    assert s == {"stargod": "", "astrolabe": "闪耀：星灵·生命", "shenjue": "", "badge": "通灵师元魂-减伤速度"}
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest -q tests/client/test_progression.py`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.progression'`

- [ ] **Step 3: 实现 `aoqi_client/progression.py`**

```python
"""养成编码解码（星神 / 天迹星轮 / 元魂 / 源兽神觉）、强化与抵抗之力计算、按来源自检。"""
import math
import re

SPECIALS = ["暴击率", "防暴率", "命中率", "闪避率", "破击率", "格挡率"]
STRENGTHEN = ("强化之力", "强化之力装备")
RESIST = ("抵抗之力", "抵抗之力装备")
# 自检：来源 → 服务器上该来源的特殊属性字段
CHECKS = [("stargod", "星神", "sgep"), ("badge", "元魂", "bep"), ("astrolabe", "天迹星轮", "aep")]
_PROP = re.compile(r"^(.+?)\+(-?[0-9]+(?:\.[0-9]+)?)$")


def parse_props(s):
    """'暴击率+0.21#强化之力+100' → {'暴击率': 0.21, '强化之力': 100.0}；同名累加，无法解析的片段忽略。"""
    out = {}
    for part in (s or "").split("#"):
        m = _PROP.match(part.strip())
        if m:
            out[m.group(1)] = out.get(m.group(1), 0.0) + float(m.group(2))
    return out


def _ints(text, sep, n_min, n_max):
    parts = text.split(sep)
    if not n_min <= len(parts) <= n_max:
        raise ValueError(text)
    return [int(x) for x in parts]


def _name(table, did, what, warnings):
    if did in table:
        return table[did]["name"]
    warnings.append("%s编号 %d 在配置中找不到" % (what, did))
    return "未知(%d)" % did


def decode_stargod(code, cfg):
    items, warnings = [], []
    try:
        fields = [_ints(x, ":", 2, 3) for x in (code or "").split("#") if x]
    except ValueError:
        return [], ["星神编码格式不对：%r" % code]
    for idx, f in enumerate(fields, 1):
        did, level = f[0], f[1]
        if did == 0:
            continue
        star_id = f[2] if len(f) > 2 else did
        name = _name(cfg.stargod, did, "星神", warnings)
        lv = cfg.stargod.get(did, {}).get("levels", {}).get(level)
        if did in cfg.stargod and lv is None:
            warnings.append("星神 %s 没有 %d 级配置" % (name, level))
        star_name = ""
        if star_id != did:
            star_name = _name(cfg.stargod, star_id, "星神", warnings)
        items.append({"index": idx, "id": did, "name": name, "level": level, "star_id": star_id,
                      "star_name": star_name, "effect": lv["desc"] if lv else "",
                      "props": parse_props(lv["props"]) if lv else {}, "active": True})
    return items, warnings


def decode_astrolabe(code, cfg):
    items, warnings = [], []
    try:
        segs = [[_ints(x, ":", 2, 3) for x in seg.split("#")] for seg in (code or "").split("|") if seg]
    except ValueError:
        return [], ["天迹星轮编码格式不对：%r" % code]
    for n, seg in enumerate(segs, 1):
        for f in seg:
            did, lit = f[0], f[1] == 1
            d = cfg.astrolabe.get(did)
            name = _name(cfg.astrolabe, did, "天迹星轮", warnings)
            if len(f) == 2:
                items.append({"segment": n, "id": did, "name": name, "kind": d["kind"] if d else "",
                              "lit": lit, "twinkle": None, "active": lit,
                              "effect": d["basic"] if d else "", "props": {}})
            else:
                twinkle = f[2] == 1
                items.append({"segment": n, "id": did, "name": name, "kind": d["kind"] if d else "星灵",
                              "lit": lit, "twinkle": twinkle, "active": twinkle,
                              "effect": d["twinkle_desc"] if d else "",
                              "props": parse_props(d["twinkle_props"]) if d and twinkle else {}})
    return items, warnings


def decode_badge(code, cfg):
    items, warnings = [], []
    try:
        slots = [[_ints(x, ":", 2, 2) for x in slot.split("#")] for slot in (code or "").split("|") if slot]
        if any(len(s) > 2 for s in slots):
            raise ValueError(code)
    except ValueError:
        return [], ["元魂编码格式不对：%r" % code]
    for n, slot in enumerate(slots, 1):
        for pos, (did, level) in enumerate(slot):
            if did == 0:
                continue
            d = cfg.badge.get(did)
            name = _name(cfg.badge, did, "元魂", warnings)
            if pos == 0:
                lv = d["levels"].get(level) if d else None
                if d and lv is None:
                    warnings.append("元魂 %s 没有 %d 级配置" % (name, level))
                items.append({"slot": n, "category": "元魂", "id": did, "name": name, "level": level,
                              "effect": lv["effect"] if lv else "",
                              "props": parse_props(lv["props"]) if lv else {}, "active": True})
            else:
                items.append({"slot": n, "category": "专属元魂", "id": did, "name": name, "level": None,
                              "effect": d["effect"] if d else "",
                              "props": parse_props(d["props"]) if d else {}, "active": True})
    return items, warnings


def decode_shenjue(code, cfg):
    if not code:
        return None, []
    try:
        head, levels = code.split("|")
        did, star_plan, stage_plan = _ints(head, "#", 3, 3)
        star_level, stage_level = _ints(levels, ":", 2, 2)
    except ValueError:
        return None, ["源兽神觉编码格式不对：%r" % code]
    warnings = []
    name = _name(cfg.shenjue, did, "源兽神觉", warnings)
    return {"id": did, "name": name, "star_plan": star_plan, "stage_plan": stage_plan,
            "star_level": star_level, "stage_level": stage_level,
            "effect": cfg.shenjue.get(did, {}).get("desc", "")}, warnings


def _sum_props(items):
    total = {}
    for it in items:
        if it["active"]:
            for k, v in it["props"].items():
                total[k] = total.get(k, 0.0) + v
    return total


def _server_specials(raw, key):
    parts = str(raw.get(key) or "").split("#")
    if len(parts) != 6:
        return None
    try:
        return [float(x) for x in parts]
    except ValueError:
        return None


def _floor(total, keys):
    return int(math.floor(round(sum(total.get(k, 0.0) for k in keys), 6)))


def _summary(prog):
    sg = "、".join("%s%d%s" % (it["name"], it["level"], "(%s)" % it["star_name"] if it["star_name"] else "")
                  for it in prog["stargod"])
    traces = [it for it in prog["astrolabe"] if it["twinkle"] is not None]
    groups = [("闪耀", [it["name"] for it in traces if it["twinkle"]]),
              ("未闪耀", [it["name"] for it in traces if not it["twinkle"]])]
    ast = "；".join("%s：%s" % (title, "、".join(names)) for title, names in groups if names)
    sj = prog["shenjue"]
    sj_text = "%s 星%d 阶%d" % (sj["name"], sj["star_level"], sj["stage_level"]) if sj else ""
    slots = []
    for n in sorted({it["slot"] for it in prog["badge"]}):
        main = [it for it in prog["badge"] if it["slot"] == n and it["category"] == "元魂"]
        ex = [it for it in prog["badge"] if it["slot"] == n and it["category"] == "专属元魂"]
        text = "%s%d" % (main[0]["name"], main[0]["level"]) if main else ""
        if ex:
            text += ("+" if text else "") + ex[0]["name"]
        slots.append(text)
    return {"stargod": sg, "astrolabe": ast, "shenjue": sj_text, "badge": "；".join(slots)}


def decode_pet(raw, cfg):
    """返回 (prog, warnings)，prog 的结构见设计文档 4.3。"""
    who = "%s（实例 %s）" % (raw.get("n", ""), raw.get("id"))
    warnings = []
    prog = {}
    for key, fn, field in (("stargod", decode_stargod, "sgs"), ("astrolabe", decode_astrolabe, "astrolabe"),
                           ("badge", decode_badge, "badge")):
        prog[key], w = fn(raw.get(field), cfg)
        warnings += ["%s：%s" % (who, x) for x in w]
    prog["shenjue"], w = decode_shenjue(raw.get("shenjue"), cfg)
    warnings += ["%s：%s" % (who, x) for x in w]

    total = _sum_props(prog["stargod"] + prog["astrolabe"] + prog["badge"])
    prog["strengthen_power"] = _floor(total, STRENGTHEN)
    prog["resist_power"] = _floor(total, RESIST)
    for key, title, field in CHECKS:
        server = _server_specials(raw, field)
        if server is None:
            continue
        mine = _sum_props(prog[key])
        calc = [round(mine.get(k, 0.0), 4) for k in SPECIALS]
        if any(abs(a - b) > 0.005 for a, b in zip(calc, server)):
            warnings.append("%s 的%s特殊属性与服务器不一致：计算 %s，服务器 %s" % (who, title, calc, server))
    if raw.get("lss"):
        warnings.append("%s 带有传说石，强化/抵抗之力可能未计入传说石加成" % who)
    prog["summary"] = _summary(prog)
    return prog, warnings
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest -q tests/client/test_progression.py`
Expected: 13 passed

- [ ] **Step 5: 运行全部测试并提交**

```bash
python -m pytest -q
git add aoqi_client/progression.py tests/client/test_progression.py
git commit -m "feat: 养成编码解码、强化/抵抗之力计算与按来源自检"
```

---

### Task 4: 导出新增列与「养成明细」表

**Files:**
- Modify: `aoqi_client/roster_export.py`
- Test: `tests/client/test_roster_export.py`

**Interfaces:**
- Consumes: 精灵记录可选的 `strengthen_power`、`resist_power`、`progression` 字段，`progression` 是 Task 3 中 `decode_pet` 返回的 `prog`。
- Produces:
  - `write_xlsx(path, pets, slots=None)`：sheet 依次为「精灵属性」、「养成明细」（任一精灵带 `progression` 时才有）、「阵型站位」「阵型网格」（有 `slots` 时才有）；
  - `write_json` 的签名不变。

- [ ] **Step 1: 改测试**

用下面的内容整体替换 `tests/client/test_roster_export.py`。改动包括：
- 表头变成 27 列，强化、抵抗在第 22、23 列；
- 精灵没有养成解码时，显示原始编码；
- 新增 `test_write_xlsx_progression`、`test_write_json_includes_progression`。

```python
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
    assert header[:3] == ["实例ID", "名字", "raceId"] and header[-1] == "元魂" and len(header) == 27
    assert header[21:23] == ["强化之力", "抵抗之力"]
    row = {h: c for h, c in zip(header, ws[2])}
    assert row["生命"].value == 4461586 and row["速度"].value == 1490
    assert row["暴击率"].value == 0.97 and row["暴击率"].number_format == "0%"
    assert ws["B3"].value == "罪犯克星·王者"              # 控制字符已清除
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref
    assert ws.max_row == 3
    assert row["星神"].value == "66:8:66"                    # 没有养成解码时显示原始编码
    assert row["强化之力"].value is None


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
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest -q tests/client/test_roster_export.py`
Expected: 2 failed（`test_write_xlsx_pets_only` 的表头长度不对；`test_write_xlsx_progression` 的 sheet 不对），其余通过。

- [ ] **Step 3: 实现**

用下面的内容整体替换 `aoqi_client/roster_export.py`：

```python
"""把背包精灵属性与阵型站位写成 JSON 与 Excel。"""
import datetime
import json

from openpyxl import Workbook
from openpyxl.styles import Alignment

from aoqi_client.export import _fill_sheet, _safe
from aoqi_client.formation_code import slot_of

PET_COLUMNS = [
    ("实例ID", "instance_id", 8), ("名字", "name", 26), ("raceId", "race_id", 8),
    ("本体raceId", "base_race_id", 10), ("本体名", "base_name", 26), ("品质", "quality", 6),
    ("等级", "level", 6), ("战斗力", "power", 9), ("极限战斗力", "power_max", 10),
    ("生命", "hp", 10), ("速度", "speed", 7), ("超物攻", "super_phy_atk", 9),
    ("超物防", "super_phy_def", 9), ("超魔攻", "super_mag_atk", 9), ("超魔防", "super_mag_def", 9),
    ("暴击率", "crit", 8), ("防暴率", "anti_crit", 8), ("命中率", "hit", 8), ("闪避率", "evade", 8),
    ("破击率", "strike", 8), ("格挡率", "block", 8),
    ("强化之力", "strengthen_power", 9), ("抵抗之力", "resist_power", 9),
    ("星神", "stargod", 50), ("天迹星轮", "astrolabe", 50), ("源兽神觉", "shenjue", 22),
    ("元魂", "badge", 50),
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


def write_json(path, pets, slots, code, decoded, version, source, captured_at, warnings, now=None):
    now = now or datetime.datetime.now()
    data = {
        "source": source,
        "captured_at": (datetime.datetime.fromtimestamp(captured_at).isoformat(timespec="seconds")
                        if captured_at is not None else None),
        "generated_at": now.isoformat(timespec="seconds"),
        "resource_version": version,
        "count": len(pets),
        "pets": pets,
        "formation": None if slots is None else {
            "code": code, "decoded": decoded, "slots": [_slot_json(s) for s in slots]},
        "warnings": warnings,
    }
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


def write_xlsx(path, pets, slots=None):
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
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest -q tests/client/test_roster_export.py`
Expected: 6 passed

- [ ] **Step 5: 运行全部测试并提交**

```bash
python -m pytest -q
git add aoqi_client/roster_export.py tests/client/test_roster_export.py
git commit -m "feat: 导出强化/抵抗之力、养成摘要与养成明细表"
```

---

### Task 5: 命令行接入与真实验证

**Files:**
- Modify: `roster_main.py`
- Test: `tests/client/test_roster_main.py`

**Interfaces:**
- Consumes: `load_config`、`ConfigError`（Task 2）；`decode_pet`（Task 3）；`resources.NEEDED` 中的新键（Task 1）。
- Produces:
  - `roster_main.PROG_KEYS`；
  - `decode_progression(pets, files, warnings) -> int | None`：返回自检不一致的精灵数；配置不可用时返回 None。
  - 汇总行在配置可用时多一段「，养成自检不一致 N 只」。
  - **对设计文档 4.5 的补充**：`run` 会先下载图鉴和养成模块；失败时退回只下载图鉴，并记 warning「养成配置下载失败：…」。只有图鉴也下载失败时，才退出。

- [ ] **Step 1: 改测试**

用下面的内容整体替换 `tests/client/test_roster_main.py`。改动包括：
- `MANIFEST` 和下载器表格加入 4 个模块夹具；
- 新增 `EMPRESS`，即雍华绮羽·女帝的真实编码；
- 新增 4 个测试：解码成功、自检不一致计数、配置损坏时降级、下载失败时降级。

```python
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


def test_run_without_code(tmp_path, table):
    pcap = write_pcap(tmp_path, PETS)
    assert app.run(pcap, None, FakeDownloader(table), str(tmp_path), log=lambda s: None) == 0
    d = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))
    assert d["formation"] is None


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
    monkeypatch.setattr(app, "run", lambda pcap, code, d, out: seen.update(pcap=pcap, out=out) or 0)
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
    monkeypatch.setattr(app, "run", lambda pcap, code, d, out: 0)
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
    monkeypatch.setattr(app, "run", lambda pcap, code, d, out: seen.update(cache=d.cache_dir, out=out) or 0)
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
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest -q tests/client/test_roster_main.py`
Expected: 4 failed：`test_run_decodes_progression`、`test_run_self_check_mismatch_counted`、`test_run_config_failure_keeps_phase1_output`、`test_run_progression_download_failure_falls_back`。

- [ ] **Step 3: 实现**

用下面的内容整体替换 `roster_main.py`：

```python
"""抓包读取背包精灵的养成属性，并解读阵型代码（JSON + Excel）。"""
import argparse
import os
import sys

from aoqi_client.abc import AbcError
from aoqi_client.avm import AvmError
from aoqi_client.capture import CaptureError, is_admin, run_capture
from aoqi_client.extract import ExtractError, create_param_names, extract_pets
from aoqi_client.formation_code import (FormationCodeError, build_slots, decode, pets_by_base,
                                        race_info)
from aoqi_client.gamemsg import MessageError, find_pet_list, parse_pet
from aoqi_client.pcap import PcapError, server_streams
from aoqi_client.progconfig import ConfigError, load_config
from aoqi_client.progression import decode_pet
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all
from aoqi_client.roster_export import write_json, write_xlsx
from aoqi_client.swf import SwfError

DICT_KEYS = ("interfaces", "petdictionarydata", "petdictionarydataupdate")
PROG_KEYS = ("petbadgeservice", "astrolabeservice", "stargodservice", "sacredequipmentservice")
SELF_CHECK_MARK = "特殊属性与服务器不一致"
# 管理员 PowerShell 默认在 C:\Windows\system32，默认目录一律相对于程序所在目录
HERE = os.path.dirname(os.path.abspath(__file__))


def load_pets(pcap_path):
    """返回 (精灵记录列表, warnings, 首包时间戳)。"""
    with open(pcap_path, "rb") as f:
        data = f.read()
    streams = server_streams(data)
    pl, warnings = find_pet_list(streams)
    pets = []
    for raw in pl:
        p, w = parse_pet(raw)
        pets.append(p)
        warnings += w
    stamps = [s.first_ts for s in streams if s.first_ts is not None]
    return pets, warnings, (min(stamps) if stamps else None)


def enrich(pets, info, warnings):
    """补上本体 raceId、本体名、品质。"""
    for p in pets:
        i = info.get(p["race_id"])
        if i is None:
            warnings.append("图鉴里查不到精灵 %s 的 raceId %s" % (p["name"], p["race_id"]))
            i = {"base": p["race_id"], "quality": ""}
        p["base_race_id"] = i["base"]
        p["base_name"] = info.get(i["base"], {}).get("name", "未知")
        p["quality"] = i["quality"]


def decode_progression(pets, files, warnings):
    """解码养成信息并算出强化/抵抗之力，返回自检不一致的精灵数；配置不可用时返回 None。"""
    if not all(k in files for k in PROG_KEYS):
        return None
    try:
        cfg = load_config(files)
    except (ConfigError, SwfError, AbcError, AvmError) as e:
        warnings.append("养成配置加载失败：%s，强化/抵抗与养成信息未解码" % e)
        return None
    mismatched = 0
    for p in pets:
        prog, w = decode_pet(p["raw"], cfg)
        p["strengthen_power"] = prog["strengthen_power"]
        p["resist_power"] = prog["resist_power"]
        p["progression"] = prog
        warnings += w
        if any(SELF_CHECK_MARK in x for x in w):
            mismatched += 1
    return mismatched


def run(pcap_path, code, downloader, out_dir, log=print):
    decoded = None
    if code:
        try:
            decoded = decode(code)
        except FormationCodeError as e:
            log("阵型代码有误：%s" % e)
            return 1
    try:
        pets, warnings, captured_at = load_pets(pcap_path)
    except (OSError, PcapError, MessageError) as e:
        log("读取抓包失败：%s" % e)
        return 1
    try:
        res = fetch_all(downloader, log=log, keys=DICT_KEYS + PROG_KEYS)
    except (FetchError, ResourceError) as e:
        # 养成模块出问题不能连累第一期功能：退回只下载图鉴
        try:
            res = fetch_all(downloader, log=log, keys=DICT_KEYS)
        except (FetchError, ResourceError) as e2:
            log("资源下载失败：%s" % e2)
            return 1
        warnings.append("养成配置下载失败：%s，强化/抵抗与养成信息未解码" % e)
    try:
        names = create_param_names(res.files["interfaces"])
        dict_pets = extract_pets(res.files["petdictionarydata"], names)
        dict_pets.update(extract_pets(res.files["petdictionarydataupdate"], names))
    except (SwfError, AbcError, AvmError, ExtractError) as e:
        log("图鉴解析失败：%s（如果是缓存文件损坏，可加 --refresh 重新下载）" % e)
        return 1

    info = race_info(dict_pets)
    enrich(pets, info, warnings)
    mismatched = decode_progression(pets, res.files, warnings)
    pets.sort(key=lambda p: p.get("power") or 0, reverse=True)
    slots = None
    if decoded is not None:
        try:
            slots, w = build_slots(decoded, pets_by_base(pets, info), info)
        except FormationCodeError as e:
            log("阵型代码有误：%s" % e)
            return 1
        warnings += w

    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "roster.json")
    xlsx_path = os.path.join(out_dir, "roster.xlsx")
    write_json(json_path, pets, slots, code, decoded, res.version, pcap_path, captured_at, warnings)
    result = 0
    try:
        write_xlsx(xlsx_path, pets, slots)
    except PermissionError:
        log("无法写入 %s：文件可能正被 Excel 打开，请关闭后重新运行" % xlsx_path)
        result = 1

    summary = "完成：背包精灵 %d 只" % len(pets)
    if slots is not None:
        used = [s for s in slots if s["base_race_id"] is not None]
        summary += "，阵型 %d 格（已匹配 %d，未拥有 %d）" % (
            len(used), sum(1 for s in used if s["pet"]), sum(1 for s in used if not s["pet"]))
    if mismatched is not None:
        summary += "，养成自检不一致 %d 只" % mismatched
    log(summary + "，警告 %d 条" % len(warnings))
    for w in warnings:
        log("  " + w)
    log("输出：%s%s" % (json_path, "" if result else "，" + xlsx_path))
    return result


def main(argv=None, admin=is_admin, capture=run_capture):
    # Windows 控制台可能是 GBK，遇到无法编码的字符时替换，不让程序崩溃
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="抓包读取奥奇传说背包精灵的养成属性，并解读阵型代码")
    p.add_argument("--code", help="阵型代码（AQ 开头、LEGEND 结尾）")
    p.add_argument("--pcap", help="读取已有的 pcapng 抓包文件；不传则自动抓包（需要管理员权限）")
    p.add_argument("--out", default=os.path.join(HERE, "output"), help="输出目录（默认为程序目录下的 output）")
    p.add_argument("--cache", default=os.path.join(HERE, "cache"), help="资源缓存目录（默认为程序目录下的 cache）")
    p.add_argument("--capture-dir", default=os.path.join(HERE, "capture"),
                   help="自动抓包时抓包文件的保存目录（默认为程序目录下的 capture）")
    p.add_argument("--refresh", action="store_true", help="忽略缓存，重新下载资源")
    p.add_argument("--delay", type=float, default=0.5, help="两次请求之间的最小间隔（秒）")
    a = p.parse_args(argv)
    try:
        if a.code:
            try:
                decode(a.code)
            except FormationCodeError as e:   # 尽早报错，不用等抓包
                print("阵型代码有误：%s" % e)
                return 1
        pcap = a.pcap
        if not pcap:
            if not admin():
                print("抓包需要管理员权限，请用管理员 PowerShell 运行，或用 --pcap 读取已有文件")
                return 1
            try:
                pcap = capture(a.capture_dir)
            except CaptureError as e:
                print("抓包失败：%s" % e)
                return 1
            print("抓包文件：%s（下次可用 --pcap 直接解析）" % pcap)
        return run(pcap, a.code, Downloader(a.cache, delay=a.delay, refresh=a.refresh), a.out)
    except KeyboardInterrupt:
        print("已取消")
        return 1
    except Exception as e:  # 兜底：给出可读提示而不是堆栈
        print("内部错误：%s: %s（可尝试加 --refresh 重新下载资源；如仍失败，请重新抓包）"
              % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest -q tests/client/test_roster_main.py`
Expected: 21 passed

- [ ] **Step 5: 运行全部测试**

Run: `python -m pytest -q`
Expected: 199 passed

- [ ] **Step 6: 用真实抓包验证（手动；`capture/pets.pcapng` 是使用者本机的文件，不在仓库里）**

Run:

```bash
python roster_main.py --pcap capture/pets.pcapng --code "AQe3YwcHNbe3Awcjc0MDN9e3AycjY0OTZ9e3Azcjc1ODBhcjJhe3Azcjc1NzN9fXtwNHI2NTAxfXtwNXI2NDcxfXtwNnI2NTA2YXIxYXtwOHI2NDg2fX1dc2N7aHtpMzA2NDg2fXB7aTgwNjQ3N310c3tzW3tzW3twNGkwfV1pNTA2NDk2fV19fWExaTE3fQ==LEGEND"
```

Expected:
- 汇总行为 `完成：背包精灵 84 只，阵型 7 格（已匹配 7，未拥有 0），养成自检不一致 0 只，警告 0 条`；
- `output/roster.xlsx` 的 sheet 依次为「精灵属性」「养成明细」「阵型站位」「阵型网格」；「养成明细」共 1925 行（含表头）；
- 雍华绮羽·女帝：强化之力 100、抵抗之力 84；元魂摘要为 `神盾·夯实基础7+通灵师元魂-减伤速度；神盾·锤炼技巧7+通灵师元魂-小攻大防`。

- [ ] **Step 7: 同步设计文档并提交**

在设计文档 `docs/superpowers/specs/2026-10-01-pet-progression-design.md` 的 4.5 节「图鉴解析完成后调用 `load_config`」这一条之前，插入一条：

```
- 资源下载：先下载图鉴的 3 个资源和 4 个养成模块；失败时退回只下载图鉴，并记 warning「养成配置下载失败：…，强化/抵抗与养成信息未解码」。只有图鉴也下载失败时，才以「资源下载失败」退出。
```

```bash
git add roster_main.py tests/client/test_roster_main.py docs/superpowers/specs/2026-10-01-pet-progression-design.md
git commit -m "feat: 命令行接入养成解码与强化/抵抗之力，养成模块失败时降级"
```
