# -*- coding: utf-8 -*-
"""第九轮 P0/P1（2026-11-05）：处理器覆盖声明 + 断恶之刃/造化归一/造化万象词条。

锁定四件事：
1. 处理器注册表与 `HANDLER_COVERED_CLAUSES` 的原文逐字（与 `output/lingchu.json` 的天命原文一致）；
2. 补声明后 6567/6984/7560 的「处理器覆盖未审计」为 0（纯声明，不改行为）；
3. 三条新词条插件按官方 EntryConfigXML 原文实现（status 待验证、activate_on_gain），
   7632/7648/7664 的天命子句翻译后不再留未翻译片段；
4. 运行时行为：开战按条件获得状态、通灵时按首次/后续结算、超杀前按条件授予[广域打击·3]（整场 1 次）。
真实原文逐字取自 `output/lingchu.json`（2026-10-24 版）。
"""
import json
from pathlib import Path

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import load_handlers
from aoqi_sim.lingchu_status import lingchu_status
from aoqi_sim.plugins import load_dir
from aoqi_sim.skills import split_clauses
from tests.sim.simbuild import make_input, make_unit

ROOT = Path(__file__).resolve().parents[2]
LIB = load_dir(str(ROOT / "plugins"))
ENTRY_IDS = set(pid for pid in LIB if pid.startswith("词条:"))
HANDLER_RACES = set(load_handlers())
# 图鉴 groupRaceId 归一到本体的处理器关系（离线常量，只用于本模块的三只处理器精灵）
GROUP_OF = {6568: 6567, 6986: 6984, 7433: 6984}

# 官方神运技原文（output/lingchu.json 逐字复制）
LONGYAN_6567 = ("1.拥有[灵初被动]；\n2.拥有免疫气势降低效果，[受伤降低·30%]；\n"
                "3.进入战斗时，获得[力量试炼]、自身100%基础生命值上限的灵盾值")
LEI_6984 = ("1.拥有[灵初被动]和[龙尊觉醒]；\n"
            "2.进入战斗时，令敌阵极限战斗力最高的1位精灵（优先神盾，其次到神平衡、神攻、神速）获得[决战之敌]；"
            "灵初雷攻击带有[决战之敌]的精灵前，获得[固伤提升·3000]（持续1次出手）；\n"
            "3.进入战斗时，若自身有[龙尊权能]状态，获得[战神领域]，并在前3个大回合开始时，获得1点[战神不息]")
KUNWU_7560 = ("1.拥有[灵初被动]；\n2.拥有[受伤降低·30%]；\n"
              "3.进入战斗时，若己阵使用神火、神草、神水精灵中相同神属性精灵数量大于等于5位，则获得[创始合一]；"
              "若己阵使用神火、神草、神水、神无极精灵分别至少1位，且相同神属性精灵数量小于等于3位，则获得[创始开初]")
MIYA = ("1.拥有[灵初被动]；\n2.拥有[受伤降低·30%]；\n"
        "3.进入战斗时，若己阵使用神幻、神光、神火精灵中相同神属性精灵数量大于等于5位，则获得[造化归一]；"
        "若己阵使用神幻、神光、神火、神无极精灵分别至少1位，且相同神属性精灵数量小于等于3位，则获得[造化万象]")
ZHENGYI_7664 = ("1.拥有[灵初被动]；\n"
                "2.若携带契约精灵，则在进入战斗时召唤契约精灵，并令自身的契约精灵获得1次[死亡复生·50%]；\n"
                "3.若携带契约精灵，则在进入战斗时，获得1次[死亡复生·50%]、1次[暴击蓄力·100%]、[断恶之刃]")

ZAOHUA_GUIYI = ("进入战斗时，若己阵使用神幻、神光、神火精灵中相同神属性精灵数量大于等于5位，"
                "则获得[造化归一]")
ZAOHUA_WANXIANG = ("若己阵使用神幻、神光、神火、神无极精灵分别至少1位，且相同神属性精灵数量小于等于3位，"
                   "则获得[造化万象]")


# ---- 合成数据 ----

def _unit(team, fid, slot, race=1, **fields):
    panel = fields.pop("panel", None)
    unit = make_unit(team, fid, slot, race_id=race, base_race_id=race, **fields)
    if panel:
        unit["panel"].update(panel)
    return unit


def _assemble(team, fid, slot, race, legend, **fields):
    unit = _unit(team, fid, slot, race, **fields)
    result = assemble_unit(unit, legend, ENTRY_IDS, HANDLER_RACES)
    return unit, result


