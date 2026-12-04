# -*- coding: utf-8 -*-
"""M2 t2：七只灵初（6521/7618/7666/7684/7686/7688/7692）的「原文 ↔ 插件」快照锁 + 7666 治疗目标收紧锁。

本文件只做两件离线可证的事（不重复造引擎行为；行为级规格用例在 tests/e2e_lingchu，不可改）：

1. **原文快照**：七只的精灵插件 source.text / register[].text 逐字来自
   output/lingchu.json（version 20261120092143360）的技能原文；六个专属词条的关键数字
   与官方词条说明逐条对应。原文将来换版时这些断言会先红，避免「插件文字飘走」。
2. **B1（t1 §5-B1）行为锁**：7666 超杀治疗目标改用选择器
   『己阵生命值最低1位灵初王者龙』（本体 7666 / 分身 / 皮肤按本体归一，只取存活），
   己阵有更残血的非灵初王者龙时，治疗仍只给灵初王者龙；治疗基数是自身面板基础生命值上限
   （50% / 200%），不是战斗中的生命上限。
"""
import json
from pathlib import Path

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.plugins import (CONDITIONS, SELECTORS, PluginError, is_registered_selector,
                              load_dir, load_plugin, matches, select)
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIRITS = load_dir(str(REPO_ROOT / "plugins" / "spirits"))
ENTRIES = load_dir(str(REPO_ROOT / "plugins" / "entries"))
LINGCHU = json.loads((REPO_ROOT / "output" / "lingchu.json").read_text(encoding="utf-8"))
CATALOG = {item["race_id"]: item for item in LINGCHU["spirits"]}
OFFICIAL_ENTRIES = LINGCHU["entries"]

# M2 七只：raceId → (插件相对路径, 插件 id)
SEVEN = {
    6521: ("SSS/6521-尼莫妮", "精灵:6521:强化出手"),
    7618: ("S/7618-潘多拉", "精灵:7618:女仆助力"),
    7666: ("SP/7666-龙尊", "精灵:7666:王者之刃"),
    7684: ("A/7684-正义", "精灵:7684:正义天平"),
    7686: ("SSS/7686-梵天", "精灵:7686:命律咏叹"),
    7688: ("A/7688-卡拉", "精灵:7688:糖衣恶咒"),
    7692: ("SS/7692-诺雅", "精灵:7692:星辉予愿"),
}

# 五个有官方说明的专属词条：词条名 → (归属 raceId, 官方说明里必须逐字出现的关键句)
ENTRY_ANCHORS = {
    "王者之刃": (7666, ("出手后，若触发暴击，则令下1位灵初王者龙获得气势100点",
                        "每个大回合仅触发1次", "移除自身的[隐身]",
                        "令下1位存活的灵初王者龙获得[隐身]")),
    "正义天平": (7684, ("己阵精灵死亡后，根据敌阵死亡精灵数量触发相应效果",
                        "令灵初塔罗正义恢复自身100%基础生命值上限的生命值",
                        "800点[格挡之力]", "400点[格挡之力]", "降低敌阵4点通灵之魂",
                        "令灵初塔罗正义恢复自身50%基础生命值上限的生命值")),
    "女仆助力·潘多拉": (7618, ("灵初王者阿瑞斯受到伤害后若存活",
                              "则令灵初潘多拉获得1次[连携储备]（可触发3次）",
                              "令灵初王者阿瑞斯恢复其基础生命值上限100%的生命值（仅触发1次）")),
    "糖衣恶咒": (7688, ("己阵精灵恢复生命后，降低敌阵3点通灵之魂",)),
    "星辉予愿": (7692, ("若在4次受击内被击杀，则令攻击者获得1次[回气储备]",)),
}

DRAGON_SELECTOR = "己阵生命值最低1位灵初王者龙"


def _skill_blob(race):
    """某只灵初全部技能位原文（含换行）拼成的检索串；插件文字必须是它的逐字子串。"""
    return "\n".join(skill["desc"] for skill in CATALOG[race]["skills"])


