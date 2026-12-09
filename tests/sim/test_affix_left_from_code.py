# -*- coding: utf-8 -*-
"""攻方阵型加成（affix）必须来自**攻方**阵型代码的顶层 a，不能默认偷用守阵 addpi（2026-12-07）。

三个真 bug：

1. `lineup.pvp_input` 的攻方档位只来自 `left_spec['affix']`，`left_spec` 为 None 时固定 0，
   完全不读阵型代码里的 a —— 校准/复盘时攻方阵型加成永远是 0；
2. `recommend_eval._build_input` / worker 路径在 `affix is None` 时把**守方的 cache.affix**
   当成攻方 left_affix（明确 bug：攻方档位绝不能默认偷用守阵 addpi）；
3. `pvp_calibration.engine_predict` 调 `pvp_input` 时没传 left_spec，因此被静默清零。

最终优先级（三个入口统一）：

| 顺序 | 来源 | pvp_input 的 affix_source | _build_input 的 affix_source |
| ---- | ---- | ---- | ---- |
| 1 | 调用方显式给出的档位 | explicit | explicit |
| 2 | 攻方阵型代码顶层合法的 a | code | code |
| 3 | 都没有 → 0 | default | zero |

用例优先复用 `tests/sim/` 既有桩（`test_fifth_review_pvp.pvp_src/plugins/presets/opponent_stub`、
`test_inputs.ROSTER/CODE`），不另起一套。
"""
import base64

import pytest

from aoqi_client.formation_code import decode, encode
from aoqi_sim import lineup
from aoqi_sim import pvp_calibration as calib
from aoqi_sim import recommend_eval as ev
from aoqi_sim.lineup import LineupError
from tests.sim.test_fifth_review_pvp import (CODE, ROSTER, build, opponent_stub, plugins, presets,
                                             pvp_src)


# ---------------------------------------------------------------- 工具：从既有 CODE 派生档位

def code_with_affix(value=None):
    """拿既有 CODE 的阵型，换（或删）顶层 a；value=None 表示删掉 a。

    这样用例复用同一套图鉴/背包桩（7505/7580/7573/9002/9003/6248 全在 ROSTER 里），
    只有档位一个变量，判别力最强。
    """
    decoded = dict(decode(CODE))
    if value is None:
        decoded.pop("a", None)
    else:
        decoded["a"] = value
    return encode(decoded)


def raw_code(text):
    """裸紧凑文本 → 阵型代码（用来构造非法 a 这种 encode 拒收的输入）。"""
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


def pvp_input_with(code, left_spec=None):
    return lineup.pvp_input(pvp_src(), code, ROSTER, opponent_stub(), "排位赛",
                            presets(), plugins(), left_spec=left_spec)


# ================================================================ 1) affix_from_code 工具本身

@pytest.mark.parametrize("value", [0, 1, 6, 9])
def test_affix_from_code_reads_top_level_a(value):
    assert lineup.affix_from_code(code_with_affix(value)) == value


def test_affix_from_code_returns_none_without_a():
    assert lineup.affix_from_code(code_with_affix(None)) is None


@pytest.mark.parametrize("text", ["{ps[]a10i17}", "{ps[]a-1i17}", "{ps[]axi17}", "{ps[]}"])
def test_affix_from_code_rejects_illegal_a(text):
    """越界（10、-1）、非整数（'x'）与缺失一律 None，绝不猜一个值。"""
    assert lineup.affix_from_code(raw_code(text)) is None


def test_affix_from_code_swallows_decode_failure():
    """解码失败返回 None（不抛）：调用方按 0 处理，绝不因为代码坏掉就崩。"""
    for bad in (None, "", "   ", "不是阵型代码", "AQ。。。LEGEND", 123):
        assert lineup.affix_from_code(bad) is None


