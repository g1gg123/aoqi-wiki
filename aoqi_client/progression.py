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
    try:
        segs = [[_ints(x, ":", 2, 3) for x in seg.split("#")] for seg in (code or "").split("|") if seg]
    except ValueError:
        return [], ["天迹星轮编码格式不对：%r" % code]
    for n, seg in enumerate(segs, 1):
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
    try:
        slots = [[_ints(x, ":", 2, 2) for x in slot.split("#")] for slot in (code or "").split("|") if slot]
        if any(len(s) > 2 for s in slots):
            raise ValueError(code)
    except ValueError:
        return [], ["元魂编码格式不对：%r" % code]
    for n, slot in enumerate(slots, 1):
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
