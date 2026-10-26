# -*- coding: utf-8 -*-
"""阵型加成修复（2026-10-26 规格 B：右阵生效与取整）的单元测试。

- 引擎：比例类阵型加成（1/2/3 档）按 `floor(面板[属性] × 比例)` 折成定值；规则
  `formation_affix_rounding="exact"` 回到旧算法（加到 rate 上）；定值/力量两种档位不变；
- `battle_sim_main.from-report`：`--right-affix` 优先于对手 `addpi`、`--right-code` 只在
  `--trial` 下生效、`--code` 的顶层 `a` 作为左阵加成；右阵代码取不到加成时退出码 2。

不读 capture/ output/ cache/，资源与 `from_report` 都用桩。
"""
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import battle_sim_main as app                                     # noqa: E402
from aoqi_client.formation_code import game_encode                 # noqa: E402
from aoqi_sim.engine import Engine                                # noqa: E402
from aoqi_sim.model import InputError                             # noqa: E402
from aoqi_sim.rules import DEFAULT_RULES, RULE_STATUS, merge_rules  # noqa: E402
from tests.sim.simbuild import make_input, make_unit              # noqa: E402


def _code(pets, affix=None):
    obj = {"v": 0, "ps": pets, "i": 17}
    if affix is not None:
        obj["a"] = affix
    return game_encode(obj)


# ================================================================ 引擎：取整
def _engine_with_affix(affix, rules=None, **unit_kwargs):
    actor = make_unit(0, 1, 0, **unit_kwargs)
    scene = {"formation_affix": {"0": affix, "1": 0}}
    if rules is not None:
        scene["rules"] = rules
    eng = Engine(make_input([actor, make_unit(1, 2, 0)], **scene), {},
                 handlers={}, scene_handlers={})
    eng.begin()
    return eng


def test_formation_affix_rate_floors_by_default():
    # 规格 B2：超物攻 1,082,074 × 5% = 54,103.7 → floor 54,103，加完是 1,136,177
    eng = _engine_with_affix(1, pa=1082074, ma=100)
    assert eng.units["0:1"].stat("超物攻") == 1136177
    assert eng.units["0:1"].stat("超物攻") != 1082074 * 1.05
    # 日志里是定值（flat）而不是比例
    events = [event for event in eng.log
              if event.get("source") == "阵型加成" and event.get("unit") == "0:1"]
    assert len(events) == 1
    assert events[0]["mode"] == "flat" and events[0]["value"] == 54103


def test_formation_affix_rate_exact_rule_keeps_old_algorithm():
    eng = _engine_with_affix(1, rules={"formation_affix_rounding": "exact"},
                             pa=1082074, ma=100)
    assert eng.units["0:1"].stat("超物攻") == pytest.approx(1082074 * 1.05)
    events = [event for event in eng.log
              if event.get("source") == "阵型加成" and event.get("unit") == "0:1"]
    assert events[0]["mode"] == "rate" and events[0]["value"] == 0.05


def test_formation_affix_defence_floors_each_stat():
    # 规格 B2：超物防 404,656 × 10% = 40,465.6 → floor 40,465
    eng = _engine_with_affix(3, pd=404656, md=100000)
    assert eng.units["0:1"].stat("超物防") == 404656 + 40465
    assert eng.units["0:1"].stat("超魔防") == 100000 + 10000


def test_formation_affix_team_one_also_applies_and_floors():
    # 规格 B2：队 1（右阵）同样生效——`--right-affix 1` 写进 scene.formation_affix["1"]
    actor = make_unit(0, 1, 0)
    target = make_unit(1, 2, 0, pa=1082074, ma=100)
    eng = Engine(make_input([actor, target], formation_affix={"0": 0, "1": 1}), {},
                 handlers={}, scene_handlers={})
    eng.begin()
    assert eng.units["0:1"].stat("超物攻") == 600        # 队 0 无加成
    assert eng.units["1:2"].stat("超物攻") == 1136177    # 队 1 取整后逐点相等


def test_formation_affix_flat_and_power_modes_unchanged():
    eng = _engine_with_affix(4, pa=1000)
    assert eng.units["0:1"].mod("暴击率") == pytest.approx(0.15)
    eng = _engine_with_affix(7, pa=1000)
    assert eng.powers[("0:1", "强化之力")] == 50
    assert eng.units["0:1"].mod("闪避率") == pytest.approx(0.2)


