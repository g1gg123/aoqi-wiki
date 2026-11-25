# -*- coding: utf-8 -*-
"""B1 / B2 / B3 回归（战报 11-25-13-22 剖析 §6、§9）：

B1  `from-report` 按实例号（fighter_id）取面板前必须校验 raceId——战报的实例号会与背包/对手/布阵
    记录撞号（0:2209 是 7574 终湮灵，背包 2209 是 5895 法纳斯），旧实现整份照抄另一只精灵的面板；
B2  天觉召唤的面板与开战值：官方说明「X拥有自身100%全属性和血量」里的「自身」是**召唤兽自己**
    （2026-10-09 规格第二节第 6 条三条实测），所以自己的养成记录优先，官方比例只用于缺面板时的兜底，
    并且**战报 `cts` 的开战生命快照（initial）一律不能被面板覆写**；
B3  异灵与神使的通用区分（本体 raceId + 1、图鉴 canSeeinBook=0、官方「异灵」原文）与去重
    （战报已有异灵时插件不再自建 `#异灵`；真实 PVP 只有本体时仍按本体 + 1 建模）。

全部使用合成数据，不读抓包与 output/。
"""
import pytest

from aoqi_sim import carry_runtime, inputs
from aoqi_sim.carry import carry_inherit, inherited_panel
from aoqi_sim.companion import companion_spec
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_inputs import fighter, src_stub


# ---------------------------------------------------------------- 合成数据

def dictionary():
    """官方图鉴片段：皮肤按 groupRaceId 归并，异灵是不进图鉴的从属记录（canSeeinBook=0）。"""
    return {
        "7580": {"groupRaceId": 0, "legendSkillNo": 927580},
        "7588": {"groupRaceId": 7580, "legendSkillNo": 927580},
        "7573": {"groupRaceId": 0, "legendSkillNo": 927573},
        "7574": {"groupRaceId": 7573, "legendSkillNo": 927573},
        "7396": {"groupRaceId": 0, "legendSkillNo": 927396},
        "5895": {"groupRaceId": 0, "legendSkillNo": 925895},
        "7355": {"groupRaceId": 0, "legendSkillNo": 927355, "canSeeinBook": 1,
                 "norSkillNo": 107355, "ultSkillNo": 207355},
        "7356": {"groupRaceId": 7355, "legendSkillNo": 927355, "canSeeinBook": 0,
                 "norSkillNo": 107356, "ultSkillNo": 207356},
        "7381": {"groupRaceId": 7355, "legendSkillNo": 927355, "canSeeinBook": 1,
                 "norSkillNo": 107381, "ultSkillNo": 207381},
        "7382": {"groupRaceId": 7355, "legendSkillNo": 927355, "canSeeinBook": 0,
                 "norSkillNo": 107382, "ultSkillNo": 207382},
    }


TIANJUE_CARRY = [{"type": "天觉召唤", "carriers": [7588], "carried": [7573, 7574],
                  "desc": "唤梦之湮，召唤终湮灵出战，终湮灵拥有自身100%全属性和血量"}]


def src_for(dictionary_override=None, carry=None, form_groups=None):
    src = src_stub()
    src["dictionary"] = dictionary() if dictionary_override is None else dictionary_override
    src["carry"] = TIANJUE_CARRY if carry is None else carry
    if form_groups is not None:
        src["form_groups"] = form_groups
    return src


def stub_panel(monkeypatch, hp=4635897):
    """把 `panel_from_raw` 换成只回生命值的桩：B1 考的是「用不用这份记录」，不是面板算法。"""
    def panel_from_raw(src, record):
        return {"生命": record.get("_hp", hp), "超物攻": record.get("_pa", 900000),
                "超物防": 500000, "超魔攻": 180000, "超魔防": 470000, "速度": 1450,
                "暴击率": 0.31, "格挡率": 1.58, "闪避率": 0.4}, []
    monkeypatch.setattr(inputs, "panel_from_raw", panel_from_raw)


def report_fighter(team, fid, x, y, race, hp, nskill, uskill, **extra):
    f = fighter(team, fid, x, y, hp, nskill, uskill)
    f["race_id"] = race
    f["identity_flags"] = extra.pop("identity_flags", {})
    f.update(extra)
    return f


def run_from_report(src, fighters, raws=(), **kwargs):
    return inputs.from_report(src, {"battle_id": 1, "fighters": fighters, "raw": {"or": {"team": []}},
                                    "actions": []}, dict(raws), **kwargs)


