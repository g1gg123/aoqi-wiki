# -*- coding: utf-8 -*-
"""生成不扰动比对基线：python tests/sim/fixtures/sim-records/build_baseline.py

【执行顺序警告】正常情况下应当在修改 aoqi_sim/engine.py 之前运行一次本脚本。
改完引擎再重新生成会把新事件写进基线，不扰动测试就失去意义。
脚本检测到日志里含新事件类型时直接报错退出。

2026-11-03 例外（受击回气）：引擎新增「受击 +50」的气势事件，并因此改变了这些场景里
的出手类别（挨打的一方到 100 就放超杀），旧基线已经不可能再对上；这一次按 `project()`
的投影重新生成基线（投影会去掉批次新增的字段与事件类型，对新日志是幂等的），
让这份基线回到「当前预期日志」的角色，继续拦住后续的日志扰动。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, REPO_ROOT)

from aoqi_sim.engine import Engine  # noqa: E402
from tests.sim.test_engine_records import (  # noqa: E402
    NEW_FIELDS,
    project,
    scenarios,
)

BASELINE_PATH = os.path.join(HERE, "log-baseline.json")


def main():
    scenario_map = scenarios()
    out = {}
    for name, (inp, plugins) in scenario_map.items():
        res = Engine(inp, plugins).run()
        out[name] = project(res["log"])

    # 检测是否已被新字段污染（投影后应当一个都不剩）
    for name, events in out.items():
        for e in events:
            if any(f in e for f in NEW_FIELDS):
                raise SystemExit("基线里出现新字段，说明 project() 没覆盖到，请先更新投影规则")

    os.makedirs(os.path.dirname(BASELINE_PATH), exist_ok=True)
    with open(BASELINE_PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print("基线文件已生成：%s" % BASELINE_PATH)


if __name__ == "__main__":
    main()