def test_affix_helpers_share_one_rule():
    """affix_from_formation 与 affix_from_code 同口径（一个解好码、一个自己解）。"""
    for value in (0, 6, 9):
        assert lineup.affix_from_formation({"a": value}) == value
    assert lineup.affix_from_formation({}) is None
    assert lineup.affix_from_formation({"a": True}) is None       # bool 是 int 的子类，必须挡掉
    assert lineup.affix_from_formation({"a": 10}) is None
    assert lineup.affix_from_formation(None) is None
    assert lineup.affix_from_code(code_with_affix(6)) == 6


# ================================================================ 2) pvp_input：显式 > 代码 > 0

def test_pvp_input_reads_left_affix_from_code():
    """D1 核心：left_spec=None 时攻方档位来自攻方代码顶层 a，不再是写死的 0。"""
    inp, _w, _f = pvp_input_with(code_with_affix(6))
    assert inp["scene"]["formation_affix"]["0"] == 6
    assert inp["scene"]["formation_affix"]["1"] == 3            # 右阵仍是抓包 addpi=3
    assert inp["sources"]["left_spec"]["affix"] == 6
    assert inp["sources"]["left_spec"]["affix_source"] == "code"


@pytest.mark.parametrize("value", [0, 1, 6, 9])
def test_pvp_input_formation_affix_follows_code(value):
    """代码里的 a 改成 0/1/6/9 时，inp 的攻方档位必须精确随之变化。"""
    inp, _w, _f = pvp_input_with(code_with_affix(value))
    assert inp["scene"]["formation_affix"]["0"] == value
    assert inp["sources"]["left_spec"]["affix"] == value


def test_pvp_input_explicit_affix_beats_code():
    """显式 affix 仍然优先并覆盖代码里的 a。"""
    inp, _w, _f = pvp_input_with(code_with_affix(6), left_spec={"affix": 1})
    assert inp["scene"]["formation_affix"]["0"] == 1
    assert inp["sources"]["left_spec"]["affix"] == 1
    assert inp["sources"]["left_spec"]["affix_source"] == "explicit"


def test_pvp_input_explicit_zero_still_beats_code():
    """显式 0 档不能被当成「没给」——必须按**键存在**判定，否则又会回头去读代码。"""
    inp, _w, _f = pvp_input_with(code_with_affix(6), left_spec={"affix": 0})
    assert inp["scene"]["formation_affix"]["0"] == 0
    assert inp["sources"]["left_spec"]["affix_source"] == "explicit"


#: 我方合法阵容（与 CODE 同一套 ps）后面接不同的 a 段：越界 / 负数 / 缺失。
LEGAL_PREFIX = "{v0sc{h{i306260}p{i808001}}ps[{p0r7505}{ar2p1r7580a{p1r7573}}]"


@pytest.mark.parametrize("suffix", ["a10i17}", "a-1i17}", "i17}"])
def test_pvp_input_illegal_code_a_falls_back_to_zero(suffix):
    """代码没有合法 a（越界 10、负数 -1、缺失）→ 0 档、来源 default。"""
    inp, _w, _f = lineup.pvp_input(pvp_src(), raw_code(LEGAL_PREFIX + suffix), ROSTER,
                                   opponent_stub(), "排位赛", presets(), plugins())
    assert inp["scene"]["formation_affix"]["0"] == 0
    assert inp["sources"]["left_spec"]["affix_source"] == "default"


def test_pvp_input_code_without_a_is_zero():
    """干净口径：代码里根本没有 a → 0 档、来源 default。"""
    inp, _w, _f = pvp_input_with(code_with_affix(None))
    assert inp["scene"]["formation_affix"]["0"] == 0
    assert inp["sources"]["left_spec"]["affix_source"] == "default"


def test_pvp_input_invalid_explicit_affix_is_an_error():
    """非法显式值不静默吞成 0（那正是旧 bug 的形态），直接报中文错误。"""
    for bad in (True, 10, -1, "6", 1.5):
        with pytest.raises(LineupError):
            pvp_input_with(code_with_affix(6), left_spec={"affix": bad})


