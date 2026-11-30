# -*- coding: utf-8 -*-
"""M3 · F19 七项元素技 / 赋能技（20261120 新版原文）的**行为锁**与原文锚。

与 tests/sim/test_20261120_element.py 的分工：

* 那个文件锁插件 JSON 的字面值（target / if / 关键数值），**不跑引擎**；
* 本文件跑引擎，锁「官方原文 → 装配 → 开战 / 攻击后 / 出手结算后」的实际行为，
  用来判红 2026-11-23 M3 对账发现的两个**行为级缺口**：

  - G1a / G1b：元素技「令**敌阵同横排**首位精灵…」错取施放者所在横排
    （原文的「同横排」= 己阵**达标的那一横排**）；
  - G2：元素技授予者阵亡后 [幻月绽星] 整体失效（插件缺 allow_dead_owner）。

全部离线合成数据（tests/sim/simbuild），不读 e2e 夹具、不依赖 tests/e2e_lingchu；
官方原文一律读 output/lingchu.json（version 20261120092143360）。

口径提醒：本文件「锁住行为」不等于「机制已验证」——插件 / 词条 status 仍是「待验证」，
本轮真机 0 场；文内标【推定·待验证】的地方是原文没写、只能择一的分支。
"""
import json
import os

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGINS_DIR = os.path.join(ROOT, "plugins")
ELEMENT_DIR = os.path.join(PLUGINS_DIR, "element")
LINGCHU_PATH = os.path.join(ROOT, "output", "lingchu.json")

# 技能号 → 插件文件名（与 test_20261120_element.py 同一套命名）
FILES = {
    507688: "507688-卡拉.json",
    507692: "507692-诺雅.json",
    507395: "507395-白起.json",
    507516: "507516-乾坤.json",
    507549: "507549-路西法.json",
    507096: "507096-奈非利塔.json",
    506861: "506861-元皇.json",
}

# 每项的「原文锚」：官方 desc 必须逐字含这段（效果句）
TEXT_ANCHORS = {
    507688: ("则令敌阵同横排首位精灵降低气势100点",
             "（目标可消耗165点[抵抗之力]令该效果无效）"),
    507692: ("令己阵所有神幻精灵获得[元素活化]与[幻月绽星]",),
    507395: ("令己阵所有神光精灵获得自身25%基础生命值上限的灵盾值与[元素活化]",),
    507516: ("令己阵所有神灵精灵获得[免疫]（持续1次受击）与[元素活化]",),
    507549: ("则令敌阵同横排首位精灵获得[受伤提升·80%]",
             "（目标可消耗176点[抵抗之力]令该效果无效）"),
    507096: ("选择己阵1位精灵，令其获得[意驭虚形]",),
    506861: ("选择己阵1位精灵，令其获得[元皇之力]",),
}


@pytest.fixture(scope="module")
def plugins():
    """真实插件库（plugins/ 全量，与 battle_sim_main.py 同源）。"""
    return load_dir(PLUGINS_DIR)


@pytest.fixture(scope="module")
def lingchu():
    with open(LINGCHU_PATH, encoding="utf-8") as stream:
        return json.load(stream)


def official_skill_text(catalog, skill_id):
    """output/lingchu.json 里该技能号的官方原文（desc，逐字）。"""
    for spirit in catalog.get("spirits") or ():
        for skill in spirit.get("skills") or ():
            if str(skill.get("skill_id")) == str(skill_id):
                return skill.get("desc") or ""
    raise AssertionError("output/lingchu.json 里没有技能 %s" % skill_id)


def official_entry_text(catalog, name):
    entry = (catalog.get("entries") or {}).get(name) or {}
    return entry.get("desc") or ""


def element_plugin(skill_id):
    path = os.path.join(ELEMENT_DIR, FILES[skill_id])
    with open(path, encoding="utf-8-sig") as stream:
        return load_plugin(json.load(stream), path)


# ---------------------------------------------------------------- 合成单位与战斗

