# -*- coding: utf-8 -*-
"""F20 十五个 + F21 七个英雄技插件（2026-11-20 新版原文）的插件级校验。

只读 output/lingchu.json 的官方原文与 plugins/hero/*.json，不跑引擎：

* hero.text 必须与新版原文的「技能效果」段逐字一致（旧版文字一律不接受）；
* id / 文件名 / hero.requires / 触发器结构与关键数值按 2026-11-23 规格 §2.20/§2.21 锁定。

引擎行为由 tests/e2e_lingchu 的 f20/f21 用例负责，本文件只保证插件本身没有退化。
"""
import json
import os
import re

import pytest

from aoqi_sim import heroes
from aoqi_sim.plugins import load_plugin

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGIN_DIR = os.path.join(ROOT, "plugins", "hero")
ENTRY_DIR = os.path.join(ROOT, "plugins", "entries")
LINGCHU_PATH = os.path.join(ROOT, "output", "lingchu.json")

# 技能号 -> 插件文件名（新增/改名时两处一起改）
FILES = {
    306853: "306853-神誓征伐.json",
    307502: "307502-怒锋龙刃.json",
    307683: "307683-天翼星烬斩.json",
    306916: "306916-狂沙敕令.json",
    306553: "306553-裂空炎狱.json",
    306558: "306558-御风斩浪.json",
    306718: "306718-终暗魂祭.json",
    306909: "306909-血月君临.json",
    307006: "307006-法则重构.json",
    307056: "307056-镜月浮光.json",
    307090: "307090-破晓禁域.json",
    307131: "307131-灼魂焚妄.json",
    307148: "307148-狮魂震岳.json",
    307217: "307217-森庭圣息.json",
    307602: "307602-赤曜燎原.json",
    306840: "306840-永续·时渊回环.json",
    306996: "306996-流光一刹.json",
    307225: "307225-群星归寂.json",
    307342: "307342-命书封世诸道同寂.json",
    307616: "307616-碧穹王誓.json",
    307686: "307686-苍龙宿命之歌.json",
    307690: "307690-七曜同辉.json",
}

# 每个英雄技的开战条件（与 §2.20/§2.21 的官方原文对应）
REQUIRES = {
    306853: {"element_count_gte": {"elements": ["25", "27"], "n": 4}},
    307502: {"element_count_gte": {"elements": ["25", "27"], "n": 5}},
    307683: {"element_count_gte": {"elements": ["28", "27"], "n": 4}},
    306916: {"element_count_gte": {"elements": ["24", "27"], "n": 4}},
    306553: {"job_count_gte": {"jobs": {"神平衡": 5}}},
    306558: {"job_count_gte": {"jobs": {"神平衡": 4}}},
    306718: {"job_sum_gte": {"jobs": {"神攻": 1, "神盾": 1}, "n": 4}},
    306909: {"element_count_gte": {"elements": ["24", "27"], "n": 5}},
    307006: {"element_count_gte": {"elements": ["26", "27"], "n": 5}},
    307056: {"sex_count_gte": {"sex": "女", "n": 5}},
    307090: {"sex_count_gte": {"sex": "女", "n": 4}},
    307131: {"element_count_gte": {"elements": ["23", "27"], "n": 4}},
    307148: {"element_count_gte": {"elements": ["23", "27"], "n": 5}},
    307217: {"job_count_gte": {"jobs": {"神速": 4}}},
    307602: {"element_count_gte": {"elements": ["23", "27"], "n": 4}},
    306840: {"job_count_gte": {"jobs": {"神攻": 3}}, "base_job_kinds_gte": 3},
    306996: {"element_count_gte": {"elements": ["26", "27"], "n": 4}},
    307225: {"job_count_gte": {"jobs": {"神速": 5}}},
    307342: {"element_count_gte": {"elements": ["27"], "n": 3}, "element_kinds_any_gte": 3},
    307616: {"element_count_gte": {"elements": ["21", "22", "23", "27"], "n": 4},
             "element_kinds_any_gte": 3},
    307686: {"element_count_gte": {"elements": ["28", "27"], "n": 5}},
    307690: {"element_count_gte": {"elements": ["28", "25", "23", "27"], "n": 4},
             "element_kinds_any_gte": 3},
}


