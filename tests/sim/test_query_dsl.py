"""组合式目标查询 DSL（`aoqi_sim/query.py`）+ plugins/HandlerAPI 接入的单元测试。

覆盖：全字段正交组合、7 种 scope × 3 种 anchor、6 种 exclude、14 种 sort（含并列确定性打破）、
prefer 优先补位（足够/部分/零命中/无 limit）、`engine.judge.rng` 确定性无放回抽样、
validate_query 硬校验、plugins 的 dict target 加载与运行时集成（并回归字符串选择器）、
HandlerAPI.query 与 era/unit_resource/set_unit_resource/add_unit_resource 安全透传。
"""
import random

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI
from aoqi_sim.plugins import PluginError, is_registered_selector, load_plugin, select
from aoqi_sim.query import query_units, validate_query
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

# 九宫格：slot = 纵深 * 3 + 横排（横排 = slot % 3，纵深 = slot // 3）
# 0:1 是默认 owner（队 0 / 0 号格）；1:10 先按存活、事后手工设为阵亡。
# 关联单位：0:3 契约、0:4 神使（与 0:2 同格）、0:5 异灵、0:6 天觉契约。
UNITS = [
    make_unit(0, 1, 0, hp=1000, job=22, element="23", tags=["灵初"],
              race_id=7001, base_race_id=7001, power_max=100),
    make_unit(0, 2, 1, hp=4000, job=24, element="21", tags=["灵初", "正面"],
              race_id=7002, base_race_id=7002, power_max=300),
    make_unit(0, 3, 5, hp=2000, job=21, element="27", race_id=7003, base_race_id=7003,
              power_max=200, relation={"kind": "契约", "owner": "0:1"}),
    make_unit(0, 4, 1, hp=3000, job=23, element="22", race_id=7004, base_race_id=7004,
              power_max=250, relation={"kind": "神使", "owner": "0:2"}),
    make_unit(0, 5, 0, hp=500, job=None, element="27", race_id=7005, base_race_id=7005,
              power_max=10, relation={"kind": "异灵", "owner": "0:1"}),
    make_unit(0, 6, 4, hp=5000, job="39-33", element="22", race_id=7006, base_race_id=7006,
              power_max=400, relation={"kind": "天觉契约", "owner": "0:2"}),
    make_unit(1, 7, 0, hp=800, job=22, element="23", race_id=7001, base_race_id=6001,
              power_max=150),
    make_unit(1, 8, 2, hp=6000, job=24, element="21", race_id=7002, base_race_id=7002,
              power_max=350),
    make_unit(1, 9, 4, hp=1200, job=21, element="27", race_id=7005, base_race_id=7005,
              power_max=50),
    make_unit(1, 10, 8, hp=900, job=32, element="21", race_id=7006, base_race_id=7006,
              power_max=60),
]

# 当前生命 / 气势（排序用的活值；max_hp 仍取面板生命）
LIVE = {
    "0:1": (100, 5), "0:2": (2000, 3), "0:3": (500, 9), "0:4": (1500, 1),
    "0:5": (400, 7), "0:6": (1250, 2), "1:7": (400, 5), "1:8": (3000, 3),
    "1:9": (1200, 9),
}

ALL = ["0:1", "0:5", "0:2", "0:4", "0:6", "0:3", "1:7", "1:8", "1:9"]
OWN = ALL[:6]
ENEMY = ALL[6:]


def build_engine(seed=0, begin=True, plugins=None, library=None):
    scene = {"plugins": plugins or {"0": [], "1": []}}
    engine = Engine(make_input(UNITS, seed=seed, **scene), library or {},
                    handlers={}, scene_handlers={})
    engine.halt_on_end = False
    # 先写活值与阵亡状态、再 begin：开战插件（如查询选人）看到的就是这份数据
    for uid, (hp, vigour) in LIVE.items():
        engine.units[uid].hp = hp
        engine.units[uid].vigour = vigour
    engine.units["1:10"].hp = 0
    engine.units["1:10"].alive = False
    engine.add_status("0:2", Status("灼烧", "测试"), "测试")
    engine.add_status("1:8", Status("灼烧", "测试"), "测试")
    engine.add_status("0:6", Status("冰冻", "测试"), "测试")
    if begin:
        engine.begin()
    return engine


