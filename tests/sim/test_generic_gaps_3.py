# -*- coding: utf-8 -*-
"""通用缺口第 3 批（英雄技「技能效果」）的验收测试。

规格 `docs/research/2026-10-20-通用缺口第3批实现规格.md`：H1 通用入口、H2 王血不朽、H3 时轮溯宇、
H4 剑纵星澜、H5 恒灭终末（2026-10-26 起由 `plugins/hero/306362-恒灭终末.json` 建模，详细验收见
`tests/sim/test_hengmie.py`）、H6 破天道魂断归墟，以及 H1-4 新增的选择器与条件。
全部用合成图鉴记录与阵容，不读抓包/背包数据；`texts.GRANTERS` 只用来核对原文与授予者口径。
"""
import copy
import json
import types

import pytest

from aoqi_sim import heroes
from aoqi_sim.assemble import LINGCHU_DREAM_TEAM
from aoqi_sim.clauses import _STATUSES
from aoqi_sim.effects import PluginError, validate_effect
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import _add_hero_skill_effects, _record_hero_skill
from aoqi_sim.lineup import trial_input
from aoqi_sim.miracle import TEAM_RACES as MIRACLE_TEAM_RACES
from aoqi_sim.mods import STATUS_MODS
from aoqi_sim.plugins import is_registered_selector, load_dir, load_plugin, matches, select
from aoqi_sim.status import Status
from tests.sim import generic_gaps_3_texts as texts
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_lineup import WB, side, trial_src
from tests.sim.test_trial_mode import RECIPE

ALL_PLUGINS = load_dir("plugins")
ENTRY_PLUGINS = load_dir("plugins/entries")
HERO_PLUGIN_IDS = ("英雄技:306362", "英雄技:306641", "英雄技:307434", "英雄技:307517", "英雄技:307605",
                   "英雄技:306722")

# 合成 raceId → (图鉴职业, 属性, 英雄技号)。测试不依赖真实 raceId，只有 heroSkillNo/职业/属性参与判定。
RACE_SPEC = {
    9001: ("29-24", "23", 307605),        # 王血不朽授予者（超级英雄 + 神盾）
    9002: ("21", "22", 0),               # 神速
    9003: ("24", "23", 0),               # 神盾
    9004: ("32", "27", 0),               # 神攻
    9005: ("23", "23", 0),               # 神平衡
    9006: ("33", "27", 0),               # 神平衡
    9011: ("39-24", "23", 307605),        # 第二位授予者（格子更靠后）
    9101: ("39-32", "25", 307517),        # 时轮溯宇授予者
    9102: ("32", "24", 0),
    9103: ("33", "26", 0),
    9104: ("21", "27", 0),
    9201: ("29-21", "25", 307434),        # 剑纵星澜授予者（龙神）
    9202: ("22", "25", 0),
    9301: ("39-31", "21", 306641),        # 破天道魂断归墟授予者（自身是神速）
    9302: ("21", "22", 0),
    9303: ("31", "23", 0),
    9304: ("22", "24", 0),
    9305: ("32", "25", 0),
    9401: ("29-21", "27", 306362),        # 恒灭终末授予者（2026-10-26 起由插件建模）
}
SKIN_RACE = 9901                          # 9001 的皮肤：无英雄技，按本体归
_DICTIONARY = {str(race): {"groupRaceId": 0, "attributes": element, "job": job,
                           "heroSkillNo": hero_skill, "orgName": "合成%d" % race}
               for race, (job, element, hero_skill) in RACE_SPEC.items()}
_DICTIONARY[str(SKIN_RACE)] = {"groupRaceId": 9001, "attributes": "23", "job": "29-24",
                              "heroSkillNo": 0, "orgName": "合成皮肤"}


def _src(skill_ids):
    return {"skills": {str(sid): dict(texts.HERO_SKILLS[sid]) for sid in skill_ids},
            "dictionary": copy.deepcopy(_DICTIONARY)}


def _unit(team, fid, slot, race, **kw):
    """合成单位：图鉴职业/属性取自 RACE_SPEC（皮肤用 SKIN_RACE 的图鉴记录）。"""
    unit = make_unit(team, fid, slot, **kw)
    unit["race_id"] = int(race)
    record = _DICTIONARY[str(race)]
    unit["element"] = record["attributes"]
    unit["job"] = record["job"]
    return unit


def _engine(units):
    engine = Engine(make_input(units), dict(ALL_PLUGINS), handlers={}, scene_handlers={})
    engine.halt_on_end = False
    return engine


def _add(skill_id, units, team=0, src="default", warnings=None):
    if warnings is None:
        warnings = []
    if src == "default":
        src = _src([skill_id])
    return _add_hero_skill_effects(skill_id, units, team=team, src=src, warnings=warnings), warnings


def _plugin_ids(unit):
    return [item.get("id") if isinstance(item, dict) else item for item in unit.get("plugins") or []]


def _status_names(engine, uid):
    return [status.name for status in engine.statuses.all(uid)]


def _enemy(**kw):
    return _unit(1, 9, 0, 9002, hp=10 ** 9, **kw)


# ---------------------------------------------------------------- H1 通用入口

def test_h1_登记表按hero_skill_id索引且原文是当前资源口径():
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
    for sid, plugin in heroes.HERO_PLUGINS.items():
        assert plugin["hero"]["skill_id"] == sid
        assert plugin["id"] == "英雄技:%d" % sid
        assert plugin["hero"]["text"].strip(), sid
        if sid not in texts.HERO_EFFECT_TEXTS:
            # 2026-11-23：F20/F21 新增的 22 个英雄技在本夹具里没有官方原文表，逐字校验留给
            # 带官方资源的 e2e（tests/e2e_lingchu 的 f20/f21）；这里只锁结构与非空原文。
            continue
        assert plugin["hero"]["text"] == texts.HERO_EFFECT_TEXTS[sid]
        # 原文提取：从「技能效果：」截起、去掉 <br>/<font>
        assert heroes.hero_effect_text(texts.HERO_SKILLS[sid]["desc"]) == texts.HERO_EFFECT_TEXTS[sid]
    assert set(HERO_PLUGIN_IDS) <= set(ALL_PLUGINS)
    # 三个专用函数处理的英雄技不重复登记插件
    assert not set(heroes.BUILTIN_HERO_SKILLS) & set(heroes.HERO_PLUGINS)
    # 2026-10-26 恒灭之境实现之后：306362 由 `plugins/hero/306362-恒灭终末.json` 建模，
    # 不再登记为未建模（`UNMODELED_HERO_SKILLS` 保留为空表给之后的英雄技用）。
    assert heroes.UNMODELED_HERO_SKILLS == {}
    assert 306362 in heroes.HERO_PLUGINS
    assert texts.ENTRY_TEXTS["恒灭之境"] is None      # 官方词条表仍然没有[恒灭之境]的说明


