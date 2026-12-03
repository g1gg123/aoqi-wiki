# -*- coding: utf-8 -*-
"""Stage 4.1 · `xzdl` 三级代理兜底（Wave 11B）的单元测试。

口径与依据：`docs/research/2026-12-02-Wave3-Stage4输入卫生与门禁清零报告.md` §1.6 的
「可选后续」——仅在 `dictionary_power_max` 返回 `None` 时才用 `zdl` 兜底，且必须显式标注来源。

四级优先级（本文件逐条覆盖）：

1. 显式 `xzdl` / `power_max`（实采或输入配置）→ 原样保留；
2. 图鉴模板 2 计算 → `{"kind": "图鉴模板2", "parts": …}`；
3. `zdl` 代理（1、2 都拿不到时）→ `{"kind": "zdl代理", "proxy": …}`；
4. 全无 → 保持 `None`（绝不臆造）。

全部用合成 src 与合成单位，不联网、不读 cache/、output/、capture/、data/。
"""
import copy

import pytest

from aoqi_client.panel import GIFT_GRADE
from aoqi_sim import power_max

RACE = 7664
ZDL_ONLY_RACE = 7712                                     # 图鉴里没有配方：算不出，只能走 zdl 兜底
GIFT_NAMES = ["生命", "物攻", "物防", "魔攻", "魔防", "超攻", "超防", "速度",
              "超物攻", "超物防", "超魔攻", "超魔防"]


class _Call:
    """替身：官方资源里 `Call` 对象的 `.args`（源兽神觉方案表只用到这一项）。"""

    def __init__(self, args):
        self.args = args


class _Cfg:
    """替身：养成配置只用到星轮表 `cfg.astrolabe`。"""

    def __init__(self, astrolabe):
        self.astrolabe = astrolabe


def _plan(values, index):
    entries = []
    for level in sorted(values):
        args = [level, [0, 0, 0, 0, 0, 0], 0, 0, 0, 0, 0]
        args[index] = values[level]
        entries.append(_Call(args))
    return _Call([1, 1, entries])


def _recipe(level="120", grades="1#1#1#1#1#1#1#1#2#1#1#1", stars="51,54", wildcard="91",
            badge="611:7#413:1|612:7#414:0", astrolabe="0:1:0|1:1:1#350:1:1|493:1:1",
            sacred="1057#1#5"):
    row = [""] * 16
    row[0] = level
    row[1] = grades
    row[5] = stars
    row[6] = wildcard
    row[10] = badge
    row[12] = astrolabe
    row[14] = sacred
    return row


def _tables():
    return {"basic": {RACE: 20000},
            "stargod": {51: {6: 350, 8: 500}, 54: {6: 350, 8: 500}, 91: {6: 350, 8: 500}},
            "badge": {611: {1: 120, 7: 1400}, 612: {1: 120, 7: 1400}},
            "badge_head": {413: 200, 414: 200},
            "star_plans": {"1": _plan({1: 600, 8: 4800}, 2)},
            "stage_plans": {"5": _plan({1: 300, 6: 1800}, 3)},
            "notes": []}


def _src(**overrides):
    src = {"power_tables": _tables(),
           "ideals": {"PET_CONFIGS": {str(RACE): _recipe()}},
           "gift_names": list(GIFT_NAMES),
           "dictionary": {str(RACE): {"raceId": RACE, "job": "26-22", "stargodSlotMaxLevel": 8}},
           "base": {RACE: {"growth": 1.5, "stats": {"超物攻种族": 21829, "超魔攻种族": 0}}},
           "cfg": _Cfg({"0": {"battle_power": 700}, "1": {"battle_power": 210},
                        "350": {"battle_power": 190}, "493": {"battle_power": 400}}),
           "job_types": {"26": {"nm": "物理神召唤师", "type": "3"},
                         "22": {"nm": "物理神攻", "type": "3"}}}
    src.update(overrides)
    return src


def _dictionary_value():
    """图鉴口径的期望值：直接用被测函数算一次（保证与实现同源，不手抄魔法数）。"""
    return power_max.dictionary_power_max(_src(), RACE)[0]


# ---------------------------------------------------------------- 第 1 级：显式 xzdl

