# -*- coding: utf-8 -*-
"""专用状态第 2 批 C2 验收：20 只用「规格附录的真实原文」整段装配，并检查需要的状态/词条/精灵插件
确实挂上或会在运行时发放（对应规格「硬性规则」第 3 条）。

`c2_real_texts.REAL_TEXTS` 与规格附录逐字一致（含换行）。装配走真实入口的取文方式：
普攻/超杀 `skills.parse_skill`、天命整段 `assemble.assemble_unit`。
"""
import pytest

from aoqi_sim.assemble import ENGINE_ENTRIES
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.status import Status
from tests.sim.c2_real_texts import RACES, REAL_TEXTS, attach_real, real_unit
from tests.sim.simbuild import make_input, make_unit

ENTRY_PLUGINS = load_dir("plugins/entries")
ALL_PLUGINS = load_dir("plugins")


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), plugins or dict(ALL_PLUGINS), handlers={},
                    scene_handlers={})
    engine.halt_on_end = False
    return engine


def _ids(unit):
    return [item if isinstance(item, str) else item.get("id") for item in unit["plugins"]]


@pytest.mark.parametrize("race", RACES)
def test_real_text_assembles_without_unmodeled_clause_or_entry(race):
    """附录原文整段装配后，未建模子句与未建模词条都必须为空。"""
    unit = real_unit(race)
    out = attach_real(unit, race, ENTRY_PLUGINS)
    assert out["clauses"] == []
    assert out["entries"] == []


@pytest.mark.parametrize("race", RACES)
def test_real_text_plugins_are_valid(race):
    """该精灵挂上的内联译文与精灵插件都能通过插件校验。"""
    unit = real_unit(race)
    attach_real(unit, race, ENTRY_PLUGINS)
    inline = [item for item in unit["plugins"] if isinstance(item, dict) and "plugin" in item]
    assert inline, "该精灵至少应有一个可翻译的内联子句"
    for item in inline:
        load_plugin(item["plugin"])
    assert REAL_TEXTS[race]["legend"]


def test_engine_entries_only_holds_engine_managed_entries():
    """本批状态不能靠 ENGINE_ENTRIES 隐藏：它仍只放引擎统一处理的词条。"""
    assert ENGINE_ENTRIES == frozenset(("龙尊觉醒",))
    for name in ("莲座祝福", "神风聚灵", "女仆助力·茜茜", "命运审判", "幻奏迷心", "最速之矛",
                 "奇迹天穹", "圣火助力", "奥秘灵力", "冥翼诅咒", "天虹幻渊", "爱侣",
                 "杀神戮魂", "凛冬灵力", "惊霆雷涌", "暴击乏力"):
        assert name not in ENGINE_ENTRIES


# ---- 7136 末炎：[莲座祝福]的共享次数池与超杀延迟毁灭伤害 ----

