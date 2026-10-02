"""伤害对照：用减法模型（待验证）逐条预测战报中的直接伤害，并报告误差。

我方面板由背包原始编码重算（可用 --swap 替换星神，复现改动前的配置），敌方面板来自关卡布阵模板
（--formation）；敌方面板未知时，用其第一次干净命中反推有效攻击/防御，再预测之后的事件。
退出码：0 完成，1 读取或计算失败。
"""
import argparse
import json
import math
import os
from pathlib import Path
import sys
import tempfile

from aoqi_client.gamemsg import MessageError, decode_messages
from aoqi_client.panel import PanelError
from aoqi_client.pcap import PcapError, server_streams
from aoqi_client.progconfig import ConfigError
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all
from aoqi_sim.damage import attack_kind, check_events, extract_events, skill_multiplier
from aoqi_sim.sources import (KEYS, _skill_desc, apply_swaps, enemy_panels, hero_bonus, load_battle,
                              load_sources, panel_from_raw, pets_from_messages, team_heroes)

HERE = Path(__file__).resolve().parent
STAGE_HP_RATES = (0.0, 0.05, 0.07)   # 已观测到的开战生命比例加成，用于自检替换后的面板
STATUS_TEXT = {"predicted": "预测", "critical_ratio": "暴击", "calibrate": "反推", "unknown": "未知",
               "skipped": "跳过"}


def parse_swap(text):
    """'1120:78:6:78=63:6:63' → (1120, '78:6:78', '63:6:63')。"""
    try:
        head, new = text.split("=")
        iid, old = head.split(":", 1)
        return int(iid), old, new
    except ValueError:
        raise argparse.ArgumentTypeError("--swap 格式应为 实例ID:原星神片段=新星神片段，例如 1120:78:6:78=63:6:63")


def parse_rate(text):
    """'1:0.4' → (1, 0.4)：给某队额外的受伤减少（关卡规则），与英雄技按加法合并。"""
    try:
        team, rate = text.split(":")
        return int(team), float(rate)
    except ValueError:
        raise argparse.ArgumentTypeError("--taken-down 格式应为 队伍:比例，例如 1:0.4")


def pcap_pets(path):
    with open(path, "rb") as stream:
        data = stream.read()
    messages = []
    for s in server_streams(data):
        decoded, _ = decode_messages(s)
        messages.extend(m for _, _, m in decoded)
    return pets_from_messages(messages)


def build_units(src, battle, raws, swaps, formation_id):
    heroes = team_heroes(battle)
    bonus = {t: hero_bonus(_skill_desc(src, sid)) or {} for t, sid in heroes.items()}
    enemies, warnings = {}, []
    if formation_id:
        enemies, _, w = enemy_panels(src, formation_id)
        warnings += w
    units, checks = {}, []
    for f in battle.get("fighters") or []:
        key = (f["team_id"], f["fighter_id"])
        flat = bonus.get(f["team_id"], {}).get("stats", 0)
        hp_flat = bonus.get(f["team_id"], {}).get("hp", 0)
        panel = None
        if f["team_id"] == 0 and f["fighter_id"] in raws:
            panel, w = panel_from_raw(src, apply_swaps(raws[f["fighter_id"]], swaps))
            warnings += ["我方 %s：%s" % (f["fighter_id"], x) for x in w]
            reported = int(f.get("max_hp") or 0)
            k = [r for r in STAGE_HP_RATES if math.floor(panel["生命"] * (1 + r)) + hp_flat == reported]
            checks.append({"fighter_id": f["fighter_id"], "name": f.get("name"), "panel_hp": panel["生命"],
                           "reported_max_hp": reported, "stage_hp_rate": k[0] if k else None})
        elif f["team_id"] == 1 and f["fighter_id"] in enemies:
            panel = enemies[f["fighter_id"]]["panel"]
        stats = {k: panel[k] + flat for k in ("超物攻", "超魔攻", "超物防", "超魔防")} if panel else None
        kind = attack_kind(stats)
        if kind is None:
            race = (f.get("raw") or {}).get("oRaceId") or f.get("race_id")
            base = src["base"].get(int(race)) if race else None
            if base:
                kind = attack_kind({"超物攻": base["stats"]["超物攻种族"], "超魔攻": base["stats"]["超魔攻种族"]})
        units[key] = {"name": f.get("name"), "stats": stats, "kind": kind}
    rates = {t: {"damage_up": b.get("damage_up"), "damage_taken_down": b.get("damage_taken_down")}
             for t, b in bonus.items()}
    return units, rates, checks, warnings, heroes


def _fmt(v):
    if v is None:
        return "-"
    if isinstance(v, float):
        return "%.0f" % v if abs(v) >= 100 else ("%g" % round(v, 4))
    return str(v)


