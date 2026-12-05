"""灵初携带机制：官方原文决定超级英雄、天觉召唤、龙形态与书灵效果。"""
import copy
import math
import re

from .carry import inherited_panel
from .companion import summon_spec
from .status import Status

SOURCE = "龙尊专属技能"
SUMMON_TEXT = "唤梦之湮，进入战斗时，若自身有[龙尊权能]状态，在己阵最后的空位召唤天觉契约精灵出战"
# 20261120 起官方把后半句改成「恢复其100%基础生命值上限的生命值」；旧版仍保留，运行时两种原文都认。
PSYCHIC_TEXT = ("第2、3个大回合开始时，若自身有[龙尊权能]状态，化身为龙形态（同时可视为变身状态），"
                "解除无法回血效果、[疗愈衰减]，恢复自身100%基础生命值上限的生命值，获得[抢占先机]，"
                "并令自身的天觉契约精灵恢复其100%基础生命值上限的生命值")
PSYCHIC_TEXT_OLD = ("第2、3个大回合开始时，若自身有[龙尊权能]状态，化身为龙形态（同时可视为变身状态），"
                    "解除无法回血效果、[疗愈衰减]，恢复自身100%基础生命值上限的生命值，获得[抢占先机]，"
                    "并令自身的天觉契约精灵恢复自身100%基础生命值上限的生命值")
PSYCHIC_TEXTS = (PSYCHIC_TEXT, PSYCHIC_TEXT_OLD)


def _psychic_ok(text):
    return _text(text) in tuple(_text(item) for item in PSYCHIC_TEXTS)


def _text(text):
    return re.sub(r"\s+", "", text if isinstance(text, str) else "").rstrip("。；;")


def hero_hp_value(meta):
    """官方超级英雄原文中的生命定值；无法解析返回 None。"""
    match = re.fullmatch(r"(?:基础效果[：:])?己阵精灵增加生命(\d+)点", _text((meta or {}).get("hero")))
    return int(match.group(1)) if match else None


def almighty_support_reason(meta):
    """候选资格与运行时共用原文识别标准；None 表示本版支持。"""
    if not isinstance(meta, dict):
        return "缺少龙尊技能配置"
    if hero_hp_value(meta) is None:
        return "超级英雄效果暂未支持"
    if _text(meta.get("summon")) != SUMMON_TEXT:
        return "召唤效果暂未支持"
    if not _psychic_ok(meta.get("psychic")):
        return "龙形态效果暂未支持"
    if not isinstance(meta.get("form"), int) or isinstance(meta.get("form"), bool) or meta["form"] <= 0:
        return "缺少龙形态配置"
    return None


def almighty_item_support(meta):
    """AlmightyConfigXML 一条 → 龙尊专属技能各句的建模状态（第 2 批 F2）。

    支持判断与运行时共用同一套原文识别（hero_hp_value / SUMMON_TEXT / PSYCHIC_TEXT），
    供 coverage 的「龙尊专属技能」一栏单独统计；不改总体建模状态口径。
    """
    if not isinstance(meta, dict):
        return {"available": False, "reason": "缺少龙尊技能配置", "items": []}
    hero = hero_hp_value(meta)
    summon_ok = _text(meta.get("summon")) == SUMMON_TEXT
    psychic_ok = _psychic_ok(meta.get("psychic"))
    form_ok = (isinstance(meta.get("form"), int) and not isinstance(meta.get("form"), bool)
               and meta["form"] > 0)
    return {"available": True, "reason": None, "items": [
        {"key": "hero", "label": "超级英雄技", "supported": hero is not None,
         "reason": None if hero is not None else "超级英雄效果暂未支持"},
        {"key": "summon", "label": "召唤技", "supported": summon_ok,
         "reason": None if summon_ok else "召唤效果暂未支持"},
        {"key": "psychic", "label": "通灵技", "supported": psychic_ok,
         "reason": None if psychic_ok else "通灵技原文暂未支持"},
        {"key": "form", "label": "龙形态配置", "supported": form_ok,
         "reason": None if form_ok else "缺少龙形态配置"},
    ]}


def _report(engine, unit, key, message):
    marker = (unit.uid, "携带:" + key)
    if marker not in engine.reported_conditions:
        engine.reported_conditions.add(marker)
        engine.unsupported(message, SOURCE)


def _hero_hp(engine, team):
    owners = [u for u in engine.units.values() if u.team == team and (u.spec.get("almighty") or {}).get("hero")]
    values = []
    for owner in owners:
        amount = hero_hp_value(owner.spec.get("almighty"))
        if amount is None:
            _report(engine, owner, "hero", "超级英雄技原文无法解析，生命加成未执行")
        else:
            values.append(amount)
    if len(owners) > 1:
        _report(engine, owners[0], "multihero", "同阵营多个超级英雄技叠加规则待验证，本次只结算一次")
    return values[0] if values else 0


