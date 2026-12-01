# -*- coding: utf-8 -*-
"""精灵试用跑批「导入后手动选择（契约兽/元能技/幻元技）」单元测试。

全部使用合成数据与假依赖，不碰真实游戏、网络或 pktmon。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client.formation_code import game_encode          # noqa: E402
from tools.trial_auto import batch as batch_mod             # noqa: E402
from tools.trial_auto import manual_select as ms_mod        # noqa: E402
from tools.trial_auto import run_batch as run_batch_mod     # noqa: E402
from tools.trial_auto import runner, ui_trial               # noqa: E402
from tools.trial_auto import verify as verify_mod           # noqa: E402


def _code(pets, hero=None):
    obj = {"v": 0, "ps": pets, "i": 17, "a": 0}
    if hero is not None:
        obj["sc"] = {"h": {"i": hero}}
    return game_encode(obj)


LEFT_CODE = _code([{"p": 0, "r": 6400}, {"p": 2, "r": 6401}])
RIGHT_CODE = _code([{"p": 0, "r": 6402}])


def _fighter(team, fid, race, slot, ics=None, ias=None, ibs=None):
    return {
        "team_id": team,
        "fighter_id": fid,
        "race_id": race,
        "max_hp": 1000000,
        "position": {"x": slot % 3, "y": slot // 3},
        "identity_flags": {"ias": ias, "ibs": ibs, "ics": ics, "is": None},
    }


def _battle(fighters):
    return {
        "fighters": fighters,
        "raw": {"or": {"team": [{"id": 1, "players": [{}]}, {"id": 2, "players": [{}]}]}},
    }


def _parse_payload(fighters=None):
    fighters = fighters or [
        _fighter(1, 1, 6400, 0, ics=False),
        _fighter(1, 2, 6401, 2, ics=False),
        _fighter(2, 1, 6402, 0, ics=False),
    ]
    return {
        "status": "found",
        "inspection": {"status": "found", "capture_complete": True, "battles": [_battle(fighters)]},
        "battles": [{"index": 1, "selectable": True}],
    }


class _FakeClicker(object):
    def __init__(self):
        self.clicks = []

    def click(self, x, y):
        self.clicks.append((x, y))


class _FakeDeps(object):
    def __init__(self, parse_result=None, manual_abort_on=None):
        self.calls = []
        self.clicker = _FakeClicker()
        self.parse_result = parse_result or _parse_payload()
        self.manual_abort_on = manual_abort_on
        self.paste_fail_first = False
        self.base_of = lambda race: race
        self.recovered = False
        self.logs = []
        self.discarded = []

    def _rec(self, name, *args):
        self.calls.append((name,) + args)

    def goto_trial_setup(self):
        self._rec("goto_trial_setup")
        return True

    def paste_import(self, side, code):
        self._rec("paste_import", side, code)
        if self.paste_fail_first and side == "left":
            self.paste_fail_first = False
            return False
        return True

    def import_ok(self):
        self._rec("import_ok")
        return True

    def apply_manual_select(self, side, items, exp_name=None, artifact=None):
        self._rec("apply_manual_select", side, tuple(items), exp_name, artifact)
        if self.manual_abort_on and (side == self.manual_abort_on or self.manual_abort_on == "any"):
            return {"side": side, "items": list(items), "skipped": False, "aborted": True}
        return {"side": side, "items": list(items), "skipped": False, "aborted": False}

    def apply_cultivation(self, side, code, preset, scheme):
        self._rec("apply_cultivation", side, preset, scheme)
        return {"side": side, "preset": preset, "scheme": scheme, "slots": []}

    def apply_bonus(self, side, names):
        self._rec("apply_bonus", side, tuple(names))
        return {"side": side, "desired": list(names), "verified": True}

    def start_capture(self, ports):
        self._rec("start_capture", tuple(ports))
        return "raw/fake.pcapng"

    def stop_capture(self):
        self._rec("stop_capture")
        return b"pcap"

    def wait_state(self, name, timeout):
        self._rec("wait_state", name)
        return True

    def parse(self, name, data, ports):
        self._rec("parse", name)
        return self.parse_result

    def discard_raw(self, path):
        self._rec("discard_raw", path)
        self.discarded.append(path)

    def sleep(self, seconds):
        self._rec("sleep", seconds)

    def log(self, message):
        self.logs.append(message)

    def recover(self):
        self.recovered = True
        self._rec("recover")
        return True


# ================================================================ manual_select 解析
def test_parse_manual_select_aliases_and_shorthands():
    assert ms_mod.parse_manual_select(None) == {"left": [], "right": []}
    assert ms_mod.parse_manual_select(False) == {"left": [], "right": []}
    assert ms_mod.parse_manual_select("none") == {"left": [], "right": []}
    assert ms_mod.parse_manual_select(True) == {
        "left": ["契约兽", "元能技", "幻元技"],
        "right": ["契约兽", "元能技", "幻元技"],
    }
    assert ms_mod.parse_manual_select("left") == {
        "left": ["契约兽", "元能技", "幻元技"],
        "right": [],
    }
    assert ms_mod.parse_manual_select("right") == {
        "left": [],
        "right": ["契约兽", "元能技", "幻元技"],
    }
    # 元素技 / 赋能技 均归一化为 元能技 并去重保序
    parsed = ms_mod.parse_manual_select({
        "left": ["契约兽", "元素技", "赋能技", "幻元技"],
        "right": "幻元技",
    })
    assert parsed == {"left": ["契约兽", "元能技", "幻元技"], "right": ["幻元技"]}
    assert ms_mod.has_manual_select(parsed) is True
    assert ms_mod.has_manual_contract(parsed, "left") is True
    assert ms_mod.has_manual_contract(parsed, "right") is False
    assert "元能技（元素技/赋能技）" in ms_mod.setting_text(parsed)


@pytest.mark.parametrize("bad", ["幻元技", ["契约兽"], {"mid": ["契约兽"]}, {"left": ["通灵技"]}, 123])
def test_parse_manual_select_rejects_invalid_values(bad):
    with pytest.raises(ValueError):
        ms_mod.parse_manual_select(bad)


def test_parse_cli_manual_select_variants():
    assert ms_mod.parse_cli_manual_select(None) is None
    assert ms_mod.parse_cli_manual_select(["none"]) == {"left": [], "right": []}
    parsed = ms_mod.parse_cli_manual_select(["left:契约兽,元素技", "right:幻元技"])
    assert parsed == {"left": ["契约兽", "元能技"], "right": ["幻元技"]}
    parsed_both = ms_mod.parse_cli_manual_select(["both:赋能技", "right:none"])
    assert parsed_both == {"left": ["元能技"], "right": []}


def test_apply_manual_select_flow_and_abort():
    events = []

    class FakeUi(object):
        def __init__(self, proceed=True, setup_ok=True):
            self.proceed = proceed
            self.setup_ok = setup_ok

        def enter_lineup(self, side):
            events.append(("enter", side))
            return True

        def prompt(self, side, items, exp_name=None, artifact=None):
            events.append(("prompt", side, tuple(items), exp_name, artifact))
            return self.proceed

        def ensure_setup(self):
            events.append(("ensure_setup",))
            return self.setup_ok

    ok = ms_mod.apply_manual_select(FakeUi(), "left", ["元素技", "幻元技"],
                                    exp_name="exp1", artifact="exp1-1")
    assert ok == {"side": "left", "items": ["元能技", "幻元技"], "skipped": False, "aborted": False}
    assert events == [
        ("enter", "left"),
        ("prompt", "left", ("元能技", "幻元技"), "exp1", "exp1-1"),
        ("ensure_setup",),
    ]

    events.clear()
    aborted = ms_mod.apply_manual_select(FakeUi(proceed=False), "right", ["契约兽"])
    assert aborted == {"side": "right", "items": ["契约兽"], "skipped": False, "aborted": True}
    assert events == [("enter", "right"), ("prompt", "right", ("契约兽",), None, None)]


# ================================================================ batch 解析与继承
def test_batch_parses_manual_select_inheritance_and_override():
    obj = {
        "name": "手选测试",
        "manual_select": {"left": ["幻元技"]},
        "manual_select_every_run": False,
        "experiments": [
            {"name": "e1", "left_code": LEFT_CODE, "right_code": RIGHT_CODE},
            {"name": "e2", "left_code": LEFT_CODE, "right_code": RIGHT_CODE,
             "manual_select": {"right": ["契约兽", "赋能技"]},
             "manual_select_every_run": True},
            {"name": "e3", "left_code": LEFT_CODE, "right_code": RIGHT_CODE,
             "manual_select": None},
        ],
    }
    parsed = batch_mod.parse_batch(obj)
    assert parsed["manual_select"] == {"left": ["幻元技"], "right": []}
    assert parsed["experiments"][0]["manual_select"] == {"left": ["幻元技"], "right": []}
    assert parsed["experiments"][0]["manual_select_every_run"] is False
    assert parsed["experiments"][1]["manual_select"] == {"left": [], "right": ["契约兽", "元能技"]}
    assert parsed["experiments"][1]["manual_select_every_run"] is True
    # 显式写 manual_select: null 可关闭顶层默认
    assert parsed["experiments"][2]["manual_select"] == {"left": [], "right": []}


def test_batch_rejects_bad_manual_select_field():
    obj = {
        "name": "坏手选",
        "experiments": [{
            "name": "e1", "left_code": LEFT_CODE, "right_code": RIGHT_CODE,
            "manual_select": {"left": ["未知技能"]},
        }],
    }
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    assert "第 1 条" in str(info.value)


# ================================================================ verify 放行手选契约兽
def test_verify_battle_allows_manual_contract_beast_but_still_checks_main():
    # 代码里没写契约兽，战报多出 1 只 ics=True 的契约兽 7605
    fighters = [
        _fighter(1, 1, 6400, 0, ics=False),
        _fighter(1, 2, 6401, 2, ics=False),
        _fighter(1, 3, 7605, 4, ics=True),
        _fighter(2, 1, 6402, 0, ics=False),
    ]
    strict = verify_mod.verify_battle(_battle(fighters), LEFT_CODE, RIGHT_CODE, lambda r: r)
    assert strict["ok"] is False
    assert strict["kind"] == "mismatch"

    relaxed = verify_mod.verify_battle(_battle(fighters), LEFT_CODE, RIGHT_CODE, lambda r: r,
                                       manual_contract_sides=("left",))
    assert relaxed["ok"] is True
    assert any("手选契约兽" in note for note in relaxed["notes"])

    # 代码里原写了契约兽 6531，实际手动换成了 7605（或未带契约）也应放行
    code_with_link = _code([{"p": 0, "r": 6400, "ar": 1, "a": {"p": 1, "r": 6531}},
                            {"p": 2, "r": 6401}])
    changed = verify_mod.verify_battle(_battle(fighters), code_with_link, RIGHT_CODE, lambda r: r,
                                       manual_contract_sides=("left",))
    assert changed["ok"] is True

    # 非 ics=True 的多出主精灵仍然必须判 mismatch，不能放水
    wrong_main = [
        _fighter(1, 1, 6400, 0, ics=False),
        _fighter(1, 2, 6401, 2, ics=False),
        _fighter(1, 3, 7605, 4, ics=False),
        _fighter(2, 1, 6402, 0, ics=False),
    ]
    caught = verify_mod.verify_battle(_battle(wrong_main), LEFT_CODE, RIGHT_CODE, lambda r: r,
                                      manual_contract_sides=("left",))
    assert caught["ok"] is False
    assert caught["kind"] == "mismatch"


# ================================================================ runner 编排与 repeat
def test_runner_orders_manual_select_after_import_before_cultivation_and_bonus(tmp_path):
    batch = batch_mod.parse_batch({
        "name": "顺序测试",
        "experiments": [{
            "name": "e1",
            "left_code": LEFT_CODE,
            "right_code": RIGHT_CODE,
            "cultivation": {"left": "超完美"},
            "bonus": {"left": ["多职协同"]},
            "manual_select": {"left": ["契约兽", "元素技"]},
        }],
    })
    deps = _FakeDeps()
    outcome = runner.run_batch(batch, deps, str(tmp_path / "out"))
    assert outcome["stopped"] is False
    assert outcome["results"][0]["status"] == "found"
    names = [c[0] for c in deps.calls]
    assert names.index("paste_import") < names.index("apply_manual_select")
    assert names.index("apply_manual_select") < names.index("apply_cultivation")
    assert names.index("apply_cultivation") < names.index("apply_bonus")
    assert names.index("apply_bonus") < names.index("start_capture")


def test_runner_repeat_reuses_manual_select_by_default_and_respects_every_run(tmp_path):
    # 默认 repeat=2：第 1 场导入并手选左阵，第 2 场跳过左阵重导、只重导右阵、不再手选
    batch = batch_mod.parse_batch({
        "name": "重复保留",
        "experiments": [{
            "name": "e1",
            "left_code": LEFT_CODE,
            "right_code": RIGHT_CODE,
            "repeat": 2,
            "manual_select": {"left": ["幻元技"]},
        }],
    })
    deps = _FakeDeps()
    outcome = runner.run_batch(batch, deps, str(tmp_path / "out1"))
    assert len(outcome["results"]) == 2
    assert all(r["status"] == "found" for r in outcome["results"])
    left_imports = [c for c in deps.calls if c[0] == "paste_import" and c[1] == "left"]
    right_imports = [c for c in deps.calls if c[0] == "paste_import" and c[1] == "right"]
    manual_calls = [c for c in deps.calls if c[0] == "apply_manual_select"]
    assert len(left_imports) == 1
    assert len(right_imports) == 2
    assert len(manual_calls) == 1

    # manual_select_every_run=True：每场都重导并重新手选
    batch_every = batch_mod.parse_batch({
        "name": "每场手选",
        "manual_select_every_run": True,
        "experiments": [{
            "name": "e1",
            "left_code": LEFT_CODE,
            "right_code": RIGHT_CODE,
            "repeat": 2,
            "manual_select": {"left": ["幻元技"]},
        }],
    })
    deps_every = _FakeDeps()
    runner.run_batch(batch_every, deps_every, str(tmp_path / "out2"))
    assert len([c for c in deps_every.calls if c[0] == "paste_import" and c[1] == "left"]) == 2
    assert len([c for c in deps_every.calls if c[0] == "apply_manual_select"]) == 2


def test_runner_repeat_retries_import_and_manual_if_first_import_failed(tmp_path):
    batch = batch_mod.parse_batch({
        "name": "首场失败重试",
        "experiments": [{
            "name": "e1",
            "left_code": LEFT_CODE,
            "right_code": RIGHT_CODE,
            "repeat": 2,
            "manual_select": {"left": ["幻元技"]},
        }],
    })
    deps = _FakeDeps()
    deps.paste_fail_first = True
    outcome = runner.run_batch(batch, deps, str(tmp_path / "out"))
    assert outcome["results"][0]["status"] == "failed"
    assert outcome["results"][1]["status"] == "found"
    # 第 1 场没走到手选，第 2 场仍需导入并手选
    assert len([c for c in deps.calls if c[0] == "apply_manual_select"]) == 1


def test_runner_stops_and_recovers_when_user_cancels_manual_select(tmp_path):
    batch = batch_mod.parse_batch({
        "name": "手选取消",
        "experiments": [
            {"name": "e1", "left_code": LEFT_CODE, "right_code": RIGHT_CODE,
             "manual_select": {"left": ["契约兽"]}},
            {"name": "e2", "left_code": LEFT_CODE, "right_code": RIGHT_CODE},
        ],
    })
    deps = _FakeDeps(manual_abort_on="left")
    outcome = runner.run_batch(batch, deps, str(tmp_path / "out"))
    assert outcome["stopped"] is True
    assert deps.recovered is True
    assert len(outcome["unrun"]) == 1
    assert outcome["results"][0]["aborted"] is True


# ================================================================ CLI & 预检
def test_dry_run_with_manual_select_and_summoner_skip(tmp_path, monkeypatch, capsys):
    # 6400 是没写契约的召唤师
    src = {"dictionary": {"6400": {"raceId": 6400, "job": "26-22", "orgName": "万始归终·极"},
                          "6401": {"raceId": 6401, "job": "22", "orgName": "普通 2"},
                          "6402": {"raceId": 6402, "job": "22", "orgName": "普通"}}}
    monkeypatch.setattr(run_batch_mod, "_load_src_offline", lambda _d: (src, "v1"))
    batch_path = tmp_path / "batch.json"
    batch_path.write_text(json.dumps({
        "name": "召唤师手选",
        "experiments": [{
            "name": "e1",
            "left_code": _code([{"p": 0, "r": 6400}]),
            "right_code": RIGHT_CODE,
            "repeat": 2,
        }],
    }, ensure_ascii=False), encoding="utf-8")

    # 没开手选契约兽：召唤师未写契约应拦截（退出码 2）
    code_blocked = run_batch_mod.main([
        "--batch", str(batch_path), "--out", str(tmp_path / "out1"), "--dry-run",
    ])
    assert code_blocked == 2
    assert "是召唤师，代码没写契约" in capsys.readouterr().out

    # 加了 --manual-select left:契约兽,元素技：放行并打印设定与重复场策略
    code_ok = run_batch_mod.main([
        "--batch", str(batch_path), "--out", str(tmp_path / "out2"), "--dry-run",
        "--manual-select", "left:契约兽,元素技",
    ])
    out = capsys.readouterr().out
    assert code_ok == 0
    assert "导入后手动选择" in out
    assert "契约兽、元能技（元素技/赋能技）" in out
    assert "仅首场导入并暂停手选" in out


def test_manual_select_ui_ensure_setup_retries_until_closed():
    clicker = _FakeClicker()
    states = iter([False, True])
    prompts = iter(["", ""])
    printed = []
    ui_obj = run_batch_mod.ManualSelectUi(
        hwnd=1, clicker=clicker, pause=lambda _s: None, log=printed.append,
        input_fn=lambda _p: next(prompts), print_fn=printed.append,
        return_fn=lambda: next(states),
    )
    assert ui_obj.ensure_setup() is True
    assert any("可能还有契约兽/元能技/幻元技子弹窗未关闭" in line for line in printed)
