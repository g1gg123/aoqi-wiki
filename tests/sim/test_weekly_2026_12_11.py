# -*- coding: utf-8 -*-
"""2026-12-11 周五更新：7744 离阳龙魄·敖九（Tier 2 草案）/ 7748 凛矢天骥·帝释天（Tier 1）专项回归。

数据来源：output/lingchu.json 资源版本 20261210104569650（7744: 107744/207744/927744；
7748: 107748/207748/307748/507748/927748），词条原文取自 battleconfig EntryConfigXML
（「爆破转化」「离阳龙魄」本周新增；「龙魄灵力」无词条行、由技能与离阳龙魄反推）。
全部插件 status=待验证（7744 为 Tier 2 草案：引擎行为按现行原语锁定，3 个高危歧义点
见各词条插件 note，待后续定向真机核验）。
"""
import json
from pathlib import Path

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import load_handlers
from aoqi_sim.heroes import HERO_PLUGINS
from aoqi_sim.inputs import ELEMENT_PLUGIN_SKILLS, ELEMENT_SKILLS
from aoqi_sim.plugins import load_dir
from aoqi_sim.skills import parse_skill, split_clauses
from aoqi_sim.status import TRANSFORMED_STATUSES, Status
from tests.sim.simbuild import make_input, make_unit

ROOT = Path(__file__).resolve().parent.parent.parent
LINGCHU = ROOT / "output" / "lingchu.json"
SPIRIT_7744 = "精灵:7744:离阳龙魄敖九"
SPIRIT_7748 = "精灵:7748:凛矢天骥帝释天"
ENTRY_BLAST = "词条:爆破转化"
ENTRY_LIYANG = "词条:离阳龙魄"
ENTRY_POWER = "词条:龙魄灵力"
ELEMENT_507748 = "元素技:507748"


@pytest.fixture(scope="module")
def lib():
    return load_dir(str(ROOT / "plugins"))


@pytest.fixture(scope="module")
def spirits():
    if not LINGCHU.exists():
        pytest.skip("没有 output/lingchu.json（数据文件不入库）")
    data = json.loads(LINGCHU.read_text(encoding="utf-8-sig"))
    return {item["race_id"]: item for item in data["spirits"]}


def _skill_texts(spirits, race_id):
    spirit = spirits.get(race_id)
    if spirit is None:
        pytest.skip("快照里没有 %s（版本不匹配）" % race_id)
    return {item["category"]: item.get("desc") or "" for item in spirit["skills"]}


def _entry_ids(lib):
    return {pid for pid in lib if pid.startswith(("词条:", "星神:", "星灵:", "元魂:"))}


def _assembled_unit(lib, spirits, race_id, fid, slot=0, hp=4000000, pa=600, ma=100000,
                    vigour=150, **panel):
    """用真实技能原文 parse_skill + assemble_unit 装配出可喂 Engine 的单位。"""
    texts = _skill_texts(spirits, race_id)
    # parse_skill 给 {attack, clauses}，Engine 的技能合同要拍平后的 {id, multiplier, ...}
    skills = {}
    for kind, category in (("normal", "普通技"), ("ultimate", "超杀技")):
        parsed = parse_skill(texts[category])
        entry = dict(parsed["attack"])
        entry["id"] = int([i for i in spirits[race_id]["skills"]
                            if i["category"] == category][0]["skill_id"])
        entry["clauses"] = parsed["clauses"]
        skills[kind] = entry
    unit = make_unit(0, fid, slot, hp=hp, pa=pa, ma=ma, pd=100, md=100, speed=100,
                     start_vigour=vigour, job=24)
    unit["race_id"] = race_id
    unit["skills"] = skills
    for key, value in panel.items():
        unit["panel"][key] = value
    result = assemble_unit(unit, texts["神运技"], _entry_ids(lib), set(load_handlers()))
    assert result["clauses"] == [] and result["entries"] == [], (race_id, result)
    return unit