# ---------------------------------------------------------------- B1：raceId 校验

def test_b1_同一_raceId_命中背包面板(monkeypatch):
    stub_panel(monkeypatch, hp=4635897)
    src = src_for()
    fighters = [report_fighter(0, 2209, 1, 2, 7574, 11814742, 107574, 207574)]
    inp, warnings = run_from_report(src, fighters, {2209: {"r": 7574, "id": 2209, "_hp": 4635897}})
    unit = inp["units"][0]
    assert unit["panel"]["生命"] == 4635897
    assert not any("不是同一只精灵" in w for w in warnings)
    assert "panel_rejects" not in inp["sources"]


def test_b1_同一本体的皮肤命中背包面板(monkeypatch):
    """7573 与 7574 同属本体 7573（7574 是灵初版皮肤），按 groupRaceId 归并后可以互用。"""
    stub_panel(monkeypatch, hp=3964636)
    src = src_for()
    fighters = [report_fighter(0, 2209, 1, 2, 7574, 11814742, 107574, 207574)]
    inp, warnings = run_from_report(src, fighters, {2209: {"r": 7573, "id": 2209, "_hp": 3964636}})
    assert inp["units"][0]["panel"]["生命"] == 3964636
    assert "panel_rejects" not in inp["sources"]
    assert not any("不是同一只精灵" in w for w in warnings)


def test_b1_不同本体拒配并写可观测诊断(monkeypatch):
    """战报 0:2209 是 7574，背包 2209 是 5895：拒配、写诊断、不采用任何字段（含极限战斗力）。"""
    stub_panel(monkeypatch, hp=37240)
    src = src_for()
    fighters = [report_fighter(0, 2209, 1, 2, 7574, 11814742, 107574, 207574)]
    inp, warnings = run_from_report(src, fighters,
                                    {2209: {"r": 5895, "id": 2209, "_hp": 37240, "xzdl": 27200}})
    unit = inp["units"][0]
    assert unit["panel"] is None                  # 天觉关系要等后面才写，这里没有主人可继承
    assert unit.get("power_max") != 27200         # 撞号记录的极限战斗力也不能借用
    assert inp["sources"]["panel_rejects"] == [{
        "uid": "0:2209", "team": 0, "fighter_id": 2209, "source": "背包",
        "report_race": 7574, "record_race": 5895, "reason": "raceId 7574 与 5895 不是同一只精灵"}]
    assert any("0:2209" in w and "7574" in w and "5895" in w for w in warnings)


def test_b1_官方形态组命中(monkeypatch):
    """MultipleFormPetConfig 同组（6576/6581）是同一只精灵的两种形态，允许互用养成。"""
    stub_panel(monkeypatch, hp=4200000)
    data = dictionary()
    data["6576"] = {"groupRaceId": 0, "legendSkillNo": 926576}
    data["6581"] = {"groupRaceId": 0, "legendSkillNo": 926576}
    src = src_for(dictionary_override=data, form_groups=[[6576, 6581]])
    fighters = [report_fighter(0, 21, 0, 0, 6581, 4200000, 106576, 206581)]
    inp, warnings = run_from_report(src, fighters, {21: {"r": 6576, "id": 21, "_hp": 4200000}})
    assert inp["units"][0]["panel"]["生命"] == 4200000
    assert "panel_rejects" not in inp["sources"]


def test_b1_通灵形态命中且要求天命技一致(monkeypatch):
    """通灵形态是「同一只精灵」的另一种写法：通灵技与天命技都相同才放行。"""
    data = dictionary()
    data["7532"] = {"groupRaceId": 0, "legendSkillNo": 927532, "psychicsSkillNo": 807532}
    data["7533"] = {"groupRaceId": 0, "legendSkillNo": 927532, "psychicsSkillNo": 807532}
    ok, reason = inputs._compatible_race(src_for(dictionary_override=data), 7533, 7532, {7532: 7532, 7533: 7533})
    assert ok and "通灵形态" in reason
    data["7533"]["legendSkillNo"] = 999999       # 天命技不同 ⇒ 不是同一只
    accepted, reason = inputs._compatible_race(src_for(dictionary_override=data), 7533, 7532,
                                               {7532: 7532, 7533: 7533})
    assert not accepted and "不是同一只精灵" in reason


