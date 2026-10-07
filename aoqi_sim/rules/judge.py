"""暴击/格挡/闪避判定。自由模式用带种子的随机数；对照模式注入战报中的判定结果。

概率为首版假设：暴击率 = 攻方暴击率 − 守方防暴率，格挡率 = 守方格挡率 − 攻方破击率，
闪避率 = 守方闪避率 − 攻方命中率 + 本次闪避率加成，均截断到 [0, 1]。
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

    def dodge_probability(self, actor, target, bonus=0.0):
        """返回本次闪避概率；属性值包含面板、单位修正通道与状态修正。"""
        return _clamp(_p(target, "闪避率") - _p(actor, "命中率") + bonus)

    def decide(self, actor, target, dodge_bonus=0.0, skip_dodge=False):
        key = (actor.uid, target.uid)
        n = self.counts.get(key, 0) + 1
        self.counts[key] = n
        forced = self.injected.get(key + (n,))
        if forced is not None:
            result = {"critical": bool(forced.get("critical")), "block": bool(forced.get("block")),
                      "injected": True}
            if "dodge" in forced or self.dodge_probability(actor, target, dodge_bonus) > 0:
                result["dodge"] = bool(forced.get("dodge")) and not skip_dodge
            return result
        dodge_probability = 0.0 if skip_dodge else self.dodge_probability(actor, target, dodge_bonus)
        if dodge_probability > 0:
            dodged = self.rng.random() < dodge_probability
            if dodged:
                return {"critical": False, "block": False, "dodge": True, "injected": False}
        else:
            dodged = False
        crit = _clamp(_p(actor, "暴击率") - _p(target, "防暴率"))
        block = _clamp(_p(target, "格挡率") - _p(actor, "破击率"))
        result = {"critical": self.rng.random() < crit, "block": self.rng.random() < block, "injected": False}
        if dodge_probability > 0:
            result["dodge"] = dodged
        return result
