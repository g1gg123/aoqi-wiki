# -*- coding: utf-8 -*-
"""Codex 第五点验收修复：前端状态与异步的正式回归（F01 代码同源、F12 路由过期视图、F13/F14 入口守卫）。

前端是原生 ES 模块、没有构建步骤，所以这里用 Node 执行 `web/js/sim/fix.selftest.mjs` 里的
**真实模块行为**断言（路由与 side/store 的纯函数），并对 F13/F14 的事件入口与状态守卫做静态检查：
它们的真正验证是真实浏览器操作（`docs/research/2026-10-10-交接第五点产品优化修复-浏览器记录.md`），
这里守住「入口必须走统一刷新 / 加载中不得依赖旧快照」这两条不变量，防止以后被改回去。
"""
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _node():
    return shutil.which("node")


@pytest.mark.skipif(_node() is None, reason="环境里没有 node，前端自检无法执行（保留命令：node web/js/sim/fix.selftest.mjs）")
def test_F01_F12_前端行为自检全部通过():
    proc = subprocess.run([_node(), os.path.join("web", "js", "sim", "fix.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "前端自检失败：\n" + out
    assert "通过 5/5" in out, out


@pytest.mark.skipif(_node() is None, reason="环境里没有 node，前端自检无法执行")
def test_F01_前端阵型代码编码与后端逐字一致():
    """`side.encodeFormation` 必须与 `formation_code.encode` 输出完全相同。

    这是 F01 的关键：镜像出来的 `pvp.code` 要交给后端解码，只要差一个字符就会 400
    （真实浏览器验收里就撞到过：数组收尾多一个 `}`、键顺序被打乱）。
    """
    import json

    from aoqi_client.formation_code import decode, encode
    from tests.sim.test_inputs import CODE

    cases = [{"name": "code 原样往返", "formation": decode(CODE), "expect": encode(decode(CODE))}]
    cases.append({"name": "带元能技与关联的完整结构",
                  "formation": {"v": 0, "sc": {"h": {"i": 306260}, "p": {"i": 808001},
                                               "ts": {"s": [{"s": [{"p": 1, "i": 0}], "i": 507396}]}},
                                "ps": [{"p": 0, "r": 7505},
                                       {"ar": 2, "p": 1, "r": 7580, "a": {"p": 1, "r": 7573}},
                                       {"ar": 1, "p": 5, "r": 9002, "a": {"p": 8, "r": 9003}},
                                       {"p": 4, "r": 6248}], "a": 6, "i": 17},
                  "expect": encode({"v": 0, "sc": {"h": {"i": 306260}, "p": {"i": 808001},
                                                   "ts": {"s": [{"s": [{"p": 1, "i": 0}], "i": 507396}]}},
                                    "ps": [{"p": 0, "r": 7505},
                                           {"ar": 2, "p": 1, "r": 7580, "a": {"p": 1, "r": 7573}},
                                           {"ar": 1, "p": 5, "r": 9002, "a": {"p": 8, "r": 9003}},
                                           {"p": 4, "r": 6248}], "a": 6, "i": 17})})
    cases.append({"name": "单个主精灵 + 契约",
                  "formation": {"ps": [{"p": 0, "r": 7532, "ar": 1, "a": {"p": 5, "r": 7397}}], "sc": {}},
                  "expect": encode({"ps": [{"p": 0, "r": 7532, "ar": 1, "a": {"p": 5, "r": 7397}}], "sc": {}})})
    proc = subprocess.run([_node(), os.path.join("web", "js", "sim", "fix.selftest.mjs"),
                           "--parity", json.dumps(cases, ensure_ascii=False)],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "前后端编码不一致：\n" + out
    assert "通过 8/8" in out, out                      # 5 条行为断言 + 3 条编码一致性


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as stream:
        return stream.read()


def test_F13_英雄技下拉在没有候选但有当前值时可用():
    """无资格原值必须能改选「无」，否则用户无法修正（Codex 验收 F13）。"""
    src = _read(os.path.join("web", "js", "sim", "editor.js"))
    assert "disabled: !hero.list.length && !curHero" in src, "英雄技下拉又在有原值时被禁用了"


def test_F13_所有替换与下阵入口都走同一个change():
    """handleDrop / doRemove / 库点击替换等入口必须经 `change(...)`，才能触发失效英雄技的清理。"""
    src = _read(os.path.join("web", "js", "sim", "editor.js"))
    assert "change(result.side);" in src, "拖拽落点没有走 change()"
    # 复验 R10 起资格清理抽到 hero.js（行为由 reverify.selftest.mjs 驱动），editor 用 createHeroChange 建 change
    assert "const change = createHeroChange(" in src, "editor 的 change() 没有用 hero.js 的资格清理"
    assert "prevOk" in _read(os.path.join("web", "js", "sim", "hero.js")), "hero.js 里的资格清理被删了"
    # 精灵库点击放入/替换曾经直接 setSide，绕过了资格清理（浏览器验收 F13 复现）
    start = src.index("onPick: (pet) => {")
    pick = src[start:src.index("\n      },", start)]
    assert "change(next)" in pick, "库点击替换没有走 change()"
    assert "setSide(team, next)" not in pick, "库点击替换还在直接 setSide"


def test_F14_加载中不得依赖旧预览快照():
    """切方案/单位后旧预览必须丢弃，且依赖它的写入要有守卫（Codex 验收 F14）。"""
    src = _read(os.path.join("web", "js", "sim", "unit.js"))
    assert "state.preview = null;" in src, "load() 没有在加载开始时清掉旧预览"
    assert "function previewFor(" in src, "缺少「预览必须属于当前方案/格号」的判定"
    assert "disabled: !previewFor(st.index)" in src, "「从当前装备另存」没有用 previewFor 守卫"
    assert "正在加载预览" in src, "加载中缺少中文提示"


def test_F01_store在写入时镜像PVP代码():
    """`setSide`/存档载入都要经过 syncPvpCode，否则编辑页改了 formation 而运行仍用旧代码。"""
    store = _read(os.path.join("web", "js", "sim", "store.js"))
    assert store.count("syncPvpCode(") >= 3, "store.js 里没有在读档与写入两处都同步 PVP 代码"
    side = _read(os.path.join("web", "js", "sim", "side.js"))
    assert "export function syncPvpCode" in side and "export function encodeFormation" in side
