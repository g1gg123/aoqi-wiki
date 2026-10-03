"""游戏长连接下行消息：切帧、AMF3 解码，以及精灵记录的字段映射。"""
import struct

from aoqi_client.amf3 import Amf3Error, decode

PET_LIST_CMD = "2_1_10"
PET_VIEW_CMD = "2_1_R"
WAREHOUSE_LIST_CMD = "2_1_S"
# fp 的 12 项，顺序同客户端 PetBattlePropertyType
FP_NAMES = ["生命", "物攻", "物防", "魔攻", "魔防", "超攻", "超防", "速度",
            "超物攻", "超物防", "超魔攻", "超魔防"]
FP_FIELDS = [("hp", 0), ("speed", 7), ("super_phy_atk", 8), ("super_phy_def", 9),
             ("super_mag_atk", 10), ("super_mag_def", 11)]
# fep 的 6 项：暴击、防暴、命中、闪避、破击、格挡
FEP_FIELDS = ["crit", "anti_crit", "hit", "evade", "strike", "block"]
RAW_TEXT_FIELDS = [("stargod", "sgs"), ("astrolabe", "astrolabe"), ("shenjue", "shenjue"),
                   ("badge", "badge")]


class MessageError(Exception):
    pass


def iter_frames(data):
    """逐个产出 (帧起始偏移, 标志, 消息体)。开头的跨域策略文本（以 \\0 结尾）会被跳过。"""
    i = 0
    if data[:1] == b"<":
        end = data.find(b"\x00")
        if end < 0:
            return
        i = end + 1
    while i + 5 <= len(data):
        n = struct.unpack_from(">I", data, i)[0]
        if n == 0 or i + 4 + n > len(data):
            return
        yield i, data[i + 4], data[i + 5:i + 4 + n]
        i += 4 + n


def decode_messages(stream):
    """解码标志为 1 的帧，返回 ([(起始偏移, 结束偏移, 消息)], warnings)。

    单帧解码失败只记 warning；但失败的帧若含精灵详情命令，直接抛 MessageError。
    """
    out, warnings = [], []
    for n, (pos, flag, body) in enumerate(iter_frames(stream.data)):
        if flag != 1:
            continue
        try:
            msg, _ = decode(body)
        except Amf3Error as e:
            if any(cmd.encode("ascii") in body for cmd in (PET_LIST_CMD, PET_VIEW_CMD)):
                raise MessageError("精灵数据解码失败：%s（请重新抓包）" % e)
            warnings.append("第 %d 帧（偏移 %d）解码失败：%s" % (n, pos, e))
            continue
        out.append((pos, pos + 4 + len(body) + 1, msg))
    return out, warnings


def _damaged(stream):
    """流里有缺口，且切帧没能走到流尾（缺口破坏了帧头），后面的消息全部丢失。"""
    stop = 0
    for pos, _, body in iter_frames(stream.data):
        stop = pos + 5 + len(body)
    return bool(stream.gaps) and stop < len(stream.data)