def unit(team, fid, slot, element="27", hp=1000000, vigour=0, resist=0, plugin=None):
    """一只受控的合成单位；plugin=(技能号, 施放者 uid) 时挂上对应的元素技插件。"""
    made = make_unit(team, fid, slot, hp=hp, start_vigour=vigour)
    made["element"] = element
    # 抵抗之力默认 0：元素技「可消耗 N 点令该效果无效」默认付不起，效果照常生效
    made["panel"]["抵抗之力"] = resist
    if plugin is not None:
        skill_id, caster_uid = plugin
        made["plugins"].append({"id": "元素技:%d" % skill_id,
                                "params": {"caster": caster_uid}})
    return made


def start(units, plugins):
    """开战（Engine.begin）；返回引擎。"""
    engine = Engine(make_input(units), plugins)
    engine.halt_on_end = False
    engine.begin()
    return engine


def enemy_row(engine, row):
    """敌阵某一横排（slot % 3 == row）的 (uid, 气势) 列表，按格子排序。"""
    return [(uid, engine.units[uid].vigour) for uid in sorted(engine.units)
            if engine.units[uid].team == 1 and engine.units[uid].slot % 3 == row]


# ---------------------------------------------------------------- 原文锚（七项）

@pytest.mark.parametrize("skill_id", sorted(FILES))
def test_m3_official_text_anchor(lingchu, skill_id):
    """七项各自的官方原文逐字锚：技能 desc 含效果句，插件 source.text 与 desc 逐字一致。"""
    desc = official_skill_text(lingchu, skill_id)
    for phrase in TEXT_ANCHORS[skill_id]:
        assert phrase in desc, (skill_id, phrase, desc)
    plugin = element_plugin(skill_id)
    assert plugin["source"]["text"] == desc, plugin["source"]["text"]
    # 交付口径：实现落地不等于机制已验证
    assert plugin["status"] == "待验证", plugin["status"]


def test_m3_entry_text_anchors(lingchu):
    """三项词条原文逐字锚：幻月绽星 / 元皇之力 / 意驭虚形 + [元素活化] 的原文级更正。"""
    assert "前3个大回合，全阵每个大回合可触发2次" in official_entry_text(lingchu, "幻月绽星")
    assert "（自身生命值低于生命值上限的50%时移除）" in official_entry_text(lingchu, "元皇之力")
    assert "200万点灵盾值" in official_entry_text(lingchu, "元皇之力")
    assert "（x=本次攻击倍率）" in official_entry_text(lingchu, "意驭虚形")
    assert "令敌阵降低6点通灵之魂" in official_entry_text(lingchu, "意驭虚形")
    assert "（每个大回合仅触发1次）" in official_entry_text(lingchu, "意驭虚形")
    # M3 · X3 更正：[元素活化] 是原文级（有官方 desc），不是「无词条说明 / 推定」
    assert official_entry_text(lingchu, "元素活化") == "伤害提升10%，受伤减少10%"


# ---------------------------------------------------------------- 507688 卡拉

def test_m3_507688_drain_hits_qualifying_row_not_caster_row(plugins):
    """G1a：达标排 = x1（slot 1/4/7 神幻），施放者在 x0 ⇒ 打敌阵 x1 首位，x0 不动。

    官方原文：「若己阵一横排使用的神幻精灵数量大于等于3位，则令敌阵同横排首位精灵降低气势100点」。
    修复前这里取的是施放者横排（x0）：1:910 = 50 / 1:911 = 150。
    """
    units = [unit(0, 900, 0, "28", plugin=(507688, "0:900")),
             unit(0, 920, 1, "28"), unit(0, 921, 4, "28"), unit(0, 922, 7, "28"),
             unit(1, 910, 0, vigour=100), unit(1, 911, 1, vigour=100), unit(1, 912, 2, vigour=100)]
    engine = start(units, plugins)
    assert enemy_row(engine, 0) == [("1:910", 150)]
    assert enemy_row(engine, 1) == [("1:911", 50)]
    assert enemy_row(engine, 2) == [("1:912", 150)]


