# -*- coding: utf-8 -*-
"""7740 [灵初]霜冕极魄·冰灵王 与词条[霜冕极魄] 的专项回归（Tier 1 草案，真实引擎行为级断言）。

数据来源：output/lingchu.json 资源版本 20261203961480060 的原文（普通技 107740「冰封极域」/
超杀技 207740「永冬谕令」/ 英雄技 307740「霜冕圣辉」/ 神运技 927740「灵初冰灵王天命技」），
词条原文取自 battleconfig EntryConfigXML（「霜冕极魄」）。

本文件覆盖 7 组：

1. 插件与登记：两个插件都能通过 load_dir；register 的两条原文与 split_clauses 拆出的子句逐字一致；
   装配后 7740 无未建模子句与未建模词条。
2. 开战授词条：携带契约精灵时契约获得[霜冕极魄]并由 activate_on_gain 动态绑定词条插件；
   未携带契约时不发放、不报错。
3. 超杀回气：207740「若自身的契约精灵处于变身状态」——契约处于[龙形态]时给 1 次[回气储备]，
   未变身时不给；不改变 7740 自己的其它效果。
4. 词条触发：持有者（契约精灵）处于变身状态并出手后，敌阵**与自身同站位**的精灵获得[灵力枷锁]
   （持续 1 次出手），其他站位的敌人不挂；未变身时不挂。
5. 抵抗之力：目标有 264 点[抵抗之力]时消耗 264 点令该效果无效（状态不落地）。
6. 仅触发 1 次：per_battle=1，第二次出手不再挂[灵力枷锁]。
7. 反向：敌阵同站位没有存活精灵时安全跳过（不抛错、不误挂）。

数据只用 output/lingchu.json 的原文与合成单位；不读写仓库其他产物。
"""
import json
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
SPIRIT_ID = "精灵:7740:霜冕极魄冰灵王"
ENTRY_ID = "词条:霜冕极魄"
RECHARGE = "回气储备"
GRIP = "灵力枷锁"


@pytest.fixture(scope="module")
def lib():
    return load_dir(str(ROOT / "plugins"))


@pytest.fixture(scope="module")
def texts():
    """7740 的四个技能原文（数据文件不在库里时跳过依赖它的用例）。"""
    if not LINGCHU.exists():
        pytest.skip("没有 output/lingchu.json（数据文件不入库）")
    data = json.loads(LINGCHU.read_text(encoding="utf-8-sig"))
    spirit = next((item for item in data["spirits"] if item.get("race_id") == 7740), None)
    if spirit is None:
        pytest.skip("快照里没有 7740（数据文件版本不匹配）")
    return {item["category"]: item.get("desc") or "" for item in spirit["skills"]}


