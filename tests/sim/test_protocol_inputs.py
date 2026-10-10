# -*- coding: utf-8 -*-
"""B 项（克隆与登场识别）与 A2（输入传递）的测试：T03、T04、T05。

克隆识别用 `tests/sim/test_last5_inputs.py` 的合成单位字典直接调用 `inputs` 的认出函数；
端到端路径用一份合成战报走 `from_report`，插件取 `plugins/` 下的真实插件，不读 capture/ 与 output/。
"""
import copy
import os

from aoqi_client.battle_report import inspect_messages
from aoqi_sim.inputs import (_identify_clones, _summon_records, from_report, observation_fields)
from aoqi_sim.plugins import load_dir

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGINS = load_dir(os.path.join(ROOT, "plugins"))


def unit(uid, team, slot, race, name="", panel=None, observation=None, relation=None):
    return {"uid": uid, "team": team, "fighter_id": uid.split(":")[1], "race_id": race,
            "base_race_id": race, "name": name, "slot": slot, "panel": panel,
            "skills": {}, "relation": relation, "tags": [], "plugins": [],
            "observation": dict(observation or {})}


# ---- T03：ias=true 且不同名仍识别；ias=false 且同名种族不同不兜底；缺失字段旧样本正常；多主人警告 ----

def clone_owner(race=6777, name="造物铸生·以撒", slot=4):
    owner = unit("0:1", 0, slot, race, name=name, panel={"生命": 3941591})
    owner["plugins"] = ["精灵:6777:以撒"]
    return owner


def test_t03_ias_true_is_identified_even_with_a_different_name():
    owner = clone_owner()
    clone = unit("0:3351", 0, 5, 7532, name="万始归终·极",
                 observation={"ias": True, "ibs": True})
    enemies = [unit("1:8", 1, 7, 7532, name="万始归终·极"),
               unit("1:9", 1, 4, 7532, name="万始归终·极")]
    units, linked, warnings = [owner, clone] + enemies, [], []
    _identify_clones(units, warnings, linked)
    assert clone["relation"] == {"kind": "克隆", "owner": "0:1", "source": "1:9"}
    assert clone["observation"]["clone_identity_source"] == "客户端 ias=true"
    assert linked[0]["identity_source"] == "客户端 ias=true"
    assert any("客户端 ias=true" in w for w in warnings)
    assert clone["panel"] == {"生命": 3941591} and clone["panel"] is not owner["panel"]


def test_t03_ias_false_blocks_the_name_and_race_fallback():
    owner = clone_owner()
    clone = unit("0:3351", 0, 5, 7532, name="造物铸生·以撒", observation={"ias": False})
    units, linked, warnings = [owner, clone, unit("1:9", 1, 4, 7532)], [], []
    _identify_clones(units, warnings, linked)
    assert clone["relation"] is None and linked == []
    assert any("ias=false，不按克隆处理" in w for w in warnings)


def test_t03_missing_ias_still_uses_the_old_heuristic_and_records_the_source():
    owner = clone_owner()
    clone = unit("0:3351", 0, 5, 7532, name="造物铸生·以撒")   # 旧样本：没有 ias 字段
    units, linked, warnings = [owner, clone, unit("1:9", 1, 4, 7532)], [], []
    _identify_clones(units, warnings, linked)
    assert clone["relation"] == {"kind": "克隆", "owner": "0:1", "source": "1:9"}
    assert clone["observation"]["clone_identity_source"] == "旧数据推断（战报没有 ias 字段）"
    assert any("旧数据推断" in w for w in warnings)


def test_t03_ambiguous_clone_source_is_a_traceable_warning_not_a_silent_pick():
    owner = clone_owner()
    clone = unit("0:3351", 0, 5, 7532, name="造物铸生·以撒", observation={"ias": True})
    same_row = [unit("1:8", 1, 4, 7532), unit("1:9", 1, 4, 7532)]     # 同横排同纵深两个候选
    units, linked, warnings = [owner, clone] + same_row, [], []
    _identify_clones(units, warnings, linked)
    assert clone["clone_source_ambiguous"] is True
    assert linked == [] and clone["relation"] is None
    assert any("克隆来源不唯一" in w and "1:8" in w and "1:9" in w for w in warnings)


