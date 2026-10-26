# -*- coding: utf-8 -*-
"""给已有的守阵数据补排位赛防御之力（`buff_id`），不重新抓包。

背景（规格 `docs/research/2026-10-26-排位守阵防御之力-规格.md` 第 8 节）：
排位赛「查看守阵」响应 `16_6_2` 的消息顶层 `bi` 就是该玩家选的防御之力 id；早先的
`*-rank-data.json` 没记录它，但原始 pcapng 都还在，可以重解析补齐。

用法（worktree 根目录）：
    python tools/arena_rank/backfill_buff.py --dry-run
    python tools/arena_rank/backfill_buff.py --capture-dir capture/ --ports 8000,8001

规则：
- 只补 `buff_id` 缺失或为 None 的守阵；已有非 None 值且与抓包不同则**不覆盖**并记警告；
- 不改文件里任何其他字段；写文件前先备份 `<原名>.bak-buff`（已存在就不再覆盖备份），
  再「写 `.tmp` + `os.replace`」原子替换；JSON 写法与 `parse.main` 相同；
- `--dry-run` 只统计与打印，不写任何文件（也不写备份）；
- 退出码：0 全部补齐（或本来就齐）/ 1 读写失败 / 2 有守阵未能补齐 / 3 没找到含排位守阵的文件。
"""
import argparse
import glob
import json
import os
import shutil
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

DEFEND_CMD = "16_6_2"
RANK_DATA_SUFFIX = "-rank-data.json"
MERGED_SUFFIX = "-merged.json"
BACKUP_SUFFIX = ".bak-buff"
# 这两个目录里是抓取任务的状态与日志文件，不当采集数据
SKIP_DIRS = ("arena-jobs", "roster-jobs")


# ---------------------------------------------------------------------------
# 1. 纯函数：消息配对
# ---------------------------------------------------------------------------

def message_uid(message):
    """守阵消息的玩家 uid（`p.uid`）；没有或不是整数返回 None。"""
    payload = message.get("p") if isinstance(message, dict) else None
    if not isinstance(payload, dict):
        return None
    return parse.as_int(payload.get("uid"))


def message_name(message):
    """守阵消息的玩家名（`p.n`）；没有返回 None。"""
    payload = message.get("p") if isinstance(message, dict) else None
    if not isinstance(payload, dict):
        return None
    name = payload.get("n")
    return name if isinstance(name, str) and name else None


def message_buff(message):
    """消息顶层的防御之力 `bi`；缺失、`null` 或不是整数一律返回 None（视为没有可用值）。"""
    return parse.as_int(message.get("bi")) if isinstance(message, dict) else None


def _same_player(message, uid, name):
    """守阵与消息是不是同一个玩家：任一边有 uid 就按 uid 比，两边都没有 uid 时才按玩家名比。"""
    other_uid = message_uid(message)
    if uid is not None or other_uid is not None:
        return uid is not None and other_uid is not None and uid == other_uid
    return bool(name) and message_name(message) == name


def is_defend_message(message):
    return isinstance(message, dict) and message.get("_cmd") == DEFEND_CMD


def match_message(defend, messages):
    """守阵 → 对应的 `16_6_2` 消息；返回 `(消息或 None, 中文原因或 None)`。

    先按 `order`（rank-data 的 `order` 就是解码后消息列表的下标）取那一条并核对是同一个玩家；
    核对失败或越界时退回按 uid（再退回玩家名）在全部 `16_6_2` 里找唯一一条。
    找到多条且 `bi` 不一致时算无法判定，不填并给出原因。
    """
    uid = parse.as_int(defend.get("uid"))
    name = defend.get("name") if isinstance(defend.get("name"), str) else None
    order = parse.as_int(defend.get("order"))
    messages = messages or []
    if order is not None and 0 <= order < len(messages):
        candidate = messages[order]
        if is_defend_message(candidate) and _same_player(candidate, uid, name):
            return candidate, None
    found = []
    if uid is not None:
        found = [item for item in messages
                 if is_defend_message(item) and message_uid(item) == uid]
    if not found and name:
        found = [item for item in messages
                 if is_defend_message(item) and message_name(item) == name]
    if not found:
        return None, "抓包里找不到该玩家的 16_6_2 消息"
    buffs = [message_buff(item) for item in found]
    if len(set(buffs)) > 1:
        return None, ("抓包里该玩家有 %d 条 16_6_2 且 bi 不一致（%s），未填"
                      % (len(found), "、".join(sorted(str(item) for item in set(buffs)))))
    return found[0], None