def find_pet_records(streams):
    """按抓包顺序选择背包、仓库详情与仓库列表，返回 (记录来源列表, 仓库列表, warnings)。"""
    backpack = None
    first_views = []
    last_views = {}
    warehouse_list = None
    warnings = []
    damaged = []
    for idx, s in enumerate(streams):
        msgs, w = decode_messages(s)
        warnings += w
        if _damaged(s):
            damaged.append(idx)
        for _, end, msg in msgs:
            if not isinstance(msg, dict):
                continue
            cmd = msg.get("_cmd")
            if cmd == PET_LIST_CMD:
                backpack = (idx, s, end, msg)
            elif cmd == PET_VIEW_CMD:
                raw = msg.get("p")
                if not isinstance(raw, dict) or "id" not in raw:
                    warnings.append("仓库精灵详情格式不对：p 不是包含 id 的对象，已跳过")
                    continue
                iid = raw["id"]
                try:
                    hash(iid)
                except TypeError:
                    warnings.append("仓库精灵详情格式不对：实例 id 无效，已跳过")
                    continue
                if iid not in last_views:
                    first_views.append(iid)
                last_views[iid] = (idx, s, end, raw)
            elif cmd == WAREHOUSE_LIST_CMD:
                warehouse_list = (idx, s, end, msg)

    pl = None
    invalid_pl = False
    if backpack is not None:
        pl = backpack[3].get("pl")
        invalid_pl = not isinstance(pl, list)

    pack_ids = set()
    if isinstance(pl, list):
        for raw in pl:
            if isinstance(raw, dict):
                iid = raw.get("id")
                try:
                    pack_ids.add(iid)
                except TypeError:
                    pass

    # 先选出真正用于输出的消息，再检查其后方流是否可能藏有更新数据。
    adopted_views = {}
    for iid, view in last_views.items():
        if invalid_pl or iid not in pack_ids or backpack is None or (view[0], view[2]) > (backpack[0], backpack[2]):
            adopted_views[iid] = view
    adopted = []
    if backpack is not None:
        adopted.append(backpack)
    adopted.extend(adopted_views.values())
    if warehouse_list is not None:
        adopted.append(warehouse_list)
    last_idx = max((item[0] for item in adopted), default=None)

    # 受损的流可能藏着更新的精灵数据，不能退回去用更早的记录。
    if any(last_idx is None or i > last_idx for i in damaged):
        raise MessageError("抓包不完整（有丢包，可能缺少最新的精灵数据），请重新抓包")
    for _, s, end, _ in adopted:
        if any(gs < end for gs, _ in s.gaps):
            raise MessageError("抓包不完整（精灵数据之前有丢包），请重新抓包")

    if invalid_pl:
        raise MessageError("精灵数据格式不对：pl 不是数组")
    if pl is None:
        pl = []

    warehouse = None
    if warehouse_list is not None:
        es = warehouse_list[3].get("es")
        ns = warehouse_list[3].get("ns")
        if not isinstance(es, list):
            warnings.append("精灵仓库列表格式不对：es 不是数组，已按空数组处理")
            es = []
        if not isinstance(ns, list):
            warnings.append("精灵仓库列表格式不对：ns 不是数组，已按空数组处理")
            ns = []
        warehouse = {"elite": es, "normal": ns}

    if backpack is None and not adopted_views:
        raise MessageError("没有抓到精灵数据：请在抓包开始后重新登录游戏，或在精灵仓库里逐只点开要读取的精灵")

    records = []
    for raw in pl:
        view = None
        if isinstance(raw, dict):
            try:
                view = last_views.get(raw.get("id"))
            except TypeError:
                pass
        if view is not None and (view[0], view[2]) > (backpack[0], backpack[2]):
            records.append((view[3], "仓库"))
        else:
            records.append((raw, "背包"))

    for iid in first_views:
        if iid in adopted_views and iid not in pack_ids:
            records.append((adopted_views[iid][3], "仓库"))

    if not records:
        raise MessageError("没有抓到精灵数据：请在抓包开始后重新登录游戏，或在精灵仓库里逐只点开要读取的精灵")
    return records, warehouse, warnings


def _split(raw, key, n, conv):
    s = raw.get(key)
    if s is None or s == "":
        return None
    parts = str(s).split("#")
    if len(parts) != n:
        return None
    try:
        return [conv(x) for x in parts]
    except ValueError:
        return None


def parse_pet(raw):
    """把服务器的一条精灵记录转成输出字段，返回 (记录, warnings)。"""
    pet = {"instance_id": raw.get("id"), "name": raw.get("n", ""), "race_id": raw.get("r"),
           "level": raw.get("lv"), "power": raw.get("zdl"), "power_max": raw.get("xzdl")}
    warnings = []
    who = "%s（实例 %s）" % (pet["name"], pet["instance_id"])
    fp = _split(raw, "fp", 12, lambda x: int(float(x)))
    if fp is None:
        warnings.append("精灵 %s 的 fp 字段缺失或格式不对：%r" % (who, raw.get("fp")))
    for name, idx in FP_FIELDS:
        pet[name] = fp[idx] if fp else None
    pet["fp_all"] = dict(zip(FP_NAMES, fp)) if fp else None
    fep = _split(raw, "fep", 6, float)
    if fep is None:
        warnings.append("精灵 %s 的 fep 字段缺失或格式不对：%r" % (who, raw.get("fep")))
    for i, name in enumerate(FEP_FIELDS):
        pet[name] = fep[i] if fep else None
    for name, key in RAW_TEXT_FIELDS:
        v = raw.get(key)
        pet[name] = "" if v is None else str(v)
    pet["raw"] = raw
    return pet, warnings
