"""技能子句翻译器：把固定句式的子句翻成插件触发器（设计见 docs/superpowers/specs/2026-10-03-clause-translator-design.md）。

只翻译能确定含义的写法：子句中任何一部分不认识，整条返回 None，留在「未建模」里，不猜测。
翻译结果一律标为「待验证」。
"""
import re

from .skills import PARAM_SCALE, parse_param
from .jobs import BASE_JOBS

# 「出手后」映射到引擎的「出手结算后」：基础气势（超杀清零）与「持续N次出手」的递减都在「出手后」钩子之后，
# 技能文字里的出手后效果应在它们之后生效（与雷 race6986 的处理一致）。
_TIMINGS = (
    (re.compile(r"^出手后$"), "出手结算后"),
    (re.compile(r"^出手前$"), "出手前"),
    (re.compile(r"^进入战斗时$"), "开战"),
    (re.compile(r"^大回合开始时$"), "大回合开始"),
    (re.compile(r"^前(\d+)个大回合开始时$"), "大回合开始"),
    (re.compile(r"^第(\d+)个大回合开始时$"), "大回合开始"),
)
# 主语 + 动词 → 选择器
_SUBJECTS = (
    ("令己阵所有存活精灵获得", "己阵全体"), ("令己阵所有精灵获得", "己阵全体"), ("令己阵全体精灵获得", "己阵全体"),
    ("令攻击目标获得", "目标"), ("令受击者获得", "目标"), ("令目标获得", "目标"),
    ("令自身获得", "自身"), ("获得", "自身"),
)
_HEAL = re.compile(r"^恢复自身(\d+(?:\.\d+)?)%基础生命值上限的生命值$")
_SHIELD = re.compile(r"^(?:自身)?(\d+(?:\.\d+)?)%基础生命值上限的灵盾值$")
_VIGOUR = re.compile(r"^(?:(\d+)点气势|气势(\d+)点)$")
_ENTRY = re.compile(r"^(?:(\d+)次)?\[([^\]·]+)(?:·([^\]]+))?\]$")
_EXTRA = ("连击", "二段连击", "连携")
# 状态名 → (标签, 参数名, 参数写法)；参数写法：pct 百分数、num 数值、None 不带参数
_STATUSES = {
    "伤害提升": (("灵初", "正面"), "value", "pct"),
    "受伤降低": (("灵初", "正面"), "value", "pct"),
    "受伤提升": (("灵初", "负面"), "value", "pct"),
    "暴伤提升": (("灵初", "正面"), "value", "pct"),
    "元素活化": (("正面",), None, None),
    "固伤提升": (("灵初", "正面"), "value", "num"),
    "固伤降低": (("灵初", "正面"), "value", "num"),
    "全伤提升": (("灵初", "正面"), "value", "num"),
    "战意激增": (("灵初", "正面"), "value", "pct"),
    "坚固防御": (("正面",), "value", "num"),
    "免疫": (("正面",), None, None),
    "隐身": (("正面",), None, None),
    "灵力枷锁": (("灵初", "负面"), None, None),
    "死亡复生": (("正面",), "hp_rate", "pct"),
}
_STACKABLE = "可叠加"
_DURATIONS = (
    (re.compile(r"^持续(\d+)个大回合$"), "大回合", None),
    (re.compile(r"^持续(\d+)次出手$"), "出手", None),
    (re.compile(r"^持续(\d+)次受击$"), "受击", None),
    (re.compile(r"^持续(\d+)个完整回合$"), "完整回合", None),
    (re.compile(r"^持续(\d+)个己阵完整回合$"), "完整回合", "己阵"),
    (re.compile(r"^持续(\d+)个敌阵完整回合$"), "完整回合", "敌阵"),
)
_LIMIT_ROUND = re.compile(r"^每个大回合可触发(\d+)次$")
_LIMIT_BATTLE = re.compile(r"^可触发(\d+)次$")
_STRENGTHEN_ANY = re.compile(r"需消耗(?:目标)?(\d+)点\[强化之力\]，否则失效")
_RESIST = re.compile(r"^目标可消耗(\d+)点\[抵抗之力\]令该效果无效$")
_PAREN = re.compile(r"（([^（）]*)）")


