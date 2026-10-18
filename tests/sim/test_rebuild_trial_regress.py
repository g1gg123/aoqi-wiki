# -*- coding: utf-8 -*-
"""tools/rebuild_trial_regress.py 与两个旧工具的 --skip-missing（2026-10-18 试用回归重建规格）。

全部用 tmp_path 下的合成数据与注入的假执行器（FakeRunner），不读 output/精灵试用/、capture/、cache/。
唯一起子进程的两处是 --skip-missing 的端到端用例：代码目录也是 tmp_path 里的假 battle_sim_main.py。
"""
import importlib
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FAKE_SIM = '''# -*- coding: utf-8 -*-
"""假 battle_sim_main.py：replay 写一份 damage-samples.jsonl，from-report 写一份空输入。"""
import json
import os
import sys

argv = sys.argv[1:]
out = argv[argv.index("--out") + 1]
if argv[0] == "replay":
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "damage-samples.jsonl"), "w", encoding="utf-8") as stream:
        stream.write(json.dumps({"target": "0:3282", "actual": 100, "predicted": 100.0}) + "\\n")
else:
    directory = os.path.dirname(out)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(out, "w", encoding="utf-8") as stream:
        json.dump({"units": [], "sources": {}}, stream)
'''


def _tool(name):
    """按 tools/ 目录导入工具模块（与 test_regen_trial_inputs.py 同一做法）。"""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.pop(0)


def entry(**kwargs):
    """一份合成清单项，字段与 tools/trial_rebuild_sources.SOURCES 相同。"""
    data = {"name": "case-1", "group": "基线", "source": "src/battle.json", "battle": 1,
            "inspection": "out/insp/battle-inspection.json", "input": "out/sim/in-1.json",
            "affix": 0, "code": None, "panels": [], "note": "合成"}
    data.update(kwargs)
    return data


def touch(root, relpath, text="{}"):
    path = root / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class FakeRunner:
    """假执行器：按命令写文件并记录调用；两段命令的退出码分别可设。

    partial 不为 None 时，from-report 会先写下半成品再按退出码返回（模拟「生成失败留下半成品」）。
    """

    def __init__(self, report_rc=0, input_rc=0, partial=None, stderr="偶发进程异常"):
        self.report_rc = report_rc
        self.input_rc = input_rc
        self.partial = partial
        self.stderr = stderr
        self.calls = []

    def __call__(self, cmd):
        self.calls.append(list(cmd))
        if str(cmd[1]).endswith("battle_report_main.py"):
            if self.report_rc == 0:
                directory = cmd[cmd.index("--out") + 1]
                os.makedirs(directory, exist_ok=True)
                with open(os.path.join(directory, "battle-inspection.json"), "w", encoding="utf-8") as stream:
                    stream.write("{}")
            return self.report_rc, "", self.stderr if self.report_rc else ""
        out = cmd[cmd.index("--out") + 1]
        directory = os.path.dirname(out)
        if directory:
            os.makedirs(directory, exist_ok=True)
        if self.partial is not None:
            with open(out, "w", encoding="utf-8") as stream:
                stream.write(self.partial)
        elif self.input_rc == 0:
            with open(out, "w", encoding="utf-8") as stream:
                stream.write('{"units": [], "sources": {}}')
        return self.input_rc, "", self.stderr if self.input_rc else ""


def rebuild(tool, entries, tmp_path, runner, **kwargs):
    return tool.rebuild(entries, str(tmp_path / "code"), str(tmp_path), runner, **kwargs)


# --------------------------------------------------------------- 不生成任何东西的三种情况

def test_源为None_数据齐全记原样保留(tmp_path):
    tool = _tool("rebuild_trial_regress")
    item = entry(source=None)
    touch(tmp_path, item["inspection"])
    touch(tmp_path, item["input"])
    runner = FakeRunner()

    results = rebuild(tool, [item], tmp_path, runner)

    assert [r["status"] for r in results] == ["原样保留"]
    assert runner.calls == [], "「原样保留」不该执行任何命令"
    assert results[0]["commands"] == []


def test_源为None_缺数据记缺少数据(tmp_path):
    tool = _tool("rebuild_trial_regress")
    only_inspection = entry(source=None)
    touch(tmp_path, only_inspection["inspection"])
    only_input = entry(name="case-2", source=None, inspection="out/insp/2.json",
                       input="out/sim/in-2.json")
    touch(tmp_path, only_input["input"])
    nothing = entry(name="case-3", source=None, inspection="out/insp/3.json",
                    input="out/sim/in-3.json")
    runner = FakeRunner()

    results = rebuild(tool, [only_inspection, only_input, nothing], tmp_path, runner)

    assert [r["status"] for r in results] == ["缺少数据", "缺少数据", "缺少数据"]
    assert runner.calls == [], "「缺少数据」不该执行任何命令"


