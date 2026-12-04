# -*- coding: utf-8 -*-
"""Wave 16 Phase 2 四项落地的回归锁（P0-1 / P0-2 / P0-3 / P2-2）。

① P0-2：重放 kind == "other" 的技能按三级优先级补倍率骨架（同局单位技能表 → 传入 src → 仓库 cache
   离线资源），保持 kind = "other" 与 skill_choice「其他技能」口径，且不污染原单位 spec；
② P0-3：异灵/伴生模板缺基础职业时从 owner / 图鉴补齐（companion.companion_spec 与 inputs._assemble）；
③ P2-2：「变为克制属性」在本次出手没有攻击目标时静默跳过，但 actor 缺失（开战误用）时仍报 unsupported；
④ P0-3 连带：补好 job 的异灵单位能被 actor.base_job_in 条件正常识别（不再报「事件行动者的基础职业无法识别」）。

全部用例不联网、不读仓库 cache/（离线兜底用 monkeypatch 打桩，避免真读 30 多 MB 资源）。
"""
import types

import pytest

from aoqi_sim import replay as replay_mod
from aoqi_sim.companion import companion_spec
from aoqi_sim.effects import apply_effect
from aoqi_sim.inputs import _assemble
from aoqi_sim.jobs import base_job
from aoqi_sim.plugins import matches
from aoqi_sim.replay import _resolve_other_skill, replay
from tests.sim.simbuild import make_input, make_unit


def rec(index, actor, skill, hits=(), rnd=1, turn=1, regular=True, queues=None, avg=100, ahp=None):
    """一条精灵出手（与 tests/sim/test_replay.py 同一份合成口径）。"""
    targets = [{"kind": "fighter", "team_id": t, "fighter_id": f, "critical": False, "block": False,
                "raw": {"isse": True, "ishit": True, "isIm": False,
                        "tn": {"att_hps": str(-v), "att_shps": "0", "ahp": hp}}}
               for (t, f), v, hp in hits]
    qa = None
    if queues is not None:
        qa = [{"side": "left", "team_id": 0, "fighter_ids": list(queues.get(0, []))},
              {"side": "right", "team_id": 1, "fighter_ids": list(queues.get(1, []))}]
    cn = {"avg": avg}
    if ahp is not None:
        cn["ahp"] = ahp
    return {"index": index, "path": "$/fr/0/rl/%d" % index, "kind": "skill", "skill_id": skill,
            "source": {"team_id": actor[0], "fighter_id": actor[1]},
            "reported_round_number": rnd, "reported_player_round_number": turn,
            "from_normal_queue": regular, "queue_after": qa, "targets": targets, "raw": {"cn": cn}}


def battle(records):
    return {"battle_id": "synthetic", "team_speeds": [{"team_id": 0, "sp": 200}, {"team_id": 1, "sp": 100}],
            "actions": records}


def by_key(result):
    return {c["key"]: c for c in result["checks"]}


def unsupported_messages(result):
    return [e.get("message") for e in result.get("log") or [] if e.get("type") == "不支持"]


def missing_multiplier(result):
    """合成输入没有属性克制表，场景会另报一条「属性克制按 1 计」；这里只看倍率缺口。"""
    return [m for m in unsupported_messages(result) if "伤害倍率未知" in m]


def skill_units(extra_skill_id=0, extra_multiplier=0.0):
    """0:1 出手（战报技能号 555 不在自己的技能槽里），0:3 持有 555 —— 同局单位技能表兜底的数据。"""
    actor = make_unit(0, 1, 0)
    holder = make_unit(0, 3, 1)
    if extra_skill_id:
        holder["skills"]["normal"] = {"id": int(extra_skill_id), "multiplier": extra_multiplier}
    tank = make_unit(1, 2, 0, hp=10 ** 6,
                     initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 0})
    return [actor, holder, tank]


# ---------------------------------------------------------------- ① P0-2 replay 的 other 技能兜底


def test_other_skill_resolved_from_same_battle_units(monkeypatch):
    """同局另一单位持有该技能：零 I/O 补齐倍率，结算伤害，skill_choice 仍按「其他技能」跳过。"""
    monkeypatch.setattr(replay_mod, "offline_skill_src", lambda: None)
    units = skill_units(extra_skill_id=555, extra_multiplier=2.0)
    records = [rec(1, (0, 1), 555, [((1, 2), 500, 10 ** 6 - 500)], queues={0: [3], 1: []})]

    result = replay(make_input(units), battle(records), {})
    checks = by_key(result)

    # 幂等：原单位的技能条目没有被加上审计字段（兜底走的是浅拷贝）
    assert units[1]["skills"]["normal"] == {"id": 555, "multiplier": 2.0}
    # 倍率补齐后引擎不再报「伤害倍率未知」，格挡之力成本算得出来（以前 skip「倍率未知」）
    assert missing_multiplier(result) == []
    assert "倍率未知" not in checks["block_power"]["skipped"]
    assert (checks["block_power"]["checked"], checks["block_power"]["matched"]) == (1, 1)
    # kind 仍是 other：skill_choice 口径不变
    assert checks["skill_choice"]["skipped"] == {"其他技能": 1}


