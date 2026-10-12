# -*- coding: utf-8 -*-
"""幻元师职业拆分与幻元技建模（规格 2026-10-12）。

覆盖四块：
1. 官方配置解析（合成 `TransformSkillConfig` 数据 → `transform_skills` 的 type 与 attributes 顺序）；
2. 纯函数 `self_element_skill_of` / `self_element_attribute` / `self_element_skill_ids`；
3. `_apply_formation_code`：昆吾式两选一、亚咪式六选一、下标越界、施放者不是持有者、
   元素技与幻元技同指一只（后者为准 + 警告）、幻元技改成元素技属性后吃到[元素活化]（两遍结算）、
   只有幻元技没有元素技；
4. 对手 `tsd`：`$507560&1317:0` 这种第一段为空的串、两段都有、只有元素技、键不在阵容里。

测试数据全部是**合成**的（技能号与属性数值照规格 0.2/3.2 的表抄，不含真实战报与抓包文件）。
"""
import base64
import os

import pytest

from aoqi_client.avm import Call, Ref
from aoqi_sim.inputs import ELEMENT_SKILLS, _apply_formation_code, from_report
from aoqi_sim.lineup import lineup_from_opponent
from aoqi_sim.transform import (SELF_ELEMENT_SKILL, parse_transform_table, self_element_attribute,
                                self_element_skill_ids, self_element_skill_no, self_element_skill_of,
                                transform_type)

# ---------------------------------------------------------------- 合成官方配置

# 灵初黑金昆吾幻元技 507560：可选属性 21 神草、22 神水（下标 0/1）
KHUNWU_SKILL = 507560
# 灵初亚咪幻元技 507390：21 神草、22 神水、23 神火、24 神暗、25 神光、28 神幻（下标 0–5）
YAMI_SKILL = 507390
# 元素技 507006（灵初王者以撒转化技）：把目标变成 26 神灵
ELEMENT_SKILL = 507006
SELF_ROW = {"id": KHUNWU_SKILL, "name": "灵初黑金昆吾幻元技", "desc": "将自身变换属性", "type": 2,
            "effects": ["SELF_RACE_TYPE:21:SELF:", "SELF_RACE_TYPE:22:SELF:"], "attributes": [21, 22]}
YAMI_ROW = {"id": YAMI_SKILL, "name": "灵初亚咪幻元技", "desc": "将自身变换属性", "type": 2,
            "effects": ["SELF_RACE_TYPE:%d:SELF:" % x for x in (21, 22, 23, 24, 25, 28)],
            "attributes": [21, 22, 23, 24, 25, 28]}
ELEMENT_ROW = {"id": ELEMENT_SKILL, "name": "灵初王者以撒转化技", "desc": "将一只精灵变为神灵", "type": 0,
               "effects": ["ARR_RACE_TYPE:26:ALL:"], "attributes": []}
EMPOWER_ROW = {"id": 506496, "name": "灵初王者元素技", "desc": "赋予一只精灵特殊能力", "type": 1,
               "effects": ["ENERGIZE::ALL:"], "attributes": []}
TRANSFORM_SKILLS = {SELF_ROW["id"]: SELF_ROW, YAMI_ROW["id"]: YAMI_ROW,
                    ELEMENT_ROW["id"]: ELEMENT_ROW, EMPOWER_ROW["id"]: EMPOWER_ROW}

# 图鉴桩：7552/7560 是昆吾（幻元通灵），7390 是亚咪（单幻元），7505 是元素技施放者（不持有幻元技）
DICTIONARY = {
    "7552": {"raceId": 7552, "orgName": "[灵初]创启元煌·昆吾", "job": "42,28-23", "attributes": "23",
             "groupRaceId": 0, "transformSkillNo": 507552},
    "7560": {"raceId": 7560, "orgName": "[灵初]创始开初·昆吾", "job": "42,28-23", "attributes": "23",
             "groupRaceId": 0, "transformSkillNo": KHUNWU_SKILL},
    "7564": {"raceId": 7564, "orgName": "棋动天下·昆吾", "job": "42,28-23", "attributes": "23",
             "groupRaceId": 7560, "transformSkillNo": KHUNWU_SKILL},
    "7390": {"raceId": 7390, "orgName": "[灵初]奥秘栖心·小亚咪", "job": "43-31", "attributes": "26",
             "groupRaceId": 0, "transformSkillNo": YAMI_SKILL},
    "7394": {"raceId": 7394, "orgName": "獭獭漂游·小亚咪", "job": "43-31", "attributes": "26",
             "groupRaceId": 7390, "transformSkillNo": YAMI_SKILL},
    # 皮肤自己的记录没有 transformSkillNo，查本体拿到同一份配置
    "7553": {"raceId": 7553, "orgName": "昆吾皮肤", "job": "42,28-23", "attributes": "23",
             "groupRaceId": 7560, "transformSkillNo": 0},
    "7505": {"raceId": 7505, "orgName": "以撒", "job": "29-21", "attributes": "21",
             "groupRaceId": 0, "transformSkillNo": ELEMENT_SKILL},
}


def formation_code(text):
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


def src_stub():
    return {"dictionary": DICTIONARY, "transform_skills": TRANSFORM_SKILLS, "skills": {}}


# ---------------------------------------------------------------- 1. 官方配置解析

def make_define(skill_id, name, desc, effects, type_no, target_effects=None):
    """合成 `TransformSkillDefine(...)` 调用（与官方 cinit 里的 Call 结构一致）。"""
    return Call(Ref("<作用域>"), "TransformSkillDefine",
                [skill_id, name, desc, "", list(effects), list(target_effects or []), type_no])


