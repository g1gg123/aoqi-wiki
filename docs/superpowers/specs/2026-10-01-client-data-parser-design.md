# 奥奇传说客户端图鉴数据解析器 设计文档

日期：2026-10-01
取代：`2026-10-01-lingchu-scraper-design.md`（官网爬虫方案，已作废，仅保留作记录）

## 1. 目标

直接解析奥奇传说游戏客户端（My奥奇传说Pro 内嵌的 Flash 游戏）从官方服务器加载的 SWF 资源，提取所有 **[灵初]** 本体精灵的名字与技能表，输出 JSON + Excel。

使用者已知悉：本工具解析游戏客户端资源，可能违反百田用户协议，由使用者自行承担。

## 2. 已确认的需求决策

| 决策点 | 结论 |
|---|---|
| 范围 | 只要 `[灵初]` 本体 |
| 皮肤 | 排除（`groupRaceId` 非 0 的条目） |
| 同名多形态 | 全部保留，标注"同名第 N 形态" |
| 输出 | `output/lingchu.json` + `output/lingchu.xlsx` |
| 数据源 | 只用官方服务器上的静态资源，不读本机客户端缓存，不连游戏服务器 |

## 3. 已验证的数据事实（2026-10-01）

资源都位于 `https://aoqi.100bt.com/play/`，文件名格式为 `<路径>~<版本>.swf`。

1. **入口**：`start~<毫秒时间戳>.xml`，时间戳只用来防缓存，任意当前时间都可以。
   - `<r><v>` 是版本清单的版本号；
   - `<r><u><f n="路径" v="版本"/>` 是热更新覆盖，优先级最高。
2. **版本清单**：`versiondata~<v>.swf`。SWF 内嵌的 XML 是 `<version><f n="路径" v="版本" .../></version>`。
3. **文件版本解析**：先查 `start.xml` 的覆盖表，查不到再查版本清单；两处都没有就报错。
4. **需要的资源**（括号内为 2026-10-01 时的版本）：
   - `library/interfaces`（2026093021560874）：类 `PetDictionaryDataItem` 的静态方法 `create` 带有 67 个参数名；
   - `pet/petdictionarydata`（2026073181080477）：基础图鉴；
   - `pet/petdictionarydataupdate`（2026093021560874）：增量图鉴，键相同时覆盖基础图鉴；
   - `battleconfig/battleconfig`（start.xml 中被覆盖为 260930372598462）：技能表。
5. **SWF 容器**：
   - 签名 `FWS` 表示未压缩，`CWS` 表示 zlib 压缩，`ZWS` 表示 LZMA 压缩；
   - ZWS 的 LZMA 流没有结束标记，要用"未知长度"方式解压，并按文件头里的长度截断；
   - DoABC 代码在标签 82（带 flags 和名字）或标签 72 中，一个 SWF 可能有多个；`interfaces` 里有 1554 个；
   - 内嵌二进制数据在标签 87。
6. **图鉴数据**：
   - 位于某个类的静态初始化方法（cinit）中，形如：`datas = { "<key>": PetDictionaryDataItem.create(a0..a66), ... }`；
   - 字节码只用到这些指令：`pushstring`、`pushbyte`、`pushshort`、`pushint`、`pushdouble`、`pushnull`、`dup`、`getlex`、`getproperty`、`findproperty`、`initproperty`、`callproperty`、`newobject`；
   - `getlex` 读的是本方法里先前 `initproperty` 过的常量（如 `NO_SEND_PLACE=""`），或者外部类引用。
7. **技能数据**：位于 `battleconfig` 中名为 `SkillConfigSimple*` 的类（实测有 4 个，共 20777 条），cinit 中形如 `MAP = { "<技能ID>": { name: "...", desc: "..." }, ... }`。
8. **筛选结果**：
   - 符合 `orgName` 以 `[灵初]` 开头、`canSeeinBook == 1`、`groupRaceId == 0` 三个条件的，有 176 条，名字去重后 173 个；
   - 同名多形态的例子：「[灵初]无尽天命·我自不休」有 4 条。
9. **技能字段与分类**：

| 字段 | 分类 | 实测 |
|---|---|---|
| norSkillNo | 普通技 | 176 |
| ultSkillNo | 超杀技 | 176 |
| ultSuperSkillNo | 超级超杀技 | 0 |
| heroSkillNo | 英雄技 | 31 |
| transformSkillNo | 元素技 | 22 |
| psychicsSkillNo | 通灵技 | 25 |
| yuanLiSkillNo | 元力技 | 2（技能表中缺失） |
| dragonJobSkillNo | 龙职技 | 0 |
| largeSkillNo | 大招 | 0 |
| legendSkillNo | 神运技 | 176 |

字段值为 `0`、`""` 或 `None` 时表示没有该技能。技能 ID 在技能表中查不到时，技能名记为 `未找到`、描述为空。

