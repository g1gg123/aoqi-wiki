# 灵初精灵技能表爬虫 Implementation Plan

> **已作废**：对应的设计已被客户端数据解析方案取代，本计划不再执行。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 从奥奇传说精灵大全抓取全部 `[灵初]` 前缀精灵的名字与技能表，标注本体间的重复技能表，输出 JSON + Excel。

**Architecture:** 单线程 `requests` 抓取，带磁盘缓存；`lxml` 解析静态 HTML。解析、判重、导出都是纯函数模块，由 `main.run()` 串起来。抓取层通过注入 session、sleep、clock 的方式做到可测试。

**Tech Stack:** Python 3.8、requests 2.24、lxml 4.5、openpyxl、pytest 8

**Spec:** `docs/superpowers/specs/2026-10-01-lingchu-scraper-design.md`

## Global Constraints

- 兼容 Python 3.8：不用 `list[int]` 这类运行时泛型注解，不用 `match` 语句，不用 `str.removeprefix`。
- 代码注释、日志、输出字段说明一律使用简体中文。
- 只抓名字以 `[灵初]` 开头的精灵；皮肤和 `[炫彩]` 条目不抓取、不输出。
- 精灵名字以列表页 `a.link1` 的 `title` 属性为准。
- 占位文本常量 `PLACEHOLDER = "敬请期待"`。
- 请求参数：默认间隔 0.5s，单线程，`timeout=15`，失败后按 1s、2s、4s 退避重试 3 次，强制按 UTF-8 解码。
- 缓存：列表页存为 `cache/list.html`，详情页存为 `cache/pages/{id}.html`；输出到 `output/lingchu.json` 和 `output/lingchu.xlsx`。
- 重复判定类型的文字固定为「整表完全相同」和「技能名相同（特效不同或未公布）」；组号格式为 `D01`、`D02`……
- 技能表状态固定为四个值：`完整`、`部分待公布`、`未公布`、`页面无技能表`。
- 所有测试命令都在 `C:\Users\86198\Desktop\alx\aoqi-wiki` 目录下运行。

## Review Focus

1. 网络在下载中途断开时，缓存里不应留下残缺文件，否则下次运行会读到坏页。实现上先写临时文件再 `os.replace`（Task 2 测试）。
2. 服务器返回 200 但内容为空或不是 HTML 时，应记为「页面无技能表」，不能崩溃（Task 1 测试）。
3. 特效文本里混入控制字符（如 `\x07`）时，openpyxl 会抛 `IllegalCharacterError`。导出前要清掉这些字符（Task 4 测试）。
4. 输出目录不存在（如 `--out a/b/c`）时应自动创建（Task 5 测试）。
5. Windows 上 `lingchu.xlsx` 正被 Excel 打开时保存会抛 `PermissionError`。此时 JSON 仍要写出，提示用户先关闭 Excel，并返回退出码 1（Task 5 测试）。

---

## File Structure

| 文件 | 职责 |
|---|---|
| `requirements.txt` | 依赖清单 |
| `.gitignore` | 忽略 `cache/`、`output/`、`__pycache__/` 等 |
| `lingchu/__init__.py` | 包标记（空文件） |
| `lingchu/parse.py` | `clean_text`、`parse_list`、`is_lingchu`、`split_name`、`parse_detail`，以及 `ListItem`、`Skill` 两个类型 |
| `lingchu/fetch.py` | `Fetcher`（缓存、限速、重试）、`FetchError` |
| `lingchu/dedup.py` | `skill_status`、`full_signature`、`name_signature`、`find_duplicates`、`DupGroup` |
| `lingchu/export.py` | `build_records`、`write_json`、`write_xlsx` |
| `main.py` | `run(fetcher, out_dir, log)` 和命令行入口 `main(argv)` |
| `tests/fixtures/*.html` | 真实详情页存档 |
| `tests/test_parse.py`、`tests/test_fetch.py`、`tests/test_dedup.py`、`tests/test_export.py`、`tests/test_main.py` | 各模块测试 |

---

### Task 1: 项目骨架与页面解析

**Files:**
- Create: `requirements.txt`, `.gitignore`, `lingchu/__init__.py`, `lingchu/parse.py`, `tests/__init__.py`, `tests/test_parse.py`
- Create（复制自探查期间下载的页面）: `tests/fixtures/321508.html`, `tests/fixtures/320511.html`, `tests/fixtures/319199.html`, `tests/fixtures/321988.html`, `tests/fixtures/321857.html`, `tests/fixtures/321858.html`

**Interfaces:**
- Produces:
  - `ListItem(id: int, name: str, url: str)`（namedtuple）
  - `Skill(category: str, name: str, attack_type: str, effect: str)`（namedtuple）
  - `LINGCHU_PREFIX = "[灵初]"`
  - `clean_text(s) -> str`
  - `parse_list(page: str) -> List[ListItem]`
  - `is_lingchu(name: str) -> bool`
  - `split_name(name: str) -> Tuple[str, str]`，返回 `(称号, 精灵名)`
  - `parse_detail(page: str) -> Optional[List[Skill]]`

- [ ] **Step 1: 建立骨架并安装依赖**

`requirements.txt`：
```
requests>=2.24
lxml>=4.5
openpyxl>=3.0
pytest>=8.0
```