def test_trial_input_behavior_unchanged():
    """`_scene_for` 是 trial_input 与 pvp_input 共用的：试用双方手摆 affix 的语义不变。

    试用里 affix 由双方 Side 自己给（不是阵型代码），所以 D1 的解析只作用于 pvp_input，
    这里用两个不同档位锁住「共用的 _scene_for 没被改动波及」。
    """
    from tests.sim.test_lineup import side, trial_src

    left = side([{"p": 0, "r": 6982}], affix=4)
    right = side([{"p": 0, "r": 6982}], affix=2)
    inp, _w = lineup.trial_input(trial_src(), left, right, "精灵试用", {}, {})
    assert inp["scene"]["formation_affix"] == {"0": 4, "1": 2}
    # 反过来也成立：换档位就换场景值（证明走的是 Side 里的值，不是任何代码回落）
    swapped, _w2 = lineup.trial_input(trial_src(), side([{"p": 0, "r": 6982}], affix=0),
                                      side([{"p": 0, "r": 6982}], affix=9), "精灵试用", {}, {})
    assert swapped["scene"]["formation_affix"] == {"0": 0, "1": 9}


# ================================================================ 3) recommend_eval：攻方不偷守阵

def _cache():
    """用既有桩建一个守阵缓存（addpi=3，所以 cache.affix=3）。"""
    ctx = {"src": pvp_src(), "plugins": plugins(), "presets": presets(),
           "roster": ROSTER, "handler_races": (), "offline": True}
    return ev.DefenderCache(ctx, opponent_stub(), "排位赛")


def test_build_input_uses_code_affix_not_defender_affix():
    """回归本 bug：旧实现 affix=None 时给攻方 6（守阵档位），新实现在给攻方代码里的 2。"""
    cache = _cache()
    assert cache.affix == 3, "守阵 addpi 必须是 3 才有判别力"
    inp, _w = ev._build_input(cache, code_with_affix(2))
    assert inp["scene"]["formation_affix"]["0"] == 2, "攻方档位必须来自攻方代码"
    assert inp["scene"]["formation_affix"]["1"] == 3, "守方仍然用 cache.affix"
    assert inp["sources"]["left_spec"]["affix"] == 2
    assert inp["sources"]["left_spec"]["affix_source"] == "code"


def test_build_input_never_falls_back_to_defender_affix():
    """代码里没有 a 时攻方是 0，**不是**守阵的 3。"""
    cache = _cache()
    inp, _w = ev._build_input(cache, code_with_affix(None))
    assert inp["scene"]["formation_affix"]["0"] == 0
    assert inp["scene"]["formation_affix"]["1"] == 3
    assert inp["sources"]["left_spec"]["affix_source"] == "zero"


def test_build_input_explicit_affix_still_wins():
    """显式 affix=7 仍覆盖代码里的 a。"""
    cache = _cache()
    inp, _w = ev._build_input(cache, code_with_affix(2), 7)
    assert inp["scene"]["formation_affix"]["0"] == 7
    assert inp["sources"]["left_spec"]["affix_source"] == "explicit"


def test_build_input_returns_tuple_by_public_entry():
    """公开入口 `build_input` 与实现体同口径（记忆化包装不改结果）。"""
    cache = _cache()
    public, _w = ev.build_input(cache, code_with_affix(6))
    direct, _w2 = ev._build_input(cache, code_with_affix(6))
    assert public["scene"]["formation_affix"] == direct["scene"]["formation_affix"]
    assert public["sources"]["left_spec"] == direct["sources"]["left_spec"]


# ================================================================ 4) worker 路径同一套规则

def _worker(cache):
    """就地把桩缓存登记成 Worker 状态（不加载真实资源、不起进程）。"""
    ev.prime_worker(cache.context, cache, mode=None, bans=None)
    return ev.worker_state()