@pytest.mark.parametrize("power", [32688, 1, 30000.0])
def test_level1_explicit_power_max_is_never_overwritten(power):
    """显式 xzdl / power_max（数值，含浮点）原样保留，连来源都不写。"""
    unit = {"uid": "1:100", "race_id": RACE, "power_max": power}
    original = copy.deepcopy(unit)
    power_max.fill_power_max(_src(), [unit])
    assert unit["power_max"] == original["power_max"]
    assert "power_max_source" not in unit


def test_level1_non_numeric_string_is_treated_as_missing():
    """非数值字符串不算显式来源（与 `_number` 既有口径、test_power_max.py 一致）。

    实采路径（`inputs.from_report` / `_roster_unit`）已经用 `inputs._number` 把 `xzdl`、`zdl`
    转成数值，所以这里只验证「写法异常的字符串不冒充第 1 级」这一既有语义没被本轮改动打破。
    """
    unit = {"uid": "1:100", "race_id": RACE, "power_max": "31000"}
    power_max.fill_power_max(_src(), [unit])
    assert unit["power_max"] == _dictionary_value()
    assert unit["power_max_source"]["kind"] == "图鉴模板2"


def test_level1_wins_over_zdl_and_dictionary():
    """三级同时可用时只取第 1 级：既不算图鉴、也不用 zdl。"""
    unit = {"uid": "1:100", "race_id": RACE, "power_max": 12345, "zdl": 34038}
    calls = []
    real = power_max._compute

    def counting(src, race_id):
        calls.append(race_id)
        return real(src, race_id)

    import types
    patch = types.SimpleNamespace()
    old = power_max._compute
    power_max._compute = counting
    try:
        power_max.fill_power_max(_src(), [unit])
    finally:
        power_max._compute = old
    assert unit["power_max"] == 12345
    assert "power_max_source" not in unit
    assert calls == []                                       # 已有值：连图鉴都不查


# ---------------------------------------------------------------- 第 2 级：图鉴模板 2

def test_level2_dictionary_value_keeps_kind_and_parts():
    """图鉴可算时优先图鉴，与既有 `{"kind": "图鉴模板2"}` 元数据完全一致。"""
    unit = {"uid": "1:100", "race_id": RACE, "zdl": 34038}
    summary = power_max.fill_power_max(_src(), [unit])
    assert unit["power_max"] == _dictionary_value()
    assert unit["power_max_source"]["kind"] == "图鉴模板2"
    assert unit["power_max_source"]["parts"]["level"] > 0
    assert "proxy" not in unit["power_max_source"]
    assert summary["1:100"]["reason"] is None


# ---------------------------------------------------------------- 第 3 级：zdl 代理

def test_level3_zdl_fallback_when_dictionary_cannot_compute():
    """图鉴算不出（没有配方）且有正整数 zdl → 回填并显式标注 `zdl代理`。"""
    unit = {"uid": "1:200", "race_id": ZDL_ONLY_RACE, "zdl": 34038}
    summary = power_max.fill_power_max(_src(), [unit])
    assert unit["power_max"] == 34038
    source = unit["power_max_source"]
    assert source["kind"] == "zdl代理"
    assert source["proxy"] == 34038
    assert source["reason"] is None
    assert "zdl" in source["note"]
    # 明细与图鉴口径同结构：template / parts / reason 不缺席，图鉴分项全 0
    detail = summary["1:200"]
    assert detail["template"] == 2
    assert set(detail["parts"]) == {"level", "stargod", "badge", "astrolabe", "sacred"}
    assert all(value == 0 for value in detail["parts"].values())
    assert detail["proxy"] == 34038


def test_level3_reads_raw_zdl_and_nested_record_shape():
    """抓包 `cl[]` 形状（`raw.zdl`）与单位顶层 `zdl` 都认，顶层优先。"""
    nested = {"uid": "1:201", "race_id": ZDL_ONLY_RACE, "raw": {"zdl": 31000}}
    power_max.fill_power_max(_src(), [nested])
    assert nested["power_max"] == 31000
    assert nested["power_max_source"]["kind"] == "zdl代理"

    both = {"uid": "1:202", "race_id": ZDL_ONLY_RACE, "zdl": 32000, "raw": {"zdl": 31000}}
    power_max.fill_power_max(_src(), [both])
    assert both["power_max"] == 32000                        # 顶层（对齐后的单位字段）优先