def _book(unit):
    effects = unit.spec.get("book_effects") or {}
    if isinstance(effects, dict):
        effects = dict(effects)
        if "强化受伤降低" in (effects.get("desc") or "") or "强化受伤降低" in (effects.get("unsupported") or []):
            effects["enhanced_reduction"] = True
            effects["unsupported"] = [name for name in effects.get("unsupported") or [] if name != "强化受伤降低"]
        return effects
    texts = effects if isinstance(effects, list) else [effects]
    text = "；".join(texts)
    hp = re.search(r"生命值与生命上限提升(\d+(?:\.\d+)?)%", _text(text))
    block = re.search(r"每个大回合开始时获得(\d+)点\[格挡之力\]", _text(text))
    return {"hp_rate": float(hp.group(1)) / 100 if hp else 0,
            "block_per_round": int(block.group(1)) if block else 0,
            "enhanced_reduction": "强化受伤降低" in text, "unsupported": [], "desc": text}


def before_opening(engine):
    """书灵是主人效果，不创建附属单位；报告尚无数值规则的效果。"""
    for team in (0, 1):
        taken = {u.slot for u in engine.units.values() if u.team == team}
        has_summon = any(u.team == team and u.spec.get("summon") and engine.statuses.has(u.uid, "龙尊权能")
                         for u in engine.units.values())
        has_clone = any(side == team and any(trig["when"] == "开战" and any(
            eff.get("effect") == "创建伴生" and eff.get("kind") == "克隆" for eff in trig["do"])
            for trig in plugin["triggers"]) for plugin, side, _owner, _params in engine.bindings)
        if len(taken) == 8 and has_summon and has_clone:
            engine.warnings.append("阵营 %d 仅剩一个空位，克隆与天觉召唤先后待验证；本次按开战钩子顺序结算" % team)
    for unit in list(engine.units.values()):
        effects = _book(unit)
        if effects.get("hp_rate"):
            engine.raise_max_hp(unit.uid, effects["hp_rate"], "书灵")
        if effects.get("enhanced_reduction") and not engine.statuses.has(unit.uid, "强化受伤降低"):
            engine.add_status(unit.uid, Status("强化受伤降低", "书灵", tags=("灵初", "正面")), "书灵")
        for name in effects.get("unsupported") or []:
            _report(engine, unit, "书灵:" + name, "书灵效果[%s]尚未建模" % name)
        if unit.spec.get("book_race") and not (effects.get("hp_rate") or effects.get("block_per_round")
                                               or effects.get("enhanced_reduction") or effects.get("unsupported")):
            _report(engine, unit, "book", "书灵官方原文无法解析，效果未执行")


def after_opening(engine):
    """普通单位先结算自己的开战插件，再加超级英雄生命；天觉先含英雄生命再执行插件。"""
    amounts = {team: _hero_hp(engine, team) for team in (0, 1)}
    for owner in list(engine.units.values()):
        meta = owner.spec.get("almighty") or {}
        if not owner.spec.get("summon"):
            continue
        if _text(meta.get("summon")) != SUMMON_TEXT:
            _report(engine, owner, "summon", "天觉召唤原文无法解析，未执行召唤")
            continue
        create_summon(engine, owner, amounts[owner.team])
    for unit in list(engine.units.values()):
        initial = unit.spec.get("initial") or {}
        if initial.get("calibrated_hp") is not None:
            # R2-SIM-1（2026-12-05）：按战报真实开战 max_hp 校准过的单位，生命已经**就是真值**，
            # 英雄技定值、防暴率 ×1.25、超级英雄定值都不能再叠（否则会多出 5 万～十几万）。
            # 展示值与运行时基值在 `lineup.calibrate_opening_hp` 里一起换掉了，这里只需跳过结算。
            continue
        applied = bool(unit.spec.get("_summon_hero_applied"))
        # 定值生命按实测顺序结算（2026-12-05 SIM-1，bi_44822489160 逐只精确到个位）：
        # 英雄技定值 → 防暴率 ×1.25 → 超级英雄（7580/龙尊）定值。超级英雄的 5 万**不参与** ×1.25，
        # 旧写法把两者合成一笔加在 ×1.25 之前，防暴率 ≥200% 的单位每只多一点 12,500。
        normal = 0 if applied else (initial.get("hero_hp", 0) if initial.get("defer_hp") else 0)
        extra = 0 if applied else amounts[unit.team]
        anti = initial.get("anti_crit_hp_rate", 0) if initial.get("defer_hp") else 0
        if not normal and not extra and not anti:
            continue
        if engine._snapshot_hold(unit.uid, "英雄生命结算", SOURCE):
            continue
        if normal:
            unit.max_hp += normal
            if unit.alive:
                unit.hp += normal
        if normal or extra:
            # 事件顺序保持旧日志口径（英雄生命定值在防暴率提升之前），数值仍是两类定值之和。
            engine._emit({"type": "效果", "effect": "英雄生命定值", "unit": unit.uid,
                          "value": normal + extra, "source": SOURCE})
        if anti:
            engine.raise_max_hp(unit.uid, anti, "防暴率生命加成")
        if extra:
            unit.max_hp += extra
            if unit.alive:
                unit.hp += extra