def q(engine, spec, **kwargs):
    return query_units(engine, "0:1", 0, spec, **kwargs)


# ---------------------------------------------------------------- 基础组合


def test_default_query_is_deterministic_default_order():
    engine = build_engine()
    assert q(engine, {}) == ALL
    assert q(engine, {"side": "own"}) == OWN
    assert q(engine, {"side": "enemy"}) == ENEMY
    assert q(engine, {"side": "both"}) == ALL
    # 未指定 sort 也按 (team, slot, uid) 确定性排序
    assert q(engine, {"side": "both"}) == sorted(ALL, key=lambda uid: (
        engine.units[uid].team, engine.units[uid].slot, uid))


def test_alive_filter():
    engine = build_engine()
    assert q(engine, {"alive": True}) == ALL
    assert q(engine, {"alive": False}) == ["1:10"]
    assert q(engine, {"alive": None}) == ALL + ["1:10"]
    assert q(engine, {"side": "enemy", "alive": False}) == ["1:10"]
    assert q(engine, {"side": "own", "alive": False}) == []


SCOPE_CASES = [
    ("all", ["0:1", "0:5", "0:2", "0:4", "0:6", "0:3", "1:7", "1:8", "1:9"]),
    ("same_row", ["0:1", "0:5", "1:7"]),
    ("same_col", ["0:1", "0:5", "0:2", "0:4", "1:7", "1:8"]),
    ("front_row", ["0:1", "0:5", "0:2", "0:4", "1:7", "1:8"]),
    ("back_row", []),
    ("adjacent_ortho", ["0:2", "0:4"]),
    ("same_slot", ["0:1", "0:5", "1:7"]),
]


@pytest.mark.parametrize("scope,expected", SCOPE_CASES, ids=[case[0] for case in SCOPE_CASES])
def test_scope_with_self_anchor(scope, expected):
    engine = build_engine()
    assert q(engine, {"scope": scope}) == expected


def test_back_row_includes_dead_when_alive_none():
    engine = build_engine()
    assert q(engine, {"scope": "back_row", "alive": None}) == ["1:10"]
    assert q(engine, {"scope": "back_row", "alive": False}) == ["1:10"]


def test_anchor_actor_and_target():
    engine = build_engine()
    actor = {"actor": engine.units["1:9"]}          # 1:9 = 4 号格（横排 1 / 纵深 1）
    assert q(engine, {"scope": "same_row", "anchor": "actor"}, event=actor) == [
        "0:2", "0:4", "0:6", "1:9"]
    assert q(engine, {"scope": "same_col", "anchor": "actor"}, event=actor) == [
        "0:6", "0:3", "1:9"]
    assert q(engine, {"scope": "adjacent_ortho", "anchor": "actor"}, event=actor) == [
        "0:2", "0:4", "0:3"]
    target = {"target": "1:8"}                      # 1:8 = 2 号格（横排 2 / 纵深 0），也接受 uid 字符串
    assert q(engine, {"scope": "same_row", "anchor": "target"}, event=target) == [
        "0:3", "1:8"]
    assert q(engine, {"scope": "adjacent_ortho", "anchor": "target"}, event=target) == [
        "0:2", "0:4", "0:3"]


def test_anchor_missing_returns_empty():
    engine = build_engine()
    assert q(engine, {"scope": "same_row", "anchor": "actor"}) == []
    assert q(engine, {"scope": "same_col", "anchor": "target"}, event={}) == []
    assert q(engine, {"scope": "same_row", "anchor": "actor"},
             event={"actor": "9:9"}) == []
    # scope 不需要锚点时不受影响
    assert q(engine, {"scope": "all", "anchor": "actor"}) == ALL
    assert q(engine, {"scope": "front_row", "anchor": "target"}) == SCOPE_CASES[3][1]