@pytest.fixture(scope="module")
def lingchu():
    with open(LINGCHU_PATH, encoding="utf-8") as stream:
        return json.load(stream)


def official_effect_text(catalog, skill_id):
    """output/lingchu.json 里该英雄技「技能效果：」之后的正文（去标签，与 aoqi_sim.heroes 同口径）。"""
    for spirit in catalog.get("spirits") or ():
        for skill in spirit.get("skills") or ():
            if str(skill.get("skill_id")) == str(skill_id):
                desc = skill.get("desc") or ""
                if "技能效果：" not in desc:
                    raise AssertionError("技能 %s 没有技能效果段" % skill_id)
                # 快照把官方 <br> 存成 \n；技能表逐字口径（aoqi_sim.heroes.hero_effect_text）不含换行
                return re.sub(r"<[^>]*>", "", desc.split("技能效果：", 1)[1]).replace("\n", "").strip()
    raise AssertionError("output/lingchu.json 里没有技能 %s" % skill_id)


def plugin_of(skill_id):
    path = os.path.join(PLUGIN_DIR, FILES[skill_id])
    assert os.path.isfile(path), path
    with open(path, encoding="utf-8-sig") as stream:
        plugin = load_plugin(json.load(stream), path)
    heroes.check_hero_section(plugin["hero"], path + ".hero")
    return plugin


def triggers_of(plugin, when):
    return [trigger for trigger in plugin["triggers"] if trigger["when"] == when]


def effects_of(trigger, name):
    return [effect for effect in trigger["do"] if effect.get("effect") == name]


def only_effect(trigger, name):
    found = effects_of(trigger, name)
    assert len(found) == 1, (name, trigger["do"])
    return found[0]


def status_names(trigger):
    return [effect.get("name") for effect in trigger["do"] if effect.get("effect") == "加状态"]


# ---------------------------------------------------------------- 通用：文件与原文

@pytest.mark.parametrize("skill_id", sorted(FILES))
def test_plugin_file_id_and_official_text(lingchu, skill_id):
    plugin = plugin_of(skill_id)
    assert plugin["id"] == "英雄技:%d" % skill_id, plugin["id"]
    assert plugin["status"] in ("文档确认", "实战验证", "待验证"), plugin["status"]
    assert plugin["source"].get("kind") == "英雄技", plugin["source"]
    assert str(plugin["source"].get("skill_id")) == str(skill_id), plugin["source"]
    # 新版原文逐字一致（含标点；<br>/<font> 按官方口径去掉）
    assert plugin["hero"]["skill_id"] == skill_id, plugin["hero"]
    assert plugin["hero"]["text"] == official_effect_text(lingchu, skill_id), \
        plugin["hero"]["text"]


@pytest.mark.parametrize("skill_id", sorted(FILES))
def test_plugin_file_name_carries_skill_id(skill_id):
    assert FILES[skill_id].startswith("%d-" % skill_id)


@pytest.mark.parametrize("skill_id", sorted(FILES))
def test_plugin_requires_match_official_condition(skill_id):
    plugin = plugin_of(skill_id)
    assert plugin["hero"]["requires"] == REQUIRES[skill_id], plugin["hero"]["requires"]


def test_all_twenty_two_hero_plugins_registered():
    # 注册表里 6 个既有英雄技 + 本批 22 个 = 28（新增时此断言会提醒同步测试）
    assert set(FILES) <= set(heroes.HERO_PLUGINS), sorted(set(FILES) - set(heroes.HERO_PLUGINS))


# ---------------------------------------------------------------- F20

def test_306853_three_stacks_of_blessing():
    plugin = plugin_of(306853)
    [grant] = triggers_of(plugin, "开战")
    assert grant["target"] == "己阵全体"
    status = only_effect(grant, "加状态")
    assert status["name"] == "圣魔护佑" and status["stacks"] == 3 and status["max_stacks"] == 3


