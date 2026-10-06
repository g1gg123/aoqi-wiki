import copy
import re

import pytest

from aoqi_sim.model import InputError, normalize_input, uid_of
from tests.sim.simbuild import make_input, make_unit


def base():
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    data["scene"].pop("formation_affix")
    return data


def test_skill_book_defaults_and_valid_entries():
    data = base()
    data["units"][0]["skill_book"] = {
        "106551": {"id": 106551, "multiplier": 2.0, "kind_hint": "normal"},
        "206634": {"id": 206634, "multiplier": None, "kind_hint": "ultimate"},
        "306634": {"id": 306634, "multiplier": 0, "count": 2, "clauses": ["测试"], "kind_hint": None},
        "406634": {"id": 406634, "multiplier": 3.0, "split_total": 9.0,
                    "count": 3, "clauses": [], "kind_hint": None},
    }
    before = copy.deepcopy(data)
    out, _ = normalize_input(data)
    assert data == before
    assert out["units"][1]["skill_book"] == {}
    entry = out["units"][0]["skill_book"]["106551"]
    assert entry["count"] == 1 and entry["clauses"] == []
    assert out["units"][0]["skill_book"]["406634"]["split_total"] == 9.0


def test_skill_entry_accepts_target_rule():
    data = base()
    data["units"][0]["skill_book"] = {
        "106551": {"id": 106551, "multiplier": 2.0, "target_rule": {"kind": "战力最高"}}
    }
    out, _ = normalize_input(data)
    assert out["units"][0]["skill_book"]["106551"]["target_rule"] == {"kind": "战力最高"}


@pytest.mark.parametrize("target_rule", [
    None, [], {}, {"kind": "不支持"}, {"kind": "横排最后", "extra": 1}, {"name": "战力最高"},
])
def test_skill_entry_rejects_invalid_target_rule(target_rule):
    data = base()
    data["units"][0]["skill_book"] = {
        "106551": {"id": 106551, "multiplier": 2.0, "target_rule": target_rule}
    }
    with pytest.raises(InputError, match=re.escape("target_rule")):
        normalize_input(data)


@pytest.mark.parametrize("book", [
    None, [], {106551: {}}, {"abc": {}}, {"106551\n": {}}, {"-106551": {}},
    {"106551": []}, {"106551": {}},
] + [{"106551": dict({"id": 106551, "multiplier": 2, "kind_hint": None}, **change)}
     for change in [
         {"id": 106552}, {"id": "106551"}, {"id": 106551.0}, {"id": True},
         {"multiplier": -1}, {"multiplier": True}, {"multiplier": "2"},
         {"multiplier": float("nan")}, {"multiplier": float("inf")},
         {"split_total": 0}, {"split_total": -1}, {"split_total": True},
         {"split_total": "9"}, {"split_total": float("nan")}, {"split_total": float("inf")},
         {"count": 0}, {"count": True}, {"count": 1.5},
         {"clauses": "测试"}, {"clauses": [1]}, {"kind_hint": "other"}, {"kind_hint": []},
     ]])
def test_invalid_skill_book_points_to_unit(book):
    data = base()
    data["units"][0]["skill_book"] = book
    with pytest.raises(InputError, match=re.escape("units[0].skill_book")):
        normalize_input(data)


def test_normalize_fills_defaults_and_keeps_input():
    data = base()
    del data["units"][0]["tags"]
    del data["scene"]["resources"]
    snapshot = copy.deepcopy(data)
    out, warnings = normalize_input(data)
    assert data == snapshot                         # 不修改入参
    assert out["units"][0]["tags"] == [] and out["scene"]["resources"] == {"0": {}, "1": {}}
    assert warnings == [] and uid_of(1, 2) == "1:2"


def test_element_normalizes_to_decimal_string_and_defaults_to_none():
    data = base()
    data["units"][0]["element"] = 21
    data["units"][1]["element"] = "22"
    out, _ = normalize_input(data)
    assert [u["element"] for u in out["units"]] == ["21", "22"]
    del data["units"][1]["element"]
    out, _ = normalize_input(data)
    assert out["units"][1]["element"] is None


@pytest.mark.parametrize("value", [True, False, 1.5, ""])
def test_element_rejects_bool_non_integer_and_empty_string(value):
    data = base()
    data["units"][0]["element"] = value
    with pytest.raises(InputError, match=re.escape("units[0].element")):
        normalize_input(data)