def test_配置解析出类型与属性顺序():
    """规格第 2 节：`attributes` 从 `SELF_RACE_TYPE:<n>:SELF:` 解析，**顺序保持配置顺序**（下标即 i）。"""
    data = {
        "507560": make_define(507560, "灵初黑金昆吾幻元技", "将自身变换属性",
                              ["SELF_RACE_TYPE:21:SELF:", "SELF_RACE_TYPE:22:SELF:"], 2),
        "507390": make_define(507390, "灵初亚咪幻元技", "将自身变换属性",
                              ["SELF_RACE_TYPE:21:SELF:", "SELF_RACE_TYPE:22:SELF:", "SELF_RACE_TYPE:23:SELF:",
                               "SELF_RACE_TYPE:24:SELF:", "SELF_RACE_TYPE:25:SELF:", "SELF_RACE_TYPE:28:SELF:"], 2),
        "507394": make_define(507394, "灵初亚咪幻元技", "将自身变换属性",
                              ["SELF_RACE_TYPE:21:SELF:", "SELF_RACE_TYPE:22:SELF:", "SELF_RACE_TYPE:23:SELF:",
                               "SELF_RACE_TYPE:24:SELF:", "SELF_RACE_TYPE:25:SELF:", "SELF_RACE_TYPE:27:SELF:",
                               "SELF_RACE_TYPE:28:SELF:"], 2),
        "507006": make_define(507006, "灵初王者以撒转化技", "将一只精灵变为神灵",
                              ["ARR_RACE_TYPE:26:ALL:"], 0),
        "506496": make_define(506496, "灵初王者元素技", "赋予一只精灵特殊能力", ["ENERGIZE::ALL:"], 1),
    }
    rows = parse_transform_table(data)
    assert rows[507560]["type"] == 2 and rows[507560]["attributes"] == [21, 22]
    assert rows[507390]["attributes"] == [21, 22, 23, 24, 25, 28]
    # 同一份配置的第二条（137394 用）多一个神无极 27，顺序与下标都要保持原样
    assert rows[507394]["attributes"] == [21, 22, 23, 24, 25, 27, 28]
    # 元素技的 ARR_RACE_TYPE 不是幻元技，不能解析成属性列表
    assert rows[507006]["type"] == 0 and rows[507006]["attributes"] == []
    assert rows[506496]["type"] == 1 and rows[506496]["attributes"] == []
    assert rows[507560]["name"] == "灵初黑金昆吾幻元技"
    assert rows[507560]["effects"] == ["SELF_RACE_TYPE:21:SELF:", "SELF_RACE_TYPE:22:SELF:"]


def test_配置解析不接受结构不认识的行():
    """结构不认识的行走 `continue`，一行都解析不出时抛错（不得回退写死的表）。"""
    from aoqi_sim.transform import TransformConfigError
    with pytest.raises(TransformConfigError):
        parse_transform_table({"1": "不是 Define", "2": Call(Ref("<作用域>"), "TransformSkillDefine", [1])})
    rows = parse_transform_table({"1": "不是 Define",
                                  "507560": make_define(507560, "名", "说明", ["SELF_RACE_TYPE:21:SELF:"], 2)})
    assert list(rows) == [507560]


def test_资源缺失或解析失败只记降级不回退写死的表(monkeypatch, caplog):
    """规格第 2 节：资源缺失/解析失败只记 warning，`transform_skills` 为空，功能照常。"""
    import logging

    import aoqi_sim.transform as transform_mod
    from aoqi_sim.transform import load_transform_skills

    notes = []
    with caplog.at_level(logging.WARNING):
        assert load_transform_skills({}, notes) is None                 # 资源缺失
    assert notes[0]["status"] == "资源缺失" and "formationservice" in caplog.text

    notes2 = []

    def boom(_swf, _constants=None):
        raise ValueError("坏资源")

    monkeypatch.setattr(transform_mod, "extract_transform_skills", boom)
    with caplog.at_level(logging.WARNING):
        assert load_transform_skills({"formationservice": b"x"}, notes2) is None
    assert notes2[0]["status"] == "解析失败" and "坏资源" in notes2[0]["reason"]

    notes3 = []
    monkeypatch.setattr(transform_mod, "extract_transform_skills",
                        lambda _swf, _constants=None: TRANSFORM_SKILLS)
    loaded = load_transform_skills({"formationservice": b"x"}, notes3)
    assert loaded == TRANSFORM_SKILLS and notes3[0] == {"status": "已提取", "reason": None, "rows": 4}


def test_load_sources接入transform_skills并在缺表时降级(monkeypatch):
    """`sources.load_sources` 把配置表写进 `src["transform_skills"]`；缺表时是 None。"""
    import aoqi_sim.sources as sources
    import aoqi_sim.transform as transform_mod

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
    # formationservice 已登记进 NEEDED 与 sources.KEYS（资源层接线）
    from aoqi_client.resources import NEEDED
    assert NEEDED["formationservice"] == "formation/formationservice"
    assert "formationservice" in sources.KEYS

    files = {key: b"" for key in sources.KEYS}
    assert sources.load_sources(files)["transform_skills"] is None       # 空资源 → 降级为 None
    seen = []

    def loader(_swf, constants=None):
        seen.append(constants)
        return TRANSFORM_SKILLS

    monkeypatch.setattr(transform_mod, "extract_transform_skills", loader)
    assert sources.load_sources(files)["transform_skills"] == TRANSFORM_SKILLS
    # 必须用**既有**的 `sources.class_constants`（规格第 2 节），不是另写一套常量求值
    assert seen and seen[0] is sources.class_constants


# ---------------------------------------------------------------- 2. 纯函数