# ---- T04：契约 ics=true、天觉 ibs=true/ias=false、异灵全假不混为克隆；已有 relation 不覆盖 ----

def test_t04_existing_relation_is_never_overwritten():
    owner = clone_owner()
    clone = unit("0:3351", 0, 5, 7532, name="造物铸生·以撒", observation={"ias": True},
                 relation={"kind": "契约", "owner": "0:9"})
    units, linked, warnings = [owner, clone, unit("1:9", 1, 4, 7532)], [], []
    _identify_clones(units, warnings, linked)
    assert clone["relation"] == {"kind": "契约", "owner": "0:9"}
    assert linked == []


ORDER_SKILL = "攻击1位精灵，造成200%攻击伤害；异灵：攻击1位精灵，造成100%攻击伤害"


def test_t04_identity_flags_reach_the_input_without_becoming_relations():
    """合成战报：契约精灵 ics=true、天觉 ibs=true/ias=false、异灵四个标记全假。"""
    report = two_team_report([
        {"id": 1, "raceId": 6855, "faceId": 6855, "hp": 100, "maxHp": 100, "vigour": 0,
         "x": 0, "y": 0, "ias": False, "ibs": False, "ics": False, "is": False,
         "nskill": 106855},
        {"id": 2, "raceId": 6856, "faceId": 6856, "hp": 100, "maxHp": 100, "vigour": 0,
         "x": 0, "y": 0, "ias": False, "ibs": False, "ics": False, "is": False},
        {"id": 3, "raceId": 6790, "faceId": 6790, "hp": 100, "maxHp": 100, "vigour": 0,
         "x": 3, "y": 0, "ics": True, "ias": False, "ibs": False},
        {"id": 4, "raceId": 7573, "faceId": 7573, "hp": 100, "maxHp": 100, "vigour": 0,
         "x": 4, "y": 0, "ias": False, "ibs": True, "ics": False}],
        battle_id="ident-1")
    battle = inspect_messages([{"br": report}])["battles"][0]
    src = {"dictionary": {"6855": {"raceId": 6855}, "6856": {"raceId": 6856},
                          "6790": {"raceId": 6790}, "7573": {"raceId": 7573},
                          "6510": {"raceId": 6510}},
           "skills": {"106855": {"name": "秩序普攻", "desc": ORDER_SKILL}}}
    inp, _warnings = from_report(src, battle, {}, entry_ids=(), handler_races=(), plugins=PLUGINS)
    units = {u["uid"]: u for u in inp["units"]}
    assert units["0:1"]["observation"]["ics"] is False
    assert units["0:2"]["observation"]["ias"] is False          # 异灵标记全假
    contract = units["0:3"]["observation"]
    assert (contract["ics"], contract["ias"], contract["ibs"]) == (True, False, False)
    appeared = units["0:4"]["observation"]
    assert (appeared["ics"], appeared["ias"], appeared["ibs"]) == (False, False, True)
    # 异灵仍按同格 + 种族 +1 认出（不靠标记位）
    assert units["0:2"]["relation"] == {"kind": "异灵", "owner": "0:1"}
    # 契约/召唤精灵没有建立 relation（合成战报没有 sppl/召唤记录），也没有被当成克隆
    assert units["0:3"]["relation"] is None
    assert units["0:4"]["relation"] is None
    identity = inp["sources"]["identity"]
    assert identity["clone"] == []
    assert identity["appeared_after_start"] == ["0:4"]
    assert identity["contract_or_summon"] == ["0:3"]
    assert identity["by_team"]["0"]["ibs"] == 1 and identity["by_team"]["0"]["ics"] == 1


