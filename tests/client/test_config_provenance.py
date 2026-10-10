# -*- coding: utf-8 -*-
"""E 项测试：配置来源清单、版本依据、指纹、XML 容错日志与离线快照差异（U17～U20）。

全部用合成资源与合成 XML，不联网、不读 capture/ 与 output/。
"""
import json
import logging
import os

import pytest

from aoqi_client import provenance as provenance_mod
from aoqi_client import snapshot as snapshot_mod
from aoqi_client.extract import ExtractError, _xml_root, extract_entries, extract_skill_desc_report
from aoqi_client.protocol import SKILL_EMBED_XML, SKILL_DESC_XML, parse_skill_desc_report
from aoqi_client.resources import (BASE, FetchError, ResourceError, fetch_all, parse_start,
                                   parse_versiondata, resolve_version)
from tests.client.build import binary_data, make_swf, symbol_class
from tests.client.test_resources import FakeDownloader, START, versiondata_swf

# 一行标准 XML、一行单引号属性 + 未知属性 + 非自闭合标签、一行重复 id
SKILL_XML = """<?xml version="1.0" encoding="utf-8"?>
<config><pet>
  <s attackType="远程" bossSkill="0" ft="伤害" id="107580" skillBaseType="普攻技" skillType="超物攻"/>
  <s id='207580' skillBaseType='超杀技' skillType='超物攻' ft='伤害' bossSkill='0'
     attackType='近身' extendedField='未知属性'></s>
  <s id="207580" skillBaseType="恢复技" skillType="魔攻" ft="治疗" bossSkill="0" attackType="远程"/>
</pet></config>
"""


# ---- U17：覆盖版本优先、manifest 版本、未知离线版本/显式版本与指纹 ----

def test_u17_fetch_all_provenance_prefers_override_and_records_basis():
    fd = FakeDownloader({
        "start~": START.encode("utf-8"),
        "versiondata~20260930468207480.swf": versiondata_swf(),
        "library/interfaces~11": b"I", "pet/petdictionarydata~22": b"P",
        "pet/petdictionarydataupdate~33": b"U", "battleconfig/battleconfig~260930372598462": b"B",
    })
    collected = {}
    res = fetch_all(fd, now_ms=1234, log=lambda s: None, provenance=collected,
                    keys=("interfaces", "petdictionarydata", "petdictionarydataupdate", "battleconfig"))
    records = {r["key"]: r for r in res.provenance["resources"]}
    # battleconfig 在 start.xml 里有覆盖项 → 用覆盖版本，依据写「热更新覆盖」
    assert records["battleconfig"]["version"] == "260930372598462"
    assert records["battleconfig"]["version_basis"] == provenance_mod.BASIS_OVERRIDE
    assert records["battleconfig"]["url"] == BASE + "battleconfig/battleconfig~260930372598462.swf"
    # 只在 versiondata 里的资源 → 用清单版本
    assert records["interfaces"]["version"] == "11"
    assert records["interfaces"]["version_basis"] == provenance_mod.BASIS_MANIFEST
    # 指纹与大小来自真实字节，不是文件名或 mtime
    assert records["battleconfig"]["sha256"] == provenance_mod.sha256(b"B")
    assert records["battleconfig"]["size"] == 1
    assert res.provenance["schema_version"] == provenance_mod.SCHEMA_VERSION
    # 顶层 version 仍是版本清单版本，不与覆盖版本或 schema_version 混用；清单里也单列一份
    assert res.version == "20260930468207480" and res.version != records["battleconfig"]["version"]
    assert res.provenance["manifest_version"] == "20260930468207480"
    assert "20260930468207480" in provenance_mod.summarize(res.provenance)
    assert collected["resources"] == res.provenance["resources"]


def test_u17_resolve_version_reports_basis_and_missing():
    overrides = {"battleconfig/battleconfig": "9"}
    manifest = {"pet/petdictionarydata": "22"}
    assert resolve_version("battleconfig/battleconfig", overrides, manifest) == \
        ("9", provenance_mod.BASIS_OVERRIDE)
    assert resolve_version("pet/petdictionarydata", overrides, manifest) == \
        ("22", provenance_mod.BASIS_MANIFEST)
    assert resolve_version("library/nothing", overrides, manifest) == (None, None)


