# -*- coding: utf-8 -*-
"""冥皇打白板偏差修正（规格 docs/research/2026-10-16-冥皇偏差修正规格.md）的两处改动。

任务一：tools 侧的 TRIAL_PLUGIN_OVERRIDES（见 tests/sim/test_trial_plugin_overrides.py）。
任务二：月影王 6913 天命给契约精灵的[固伤提升·1200]只在契约精灵整场第 1 次出手生效。
本文件只用合成数据，不读真实 output/。
"""
from pathlib import Path

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from tests.sim.simbuild import make_input, make_unit

ROOT = Path(__file__).resolve().parents[2]
SPIRITS = ROOT / "plugins" / "spirits"

OWNER_RACE = 6913      # 寂夜御影·月影王
CONTRACT_RACE = 6919   # 魔噬血战·冥皇
# 官方天命技 926913 原文（output/lingchu.json 逐字复制）：第 2 条就是固伤提升那半句
LEGEND = ("1.拥有[灵初被动]；\n"
          "2.若携带契约精灵，则在进入战斗时召唤契约精灵，并令自身的契约精灵永久获得[固伤提升·1200]；\n"
          "3.进入战斗时，获得[战略闪避]（持续1个大回合；可消耗440点[强化之力]强化至永久生效）；"
          "若携带契约精灵，则额外令自身获得[集中·全体]（持续2个己阵完整回合），并令己阵获得600点[闪避灵力]；")
CLAUSE_ID = "子句:6913:legend:2"
SPIRIT_ID = "精灵:6913:月影王"


def plugin_ids(unit):
    return [item if isinstance(item, str) else item["id"] for item in unit["plugins"]]


def owner():
    """月影王本体：天命原文照实传，让通用翻译有机会挂它那份子句插件。"""
    return make_unit(0, 3282, 0, race_id=OWNER_RACE, base_race_id=OWNER_RACE)


def contract():
    return make_unit(0, 3285, 1, race_id=CONTRACT_RACE, base_race_id=CONTRACT_RACE,
                     relation={"kind": "契约", "owner": "0:3282"})


def foe():
    return make_unit(1, 10001, 0, hp=10 ** 9)


def assembled(unit, with_contract=True):
    """按真实装配路径挂插件；返回 (unit, assemble 结果)。"""
    unit = dict(unit)
    return unit, assemble_unit(unit, LEGEND, (), ())


def build_engine(with_contract=True, ultimate=3.0):
    units = [owner(), foe()]
    if with_contract:
        units.insert(1, contract())
    for unit in units:
        unit["skills"]["ultimate"]["multiplier"] = ultimate
        assemble_unit(unit, LEGEND if unit["race_id"] == OWNER_RACE else "", (), ())
    engine = Engine(make_input(units, max_rounds=1), load_dir(str(SPIRITS)))
    return engine


def damage_events(engine, actor, target, rounds=1):
    """让 actor 连续出手 rounds 次，返回每次的伤害事件。"""
    out = []
    for _ in range(rounds):
        before = len(engine.log)
        engine.execute(actor, "ultimate", actor.spec["skills"]["ultimate"], targets=[target],
                       judgments=[{"critical": False, "block": False, "dodge": False}],
                       applied=[1])
        events = [e for e in engine.log[before:] if e.get("type") == "伤害"]
        out.append(events[0] if events else None)
    return out


# ------------------------------------------------------------------ 任务二

def test_月影王装配不再产生固伤提升的子句插件():
    """register 覆盖了天命原句后，通用翻译不再挂 子句:6913:legend:2，换成精灵插件。"""
    unit, out = assembled(owner())
    ids = plugin_ids(unit)
    assert SPIRIT_ID in ids
    assert CLAUSE_ID not in ids
    assert out["clauses"] == [], out["clauses"]


def test_契约精灵开战获得持续一次出手的固伤提升1200():
    engine = build_engine()
    engine.begin()
    statuses = engine.statuses.get_all("0:3285", "固伤提升")
    assert len(statuses) == 1, ascii([(s.name, s.source) for s in statuses])
    status = statuses[0]
    assert status.params.get("value") == 1200
    assert status.duration == {"unit": "出手", "left": 1}
    # 月影王自己不该有这份固伤
    assert engine.statuses.get_all("0:3282", "固伤提升") == []


def test_只有契约精灵自己的出手递减并移除不影响月影王():
    """「出手」时长在持有者（契约精灵）自己的出手结算后递减，不是在月影王出手时。"""
    engine = build_engine()
    engine.begin()
    moon, ming = engine.units["0:3282"], engine.units["0:3285"]

    engine.execute(moon, "ultimate", moon.spec["skills"]["ultimate"], targets=["1:10001"],
                   judgments=[{"critical": False, "block": False, "dodge": False}], applied=[1])
    assert engine.statuses.has("0:3285", "固伤提升"), "月影王出手就扣掉了契约精灵的固伤"

    engine.execute(ming, "ultimate", ming.spec["skills"]["ultimate"], targets=["1:10001"],
                   judgments=[{"critical": False, "block": False, "dodge": False}], applied=[1])
    assert not engine.statuses.has("0:3285", "固伤提升"), "契约精灵出手结算后没有移除"


def test_第1次出手带固伤第2次不带():
    engine = build_engine(ultimate=3.0)
    engine.begin()
    first, second = damage_events(engine, engine.units["0:3285"], "1:10001", rounds=2)
    assert first is not None and second is not None
    assert [n for n in first["notes"] if n.startswith("固伤提升")] == ["固伤提升 360000.0"]
    assert not [n for n in second["notes"] if n.startswith("固伤提升")], second["notes"]
    # 两次的其余条件和倍率都一样，预测值只差那一格固伤
    assert first["predicted"] - second["predicted"] == 360000, (first["predicted"],
                                                                second["predicted"])


def test_没有契约精灵时不发放():
    engine = build_engine(with_contract=False)
    engine.begin()
    assert engine.statuses.get_all("0:3282", "固伤提升") == []
