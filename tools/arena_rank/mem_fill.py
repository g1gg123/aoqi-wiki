# -*- coding: utf-8 -*-
"""自动补漏驱动：反复「合并 → 找出缺的名次 → 只点缺的名次」，直到覆盖完整或达到次数上限。

用法（在 worktree 根目录；游戏先在大厅）：
    python tools/arena_rank/mem_fill.py --dir capture --out-dir capture/fill --max-rounds 3

它会：
1. 调用 mem_merge 合并 capture 下所有采集结果，得到每个战区/排位缺哪些名次；
2. 对缺名次的战区调用 `mem_sweep.py --ranks ...` 只补这些名次（自动翻页）；
3. 每轮结束重新合并；全部完整或达到 --max-rounds 后停止，最后写 capture/mem-merged.json。
"""
import argparse
import glob
import json
import os
import subprocess
import sys

try:
    from arena_rank import mem_merge, sweep, win32
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from arena_rank import mem_merge, sweep, win32


def collect_results(directories):
    results = []
    for directory in directories:
        for path in sorted(glob.glob(os.path.join(directory, "**", "mem-*-rank-data.json"),
                                     recursive=True)):
            try:
                with open(path, "r", encoding="utf-8") as stream:
                    data = json.load(stream)
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                results.append((path, data))
    return results


def find_gaps(directories):
    """返回 (arena_gaps, paiwei_gaps)，每个元素是 (参数关键字, [缺的名次])。"""
    merged, _report = mem_merge.merge(collect_results(directories))
    arena_gaps = []
    for key, bucket in merged["arena"].items():
        top = int(bucket.get("top") or 50)
        ranks = set(defend.get("rank") for defend in bucket["defends"].values()
                    if defend.get("rank") is not None)
        missing = [rank for rank in range(1, top + 1) if rank not in ranks]
        if missing:
            arena_gaps.append({"mode": "arena", "field": bucket.get("field"),
                               "zone": bucket.get("zone"), "missing": missing})
    paiwei_gaps = []
    for key, bucket in merged["paiwei"].items():
        top = int(bucket.get("top") or 100)
        ranks = set(defend.get("rank") for defend in bucket["defends"].values()
                    if defend.get("rank") is not None)
        missing = [rank for rank in range(1, top + 1) if rank not in ranks]
        if missing:
            paiwei_gaps.append({"mode": "paiwei", "missing": missing})
    return arena_gaps, paiwei_gaps


def run_sweep(args_list, log_path):
    command = [sys.executable, "-u", os.path.join("tools", "arena_rank", "mem_sweep.py")] + args_list
    print("  执行：%s" % " ".join(command))
    with open(log_path, "a", encoding="utf-8") as log:
        log.write("\n==== %s ====\n" % " ".join(command))
        log.flush()
        code = subprocess.call(command, stdout=log, stderr=subprocess.STDOUT, cwd=os.getcwd())
    print("  退出码 %d" % code)
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(description="自动补漏：合并统计缺名次 → 只点缺的名次 → 再合并")
    parser.add_argument("--dir", default="capture", help="已有采集结果目录（会递归查找）")
    parser.add_argument("--out-dir", default="capture/fill", help="补漏结果目录")
    parser.add_argument("--max-rounds", type=int, default=3, help="最大补漏轮数")
    parser.add_argument("--log", default="capture/mem-fill-log.txt", help="补漏日志")
    parser.add_argument("--title", default=None)
    args = parser.parse_args(argv)
    os.makedirs(args.out_dir, exist_ok=True)
    if os.path.exists(args.log):
        os.remove(args.log)

    directories = [args.dir, args.out_dir]
    for round_index in range(1, args.max_rounds + 1):
        print("\n==== 第 %d 轮补漏 ====" % round_index)
        arena_gaps, paiwei_gaps = find_gaps(directories)
        total_missing = sum(len(item["missing"]) for item in arena_gaps + paiwei_gaps)
        print("当前缺口：竞技场 %d 个战区、排位 %d 条，共缺 %d 条守阵"
              % (len(arena_gaps), len(paiwei_gaps), total_missing))
        if total_missing == 0:
            print("已全部补齐！")
            break
        if not sweep.ensure_lobby(args.title, log=print, timeout=60):
            print("清场回大厅失败，中止补漏")
            break
        for gap in arena_gaps:
            missing = gap["missing"]
            print("  补竞技场 %s 战区%s：缺 %s" % (gap["field"], gap["zone"], missing))
            run_sweep(["--mode", "arena", "--field", str(gap["field"]),
                       "--zone", str(gap["zone"]), "--top", str(max(missing)),
                       "--ranks", ",".join(str(rank) for rank in missing),
                       "--out", args.out_dir, "--deep"],
                      args.log)
            break_arena = sweep.ensure_lobby(args.title, log=print, timeout=60)
            if not break_arena:
                print("  清场失败，跳过剩余补漏")
                break
        for gap in paiwei_gaps:
            missing = gap["missing"]
            print("  补排位赛：缺 %s" % (missing,))
            run_sweep(["--mode", "paiwei", "--top", str(max(missing)),
                       "--ranks", ",".join(str(rank) for rank in missing),
                       "--out", args.out_dir, "--deep"],
                      args.log)
            if not sweep.ensure_lobby(args.title, log=print, timeout=60):
                print("  清场失败，跳过剩余补漏")
                break

    merged, report = mem_merge.merge(collect_results(directories))
    out = os.path.join(args.dir, "mem-merged.json")
    with open(out, "w", encoding="utf-8") as stream:
        json.dump(merged, stream, ensure_ascii=False, indent=1, default=str)
    print("\n最终覆盖统计：")
    for line in report:
        print("  " + line)
    print("写出 %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