def test_level3_works_without_power_tables():
    """官方图鉴表不可用时，只要单位有 zdl 也应该兜底（不退回 None）。"""
    unit = {"uid": "1:203", "race_id": RACE, "zdl": 30000}
    power_max.fill_power_max(_src(power_tables=None), [unit])
    assert unit["power_max"] == 30000
    assert unit["power_max_source"]["kind"] == "zdl代理"


# 非法 / 非正 zdl 绝不误填（本任务的核心红线）
@pytest.mark.parametrize("bad", [None, 0, -1, -34038, "0", "-1", "", "abc", "12abc", True, False,
                                 float("nan"), [], {}, "  "])
def test_level3_illegal_zdl_never_fills(bad):
    """`None` / `0` / `-1` / 非数字字符串 / 布尔 / NaN / 容器一律不填，保持 None 与图鉴 reason。"""
    unit = {"uid": "1:204", "race_id": ZDL_ONLY_RACE, "zdl": bad}
    power_max.fill_power_max(_src(), [unit])
    assert "power_max" not in unit
    assert unit["power_max_source"]["kind"] == "图鉴模板2"
    assert unit["power_max_source"]["reason"]


def test_level3_ignores_zdl_for_clone_and_alien():
    """克隆（面板取以撒）与异灵（不参与按战力选人）整只跳过，zdl 也不填。"""
    clone = {"uid": "1:205", "race_id": ZDL_ONLY_RACE, "zdl": 34038,
             "relation": {"kind": "克隆", "owner": "1:200"}}
    alien = {"uid": "1:206", "race_id": ZDL_ONLY_RACE, "zdl": 34038,
             "relation": {"kind": "异灵", "owner": "1:200"}}
    summary = power_max.fill_power_max(_src(), [clone, alien])
    for unit in (clone, alien):
        assert "power_max" not in unit
        assert "power_max_source" not in unit
    assert summary == {}


# ---------------------------------------------------------------- 第 4 级：全无 → None

def test_level4_all_missing_keeps_none():
    """既没有 xzdl、图鉴也算不出、又没有 zdl → 保持 None，只留中文 reason。"""
    unit = {"uid": "1:207", "race_id": ZDL_ONLY_RACE}
    power_max.fill_power_max(_src(), [unit])
    assert "power_max" not in unit
    assert "配方" in unit["power_max_source"]["reason"]
    assert unit["power_max_source"]["kind"] == "图鉴模板2"


def test_level4_without_tables_touches_nothing():
    """官方表不可用且没有 zdl：与既有口径一致，整只不动（不写 reason、不写 0）。"""
    unit = {"uid": "1:208", "race_id": RACE}
    summary = power_max.fill_power_max(_src(power_tables=None), [unit])
    assert summary == {}
    assert "power_max" not in unit
    assert "power_max_source" not in unit


def test_full_priority_order_in_one_battle():
    """一场里四种单位同时存在：逐只落到正确档位，互不影响。"""
    explicit = {"uid": "1:1", "race_id": RACE, "power_max": 12345, "zdl": 99999}
    dictionary = {"uid": "1:2", "race_id": RACE, "zdl": 99999}
    proxy = {"uid": "1:3", "race_id": ZDL_ONLY_RACE, "zdl": 34038}
    nothing = {"uid": "1:4", "race_id": ZDL_ONLY_RACE}
    units = [explicit, dictionary, proxy, nothing]
    power_max.fill_power_max(_src(), units)
    assert explicit["power_max"] == 12345 and "power_max_source" not in explicit
    assert dictionary["power_max"] == _dictionary_value()
    assert dictionary["power_max_source"]["kind"] == "图鉴模板2"
    assert proxy["power_max"] == 34038
    assert proxy["power_max_source"]["kind"] == "zdl代理"
    assert "power_max" not in nothing


# ---------------------------------------------------------------- 单只函数与边界

@pytest.mark.parametrize("zdl, expected", [(34038, 34038), ("34038", 34038), (34038.9, 34038),
                                           (0, None), (-1, None), (None, None), ("abc", None),
                                           (True, None), (float("nan"), None)])
def test_zdl_proxy_helper(zdl, expected):
    assert power_max.zdl_proxy({"zdl": zdl}) == expected


def test_zdl_proxy_reads_raw_and_explicit_argument():
    assert power_max.zdl_proxy({"raw": {"zdl": 31000}}) == 31000
    assert power_max.zdl_proxy({"zdl": 0}, zdl=32000) == 32000        # 显式参数优先
    assert power_max.zdl_proxy(None, zdl=32000) == 32000
    assert power_max.zdl_proxy(None) is None