def test_源缺失记源缺失(tmp_path):
    tool = _tool("rebuild_trial_regress")
    runner = FakeRunner()

    results = rebuild(tool, [entry()], tmp_path, runner)

    assert [r["status"] for r in results] == ["源缺失"]
    assert runner.calls == [], "「源缺失」不该执行任何命令"


# ------------------------------------------------------------------------- 正常生成

def test_正常生成_两段命令与参数(tmp_path, monkeypatch):
    tool = _tool("rebuild_trial_regress")
    whiteboard = {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                  "生命": 1000005576}
    # 面板表与覆盖表都按调用时查表，测试里直接替换工具持有的那个模块
    monkeypatch.setattr(tool.trial_regress_cases, "WHITEBOARD_PANELS", {"case-1": whiteboard})
    monkeypatch.setattr(tool.regen_trial_inputs, "TRIAL_PLUGIN_OVERRIDES",
                        {"case-1": ["0:3285=-星神:诛敌不息"]})
    item = entry(panels=["1:10001=强化之力=440"], code="AQ测试LEGEND")
    touch(tmp_path, item["source"])
    runner = FakeRunner()

    results = rebuild(tool, [item], tmp_path, runner)
    record = results[0]

    assert record["status"] == "已生成"
    assert record["error"] is None
    assert record["commands"] == runner.calls, "报告里的命令与实际执行的不一致"
    assert len(runner.calls) == 2, "一次成功不该重试：%r" % (runner.calls,)
    report_cmd, input_cmd = runner.calls

    # 1) 先跑 battle_report_main.py --json，--out 给检查结果所在目录
    assert report_cmd[0] == sys.executable
    assert report_cmd[1] == str(tmp_path / "code" / "battle_report_main.py")
    assert report_cmd[2] == "--json"
    assert report_cmd[3] == str(tmp_path / "src" / "battle.json")
    assert report_cmd[report_cmd.index("--out") + 1] == str(tmp_path / "out" / "insp")

    # 2) 再跑 from-report --trial，输入写在清单的 input
    assert input_cmd[1] == str(tmp_path / "code" / "battle_sim_main.py")
    assert input_cmd[2] == "from-report"
    assert input_cmd[input_cmd.index("--inspection") + 1] == str(
        tmp_path / "out" / "insp" / "battle-inspection.json")
    assert input_cmd[input_cmd.index("--battle") + 1] == "1"
    assert "--trial" in input_cmd
    assert input_cmd[input_cmd.index("--out") + 1] == str(tmp_path / "out" / "sim" / "in-1.json")

    # 3) 阵型加成、阵型代码、面板、覆盖表插件的次序
    assert input_cmd[input_cmd.index("--affix") + 1] == "0"
    assert input_cmd[input_cmd.index("--code") + 1] == "AQ测试LEGEND"
    assert input_cmd.index("--affix") < input_cmd.index("--unit-panel") < input_cmd.index("--unit-plugin")
    assert [input_cmd[i + 1] for i, x in enumerate(input_cmd) if x == "--unit-plugin"] == \
        ["0:3285=-星神:诛敌不息"]

    # 4) 同一 uid 的 --unit-panel 只出现一次，强化之力与白板四项都在同一条里
    specs = [input_cmd[i + 1] for i, x in enumerate(input_cmd) if x == "--unit-panel"]
    assert len(specs) == 1 and specs[0].startswith("1:10001="), specs
    assert "强化之力=440" in specs[0]
    for field, value in whiteboard.items():
        assert "%s=%s" % (field, value) in specs[0], specs[0]


def test_源是pcapng时用pcap参数(tmp_path):
    tool = _tool("rebuild_trial_regress")
    item = entry(source="src/battle.pcapng")
    touch(tmp_path, item["source"])
    runner = FakeRunner()

    rebuild(tool, [item], tmp_path, runner)

    assert runner.calls[0][2] == "--pcap"
    assert "--json" not in runner.calls[0]


def test_资源参数原样透传(tmp_path):
    tool = _tool("rebuild_trial_regress")
    item = entry()
    touch(tmp_path, item["source"])
    runner = FakeRunner()

    rebuild(tool, [item], tmp_path, runner,
            resource_args=("--offline-cache", "--cache", "D:\\官方缓存"))

    input_cmd = runner.calls[1]
    assert input_cmd[input_cmd.index("--offline-cache"):] == ["--offline-cache", "--cache", "D:\\官方缓存"]
    assert "--offline-cache" not in runner.calls[0], "资源参数只透传给 battle_sim_main.py"


