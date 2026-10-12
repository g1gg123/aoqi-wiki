# -*- coding: utf-8 -*-
"""星灵三颗上限（用户 2026-10-11 确认的产品规则）：共享校验、超限草稿与合法后的链路一致。

覆盖验收 U07–U14：
- 计数口径：普通 ＋ 专属 ≤ 3，未点亮也占名额，核心／连结基座不占名额；
- 来源覆盖：默认模板 5、背包、「沿用基础来源」、导入编码、localStorage 形状的 extras 都不能绕过
  （正式预览与运行共用同一份校验）；
- 超限草稿：完整显示真实装备与真实位置、无有效面板、可逐颗卸到三颗、不静默截断、不丢基座；
- 合法后：装备一览、面板预览、导出编码与运行实际装配一致。
"""
import json
import os
import urllib.parse

import pytest

from aoqi_client.panel import template_codes
from aoqi_sim import lineup, scheme
from aoqi_sim.lineup import LineupError
from aoqi_sim.webserver import SimContext, _catalog, _unit_preview
from tests.sim.test_fifth_review_webserver import pet, rich_src
from tests.sim.test_lineup import WB, side
from tests.sim.test_trial_mode import RECIPE
from tests.sim.test_webserver import get, post, sim_server

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 模板 5 的星轮编码：官方模板含「核心 + 四个连结位置各一颗星灵 + 专属星灵」= 5 颗（旧数据口径）。
# 消掉中间某颗星灵时必须保留空位（`1:1`），否则后面的位置会前移——这正是「保留真实位置索引」。
CODE5 = "0:1|1:1#357:1:1|1:1#353:1:1|1:1#351:1:1|1:1#355:1:1|420:1:1"
CODE4 = "0:1|1:1#357:1:1|1:1#353:1:1|1:1#351:1:1|1:1|420:1:1"
CODE3 = "0:1|1:1#357:1:1|1:1#353:1:1|1:1|1:1|420:1:1"
CODE3B = "0:1|1:1#351:1:1|1:1#355:1:1|1:1|1:1|420:1:1"


def recipe(astrolabe):
    out = list(RECIPE)
    out[12] = astrolabe
    return out


def quota_src(astrolabe=CODE5):
    """图鉴 6982/7577 的模板 5 星轮编码可替换（默认五颗，用来复现旧数据超限）。"""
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

def test_普通与专属合计计数且基座不占名额():
    src = quota_src()
    quota = scheme.astrolabe_quota(segs_of(src, CODE5), src, 6982, src["cfg"])
    assert quota["limit"] == 3 and quota["used"] == 5 and quota["over"] is True
    assert quota["normal"] == 4 and quota["exclusive"] == 1          # 420 是专属星灵
    bases = [x for x in quota["stars"] if not x["counted"]]
    assert [x["id"] for x in bases] == [0, 1, 1, 1, 1]              # 核心 + 四个连结基座
    assert any("已装备 5/3 颗星灵" in e for e in quota["errors"])


def test_未点亮的星灵仍然占名额():
    src = quota_src()
    code = "0:1|1:1#357:1:0|1:1#353:1:0|1:1#351:1:0|1:1|1:1"
    quota = scheme.astrolabe_quota(segs_of(src, code), src, 6982, src["cfg"])
    assert quota["used"] == 3 and quota["over"] is False
    # 官方编码第三段（twinkle/闪耀）是点亮标记；未点亮照样占名额
    assert [x["active"] for x in quota["stars"] if x["counted"]] == [False, False, False]
    quota4 = scheme.astrolabe_quota(segs_of(src, code.replace("|1:1|1:1", "|1:1#355:1:0|1:1")),
                                   src, 6982, src["cfg"])
    assert quota4["used"] == 4 and quota4["over"] is True            # 取消点亮不能规避上限


def test_无法识别的编号按占名额处理并报中文原因():
    src = quota_src()
    quota = scheme.astrolabe_quota([[{"id": 0, "lit": True}], [{"id": 9999, "lit": True}]],
                                   src, 6982, src["cfg"])
    assert quota["used"] == 1, "不认识的编号被当成基座绕过了名额"
    assert any("无法识别的星轮编号" in e and "9999" in e for e in quota["errors"])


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


def test_方案校验拒绝第四颗并保留基座位置():
    src = quota_src()
    errors = scheme.validate_scheme({"astrolabe": segs_of(src, CODE4)}, src, 6982, src["cfg"])
    assert any("已装备 4/3 颗星灵" in e for e in errors), errors
    assert scheme.validate_scheme({"astrolabe": segs_of(src, CODE3)}, src, 6982, src["cfg"]) == []


# ---------------------------------------------------------------- 来源不能绕过

def test_默认模板五颗被共享校验拒绝(ctx):
    src = ctx.src()
    with pytest.raises(LineupError) as exc:
        lineup.unit_build(src, "p0", {}, 6982, base_codes(src), "左阵 0 号格单位")
    assert any("已装备 5/3 颗星灵" in e and "沿用基础来源" in e for e in exc.value.details), exc.value.details


