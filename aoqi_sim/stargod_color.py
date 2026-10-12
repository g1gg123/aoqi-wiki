"""星神品质（红/金/紫…）的官方配置证据与分类（P08 界面的「红色星神 / 金色星神」）。

**颜色不是星神配置表里的字段**。`Sgsv3Config` 的 `<s>` 只有 `defineId/name/pinYinChain/supplyExp`，
颜色来自星神**道具品质**：
    `颜色 = STAR_GOD_NAME_COLORS[StarGodItem.quality]`
官方证据（只读离线缓存可复现，见验收文档「配置证据」与调查脚本 `tmp/color-recon/`）：
- `stargodv3/stargodservice~2026071654057650.swf` 类 `Sgsv3Config`：
  `STAR_GOD_NAME_COLORS = ['#D9D9D9','#FFFFFF','#0FF000','#3265FF','#FF00FF','#FFFF00','#FF0000']`
  （下标即品质）；`Sgsv3ChangeableSelectionPanel` 的字节码按 `quality == RED/GOLD` 上色。
- `library/interfaces~2026093021560874.swf` 类 `StarGodItem`：
  `QUALITY_STAR_GOD_GREEN=2 / BLUE=3 / PURPLE=4 / GOLD=5 / RED=6`，`QUALITY_FRAGMENT=0`、
  `QUALITY_XING_YUAN=1`；`HypoPetTermStargod.DEFAULT_C_GOLD=79`、`DEFAULT_C_RED=80`。
- `formationpanelv3/formationpanelservicev3~2026081364897007.swf` 类
  `SpreadStargodUtil.getStargodColor` 直接用 `STAR_GOD_NAME_COLORS_RGB[quality]`。

**逐 id 的判定只采信「官方配置里点名或写死的编号集合」，不按名字猜**：
- 红：`PetRecommendRedStarConfig.datas`（`pet/petdictionarydataupdate`，2432 只精灵的「推荐红星」）里
  出现的全部编号 65–78；技能说明「获得满级红星〈名〉」的 15 条里另外点名 81 乘胜追击；
  竞技场兑换文案点名 73/74/76；`HypoPetTermStargod.DEFAULT_C_RED=80` 是万变红星；
  84（福虎佑灵）、86（守御圣印）、89（反守为攻）、92（神怒裂穹）来自用户提供的游戏星神面板截图（2026-10-12）。
- 金：图鉴 `reStarGod` 列出的「推荐星神」27 个编号（29–35、45–49、51–56、59–64、85、87、88，与推荐红星互斥），
  客户端 `StargodNewStrategy_Params.AS_GOLD`（33/34/35/45/49/51/52/54/61/62/63/64）与之一致；
  `DEFAULT_C_GOLD=79` 是万变金星；
  91（皇威破军）来自用户提供的游戏星神面板截图（2026-10-12）。
- 紫：道具礼包文案「1个〈名〉紫色星神」点名的 8 个编号（18/23/24/25/26/37/38/39）。
- 碎片与星元按官方枚举（`QUALITY_FRAGMENT`/`QUALITY_XING_YUAN`）与名称直接归类。
- 其余 21 个编号（4–17、19–22、27、40、57）在离线缓存里**没有**直接依据，
  一律返回「未分类」并给 `reason`；`IStarGodItemService` 的 `GOLD_STARGOD_IDS`/`RED_STARGOD_IDS`
  实现类（`mmo.material.stargod.StarGodItemService`）不在本轮缓存，补下载 `material/materialservice`
  即可补齐。**不得按名字或「看起来像红」推断**。
"""
from .progression_catalog import NO_EFFECT_NAMES

# 官方 STAR_GOD_NAME_COLORS（下标 = 品质），与 interfaces 的 StarGodItem 品质枚举对应
QUALITY_COLORS = {
    0: "灰",
    1: "白",
    2: "绿",
    3: "蓝",
    4: "紫",
    5: "金",
    6: "红",
}
QUALITY_BY_COLOR = dict((name, value) for value, name in QUALITY_COLORS.items())
UNCLASSIFIED = "未分类"
FRAGMENT = "碎片"
XING_YUAN = "星元"