def test_307502_first_three_rounds_grant_zhihuo():
    plugin = plugin_of(307502)
    [grant] = triggers_of(plugin, "大回合开始")
    assert grant["if"] == {"round.lte": 3}
    assert grant["target"] == "自身"
    status = only_effect(grant, "加状态")
    assert status["name"] == "执御次元" and status["max_stacks"] == 1


def test_307683_heal_grants_crit_damage_once_per_unit():
    plugin = plugin_of(307683)
    [grant] = triggers_of(plugin, "回血后")
    assert grant["if"] == {"target.side": "己阵"}
    assert grant["target"] == "己阵全体"
    status = only_effect(grant, "加状态")
    assert status["name"] == "暴伤提升" and status["params"] == {"value": 0.4}
    assert status["duration"] == {"unit": "大回合", "left": 1}
    assert grant["limit"] == {"per_battle": 1, "per_target": True}


def test_306916_first_column_gets_wild_sand():
    plugin = plugin_of(306916)
    [grant] = triggers_of(plugin, "开战")
    assert grant["target"] == "己阵第1纵列所有精灵"
    status = only_effect(grant, "加状态")
    assert status["name"] == "狂沙敕令"
    assert status["duration"] == {"unit": "大回合", "left": 1}


def test_306553_front_three_balance_get_rift_flame():
    plugin = plugin_of(306553)
    [grant] = triggers_of(plugin, "大回合开始")
    assert grant["target"] == "己阵站位最前的3位存活神平衡精灵"
    assert only_effect(grant, "加状态")["name"] == "裂空炎狱"


def test_306558_three_urgent_aid():
    plugin = plugin_of(306558)
    [grant] = triggers_of(plugin, "开战")
    status = only_effect(grant, "加状态")
    assert status["name"] == "紧急驰援" and status["stacks"] == 3


def test_306718_five_stacks_of_final_dark():
    plugin = plugin_of(306718)
    [grant] = triggers_of(plugin, "开战")
    status = only_effect(grant, "加状态")
    assert status["name"] == "终暗之力" and status["stacks"] == 5


def test_306909_two_blood_moons_first_three_rounds():
    plugin = plugin_of(306909)
    [grant] = triggers_of(plugin, "大回合开始")
    assert grant["if"] == {"round.lte": 3}
    status = only_effect(grant, "加状态")
    assert status["name"] == "血月君临" and status["stacks"] == 2


def test_307006_first_psychic_gets_block_power_twice_per_round():
    plugin = plugin_of(307006)
    [grant] = triggers_of(plugin, "回血后")
    assert grant["target"] == "己阵首位神通灵师"
    counter = only_effect(grant, "改计数")
    assert counter["name"] == "格挡之力" and counter["value"] == 400
    assert grant["limit"] == {"per_round": 2}


def test_307056_frontmost_female_per_row_gets_echo():
    plugin = plugin_of(307056)
    grants = [trigger for trigger in plugin["triggers"]
              if "浮光回响" in status_names(trigger)]
    assert len(grants) == 1, grants
    grant = grants[0]
    assert grant["when"] == "大回合开始" and grant["if"] == {"round.lte": 3}
    assert grant["target"] == "己阵各横排站位最前的女性精灵"
    # 超杀分支：给诺雅[连携]；死亡分支：回 100 万（filter alive 区分），都移除行动者的[浮光回响]
    ultimates = [trigger for trigger in plugin["triggers"]
                 if trigger["if"].get("skill.kind") == "ultimate"]
    assert len(ultimates) == 2, plugin["triggers"]
    alive = next(trigger for trigger in ultimates if trigger["filter"] == {"alive": True})
    dead = next(trigger for trigger in ultimates if trigger["filter"] == {"alive": False})
    assert alive["target"] == "己阵首位灵初王者诺雅"
    assert only_effect(alive, "额外出手")["kind"] == "连携"
    assert dead.get("allow_dead_owner") is True
    assert only_effect(dead, "回血")["value"] == 1000000
    assert only_effect(dead, "回血").get("revive") is True


def test_307090_causal_heart_five_turns():
    plugin = plugin_of(307090)
    [grant] = triggers_of(plugin, "开战")
    status = only_effect(grant, "加状态")
    assert status["name"] == "因果魔心"
    assert status["duration"] == {"unit": "完整回合", "left": 5}