def test_卸到三颗后沿用基础来源合法且编码保留真实位置(ctx):
    src = ctx.src()
    base = base_codes(src)
    extra = {"schemes": [{"astrolabe": segs_of(src, CODE3)}], "scheme": 0}
    codes, info = lineup.unit_build(src, "p0", extra, 6982, dict(base), "左阵 0 号格单位")
    assert codes["astrolabe"] == CODE3, "方案没有原样生效（位置索引必须保留）"
    assert codes["stargod"] == base["stargod"], "卸载星灵不该动星神"
    assert info["panel"] is not None and info["panel"]["生命"] > 0
    assert info["scheme_used"] and "astrolabe" in info["scheme_used"]


def test_方案自己给了星轮时不重复报两条(ctx):
    src = ctx.src()
    extra = {"schemes": [{"astrolabe": segs_of(src, CODE4)}], "scheme": 0}
    with pytest.raises(LineupError) as exc:
        lineup.unit_build(src, "p0", extra, 6982, base_codes(src), "左阵 0 号格单位")
    hits = [e for e in exc.value.details if "已装备 4/3 颗星灵" in e]
    assert len(hits) == 1, hits


# ---------------------------------------------------------------- 预览：超限草稿 ↔ 合法

def test_预览超限返回可修正草稿而不是有效面板(ctx):
    out = _unit_preview(ctx, {}, "6982")
    assert out["valid"] is False and out["over_limit"] is True
    assert out["panel"] is None and out["overridden"] is None and out["initial"] is None
    assert out["panel_source"] == "配置超限，仅供查看"
    assert any("已装备 5/3 颗星灵" in e for e in out["errors"])
    quota = out["astrolabe_quota"]
    assert quota["used"] == 5 and quota["limit"] == 3 and quota["over"] is True
    # 完整显示真实装备：核心/连结基座与五个星灵都在，位置索引按原始段号（不压缩）
    astro = out["equipment"]["astrolabe"]
    assert [(x["id"], x["position_index"], x["counted"]) for x in astro] == [
        (0, 0, False), (1, 1, False), (357, 1, True), (1, 2, False), (353, 2, True),
        (1, 3, False), (351, 3, True), (1, 4, False), (355, 4, True), (420, 5, True)]
    # 结构化方案仍按真实位置回填（界面据此逐颗卸下）
    assert [len(seg) for seg in out["scheme"]["astrolabe"]] == [1, 2, 2, 2, 2, 1]
    assert out["astrolabe_positions"][0]["editable"] is False


def test_预览卸到三颗后合法且面板装备一致(ctx):
    src = ctx.src()
    out = _unit_preview(ctx, {"extras": extras_of(src, CODE3)}, "6982")
    assert out["valid"] is True and out["overridden"] is not None
    quota = out["astrolabe_quota"]
    assert quota["used"] == 3 and quota["over"] is False
    assert [x["id"] for x in out["equipment"]["astrolabe"] if x["counted"]] == [357, 353, 420]
    assert [x["position_index"] for x in out["equipment"]["astrolabe"] if not x["counted"]] == [0, 1, 2, 3, 4]
    # 生效面板跟着方案走：换成另外两颗星灵，生命（星灵·生命 +20%）随之变化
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
    assert _info[units[0]["uid"]]["scheme_drafts"] == []                # 三颗方案不是草稿


def test_导入编码与localStorage形状的extras都不能绕过(ctx):
    src = ctx.src()
    # （a）导入编码：progression 里的星轮编码含四颗
    out = _unit_preview(ctx, {"progression": json.dumps({"astrolabe": CODE4})}, "6982")
    assert out["valid"] is False and any("已装备 4/3 颗星灵" in e for e in out["errors"])
    # （b）localStorage 形状的 extras：schemes 里直接写四颗
    out = _unit_preview(ctx, {"extras": extras_of(src, CODE4)}, "6982")
    assert out["valid"] is False and out["astrolabe_quota"]["used"] == 4
    # （c）多套方案合计不能绕过：当前方案自己合法才有效，第四颗作为草稿保留不阻断
    schemes = [{"astrolabe": segs_of(src, CODE3)}, {"astrolabe": segs_of(src, CODE4)}]
    out = _unit_preview(ctx, {"extras": json.dumps({"schemes": schemes, "scheme": 1})}, "6982")
    assert out["valid"] is False and out["astrolabe_quota"]["used"] == 4
    out = _unit_preview(ctx, {"extras": json.dumps({"schemes": schemes, "scheme": 0})}, "6982")
    assert out["valid"] is True and out["astrolabe_quota"]["used"] == 3
    # 未启用的那套方案仍然被诊断出来（可保留修正，但不能切换成有效配置）
    assert any("方案 2" in d and "已装备 4/3" in d for d in out["scheme_drafts"]), out["scheme_drafts"]