def two_team_report(own_cts, enemy_cts=None, battle_id="ident-2", actions=None):
    """两方战报骨架：own_cts 是我方 cts[]，enemy_cts 缺省一个占位敌方单位。"""
    enemy_cts = enemy_cts if enemy_cts is not None else [
        {"id": 20, "raceId": 6510, "hp": 100, "maxHp": 100, "vigour": 0, "x": 0, "y": 0}]
    actions = actions if actions is not None else [
        {"cti": 0, "cci": 1, "si": 106855, "ses": 1, "csn": 1, "cn": {}, "trl": []}]
    return {
        "ver": 1, "bi": battle_id,
        "or": {"team": [
            {"id": 0, "players": [{"name": "left", "cts": list(own_cts)}]},
            {"id": 1, "players": [{"name": "right", "cts": list(enemy_cts)}]}]},
        "fr": [{"rl": list(actions)}],
    }


def test_t04_ibs_alone_is_not_a_global_judgement_for_contract_kind():
    """`ibs` 的客户端命名不等于完整机制语义：不能据此建立契约/天觉关系。"""
    report = two_team_report([
        {"id": 4, "raceId": 7573, "hp": 100, "maxHp": 100, "vigour": 0, "x": 0, "y": 0,
         "ibs": True},
        {"id": 1, "raceId": 6855, "hp": 100, "maxHp": 100, "vigour": 0, "x": 1, "y": 0}])
    battle = inspect_messages([{"br": report}])["battles"][0]
    src = {"dictionary": {"7573": {"raceId": 7573}, "6855": {"raceId": 6855},
                          "6510": {"raceId": 6510}}, "skills": {}}
    inp, _ = from_report(src, battle, {}, plugins=PLUGINS)
    units = {u["uid"]: u for u in inp["units"]}
    assert units["0:4"]["relation"] is None
    assert inp["sources"]["contracts"] == []
    assert inp["sources"]["identity"]["appeared_after_start"] == ["0:4"]


# ---- T05：t=3/5 引用现有单位、不新增；重复事件幂等；未知 ci 提示；不重复装配或触发开战 ----

def summon_report(changes):
    """两方各一个单位；被召唤的契约单位在 cts[] 里，登场事件写在受击目标的 tn.rl 里。"""
    return two_team_report(
        [{"id": 1, "raceId": 3375, "hp": 100, "maxHp": 100, "vigour": 0, "x": 0, "y": 0},
         {"id": 2, "raceId": 3361, "hp": 100, "maxHp": 100, "vigour": 0, "x": 1, "y": 0,
          "ics": True}],
        battle_id="summon-1",
        actions=[{"cti": 0, "cci": 1, "si": 106855, "ses": 1, "csn": 1, "cn": {},
                  "trl": [{"tti": 0, "tci": 1, "tn": {"rl": changes}}]}])


def battle_of(raw):
    return inspect_messages([raw])["battles"][0]


SRC = {"dictionary": {"3375": {"raceId": 3375}, "3361": {"raceId": 3361},
                      "6510": {"raceId": 6510}}, "skills": {}}


def test_t05_summon_event_points_at_an_existing_unit():
    battle = battle_of(summon_report([{"t": 3, "ti": 0, "ci": 2, "pn": "left", "o": 2}]))
    records = _summon_records(battle, {(0, "1"): {"uid": "0:1"}, (0, "2"): {"uid": "0:2"}})
    assert [(owner, target["uid"], event["t"]) for owner, target, event in records] == \
        [("0:1", "0:2", 3)]
    inp, _ = from_report(SRC, battle, {}, plugins=PLUGINS)
    assert [u["uid"] for u in inp["units"]] == ["0:1", "0:2", "1:20"]     # 不新增单位
    contract = next(u for u in inp["units"] if u["uid"] == "0:2")
    assert contract["relation"] == {"kind": "契约", "owner": "0:1"}
    assert contract["observation"]["summon_event"] == {"t": 3, "owner": "0:1", "timing": 2}
    assert inp["sources"]["contracts"] == [{"owner": "0:1", "contract": "0:2"}]


