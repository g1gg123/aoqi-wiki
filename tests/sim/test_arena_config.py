# -*- coding: utf-8 -*-
"""排行榜守阵详情配置（`aoqi_sim.arena_config` 与 `/api/arena/defend-config`）。

全部用合成数据：不读官方资源、不碰 `capture/`、`output/`、`cache/`。
合成守阵记录的字段名与真实抓包同源（规格 `docs/research/2026-10-18-排行榜守阵详情配置-规格.md` 第 2 节）。
"""
import json
import logging
import os
import threading
import types

import pytest

from aoqi_sim import arena_config
from aoqi_sim.sources import extract_formation_affixes

TASK = "classic-zone1"


# ---------------------------------------------------------------- 合成数据

def call(affix_id, name, desc, kind=None):
    """一个假的 `FormationAffixAttributeConfig.defines` 行（与 `aoqi_client.avm.Call` 同形）。"""
    from aoqi_client.avm import Call

    return Call(None, kind or "FormationAffixAttribute", [affix_id, name, desc])


def transform_src():
    """`transform_info` 用的合成 src。"""
    return {
        "dictionary": {"7433": {"raceId": 7433, "groupRaceId": 6984, "orgName": "[炫彩]夕辉映影·雷"}},
        "skills": {},
        "transform_skills": {
            507396: {"id": 507396, "name": "甲技", "desc": "说明", "type": 0, "attributes": []},
            507560: {"id": 507560, "name": "乙技", "desc": "", "type": 2, "attributes": ["21", "22"]},
        },
    }


def config_src(affixes=True, transform=None):
    """`defend_config` 用的合成 src：皮肤 7433 → 本体 6984。"""
    return {
        "dictionary": {
            "7433": {"raceId": 7433, "groupRaceId": 6984, "orgName": "[炫彩]夕辉映影·雷",
                     "attributes": "23", "job": "22", "norSkillNo": 101, "ultSkillNo": 102},
            "6984": {"raceId": 6984, "groupRaceId": 0, "orgName": "雷",
                     "attributes": "23", "job": "22", "norSkillNo": 101, "ultSkillNo": 102},
        },
        "skills": {"307605": {"name": "王血不朽", "desc": "英雄技说明"},
                   "807566": {"name": "不灭神火归", "desc": "通灵说明"}},
        "transform_skills": {} if transform is None else transform,
        "job_types": None,
        "formation_affixes": ({6: {"id": 6, "name": "", "desc": "命中率+20%，抵抗之力+20"}}
                              if affixes else None),
    }


def pet(instance_id, race, name, **more):
    """守阵 `cl[]` 里的一条记录。"""
    record = {"id": instance_id, "r": race, "n": name, "lv": 120, "zdl": 30000,
              "sepi": -1, "cepi": -1, "srpi": -1, "customName": ""}
    record.update(more)
    return record


def defend_item(tsd=""):
    """合成守阵：1504（皮肤，带同格附属 1505）、1801（契约 1813 占 2 号格）。"""
    return {
        "formation": {"ps": "1504#1801#1813#0#0#0#0#0#0", "pcs": 807566, "tsd": tsd,
                      "hs": 307605, "addpi": 6, "zdl": 409707},
        "pets": [pet(1504, 7433, "[炫彩]夕辉映影·雷", customName="小雷", cepi=1505),
                 pet(1505, 7576, "慵懒假期·路因加德"),
                 pet(1801, 7600, "问道无生·极", sepi=1813),
                 pet(1813, 7578, "契约精灵")],
    }


def fake_equipment(src, codes, catalog_items, unknown):
    """假 `webserver._equipment`：返回结构与真实实现同形。"""
    return {"stargod": [{"id": 1, "name": "星神甲", "level": 8, "effect": "增伤"}],
            "astrolabe": [], "badge": [], "sacred": None}


