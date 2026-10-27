# -*- coding: utf-8 -*-
"""图鉴极限战斗力（养成模板 2）的单元测试。

全部用合成 src、合成查表数据与合成 SWF 内嵌 XML，不联网、不读 cache/、output/、capture/。
"""
import logging

import pytest

from aoqi_client.panel import GIFT_GRADE
from aoqi_sim import power_max
from aoqi_sim.sources import KEYS, PETDATA_XML, load_sources
from tests.client.build import binary_data, make_swf, symbol_class

RACE = 7664
GIFT_NAMES = ["生命", "物攻", "物防", "魔攻", "魔防", "超攻", "超防", "速度",
              "超物攻", "超物防", "超魔攻", "超魔防"]
PETDATA_SAMPLE = """<?xml version="1.0" encoding="utf-8"?>
<config><pet>
  <petdata BasicZhanDouLi="20214" RaceId="7664" BaseStatuses="0#0" />
  <petdata RaceId="7665" growthValue="1.5" BasicZhanDouLi="1000" />
  <petdata RaceId="7666" BasicZhanDouLi="" />
</pet></config>
"""
STARGOD_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<config>
  <s defineId="51" name="战星"><l level="6" battlePower="350" /><l level="8" battlePower="500" /></s>
  <s defineId="91" name="万变" />
</config>
"""
BADGE_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<config>
  <s defineId="611" name="神攻·锤炼技巧" type="0">
    <l level="1" battlePower="120" /><l level="7" battlePower="1400" />
  </s>
  <s defineId="612" name="神攻·大攻小防" type="0">
    <l level="1" battlePower="120" /><l level="7" battlePower="1400" />
  </s>
  <s defineId="413" name="召唤师元魂-增伤速度" battlePower="200" type="1" />
</config>
"""


class _Call:
    """替身：官方资源里 `Call` 对象的 `.args`（源兽神觉方案表只用到这一项）。"""

    def __init__(self, args):
        self.args = args


class _Cfg:
    """替身：养成配置只用到星轮表 `cfg.astrolabe`。"""

    def __init__(self, astrolabe):
        self.astrolabe = astrolabe


def _plan(values, index):
    """方案表的一项：`args[2]` 是每级一项的列表，取等级最高的那一项的 `args[index]`。"""
    entries = []
    for level in sorted(values):
        args = [level, [0, 0, 0, 0, 0, 0], 0, 0, 0, 0, 0]
        args[index] = values[level]
        entries.append(_Call(args))
    return _Call([1, 1, entries])


def _recipe(level="120", grades="1#1#1#1#1#1#1#1#2#1#1#1", stars="51,54", wildcard="91",
            badge="611:7#413:1|612:7#414:0", astrolabe="0:1:0|1:1:1#350:1:1|493:1:1",
            sacred="1057#1#5"):
    """IdealProductionContents.PET_CONFIGS 的一行（16 列，索引与官方配方一致）。"""
    row = [""] * 16
    row[0] = level
    row[1] = grades
    row[5] = stars
    row[6] = wildcard
    row[10] = badge                               # 模板 2 的元魂编码
    row[12] = astrolabe                           # 模板 2 的星轮编码
    row[14] = sacred                              # 模板 2 的源兽神觉编码
    return row


def _tables():
    return {"basic": {RACE: 20000},
            "stargod": {51: {6: 350, 8: 500}, 54: {6: 350, 8: 500}, 91: {6: 350, 8: 500}},
            "badge": {611: {1: 120, 7: 1400}, 612: {1: 120, 7: 1400}},
            "badge_head": {413: 200, 414: 200},
            "star_plans": {"1": _plan({1: 600, 8: 4800}, 2)},
            "stage_plans": {"5": _plan({1: 300, 6: 1800}, 3)},
            "notes": []}


def _src(**overrides):
    src = {"power_tables": _tables(),
           "ideals": {"PET_CONFIGS": {str(RACE): _recipe()}},
           "gift_names": list(GIFT_NAMES),
           "dictionary": {str(RACE): {"raceId": RACE, "job": "26-22", "stargodSlotMaxLevel": 8}},
           "base": {RACE: {"growth": 1.5, "stats": {"超物攻种族": 21829, "超魔攻种族": 0}}},
           "cfg": _Cfg({"0": {"battle_power": 700}, "1": {"battle_power": 210},
                        "350": {"battle_power": 190}, "493": {"battle_power": 400}}),
           "job_types": {"26": {"nm": "物理神召唤师", "type": "3"},
                         "22": {"nm": "物理神攻", "type": "3"}}}
    src.update(overrides)
    return src


