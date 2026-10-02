import json

import battle_sim_main as app
from tests.sim.simbuild import make_input, make_unit


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(path)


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
    assert "第一处差异" in (tmp_path / "cmp" / "sim-compare.txt").read_text(encoding="utf-8")
