# -*- coding: utf-8 -*-
"""特殊精灵自由切换形态：官方 FORM_CONF 分组、形态名、同组去重、图鉴行的形态字段。

分组一律来自官方 `MultipleFormPetConfig.FORM_CONF`（`aoqi_client.forms.load_form_conf`）；
本文件用合成分组测纯函数与接口行，不联网、不读真实 `capture/`、`output/`。
"""
import pytest

from aoqi_sim import forms as forms_mod
from aoqi_sim import scheme as scheme_mod
from aoqi_sim import webserver
from aoqi_sim.lineup import _identity_of, _seat_duplicate_errors

# 官方 FORM_CONF 中「全部成员都是灵初本体」的 5 组（2026-10-19 真实资源核对）
LINGCHU_GROUPS = [
    [6531, 6532],                  # 弥梦离：溯游忆梦 / 溯游洄梦
    [6576, 6581, 6586, 6591],      # 我自不休：空 / 诛 / 降 / 劫
    [6862, 6868],                  # 正理：无终轮回 / 无尽轮回
    [7237, 7238],                  # 双生龙尊：天刑圣裁（白）/ 天刑罪裁（黑）
    [7545, 7546],                  # 解神：赤 / 亦
]
GROUPS = [[6576, 6581, 6586, 6591], [7237, 7238]]


def dictionary_of(*records):
    return {str(record["raceId"]): record for record in records}


# ---------------------------------------------------------------- 形态元数据（纯函数）

def test_form_labels_cover_official_lingchu_groups():
    """5 组 15 个灵初形态都有形态名与官方依据，且组内唯一。"""
    labels = forms_mod.FORM_LABELS
    evidence = forms_mod.FORM_LABEL_EVIDENCE
    for group in LINGCHU_GROUPS:
        names = [labels.get(race) for race in group]
        assert all(names), "组 %s 缺形态名：%s" % (group, names)
        assert len(set(names)) == len(names), "组 %s 形态名重复：%s" % (group, names)
        for race in group:
            assert evidence.get(race), "race %s 缺官方依据" % race
            assert labels[race] in evidence[race], "形态名与依据对不上：%s / %s" % (labels[race], evidence[race])


def test_form_label_evidence_keys_match_labels():
    assert set(forms_mod.FORM_LABEL_EVIDENCE) == set(forms_mod.FORM_LABELS)


def test_group_of_keeps_official_order():
    assert forms_mod.group_of(6581, GROUPS) == [6576, 6581, 6586, 6591]
    assert forms_mod.group_of(7238, GROUPS) == [7237, 7238]
    assert forms_mod.group_of(7505, GROUPS) is None
    assert forms_mod.group_of(6581, []) is None
    assert forms_mod.group_of(6581, None) is None


def test_forms_of_and_label():
    forms = forms_mod.forms_of(6581, GROUPS)
    assert [item["race_id"] for item in forms] == [6576, 6581, 6586, 6591]
    assert [item["label"] for item in forms] == ["空", "诛", "降", "劫"]
    assert [item["index"] for item in forms] == [1, 2, 3, 4]
    assert all(item["total"] == 4 for item in forms)
    assert forms_mod.form_label(6581, GROUPS) == "诛"
    # 不在任何形态组：没有形态（布阵格不标徽标、单位设置不出下拉）
    assert forms_mod.forms_of(7505, GROUPS) == []
    assert forms_mod.form_label(7505, GROUPS) is None


def test_forms_of_single_member_group_is_empty():
    assert forms_mod.forms_of(1, [[1]]) == []
    assert forms_mod.form_label(1, [[1]]) == "形态 1"       # 单成员组仍给编号兜底


def test_unregistered_form_falls_back_to_number():
    """没登记形态名的组回落「形态 N」，不猜名字。"""
    groups = [[9001, 9002, 9003]]
    assert forms_mod.form_label(9002, groups) == "形态 2"
    assert [item["label"] for item in forms_mod.forms_of(9003, groups)] == ["形态 1", "形态 2", "形态 3"]


def test_form_identity_is_group_min():
    assert forms_mod.form_identity(6581, GROUPS) == 6576
    assert forms_mod.form_identity(7238, GROUPS) == 7237
    assert forms_mod.form_identity(7505, GROUPS) is None


