# -*- coding: utf-8 -*-
"""星轮**闪耀上限**（用户 2026-10-12 确认的产品规则）：共享校验、超限草稿与合法后的链路一致。

覆盖验收 U07–U14（新口径）：
- 计数口径：**闪耀的星灵（普通＋专属）≤ 3**；装备数量不设上限（每位置最多 1 颗）；
  未闪耀不占名额、点亮不占名额；**闪耀必须点亮**；核心／连结基座不是星灵、始终计入面板；
- 基座自动补齐：由方案编码出的星轮会补上核心 `0:1`／连结 `1:1`，基础来源（模板／背包）不改写；
- 来源覆盖：默认模板 5、背包、「沿用基础来源」、导入编码、localStorage 形状的 extras 都不能绕过
  （正式预览与运行共用同一份校验）；
- 超限草稿：完整显示真实装备与真实位置、无有效面板、可逐颗取消闪耀、不静默截断、不丢基座；
- 合法后：装备一览、面板预览、导出编码与运行实际装配一致。
"""
import json
import os
import urllib.parse

import pytest

from aoqi_client.panel import progression_props, template_codes
from aoqi_sim import lineup, scheme
from aoqi_sim.lineup import LineupError
from aoqi_sim.webserver import SimContext, _catalog, _unit_preview
from tests.sim.test_fifth_review_webserver import pet, rich_src
from tests.sim.test_lineup import WB, side
from tests.sim.test_trial_mode import RECIPE
from tests.sim.test_webserver import get, post, sim_server

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 模板 5 的星轮编码形状（官方模板口径）：核心 + 四个连结位置各一颗星灵 + 专属星灵 = **5 颗装备**。
# 官方一项星灵写成「编号:点亮:闪耀」，数字后缀表示**闪耀**的颗数（用户 2026-10-12 的新口径：
# 闪耀 ≤ 3 才合法，装备数量不设上限）。消掉中间某颗星灵时必须保留空位（`1:1`），
# 否则后面的位置会前移——这正是「保留真实位置索引」。
CODE2 = "0:1|1:1#357:1:1|1:1#353:1:1|1:1#351:1:0|1:1#355:1:0|420:1:0"      # 真实模板 5 的形状
CODE3 = "0:1|1:1#357:1:1|1:1#353:1:1|1:1#351:1:1|1:1#355:1:0|420:1:0"      # 恰好 3 颗闪耀
# 换三颗星灵闪耀、**不含**星灵·生命 357：生命率少 20%，用来证明面板真的跟着方案走
CODE3B = "0:1|1:1#357:1:0|1:1#353:1:1|1:1#351:1:1|1:1#355:1:1|420:1:0"
CODE4 = "0:1|1:1#357:1:1|1:1#353:1:1|1:1#351:1:1|1:1#355:1:1|420:1:0"      # 4 颗闪耀：超限
CODE5 = "0:1|1:1#357:1:1|1:1#353:1:1|1:1#351:1:1|1:1#355:1:1|420:1:1"      # 5 颗闪耀：超限
# 闪耀但未点亮（第二段 0、第三段 1）：真实背包 714 条星灵记录里 0 例外，必须拒绝
CODE_UNLIT = "0:1|1:1#357:0:1|1:1#353:1:0|1:1|1:1|420:1:0"


def recipe(astrolabe):
    out = list(RECIPE)
    out[12] = astrolabe
    return out


def quota_src(astrolabe=CODE2):
    """图鉴 6982/7577 的模板 5 星轮编码可替换（默认官方形状：5 颗装备、2 颗闪耀）。"""
    src = rich_src()
    src["ideals"]["PET_CONFIGS"]["6982"] = recipe(astrolabe)
    src["ideals"]["PET_CONFIGS"]["7577"] = recipe(astrolabe)
    return src


def base_codes(src, race=6982, wildcard=False):
    key = __import__("aoqi_client.panel", fromlist=["template_key"]).template_key(race, src["dictionary"])
    return template_codes((src.get("ideals") or {})["PET_CONFIGS"][key], 5, src["gift_names"], wildcard)


def segs_of(src, code):
    return scheme.segments_from_astrolabe_code(code, src["cfg"])


def extras_of(src, code):
    return json.dumps({"schemes": [{"astrolabe": segs_of(src, code)}], "scheme": 0})


@pytest.fixture
def ctx(tmp_path):
    return SimContext(ROOT, str(tmp_path / "cache"), 8001, loader=lambda: (quota_src(), {}))


@pytest.fixture
def api(tmp_path):
    srv, base = sim_server(tmp_path, loader=lambda: (quota_src(), {}), program_dir=ROOT)
    yield base, str(tmp_path)
    srv.shutdown()
    srv.server_close()


