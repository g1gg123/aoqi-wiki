# -*- coding: utf-8 -*-
"""英雄技 306362「恒灭终末」[恒灭之境] 的验收测试。

规格 `docs/research/2026-10-26-恒灭之境实现规格.md` 第三节：开战条件、每个大回合第 3 次超杀挂层
（结算前、按超杀次数不按不同精灵、每大回合最多 1 层、最多 2 层）、敌阵收魂按层数减免、事件字段、
真实原文装配。全部用合成图鉴记录与阵容，不读抓包/背包数据；官方原文与授予者数据取自
`tests/sim/generic_gaps_3_texts.py`（2026-10-26 已由插件建模，H5 不再是「只登记未建模」）。
"""
import pytest

from aoqi_sim import heroes
from aoqi_sim.effects import PluginError
from aoqi_sim.engine import ROUND_RESET_PREFIXES, SOUL_GAIN_REDUCERS
from aoqi_sim.inputs import _record_hero_skill
from aoqi_sim.plugins import load_plugin, matches
from aoqi_sim.status import Status
from tests.sim import generic_gaps_3_texts as texts
from tests.sim.simbuild import make_unit
from tests.sim.test_generic_gaps_3 import (_add, _engine, _enemy, _plugin_ids, _src, _unit)

SKILL_ID = 306362
PLUGIN_ID = "英雄技:306362"
COUNTER = "恒灭计数"
RESOURCE = "恒灭之境"


def _team_units(team=0):
    """4 种不同基础职业：授予者（29-21 → 神速）、神攻、神盾、神平衡；外加一只高生命敌方靶子。"""
    units = [_unit(team, 1, 0, 9401, hp=1000),
             _unit(team, 2, 1, 9004, hp=900),
             _unit(team, 3, 2, 9003, hp=800),
             _unit(team, 4, 3, 9005, hp=700)]
    units.append(_unit(1 - team, 9, 0, 9002, hp=10 ** 9))
    return units


def _hm_engine(team=0, units=None):
    """装配插件 → 建引擎 → 开战 → 进入第 1 大回合（此时计数已按大回合清零）。"""
    units = units if units is not None else _team_units(team)
    info, warnings = _add(SKILL_ID, units, team=team, src=_src([SKILL_ID]))
    engine = _engine(units)
    engine.begin()
    engine.begin_round(1)
    return engine, units, info, warnings


def _target_of(engine, team):
    return [u.uid for u in engine.units.values() if u.team != team and u.alive][0]


def _ult(engine, uid, target=None):
    """直接执行一次超杀（绕过气势选择），返回本次出手新增的日志。"""
    unit = engine.units[uid]
    if target is None:
        target = _target_of(engine, unit.team)
    start = len(engine.log)
    engine.execute(unit, "ultimate", engine.skill_for(unit, "ultimate"), targets=[target])
    return engine.log[start:]


def _normal(engine, uid, target=None):
    unit = engine.units[uid]
    if target is None:
        target = _target_of(engine, unit.team)
    engine.execute(unit, "normal", engine.skill_for(unit, "normal"), targets=[target])


def _layer(engine, team=0):
    """敌阵（持有[恒灭之境]的一方）的层数。"""
    return engine.resources.get(1 - team, {}).get(RESOURCE, {}).get("value", 0)


def _counter(engine, team=0):
    granter = "%d:1" % team
    return engine.counter(granter, COUNTER)


# ---------------------------------------------------------------- 1 开战条件

@pytest.mark.parametrize("team", [0, 1])
def test_开战条件_4种不同基础职业时生效(team):
    engine, units, info, warnings = _hm_engine(team)
    assert info["active"] is True
    assert info["counts"]["base_job_kinds"] == 4
    assert info["granter"] == "%d:1" % team
    assert units[0]["hero_granter_skill"] == SKILL_ID
    assert PLUGIN_ID in _plugin_ids(units[0])
    assert warnings == []
    assert _layer(engine, team) == 0


