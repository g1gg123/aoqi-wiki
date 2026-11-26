# -*- coding: utf-8 -*-
"""E1 单测：`lineup._attack_kind_of` 与 `_fill_attack_kind`（图鉴官方职业 → attack_kind）。

背景（Phase 2B）：`_attack_kind_of` 旧实现取 `job` 首字符按 {2:物, 3:魔} 映射，
对 1–6 单编号、13/14/15、16–20、40–43 这些档位全部落 None；双攻相等的单位
（真实排行榜守阵 1225 只里 121 只 = 9.88%，主要是 7629/7532–7536、7551）就会在引擎里
「双攻相等判不出伤害类型」整段跳过伤害。
"""
import pytest

from aoqi_sim import lineup
from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit

# 官方 JobTypeConfigXML 的最小子集（真实资源里的原值，见 batchconfig）
JOB_TYPES = {
    "21": {"nm": "物理神速", "type": "3"},
    "31": {"nm": "魔法神速", "type": "4"},
    "32": {"nm": "魔法神攻", "type": "4"},
    "24": {"nm": "物理神盾", "type": "3"},
    "26": {"nm": "物理神召唤师", "type": "3"},
    "23": {"nm": "物理神平衡", "type": "3"},
    "33": {"nm": "魔法神平衡", "type": "4"},
    "39": {"nm": "魔法超级英雄", "type": "4"},
    "40": {"nm": "物理天觉者", "type": "3"},
    "42": {"nm": "物理幻元师", "type": "3"},
    "43": {"nm": "魔法幻元师", "type": "4"},
    "17": {"nm": "物理赋能师", "type": "3"},
    "18": {"nm": "魔法赋能师", "type": "4"},
    "1": {"nm": "利爪", "type": "1"},
    "2": {"nm": "魔法", "type": "2"},
    "5": {"nm": "平衡", "type": "1"},
}


@pytest.mark.parametrize("job, expected", (
    ("32", "魔"),          # 白板 166645：旧实现碰巧正确
    ("26-23", "物"),       # 7629 / 7532 / 7536：物神召唤师 + 物神平衡
    ("39-32", "魔"),       # 7266：魔超级英雄 + 魔神攻
    ("40-22", "物"),       # 7580：物天觉者 + 物神攻（旧实现落 None）
    ("43,38-33", "魔"),    # 幻元通灵：旧实现落 None
    ("5", "物"),           # 1–6 单编号：旧实现落 None
    ("2", "魔"),
))
def test_attack_kind_of_uses_official_job_type(job, expected):
    assert lineup._attack_kind_of({"job": job}, JOB_TYPES) == expected


def test_attack_kind_of_falls_back_to_job_tens_without_table():
    """官方表缺席（测试桩/旧资源）时逐编号退回十位映射；仍判不出返回 None（不猜）。"""
    assert lineup._attack_kind_of({"job": "32"}, None) == "魔"
    assert lineup._attack_kind_of({"job": "26-23"}, None) == "物"
    # 十位 4 无映射时继续看下一个编号（22 → 2 = 物），与 jobs._attack_of 的「逐编号取首个可判」一致
    assert lineup._attack_kind_of({"job": "40-22"}, None) == "物"
    assert lineup._attack_kind_of({"job": "40"}, None) is None
    assert lineup._attack_kind_of({}, None) is None


@pytest.mark.parametrize("job", (None, "", "99-97", "abc", 99))
def test_attack_kind_of_unknown_job_returns_none(job):
    """缺 job / 未知职业编号时不猜。"""
    assert lineup._attack_kind_of({"job": job}, JOB_TYPES) is None


def test_fill_attack_kind_only_when_panel_cannot_decide():
    """面板能判出物/魔时**不覆盖**（既有「较高者为准」口径必须逐位不变）。"""
    src = {"dictionary": {"1": {"job": "32"}}, "job_types": JOB_TYPES}
    decided = {"uid": "0:1", "race_id": 1, "panel": {"超物攻": 900, "超魔攻": 100}}
    lineup._fill_attack_kind(src, decided)
    assert "attack_kind" not in decided
    tied = {"uid": "0:2", "race_id": 1, "panel": {"超物攻": 500, "超魔攻": 500}}
    lineup._fill_attack_kind(src, tied)
    assert tied["attack_kind"] == "魔"


def test_fill_attack_kind_keeps_explicit_value_and_unknown_race():
    src = {"dictionary": {}, "job_types": JOB_TYPES}
    explicit = {"uid": "0:1", "race_id": 9, "panel": {"超物攻": 1, "超魔攻": 1}, "attack_kind": "物"}
    lineup._fill_attack_kind(src, explicit)
    assert explicit["attack_kind"] == "物"
    unknown = {"uid": "0:2", "race_id": 9, "panel": {"超物攻": 1, "超魔攻": 1}}
    lineup._fill_attack_kind(src, unknown)
    assert "attack_kind" not in unknown          # 查不到职业时不猜