class _Sim(object):
    """只给需要的那几个方法：`/api/catalog` 与 `/api/unit-preview` 的实现只用 src()/plugins()/目录。"""

    def __init__(self, src):
        self._src = src
        self.roster_dir = os.path.join(ROOT, "没有这个目录")
        self.capture_dir = self.roster_dir

    def src(self):
        return self._src

    def plugins(self):
        return {}


# ---------------------------------------------------------------- 计数口径（U07/U08）

def test_只数闪耀且基座不是星灵():
    src = quota_src()
    quota = scheme.astrolabe_quota(segs_of(src, CODE2), src, 6982, src["cfg"])
    assert quota["limit"] == 3 and quota["used"] == 2 and quota["twinkle"] == 2
    assert quota["over"] is False and quota["draft"] is False            # 官方模板形状：合法
    assert quota["equipped"] == 5 and quota["positions"] == 5            # 装备 5 颗、5 个星灵位置
    assert quota["normal"] == 2 and quota["exclusive"] == 0
    bases = [x for x in quota["stars"] if x["base"]]
    assert [x["id"] for x in bases] == [0, 1, 1, 1, 1]                   # 核心 + 四个连结基座
    assert quota["errors"] == []


def test_未闪耀不占名额点亮也不占名额():
    src = quota_src()
    # 官方模板形状：装备 5 颗、只闪耀 2 颗 → 合法
    quota = scheme.astrolabe_quota(segs_of(src, CODE2), src, 6982, src["cfg"])
    assert quota["used"] == 2 and quota["over"] is False
    # 恰好 3 颗闪耀：到上限但仍合法
    quota3 = scheme.astrolabe_quota(segs_of(src, CODE3), src, 6982, src["cfg"])
    assert quota3["used"] == 3 and quota3["over"] is False and quota3["equipped"] == 5
    # 第四颗闪耀：超限；装备数量仍是 5（没有卸下任何星灵）
    quota4 = scheme.astrolabe_quota(segs_of(src, CODE4), src, 6982, src["cfg"])
    assert quota4["used"] == 4 and quota4["over"] is True and quota4["draft"] is True
    assert quota4["equipped"] == 5
    assert any("闪耀星灵 4/3" in e for e in quota4["errors"])


def test_闪耀必须点亮():
    """`闪耀=1 且 点亮=0` 一律拒绝：真实背包 714 条星灵记录里 0 例外。"""
    src = quota_src()
    quota = scheme.astrolabe_quota(segs_of(src, CODE_UNLIT), src, 6982, src["cfg"])
    assert quota["used"] == 1 and quota["over"] is False
    assert quota["draft"] is True, "闪耀未点亮必须是草稿"
    assert any("闪耀但没有点亮" in e and "357" in e for e in quota["errors"]), quota["errors"]
    assert any("闪耀但没有点亮" in e for e in scheme.validate_scheme(
        {"astrolabe": segs_of(src, CODE_UNLIT)}, src, 6982, src["cfg"]))


def test_两段写法按未闪耀处理():
    """`twinkle` 为 None（旧方案里出现的两段写法）按未闪耀；点亮照旧看第二段。"""
    src = quota_src()
    segments = [[{"id": 0, "lit": True}], [{"id": 1, "lit": True}, {"id": 357, "lit": True}]]
    quota = scheme.astrolabe_quota(segments, src, 6982, src["cfg"])
    assert quota["used"] == 0 and quota["equipped"] == 1 and quota["errors"] == []
    star = [x for x in quota["stars"] if not x["base"]][0]
    assert star["twinkled"] is False and star["counted"] is False and star["lit"] is True


def test_无法识别的编号按闪耀标记原样计数并报中文原因():
    src = quota_src()
    segments = [[{"id": 0, "lit": True}],
                [{"id": 9999, "lit": True, "twinkle": True}],
                [{"id": 1, "lit": True}, {"id": 357, "lit": True, "twinkle": True}],
                [{"id": 1, "lit": True}, {"id": 353, "lit": True, "twinkle": True}]]
    quota = scheme.astrolabe_quota(segments, src, 6982, src["cfg"])
    assert quota["used"] == 3, "不认识的编号的闪耀标记被丢掉（少算了）"
    assert any("无法识别的星轮编号" in e and "9999" in e for e in quota["errors"])
    # 认不出的编号照样占闪耀名额；这里再闪耀一颗就超限
    more = [[{"id": 1, "lit": True}, {"id": 351, "lit": True, "twinkle": True}]] + segments[1:]
    assert scheme.astrolabe_quota(more, src, 6982, src["cfg"])["over"] is True