def test_按图鉴_transformSkillNo_找幻元技():
    """幻元技持有者一律按图鉴 `transformSkillNo` 判定；皮肤自己的记录优先，缺失再看本体。"""
    src = src_stub()
    assert self_element_skill_no(src, 7560) == KHUNWU_SKILL
    assert self_element_skill_of(src, 7560)["attributes"] == [21, 22]
    # 皮肤：自己的记录没有（0），沿 groupRaceId 找到本体 7560 的同一份配置
    assert self_element_skill_no(src, 7553) == KHUNWU_SKILL
    # 没有幻元技的精灵返回 None，不猜
    assert self_element_skill_of(src, 7505) is None and self_element_skill_no(src, 7505) is None
    assert self_element_skill_of(src, 99001) is None
    # 配置表缺失时不猜（降级为 None，不回退写死的表）
    assert self_element_skill_of({"dictionary": DICTIONARY}, 7560) is None


def test_配置里不是幻元技的技能号不认():
    """7552 的图鉴 transformSkillNo 写 507552，但合成配置里没有它 → None（不能凭编号猜类型）。"""
    src = src_stub()
    assert self_element_skill_of(src, 7552) is None
    assert self_element_skill_of(src, 7505) is None


def test_下标换算与越界():
    src = src_stub()
    assert self_element_attribute(src, KHUNWU_SKILL, 0) == 21
    assert self_element_attribute(src, KHUNWU_SKILL, 1) == 22
    assert self_element_attribute(src, KHUNWU_SKILL, 2) is None       # 越界
    assert self_element_attribute(src, KHUNWU_SKILL, -1) is None
    assert self_element_attribute(src, YAMI_SKILL, 5) == 28
    # 元素技不是幻元技，不能按下标取属性
    assert self_element_attribute(src, ELEMENT_SKILL, 0) is None
    # 类型判定：只有配置里 type == 2 的才算幻元技
    assert transform_type(src, KHUNWU_SKILL) == SELF_ELEMENT_SKILL
    assert transform_type(src, ELEMENT_SKILL) == 0
    assert transform_type(src, 999999) is None
    assert self_element_skill_ids(src) == {KHUNWU_SKILL, YAMI_SKILL}


# ---------------------------------------------------------------- 3. _apply_formation_code

def unit(uid, team, race, slot, element="23", fighter_id=None):
    return {"uid": uid, "team": team, "race_id": race, "base_race_id": race, "slot": slot,
            "element": element, "name": "单位%s" % uid, "plugins": [],
            "fighter_id": fighter_id if fighter_id is not None else slot}


def run_code(text, units, warnings=None):
    warnings = warnings if warnings is not None else []
    decoded = __import__("aoqi_client.formation_code", fromlist=["decode"]).decode(formation_code(text))
    return _apply_formation_code(src_stub(), formation_code(text), decoded, units, warnings), warnings


@pytest.mark.parametrize("index, element", [(0, "21"), (1, "22")])
def test_昆吾式两选一(index, element):
    """`{"i": 507560, "s": [{"p": 0, "i": index}]}` → 昆吾开战属性变成所选属性。"""
    caster = unit("0:1", 0, 7560, 0)
    result, warnings = run_code(
        "{v0ps[{p0r7560}]sc{ts{s[{s[{p0i%d}]i507560}]}}}" % index, [caster])
    assert caster["element"] == element
    assert result["formation_code"]["self_element_skills"] == [
        {"skill_id": KHUNWU_SKILL, "name": "灵初黑金昆吾幻元技", "caster_uid": "0:1",
         "index": index, "element": element}]
    assert result["formation_code"]["element_transforms"] == [{"uid": "0:1", "element": element}]
    assert warnings == []


@pytest.mark.parametrize("index, element", [(0, "21"), (1, "22"), (2, "23"), (3, "24"), (4, "25"), (5, "28")])
def test_亚咪式六选一(index, element):
    caster = unit("0:1", 0, 7390, 0, element="26")
    result, warnings = run_code(
        "{v0ps[{p0r7390}]sc{ts{s[{s[{p0i%d}]i507390}]}}}" % index, [caster])
    assert caster["element"] == element
    assert result["formation_code"]["self_element_skills"][0]["index"] == index
    assert warnings == []


def test_下标越界不改属性并警告():
    caster = unit("0:1", 0, 7560, 0)
    result, warnings = run_code("{v0ps[{p0r7560}]sc{ts{s[{s[{p0i2}]i507560}]}}}", [caster])
    assert caster["element"] == "23"                                   # 原属性不变
    assert result["formation_code"].get("self_element_skills") in (None, [])
    assert any("幻元技 507560 所选属性下标 2 不在配置列表里" in w for w in warnings), warnings


def test_施放者不是持有者时警告且不改属性():
    """0 号格放的是 7505（不持有幻元技），却写了 507560 → 中文警告并跳过。"""
    caster = unit("0:1", 0, 7505, 0, element="21")
    result, warnings = run_code("{v0ps[{p0r7505}]sc{ts{s[{s[{p0i0}]i507560}]}}}", [caster])
    assert caster["element"] == "21"
    assert result["formation_code"].get("self_element_skills") in (None, [])
    assert any("幻元技 507560 的施放者 0 号格不是持有该幻元技的精灵" in w for w in warnings), warnings


def test_施放者格没有单位时警告():
    caster = unit("0:1", 0, 7560, 4)
    _result, warnings = run_code("{v0ps[{p4r7560}]sc{ts{s[{s[{p0i0}]i507560}]}}}", [caster])
    assert caster["element"] == "23"
    assert any("幻元技 507560 的施放者 0 号格对应不上本方单位" in w for w in warnings), warnings


def test_只有幻元技没有元素技():
    """只有幻元技时也要能改属性（旧的「只取 tsd 第一段」写法会整体跳过）。"""
    caster = unit("0:1", 0, 7560, 0)
    result, warnings = run_code("{v0ps[{p0r7560}]sc{ts{s[{s[{p0i1}]i507560}]}}}", [caster])
    assert caster["element"] == "22"
    assert result["formation_code"]["element_skills"] == []      # 元素技列表为空
    assert result["formation_code"]["self_element_skills"][0]["element"] == "22"
    assert warnings == []


