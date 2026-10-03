"""暴击/格挡判定。自由模式用带种子的随机数；对照模式注入战报中的判定结果。

概率为首版假设：暴击率 = 攻方暴击率 − 守方防暴率，格挡率 = 守方格挡率 − 攻方破击率，截断到 [0, 1]。
"""
import random


def _p(unit, key):
    mod = getattr(unit, "mod", None)
    extra = mod(key) if mod is not None else (getattr(unit, "flat", {}).get(key) or 0.0)
    return ((unit.panel or {}).get(key) or 0.0) + (extra or 0.0)


def _clamp(x):
    return max(0.0, min(1.0, x))


class Judge(object):
    def __init__(self, seed=0, injected=None):
        self.rng = random.Random(seed)
        self.injected = injected or {}
        self.counts = {}

    def decide(self, actor, target):
        key = (actor.uid, target.uid)
        n = self.counts.get(key, 0) + 1
        self.counts[key] = n
        forced = self.injected.get(key + (n,))
        if forced is not None:
            return {"critical": bool(forced.get("critical")), "block": bool(forced.get("block")), "injected": True}
        crit = _clamp(_p(actor, "暴击率") - _p(target, "防暴率"))
        block = _clamp(_p(target, "格挡率") - _p(actor, "破击率"))
        return {"critical": self.rng.random() < crit, "block": self.rng.random() < block, "injected": False}