@pytest.mark.parametrize("value", ["女", "男", "无", None])
def test_unit_sex_accepts_supported_values(value):
    data = base()
    data["units"][0]["sex"] = value
    out, _ = normalize_input(data)
    assert out["units"][0]["sex"] == value


@pytest.mark.parametrize("value", [0, 1, "未知", "", False])
def test_unit_sex_rejects_unsupported_values(value):
    data = base()
    data["units"][0]["sex"] = value
    with pytest.raises(InputError, match=re.escape("units[0].sex")):
        normalize_input(data)


def test_unit_without_sex_remains_loadable():
    data = base()
    data["units"][0].pop("sex", None)
    out, _ = normalize_input(data)
    assert "sex" not in out["units"][0]


def test_scene_restraint_validates_and_defaults_to_none():
    data = base()
    restraint = {"coeffs": {"21": {"22": 1.5}}, "weak": 0.8, "strong": 1.2}
    data["scene"]["restraint"] = restraint
    out, _ = normalize_input(data)
    assert out["scene"]["restraint"] == restraint
    del data["scene"]["restraint"]
    out, _ = normalize_input(data)
    assert out["scene"]["restraint"] is None


def test_formation_affix_defaults_and_validates():
    data = base()
    out, _ = normalize_input(data)
    assert out["scene"]["formation_affix"] == {"0": None, "1": None}
    data["scene"]["formation_affix"] = {"0": 1, "1": 9}
    out, _ = normalize_input(data)
    assert out["scene"]["formation_affix"] == {"0": 1, "1": 9}


@pytest.mark.parametrize("value", [True, -1, 10, 1.5, "1"])
def test_formation_affix_rejects_invalid_values(value):
    data = base()
    data["scene"]["formation_affix"] = {"0": value}
    with pytest.raises(InputError, match=re.escape("scene.formation_affix.0")):
        normalize_input(data)


def test_formation_affix_rejects_invalid_team_key():
    data = base()
    data["scene"]["formation_affix"] = {"2": 1}
    with pytest.raises(InputError, match=re.escape("scene.formation_affix.2")):
        normalize_input(data)


@pytest.mark.parametrize("restraint", [
    [], {"coeffs": [] , "weak": 0.8, "strong": 1.2},
    {"coeffs": {21: {"22": 1.5}}, "weak": 0.8, "strong": 1.2},
    {"coeffs": {"21": {"22": float("nan")}}, "weak": 0.8, "strong": 1.2},
    {"coeffs": {"21": {"22": -0.1}}, "weak": 0.8, "strong": 1.2},
    {"coeffs": {}, "weak": float("inf"), "strong": 1.2},
    {"coeffs": {}, "weak": 0.8, "strong": True},
])
def test_scene_restraint_rejects_invalid_values(restraint):
    data = base()
    data["scene"]["restraint"] = restraint
    with pytest.raises(InputError, match="scene.restraint"):
        normalize_input(data)


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d.update(version=2), "version=1"),
    (lambda d: d["units"][0].pop("slot"), "units[0] 缺少 slot"),
    (lambda d: d["units"][0].update(slot=9), "slot 应为 0–8"),
    (lambda d: d["units"][1].update(uid="0:1"), "uid 0:1 重复"),
    (lambda d: d["units"][0]["panel"].update(攻击=1), "未知字段：攻击"),
    (lambda d: d["units"][0].update(panel=None), "需要面板生命或开战值"),
    (lambda d: d["units"][0]["skills"].pop("ultimate"), "skills.ultimate"),
    (lambda d: d["units"][0].update(relation={"kind": "契约", "owner": "0:9"}), "关联对象 0:9 不存在"),
    (lambda d: d["units"].append(make_unit(0, 3, 0)), "0 号格有多个单位"),
    (lambda d: d.update(units=[make_unit(0, 1, 0)]), "阵营 1 没有单位"),
    (lambda d: d["scene"].update(max_rounds=0), "max_rounds"),
    (lambda d: d["scene"]["plugins"].update({"0": "x"}), "plugins"),
    (lambda d: d["scene"].update(stop_on_unsupported="是"), "stop_on_unsupported"),
])
def test_invalid_inputs_point_to_location(mutate, message):
    data = base()
    mutate(data)
    with pytest.raises(InputError, match=re.escape(message)):
        normalize_input(data)