def test_元素技与幻元技同指一只以后出现的那条为准并警告():
    """幻元技在前、元素技在后 → 元素技为准；两条都写同一只，且要有中文警告。"""
    caster = unit("0:1", 0, 7505, 0, element="21")
    # 元素技施放者 507006 的 source_base 是 500000+6（代码里按 skill_id - 500000 找同号本体），
    # 这里只关心目标与幻元技施放者同格；幻元技持有者用 7560，元素技目标也写 0 号格。
    units = [unit("0:1", 0, 7560, 0), unit("0:2", 0, 7505, 1, element="21")]
    _result, warnings = run_code(
        "{v0ps[{p0r7560}{p1r7505}]sc{ts{s[{s[{p0i1}]i507560}{s[{p0i0}]i507006}]}}}", units)
    assert units[0]["element"] == "26"                        # 元素技后出现 → 以它为准
    assert any("同一精灵不能同时被元素技与幻元技改属性" in w for w in warnings), warnings


def test_元素技在前幻元技在后以幻元技为准():
    caster = unit("0:1", 0, 7560, 0, element="23")
    _result, warnings = run_code(
        "{v0ps[{p0r7560}]sc{ts{s[{s[{p0i0}]i507006}{s[{p0i1}]i507560}]}}}", [caster])
    assert caster["element"] == "22"                          # 后出现的幻元技为准
    assert any("同一精灵不能同时被元素技与幻元技改属性" in w for w in warnings), warnings


def test_幻元师改成元素技属性后吃到元素活化():
    """两遍结算：先把属性改成 26 神灵，再按**最终属性**挂[元素活化]（旧写法边读边挂会漏掉）。"""
    from aoqi_sim.engine import Engine
    from aoqi_sim.plugins import load_dir
    caster = unit("0:1", 0, 7560, 0, element="23")
    element_caster = unit("0:2", 0, 507006, 1, element="21")   # 元素技施放者（本体 6）
    result, _warnings = run_code(
        "{v0ps[{p0r7560}{p1r7505}]sc{ts{s[{s[{p0i0}]i507006}]}}}",
        [caster, element_caster])
    assert caster["element"] == "26"
    plugin_ids = [p["id"] for p in caster["plugins"] if isinstance(p, dict)]
    assert "元素技:507006:0:1" in plugin_ids, plugin_ids
    assert result["formation_code"]["element_transform_note"].startswith("先结算全部改属性")


def test_元素技改动后再挂元素活化仍然生效():
    """元素技把目标改成 26 后，26 的匹配单位（含刚改的这只）都要挂[元素活化]。"""
    target = unit("0:1", 0, 7505, 0, element="21")
    other = unit("0:2", 0, 7001, 1, element="26")
    _result, _warnings = run_code("{v0ps[{p0r7505}{p1r7001}]sc{ts{s[{s[{p0i0}]i507006}]}}}", [target, other])
    assert target["element"] == "26"
    for u in (target, other):
        assert any(isinstance(p, dict) and p["id"] == "元素技:507006:%s" % u["uid"] for p in u["plugins"]), u
    assert ELEMENT_SKILLS[ELEMENT_SKILL]["element"] == "26"


# ---------------------------------------------------------------- 4. 对手 tsd

def opponent(tsd, records, ps="1317#0#0#0#0#0#0#0#0"):
    return {"uid": 77, "name": "合成对手", "cf": {"ps": ps, "hs": 0, "pcs": 0, "tsd": tsd, "addpi": 0},
            "records": {r["id"]: r for r in records}}


def opp_record(iid, race, **extra):
    record = {"id": iid, "r": race, "lv": 120, "ip": "120#0#0#0#0#0#0#120#100#100#100#100",
              "shenjue": "1042#1#12|8:7", "sgs": "66:8:66", "astrolabe": "", "badge": "",
              "ns": 100000 + race, "us": 200000 + race, "sepi": -1, "cepi": -1, "srpi": -1}
    record.update(extra)
    return record


def opp_src():
    """对手阵容桩：在 `tests.sim.test_lineup.opp_src` 上补 7560/7505 的图鉴与基础数据。"""
    import copy

    from tests.sim.test_lineup import opp_src as base_opp_src
    src = base_opp_src()
    src["dictionary"]["7560"] = {"raceId": 7560, "groupRaceId": 0, "attributes": "23", "job": "42,28-23",
                                 "orgName": "[灵初]创始开初·昆吾", "norSkillNo": 0, "ultSkillNo": 0,
                                 "legendSkillNo": None, "transformSkillNo": KHUNWU_SKILL}
    src["dictionary"]["7505"] = {"raceId": 7505, "groupRaceId": 0, "attributes": "21", "job": "29-21",
                                 "orgName": "以撒", "norSkillNo": 0, "ultSkillNo": 0,
                                 "legendSkillNo": None, "transformSkillNo": 0}
    src["base"][7560] = copy.deepcopy(src["base"][6982])
    src["base"][7505] = copy.deepcopy(src["base"][6982])
    src["transform_skills"] = TRANSFORM_SKILLS
    return src


def test_对手_tsd_第一段为空时幻元技照常生效():
    """规格 3.2 的真实数值：`cf.tsd = "$507560&1317:0"`，`cl[1].id = 1317`、`r = 7560`、`rt = 23`。

    旧实现把 `"$507560&…"` 的第一段（空）当成技能号 → 整体跳过；现在按 `$` 拆段、空段跳过。
    """
    opp = opponent("$507560&1317:0", [opp_record(1317, 7560, rt="23")],
                   ps="1317#0#0#0#0#0#0#0#0")
    _formation, units, _progressions, extra, warnings = lineup_from_opponent(opp_src(), opp)
    khunwu = next(u for u in units if u["uid"] == "1:1317")
    assert khunwu["element"] == "21", (khunwu["element"], warnings)      # 下标 0 → 21 神草
    assert extra["self_element"] == {"skill_id": 507560, "instance_id": 1317, "caster_uid": "1:1317",
                                     "index": 0, "element": "21"}
    assert extra["element_skill"] is None                                # 没有元素技段