`.gitignore`：
```
cache/
output/
__pycache__/
*.pyc
.pytest_cache/
```

`lingchu/__init__.py` 和 `tests/__init__.py` 都是空文件。

运行：
```bash
pip install openpyxl
mkdir -p tests/fixtures
cp "C:/Users/86198/AppData/Local/Temp/claude/C--Users-86198-Desktop-alx-aoqi-wiki/d2534dc9-71f8-44e4-86a3-0b90132e4b69/scratchpad/pages/"{321508,320511,319199,321988,321857,321858}.html tests/fixtures/
```

- [ ] **Step 2: 编写失败测试 `tests/test_parse.py`**

```python
import os

from lingchu.parse import (Skill, clean_text, is_lingchu, parse_detail,
                           parse_list, split_name)

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def load(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


LIST_HTML = """<html><body>
<ul class="daquanList clearfix lazyloadItem">
<li class="daquanItem pr"><a href="http://aoqi.100bt.com/jingling/321508.html" class="link1 pr" title="[灵初]至元御寰·极"><span>x</span></a></li>
<li class="daquanItem pr"><a href="http://aoqi.100bt.com/jingling/321565.html" class="link1 pr" title="永夜君王·极"></a></li>
<li class="daquanItem pr"><a href="http://aoqi.100bt.com/jingling/321508.html" class="link1 pr" title="[灵初]至元御寰·极"></a></li>
<li class="daquanItem pr"><a href="http://aoqi.100bt.com/xinde/100140.html" class="link1 pr" title="风影"></a></li>
<li class="daquanItem pr"><a href="http://aoqi.100bt.com/jingling/319842.html" class="link1 pr" title="玉魄衔雪·正理（神灵）"></a></li>
</ul>
<ul class="other"><li><a href="http://aoqi.100bt.com/jingling/1.html" class="link1" title="[灵初]不该出现"></a></li></ul>
</body></html>"""


def test_clean_text_removes_junk_and_whitespace():
    assert clean_text("<p>破魔涤世/p>（超物攻）") == "破魔涤世（超物攻）"
    assert clean_text("  万道御宇 \n （超物攻） ") == "万道御宇（超物攻）"
    assert clean_text("斩神使·L 女士") == "斩神使·L女士"
    assert clean_text("Lv 5") == "Lv 5"
    assert clean_text(None) == ""


def test_parse_list_skips_non_jingling_and_dedups():
    items = parse_list(LIST_HTML)
    assert [(i.id, i.name) for i in items] == [
        (321508, "[灵初]至元御寰·极"),
        (321565, "永夜君王·极"),
        (319842, "玉魄衔雪·正理（神灵）"),
    ]
    assert items[0].url == "http://aoqi.100bt.com/jingling/321508.html"


def test_is_lingchu():
    assert is_lingchu("[灵初]至元御寰·极")
    assert not is_lingchu("永夜君王·极")
    assert not is_lingchu("[炫彩]霞月金弦·路因加德")


def test_split_name():
    assert split_name("[灵初]至元御寰·极") == ("至元御寰", "极")
    assert split_name("[灵初]炎断·烬湮") == ("炎断", "烬湮")
    assert split_name("[灵初]无点号") == ("", "无点号")


def test_parse_detail_normal_page():
    skills = parse_detail(load("321508.html"))
    assert [s.category for s in skills] == ["普通技", "超杀技", "元素技", "神运技"]
    assert skills[0] == Skill("普通技", "万道御宇", "超物攻", "攻击1位精灵，造成200%攻击伤害。")
    assert skills[1].name == "极法归元" and skills[1].attack_type == "超物攻"
    assert skills[2].name == "元素技" and skills[2].attack_type == ""
    assert skills[3].effect.startswith("1.拥有[灵初被动]")


def test_parse_detail_six_rows():
    skills = parse_detail(load("320511.html"))
    assert [s.category for s in skills] == [
        "普通技", "超杀技", "神运技", "英雄技", "通灵普通技", "通灵超杀技"]
    assert skills[0].name == "炎断·烬湮万祟"
    assert skills[3].name == "幽令·虚蚀镇域" and skills[3].attack_type == ""


def test_parse_detail_junk_p_tag():
    skills = parse_detail(load("319199.html"))
    assert skills[1].name == "破魔涤世"
    assert skills[1].attack_type == "超物攻"


def test_parse_detail_placeholder_page():
    skills = parse_detail(load("321988.html"))
    assert skills == [Skill("敬请期待！", "敬请期待！", "", "敬请期待！")]


def test_parse_detail_without_skill_table():
    assert parse_detail("<html><body><table class='tujianTable'><tr><th class='title'>成长故事</th></tr></table></body></html>") is None


def test_parse_detail_empty_or_non_html_response():
    # Review Focus 2：200 但空内容或非 HTML 时不崩溃
    assert parse_detail("") is None
    assert parse_detail("   \n ") is None
    assert parse_detail("服务器繁忙") is None
```

- [ ] **Step 3: 运行测试，确认失败**

Run: `python -m pytest tests/test_parse.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'lingchu.parse'`

- [ ] **Step 4: 实现 `lingchu/parse.py`**

