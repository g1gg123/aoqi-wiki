# -*- coding: utf-8 -*-
"""T4/M3 验收脚本：递推复现 + 留出验证 + 从纯 dict 构造 + 登录账号核对。

用法：
    python tools/uplink/verify_real.py "C:/Users/86198/Desktop/alx/aoqi-wiki/capture/*.pcapng"

输出只有计数、命令名、成员名与不一致帧的序号/首个差异偏移；**不打印参数值、不打印登录帧内容**，
也不打印账号 id / 昵称 / 会话 GUID（登录账号只在内存里算 `id % 108`，只输出一致/不一致）。

口径（第 2 轮修正，见 `docs/research/2026-10-24-上行协议离线里程碑-修正任务说明.md`）：
1. **递推复现**：packetNum 的每会话常量、ext_seq 的 PRNG 种子都来自**被验证的同一批抓包**
   （常量用前两帧反解，种子按会话在时间窗口里枚举对齐）。它说明生成器规则正确，
   但**不是「只凭首帧状态与账号 id 预测」**。
2. **留出验证**：把参与拟合的帧扣掉后，剩余帧才是独立命中——
   packetNum 扣掉「每份抓包首帧 + 解常量用的那两帧」；ext_seq 用**没参与种子对齐**的高 3 位
   （`0xE0000000`）来判（低 2 位是种子对齐用的）。
3. **从纯 dict 构造**：用解出的 `dict`（保持真实成员顺序）重新构造 payload，分两种口径：
   默认顺序（`:ext_seq;` 第一）与真实顺序；两者只差成员顺序。
"""
import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _path in (ROOT, HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import amf3 as _amf3             # noqa: E402
import codec as _codec           # noqa: E402
import member_order as _member_order     # noqa: E402
import seq as _seq               # noqa: E402
import trial_request as _trial   # noqa: E402
from aoqi_client import pcap     # noqa: E402  只复用它的 pcapng/TCP 重组

# 从 12 份抓包反推的 UserInfo.userId % 108（账号 id 本身不进代码/报告/输出）。
# M3 会用登录帧里的数字账号在内存里独立核对；不一致就如实报告，不改这里的值。
USER_ID_MOD108 = 34

# 恢复种子时的默认搜索窗口（秒，按先后两档尝试）与「会话开始到抓包开始」最多允许的调用数
SEED_WINDOW_STAGES = (1800, 7200)
CALLS_MAX_STAGES = (900, 1800)
MIN_BITS_FOR_SEED = 6        # 少于这么多帧的会话不足以反解种子（是否唯一另说）


# ------------------------------ 抓包 → 帧 ------------------------------

def _uplink_streams(data):
    """挑出「客户端 → 服务器」的上行流：首帧解扰后是 10000~11000 的操作码。"""
    for key, stream in pcap.tcp_streams(data).items():
        if len(stream.data) < 8:
            continue
        try:
            frames = list(_codec.iter_frames(stream.data))
        except _codec.CodecError:
            continue
        if not frames:
            continue
        first = frames[0][2]
        if len(first) < 3 or first[0] not in (0, 1):
            continue
        cmd_no = int.from_bytes(first[1:3], "big")
        if 10000 <= cmd_no <= 11000:
            yield key, stream.data, frames


def login_account_mod108(login_strings):
    """从 Login 帧的 3 个 writeUTF（显示名 / 数字账号 / 会话 GUID）取 `数字账号 % 108`。

    只接受纯 ASCII 十进制；其它一律返回 None（无法解析），避免静默取错值。
    本函数只产出派生量，调用方**不得**打印账号 id 本身。
    """
    if not login_strings or len(login_strings) < 2:
        return None
    raw = login_strings[1]
    if not isinstance(raw, str) or not raw or not all("0" <= ch <= "9" for ch in raw):
        return None
    return int(raw, 10) % 108


def read_capture(path):
    """解析一份抓包：帧列表 + 业务帧 + 抓包起始时间 + 解常量用的帧下标 + 登录帧。"""
    data = open(path, "rb").read()
    start_ts = None
    for _linktype, ts, _frame in pcap.iter_packets(data):
        start_ts = ts
        break
    cap = {"path": path, "name": os.path.basename(path), "start_ts": start_ts,
           "frames": [], "business": [], "const": None, "const_fit": None,
           "login": None, "seed": None, "offset": None, "rng": None}
    for _key, stream, frames in _uplink_streams(data):
        cap["stream"] = stream
        packet_nums = [f[1] for f in frames]
        cap["packet_nums"] = packet_nums
        if len(packet_nums) >= 2:
            try:
                cap["const"], i0, i1 = _seq.solve_packet_const_detail(packet_nums)
                cap["const_fit"] = (i0, i1)
            except ValueError:
                cap["const"] = None
        for idx, (off, packet_num, payload) in enumerate(frames):
            item = {"index": idx, "off": off, "packetNum": packet_num,
                    "payload": payload, "info": None}
            try:
                item["info"] = _codec.parse_payload(payload)
            except _codec.CodecError as exc:
                item["error"] = str(exc)
            cap["frames"].append(item)
            info = item["info"]
            if info is None:
                continue
            if info["cmdNo"] == _codec.CMD_XTREQ:
                cap["business"].append(item)
            elif info["cmdNo"] == _codec.CMD_LOGIN:
                # 只在内存里留着算派生量，绝不输出
                cap["login"] = info["login"]
    if cap["packet_nums"]:
        cap["predicted_packets"] = (
            _seq.predict_packet_nums(cap["packet_nums"], cap["const"])
            if cap["const"] is not None else list(cap["packet_nums"]))
    else:
        cap["predicted_packets"] = []
    return cap


# ------------------------------ ext_seq 状态恢复 ------------------------------

def _bit_string(items):
    return "".join(str(item["info"]["seq"] & 3) for item in items)


def _seed_hit_consistent(cap, seed, offset):
    """用「已知前值」的帧再校验一次候选 (seed, 偏移)：随机位必须与观测 seq 的
    非 base 位完全一致（链首只剩低 2 位与 bit31 可判）。"""
    states = _seq.rng_stream_states(seed, offset + len(cap["business"]) + 1)
    if len(states) < offset + len(cap["business"]):
        return False
    prev_seq = {}
    for j, item in enumerate(cap["business"]):
        info = item["info"]
        r1, r2, r3 = states[offset + j]
        rand = (r3 & 3) | _seq.rng_free_bits(r1, r2, r3)
        prev = prev_seq.get(info["msgId"])
        if prev is None:
            if (info["seq"] & 0x80000003) != (rand & 0x80000003):
                return False
        else:
            base = _seq.ext_seq_base(prev, USER_ID_MOD108)
            allowed = ~_seq.to_uint32(base)
            if ((_seq.to_uint32(rand) ^ _seq.to_uint32(info["seq"]))
                    & allowed & 0xE0000003) != 0:
                return False
        prev_seq[info["msgId"]] = info["seq"]
    return True


def recover_session_seeds(captures, window_stages=SEED_WINDOW_STAGES):
    """按 packetNum 常量给抓包分组（同一会话），反解 PRNG 种子与每份抓包的调用偏移。

    种子是会话首次调用 `getMyNextSeq` 时的 Unix 秒，所以从「该会话最早抓包时间」往前
    按窗口扫描；先用小窗口（快），不唯一再放大窗口，最后用「已知前值」的帧筛候选。
    返回 {抓包名: {"seed","offset","rng","confidence"}}，只包含成功对齐的抓包；
    `confidence="low"` 表示该会话的种子是第一档窗口不唯一、靠二次筛选才定下来的。
    """
    groups = {}
    for cap in captures:
        if cap["const"] is None:
            continue
        groups.setdefault(cap["const"], []).append(cap)
    result = {}
    for const, caps in groups.items():
        if not caps:
            continue
        longest = max(caps, key=lambda c: len(c["business"]))
        target = _bit_string(longest["business"])
        if len(target) < MIN_BITS_FOR_SEED:
            continue
        earliest = min(c["start_ts"] for c in caps)
        hits = []
        confidence = "high"
        for stage, (window, calls_max) in enumerate(zip(window_stages, CALLS_MAX_STAGES)):
            hits = _seq.recover_rng_seed(target, int(earliest) - window,
                                         int(earliest) + 60, calls_max)
            if len(hits) != 1:
                if stage > 0:
                    confidence = "low"
                # 样本短时会有多个候选：用「已知前值」的帧把候选筛掉
                hits = [h for h in hits if _seed_hit_consistent(longest, h[0], h[1])]
            if len(hits) == 1:
                break
        if len(hits) != 1:
            continue
        seed, _pos = hits[0]
        total_calls = CALLS_MAX_STAGES[-1] + sum(len(c["business"]) for c in caps) + 1
        states = _seq.rng_stream_states(seed, total_calls)
        stream = "".join(str(r3 & 3) for _r1, _r2, r3 in states)
        # 第一遍：长样本（>= 20 帧）直接按子串唯一定位
        offsets = {}
        for cap in sorted(caps, key=lambda c: c["start_ts"]):
            bits = _bit_string(cap["business"])
            if not bits:
                continue
            if len(bits) >= 20:
                pos = stream.find(bits)
                if pos >= 0 and stream.find(bits, pos + 1) < 0:
                    offsets[cap["name"]] = pos
        # 第二遍：短样本用相邻长样本的偏移夹逼
        ordered = sorted(caps, key=lambda c: c["start_ts"])
        known = sorted(offsets.items(), key=lambda kv: kv[1])
        for cap in ordered:
            name = cap["name"]
            if name in offsets:
                continue
            bits = _bit_string(cap["business"])
            if not bits:
                continue
            lo = 0
            hi = len(stream) - len(bits)
            for pos_cap, pos in known:
                cap_start = [c for c in ordered if c["name"] == pos_cap][0]["start_ts"]
                if cap_start < cap["start_ts"]:
                    lo = max(lo, pos)
                else:
                    hi = min(hi, pos)
            cands = []
            start = lo
            while True:
                pos = stream.find(bits, start, hi + len(bits))
                if pos < 0 or pos > hi:
                    break
                cands.append(pos)
                start = pos + 1
            if len(cands) == 1:
                offsets[name] = cands[0]
        for cap in caps:
            if cap["name"] in offsets:
                result[cap["name"]] = {"seed": seed, "offset": offsets[cap["name"]],
                                       "rng": states, "confidence": confidence}
    return result


def annotate_predictions(capture, seed_info):
    """给每帧写上预测的 packetNum 与 ext_seq（能预测的才算）。

    同时分开记两组位：`pred_low2_ok`（低 2 位，可能参与过种子对齐）与
    `pred_high_ok`（高 3 位；链首只能判 bit31，记在 `pred_high_bits` 里表示可判位数）。
    """
    states = seed_info["rng"] if seed_info else None
    offset = seed_info["offset"] if seed_info else None
    prev_seq = {}
    for item in capture["frames"]:
        info = item.get("info")
        item["pred_seq"] = None
        item["pred_low2_ok"] = None
        item["pred_high_ok"] = None
        item["pred_high_bits"] = 0
        item["prev_known"] = False
        item["rng_index"] = None
        if info is None:
            continue
        j = None
        if states is not None:
            # 业务帧按出现顺序对应 getMyNextSeq 的调用序号
            j = offset + sum(1 for f in capture["frames"][:item["index"]]
                             if f.get("info") is not None
                             and f["info"]["cmdNo"] == _codec.CMD_XTREQ)
            item["rng_index"] = j
        if info["cmdNo"] != _codec.CMD_XTREQ:
            continue
        mid = info["msgId"]
        prev = prev_seq.get(mid)
        item["prev_known"] = prev is not None
        if states is not None and j is not None and j < len(states):
            r1, r2, r3 = states[j]
            item["rand_bits"] = (r3 & 3) | _seq.rng_free_bits(r1, r2, r3)
            if prev is None:
                # 链首：前值不可见 → base 高 2 位也未知，只能判 bit31（base 的 bit31 恒 0）
                # 与低 2 位（base 的低 2 位恒 0）
                item["pred_low2_ok"] = (info["seq"] & 3) == (item["rand_bits"] & 3)
                item["pred_high_ok"] = (info["seq"] & 0x80000000) == \
                    (item["rand_bits"] & 0x80000000)
                item["pred_high_bits"] = 1
            else:
                item["pred_seq"] = _seq.predict_ext_seq(prev, USER_ID_MOD108, (r1, r2, r3))
                diff = _seq.to_uint32(info["seq"]) ^ _seq.to_uint32(item["pred_seq"])
                item["pred_low2_ok"] = (diff & 3) == 0
                item["pred_high_ok"] = (diff & 0xE0000000) == 0
                item["pred_high_bits"] = 3
        prev_seq[mid] = info["seq"] if item["pred_seq"] is None else item["pred_seq"]


# ------------------------------ 126_1 整帧逐字节重建 ------------------------------
#
# 口径（B 节）：阵容描述从**该帧自己的参数明文**反解（`parse_126_1_fields`），
# 会话状态（packetNum / ext_seq / roomId）按 seq.py 的规则从抓包恢复/递推，
# 成员顺序取**同会话样板帧**（`member_order.order_from_real`）。
# 逐字节对账的是**整帧**：长度头 + packetNum + 扰码后的 payload。

TRIAL_CMD = _trial.CMD_TRIAL_FIGHT


def _first_diff(built, original):
    """首个不一致字节偏移；完全一致返回 -1。"""
    n = min(len(built), len(original))
    for i in range(n):
        if built[i] != original[i]:
            return i
    return -1 if len(built) == len(original) else n


def _trial_frames(cap):
    return [it for it in cap["frames"]
            if it.get("info") and it["info"]["cmdNo"] == _codec.CMD_XTREQ
            and it["info"]["cmd"] == TRIAL_CMD]


def trial_rebuild_rows(cap, seed_info):
    """对一份抓包里的全部 `126_1` 帧做整帧重建，返回逐帧结果。"""
    items = _trial_frames(cap)
    if not items:
        return []
    specs = {}
    for it in items:
        try:
            specs[it["index"]] = _member_order.order_from_real(
                it["info"]["params_plain"], source=cap["name"])
        except _member_order.MemberOrderError:
            specs[it["index"]] = None
    first_spec = specs.get(items[0]["index"])
    states = seed_info["rng"] if seed_info else None
    const_fit = set(cap["const_fit"] or ())
    rows = []
    for it in items:
        info = it["info"]
        # ---- packetNum：会话常量递推（首帧/参与拟合的帧只能是状态）----
        pkt = cap["predicted_packets"][it["index"]] \
            if it["index"] < len(cap["predicted_packets"]) else it["packetNum"]
        if it["index"] == 0:
            pkt_src = "抓包起点（初始状态）"
        elif it["index"] in const_fit:
            pkt_src = "参与解会话常量的帧"
        else:
            pkt_src = "由会话常量递推"
        # ---- ext_seq：种子 + 前值预测；链首前值不可见时退回帧内观测 ----
        seq_value = info["seq"]
        seq_src = "帧内观测（该 msgId 链首，前值在抓包开始前）"
        if it.get("pred_seq") is not None:
            seq_value = it["pred_seq"]
            seq_src = "由 PRNG 种子 + 前值预测"
        elif states is not None and it.get("rng_index") is not None:
            j = it["rng_index"]
            if j < len(states):
                r1, r2, r3 = states[j]
                pred0 = _seq.predict_ext_seq(0, USER_ID_MOD108, (r1, r2, r3))
                if pred0 == info["seq"]:
                    seq_value = pred0
                    seq_src = "链首（prev=0）由 PRNG 种子预测"
        params = _amf3.decode(info["params_plain"])[0].to_python()
        lineup = _trial.parse_126_1_fields(params)
        # ---- 原始整帧 ----
        need = int.from_bytes(cap["stream"][it["off"]:it["off"] + 4], "big")
        original = cap["stream"][it["off"]:it["off"] + 4 + need]
        row = {"cap": cap["name"], "index": it["index"],
               "frame_len": len(original), "payload_len": len(it["payload"]),
               "pkt": pkt, "pkt_src": pkt_src,
               "seq": seq_value, "seq_src": seq_src,
               "room": info["roomId"], "results": {}}
        variants = [("own", specs.get(it["index"]), "自身样板帧")]
        if first_spec is not None and it["index"] != items[0]["index"]:
            variants.append(("shared", first_spec, "同抓包第一条样板（留一）"))
        variants.append(("default", None, "默认顺序（对照）"))
        for key, spec, label in variants:
            if spec is None and key == "own":
                row["results"][key] = {"error": "样板帧顺序提取失败"}
                continue
            try:
                built = _trial.build_frame(
                    lineup, _trial.SessionState(pkt, seq_value, info["roomId"]),
                    order=spec)
            except _trial.TrialRequestError as exc:
                row["results"][key] = {"error": str(exc)}
                continue
            row["results"][key] = {"label": label, "ok": built == original,
                                   "diff": _first_diff(built, original),
                                   "len": len(built)}
        rows.append(row)
    return rows


def trial_rebuild_report(rows):
    """打印 `126_1` 整帧重建的对账结果（供 main 用）。"""
    print("【126_1 逐字节构造】阵容描述由 parse_126_1_fields 反解；会话状态按 seq.py 恢复/递推；"
          "成员顺序取同会话样板帧")
    if not rows:
        print("  本批抓包里没有 126_1，跳过")
        return
    for row in rows:
        line = "  %s 帧#%-3d 整帧=%-5d 字节（payload %-4d）" % (
            row["cap"], row["index"], row["frame_len"], row["payload_len"])
        parts = []
        for key in ("own", "shared", "default"):
            result = row["results"].get(key)
            if result is None:
                continue
            if "error" in result:
                parts.append("%s：重建失败（%s）" % (result.get("label", key),
                                                result["error"]))
            else:
                parts.append("%s：%s" % (result["label"],
                                         "逐字节一致" if result["ok"] else "不一致"))
        print(line + "｜" + "；".join(parts))
    own_ok = sum(1 for r in rows if r["results"].get("own", {}).get("ok"))
    shared_rows = [r for r in rows if "shared" in r["results"]]
    shared_ok = sum(1 for r in shared_rows if r["results"]["shared"].get("ok"))
    default_ok = sum(1 for r in rows if r["results"].get("default", {}).get("ok"))
    print("  自身样板帧重建逐字节=%d/%d；同抓包首帧样板（留一）=%d/%d；默认顺序（对照）=%d/%d"
          % (own_ok, len(rows), shared_ok, len(shared_rows), default_ok, len(rows)))
    pkt_src = {}
    seq_src = {}
    for row in rows:
        pkt_src[row["pkt_src"]] = pkt_src.get(row["pkt_src"], 0) + 1
        seq_src[row["seq_src"]] = seq_src.get(row["seq_src"], 0) + 1
    print("  会话状态来源：packetNum %s；ext_seq %s"
          % ("、".join("%s %d 帧" % (k, v) for k, v in sorted(pkt_src.items())),
             "、".join("%s %d 帧" % (k, v) for k, v in sorted(seq_src.items()))))
    for row in rows:
        for key in ("own", "shared"):
            result = row["results"].get(key)
            if result and not result.get("ok") and "error" not in result:
                print("    ! %s 帧#%d %s 首个差异偏移=%d"
                      % (row["cap"], row["index"], key, result["diff"]))


# ------------------------------ 主流程 ------------------------------

def _empty_stat():
    return {
        "files": 0, "frames": 0, "xtreq": 0, "login": 0, "other": 0, "bad": 0,
        # 递推复现
        "packet_ok": 0, "packet_total": 0,
        "low2_ok": 0, "low2_total": 0,
        "seq_exact_ok": 0, "seq_exact_total": 0, "chain_head": 0,
        "rebuild_ok": 0, "rebuild_total": 0, "frame_ok": 0,
        "seed_ok": 0,
        # 留出验证
        "packet_held_ok": 0, "packet_held_total": 0,
        "high_ok": 0, "high_total": 0, "high_bits": 0, "high_expected": 0.0,
        "high_lowconf_ok": 0, "high_lowconf_total": 0,
        # 从纯 dict 构造
        "dict_total": 0, "dict_default_ok": 0, "dict_order_ok": 0,
        "ext_pos": {},
        # 126_1 整帧逐字节重建
        "trial_rows": [],
    }


def check(captures):
    stat = _empty_stat()
    problems = []
    per_cap = {}
    order_variants = {}      # 命令 → {成员顺序元组: 次数}
    low_conf_names = set()   # 种子的唯一性靠二次筛选才定下来的抓包（可信度最低）
    seed_info = recover_session_seeds(captures)
    for cap in captures:
        stat["files"] += 1
        cap_stat = {"frames": 0, "xtreq": 0, "packet_ok": 0, "packet_total": 0,
                    "low2_ok": 0, "low2_total": 0, "seq_ok": 0, "seq_total": 0,
                    "chain_head": 0, "rebuild_ok": 0, "rebuild_total": 0,
                    "seed": cap["name"] in seed_info}
        per_cap[cap["name"]] = cap_stat
        info_seed = seed_info.get(cap["name"])
        low_confidence = bool(info_seed and info_seed.get("confidence") == "low")
        if low_confidence:
            low_conf_names.add(cap["name"])
        if info_seed is not None:
            stat["seed_ok"] += 1
        annotate_predictions(cap, info_seed)
        # 126_1：整帧逐字节重建（需要上面 annotate 写好的 pred_seq/rng_index）
        stat["trial_rows"].extend(trial_rebuild_rows(cap, info_seed))
        # ---- packetNum：递推复现 + 留出验证 ----
        fit = set(cap["const_fit"] or ())
        for idx in range(1, len(cap["packet_nums"])):
            stat["packet_total"] += 1
            cap_stat["packet_total"] += 1
            hit = cap["predicted_packets"][idx] == cap["packet_nums"][idx]
            if hit:
                stat["packet_ok"] += 1
                cap_stat["packet_ok"] += 1
            else:
                problems.append((cap["name"], "packetNum", idx, "", -1))
            if idx not in fit:
                stat["packet_held_total"] += 1
                if hit:
                    stat["packet_held_ok"] += 1
        # ---- 逐帧 ----
        for item in cap["frames"]:
            stat["frames"] += 1
            cap_stat["frames"] += 1
            info = item.get("info")
            if info is None:
                stat["bad"] += 1
                problems.append((cap["name"], "payload", item["index"],
                                 item.get("error", ""), -1))
                continue
            if info["cmdNo"] == _codec.CMD_XTREQ:
                stat["xtreq"] += 1
                cap_stat["xtreq"] += 1
                if item["pred_low2_ok"] is not None:
                    stat["low2_total"] += 1
                    cap_stat["low2_total"] += 1
                    if item["pred_low2_ok"]:
                        stat["low2_ok"] += 1
                        cap_stat["low2_ok"] += 1
                    else:
                        problems.append((cap["name"], "ext_seq(低2位)",
                                         item["index"], info["cmd"], -1))
                if item["pred_high_ok"] is not None:
                    stat["high_total"] += 1
                    stat["high_bits"] += item["pred_high_bits"]
                    # 随机期望：判 3 位的一帧命中概率 1/8，只判 bit31 的 1/2
                    stat["high_expected"] += 2.0 ** (-item["pred_high_bits"])
                    if low_confidence:
                        stat["high_lowconf_total"] += 1
                    if item["pred_high_ok"]:
                        stat["high_ok"] += 1
                        if low_confidence:
                            stat["high_lowconf_ok"] += 1
                    else:
                        problems.append((cap["name"], "ext_seq(高3位)",
                                         item["index"], info["cmd"], -1))
                if item["pred_seq"] is not None:
                    stat["seq_exact_total"] += 1
                    cap_stat["seq_total"] += 1
                    if item["pred_seq"] == info["seq"]:
                        stat["seq_exact_ok"] += 1
                        cap_stat["seq_ok"] += 1
                    else:
                        problems.append((cap["name"], "ext_seq(整值)",
                                         item["index"], info["cmd"], -1))
                else:
                    stat["chain_head"] += 1
                    cap_stat["chain_head"] += 1
                # (a) 原结构回写
                seq_used = item["pred_seq"] if item["pred_seq"] is not None else info["seq"]
                ok, diff = _codec.built_payload_matches(
                    item["payload"], info["msgId"], info["cmd"], seq_used,
                    info["params_plain"], room_id=info["roomId"])
                # (b) 从纯 dict 构造：默认顺序 vs 真实顺序（seq 用观测值，隔离编码差异）
                params_dict = _amf3.decode(info["params_plain"])[0].to_python()
                real_order = _codec.member_order(info["params_plain"])
                stat["ext_pos"][real_order.index(":ext_seq;")] = \
                    stat["ext_pos"].get(real_order.index(":ext_seq;"), 0) + 1
                order_variants.setdefault(info["cmd"], {})
                key = tuple(real_order)
                order_variants[info["cmd"]][key] = \
                    order_variants[info["cmd"]].get(key, 0) + 1
                stat["dict_total"] += 1
                try:
                    # 默认口径：dict 里去掉 ":ext_seq;"，让 codec 按默认规则把它补到第一位
                    params_default = dict((k, v) for k, v in params_dict.items()
                                          if k != ":ext_seq;")
                    built_default = _codec.build_xt_request(
                        info["msgId"], info["cmd"], params_default, info["seq"],
                        room_id=info["roomId"])
                    built_ordered = _codec.build_xt_request(
                        info["msgId"], info["cmd"], params_dict, info["seq"],
                        room_id=info["roomId"], order=real_order)
                except _codec.CodecError as exc:
                    problems.append((cap["name"], "dict 构造", item["index"],
                                     info["cmd"], str(exc)))
                else:
                    if built_default == item["payload"]:
                        stat["dict_default_ok"] += 1
                    if built_ordered == item["payload"]:
                        stat["dict_order_ok"] += 1
            elif info["cmdNo"] == _codec.CMD_LOGIN:
                stat["login"] += 1
                body = b"".join(_codec.utf_write(s) for s in info["login"])
                rebuilt = (bytes([info["msgType"]])
                           + int(info["cmdNo"]).to_bytes(2, "big")
                           + int(info["roomId"]).to_bytes(4, "big", signed=True)
                           + body)
                ok = rebuilt == item["payload"]
                diff = -1
            else:
                stat["other"] += 1
                continue
            stat["rebuild_total"] += 1
            cap_stat["rebuild_total"] += 1
            if ok:
                stat["rebuild_ok"] += 1
                cap_stat["rebuild_ok"] += 1
            else:
                problems.append((cap["name"], "原结构回写", item["index"],
                                 info.get("cmd", ""), diff))
            pred_pkt = cap["predicted_packets"][item["index"]] \
                if item["index"] < len(cap["predicted_packets"]) else item["packetNum"]
            end = item["off"] + 8 + len(item["payload"])
            if _codec.encode_frame(pred_pkt, item["payload"]) == cap["stream"][item["off"]:end]:
                stat["frame_ok"] += 1
            else:
                problems.append((cap["name"], "整帧重建", item["index"],
                                 info.get("cmd", ""), -1))
    return stat, problems, per_cap, order_variants, low_conf_names


def check_login_accounts(captures):
    """内存里核对登录帧数字账号：返回 (一致, 不一致, 无法解析, 无登录帧, 不一致的抓包名)。"""
    same = diff = unparsed = missing = 0
    diff_names = []
    for cap in captures:
        if cap["login"] is None:
            missing += 1
            continue
        mod = login_account_mod108(cap["login"])
        if mod is None:
            unparsed += 1
        elif mod == USER_ID_MOD108:
            same += 1
        else:
            diff += 1
            diff_names.append(cap["name"])
    return same, diff, unparsed, missing, diff_names


def _order_examples(order_variants, limit=3):
    """找出「同一命令、同一键集合、多种成员顺序」的例子（只给命令名与成员名，不给值）。

    键集合不同（如 1009_1 有时多一个 ci）不算顺序问题，按键集合分组后只取有两种以上顺序的组。
    """
    out = []
    for cmd in sorted(order_variants):
        groups = {}
        for order, count in order_variants[cmd].items():
            groups.setdefault(frozenset(order), {})[order] = count
        for variants in groups.values():
            if len(variants) < 2:
                continue
            parts = []
            for order, count in sorted(variants.items(), key=lambda kv: (-kv[1], kv[0])):
                parts.append("(%s) ×%d" % (", ".join(order), count))
            out.append("%s: %s" % (cmd, " / ".join(parts)))
            if len(out) >= limit:
                return out
    return out


def main(argv):
    patterns = [a for a in argv if not a.startswith("--")]
    if not patterns:
        main_root = os.path.dirname(os.path.dirname(ROOT))
        patterns = [os.path.join(ROOT, "capture", "*.pcapng")]
        if not glob.glob(patterns[0]):
            patterns = [os.path.join(main_root, "capture", "*.pcapng")]
    files = []
    for pattern in patterns:
        files.extend(sorted(glob.glob(pattern)))
    if not files:
        sys.stderr.write("没有找到抓包文件：%s\n" % ", ".join(patterns))
        return 2
    captures = [read_capture(path) for path in files]
    stat, problems, per_cap, order_variants, low_conf_names = check(captures)
    for cap in captures:
        cs = per_cap[cap["name"]]
        print("%-34s 上行帧=%-4d 业务请求=%-4d packetNum递推=%-4d/%-4d "
              "ext_seq低2位=%-4d/%-4d 原结构回写=%-4d/%-4d"
              % (cap["name"], cs["frames"], cs["xtreq"],
                 cs["packet_ok"], cs["packet_total"],
                 cs["low2_ok"], cs["low2_total"],
                 cs["rebuild_ok"], cs["rebuild_total"]))
    print("-" * 108)
    print("【递推复现】会话常量、PRNG 种子均取自本批被验证的抓包，不是独立预测")
    print("  packetNum 递推=%d/%d | ext_seq 低2位（种子对齐用）=%d/%d | ext_seq 整值=%d/%d（链首前值不可见 %d）"
          % (stat["packet_ok"], stat["packet_total"],
             stat["low2_ok"], stat["low2_total"],
             stat["seq_exact_ok"], stat["seq_exact_total"], stat["chain_head"]))
    print("  原结构回写逐字节=%d/%d | 整帧=%d/%d | 恢复 PRNG 种子的抓包=%d/%d"
          % (stat["rebuild_ok"], stat["rebuild_total"], stat["frame_ok"],
             stat["rebuild_total"], stat["seed_ok"], stat["files"]))
    print("【留出验证】扣掉参与拟合的帧后的独立命中")
    print("  packetNum 留出（扣掉参与解会话常量的帧，每份 1～2 帧）=%d/%d"
          % (stat["packet_held_ok"], stat["packet_held_total"]))
    print("  ext_seq 高3位（未用于种子对齐）=%d/%d（可判位数合计 %d）"
          % (stat["high_ok"], stat["high_total"], stat["high_bits"]))
    print("  随机期望：若每帧都判 3 位约 %.1f；按实际可判位数（链首只判 bit31）约 %.1f"
          % (stat["high_total"] / 8.0, stat["high_expected"]))
    if stat["high_lowconf_total"]:
        low_ok = stat["high_ok"] - stat["high_lowconf_ok"]
        low_total = stat["high_total"] - stat["high_lowconf_total"]
        print("  低可信度种子（第一档窗口不唯一、靠二次筛选定下来）的抓包：%s，共 %d 帧"
              % (", ".join(sorted(low_conf_names)), stat["high_lowconf_total"]))
        print("  扣除它之后=%d/%d" % (low_ok, low_total))
    print("【从纯 dict 构造】参数从解出的 dict 重编（seq 用观测值，隔离编码差异）")
    print("  默认口径（dict 去掉 :ext_seq; 后由 codec 补第一位）=%d/%d；真实成员顺序=%d/%d"
          % (stat["dict_default_ok"], stat["dict_total"],
             stat["dict_order_ok"], stat["dict_total"]))
    pos = stat["ext_pos"]
    outside = stat["dict_total"] - pos.get(0, 0)
    print("  :ext_seq; 不在第一位的帧=%d（第2位 %d、第3位 %d）；唯一差异来源是成员顺序"
          % (outside, pos.get(1, 0), pos.get(2, 0)))
    examples = _order_examples(order_variants)
    if examples:
        print("  同一命令多种顺序的例子（只列命令名与成员名）：")
        for line in examples:
            print("    %s" % line)
    trial_rebuild_report(stat["trial_rows"])
    same, diff, unparsed, missing, diff_names = check_login_accounts(captures)
    print("【登录账号核对】账号 id 只在内存里取模 108，不打印")
    print("  一致 %d 份 / 不一致 %d 份 / 无法解析 %d 份 / 无登录帧 %d 份"
          % (same, diff, unparsed, missing))
    if diff_names:
        print("  不一致的抓包：%s（常量 USER_ID_MOD108 未改动）" % ", ".join(diff_names))
    for item in problems[:10]:
        print("    ! %s %s 帧#%d %s 首个差异偏移=%s"
              % (item[0], item[1], item[2], item[3], item[4]))
    if len(problems) > 10:
        print("    ... 另有 %d 条不一致" % (len(problems) - 10))
    print("帧级不一致=%d（登录账号核对的不一致另见上一组，未改常量）" % len(problems))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