def test_对手_tsd_只有元素技时行为不变():
    """`"507006&1317:0"`：类型 0 走既有元素技分支，键仍是阵容里的精灵 id。

    两遍口径与阵型代码一致：`lineup_from_opponent` 里先改属性（26 神灵），`pvp_input` 装配后再挂[元素活化]。
    """
    opp = opponent("507006&1317:0", [opp_record(1317, 7505)], ps="1317#0#0#0#0#0#0#0#0")
    _formation, units, _p, extra, warnings = lineup_from_opponent(opp_src(), opp)
    assert extra["element_skill"] == (507006, "1:1317")
    assert extra["self_element"] is None
    khunwu = next(u for u in units if u["uid"] == "1:1317")
    assert khunwu["element"] == "26"                     # 元素技段改的就是这只（507006 → 神灵）
    assert warnings == []
    # [元素活化] 不在这里挂（第二遍在 pvp_input 装配后按最终属性挂）
    assert not [p for p in khunwu["plugins"] if isinstance(p, dict) and str(p.get("id", "")).startswith("元素技:")]


def test_PVP敌方元素技两遍结算挂上元素活化():
    """整条 PVP 链路：敌方元素技段先改属性（第一遍），装配后按最终属性挂[元素活化]（第二遍）。"""
    from aoqi_sim import lineup
    from tests.sim.test_lineup import opp_src as base_opp_src
    from tests.sim.test_inputs import CODE, ROSTER, formation_src

    src = formation_src()
    base = base_opp_src()
    src.update({k: v for k, v in base.items() if k not in ("dictionary", "skills")})
    src["dictionary"] = dict(src["dictionary"], **base["dictionary"])
    src["base"][7505] = src["base"][6982]
    src["transform_skills"] = TRANSFORM_SKILLS
    presets = {"排位赛": {"id": "排位赛", "name": "排位赛", "kind": "pvp", "status": "待验证",
                         "scene": {"lineup": "6+1", "pvp": True}}}
    opp = opponent("507006&1317:0", [opp_record(1317, 7505)], ps="1317#0#0#0#0#0#0#0#0")
    inp, _warnings, _formation = lineup.pvp_input(src, CODE, ROSTER, opp, "排位赛", presets, {})
    enemy = next(u for u in inp["units"] if u["team"] == 1)
    assert enemy["element"] == "26"
    assert any(isinstance(p, dict) and p["id"] == "元素技:507006:%s" % enemy["uid"]
               for p in enemy["plugins"]), enemy["plugins"]


def test_对手_tsd_两段都有时各自生效():
    """`"507006&1317:0$507560&1391:1"`：元素技段给目标、幻元技段改施放者自己。"""
    opp = opponent("507006&1317:0$507560&1391:1",
                   [opp_record(1317, 7505), opp_record(1391, 7560, rt="23")],
                   ps="1317#0#0#0#0#0#0#0#1391")
    _formation, units, _p, extra, _warnings = lineup_from_opponent(opp_src(), opp)
    assert extra["element_skill"] == (507006, "1:1317")
    assert extra["self_element"]["element"] == "22" and extra["self_element"]["index"] == 1
    assert next(u for u in units if u["uid"] == "1:1391")["element"] == "22"


def test_对手_tsd_键不在阵容里时警告且不改属性():
    opp = opponent("$507560&9999:0", [opp_record(1317, 7560, rt="23")],
                   ps="1317#0#0#0#0#0#0#0#0")
    _formation, units, _p, extra, warnings = lineup_from_opponent(opp_src(), opp)
    assert next(u for u in units if u["uid"] == "1:1317")["element"] == "23"
    assert extra["self_element"] is None
    assert any("对手幻元技 507560 的精灵实例 9999 不在阵容里，未改属性" in w for w in warnings), warnings


def test_对手_tsd_下标越界时警告():
    opp = opponent("$507560&1317:2", [opp_record(1317, 7560, rt="23")],
                   ps="1317#0#0#0#0#0#0#0#0")
    _formation, units, _p, extra, warnings = lineup_from_opponent(opp_src(), opp)
    assert next(u for u in units if u["uid"] == "1:1317")["element"] == "23"
    assert extra["self_element"] is None
    assert any("幻元技 507560 所选属性下标 2 不在配置列表里" in w for w in warnings), warnings


# ---------------------------------------------------------------- 5. 后端校验（拒绝式）

def validate_src():
    """`validate_side` 用的 src：只要图鉴与官方转换技配置（不建面板）。"""
    return {"dictionary": DICTIONARY, "transform_skills": TRANSFORM_SKILLS, "skills": {}}


def ts_side(ps, ts):
    return {"formation": {"ps": ps, "sc": {"ts": ts} if ts else {}}, "extras": {}, "affix": 0,
            "scene_plugins_off": [], "scene_plugins_add": [], "pvp": None}


def test_校验拒绝施放者不是持有者():
    from aoqi_sim.lineup import validate_side
    side = ts_side([{"p": 0, "r": 7505}], {"s": [{"i": 507560, "s": [{"p": 0, "i": 0}]}]})
    errors = validate_side(validate_src(), side, 0)
    assert any("幻元技 507560 的施放者 1 号格不是持有该幻元技的精灵" in e for e in errors), errors


def test_校验拒绝下标越界():
    from aoqi_sim.lineup import validate_side
    side = ts_side([{"p": 0, "r": 7560}], {"s": [{"i": 507560, "s": [{"p": 0, "i": 2}]}]})
    errors = validate_side(validate_src(), side, 0)
    assert any("幻元技 507560 所选属性下标 2 不在配置列表里" in e for e in errors), errors