def _ensure_summon_panel(engine, owner, template):
    """天觉模板完全没有面板时，按官方携带配置的比例复制主人面板（缺失回退，不冒充官方口径）。

    官方说明「唤梦之湮，召唤终湮灵出战，终湮灵拥有自身100%全属性和血量」里的**「自身」是召唤兽自己**
    （2026-10-09 规格第二节第 6 条三条实测：被召唤的 7573 = 2 ×（它自己的模板面板 + 5 万），
    换成主人 7580 的面板就对不上），所以模板自带面板（真实 PVP 阵容、试用模板、战报反解）时一律不动；
    只有手工/旧输入压根没给面板时才兜底，否则召唤兽会以「0 血 0 防」参战。
    """
    if isinstance(template.get("panel"), dict) and template["panel"]:
        return False
    panel = getattr(owner, "panel", None)
    if not isinstance(panel, dict) or not panel:
        return False
    inherit = template.get("carry_inherit") or {"stats_rate": 1.0, "hp_rate": 1.0,
                                                "source": "CarryConfigXML"}
    template["panel"] = inherited_panel(panel, inherit)
    template["panel_source"] = "主人面板按官方携带配置比例继承（模板完全没有面板时的回退，待验证）"
    engine.warnings.append("单位 %s 的天觉模板没有面板，按官方携带配置复制主人 %s 的面板（缺失回退，待验证）"
                           % (template.get("uid"), owner.uid))
    return True


def create_summon(engine, owner, hero_hp=None):
    """最大空位创建完整独立模板；已有战报单位保留，只有新单位执行自己的开战钩子。"""
    existing = next((u for u in engine.units.values() if (u.spec.get("relation") or {}).get("kind") == "天觉契约"
                     and u.spec["relation"].get("owner") == owner.uid), None)
    if existing is not None:
        return existing
    if not owner.alive or not engine.statuses.has(owner.uid, "龙尊权能"):
        _report(engine, owner, "nopower", "主人没有[龙尊权能]，天觉未召唤")
        return None
    template = owner.spec.get("summon")
    if not isinstance(template, dict):
        _report(engine, owner, "template", "缺少天觉独立模板，无法召唤")
        return None
    taken = {u.slot for u in engine.units.values() if u.team == owner.team}
    free = [slot for slot in range(9) if slot not in taken]
    if not free:
        _report(engine, owner, "full", "己阵没有空位，无法召唤天觉")
        return None
    uid = template["uid"] if template["uid"] not in engine.units else owner.uid + "#天觉契约"
    template = summon_spec(owner.spec, uid, free[-1])
    _ensure_summon_panel(engine, owner, template)
    unit = engine._new_unit(template)
    engine.initialize_entry(unit)
    amount = _hero_hp(engine, owner.team) if hero_hp is None else hero_hp
    initial = template.get("initial") or {}
    if initial.get("defer_hp"):
        amount += initial.get("hero_hp", 0)
    if not engine._snapshot_hold(unit.uid, "超级英雄生命", SOURCE):
        unit.max_hp += amount
        if unit.alive:
            unit.hp += amount
    engine.bindings.extend(engine._bind_spec(template))
    # 新单位的专属处理器和通灵器也独立装配，不继承主人。
    from .handlers import HandlerAPI, handler_for
    from . import psychic_runtime
    if template.get("psychic"):
        api = HandlerAPI(engine, uid)
        psychic_runtime.register(api, template["psychic"])
        engine.handler_bindings.append(api)
        engine.bound_psychics[owner.team].append(uid)
    registry = engine._handler_registry
    for hid in template.get("handlers") or []:
        mod = registry.get(int(hid.split(":")[1])) or handler_for(template, registry)
        if mod is not None:
            api = HandlerAPI(engine, uid)
            mod.register(api)
            engine.handler_bindings.append(api)
        else:
            _report(engine, owner, "handler:" + hid, "天觉处理器 %s 不存在" % hid)
    engine._emit({"type": "伴生", "unit": uid, "owner": owner.uid, "kind": "天觉契约", "slot": unit.slot,
                  "race_id": template.get("race_id"), "source": SOURCE})
    # fire 的 owner_only 防止其他单位开战天命、场景插件被重复结算。
    engine.fire("开战", actor=unit, owner_only=uid)
    return unit


