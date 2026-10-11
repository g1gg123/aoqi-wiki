"""携带预览沿用阵容构建资料，不把待召唤与书灵伪装成上场单位。"""
import copy
import json
import urllib.parse

import pytest

from aoqi_sim.carry import build_carry
from tests.sim.test_fifth_review_webserver import ROOT, body_of, rich_src
from tests.sim.test_webserver import get, sim_server


@pytest.mark.parametrize("kind,type_id,desc", [
    ("神使", "4", "携同乙出战"),
    ("天觉召唤", "8", "唤梦之湮，召唤乙出战"),
    ("书灵", "16", "令主人获得生命值与生命上限提升50%，并获得[强化受伤降低]"),
])
def test_carry_preview_读取同阵容主人与关联(tmp_path, kind, type_id, desc):
    def load():
        src = rich_src()
        src["dictionary"]["7580"] = dict(src["dictionary"]["6982"], raceId=7580)
        src["base"][7580] = copy.deepcopy(src["base"][6982])
        src["ideals"]["PET_CONFIGS"]["7580"] = src["ideals"]["PET_CONFIGS"]["6982"]
        src["almighty"] = {7580: {"hero": "基础效果：己阵精灵增加生命50000点",
                                  "summon": "唤梦之湮，进入战斗时，若自身有[龙尊权能]状态，在己阵最后的空位召唤天觉契约精灵出战",
                                  "psychic": "第2、3个大回合开始时，若自身有[龙尊权能]状态，化身为龙形态（同时可视为变身状态），解除无法回血效果、[疗愈衰减]，恢复自身100%基础生命值上限的生命值，获得[抢占先机]，并令自身的天觉契约精灵恢复自身100%基础生命值上限的生命值",
                                  "form": 7581}}
        src["carry"] = build_carry([{"c": "7580", "ced": "7577", "type": type_id, "sdes": desc}], src["dictionary"])
        return src, {}
    srv, base = sim_server(tmp_path, loader=load, program_dir=ROOT)
    side = {"formation": {"ps": [{"p": 3, "r": 7580, "ar": 2, "a": {"p": 3, "r": 7577}}], "sc": {}},
            "extras": {"a3": {"panel_override": {"超魔攻": 765432}}}, "affix": 0}
    try:
        query = urllib.parse.urlencode({"race_id": 7577, "team": 0, "slot": 3, "role": "link", "owner_slot": 3,
                                       "side": json.dumps(side), "extras": json.dumps(side["extras"]["a3"])})
        response = get(base + "/api/unit-preview?" + query)
        data = body_of(response)
        assert response[0] == 200, data
        assert data["carry_kind"] == kind
        assert data["overridden"]["超魔攻"] == 765432
        if kind == "天觉召唤":
            assert "龙尊权能" in data["carry_note"] and "最大" in data["carry_note"]
        if kind == "书灵":
            assert data["initial"] is None and data["book_effects"] == [desc]
        query = urllib.parse.urlencode({"race_id": 7580, "slot": 3, "role": "main", "side": json.dumps(side)})
        response = get(base + "/api/unit-preview?" + query)
        assert response[0] == 200, body_of(response)
        if kind == "书灵":
            assert body_of(response)["book_effects"] == [desc]
    finally:
        srv.shutdown()
        srv.server_close()


def test_contract_preview_独立关联按自己的格号取养成(tmp_path):
    srv, base = sim_server(tmp_path, loader=lambda: (rich_src(), {}), program_dir=ROOT)
    side = {"formation": {"ps": [{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}], "sc": {}},
            "extras": {"a8": {"panel_override": {"超魔攻": 123456}}}}
    try:
        query = urllib.parse.urlencode({"race_id": 7577, "slot": 8, "owner_slot": 0, "role": "link", "side": json.dumps(side)})
        response = get(base + "/api/unit-preview?" + query)
        data = body_of(response)
        assert response[0] == 200, data
        assert data["overridden"]["超魔攻"] == 123456
    finally:
        srv.shutdown()
        srv.server_close()