def test_worker_eval_uses_code_affix():
    """worker 路径 affix=None 时同样按 显式 > 代码 a > 0，不再偷 cache.affix。"""
    cache = _cache()
    _worker(cache)
    reply = ev.worker_eval({"index": 0, "code": code_with_affix(2), "affix": None, "seeds": [0]})
    assert reply.get("error") is None, reply.get("error")
    built = ev._WORKER["inputs"][(code_with_affix(2), 2)]
    assert built["scene"]["formation_affix"] == {"0": 2, "1": 3}


def test_worker_eval_cache_key_uses_effective_affix():
    """缓存键用**解析出的生效值**：None 与「显式给代码档位」必须命中同一份装配。"""
    cache = _cache()
    _worker(cache)
    code = code_with_affix(2)
    ev.worker_eval({"index": 0, "code": code, "affix": None, "seeds": [0]})
    ev.worker_eval({"index": 1, "code": code, "affix": 2, "seeds": [0]})
    assert list(ev._WORKER["inputs"]) == [(code, 2)]
    assert ev._WORKER["stats"]["candidates_built"] == 1


def test_worker_eval_explicit_affix_beats_code():
    cache = _cache()
    _worker(cache)
    code = code_with_affix(2)
    ev.worker_eval({"index": 0, "code": code, "affix": 7, "seeds": [0]})
    built = ev._WORKER["inputs"][(code, 7)]
    assert built["scene"]["formation_affix"] == {"0": 7, "1": 3}


def test_worker_eval_code_without_a_is_zero():
    cache = _cache()
    _worker(cache)
    code = code_with_affix(None)
    ev.worker_eval({"index": 0, "code": code, "affix": None, "seeds": [0]})
    assert ev._WORKER["inputs"][(code, 0)]["scene"]["formation_affix"] == {"0": 0, "1": 3}


def test_worker_verify_reports_affix_source():
    """复验路径也把攻方档位的来源报出来（两条口径同档位才可比）。"""
    cache = _cache()
    _worker(cache)
    out = ev.worker_verify({"index": 0, "code": code_with_affix(2), "affix": None, "seeds": [0]})
    assert out.get("error") is None, out.get("error")
    assert out["affix"] == 2 and out["affix_source"] == "code"
    assert out["mismatch"] is None, out["mismatch"]


# ================================================================ 5) engine_predict：攻方 a 贯通

def _engine_sample(tmp_path, code=None, **overrides):
    """engine_predict 的最小样本（复用既有构造：可读背包 + cf/records）。"""
    roster = tmp_path / "roster.json"
    roster.write_text('{"pets": []}', encoding="utf-8")
    sample = {"scene": "rank", "actual_winner": 0,
              "attacker_formation_code": code or CODE,
              "attacker_roster_path": str(roster),
              "defender": {"cf": {"ps": [{"p": 0, "r": 7505}]},
                           "records": {1: {"id": 1, "r": 7505}}}}
    sample.update(overrides)
    return sample


def test_engine_predict_passes_attacker_affix_from_code(monkeypatch, tmp_path):
    """D2：engine_predict 不传 left_spec，攻方 a 必须从样本代码读到并进 scene.formation_affix['0']。"""
    captured = {}

    def fake_pvp_input(src, code, roster, opponent, scene_name, presets, plugins, **kwargs):
        captured["code"] = code
        captured["kwargs"] = kwargs
        raise RuntimeError("stop-here")              # 用异常短路，只验传给引擎的档位

    monkeypatch.setattr("aoqi_sim.lineup.pvp_input", fake_pvp_input)
    monkeypatch.setattr(calib, "load_roster", lambda path: {"pets": []})
    sample = _engine_sample(tmp_path, code=code_with_affix(6))
    with pytest.raises(calib.EngineUnavailable, match="stop-here"):
        calib.engine_predict(sample, src={"ok": True}, plugins={"ok": True}, seeds=(0,))
    # 没传 left_spec（这是校准路径的现状）——于是攻方档位只能由 pvp_input 自己从代码读
    assert "left_spec" not in captured["kwargs"]
    assert lineup.affix_from_code(captured["code"]) == 6


