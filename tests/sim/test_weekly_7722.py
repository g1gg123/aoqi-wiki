# -*- coding: utf-8 -*-
"""7722 [灵初]圣冕黄金·龙尊 与词条[龙盾鎏辉]的专项回归（真实引擎行为级断言）。

数据来源：output/lingchu.json 资源版本 20261203961480060 的原文（普通技 107722 / 超杀技 207722 /
英雄技 307722 / 神运技 927722），词条原文取自 battleconfig EntryConfigXML（「龙盾鎏辉」）。

覆盖 9 组：

1. 插件与登记：精灵插件与词条插件都能通过 load_plugin；6 条 register 原文逐字命中 clauses.py 拆出的子句；
   装配后 7722 无未建模子句与未建模词条（覆盖度口径）。
2. 圣盾形态技：普攻/超杀在圣盾形态下换成 107723/207723（form_skill_offset=1）且 no_attack（不攻击）；
   圣盾形态普攻「辅助己阵气势最低的1位存活神攻精灵，令其恢复自身50%基础生命值上限」按持有者基础生命算，
   非神攻不选、并列按 (slot, uid)。
3. 气势最低选择器：结构化查询 target（sort=vigour_asc, jobs=[神攻], limit=1）只选神攻、只选气势最低的一位；
   没有存活神攻时选不到人。
4. 超杀·普通形态：集中·全体（持续3个对方完整回合）与 50% 基础生命灵盾；灵盾每次超杀 1 份，
   普通形态与圣盾形态**各自**最多 3 次（2026-12-04 真机：A1/A3 各 5 次、A2 4 次）。
5. 超杀·龙尊权能分支：令「己阵下1位出手的神攻精灵」获得 1 次[连携]（待发额外出手）与 1 次[暴击蓄力·60%]；
   没有龙尊权能时不发；圣盾形态下不重复发（与第 6 组互斥）。
6. 超杀·圣盾形态分支：目标神攻付 220 点[强化之力] 才得[回气储备]；付不起时只丢[回气储备]，
   [连携]与[暴击蓄力·60%]照发；付款方是目标而不是持有者。
7. 天命与词条：开战有[龙尊权能]时授予[龙盾鎏辉]，并给**己阵全体**挂「防暴率提升120%」（整场有效，
   6 场队 1 共 0/764 次暴击）；前 3 个大回合开始各发一次「合计 350% 基础生命的灵盾」（按存活单位均分）；
   词条累计 2000% 倍率（攻击伤害 + 毁灭伤害，格挡/未命中/灵盾全吸收段也照常计入）后回 200% 基础生命、
   变身圣盾形态、再发一次 350% 均分灵盾，整场仅 1 次。
8. 反向：没有[龙盾鎏辉]状态时不累计；没有[龙尊权能]时既不给词条也不发灵盾/防暴率。
9. 「受到毁灭伤害」即时事件（2026-12-04 H3b 闭环）：destroy_rate 当场变身（回血 200% + 全队 350% 灵盾）、
   倍率毁灭按 rate×100 累计（不是实际伤害/双攻）、攻击与毁灭共享唯一一次 per_battle:1 变身、
   destroy() 仍然不发「受击后」（307616 的 value_from_destroy 零回归）。

数据只用 output/lingchu.json 的原文与合成单位；不读写仓库其他产物。
"""
import json
import math
from pathlib import Path

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import load_handlers
from aoqi_sim.plugins import load_dir
from aoqi_sim.skills import parse_skill, split_clauses
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ROOT = Path(__file__).resolve().parent.parent.parent
LINGCHU = ROOT / "output" / "lingchu.json"
SPIRIT_ID = "精灵:7722:圣冕黄金龙尊"
ENTRY_ID = "词条:龙盾鎏辉"
SHIELD_STATUS = "圣盾形态"
VIGOUR_COUNTER = "龙盾鎏辉累计"


@pytest.fixture(scope="module")
def lib():
    return load_dir(str(ROOT / "plugins"))


@pytest.fixture(scope="module")
def texts():
    """7722 的四个技能原文（数据文件不在库里时跳过依赖它的用例）。"""
    if not LINGCHU.exists():
        pytest.skip("没有 output/lingchu.json（数据文件不入库）")
    data = json.loads(LINGCHU.read_text(encoding="utf-8-sig"))
    spirit = next((item for item in data["spirits"] if item.get("race_id") == 7722), None)
    if spirit is None:
        pytest.skip("快照里没有 7722（数据文件版本不匹配）")
    return {item["category"]: item.get("desc") or "" for item in spirit["skills"]}


