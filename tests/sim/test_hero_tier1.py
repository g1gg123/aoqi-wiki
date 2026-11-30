# -*- coding: utf-8 -*-
"""英雄技 307502 词条[执御次元]的两条「通灵」触发器的阵营回归锁（2026-11-29 C-1）。

官方词条：「己阵通灵师累计通灵次数达到 3 时，令灵初王者次元获得[集中·全体]（持续 2 个敌阵完整回合）
和 2 次[免伤]」。

引擎对**双方**的通灵事件都广播同一「通灵」时机（`engine.py:4165-4169` 遍历全部绑定、
`engine.py:4177` 再遍历 `self.bindings`），所以两条触发器必须自己判「这次通灵属于哪一方」；
此前没有这个过滤，敌阵连续通灵 3 次也会给己方累加计数并提前发放三件套。

`engine.py:469` 的 fire(通灵, actor=本次通灵的通灵师, event_team=其阵营) 保证 `actor.side` 与
「本次通灵属于哪一方」等价（`psychic_runtime.py:306/363` 传 `api.team/api.owner_uid`，
`replay.py:1730` 传战报里的 team/uid），因此过滤器写成 `actor.side: 己阵` 即可。

判错方式（变异实验）：把 `plugins/entries/执御次元.json` 两条触发器的 `actor.side` 去掉，
`test_enemy_psychic_does_not_count` 必须红——它同时断言计数为 0、没有[集中·全体]、[执御次元] 还在。
"""
import json
from pathlib import Path

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ROOT = Path(__file__).resolve().parents[2]
PLUGIN_PATH = ROOT / "plugins" / "entries" / "执御次元.json"
ENTRY_ID = "词条:执御次元"
COUNTER = "执御次元·通灵次数"
SOURCE = "英雄技:307502"


@pytest.fixture(scope="module")
def registry():
    return load_dir(str(ROOT / "plugins"))


def battle(registry):
    """一方一个单位的最小对局；[执御次元] 挂在 1:902 上（与授予者阵亡与否无关，本词条只看持有者）。"""
    units = [make_unit(0, 901, 0, hp=10 ** 7), make_unit(1, 902, 0, hp=10 ** 7)]
    engine = Engine(make_input(
        units, seed=3,
        resources={"0": {"通灵之魂": {"value": 0, "max": None}},
                   "1": {"通灵之魂": {"value": 0, "max": None}}}), registry)
    engine.begin()
    engine.add_status("1:902", Status("执御次元", SOURCE, tags=("灵初", "正面")), SOURCE)
    assert engine.statuses.has("1:902", "执御次元")
    return engine


def test_plugin_keeps_own_side_filter_on_both_triggers():
    """两条「通灵」触发器都必须带 `actor.side: 己阵`（结构锁：防止后来者把过滤条件删掉又没人发现）。"""
    plugin = json.loads(PLUGIN_PATH.read_text(encoding="utf-8-sig"))
    psychics = [t for t in plugin["triggers"] if t["when"] == "通灵"]
    assert len(psychics) == 2
    for trigger in psychics:
        assert trigger["if"]["actor.side"] == "己阵", trigger["if"]


def test_enemy_psychic_does_not_count(registry):
    """敌阵连续通灵 3 次：己方计数仍为 0、不发三件套、[执御次元] 不被消耗。

    去掉过滤条件时：第 3 次敌阵通灵就会把计数推到 3 并发放[集中·全体]、消耗[执御次元] ⇒ 本用例红。
    """
    engine = battle(registry)
    for _ in range(3):
        engine.trigger_psychic(0, "0:901", "测试-敌阵通灵")
    assert engine.unit_counters[("1:902", COUNTER)] == 0, dict(engine.unit_counters)
    assert not engine.statuses.has("1:902", "集中·全体"), engine.statuses.get_all("1:902", "集中·全体")
    assert engine.statuses.stacks("1:902", "免伤") == 0
    assert engine.statuses.has("1:902", "执御次元")