def test_resolve_other_skill_returns_shallow_copy(monkeypatch):
    """_resolve_other_skill 返回浅拷贝并写 multiplier_source，不改原单位 spec。"""
    monkeypatch.setattr(replay_mod, "offline_skill_src", lambda: None)
    spec = {"skills": {"normal": {"id": 555, "multiplier": 2.0}}}
    engine = types.SimpleNamespace(units={"0:3": types.SimpleNamespace(spec=spec)})

    skill = _resolve_other_skill(555, engine)

    assert skill["id"] == 555 and skill["multiplier"] == 2.0
    assert skill["multiplier_source"] == "同局单位技能表"
    assert skill is not spec["skills"]["normal"]
    assert "multiplier_source" not in spec["skills"]["normal"]


def test_other_skill_resolved_from_src_argument(monkeypatch):
    """传入 src 时按官方原文补齐（第二级优先级；同局没有该技能）。"""
    monkeypatch.setattr(replay_mod, "offline_skill_src", lambda: None)
    units = skill_units()
    records = [rec(1, (0, 1), 777, [((1, 2), 500, 10 ** 6 - 500)], queues={0: [3], 1: []})]
    src = {"skills": {"777": {"desc": "攻击1位精灵，造成250%攻击伤害"}}, "skill_class": None}

    result = replay(make_input(units), battle(records), {}, src=src)
    checks = by_key(result)

    assert missing_multiplier(result) == []
    assert "倍率未知" not in checks["block_power"]["skipped"]
    assert (checks["block_power"]["checked"], checks["block_power"]["matched"]) == (1, 1)


def test_other_skill_unknown_still_reports_missing_multiplier(monkeypatch):
    """三级都拿不到倍率（sid=999）：保持旧行为，仍报「技能 999 的伤害倍率未知」。"""
    monkeypatch.setattr(replay_mod, "offline_skill_src", lambda: None)
    units = skill_units()
    records = [rec(1, (0, 1), 999, [((1, 2), 500, 10 ** 6 - 500)], queues={0: [3], 1: []})]

    result = replay(make_input(units), battle(records), {})

    assert "技能 999 的伤害倍率未知" in unsupported_messages(result)
    assert result["unsupported_count"] == 1


# ---------------------------------------------------------------- ② P0-3 伴生/异灵补职业


def alien_owner(job="19,29-24", companion_job=None):
    owner = make_unit(0, 1, 0, race_id=7355)
    owner["job"] = job
    template = {"skills": {"normal": {"id": 107356}, "ultimate": {"id": 207356}}, "plugins": []}
    if companion_job is not None:
        template["job"] = companion_job
    owner["companion"] = template
    return owner


def test_companion_spec_inherits_owner_job_for_alien():
    """companion_spec(kind="异灵") 在模板缺 job 时继承本体 job；模板自带时不覆盖。"""
    owner = alien_owner(job="19,29-24")
    alien = companion_spec(owner, "异灵", "0:2", 1)

    assert alien["job"] == "19,29-24"
    assert base_job(alien["job"]) == "神盾"
    # 深拷贝：不改入参模板
    assert "job" not in owner["companion"]

    own = alien_owner(job="19,29-24", companion_job="21")
    assert companion_spec(own, "异灵", "0:2", 1)["job"] == "21"    # 模板自带时以模板为准


def assembled_pair(owner_race=7355, alien_race=7356):
    owner = make_unit(0, 1, 0, race_id=owner_race)
    owner["skills"] = {"normal": {"id": 107355}, "ultimate": {"id": 207355}}
    owner["companion"] = {"skills": {"normal": {"id": 107356}, "ultimate": {"id": 207356}},
                          "plugins": [], "race_id": alien_race}
    alien = make_unit(0, 2, 1, race_id=alien_race)
    alien["relation"] = {"kind": "异灵", "owner": "0:1"}
    alien["skills"] = {"normal": {"id": 107356}, "ultimate": {"id": 207356}}
    return owner, alien