def test_related_unit_may_share_slot_and_lineup_warns():
    data = base()
    data["units"].append(make_unit(0, 3, 0, relation={"kind": "神使", "owner": "0:1"}))
    data["units"].extend(make_unit(0, 10 + n, n + 1) for n in range(6))
    data["scene"]["lineup"] = "6+1"
    out, warnings = normalize_input(data)
    assert len(out["units"]) == 9
    assert warnings == ["阵营 0 的主体单位有 7 个，超过上阵规则 6+1"]


def test_unit_without_panel_but_with_initial_is_allowed():
    data = base()
    data["units"][1].update(panel=None, initial={"max_hp": 5000, "hp": 5000, "vigour": 100})
    out, _ = normalize_input(data)
    assert out["units"][1]["initial"]["shield"] == 0


def test_heroes_accept_int_keys_and_validate_fields():
    data = base()
    data["heroes"] = {0: {"skill_id": 306260, "stats": 25000, "hp": 50000, "damage_up": 0.25,
                          "damage_taken_down": 0.2, "parsed": True}}
    out, _ = normalize_input(data)
    assert out["heroes"]["0"]["stats"] == 25000 and out["heroes"]["1"] is None
    data["heroes"] = {"0": {"skill_id": 1, "stats": "多"}}
    with pytest.raises(InputError, match="heroes.0.stats"):
        normalize_input(data)


def test_scene_plugins_accept_int_keys_and_keep_ids():
    data = base()
    data["scene"]["plugins"] = {0: ["p1"], "1": ["p2", "p3"]}
    out, _ = normalize_input(data)
    assert out["scene"]["plugins"] == {"0": ["p1"], "1": ["p2", "p3"]}


@pytest.mark.parametrize("plugins, message", [
    ({"2": ["p1"]}, "scene.plugins.2"),
    ({2: ["p1"]}, "scene.plugins.2"),
    ({"0": "x"}, "scene.plugins.0"),
    ({"1": [1]}, "scene.plugins.1"),
])
def test_scene_plugins_reject_bad_keys_and_values(plugins, message):
    data = base()
    data["scene"]["plugins"] = plugins
    with pytest.raises(InputError, match=re.escape(message)):
        normalize_input(data)


@pytest.mark.parametrize("resources, message", [
    ([1], "scene.resources"),
    ({"0": [1]}, "scene.resources.0"),
    ({"2": {}}, "scene.resources.2"),
])
def test_scene_resources_structure_errors_are_input_errors(resources, message):
    data = base()
    data["scene"]["resources"] = resources
    with pytest.raises(InputError, match=re.escape(message)):
        normalize_input(data)


@pytest.mark.parametrize("owner", [["x"], "", 5, None])
def test_relation_owner_must_be_nonempty_string(owner):
    data = base()
    data["units"][0]["relation"] = {"kind": "契约", "owner": owner}
    with pytest.raises(InputError, match=re.escape("units[0].relation")):
        normalize_input(data)


