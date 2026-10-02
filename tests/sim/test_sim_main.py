import json
import os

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
    monkeypatch.setattr(app, "load_sources", lambda files: {"skills": {}, "cfg": None})
    monkeypatch.setattr(app, "from_report",
                        lambda *a, **k: (make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), []))


def inspection_file(tmp_path):
    return write(tmp_path / "insp.json", {"status": "found", "capture_complete": True, "battles": [{}]})


def test_run_writes_result_and_log(tmp_path):
    inp = write(tmp_path / "in.json", make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]))
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    code = app.main(["run", "--input", inp, "--plugins", str(plugins), "--out", str(tmp_path / "out")])
    assert code == 0
    result = json.loads((tmp_path / "out" / "sim-result.json").read_text(encoding="utf-8"))
    assert result["winner"] == 0
    text = (tmp_path / "out" / "sim-log.txt").read_text(encoding="utf-8")
    assert "胜方：0" in text and "单位1" in text


def test_run_rejects_bad_input_without_traceback(tmp_path, capsys):
    bad = make_input([make_unit(0, 1, 0)])
    code = app.main(["run", "--input", write(tmp_path / "in.json", bad), "--plugins", str(tmp_path / "plugins"),
                     "--out", str(tmp_path / "out")])
    assert code == 1 and "阵营 1 没有单位" in capsys.readouterr().out
    assert not (tmp_path / "out").exists()


def test_compare_writes_report(tmp_path):
    inp = write(tmp_path / "in.json", make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]))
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
