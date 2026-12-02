"""Wave5 专项回归：法纳斯 6890/6898 通灵「气势最高且站位最后」候选池不含通灵师自身。

证据（2026-12-02 Wave5 靶点 3）：精灵试用 trial-30（2 人队 月影王 6913 slot 0 + 法纳斯 6898 slot 1）
的 20 条额外出手全部由月影王出手（20/20），法纳斯自己一次都没有；通灵瞬间两人气势并列 0，
原 tie-break（(vigour, slot//3, slot, uid) 降序）会取到站位更后的法纳斯自己。
改成「不含自身」后该场 0/20 -> 20/20，trial-30-fns+ng / trial-28-c / 28-d / trial-31-nocontract 逐条不变。
"""
from pathlib import Path

from aoqi_sim.engine import Engine
from aoqi_sim.plugins import is_registered_selector, load_dir, load_plugin, select
from tests.sim.simbuild import make_input, make_unit


ROOT = Path(__file__).resolve().parents[2]
OWN_SELECTOR = "己阵气势最高且站位最后1位"
EXCL_SELECTOR = "己阵气势最高且站位最后1位不含自身"


def engine(pid=None, extra=()):
    units = [make_unit(0, 1, 0, plugins=[pid] if pid else [])]
    units.extend(extra)
    units.append(make_unit(1, 9, 0, power_max=2000))
    eng = Engine(make_input(units), load_dir(str(ROOT / "plugins")), handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    return eng


def context(eng):
    return {"owner": eng.units["0:1"], "actor": eng.units["0:1"],
            "target": eng.units["1:9"], "team": 0, "statuses": eng.statuses}


def test_both_selectors_are_registered():
    assert is_registered_selector(OWN_SELECTOR)
    assert is_registered_selector(EXCL_SELECTOR)


def test_selector_excludes_owner_only_when_suffix_present():
    # 通灵瞬间两人气势并列 0；法纳斯（持有者）站在更后的格子 1
    eng = engine(extra=[make_unit(0, 2, 1)])
    ctx = context(eng)
    # 旧口径（无后缀）：并列时按 slot 降序取到持有者自己
    assert select(OWN_SELECTOR, {}, ctx, eng.units) == ["0:2"]
    # 新口径（不含自身）：候选池去掉持有者 0:1 -> 只剩 0:2
    assert select(EXCL_SELECTOR, {}, ctx, eng.units) == ["0:2"]
    # 持有者本身站在最后且在候选池里时，两者才会出现差异
    eng.units["0:1"].slot = 5
    eng.units["0:2"].slot = 0
    assert select(OWN_SELECTOR, {}, ctx, eng.units) == ["0:1"]
    assert select(EXCL_SELECTOR, {}, ctx, eng.units) == ["0:2"]


def test_selector_still_ranks_by_vigour_first():
    eng = engine(extra=[make_unit(0, 2, 1)])
    ctx = context(eng)
    eng.units["0:1"].slot = 5
    eng.units["0:2"].slot = 0
    eng.units["0:2"].vigour = 100
    # 气势最高的仍是队友：两个选择器都取 0:2
    assert select(OWN_SELECTOR, {}, ctx, eng.units) == ["0:2"]
    assert select(EXCL_SELECTOR, {}, ctx, eng.units) == ["0:2"]
    # 气势最高的换成持有者自己：只有旧口径会取到自己
    eng.units["0:1"].vigour = 150
    assert select(OWN_SELECTOR, {}, ctx, eng.units) == ["0:1"]
    assert select(EXCL_SELECTOR, {}, ctx, eng.units) == ["0:2"]


def test_selector_falls_back_to_empty_when_owner_is_the_only_candidate():
    eng = engine()
    ctx = context(eng)
    assert select(EXCL_SELECTOR, {}, ctx, eng.units) == []
    assert select(OWN_SELECTOR, {}, ctx, eng.units) == ["0:1"]


def test_fanas_plugin_uses_self_excluding_selector():
    data = load_plugin(__import__("json").load(
        open(str(ROOT / "plugins" / "spirits" / "S" / "6890-陨灭无生法纳斯.json"), encoding="utf-8")))
    trigger = data["triggers"][0]
    assert trigger["when"] == "通灵"
    assert trigger["target"] == EXCL_SELECTOR


def test_psychic_grants_link_to_ally_not_owner():
    eng = engine("精灵:6890:法纳斯", extra=[make_unit(0, 2, 1)])
    eng.units["0:1"].slot = 5
    owner = eng.units["0:1"]
    eng.fire("通灵", actor=owner)
    assert eng.statuses.has("0:2", "待发连携")
    assert not eng.statuses.has("0:1", "待发连携")

# ---------------------------------------------------------------- 靶点 1：立即出手回合 vs 额外完整回合的收魂口径

from aoqi_sim import psychic_runtime as PSY  # noqa: E402


class _Api:
    """最小 HandlerAPI 桩：`_is_immediate_turn` 只用 `_engine.queue.extra` 与 `_engine.current_turn_opener`。"""

    def __init__(self, extra_flag, opener):
        class _Queue:
            extra = extra_flag

        class _Engine:
            queue = _Queue()
            current_turn_opener = opener

        self._engine = _Engine()


def test_immediate_turn_flags_only_real_immediate_attacks():
    # 真正不算完整回合的立即出手回合：通灵「然后立刻出手1次」、[抢占先机]
    assert PSY._is_immediate_turn(_Api(True, "通灵立即出手")) is True
    assert PSY._is_immediate_turn(_Api(True, "抢占先机")) is True
    # 额外完整回合：仍然要结算「己阵完整回合结束后」的收魂规则
    for opener in ("大回合初额外完整回合", "完整回合后额外完整回合", "大回合末额外完整回合",
                   "额外完整回合", "额外完整回合（战报）"):
        assert opener in PSY.EXTRA_FULL_TURN_OPENERS
        assert PSY._is_immediate_turn(_Api(True, opener)) is False
    # 不是 immediate 队列的常规回合一律不算立即回合
    assert PSY._is_immediate_turn(_Api(False, "regular")) is False
    # 没有 opener 记账时退回旧口径（只看 immediate 队列），保持向后兼容
    assert PSY._is_immediate_turn(_Api(True, None)) is True


def test_engine_records_turn_opener_for_extra_full_turn():
    u0 = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, pa=10, pd=0, md=0, speed=100)
    eng = Engine(make_input([u0, u1]), plugins={}, handlers={})
    eng.halt_on_end = False
    eng.begin()
    eng.grant_extra_turn(0, "0:1", "完整回合后", "通灵技 806898")
    eng.begin_turn(0, "0:1")
    assert eng.current_turn_opener == "完整回合后额外完整回合"
    assert PSY._is_immediate_turn(_Api(True, eng.current_turn_opener)) is False
    # 常规回合记成 regular
    eng.begin_turn(1, "1:2", opener="regular")
    assert eng.current_turn_opener == "regular"