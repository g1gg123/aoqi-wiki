# -*- coding: utf-8 -*-
"""第五点 Codex 修复复验 R05–R08：星轮基座、元魂许可集合、空槽位置往返、万变颜色。"""
import copy

import pytest

from aoqi_client.panel import progression_props
from aoqi_sim.scheme import scheme_codes, scheme_from_codes, validate_scheme
from tests.client.test_progression import CFG

SRC = {"dictionary": {"6982": {"stargodSlotMaxLevel": 8,
                               "astrolabeDefine": "0|1#357|1#353|1#351|1#355|420",
                               "recBadgeIdStr": "615#403|616#404"}},
       "cfg": CFG, "ideals": {}}
CORE = {"id": 0, "lit": True}
LINK = {"id": 1, "lit": True}


def errors_of(scheme, src=SRC, race=6982):
    return validate_scheme(scheme, src, race, src["cfg"])


def roundtrip(scheme, src=SRC, race=6982):
    codes = scheme_codes(scheme, {})
    back = scheme_from_codes(src, race, codes, src["cfg"])
    return codes, back, validate_scheme(back, src, race, src["cfg"])


# ---------------------------------------------------------------- R05 核心／连结不能堆叠

def test_R05_同段重复核心被拒():
    errors = errors_of({"astrolabe": [[CORE] * 20]})
    assert any("最多 1 个基座" in e for e in errors), errors
    _codes, _back, again = roundtrip({"astrolabe": [[CORE] * 20]})
    assert any("最多 1 个基座" in e for e in again)


def test_R05_同段重复连结被拒():
    errors = errors_of({"astrolabe": [[CORE], [LINK] * 20]})
    assert any("最多 1 个基座" in e for e in errors), errors


def test_R05_核心位置不能再装星灵():
    errors = errors_of({"astrolabe": [[CORE, {"id": 357, "lit": True, "twinkle": True}]]})
    assert errors, errors


def test_R05_合法基座加一个星灵照常通过():
    scheme = {"astrolabe": [[CORE], [LINK, {"id": 357, "lit": True, "twinkle": True}]]}
    assert errors_of(scheme) == []
    props, _w = progression_props(None, None, scheme_codes(scheme, {})["astrolabe"], CFG)
    # 核心 15% + 连结 3% + 亮起星灵 2%，各计一次（R05 复现里 20 个核心曾是 +300%）
    assert props.get("全属性率", 0) == pytest.approx(0.2)


# ---------------------------------------------------------------- R06 推荐 ≠ 许可

def family_cfg():
    """仿真实配置：秩序 461–464 共用激活材料 1406（推荐 461/462，模板 5 装 463/464）。"""
    cfg = copy.deepcopy(CFG)
    for did, name in ((461, "秩序元魂-增伤速度"), (462, "秩序元魂-大攻小防"),
                      (463, "秩序元魂-减伤速度"), (464, "秩序元魂-小攻大防")):
        cfg.badge[did] = {"name": name, "type": 1, "effect": "", "props": "", "levels": {},
                          "material": "4:1406:1"}
    cfg.badge[445] = {"name": "梦梦元魂-增伤速度", "type": 1, "effect": "", "props": "", "levels": {},
                      "material": "4:1402:1"}
    for did, name in ((609, "神速·夯实基础"), (610, "神速·锤炼技巧")):
        cfg.badge[did] = dict(cfg.badge[615], name=name)
    return cfg


def order_src():
    return {"dictionary": {"6855": {"stargodSlotMaxLevel": 8, "recBadgeIdStr": "615#461|616#462"}},
            "cfg": family_cfg(), "ideals": {}}


def test_R06_同激活材料的专属元魂与非推荐通用元魂都合法():
    src = order_src()
    scheme = {"badge": [{"id": 609, "level": 7, "exclusive_id": 463, "exclusive_active": True},
                        {"id": 610, "level": 7, "exclusive_id": 464, "exclusive_active": True}]}
    assert errors_of(scheme, src, 6855) == []
    codes, back, again = roundtrip(scheme, src, 6855)
    assert codes["badge"] == "609:7#463:1|610:7#464:1" and again == []