def test_307131_first_five_team_turns_destroy_no_action_enemies():
    plugin = plugin_of(307131)
    [destroy] = triggers_of(plugin, "完整回合结束后")
    assert destroy["if"] == {"event.side": "己阵", "event.team_turns_lte": 5}
    assert destroy["target"] == "敌阵全体"
    assert destroy["filter"] == {"no_action_status": True}
    damage = only_effect(destroy, "毁灭伤害")
    assert damage["rate"] == 1.0 and damage["of"] == "双攻"
    assert damage.get("split_total") is True


def test_307148_three_no_action_gain_settles_once_per_round():
    plugin = plugin_of(307148)
    counter = [trigger for trigger in plugin["triggers"]
               if effects_of(trigger, "改计数")]
    assert len(counter) == 2, plugin["triggers"]     # 累计 与 达标清零
    settle = next(trigger for trigger in plugin["triggers"]
                  if trigger["when"] == "获得无法行动"
                  and trigger["if"].get("owner.counter_gte"))
    assert settle["if"]["target.side"] == "敌阵"
    assert settle["if"]["owner.counter_gte"] == {"name": "敌方无法行动次数", "value": 3}
    assert settle["limit"] == {"per_round": 1}
    names = status_names(settle)
    assert names == ["集中·横向", "受伤降低"], names
    heal = only_effect(settle, "回血")
    assert heal["base_hp_rate"] == 1.0 and heal["base"] == "owner"


def test_307217_top_two_power_get_holy_seed():
    plugin = plugin_of(307217)
    [grant] = triggers_of(plugin, "开战")
    assert grant["target"] == "己阵极限战斗力最高的2位精灵"
    status = only_effect(grant, "加状态")
    assert status["name"] == "圣庭之种" and status["charges"] == 1
    assert status["gain_counter"] == "获得·圣庭之种"


def test_307602_four_ultimates_grant_solar_flame_once():
    plugin = plugin_of(307602)
    counting = [trigger for trigger in plugin["triggers"]
                if effects_of(trigger, "改计数")]
    assert len(counting) == 1 and counting[0]["if"]["skill.kind"] == "ultimate"
    # 原文「己阵累计4位**不同精灵**释放超杀」（2026-11-24 M4-5 G3）：计数按行动者去重，
    # 同一只连放 4 次不算（行为锁见 test_m4m5_hero.py）。
    assert only_effect(counting[0], "改计数")["unique_actor"] is True
    assert only_effect(counting[0], "改计数")["name"] == "己阵超杀次数"
    grant = next(trigger for trigger in plugin["triggers"] if effects_of(trigger, "加状态"))
    assert grant["if"]["owner.counter_gte"] == {"name": "己阵超杀次数", "value": 4}
    assert grant["limit"] == {"per_battle": 1}
    status = only_effect(grant, "加状态")
    assert status["name"] == "赤曜烈阳"
    assert status["duration"] == {"unit": "完整回合", "left": 4}


# ---------------------------------------------------------------- F21

def test_306840_time_abyss_three_charges_each_round():
    plugin = plugin_of(306840)
    [grant] = triggers_of(plugin, "大回合开始")
    assert grant["target"] == "己阵神攻"
    status = only_effect(grant, "加状态")
    assert status["name"] == "时渊之力" and status["charges"] == 3
    # 原文「持续3次出手，**全阵共享触发次数**」（2026-11-24 M4-5 G2）：3 次额度是阵营级共享池，
    # 不是每位持有者各 3 层。shared_unit=出手 表示池只由「消耗状态」积木扣，受击类时机不扣。
    assert status["shared"] == 3, status
    assert status["shared_unit"] == "出手", status


