import json

import pytest

import battle_sim_main as app
from aoqi_sim.inputs import apply_unit_plugins, parse_unit_plugin


LIBRARY = {"星神:神圣守护": {"id": "星神:神圣守护"}, "星神:诛敌不息": {"id": "星神:诛敌不息"},
           "元魂:觉醒增伤": {"id": "元魂:觉醒增伤"}}


def sample_input():
    return {"units": [
        {"uid": "0:3306", "plugins": ["星神:诛敌不息", {"id": "元魂:觉醒增伤", "params": {"value": 0.05}}]},
        {"uid": "1:3264", "plugins": ["元魂:觉醒减伤"]},
    ], "sources": {}}


def test_parse_unit_plugin_add_and_remove():
    assert parse_unit_plugin("1:3264=星神:神圣守护") == {"uid": "1:3264", "op": "add", "plugin": "星神:神圣守护"}
    assert parse_unit_plugin(" 0:3306 = -星神:诛敌不息 ") == \
        {"uid": "0:3306", "op": "remove", "plugin": "星神:诛敌不息"}
    for bad in ("1:3264", "3264=星神:神圣守护", "1:3264=", "1:3264=-", "a:b=星神:神圣守护"):
        with pytest.raises(ValueError):
            parse_unit_plugin(bad)


def test_apply_unit_plugins_adds_and_removes_and_records_sources():
    inp = sample_input()
    specs = [parse_unit_plugin("1:3264=星神:神圣守护"), parse_unit_plugin("0:3306=-星神:诛敌不息"),
             parse_unit_plugin("0:3306=-元魂:觉醒增伤")]

    apply_unit_plugins(inp, specs, LIBRARY)

    assert inp["units"][0]["plugins"] == []
    assert inp["units"][1]["plugins"] == ["元魂:觉醒减伤", "星神:神圣守护"]
    assert inp["sources"]["unit_plugins"] == specs


def test_apply_unit_plugins_rejects_unknown_unit_plugin_or_missing_removal():
    with pytest.raises(ValueError, match="没有单位 9:9"):
        apply_unit_plugins(sample_input(), [parse_unit_plugin("9:9=星神:神圣守护")], LIBRARY)
    with pytest.raises(ValueError, match="插件库里没有"):
        apply_unit_plugins(sample_input(), [parse_unit_plugin("1:3264=星神:不存在")], LIBRARY)
    with pytest.raises(ValueError, match="没有挂插件 星神:神圣守护"):
        apply_unit_plugins(sample_input(), [parse_unit_plugin("1:3264=-星神:神圣守护")], LIBRARY)
    with pytest.raises(ValueError, match="已经挂了"):
        apply_unit_plugins(sample_input(), [parse_unit_plugin("0:3306=星神:诛敌不息")], LIBRARY)


def test_from_report_cli_applies_unit_plugins(tmp_path, monkeypatch):
    inspection = tmp_path / "inspection.json"
    inspection.write_text(json.dumps({}), encoding="utf-8")
    written = {}

    monkeypatch.setattr(app, "Downloader", lambda _cache: object())
    monkeypatch.setattr(app, "_scene_options", lambda _args, _plugins: (None, []))
    monkeypatch.setattr(app, "load_battle", lambda *_args: {})
    monkeypatch.setattr(app, "load_dir", lambda _path: dict(LIBRARY))
    monkeypatch.setattr(app, "fetch_all", lambda *_args, **_kwargs: type("Fetched", (), {"files": {}})())
    monkeypatch.setattr(app, "load_sources", lambda _files, provenance=None: {})
    monkeypatch.setattr(app, "from_report", lambda *_args, **_kwargs: (sample_input(), []))
    monkeypatch.setattr(app, "_write", lambda _dir, files: written.update(files))

    assert app.main(["from-report", "--inspection", str(inspection), "--out", str(tmp_path / "input.json"),
                     "--trial", "--unit-plugin", "1:3264=星神:神圣守护",
                     "--unit-plugin", "0:3306=-星神:诛敌不息"]) == 0

    out = json.loads(written["input.json"])
    assert out["units"][0]["plugins"] == [{"id": "元魂:觉醒增伤", "params": {"value": 0.05}}]
    assert out["units"][1]["plugins"] == ["元魂:觉醒减伤", "星神:神圣守护"]