def test_exclude_variants():
    engine = build_engine()
    assert q(engine, {"exclude": ["self"]}) == ALL[1:]
    assert q(engine, {"exclude": ["alien"]}) == [uid for uid in ALL if uid != "0:5"]
    assert q(engine, {"exclude": ["envoy"]}) == [uid for uid in ALL if uid != "0:4"]
    assert q(engine, {"exclude": ["summon"]}) == [
        uid for uid in ALL if uid not in ("0:3", "0:6")]
    assert q(engine, {"exclude": ["self", "alien", "envoy", "summon"]}) == [
        "0:2", "1:7", "1:8", "1:9"]
    event = {"actor": engine.units["1:7"], "target": "0:2"}
    assert q(engine, {"exclude": ["actor"]}, event=event) == [
        uid for uid in ALL if uid != "1:7"]
    assert q(engine, {"exclude": ["target"]}, event=event) == [
        uid for uid in ALL if uid != "0:2"]


def test_filter_fields():
    engine = build_engine()
    assert q(engine, {"jobs": "神攻"}) == ["0:1", "1:7"]
    assert q(engine, {"jobs": [22, "神盾"]}) == ["0:1", "0:2", "1:7", "1:8"]
    assert q(engine, {"jobs": "神平衡"}) == ["0:4", "0:6"]
    assert q(engine, {"jobs": "23"}) == ["0:4"]          # 职业编号也可作字符串
    assert q(engine, {"jobs": 33}) == ["0:6"]            # 复合职业 39-33 含 33
    assert q(engine, {"elements": "23"}) == ["0:1", "1:7"]
    assert q(engine, {"elements": [21, 27]}) == ["0:5", "0:2", "0:3", "1:8", "1:9"]
    assert q(engine, {"tags": "灵初"}) == ["0:1", "0:2"]
    assert q(engine, {"tags": ["正面"]}) == ["0:2"]
    assert q(engine, {"has_status": "灼烧"}) == ["0:2", "1:8"]
    assert q(engine, {"has_status": ["灼烧", "冰冻"]}) == ["0:2", "0:6", "1:8"]
    assert q(engine, {"without_status": "灼烧"}) == [
        "0:1", "0:5", "0:4", "0:6", "0:3", "1:7", "1:9"]
    assert q(engine, {"race_ids": [7001]}) == ["0:1", "1:7"]
    assert q(engine, {"race_ids": [7002, 7005]}) == ["0:5", "0:2", "1:8", "1:9"]
    assert q(engine, {"base_race_ids": [6001]}) == ["1:7"]      # 皮肤归本体
    assert q(engine, {"base_race_ids": [7001]}) == ["0:1"]
    assert q(engine, {"base_race_ids": [7002]}) == ["0:2", "1:8"]


SORT_CASES = [
    ("slot_asc", ["0:1", "0:5", "1:7", "0:2", "0:4", "1:8", "0:6", "1:9", "0:3"]),
    ("slot_desc", ["0:3", "0:6", "1:9", "1:8", "0:2", "0:4", "0:1", "0:5", "1:7"]),
    # 纵深相同的并列按 (team, slot, uid) 打破：队 0 的 0:2/0:4 仍在 1:7 之前
    ("depth_asc", ["0:1", "0:5", "0:2", "0:4", "1:7", "1:8", "0:6", "0:3", "1:9"]),
    ("depth_desc", ["0:6", "0:3", "1:9", "0:1", "0:5", "0:2", "0:4", "1:7", "1:8"]),
    ("hp_asc", ["0:1", "0:5", "1:7", "0:3", "1:9", "0:6", "0:4", "0:2", "1:8"]),
    ("hp_desc", ["1:8", "0:2", "0:4", "0:6", "1:9", "0:3", "0:5", "1:7", "0:1"]),
    ("hp_ratio_asc", ["0:1", "0:6", "0:3", "0:2", "0:4", "1:7", "1:8", "0:5", "1:9"]),
    ("hp_ratio_desc", ["1:9", "0:5", "0:2", "0:4", "1:7", "1:8", "0:6", "0:3", "0:1"]),
    ("max_hp_asc", ["0:5", "1:7", "0:1", "1:9", "0:3", "0:4", "0:2", "0:6", "1:8"]),
    ("max_hp_desc", ["1:8", "0:6", "0:2", "0:4", "0:3", "1:9", "0:1", "1:7", "0:5"]),
    ("vigour_asc", ["0:4", "0:6", "0:2", "1:8", "0:1", "1:7", "0:5", "0:3", "1:9"]),
    ("vigour_desc", ["0:3", "1:9", "0:5", "0:1", "1:7", "0:2", "1:8", "0:6", "0:4"]),
    ("power_max_asc", ["0:5", "1:9", "0:1", "1:7", "0:3", "0:4", "0:2", "1:8", "0:6"]),
    ("power_max_desc", ["0:6", "1:8", "0:2", "0:4", "0:3", "1:7", "0:1", "1:9", "0:5"]),
]