def test_306996_immune_accumulator_two_per_round():
    plugin = plugin_of(306996)
    accumulate = [trigger for trigger in plugin["triggers"]
                  if effects_of(trigger, "改计数")
                  and "value_from_hit" in effects_of(trigger, "改计数")[0]]
    assert len(accumulate) == 1, plugin["triggers"]
    # 原文「每合计令600%攻击伤害**触发免疫**」（2026-11-24 M4-5 G4）：累计只发生在被[免疫]吃掉之后；
    # 旧写法挂在「受击后」，未被免疫的 600% 命中也会累计（行为锁见 test_m4m5_hero.py）。
    assert accumulate[0]["when"] == "免疫触发后", accumulate[0]
    counter = only_effect(accumulate[0], "改计数")
    assert counter["value_from_hit"] == "multiplier_pct"
    grant = next(trigger for trigger in plugin["triggers"] if effects_of(trigger, "加状态"))
    assert grant["if"]["owner.counter_gte"] == {"name": "累计受击倍率(免疫)", "value": 600}
    assert grant["limit"] == {"per_round": 2}
    immunity = only_effect(grant, "加状态")
    assert immunity["name"] == "免疫" and immunity["charges"] == 1
    nested = only_effect(grant, "对选择器执行")
    assert nested["selector"] == "己阵优先神攻极限战斗力最高1位"
    war = only_effect({"do": nested["effects"]}, "加状态")
    assert war["name"] == "战意激增" and war["params"] == {"value": 2.0}


def test_307225_star_dodge_two_branches_first_three_rounds():
    plugin = plugin_of(307225)
    dodge = [trigger for trigger in plugin["triggers"]
             if "群星闪避" in status_names(trigger)]
    assert len(dodge) == 2, plugin["triggers"]
    opening = next(trigger for trigger in dodge if trigger["when"] == "大回合开始")
    assert opening["if"] == {"round.lte": 3} and opening["target"] == "己阵神速"
    assert opening["limit"] == {"per_round": 1}
    link = next(trigger for trigger in dodge if trigger["when"] == "获得状态后")
    assert link["if"]["event.status"] == "待发连携"
    assert link["if"]["target.base_job_in"] == ["神速"]
    assert link["if"]["owner.counter_gte"] == {"name": "神速连携次数", "value": 3}
    assert link["limit"] == {"per_round": 1}


def test_307342_marks_only_and_restrained_accumulator():
    plugin = plugin_of(307342)
    opening = triggers_of(plugin, "开战")
    assert len(opening) == 2, plugin["triggers"]
    marks = next(trigger for trigger in opening if trigger["filter"] == {"element": "27"})
    other = next(trigger for trigger in opening if trigger["filter"] == {"element_not": "27"})
    assert only_effect(marks, "加状态")["name"] == "同寂印记"
    calm = only_effect(other, "加状态")
    assert calm["name"] == "诸道同寂"
    assert calm["duration"] == {"unit": "大回合", "left": 3}
    [accumulate] = [trigger for trigger in plugin["triggers"] if trigger["when"] == "攻击后"]
    assert accumulate["if"] == {"actor.side": "己阵", "target.restrained": True}
    counter = only_effect(accumulate, "累计克制触发")
    assert counter["threshold"] == 4.0 and counter["max_triggers"] == 1
    assert counter["per_round"] is True
    shield = only_effect({"do": counter["effects"]}, "对选择器执行")
    assert shield["selector"] == "拥有[同寂印记]的所有精灵"
    gain = only_effect({"do": shield["effects"]}, "加灵盾")
    assert gain["base_hp_rate"] == 0.72 and gain["base"] == "owner"
    # 官方「合计获得」按既有先例在接收者间平分
    assert gain.get("split_total") is True


def test_307616_incoming_two_thousand_once_per_round():
    plugin = plugin_of(307616)
    accumulate = [trigger for trigger in plugin["triggers"]
                  if effects_of(trigger, "改计数") and trigger["when"] == "受击后"]
    assert len(accumulate) == 1
    assert only_effect(accumulate[0], "改计数")["value_from_hit"] == "multiplier_pct"
    grant = next(trigger for trigger in plugin["triggers"]
                 if trigger["when"] == "受击后" and effects_of(trigger, "加状态"))
    assert grant["if"]["owner.counter_gte"] == {"name": "大回合内累计受到倍率", "value": 2000}
    assert grant["limit"] == {"per_round": 1}
    status = only_effect(grant, "加状态")
    assert status["name"] == "伤害提升" and status["params"] == {"value": 0.6}
    assert status["duration"] == {"unit": "完整回合", "left": 6}