def _plugin(plugin_id):
    assert plugin_id in SPIRITS, plugin_id
    return SPIRITS[plugin_id]


def _entry(name):
    assert "词条:" + name in ENTRIES, name
    return ENTRIES["词条:" + name]


def _engine(units, plugins=None):
    engine = Engine(make_input(units), plugins or {})
    engine.halt_on_end = False
    engine.begin()
    return engine


# ---------------------------------------------------------------- 原文快照（七只精灵插件）

def test_snapshot_version_is_the_authoritative_20261204():
    """口径锚：插件文字必须来自这份快照；换版时这条先红，提醒重跑快照断言。

    2026-11-27 重导出：version=20261127188505350、count=193（新增 7704/7712/7720 与另外两只）。
    2026-12-04 周五更新重导出：version=20261203961480060、count=195（新增 7722 [灵初]圣冕黄金龙尊、
    7740 [灵初]霜冕极魄·冰灵王）。本条按设计在换版时先红，本次已随快照刷新同步
    （Wave 15 Phase 2B：过期快照门禁修复，除版本号与只数外无其它改动）。
    """
    assert LINGCHU["version"] == "20261203961480060"
    assert LINGCHU["count"] == 195


@pytest.mark.parametrize("race", sorted(SEVEN))
def test_spirit_plugin_texts_are_verbatim_official(race):
    """source.text 与每条 register 文字都是 output/lingchu.json 技能原文的逐字子串。"""
    _, plugin_id = SEVEN[race]
    plugin = _plugin(plugin_id)
    load_plugin(dict(plugin))                     # 结构可再校验一遍
    blob = _skill_blob(race)
    assert plugin["source"]["kind"] == "技能子句"
    assert plugin["source"]["text"] in blob, (race, plugin["source"]["text"])
    assert plugin["register"], plugin_id
    for row in plugin["register"]:
        assert row["races"] == [race], (plugin_id, row["races"])
        assert row["text"] in blob, (race, row["text"])
    # 七只本批一律「待验证」：不得擅自升级
    assert plugin["status"] == "待验证", plugin_id


# ---------------------------------------------------------------- 原文快照（六个专属词条）

@pytest.mark.parametrize("name", sorted(ENTRY_ANCHORS))
def test_entry_snapshot_anchors_official_text(name):
    """有官方说明的词条：原文关键句逐字存在，且被本只精灵的技能引用。"""
    race, anchors = ENTRY_ANCHORS[name]
    assert name in OFFICIAL_ENTRIES, name
    desc = OFFICIAL_ENTRIES[name]["desc"]
    for anchor in anchors:
        assert anchor in desc, (name, anchor, desc)
    referenced = {str(skill_id) for skill_id in OFFICIAL_ENTRIES[name]["referenced_by"]}
    assert any(skill["skill_id"] in referenced for skill in CATALOG[race]["skills"]), name
    skills_with_entry = [skill for skill in CATALOG[race]["skills"] if name in skill["entries"]]
    assert skills_with_entry, name
    entry = _entry(name)
    assert entry["status"] == "待验证", name


def test_entry_king_blade_numbers_follow_official_text():
    """「令下1位灵初王者龙获得气势100点（每个大回合仅触发1次）」↔ 改气势 100 / per_round 1。"""
    entry = _entry("王者之刃")
    crit = entry["triggers"][0]
    assert crit["when"] == "攻击后" and crit["if"]["event.crit"] is True
    assert crit["target"] == "己阵下1位存活灵初王者龙"
    assert crit["limit"] == {"per_round": 1}
    assert crit["do"][0] == {"effect": "改气势", "value": 100}
    # 「自身回合结束后，移除自身的[隐身]，令下1位存活的灵初王者龙获得[隐身]」
    strip = entry["triggers"][1]
    grant = entry["triggers"][2]
    assert strip["target"] == "自身" and strip["do"][0]["name"] == "隐身"
    assert grant["target"] == "己阵下1位存活灵初王者龙"
    assert grant["do"][0]["name"] == "隐身" and grant["do"][0]["max_stacks"] == 1
    assert entry["activate_on_gain"] is True          # 跨单位发放：获得时绑定