@pytest.mark.parametrize("sort,expected", SORT_CASES, ids=[case[0] for case in SORT_CASES])
def test_sort_variants(sort, expected):
    engine = build_engine()
    assert q(engine, {"sort": sort}) == expected


def test_sort_ties_break_by_team_slot_uid():
    engine = build_engine()
    # hp 并列 400：0:5（队 0 / 0 号格）在 1:7（队 1 / 0 号格）之前
    assert q(engine, {"sort": "hp_asc", "tags": ["灵初"]}) == ["0:1", "0:2"]
    ties = q(engine, {"sort": "hp_asc", "side": "both"})
    assert ties.index("0:5") < ties.index("1:7")
    # 气势并列 9：0:3（队 0 / 5 号格）在 1:9（队 1 / 4 号格）之前（先比 team）
    vigour = q(engine, {"sort": "vigour_desc"})
    assert vigour.index("0:3") < vigour.index("1:9")


def test_orthogonal_combination():
    engine = build_engine()
    assert q(engine, {"side": "enemy", "scope": "front_row",
                      "jobs": ["神盾", "神攻"], "sort": "hp_desc", "limit": 1}) == ["1:8"]
    assert q(engine, {"side": "own", "scope": "front_row", "exclude": ["alien", "summon"],
                      "tags": "灵初", "sort": "power_max_desc"}) == ["0:2", "0:1"]


def test_limit_edges():
    engine = build_engine()
    assert q(engine, {"limit": 0}) == []
    assert q(engine, {"limit": 1}) == ["0:1"]
    assert q(engine, {"limit": None}) == ALL
    assert q(engine, {"limit": 99}) == ALL


# ---------------------------------------------------------------- prefer


def test_prefer_preferred_first_then_fill():
    engine = build_engine()
    base = {"side": "enemy", "sort": "hp_asc"}
    assert q(engine, dict(base, limit=2)) == ["1:7", "1:9"]
    # 优先命中 1 位 → 先放它，再从剩余按主查询 sort 补 1 位
    assert q(engine, dict(base, limit=2, prefer={"jobs": ["神盾"]})) == ["1:8", "1:7"]
    assert q(engine, dict(base, limit=3, prefer={"jobs": ["神盾"]})) == ["1:8", "1:7", "1:9"]
    # 无 limit：优先命中的排在前面、剩余紧随其后
    assert q(engine, dict(base, prefer={"jobs": ["神盾"]})) == ["1:8", "1:7", "1:9"]
    # 优先命中已够 limit：只出优先组
    assert q(engine, dict(base, limit=1, prefer={"jobs": ["神盾"]})) == ["1:8"]
    # 零命中：退回主查询（与不带 prefer 相同）
    assert q(engine, dict(base, limit=2, prefer={"tags": ["不存在"]})) == ["1:7", "1:9"]


def test_prefer_with_random_keeps_preferred_group_first():
    engine = build_engine()
    result = q(engine, {"side": "enemy", "random": True, "limit": 2,
                        "prefer": {"jobs": ["神盾"]}})
    assert len(result) == 2 and len(set(result)) == 2
    assert result[0] == "1:8"
    assert set(result) <= set(ENEMY)

    engine = build_engine()
    result = q(engine, {"side": "enemy", "random": True,
                        "prefer": {"jobs": ["神盾"]}})
    assert len(result) == 3 and result[0] == "1:8"
    assert set(result) == set(ENEMY)


# ---------------------------------------------------------------- random


def test_random_uses_engine_rng_without_replacement():
    # 不调用 begin()：Engine.__init__ 不消耗 judge.rng，可与 random.Random(seed) 逐步对照
    engine = build_engine(seed=7, begin=False)
    reference = random.Random(7)
    expected_first = reference.sample(ALL, 3)
    expected_second = reference.sample(ALL, 3)
    assert q(engine, {"random": True, "limit": 3}) == expected_first
    assert q(engine, {"random": True, "limit": 3}) == expected_second
    assert len(set(expected_first)) == 3