```python
"""列表页与详情页解析：纯函数，输入 HTML 字符串。"""
import re
from collections import namedtuple

from lxml import html as lxml_html

ListItem = namedtuple("ListItem", "id name url")
Skill = namedtuple("Skill", "category name attack_type effect")

LINGCHU_PREFIX = "[灵初]"

# 网站模板残渣，如「破魔涤世/p>」
_JUNK_RE = re.compile(r"</?p>|/p>")
# 非 ASCII 字符两侧的空白（中文之间的换行、缩进）
_CJK_SPACE_RE = re.compile(r"\s*([^\x00-\x7f])\s*")
_ID_RE = re.compile(r"/jingling/(\d+)\.html")
# 末尾的攻击类型括号，如「（超物攻）」
_ATTACK_RE = re.compile(r"^(.*?)[（(]([^（）()]*)[）)]$")


def clean_text(s):
    """去掉模板残渣，合并空白，并删除中文两侧的空白。"""
    s = _JUNK_RE.sub("", s or "")
    s = re.sub(r"\s+", " ", s).strip()
    return _CJK_SPACE_RE.sub(r"\1", s)


def _parse_html(page):
    """解析 HTML；空内容或无法解析时返回 None。"""
    if not page or not page.strip():
        return None
    try:
        return lxml_html.fromstring(page)
    except Exception:  # lxml 对空文档等情况抛 ParserError
        return None


def parse_list(page):
    """解析精灵大全列表页，按 ID 去重并保持首次出现的顺序。"""
    doc = _parse_html(page)
    if doc is None:
        return []
    items, seen = [], set()
    for a in doc.xpath('//ul[contains(@class,"daquanList")]/li//a[contains(@class,"link1")]'):
        href = a.get("href", "")
        m = _ID_RE.search(href)
        if not m:
            continue
        sid = int(m.group(1))
        if sid in seen:
            continue
        seen.add(sid)
        items.append(ListItem(sid, clean_text(a.get("title")), href))
    return items


def is_lingchu(name):
    return name.startswith(LINGCHU_PREFIX)


def split_name(name):
    """「[灵初]至元御寰·极」→ ("至元御寰", "极")；没有「·」时称号为空。"""
    base = name[len(LINGCHU_PREFIX):] if is_lingchu(name) else name
    if "·" in base:
        title, spirit = base.split("·", 1)
        return title, spirit
    return "", base


def parse_detail(page):
    """解析详情页技能表；页面没有「技能表」标题行时返回 None。"""
    doc = _parse_html(page)
    if doc is None:
        return None
    skills, inside, found = [], False, False
    for tr in doc.xpath('//table[contains(@class,"tujianTable")]//tr'):
        ths = tr.xpath("./th")
        if len(ths) == 1 and "title" in (ths[0].get("class") or "").split():
            # 遇到分节标题：只有「技能表」这一节是我们要的
            inside = clean_text(ths[0].text_content()) == "技能表"
            found = found or inside
            continue
        if not inside:
            continue
        tds = tr.xpath("./td")
        if len(tds) != 3:
            continue
        category, raw_name, effect = (clean_text(td.text_content()) for td in tds)
        m = _ATTACK_RE.match(raw_name)
        name, attack = (m.group(1), m.group(2)) if m else (raw_name, "")
        skills.append(Skill(category, name, attack, effect))
    return skills if found else None
```

- [ ] **Step 5: 运行测试，确认通过**

Run: `python -m pytest tests/test_parse.py -v`
Expected: 全部 PASS

- [ ] **Step 6: 提交**

```bash
git add requirements.txt .gitignore lingchu tests
git commit -m "feat: 列表页与详情页解析"
```

---

### Task 2: 带缓存、限速、重试的抓取器

**Files:**
- Create: `lingchu/fetch.py`, `tests/test_fetch.py`

**Interfaces:**
- Produces:
  - `class FetchError(Exception)`
  - `Fetcher(cache_dir, delay=0.5, retries=3, refresh=False, session=None, sleep=time.sleep, clock=time.monotonic)`
  - `Fetcher.get(url: str, cache_key: str) -> str`：`cache_key` 可以带子目录，如 `"list"`、`"pages/321508"`，对应 `{cache_dir}/{cache_key}.html`

- [ ] **Step 1: 编写失败测试 `tests/test_fetch.py`**