def test_校验拒绝元素技与幻元技同指一只():
    from aoqi_sim.lineup import validate_side
    side = ts_side([{"p": 0, "r": 7560}], {"s": [{"i": 507006, "s": [{"p": 0, "i": 0}]},
                                                  {"i": 507560, "s": [{"p": 0, "i": 0}]}]})
    errors = validate_side(validate_src(), side, 0)
    assert any("同一精灵不能同时被元素技与幻元技改属性" in e for e in errors), errors


def test_校验接受合法的幻元技条目():
    from aoqi_sim.lineup import validate_side
    side = ts_side([{"p": 0, "r": 7560}, {"p": 4, "r": 7505}],
                   {"s": [{"i": 507006, "s": [{"p": 4, "i": 0}]},
                          {"i": 507560, "s": [{"p": 0, "i": 1}]}]})
    assert validate_side(validate_src(), side, 0) == []


def test_校验也认皮肤自己的幻元技():
    """7553 是昆吾皮肤（自己的 transformSkillNo 为 0），按 groupRaceId 找回本体的 507560。"""
    from aoqi_sim.lineup import validate_side
    side = ts_side([{"p": 0, "r": 7553}], {"s": [{"i": 507560, "s": [{"p": 0, "i": 0}]}]})
    assert validate_side(validate_src(), side, 0) == []


def test_PVP_我方阵型代码里的幻元技也走拒绝式校验():
    """`_validate_decoded_formation` 按**实际背包实例**的 raceId 校验施放者。"""
    import base64

    from aoqi_sim.lineup import _validate_decoded_formation
    from tests.sim.test_inputs import ROSTER, formation_src

    src = formation_src()
    shared = src["dictionary"]                          # test_inputs.DICTIONARY 是模块级共享字典
    src["dictionary"] = dict(shared)                    # 复制一层，避免污染其他测试
    src["dictionary"]["7560"] = dict(DICTIONARY["7560"])
    src["transform_skills"] = TRANSFORM_SKILLS
    roster = dict(ROSTER, pets=list(ROSTER["pets"]) + [{"instance_id": 9, "race_id": 7560, "name": "昆吾",
                                                        "power": 5, "hp": 1, "speed": 1, "raw": {}}])
    good = base64.b64encode(b"{ps[{p0r7560}]sc{ts{s[{s[{p0i1}]i507560}]}}}").decode("ascii")
    assert _validate_decoded_formation(src, "AQ" + good + "LEGEND", roster) == []
    # 施放者换成不持有幻元技的 7505 → 拒绝
    src["dictionary"]["7505"] = dict(shared["7505"], transformSkillNo=0)
    bad = base64.b64encode(b"{ps[{p0r7505}]sc{ts{s[{s[{p0i0}]i507560}]}}}").decode("ascii")
    errors = _validate_decoded_formation(src, "AQ" + bad + "LEGEND", roster)
    assert any("不是持有该幻元技的精灵" in e for e in errors), errors


def test_从阵型代码装配到单位属性整条链路():
    """`from_formation` 走 `_apply_formation_code`：代码里的幻元技条目真的改到构建出的单位属性。"""
    from aoqi_sim.inputs import from_formation
    from tests.sim.test_inputs import ROSTER, formation_src

    src = formation_src()
    src["dictionary"] = dict(src["dictionary"])
    src["dictionary"]["7560"] = dict(DICTIONARY["7560"])
    src["transform_skills"] = TRANSFORM_SKILLS
    roster = dict(ROSTER, pets=list(ROSTER["pets"]) + [{"instance_id": 9, "race_id": 7560, "name": "昆吾",
                                                        "power": 5, "hp": 1, "speed": 1,
                                                        "raw": {"sgs": "66:8:66", "badge": "",
                                                                "astrolabe": "", "ns": 1, "us": "2"}}])
    for index, element in ((0, "21"), (1, "22")):
        code = "AQ" + base64.b64encode(
            ("{ps[{p0r7560}]sc{ts{s[{s[{p0i%d}]i507560}]}}}" % index).encode("ascii")).decode("ascii") + "LEGEND"
        inp, _warnings = from_formation(src, code, roster, {"units": []})
        unit = next(u for u in inp["units"] if u["team"] == 0)
        assert unit["element"] == element, (index, unit["element"])
        assert inp["sources"]["formation_code"]["self_element_skills"] == [
            {"skill_id": KHUNWU_SKILL, "name": "灵初黑金昆吾幻元技", "caster_uid": unit["uid"],
             "index": index, "element": element}]


def test_from_report敌方元素技按最终属性挂元素活化():
    """布阵 / 对手 `tsd` 的元素技段：战报属性已是最终值，只按它挂[元素活化]（不再改属性）。

    507148（灵初王者龙炎转化技）把目标变成 23 神火；战报 `cts[].attr` 已经是 23。
    """
    from aoqi_sim.inputs import from_report
    src = {"dictionary": {
        "9000": {"raceId": 9000, "orgName": "敌人", "job": "31", "attributes": "23",
                 "groupRaceId": 0, "transformSkillNo": 0},
    }, "skills": {}, "transform_skills": TRANSFORM_SKILLS,
        "cfg": {}, "base": {}, "gift_names": {}, "equip_names": {}, "star_plans": {}, "stage_plans": {}}
    battle = {"battle_id": 2, "raw": {"or": {"team": [{"id": 0, "players": [{"hs": 0}]},
                                                        {"id": 1, "players": [{"hs": 0}]}]}},
              "fighters": [{"team_id": 1, "fighter_id": 9000, "race_id": 9000, "name": "敌人",
                            "hp": 100.0, "max_hp": 100.0, "vigour": 50, "position": {"x": 0, "y": 0},
                            "raw": {"attr": "23", "nskill": 0, "uskills": "0", "shp": 0.0}}]}
    opponent_msg = {"uid": 5, "name": "对手", "cf": {"tsd": "507148&9000:0"}, "records": {}}
    inp, warnings = from_report(src, battle, {}, opponent=opponent_msg)
    enemy = next(u for u in inp["units"] if u["team"] == 1)
    assert enemy["element"] == "23"                                   # 战报属性照旧用，不二次变换
    assert any(isinstance(p, dict) and p["id"] == "元素技:507148:%s" % enemy["uid"]
               for p in enemy["plugins"]), enemy["plugins"]
    assert inp["sources"]["opponent"]["element_skill"] == 507148
    assert not any("507148" in w for w in warnings), warnings