def test_random_with_sort_samples_from_sorted_pool():
    engine = build_engine(seed=11, begin=False)
    ordered = q(engine, {"sort": "hp_asc"})
    expected = random.Random(11).sample(ordered, 2)
    assert q(engine, {"sort": "hp_asc", "random": True, "limit": 2}) == expected


def test_random_without_limit_is_a_permutation():
    engine = build_engine(seed=3, begin=False)
    result = q(engine, {"random": True})
    assert len(result) == len(ALL)
    assert sorted(result) == sorted(ALL)


# ---------------------------------------------------------------- validate_query


def test_validate_query_defaults_and_normalization():
    assert validate_query({}) == {
        "side": "both", "alive": True, "scope": "all", "anchor": "self",
        "exclude": [], "sort": None, "random": False, "limit": None, "prefer": None,
    }
    normalized = validate_query({
        "side": "enemy", "alive": None, "scope": "same_row", "anchor": "actor",
        "exclude": ("self", "alien"), "jobs": "神攻", "elements": ["23"],
        "tags": ("灵初",), "has_status": ["灼烧"], "without_status": "冰冻",
        "race_ids": [7001], "base_race_ids": (6001,), "sort": "hp_desc",
        "random": True, "limit": 2, "prefer": {"jobs": ["神盾"]},
    })
    assert normalized["exclude"] == ["self", "alien"]
    assert normalized["jobs"] == ["神攻"] and normalized["tags"] == ["灵初"]
    assert normalized["base_race_ids"] == [6001]
    assert normalized["prefer"] == {"jobs": ["神盾"]}
    # 幂等：规范化结果可以再次通过校验
    assert validate_query(normalized) == normalized


@pytest.mark.parametrize("bad", [
    None, [], "side=enemy", 1,
    {"unknown": 1},
    {"side": "ally"}, {"side": None},
    {"alive": 1}, {"alive": "true"},
    {"scope": "row"}, {"anchor": "owner"},
    {"exclude": "self"}, {"exclude": {"self"}}, {"exclude": ["self", "boss"]},
    {"sort": "hp"}, {"sort": ""},
    {"random": 1}, {"random": "false"},
    {"limit": -1}, {"limit": True}, {"limit": 1.5}, {"limit": "2"},
    {"jobs": []}, {"jobs": [True]}, {"jobs": [""]}, {"jobs": [1.5]},
    {"elements": [None]}, {"tags": [1]}, {"has_status": []},
    {"without_status": [""]},
    {"race_ids": []}, {"race_ids": [0]}, {"race_ids": [True]}, {"race_ids": [1.0]},
    {"base_race_ids": [-1]},
    {"prefer": []}, {"prefer": "jobs"}, {"prefer": {"unknown": 1}},
    {"prefer": {"prefer": {"jobs": ["神攻"]}}},
    {"prefer": {"jobs": []}},
])
def test_validate_query_rejects_invalid_specs(bad):
    with pytest.raises(ValueError):
        validate_query(bad)


# ---------------------------------------------------------------- plugins 接入


def _plugin(target, pid="测试:query"):
    return {"id": pid, "name": "查询选人", "status": "待验证", "triggers": [
        {"when": "开战", "target": target, "do": [{"effect": "加状态", "name": "被选中"}]}]}


def test_load_plugin_deep_copies_dict_target():
    target = {"side": "enemy", "prefer": {"jobs": ["神攻"]}}
    plugin = load_plugin(_plugin(target))
    target["prefer"]["jobs"].append("神盾")
    target["side"] = "own"
    assert plugin["triggers"][0]["target"] == {"side": "enemy", "prefer": {"jobs": ["神攻"]}}


def test_load_plugin_accepts_dict_target():
    target = {"side": "enemy", "sort": "hp_asc", "limit": 2,
              "prefer": {"jobs": ["神盾"]}}
    plugin = load_plugin(_plugin(target))
    assert plugin["triggers"][0]["target"] == target
    assert not is_registered_selector(target)
    assert is_registered_selector("敌阵全体")            # 字符串选择器不变
    assert load_plugin(_plugin("敌阵全体"))["triggers"][0]["target"] == "敌阵全体"


