"""养成编码解码（星神 / 天迹星轮 / 元魂 / 源兽神觉）、强化与抵抗之力计算、按来源自检。"""
import math
import re

SPECIALS = ["暴击率", "防暴率", "命中率", "闪避率", "破击率", "格挡率"]
STRENGTHEN = ("强化之力", "强化之力装备")
RESIST = ("抵抗之力", "抵抗之力装备")
# 自检：来源 → 服务器上该来源的特殊属性字段
CHECKS = [("stargod", "星神", "sgep"), ("badge", "元魂", "bep"), ("astrolabe", "天迹星轮", "aep")]
_PROP = re.compile(r"^(.+?)(\+-?|-)([0-9]+(?:\.[0-9]+)?)$")


def parse_props(s):
    """'暴击率+0.21#强化之力+100' → {'暴击率': 0.21, '强化之力': 100.0}；同名累加，无法解析的片段忽略。

    官方配置的降低项写作「超物防率-0.06」，也有「速度+-5」的写法，两者都按负数处理。
    """
    out = {}
    for part in (s or "").split("#"):
        m = _PROP.match(part.strip())
        if m:
            value = float(m.group(3)) * (-1 if "-" in m.group(2) else 1)
            out[m.group(1)] = out.get(m.group(1), 0.0) + value
    return out


def _ints(text, sep, n_min, n_max):
    parts = text.split(sep)
    if not n_min <= len(parts) <= n_max:
        raise ValueError(text)
    return [int(x) for x in parts]


def _name(table, did, what, warnings):
    if did in table:
        return table[did]["name"]
    warnings.append("%s编号 %d 在配置中找不到" % (what, did))
    return "未知(%d)" % did


def decode_stargod(code, cfg):
    items, warnings = [], []
    try:
        fields = [_ints(x, ":", 2, 3) for x in (code or "").split("#") if x]
    except ValueError:
        return [], ["星神编码格式不对：%r" % code]
    for idx, f in enumerate(fields, 1):
        did, level = f[0], f[1]
        if did == 0:
            continue
        star_id = f[2] if len(f) > 2 else did
        name = _name(cfg.stargod, did, "星神", warnings)
        lv = cfg.stargod.get(did, {}).get("levels", {}).get(level)
        if did in cfg.stargod and lv is None:
            warnings.append("星神 %s 没有 %d 级配置" % (name, level))
        star_name = ""
        if star_id != did:
            star_name = _name(cfg.stargod, star_id, "星神", warnings)
        items.append({"index": idx, "id": did, "name": name, "level": level, "star_id": star_id,
                      "star_name": star_name, "effect": lv["desc"] if lv else "",
                      "props": parse_props(lv["props"]) if lv else {}, "active": True})
    return items, warnings


def decode_astrolabe(code, cfg):
    items, warnings = [], []
    # 段号按编码里的原始位置计（空段 = 该位置没装，后面的位置不前移）
    try:
        segs = [(n, [_ints(x, ":", 2, 3) for x in seg.split("#")])
                for n, seg in enumerate((code or "").split("|"), 1) if seg]
    except ValueError:
        return [], ["天迹星轮编码格式不对：%r" % code]
    for n, seg in segs:
        for f in seg:
            did, lit = f[0], f[1] == 1
            d = cfg.astrolabe.get(did)
            name = _name(cfg.astrolabe, did, "天迹星轮", warnings)
            if len(f) == 2:
                items.append({"segment": n, "id": did, "name": name, "kind": d["kind"] if d else "",
                              "lit": lit, "twinkle": None, "active": lit,
                              "effect": d["basic"] if d else "", "props": {}})
            else:
                twinkle = f[2] == 1
                items.append({"segment": n, "id": did, "name": name, "kind": d["kind"] if d else "星灵",
                              "lit": lit, "twinkle": twinkle, "active": twinkle,
                              "effect": d["twinkle_desc"] if d else "",
                              "props": parse_props(d["twinkle_props"]) if d and twinkle else {}})
    return items, warnings


