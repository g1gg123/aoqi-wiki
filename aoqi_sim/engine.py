"""通用对战引擎（骨架）：固定主循环 + 时机钩子 + 插件积木。

流程：开战 → 大回合（大回合开始 → 双方按常规队列轮流出手 → 大回合结束）→ 胜负。
具体规则由 aoqi_sim.rules 中的可替换模块决定，多数仍待研究，见 RULE_STATUS。
"""
import math
from collections import defaultdict

from .damage import KINDS, attack_kind
from .effects import NEEDS_TARGET, apply_effect
from .initial import BASE_VIGOUR
from .model import STATS, InputError, normalize_input
from .plugins import matches, select
from .rules import RULE_STATUS, merge_rules
from .rules.choice import choose_skill, vigour_after
from .rules.hit import hit_damage
from .rules.judge import Judge
from .rules.order import TurnQueue, first_side, queue_members
from .rules.target import pick_single

MAX_EVENTS = 20000
MAX_DEPTH = 30


class SimulationError(RuntimeError):
    pass


class _BattleOver(Exception):
    def __init__(self, winner, reason):
        Exception.__init__(self, reason)
        self.winner, self.reason = winner, reason


class UnitState(object):
    """一个单位的战斗中状态。面板（已含养成）与战斗中加成（flat 定值、rate 比例）分开保存。"""

    def __init__(self, spec, hero):
        self.spec = spec
        self.uid, self.team, self.slot = spec["uid"], spec["team"], spec["slot"]
        self.tags = set(spec["tags"])
        self.panel = spec["panel"] or {}
        self.flat = defaultdict(float)
        self.rate = defaultdict(float)
        init = spec["initial"]
        if init is not None:
            self.max_hp, self.hp = init["max_hp"], init["hp"]
            self.vigour, self.shield = init["vigour"], init.get("shield", 0)
        else:
            self.max_hp = math.floor(self.panel["生命"]) + ((hero or {}).get("hp") or 0)
            self.hp = self.max_hp
            self.vigour, self.shield = BASE_VIGOUR + int(self.panel.get("起始气势") or 0), 0
        self.alive = self.hp > 0
        self.died_once = False

    @property
    def speed(self):
        return self.panel.get("速度")

    def stat(self, key):
        base = self.panel.get(key)
        if base is None:
            return None
        return base * (1 + self.rate[key]) + self.flat[key]