def test_位置许可与可编辑性来自配置():
    src = quota_src()
    positions = scheme.astrolabe_allowed(src, 6982, src["cfg"])
    # slot_role 是位置本身的作用（专属星灵位置的作用仍是「星灵」），kind 才是配置里的类别
    assert [p["slot_role"] for p in positions] == ["核心", "连结", "连结", "连结", "连结", "星灵"]
    assert positions[5]["kind"] == "专属星灵" and positions[5]["exclusive"] is True
    assert positions[0]["editable"] is False                        # 核心只放星迹·核心
    assert positions[1]["editable"] is True and 357 in positions[1]["allowed"]
    assert 355 in positions[1]["allowed"]                           # 连结位置许可全部非专属星灵
    assert positions[5]["allowed"] == [420]                         # 专属只认自己的
    assert "非专属星灵" in positions[1]["note"]


def test_方案校验拒绝第四颗闪耀并保留基座位置():
    src = quota_src()
    errors = scheme.validate_scheme({"astrolabe": segs_of(src, CODE4)}, src, 6982, src["cfg"])
    assert any("闪耀星灵 4/3" in e for e in errors), errors
    assert scheme.validate_scheme({"astrolabe": segs_of(src, CODE3)}, src, 6982, src["cfg"]) == []


def test_装备数量不设三的上限():
    """官方模板 5 是 5 颗装备、2 颗闪耀：装备数量不再是阻断条件（规格 §1.3）。"""
    src = quota_src()
    assert scheme.validate_scheme({"astrolabe": segs_of(src, CODE2)}, src, 6982, src["cfg"]) == []
    quota = scheme.astrolabe_quota(segs_of(src, CODE2), src, 6982, src["cfg"])
    assert quota["equipped"] == 5 and quota["positions"] == 5


# ---------------------------------------------------------------- 基座自动补齐（规格 §1.2）

def test_方案编码自动补齐核心与连结基座():
    src = quota_src()
    cfg = src["cfg"]
    # 只给星灵（没有基座）：encode 后核心 0:1、**每个**连结位置 1:1 都在（空位也要补）
    scheme_only = [[], [{"id": 357, "lit": True, "twinkle": True}], [],
                   [{"id": 351, "lit": True, "twinkle": False}], [], [{"id": 420, "lit": True, "twinkle": False}]]
    codes = scheme.scheme_codes({"astrolabe": scheme_only}, {}, src, 6982, cfg)
    assert codes["astrolabe"] == "0:1|1:1#357:1:1|1:1|1:1#351:1:0|1:1|420:1:0"
    # 已有基座但没点亮：点亮被强制为 1（用户不能取消基座点亮）；缺的位置照样补齐
    with_base = [[{"id": 0, "lit": False}], [{"id": 1, "lit": False}, {"id": 357, "lit": True, "twinkle": True}]]
    assert scheme.scheme_codes({"astrolabe": with_base}, {}, src, 6982, cfg)["astrolabe"] \
        == "0:1|1:1#357:1:1|1:1|1:1|1:1"
    # 卸下全部星灵 = 只清星灵，基座照常补齐（不是空编码）
    assert scheme.scheme_codes({"astrolabe": []}, {}, src, 6982, cfg)["astrolabe"] \
        == "0:1|1:1|1:1|1:1|1:1"
    assert scheme.validate_scheme({"astrolabe": []}, src, 6982, cfg) == []


def test_基础来源的原始编码不被改写():
    """背包与模板的原始编码是服务器真实数据：规范化只在**方案**这一层做。"""
    src = quota_src()
    base = base_codes(src)
    codes, info = lineup.unit_build(src, "p0", {}, 6982, dict(base), "左阵 0 号格单位")
    assert base["astrolabe"] == CODE2, "基础来源的原始编码被改写了"
    assert codes["astrolabe"] == CODE2
    assert info["panel"] is not None and info["panel"]["生命"] > 0
    assert info["scheme_used"] is None                       # 空方案：不替换任何来源


def test_基座补齐与图鉴位置一致且面板等于原始模板():
    src = quota_src()
    cfg = src["cfg"]
    original = scheme.segments_from_astrolabe_code(CODE2, cfg)
    stripped = [[it for it in seg if scheme._astrolabe_table(it["id"], cfg).get("kind") not in ("核心", "连结")]
                for seg in original]
    codes = scheme.scheme_codes({"astrolabe": stripped}, {}, src, 6982, cfg)
    assert codes["astrolabe"] == CODE2


# ---------------------------------------------------------------- 来源不能绕过