def _swf_with(symbol, text):
    return make_swf([binary_data(1, text.encode("utf-8")), symbol_class([(1, symbol)])])


def test_all_parts_add_up_to_hand_calculation():
    """各分项都有时合计与手算一致：含万变星神、元魂头部与闪耀 ≥3 的 +150。"""
    src = _src()
    value, detail = power_max.dictionary_power_max(src, RACE)
    # 等级项：生命/速度/超物防/超魔防 各 1 档（80），物理单位再算超物攻 2 档（100）
    gift_sum = 4 * GIFT_GRADE[1] + GIFT_GRADE[2]
    assert detail["parts"] == {"level": int(120 * (20000 + 3 * gift_sum) / 200),
                               "stargod": 3 * 500,        # 51、54 与万变 91 都按图鉴 8 级
                               "badge": 1400 + 200 + 1400,  # 611 最高 7 级 + 413 头部；612 最高 7 级
                               "astrolabe": 700 + 210 + 190 + 400 + 150,
                               "sacred": 4800 + 1800}
    assert detail["template"] == 2 and detail["reason"] is None
    assert detail["attack"] == "超物攻" and detail["attack_basis"] == "职业"
    assert value == sum(detail["parts"].values())


def test_physical_and_magic_units_count_only_their_own_attack_gift():
    magic = _src()
    magic["dictionary"][str(RACE)]["job"] = "25"
    magic["job_types"]["25"] = {"nm": "魔法神攻", "type": "4"}
    value, detail = power_max.dictionary_power_max(magic, RACE)
    assert detail["attack"] == "超魔攻" and detail["attack_basis"] == "职业"
    assert detail["parts"]["level"] == int(120 * (20000 + 3 * (4 * GIFT_GRADE[1] + GIFT_GRADE[1])) / 200)
    assert value == sum(detail["parts"].values())


def test_attack_falls_back_to_racial_stats_and_reports_basis():
    # 没有官方职业表时职业判定不成立，按种族值比较（超物攻 21829 ≥ 超魔攻 0）
    src = _src(job_types=None)
    value, detail = power_max.dictionary_power_max(src, RACE)
    assert detail["attack"] == "超物攻" and detail["attack_basis"] == "种族值兜底"
    assert value is not None
    src = _src(job_types=None)
    src["base"][RACE]["stats"] = {"超物攻种族": 10, "超魔攻种族": 999}
    value, detail = power_max.dictionary_power_max(src, RACE)
    assert detail["attack"] == "超魔攻" and detail["attack_basis"] == "种族值兜底"


def test_stargod_level_zero_or_missing_uses_six():
    for value_written in (0, None):
        src = _src()
        src["dictionary"][str(RACE)]["stargodSlotMaxLevel"] = value_written
        value, detail = power_max.dictionary_power_max(src, RACE)
        assert detail["parts"]["stargod"] == 3 * 350      # 3 颗星神都按 6 级
        assert value == sum(detail["parts"].values())


def test_badge_uses_highest_level_and_head_only_when_activated():
    for code, expected in (("611:1", 1400),                # 编码写 1 级，一律按表里最高级
                           ("611:1#413:1", 1400 + 200),    # 专属元魂激活时再加头部
                           ("611:1#413:0", 1400)):         # 未激活不加
        src = _src()
        src["ideals"]["PET_CONFIGS"][str(RACE)] = _recipe(badge=code)
        value, detail = power_max.dictionary_power_max(src, RACE)
        assert detail["parts"]["badge"] == expected
        assert value == sum(detail["parts"].values())