class _Reject(Exception):
    """子句中有不认识的部分。"""


def _split_top(text, seps):
    """在括号外按分隔符切分。"""
    parts, buf, depth = [], [], 0
    for ch in text:
        if ch == "（":
            depth += 1
        elif ch == "）":
            depth -= 1
        if depth == 0 and ch in seps:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return [p for p in parts if p]


def _annotations(text):
    """一段括号说明 → [(类别, 值)]；类别：duration / limit / cost / stack。"""
    out = []
    m = _STRENGTHEN_ANY.search(text)             # 「需消耗…，否则失效」本身带逗号，先整体取出
    if m is not None:
        out.append(("cost", {"kind": "强化之力", "value": int(m.group(1))}))
        text = text[:m.start()] + text[m.end():]
    for item in re.split(r"[，；]", text):
        item = item.strip()
        if not item:
            continue
        if item == _STACKABLE:
            out.append(("stack", True))
            continue
        for pattern, unit, side in _DURATIONS:
            m = pattern.match(item)
            if m:
                out.append(("duration", ({"unit": unit, "left": int(m.group(1))}, side)))
                break
        else:
            m = _LIMIT_ROUND.match(item) or _LIMIT_BATTLE.match(item)
            if m is None:
                m2 = _RESIST.match(item)
                if m2 is None:
                    raise _Reject(item)
                out.append(("cost", {"kind": "抵抗之力", "value": int(m2.group(1))}))
                continue
            out.append(("limit", {"per_round" if m.re is _LIMIT_ROUND else "per_battle": int(m.group(1))}))
    return out


def _status_effect(name, arg, charges, notes, selector):
    spec = _STATUSES.get(name)
    if spec is None:
        raise _Reject(name)
    tags, key, kind = spec
    effect = {"effect": "加状态", "name": name, "tags": list(tags), "max_stacks": 1}
    if key is not None:
        value = parse_param(arg) if arg is not None else None
        if value is None or (kind == "pct" and "%" not in arg) or (kind == "num" and "%" in arg):
            raise _Reject("%s 的参数 %s" % (name, arg))
        effect["params"] = {key: value * PARAM_SCALE.get(name, 1)}
    elif arg is not None:
        raise _Reject("%s 不应带参数" % name)
    if name == "死亡复生":                       # 恢复值按效果来源计算：只翻译给自己的复生
        if selector != "自身":
            raise _Reject("死亡复生的对象")
        effect["charges"] = charges or 1
    elif charges is not None:
        effect["charges"] = charges
    for kind_, value in notes:
        if kind_ == "duration":
            duration, side = value
            if side is not None and (side == "己阵") != (selector != "目标"):
                raise _Reject("完整回合的计数方与对象阵营不一致")
            effect["duration"] = duration
        elif kind_ == "cost":
            effect["cost"] = value
        elif kind_ == "stack":
            effect.pop("max_stacks")
    return effect


def make_status_effect(name, arg=None, clause=None):
    """按状态表生成自身状态积木，供「拥有[X]」词条装配复用；生成不了时返回 None。

    clause 是原句：紧跟在该词条后的括号说明（持续时间等）与前面的「N次」照子句翻译的规则读入，
    没有说明时是永久状态；说明里有认不出的内容（例如附带阵容条件）时返回 None。
    """
    charges, notes = None, ()
    if clause:
        token = "[%s]" % (name if arg is None else "%s·%s" % (name, arg))
        at = clause.find(token)
        if at >= 0:
            m = re.search(r"(\d+)次$", clause[:at])
            if m is not None:
                charges = int(m.group(1))
            m = re.match(r"（([^（）]*)）", clause[at + len(token):])
            if m is not None:
                try:
                    notes = _annotations(m.group(1))
                except _Reject:
                    return None
                if any(kind != "duration" for kind, _ in notes):
                    return None              # 次数限制、消耗等不是「拥有」状态本身的属性，不猜
    try:
        return _status_effect(name, arg, charges, notes, "自身")
    except _Reject:
        return None