def test_u17_offline_versions_never_use_mtime(tmp_path):
    """离线文件：显式版本 / 文件名推断 / 未知，三种依据分开；mtime 不参与。"""
    files = {"a": b"A", "b": b"B", "c": b"C"}
    paths = {"a": "cache/play/x/x~2026010112000000.swf", "b": "cache/play/y/y.swf", "c": "y.swf"}
    records = {r["key"]: r for r in provenance_mod.offline_records(
        files, paths, versions={"b": "12345"})}
    assert (records["a"]["version"], records["a"]["version_basis"]) == \
        ("2026010112000000", provenance_mod.BASIS_FILENAME)
    assert (records["b"]["version"], records["b"]["version_basis"]) == ("12345", provenance_mod.BASIS_EXPLICIT)
    assert (records["c"]["version"], records["c"]["version_basis"]) == (None, provenance_mod.BASIS_UNKNOWN)
    assert records["c"]["sha256"] == provenance_mod.sha256(b"C")
    assert records["c"]["source"] == provenance_mod.SOURCE_OFFLINE
    # 文件名推断不能被说成官方覆盖版本
    assert "推断" in records["a"]["version_basis"] and "覆盖" not in records["a"]["version_basis"]


def test_u17_offline_fetch_reads_the_cache_without_downloading(tmp_path):
    """离线读取：只读缓存、版本依据来自清单、资源缺失时报错而不是猜版本。"""
    from aoqi_client.resources import offline_fetch

    play = tmp_path / "play"
    (play / "library").mkdir(parents=True)
    (play / "library" / "interfaces~11.swf").write_bytes(b"I")
    (play / "versiondata~77.swf").write_bytes(
        make_swf([binary_data(1, b'<?xml version="1.0"?><version>'
                              b'<f n="library/interfaces" v="11"/></version>'),
                  symbol_class([(1, "mmo.versiondata.DocClass_cls")])], sig=b"CWS"))
    res = offline_fetch(str(tmp_path), keys=("interfaces",), log=lambda s: None)
    assert res.files == {"interfaces": b"I"} and res.version == "77"
    record = res.provenance["resources"][0]
    assert record["version"] == "11" and record["version_basis"] == provenance_mod.BASIS_MANIFEST
    assert record["source"] == provenance_mod.SOURCE_OFFLINE
    assert record["sha256"] == provenance_mod.sha256(b"I")
    assert (play / "start~123.xml").exists() is False          # 没有联网、没有写缓存
    # 缓存里有多个版本时按版本清单取，不按文件名或时间挑
    (play / "library" / "interfaces~12.swf").write_bytes(b"I2")
    still = offline_fetch(str(tmp_path), keys=("interfaces",), log=lambda s: None)
    assert still.files == {"interfaces": b"I"}
    assert still.provenance["resources"][0]["version"] == "11"
    # 没有版本可依据时（多处版本清单）必须报错，不能猜
    (play / "versiondata~88.swf").write_bytes(
        make_swf([binary_data(1, b'<?xml version="1.0"?><version/>'),
                  symbol_class([(1, "mmo.versiondata.DocClass_cls")])], sig=b"CWS"))
    with pytest.raises(ResourceError) as excinfo:
        offline_fetch(str(tmp_path), keys=("interfaces",), log=lambda s: None)
    assert "多个版本" in str(excinfo.value)
    # 显式 start.xml 指定清单版本，再用显式资源版本挑缓存文件
    explicit = offline_fetch(str(tmp_path), keys=("interfaces",), start="<r><v>77</v><u/></r>",
                             versions={"interfaces": "12"}, log=lambda s: None)
    assert explicit.files == {"interfaces": b"I2"}
    assert explicit.provenance["resources"][0]["version_basis"] == provenance_mod.BASIS_EXPLICIT
    with pytest.raises(ResourceError):
        offline_fetch(str(tmp_path), keys=("battleconfig",), start="<r><v>77</v><u/></r>",
                      versions={"battleconfig": "44"}, log=lambda s: None)


def test_u17_offline_fetch_uses_a_local_start_when_present(tmp_path):
    """有本地 start.xml 时覆盖表优先，依据写「热更新覆盖」。"""
    from aoqi_client.resources import offline_fetch

    play = tmp_path / "play"
    (play / "battleconfig").mkdir(parents=True)
    (play / "battleconfig" / "battleconfig~260930372598462.swf").write_bytes(b"B")
    (play / "versiondata~77.swf").write_bytes(
        make_swf([binary_data(1, b'<?xml version="1.0"?><version>'
                              b'<f n="battleconfig/battleconfig" v="44"/></version>'),
                  symbol_class([(1, "mmo.versiondata.DocClass_cls")])], sig=b"CWS"))
    start = ('<r><v>77</v><u><f n="battleconfig/battleconfig" v="260930372598462"/></u></r>')
    res = offline_fetch(str(tmp_path), keys=("battleconfig",), start=start, log=lambda s: None)
    record = res.provenance["resources"][0]
    assert record["version"] == "260930372598462"
    assert record["version_basis"] == provenance_mod.BASIS_OVERRIDE