def test_from_report敌方幻元技改开战属性并记元数据():
    """布阵 / 对手 `tsd` 的幻元技段：键是精灵实例 id（战报 fighter_id = 布阵 pets[].id）。"""
    from aoqi_sim.inputs import from_report
    src = {"dictionary": {
        "7560": {"raceId": 7560, "orgName": "[灵初]创始开初·昆吾", "job": "42,28-23", "attributes": "23",
                 "groupRaceId": 0, "transformSkillNo": KHUNWU_SKILL},
        "9000": {"raceId": 9000, "orgName": "队友", "job": "31", "attributes": "21",
                 "groupRaceId": 0, "transformSkillNo": 0},
    }, "skills": {}, "transform_skills": TRANSFORM_SKILLS,
        "cfg": {}, "base": {}, "gift_names": {}, "equip_names": {}, "star_plans": {}, "stage_plans": {}}
    battle = {"battle_id": 3, "raw": {"or": {"team": [{"id": 0, "players": [{"hs": 0}]},
                                                        {"id": 1, "players": [{"hs": 0}]}]}},
              "fighters": [{"team_id": 1, "fighter_id": 7560, "race_id": 7560, "name": "昆吾",
                            "hp": 100.0, "max_hp": 100.0, "vigour": 50, "position": {"x": 0, "y": 0},
                            "raw": {"attr": "21", "nskill": 0, "uskills": "0", "shp": 0.0}},
                           {"team_id": 1, "fighter_id": 9000, "race_id": 9000, "name": "队友",
                            "hp": 100.0, "max_hp": 100.0, "vigour": 50, "position": {"x": 1, "y": 0},
                            "raw": {"attr": "21", "nskill": 0, "uskills": "0", "shp": 0.0}}]}
    opponent_msg = {"uid": 5, "name": "对手", "cf": {"tsd": "$507560&7560:0"}, "records": {}}
    inp, _warnings = from_report(src, battle, {}, opponent=opponent_msg)
    khunwu = next(u for u in inp["units"] if u["fighter_id"] == 7560)
    assert khunwu["element"] == "21"                                  # 下标 0 → 21 神草（原来是 23）
    assert inp["sources"]["enemy_transform"]["self_element_skills"] == [
        {"skill_id": KHUNWU_SKILL, "name": "灵初黑金昆吾幻元技", "caster_uid": "1:7560",
         "index": 0, "element": "21"}]
    # 战报属性 21 ≠ 图鉴属性 23，且 21 在该幻元技的可选列表里 → 观察诊断同时记一条（只记录）
    assert inp["sources"]["self_element_observed"] == [
        {"uid": "1:7560", "skill_id": KHUNWU_SKILL, "from": "23", "to": "21", "index": 0,
         "source_ambiguous": False,
         "note": "观察诊断：战报属性已是幻元技变换后的属性，重放不据此再改一次"}]


# ---------------------------------------------------------------- 8. 前端接线（源码级，与既有 UI 回归测试同口径）

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read(*parts):
    import io
    with io.open(os.path.join(ROOT, *parts), encoding="utf-8") as stream:
        return stream.read()


def test_编辑器幻元技控件接线():
    """规格第 4 节的接线：候选来自 catalog、类型判定用后端集合、互斥走 changeTransform。"""
    source = _read("web", "js", "sim", "editor.js")
    assert "第一版不做" not in source, "幻元技还是「第一版不做」占位"
    # 候选：catalog 的 self_element_skill；没有候选时给中文说明并禁用
    assert "self_element_skill" in source and "本方没有幻元师" in source
    # 类型判定用后端给的 self_skills 技能号集合（前端不写死编号）
    assert "options.self_skills" in source and "selfSkillIds" in source
    assert "507560" not in source and "507552" not in source, "前端写死了幻元技编号"
    # 读写都用带集合的签名；互斥清另一条
    assert "S.setSelfElementSkill(" in source and "S.selfElementSkillOf(" in source
    assert "S.setElementSkillTarget(" in source and "selfSkillIds" in source
    assert "changeTransform(" in source and "同一精灵不能同时被元素技与幻元技改属性" in source


def test_侧边纯函数与自检页接线():
    source = _read("web", "js", "sim", "side.js")
    for name in ("setSelfElementSkill", "selfElementSkillOf", "setSelfElementIndex"):
        assert "export function %s(" % name in source, "side.js 缺少 %s" % name
    assert "元素技/赋能技条目（只有一条；`setElementSkill` 只替换这一条，保留幻元技条目）" in source
    # 阵型加成/位置引用沿用既有函数（幻元技的 p 是施放者格）
    assert "function remapPositionRefs" in source and "function clearPositionRefs" in source
    selftest = _read("web", "js", "sim", "side.selftest.html")
    assert '{ key: "幻元师", codes: [42, 43] }' in selftest, "自检页分组数据没改成 42/43"
    assert '{ key: "元素师", codes: [19, 20] }' in selftest


def test_对手幻元技摘要接到前端():
    """`extra.self_element` 由后端给出，PVP 敌方卡片显示「幻元：神草」。"""
    source = _read("web", "js", "sim", "pvp.js")
    assert "self_element" in source and "幻元：" in source
    assert "ELEMENTS" in source, "属性编号要翻成中文全称"


# ---------------------------------------------------------------- 6. 后端接口