def test_build_index_first_group_wins():
    assert forms_mod.build_index(GROUPS) == {6576: 0, 6581: 0, 6586: 0, 6591: 0, 7237: 1, 7238: 1}
    assert forms_mod.build_index(None) == {}


# ---------------------------------------------------------------- 同组按同一本体去重（后端）

def _src():
    return {"dictionary": dictionary_of(
        {"raceId": 6576, "orgName": "[灵初]无尽天命·我自不休", "groupRaceId": 0},
        {"raceId": 6581, "orgName": "[灵初]无尽天命·我自不休", "groupRaceId": 0},
        {"raceId": 6577, "orgName": "不休皮肤", "groupRaceId": 6576},
        {"raceId": 7237, "orgName": "[灵初]天刑圣裁·龙尊", "groupRaceId": 0},
        {"raceId": 7505, "orgName": "[灵初]冥翼归寂·艾希", "groupRaceId": 0},
    ), "form_groups": GROUPS}


def test_identity_of_folds_skin_then_form():
    src = _src()
    # 本体与它的两个不同形态、以及该形态的皮肤，全部算同一只
    assert _identity_of(src, 6576) == 6576
    assert _identity_of(src, 6581) == 6576
    assert _identity_of(src, 6577) == 6576
    assert _identity_of(src, 7237) == 7237
    assert _identity_of(src, 7505) == 7505
    # 没有官方形态表时退回旧的「皮肤归本体」口径
    plain = {"dictionary": src["dictionary"]}
    assert _identity_of(plain, 6581) == 6581
    assert _identity_of(plain, 6577) == 6576


def test_duplicate_errors_treat_forms_as_same_pet():
    src = _src()
    seats = [(0, 6576, "主精灵", "独立"), (3, 6581, "主精灵", "独立")]
    errors = _seat_duplicate_errors(src, "左阵", seats)
    assert len(errors) == 1 and "重复上阵" in errors[0] and "不同形态" in errors[0], errors
    # 不同形态组、以及普通精灵之间互不影响
    ok = [(0, 6576, "主精灵", "独立"), (3, 7237, "主精灵", "独立"), (4, 7505, "主精灵", "独立")]
    assert _seat_duplicate_errors(src, "左阵", ok) == []
    # 神使与独立单位仍允许同本体共存（既有口径不变），两个不同形态的神使仍算重复
    mixed = [(0, 6576, "主精灵", "独立"), (0, 6581, "神使", "神使")]
    assert _seat_duplicate_errors(src, "左阵", mixed) == []
    servants = [(0, 6576, "神使", "神使"), (3, 6581, "神使", "神使")]
    assert len(_seat_duplicate_errors(src, "左阵", servants)) == 1


# ---------------------------------------------------------------- /api/catalog 行（形态字段）

def _catalog_src():
    src = _src()
    src.update({"job_types": None, "ideals": {"PET_CONFIGS": {}}, "skills": {},
                "transform_skills": None, "cfg": None})
    src["dictionary"]["6576"].update({"job": 23, "attributes": 25, "stargodSlotMaxLevel": 8})
    src["dictionary"]["6581"].update({"job": 23, "attributes": 25, "stargodSlotMaxLevel": 8})
    src["dictionary"]["6577"].update({"job": 23, "attributes": 25, "groupRaceId": 6576})
    src["dictionary"]["7505"].update({"job": 23, "attributes": 24})
    return src


def _row(src, race):
    return webserver._catalog_row(src, race, None, src["job_types"], {}, src["dictionary"], scheme_mod)


def test_catalog_row_carries_form_fields():
    src = _catalog_src()
    row = _row(src, 6581)
    assert row["form"] == "诛"
    assert [item["race_id"] for item in row["forms"]] == [6576, 6581, 6586, 6591]
    assert row["form_identity"] == 6576
    # 皮肤按本体显示形态（6577 是 6576 的皮肤）
    skin = _row(src, 6577)
    assert skin["form"] == "空" and skin["form_identity"] == 6576
    assert skin["base_race_id"] == 6576
    # 不在形态组：显式 null / 空表，前端据此不显示徽标
    plain = _row(src, 7505)
    assert plain["form"] is None and plain["forms"] == [] and plain["form_identity"] is None


