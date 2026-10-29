# 官方静态资源（离线自用）

本目录由 `tools/fetch_official_ui.py` 从**奥奇传说 Flash 客户端官方 CDN**
（`https://aoqi.100bt.com/play/`）导出，供本机前端页面离线使用。

## 版权与用途

- 资源版权归**百田 / 奥奇传说**所有；这里只做本机自用（同一游戏的数据工具界面），
  **不对外分发、不用于商业用途、不重新发布**。
- 全部来源都是 Flash 客户端的 FairyGUI 资源包（`*.fui` / `*@res.fui`），
  **没有使用 H5 官网、页面立绘或图床**。逐文件的来源 URL 与 SHA-256 见 `manifest.json`。

## 关于 H5 命名/专用资源（一律禁用）

按主人要求：**凡名称或资源路径含「H5」（不区分大小写）的一律不使用**，即使它随 Flash 包发布也不例外。
这类条目在导出时直接跳过，历史产物每次导出都会清掉，`manifest.json` 的 `h5_policy` 里逐条记录。
（这一条只针对资源命名，与网页 `<h5>` 标题、HTML5 技术术语无关。）

## 关于 `common/icon` 三包（**整族停用**，2026-10-28）

`common/icon/jobicon`、`common/icon/attributeicon`、`common/icon/petmark` 是**H5 端美术**，
不是 Flash 布阵面板实际绘制的那套（t11 在面板 ABC 里查不到这些路径；面板画的是
`interact/petattribute_res` 里 `jobtype_res1`（字符 279，纯徽章）/ `racetype_res`（字符 62）的**矢量帧**）。
按主人口径这三包**一律不用**：不再导出，本目录里旧的那批已被删掉，
`manifest.json` 的 `common_icon_disabled` 记原因与「Flash 原生替代来源」。

## 目录

| 目录 | 内容 |
|---|---|
| `ui/v3/` | 最新布阵界面（formationpanelv3）的底图、格框、头像框、筛选开关、品质色底 + 1 份布局 XML；**已单独逐张核对过**，保留 |
| `job/` | **Flash 原生职业图标**（`tools/fetch_flash_native_icons.py` 生成）：从 `interact/petattribute_res` 的 **`jobtype_res1`（字符 279，纯徽章）** 按帧标签导出，文件名就是帧标签去掉前缀 `j`（`神速`、`神攻`、`超级英雄_元素师`…共 30 张，透明 PNG）。**不要**改回 `jobtype_res`（字符 281）：那套同名帧把「占位小徽章」烘焙进了美术（超级英雄多一枚金色小天平、元素师多一枚青色环），与官方布阵截图不一致，依据见 `docs/research/2026-10-29-官方布阵职业显示规则.md` §2/§3/§5 |
| `attr/` | **Flash 原生属性图标**：`racetype_res`（字符 62）帧 21–28 导出（`神草`、`神水`…`神幻` 共 8 张，透明 PNG） |
| `peticon/` | **精灵真实透明头像** `peticon/<实际 faceId>.png`（`tools/fetch_flash_avatars.py` 生成，`kind=icon`）：布阵格 / 精灵库用的方头像，从 peticon 的 `_A`（`PetIconType.FANG`）Sprite 光栅化，内容恒 ≈60×60、带真实 alpha。文件名里的 id 是**客户端实际请求的 faceId**，不一定等于 raceId（见下节） |
| `flash_native_icons.json` | 原生图标的导出记录：来源 URL/版本/SHA-256、`source.sprite_ids`（job=279 / attr=62）、`source.notes`（换源理由）、逐帧 sprite+帧号+帧标签+`source_note`、渲染器（便携版 FFDec）版本与 zip 的 SHA-256 |

> `peticon/` 里可能还留着上一批的**立绘海报** `peticon/<faceId>.jpg`（`tools/fetch_peticon.py` 生成）：
> 那是 `_L`（`PetIconType.LARGE`）位图，全身像、无透明通道，在 `manifest.json` 的 `peticon.posters`
> 里单独统计——**它不是头像**，不进 `peticon.index`，也不计入头像数量。详见下一节。

## 精灵头像（`kind=icon`）与立绘海报（`kind=poster`）：两回事

| | 真实头像 | 立绘海报 |
|---|---|---|
| 文件 | `peticon/<faceId>.png`（RGBA） | `peticon/<faceId>.jpg` |
| 符号 | `mmo.pet.peticon<id>_A`（FANG；客户端请求的 FORMATION=`_B` 缺失时自动兜底到 `_A`） | `_L`（LARGE，`_L` 永远在主库 `peticon/peticon<id>`） |
| 来源 | `peticon/split/tinypeticon<id>`（`PetIconConfig` 的 tiny 规则） | 主库 SWF 体内的 JPEG 位图 |
| 形态 | 透明 PNG，内容恒 ≈60×60（`IconAdjustment.FANG_SIZE = 60`） | 全身像 239×231 / 180×175…，无 alpha |
| 用途 | 布阵格、精灵库、列表头像 | 图鉴/海报位（可选资料） |
| manifest | `peticon.index`（raceId → PNG）+ `peticon.files`（`kind=icon`） | `peticon.posters.files`（`kind=poster`） |

证据（FFDec 反编译 `PetIconContainer` / `IconAdjustment` + 真实导图）：`docs/research/2026-10-28-Flash真实头像导出验证.md`；
批量导出结论：`docs/research/2026-10-28-Flash真实头像导出.md`。

> 已停用、本目录**不存在**：`petmark/`（H5 美术）。`job/`、`attr/` 现在是**真·Flash 原生**矢量渲染产物
> （便携版 JPEXS FFDec 26.4.0 离线渲染 + 透明裁剪），不再是原来的 H5 美术。