# ---------------------------------------------------------------- 接入装配路径
#
# 上面都是纯函数级覆盖。下面三条验证「兜底值真的能被消费方取到」：
# ① `inputs._assemble` 装配时补值 + 写进 `sources.power_max`；
# ② `scene_paiwei` 的 24 强敌限制按兜底值选「战力最高 2 位」（缺图鉴但有 zdl）；
# ③ `engine.begin()` 的龙尊觉醒按兜底值取前 2 名（缺图鉴但有 zdl）。

from aoqi_sim.engine import Engine                                   # noqa: E402
from aoqi_sim.inputs import _assemble                               # noqa: E402
from tests.sim.simbuild import make_input, make_unit                # noqa: E402


def _assemble_src(rate=RACE):
    """`_assemble` 需要的字段最小集：只给 power_max 与图鉴最小记录，其余一律空表。"""
    src = _src()
    src["skills"] = {}
    src["dictionary"] = {str(rate): {"raceId": rate, "job": "26-22", "stargodSlotMaxLevel": 8}}
    src["base"] = {rate: {"growth": 1.5, "stats": {"超物攻种族": 21829, "超魔攻种族": 0}}}
    src["formations"] = {}
    src["carry"] = []
    return src


def test_assemble_fills_zdl_proxy_and_writes_sources_power_max():
    """装配入口：图鉴算算不出 + 有 zdl → 单位拿到兜底值，明细进 `_AssemblyResult.power_max`。"""
    src = _assemble_src()
    unit = {"uid": "1:300", "team": 1, "fighter_id": 300, "race_id": ZDL_ONLY_RACE,
            "name": "合成单位", "slot": 0, "panel": None,
            "skills": {"normal": {"id": None, "multiplier": None, "count": 1, "clauses": []},
                       "ultimate": {"id": None, "multiplier": None, "count": 1, "clauses": []}},
            "relation": None, "plugins": [], "tags": [], "initial": None,
            "zdl": 34038}
    assembled = _assemble(src, [unit], set(), ())
    assert unit["power_max"] == 34038
    assert unit["power_max_source"]["kind"] == "zdl代理"
    assert assembled.power_max["1:300"]["proxy"] == 34038


def test_assemble_keeps_dictionary_priority_over_zdl():
    """图鉴可算时 zdl 不生效：装配后仍是 `图鉴模板2`（第 2 级压过第 3 级）。"""
    src = _assemble_src()
    unit = {"uid": "1:301", "team": 1, "fighter_id": 301, "race_id": RACE,
            "name": "合成单位", "slot": 0, "panel": None,
            "skills": {"normal": {"id": None, "multiplier": None, "count": 1, "clauses": []},
                       "ultimate": {"id": None, "multiplier": None, "count": 1, "clauses": []}},
            "relation": None, "plugins": [], "tags": [], "initial": None,
            "zdl": 34038}
    _assemble(src, [unit], set(), ())
    assert unit["power_max"] == _dictionary_value()
    assert unit["power_max_source"]["kind"] == "图鉴模板2"


def _paiwei_battle(units, rules=("scene:强敌限制",)):
    """排位场景：场景处理器挂在 `scene.handlers`（不是 `scene.rules`），按守方（队 1）注册。"""
    from aoqi_sim.handlers import load_scene_handlers
    engine = Engine(make_input(units, seed=7, handlers={"1": list(rules)}), {}, handlers={},
                    scene_handlers=load_scene_handlers())
    return engine


def test_scene_paiwei_strong_enemy_uses_zdl_proxy_top_two():
    """24 强敌限制：攻方 3 只缺图鉴、只有 zdl → 兜底后按 zdl 选出最高的 2 位。

    24 号处理器挂在**守方**（队 1），作用对象是 `api.units(1 - api.team)` 也就是队 0 的攻方；
    所以带 zdl 的是队 0 单位。
    """
    board = [make_unit(0, fid, slot, hp=1000000, zdl=zdl)
             for fid, slot, zdl in ((1, 0, 20000), (2, 1, 34038), (3, 2, 30000))]
    board = [dict(unit, power_max=None) for unit in board]
    # 模拟装配：先把 zdl 兜底成 power_max，再交给引擎（与 _assemble 的顺序一致）
    assembled = _assemble(_assemble_src(), board, set(), ())
    assert assembled.power_max["0:2"]["proxy"] == 34038
    guardian = [make_unit(1, 99, 8, hp=1000000)]
    engine = _paiwei_battle(board + guardian)
    engine.begin()
    api = next(api for api in reversed(engine.handler_bindings) if api.team == 1)
    engine.begin_round(1)
    assert api._paiwei_strong_enemy_watch == {"0:2", "0:3"}         # 34038 > 30000 > 20000
    assert not any("缺极限战斗力" in item["message"] for item in engine.unsupported_list)