class _Sim(object):
    """`_element_skills` 与 `_catalog_row` 只需要 `src()`。"""

    def __init__(self, src):
        self._src = src

    def src(self):
        return self._src


def api_src():
    src = validate_src()
    src["skills"] = {"507006": {"name": "灵初王者以撒转化技"}}
    src["job_types"] = {"42": {"nm": "物理幻元师", "type": "3"}, "43": {"nm": "魔法幻元师", "type": "4"},
                        "28": {"nm": "物理神通灵师", "type": "3"}, "23": {"nm": "物理神平衡", "type": "3"}}
    return src


def test_接口返回幻元技选项与属性下标():
    from aoqi_sim.webserver import _element_skills
    out = _element_skills(_Sim(api_src()))
    assert any(s["id"] == 507006 for s in out["skills"])            # 旧字段不动
    self_skills = {s["id"]: s for s in out["self_skills"]}
    assert set(self_skills) == {KHUNWU_SKILL, YAMI_SKILL}           # 类型 2 的才有
    khunwu = self_skills[KHUNWU_SKILL]
    assert khunwu["name"] == "灵初黑金昆吾幻元技"
    assert khunwu["attributes"] == [{"index": 0, "element": "21", "name": "神草"},
                                    {"index": 1, "element": "22", "name": "神水"}]
    # holders 是**本体** raceId（皮肤 7564/7553 归到 7560）；7394 归到 7390
    assert khunwu["holders"] == [7560]
    assert self_skills[YAMI_SKILL]["holders"] == [7390]
    # 配置缺失时不回退写死的表
    empty = _element_skills(_Sim({"dictionary": DICTIONARY, "skills": {}}))
    assert empty["self_skills"] == []


def test_图鉴条目带幻元技技能号():
    from aoqi_sim import webserver
    from aoqi_sim import scheme as scheme_mod
    src = api_src()
    src["ideals"] = {"PET_CONFIGS": {}}
    src["dictionary"] = dict(DICTIONARY)
    row = webserver._catalog_row(src, 7560, None, src["job_types"], {}, src["dictionary"], scheme_mod)
    assert row["self_element_skill"] == KHUNWU_SKILL
    assert row["special_names"] == ["幻元师", "神通灵师"]
    # 皮肤也带（自己的记录没有时看本体）；没有幻元技的精灵是 None
    skin = webserver._catalog_row(src, 7553, None, src["job_types"], {}, src["dictionary"], scheme_mod)
    assert skin["self_element_skill"] == KHUNWU_SKILL
    plain = webserver._catalog_row(src, 7505, None, src["job_types"], {}, src["dictionary"], scheme_mod)
    assert plain["self_element_skill"] is None


# ---------------------------------------------------------------- 7. from-report 观察诊断
def test_from_report记录幻元技观察诊断但不二次改属性():
    """规格 0.4：战报 `cts[].attr` 已经是最终属性，只记诊断、不再按幻元技改一次。

    数值照规格表抄（7541 图鉴 25 神光、战报 24 神暗 → 黑金诺雅 507471 下标 0）。
    """
    src = {"dictionary": {
        "7541": {"raceId": 7541, "orgName": "沁柠留夏·诺雅", "job": "43,38-33", "attributes": "25",
                 "groupRaceId": 7471, "transformSkillNo": 507471},
        "7471": {"raceId": 7471, "orgName": "[灵初]日月临曦·诺雅", "job": "43,38-33", "attributes": "25",
                 "groupRaceId": 0, "transformSkillNo": 507471},
        "9000": {"raceId": 9000, "orgName": "敌人", "job": "31", "attributes": "21",
                 "groupRaceId": 0, "transformSkillNo": 0},
    }, "skills": {}, "transform_skills": {
        507471: {"id": 507471, "name": "灵初黑金诺雅幻元技", "desc": "将自身变换属性", "type": 2,
                 "effects": ["SELF_RACE_TYPE:24:SELF:", "SELF_RACE_TYPE:26:SELF:"], "attributes": [24, 26]}},
        "cfg": {}, "base": {}, "gift_names": {}, "equip_names": {}, "star_plans": {}, "stage_plans": {}}
    battle = {"battle_id": 1, "raw": {"or": {"team": [{"id": 0, "players": [{"hs": 0}]},
                                                        {"id": 1, "players": [{"hs": 0}]}]}},
              "fighters": [{"team_id": 0, "fighter_id": 7541, "race_id": 7541, "name": "诺雅",
                            "hp": 100.0, "max_hp": 100.0, "vigour": 50, "position": {"x": 0, "y": 0},
                            "raw": {"attr": "24", "nskill": 0, "uskills": "0", "shp": 0.0}},
                           {"team_id": 1, "fighter_id": 9000, "race_id": 9000, "name": "敌人",
                            "hp": 100.0, "max_hp": 100.0, "vigour": 50, "position": {"x": 0, "y": 1},
                            "raw": {"attr": "21", "nskill": 0, "uskills": "0", "shp": 0.0}}]}
    inp, _warnings = from_report(src, battle, {}, trial=True)
    unit = next(u for u in inp["units"] if u["team"] == 0)
    assert unit["element"] == "24"                                   # 照旧用 cts[].attr，不二次变换
    assert inp["sources"]["self_element_observed"] == [
        {"uid": "0:7541", "skill_id": 507471, "from": "25", "to": "24", "index": 0,
         "source_ambiguous": False,
         "note": "观察诊断：战报属性已是幻元技变换后的属性，重放不据此再改一次"}]
    assert "元素活化" not in [p.get("id") for p in unit["plugins"] if isinstance(p, dict)]


def test_from_report没有幻元技时不写观察诊断():
    from tests.sim.test_inputs import battle as make_battle, src_stub as inputs_src_stub
    inp, _warnings = from_report(inputs_src_stub(), make_battle(), {}, trial=True)
    assert "self_element_observed" not in inp["sources"]
