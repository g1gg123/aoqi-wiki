# -*- coding: utf-8 -*-
"""Codex 第五点验收修复：F08–F11 的正式回归断言（元魂槽位/类别/绑定、星轮重复、万变编码、专属占位）。

`tmp/review-fifth/scheme_repros.py` 复现的四种「校验为空」情形，这里断言**必须被拒绝**；
同时覆盖合法方案照常通过，避免把校验写成一律拒绝。
"""
import copy

import pytest

from aoqi_client.panel import progression_props
from aoqi_client.progression import decode_badge, decode_stargod
from aoqi_sim.scheme import scheme_codes, validate_scheme
from tests.client.test_progression import CFG, star

# 与 scheme_repros.py 同构的最小 src：两个元魂槽（615#403 | 616#404）、六个星轮位置。
SRC = {
    "dictionary": {"6982": {
        "stargodSlotMaxLevel": 8,
        "astrolabeDefine": "0|1#357|1#353|1#351|1#355|420",
        "recBadgeIdStr": "615#403|616#404",
    }},
    "cfg": CFG,
    "ideals": {},
}


def errors_of(scheme, race=6982, src=None):
    return validate_scheme(scheme, src or SRC, race, (src or SRC)["cfg"])


# ------------------------------------------------------------------ F08 元魂槽位与绑定

def test_F08_元魂槽数量超上限被拒():
    """20 个 616 曾经全部通过并把强化/抵抗堆到 2000/1680。"""
    errors = errors_of({"badge": [{"id": 616, "level": 7}] * 20})
    assert any("元魂槽最多 2 个（图鉴 recBadgeIdStr）" in e for e in errors)


def test_F08_通用元魂放进专属字段被拒():
    errors = errors_of({"badge": [{"id": 615, "level": 7, "exclusive_id": 615,
                                   "exclusive_active": True}]})
    assert any("是通用元魂，不能放进专属位置" in e for e in errors)


def test_F08_专属元魂放进通用字段被拒():
    errors = errors_of({"badge": [{"id": 403, "level": 1}, {"id": 616, "level": 7}]})
    assert any("是专属元魂，只能放在专属位置" in e for e in errors)


def test_F08_专属元魂不绑定该精灵被拒():
    """推荐专属（403/404）只说明归属，不限定槽位；不属于该精灵的专属元魂（别家的 999）必须拒绝。"""
    cfg = copy.deepcopy(CFG)
    cfg.badge[999] = {"name": "别家元魂-增伤", "type": 1, "effect": "", "props": "", "levels": {}}
    src = dict(SRC, cfg=cfg)
    errors = errors_of({"badge": [{"id": 615, "level": 7, "exclusive_id": 999, "exclusive_active": True}]},
                       src=src)
    assert any("不是该精灵的专属元魂" in e for e in errors), errors
    # 同一条专属装两次仍拒绝
    errors = errors_of({"badge": [{"id": 615, "level": 7, "exclusive_id": 403, "exclusive_active": True},
                                  {"id": 616, "level": 7, "exclusive_id": 403, "exclusive_active": True}]})
    assert any("不能重复装备" in e for e in errors)


def test_F08_元魂重复装备被拒():
    errors = errors_of({"badge": [{"id": 615, "level": 7}, {"id": 615, "level": 7}]})
    assert any("不能重复装备" in e for e in errors)


def test_F08_合法两槽方案照常通过():
    assert errors_of({"badge": [{"id": 615, "level": 7, "exclusive_id": 403, "exclusive_active": True},
                                {"id": 616, "level": 7, "exclusive_id": 404, "exclusive_active": False}]}) == []
    # 第二槽只装专属也合法（通用留空占位）
    assert errors_of({"badge": [{"id": 615, "level": 7}, {"id": 0, "level": 0,
                                                          "exclusive_id": 404, "exclusive_active": True}]}) == []
    # 空数组 = 卸空该来源，仍合法
    assert errors_of({"badge": []}) == []


