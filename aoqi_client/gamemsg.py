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


def extract_pet_records_from_messages(messages):
    """已解码消息序列 → (records, warehouse, warnings)，流式增量消费专用，**不抛** MessageError。

    与 find_pet_records 同口径：2_1_10 取最后一份合法 pl（坏 pl 记 warning 并按无背包处理，
    若其后/其间有合法 2_1_R 则仍产出仓库记录）；2_1_R 按实例 id 保留最新且顺序为首次出现序，
    并跳过已在背包 pack_ids 中、且位置不晚于背包帧的实例（位置晚于背包帧的同 id 用仓库详情）；
    2_1_S 取最后一份并归一 es/ns 为 elite/normal（坏数组记 warning 按空处理）。
    整批没有任何精灵数据时返回 ([], None, warnings)；只有仓库列表时返回 warehouse 且 records 为空。
    """
    backpack_msg = None
    backpack_pos = -1
    first_views = []
    last_views = {}
    warehouse_msg = None
    warnings = []
    pos = 0
    for msg in messages or ():
        pos += 1
        if not isinstance(msg, dict):
            continue
        cmd = msg.get("_cmd")
        if cmd == PET_LIST_CMD:
            backpack_msg = msg
            backpack_pos = pos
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
            last_views[iid] = (pos, raw)
        elif cmd == WAREHOUSE_LIST_CMD:
            warehouse_msg = msg

    pl = None
    pack_ids = set()
    if backpack_msg is not None:
        candidate = backpack_msg.get("pl")
        if isinstance(candidate, list):
            pl = candidate
            for raw in pl:
                if isinstance(raw, dict):
                    try:
                        pack_ids.add(raw.get("id"))
                    except TypeError:
                        pass
        else:
            warnings.append("背包列表格式不对：pl 不是数组，已按无背包处理")

    adopted_views = {}
    for iid, (vpos, raw) in last_views.items():
        if backpack_msg is None or pl is None or iid not in pack_ids or vpos > backpack_pos:
            adopted_views[iid] = raw

    warehouse = None
    if warehouse_msg is not None:
        es = warehouse_msg.get("es")
        ns = warehouse_msg.get("ns")
        if not isinstance(es, list):
            warnings.append("精灵仓库列表格式不对：es 不是数组，已按空数组处理")
            es = []
        if not isinstance(ns, list):
            warnings.append("精灵仓库列表格式不对：ns 不是数组，已按空数组处理")
            ns = []
        warehouse = {"elite": es, "normal": ns}

    records = []
    if pl is not None:
        for raw in pl:
            view_raw = None
            view_pos = -1
            if isinstance(raw, dict):
                try:
                    found = last_views.get(raw.get("id"))
                except TypeError:
                    found = None
                if found is not None:
                    view_pos, view_raw = found
            if view_raw is not None and view_pos > backpack_pos:
                records.append((view_raw, "仓库"))
            else:
                records.append((raw, "背包"))
    for iid in first_views:
        if iid in adopted_views and iid not in pack_ids:
            records.append((adopted_views[iid], "仓库"))
    return records, warehouse, warnings


def find_pet_records(streams):
    """按抓包顺序选择背包、仓库详情与仓库列表，返回 (记录来源列表, 仓库列表, warnings)。

    保留 pcap 流损坏检测与「坏 pl / 无数据」抛错语义（既有单测锁定）：先按旧口径把各流的
    已采用消息帧号定下来并做丢包检查，再对**选中的帧**调用 extract_pet_records_from_messages()，
    保证与 memlive 流式口径逐项一致；未被选中的历史帧不再参与结果（与旧实现同口径）。
    """
    # 全序消息（供共享提取函数）：位置即 (流序, 帧结束偏移)，与旧实现 (view[0], view[2]) 比较逐字节等价。
    ordered_messages = []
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
            if msg.get("_cmd") in (PET_LIST_CMD, PET_VIEW_CMD, WAREHOUSE_LIST_CMD):
                ordered_messages.append((idx, end, msg))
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

    if any(last_idx is None or i > last_idx for i in damaged):
        raise MessageError("抓包不完整（有丢包，可能缺少最新的精灵数据），请重新抓包")
    for _, s, end, _ in adopted:
        if any(gs < end for gs, _ in s.gaps):
            raise MessageError("抓包不完整（精灵数据之前有丢包），请重新抓包")

    if invalid_pl:
        raise MessageError("精灵数据格式不对：pl 不是数组")
    if backpack is None and not adopted_views:
        raise MessageError("没有抓到精灵数据：请在抓包开始后重新登录游戏，或在精灵仓库里逐只点开要读取的精灵")

    # 全部相关帧按抓包全序喂给共享纯函数：共享函数内部的「最后一份/最新一份/首次序」
    # 与逐字相同的 (流序, 结束偏移) 比较保证结果与旧实现一致；丢包/坏 pl 拒绝已在上面判定。
    records, warehouse, extra_warnings = extract_pet_records_from_messages([m for _, _, m in ordered_messages])
    # 提取函数会对每条坏 pl/仓库数组再记一次警告；与下方去重 warning 是同一错误，
    # 旧单测只断言条数与内容（warehouse_list_normalizes 用例断言 len==1），故只合并新警告。
    for warning in extra_warnings:
        if warning not in warnings:
            warnings.append(warning)
    if not records:
        raise MessageError("没有抓到精灵数据：请在抓包开始后重新登录游戏，或在精灵仓库里逐只点开要读取的精灵")
    return records, warehouse, warnings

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
