
# -*- coding: utf-8 -*-
"""20261120 批次 · 精灵专属机制 A（t5）：F10–F17 插件与 §4 七只部分建模精灵的落点锁。

只做「插件层」可独立验证的断言：文件存在 / 原文逐字 / 结构可加载 / 关键词条与积木名字已注册。
行为级验收在 tests/e2e_lingchu（不可改）里，本文件不重复造引擎行为。
"""
import json
from pathlib import Path

import pytest

from aoqi_sim import plugins as plugin_module
from aoqi_sim.effects import IMPLEMENTED, NEEDS_TARGET
from aoqi_sim.plugins import CONDITIONS, SELECTORS, TIMINGS, load_dir, load_plugin

REPO_ROOT = Path(__file__).resolve().parents[2]
ENTRIES = load_dir(str(REPO_ROOT / "plugins" / "entries"))
SPIRITS = load_dir(str(REPO_ROOT / "plugins" / "spirits"))

LINGCHU = json.loads((REPO_ROOT / "output" / "lingchu.json").read_text(encoding="utf-8"))
CATALOG = {item["race_id"]: item for item in LINGCHU["spirits"]}


def _clause(race, field, text):
    """断言某只精灵某技能位（norSkillNo/ultSkillNo/legendSkillNo）的原文里含指定子句。"""
    item = CATALOG[race]
    for skill in item["skills"]:
        if skill["field"] == field:
            assert text in skill["desc"], (race, field, text, skill["desc"])
            return True
    pytest.fail("图鉴 %s 缺少技能位 %s" % (race, field))


def _entry(name):
    assert "词条:" + name in ENTRIES, name
    return ENTRIES["词条:" + name]


def _spirit(plugin_id):
    assert plugin_id in SPIRITS, plugin_id
    return SPIRITS[plugin_id]


# ---------------------------------------------------------------- 词条（§3.7 T1–T15）

# T1–T8 归 spirits-a；T9/T10（元素活化/幻月绽星）归 element、T11–T15 归 hero（captain 2026-11-23 澄清），
# 本文件只锁自己负责的词条，避免与其它成员的版本语义打架。
NEW_ENTRIES = ("正义天平", "竞技专精", "女仆助力·潘多拉", "星辉予愿", "糖衣恶咒",
               "王者之刃", "爆浆魔能", "断业标记")


@pytest.mark.parametrize("name", NEW_ENTRIES)
def test_new_entry_exists_and_loads(name):
    entry = _entry(name)
    assert entry["name"] == name
    load_plugin(dict(entry))                     # 结构可再校验一遍
    assert entry["triggers"]


@pytest.mark.parametrize("name", ("正义天平", "女仆助力·潘多拉", "星辉予愿", "糖衣恶咒",
                                  "王者之刃", "爆浆魔能"))
def test_receivable_entries_bind_on_gain(name):
    """跨单位发放的词条必须 activate_on_gain（否则别的单位拿到状态后没有插件）。"""
    assert _entry(name).get("activate_on_gain") is True, name


def test_justice_scale_branches_cover_three_tiers():
    entry = _entry("正义天平")
    conditions = [trigger["if"] for trigger in entry["triggers"]]
    assert any(row.get("enemy.dead_count_lte") == 0 for row in conditions)
    assert any(row.get("enemy.dead_count_gt") == 0 and row.get("enemy.dead_count_lte") == 2
               for row in conditions)
    assert any(row.get("enemy.dead_count_gt") == 2 for row in conditions)
    # 0 位档额外降 4 魂
    zero = next(trigger for trigger in entry["triggers"]
                if trigger["if"].get("enemy.dead_count_lte") == 0)
    assert any(effect.get("effect") == "改阵营资源" and effect.get("value") == -4
               for effect in zero["do"])


# ---------------------------------------------------------------- 精灵插件（F10–F17）

SPIRIT_PLUGINS = (
    "精灵:7210:幻奏迷心", "精灵:7257:龙威断业", "精灵:6521:强化出手",
    "精灵:7618:女仆助力", "精灵:7684:正义天平", "精灵:7688:糖衣恶咒",
    "精灵:7692:星辉予愿", "精灵:7666:王者之刃", "精灵:7686:命律咏叹",
    "精灵:7698:爆浆魔能", "精灵:7700:双曜神临",
)


@pytest.mark.parametrize("plugin_id", SPIRIT_PLUGINS)
def test_spirit_plugin_loads(plugin_id):
    plugin = _spirit(plugin_id)
    assert plugin["register"], plugin_id
    for trigger in plugin["triggers"]:
        assert trigger["when"] in TIMINGS, (plugin_id, trigger["when"])


