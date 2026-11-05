# -*- coding: utf-8 -*-
"""试用养成模板识别：天觉契约参与识别（第九轮 t21 判读 `2026-11-05-7580缺口-判读.md` §8）。

2026-11-06。旧假设「天觉没有养成模板」被 t21 推翻：实战 7573 是**模板 3**
（超物防 481,788 / 超物攻 982,685），旧实现把它排除在 `detect_trial_templates` 之外、落到模板 5 兜底
（526,754 / 935,610）。天觉的「生命与生命上限提升100%」是**最后一步**的翻倍，所以反解时把战报开战生命
折半、天命比例置 0，再走与其它单位完全相同的 `sources.detect_trial_template`；反解不出时退回同场主人模板。

全部使用合成数据：配方复用 `tests/sim/test_trial_e21.py` 的 src_stub（模板 3 与模板 5 面板不同）。
"""
import os

from aoqi_client.panel import parse_base_stats, sacred_plans
from aoqi_sim.inputs import _summon_halved_hp, _trial_legend_rates, detect_trial_templates
from aoqi_sim.sources import trial_initial_max_hp, trial_template_panel
from tests.client.test_panel import EQUIP_NAMES, GIFT_NAMES, PROP_NAMES, STAGE, STAR, XML
from tests.client.test_progression import CFG

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 合成配方（PET_CONFIGS 16 列）：模板 5 用金星列（65,67）、模板 3 用红星列（70,67），两套面板因此不同
RECIPE = ["120", "3#1#1#1#1#1#1#3#2#2#2#2", "", "", "", "65,67", "", "70,67", "",
          "", "615:7#403:1|616:7#404:1", "", "0:1|1:1#357:1:1", "", "1042#1#12", ""]
RACE = 6982
SUPER_RACE = 7580                      # 超级英雄（只用来给本方一份生命定值）
SUPER_HP = 50000
BATTLE = {"battle_id": 1, "raw": {"or": {"team": []}}, "fighters": []}

# 7573 的实战面板（官方模板 3，第九轮 t21 §8 逐位核对）
OPEN_7573 = {"生命": 4216359, "超物攻": 982685, "超魔攻": 172922, "超物防": 481788,
             "超魔防": 464975, "防暴率": 2.18, "起始气势": 80}


def src_stub():
    return {
        "skills": {}, "cfg": CFG, "base": parse_base_stats(XML, PROP_NAMES),
        "gift_names": GIFT_NAMES, "equip_names": EQUIP_NAMES,
        "star_plans": sacred_plans(STAR), "stage_plans": sacred_plans(STAGE),
        "dictionary": {"%d" % RACE: {"groupRaceId": 0, "legendSkillNo": None}},
        "ideals": {"PET_CONFIGS": {"%d" % RACE: RECIPE}},
        "formations": {}, "almighty": {SUPER_RACE: {"hero": "己阵精灵增加生命%d点" % SUPER_HP}},
    }


def open_hp(src, template_id, hero_hp=0, super_hp=0):
    """模板的普通开战生命（与 sources.trial_initial_max_hp 同口径）。"""
    panel = trial_template_panel(src, RACE, template_id)["panel"]
    return trial_initial_max_hp(src, panel, 0.0, hero_hp, 0, super_hp)


def panel_keys(panel):
    from aoqi_sim.model import PANEL_KEYS
    return {key: panel[key] for key in PANEL_KEYS if key in panel}


def make_unit(team, fid, race, max_hp, relation=None, **extra):
    unit = {"uid": "%d:%d" % (team, fid), "team": team, "fighter_id": fid, "race_id": race,
            "name": "单位%d" % fid, "relation": relation, "panel": None, "plugins": [], "tags": [],
            "initial": {"max_hp": max_hp, "hp": max_hp, "vigour": 130}}
    unit.update(extra)
    return unit