def test_engine_predict_input_check_reports_attacker_affix(monkeypatch, tmp_path):
    """engine_predict 的 input_check 带攻方档位与来源，报告里看得见「档位没被清零」。"""
    fake_inp = {"units": [], "sources": {}}

    def fake_pvp_input(src, code, roster, opponent, scene_name, presets, plugins, **kwargs):
        return fake_inp, [], None

    def fake_run_batch(inp, plugins, n, seed, on_battle=None):
        return {"battles": [{"i": 0, "seed": seed, "winner": 0, "reason": "测试",
                             "rounds": 3, "error": None}]}

    monkeypatch.setattr("aoqi_sim.lineup.pvp_input", fake_pvp_input)
    monkeypatch.setattr("aoqi_sim.batch.run_batch", fake_run_batch)
    monkeypatch.setattr(calib, "load_roster", lambda path: {"pets": []})
    sample = _engine_sample(tmp_path, code=code_with_affix(6))
    result = calib.engine_predict(sample, src={"ok": True}, plugins={"ok": True}, seeds=(0,))
    check = result["input_check"]
    assert check["attacker_affix"] == 6
    assert check["attacker_affix_source"] == "code"


def test_engine_predict_input_check_without_affix_in_code(monkeypatch, tmp_path):
    """代码里没有 a 时如实报 None + default（不伪造一个档位）。"""
    def fake_pvp_input(src, code, roster, opponent, scene_name, presets, plugins, **kwargs):
        return {"units": [], "sources": {}}, [], None

    def fake_run_batch(inp, plugins, n, seed, on_battle=None):
        return {"battles": [{"i": 0, "seed": seed, "winner": 1, "reason": "测试",
                             "rounds": 2, "error": None}]}

    monkeypatch.setattr("aoqi_sim.lineup.pvp_input", fake_pvp_input)
    monkeypatch.setattr("aoqi_sim.batch.run_batch", fake_run_batch)
    monkeypatch.setattr(calib, "load_roster", lambda path: {"pets": []})
    sample = _engine_sample(tmp_path, code=code_with_affix(None))
    result = calib.engine_predict(sample, src={"ok": True}, plugins={"ok": True}, seeds=(0,))
    check = result["input_check"]
    assert check["attacker_affix"] is None
    assert check["attacker_affix_source"] == "default"




# ================================================================ 6) 求解器 / 推荐器：对称假设显式化

def test_solver_and_recommend_declare_defender_same_affix():
    """R2-B3 产品口径保留（未指定时按守阵同款），但必须**显式化**并能在报告里认出。

    旧实现的风险不是「按守阵同款」这个产品假设，而是它藏在下游兜底里：
    `_build_input(affix=None)` 直接吃 `cache.affix`，于是「没指定」与「读攻方代码」
    两种语义无法区分。这里用源码级断言锁住「显式化」这个契约本身。"""
    # 2026-12-09：改用**直接读源文件**而不是 `inspect.getsource(func)`。
    # 原因：`inspect.getsource` 走 `linecache`，同一 pytest 进程里跑多个测试文件时，
    # 若 `runner.py` 在进程生命周期内被重新导入 / 缓存，`getsource` 会拿到**别的函数**的
    # 源码块（实测在整批跑时偶发返回 `load_pool_defenders` 的文本，单独跑却通过）。
    # 这条用例锁的是「源码里确实有这段契约」，读文件与 getsource 语义等价且不受缓存影响。
    import os

    from aoqi_sim.solver import runner as runner_mod

    with open(runner_mod.__file__, "r", encoding="utf-8") as stream:
        text = stream.read()
    # 2026-12-07：旧版局部搜索（aoqi_sim.recommend）已删除，契约只锁新求解器两条入口。
    for name in ("solve_single", "solve_pool"):
        assert "def %s(" % name in text, name
    assert text.count("affix_source") >= 4, "affix_source 的显式化痕迹太少"
    assert "defender_same_as_attacker" in text
    # 求解器两条入口都必须把守阵档位当成显式整数往下传（不能留 None）
    assert "affix = int(getattr(cache, \"affix\", 0) or 0)" in text
    assert "_anchor_affix" in text