# ------------------------------------------------------------------ F09 星轮重复

def test_F09_同一位置重复装星灵被拒():
    """20 个 357 曾经全部通过（生命率 +400%）。"""
    errors = errors_of({"astrolabe": [[{"id": 0, "lit": True}],
                                      [{"id": 357, "lit": True, "twinkle": True}] * 20]})
    assert any("同一位置最多装 1 个星灵，实际 20 个" in e for e in errors)


def test_F09_跨位置重复同一星灵被拒():
    """把位置 4 的允许集合放宽到含 355 后，同一颗星灵出现在两个位置必须被拒。"""
    src = copy.deepcopy(SRC)
    src["dictionary"]["6982"]["astrolabeDefine"] = "0|1#357|1#355|1#351|1#351#355|420"
    errors = errors_of({"astrolabe": [[{"id": 0, "lit": True}],
                                      [{"id": 355, "lit": True, "twinkle": True}],
                                      [{"id": 355, "lit": True, "twinkle": True}],
                                      [{"id": 357, "lit": True, "twinkle": True}],
                                      [{"id": 355, "lit": True, "twinkle": True}]]}, src=src)
    assert any("不能在不同位置重复装" in e for e in errors)


def test_F09_位置超出图鉴数量被拒():
    segments = [[{"id": 0, "lit": True}]] + [[{"id": 1, "lit": True}]] * 8
    errors = errors_of({"astrolabe": segments})
    assert any("只有 6 个位置" in e for e in errors)


def test_F09_合法星轮方案照常通过():
    """一个位置「基座 + 星灵」是官方写法（`1:1#357:1:1`），不能误判成两个星灵。

    2026-10-12 起叠加用户确认的闪耀上限：官方模板形状（5 颗装备、2 颗闪耀）合法；
    编码断言（纯编码，不校验位置结构）仍用 5 颗的模板口径，保证星灵编码逐字不变。
    """
    ok = {"astrolabe": [[{"id": 0, "lit": True}],
                        [{"id": 1, "lit": True}, {"id": 357, "lit": True, "twinkle": True}],
                        [{"id": 1, "lit": True}],
                        [{"id": 1, "lit": True}],
                        [{"id": 1, "lit": True}, {"id": 355, "lit": True, "twinkle": False}],
                        [{"id": 420, "lit": True, "twinkle": True}]]}
    assert errors_of(ok) == []
    # 官方模板形状（5 颗装备）也是合法的：装备数量不设上限，只数闪耀
    full = {"astrolabe": [[{"id": 0, "lit": True}],
                          [{"id": 1, "lit": True}, {"id": 357, "lit": True, "twinkle": True}],
                          [{"id": 1, "lit": True}, {"id": 353, "lit": True, "twinkle": True}],
                          [{"id": 1, "lit": True}, {"id": 351, "lit": True, "twinkle": False}],
                          [{"id": 1, "lit": True}, {"id": 355, "lit": True, "twinkle": False}],
                          [{"id": 420, "lit": True, "twinkle": False}]]}
    assert errors_of(full) == []
    assert scheme_codes(full, {}, SRC, 6982, CFG)["astrolabe"] \
        == "0:1|1:1#357:1:1|1:1#353:1:1|1:1#351:1:0|1:1#355:1:0|420:1:0"
    # 5 颗闪耀才是超限草稿（编码口径仍按 5 颗）
    five = {"astrolabe": [[{"id": 0, "lit": True}],
                          [{"id": 1, "lit": True}, {"id": 357, "lit": True, "twinkle": True}],
                          [{"id": 1, "lit": True}, {"id": 353, "lit": True, "twinkle": True}],
                          [{"id": 1, "lit": True}, {"id": 351, "lit": True, "twinkle": True}],
                          [{"id": 1, "lit": True}, {"id": 355, "lit": True, "twinkle": True}],
                          [{"id": 420, "lit": True, "twinkle": True}]]}
    assert any("闪耀星灵 5/3" in e for e in errors_of(five))
    assert scheme_codes(five, {}, SRC, 6982, CFG)["astrolabe"] \
        == "0:1|1:1#357:1:1|1:1#353:1:1|1:1#351:1:1|1:1#355:1:1|420:1:1"


