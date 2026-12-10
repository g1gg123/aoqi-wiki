"""2026-10-27 随机选人统一口径与「己阵随机N位<属性列表>」选择器（全部为合成数据）。

依据：精灵试用 big-1d-ares 4 场、30 次超杀 207616（规格
`docs/research/2026-10-27-随机选人与天鹰守域连携储备实现规格.md`）：
每次超杀后恰好 2 位不同精灵各获得 1 次[连携储备]，候选 5 位、含持有者自己、不含异灵、等概率无放回。
"""
import json

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import PluginError, load_plugin, select
from aoqi_sim.replay import _report_status_gains
from aoqi_sim.skills import parse_skill
from aoqi_sim.status import REPORT_BUFF_IDS
from tests.sim.simbuild import make_input, make_unit

SELECTOR = "己阵随机2位神草神水神火神无极"
# 灵初天鹰守域 7616 超杀原文（规格第一节原样）
ULT_CLAUSE = ("出手后，令己阵随机2位神草、神水、神火、神无极精灵获得1次[连携储备]，"
              "并令目标获得[灵力枷锁]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）")
ULT_TEXT = "攻击1位精灵，造成200%攻击伤害；\n" + ULT_CLAUSE


def teammates():
    """己阵 6 位：自己神草、队友神草/神水/神火/神无极各 1、神暗 1；另加 1 个神水异灵与 1 个敌人。"""
    owner = make_unit(0, 1, 0, element="21")
    allies = [make_unit(0, 2, 1, element="21"), make_unit(0, 3, 2, element="22"),
              make_unit(0, 4, 3, element="23"), make_unit(0, 5, 4, element="27"),
              make_unit(0, 6, 5, element="24")]
    alien = make_unit(0, 7, 6, element="22", relation={"kind": "异灵", "owner": "0:1"})
    enemy = make_unit(1, 8, 0, element="22")
    return [owner] + allies + [alien, enemy]


def engine_of(units, plugins=None):
    engine = Engine(make_input(units), plugins or {}, handlers={}, scene_handlers={})
    engine.begin()
    engine.halt_on_end = False
    return engine


def pick(ctx_engine, selector=SELECTOR, team=0):
    return select(selector, {}, {"team": team, "engine": ctx_engine}, ctx_engine.units)


# ---------------------------------------------------------------- 一、新选择器
def test_own_random_element_selector_picks_two_distinct_from_allowed_elements():
    engine = engine_of(teammates())
    allowed = {"0:1", "0:2", "0:3", "0:4", "0:5"}
    counts = {}
    for _ in range(2000):
        picked = pick(engine)
        assert len(picked) == 2 and len(set(picked)) == 2
        assert set(picked) <= allowed              # 不含神暗 0:6、异灵 0:7、敌方 1:8
        for uid in picked:
            counts[uid] = counts.get(uid, 0) + 1
    # 等概率、无放回：5 位候选，每位被选中的比例应接近 2/5
    assert set(counts) == allowed
    for uid, count in counts.items():
        assert abs(count / 2000.0 - 0.4) <= 0.05, (uid, count)


def test_own_random_element_selector_uses_current_element_after_element_skill():
    engine = engine_of(teammates())
    assert "0:6" not in pick(engine)               # 原属性神暗：不是候选
    engine.units["0:6"].element = "23"             # 元素技改成神火之后成为候选
    seen = set()
    for _ in range(200):
        seen.update(pick(engine))
    assert "0:6" in seen


def test_own_random_element_selector_keeps_dead_and_takes_all_when_fewer_than_n():
    # 2026-10-27 回归战报之后改：原文没写「存活」，阵亡单位也是候选（e21-e5 #36 阵亡的路因加德、
    # e21-e11-a #7 阵亡的以撒克隆体都获得了[连携储备]）；原测试断言「死亡单位不是候选」
    engine = engine_of(teammates())
    engine.units["0:2"].hp = 0
    engine.units["0:2"].alive = False
    seen = set()
    for _ in range(300):
        seen.update(pick(engine))
    assert "0:2" in seen
    # 候选只剩 1 位：不足 2 位时全取（神暗单位改走，只剩持有者自己属于该组）
    for uid in ("0:2", "0:3", "0:4", "0:5"):
        engine.units[uid].element = "24"
    assert pick(engine) == ["0:1"]