def test_m3_507688_drain_still_works_when_rows_coincide(plugins):
    """边界（防回归）：达标排 = 施放者排（slot 0/3/6 同属 x0）时照旧打 x0 首位。"""
    units = [unit(0, 900, 0, "28", plugin=(507688, "0:900")),
             unit(0, 920, 3, "28"), unit(0, 921, 6, "28"),
             unit(1, 910, 0, vigour=100), unit(1, 911, 1, vigour=100)]
    engine = start(units, plugins)
    assert enemy_row(engine, 0) == [("1:910", 50)]
    assert enemy_row(engine, 1) == [("1:911", 150)]


def test_m3_507688_multi_row_prefers_caster_row_else_lowest(plugins):
    """边界【推定·待验证】：两排同时达标时原文没写取哪一排。

    当前口径：优先含施放者（持有者）的达标排；施放者不在任何达标排时取 x 索引最小的达标排。
    """
    # 达标排 x1 + x2，施放者在 x2 ⇒ 取 x2
    units = [unit(0, 900, 2, "28", plugin=(507688, "0:900")),
             unit(0, 920, 1, "28"), unit(0, 921, 4, "28"), unit(0, 922, 7, "28"),
             unit(0, 923, 5, "28"), unit(0, 924, 8, "28"),
             unit(1, 910, 0, vigour=100), unit(1, 911, 1, vigour=100), unit(1, 912, 2, vigour=100)]
    engine = start(units, plugins)
    assert enemy_row(engine, 1) == [("1:911", 150)]
    assert enemy_row(engine, 2) == [("1:912", 50)]

    # 达标排 x1 + x2，施放者在 x0（不在达标排）⇒ 取 x 索引最小的 x1
    units = [unit(0, 900, 0, "28", plugin=(507688, "0:900")),
             unit(0, 920, 1, "28"), unit(0, 921, 4, "28"), unit(0, 922, 7, "28"),
             unit(0, 923, 2, "28"), unit(0, 924, 5, "28"), unit(0, 925, 8, "28"),
             unit(1, 910, 0, vigour=100), unit(1, 911, 1, vigour=100), unit(1, 912, 2, vigour=100)]
    engine = start(units, plugins)
    assert enemy_row(engine, 1) == [("1:911", 50)]
    assert enemy_row(engine, 2) == [("1:912", 150)]


def test_m3_507688_resist_power_165_cancels_164_does_not(plugins):
    """结算边界：目标付得起 165 点[抵抗之力] ⇒ 本次不减气势；164 点不够 ⇒ 照减 100。"""
    # 目标是达标排（x1）首位 = 1:911，所以抵抗之力放在它身上
    units = [unit(0, 900, 0, "28", plugin=(507688, "0:900")),
             unit(0, 920, 1, "28"), unit(0, 921, 4, "28"), unit(0, 922, 7, "28"),
             unit(1, 910, 0, vigour=100), unit(1, 911, 1, vigour=100, resist=165)]
    engine = start(units, plugins)
    assert enemy_row(engine, 1) == [("1:911", 150)]

    units = [unit(0, 900, 0, "28", plugin=(507688, "0:900")),
             unit(0, 920, 1, "28"), unit(0, 921, 4, "28"), unit(0, 922, 7, "28"),
             unit(1, 910, 0, vigour=100), unit(1, 911, 1, vigour=100, resist=164)]
    engine = start(units, plugins)
    assert enemy_row(engine, 1) == [("1:911", 50)]


# ---------------------------------------------------------------- 507549 路西法

def test_m3_507549_bonus_lands_on_qualifying_row(plugins):
    """G1b：达标排 = x2（slot 2/5 神火），施放者在 x0 ⇒ [受伤提升] 落在敌阵 x2 首位。"""
    units = [unit(0, 900, 0, "23", plugin=(507549, "0:900")),
             unit(0, 920, 2, "23"), unit(0, 921, 5, "23"),
             unit(1, 910, 0), unit(1, 911, 1), unit(1, 912, 2)]
    engine = start(units, plugins)
    assert engine.statuses.names("1:910") == []
    assert "受伤提升" in engine.statuses.names("1:912")


