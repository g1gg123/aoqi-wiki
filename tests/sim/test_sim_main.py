import json
import os

import pytest

import battle_sim_main as app
from tests.sim.simbuild import make_input, make_unit


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(path)


def no_network(*args, **kwargs):
    raise AssertionError("这条命令不应访问网络")


def stub_source(monkeypatch):
    """把 from-report 的资源来源换成桩：禁止联网，只验证输出路径处理。"""
    import types
    monkeypatch.setattr(app, "fetch_all", lambda downloader, keys=None: types.SimpleNamespace(files={}))
    monkeypatch.setattr(app, "load_sources",
                        lambda files, provenance=None: {"skills": {}, "cfg": None})
    monkeypatch.setattr(app, "from_report",
                        lambda *a, **k: (make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), []))


def inspection_file(tmp_path):
    return write(tmp_path / "insp.json", {"status": "found", "capture_complete": True, "battles": [{}]})


def test_from_report_scene_preset(tmp_path, monkeypatch, capsys):
    stub_source(monkeypatch)
    captured = {}

    def capture(*args, **kwargs):
        captured.update(kwargs)
        return make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), ["原有警告"]

    monkeypatch.setattr(app, "from_report", capture)
    assert app.main(["from-report", "--inspection", inspection_file(tmp_path),
                     "--roster", str(tmp_path / "missing.json"), "--out", str(tmp_path / "in.json"),
                     "--cache", str(tmp_path / "临时资源"), "--preset", "神运死令-4",
                     "--scene-plugin", "0:scene.shenyunsiling-4", "--affix", "1"]) == 0
    assert captured["scene"] == {"plugins": {"0": ["scene.shenyunsiling-4"],
                                             "1": ["scene.shenyunsiling-4"]},
                                 "handlers": {"0": [], "1": []},
                                 "formation_affix": {"0": 1, "1": 0}}
    output = capsys.readouterr().out
    assert "警告：原有警告" in output and "待验证" in output


def test_offline_start_option_is_passed_to_resource_loader(tmp_path, monkeypatch):
    """缓存里有多份内容不同的 start.xml 时，--start 显式指定要能传到离线读取。"""
    import types
    seen = {}
    monkeypatch.setattr(app, "offline_fetch",
                        lambda cache, keys=None, start=None: seen.update(cache=cache, start=start) or object())
    start = str(tmp_path / "play" / "start~1.xml")
    app._fetch_sources(types.SimpleNamespace(offline_cache=True, cache=str(tmp_path / "cache"), start=start))
    assert seen == {"cache": str(tmp_path / "cache"), "start": start}


def test_from_report_cli_accepts_start_option(tmp_path, monkeypatch):
    captured = {}
    monkeypatch.setattr(app, "Downloader", lambda _cache: object())
    monkeypatch.setattr(app, "cmd_from_report", lambda args, _downloader: captured.update(vars(args)) or 0)
    start = str(tmp_path / "start.xml")
    assert app.main(["from-report", "--inspection", str(tmp_path / "inspection.json"),
                     "--out", str(tmp_path / "input.json"), "--offline-cache", "--start", start]) == 0
    assert captured["start"] == start and captured["offline_cache"] is True


def test_from_report_accepts_repeated_element_skill_arguments(tmp_path, monkeypatch):
    captured = {}
    monkeypatch.setattr(app, "Downloader", lambda _cache: object())
    monkeypatch.setattr(app, "cmd_from_report", lambda args, _downloader: captured.update(vars(args)) or 0)
    assert app.main(["from-report", "--inspection", str(tmp_path / "inspection.json"),
                     "--out", str(tmp_path / "input.json"), "--element-skill", "507006",
                     "--element-skill", "506909"]) == 0
    assert captured["element_skill"] == [507006, 506909]