```python
import os

import pytest
import requests

from lingchu.fetch import FetchError, Fetcher


class FakeResp:
    def __init__(self, status, text):
        self.status_code = status
        self._text = text
        self.encoding = None

    @property
    def text(self):
        return self._text


class FakeSession:
    """按顺序返回预设结果；结果是异常时就抛出。"""

    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def get(self, url, timeout=None, headers=None):
        self.calls.append(url)
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += s

    def clock(self):
        return self.now


def make(tmp_path, results, **kw):
    clk = FakeClock()
    s = FakeSession(results)
    f = Fetcher(str(tmp_path), session=s, sleep=clk.sleep, clock=clk.clock, **kw)
    return f, s, clk


def test_downloads_and_caches(tmp_path):
    f, s, _ = make(tmp_path, [FakeResp(200, "页面")])
    assert f.get("http://x/1.html", "pages/1") == "页面"
    assert (tmp_path / "pages" / "1.html").read_text(encoding="utf-8") == "页面"
    # 第二次读缓存，不再发请求
    assert f.get("http://x/1.html", "pages/1") == "页面"
    assert len(s.calls) == 1


def test_refresh_ignores_cache(tmp_path):
    (tmp_path / "list.html").write_text("旧", encoding="utf-8")
    f, s, _ = make(tmp_path, [FakeResp(200, "新")], refresh=True)
    assert f.get("http://x/list", "list") == "新"
    assert (tmp_path / "list.html").read_text(encoding="utf-8") == "新"


def test_retries_with_backoff_then_succeeds(tmp_path):
    f, s, clk = make(tmp_path, [requests.ConnectionError("断"), FakeResp(500, ""), FakeResp(200, "好")], delay=0)
    assert f.get("http://x/1.html", "pages/1") == "好"
    assert len(s.calls) == 3
    assert [x for x in clk.sleeps if x >= 1] == [1, 2]


def test_gives_up_after_retries(tmp_path):
    f, s, clk = make(tmp_path, [requests.Timeout("慢")] * 4, delay=0)
    with pytest.raises(FetchError):
        f.get("http://x/1.html", "pages/1")
    assert len(s.calls) == 4
    assert [x for x in clk.sleeps if x >= 1] == [1, 2, 4]


def test_failed_download_leaves_no_cache_file(tmp_path):
    # Review Focus 1：失败时不留下残缺缓存
    f, _, _ = make(tmp_path, [requests.ConnectionError("断")] * 4, delay=0)
    with pytest.raises(FetchError):
        f.get("http://x/1.html", "pages/1")
    assert not (tmp_path / "pages" / "1.html").exists()
    leftovers = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert leftovers == []


def test_throttles_between_requests(tmp_path):
    f, _, clk = make(tmp_path, [FakeResp(200, "a"), FakeResp(200, "b")], delay=0.5)
    f.get("http://x/1.html", "pages/1")
    f.get("http://x/2.html", "pages/2")
    assert clk.sleeps == [0.5]


def test_forces_utf8(tmp_path):
    resp = FakeResp(200, "文")
    f, _, _ = make(tmp_path, [resp])
    f.get("http://x/1.html", "pages/1")
    assert resp.encoding == "utf-8"
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/test_fetch.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'lingchu.fetch'`

- [ ] **Step 3: 实现 `lingchu/fetch.py`**

```python
"""HTTP 抓取：磁盘缓存 + 请求限速 + 指数退避重试。"""
import os
import time

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


class FetchError(Exception):
    pass


class Fetcher:
    def __init__(self, cache_dir, delay=0.5, retries=3, refresh=False,
                 session=None, sleep=time.sleep, clock=time.monotonic):
        self.cache_dir = cache_dir
        self.delay = delay
        self.retries = retries
        self.refresh = refresh
        self.session = session or requests.Session()
        self.sleep = sleep
        self.clock = clock
        self._last = None  # 上一次实际发出请求的时刻

    def get(self, url, cache_key):
        path = os.path.join(self.cache_dir, cache_key + ".html")
        if not self.refresh and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return f.read()
        text = self._download(url)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # 先写临时文件再替换，避免中断时留下残缺缓存
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        return text

    def _download(self, url):
        last_err = None
        for attempt in range(self.retries + 1):
            if attempt:
                self.sleep(2 ** (attempt - 1))  # 1s、2s、4s
            self._throttle()
            try:
                r = self.session.get(url, timeout=15, headers={"User-Agent": UA})
                if r.status_code != 200:
                    raise FetchError("HTTP %d" % r.status_code)
                r.encoding = "utf-8"
                return r.text
            except (requests.RequestException, FetchError) as e:
                last_err = e
        raise FetchError("%s 抓取失败：%s" % (url, last_err))

    def _throttle(self):
        if self._last is not None:
            wait = self.delay - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = self.clock()
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/test_fetch.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add lingchu/fetch.py tests/test_fetch.py
git commit -m "feat: 带缓存、限速与重试的抓取器"
```

---

### Task 3: 技能表状态与重复分组

**Files:**
- Create: `lingchu/dedup.py`, `tests/test_dedup.py`

**Interfaces:**
- Consumes: `Skill`（来自 `lingchu.parse`）
- Produces:
  - `PLACEHOLDER = "敬请期待"`、`TYPE_FULL = "整表完全相同"`、`TYPE_NAME = "技能名相同（特效不同或未公布）"`
  - `DupGroup(id: str, type: str, members: List[int])`（namedtuple）
  - `skill_status(skills: Optional[List[Skill]]) -> str`
  - `full_signature(skills) -> Optional[tuple]`
  - `name_signature(skills) -> Optional[frozenset]`
  - `find_duplicates(skills_by_id: Dict[int, Optional[List[Skill]]]) -> List[DupGroup]`

- [ ] **Step 1: 编写失败测试 `tests/test_dedup.py`**

