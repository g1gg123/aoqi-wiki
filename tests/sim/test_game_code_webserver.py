# -*- coding: utf-8 -*-
"""阵型代码的两个网页接口：`/api/formation/encode` 与 `/api/arena/defend` 的「只用本体」代码。

用合成资源桩与合成守阵数据；`/api/arena/defend` 必须保持**不加载官方资源**（`base_applied` 为
假、名字与代码按记录原样），只有资源已经加载过时才顺手换算成本体。资源不可用时
`/api/formation/encode` 照常返回代码，只在 `game_warnings` 里说明按原编号写出。
"""
import json
import os
import threading

import pytest

from aoqi_client.formation_code import game_parse
from tests.sim.test_webserver import get, post, sim_server


def _trial_src():
    from tests.sim.test_lineup import trial_src

    return trial_src()


def _base_src():
    """在图鉴里加一只皮肤 6983：本体是 6982（orgName「[灵初]甲」）。"""
    src = _trial_src()
    src["dictionary"]["6983"] = {"groupRaceId": 6982, "attributes": "22", "job": "21",
                                 "orgName": "[灵初]甲皮肤", "norSkillNo": 0, "ultSkillNo": 0,
                                 "legendSkillNo": None}
    return src


# ---------------------------------------------------------------- /api/formation/encode