def test_307686_heal_three_mirror_lock_or_soul_drain():
    plugin = plugin_of(307686)
    settle = [trigger for trigger in plugin["triggers"]
              if trigger["if"].get("owner.counter_gte") == {"name": "恢复生命次数", "value": 3}]
    assert len(settle) == 2, plugin["triggers"]
    lock = next(trigger for trigger in settle if trigger["if"]["enemy.same_slot_alive"] is True)
    drain = next(trigger for trigger in settle if trigger["if"]["enemy.same_slot_alive"] is False)
    for trigger in settle:
        assert trigger["limit"] == {"per_round": 2}
    status = only_effect(lock, "加状态")
    assert status["name"] == "灵力枷锁"
    assert status["cost"] == {"kind": "抵抗之力", "value": 264}
    assert only_effect(drain, "改阵营资源")["value"] == -4


def test_307690_gem_sword_six_per_round():
    plugin = plugin_of(307690)
    [grant] = triggers_of(plugin, "回血后")
    assert grant["target"] == "自身同横排双攻最大值最高1位"
    assert only_effect(grant, "加状态")["name"] == "果宝七星剑"
    assert grant["limit"] == {"per_round": 6}


# ---------------------------------------------------------------- 本批词条登记

ENTRY_NAMES = ("圣魔护佑", "紧急驰援", "裂空炎狱", "终暗之力", "血月君临", "狂沙敕令",
               "浮光回响", "因果魔心", "赤曜烈阳", "执御次元", "时渊之力", "同寂印记",
               "诸道同寂", "果宝七星剑", "溅射伤害")


@pytest.mark.parametrize("name", ENTRY_NAMES)
def test_entry_plugin_registered(name):
    path = os.path.join(ENTRY_DIR, name + ".json")
    assert os.path.isfile(path), path
    with open(path, encoding="utf-8-sig") as stream:
        plugin = load_plugin(json.load(stream), path)
    assert plugin["id"] == "词条:" + name
    assert plugin.get("activate_on_gain") is True


def test_entry_shengmo_shield_three_million():
    path = os.path.join(ENTRY_DIR, "圣魔护佑.json")
    with open(path, encoding="utf-8-sig") as stream:
        plugin = load_plugin(json.load(stream), path)
    [trigger] = plugin["triggers"]
    assert trigger["when"] == "出手前"
    assert trigger["if"] == {"actor.is_owner": True, "owner.status": "圣魔护佑",
                             "event.target_count_gte": 4}
    assert only_effect(trigger, "加灵盾")["value"] == 3000000


def test_entry_jinji_aid_uses_le_30_percent_and_40_percent_base():
    path = os.path.join(ENTRY_DIR, "紧急驰援.json")
    with open(path, encoding="utf-8-sig") as stream:
        plugin = load_plugin(json.load(stream), path)
    [trigger] = plugin["triggers"]
    assert trigger["when"] == "攻击前" and trigger["filter"] == {"hp_rate_lte": 0.3}
    assert only_effect(trigger, "加灵盾")["base_hp_rate"] == 0.4
    assert trigger["limit"] == {"per_battle": 1}


def test_entry_rift_flame_200pct_when_row_alive():
    """[裂空炎狱] 原文「（若自身同横排所有精灵都存活，则强化至200%）」→ 两支互斥、各带一次减层。

    2026-11-24 M4-5 G1：旧实现只有 rate 1.0 一支（note 自述【未建模】）；行为锁（同排全存活 →
    2,100,000、同排队友阵亡 → 1,050,000）见 tests/sim/test_m4m5_hero.py。
    """
    path = os.path.join(ENTRY_DIR, "裂空炎狱.json")
    with open(path, encoding="utf-8-sig") as stream:
        raw = json.load(stream)
    plugin = load_plugin(raw, path)
    trigger_ids = [trigger["if"]["owner.same_row_all_alive"] for trigger in plugin["triggers"]]
    assert trigger_ids == [False, True], plugin["triggers"]
    for trigger in plugin["triggers"]:
        assert trigger["when"] == "出手结算后"
        assert trigger["if"]["actor.is_owner"] is True
        assert trigger["if"]["owner.status"] == "裂空炎狱"
    plain, boosted = plugin["triggers"]
    assert only_effect(plain, "毁灭伤害")["rate"] == 1.0
    assert only_effect(plain, "毁灭伤害")["of"] == "双攻"
    assert only_effect(boosted, "毁灭伤害")["rate"] == 2.0
    assert only_effect(boosted, "毁灭伤害")["of"] == "双攻"
    for trigger in plugin["triggers"]:
        assert only_effect(trigger, "减层")["name"] == "裂空炎狱"
    # 旧 note 里的【未建模】必须已经撤掉（避免文档与实现打架）
    assert "【未建模】" not in raw.get("note", "")