def test_R06_错误类别重复与别家专属仍拒绝():
    src = order_src()
    assert any("不是该精灵的专属元魂" in e for e in errors_of(
        {"badge": [{"id": 609, "level": 7, "exclusive_id": 445, "exclusive_active": True}]}, src, 6855))
    assert any("不能重复装备" in e for e in errors_of(
        {"badge": [{"id": 609, "level": 7}, {"id": 609, "level": 7}]}, src, 6855))
    assert any("是专属元魂" in e for e in errors_of({"badge": [{"id": 463, "level": 1}]}, src, 6855))
    assert any("是通用元魂" in e for e in errors_of(
        {"badge": [{"id": 609, "level": 7, "exclusive_id": 610}]}, src, 6855))


def test_R06_没有推荐专属的精灵不能装专属():
    src = {"dictionary": {"6639": {"recBadgeIdStr": "615|616"}}, "cfg": family_cfg(), "ideals": {}}
    assert any("没有专属元魂" in e for e in errors_of(
        {"badge": [{"id": 615, "level": 7, "exclusive_id": 463, "exclusive_active": True}]}, src, 6639))


# ---------------------------------------------------------------- R07 空槽位置往返

def test_R07_空首槽元魂往返保持位置():
    scheme = {"badge": [None, {"id": 616, "level": 7, "exclusive_id": 404, "exclusive_active": True}]}
    assert errors_of(scheme) == []
    codes, back, again = roundtrip(scheme)
    assert codes["badge"] == "0:0|616:7#404:1"
    assert back["badge"][0] is None and back["badge"][1]["id"] == 616
    assert again == []


def test_R07_空中槽与全部卸空元魂往返():
    scheme = {"badge": [{"id": 615, "level": 7}, None]}
    codes, back, again = roundtrip(scheme)
    assert codes["badge"] == "615:7" and again == []
    empty = scheme_codes({"badge": []}, {"badge": "615:7"})
    assert empty["badge"] == ""
    back = scheme_from_codes(SRC, 6982, empty, CFG, empty_as_unloaded=True)
    assert back["badge"] == []                             # 另存后仍是「卸空」，不是「沿用基础」


def test_R07_空首段星轮往返保持位置():
    scheme = {"astrolabe": [[], [LINK, {"id": 357, "lit": True, "twinkle": True}]]}
    assert errors_of(scheme) == []
    codes, back, again = roundtrip(scheme)
    assert codes["astrolabe"] == "|1:1#357:1:1"
    assert back["astrolabe"][0] == [] and back["astrolabe"][1][0]["id"] == 1
    assert again == []
    props, _w = progression_props(None, None, codes["astrolabe"], CFG)
    assert props.get("生命率") == pytest.approx(0.2)


def test_R07_空中段星轮与星神空槽往返():
    scheme = {"astrolabe": [[CORE], [], [LINK, {"id": 353, "lit": True, "twinkle": True}]],
              "stargod": [None, {"id": 66, "level": 8}]}
    codes, back, again = roundtrip(scheme)
    assert codes["astrolabe"] == "0:1||1:1#353:1:1"
    assert codes["stargod"] == "0:0#66:8"
    assert back["astrolabe"][1] == [] and back["stargod"][0] is None and back["stargod"][1]["id"] == 66
    assert again == []


# ---------------------------------------------------------------- R08 万变颜色

def wander_src():
    cfg = copy.deepcopy(CFG)
    cfg.stargod[79] = dict(cfg.stargod[80], name="万变金星")
    cfg.stargod[54] = dict(cfg.stargod[66], name="金星测试")
    return dict(SRC, cfg=cfg)


@pytest.mark.parametrize("slot", [{"id": 79, "level": 8, "star_id": 66}, {"id": 66, "level": 8, "star_id": 79}])
def test_R08_万变金星不能变红星(slot):
    errors = errors_of({"stargod": [slot]}, wander_src())
    assert any("万变金星 79 只能变成金星神" in e for e in errors), errors


