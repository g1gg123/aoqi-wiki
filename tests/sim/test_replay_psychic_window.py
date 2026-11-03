"""通灵之魂窗口边界：代表事件只在「非通灵触发」时开窗（t29 窄变体，t15 §1 Q2 的精确延长）。

三组用例：
1. **通灵触发记录不开窗**：它的 t=4 条目是「`prob` = 满条 → `proa` = 0」，窗口值必然含整笔
   通灵消耗，而引擎预测按设计排除「通灵消耗」来源（`_close_psychic_soul_window`），两侧不可比。
   把同一条目改成非触发（`isse=False`）后，同一位置就会开窗——对照证明是这道判据在起作用。
2. **`epbi=200209`（大回合开始）的代表事件开窗并与引擎对账**：引擎在「下一条技能记录开头的
   回合末处理」里收的魂落进这个窗口，正好和窗口值相等（正例）。
3. **目标用例形状**（真实战报 `f21-e13` #37 / `f21-e14-e15` #42，各 2 点满条隐藏增量）：
   满条隐藏的 +2 进入窗口值——一个命中，一个如实记成「引擎少 2 点」的失败检查（不伪造成通过）。
"""
import types

import pytest

from aoqi_sim import replay as replay_module
from aoqi_sim.replay import _psychic_soul_actual, replay
from tests.sim.simbuild import make_input, make_unit

PBID = 220481
MP = 10


def _skill(index, actor, skill_id, *, rnd=1, turn=1, entries=()):
    """一条技能记录（无目标、无伤害），`entries` 是它带的 t=4 通灵之魂变化。"""
    return {"index": index, "path": "$/fr/0/rl/%d" % index, "kind": "skill", "skill_id": skill_id,
            "source": {"team_id": actor[0], "fighter_id": actor[1]},
            "reported_round_number": rnd, "reported_player_round_number": turn,
            "from_normal_queue": True, "queue_after": None, "targets": [],
            "changes": [{"raw": dict({"t": 4, "pbid": PBID, "mp": MP}, **entry)} for entry in entries],
            "raw": {"cn": {"avg": 0}}}


def _representer(index, entries, *, epbi, team=0):
    """一条代表事件记录（通灵触发或大回合开始），`entries` 是 t=4 条目。"""
    return {"index": index, "path": "$/fr/0/rl/%d" % index, "kind": "representer_event",
            "execute_buffer_id": epbi, "source": {"team_id": team, "fighter_id": None},
            "targets": [], "raw": {},
            "changes": [{"raw": dict({"t": 4, "pbid": PBID, "mp": MP}, **entry)} for entry in entries]}


def _battle(actions, cp=0, pbids=None):
    """最小战报：`pbids` 指定哪些队的玩家层带通灵条（默认队 0）。"""
    pbids = {0: PBID} if pbids is None else dict(pbids)
    teams = []
    for team in (0, 1):
        player = {"cts": []}
        if team in pbids:
            player["ppbf"] = {"pbid": pbids[team], "mp": MP, "cp": cp}
        teams.append({"id": team, "players": [player]})
    return {"battle_id": "synthetic",
            "team_speeds": [{"team_id": 0, "sp": 200}, {"team_id": 1, "sp": 100}],
            "actions": actions,
            "raw": {"or": {"team": teams}}}


def _soul_handler(gain, team=0):
    """测试处理器：该阵营的「完整回合结束」收 `gain` 点通灵之魂（来源名「测试」）。"""
    def on_turn_end(api, ctx):
        if ctx.get("event_team") == team:
            api.change_resource(team, "通灵之魂", gain, "测试")

    mod = types.ModuleType("h_psychic_window")
    mod.RACE_IDS = (7,)
    mod.register = lambda api: api.on("完整回合结束", on_turn_end)
    return {7: mod}


def _inputs():
    return make_input([make_unit(0, 1, 0, hp=10 ** 6, race_id=7, handlers=["handler:7"]),
                       make_unit(1, 2, 0, hp=10 ** 6)])


def _replay(actions, gain, cp=0, pbids=None, soul_team=0):
    return replay(_inputs(), _battle(actions, cp=cp, pbids=pbids), {},
                  handlers=_soul_handler(gain, team=soul_team))


def _checked_records(result):
    """`psychic_soul` 实际对账过的记录号（差异里只有失败的，命中数由计数核）。"""
    return sorted({d["record"] for d in result["checks"][[c["key"] for c in result["checks"]]
                                                         .index("psychic_soul")]["differences"]})


def _soul_check(result):
    return [c for c in result["checks"] if c["key"] == "psychic_soul"][0]


