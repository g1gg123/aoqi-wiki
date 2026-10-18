# -*- coding: utf-8 -*-
"""阵型代码的两个网页接口：`/api/formation/encode` 的官方版本与 `/api/arena/defend` 的去皮肤代码。

用合成资源桩与合成守阵数据；`/api/arena/defend` 必须保持**不加载官方资源**（`code_skin_off` 为
None），只有资源已经加载过时才顺手给出「去皮肤」版本。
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

def _arena_defend(contract=True, companion=None):
    # `sepi`/`cepi` 存的是**实例号**（与 test_arena_config.py 的 1801 sepi=1813 同口径）
    pets = [{"id": 1801, "r": 6982, "n": "极", "lv": 120, "zdl": 30000,
             "sepi": 1398 if contract else -1, "cepi": companion if companion else -1}]
    if contract:
        pets.append({"id": 1398, "r": 7577, "n": "契约兽", "lv": 120, "zdl": 20000,
                     "sepi": -1, "cepi": -1})
    if companion:
        pets.append({"id": 1815, "r": companion, "n": "同格附属", "lv": 120, "zdl": 20000,
                     "sepi": -1, "cepi": -1})
    return {"name": "合成对手", "uid": 101, "rank": 1, "speed": 1200, "power": 409707,
            # 契约兽 1398 占 1 号格（`cf.ps` 的第 2 项）
            "formation": {"ps": "1801#1398#0#0#0#0#0#0#0", "id": 17, "addpi": 6,
                          "hs": 306486, "pcs": 806477, "tsd": ""},
            "pets": pets, "raw": {}}


def _write_capture(tmp_path):
    capture_dir = os.path.join(str(tmp_path), "capture")
    os.makedirs(capture_dir, exist_ok=True)
    data = {"arena": {"rank_lists": [], "defends": [_arena_defend()]},
            "qc": {"rank_lists": [], "defends": []}, "warnings": [], "source": "pcap",
            "job": {"name": "竞技场-经典-战区1", "mode": "arena", "field": "classic", "zone": 1, "top": 5}}
    with open(os.path.join(capture_dir, "roster-a-rank-data.json"), "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


def _arena_server(tmp_path, loader=None):
    _write_capture(tmp_path)
    return sim_server(tmp_path, loader=loader or (lambda: (_trial_src(), {})))


def test_arena_defend_code_is_game_code_and_does_not_load_resources(tmp_path):
    loaded = {"count": 0}

    def loader():
        loaded["count"] += 1
        return _trial_src(), {}

    srv, base = _arena_server(tmp_path, loader=loader)
    try:
        status, _, raw = get(base + "/api/arena/defend?task=classic-zone1&uid=101")
        assert status == 200
        detail = json.loads(raw)
        result = game_parse(detail["code"])
        assert result["ok"] is True, result["errors"]
        assert result["object"]["ps"] == [{"p": 0, "r": 6982, "a": {"p": 1, "r": 7577}, "ar": 1}]
        assert result["object"]["a"] == 6 and result["object"]["i"] == 17
        # 没有加载资源时不给「去皮肤」版本，而且这一路**没有触发加载**
        assert detail["code_skin_off"] is None
        assert loaded["count"] == 0
    finally:
        srv.shutdown()
        srv.server_close()


def test_arena_defend_skin_off_appears_after_resources_loaded(tmp_path):
    srv, base = _arena_server(tmp_path)
    try:
        status, _, _ = get(base + "/api/catalog")                 # 先加载官方资源
        assert status == 200
        status, _, raw = get(base + "/api/arena/defend?task=classic-zone1&uid=101")
        assert status == 200
        detail = json.loads(raw)
        assert detail["code_skin_off"] is not None
        assert game_parse(detail["code_skin_off"])["ok"] is True
        assert any("groupRaceId" in message for message in detail["warnings"]), detail["warnings"]
    finally:
        srv.shutdown()
        srv.server_close()