def _object(obj, selector, notes):
    """一个宾语 → 积木。"""
    m = _ENTRY.match(obj)
    if m:
        charges = int(m.group(1)) if m.group(1) else None
        name, arg = m.group(2), m.group(3)
        if name in _EXTRA:
            if arg is not None or charges not in (None, 1) or any(k != "limit" for k, _ in notes):
                raise _Reject(name)
            return {"effect": "额外出手", "kind": name}
        return _status_effect(name, arg, charges, notes, selector)
    if any(k != "limit" for k, _ in notes):
        raise _Reject("说明不适用于 %s" % obj)
    m = re.match(r"^(\d+)点\[格挡之力\]$", obj)
    if m:
        return {"effect": "改计数", "name": "格挡之力", "value": int(m.group(1))}
    m = _VIGOUR.match(obj)
    if m:
        return {"effect": "改气势", "value": int(m.group(1) or m.group(2))}
    m = _SHIELD.match(obj)
    if m and selector == "自身":
        return {"effect": "加灵盾", "base_hp_rate": float(m.group(1)) / 100}
    raise _Reject(obj)


def _segment(seg, timing, leftovers=None):
    """一个动作片段（逗号分隔）→ (选择器, 积木列表, 触发限制列表)。"""
    seg = seg.strip()
    if seg.startswith("并"):
        seg = seg[1:]
    m = _HEAL.match(seg)
    if m:
        return "自身", [{"effect": "回血", "base_hp_rate": float(m.group(1)) / 100}], []
    for prefix, selector in _SUBJECTS:
        if seg.startswith(prefix):
            rest = seg[len(prefix):]
            break
    else:
        raise _Reject(seg)
    if selector == "目标" and timing not in ("出手前", "出手结算后"):
        raise _Reject("只有出手前或出手后有目标")
    effects, limits = [], []
    for part in _split_top(rest, "与、和"):
        notes = []
        for paren in _PAREN.findall(part):
            notes += _annotations(paren)
        obj = _PAREN.sub("", part).strip()
        try:
            effect = _object(obj, selector, notes)
        except _Reject:
            if leftovers is None:
                raise
            leftovers.append(part.strip())       # 部分翻译：这个宾语留作未建模
            continue
        limits += [v for k, v in notes if k == "limit"]
        effects.append(effect)
    if not effects:
        raise _Reject("片段内没有可翻译的宾语")
    # 片段末尾的括号说明属于片段内全部宾语（如「获得[A]与[B]（持续1个大回合）」）已随最后一个宾语处理；
    # 前面的宾语没有带说明时，状态持续时间不确定，拒绝翻译
    if len(effects) > 1:
        last = effects[-1]
        for e in effects[:-1]:
            if e["effect"] == "加状态" and last["effect"] == "加状态" and e.get("duration") != last.get("duration"):
                raise _Reject("并列状态的持续时间不明确")
    return selector, effects, limits


# 部分翻译只在正文（去掉括号说明后）没有整体条件时进行：条件会约束全部动作，丢掉一部分就改变了含义
_WHOLE_CONDITIONS = re.compile(r"若|则|概率|根据|每|否则|直到|期间")
_SCOPED_CONDITIONS = re.compile(r"概率|根据|每|直到|期间")


def _find_top_separator(text, separator):
    """查找不在括号说明内的分隔文字。"""
    depth = 0
    for i, ch in enumerate(text):
        if depth == 0 and text.startswith(separator, i):
            return i
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
    return None


