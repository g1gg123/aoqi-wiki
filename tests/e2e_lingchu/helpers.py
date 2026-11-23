# -*- coding: utf-8 -*-
"""灵初 E2E 测试的公共构件。

所有构件都只用 `aoqi_sim` 的真实公开接口（装配、引擎、输入校验、官方资源），
不 mock 引擎、不伪造判定条件：

* 单位一律用官方 `src`（离线 SWF 资源）里的图鉴记录、技能原文、天命原文装配，
  走 `assemble.assemble_unit(..., texts_of=..., base_of=...)`，处理器与词条都按真表挂载；
* 对局一律交给 `aoqi_sim.engine.Engine(...).run()`（或 `begin()` + `begin_round()` + `execute()`
  做定点阶段验证），本文件只做「构造输入 / 读结果」，不实现任何机制；
* 构造失败（原文解析异常、装配异常等）不抛异常，收进 `BattleRun.error` / `errors`，
  由测试自己 `assert run.ok, run.error`，保证未实现的机制只会以 AssertionError 失败。
"""
import json

from aoqi_sim import inputs, power_max, sources as sources_mod
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.model import PANEL_KEYS, normalize_input

CACHE_DIR = "d:/aoqi-wiki/cache"
PLUGINS_DIR = "d:/aoqi-wiki/plugins"
LINGCHU_JSON = "d:/aoqi-wiki/output/lingchu.json"
ENTRY_PREFIXES = ("词条:", "星神:", "星灵:", "元魂:")

# 木桩单位：不在图鉴里，用来当受击方；面板完全由测试控制
DUMMY_RACE_ID = 900001
# 受控面板默认值：攻击 100 万、防御 10 万、暴击/格挡/闪避/破击/命中全 0，保证伤害是确定值
DEFAULT_HP = 10 ** 7
DEFAULT_ATTACK = 10 ** 6
DEFAULT_DEFENSE = 10 ** 5
DEFAULT_VIGOUR = 100          # 起始气势 100 = 第一次出手即超杀，且超杀气势加成倍率为 1.0
PHYSICAL, MAGIC = "物", "魔"

_RACE_INFO_CACHE = {}


def load_lingchu(path=None):
    """读 `output/lingchu.json`（快照，不访问网络）。"""
    with open(path or LINGCHU_JSON, "rb") as stream:
        return json.loads(stream.read().decode("utf-8"))


def entry_ids_of(plugins):
    """词条 / 养成插件 ID（与 `battle_sim_main._assembly` 同一口径）。"""
    return {key for key in plugins if key.startswith(ENTRY_PREFIXES)}


# ---------------------------------------------------------------- 图鉴查询

def race_info_map(src):
    """{raceId: {"base", "sex", ...}}，按 src 实例缓存（`_race_info_of` 要扫全图鉴）。"""
    key = id(src)
    cached = _RACE_INFO_CACHE.get(key)
    if cached is None:
        cached = inputs._race_info_of(src)
        _RACE_INFO_CACHE[key] = cached
    return cached


def race_pet(src, race_id):
    """图鉴记录（缺记录时返回空字典，不抛 KeyError）。"""
    return (src.get("dictionary") or {}).get(str(int(race_id))) or {}


def race_info(src, race_id):
    return race_info_map(src).get(int(race_id)) or {}


def race_base(src, race_id):
    """本体 raceId（皮肤归到本体）。"""
    return race_info(src, race_id).get("base") or int(race_id)


def race_name(src, race_id):
    pet = race_pet(src, race_id)
    return pet.get("orgName") or pet.get("name") or ("精灵%d" % int(race_id))


def race_element(src, race_id):
    pet = race_pet(src, race_id)
    value = pet.get("attributes")
    return None if value in (None, "") else str(value)


def legend_text(src, race_id):
    pet = race_pet(src, race_id)
    return sources_mod._skill_desc(src, pet.get("legendSkillNo"))


def skill_text(src, skill_id):
    return sources_mod._skill_desc(src, skill_id)


def skill_entry(src, skill_id, errors=None):
    """官方技能原文 → 技能条目；解析异常时退回空条目并记录（不抛出）。"""
    fallback = {"id": skill_id if isinstance(skill_id, int) else None, "multiplier": None,
                "count": 1, "clauses": []}
    try:
        return inputs.skill_entry(src, skill_id)
    except Exception as exc:                                  # noqa: BLE001 - 记录后继续
        if errors is not None:
            errors.append("技能 %s 原文解析失败：%s: %s" % (skill_id, type(exc).__name__, exc))
        return fallback


