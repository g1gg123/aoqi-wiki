"""图鉴职业编号解析、官方职业表与统一职业分组（P04）。

官方职业表 `JobTypeConfigXML`（battleconfig 内嵌 XML）是职业名称的唯一来源：编号两位，
十位 `type` 表示攻击类型（1/3 物理、2/4 魔法、0 无），个位是同一种职业的物魔两版；
`jcs` 是 30 项职业克制系数，不是本模块的内容。

职业编号（来自 `JobTypeConfigXML` 全表，见验收文档「配置证据」）：
    1 利爪/2 魔法/3 射击/4 治疗/5 平衡/6 肉盾 —— 普通攻击类型
    21/31 神速、22/32 神攻、23/33 神平衡、24/34 神盾 —— 基础职业
    26/36 神召唤师、28/38 神通灵师、29/39 超级英雄、40 天觉者
    17/18 赋能师、19/20 元素师（官方表名五行师）、40/41 天觉者、42/43 幻元师
    16 神职BOSS、25/35 神英雄、27/37 神巨人、30 备用7、7/8 英雄物理/魔法、9/10 召唤师物理/魔法、
    11/12 巨人物理/魔法、13 世界BOSS、14/15 龙骑物理/魔法

    19/20（五行师／界面叫元素师）与 42/43（幻元师）是**不同职业**：图鉴实例里元素通灵写 `20,38-33`、
    幻元通灵写 `42,28-23`／`43,38-33`，单幻元写 `43-31`。因此「元素师」与「幻元师」各自筛各自的编号，
    互不命中（规格 2026-10-12 第 1 节）。

图鉴记录的 `job` 字段是「-」分隔的多段复合职业（如 `38-32` = 魔法神通灵师 + 魔法神攻），
`base_job` 已有语义是「从左往右第一个基础职业」，本模块不改它，只在其上加分组与筛选。
"""
import re

# 基础职业名（job 编号个位 1–4）；插件条件与筛选里写的也是这几个名字
BASE_JOBS = ("神速", "神攻", "神平衡", "神盾")
_BASE_NAMES = {1: "神速", 2: "神攻", 3: "神平衡", 4: "神盾"}

# 真基础职业白名单（Wave 16 P0-1）：只有这 8 个**编号**是真基础职业。
# 不能按「个位 1–4」推断——1/2/3/4（利爪/魔法/射击/治疗）、11/13/14（巨人物理/世界BOSS/龙骑物理）、
# 42/43（物理/魔法幻元师）的个位也是 1–4，但它们**不是**基础职业；旧写法会把 42 判成神攻、43 判成神平衡，
# 全库 9,856 条图鉴记录里有 2,340 条（23.74%）因此错判（Wave 16 Phase 1 §2.2）。
_BASE_CODES = {
    21: "神速", 31: "神速",
    22: "神攻", 32: "神攻",
    23: "神平衡", 33: "神平衡",
    24: "神盾", 34: "神盾",
}

# 攻击类型：官方 `JobTypeConfigXML.type` 的十位。1/3 物理，2/4 魔法，0 无。
_ATTACK_OF_TENS = {"1": "物", "2": "魔", "3": "物", "4": "魔"}


def job_codes(job):
    if job is None or isinstance(job, bool) or not isinstance(job, (int, str)):
        return []
    if isinstance(job, int):
        return [job]
    try:
        return [int(part.strip()) for part in re.split(r"[-,]", job)]
    except ValueError:
        return []


def base_job(job):
    """复合职业从左向右跳过通灵师、超级英雄、幻元师、天觉者等非基础职业。

    只把真基础职业编号 {21/31, 22/32, 23/33, 24/34} 当作基础职业（Wave 16 P0-1）：图鉴 job 里还有
    「42 = 物理幻元师、43 = 魔法幻元师」这类**特殊职业**，个位也是 1–4，按个位推断会把昆吾 `42,28-23`
    判成神攻、亚咪 `43-31` 判成神平衡。旧写法全库错判 2,340/9,856 条（Wave 16 Phase 1 §2.2 / §2.5）。
    """
    for number in job_codes(job):
        if number < 0:
            return None
        if number in _BASE_CODES:
            return _BASE_CODES[number]
    return None


def is_speed(job):
    return any(number in (21, 31) for number in job_codes(job))


