# -*- coding: utf-8 -*-
"""第五点验收 V01/V02/V10/V12/V16/V17/V18/V21/V22：新接口、筛选、篡改请求与旧字段兼容。

程序目录用仓库根目录（真实 `plugins/`、`presets/`），资源用合成 src；抓包/背包按需 monkeypatch。
"""
import json
import os
import urllib.parse

import pytest

from aoqi_sim import webserver
from aoqi_sim.carry import build_carry
from tests.sim.test_fifth_review_jobs import JOB_TYPES
from tests.sim.test_inputs import CODE, ROSTER
from tests.sim.test_lineup import WB, opponent, raw, side, trial_src
from tests.sim.test_trial_mode import RECIPE
from tests.sim.test_webserver import get, post, sim_server

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SET = {
    "1": {"name": "巅峰极品", "contains": "等级+超凡入圣天赋+满普通源兽"},
    "2": {"name": "完美极品", "contains": "等级+超凡入圣天赋+满最高源兽"},
    "3": {"name": "超完美极品", "contains": "等级+超凡入圣天赋+满最高源兽+推荐红星"},
    "4": {"name": "荣耀极品", "contains": "等级+超凡入圣天赋+满普通源兽"},
    "5": {"name": "挑战用完美极品", "contains": "等级+超凡入圣天赋+万变金星"},
    "6": {"name": "boss精灵专用", "contains": "等级+超凡入圣天赋"},
    "7": {"name": "至尊极品", "contains": "等级+超凡入圣天赋+推荐金星"},
}


def pet(race, name, job, element, **more):
    item = {"raceId": race, "groupRaceId": 0, "orgName": "[灵初]%s" % name, "job": job,
            "attributes": element, "sex": 1, "norSkillNo": 106982, "ultSkillNo": 206982,
            "legendSkillNo": 0, "psychicsSkillNo": 0, "heroSkillNo": 0,
            "stargodSlotMaxLevel": 8, "astrolabeDefine": "0|1#357|1#353|1#351|1#355|420",
            "recBadgeIdStr": "615#403|616#404"}
    item.update(more)
    return item


def rich_src(carry=True):
    src = trial_src()
    src["dictionary"].update({
        # 6982 带官方「超级英雄」职业成分（39）与非零英雄技 306260：
        # PVP 我方英雄技资格必须由它授予，否则合法阵容会被判非法（Codex 验收 F04）。
        "6982": pet(6982, "甲", "39,31", "22", heroSkillNo=306260),
        "7577": pet(7577, "乙", "38", "23"),
        "7001": pet(7001, "元素英雄", "19-29", "24", stargodSlotMaxLevel=0, astrolabeDefine="",
                    recBadgeIdStr=""),
        "7002": pet(7002, "元素师", "19", "22", stargodSlotMaxLevel=0, astrolabeDefine="",
                    recBadgeIdStr=""),
        "7003": pet(7003, "召唤师", "26", "21", stargodSlotMaxLevel=8, astrolabeDefine=""),
        "7004": pet(7004, "元素通灵", "38-31", "25", stargodSlotMaxLevel=0, astrolabeDefine="",
                    recBadgeIdStr=""),
    })
    # test_inputs.CODE 用到的本体与关联精灵也要在图鉴里（PVP 合法性校验按实际代码 + 背包，
    # 图鉴缺项会让资格/关系无从判定）。这些只为「代码可解析」而加，**故意不带 `[灵初]` 前缀**，
    # 所以不会进 `/api/catalog`（它只列 `[灵初]` 记录），不影响目录筛选断言。
    # 与 tests/sim/test_inputs.py 的 DICTIONARY 保持一致：7505 授予代码里的英雄技 306260。
    for race in (7505, 7580, 7573, 9002, 9003, 6248):
        if str(race) not in src["dictionary"]:
            item = pet(race, "代码%d" % race, None, "22", groupRaceId=0, heroSkillNo=0)
            item["orgName"] = "代码%d" % race          # 去掉 [灵初] 前缀，避免进 /api/catalog
            src["dictionary"][str(race)] = item
    src["dictionary"]["7505"].update({"job": "29-21", "heroSkillNo": 306260})
    src["job_types"] = JOB_TYPES
    src["ideals"] = {"SET": SET, "PET_CONFIGS": {"6982": RECIPE, "7577": RECIPE}}
    # 携带表同时覆盖 6982→7577（本模块的用例）与 CODE 里的 7580→7573，
    # 否则「按实际代码校验携带关系」会把 CODE 里的合法神使判成非法。
    src["carry"] = (build_carry([{"c": "6982", "ced": "7577", "type": "4", "sdes": "携同乙出战"},
                                 {"c": "7580", "ced": "7573", "type": "4", "sdes": "携同测试神使出战"}],
                                src["dictionary"]) if carry else None)
    src["summon_coeffs"] = {"summoners": {6982: {"7577": 1.0}, 7002: {"7577": 1.0},
                                          7003: {"7577": 1.0}, 9002: {9003: 1.0}}}
    return src


