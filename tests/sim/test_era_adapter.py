# -*- coding: utf-8 -*-
"""EraAdapter 版本化边界 + HandlerAPI 阵营资源 + engine 物理瘦身的契约测试（Track C）。

覆盖七块：

1. EraAdapter 基础契约：era_id / schema_version / adapt_unit（无副作用、幂等）/
   adapt_battle_input（版本与 era 校验、normalize_input、可直接喂 Engine）/ validate_input；
2. get_era_adapter：已挂 adapter 返回注册实例；未挂（adapter=None）回退通用 EraAdapter；
3. LingchuAdapter：标准输入与客户端原始字段归约、版本校验、挂在 LINGCHU_ERA 上并能直跑；
4. ExampleNextAdapter：极简 sides/fighters 结构端到端跑通 template_next（星能爆发/领域值获胜/自定义管线）；
5. HandlerAPI 阵营资源正式接口（team_resource / set_team_resource / add_team_resource）与 hasattr 守卫，
   外加 template_next.py 源码「无引擎穿透」的静态断言；
6. battle_sim_main.py eras 子命令（文本 + --json）、run 与 batch 输出透出 era 且向后兼容；
7. engine.py 物理瘦身后 unit_state / combat_math 符号的原位重导出兼容性。

全部使用合成数据，不依赖官方资源；自定义时代包一律在 fixture 里清理，不污染全局注册表。
"""
import copy
import io
import json
import os

import pytest

import battle_sim_main as app
from aoqi_sim import batch
from aoqi_sim import combat_math
from aoqi_sim import engine as engine_mod
from aoqi_sim import unit_state
from aoqi_sim.engine import Engine
from aoqi_sim.era import EraPack, ResourceSpec, list_eras, register_era, unregister_era
from aoqi_sim.era_adapter import (EraAdapter, ExampleNextAdapter, LingchuAdapter, SCHEMA_VERSION,
                                  get_era_adapter)
from aoqi_sim.eras import LINGCHU_ERA
from aoqi_sim.eras import template_next as next_era
from aoqi_sim.handlers import HandlerAPI
from aoqi_sim.model import InputError
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(autouse=True)
def _clean_custom_eras():
    """每个用例结束后卸载非内置时代包，避免注册表在用例之间串味。"""
    yield
    for era_id in list_eras():
        if era_id != "lingchu":
            unregister_era(era_id)


def raw_lingchu_units():
    """客户端口径的原始精灵配置（字段名不是标准 unit dict）。"""
    return [
        {"side": 0, "raceId": 101, "name": "左甲", "hp": 1200, "atk": 700, "def": 200,
         "spd": 150, "pos": 0},
        {"side": 1, "raceId": 102, "name": "右乙", "hp": 900, "atk": 500, "def": 100,
         "spd": 100, "pos": 0},
    ]


def lingchu_raw_input(**scene):
    sc = {"seed": 3, "max_rounds": 2, "rules": {"restraint": "off"}}
    sc.update(scene)
    return {"scene": sc, "units": raw_lingchu_units()}


def example_next_raw():
    """example_next 的极简 sides 结构：只有 id / race / name / hp / atk / def / pos。"""
    return {"max_rounds": 10, "sides": [
        [{"id": 1, "race": next_era.EXAMPLE_HANDLER_RACE_ID, "name": "星织者", "hp": 90000,
          "atk": 1200, "def": 200, "pos": 0, "handlers": ["handler:%d" % next_era.EXAMPLE_HANDLER_RACE_ID]},
         {"id": 2, "race": 9000, "name": "星卫", "hp": 90000, "atk": 800, "def": 200, "pos": 1}],
        [{"id": 3, "race": 9002, "name": "暗星卫", "hp": 70000, "atk": 900, "def": 200, "pos": 0},
         {"id": 4, "race": 9002, "name": "暗星卫", "hp": 70000, "atk": 900, "def": 200, "pos": 1}],
    ]}


# ------------------------------------------------------------ 1. 基础契约

def test_adapter_identity_defaults_to_default_era():
    adapter = EraAdapter()
    assert adapter.era_id == "lingchu"
    assert adapter.schema_version == SCHEMA_VERSION == 1
    explicit = EraAdapter(era_id="t_custom_era")
    assert explicit.era_id == "t_custom_era"
    with pytest.raises(InputError):
        EraAdapter(era_id="   ")


