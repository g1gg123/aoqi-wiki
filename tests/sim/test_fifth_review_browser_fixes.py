# -*- coding: utf-8 -*-
"""浏览器端到端验收（第 2 轮，HEAD 3ce9d74 之后）新发现缺陷的回归：F13 库点击入口、右阵预览、
英雄技候选来源、阵型加成保留。每条都先在真实 Chromium 里复现过，这里断言**修复后的行为**。
"""
import json
import os

import pytest

from aoqi_sim import webserver
from aoqi_sim.webserver import SimContext, _hero_candidates_for, _unit_preview

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ---------------------------------------------------------------- 右阵（对手）预览

def _opp_ctx(tmp_path):
    """有对手消息的 SimContext 桩：右阵按 lineup_from_opponent 重建，不查背包。"""
    from tests.sim.test_fifth_review_webserver import rich_src

    src = rich_src()
    preset = {"id": "排位赛", "name": "排位赛", "kind": "pvp", "status": "待验证",
              "scene": {"lineup": "6+1", "pvp": True}}
    ctx = SimContext(ROOT, str(tmp_path / "cache"), 8001, loader=lambda: (src, {}))
    ctx._presets = {"排位赛": preset}
    return ctx, src


def _opponent(slot_race=7577, iid=901, speed=1555):
    """最小对手消息：cf.ps 9 项 + 一条带完整养成编码的记录（与 opponents_from_* 同形状）。"""
    from tests.sim.test_lineup import opponent, raw

    record = raw(iid, race=slot_race)
    record["speed"] = speed
    ps = "#".join([str(iid)] + ["0"] * 8)
    return opponent(ps, [record])


def test_右阵预览按对手抓包重建而不是查背包(tmp_path, monkeypatch):
    """`team=1` 曾经也走背包实例 → 404「实例 xxx 没有被构建出来」，首页右阵 4/6 只算不出速度。"""
    sim, _src = _opp_ctx(tmp_path)
    opp = _opponent()
    monkeypatch.setattr(webserver, "_opponent_messages", lambda _sim, name, port: {77: opp})
    monkeypatch.setattr(webserver, "_roster_file",
                        lambda _sim: (_ for _ in ()).throw(webserver.NotFound("不该读背包")))
    out = _unit_preview(sim, {"scene": "排位赛", "team": "1", "pcap": "a.pcapng", "uid": "77",
                              "slot": "0"}, "7577", None)
    assert out["panel_source"] == "对手抓包"
    # 面板由对手记录重建（种族值 + 养成），速度是正数；关键是**没有去读背包**
    assert isinstance(out["overridden"]["速度"], (int, float)) and out["overridden"]["速度"] > 0
    assert out["power"] is None and "power" in out["unknown_reasons"]   # 不冒充我方背包记录


def test_右阵预览缺对手参数时报中文原因(tmp_path, monkeypatch):
    sim, _src = _opp_ctx(tmp_path)
    with pytest.raises(webserver.NotFound) as e:
        _unit_preview(sim, {"scene": "排位赛", "team": "1", "slot": "0"}, "7577", None)
    assert "对手抓包" in str(e.value)


# ---------------------------------------------------------------- 英雄技候选来源

def test_英雄技候选包含非灵初授予者(tmp_path):
    """前端只从 `/api/catalog`（只列 [灵初]）推算时，神运阿瑞斯授予的合法英雄技被误标「无资格」。"""
    sim, src = _opp_ctx(tmp_path)
    src["dictionary"]["5972"] = {"raceId": 5972, "orgName": "[神运]苍鹰掠空·阿瑞斯", "groupRaceId": 0,
                                 "job": "39", "heroSkillNo": 305972, "quality": ""}
    src["skills"]["305972"] = {"name": "苍鹰之护", "desc": "测试"}
    out = _hero_candidates_for(sim, {"formation": json.dumps(
        {"ps": [{"p": 0, "r": 5972}], "sc": {"h": {"i": 305972}}}, ensure_ascii=False)})
    assert [x["id"] for x in out["list"]] == [305972]
    assert out["list"][0]["name"] == "苍鹰之护"
    assert out["list"][0]["granters"] == [{"slot": 0, "name": "[神运]苍鹰掠空·阿瑞斯"}]