def test_只补生成其中一个记已补齐(tmp_path):
    tool = _tool("rebuild_trial_regress")
    item = entry()
    touch(tmp_path, item["source"])
    touch(tmp_path, item["inspection"])
    runner = FakeRunner()

    results = rebuild(tool, [item], tmp_path, runner)

    assert results[0]["status"] == "已补齐"
    assert len(runner.calls) == 1 and runner.calls[0][1].endswith("battle_sim_main.py")


# ------------------------------------------------------------------- 已存在与 --force

def test_已存在时不重生成(tmp_path):
    tool = _tool("rebuild_trial_regress")
    item = entry()
    touch(tmp_path, item["source"])
    touch(tmp_path, item["inspection"])
    touch(tmp_path, item["input"])
    runner = FakeRunner()

    results = rebuild(tool, [item], tmp_path, runner)

    assert results[0]["status"] == "已存在"
    assert runner.calls == []


def test_force时重新生成(tmp_path):
    tool = _tool("rebuild_trial_regress")
    item = entry()
    touch(tmp_path, item["source"])
    touch(tmp_path, item["inspection"], "旧检查结果")
    touch(tmp_path, item["input"], "旧输入")
    runner = FakeRunner()

    results = rebuild(tool, [item], tmp_path, runner, force=True)

    assert results[0]["status"] == "已生成"
    assert len(runner.calls) == 2, "带 --force 时两段都要重跑"
    assert json.loads((tmp_path / item["input"]).read_text(encoding="utf-8")) == {
        "units": [], "sources": {}}


# ---------------------------------------------------------------------------- 失败

def test_检查结果失败时不再生成输入并带stderr(tmp_path):
    tool = _tool("rebuild_trial_regress")
    item = entry()
    touch(tmp_path, item["source"])
    runner = FakeRunner(report_rc=1, stderr="读取失败：战报结构错误")

    results = rebuild(tool, [item], tmp_path, runner)
    record = results[0]

    assert record["status"] == "检查结果失败"
    assert record["error"] == "读取失败：战报结构错误"
    assert not (tmp_path / item["inspection"]).exists()
    assert not (tmp_path / item["input"]).exists()
    assert all(str(cmd[1]).endswith("battle_report_main.py") for cmd in runner.calls), \
        "检查结果失败后不该再调 from-report"
    assert len(runner.calls) == 3, "同一命令最多试 3 次"


def test_检查结果失败但已写出文件时删掉本次写的检查结果(tmp_path):
    tool = _tool("rebuild_trial_regress")
    item = entry()
    touch(tmp_path, item["source"])

    def runner(cmd):
        # 模拟 battle_report_main 抓包不完整：先写出检查结果，再返回退出码 2
        directory = cmd[cmd.index("--out") + 1]
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, "battle-inspection.json"), "w", encoding="utf-8") as stream:
            stream.write("{}")
        return 2, "抓包不完整", ""

    results = rebuild(tool, [item], tmp_path, runner)

    assert results[0]["status"] == "检查结果失败"
    assert not (tmp_path / item["inspection"]).exists(), "本次新写的检查结果没删，下次会被当成有效结果"


def test_输入失败时删掉半成品输入(tmp_path):
    tool = _tool("rebuild_trial_regress")
    item = entry()
    touch(tmp_path, item["source"])
    runner = FakeRunner(input_rc=1, partial='{"units": [', stderr="偶发进程异常：写入中断")

    results = rebuild(tool, [item], tmp_path, runner)
    record = results[0]

    assert record["status"] == "输入失败"
    assert record["error"] == "偶发进程异常：写入中断"
    assert not (tmp_path / item["input"]).exists(), "写了一半的输入被留下，会被当成新输入重放"
    assert (tmp_path / item["inspection"]).exists(), "检查结果已经生成，不该删"
    assert len([c for c in runner.calls if c[1].endswith("battle_sim_main.py")]) == 3


def test_错误只记stderr末尾400字(tmp_path):
    tool = _tool("rebuild_trial_regress")
    item = entry()
    touch(tmp_path, item["source"])
    runner = FakeRunner(report_rc=1, stderr="开头" + "x" * 500 + "结尾")

    record = rebuild(tool, [item], tmp_path, runner)[0]

    assert len(record["error"]) == 400
    assert record["error"].endswith("结尾")


# ------------------------------------------------------------------ 过滤、报告与退出码