# ---- U18：可选表缺失、关键资源失败、已知 XML 修复有日志、未知 XML 报错 ----

def test_u18_critical_resource_failure_keeps_the_existing_semantics():
    """关键资源缺失仍是失败：清单里没有 → ResourceError；下载不到 → FetchError。"""
    mini = ('<?xml version="1.0" encoding="utf-8"?><version>'
            '<f n="pet/petdictionarydata" v="22"/></version>')
    fd = FakeDownloader({"start~": START.encode("utf-8"),
                         "versiondata~": make_swf([binary_data(1, mini.encode("utf-8")),
                                                   symbol_class([(1, "mmo.versiondata.DocClass_cls")])],
                                                  sig=b"CWS")})
    with pytest.raises(ResourceError):
        fetch_all(fd, now_ms=1, log=lambda s: None, keys=("interfaces",))
    fd2 = FakeDownloader({"start~": START.encode("utf-8"),
                          "versiondata~20260930468207480.swf": versiondata_swf()})
    with pytest.raises(FetchError):
        fetch_all(fd2, now_ms=1, log=lambda s: None, keys=("interfaces",))


def test_u18_known_repair_rule_logs_table_rule_count_and_sample(caplog):
    text = ("<config><!--技能嵌入效果配置-->\n"
            "<!--type: 2----- 连续短横 -->\n<s traceId='1' type='0'/></config>")
    repairs = []
    with caplog.at_level(logging.WARNING):
        root = _xml_root(make_swf([binary_data(1, text.encode("utf-8")),
                                   symbol_class([(1, SKILL_EMBED_XML)])]), SKILL_EMBED_XML, repairs)
    assert root is not None and repairs and repairs[0]["rule"] == "strip_xml_comments"
    assert repairs[0]["count"] == 2 and repairs[0]["table"] == SKILL_EMBED_XML
    assert repairs[0]["sample"] and "-----" in repairs[0]["sample"]
    assert "strip_xml_comments" in caplog.text and SKILL_EMBED_XML in caplog.text


def test_u18_unknown_bad_xml_reports_failure_instead_of_swallowing_it():
    """SkillDescConfigXML 没有登记的修复规则：坏 XML 必须报错，不能笼统套用别的表的规则。"""
    broken = '<config><pet><s id="1" skillBaseType="普攻技"></pet></config>'
    with pytest.raises(ExtractError) as excinfo:
        _xml_root(make_swf([binary_data(1, broken.encode("utf-8")),
                            symbol_class([(1, SKILL_DESC_XML)])]), SKILL_DESC_XML)
    assert "没有登记的修复规则" in str(excinfo.value)
    with pytest.raises(ExtractError):
        extract_skill_desc_report(make_swf([binary_data(1, broken.encode("utf-8")),
                                           symbol_class([(1, SKILL_DESC_XML)])]))
    with pytest.raises(ExtractError):
        _xml_root(make_swf([binary_data(1, b"<r/>")]), "mmo.not.exists__xmlClass")


def test_u18_synthetic_404_keeps_path_status_and_reason_in_the_provenance():
    """合成 404：错误里保留资源路径与状态，来源清单留下失败记录（仍按失败处理）。"""
    fd = FakeDownloader({"start~": START.encode("utf-8"),
                         "versiondata~20260930468207480.swf": versiondata_swf()})
    collected = {}
    with pytest.raises(FetchError) as excinfo:
        fetch_all(fd, now_ms=1, log=lambda s: None, provenance=collected,
                  keys=("interfaces",))
    message = str(excinfo.value)
    assert "library/interfaces~11.swf" in message and "没有" in message
    record = collected["resources"][-1]
    assert record["key"] == "interfaces" and record["path"] == "library/interfaces"
    assert record["status"] == "下载失败" and record["reason"]
    assert record["sha256"] is None and record["size"] is None


def test_u18_missing_optional_table_is_reported_not_claimed(monkeypatch, caplog):
    from aoqi_sim.sources import _optional_table
    notes = []
    with caplog.at_level(logging.WARNING):
        assert _optional_table({}, "battleconfig", extract_skill_desc_report, "官方分类表", notes) is None
    assert notes == [{"status": "资源缺失", "reason": "battleconfig 资源缺失"}]
    assert "官方分类表" in caplog.text


