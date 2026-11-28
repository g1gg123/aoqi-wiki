# -*- coding: utf-8 -*-
"""排位防御之力接入模拟器：对照表、24/25/26 场景处理器、预设与命令行接入。

两条规格：`docs/research/2026-10-27-排位防御之力插件-规格.md` 第 2～5 节（接入骨架）与
`docs/superpowers/specs/2026-11-28-排位新赛季防御之力-design.md`（2026-11-27 换季：24 整条改写、新增 26、
25 退场）。全部用合成数据。本赛季只做 22 战意强化、24 强敌限制、26 繁花成阵；
20/23/25 等其他 id 只警告、不写 sources.unmodeled。
"""
import json
import types
from pathlib import Path

import pytest

import battle_sim_main as app
from aoqi_sim import arena, lineup
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import load_scene_handlers
from aoqi_sim.handlers.scene_paiwei import SOURCE_25
from aoqi_sim.paiwei_buffs import (DEFENSE_BUFF_HANDLERS, defense_buff_handler,
                                   defense_buff_scene)
from aoqi_sim.presets import build_scene, load_preset
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

# PVP 接入用现成的合成桩（阵型代码 + 背包 + 对手消息），与本任务无关的校验照旧走真实实现
from tests.sim.test_fifth_review_pvp import opponent_stub, plugins as pvp_plugins, pvp_src
from tests.sim.test_inputs import CODE, ROSTER

_MISSING = object()


# ---------------------------------------------------------------- 战斗构造

def defender(fid, slot, job=None, **extra):
    return make_unit(1, fid, slot, hp=1000000, job=job, **extra)


def battle(defenders, enemies=None, rules=("scene:多职协同",), seed=7, resources=None):
    """防守方（队 1）挂一条防御之力处理器，返回 (engine, 队 1 的场景 HandlerAPI)。"""
    enemies = enemies if enemies is not None else [make_unit(0, 1, 0, hp=10000000, job=21)]
    scene = {"handlers": {"1": list(rules)}}
    if resources is not None:
        scene["resources"] = resources
    engine = Engine(make_input(enemies + defenders, seed=seed, **scene), {})
    engine.begin()
    api = next(api for api in reversed(engine.handler_bindings) if api.team == 1)
    return engine, api


def multi_job_defenders(slots=(24, 24, 24, 22, 23, 21)):
    """默认阵容：神盾 3 位 + 神攻/神平衡/神速 各 1 位（4 种基础职业齐全、最多神盾 3 位）。"""
    return [defender(10 + index, index, job) for index, job in enumerate(slots)]


def status_left(api, uid, name):
    status = api.status_source(uid, name, SOURCE_25)
    return None if status is None or status.duration is None else status.duration["left"]


# ---------------------------------------------------------------- 1. 对照表

def test_handler_table_only_this_season():
    assert defense_buff_handler(22) == "scene:战意强化"
    assert defense_buff_handler(24) == "scene:强敌限制"
    assert defense_buff_handler(26) == "scene:繁花成阵"
    for buff_id in (1, 20, 21, 23, 25):                        # 25 多职协同 2026-11-27 已退场
        assert defense_buff_handler(buff_id) is None
    for bad in (True, "26", 2.5, 22.0):
        with pytest.raises(ValueError, match="防御之力 id 应为整数"):
            defense_buff_handler(bad)
    assert sorted(DEFENSE_BUFF_HANDLERS) == [22, 24, 26]


# ---------------------------------------------------------------- 2. defense_buff_scene

def test_scene_none_records_without_warning():
    handlers, record, warnings = defense_buff_scene(None, 1)
    assert handlers == [] and warnings == []
    assert record == {"team": 1, "id": None, "name": None, "handler": None}


def test_scene_modeled_this_season_uses_official_name():
    table = {26: {"id": 26, "name": "繁花成阵"}, 20: {"id": 20, "name": "专职强化"}}
    handlers, record, warnings = defense_buff_scene(26, 1, table)
    assert handlers == ["scene:繁花成阵"] and warnings == []
    assert record == {"team": 1, "id": 26, "name": "繁花成阵", "handler": "scene:繁花成阵"}
    assert "modeled" not in record and "reason" not in record      # 规格第 2 节：不写这两个字段

    handlers, record, warnings = defense_buff_scene(20, 1, table)
    assert handlers == []
    assert record == {"team": 1, "id": 20, "name": "专职强化", "handler": None}
    assert warnings == ["防御之力 20（专职强化）不是本赛季的防御之力，模拟里不生效"]


