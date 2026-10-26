# -*- coding: utf-8 -*-
"""合并多次「免管理员内存采集」的结果，按玩家名去重，统计每个战区的覆盖率与缺失名次。

用途：内存采集某次可能漏几条守阵；多跑几次后合并，按名字取并集，
并列出每个战区还缺哪些名次，必要时再补跑。

用法：
    python tools/arena_rank/mem_merge.py --dir capture/ --out capture/mem-merged.json
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
for _path in (HERE, ROOT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

try:
    from arena_rank import parse
except ImportError:  # 从 tools/arena_rank 目录直接运行
    import parse  # type: ignore


def _load_files(directory):
    results = []
    pattern = os.path.join(directory, "**", "mem-*-rank-data.json")
    for path in sorted(glob.glob(pattern, recursive=True)):
        try:
            with open(path, "r", encoding="utf-8") as stream:
                data = json.load(stream)
        except (OSError, ValueError) as exc:
            print("跳过 %s：%s" % (path, exc))
            continue
        if not isinstance(data, dict):
            continue
        results.append((path, data))
    return results


def merge(results):
    """按 (模式, 阵营/战区) 合并守阵，返回 (合并数据, 覆盖报告行)。"""
    merged = {"arena": {}, "paiwei": {}}
    for path, data in results:
        job = data.get("job") or {}
        mode = job.get("mode") or data.get("source") or "arena"
        arena = data.get("arena") or {}
        qc = data.get("qc") or {}
        if mode == "arena":
            field = job.get("field")
            zone = job.get("zone")
            key = "%s-zone%s" % (field, zone)
            bucket = merged["arena"].setdefault(key, {
                "field": field, "zone": zone, "top": job.get("top"), "defends": {},
            })
            if job.get("top"):
                bucket["top"] = max(int(bucket.get("top") or 0), int(job["top"]) or 0)
            for defend in arena.get("defends") or []:
                name = defend.get("name")
                if not name:
                    continue
                current = bucket["defends"].get(name)
                if (current is None
                        or (current.get("rank") is None and defend.get("rank") is not None)
                        or (defend.get("rank_source") == "rank_list"
                            and current.get("rank_source") != "rank_list")):
                    bucket["defends"][name] = defend
        else:
            top = job.get("top") or 100
            bucket = merged["paiwei"].setdefault("paiwei", {
                "top": top, "defends": {},
            })
            bucket["top"] = max(int(bucket.get("top") or 0), int(top))
            for defend in qc.get("defends") or []:
                name = defend.get("name")
                if not name:
                    continue
                current = bucket["defends"].get(name)
                if (current is None
                        or (current.get("rank") is None and defend.get("rank") is not None)
                        or (defend.get("rank_source") == "rank_list"
                            and current.get("rank_source") != "rank_list")):
                    # 选中的版本可能是不带防御之力的旧数据：把被淘汰那份的 buff_id 带过来（不改输入）
                    bucket["defends"][name] = parse.carry_buff_id(defend, current)[0]
                else:
                    bucket["defends"][name] = parse.carry_buff_id(current, defend)[0]

    report = []
    for key, bucket in sorted(merged["arena"].items()):
        top = int(bucket.get("top") or 50)
        ranks = sorted(defend.get("rank") for defend in bucket["defends"].values()
                       if defend.get("rank") is not None)
        missing = [rank for rank in range(1, top + 1) if rank not in ranks]
        report.append("竞技场 %s：抓到 %d/%d 条守阵%s"
                      % (key, len(ranks), top,
                         "，缺名次 %s" % missing if missing else "，完整"))
    for key, bucket in merged["paiwei"].items():
        top = int(bucket.get("top") or 100)
        ranks = sorted(defend.get("rank") for defend in bucket["defends"].values()
                       if defend.get("rank") is not None)
        missing = [rank for rank in range(1, top + 1) if rank not in ranks]
        report.append("排位赛前 %d：抓到 %d 条守阵%s"
                      % (top, len(ranks),
                         "，缺名次 %s" % missing if missing else "，完整"))
    return merged, report


def main(argv=None):
    parser = argparse.ArgumentParser(description="合并多次内存采集结果并统计覆盖")
    parser.add_argument("--dir", default="capture/", help="采集结果目录")
    parser.add_argument("--out", default="capture/mem-merged.json", help="合并输出")
    args = parser.parse_args(argv)
    results = _load_files(args.dir)
    if not results:
        print("没有找到 mem-*-rank-data.json，先运行 mem_sweep.py")
        return 2
    print("读取 %d 份采集结果：" % len(results))
    for path, _data in results:
        print("  ", os.path.basename(path))
    merged, report = merge(results)
    with open(args.out, "w", encoding="utf-8") as stream:
        json.dump(merged, stream, ensure_ascii=False, indent=1, default=str)
    print("\n覆盖统计：")
    for line in report:
        print("  " + line)
    total_arena = sum(len(bucket["defends"]) for bucket in merged["arena"].values())
    total_paiwei = sum(len(bucket["defends"]) for bucket in merged["paiwei"].values())
    print("\n合计：竞技场守阵 %d 条、排位赛守阵 %d 条" % (total_arena, total_paiwei))
    print("写出 %s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