def test_m3_507549_same_row_and_resist_176_threshold(plugins):
    """边界：达标排 = 施放者排（x0）照旧；176 点抵抗之力抵消、175 点不抵消。"""
    units = [unit(0, 900, 0, "23", plugin=(507549, "0:900")),
             unit(0, 920, 3, "23"), unit(0, 921, 6, "23"),
             unit(1, 910, 0), unit(1, 911, 1)]
    engine = start(units, plugins)
    assert "受伤提升" in engine.statuses.names("1:910")
    assert engine.statuses.names("1:911") == []

    units = [unit(0, 900, 0, "23", plugin=(507549, "0:900")),
             unit(0, 920, 2, "23"), unit(0, 921, 5, "23"),
             unit(1, 910, 0), unit(1, 911, 1), unit(1, 912, 2, resist=176)]
    engine = start(units, plugins)
    assert engine.statuses.names("1:912") == []

    units = [unit(0, 900, 0, "23", plugin=(507549, "0:900")),
             unit(0, 920, 2, "23"), unit(0, 921, 5, "23"),
             unit(1, 910, 0), unit(1, 911, 1), unit(1, 912, 2, resist=175)]
    engine = start(units, plugins)
    assert "受伤提升" in engine.statuses.names("1:912")


# ---------------------------------------------------------------- 507692 诺雅

def _nuoya_units(granter_slot=0):
    return [unit(0, 900, granter_slot, "28", plugin=(507692, "0:900")),
            unit(0, 920, 1, "28"), unit(0, 921, 3, "28"), unit(0, 922, 4, "28"),
            unit(0, 923, 7, "28"), unit(1, 910, 0)]


def test_m3_507692_revive_triggers_carry_allow_dead_owner():
    """结构锁：两条复生触发器都带 allow_dead_owner（引擎在持有者阵亡后只放行这些触发器）。"""
    plugin = element_plugin(507692)
    revives = [trigger for trigger in plugin["triggers"]
               if trigger["when"] == "出手结算后"]
    assert len(revives) == 2, plugin["triggers"]
    for trigger in revives:
        assert trigger.get("allow_dead_owner") is True, trigger


def test_m3_507692_revives_after_granter_death(plugins):
    """G2（核心）：授予者 7692 阵亡后，另一位 [幻月绽星] 持有者出手仍把死亡神幻拉起来。

    官方原文：「出手后，若己阵有死亡的神幻精灵，则令1位死亡的神幻精灵恢复自身50%基础生命值上限的生命值
    （前3个大回合，全阵每个大回合可触发2次）」——全阵级效果，不随授予者阵亡失效。
    修复前（插件缺 allow_dead_owner）这里 0:922 保持死亡。
    """
    engine = start(_nuoya_units(), plugins)
    # 开战：4 只神幻各得 [元素活化] 与 [幻月绽星]
    for uid in ("0:900", "0:920", "0:921", "0:922", "0:923"):
        assert "幻月绽星" in engine.statuses.names(uid), uid
    engine.destroy("1:910", "0:922", 10 ** 9, "测试：击杀 slot7")
    engine.destroy("1:910", "0:900", 10 ** 9, "测试：击杀授予者")
    assert engine.units["0:922"].alive is False

    engine.fire("出手结算后", actor=engine.units["0:920"])
    revived = engine.units["0:922"]
    assert revived.alive is True
    assert revived.hp == 500000            # floor(0.5 × 面板生命 1000000)
    # 授予者自己也是神幻，第二条触发器把它一并拉起（两次 = 每大回合额度 2）
    assert engine.units["0:900"].alive is True
    assert engine.units["0:900"].hp == 500000