# ---------------------------------------------------------------- 二、现有选择器统一口径
def test_existing_random_selectors_exclude_alien_but_keep_clone():
    owner = make_unit(0, 1, 0, job=23)
    attackers = [make_unit(0, 2, 1, job=22),
                 make_unit(0, 4, 3, job=22, relation={"kind": "克隆", "owner": "0:1"}),
                 make_unit(0, 5, 4, job=22, relation={"kind": "异灵", "owner": "0:1"}),
                 make_unit(1, 6, 0)]
    engine = engine_of([owner] + attackers)
    for _ in range(200):
        picked = pick(engine, "己阵随机2位神攻")
        assert "0:5" not in picked                 # 异灵不参与随机选人
    # 克隆体照旧可以被选中：候选正好是普通神攻 0:2 与克隆体 0:4
    assert set(pick(engine, "己阵随机2位神攻")) == {"0:2", "0:4"}

    enemies = [make_unit(1, 6, 0), make_unit(1, 7, 1), make_unit(1, 8, 2),
               make_unit(1, 9, 3, relation={"kind": "异灵", "owner": "1:6"})]
    engine2 = engine_of([make_unit(0, 1, 0)] + enemies)
    for _ in range(200):
        assert "1:9" not in pick(engine2, "敌阵随机3位", team=0)


# ---------------------------------------------------------------- 三、子句翻译
def test_spirit_7616_ultimate_clause_translates_without_race_condition():
    plugin, leftovers = translate_partial(ULT_CLAUSE, "ultimate", "子句:7616:ultimate:1")
    assert leftovers == []
    assert plugin is not None
    load_plugin(plugin)                            # 翻译结果必须能通过插件校验
    assert [trigger["target"] for trigger in plugin["triggers"]] == [SELECTOR, "目标"]
    first, second = plugin["triggers"]
    assert first["when"] == "出手结算后"
    assert first["do"][0]["effect"] == "加状态"
    assert first["do"][0]["name"] == "连携储备"
    assert first["do"][0]["charges"] == 1
    assert second["do"][0]["name"] == "灵力枷锁"
    assert second["do"][0]["duration"] == {"unit": "出手", "left": 1}
    assert second["do"][0]["cost"] == {"kind": "抵抗之力", "value": 264}
    text = json.dumps(plugin, ensure_ascii=False)
    assert "race_id" not in text and "race_in" not in text


def test_unknown_element_name_in_random_selector_is_rejected_at_load():
    with pytest.raises(PluginError):
        load_plugin({"id": "随机选人.未知属性", "name": "未知属性", "status": "待验证", "triggers": [
            {"when": "出手结算后", "target": "己阵随机2位神草神木", "filter": {},
             "do": [{"effect": "加状态", "name": "连携储备"}]}]})


# ---------------------------------------------------------------- 四、重放按战报同步
def granting_plugin(name="连携储备"):
    return load_plugin({"id": "随机选人.同步", "name": "同步", "status": "待验证", "triggers": [
        {"when": "出手结算后", "if": {"actor.is_owner": True}, "target": SELECTOR,
         "do": [{"effect": "加状态", "name": name, "tags": ["正面"], "charges": 1}]}]})


def test_replay_sync_uses_reported_gains_without_consuming_engine_random():
    plugin = granting_plugin()
    owner = make_unit(0, 1, 0, element="21", plugins=[plugin["id"]])
    units = [owner] + [make_unit(0, i + 2, i + 1, element=("21", "22", "23", "27")[i])
                       for i in range(4)] + [make_unit(1, 8, 0)]
    engine = engine_of(units, {plugin["id"]: plugin})
    engine.current_kind = "ultimate"
    assert REPORT_BUFF_IDS == {"连携储备": 40165, "灵力枷锁": 40099}  # 阶段一补登枷锁编号

    engine.report_status_gains = {40165: ["0:3", "0:5"]}
    state_before = engine.judge.rng.getstate()
    engine.fire("出手结算后", actor=engine.units["0:1"])
    state_after = engine.judge.rng.getstate()

    holders = sorted(uid for uid in engine.units if engine.statuses.has(uid, "连携储备"))
    assert holders == ["0:3", "0:5"]
    assert state_before == state_after            # 不消耗引擎随机数
    assert engine.report_status_sync_notes == []


def test_replay_sync_keeps_intersection_and_records_diagnostic_on_mismatch():
    plugin = granting_plugin()
    owner = make_unit(0, 1, 0, element="21", plugins=[plugin["id"]])
    units = [owner] + [make_unit(0, i + 2, i + 1, element=("21", "22", "23", "27")[i])
                       for i in range(4)] + [make_unit(1, 8, 0, element="22")]
    engine = engine_of(units, {plugin["id"]: plugin})
    engine.current_kind = "ultimate"
    engine.report_status_record = 42

    # 战报给的是 0:3 与不在候选里的敌方 1:8：只取交集，并记一条中文诊断
    engine.report_status_gains = {40165: ["0:3", "1:8"]}
    state_before = engine.judge.rng.getstate()
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert engine.judge.rng.getstate() == state_before
    holders = sorted(uid for uid in engine.units if engine.statuses.has(uid, "连携储备"))
    assert holders == ["0:3"]
    notes = engine.report_status_sync_notes
    assert len(notes) == 1
    assert "第 42 条记录" in notes[0] and "连携储备" in notes[0]