```python
from lingchu.dedup import (TYPE_FULL, TYPE_NAME, find_duplicates,
                           full_signature, name_signature, skill_status)
from lingchu.parse import Skill

PH = "敬请期待！"


def table(n1, n2, eff="攻击1位精灵", gen="神运技效果"):
    return [Skill("普通技", n1, "超物攻", eff),
            Skill("超杀技", n2, "超物攻", eff),
            Skill("神运技", "神运技", "", gen)]


FULL_PH = [Skill(PH, PH, "", PH)]


def test_skill_status():
    assert skill_status(None) == "页面无技能表"
    assert skill_status([]) == "未公布"
    assert skill_status(FULL_PH) == "未公布"
    assert skill_status(table("a", "b", eff=PH, gen=PH)) == "未公布"
    assert skill_status(table("a", "b", eff=PH)) == "部分待公布"
    assert skill_status(table("a", "b")) == "完整"


def test_full_signature_ignores_placeholder_tables():
    assert full_signature(table("a", "b")) == full_signature(table("a", "b"))
    assert full_signature(table("a", "b", eff=PH)) is None
    assert full_signature(None) is None
    assert full_signature([]) is None


def test_name_signature_excludes_generic_and_placeholder():
    assert name_signature(table("a", "b")) == frozenset({"a", "b"})
    assert name_signature(FULL_PH) is None
    assert name_signature([Skill("神运技", "神运技", "", "x")]) is None
    assert name_signature(None) is None


def test_find_duplicates_full_and_name_groups():
    data = {
        321857: table("圣镜启示", "神意解析"),            # 亦
        321858: table("圣镜启示", "神意解析"),            # 赤：整表相同
        319013: table("旧忆梦影", "溯光追忆", eff=PH),    # 弥梦离两形态：技能名相同
        319014: table("旧忆梦影", "溯光追忆", eff=PH),
        321980: FULL_PH,                                  # 全占位：不入组
        321988: FULL_PH,
        321508: table("万道御宇", "极法归元"),            # 无关
        300000: None,                                     # 无技能表
    }
    groups = find_duplicates(data)
    assert [(g.id, g.type, g.members) for g in groups] == [
        ("D01", TYPE_NAME, [319013, 319014]),
        ("D02", TYPE_FULL, [321857, 321858]),
    ]


def test_find_duplicates_mixed_full_and_name_is_name_type():
    data = {
        1: table("x", "y"),
        2: table("x", "y"),
        3: table("x", "y", eff="改过的文案"),
    }
    groups = find_duplicates(data)
    assert len(groups) == 1
    assert groups[0].members == [1, 2, 3]
    assert groups[0].type == TYPE_NAME


def test_find_duplicates_empty():
    assert find_duplicates({}) == []
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/test_dedup.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'lingchu.dedup'`

- [ ] **Step 3: 实现 `lingchu/dedup.py`**

```python
"""技能表状态判定与本体间重复分组（纯函数）。"""
from collections import namedtuple

PLACEHOLDER = "敬请期待"
TYPE_FULL = "整表完全相同"
TYPE_NAME = "技能名相同（特效不同或未公布）"

DupGroup = namedtuple("DupGroup", "id type members")


def _has_placeholder(skill):
    return any(PLACEHOLDER in field for field in skill)


def skill_status(skills):
    if skills is None:
        return "页面无技能表"
    holes = [PLACEHOLDER in s.effect for s in skills]
    if not skills or all(holes):
        return "未公布"
    if any(holes):
        return "部分待公布"
    return "完整"


def full_signature(skills):
    """整表签名；只要有任一行含占位就不参与比较。"""
    if not skills or any(_has_placeholder(s) for s in skills):
        return None
    return tuple(tuple(s) for s in skills)


def name_signature(skills):
    """技能名集合：排除占位名和与分类同名的通用名（如「神运技」）。"""
    if not skills:
        return None
    names = frozenset(s.name for s in skills
                      if PLACEHOLDER not in s.name and s.name != s.category)
    return names or None


def find_duplicates(skills_by_id):
    """整表签名相同或技能名签名相同即相连，用并查集求连通分量。"""
    ids = sorted(skills_by_id)
    parent = {i: i for i in ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for sig_fn in (full_signature, name_signature):
        first = {}
        for i in ids:
            sig = sig_fn(skills_by_id[i])
            if sig is None:
                continue
            if sig in first:
                parent[find(i)] = find(first[sig])
            else:
                first[sig] = i

    comps = {}
    for i in ids:
        comps.setdefault(find(i), []).append(i)

    groups = []
    for members in sorted((m for m in comps.values() if len(m) >= 2), key=lambda m: m[0]):
        fulls = {full_signature(skills_by_id[i]) for i in members}
        kind = TYPE_FULL if len(fulls) == 1 and None not in fulls else TYPE_NAME
        groups.append(DupGroup("D%02d" % (len(groups) + 1), kind, members))
    return groups
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/test_dedup.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add lingchu/dedup.py tests/test_dedup.py
git commit -m "feat: 技能表状态判定与重复分组"
```

---

### Task 4: JSON 与 Excel 导出

**Files:**
- Create: `lingchu/export.py`, `tests/test_export.py`

**Interfaces:**
- Consumes: `ListItem`、`Skill`、`split_name`（来自 `lingchu.parse`）；`skill_status`、`DupGroup`（来自 `lingchu.dedup`）
- Produces:
  - `SOURCE`（列表页 URL 常量）
  - `build_records(items: List[ListItem], skills_by_id: Dict[int, Optional[List[Skill]]], groups: List[DupGroup]) -> List[dict]`：按 ID 降序；dict 的键为 `id`、`name`、`title`、`spirit`、`url`、`status`、`dup_group`、`skills`，其中 `skills` 是 `[{category, name, attack_type, effect}]`
  - `write_json(path, records, groups, failed, now=None)`
  - `write_xlsx(path, records, groups)`

- [ ] **Step 1: 编写失败测试 `tests/test_export.py`**