def test_sim_battle_动态天觉元数据来自自己的模板(tmp_path):
    from aoqi_sim.webserver import _sim_battle
    run = "sim/web/runs/test-carry"
    directory = tmp_path / run
    directory.mkdir(parents=True)
    summoned = {"uid": "0:200", "team": 0, "fighter_id": 200, "race_id": 7573, "name": "终湮魔誓",
                "slot": None, "panel": {"生命": 3964636}, "initial": {"hp": 8029272, "max_hp": 8029272},
                "element": 27, "tags": ["契约"]}
    owner = {"uid": "0:100", "team": 0, "name": "断界终湮", "race_id": 7580,
             "panel": {"生命": 3658082}, "summon": summoned}
    (directory / "input.json").write_text(json.dumps({"units": [owner]}), encoding="utf-8")
    (directory / "battle-0.json").write_text(json.dumps({"log": [{"type": "伴生", "unit": "0:100#天觉契约",
        "owner": "0:100", "kind": "天觉契约", "race_id": 7573, "slot": 8}]}), encoding="utf-8")
    result = _sim_battle(object(), str(tmp_path), run, 0)
    actual = result["units"][1]
    assert actual["name"] == "终湮魔誓" and actual["race_id"] == 7573 and actual["slot"] == 8
    assert actual["initial"]["hp"] == actual["max_hp"] == 8029272
    assert actual["relation"] == {"kind": "天觉契约", "owner": "0:100"}


@pytest.mark.parametrize("team", [0, 1])
def test_pvp_opponent_http_天觉预览保留全阵生命条件(tmp_path, monkeypatch, team):
    from aoqi_sim import webserver
    from tests.sim.test_inputs import formation_src, ROSTER
    from tests.sim.test_lineup import opponent, raw
    from tests.sim.test_carry_runtime import owner as runtime_owner
    from tests.sim.test_trial_mode import src_stub
    src = formation_src()
    src.update({key: value for key, value in src_stub().items() if key not in src})
    src["base"][7580] = copy.deepcopy(src["base"][6982])
    src["base"][7573] = copy.deepcopy(src["base"][6982])
    src["dictionary"]["7573"]["legendSkillNo"] = 927573
    src["skills"]["927573"] = {"desc": "进入战斗时，若己阵使用了灵初路因加德，则获得生命与生命上限提升100%"}
    src["almighty"] = {7580: runtime_owner()["almighty"]}
    src["carry"] = [{"type": "天觉召唤", "carriers": [7580], "carried": [7573], "desc": "唤梦之湮"}]
    monkeypatch.setattr(webserver, "_roster_file", lambda _sim: ROSTER)
    monkeypatch.setattr(webserver, "_roster_powers", lambda _sim: {})
    opp = opponent("11#0#0#0#0#0#0#0#0", [raw(11, race=7580, cepi=12), raw(12, race=7573)])
    monkeypatch.setattr(webserver, "_opponent_messages", lambda *_args: {77: opp})
    srv, base = sim_server(tmp_path, loader=lambda: (src, {}), program_dir=ROOT)
    side = {"formation": {"ps": [{"p": 0, "r": 7580, "ar": 2, "a": {"p": 0, "r": 7573}}], "sc": {}},
            "extras": {}, "pvp": {"pcap": "合成", "uid": 77}}
    try:
        query = urllib.parse.urlencode({"race_id": 7573, "slot": 0, "role": "link", "team": team,
                                       "scene": "排位赛", "side": json.dumps(side)})
        response = get(base + "/api/unit-preview?" + query)
        data = body_of(response)
        assert response[0] == 200, data
        assert data["carry_kind"] == "天觉召唤"
        assert data["initial"]["max_hp"] == 2 * (data["overridden"]["生命"] + 50000)
    finally:
        srv.shutdown()
        srv.server_close()