def _text(rows, summary, checks, warnings, heroes):
    lines = ["奥奇传说伤害对照（减法模型，待验证）",
             "模型：非暴击 = 倍率 × (1 + 伤害提升 − 受伤减少) × (有效攻击 − 有效防御)；暴击只报告与 2 倍预测之比",
             "英雄技：%r" % heroes,
             "汇总：%r" % summary]
    for c in checks:
        lines.append("开战生命自检 单位 %s %s：面板 %s，战报 %s，比例加成 %s" % (
            c["fighter_id"], c["name"], c["panel_hp"], c["reported_max_hp"],
            "不吻合" if c["stage_hp_rate"] is None else "%d%%" % round(c["stage_hp_rate"] * 100)))
    for r in rows:
        flags = ("暴击" if r["critical"] else "") + ("格挡" if r["block"] else "") + ("免疫" if r["immunity"] else "")
        lines.append("#%s 回合%s %s→%s 技能%s 倍率%s %s 实际 %s | %s 攻 %s 防 %s 预测 %s 比值 %s %s" % (
            r["index"], r["round"], r.get("attacker_name"), r.get("target_name"), r["skill_id"],
            _fmt(r.get("multiplier")), flags, _fmt(r["actual"]), STATUS_TEXT[r["status"]], _fmt(r.get("attack")),
            _fmt(r.get("defense")), _fmt(r.get("predicted")),
            "%.4f" % r["ratio"] if r.get("ratio") else "-", r.get("reason", "")))
    lines.extend("警告：" + w for w in warnings)
    return "\n".join(lines) + "\n"


def _write(target, contents):
    target.mkdir(parents=True, exist_ok=True)
    for name, content in contents.items():
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target, prefix=".dmg-",
                                             suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
            os.replace(temporary, target / name)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()


def run(args, downloader, log=print):
    try:
        battle = load_battle(args.inspection, args.battle)
        with open(args.roster, encoding="utf-8-sig") as stream:
            roster = json.load(stream)
        raws = {int(p["instance_id"]): p.get("raw") or {} for p in roster.get("pets") or []}
        if args.pcap:
            for iid, rec in pcap_pets(args.pcap).items():
                raws.setdefault(iid, rec)       # 背包导出优先，抓包只补缺
        src = load_sources(fetch_all(downloader, log=log, keys=KEYS).files)
        units, rates, checks, warnings, heroes = build_units(src, battle, raws, args.swap or [], args.formation)
        multipliers = {}
        for a in battle.get("actions") or []:
            sid = str(a.get("skill_id"))
            if sid not in multipliers:
                multipliers[sid] = skill_multiplier(_skill_desc(src, sid))
        for team, rate in args.taken_down or []:
            entry = rates.setdefault(team, {"damage_up": None, "damage_taken_down": None})
            entry["damage_taken_down"] = (entry.get("damage_taken_down") or 0.0) + rate
        rows, summary = check_events(extract_events(battle), units, multipliers, rates)
    except (OSError, ValueError, KeyError, TypeError, PanelError, ConfigError, FetchError, ResourceError,
            PcapError, MessageError) as e:
        log("伤害对照失败：%s" % e)
        return 1
    missing = [c for c in checks if c["stage_hp_rate"] is None]
    if missing:
        warnings.append("有 %d 个我方单位的开战生命与重算面板对不上，可能是 --swap 配置不对" % len(missing))
    doc = {"model": "subtractive_unverified", "heroes": heroes, "team_rates": {str(k): v for k, v in rates.items()}, "summary": summary, "hp_checks": checks,
           "rows": [dict(r, attacker=list(r["attacker"]), target=list(r["target"])) for r in rows],
           "warnings": warnings}
    _write(Path(args.out), {"damage-check.json": json.dumps(doc, ensure_ascii=False, indent=2),
                            "damage-check.txt": _text(rows, summary, checks, warnings, heroes)})
    log("对照完成：%r，结果在 %s" % (summary, args.out))
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="伤害对照（减法模型，待验证）")
    p.add_argument("--inspection", required=True, help="battle_report_main.py 输出的 battle-inspection.json")
    p.add_argument("--battle", type=int, default=1)
    p.add_argument("--roster", default=str(HERE / "output" / "roster.json"))
    p.add_argument("--pcap", help="同场战斗抓包，用其中的精灵更新补齐背包导出缺少的精灵")
    p.add_argument("--formation", help="敌方关卡阵型 ID（有布阵模板时可直接得到敌方面板）")
    p.add_argument("--swap", action="append", type=parse_swap,
                   help="替换星神后重算面板，可重复：实例ID:原片段=新片段")
    p.add_argument("--taken-down", action="append", type=parse_rate,
                   help="关卡规则给某队的额外受伤减少，按加法与英雄技合并，可重复：队伍:比例")
    p.add_argument("--out", default=str(HERE / "output" / "battle" / "damage"))
    p.add_argument("--cache", default=str(HERE / "cache"))
    p.add_argument("--refresh", action="store_true")
    args = p.parse_args(argv)
    return run(args, Downloader(args.cache, refresh=args.refresh))


if __name__ == "__main__":
    sys.exit(main())