def test_m3_507692_revive_quota_two_per_round(plugins):
    """边界：全阵每个大回合最多 2 次复生——3 位死亡时一次出手只拉起 2 位，同回合再出手不再复生。"""
    units = _nuoya_units() + [unit(0, 924, 5, "28")]
    engine = start(units, plugins)
    for uid in ("0:900", "0:921", "0:922"):
        engine.destroy("1:910", uid, 10 ** 9, "测试")
    engine.fire("出手结算后", actor=engine.units["0:920"])
    alive = [uid for uid in ("0:900", "0:921", "0:922") if engine.units[uid].alive]
    assert len(alive) == 2, alive
    assert engine.units["0:922"].alive is False        # 第 3 位被额度挡住
    engine.fire("出手结算后", actor=engine.units["0:920"])
    assert engine.units["0:922"].alive is False        # 同回合额度已用尽


def test_m3_507692_revive_only_first_three_rounds(plugins):
    """边界：「前3个大回合」之外不再复生（第 4 个大回合复生 = False，第 3 个 = True）。"""
    engine = start(_nuoya_units(), plugins)
    engine.destroy("1:910", "0:922", 10 ** 9, "测试")
    engine.round = 4
    engine.fire("出手结算后", actor=engine.units["0:920"])
    assert engine.units["0:922"].alive is False
    engine.round = 3
    engine.fire("出手结算后", actor=engine.units["0:920"])
    assert engine.units["0:922"].alive is True
    assert engine.units["0:922"].hp == 500000


# ---------------------------------------------------------------- 507395 白起

def test_m3_507395_shield_is_quarter_of_caster(plugins):
    """核心（2026-11-30 竞技场 bi_44723024834 实证）：己阵每只神光按**施放者**面板生命的 25% 得灵盾，并各得 [元素活化]。"""
    units = [unit(0, 900, 0, "25", plugin=(507395, "0:900")),
             unit(0, 920, 1, "25", hp=800000), unit(0, 921, 3, "25", hp=400000),
             unit(1, 910, 0)]
    engine = start(units, plugins)
    assert engine.units["0:900"].shield == 250000
    assert engine.units["0:920"].shield == 250000
    assert engine.units["0:921"].shield == 250000
    for uid in ("0:900", "0:920", "0:921"):
        assert "元素活化" in engine.statuses.names(uid), uid


def test_m3_507395_other_elements_get_nothing(plugins):
    """边界：非神光单位既没有灵盾也没有 [元素活化]。"""
    units = [unit(0, 900, 0, "25", plugin=(507395, "0:900")),
             unit(0, 920, 1, "28", hp=800000),
             unit(1, 910, 0)]
    engine = start(units, plugins)
    assert engine.units["0:920"].shield == 0
    assert engine.statuses.names("0:920") == []


# ---------------------------------------------------------------- 507516 乾坤

def test_m3_507516_immune_once_and_activation(plugins):
    """核心：神灵单位得 [元素活化] 与 [免疫]，且 [免疫] 的实际时长为「持续 1 次受击」。"""
    units = [unit(0, 900, 0, "26", plugin=(507516, "0:900")),
             unit(0, 920, 1, "26"),
             unit(1, 910, 0)]
    engine = start(units, plugins)
    for uid in ("0:900", "0:920"):
        names = engine.statuses.names(uid)
        assert "元素活化" in names and "免疫" in names, (uid, names)
        immune = engine.statuses.get(uid, "免疫")
        assert immune.duration == {"unit": "受击", "left": 1}, immune.duration


def test_m3_507516_other_elements_get_nothing(plugins):
    """边界：非神灵单位什么都拿不到。"""
    units = [unit(0, 900, 0, "26", plugin=(507516, "0:900")),
             unit(0, 920, 1, "28"),
             unit(1, 910, 0)]
    engine = start(units, plugins)
    assert engine.statuses.names("0:920") == []
    assert engine.statuses.get("0:920", "免疫") is None


# ---------------------------------------------------------------- 507096 奈非利塔

def _nafei_units():
    holder = unit(0, 920, 1, "28", plugin=(507096, "0:900"))
    return [unit(0, 900, 0, "28"), holder, unit(0, 921, 4, "28"), unit(1, 910, 0)]