def begin_round(engine):
    """第2、3大回合恢复与永久龙形态；不触发通灵，也不消耗通灵之魂。

    2026-11-25（B10）：龙化**不要求主人存活**。官方原文只写「若自身有[龙尊权能]状态」，
    没有「若自身存活」；11-25-13-22 的 1:2288 在 record 25 阵亡、R2 复活到 2,913,044
    （= 面板生命），同场天觉 1:2332 在 record 13 阵亡、R2 复活到 4,132,451（= 面板生命）。
    所以这里：主人阵亡时照样进入龙化、用 `heal(..., revive=True)` 原地复活到
    「100% 基础生命值上限」；天觉阵亡时同样复活（原有逻辑）。复活值优先取
    `known_base_hp`（面板生命 > 战报 R2/R3 复活读数 base_hp > 开战快照反推）。

    顺序按官方原文：先解除无法回血/[疗愈衰减]，再恢复生命（对死亡单位同样生效），
    复活成功后再挂[龙形态]与[抢占先机]，最后处理天觉契约精灵。
    """
    for owner in list(engine.units.values()):
        block = _book(owner).get("block_per_round") or 0
        if block and owner.alive:
            engine.add_counter(owner.uid, "格挡之力", block, "书灵")
        meta = owner.spec.get("almighty") or {}
        if not meta.get("psychic"):
            continue
        if not _psychic_ok(meta.get("psychic")):
            _report(engine, owner, "psychic", "龙尊通灵技原文无法解析，龙形态与恢复未执行")
            continue
        if engine.round not in (2, 3) or not engine.statuses.has(owner.uid, "龙尊权能"):
            continue
        owner_dead = not owner.alive
        # 官方顺序第 1 步：解除无法回血效果与[疗愈衰减]（死亡单位也要解，否则复活会被衰减扣）
        for status in list(engine.statuses.all(owner.uid)):
            if status.name in ("无法回血", "疗愈衰减") or status.params.get("no_heal") or "无法回血" in status.tags:
                engine.remove_status(owner.uid, status.name, SOURCE)
        # 官方顺序第 2 步：恢复自身 100% 基础生命值上限；阵亡时这条结算等于原地复活
        base = engine.known_base_hp(owner.uid)
        if base is not None:
            engine.heal(owner.uid, base, SOURCE, revive=owner_dead)
            if owner_dead and owner.alive:
                engine._emit({"type": "龙化复活", "unit": owner.uid, "hp": owner.hp,
                              "base_hp": base, "source": SOURCE})
        else:
            _report(engine, owner, "hp", "缺少主人基础生命，无法计算龙形态回血")
        if not owner.alive:
            # 复活失败（缺基础生命）：保持死亡，不再挂形态，避免状态落到尸体上
            _report(engine, owner, "revive", "主人阵亡且缺少基础生命，龙化复活未执行")
            continue
        # 官方顺序第 3 步：化身为龙形态（永久，技能永久替换）
        if not engine.statuses.has(owner.uid, "龙形态"):
            if not owner.spec.get("form_skills") or not meta.get("form"):
                _report(engine, owner, "form", "缺少官方龙形态技能模板，未执行变形")
            else:
                engine.add_status(owner.uid, Status("龙形态", SOURCE, tags=("正面",),
                                                   params={"form_race": meta["form"]}), SOURCE)
                # 本体普攻/超杀的子句随技能永久替换；天命、养成与已有状态仍保留。
                for index, (plugin, _team, holder, _params) in enumerate(engine.bindings):
                    if holder == owner.uid and re.match(r"^子句:\d+:(normal|ultimate):", plugin["id"]):
                        engine._binding_off.add(index)
                engine._emit({"type": "变身", "unit": owner.uid, "race_id": meta["form"],
                              "normal": owner.spec["form_skills"]["normal"]["id"],
                              "ultimate": owner.spec["form_skills"]["ultimate"]["id"],
                              "revived": bool(owner_dead), "source": SOURCE})
        # 官方顺序第 4 步：获得[抢占先机]
        engine.add_status(owner.uid, Status("抢占先机", SOURCE, tags=("灵初", "正面")), SOURCE)
        for child in list(engine.units.values()):
            if (child.spec.get("relation") or {}).get("kind") != "天觉契约" or child.spec["relation"].get("owner") != owner.uid:
                continue
            base = engine.known_base_hp(child.uid)
            if base is None:
                _report(engine, child, "hp", "缺少天觉基础生命，无法计算恢复")
                continue
            dead = not child.alive
            engine.heal(child.uid, base, SOURCE, revive=True)
            if dead and child.alive:
                engine._emit({"type": "龙化复活", "unit": child.uid, "hp": child.hp,
                              "base_hp": base, "source": SOURCE})
                # 官方天命「恢复生命值后」在天觉复活时同样生效，其他复活保持原有语义。
                engine.fire("回血后", target=child)