def test_b1_记录没有_raceId_时按无法判定放行(monkeypatch):
    stub_panel(monkeypatch, hp=1000)
    ok, reason = inputs._compatible_race(src_for(), 7574, None, {})
    assert ok and reason is None


def test_b1_对手阵容记录同样校验_而手填面板仍然生效(monkeypatch):
    """敌方同样按实例号取记录：raceId 不符就不采用，但 --enemy-panels（显式手填）照旧生效。"""
    stub_panel(monkeypatch, hp=999)
    src = src_for()
    fighters = [report_fighter(1, 2332, 2, 2, 7574, 10556126, 107574, 207574, identity_flags={"ibs": True})]
    opponent = {"uid": 90594345, "name": "对手", "cf": {}, "records": {2332: {"r": 5895, "id": 2332}}}
    inp, warnings = run_from_report(src, fighters, opponent=opponent,
                                    enemy_panel_overrides={"2332": {"生命": 5555555}})
    unit = inp["units"][0]
    assert unit["panel"]["生命"] == 5555555       # 拒配后落到显式手填
    assert inp["sources"]["panel_rejects"][0]["source"] == "对手阵容记录"
    assert inp["sources"]["panel_rejects"][0]["record_race"] == 5895


# ---------------------------------------------------------------- B2：天觉召唤面板

def test_b2_官方继承比例解析():
    src = src_for()
    inherit = carry_inherit(src, 7588, 7574)
    assert inherit["stats_rate"] == 1.0 and inherit["hp_rate"] == 1.0 and inherit["parsed"] is True
    assert "拥有自身100%全属性和血量" in inherit["desc"]
    assert inherit["source"] == "CarryConfigXML"
    # 50% 变体与只写「全属性」/只写「血量」的写法
    for text, stats, hp in (("唤梦之湮，召唤泰德出战，泰德拥有自身50%全属性和血量", 0.5, 0.5),
                            ("唤梦之湮，召唤泰德出战，泰德拥有自身80%全属性", 0.8, 1.0),
                            ("唤梦之湮，召唤泰德出战，泰德拥有自身70%血量", 1.0, 0.7)):
        rows = [{"type": "天觉召唤", "carriers": [7588], "carried": [7573], "desc": text}]
        inherit = carry_inherit(src_for(carry=rows), 7588, 7573)
        assert (inherit["stats_rate"], inherit["hp_rate"]) == (stats, hp)
    assert carry_inherit(src, 7588, 9999) is None          # 配置里没有这一对 ⇒ 不猜
    assert carry_inherit(src_for(carry=[]), 7588, 7574) is None


def test_b2_按官方比例缩放面板():
    panel = {"生命": 3700128, "超物攻": 1126774, "超物防": 371515, "速度": 1559}
    same = inherited_panel(panel, {"stats_rate": 1.0, "hp_rate": 1.0})
    assert same == panel and same is not panel            # 深拷贝、逐字段相等
    half = inherited_panel(panel, {"stats_rate": 0.5, "hp_rate": 0.5})
    assert half["生命"] == 1850064 and half["超物攻"] == 563387 and half["速度"] == 779


def test_b2_天觉缺面板时按官方比例继承主人面板并保留生命快照(monkeypatch):
    """主人有面板、召唤兽完全没有：按官方说明复制主人面板，但战报开战值（initial）一个字都不改。"""
    stub_panel(monkeypatch, hp=0)
    src = src_for()
    fighters = [report_fighter(0, 2207, 2, 1, 7588, 3800128, 107588, 207588),
                report_fighter(0, 2209, 1, 2, 7574, 11814742, 107574, 207574,
                               identity_flags={"ibs": True})]
    raws = {2207: {"r": 7588, "id": 2207, "_hp": 3700128}, 2209: {"r": 5895, "id": 2209, "_hp": 37240}}
    inp, warnings = run_from_report(src, fighters, raws)
    owner, summon = inp["units"][0], inp["units"][1]
    stub_panel(monkeypatch, hp=3700128)
    assert summon["relation"] == {"kind": "天觉契约", "owner": "0:2207"}
    assert summon["panel"]["超物攻"] == owner["panel"]["超物攻"]
    assert summon["panel"]["生命"] == 3700128             # 主人面板的生命（B1 已拒掉撞号记录）
    assert summon["initial"] == {"max_hp": 11814742, "hp": 11814742, "vigour": 150, "shield": 0}
    meta = inp["sources"]["summon_panels"]["0:2209"]
    assert meta["owner"] == "0:2207" and meta["stats_rate"] == 1.0
    assert any("缺失回退" in w for w in warnings)