def test_scene_without_official_table_only_shows_id():
    handlers, record, warnings = defense_buff_scene(21, 1)
    assert handlers == [] and record["name"] is None
    assert warnings == ["防御之力 21不是本赛季的防御之力，模拟里不生效"]


# ---------------------------------------------------------------- 3. scene:强敌限制（24，2026-11-27 新版）

def strong_battle(defenders, enemies, round_no=1):
    """守方挂 24 并进入指定大回合（新版效果在「大回合开始」才施加）。"""
    engine, api = battle(defenders, enemies=enemies, rules=("scene:强敌限制",))
    engine.begin_round(round_no)
    return engine, api


def test_strong_enemy_limits_drops_all_enemies_until_two_watchers_acted():
    enemies = [make_unit(0, 1, 0, job=21, power_max=3000000),
               make_unit(0, 2, 1, job=22, power_max=1000000),
               make_unit(0, 3, 2, job=23, power_max=2000000),
               make_unit(0, 4, 3, job=24, power_max=1000000)]
    engine, api = strong_battle([defender(99, 8, 24)], enemies)
    assert api._paiwei_strong_enemy_watch == {"0:1", "0:3"}     # 战力最高 2 位
    for uid in ("0:1", "0:2", "0:3", "0:4"):                    # 敌阵全员都减
        unit = api.unit(uid)
        assert unit.stat("超物攻") == unit.panel["超物攻"] - 150000
        assert unit.stat("超魔攻") == unit.panel["超魔攻"] - 150000
        assert unit.flat["暴击率"] == pytest.approx(-0.6)
        assert unit.flat["超物防"] == 0                         # 新版不再降双防
    engine.fire("出手结算后", actor=api.unit("0:1"))
    assert api.unit("0:2").flat["超物攻"] == -150000            # 另一位还没出手
    engine.fire("出手结算后", actor=api.unit("0:3"))
    assert all(api.unit(uid).flat["超物攻"] == 0 for uid in ("0:1", "0:2", "0:3", "0:4"))
    assert not any(item["message"].startswith("强敌限制") for item in engine.unsupported_list)


def test_strong_enemy_limits_reports_when_all_power_missing():
    enemies = [make_unit(0, 1, 0, job=21), make_unit(0, 2, 1, job=22)]
    engine, api = strong_battle([defender(99, 8, 24)], enemies)
    assert all(api.unit(uid).flat["超物攻"] == 0 for uid in ("0:1", "0:2"))
    assert any(item["message"] == "强敌限制：敌阵缺极限战斗力，无法选定战力最高2位精灵"
               for item in engine.unsupported_list)


def test_strong_enemy_limits_counts_missing_power_as_zero():
    enemies = [make_unit(0, 1, 0, job=21),                      # 缺战力（按 0）
               make_unit(0, 2, 1, job=22),                      # 缺战力（按 0）
               make_unit(0, 3, 2, job=23, power_max=1)]         # 1 > 0，唯一有战力的
    engine, api = strong_battle([defender(99, 8, 24)], enemies)
    assert "0:3" in api._paiwei_strong_enemy_watch
    assert api.unit("0:3").flat["超物攻"] == -150000
    assert any("缺极限战斗力" in item["message"] and "按 0 计" in item["message"]
               for item in engine.unsupported_list)


# ---------------------------------------------------------------- 4. scene:多职协同（25）

def test_multi_job_grants_statuses_to_majority_job_only():
    engine, api = battle(multi_job_defenders())
    assert api._paiwei_multi_job_holders == ["1:10", "1:11", "1:12"]
    for uid in ("1:10", "1:11", "1:12"):
        assert status_left(api, uid, "伤害提升") == 6
        assert status_left(api, uid, "受伤降低") == 6
        assert status_left(api, uid, "多职协同") == 6
        assert api.unit(uid).mod("伤害提升") == pytest.approx(0.8)
        assert api.unit(uid).mod("受伤减少") == pytest.approx(0.3)
    for uid in ("1:13", "1:14", "1:15"):
        assert api.status_source(uid, "伤害提升", SOURCE_25) is None
        assert api.status_source(uid, "多职协同", SOURCE_25) is None


def test_multi_job_requires_four_jobs_and_top_three():
    three_jobs, api = battle([defender(10, 0, 24), defender(11, 1, 24), defender(12, 2, 24),
                              defender(13, 3, 22), defender(14, 4, 23)])
    assert api._paiwei_multi_job_holders == []
    assert api.status_source("1:10", "伤害提升", SOURCE_25) is None

    top_two, api = battle([defender(20, 0, 24), defender(21, 1, 24), defender(22, 2, 22),
                           defender(23, 3, 23), defender(24, 4, 21)])
    assert api._paiwei_multi_job_holders == []
    assert api.status_source("1:20", "伤害提升", SOURCE_25) is None


