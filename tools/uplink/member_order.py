# -*- coding: utf-8 -*-
"""成员顺序规格：从真实帧提取、在构造时套用（只离线，不联网、不发包）。

## 为什么需要它

`tools/uplink/trial_request.py` 造出来的 `126_1` 参数语义正确，但与真实抓包**字节不同**：
AMF3 动态对象（`{}` 这种匿名动态对象）的成员写出顺序既不是客户端代码的 `setProperty` 写入顺序，
也不是「键集合 + 对象内容」的纯函数。抓包实证（12 份 pcapng、626 条业务帧、5 个会话）：

* **同一会话内稳定**：每个 `(命令, 键集合)` 在所有帧里只有一种成员顺序（128/128 组合无例外，
  会话 S444 有 109 个组合、144 帧）；
* **跨会话会变**：`12_0` 的 `{array, :ext_seq;}` 在会话 S403 是 `(':ext_seq;', 'array')`、
  在会话 S444 是 `('array', ':ext_seq;')`，两者的 `array` 值都是 `[24748, 1]`（内容相同、顺序不同）；
* 与插入顺序、值类型、对象在数组里的位置都无关（证据见 `evidence.py order` 与报告）。

所以**不能**离线从「阵容描述」算出顺序。本模块给出工程上的兜底，把人工负担压到
「给一条**同一会话**的样板帧」：`order_from_real(样板帧)` 提取一份 `OrderSpec`，
构造时套用即可逐字节一致（报告里 2/2 帧实测）。

若顺序确实无法复算又没给规格，构造器应当**报错**（`MemberOrderUnavailable`），
绝不静默用默认顺序产出「看起来成功、其实字节不同」的帧。
"""
try:
    from . import amf3 as _amf3
except ImportError:                     # 直接当脚本跑时
    import amf3 as _amf3

#: 顶层对象里由 `codec` 注入的成员名（不属于任何一侧阵容）
EXT_SEQ = ":ext_seq;"


class MemberOrderError(ValueError):
    """成员顺序规格错误（中文原因）。"""


class MemberOrderConflict(MemberOrderError):
    """同一键集合在样板里出现了两种及以上的顺序，单份规格表达不了。"""


class MemberOrderUnavailable(MemberOrderError):
    """规格里没有这个键集合的顺序（样板帧没覆盖到）。"""


# ------------------------------ 规格 ------------------------------

class OrderSpec(object):
    """一份「键集合 → 成员顺序」的规格，外加顶层顺序。

    只依赖**键集合**（`frozenset`）：同一会话内同一键集合只有一种顺序，所以一份样板帧
    里出现过的键集合都能覆盖；样板没覆盖到的键集合一律报 `MemberOrderUnavailable`
    （不会退回默认顺序，避免静默产出字节不同的帧）。
    """

    def __init__(self, orders=None, top=None, source=None):
        # orders: {frozenset(键名): (键名, …)}
        self._orders = {}
        for keys, order in (orders or {}).items():
            self._add(keys, order)
        self._top = tuple(top) if top is not None else None
        #: 规格来源的自由文本（只用于报错/报告，不参与比较）
        self.source = source

    # ---- 构造 ----

    @classmethod
    def from_orders(cls, orders, top=None, source=None):
        """从「键集合或键名列表 → 顺序」的普通 dict 建规格（调试/合成测试用）。"""
        norm = {}
        for keys, order in orders.items():
            norm[frozenset(keys)] = tuple(order)
        return cls(norm, top=top, source=source)

    def merge(self, other):
        """把另一份规格并进来（冲突报错），返回新规格；顶层顺序以本规格为准。"""
        spec = OrderSpec(self._orders, top=self._top, source=self.source)
        for keys, order in other._orders.items():
            spec._add(keys, order)
        if spec._top is None:
            spec._top = other._top
        elif other._top is not None and tuple(other._top) != spec._top:
            raise MemberOrderConflict(
                "顶层成员顺序不一致：%r 与 %r" % (spec._top, tuple(other._top)))
        return spec

    def _add(self, keys, order):
        keys = frozenset(keys) if not isinstance(keys, frozenset) else keys
        order = tuple(order)
        if set(order) != set(keys):
            raise MemberOrderError("顺序 %r 与键集合 %r 不一致" % (order, sorted(keys)))
        old = self._orders.get(keys)
        if old is not None and old != order:
            raise MemberOrderConflict(
                "同一键集合 %s 出现两种成员顺序：%r 与 %r"
                % (sorted(keys), old, order))
        self._orders[keys] = order

    # ---- 查询 ----

    def order_of(self, keys):
        """返回该键集合的顺序；没有就报 `MemberOrderUnavailable`。"""
        keyset = frozenset(keys)
        order = self._orders.get(keyset)
        if order is None:
            raise MemberOrderUnavailable(
                "成员顺序规格里没有键集合 %s（样板帧没覆盖到）；"
                "请换一条覆盖到它的同会话样板帧，或显式给出该对象的顺序"
                % sorted(keyset))
        return order

    def has(self, keys):
        return frozenset(keys) in self._orders

    def top_order(self):
        if self._top is None:
            raise MemberOrderUnavailable("成员顺序规格里没有顶层顺序")
        return self._top

    def keysets(self):
        """返回 [(键名集合(frozenset), 顺序(tuple))]，按顺序长度、名字排序（便于报告）。"""
        return sorted(self._orders.items(),
                      key=lambda kv: (len(kv[0]), tuple(sorted(kv[0]))))

    def __eq__(self, other):
        if not isinstance(other, OrderSpec):
            return NotImplemented
        return self._orders == other._orders and self._top == other._top

    def __repr__(self):
        return "<OrderSpec top=%r keysets=%d>" % (self._top, len(self._orders))