```python
import datetime
import json

from openpyxl import load_workbook

from lingchu.dedup import DupGroup
from lingchu.export import build_records, write_json, write_xlsx
from lingchu.parse import ListItem, Skill

ITEMS = [
    ListItem(321857, "[灵初]圣意解神·亦", "http://aoqi.100bt.com/jingling/321857.html"),
    ListItem(321858, "[灵初]圣意解神·赤", "http://aoqi.100bt.com/jingling/321858.html"),
    ListItem(321988, "[灵初]断界终湮·路因加德", "http://aoqi.100bt.com/jingling/321988.html"),
]
SK = [Skill("普通技", "圣镜启示", "超物攻", "攻击1位精灵"),
      Skill("神运技", "神运技", "", "拥有[灵初被动]")]
SKILLS = {321857: SK, 321858: SK, 321988: [Skill("敬请期待！", "敬请期待！", "", "敬请期待！")]}
GROUPS = [DupGroup("D01", "整表完全相同", [321857, 321858])]


def test_build_records_sorted_desc_with_fields():
    recs = build_records(ITEMS, SKILLS, GROUPS)
    assert [r["id"] for r in recs] == [321988, 321858, 321857]
    r = recs[2]
    assert r["title"] == "圣意解神" and r["spirit"] == "亦"
    assert r["status"] == "完整" and r["dup_group"] == "D01"
    assert r["skills"][0] == {"category": "普通技", "name": "圣镜启示",
                              "attack_type": "超物攻", "effect": "攻击1位精灵"}
    assert recs[0]["status"] == "未公布" and recs[0]["dup_group"] is None


def test_build_records_handles_missing_table():
    recs = build_records(ITEMS[:1], {321857: None}, [])
    assert recs[0]["status"] == "页面无技能表" and recs[0]["skills"] == []


def test_write_json_roundtrip(tmp_path):
    recs = build_records(ITEMS, SKILLS, GROUPS)
    p = tmp_path / "lingchu.json"
    failed = [{"id": 1, "name": "x", "error": "超时"}]
    write_json(str(p), recs, GROUPS, failed, now=datetime.datetime(2026, 10, 1, 18, 0, 0))
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["count"] == 3
    assert data["generated_at"] == "2026-10-01T18:00:00"
    assert data["duplicate_groups"] == [{"id": "D01", "type": "整表完全相同", "members": [321857, 321858]}]
    assert data["failed"] == failed
    assert data["spirits"][0]["name"] == "[灵初]断界终湮·路因加德"
    assert "圣意解神" in p.read_text(encoding="utf-8")  # 中文不转义


def test_write_xlsx_three_sheets(tmp_path):
    recs = build_records(ITEMS, SKILLS, GROUPS)
    p = tmp_path / "lingchu.xlsx"
    write_xlsx(str(p), recs, GROUPS)
    wb = load_workbook(str(p))
    assert wb.sheetnames == ["精灵总览", "技能表", "重复技能表"]
    assert wb["精灵总览"].max_row == 1 + 3
    assert wb["技能表"].max_row == 1 + 2 + 2 + 1
    assert wb["重复技能表"].max_row == 1 + 1
    assert wb["精灵总览"]["A1"].value == "ID"
    assert wb["精灵总览"].freeze_panes == "A2"
    assert wb["重复技能表"]["C2"].value == "[灵初]圣意解神·亦、[灵初]圣意解神·赤"
    assert wb["技能表"]["C2"].value == 1


def test_write_xlsx_strips_illegal_chars(tmp_path):
    # Review Focus 3：控制字符不能让 openpyxl 崩溃
    items = [ListItem(1, "[灵初]坏\x07字", "u")]
    recs = build_records(items, {1: [Skill("普通技", "技\x01", "", "特效\x0b末")]}, [])
    p = tmp_path / "x.xlsx"
    write_xlsx(str(p), recs, [])
    ws = load_workbook(str(p))["技能表"]
    assert ws["B2"].value == "[灵初]坏字"
    assert ws["E2"].value == "技"
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/test_export.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'lingchu.export'`

- [ ] **Step 3: 实现 `lingchu/export.py`**