def test_xiang_song_registers_two_stacks_20261120():
    _clause(7210, "legendSkillNo", "获得2次[幻奏迷心]")
    plugin = _spirit("精灵:7210:幻奏迷心")
    assert plugin["register"][0]["text"] == "进入战斗时，令敌阵同横排所有精灵获得2次[幻奏迷心]"
    effect = plugin["triggers"][0]["do"][0]
    assert effect["effect"] == "加状态" and effect["name"] == "幻奏迷心" and effect["stacks"] == 2


def test_xiuer_uses_three_turn_timer():
    _clause(7257, "ultSkillNo", "获得[龙威断业]（持续3个己阵完整回合）")
    plugin = _spirit("精灵:7257:龙威断业")
    effect = plugin["triggers"][0]["do"][0]
    assert effect["name"] == "龙威断业·计时"
    assert effect["params"]["独立计时的完整回合数"] == 3
    assert "词条:龙威断业" in plugin["requires"]


def test_6521_new_thresholds_and_old_eight_point_removed():
    _clause(6521, "legendSkillNo", "消耗6点及以上")
    _clause(6521, "legendSkillNo", "消耗12点及以上")
    plugin = _spirit("精灵:6521:强化出手")
    text = plugin["source"]["text"] + plugin["register"][0]["text"]
    assert "消耗6点及以上" in text and "战意激增·450%" in text
    assert "消耗8点及以上" not in text and "450%攻击伤害" not in text
    trigger = plugin["triggers"][0]
    assert trigger["if"]["event.psychic_consumed_gte"] == 6
    reinforcement = trigger["do"][0]
    assert reinforcement["effect"] == "下一次出手强化"
    assert reinforcement["pre"]["name"] == "战意激增"
    assert reinforcement["pre"]["params"]["value"] == 4.5


def test_c_f11c_gain_applied_once_and_mutually_exclusive_with_tier1():
    """C-F11c 归因锁（2026-12-02 真机定标后重写）：6 点档的[战意激增·450%]只强化**一击**。

    官方原文（output/lingchu.json 926521）：通灵时「消耗6点及以上：自身下1次出手获得强化：
    攻击生命值最高的目标前，获得[战意激增·450%]」；官方词条[战意激增]：「下1次攻击时，
    提升ARG攻击伤害倍率」——「1 次攻击」不是「每段」。
    · B = 通灵形态普攻 106522 的每段基础倍率 = split_total / 段数 = 4.5 / 3 = 1.5；
    · G = 本次获得的[战意激增]参数 = 4.5，只加在**第一段**；
    · 于是 3 段时 6.0 / 1.5 / 1.5，2 段时 6.75 / 2.25，单段时 9.0 —— 总倍率恒为 4.5+4.5=9.0。
    真机证据（逐段伤害严格正比于倍率，因为 aoqi_sim/damage.py 的减法模型伤害 = 倍率 × K）：
    · bi_44723076993 #28 护盾 2500600 / 625150 / 625150 = 4:1:1；#74 生命 4422522 / 1105630 / 1105630 = 4:1:1；
    · bi_44723024834 #19 956439 / 318813 = 3:1（#21 同一目标同一击 318813，即第二段的 2.25 倍率那一击）；
      #27 5923314 / 1974438、#70 2762666 / (912091+8797)、#119 2762666 / 920888、#142 5390612 / 1796870 全为 3:1。
    旧口径「每段都 +4.5」在 3 段时是 6.0×3=18.0（真机的 2 倍），2 段时 13.5（真机的 1.5 倍），已被上列样本证伪。
    """
    plugin = _spirit("精灵:6521:强化出手")
    reinforcement = plugin["triggers"][0]["do"][0]
    skill, pre = reinforcement["skill"], reinforcement["pre"]
    base = skill["split_total"] / skill["count"]
    gain = pre["params"]["value"]
    assert (base, gain) == (1.5, 4.5)
    assert base + gain == 6.0            # 首段 = B + G
    assert abs((base + gain) + base * 2 - 9.0) < 1e-9   # 3 段合计 = 6.0 + 1.5 + 1.5 = 9.0
    assert pre["charges"] == 1           # 一次性：出手后消耗

def test_pandora_and_ares_maid_assist():
    _clause(7618, "legendSkillNo", "[女仆助力·潘多拉]")
    plugin = _spirit("精灵:7618:女仆助力")
    texts = [row["text"] for row in plugin["register"]]
    assert any("令双方获得[女仆助力·潘多拉]" in text for text in texts)
    targets = [trigger["target"] for trigger in plugin["triggers"]]
    assert "自身与己阵灵初王者阿瑞斯" in targets
    assert plugin["triggers"][0]["if"]["team.race_in"] == [7616]