@pytest.mark.parametrize("target", [
    {"side": "ally"},
    {"unknown": 1},
    {"limit": -1},
    {"exclude": ["boss"]},
    {"prefer": {"unknown": 1}},
    {"jobs": []},
])
def test_load_plugin_rejects_invalid_dict_target(target):
    with pytest.raises(PluginError, match="target 查询非法"):
        load_plugin(_plugin(target))
    with pytest.raises(ValueError):
        load_plugin(_plugin(target))


def test_load_plugin_rejects_other_unknown_target_types():
    with pytest.raises(PluginError, match="未知选择器"):
        load_plugin(_plugin(["side", "enemy"]))
    with pytest.raises(PluginError, match="未知选择器"):
        load_plugin(_plugin(123))


def test_select_dispatches_dict_target():
    engine = build_engine()
    plugin = load_plugin(_plugin({"side": "enemy", "sort": "hp_asc", "limit": 2}))
    trigger = plugin["triggers"][0]
    ctx = {"engine": engine, "owner": engine.units["0:1"], "team": 0,
           "actor": None, "target": None}
    assert select(trigger["target"], trigger["filter"], ctx, engine.units) == ["1:7", "1:9"]
    # 字符串选择器路径不受影响
    assert select("敌阵全体", {}, ctx, engine.units) == ENEMY
    assert select(None, {}, ctx, engine.units) == []


def test_select_dict_target_still_applies_filter():
    """dict target 只负责给出候选；同时声明的 filter 必须继续过滤（回归：此前被提前 return 忽略）。"""
    engine = build_engine()
    plugin = load_plugin(_plugin({"side": "enemy"}))
    trigger = plugin["triggers"][0]
    ctx = {"engine": engine, "owner": engine.units["0:1"], "team": 0,
           "actor": None, "target": None, "statuses": engine.statuses}
    # 敌阵三人里只有 1:7 是神属性 23
    assert select(trigger["target"], {"element": "23"}, ctx, engine.units) == ["1:7"]
    # 对照：字符串选择器 + 同一 filter 的口径不变
    assert select("敌阵全体", {"element": "23"}, ctx, engine.units) == ["1:7"]
    # 查询刻意包含阵亡者（alive=None）时，filter {"alive": false} 仍筛出唯一阵亡单位
    assert select({"side": "enemy", "alive": None}, {"alive": False},
                  ctx, engine.units) == ["1:10"]


def test_plugin_dict_target_with_filter_at_runtime():
    """插件运行期：dict target 与 filter 同时声明时，filter 真正缩小目标集合。"""
    library = {"测试:查询过滤": load_plugin({
        "id": "测试:查询过滤", "name": "查询过滤", "status": "待验证", "triggers": [
            {"when": "开战", "target": {"side": "enemy"},
             "filter": {"element": "23"},
             "do": [{"effect": "加状态", "name": "过滤命中"}]}]})}
    engine = build_engine(plugins={"0": ["测试:查询过滤"], "1": []}, library=library)
    assert engine.statuses.has("1:7", "过滤命中")
    assert not engine.statuses.has("1:8", "过滤命中")
    assert not engine.statuses.has("1:9", "过滤命中")