def test_adapt_unit_is_idempotent_and_does_not_mutate_input():
    adapter = EraAdapter("lingchu")
    raw = make_unit(0, 1, 0)
    before = copy.deepcopy(raw)
    first = adapter.adapt_unit(raw)
    second = adapter.adapt_unit(first)
    assert raw == before                      # 入参一个字节都没动
    assert first == second                    # 幂等
    assert first is not raw and first["panel"] is not raw["panel"]
    for key in ("relation", "plugins", "tags", "initial", "skill_book", "psychic", "handlers"):
        assert key in first, key


def test_adapt_unit_reduces_client_style_fields():
    adapter = EraAdapter("lingchu")
    raw = {"team": 1, "id": 7, "name": "外部精灵", "hp": 1000, "atk": 600, "def": 120,
           "spd": 90, "pos": 4}
    before = copy.deepcopy(raw)
    unit = adapter.adapt_unit(raw)
    assert raw == before
    assert unit["uid"] == "1:7" and unit["team"] == 1 and unit["fighter_id"] == 7
    assert unit["race_id"] == 7 and unit["name"] == "外部精灵" and unit["slot"] == 4
    assert unit["panel"]["生命"] == 1000 and unit["panel"]["超物攻"] == 600
    assert unit["panel"]["超魔攻"] == 300      # 双攻不等，引擎才判得出物理伤害
    assert unit["panel"]["超魔防"] == 120      # 魔防缺失按物防镜像
    assert unit["skills"]["normal"]["id"] == 100007


def test_adapt_unit_rejects_non_mapping():
    adapter = EraAdapter("lingchu")
    for bad in (None, [], "单位", 3):
        with pytest.raises(InputError):
            adapter.adapt_unit(bad)


def test_adapt_battle_input_fills_era_and_runs():
    adapter = EraAdapter("lingchu")
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], rules={"restraint": "off"})
    context = {}
    adapted = adapter.adapt_battle_input(data, context=context)
    assert adapted["era"] == "lingchu"
    assert "era" not in data                  # 不原地改入参
    assert adapted["sources"]["era_adapter"]["adapter"] == "EraAdapter"
    assert context["era"] == "lingchu" and context["warnings"] == []
    result = Engine(adapted, {}).run()
    assert result["winner"] in (0, 1)


def test_adapt_battle_input_rejects_non_dict():
    with pytest.raises(InputError):
        EraAdapter("lingchu").adapt_battle_input([make_unit(0, 1, 0)])


def test_adapt_battle_input_rejects_conflicting_era():
    adapter = EraAdapter("lingchu")
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    data["era"] = "example_next"
    with pytest.raises(InputError):
        adapter.adapt_battle_input(data)
    with pytest.raises(InputError):
        adapter.validate_input(dict(make_input([make_unit(0, 1, 0)]), era="example_next"))


def test_adapt_battle_input_schema_version_rules():
    adapter = EraAdapter("lingchu")

    def build(version):
        data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
        if version is not None:
            data["era_schema_version"] = version
        return data

    ok = adapter.adapt_battle_input(build(SCHEMA_VERSION))
    assert ok["era_schema_version"] == SCHEMA_VERSION
    # 旧版本：兼容 + 告警
    context = {}
    old = adapter.adapt_battle_input(build(0), context=context)
    assert old["era_schema_version"] == 0
    assert any("低于适配器" in item for item in context["warnings"])
    # 超前 / 非法版本：硬错误
    for bad in (SCHEMA_VERSION + 1, "1", True, 1.5):
        with pytest.raises(InputError):
            adapter.adapt_battle_input(build(bad))
    # 两个版本键同时出现且不一致：硬错误
    data = build(SCHEMA_VERSION)
    data["schema_version"] = 0
    with pytest.raises(InputError):
        adapter.adapt_battle_input(data)