def loader(carry=True):
    return lambda: (rich_src(carry), {})


@pytest.fixture
def api(tmp_path):
    srv, base = sim_server(tmp_path, loader=loader(), program_dir=ROOT)
    yield base, str(tmp_path)
    srv.shutdown()
    srv.server_close()


def body_of(response):
    return json.loads(response[2])


# ---------------------------------------------------------------- V10 图鉴筛选

def test_catalog筛选与旧字段保留(api):
    base, _root = api
    status, _ctype, raw_body = get(base + "/api/catalog")
    data = body_of((status, _ctype, raw_body))
    pets = {p["race_id"]: p for p in data["pets"]}
    assert status == 200 and {6982, 7577, 7001, 7002, 7003, 7004, 166645} <= set(pets)
    for key in ("race_id", "base_race_id", "name", "element", "job", "sex", "has_template5",
                "is_whiteboard", "psychic_skill", "hero_skill"):
        assert key in pets[6982], key
    assert pets[6982]["job_codes"] == [39, 31] and pets[6982]["base_job"] == "神速"
    assert pets[6982]["attack"] == "魔" and pets[6982]["job_groups"] == {
        "基础": ["神速"], "特殊": ["超级英雄"], "双职": []}
    assert pets[6982]["stargod_slot_max_level"] == 8 and pets[6982]["astrolabe_slot_count"] == 6
    assert pets[6982]["badge_slot_count"] == 2
    assert pets[7001]["job_groups"]["双职"] == ["元素英雄"]           # 19-29：元素师 + 超级英雄
    assert pets[7004]["job_groups"] == {"基础": ["神速"], "特殊": ["通灵师"], "双职": []}
    assert pets[166645]["is_whiteboard"] is True
    assert "power" not in pets[6982]                      # 读不到背包就不给战斗力，不伪造
    assert data["filter"] == {"base": [], "special": [], "dual": [], "element": [], "q": None}
    assert {x["kind"] for x in data["groups"]} == {"基础", "特殊", "双职"}


@pytest.mark.parametrize("params, expected", [
    ({"base": "神速,神攻", "special": "通灵师"}, [7004]),   # 同组取或、跨组取且（38-31 = 神通灵师 + 神速）
    ({"base": "神速", "element": "23"}, []),                # 属性也取且
    ({"dual": "元素英雄"}, [7001]),                         # 双职组按两种特殊职业组成
    ({"special": "元素师"}, [7001, 7002]),                  # 只有元素师不能命中元素英雄
    ({"element": "22"}, [6982, 7002]),
    ({"q": "元素英雄"}, [7001]),
    ({"base": "神速"}, [6982, 7004]),
])
def test_catalog筛选条件(api, params, expected):
    base, _root = api
    status, _, raw_body = get(base + "/api/catalog?" + urllib.parse.urlencode(params))
    data = json.loads(raw_body)
    assert status == 200
    assert [p["race_id"] for p in data["pets"]] == expected
    assert set(data["filter"]) == {"base", "special", "dual", "element", "q"}
    for key, value in params.items():
        if key == "q":
            assert data["filter"]["q"] == value
        else:
            assert data["filter"][key] == value.split(",")