def test_plugin_dict_target_runtime_and_string_regression():
    library = {
        "测试:查询选人": load_plugin(_plugin(
            {"side": "enemy", "sort": "hp_asc", "limit": 2}, "测试:查询选人")),
        "测试:字符串选人": load_plugin({
            "id": "测试:字符串选人", "name": "字符串选人", "status": "待验证", "triggers": [
                {"when": "开战", "target": "敌阵全体",
                 "do": [{"effect": "加状态", "name": "全体选中"}]}]}),
    }
    engine = Engine(make_input(UNITS, plugins={"0": ["测试:查询选人", "测试:字符串选人"],
                                               "1": []}),
                    library, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    for uid, (hp, vigour) in LIVE.items():
        engine.units[uid].hp = hp
        engine.units[uid].vigour = vigour
    engine.units["1:10"].hp = 0
    engine.units["1:10"].alive = False
    engine.begin()
    assert engine.statuses.has("1:7", "被选中")
    assert engine.statuses.has("1:9", "被选中")
    assert not engine.statuses.has("1:8", "被选中")
    for uid in ENEMY:
        assert engine.statuses.has(uid, "全体选中")


# ---------------------------------------------------------------- HandlerAPI


class _WithoutTrackB(object):
    """屏蔽 Track B 新增接口的代理，用来验证 HandlerAPI 的 hasattr 垫片。"""

    _HIDDEN = ("era", "unit_resource", "set_unit_resource", "add_unit_resource")

    def __init__(self, engine):
        self._engine = engine

    def __getattr__(self, name):
        if name in self._HIDDEN:
            raise AttributeError(name)
        return getattr(self._engine, name)


def test_handler_api_query_and_actor_context():
    engine = build_engine()
    api = HandlerAPI(engine, "0:1")
    assert api.team == 0
    assert api.query({"side": "enemy", "sort": "slot_asc", "limit": 2}) == ["1:7", "1:8"]
    # actor_uid 为查询补充 actor 锚点（1:9 = 4 号格 → 横排 1）
    assert api.query({"scope": "same_row", "anchor": "actor"},
                     actor_uid="1:9") == ["0:2", "0:4", "0:6", "1:9"]


def test_handler_api_query_does_not_mutate_caller_event():
    engine = build_engine()
    api = HandlerAPI(engine, "0:1")
    event = {"target": engine.units["0:2"]}     # 0:2 = 1 号格 → 横排 1
    snapshot = dict(event)
    result = api.query({"scope": "same_row", "anchor": "target", "exclude": ["target"]},
                       actor_uid="1:9", event=event)
    assert result == ["0:4", "0:6", "1:9"]
    assert event == snapshot and "actor" not in event
    event2 = {"actor": engine.units["1:7"]}
    assert api.query({"exclude": ["actor"]}, event=event2) == [
        uid for uid in ALL if uid != "1:7"]
    assert event2 == {"actor": engine.units["1:7"]}


def test_handler_api_query_rejects_invalid_spec():
    engine = build_engine()
    api = HandlerAPI(engine, "0:1")
    with pytest.raises(ValueError):
        api.query({"side": "ally"})


def test_handler_api_era_returns_engine_era():
    engine = build_engine()
    api = HandlerAPI(engine, "0:1")
    # Track B 已合并：era 是引擎当前的 EraPack
    assert api.era is engine.era
    assert api.era is not None and api.era.id == "lingchu"
    # 引擎还没有 era 时安全返回 None（并行开发期间的垫片）
    assert HandlerAPI(_WithoutTrackB(engine), "0:1").era is None


def test_handler_api_unit_resource_passthrough_and_fallback():
    engine = build_engine()
    api = HandlerAPI(engine, "0:1")
    assert api.unit_resource("0:1", "怒气") == 0.0
    assert api.unit_resource("0:1", "怒气", 5.5) == 5.5
    assert api.set_unit_resource("0:1", "怒气", 10.0, reason="测试") == 10.0
    assert api.unit_resource("0:1", "怒气") == 10.0
    assert api.add_unit_resource("0:1", "怒气", -2.0) == 8.0
    added = engine.log[-1]
    assert added["type"] == "时代资源" and added["resource"] == "怒气"
    assert added["before"] == 10.0 and added["after"] == 8.0
    assert "source" not in added                 # reason=None 时不写 source
    # reason 透传进事件（source 字段）
    api.set_unit_resource("0:1", "怒气", 1.0, reason="外部扣除")
    assert engine.log[-1]["source"] == "外部扣除"
    # 引擎没有这些接口时：读取返回 default，写入静默跳过（hasattr 垫片）
    fallback = HandlerAPI(_WithoutTrackB(engine), "0:1")
    assert fallback.unit_resource("0:1", "怒气") == 0.0
    assert fallback.unit_resource("0:1", "怒气", 3.5) == 3.5
    assert fallback.set_unit_resource("0:1", "怒气", 1.0) is None
    assert fallback.add_unit_resource("0:1", "怒气", 1.0) is None