# ------------------------------------------------------------------ F10 万变目标编码

def test_F10_万变金星两种写法都编成生效目标在前():
    """`{id:79, star_id:66}` 曾经编成 `79:8:66`（无效果）；必须归一成 `66:8:79`。"""
    cfg = copy.deepcopy(CFG)
    cfg.stargod[79] = star("万变金星", "null", "可以选择变成任意金色星神，只能装备在万变格")
    codes = scheme_codes({"stargod": [{"id": 79, "level": 8, "star_id": 66}]}, {})
    assert codes["stargod"] == "66:8:79"
    props, _w = progression_props(codes["stargod"], None, None, cfg)
    assert props["起始气势"] == 80                       # 真的拿到气贯星河的效果
    # 反向写法等价
    assert scheme_codes({"stargod": [{"id": 66, "level": 8, "star_id": 79}]}, {})["stargod"] == "66:8:79"
    # 解码后 star_id 仍能还原出「原星神是万变」
    items, _w = decode_stargod(codes["stargod"], cfg)
    assert items[0]["id"] == 66 and items[0]["star_id"] == 79


def test_F10_万变红星同样是目标在前():
    cfg = copy.deepcopy(CFG)
    cfg.stargod[80] = star("万变红星", "null", "可以选择变成任意红色星神，只能装备在万变格")
    codes = scheme_codes({"stargod": [{"id": 80, "level": 8, "star_id": 66}]}, {})
    assert codes["stargod"] == "66:8:80"


def test_F10_万变槽只给万变不给目标时保持原样():
    codes = scheme_codes({"stargod": [{"id": 66, "level": 8}]}, {})
    assert codes["stargod"] == "66:8"


# ------------------------------------------------------------------ F11 只专属元魂的占位

def test_F11_只装专属元魂保留通用占位():
    """`{'exclusive_id': 403}` 曾经编成 `403:1`，解码后被当成通用元魂（速度 +10 丢失）。"""
    codes = scheme_codes({"badge": [{"id": 0, "level": 0, "exclusive_id": 403,
                                     "exclusive_active": True}]}, {})
    assert codes["badge"] == "0:0#403:1"
    items, warnings = decode_badge(codes["badge"], CFG)
    assert [i["category"] for i in items] == ["专属元魂"]
    assert items[0]["id"] == 403 and items[0]["active"] is True
    assert warnings == []
    props, _w = progression_props(None, codes["badge"], None, CFG)
    assert props.get("速度") == 10                        # 「减伤+5%，速度+10」的速度到手


def test_F11_只通用只专属两者与均空的往返():
    assert scheme_codes({"badge": [{"id": 615, "level": 7}]}, {})["badge"] == "615:7"
    # 空的第一槽写 `0:0` 占位，616 仍在第二槽（R07：不能把后面的槽压到前面）
    assert scheme_codes({"badge": [None, {"id": 616, "level": 7}]}, {})["badge"] == "0:0|616:7"
    both = scheme_codes({"badge": [{"id": 615, "level": 7, "exclusive_id": 403,
                                    "exclusive_active": True}]}, {})["badge"]
    assert both == "615:7#403:1"
    assert scheme_codes({"badge": []}, {})["badge"] == ""
    for code in ("615:7", "616:7", "615:7#403:1", "0:0#403:1", ""):
        items, _w = decode_badge(code, CFG)
        # 只专属必须解出「专属元魂」而不是「元魂」
        if code == "0:0#403:1":
            assert [i["category"] for i in items] == ["专属元魂"]