def fake_skills(src, pet_record, unknown):
    """假 `webserver._skills`。"""
    return {"normal": {"id": 101, "name": "普攻", "desc": "普攻说明"},
            "super": {"id": 102, "name": "超杀", "desc": "超杀说明"},
            "legend": {"id": None, "name": None, "text": ""}, "extras": []}


def build_config(src=None, item=None, **more):
    options = {"catalog_items": [], "equipment_fn": fake_equipment, "skills_fn": fake_skills}
    options.update(more)
    return arena_config.defend_config(src if src is not None else config_src(),
                                      item if item is not None else defend_item(), **options)


# ---------------------------------------------------------------- 阵型加成表

def test_parse_formation_affixes_reads_official_rows():
    defines = [call(6, "", "命中率+20%，抵抗之力+20"), call(0, "", "无加成")]
    defines += [call(index, "", "第 %d 档" % index) for index in (1, 2, 3, 4, 5, 7, 8, 9)]
    table = arena_config.parse_formation_affixes(defines)
    assert len(table) == 10
    assert table[6] == {"id": 6, "name": "", "desc": "命中率+20%，抵抗之力+20"}
    assert table[0]["desc"] == "无加成"


def test_parse_formation_affixes_skips_bad_rows_with_warning(caplog):
    defines = [call(1, "", "第 1 档"),
               ["2", "", "不是 Call"],                        # 没有 args
               types.SimpleNamespace(args=[3, ""]),           # args 不足 3 个
               types.SimpleNamespace(args=["x", "", "档位不是整数"])]
    with caplog.at_level(logging.WARNING, logger="aoqi_sim.arena_config"):
        table = arena_config.parse_formation_affixes(defines)
    assert list(table) == [1]
    assert table[1]["desc"] == "第 1 档"
    text = caplog.text
    assert "第 1 行结构不认识" in text and "第 2 行结构不认识" in text
    assert "第 3 行的档位不是整数" in text


def test_extract_formation_affixes_from_constants():
    """sources 的提取器：用假的 class_constants 走同一段逻辑（不读真实 SWF）。"""
    constants = lambda swf, name: {"defines": [call(0, "", "无加成"), call(4, "", "暴击率+15%")]}  # noqa: E731
    table = extract_formation_affixes(None, constants=constants)
    assert table[4]["desc"] == "暴击率+15%"


def test_extract_formation_affixes_rejects_bad_shape():
    from aoqi_client.panel import PanelError

    with pytest.raises(PanelError):
        extract_formation_affixes(None, constants=lambda swf, name: {"defines": "不是列表"})


# ---------------------------------------------------------------- 元能技

def test_transform_info_segments_attributes_and_targets():
    by_id = {1504: {"slot": 4, "name": "[炫彩]夕辉映影·雷", "base_name": "雷"},
             1813: {"slot": 1, "name": "问道无生·极", "base_name": "极"}}
    segments, warnings = arena_config.transform_info(transform_src(), "507396&1504:0$507560&1813:1", by_id)
    assert warnings == []
    assert [segment["id"] for segment in segments] == [507396, 507560]
    assert segments[0]["name"] == "甲技" and segments[0]["desc"] == "说明"
    assert (segments[0]["type"], segments[0]["type_name"]) == (0, "元素技")
    assert segments[0]["targets"][0] == {"instance_id": 1504, "slot": 4, "name": "[炫彩]夕辉映影·雷",
                                         "base_name": "雷", "index": 0, "attribute": None}
    # 幻元技：属性编号 22 → 中文名（官方属性表 21–28）
    assert (segments[1]["type"], segments[1]["type_name"]) == (2, "幻元技")
    assert segments[1]["targets"][0]["attribute"] == "神水"
    assert segments[1]["targets"][0]["slot"] == 1