def decode_badge(code, cfg):
    items, warnings = [], []
    # 槽号按编码里的原始位置计（空槽或 `0:0` 占位都不让后面的槽前移）
    try:
        slots = [(n, [_ints(x, ":", 2, 2) for x in slot.split("#")])
                 for n, slot in enumerate((code or "").split("|"), 1) if slot]
        if any(len(s) > 2 for _n, s in slots):
            raise ValueError(code)
    except ValueError:
        return [], ["元魂编码格式不对：%r" % code]
    for n, slot in slots:
        for pos, (did, level) in enumerate(slot):
            if did == 0:
                continue
            d = cfg.badge.get(did)
            name = _name(cfg.badge, did, "元魂", warnings)
            if pos == 0:
                lv = d["levels"].get(level) if d else None
                if d and lv is None:
                    warnings.append("元魂 %s 没有 %d 级配置" % (name, level))
                items.append({"slot": n, "category": "元魂", "id": did, "name": name, "level": level,
                              "effect": lv["effect"] if lv else "",
                              "props": parse_props(lv["props"]) if lv else {}, "active": True})
            else:
                # 专属元魂的第二段是激活标记：0 表示尚未激活，属性不计入（已用背包面板核对）
                items.append({"slot": n, "category": "专属元魂", "id": did, "name": name, "level": None,
                              "effect": d["effect"] if d else "",
                              "props": parse_props(d["props"]) if d else {}, "active": level != 0})
    return items, warnings


def encode_stargod(slots):
    """星神槽列表 → 官方星神编码（`did:level` 或 `did:level:star_id`，`#` 分隔）。

    slots 是 [{"id", "level", "star_id"?}]，允许 None 或 {"id": 0} 表示空槽。
    至少要有 `did:level` 两段；万变槽的 `id != star_id` 时写第三段（见 decode_stargod）。
    中间的空槽写 `0:0` 占位（`decode_stargod` 按位置编号、跳过 0），后面的槽不前移；末尾空槽省略。
    """
    parts = []
    for slot in slots or []:
        did = int((slot or {}).get("id") or 0)
        if did == 0:
            parts.append("0:0")
            continue
        level = int(slot.get("level") or 0)
        star_id = int(slot.get("star_id") or did)
        if star_id != did:
            parts.append("%d:%d:%d" % (did, level, star_id))
        else:
            parts.append("%d:%d" % (did, level))
    while parts and parts[-1] == "0:0":
        parts.pop()
    return "#".join(parts)


def encode_astrolabe(segments):
    """天迹星轮 → 官方编码（段内 `#`，段间 `|`）。

    segments 是 [[{"id", "lit", "twinkle"?}]]，每段一个位置的星灵；核心/连结只有 `lit`
    （写成两段），普通星灵带 `twinkle`（写成三段）。
    **编号 0 是「星迹·核心」（官方配置里 defineId=0），不是空槽**：只有 None 才表示不写这一项。
    空位置写成空段（`|1:1#357:1:1`），`decode_astrolabe` 按原始段号解码，后面的位置不前移；末尾空段省略。
    """
    out = []
    for seg in segments or []:
        parts = []
        for item in seg or []:
            if not item:
                continue
            did = int(item.get("id") or 0)
            lit = 1 if item.get("lit") else 0
            if item.get("twinkle") is None:
                parts.append("%d:%d" % (did, lit))
            else:
                parts.append("%d:%d:%d" % (did, lit, 1 if item.get("twinkle") else 0))
        out.append("#".join(parts))
    while out and not out[-1]:
        out.pop()
    return "|".join(out)


def encode_badge(slots):
    """元魂槽列表 → 官方元魂编码（槽内 `#`，槽间 `|`）。

    slots 是 [{"id", "level", "exclusive_id"?, "exclusive_active"?}]：每槽第 1 项是通用元魂
    （`did:level`），第 2 项是专属元魂（`did:0/1`，0 表示未激活）。
    **只装专属元魂时必须保留通用位置的 `0:0` 占位**（`0:0#403:1`）：省略占位会让解码器把
    专属元魂当成第一段读成通用元魂（Codex 验收 F11，速度 +10 会丢）。
    中间的空槽同样写 `0:0` 占位（`decode_badge` 按原始槽号解码），后面的槽不前移；末尾空槽省略。
    """
    out = []
    for slot in slots or []:
        did = int((slot or {}).get("id") or 0)
        ex = int((slot or {}).get("exclusive_id") or 0)
        parts = ["%d:%d" % (did, int(slot.get("level") or 0)) if did else "0:0"]
        if ex:
            parts.append("%d:%d" % (ex, 1 if slot.get("exclusive_active") else 0))
        out.append("#".join(parts))
    while out and out[-1] == "0:0":
        out.pop()
    return "|".join(out)


