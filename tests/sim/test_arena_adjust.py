import base64
import logging
from pathlib import Path

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.inputs import from_formation, from_report
from aoqi_sim.model import InputError, normalize_input
from aoqi_sim.plugins import load_dir
from aoqi_sim.presets import load_presets
from aoqi_sim.sources import load_sources
from tests.client.test_progression import CFG
from tests.sim.simbuild import make_input, make_unit


def adjust_config():
    return [
        {"name": "削弱", "desc": "每上阵1位削弱精灵，己阵全阵精灵双攻和双防降低5万点",
         "attack": [7228], "defend": [7301, 7319], "value": -50000},
        {"name": "小幅削弱", "desc": "双攻降低5万点，双防降低5万点",
         "attack": [7301, 7319], "defend": [7228, 7213, 7211, 7217, 7238, 7396], "value": -50000},
        {"name": "小幅加强", "desc": "双攻提升5万点，双防提升5万点",
         "attack": [6645, 7237, 7514], "defend": [7274, 7282], "value": 50000},
        {"name": "加强", "desc": "每上阵1位加强精灵，己阵全阵精灵双攻和双防提升5万点",
         "attack": [6471, 7266, 7337, 6623, 6631, 7115, 7123],
         "defend": [6471, 7266, 7337, 6515, 6521, 7115, 7123, 7447, 7471], "value": 50000},
    ]


