import random

import pytest

from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin
from aoqi_sim.replay import replay
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_replay import battle, rec


INSTANT_UP = 3999999
V0 = 500


PROBABILITY_CLAUSES = [
    ("出手前，有75%概率获得[瞬杀]（持续1次攻击）", 0.75, []),
    ("出手前，有25%概率获得[瞬杀]（持续1次攻击", 0.25, []),
    ("出手前，有75%概率获得[瞬杀]（持续1次攻击）", 0.75, []),
    ("出手前，令目标获得[疗愈衰减·60%]，并有75%概率令自身获得[瞬杀]（持续1次出手）",
     0.75, []),
]


def _instant_effect(plugin):
    return next(effect for trigger in plugin["triggers"] for effect in trigger["do"]
                if effect.get("name") == "瞬杀")


def _engine(chance=None, seed=0, final_down=None):
    engine = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=100000000)], seed=seed), {},
                    handlers={}, scene_handlers={})
    engine.begin()
    if final_down is not None:
        engine.add_final_down("1:2", final_down, "合成测试")
    params = {"value": INSTANT_UP}
    if chance is not None:
        params["chance"] = chance
    engine.add_status("0:1", Status("瞬杀", "合成测试", charges=1, params=params), "合成测试")
    return engine


def _damage_event(engine):
    return next(event for event in reversed(engine.log) if event.get("type") == "伤害")


def test_probability_instant_translates_only_the_four_supported_clauses():
    for index, (clause, chance, expected_rest) in enumerate(PROBABILITY_CLAUSES, 1):
        plugin, rest = translate_partial(clause, "ultimate", "子句:7346:ultimate:%d" % index)

        assert plugin is not None
        effect = _instant_effect(plugin)
        assert effect["charges"] == 1
        assert effect["duration"] == {"unit": "出手", "left": 1}
        assert effect["params"] == {"value": INSTANT_UP, "chance": chance}
        assert plugin["triggers"][0]["when"] == "出手前"
        assert plugin["triggers"][0]["if"]["skill.kind"] == "ultimate"
        assert rest == expected_rest
        if chance == 0.75 and index == 4:
            assert plugin["triggers"][0]["do"][0]["name"] == "疗愈衰减"


def test_unrelated_probability_clause_stays_untranslated():
    clause = "出手前，有50%概率获得[免疫]（持续1次攻击）"

    assert translate_partial(clause, "ultimate", "子句:1:ultimate:1") == (None, [clause])


@pytest.mark.parametrize("chance, expected", [(1.0, V0 + INSTANT_UP), (0.0, V0)])
def test_probability_instant_runtime_roll_obeys_zero_and_one(chance, expected):
    engine = _engine(chance=chance, seed=17)

    predicted = engine.strike("0:1", "1:2", 1.0, "合成测试")

    event = _damage_event(engine)
    assert predicted == expected
    assert event["predicted"] == expected
    assert event["instant_roll"] is (chance == 1.0)
    assert any("随机" in note for note in event["notes"])
    assert not engine.statuses.has("0:1", "瞬杀")


def test_probability_instant_runtime_roll_is_reproducible_with_the_same_seed():
    results = []
    for _ in range(2):
        engine = _engine(chance=0.5, seed=2026)
        engine.strike("0:1", "1:2", 1.0, "合成测试")
        results.append((_damage_event(engine)["instant_roll"], _damage_event(engine)["predicted"]))

    assert results[0] == results[1]


def test_injected_judgment_without_applied_damage_still_uses_random_roll():
    seed = 37
    engine = _engine(chance=0.5, seed=seed)
    expected = random.Random(seed).random() < 0.5

    engine.strike("0:1", "1:2", 1.0, "合成测试",
                  judgment={"critical": False, "block": False})

    event = _damage_event(engine)
    assert event["instant_roll"] is expected
    assert any("随机" in note for note in event["notes"])


@pytest.mark.parametrize("applied_value, expected_roll", [
    (V0 + INSTANT_UP, True),
    (V0, False),
])
def test_probability_instant_replay_infers_trigger_from_applied_damage(applied_value, expected_roll):
    engine = _engine(chance=0.0)

    engine.strike("0:1", "1:2", 1.0, "合成测试",
                  judgment={"critical": False, "block": False}, applied_value=applied_value)

    event = _damage_event(engine)
    assert event["instant_roll"] is expected_roll
    assert any("战报反推" in note for note in event["notes"])
    assert not engine.statuses.has("0:1", "瞬杀")


def test_probability_instant_replay_threshold_includes_final_damage_reduction():
    threshold = int((V0 + INSTANT_UP / 2.0) * 0.82)
    outcomes = []
    for actual in (threshold, threshold - 1):
        engine = _engine(chance=0.0, final_down=0.18)
        engine.strike("0:1", "1:2", 1.0, "合成测试",
                      judgment={"critical": False, "block": False}, applied_value=actual)
        outcomes.append(_damage_event(engine)["instant_roll"])

    assert threshold == 1640409
    assert outcomes == [True, False]


def test_replay_damage_sample_exports_probability_instant_roll_and_source():
    instant_plugin = load_plugin({
        "id": "合成:概率瞬杀", "name": "合成概率瞬杀", "status": "待验证",
        "triggers": [{"when": "开战", "target": "自身", "do": [
            {"effect": "加状态", "name": "瞬杀", "charges": 1,
             "params": {"value": INSTANT_UP, "chance": 0.5}}
        ]}]
    })
    actor = make_unit(0, 1, 0, plugins=["合成:概率瞬杀"])
    target = make_unit(1, 2, 0, hp=100000000)
    damage = V0 + INSTANT_UP
    data = make_input([actor, target])
    report = battle([rec(12, (0, 1), 101, [((1, 2), damage, 100000000 - damage)], rnd=3)])

    result = replay(data, report, {"合成:概率瞬杀": instant_plugin})

    sample = result["damage_samples"][0]
    assert sample["actual"] == damage
    assert sample["instant_roll"] is True
    assert any("战报反推" in note for note in sample["notes"])


def test_non_probability_instant_keeps_unconditional_damage_and_consumption():
    engine = _engine()

    predicted = engine.strike("0:1", "1:2", 1.0, "合成测试")

    event = _damage_event(engine)
    assert predicted == V0 + INSTANT_UP
    assert event["instant_roll"] is None
    assert not engine.statuses.has("0:1", "瞬杀")
