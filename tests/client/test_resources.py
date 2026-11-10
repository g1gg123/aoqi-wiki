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
                '<f n="pet/petdataservice" v="91"/><f n="idealpet/idealpetservice" v="92"/>'
                '<f n="configureformation/configureformation" v="93"/>'
                '<f n="formation/formationservice" v="95"/>'
                '<f n="multipleformpet/multipleformpetservice" v="96"/>'
                '<f n="arenav3/arenav3service" v="94"/>'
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
        "pet/petdataservice~91": b"5", "idealpet/idealpetservice~92": b"6",
        "configureformation/configureformation~93": b"7", "arenav3/arenav3service~94": b"8",
        "formation/formationservice~95": b"9",
        "multipleformpet/multipleformpetservice~96": b"A",
    })
    res = fetch_all(fd, now_ms=1234, log=lambda s: None)
    assert res.files == {"interfaces": b"I", "petdictionarydata": b"P",
                         "petdictionarydataupdate": b"U", "battleconfig": b"B",
                         "petbadgeservice": b"1", "astrolabeservice": b"2",
                         "stargodservice": b"3", "sacredequipmentservice": b"4",
                         "petdataservice": b"5", "idealpetservice": b"6", "configureformation": b"7",
                         "formationservice": b"9", "arenav3service": b"8",
                         "multipleformpet": b"A"}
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


def _offline_cache(tmp_path, manifest_xml, files):
    play = tmp_path / "play"
    play.mkdir(parents=True, exist_ok=True)
    for rel, data in files.items():
        target = play / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (play / "versiondata~77.swf").write_bytes(
        make_swf([binary_data(1, manifest_xml),
                  symbol_class([(1, "mmo.versiondata.DocClass_cls")])], sig=b"CWS"))
    return str(tmp_path)


_FORM_MANIFEST = (b'<?xml version="1.0"?><version><f n="library/interfaces" v="11"/>'
                  b'<f n="multipleformpet/multipleformpetservice" v="96"/></version>')


def test_offline_multiple_identical_starts_are_adopted(tmp_path):
    """缓存里积累多份内容相同的 start.xml（同一版本）时直接用，不因份数报错。"""
    from aoqi_client.resources import offline_fetch
    start = START.replace("20260930468207480", "77").encode("utf-8")
    cache = _offline_cache(tmp_path, MANIFEST_XML.encode("utf-8"), {
        "start~1.xml": start, "start~2.xml": start,
        "library/interfaces~11.swf": b"I"})
    logs = []
    res = offline_fetch(cache, keys=("interfaces",), log=logs.append)
    assert res.files == {"interfaces": b"I"}
    assert any("内容相同" in line for line in logs)


def test_offline_multiple_conflicting_starts_still_error(tmp_path):
    """内容不同就是版本歧义，仍要求显式指定 start，不按文件名猜。"""
    from aoqi_client.resources import offline_fetch
    first = START.replace("20260930468207480", "77").encode("utf-8")
    second = START.replace("20260930468207480", "78").encode("utf-8")
    cache = _offline_cache(tmp_path, MANIFEST_XML.encode("utf-8"), {
        "start~1.xml": first, "start~2.xml": second,
        "library/interfaces~11.swf": b"I"})
    with pytest.raises(ResourceError, match="多个 start"):
        offline_fetch(cache, keys=("interfaces",), log=lambda s: None)


def test_offline_optional_resource_missing_is_skipped(tmp_path):
    """旧离线缓存没有形态表 SWF：跳过并记来源清单，不让整个入口失败。"""
    from aoqi_client.resources import offline_fetch
    cache = _offline_cache(tmp_path, _FORM_MANIFEST, {"library/interfaces~11.swf": b"I"})
    logs = []
    res = offline_fetch(cache, keys=("interfaces", "multipleformpet"), log=logs.append)
    assert res.files == {"interfaces": b"I"}
    assert "multipleformpet" not in res.urls
    skipped = [r for r in res.provenance["resources"] if r["key"] == "multipleformpet"]
    assert skipped and "可选资源" in skipped[0]["status"] and skipped[0]["sha256"] is None
    assert any("警告" in line and "multipleformpet" in line for line in logs)


def test_offline_optional_resource_wrong_version_is_skipped_but_explicit_still_errors(tmp_path):
    from aoqi_client.resources import offline_fetch
    cache = _offline_cache(tmp_path, _FORM_MANIFEST, {
        "library/interfaces~11.swf": b"I",
        "multipleformpet/multipleformpetservice~95.swf": b"OLD"})
    res = offline_fetch(cache, keys=("interfaces", "multipleformpet"), log=lambda s: None)
    assert "multipleformpet" not in res.files            # 不拿别的版本冒充
    with pytest.raises(ResourceError):                   # 显式点名的版本缺失仍报错
        offline_fetch(cache, keys=("multipleformpet",), versions={"multipleformpet": "97"},
                      log=lambda s: None)


def test_offline_optional_resource_missing_from_manifest_is_skipped(tmp_path):
    from aoqi_client.resources import offline_fetch
    cache = _offline_cache(tmp_path, b'<?xml version="1.0"?><version>'
                                     b'<f n="library/interfaces" v="11"/></version>',
                           {"library/interfaces~11.swf": b"I"})
    res = offline_fetch(cache, keys=("interfaces", "multipleformpet"), log=lambda s: None)
    assert res.files == {"interfaces": b"I"}


def test_offline_required_resource_missing_still_errors(tmp_path):
    from aoqi_client.resources import offline_fetch
    cache = _offline_cache(tmp_path, _FORM_MANIFEST, {})
    with pytest.raises(ResourceError):
        offline_fetch(cache, keys=("interfaces", "multipleformpet"), log=lambda s: None)


def test_fetch_all_optional_download_failure_is_skipped():
    fd = FakeDownloader({
        "start~": START.encode("utf-8"),
        "versiondata~20260930468207480.swf": versiondata_swf(),
        "library/interfaces~11": b"I",
    })
    res = fetch_all(fd, now_ms=1, log=lambda s: None, keys=("interfaces", "multipleformpet"))
    assert res.files == {"interfaces": b"I"} and "multipleformpet" not in res.urls
    record = [r for r in res.provenance["resources"] if r["key"] == "multipleformpet"][0]
    assert record["status"].startswith("下载失败") and record["reason"]
    # 必需资源下载失败仍抛错
    with pytest.raises(FetchError):
        fetch_all(fd, now_ms=1, log=lambda s: None, keys=("interfaces", "battleconfig"))


def test_qualifying_competition_resource_is_optional_and_registered():
    """排位守阵防御之力表：资源路径登记、可选降级、来源读取器都接上（规格 2026-10-26 第 6.1 节）。"""
    from aoqi_client import resources
    from aoqi_sim import sources

    assert resources.NEEDED["qualifyingcompetitionservice"] == \
        "qualifyingcompetition/qualifyingcompetitionservice"
    assert "qualifyingcompetitionservice" in resources.OPTIONAL
    assert "qualifyingcompetitionservice" in sources.KEYS
