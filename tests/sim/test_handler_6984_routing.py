# -*- coding: utf-8 -*-
"""R2-A1-2：6984 族路由到 `handler:6986`，并清除「龙尊觉醒未实现」虚假 unsupported。

背景一：`race_6986.py` 的 `on_start` 原先每场无条件 `api.unsupported("…[龙尊觉醒]按极限战力选人未实现")`，
但它下面紧接着就实现了按职业优先级 + 极限战斗力挑决战之敌 —— 这是**虚假误报**，
让 6984/6986/7433/7338 全族每场都对不上「unsupported 为空」的门禁。

背景二：`RACE_IDS = (6986, 7433)` 只精确覆盖两个编号。6984 本体在测试桩/旧配置里可能没有
`base_race_id`（成品输入一定有，`_assemble` 会按图鉴 `groupRaceId` 写），新增
`BASE_RACE_IDS = (6984,)` 后：
* `handlers.handler_for` 对 `base_race_id=6984` 的皮肤（7338/7685/7113）直接回退到它；
* `assemble.base_handler_race` 让「本体 6984 自身没有注册处理器」的单位也落到 `handler:6986`。

本文件锁：
1. 处理器声明 `BASE_RACE_IDS = (6984,)`，`handler_for` 对 6984 族皮肤回退到它；
2. `assemble_unit` 对 6984 本体与 7338 皮肤都挂 `handler:6986`；
3. 正常对局（敌阵有 `power_max`）**零**「龙尊觉醒」相关 unsupported；
4. 敌阵确实缺极限战斗力时只发**一条**诊断，且文案如实说明退化口径（不是「未实现」）。
"""
import pytest

from aoqi_sim.assemble import assemble_unit, base_handler_race
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import handler_for, load_handlers
from tests.sim.simbuild import make_input, make_unit

# 6984 族：本体 6984，逆时空 6986，炫彩 7433，皮肤 7338/7685，早期 7113（groupRaceId 全部 = 6984）
FAMILY_SKINS = (7338, 7685, 7113)


@pytest.fixture(scope="module")
def registry():
    return load_handlers()


def test_handler_declares_base_race_6984(registry):
    """处理器把 6984 登记为本体（皮肤/形态靠 BASE_RACE_IDS 回退）。"""
    mod = registry[6986]
    assert getattr(mod, "BASE_RACE_IDS", ()) == (6984,)
    assert mod.RACE_IDS == (6986, 7433)


@pytest.mark.parametrize("race", FAMILY_SKINS)
def test_family_skin_routes_to_handler_6986_by_group_race(registry, race):
    """skin(base_race_id=6984) → handler_for 按 BASE_RACE_IDS 回退到 6986 的实现。"""
    spec = {"race_id": race, "base_race_id": 6984, "slot": 0, "uid": "0:1"}
    assert handler_for(spec, registry) is registry[6986]


@pytest.mark.parametrize("race", (6986, 7433))
def test_registered_races_still_hit_themselves(registry, race):
    """RACE_IDS 里的编号仍然精确命中（既有行为不变）。"""
    spec = {"race_id": race, "base_race_id": 6984, "slot": 0, "uid": "0:1"}
    assert handler_for(spec, registry) is registry[6986]


def test_unknown_race_does_not_get_a_handler(registry):
    """不在 6984 族、也不在 RACE_IDS 的编号不猜。"""
    spec = {"race_id": 9999, "base_race_id": 1234, "slot": 0, "uid": "0:1"}
    assert handler_for(spec, registry) is None


def _assemble_search(race, base_race=6984):
    """用最小单位装配，返回 (单位, 装配结果)；技能与原文都按真实结构给。"""
    unit = {"uid": "0:1", "team": 0, "fighter_id": 1, "race_id": race, "base_race_id": base_race,
            "name": "雷", "slot": 0, "panel": {"生命": 1000},
            "skills": {"normal": {"id": 106984, "multiplier": 3.33, "clauses": []},
                       "ultimate": {"id": 206984, "multiplier": 6.66, "clauses": []}},
            "relation": None, "plugins": [], "tags": [], "initial": None}
    audit = []
    out = assemble_unit(unit, "1.拥有[灵初被动]和[龙尊觉醒]", set(), {6986, 7433},
                        base_of=lambda r: 6984, audit_handlers=audit)
    return unit, out