def test_validate_input_hard_errors_and_warnings():
    adapter = EraAdapter("lingchu")
    good = adapter.adapt_battle_input(
        make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], rules={"restraint": "off"}))
    assert adapter.validate_input(good) == []
    # 硬错误：结构、era、版本、阵营、必填字段
    for bad in (None, [], {"units": []}, {"era": 3, "units": good["units"]},
                # 只有阵营 0：缺阵营 1
                {"era": "lingchu", "units": [copy.deepcopy(good["units"][0])]},
                {"era": "lingchu", "units": [{"uid": "0:1"}]}):
        with pytest.raises(InputError):
            adapter.validate_input(bad)
    # 告警：缺 era、未知顶层键、未知单位字段、无面板
    noisy = copy.deepcopy(good)
    noisy.pop("era", None)
    noisy["未知顶层"] = 1
    noisy["units"][0]["未知字段"] = "x"
    noisy["units"][0]["panel"] = None
    warnings = adapter.validate_input(noisy)
    text = "；".join(warnings)
    assert "未声明 era" in text and "未知顶层" in text
    assert "未登记字段" in text and "没有面板" in text


# ------------------------------------------------------- 2. get_era_adapter

def test_get_era_adapter_returns_mounted_instance():
    adapter = get_era_adapter("lingchu")
    assert isinstance(adapter, LingchuAdapter)
    assert adapter is LINGCHU_ERA.adapter
    assert get_era_adapter() is adapter            # 缺省取 default_era_id()
    assert get_era_adapter("  lingchu  ") is adapter


def test_get_era_adapter_falls_back_when_pack_has_no_adapter():
    pack = register_era(EraPack(id="t_no_adapter", name="未挂适配器"))
    assert pack.adapter is None
    adapter = get_era_adapter("t_no_adapter")
    assert type(adapter) is EraAdapter and adapter.era_id == "t_no_adapter"
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    adapted = adapter.adapt_battle_input(make_input(units, rules={"restraint": "off"}))
    assert adapted["era"] == "t_no_adapter"
    assert Engine(adapted, {}).run()["winner"] in (0, 1)


def test_get_era_adapter_prefers_mounted_object_over_fallback():
    sentinel = object()
    register_era(EraPack(id="t_custom_adapter", name="自定义", adapter=sentinel))
    assert get_era_adapter("t_custom_adapter") is sentinel
    with pytest.raises(KeyError):
        get_era_adapter("t_no_such_era")


# --------------------------------------------------------- 3. LingchuAdapter

def test_lingchu_adapter_originally_reduces_client_input_and_runs():
    adapter = get_era_adapter("lingchu")
    raw = lingchu_raw_input()
    before = copy.deepcopy(raw)
    context = {}
    adapted = adapter.adapt_battle_input(raw, context=context)
    assert raw == before
    assert adapted["era"] == "lingchu"
    assert [unit["uid"] for unit in adapted["units"]] == ["0:101", "1:102"]
    assert adapted["units"][0]["panel"]["生命"] == 1200
    assert adapted["sources"]["era_adapter"]["adapter"] == "LingchuAdapter"
    result = Engine(adapted, {}).run()
    assert result["winner"] in (0, 1)
    assert [event for event in result["log"] if event.get("type") == "伤害"]


def test_lingchu_adapter_passes_standard_input_through():
    adapter = LingchuAdapter()
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], rules={"restraint": "off"})
    context = {}
    adapted = adapter.adapt_battle_input(data, context=context)
    assert context["warnings"] == []
    assert adapted["units"][0]["uid"] == data["units"][0]["uid"]
    # 技能号与倍率不变（normalize_input 会补 count/clauses 两个缺省字段，不算改动）
    for kind in ("normal", "ultimate"):
        assert adapted["units"][0]["skills"][kind]["id"] == data["units"][0]["skills"][kind]["id"]
        assert (adapted["units"][0]["skills"][kind]["multiplier"]
                == data["units"][0]["skills"][kind]["multiplier"])


def test_lingchu_adapter_mounted_on_lingchu_era():
    assert isinstance(LINGCHU_ERA.adapter, LingchuAdapter)
    assert LINGCHU_ERA.adapter.era_id == LINGCHU_ERA.id == "lingchu"


def test_lingchu_adapter_warns_about_lineup_structure():
    adapter = LingchuAdapter()
    units = [make_unit(0, fid, slot) for fid, slot in enumerate(range(7))]
    units += [make_unit(1, 1, 0)]
    adapted = adapter.adapt_battle_input(make_input(units, rules={"restraint": "off"}))
    warnings = adapter.validate_input(adapted)
    assert any("超过灵初上阵规则 6+1" in item for item in warnings)