def has_job_code(job, codes):
    """复合职业里是否包含指定职业编号（两位数写法，如神召唤师 26/36、超级英雄 29/39）。"""
    return any(number in codes for number in job_codes(job))


# ---------------------------------------------------------------- 官方职业表

# 取不到 JobTypeConfigXML 时的兜底名称（只覆盖本仓库会用到的编号；缺的编号保留「未知职业 N」）。
FALLBACK_JOB_NAMES = {
    21: "物理神速", 31: "魔法神速", 22: "物理神攻", 32: "魔法神攻",
    23: "物理神平衡", 33: "魔法神平衡", 24: "物理神盾", 34: "魔法神盾",
    26: "物理神召唤师", 36: "魔法神召唤师", 28: "物理神通灵师", 38: "魔法神通灵师",
    29: "物理超级英雄", 39: "魔法超级英雄", 40: "物理天觉者", 41: "魔法天觉者",
    17: "物理赋能师", 18: "魔法赋能师", 19: "物理五行师", 20: "魔法五行师",
    42: "物理幻元师", 43: "魔法幻元师",
}


def job_name(code, job_types=None):
    """职业编号 → 官方名称；表里没有或没有表时用兜底名称，仍没有则「未知职业 N」。"""
    table = job_types or FALLBACK_JOB_NAMES
    item = table.get(code) or table.get(str(code))
    if isinstance(item, dict):
        name = item.get("nm") or item.get("name")
    else:
        name = item
    return str(name) if name else "未知职业 %s" % code


def attack_kind(job, job_types=None):
    """职业编号 → 「物」「魔」或 None（官方 type 十位；表缺项时退回编号十位）。"""
    table = job_types or {}
    item = table.get(str(job)) or table.get(job)
    tens = None
    if isinstance(item, dict):
        tens = str(item.get("type") or "")
    if not tens:
        tens = str(job)[:1] if len(str(job)) > 1 else ""
    return _ATTACK_OF_TENS.get(tens)


def base_job_of_code(code):
    """单个职业编号 → 基础职业名或 None（例如 31 → 神速、42 → None）。"""
    return _BASE_CODES.get(int(code))


# ---------------------------------------------------------------- UI 职业分组

# 基础组：官方基础职业（编号个位 1–4），UI 统一去掉物魔前缀
BASE_GROUP = (
    {"key": "神速", "codes": (21, 31)},
    {"key": "神攻", "codes": (22, 32)},
    {"key": "神平衡", "codes": (23, 33)},
    {"key": "神盾", "codes": (24, 34)},
)
# 特殊组：截图「特殊职业」的 7 项，编号取自 JobTypeConfigXML
SPECIAL_GROUP = (
    {"key": "赋能师", "codes": (17, 18)},
    {"key": "元素师", "codes": (19, 20)},
    {"key": "神召唤师", "codes": (26, 36)},
    {"key": "通灵师", "codes": (28, 38)},
    {"key": "超级英雄", "codes": (29, 39)},
    {"key": "天觉者", "codes": (40, 41)},
    {"key": "幻元师", "codes": (42, 43)},
)
# 双职组：截图「双职」的 7 项，按「同时具备两种特殊职业成分」匹配
DUAL_GROUP = (
    {"key": "元素英雄", "codes": ((19, 20), (29, 39))},
    {"key": "召唤英雄", "codes": ((26, 36), (29, 39))},
    {"key": "元素召唤", "codes": ((19, 20), (26, 36))},
    {"key": "元素通灵", "codes": ((19, 20), (28, 38))},
    {"key": "赋能通灵", "codes": ((17, 18), (28, 38))},
    {"key": "赋能召唤", "codes": ((17, 18), (26, 36))},
    {"key": "幻元通灵", "codes": ((42, 43), (28, 38))},
)
GROUP_NAMES = {"基础": tuple(x["key"] for x in BASE_GROUP),
               "特殊": tuple(x["key"] for x in SPECIAL_GROUP),
               "双职": tuple(x["key"] for x in DUAL_GROUP)}


def group_spec(kind, key):
    """按组别与名称取分组定义；不存在时返回 None。"""
    table = {"基础": BASE_GROUP, "特殊": SPECIAL_GROUP, "双职": DUAL_GROUP}.get(kind)
    for item in table or ():
        if item["key"] == key:
            return item
    return None