def test_默认模板的闪耀数量与真实数据一致(ctx):
    """官方模板 5 是 5 颗装备、2 颗闪耀：**不再**是超限草稿（规格 §0/§1.5）。"""
    src = ctx.src()
    codes, info = lineup.unit_build(src, "p0", {}, 6982, base_codes(src), "左阵 0 号格单位")
    quota = scheme.astrolabe_quota_from_code(codes["astrolabe"], src, 6982, src["cfg"])
    assert quota["used"] == 2 and quota["over"] is False
    assert info["scheme_drafts"] == []
    assert info["panel"] is not None and info["panel"]["生命"] > 0


def test_取消闪耀后沿用基础来源合法且编码保留真实位置(ctx):
    src = ctx.src()
    base = base_codes(src)
    # 把模板的第 3 颗星灵取消闪耀（第 3 段 1 → 0），其余原样
    segs = segs_of(src, CODE2)
    segs[3][1] = dict(segs[3][1], twinkle=False)
    extra = {"schemes": [{"astrolabe": segs}], "scheme": 0}
    codes, info = lineup.unit_build(src, "p0", extra, 6982, dict(base), "左阵 0 号格单位")
    assert codes["astrolabe"] == "0:1|1:1#357:1:1|1:1#353:1:1|1:1#351:1:0|1:1#355:1:0|420:1:0"
    assert codes["stargod"] == base["stargod"], "改动星灵不该动星神"
    assert info["panel"] is not None and info["panel"]["生命"] > 0
    assert info["scheme_used"] and "astrolabe" in info["scheme_used"]


def test_方案自己给了星轮时不重复报两条(ctx):
    src = ctx.src()
    extra = {"schemes": [{"astrolabe": segs_of(src, CODE4)}], "scheme": 0}
    with pytest.raises(LineupError) as exc:
        lineup.unit_build(src, "p0", extra, 6982, base_codes(src), "左阵 0 号格单位")
    hits = [e for e in exc.value.details if "闪耀星灵 4/3" in e]
    assert len(hits) == 1, hits


# ---------------------------------------------------------------- 预览：超限草稿 ↔ 合法

def test_预览超限返回可修正草稿而不是有效面板(ctx):
    src = ctx.src()
    out = _unit_preview(ctx, {"extras": extras_of(src, CODE4)}, "6982")
    assert out["valid"] is False and out["over_limit"] is True
    assert out["panel"] is None and out["overridden"] is None and out["initial"] is None
    assert out["panel_source"] == "配置超限，仅供查看"
    assert any("闪耀星灵 4/3" in e for e in out["errors"])
    quota = out["astrolabe_quota"]
    assert quota["used"] == 4 and quota["limit"] == 3 and quota["over"] is True
    assert quota["equipped"] == 5
    # 完整显示真实装备：核心/连结基座与五个星灵都在，位置索引按原始段号（不压缩）
    astro = out["equipment"]["astrolabe"]
    assert [(x["id"], x["position_index"], x["base"]) for x in astro] == [
        (0, 0, True), (1, 1, True), (357, 1, False), (1, 2, True), (353, 2, False),
        (1, 3, True), (351, 3, False), (1, 4, True), (355, 4, False), (420, 5, False)]
    assert [x["counted"] for x in astro if not x["base"]] == [True, True, True, True, False]
    # 结构化方案仍按真实位置回填（界面据此逐颗取消闪耀）
    assert [len(seg) for seg in out["scheme"]["astrolabe"]] == [1, 2, 2, 2, 2, 1]
    assert out["astrolabe_positions"][0]["editable"] is False


def test_预览默认模板五颗装备二颗闪耀为合法(ctx):
    out = _unit_preview(ctx, {}, "6982")
    assert out["valid"] is True and out["overridden"] is not None
    quota = out["astrolabe_quota"]
    assert quota["used"] == 2 and quota["equipped"] == 5 and quota["over"] is False
    assert [x["id"] for x in out["equipment"]["astrolabe"] if x["counted"]] == [357, 353]
    assert [x["position_index"] for x in out["equipment"]["astrolabe"] if x["base"]] == [0, 1, 2, 3, 4]
    assert out["panel_source"] == "模板5"


def test_预览取消闪耀后合法且面板装备一致(ctx):
    src = ctx.src()
    out = _unit_preview(ctx, {"extras": extras_of(src, CODE3)}, "6982")
    assert out["valid"] is True and out["overridden"] is not None
    quota = out["astrolabe_quota"]
    assert quota["used"] == 3 and quota["over"] is False
    assert [x["id"] for x in out["equipment"]["astrolabe"] if x["counted"]] == [357, 353, 351]
    # 生效面板跟着方案走：换成另外三颗闪耀的星灵（不含星灵·生命 +20%），生命随之变化
    other = _unit_preview(ctx, {"extras": extras_of(src, CODE3B)}, "6982")
    assert other["valid"] is True
    assert out["overridden"]["生命"] > other["overridden"]["生命"], "面板没有跟着星灵变化（可能还叠加着旧来源）"
    assert out["panel_source"] == "当前养成方案"