@pytest.mark.parametrize("team", [0, 1])
def test_h1_双方阵营都生效(team):
    """插件命中时挂到该阵营的授予者身上（H1 推荐做法），敌方同样生效。"""
    units = [_unit(team, 1, 0, 9001, hp=1000)]
    units += [_unit(team, n, n, race, hp=900)
              for n, race in ((2, 9002), (3, 9003), (4, 9004), (5, 9005), (6, 9006))]
    units.append(_enemy() if team == 0 else _unit(0, 1, 0, 9002, hp=10 ** 9))
    info, warnings = _add(307605, units, team=team)
    assert info["active"] is True and info["counts"]["main_units"] == 6
    granter = [unit for unit in units if unit["team"] == team and unit["slot"] == 0][0]
    assert granter["hero_granter_skill"] == 307605
    assert "英雄技:307605" in _plugin_ids(granter)
    assert "英雄技:307605" not in _plugin_ids(units[1])       # 只挂授予者，不挂全体
    assert warnings == []
    engine = _engine(units)
    engine.begin()
    for unit in units:
        if unit["team"] == team:
            assert "血冠眷属" in _status_names(engine, unit["uid"])
    assert "万血之冠" in _status_names(engine, granter["uid"])


def associated_granter_units(kind):
    specs = ((1, 9002, 0), (2, 9003, 1), (3, 9004, 2),
             (4, 9005, 3), (5, 9006, 4), (6, 9003, 5))
    units = [_unit(0, fid, slot, race) for fid, race, slot in specs]
    units.append(_unit(0, 7, 8, 9001, relation={"kind": kind, "owner": "0:1"}))
    units.append(_enemy())
    return units


@pytest.mark.parametrize("kind", ["契约", "召唤"])
def test_h1_independent_contract_can_grant_hero(kind):
    units = associated_granter_units(kind)
    info, _warnings = _add(307605, units)
    granter = next(unit for unit in units if unit["uid"] == "0:7")
    assert info["active"] is True
    assert info["granter"] == "0:7"
    assert granter["hero_granter_skill"] == 307605
    assert "英雄技:307605" in _plugin_ids(granter)


@pytest.mark.parametrize("kind", ["天觉契约", "神使", "克隆", "异灵"])
def test_h1_other_companions_cannot_grant_hero(kind):
    units = associated_granter_units(kind)
    info, _warnings = _add(307605, units)
    assert info["active"] is False
    assert "主精灵或独立契约/召唤精灵" in info["reason"]
    assert "granter" not in info


def test_h1_条件不成立时插件不生效也不计未建模():
    units = [_unit(0, 1, 0, 9001, hp=1000), _unit(0, 2, 1, 9002, hp=900),
             _unit(0, 3, 2, 9004, hp=800), _unit(0, 4, 3, 9003, hp=700), _enemy()]
    info, _warnings = _add(307605, units)
    assert info["active"] is False
    assert "少于 5 位" in info["reason"]
    assert "unmodeled" not in info
    assert "英雄技:307605" not in _plugin_ids(units[0])
    assert "hero_granter_skill" not in units[0]