def pet_jobs(job, job_types=None):
    """图鉴 job 字段 → 结构化职业信息。

    返回 {"codes": [编号...], "base": 基础职业名或 None, "attack": 「物」/「魔」/None,
          "names": [官方名称...], "groups": {"基础": [...], "特殊": [...], "双职": [...]},
          "unknown": [表里查不到的编号...]}。
    `groups` 是**该单位命中的所有分组名**，供筛选直接使用；UI 与后端共用这一份规则。
    """
    codes = [c for c in job_codes(job) if c > 0]
    groups = {"基础": [], "特殊": [], "双职": []}
    for item in BASE_GROUP:
        if any(code in item["codes"] for code in codes):
            groups["基础"].append(item["key"])
    for item in SPECIAL_GROUP:
        if any(code in item["codes"] for code in codes):
            groups["特殊"].append(item["key"])
    for item in DUAL_GROUP:
        if all(any(code in part for code in codes) for part in item["codes"]):
            groups["双职"].append(item["key"])
    unknown = sorted(code for code in codes if not is_known_code(code, job_types))
    return {"codes": codes, "base": base_job(job), "attack": _attack_of(codes, job_types),
            "names": [job_name(code, job_types) for code in codes], "groups": groups,
            "unknown": unknown}


def is_known_code(code, job_types=None):
    """编号是否在官方职业表（或兜底表）里；未知编号不能猜名称。"""
    if job_types:
        return str(code) in job_types or code in job_types
    # 没有官方表时只认兜底表里的编号：以前还用「个位 1–4」兜底，等于把 1/2/3/4/11/13/14/42/43 都当成
    # 已知职业，与 base_job 的误判同源（Wave 16 P2-1）。
    return code in FALLBACK_JOB_NAMES


# ---------------------------------------------------------------- 布阵格显示（规格 §3.2）
#
# 显示层只做两件事：把编号翻成官方名称、把同一职业的物魔两版合并成一项。
# **不复用 `groups`**：`groups` 是筛选分组，`元素师`（19/20）与 `幻元师`（42/43）是不同编号的
# 不同职业，直接把分组名当职业名会凭空多出一个职业，也就是规格禁止的「虚构双职」。

# 神属性名称：与 `aoqi_sim/psychic.py::ELEMENTS` 同一份官方编号（21–28，含神幻 28）
ELEMENT_NAMES = {"21": "神草", "22": "神水", "23": "神火", "24": "神暗",
                 "25": "神光", "26": "神灵", "27": "神无极", "28": "神幻"}


def element_name(value):
    """属性编号 → 中文全称；空值或未知编号返回 None（显示层写「未知」，不猜）。"""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return ELEMENT_NAMES.get(text) or None


# 显示别名：官方表名 → 游戏界面叫法（去掉物魔前缀之后再映射）。
# 19/20 官方叫「物理/魔法五行师」，游戏界面叫「元素师」，是同一个职业（用户 2026-10-12 确认）。
DISPLAY_ALIASES = {"五行师": "元素师"}


def display_job_name(code, job_types=None):
    """职业编号 → 显示名（官方名称去掉「物理／魔法」前缀，再按 `DISPLAY_ALIASES` 映射别名）。

    `job_name`（官方原名）不改，内部规则不改；表里没有时保留「未知职业 N」，也不做别名映射。
    """
    name = job_name(code, job_types)
    if name.startswith("未知职业"):
        return name
    for prefix in ("物理", "魔法"):
        if name.startswith(prefix) and len(name) > len(prefix):
            name = name[len(prefix):]
            break
    return DISPLAY_ALIASES.get(name, name)