def test_预览的超限判定与运行共用同一份校验(ctx):
    """预览说合法就必须能构建：同一 extras 直接走 side_build，面板逐字段一致。"""
    src = ctx.src()
    extra = {"schemes": [{"astrolabe": segs_of(src, CODE3)}], "scheme": 0}
    out = _unit_preview(ctx, {"extras": json.dumps(extra)}, "6982")
    assert out["valid"] is True
    one = {"formation": {"ps": [{"p": 0, "r": 6982}], "sc": {}}, "extras": {"p0": extra}, "affix": 0,
           "scene_plugins_off": [], "scene_plugins_add": [], "pvp": None}
    units, _prog, _w, _info = lineup.side_build(src, one, 0, {})
    assert units[0]["panel"]["生命"] == out["overridden"]["生命"]
    assert _info[units[0]["uid"]]["scheme_drafts"] == []                # 三颗闪耀方案不是草稿


def test_导入编码与localStorage形状的extras都不能绕过(ctx):
    src = ctx.src()
    # （a）导入编码：progression 里的星轮编码含四颗闪耀
    out = _unit_preview(ctx, {"progression": json.dumps({"astrolabe": CODE4})}, "6982")
    assert out["valid"] is False and any("闪耀星灵 4/3" in e for e in out["errors"])
    # （b）localStorage 形状的 extras：schemes 里直接写四颗闪耀
    out = _unit_preview(ctx, {"extras": extras_of(src, CODE4)}, "6982")
    assert out["valid"] is False and out["astrolabe_quota"]["used"] == 4
    # （c）多套方案合计不能绕过：当前方案自己合法才有效，第四颗作为草稿保留不阻断
    schemes = [{"astrolabe": segs_of(src, CODE3)}, {"astrolabe": segs_of(src, CODE4)}]
    out = _unit_preview(ctx, {"extras": json.dumps({"schemes": schemes, "scheme": 1})}, "6982")
    assert out["valid"] is False and out["astrolabe_quota"]["used"] == 4
    out = _unit_preview(ctx, {"extras": json.dumps({"schemes": schemes, "scheme": 0})}, "6982")
    assert out["valid"] is True and out["astrolabe_quota"]["used"] == 3
    # 未启用的那套方案仍然被诊断出来（可保留修正，但不能切换成有效配置）
    assert any("方案 2" in d and "闪耀星灵 4/3" in d for d in out["scheme_drafts"]), out["scheme_drafts"]


def test_篡改的星轮编码解析不出时不当成零颗(ctx):
    """坏编码不能被当成「0 颗星灵」放行：纯函数直接报解析失败，请求也拒绝。"""
    src = ctx.src()
    quota = scheme.astrolabe_quota_from_code("坏编码", src, 6982, src["cfg"])
    assert quota["unparsed"] is True and quota["used"] == 0
    assert any("无法解析" in e for e in quota["errors"]), quota["errors"]
    # 覆盖编码里的坏星轮不能退回「沿用基础来源」被静默接受
    with pytest.raises(LineupError) as exc:
        _unit_preview(ctx, {"progression": json.dumps({"astrolabe": "坏编码"})}, "6982")
    assert any("无法解析" in e for e in exc.value.details), exc.value.details


# ---------------------------------------------------------------- 运行入口（HTTP）

def _body(extras=None):
    return {"scene": "精灵试用", "n": 1, "seed": 3,
            "left": side([{"p": 0, "r": 6982}], extras or {}),
            "right": side([{"p": 4, "r": 166645}], {"p4": WB})}


def test_运行接受默认模板的五颗装备二颗闪耀(api):
    base, _tmp = api
    status, data = post(base + "/api/simulate", _body())
    assert status == 200, data


def test_运行拒绝篡改的四颗闪耀(api):
    base, _tmp = api
    src = quota_src()
    status, data = post(base + "/api/simulate",
                        _body({"p0": {"schemes": [{"astrolabe": segs_of(src, CODE4)}], "scheme": 0}}))
    assert status == 400
    assert any("闪耀星灵 4/3" in e for e in data["details"]), data