def test_unknown_preset_without_network(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(app, "fetch_all", no_network)
    assert app.main(["from-report", "--inspection", inspection_file(tmp_path),
                     "--out", str(tmp_path / "in.json"), "--cache", str(tmp_path / "临时资源"),
                     "--preset", "不存在"]) == 1
    output = capsys.readouterr().out
    assert "不存在" in output and "神运死令-4" in output


def test_presets_command(capsys):
    assert app.main(["presets"]) == 0
    output = capsys.readouterr().out
    for name in ("神运死令-4", "排位赛", "经典竞技场", "传奇竞技场"):
        assert name in output


def test_from_code_scene_file(tmp_path, monkeypatch):
    stub_source(monkeypatch)
    captured = {}

    def capture(*args, **kwargs):
        captured.update(kwargs)
        return make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), []

    monkeypatch.setattr(app, "from_formation", capture)
    roster = write(tmp_path / "roster.json", {"pets": []})
    enemy = write(tmp_path / "enemy.json", {"version": 1, "units": []})
    preset = write(tmp_path / "preset.json", {"id": "单文件", "name": "单文件预设", "kind": "pvp",
                                              "status": "实战验证", "scene": {"lineup": "5+1"}})
    assert app.main(["from-code", "--code", "测试阵型", "--enemy", enemy, "--roster", roster,
                     "--out", str(tmp_path / "in.json"), "--cache", str(tmp_path / "临时资源"),
                     "--preset", preset, "--scene-handler", "1:scene:专职强化", "--affix", "7"]) == 0
    assert captured["scene"] == {"lineup": "5+1", "plugins": {"0": [], "1": []},
                                 "handlers": {"0": [], "1": ["scene:专职强化"]},
                                 "formation_affix": {"0": 7, "1": 0}}


def test_bad_scene_options_without_network(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(app, "fetch_all", no_network)
    invalid_file = write(tmp_path / "invalid.json", {"id": "无效"})
    for options in (["--scene-plugin", "2:插件"], ["--scene-plugin", "0:未知插件"],
                    ["--scene-handler", "1:scene:未知处理器"], ["--preset", invalid_file]):
        assert app.main(["from-code", "--code", "测试阵型", "--enemy", "未读取的敌方阵容.json",
                         "--out", str(tmp_path / "in.json"), "--cache", str(tmp_path / "临时资源")]
                        + options) == 1
        assert "失败：" in capsys.readouterr().out


def test_run_writes_result_and_log(tmp_path):
    inp = write(tmp_path / "in.json", make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)],
                                                   rules={"restraint": "off"}))
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    code = app.main(["run", "--input", inp, "--plugins", str(plugins), "--out", str(tmp_path / "out")])
    assert code == 0
    result = json.loads((tmp_path / "out" / "sim-result.json").read_text(encoding="utf-8"))
    # 2026-11-03 受击回气：先手的 0:1 打一下就把 1:2 喂到 100，1:2 反手超杀（1000）直接打死 0:1
    assert result["winner"] == 1
    text = (tmp_path / "out" / "sim-log.txt").read_text(encoding="utf-8")
    assert "胜方：1" in text and "单位1" in text


def test_run_rejects_bad_input_without_traceback(tmp_path, capsys):
    bad = make_input([make_unit(0, 1, 0)])
    code = app.main(["run", "--input", write(tmp_path / "in.json", bad), "--plugins", str(tmp_path / "plugins"),
                     "--out", str(tmp_path / "out")])
    assert code == 1 and "阵营 1 没有单位" in capsys.readouterr().out
    assert not (tmp_path / "out").exists()


def test_compare_writes_report(tmp_path):
    inp = write(tmp_path / "in.json", make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)],
                                                   rules={"restraint": "off"}))
    inspection = {"status": "found", "capture_complete": True, "battles": [{"actions": [
        {"index": 1, "kind": "skill", "skill_id": 101, "reported_round_number": 1,
         "reported_player_round_number": 1, "source": {"team_id": 0, "fighter_id": 1},
         "targets": [{"team_id": 1, "fighter_id": 2, "critical": False, "block": False,
                      "raw": {"tn": {"att_hps": "-499"}}}]}]}]}
    code = app.main(["compare", "--input", inp, "--inspection", write(tmp_path / "insp.json", inspection),
                     "--plugins", str(tmp_path / "plugins"), "--out", str(tmp_path / "cmp")])
    assert code == 0
    report = json.loads((tmp_path / "cmp" / "sim-compare.json").read_text(encoding="utf-8"))
    assert report["first_difference"]["category"] == "数值偏差"
    text = (tmp_path / "cmp" / "sim-compare.txt").read_text(encoding="utf-8")
    assert "第一处差异" in text and "受检字段" in text and "未比较" in text


