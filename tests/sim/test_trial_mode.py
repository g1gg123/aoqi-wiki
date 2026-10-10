import json

import pytest

import aoqi_sim.inputs as input_module
import battle_sim_main as app
from aoqi_sim.inputs import from_report
from aoqi_sim.sources import enemy_panels, template_panel
from tests.client.test_panel import EQUIP_NAMES, GIFT_NAMES, PROP_NAMES, STAGE, STAR, XML
from tests.client.test_progression import CFG
from aoqi_client.panel import parse_base_stats, sacred_plans


RECIPE = ["120", "3#1#1#1#1#1#1#3#2#2#2#2", "", "", "", "65,67", "70", "", "",
          "", "615:7#403:1|616:7#404:1", "", "0:1|1:1#357:1:1", "", "1042#1#12", ""]


def src_stub():
    return {
        "skills": {}, "cfg": CFG, "base": parse_base_stats(XML, PROP_NAMES),
        "gift_names": GIFT_NAMES, "equip_names": EQUIP_NAMES,
        "star_plans": sacred_plans(STAR), "stage_plans": sacred_plans(STAGE),
        "dictionary": {"6982": {"groupRaceId": 0, "legendSkillNo": None}},
        "ideals": {"PET_CONFIGS": {"6982": RECIPE}},
        "formations": {"9": {"pets": [{"id": 3375, "r": 6982, "strengthenId": 5}]}},
    }


def fighter(team, fid=3375, race=6982, x=0, y=0):
    return {"team_id": team, "fighter_id": fid, "race_id": race, "name": "试用精灵%s" % race,
            "hp": 1000000, "max_hp": 1000000, "vigour": 150, "position": {"x": x, "y": y},
            "raw": {"shp": 0}}


def battle(*fighters):
    return {"battle_id": 7, "raw": {"or": {"team": []}}, "fighters": list(fighters)}


def panel_keys(panel):
    from aoqi_sim.model import PANEL_KEYS
    return {key: panel[key] for key in PANEL_KEYS if key in panel}


def test_template_panel_matches_enemy_panels_for_same_race():
    src = src_stub()
    single = template_panel(src, 6982, 5)
    enemies, _, warnings = enemy_panels(src, 9)

    assert single["panel"] == enemies[3375]["panel"]
    assert single["codes"] == enemies[3375]["codes"]
    assert single["template_key"] == enemies[3375]["template_key"] == "6982"
    assert warnings == ["敌方 6982：%s" % warning for warning in single["warnings"]]


def test_from_report_trial_uses_template_five_for_both_teams():
    src = src_stub()
    report = battle(fighter(0, x=0), fighter(1, x=1, y=2))
    expected = template_panel(src, 6982, 5, wildcard_converted=False)

    inp, _ = from_report(src, report, {}, trial=True)

    assert [unit["panel"] for unit in inp["units"]] == [panel_keys(expected["panel"])] * 2
    assert inp["sources"]["kind"] == "trial"
    assert inp["sources"]["trial"] == {"template_id": 5,
                                        "units": {"0:3375": "6982", "1:3375": "6982"}}


def test_from_report_trial_ignores_colliding_roster_opponent_and_panel_sources():
    src = src_stub()
    report = battle(fighter(0), fighter(1, x=1, y=2))
    roster_record = {"id": 3375, "r": 6982, "fp": "invalid roster data"}
    overrides = {"3375": {"生命": 1}}

    inp, warnings = from_report(src, report, {3375: roster_record}, formation_id=9,
                                enemy_panel_overrides=overrides,
                                opponent={"records": {3375: roster_record}}, trial=True)

    template = template_panel(src, 6982, 5, wildcard_converted=False)
    assert all(unit["panel"] == panel_keys(template["panel"]) for unit in inp["units"])
    assert "试用模式忽略背包/对手/布阵面板来源" in warnings


def test_from_report_trial_assembles_each_units_template_progressions(monkeypatch):
    src = src_stub()
    report = battle(fighter(0), fighter(1, x=1, y=2))
    captured = {}

    def capture(_src, _units, _entry_ids, _handler_races, progressions=None, plugins=None):
        captured.update(progressions or {})
        return {}

    monkeypatch.setattr(input_module, "_assemble", capture)
    from_report(src, report, {}, trial=True)
    codes = template_panel(src, 6982, 5, wildcard_converted=False)["codes"]

    assert codes["stargod"] == "65:8#67:8#79:8"   # 万变金星保持原样，不变成推荐的 70
    assert captured == {"0:3375": codes, "1:3375": codes}


def test_from_report_trial_without_template_has_no_panel_and_warns():
    src = src_stub()
    report = battle(fighter(0, race=9999))

    inp, warnings = from_report(src, report, {}, trial=True)

    assert inp["units"][0]["panel"] is None
    assert inp["sources"]["trial"]["units"] == {"0:3375": "9999"}
    assert "试用单位 3375（试用精灵9999）没有养成模板 5" in warnings


def test_from_report_cli_trial_does_not_read_roster_or_pcap(tmp_path, monkeypatch):
    inspection = tmp_path / "inspection.json"
    inspection.write_text(json.dumps({}), encoding="utf-8")
    captured = {}

    monkeypatch.setattr(app, "Downloader", lambda _cache: object())
    monkeypatch.setattr(app, "_scene_options", lambda _args, _plugins: (None, []))
    monkeypatch.setattr(app, "load_battle", lambda *_args: battle(fighter(0), fighter(1, x=1, y=2)))
    monkeypatch.setattr(app, "load_dir", lambda _path: {})
    monkeypatch.setattr(app, "fetch_all", lambda *_args, **_kwargs: type("Fetched", (), {"files": {}})())
    monkeypatch.setattr(app, "load_sources", lambda _files, provenance=None: src_stub())
    monkeypatch.setattr(app, "_read_json", lambda path: pytest.fail("不应读取试用模式来源：%s" % path))
    monkeypatch.setattr(app, "pcap_pets", lambda _path: pytest.fail("不应读取试用模式抓包背包"))
    monkeypatch.setattr(app, "opponents_from_pcap", lambda _path: pytest.fail("不应读取试用模式对手阵容"))
    monkeypatch.setattr(app, "_write", lambda *_args: None)

    def capture(*args, **kwargs):
        captured["args"] = args
        captured.update(kwargs)
        return {"units": [], "sources": {}}, []

    monkeypatch.setattr(app, "from_report", capture)
    assert app.main(["from-report", "--inspection", str(inspection), "--out", str(tmp_path / "input.json"),
                     "--trial", "--roster", str(tmp_path / "missing-roster.json"),
                     "--pcap", str(tmp_path / "missing.pcapng"), "--opponent-json",
                     str(tmp_path / "missing-opponent.json")]) == 0

    assert captured["trial"] is True
    assert captured["opponent"] is None
    assert captured["args"][5] is None
