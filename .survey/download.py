"""按分层清单下载官方模块（只访问 aoqi.100bt.com/play/ 下的静态 SWF）。

用法：
    PYTHONUTF8=1 python .survey/download.py --tier 1
    PYTHONUTF8=1 python .survey/download.py --tier 2

依赖 `.survey/模块清单.json`（由 list_modules.py 生成）。已缓存的文件会跳过。
缓存目录为主仓库 cache/（已 gitignore）：Downloader 会把 URL 路径原样落到 cache/play/... 下。
下载记录写入 `.survey/下载记录.json`（累计，记录每个模块的字节数）。
"""
import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.resources import BASE, Downloader  # noqa: E402

SURVEY = os.path.dirname(os.path.abspath(__file__))
CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache"
MAX_WORKERS = 4          # 礼貌下载：并发不超过 4
DELAY = 0.35             # 每个线程两次请求之间的最小间隔（秒）

# 第一层：核心引擎 / 配置 / 战斗 / 布阵 / 精灵数据 / 精灵试用
TIER1_PREFIX = [
    "library/",
    "battle/",
    "battleconfig/",
    "config/",
    "configureformation",
    "formation/",
    "formationpanel",
    "idealpet/",
    "pet/",
    "petbadge/",
    "astrolabe/",
    "stargodv3/",
    "sacredequipment/",
    "equipment4petver2/",
    "summon/",
    "arena/",
    "arenav2/",
    "arenav3/",
    "qualifyingcompetition/",
    "league/",
    "leaguewarfare/",
    "battlesummon/",
    "userbuff/",
    "winterbuff/",
    "interact/",
    "jingjiwang/",
    "newmaster/",
    "pokemon/",
    "pokemon2/",
    "robot/",
    "baseservice/",
    "login/",
    "game/",
    "config",
]
TIER1_EXACT = [
    "index", "loader", "play", "release", "start", "v", "delayopen", "halt",
    "newactivityext/newact20170512/petusetrial/petusetrial",
    "newactivityext/newact20251121/petusetrialv2/petusetrialv2",
    "newactivityext/newact20260930/lingchulongjunyan/lingchulongjunyan",
    "newactivityext/newact20260930/lingchuluyinjiadechallenge/lingchuluyinjiadechallenge",
    "newactivityext/newact20260930/lingchuweisipeilachallenge/lingchuweisipeilachallenge_fight",
    "newactivityext/newact20240524/battleintroducev1/battleintroducev1",
]
# 第一层里排除的表现类后缀
ART_SUFFIX = ("@res", "_res", "_atlas0", "_atlas1", "_mov", "_movie", "_mv", "_tip", "_tips",
              "_icon", "_bg", "_bg0", "_bg1", "_bg2", "_bg3", "_poster", "_img", "_png",
              "_hud_res", "_gameres", "_skin")
# 明确是逐精灵/逐 NPC 的动画资源目录
ART_PREFIX = ("pet/petevopanel/", "pet/petinfopanel/", "robot/")


def is_art(path):
    low = path.rsplit("/", 1)[-1].lower()
    if path.startswith(ART_PREFIX):
        return True
    return any(low.endswith(s) for s in ART_SUFFIX)