def test_lingchu_adapter_keeps_base_race_and_rejects_bad_version():
    adapter = LingchuAdapter()
    unit = adapter.adapt_unit({"side": 0, "raceId": 700, "groupRaceId": 699, "hp": 100,
                               "atk": 10, "def": 1, "pos": 0})
    assert unit["race_id"] == 700 and unit["base_race_id"] == 699
    data = lingchu_raw_input()
    data["era_schema_version"] = SCHEMA_VERSION + 1
    with pytest.raises(InputError):
        adapter.adapt_battle_input(data)


# ---------------------------------------------------- 4. ExampleNextAdapter

def test_example_next_adapter_builds_valid_battle_input():
    next_era.build_example_next_era(register=True)
    adapter = get_era_adapter(next_era.EXAMPLE_NEXT_ERA_ID)
    assert isinstance(adapter, ExampleNextAdapter)
    assert adapter.era_id == next_era.EXAMPLE_NEXT_ERA_ID
    context = {}
    adapted = adapter.adapt_battle_input(example_next_raw(), context=context)
    assert context["warnings"] == []
    assert adapted["era"] == next_era.EXAMPLE_NEXT_ERA_ID
    assert len(adapted["units"]) == 4
    assert adapted["scene"]["restraint"]["coeffs"]["21"]["21"] == 1.0
    star = adapted["units"][0]
    assert star["handlers"] == ["handler:%d" % next_era.EXAMPLE_HANDLER_RACE_ID]
    assert star["element"] == "21"


def test_example_next_adapter_runs_full_battle_and_hits_era_mechanics():
    next_era.build_example_next_era(register=True)
    adapter = get_era_adapter(next_era.EXAMPLE_NEXT_ERA_ID)
    adapted = adapter.adapt_battle_input(example_next_raw())
    engine = Engine(adapted, {}, handlers=next_era.build_example_next_handlers(), scene_handlers={})
    result = engine.run()
    log = result["log"]
    assert result["winner"] == 0 and result["reason"] == "domain_dominance"
    assert not result["unsupported"]
    # 星能资源播种 + 爆发消耗
    assert any(event.get("type") == "时代资源" and event.get("resource") == next_era.STAR_ENERGY
               and event.get("init") for event in log)
    assert any(event.get("type") == "星能爆发" for event in log)
    # 阵营资源累积到 10 触发提早获胜
    assert any(event.get("type") == "时代资源" and event.get("scope") == "team"
               and event.get("resource") == next_era.DOMAIN_VALUE
               and event.get("after") == next_era.DOMAIN_MAX for event in log)
    # 处理器（HandlerAPI 公开接口）联动
    assert any(event.get("type") == "时代资源" and event.get("source") == "星织者" for event in log)
    # 自定义伤害管线（并行轨道存在时）
    damage_events = [event for event in log if event.get("type") == "伤害"]
    assert damage_events
    if next_era.build_percent_armor_pipeline() is not None:
        assert all(any("百分比护甲减伤" in str(note) for note in (event.get("notes") or []))
                   for event in damage_events)


def test_example_next_adapter_accepts_flat_fighters_and_units():
    adapter = ExampleNextAdapter()
    flat = {"fighters": [
        {"side": 0, "id": 1, "name": "甲", "hp": 1000, "atk": 100, "def": 10, "pos": 0},
        {"side": 1, "id": 2, "name": "乙", "hp": 1000, "atk": 100, "def": 10, "pos": 0}]}
    adapted = adapter.adapt_battle_input(flat)
    assert [unit["team"] for unit in adapted["units"]] == [0, 1]
    # 标准 units 也照收
    standard = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], rules={"restraint": "off"})
    assert adapter.adapt_battle_input(standard)["era"] == next_era.EXAMPLE_NEXT_ERA_ID


def test_example_next_adapter_rejects_bad_shapes_and_duplicates():
    adapter = ExampleNextAdapter()
    for bad in ({"sides": []}, {"sides": [[], []]}, {"fighters": []}):
        with pytest.raises(InputError):
            adapter.adapt_battle_input(bad)
    # 同阵营同 id → uid 重复：报中文提示而不是让 normalize_input 抛泛化信息
    same_team = {"sides": [[{"id": 1, "hp": 100, "atk": 10, "pos": 0},
                            {"id": 1, "hp": 100, "atk": 10, "pos": 1}],
                           [{"id": 2, "hp": 100, "atk": 10, "pos": 0}]]}
    with pytest.raises(InputError) as info:
        adapter.adapt_battle_input(same_team)
    assert "重复" in str(info.value)