def test_formation_affix_rounding_rule_registered():
    assert DEFAULT_RULES["formation_affix_rounding"] == "floor"
    assert merge_rules({"formation_affix_rounding": "exact"})["formation_affix_rounding"] == "exact"
    with pytest.raises(InputError, match="formation_affix_rounding"):
        merge_rules({"formation_affix_rounding": "乱写"})
    # 依据写进 RULE_STATUS（规格 B2）
    assert "b1-ji-right-2" in RULE_STATUS["阵型加成取整"]
    assert "b1-ji-right-2" in RULE_STATUS["阵型加成"]


# ================================================================ 右阵加成：纯函数
def _ns(**kwargs):
    base = {"right_affix": None, "right_code": None}
    base.update(kwargs)
    return types.SimpleNamespace(**base)


def test_right_affix_prefers_explicit_over_opponent_addpi():
    warnings = []
    assert app.right_affix_of(_ns(right_affix=4), False, 3, True, warnings) == 4
    assert warnings == ["敌方阵型加成取自 --right-affix=4"]


def test_right_affix_explicit_in_trial_has_no_warning():
    warnings = []
    assert app.right_affix_of(_ns(right_affix=4), True, None, False, warnings) == 4
    assert warnings == []


def test_right_affix_from_code_in_trial():
    code = _code([{"p": 0, "r": 6400}], affix=5)
    warnings = []
    assert app.right_affix_of(_ns(right_code=code), True, None, False, warnings) == 5
    assert warnings == []


def test_right_affix_code_ignored_outside_trial():
    code = _code([{"p": 0, "r": 6400}], affix=5)
    warnings = []
    assert app.right_affix_of(_ns(right_code=code), False, 3, True, warnings) == 3
    assert any("--right-code 只在试用模式" in message for message in warnings)
    assert any("addpi=3" in message for message in warnings)


def test_right_affix_falls_back_to_opponent_addpi():
    warnings = []
    assert app.right_affix_of(_ns(), False, 3, True, warnings) == 3
    assert warnings == ["敌方阵型加成取自对手阵容 addpi=3（编号对应待验证）"]
    assert app.right_affix_of(_ns(), True, None, False, []) == 0
    assert app.right_affix_of(_ns(), False, None, False, []) == 0


def test_right_affix_code_missing_a_raises():
    code = _code([{"p": 0, "r": 6400}])          # 没写 a
    with pytest.raises(app.AffixCodeError, match="没有阵型加成"):
        app.right_affix_of(_ns(right_code=code), True, None, False, [])


def test_right_affix_code_out_of_range_raises():
    code = _code([{"p": 0, "r": 6400}], affix=12)
    with pytest.raises(app.AffixCodeError, match="不是 0–9"):
        app.right_affix_of(_ns(right_code=code), True, None, False, [])


def test_right_affix_code_invalid_code_raises():
    with pytest.raises(app.AffixCodeError, match="不合法"):
        app.right_affix_of(_ns(right_code="不是代码"), True, None, False, [])


def test_affix_from_decoded_ignores_missing_and_invalid():
    assert app._affix_from_decoded({"a": 3}) == 3
    assert app._affix_from_decoded({"a": 0}) == 0
    assert app._affix_from_decoded({}) is None
    assert app._affix_from_decoded({"a": 12}) is None
    assert app._affix_from_decoded({"a": True}) is None
    assert app._affix_from_decoded(None) is None


# ================================================================ from-report 命令
def write(path, data):
    import json
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(path)


def inspection_file(tmp_path):
    return write(tmp_path / "insp.json",
                 {"status": "found", "capture_complete": True, "battles": [{}]})


def stub_source(monkeypatch):
    """资源与 from_report 都换成桩（禁止联网），只检查解析出的 scene。"""
    captured = {}

    def fake_from_report(*args, **kwargs):
        captured.update(kwargs)
        return make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), []

    monkeypatch.setattr(app, "fetch_all",
                        lambda downloader, keys=None: types.SimpleNamespace(files={}))
    monkeypatch.setattr(app, "load_sources",
                        lambda files, provenance=None: {"skills": {}, "cfg": None})
    monkeypatch.setattr(app, "from_report", fake_from_report)
    return captured


