# -*- coding: utf-8 -*-
"""Wave 17 Phase 2 落地回归锁（P0-1 同本体皮肤技能槽归一 / P1-1 技能子句正则 / begin_morph 子句切换）。

① P0-1：装配单位是皮肤 7721（base_race_id=7532）、战报用同本体皮肤 7629 的超杀 207629 时，
   按同本体技能槽归类（kind=ultimate 的插件因此触发），且不污染原单位 spec；
② 保护条件：变身期（[变身契约]/[变身]）不归类；不同本体皮肤技能号不误归类；官方非攻击技不归类；
③ P1-1：SKILL_CLAUSE_ID 同时认识常规槽与技能簿两种子句 id，且不碰 legend（天命）与通灵形态子句；
④ begin_morph / end_morph：数值技能号子句随变身关闭/挂载/恢复，legend 天命子句两边都不动。

全部用例不联网、不读仓库 cache/（离线兜底一律 monkeypatch 打桩或传入最小 src 字典）。
"""
import types

from aoqi_sim import replay as replay_mod
from aoqi_sim.engine import SKILL_CLAUSE_ID, Engine
from aoqi_sim.replay import _sibling_skill_allowed, _sibling_skill_kind, replay
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


# ---------------------------------------------------------------- 合成夹具

# 最小图鉴：7532（本体）＋同本体皮肤 7629/7721＋另一本体 6874/皮肤 6877。
SKIN_SRC = {
    "dictionary": {
        "7532": {"raceId": 7532, "groupRaceId": 0, "norSkillNo": 107532, "ultSkillNo": 207532},
        "7629": {"raceId": 7629, "groupRaceId": 7532, "norSkillNo": 107629, "ultSkillNo": 207629},
        "7721": {"raceId": 7721, "groupRaceId": 7532, "norSkillNo": 107721, "ultSkillNo": 207721},
        "6874": {"raceId": 6874, "groupRaceId": 0, "norSkillNo": 106874, "ultSkillNo": 206874},
        "6877": {"raceId": 6877, "groupRaceId": 6874, "norSkillNo": 106877, "ultSkillNo": 206877},
    },
    "skills": {"207629": {"desc": "攻击1位精灵，造成400%攻击伤害"},
               "107629": {"desc": "攻击1位精灵，造成200%攻击伤害"}},
}

# 模拟挂一条「同本体皮肤超杀」子句：只在 skill.kind == ultimate 的出手结算后挂标记状态。
SKIN_MARK_PLUGIN = {
    "id": "测试:同本体皮肤超杀标记",
    "plugin": {
        "id": "测试:同本体皮肤超杀标记",
        "name": "同本体皮肤超杀标记",
        "status": "待验证",
        "triggers": [{
            "when": "出手结算后",
            "if": {"actor.is_owner": True, "skill.kind": "ultimate"},
            "target": "自身",
            "do": [{"effect": "加状态", "name": "皮肤超杀标记", "tags": ["正面"], "max_stacks": 1}],
            "limit": {"per_battle": 3},
        }],
    },
}


def skin_unit(team=0, fid=1, slot=0, race_id=7721, base_race_id=7532,
              normal=107721, ultimate=207721, plugins=None):
    """装配成某皮肤的灵初单位（技能槽用装配皮肤自己的技能号）。"""
    unit = make_unit(team, fid, slot, hp=10 ** 6, pa=1000, ma=1000, normal=2.0, ultimate=4.0)
    unit["race_id"] = race_id
    unit["base_race_id"] = base_race_id
    unit["skills"] = {"normal": {"id": normal, "multiplier": 2.0},
                      "ultimate": {"id": ultimate, "multiplier": 4.0}}
    if plugins:
        unit["plugins"] = list(plugins)
    return unit


def rec(index, actor, skill, hits=(), rnd=1, turn=1, regular=True, queues=None, avg=100, ahp=None):
    """一条精灵出手（与 tests/sim/test_wave16_fixes.py 同一份合成口径）。"""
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
    return {"battle_id": "synthetic",
            "team_speeds": [{"team_id": 0, "sp": 200}, {"team_id": 1, "sp": 100}],
            "actions": records}


def checks_of(result):
    return {c["key"]: c for c in result["checks"]}