## 头像 id 不是 raceId：官方 faceId 三段算法（2026-10-29）

文件名 / `peticon.files` 的键是**客户端实际请求的 faceId**，按官方 `PetIconContainer` 算：

1. `calcAvailableFaceId`：`raceId >= 10000` 且不在 `PetIconConfig.AVAILABLE_FACEID_AFTER10000`
   （20 项白名单）里时取 `% 10000`；
2. `calcChangePetSkinFaceId`：`faceId` 是 5 位以上 → 原样；`sign` 含「双形态」→ 原样；
   `iconInfo` 为空或不含 `#` → 原样；`sign` 不含「皮肤」→ 原样；
   否则取**客户端皮肤表里同组 raceId 最大的成员**（`Cpsv3Skin.raceId`）；
3. 选库：`PetIconTinyConfig.isTinyIconAvailible(取模后的 faceId)` 为真 → `peticon/split/tinypeticon<showFaceId>`，
   否则主库 `peticon/peticon<showFaceId>`。

皮肤表是客户端内置的 `Cpsv3SkinConfig.SKIN_DEFINES`（**不是**图鉴的 `groupRaceId`，也不是服务器下发），
版本取 `versiondata` 当前值（2026-10-29 为 `2026102266221477`，697 组）。

`manifest.json` 里同时记录：`index`（每个**显示**这张图的 raceId → PNG）、
`files[<faceId>]` 的 `race_id` / `race_ids` / `races[]`（含各只的 `face_id`、`show_face_id`、
`face_id_source`、`dictionary_id`、`online_date`）、`resource`（来源 SWF 路径）、`symbol` / `char_id` /
`sprite_frames`、`sha256`、`kind=icon`，以及 `superseded`（旧映射被官方 faceId 改写的留档）。

**清单缺席不等于没有资源**：`versiondata` 里查不到版本时客户端回落
`VersManager.DEFAULT_VERSION = "2000"`（`~2000.swf`），而官方 CDN 对存在的 id **忽略版本号**。
所以工具会用 HEAD 探测客户端真实 URL，只有探测 404（且没有可用回退）才记 `missing`；
`--probe` 可先 HEAD 探一遍（默认不探：直接下载，404 也算证明）。算法与证据见
`docs/research/2026-10-29-本体皮肤faceId与新品顺序.md`，补全结果见
`docs/research/2026-10-29-本体皮肤头像补全.md`。

## 高分辨率（`-zoom 4`，2026-10-29）

`peticon/<faceId>.png` 现在是**约 240×240** 的清晰头像，不是 60×60：导出时给 FFDec 加
**`-zoom 4`**（help 原文：`-zoom <N>  Apply zoom during export`），由**矢量直接高倍光栅化**，
所以放大后边缘平滑；**不是**把 60px 位图放大（那种做法块状度接近 1.0，本目录的图是 0.16–0.33，
manifest 每条都记了 `blockiness`）。索引路径 `peticon/<faceId>.png`、`kind=icon` 完全没变，
前端不用改。

- manifest 段级 `peticon.render`：`{scale: 4, ffdec_option: "-zoom 4", design_size, output_hint}`；
  每条另有 `render_scale`、`base_width`/`base_height`（原始 1× 尺寸）、`width`/`height`（实际像素）、
  `blockiness`、`sha256`；
- 换倍数用 `--render-scale N`（`1` = 回到旧的 60px 口径）；复用键包含渲染倍数，换倍数会重渲染；
- 渲染仍是便携 FFDec + 本机 java，没有安装任何新软件，也没有用栅格放大器或 `_L` 海报。

## 重新生成

```bash
python tools/fetch_official_ui.py --out web/assets/official                        # v3 皮肤（沿用 cache/）
python tools/fetch_flash_native_icons.py --out web/assets/official --ffdec tmp/ffdec  # 原生职业/属性图标
python tools/fetch_flash_avatars.py --ffdec tmp/ffdec --out web/assets/official     # 精灵真实透明头像（PNG）
python tools/fetch_flash_avatars.py --report-only                                  # 只看官方 faceId 映射与覆盖
python tools/fetch_peticon.py --out web/assets/official                            # 精灵立绘海报（JPG，附加资料）
```

> 头像工具常用开关：`--only 7532,7605` 定点重跑、`--render-scale 4`（默认）换渲染倍数、
> `--dry-run` 只出计划、`--probe` 先 HEAD 探测
> （默认不探，存在性由下载判定）、`--jobs 5` 并发（1688 份资源串行约 2 小时，5 路约 30 分钟）、
> `--force` 忽略已有产物重渲染。
> 幂等：同资源同版本且 `sha256` 一致时**不下载、不调渲染器、不重写 PNG**（实测连跑 3 次：67 秒/次、
> 1679 份全部复用、0 次 FFDec 调用）。解析结果另按输入指纹缓存在 `cache/sources-*.json`
> （本机 AVM 解析偶发崩溃，见报告 §7；命中缓存就不走 AVM）。

顺序建议：先跑头像、后跑海报——两个工具都只写自己的键（头像写 `peticon.index/files`，
海报写 `peticon.posters`），谁后跑都不会把对方冲掉。

便携版渲染器只放 `tmp/ffdec/`（zip 与 SHA-256 见 `flash_native_icons.json`），不安装、不改 PATH；
不带 `--ffdec` 时工具只产出计划并标 `blocked`，**不会写出假图**。

`manifest.json` 缺失或读不出来时，前端按设计走 CSS 兜底（`web/js/assets.js`）。