def test_from_report_code_affix_feeds_left_side(tmp_path, monkeypatch):
    captured = stub_source(monkeypatch)
    code = _code([{"p": 0, "r": 6400}], affix=2)
    assert app.main(["from-report", "--inspection", inspection_file(tmp_path),
                     "--out", str(tmp_path / "in.json"), "--cache", str(tmp_path / "cache"),
                     "--trial", "--code", code]) == 0
    assert captured["scene"]["formation_affix"] == {"0": 2, "1": 0}


def test_from_report_affix_beats_code_affix(tmp_path, monkeypatch):
    captured = stub_source(monkeypatch)
    code = _code([{"p": 0, "r": 6400}], affix=2)
    assert app.main(["from-report", "--inspection", inspection_file(tmp_path),
                     "--out", str(tmp_path / "in.json"), "--cache", str(tmp_path / "cache"),
                     "--trial", "--code", code, "--affix", "7"]) == 0
    assert captured["scene"]["formation_affix"] == {"0": 7, "1": 0}


def test_from_report_right_affix_wins_over_right_code(tmp_path, monkeypatch):
    captured = stub_source(monkeypatch)
    right = _code([{"p": 0, "r": 6402}], affix=5)
    assert app.main(["from-report", "--inspection", inspection_file(tmp_path),
                     "--out", str(tmp_path / "in.json"), "--cache", str(tmp_path / "cache"),
                     "--trial", "--right-code", right, "--right-affix", "3"]) == 0
    assert captured["scene"]["formation_affix"]["1"] == 3


def test_from_report_right_code_feeds_right_side(tmp_path, monkeypatch):
    captured = stub_source(monkeypatch)
    right = _code([{"p": 0, "r": 6402}], affix=5)
    assert app.main(["from-report", "--inspection", inspection_file(tmp_path),
                     "--out", str(tmp_path / "in.json"), "--cache", str(tmp_path / "cache"),
                     "--trial", "--right-code", right]) == 0
    assert captured["scene"]["formation_affix"]["1"] == 5


def test_from_report_bad_right_code_exits_2_without_network(tmp_path, monkeypatch, capsys):
    def no_network(*_args, **_kwargs):
        raise AssertionError("--right-code 不合法时不该加载资源")

    monkeypatch.setattr(app, "fetch_all", no_network)
    right = _code([{"p": 0, "r": 6402}])          # 没有顶层 a
    code = app.main(["from-report", "--inspection", inspection_file(tmp_path),
                     "--out", str(tmp_path / "in.json"), "--cache", str(tmp_path / "cache"),
                     "--trial", "--right-code", right])
    text = capsys.readouterr().out
    assert code == 2
    assert "失败：" in text and "右阵" in text and "没有阵型加成" in text
    assert not (tmp_path / "in.json").exists()


def test_from_report_right_affix_warns_outside_trial(tmp_path, monkeypatch, capsys):
    stub_source(monkeypatch)
    assert app.main(["from-report", "--inspection", inspection_file(tmp_path),
                     "--out", str(tmp_path / "in.json"), "--cache", str(tmp_path / "cache"),
                     "--right-affix", "3"]) == 0
    assert "警告：敌方阵型加成取自 --right-affix=3" in capsys.readouterr().out


def test_from_report_right_code_warns_outside_trial(tmp_path, monkeypatch, capsys):
    captured = stub_source(monkeypatch)
    right = _code([{"p": 0, "r": 6402}], affix=5)
    assert app.main(["from-report", "--inspection", inspection_file(tmp_path),
                     "--out", str(tmp_path / "in.json"), "--cache", str(tmp_path / "cache"),
                     "--right-code", right]) == 0
    # 非试用模式：右阵代码被忽略、右阵保持 0
    assert captured["scene"]["formation_affix"]["1"] == 0
    assert "警告：--right-code 只在试用模式（--trial）下生效，已忽略" in capsys.readouterr().out


def test_from_report_help_mentions_priority():
    import contextlib
    import io
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        with pytest.raises(SystemExit):
            app.main(["from-report", "--help"])
    help_text = buffer.getvalue()
    assert "优先于对手阵容 addpi" in help_text
    assert "只在 --trial 下生效" in help_text
    assert "没给时取 --code 顶层的 a" in help_text
