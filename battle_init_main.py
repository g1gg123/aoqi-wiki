"""开战初始化对账：用官方资源和背包面板算出双方开战时的生命/气势，与战报初始单位逐个比较。

这是模拟器的第一步（初始化），不包含伤害、行动顺序与技能结算。
退出码：0 全部一致，1 读取或计算失败，2 存在不一致或缺少输入的单位。
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

from aoqi_client.panel import PanelError
from aoqi_client.progconfig import ConfigError
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all
from aoqi_sim.initial import reconcile
from aoqi_sim.sources import KEYS, expected_initial, load_battle, load_sources

HERE = Path(__file__).resolve().parent
STATUS_TEXT = {"match": "一致", "mismatch": "不一致", "missing_input": "缺少输入"}


def _text(rows, summary, context):
    lines = ["奥奇传说开战初始化对账",
             "阵型 %s；英雄技 %s" % (context["formation_id"],
                                 {t: h["skill_id"] for t, h in context["heroes"].items()}),
             "结果：%s" % ("全部一致" if summary["all_match"] else "存在差异 %r" % summary["counts"])]
    for row in rows:
        exp = row.get("expected") or {}
        rep = row["reported"]
        lines.append("队 %s / 单位 %s / %s %s：%s；生命上限 预期 %s 战报 %s；气势 预期 %s 战报 %s；初始灵盾 %s%s" % (
            row["team_id"], row["fighter_id"], row["race_id"], row["name"], STATUS_TEXT[row["status"]],
            exp.get("max_hp"), rep["max_hp"], exp.get("vigour"), rep["vigour"], rep["shp"],
            "；" + "；".join(row["notes"]) if row.get("notes") else ""))
    for w in context["warnings"]:
        lines.append("警告：" + w)
    lines.append("说明：初始灵盾值的来源尚未解释，只列出不判定；伤害与行动尚未模拟。")
    return "\n".join(lines) + "\n"


def _write(target, contents):
    target.mkdir(parents=True, exist_ok=True)
    for name, content in contents.items():
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target, prefix=".init-",
                                             suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
            os.replace(temporary, target / name)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()


def run(inspection, battle_no, roster_path, formation_id, downloader, out_dir, log=print):
    try:
        battle = load_battle(inspection, battle_no)
        with open(roster_path, encoding="utf-8-sig") as stream:
            roster = json.load(stream)
        res = fetch_all(downloader, log=log, keys=KEYS)
        src = load_sources(res.files)
        expected, context = expected_initial(src, battle, roster, formation_id)
        rows, summary = reconcile(expected, battle["fighters"])
    except (OSError, ValueError, KeyError, TypeError, PanelError, ConfigError, FetchError, ResourceError) as e:
        log("初始化对账失败：%s" % e)
        return 1
    # 只保留本场出现的单位，背包其他精灵不写入结果
    seen = {(r["team_id"], r["fighter_id"]) for r in rows}
    units = [dict(v, team_id=k[0], fighter_id=k[1]) for k, v in context["units"].items() if k in seen]
    doc = {"resource_version": res.version, "formation_id": formation_id, "heroes": context["heroes"],
           "formation": context["formation"], "summary": summary, "rows": rows, "units": units,
           "warnings": context["warnings"],
           "scope": "初始化对账：生命上限、生命、气势；不含伤害、行动、技能结算"}
    _write(Path(out_dir), {"battle-init.json": json.dumps(doc, ensure_ascii=False, indent=2, default=str),
                           "battle-init.txt": _text(rows, summary, context)})
    log("对账完成：%r，结果在 %s" % (summary["counts"], out_dir))
    return 0 if summary["all_match"] else 2


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="开战初始化对账（模拟器第一步）")
    p.add_argument("--inspection", required=True, help="battle_report_main.py 输出的 battle-inspection.json")
    p.add_argument("--battle", type=int, default=1, help="检查结果中的战报序号，默认 1")
    p.add_argument("--formation", required=True, help="敌方关卡阵型 ID，例如灵初路因加德第三阵为 33981")
    p.add_argument("--roster", default=str(HERE / "output" / "roster.json"), help="roster_main.py 导出的背包")
    p.add_argument("--out", default=str(HERE / "output" / "battle" / "init"))
    p.add_argument("--cache", default=str(HERE / "cache"))
    p.add_argument("--refresh", action="store_true", help="忽略缓存重新下载资源")
    a = p.parse_args(argv)
    return run(a.inspection, a.battle, a.roster, a.formation, Downloader(a.cache, refresh=a.refresh), a.out)


if __name__ == "__main__":
    sys.exit(main())