def test_b2_天觉自带面板时不被主人面板覆盖(monkeypatch):
    """召唤兽自己的养成记录（cppl / 对手记录 / 模板）优先，官方「自身」口径下主人面板绝不能抢走它。"""
    def panel_from_raw(src, record):
        hp = record.get("_hp", 0)
        return {"生命": hp, "超物攻": hp + 1, "超物防": hp + 2, "超魔攻": 1, "超魔防": 1, "速度": 1450}, []
    monkeypatch.setattr(inputs, "panel_from_raw", panel_from_raw)
    src = src_for()
    fighters = [report_fighter(0, 2207, 2, 1, 7588, 3800128, 107588, 207588),
                report_fighter(0, 2209, 1, 2, 7574, 11814742, 107574, 207574,
                               identity_flags={"ibs": True})]
    raws = {2207: {"r": 7588, "id": 2207, "_hp": 3700128},
            2209: {"r": 7574, "id": 2209, "_hp": 4635897}}
    inp, _warnings = run_from_report(src, fighters, raws)
    summon = inp["units"][1]
    assert summon["panel"]["生命"] == 4635897             # 自己的面板
    assert summon["panel"]["超物攻"] == 4635898
    assert "summon_panels" not in inp["sources"]          # 没走回退
    assert summon["initial"]["max_hp"] == 11814742


def test_b2_attach_carry_写继承比例并只在缺面板时兜底():
    src = src_for()
    for linked_panel, expect in ((None, True), ({"生命": 777, "超物攻": 1}, False)):
        owner = {"uid": "0:1", "race_id": 7588, "panel": {"生命": 3700128, "超物攻": 1126774}}
        linked = {"uid": "0:2", "race_id": 7574, "panel": linked_panel}
        assert inputs.attach_carry(src, owner, linked, "天觉召唤") is False
        assert linked["carry_inherit"]["stats_rate"] == 1.0
        assert owner["summon"] is linked and linked["slot"] is None
        if expect:
            assert linked["panel"]["生命"] == 3700128 and "兜底" in linked["panel_source"]
        else:
            assert linked["panel"] == {"生命": 777, "超物攻": 1}


def test_b2_carry_runtime_模板缺面板时运行时兜底():
    class FakeOwner(object):
        uid = "0:1"
        panel = {"生命": 3700128, "超物攻": 1126774, "超物防": 371515, "速度": 1559}

    class FakeEngine(object):
        def __init__(self):
            self.warnings = []

    engine, template = FakeEngine(), {"uid": "0:1#天觉契约", "panel": None}
    assert carry_runtime._ensure_summon_panel(engine, FakeOwner(), template) is True
    assert template["panel"]["生命"] == 3700128
    assert engine.warnings and "缺失回退" in engine.warnings[0]
    # 模板自带面板时不动
    kept = {"panel": {"生命": 1, "超物攻": 2}}
    assert carry_runtime._ensure_summon_panel(engine, FakeOwner(), kept) is False
    assert kept["panel"] == {"生命": 1, "超物攻": 2}


# ---------------------------------------------------------------- B3：异灵 vs 神使

def order_skills():
    """恒规秩序龙尊 7355 的普攻与超杀（含「异灵：」原文，装配时拆成 alter）。"""
    from aoqi_sim.skills import parse_skill
    pairs = (("normal", "攻击1位精灵，造成200%攻击伤害；异灵：攻击1位精灵，造成200%攻击伤害"),
             ("ultimate", "攻击1位精灵，造成200%攻击伤害；异灵：攻击1位精灵，造成400%攻击伤害"))
    out = {}
    for kind, text in pairs:
        parsed = parse_skill(text)
        out[kind] = dict(parsed["attack"] or {}, alter=parsed["alter"])
    return out


def alien_units(owner_race=7381, alien_race=7382):
    owner = {"uid": "0:2181", "team": 0, "fighter_id": 2181, "race_id": owner_race,
             "base_race_id": owner_race, "name": "鹤隐凡尘·秩序", "slot": 2, "panel": None,
             "skills": order_skills(), "relation": None, "tags": [], "plugins": []}
    alien = {"uid": "0:2210", "team": 0, "fighter_id": 2210, "race_id": alien_race,
             "base_race_id": alien_race, "name": "鹤隐异灵", "slot": 2, "panel": None,
             "skills": {}, "relation": None, "tags": [], "plugins": []}
    return owner, alien


