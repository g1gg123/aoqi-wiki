"""出手顺序：双方各一条常规行动队列，按回合交替（战报 seqa/seqb 所示结构，规则待验证）。"""


def side_order(units, rule):
    """units：一方可出手单位（有 uid/slot/speed 属性）。返回 uid 列表。"""
    if rule == "speed":
        key = lambda u: (-(u.speed or 0), u.slot, u.uid)
    else:
        key = lambda u: (u.slot, u.uid)
    return [u.uid for u in sorted(units, key=key)]


def first_side(speed_sum, rule, challenger):
    """speed_sum：{阵营: 全员速度}。相等时挑战方先手。"""
    if rule == "challenger":
        return challenger
    a, b = speed_sum.get(0, 0), speed_sum.get(1, 0)
    if a == b:
        return challenger
    return 0 if a > b else 1


def queue_members(units):
    """可进入常规队列的单位：存活且不是神使（战报中同格的神使不进队列，待验证）、不是异灵（只靠[异灵超杀]出手，规格第二节）。
    克隆体是普通单位，在常规队列里正常出手。"""
    return [u for u in units if u.alive and (u.spec.get("relation") or {}).get("kind") not in ("神使", "异灵")]


class TurnQueue(object):
    """双方的常规行动队列。turns 是每方累计回合序号，跨大回合不清零（与战报 pr 同义）。"""

    def __init__(self):
        self.queues = {0: [], 1: []}
        self.turns = {0: 0, 1: 0}
        self.last_side = None
        self.first = 0
        # 立即开始的额外完整回合 [(阵营, uid, advance)]，先进先出。
        # advance 为 False 时该回合**不推进交替指针**（[抢占先机] 的额外回合：战报 f21-e14-e15
        # 记录 9/10 实证「队 0 的抢占先机额外回合」后面紧跟的仍是队 0 的常规回合）。
        self.immediate = []
        self.forced = None       # 下一个非立即完整回合强制归该方
        self.extra = False       # 最近一次 take_turn 是否为额外完整回合

    def start_round(self, units, rule, first):
        """大回合开始：每方按 rule 建队；first 为先手方。"""
        self.queues = {t: side_order([u for u in units if u.team == t], rule) for t in (0, 1)}
        self.first, self.last_side = first, None
        self.immediate = []
        self.forced = None

    def append(self, side, uid):
        """大回合末的额外完整回合：追加到该方队尾。"""
        self.queues[side].append(uid)

    def push_front(self, side, uid):
        """大回合初的额外完整回合：插到该方队首。"""
        self.queues[side].insert(0, uid)

    def grant_now(self, side, uid, advance=True):
        """立即开始的额外完整回合（通灵、敕令）：优先于常规队列。

        advance=False 只用于 [抢占先机]：该额外回合不把交替指针交给该方，之后仍按原来的
        last_side 交替。其余立即回合（通灵「然后立刻出手1次」、敕令等）保持 advance=True。
        依据：95 场 40 条可判定样本里，[抢占先机] 16 同方 / 4 换方（不推进更优），
        通灵立即回合 3 同方 / 5 换方（推进更优），大回合末额外回合 0 同方 / 2 换方（推进正确）。
        """
        self.immediate.append((side, uid, bool(advance)))

    def next_side(self):
        """下一个回合属于哪一方：立即回合优先，其次强制回合；否则先手方开始轮流，一方队列空时另一方继续；都空返回 None。"""
        if self.immediate:
            return self.immediate[0][0]
        if self.forced is not None and self.queues[self.forced]:
            return self.forced
        if self.last_side is None:
            order = (self.first, 1 - self.first)
        else:
            order = (1 - self.last_side, self.last_side)
        for side in order:
            if self.queues[side]:
                return side
        return None

    def take_turn(self):
        """开始下一个回合：该方回合序号加 1。返回 (阵营, uid)，没有回合时返回 (None, None)。"""
        if self.immediate:
            side, uid, advance = self.immediate.pop(0)
            self.turns[side] += 1
            if advance:
                self.last_side = side
            self.extra = True
            return side, uid
        self.extra = False
        if self.forced is not None and not self.queues[self.forced]:
            self.forced = None
        side = self.next_side()
        if side is None:
            return None, None
        if side == self.forced:
            self.forced = None
        self.turns[side] += 1
        self.last_side = side
        return side, self.queues[side].pop(0)

    def remove(self, uid):
        for q in self.queues.values():
            while uid in q:
                q.remove(uid)
        self.immediate = [x for x in self.immediate if x[1] != uid]   # 三元组按 uid 位过滤

    def snapshot(self, include_immediate=False):
        """常规队列快照。

        include_immediate 为真时把「立即开始的额外完整回合」按执行顺序并入该方队首：战报的
        seqa/seqb 会把[抢占先机]的额外回合也写在该方队列首位（E 系列第 2 轮 e10-b #17、
        e11-a #18、e11-b #17、e5 #34、e8 #24、恶 #17 的队列初始化对照），所以和战报比队列时
        要把立即回合算进去；引擎的实际出手仍按 `immediate` 在常规队列之前执行。
        """
        out = {t: list(q) for t, q in self.queues.items()}
        if include_immediate:
            for side, uid, _advance in reversed(self.immediate):
                out.setdefault(side, []).insert(0, uid)
        return out

    def restore(self, queues, last_side):
        """按给定快照设置队列（重放同步用）。"""
        self.queues = {t: list(queues.get(t) or []) for t in (0, 1)}
        self.last_side = last_side