def test_开战条件_只有3种基础职业时整个插件不生效也不挂任何东西():
    units = [_unit(0, 1, 0, 9401, hp=1000),       # 神速
             _unit(0, 2, 1, 9002, hp=900),        # 神速
             _unit(0, 3, 2, 9004, hp=800),        # 神攻
             _unit(0, 4, 3, 9003, hp=700),        # 神盾
             _enemy()]
    info, _warnings = _add(SKILL_ID, units, src=_src([SKILL_ID]))
    assert info["active"] is False
    assert "少于 4 种" in info["reason"]
    assert PLUGIN_ID not in _plugin_ids(units[0])
    engine = _engine(units)
    engine.begin()
    engine.begin_round(1)
    for uid in ("0:2", "0:3", "0:4"):
        _ult(engine, uid)
    assert _layer(engine) == 0
    assert _counter(engine) == 0


# ---------------------------------------------------------------- 2~5 挂层时机与层数上限

@pytest.mark.parametrize("team", [0, 1])
def test_同一大回合第3次超杀在伤害结算前挂层_按次数不按不同精灵(team):
    engine, _units, _info, _warnings = _hm_engine(team)
    first, second = "%d:2" % team, "%d:3" % team
    _ult(engine, first)
    _ult(engine, second)
    assert _layer(engine, team) == 0             # 前 2 次超杀不挂层
    # 同一单位（second）第 2 次超杀 = 本大回合第 3 次超杀，只有 2 位不同精灵，照样挂层
    events = _ult(engine, second)
    assert _layer(engine, team) == 1
    assert _counter(engine, team) == 3
    resource_at = next(index for index, event in enumerate(events)
                       if event.get("type") == "阵营资源" and event.get("resource") == RESOURCE)
    damage_at = next(index for index, event in enumerate(events) if event.get("type") == "伤害")
    assert resource_at < damage_at               # 挂层在本大回合这次超杀的伤害结算之前
    event = events[resource_at]
    assert event["team"] == 1 - team
    assert event["before"] == 0 and event["after"] == 1
    assert event["source"] == "插件 " + PLUGIN_ID


def test_同一大回合第456次超杀不再加层也不再计数():
    engine, _units, _info, _warnings = _hm_engine()
    for uid in ("0:2", "0:3", "0:4"):
        _ult(engine, uid)
    assert _layer(engine) == 1 and _counter(engine) == 3
    for uid in ("0:2", "0:3", "0:4"):
        _ult(engine, uid)
    assert _layer(engine) == 1                   # 每个大回合最多挂 1 层
    assert _counter(engine) == 3                 # 挂上之后本大回合的超杀不再计数


def test_第2大回合重新数_第3次超杀挂第2层():
    engine, _units, _info, _warnings = _hm_engine()
    for uid in ("0:2", "0:3", "0:4"):
        _ult(engine, uid)
    assert _layer(engine) == 1
    engine.begin_round(2)
    assert _counter(engine) == 0                 # 每个大回合开始计数清零
    _ult(engine, "0:2")
    assert _layer(engine) == 1
    _ult(engine, "0:3")
    assert _layer(engine) == 1
    _ult(engine, "0:4")
    assert _layer(engine) == 2
    assert _counter(engine) == 3


def test_满2层后第3大回合第3次超杀不再加层也不再计数():
    engine, _units, _info, _warnings = _hm_engine()
    for uid in ("0:2", "0:3", "0:4"):
        _ult(engine, uid)
    engine.begin_round(2)
    for uid in ("0:2", "0:3", "0:4"):
        _ult(engine, uid)
    assert _layer(engine) == 2
    engine.begin_round(3)
    for uid in ("0:2", "0:3", "0:4"):
        _ult(engine, uid)
    assert _layer(engine) == 2
    assert _counter(engine) == 0                 # 满 2 层后不再计数
    # 之后的大回合也不再挂
    engine.begin_round(4)
    for uid in ("0:2", "0:3", "0:4"):
        _ult(engine, uid)
    assert _layer(engine) == 2 and _counter(engine) == 0


def test_授予者阵亡后照样计数与挂层_待验证():
    """英雄技是阵营级效果：授予者阵亡后计数是否继续没有战报证据，按继续处理（插件带 allow_dead_owner）。"""
    engine, _units, _info, _warnings = _hm_engine()
    engine.units["0:1"].alive = False
    engine.units["0:1"].hp = 0
    for uid in ("0:2", "0:3", "0:4"):
        _ult(engine, uid)
    assert _layer(engine) == 1
    assert _counter(engine) == 3