def tier1_paths(manifest):
    out = []
    for path in sorted(manifest):
        if is_art(path):
            continue
        if path in TIER1_EXACT or any(path.startswith(p) for p in TIER1_PREFIX):
            out.append(path)
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tier", default="1")
    parser.add_argument("--cache", default=CACHE)
    parser.add_argument("--limit", type=int, default=0, help="只下前 N 个（调试用）")
    args = parser.parse_args()

    with open(os.path.join(SURVEY, "模块清单.json"), encoding="utf-8") as stream:
        listing = json.load(stream)
    manifest = {m["path"]: m for m in listing["modules"]}
    # 热更新覆盖表里有、版本清单里没有的路径（新模块，没进 versiondata）
    for path in listing.get("override_only", []):
        version = listing["overrides"][path] if "overrides" in listing else None
        if version is None:
            continue
        manifest[path] = {"path": path, "version": version,
                          "url": "%s%s~%s.swf" % (BASE, path, version)}

    if args.tier == "1":
        paths = tier1_paths(manifest)
    elif args.tier == "2":
        paths = [p for p in sorted(manifest) if not is_art(p) and not p.startswith("newactivityext/")]
    elif args.tier == "3":
        # 活动目录里名字带战斗/关卡/试炼字样的代码模块（表现模块与 @res 已排除）
        import re
        paths = [p for p in sorted(manifest)
                 if p.startswith("newactivityext/") and not is_art(p)
                 and re.search(r"fight|battle|pve|boss|stage|trial|preview|lingchu", p.lower())]
    elif args.tier == "extra":
        # 可能藏「本地战斗演算」的玩法：自走棋、战斗引导、试炼塔、机器人对战等
        paths = [p for p in sorted(manifest)
                 if p.startswith(("autochess/", "battleintroduce", "robot/", "pokemon/", "pokemon2/",
                                  "game/", "battlesummon/", "formationpanelv3/", "scene/"))
                 and not is_art(p)]
    elif args.tier == "samples":
        # 抽样：逐技能动作/逐 buff 动画模块，以及灵初活动的战斗模块，验证它们只是动画资源
        paths = ["battleaction/action125283", "battleaction/action130355",
                 "battleaction/action900001", "battleaction/action1013",
                 "battlebuffer/buffer220000", "battlebuffer/buffer14733",
                 "battlebuffer/buffer200020",
                 "newactivityext/newact20260930/lingchulongjunyan/lingchulongjunyan",
                 "newactivityext/newact20260930/lingchuweisipeilachallenge/lingchuweisipeilachallenge_fight",
                 "newactivityext/newact20260930/lingchuluyinjiadechallenge/lingchuluyinjiadechallenge"]
        paths = [p for p in paths if p in manifest]
    else:
        raise SystemExit("未知 tier：%s" % args.tier)
    if args.limit:
        paths = paths[:args.limit]

    print("tier %s：%d 个模块待处理" % (args.tier, len(paths)))
    os.makedirs(args.cache, exist_ok=True)
    record_path = os.path.join(SURVEY, "下载记录.json")
    if os.path.exists(record_path):
        with open(record_path, encoding="utf-8") as stream:
            record = json.load(stream)
    else:
        record = {"modules": {}}

    lock = threading.Lock()
    local = threading.local()
    stats = {"ok": 0, "fail": 0, "bytes": 0, "skip": 0}
    failures = []

    def worker(path):
        info = manifest[path]
        url = info["url"]
        if not getattr(local, "downloader", None):
            local.downloader = Downloader(args.cache, delay=DELAY, retries=2)
        cache_path = os.path.join(args.cache, "play", *path.split("/"))
        cached = os.path.exists(os.path.join(args.cache, "play",
                                             *("%s~%s.swf" % (path, info["version"])).split("/")))
        try:
            data = local.downloader.get_bytes(url)
        except Exception as exc:  # 下载失败不中断整体
            with lock:
                stats["fail"] += 1
                failures.append({"path": path, "error": str(exc)})
            return
        with lock:
            stats["ok"] += 1
            stats["bytes"] += len(data)
            if cached:
                stats["skip"] += 1
            record["modules"][path] = {"version": info["version"], "bytes": len(data),
                                       "url": url, "at": int(time.time())}

    started = time.time()
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for index, path in enumerate(paths, 1):
            pool.submit(worker, path)
            if index % 50 == 0:
                print("  已提交 %d/%d，用时 %.0fs" % (index, len(paths), time.time() - started))

    record.setdefault("tiers", {})[args.tier] = {
        "count": len(paths), "ok": stats["ok"], "fail": stats["fail"],
        "cached": stats["skip"], "bytes": stats["bytes"], "seconds": round(time.time() - started, 1),
        "failures": failures,
    }
    with open(record_path, "w", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=False, indent=1)
    print("tier %s 完成：成功 %d（其中已缓存 %d），失败 %d，本次下载 %.1f MB，用时 %.0fs"
          % (args.tier, stats["ok"], stats["skip"], stats["fail"],
             stats["bytes"] / 1048576.0, time.time() - started))
    for item in failures[:20]:
        print("  失败：%s（%s）" % (item["path"], item["error"][:120]))


if __name__ == "__main__":
    main()