def test_real_moyan_shares_lotus_blessing_pool_and_delays_destruction():
    unit = real_unit(7136)
    out = attach_real(unit, 7136, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:莲座祝福" in _ids(unit)
    contract = make_unit(0, 101, 3, hp=2000)
    contract["relation"] = {"kind": "契约", "owner": "0:7136"}
    engine = _engine([unit, contract, make_unit(1, 9, 0)])
    engine.begin()
    owner_status = engine.statuses.get("0:7136", "莲座祝福")
    contract_status = engine.statuses.get("0:101", "莲座祝福")
    assert owner_status is not None and contract_status is not None
    assert owner_status.charges == 2 and contract_status.charges == 2
    assert owner_status.shared_key == contract_status.shared_key     # 「共享触发次数」：同一个次数池
    # 契约单位阵亡后，己阵完整回合结束时按 30% 面板生命复活；触发后全池只剩 1 次
    engine.units["0:101"].hp = 0
    engine.units["0:101"].alive = False
    engine.units["0:101"].died_once = True
    engine.end_turn(0)
    assert engine.units["0:101"].alive and engine.units["0:101"].hp == 600
    assert engine.statuses.get("0:101", "莲座祝福").charges == 1


def test_real_moyan_ultimate_marks_next_received_attack():
    unit = real_unit(7136)
    attach_real(unit, 7136, ENTRY_PLUGINS)
    foe = make_unit(1, 9, 0, hp=1000000)
    engine = _engine([unit, foe])
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7136"], target=engine.units["1:9"])
    assert engine.statuses.has("0:7136", "莲座业火·待发")
    # 自身受到攻击后：攻击者（本次受击的行动者）受到自身 400% 双攻最大值的毁灭伤害
    engine.fire("受击后", actor=engine.units["1:9"], target=engine.units["0:7136"],
                event_damage=1, event_hit={})
    assert not engine.statuses.has("0:7136", "莲座业火·待发")        # 标记用完即移除
    assert engine.units["1:9"].hp < 1000000


# ---- 7155 泽非尔：[神风聚灵]与超杀灵盾 ----

def test_real_zefei_er_ultimate_shield_needs_half_hp():
    unit = real_unit(7155)
    out = attach_real(unit, 7155, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7155"], target=engine.units["1:9"])
    statuses = [status.name for status in engine.statuses.all("0:7155")]
    assert "受伤降低" in statuses and engine.units["0:7155"].shield > 0
    # 生命比例低于 50% 时两项都不发（天命自带的[受伤降低·40%]仍在）
    other = real_unit(7155)
    attach_real(other, 7155, ENTRY_PLUGINS)
    engine2 = _engine([other, make_unit(1, 9, 0)])
    engine2.begin()
    engine2.units["0:7155"].hp = 100
    engine2.current_kind = "ultimate"
    engine2.fire("出手结算后", actor=engine2.units["0:7155"], target=engine2.units["1:9"])
    assert [status.params["value"] for status in engine2.statuses.get_all("0:7155", "受伤降低")] == [0.4]
    assert engine2.units["0:7155"].shield == 0


def test_real_zefei_er_gains_wind_spirit_points_in_first_rounds():
    unit = real_unit(7155)
    unit["element"] = "21"
    out = attach_real(unit, 7155, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    foe = make_unit(1, 9, 3)
    foe["element"] = "24"
    mates = []
    for index, element in enumerate(("22", "23"), 1):
        mate = make_unit(0, 100 + index, index * 3)
        mate["element"] = element
        mates.append(mate)
    engine = _engine([unit] + mates + [foe])
    engine.begin()
    engine.begin_round(1)
    assert engine.counter("0:7155", "神风聚灵") == 2              # 所在横排双方合计 4 种属性
    engine.begin_round(4)
    assert engine.counter("0:7155", "神风聚灵") == 2              # 只在前 3 个大回合发放
    # 己阵精灵受到攻击后消耗 1 点，令敌阵随机 1 位获得[灵力枷锁]
    engine.units["1:9"].panel["抵抗之力"] = 0
    engine.fire("受击后", actor=engine.units["1:9"], target=engine.units["0:7155"],
                event_damage=1, event_hit={})
    assert engine.counter("0:7155", "神风聚灵") == 1
    assert engine.statuses.has("1:9", "灵力枷锁")

# ---- 7156 茜茜：[女仆助力·茜茜]需要己阵有王者龙炎 ----

def test_real_qianqian_needs_the_king_and_gives_both_sides_a_copy():
    unit = real_unit(7156)
    out = attach_real(unit, 7156, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:女仆助力·茜茜" in _ids(unit)
    assert unit["skills"]["ultimate"]["count"] == 3                  # 「攻击1纵列精灵」每位各 150%
    assert unit["skills"]["ultimate"]["multiplier"] == 1.5
    king = make_unit(0, 7148, 1, race_id=7148, base_race_id=7148)
    ally = make_unit(0, 102, 2)
    engine = _engine([unit, king, ally, make_unit(1, 9, 0)])
    engine.begin()
    assert engine.statuses.has("0:7156", "女仆助力·茜茜")
    assert engine.statuses.has("0:7148", "女仆助力·茜茜")             # 王者那份只是标记
    assert not engine.statuses.has("0:102", "女仆助力·茜茜")
    alone = _engine([real_unit(7156), make_unit(1, 9, 0)])
    alone.begin()
    assert not alone.statuses.has("0:7156", "女仆助力·茜茜")


def test_real_qianqian_maid_assist_triggers():
    unit = real_unit(7156)
    attach_real(unit, 7156, ENTRY_PLUGINS)
    king = make_unit(0, 7148, 3, race_id=7148, base_race_id=7148)
    engine = _engine([unit, king, make_unit(1, 9, 0)])
    engine.begin()
    for _ in range(3):
        engine.fire("受击后", actor=engine.units["1:9"], target=engine.units["0:7148"],
                    event_damage=1, event_hit={})
    assert engine.statuses.has("0:7156", "待发连携")
    assert engine.statuses.has("0:7156", "回气储备")


# ---- 7185 梵天：[命运审判]与[暴击乏力] ----

def test_real_fantian_judgement_punishes_no_action_targets():
    unit = real_unit(7185)
    out = attach_real(unit, 7185, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:命运审判" in _ids(unit)
    unit["panel"]["超物攻"] = 1000                                     # 双攻最大值 1000 → 每次毁灭伤害 1500
    foe = make_unit(1, 9, 0, hp=1000000, pa=7000)
    engine = _engine([unit, foe])
    engine.begin()
    assert engine.statuses.has("1:9", "命运审判")                    # 与自身站位相同的精灵
    assert engine.statuses.has("1:9", "灵力枷锁")
    # 开战时挂上[灵力枷锁]算第 1 次获得无法行动：恰好 1 次 150% 双攻最大值的毁灭伤害（来源是梵天，不是被挂的敌人）
    assert engine.units["1:9"].hp == 1000000 - 1500
    assert [b[2] for b in engine.bindings if b[0]["id"] == "词条:命运审判"] == ["0:7185"]
    engine.add_status("1:9", Status("灵力枷锁", "测试", tags=("灵初", "负面")), "测试")
    assert engine.units["1:9"].hp == 1000000 - 3000
    assert engine.statuses.has("1:9", "命运审判")                     # 才 2 次
    engine.add_status("1:9", Status("灵力枷锁", "测试", tags=("灵初", "负面")), "测试")
    assert engine.units["1:9"].hp == 1000000 - 4500                  # 第 3 次伤害
    assert not engine.statuses.has("1:9", "命运审判")                 # 累计 3 次后解除


def test_real_fantian_ultimate_grants_immunity_and_crit_weakness():
    unit = real_unit(7185)
    out = attach_real(unit, 7185, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:暴击乏力" in _ids(unit)
    foes = [make_unit(1, 9, 0, hp=1000000), make_unit(1, 10, 3, hp=1000000)]
    engine = _engine([unit] + foes)
    engine.begin()
    engine.current_kind = "ultimate"
    engine.current_targets = ["1:9"]
    engine.fire("出手结算后", actor=engine.units["0:7185"], target=engine.units["1:9"])
    immunity = engine.statuses.get("0:7185", "免疫")
    assert immunity is not None and immunity.charges == 3
    # 目标所在横排站位最后的精灵拿到[暴击乏力]，其词条在出手前把暴击率压低
    assert engine.statuses.has("1:10", "暴击乏力")
    engine.fire("攻击前", actor=engine.units["1:10"], target=engine.units["0:7185"])
    assert engine.units["1:10"].mod("暴击率") <= -1.0


# ---- 7210 香颂：[幻奏迷心] ----

def test_real_xiangsong_grants_lost_mind_to_enemy_row_edges():
    unit = real_unit(7210)
    out = attach_real(unit, 7210, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:幻奏迷心" in _ids(unit)
    row0 = make_unit(1, 9, 0, hp=1000000)
    row0_far = make_unit(1, 10, 6, hp=1000000)
    middle = make_unit(1, 11, 3, hp=1000000)
    other_row = make_unit(1, 12, 1, hp=1000000)
    engine = _engine([unit, row0, row0_far, middle, other_row])
    engine.begin()
    # 20261120 新版：敌阵同横排（slot % 3 相同）的**所有**精灵各获得 2 层[幻奏迷心]
    for uid in ("1:9", "1:10", "1:11"):
        status = engine.statuses.get(uid, "幻奏迷心")
        assert status is not None and status.stacks == 2, (uid, status)
    assert not engine.statuses.has("1:12", "幻奏迷心")


def test_real_xiangsong_ultimate_grants_lost_mind():
    unit = real_unit(7210)
    attach_real(unit, 7210, ENTRY_PLUGINS)
    foe = make_unit(1, 9, 0, hp=1000000)
    engine = _engine([unit, foe])
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7210"], target=engine.units["1:9"])
    assert engine.statuses.has("1:9", "幻奏迷心")


def test_real_lost_mind_random_effect_runs():
    unit = make_unit(0, 1, 0)
    engine = _engine([unit, make_unit(1, 9, 0)], seed=3)
    engine.begin()
    engine.add_status("0:1", Status("幻奏迷心", "测试", tags=("灵初", "负面")), "测试")
    names = [status.name for status in engine.statuses.all("0:1")]
    assert any(name in ("幻奏迷心·魂", "幻奏迷心·咒") for name in names) or engine.units["0:1"].shield > 0 \
        or engine.units["0:1"].hp < engine.units["0:1"].max_hp


# ---- 7213 璨金龙尊：[最速之矛] ----

def test_real_longzun_fastest_spear_counts_pending_enemies():
    unit = real_unit(7213)
    out = attach_real(unit, 7213, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:最速之矛" in _ids(unit)
    foe_a = make_unit(1, 9, 0)
    foe_b = make_unit(1, 10, 3)
    foe_a["panel"]["抵抗之力"] = 0
    foe_b["panel"]["抵抗之力"] = 0
    engine = _engine([unit, foe_a, foe_b])
    engine.begin()
    engine.begin_round(1)
    engine.current_targets = ["1:9"]
    engine.fire("出手前", actor=engine.units["0:7213"], target=engine.units["1:9"])
    status = engine.statuses.get("1:9", "受伤提升")
    # 同横排 2 位未出手：2 份同源[受伤提升·20%]叠加（status_mods 按 值×层数 汇总 = 40%）
    assert status is not None and status.params["value"] == pytest.approx(0.2) and status.stacks == 2
    assert status.duration is None                                               # 永久


def test_real_longzun_contract_links_in_first_rounds():
    unit = real_unit(7213)
    attach_real(unit, 7213, ENTRY_PLUGINS)
    contract = make_unit(0, 101, 1)
    contract["relation"] = {"kind": "契约", "owner": "0:7213"}
    engine = _engine([unit, contract, make_unit(1, 9, 0)])
    engine.begin()
    engine.begin_round(1)
    assert engine.statuses.has("0:7213", "待发连携")
    engine.statuses.remove("0:7213", "待发连携")
    engine.begin_round(2)
    assert engine.statuses.has("0:7213", "待发连携")
    engine.statuses.remove("0:7213", "待发连携")
    engine.begin_round(4)
    assert not engine.statuses.has("0:7213", "待发连携")             # 只有前 3 个大回合
    # 没有契约精灵时不发
    alone = _engine([real_unit(7213), make_unit(1, 9, 0)])
    alone.begin()
    alone.begin_round(1)
    assert not alone.statuses.has("0:7213", "待发连携")


# ---- 7225 王者超神 ----

def test_real_chaos_god_ultimate_grants_star_dodge_and_life_supply():
    unit = real_unit(7225)
    out = attach_real(unit, 7225, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    friend = make_unit(0, 102, 1)                                   # 身前没有精灵：取同纵列上下相邻的 1 位
    far = make_unit(0, 103, 4)                                      # 不相邻的己方精灵不吃[生命补给]
    engine = _engine([unit, friend, far, make_unit(1, 9, 0)])
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7225"], target=engine.units["1:9"])
    assert engine.statuses.has("0:7225", "群星闪避")
    assert not engine.statuses.has("0:103", "生命补给")
    for uid in ("0:7225", "0:102"):
        supply = engine.statuses.get(uid, "生命补给")
        assert supply is not None and supply.params["rate"] == pytest.approx(0.3)
    # 生命补给在下 1 个大回合开始时按面板生命回血
    engine.units["0:7225"].hp = 1
    engine.begin_round(2)
    assert engine.units["0:7225"].hp == 1 + engine.units["0:7225"].panel["生命"] * 0.3


def test_real_chaos_god_links_when_speed_ally_dodges():
    unit = real_unit(7225)
    out = attach_real(unit, 7225, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    speed_ally = make_unit(0, 102, 3, job=21)
    engine = _engine([unit, speed_ally, make_unit(1, 9, 0)])
    engine.begin()
    engine.fire("闪避后", actor=engine.units["1:9"], target=engine.units["0:102"])
    assert engine.statuses.has("0:7225", "待发连携")
    engine.consume_status("0:7225", "待发连携", "测试")
    engine.fire("闪避后", actor=engine.units["1:9"], target=engine.units["0:102"])
    assert not engine.statuses.has("0:7225", "待发连携")             # 每个大回合仅触发 1 次


# ---- 7228 噩礼丝 ----

def test_real_viletta_ultimate_stacks_thunder_and_destroys():
    unit = real_unit(7228)
    out = attach_real(unit, 7228, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:惊霆雷涌" in _ids(unit)
    row = [make_unit(1, 9, 0, hp=10000000), make_unit(1, 10, 3, hp=10000000)]
    engine = _engine([unit] + row)
    engine.begin()
    engine.current_kind = "ultimate"
    engine.current_targets = ["1:9"]
    engine.fire("出手结算后", actor=engine.units["0:7228"], target=engine.units["1:9"])
    total = sum(engine.statuses.stacks(uid, "惊霆雷涌") for uid in ("1:9", "1:10"))
    assert total == 3                                              # 「合计获得3次」
    assert engine.units["1:9"].hp < 10000000                       # 按目标持有份数结算毁灭伤害

def test_real_viletta_legend_stacks_thunder_each_round():
    unit = real_unit(7228)
    out = attach_real(unit, 7228, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    foe = make_unit(1, 9, 0, hp=10000000)
    engine = _engine([unit, foe])
    engine.begin()
    for _ in range(3):
        engine.begin_round(engine.round + 1)
    # 「获得2次[惊霆雷涌]」按次数（charges）累加；每个大回合 2 次、共 3 个大回合（持续3个大回合）
    charges = sum(status.charges for status in engine.statuses.get_all("1:9", "惊霆雷涌"))
    assert charges == 6
    engine.begin_round(engine.round + 1)                          # 第 4 个大回合不再发放
    assert sum(status.charges for status in engine.statuses.get_all("1:9", "惊霆雷涌")) == 6


# ---- 7255 恋人 ----

def test_real_lover_needs_arena_and_grants_lover_status():
    unit = real_unit(7255)
    out = attach_real(unit, 7255, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:爱侣" in _ids(unit)
    ally = make_unit(0, 102, 0, element="23", speed=50)
    unit["element"] = "23"
    for pvp, expected in ((False, False), (True, True)):
        fresh = real_unit(7255)
        attach_real(fresh, 7255, ENTRY_PLUGINS)
        fresh["element"] = "23"
        engine = _engine([fresh, make_unit(0, 102, 3, element="23"), make_unit(1, 9, 0)], pvp=pvp)
        engine.begin()
        assert engine.statuses.has("0:102", "爱侣") is expected


def test_real_lover_ultimate_shields_self_and_lover():
    unit = real_unit(7255)
    attach_real(unit, 7255, ENTRY_PLUGINS)
    lover = make_unit(0, 102, 3)
    engine = _engine([unit, lover, make_unit(1, 9, 0)], pvp=True)
    engine.begin()
    engine.add_status("0:102", Status("爱侣", "测试", tags=("灵初", "正面")), "测试")
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7255"], target=engine.units["1:9"])
    assert engine.units["0:7255"].shield > 0 and engine.units["0:102"].shield > 0


# ---- 7261 神龙 ----

def test_real_shenlong_extra_claw_needs_five_god_elements():
    """只数持有者所在横排（slot % 3 相同）里敌我双方的神属性种类；格子 0/3/6 是同一横排。"""
    def build(row_elements, other_row_element):
        unit = real_unit(7261)
        attach_real(unit, 7261, ENTRY_PLUGINS)
        unit["element"] = "25"
        units = [unit]
        # row_elements：同横排里其余 4 个位置（我方格子 3、6，敌方格子 0、3）的神属性
        for uid, team, slot, element in zip((101, 102, 10, 11), (0, 0, 1, 1), (3, 6, 0, 3), row_elements):
            other = make_unit(team, uid, slot)
            other["element"] = element
            units.append(other)
        stray = make_unit(1, 12, 4)                                # 另一横排的单位不计入种类
        stray["element"] = other_row_element
        units.append(stray)
        engine = _engine(units)
        engine.begin()
        engine.begin_round(1)
        return engine

    four = build(("21", "22", "23", "23"), "26")                    # 25/21/22/23 共 4 种（神灵在别的横排）
    assert four.counter("0:7261", "格挡之力") >= 800
    assert not four.statuses.has("0:7261", "天虹幻渊")
    five = build(("21", "22", "24", "27"), "26")                    # 25/21/22/24/27 共 5 种
    assert sum(status.charges for status in five.statuses.get_all("0:7261", "天虹幻渊")) == 3


def test_real_shenlong_ultimate_shares_row_shield():
    unit = real_unit(7261)
    out = attach_real(unit, 7261, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    friend = make_unit(0, 102, 3, hp=500)
    engine = _engine([unit, friend, make_unit(1, 9, 0)])
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7261"], target=engine.units["1:9"])
    assert engine.units["0:7261"].shield > 0 and engine.units["0:102"].shield > 0
    assert engine.counter("0:102", "格挡之力") == 400


# ---- 7274 / 7282 蜜蕊可 ----

@pytest.mark.parametrize("race,rounds", ((7274, 1), (7282, 3)))
def test_real_mircalla_contract_link_and_sky(race, rounds):
    unit = real_unit(race)
    out = attach_real(unit, race, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:奇迹天穹" in _ids(unit)
    contract = make_unit(0, 101, 3, race_id=7266, base_race_id=7266)
    contract["relation"] = {"kind": "契约", "owner": "0:%d" % race}
    contract["panel"]["强化之力"] = 220                              # 「需消耗目标220点[强化之力]」
    foe = make_unit(1, 9, 0)
    engine = _engine([unit, contract, foe])
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:%d" % race], target=engine.units["1:9"])
    assert engine.statuses.has("0:101", "待发连携")
    assert engine.statuses.has("0:101", "回气储备")                  # 契约精灵是灵初奇迹五王
    assert engine.powers[("0:101", "强化之力")] == 0
    for _ in range(rounds):
        engine.begin_round(engine.round + 1)
        engine.fire("大回合开始")
    assert engine.statuses.has("0:%d" % race, "奇迹天穹")
    # 己阵精灵受到攻击前获得[免疫]（全阵共享 2 次；本大回合已出手的精灵不触发）
    engine.begin_round(engine.round + 1)
    engine.fire("攻击前", actor=engine.units["1:9"], target=engine.units["0:101"])
    assert engine.statuses.has("0:101", "免疫")


def test_real_mircalla_sky_shares_two_triggers_and_skips_acted_units():
    unit = real_unit(7274)
    attach_real(unit, 7274, ENTRY_PLUGINS)
    contract = make_unit(0, 101, 3)
    contract["relation"] = {"kind": "契约", "owner": "0:7274"}
    mates = [make_unit(0, 102, 1), make_unit(0, 103, 2), make_unit(0, 104, 4), make_unit(0, 105, 5)]
    foe = make_unit(1, 9, 0)
    engine = _engine([unit, contract] + mates + [foe])
    engine.begin()
    engine.begin_round(1)
    assert engine.counter("0:7274", "奇迹天穹次数") == 2              # 首个大回合获得 1 次，额度 2 次（全阵共享）
    engine.queue.remove("0:104")                                      # 0:104 本大回合已出手
    engine.fire("攻击前", actor=engine.units["1:9"], target=engine.units["0:104"])
    assert not engine.statuses.has("0:104", "免疫")                   # 已出手的精灵不触发
    for uid in ("0:102", "0:103"):
        engine.fire("攻击前", actor=engine.units["1:9"], target=engine.units[uid])
        assert engine.statuses.has(uid, "免疫")
    engine.fire("攻击前", actor=engine.units["1:9"], target=engine.units["0:105"])
    assert not engine.statuses.has("0:105", "免疫")                   # 共享的 2 次已用完


def test_real_mircalla_contract_without_five_kings_gets_no_recharge():
    unit = real_unit(7282)
    attach_real(unit, 7282, ENTRY_PLUGINS)
    contract = make_unit(0, 101, 3, race_id=9999, base_race_id=9999)
    contract["relation"] = {"kind": "契约", "owner": "0:7282"}
    contract["panel"]["强化之力"] = 220
    engine = _engine([unit, contract, make_unit(1, 9, 0)])
    engine.begin()
    engine.round = 1
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7282"], target=engine.units["1:9"])
    assert engine.statuses.has("0:101", "待发连携")
    assert not engine.statuses.has("0:101", "回气储备")
    assert engine.powers[("0:101", "强化之力")] == 220               # 条件不成立时不付费


# ---- 7337 力量：[圣火助力] ----

def test_real_power_gains_fire_assist_by_element():
    unit = real_unit(7337)
    out = attach_real(unit, 7337, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    for pvp, expected in ((False, 0), (True, 3)):
        fresh = real_unit(7337)
        attach_real(fresh, 7337, ENTRY_PLUGINS)
        engine = _engine([fresh, make_unit(1, 9, 0)], pvp=pvp)
        engine.begin()
        assert engine.counter("0:7337", "圣火助力") == expected
    # 同神属性的己阵精灵攻击前消耗 1 点、获得[战意激增·200%]
    fresh = real_unit(7337)
    attach_real(fresh, 7337, ENTRY_PLUGINS)
    mate = make_unit(0, 102, 3)
    engine = _engine([fresh, mate, make_unit(1, 9, 0)], pvp=True)
    engine.begin()
    engine.units["0:7337"].element = "23"
    engine.units["0:102"].element = "23"
    engine.fire("攻击前", actor=engine.units["0:102"], target=engine.units["1:9"])
    assert engine.counter("0:7337", "圣火助力") == 2
    assert engine.statuses.get("0:102", "战意激增") is not None     # 原句「令自身获得」的自身是发动攻击的己阵精灵
    assert engine.statuses.get("0:7337", "战意激增") is None


# ---- 7390 小亚咪 ----

def test_real_yami_switches_element_and_gains_mystery_power():
    table = {"coeffs": {"21": {"23": 1.5}, "24": {"23": 1.0}}, "weak": 0.8, "strong": 1.2}
    unit = real_unit(7390)
    out = attach_real(unit, 7390, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "精灵:7390:小亚咪" in _ids(unit)
    enemy = make_unit(1, 9, 0, element="22")
    enemy["power_max"] = 100
    enemy2 = make_unit(1, 10, 3, element="23")
    engine = _engine([unit, enemy, enemy2], restraint=table)
    engine.begin()
    engine.units["0:7390"].element = "21"
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:7390"], target=engine.units["1:9"])
    assert engine.units["0:7390"].element == "21"                    # 神草克制神水：属性不变
    # 敌阵精灵出手后得 1 层；同一神属性（神水）本大回合只 1 层
    engine.fire("出手结算后", actor=engine.units["1:9"], target=engine.units["0:7390"])
    assert engine.counter("0:7390", "奥秘灵力") == 1
    engine.fire("首次死亡", actor=engine.units["0:7390"], target=engine.units["1:9"])
    assert engine.counter("0:7390", "奥秘灵力") == 1
    engine.begin_round(2)                                            # 大回合开始清空层数与标记
    assert engine.counter("0:7390", "奥秘灵力") == 0
    engine.fire("首次死亡", actor=engine.units["0:7390"], target=engine.units["1:9"])
    assert engine.counter("0:7390", "奥秘灵力") == 1
    engine.resources[1]["通灵之魂"] = {"value": 10, "max": None}
    engine.fire("首次死亡", actor=engine.units["0:7390"], target=engine.units["1:10"])   # 另一种神属性：第 2 层
    assert engine.counter("0:7390", "奥秘灵力") == 2
    assert engine.resources[1]["通灵之魂"]["value"] == 6              # 获得第 2 层时吸收敌阵 4 点通灵之魂


# ---- 7410 夕 ----

def test_real_xi_shields_behind_attacker_and_gains_concentration():
    unit = real_unit(7410)
    out = attach_real(unit, 7410, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    behind = make_unit(0, 102, 3, job=22, hp=1000)                   # 与持有者同横排、纵深更大
    behind["panel"]["强化之力"] = 100
    engine = _engine([unit, behind, make_unit(1, 9, 2)])
    engine.begin()
    assert engine.units["0:102"].shield > 0                          # 开战按施放者面板生命的灵盾
    assert engine.units["0:7410"].shield > 0
    assert any(status.name == "全伤提升" for status in engine.statuses.all("0:102"))
    assert engine.powers[("0:102", "强化之力")] == 0
    engine.current_kind = "ultimate"
    engine.current_targets = ["1:9"]
    engine.fire("出手结算后", actor=engine.units["0:7410"], target=engine.units["1:9"])
    assert engine.statuses.has("0:7410", "集中·全体")


# ---- 7505 艾希 ----

def test_real_aixi_grants_reserve_and_curses_target():
    unit = real_unit(7505)
    out = attach_real(unit, 7505, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:冥翼诅咒" in _ids(unit)
    attacker = make_unit(0, 102, 3, job=22)
    mate_same = make_unit(1, 10, 7)                                   # 与被诅咒者同纵列（同纵深）
    mate_other = make_unit(1, 11, 3)                                  # 不同纵列
    engine = _engine([unit, attacker, make_unit(1, 9, 6), mate_same, mate_other])
    engine.units["0:7505"].hp = engine.units["0:7505"].max_hp
    engine.begin()
    engine.begin_round(1)
    engine.current_kind = "ultimate"
    engine.current_targets = ["1:9"]
    engine.fire("出手结算后", actor=engine.units["0:7505"], target=engine.units["1:9"])
    assert engine.statuses.has("0:102", "连携储备")
    # 攻击前给目标[疗愈衰减]与[冥翼诅咒]；目标死亡时降魂并给同纵列其他精灵[疗愈衰减]
    engine.fire("攻击前", actor=engine.units["0:7505"], target=engine.units["1:9"])
    assert engine.statuses.has("1:9", "疗愈衰减") and engine.statuses.has("1:9", "冥翼诅咒")
    engine.resources[1]["通灵之魂"] = {"value": 20, "max": None}
    engine.fire("首次死亡", actor=engine.units["0:7505"], target=engine.units["1:9"])
    assert engine.resources[1]["通灵之魂"]["value"] == 16
    curse = engine.statuses.get("1:10", "疗愈衰减")                     # 同纵列的其他精灵得[疗愈衰减·45%]
    assert curse is not None and curse.params["value"] == pytest.approx(0.45)
    assert curse.params["amount"] == int(engine.known_base_hp("0:7505") * 0.45)   # 按艾希（来源）的面板生命
    assert not engine.statuses.has("1:11", "疗愈衰减")


# ---- 7529 命运之轮 ----

def test_real_fate_wheel_links_on_second_and_fourth_turns():
    unit = real_unit(7529)
    out = attach_real(unit, 7529, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:命运之轮" in _ids(unit)
    engine = _engine([unit, make_unit(1, 9, 0)], pvp=True)
    engine.begin()
    assert engine.statuses.has("0:7529", "命运之轮")
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7529"], target=engine.units["1:9"])
    assert engine.statuses.has("0:7529", "命运轮转·计时")
    engine.round = 1                                                # 从这次超杀所在的己阵完整回合算第 1 个
    engine.end_turn(0)
    assert not engine.statuses.has("0:7529", "待发连携")                 # 第 1 个完整回合不给
    engine.end_turn(0)
    assert engine.statuses.has("0:7529", "待发连携")                     # 第 2 个给 1 次
    engine.consume_status("0:7529", "待发连携", "测试")
    engine.end_turn(0)
    assert not engine.statuses.has("0:7529", "待发连携")                 # 第 3 个不给
    engine.end_turn(0)
    assert engine.statuses.has("0:7529", "待发连携")                     # 第 4 个给 1 次
    engine.end_turn(0)
    assert not engine.statuses.has("0:7529", "命运轮转·计时")        # 超过第 4 个后标记与计数一起清掉


def test_real_fate_wheel_entry_triggers_on_target_and_previous_actor_jobs():
    """攻击目标与「己阵上1位出手的精灵」同属神平衡/神盾 → 自身[固伤提升·10000]；同属神速/神攻 → 1 次[连携]。"""
    def build(previous_job, target_job):
        unit = make_unit(0, 1, 0, job=21)
        plugin = load_dir("plugins/entries")["词条:命运之轮"]
        unit["plugins"].append({"id": "词条:命运之轮", "plugin": plugin})
        previous = make_unit(0, 2, 3, job=previous_job)
        foe = make_unit(1, 9, 0, job=target_job)
        engine = _engine([unit, previous, foe])
        engine.begin()
        engine.add_status("0:1", Status("命运之轮", "测试", tags=("灵初", "正面")), "测试")
        engine.team_action_history[0].extend(["0:2", "0:1"])
        engine.end_turn(0)                                          # 上一位出手的记录跨完整回合保留
        engine.begin_round(1)
        engine.team_action_history[0].append("0:1")
        engine.current_targets = ["1:9"]
        engine.fire("攻击前", actor=engine.units["0:1"], target=engine.units["1:9"])
        return engine

    shield = build(24, 23)                                         # 上一位神盾、目标神平衡
    assert any(s.name == "固伤提升" and s.params["value"] == 10000 for s in shield.statuses.all("0:1"))
    assert not shield.statuses.has("0:1", "待发连携")
    assert not any(s.name == "固伤提升" for s in shield.statuses.all("0:2"))     # 只给自身
    link = build(22, 21)                                           # 上一位神攻、目标神速
    assert link.statuses.has("0:1", "待发连携")
    assert not any(s.name == "固伤提升" for s in link.statuses.all("0:1"))
    mixed = build(24, 21)                                          # 一个神盾一个神速：都不触发
    assert not mixed.statuses.has("0:1", "待发连携")
    assert not any(s.name == "固伤提升" for s in mixed.statuses.all("0:1"))


def test_real_fate_wheel_entry_limits_once_per_turn_and_three_per_battle():
    unit = make_unit(0, 1, 0, job=21)
    unit["plugins"].append({"id": "词条:命运之轮", "plugin": load_dir("plugins/entries")["词条:命运之轮"]})
    previous = make_unit(0, 2, 3, job=22)
    foe = make_unit(1, 9, 0, job=21, hp=10 ** 9)
    engine = _engine([unit, previous, foe])
    engine.begin()
    engine.add_status("0:1", Status("命运之轮", "测试", tags=("灵初", "正面")), "测试")
    engine.team_action_history[0].extend(["0:2", "0:1"])

    def attack(count=1):
        for _ in range(count):
            engine.fire("攻击前", actor=engine.units["0:1"], target=engine.units["1:9"])
    got = lambda: engine.statuses.get("0:1", "待发连携").charges if engine.statuses.has("0:1", "待发连携") else 0
    attack(3)                                                       # 同一完整出手内每个目标都会判定，只触发 1 次
    assert got() == 1
    for _ in range(4):
        engine.queue.turns[0] += 1                                  # 进入下一个己阵完整回合
        attack()
    assert got() == 3                                               # 整场最多 3 次


# ---- 7537 斗战胜佛 ----

def test_real_monkey_king_decays_solid_damage_and_locks_third_target():
    unit = real_unit(7537)
    out = attach_real(unit, 7537, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    foe = make_unit(1, 9, 0, hp=1000000)
    foe["panel"]["抵抗之力"] = 0
    engine = _engine([unit, foe])
    engine.begin()
    status = engine.statuses.get("0:7537", "固伤提升")
    assert status is not None and status.params["value"] == pytest.approx(8000)
    def attack():
        engine.fire("受击后", actor=engine.units["0:7537"], target=engine.units["1:9"],
                    event_damage=1, event_hit={})
    attack()
    assert engine.statuses.get("0:7537", "固伤提升").params["value"] == pytest.approx(6000)
    attack()
    assert not engine.statuses.has("1:9", "灵力枷锁")                # 第 2 次攻击还不触发
    attack()
    assert engine.statuses.has("1:9", "灵力枷锁")                    # 第 3 次攻击后
    assert engine.statuses.get("0:7537", "固伤提升").params["value"] == pytest.approx(2000)
    engine.remove_status("1:9", "灵力枷锁", "测试")
    attack()
    assert not engine.statuses.has("1:9", "灵力枷锁")                # 只触发 1 次
    assert not engine.statuses.has("0:7537", "固伤提升")              # 8000 递减 4 次到 0 后整份移除


# ---- 7569 死令 ----

def test_real_death_order_accumulates_crit_each_team_turn():
    unit = real_unit(7569)
    out = attach_real(unit, 7569, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:杀神戮魂" in _ids(unit)
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    engine.end_turn(0)
    assert engine.statuses.get("0:7569", "暴击率提升").params["value"] == pytest.approx(0.05)
    engine.end_turn(0)
    assert engine.statuses.get("0:7569", "暴击率提升").params["value"] == pytest.approx(0.10)
    engine.end_turn(0)
    assert engine.statuses.get("0:7569", "暴击率提升").params["value"] == pytest.approx(0.15)


def test_real_death_order_needs_dragon_authority_in_row():
    unit = real_unit(7569)
    attach_real(unit, 7569, ENTRY_PLUGINS)
    foe = make_unit(1, 9, 0)
    engine = _engine([unit, foe])
    engine.begin()
    assert not engine.statuses.has("0:7569", "杀神戮魂")
    # 敌阵同横排存在拥有[龙尊权能]的精灵时才获得[杀神戮魂]
    fresh = real_unit(7569)
    attach_real(fresh, 7569, ENTRY_PLUGINS)
    other = make_unit(1, 10, 6, hp=1000000)
    engine2 = _engine([fresh, foe, other])
    engine2.add_status("1:10", Status("龙尊权能", "测试", tags=("正面",)), "测试")
    engine2.begin()
    assert engine2.statuses.has("0:7569", "杀神戮魂")
    engine2.units["1:9"].hp = 500000
    engine2.current_kind = "ultimate"
    engine2.fire("受击后", actor=engine2.units["0:7569"], target=engine2.units["1:9"],
                 event_damage=100000, event_hit={"multiplier": 1.0})
    assert engine2.units["1:10"].hp < 1000000                        # 目标横排生命上限最高的存活精灵


# ---- 7607 阿里阿德涅 ----

def test_real_ariadne_confuses_target_and_gains_winter_power():
    unit = real_unit(7607)
    out = attach_real(unit, 7607, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:凛冬灵力" in _ids(unit)
    unit["job"] = 22                                                 # 神攻：天命只发给己阵神攻精灵
    unit["panel"]["强化之力"] = 100
    foe = make_unit(1, 9, 6)
    foe["panel"]["抵抗之力"] = 0
    engine = _engine([unit, foe])
    engine.begin()
    assert any(status.name == "全伤提升" for status in engine.statuses.all("0:7607"))
    assert engine.powers[("0:7607", "强化之力")] == 0
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:7607"], target=engine.units["1:9"])
    assert engine.statuses.has("1:9", "灵力迷惑")
    assert engine.statuses.has("0:7607", "死亡复生")
    engine.end_turn(0)
    assert engine.counter("0:7607", "凛冬灵力") == 1
    engine.resources[1]["通灵之魂"] = {"value": 20, "max": None}
    engine.fire("受击后", actor=engine.units["1:9"], target=engine.units["0:7607"],
                event_damage=1, event_hit={})
    assert engine.counter("0:7607", "凛冬灵力") == 0                 # 攻击或受到攻击后全部消耗
    assert engine.resources[1]["通灵之魂"]["value"] == 18


# ---- 审查补充：逐只核对规格口径后新增的回归测试 ----

def test_real_moyan_lotus_blessing_heals_full_when_two_enemies_cannot_act():
    unit = real_unit(7136)
    attach_real(unit, 7136, ENTRY_PLUGINS)
    contract = make_unit(0, 101, 3, hp=2000)
    contract["relation"] = {"kind": "契约", "owner": "0:7136"}
    foes = [make_unit(1, 9, 0), make_unit(1, 10, 1)]
    engine = _engine([unit, contract] + foes)
    engine.begin()
    for uid in ("1:9", "1:10"):
        engine.add_status(uid, Status("灵力枷锁", "测试", tags=("灵初", "负面")), "测试")
    engine.units["0:101"].hp = 0
    engine.units["0:101"].alive = False
    engine.units["0:101"].died_once = True
    engine.end_turn(0)
    assert engine.units["0:101"].alive and engine.units["0:101"].hp == 2000     # 敌阵无法行动 ≥ 2：恢复 100%
    assert engine.statuses.get("0:101", "莲座祝福").charges == 1                  # 只扣一次共享额度


def test_real_qianqian_king_copy_is_only_a_marker():
    """王者龙炎那份[女仆助力·茜茜]是标记：引擎会给它绑一份词条插件，但不能让它自己获得连携/回气储备。"""
    unit = real_unit(7156)
    attach_real(unit, 7156, ENTRY_PLUGINS)
    king = make_unit(0, 7148, 3, race_id=7148, base_race_id=7148)
    engine = _engine([unit, king, make_unit(1, 9, 0)])
    engine.begin()
    for _ in range(3):
        engine.fire("受击后", actor=engine.units["1:9"], target=engine.units["0:7148"],
                    event_damage=1, event_hit={})
    assert not engine.statuses.has("0:7148", "待发连携") and not engine.statuses.has("0:7148", "回气储备")
    assert engine.statuses.has("0:7156", "待发连携")


def test_real_chaos_god_star_dodge_only_against_god_attack_and_uses_one_charge():
    unit = real_unit(7225)
    attach_real(unit, 7225, ENTRY_PLUGINS)
    attacker = make_unit(1, 9, 0, job=22)                         # 神攻
    other = make_unit(1, 10, 1, job=21)                           # 神速
    engine = _engine([unit, attacker, other])
    engine.begin()
    engine.add_status("0:7225", Status("群星闪避", "测试", tags=("灵初", "正面"), charges=1), "测试")
    engine.fire("攻击前", actor=engine.units["1:10"], target=engine.units["0:7225"])
    assert not engine.statuses.has("0:7225", "闪避率提升")          # 只对神攻精灵的攻击生效
    engine.fire("攻击前", actor=engine.units["1:9"], target=engine.units["0:7225"])
    dodge = engine.statuses.get("0:7225", "闪避率提升")
    assert dodge is not None and dodge.params["value"] == pytest.approx(5.0)    # 闪避率提升 500%
    assert not engine.statuses.has("0:7225", "群星闪避")             # 次数用完


def test_real_death_order_crit_buff_resets_after_owner_acts():
    unit = real_unit(7569)
    attach_real(unit, 7569, ENTRY_PLUGINS)
    engine = _engine([unit, make_unit(1, 9, 0, hp=10 ** 9, pd=0)])
    engine.begin()
    engine.begin_round(1)
    for _ in range(3):
        engine.end_turn(0)
    assert engine.statuses.get("0:7569", "暴击率提升").params["value"] == pytest.approx(0.15)
    engine.execute(engine.units["0:7569"], "normal", {"id": 9001, "multiplier": 1.0, "count": 1})
    assert not engine.statuses.has("0:7569", "暴击率提升") and engine.counter("0:7569", "死令暴击累加") == 0
    engine.end_turn(0)                                              # 下一个己阵完整回合结束从 5% 重新累加
    assert engine.statuses.get("0:7569", "暴击率提升").params["value"] == pytest.approx(0.05)


def test_real_yami_switches_to_element_countering_lowest_power_enemy_and_back():
    table = {"coeffs": {"22": {"24": 1.5}, "23": {"24": 0.5}}, "weak": 0.8, "strong": 1.2}
    unit = real_unit(7390)
    attach_real(unit, 7390, ENTRY_PLUGINS)
    foe = make_unit(1, 9, 0, element="24")
    foe["power_max"] = 100
    strong = make_unit(1, 10, 3, element="23")
    strong["power_max"] = 900
    engine = _engine([unit, foe, strong], restraint=table)
    engine.begin()
    engine.units["0:7390"].element = "23"                           # 神火：不克制任何敌方存活属性
    engine.begin_round(1)
    engine.execute(engine.units["0:7390"], "ultimate", {"id": 9001, "multiplier": 1.0, "count": 1})
    assert engine.units["0:7390"].element == "23"                   # 出手结束后变回
    engine.fire("出手前", actor=engine.units["0:7390"], target=engine.units["1:9"])
    assert engine.units["0:7390"].element == "22"                   # 战斗力最低者是神暗：变为克制它的神水
    # 敌阵已有被自身克制的属性时不变
    unit2 = real_unit(7390)
    attach_real(unit2, 7390, ENTRY_PLUGINS)
    table2 = {"coeffs": {"22": {"24": 1.5}, "25": {"24": 0.5}}, "weak": 0.8, "strong": 1.2}
    engine2 = _engine([unit2, make_unit(1, 9, 0, element="24")], restraint=table2)
    engine2.begin()
    engine2.units["0:7390"].element = "22"                          # 神水已经克制神暗：不用变
    engine2.fire("出手前", actor=engine2.units["0:7390"], target=engine2.units["1:9"])
    assert engine2.units["0:7390"].element == "22"
    assert not engine2.pending_element_restores


def test_headless_condition_after_ultimate_clause_uses_after_attack_timing():
    """官方「出手后，A；若X，则B」被分号拆开的后半句仍属于出手后（力量 7337、夕 7410）。"""
    for race in (7337, 7410):
        unit = real_unit(race)
        attach_real(unit, race, ENTRY_PLUGINS)
        plugin = next(item["plugin"] for item in unit["plugins"]
                      if isinstance(item, dict) and item["id"] == "子句:%d:ultimate:2" % race)
        assert [t["when"] for t in plugin["triggers"]] == ["出手结算后"]
