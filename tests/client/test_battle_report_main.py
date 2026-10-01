"""验证战报入口与采集入口的错误处理和离线输出。"""
import json

from tests.client.test_battle_report import report
from tests.client.netbuild import POLICY, frame, ip_tcp, ether, pcapng


def test_json_input_writes_readable_report_and_retains_unknown_fields(tmp_path):
    import battle_report_main
    raw = report()
    raw["future_field"] = {"keep": 42}
    source = tmp_path / "input.json"
    source.write_text(json.dumps({"br": raw}), encoding="utf-8")
    target = tmp_path / "out"
    assert battle_report_main.main(["--json", str(source), "--out", str(target)]) == 0
    result = json.loads((target / "battle-inspection.json").read_text(encoding="utf-8"))
    assert result["battles"][0]["raw"]["future_field"] == {"keep": 42}
    log = (target / "battle-log.txt").read_text(encoding="utf-8")
    assert "800" in log and "207510" in log
    assert "尚未" in log


def test_unknown_protocol_is_diagnostic_nonzero(tmp_path):
    import battle_report_main
    raw = report()
    raw["ver"] = 200
    source = tmp_path / "input.json"
    source.write_text(json.dumps(raw), encoding="utf-8")
    assert battle_report_main.main(["--json", str(source), "--out", str(tmp_path / "out")]) == 2


def test_missing_input_reports_error_without_traceback(tmp_path, capsys):
    import battle_report_main
    assert battle_report_main.main(["--pcap", str(tmp_path / "missing")]) == 1
    assert "读取失败" in capsys.readouterr().out


def test_pcap_without_battle_exports_diagnostics(tmp_path):
    import battle_report_main
    data = POLICY + frame({"_cmd": "2_1_10", "pl": []})
    packet = ether(ip_tcp("10.0.0.1", "10.0.0.2", 8000, 1234, 1, data))
    source = tmp_path / "input.pcapng"
    source.write_bytes(pcapng([packet]))
    out = tmp_path / "out"
    assert battle_report_main.main(["--pcap", str(source), "--out", str(out)]) == 3
    result = json.loads((out / "battle-inspection.json").read_text(encoding="utf-8"))
    assert result["commands"] == {"2_1_10": 1}


def test_invalid_json_does_not_overwrite_previous_output(tmp_path):
    import battle_report_main
    source = tmp_path / "bad.json"
    source.write_text("{broken", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    previous = out / "battle-inspection.json"
    previous.write_text("previous", encoding="utf-8")
    assert battle_report_main.main(["--json", str(source), "--out", str(out)]) == 1
    assert previous.read_text(encoding="utf-8") == "previous"


def test_capture_requires_administrator_and_never_starts_on_failure(capsys):
    import capture_battle_main
    def unexpected(*args, **kwargs):
        raise AssertionError("不应开始采集")
    assert capture_battle_main.run("capture", 8000, admin=lambda: False,
                                   capture=unexpected) == 1
    assert "管理员" in capsys.readouterr().out


def test_capture_wait_prompt_and_directory_are_explicit():
    import capture_battle_main
    calls = []
    def capture(directory, **kwargs):
        calls.append((directory, kwargs["port"]))
        kwargs["wait"]()
        return "sample.pcapng"
    prompts = []
    assert capture_battle_main.run("chosen", 8123, admin=lambda: True,
                                   capture=capture, read=prompts.append) == 0
    assert calls == [("chosen", 8123)]
    assert "战斗结束" in prompts[0]


def test_capture_error_has_readable_message(capsys):
    import capture_battle_main
    from aoqi_client.capture import CaptureError
    def capture(*args, **kwargs):
        raise CaptureError("驱动拒绝访问")
    assert capture_battle_main.run("capture", 8000, admin=lambda: True,
                                   capture=capture) == 1
    assert "驱动拒绝访问" in capsys.readouterr().out


def test_binary_fields_remain_available_for_further_analysis(tmp_path):
    from aoqi_client.battle_report import inspect_messages
    from aoqi_client.battle_report_export import write_inspection
    raw = report()
    raw["binary"] = b"\x00\xff"
    write_inspection(str(tmp_path), inspect_messages([raw]))
    result = json.loads((tmp_path / "battle-inspection.json").read_text(encoding="utf-8"))
    assert result["battles"][0]["raw"]["binary"] == {"_encoding": "base64", "data": "AP8="}


def test_binary_change_values_can_be_written_to_both_artifacts(tmp_path):
    from aoqi_client.battle_report import inspect_messages
    from aoqi_client.battle_report_export import write_inspection
    raw = report()
    raw["fr"][0]["rl"][0]["cn"] = {"rl": [{"t": 2, "binary": b"\x00"}]}
    write_inspection(str(tmp_path), inspect_messages([raw]))
    assert '"data": "AA=="' in (tmp_path / "battle-log.txt").read_text(encoding="utf-8")
    assert (tmp_path / "battle-inspection.json").exists()