```python
"""把抓取结果写成 JSON 与 Excel。"""
import datetime
import json

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from lingchu.dedup import skill_status
from lingchu.parse import split_name

SOURCE = "http://aoqi.100bt.com/jingling/daquan_list.html"


def build_records(items, skills_by_id, groups):
    """组装输出记录，按 ID 降序（与网站一致，最新在前）。"""
    group_of = {m: g.id for g in groups for m in g.members}
    records = []
    for it in sorted(items, key=lambda x: -x.id):
        skills = skills_by_id[it.id]
        title, spirit = split_name(it.name)
        records.append({
            "id": it.id,
            "name": it.name,
            "title": title,
            "spirit": spirit,
            "url": it.url,
            "status": skill_status(skills),
            "dup_group": group_of.get(it.id),
            "skills": [{"category": s.category, "name": s.name,
                        "attack_type": s.attack_type, "effect": s.effect}
                       for s in (skills or [])],
        })
    return records


def write_json(path, records, groups, failed, now=None):
    now = now or datetime.datetime.now()
    data = {
        "source": SOURCE,
        "generated_at": now.isoformat(timespec="seconds"),
        "count": len(records),
        "spirits": records,
        "duplicate_groups": [{"id": g.id, "type": g.type, "members": list(g.members)}
                             for g in groups],
        "failed": failed,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _safe(v):
    # Excel 不接受部分控制字符
    return ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v


def _fill_sheet(ws, header, rows, widths, wrap_col=None):
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append([_safe(v) for v in row])
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    if wrap_col:
        for (cell,) in ws.iter_rows(min_row=2, min_col=wrap_col, max_col=wrap_col):
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def write_xlsx(path, records, groups):
    wb = Workbook()
    overview = wb.active
    overview.title = "精灵总览"
    _fill_sheet(
        overview,
        ["ID", "名字", "称号", "精灵名", "技能数", "技能表状态", "重复组", "链接"],
        [[r["id"], r["name"], r["title"], r["spirit"], len(r["skills"]),
          r["status"], r["dup_group"] or "", r["url"]] for r in records],
        widths=[10, 30, 16, 14, 8, 12, 8, 45],
    )
    _fill_sheet(
        wb.create_sheet("技能表"),
        ["精灵ID", "名字", "序号", "分类", "技能名", "攻击类型", "特效"],
        [[r["id"], r["name"], n, s["category"], s["name"], s["attack_type"], s["effect"]]
         for r in records for n, s in enumerate(r["skills"], 1)],
        widths=[10, 30, 6, 12, 24, 10, 100],
        wrap_col=7,
    )
    name_of = {r["id"]: r["name"] for r in records}
    _fill_sheet(
        wb.create_sheet("重复技能表"),
        ["组号", "判定类型", "成员", "成员ID"],
        [[g.id, g.type, "、".join(name_of.get(m, str(m)) for m in g.members),
          "、".join(str(m) for m in g.members)] for g in groups],
        widths=[8, 32, 60, 30],
    )
    wb.save(path)
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/test_export.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add lingchu/export.py tests/test_export.py
git commit -m "feat: JSON 与 Excel 导出"
```

---

### Task 5: 主流程与命令行

**Files:**
- Create: `main.py`, `tests/test_main.py`

**Interfaces:**
- Consumes: `Fetcher`、`FetchError`、`parse_list`、`parse_detail`、`is_lingchu`、`find_duplicates`、`build_records`、`write_json`、`write_xlsx`
- Produces:
  - `LIST_URL`
  - `run(fetcher, out_dir, log=print) -> int`：退出码 0 表示成功，1 表示失败；`fetcher` 只需提供 `get(url, cache_key)` 方法
  - `main(argv=None) -> int`

- [ ] **Step 1: 编写失败测试 `tests/test_main.py`**

```python
import json
import os

import main as app
from lingchu.fetch import FetchError

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def load(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


def list_html(entries):
    lis = "".join(
        '<li><a href="http://aoqi.100bt.com/jingling/%d.html" class="link1 pr" title="%s"></a></li>' % e
        for e in entries)
    return '<html><body><ul class="daquanList">%s</ul></body></html>' % lis


class FakeFetcher:
    def __init__(self, pages):
        self.pages = pages  # cache_key -> 文本或异常

    def get(self, url, cache_key):
        v = self.pages[cache_key]
        if isinstance(v, Exception):
            raise v
        return v


ENTRIES = [(321858, "[灵初]圣意解神·赤"), (321857, "[灵初]圣意解神·亦"),
           (321565, "永夜君王·极"), (321508, "[灵初]至元御寰·极"),
           (321988, "[灵初]断界终湮·路因加德"), (999, "[灵初]抓取失败的精灵")]


def pages():
    return {
        "list": list_html(ENTRIES),
        "pages/321858": load("321858.html"),
        "pages/321857": load("321857.html"),
        "pages/321508": load("321508.html"),
        "pages/321988": load("321988.html"),
        "pages/999": FetchError("超时"),
    }


def test_run_end_to_end(tmp_path):
    logs = []
    code = app.run(FakeFetcher(pages()), str(tmp_path), log=logs.append)
    assert code == 0
    data = json.loads((tmp_path / "lingchu.json").read_text(encoding="utf-8"))
    names = [s["name"] for s in data["spirits"]]
    assert "永夜君王·极" not in names                     # 皮肤不抓
    assert names == ["[灵初]断界终湮·路因加德", "[灵初]圣意解神·赤",
                     "[灵初]圣意解神·亦", "[灵初]至元御寰·极"]
    assert data["duplicate_groups"] == [
        {"id": "D01", "type": "整表完全相同", "members": [321857, 321858]}]
    assert data["failed"] == [{"id": 999, "name": "[灵初]抓取失败的精灵", "error": "超时"}]
    assert (tmp_path / "lingchu.xlsx").exists()
    assert any("失败 1" in line for line in logs)


def test_run_list_failure_returns_1(tmp_path):
    logs = []
    code = app.run(FakeFetcher({"list": FetchError("断网")}), str(tmp_path), log=logs.append)
    assert code == 1
    assert any("列表页" in line for line in logs)


def test_run_no_lingchu_returns_1(tmp_path):
    logs = []
    code = app.run(FakeFetcher({"list": list_html([(1, "普通精灵")])}), str(tmp_path), log=logs.append)
    assert code == 1
    assert any("[灵初]" in line for line in logs)


def test_run_creates_missing_out_dir(tmp_path):
    # Review Focus 4：输出目录不存在时自动创建
    out = tmp_path / "a" / "b" / "c"
    assert app.run(FakeFetcher(pages()), str(out), log=lambda s: None) == 0
    assert (out / "lingchu.json").exists()


def test_run_xlsx_locked_keeps_json(tmp_path, monkeypatch):
    # Review Focus 5：Excel 占用文件时 JSON 照常写出，提示后返回 1
    def locked(*a, **k):
        raise PermissionError("被占用")
    monkeypatch.setattr(app, "write_xlsx", locked)
    logs = []
    code = app.run(FakeFetcher(pages()), str(tmp_path), log=logs.append)
    assert code == 1
    assert (tmp_path / "lingchu.json").exists()
    assert any("关闭" in line for line in logs)
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/test_main.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'main'`