def detect(src, units, **kwargs):
    progressions, trial_units, warnings = {}, {}, []
    detected = detect_trial_templates(src, BATTLE, units, progressions, trial_units, warnings, **kwargs)
    return detected, progressions, trial_units, warnings


# ---------------------------------------------------------------- 证据：7573 的开战生命公式

def test_summon_halved_hp_matches_7573_evidence():
    """7573：10,640,896 = 2 × (floor(4,216,359 × 1.25) + 50,000)，10,765,896 多一份英雄技 5 万。

    折半后必须逐位等于「模板开战生命」——这就是反解能识别出模板 3 的原因；若按「天命比例 1.0」在
    ×1.25 之前加倍，取整顺序不同会差 1（10,590,897），f21-e13 / e21 系列就对不上。
    """
    panel = dict(OPEN_7573)
    assert trial_initial_max_hp(None, panel, 0.0, 0, 0, SUPER_HP) == 5320448
    assert _summon_halved_hp(10640896) == 5320448
    assert 2 * trial_initial_max_hp(None, panel, 0.0, 0, 0, SUPER_HP) == 10640896
    assert _summon_halved_hp(10765896) == 5382948
    assert 2 * trial_initial_max_hp(None, panel, 0.0, SUPER_HP, 0, SUPER_HP) == 10765896
    # 老口径（legend_rate=1.0 先加倍）与实测差 1，不能用来反解天觉
    assert trial_initial_max_hp(None, panel, 1.0, 0, 0, 0) + SUPER_HP == 10590897
    # 奇数不会逐位相等：折半成浮点，交给「都不符」兜底
    assert _summon_halved_hp(10640897) == 5320448.5


# ---------------------------------------------------------------- 天觉契约参与识别

def test_detect_includes_summon_by_own_open_hp():
    """天觉契约按自身开战生命（×2 口径）反解出模板 3，并重建面板与养成编码。"""
    src = src_stub()
    owner = make_unit(0, 101, RACE, open_hp(src, 3))
    super_unit = make_unit(0, 103, SUPER_RACE, 0)
    summon = make_unit(0, 102, RACE, 2 * open_hp(src, 3, super_hp=SUPER_HP),
                       relation={"kind": "天觉契约", "owner": "0:101"})
    detected, progressions, trial_units, warnings = detect(src, [owner, super_unit, summon])

    assert detected["0:101"]["template"] == 3
    assert detected["0:102"]["template"] == 3
    assert detected["0:102"]["summon"] is True
    assert "（天觉契约 ×2）" in detected["0:102"]["basis"]
    # 候选值按 ×2 后的开战生命记录，报告里能直接对上战报
    assert detected["0:102"]["candidates"]["3"] == 2 * open_hp(src, 3, super_hp=SUPER_HP)
    assert summon["panel"] == panel_keys(trial_template_panel(src, RACE, 3)["panel"])
    assert progressions["0:102"] == trial_template_panel(src, RACE, 3)["codes"]
    assert not any("与已实现模板都不符" in warning for warning in warnings)


def test_summon_does_not_double_count_legend_rate():
    """天觉的 +100% 由 ×2 口径处理，`_trial_legend_rates` 不再给天觉加一次（否则重复加倍）。"""
    src = {"dictionary": {"7573": {"groupRaceId": 0, "legendSkillNo": 927573},
                          "7580": {"groupRaceId": 0, "legendSkillNo": 927580}},
           "skills": {"927573": {"desc": "3.进入战斗时，若己阵使用了灵初路因加德，"
                                          "则获得生命与生命上限提升100%"}}}
    units = [{"uid": "0:1", "race_id": 7580, "relation": None},
             {"uid": "0:2", "race_id": 7573, "relation": {"kind": "天觉契约", "owner": "0:1"}},
             {"uid": "0:3", "race_id": 7573, "relation": None}]
    rates = _trial_legend_rates(src, units, {7573: 7573, 7580: 7580})
    assert rates["0:2"] == 0.0           # 天觉：由 ×2 口径处理
    assert rates["0:3"] == 1.0           # 单放的 7573（主精灵）：老口径不变