@pytest.mark.parametrize("kind", ["神使", "异灵"])
def test_multi_job_does_not_count_companion_kinds(kind):
    """3 只神盾 + 神攻 + 神平衡只有 3 种职业；神使/异灵补一位神速也不算第 4 种。"""
    units = [defender(10, 0, 24), defender(11, 1, 24), defender(12, 2, 24),
             defender(13, 3, 22), defender(14, 4, 23),
             defender(20, 5, 21, relation={"kind": kind, "owner": "1:10"})]
    _engine, api = battle(units)
    assert api._paiwei_multi_job_holders == []
    assert api.status_source("1:10", "多职协同", SOURCE_25) is None


def test_multi_job_counts_contract_units():
    units = [defender(10, 0, 24), defender(11, 1, 24), defender(12, 2, 24),
             defender(13, 3, 22), defender(14, 4, 23),
             defender(20, 5, 21, relation={"kind": "契约", "owner": "1:10"})]
    _engine, api = battle(units)
    assert api._paiwei_multi_job_holders == ["1:10", "1:11", "1:12"]
    assert api._paiwei_multi_job_others == ["1:13", "1:14", "1:20"]


def test_multi_job_holder_drains_enemy_soul_only_when_hit():
    resources = {"0": {"通灵之魂": {"value": 10, "max": None}},
                 "1": {"通灵之魂": {"value": 10, "max": None}}}
    engine, api = battle(multi_job_defenders(), resources=resources)
    attacker = api.unit("0:1")

    engine.fire("受击后", actor=attacker, target=api.unit("1:13"))     # 非持有者受击：不扣
    assert api.resource(0, "通灵之魂") == 10
    engine.fire("受击后", actor=attacker, target=api.unit("1:10"))     # 持有者受击：敌阵 −1
    assert api.resource(0, "通灵之魂") == 9
    engine.fire("受击后", actor=attacker, target=api.unit("1:10"))     # 多段攻击每段各结算一次
    assert api.resource(0, "通灵之魂") == 8

    engine.resources[0]["通灵之魂"]["value"] = 0
    engine.fire("受击后", actor=attacker, target=api.unit("1:11"))
    assert api.resource(0, "通灵之魂") == 0                             # 最低 0，不变负


def test_multi_job_expires_after_six_own_complete_turns():
    engine, api = battle(multi_job_defenders())
    for _ in range(3):
        engine.end_turn(0)                       # 敌阵完整回合不缩短「己阵完整回合」状态
    assert status_left(api, "1:10", "伤害提升") == 6
    for _ in range(5):
        engine.end_turn(1)
    assert status_left(api, "1:10", "伤害提升") == 1
    assert status_left(api, "1:10", "多职协同") == 1
    engine.end_turn(1)
    assert api.status_source("1:10", "伤害提升", SOURCE_25) is None
    assert api.status_source("1:10", "受伤降低", SOURCE_25) is None
    assert api.status_source("1:10", "多职协同", SOURCE_25) is None


def test_multi_job_extends_once_per_round_per_other_unit():
    engine, api = battle(multi_job_defenders())
    engine.begin_round(1)
    engine.fire("出手结算后", actor=api.unit("1:13"))            # 神攻（非最多职业）出手
    assert status_left(api, "1:10", "伤害提升") == 9
    assert status_left(api, "1:10", "受伤降低") == 9
    assert status_left(api, "1:10", "多职协同") == 9

    engine.fire("出手结算后", actor=api.unit("1:14"))            # 另一只其他职业同一大回合出手也延长
    # dz-zy 试用（2026-10-28）之后：按精灵各 1 次
    assert status_left(api, "1:10", "伤害提升") == 12

    engine.fire("出手结算后", actor=api.unit("1:13"))            # 同一只精灵本大回合已用过
    # dz-zy 试用（2026-10-28）之后：按精灵各 1 次
    assert status_left(api, "1:10", "伤害提升") == 12

    engine.fire("出手结算后", actor=api.unit("1:10"))            # 最多职业自己出手不延长
    assert status_left(api, "1:10", "伤害提升") == 12

    engine.begin_round(2)                                        # 下个大回合可以再延长
    engine.fire("出手结算后", actor=api.unit("1:14"))
    assert status_left(api, "1:10", "伤害提升") == 15