def test_transform_info_empty_and_unknown_skill():
    assert arena_config.transform_info(transform_src(), "", {}) == ([], [])
    assert arena_config.transform_info(transform_src(), None, {}) == ([], [])
    # 空段跳过；技能不在官方转换技表里时类型未知、名称回退技能表（这里没有 → null）
    segments, _warnings = arena_config.transform_info(transform_src(), "$507999&1504:0", {})
    assert len(segments) == 1
    assert segments[0]["id"] == 507999 and segments[0]["name"] is None
    assert segments[0]["type"] is None and segments[0]["type_name"] == "元能技（类型未知）"


def test_transform_info_missing_target_warns():
    by_id = {1504: {"slot": 0, "name": "甲", "base_name": "甲"}}
    segments, warnings = arena_config.transform_info(transform_src(), "507396&1504:0", by_id)
    assert segments[0]["targets"][0]["name"] == "甲"
    segments, warnings = arena_config.transform_info(transform_src(), "507396&9999:0", by_id)
    assert segments[0]["targets"][0]["name"] is None
    assert segments[0]["targets"][0]["slot"] is None
    assert len(warnings) == 1 and "元能技 507396 的目标实例 9999 不在守阵里" == warnings[0]


def test_transform_info_out_of_range_attribute_is_none():
    by_id = {1813: {"slot": 0, "name": "乙", "base_name": "乙"}}
    segments, _warnings = arena_config.transform_info(transform_src(), "507560&1813:9", by_id)
    assert segments[0]["targets"][0]["attribute"] is None


# ---------------------------------------------------------------- 逐只配置与返回体

def test_defend_config_affix_hero_skin_and_unknowns():
    data = build_config()
    assert data["available"] is True
    assert data["affix"] == {"id": 6, "desc": "命中率+20%，抵抗之力+20",
                             "source": "官方 FormationAffixAttributeConfig"}
    assert data["hero_skill"]["name"] == "王血不朽" and data["hero_skill"]["id"] == 307605
    assert data["psychic_skill"]["name"] == "不灭神火归"
    assert data["transform_skills"] == []
    assert data["warnings"] == []
    assert data["unknown"] == {}

    pets = data["pets"]
    assert sorted(pets, key=int) == ["1504", "1505", "1801", "1813"]
    main = pets["1504"]
    assert main["base_race_id"] == 6984 and main["is_skin"] is True and main["base_name"] == "雷"
    assert main["role"] == "主精灵" and main["slot"] == 0 and main["carry_kind"] is None
    assert main["element"] == 23 and main["element_name"] == "神火"
    assert main["level"] == 120 and main["power"] == 30000 and main["custom_name"] == "小雷"
    # 合成 src 没有 cfg/base/gift_names：面板算不出来 → null + 中文原因，其余字段照常
    assert main["panel"] is None
    assert "养成编码不完整，无法计算面板" in main["unknown"]["panel"]
    assert main["equipment"]["stargod"][0]["name"] == "星神甲"
    assert main["equipment"]["sacred"] is None
    assert main["skills"]["normal"]["name"] == "普攻"
    assert main["panel_source"].startswith("按养成编码计算")

    # 同格附属：取主人的格；携带表里没有这对 → carry_kind null + 原因
    companion = pets["1505"]
    assert companion["role"] == "同格附属" and companion["slot"] == 0 and companion["carry_kind"] is None
    assert "官方携带配置里没有这对主人与附属" == companion["unknown"]["carry_kind"]
    # 契约精灵占自己的格子
    assert pets["1813"]["role"] == "契约精灵" and pets["1813"]["slot"] == 2
    # 图鉴里没有 7600：本体名未知 + 技能未知，但不伪造
    other = pets["1801"]
    assert other["base_race_id"] == 7600 and other["is_skin"] is False and other["base_name"] is None
    assert "base_name" in other["unknown"] and other["skills"] is None


