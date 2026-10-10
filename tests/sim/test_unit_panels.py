import json

import pytest

import battle_sim_main as app
from aoqi_sim.inputs import apply_unit_panels, parse_unit_panel
from aoqi_sim.model import PANEL_KEYS, normalize_input
from tests.sim.simbuild import make_input, make_unit


def sample_input(panel=None):
    return make_input([
        make_unit(0, 3306, 0),
        make_unit(1, 3999, 0, panel=panel),
    ])


def test_parse_unit_panel_reads_integer_and_decimal_values():
    parsed = parse_unit_panel("1:3999=生命=100000000,超物攻=0,超魔攻=0,超物防=0,超魔防=0")
    assert parsed == {
        "uid": "1:3999",
        "panel": {"生命": 100000000, "超物攻": 0, "超魔攻": 0, "超物防": 0, "超魔防": 0},
    }
    assert type(parsed["panel"]["生命"]) is int
    assert parse_unit_panel(" 0:3306 = 生命 = 1.5 , 速度 = 0 ") == {
        "uid": "0:3306", "panel": {"生命": 1.5, "速度": 0}
    }
    assert type(parse_unit_panel("0:3306=生命=1.5")["panel"]["生命"]) is float


def test_parse_unit_panel_rejects_unknown_field_and_lists_legal_fields():
    with pytest.raises(ValueError, match="合法字段") as exc:
        parse_unit_panel("1:3999=血量=100")
    assert all(key in str(exc.value) for key in PANEL_KEYS)


def test_parse_unit_panel_rejects_negative_values():
    with pytest.raises(ValueError, match="不能为负数"):
        parse_unit_panel("1:3999=生命=-1")


def test_parse_unit_panel_rejects_unparseable_values():
    with pytest.raises(ValueError, match="无法解析"):
        parse_unit_panel("1:3999=生命=很多")


def test_parse_unit_panel_rejects_missing_equals_and_shows_syntax():
    with pytest.raises(ValueError, match="阵营:单位ID=字段=数值"):
        parse_unit_panel("1:3999生命=100")


def test_parse_unit_panel_rejects_non_finite_values():
    with pytest.raises(ValueError):
        parse_unit_panel("1:3999=生命=nan")


def test_apply_unit_panels_overwrites_only_given_fields_and_later_specs_win():
    inp = sample_input(panel={"生命": 1000, "速度": 50, "超物攻": 10})
    specs = [parse_unit_panel("1:3999=生命=2000,超物攻=20"),
             parse_unit_panel("1:3999=生命=3000")]

    assert apply_unit_panels(inp, specs) is inp
    assert inp["units"][1]["panel"] == {"生命": 3000, "速度": 50, "超物攻": 20}
    assert inp["sources"]["unit_panels"] == specs


def test_apply_unit_panels_fills_missing_panel_fields_with_zero_and_validates_input():
    inp = sample_input(panel=None)
    spec = parse_unit_panel("1:3999=生命=100000000,超物攻=0,超魔攻=0,超物防=0,超魔防=0")

    apply_unit_panels(inp, [spec])

    assert inp["units"][1]["panel"] == dict((key, {
        "生命": 100000000, "超物攻": 0, "超魔攻": 0, "超物防": 0, "超魔防": 0,
    }.get(key, 0)) for key in PANEL_KEYS)
    normalized, _warnings = normalize_input(inp)
    assert normalized["units"][1]["panel"]["生命"] == 100000000


def test_apply_unit_panels_rejects_unknown_unit_and_lists_available_uids():
    with pytest.raises(ValueError, match="没有单位 1:9") as exc:
        apply_unit_panels(sample_input(), [parse_unit_panel("1:9=生命=100")])
    assert "0:3306" in str(exc.value) and "1:3999" in str(exc.value)


def test_from_report_cli_applies_unit_panels_and_reports_completed_trial_panel(tmp_path, monkeypatch, capsys):
    inspection = tmp_path / "inspection.json"
    inspection.write_text(json.dumps({}), encoding="utf-8")
    written = {}
    trial_input = sample_input(panel=None)

    monkeypatch.setattr(app, "Downloader", lambda _cache: object())
    monkeypatch.setattr(app, "_scene_options", lambda _args, _plugins: (None, []))
    monkeypatch.setattr(app, "load_battle", lambda *_args: {})
    monkeypatch.setattr(app, "load_dir", lambda _path: {})
    monkeypatch.setattr(app, "fetch_all", lambda *_args, **_kwargs: type("Fetched", (), {"files": {}})())
    monkeypatch.setattr(app, "load_sources", lambda _files, provenance=None: {})
    monkeypatch.setattr(app, "from_report", lambda *_args, **_kwargs: (
        trial_input, ["试用单位 3999（白板精灵）没有养成模板 5"]
    ))
    monkeypatch.setattr(app, "_write", lambda _dir, files: written.update(files))

    assert app.main(["from-report", "--inspection", str(inspection), "--out", str(tmp_path / "input.json"),
                     "--trial", "--unit-panel", "1:3999=生命=100000000,超物攻=0"]) == 0

    out = json.loads(written["input.json"])
    assert out["units"][1]["panel"]["生命"] == 100000000
    assert out["units"][1]["panel"]["超物攻"] == 0
    assert all(out["units"][1]["panel"][key] == 0 for key in PANEL_KEYS if key not in ("生命", "超物攻"))
    assert out["sources"]["unit_panels"] == [{"uid": "1:3999", "panel": {"生命": 100000000, "超物攻": 0}}]
    output = capsys.readouterr().out
    assert "警告：试用单位 3999（白板精灵）没有养成模板 5" in output
    assert "单位 1:3999 的面板由 --unit-panel 提供" in output