def test_entry_justice_scale_numbers_follow_official_text():
    """三档：100%/100%/50% 基础生命；800 / 400 [格挡之力]；0 位档额外 −4 魂；[集中·全体] 3 回合。"""
    entry = _entry("正义天平")
    tiers = entry["triggers"]
    assert [tier["if"].get("enemy.dead_count_lte") for tier in tiers] == [0, 2, None]
    assert [tier["if"].get("enemy.dead_count_gt") for tier in tiers] == [None, 0, 2]
    rates = [next(e for e in tier["do"] if e["effect"] == "回血")["base_hp_rate"]
             for tier in tiers]
    assert rates == [1, 1, 0.5]
    blocks = [next((e["value"] for e in tier["do"]
                    if e.get("effect") == "改计数" and e.get("name") == "格挡之力"), None)
              for tier in tiers]
    assert blocks == [800, 400, None]
    drains = [next((e["value"] for e in tier["do"] if e["effect"] == "改阵营资源"), None)
              for tier in tiers]
    assert drains == [-4, None, None]
    for tier in tiers:
        focus = next(e for e in tier["do"] if e.get("name") == "集中·全体")
        assert focus["duration"] == {"unit": "对方完整回合", "left": 3}
    assert all(any(e.get("effect") == "消耗状态" for e in tier["do"]) for tier in tiers)


def test_entry_maid_assist_numbers_follow_official_text():
    """「恢复其基础生命值上限100%…（仅触发1次）」↔ base=owner / rate 1 / per_battle 1；储备 3 层。"""
    entry = _entry("女仆助力·潘多拉")
    heal = next(trigger for trigger in entry["triggers"]
                if any(e.get("effect") == "回血" for e in trigger["do"]))
    effect = next(e for e in heal["do"] if e["effect"] == "回血")
    assert effect["base"] == "owner" and effect["base_hp_rate"] == 1
    assert heal["limit"] == {"per_battle": 1}
    reserve = next(trigger for trigger in entry["triggers"]
                   if any(e.get("name") == "连携储备" for e in trigger["do"]))
    assert reserve["if"]["owner.race_in"] == [7616]       # 「灵初王者阿瑞斯」= 本体 7616
    granted = next(e for e in reserve["do"] if e["name"] == "连携储备")
    assert granted["max_stacks"] == 3                      # 「可触发3次」


def test_entry_candy_curse_drains_three_souls():
    """「己阵精灵恢复生命后，降低敌阵3点通灵之魂」↔ 回血后 / 敌阵 −3。"""
    entry = _entry("糖衣恶咒")
    trigger = entry["triggers"][0]
    assert trigger["when"] == "回血后"
    drain = next(e for e in trigger["do"] if e["effect"] == "改阵营资源")
    assert (drain["resource"], drain["side"], drain["value"]) == ("通灵之魂", "敌阵", -3)


def test_entry_star_wish_four_hits_maps_to_counter_lt_five():
    """「若在4次受击内被击杀」↔ 先计受击再判死亡 ⇒ 判据是受击计数 < 5（= 1~4 次）。"""
    entry = _entry("星辉予愿")
    tick = entry["triggers"][0]
    assert tick["when"] == "受击" and tick["do"][0]["value"] == 1
    death = entry["triggers"][1]
    assert death["when"] == "首次死亡"
    assert death["if"]["owner.counter_lt"] == {"name": "星辉予愿受击次数", "value": 5}
    granted = death["do"][0]
    assert granted["name"] == "回气储备" and granted["charges"] == 1
    assert death["target"] == "行动者"                     # 「令攻击者获得」


def test_entry_jingji_specialization_is_status_name_only():
    """[竞技专精] 官方只有状态名（词条表里没有说明，只有[竞技模式]），实现只登记状态名。"""
    assert "竞技专精" not in OFFICIAL_ENTRIES
    assert "竞技模式" in OFFICIAL_ENTRIES
    legend = next(skill for skill in CATALOG[7684]["skills"] if skill["field"] == "legendSkillNo")
    assert "[竞技专精]" in legend["desc"]
    assert "竞技专精" in legend["entries"]
    entry = _entry("竞技专精")
    assert entry["status"] == "待验证"
    assert entry.get("activate_on_gain") is None
    assert any(effect.get("effect") == "无操作" for trigger in entry["triggers"]
               for effect in trigger["do"])