def test_example_next_adapter_scene_resources_and_meta():
    next_era.build_example_next_era(register=True)
    adapter = ExampleNextAdapter()
    raw = example_next_raw()
    raw["resources"] = {"0": {"领域值": 3}, "1": {"领域值": {"value": 1, "max": 10}}}
    raw["meta"] = {"来源": "前端试用页"}
    adapted = adapter.adapt_battle_input(raw)
    assert adapted["scene"]["resources"]["0"]["领域值"]["value"] == 3
    assert adapted["scene"]["resources"]["1"]["领域值"]["max"] == 10
    assert adapted["sources"]["example_next"]["meta"] == {"来源": "前端试用页"}
    with pytest.raises(InputError):
        adapter.adapt_battle_input(dict(example_next_raw(), resources={"2": {}}))


# ------------------------------------------- 5. HandlerAPI 阵营资源 + 静态锁

def test_handler_api_team_resource_public_methods():
    register_era(EraPack(id="t_api_team", name="阵营资源",
                         resource_specs=(ResourceSpec("领域值", scope="team", initial=0.0,
                                                      max_value=10.0),)))
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    data["era"] = "t_api_team"
    engine = Engine(data, {})
    engine.begin()
    api = HandlerAPI(engine, "0:1")
    assert api.team_resource(0, "领域值") == 0.0
    assert api.team_resource(0, "不存在", -1.0) == -1.0
    assert api.add_team_resource(0, "领域值", 4.0, reason="测试") == 4.0
    assert api.team_resource(0, "领域值") == 4.0
    assert api.set_team_resource(0, "领域值", 99.0, reason="测试") == 10.0
    assert api.team_resource(0, "领域值") == 10.0
    assert api.add_team_resource(1, "领域值", 2.0) == 2.0      # reason 省略也走同一条路
    events = [event for event in engine.log if event.get("type") == "时代资源"
              and event.get("scope") == "team"]
    assert [event for event in events if event.get("source") == "测试"]


def test_handler_api_team_resource_guard_without_engine_methods():
    """老引擎只实现单位级接口：阵营级三个方法必须安全回退，不抛 AttributeError。"""
    api = HandlerAPI.__new__(HandlerAPI)
    api._engine = object()
    api.owner_uid, api.team, api.callbacks = "0:1", 0, {}
    assert api.team_resource(0, "领域值", 7.0) == 7.0
    assert api.set_team_resource(0, "领域值", 3.0) is None
    assert api.add_team_resource(0, "领域值", 1.0) is None
    # 单位级接口同样有守卫（并行开发期间的兼容垫片）
    assert api.unit_resource("0:1", "星能", 5.0) == 5.0
    assert api.set_unit_resource("0:1", "星能", 1.0) is None
    assert api.add_unit_resource("0:1", "星能", 1.0) is None


def test_template_next_has_no_engine_passthrough():
    path = os.path.join(ROOT, "aoqi_sim", "eras", "template_next.py")
    with io.open(path, encoding="utf-8") as handle:
        source = handle.read()
    assert "._engine" not in source, "template_next.py 不允许再穿透到引擎实例"
    assert "api.add_team_resource(" in source
    assert "api.unit_resource(" in source
    assert "api.add_unit_resource(" in source


# ----------------------------------------- 6. CLI eras / run / batch 的 era