# ---- U19：原始未知属性、单引号、非自闭合标签、重复 id；原始与规范字段及来源可查 ----

def test_u19_standard_parser_handles_single_quotes_and_unknown_attributes():
    report = parse_skill_desc_report(SKILL_XML)
    assert report["source"] == "标准 XML 解析" and report["repairs"] == []
    row = report["rows"]["207580"]
    assert row["skillBaseType"] == "超杀技" and row["attackType"] == "近身"
    raw = report["raw_rows"]["207580"]["attributes"]
    assert raw["extendedField"] == "未知属性"
    assert report["raw_rows"]["207580"]["unknown_attributes"] == ["extendedField"]


def test_u19_duplicate_id_keeps_the_first_row_and_is_diagnosed():
    report = parse_skill_desc_report(SKILL_XML)
    assert report["duplicate_ids"] == ["207580"]
    assert report["rows"]["207580"]["skillBaseType"] == "超杀技"      # 首次出现，不被后面的恢复技覆盖
    assert any("重复行" in note and "保留首次" in note for note in report["diagnostics"])
    assert report["row_count"] == 3 and report["count"] == 2


def test_u19_row_snapshot_keeps_raw_and_normalized_fields():
    report = parse_skill_desc_report(SKILL_XML)
    table = snapshot_mod.skill_table_snapshot(report)
    row = table["rows"]["207580"]
    assert row["raw"]["extendedField"] == "未知属性"
    assert row["normalized"]["skillBaseType"] == "超杀技"
    assert table["repairs"] == [] and table["note"] == "标准 XML 解析"


# ---- U20：相同快照零差异、增删与字段变化稳定可读、只变时间/路径不算差异、旧命令兼容 ----

def _snap(tables, source=None, generated_at="2026-10-10T00:00:00"):
    return snapshot_mod.build_snapshot(tables, source=source, generated_at=generated_at)


def _table(rows, **extra):
    return snapshot_mod.table_snapshot(rows, **extra)


def test_u20_identical_snapshots_have_zero_differences():
    rows = {"107580": {"raw": {"id": "107580"}, "normalized": {"skillType": "超物攻"}}}
    a = _snap({"SkillDescConfigXML": _table(rows)}, {"path": "C:/a.swf", "sha256": "aa"})
    b = _snap({"SkillDescConfigXML": _table(rows)}, {"path": "D:/b.swf", "sha256": "bb"},
              generated_at="2026-10-11T12:00:00")
    diff = snapshot_mod.diff_snapshots(a, b)
    assert diff["identical"] is True and diff["tables"] == []
    assert diff["totals"] == {"added": 0, "removed": 0, "changed": 0}
    assert "零差异" in snapshot_mod.render_diff(diff)
    # 各自的版本与指纹仍展示，只是不参与是否有差异的判断
    assert diff["source"]["a"]["sha256"] == "aa" and diff["source"]["b"]["sha256"] == "bb"
    assert "path" not in diff["source"]["a"]


def test_u20_added_removed_and_changed_rows_are_stable_and_readable():
    a = _snap({"SkillDescConfigXML": _table({
        "2": {"raw": {"id": "2"}, "normalized": {"skillType": "物攻"}},
        "10": {"raw": {"id": "10"}, "normalized": {"skillType": "魔攻"}},
        "107580": {"raw": {"id": "107580"}, "normalized": {"ft": "伤害"}},
    })})
    b = _snap({"SkillDescConfigXML": _table({
        "2": {"raw": {"id": "2"}, "normalized": {"skillType": "超物攻"}},
        "107580": {"raw": {"id": "107580"}, "normalized": {"ft": "伤害"}},
        "207580": {"raw": {"id": "207580"}, "normalized": {"ft": "伤害"}},
    })})
    diff = snapshot_mod.diff_snapshots(a, b)
    assert diff["identical"] is False
    table = diff["tables"][0]
    assert table["added"] == ["207580"] and table["removed"] == ["10"]
    assert table["changed"] == [{"key": "2", "fields": [
        {"field": "normalized.skillType", "a": "物攻", "b": "超物攻"}]}]
    assert diff["totals"] == {"added": 1, "removed": 1, "changed": 1}
    text = snapshot_mod.render_diff(diff)
    assert "新增：207580" in text and "删除：10" in text and "normalized.skillType" in text