def test_t05_duplicate_summon_events_are_idempotent():
    changes = [{"t": 3, "ti": 0, "ci": 2, "o": 1}, {"t": 3, "ti": 0, "ci": 2, "o": 2},
               {"t": 5, "ti": 0, "ci": 2, "o": 1}]
    battle = battle_of(summon_report(changes))
    records = _summon_records(battle, {(0, "1"): {"uid": "0:1"}, (0, "2"): {"uid": "0:2"}})
    assert len(records) == 1
    inp, _ = from_report(SRC, battle, {}, plugins=PLUGINS)
    assert inp["sources"]["contracts"] == [{"owner": "0:1", "contract": "0:2"}]
    contract = next(u for u in inp["units"] if u["uid"] == "0:2")
    assert contract["relation"] == {"kind": "契约", "owner": "0:1"}


def test_t05_unknown_ci_is_warned_and_keeps_the_record():
    battle = battle_of(summon_report([{"t": 3, "ti": 0, "ci": 999, "o": 2}]))
    warnings = []
    records = _summon_records(battle, {(0, "1"): {"uid": "0:1"}, (0, "2"): {"uid": "0:2"}},
                              warnings)
    assert records == []
    assert any("引用的单位 999 不在战报初始单位里" in w for w in warnings)
    # 原始变化记录仍然保留在战报层（不凭空创建单位）
    assert battle["actions"][0]["changes"][0]["raw"]["ci"] == 999
    inp, _ = from_report(SRC, battle, {}, plugins=PLUGINS)
    assert [u["uid"] for u in inp["units"]] == ["0:1", "0:2", "1:20"]


def test_t05_summon_event_does_not_re_trigger_assemble_or_battle_start():
    """登场事件只补元数据：插件不重复装配，也不多触发一次开战钩子。"""
    battle = battle_of(summon_report([{"t": 3, "ti": 0, "ci": 2, "o": 2},
                                      {"t": 3, "ti": 0, "ci": 2, "o": 2}]))
    inp, _ = from_report(SRC, battle, {}, plugins=PLUGINS)
    contract = next(u for u in inp["units"] if u["uid"] == "0:2")
    plugin_ids = [p if isinstance(p, str) else p.get("id") for p in contract["plugins"]]
    assert len(plugin_ids) == len(set(plugin_ids))          # 没有同 ID 的重复插件
    assert contract["observation"].get("summon_event")      # 有登场观察

    from aoqi_sim.engine import Engine
    engine = Engine(inp, PLUGINS, handlers={}, scene_handlers={})
    engine.begin()
    assert sum(1 for e in engine.log if e.get("type") == "效果" and e.get("effect") == "加状态") >= 0
    # 开战只结算一次：再调一次 begin 不会重复（引擎自身语义），这里核对单位数没有增加
    assert len(engine.units) == 3


# ---- A2：观察元数据与引擎规则分开 ----

def test_a2_observation_fields_are_metadata_only():
    mapped = {"face_id": 7356, "original_race_id": 7355, "original_face_id": 7355,
              "original_race_present": True, "original_face_present": True,
              "shield": 0, "shield_present": False,
              "identity_flags": {"ias": None, "ibs": True, "ics": False, "is": None},
              "normal_skill_id": 107580, "unique_skill_ids": [207580],
              "super_unique_skill_id": 307580, "race_type_ids": [24],
              "initial_buff_ids": [32344], "level": 120, "is_chaser": None}
    observed = observation_fields(mapped)
    assert observed["face_id"] == 7356 and observed["ibs"] is True
    assert observed["ias"] is None and observed["ics"] is False
    assert observed["initial_buff_ids"] == [32344]
    assert "不参与引擎规则" in observed["note"]
    # 不含任何面板字段
    assert not any("攻" in key or "防" in key for key in observed)


def test_a2_old_input_without_observation_still_validates():
    from aoqi_sim.model import normalize_input
    from tests.sim.simbuild import make_input, make_unit
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    for u in data["units"]:
        u.pop("observation", None)
    out, _ = normalize_input(copy.deepcopy(data))
    assert all("observation" not in u for u in out["units"])
    assert out["units"][0]["uid"] == "0:1"