def _conditional_conditions(text):
    """条件文本 → (成立条件, 否则条件或 None)。"""
    true_if, false_if, atoms = {}, {}, []
    for atom in text.split("且"):
        atom = atom.strip()
        if not atom:
            raise _Reject("空条件")
        if atom.startswith("攻击") and atom.endswith("精灵"):
            jobs = [job.strip() for job in atom[len("攻击"):-len("精灵")].split("或")]
            if not jobs or any(job not in BASE_JOBS for job in jobs):
                raise _Reject(atom)
            key, value, inverse = "target.base_job_in", jobs, "target.base_job_not_in"
        else:
            m = re.match(r"^自身(?:有|拥有)\[([^\]·]+)\]状态$", atom)
            if m:
                key, value, inverse = "owner.status", m.group(1), "owner.no_status"
            else:
                m = re.match(r"^目标有\[([^\]·]+)\]状态$", atom)
                if m:
                    key, value, inverse = "target.status", m.group(1), None
                elif atom in ("携带契约精灵", "自身携带契约精灵"):
                    key, value, inverse = "owner.has_contract", True, "owner.has_contract"
                else:
                    raise _Reject(atom)
        if key in true_if and true_if[key] != value:
            raise _Reject("同一条件无法重复表示")
        true_if[key] = value
        if inverse is not None:
            inverse_value = (not value) if key == "owner.has_contract" else value
            if inverse in false_if and false_if[inverse] != inverse_value:
                raise _Reject("同一条件无法重复表示")
            false_if[inverse] = inverse_value
        atoms.append((key, value))
    # 多个「且」的否则是逻辑「或」，当前插件条件只能表示「且」，不能安全地取反。
    if len(set((key, repr(value)) for key, value in atoms)) != 1:
        false_if = None
    elif any(key == "target.status" for key, _ in atoms):
        false_if = None
    return true_if, false_if


def _conditional_action(action, timing, cond):
    """一个条件分支的完整动作 → 一个触发器。"""
    action = action.strip()
    if action.startswith("额外"):
        action = action[len("额外"):].lstrip()
    if not action:
        raise _Reject("空动作")
    selector, effects, limits, bare = None, [], [], False
    for seg in _split_top(action, "，,"):
        part_selector, part_effects, part_limits = _segment(seg, timing)
        if selector is not None and selector != part_selector:
            raise _Reject("一个条件分支包含多个对象")
        selector = part_selector
        effects.extend(part_effects)
        if part_limits:
            limits.extend(part_limits)
        else:
            bare = True
    unique = []
    for item in limits:
        if item not in unique:
            unique.append(item)
    if len(unique) > 1 or (unique and bare):
        raise _Reject("触发限制不一致")
    trigger = {"when": timing, "if": dict(cond), "target": selector, "do": effects}
    if unique:
        trigger["limit"] = unique[0]
    return trigger


def _conditional_triggers(body, timing, cond, leftovers=None):
    """识别受支持的「若…则…，否则…」句式。"""
    if not body.startswith("若"):
        raise _Reject("不是条件句")
    split_then = _find_top_separator(body, "，则")
    if split_then is None:
        raise _Reject("条件句缺少则")
    condition_text = body[len("若"):split_then].strip()
    branches = body[split_then + len("，则"):].strip()
    split_else = _find_top_separator(branches, "，否则")
    if split_else is None:
        then_action, else_action = branches, None
    else:
        then_action = branches[:split_else].strip()
        else_action = branches[split_else + len("，否则"):].strip()
    true_cond, false_cond = _conditional_conditions(condition_text)
    if else_action is not None and any(key == "target.status" for key in true_cond):
        raise _Reject("目标状态条件不支持否则")
    then_if = dict(cond)
    then_if.update(true_cond)
    if false_cond is not None:
        else_if = dict(cond)
        else_if.update(false_cond)
    else:
        else_if = None
    branch_triggers, branch_leftovers = [], []
    try:
        branch_triggers.append(_conditional_action(then_action, timing, then_if))
    except _Reject:
        branch_leftovers.append("则" + then_action)
    if else_action is not None:
        if else_if is None:
            branch_leftovers.append("否则" + else_action)
        else:
            try:
                branch_triggers.append(_conditional_action(else_action, timing, else_if))
            except _Reject:
                branch_leftovers.append("否则" + else_action)
    if not branch_triggers:
        raise _Reject("没有可翻译的条件分支")
    if leftovers is not None:
        leftovers.extend(branch_leftovers)
    return branch_triggers