@pytest.mark.parametrize("slot", [{"id": 80, "level": 8, "star_id": 54}, {"id": 54, "level": 8, "star_id": 80}])
def test_R08_万变红星不能变金星(slot):
    errors = errors_of({"stargod": [slot]}, wander_src())
    assert any("万变红星 80 只能变成红星神" in e for e in errors), errors


def test_R08_同色目标合法且目标等级按目标星神校验():
    src = wander_src()
    assert errors_of({"stargod": [{"id": 79, "level": 8, "star_id": 54}]}, src) == []
    assert errors_of({"stargod": [{"id": 66, "level": 8, "star_id": 80}]}, src) == []
    assert any("没有 7 级" in e for e in errors_of({"stargod": [{"id": 79, "level": 7, "star_id": 54}]}, src))


def test_R08_品质未分类的目标明确报出():
    src = wander_src()
    # 86 已在 2026-10-12 归为红星（合法同色），用仍未分类的编号（如 4）断言品质未知
    assert errors_of({"stargod": [{"id": 86, "level": 8, "star_id": 80}]}, src) == []
    src["cfg"].stargod[4] = dict(src["cfg"].stargod[66], name="战星")
    errors = errors_of({"stargod": [{"id": 4, "level": 8, "star_id": 80}]}, src)
    assert any("品质未知" in e for e in errors), errors


# ---------------------------------------------------------------- 真实官方模板（离线缓存，只读）

def _offline_src():
    from tests.client import test_fifth_review_config as conf

    if conf.CACHE is None:
        pytest.skip(conf.CACHE_REASON)
    import glob
    import os

    from aoqi_client.resources import NEEDED
    from aoqi_sim.sources import load_sources

    files = {}
    for key, path in NEEDED.items():
        found = glob.glob(os.path.join(conf.PLAY, *path.split("/")) + "~*.swf")
        with open(conf._newest(found), "rb") as stream:
            files[key] = stream.read()
    return load_sources(files)


@pytest.fixture(scope="module")
def real_src():
    return _offline_src()


def test_R06_R07_全部官方模板5方案回填校验往返(real_src):
    """R06 点名的 6510/6639/7420/6855 与全部有星神槽的精灵：官方模板 5 → 方案 → 校验零错误 → 编码不变。"""
    from aoqi_client.panel import template_codes, template_key

    dictionary = real_src["dictionary"]
    checked, failures = 0, []
    for rid, pet in dictionary.items():
        if not int(pet.get("stargodSlotMaxLevel") or 0):
            continue
        recipe = real_src["ideals"]["PET_CONFIGS"].get(template_key(int(rid), dictionary))
        if not recipe:
            continue
        codes = template_codes(recipe, 5, real_src["gift_names"], wildcard_converted=False)
        scheme = scheme_from_codes(real_src, int(rid), codes, real_src["cfg"])
        errors = validate_scheme(scheme, real_src, int(rid), real_src["cfg"])
        back = scheme_codes(scheme, {})
        changed = [k for k in ("stargod", "astrolabe", "badge") if (codes.get(k) or "") != (back.get(k) or "")]
        if errors or changed:
            failures.append((rid, errors[:2], changed))
        checked += 1
    assert checked > 800
    assert failures == []
    for race in (6510, 6639, 7420, 6855):
        assert str(race) in dictionary


def test_R08_真实配置万变颜色(real_src):
    cfg = real_src["cfg"]
    assert any("只能变成金星神" in e for e in validate_scheme(
        {"stargod": [{"id": 79, "level": 8, "star_id": 66}]}, real_src, 6982, cfg))
    assert any("只能变成红星神" in e for e in validate_scheme(
        {"stargod": [{"id": 80, "level": 8, "star_id": 54}]}, real_src, 6982, cfg))
    assert validate_scheme({"stargod": [{"id": 79, "level": 8, "star_id": 54}]}, real_src, 6982, cfg) == []
    assert validate_scheme({"stargod": [{"id": 80, "level": 8, "star_id": 66}]}, real_src, 6982, cfg) == []