def test_catalog_row_without_form_table_keeps_old_shape():
    """官方形态表不可用（缺表）时行为与改动前一致：只有 null/空表，不报错。"""
    src = _catalog_src()
    src.pop("form_groups")
    row = _row(src, 6581)
    assert row["form"] is None and row["forms"] == [] and row["form_identity"] is None


# ---------------------------------------------------------------- 官方资源登记

def test_official_form_resource_is_registered():
    from aoqi_client import resources
    from aoqi_sim import sources

    assert resources.NEEDED["multipleformpet"] == "multipleformpet/multipleformpetservice"
    assert "multipleformpet" in sources.KEYS


# ---------------------------------------------------------------- 前端接线（静态，防止被误删）

def _read(*parts):
    import io
    import os
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with io.open(os.path.join(root, *parts), encoding="utf-8") as stream:
        return stream.read()


# ---------------------------------------------------------------- PVP 实例选择与形态（回归）

def test_from_formation_ignores_stale_instance_choice():
    """PVP 我方换形态/换人后，旧本体留下的实例选择不能毒掉整个阵容的预览与运行。

    只有**阵型里真的用到的本体**才校验 `instance_choice`：否则一条陈旧映射会让每个单位的
    面板预览都 500（用户 2026-10-19 报的「面板加载失败」就是这个）。
    """
    from aoqi_sim.inputs import from_formation
    from tests.sim.test_inputs import CODE, LINEUP, ROSTER, formation_src

    inp, _w = from_formation(formation_src(), CODE, ROSTER, LINEUP, instance_choice={9999: 3})
    assert inp["units"], "陈旧实例选择把整个阵型弄失败了"


def test_from_formation_wrong_base_instance_is_lineup_error():
    """用到的本体选了别本体的实例：仍是中文拒绝，但要能被接口映射成 400（LineupError）。"""
    from aoqi_sim.inputs import from_formation
    from aoqi_sim.lineup import LineupError
    from tests.sim.test_inputs import CODE, LINEUP, ROSTER, formation_src

    with pytest.raises(LineupError, match="实例 3 的本体是 7580，不是 7505"):
        from_formation(formation_src(), CODE, ROSTER, LINEUP, instance_choice={7505: 3})


def test_pvp_instance_base_map_does_not_fold_forms():
    """前端 `baseOfMap` 必须只归皮肤、不归形态：PVP 实例是按形态各挂各的皮肤。"""
    source = _read("web", "js", "sim", "side.js")
    assert "export function dedupeMap(" in source, "缺少独立的去重身份映射"
    # baseOfMap 的**代码**里不允许再出现 form_identity（注释里说明「不要折形态」是允许的）
    body = source.split("export function baseOfMap(")[1].split("export function dedupeMap(")[0]
    code = "\n".join(line for line in body.splitlines() if not line.strip().startswith("//"))
    assert "form_identity" not in code, "baseOfMap 又把形态组折进去了（PVP 实例会挂错皮肤）"
    assert "form_identity" in source.split("export function dedupeMap(")[1]


def test_frontend_wiring_for_form_units():
    side = _read("web", "js", "sim", "side.js")
    assert "export function setForm(" in side and "formation.ps[mi].r = target" in side
    assert "export function dedupeMap(" in side and "identityOf" in side
    editor = _read("web", "js", "sim", "editor.js")
    assert "S.dedupeMap(catalog)" in editor and "identityOf: dedupeOf" in editor
    unit = _read("web", "js", "sim", "unit.js")
    assert "function sectionForm(" in unit and "sectionForm(petRow, reopen)" in unit
    assert "setForm(sideNow(), slot, race, key)" in unit and "setForm, setSchemeIndex" in unit
    grid = _read("web", "js", "sim", "grid.js")
    assert "badge form" in grid and "meta.form" in grid
    meta = _read("web", "js", "sim", "meta.js")
    assert "form: pet.form" in meta and "forms: Array.isArray(pet.forms)" in meta
    library = _read("web", "js", "sim", "library.js")
    assert "p.forms.length > 1" in library and "it.form" in library
    result = _read("web", "js", "sim", "result.js")
    assert "formNames" in result and "（形态 " in result
