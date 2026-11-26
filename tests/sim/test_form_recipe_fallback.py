# -*- coding: utf-8 -*-
"""R2-A2-1：形态/皮肤 → 本体的养成配方回退（`panel.template_key`）。

官方把**本体形态**（天觉/龙形态等）单独登记成图鉴记录：`canSeeinBook=0`、`groupRaceId=0`，
但 `IdealProductionContents.PET_CONFIGS` 里只有本体的配方键。旧 `template_key` 只认
`groupRaceId`，于是：

* 7581「[灵初]寂灭·破坏圣龙」→ 键 `7581`，**没有配方** ⇒ `template_panel` 整个返回 None，
  试用/面板/极限战斗力都拿不到（只留一条「没有养成模板配方」告警）；
* 7561「创始圣灵」同理（本轮唯一会用到的通灵形态甲）；
* 7341「沁爽夏日·诺亚」是**皮肤**（`groupRaceId=6874`），旧实现本来就正确，这里只锁不回归。

回退判定（`panel._form_base_race`）只用官方字段：`canSeeinBook` 为假、`groupRaceId` 为 0、
raceId − 1 可见、天命技号相同、四项养成元数据（`recStarPower`/`recBadgeIdStr`/
`astrolabeDefine`/`sacredEquipmentInfo`）逐字相同。**不写死编号、不写死任何伤害乘数。**
"""
import pytest

from aoqi_client.panel import _form_base_race, template_key

# 四项养成元数据在真实资源里对本体/形态逐字相同（2026-11-26 离线核对）
META = {"recStarPower": "2#1#1#1#1#1#1#3#3#2#2#2", "recBadgeIdStr": "611#469|612#470",
        "astrolabeDefine": "0|1#357|1#353|1#350|1#354|488", "sacredEquipmentInfo": "1079#1#6"}

DICTIONARY = {
    # 7580 本体（图鉴可见、有配方）
    "7580": dict(META, raceId=7580, orgName="[灵初]断界终湮·路因加德", groupRaceId=0,
                 canSeeinBook=1, legendSkillNo=927580, job="40-22", attributes="27"),
    # 7581 本体形态（不进图鉴、无 groupRaceId、天命技与本体相同）
    "7581": dict(META, raceId=7581, orgName="[灵初]寂灭·破坏圣龙", groupRaceId=0,
                 canSeeinBook=0, legendSkillNo=927580, job="40-22", attributes="27"),
    # 7560 本体 / 7561 通灵形态甲
    "7560": dict(META, raceId=7560, orgName="[灵初]创始开初·昆吾", groupRaceId=0,
                 canSeeinBook=1, legendSkillNo=927560, psychicsSkillNo=807560),
    "7561": dict(META, raceId=7561, orgName="创始圣灵", groupRaceId=0,
                 canSeeinBook=0, legendSkillNo=927560, psychicsSkillNo=0),
    # 6874 本体 / 7341 皮肤（走 groupRaceId，本来就是旧口径）
    "6874": dict(META, raceId=6874, orgName="[灵初]时朔天神·诺亚", groupRaceId=0,
                 canSeeinBook=1, legendSkillNo=926874),
    "7341": dict(META, raceId=7341, orgName="沁爽夏日·诺亚", groupRaceId=6874,
                 canSeeinBook=1, legendSkillNo=926874),
}


@pytest.mark.parametrize("race, expected", (
    (7581, "7580"),      # 本体形态 → 本体配方
    (7561, "7560"),
    (7341, "6874"),      # 皮肤 → 本体配方（旧口径，锁不回归）
    (7580, "7580"),      # 本体自身有配方，不变
    (7560, "7560"),
    (9999, "9999"),      # 图鉴没有的记录原样返回
))
def test_template_key_falls_back_to_base_form(race, expected):
    assert template_key(race, DICTIONARY) == expected


def test_form_base_race_requires_all_official_evidence():
    """任一条官方证据不成立就**不猜**：可见性、groupRaceId、天命技、四项元数据。"""
    assert _form_base_race(7581, DICTIONARY) == 7580
    assert _form_base_race(7561, DICTIONARY) == 7560
    visible = dict(DICTIONARY["7581"], canSeeinBook=1)
    assert _form_base_race(7581, dict(DICTIONARY, **{"7581": visible})) is None
    grouped = dict(DICTIONARY["7581"], groupRaceId=7580)
    assert _form_base_race(7581, dict(DICTIONARY, **{"7581": grouped})) is None
    legend = dict(DICTIONARY["7581"], legendSkillNo=999999)
    assert _form_base_race(7581, dict(DICTIONARY, **{"7581": legend})) is None
    meta = dict(DICTIONARY["7581"], recStarPower="3#1#1#1#1#1#1#3#2#2#2#2")
    assert _form_base_race(7581, dict(DICTIONARY, **{"7581": meta})) is None
    # 本体自身不可见（两个都是隐藏记录）时不回退
    assert _form_base_race(7581, dict(DICTIONARY, **{"7580": dict(DICTIONARY["7580"], canSeeinBook=0)})) is None


def test_template_key_does_not_change_skin_behavior():
    """皮肤走 groupRaceId 的旧路径与新增回退互不影响（既有单测 9002/9004 口径不变）。"""
    dictionary = {"9002": {"groupRaceId": 0, "canSeeinBook": 1},
                  "9004": {"groupRaceId": 9002, "canSeeinBook": 1},
                  "9005": {"groupRaceId": 0, "canSeeinBook": 1}}
    assert template_key(9004, dictionary) == "9002"
    assert template_key(9005, dictionary) == "9005"
    assert template_key(9999, dictionary) == "9999"