def test_运行拒绝闪耀未点亮的方案(api):
    base, _tmp = api
    src = quota_src()
    segs = segs_of(src, CODE2)
    segs[1][1] = dict(segs[1][1], lit=False)                  # 闪耀但未点亮
    status, data = post(base + "/api/simulate", _body({"p0": {"schemes": [{"astrolabe": segs}], "scheme": 0}}))
    assert status == 400
    assert any("闪耀但没有点亮" in e for e in data["details"]), data


def test_运行接受取消到三颗闪耀的方案并真的按三颗装配(api):
    base, tmp = api
    src = quota_src()
    extra = {"schemes": [{"astrolabe": segs_of(src, CODE3)}], "scheme": 0}
    status, data = post(base + "/api/simulate", _body({"p0": extra}))
    assert status == 200, data
    with open(os.path.join(tmp, "output", *data["run"].split("/"), "input.json"), encoding="utf-8") as stream:
        inp = json.load(stream)
    unit = [u for u in inp["units"] if u["uid"] == "0:100"][0]
    assert unit["panel"]["生命"] > 0
    # 正式预览与运行输入必须是同一份面板与插件清单（同一份共享校验 + 同一条构建链路）
    query = urllib.parse.urlencode({"race_id": 6982, "team": 0, "slot": 0, "role": "main",
                                    "extras": json.dumps({"p0": extra})})
    pstatus, _ctype, raw = get(base + "/api/unit-preview?" + query)
    prev = json.loads(raw)
    assert pstatus == 200 and prev["valid"] is True and prev["astrolabe_quota"]["used"] == 3
    for key in ("生命", "速度", "超物攻", "超魔攻", "超物防", "超魔防"):
        assert prev["overridden"][key] == unit["panel"][key], key
    ids = [x.get("id") if isinstance(x, dict) else x for x in (unit.get("plugins") or [])]
    assert sorted(prev["plugins"]) == sorted(ids)


def test_预览接口返回超限草稿也完整给出装备(api):
    base, _tmp = api
    status, _ctype, raw_body = get(base + "/api/unit-preview?race_id=6982&extras="
                                   + urllib.parse.quote(json.dumps(
                                       {"schemes": [{"astrolabe": scheme.segments_from_astrolabe_code(
                                           CODE4, quota_src()["cfg"])}], "scheme": 0})))
    data = json.loads(raw_body)
    assert status == 200 and data["valid"] is False
    assert data["panel"] is None and data["astrolabe_quota"]["used"] == 4
    assert [x["id"] for x in data["equipment"]["astrolabe"] if x["counted"]] == [357, 353, 351, 355]


# ---------------------------------------------------------------- PVP 背包来源

def test_PVP背包来源的四颗闪耀也被拒绝():
    roster = {"pets": [{"instance_id": 9001, "race_id": 6982, "name": "甲", "level": 120, "power": 100,
                        "hp": 1000000, "speed": 700, "super_phy_atk": 1, "super_mag_atk": 2,
                        "super_phy_def": 3, "super_mag_def": 4,
                        "raw": {"sgs": "66:8:66", "badge": "", "astrolabe": CODE4, "ns": 106982,
                                "us": "206982"}}]}
    src = quota_src()
    from aoqi_client.formation_code import encode
    code = encode({"v": 0, "sc": {}, "ps": [{"p": 0, "r": 6982}]})
    errors = lineup._validate_decoded_formation(src, code, roster, None)
    assert any("星灵配额" in e and "背包来源" in e for e in errors), errors


def test_PVP背包来源的官方形状不再报错():
    """背包真实数据是 4–5 颗装备、最多 3 颗闪耀：新口径下应当直接合法（规格 §1.5）。"""
    roster = {"pets": [{"instance_id": 9001, "race_id": 6982, "raw": {"sgs": "66:8:66", "badge": "",
                                                                     "astrolabe": CODE2}}]}
    src = quota_src()
    from aoqi_client.formation_code import encode
    code = encode({"v": 0, "sc": {}, "ps": [{"p": 0, "r": 6982}]})
    errors = lineup._validate_decoded_formation(src, code, roster, None)
    assert not any("星灵配额" in e for e in errors), errors


def test_PVP方案取消到三颗闪耀后背包来源不再报错():
    roster = {"pets": [{"instance_id": 9001, "race_id": 6982, "raw": {"sgs": "66:8:66", "badge": "",
                                                                     "astrolabe": CODE4}}]}
    src = quota_src()
    from aoqi_client.formation_code import encode
    code = encode({"v": 0, "sc": {}, "ps": [{"p": 0, "r": 6982}]})
    extras = {"p0": {"schemes": [{"astrolabe": segs_of(src, CODE3)}], "scheme": 0}}
    errors = lineup._validate_decoded_formation(src, code, roster, None, extras=extras)
    assert not any("星灵配额" in e for e in errors), errors


