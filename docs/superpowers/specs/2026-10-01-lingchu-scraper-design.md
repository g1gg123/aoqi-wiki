# 奥奇传说灵初精灵技能表爬虫 设计文档

> **已作废**：被 `2026-10-01-client-data-parser-design.md`（客户端数据解析）取代，仅保留作记录。

日期：2026-10-01

## 1. 目标

以 `http://aoqi.100bt.com/jingling/daquan_list.html`（精灵大全）为入口，抓取所有 **[灵初]** 前缀精灵的名字与技能表，输出 Excel + JSON；并对技能表重复的情况做标注区分。

## 2. 已确认的需求决策

| 决策点 | 结论 |
|---|---|
| 范围 | 只抓名字带 `[灵初]` 前缀的精灵（当前 173 个） |
| 皮肤 | 不抓取、不输出。无前缀的换皮条目（如「永夜君王·极」是「[灵初]至元御寰·极」的皮肤）、`[炫彩]` 条目一律排除 |
| 输出 | `output/lingchu.json` + `output/lingchu.xlsx` |
| 重复 | 所有 `[灵初]` 本体都保留；本体之间技能表重复的，标注重复组和判定类型，不删除 |

## 3. 网站事实（2026-10-01 实测）

- 列表页一次性返回全部 3516 个条目，位于 `ul.daquanList > li a.link1`，`title` 属性是完整名字，`href` 形如 `http://aoqi.100bt.com/jingling/{id}.html`。
- 有 2 个条目链接到 `/xinde/` 而不是 `/jingling/`，需要跳过；列表中有同一 ID 重复出现的情况，需要按 ID 去重。
- 详情页是 UTF-8 编码的静态 HTML，技能表在 `table.tujianTable` 中：从内容为「技能表」的 `th.title` 行开始，到下一个 `th.title` 行结束；中间每个 3 列 `td` 的行就是一条技能：`分类 | 技能名(+攻击类型) | 特效`。
- 技能名单元格形如 `<p>万道御宇 </p>（超物攻）`；通用技能的名字与分类同名（如「神运技 | 神运技」）。
- 脏数据：
  - HTML 残渣，如 `破魔涤世/p>`；
  - 占位文本「敬请期待！」可能出现在整行（分类/技能名/特效全是占位），也可能只出现在特效列；
  - 技能行数从 3 到 6 不等（含通灵普通技、通灵超杀技等）。
- 详情页的 `div.name` 偶尔是整句标题（如「奥奇传说桂影凝秋·噩礼丝图鉴 传说进化技能表」），**名字一律以列表页 `title` 为准**。
- `[灵初]` 本体之间的重复（实测）：
  - 「圣意解神·亦」与「圣意解神·赤」整表逐字相同；
  - 「溯游洄梦·弥梦离」与「溯游忆梦·弥梦离」技能名相同，特效是占位；
  - 4 个最新精灵整表都是占位。

## 4. 架构

```
aoqi-wiki/
├── main.py              # 命令行入口
├── requirements.txt     # requests, lxml, openpyxl, pytest
├── lingchu/
│   ├── __init__.py
│   ├── fetch.py         # HTTP + 磁盘缓存
│   ├── parse.py         # 列表页 / 详情页解析（纯函数，输入 HTML 字符串）
│   ├── dedup.py         # 技能表状态判定 + 重复分组（纯函数）
│   └── export.py        # 写 JSON / xlsx
├── tests/
│   ├── fixtures/        # 真实页面存档（截取必要部分）
│   ├── test_parse.py
│   ├── test_dedup.py
│   └── test_export.py
├── cache/pages/         # 运行时缓存（git 忽略）
└── output/              # 运行结果（git 忽略）
```

数据流：`fetch 列表页 → parse_list → 过滤 [灵初] → 逐个 fetch 详情页 → parse_detail → dedup → export`。

### 4.1 fetch.py

- `Fetcher(cache_dir, delay=0.5, retries=3, refresh=False)`，方法 `get(url, cache_key) -> str`。
- 命中缓存且没有 `refresh` 时直接读文件，不发请求，也不 sleep。
- 网络请求：`User-Agent` 设为常见浏览器 UA，`timeout=15`；失败后按 1s、2s、4s 指数退避重试；HTTP 状态码不是 200 也算失败。最终仍失败就抛出 `FetchError`。
- 两次实际请求之间至少间隔 `delay` 秒；强制按 UTF-8 解码。
- 列表页同样缓存（缓存键 `list`），`--refresh` 时一并刷新。

### 4.2 parse.py