10. **描述文本**：带 HTML 片段，如 `<font color='#00FFFF'>…</font>` 和 `<br>`。清洗规则：`<br>` 转成换行，去掉其余所有标签，再把 `&lt;`、`&gt;`、`&amp;`、`&quot;`、`&apos;` 反转义。
11. **已知限制**：游戏运行时由服务器下发的文本无法获得。例如客户端里显示的「自致血誓」，在所有静态资源、HTTP 缓存和 Flash 本地存储中都不存在；静态配置里对应的是「白玫血誓」（技能 207605），两者描述完全相同，只是运行时改了名字。被动抓包验证过：游戏长连接下发的是 4 字节长度 + 1 字节标志 + AMF3 明文，但打开图鉴不会产生请求，所以不做运行时获取。这类差异用手动修正表弥补（见 4.6）。

## 4. 架构

```
aoqi-wiki/
├── client_main.py            # 命令行入口
├── aoqi_client/
│   ├── __init__.py
│   ├── swf.py                # SWF 解压 + 标签遍历
│   ├── abc.py                # ABC 解析
│   ├── avm.py                # 反汇编 + 字面量栈求值
│   ├── resources.py          # 版本解析 + 下载缓存
│   ├── extract.py            # 图鉴记录 / 技能表抽取
│   ├── lingchu.py            # 筛选、技能组装、文本清洗、形态标注
│   └── export.py             # JSON / xlsx
└── tests/client/             # 测试与夹具
```

数据流：`resources` 下载 4 个 SWF → `swf` 解压 → `abc` 解析 → `avm` 求出 cinit 的属性值 → `extract` 产出 `pets: {key: dict}` 与 `skills: {id: {name, desc}}` → `lingchu` 筛选组装 → `export` 输出。

### 4.1 swf.py

- `decompress(data: bytes) -> bytes`：返回去掉 8 字节文件头之后的主体（从 RECT 开始）。签名不认识时抛 `SwfError`。
- `iter_tags(body) -> Iterator[(code, payload)]`：跳过 RECT、帧率、帧数后逐个产出标签，遇到 End 标签（code 0）结束。
- `abc_blocks(data) -> List[bytes]`：取出所有标签 82（去掉 4 字节 flags 和以 `\0` 结尾的名字）和标签 72 的 ABC 字节。
- `binary_blobs(data) -> Dict[str, bytes]`：标签 87 的内容，键为 SymbolClass（标签 76）中登记的类名。

### 4.2 abc.py

`AbcFile(data)`，属性如下：

| 属性 | 内容 |
|---|---|
| `ints`、`uints`、`doubles`、`strings` | 常量池，下标 0 为缺省值 |
| `multinames` | 元组列表：`("QName", ns, name)`、`("Multiname", name, nsset)`、`("RTQName", name)`、`("RTQNameL",)`、`("MultinameL", nsset)`、`("TypeName", base, params)` |
| `methods` | `{param_count, param_names}` |
| `instances` | `{name, iinit, traits}` |
| `classes` | `{cinit, traits}` |
| `bodies` | `{method_index: code_bytes}` |

方法 `name(mn_index) -> str` 返回 multiname 的本地名（QName 取 name，Multiname 取 name，其他类型返回空串）。遇到未知 multiname 类型时抛 `AbcError`。

### 4.3 avm.py

- `disassemble(code) -> List[(pos, opname, args)]`：覆盖 AVM2 的全部标准操作码。遇到未知操作码时抛 `AvmError`，并给出偏移位置。
- `evaluate_cinit(abc, method_index) -> Dict[str, Any]`：模拟执行，返回该方法中 `initproperty`/`setproperty` 到作用域上的属性。
  - 值类型：Python 的 str、int、float、bool、None、list、dict，以及 `Call(target, name, args)` 和 `Ref(name)`。
  - 支持的指令：各类 push、`dup`、`pop`、`swap`、`getlex`、`findproperty`、`findpropstrict`、`getproperty`、`initproperty`、`setproperty`、`newobject`、`newarray`、`callproperty`、`callproplex`、`constructprop`、`callpropvoid`，以及所有 coerce/convert（视为不改变值）、`getlocal0`、`pushscope`、`popscope`、`debug*`、`label`、`nop`、`returnvoid`。
  - 遇到其他指令时抛 `AvmError("不支持的指令 <op> @<pos>")`，不能静默跳过。
- `pushbyte` 的操作数按有符号 8 位解释；`pushshort` 的操作数取低 16 位后按有符号 16 位解释（与 AVM2 虚拟机一致）。

### 4.4 resources.py

- `parse_start(xml_text) -> (version, overrides: Dict[str, str])`
- `parse_versiondata(swf_bytes) -> Dict[str, str]`：从内嵌的 XML 中解析。
- `resolve(path, overrides, manifest) -> str`：返回完整 URL。
- `Downloader(cache_dir, delay=0.5, retries=3, refresh=False, session=None, sleep=time.sleep, clock=time.monotonic)`，方法 `get_bytes(url) -> bytes`：
  - 缓存键是 URL 路径（文件名里已含版本号）；
  - 二进制文件以原子方式写入；
  - `start.xml` 永不缓存，每次都下载；
  - 重试、退避、限速规则与旧设计相同。