# ---------------------------------------------------------------- B1：7666 治疗目标收紧

def test_dragon_heal_selector_registered():
    assert DRAGON_SELECTOR in SELECTORS
    assert is_registered_selector(DRAGON_SELECTOR)
    # 与 7686 的同族选择器并存（互不顶替）
    assert "己阵生命值最低1位灵初龙脉梵天" in SELECTORS


def test_dragon_heal_triggers_use_the_dragon_selector():
    """超杀两条治疗触发器（50% / 200%）目标都必须是灵初王者龙，且共用 3 次额度。"""
    plugin = _plugin("精灵:7666:王者之刃")
    heal_triggers = [trigger for trigger in plugin["triggers"]
                     if any(e.get("effect") == "回血" for e in trigger["do"])]
    assert len(heal_triggers) == 2
    for trigger in heal_triggers:
        assert trigger["target"] == DRAGON_SELECTOR
        assert trigger["if"]["owner.status"] == "龙尊权能"
        assert trigger["if"]["skill.kind"] == "ultimate"
        assert trigger["limit"]["per_battle"] == 3          # 「可触发3次」
        assert trigger["limit"]["group"] == "龙尊超杀治疗"
    # note 不随 load_plugin 返回（加载器只保留机制字段），直读文件
    note = json.loads((REPO_ROOT / "plugins" / "spirits" / "SP" / "7666-龙尊.json")
                      .read_text(encoding="utf-8"))["note"]
    assert "近似" not in note                               # 旧的近似口径已删除
    assert "己阵生命值最低1位灵初王者龙" in note             # 新口径写进 note
    # 审查 R1 修复与两条口径说明都要在 note 里留痕，不许静默删除/回退（见实现说明 §3.2）
    assert "互斥分档" in note and "P7" in note and "上限同源" in note
    # 50% 触发器必须带「否则」半边；200% 触发器不能带（否则两档都落空）
    by_rate = {trigger["do"][0]["base_hp_rate"]: trigger for trigger in heal_triggers}
    assert by_rate[2]["if"]["owner.vigour_gte"] == 200
    assert "owner.vigour_lt" not in by_rate[2]["if"]
    assert by_rate[0.5]["if"]["owner.vigour_lt"] == 200
    assert "owner.vigour_gte" not in by_rate[0.5]["if"]


def _dragon_board(owner_initial=None, mate_initial=None, other_hp=1, mate_hp=500):
    """己阵：7666 本体 + 更残血的非灵初王者龙（7150）+ 7666 分身。"""
    owner = make_unit(0, 1, 0, hp=1000, race_id=7666)
    owner["plugins"].append("精灵:7666:王者之刃")
    other = make_unit(0, 2, 1, hp=1000, race_id=7150)       # 非灵初王者龙
    mate = make_unit(0, 3, 2, hp=1000, race_id=7666)        # 分身的 raceId 与本体相同
    if owner_initial is not None:
        owner["initial"] = owner_initial
    if mate_initial is not None:
        mate["initial"] = mate_initial
    engine = _engine([owner, other, mate, make_unit(1, 9, 0, hp=10 ** 9)],
                     {"精灵:7666:王者之刃": _plugin("精灵:7666:王者之刃")})
    assert set(engine.units) == {"0:1", "0:2", "0:3", "1:9"}   # 开战没放分身（无[龙尊权能]）
    engine.add_status("0:1", Status("龙尊权能", "M2", tags=("正面",)), "M2")
    engine.units["0:2"].hp = other_hp
    if mate_hp is not None:
        engine.units["0:3"].hp = mate_hp
    return engine


def _heal_units(engine):
    return [entry["unit"] for entry in engine.log if entry.get("type") == "回血"]