def test_英雄技候选对无资格原值给出未获资格清单(tmp_path):
    sim, src = _opp_ctx(tmp_path)
    src["dictionary"]["7003"] = {"raceId": 7003, "orgName": "[灵初]伪英雄", "groupRaceId": 0,
                                 "job": "32", "heroSkillNo": 306502, "quality": ""}
    src["skills"]["306502"] = {"name": "伪英雄技", "desc": "测试"}
    out = _hero_candidates_for(sim, {"formation": json.dumps({"ps": [{"p": 0, "r": 7003}], "sc": {}})})
    assert out["list"] == []
    assert [x["id"] for x in out["unqualified"]] == [306502]


def test_英雄技候选缺参数报中文错误(tmp_path):
    sim, _src = _opp_ctx(tmp_path)
    with pytest.raises(webserver.WebDataError) as e:
        _hero_candidates_for(sim, {})
    assert "code" in str(e.value) and "formation" in str(e.value)


def hero_contract_case(sim, src):
    src["dictionary"]["9001"] = {"raceId": 9001, "orgName": "[灵初]契约英雄",
                                 "groupRaceId": 0, "job": "39", "heroSkillNo": 307605}
    src["dictionary"]["9002"] = {"raceId": 9002, "orgName": "[灵初]主人",
                                 "groupRaceId": 0, "job": "21", "heroSkillNo": 0}
    src["skills"]["307605"] = {"name": "王血不朽", "desc": "测试"}
    return {"v": 0,
            "ps": [{"p": 0, "r": 9002, "ar": 1, "a": {"p": 1, "r": 9001}}],
            "sc": {"h": {"i": 307605}, "p": {"i": 0}, "ts": {"s": []}},
            "a": 0, "i": 17}


def test_英雄技候选在formation与code中都包含独立契约(tmp_path):
    from aoqi_client.formation_code import game_encode

    sim, src = _opp_ctx(tmp_path)
    obj = hero_contract_case(sim, src)
    from_formation = _hero_candidates_for(sim, {"formation": json.dumps(obj, ensure_ascii=False)})
    from_code = _hero_candidates_for(sim, {"code": game_encode(obj)})
    for out in (from_formation, from_code):
        assert [item["id"] for item in out["list"]] == [307605]
        assert out["list"][0]["granters"] == [{"slot": 1, "name": "[灵初]契约英雄"}]


def test_英雄技列表team也按独立契约判定资格(tmp_path):
    sim, src = _opp_ctx(tmp_path)
    obj = hero_contract_case(sim, src)
    out = webserver._hero_skills(sim, {"team": json.dumps(obj["ps"], ensure_ascii=False)})
    row = next(item for item in out["skills"] if item["id"] == 307605)
    assert row["qualified"] is True
    assert len(row["granted_by"]) == 1
    assert "1 号格" in row["granted_by"][0]

    # 畸形关联（合法 ar=1，但关联格号越界）同样不能授予资格
    obj["ps"][0]["a"]["p"] = 99
    out = webserver._hero_skills(sim, {"team": json.dumps(obj["ps"], ensure_ascii=False)})
    row = next(item for item in out["skills"] if item["id"] == 307605)
    assert row["qualified"] is False
    assert row["granted_by"] == []