def test_eras_subcommand_text_and_json(capsys):
    assert app.main(["eras"]) == 0
    text = capsys.readouterr().out
    assert "时代包：" in text and "lingchu" in text
    assert "子系统：" in text and "伤害管线：" in text and "适配器：" in text

    assert app.main(["eras", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert isinstance(rows, list) and rows
    row = rows[0]
    assert set(row) >= {"id", "name", "subsystems", "damage_pipeline", "adapter"}
    assert row["id"] == "lingchu" and row["name"] == "灵初时代"
    assert row["subsystems"] == ["lingchu_carry", "lingchu_psychic", "lingchu_miracle"]
    assert row["damage_pipeline"] is None
    assert row["adapter"]["class"] == "LingchuAdapter"
    assert row["adapter"]["schema_version"] == SCHEMA_VERSION
    assert row["adapter"]["mounted"] is True


def test_eras_subcommand_reports_custom_pipeline(tmp_path, capsys):
    pack = next_era.build_example_next_era(register=True)
    assert app.main(["eras", "--json"]) == 0
    rows = {row["id"]: row for row in json.loads(capsys.readouterr().out)}
    assert next_era.EXAMPLE_NEXT_ERA_ID in rows
    row = rows[next_era.EXAMPLE_NEXT_ERA_ID]
    assert row["adapter"]["class"] == "ExampleNextAdapter"
    assert row["subsystems"] and row["subsystems"][0] == "star_domain"
    if pack.damage_pipeline is not None:
        assert row["damage_pipeline"]["stage_count"] >= 1
        assert row["damage_pipeline"]["stages"] == ["percent_armor"]


def test_run_output_exposes_era_without_breaking_fields(tmp_path):
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    inp = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], rules={"restraint": "off"})
    inp_path = tmp_path / "in.json"
    inp_path.write_text(json.dumps(inp), encoding="utf-8")
    out = tmp_path / "out"
    assert app.main(["run", "--input", str(inp_path), "--plugins", str(plugins),
                     "--out", str(out)]) == 0
    result = json.loads((out / "sim-result.json").read_text(encoding="utf-8"))
    assert result["era"] == "lingchu"
    for key in ("winner", "reason", "rounds", "log", "unsupported", "warnings", "final",
                "rules", "rule_status"):
        assert key in result, key


def test_batch_summary_exposes_era():
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], rules={"restraint": "off"})
    summary = batch.run_batch(data, {}, 2, 7)["summary"]
    assert summary["era"] == "lingchu"
    for key in ("wins", "avg_rounds", "avg_alive", "failed", "unsupported_total",
                "unsupported_by_unit", "speed"):
        assert key in summary, key
    register_era(EraPack(id="t_batch_era", name="批量时代"))
    custom = dict(data, era="t_batch_era")
    summary = batch.run_batch(custom, {}, 1, 0)["summary"]
    assert summary["era"] == "t_batch_era"


# ------------------------------------- 7. engine 物理瘦身的重导出兼容性

def test_engine_reexports_unit_state_and_combat_math():
    assert engine_mod.UnitState is unit_state.UnitState
    assert engine_mod.whiteboard_floor_damage is combat_math.whiteboard_floor_damage
    assert engine_mod.WHITEBOARD_FLOOR_BASE == combat_math.WHITEBOARD_FLOOR_BASE == 3600
    assert engine_mod.WHITEBOARD_FLOOR_PERCENT == combat_math.WHITEBOARD_FLOOR_PERCENT == 5
    assert engine_mod._f32 is combat_math._f32
    assert engine_mod._int_or_none is combat_math._int_or_none


def test_engine_thin_wrappers_delegate_to_combat_math():
    engine = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)],
                               rules={"restraint": "off"}), {})
    unit = engine.units["0:1"]
    unit.panel["破击率"] = 1.94
    expected = combat_math.break_extra(1.94, 0.0, 4.0, engine.rules["break_rounding"])
    assert engine._break_extra(unit, 4.0) == expected
    assert engine._apply_ops([3, 1], [lambda x: x + 1]) == [2, 4]
    assert engine._apply_ops([None, 1], []) is None
    zones = engine._source_zone_components(unit, engine.units["1:2"])
    assert zones == ({}, {}, 1.0)               # 默认 source_zones="mul" 且无乘区修正
    assert callable(engine._damage_components) and callable(engine._predict_with_conditions)


def test_engine_static_lock_symbols_stay_in_place():
    """l0 防漂移锁依赖的符号必须仍在 engine.py 原位（不能随瘦身一起搬走）。"""
    assert engine_mod.CONSUMED_STATUS_NAMES
    doc = Engine.consume_status.__doc__ or ""
    assert "CONSUMED_STATUS_NAMES" in doc and "瞬杀" in doc
    path = os.path.join(ROOT, "aoqi_sim", "engine.py")
    with io.open(path, encoding="utf-8") as handle:
        source = handle.read()
    assert "CONSUMED_STATUS_NAMES = (" in source
    assert source.count("consume_status(") >= 9


def test_adapt_relation_missing_owner_records_warning():
    adapter = EraAdapter(era_id="lingchu")
    ctx = {"warnings": []}
    unit = adapter.adapt_unit(
        {"team": 0, "fighter_id": 11, "race_id": 9001, "slot": 0, "relation": "契约"},
        context=ctx,
    )
    assert unit["relation"] is None
    assert any("缺少 owner" in msg for msg in ctx["warnings"])