def decode_shenjue(code, cfg):
    if not code:
        return None, []
    try:
        head, levels = code.split("|")
        did, star_plan, stage_plan = _ints(head, "#", 3, 3)
        star_level, stage_level = _ints(levels, ":", 2, 2)
    except ValueError:
        return None, ["源兽神觉编码格式不对：%r" % code]
    if did == 0:                      # 编号 0 表示没有源兽
        return None, []
    warnings = []
    name = _name(cfg.shenjue, did, "源兽神觉", warnings)
    return {"id": did, "name": name, "star_plan": star_plan, "stage_plan": stage_plan,
            "star_level": star_level, "stage_level": stage_level,
            "effect": cfg.shenjue.get(did, {}).get("desc", "")}, warnings


def _sum_props(items):
    total = {}
    for it in items:
        if it["active"]:
            for k, v in it["props"].items():
                total[k] = total.get(k, 0.0) + v
    return total


def _server_specials(raw, key):
    parts = str(raw.get(key) or "").split("#")
    if len(parts) != 6:
        return None
    try:
        return [float(x) for x in parts]
    except ValueError:
        return None


def _floor(total, keys):
    return int(math.floor(round(sum(total.get(k, 0.0) for k in keys), 6)))


def _summary(prog):
    sg = "、".join("%s%d%s" % (it["name"], it["level"], "(%s)" % it["star_name"] if it["star_name"] else "")
                  for it in prog["stargod"])
    traces = [it for it in prog["astrolabe"] if it["twinkle"] is not None]
    groups = [("闪耀", [it["name"] for it in traces if it["twinkle"]]),
              ("未闪耀", [it["name"] for it in traces if not it["twinkle"]])]
    ast = "；".join("%s：%s" % (title, "、".join(names)) for title, names in groups if names)
    sj = prog["shenjue"]
    sj_text = "%s 星%d 阶%d" % (sj["name"], sj["star_level"], sj["stage_level"]) if sj else ""
    slots = []
    for n in sorted({it["slot"] for it in prog["badge"]}):
        main = [it for it in prog["badge"] if it["slot"] == n and it["category"] == "元魂"]
        ex = [it for it in prog["badge"] if it["slot"] == n and it["category"] == "专属元魂"]
        text = "%s%d" % (main[0]["name"], main[0]["level"]) if main else ""
        if ex:
            text += ("+" if text else "") + ex[0]["name"]
        slots.append(text)
    return {"stargod": sg, "astrolabe": ast, "shenjue": sj_text, "badge": "；".join(slots)}


def _text(v):
    """AMF3 字段类型意外（int、list 等）时转成字符串，交给解码器按格式错误处理。"""
    if v is None or isinstance(v, str):
        return v
    return str(v)


def decode_pet(raw, cfg):
    """返回 (prog, warnings)，prog 的结构见设计文档 4.3。

    某个来源解码出问题（格式错误、编号或等级查不到）时，强化/抵抗之力不可信，记为 None，
    该来源也不再做自检（避免同一个根因重复报 warning）。
    """
    who = "%s（实例 %s）" % (raw.get("n", ""), raw.get("id"))
    warnings = []
    prog = {}
    unreliable = set()
    for key, fn, field in (("stargod", decode_stargod, "sgs"), ("astrolabe", decode_astrolabe, "astrolabe"),
                           ("badge", decode_badge, "badge")):
        prog[key], w = fn(_text(raw.get(field)), cfg)
        if w:
            unreliable.add(key)
        warnings += ["%s：%s" % (who, x) for x in w]
    prog["shenjue"], w = decode_shenjue(_text(raw.get("shenjue")), cfg)
    warnings += ["%s：%s" % (who, x) for x in w]

    total = _sum_props(prog["stargod"] + prog["astrolabe"] + prog["badge"])
    prog["strengthen_power"] = None if unreliable else _floor(total, STRENGTHEN)
    prog["resist_power"] = None if unreliable else _floor(total, RESIST)
    for key, title, field in CHECKS:
        server = _server_specials(raw, field)
        if server is None or key in unreliable:
            continue
        mine = _sum_props(prog[key])
        calc = [round(mine.get(k, 0.0), 4) for k in SPECIALS]
        if any(abs(a - b) > 0.005 for a, b in zip(calc, server)):
            warnings.append("%s 的%s特殊属性与服务器不一致：计算 %s，服务器 %s" % (who, title, calc, server))
    if raw.get("lss"):
        warnings.append("%s 带有传说石，强化/抵抗之力可能未计入传说石加成" % who)
    prog["summary"] = _summary(prog)
    return prog, warnings