- `clean_text(s)`：去掉 `/p>`、`<p>`、`</p>` 一类残渣，合并所有空白，去掉首尾空白。
- `parse_list(html) -> list[ListItem]`：`ListItem(id:int, name:str, url:str)`。跳过非 `/jingling/` 链接，按 ID 去重并保持首次出现的顺序。
- `is_lingchu(name) -> bool`：判断名字是否以 `[灵初]` 开头。
- `split_name(name) -> (称号, 精灵名)`：先去掉 `[灵初]` 前缀，再按第一个 `·` 切分；没有 `·` 时称号为空。
- `parse_detail(html) -> list[Skill] | None`：`Skill(分类, 技能名, 攻击类型, 特效)`。
  - 技能名单元格：先取完整文本做 `clean_text`，再用正则把末尾的 `（xxx）` 或 `(xxx)` 拆出来作为攻击类型（没有括号时攻击类型为空）。
  - 找不到「技能表」标题行时返回 `None`。

### 4.3 dedup.py

- `PLACEHOLDER = "敬请期待"`。
- `skill_status(skills) -> str`：
  - `None` → `页面无技能表`；
  - 空列表，或所有行的特效都含占位 → `未公布`；
  - 部分行的特效含占位 → `部分待公布`；
  - 其余 → `完整`。
- `full_signature(skills)`：所有行的 `(分类, 技能名, 攻击类型, 特效)` 元组；只要有任一行含占位就返回 `None`，不参与整表比较。
- `name_signature(skills)`：技能名集合 `frozenset`，排除含占位的名字，也排除与分类同名的通用名（如「神运技」）；结果为空时返回 `None`。
- `find_duplicates(spirits) -> list[DupGroup]`：
  1. 两个精灵满足以下任一条件即视为"相连"：`full_signature` 相同且非 `None`；`name_signature` 相同且非 `None`。用并查集求出连通分量，每个精灵最多属于一个组。
  2. 成员 ≥ 2 的分量才成组。判定类型：所有成员的 `full_signature` 都非 `None` 且完全相同时为「整表完全相同」，否则为「技能名相同（特效不同或未公布）」。
  3. 组号按组内最小 ID 升序编号为 `D01`、`D02`……；`DupGroup(id, type, members)`，`members` 按 ID 升序排列。

### 4.4 export.py

JSON 结构：

```json
{
  "source": "http://aoqi.100bt.com/jingling/daquan_list.html",
  "generated_at": "2026-10-01T18:00:00",
  "count": 173,
  "spirits": [
    {"id": 321508, "name": "[灵初]至元御寰·极", "title": "至元御寰", "spirit": "极",
     "url": "...", "status": "完整", "dup_group": null,
     "skills": [{"category": "普通技", "name": "万道御宇", "attack_type": "超物攻", "effect": "..."}]}
  ],
  "duplicate_groups": [{"id": "D02", "type": "整表完全相同", "members": [321857, 321858]}],
  "failed": [{"id": 0, "error": "..."}]
}
```

xlsx 三个 sheet，均冻结首行并开启自动筛选：

- **精灵总览**：ID、名字、称号、精灵名、技能数、技能表状态、重复组、链接；
- **技能表**：精灵ID、名字、序号、分类、技能名、攻击类型、特效；每个技能一行，特效列自动换行、加宽；
- **重复技能表**：组号、判定类型、成员（名字用「、」连接）、成员ID。

精灵按 ID 降序排列（与网站一致，最新的在前）。

### 4.5 main.py

`python main.py [--refresh] [--delay 0.5] [--out output] [--cache cache]`

结束时打印汇总：本体数、各状态计数、重复组数、失败 ID 列表。单页失败只记入 `failed`，不中断运行；列表页失败则退出，退出码为 1。

## 5. 错误处理

| 场景 | 处理 |
|---|---|
| 详情页请求失败（重试后） | 记入 `failed`，继续下一个 |
| 详情页没有技能表 | 状态记为 `页面无技能表`，技能为空 |
| 列表页请求失败 | 打印错误，退出码 1 |
| 列表页结构变化，解析出 0 个 [灵初] | 打印警告，退出码 1 |

## 6. 测试

使用 pytest，夹具取自真实页面存档：

- `parse_list`：跳过 `/xinde/` 链接、按 ID 去重、`[灵初]` 过滤、名字切分；
- `parse_detail`：3 行普通页（321508）、6 行通灵页（320511）、`/p>` 残渣（319202）、全占位页（321988）、无技能表的 HTML 返回 `None`；
- `skill_status`：四种状态各一例；
- `find_duplicates`：亦/赤（整表相同）、弥梦离（技能名相同）、全占位页不入组、无关精灵不入组；
- `export`：写出的 JSON 能被读回，字段齐全；xlsx 三个 sheet 存在且行数正确。

## 7. 不做的事（YAGNI）

- 不抓皮肤，也不做皮肤到本体的匹配；
- 不做并发、代理、增量对比；
- 不抓种族值、获取方式等技能表以外的字段。
