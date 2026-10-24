# -*- coding: utf-8 -*-
"""T4：上行帧编解码与业务请求构造/解析（只离线，绝不联网、不发包）。

格式（字节码依据见 `docs/research/2026-10-23-上行协议离线里程碑-报告.md`）：
    帧   = [4B 大端 N = 4 + len(payload)][4B 大端 packetNum][payload ^ packetNum 的 4 个大端字节（循环）]
    payload = [1B msgType][2B 大端 cmdNo][4B 大端 roomId] + body
      cmdNo=10016 Login : body = 3 个 writeUTF
      cmdNo=10033 XtReq : body = [2B 大端 msgId][writeUTF(cmd)] + AMF3 外层对象 {data: ByteArray(密文)}
      cmdNo=10034 XtReqB: body = 裸字节
    参数密文 = encryptByteArray(seq, AMF3(参数对象))，参数对象里必有 ":ext_seq;" 成员；
               它在真实抓包里的位置不固定（第 1/2/3 位都出现过），见 `build_xt_request(order=)`。
"""
import struct

try:                                    # 作为包导入（tests/uplink 用）
    from . import amf3 as _amf3
    from . import seq as _seq
except ImportError:                     # 直接当脚本跑（tools/uplink 在 sys.path 上）
    import amf3 as _amf3
    import seq as _seq

# 上行操作码
CMD_LOGIN = 10016
CMD_XTREQ = 10033
CMD_XTREQB = 10034

MSG_TYPE_SYSTEM = 0
MSG_TYPE_EXT = 1

# 外层 AMF3 的常量前缀：匿名动态对象 + 空类名 + 成员名 "data" + ByteArray 标记
_OUTER_PREFIX = b"\x0a\x0b\x01\x09data\x0c"
_OUTER_SUFFIX = b"\x01"


class CodecError(Exception):
    """帧/参数编解码错误。"""


# ------------------------------ 帧层 ------------------------------

def xor_ring(data, packet_num):
    """payload 与 packetNum 的 4 个大端字节按 i % 4 循环异或（同函数可逆）。"""
    key = struct.pack(">I", packet_num & 0xFFFFFFFF)
    return bytes(b ^ key[i % 4] for i, b in enumerate(data))


def encode_frame(packet_num, payload):
    """组一帧：长度字段含 4 字节 packetNum，不含自己。"""
    return struct.pack(">I", len(payload) + 4) + struct.pack(">I", packet_num & 0xFFFFFFFF) \
        + xor_ring(payload, packet_num)


def decode_frame(data, pos=0):
    """解一帧，返回 (packet_num, 明文 payload, 帧结束偏移)。"""
    if pos + 8 > len(data):
        raise CodecError("帧头不完整 @%d" % pos)
    need = struct.unpack_from(">I", data, pos)[0]
    if need < 4:
        raise CodecError("帧长字段异常 %d @%d" % (need, pos))
    end = pos + 4 + need
    if end > len(data):
        raise CodecError("帧被截断（需要 %d，实际只剩 %d）@%d" % (need, len(data) - pos - 4, pos))
    packet_num = struct.unpack_from(">I", data, pos + 4)[0]
    return packet_num, xor_ring(data[pos + 8:end], packet_num), end


def iter_frames(stream):
    """把一条上行 TCP 流切成 (帧起始偏移, packetNum, 明文 payload)。"""
    pos = 0
    while pos + 8 <= len(stream):
        packet_num, payload, end = decode_frame(stream, pos)
        yield pos, packet_num, payload
        pos = end


# ------------------------------ 参数加密 ------------------------------

def key_bytes(seq):
    """`encryptByteArray` 的 4 字节密钥：t = (seq & 0x1FFFFFFC) >> 2。"""
    t = int(seq)
    if t:
        t = (t & 0x1FFFFFFC) >> 2
    else:
        t = 0
    return bytes([(t >> 22) & 0xFF, (t >> 18) & 0xFF, (t >> 9) & 0xFF, (t >> 2) & 0xFF])