def _engine(lib, units, tags=()):
    engine = Engine(make_input(units), lib, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    for uid in tags:
        engine.units[uid].tags.add("龙尊")
    engine.begin()
    return engine


def _battlefield(lib, vip=True, owner_hp=100000):
    """7722 + 神攻队友 + 神平衡队友（非神攻，用来验证选择器）+ 高血量打手。"""
    owner = make_unit(0, 1, 0, hp=owner_hp, job=24, start_vigour=150, plugins=[SPIRIT_ID])
    attacker = make_unit(0, 2, 1, hp=100000, job=22, start_vigour=60)
    tank = make_unit(0, 4, 3, hp=100000, job=23, start_vigour=10)
    enemy = make_unit(1, 9, 0, hp=10 ** 9)
    tags = ("0:1",) if vip else ()
    return _engine(lib, [owner, attacker, tank, enemy], tags=tags)


def _form(lib, engine):
    """让 7722 进入圣盾形态（等同词条 龙盾鎏辉 的变身分支）。"""
    engine.add_status("0:1", Status(SHIELD_STATUS, "测试",
                                    params={"no_attack": 1, "form_skill_offset": 1}), "测试")
    return engine


def _ultimate(engine):
    actor = engine.units["0:1"]
    engine.queue.remove("0:1")
    return engine.execute(actor, "ultimate", dict(engine.skill_for(actor, "ultimate")))


# ================================================================ 1. 插件与登记
def test_plugins_load(lib):
    """两个插件都已按 2026-12-04 的 6 场真机战报升级为「实战验证」。"""
    for pid in (SPIRIT_ID, ENTRY_ID):
        assert pid in lib, pid
        assert lib[pid]["status"] == "实战验证"


def test_register_texts_match_split_clauses(texts):
    """register 的原文必须与 clauses.py 拆出的子句逐字一致（否则装配匹配不上）。"""
    plugin = json.loads((ROOT / "plugins" / "spirits" / "SP" / "7722-圣冕黄金龙尊.json")
                        .read_text(encoding="utf-8-sig"))
    registered = [entry["text"] for entry in plugin["register"]]
    clauses = []
    for category in ("普通技", "超杀技", "神运技"):
        clauses.extend(split_clauses(texts[category]))
    for text in registered:
        assert text in clauses, text


def test_assemble_has_no_unmodeled_clauses_or_entries(lib, texts):
    unit = {"uid": "0:7722", "race_id": 7722,
            "skills": {"normal": parse_skill(texts["普通技"]),
                       "ultimate": parse_skill(texts["超杀技"])}}
    entry_ids = {pid for pid in lib if pid.startswith(("词条:", "星神:", "星灵:", "元魂:"))}
    result = assemble_unit(unit, texts["神运技"], entry_ids, set(load_handlers()))
    assert result["clauses"] == []
    assert result["entries"] == []
    attached = [item if isinstance(item, str) else item["id"] for item in unit["plugins"]]
    assert SPIRIT_ID in attached


# ================================================================ 2. 圣盾形态
def test_form_skills_swap_and_no_attack(lib):
    engine = _battlefield(lib)
    _form(lib, engine)
    actor = engine.units["0:1"]
    normal = engine.skill_for(actor, "normal")
    ultimate = engine.skill_for(actor, "ultimate")
    assert normal.get("no_attack") is True and ultimate.get("no_attack") is True
    # make_unit 的普攻 id 是 101、超杀 201：+1 是形态技能路径，不是真实技能号
    assert normal["id"] == actor.spec["skills"]["normal"]["id"] + 1
    assert ultimate["id"] == actor.spec["skills"]["ultimate"]["id"] + 1


def test_shield_form_normal_heals_lowest_vigour_attacker(lib):
    engine = _form(lib, _battlefield(lib))
    engine.begin_round(1)
    target = engine.units["0:2"]
    target.hp = 1
    target.max_hp = 10 ** 9
    _form(lib, engine)
    actor = engine.units["0:1"]
    engine.queue.remove("0:1")
    engine.execute(actor, "normal", dict(engine.skill_for(actor, "normal")))
    # 「自身50%基础生命值上限」= 持有者 100000 × 50%
    assert target.hp == 1 + 50000


def test_shield_form_heal_skips_non_attacker_even_with_lowest_vigour(lib):
    """非神攻（神平衡）气势更低也不该被选中。"""
    engine = _form(lib, _battlefield(lib))
    engine.begin_round(1)
    tank = engine.units["0:4"]
    attacker = engine.units["0:2"]
    tank.hp = 1
    attacker.hp = 1
    assert tank.vigour < attacker.vigour
    _form(lib, engine)
    actor = engine.units["0:1"]
    engine.queue.remove("0:1")
    engine.execute(actor, "normal", dict(engine.skill_for(actor, "normal")))
    assert tank.hp == 1, "非神攻不该被治疗"
    assert attacker.hp > 1, "神攻应被治疗"


def test_shield_form_heal_breaks_tie_by_slot(lib):
    """两名神攻气势相同时取站位靠前（slot 小）的一位。"""
    owner = make_unit(0, 1, 0, hp=100000, job=24, start_vigour=150, plugins=[SPIRIT_ID])
    early = make_unit(0, 2, 1, hp=100000, job=22)     # slot 1
    late = make_unit(0, 3, 2, hp=100000, job=22)      # slot 2
    enemy = make_unit(1, 9, 0, hp=10 ** 9)
    engine = _engine(lib, [owner, early, late, enemy], tags=("0:1",))
    engine.begin_round(1)
    engine.units["0:2"].vigour = engine.units["0:3"].vigour = 100   # 同气势
    engine.units["0:2"].hp = engine.units["0:3"].hp = 1
    engine.units["0:2"].max_hp = engine.units["0:3"].max_hp = 10 ** 9
    _form(lib, engine)
    actor = engine.units["0:1"]
    engine.queue.remove("0:1")
    engine.execute(actor, "normal", dict(engine.skill_for(actor, "normal")))
    assert engine.units["0:2"].hp > 1, "并列时取站位靠前的神攻"
    assert engine.units["0:3"].hp == 1, "靠后的另一位不该被治疗"

# ================================================================ 3. 气势最低选择器
def test_lowest_vigour_query_picks_one_attacker(lib):
    """结构化查询 target 的选人口径：只神攻、只气势最低、并列按 (slot, uid)。"""
    from aoqi_sim.plugins import select
    owner = make_unit(0, 1, 0, hp=100000, job=24, plugins=[SPIRIT_ID])
    early = make_unit(0, 2, 1, hp=100000, job=22)      # slot 1：并列时靠前
    late = make_unit(0, 3, 2, hp=100000, job=22)       # slot 2：并列时靠后
    tank = make_unit(0, 4, 3, hp=100000, job=23)       # 神平衡：气势最低但职业不符
    enemy = make_unit(1, 9, 0, hp=10 ** 9)
    engine = _engine(lib, [owner, early, late, tank, enemy])
    engine.begin_round(1)
    engine.units["0:2"].vigour = 90
    engine.units["0:3"].vigour = 90
    engine.units["0:4"].vigour = 5
    ctx = {"owner": engine.units["0:1"], "team": 0, "units": engine.units,
           "statuses": engine.statuses, "engine": engine, "round": 1}
    query = {"side": "own", "alive": True, "jobs": ["神攻"], "sort": "vigour_asc", "limit": 1}
    assert select(query, {}, ctx, engine.units) == ["0:2"]
    # 后排神攻气势更低时才改选后排（证明不是写死第一位）
    engine.units["0:3"].vigour = 10
    assert select(query, {}, ctx, engine.units) == ["0:3"]
    # 神平衡气势再低也不入选
    engine.units["0:4"].vigour = 0
    assert select(query, {}, ctx, engine.units) == ["0:3"]


def test_lowest_vigour_query_empty_without_attacker(lib):
    """己阵没有存活神攻时选不到人（触发器整条不结算）。"""
    engine = _engine(lib, [make_unit(0, 1, 0, hp=100000, job=24, plugins=[SPIRIT_ID]),
                           make_unit(0, 4, 3, hp=100000, job=23),
                           make_unit(1, 9, 0, hp=10 ** 9)])
    engine.begin_round(1)
    _form(lib, engine)
    actor = engine.units["0:1"]
    engine.queue.remove("0:1")
    engine.execute(actor, "normal", dict(engine.skill_for(actor, "normal")))
    assert engine.units["0:4"].hp == 100000

# ================================================================ 4. 超杀·普通形态
def test_ultimate_normal_form_concentration_and_shield(lib):
    engine = _battlefield(lib)
    engine.begin_round(1)
    before = engine.units["0:1"].shield      # 第 1 大回合开始已发过 350% 均分灵盾
    _ultimate(engine)
    concentration = engine.statuses.get("0:1", "集中·全体")
    assert concentration is not None
    assert concentration.duration == {"unit": "对方完整回合", "left": 3}
    # 本次超杀再发自身 50% 基础生命上限的灵盾（基础生命 = 面板生命 100000）
    assert engine.units["0:1"].shield == before + 50000


def test_ultimate_shield_limited_to_three_times(lib):
    engine = _battlefield(lib)
    engine.begin_round(1)
    before = engine.units["0:1"].shield
    for _ in range(3):
        _ultimate(engine)
    assert engine.units["0:1"].shield == before + 150000
    _ultimate(engine)
    assert engine.units["0:1"].shield == before + 150000, "第 4 次超杀不再发灵盾"


def test_ultimate_shield_quota_independent_per_form(lib):
    """普通形态与圣盾形态各自独立 3 次（A1 实机共 5 次：207722×2 + 207723×3）。

    A1（verify-2026-12-04-7722 #009/#024/#041/#060/#080）与 A3（#009/#025/#043/#062/#083）
    都是 5 次；A2 是 4 次（207722×1 + 207723×3，#006/#018/#028/#037），此后不再发放。
    旧写法用共享 group，第 4 次（跨形态）就不发，与实机矛盾。
    """
    engine = _battlefield(lib)
    engine.begin_round(1)
    before = engine.units["0:1"].shield
    _ultimate(engine)
    _ultimate(engine)                       # 普通形态第 2 次
    _form(lib, engine)
    for _ in range(3):                      # 圣盾形态另有 3 次
        _ultimate(engine)
    assert engine.units["0:1"].shield == before + 5 * 50000
    _ultimate(engine)                       # 圣盾形态第 4 次：额度已满
    assert engine.units["0:1"].shield == before + 5 * 50000


# ================================================================ 5. 超杀·龙尊权能分支
def test_ultimate_vip_branch_grants_link_and_crit_charge(lib):
    engine = _battlefield(lib)
    engine.begin_round(1)
    _ultimate(engine)
    target = engine.units["0:2"]      # 己阵下1位出手的神攻精灵
    assert engine.statuses.has(target.uid, "暴击蓄力")
    charge = engine.statuses.get(target.uid, "暴击蓄力")
    assert charge.params["value"] == 0.6 and charge.charges == 1
    assert (target.uid, "连携") in engine.pending_extra


def test_ultimate_vip_branch_needs_dragon_authority(lib):
    engine = _battlefield(lib, vip=False)
    engine.begin_round(1)
    _ultimate(engine)
    assert not engine.statuses.has("0:2", "暴击蓄力")
    assert all(uid != "0:2" for uid, _kind in engine.pending_extra), "没有权能不该排连携"


# ================================================================ 6. 超杀·圣盾形态分支
def test_shield_form_ultimate_pays_target_power(lib):
    engine = _form(lib, _battlefield(lib))
    engine.begin_round(1)
    engine.units["0:2"].panel["强化之力"] = 300
    engine.powers[("0:2", "强化之力")] = 300
    engine.powers[("0:1", "强化之力")] = 0
    _ultimate(engine)
    assert engine.statuses.has("0:2", "回气储备")
    assert engine.statuses.has("0:2", "暴击蓄力")
    assert ("0:2", "连携") in engine.pending_extra
    # 付款方是受助目标，不是持有者
    assert engine.powers[("0:2", "强化之力")] == 80
    assert engine.powers[("0:1", "强化之力")] == 0


def test_shield_form_ultimate_without_power_only_drops_recharge(lib):
    engine = _form(lib, _battlefield(lib))
    engine.begin_round(1)
    engine.units["0:2"].panel["强化之力"] = 219
    engine.powers[("0:2", "强化之力")] = 219
    _ultimate(engine)
    assert not engine.statuses.has("0:2", "回气储备")
    assert engine.statuses.has("0:2", "暴击蓄力"), "[连携]与[暴击蓄力]照发"
    assert ("0:2", "连携") in engine.pending_extra
    assert engine.powers[("0:2", "强化之力")] == 219, "付不起时不扣点"

# ================================================================ 7. 天命与词条
def test_split_shield_uses_integer_percentage(lib):
    """分摊灵盾的引擎口径：**整数百分比**——floor(基础生命 × floor(350/存活数) / 100)。

    2026-12-07 修正（此前是 floor(基础生命 × 3.5 / 存活数)，3 人及以上偏高）。真机四组证据
    （7722 基础生命 4280289）全部落在整数百分比上：

    - 8 人 floor(350/8)=43% → 1840524（今日 bi_44868936126 第 1/2 大回合 ab_shps）；
    - 5 人 70% → 2996202（同场变身段 350%）；
    - 3 人 116% → 4965135（2026-12-04 A2 #002、A3 #002）；
    - 2 人 175% → 7490505（2026-12-04 A1 #002/#017/#034）。

    旧写法 3 人会给 4993670（偏高 28535 / 0.57%），8 人会给 1872626（偏高 1.7%）。
    """
    base = 4280289
    engine = _battlefield(lib, owner_hp=base)
    engine.begin_round(1)
    alive = [uid for uid, unit in engine.units.items() if unit.team == 0 and unit.alive]
    assert len(alive) == 3, "本方应只有 7722 + 神攻 + 神平衡 共 3 个存活单位"
    each = math.floor(base * 116 / 100)
    for uid in alive:
        assert engine.units[uid].shield == each, uid
    assert each == 4965135, "3 人存活：floor(350/3)=116%"
    # 对照：整数百分比在不同存活数下的取值（与真机逐位相同）
    assert math.floor(base * math.floor(350 / 2) / 100) == 7490505
    assert math.floor(base * math.floor(350 / 5) / 100) == 2996202
    assert math.floor(base * math.floor(350 / 8) / 100) == 1840524


def test_split_shield_integer_percentage_with_eight_alive(lib):
    """8 个存活单位时每单位 43%（今日 bi_44868936126 实机 ab_shps = 1840524）。"""
    base = 4280289
    owner = make_unit(0, 1, 0, hp=base, job=24, start_vigour=150, plugins=[SPIRIT_ID])
    mates = [make_unit(0, slot + 2, slot + 1, hp=base, job=22) for slot in range(7)]
    enemy = make_unit(1, 9, 0, hp=10 ** 9)
    engine = _engine(lib, [owner] + mates + [enemy], tags=("0:1",))
    engine.begin_round(1)
    alive = [uid for uid, unit in engine.units.items() if unit.team == 0 and unit.alive]
    assert len(alive) == 8
    each = math.floor(base * 43 / 100)
    for uid in alive:
        assert engine.units[uid].shield == each, uid
    assert each == 1840524


def test_opening_grants_dragon_shield_entry(lib):
    engine = _battlefield(lib)
    assert engine.statuses.has("0:1", "龙尊权能")
    assert engine.statuses.has("0:1", "龙盾鎏辉")
    assert ENTRY_ID in [binding[0]["id"] for binding in engine.bindings]


def test_opening_without_dragon_authority_grants_nothing(lib):
    engine = _battlefield(lib, vip=False)
    assert not engine.statuses.has("0:1", "龙尊权能")
    assert not engine.statuses.has("0:1", "龙盾鎏辉")


def test_first_three_rounds_split_shield_and_anti_crit(lib):
    """灵盾只发前 3 个大回合；防暴率提升 120% 是开战给己阵全体、整场有效。

    实测：A1 第 1/2/3 大回合各 7490505（#002/#017/#034），第 4 大回合开始没有 ab_shps（#053）；
    队 1（含无[龙尊权能]的白板 166645、诺亚 6874、潘多拉 7618）受击 82/82/212/210/83/95 次、
    暴击 0 次，同期队 0 暴击率 21.5%~49.7%（A2 打到第 30 大回合仍是 0/212）⇒ 覆盖整场。
    """
    engine = _battlefield(lib)
    alive = [uid for uid, unit in engine.units.items() if unit.team == 0 and unit.alive]
    # 合计 350% 基础生命在存活己阵单位间均分，按**整数百分比**取整（floor(350/3)=116%）
    each = int(100000 * (350 // len(alive)) // 100)
    # 开战即挂给己阵全体、不写持续时间（不受大回合限制）
    for uid in alive:
        buff = engine.statuses.get(uid, "防暴率提升")
        assert buff is not None and buff.params["value"] == 1.2, uid
        assert buff.duration is None, "实测整场有效，不写持续时间"
    for round_no in (1, 2, 3):
        engine.begin_round(round_no)
        for uid in alive:
            assert engine.units[uid].shield == each * round_no, (round_no, uid)
    engine.begin_round(4)
    assert engine.units[alive[0]].shield == each * 3, "第 4 大回合不再发灵盾"
    assert engine.statuses.get("0:1", "防暴率提升") is not None, "防暴率不随前 3 回合结束"
    assert not engine.statuses.has("1:9", "防暴率提升"), "只给己阵，敌阵不挂"


def test_entry_accumulates_attack_and_destroy_damage(lib):
    """词条累计池：攻击倍率百分数 + 毁灭伤害（按技能倍率百分数，2026-12-04 H3b 后改为即时计入）。

    引擎的毁灭伤害走 engine.destroy，2026-12-04 起在 destroy 里补发独立的「受到毁灭伤害」事件，
    本词条用 value_from_destroy_event 读 event_hit.multiplier 按 rate×100 即时累加。
    这里先打 18 次 100% = 1800%，再吃一发 200% 双攻毁灭（2.0 × 攻击方双攻 1000 = 2000 点，
    按**技能倍率**记 200%）。累计 2000% ⇒ 在毁灭当下触发，不再等下一次受击。
    """
    owner = make_unit(0, 1, 0, hp=10 ** 7, job=24, plugins=[ENTRY_ID])
    ally = make_unit(0, 2, 1, hp=50000, job=22)
    enemy = make_unit(1, 9, 0, hp=10 ** 6, pa=1000)
    engine = _engine(lib, [owner, ally, enemy])
    engine.add_status("0:1", Status("龙盾鎏辉", "测试", tags=("灵初", "正面")), "测试")
    for _ in range(18):
        engine.strike("1:9", "0:1", 1.0, "测试")
    assert engine.counter("0:1", VIGOUR_COUNTER) == 1800
    assert not engine.statuses.has("0:1", SHIELD_STATUS)
    engine.destroy_rate("1:9", "0:1", 2.0, "测试")      # 技能倍率 200% ⇒ +200，恰在毁灭当下跨过 2000
    assert engine.statuses.has("0:1", SHIELD_STATUS), "毁灭伤害必须计入同一累计池才够 2000%"
    assert engine.counter("0:1", VIGOUR_COUNTER) == 0, "触发后计数清零"
    engine.strike("1:9", "0:1", 1.0, "测试")
    assert engine.counter("0:1", VIGOUR_COUNTER) == 100, "触发后继续累计，但不会二次变身"


def test_entry_triggers_once_at_threshold(lib):
    owner = make_unit(0, 1, 0, hp=10 ** 7, job=24, plugins=[ENTRY_ID])
    ally = make_unit(0, 2, 1, hp=50000, job=22)
    enemy = make_unit(1, 9, 0, hp=10 ** 6, pa=1000)
    engine = _engine(lib, [owner, ally, enemy])
    engine.add_status("0:1", Status("龙盾鎏辉", "测试", tags=("灵初", "正面")), "测试")
    # 持有者必须存活才会结算（owner.alive），所以只掉到上限的一半，不用 1 点血
    engine.units["0:1"].hp = engine.units["0:1"].max_hp // 2
    for _ in range(20):                       # 2000% 阈值
        engine.strike("1:9", "0:1", 1.0, "测试")
    assert engine.units["0:1"].hp == engine.units["0:1"].max_hp, "回满 200% 基础生命（截到上限）"
    assert engine.statuses.has("0:1", SHIELD_STATUS)
    form = engine.statuses.get("0:1", SHIELD_STATUS)
    assert form.params == {"no_attack": 1, "form_skill_offset": 1}
    shield_now = {uid: engine.units[uid].shield for uid in ("0:1", "0:2")}
    assert shield_now["0:1"] > 0 and shield_now["0:2"] > 0, "全阵均分 350% 灵盾"
    # 再挨满 2000% 也不再触发（整场 1 次）：不再发放新的灵盾事件
    def shield_events():
        return [event for event in engine.log if event.get("type") == "灵盾"]
    before = len(shield_events())
    for _ in range(30):
        engine.strike("1:9", "0:1", 1.0, "测试")
    assert len(shield_events()) == before, "整场只触发 1 次，不再发放灵盾"
    assert len(engine.statuses.get_all("0:1", SHIELD_STATUS)) == 1, "圣盾形态只挂一份"


def test_entry_without_status_does_not_accumulate(lib):
    owner = make_unit(0, 1, 0, hp=10 ** 7, job=24, plugins=[ENTRY_ID])
    enemy = make_unit(1, 9, 0, hp=10 ** 6, pa=1000)
    engine = _engine(lib, [owner, enemy])
    for _ in range(21):
        engine.strike("1:9", "0:1", 1.0, "测试")
    assert engine.counter("0:1", VIGOUR_COUNTER) == 0
    assert not engine.statuses.has("0:1", SHIELD_STATUS)

def test_entry_counts_dodged_and_immune_hits(lib):
    """「受到…倍率的攻击伤害和毁灭伤害」按倍率累计：闪避段与免疫段也照常计入（待验证假设 ①）。"""
    def build():
        owner = make_unit(0, 1, 0, hp=10 ** 7, job=24, plugins=[ENTRY_ID])
        enemy = make_unit(1, 9, 0, hp=10 ** 6, pa=1000)
        engine = _engine(lib, [owner, enemy])
        engine.add_status("0:1", Status("龙盾鎏辉", "测试", tags=("灵初", "正面")), "测试")
        return engine

    dodged = build()
    dodged.units["0:1"].panel["闪避率"] = 1.0
    dodged.strike("1:9", "0:1", 2.0, "测试")
    assert dodged.counter("0:1", VIGOUR_COUNTER) == 200

    immune = build()
    immune.add_status("0:1", Status("免疫", "测试", charges=1), "测试")
    immune.strike("1:9", "0:1", 3.0, "测试")
    assert immune.counter("0:1", VIGOUR_COUNTER) == 300


def test_entry_counts_fully_absorbed_attack_and_destroy(lib):
    """「灵盾全吸收」段也计入累计池（2026-12-04 实测 H3c 的补锁，2026-12-07 复验）。

    真机 A1 五击里有 4 击实际掉血为 0（格挡+灵盾全吸收、闪避、0 掉血），仍然凑满 2000% 在
    #028 触发变身；今日 bi_44868936126 的 0:2235 也靠在灵盾全吸收段累计到 2000%
    （第 2 大回合 rl/68 变身后发 70% 全队灵盾）。所以「被灵盾挡住、HP 没掉」绝不能跳过累计。
    """
    def build():
        owner = make_unit(0, 1, 0, hp=10 ** 7, job=24, plugins=[ENTRY_ID])
        enemy = make_unit(1, 9, 0, hp=10 ** 6, pa=1000)
        engine = _engine(lib, [owner, enemy])
        engine.add_status("0:1", Status("龙盾鎏辉", "测试", tags=("灵初", "正面")), "测试")
        engine.units["0:1"].shield = 10 ** 9        # 灵盾足够大：每一击都被完全吸收
        return engine

    engine = build()
    hp_before = engine.units["0:1"].hp
    engine.strike("1:9", "0:1", 2.0, "测试")
    assert engine.units["0:1"].hp == hp_before, "这一击应被灵盾全吸收"
    assert engine.counter("0:1", VIGOUR_COUNTER) == 200

    engine = build()
    hp_before = engine.units["0:1"].hp
    engine.destroy("1:9", "0:1", 10 ** 6, "测试", rate=1.0)
    assert engine.units["0:1"].hp == hp_before, "毁灭伤害也被灵盾全吸收"
    assert engine.counter("0:1", VIGOUR_COUNTER) == 100, "毁灭伤害按技能倍率计入"

    # 连续全吸收段累加，跨过 2000% 时照样变身
    engine = build()
    for _ in range(20):
        engine.strike("1:9", "0:1", 1.0, "测试")
    assert engine.units["0:1"].hp == 10 ** 7
    assert engine.statuses.has("0:1", SHIELD_STATUS), "20 × 100% = 2000%，灵盾全吸收段必须能触发变身"

def test_shield_form_ultimate_does_not_double_grant_vip_branch(lib):
    """超杀第 3 段（龙尊权能分支）与第 5 段（圣盾形态分支）互斥：圣盾形态只结算一次。"""
    engine = _battlefield(lib)
    _form(lib, engine)
    engine.begin_round(1)
    engine.units["0:2"].panel["强化之力"] = 300
    engine.powers[("0:2", "强化之力")] = 300
    _ultimate(engine)
    links = [item for item in engine.pending_extra if item == ("0:2", "连携")]
    assert len(links) == 1, "只该发一次[连携]"
    assert len(engine.statuses.get_all("0:2", "暴击蓄力")) == 1, "只该发一份[暴击蓄力]"
    # 圣盾形态下不再发普通形态的「集中·全体」？——原文两段都写了集中，圣盾分支第 6 段照发
    assert engine.statuses.has("0:1", "集中·全体")

# ================================================================ 9. 「受到毁灭伤害」即时事件（H3b 闭环）
def _entry_engine(lib, owner_attack=600, owner_hp=10 ** 7, ally=True):
    """持有者挂 [龙盾鎏辉] 词条 + 词条状态，攻击方 双攻 1000（毁灭伤害便于手算）。"""
    owner = make_unit(0, 1, 0, hp=owner_hp, job=24, plugins=[ENTRY_ID])
    owner["panel"]["超物攻"] = owner_attack
    units = [owner]
    if ally:
        units.append(make_unit(0, 2, 1, hp=50000, job=22))
    units.append(make_unit(1, 9, 0, hp=10 ** 6, pa=1000))
    engine = _engine(lib, units)
    engine.add_status("0:1", Status("龙盾鎏辉", "测试", tags=("灵初", "正面")), "测试")
    return engine


def _shield_events(engine):
    return [event for event in engine.log if event.get("type") == "灵盾"]


def test_destroy_event_triggers_transform_immediately(lib):
    """① destroy_rate 当场触发变身 + 200% 回血 + 全队 350% 灵盾，不再等下一次受击。

    变异：把 destroy() 里的 `fire("受到毁灭伤害")` 删掉（或把本词条改回 value_from_destroy），
    累计停在 1900%，本测试变红。
    """
    engine = _entry_engine(lib)
    for _ in range(19):
        engine.strike("1:9", "0:1", 1.0, "测试")
    assert engine.counter("0:1", VIGOUR_COUNTER) == 1900
    assert not engine.statuses.has("0:1", SHIELD_STATUS)
    owner = engine.units["0:1"]
    owner.hp = owner.max_hp // 2                     # 留出回血空间：200% 基础生命会被上限截断
    before = len(_shield_events(engine))
    engine.destroy_rate("1:9", "0:1", 1.0, "测试")    # 技能倍率 100% ⇒ +100，毁灭当下跨过 2000
    assert engine.statuses.has("0:1", SHIELD_STATUS), "毁灭当下就该变身，不等到下一次受击"
    assert engine.units["0:1"].hp == engine.units["0:1"].max_hp, "回血 200% 基础生命（截到上限）"
    fresh = _shield_events(engine)[before:]
    assert {event["unit"] for event in fresh} == {"0:1", "0:2"}, "变身后给己阵全体均分 350% 灵盾"
    assert all(event["value"] > 0 for event in fresh), fresh
    assert len(engine.statuses.get_all("0:1", SHIELD_STATUS)) == 1
    assert engine.counter("0:1", VIGOUR_COUNTER) == 0, "触发后计数清零"


def test_destroy_event_uses_skill_multiplier_not_damage_ratio(lib):
    """② 倍率毁灭按 rate×100 累计，而不是「实际伤害 ÷ 受击方双攻 ×100」。

    受击方双攻 1000、技能倍率 200% ⇒ 实际伤害 2000；再给受击方 50% 最终减伤 ⇒ 实际伤害 1000。
    按倍率记 200%，按伤害折算只会记 100%。变异：把 value_from_destroy_event 分支改成
    delta += 实际伤害/双攻（或改回 value_from_destroy），本测试变红。
    """
    engine = _entry_engine(lib, owner_attack=1000)
    engine.add_final_down("0:1", 0.5, "测试")
    engine.destroy_rate("1:9", "0:1", 2.0, "测试")
    assert engine.counter("0:1", VIGOUR_COUNTER) == 200
    # 对照：引擎给 value_from_destroy 记的仍是「实际伤害折算」（1000 / 1000 × 100 = 100）
    assert engine.destroy_points["0:1"]["total_pct"] == 100.0


def test_attack_and_destroy_share_single_transform(lib):
    """③ 攻击与毁灭共享唯一一次 per_battle:1 变身（group = 龙盾鎏辉变身）。

    先由纯攻击跨 2000% 变身；再用一次 2000% 的毁灭把池子重新打满——两个阈值触发器若各用各的
    额度（旧写法只在阈值触发器写 per_battle），这里会第二次变身（多一次 350% 灵盾）。
    """
    engine = _entry_engine(lib)
    for _ in range(20):                              # 20 × 100% ⇒ 第 20 击跨过 2000
        engine.strike("1:9", "0:1", 1.0, "测试")
    assert engine.statuses.has("0:1", SHIELD_STATUS)
    assert engine.counter("0:1", VIGOUR_COUNTER) == 0
    before = len(_shield_events(engine))
    engine.destroy_rate("1:9", "0:1", 20.0, "测试")    # 再攒满 2000%
    assert engine.counter("0:1", VIGOUR_COUNTER) == 2000
    assert len(_shield_events(engine)) == before, "整场只有一次即时变身，不再发灵盾"
    assert len(engine.statuses.get_all("0:1", SHIELD_STATUS)) == 1


def test_destroy_does_not_fire_hit_after_307616_zero_regression(lib):
    """④ 红线：destroy() 仍然不发「受击后」；307616 的 value_from_destroy 行为一字不变。

    307616 的累计池只在「受击后」按增量补计（延到下一次受击后），所以毁灭当下累计必须还是 0；
    随后的 1 次 100% 攻击会把「毁灭的实际伤害折算 333.33%」与本次 100% 一起补上。
    """
    owner = make_unit(0, 1, 0, hp=10 ** 7, job=24, plugins=["英雄技:307616"])
    enemy = make_unit(1, 9, 0, hp=10 ** 6, pa=1000)
    engine = _engine(lib, [owner, enemy])
    engine.begin_round(1)                            # 大回合开始清零计数
    engine.destroy_rate("1:9", "0:1", 2.0, "测试")    # 2000 点 / 受击方双攻 600 ⇒ 333.33%
    assert engine.counter("0:1", "大回合内累计受到倍率") == 0, "毁灭不触发受击后"
    engine.strike("1:9", "0:1", 1.0, "测试")
    assert engine.counter("0:1", "大回合内累计受到倍率") == pytest.approx(100 + 2000 / 600 * 100)