def test_fill_attack_kind_unknown_job_does_not_guess():
    """图鉴有记录但 job 无法判定时同样不猜（不能把未知职业当成物理）。"""
    src = {"dictionary": {"7629": {"job": "99-97"}}, "job_types": JOB_TYPES}
    unit = {"uid": "0:1", "race_id": 7629, "panel": {"超物攻": 1, "超魔攻": 1}}
    lineup._fill_attack_kind(src, unit)
    assert "attack_kind" not in unit


def test_real_opponent_lineup_fills_equal_attack_kind(monkeypatch):
    """真实守阵代表 race：7629/7536 = 物（26-23）、7551 = 魔（33），走对手装配路径补齐。"""
    src = {"dictionary": {
        "7629": {"job": "26-23", "attributes": "27", "orgName": "问道无生·极"},
        "7536": {"job": "26-23", "attributes": "27", "orgName": "锦衣送春·极"},
        "7551": {"job": "33", "attributes": "26", "orgName": "猩红王储·以撒"},
    }, "job_types": JOB_TYPES}

    def fake_panel_from_raw(_src, _record):
        return ({"生命": 1000, "超物攻": 500, "超魔攻": 500, "超物防": 10, "超魔防": 10}, [])

    monkeypatch.setattr(lineup, "panel_from_raw", fake_panel_from_raw)
    opponent = {"cf": {"ps": "1#2#3#0#0#0#0#0#0"},
                "records": {1: {"id": 1, "r": 7629}, 2: {"id": 2, "r": 7536},
                            3: {"id": 3, "r": 7551}}}
    _formation, units, _progressions, _extra, warnings = lineup.lineup_from_opponent(src, opponent)
    assert warnings == []
    assert [(u["race_id"], u["attack_kind"]) for u in units] == [(7629, "物"), (7536, "物"), (7551, "魔")]


def test_panel_decided_unit_keeps_higher_attack():
    """双攻不等时仍按面板较高攻结算，职业判定不参与（既有口径逐位不变）。"""
    src = {"dictionary": {"7629": {"job": "26-23"}}, "job_types": JOB_TYPES}
    unit = {"uid": "0:1", "race_id": 7629, "panel": {"超物攻": 900, "超魔攻": 100}}
    lineup._fill_attack_kind(src, unit)
    assert "attack_kind" not in unit
    attacker = make_unit(0, 1, 0, hp=10 ** 6, pa=900, ma=100)
    target = make_unit(1, 2, 0, hp=10 ** 6, pa=10, ma=20, pd=100, md=100)
    engine = Engine(make_input([attacker, target], rules={"restraint": "off"}), {})
    engine.begin()
    value = engine.strike("0:1", "1:2", 1.0, "测试",
                          judgment={"critical": False, "block": False})
    assert value == 800                          # 超物攻 900 − 超物防 100


def test_equal_attack_unit_engine_run_has_zero_unsupported():
    """补到 attack_kind 的双攻相等单位装入 Engine 实打：有伤害、unsupported 为 0。"""
    src = {"dictionary": {"7629": {"job": "26-23"}}, "job_types": JOB_TYPES}
    unit = {"uid": "1:1", "team": 1, "fighter_id": 1, "race_id": 7629, "name": "7629", "slot": 0,
            "panel": {"生命": 5000, "超物攻": 500, "超魔攻": 500, "超物防": 10, "超魔防": 10},
            "skills": {"normal": {"id": 1, "multiplier": 1.0},
                       "ultimate": {"id": 2, "multiplier": 2.0}},
            "relation": None, "plugins": [], "tags": [], "initial": None}
    lineup._fill_attack_kind(src, unit)
    assert unit["attack_kind"] == "物"
    target = make_unit(0, 2, 0, hp=5000, pa=10, ma=20, pd=100, md=900, speed=1)
    engine = Engine(make_input([target, unit], max_rounds=3, rules={"restraint": "off"}), {})
    result = engine.run()
    assert result["rounds"] >= 1
    assert result["unsupported"] == []
    damage = [event for event in result["log"]
              if event.get("type") == "伤害" and event.get("actor") == "1:1"]
    assert damage and {event["kind"] for event in damage} == {"物"}


def test_equal_attack_unit_assembles_attack_kind_and_deals_damage():
    """双攻相等单位经 lineup 补齐后可正常结算伤害，不再报「无法判断伤害类型」。"""
    src = {"dictionary": {"1": {"job": "26-23"}}, "job_types": JOB_TYPES}
    unit = {"uid": "0:1", "race_id": 1, "panel": {"超物攻": 700, "超魔攻": 700}}
    lineup._fill_attack_kind(src, unit)
    assert unit["attack_kind"] == "物"
    attacker = make_unit(0, 1, 0, hp=10 ** 6, pa=700, ma=700, attack_kind=unit["attack_kind"])
    target = make_unit(1, 2, 0, hp=10 ** 6, pa=10, pd=100)
    engine = Engine(make_input([attacker, target], rules={"restraint": "off"}), {})
    engine.begin()
    value = engine.strike("0:1", "1:2", 1.0, "测试",
                          judgment={"critical": False, "block": False})
    assert value and value > 0
    assert engine.unsupported_list == []