- `fetch_all(downloader) -> Dict[str, bytes]`：返回 `interfaces`、`petdictionarydata`、`petdictionarydataupdate`、`battleconfig` 四个文件。

### 4.5 extract.py

- `create_param_names(interfaces_swf) -> List[str]`：找到类 `PetDictionaryDataItem` 的 trait `create`，返回它的参数名。找不到或参数名为空时抛 `ExtractError`。
- `extract_pets(dict_swf, param_names) -> Dict[str, dict]`：
  - 对每个类的 cinit 求值；
  - 在属性值里找 dict，其值是 `Call(name="create")` 且参数个数等于 `len(param_names)` 的，用 `dict(zip(param_names, args))` 转成记录；
  - 参数里的 `Ref`/`Call` 值转成 `None`。
- `extract_skills(battleconfig_swf) -> Dict[str, dict]`：对每个类名以 `SkillConfigSimple` 开头的类的 cinit 求值，合并其中的 `MAP` 属性。
- 结果合并：`pets = base; pets.update(update)`。

### 4.6 lingchu.py

- `is_lingchu_main(pet)`：`str(orgName)` 以 `[灵初]` 开头，`canSeeinBook == 1`，`groupRaceId in (0, "0", None)`。
- `clean_desc(s) -> str`：见 3.10。
- `build_spirits(pets, skills) -> List[dict]`：按 raceId 降序排列，每条记录包含：
  - `race_id`、`name`、`title`、`spirit`（按「·」切分称号与精灵名）；
  - `quality`、`obtain`（birthPlace）、`desc`、`form`；
  - `skills: [{category, field, skill_id, name, desc}]`，按第 3.9 节的表格顺序排列。
- `form`：同名条目按 raceId 升序编号。只有一条时为空串，多条时依次为 `同名第1形态`、`同名第2形态`……
- **手动名称修正**：`load_overrides(path) -> Dict[str, dict]` 读取 `overrides.json`，格式为 `{"<技能ID>": {"name": "...", "desc": "..."}}`，`name`、`desc` 都是可选键。文件不存在时返回空表；JSON 格式错误时抛 `ValueError`，报错信息里带文件路径。`build_spirits(pets, skills, overrides)` 在组装技能时用修正值覆盖对应字段，并在该技能上加 `overridden: true`。仓库自带的 `overrides.json` 初始内容为 `{"207605": {"name": "自致血誓"}}`。

### 4.7 export.py

JSON：`{source, version, generated_at, count, spirits, warnings}`。`warnings` 列出所有查不到的技能 ID：`[{race_id, name, field, skill_id}]`。

xlsx 两个 sheet，冻结首行，开启筛选，并清除 Excel 不接受的控制字符：

- **精灵总览**：raceId、名字、称号、精灵名、品质、形态、获取方式、技能数；
- **技能表**：raceId、名字、序号、分类、技能ID、技能名、描述（自动换行）、人工修正（是/空）。

### 4.8 client_main.py

`python client_main.py [--refresh] [--delay 0.5] [--out output] [--cache cache] [--overrides overrides.json]`

- 打印下载进度和汇总：本体数、形态组数、未找到技能数、资源版本；
- 下载失败、解析失败、筛选结果为 0 时，退出码为 1；
- 写 xlsx 时遇到 `PermissionError`，保留 JSON，提示关闭 Excel，退出码为 1。

## 5. 测试

- `swf`：用真实小文件 `petdictionarydataupdate`（压缩后 39KB）验证 ZWS 解压和标签遍历；手工构造 FWS/CWS 的最小 SWF；未知签名时报错。
- `abc` 和 `avm`：手工构造的最小 ABC 字节（含常量池、一个方法体），覆盖 push、dup、newobject、newarray、callproperty、getlex 读常量，以及不支持指令时报错。
- `extract`：真实夹具 `interfaces`（参数名 67 个）、`petdictionarydataupdate`（330 条，含 raceId 7605）、`battleconfig`（含 107605 荆冠敕令）。
- `lingchu`：构造的精灵/技能字典，覆盖筛选三条件、同名形态编号、缺失技能、描述清洗、名称修正（含文件不存在与格式错误）。
- `resources`：`parse_start`、`resolve`（覆盖表优先、两处都缺时报错）、下载器的缓存与重试（假 session）。
- `export`：JSON 读回、xlsx 的 sheet 与行数、控制字符清除。
- 真实运行：176 条、173 个名字；「[灵初]万血之冠·薇斯佩拉」的普通技为「荆冠敕令」；不含「月下玫瑰·薇斯佩拉」。

## 6. 不做的事

- 不读本机客户端缓存，不连游戏服务器，不做运行时文本获取；
- 不解码属性、职业等编码（`attributes`、`job` 原样不输出）；
- 不做完整的 AS3 反编译。