def test_justice_pvp_branches():
    plugin = _spirit("精灵:7684:正义天平")
    assert plugin["triggers"][1]["if"]["scene.pvp"] is True
    assert plugin["triggers"][1]["do"][0]["name"] == "正义天平"
    assert plugin["triggers"][1]["do"][0]["stacks"] == 3
    assert plugin["triggers"][0]["target"] == "己阵神幻精灵"
    assert plugin["triggers"][0]["do"][0]["value"] == 400


def test_kala_curse_and_non_restraint():
    _clause(7688, "legendSkillNo", "受到非属性克制的攻击后，降低敌阵1点通灵之魂")
    plugin = _spirit("精灵:7688:糖衣恶咒")
    assert any(trigger["if"].get("event.restraint_not_gt") == 1.0
               for trigger in plugin["triggers"])
    ult = plugin["triggers"][1]["do"]
    assert any(effect.get("effect") == "加状态" and effect.get("name") == "糖衣恶咒"
               and effect.get("stacks") == 2 for effect in ult)


def test_nuoya_star_wish_and_link_selector():
    plugin = _spirit("精灵:7692:星辉予愿")
    pre = plugin["triggers"][0]["do"]
    assert any(effect.get("name") == "防暴率降低" and effect["duration"] == {"unit": "受击", "left": 4}
               for effect in pre)
    assert any(effect.get("name") == "星辉予愿" for effect in pre)
    link = plugin["triggers"][1]
    assert link["target"] == "自身同横排其他1位神幻或神无极"
    assert any(effect.get("kind") == "连携" for effect in link["do"])


def test_dragon_king_clone_and_blade():
    plugin = _spirit("精灵:7666:王者之刃")
    opening = plugin["triggers"][0]["do"]
    clone = next(effect for effect in opening if effect["effect"] == "按空位数创建伴生")
    assert clone["kind"] == "克隆" and clone["n"] == 2 and clone["source"] == "自身"
    assert any(effect.get("effect") == "对选择器执行" and effect["selector"] == "己阵克隆体"
               for effect in opening)
    # 治疗 200% 分支：owner.vigour_gte 200
    assert any(trigger["if"].get("owner.vigour_gte") == 200 for trigger in plugin["triggers"])


def test_fantian_fallback_counter():
    plugin = _spirit("精灵:7686:命律咏叹")
    opening_trigger = plugin["triggers"][2]
    assert opening_trigger["if"] == {"owner.no_status": "梵天分身已建"}
    opening = next(effect for effect in opening_trigger["do"]
                   if effect["effect"] == "按空位数创建伴生")
    assert opening["n"] == 1
    assert opening["fallback"][0]["name"] == "梵天无位"
    fallback = plugin["triggers"][3]
    assert fallback["if"]["round.lte"] == 3
    assert fallback["if"]["owner.counter_gte"]["name"] == "梵天无位"


def test_tianwang_paomagic_stacks_duration():
    plugin = _spirit("精灵:7698:爆浆魔能")
    ult = plugin["triggers"][0]["do"]
    status = next(effect for effect in ult if effect.get("name") == "爆浆魔能")
    assert status["duration"] == {"unit": "完整回合", "left": 3}
    assert status["stack_duration"] is True
    assert plugin["triggers"][0]["limit"]["per_battle"] == 3
    entry = _entry("爆浆魔能")
    sacrifice = entry["triggers"][0]["do"]
    assert sacrifice[0]["effect"] == "献祭至多比例生命" and sacrifice[0]["max_rate"] == 0.5
    assert sacrifice[1]["effect"] == "加灵盾" and sacrifice[1]["value_from_sacrifice"] == 3


def test_xiunuo_column_switch_and_gate_limit():
    """20261127 新版：第 1 纵列拿[无视格挡]+[全伤提升·5000]，其余纵列拿[广域打击·1]；天命改无条件 3 次。

    旧版是 [0, 3, 6]（错位坐标）与「30% 概率、击杀强化至 100%、每大回合成功 2 次」，均已作废；
    这里把两处纵列坐标、追加的[全伤提升·5000]与无概率的天命上限一起锁住。
    """
    plugin = _spirit("精灵:7700:双曜神临")
    first = plugin["triggers"][0]
    assert first["if"]["owner.slot_in"] == [0, 1, 2]
    assert first["do"][0]["name"] == "无视格挡"
    assert first["do"][0]["duration"] == {"unit": "出手", "left": 1}
    full = first["do"][1]
    assert full["name"] == "全伤提升" and full["params"] == {"value": 5000}
    assert full["duration"] == {"unit": "大回合", "left": 1}
    second = plugin["triggers"][1]
    assert second["if"]["owner.slot_not_in"] == [0, 1, 2]
    assert second["do"][0]["name"] == "广域打击"
    gate = plugin["triggers"][2]
    assert gate["limit"] == {"per_round": 3}
    assert gate["do"][0]["effect"] == "加状态"
    assert gate["do"][0]["name"] == "光影轮回之门"
    # 旧版的「30% 概率 / 击杀强化至 100% / 成功 2 次」写法彻底移除
    assert all(effect["effect"] != "概率执行"
               for trigger in plugin["triggers"] for effect in trigger["do"])