def _closed_window_records(monkeypatch):
    """记录每次窗口关闭时窗口所在记录的 index（用来断言窗口边界本身）。"""
    seen = []
    original = replay_module._close_psychic_soul_window

    def wrapper(eng, window, check, actions, buffers, stop, diagnostics=None, applied=None):
        if window is not None:
            seen.append(window[0].get("index"))
        return original(eng, window, check, actions, buffers, stop,
                        diagnostics=diagnostics, applied=applied)

    monkeypatch.setattr(replay_module, "_close_psychic_soul_window", wrapper)
    return seen


def _soul_events(result, source="测试"):
    return [e for e in result["log"] if e.get("type") == "阵营资源"
            and e.get("resource") == "通灵之魂" and e.get("source") == source]


# ---------------------------------------------------------------------------
# ① 通灵触发记录不开窗（结构不可比），同一位置的非触发条目会开窗（对照）
# ---------------------------------------------------------------------------

def test_psychic_trigger_record_does_not_open_a_soul_window(monkeypatch):
    """`isse=True 且 proa==0` 的通灵触发记录不开窗：它永远不会出现在 `psychic_soul` 的对账里。"""
    seen = _closed_window_records(monkeypatch)
    actions = [
        _skill(1, (0, 1), 101, entries=[{"prob": 9, "proa": 9, "vc": 0, "isse": False}]),
        _representer(2, [{"prob": 9, "proa": 0, "vc": -9, "isse": True}], epbi=PBID),
        _skill(3, (1, 2), 102, rnd=2, entries=[{"prob": 0, "proa": 0, "vc": 0, "isse": False}]),
    ]
    result = _replay(actions, gain=2)

    assert 2 not in seen                      # 触发记录没有开窗（窗口仍在技能记录 1 上，到 3 才关）
    assert seen == [1, 3]
    assert _checked_records(result) == [1]    # 触发记录本身不对账
    # 事件仍被识别为通灵触发：之后的技能记录是队 1，通灵师未知 → 留诊断；不影响窗口
    assert any("是通灵触发" in line for line in result["diagnostics"])


def test_same_record_without_consumption_opens_a_soul_window(monkeypatch):
    """对照：同一条目改成非触发（`isse=False`）后，同一位置就开窗并对账。"""
    seen = _closed_window_records(monkeypatch)
    actions = [
        _skill(1, (0, 1), 101, entries=[{"prob": 9, "proa": 9, "vc": 0, "isse": False}]),
        _representer(2, [{"prob": 9, "proa": 0, "vc": -9, "isse": False}], epbi=200209),
        _skill(3, (1, 2), 102, rnd=2, entries=[{"prob": 0, "proa": 0, "vc": 0, "isse": False}]),
    ]
    result = _replay(actions, gain=2)

    assert 2 in seen and seen == [1, 2, 3]
    # 窗口 #2 的值 = 0 − 9 = −9，引擎在本区间只有回合末 +2 → 如实记成一条失败
    check = _soul_check(result)
    assert (check["checked"], check["matched"]) == (1, 0)
    assert check["differences"][0]["record"] == 2
    assert check["differences"][0]["expected"] == -9
    assert check["differences"][0]["predicted"] == 2


# ---------------------------------------------------------------------------
# ② 200209 大回合开始记录开窗并与引擎对账（正例）
# ---------------------------------------------------------------------------

def test_round_start_representer_opens_a_soul_window_and_reconciles(monkeypatch):
    """`epbi=200209` 记录开窗；引擎在「下一条技能记录开头的回合末处理」收的 +3 正好等于窗口值 3。"""
    seen = _closed_window_records(monkeypatch)
    actions = [
        _skill(1, (0, 1), 101, entries=[{"prob": 9, "proa": 9, "vc": 0, "isse": False}]),
        _representer(2, [{"prob": 9, "proa": 10, "vc": 1, "isse": False, "o": 1}], epbi=200209),
        _skill(3, (1, 2), 102, rnd=2, entries=[{"prob": 12, "proa": 12, "vc": 0, "isse": False}]),
    ]
    result = _replay(actions, gain=3)

    assert seen == [1, 2, 3] and 2 in seen
    check = _soul_check(result)
    assert (check["checked"], check["matched"]) == (1, 1)      # 只有 200209 窗口这一条对账
    assert check["differences"] == []
    # 窗口值 = 下一条条目 prob 12 − 本条首条目 prob 9 = 3，与引擎的 +3 相等
    assert _psychic_soul_actual(actions, 1, PBID, MP) == 3
    assert [(e["before"], e["after"]) for e in _soul_events(result)] == [(0, 3)]