def test_catalog未知分组名报400(api):
    base, _root = api
    status, _, raw_body = get(base + "/api/catalog?base=" + urllib.parse.quote("神不存在"))
    assert status == 400 and "未知" in json.loads(raw_body)["error"]


# ---------------------------------------------------------------- V22 携带候选

def test_carry接口候选与旧字段(api):
    base, _root = api
    data = body_of(get(base + "/api/carry?owner=6982"))
    assert data["owner"] == 6982 and data["owner_base"] == 6982 and data["available"] is True
    candidate = data["candidates"][0]
    assert candidate["base_race_id"] == 7577 and candidate["races"] == [7577]
    assert candidate["kind"] == "神使" and candidate["label"] == "携同"
    assert candidate["buildable"] is True and candidate["reason"] is None
    assert "携同乙出战" in candidate["desc"]
    # 没有合法候选：空数组 + 原因，不回退全图鉴
    empty = body_of(get(base + "/api/carry?owner=7577"))
    assert empty["available"] is True and empty["candidates"] == [] and "没有" in empty["reason"]
    assert get(base + "/api/carry?owner=9999")[0] == 404
    assert get(base + "/api/carry")[0] == 400
    assert get(base + "/api/carry?owner=abc")[0] == 400


def test_carry表不可用时说明原因不回退(tmp_path):
    srv, base = sim_server(tmp_path, loader=loader(carry=False), program_dir=ROOT)
    try:
        data = body_of(get(base + "/api/carry?owner=6982"))
        assert data["available"] is False and data["candidates"] == []
        assert "CarryConfigXML" in data["reason"] and "不可用" in data["reason"]
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- V16/V18 养成

def test_progression接口槽位条目与预设(api):
    base, _root = api
    data = body_of(get(base + "/api/progression?race_id=6982"))
    assert data["race_id"] == 6982
    assert data["slots"]["stargod"] == 8 and data["slots"]["badge"] == 2
    assert data["slots"]["astrolabe"][:2] == ["核心", "连结"]
    stargod = {e["id"]: e for e in data["entries"]["stargod"]}
    assert stargod[66]["name"] == "气贯星河" and stargod[66]["levels"] == [8]
    assert stargod[66]["modeled"] is True and stargod[66]["plugin"] == "星神:气贯星河"
    assert stargod[66]["color"] == "红" and stargod[66]["quality"] == 6      # 官方推荐红星证据
    assert stargod[65]["color"] == "红"
    assert stargod[69]["color"] == "红"                                     # 推荐红星 65–78 含 69
    assert stargod[86]["color"] == "红" and "截图" in stargod[86]["color_reason"]
    assert stargod[86]["selectable"] is True
    assert stargod[65]["category"] == "面板" and stargod[65]["modeled"] is False
    badge = {e["id"]: e for e in data["entries"]["badge"]}
    assert badge[615]["kind"] == "通用" and badge[403]["kind"] == "专属"
    astro = {e["id"]: e for e in data["entries"]["astrolabe"]}
    # 核心/连结是位置（在 slots 里），不是可选条目；可选的是各「星灵·…」
    assert 0 not in astro and 1 not in astro
    assert astro[357]["position"] == "星灵" and astro[420]["position"] == "星灵"
    assert astro[420]["modeled"] is False or astro[420]["plugin"]
    # 未建模条目不冒充插件
    unmodeled = {(u["source"], u["id"]) for u in data["unmodeled"]}
    for source, entries in data["entries"].items():
        for entry in entries:
            if entry["category"] == "战斗效果" and not entry["plugin"]:
                assert (source, entry["id"]) in unmodeled, entry
    assert data["colors"]["counts"].get("红") and data["colors"]["value"] == "未分类"
    assert "未分类" in data["colors"]["reason"]
    presets = {p["key"]: p for p in data["presets"]}
    assert len(data["presets"]) == 2                                  # 预设入口只留完美/超完美
    assert presets["完美"]["name"] == "完美极品" and presets["完美"]["template_id"] == 2
    assert presets["超完美"]["name"] == "超完美极品" and presets["超完美"]["template_id"] == 3
    # 名称与模板号有官方证据；能用的预设必须给出结构化方案，禁用的必须解释原因（V18）
    for entry in data["presets"]:
        assert entry["name"] and entry["template_id"]
        if entry["available"]:
            assert entry["scheme"] is not None and entry["reason"] is None, entry
        else:
            assert entry["scheme"] is None and entry["reason"], entry
            assert "模板" in entry["reason"] or "配方" in entry["reason"], entry
    assert presets["完美"]["available"] is True
    assert presets["超完美"]["available"] is True
    assert get(base + "/api/progression?race_id=9999")[0] == 404
    assert get(base + "/api/progression?race_id=abc")[0] == 400