def test_only与group过滤():
    tool = _tool("rebuild_trial_regress")
    entries = [entry(name="a"), entry(name="b", group="新增"), entry(name="c")]

    assert [e["name"] for e in tool.select_entries(entries)] == ["a", "b", "c"]
    assert [e["name"] for e in tool.select_entries(entries, only="a,c")] == ["a", "c"]
    assert [e["name"] for e in tool.select_entries(entries, group="新增")] == ["b"]
    assert [e["name"] for e in tool.select_entries(entries, only=" b ", group="新增")] == ["b"]
    assert tool.select_entries(entries, only="b", group="基线") == []


def test_报告counts与过滤(tmp_path, monkeypatch):
    tool = _tool("rebuild_trial_regress")
    kept = entry(name="keep", source=None)                     # 数据齐全 → 原样保留
    touch(tmp_path, kept["inspection"])
    touch(tmp_path, kept["input"])
    gone = entry(name="gone")                                  # 源缺失
    other = entry(name="other", group="新增", source=None)      # 缺少数据（被 --group 过滤掉）
    monkeypatch.setattr(tool, "SOURCES", [kept, gone, other])
    monkeypatch.setattr(tool, "default_runner", FakeRunner())

    code = tool.main([str(tmp_path), "--root", str(tmp_path), "--group", "基线"])

    assert code == 0
    report = json.loads((tmp_path / "output" / "regress" / "rebuild-report.json")
                        .read_text(encoding="utf-8"))
    assert report["counts"] == {"原样保留": 1, "源缺失": 1}
    assert [c["name"] for c in report["cases"]] == ["keep", "gone"]
    assert report["generated_at"]
    assert set(report["cases"][0]) == {"name", "group", "status", "commands", "error"}


def test_only过滤与报告路径(tmp_path, monkeypatch):
    tool = _tool("rebuild_trial_regress")
    monkeypatch.setattr(tool, "SOURCES", [entry(name="case-1"), entry(name="case-2")])
    monkeypatch.setattr(tool, "default_runner", FakeRunner())
    report_path = tmp_path / "自定义" / "报告.json"

    code = tool.main([str(tmp_path), "--root", str(tmp_path), "--only", "case-2",
                      "--report", str(report_path)])

    assert code == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert [c["name"] for c in report["cases"]] == ["case-2"]
    assert report["counts"] == {"源缺失": 1}
    assert not (tmp_path / "output").exists(), "指定 --report 时不该再写默认报告"


def test_相对report路径按root解析(tmp_path, monkeypatch):
    tool = _tool("rebuild_trial_regress")
    monkeypatch.setattr(tool, "SOURCES", [entry(name="case-1")])
    monkeypatch.setattr(tool, "default_runner", FakeRunner())

    code = tool.main([str(tmp_path), "--root", str(tmp_path), "--report", "自定义/report.json"])

    assert code == 0
    assert (tmp_path / "自定义" / "report.json").exists()
    assert not os.path.exists("自定义/report.json"), "相对 --report 落到了当前工作目录"


def test_有失败时退出码为1(tmp_path, monkeypatch):
    tool = _tool("rebuild_trial_regress")
    item = entry()
    touch(tmp_path, item["source"])
    monkeypatch.setattr(tool, "SOURCES", [item])
    monkeypatch.setattr(tool, "default_runner", FakeRunner(report_rc=1))

    code = tool.main([str(tmp_path), "--root", str(tmp_path)])

    assert code == 1
    report = json.loads((tmp_path / "output" / "regress" / "rebuild-report.json")
                        .read_text(encoding="utf-8"))
    assert report["counts"] == {"检查结果失败": 1}


# ------------------------------------------------------------------ 清单、用例与白板面板

def test_重建清单字段齐全且名称不重复():
    sources = _tool("trial_rebuild_sources").SOURCES
    names = [e["name"] for e in sources]
    assert len(names) == len(set(names)), "清单里有重名场次"
    for item in sources:
        for field in ("name", "group", "source", "battle", "inspection", "input",
                      "affix", "code", "panels", "note"):
            assert field in item, "%s 缺字段 %s" % (item.get("name"), field)
        assert item["group"] in ("基线", "新增")
        assert isinstance(item["battle"], int) and item["battle"] >= 1


def test_CASES含全部新增项且名称不重复():
    cases = _tool("trial_regress_cases").CASES
    sources = _tool("trial_rebuild_sources").SOURCES
    names = [c[0] for c in cases]
    assert len(names) == len(set(names)), "CASES 里有重名场次"
    added = [e for e in sources if e["group"] == "新增"]
    assert added, "清单里没有「新增」项"
    for item in added:
        assert item["name"] in names, "「新增」场次没进 CASES：%s" % item["name"]
        matched = [c for c in cases if c[0] == item["name"]]
        assert matched == [(item["name"], item["input"], item["inspection"], item["battle"])]