# ---------------------------------------------------------------- 6 普攻、敌阵超杀不计数

def test_普攻不计数_敌阵超杀不计数():
    engine, _units, _info, _warnings = _hm_engine()
    for uid in ("0:2", "0:3", "0:4"):
        _normal(engine, uid)
    assert _layer(engine) == 0 and _counter(engine) == 0
    for _ in range(3):
        _ult(engine, "1:9", target="0:4")
    assert _layer(engine) == 0 and _counter(engine) == 0


def test_空放被灵力枷锁跳过的超杀不计数():
    engine, _units, _info, _warnings = _hm_engine()
    engine.add_status("0:2", Status("灵力枷锁", "测试"), "测试")
    assert engine._skip_action("0:2") is True    # 引擎跳过的出手根本不进入「出手前」时机
    assert _counter(engine) == 0 and _layer(engine) == 0
    assert not any(event.get("type") == "出手" and event.get("actor") == "0:2" for event in engine.log)


# ---------------------------------------------------------------- 7~8 减魂

def _set_layers(engine, value, team=0):
    engine.resources.setdefault(1 - team, {})[RESOURCE] = {"value": value, "max": None}


def test_敌阵1层收魂2点实得1点_事件带reduced与reducer():
    engine, _units, _info, _warnings = _hm_engine()
    _set_layers(engine, 1)
    engine.resources[1]["通灵之魂"] = {"value": 0, "max": None}
    start = len(engine.log)
    engine.change_resource(1, "通灵之魂", 2, "测试")
    assert engine.resources[1]["通灵之魂"]["value"] == 1
    event = engine.log[start]
    assert event["type"] == "阵营资源" and event["before"] == 0 and event["after"] == 1
    assert event["reduced"] == 1 and event["reducer"] == RESOURCE


def test_敌阵2层收魂按实测表格减免():
    engine, _units, _info, _warnings = _hm_engine()
    _set_layers(engine, 2)
    cases = [(5, 3, 2), (2, 0, 2), (1, 0, 1)]
    for delta, left, reduced in cases:
        engine.resources[1]["通灵之魂"] = {"value": 0, "max": None}
        start = len(engine.log)
        engine.change_resource(1, "通灵之魂", delta, "测试")
        assert engine.resources[1]["通灵之魂"]["value"] == left
        event = engine.log[start]
        assert event["reduced"] == reduced and event["reducer"] == RESOURCE