def test_unsupported_cases_return_none_with_chinese_reason():
    # 配方含源兽/传说石（配方第 2、3、4 列任一非空）
    src = _src()
    src["ideals"]["PET_CONFIGS"][str(RACE)] = _recipe()
    src["ideals"]["PET_CONFIGS"][str(RACE)][2] = "1,5,6"
    value, detail = power_max.dictionary_power_max(src, RACE)
    assert value is None and "源兽" in detail["reason"] and "传说石" in detail["reason"]
    # 没有配方
    value, detail = power_max.dictionary_power_max(_src(), 9999)
    assert value is None and "配方" in detail["reason"]
    # 没有 BasicZhanDouLi
    src = _src()
    src["power_tables"]["basic"] = {}
    value, detail = power_max.dictionary_power_max(src, RACE)
    assert value is None and "BasicZhanDouLi" in detail["reason"]
    # power_tables 为 None
    value, detail = power_max.dictionary_power_max(_src(power_tables=None), RACE)
    assert value is None and "官方极限战斗力表" in detail["reason"]
    # 星神在表里没有该等级：原因写明编号，不按 0 计
    src = _src()
    src["power_tables"]["stargod"] = {51: {8: 500}, 91: {8: 500}}
    value, detail = power_max.dictionary_power_max(src, RACE)
    assert value is None and "星神 54" in detail["reason"]
    # 元魂在表里没有等级
    src = _src()
    src["power_tables"]["badge"] = {}
    value, detail = power_max.dictionary_power_max(src, RACE)
    assert value is None and "元魂 611" in detail["reason"]


def test_unsupported_detail_keeps_template_and_part_keys():
    value, detail = power_max.dictionary_power_max(_src(power_tables=None), RACE)
    assert value is None
    assert detail["template"] == 2
    assert set(detail["parts"]) == {"level", "stargod", "badge", "astrolabe", "sacred"}
    assert detail["reason"]


def test_fill_power_max_keeps_existing_skips_companions_and_caches(monkeypatch):
    src = _src()
    expected = power_max.dictionary_power_max(_src(), RACE)[0]
    calls = []
    real = power_max._compute

    def counting(s, race_id):
        calls.append(race_id)
        return real(s, race_id)

    monkeypatch.setattr(power_max, "_compute", counting)
    units = [{"uid": "0:1", "race_id": RACE},
             {"uid": "0:2", "race_id": RACE},
             {"uid": "0:3", "race_id": RACE, "power_max": 12345},
             {"uid": "0:4", "race_id": RACE, "power_max": "12345"},       # 不是数值 → 补
             {"uid": "0:5", "race_id": RACE, "relation": {"kind": "克隆", "owner": "0:1"}},
             {"uid": "0:6", "race_id": RACE, "relation": {"kind": "异灵", "owner": "0:1"}},
             {"uid": "0:7", "race_id": 9999}]
    summary = power_max.fill_power_max(src, units)
    assert units[0]["power_max"] == expected
    assert units[0]["power_max_source"]["kind"] == "图鉴模板2"
    assert units[0]["power_max_source"]["parts"] == summary["0:1"]["parts"]
    assert units[1]["power_max"] == expected
    assert units[2]["power_max"] == 12345 and "power_max_source" not in units[2]
    assert units[3]["power_max"] == expected
    assert "power_max" not in units[4] and "power_max_source" not in units[4]
    assert "power_max" not in units[5] and "power_max_source" not in units[5]
    assert "power_max" not in units[6] and "配方" in units[6]["power_max_source"]["reason"]
    assert sorted(summary) == ["0:1", "0:2", "0:4", "0:7"]
    # 同一种族只算一次：0:1 / 0:2 / 0:4 共用一次 7664 的计算
    assert calls == [RACE, 9999]


def test_fill_power_max_skips_everything_without_tables():
    src = _src(power_tables=None)
    units = [{"uid": "0:1", "race_id": RACE}]
    assert power_max.fill_power_max(src, units) == {}
    assert "power_max" not in units[0] and "power_max_source" not in units[0]