# ---------------------------------------------------------------------------
# 2. 纯函数：补齐（rank-data / 合并文件）
# ---------------------------------------------------------------------------

def _empty_stats():
    return {"defends": 0, "filled": 0, "existing": 0, "unfilled": 0}


def _add_stats(total, part):
    for key in total:
        total[key] += int(part.get(key) or 0)


def stats_text(stats):
    """统计的人读文案：「已补 N 条 / 排位守阵 M 条 / 已有 K 条 / 未能补 U 条」。"""
    return ("已补 %d 条 / 排位守阵 %d 条 / 已有 %d 条 / 未能补 %d 条"
            % (stats.get("filled", 0), stats.get("defends", 0),
               stats.get("existing", 0), stats.get("unfilled", 0)))


def _label_of(defend):
    name = defend.get("name")
    if isinstance(name, str) and name:
        return name
    uid = parse.as_int(defend.get("uid"))
    return ("uid %s" % uid) if uid is not None else "未知玩家"


def _fill_one(defend, found, reason, stats, warnings):
    """按「不覆盖已有值」的规则写 `buff_id`；`found` 为 None 表示没有可用值（原因在 reason）。"""
    stats["defends"] += 1
    current = defend.get("buff_id")
    label = _label_of(defend)
    if current is not None:
        stats["existing"] += 1
        if found is not None and found != current:
            warnings.append("玩家 %s 的防御之力已有 %s，与抓包的 %s 不同，未覆盖"
                            % (label, current, found))
        return False
    if found is None:
        stats["unfilled"] += 1
        if reason:
            warnings.append("玩家 %s 未能补齐：%s" % (label, reason))
        return False
    defend["buff_id"] = found
    stats["filled"] += 1
    return True


def backfill_rank_data(data, messages, warnings=None):
    """rank-data → `(新数据, 统计, 警告列表)`；只补排位守阵的 `buff_id`，不改输入。"""
    warnings = list(warnings or [])
    stats = _empty_stats()
    result = dict(data) if isinstance(data, dict) else {}
    qc = result.get("qc")
    qc = dict(qc) if isinstance(qc, dict) else {}
    defends = []
    for item in qc.get("defends") or []:
        if not isinstance(item, dict):
            defends.append(item)
            continue
        defend = dict(item)
        message, reason = match_message(defend, messages)
        found = message_buff(message) if message is not None else None
        if message is not None and found is None:
            reason = "抓包里的 16_6_2 消息没有可用的 bi"
        _fill_one(defend, found, reason, stats, warnings)
        defends.append(defend)
    qc["defends"] = defends
    result["qc"] = qc
    return result, stats, warnings


def build_buff_index(messages):
    """合并文件用的「玩家 → 防御之力」索引；同一玩家多份抓包不一致时值为 None。

    返回 `({"uid": {uid: bi}, "name": {name: bi}, "conflicts": set()}, 警告列表)`；
    有 uid 的玩家只按 uid 建，没有 uid 才按玩家名建（与守阵去重键一致）。
    """
    index = {"uid": {}, "name": {}, "conflicts": set()}
    warnings = []
    for message in messages or []:
        if not is_defend_message(message):
            continue
        buff = message_buff(message)
        uid = message_uid(message)
        name = message_name(message)
        if uid is not None:
            scope, key = "uid", uid
        elif name:
            scope, key = "name", name
        else:
            continue
        table = index[scope]
        if key not in table:
            table[key] = buff
        elif table[key] != buff and (scope, key) not in index["conflicts"]:
            warnings.append("玩家 %s 在多份抓包里的防御之力不一致（%s / %s），未填"
                            % (label_of_index(scope, key), table[key], buff))
            index["conflicts"].add((scope, key))
            table[key] = None
    return index, warnings


def label_of_index(scope, key):
    return ("uid %s" % key) if scope == "uid" else str(key)