# ------------------------------ 应用 ------------------------------

def apply_order(mapping, order, what="对象"):
    """按 `order` 重排一个 dict（键集合必须正好一致），返回新的普通 dict。"""
    if set(mapping) != set(order):
        missing = sorted(set(mapping) - set(order))
        extra = sorted(set(order) - set(mapping))
        raise MemberOrderError(
            "%s 的键与顺序不一致：顺序里缺少 %s、多出 %s"
            % (what, missing or "无", extra or "无"))
    return dict((name, mapping[name]) for name in order)


# ------------------------------ 从真实帧提取 ------------------------------

def _as_tree(value):
    """把多种「真实帧」表示统一成 AMF3 节点树。

    接受：`amf3.Node`（参数明文解出来的树）、`bytes`（参数明文）、
    `codec.parse_payload` 的返回 dict（取其 `params_plain`）。
    """
    if isinstance(value, _amf3.Node):
        return value
    if isinstance(value, dict):
        if "params_plain" not in value:
            raise MemberOrderError("dict 里没有 params_plain，无法提取成员顺序")
        value = value["params_plain"]
    if isinstance(value, (bytes, bytearray)):
        node, end = _amf3.decode(bytes(value))
        if end != len(value):
            raise MemberOrderError("参数明文有 %d 字节没消费掉"
                                   % (len(value) - end))
        return node
    raise MemberOrderError("无法从 %r 提取成员顺序（只接受 Node / bytes / params_plain dict）"
                           % (type(value).__name__,))


def _walk_objects(node, path, out):
    """递归收集所有动态对象的实际成员顺序（含嵌套对象与数组里的对象）。"""
    if node.kind in ("object", "object_traitref"):
        order = tuple(node.key_names)
        if order:
            out.append((path, order))
        for i, (_slot, val) in enumerate(node.items):
            _walk_objects(val, path + "." + node.key_names[i], out)
    elif node.kind == "array":
        for i, val in enumerate(node.items):
            _walk_objects(val, path + "[%d]" % i, out)


def order_from_real(value, source=None):
    """从一条真实帧提取成员顺序规格。

    `value`：参数明文 `bytes`、AMF3 节点树，或 `codec.parse_payload` 的返回 dict。
    顶层对象的成员顺序记为 `OrderSpec.top_order()`，其余每个动态对象的
    「键集合 → 实际顺序」都记进规格；同一键集合出现两种顺序时报
    `MemberOrderConflict`（单份规格无法表达，需要退到逐帧显式 order）。
    """
    tree = _as_tree(value)
    if tree.kind not in ("object", "object_traitref"):
        raise MemberOrderError("参数明文不是 AMF3 动态对象，无法提取成员顺序")
    found = []
    _walk_objects(tree, "$", found)
    spec = OrderSpec(top=tree.key_names, source=source)
    for path, order in found:
        try:
            spec._add(order, order)
        except MemberOrderConflict as exc:
            raise MemberOrderConflict("%s（位置 %s）" % (exc, path))
    return spec


def describe_spec(spec):
    """把规格排成便于写报告的文本行（键集合 → 顺序）。"""
    lines = []
    if spec._top is not None:
        lines.append("顶层: %s" % " | ".join(spec._top))
    for keyset, order in spec.keysets():
        lines.append("{%s} → %s" % (", ".join(sorted(keyset)), " | ".join(order)))
    return lines