# ---------------------------------------------------------------- 图鉴显示信息（U01/U02 的数据面）

def test_catalog补足属性与职业显示信息():
    rows = {p["race_id"]: p for p in _catalog(_Sim(quota_src()), {})["pets"]}
    row = rows[6982]
    assert row["element_name"] == "神水" and row["element_known"] is True
    assert row["base_job"] == "神速"                     # job 39,31 → 第一个基础职业成分是 31 神速
    assert row["job_known"] is True
    assert row["special_names"] == ["超级英雄"]           # 官方名去掉物魔前缀，不虚构双职
    assert [x["code"] for x in row["special_jobs"]] == [39]


def test_元素师与幻元师是不同职业只显示各自那一项():
    """规格 2026-10-12 第 1 节：19/20 是元素师（官方表名五行师）、42/43 是幻元师。

    旧断言把 19/20 同时当成「元素师」与「幻元师」（同编号别名），已按新口径更正：
    19 只显示元素师、42 只显示幻元师，筛选也互不命中。
    """
    src = quota_src()
    src["dictionary"]["7002"] = pet(7002, "元素师", "19", "22", astrolabeDefine="")
    src["dictionary"]["7007"] = pet(7007, "幻元师", "42,28-23", "23", astrolabeDefine="")
    rows = {p["race_id"]: p for p in _catalog(_Sim(src), {})["pets"]}
    element, phantom = rows[7002], rows[7007]
    # 筛选分组各命中自己的职业，不互相命中
    assert element["job_groups"]["特殊"] == ["元素师"]
    assert element["special_names"] == ["元素师"], element["special_names"]
    assert element["dual_groups"] == []
    assert phantom["job_groups"]["特殊"] == ["通灵师", "幻元师"]   # 分组名顺序按分组定义表
    assert phantom["special_names"] == ["幻元师", "神通灵师"], phantom["special_names"]
    assert phantom["dual_groups"] == ["幻元通灵"]
    # 按分组名筛选也互不命中（其余精灵用桩图鉴里已有的，只断言这两只的归属）
    phantom_hits = {p["race_id"] for p in _catalog(_Sim(src), {"special": "幻元师"})["pets"]}
    element_hits = {p["race_id"] for p in _catalog(_Sim(src), {"special": "元素师"})["pets"]}
    assert 7007 in phantom_hits and 7002 not in phantom_hits
    assert 7002 in element_hits and 7007 not in element_hits
    assert 7007 in {p["race_id"] for p in _catalog(_Sim(src), {"dual": "幻元通灵"})["pets"]}
    assert 7007 not in {p["race_id"] for p in _catalog(_Sim(src), {"dual": "元素通灵"})["pets"]}


def test_图鉴条目的职业官方名与显示名分开():
    """第一轮验收修正 1：精灵库副标题要显示游戏界面名，而筛选/配置仍依赖官方原名。

    `job_names` 保持官方原名（含「物理/魔法五行师」）；`job_display_names` 是按同一批编号
    逐个走 `jobs.display_job_name` 的显示名（19/20 → 元素师）。
    """
    from aoqi_sim import jobs
    src = quota_src()
    src["dictionary"]["7002"] = pet(7002, "元素师", "19", "22", astrolabeDefine="")
    src["dictionary"]["7005"] = pet(7005, "召唤元素", "20,38-33", "23", astrolabeDefine="")
    rows = {p["race_id"]: p for p in _catalog(_Sim(src), {})["pets"]}
    # 19/20 单职业
    row = rows[7002]
    assert row["job_names"] == ["物理五行师"]                    # 官方原名不变
    assert row["job_display_names"] == ["元素师"], row["job_display_names"]
    # 逗号 + 短横线混写的复合职业：逐个编号都给出显示名，编号顺序与 job_codes 一致
    multi = rows[7005]
    assert multi["job_codes"] == [20, 38, 33]
    assert multi["job_names"] == ["魔法五行师", "魔法神通灵师", "魔法神平衡"]
    assert multi["job_display_names"] == ["元素师", "神通灵师", "神平衡"], multi["job_display_names"]
    # 与后端显示函数逐个编号的结果严格一致（前端不再自己拼）
    for code, shown in zip(multi["job_codes"], multi["job_display_names"]):
        assert jobs.display_job_name(code, src.get("job_types")) == shown
    # 未知编号照样给「未知职业 N」，不静默丢弃
    src["dictionary"]["7006"] = pet(7006, "未知职业", "77", "22", astrolabeDefine="")
    unknown = {p["race_id"]: p for p in _catalog(_Sim(src), {})["pets"]}[7006]
    assert unknown["job_display_names"] == ["未知职业 77"]