def test_formation_encode_returns_game_code(tmp_path):
    srv, base = sim_server(tmp_path, loader=lambda: (_trial_src(), {}))
    try:
        formation = {"ps": [{"p": 0, "r": 6982, "a": {"p": 4, "r": 7577}}, {"p": 4, "r": 7577}],
                     "sc": {"h": {"i": 306486}}, "i": 17, "a": 1}
        status, data = post(base + "/api/formation/encode", {"formation": formation})
        assert status == 200, data
        # 内部宽松编码保持原样（PVP 镜像等逻辑依赖它）
        from aoqi_client.formation_code import encode

        assert data["code"] == encode(formation)
        # game_code 是官方算法版本：契约精灵只写在召唤者的 a 里、ar 一定写出
        result = game_parse(data["game_code"])
        assert result["ok"] is True, result["errors"]
        assert result["object"]["ps"] == [{"p": 0, "r": 6982, "a": {"p": 4, "r": 7577}, "ar": 1}]
        assert result["object"]["sc"]["h"] == {"i": 306486}
        assert result["object"]["sc"]["p"] == {"i": 0}
        assert result["object"]["sc"]["ts"] == {"s": []}
        assert data["game_warnings"] == []
        # 旧字段仍在
        assert data["note"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_formation_encode_writes_base_race_without_face(tmp_path):
    """资源可用：皮肤 6983 换成本体 6982、主条目与 `a` 的 `f` 都删掉。"""
    srv, base = sim_server(tmp_path, loader=lambda: (_base_src(), {}))
    try:
        formation = {"ps": [{"p": 0, "r": 6983, "f": 6999, "a": {"p": 4, "r": 6983, "f": 6999}}],
                     "sc": {}, "i": 17}
        status, data = post(base + "/api/formation/encode", {"formation": formation})
        assert status == 200, data
        assert data["game_warnings"] == [], data["game_warnings"]
        result = game_parse(data["game_code"])
        assert result["ok"] is True
        assert result["object"]["ps"] == [{"p": 0, "r": 6982, "ar": 1, "a": {"p": 4, "r": 6982}}]
        # 内部宽松编码（PVP 镜像用）保持原样，含 f
        from aoqi_client.formation_code import encode

        assert data["code"] == encode(formation)
    finally:
        srv.shutdown()
        srv.server_close()


def test_formation_encode_falls_back_when_resources_unavailable(tmp_path):
    """资源不可用（桩抛 SimUnavailable）：照常返回代码，只在提示里说明按原编号写出。"""
    def broken():
        raise OSError("断网")

    srv, base = sim_server(tmp_path, loader=broken)
    try:
        formation = {"ps": [{"p": 0, "r": 6983, "f": 6999}], "sc": {}}
        status, data = post(base + "/api/formation/encode", {"formation": formation})
        assert status == 200, data
        assert "官方资源不可用，代码里的精灵按原编号写出（可能是皮肤）" in data["game_warnings"], \
            data["game_warnings"]
        assert game_parse(data["game_code"])["object"]["ps"] == [{"p": 0, "r": 6983, "f": 6999}]
    finally:
        srv.shutdown()
        srv.server_close()


def test_formation_encode_affix_and_warnings(tmp_path):
    srv, base = sim_server(tmp_path, loader=lambda: (_trial_src(), {}))
    try:
        formation = {"ps": [{"p": 0, "r": 6982}], "sc": {}}
        status, data = post(base + "/api/formation/encode", {"formation": formation})
        assert status == 200
        assert game_parse(data["game_code"])["object"]["a"] == 0
        assert any("阵型 id 未知" in message for message in data["game_warnings"]), data["game_warnings"]
        # 显式传 affix 时以它为准（该方 side.affix）
        status, data = post(base + "/api/formation/encode", {"formation": formation, "affix": 6})
        assert status == 200
        assert game_parse(data["game_code"])["object"]["a"] == 6
        status, data = post(base + "/api/formation/encode", {"formation": {"ps": "x"}})
        assert status == 400 and data["error"]
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- /api/arena/defend

def _skin_defend():
    """一只皮肤精灵 6983（本体 6982、外观 6999）：资源加载前是皮肤，加载后是本体。"""
    pets = [{"id": 1801, "r": 6983, "n": "[灵初]甲皮肤", "fr": 6999, "lv": 120, "zdl": 30000,
             "sepi": -1, "cepi": -1}]
    return {"name": "合成对手", "uid": 101, "rank": 1, "speed": 1200, "power": 409707,
            "formation": {"ps": "1801#0#0#0#0#0#0#0#0", "id": 17, "addpi": 6,
                          "hs": 306486, "pcs": 806477, "tsd": ""},
            "pets": pets, "raw": {}}


def _write_capture(tmp_path, defend=None):
    capture_dir = os.path.join(str(tmp_path), "capture")
    os.makedirs(capture_dir, exist_ok=True)
    data = {"arena": {"rank_lists": [], "defends": [defend or _skin_defend()]},
            "qc": {"rank_lists": [], "defends": []}, "warnings": [], "source": "pcap",
            "job": {"name": "竞技场-经典-战区1", "mode": "arena", "field": "classic", "zone": 1, "top": 5}}
    with open(os.path.join(capture_dir, "roster-a-rank-data.json"), "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


def _arena_server(tmp_path, loader=None, defend=None):
    _write_capture(tmp_path, defend)
    return sim_server(tmp_path, loader=loader or (lambda: (_trial_src(), {})))


def test_arena_defend_keeps_record_values_and_does_not_load_resources(tmp_path):
    loaded = {"count": 0}

    def loader():
        loaded["count"] += 1
        return _base_src(), {}

    srv, base = _arena_server(tmp_path, loader=loader)
    try:
        status, _, raw = get(base + "/api/arena/defend?task=classic-zone1&uid=101")
        assert status == 200
        detail = json.loads(raw)
        result = game_parse(detail["code"])
        assert result["ok"] is True, result["errors"]
        # 资源没加载：代码与名字都按记录原样（皮肤 r + faceId）、没有换算本体
        assert result["object"]["ps"] == [{"p": 0, "r": 6983, "f": 6999}]
        assert result["object"]["a"] == 6 and result["object"]["i"] == 17
        assert detail["names"] == {"6983": "[灵初]甲皮肤"}
        assert detail["base_applied"] is False and "code_skin_off" not in detail
        assert loaded["count"] == 0                    # 这一路**没有触发加载**
    finally:
        srv.shutdown()
        srv.server_close()


def test_arena_defend_uses_base_race_and_names_after_resources_loaded(tmp_path):
    srv, base = _arena_server(tmp_path, loader=lambda: (_base_src(), {}))
    try:
        status, _, _ = get(base + "/api/catalog")                 # 先加载官方资源
        assert status == 200
        status, _, raw = get(base + "/api/arena/defend?task=classic-zone1&uid=101")
        assert status == 200
        detail = json.loads(raw)
        assert detail["base_applied"] is True
        result = game_parse(detail["code"])
        assert result["ok"] is True
        assert result["object"]["ps"] == [{"p": 0, "r": 6982}]
        assert all("f" not in entry for entry in result["object"]["ps"])
        # 名字换成本体名（图鉴 6982 的 orgName），精灵表也带上本体编号
        assert detail["names"] == {"6983": "[灵初]甲"}
        rows = {row["instance_id"]: row for row in detail["pets"]}
        assert rows[1801]["name"] == "[灵初]甲" and rows[1801]["base_race_id"] == 6982
        # formation（棋盘与模拟器右阵用的）保持记录原值
        assert detail["formation"]["ps"][0]["r"] == 6983
    finally:
        srv.shutdown()
        srv.server_close()