def test_status_not_in_report_buff_ids_still_uses_engine_random():
    plugin = granting_plugin("别的状态")
    owner = make_unit(0, 1, 0, element="21", plugins=[plugin["id"]])
    units = [owner] + [make_unit(0, i + 2, i + 1, element=("21", "22", "23", "27")[i])
                       for i in range(4)] + [make_unit(1, 8, 0)]
    engine = engine_of(units, {plugin["id"]: plugin})
    engine.current_kind = "ultimate"

    engine.report_status_gains = {40165: ["0:3", "0:5"]}
    state_before = engine.judge.rng.getstate()
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert engine.judge.rng.getstate() != state_before        # 照旧消耗随机数
    holders = [uid for uid in engine.units if engine.statuses.has(uid, "别的状态")]
    assert len(holders) == 2


def test_report_gains_collected_from_post_resolution_display_buffs():
    # 来源的显示串挂在记录顶层（battle_report 的 display_buffs），目标的挂在各自 targets[i] 下
    record = {
        "index": 7,
        "source": {"team_id": 0, "fighter_id": 1},
        "display_buffs": [{"phase": "结算后", "target_uid": "0:1", "items": [
            {"display_type": 1, "buff_id": 40165},
            {"display_type": 0, "buff_id": 40165},
            {"display_type": 1, "buff_id": None}]}],
        "targets": [{"team_id": 0, "fighter_id": 3, "display_buffs": [
            {"phase": "结算前", "target_uid": "0:3",
             "items": [{"display_type": 1, "buff_id": 40165}]},
            {"phase": "结算后", "target_uid": "0:3",
             "items": [{"display_type": 1, "buff_id": 40165},
                       {"display_type": 1, "buff_id": 40165}]}]}],
    }
    assert _report_status_gains(record) == {40165: ["0:1", "0:3"]}


# ---------------------------------------------------------------- 五、装配
def test_spirit_7616_assembly_leaves_no_unmodeled_ultimate_clause():
    # 真实超杀原文（含「攻击1位精灵，造成200%攻击伤害」那一段）解析后再装配：
    # 装配结果里的 clauses 就是 sources.unmodeled 里记的技能子句
    parsed = parse_skill(ULT_TEXT)
    unit = make_unit(1, 9, 0, race_id=7616)
    unit["skills"]["ultimate"]["clauses"] = parsed["clauses"]
    result = assemble_unit(unit, "", set(), ())
    assert result["clauses"] == []
    inline = [item["plugin"] for item in unit["plugins"]
              if isinstance(item, dict) and "plugin" in item]
    assert inline and inline[0]["triggers"][0]["target"] == SELECTOR
    assert inline[0]["triggers"][0]["do"][0]["name"] == "连携储备"


def test_replay_sync_fewer_reported_than_n_is_not_a_mismatch():
    # 抽中的人早已持有时战报不显示「出现」：只显示 1 位是正常情况，不记诊断、不消耗随机数
    plugin = granting_plugin()
    owner = make_unit(0, 1, 0, element="21", plugins=[plugin["id"]])
    units = [owner] + [make_unit(0, i + 2, i + 1, element=("21", "22", "23", "27")[i])
                       for i in range(4)] + [make_unit(1, 8, 0)]
    engine = engine_of(units, {plugin["id"]: plugin})
    engine.current_kind = "ultimate"
    engine.report_status_gains = {40165: ["0:3"]}
    state_before = engine.judge.rng.getstate()
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert engine.judge.rng.getstate() == state_before
    assert [uid for uid in engine.units if engine.statuses.has(uid, "连携储备")] == ["0:3"]
    assert engine.report_status_sync_notes == []


def test_replay_sync_falls_back_to_random_when_record_has_no_such_buff():
    # 本条记录没有 40165 的获得显示（如 5972 的连携储备显示为 31447）：不能判成没人获得，照旧随机抽
    plugin = granting_plugin()
    owner = make_unit(0, 1, 0, element="21", plugins=[plugin["id"]])
    units = [owner] + [make_unit(0, i + 2, i + 1, element=("21", "22", "23", "27")[i])
                       for i in range(4)] + [make_unit(1, 8, 0)]
    engine = engine_of(units, {plugin["id"]: plugin})
    engine.current_kind = "ultimate"
    engine.report_status_gains = {31447: ["0:3"]}
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert len([uid for uid in engine.units if engine.statuses.has(uid, "连携储备")]) == 2