class Engine(object):
    def __init__(self, battle_input, plugins, judge=None, max_events=MAX_EVENTS):
        self.input, self.warnings = normalize_input(battle_input)
        scene = self.input["scene"]
        self.rules = merge_rules(scene["rules"])
        self.judge = judge or Judge(scene["seed"])
        self.max_events = max_events
        self.units = {}
        for spec in self.input["units"]:
            hero = self.input["heroes"].get(str(spec["team"]))
            u = UnitState(spec, hero)
            if hero:
                for k in STATS:
                    u.flat[k] += hero.get("stats") or 0
                u.flat["伤害提升"] += hero.get("damage_up") or 0
                u.flat["受伤减少"] += hero.get("damage_taken_down") or 0
            self.units[u.uid] = u
        self.resources = {0: {}, 1: {}}
        for team in (0, 1):
            for name, r in scene["resources"][str(team)].items():
                self.resources[team][name] = {"value": r.get("value", 0), "max": r.get("max")}
        self.bindings = self._bind(plugins)
        self.counters = defaultdict(int)
        self.round = 0
        self.turn = 0
        self.queue = TurnQueue()
        self.halt_on_end = True
        self.depth = 0
        self.log = []
        self.unsupported_list = []

    def _bind(self, plugins):
        out = []
        for spec in self.input["units"]:
            for pid in spec["plugins"]:
                if pid not in plugins:
                    raise InputError("单位 %s 引用了不存在的插件 %s" % (spec["uid"], pid))
                out.append((plugins[pid], spec["team"], spec["uid"]))
        for team in (0, 1):
            for pid in self.input["scene"]["plugins"][str(team)]:
                if pid not in plugins:
                    raise InputError("阵营 %d 的场景插件 %s 不存在" % (team, pid))
                out.append((plugins[pid], team, None))
        return out

    # ---- 主循环 ----
    def run(self):
        scene = self.input["scene"]
        try:
            self.begin()
            self._check_end()
            for n in range(1, scene["max_rounds"] + 1):
                self._play_round(n)
            winner, reason = 1 - scene["challenger"], "回合上限"
        except _BattleOver as over:
            winner, reason = over.winner, over.reason
        self._emit({"type": "结束", "winner": winner, "reason": reason})
        return {"winner": winner, "reason": reason, "rounds": self.round, "log": self.log,
                "unsupported": self.unsupported_list, "warnings": self.warnings,
                "final": {uid: {"hp": u.hp, "max_hp": u.max_hp, "shield": u.shield, "vigour": u.vigour,
                                "alive": u.alive} for uid, u in self.units.items()},
                "rules": self.rules, "rule_status": RULE_STATUS}

    def begin(self):
        self._emit({"type": "开战"})
        self.fire("开战")

    def begin_round(self, n):
        """大回合开始：触发钩子后按存活单位建队，返回先手方。"""
        self.round = n
        self._emit({"type": "大回合开始"})
        self.fire("大回合开始")
        speed = {t: sum(u.speed or 0 for u in self.units.values()
                        if u.team == t and u.alive and u.spec["relation"] is None) for t in (0, 1)}
        first = first_side(speed, self.rules["first"], self.input["scene"]["challenger"])
        self.queue.start_round(queue_members(self.units.values()), self.rules["order"], first)
        return first

    def end_round(self):
        self._emit({"type": "大回合结束"})
        self.fire("大回合结束")

    def _play_round(self, n):
        self.begin_round(n)
        while True:
            side, uid = self.queue.take_turn()
            if side is None:
                break
            self.turn = self.queue.turns[side]
            u = self.units[uid]
            if u.alive:
                self._act(u, from_queue=True)
            self.fire("完整回合结束", event_team=side)    # 本方一个回合结束
        self.end_round()
        self._check_end()

    def _act(self, u, from_queue=False):
        kind = choose_skill(u.vigour, u.spec["skills"], self.rules)
        self.execute(u, kind, u.spec["skills"][kind], from_queue=from_queue)

    def execute(self, u, kind, skill, targets=None, judgments=None, applied=None, from_queue=False):
        """执行一次出手，返回每段预测伤害（算不出时为 None）。

        kind：normal / ultimate / other（other 不结算基础气势）。targets 为 None 时由选目标规则决定；
        judgments、applied 与 targets 一一对应，只供重放使用（判定与实际扣除取自战报）。
        """
        self._emit({"type": "出手", "actor": u.uid, "skill_id": skill["id"], "kind": kind, "vigour": u.vigour,
                    "from_queue": from_queue})
        self.fire("出手前", actor=u)
        predicted = []
        if not u.alive:                          # 出手前钩子里被打死：不再选目标、不结算气势、不触发「出手后」
            return predicted
        if targets is None:
            enemies = [(e.uid, e.slot) for e in self.units.values() if e.team != u.team and e.alive]
            tuid = pick_single(u.slot, enemies)
            targets = [tuid] if tuid else []
        source = "技能 %s" % skill["id"]
        for i, tuid in enumerate(targets):
            if skill["multiplier"] is None:
                self.unsupported("技能 %s 的伤害倍率未知" % skill["id"], source)
                if not applied:
                    predicted.append(None)
                    continue
            predicted.append(self.strike(u.uid, tuid, skill["multiplier"], source,
                                         judgment=judgments[i] if judgments else None,
                                         applied_value=applied[i] if applied else None))
            if not u.alive:                      # 受击反击里被打死：不再结算自身气势，也不触发「出手后」
                return predicted
        target = self.units[targets[0]] if targets else None
        self.fire("出手后", actor=u, target=target)   # 设计 3.2：钩子「出手后」→ 气势变化
        if not u.alive or kind not in ("normal", "ultimate"):
            return predicted
        before = u.vigour
        u.vigour = vigour_after(u.vigour, kind, self.rules)
        self._emit({"type": "气势", "unit": u.uid, "before": before, "after": u.vigour, "source": "出手"})
        return predicted

    # ---- 积木调用的引擎接口 ----
    def _predict(self, a, t, multiplier, source, judgment):
        """返回 (预测伤害或 None, 说明, 伤害类型, 判定)。"""
        stats_a = {k: a.stat(k) for k in STATS}
        if stats_a["超物攻"] is None or stats_a["超魔攻"] is None:
            self.unsupported("%s 缺少攻防面板，无法计算伤害" % a.uid, source)
            return None, [], None, None
        kind = attack_kind(stats_a)
        if kind is None:
            self.unsupported("%s 的物攻与魔攻相等，无法判断伤害类型" % a.uid, source)
            return None, [], None, None
        akey, dkey = KINDS[kind]
        defense = t.stat(dkey)
        if defense is None:
            self.unsupported("%s 缺少攻防面板，无法计算伤害" % t.uid, source)
            return None, [], kind, None
        j = dict(judgment, injected=True) if judgment is not None else self.judge.decide(a, t)
        value, notes = hit_damage(stats_a[akey], defense, multiplier, a.flat["伤害提升"], t.flat["受伤减少"],
                                  j["critical"], j["block"], self.rules)
        return value, notes, kind, j

    def strike(self, actor_uid, target_uid, multiplier, source, judgment=None, applied_value=None):
        """一段伤害，返回引擎算出的伤害（算不出时为 None）。applied_value 不为 None 时按它扣血（重放用）。"""
        a, t = self.units[actor_uid], self.units[target_uid]
        if not t.alive:
            return None
        if multiplier is None:                   # 倍率未知：只按给定的实际伤害扣血（重放用）
            value, notes, kind, j = None, [], None, None
        else:
            value, notes, kind, j = self._predict(a, t, multiplier, source, judgment)
        if value is None and applied_value is None:
            return None
        if j is None:
            j = dict(judgment or {"critical": False, "block": False}, injected=judgment is not None)
        # 设计 3.2：先钩子「受击」，再扣灵盾、扣生命，然后立即结算死亡
        self.fire("受击", actor=a, target=t)
        if not t.alive:                          # 受击钩子里已经死了：不再扣血、不再结算死亡
            return value
        dealt = value if applied_value is None else applied_value
        absorbed = min(t.shield, dealt)
        t.shield -= absorbed
        t.hp = max(0, t.hp - (dealt - absorbed))
        self._emit({"type": "伤害", "actor": actor_uid, "target": target_uid, "source": source, "value": dealt,
                    "predicted": value, "shield_damage": absorbed, "hp_damage": dealt - absorbed,
                    "critical": j["critical"], "block": j["block"], "injected": j["injected"], "kind": kind,
                    "notes": notes, "hp_after": t.hp})
        if t.hp <= 0 and t.alive:                # 死亡在本函数内立即结算，嵌套反击不会留下 hp=0 却存活
            t.alive = False
            self.queue.remove(target_uid)
            self._emit({"type": "死亡", "unit": target_uid, "by": actor_uid})
            self.fire("击杀", actor=a, target=t)
            if not t.died_once:
                t.died_once = True
                self.fire("首次死亡", actor=a, target=t)
        self._check_end()
        return value

    def sync_unit(self, uid, hp=None, shield=None, vigour=None):
        """按给定值设置单位状态（重放同步用）。生命大于 0 视为存活，包括复活。"""
        u = self.units[uid]
        before = (u.hp, u.shield, u.vigour, u.alive)
        if hp is not None:
            u.hp = hp
        if shield is not None:
            u.shield = shield
        if vigour is not None:
            u.vigour = vigour
        u.alive = u.hp > 0
        if (u.hp, u.shield, u.vigour, u.alive) != before:
            self._emit({"type": "同步", "unit": uid, "hp": u.hp, "shield": u.shield, "vigour": u.vigour,
                        "alive": u.alive, "source": "战报"})

    def add_bonus(self, uid, key, value, mode, source):
        u = self.units[uid]
        (u.rate if mode == "rate" else u.flat)[key] += value
        self._emit({"type": "效果", "effect": "属性加成", "unit": uid, "key": key, "value": value, "mode": mode,
                    "source": source})

    def change_vigour(self, uid, delta, source):
        u = self.units[uid]
        before = u.vigour
        u.vigour = max(0, u.vigour + delta)
        self._emit({"type": "气势", "unit": uid, "before": before, "after": u.vigour, "source": source})

    def change_resource(self, team, name, delta, source):
        r = self.resources[team].setdefault(name, {"value": 0, "max": None})
        before = r["value"]
        value = before + delta
        if r["max"] is not None:
            value = min(value, r["max"])
        r["value"] = max(0, value)
        self._emit({"type": "阵营资源", "team": team, "resource": name, "before": before, "after": r["value"],
                    "source": source})

    def unsupported(self, message, source):
        item = {"message": message, "source": source, "round": self.round}
        self.unsupported_list.append(item)
        self._emit(dict(item, type="不支持"))
        if self.input["scene"]["stop_on_unsupported"]:
            raise SimulationError("遇到未实现的机制，按设置中止：%s（%s）" % (message, source))

    # ---- 钩子与安全保护 ----
    def fire(self, timing, actor=None, target=None, event_team=None):
        if self.depth >= MAX_DEPTH:
            raise SimulationError("效果触发链超过 %d 层，可能存在循环" % MAX_DEPTH)
        # 「击杀」「首次死亡」的目标是刚死亡的单位：明确选择器（自身/目标）可以选中它
        allow_dead = (target.uid,) if timing in ("击杀", "首次死亡") and target is not None else ()
        self.depth += 1
        try:
            for bi, (plugin, team, owner_uid) in enumerate(self.bindings):
                owner = self.units.get(owner_uid) if owner_uid else None
                if owner is not None and not owner.alive and target is not owner:
                    continue
                ctx = {"actor": actor, "target": target, "owner": owner, "team": team, "event_team": event_team}
                for ti, trig in enumerate(plugin["triggers"]):
                    if trig["when"] != timing or not matches(trig["if"], ctx):
                        continue
                    targets = select(trig["target"], trig["filter"], ctx, self.units, allow_dead)
                    if not targets and all(eff["effect"] in NEEDS_TARGET for eff in trig["do"]):
                        continue          # 需要目标的积木没有有效目标：整条触发器不执行，也不消耗限额
                    if not self._take_limit(bi, ti, trig["limit"]):
                        continue
                    for eff in trig["do"]:
                        apply_effect(self, eff, targets, ctx, "插件 %s" % plugin["id"])
        finally:
            self.depth -= 1

    def _take_limit(self, bi, ti, limit):
        if limit is None:
            return True
        if "per_battle" in limit:
            key, cap = (bi, ti, "battle"), limit["per_battle"]
        else:
            key, cap = (bi, ti, "round", self.round), limit["per_round"]
        if self.counters[key] >= cap:
            return False
        self.counters[key] += 1
        return True

    def _check_end(self):
        if not self.halt_on_end:
            return
        alive = {t: any(u.alive for u in self.units.values() if u.team == t) for t in (0, 1)}
        if not alive[0] and not alive[1]:
            raise _BattleOver(1 - self.input["scene"]["challenger"], "双方同时全灭（挑战方判负，待验证）")
        if not alive[0]:
            raise _BattleOver(1, "全灭")
        if not alive[1]:
            raise _BattleOver(0, "全灭")

    def _emit(self, entry):
        if len(self.log) >= self.max_events:
            raise SimulationError("事件数超过上限 %d，可能存在循环" % self.max_events)
        self.log.append(dict(entry, seq=len(self.log) + 1, round=self.round, turn=self.turn))