def test_dragon_selector_picks_lowest_dragon_not_lowest_ally():
    engine = _dragon_board()
    ctx = {"engine": engine, "units": engine.units, "statuses": engine.statuses,
           "team": 0, "owner": engine.units["0:1"], "round": engine.round}
    # 收紧后的目标只有灵初王者龙
    assert select(DRAGON_SELECTOR, {}, ctx, engine.units) == ["0:3"]
    # 收紧前用的「己阵生命值最低1位」会选到更残血的非灵初王者龙 ⇒ 这就是 B1 的回归面
    assert select("己阵生命值最低1位", {}, ctx, engine.units) == ["0:2"]


def test_dragon_selector_matches_skin_by_base_race_and_skips_dead():
    owner = make_unit(0, 1, 0, hp=1000, race_id=7666)
    skin = make_unit(0, 2, 1, hp=1000, race_id=766601, base_race_id=7666)
    dead = make_unit(0, 3, 2, hp=1000, race_id=7666)
    engine = _engine([owner, skin, dead, make_unit(1, 9, 0, hp=10 ** 9)])
    engine.units["0:2"].hp = 700
    engine.units["0:3"].hp = 1
    engine.units["0:3"].alive = False
    ctx = {"engine": engine, "units": engine.units, "statuses": engine.statuses,
           "team": 0, "owner": engine.units["0:1"], "round": engine.round}
    # 皮肤按本体归一（base_race_id=7666）能选中；死亡单位不选（回血只给存活单位）
    assert select(DRAGON_SELECTOR, {}, ctx, engine.units) == ["0:2"]


def test_dragon_heal_goes_to_dragon_and_base_is_panel_hp():
    """治疗目标 = 残血 7666 分身；50% 按本体面板基础生命（1000）算，不是战斗中生命上限（4000）。"""
    engine = _dragon_board(owner_initial={"max_hp": 4000, "hp": 4000, "vigour": 100},
                           mate_initial={"max_hp": 4000, "hp": 400, "vigour": 500},
                           mate_hp=None)
    engine.current_vigour_before = 100
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert _heal_units(engine) == ["0:3"]                    # 只治疗灵初王者龙，不给更残血的 7150
    assert engine.units["0:3"].hp == 900                     # 400 + floor(1000 × 50%)
    assert engine.units["0:2"].hp == 1                       # 非灵初王者龙没被治疗


def test_dragon_heal_two_hundred_percent_uses_same_selector():
    """气势 ≥200：只走 200% 那一档（互斥分档），目标仍是灵初王者龙，不是更低血的非王者龙。"""
    engine = _dragon_board()
    engine.current_vigour_before = 200
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert _heal_units(engine) == ["0:3"]                    # 恰好 1 条回血
    assert engine.units["0:3"].hp == 1000                    # 500 + 2000，封顶 1000
    assert engine.units["0:2"].hp == 1                       # 非灵初王者龙全程没被治疗
# ---------------------------------------------------------------- R1：互斥分档（一次超杀只走一档）

def _heal_quota(engine):
    """「龙尊超杀治疗」额度计数（两条触发器共用的 per_battle 池）。"""
    values = [value for key, value in engine.counters.items() if "龙尊超杀治疗" in str(key)]
    assert len(values) <= 1, values
    return values[0] if values else 0


def test_vigour_lt_condition_registered_and_validated():
    """owner.vigour_lt 与 owner.vigour_gte 同族：注册、取值来源一致、只接受非负数值。"""
    assert "owner.vigour_lt" in CONDITIONS
    assert matches({"owner.vigour_lt": 200}, {"event_vigour_before": 199}) is True
    assert matches({"owner.vigour_lt": 200}, {"event_vigour_before": 200}) is False
    assert matches({"owner.vigour_lt": 200}, {}) is False          # 拿不到气势时不算「小于」
    for bad in (-1, True, "200"):
        with pytest.raises(PluginError):
            load_plugin({"id": "t.vigour_lt", "name": "t", "status": "待验证",
                         "triggers": [{"when": "出手结算后", "if": {"owner.vigour_lt": bad},
                                       "target": "自身", "do": [{"effect": "无操作", "note": "x"}]}]})