def test_m3_507096_void_power_counts_multiplier_percent(plugins):
    """核心触发：攻击后目标生命没有减少 ⇒ [虚形之力] += 倍率 × 100（1000% ⇒ +1000）。"""
    engine = start(_nafei_units(), plugins)
    assert "意驭虚形" in engine.statuses.names("0:920")
    engine.fire("攻击后", actor=engine.units["0:920"], target=engine.units["1:910"],
                event_hit={"multiplier": 10.0}, event_hp_loss=0)
    assert engine.counter("0:920", "虚形之力") == 1000


def test_m3_507096_spend_600_drains_soul_and_grants_extra_action(plugins):
    """结算：消耗 600 点 ⇒ 敌阵 −6 通灵之魂 + 己阵下 1 位存活精灵得 1 次[回气储备]与 1 次[连携]。"""
    engine = start(_nafei_units(), plugins)
    engine.resources[1]["通灵之魂"] = {"value": 10, "max": None}
    engine.fire("攻击后", actor=engine.units["0:920"], target=engine.units["1:910"],
                event_hit={"multiplier": 10.0}, event_hp_loss=0)
    engine.fire("出手结算后", actor=engine.units["0:920"])
    assert engine.counter("0:920", "虚形之力") == 400          # 1000 − 600
    assert engine.resources[1]["通灵之魂"]["value"] == 4       # 10 − 6
    assert engine.statuses.get("0:921", "回气储备").charges == 1
    assert "待发连携" in engine.statuses.names("0:921")


def test_m3_507096_spend_needs_600_points(plugins):
    """边界：不足 600 点不消耗、也不发状态（599 点 ⇒ 一切不变）。"""
    engine = start(_nafei_units(), plugins)
    engine.resources[1]["通灵之魂"] = {"value": 10, "max": None}
    engine.add_counter("0:920", "虚形之力", 599, "测试")
    engine.fire("出手结算后", actor=engine.units["0:920"])
    assert engine.counter("0:920", "虚形之力") == 599
    assert engine.resources[1]["通灵之魂"]["value"] == 10
    assert engine.statuses.get("0:921", "回气储备") is None


# ---------------------------------------------------------------- 506861 元皇

def _yuanhuang_units():
    return [unit(0, 900, 0, "28"),                            # 施放者（灵初元皇）
            unit(0, 920, 1, "28", plugin=(506861, "0:900")),   # 赋能目标
            unit(1, 910, 0)]


def test_m3_506861_needs_four_targets(plugins):
    """核心：出手目标数 ≥ 4 才触发；3 目标什么都没有，4 目标两份 200 万灵盾 + [集中·全体]。"""
    engine = start(_yuanhuang_units(), plugins)
    assert "元皇之力" in engine.statuses.names("0:920")
    engine.current_target_count = 3
    engine.fire("出手结算后", actor=engine.units["0:920"])
    assert engine.units["0:920"].shield == 0
    assert engine.units["0:900"].shield == 0
    assert engine.statuses.names("0:900") == []

    engine.current_target_count = 4
    engine.fire("出手结算后", actor=engine.units["0:920"])
    assert engine.units["0:920"].shield == 2000000
    assert engine.units["0:900"].shield == 2000000
    focus = engine.statuses.get("0:900", "集中·全体")
    assert focus is not None
    assert focus.params == {"until_hp_below_rate": 0.5}


def test_m3_506861_only_once_per_battle(plugins):
    """边界：整场仅 1 次（再来一次 4 目标出手不再加盾 / 不再挂状态）。"""
    engine = start(_yuanhuang_units(), plugins)
    engine.current_target_count = 4
    engine.fire("出手结算后", actor=engine.units["0:920"])
    assert engine.units["0:920"].shield == 2000000
    before = (engine.units["0:920"].shield, engine.units["0:900"].shield)
    engine.fire("出手结算后", actor=engine.units["0:920"])
    assert (engine.units["0:920"].shield, engine.units["0:900"].shield) == before