def test_round_start_window_reports_a_mismatch_honestly():
    """引擎只收 +1 时，同一窗口如实记成失败（expected 3 / predicted 1），不因「开窗成功」而放过。"""
    actions = [
        _skill(1, (0, 1), 101, entries=[{"prob": 9, "proa": 9, "vc": 0, "isse": False}]),
        _representer(2, [{"prob": 9, "proa": 10, "vc": 1, "isse": False, "o": 1}], epbi=200209),
        _skill(3, (1, 2), 102, rnd=2, entries=[{"prob": 12, "proa": 12, "vc": 0, "isse": False}]),
    ]
    result = _replay(actions, gain=1)

    check = _soul_check(result)
    assert (check["checked"], check["matched"]) == (1, 0)
    diff = check["differences"][0]
    assert (diff["record"], diff["team"], diff["expected"], diff["predicted"]) == (2, 0, 3, 1)


# ---------------------------------------------------------------------------
# ③ 目标用例形状：满条隐藏 +2 进 diff（f21-e13 #37 命中 / f21-e14-e15 #42 少 2 点）
# ---------------------------------------------------------------------------

def test_target_case_f21_e13_shape_covers_the_hidden_two_points():
    """`f21-e13` #37 形状：队 1 魂 9 →（满条 10）→ 下一条 12，窗口值 3 = 可见 +1 + 隐藏 +2。

    基线口径下这段被拆成「前一条技能记录 2 点」+「(不存在的窗口)」，隐藏的 2 点看不见；
    开窗后窗口值 3 与引擎在同一区间收的 +3 相等，隐藏 2 点首次进入 diff。
    """
    actions = [
        _skill(1, (1, 2), 102, entries=[{"prob": 7, "proa": 8, "vc": 1, "isse": False}]),
        _representer(2, [{"prob": 9, "proa": 10, "vc": 1, "isse": False, "o": 1}], epbi=200209, team=1),
        _skill(3, (0, 1), 101, rnd=2, entries=[{"prob": 12, "proa": 12, "vc": 0, "isse": False}]),
    ]
    result = _replay(actions, gain=3, pbids={1: PBID}, soul_team=1)

    check = _soul_check(result)
    assert (check["checked"], check["matched"]) == (1, 1)
    assert check["differences"] == []
    assert _psychic_soul_actual(actions, 0, PBID, MP) == 2         # 前一条技能记录的窗口只到 9
    assert _psychic_soul_actual(actions, 1, PBID, MP) == 3         # 3 = 可见 1 + 隐藏 2
    assert actions[1]["changes"][0]["raw"]["proa"] == MP          # 满条（proa == mp）才是隐藏增量的来源


def test_target_case_f21_e14_e15_shape_records_the_engine_shortfall():
    """`f21-e14-e15` #42 形状：队 1 魂 7 →（满条 10）→ 下一条 12，窗口值 5，而引擎只收 +3。

    如实断言成「引擎少 2 点」的失败检查（expected 5 / predicted 3），不伪造成通过。
    """
    actions = [
        _skill(1, (1, 2), 102, entries=[{"prob": 5, "proa": 6, "vc": 1, "isse": False}]),
        _representer(2, [{"prob": 7, "proa": 10, "vc": 3, "isse": False, "o": 1}], epbi=200209, team=1),
        _skill(3, (0, 1), 101, rnd=2, entries=[{"prob": 12, "proa": 12, "vc": 0, "isse": False}]),
    ]
    result = _replay(actions, gain=3, pbids={1: PBID}, soul_team=1)

    check = _soul_check(result)
    assert (check["checked"], check["matched"]) == (1, 0)
    diff = check["differences"][0]
    assert (diff["record"], diff["team"]) == (2, 1)
    assert diff["expected"] == 5 and diff["predicted"] == 3       # 少 2 点：满条隐藏增量没被引擎算进来
    assert _psychic_soul_actual(actions, 1, PBID, MP) == 5


# ---------------------------------------------------------------------------
# 兜底：技能记录仍然逐条开窗（本次改动没有动技能记录的窗口行为）
# ---------------------------------------------------------------------------

def test_skill_records_still_open_windows_every_time(monkeypatch):
    seen = _closed_window_records(monkeypatch)
    actions = [
        _skill(1, (0, 1), 101, entries=[{"prob": 2, "proa": 4, "vc": 2, "isse": False}]),
        _skill(2, (1, 2), 102, entries=[{"prob": 6, "proa": 8, "vc": 2, "isse": False}]),
        _skill(3, (0, 1), 101, rnd=2, entries=[{"prob": 9, "proa": 9, "vc": 0, "isse": False}]),
    ]
    _replay(actions, gain=0)

    assert seen == [1, 2, 3]