def test_u20_key_order_is_numeric_then_text_and_diff_is_serializable():
    a = _snap({"SkillExecuteXML": _table({"10": {"raw": {}, "normalized": {}},
                                          "2": {"raw": {}, "normalized": {}},
                                          "abc": {"raw": {}, "normalized": {}}})})
    b = _snap({"SkillExecuteXML": _table({"10": {"raw": {}, "normalized": {}}})})
    diff = snapshot_mod.diff_snapshots(a, b)
    assert diff["tables"][0]["removed"] == ["2", "abc"]        # 数值键按数值，文本键在后
    assert json.loads(json.dumps(diff, ensure_ascii=False))["totals"] == diff["totals"]


def test_u20_missing_table_and_schema_mismatch_are_reported():
    a = _snap({"A": _table({"1": {"raw": {}, "normalized": {}}})})
    b = _snap({"B": _table({"1": {"raw": {}, "normalized": {}}})})
    diff = snapshot_mod.diff_snapshots(a, b)
    assert [t["table"] for t in diff["tables"]] == ["A", "B"]
    assert diff["tables"][0]["missing_in"] == "b" and diff["tables"][1]["missing_in"] == "a"
    old = dict(a, schema_version=0)
    assert snapshot_mod.diff_snapshots(old, a)["warnings"]


def test_u20_provenance_summary_and_snapshot_dump_are_stable():
    snap = provenance_mod.snapshot(
        [provenance_mod.resource_record("battleconfig", "battleconfig/battleconfig", b"B", "url",
                                        "9", provenance_mod.BASIS_OVERRIDE)],
        [provenance_mod.table_record("SkillDescConfigXML", "已提取", rows=2)],
        note="测试", now=__import__("datetime").datetime(2026, 10, 10, 1, 2, 3))
    text = provenance_mod.summarize(snap)
    assert "SkillDescConfigXML" in text and "热更新覆盖（start.xml）" in text
    assert provenance_mod.dumps(snap) == provenance_mod.dumps(snap)


def test_u20_config_diff_cli_round_trip(tmp_path):
    """旧命令兼容：snapshot 子命令 + diff 子命令可以在合成 SWF 上跑通。"""
    from tools.config_diff import build_snapshot_from_swf, main

    swf = make_swf([binary_data(1, SKILL_XML.encode("utf-8")),
                    symbol_class([(1, SKILL_DESC_XML)])])
    path = tmp_path / "battleconfig~260930372598462.swf"
    path.write_bytes(swf)
    snap = build_snapshot_from_swf(str(path), "旧")
    assert snap["tables"]["SkillDescConfigXML"]["count"] == 2
    assert snap["source"]["version"] == "260930372598462"
    assert snap["source"]["version_basis"] == provenance_mod.BASIS_FILENAME
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    assert main(["snapshot", "--battleconfig", str(path), "--out", str(a)]) == 0
    assert main(["snapshot", "--battleconfig", str(path), "--out", str(b)]) == 0
    out = tmp_path / "diff"
    assert main(["diff", "--a", str(a), "--b", str(b), "--out", str(out)]) == 0
    data = json.loads((out / "config-diff.json").read_text(encoding="utf-8"))
    assert data["identical"] is True
    assert "零差异" in (out / "config-diff.md").read_text(encoding="utf-8")


def test_u20_config_diff_dictionary_kind_uses_the_real_extractors(tmp_path):
    """`--kind dictionary`：用夹具 interfaces + 图鉴 SWF 走通快照与差异，原始记录整条保留。"""
    from tools.config_diff import main

    fixtures = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
    interfaces = os.path.join(fixtures, "interfaces.swf")
    dictionary = os.path.join(fixtures, "petdictionarydataupdate.swf")
    base = tmp_path / "base.json"
    updated = tmp_path / "updated.json"
    for out in (base, updated):
        assert main(["snapshot", "--kind", "dictionary", "--dictionary-swf", dictionary,
                     "--interfaces", interfaces, "--out", str(out)]) == 0
    snap = json.loads(base.read_text(encoding="utf-8"))
    table = snap["tables"]["PetDictionaryDataItem"]
    assert table["count"] > 0
    sample = next(iter(table["rows"].values()))
    assert sample["raw"] and sample["normalized"]
    assert snap["source"]["files"][0]["sha256"] == provenance_mod.sha256(
        open(dictionary, "rb").read())
    out = tmp_path / "diff"
    assert main(["diff", "--a", str(base), "--b", str(updated), "--out", str(out)]) == 0
    assert json.loads((out / "config-diff.json").read_text(encoding="utf-8"))["identical"] is True
    assert main(["snapshot", "--kind", "dictionary", "--out", str(tmp_path / "x.json")]) == 1