def test_entry_time_abyss_consumes_one_charge_and_drains():
    path = os.path.join(ENTRY_DIR, "时渊之力.json")
    with open(path, encoding="utf-8-sig") as stream:
        plugin = load_plugin(json.load(stream), path)
    [remove] = [trigger for trigger in plugin["triggers"] if trigger["when"] == "攻击前"]
    assert only_effect(remove, "移除格挡之力")["value"] == 150
    drains = [trigger for trigger in plugin["triggers"] if trigger["when"] == "出手结算后"]
    assert sorted(trigger["if"]["event.effective_target_count_gte"] for trigger in drains) == [1, 2, 3, 4]
    for trigger in drains:
        assert only_effect(trigger, "消耗状态")["name"] == "时渊之力"
        assert trigger["limit"] == {"per_action": 1, "group": "时渊降魂"}


def test_entry_gem_sword_splits_low_and_high_multiplier_branches():
    """[果宝七星剑] 20261127 新版双分支：<800% 攻击前加战意，>=800% 攻击后溅射当前生命最高 1 位。

    官方原文（20261127）：① 攻击前，若本次攻击伤害倍率小于 800%，则获得[战意激增·200%]；
    ② 攻击后，若本次攻击伤害倍率大于等于 800%，则令敌阵生命值最高的 1 位精灵受到[溅射伤害·50%]。
    两个分支都消耗 1 层[果宝七星剑]——减层必须在触发器外层 do（target 自身），放进
    「对选择器执行.effects」就会把层数减到被溅射的敌方精灵身上。
    """
    path = os.path.join(ENTRY_DIR, "果宝七星剑.json")
    with open(path, encoding="utf-8-sig") as stream:
        plugin = load_plugin(json.load(stream), path)
    assert plugin["status"] == "实战验证" and plugin["activate_on_gain"] is True
    low, high = plugin["triggers"]
    # 分支 1（< 800%）：攻击前获得[战意激增·200%]，本次攻击当击生效
    assert low["when"] == "攻击前" and low["target"] == "自身"
    assert low["if"] == {"actor.is_owner": True, "owner.status": "果宝七星剑",
                         "event.multiplier_lt": 8.0}
    willpower = only_effect(low, "加状态")
    assert willpower["name"] == "战意激增" and willpower["params"] == {"value": 2.0}
    assert only_effect(low, "减层")["name"] == "果宝七星剑"
    # 分支 2（>= 800%）：攻击后对敌阵**当前生命值最高**1 位结算[溅射伤害·50%]
    assert high["when"] == "攻击后" and high["target"] == "自身"
    assert high["if"] == {"actor.is_owner": True, "owner.status": "果宝七星剑",
                          "event.multiplier_gte": 8.0}
    nested = only_effect(high, "对选择器执行")
    assert nested["selector"] == "敌阵生命值最高1位精灵"
    status = only_effect({"do": nested["effects"]}, "加状态")
    assert status["name"] == "溅射伤害" and status["params"] == {"rate": 0.5}
    damage = only_effect({"do": nested["effects"]}, "毁灭伤害")
    assert damage["value_of_hit"] is True
    assert damage["rate_of_hit"] == 0.5 and damage["min_rate_of_hit"] == 5000
    assert only_effect(high, "减层")["name"] == "果宝七星剑"
    # 减层绝不能落在敌方目标那一层
    assert all(effect["effect"] != "减层" for effect in nested["effects"])