def _engine(lib, units):
    engine = Engine(make_input(units), lib, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def _battlefield(lib, contract=True, transformed=False, enemy_power=None):
    """7740（0:1） + 契约精灵（0:2） + 敌阵同站位（1:9）+ 异站位（1:8）。

    契约精灵占 1 号格，敌阵 1:9 也放 1 号格（同站位），1:8 放 4 号格（异站位）。
    """
    owner = make_unit(0, 1, 0, hp=100000, job=24, start_vigour=150, plugins=[SPIRIT_ID])
    units = [owner]
    if contract:
        units.append(make_unit(0, 2, 1, hp=50000, job=22,
                               relation={"kind": "契约", "owner": "0:1"}))
    same_slot = make_unit(1, 9, 1, hp=10 ** 6, pa=1000)
    if enemy_power is not None:
        same_slot["panel"]["抵抗之力"] = enemy_power
    units.append(same_slot)
    units.append(make_unit(1, 8, 4, hp=10 ** 6, pa=1000))
    engine = _engine(lib, units)
    if transformed and contract:
        engine.add_status("0:2", Status("龙形态", "测试", tags=("灵初", "正面")), "测试")
    return engine


def _act(engine, uid, kind="ultimate"):
    """单独执行一次出手（队列未启动时 remove 是 no-op，与 7722 的用例同一写法）。"""
    actor = engine.units[uid]
    engine.queue.remove(uid)
    return engine.execute(actor, kind, dict(engine.skill_for(actor, kind)))


# ================================================================ 1. 插件与登记
def test_plugins_load(lib):
    """两个插件都是「待验证」的 Tier 1 草案。"""
    for pid in (SPIRIT_ID, ENTRY_ID):
        assert pid in lib, pid
        assert lib[pid]["status"] == "待验证", pid


def test_register_texts_match_split_clauses(texts):
    """register 的两条原文必须与 clauses.py 拆出的子句逐字一致（否则装配匹配不上）。"""
    plugin = json.loads((ROOT / "plugins" / "spirits" / "S" / "7740-霜冕极魄冰灵王.json")
                        .read_text(encoding="utf-8-sig"))
    registered = [entry["text"] for entry in plugin["register"]]
    clauses = []
    for category in ("超杀技", "神运技"):
        clauses.extend(split_clauses(texts[category]))
    assert registered == [
        "若自身的契约精灵处于变身状态，则令其获得1次[回气储备]",
        "若携带契约精灵，则在进入战斗时，令契约精灵获得[霜冕极魄]",
    ]
    for text in registered:
        assert text in clauses, text


def test_assemble_has_no_unmodeled_clauses_or_entries(lib, texts):
    unit = {"uid": "0:7740", "race_id": 7740,
            "skills": {"normal": parse_skill(texts["普通技"]),
                       "ultimate": parse_skill(texts["超杀技"])}}
    entry_ids = {pid for pid in lib if pid.startswith(("词条:", "星神:", "星灵:", "元魂:"))}
    result = assemble_unit(unit, texts["神运技"], entry_ids, set(load_handlers()))
    assert result["clauses"] == []
    assert result["entries"] == []
    attached = [item if isinstance(item, str) else item["id"] for item in unit["plugins"]]
    assert SPIRIT_ID in attached


# ================================================================ 2. 开战授词条
def test_opening_grants_frost_entry_to_contract(lib):
    engine = _battlefield(lib)
    assert engine.statuses.has("0:2", "霜冕极魄")
    # activate_on_gain：词条插件动态绑定到获得者（契约精灵）身上
    assert any(plugin["id"] == ENTRY_ID and owner == "0:2"
               for plugin, _team, owner, _params in engine.bindings)


def test_opening_without_contract_grants_nothing(lib):
    engine = _battlefield(lib, contract=False)
    assert not engine.statuses.has("0:2", "霜冕极魄")
    assert all(plugin["id"] != ENTRY_ID for plugin, _team, _owner, _params in engine.bindings)


# ================================================================ 3. 超杀回气
def test_ultimate_grants_recharge_only_when_contract_transformed(lib):
    transformed = _battlefield(lib, transformed=True)
    _act(transformed, "0:1")
    assert transformed.statuses.has("0:2", RECHARGE)
    assert transformed.statuses.get("0:2", RECHARGE).charges == 1

    plain = _battlefield(lib)
    _act(plain, "0:1")
    assert not plain.statuses.has("0:2", RECHARGE), "契约精灵没处于变身状态时不给[回气储备]"


# ================================================================ 4-7. 词条[霜冕极魄]
def test_frost_entry_applies_grip_to_same_slot(lib):
    engine = _battlefield(lib, transformed=True)
    _act(engine, "0:2")
    grip = engine.statuses.get("1:9", GRIP)
    assert grip is not None, "敌阵与自身同站位（1 号格）应获得[灵力枷锁]"
    assert grip.duration == {"unit": "出手", "left": 1}
    assert not engine.statuses.has("1:8", GRIP), "4 号格的敌人不是同站位，不挂"


def test_frost_entry_skips_when_not_transformed(lib):
    engine = _battlefield(lib, transformed=False)
    _act(engine, "0:2")
    assert not engine.statuses.has("1:9", GRIP)


def test_frost_entry_can_be_resisted_with_264_power(lib):
    engine = _battlefield(lib, transformed=True, enemy_power=264)
    assert engine.powers[("1:9", "抵抗之力")] == 264
    _act(engine, "0:2")
    assert not engine.statuses.has("1:9", GRIP), "消耗 264 点[抵抗之力]令该效果无效"
    assert engine.powers[("1:9", "抵抗之力")] == 0

    poor = _battlefield(lib, transformed=True, enemy_power=263)
    _act(poor, "0:2")
    assert poor.statuses.has("1:9", GRIP), "付不起 264 点时效果落地"
    assert poor.powers[("1:9", "抵抗之力")] == 263, "付不起时不扣点"


def test_frost_entry_triggers_once_per_battle(lib):
    engine = _battlefield(lib, transformed=True)
    _act(engine, "0:2")
    _act(engine, "0:2")
    events = [event for event in engine.log
              if event.get("type") == "状态" and event.get("name") == GRIP]
    assert len(events) == 1, "仅触发1次（per_battle=1）"


def test_frost_entry_without_same_slot_enemy_does_not_consume_quota(lib):
    """敌阵同站位没有存活精灵：触发器不结算、不抛错，也**不消耗** per_battle:1 的唯一次数额度。

    这是词条 note 里第 ② 条待核验假设：本轮按引擎统一口径（需要目标但没有目标 ⇒ 整条不执行、
    不扣额度）实现并锁定；若日后取证认为「空站位也照样消耗」，改的是本用例与 note。
    """
    owner = make_unit(0, 1, 0, hp=100000, job=24, plugins=[SPIRIT_ID])
    contract = make_unit(0, 2, 1, hp=50000, job=22, relation={"kind": "契约", "owner": "0:1"})
    far = make_unit(1, 9, 4, hp=10 ** 6, pa=1000)
    engine = _engine(lib, [owner, contract, far])
    engine.add_status("0:2", Status("龙形态", "测试", tags=("灵初", "正面")), "测试")
    _act(engine, "0:2")                       # 同站位（1 号格）没有敌人
    assert not engine.statuses.has("1:9", GRIP)
    assert not any("霜冕极魄" in (item.get("message") or "") for item in engine.unsupported_list)
    engine.units["1:9"].slot = 1              # 把敌人挪到同站位
    _act(engine, "0:2")
    assert engine.statuses.has("1:9", GRIP), "上一次没消耗额度，这次应能挂上"
