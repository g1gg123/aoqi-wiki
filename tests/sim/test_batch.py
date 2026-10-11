"""批量运行与统计（合成数据）。"""
from aoqi_sim import batch
from tests.sim.simbuild import make_input, make_unit


def inp():
    return make_input([make_unit(0, 1, 0, hp=5000, pa=800), make_unit(1, 2, 0, hp=5000, pa=600)], max_rounds=5)


def test_run_batch_reproducible_and_seeds():
    a = batch.run_batch(inp(), {}, 3, 100)
    b = batch.run_batch(inp(), {}, 3, 100)
    assert [x["seed"] for x in a["battles"]] == [100, 101, 102]
    assert a == b
    assert a["summary"]["wins"][0] + a["summary"]["wins"][1] == 3 and a["summary"]["failed"] == 0


def test_run_batch_isolates_failures(monkeypatch):
    real = batch.Engine
    calls = {"n": 0}

    class Flaky(real):
        def run(self):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("故意失败")
            return real.run(self)

    monkeypatch.setattr(batch, "Engine", Flaky)
    seen = []
    out = batch.run_batch(inp(), {}, 3, 1, on_battle=lambda i, r, e: seen.append((i, r is None, e)))
    assert out["summary"]["failed"] == 1
    assert out["battles"][1]["error"].startswith("运行失败：RuntimeError")
    assert [s[0] for s in seen] == [0, 1, 2] and seen[1][1] is True


def test_summarize_units_counts():
    result = {"winner": 0, "rounds": 2, "final": {"0:1": {"alive": True}, "1:2": {"alive": False}},
              "log": [{"type": "出手", "actor": "0:1"},
                      {"type": "伤害", "actor": "0:1", "target": "1:2", "value": 300, "damage_type": "直接"},
                      {"type": "伤害", "actor": "0:1", "target": "1:2", "value": 50, "damage_type": "毁灭"},
                      {"type": "死亡", "unit": "1:2", "round": 2}]}
    units = batch.summarize_units(inp(), [result])
    me, them = units
    assert me["avg_damage_dealt"] == 350 and me["avg_actions"] == 1 and me["alive_rate"] == 1.0
    assert them["avg_damage_taken"] == 350 and them["avg_death_round"] == 2 and them["alive_rate"] == 0.0


def test_summarize_summon_uses_own_name():
    data = inp()
    data["units"][0]["name"] = "主人"
    data["units"][0]["summon"] = {"uid": "0:200", "name": "天觉自身"}
    result = {"log": [{"type": "伴生", "unit": "0:200", "owner": "0:1",
                       "kind": "天觉契约", "slot": 8}], "final": {"0:200": {"alive": True}}}
    child = batch.summarize_units(data, [result])[-1]
    assert child["name"] == "天觉自身（天觉契约）"


def test_attack_kind_resolves_equal_attack_stats():
    # 白板双攻常设成相等：单位指定 attack_kind 时按它算，不再记「无法判断伤害类型」
    from aoqi_sim.engine import Engine
    me = make_unit(0, 1, 0, hp=5000, pa=600, ma=600, attack_kind="魔")
    them = make_unit(1, 2, 0, hp=5000, pa=100, ma=100, pd=900, md=50)
    eng = Engine(make_input([me, them], max_rounds=1), {})
    eng.begin()
    value = eng.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": False, "block": False})
    assert value == 550                              # 魔攻 600 − 魔防 50
    assert not [u for u in eng.unsupported_list if "无法判断伤害类型" in u["message"]]


def test_summarize_units_includes_companions():
    result = {"winner": 0, "rounds": 1, "final": {"0:1": {"alive": True}, "0:1#异灵": {"alive": True}},
              "log": [{"type": "伴生", "unit": "0:1#异灵", "owner": "0:1", "kind": "异灵", "slot": 0},
                      {"type": "出手", "actor": "0:1#异灵"},
                      {"type": "伤害", "actor": "0:1#异灵", "target": "1:2", "value": 70, "damage_type": "直接"}]}
    units = batch.summarize_units(inp(), [result])
    alien = units[-1]
    assert alien["uid"] == "0:1#异灵" and alien["team"] == 0 and alien["name"] == "单位1（异灵）"
    assert alien["avg_damage_dealt"] == 70 and alien["avg_actions"] == 1