def test_build_power_tables_reads_embedded_xml(monkeypatch):
    """三个内嵌 XML 都按 XML 解析取表，petdata 属性顺序不同也要取到。"""
    files = {"petdataservice": _swf_with(PETDATA_XML, PETDATA_SAMPLE),
             "stargodservice": _swf_with("mmo.stargodv3.other.Sgsv3Config_sXMLClass", STARGOD_SAMPLE),
             "petbadgeservice": _swf_with("mmo.petbadge.config.PetBadgeConfig_sXMLClass", BADGE_SAMPLE),
             "sacredequipmentservice": b""}
    plans = {"SE_StarUpgradeConfig": {"UPDAGE_STAR_UPGRADE_PLANS": {"1": _Call([1, 1, []])}},
             "SE_StageUpgradeConfig": {"UPDAGE_STAGE_UPGRADE_PLANS": {"5": _Call([1, 1, []])}}}
    monkeypatch.setattr(power_max, "class_constants", lambda _swf, name: plans[name])
    tables = power_max.build_power_tables(files)
    assert tables["basic"] == {RACE: 20214, 7665: 1000}       # BasicZhanDouLi 为空的行跳过
    assert tables["stargod"] == {51: {6: 350, 8: 500}, 91: {}}
    assert tables["badge"] == {611: {1: 120, 7: 1400}, 612: {1: 120, 7: 1400}, 413: {}}
    assert tables["badge_head"] == {413: 200}
    assert tables["star_plans"] and tables["stage_plans"]
    assert tables["notes"] == []


def test_build_power_tables_reports_missing_resource_and_class():
    with pytest.raises(power_max.PowerTableError, match="petdataservice"):
        power_max.build_power_tables({})
    files = {"petdataservice": make_swf([]), "stargodservice": b"",
             "petbadgeservice": b"", "sacredequipmentservice": b""}
    with pytest.raises(power_max.PowerTableError, match="内嵌 XML"):
        power_max.build_power_tables(files)


def test_basic_table_falls_back_to_regex_only_when_xml_is_broken():
    notes = []
    broken = '<config><pet><petdata RaceId="7" BasicZhanDouLi="42" />'      # 缺少闭合标签
    tables = power_max._basic_table(_swf_with(PETDATA_XML, broken), notes)
    assert tables == {7: 42}
    assert notes and "已退回正则解析" in notes[0]


_CONSTANTS = {"PetDataBaseStats": {"PROPS": []}, "PetGift": {"PROPS": []},
              "EquipmentEffectPropertType": {"NAMES": []},
              "SE_StarUpgradeConfig": {"UPDAGE_STAR_UPGRADE_PLANS": []},
              "SE_StageUpgradeConfig": {"UPDAGE_STAGE_UPGRADE_PLANS": []},
              "IdealProductionContents": {"PET_CONFIGS": {}},
              "ConfigureFormationDefines": {"FORMATION_DATAS": {}}}


def _minimal_files(monkeypatch):
    """把 load_sources 的其他资源全部打桩，只留 power_tables 走真实调用点。"""
    import aoqi_sim.sources as sources

    monkeypatch.setattr(sources, "create_param_names", lambda _x: {})
    monkeypatch.setattr(sources, "extract_pets", lambda _x, _y: {})
    monkeypatch.setattr(sources, "extract_skills", lambda _x: {})
    monkeypatch.setattr(sources, "extract_restraint", lambda _x: {})
    monkeypatch.setattr(sources, "binary_blobs", lambda _x: {sources.PETDATA_XML: b""})
    monkeypatch.setattr(sources, "parse_base_stats", lambda *_x: {})
    monkeypatch.setattr(sources, "load_config", lambda _x: None)
    monkeypatch.setattr(sources, "sacred_plans", lambda _x: {})
    monkeypatch.setattr(sources, "class_constants", lambda _x, name: _CONSTANTS[name])
    return {key: b"" for key in KEYS}


def test_load_sources_keeps_power_tables_failure_optional(monkeypatch, caplog):
    files = _minimal_files(monkeypatch)

    def broken(_files, _dictionary=None):
        raise power_max.PowerTableError("合成失败")

    monkeypatch.setattr(power_max, "build_power_tables", broken)
    with caplog.at_level(logging.WARNING):
        loaded = load_sources(files)
    assert loaded["power_tables"] is None
    assert "图鉴极限战斗力表解析失败" in caplog.text


def test_load_sources_reads_power_tables(monkeypatch):
    files = _minimal_files(monkeypatch)
    fake = {"basic": {1: 2}, "stargod": {}, "badge": {}, "badge_head": {},
            "star_plans": {}, "stage_plans": {}, "notes": []}
    monkeypatch.setattr(power_max, "build_power_tables", lambda _files, _dictionary=None: fake)
    loaded = load_sources(files)
    assert loaded["power_tables"] is fake
