"""养成（星神 / 天迹星轮 / 元魂）→ 单位插件项，并把等级说明里的数值解析成插件参数。

编码由 `aoqi_client.progression` 解码：只取 `active` 为真的条目（星神与元魂第一段的等级项永远生效，
专属元魂第二段的 0 表示未激活，星灵要闪烁才生效）。已建模的条目变成 `{"id", "params"}`，
未建模的「战斗效果」按「星神：名称（N级）」记名进 `sources.unmodeled`；「面板」条目
（属性已由 props 计入面板）与「无效果」条目都不记，也不挂插件。

等级参数用一张显式解析表 `_PARSE`：插件 ID → [(参数名, 正则, 缩放)]，正则取自该等级的说明原文。
取不到就用插件声明的默认值，并把这一项记成未建模，附带原因。
"""
import re

from aoqi_client.progression import decode_astrolabe, decode_badge, decode_stargod

from .progression_catalog import catalog

# 插件 ID → [(参数名, 说明原文里的正则, 缩放)]；缩放把百分比写法换成小数、把「万」换成点。
# 未列出的参数（如专属元魂固定的 5%）直接取插件默认值。正则在说明原文（8 级默认值也是 8 级原文）
# 上匹配，所以同一张表既能解析等级说明，也能校验默认值。
_PARSE = {
    "星神:弑戮无赦": (("min", r"增加攻击伤害:(\d+(?:\.\d+)?)%-", 0.01),
                  ("max", r"增加攻击伤害:\d+(?:\.\d+)?%-(\d+(?:\.\d+)?)%", 0.01)),
    "星神:诛敌不息": (("min", r"增加攻击伤害:(\d+(?:\.\d+)?)%-", 0.01),
                  ("max", r"增加攻击伤害:\d+(?:\.\d+)?%-(\d+(?:\.\d+)?)%", 0.01)),
    "星神:皇威破军": (("value", r"暴击伤害倍率:(\d+(?:\.\d+)?)%", 0.01),),
    "星神:神怒裂穹": (("value", r"暴击伤害倍率:(\d+(?:\.\d+)?)%", 0.01),),
    "星神:神圣守护": (("value", r"受到的任何伤害:(\d+(?:\.\d+)?)%", 0.01),),
    "元魂:觉醒增伤": (("value", r"伤害\+(\d+(?:\.\d+)?)%", 0.01),),
    "元魂:觉醒减伤": (("value", r"减伤\+(\d+(?:\.\d+)?)%", 0.01),),
    "星神:气贯星河": (("gain", r"额外获得(\d+(?:\.\d+)?)点气势", 1.0),),
    "星神:天煞孤星": (("vapour", r"降低气势:(\d+(?:\.\d+)?)点", 1.0),
                  ("damage", r"受到(\d+(?:\.\d+)?)万点毁灭伤害", 10000.0)),
    # 乘胜追击：只有后半句的参数（前半句在 7、8 级是 0%，未实现）
    "星神:乘胜追击": (("crit", r"暴击率提升[：:]?(\d+(?:\.\d+)?)%", 0.01),),
    # 福虎佑灵：后半句的双防百分比；8 级写作「提升双防：48%」，1–6 级写作「提升双防:0%」
    "星神:福虎佑灵": (("value", r"提升双防[：:](\d+(?:\.\d+)?)%", 0.01),),
}

_SOURCE = (("stargod", "星神", decode_stargod), ("astrolabe", "星灵", decode_astrolabe),
           ("badge", "元魂", decode_badge))


def _params_from_spec(pid, effect, defaults):
    """按 _PARSE 从说明原文取值；返回 (参数, 原因列表)。取不到的参数保留默认值。"""
    out, reasons = dict(defaults), []
    for name, pattern, scale in _PARSE.get(pid, ()):
        if name not in defaults or defaults[name] is None:
            continue
        m = re.search(pattern, effect or "")
        if m is None:
            reasons.append("%s 的参数 %s 取不到（说明：%s）" % (pid, name, effect or "空"))
            continue
        out[name] = round(float(m.group(1)) * scale, 6)
    return out, reasons


def _decode(codes, cfg):
    """三类编码 → {来源: 生效条目列表}；某一类解码失败时只记 warning，不影响其余两类。"""
    out, warnings = {}, []
    for key, source, fn in _SOURCE:
        code = (codes or {}).get(key)
        if not code:
            out[key] = []
            continue
        try:
            items, w = fn(code, cfg)
        except AttributeError:
            # 正常的 ProgConfig 四张表齐全；配置对象残缺（如测试桩）时跳过这一来源，
            # 不要让一个来源的解码错误带走其他两类。
            out[key] = []
            warnings.append("%s 的配置缺失，这一来源的养成效果未装配" % source)
            continue
        warnings += ["%s编码：%s" % (source, x) for x in w]
        out[key] = [it for it in items if it.get("active")]
    return out, warnings


def progression_items(codes, cfg, plugins, catalog_items=None):
    """养成编码 → (单位插件项列表, 未建模名称列表, 警告列表)。

    codes 是 {"stargod", "astrolabe", "badge"} 的编码文本，可以缺项；plugins 是 `load_dir`
    的结果（{插件ID: 插件}），用它判断哪些条目已建模、并取参数的默认值。
    未建模名称形如「星神：弑戮无赦（8级）」，按出现顺序去重。

    `catalog_items` 缺省时走 `progression_catalog.catalog`（进程内版本化缓存，R2-SIM-3）：
    同一份资源 + 同一套插件库只算一次，这里是**只读**消费（只建索引、不改元素）。
    """
    items = catalog_items if catalog_items is not None else catalog(cfg, plugins)
    by_pid = {("%s:%s" % (it["source"], it["name"])): it for it in items}
    decoded, warnings = _decode(codes, cfg)
    out, unmodeled = [], []
    for key, source, _fn in _SOURCE:
        for it in decoded.get(key) or []:
            pid = "%s:%s" % (source, it["name"])
            entry = by_pid.get(pid)
            if entry is None:
                # 配置、catalog 与 decode 用的是同一份配置，正常取得到；取不到说明编号异常，
                # 按未建模记名，不能静默丢弃。
                entry = {"category": "战斗效果", "plugin": None, "shared": None}
            if entry["category"] != "战斗效果":
                continue                     # 面板与无效果条目：不挂插件，也不记未建模
            label = "%s：%s（%s）" % (source, it["name"],
                                    "%s级" % it["level"] if it.get("level") is not None else "专属")
            if entry["plugin"] is None:
                if label not in unmodeled:
                    unmodeled.append(label)
                continue
            use = entry.get("shared") or pid      # 同文案的多条条目共用一份规范插件
            defaults = dict((plugins.get(use) or {}).get("params") or {})
            params, reasons = _params_from_spec(use, it.get("effect"), defaults)
            if reasons:
                if label not in unmodeled:
                    unmodeled.append(label)
                warnings += reasons
            if params:
                out.append({"id": use, "params": params})
            elif use not in out:
                out.append(use)
    return out, unmodeled, warnings