def test_b3_同格异灵按本体加一识别而不是神使():
    owner, alien = alien_units()
    warnings = []
    inputs._identify_aliens([owner, alien], warnings, src_for(), {7381: 7355, 7382: 7355})
    assert alien["relation"] == {"kind": "异灵", "owner": "0:2181"}
    assert warnings and "7382" in warnings[0] and "canSeeinBook=0" in warnings[0]


def test_b3_图鉴可见的同格单位不当异灵_回落神使():
    owner, alien = alien_units(owner_race=6576, alien_race=6577)
    data = dictionary()
    data["6576"] = {"groupRaceId": 0, "legendSkillNo": 926576}
    data["6577"] = {"groupRaceId": 0, "legendSkillNo": 926576, "canSeeinBook": 1}
    src = src_for(dictionary_override=data)
    warnings = []
    inputs._identify_aliens([owner, alien], warnings, src, {6576: 6576, 6577: 6577})
    assert alien["relation"] is None
    inputs._infer_relations([owner, alien], warnings, src)
    assert alien["relation"] == {"kind": "神使", "owner": "0:2181"}


def test_b3_真正神使与_raceId_不相邻的单位不受影响():
    owner, alien = alien_units(owner_race=7381, alien_race=7602)   # 7602 是别的精灵
    warnings = []
    inputs._identify_aliens([owner, alien], warnings, src_for(), {7381: 7355, 7602: 7602})
    assert alien["relation"] is None


def test_b3_没有官方异灵证据的本体不会被认成异灵():
    """只写了「异灵：」原文、但插件与图鉴都没有证据的本体：按老口径留给神使推断。"""
    owner, alien = alien_units(owner_race=1234, alien_race=1235)
    data = dictionary()
    data["1234"] = {"groupRaceId": 0, "legendSkillNo": 1}
    data["1235"] = {"groupRaceId": 0, "legendSkillNo": 1}
    warnings = []
    inputs._identify_aliens([owner, alien], warnings, src_for(dictionary_override=data), {1234: 1234})
    assert alien["relation"] is None


def test_b3_异灵复制本体面板且不覆写生命快照(monkeypatch):
    """0:2210 的生命上限 2,916,988 = 本体面板 2,866,988 + 超级英雄技 5 万；面板按本体复制、快照不改。"""
    monkeypatch.setattr(inputs, "panel_from_raw",
                        lambda src, record: ({"生命": 2866988, "超物攻": 1081464, "超物防": 364482,
                                              "超魔攻": 224751, "超魔防": 310762, "速度": 1656,
                                              "暴击率": 1.84, "格挡率": 0.38, "闪避率": 0.4}, []))
    src = src_for(carry=[{"type": "天觉召唤", "carriers": [7588], "carried": [7574], "desc": ""}])
    fighters = [report_fighter(0, 2181, 2, 0, 7381, 2966988, 107381, 207381),
                report_fighter(0, 2210, 2, 0, 7382, 2916988, 107382, 207382)]
    raws = {2181: {"r": 7381, "id": 2181}, 2210: {"r": 7602, "id": 2210}}
    inp, warnings = run_from_report(src, fighters, raws)
    owner, alien = inp["units"]
    assert alien["relation"] == {"kind": "异灵", "owner": "0:2181"}
    assert alien["panel"] == owner["panel"] and alien["panel"]["生命"] == 2866988
    assert alien["initial"] == {"max_hp": 2916988, "hp": 2916988, "vigour": 150, "shield": 0}
    assert "异灵" in alien["tags"]
    assert any("不是同一只精灵" in w and "7602" in w for w in warnings)