# ---------------------------------------------------------------- ① P0-1 同本体皮肤技能号归一


def test_sibling_skill_kind_matches_same_base_slots():
    """7721 装配单位命中 7629 的普攻/超杀槽；另一本体（6877）与未知技能号不命中。"""
    unit = types.SimpleNamespace(spec={"race_id": 7721, "base_race_id": 7532})

    assert _sibling_skill_kind(unit, 107629, SKIN_SRC) == "normal"
    assert _sibling_skill_kind(unit, 207629, SKIN_SRC) == "ultimate"
    assert _sibling_skill_kind(unit, 206877, SKIN_SRC) is None      # 另一本体（6874 族）
    assert _sibling_skill_kind(unit, 999999, SKIN_SRC) is None
    # 缺 base_race_id 时按 groupRaceId 链归并 race_id
    fallback = types.SimpleNamespace(spec={"race_id": 7629})
    assert _sibling_skill_kind(fallback, 207721, SKIN_SRC) == "ultimate"
    # 拿不到图鉴表（None / 空）时不归类
    assert _sibling_skill_kind(unit, 207629, {"dictionary": {}}) is None
    assert _sibling_skill_kind(types.SimpleNamespace(spec={}), 207629, SKIN_SRC) is None


def test_replay_sibling_skill_kind_triggers_ultimate_plugin(monkeypatch):
    """战报用同本体皮肤 7629 的超杀 207629：按 ultimate 执行，skill.kind=ultimate 插件触发，spec 不被污染。"""
    monkeypatch.setattr(replay_mod, "offline_skill_src", lambda: None)
    actor = skin_unit(plugins=[SKIN_MARK_PLUGIN])
    enemy = make_unit(1, 2, 0, hp=10 ** 6,
                      initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 0})
    records = [rec(1, (0, 1), 207629, [((1, 2), 500, 10 ** 6 - 500)], queues={0: [], 1: []})]

    result = replay(make_input([actor, enemy]), battle(records), {}, src=SKIN_SRC)

    # 归到 ultimate：skill.kind == ultimate 的插件真的触发（模拟 [变身契约] 的触发条件）
    marks = [e for e in result["log"] if e.get("type") == "状态" and e.get("name") == "皮肤超杀标记"]
    assert [e.get("unit") for e in marks] == ["0:1"]
    # 口径 A：skill_choice 仍按「其他技能」跳过（不走 choose_kind 比较）
    assert checks_of(result)["skill_choice"]["skipped"] == {"其他技能": 1}
    # 技能骨架按战报技能号补，但**不写回**原单位 spec（装配技能槽仍是 7721 自己的）
    assert actor["skills"] == {"normal": {"id": 107721, "multiplier": 2.0},
                               "ultimate": {"id": 207721, "multiplier": 4.0}}
    assert actor["skills"]["ultimate"].get("multiplier_source") is None


# ---------------------------------------------------------------- ② 保护条件


def test_sibling_skill_allowed_blocks_transform_and_morph():
    """[变身契约]/[变身] 期间不归类；其它形态（龙/圣盾/圣剑）不在这条保护里。"""
    def engine_with(*names):
        return types.SimpleNamespace(statuses=StatusBookStub({"0:1": set(names)}))

    assert _sibling_skill_allowed(engine_with(), "0:1") is True
    assert _sibling_skill_allowed(engine_with("变身契约"), "0:1") is False
    assert _sibling_skill_allowed(engine_with("变身"), "0:1") is False
    assert _sibling_skill_allowed(engine_with("龙形态"), "0:1") is True
    assert _sibling_skill_allowed(engine_with("圣盾形态"), "0:1") is True


class StatusBookStub(object):
    """只实现 has(uid, name) 的状态簿桩。"""

    def __init__(self, names):
        self._names = names

    def has(self, uid, name):
        return name in self._names.get(uid, set())