def test_基线可重建场次与CASES一致():
    cases = {c[0]: c for c in _tool("trial_regress_cases").CASES}
    sources = _tool("trial_rebuild_sources").SOURCES
    rebuilt = [e for e in sources if e["group"] == "基线" and e["source"] is not None]
    assert rebuilt, "基线里没有可重建的场次"
    for item in rebuilt:
        assert item["name"] in cases, "基线场次不在 CASES 里：%s" % item["name"]
        assert (cases[item["name"]][1], cases[item["name"]][2]) == (item["input"], item["inspection"]), \
            "%s 的输入/检查结果与 CASES 不一致" % item["name"]


def test_trial_33白板面板按规格():
    panels = _tool("trial_regress_cases").WHITEBOARD_PANELS
    assert panels["trial-33-miracle"] == {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000,
                                          "超魔防": 100000, "生命": 1000005576}


# --------------------------------------------------------------- --skip-missing 端到端

def fake_code(root):
    """tmp_path 下的假代码目录：只有 battle_sim_main.py（replay 与 from-report 两条路径）。"""
    code = root / "code"
    code.mkdir(exist_ok=True)
    (code / "battle_sim_main.py").write_text(FAKE_SIM, encoding="utf-8")
    return code


def write_cases(root, items):
    path = root / "cases.json"
    path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return path


def run_script(script, code, out, cases, *extra):
    return subprocess.run([sys.executable, os.path.join(ROOT, "tools", script), str(code), str(out),
                           "--cases", str(cases)] + list(extra),
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=dict(os.environ, PYTHONIOENCODING="utf-8"))


def test_trial_regress_跳过缺数据(tmp_path):
    code = fake_code(tmp_path)
    good_input = tmp_path / "in-ok.json"
    good_input.write_text("{}", encoding="utf-8")
    good_inspection = tmp_path / "insp-ok.json"
    good_inspection.write_text("{}", encoding="utf-8")
    cases = write_cases(tmp_path, [
        {"name": "case-ok", "input": str(good_input), "inspection": str(good_inspection), "battle": 1},
        {"name": "case-missing", "input": str(tmp_path / "in-gone.json"),
         "inspection": str(tmp_path / "insp-gone.json"), "battle": 1},
    ])

    out = tmp_path / "regress"
    done = run_script("trial_regress.py", code, out, cases, "--skip-missing")

    assert done.returncode == 0, done.stderr
    assert "跳过（缺少数据） case-missing" in done.stdout, done.stdout
    assert "跳过 1 场" in done.stdout, done.stdout
    assert "失败" not in done.stdout, done.stdout
    assert json.loads((out / "summary.json").read_text(encoding="utf-8")) == {"case-ok": [1, 1, 1]}


def test_trial_regress_不带参数时照旧(tmp_path):
    code = fake_code(tmp_path)
    missing = tmp_path / "in-gone.json"
    cases = write_cases(tmp_path, [
        {"name": "case-missing", "input": str(missing), "inspection": str(missing), "battle": 1},
    ])

    out = tmp_path / "regress"
    done = run_script("trial_regress.py", code, out, cases)

    assert done.returncode == 0, done.stderr
    assert "跳过" not in done.stdout, done.stdout


def test_regen_跳过缺数据(tmp_path):
    code = fake_code(tmp_path)
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"units": [], "sources": {}}), encoding="utf-8")
    inspection = tmp_path / "insp.json"
    inspection.write_text("{}", encoding="utf-8")
    cases = write_cases(tmp_path, [
        {"name": "case-ok", "input": str(old), "inspection": str(inspection), "battle": 1},
        {"name": "case-missing", "input": str(tmp_path / "old-gone.json"),
         "inspection": str(tmp_path / "insp-gone.json"), "battle": 1},
    ])

    out = tmp_path / "rebuilt"
    done = run_script("regen_trial_inputs.py", code, out, cases, "--skip-missing")

    assert done.returncode == 0, done.stderr
    assert "跳过（缺少数据） case-missing" in done.stdout, done.stdout
    report = json.loads((out / "regen-report.json").read_text(encoding="utf-8"))
    assert report["case-missing"] == {"skipped": "缺少数据"}
    assert "case-ok" in report and "override_args" in report["case-ok"]
    assert not (out / "case-missing.json").exists()