def test_dragon_heal_at_two_hundred_heals_exactly_once():
    """气势 200：恰好 1 条回血、额度 +1；本体（满血档的第二目标）不会被顺带回 50%。

    判别力来自局面：本体面板 1000 但当前只有 1000/3000 血，若 50% 那条仍结算，
    它将落到本体上（+500 → 1500）。互斥后本体必须保持 1000。
    """
    engine = _dragon_board(owner_initial={"max_hp": 3000, "hp": 1000, "vigour": 200},
                           mate_initial={"max_hp": 3000, "hp": 1, "vigour": 100},
                           mate_hp=None)
    engine.current_vigour_before = 200
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert _heal_units(engine) == ["0:3"]                    # 只有 1 条
    assert _heal_quota(engine) == 1                          # 只消耗 1 份额度
    assert engine.units["0:3"].hp == 2001                    # 1 + 200% × 面板 1000
    assert engine.units["0:1"].hp == 1000                    # 本体没被 50% 顺带回血
    assert engine.units["0:2"].hp == 1


def test_dragon_heal_below_two_hundred_uses_fifty_percent():
    """气势 199：走 50% 那一档，1 条回血、额度 +1，数值 = 0.5 × 面板。"""
    engine = _dragon_board(owner_initial={"max_hp": 3000, "hp": 3000, "vigour": 100},
                           mate_initial={"max_hp": 3000, "hp": 1, "vigour": 100},
                           mate_hp=None)
    engine.current_vigour_before = 199
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert _heal_units(engine) == ["0:3"]
    assert _heal_quota(engine) == 1
    assert engine.units["0:3"].hp == 501                     # 1 + 50% × 面板 1000


def test_dragon_three_ults_each_heal_once_and_count_1_2_3():
    """连续 3 次气势 ≥200 的超杀：每次 1 条回血、额度计数 1/2/3 —— 第 3 次不会没治疗。

    修复前（双分支都结算）：heals = 2 / 1 / 0，计数 2 / 3 / 3，第 3 次分身完全没被治疗。
    """
    engine = _dragon_board(owner_initial={"max_hp": 3000, "hp": 1000, "vigour": 200},
                           mate_initial={"max_hp": 3000, "hp": 1, "vigour": 100},
                           mate_hp=None)
    counts = []
    quotas = []
    for _ in range(3):
        engine.units["0:3"].hp = 1
        before = len(_heal_units(engine))
        engine.current_vigour_before = 200
        engine.current_kind = "ultimate"
        engine.fire("出手结算后", actor=engine.units["0:1"])
        counts.append(len(_heal_units(engine)) - before)
        quotas.append(_heal_quota(engine))
        assert engine.units["0:3"].hp == 2001                # 每次都治到
    assert counts == [1, 1, 1], counts
    assert quotas == [1, 2, 3], quotas


def test_dragon_king_clone_from_legend_is_heal_target():
    """R5：7666 天命 + [龙尊权能] 开战放分身 —— 克隆体 race_id == 7666，超杀治疗能落到克隆。"""
    owner = make_unit(0, 1, 0, hp=1000, race_id=7666, tags=["龙尊"])
    owner["plugins"].append("精灵:7666:王者之刃")
    engine = _engine([owner, make_unit(1, 9, 0, hp=10 ** 9)],
                     {"精灵:7666:王者之刃": _plugin("精灵:7666:王者之刃")})
    assert engine.statuses.has("0:1", "龙尊权能")             # 引擎按龙尊标签在开战发放
    clones = [unit for unit in engine.units.values()
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"]
    assert len(clones) == 2, clones
    for clone in clones:
        assert clone.spec.get("race_id") == 7666             # 分身与本体同 raceId
    target = sorted(clones, key=lambda unit: unit.slot)[0]
    target.hp = 1
    engine.current_vigour_before = 100
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert _heal_units(engine) == [target.uid]               # 治疗落到真实克隆体
    assert target.hp == 501                                  # 1 + 50% × 面板 1000
