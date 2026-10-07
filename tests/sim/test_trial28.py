"""trial-28 免疫与闪避实验的合成回归测试。"""
from pathlib import Path

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI
from aoqi_sim.plugins import load_dir
from aoqi_sim.replay import replay
from aoqi_sim.skills import split_clauses
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_replay import battle, by_key, rec


ROOT = Path(__file__).resolve().parents[2]
SPIRITS = ROOT / "plugins" / "spirits"
MOON_CLAUSE = ("出手后，令自身获得[集中·全体]（持续2个己阵完整回合），"
               "并令己阵获得800点[闪避灵力]（可触发3次）")


def test_extra_complete_turn_does_not_spend_dodge_resource():
    owner = make_unit(0, 1, 0)
    enemy = make_unit(1, 2, 0, hp=10 ** 7)
    engine = Engine(make_input([owner, enemy], max_rounds=1,
                               resources={"0": {"闪避灵力": {"value": 1000}},
                                          "1": {"闪避灵力": {"value": 1000}}}), {})
    engine.halt_on_end = False
    api = HandlerAPI(engine, owner["uid"])

    def grant_after_first_owner_turn(api, ctx):
        if ctx["event_team"] == 0 and api.turn_number(0) == 1:
            api.grant_extra_turn(0, owner["uid"], "完整回合后", "trial-28")

    api.on("完整回合结束", grant_after_first_owner_turn)
    engine.handler_bindings.append(api)

    engine.run()

    assert engine.resources[0]["闪避灵力"]["value"] == 500
    assert engine.resources[1]["闪避灵力"]["value"] == 500


def test_moon_king_ultimate_grants_dodge_power_and_concentration_three_times():
    owner = make_unit(0, 1, 0, race_id=6913)
    clauses = split_clauses(MOON_CLAUSE)
    assert clauses == [MOON_CLAUSE]
    owner["skills"]["ultimate"]["clauses"] = clauses
    assembled = assemble_unit(owner, "", (), ())
    plugin_ids = [item if isinstance(item, str) else item["id"] for item in owner["plugins"]]
    assert "精灵:6913:月影王" in plugin_ids
    assert assembled["clauses"] == []

    engine = Engine(make_input([owner, make_unit(1, 2, 0, hp=10 ** 7)],
                               resources={"0": {"闪避灵力": {"value": 0}}, "1": {}}),
                    load_dir(str(SPIRITS)))
    engine.begin()
    actor = engine.units["0:1"]

    for attempt in range(1, 6):
        engine.execute(actor, "ultimate", actor.spec["skills"]["ultimate"],
                       targets=["1:2"], judgments=[{"critical": False, "block": False,
                                                    "dodge": False}], applied=[1])
        # 800 点闪避灵力与[集中·全体]都只给前 3 次（试用 trial-29 yyw-vs-wzmm：第 4 次起不再挂闪避灵力 buff 200141）
        assert engine.resources[0]["闪避灵力"]["value"] == min(attempt, 3) * 800
        assert engine.statuses.has(actor.uid, "集中·全体") is (attempt <= 3)
        engine.remove_status(actor.uid, "集中·全体", "测试")


def test_replay_psychic_revives_dead_owner_before_syncing_representer_hp():
    owner = make_unit(0, 1, 0)
    owner["psychic"] = {"skill_id": 220481, "spec": {
        "rules": [], "trigger": {"kind": "threshold", "n": 1},
        "effect": {"clear": [], "shield": {"rate": 0.5, "base": "base_hp"},
                   "revive": {"rate": 0.2, "base": "base_hp"}}}}
    foe = make_unit(1, 2, 0, hp=10 ** 7)
    death = rec(1, (1, 2), 102, [((0, 1), 1000, 0)],
                turn=1, queues={0: [1], 1: []})
    psychic = {"index": 2, "path": "$/fr/0/rl/2", "kind": "representer_event",
               "execute_buffer_id": 220481, "source": {"team_id": 0, "fighter_id": 1},
               "targets": [{"kind": "fighter", "team_id": 0, "fighter_id": 1,
                            "raw": {"tn": {"ahp": 680014, "ashp": 0}}}],
               "changes": [{"path": "$/cn/rl/0", "kind": "buff_state_change",
                            "raw": {"t": 4, "prob": 6, "proa": 0, "isse": True}}], "raw": {}}
    extra = rec(3, (0, 1), 101, turn=2, regular=False,
                hits=[((1, 2), 1, 10 ** 7)], queues={0: [1], 1: []})
    report = battle([death, psychic, extra])
    report["raw"] = {"or": {"team": [
        {"id": 0, "players": [{"ppbf": {"pbid": 220481, "mp": 14, "cp": 6}, "cts": []}]},
        {"id": 1, "players": [{"cts": []}]}
    ]}}
    scene = make_input([owner, foe], resources={"0": {"闪避灵力": {"value": 1000}}, "1": {}})

    out = replay(scene, report, {})

    revived = next((event for event in out["log"]
                    if event.get("type") == "复生" and event.get("unit") == "0:1"), None)
    assert revived is not None, ascii((out["diagnostics"],
                                       [(event.get("type"), event.get("unit"), event.get("source"))
                                        for event in out["log"]]))
    assert revived["hp"] == 200
    revived_at = out["log"].index(revived)
    assert any(event.get("type") == "同步" and event.get("unit") == "0:1"
               for event in out["log"][revived_at + 1:])
    assert not any(event.get("type") == "灵盾" and event.get("unit") == "0:1"
                   for event in out["log"])
    assert by_key(out)["psychic_trigger"]["differences"] == []
    assert next(event for event in out["log"] if event.get("type") == "通灵")["unit"] == "0:1"
    # 闪避灵力的扣减改为「换边才扣」（不再区分额外完整回合），不在本测试检查

def test_dodge_resource_only_spent_when_turn_passes_to_side():
    """己阵连续的完整回合（含契约精灵、额外完整回合）只在第一次扣；中间轮到对方后再扣（trial-28～31）。"""
    owner = make_unit(0, 1, 0)
    contract = make_unit(0, 3, 1, relation={"kind": "契约", "owner": "0:1"})
    engine = Engine(make_input([owner, contract, make_unit(1, 2, 0, hp=10 ** 7)],
                               resources={"0": {"闪避灵力": {"value": 1000}}, "1": {}}), {})
    engine.begin_turn(0, "0:1")
    assert engine.resources[0]["闪避灵力"]["value"] == 500
    engine.begin_turn(0, "0:3")
    assert engine.resources[0]["闪避灵力"]["value"] == 500
    engine.begin_turn(1, "1:2")
    engine.begin_turn(0, "0:3")
    assert engine.resources[0]["闪避灵力"]["value"] == 100
