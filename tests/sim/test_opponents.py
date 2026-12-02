import json

import pytest

from aoqi_sim.inputs import from_report
from aoqi_sim.opponents import opponents_from_messages, opponents_from_pcap
from aoqi_sim.sources import panel_from_raw
from tests.client.netbuild import frame, pcapng, server_segments
from tests.client.test_progression import RAW
from tests.sim.test_inputs import battle, fighter, src_stub


def opponent_message(uid=77, records=None, addpi=3, tsd="507148&2:0", name="合成对手"):
    return {"_cmd": "16_24_F", "r": 0, "p": {
        "uid": uid, "n": name, "cf": {"tsd": tsd, "addpi": addpi},
        "cl": list(records if records is not None else [dict(RAW, id=5, r=6982)])}}


def enemy_raw(attr="23"):
    raw = dict(RAW, id=5, r=6982, lv=120,
               ip="120#0#0#0#0#0#0#120#100#100#100#100", attr=attr)
    return raw


def test_panel_from_raw_treats_missing_shenjue_as_no_sacred():
    """`shenjue` 为 null 的精灵按「没有源兽神觉」算面板，不再抛「养成编码不完整」。

    2026-11-30 真实排位守阵（`capture/roster-20261130-123542.pcapng`，uid 162571123）里
    4 只 1 级精灵的 `shenjue` 全是 null；与 `aoqi_client.progression.decode_shenjue` 的
    「空串 / 编号 0 / 0#0#0|0:0 = 没有源兽」同口径。
    """
    src = src_stub()
    base = enemy_raw()
    panel, warnings = panel_from_raw(src, dict(base, shenjue=None))
    zero, _ = panel_from_raw(src, dict(base, shenjue="0#0#0|0:0"))
    sacred, _ = panel_from_raw(src, dict(base, shenjue=RAW["shenjue"]))
    assert warnings == []
    assert panel == zero                       # null 与「编号 0」等价
    assert panel["生命"] < sacred["生命"]      # 没有源兽神觉 ⇒ 少一份定值加成


def test_lineup_from_opponent_tolerates_level1_unit_without_shenjue():
    """真实守阵里「1 级精灵 + shenjue=null」不能把整份阵容判死（实例 1457 的现场形状）。"""
    from aoqi_sim.lineup import lineup_from_opponent

    record = dict(enemy_raw(), id=1457, lv=1, zdl=1082, shenjue=None)
    opponent = {"uid": 162571123, "name": "合成守阵",
                "cf": {"ps": "-1#1457#-1#5#-1#-1#-1#-1#-1", "addpi": 0, "hs": 0},
                "records": {1457: record, 5: enemy_raw()}}
    _formation, units, _progressions, _extra, warnings = lineup_from_opponent(src_stub(), opponent)
    assert sorted(unit["fighter_id"] for unit in units) == [5, 1457]
    assert all(unit["panel"] and unit["panel"]["生命"] > 0 for unit in units)
    assert not any("养成编码不完整" in text for text in warnings)


def report_with_enemies(*fighters):
    result = battle()
    result["fighters"] = [result["fighters"][0]] + list(fighters)
    return result


def test_opponents_from_messages_keeps_last_message_and_integer_record_ids():
    first = opponent_message(records=[dict(RAW, id="5", r=6982)], name="旧名")
    last = opponent_message(records=[dict(RAW, id="6", r=6982)], name="新名")
    got = opponents_from_messages([first, {"_cmd": "2_1_10", "pl": []}, last])
    assert list(got) == [77]
    assert got[77]["name"] == "新名"
    assert got[77]["records"] == {6: last["p"]["cl"][0]}


def test_opponents_from_pcap_reads_synthetic_downlink(tmp_path):
    message = opponent_message(records=[dict(RAW, id=5, r=6982)])
    data = frame(message)
    capture = pcapng(server_segments(data, size=10000))
    path = tmp_path / "opponent.pcapng"
    path.write_bytes(capture)
    assert opponents_from_pcap(str(path))[77]["records"][5]["id"] == 5


def test_from_report_uses_opponent_record_for_panel_and_progression(monkeypatch):
    import aoqi_sim.inputs as input_module

    record = enemy_raw()
    expected, _ = panel_from_raw(src_stub(), record)
    captured = {}
    real_assemble = input_module._assemble

    def capture_assemble(src, units, entry_ids, handler_races, progressions=None, plugins=None):
        captured.update(progressions or {})
        return real_assemble(src, units, entry_ids, handler_races, progressions, plugins)

    monkeypatch.setattr(input_module, "_assemble", capture_assemble)
    report = report_with_enemies(fighter(1, 5, 1, 2, 12050000, 100713, 200713))
    inp, _ = from_report(src_stub(), report, {}, opponent={
        "uid": 77, "name": "合成对手", "cf": {"tsd": "", "addpi": 3}, "records": {5: record}})
    enemy = next(unit for unit in inp["units"] if unit["team"] == 1)
    assert enemy["panel"] == {key: expected[key] for key in expected if key in enemy["panel"]}
    assert enemy["panel"] is not None
    assert captured["1:5"] == {"stargod": record["sgs"], "astrolabe": record["astrolabe"],
                              "badge": record["badge"]}
    assert inp["sources"]["opponent"]["matched"] == [5]
    assert inp["sources"]["opponent"]["unmatched"] == []