def test_星灵条目带回basic供前端显示不写死百分数():
    """第一轮验收修正 4：普通星灵 basic 是「全属性率+0.02」、**专属星灵是「全属性率+0.05」**。

    `/api/progression` 的星灵条目必须原样带回 `basic`，前端按它显示「未闪耀（只计全属性 +N%）」；
    不能写死 +2%（否则专属星灵会显示错）。这里只核对**接口数据**，不碰面板公式。
    """
    from tests.client.test_progression import CFG
    from tests.sim.test_fifth_review_webserver import rich_src

    # `/api/progression` 的 `entries[].basic` 来自 scheme.astrolabe_entries（官方 basicBuff）
    rows = {e["id"]: e for e in scheme.astrolabe_entries(CFG)}
    assert rows[357]["basic"] == "全属性率+0.02"         # 普通星灵
    assert rows[420]["basic"] == "全属性率+0.05"         # 专属星灵（用户 2026-10-12 核对）
    assert rows[357]["exclusive"] is False and rows[420]["exclusive"] is True

    # 真实配置里同样成立（普通星灵 105 条 +2%、12 条 +5%，专属星灵 371 条全是 +5%）
    src = rich_src()
    cfg = src["cfg"]
    real = {e["id"]: e for e in scheme.astrolabe_entries(cfg)}
    assert real[357]["basic"] == "全属性率+0.02" and real[420]["basic"] == "全属性率+0.05"
    excl_basics = {e["basic"] for e in scheme.astrolabe_entries(cfg) if e["exclusive"]}
    assert excl_basics == {"全属性率+0.05"}, excl_basics        # 专属星灵没有 +2% 的
    # 面板计算没有被这条显示链改动：两个星灵的点亮基础率分别是 +2% / +5%
    props_normal, _w = progression_props(None, None, "0:1|1:1#357:1:0", cfg)
    props_excl, _w = progression_props(None, None, "0:1|1:1|420:1:0", cfg)
    assert props_normal["全属性率"] == pytest.approx(0.15 + 0.03 + 0.02)   # 核心 + 连结 + 普通星灵
    assert props_excl["全属性率"] == pytest.approx(0.15 + 0.03 + 0.05)     # 核心 + 连结 + 专属星灵


def test_catalog按race取非灵初记录且未知字段不猜():
    src = quota_src()
    src["dictionary"]["9001"] = {"groupRaceId": 6982, "attributes": "99", "job": "77",
                                 "orgName": "皮肤甲", "norSkillNo": 0, "ultSkillNo": 0}
    data = _catalog(_Sim(src), {"race": "9001"})
    assert [p["race_id"] for p in data["pets"]] == [9001]
    row = data["pets"][0]
    assert row["name"] == "皮肤甲" and row["base_race_id"] == 6982
    assert row["element_name"] is None and row["element_known"] is False   # 未知属性编号不猜名称
    assert row["job_known"] is False                                       # 未知职业编号不猜名称
    assert row["special_names"] == ["未知职业 77"]                          # 不静默丢弃，也不冒充已知职业


# ---------------------------------------------------------------- U13/U14 往返与同步

def test_导出编码与生效方案一致(ctx):
    src = ctx.src()
    codes = scheme.scheme_codes({"astrolabe": segs_of(src, CODE3)}, {}, src, 6982, src["cfg"])
    assert codes["astrolabe"] == CODE3
    back = scheme.scheme_from_codes(src, 6982, codes, src["cfg"])
    assert [len(seg) for seg in back["astrolabe"]] == [1, 2, 2, 2, 2, 1]
    assert scheme.astrolabe_quota(back["astrolabe"], src, 6982, src["cfg"])["used"] == 3


def test_取消闪耀后装备面板与插件都按当前方案(ctx):
    """U14：取消闪耀后没有旧基础来源的星灵残留（装备与面板同步更新）。"""
    src = ctx.src()
    a = _unit_preview(ctx, {"extras": extras_of(src, CODE3)}, "6982")
    b = _unit_preview(ctx, {"extras": extras_of(src, CODE3B)}, "6982")
    assert a["valid"] and b["valid"]
    assert a["overridden"]["生命"] > b["overridden"]["生命"]            # 星灵·生命（生命率 +20%）真的进面板
    assert [x["id"] for x in a["equipment"]["astrolabe"] if x["counted"]] == [357, 353, 351]
    assert [x["id"] for x in b["equipment"]["astrolabe"] if x["counted"]] == [353, 351, 355]
    # 两份方案的面板来源都标「当前养成方案」，不是基础来源
    assert a["panel_source"] == b["panel_source"] == "当前养成方案"
