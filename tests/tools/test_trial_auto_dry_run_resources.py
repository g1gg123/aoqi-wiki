# -*- coding: utf-8 -*-
"""`run_batch.py --dry-run` 的离线资源级预检（2026-11-12 主人实跑第 ① 章被拦的回归）。

事实：真跑在加载资源后拦下「n3-3atk-b 左阵英雄技没写 307605」，而同一批次 `--dry-run` 报全绿
（旧版 `_dry_run` 只跑 `precheck.precheck_experiment`，完全不加载资源）。这里锁住修复后的语义：

- `--dry-run` 用**离线缓存**（`offline_fetch` + `load_sources`，不联网）读资源，然后跑同一组
  `hero_skill_problems` / `summoner_problems` 判据与说明行，退出码与真跑一致（问题 ⇒ 2）；
- 资源不可用时退回旧的「只查代码」行为，但必须明确打印提示，不得静默跳过；
- `--dry-run-resources` 要求资源可用，读不到就 3；
- 全程不调用联网的 `fetch_all`，也不驱动游戏。

全部用合成数据：资源加载与批次都用假对象，不碰真实网络/游戏。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client.formation_code import game_encode          # noqa: E402
from tools.trial_auto import run_batch as run_batch_mod     # noqa: E402


def _code(pets):
    """官方编码器造一串合法阵型代码；pets 是官方 ps[] 项，可带 sc.h.i 之外的字段。"""
    obj = {"v": 0, "ps": pets, "i": 17, "a": 0}
    return game_encode(obj)


def _code_with_hero(pets, hero_skill):
    obj = {"v": 0, "ps": pets, "sc": {"h": {"i": hero_skill}}, "i": 17, "a": 0}
    return game_encode(obj)


def _write_batch(tmp_path, experiments, name="测试批次"):
    path = tmp_path / (name + ".json")
    path.write_text(json.dumps({"name": name, "experiments": experiments},
                               ensure_ascii=False), encoding="utf-8")
    return path


def _fake_src(pets):
    """最迷你 src：只给 dictionary（`hero_candidates` 与 `_pet_of` 读它）。"""
    return {"dictionary": {str(race): dict(record, raceId=race) for race, record in pets.items()}}


def _no_network(monkeypatch):
    """`--dry-run` 全程不许联网：联网入口一被调用就失败。"""
    def _boom(*_args, **_kwargs):
        raise AssertionError("--dry-run 不许联网（fetch_all 被调用）")
    monkeypatch.setattr(run_batch_mod, "fetch_all", _boom)


# ================================================================ 退回与提示
def test_dry_run_without_resources_falls_back_and_warns(tmp_path, monkeypatch, capsys):
    """离线资源读不到：退回只查代码（退出码 0），但必须明确提示「资源不可用」。"""
    _no_network(monkeypatch)

    def _no_cache(*_args, **_kwargs):
        raise RuntimeError("缓存里没有 start.xml")

    monkeypatch.setattr(run_batch_mod, "offline_fetch", _no_cache)
    path = _write_batch(tmp_path, [{"name": "e1", "left_code": _code([{"p": 0, "r": 6400}]),
                                    "right_code": _code([{"p": 0, "r": 6402}])}])
    code = run_batch_mod.main(["--batch", str(path), "--out", str(tmp_path / "out"), "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0
    assert "资源不可用，英雄技/契约未查" in out
    assert "--dry-run-resources" in out      # 提示怎么确认资源
    assert "只做了预检" in out


def test_dry_run_resources_requires_resources(tmp_path, monkeypatch, capsys):
    """`--dry-run-resources`：资源读不到时不许退回，直接 3。"""
    _no_network(monkeypatch)

    def _no_cache(*_args, **_kwargs):
        raise RuntimeError("缓存里没有 start.xml")

    monkeypatch.setattr(run_batch_mod, "offline_fetch", _no_cache)
    path = _write_batch(tmp_path, [{"name": "e1", "left_code": _code([{"p": 0, "r": 6400}]),
                                    "right_code": _code([{"p": 0, "r": 6402}])}])
    code = run_batch_mod.main(["--batch", str(path), "--out", str(tmp_path / "out"),
                               "--dry-run-resources"])
    out = capsys.readouterr().out
    assert code == 3
    assert "资源不可用，英雄技/契约未查" in out


# ================================================================ 英雄技
def test_dry_run_reports_missing_hero_skill(tmp_path, monkeypatch, capsys):
    """有资源时：代码没写英雄技而上阵英雄有 ⇒ 与真跑同一句提示、退出码 2。"""
    _no_network(monkeypatch)
    src = _fake_src({6400: {"job": "29-24", "heroSkillNo": 307605, "orgName": "薇斯佩拉"},
                     6402: {"job": "22", "orgName": "普通"}})
    monkeypatch.setattr(run_batch_mod, "_load_src_offline", lambda _dir: (src, "测试版本"))
    path = _write_batch(tmp_path, [{"name": "n3-3atk-b",
                                    "left_code": _code([{"p": 0, "r": 6400}]),
                                    "right_code": _code([{"p": 0, "r": 6402}])}])
    code = run_batch_mod.main(["--batch", str(path), "--out", str(tmp_path / "out"), "--dry-run"])
    out = capsys.readouterr().out
    assert code == 2
    assert "实验「n3-3atk-b」左阵代码英雄技写的是 无，但上阵英雄的英雄技是 307605" in out
    assert "已退出：请改好代码里的英雄技或契约后重跑。" in out


def test_dry_run_passes_when_hero_skill_matches(tmp_path, monkeypatch, capsys):
    """代码写了正确的英雄技：预检通过、退出码 0。"""
    _no_network(monkeypatch)
    src = _fake_src({6400: {"job": "29-24", "heroSkillNo": 307605, "orgName": "薇斯佩拉"},
                     6402: {"job": "22", "orgName": "普通"}})
    monkeypatch.setattr(run_batch_mod, "_load_src_offline", lambda _dir: (src, "测试版本"))
    path = _write_batch(tmp_path, [{"name": "e1",
                                    "left_code": _code_with_hero([{"p": 0, "r": 6400}], 307605),
                                    "right_code": _code([{"p": 0, "r": 6402}])}])
    code = run_batch_mod.main(["--batch", str(path), "--out", str(tmp_path / "out"), "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0
    assert "[资源预检通过] 英雄技、召唤师契约都没有问题" in out


# ================================================================ 召唤师契约
def test_dry_run_reports_summoner_without_contract(tmp_path, monkeypatch, capsys):
    """有资源时：召唤师格子没写契约 ⇒ 报出并退出码 2。"""
    _no_network(monkeypatch)
    src = _fake_src({6400: {"job": "26-22", "orgName": "万始归终·极"}})
    monkeypatch.setattr(run_batch_mod, "_load_src_offline", lambda _dir: (src, "测试版本"))
    path = _write_batch(tmp_path, [{"name": "b2",
                                    "left_code": _code([{"p": 0, "r": 6400}]),
                                    "right_code": _code([{"p": 0, "r": 6400}])}])
    code = run_batch_mod.main(["--batch", str(path), "--out", str(tmp_path / "out"), "--dry-run"])
    out = capsys.readouterr().out
    assert code == 2
    assert "是召唤师，代码没写契约" in out
    assert "万始归终·极" in out


# ================================================================ 语义与兼容
def test_dry_run_never_drives_game_and_never_networks(tmp_path, monkeypatch, capsys):
    """不驱动游戏、不联网：窗口查找/管理员检查/抓包都不该被调用。"""
    _no_network(monkeypatch)
    monkeypatch.setattr(run_batch_mod, "_load_src_offline", lambda _dir: ({"dictionary": {}}, None))
    for name in ("win32", "ui", "capture", "runner"):
        module = getattr(run_batch_mod, name)
        monkeypatch.setattr(module, "game_window",
                            lambda *_a, **_k: pytest.fail("--dry-run 不该找窗口"), raising=False)
        monkeypatch.setattr(module, "is_admin",
                            lambda *_a, **_k: pytest.fail("--dry-run 不该查管理员"), raising=False)
    path = _write_batch(tmp_path, [{"name": "e1", "left_code": _code([{"p": 0, "r": 6400}]),
                                    "right_code": _code([{"p": 0, "r": 6402}])}])
    code = run_batch_mod.main(["--batch", str(path), "--out", str(tmp_path / "out"), "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0
    assert "只做了预检，没有驱动游戏。" in out


def test_resource_hint_constant_and_help_text():
    """提示文案与帮助文字都要能查到（防止以后被改掉）。"""
    assert run_batch_mod.RESOURCE_UNAVAILABLE_HINT == "资源不可用，英雄技/契约未查"
    help_text = run_batch_mod._build_parser().format_help()
    assert "--dry-run-resources" in help_text
    assert "资源不可用，英雄技/契约未查" in help_text
