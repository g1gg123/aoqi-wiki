"""背包导出的合并：一次抓包只能拿到背包的一部分精灵，新结果并入已有导出而不是覆盖。"""
import json


class MergeError(ValueError):
    pass


def load_previous(path):
    """读取已有的 roster.json；文件不存在返回 None，读不了或结构不对抛 MergeError（不能静默覆盖）。"""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise MergeError("已有导出 %s 读取失败：%s" % (path, e))
    if not isinstance(data, dict) or not isinstance(data.get("pets"), list) or not all(
            isinstance(p, dict) and "instance_id" in p for p in data["pets"]):
        raise MergeError("已有导出 %s 结构不对：缺少 pets 列表或精灵的 instance_id" % path)
    return data


def merge_pets(old_pets, new_pets, seen_at, old_seen_at=None):
    """按 instance_id 合并，返回 (合并后的列表, 统计)。

    已有的精灵保持原来的顺序，本次抓到的用新记录替换；本次没抓到的原样保留；新精灵追加到末尾。
    每只精灵带 last_seen（最后一次抓到的时间）；旧记录没有该字段时用旧导出的 captured_at。
    """
    fresh = {}
    for p in new_pets:
        fresh[p["instance_id"]] = dict(p, last_seen=seen_at)
    merged, used = [], set()
    kept = updated = 0
    for p in old_pets:
        iid = p["instance_id"]
        if iid in used:                          # 旧文件里重复的实例只保留第一份
            continue
        used.add(iid)
        if iid in fresh:
            merged.append(fresh[iid])
            updated += 1
        else:
            item = dict(p)
            item.setdefault("last_seen", old_seen_at)
            merged.append(item)
            kept += 1
    added = 0
    for p in new_pets:
        if p["instance_id"] not in used:
            used.add(p["instance_id"])
            merged.append(fresh[p["instance_id"]])
            added += 1
    return merged, {"added": added, "updated": updated, "kept": kept}


def merge_history(old):
    """旧导出记录的历次抓包来源（没有 history 时由其 source/captured_at 补一条），不含本次。"""
    history = []
    if old is not None:
        history = list(old.get("history") or [])
        if not history and (old.get("source") or old.get("captured_at")):
            history.append({"source": old.get("source"), "captured_at": old.get("captured_at"),
                            "count": old.get("count")})
    return history