def display_jobs(job, job_types=None):
    """图鉴 job 字段 → 布阵格显示用的属性/职业信息（规格 §3.1）。

    - `base`：基础职业中文名（神速／神攻／神平衡／神盾），取不到为 None；
    - `special`：**全部**特殊职业，按编号逐一取官方名称再按显示名去重（物魔两版只留一项：
      19/20 →「元素师」、42/43 →「幻元师」，两者是**不同职业**，各自显示自己那一项）；
    - `dual`：双职组合名，只作补充标签，不替代 `special` 里的各项；
    - `known`：job 字段是否存在且能解析出编号（缺失/无法解析时显示层写「未知」）。
    """
    codes = [c for c in job_codes(job) if c > 0]
    known = bool(job is not None and str(job).strip() not in ("", "-")) and bool(codes) \
        and all(is_known_code(code, job_types) for code in codes)
    special, seen = [], set()
    for code in codes:
        if code in (21, 31, 22, 32, 23, 33, 24, 34):     # 仅真实基础编号，42/43 等不能按个位排除
            continue
        name = display_job_name(code, job_types)
        if name in seen:
            continue
        seen.add(name)
        special.append({"code": code, "name": name})
    info = pet_jobs(job, job_types)
    display_base = next((_BASE_NAMES[c % 10] for c in codes
                         if c in (21, 31, 22, 32, 23, 33, 24, 34)), None)
    return {"codes": codes, "base": display_base, "attack": info["attack"],
            "special": special, "special_names": [x["name"] for x in special],
            "dual": list(info["groups"]["双职"]), "unknown": list(info["unknown"]),
            "known": known}


def _attack_of(codes, job_types=None):
    for code in codes:
        kind = attack_kind(code, job_types)
        if kind:
            return kind
    return None


def hero_grantor(job, hero_skill, job_types=None):
    """是否具有官方超级英雄职业成分并带非零英雄技；返回 (是否, 原因)。"""
    info = pet_jobs(job, job_types)
    if "超级英雄" not in info["groups"]["特殊"]:
        return False, "没有官方超级英雄职业成分"
    if not hero_skill:
        return False, "没有非零英雄技"
    return True, ""


def summoner_rank(job, job_types=None):
    """召唤师资格排序键：官方神召唤师 0（优先），其他 1，非召唤师不返回。

    `summon_atlas` 里有官方召唤关系的其他特殊主体排在职业召唤师之后，由调用方判断。
    """
    info = pet_jobs(job, job_types)
    if "神召唤师" in info["groups"]["特殊"]:
        return 0
    if info["codes"]:
        return 1
    return None


def profession_options(job_types=None):
    """三组多选选项（UI 与后端共用）：[{kind, key, codes, names}]。"""
    out = []
    for kind, table in (("基础", BASE_GROUP), ("特殊", SPECIAL_GROUP), ("双职", DUAL_GROUP)):
        for item in table:
            codes = item["codes"]
            flat = []
            for part in codes:
                flat.extend(part if isinstance(part, tuple) else (part,))
            out.append({"kind": kind, "key": item["key"], "codes": list(flat),
                        "names": [job_name(code, job_types) for code in flat]})
    return out


def match_filter(info, base=(), special=(), dual=(), elements=None, element=None, text=None, name=""):
    """职业三组多选 + 属性 + 搜索词的组合筛选（UI 与后端共用同一规则）。

    - 同组多选取「或」，非空组之间取「且」，空组不限制；
    - 属性和搜索条件也取「且」；
    - `base`/`special`/`dual` 写分组名；`elements` 是允许的属性编号集合。
    """
    if base and not any(key in info["groups"]["基础"] for key in base):
        return False
    if special and not any(key in info["groups"]["特殊"] for key in special):
        return False
    if dual and not any(key in info["groups"]["双职"] for key in dual):
        return False
    if element is not None and elements is not None and str(element) not in elements:
        return False
    if text:
        if text.strip().lower() not in str(name or "").lower():
            return False
    return True


def parse_filter(query):
    """查询参数 → 筛选条件（`base`/`special`/`dual` 逗号分隔，`element` 逗号分隔，`q` 搜索词）。

    未知的分组名直接报错，避免拼错时静默返回全部。
    """
    out = {"base": [], "special": [], "dual": [], "elements": None, "element": None, "text": None}

    def pick(kind, key):
        if group_spec(kind, key) is None:
            raise ValueError("未知的%s分组：%s（可用：%s）" % (kind, key, "、".join(GROUP_NAMES[kind])))
        return key

    for field, kind in (("base", "基础"), ("special", "特殊"), ("dual", "双职")):
        for part in str(query.get(field) or "").split(","):
            part = part.strip()
            if part:
                out[field].append(pick(kind, part))
    raw = str(query.get("element") or "").strip()
    if raw:
        out["element"] = [x.strip() for x in raw.split(",") if x.strip()]
    q = str(query.get("q") or "").strip()
    if q:
        out["text"] = q
    return out
