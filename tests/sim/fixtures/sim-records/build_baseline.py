# -*- coding: utf-8 -*-
"""生成不扰动比对基线：python tests/sim/fixtures/sim-records/build_baseline.py

【执行顺序警告】必须在修改 aoqi_sim/engine.py 之前运行一次本脚本。
改完引擎再重新生成会把新事件写进基线，不扰动测试就失去意义。
脚本检测到日志里含新事件类型时直接报错退出。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, REPO_ROOT)

from aoqi_sim.engine import Engine  # noqa: E402
from tests.sim.test_engine_records import (  # noqa: E402
    NEW_EVENT_TYPES,
    NEW_FIELDS,
    scenarios,
)

BASELINE_PATH = os.path.join(HERE, "log-baseline.json")


def main():
    scenario_map = scenarios()
    out = {}
    for name, (inp, plugins) in scenario_map.items():
        res = Engine(inp, plugins).run()
        out[name] = res["log"]

    # 检测是否已被新事件类型或新字段污染
    for name, events in out.items():
        for e in events:
            if e.get("type") in NEW_EVENT_TYPES or any(f in e for f in NEW_FIELDS):
                raise SystemExit("基线里出现新事件类型或新字段，说明引擎已改动，请用改动前的代码重新生成")

    os.makedirs(os.path.dirname(BASELINE_PATH), exist_ok=True)
    with open(BASELINE_PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print("基线文件已生成：%s" % BASELINE_PATH)


if __name__ == "__main__":
    main()