def report_fighter(team, fid, race, name=None, bfs=""):
    return {"team_id": team, "fighter_id": fid, "race_id": race, "name": name or "单位%d" % fid,
            "hp": 1000, "max_hp": 1000, "vigour": 100,
            "position": {"x": fid % 3, "y": fid // 3},
            "raw": {"nskill": None, "uskills": None, "bfs": bfs}}


def report_battle(*fighters):
    return {"battle_id": 9, "raw": {"or": {"team": []}}, "fighters": list(fighters)}


def source(**extra):
    result = {"skills": {}, "dictionary": {}, "arena_adjust": adjust_config()}
    result.update(extra)
    return result


def plugins_by_uid(inp):
    """只看竞技场平衡调整的内联插件；单位插件项可能是字符串 ID（如专属精灵插件）。"""
    return {u["uid"]: [p for p in u["plugins"]
                       if isinstance(p, dict) and p.get("id", "").startswith("arena:adjust:")]
            for u in inp["units"]}


def report_input(*units, **scene):
    battle = report_battle(*units)
    scene_args = {"pvp": True, "arena_adjust": True, "challenger": 0}
    scene_args.update(scene)
    inp, warnings = from_report(source(), battle, {}, scene=scene_args)
    return inp, warnings


def value_by_uid(inp):
    return {item["uid"]: item["value"] for item in inp["sources"]["arena_adjust"]}


def test_defend_severe_tier_reduces_the_whole_team_per_matching_pet():
    inp, _ = report_input(report_fighter(0, 10, 1), report_fighter(1, 20, 7319),
                          report_fighter(1, 21, 7000))
    assert value_by_uid(inp) == {"1:20": -50000, "1:21": -50000}

    inp, _ = report_input(report_fighter(0, 10, 1), report_fighter(1, 20, 7319),
                          report_fighter(1, 21, 7301), report_fighter(1, 22, 7000))
    assert value_by_uid(inp) == {"1:20": -100000, "1:21": -100000, "1:22": -100000}


def test_minor_and_severe_tiers_stack_on_the_matching_unit():
    inp, _ = report_input(report_fighter(0, 10, 1), report_fighter(1, 20, 7319),
                          report_fighter(1, 21, 7396), report_fighter(1, 22, 7000))
    assert value_by_uid(inp) == {"1:20": -50000, "1:21": -100000, "1:22": -50000}
    assert next(x for x in inp["sources"]["arena_adjust"] if x["uid"] == "1:21")["tiers"] == ["削弱", "小幅削弱"]


def test_challenger_uses_attack_list_and_minor_effect_is_self_only():
    inp, _ = report_input(report_fighter(0, 10, 7000), report_fighter(0, 11, 7001),
                          report_fighter(1, 20, 7319), challenger=1)
    assert value_by_uid(inp) == {"1:20": -50000}


def test_skin_race_maps_to_group_race_before_matching():
    src = source(dictionary={"9001": {"groupRaceId": 7319}})
    inp, _ = from_report(src, report_battle(report_fighter(0, 10, 1), report_fighter(1, 20, 9001)), {},
                         scene={"pvp": True, "arena_adjust": True, "challenger": 0})
    assert value_by_uid(inp) == {"1:20": -50000}


def test_pve_scene_does_not_attach_arena_adjustment():
    inp, _ = from_report(source(), report_battle(report_fighter(0, 10, 7319)), {}, scene={"pvp": False})
    assert plugins_by_uid(inp)["0:10"] == []
    assert inp["sources"]["arena_adjust"] == []


def test_unparseable_description_skips_tier_and_warns():
    config = adjust_config()
    config[0]["desc"] = "降低双攻和双防"
    config[0]["value"] = None
    inp, warnings = from_report(dict(source(), arena_adjust=config),
                                report_battle(report_fighter(0, 10, 1), report_fighter(1, 20, 7319)), {},
                                scene={"pvp": True, "arena_adjust": True, "challenger": 0})
    assert value_by_uid(inp) == {}
    assert any("竞技场平衡调整「削弱」的 tabDesc 无法解析，已跳过" in warning for warning in warnings)


def test_report_bfs_cross_check_warns_on_mismatch_and_accepts_matching_reduction():
    inp, warnings = report_input(report_fighter(0, 10, 1), report_fighter(1, 20, 7319, "目标"))
    assert any("竞技场平衡调整与战报开战状态不一致：队 1 单位 20（目标）预测 -50000，战报 bfs" in w
               for w in warnings)

    _inp, warnings = report_input(report_fighter(0, 10, 1),
                                  report_fighter(1, 20, 7319, "目标", "40128,40130"))
    assert not any("竞技场平衡调整与战报开战状态不一致" in w for w in warnings)

    config = adjust_config()[2]
    _inp, warnings = from_report(dict(source(), arena_adjust=[config]),
                                 report_battle(report_fighter(0, 10, 1), report_fighter(1, 20, 7274)), {},
                                 scene={"pvp": True, "arena_adjust": True, "challenger": 0})
    assert any("竞技场平衡调整与战报开战状态不一致" in w
               and "50000" in w for w in warnings)

    _inp, warnings = from_report(dict(source(), arena_adjust=[config]),
                                 report_battle(report_fighter(0, 10, 1),
                                               report_fighter(1, 20, 7274, "目标", "40116,40118")), {},
                                 scene={"pvp": True, "arena_adjust": True, "challenger": 0})
    assert not any("竞技场平衡调整与战报开战状态不一致" in w
                   for w in warnings)


def test_from_formation_plugin_changes_engine_start_stats():
    code_text = "{v0ps[{p0r7319}]a6i17}"
    code = "AQ" + base64.b64encode(code_text.encode("ascii")).decode("ascii") + "LEGEND"
    dictionary = {"7319": {"raceId": 7319, "orgName": "目标", "groupRaceId": 0, "quality": ""}}
    pet = {"instance_id": 19, "race_id": 7319, "name": "目标", "hp": 1000000, "speed": 100,
           "super_phy_atk": 700000, "super_mag_atk": 600000, "super_phy_def": 500000,
           "super_mag_def": 400000, "raw": {}}
    enemy = make_unit(1, 30, 0, race_id=1)
    src = {"dictionary": dictionary, "skills": {}, "cfg": CFG, "arena_adjust": adjust_config()}
    inp, _ = from_formation(src, code, {"pets": [pet]}, {"units": [enemy], "hero": None, "sources": {}},
                            scene={"pvp": True, "arena_adjust": True, "challenger": 0})
    # 本体 7319 会挂上专属精灵插件（精灵:5327:究），引擎需要能解析它
    engine = Engine(inp, load_dir(str(Path(__file__).resolve().parents[2] / "plugins" / "spirits")),
                    handlers={}, scene_handlers={})
    engine.run()
    unit = engine.units["0:19"]
    assert unit.stat("超物攻") == 650000
    assert unit.stat("超魔攻") == 550000
    assert unit.stat("超物防") == 450000
    assert unit.stat("超魔防") == 350000


def test_pvp_without_arena_adjust_does_not_attach_adjustments_or_warn():
    inp, warnings = from_report(source(),
                                report_battle(report_fighter(0, 10, 1), report_fighter(1, 20, 7319)), {},
                                scene={"pvp": True})
    assert all(not plugins for plugins in plugins_by_uid(inp).values())
    assert inp["sources"]["arena_adjust"] == []
    assert not any("竞技场平衡调整与战报开战状态不一致" in warning for warning in warnings)


def test_arena_presets_enable_adjustment_but_ranked_preset_does_not():
    root = Path(__file__).resolve().parents[2]
    presets = load_presets(root / "presets")
    assert presets["经典竞技场"]["scene"]["arena_adjust"] is True
    assert presets["传奇竞技场"]["scene"]["arena_adjust"] is True
    assert presets["排位赛"]["scene"].get("arena_adjust", False) is False


def test_model_rejects_non_boolean_arena_adjust():
    inp = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    inp["scene"]["arena_adjust"] = 1
    with pytest.raises(InputError, match="scene.arena_adjust 应为 true 或 false"):
        normalize_input(inp)


def test_load_sources_tolerates_missing_optional_arena_resource(monkeypatch, caplog):
    import aoqi_sim.sources as sources

    constants = {
        "PetDataBaseStats": {"PROPS": []}, "PetGift": {"PROPS": []},
        "EquipmentEffectPropertType": {"NAMES": []}, "SE_StarUpgradeConfig": {"UPDAGE_STAR_UPGRADE_PLANS": []},
        "SE_StageUpgradeConfig": {"UPDAGE_STAGE_UPGRADE_PLANS": []},
        "IdealProductionContents": {"PET_CONFIGS": {}},
        "ConfigureFormationDefines": {"FORMATION_DATAS": {}},
    }
    monkeypatch.setattr(sources, "create_param_names", lambda _x: {})
    monkeypatch.setattr(sources, "extract_pets", lambda _x, _y: {})
    monkeypatch.setattr(sources, "extract_skills", lambda _x: {})
    monkeypatch.setattr(sources, "extract_restraint", lambda _x: {})
    monkeypatch.setattr(sources, "binary_blobs", lambda _x: {sources.PETDATA_XML: b""})
    monkeypatch.setattr(sources, "parse_base_stats", lambda *_x: {})
    monkeypatch.setattr(sources, "load_config", lambda _x: None)
    monkeypatch.setattr(sources, "sacred_plans", lambda _x: {})
    monkeypatch.setattr(sources, "class_constants", lambda _x, name: constants[name])
    files = {key: b"" for key in sources.KEYS if key != "arenav3service"}

    with caplog.at_level(logging.WARNING):
        loaded = load_sources(files)
    assert loaded["arena_adjust"] == []
    assert "竞技场精灵平衡资源缺失" in caplog.text
    files["arenav3service"] = b""
    loaded = load_sources(files)
    assert loaded["arena_adjust"] == []
    assert "竞技场精灵平衡资源解析失败" in caplog.text


def test_load_sources_reads_arena_adjust_constant(monkeypatch):
    import aoqi_sim.sources as sources

    constants = {
        "PetDataBaseStats": {"PROPS": []}, "PetGift": {"PROPS": []},
        "EquipmentEffectPropertType": {"NAMES": []}, "SE_StarUpgradeConfig": {"UPDAGE_STAR_UPGRADE_PLANS": []},
        "SE_StageUpgradeConfig": {"UPDAGE_STAGE_UPGRADE_PLANS": []},
        "IdealProductionContents": {"PET_CONFIGS": {}},
        "ConfigureFormationDefines": {"FORMATION_DATAS": {}},
        "ArenaV3PetAdjustConfig": {"PET_ADJUST_CONFIG": [
            {"tabName": "削弱", "tabDesc": "降低5万点", "attackPetIds": "7228", "defendPetIds": "7301#7319"}]},
    }
    monkeypatch.setattr(sources, "create_param_names", lambda _x: {})
    monkeypatch.setattr(sources, "extract_pets", lambda _x, _y: {})
    monkeypatch.setattr(sources, "extract_skills", lambda _x: {})
    monkeypatch.setattr(sources, "extract_restraint", lambda _x: {})
    monkeypatch.setattr(sources, "binary_blobs", lambda _x: {sources.PETDATA_XML: b""})
    monkeypatch.setattr(sources, "parse_base_stats", lambda *_x: {})
    monkeypatch.setattr(sources, "load_config", lambda _x: None)
    monkeypatch.setattr(sources, "sacred_plans", lambda _x: {})
    monkeypatch.setattr(sources, "class_constants", lambda _x, name: constants[name])
    files = {key: b"" for key in sources.KEYS}

    loaded = load_sources(files)
    assert loaded["arena_adjust"] == [{
        "name": "削弱", "desc": "降低5万点",
        "attack": [7228], "defend": [7301, 7319], "value": -50000}]