def test_multi_job_third_other_unit_also_extends_same_round():
    """同一大回合里三只其他职业精灵依次出手，各延长 1 次：6 → 9 → 12 → 15。"""
    engine, api = battle(multi_job_defenders())
    engine.begin_round(1)
    for uid, left in (("1:13", 9), ("1:14", 12), ("1:15", 15)):
        engine.fire("出手结算后", actor=api.unit(uid))
        assert status_left(api, "1:10", "伤害提升") == left
        assert status_left(api, "1:10", "受伤降低") == left
        assert status_left(api, "1:10", "多职协同") == left


def test_multi_job_extension_does_not_revive_expired_statuses():
    engine, api = battle(multi_job_defenders())
    for _ in range(6):
        engine.end_turn(1)
    assert api.status_source("1:10", "伤害提升", SOURCE_25) is None
    engine.begin_round(7)
    engine.fire("出手结算后", actor=api.unit("1:13"))
    assert api.status_source("1:10", "伤害提升", SOURCE_25) is None
    assert api._paiwei_multi_job_extended == set()            # 什么都没延长，不占用本大回合额度


def test_multi_job_damage_up_capped_at_150_percent():
    engine, api = battle(multi_job_defenders())
    api.add_status("1:10", Status("伤害提升", "测试已有来源", params={"value": 0.8},
                                  tags=("灵初", "正面")), "测试已有来源")
    assert api.unit("1:10").mod("伤害提升") == pytest.approx(1.5)    # 0.8 + 0.8 截到官方上限 150%


# ---------------------------------------------------------------- 5. 预设

def test_ranked_preset_has_no_hardcoded_handlers():
    root = Path(__file__).resolve().parents[2]
    preset = load_preset(root / "presets" / "排位赛.json")
    registry = load_scene_handlers()
    scene, _warnings = build_scene(preset, known_handlers=registry)

    # 排位防御之力接入（2026-10-27）之后：防守规则按守阵 buff_id 挂一条。
    assert scene["handlers"] == {"0": [], "1": []}
    assert scene.get("challenger", 0) == 0
    assert preset["status"] == "待验证"
    assert "防守方规则按守阵玩家的防御之力" in preset["note"]
    assert "from-report 用 --defense-buff 指定" in preset["note"]
    assert "22 战意强化、24 强敌限制、26 繁花成阵" in preset["note"]
    assert {"scene:强敌限制", "scene:多职协同", "scene:繁花成阵"} <= set(registry)


# ---------------------------------------------------------------- 6. PVP 接入

def pvp_presets(*names):
    return {name: {"id": name, "name": name, "kind": "pvp", "status": "待验证",
                   "scene": {"lineup": "6+1", "pvp": True}} for name in names}


def pvp_build(defense_buff=_MISSING, scene_name="排位赛"):
    src = pvp_src()
    src["qc_buffs"] = {26: {"id": 26, "name": "繁花成阵"},
                       20: {"id": 20, "name": "专职强化"}}
    opponent = opponent_stub()
    if defense_buff is not _MISSING:
        opponent["defense_buff"] = defense_buff
    inp, warnings, _formation = lineup.pvp_input(
        src, CODE, ROSTER, opponent, scene_name, pvp_presets(scene_name), pvp_plugins())
    return inp, warnings


def test_pvp_input_attaches_modeled_defense_buff():
    inp, warnings = pvp_build(26)
    assert inp["scene"]["handlers"]["1"] == ["scene:繁花成阵"]
    assert inp["sources"]["defense_buff"]["1"] == {
        "team": 1, "id": 26, "name": "繁花成阵", "handler": "scene:繁花成阵"}
    assert not any("防御之力" in warning for warning in warnings)


def test_pvp_input_other_season_buff_warns_without_unmodeled():
    inp, warnings = pvp_build(20)
    assert inp["scene"]["handlers"]["1"] == []
    assert inp["sources"]["defense_buff"]["1"] == {
        "team": 1, "id": 20, "name": "专职强化", "handler": None}
    assert [w for w in warnings if "防御之力" in w] == [
        "防御之力 20（专职强化）不是本赛季的防御之力，模拟里不生效"]
    assert "defense_buff:20" not in (inp["sources"].get("unmodeled") or {})


def test_pvp_input_none_buff_records_without_effect():
    inp, warnings = pvp_build(None)
    assert inp["scene"]["handlers"]["1"] == []
    assert not any("防御之力" in warning for warning in warnings)
    assert inp["sources"]["defense_buff"]["1"] == {
        "team": 1, "id": None, "name": None, "handler": None}