# 用户提供的游戏星神面板截图（2026-10-12）点名的编号
SCREENSHOT_REASON = "用户提供的游戏星神面板截图（2026-10-12）"
SCREENSHOT_RED_IDS = (84, 86, 89, 92)
SCREENSHOT_GOLD_IDS = (91,)

# 官方写死的编号集合（每个集合都有出处，见模块开头）
RED_IDS = tuple(range(65, 79)) + (80, 81) + SCREENSHOT_RED_IDS              # 推荐红星 65–78 + 万变红星 80 + 乘胜追击 81 + 截图红星
GOLD_IDS = (29, 30, 31, 32, 33, 34, 35, 45, 46, 47, 48, 49, 51, 52, 53, 54, 55, 56,
            59, 60, 61, 62, 63, 64, 79, 85, 87, 88) + SCREENSHOT_GOLD_IDS
PURPLE_IDS = (18, 23, 24, 25, 26, 37, 38, 39)
XING_YUAN_IDS = (41, 42, 43, 44, 50, 58, 83, 90)

RED_REASON = "官方「推荐红星」编号（PetRecommendRedStarConfig.datas，65–78）或技能/兑换文案点名的红星"
GOLD_REASON = "图鉴 reStarGod「推荐星神」编号，且与官方 AS_GOLD 名单一致"
PURPLE_REASON = "道具礼包文案「1个〈名〉紫色星神」点名的编号"
XING_YUAN_REASON = "官方枚举 QUALITY_XING_YUAN（星元）"
FRAGMENT_REASON = "官方枚举 QUALITY_FRAGMENT（碎片）"
UNCLASSIFIED_REASON = ("离线缓存里没有该编号的品质字段（StarGodItem 的 GOLD_STARGOD_IDS/RED_STARGOD_IDS "
                       "实现类不在缓存），不按名字猜；补下载 material/materialservice 可补齐")


def classify(define_id, name=None):
    """星神编号（可选名称）→ {"color", "quality", "reason"}。

    只在有官方编号依据或名称属碎片/星元时给颜色，否则 `color` 为「未分类」并说明缺什么。
    """
    try:
        did = int(define_id)
    except (TypeError, ValueError):
        return {"color": UNCLASSIFIED, "quality": None, "reason": "编号不是整数：%r" % (define_id,)}
    # 编号集合优先：万变金星 79 / 万变红星 80 同时在 NO_EFFECT_NAMES 与官方品质名单里，
    # 按官方品质判成金/红（`HypoPetTermStargod.DEFAULT_C_GOLD=79`、`DEFAULT_C_RED=80`）。
    if did in SCREENSHOT_RED_IDS:
        return {"color": "红", "quality": 6, "reason": SCREENSHOT_REASON}
    if did in SCREENSHOT_GOLD_IDS:
        return {"color": "金", "quality": 5, "reason": SCREENSHOT_REASON}
    if did in RED_IDS:
        return {"color": "红", "quality": 6, "reason": RED_REASON}
    if did in GOLD_IDS:
        return {"color": "金", "quality": 5, "reason": GOLD_REASON}
    if name and name in NO_EFFECT_NAMES:
        if name.endswith("星元"):
            return {"color": XING_YUAN, "quality": 1, "reason": XING_YUAN_REASON}
        return {"color": FRAGMENT, "quality": 0, "reason": FRAGMENT_REASON}
    if did in PURPLE_IDS:
        return {"color": "紫", "quality": 4, "reason": PURPLE_REASON}
    if did in XING_YUAN_IDS:
        return {"color": XING_YUAN, "quality": 1, "reason": XING_YUAN_REASON}
    if did in (1, 2, 3):
        return {"color": FRAGMENT, "quality": 0, "reason": FRAGMENT_REASON}
    return {"color": UNCLASSIFIED, "quality": None, "reason": UNCLASSIFIED_REASON}


def color_of(define_id, name=None):
    return classify(define_id, name)["color"]


def audit_items(items):
    """给 `[{"id", "name"}]` 逐项补颜色与依据；返回 (补好的列表, 统计)。"""
    out, counts = [], {}
    for item in items:
        info = classify(item.get("id"), item.get("name"))
        row = dict(item)
        row.update(info)
        out.append(row)
        counts[row["color"]] = counts.get(row["color"], 0) + 1
    return out, counts