def test_unit_preview旧调用不变(api):
    base, _root = api
    data = body_of(get(base + "/api/unit-preview?race_id=6982"))
    assert data["race_id"] == 6982 and data["panel"]["生命"] > 0
    assert data["template_key"] == "6982" and "元魂:觉醒减伤" in data["plugins"]
    assert data["slots"]["stargod"][0]["index"] == 0
    assert data["presets"][0]["key"] == "完美" and len(data["presets"]) == 2
    assert data["initial"]["max_hp"] >= data["panel"]["生命"]
    assert get(base + "/api/unit-preview?race_id=166645")[0] == 404      # 旧行为


def test_unit_preview覆盖与方案(api):
    base, _root = api
    extras = json.dumps({"p3": {"panel_override": {"生命": 4444444}}})
    data = body_of(get(base + "/api/unit-preview?race_id=6982&slot=3&extras="
                       + urllib.parse.quote(extras)))
    assert data["overridden"]["生命"] == 4444444 and data["panel"]["生命"] != 4444444
    assert data["panel_source"] == "手工覆盖"
    assert data["override_sources"]["生命"] == "手工覆盖"

    scheme = json.dumps({"stargod": [{"id": 66, "level": 8}]})
    data = body_of(get(base + "/api/unit-preview?race_id=6982&scheme=" + urllib.parse.quote(scheme)))
    assert data["overridden"]["起始气势"] == 80
    assert "星神:气贯星河" in data["plugins"]
    assert data["scheme"]["stargod"][0]["id"] == 66

    # progression 的覆盖编码：给定来源替换对应编码，未生效的来源（空串）沿用基础来源
    progression = json.dumps({"stargod": "66:8", "astrolabe": "", "badge": ""})
    data = body_of(get(base + "/api/unit-preview?race_id=6982&progression="
                       + urllib.parse.quote(progression)))
    assert data["overridden"]["起始气势"] == 80
    assert data["overridden"]["强化之力"] == data["panel"]["强化之力"] > 0
    partial = json.dumps({"stargod": "66:8"})
    data = body_of(get(base + "/api/unit-preview?race_id=6982&progression="
                       + urllib.parse.quote(partial)))
    assert data["overridden"]["起始气势"] == 80                     # 只替换星神，其余沿用模板 5
    assert data["overridden"]["强化之力"] == data["panel"]["强化之力"] > 0
    # 卸空要走方案结构（[]），不是空串
    emptied = json.dumps({"stargod": []})
    data = body_of(get(base + "/api/unit-preview?race_id=6982&scheme=" + urllib.parse.quote(emptied)))
    assert data["overridden"]["起始气势"] == 0 and data["overridden"]["强化之力"] == 100