def test_summon_falls_back_to_owner_template():
    """自身开战生命反解不出时，退回同场主人的模板号（契约关系兜底）。"""
    src = src_stub()
    owner = make_unit(0, 101, RACE, open_hp(src, 3))
    summon = make_unit(0, 102, RACE, 9999999, relation={"kind": "天觉契约", "owner": "0:101"})
    detected, progressions, _, _ = detect(src, [owner, summon])

    assert detected["0:101"]["template"] == 3
    assert detected["0:102"]["template"] == 3
    assert detected["0:102"]["basis"] == "随同场主人养成模板（天觉契约）"
    assert detected["0:102"]["owner"] == "0:101"
    assert summon["panel"] == panel_keys(trial_template_panel(src, RACE, 3)["panel"])
    assert progressions["0:102"] == trial_template_panel(src, RACE, 3)["codes"]


def test_summon_without_evidence_keeps_template_five():
    """自身反解不出、主人也没反解出来时仍按模板 5（旧行为），只写一条口径明确的告警。"""
    src = src_stub()
    owner = make_unit(0, 101, RACE, 12345678)
    summon = make_unit(0, 102, RACE, 9999999, relation={"kind": "天觉契约", "owner": "0:101"})
    detected, progressions, _, warnings = detect(src, [owner, summon])

    assert detected["0:101"]["basis"] == "都不符，按模板5"
    assert detected["0:102"]["template"] == 5
    assert detected["0:102"]["basis"].startswith("都不符")
    assert summon["panel"] is None and "0:102" not in progressions
    assert any("试用天觉契约单位 102" in warning and "×2" in warning for warning in warnings)


def test_forced_unit_template_applies_to_summon():
    """命令行 `--unit-template` 优先于天觉自动识别。"""
    src = src_stub()
    owner = make_unit(0, 101, RACE, open_hp(src, 3))
    summon = make_unit(0, 102, RACE, 2 * open_hp(src, 3),
                       relation={"kind": "天觉契约", "owner": "0:101"})
    detected, _, _, _ = detect(src, [owner, summon], unit_templates={"0:102": 5})
    assert detected["0:102"]["template"] == 5 and detected["0:102"]["basis"] == "命令行指定"
    assert summon["panel"] is None


# ---------------------------------------------------------------- 非天觉契约不回归

def test_non_summon_detection_unchanged():
    """非天觉单位的识别与改造前一致：模板 5 命中就不改面板，模板 3 命中就换面板。"""
    src = src_stub()
    five = make_unit(0, 201, RACE, open_hp(src, 5))
    three = make_unit(1, 202, RACE, open_hp(src, 3))
    detected, progressions, _, warnings = detect(src, [five, three])

    assert detected["0:201"]["template"] == 5
    assert detected["0:201"]["basis"] == "开战生命一致"
    assert five["panel"] is None and "0:201" not in progressions
    assert detected["1:202"]["template"] == 3
    assert not detected["1:202"].get("summon")
    assert "（天觉契约" not in detected["1:202"]["basis"]
    assert three["panel"] == panel_keys(trial_template_panel(src, RACE, 3)["panel"])
    assert not any("与已实现模板都不符" in warning for warning in warnings)


def test_whiteboard_alien_and_clone_still_excluded():
    """白板、克隆体、异灵仍不参与模板识别（它们没有自己的养成模板）。"""
    src = src_stub()
    units = [make_unit(0, 301, 166645, 500000000),
             make_unit(0, 302, RACE, open_hp(src, 3), relation={"kind": "克隆", "owner": "0:301"}),
             make_unit(0, 303, RACE, open_hp(src, 3), relation={"kind": "异灵", "owner": "0:301"}),
             make_unit(0, 304, RACE, open_hp(src, 3), observation={"ias": True})]
    detected, _, _, _ = detect(src, units)
    assert detected == {}