def test_英雄技候选忽略畸形关联而不是崩溃或误授予(tmp_path):
    """畸形关联要走到 `a.p`/`a.r` 校验再拒绝，不能靠 `ar=3` 提前短路。

    统一用合法的 `ar=1`，确保 `p`/`r` 的校验本身有覆盖；四种畸形既不能抛异常，
    也不能把关联精灵当成授予者（`unqualified` 里也不该出现）。
    """
    from aoqi_client.formation_code import game_encode

    sim, src = _opp_ctx(tmp_path)
    obj = hero_contract_case(sim, src)

    def check(out):
        assert out["list"] == []
        assert out["unqualified"] == []

    # 1) 关联格号缺失
    obj["ps"][0]["a"]["p"] = None
    check(_hero_candidates_for(sim, {"formation": json.dumps(obj, ensure_ascii=False)}))

    # 2) 关联格号越界：formation 与 code 两条入口都要拒绝
    obj["ps"][0]["a"]["p"] = 99
    check(_hero_candidates_for(sim, {"formation": json.dumps(obj, ensure_ascii=False)}))
    check(_hero_candidates_for(sim, {"code": game_encode(obj)}))

    # 3) 字符串 raceId：只测 formation（`game_encode` 无法表示字符串）
    obj["ps"][0]["a"] = {"p": 1, "r": "9001"}
    check(_hero_candidates_for(sim, {"formation": json.dumps(obj, ensure_ascii=False)}))


def test_英雄技候选忽略越界主条目(tmp_path):
    """主条目格号越界（p=99）不能成为授予者：入口条目只放行 0–8。"""
    sim, src = _opp_ctx(tmp_path)
    hero_contract_case(sim, src)
    out = _hero_candidates_for(sim, {"formation": json.dumps(
        {"ps": [{"p": 99, "r": 9001}], "sc": {}}, ensure_ascii=False)})
    assert out["list"] == [], "越界主条目不应成为授予者：%r" % out["list"]


# ---------------------------------------------------------------- 阵型加成保留

def test_导入真实代码保留阵型加成与保留字段():
    """`normalizeSide` 曾经只留 ps/sc，真实代码的 `a6`/`i17` 被丢掉（首页显示「无加成」）。

    第二个坑：`emptySide()` 的 `affix: 0` 会让「按代码档位初始化」的分支永不执行——
    `0` 与「未选」必须区分开（浏览器验收第 5 项只修了一半的根因）。
    """
    js = """
import fs from "node:fs";
const root = process.argv[2].replace(/\\\\/g, "/");
const side = await import("file:///" + root + "/web/js/sim/side.js");
const code = side.normalizeSide({ formation: { ps: [{ p: 0, r: 100 }], sc: {}, a: 6, i: 17 },
                                  pvp: { code: "" } });
const explicit0 = side.normalizeSide({ formation: { ps: [], sc: {}, a: 0 }, affix: 0 });
const explicit3 = side.normalizeSide({ formation: { ps: [], sc: {}, a: 6 }, affix: 3 });
console.log(JSON.stringify({ a: code.formation.a, i: code.formation.i, affix: code.affix,
                             text: side.formationText(code.formation),
                             zero: explicit0.affix, three: explicit3.affix }));
"""
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("环境里没有 node")
    script = os.path.join(ROOT, "tmp", "check_affix.mjs")
    os.makedirs(os.path.dirname(script), exist_ok=True)
    with open(script, "w", encoding="utf-8") as stream:
        stream.write(js)
    proc = subprocess.run([node, script, ROOT], capture_output=True, text=True, errors="replace")
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["a"] == 6 and out["i"] == 17, "formation 的 a/i 被丢掉"
    assert out["affix"] == 6, "没有按代码档位初始化 affix（emptySide 的 affix:0 挡住了）"
    assert "a6" in out["text"] and "i17" in out["text"], out["text"]
    # 显式 1–9 优先于代码；两边都是 0（用户在「加成设置」里选「无加成」时的写法）才是 0
    assert out["three"] == 3, "显式档位没有优先"
    assert out["zero"] == 0, "两边都是 0 时不该被别的档位顶掉"


def test_两个导入入口都带上代码里的阵型加成():
    """`editor.js` 与 `pvp.js` 两个导入分支都要把 `formation.a` 写进 `affix`。"""
    for rel in (os.path.join("web", "js", "sim", "editor.js"), os.path.join("web", "js", "sim", "pvp.js")):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as stream:
            src = stream.read()
        assert "codeAffix" in src, rel + " 的导入分支没有读代码里的阵型加成"
        assert "affix: affix" in src or "affix: affix," in src, rel + " 没有把档位写进 affix"