def test_defend_config_affix_table_missing_and_unknown_skill():
    src = config_src(affixes=False)
    src["skills"] = {"807566": {"name": "不灭神火归", "desc": "通灵说明"}}
    data = build_config(src)
    assert data["affix"] == {"id": 6, "desc": None, "source": None}
    assert "官方阵型加成表不可用" in data["unknown"]["affix"]
    # 英雄技号没有名称：照常返回 id，name null + 中文原因
    assert data["hero_skill"] == {"id": 307605, "name": None, "desc": ""}
    assert "hero_skill" in data["unknown"]
    assert data["psychic_skill"]["name"] == "不灭神火归"
    # 号为空或 ≤0 → null
    item = defend_item()
    item["formation"]["hs"] = 0
    item["formation"]["pcs"] = -1
    data = build_config(config_src(), item)
    assert data["hero_skill"] is None and data["psychic_skill"] is None


def test_defend_config_affix_out_of_range_and_missing_row():
    item = defend_item()
    item["formation"]["addpi"] = 12
    data = build_config(config_src(), item)
    assert data["affix"] == {"id": 12, "desc": None, "source": None}
    assert "不是 0–9" in data["unknown"]["affix"]
    src = config_src()
    src["formation_affixes"] = {}
    data = build_config(src)
    assert data["affix"]["id"] == 6 and data["affix"]["desc"] is None
    assert "没有第 6 档" in data["unknown"]["affix"]


def test_defend_config_panel_keys_filtered(monkeypatch):
    """面板只保留 `model.PANEL_KEYS` 这些键（多出来的字段不往下传）。"""
    panel = dict((key, 1) for key in
                 ("生命", "速度", "超物攻", "超魔攻", "超物防", "超魔防", "暴击率", "防暴率",
                  "命中率", "闪避率", "破击率", "格挡率", "强化之力", "抵抗之力", "起始气势"))
    panel["额外字段"] = 9
    monkeypatch.setattr(arena_config, "panel_from_raw", lambda src, record: (panel, ["面板告警"]))
    data = build_config()
    main = data["pets"]["1504"]
    assert "额外字段" not in main["panel"] and main["panel"]["生命"] == 1
    assert main["warnings"] == ["面板告警"]
    # 顶层 warnings 按「先站位上的、再同格附属」汇总，并写明实例
    assert data["warnings"] == ["实例 1504：面板告警", "实例 1801：面板告警",
                               "实例 1813：面板告警", "实例 1505：面板告警"]


def test_defend_config_one_broken_pet_does_not_break_others():
    def boom(src, codes, catalog_items, unknown):
        raise ValueError("装备表坏了")

    data = build_config(equipment_fn=boom)
    assert len(data["pets"]) == 4
    for entry in data["pets"].values():
        assert entry["unknown"]["config"] == "该只精灵的配置计算失败：装备表坏了"
        assert entry["panel"] is None and entry["equipment"] is None
    assert data["affix"]["desc"] == "命中率+20%，抵抗之力+20"
    assert data["hero_skill"]["name"] == "王血不朽"


def test_defend_config_bad_ps_warns_and_returns_empty():
    item = defend_item()
    item["formation"]["ps"] = "1504#1801"
    data = build_config(config_src(), item)
    assert data["pets"] == {}
    assert any("cf.ps" in warning for warning in data["warnings"])


def test_base_race_and_skill_info():
    src = config_src()
    assert arena_config.base_race(src["dictionary"], 7433) == 6984
    assert arena_config.base_race(src["dictionary"], 6984) == 6984
    assert arena_config.base_race(src["dictionary"], 9999) == 9999          # 图鉴里没有：原样返回
    assert arena_config.skill_info(src, 307605)["name"] == "王血不朽"
    assert arena_config.skill_info(src, "307605")["name"] == "王血不朽"      # 键两种都试
    assert arena_config.skill_info(src, 0) is None
    assert arena_config.skill_info(src, None) is None
    assert arena_config.skill_info(src, 12345) == {"id": 12345, "name": None, "desc": ""}