def test_assemble_fills_alien_and_companion_job_from_dictionary():
    """_assemble：异灵单位（第一遍 continue 掉了）与 owner["companion"] 都按 raceId 从图鉴补 job。"""
    owner, alien = assembled_pair()
    src = {"dictionary": {"7355": {"raceId": 7355, "job": "19,29-24"},
                          "7356": {"raceId": 7356, "job": "21"}},
           "skills": {}, "ideals": {}, "cfg": None}

    _assemble(src, [owner, alien], set(), ())

    assert alien["job"] == "21"
    assert base_job(alien["job"]) == "神速"
    assert owner["companion"]["job"] == "21"


def test_assemble_companion_job_falls_back_to_owner_job():
    """模板 raceId 与本体 raceId+1 都查不到图鉴时，伴生模板兜底用本体 job。"""
    owner, alien = assembled_pair()
    # 图鉴只有本体（7355）的职业；伴生 raceId 7356 与「本体 + 1」都查不到 ⇒ 走本体职业兜底
    src = {"dictionary": {"7355": {"raceId": 7355, "job": "23"}}, "skills": {}, "ideals": {}, "cfg": None}

    _assemble(src, [owner, alien], set(), ())

    assert owner["job"] == "23"
    assert owner["companion"]["job"] == "23"
    # 图鉴查不到、模板也没有 ⇒ 异灵退回本体职业
    assert alien["job"] == "23"


# ---------------------------------------------------------------- ③ P2-2 变为克制属性静默跳过


def effect_engine(targets):
    """只提供 apply_effect 这条分支需要的两个成员。"""
    records = []
    engine = types.SimpleNamespace(
        current_targets=list(targets),
        units={},
        unsupported=lambda message, source: records.append(message))
    return engine, records


def test_element_restrain_effect_silent_without_action_target():
    """出手前没有攻击目标（辅助技能/空目标记录）：静默跳过，不写 unsupported。"""
    engine, records = effect_engine([])
    ctx = {"actor": types.SimpleNamespace(uid="0:1"), "target": None}

    apply_effect(engine, {"effect": "变为克制属性"}, [], ctx, "精灵:6576:我自不休")

    assert records == []


def test_element_restrain_effect_still_reports_without_actor():
    """开战等没有事件行动者的场景仍然报「变为克制属性没有事件目标」。"""
    engine, records = effect_engine([])
    apply_effect(engine, {"effect": "变为克制属性"}, [], {"target": None}, "开战")

    assert records == ["变为克制属性没有事件目标"]


def test_element_restrain_effect_reports_when_targets_exist_but_target_missing():
    """有出手目标却没有 ctx target（口径异常）：仍要报，不能被静默分支吃掉。"""
    engine, records = effect_engine(["1:2"])
    ctx = {"actor": types.SimpleNamespace(uid="0:1"), "target": None}

    apply_effect(engine, {"effect": "变为克制属性"}, [], ctx, "精灵:6576:我自不休")

    assert records == ["变为克制属性没有事件目标"]


# ---------------------------------------------------------------- ④ 异灵的基础职业可被条件识别


def test_alien_base_job_condition_matches_after_companion_spec():
    """companion_spec 建出来的异灵：actor.base_job_in 能判出基础职业，不再报无法识别。"""
    owner = alien_owner(job="21")
    alien = companion_spec(owner, "异灵", "0:2", 1)
    reports = []

    actor = types.SimpleNamespace(uid="0:2", spec=alien)
    ok = matches({"actor.base_job_in": ["神速"]}, {"actor": actor},
                 report_unsupported=lambda *args: reports.append(args))

    assert ok is True
    assert reports == []


def test_alien_base_job_condition_matches_after_assemble():
    """_assemble 建出来的异灵（job 来自图鉴 7356=21）同样能命中 actor.base_job_in。"""
    owner, alien = assembled_pair()
    src = {"dictionary": {"7356": {"raceId": 7356, "job": "21"}}, "skills": {}, "ideals": {}, "cfg": None}
    _assemble(src, [owner, alien], set(), ())
    reports = []

    actor = types.SimpleNamespace(uid="0:2", spec=alien)
    ok = matches({"actor.base_job_in": ["神速", "神攻"]}, {"actor": actor},
                 report_unsupported=lambda *args: reports.append(args))

    assert ok is True
    assert reports == []


def test_alien_without_job_still_reports_for_condition():
    """反向锁：没有职业的异灵仍按「事件行动者的基础职业无法识别」上报（假阳性不能吞掉真缺口）。"""
    alien = make_unit(0, 2, 1, race_id=7356)
    alien["relation"] = {"kind": "异灵", "owner": "0:1"}
    reports = []

    actor = types.SimpleNamespace(uid="0:2", spec=alien)
    ok = matches({"actor.base_job_in": ["神速"]}, {"actor": actor},
                 report_unsupported=lambda *args: reports.append(args))

    assert ok is False
    assert [item[2] for item in reports] == ["事件行动者的基础职业无法识别"]