def test_build_input_source_is_zero_but_pvp_input_is_default():
    """两个入口对「代码里没有 a」的措辞不同（zero / default），语义相同：都是 0 档。"""
    cache = _cache()
    code = code_with_affix(None)
    cached, _w = ev._build_input(cache, code)
    assert cached["sources"]["left_spec"]["affix_source"] == "zero"
    assert cached["sources"]["left_spec"]["affix"] == 0
    full, _w2, _f = pvp_input_with(code)
    assert full["sources"]["left_spec"]["affix_source"] == "default"
    assert full["sources"]["left_spec"]["affix"] == 0
    # 两者对战斗的影响必须完全一致（都是 0 档）
    assert cached["scene"]["formation_affix"] == full["scene"]["formation_affix"]

    """样本缺代码 / 代码解不开 / 越界 a 一律 None（不抛，绝不臆造档位）。"""
    assert calib.attacker_affix_of({}) is None
    assert calib.attacker_affix_of(None) is None
    assert calib.attacker_affix_of({"attacker_formation_code": ""}) is None
    assert calib.attacker_affix_of({"attacker_formation_code": "AQ。。。LEGEND"}) is None
    assert calib.attacker_affix_of({"attacker_formation_code": raw_code("{ps[]a10i17}")}) is None
    for value in (0, 1, 6, 9):
        assert calib.attacker_affix_of({"attacker_formation_code": code_with_affix(value)}) == value


# ================================================================ 6) 求解器 / 推荐器：对称假设显式化

def test_solver_and_recommend_declare_defender_same_affix():
    """R2-B3 产品口径保留（未指定时按守阵同款），但必须**显式化**并能在报告里认出。

    旧实现的风险不是「按守阵同款」这个产品假设，而是它藏在下游兜底里：
    `_build_input(affix=None)` 直接吃 `cache.affix`，于是「没指定」与「读攻方代码」
    两种语义无法区分。这里用源码级断言锁住「显式化」这个契约本身。"""
    from aoqi_sim.solver import runner as runner_mod

    # 同上：读源文件（`inspect.getsource` 在多文件同进程时会命中 linecache 旧块）。
    with open(runner_mod.__file__, "r", encoding="utf-8") as stream:
        text = stream.read()
    for name in ("solve_single", "solve_pool"):
        assert "def %s(" % name in text, name
    assert text.count("affix_source") >= 4
    assert "defender_same_as_attacker" in text
    # 求解器与推荐器都必须把守阵档位当成**显式整数**往下传（不留 None 给下游兜底）
    assert "affix = int(getattr(cache, \"affix\", 0) or 0)" in text
    assert "_anchor_affix" in text


def test_build_input_source_is_zero_but_pvp_input_is_default():
    """两个入口对「代码里没有 a」的措辞不同（zero / default），语义相同：都是 0 档。"""
    cache = _cache()
    code = code_with_affix(None)
    cached, _w = ev._build_input(cache, code)
    assert cached["sources"]["left_spec"]["affix_source"] == "zero"
    assert cached["sources"]["left_spec"]["affix"] == 0
    full, _w2, _f = pvp_input_with(code)
    assert full["sources"]["left_spec"]["affix_source"] == "default"
    assert full["sources"]["left_spec"]["affix"] == 0
    # 两者对战斗的影响必须完全一致（都是 0 档）
    assert cached["scene"]["formation_affix"] == full["scene"]["formation_affix"]

