# -*- coding: utf-8 -*-
"""布阵信息与装备界面优化的前端回归（规格 §1.3/§2，验收 U01–U11）。

1) 用 Node 执行 `web/js/sim/quota.selftest.mjs`：真实模块行为断言（renderGrid 真实渲染、
   元信息合并、闪耀上限计数、原子替换、超限草稿文案），不是源码字符串匹配；
2) 再断言前端真的把这些入口接上（编辑器传 meta、单位设置用 quota、候选按位置许可过滤、
   装配操作并入「当前装备一览」卡片、不再有单独的「编辑装备」区块）。
"""
import io
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _node():
    return shutil.which("node")


@pytest.mark.skipif(_node() is None, reason="环境里没有 node（保留命令：node web/js/sim/quota.selftest.mjs）")
def test_U01_U11_前端行为自检全部通过():
    proc = subprocess.run([_node(), os.path.join("web", "js", "sim", "quota.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "前端自检失败：\n" + out
    assert "通过 12/12" in out, out


def _read(*parts):
    with io.open(os.path.join(ROOT, *parts), encoding="utf-8") as stream:
        return stream.read()


def test_U01_U03_布阵格接入元信息且不在格子里逐只请求():
    grid = _read("web", "js", "sim", "grid.js")
    assert "elementLine(meta)" in grid and "specialLine(meta)" in grid     # 属性/基础 + 全部特殊职业
    assert "metaOf(o.meta" in grid                                          # 元信息由调用方传入
    assert "api.unitPreview" not in grid and "fetch(" not in grid           # 渲染阶段不发请求
    editor = _read("web", "js", "sim", "editor.js")
    assert "meta: metaIndex" in editor and "ensureSideMeta()" in editor
    home = _read("web", "js", "sim", "home.js")
    assert "meta: metaIndex" in home and "ensureMeta(metaIndex" in home


def test_U07_U11_单位设置用配额与位置许可():
    unit = _read("web", "js", "sim", "unit.js")
    assert "quotaFrom(preview" in unit and "canTwinkle(" in unit
    assert "astrolabe_positions" in unit and "starCandidates(" in unit
    assert "setStarAt(" in unit and "removeStarAt(" in unit and "clearStars(" in unit
    assert "查看完整效果" in unit                                            # 展开详情不靠 hover
    assert "sim-equip-cards" in unit                                        # 分组卡片布局
    assert "配置超限，仅供查看" in unit                                       # 超限草稿的明确状态
    css = _read("web", "app.css")
    assert "minmax(240px, 1fr)" in css                                      # 装备卡自适应网格
    assert "min(880px, calc(100vw - 32px))" in css                           # 弹窗宽度上限
    assert ".sim-unit .unit-meta" in css                                     # 格子多层信息


def test_装配操作并入装备一览卡片且没有单独的编辑装备区块():
    """规格 §2：删除下方收起的编辑装备 `<details>`，把装配操作放进「当前装备一览」的每张卡
    （卡内 `inCardPanel`，一次原子写入 `setPart`/`editScheme`）。"""
    unit = _read("web", "js", "sim", "unit.js")
    assert "编辑装备" not in unit, "还有单独的「编辑装备」区块"
    assert "function stargodEditor" not in unit and "function astrolabeEditor" not in unit \
        and "function badgeEditor" not in unit, "旧的编辑器外壳没删"
    for picker in ("function stargodPicker", "function astrolabePicker", "function badgePicker"):
        assert picker in unit, "卡内装配控件缺失：" + picker
    assert "inCardPanel(" in unit
    # 三类来源都有卡内写入入口：星神「确认更换/卸下」、星轮「闪耀/卸下/装上/换」、
    # 元魂「装备或确认更换/卸下」、以及星轮分组的「卸下全部星灵」
    assert unit.count("setPart(") >= 8, "卡内写入入口太少，操作没有真的并入卡片"
    for action in ("确认更换", "卸下", "闪耀", "装上", "卸下全部星灵"):
        assert action in unit, "卡内缺少操作按钮：" + action
    # 源兽神觉仍是只读
    assert "源兽神觉" in unit and "本轮不开放编辑" in unit


def test_天迹星轮卡片的标题与基础结构说明():
    """规格 §2.3：分组标题是 `天迹星轮　闪耀 X/3　已装备 Y/位置数`；标题下一行固定说明取
    `/api/progression` 的核心/连结名称与数值（`astrolabe_bases`）；只为**星灵位置**出卡，
    核心不再单独出一张「未装备星灵」卡。"""
    unit = _read("web", "js", "sim", "unit.js")
    assert '"天迹星轮　"' in unit or "天迹星轮　" in unit
    assert "基础结构（始终计入面板）：" in unit
    assert "astrolabe_bases" in unit                       # 名称/数值取后端条目
    assert "闪耀" in unit and "已装备 " in unit             # 标题里的「已装备 Y/位置数」
    assert "isCore" in unit, "核心位置仍会出卡（核心不是星灵位置）"
    assert "未装备星灵" not in unit.replace("不再单独出「未装备星灵」卡", ""), \
        "核心位置仍单独出「未装备星灵」卡"
    # 卡内的闪耀开关：满 3 颗时禁用并说明原因
    assert "闪耀已满" in _read("web", "js", "sim", "quota.js")


def test_窄屏375px不出现横向滚动():
    """规格 §2.1：卡内控件（下拉＋等级＋万变目标）在 375px 下要能换行/收缩，不出横向滚动。"""
    css = _read("web", "app.css")
    assert ".sim-modal select, .sim-modal input, .sim-modal textarea { max-width: 100%; min-width: 0; }" in css
    assert ".controls { flex-wrap: wrap; }" in css                 # ≤640px 时控件换行
    assert ".sim-equip-cards { grid-template-columns: minmax(0, 1fr); }" in css   # 卡片单列
    assert "min(880px, calc(100vw - 32px))" in css                 # 弹窗宽度上限
    # 卡内只有筛选输入用固定 120px（在可换行的 .controls 里）；其余控件不写死宽度
    unit = _read("web", "js", "sim", "unit.js")
    assert unit.count('style: "width:120px"') == 1
    assert "width:150px" in unit                                   # 方案名输入（既有行为，也在 .controls 里）
    for bad in ('style: "width:3', 'style: "width:4', 'style: "width:5'):
        assert bad not in unit, "卡内出现了过宽的固定宽度：" + bad


def test_卡内装配选择器纵向分行排版():
    """第一轮验收修正 3：选择器区域不能再把下拉＋勾选＋按钮＋提示挤在一行。

    要求：选择器区域用 `.sim-equip-picker`（纵向分行），下拉占满卡宽；
    勾选与按钮在 `.sim-picker-row`（可换行）里；提示文字（含红字）单独成行、正常横排。
    星神、星轮、元魂三个 picker 都要符合。
    """
    unit = _read("web", "js", "sim", "unit.js")
    css = _read("web", "app.css")
    # 三个 picker 都用同一套纵向布局
    assert unit.count('class: "sim-equip-picker"') == 3, "三个卡内 picker 没有统一用纵向布局"
    assert unit.count("sim-picker-row") >= 4, "勾选/按钮没有放进可换行的行容器"
    assert unit.count("pickerNote(") >= 5, "提示文字没有用统一的独立成行节点"
    # 提示不再塞进 .controls（旧写法会把红字挤成逐字竖排）
    assert 'class: "controls" }, select,' not in unit, "星轮下拉仍塞在 .controls 里"
    # CSS：纵向布局 + 下拉占满卡宽 + 提示可换行
    assert ".sim-equip-picker { display: flex; flex-direction: column;" in css
    assert ".sim-equip-picker > select { width: 100%;" in css
    assert ".sim-equip-picker .sim-picker-row { display: flex; flex-wrap: wrap;" in css
    assert ".sim-equip-picker .sim-picker-note" in css and ".sim-equip-picker .sim-picker-msg" in css
    # 红字用 .sim-picker-msg.error：不能套用 .error 的盒子样式（否则在窄卡里会被压成竖排）
    assert ".sim-equip-picker .sim-picker-msg.error { display: block; border: 0; margin: 0;" in css


def test_选好星灵后提示消失按钮可用():
    """修正 3 后半：选好星灵后红字要消失、按钮可用——不能只依赖 `change` 事件。"""
    unit = _read("web", "js", "sim", "unit.js")
    # 三个 picker 都定义了 refresh，并在 change + input 上刷新提示状态
    assert unit.count("const refresh = () =>") == 3, "三个 picker 没有各自的提示刷新函数"
    assert unit.count('select.addEventListener("input", refresh)') >= 2, "星轮/星神下拉没有监听 input"
    assert unit.count('gsel.addEventListener("input", refresh)') == 1, "元魂通用下拉没有监听 input"
    # 星轮 picker：refresh 里按当前选择决定按钮可用性，并把旧红字清掉
    astro = unit[unit.index("function astrolabePicker"):unit.index("function badgePicker")]
    assert "btn.disabled = !(" in astro and "canWrite && id" in astro, "星轮按钮没有按当前选择决定可用性"
    assert 'select.addEventListener("input", refresh)' in astro
    assert 'setPickerMsg(msg, "")' in astro
    # 提示状态统一走 setPickerMsg（会连 className 一起重置，红字不会残留）
    assert "function setPickerMsg(" in unit
    assert 'node.className = "sim-picker-msg"' in unit, "setPickerMsg 没有重置 className，红字会残留"
    # 改动后刷新：两个 picker 在初始化时也刷新一次（元魂没有初始提示，不需要）
    assert unit.count("refresh();") >= 2


def test_未闪耀提示取official_basic不写死百分数():
    """第一轮验收修正 4：普通星灵 basic 是 +2%、**专属星灵是 +5%**，提示不能写死「+2%」。

    提示文本统一走 `quota.litOnlyText(item)`（取 `/api/progression` 条目的 `basic`，
    按百分数显示；拿不到时只写「只计点亮的全属性加成」）。
    """
    unit = _read("web", "js", "sim", "unit.js")
    quota = _read("web", "js", "sim", "quota.js")
    # 前端不再硬编码百分数
    assert "全属性 +2%" not in unit, "unit.js 仍写死「全属性 +2%」"
    assert "+2%" not in unit.replace("普通星灵 +2%、专属星灵 +5%", ""), "unit.js 仍有写死的 +2%"
    assert "litOnlyText(" in unit, "星轮卡片没有用 litOnlyText 取 official basic"
    # 标签与详情共用同一份提示文本（只取一次，避免两处口径漂移）
    assert unit.count("litOnlyText(") == 1 and unit.count("litNote") >= 3, \
        "标签与详情没有共用同一份提示文本"
    # 提示取值只在 quota.js 一个出口，且按 basic 解析
    assert "export function litOnlyText(" in quota and "export function starBasicRate(" in quota
    assert '"只计点亮的全属性加成"' in quota                    # 拿不到 basic 时的兜底文案
    assert "全属性率" in quota                                  # 解析的就是官方 basic 的键
    # 面板公式不在这条链路上（规格：面板计算本身正确，不改 panel.py）
    assert "panel.py" not in unit and "panel.py" not in quota


def test_首页中间列限宽_长文案不能把阵卡挤爆():
    """回归：中间操作列曾经是 `auto`，长文案会把左右阵卡挤成一条竖线、右卡顶出视口。

    现在列宽必须写死上限（`minmax(0, 300px)`），首页只渲染最多两条短原因、完整原因进按钮提示。
    """
    css = _read("web", "app.css")
    assert "minmax(0, 300px)" in css, "中间列没有限宽，长文案会再次把阵卡挤爆"
    assert ".sim-mid" in css and ".sim-reasons" in css
    home = _read("web", "js", "sim", "home.js")
    assert '"sim-mid"' in home and '"sim-reasons"' in home
    assert "reasons.slice(0, 2)" in home, "中间列必须只显示前两条短原因"
    assert "sim-sides" in home
    assert "quotaText(quota)" not in home, "首页不该再把后端整段长文案塞进中间列"