def test_base_handler_race_ignores_already_registered_base(registry):
    """本体自己已注册处理器（6248/6362/7560）时不做兜底，交给精确命中分支。"""
    assert base_handler_race(6984, set(registry)) == 6986
    assert base_handler_race(6248, set(registry)) is None
    assert base_handler_race(7560, set(registry)) is None
    assert base_handler_race(9999, set(registry)) is None


@pytest.mark.parametrize("race", (6984, 7338))
def test_assemble_attaches_handler_6986_to_family(race):
    """装配：6984 本体与 7338 皮肤都挂 handler:6986（皮肤技能号不同也照样挂）。"""
    unit, out = _assemble_search(race)
    assert unit["handlers"] == ["handler:6986"]
    assert out.get("handler_race_id") == 6986


def test_assemble_records_alias_reason_for_skin():
    """走 BASE_RACE_IDS 兜底时会记一条 alias（说明按本体归一，而不是技能原文一致）。"""
    aliases = []
    unit = {"uid": "0:1", "team": 0, "fighter_id": 1, "race_id": 6984, "base_race_id": 6984,
            "name": "雷", "slot": 0, "panel": {"生命": 1000},
            "skills": {"normal": {"id": 106984, "multiplier": 3.33, "clauses": []},
                       "ultimate": {"id": 206984, "multiplier": 6.66, "clauses": []}},
            "relation": None, "plugins": [], "tags": [], "initial": None}
    assemble_unit(unit, "1.拥有[灵初被动]和[龙尊觉醒]", set(), {6986, 7433},
                  base_of=lambda r: 6984, handler_aliases=aliases)
    assert aliases and aliases[0]["handler_race"] == 6986
    assert "同本体" in aliases[0]["reason"]


def _lei_engine(foe_power_max=20000):
    """0:1 是 6984 雷，敌阵 1:2 带（或不带）极限战斗力。"""
    lei = make_unit(0, 1, 0, hp=10 ** 6, normal=3.33, ultimate=6.66, race_id=6984,
                    tags=["龙尊"], handlers=["handler:6986"])
    foe = make_unit(1, 2, 0, hp=10 ** 6, job=4)
    if foe_power_max is not None:
        foe["power_max"] = foe_power_max
    engine = Engine(make_input([lei, foe], rules={"restraint": "off"}), {})
    engine.begin()
    return engine


def test_normal_battle_reports_no_fake_dragon_awakening():
    """正常对局（敌阵有极限战斗力）：不再出现「龙尊觉醒…未实现」的虚假 unsupported。"""
    engine = _lei_engine()
    messages = [item["message"] for item in engine.unsupported_list]
    assert not any("龙尊觉醒" in message for message in messages), messages
    assert engine.statuses.get("1:2", "决战之敌") is not None


def test_missing_power_max_reports_one_line_only():
    """敌阵确实缺极限战斗力时只发一条诊断，文案是「缺数据、改按格子顺序」，不是「未实现」。"""
    engine = _lei_engine(foe_power_max=None)
    messages = [item["message"] for item in engine.unsupported_list if "龙尊觉醒" in item["message"]]
    assert len(messages) == 1
    assert "极限战斗力" in messages[0] and "格子顺序" in messages[0]
    assert "未实现" not in messages[0]


def test_run_end_to_end_has_no_dragon_awakening_noise():
    """整场跑完（run 而非 begin）也不出现龙尊觉醒虚假上报。"""
    lei = make_unit(0, 1, 0, hp=10 ** 5, normal=3.33, ultimate=6.66, race_id=6984,
                    tags=["龙尊"], handlers=["handler:6986"])
    foe = make_unit(1, 2, 0, hp=10 ** 4, job=4, power_max=20000)
    result = Engine(make_input([lei, foe], max_rounds=2, rules={"restraint": "off"}), {}).run()
    messages = [item["message"] for item in result["unsupported"]]
    assert not any("龙尊觉醒" in message for message in messages), messages

def test_registered_skin_7433_uses_its_own_registered_race():
    """7433（[炫彩]夕辉映影·雷）本来就在 RACE_IDS 里，精确命中 handler:7433（同一模块，效果相同）。

    这条锁住「新增 BASE_RACE_IDS 没有抢走既有精确命中」：7433 与 6986 是同一模块的两个注册编号，
    装配写进单位的是它自己的编号，引擎 `registry.get(7433)` 拿到的仍是 race_6986 模块。
    """
    unit, out = _assemble_search(7433)
    assert unit["handlers"] == ["handler:7433"]
    assert out.get("handler_race_id") == 7433