def test_from_report_missing_opponent_record_leaves_enemy_panel_empty():
    report = report_with_enemies(fighter(1, 5, 1, 2, 12050000, 100713, 200713),
                                 fighter(1, 6, 2, 2, 1000000, 100713, 200713))
    inp, warnings = from_report(src_stub(), report, {}, opponent={
        "uid": 77, "name": "合成对手", "cf": {}, "records": {5: enemy_raw()}})
    enemies = {unit["fighter_id"]: unit for unit in inp["units"] if unit["team"] == 1}
    assert enemies[5]["panel"] is not None and enemies[6]["panel"] is None
    assert inp["sources"]["opponent"]["matched"] == [5]
    assert inp["sources"]["opponent"]["unmatched"] == [6]
    assert any("队 1 单位 6" in warning and "没有面板" in warning for warning in warnings)


def test_formation_panel_precedes_opponent_and_opponent_precedes_override(monkeypatch):
    import aoqi_sim.inputs as input_module

    template_panel = {"生命": 2000000, "速度": 1500, "超物攻": 1000, "超魔攻": 900,
                      "超物防": 800, "超魔防": 700}
    monkeypatch.setattr(input_module, "enemy_panels", lambda *_: (
        {5: {"panel": template_panel, "stage": {}, "codes": {}}}, {}, []))
    report = report_with_enemies(fighter(1, 5, 1, 2, 12050000, 100713, 200713))
    override = {"生命": 3000000, "速度": 1000, "超物攻": 10, "超魔攻": 10, "超物防": 10, "超魔防": 10}
    opponent = {"uid": 77, "name": "合成对手", "cf": {}, "records": {5: enemy_raw()}}

    formed, _ = from_report(src_stub(), report, {}, formation_id=1,
                            enemy_panel_overrides={"5": override}, opponent=opponent)
    assert formed["units"][1]["panel"] == template_panel

    raw_panel, _ = panel_from_raw(src_stub(), enemy_raw())
    without_formation, _ = from_report(src_stub(), report, {}, enemy_panel_overrides={"5": override},
                                       opponent=opponent)
    assert without_formation["units"][1]["panel"] == {
        key: raw_panel[key] for key in raw_panel if key in without_formation["units"][1]["panel"]}


def test_opponent_transform_skill_activates_matching_enemy_element():
    report = report_with_enemies(fighter(1, 5, 1, 2, 12050000, 100713, 200713))
    report["fighters"][1]["raw"]["attr"] = "23"
    record = enemy_raw(attr="23")
    inp, warnings = from_report(src_stub(), report, {}, opponent={
        "uid": 77, "name": "合成对手", "cf": {"tsd": "507148&2:0", "addpi": 3}, "records": {5: record}})
    enemy = inp["units"][1]
    assert [plugin["id"] for plugin in enemy["plugins"]] == ["元素技:507148:1:5"]
    assert inp["sources"]["opponent"]["element_skill"] == 507148
    assert "元能技 507148 的[至元御寰]部分未建模" not in warnings


def test_from_report_cli_uses_opponent_json_addpi_and_reports_warning(tmp_path, monkeypatch, capsys):
    import types
    import battle_sim_main as app

    report = report_with_enemies(fighter(1, 5, 1, 2, 12050000, 100713, 200713))
    report["raw"] = {"or": {"team": [{"id": 0, "players": [{"id": 11}]},
                             {"id": 1, "players": [{"id": 77}]}]}}
    inspection = tmp_path / "inspection.json"
    inspection.write_text(json.dumps({"status": "found", "capture_complete": True, "battles": [report]}),
                          encoding="utf-8")
    opponent_path = tmp_path / "opponent.json"
    opponent_path.write_text(json.dumps(opponent_message(records=[enemy_raw()])), encoding="utf-8")
    monkeypatch.setattr(app, "fetch_all", lambda *_args, **_kwargs: types.SimpleNamespace(files={}))
    monkeypatch.setattr(app, "load_sources", lambda _files, provenance=None: src_stub())
    monkeypatch.setattr(app, "load_dir", lambda _path: {})
    monkeypatch.setattr(app, "load_handlers", lambda: {})
    # 显式给空背包：否则 CLI 会读程序目录下使用者真实的 output/roster.json，
    # 合成战报里的单位 2102 一旦与该背包里的实例撞号，就会拿真实养成编码去算面板而报错。
    roster_path = tmp_path / "roster.json"
    roster_path.write_text(json.dumps({"pets": []}), encoding="utf-8")
    out = tmp_path / "input.json"
    assert app.main(["from-report", "--inspection", str(inspection), "--opponent-json", str(opponent_path),
                     "--roster", str(roster_path),
                     "--out", str(out), "--cache", str(tmp_path / "synthetic-cache")]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["units"][1]["panel"] is not None
    assert data["scene"]["formation_affix"]["1"] == 3
    assert "敌方阵型加成取自对手阵容 addpi=3（编号对应待验证）" in capsys.readouterr().out


def test_opponents_from_pcap_uses_given_port(tmp_path, monkeypatch):
    import aoqi_sim.opponents as mod
    seen = []
    monkeypatch.setattr(mod, "server_streams", lambda data, port=8000: seen.append(port) or [])
    path = tmp_path / "x.pcapng"
    path.write_bytes(b"")
    assert mod.opponents_from_pcap(str(path), port=8001) == {}
    assert seen == [8001]


def test_ranked_opponent_command_is_read():
    """排位赛查看对手下发 16_6_11，结构与 16_24_F 相同。"""
    message = {"_cmd": "16_6_11", "r": 1, "p": {"uid": 7, "n": "对手", "cf": {"addpi": 2},
                                                 "cl": [{"id": 744, "race": 9002}]}}
    opponents = opponents_from_messages([message])
    assert opponents[7]["records"][744]["race"] == 9002
    assert opponents[7]["cf"]["addpi"] == 2