- [ ] **Step 3: 实现 `main.py`**

```python
"""抓取奥奇传说 [灵初] 精灵技能表，输出 JSON 与 Excel。"""
import argparse
import os
import sys
from collections import Counter

from lingchu.dedup import find_duplicates
from lingchu.export import build_records, write_json, write_xlsx
from lingchu.fetch import FetchError, Fetcher
from lingchu.parse import is_lingchu, parse_detail, parse_list

LIST_URL = "http://aoqi.100bt.com/jingling/daquan_list.html"


def run(fetcher, out_dir, log=print):
    try:
        items = [it for it in parse_list(fetcher.get(LIST_URL, "list")) if is_lingchu(it.name)]
    except FetchError as e:
        log("列表页抓取失败：%s" % e)
        return 1
    if not items:
        log("警告：列表页未解析出任何 [灵初] 精灵，页面结构可能已变化")
        return 1

    skills_by_id, ok, failed = {}, [], []
    for n, it in enumerate(items, 1):
        try:
            skills_by_id[it.id] = parse_detail(fetcher.get(it.url, "pages/%d" % it.id))
            ok.append(it)
        except FetchError as e:
            failed.append({"id": it.id, "name": it.name, "error": str(e)})
        log("[%d/%d] %s" % (n, len(items), it.name))

    groups = find_duplicates(skills_by_id)
    records = build_records(ok, skills_by_id, groups)
    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "lingchu.json")
    xlsx_path = os.path.join(out_dir, "lingchu.xlsx")
    write_json(json_path, records, groups, failed)

    code = 0
    try:
        write_xlsx(xlsx_path, records, groups)
    except PermissionError:
        log("无法写入 %s：文件可能正被 Excel 打开，请关闭后重新运行" % xlsx_path)
        code = 1

    status = Counter(r["status"] for r in records)
    log("完成：%d 个 [灵初] 本体（%s），重复组 %d 个，失败 %d 个" % (
        len(records), "、".join("%s %d" % kv for kv in status.most_common()),
        len(groups), len(failed)))
    for f in failed:
        log("  失败 %d %s：%s" % (f["id"], f["name"], f["error"]))
    log("输出：%s%s" % (json_path, "" if code else "，" + xlsx_path))
    return code


def main(argv=None):
    # Windows 控制台可能是 GBK，遇到无法编码的字符时替换，不让程序崩溃
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="抓取奥奇传说 [灵初] 精灵技能表")
    p.add_argument("--refresh", action="store_true", help="忽略缓存，重新下载所有页面")
    p.add_argument("--delay", type=float, default=0.5, help="两次请求之间的最小间隔（秒）")
    p.add_argument("--out", default="output", help="输出目录")
    p.add_argument("--cache", default="cache", help="缓存目录")
    a = p.parse_args(argv)
    return run(Fetcher(a.cache, delay=a.delay, refresh=a.refresh), a.out)


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest -v`
Expected: 全部 PASS（包括 Task 1–4 的测试）

- [ ] **Step 5: 提交**

```bash
git add main.py tests/test_main.py
git commit -m "feat: 主流程与命令行入口"
```

---

### Task 6: 真实网站运行验证

**Files:**
- 无代码改动（发现问题时回到对应 Task 修复，并补上测试）

- [ ] **Step 1: 真实运行**

Run: `python main.py`
Expected：
- 退出码 0，失败 0 个；
- 汇总里的本体数等于当前列表页 `[灵初]` 条目数（2026-10-01 为 173）；
- 生成 `output/lingchu.json` 和 `output/lingchu.xlsx`。

- [ ] **Step 2: 抽查结果**

Run：
```bash
python -c "import json;d=json.load(open('output/lingchu.json',encoding='utf-8'));n={s['name']:s for s in d['spirits']};print(d['count']);print('永夜君王·极' in n);print(n['[灵初]至元御寰·极']['skills'][0]);print([(g['id'],g['type'],[x for x in g['members']]) for g in d['duplicate_groups']])"
```

Expected：
- `count` 为 173；
- `永夜君王·极` 不在结果中（`False`）；
- 至元御寰·极 的第一个技能是「万道御宇 / 超物攻」；
- 重复组里包含 圣意解神 亦/赤（整表完全相同）和 弥梦离 溯游洄梦/溯游忆梦（技能名相同），且没有把全占位的 4 个新精灵归为一组。

- [ ] **Step 3: 缓存二次运行**

Run: `python main.py`
Expected：几秒内完成（全部命中缓存），输出与第一次相同。

- [ ] **Step 4: 提交（若有修复）**

```bash
git status
```