def test_replay_skips_sibling_lookup_during_transform_status(monkeypatch):
    """单位已处于 [变身契约] 时不查同本体皮肤槽（技能已按来源走）。"""
    monkeypatch.setattr(replay_mod, "offline_skill_src", lambda: None)
    original_begin = Engine.begin

    def begin_with_transform(engine):
        original_begin(engine)
        engine.add_status("0:1", Status("变身契约", "测试"), "测试")

    monkeypatch.setattr(Engine, "begin", begin_with_transform)
    spy = []
    original_kind = replay_mod._sibling_skill_kind

    def counting(unit, sid, src=None):
        spy.append(sid)
        return original_kind(unit, sid, src)

    monkeypatch.setattr(replay_mod, "_sibling_skill_kind", counting)
    actor = skin_unit()
    enemy = make_unit(1, 2, 0, hp=10 ** 6,
                      initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 0})
    records = [rec(1, (0, 1), 207629, [((1, 2), 500, 10 ** 6 - 500)], queues={0: [], 1: []})]

    result = replay(make_input([actor, enemy]), battle(records), {}, src=SKIN_SRC)

    assert spy == []
    assert checks_of(result)["skill_choice"]["skipped"] == {"其他技能": 1}


def test_replay_skips_sibling_lookup_during_morph_status(monkeypatch):
    """单位已处于 [变身]（MORPH）时同样不归类。"""
    monkeypatch.setattr(replay_mod, "offline_skill_src", lambda: None)
    original_begin = Engine.begin

    def begin_with_morph(engine):
        original_begin(engine)
        engine.add_status("0:1", Status("变身", "测试"), "测试")

    monkeypatch.setattr(Engine, "begin", begin_with_morph)
    spy = []
    original_kind = replay_mod._sibling_skill_kind

    def counting(unit, sid, src=None):
        spy.append(sid)
        return original_kind(unit, sid, src)

    monkeypatch.setattr(replay_mod, "_sibling_skill_kind", counting)
    actor = skin_unit()
    enemy = make_unit(1, 2, 0, hp=10 ** 6,
                      initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 0})
    records = [rec(1, (0, 1), 207629, [((1, 2), 500, 10 ** 6 - 500)], queues={0: [], 1: []})]

    result = replay(make_input([actor, enemy]), battle(records), {}, src=SKIN_SRC)

    assert spy == []
    assert checks_of(result)["skill_choice"]["skipped"] == {"其他技能": 1}


def test_replay_skips_sibling_lookup_for_official_non_attack_skill(monkeypatch):
    """技能簿里 kind_hint=None（官方非攻击/未知类别）时不归类，也不触发 ultimate 插件。"""
    monkeypatch.setattr(replay_mod, "offline_skill_src", lambda: None)
    actor = skin_unit(plugins=[SKIN_MARK_PLUGIN])
    actor["skill_book"] = {"207629": {"id": 207629, "multiplier": None, "kind_hint": None}}
    enemy = make_unit(1, 2, 0, hp=10 ** 6,
                      initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 0})
    records = [rec(1, (0, 1), 207629, [((1, 2), 500, 10 ** 6 - 500)], queues={0: [], 1: []})]

    result = replay(make_input([actor, enemy]), battle(records), {}, src=SKIN_SRC)

    marks = [e for e in result["log"] if e.get("type") == "状态" and e.get("name") == "皮肤超杀标记"]
    assert marks == []
    assert checks_of(result)["skill_choice"]["skipped"] == {"其他技能": 1}


def test_sibling_lookup_requires_dictionary(monkeypatch):
    """src 没有图鉴、离线兜底也拿不到（None）时 _sibling_skill_kind 返回 None，不联网。"""
    monkeypatch.setattr(replay_mod, "offline_skill_src", lambda: None)
    unit = types.SimpleNamespace(spec={"race_id": 7721, "base_race_id": 7532})

    assert _sibling_skill_kind(unit, 207629) is None
    assert _sibling_skill_kind(unit, 207629, {"dictionary": None}) is None


# ---------------------------------------------------------------- ③ SKILL_CLAUSE_ID 正则回归锁


def test_skill_clause_id_accepts_regular_and_skill_book_forms():
    assert SKILL_CLAUSE_ID.match("子句:7532:normal:1")
    assert SKILL_CLAUSE_ID.match("子句:7532:ultimate:1")
    assert SKILL_CLAUSE_ID.match("子句:7532:206567:1")        # 技能簿写法（装配现产）
    assert SKILL_CLAUSE_ID.match("子句:7152:ultimate:tier")    # 旧写法仍认