def test_b3_战报已有异灵时插件不再自建(monkeypatch):
    """引擎创建伴生时先找已有的同主人异灵：战报的 0:2210 在，就不创建 0:2181#异灵。"""
    from aoqi_sim.engine import Engine
    owner = make_unit(0, 2181, 2, race_id=7381, base_race_id=7355, hp=2966988)
    owner["skills"]["normal"]["alter"] = {"attack": {"multiplier": 2.0}, "clauses": []}
    alien = make_unit(0, 2210, 2, race_id=7382, base_race_id=7355, hp=2916988,
                      relation={"kind": "异灵", "owner": "0:2181"})
    eng = Engine(make_input([owner, alien, make_unit(1, 9, 0, hp=10 ** 9)]), {}, handlers={}, scene_handlers={})
    created = eng.create_companion("0:2181", "异灵")
    assert created is not None and created.uid == "0:2210"
    assert set(eng.units) == {"0:2181", "0:2210", "1:9"}          # 没有 0:2181#异灵
    event = [e for e in eng.log if e.get("type") == "伴生" and e.get("kind") == "异灵"][0]
    assert event["unit"] == "0:2210" and "不重复创建" in event["note"]


def test_b3_真实PVP只有本体时异灵按本体加一建模并复制面板():
    template = {"uid": "0:2181#异灵", "race_id": 7356, "base_race_id": 7356, "name": "异灵",
                "skills": {"normal": {"id": 107382}, "ultimate": {"id": 207382}},
                "plugins": [], "tags": ["异灵"]}
    owner = {"uid": "0:2181", "team": 0, "race_id": 7381, "base_race_id": 7355, "slot": 2,
             "panel": {"生命": 2866988, "超物攻": 1081464}, "element": "23",
             "plugins": ["星神:气贯星河"], "companion": template}
    spec = companion_spec(owner, "异灵", "0:2181#异灵", 2)
    assert spec["race_id"] == 7382                     # 本体 raceId + 1（不是 base 7355 + 1 = 7356）
    assert spec["base_race_id"] == 7355                # 本体归并仍按官方 groupRaceId
    assert spec["panel"] == {"生命": 2866988, "超物攻": 1081464}
    assert spec["element"] == "23" and "异灵" in spec["tags"]
    assert spec["relation"] == {"kind": "异灵", "owner": "0:2181"}

def test_b3_真实PVP只有本体时引擎自建异灵的race为本体加一():
    """真实 PVP 阵容里只有 7381（鹤隐凡尘·秩序）时，插件在开战创建异灵：

    raceId 必须是 7382（本体 + 1，官方图鉴「鹤隐异灵」），不是装配侧按本体 base+1 算出的 7356；
    面板复制本体（trial-34-zx6855 口径），并且不占新格（与本体同格）。
    """
    import os
    from aoqi_sim.assemble import assemble_unit
    from aoqi_sim.engine import Engine
    from aoqi_sim.plugins import load_dir
    from aoqi_sim.skills import parse_skill

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    plugins = load_dir(os.path.join(root, "plugins"))
    owner = make_unit(0, 2181, 2, race_id=7381, base_race_id=7355, hp=2866988, tags=["龙尊"],
                      element="23", power_max=31988)
    owner["panel"].update({"超物攻": 1081464, "超物防": 364482, "暴击率": 1.84, "格挡率": 0.38})
    owner["skills"]["normal"]["id"] = 107381
    owner["skills"]["ultimate"]["id"] = 207381
    for kind, text in (("normal", "攻击1位精灵，造成200%攻击伤害；异灵：攻击1位精灵，造成200%攻击伤害"),
                       ("ultimate", "攻击1位精灵，造成200%攻击伤害；异灵：攻击1位精灵，造成400%攻击伤害")):
        parsed = parse_skill(text)
        owner["skills"][kind].update(parsed["attack"] or {})
        owner["skills"][kind]["clauses"] = parsed["clauses"]
        owner["skills"][kind]["alter"] = parsed["alter"]
    assemble_unit(owner, "3.若自身有[龙尊权能]状态，则进入战斗时，创造异灵加入战斗，"
                         "并在大回合开始时获得2点[秩序龙魂]，令异灵获得1次[秩序灵力]", set(plugins), ())
    assert (owner.get("companion") or {}).get("race_id") == 7356      # 装配侧按 base+1 算
    eng = Engine(make_input([owner, make_unit(1, 9, 0, hp=10 ** 9)],
                            resources={"0": {}, "1": {"通灵之魂": {"value": 20, "max": None}}}),
                 plugins, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    alien = [u for u in eng.units.values() if (u.spec.get("relation") or {}).get("kind") == "异灵"]
    assert [(u.uid, u.spec["race_id"], u.slot) for u in alien] == [("0:2181#异灵", 7382, 2)]
    assert alien[0].panel["生命"] == 2866988 and alien[0].panel["超物防"] == 364482
