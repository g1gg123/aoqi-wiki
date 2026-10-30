# -*- coding: utf-8 -*-
"""批量生成「战报 buffId → 引擎状态名」候选（L3-1 后续）。

    python tools/buff_name_candidates.py --replays <回归输出目录> --catalog <状态表>
        --out <目录> [--root <主仓库目录>] [--min-count 3] [--min-ratio 0.8]

场次遍历、读检查结果与 ``replay.json`` 复用 ``tools/state_compare_all.py`` 的 ``load_case``。
写 ``<out>/candidates.json``（全部条目）与 ``<out>/candidates.md``（按 verdict 分节，
每节按区间数从多到少排）。写文件一律先写 ``.tmp`` 再 ``os.replace``。

退出码：0 成功；1 读写失败；2 输入格式不对。
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
for path in (CODE, HERE):
    if path not in sys.path:
        sys.path.insert(0, path)

from aoqi_sim.report_buff_names import candidates, render_markdown  # noqa: E402
from state_compare_all import (CASES, InputError, _read_json,  # noqa: E402
                               _write_json, _write_text, load_case)


def _run(args):
    replays = os.path.abspath(args.replays)
    root = os.path.abspath(args.root or ".")
    if not os.path.isdir(replays):
        raise InputError("--replays 目录不存在：%s" % replays)
    catalog = _read_json(args.catalog)
    if not isinstance(catalog, dict):
        raise InputError("状态名称表应为对象（buffId → 名称）")
    pairs = []
    skipped = []
    for case in CASES:
        name = case[0]
        loaded, reason = load_case(case, replays, root, catalog)
        if reason is not None:
            skipped.append({"case": name, "reason": reason})
            continue
        pairs.append((loaded[0], loaded[1], name))
    entries = candidates(pairs, catalog, min_count=args.min_count,
                         min_ratio=args.min_ratio)
    result = {"cases": len(pairs), "skipped": skipped,
              "min_count": args.min_count, "min_ratio": args.min_ratio,
              "entries": entries}
    _write_json(os.path.join(args.out, "candidates.json"), result)
    _write_text(os.path.join(args.out, "candidates.md"), render_markdown(result))
    counts = {}
    for entry in entries:
        verdict = entry.get("verdict")
        counts[verdict] = counts.get(verdict, 0) + 1
    print("候选 %d 场（跳过 %d 场）：%s → %s" % (
        len(pairs), len(skipped),
        "、".join("%s %d" % (verdict, counts.get(verdict, 0))
                 for verdict in ("建议入表", "待人工", "已一致", "无对应", "仅引擎")),
        os.path.join(args.out, "candidates.md")))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="buff_name_candidates.py",
        description="批量生成战报 buffId → 引擎状态名的候选")
    parser.add_argument("--replays", required=True,
                        help="回归输出目录（每场一个子目录，含 replay.json）")
    parser.add_argument("--catalog", required=True,
                        help="官方状态表（buffer_catalog.json）")
    parser.add_argument("--out", required=True, help="输出目录（写 candidates.json / candidates.md）")
    parser.add_argument("--root", default=".", help="主仓库目录，用来拼检查结果路径（默认当前目录）")
    parser.add_argument("--min-count", type=int, default=3,
                        help="建议入表要求的最小精确命中区间数（默认 3）")
    parser.add_argument("--min-ratio", type=float, default=0.8,
                        help="建议入表要求的最小共现比例（默认 0.8）")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except InputError as error:
        print("输入格式不对：%s" % error, file=sys.stderr)
        return 2
    except ValueError as error:              # JSON 读不了、编码不对都算输入格式不对
        print("输入格式不对：%s" % error, file=sys.stderr)
        return 2
    except (OSError, IOError) as error:
        print("读写失败：%s" % error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