def test_skill_clause_id_ignores_legend_and_psychic_form_forms():
    assert not SKILL_CLAUSE_ID.match("子句:7580:legend:2")
    assert not SKILL_CLAUSE_ID.match("子句:7335:psychic_form:normal:1")
    assert not SKILL_CLAUSE_ID.match("词条:灵初被动")
    assert not SKILL_CLAUSE_ID.match("子句:7532:")


# ---------------------------------------------------------------- ④ begin_morph / end_morph 实战锁


def clause_plugin(pid):
    return {"id": pid, "name": pid, "status": "待验证", "source": {}, "params": {},
            "register": [], "triggers": []}


HOLDER_CLAUSES = ("子句:7532:206567:1", "子句:7532:legend:2")   # 数值技能号子句 + legend 天命子句
SOURCE_CLAUSES = ("子句:6877:206877:1", "子句:6877:legend:2")


def morph_engine():
    registry = {pid: clause_plugin(pid) for pid in HOLDER_CLAUSES + SOURCE_CLAUSES}
    holder = make_unit(0, 1, 0, hp=10 ** 6, plugins=list(HOLDER_CLAUSES))
    source = make_unit(0, 2, 1, hp=10 ** 6, plugins=list(SOURCE_CLAUSES))
    enemy = make_unit(1, 9, 0)
    engine = Engine(make_input([holder, source, enemy]), registry, handlers={}, scene_handlers={})
    engine.begin()
    return engine


def active(engine, owner_uid, pid):
    """该 (持有者, 插件) 绑定当前是否生效；没有这条绑定返回 None。"""
    for index, (plugin, _team, owner, _params) in enumerate(engine.bindings):
        if owner == owner_uid and plugin["id"] == pid:
            return index not in engine._binding_off
    return None


def test_begin_morph_switches_skill_clauses_and_keeps_legend():
    engine = morph_engine()
    assert active(engine, "0:1", "子句:7532:206567:1") is True
    assert active(engine, "0:1", "子句:7532:legend:2") is True

    engine.begin_morph("0:1", "0:2", "大回合", "测试")

    # 持有者自己的数值技能号子句被关闭，来源的挂上来
    assert active(engine, "0:1", "子句:7532:206567:1") is False
    assert active(engine, "0:1", "子句:6877:206877:1") is True
    # legend（天命）子句不随变身切换：自己的照常生效、来源的不会带过来
    assert active(engine, "0:1", "子句:7532:legend:2") is True
    assert active(engine, "0:1", "子句:6877:legend:2") is None
    # 来源单位自己的绑定不受影响
    assert active(engine, "0:2", "子句:6877:206877:1") is True
    assert active(engine, "0:2", "子句:6877:legend:2") is True
    assert engine.statuses.has("0:1", "变身")


def test_end_morph_restores_skill_clauses():
    engine = morph_engine()
    engine.begin_morph("0:1", "0:2", "大回合", "测试")

    engine.end_morph("0:1", "测试")

    assert active(engine, "0:1", "子句:7532:206567:1") is True
    assert active(engine, "0:1", "子句:6877:206877:1") is False   # 来源子句关闭（绑定保留）
    assert active(engine, "0:1", "子句:7532:legend:2") is True
    assert not engine.statuses.has("0:1", "变身")
    assert "0:1" not in engine._morph_on


def test_begin_morph_twice_replaces_source_clauses():
    """同一持有者再次变身：先变回本体，再换成新来源（旧来源子句关闭）。"""
    engine = morph_engine()
    engine.begin_morph("0:1", "0:2", "大回合", "测试")        # 第一次：来源 6877
    engine.plugin_registry.update({"子句:6874:206874:1": clause_plugin("子句:6874:206874:1")})
    engine.units["0:2"].spec["plugins"] = ["子句:6874:206874:1"]
    engine.begin_morph("0:1", "0:2", "大回合", "测试")        # 第二次：换成 6874

    assert active(engine, "0:1", "子句:6874:206874:1") is True
    assert active(engine, "0:1", "子句:6877:206877:1") is False   # 旧来源子句关闭
    assert active(engine, "0:1", "子句:7532:206567:1") is False
    assert active(engine, "0:1", "子句:7532:legend:2") is True
