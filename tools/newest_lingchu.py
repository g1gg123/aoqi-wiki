# -*- coding: utf-8 -*-
"""列出图鉴里最新出的灵初本体（只读 output/lingchu.json，不联网）。

    python tools/newest_lingchu.py
    python tools/newest_lingchu.py --limit 10
    python tools/newest_lingchu.py --roster output/roster.json
    python tools/newest_lingchu.py --since 上一份/lingchu.json     # 打印自它以来新增/消失的精灵

**读完先看新鲜度**：本工具只读已导出的 `output/lingchu.json`，**它不会自己联网**。
官方出新精灵后必须先跑 `python client_main.py`（会在线取 `start.xml` 与版本清单；
本地缓存只复用同版本 SWF）再回来看；`--refresh` 是忽略缓存强制重下。**不要用
`--offline-cache` 判断「有没有新精灵」**——离线模式在缓存里按文件名挑 `start.xml`，
缓存里有多份不同版本时挑到的可能是旧版本（实测 2026-11-15 缓存里 13 份都停在
`20261022525617420`，离线导出只剩 181 只，比联网少 7 只）。

**口径（主人 2026-11-15）**：「最新」= 图鉴里 `race_id` 最大的 `[灵初]` 本体。
`output/lingchu.json` 由 `client_main.py` 按 `is_lingchu_main` 筛过（`[灵初]` 前缀 +
`canSeeinBook` 为 1 + `groupRaceId` 为空），所以「图鉴里的条目」本身就是本体；皮肤、
内部单位、未开放条目不会出现在这份导出里（它们可能有更大的 `raceId`，例如 7784
`[灵初]时溯王者·时空` 的 `canSeeinBook` 为 0）。

标记含义：
- `技能缺失`：技能位指向的技能号在 SkillConfigSimple 里找不到；
- `词条缺说明`：引用的词条没有官方说明（多为只有状态名的状态类词条）；
- `背包有/无`：只在传 `--roster` 时打印，用来判断能不能真机上阵。

退出码：0 正常；1 读不到图鉴或背包文件；2 图鉴里没有任何灵初条目。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def race_id_of(spirit):
    """图鉴记录的种族编号（整数）；读不出时抛 ValueError，不静默当 0。"""
    try:
        return int(spirit.get("race_id"))
    except (TypeError, ValueError):
        raise ValueError("图鉴记录 %r 的 race_id 无效" % (spirit.get("name"),))


def newest_spirits(lingchu, limit=None):
    """按 race_id 从大到小返回灵初本体列表；`limit` 为 None 时全部返回。"""
    spirits = list((lingchu or {}).get("spirits") or [])
    spirits.sort(key=race_id_of, reverse=True)
    return spirits if limit is None else spirits[:limit]


def roster_race_ids(roster):
    """背包/仓库导出里出现过的种族编号集合（皮肤按原编号保留，不归本体）。"""
    ids = set()
    for pet in (roster or {}).get("pets") or []:
        race = pet.get("race_id", pet.get("raceId"))
        try:
            ids.add(int(race))
        except (TypeError, ValueError):
            continue
    return ids


def spirit_lines(spirit, entries=None, roster_ids=None):
    """一只精灵的展示行：名字/编号 + 每个技能位 + 该技能引用的词条状态。"""
    entries = entries or {}
    lines = []
    form = "（%s）" % spirit["form"] if spirit.get("form") else ""
    lines.append("race%d %s%s [%s]" % (race_id_of(spirit), spirit.get("name", ""), form,
                                      spirit.get("quality", "")))
    for skill in spirit.get("skills") or []:
        notes = []
        if skill.get("name") == "未找到":
            notes.append("技能缺失")
        if skill.get("slot_conflict"):
            notes.append("技能位冲突")
        missing = [t for t in (skill.get("entries") or []) if t not in entries]
        if missing:
            notes.append("词条缺说明：" + "、".join(missing))
        flag = ("  ⚠ " + "；".join(notes)) if notes else ""
        lines.append("  [%s] %s %s%s"
                     % (skill.get("category", ""), skill.get("skill_id", ""),
                        skill.get("name", ""), flag))
        desc = (skill.get("desc") or "").replace("\n", " / ")
        if desc:
            lines.append("      " + desc)
    if roster_ids is not None:
        lines.append("  背包：%s" % ("有" if race_id_of(spirit) in roster_ids else "无"))
    return lines


def render(lingchu, limit=5, roster=None):
    """整段文本（含头部元信息与「背包有无」）。"""
    spirits = newest_spirits(lingchu, limit)
    entries = (lingchu or {}).get("entries") or {}
    roster_ids = roster_race_ids(roster) if roster is not None else None
    lines = ["图鉴：%d 只灵初本体，资源版本 %s，生成于 %s"
             % (len((lingchu or {}).get("spirits") or []),
                (lingchu or {}).get("version"), (lingchu or {}).get("generated_at")),
             "按 race_id 从大到小列出前 %d 只（「最新」的判据就是 race_id 最大）："
             % len(spirits),
             "（这份是已导出的快照；官方出了新精灵要先跑 python client_main.py 再回来看）"]
    for spirit in spirits:
        lines.append("")
        lines.extend(spirit_lines(spirit, entries, roster_ids))
    return lines


def _build_race_sets(lingchu):
    return {race_id_of(s) for s in (lingchu.get("spirits") or [])}


def added_since(previous, current):
    """对比两份图鉴导出：返回 (新增精灵列表, 消失精灵列表)。

    `previous` 为 None 时都返回空。按 race_id 集合比对，不看名字（同名多形态是不同
    race_id，皮肤本来就不在这份导出里）。新增按 race_id 降序、消失按升序。
    """
    if not previous:
        return [], []
    old, new = _build_race_sets(previous), _build_race_sets(current)
    added = [s for s in (current.get("spirits") or []) if race_id_of(s) in new - old]
    removed = [s for s in (previous.get("spirits") or []) if race_id_of(s) in old - new]
    added.sort(key=race_id_of, reverse=True)
    removed.sort(key=race_id_of)
    return added, removed


def render_updates(previous, current):
    """「自上一份导出以来的变化」；previous 为 None 时给中文提示，不假装没有变化。"""
    if not previous:
        return ["没有可比对的上一份图鉴导出（传 --since <旧 lingchu.json> 才会比对）。"]
    added, removed = added_since(previous, current)
    lines = ["与上一份导出（版本 %s，生成于 %s）比对：新增 %d 只、消失 %d 只"
             % (previous.get("version"), previous.get("generated_at"),
                len(added), len(removed))]
    for spirit in added:
        lines.append("  + race%d %s [%s]" % (race_id_of(spirit), spirit.get("name", ""),
                                            spirit.get("quality", "")))
    for spirit in removed:
        lines.append("  - race%d %s（上一份有、这一份没有）"
                     % (race_id_of(spirit), spirit.get("name", "")))
    return lines


def _print_line(message):
    """Windows 控制台可能是 GBK：装不下的字符用反斜杠转义，不让脚本崩在打印上。"""
    try:
        print(message)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(message.encode(encoding, "backslashreplace").decode(encoding, "replace"))


def _read_json(path):
    with open(path, encoding="utf-8-sig") as stream:
        return json.load(stream)


def main(argv=None):
    parser = argparse.ArgumentParser(description="列出图鉴里最新出的灵初本体")
    parser.add_argument("--lingchu", default=os.path.join(REPO, "output", "lingchu.json"),
                        help="图鉴 JSON（默认 output/lingchu.json）")
    parser.add_argument("--roster", help="背包/仓库导出（可选）：额外打印「背包有无」")
    parser.add_argument("--limit", type=int, default=5, help="列出几只（默认 5）")
    parser.add_argument("--since", help="上一份图鉴 JSON（可选）：额外打印自它以来新增/消失的精灵")
    args = parser.parse_args(argv)
    try:
        lingchu = _read_json(args.lingchu)
    except (OSError, ValueError) as exc:
        _print_line("读不到图鉴 %s：%s（先跑 python client_main.py）" % (args.lingchu, exc))
        return 1
    if not (lingchu.get("spirits") or []):
        _print_line("图鉴里没有任何灵初条目：%s" % args.lingchu)
        return 2
    roster = None
    if args.roster:
        try:
            roster = _read_json(args.roster)
        except (OSError, ValueError) as exc:
            _print_line("读不到背包 %s：%s（不影响图鉴列出）" % (args.roster, exc))
    for line in render(lingchu, args.limit, roster):
        _print_line(line)
    if args.since:
        try:
            previous = _read_json(args.since)
        except (OSError, ValueError) as exc:
            _print_line("读不到上一份图鉴 %s：%s（本次只列最新，未做比对）" % (args.since, exc))
        else:
            _print_line("")
            for line in render_updates(previous, lingchu):
                _print_line(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