def _lookup_buff(index, uid, name):
    """索引查值 → `(值或 None, 是否不一致, 是否查到)`。"""
    index = index or {}
    table = index.get("uid") or {}
    if uid is not None and uid in table:
        return table[uid], ("uid", uid) in (index.get("conflicts") or set()), True
    by_name = index.get("name") or {}
    if name is not None and name in by_name:
        return by_name[name], ("name", name) in (index.get("conflicts") or set()), True
    return None, False, False


def _merged_defends(data):
    """合并文件 `paiwei` 段的守阵（dict 与 list 两种形状都支持）→ [(键, 守阵)]。"""
    paiwei = data.get("paiwei") if isinstance(data, dict) else None
    if not isinstance(paiwei, dict):
        return []
    out = []
    for bucket in paiwei.values():
        if not isinstance(bucket, dict):
            continue
        raw = bucket.get("defends")
        if isinstance(raw, dict):
            out.extend((name, item) for name, item in raw.items() if isinstance(item, dict))
        elif isinstance(raw, list):
            out.extend((None, item) for item in raw if isinstance(item, dict))
    return out


def backfill_merged(data, index, warnings=None):
    """合并文件 → `(新数据, 统计, 警告列表)`；只补 `paiwei` 段，`arena` 段不动。"""
    warnings = list(warnings or [])
    stats = _empty_stats()
    result = dict(data) if isinstance(data, dict) else {}
    paiwei = result.get("paiwei")
    if not isinstance(paiwei, dict):
        return result, stats, warnings
    new_paiwei = {}
    for key, bucket in paiwei.items():
        if not isinstance(bucket, dict):
            new_paiwei[key] = bucket
            continue
        new_bucket = dict(bucket)
        raw = bucket.get("defends")
        if isinstance(raw, dict):
            defends = {}
            for name, item in raw.items():
                if not isinstance(item, dict):
                    warns = "合并文件里玩家 %s 的守阵不是对象，跳过" % name
                    warnings.append(warns)
                    defends[name] = item
                    continue
                defend = dict(item)
                # 缺 name 的条目按字典键匹配，但不往条目里写新字段（只补 buff_id）
                _fill_merged_one(defend, index, stats, warnings, fallback_name=name)
                defends[name] = defend
            new_bucket["defends"] = defends
        elif isinstance(raw, list):
            defends = []
            for item in raw:
                if not isinstance(item, dict):
                    defends.append(item)        # 认不出的条目原样保留，不丢
                    continue
                defend = dict(item)
                _fill_merged_one(defend, index, stats, warnings)
                defends.append(defend)
            new_bucket["defends"] = defends
        new_paiwei[key] = new_bucket
    result["paiwei"] = new_paiwei
    return result, stats, warnings


def _fill_merged_one(defend, index, stats, warnings, fallback_name=None):
    uid = parse.as_int(defend.get("uid"))
    name = defend.get("name") if isinstance(defend.get("name"), str) else None
    if not name and isinstance(fallback_name, str) and fallback_name:
        name = fallback_name
    found, conflict, hit = _lookup_buff(index, uid, name)
    if not hit:
        reason = "抓包里没有该玩家的 16_6_2"
    elif conflict:
        reason = None                       # 不一致的警告在 build_buff_index 里已经记过一次
    elif found is None:
        reason = "抓包里的 16_6_2 消息没有可用的 bi"
    else:
        reason = None
    _fill_one(defend, found, reason, stats, warnings)


# ---------------------------------------------------------------------------
# 3. 文件发现、抓包定位与读写
# ---------------------------------------------------------------------------

def discover_files(capture_dir):
    """递归找采集文件；返回 `(rank-data 路径列表, 合并文件路径列表)`（都按路径排序）。"""
    rank_data, merged = [], []
    pattern = os.path.join(capture_dir, "**", "*.json")
    for path in sorted(glob.glob(pattern, recursive=True)):
        parts = os.path.relpath(path, capture_dir).replace(os.sep, "/").split("/")
        if any(part in SKIP_DIRS for part in parts[:-1]):
            continue
        name = parts[-1]
        if name.endswith(RANK_DATA_SUFFIX):
            rank_data.append(path)
        elif name.endswith(MERGED_SUFFIX):
            merged.append(path)
    return rank_data, merged


