# -*- coding: utf-8 -*-
"""M2 前的两项代码修补（2026-10-26）的单元测试。

覆盖规格 `docs/research/2026-10-26-精灵试用跑批M2准备规格.md`：

- 2.1 `run_batch.left_skin_problems`：左阵代码里的皮肤编号（主精灵 / `a` 里的关联、
  本体不报、右阵不报、非法代码跳过、`f` 不算），以及 `main` 的退出码 2 /
  `--allow-left-skins` 告警继续 / `--dry-run` 不检查；
- 2.2 `br_timing` 的 `complete_at`：乱序时取最后到齐的时间、缺口时为 None、
  `since_first_packet`/差值/结论改用 `complete_at` 并在缺口时注明按最后一个字节估算。

全部用合成数据：命令行测试 monkeypatch 资源加载与窗口查找，不碰真实游戏/网络。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client.formation_code import game_encode              # noqa: E402
from tests.client import netbuild                              # noqa: E402
from tests.tools.test_trial_auto_m1m3 import (BASE_TS, BASE_TS_US, CLIENT,  # noqa: E402
                                              SERVER, _battle_message)
from tools.trial_auto import br_timing                         # noqa: E402
from tools.trial_auto import run_batch as run_batch_mod       # noqa: E402


# ---------------------------------------------------------------- 测试数据
def _code(pets):
    """用官方编码器造一串合法左阵代码（pets 是官方对象的 ps[] 项）。"""
    return game_encode({"v": 0, "ps": pets, "i": 17, "a": 0})


def _base_of(mapping):
    """假 base_of：映射里的 raceId 归到本体，其余原样返回。"""
    return lambda race: mapping.get(race, race)


def _experiment(name, left_code, right_code=None):
    return {"name": name, "left_code": left_code,
            "right_code": right_code if right_code is not None else _code([{"p": 0, "r": 6402}])}


# ================================================================ 2.1 左阵皮肤检查
def test_left_skin_problems_main_pet():
    code = _code([{"p": 0, "r": 6986}, {"p": 2, "r": 6400}])
    problems = run_batch_mod.left_skin_problems([_experiment("e1", code)],
                                                _base_of({6986: 6984}))
    assert problems == [{"experiment": "e1", "slot": 0, "race": 6986, "base": 6984,
                         "where": "主精灵"}]


def test_left_skin_problems_linked_pet():
    # a 里的契约/召唤精灵也查，slot 用关联精灵自己的格子 a.p
    code = _code([{"p": 0, "r": 6400, "ar": 1, "a": {"p": 4, "r": 6568}}])
    problems = run_batch_mod.left_skin_problems([_experiment("e1", code)],
                                                _base_of({6568: 6567}))
    assert problems == [{"experiment": "e1", "slot": 4, "race": 6568, "base": 6567,
                         "where": "关联"}]


def test_left_skin_problems_linked_pet_without_slot_falls_back_to_owner():
    code = _code([{"p": 3, "r": 6400, "ar": 2, "a": {"r": 6568}}])
    problems = run_batch_mod.left_skin_problems([_experiment("e1", code)],
                                                _base_of({6568: 6567}))
    assert problems == [{"experiment": "e1", "slot": 3, "race": 6568, "base": 6567,
                         "where": "关联"}]


def test_left_skin_problems_none_when_all_base():
    code = _code([{"p": 0, "r": 6400}, {"p": 2, "r": 6401,
                                       "ar": 1, "a": {"p": 5, "r": 6402}}])
    assert run_batch_mod.left_skin_problems([_experiment("e1", code)],
                                            _base_of({6986: 6984})) == []


def test_left_skin_problems_ignores_right_side():
    right = _code([{"p": 0, "r": 6986}])
    left = _code([{"p": 0, "r": 6400}])
    problems = run_batch_mod.left_skin_problems([_experiment("e1", left, right)],
                                                _base_of({6986: 6984}))
    assert problems == []


def test_left_skin_problems_skips_invalid_code():
    # 非法代码由已有的 precheck 处理，这里跳过、不抛异常
    problems = run_batch_mod.left_skin_problems(
        [_experiment("e1", "AQabcLEGEND"), _experiment("e2", "随便什么")],
        _base_of({6986: 6984}))
    assert problems == []


def test_left_skin_problems_ignores_face_id():
    # 只看 r：f（faceId）不同不算皮肤
    code = _code([{"p": 0, "r": 6400, "f": 6986}])
    assert run_batch_mod.left_skin_problems([_experiment("e1", code)],
                                            _base_of({6986: 6984})) == []


def test_left_skin_problems_reports_all_experiments_in_order():
    skin = _code([{"p": 0, "r": 6986}, {"p": 4, "r": 6568}])
    problems = run_batch_mod.left_skin_problems(
        [_experiment("e1", skin), _experiment("e2", skin)],
        _base_of({6986: 6984, 6568: 6567}))
    assert [(item["experiment"], item["slot"]) for item in problems] == [
        ("e1", 0), ("e1", 4), ("e2", 0), ("e2", 4)]


def test_left_skin_problems_without_base_of():
    assert run_batch_mod.left_skin_problems([_experiment("e1", _code(
        [{"p": 0, "r": 6986}]))], None) == []


def test_left_skin_lines_text():
    problems = [{"experiment": "e1", "slot": 0, "race": 6986, "base": 6984,
                 "where": "主精灵"}]
    assert run_batch_mod.left_skin_lines(problems) == [
        "实验「e1」左阵 0 号格的 6986 是皮肤（本体 6984）："
        "精灵试用左阵用未拥有的皮肤会被游戏静默拒绝，请改用本体编号"]
    assert run_batch_mod.left_skin_lines(problems, allow_skins=True)[0].startswith("警告：")


# ---------------------------------------------------------------- main 集成
class _StopAfterConfirm(Exception):
    """`confirm_setup` 的哨兵异常：走到它就说明皮肤检查已放行。"""


def _write_batch(tmp_path, left_code):
    path = tmp_path / "batch.json"
    path.write_text(json.dumps({"name": "皮肤批次", "experiments": [
        {"name": "exp-1", "left_code": left_code,
         "right_code": _code([{"p": 0, "r": 6402}])}]}, ensure_ascii=False),
        encoding="utf-8")
    return path


def _patch_main(monkeypatch, base_of, confirm=None):
    """把 main 的窗口/管理员/资源加载都换成假的（皮肤检查之后的流程由 confirm 决定）。"""
    monkeypatch.setattr(run_batch_mod.win32, "enable_dpi_awareness", lambda: None)
    monkeypatch.setattr(run_batch_mod.win32, "window_title", lambda hwnd: "假窗口")
    monkeypatch.setattr(run_batch_mod.ui, "game_window",
                        lambda *a, **k: (1, 2, (960, 560)))
    monkeypatch.setattr(run_batch_mod.ui, "wait_until_restored", lambda *a, **k: True)
    monkeypatch.setattr(run_batch_mod.ui_trial, "require_trial_viewport", lambda size: None)
    monkeypatch.setattr(run_batch_mod.ui_trial, "calibration_missing", lambda: [])
    monkeypatch.setattr(run_batch_mod.capture, "is_admin", lambda: True)
    monkeypatch.setattr(run_batch_mod, "_load_src",
                        lambda cache_dir: ({"dictionary": {}}, "假版本"))
    monkeypatch.setattr(run_batch_mod, "make_base_of", lambda src: base_of)
    if confirm is not None:
        monkeypatch.setattr(run_batch_mod, "confirm_setup", confirm)


def test_main_exits_2_when_left_has_skin(tmp_path, monkeypatch, capsys):
    skin = _code([{"p": 0, "r": 6986}])
    _patch_main(monkeypatch, _base_of({6986: 6984}),
                confirm=lambda *a, **k: pytest.fail("有皮肤时不该走到 confirm_setup"))
    code = run_batch_mod.main(["--batch", str(_write_batch(tmp_path, skin)),
                               "--out", str(tmp_path / "out")])
    text = capsys.readouterr().out
    assert code == 2
    assert ("实验「exp-1」左阵 0 号格的 6986 是皮肤（本体 6984）："
            "精灵试用左阵用未拥有的皮肤会被游戏静默拒绝，请改用本体编号") in text
    assert "已退出" in text


def test_main_allow_left_skins_warns_and_continues(tmp_path, monkeypatch, capsys):
    skin = _code([{"p": 0, "r": 6986}])

    def confirm(*_args, **_kwargs):
        raise _StopAfterConfirm("已越过皮肤检查")

    _patch_main(monkeypatch, _base_of({6986: 6984}), confirm=confirm)
    with pytest.raises(_StopAfterConfirm):
        run_batch_mod.main(["--batch", str(_write_batch(tmp_path, skin)),
                            "--out", str(tmp_path / "out"), "--allow-left-skins"])
    text = capsys.readouterr().out
    assert "警告：实验「exp-1」左阵 0 号格的 6986 是皮肤（本体 6984）" in text
    assert "已退出" not in text


def test_main_continues_when_left_all_base(tmp_path, monkeypatch, capsys):
    base = _code([{"p": 0, "r": 6400}])

    def confirm(*_args, **_kwargs):
        raise _StopAfterConfirm("已越过皮肤检查")

    _patch_main(monkeypatch, _base_of({6986: 6984}), confirm=confirm)
    with pytest.raises(_StopAfterConfirm):
        run_batch_mod.main(["--batch", str(_write_batch(tmp_path, base)),
                            "--out", str(tmp_path / "out")])
    assert "是皮肤" not in capsys.readouterr().out


def test_dry_run_skips_skin_check(tmp_path, monkeypatch, capsys):
    """--dry-run 现在会离线读资源（英雄技/契约预检），但**左阵皮肤检查仍只在真跑做**（规格 2.1）。"""
    skin = _code([{"p": 0, "r": 6986}])
    monkeypatch.setattr(run_batch_mod, "make_base_of",
                        lambda src: pytest.fail("--dry-run 不该做左阵皮肤检查"))
    monkeypatch.setattr(run_batch_mod, "_load_src_offline",
                        lambda _dir: ({"dictionary": {}}, None))
    code = run_batch_mod.main(["--batch", str(_write_batch(tmp_path, skin)),
                               "--out", str(tmp_path / "out"), "--dry-run"])
    assert code == 0
    assert "是皮肤" not in capsys.readouterr().out


def test_cli_allow_left_skins_and_help_text():
    parser = run_batch_mod._build_parser()
    assert parser.parse_args(["--batch", "b.json", "--out", "o"]).allow_left_skins is False
    assert parser.parse_args(["--batch", "b.json", "--out", "o",
                              "--allow-left-skins"]).allow_left_skins is True
    # 规格要求帮助文字写明：左阵皮肤检查在真跑加载资源后进行
    assert "左阵皮肤检查在真跑加载资源后进行" in parser.format_help()


# ================================================================ 2.2 complete_at
def test_complete_at_returns_latest_segment_time():
    # 乱序：后一段先到（10.0），前一段后到（20.0）
    arrivals = [(0, 10, 20.0), (10, 20, 10.0)]
    assert br_timing.arrival_at(arrivals, 19) == 10.0
    assert br_timing.complete_at(arrivals, 0, 20) == 20.0
    assert br_timing.complete_at(arrivals, 0, 10) == 20.0
    assert br_timing.complete_at(arrivals, 10, 20) == 10.0
    assert br_timing.report_times(arrivals, 0, 20) == (10.0, 20.0)
    # 段有部分重叠（真实数据少见）时也取相交段的最大时间，而不是只取链上的那一段
    assert br_timing.complete_at([(0, 20, 5.0), (5, 10, 9.0)], 0, 20) == 9.0


def test_complete_at_is_none_when_any_byte_in_gap():
    arrivals = [(0, 10, 5.0), (12, 20, 7.0)]
    assert br_timing.complete_at(arrivals, 0, 10) == 5.0
    assert br_timing.complete_at(arrivals, 0, 20) is None     # 10、11 两块在缺口里
    assert br_timing.complete_at(arrivals, 2, 8) == 5.0
    assert br_timing.complete_at(arrivals, 10, 12) is None
    assert br_timing.complete_at(arrivals, 12, 20) == 7.0
    assert br_timing.complete_at(arrivals, 20, 25) is None
    assert br_timing.complete_at([], 0, 5) is None
    assert br_timing.complete_at(arrivals, 5, 5) is None


def test_report_time_prefers_complete_and_flags_gap():
    assert br_timing.report_time({"arrived_at": 10.0, "complete_at": 12.0}) == (12.0, False)
    assert br_timing.report_time({"arrived_at": 10.0, "complete_at": None}) == (10.0, True)
    # 老数据（没有 complete_at 键）按 arrived_at 用，不算「缺口」
    assert br_timing.report_time({"arrived_at": 10.0}) == (10.0, False)
    assert br_timing.report_time({}) == (None, True)


def test_report_line_shows_complete_and_gap_note():
    line = br_timing.report_line(1, {"stream": 0, "offset": 10, "end": 20,
                                     "arrived_at": 100.0, "complete_at": 101.0,
                                     "since_first_packet": 1.0})
    assert "最后一段到达 100.00，完整到达 101.00（抓包开始后 1.00 秒）" in line
    line = br_timing.report_line(1, {"stream": 0, "offset": 10, "end": 20,
                                     "arrived_at": 100.0, "complete_at": None,
                                     "since_first_packet": 1.0})
    assert "最后一段到达 100.00（抓包开始后 1.00 秒）" in line
    assert "消息有缺口，按最后一个字节估算" in line


def test_timing_deltas_and_conclusion_use_complete_at():
    timing = {"battle_entered": 10.0}
    # complete_at 比 arrived_at 晚：按 complete_at 算，差值为正
    reports = [{"arrived_at": 9.0, "complete_at": 11.0}]
    assert br_timing.timing_deltas(reports, timing) == {"battle_entered": 1.0}
    assert "在 battle_entered 之后 1.00 秒到达" in br_timing.conclusion_line(reports, timing)
    # 缺口：退回 arrived_at，并注明「按最后一个字节估算」
    reports = [{"arrived_at": 9.0, "complete_at": None}]
    assert br_timing.timing_deltas(reports, timing) == {"battle_entered": -1.0}
    line = br_timing.conclusion_line(reports, timing)
    assert line.startswith("（消息有缺口，按最后一个字节估算）")
    assert "早于 battle_entered" in line


# ---------------------------------------------------------------- 乱序抓包（端到端）
def _out_of_order_capture():
    """同一帧跨两个 TCP 段：后一段先到（BASE）、前一段后到（BASE+1 秒）。"""
    body = netbuild.POLICY + netbuild.frame(_battle_message())
    cut = len(netbuild.POLICY) + 5
    first_part, second_part = body[:cut], body[cut:]
    frames = [
        # 序号靠后的段先到
        netbuild.ether(netbuild.ip_tcp(SERVER, CLIENT, 8000, 63527,
                                       1000 + len(first_part), second_part)),
        netbuild.ether(netbuild.ip_tcp(SERVER, CLIENT, 8000, 63527, 1000, first_part)),
    ]
    data = netbuild.pcapng(frames, ts_us=BASE_TS_US,
                           ts_us_list=[BASE_TS_US, BASE_TS_US + 1000000])
    return data, cut


def test_br_timing_out_of_order_complete_at(tmp_path, capsys):
    data, cut = _out_of_order_capture()
    result = br_timing.analyze(data, ports=[8000])

    assert result["report_count"] == 1
    report = result["reports"][0]
    assert report["end"] - 1 >= cut                     # 最后一段落在先到的包里
    assert report["arrived_at"] == pytest.approx(BASE_TS)          # 最后一段的时间
    assert report["complete_at"] == pytest.approx(BASE_TS + 1.0)   # 全部到齐的时间
    assert report["since_first_packet"] == pytest.approx(1.0)      # 用 complete_at

    path = tmp_path / "out-of-order.pcapng"
    path.write_bytes(data)
    out = tmp_path / "out.json"
    code = br_timing.main([str(path), "--ports", "8000", "--out", str(out)])
    text = capsys.readouterr().out
    assert code == 0
    assert "最后一段到达 1790863110.00，完整到达 1790863111.00" in text
    assert "抓包开始后 1.00 秒" in text
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["reports"][0]["complete_at"] == pytest.approx(BASE_TS + 1.0)


def test_br_timing_out_of_order_manifest_uses_complete_at(tmp_path, capsys):
    data, _cut = _out_of_order_capture()
    path = tmp_path / "out-of-order.pcapng"
    path.write_bytes(data)
    manifest = {"experiments": [{"name": "exp", "runs": [
        {"name": "trial-a", "timing": {"battle_entered": BASE_TS + 0.25}}]}]}
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    code = br_timing.main([str(path), "--ports", "8000",
                           "--manifest", str(manifest_path), "--run", "trial-a"])
    text = capsys.readouterr().out
    assert code == 0
    # 用 complete_at 算：BASE+1.0 - (BASE+0.25) = +0.75（用 arrived_at 会是 -0.25）
    assert "br - battle_entered = +0.75" in text
    assert "window 模式至少需要 0.75 秒（建议 2.75 秒）" in text


def test_br_timing_in_order_still_equal_times(tmp_path):
    # 顺序到达时 complete_at 与 arrived_at 相同（保持上一单的口径）
    body = netbuild.POLICY + netbuild.frame(_battle_message())
    cut = len(netbuild.POLICY) + 5
    frames = [
        netbuild.ether(netbuild.ip_tcp(SERVER, CLIENT, 8000, 63527, 1000, body[:cut])),
        netbuild.ether(netbuild.ip_tcp(SERVER, CLIENT, 8000, 63527,
                                       1000 + cut, body[cut:])),
    ]
    data = netbuild.pcapng(frames, ts_us=BASE_TS_US,
                           ts_us_list=[BASE_TS_US, BASE_TS_US + 1000000])
    report = br_timing.analyze(data, ports=[8000])["reports"][0]
    assert report["arrived_at"] == pytest.approx(BASE_TS + 1.0)
    assert report["complete_at"] == pytest.approx(BASE_TS + 1.0)