def _swap_words(x):
    """每 4 字节一组：偶数组交换 b0/b2，奇数组交换 b1/b3（自逆）。"""
    x = bytearray(x)
    for w in range(len(x) // 4):
        if w & 1:
            x[w * 4 + 1], x[w * 4 + 3] = x[w * 4 + 3], x[w * 4 + 1]
        else:
            x[w * 4 + 0], x[w * 4 + 2] = x[w * 4 + 2], x[w * 4 + 0]
    return bytes(x)


def encrypt_params(seq, plain):
    """`encryptByteArray(seq, 明文)`：先逐字节异或，再按 4 字节字交换。"""
    kb = key_bytes(seq)
    xored = bytes(b ^ kb[i % 4] for i, b in enumerate(plain))
    return _swap_words(xored)


def decrypt_params(seq, cipher):
    """解密：先反交换，再异或。"""
    kb = key_bytes(seq)
    unswapped = _swap_words(cipher)
    return bytes(b ^ kb[i % 4] for i, b in enumerate(unswapped))


def find_params_seq(cipher):
    """自洽反解 seq：明文前 3 字节恒为 0a 0b 01，只剩第 4 个密钥字节未知。

    返回 (seq, 明文)；解不出返回 (None, None)。
    """
    unswapped = _swap_words(cipher)
    if len(unswapped) < 4:
        return None, None
    k0, k1, k2 = unswapped[0] ^ 0x0A, unswapped[1] ^ 0x0B, unswapped[2] ^ 0x01
    for k3 in range(256):
        kb = bytes([k0, k1, k2, k3])
        plain = bytes(b ^ kb[i % 4] for i, b in enumerate(unswapped))
        try:
            node, end = _amf3.decode(plain)
        except _amf3.AmfError:
            continue
        if end != len(plain):
            continue
        obj = node.to_python()
        if not isinstance(obj, dict) or ":ext_seq;" not in obj:
            continue
        seq = int(obj[":ext_seq;"])
        if key_bytes(seq) == kb:
            return seq, plain
    return None, None


# ------------------------------ XtReq ------------------------------

def encode_params(params, seq, order=None, outer_seq_value=None):
    """把业务参数编码成**加密前**的 AMF3 明文（含由本函数注入的 `:ext_seq;`）。

    返回 `(plain, ordered)`：`plain` 是明文字节，`ordered` 是按实际写出顺序排好的 dict
    （`:ext_seq;` 的值已换成本次请求的值）。成员顺序规则同 `build_xt_request(order=)`。
    """
    if outer_seq_value is None:
        outer_seq_value = _seq.ext_seq_amf3_value(seq)
    if order is None:
        # 沿用 dict 的插入顺序；调用方没给 ":ext_seq;" 时才补在第一位（默认，不保证与客户端一致）
        ordered_keys = list(params.keys())
        if ":ext_seq;" not in ordered_keys:
            ordered_keys = [":ext_seq;"] + ordered_keys
    else:
        ordered_keys = list(order)
        if len(set(ordered_keys)) != len(ordered_keys):
            dup = sorted(set(k for k in ordered_keys if ordered_keys.count(k) > 1))
            raise CodecError("order 里有重复成员名：%s" % ", ".join(dup))
        if ":ext_seq;" not in ordered_keys:
            ordered_keys = [":ext_seq;"] + ordered_keys
        want = set(ordered_keys)
        have = set(params.keys()) | {":ext_seq;"}
        if want != have:
            missing = sorted(have - want)
            extra = sorted(want - have)
            raise CodecError("order 与 params 的键不一致：缺少 %s；多出 %s"
                             % (missing or "无", extra or "无"))
    ordered = dict()
    for key in ordered_keys:
        ordered[key] = outer_seq_value if key == ":ext_seq;" else params[key]
    return _amf3.encode(ordered), ordered


def build_xt_request(msg_id, cmd, params, seq, room_id=-1, outer_seq_value=None,
                     order=None):
    """构造一条 XtReq 的 payload（不含帧头）。

    params: Python dict（**不要**自带 `:ext_seq;`，带了也会被忽略、改用 seq 值）。

    成员顺序（`order`）：
      * `order=None`（默认）：沿用 `params` 的插入顺序；只有 `params` 里没有 `:ext_seq;` 时
        才把它补在**第一位**。这只是本工具的默认，**不保证与客户端一致**——真实抓包里
        `:ext_seq;` 有第 1、2、3 位三种位置（见报告「成员顺序」一节）。
      * 传了 `order`（成员名列表）：严格按它写；`order` 里没有 `:ext_seq;` 时把它放在第一位
        （同样只是默认）。
      * `order` 与 `params` 的键集合不一致、或 `order` 里有重复名，抛 `CodecError`（中文原因）。
    """
    plain, _ordered = encode_params(params, seq, order=order,
                                    outer_seq_value=outer_seq_value)
    cipher = encrypt_params(seq, plain)
    payload = (bytes([MSG_TYPE_EXT]) + struct.pack(">H", CMD_XTREQ)
               + struct.pack(">i", room_id)
               + struct.pack(">H", msg_id) + utf_write(cmd)
               + _OUTER_PREFIX + _amf3.u29_write((len(cipher) << 1) | 1) + cipher
               + _OUTER_SUFFIX)
    return payload


def member_order(plain_params):
    """读出参数明文里对象的**实际**成员名顺序（用于对齐客户端的哈希顺序）。"""
    node, end = _amf3.decode(plain_params)
    if end != len(plain_params):
        raise CodecError("参数明文有 %d 字节没消费掉" % (len(plain_params) - end))
    if node.kind not in ("object", "object_traitref"):
        raise CodecError("参数明文不是 AMF3 对象")
    return list(node.key_names)


def utf_write(s):
    """Flash `writeUTF`：2 字节大端字节数 + UTF-8。"""
    raw = s.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


def utf_read(b, pos):
    """读一个 Flash `writeUTF`（2 字节大端字节数 + UTF-8），返回 (字符串, 新偏移)。"""
    if pos + 2 > len(b):
        raise CodecError("writeUTF 长度字段越界 @%d" % pos)
    n = struct.unpack_from(">H", b, pos)[0]
    end = pos + 2 + n
    if end > len(b):
        raise CodecError("writeUTF 内容越界 @%d" % pos)
    return b[pos + 2:end].decode("utf-8", "replace"), end


def build_login_payload(zone, user_name, session_token, room_id=-1):
    """构造登录帧的 payload（不含帧头）。

    客户端 `SocketServerClient.login(zone, name, pass)` → `BinaryMsgWriter.login`
    依次写 3 个 `writeUTF`：**区服名、账号名、会话令牌**（`UserInfo.sessionId`，
    登录 HTTP 流程拿到的那串 GUID；客户端代码里这个位置叫 `password`）。
    帧格式同其它 system 消息：1B msgType(0) + 2B cmdNo(10016) + 4B roomId(-1) + 3 个 writeUTF。
    已用真实抓包的登录帧逐字节核对（重建结果与抓包一致）。
    """
    for name, value in (("区服名 zone", zone), ("账号名 user_name", user_name),
                        ("会话令牌 session_token", session_token)):
        if not isinstance(value, str) or not value:
            raise CodecError("%s 必须是非空字符串" % name)
    if isinstance(room_id, bool) or not isinstance(room_id, int):
        raise CodecError("room_id 必须是整数")
    return (bytes([MSG_TYPE_SYSTEM]) + struct.pack(">H", CMD_LOGIN)
            + struct.pack(">i", room_id)
            + utf_write(zone) + utf_write(user_name) + utf_write(session_token))


def build_xt_request_from_tree(msg_id, cmd, seq, plain_params, room_id=-1,
                               seq_node=None, tree=None):
    """用「解出的参数树」重建 XtReq：把 `:ext_seq;` 换成给定 seq 再逐字节重编码。

    返回 (payload, 明文参数)。供 verify_real 做逐字节重建。
    """
    if tree is None:
        tree, end = _amf3.decode(plain_params)
        if end != len(plain_params):
            raise CodecError("参数明文有 %d 字节没消费掉" % (len(plain_params) - end))
    _replace_member(tree, ":ext_seq;", seq_node if seq_node is not None else _make_seq_node(seq))
    plain = _amf3.encode_tree(tree)
    cipher = encrypt_params(seq, plain)
    payload = (bytes([MSG_TYPE_EXT]) + struct.pack(">H", CMD_XTREQ)
               + struct.pack(">i", room_id)
               + struct.pack(">H", msg_id) + utf_write(cmd)
               + _OUTER_PREFIX + _amf3.u29_write((len(cipher) << 1) | 1) + cipher
               + _OUTER_SUFFIX)
    return payload, plain


def _make_seq_node(seq):
    val = _seq.ext_seq_amf3_value(seq)
    if isinstance(val, float):
        return _amf3.Node("double", val)
    return _amf3.Node("int", val)


def _replace_member(node, name, new_node):
    """在对象树里就地替换某个动态成员的值；找不到返回 False。"""
    if node.kind not in ("object", "object_traitref"):
        return False
    for i, (slot, val) in enumerate(node.items):
        if slot[1] == name:
            node.items[i] = (slot, new_node)
            return True
    return False


# ------------------------------ payload 解析 ------------------------------

def parse_payload(payload):
    """解析明文 payload（不含帧头），返回字段 dict。

    返回键：msgType / cmdNo / roomId，以及 XtReq 的 msgId / cmd / params_cipher /
    params_plain / params（Node 树）/ params_obj，Login 的 login（字符串列表），
    XtReqB 的 raw。
    """
    if len(payload) < 7:
        raise CodecError("payload 不足 7 字节")
    out = {
        "msgType": payload[0],
        "cmdNo": struct.unpack_from(">H", payload, 1)[0],
        "roomId": struct.unpack_from(">i", payload, 3)[0],
    }
    pos = 7
    if out["cmdNo"] == CMD_XTREQ:
        if out["msgType"] != MSG_TYPE_EXT:
            raise CodecError("XtReq 的 msgType 应为 1，实际 %d" % out["msgType"])
        if pos + 2 > len(payload):
            raise CodecError("XtReq 缺 msgId")
        out["msgId"] = struct.unpack_from(">H", payload, pos)[0]
        pos += 2
        out["cmd"], pos = utf_read(payload, pos)
        if pos >= len(payload) or payload[pos] != 0x0A:
            raise CodecError("XtReq 外层不是 AMF3 对象 @%d" % pos)
        tree, pos = _amf3.decode(payload, pos)
        if pos != len(payload):
            raise CodecError("payload 末尾还有 %d 字节" % (len(payload) - pos))
        if tree.kind not in ("object", "object_traitref"):
            raise CodecError("XtReq 外层不是对象")
        out["params_tree"] = tree
        cipher = None
        for slot, val in tree.items:
            if slot[1] == "data" and val.kind == "byteseq":
                cipher = val.value
        if cipher is None:
            raise CodecError("XtReq 外层没有 ByteArray 成员 data")
        out["params_cipher"] = cipher
        seq, plain = find_params_seq(cipher)
        if plain is None:
            raise CodecError("参数密文自洽解密失败")
        out["seq"] = seq
        out["params_plain"] = plain
    elif out["cmdNo"] == CMD_LOGIN:
        if out["msgType"] != MSG_TYPE_SYSTEM:
            raise CodecError("Login 的 msgType 应为 0，实际 %d" % out["msgType"])
        strings = []
        for _ in range(3):
            s, pos = utf_read(payload, pos)
            strings.append(s)
        if pos != len(payload):
            raise CodecError("Login payload 末尾还有 %d 字节" % (len(payload) - pos))
        out["login"] = strings
    elif out["cmdNo"] == CMD_XTREQB:
        out["raw"] = payload[7:]
    else:
        out["body"] = payload[7:]
    return out


def built_payload_matches(payload, msg_id, cmd, seq, plain_params, room_id=-1):
    """重建一条 XtReq 的 payload 并与原始字节比较，返回 (是否一致, 首个差异偏移)。"""
    built, _ = build_xt_request_from_tree(msg_id, cmd, seq, plain_params, room_id=room_id)
    if built == payload:
        return True, -1
    n = min(len(built), len(payload))
    for i in range(n):
        if built[i] != payload[i]:
            return False, i
    return False, n


# ------------------------------ 上行流解析 ------------------------------

def parse_uplink(stream_bytes):
    """把一条上行 TCP 流解成帧列表（含 payload 字段），每项带 off/packetNum。"""
    frames = []
    for off, packet_num, payload in iter_frames(stream_bytes):
        item = {"off": off, "packetNum": packet_num, "payload": payload}
        try:
            item.update(parse_payload(payload))
        except CodecError as exc:
            item["error"] = str(exc)
        frames.append(item)
    return frames