# ---------------------------------------------------------------- 接口

def test_defend_config_endpoint(tmp_path):
    from tests.sim.test_webserver import arena_capture, arena_sim_server, get

    arena_capture(tmp_path)
    srv, base = arena_sim_server(tmp_path)
    try:
        status, ctype, body = get(base + "/api/arena/defend-config?task=%s&uid=101" % TASK)
        data = json.loads(body)
        assert status == 200 and ctype.startswith("application/json")
        assert data["available"] is True and len(data["pets"]) == 5
        assert data["pets"]["1744"]["role"] == "主精灵" and data["pets"]["1744"]["slot"] == 0
        # 桩资源没有官方阵型加成表：只给档位号 + 中文原因（不回退写死的文字）
        assert data["affix"] == {"id": 6, "desc": None, "source": None}
        assert "affix" in data["unknown"]
        # 元能技按 cf.tsd 的实例 id 找到守阵里的那一只
        assert data["transform_skills"][0]["targets"][0]["instance_id"] == 1744
        assert data["transform_skills"][0]["targets"][0]["slot"] == 0
        # 按玩家名同样能取到
        import urllib.parse
        status, _, body = get(base + "/api/arena/defend-config?task=%s&name=%s"
                              % (TASK, urllib.parse.quote("甲")))
        assert status == 200 and json.loads(body)["available"] is True
        # 参数与找不到的口径与 /api/arena/defend 一致
        assert get(base + "/api/arena/defend-config?task=nope&uid=1")[0] == 400
        assert get(base + "/api/arena/defend-config?task=%s" % TASK)[0] == 400
        assert get(base + "/api/arena/defend-config?task=%s&uid=999" % TASK)[0] == 404
        assert get(base + "/api/arena/defend-config?task=%s&uid=1&file=../x.json" % TASK)[0] == 400
        assert get(base + "/api/arena/defend-config?task=%s&uid=1&file=%s"
                   % (TASK, urllib.parse.quote("capture/不存在.json")))[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_defend_config_unavailable_resources_is_503(tmp_path):
    """官方资源加载失败：503（前端据此退回只显示编号），查看器其他接口不受影响。"""
    from aoqi_sim.webserver import SimContext, make_server
    from tests.sim.test_webserver import WEB_DIR, arena_capture, get

    arena_capture(tmp_path)

    def broken():
        raise OSError("断网")

    root = os.path.join(str(tmp_path), "output")
    os.makedirs(root, exist_ok=True)
    ctx = SimContext(str(tmp_path), str(tmp_path / "cache"), 8001, loader=broken)
    srv = make_server(root, 0, WEB_DIR, str(tmp_path), sim=ctx)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        status, _, body = get(srv_url(srv) + "/api/arena/defend-config?task=%s&uid=101" % TASK)
        assert status == 503 and "断网" in json.loads(body)["error"]
        # 不加载资源的守阵详情照常秒开
        status, _, body = get(srv_url(srv) + "/api/arena/defend?task=%s&uid=101" % TASK)
        assert status == 200 and json.loads(body)["name"] == "甲"
    finally:
        srv.shutdown()
        srv.server_close()


def srv_url(srv):
    return "http://127.0.0.1:%d" % srv.server_address[1]


def test_defend_config_bad_shenjue_writes_unknown_reason(monkeypatch):
    """源兽神觉编码格式错：sacred 为 None，并把解析警告写成未知原因（不只进 warnings）。"""
    monkeypatch.setattr(arena_config, "decode_shenjue",
                        lambda code, cfg: (None, ["源兽神觉编码格式不对：'坏'"]))
    data = build_config()
    main = data["pets"]["1504"]
    assert main["equipment"]["sacred"] is None
    assert main["unknown"]["equipment.sacred"] == "源兽神觉编码格式不对：'坏'"
    assert "equipment.sacred.name" not in main["unknown"]