def dictionary_power(src, race_id):
    """图鉴极限战斗力（模板 2）；缺表时返回 None。"""
    try:
        value = power_max.dictionary_power_max(src, race_id)
    except Exception:                                         # noqa: BLE001 - 可选表
        return None
    if isinstance(value, tuple):
        return value[0]
    return value


# ---------------------------------------------------------------- 面板 / 单位

def make_panel(hp=DEFAULT_HP, attack=DEFAULT_ATTACK, defense=DEFAULT_DEFENSE, speed=100,
               vigour=0, magic=False, crit=0.0, block=0.0, dodge=0.0, extra=None):
    """受控面板：双攻不相等（默认较低者是 1/1000），暴击/格挡/闪避默认 0。"""
    low = max(1, attack // 1000)
    panel = {
        "生命": hp, "速度": speed,
        "超物攻": low if magic else attack,
        "超魔攻": attack if magic else low,
        "超物防": defense, "超魔防": defense,
        "暴击率": crit, "防暴率": 0.0, "命中率": 0.0, "闪避率": dodge,
        "破击率": 0.0, "格挡率": block, "强化之力": 0, "抵抗之力": 0,
        "起始气势": vigour,
    }
    if extra:
        for key, value in extra.items():
            if key not in PANEL_KEYS:
                raise KeyError("面板没有字段 %s" % key)
            panel[key] = value
    return panel


def build_lingchu_unit(src, entry_ids, handler_races, race_id, team=0, slot=0, uid=None,
                       fighter_id=None, hp=DEFAULT_HP, attack=DEFAULT_ATTACK,
                       defense=DEFAULT_DEFENSE, speed=100, vigour=0, magic=False,
                       element=None, power=None, panel_extra=None, initial=None,
                       relation=None, extra_tags=None, with_psychic=True,
                       with_almighty=True, skills_override=None, errors=None,
                       crit=0.0, block=0.0, dodge=0.0, assemble=True, strict=True):
    """按官方图鉴 / 技能原文装配一只真实的灵初单位（就地挂插件、处理器、标签）。

    构造问题（原文解析失败、通灵/龙尊资料缺失等）一律收进 collected：传入 errors 列表时
    一并 extend，strict=True（默认）时直接以 AssertionError 失败，绝不静默放过。
    """
    collected = []
    race_id = int(race_id)
    pet = race_pet(src, race_id)
    info = race_info(src, race_id)
    pid = int(fighter_id) if fighter_id is not None else race_id
    unit = {
        "uid": uid or "%d:%s" % (team, pid),
        "team": team,
        "fighter_id": pid,
        "race_id": race_id,
        "name": race_name(src, race_id),
        "slot": slot,
        "element": element if element is not None else race_element(src, race_id),
        "sex": info.get("sex"),
        "job": pet.get("job"),
        "base_race_id": info.get("base") or race_id,
        "panel": make_panel(hp=hp, attack=attack, defense=defense, speed=speed, vigour=vigour,
                            magic=magic, crit=crit, block=block, dodge=dodge, extra=panel_extra),
        "skills": {},
        "relation": relation,
        "plugins": [],
        "tags": list(extra_tags or []),
        "handlers": [],
        "initial": initial,
    }
    for kind, field in (("normal", "norSkillNo"), ("ultimate", "ultSkillNo"), ("legend", "legendSkillNo")):
        sid = pet.get(field)
        if sid in (None, "", 0, "0"):
            continue
        unit["skills"][kind] = skill_entry(src, sid, errors=collected)
    for kind, value in (skills_override or {}).items():
        unit["skills"][kind] = value
    if "normal" not in unit["skills"] or "ultimate" not in unit["skills"]:
        collected.append("race%d 缺少普攻或超杀技能号" % race_id)
    value = power if power is not None else dictionary_power(src, race_id)
    if value is not None:
        unit["power_max"] = value
    if with_almighty:
        try:
            inputs._attach_almighty(src, unit)
        except Exception as exc:                              # noqa: BLE001 - 记录后继续
            collected.append("race%d 龙尊专属技能装配失败：%s: %s"
                             % (race_id, type(exc).__name__, exc))
    if with_psychic:
        try:
            notes = inputs._attach_psychic(src, unit, pet)
        except Exception as exc:                              # noqa: BLE001 - 记录后继续
            notes = []
            collected.append("race%d 通灵技装配失败：%s: %s" % (race_id, type(exc).__name__, exc))
        for note in notes or ():
            collected.append("race%d 通灵技：%s" % (race_id, note))
    if assemble:
        try:
            assemble_unit(unit, legend_text(src, race_id), entry_ids, handler_races,
                          texts_of=lambda rid: _texts_of(src, rid),
                          base_of=lambda rid: race_base(src, rid))
        except Exception as exc:                              # noqa: BLE001 - 记录后继续
            collected.append("race%d 天命装配失败：%s: %s" % (race_id, type(exc).__name__, exc))
    # 图鉴 ultSuperSkillNo > 0 的灵初单位满气势是 150（缺字段时引擎回退 100）
    sources_mod.fill_max_vigour(src, [unit])
    if errors is not None:
        errors.extend(collected)
    if strict and collected:
        raise AssertionError("；".join(collected))
    return unit


def _texts_of(src, race_id):
    """assemble_unit 的 texts_of：同一本体的天命/普攻/超杀原文（缺一条即 None）。"""
    pet = race_pet(src, race_id)
    if not pet:
        return None
    texts = []
    for field in ("legendSkillNo", "norSkillNo", "ultSkillNo"):
        sid = pet.get(field)
        if sid in (None, "", 0, "0"):
            return None
        text = sources_mod._skill_desc(src, sid)
        if not text:
            return None
        texts.append(text)
    return tuple(texts)


def build_dummy_unit(team=1, slot=0, uid=None, fighter_id=None, hp=5 * 10 ** 6,
                     attack=1000, defense=DEFAULT_DEFENSE, speed=50, vigour=0,
                     element="27", name=None, magic=False, crit=0.0, block=0.0,
                     panel_extra=None, skills=None, relation=None, tags=None):
    """中立的木桩 / 目标单位：面板全受控，不带任何插件与处理器。"""
    pid = int(fighter_id) if fighter_id is not None else DUMMY_RACE_ID + slot
    # 木桩默认 100% 防暴率：受击方的暴击判定恒为 0，伤害断言只反映倍率与加成
    extra = {"防暴率": 1.0}
    extra.update(panel_extra or {})
    panel_extra = extra
    unit = {
        "uid": uid or "%d:%s" % (team, pid),
        "team": team,
        "fighter_id": pid,
        "race_id": DUMMY_RACE_ID,
        "name": name or ("木桩%d" % slot),
        "slot": slot,
        "element": element,
        "sex": "无",
        "job": None,
        "panel": make_panel(hp=hp, attack=attack, defense=defense, speed=speed,
                            vigour=vigour, magic=magic, crit=crit, block=block,
                            extra=panel_extra),
        "skills": skills or {
            "normal": {"id": DUMMY_RACE_ID * 10 + 1, "multiplier": 1.0, "count": 1, "clauses": []},
            "ultimate": {"id": DUMMY_RACE_ID * 10 + 2, "multiplier": 2.0, "count": 1, "clauses": []},
        },
        "relation": relation,
        "plugins": [],
        "tags": list(tags or []),
        "handlers": [],
        "initial": None,
    }
    return unit


def make_dummies(count, team=1, hp=5 * 10 ** 6, slots=None, **kwargs):
    """一排木桩；slots 指定站位，默认从 0 开始。"""
    slots = list(slots) if slots is not None else list(range(count))
    return [build_dummy_unit(team=team, slot=slot, hp=hp, **kwargs) for slot in slots]


def build_battle(units, heroes=None, restraint=None, scene=None, **scene_fields):
    """拼 `{"version": 1, "units", "heroes", "scene"}`（未校验；交给 run_battle/start_battle）。"""
    sc = {"seed": 0, "max_rounds": 3, "challenger": 0}
    if restraint is not None:
        sc["restraint"] = restraint
    if scene:
        sc.update(scene)
    sc.update(scene_fields)
    battle = {"version": 1, "units": list(units),
              "heroes": dict(heroes or {"0": None, "1": None}),
              "scene": sc, "sources": {}}
    return battle


def normalize_battle(battle):
    """校验输入：返回 (inp, warnings) 或 (None, 错误说明)。"""
    try:
        inp, warnings = normalize_input(battle)
    except Exception as exc:                                  # noqa: BLE001 - 交给测试断言
        return None, "战斗输入校验失败：%s: %s" % (type(exc).__name__, exc)
    return inp, warnings


# ---------------------------------------------------------------- 对局

class BattleRun(object):
    """一次对局（或一次定点阶段执行）的结果封装；任何查询都对缺数据返回空值。"""

    def __init__(self, result=None, engine=None, error=None, battle=None):
        self.result = result
        self.engine = engine
        self.error = error
        self.battle = battle

    @property
    def ok(self):
        return self.error is None and self.engine is not None

    def require(self):
        """测试开头的统一断言：构造 / 运行失败说明实现缺失，以 AssertionError 失败。"""
        assert self.error is None, self.error
        assert self.engine is not None, "引擎未建立"
        return self

    # ---- 日志

    def events(self, type_name=None, **match):
        log = (self.result or {}).get("log")
        if log is None:
            log = getattr(self.engine, "log", None) or []
        out = []
        for event in log:
            if type_name is not None and event.get("type") != type_name:
                continue
            if all(event.get(key) == value for key, value in match.items()):
                out.append(event)
        return out

    def types(self):
        counts = {}
        log = (self.result or {}).get("log")
        if log is None:
            log = getattr(self.engine, "log", None) or []
        for event in log:
            counts[event.get("type")] = counts.get(event.get("type"), 0) + 1
        return counts

    # ---- 伤害

    def damages(self, actor=None, target=None):
        out = []
        for event in self.events("伤害"):
            if actor is not None and event.get("actor") != actor:
                continue
            if target is not None and event.get("target") != target:
                continue
            out.append(event)
        return out

    def damage_to(self, uid):
        return sum(event.get("value") or 0 for event in self.damages(target=uid))

    def hp_damage_to(self, uid):
        return sum(event.get("hp_damage") or 0 for event in self.damages(target=uid))

    def damage_by(self, uid):
        return sum(event.get("value") or 0 for event in self.damages(actor=uid))

    def hit_targets(self, actor=None):
        return [event.get("target") for event in self.damages(actor=actor)]

    def multipliers(self, actor=None, target=None):
        out = []
        for event in self.damages(actor=actor, target=target):
            out.append((event.get("components") or {}).get("multiplier"))
        return out

    # ---- 单位 / 状态

    def unit(self, uid):
        if self.engine is None:
            return None
        return self.engine.units.get(uid)

    def hp(self, uid):
        unit = self.unit(uid)
        return None if unit is None else unit.hp

    def max_hp(self, uid):
        unit = self.unit(uid)
        return None if unit is None else unit.max_hp

    def shield(self, uid):
        unit = self.unit(uid)
        return 0 if unit is None else unit.shield

    def vigour(self, uid):
        unit = self.unit(uid)
        return None if unit is None else unit.vigour

    def alive(self, uid):
        unit = self.unit(uid)
        return bool(unit is not None and unit.alive)

    def has_status(self, uid, name):
        if self.engine is None:
            return False
        return self.engine.statuses.has(uid, name)

    def status(self, uid, name):
        if self.engine is None:
            return None
        return self.engine.statuses.get(uid, name)

    def statuses(self, uid, name):
        if self.engine is None:
            return []
        return self.engine.statuses.get_all(uid, name)

    def stacks(self, uid, name):
        if self.engine is None:
            return 0
        return self.engine.statuses.stacks(uid, name)

    def status_names(self, uid):
        if self.engine is None:
            return []
        return self.engine.statuses.names(uid)

    def counter(self, uid, name):
        if self.engine is None:
            return 0
        return self.engine.counter(uid, name)

    def power(self, uid, kind="格挡之力"):
        """[强化之力]/[抵抗之力] 存在引擎 powers 里，其余（[格挡之力] 等）走单位计数器。"""
        if self.engine is None:
            return 0
        if kind in getattr(self.engine, "POWERS", ("强化之力", "抵抗之力")):
            return self.engine.powers.get((uid, kind), 0)
        return self.counter(uid, kind)

    def soul(self, team=0):
        if self.engine is None:
            return 0
        entry = (self.engine.resources.get(team) or {}).get("通灵之魂") or {}
        return entry.get("value", 0)

    def skills_of(self, uid):
        unit = self.unit(uid)
        return {} if unit is None else dict(unit.spec.get("skills") or {})

    def plugin_ids(self, uid):
        unit = self.unit(uid)
        if unit is None:
            return []
        return [item if isinstance(item, str) else item.get("id") for item in unit.spec.get("plugins") or []]

    def final(self, uid):
        return ((self.result or {}).get("final") or {}).get(uid) or {}

    def winner(self):
        return (self.result or {}).get("winner")

    def unsupported_messages(self):
        return [item.get("message") or "" for item in (self.result or {}).get("unsupported") or []]


def run_battle(battle, plugins, invariants=True):
    """校验输入 → `Engine(...).run()` → 不变量断言；异常收进 error（以 AssertionError 失败）。"""
    inp, problem = normalize_battle(battle)
    if inp is None:
        return BattleRun(error=problem)
    try:
        engine = Engine(inp, plugins)
        result = engine.run()
    except Exception as exc:                                  # noqa: BLE001 - 交给测试断言
        return BattleRun(error="引擎运行失败：%s: %s" % (type(exc).__name__, exc), battle=inp)
    run = BattleRun(result, engine, battle=inp)
    if invariants:
        assert_battle_invariants(result, engine)
    return run


def start_battle(battle, plugins):
    """只跑到开战（`Engine.begin()`）：用于定点检查开战状态 / 逐次出手。"""
    inp, problem = normalize_battle(battle)
    if inp is None:
        return BattleRun(error=problem)
    try:
        engine = Engine(inp, plugins)
        engine.begin()
    except Exception as exc:                                  # noqa: BLE001 - 交给测试断言
        return BattleRun(error="开战失败：%s: %s" % (type(exc).__name__, exc), battle=inp)
    return BattleRun(None, engine, battle=inp)


def start_round(run, number=1):
    """进入第 number 大回合（`Engine.begin_round`）。"""
    if not run.ok:
        return run
    try:
        run.engine.begin_round(number)
    except Exception as exc:                                  # noqa: BLE001
        raise AssertionError("大回合开始失败：%s: %s" % (type(exc).__name__, exc))
    return run


def end_turn(run, side):
    """结算一方的完整回合（`Engine.end_turn`）：完整回合结束钩子与完整回合计时都在这里。"""
    if not run.ok:
        return run
    try:
        run.engine.end_turn(side)
    except Exception as exc:                                  # noqa: BLE001
        if type(exc).__name__ == "_BattleOver":
            return run
        raise AssertionError("完整回合结束失败（队 %s）：%s: %s"
                             % (side, type(exc).__name__, exc))
    return run


def end_round(run):
    """结算一个大回合（`Engine.end_round`）：大回合结束钩子与「大回合」计时都在这里。"""
    if not run.ok:
        return run
    try:
        run.engine.end_round()
        run.engine._check_end()
    except Exception as exc:                                  # noqa: BLE001
        if type(exc).__name__ == "_BattleOver":
            return run
        raise AssertionError("大回合结束失败：%s: %s" % (type(exc).__name__, exc))
    return run


def play_round(run, number=1):
    """完整跑一个大回合（`Engine._play_round`）：排回合 → 逐次出手 → end_round → 判负。"""
    if not run.ok:
        return run
    try:
        run.engine._play_round(number)
    except Exception as exc:                                  # noqa: BLE001
        if type(exc).__name__ == "_BattleOver":
            return run
        raise AssertionError("大回合 %s 运行失败：%s: %s"
                             % (number, type(exc).__name__, exc))
    return run


def act(run, uid, kind="ultimate", target=None):
    """让单位完整出手一次（`Engine.execute`），定点验证单个机制的数值。

    与 `_play_round` 同口径：阵亡单位不出手；被[灵力枷锁]等无法行动状态控制时只记录
    「跳过出手」并消耗 1 份状态（不调用 `_drain_extra`，连携留在 pending_extra 里供断言）。
    """
    if not run.ok:
        return run
    unit = run.engine.units.get(uid)
    if unit is None:
        raise AssertionError("引擎里没有单位 %s" % uid)
    if not unit.alive:
        return run
    if run.engine._skip_action(uid):
        return run
    skill = (unit.spec.get("skills") or {}).get(kind)
    if not isinstance(skill, dict):
        raise AssertionError("单位 %s 没有 %s 技能" % (uid, kind))
    try:
        run.engine.execute(unit, kind, skill, targets=None if target is None else [target])
    except Exception as exc:                                  # noqa: BLE001
        if type(exc).__name__ == "_BattleOver":
            return run                                        # 这一击把对方打空，战斗正常结束
        raise AssertionError("单位 %s 的 %s 出手失败：%s: %s"
                             % (uid, kind, type(exc).__name__, exc))
    return run


def hit(run, actor_uid, target_uid, value=None, multiplier=1.0):
    """定点造成一次直接伤害（\`Engine.strike\`）；value 给出时按它扣血。"""
    if not run.ok:
        return None
    try:
        return run.engine.strike(actor_uid, target_uid, multiplier, "E2E", applied_value=value)
    except Exception as exc:                                  # noqa: BLE001
        if type(exc).__name__ == "_BattleOver":
            return None                                        # 这一击把对方打空，战斗正常结束
        raise AssertionError("定点伤害失败：%s: %s" % (type(exc).__name__, exc))


def kill(run, target_uid, by_uid):
    """把目标打成濒死（保留 1 点生命）或直接击杀；返回 strike 结果。"""
    unit = run.unit(target_uid)
    if unit is None:
        raise AssertionError("引擎里没有单位 %s" % target_uid)
    return hit(run, by_uid, target_uid, value=unit.hp + max(1, unit.shield))


def team_units(run, team):
    return [unit for unit in (run.engine.units.values() if run.ok else []) if unit.team == team]


def unit_with_status(run, name, team=None):
    """持有指定状态的第一只单位 uid（没有则 None）。"""
    for unit in (run.engine.units.values() if run.ok else []):
        if team is not None and unit.team != team:
            continue
        if run.has_status(unit.uid, name):
            return unit.uid
    return None


def assert_battle_invariants(result, engine):
    """全局不变量：生命/灵盾/气势/存活标记合法，阵营资源不为负且不超过上限。"""
    assert engine is not None, "引擎未建立"
    for uid, unit in engine.units.items():
        assert 0 <= unit.hp <= unit.max_hp, "%s 生命 %s 越界（上限 %s）" % (uid, unit.hp, unit.max_hp)
        assert unit.shield >= 0, "%s 灵盾 %s 为负" % (uid, unit.shield)
        assert unit.vigour >= 0, "%s 气势 %s 为负" % (uid, unit.vigour)
        assert unit.alive == (unit.hp > 0), "%s 存活标记与生命不一致" % uid
    for team in (0, 1):
        for name, entry in (engine.resources.get(team) or {}).items():
            value = entry.get("value", 0)
            cap = entry.get("max")
            assert value >= 0, "队 %d 资源 %s 为负：%s" % (team, name, value)
            if cap is not None:
                assert value <= cap, "队 %d 资源 %s 超过上限：%s > %s" % (team, name, value, cap)
    return True


# ---------------------------------------------------------------- 场景装配

def set_soul(battle, team, value, cap=None):
    """设置阵营通灵之魂（`scene.resources`）；cap 给出时同时写上限。"""
    scene = battle.setdefault("scene", {})
    resources = scene.setdefault("resources", {})
    row = resources.setdefault(str(team), {})
    row["通灵之魂"] = {"value": value, "max": cap}
    return battle


def set_hero(battle, team, skill_id, src, errors=None, strict=True):
    """给阵营设置英雄技（`BattleInput["heroes"]` + 官方属性效果）；返回技能效果摘要。

    构造问题（原文缺失 / 装配异常 / warnings / 技能效果未建模）一律收进 collected：
    传入 errors 列表时一并 extend，strict=True（默认）时直接以 AssertionError 失败。
    只要求「触发条件不满足」的负例不算构造问题（active=False 但 unmodeled 为空时照常返回）。
    """
    collected = []
    entry = inputs.hero_entry(src, skill_id)
    if entry is None:
        collected.append("英雄技 %s 的官方原文缺失" % skill_id)
        if errors is not None:
            errors.extend(collected)
        if strict:
            raise AssertionError("；".join(collected))
        return None
    battle.setdefault("heroes", {})[str(team)] = entry
    units = [unit for unit in battle.get("units") or [] if unit.get("team") == team]
    warnings = []
    try:
        info = inputs._add_hero_skill_effects(skill_id, units, team, src, warnings)
    except Exception as exc:                                  # noqa: BLE001 - 记录后继续
        collected.append("英雄技 %s 技能效果装配失败：%s: %s"
                         % (skill_id, type(exc).__name__, exc))
        if errors is not None:
            errors.extend(collected)
        if strict:
            raise AssertionError("；".join(collected))
        return None
    for warning in warnings:
        collected.append("英雄技 %s：%s" % (skill_id, warning))
    for item in (info or {}).get("unmodeled") or ():
        label = item.get("label") if isinstance(item, dict) else item
        collected.append("英雄技 %s：技能效果未建模（%s）" % (skill_id, label))
    if not (info or {}).get("unmodeled") and (info or {}).get("unmodeled_reason"):
        collected.append("英雄技 %s：技能效果未建模（%s）"
                         % (skill_id, (info or {}).get("unmodeled_reason")))
    if errors is not None:
        errors.extend(collected)
    if strict and collected:
        raise AssertionError("；".join(collected))
    return info


def formation_decoded(battle, team=0, skill_id=None, target_uid=None, index=None):
    """按现有单位拼一份阵型代码结构（`ps` + `sc.ts.s`），供 `_apply_formation_code` 使用。"""
    entries = []
    for unit in battle.get("units") or []:
        if unit.get("team") != team:
            continue
        base = unit.get("base_race_id") or race_base_raw(unit.get("race_id"))
        entries.append({"p": unit.get("slot"), "r": int(base)})
    selected = []
    if skill_id is not None:
        item = {}
        if target_uid is not None:
            target = next((u for u in battle.get("units") or [] if u.get("uid") == target_uid), None)
            if target is not None:
                item["p"] = target.get("slot")
                if index is not None:
                    item["i"] = index
        elif index is not None:
            item["i"] = index
        selected.append(item)
    sc = {"ts": {"s": [{"i": skill_id, "s": selected}]}} if skill_id else {}
    return {"ps": entries, "sc": sc}


def race_base_raw(race_id):
    return int(race_id) if race_id is not None else DUMMY_RACE_ID


def attach_element_skill(src, battle, skill_id, target_uid=None, index=None, team=0,
                         errors=None, strict=True):
    """按阵型代码契约（`inputs._apply_formation_code`）施放元素技 / 赋能技 / 幻元技。

    构造问题（施放异常 / warnings / 未建模条目）一律收进 collected：传入 errors 列表时
    一并 extend，strict=True（默认）时直接以 AssertionError 失败。
    """
    collected = []
    decoded = formation_decoded(battle, team=team, skill_id=int(skill_id),
                                target_uid=target_uid, index=index)
    warnings = []
    scene = battle.setdefault("scene", {})
    try:
        info = inputs._apply_formation_code(src, "E2E", decoded, battle["units"], warnings,
                                            scene=scene, team=team)
    except Exception as exc:                                  # noqa: BLE001 - 记录后继续
        collected.append("元素技 %s 施放失败：%s: %s" % (skill_id, type(exc).__name__, exc))
        if errors is not None:
            errors.extend(collected)
        if strict:
            raise AssertionError("；".join(collected))
        return None
    for warning in warnings:
        collected.append("元素技 %s：%s" % (skill_id, warning))
    for item in (info or {}).get("unmodeled") or ():
        label = item.get("label") if isinstance(item, dict) else item
        collected.append("元素技 %s：未建模（%s）" % (skill_id, label))
    if errors is not None:
        errors.extend(collected)
    if strict and collected:
        raise AssertionError("；".join(collected))
    return info


def carry_partner(src, race_id, kinds=("契约", "召唤")):
    """按官方携带关系表找一只有真实携带关系的伙伴：返回 (伙伴 raceId, 关系种类) 或 (None, None)。"""
    from aoqi_sim.carry import carry_kind, carry_rows_for

    for row in carry_rows_for(src, int(race_id)) or []:
        if row.get("type") not in kinds:
            continue
        for carried in row.get("carried") or []:
            kind = carry_kind(src, int(race_id), int(carried))
            if kind in kinds:
                return int(carried), kind
    return None, None


def hero_granters(src, skill_id):
    """[本体 raceId] 里图鉴 heroSkillNo 等于该英雄技的候选授予者（供测试选真实授予者）。"""
    found = []
    for key, pet in (src.get("dictionary") or {}).items():
        try:
            value = int(pet.get("heroSkillNo") or 0)
            race = int(key)
        except (TypeError, ValueError):
            continue
        if value == int(skill_id):
            found.append(race)
    return sorted(found)


def lingchu_spirits(catalog):
    return list((catalog or {}).get("spirits") or [])


def lingchu_race_map(catalog):
    out = {}
    for spirit in lingchu_spirits(catalog):
        try:
            out[int(spirit.get("race_id"))] = spirit
        except (TypeError, ValueError):
            continue
    return out