def test_dragon_awakening_uses_zdl_proxy_top_two():
    """龙尊觉醒：3 只龙尊缺图鉴、只有 zdl → 兜底后只给前 2 名挂[龙尊权能]，且不报缺战力。"""
    dragons = [make_unit(0, fid, slot, race_id=7580, base_race_id=7580, tags=["龙尊"],
                         hp=1000000, zdl=zdl)
               for fid, slot, zdl in ((1, 0, 20000), (2, 1, 34038), (3, 2, 30000))]
    for unit in dragons:
        unit["power_max"] = None
    _assemble(_assemble_src(), dragons, set(), ())
    assert all(unit["power_max_source"]["kind"] == "zdl代理" for unit in dragons)
    engine = Engine(make_input(dragons + [make_unit(1, 9, 0)], seed=3), {}, handlers={},
                    scene_handlers={})
    engine.begin()
    chosen = {uid for uid in engine.units if engine.statuses.has(uid, "龙尊权能")}
    assert chosen == {"0:2", "0:3"}
    assert not any("龙尊权能" in item["message"] for item in engine.unsupported_list)


def test_opponent_defender_lineup_passes_xzdl_and_zdl_to_fill_power_max(monkeypatch):
    """Stage 4.1 闭环：对手守阵（16_24_F / 16_6_2 cl[] 结构）经 lineup_from_opponent 透传 xzdl/zdl。

    - 显式正 xzdl → 第 1 级保留（不写 zdl，不被图鉴或 zdl 覆盖）；
    - 无 xzdl 且图鉴可算（RACE）→ 第 2 级图鉴模板2压过 zdl；
    - 无 xzdl 且缺图鉴、带正 zdl → 第 3 级 zdl代理生效；
    - 无 xzdl 且 zdl <= 0 / 缺失 → 保持 None，不臆造。
    """
    from aoqi_sim import lineup

    monkeypatch.setattr(
        lineup, "panel_from_raw",
        lambda _src, _rec: ({"生命": 100000, "超物攻": 50000, "超魔攻": 0,
                             "超物防": 10000, "超魔防": 10000, "速度": 1000}, []),
    )
    src = _assemble_src()
    opponent = {
        "cf": {"ps": "101#102#103#104#0#0#0#0#0"},
        "records": {
            101: {"id": 101, "r": ZDL_ONLY_RACE, "xzdl": 41234, "zdl": 31000, "lv": 120},
            102: {"id": 102, "r": RACE, "xzdl": 0, "zdl": 29999, "lv": 120},
            103: {"id": 103, "r": ZDL_ONLY_RACE, "zdl": 34567, "lv": 120},
            104: {"id": 104, "r": ZDL_ONLY_RACE, "zdl": 0, "lv": 120},
        },
    }
    _fmt, units, _prog, _extra, _warnings = lineup.lineup_from_opponent(src, opponent)
    by_fid = {u["fighter_id"]: u for u in units}
    assert by_fid[101]["power_max"] == 41234
    assert "zdl" not in by_fid[101]
    assert by_fid[102]["zdl"] == 29999
    assert by_fid[103]["zdl"] == 34567
    assert "zdl" not in by_fid[104]

    assembled = _assemble(src, units, set(), ())
    assert by_fid[101]["power_max"] == 41234
    assert "power_max_source" not in by_fid[101]
    assert by_fid[102]["power_max"] == _dictionary_value()
    assert by_fid[102]["power_max_source"]["kind"] == "图鉴模板2"
    assert by_fid[103]["power_max"] == 34567
    assert by_fid[103]["power_max_source"]["kind"] == "zdl代理"
    assert assembled.power_max["1:103"]["proxy"] == 34567
    assert by_fid[104].get("power_max") is None