def _engine(lib, units, pre=None):
    engine = Engine(make_input(units), lib, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    if pre is not None:
        pre(engine)
    engine.begin()
    return engine


def _act(engine, uid, kind="ultimate"):
    actor = engine.units[uid]
    engine.queue.remove(uid)
    return engine.execute(actor, kind, dict(engine.skill_for(actor, kind)))


def _grant_power(engine, uid):
    engine.add_status(uid, Status("龙尊权能", "测试", tags=("灵初", "正面")), "测试")


# ================================================================ 1. 注册与装配
def test_new_plugins_registered(lib):
    for pid in (SPIRIT_7744, SPIRIT_7748, ENTRY_BLAST, ENTRY_POWER, ELEMENT_507748):
        assert pid in lib, pid
        assert lib[pid]["status"] == "待验证", pid
    assert lib[ENTRY_LIYANG]["status"] == "实战验证", "离阳龙魄已由 12-11 真机升级"
    assert 307748 in HERO_PLUGINS
    assert HERO_PLUGINS[307748]["status"] == "待验证"
    assert 507748 in ELEMENT_PLUGIN_SKILLS
    assert ELEMENT_SKILLS[507748]["element"] == "22"
    assert "爆破形态" in TRANSFORMED_STATUSES


def test_hero_requires_element_gate():
    requires = HERO_PLUGINS[307748]["hero"]["requires"]
    assert requires == {"element_count_gte": {"elements": ["22", "27"], "n": 5}}


def test_register_texts_match_split_clauses(spirits):
    cases = [
        (7744, "plugins/spirits/SP/7744-离阳龙魄敖九.json",
         ["爆破形态：攻击1位精灵，造成400%攻击伤害",
          "若自身有[龙尊权能]状态，则变身为爆破形态，获得1次[爆破转化]、8点[龙魄灵力]",
          "爆破形态：攻击1位精灵，造成800%攻击伤害",
          "出手后，获得1次[爆破转化]、4点[龙魄灵力]",
          "若自身有[龙尊权能]状态，则获得[受伤降低·30%]、[离阳龙魄]",
          "出手后，获得2点[龙魄灵力]"]),
        (7748, "plugins/spirits/SS/7748-凛矢天骥帝释天.json",
         ["出手后，获得1次[连携]与1次[回气储备]（上述所有效果无法被变身精灵使用）",
          "受到攻击前或出手后，若自身未处于变身状态，则变身为敌阵同横排最后1位精灵"]),
    ]
    for race_id, rel, expected in cases:
        plugin = json.loads((ROOT / rel).read_text(encoding="utf-8-sig"))
        registered = [e["text"] for e in plugin["register"]]
        assert registered == expected, rel
        clauses = []
        for text in _skill_texts(spirits, race_id).values():
            clauses.extend(split_clauses(text))
        for text in registered:
            assert text in clauses, text


def test_assemble_zero_unmodeled(lib, spirits):
    for race_id in (7744, 7748):
        _assembled_unit(lib, spirits, race_id, race_id)  # 内部已断言 clauses/entries 为空


def test_block_power_by_break_rate(lib, spirits):
    """破击率×660 格挡子句经 clauses 新正则自动翻译。"""
    unit = _assembled_unit(lib, spirits, 7744, 7744, 破击率=0.5)
    attached = [p if isinstance(p, str) else p["id"] for p in unit["plugins"]]
    assert "子句:7744:legend:3" in attached
    sub = next(p for p in unit["plugins"] if isinstance(p, dict) and p["id"] == "子句:7744:legend:3")
    effects = sub["plugin"]["triggers"][0]["do"]
    assert effects[0]["effect"] == "改计数" and effects[0]["name"] == "格挡之力"
    assert effects[0]["panel_value"] == {"stat": "破击率", "factor": 660}
    dummy = make_unit(1, 99, 4, hp=10 ** 7, pa=1, ma=1, pd=0, md=0)
    engine = _engine(lib, [unit, dummy])
    assert engine.counter("0:7744", "格挡之力") == 330


# ================================================================ 2. 7744 开战与计数
def _field_7744(lib, spirits, power=False, enemies=(), break_rate=0.0, extra_units=()):
    owner = _assembled_unit(lib, spirits, 7744, 7744, 破击率=break_rate)
    if not power:
        # 引擎 begin 按「龙尊」标签自动发[龙尊权能]，无权能场需先摘掉龙尊标签
        owner["tags"] = [t for t in owner.get("tags", []) if t != "龙尊"]
    foes = list(enemies) or [make_unit(1, 99, 4, hp=10 ** 7, pa=1, ma=1, pd=0, md=0)]
    units = [owner] + foes + list(extra_units)
    pre = (lambda e: _grant_power(e, "0:7744")) if power else None
    return _engine(lib, units, pre=pre)


def test_opening_without_power_no_liyang(lib, spirits):
    engine = _field_7744(lib, spirits, power=False)
    assert not engine.statuses.has("0:7744", "离阳龙魄")
    assert len(engine.statuses.get_all("0:7744", "受伤降低")) == 1


def test_opening_with_power_grants_liyang_and_second_reduction(lib, spirits):
    engine = _field_7744(lib, spirits, power=True)
    assert engine.statuses.has("0:7744", "离阳龙魄")
    assert any(p["id"] == ENTRY_LIYANG and owner == "0:7744"
               for p, _t, owner, _params in engine.bindings)
    assert len(engine.statuses.get_all("0:7744", "受伤降低")) == 2


def test_normal_attack_gains_two_power(lib, spirits):
    enemy = make_unit(1, 1, 0, hp=10 ** 7, pa=1, ma=1, pd=0, md=0)
    engine = _field_7744(lib, spirits, enemies=[enemy])
    _act(engine, "0:7744", "normal")
    assert engine.counter("0:7744", "龙魄灵力") == 2


# ================================================================ 3. 7744 超杀入场与爆破转化
def _entered_blast(lib, spirits, extra_enemies=()):
    enemy = make_unit(1, 1, 0, hp=10 ** 7, pa=1, ma=1, pd=0, md=0)
    engine = _field_7744(lib, spirits, power=True, enemies=[enemy] + list(extra_enemies))
    _act(engine, "0:7744", "ultimate")
    return engine


def test_ultimate_enters_blast_form_and_converts(lib, spirits):
    engine = _entered_blast(lib, spirits)
    assert engine.statuses.has("0:7744", "爆破形态")
    assert engine.counter("0:7744", "龙魄灵力") == 8
    full = engine.statuses.get_all("0:7744", "全伤提升")
    assert [s.params.get("value") for s in full] == [3000.0]
    assert engine.statuses.get_all("0:7744", "受伤降低") == [], "2026-12-11 真机：爆破转化整清两份受伤降低（0%档）"


def test_blast_ultimate_adds_power_and_charge_without_reconvert(lib, spirits):
    engine = _entered_blast(lib, spirits)
    skill = dict(engine.skill_for(engine.units["0:7744"], "ultimate"))
    assert skill["id"] == 207745, "形态下超杀号经 form_skill_offset 切换"
    _act(engine, "0:7744", "ultimate")
    assert engine.counter("0:7744", "龙魄灵力") == 12
    blast = engine.statuses.get("0:7744", "爆破转化")
    assert blast is not None and blast.charges == 2
    full = engine.statuses.get_all("0:7744", "全伤提升")
    assert len(full) == 1 and full[0].stacks == 2, "形态出手前再获得1次转化，全伤叠至2层"
    assert engine.statuses.get_all("0:7744", "受伤降低") == []


def test_blast_normal_damage_doubles_via_approx(lib, spirits):
    """形态倍率近似：出手前[伤害提升·100%]使普攻等效 400%（普通 200% 的 2 倍）。"""
    plain_enemy = make_unit(1, 1, 0, hp=10 ** 7, pa=1, ma=1, pd=0, md=0)
    plain = _field_7744(lib, spirits, enemies=[plain_enemy])
    _act(plain, "0:7744", "normal")
    plain_dmg = 10 ** 7 - plain.units["1:1"].hp
    engine = _entered_blast(lib, spirits)
    before = engine.units["1:1"].hp
    _act(engine, "0:7744", "normal")
    blast_skill = engine.skill_for(engine.units["0:7744"], "normal")
    assert blast_skill["id"] == 107745
    blast_dmg = before - engine.units["1:1"].hp
    # 构成（模型）：核心 200%×100000×(1+伤害提升100%)=400000 + 全伤提升3000两份(入场+出手前)按200×6000=1200000
    assert blast_dmg == 2 * plain_dmg + 200 * 6000, (plain_dmg, blast_dmg)


# ================================================================ 4. 7744 离阳龙魄回合结束结算
def test_liyang_enemy_round_end_gains_with_cap_and_alive_gate(lib, spirits):
    engine = _entered_blast(lib, spirits)
    engine.add_counter("0:7744", "龙魄灵力", -engine.counter("0:7744", "龙魄灵力"), "测试清零")
    for _ in range(9):
        engine.fire("完整回合结束后", event_team=1)
    assert engine.counter("0:7744", "龙魄灵力") == 8, "每大回合上限 8 次"
    engine.units["0:7744"].hp = 0
    engine.fire("完整回合结束后", event_team=1)
    assert engine.counter("0:7744", "龙魄灵力") == 8, "阵亡不触发敌阵 +1 支"


def test_liyang_own_round_end_destroy_last_two(lib, spirits):
    back = make_unit(1, 8, 8, hp=10 ** 7, pa=1, ma=1, pd=0, md=0)
    mid = make_unit(1, 3, 3, hp=10 ** 7, pa=1, ma=1, pd=0, md=0)
    engine = _entered_blast(lib, spirits, extra_enemies=[back, mid])
    # 此时敌阵存活共 3 只：1:1（slot 0，入场超杀已打过它）、1:3（slot 3）、1:8（slot 8）
    engine.add_counter("0:7744", "龙魄灵力", -3, "测试置数")  # 8 -> 5
    hp_before = {uid: engine.units[uid].hp for uid in ("1:1", "1:3", "1:8")}
    engine.fire("完整回合结束后", event_team=0)
    assert engine.counter("0:7744", "龙魄灵力") == 0, "2026-12-11 真机：毁灭全耗清零（非消耗4点）"
    expected = 3 * 100000 + 300 * 3000  # rate 3.0×双攻最大值（超魔攻100000）+ 300%×在身全伤提升·3000（破击率 0）
    assert hp_before["1:8"] - engine.units["1:8"].hp == expected
    assert hp_before["1:3"] - engine.units["1:3"].hp == expected
    assert engine.units["1:1"].hp == hp_before["1:1"], "站位最前者不在最后2位之列"
    assert engine.statuses.has("0:7744", "爆破形态"), "足量消耗后保持爆破形态"


def test_liyang_own_round_end_insufficient_restores(lib, spirits):
    engine = _entered_blast(lib, spirits)
    engine.add_counter("0:7744", "龙魄灵力", -6, "测试置数")  # 8 -> 2，不足 4
    engine.fire("完整回合结束后", event_team=0)
    assert not engine.statuses.has("0:7744", "爆破形态")
    assert not engine.statuses.has("0:7744", "爆破转化")
    assert engine.statuses.get_all("0:7744", "全伤提升") == []
    red = engine.statuses.get_all("0:7744", "受伤降低")
    assert len(red) == 1 and red[0].stacks == 2, "解除恢复两份受伤降低（同源叠层），与整清对称"
    assert engine.counter("0:7744", "龙魄灵力") == 2, "不足支不扣计数"


# ================================================================ 5. 7748 变身与超杀
def _field_7748(lib, spirits, enemies=(), self_slot=0, hp=10 ** 7, extra_units=()):
    owner = _assembled_unit(lib, spirits, 7748, 7748, slot=self_slot, hp=hp, pa=100000, ma=600)
    return _engine(lib, [owner] + list(enemies) + list(extra_units))


def _row_enemies():
    return [make_unit(1, 10, 0, hp=10 ** 7, pa=1, ma=1, pd=0, md=0),
            make_unit(1, 11, 3, hp=10 ** 7, pa=1, ma=1, pd=0, md=0),
            make_unit(1, 12, 6, hp=10 ** 7, pa=1, ma=1, pd=0, md=0),
            make_unit(1, 13, 1, hp=10 ** 7, pa=1, ma=1, pd=0, md=0)]


def test_7748_after_action_transforms_to_same_row_last(lib, spirits):
    engine = _field_7748(lib, spirits, enemies=_row_enemies())
    _act(engine, "0:7748", "normal")
    morph = engine.statuses.get("0:7748", "变身")
    assert morph is not None, "出手后应变身"
    assert morph.params.get("source") == "1:12", "同横排（slot%3==0）纵深最大者"


def test_7748_before_hit_transforms(lib, spirits):
    enemy = make_unit(1, 12, 6, hp=10 ** 7, pa=1, ma=1, pd=0, md=0)
    engine = _field_7748(lib, spirits, enemies=[enemy])
    _act(engine, "1:12", "normal")
    morph = engine.statuses.get("0:7748", "变身")
    assert morph is not None and morph.params.get("source") == "1:12"


def test_7748_ultimate_unmorphed_grants_link_and_recharge(lib, spirits):
    engine = _field_7748(lib, spirits, enemies=_row_enemies())
    _act(engine, "0:7748", "ultimate")
    recharge = engine.statuses.get("0:7748", "回气储备")
    assert recharge is not None and recharge.charges == 1
    assert any("连携" in str(event) for event in engine.log), "超杀后应触发自身连携"


def test_7748_ultimate_morphed_guarded_and_no_retransform(lib, spirits):
    engine = _field_7748(lib, spirits, enemies=_row_enemies())
    _act(engine, "0:7748", "normal")  # 先变身为 1:12
    assert engine.statuses.has("0:7748", "变身")
    _act(engine, "0:7748", "ultimate")  # 变身后超杀：来源技能，不走本精灵子句
    assert not engine.statuses.has("0:7748", "回气储备"), "无法被变身精灵使用"
    morph = engine.statuses.get("0:7748", "变身")
    assert morph is not None and morph.params.get("source") == "1:12", "不重复变身、不换源"


# ================================================================ 6. 英雄技 307748
def _hero_field(lib, spirits):
    owner = _assembled_unit(lib, spirits, 7748, 7748, pa=1000, ma=1000)
    owner["plugins"] = list(owner["plugins"]) + ["英雄技:307748"]
    mate = make_unit(0, 2, 3, hp=10 ** 6, pa=1, ma=1, pd=0, md=0)
    plain = make_unit(0, 3, 6, hp=10 ** 6, pa=1, ma=1, pd=0, md=0)
    enemy = make_unit(1, 1, 4, hp=10 ** 7, pa=1, ma=1, pd=0, md=0)
    engine = _engine(lib, [owner, mate, plain, enemy])
    engine.add_status("0:2", Status("龙形态", "测试", tags=("灵初", "正面")), "测试")
    engine.begin_round(1)  # begin() 只发开战；首个大回合开始在 run 循环里由 begin_round 发
    return engine


def test_hero_first_action_recharge_only_for_transformed(lib, spirits):
    engine = _hero_field(lib, spirits)
    assert engine.statuses.has("0:2", "凌霄御骥·待发")
    _act(engine, "0:2", "normal")
    recharge = engine.statuses.get("0:2", "回气储备")
    assert recharge is not None and recharge.charges == 1
    assert engine.statuses.get_all("0:2", "全伤提升") == [], "首次出手前只给回气"
    _act(engine, "0:3", "normal")
    assert not engine.statuses.has("0:3", "回气储备"), "非变身精灵不触发"


def _state_gain_events(engine, uid, name):
    return [e for e in engine.log if e.get("type") == "状态" and e.get("name") == name
            and e.get("unit") == uid]


def test_hero_second_action_full_damage_and_next_round_reset(lib, spirits):
    engine = _hero_field(lib, spirits)
    _act(engine, "0:2", "normal")
    assert _state_gain_events(engine, "0:2", "全伤提升") == []
    _act(engine, "0:2", "normal")
    # [全伤提升·3000] 持续 1 次完整出手，本次 execute 结束即被回收，故按获得日志断言
    assert len(_state_gain_events(engine, "0:2", "全伤提升")) == 1, "后续出手前给全伤提升·3000"
    assert engine.statuses.get("0:2", "回气储备").charges == 1
    engine.end_round()  # 大回合结束 tick：凌霄御骥·后续（大回合 left=1）在此到期
    engine.begin_round(2)
    _act(engine, "0:2", "normal")
    assert engine.statuses.get("0:2", "回气储备").charges == 2, "次大回合首次重新给回气"
    assert len(_state_gain_events(engine, "0:2", "全伤提升")) == 1, "次大回合首次不给全伤"


# ================================================================ 7. 元素技 507748
def test_element_507748_mounts_and_grants_water_only(lib, spirits):
    from aoqi_sim.inputs import _mount_element_plugins
    caster = _assembled_unit(lib, spirits, 7748, 7748, slot=0)
    water = make_unit(0, 2, 3, hp=10 ** 5, element="22")
    other = make_unit(0, 3, 6, hp=10 ** 5, element="28")
    raw_units = [{"uid": "0:7748", "team": 0, "element": "27", "plugins": []},
                 {"uid": "0:2", "team": 0, "element": "22", "plugins": []},
                 {"uid": "0:3", "team": 0, "element": "28", "plugins": []}]
    warnings = []
    _mount_element_plugins({}, raw_units,
                           [{"skill_id": 507748, "team": 0, "caster_uid": "0:7748", "target_uid": "0:2"}],
                           warnings)
    assert any((p if isinstance(p, str) else p.get("id")) == ELEMENT_507748
               for p in raw_units[0]["plugins"]), warnings
    caster["plugins"] = list(caster["plugins"]) + [{"id": ELEMENT_507748, "params": {"caster": "0:7748"}}]
    dummy = make_unit(1, 99, 4, hp=10 ** 7, pa=1, ma=1, pd=0, md=0)
    engine = _engine(lib, [caster, water, other, dummy])
    assert engine.statuses.has("0:2", "元素活化"), "己阵神水精灵开战获得元素活化"
    assert not engine.statuses.has("0:3", "元素活化")
