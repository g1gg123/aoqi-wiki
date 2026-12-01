# -*- coding: utf-8 -*-
"""2026-11-29「方案 A」修复的回归：粘贴策略自动选择 + 四项阵型硬预检。

覆盖：

- `paste`：`wm_char` 节流常量、前台 Ctrl+V 先 Ctrl+A 清框；
- `run_batch.resolve_paste_strategy` / `is_air_aoqi_window` / `paste_strategy_lines`
  与 `--strategy` 默认值；
- `precheck`：主精灵上限 6、白板 166645 每侧 ≤1、同侧同 raceId 重复（ar=1/ar=2 口径）；
- `run_batch.resource_precheck`：同本体重复（皮肤+本体 / 两个皮肤）与图鉴存在性硬拦，
  空图鉴不误报、白板豁免、`--allow-lone-summoners` 不能绕过这两条新规则。

全部合成数据，不联网、不碰游戏。
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client.formation_code import game_encode          # noqa: E402
from tools.trial_auto import paste, precheck                # noqa: E402
from tools.trial_auto import run_batch as run_batch_mod     # noqa: E402


def _code(pets, hero=0, psychics=0, transform=None):
    obj = {"v": 0, "ps": pets,
           "sc": {"h": {"i": hero}, "p": {"i": psychics}, "ts": {"s": transform or []}},
           "a": 0, "i": 17}
    return game_encode(obj)


def _pet(slot, race, **extra):
    entry = {"p": slot, "r": race}
    entry.update(extra)
    return entry


def _src(records):
    """`{race: 记录}` → 最小 src（dictionary 键按真实 src 用字符串）。"""
    return {"dictionary": {str(race): dict(record, raceId=race)
                           for race, record in records.items()}}


def _batch(left, right, name="e1"):
    return {"name": "测试", "experiments": [{"name": name, "left_code": left,
                                             "right_code": right}]}


# ================================================================ paste
def test_wm_char_interval_is_gentler(monkeypatch):
    assert paste.WM_CHAR_INTERVAL == 0.015
    sleeps = []
    monkeypatch.setattr(paste, "_click_field", lambda *_a, **_k: None)
    monkeypatch.setattr(paste, "_post_message", lambda *_a, **_k: None)
    monkeypatch.setattr(paste.time, "sleep", lambda seconds: sleeps.append(seconds))
    paste._background_typing(1, (0, 0), "AB", clicker=object())
    assert sleeps[0] == 0.15
    assert sleeps[1:3] == [paste.WM_CHAR_INTERVAL, paste.WM_CHAR_INTERVAL]
    assert 0.005 not in sleeps


def test_send_ctrl_v_selects_all_before_pasting(monkeypatch):
    calls = []
    monkeypatch.setattr(paste, "_prepare_ctypes", lambda: None)
    monkeypatch.setattr(paste.time, "sleep", lambda _s: None)

    def fake_key(vk, scan_code, key_up=False):
        calls.append((vk, key_up))

    monkeypatch.setattr(paste, "_send_key_event", fake_key)
    paste._send_ctrl_v()
    assert (paste.VK_CONTROL, False) in calls
    assert (paste.VK_A, False) in calls and (paste.VK_A, True) in calls
    assert (paste.VK_V, False) in calls and (paste.VK_V, True) in calls
    assert calls.index((paste.VK_A, False)) < calls.index((paste.VK_V, False))


# ================================================================ 粘贴策略自动选择
def _patch_window(monkeypatch, title="", cls="", target_title="", target_cls=""):
    monkeypatch.setattr(run_batch_mod.win32, "window_title",
                        lambda hwnd: title if hwnd == 1 else target_title)
    monkeypatch.setattr(run_batch_mod.win32, "window_class",
                        lambda hwnd: cls if hwnd == 1 else target_cls)


@pytest.mark.parametrize("requested", list(paste.STRATEGIES))
def test_resolve_paste_strategy_keeps_explicit_choice(monkeypatch, requested):
    _patch_window(monkeypatch, title="Air奥奇传说")
    assert run_batch_mod.resolve_paste_strategy(requested, hwnd=1, target=2) == requested


@pytest.mark.parametrize("title", ["Air奥奇传说", "AIRaOQi 1.0", "air奥奇 测试"])
def test_resolve_paste_strategy_auto_uses_background_wm_char_on_air_title(monkeypatch, title):
    _patch_window(monkeypatch, title=title)
    assert run_batch_mod.is_air_aoqi_window(hwnd=1, target=2) is True
    assert run_batch_mod.resolve_paste_strategy("auto", hwnd=1, target=2) \
        == paste.STRATEGY_WM_CHAR


def test_resolve_paste_strategy_auto_uses_background_wm_char_on_ruffle_target(monkeypatch):
    _patch_window(monkeypatch, title="My奥奇传说Pro", target_title="Ruffle")
    assert run_batch_mod.is_air_aoqi_window(hwnd=1, target=2) is True
    assert run_batch_mod.resolve_paste_strategy("auto", hwnd=1, target=2) \
        == paste.STRATEGY_WM_CHAR


def test_resolve_paste_strategy_auto_uses_background_wm_char_on_rusthost_class(monkeypatch):
    _patch_window(monkeypatch, title="随便", target_cls="aoqi.rusthost")
    assert run_batch_mod.is_air_aoqi_window(hwnd=1, target=2) is True
    assert run_batch_mod.resolve_paste_strategy("auto", hwnd=1, target=2) \
        == paste.STRATEGY_WM_CHAR


def test_resolve_paste_strategy_auto_keeps_cef_wm_char(monkeypatch):
    _patch_window(monkeypatch, title="My奥奇传说Pro", cls="Chrome_WidgetWin_1")
    assert run_batch_mod.is_air_aoqi_window(hwnd=1, target=2) is False
    assert run_batch_mod.resolve_paste_strategy("auto", hwnd=1, target=2) \
        == paste.STRATEGY_WM_CHAR


def test_resolve_paste_strategy_none_behaves_like_auto(monkeypatch):
    _patch_window(monkeypatch, title="Air奥奇传说")
    assert run_batch_mod.resolve_paste_strategy(None, hwnd=1, target=2) \
        == paste.STRATEGY_WM_CHAR


def test_resolve_paste_strategy_rejects_unknown_value():
    with pytest.raises(ValueError) as info:
        run_batch_mod.resolve_paste_strategy("乱写")
    assert "粘贴策略" in str(info.value)


def test_paste_strategy_lines_explain_choice(monkeypatch):
    lines = run_batch_mod.paste_strategy_lines(paste.STRATEGY_WM_CHAR, "auto")
    text = "\n".join(lines)
    assert "wm_char" in text and "默认纯后台" in text and "不抢前台" in text
    lines = run_batch_mod.paste_strategy_lines(
        paste.STRATEGY_FOREGROUND_CTRL_V, "foreground_ctrl_v")
    text = "\n".join(lines)
    assert "foreground_ctrl_v" in text and "命令行显式指定" in text


def test_strategy_default_is_auto_and_choices_cover_all():
    parser = run_batch_mod._build_parser()
    args = parser.parse_args(["--batch", "b.json", "--out", "o"])
    assert args.strategy == "auto"
    for value in (run_batch_mod.STRATEGY_AUTO, *paste.STRATEGIES):
        assert parser.parse_args(["--batch", "b.json", "--out", "o",
                                  "--strategy", value]).strategy == value


# ================================================================ precheck 硬规则
def test_precheck_accepts_six_main_pets():
    code = _code([_pet(index, 6400 + index) for index in range(6)])
    result = precheck.precheck_code(code)
    assert result["ok"] is True and result["errors"] == []


def test_precheck_rejects_seventh_main_pet():
    code = _code([_pet(index, 6400 + index) for index in range(7)])
    result = precheck.precheck_code(code)
    assert result["ok"] is False
    assert any("主精灵数量为 7 只" in message and "上限 6 只" in message
               for message in result["errors"])


def test_precheck_rejects_two_whiteboards():
    code = _code([_pet(0, 166645), _pet(3, 166645)])
    result = precheck.precheck_code(code)
    assert result["ok"] is False
    assert any("白板精英（166645）出现 2 只" in message for message in result["errors"])
    # 规则 3 跳过白板，避免和规则 2 重复报错
    assert not any("同侧重复上阵精灵 166645" in message for message in result["errors"])


def test_precheck_rejects_duplicate_race_same_side():
    code = _code([_pet(0, 6400), _pet(1, 6400)])
    result = precheck.precheck_code(code)
    assert result["ok"] is False
    assert any("同侧重复上阵精灵 6400（格子 0、1）" in message
               for message in result["errors"])


def test_precheck_counts_summon_link_as_independent_slot():
    code = _code([_pet(0, 6400, ar=1, a={"p": 1, "r": 6400})])
    result = precheck.precheck_code(code)
    assert any("同侧重复上阵精灵 6400（格子 0、1）" in message
               for message in result["errors"])


def test_precheck_ignores_same_slot_carry():
    code = _code([_pet(0, 6400, ar=2, a={"p": 0, "r": 6400})])
    assert precheck.precheck_code(code)["ok"] is True


def test_precheck_experiment_prefixes_both_sides():
    bad = _code([_pet(0, 166645), _pet(1, 166645)])
    checked = precheck.precheck_experiment({"left_code": bad, "right_code": bad})
    assert checked["ok"] is False
    joined = "；".join(checked["errors"])
    assert "我方：" in joined and "对手：" in joined


# ================================================================ resource_precheck 硬规则
def test_resource_precheck_blocks_skin_plus_base():
    src = _src({6400: {"job": "22"}, 6984: {"job": "24"},
                6986: {"job": "24", "groupRaceId": 6984}})
    batch = _batch(_code([_pet(0, 6400)]),
                   _code([_pet(0, 6986), _pet(1, 6984)]))
    code, lines = run_batch_mod.resource_precheck(batch, src)
    assert code == 2
    text = "\n".join(lines)
    assert "同本体重复上阵" in text and "本体 6984" in text
    assert "每侧同本体不重复" in text


def test_resource_precheck_blocks_two_skins_of_same_base():
    src = _src({6400: {"job": "22"}, 6984: {"job": "24"},
                6986: {"job": "24", "groupRaceId": 6984},
                6988: {"job": "24", "groupRaceId": 6984}})
    batch = _batch(_code([_pet(0, 6400)]),
                   _code([_pet(0, 6986), _pet(1, 6988)]))
    code, lines = run_batch_mod.resource_precheck(batch, src)
    assert code == 2 and any("本体 6984" in line for line in lines)


def test_resource_precheck_allows_distinct_bases():
    src = _src({6400: {"job": "22"}, 6984: {"job": "24"},
                6986: {"job": "24", "groupRaceId": 6984}})
    batch = _batch(_code([_pet(0, 6400)]), _code([_pet(0, 6986)]))
    assert run_batch_mod.resource_precheck(batch, src) == (0, [])


def test_resource_precheck_blocks_unknown_race():
    src = _src({6400: {"job": "22"}})
    batch = _batch(_code([_pet(0, 6400)]), _code([_pet(0, 7783)]))
    code, lines = run_batch_mod.resource_precheck(batch, src)
    assert code == 2
    text = "\n".join(lines)
    assert "7783 不在官方图鉴中" in text and "图鉴里存在" in text


def test_resource_precheck_checks_link_races_too():
    src = _src({6400: {"job": "22"}})
    batch = _batch(_code([_pet(0, 6400)]),
                   _code([_pet(0, 6400, ar=1, a={"p": 1, "r": 9999})]))
    code, lines = run_batch_mod.resource_precheck(batch, src)
    assert code == 2 and any("关联" in line and "9999" in line for line in lines)


def test_resource_precheck_empty_dictionary_does_not_misreport():
    batch = _batch(_code([_pet(0, 6400)]), _code([_pet(0, 9999)]))
    assert run_batch_mod.resource_precheck(batch, {"dictionary": {}}) == (0, [])


def test_resource_precheck_exempts_whiteboard_from_unknown_and_duplicates():
    src = _src({6400: {"job": "22"}})
    batch = _batch(_code([_pet(0, 6400)]),
                   _code([_pet(0, 166645), _pet(1, 6400)]))
    assert run_batch_mod.resource_precheck(batch, src) == (0, [])


def test_allow_lone_summoners_does_not_bypass_unknown_race():
    src = _src({6561: {"job": "26", "orgName": "召唤师"}})
    batch = _batch(_code([_pet(0, 6561)]), _code([_pet(0, 9999)]))
    code, lines = run_batch_mod.resource_precheck(batch, src, allow_lone_summoners=True)
    assert code == 2 and any("9999 不在官方图鉴中" in line for line in lines)


def test_known_race_ids_reads_record_and_key():
    src = {"dictionary": {"6400": {"raceId": 6400},
                          "带说明": {"raceId": None},
                          "6402": {}}}
    assert run_batch_mod.known_race_ids(src) == {6400, 6402}