def find_pcap(capture_dir, path, data):
    """rank-data 对应的原始抓包路径；找不到返回 None（规格第 8 节的三条兜底）。"""
    candidates = []
    raw = data.get("pcap") if isinstance(data, dict) else None
    if isinstance(raw, str) and raw.strip():
        pcap = raw.strip()
        if os.path.isabs(pcap):
            candidates.append(pcap)
        else:
            # 相对路径：先试 capture 目录的父目录（parse.main 写的是相对仓库根），再试 capture 目录下同名
            candidates.append(os.path.join(os.path.dirname(os.path.abspath(capture_dir)), pcap))
            candidates.append(os.path.join(os.path.abspath(capture_dir), os.path.basename(pcap)))
    base = os.path.basename(path)
    if base.endswith(RANK_DATA_SUFFIX):
        stem = base[:-len(RANK_DATA_SUFFIX)]
        candidates.append(os.path.join(os.path.dirname(path), stem + ".pcapng"))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return os.path.abspath(candidate)
    return None


def read_pcap_messages(path, ports):
    """解码一个抓包 → `(消息列表, 警告列表)`；读不了会抛异常（调用方按读写失败处理）。"""
    messages, warnings, _incomplete = parse.decode_pcap(path, ports)
    return messages, list(warnings or [])


def write_json_atomic(path, data):
    """备份原文件（已存在不覆盖）后原子替换；返回 `(成功, 中文原因或 None)`。"""
    backup = path + BACKUP_SUFFIX
    tmp = path + ".tmp"
    try:
        if not os.path.exists(backup):
            shutil.copy2(path, backup)
        with open(tmp, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=1, default=str)
        os.replace(tmp, path)
        return True, None
    except OSError as exc:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False, "写不了 %s：%s" % (path, exc)


# ---------------------------------------------------------------------------
# 4. 命令行
# ---------------------------------------------------------------------------

def _rel(capture_dir, path):
    return os.path.relpath(path, capture_dir).replace(os.sep, "/")


def _load_json(path):
    with open(path, "r", encoding="utf-8") as stream:
        return json.load(stream)


def _players_of(defends, players):
    """收集「玩家 → 防御之力」（跨文件按 uid/名字去重），用于最后的总分布。

    同一个玩家先在某个文件里没有值（例如该文件的抓包找不到）、后面在别的文件里补上了，
    以非 None 的值为准。
    """
    for defend in defends:
        if not isinstance(defend, dict):
            continue
        uid = parse.as_int(defend.get("uid"))
        name = defend.get("name") if isinstance(defend.get("name"), str) else None
        if uid is not None:
            key = ("uid", uid)
        elif name:
            key = ("name", name)
        else:
            continue
        value = defend.get("buff_id")
        if key not in players or (players[key] is None and value is not None):
            players[key] = value