@pytest.mark.parametrize("params, needle", [
    ({"scheme": json.dumps({"stargod": [{"id": 66, "level": 7}]})}, "没有 7 级"),
    ({"extras": json.dumps({"p0": {"panel_override": {"生命": -1}}})}, "不能为负数"),
    ({"extras": json.dumps({"p0": {"panel_override": {"生命": 1.5}}})}, "整数"),
    ({"extras": json.dumps({"p0": {"schemes": [{"stargod": [{"id": 966, "level": 8}]}]}})}, "966"),
    ({"extras": json.dumps({"p0": {"plugins": ["星神:不存在"]}})}, "不在插件库"),
    ({"role": "坏"}, "role"),
    ({"slot": 9}, "slot"),
    ({"scene": "不存在的场景"}, "场景"),
    ({"race_id": "abc"}, "race_id"),
])
def test_unit_preview篡改请求报400(api, params, needle):
    base, _root = api
    query = dict(params)
    query.setdefault("race_id", 6982)
    status, _, raw_body = get(base + "/api/unit-preview?" + urllib.parse.urlencode(query))
    assert status == 400, (params, status, raw_body)
    payload = json.loads(raw_body)
    text = payload["error"] + "".join(payload.get("details") or [])
    assert needle in text, (params, text)


def test_阵型代码不携带自定义方案(api):
    """V17：方案与覆盖只放在 extras 里，阵型代码仍然只有 ps/sc。"""
    base, tmp = api
    formation = {"ps": [{"p": 0, "r": 6982}, {"p": 4, "r": 166645}], "sc": {"h": {"i": 306486}}}
    status, data = post(base + "/api/formation/encode", {"formation": formation})
    assert status == 200 and data["code"].startswith("AQ")
    status, decoded = post(base + "/api/formation/decode", {"code": data["code"]})
    assert status == 200 and decoded["formation"] == formation
    # 带方案与覆盖的整场运行：input 里的代码与纯阵型的代码一致（方案不写进代码）
    body = {"scene": "精灵试用", "n": 1, "seed": 1,
            "left": side([{"p": 0, "r": 6982}],
                         {"p0": {"schemes": [{"stargod": [{"id": 66, "level": 8}]}], "scheme": 0,
                                 "panel_override": {"生命": 4000000}}}),
            "right": side([{"p": 4, "r": 166645}], {"p4": WB})}
    status, data = post(base + "/api/simulate", body)
    assert status == 200, data
    with open(os.path.join(tmp, "output", *data["run"].split("/"), "input.json"), encoding="utf-8") as stream:
        inp = json.load(stream)
    codes = inp["sources"]["formation_codes"]["0"]
    status, decoded = post(base + "/api/formation/decode", {"code": codes})
    assert decoded["formation"]["ps"] == [{"p": 0, "r": 6982}]
    unit = [u for u in inp["units"] if u["uid"] == "0:100"][0]
    assert unit["panel"]["生命"] == 4000000 and unit["panel"]["起始气势"] == 80


# ---------------------------------------------------------------- V21 召唤与主人

def test_summon新字段与默认主人(api):
    base, _root = api
    data = body_of(get(base + "/api/summon?owner=6982"))
    assert data["owner"] == 6982 and [c["race_id"] for c in data["contracts"]] == [7577]
    assert data["contracts"][0]["coeff"] == 1.0
    assert data["summoner_rank"] == 1                     # 神速不是神召唤师
    assert data["default_owner"] is None and "contract" in data["reason"]
    # 给了 contract 但没给 team：仍不下结论，说明缺什么
    data = body_of(get(base + "/api/summon?owner=6982&contract=7577"))
    assert data["default_owner"] is None and "team" in data["reason"]
    # 普通精灵在前、召唤师在后：仍默认合法召唤师（按 rank 再按格号稳定排序）
    team = json.dumps([{"p": 0, "r": 7002}, {"p": 1, "r": 7003}])
    data = body_of(get(base + "/api/summon?owner=6982&contract=7577&team="
                       + urllib.parse.quote(team)))
    assert data["default_owner"]["race_id"] == 7003 and data["default_owner"]["slot"] == 1
    assert data["default_owner"]["rank"] == 0
    # 合法手动选择保持：owner 指向谁就返回谁的契约
    data = body_of(get(base + "/api/summon?owner=7003"))
    assert data["owner"] == 7003 and data["summoner_rank"] == 0
    assert get(base + "/api/summon?owner=9999")[0] == 404


# ---------------------------------------------------------------- V01/V02/V12 模拟