def translate_partial(clause, source, plugin_id, origin=None, *, skill_id=None):
    """能翻译的片段与宾语组成插件，不认识的留下：返回 (插件或 None, [未翻译的片段原文])。

    片段（逗号分隔）或并列宾语（与、和）不认识时单独留下，其余照常翻译；
    时机、整体条件或次数限制不明确时整条不翻译，返回 (None, [原文])。
    """
    if _WHOLE_CONDITIONS.search(_PAREN.sub("", clause)):
        leftovers = []
        try:
            plugin = _translate(clause, source, plugin_id, origin, skill_id, leftovers)
        except _Reject:
            return None, [clause]
        # 剩下的片段里还有修饰其他片段的整体条件（概率、每…、根据…、直到…、期间…）时，
        # 已翻译的部分可能也受它约束，整条放弃；只有独立的「若…则…」分支可以单独留下。
        if any(_SCOPED_CONDITIONS.search(_PAREN.sub("", x)) for x in leftovers):
            return None, [clause]
        if leftovers:
            plugin["note"] += "；部分翻译，未翻译：%s" % "；".join(leftovers)
        return plugin, leftovers
    leftovers = []
    try:
        plugin = _translate(clause, source, plugin_id, origin, skill_id, leftovers)
    except _Reject:
        return None, [clause]
    if any("可触发" in x for x in leftovers):    # 次数限制可能约束整条：丢掉它会让留下的部分不限次数
        return None, [clause]
    if leftovers:
        plugin["note"] += "；部分翻译，未翻译：%s" % "；".join(leftovers)
    return plugin, leftovers


def translate(clause, source, plugin_id, origin=None, *, skill_id=None):
    """一条子句（不带「普攻：」等前缀）→ 插件 dict，翻译不了返回 None。

    source：normal / ultimate / legend，普攻与超杀的「出手前/出手后」只在对应技能出手时触发。
    skill_id：技能簿技能只按技能 ID 翻译出手时机，其他时机不翻译。
    """
    try:
        return _translate(clause, source, plugin_id, origin, skill_id)
    except _Reject:
        return None


def _translate(clause, source, plugin_id, origin, skill_id, leftovers=None):
    text = clause.strip()
    if "\n" in text or "：" in text:
        raise _Reject("多段子句")
    head, sep, body = text.partition("，")
    if not sep:
        raise _Reject("没有时机")
    for pattern, when in _TIMINGS:
        m = pattern.match(head)
        if m:
            break
    else:
        raise _Reject(head)
    cond = {}
    if skill_id is not None and when not in ("出手前", "出手结算后"):
        raise _Reject("技能簿子句只支持出手时机")
    if when in ("出手前", "出手结算后"):
        cond["actor.is_owner"] = True
        if skill_id is not None:
            cond["skill.id"] = skill_id
        elif source in ("normal", "ultimate"):
            cond["skill.kind"] = source
    if m.groups():
        n = int(m.group(1))
        cond["round.lte"] = n
        if head.startswith("第"):
            cond["round.gte"] = n
    triggers = []
    if body.startswith("若"):
        conditional = _conditional_triggers(body, when, cond, leftovers)
        return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                "note": "由 aoqi_sim/clauses.py 自动翻译", "triggers": conditional}
    limits, bare = [], 0
    for seg in _split_top(body, "，"):
        try:
            selector, effects, seg_limits = _segment(seg, when, leftovers)
        except _Reject:
            if leftovers is None:
                raise
            leftovers.append(seg.strip())
            continue
        limits += seg_limits
        bare += not seg_limits
        if triggers and triggers[-1]["target"] == selector:
            triggers[-1]["do"] += effects
        else:
            triggers.append({"when": when, "if": dict(cond), "target": selector, "do": effects})
    if not triggers:
        raise _Reject("没有动作")
    unique = []
    for x in limits:
        if x not in unique:
            unique.append(x)
    if len(unique) > 1 or (unique and bare):     # 只有部分片段写了次数限制：适用范围不明确
        raise _Reject("触发限制不一致")
    if unique:
        if len(triggers) > 1:                    # 多个触发器各自计数，与「上述效果共可触发 N 次」不符
            raise _Reject("多个对象共享触发限制")
        triggers[0]["limit"] = unique[0]
    return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
            "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
            "note": "由 aoqi_sim/clauses.py 自动翻译", "triggers": triggers}