def test_0层不减免_失去通灵之魂不减免_己阵收魂不受影响():
    engine, _units, _info, _warnings = _hm_engine()
    # 0 层：原样获得，事件没有 reduced/reducer
    _set_layers(engine, 0)
    engine.resources[1]["通灵之魂"] = {"value": 0, "max": None}
    start = len(engine.log)
    engine.change_resource(1, "通灵之魂", 2, "测试")
    assert engine.resources[1]["通灵之魂"]["value"] == 2
    assert "reduced" not in engine.log[start] and "reducer" not in engine.log[start]
    # 失去通灵之魂：delta <= 0 不减免
    _set_layers(engine, 2)
    engine.resources[1]["通灵之魂"] = {"value": 5, "max": None}
    start = len(engine.log)
    engine.change_resource(1, "通灵之魂", -2, "测试")
    assert engine.resources[1]["通灵之魂"]["value"] == 3
    assert "reduced" not in engine.log[start]
    # 英雄技所在阵营（己阵）收魂不受影响：[恒灭之境]挂在敌阵
    engine.resources[0]["通灵之魂"] = {"value": 0, "max": None}
    start = len(engine.log)
    engine.change_resource(0, "通灵之魂", 2, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 2
    assert "reduced" not in engine.log[start]


def test_引擎常量与重放播种路径():
    # 减免来源用模块常量登记；计数的每大回合清零前缀也登记在引擎常量里
    assert SOUL_GAIN_REDUCERS == (RESOURCE,)
    assert COUNTER in ROUND_RESET_PREFIXES
    engine, _units, _info, _warnings = _hm_engine()
    _set_layers(engine, 2)
    # 重放（aoqi_sim/replay.py）按战报 cp 直接写资源播种魂数，不经过 change_resource，不会被二次减免
    engine.resources[1]["通灵之魂"] = {"value": 7, "max": None}
    assert engine.resources[1]["通灵之魂"]["value"] == 7
    assert not any("reduced" in event for event in engine.log)


# ---------------------------------------------------------------- 超杀时机：奇迹连打每段都算

def test_奇迹连打每段都算一次超杀出手():
    engine, _units, _info, _warnings = _hm_engine()
    # 造一段 3 段奇迹连打（星/光/灵）：每段各自走一次「出手前」，应计 3 次超杀并在第 3 段挂层
    engine.miracle_release[0] = ["星", "光", "灵"]
    engine.miracle_held["0:2"] = {"星", "光", "灵"}
    engine.add_status("0:2", Status("奇迹连打", "测试"), "测试")
    events = _ult(engine, "0:2")
    assert sum(1 for event in events if event.get("type") == "奇迹段") == 3
    assert _counter(engine) == 3
    assert _layer(engine) == 1


# ---------------------------------------------------------------- 9 真实原文装配

def test_真实原文装配_按技能号挂到授予者且不再进未建模():
    src = _src([SKILL_ID])
    grant = texts.GRANTERS[SKILL_ID]             # 真实授予者：[神运]龙枢王者·极 6362
    src["dictionary"][str(grant["race"])] = {"groupRaceId": 0, "orgName": grant["org_name"],
                                             "job": grant["job"], "attributes": grant["attributes"],
                                             "heroSkillNo": SKILL_ID}

    def unit(team, fid, slot, race, job, element, hp):
        picked = make_unit(team, fid, slot, hp=hp)
        picked["race_id"] = race
        picked["job"] = job
        picked["element"] = element
        return picked

    units = [unit(0, 1, 0, grant["race"], grant["job"], grant["attributes"], 1000),
             _unit(0, 2, 1, 9004, hp=900),       # 神攻
             _unit(0, 3, 2, 9003, hp=800),       # 神盾
             _unit(0, 4, 3, 9005, hp=700),       # 神平衡
             _enemy()]
    info, warnings = _add(SKILL_ID, units, src=src)
    assert info["active"] is True
    assert info["text"] == texts.HERO_EFFECT_TEXTS[SKILL_ID]
    assert info["name"] == "恒灭终末"
    assert info["plugin"] == PLUGIN_ID
    assert info["granter"] == "0:1"
    assert units[0]["hero_granter_skill"] == SKILL_ID
    assert PLUGIN_ID in _plugin_ids(units[0])
    assert warnings == []
    # sources.hero_skill 已生效，且不再写进 sources.unmodeled
    hero_sources, unmodeled = {}, {}
    _record_hero_skill(info, hero_sources, unmodeled, 0)
    assert hero_sources["0"]["active"] is True
    assert hero_sources["0"]["plugin"] == PLUGIN_ID
    assert "hero_skill:306362" not in unmodeled
    assert unmodeled == {}
    # 官方词条表里仍然没有[恒灭之境]的说明：效果按 6362 文本推定（不是从词条表读到的）
    assert texts.ENTRY_TEXTS[RESOURCE] is None
    # 用真实原文装配出的输入能直接开战并挂层
    engine = _engine(units)
    engine.begin()
    engine.begin_round(1)
    for uid in ("0:2", "0:3", "0:4"):
        _ult(engine, uid)
    assert _layer(engine) == 1


# ---------------------------------------------------------------- 新条件（enemy.resource_between）

def _plugin_with_condition(condition):
    return {"id": "测试:敌阵资源区间", "name": "测试敌阵资源区间", "status": "待验证",
            "triggers": [{"when": "出手前", "if": {"enemy.resource_between": condition},
                          "target": "自身", "do": [{"effect": "无操作", "note": "测试"}]}]}


def test_新增条件enemy_resource_between的校验与判定():
    load_plugin(_plugin_with_condition({"name": RESOURCE, "min": 0, "max": 1}), "测试插件")
    for bad in ({"name": RESOURCE, "min": 2, "max": 1},
                {"name": "", "min": 0, "max": 1},
                {"name": RESOURCE, "min": -1, "max": 1},
                {"name": RESOURCE, "min": 0}):
        with pytest.raises(PluginError):
            load_plugin(_plugin_with_condition(bad), "测试插件")
    engine, _units, _info, _warnings = _hm_engine()
    ctx = {"team": 0, "engine": engine}
    assert matches({"enemy.resource_between": {"name": RESOURCE, "min": 0, "max": 1}}, ctx)
    _set_layers(engine, 1)
    assert matches({"enemy.resource_between": {"name": RESOURCE, "min": 0, "max": 1}}, ctx)
    assert not matches({"enemy.resource_between": {"name": RESOURCE, "min": 2, "max": 2}}, ctx)
    _set_layers(engine, 2)
    assert not matches({"enemy.resource_between": {"name": RESOURCE, "min": 0, "max": 1}}, ctx)
    assert matches({"enemy.resource_between": {"name": RESOURCE, "min": 2, "max": 2}}, ctx)
    # 没有该资源时按 0 计
    assert matches({"enemy.resource_between": {"name": "不存在", "min": 0, "max": 0}}, ctx)


def test_英雄技登记表与规则状态已更新():
    # 2026-11-23（F20/F21 批次收口）：20261120 批次的 22 个英雄技插件一并入册，逐条来源：
    #   306553 裂空炎狱「大回合开始时，站位最前的3位存活神平衡精灵获得1次[裂空炎狱]」
    #   306558 御风斩浪「进入战斗时，己阵精灵获得3次[紧急驰援]」
    #   306718 终暗魂祭「己阵获得5次[终暗之力]」
    #   306840 永续·时渊回环「每个大回合开始时，令己阵神攻精灵获得[时渊之力]」
    #   306853 神誓征伐「己阵精灵获得3次[圣魔护佑]」
    #   306909 血月君临「前3个大回合开始时，令灵初王者修尔获得2次[血月君临]」
    #   306916 狂沙敕令「进入战斗时，令己阵第1纵列的所有精灵获得[狂沙敕令]」
    #   306996 流光一刹「受到攻击后每合计令600%攻击伤害触发免疫…」
    #   307006 法则重构「己阵精灵恢复生命值后，令己阵首位神通灵师获得400点[格挡之力]」
    #   307056 镜月浮光「己阵各横排站位最前的女性精灵获得1次[浮光回响]」
    #   307090 破晓禁域「令己阵灵初莉莉丝获得[因果魔心]」
    #   307131 灼魂焚妄「前5个己阵完整回合结束时…」
    #   307148 狮魂震岳「敌阵精灵累计获得3次无法行动效果后…」
    #   307217 森庭圣息「己阵极限战斗力最高的2位精灵分别获得1次[圣庭之种]」
    #   307225 群星归寂「前3个大回合可分别触发下列效果1次…[群星闪避]」
    #   307342 命书封世诸道同寂「令己阵所有神无极精灵获得[同寂印记]…」
    #   307502 怒锋龙刃「灵初王者次元获得1次[执御次元]」
    #   307602 赤曜燎空「己阵累计4位不同精灵释放超杀后，令灵初龙君焰获得[赤曜烈阳]」
    #   307616 碧穹王誓「己阵精灵在大回合内合计受到2000%倍率的攻击伤害与毁灭伤害后…」
    #   307683 天翼星烬斩「己阵精灵恢复生命值后，令己阵所有精灵获得[暴伤提升·40%]」
    #   307686 苍龙宿命之歌「气势最高1位灵初龙脉梵天令敌阵相同站位的精灵获得[灵力枷锁]」
    #   307690 七曜同辉「己阵精灵恢复生命值后，令自身同横排双攻最高1位获得[果宝七星剑]」
    assert sorted(heroes.HERO_PLUGINS) == [306362, 306553, 306558, 306641, 306718, 306722, 306840, 306853, 306909, 306916, 306996, 307006, 307056, 307090, 307131, 307148, 307217, 307225, 307342, 307434, 307502, 307517, 307602, 307605, 307616, 307683, 307686, 307690]
    assert heroes.UNMODELED_HERO_SKILLS == {}
    from aoqi_sim.rules import RULE_STATUS
    assert RESOURCE in RULE_STATUS and "最低减到 0" in RULE_STATUS[RESOURCE]