def main(argv=None):
    parser = argparse.ArgumentParser(description="给已有的守阵数据补排位赛防御之力（不重新抓包）")
    parser.add_argument("--capture-dir", default=None,
                        help="capture 目录（默认仓库根目录下的 capture/）")
    parser.add_argument("--ports", default="8000,8001", help="游戏服务器端口，逗号分隔")
    parser.add_argument("--dry-run", action="store_true", help="只统计与打印，不写任何文件")
    args = parser.parse_args(argv)

    capture_dir = os.path.abspath(args.capture_dir or os.path.join(ROOT, "capture"))
    try:
        ports = [int(item) for item in str(args.ports).split(",") if item.strip()]
    except ValueError:
        print("错误：--ports 需要逗号分隔的端口号（例如 8000,8001）")
        return 1
    if not ports:
        print("错误：--ports 至少要有一个端口")
        return 1
    if not os.path.isdir(capture_dir):
        print("错误：capture 目录不存在：%s" % capture_dir)
        return 1

    rank_data_files, merged_files = discover_files(capture_dir)
    print("capture 目录：%s（rank-data %d 个、合并文件 %d 个）"
          % (capture_dir, len(rank_data_files), len(merged_files)))

    lines = []                      # 每个文件一行统计
    warnings = []                   # 中文警告
    players = {}                    # (uid|名字) → 防御之力，最后算总分布
    totals = _empty_stats()
    read_failed = False
    found_paiwei = False
    decode_cache = {}               # 抓包路径 → 消息列表（同一抓包只解析一次）
    all_messages = []               # 所有解析出来的消息（合并文件建索引用）

    for path in rank_data_files:
        rel = _rel(capture_dir, path)
        try:
            data = _load_json(path)
        except (OSError, ValueError) as exc:
            warnings.append("%s：读不了：%s" % (rel, exc))
            read_failed = True
            continue
        qc = data.get("qc") if isinstance(data, dict) else None
        defends = [item for item in (qc.get("defends") if isinstance(qc, dict) else None) or []
                   if isinstance(item, dict)]
        if not defends:
            continue
        found_paiwei = True
        pcap = find_pcap(capture_dir, path, data)
        if pcap is None:
            stats = _empty_stats()
            for defend in defends:
                stats["defends"] += 1
                if defend.get("buff_id") is not None:
                    stats["existing"] += 1
                else:
                    stats["unfilled"] += 1
            warnings.append("%s：找不到抓包，跳过（排位守阵 %d 条未补）" % (rel, stats["unfilled"]))
            lines.append("%s：%s（找不到抓包，跳过）" % (rel, stats_text(stats)))
            _add_stats(totals, stats)
            _players_of(defends, players)
            continue
        if pcap not in decode_cache:
            try:
                messages, decode_warnings = read_pcap_messages(pcap, ports)
            except Exception as exc:                        # noqa: BLE001 - 坏抓包按读写失败处理
                warnings.append("%s：读不了抓包 %s：%s" % (rel, os.path.basename(pcap), exc))
                read_failed = True
                decode_cache[pcap] = None                   # 同一个坏抓包不再重复解析
            else:
                decode_cache[pcap] = messages
                all_messages.extend(messages)
                warnings.extend("%s：%s" % (rel, item) for item in decode_warnings)
        messages = decode_cache.get(pcap)
        if messages is None:
            stats = _empty_stats()
            for defend in defends:
                stats["defends"] += 1
                if defend.get("buff_id") is not None:
                    stats["existing"] += 1
                else:
                    stats["unfilled"] += 1
            lines.append("%s：%s（读不了抓包，跳过）" % (rel, stats_text(stats)))
            _add_stats(totals, stats)
            _players_of(defends, players)
            continue
        new_data, stats, file_warnings = backfill_rank_data(data, messages)
        warnings.extend("%s：%s" % (rel, item) for item in file_warnings)
        lines.append("%s：%s" % (rel, stats_text(stats)))
        _add_stats(totals, stats)
        qc = new_data.get("qc") or {}
        _players_of(qc.get("defends") or [], players)
        if not args.dry_run and stats["filled"]:
            ok, reason = write_json_atomic(path, new_data)
            if not ok:
                warnings.append("%s：%s" % (rel, reason))
                read_failed = True

    index, index_warnings = build_buff_index(all_messages)
    warnings.extend(index_warnings)
    for path in merged_files:
        rel = _rel(capture_dir, path)
        try:
            data = _load_json(path)
        except (OSError, ValueError) as exc:
            warnings.append("%s：读不了：%s" % (rel, exc))
            read_failed = True
            continue
        defends = [item for _name, item in _merged_defends(data)]
        if not defends:
            continue
        found_paiwei = True
        new_data, stats, file_warnings = backfill_merged(data, index)
        warnings.extend("%s：%s" % (rel, item) for item in file_warnings)
        lines.append("%s：%s" % (rel, stats_text(stats)))
        _add_stats(totals, stats)
        _players_of([item for _name, item in _merged_defends(new_data)], players)
        if not args.dry_run and stats["filled"]:
            ok, reason = write_json_atomic(path, new_data)
            if not ok:
                warnings.append("%s：%s" % (rel, reason))
                read_failed = True

    for line in lines:
        print(line)
    if not found_paiwei:
        print("没找到含排位守阵的采集文件（%s）" % capture_dir)
        return 1 if read_failed else 3
    print("合计：%s" % stats_text(totals))
    print("排位赛防御之力：%s"
          % parse.buff_distribution_text([{"buff_id": value} for value in players.values()]))
    if args.dry_run:
        print("（--dry-run：只统计并打印，未写任何文件与备份）")
    if warnings:
        print("警告：")
        for item in warnings:
            print("  - %s" % item)
    if read_failed:
        return 1
    if totals["unfilled"]:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