def test_篡改的星轮编码解析不出时不当成零颗(ctx):
    """坏编码不能被当成「0 颗星灵」放行：纯函数直接报解析失败，请求也拿不到有效面板。"""
    src = ctx.src()
    quota = scheme.astrolabe_quota_from_code("坏编码", src, 6982, src["cfg"])
    assert quota["unparsed"] is True and quota["used"] == 0
    assert any("无法解析" in e for e in quota["errors"]), quota["errors"]
    out = _unit_preview(ctx, {"progression": json.dumps({"astrolabe": "坏编码"})}, "6982")
    assert out["valid"] is False and out["panel"] is None and out["errors"]


# ---------------------------------------------------------------- 运行入口（HTTP）

def _body(extras=None):
    return {"scene": "精灵试用", "n": 1, "seed": 3,
            "left": side([{"p": 0, "r": 6982}], extras or {}),
            "right": side([{"p": 4, "r": 166645}], {"p4": WB})}


def test_运行拒绝默认模板的超限星灵并给中文原因(api):
    base, _tmp = api
    status, data = post(base + "/api/simulate", _body())
    assert status == 400
    assert any("已装备 5/3 颗星灵" in e for e in data["details"]), data
    assert any("沿用基础来源" in e for e in data["details"]), data


def test_运行拒绝篡改的四颗星灵(api):
    base, _tmp = api
    src = quota_src()
    status, data = post(base + "/api/simulate",
                        _body({"p0": {"schemes": [{"astrolabe": segs_of(src, CODE4)}], "scheme": 0}}))
    assert status == 400
    assert any("已装备 4/3 颗星灵" in e for e in data["details"]), data


def test_运行接受卸到三颗的方案并真的按三颗装配(api):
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
    status, _ctype, raw_body = get(base + "/api/unit-preview?race_id=6982")
    data = json.loads(raw_body)
    assert status == 200 and data["valid"] is False
    assert data["panel"] is None and data["astrolabe_quota"]["used"] == 5
    assert [x["id"] for x in data["equipment"]["astrolabe"] if x["counted"]] == [357, 353, 351, 355, 420]


# ---------------------------------------------------------------- PVP 背包来源

def test_PVP背包来源的五颗星灵也被拒绝():
    roster = {"pets": [{"instance_id": 9001, "race_id": 6982, "name": "甲", "level": 120, "power": 100,
                        "hp": 1000000, "speed": 700, "super_phy_atk": 1, "super_mag_atk": 2,
                        "super_phy_def": 3, "super_mag_def": 4,
                        "raw": {"sgs": "66:8:66", "badge": "", "astrolabe": CODE5, "ns": 106982,
                                "us": "206982"}}]}
    src = quota_src()
    from aoqi_client.formation_code import encode
    code = encode({"v": 0, "sc": {}, "ps": [{"p": 0, "r": 6982}]})
    errors = lineup._validate_decoded_formation(src, code, roster, None)
    assert any("星灵配额" in e and "背包来源" in e for e in errors), errors


def test_PVP方案卸到三颗后背包来源不再报错():
    roster = {"pets": [{"instance_id": 9001, "race_id": 6982, "raw": {"sgs": "66:8:66", "badge": "",
                                                                     "astrolabe": CODE5}}]}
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


def test_元素师与幻元师同编号只显示一项():
    src = quota_src()
    src["dictionary"]["7002"] = pet(7002, "元素师", "19", "22", astrolabeDefine="")
    rows = {p["race_id"]: p for p in _catalog(_Sim(src), {})["pets"]}
    row = rows[7002]
    # 筛选分组里两个别名都命中（19/20 同一批编号），显示层只给官方名「五行师」一项
    assert row["job_groups"]["特殊"] == ["元素师", "幻元师"]
    assert row["special_names"] == ["五行师"], row["special_names"]
    assert row["dual_groups"] == []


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
    codes = scheme.scheme_codes({"astrolabe": segs_of(src, CODE3)}, {})
    assert codes["astrolabe"] == CODE3
    back = scheme.scheme_from_codes(src, 6982, codes, src["cfg"])
    assert [len(seg) for seg in back["astrolabe"]] == [1, 2, 2, 1, 1, 1]
    assert scheme.astrolabe_quota(back["astrolabe"], src, 6982, src["cfg"])["used"] == 3


def test_卸下星灵后装备面板与插件都按当前方案(ctx):
    """U14：卸下后没有旧基础来源的星灵残留（装备与面板同步更新）。"""
    src = ctx.src()
    a = _unit_preview(ctx, {"extras": extras_of(src, CODE3)}, "6982")
    b = _unit_preview(ctx, {"extras": extras_of(src, CODE3B)}, "6982")
    assert a["valid"] and b["valid"]
    assert a["overridden"]["生命"] > b["overridden"]["生命"]            # 星灵·生命（生命率 +20%）真的进面板
    assert [x["id"] for x in a["equipment"]["astrolabe"] if x["counted"]] == [357, 353, 420]
    assert [x["id"] for x in b["equipment"]["astrolabe"] if x["counted"]] == [351, 355, 420]
    # 两份方案的面板来源都标「当前养成方案」，不是基础来源
    assert a["panel_source"] == b["panel_source"] == "当前养成方案"