# ------------------------------------------------ F12 女仆助力·潘多拉（t13 口径锁）

def test_maid_assist_heal_base_is_ares_panel():
    """t13：治疗基数是[灵初王者阿瑞斯]（词条持有者）的面板基础生命，不是潘多拉的。

    官方词条：「灵初潘多拉出手后，令灵初王者阿瑞斯恢复其基础生命值上限100%的生命值（仅触发1次）」。
    实现：回血积木 base="owner"（词条绑定在 7616 上，owner 即阿瑞斯）、base_hp_rate=1.0、整场上限 1 次。
    实测：把 7616 面板改成 50M（潘多拉 10M）时回血 50M；e2e 场景 7616 面板/上限 10M、起始 hp 2M，
    治疗 10M 被封顶 ⇒ 实际 +8M（不是实现取错基数）。
    """
    entry = _entry("女仆助力·潘多拉")
    heal = next(effect for trigger in entry["triggers"] for effect in trigger["do"]
                if effect.get("effect") == "回血")
    assert heal["base"] == "owner"          # owner = 词条持有者（7616 阿瑞斯）
    assert heal["base_hp_rate"] == 1.0
    trigger = next(trigger for trigger in entry["triggers"]
                   if any(e.get("effect") == "回血" for e in trigger["do"]))
    assert trigger["when"] == "出手后" and trigger.get("limit") == {"per_battle": 1}
    raw = json.loads((REPO_ROOT / "plugins" / "entries" / "女仆助力·潘多拉.json")
                     .read_text(encoding="utf-8"))
    assert "阿瑞斯" in raw["note"] and "基数" in raw["note"]


def test_maid_assist_lethal_branch_requires_owner_alive():
    """t13：只有「受到伤害后若存活」才给[连携储备]；被一击打死（无复生）不给。

    实现：受击后触发器带 owner.alive=true、目标为「状态给予者」（潘多拉）、上限 3 层。
    引擎口径：_apply_damage 里[死亡复生]「不出队、不触发击杀与首次死亡」⇒ 复生后仍算存活，
    因此**致死但被复生**的那一击按原文照常给 1 次（实测 1 杀=复生+1、2 杀=复生+2、第 3 杀真死不增加）；
    把 7616 的[死亡复生]移除后一击致死，实测储备保持 0（「被击杀不给」分支正确）。
    e2e `test_f12_t2_lethal_hit_no_reserve` 以「一次击杀就死」为前提，与官方 927616 的 2 次[死亡复生·100%] 冲突（C-F12b）。
    """
    entry = _entry("女仆助力·潘多拉")
    reserve = next(trigger for trigger in entry["triggers"]
                   if any(e.get("name") == "连携储备" for e in trigger["do"]))
    assert reserve["when"] == "受击后"
    assert reserve["if"]["target.is_owner"] is True
    assert reserve["if"]["owner.alive"] is True
    assert reserve["target"] == "状态给予者"
    granted = next(e for e in reserve["do"] if e.get("name") == "连携储备")
    assert granted["max_stacks"] == 3 and granted["charges"] == 1

# ---------------------------------------------------------------- 积木名字仍已注册

def test_new_block_names_registered():
    for name in ("按消耗分档", "下一次出手强化", "按空位数创建伴生", "献祭至多比例生命"):
        assert name in IMPLEMENTED
        assert name in NEEDS_TARGET
    assert "value_from_sacrifice?" in IMPLEMENTED["加灵盾"]
    for name in ("自身与己阵灵初王者阿瑞斯", "己阵神幻精灵", "自身同横排其他1位神幻或神无极",
                 "己阵生命值最低1位灵初龙脉梵天", "己阵下1位存活灵初王者龙"):
        assert name in SELECTORS
    for name in ("event.restraint_not_gt", "owner.vigour_gte"):
        assert name in CONDITIONS
    for name in ("己阵精灵死亡后", "攻击后"):
        assert name in TIMINGS