def _engine(units):
    for team in (0, 1):
        if not any(unit["team"] == team for unit in units):
            slot = next(slot for slot in range(9)
                        if slot not in {unit["slot"] for unit in units if unit["team"] == team})
            units.append(_unit(team, 900 + team, slot))
    engine = Engine(make_input(units), LIB, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def _spirit(race, name, legend, normal="攻击1位精灵，造成100%攻击伤害",
            ultimate="攻击1位精灵，造成100%攻击伤害"):
    return {"race_id": race, "name": name, "quality": "SS",
            "skills": [{"category": "普通技", "desc": normal},
                       {"category": "超杀技", "desc": ultimate},
                       {"category": "神运技", "desc": legend}]}


# ---- P0：处理器声明 ----

def test_handler_registry_unchanged():
    """P0 只加声明，三只处理器仍在注册表里（不锁全集：别的任务可能新增处理器）。"""
    registry = set(load_handlers())
    assert {6568, 6986, 7560} <= registry


@pytest.mark.parametrize("race,legend,expected", [
    (6568, LONGYAN_6567, ("进入战斗时，获得[力量试炼]、自身100%基础生命值上限的灵盾值",)),
    (6986, LEI_6984, ("进入战斗时，令敌阵极限战斗力最高的1位精灵（优先神盾，其次到神平衡、神攻、神速）获得[决战之敌]",
                      "灵初雷攻击带有[决战之敌]的精灵前，获得[固伤提升·3000]（持续1次出手）",
                      "进入战斗时，若自身有[龙尊权能]状态，获得[战神领域]，并在前3个大回合开始时，获得1点[战神不息]")),
    (7560, KUNWU_7560, ("进入战斗时，若己阵使用神火、神草、神水精灵中相同神属性精灵数量大于等于5位，则获得[创始合一]",
                        "若己阵使用神火、神草、神水、神无极精灵分别至少1位，且相同神属性精灵数量小于等于3位，则获得[创始开初]")),
])
def test_p0_declarations_are_verbatim_official_legend_clauses(race, legend, expected):
    """声明必须与官方天命原文逐字一致（assemble 的匹配是字符串精确相等）。"""
    declared = load_handlers()[race].HANDLER_COVERED_CLAUSES
    clauses = split_clauses(legend)
    for text in expected:
        assert text in declared
        assert text in clauses          # 逐字来自拆句结果（去掉编号后的原文）


def test_p0_handler_units_have_no_unaudited_clauses():
    """补声明后三只处理器精灵的「处理器覆盖未审计」清单为空（审计栏 6 句 → 0）。"""
    spirits = [_spirit(6567, "[灵初]炽狱狂神·龙炎", LONGYAN_6567),
               _spirit(6984, "[灵初]殛灭战神·雷", LEI_6984),
               _spirit(7560, "[灵初]创始开初·昆吾", KUNWU_7560)]
    report = lingchu_status({"spirits": spirits}, ENTRY_IDS, HANDLER_RACES, GROUP_OF)
    assert report["states"] == {"已覆盖": 3, "部分": 0, "未建模": 0}
    assert "handler_unaudited" not in report
    assert sum(len(item["clauses"]) for item in report["spirits"]) == 0


@pytest.mark.parametrize("race,legend,declared_count", [
    (6568, LONGYAN_6567, 3),
    (6986, LEI_6984, 8),
    (7560, KUNWU_7560, 2),
])
def test_p0_assemble_lists_declarations_as_covered(race, legend, declared_count):
    """装配处按逐字匹配登记为「已由处理器覆盖」：声明条数就是 covered 条数，未审计为空。"""
    unit = {"uid": "0:%d" % race, "race_id": race,
            "skills": {"normal": {"id": 1, "multiplier": 1.0},
                       "ultimate": {"id": 2, "multiplier": 2.0}}}
    result = assemble_unit(unit, legend, ENTRY_IDS, HANDLER_RACES, audit_handlers=[])
    assert result["handler_race_id"] == race
    assert result["handler_unaudited"] == []
    assert len(result["handler_covered"]) == declared_count
    assert set(load_handlers()[race].HANDLER_COVERED_CLAUSES) == set(result["handler_covered"])


# ---- P1：三份词条插件 ----

@pytest.mark.parametrize("name,official", [
    ("断恶之刃", "释放超杀前，若自身与自身的契约精灵都满血，则获得[广域打击·3]（持续1次出手；仅触发1次）"),
    # [放宽登记 · 已撤销] 2026-11-23 t21：此处原先允许 note 写旧版「恢复自身」（`official.replace("恢复其","恢复自身")`），
    # 理由：20261120 批次收口时 plugins/entries/*.json 不在当时任务的写范围；依据：output/lingchu.json
    # （version 20261120092143360）的 entries["造化归一"/"造化万象"].desc。t21 已把两个 note 更新为新原文逐字，
    # 因此撤销该兼容放宽，改为严格逐字断言（不再接受「恢复自身」写法）。
    ("造化归一", "首次通灵时，令己阵所有与自身相同神属性的精灵获得[元素共鸣]（需消耗目标100点[强化之力]，否则失效）；"
                 "后续通灵时，获得6点通灵之魂，并令己阵生命值最低的1位精灵恢复其50%基础生命值上限的生命值"),
    ("造化万象", "通灵时，令己阵所有存活精灵获得[伤害提升·50%]（持续6个己阵完整回合），"
                 "然后令己阵生命值最低的随机2位精灵恢复其50%基础生命值上限的生命值"),
])
def test_p1_entry_plugins_registered_from_official_text(name, official):
    """三个词条插件已登记：status 待验证、获得状态时绑定、note 记录官方原文。"""
    plugin = LIB["词条:" + name]
    assert plugin["status"] == "待验证"
    assert plugin["activate_on_gain"] is True
    # 2026-12-03 Wave12 Batch A：[断恶之刃] 补了官方原文与条件说明（source.text），
    # 其余两个词条仍只写 kind/name；只要求 kind 与 name 逐字一致，不锁死 source 的全部键。
    assert plugin["source"]["kind"] == "官方词条"
    assert plugin["source"]["name"] == name
    assert plugin["triggers"]
    raw = json.loads((ROOT / "plugins" / "entries" / (name + ".json")).read_text(encoding="utf-8"))
    assert official in raw["note"]          # 严格逐字：20261120 原文（见上方放宽登记）
    # 官方词条表里也确实是这段原文（output/lingchu.json 的 entries 表）
    path = ROOT / "output" / "lingchu.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        assert data["entries"][name]["desc"] == official


@pytest.mark.parametrize("clause,timing,condition_key,status_name", [
    (ZAOHUA_GUIYI, "开战", "team.same_god_element_gte", "造化归一"),
    (ZAOHUA_WANXIANG, "开战", "team.god_elements_each_and_max_lte", "造化万象"),
])
def test_p1_legend_clauses_translate_without_leftovers(clause, timing, condition_key, status_name):
    """7632/7648 的两条天命子句在 translate_partial 里不再落入 rest。"""
    plugin, rest = translate_partial(clause, "legend", "子句:测试:%s" % status_name)
    assert rest == []
    assert plugin is not None
    trigger = plugin["triggers"][0]
    assert trigger["when"] == timing
    assert condition_key in trigger["if"]
    assert trigger["do"][0]["effect"] == "加状态"
    assert trigger["do"][0]["name"] == status_name


def test_p1_zhengyi_legend_grants_duane_blade_at_battle_start():
    """7664 的第三条天命整句翻译：三份开战效果都翻出来，未翻译片段为空。"""
    clause = "若携带契约精灵，则在进入战斗时，获得1次[死亡复生·50%]、1次[暴击蓄力·100%]、[断恶之刃]"
    plugin, rest = translate_partial(clause, "legend", "子句:测试:7664")
    assert rest == []
    effects = plugin["triggers"][0]["do"]
    assert [effect["name"] for effect in effects] == ["死亡复生", "暴击蓄力", "断恶之刃"]
    assert plugin["triggers"][0]["if"] == {"owner.has_contract": True}


def test_p1_scope_spirits_fully_covered():
    """181 只里属于本批的 6 只：状态全部「已覆盖」，未建模子句与词条为 0。"""
    spirits = [_spirit(6567, "[灵初]炽狱狂神·龙炎", LONGYAN_6567),
               _spirit(6984, "[灵初]殛灭战神·雷", LEI_6984),
               _spirit(7560, "[灵初]创始开初·昆吾", KUNWU_7560),
               _spirit(7632, "[灵初]造化凝光·弥娅", MIYA),
               _spirit(7648, "[灵初]造化凝时·弥娅", MIYA),
               _spirit(7664, "[灵初]斩灭诸恶·正义", ZHENGYI_7664)]
    report = lingchu_status({"spirits": spirits}, ENTRY_IDS, HANDLER_RACES, GROUP_OF)
    assert report["states"] == {"已覆盖": 6, "部分": 0, "未建模": 0}
    assert "handler_unaudited" not in report
    for item in report["spirits"]:
        assert item["clauses"] == []
        assert item["entries"] == []
    # 7632/7648 动的是「进入战斗时…获得」两条；7664 是带条件的三效果句
    plugins = {item["race_id"]: [p if isinstance(p, str) else p["id"] for p in item["plugins"]]
               for item in report["spirits"]}
    assert "子句:7632:legend:3" in plugins[7632] and "子句:7632:legend:4" in plugins[7632]
    assert "子句:7664:legend:3" in plugins[7664]


def test_real_lingchu_coverage_numbers_when_available():
    """有 output/lingchu.json 时锁真实覆盖率：195 只快照全「已覆盖」、未建模子句与词条都是 0。

    2026-11-27 重导出为 193 只（version=20261127188505350）：Batch 1 做完引擎原语、Batch 2
    补齐 7700/7704/7712/7720 的词条与精灵插件后，193 只全部「已覆盖」。
    2026-12-04 周五更新重导出为 195 只（version=20261203961480060）：新增
    7722 [灵初]圣冕黄金龙尊 与 7740 [灵初]霜冕极魄·冰灵王（两族的天命/技能子句在当日批次
    已落库，本轮只读核验 ⇒ 195 只仍然全部「已覆盖」，未建模子句与词条均为 0）。
    """
    path = ROOT / "output" / "lingchu.json"
    if not path.exists():
        pytest.skip("没有 output/lingchu.json（数据文件不入库）")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    assert data["version"] == "20261203961480060"
    report = lingchu_status(data, ENTRY_IDS, HANDLER_RACES, GROUP_OF)
    assert report["count"] == 195
    # 2026-12-04：195 只全部「已覆盖」，没有「部分」也没有「未建模」
    assert report["states"] == {"已覆盖": 195, "部分": 0, "未建模": 0}
    assert "handler_unaudited" not in report
    # 未建模子句为空：逐只复核（不只是计数）
    remaining = {item["race_id"]: item["clauses"] for item in report["spirits"] if item["clauses"]}
    assert remaining == {}, remaining
    # 未建模词条为空
    assert report["entries"] == []
    # M1 的 F1–F10 精灵必须全部「已覆盖」（含 7698/7700 的通用句式）
    covered_races = {item["race_id"] for item in report["spirits"] if item["state"] == "已覆盖"}
    for race in (6515, 6561, 6603, 6621, 6641, 6686, 6761, 6799, 6847, 7006, 7012,
                 7210, 7237, 7261, 7495, 7690, 7698, 7700):
        assert race in covered_races, race
    # Phase 3 batch2 的四只（20261127 新增）必须在「已覆盖」名单里
    for race in (7700, 7704, 7712, 7720):
        assert race in covered_races, race
    # 2026-12-04 周五更新新增的两只（20261203 导出的 195 只快照）同样必须「已覆盖」
    for race in (7722, 7740):
        assert race in covered_races, race
    for race in (6567, 6984, 7560, 7632, 7648, 7664):
        item = next(spirit for spirit in report["spirits"] if spirit["race_id"] == race)
        assert item["state"] == "已覆盖"
        assert item["clauses"] == []


# ---- 运行时：三份词条的机制 ----

def test_zaohua_guiyi_first_and_later_psychic():
    """首次通灵给同神属性精灵[元素共鸣]（消耗 100 点强化之力）；后续通灵 +6 通灵之魂并回血。

    回血口径：20261120 原文「恢复**其**50%基础生命值上限」（旧版写「恢复自身」）按**被治疗者自己**的面板算
    （与[莲座祝福]/[万血之冠]同口径；「其」= 被治疗者，见 词条:造化归一 note 的原文对照）。
    这里让通灵者（2000）与两名队友（1000）基础生命不同，按施放者算会得到 1100，按被治疗者算才是 600；
    另放一名死亡队友（生命 0），证明「存活」选择器不会把治疗浪费在死亡单位上（本插件不带 revive）。
    """
    owner, result = _assemble(0, 1, 0, 7632, MIYA, element="28",
                              panel={"强化之力": 100, "生命": 2000})
    assert result["clauses"] == []
    same = [_unit(0, fid, slot, element="28", panel={"强化之力": 100, "生命": 1000})
            for fid, slot in ((2, 1), (3, 2), (4, 3), (5, 4))]
    other = _unit(0, 6, 5, element="25", panel={"生命": 1000})
    dead = _unit(0, 7, 6, element="25", panel={"生命": 1000})
    engine = _engine([owner] + same + [other, dead, _unit(1, 9, 0)])
    assert engine.statuses.has("0:1", "造化归一")
    engine.units["0:6"].hp = 100                 # 最低生命的存活队友、不是同神属性
    engine.units["0:7"].alive = False            # 死亡队友（生命 0）：不该被治疗
    engine.units["0:7"].hp = 0
    engine.trigger_psychic(0, "0:1", "测试", consumed=0)
    for uid in ("0:1", "0:2", "0:5"):
        assert engine.statuses.has(uid, "元素共鸣")
    assert not engine.statuses.has("0:6", "元素共鸣")
    assert engine.powers[("0:1", "强化之力")] == 0
    engine.trigger_psychic(0, "0:1", "测试", consumed=0)
    assert engine.resources[0]["通灵之魂"]["value"] == 6
    assert engine.units["0:6"].hp == 600         # 100 + 被治疗者自身 1000 的 50%（按施放者 2000 会是 1100）
    assert engine.units["0:7"].hp == 0           # 死亡单位没有被选中、也没有被复活


def test_zaohua_wanxiang_psychic_grants_damage_up_and_heals_two():
    """通灵时己阵存活精灵获得[伤害提升·50%]（6 个完整回合），最低生命 2 位各回**自己** 50% 基础生命。

    20261120 原文：「令己阵生命值最低的随机2位精灵恢复**其**50%基础生命值上限的生命值」（旧版写「恢复自身」）。
    """
    owner, result = _assemble(0, 11, 0, 7648, MIYA, element="28", panel={"生命": 2000})
    assert result["clauses"] == []
    allies = [_unit(0, fid, slot, element=element, hp=1000)
              for fid, (slot, element) in zip(range(12, 15), ((1, "25"), (2, "23"), (3, "27")))]
    dead = _unit(0, 15, 4, element="27", panel={"生命": 1000})
    engine = _engine([owner] + allies + [dead, _unit(1, 19, 0)])
    assert engine.statuses.has("0:11", "造化万象")
    engine.units["0:12"].hp = 10
    engine.units["0:13"].hp = 20
    engine.units["0:15"].alive = False           # 死亡队友：不该占用两次治疗
    engine.units["0:15"].hp = 0
    engine.trigger_psychic(0, "0:11", "测试", consumed=0)
    for uid in ("0:11", "0:12", "0:13", "0:14"):
        status = engine.statuses.get(uid, "伤害提升")
        assert status is not None
        assert status.params["value"] == 0.5
        assert status.duration == {"unit": "完整回合", "left": 6}
    assert engine.units["0:12"].hp == 510        # 10 + 被治疗者自身 1000 的 50%（按施放者 2000 会是 1010/满血）
    assert engine.units["0:13"].hp == 520
    assert engine.units["0:14"].hp == 1000
    assert engine.units["0:15"].hp == 0


def test_duane_blade_grants_wide_attack_once_per_battle():
    """断恶之刃：超杀出手前、自身满血且携带契约精灵 → [广域打击·3]（持续 1 次出手，整场 1 次）。"""
    owner, result = _assemble(0, 21, 0, 7664, ZHENGYI_7664, hp=1000)
    assert result["clauses"] == []
    contract = _unit(0, 22, 1, hp=1000, relation={"kind": "契约", "owner": "0:21"})
    engine = _engine([owner, contract, _unit(1, 29, 0)])
    assert engine.statuses.has("0:21", "断恶之刃")
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:21"], target=engine.units["1:29"], event_team=0)
    wide = engine.statuses.get("0:21", "广域打击")
    assert wide is not None and wide.params["value"] == 3
    assert wide.duration == {"unit": "出手", "left": 1}
    # 整场只触发 1 次：消耗掉以后再超杀不再获得
    engine.remove_status("0:21", "广域打击", "测试")
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:21"], target=engine.units["1:29"], event_team=0)
    assert not engine.statuses.has("0:21", "广域打击")


def test_duane_blade_requires_full_health_and_contract():
    """自身不满血、或没有契约精灵时不发放[广域打击]。"""
    hurt, _ = _assemble(0, 31, 0, 7664, ZHENGYI_7664, hp=1000)
    contract = _unit(0, 32, 1, hp=1000, relation={"kind": "契约", "owner": "0:31"})
    engine = _engine([hurt, contract, _unit(1, 39, 0)])
    engine.units["0:31"].hp = 900
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:31"], target=engine.units["1:39"], event_team=0)
    assert not engine.statuses.has("0:31", "广域打击")

    alone, _ = _assemble(0, 41, 0, 7664, ZHENGYI_7664, hp=1000)
    engine = _engine([alone, _unit(1, 49, 0)])
    assert not engine.statuses.has("0:41", "断恶之刃")   # 条件句要求携带契约精灵
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:41"], target=engine.units["1:49"], event_team=0)
    assert not engine.statuses.has("0:41", "广域打击")