def test_own_psychic_triggers_on_third(registry):
    """己阵通灵 3 次：第 3 次当次发放[集中·全体] + 2 次[免伤]，并消耗[执御次元]。

    判错方式：把计数器改成「第 4 次才发」或漏掉「消耗状态」⇒ 第 2/3 段红。
    """
    engine = battle(registry)
    for _ in range(2):
        engine.trigger_psychic(1, "1:902", "测试-己阵通灵")
    assert engine.unit_counters[("1:902", COUNTER)] == 2
    assert not engine.statuses.has("1:902", "集中·全体"), "2 次通灵时还不该发放"
    assert engine.statuses.has("1:902", "执御次元")
    engine.trigger_psychic(1, "1:902", "测试-己阵通灵")
    assert engine.statuses.has("1:902", "集中·全体")
    assert engine.statuses.stacks("1:902", "免伤") == 2
    assert not engine.statuses.has("1:902", "执御次元")


def test_qunxing_dodge_pool_is_shared_across_team(registry):
    """2026-11-30 stage2b 2b-1（bi=44724438293）：[群星闪避] 触发次数全阵共享。

    ① 两名神速各持 1 次[群星闪避]时，第一位受神攻攻击触发后，第二位同步失去[群星闪避]；
    ② 仅超神自身持 1 次[群星闪避]（超杀 207225 场景）时，神速队友受神攻攻击也可共享触发并清空全阵池。
    """
    a = make_unit(0, 101, 0, job=21, hp=10 ** 7)
    b = make_unit(0, 102, 1, job=21, hp=10 ** 7)
    enemy = make_unit(1, 201, 0, job=22, hp=10 ** 7)
    engine = Engine(make_input([a, b, enemy], seed=1), registry)
    engine.begin()

    # 场景 1：307225 给两位神速都挂上[群星闪避]，其中一位受神攻攻击后全队同步清空
    engine.add_status("0:101", Status("群星闪避", "英雄技:307225", tags=("灵初", "正面"), charges=1), "英雄技:307225")
    engine.add_status("0:102", Status("群星闪避", "英雄技:307225", tags=("灵初", "正面"), charges=1), "英雄技:307225")
    engine.fire("攻击前", actor=engine.units["1:201"], target=engine.units["0:101"])
    assert engine.statuses.get("0:101", "闪避率提升") is not None
    assert not engine.statuses.has("0:101", "群星闪避")
    assert not engine.statuses.has("0:102", "群星闪避"), "全阵共享池消耗后，另一位神速必须同步失去[群星闪避]"

    # 场景 2：超杀 207225 只给 0:101 挂 1 次，队友 0:102 受神攻攻击时可共享触发并清池
    engine.add_status("0:101", Status("群星闪避", "技能:207225", tags=("灵初", "正面"), charges=1), "技能:207225")
    engine.fire("攻击前", actor=engine.units["1:201"], target=engine.units["0:102"])
    assert engine.statuses.get("0:102", "闪避率提升") is not None
    assert not engine.statuses.has("0:101", "群星闪避")


def test_self_clone_ias_is_linked_and_excluded_from_hero_requires():
    """2026-11-30 stage2a 2a-2（bi=44723650510）：7682 同本体分身（ias=True）必须标为克隆并排除出 306553 门槛。"""
    from aoqi_sim.heroes import evaluate_requires
    from aoqi_sim.inputs import _identify_clones

    def _u(uid, fid, race, base_race, job, ias=False):
        return {
            "uid": uid, "team": 1, "fighter_id": fid, "name": "test", "slot": fid % 9,
            "race_id": race, "base_race_id": base_race, "job": job, "element": "25",
            "relation": None, "tags": [], "panel": {"生命": 1000000},
            "observation": {"ias": ias},
        }

    units = [
        _u("1:1", 1, 6557, 6553, "39-33", ias=False),
        _u("1:2", 2, 7690, 7690, "29-23", ias=False),
        _u("1:3", 3, 7683, 7683, "29-23", ias=False),
        _u("1:4", 4, 7682, 7666, "33", ias=False),
        _u("1:10002", 10002, 7682, 7666, "33", ias=True),
        _u("1:10003", 10003, 7682, 7666, "33", ias=True),
    ]
    warnings, linked = [], []
    _identify_clones(units, warnings, linked)
    assert units[4]["relation"] == {"kind": "克隆", "owner": "1:4", "source": "1:4"}
    assert units[5]["relation"] == {"kind": "克隆", "owner": "1:4", "source": "1:4"}
    res = evaluate_requires({"job_count_gte": {"jobs": {"神平衡": 5}}}, units, team=1)
    assert res["active"] is False and res["counts"]["jobs"]["神平衡"] == 4