def test_from_report_rejects_directory_out_without_network(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(app, "fetch_all", no_network)
    target = tmp_path / "out"
    target.mkdir()
    code = app.main(["from-report", "--inspection", inspection_file(tmp_path), "--out", str(target)])
    assert code == 1 and "JSON 文件路径" in capsys.readouterr().out
    assert list(target.iterdir()) == []                      # 不生成文件


def test_from_report_rejects_trailing_separator_out(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(app, "fetch_all", no_network)
    code = app.main(["from-report", "--inspection", inspection_file(tmp_path),
                     "--out", str(tmp_path / "out") + os.sep])
    assert code == 1 and "JSON 文件路径" in capsys.readouterr().out


def test_from_code_rejects_directory_out_without_network(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(app, "fetch_all", no_network)
    lineup = write(tmp_path / "enemy.json", {"version": 1, "units": []})
    target = tmp_path / "out"
    target.mkdir()
    code = app.main(["from-code", "--code", "AQxxLEGEND", "--enemy", lineup, "--out", str(target)])
    assert code == 1 and "JSON 文件路径" in capsys.readouterr().out
    assert list(target.iterdir()) == []


def test_from_report_writes_json_file(tmp_path, monkeypatch):
    stub_source(monkeypatch)
    out = tmp_path / "sim" / "in.json"
    code = app.main(["from-report", "--inspection", inspection_file(tmp_path), "--out", str(out),
                     "--cache", str(tmp_path / "cache")])
    assert code == 0
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == 1


def test_from_report_save_enemy_creates_parent_directories(tmp_path, monkeypatch):
    stub_source(monkeypatch)
    enemy = tmp_path / "deep" / "dir" / "enemy.json"
    code = app.main(["from-report", "--inspection", inspection_file(tmp_path), "--save-enemy", str(enemy),
                     "--out", str(tmp_path / "in.json"), "--cache", str(tmp_path / "cache")])
    assert code == 0
    assert json.loads(enemy.read_text(encoding="utf-8"))["units"][0]["team"] == 1


from tests.sim.test_replay import battle as replay_battle, good_records, units as replay_units


def replay_files(tmp_path, name):
    inp = write(tmp_path / ("%s-in.json" % name), make_input(replay_units()))
    insp = write(tmp_path / ("%s-insp.json" % name), {"status": "found", "capture_complete": True,
                                                       "battles": [replay_battle(good_records())]})
    return inp, insp


def test_replay_single_and_multiple(tmp_path):
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    a_in, a_insp = replay_files(tmp_path, "a")
    b_in, b_insp = replay_files(tmp_path, "b")
    assert app.main(["replay", "--input", a_in, "--inspection", a_insp, "--plugins", str(plugins),
                     "--out", str(tmp_path / "one")]) == 0
    assert (tmp_path / "one" / "replay.json").exists() and (tmp_path / "one" / "replay.txt").exists()
    assert app.main(["replay", "--input", a_in, "--inspection", a_insp, "--input", b_in, "--inspection", b_insp,
                     "--plugins", str(plugins), "--out", str(tmp_path / "many")]) == 0
    assert (tmp_path / "many" / "1-synthetic" / "replay.json").exists()
    assert (tmp_path / "many" / "2-synthetic" / "replay.txt").exists()
    summary = json.loads((tmp_path / "many" / "replay-summary.json").read_text(encoding="utf-8"))
    assert len(summary["battles"]) == 2


def test_replay_rejects_unpaired_arguments(tmp_path):
    a_in, a_insp = replay_files(tmp_path, "a")
    assert app.main(["replay", "--input", a_in, "--input", a_in, "--inspection", a_insp,
                     "--out", str(tmp_path / "x")]) == 1
    assert not (tmp_path / "x").exists()


@pytest.mark.parametrize("battle_numbers, expected_ids", [
    ([], ["synthetic-1", "synthetic-1"]),
    ([1], ["synthetic-1", "synthetic-1"]),
    ([2], ["synthetic-2", "synthetic-2"]),
    ([1, 2], ["synthetic-1", "synthetic-2"]),
])
def test_replay_pairs_battle_numbers_with_inspections(tmp_path, battle_numbers, expected_ids):
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    inputs = [write(tmp_path / ("in%d.json" % n), make_input(replay_units())) for n in (1, 2)]
    battles = [dict(replay_battle(good_records()), battle_id="synthetic-%d" % n) for n in (1, 2)]
    insp = write(tmp_path / "insp.json", {"status": "found", "capture_complete": True, "battles": battles})
    out = tmp_path / "replayed"
    args = ["replay", "--plugins", str(plugins), "--out", str(out)]
    for inp in inputs:
        args.extend(["--input", inp, "--inspection", insp])
    for number in battle_numbers:
        args.extend(["--battle", str(number)])

    assert app.main(args) == 0
    for n, battle_id in enumerate(expected_ids, 1):
        result = json.loads((out / ("%d-%s" % (n, battle_id)) / "replay.json").read_text(encoding="utf-8"))
        assert result["battle_id"] == battle_id
        assert result["input"] == inputs[n - 1]


def test_replay_rejects_unpaired_battle_numbers(tmp_path, capsys):
    inp, insp = replay_files(tmp_path, "a")
    out = tmp_path / "replayed"
    args = ["replay", "--battle", "1", "--battle", "2", "--out", str(out)]
    for _ in range(3):
        args.extend(["--input", inp, "--inspection", insp])

    assert app.main(args) == 1
    assert "--battle 必须给 1 个或与 --inspection 个数相同（现在 2 个对 3 个）" in capsys.readouterr().out
    assert not out.exists()


def test_coverage_command(tmp_path):
    import json
    for n in (1, 2):
        inp = {"version": 1, "units": [], "sources": {"unmodeled": {"1:%d" % n: {
            "race_id": 7433, "name": "雷", "clauses": ["超杀：出手后，获得50点气势"], "entries": ["战意"]}}}}
        (tmp_path / ("in%d.json" % n)).write_text(json.dumps(inp, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "cov"
    assert app.main(["coverage", "--input", str(tmp_path / "in1.json"), "--input", str(tmp_path / "in2.json"),
                 "--out", str(out)]) == 0
    data = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    assert data == {"7433": {"name": "雷", "units": 2, "clauses": ["超杀：出手后，获得50点气势"], "entries": ["战意"]}}
    assert "雷" in (out / "coverage.txt").read_text(encoding="utf-8")


def test_coverage_lists_handler_audit_and_dedupes(tmp_path):
    import json
    covered = ["拥有1次[潮汐之力]，每次通灵后获得1次[潮汐之力]"]
    unaudited = ["[连携]：在己阵精灵出手后，立刻出手1次"]
    for n in (1, 2):
        inp = {"version": 1, "units": [], "sources": {"unmodeled": {"1:%d" % n: {
            "race_id": 6248, "name": "[神运]怒海倾宙·兰德斯", "clauses": [], "entries": [],
            "handler_race_id": 6248,
            "handler_covered": covered,
            "handler_unaudited": unaudited,
        }}}}
        (tmp_path / ("audit%d.json" % n)).write_text(json.dumps(inp, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "audit-cov"
    assert app.main(["coverage", "--input", str(tmp_path / "audit1.json"),
                     "--input", str(tmp_path / "audit2.json"), "--out", str(out)]) == 0
    data = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    assert data["handler_unaudited"] == [{
        "race_id": 6248, "name": "[神运]怒海倾宙·兰德斯", "handler_race_id": 6248,
        "units": 2, "covered": covered, "clauses": unaudited,
    }]
    text = (out / "coverage.txt").read_text(encoding="utf-8")
    assert "处理器覆盖审计（只列出，不计入未建模 raceId）" in text
    assert "已覆盖 1 句，未审计 1 句" in text
    assert text.count("已覆盖：" + covered[0]) == 1
    assert text.count("未审计：" + unaudited[0]) == 1


def test_coverage_lingchu_writes_status_files(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(app, "fetch_all", no_network)
    cache = tmp_path / "synthetic-cache"
    calls = []

    def coverage_sources(path):
        # 第 4 批 G5-2 之后：官方资源只读一次，图鉴归一/龙尊栏/通灵形态都从这同一个入口取
        calls.append(path)
        return {"group_of": {6986: 6984}, "almighty": None, "sources": None}

    monkeypatch.setattr(app, "_coverage_sources", coverage_sources)
    monkeypatch.setattr(app, "load_handlers", lambda: {6986: object()})
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    lingchu = write(tmp_path / "lingchu.json", {"spirits": [
        {"race_id": 6984, "name": "合成雷", "quality": "SS", "skills": [
            {"category": "普通技", "desc": "攻击1位精灵，造成333%攻击伤害"},
            {"category": "神运技", "desc": "前3个大回合开始时，获得效果"}]}]})
    out = tmp_path / "status"
    assert app.main(["coverage", "--lingchu", lingchu, "--plugins", str(plugins),
                     "--cache", str(cache), "--out", str(out)]) == 0
    assert calls == [str(cache)]
    report = json.loads((out / "lingchu-status.json").read_text(encoding="utf-8"))
    assert report["states"] == {"已覆盖": 1, "部分": 0, "未建模": 0}
    assert report["spirits"][0]["handler_race_id"] == 6986
    assert "race6984 合成雷 [已覆盖]（处理器 race6986）" in (out / "lingchu-status.txt").read_text(encoding="utf-8")
    assert "总数：1；已覆盖：1；部分：0；未建模：0" in capsys.readouterr().out


def test_coverage_requires_exactly_one_source(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(app, "fetch_all", no_network)
    for source in ([], ["--input", "不存在.json", "--lingchu", "不存在.json"]):
        out = tmp_path / "out"
        assert app.main(["coverage"] + source + ["--out", str(out)]) == 1
        assert "--input、--lingchu 与 --progression 必须三选一" in capsys.readouterr().out
        assert not out.exists()


def test_coverage_progression_writes_catalog(tmp_path, monkeypatch, capsys):
    import types

    items = [
        {"source": "星神", "id": 77, "name": "弑戮无赦", "category": "战斗效果", "plugin": "星神:弑戮无赦",
         "shared": None, "reason": "", "effect": "增加攻击伤害:12%-30%", "props": {}},
        {"source": "元魂", "id": 616, "name": "神盾·锤炼技巧", "category": "面板", "plugin": None,
         "shared": None, "reason": "面板属性", "effect": "暴击率+21%", "props": {"暴击率": 0.21}}]
    monkeypatch.setattr(app, "load_dir", lambda path: {})
    monkeypatch.setattr(app, "fetch_all", lambda downloader, keys: types.SimpleNamespace(files={}))
    monkeypatch.setattr(app, "load_sources", lambda files, provenance=None: {"cfg": "合成配置"})
    monkeypatch.setattr(app, "catalog", lambda cfg, plugins: items)
    monkeypatch.setattr(app, "progression_summary",
                        lambda xs: {"counts": {}, "modeled": {}, "unmodeled": {}, "total": len(xs)})
    monkeypatch.setattr(app, "progression_summary_text",
                        lambda xs: "养成条目清单：2 条（面板已计入面板，不做插件）\n")
    out = tmp_path / "prog"
    assert app.main(["coverage", "--progression", "--cache", str(tmp_path / "cache"),
                     "--plugins", str(tmp_path / "plugins"), "--out", str(out)]) == 0
    report = json.loads((out / "progression-status.json").read_text(encoding="utf-8"))
    assert report["total"] == 2 and report["items"][0]["name"] == "弑戮无赦"
    text = (out / "progression-status.txt").read_text(encoding="utf-8")
    assert "养成条目清单：2 条" in text
    assert "养成条目清单：2 条" in capsys.readouterr().out


def test_coverage_rejects_two_sources_without_network(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(app, "fetch_all", no_network)
    out = tmp_path / "out"
    assert app.main(["coverage", "--progression", "--lingchu", "不存在.json", "--out", str(out)]) == 1
    assert "--input、--lingchu 与 --progression 必须三选一" in capsys.readouterr().out
    assert not out.exists()


def test_group_of_filters_empty_groups_and_converts_ids(monkeypatch):
    import types
    downloader = object()
    monkeypatch.setattr(app, "Downloader", lambda cache: downloader)

    def fetch(d, keys):
        assert d is downloader and keys == app.KEYS
        return types.SimpleNamespace(files={"合成": "资源".encode("utf-8")})

    def sources(files):
        assert files == {"合成": "资源".encode("utf-8")}
        return {"dictionary": {"6986": {"groupRaceId": "6984"}, "7433": {"groupRaceId": 6984},
                               "1": {"groupRaceId": 0}, "2": {"groupRaceId": ""},
                               "3": {}, "4": {"groupRaceId": None}, "5": {"groupRaceId": "0"}}}

    monkeypatch.setattr(app, "fetch_all", fetch)
    monkeypatch.setattr(app, "load_sources", sources)
    assert app._group_of("合成缓存路径") == {6986: 6984, 7433: 6984}


def test_run_records_writes_two_files(tmp_path):
    u0 = make_unit(0, 1, 0, hp=1000, pa=100, speed=200)
    u1 = make_unit(1, 2, 0, hp=1000, pa=100, speed=100)
    inp_path = write(tmp_path / "in.json", make_input([u0, u1], max_rounds=1))
    out_dir = tmp_path / "out"
    assert app.main(["run", "--input", inp_path, "--records", "--out", str(out_dir)]) == 0
    rec_json = json.loads((out_dir / "records.json").read_text(encoding="utf-8"))
    rec_txt = (out_dir / "records.txt").read_text(encoding="utf-8")
    assert isinstance(rec_json.get("records"), list) and len(rec_json["records"]) > 0
    assert "kind" in rec_json["records"][0]
    assert len(rec_txt) > 0


def test_run_without_records_writes_only_two_files(tmp_path):
    u0 = make_unit(0, 1, 0, hp=1000, pa=100, speed=200)
    u1 = make_unit(1, 2, 0, hp=1000, pa=100, speed=100)
    inp_path = write(tmp_path / "in.json", make_input([u0, u1], max_rounds=1))
    out_dir = tmp_path / "out"
    assert app.main(["run", "--input", inp_path, "--out", str(out_dir)]) == 0
    assert (out_dir / "sim-result.json").exists()
    assert (out_dir / "sim-log.txt").exists()
    assert not (out_dir / "records.json").exists()
    assert not (out_dir / "records.txt").exists()


def test_log_text_ignores_new_event_types():
    u0 = make_unit(0, 1, 0)
    u1 = make_unit(1, 2, 0)
    inp = make_input([u0, u1])
    res_clean = {
        "winner": 0, "reason": "全灭", "rounds": 1, "unsupported": [], "warnings": [],
        "log": [
            {"seq": 1, "round": 1, "turn": 1, "type": "出手", "actor": "0:1", "skill_id": 101, "kind": "普攻", "vigour": 0},
            {"seq": 2, "round": 1, "turn": 1, "type": "伤害", "actor": "0:1", "target": "1:2", "value": 100, "critical": False, "block": False, "hp_after": 900, "notes": []},
        ]
    }
    res_with_new = {
        "winner": 0, "reason": "全灭", "rounds": 1, "unsupported": [], "warnings": [],
        "log": [
            {"seq": 0, "round": 1, "turn": 1, "type": "完整回合开始", "team": 0, "team_turn": 1},
            {"seq": 1, "round": 1, "turn": 1, "type": "出手", "actor": "0:1", "skill_id": 101, "kind": "普攻", "vigour": 0},
            {"seq": 2, "round": 1, "turn": 1, "type": "伤害", "actor": "0:1", "target": "1:2", "value": 100, "critical": False, "block": False, "hp_after": 900, "notes": []},
            {"seq": 3, "round": 1, "turn": 1, "type": "出手结束", "actor": "0:1", "skill_id": 101},
            {"seq": 4, "round": 1, "turn": 1, "type": "完整回合结束", "team": 0, "team_turn": 1},
        ]
    }
    txt_clean = app.log_text(res_clean, inp)
    txt_new = app.log_text(res_with_new, inp)
    assert len(txt_clean.splitlines()) == len(txt_new.splitlines())
    assert txt_clean == txt_new