def test_h1_未建模英雄技写进sources_unmodeled且coverage能看到(tmp_path):
    # 2026-10-26 恒灭之境实现之后，306362 已由插件建模；这里换一个没有插件、也没有专用函数的合成技能号
    # 验证「未建模」通路仍然保留。
    unmodeled_skill = 955001
    src = {"skills": {str(unmodeled_skill): {"name": "测试未建模",
                                             "desc": "属性效果：…；技能效果：测试未建模效果"}},
           "dictionary": copy.deepcopy(_DICTIONARY)}
    units = [_unit(0, 1, 0, 9401, hp=1000), _unit(0, 2, 1, 9002, hp=900), _enemy()]
    info, _warnings = _add(unmodeled_skill, units, src=src)
    assert info["active"] is False and info["unmodeled"]["kind"] == "英雄技技能效果"
    assert info["unmodeled"]["reason"] == "未建模"
    assert info["unmodeled"]["text"] == "测试未建模效果"
    hero_sources, unmodeled = {}, {}
    _record_hero_skill(info, hero_sources, unmodeled, 0)
    assert hero_sources["0"]["skill_id"] == unmodeled_skill and "unmodeled" not in hero_sources["0"]
    assert unmodeled["hero_skill:%d" % unmodeled_skill]["name"] == "测试未建模"

    # coverage --input 也能看到英雄技技能效果未建模（H1-2.3）
    import battle_sim_main
    inp = {"version": 1, "units": [], "sources": {"unmodeled": unmodeled}}
    path = tmp_path / "input.json"
    path.write_text(json.dumps(inp, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "coverage"
    args = types.SimpleNamespace(input=[str(path)], out=str(out), lingchu=None, progression=None,
                                 cache=None)
    assert battle_sim_main.cmd_coverage(args) == 0
    report = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    assert report["hero_skill"]["items"][0]["skill_id"] == unmodeled_skill
    assert report["hero_skill"]["items"][0]["reason"] == "未建模"
    text = (out / "coverage.txt").read_text(encoding="utf-8")
    assert "英雄技技能效果未建模" in text and "测试未建模" in text


def test_h1_原文没有技能效果段与原文不可用():
    """只有属性效果的英雄技不计未建模；原文拿不到时只写摘要，不猜。"""
    only_attribute = {"skills": {"123456": {"name": "只有属性",
                                            "desc": "属性效果：己阵精灵获得生命值提升1点"}},
                      "dictionary": copy.deepcopy(_DICTIONARY)}
    units = [_unit(0, 1, 0, 9002), _enemy()]
    info, _warnings = _add(123456, units, src=only_attribute)
    assert info["active"] is False and "unmodeled" not in info
    assert "没有技能效果段" in info["reason"]
    empty = {"skills": {}, "dictionary": copy.deepcopy(_DICTIONARY)}
    info, _warnings = _add(123456, units, src=empty)
    assert info["active"] is False and "unmodeled" not in info
    assert "原文不可用" in info["reason"]


@pytest.mark.parametrize("skill_id,members", [
    (306486, LINGCHU_DREAM_TEAM[:5]),
    (306643, ("21", "27", "21", "27")),
    (307266, tuple(sorted(MIRACLE_TEAM_RACES))[:5]),
])
def test_h1_三个旧英雄技函数在team1也生效(skill_id, members):
    units = []
    for index, value in enumerate(members):
        unit = _unit(1, index + 1, index, 9002)
        if skill_id == 306643:
            unit["element"] = value
        else:
            unit["base_race_id"] = value
            unit["race_id"] = value
        units.append(unit)
    units.append(_unit(0, 1, 0, 9002))
    info, _warnings = _add(skill_id, units, team=1, src=None)
    assert info["active"] is True
    attached = [unit for unit in units if unit["team"] == 1 and _plugin_ids(unit)]
    assert attached, "队 1 的旧英雄技函数必须真的挂上插件"


def test_h1_授予者按heroSkillNo找到且皮肤归本体():
    src = _src([307605])
    units = [_unit(0, 1, 0, SKIN_RACE, hp=1000),      # 皮肤：自己的 heroSkillNo 是 0
             _unit(0, 2, 1, 9002, hp=900), _unit(0, 3, 2, 9003, hp=800),
             _unit(0, 4, 3, 9004, hp=700), _unit(0, 5, 4, 9005, hp=600),
             _unit(0, 6, 5, 9006, hp=500), _enemy()]
    info, _warnings = _add(307605, units, src=src)
    assert info["active"] is True
    assert info["granter"] == "0:1"
    assert units[0]["hero_granter_skill"] == 307605


def test_h1_多位授予者取格子编号最小的一位并写warning():
    units = [_unit(0, 1, 0, 9001, hp=1000), _unit(0, 2, 4, 9011, hp=900),
             _unit(0, 3, 1, 9002, hp=800), _unit(0, 4, 2, 9003, hp=700),
             _unit(0, 5, 3, 9004, hp=600), _unit(0, 6, 5, 9006, hp=500), _enemy()]
    info, warnings = _add(307605, units)
    assert info["granter"] == "0:1"                         # 格子 0 < 4
    assert any("2 位授予者" in warning for warning in warnings)
    assert "hero_granter_skill" not in units[1]


def test_h1_插件原文与当前资源不一致时只告警():
    src = _src([307605])
    old = "令己阵所有神火精灵获得[血冠眷属]（持续3个大回合）"
    src["skills"]["307605"]["desc"] = "属性效果：…；技能效果：" + old
    units = [_unit(0, 1, 0, 9001, hp=1000), _unit(0, 2, 1, 9002, hp=900),
             _unit(0, 3, 2, 9003, hp=800), _unit(0, 4, 3, 9004, hp=700),
             _unit(0, 5, 4, 9005, hp=600), _unit(0, 6, 5, 9006, hp=500), _enemy()]
    info, warnings = _add(307605, units, src=src)
    assert info["active"] is True
    assert any("与插件登记不一致" in warning for warning in warnings)
    assert info["text"] == old                               # 摘要按当前资源写


# ---------------------------------------------------------------- H1：完整链路（trial_input）

def _trial_src(skill_ids=(307605, 307517, 307434, 306641, 306362)):
    src = trial_src()
    src["skills"] = {str(sid): dict(texts.HERO_SKILLS[sid]) for sid in skill_ids}
    src["skills"].update({
        "107001": {"name": "普攻", "desc": "攻击1位精灵，造成200%攻击伤害"},
        "207001": {"name": "超杀", "desc": "攻击1位精灵，造成400%攻击伤害"},
        "927001": {"name": "天命", "desc": "1.拥有[灵初被动]；"},
    })
    for race in RACE_SPEC:
        record = _DICTIONARY[str(race)]
        src["dictionary"][str(race)] = {"groupRaceId": 0, "orgName": "合成%d" % race,
                                        "norSkillNo": 107001, "ultSkillNo": 207001,
                                        "legendSkillNo": 927001,
                                        "attributes": record["attributes"], "job": record["job"],
                                        "heroSkillNo": record["heroSkillNo"]}
        src["base"][race] = copy.deepcopy(src["base"][6982])
        src["ideals"]["PET_CONFIGS"][str(race)] = RECIPE
    return src


def _trial_inp(races, skill_id, src=None):
    src = src or _trial_src()
    ps = [{"p": slot, "r": race} for slot, race in races]
    left = side(ps, sc={"h": {"i": skill_id}})
    right = side([{"p": 4, "r": 166645}], {"p4": WB})
    return trial_input(src, left, right, "精灵试用", {}, ALL_PLUGINS)


def test_h1_试用链路写出hero_skill并挂到授予者():
    inp, _warnings = _trial_inp([(0, 9001), (1, 9002), (3, 9003), (4, 9004), (6, 9005), (7, 9006)],
                                307605)
    hero_skill = inp["sources"]["hero_skill"]["0"]
    assert hero_skill["skill_id"] == 307605 and hero_skill["active"] is True
    assert hero_skill["granter"] == "0:100"
    assert hero_skill["text"] == texts.HERO_EFFECT_TEXTS[307605]
    granter = [unit for unit in inp["units"] if unit["uid"] == "0:100"][0]
    assert granter["hero_granter_skill"] == 307605 and "英雄技:307605" in _plugin_ids(granter)
    # 构建出的输入能直接开战：状态与暴击率都落到单位上
    engine = Engine(inp, dict(ALL_PLUGINS), handlers={}, scene_handlers={})
    engine.begin()
    assert "血冠眷属" in _status_names(engine, "0:100")
    assert engine.units["0:100"].flat["暴击率"] == pytest.approx(0.2)


def test_h1_试用链路未建模进sources_unmodeled():
    # 2026-10-26 恒灭之境实现之后 306362 已建模；这里换一个没有插件的合成技能号验证试用链路的未建模通路。
    unmodeled_skill = 955001
    src = _trial_src()
    src["skills"][str(unmodeled_skill)] = {"name": "测试未建模",
                                           "desc": "属性效果：…；技能效果：测试未建模效果"}
    # 让授予者 9401（超级英雄）登记这个合成技能号，试用链路的英雄技资格校验才会放行
    src["dictionary"]["9401"]["heroSkillNo"] = unmodeled_skill
    inp, _warnings = _trial_inp([(0, 9401), (1, 9002)], unmodeled_skill, src=src)
    row = inp["sources"]["unmodeled"]["hero_skill:%d" % unmodeled_skill]
    assert row["kind"] == "英雄技技能效果"
    assert row["reason"] == "未建模"
    assert inp["sources"]["hero_skill"]["0"]["active"] is False
    engine = Engine(inp, dict(ALL_PLUGINS), handlers={}, scene_handlers={})
    engine.begin()
    assert not any(status.name == "恒灭之境" for status in engine.statuses.all("0:100"))


def test_h1_敌方英雄技号来自战报hs与对手cf_hs():
    """H1-2.2：from-report 双方从战报 or.team[].players[].hs 读；from_formation 敌方从阵容 hero 条目读。"""
    from aoqi_sim.inputs import from_formation, from_report
    from tests.sim.test_inputs import CODE, LINEUP, ROSTER, formation_src
    from tests.sim.test_trial_mode import battle as report_battle
    from tests.sim.test_trial_mode import fighter, src_stub

    # from-report：战报带双方 hs，即使本阵没有授予者也要把技能号与原因记进 sources.hero_skill
    report = report_battle(fighter(0, x=0), fighter(1, x=1, y=2))
    report["raw"]["or"]["team"] = [{"id": 0, "players": [{"hs": 307605}]},
                                   {"id": 1, "players": [{"hs": 306641}]}]
    inp, _warnings = from_report(src_stub(), report, {}, trial=True)
    assert inp["sources"]["hero_skill"]["0"]["skill_id"] == 307605
    assert inp["sources"]["hero_skill"]["1"]["skill_id"] == 306641
    assert inp["sources"]["hero_skill"]["1"]["active"] is False

    # from_formation：敌方英雄技号在敌方阵容的 hero 条目里（pvp_input 从对手 cf.hs 写入）
    src = formation_src()
    src["skills"].update({str(sid): dict(texts.HERO_SKILLS[sid]) for sid in (307605,)})
    enemy_lineup = copy.deepcopy(LINEUP)
    enemy_lineup["hero"] = {"skill_id": 307605, "stats": 0, "hp": 0,
                            "damage_up": None, "damage_taken_down": None, "parsed": False}
    inp, _warnings = from_formation(src, CODE, ROSTER, enemy_lineup, plugins=ALL_PLUGINS)
    assert inp["sources"]["hero_skill"]["1"]["skill_id"] == 307605
    # 我方阵型代码选的是 306260（只有属性效果，没有技能效果段），不计未建模
    assert inp["sources"]["hero_skill"]["0"]["skill_id"] == 306260
    assert not any(key.startswith("hero_skill:306260")
                   for key in inp["sources"]["unmodeled"])


# ---------------------------------------------------------------- H2 307605 王血不朽

def _h2_units(normal=2.0):
    return [_unit(0, 1, 0, 9001, hp=1000, normal=normal),
            _unit(0, 2, 1, 9002, hp=900, normal=2.0),
            _unit(0, 3, 2, 9003, hp=800),
            _unit(0, 4, 3, 9004, hp=700),
            _unit(0, 5, 4, 9005, hp=600),
            _unit(0, 6, 5, 9006, hp=500),
            _enemy()]


def _h2_engine(units=None):
    units = units if units is not None else _h2_units()
    info, warnings = _add(307605, units, src=_src([307605]))
    engine = _engine(units)
    engine.begin()
    return engine, info, warnings


def test_h2_开战两个状态与暴击率提升():
    engine, info, _warnings = _h2_engine()
    assert info["active"] is True
    assert info["text"] == texts.HERO_EFFECT_TEXTS[307605]
    assert "己阵所有精灵" in info["text"]                    # 当前资源口径（不是旧导出的「神火精灵」）
    for uid in ("0:1", "0:2", "0:3", "0:4", "0:5", "0:6"):
        status = engine.statuses.get(uid, "血冠眷属")
        assert status is not None and status.duration == {"unit": "大回合", "left": 3}
        assert engine.units[uid].flat["暴击率"] == pytest.approx(0.2)       # 原文没写时长，按永久
    crown = engine.statuses.get("0:1", "万血之冠")
    assert crown is not None and crown.duration == {"unit": "大回合", "left": 3}
    assert not engine.statuses.has("0:2", "万血之冠")
    # 插件 note 写明旧导出差异（note 只是插件文件里的说明，load_plugin 不保留 note 字段）
    plugin_file = heroes.HERO_DIR / "307605-王血不朽.json"
    note = json.loads(plugin_file.read_text(encoding="utf-8"))["note"]
    assert "神火精灵" in note


def test_h2_血冠灵力按实际倍率获得_非神火减半_辅助技为零():
    engine, _info, _warnings = _h2_engine()
    granter = engine.units["0:1"]
    engine.execute(granter, "normal", engine.skill_for(granter, "normal"), targets=["1:9"])
    assert engine.current_action_multiplier == pytest.approx(2.0)          # 只读字段
    assert engine.resources[0]["血冠灵力"]["value"] == 200
    assert engine.counter("0:1", "血冠灵力额度") == 200
    # 非神火精灵获得量减半（向下取整）：0:2 属性神水，200% → 100
    ally = engine.units["0:2"]
    engine.execute(ally, "normal", engine.skill_for(ally, "normal"), targets=["1:9"])
    assert engine.resources[0]["血冠灵力"]["value"] == 300
    # 辅助技等没有直接攻击的出手获得 0
    assist = engine.units["0:3"]
    assist.spec["skills"]["normal"]["no_attack"] = True
    engine.execute(assist, "normal", engine.skill_for(assist, "normal"), targets=[])
    assert engine.resources[0]["血冠灵力"]["value"] == 300


def test_h2_每位持有者每个大回合上限1200且大回合重置():
    units = _h2_units(normal=13.0)                    # 1300% → 超过 1200
    engine, _info, _warnings = _h2_engine(units)
    granter = engine.units["0:1"]
    engine.execute(granter, "normal", engine.skill_for(granter, "normal"), targets=["1:9"])
    assert engine.resources[0]["血冠灵力"]["value"] == 1200
    engine.execute(granter, "normal", engine.skill_for(granter, "normal"), targets=["1:9"])
    assert engine.resources[0]["血冠灵力"]["value"] == 1200         # 同一大回合不再贡献
    engine.begin_round(2)                                          # 大回合开始重置额度
    assert engine.counter("0:1", "血冠灵力额度") == 0
    engine.execute(granter, "normal", engine.skill_for(granter, "normal"), targets=["1:9"])
    assert engine.resources[0]["血冠灵力"]["value"] == 2400


def test_h2_完整回合结束后消耗2000并按被治疗者面板回血():
    engine, _info, _warnings = _h2_engine()
    engine.resources[0]["血冠灵力"] = {"value": 2500, "max": None}
    engine.units["0:3"].hp = 100                       # 神盾，优先
    engine.units["0:5"].hp = 100                       # 神平衡，优先
    engine.units["0:2"].hp = 1                         # 非优先职业（神速）
    engine.end_turn(0)
    assert engine.resources[0]["血冠灵力"]["value"] == 500
    # 优先神盾/神平衡：0:3、0:5 各恢复自己面板生命 ×75%
    assert engine.units["0:3"].hp == 100 + int(800 * 0.75)
    assert engine.units["0:5"].hp == 100 + int(600 * 0.75)
    assert engine.units["0:2"].hp == 1                 # 优先组已满 2 位，不补其余职业
    # 资源不足 2000 时不消耗、不回血
    engine.units["0:3"].hp = 100
    engine.resources[0]["血冠灵力"] = {"value": 1999, "max": None}
    engine.end_turn(0)
    assert engine.resources[0]["血冠灵力"]["value"] == 1999
    assert engine.units["0:3"].hp == 100


def test_h2_持有者死亡时消耗提升至4000且照常触发():
    engine, _info, _warnings = _h2_engine()
    engine.units["0:1"].alive = False
    engine.units["0:1"].hp = 0
    engine.resources[0]["血冠灵力"] = {"value": 4000, "max": None}
    engine.units["0:3"].hp = 100
    engine.end_turn(0)
    assert engine.resources[0]["血冠灵力"]["value"] == 0
    assert engine.units["0:3"].hp == 100 + int(800 * 0.75)
    # 资源只有 2000 时死亡持有者不结算（要 4000）
    engine.units["0:1"].alive = False
    engine.units["0:1"].hp = 0
    engine.units["0:3"].hp = 100
    engine.resources[0]["血冠灵力"] = {"value": 1999, "max": None}
    engine.end_turn(0)
    assert engine.resources[0]["血冠灵力"]["value"] == 1999
    assert engine.units["0:3"].hp == 100


def test_h2_血冠之力是另一个状态不合并():
    engine, _info, _warnings = _h2_engine()
    assert "血冠之力" not in _status_names(engine, "0:1")
    assert "血冠之力" in _STATUSES and "血冠眷属" in _STATUSES


# ---------------------------------------------------------------- H3 307517 时轮溯宇

def _h3_units():
    return [_unit(0, 1, 4, 9101, hp=1000, normal=2.0),      # 授予者（诺亚）
            _unit(0, 2, 3, 9102, hp=900),
            _unit(0, 3, 5, 9103, hp=800),
            _unit(0, 4, 6, 9104, hp=700),
            _unit(1, 9, 0, 9102, hp=10 ** 9),
            _unit(1, 8, 1, 9102, hp=10 ** 9)]


def _h3_engine(units=None):
    units = units if units is not None else _h3_units()
    info, warnings = _add(307517, units, src=_src([307517]))
    engine = _engine(units)
    engine.begin()
    return engine, info, warnings


def test_h3_条件边界_4位且3种属性():
    units = _h3_units()
    info, _warnings = _add(307517, units[:4], src=_src([307517]))
    assert info["active"] is True                              # 4 位主精灵、3 种（25/24/26/27）
    # 改成 2 种属性 → 不成立
    units[2]["element"] = "24"
    units[3]["element"] = "24"
    info, _warnings = _add(307517, units[:4], src=_src([307517]))
    assert info["active"] is False and "只有 2 种神属性" in info["reason"]
    # 只有 3 位主精灵（种类够）→ 数量不成立
    info, _warnings = _add(307517, units[:3], src=_src([307517]))
    assert info["active"] is False and "少于 4 位" in info["reason"]


def test_h3_大回合开始获得抢占先机且当回合先手普攻():
    units = _h3_units()
    _add(307517, units, src=_src([307517]))
    engine = _engine(units)
    engine.run()
    extra = [entry for entry in engine.log
             if entry.get("type") == "效果" and entry.get("effect") == "额外回合"
             and entry.get("source") == "抢占先机"]
    assert extra and extra[0]["unit"] == "0:1" and extra[0]["round"] == 1
    actions = [entry for entry in engine.log if entry.get("type") == "出手"]
    assert actions[0]["actor"] == "0:1" and actions[0]["kind"] == "normal"


def test_h3_下1次出手前给攻击目标凰临印记():
    engine, _info, _warnings = _h3_engine()
    engine.begin_round(1)
    assert engine.statuses.has("0:1", "抢占先机") and engine.statuses.has("0:1", "凰临待发")
    granter = engine.units["0:1"]
    engine.execute(granter, "normal", engine.skill_for(granter, "normal"), targets=["1:9"])
    assert engine.statuses.has("1:9", "凰临印记")
    assert not engine.statuses.has("0:1", "凰临待发")          # 出手结算后按「出手」时长到期


def test_h3_受击后防暴率降低最多叠3次且到期恢复():
    engine, _info, _warnings = _h3_engine()
    engine.begin_round(1)
    granter = engine.units["0:1"]
    engine.execute(granter, "normal", engine.skill_for(granter, "normal"), targets=["1:9"])
    enemy = engine.units["1:9"]
    for _ in range(4):
        engine.strike("0:2", "1:9", 1.0, "测试")
    status = engine.statuses.get("1:9", "凰临印记·防暴降低")
    assert status is not None and status.stacks == 3
    assert enemy.mod("防暴率") == pytest.approx(-0.9)
    engine.end_round()                                        # 印记 1 个大回合到期
    assert not engine.statuses.has("1:9", "凰临印记")
    assert not engine.statuses.has("1:9", "凰临印记·防暴降低")
    assert enemy.mod("防暴率") == pytest.approx(0.0)           # 恢复被降低的防暴率


def test_h3_死亡时同纵列其他精灵防暴率降低60持续2次受击():
    engine, _info, _warnings = _h3_engine()
    engine.begin_round(1)
    granter = engine.units["0:1"]
    engine.execute(granter, "normal", engine.skill_for(granter, "normal"), targets=["1:9"])
    engine.units["1:9"].hp = 10                                # 便于击杀持有印记的精灵
    # 1:9（slot 0）与 1:8（slot 1）同纵列（slot // 3 相同）
    engine.strike("0:2", "1:9", 100.0, "测试")
    assert not engine.units["1:9"].alive
    rival = engine.units["1:8"]
    assert engine.statuses.has("1:8", "凰临印记·余威")
    assert rival.mod("防暴率") == pytest.approx(-0.6)
    # 持续 2 次受击
    engine.strike("0:2", "1:8", 1.0, "测试")
    engine.strike("0:2", "1:8", 1.0, "测试")
    assert not engine.statuses.has("1:8", "凰临印记·余威")


# ---------------------------------------------------------------- H4 307434 剑纵星澜

def _h4_units(granter_slot=3):
    return [_unit(0, 1, 0, 9202, hp=900),
            _unit(0, 2, granter_slot, 9201, hp=1000, normal=2.0),
            _unit(0, 3, 4, 9202, hp=800),
            _enemy()]


def _h4_engine(granter_slot=3):
    units = _h4_units(granter_slot)
    info, warnings = _add(307434, units, src=_src([307434]))
    engine = _engine(units)
    engine.begin()
    return engine, info, warnings


def test_h4_无阵容条件始终成立且只给身前相邻1位():
    engine, info, warnings = _h4_engine()
    assert info["active"] is True and not warnings
    assert "skipped" not in info
    revive = engine.statuses.get("0:1", "死亡复生")
    assert revive is not None and revive.params == {"hp_rate": 0.4, "base_hp": 1000}
    assert revive.charges == 1
    charge = engine.statuses.get("0:1", "暴击蓄力")
    assert charge is not None and charge.params == {"value": 1.0} and charge.charges == 1
    assert _status_names(engine, "0:2") == []                 # 龙神自己
    assert _status_names(engine, "0:3") == []                 # 更远的单位


def test_h4_龙神在第1纵列或身前为空时不发放并记原因():
    src = _src([307434])
    # 第 1 纵列（slot // 3 = 0）没有身前的格子
    units = [_unit(0, 1, 0, 9201, hp=1000), _unit(0, 2, 1, 9202, hp=900),
             _unit(1, 9, 0, 9202, hp=10 ** 9)]
    info, _warnings = _add(307434, units, src=src)
    assert info["active"] is True
    assert info["skipped"][0]["selector"] == "自身身前相邻1位精灵"
    assert "身前没有相邻格子" in info["skipped"][0]["reason"]
    engine = _engine(units)
    engine.begin()
    assert not any(engine.statuses.has(uid, "死亡复生") for uid in engine.units)
    # 身前有格子但为空：同样不发放
    units = _h4_units(granter_slot=3)
    units[0]["slot"] = 1                                      # 同横排的 0 号格空出来
    info, _warnings = _add(307434, units, src=src)
    assert "skipped" in info and info["skipped"][0]["selector"] == "自身身前相邻1位精灵"


def test_h4_死亡复生按效果来源龙神面板生命四成():
    engine, _info, _warnings = _h4_engine()
    engine.strike("1:9", "0:1", 100.0, "测试")
    assert engine.units["0:1"].alive
    assert engine.units["0:1"].hp == int(1000 * 0.4)           # 龙神面板 1000 ×40%
    assert not engine.statuses.has("0:1", "死亡复生")          # 每份只结算一次


def test_h4_暴击蓄力100在出手前生效():
    engine, _info, _warnings = _h4_engine()
    target = engine.units["1:9"]
    engine.execute(engine.units["0:1"], "normal", engine.skill_for(engine.units["0:1"], "normal"),
                   targets=["1:9"])
    assert not engine.statuses.has("0:1", "暴击蓄力")
    assert target.hp < target.max_hp
    assert engine.current_action_multiplier == pytest.approx(1.0)


def test_h4_试用链路把不发原因写进sources_hero_skill():
    inp, _warnings = _trial_inp([(0, 9201), (1, 9202)], 307434)
    row = inp["sources"]["hero_skill"]["0"]
    assert row["active"] is True
    assert row["skipped"][0]["selector"] == "自身身前相邻1位精灵"


# ---------------------------------------------------------------- H5 306362 恒灭终末（2026-10-26 起由插件建模）

def test_h5_base_job_kinds条件计数():
    def units(jobs):
        picked = []
        for index, job in enumerate(jobs):
            unit = _unit(0, index + 1, index, 9002)
            unit["job"] = job
            picked.append(unit)
        picked.append(_enemy())
        return picked
    three = units(["21", "32", "33", "21"])
    assert heroes.evaluate_requires({"base_job_kinds_gte": 4}, three, 0)["active"] is False
    assert heroes.evaluate_requires({"base_job_kinds_gte": 4}, three, 0)["counts"]["base_job_kinds"] == 3
    four = units(["21", "32", "33", "24"])
    result = heroes.evaluate_requires({"base_job_kinds_gte": 4}, four, 0)
    assert result["active"] is True and result["counts"]["base_job_kinds"] == 4
    assert heroes.evaluate_requires({"base_job_kinds_gte": 5}, four, 0)["active"] is False


def test_h5_实现之后由插件建模_详细行为见test_hengmie():
    """2026-10-26 恒灭之境实现之后：306362 不再是「只登记未建模」，改由插件按技能号挂到授予者身上；
    计数、挂层与减魂的逐项验收见 `tests/sim/test_hengmie.py`。"""
    units = [_unit(0, 1, 0, 9401, hp=1000), _unit(0, 2, 1, 9002, hp=900),
             _unit(0, 3, 2, 9004, hp=800), _unit(0, 4, 3, 9003, hp=700),
             _unit(0, 5, 4, 9005, hp=600), _enemy()]
    info, _warnings = _add(306362, units, src=_src([306362]))
    assert info["active"] is True
    assert info["plugin"] == "英雄技:306362"
    assert "unmodeled" not in info
    assert "英雄技:306362" in _plugin_ids(units[0])
    assert units[0]["hero_granter_skill"] == 306362


# ---------------------------------------------------------------- H6 306641 破天道魂断归墟

def _h6_units():
    return [_unit(0, 1, 0, 9302, hp=1000),       # 神速，站位最前
            _unit(0, 2, 3, 9304, hp=900),        # 神攻
            _unit(0, 3, 6, 9303, hp=800),        # 神速，站位最后
            _unit(0, 4, 4, 9301, hp=700),        # 授予者本人也是神速
            _unit(0, 5, 7, 9305, hp=600),        # 神攻，站位最后
            _unit(0, 6, 2, 9304, hp=500),        # 神攻，但站位不是最后 2 位
            _enemy()]


def _h6_engine():
    units = _h6_units()
    info, warnings = _add(306641, units, src=_src([306641]))
    engine = _engine(units)
    engine.begin()
    return engine, info, warnings


def test_h6_条件边界_神速1位不触发():
    units = _h6_units()
    units[2]["job"] = "22"                       # 神速只剩授予者同伴 0:1 一位
    units[3]["job"] = "22"
    info, _warnings = _add(306641, units, src=_src([306641]))
    assert info["active"] is False and "神速精灵 1 位" in info["reason"]


def test_h6_开战按站位发放两个状态_授予者按站位参与():
    engine, info, _warnings = _h6_engine()
    assert info["active"] is True
    assert _status_names(engine, "0:1") == ["葬神不息"]
    assert _status_names(engine, "0:4") == ["葬神不息"]        # 授予者自己也是神速，按站位照常获得
    assert _status_names(engine, "0:2") == ["命尽无常"]
    assert _status_names(engine, "0:5") == ["命尽无常"]
    assert _status_names(engine, "0:3") == []                  # 站位最前 2 位神速是 0:1/0:4
    assert _status_names(engine, "0:6") == []                  # 站位最后 2 位神攻是 0:2/0:5


def test_h6_动态发放后词条绑定_死亡给较少连携储备的一位():
    engine, _info, _warnings = _h6_engine()
    assert any(binding[0]["id"] == "词条:葬神不息" for binding in engine.bindings)
    assert any(binding[0]["id"] == "词条:命尽无常" for binding in engine.bindings)
    # 0:2 已经有一份[连携储备]，死亡时 0:5（没有）才是「较少」的一位
    engine.add_status("0:2", Status("连携储备", "测试", charges=1), "测试")
    engine.strike("1:9", "0:1", 100.0, "测试")           # 0:1 是葬神不息持有者
    assert not engine.units["0:1"].alive
    assert engine.statuses.stacks("0:5", "连携储备") == 1
    assert engine.statuses.stacks("0:2", "连携储备") == 1
    # 命尽无常持有者击杀目标后给葬神不息持有者[生命补给·200000]
    engine.units["1:9"].hp = 10
    engine.strike("0:2", "1:9", 100.0, "测试")
    assert not engine.units["1:9"].alive
    assert engine.statuses.stacks("0:4", "生命补给") == 1


# ---------------------------------------------------------------- H1-4 新增选择器与条件

def _selector_engine():
    units = _h6_units()
    _add(306641, units, src=_src([306641]))
    engine = _engine(units)
    engine.begin()
    ctx = {"team": 0, "owner": engine.units["0:1"], "engine": engine, "units": engine.units,
           "statuses": engine.statuses, "unit_counters": engine.unit_counters}
    return engine, ctx


def test_h1_4_英雄技授予者选择器与条件():
    engine, ctx = _selector_engine()
    assert select("英雄技授予者", {}, ctx, engine.units) == ["0:4"]      # 9301 授予者
    assert matches({"owner.is_hero_granter": True}, ctx) is False        # 0:1 不是授予者
    assert matches({"owner.is_hero_granter": True}, dict(ctx, owner=engine.units["0:4"])) is True
    assert is_registered_selector("英雄技授予者")
    with pytest.raises(PluginError):
        load_plugin({"id": "测试", "name": "测试", "status": "待验证", "triggers": [
            {"when": "开战", "target": "自身", "if": {"owner.is_hero_granter": False},
             "do": [{"effect": "无操作", "note": "测试"}]}]}, "测试插件")


def test_h1_4_站位最前最后选择器按纵深与格子编号排序():
    engine, ctx = _selector_engine()
    # 神速：0:1（slot0，纵深0）、0:4（slot4，纵深1）、0:3（slot6，纵深2）
    assert select("己阵站位最前2位神速精灵", {}, ctx, engine.units) == ["0:1", "0:4"]
    assert select("己阵站位最后2位神速精灵", {}, ctx, engine.units) == ["0:3", "0:4"]
    # 神攻：0:6（slot2，纵深0）、0:2（slot3，纵深1）、0:5（slot7，纵深2）
    assert select("己阵站位最前2位神攻精灵", {}, ctx, engine.units) == ["0:6", "0:2"]
    assert select("己阵站位最前2位精灵", {}, ctx, engine.units) == ["0:1", "0:6"]
    # 「其他」排除持有者自己
    ctx4 = dict(ctx, owner=engine.units["0:4"])
    assert select("己阵站位最后2位神速其他精灵", {}, ctx4, engine.units) == ["0:3", "0:1"]


def test_h1_4_身前相邻1位精灵不做横排兜底():
    engine, ctx = _selector_engine()
    assert select("自身身前相邻1位精灵", {}, dict(ctx, owner=engine.units["0:2"]),
                  engine.units) == ["0:1"]
    assert select("自身身前相邻1位精灵", {}, dict(ctx, owner=engine.units["0:1"]),
                  engine.units) == []
    # 身前格子为空（0:4 slot4 → slot1 没有人）时不找横排相邻
    assert select("自身身前相邻1位精灵", {}, dict(ctx, owner=engine.units["0:4"]),
                  engine.units) == []


def test_h1_4_生命最低优先职业选择器先职业后补足_含死亡():
    engine, ctx = _selector_engine()
    engine.units["0:3"].hp = 10                 # 神速，血量最低
    engine.units["0:4"].hp = 50                 # 神速授予者
    engine.units["0:2"].hp = 100                # 神攻
    engine.units["0:6"].hp = 120                # 神攻
    assert select("己阵生命值最低2位优先神攻神速精灵", {}, ctx, engine.units) == ["0:3", "0:4"]
    # 含死亡单位（沿用「己阵生命值最低N位」口径，hp 记 0）
    engine.units["0:3"].alive = False
    engine.units["0:3"].hp = 0
    assert select("己阵生命值最低2位优先神攻神速精灵", {}, ctx, engine.units)[0] == "0:3"
    # 优先职业不足 2 位时从其余精灵补
    assert select("己阵生命值最低2位优先神平衡精灵", {}, ctx, engine.units) == ["0:3", "0:4"]


def test_h1_4_站位选择器只取主精灵_身前相邻优先主精灵():
    # 站位最前/最后只取存活主精灵：契约单位即使职业与站位符合也不参与
    units = [_unit(0, 1, 0, 9302, hp=1000),
             _unit(0, 2, 8, 9303, hp=900)]
    units[1]["relation"] = {"kind": "契约", "owner": "0:1"}
    units.append(_enemy())
    engine = _engine(units)
    engine.begin()
    ctx = {"team": 0, "owner": engine.units["0:1"], "engine": engine, "units": engine.units,
           "statuses": engine.statuses, "unit_counters": engine.unit_counters}
    assert select("己阵站位最前2位神速精灵", {}, ctx, engine.units) == ["0:1"]
    # 身前相邻：同格的主精灵与神使优先主精灵
    units = [_unit(0, 1, 0, 9302, hp=1000), _unit(0, 3, 3, 9302, hp=900)]
    units.append(_unit(0, 2, 0, 9302, hp=800))
    units[2]["relation"] = {"kind": "神使", "owner": "0:1"}
    units.append(_enemy())
    engine = _engine(units)
    engine.begin()
    ctx = {"team": 0, "owner": engine.units["0:3"], "engine": engine, "units": engine.units,
           "statuses": engine.statuses, "unit_counters": engine.unit_counters}
    assert select("自身身前相邻1位精灵", {}, ctx, engine.units) == ["0:1"]


def test_h1_4_新积木改阵营资源的参数校验():
    validate_effect({"effect": "改阵营资源", "resource": "血冠灵力", "side": "己阵", "value": 0,
                     "value_from_action_multiplier": True, "halve_unless_element": "23",
                     "holder_cap": {"name": "血冠灵力额度", "value": 1200}}, "测试")
    with pytest.raises(PluginError):
        validate_effect({"effect": "改阵营资源", "resource": "血冠灵力", "side": "己阵", "value": 0,
                         "holder_cap": {"name": "", "value": 1200}}, "测试")
    with pytest.raises(PluginError):
        validate_effect({"effect": "改阵营资源", "resource": "血冠灵力", "side": "己阵", "value": 0,
                         "holder_cap": {"name": "额度", "value": -1}}, "测试")


# ---------------------------------------------------------------- 状态与词条登记

def test_新增状态与词条都已登记():
    assert set(ENTRY_PLUGINS) >= {"词条:血冠眷属", "词条:万血之冠", "词条:凰临印记"}
    for name in ("血冠眷属", "万血之冠", "凰临印记", "凰临待发",
                 "凰临印记·防暴降低", "凰临印记·余威"):
        assert name in _STATUSES
    assert STATUS_MODS["凰临印记·防暴降低"] == (("防暴率", -1),)
    assert STATUS_MODS["凰临印记·余威"] == (("防暴率", -1),)
    assert ENTRY_PLUGINS["词条:血冠眷属"]["activate_on_gain"] is True
    assert ENTRY_PLUGINS["词条:万血之冠"]["activate_on_gain"] is True
    assert ENTRY_PLUGINS["词条:凰临印记"]["activate_on_gain"] is True


def test_h1_4_倍率取百分数先去浮点尾数():
    # 2.3 * 100 = 229.99999999999997，直接 floor 会少 1 点；先 round(…, 6) 再取整（验收建议）
    from aoqi_sim.effects import apply_effect
    calls = []
    fake = types.SimpleNamespace(current_action_multiplier=2.3,
                                 change_resource=lambda team, res, delta, src: calls.append(delta))
    apply_effect(fake, {"effect": "改阵营资源", "resource": "血冠灵力", "side": "己阵", "value": 0,
                        "value_from_action_multiplier": True}, [], {"team": 0}, "测试")
    assert calls == [230]
