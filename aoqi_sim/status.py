"""战斗中的状态：层数、可触发次数、持续时间、分类标签与免疫。"""
import copy

DURATION_UNITS = ("大回合", "出手", "完整回合", "受击")
TAGS = ("正面", "负面", "初级", "高级", "控制", "灵初")


class StatusError(ValueError):
    pass


def _pos_int(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


class Status(object):
    def __init__(self, name, source, stacks=1, max_stacks=None, charges=None, duration=None, tags=(),
                 params=None):
        if not (isinstance(name, str) and name):
            raise StatusError("状态名应为非空字符串")
        if not _pos_int(stacks):
            raise StatusError("状态 %s：层数应为正整数" % name)
        for key, v in (("层数上限", max_stacks), ("可触发次数", charges)):
            if v is not None and not _pos_int(v):
                raise StatusError("状态 %s：%s应为正整数或空值" % (name, key))
        if duration is not None:
            ok = (isinstance(duration, dict) and duration.get("unit") in DURATION_UNITS
                  and _pos_int(duration.get("left")))
            if not ok:
                raise StatusError("状态 %s：持续时间应包含计法（%s）和剩余次数（正整数）" %
                                  (name, "/".join(DURATION_UNITS)))
            duration = {"unit": duration["unit"], "left": duration["left"]}
        try:
            tags = frozenset(tags or ())
        except TypeError:
            raise StatusError("状态 %s：标签应为分类标签的集合" % name) from None
        if not tags <= set(TAGS):
            raise StatusError("状态 %s：标签只能取自 %s" % (name, "、".join(TAGS)))
        if params is not None and not isinstance(params, dict):
            raise StatusError("状态 %s：参数应为字典或空值" % name)
        self.name, self.source = name, source
        self.stacks = stacks if max_stacks is None else min(stacks, max_stacks)
        self.max_stacks, self.charges, self.duration = max_stacks, charges, duration
        self.tags, self.params = tags, copy.deepcopy(params or {})

    def to_dict(self):
        return {"name": self.name, "source": self.source, "stacks": self.stacks, "max_stacks": self.max_stacks,
                "charges": self.charges, "duration": copy.deepcopy(self.duration), "tags": sorted(self.tags),
                "params": copy.deepcopy(self.params)}


class StatusBook(object):
    """全部单位的状态表，同名状态每个单位只有一份。"""

    def __init__(self):
        self._by_unit = {}

    def _list(self, uid):
        return self._by_unit.setdefault(uid, [])

    def get(self, uid, name):
        for s in self._by_unit.get(uid, ()):
            if s.name == name:
                return s
        return None

    def has(self, uid, name):
        return self.get(uid, name) is not None

    def stacks(self, uid, name):
        s = self.get(uid, name)
        return s.stacks if s else 0

    def all(self, uid):
        return list(self._by_unit.get(uid, ()))

    def names(self, uid):
        return [s.name for s in self._by_unit.get(uid, ())]

    def _immune_by(self, uid, status):
        for s in self._by_unit.get(uid, ()):
            for group in s.params.get("immune_tags") or ():
                if group and set(group) <= status.tags:
                    return s.name
        return None

    def add(self, uid, status):
        rule = self._immune_by(uid, status)
        if rule is not None:
            return "immune", rule
        old = self.get(uid, status.name)
        if old is None:
            self._list(uid).append(copy.deepcopy(status))
            return "added", status.name
        cap = status.max_stacks if status.max_stacks is not None else old.max_stacks
        old.max_stacks = cap
        old.stacks = old.stacks + status.stacks if cap is None else min(cap, old.stacks + status.stacks)
        old.charges = None if old.charges is None or status.charges is None else old.charges + status.charges
        if old.duration is None or status.duration is None:
            old.duration = None
        elif old.duration["unit"] == status.duration["unit"]:
            old.duration["left"] = max(old.duration["left"], status.duration["left"])
        else:
            old.duration = dict(status.duration)
        old.params.update(copy.deepcopy(status.params))
        return "stacked", status.name

    def consume(self, uid, name, n=1):
        s = self.get(uid, name)
        if s is None or s.charges is None:
            return False
        s.charges -= n
        if s.charges <= 0:
            self.remove(uid, name)
            return True
        return False

    def remove(self, uid, name):
        s = self.get(uid, name)
        if s is not None:
            self._by_unit[uid].remove(s)
        return s

    def tick(self, uid, unit):
        expired = []
        for s in list(self._by_unit.get(uid, ())):
            if s.duration is None or s.duration["unit"] != unit:
                continue
            s.duration["left"] -= 1
            if s.duration["left"] <= 0:
                self._by_unit[uid].remove(s)
                expired.append(s.name)
        return expired

    def clear(self, uid):
        self._by_unit.pop(uid, None)