def test_pvp_input_ignores_defense_buff_in_arena_scene():
    inp, warnings = pvp_build(26, scene_name="经典竞技场")
    assert inp["scene"]["handlers"]["1"] == []
    assert "defense_buff" not in inp["sources"]
    assert not any("防御之力" in warning for warning in warnings)


# ---------------------------------------------------------------- 7. 排行榜守阵

def test_opponent_of_carries_defense_buff_only_for_paiwei():
    paiwei = {"uid": 7, "name": "甲", "formation": {"ps": []}, "pets": [], "buff_id": 26}
    assert arena.opponent_of(paiwei)["defense_buff"] == 26
    assert arena.opponent_of(dict(paiwei, buff_id=None))["defense_buff"] is None
    classic = {"uid": 8, "name": "乙", "formation": {"ps": []}, "pets": []}
    assert "defense_buff" not in arena.opponent_of(classic)


# ---------------------------------------------------------------- 8. 命令行

def test_parse_defense_buff_format():
    assert app.parse_defense_buff("1:26") == ("1", 26)
    assert app.parse_defense_buff("0:22") == ("0", 22)
    for bad in ("x", "2:26", "1:", "1:x", "1:0", "1:-22"):
        with pytest.raises(app.argparse.ArgumentTypeError, match="--defense-buff"):
            app.parse_defense_buff(bad)


def test_apply_defense_buffs_assembles_scene_and_sources():
    scene = {"handlers": {"0": [], "1": []}}
    src = {"qc_buffs": {26: {"id": 26, "name": "繁花成阵"}}}
    args = types.SimpleNamespace(defense_buff=[("1", 26)])
    records, warnings = app._apply_defense_buffs(args, scene, src)
    assert scene["handlers"]["1"] == ["scene:繁花成阵"]
    assert records == {"1": {"team": 1, "id": 26, "name": "繁花成阵",
                             "handler": "scene:繁花成阵"}}
    assert warnings == []
    inp = {}
    app._record_defense_buffs(inp, records)
    assert inp["sources"]["defense_buff"]["1"]["handler"] == "scene:繁花成阵"
    assert "unmodeled" not in inp["sources"]

    scene = {"handlers": {"0": [], "1": []}}
    args = types.SimpleNamespace(defense_buff=[("0", 25)])
    records, warnings = app._apply_defense_buffs(args, scene, src)
    assert scene["handlers"]["0"] == []
    assert records["0"]["handler"] is None
    assert [w for w in warnings if "防御之力" in w] == [
        "防御之力 25不是本赛季的防御之力，模拟里不生效"]


def test_cli_defense_buff_reaches_scene_and_sources(tmp_path, monkeypatch):
    """`from-code --defense-buff 1:26`：处理器进场景、来源进输入（官方资源与装配打桩，不联网）。"""
    captured = {}

    def fake_from_formation(src, code, roster, lineup, choice, scene=None, **kwargs):
        captured["scene"] = scene
        inp = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
        inp["sources"] = {}
        return inp, []

    monkeypatch.setattr(app, "fetch_all",
                        lambda downloader, keys=None: types.SimpleNamespace(files={}))
    monkeypatch.setattr(app, "load_sources",
                        lambda files, provenance=None: {"qc_buffs": {26: {"id": 26, "name": "繁花成阵"}}})
    monkeypatch.setattr(app, "from_formation", fake_from_formation)
    roster = tmp_path / "roster.json"
    roster.write_text('{"pets": []}', encoding="utf-8")
    enemy = tmp_path / "enemy.json"
    enemy.write_text('{"version": 1, "units": []}', encoding="utf-8")
    out = tmp_path / "in.json"

    assert app.main(["from-code", "--code", "测试阵型", "--enemy", str(enemy), "--roster", str(roster),
                     "--out", str(out), "--cache", str(tmp_path / "临时资源"),
                     "--defense-buff", "1:26"]) == 0
    assert captured["scene"]["handlers"]["1"] == ["scene:繁花成阵"]
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["sources"]["defense_buff"]["1"] == {
        "team": 1, "id": 26, "name": "繁花成阵", "handler": "scene:繁花成阵"}


def test_cli_registers_defense_buff_and_rejects_bad_format(capsys):
    for command in ("from-report", "from-code"):
        with pytest.raises(SystemExit) as result:
            app.main([command, "--help"])
        assert result.value.code == 0
        assert "--defense-buff" in capsys.readouterr().out

    with pytest.raises(SystemExit) as result:
        app.main(["from-code", "--defense-buff", "x"])
    assert result.value.code == 2                                  # 格式错误：解析参数时就报
    assert "--defense-buff" in capsys.readouterr().err