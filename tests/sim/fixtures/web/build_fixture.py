"""生成查看器前端联调用的合成样例：python tests/sim/fixtures/web/build_fixture.py

用真实 replay() 跑合成战斗，保证 replay.json 的结构与引擎一致；引擎改动后可重新生成。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", ".."))

from aoqi_sim.plugins import load_plugin  # noqa: E402
from aoqi_sim.replay import replay  # noqa: E402
from tests.sim.simbuild import make_input, make_unit  # noqa: E402
from tests.sim.test_replay import battle, rec  # noqa: E402

RANDOM_UP = {"测试:随机增伤": load_plugin({"id": "测试:随机增伤", "name": "随机增伤", "status": "待验证",
                                         "triggers": [{"when": "开战", "target": "自身",
                                                       "do": [{"effect": "随机增伤", "min": 0.1, "max": 0.3}]}]})}


def units():
    return [make_unit(0, 1, 0, name="[灵初]甲", plugins=["测试:随机增伤"]), make_unit(0, 3, 4, name="[灵初]丙"),
            make_unit(1, 2, 0, hp=10 ** 6, name="[灵初]乙"), make_unit(1, 4, 7, hp=10 ** 6, name="[灵初]丁")]


def records(shift):
    """4 条记录：伤害与气势各有对得上、对不上的；shift 改变第 4 条的伤害，制造两次回归的差别。"""
    return [rec(1, (0, 1), 101, [((1, 2), 600, 999400)], turn=1, queues={0: [3], 1: [2, 4]}, avg=100),
            rec(2, (1, 2), 102, [((0, 1), 500, 500)], turn=1, queues={0: [3], 1: [4]}, avg=90),
            rec(3, (0, 3), 103, [((1, 4), 500, 999500)], turn=2, queues={0: [], 1: [4]}, avg=100),
            rec(4, (1, 4), 104, [((0, 3), 480 + shift, 520 - shift)], turn=2, queues={0: [], 1: []}, avg=100)]


def dump(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, default=str)


def run_case(out_dir, input_name, shift, legacy=False):
    inp = make_input(units())
    dump(os.path.join(HERE, "inputs", input_name), inp)
    r = replay(inp, battle(records(shift)), RANDOM_UP)
    r["input"] = os.path.relpath(os.path.join(HERE, "inputs", input_name), out_dir).replace(os.sep, "/")
    r["inspection"] = "（合成样例，无战报文件）"
    if legacy:
        for e in r["log"]:
            e.pop("record", None)
    dump(os.path.join(out_dir, "replay.json"), r)
    exact = sum(1 for s in r["damage_samples"] if s.get("predicted") is not None and not s.get("skip")
                and abs(s["actual"] - s["predicted"]) < 0.5)
    fit = sum(1 for s in r["damage_samples"] if s.get("predicted") is not None and not s.get("skip")
              and (abs(s["actual"] - s["predicted"]) < 0.5
                   or (s.get("range") and s["range"][0] <= s["actual"] <= s["range"][1])))
    total = sum(1 for s in r["damage_samples"] if s.get("predicted") is not None and not s.get("skip"))
    return [exact, total, fit]


def main():
    for run, shift in (("demo", 0), ("demo2", 20)):
        out = os.path.join(HERE, "regress", run, "out")
        summary = {name: run_case(os.path.join(out, name), name + ".json", shift if name == "case-b" else 0)
                   for name in ("case-a", "case-b")}
        dump(os.path.join(out, "summary.json"), summary)
    run_case(os.path.join(HERE, "sim", "single"), "single.json", 0)
    run_case(os.path.join(HERE, "old", "legacy"), "legacy.json", 0, legacy=True)
    print("样例已生成：%s" % HERE)


if __name__ == "__main__":
    main()