def test_simulate试用分支成功并保留旧字段(api):
    base, tmp = api
    body = {"scene": "精灵试用", "left": side([{"p": 0, "r": 6982}]),
            "right": side([{"p": 4, "r": 166645}], {"p4": WB}), "n": 1, "seed": 7}
    status, data = post(base + "/api/simulate", body)
    assert status == 200, data
    assert data["n"] == 1 and data["seed"] == 7 and data["scene"] == "精灵试用"
    assert data["run"].startswith("sim/web/runs/") and data["units"] and data["summary"]
    assert os.path.isfile(os.path.join(tmp, "output", *data["run"].split("/"), "input.json"))


def test_simulate篡改请求400且不产生运行目录(api):
    base, tmp = api
    good = {"scene": "精灵试用", "left": side([{"p": 0, "r": 6982}]),
            "right": side([{"p": 4, "r": 166645}], {"p4": WB}), "n": 1, "seed": 1}
    cases = [
        dict(good, left=side([{"p": 0, "r": 9999}])),                                   # 未知 race
        dict(good, left=side([{"p": 0, "r": 6982}],
                             {"p0": {"schemes": [{"stargod": [{"id": 66, "level": 7}]}]}})),   # 非法方案
        dict(good, left=side([{"p": 0, "r": 6982, "ar": 2, "a": {"p": 0, "r": 7001}}])),       # 伪造携带
        dict(good, left=side([{"p": 0, "r": 6982}], {"p0": {"panel_override": {"生命": -1}}})),
        dict(good, left=side([{"p": 0, "r": 6982}], {"p0": {"panel_override": {"生命": 1.5}}})),
        dict(good, left=side([{"p": 0, "r": 6982}], {"p0": {"schemes": "坏"}})),
        dict(good, left=side([{"p": 0, "r": 6982}], {"p0": {"plugins": "坏"}})),
    ]
    for bad in cases:
        status, data = post(base + "/api/simulate", bad)
        assert status == 400 and data["error"], bad
        assert isinstance(data, dict)
    assert not os.path.exists(os.path.join(tmp, "output", "sim", "web", "runs"))


def test_pvp_simulate贯通左阵与右阵导入值(tmp_path, monkeypatch):
    opp = opponent("11#0#0#0#0#0#0#0#0", [raw(11)], addpi=3)
    monkeypatch.setattr(webserver, "_roster_file", lambda sim: ROSTER)
    monkeypatch.setattr(webserver, "_opponent_messages", lambda sim, name, port: {77: opp})
    srv, base = sim_server(tmp_path, loader=loader(), program_dir=ROOT)
    try:
        body = {"scene": "排位赛", "n": 1, "seed": 1,
                "left": {"pvp": {"code": CODE}, "affix": 4, "scene_plugins_off": [],
                         "scene_plugins_add": [],
                         "extras": {"p0": {"panel_override": {"速度": 123}}}},
                "right": {"pvp": {"pcap": "a.pcapng", "uid": 77}}}
        status, data = post(base + "/api/simulate", body)
        assert status == 200, data
        run_dir = os.path.join(str(tmp_path / "output"), *data["run"].split("/"))
        with open(os.path.join(run_dir, "input.json"), encoding="utf-8") as stream:
            inp = json.load(stream)
        assert inp["scene"]["formation_affix"] == {"0": 4, "1": 3}      # 左阵我方 4，右阵导入 3
        left = {u["uid"]: u for u in inp["units"] if u["team"] == 0}
        assert left["0:2"]["panel"]["速度"] == 123                       # extras 按实例映射
        assert data["enemy_formation"]["ps"] == [{"p": 0, "r": 6982}]
        # 篡改：非法覆盖不产生运行目录
        bad = dict(body, left=dict(body["left"], affix=99))
        before = os.path.isdir(os.path.join(str(tmp_path / "output"), "sim", "web", "runs"))
        assert post(base + "/api/simulate", bad)[0] == 400
        assert os.path.isdir(os.path.join(str(tmp_path / "output"), "sim", "web", "runs")) == before
    finally:
        srv.shutdown()
        srv.server_close()