def test_lineup_must_be_string():
    data = base()
    data["scene"]["lineup"] = 6
    with pytest.raises(InputError, match=re.escape("scene.lineup")):
        normalize_input(data)


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d.update(heroes=[1]), "heroes 应为对象"),
    (lambda d: d.update(scene=[1]), "scene 应为对象"),
    (lambda d: d["units"][0].update(uid=""), "uid 应为非空字符串"),
    (lambda d: d["units"][0].update(uid=5), "uid 应为非空字符串"),
    (lambda d: d["scene"].update(resources={"0": {"魂": 5}}), "scene.resources.0.魂 应为对象"),
    (lambda d: d["scene"].update(resources={"0": {"魂": {"value": "5"}}}), "scene.resources.0.魂.value 应为数值"),
    (lambda d: d["scene"].update(resources={"0": {"魂": {"value": -1}}}), "scene.resources.0.魂.value"),
    (lambda d: d["scene"].update(resources={"0": {"魂": {"value": 5, "max": 3}}}), "不能超过 max"),
    (lambda d: d["scene"].update(resources={"0": {"魂": {"value": 5, "max": "x"}}}), "scene.resources.0.魂.max"),
    (lambda d: d["units"][0]["panel"].update(生命=float("inf")), "units[0].panel.生命 应为数值"),
    (lambda d: d["units"][0]["panel"].update(速度=float("nan")), "units[0].panel.速度 应为数值"),
    (lambda d: d["units"][0]["skills"]["normal"].update(multiplier=float("nan")), "skills.normal.multiplier"),
    (lambda d: d["units"][0]["skills"]["normal"].update(multiplier=-1), "skills.normal.multiplier"),
    (lambda d: d.update(heroes={"0": {"skill_id": 1, "stats": float("inf"), "hp": 0}}), "heroes.0.stats"),
    (lambda d: d["units"][0].update(relation={"kind": "契约", "owner": "0:1"}), "不能指向自身"),
    (lambda d: d["units"][1].update(panel=None, initial={"max_hp": 0, "hp": 0, "vigour": 0}), "max_hp"),
    (lambda d: d["units"][1].update(panel=None, initial={"max_hp": 100, "hp": 200, "vigour": 0}), "initial.hp"),
    (lambda d: d["units"][1].update(panel=None, initial={"max_hp": 100, "hp": 50, "vigour": -1}), "vigour"),
    (lambda d: d["units"][1].update(panel=None, initial={"max_hp": 100, "hp": 50, "vigour": 0, "shield": "3"}),
     "initial.shield"),
    (lambda d: d["units"][1].update(panel=None, initial={"max_hp": 100, "hp": 50, "vigour": 0, "shield": -3}),
     "initial.shield"),
    (lambda d: d["units"][1].update(panel=None,
                                    initial={"max_hp": 100, "hp": 50, "vigour": 0, "shield": float("inf")}),
     "initial.shield"),
])
def test_structural_errors_are_input_errors(mutate, message):
    """结构错误统一抛 InputError 并指出位置，不能漏成 AttributeError。"""
    data = base()
    mutate(data)
    with pytest.raises(InputError, match=re.escape(message)):
        normalize_input(data)


def test_relation_cycle_is_rejected():
    data = base()
    data["units"][0]["relation"] = {"kind": "契约", "owner": "0:3"}
    data["units"].append(make_unit(0, 3, 1, relation={"kind": "契约", "owner": "0:1"}))
    with pytest.raises(InputError, match="成环"):
        normalize_input(data)


def test_same_slot_mutual_relation_is_rejected():
    data = base()
    data["units"][0]["relation"] = {"kind": "神使", "owner": "0:3"}
    data["units"].append(make_unit(0, 3, 0, relation={"kind": "神使", "owner": "0:1"}))
    with pytest.raises(InputError, match="成环"):
        normalize_input(data)


def test_engine_rejects_plain_number_resource_entry():
    from aoqi_sim.engine import Engine
    data = base()
    data["scene"]["resources"] = {"0": {"魂": 5}}
    with pytest.raises(InputError, match=re.escape("scene.resources.0.魂")):
        Engine(data, {})


def test_valid_initial_and_resources_still_pass():
    data = base()
    data["units"][1].update(panel=None, initial={"max_hp": 1000, "hp": 0, "vigour": 0, "shield": 0})
    data["scene"]["resources"] = {"0": {"魂": {"value": 5, "max": 14}}, "1": {"魂": {"value": 0}}}
    out, _ = normalize_input(data)
    assert out["units"][1]["initial"]["hp"] == 0
    assert out["scene"]["resources"]["0"]["魂"] == {"value": 5, "max": 14}


def test_unit_plugins_with_params_and_handlers():
    u = make_unit(0, 1, 0, plugins=["a", {"id": "b", "params": {"value": 0.3}}], handlers=["handler:7433"])
    out, _ = normalize_input(make_input([u, make_unit(1, 2, 0)]))
    assert out["units"][0]["handlers"] == ["handler:7433"]


@pytest.mark.parametrize("plugins,handlers", [([{"id": ""}], []), ([{"id": "a", "params": 1}], []),
                                              ([], ["7433"]), ([], [7433])])
def test_unit_plugins_handlers_invalid(plugins, handlers):
    u = make_unit(0, 1, 0, plugins=plugins, handlers=handlers)
    with pytest.raises(InputError):
        normalize_input(make_input([u, make_unit(1, 2, 0)]))
