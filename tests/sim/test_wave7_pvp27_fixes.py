# -*- coding: utf-8 -*-
"""Wave7 专项回归锁（2026-12-02 下午 4 场新 PVP 战报）。

覆盖 506260「王者帝释天元素技」按官方原文补齐：TransformSkillConfig type 0、
效果串 ARR_RACE_TYPE:22:ALL:（属性 22 神水）；第二段「令全阵神水精灵获得元素活化：
伤害提升10%，受伤减少10%」由通用元素技路径给最终属性为神水的单位挂 [元素活化]
（mods 固定值 0.1），不是专属插件路径，因此不会出现「施放者不在场 → 每只匹配单位
各挂一份 → 状态叠多层」。真机证据（bi_44757670354）：1:3090（6584，图鉴属性 25 神光）
开战 attr 已是 22 神水，第一步改属性为铁证；第二步[元素活化]全库战报没有 30368 状态，
故条目/插件 status 保持「待验证」，不升「实战验证」。
"""
import os

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.inputs import (ELEMENT_PLUGIN_SKILLS, ELEMENT_SKILLS, UNMODELED_ELEMENT_SKILLS,
                              _apply_formation_code, element_skill_scope)
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE = os.path.join(ROOT, "cache")


def _transform(skill_id, skill_type, element=None):
    effects = ["ARR_RACE_TYPE:%s:ALL:" % element] if skill_type == 0 else ["ENERGIZE::ALL:"]
    return {"id": skill_id, "name": "转换技%d" % skill_id, "desc": "", "type": skill_type,
            "effects": effects, "attributes": []}


def _src(races, transforms):
    dictionary = {str(race): {"raceId": race, "groupRaceId": race, "orgName": "精灵%d" % race}
                  for race in races}
    return {"dictionary": dictionary, "skills": {}, "transform_skills": transforms, "restraint": {}}


def _unit(team, fid, slot, element="27", hp=10 ** 7, race=None, **extra):
    unit = make_unit(team, fid, slot, hp=hp, **extra)
    unit["element"] = element
    unit["race_id"] = race if race is not None else 1000 + fid
    return unit


def _decoded(ps, skill_id, target_slot):
    return {"ps": [{"p": slot, "r": race} for slot, race in ps],
            "sc": {"ts": {"s": [{"i": skill_id, "s": [{"p": target_slot}]}]}}}


def _ids(unit):
    return [item.get("id") if isinstance(item, dict) else item for item in unit.get("plugins") or ()]


def _begin(units, **scene):
    engine = Engine(make_input(units, **scene), {})
    engine.begin()
    return engine


def test_506260_registered_as_all_scope_water_element_skill():
    """506260 必须登记为「全阵神水」元素技，不是未建模项、也不走专属插件路径。"""
    skill = ELEMENT_SKILLS.get(506260)
    assert skill is not None, "506260（王者帝释天元素技）必须登记在 ELEMENT_SKILLS"
    assert skill["element"] == "22"
    assert element_skill_scope(skill) == "all"
    assert "全阵神水" in skill["target"]
    assert "将一只精灵的属性变为神水" in skill["text"]
    assert "令全阵神水精灵获得元素活化" in skill["text"]
    assert 506260 not in ELEMENT_PLUGIN_SKILLS
    assert 506260 not in UNMODELED_ELEMENT_SKILLS


def test_506260_water_scope_mounts_activation_after_element_change():
    """元素技把 3 号格改成神水后，全阵（含敌阵）最终属性为神水的单位获得[元素活化]。"""
    src = _src([6260, 9001, 9002, 9101, 9102], {506260: _transform(506260, 0, "22")})
    units = [_unit(0, 1, 0, "27", race=6260),          # 施放者本人，不改自身
             _unit(0, 2, 1, "22", race=9001),          # 原本神水
             _unit(0, 3, 3, "25", race=9002),          # 目标：元素技改成神水
             _unit(1, 9, 0, "22", race=9101),          # 敌阵神水：全阵口径也给
             _unit(1, 10, 1, "23", race=9102)]         # 敌阵神火：不给
    warnings = []
    _apply_formation_code(src, "X", _decoded([(0, 6260), (1, 9001), (3, 9002)], 506260, 3),
                          units, warnings, team=0)
    by_uid = {unit["uid"]: unit for unit in units}
    assert by_uid["0:3"]["element"] == "22", "元素技第一步必须把目标改成神水"
    for uid in ("0:2", "0:3", "1:9"):
        assert [pid for pid in _ids(by_uid[uid]) if str(pid).startswith("元素技:506260")], uid
    assert not [pid for pid in _ids(by_uid["0:1"]) if str(pid).startswith("元素技:506260")]
    assert not [pid for pid in _ids(by_uid["1:10"]) if str(pid).startswith("元素技:506260")]

    engine = _begin(units)
    expected = pytest.approx({"伤害提升": 0.1, "受伤减少": 0.1})
    for uid in ("0:2", "0:3", "1:9"):
        assert engine.units[uid].zone_mods()["元素活化"] == expected, uid
    assert "元素活化" not in engine.units["0:1"].zone_mods()
    assert "元素活化" not in engine.units["1:10"].zone_mods()


def test_506260_single_mount_per_unit_never_stacks():
    """施放者不在场时每个神水单位只挂一份，不会把[元素活化]叠成多层。"""
    src = _src([9001, 9002, 9003, 9101], {506260: _transform(506260, 0, "22")})
    units = [_unit(0, 1, 0, "22", race=9001), _unit(0, 2, 1, "22", race=9002),
             _unit(0, 3, 2, "22", race=9003), _unit(1, 9, 0, "23", race=9101)]
    warnings = []
    _apply_formation_code(src, "X", _decoded([(0, 9001), (1, 9002), (2, 9003)], 506260, 1),
                          units, warnings, team=0)
    engine = _begin(units)
    for uid in ("0:1", "0:2", "0:3"):
        assert engine.units[uid].zone_mods()["元素活化"] == pytest.approx(
            {"伤害提升": 0.1, "受伤减少": 0.1}), uid
        mounts = [pid for pid in _ids(engine.units[uid].spec) if str(pid).startswith("元素技:506260")]
        assert len(mounts) == 1, (uid, mounts)


@pytest.mark.skipif(not os.path.isdir(CACHE), reason="没有本地官方资源缓存，跳过原文逐字校验")
def test_506260_matches_official_skill_text():
    """离线官方资源存在时，登记文本与 TransformSkillConfig/skills 的官方原文逐字对齐。"""
    from aoqi_client.resources import Downloader, fetch_all
    from aoqi_sim.sources import KEYS, load_sources

    files = fetch_all(Downloader(CACHE), keys=KEYS).files
    src = load_sources(files)
    official = (src.get("skills") or {}).get("506260") or {}
    transform = (src.get("transform_skills") or {}).get(506260) or {}
    assert official.get("name") == "王者帝释天元素技"
    assert "将一只精灵的属性变为神水" in (official.get("desc") or "").replace("<br>", chr(10))
    assert transform.get("type") == 0
    assert "ARR_RACE_TYPE:22:ALL:" in (transform.get("effects") or [])
    skill = ELEMENT_SKILLS[506260]
    assert skill["element"] == "22"
    for fragment in ("将一只精灵的属性变为神水", "令全阵神水精灵获得元素活化：伤害提升10%，受伤减少10%"):
        assert fragment in skill["text"]
