# Air奥奇传说 + MaaFramework + Agent（dsh）纯后台自动对战工具设计方案

> **日期**：2026-12-10  
> **状态**：设计草案（待 Phase 0 真机 PoC 验收后冻结实施）  
> **目标客户端**：仅支持 **Air奥奇传说**（`Aoqi.RustHost` + Ruffle），不再兼容/维护 My奥奇传说Pro。  
> **核心场景**：用户在前台正常办公/娱乐，由 Agent（如 `dsh`）在**完全后台、无前台干扰**的前提下自动玩奥奇传说**竞技场**与**排位赛**，并复用 `d:\aoqi-wiki` 现有的只读内存监听、对战模拟器、PVP 求解器与战报复盘能力形成闭环。

---

## 1. 目标与硬性约束

### 1.1 核心目标
1. **前台零干扰（Zero Foreground Interference）**：
   - 不抢占系统前台窗口焦点（`GetForegroundWindow()` 全程不变）；
   - 不移动物理鼠标指针、不向系统前台注入键盘按键；
   - **不读写系统剪贴板**（用户前台 `Ctrl+C / Ctrl+V` 完全不受影响）；
   - 允许 Air奥奇窗口被其他窗口**完全遮挡**，或放置于副屏 / 其他 Windows 虚拟桌面。
   - 唯一使用前提：**不要将 Air奥奇窗口最小化**（最小化后 Ruffle 会停止渲染与输入消息处理）。
2. **感知与决策解耦**：
   - **视觉/UI 交互**交给 MaaFramework（页面状态机、模板/颜色/OCR 识别、弹窗容错）；
   - **精确敌方数据**走本仓库已验证的只读内存旁路（`aoqi_client/memlive.py` + `aoqi_sim/live.py`），不靠 OCR 盲认上百种皮肤/星神/星轮；
   - **战术算阵**走本仓库现有求解器（`aoqi_sim/solver/` + `tools/solve_pvp.py`）与实时同步的个人背包（`aoqi_sim/roster_live.py` → `output/roster.json`）；
   - **高层指挥与异常兜底**交给 Agent（`dsh`），通过标准 MCP Server / CLI 驱动。

### 1.2 不可突破的红线约束
1. **只读与合规红线**：
   - 内存侧**只允许只读 `ReadProcessMemory`**，严禁写内存、DLL 注入、Hook 或伪造加密上行协议包；
   - 所有游戏交互必须通过正常窗口消息触发客户端自身发包。
2. **防资损安全护栏（硬编码于执行层，Agent 不可绕过）**：
   - 禁止自动点击任何涉及钻石消费、付费购买次数、重置/强化消耗的确认弹窗；
   - 强制支持三档权限模式（`observe` / `semi_auto` / `full_auto`）、每日场次上限、连败熔断与全局急停。
3. **模拟器口径红线**：
   - 求解器输出一律携带 **Wilson 95% 置信区间 + 相对排序 + 未建模/待验证覆盖告警**，严禁把同步重放一致率当真实胜率；Agent 需据此回避高不确定性对手。
4. **C 盘空间保护（遵循 `CLAUDE.md`）**：
   - MaaFramework（`maafw`）、PaddleOCR/ONNX 模型、Python 虚拟环境及缓存**全部落盘 D 盘**（`D:\aoqi-envs\maa-agent\` 与 `D:\aoqi-envs\.cache\`），严禁向 C 盘写入重型依赖或大日志。
5. **仓库分层边界**：
   - `aoqi_sim/` 不得反向依赖 `tools/`；新建的 Maa 桥接与 Agent 网关应作为独立顶层包（`aoqi_maa/`），仅向上调用 `aoqi_sim` / `aoqi_client` 及抽离后的窗口底库。

---

## 2. 方案选型：为什么用 `MaaFramework + CustomController`？

| 维度 | 继续扩展手写 Win32 脚本 | MaaFramework 原生 `Win32Controller` | **MaaFramework + Air `CustomController`（推荐）** |
|---|---|---|---|
| 弹窗/状态机容错 | 弱（硬编码坐标 + `state_probes` 维护成本高） | 强（Pipeline JSON + OCR + 模板匹配 + 自动重试） | **强（完整吃满 Maa 识别与 Pipeline 生态）** |
| Air奥奇子窗口漂移自愈（`-31586`） | 已有（`tools/arena_rank/ui.py`） | **不支持**（绑定死静态 `hwnd`，切页后失效） | **支持（每次操作前校验句柄并自动重绑）** |
| 顶部 40px 工具栏偏移裁剪 | 已有（`960×600 → 960×560`） | 需外部额外处理，坐标易漂 | **内置统一裁剪为标准 `960×560` 舞台坐标系** |
| 后台假激活点击 | 已有（`WM_ACTIVATE` + `WM_SETFOCUS` + `PostMessage`） | 通用投递不一定补 Air 所需假激活序列 | **直接复用本机已验证序列** |
| 纯后台不碰剪贴板输阵型码 | 已有（`paste.py` 15ms 限速 `WM_CHAR`） | 原生 `input_text` 无 Ruffle 15ms 防卡死限速 | **内置 `WM_CHAR` 15ms 限速 + 退格清空** |
| 旁路精确读守阵/战报 | 独立脚本拼装 | 需自己桥接 | **原生注册 `CustomRecognition` / `CustomAction` 挂载 `memlive` 与 `solver`** |

**核心结论**：把仓库里针对 Air奥奇调教成熟的底层驱动封装成 MaaFramework 的 **`CustomController`**，既零损耗复用已踩完的 Air/Ruffle 底层坑，又把 UI 状态识别、弹窗处理、OCR、可视化调试日志全部交给 MaaFramework。

---

## 3. 总体分层架构

```mermaid
flowchart TD
    subgraph L3["Layer 3 · Agent 决策与网关层"]
        DSH["dsh / 其他 Agent<br/>(挑对手 / 风险权衡 / 异常兜底 / 战后复盘)"]
        MCP["aoqi-maa MCP Server & CLI<br/>(结构化工具接口)"]
        GUARD["硬编码安全护栏<br/>(禁花钻 / 场次上限 / 连败熔断 / 急停)"]
        DSH <--> MCP
        MCP --> GUARD
    end

    subgraph L2["Layer 2 · 战术参谋与审计层 (复用 aoqi-wiki)"]
        LIVE["LiveWatcher (aoqi_sim/live.py)<br/>只读内存监听对手守阵 & 防御之力 bi"]
        ROSTER["RosterLive (aoqi_sim/roster_live.py)<br/>个人背包自动同步 output/roster.json"]
        SOLVER["PVP 求解器 (aoqi_sim/solver)<br/>CP-SAT + pymoo / 排位快查缓存"]
        AUDIT["复盘审计 (battle_sim_main replay & coverage)<br/>未建模风险标记 & 翻车归因"]
    end

    subgraph L1["Layer 1 · MaaFramework 视觉与状态机层"]
        TASKER["Maa Tasker + Pipeline JSON<br/>(页面识别 / 弹窗兜底 / 确定性流转)"]
        REC["内置视觉识别 + CustomRecognition<br/>(TemplateMatch / ColorMatch / OCR / 内存状态校验)"]
        ACT["CustomAction<br/>(WM_CHAR 导码 / 同步抓守阵 / 等战报)"]
        CTRL["AirCustomController<br/>(WGC 后台截屏 / PostMessage 点击 / 句柄自愈)"]
        TASKER --> REC
        TASKER --> ACT
        TASKER --> CTRL
    end

    subgraph L0["Layer 0 · Air奥奇传说客户端 (后台未最小化)"]
        AIR["Aoqi.RustHost + Ruffle (960×560 舞台)"]
    end

    GUARD --> TASKER
    GUARD --> SOLVER
    GUARD --> AUDIT
    ACT --> LIVE
    SOLVER --> LIVE
    SOLVER --> ROSTER
    SOLVER --> AUDIT
    CTRL <-->|"WGC 截屏 / PostMessage / WM_CHAR"| AIR
    LIVE -.->|"ReadProcessMemory (只读)"| AIR
    ROSTER -.->|"ReadProcessMemory (只读)"| AIR
```

---

## 4. 纯后台核心机制设计（Air奥奇专属）

### 4.1 后台无遮挡截屏策略
Air奥奇的 Ruffle 舞台走 GPU 硬件加速，且顶层窗口（`960×600`）含顶部 40px 工具栏。`AirCustomController.screencap()` 按以下策略输出标准 `960×560` BGR 图像：
1. **前置检查**：若 `IsIconic(top_hwnd)` 为真（窗口被最小化），**绝不偷偷恢复/弹前台**，直接返回结构化错误 `WINDOW_MINIMIZED`，由上层暂停并通知用户还原窗口到后台；
2. **首选后端：WGC（Windows Graphics Capture / `FramePool`）**——支持窗口被其他窗口**完全遮挡**时抓取 GPU 硬件加速画面而不黑屏（可复用 MaaFramework 底层 WGC 能力或轻量 Python WGC 捕获封装）；
3. **备选后端：`PrintWindow(hwnd, dc, PW_RENDERFULLCONTENT)`**——Phase 0 实测对比两种后端在“完全遮挡 + Ruffle 战斗动画”下的黑屏率与 CPU 占用，选定默认项；
4. **统一裁剪**：按 `viewport_client_offset(top_hwnd)`（Air 为 `(0, 40)`）裁出纯净 `960×560` 舞台像素，保证所有 Maa 模板、ROI 与坐标与窗口外框无关。

### 4.2 后台点击与句柄漂移自愈
复用 `tools/arena_rank/ui.py` 已验证机制，并抽离为无 `tools/` 依赖的底层模块 `aoqi_maa/air_driver.py`：
1. **目标子窗口发现**：优先匹配可见、非离屏（`left > -16000`）的 `title == "ruffle"` 或 `960×560` 的 `Aoqi.RustHost` 子窗口；
2. **操作前自愈**：每次 `click` / `input_text` 前检查 `_is_target_usable(target_hwnd, top_hwnd)`；若 Air 切页导致旧子窗口失效或移至 `-31586`，自动重新枚举并重绑，无需重启会话；
3. **后台假激活 + 点击**：发 `WM_ACTIVATE(WA_ACTIVE)` + `WM_SETFOCUS` → `WM_MOUSEMOVE` → `WM_LBUTTONDOWN` → `WM_LBUTTONUP`，全程不调用 `SetForegroundWindow`；
4. **微随机防风控**：在目标按钮安全内缩框内做 ±2~3px 坐标抖动，点击间隔做随机抖动（如 40~90ms）。

### 4.3 纯后台阵型代码导入（不碰剪贴板）
沿用 `tools/trial_auto/paste.py` 2026-11-29 实测结论：
1. 后台点击布阵界面的「导入阵型」按钮 → Maa 视觉确认导入弹窗已出现；
2. 后台点击代码输入框；
3. **清空输入框残留**（关键：避免重试时把新代码拼到旧代码后面）：
   - 优先验证纯后台清空方式（连续发送适量 `WM_KEYDOWN/UP VK_BACK` + `VK_DELETE`，或验证 `PostMessage` `EM_SETSEL` / 全选是否对 Ruffle 生效，**禁止调用切前台的 `SendInput Ctrl+A`**）；
4. **逐字 `WM_CHAR` 投递**：以 `15ms/字` 节流逐字投递 `AQ...LEGEND`（120 字约 1.8 秒，不堵 Ruffle 主线程，**完全不碰系统剪贴板**）；
5. 点击「确认导入」后，必须经 **视觉反馈（弹窗关闭/无错误提示）+ 阵型格变化校验** 确认导入成功，才允许进入开战步骤。

### 4.4 已知限制的务实规避：大厅悬停菜单
根据 `tools/trial_auto/ui_trial.py` 实测，游戏大厅部分依赖鼠标 `hover` 展开的菜单在后台消息下可能失效。设计上采取**务实策略**：
- **不强求从登录/大厅全自动导航**：工具同时支持在 **竞技场主页** 或 **排位赛主页** 直接启动接管；
- 若 Phase 0 实测确认 Air 大厅的“每周竞技”入口无需 hover 即可后台点进，再作为可选入口 Pipeline 接入；否则入口由用户手动点一次，随后把窗口丢到后台即全程托管。

---

## 5. 双模式状态机与延迟预算（竞技场 vs 排位赛）

竞技场与排位赛的时间压力完全不同，**必须采用不同的决策节奏**：

### 5.1 竞技场模式（异步选靶破阵 —— 优先落地）
竞技场打守阵没有紧迫读秒，适合完整释放 `solve_pvp` + `dsh` 的推理能力：

```mermaid
flowchart LR
    S0["竞技场主页<br/>(OCR 读剩余次数/排名)"] --> S1["扫描当前候选对手<br/>(后台依次点看守阵)"]
    S1 --> S2["LiveWatcher 提取精确守阵<br/>(16_24_A / 16_24_F)"]
    S2 --> S3["并行调用 solve_pvp 求解<br/>(15~45s, 输出 Top-K + 风险标记)"]
    S3 --> S4["dsh 拍板选对手与阵型<br/>(收益/胜率/风险权衡; 全难打则点换一批)"]
    S4 --> S5["进入布阵 → WM_CHAR 导入代码<br/>(semi_auto 在此停顿等确认)"]
    S5 --> S6["后台开战 → 轮询等待结算<br/>(识别胜负/跳过动画/关弹窗)"]
    S6 --> S7["战报采集与 replay 审计<br/>(翻车局自动归档差异报告)"]
    S7 --> S0
```

- **单局总耗时预算**：看守阵 5~10s + 求解 20~45s + 导码布阵 3s + 战斗结算 15~40s ≈ **1~1.5 分钟/局**；完全在后台跑，对用户零打扰。

### 5.2 排位赛模式（限时高节奏 —— 严禁读秒期调 LLM）
排位赛存在**匹配成功后的限时布阵倒计时**，且 `aoqi_client/memlive.py` 中 `16_6_11`（匹配成功对手推送）目前为 **0 条实机样本（待验证）**。因此排位赛必须分两步走，且采用**“局外智能、局内快算”**架构：

1. **前置实证（Phase 3 门槛）**：
   - 先用 `memlive` / `pktmon` 采 3~5 场真实排位匹配，确认 `16_6_11`（或实际匹配下行命令）的精确对手阵型结构及排位防御之力 `bi` 字段，以及匹配到开战的准确倒计时秒数。
2. **局内毫秒~数秒级决策（不经过 LLM）**：
   - **L1 离线预计算克制缓存（< 50ms）**：针对当前赛季传说榜/高频守阵池（如 `capture/arena-merged.json` Top 100），离线用 `solve_pvp` 预先算好「守阵指纹/核心体系 → 最佳攻阵 Top-3」映射表；
   - **L2 极速在线微调（3~8s）**：若未命中缓存，只对预置模板库（Top 20 攻阵模板）跑极速多进程仿真（8~12 种子，复用敌方装配缓存），不跑长时 pymoo 进化；
   - **L3 兜底保底阵**：若剩余倒计时不足阈值（如 `< 8s`），直接切预设稳健万金油阵，确保绝不超时判负。
3. **`dsh` 在排位赛的职责（只在局间介入）**：
   - 开打前：决定冲分目标（打几场、目标段位、连败几场停）；
   - 每局结束后：读取胜负与 `replay` 复盘结果；如果发现本分段某套新守阵反复翻车，在**局间**触发离线的 `solve_pvp` 高预算定向求解并写入 L1 克制缓存，实现“越打越稳”。

---

## 6. Agent（`dsh`）接入协议：MCP Server + CLI 双模式

网关服务同时提供：
- **MCP Server（stdio）**：直接挂入 `dsh` / Antigravity 工具链，适合长会话自治托管；
- **同等 CLI 子命令**（`python -m aoqi_maa.cli <cmd> --json`）：方便 `dsh` 通过 shell 直接调用与脚本化调试。

### 6.1 暴露给 Agent 的 7 个高内聚原语

| 工具名 | 职责 | 关键入参 | 关键返回字段 |
|---|---|---|---|
| `aoqi_session_status` | 体检与全局状态 | `{}` | `window_found`, `minimized`, `occluded`, `screencap_backend`, `live_watcher_running`, `roster_synced_at`, `mode` (`observe`/`semi_auto`/`full_auto`), `guard_state` (今日场次/连败数/是否熔断) |
| `aoqi_get_screen_state` | 感知当前界面 | `save_screenshot: bool = false` | `page` (枚举：`arena_home` / `arena_lineup` / `paiwei_home` / `paiwei_prep` / `in_battle` / `result` / `popup_unknown` / `lobby`), `ocr_fields` (排名/积分/剩余次数/倒计时), `screenshot_path` (仅异常或显式请求时生成) |
| `aoqi_scan_opponents` | 扫当前可打目标 | `mode: "arena" \| "paiwei"`, `max_targets: int = 4` | `targets[]`: `{slot_idx, name, uid, power, snapshot_key, defense_buff, summary_pets[], unmodeled_warnings[]}`（视觉与 `LiveWatcher` 内存帧自动对齐） |
| `aoqi_solve_counter` | 调用求解器算破阵 | `snapshot_key`, `mode`, `budget: "instant" \| "fast" \| "standard"`, `top_k: int = 3` | `candidates[]`: `{rank, formation_code, win_rate, wilson_ci_95, first_rate, stability, solver_meta}`, `risk_flags[]` (含敌方/我方未建模或 `待验证` 高危告警), `disclaimer` |
| `aoqi_apply_and_fight` | 布阵并开战 | `slot_idx`, `formation_code`, `wait_result: bool = true` | `import_verified: bool`, `started: bool`, `awaiting_human_confirm: bool` (`semi_auto` 时为 true), `outcome` (`win`/`lose`/`timeout`/`aborted`), `battle_capture_id`, `elapsed_sec` |
| `aoqi_recover_or_navigate` | 确定性界面跳转/清弹窗 | `action: "refresh_opponents" \| "close_popup" \| "return_mode_home" \| "skip_battle"` | `ok: bool`, `before_page`, `after_page`, `blocked_by_guard: bool` (若弹窗疑似付费/消费则拒绝点击并上报) |
| `aoqi_audit_last_battle` | 战后模拟对账与归档 | `battle_capture_id`, `expected_win_rate: float` | `actual_outcome`, `replay_consistency`, `is_upset: bool` (高预测胜率却实战输), `diff_report_path`, `top_discrepancies[]` |

> **设计原则**：默认**不把裸坐标点击暴露给 Agent**（避免 LLM 乱点误触消费按钮）。仅当遇到未知弹窗时，返回 `screenshot_path` 供 Agent 查看并决定走 `close_popup` 或暂停通知人类。

### 6.2 `dsh` 单局典型执行循环示例（竞技场）
1. `aoqi_session_status()` → 确认 Air 窗口未最小化、内存监听正常、未触发熔断；
2. `aoqi_get_screen_state()` → 确认处于 `arena_home` 且剩余挑战次数 `> 0`；
3. `aoqi_scan_opponents(mode="arena")` → 拿到 4 个对手精确守阵；
4. 对每个对手并发/串行调用 `aoqi_solve_counter(..., budget="fast")`；
5. `dsh` 综合判断：
   - 剔除含高危未建模机制且置信区间下界 `< 0.70` 的对手；
   - 若 4 个对手均胜率偏低，调用 `aoqi_recover_or_navigate("refresh_opponents")`（仅免费刷新）；
   - 否则选中最优对手与稳健 Top-1 阵型代码；
6. 调用 `aoqi_apply_and_fight(slot_idx, formation_code)` → 后台 `WM_CHAR` 导码、校验、开战并等结算；
7. 调用 `aoqi_audit_last_battle(...)` → 若预测 `> 0.85` 却翻车，将战报与差异摘要写入 `output/maa_agent/upsets/` 并在任务报告中重点提示。

---

## 7. 硬编码安全护栏（Safety Guardrails）

安全护栏位于 `aoqi_maa/guard.py`，处于 MCP 工具入口与 `Maa Tasker` 之间，**任何 Agent 指令无法覆盖**：

1. **三档运行权限（默认 `semi_auto`）**：
   - `observe`：只允许截屏、读状态、扫守阵、算阵型，禁用一切写入/点击类操作（除纯查看守阵）；
   - `semi_auto`（首批默认）：自动扫守阵、算阵型、**后台自动粘贴并校验导入阵型代码**，但在点击「开始战斗」前暂停，输出推荐理由并等待用户一键确认；
   - `full_auto`：用户显式开启 `--mode full_auto` 且设定场次上限后，允许全自动打完指定场次。
2. **消费与高危弹窗一票否决**：
   - Maa Pipeline 维护高危关键词 OCR 黑名单（`钻石`、`购买`、`消耗`、`花费`、`确定购买`、`充值`、`解锁`）；
   - 任意操作前/弹窗检测命中上述词条，立即**拒绝点击确认**，置状态为 `PAUSED_NEEDS_HUMAN` 并保留现场截图通知用户。
3. **熔断与配额**：
   - `max_battles_per_run`（默认 5，单次可配上限 ≤ 20）；
   - `max_consecutive_losses`（默认 2，连败 2 场自动停机防掉分）；
   - `max_consecutive_ui_errors`（默认 3，连续识别/导码异常自动停机）；
   - **急停机制**：监听 `output/maa_agent/STOP` 哨兵文件或全局 `ESC` 键（可开关，避免干扰用户前台按 ESC——**后台模式下建议默认用哨兵文件 / CLI stop 命令，不劫持全局 ESC 键！**）。

> **细节纠正**：用户前台办公/写代码时会频繁按 `ESC`（如 Vim/IDE/关弹窗），因此**纯后台托管模式下绝不绑定全局 `ESC` 急停**，改用托盘/终端指令、MCP `stop` 或 `Ctrl+Alt+Shift+S` 组合热键 / 哨兵文件急停。

---

## 8. 仓库目录规划与环境配置（C 盘零污染）

### 8.1 新增代码目录（独立包，不侵入引擎核心）
```text
d:\aoqi-wiki\
├── aoqi_maa/                       # 新增独立包（不让 aoqi_sim 反向依赖 tools/）
│   ├── __init__.py
│   ├── air_driver.py               # Air奥奇纯后台底库：句柄发现/漂移自愈、WGC/PrintWindow 截屏、PostMessage 点击、15ms WM_CHAR 输码
│   ├── controller.py               # MaaFramework CustomController 实现
│   ├── actions.py                  # CustomRecognition & CustomAction（挂接 LiveWatcher / solve_pvp / 导码校验）
│   ├── guard.py                    # 硬编码安全护栏（权限档位 / 消费黑名单 / 熔断器）
│   ├── solver_bridge.py            # 封装 aoqi_sim.solver + 排位 L1 预计算克制缓存 + coverage 风险摘要
│   ├── audit.py                    # 战后战报捕获与 replay 自动复盘归档
│   ├── mcp_server.py               # 面向 dsh / Antigravity 的 MCP Server (stdio)
│   ├── cli.py                      # 等价 JSON CLI（方便脚本与单步验证）
│   └── resources/                  # MaaFramework 资源包
│       ├── pipeline/               # arena.json / paiwei.json / common_popups.json
│       ├── image/                  # 960×560 舞台基准按钮与状态模板切片
│       └── model/                  # 符号链接或配置指向 D:\aoqi-envs\maa-agent\ocr_models\（不入 git）
├── tests/maa/                      # 全链路单元测试（用假帧 + 假控制器跑，不碰真实窗口）
└── output/maa_agent/               # 运行日志、异常截图、翻车复盘报告、L1 克制缓存（已在 .gitignore）
```

### 8.2 虚拟环境与依赖（严格落盘 D 盘）
- 独立虚拟环境：`D:\aoqi-envs\maa-agent\`（与现有 `.venv-solver` 隔离或合并，视 PyTorch/ONNX 依赖兼容决定）；
- 环境变量强制重定向：
  - `PIP_CACHE_DIR=D:\aoqi-envs\.cache\pip`
  - `TEMP=D:\aoqi-envs\.cache\tmp`、`TMP=D:\aoqi-envs\.cache\tmp`
- 核心新增依赖：`maafw`（MaaFramework Python SDK）、`mcp`（官方 Python MCP SDK）、`Pillow` / `numpy`（图像裁剪与模板处理）；OCR 模型统一放 `D:\aoqi-envs\maa-agent\ocr_models\`。

---

## 9. 分阶段实施路线与验收门禁

### Phase 0 · Air奥奇纯后台体检 PoC（0.5 ~ 1 天）
**目标**：用最小脚本（~150 行）在真机上彻底验证所有底层假设，零猜测再开工。
- **验收门禁**：
  1. 在 `D:\aoqi-envs\maa-agent\` 成功安装 `maafw` 并加载 `AirCustomController`；
  2. Air奥奇窗口被浏览器/VS Code **完全遮挡**（未最小化）时，连续 20 次截屏 **0 黑屏**，且准确裁出 `960×560` 画面（对比 WGC vs `PrintWindow`，锁定最优后端）；
  3. 窗口完全遮挡下，后台点击竞技场内按钮（查看守阵、关弹窗、开导入框）成功，且期间 `GetForegroundWindow()` 变化数为 0、鼠标物理坐标不动；
  4. 窗口完全遮挡下，用纯后台退格清空 + 15ms `WM_CHAR` 连续导入 2 套不同 `AQ...LEGEND` 阵型代码并校验生效，且系统剪贴板内容字节不变；
  5. 确认 MaaFramework OCR/模板匹配能基于该 `960×560` 帧正确识别出基础按钮与数字。

### Phase 1 · 竞技场半自动 MVP（2 ~ 3 天）
**目标**：不接 Agent，先用 CLI 跑通「竞技场主页 → 扫守阵 → `LiveWatcher` 取精确配置 → `solve_pvp` 算阵 → 后台导入布阵 → 人工确认开战 → 结算收尾」完整闭环。
- **验收门禁**：
  1. 录制并校验 `pipeline/arena.json`（含结算页、胜负页、免费刷新、普通公告弹窗）；
  2. 消费黑名单护栏单测全绿（变异测试验证命中“钻石/购买”必阻断）；
  3. 实机连续跑通 **3 场竞技场 `semi_auto` 对局**，全程后台运行无抢焦点、无剪贴板污染、无漏导码。

### Phase 2 · 封装 MCP 接入 `dsh` + 战后复盘闭环（2 ~ 3 天）
**目标**：上线 `aoqi_maa/mcp_server.py`，由 `dsh` 自主在后台托管竞技场，并跑通翻车自动复盘。
- **验收门禁**：
  1. `dsh` 通过 MCP 完成一轮完整竞技场托管（含选靶、避险、打完指定场次、遇异常安全暂停）；
  2. 打完后 `aoqi_audit_last_battle` 能自动定位最新战报并产出结构化摘要，预测与实战不一致的局自动归档至 `output/maa_agent/upsets/`；
  3. 切 `full_auto` 连续跑通 5 场竞技场（开启熔断与场次上限），前台正常使用电脑全程零干扰。

### Phase 3 · 排位赛扩展与快算缓存（3 ~ 5 天）
**目标**：补齐排位赛实时协议缺口与限时快算层，扩展 `dsh` 托管排位赛。
- **验收门禁**：
  1. 实机采集 3~5 场排位匹配下行帧，补全 `16_6_11`（或实际匹配命令）解析器与单元测试；
  2. 上线 L1 离线预计算克制缓存 + L2 极速模板评估（端到端选阵 + 后台导码控制在排位倒计时安全余量内，如 `≤ 12s`）；
  3. 实机验证排位赛 `semi_auto` → `full_auto` 连续 3 场无超时、无连败失控，且局间 `dsh` 能根据翻车战报刷新缓存。

---

## 10. 开工前待确认的 4 个实机/需求问题

在启动 Phase 0 之前，确认以下细节可少走弯路：

1. **默认启动位置偏好**：竞技场/排位赛是否接受「你先在 Air奥奇点进竞技场或排位赛主界面，再把窗口丢到后台启动 Agent」（最稳，彻底避开大厅 hover 菜单）？
2. **竞技场模式优先级**：经典竞技场、传奇竞技场、排位赛三者，Phase 1 先瞄准哪一个（建议先做**经典或传奇竞技场**中的一个战区跑通闭环）？
3. **排位赛现有节奏**：你目前主要打排位赛的哪个段位/玩法（例如普通匹配还是巅峰/BP 禁选）？匹配成功后的布阵倒计时大概多少秒？
4. **首轮安全策略**：Phase 1/2 是否认同默认启用 **`semi_auto`（后台自动布阵，开战前等你一键确认）**，跑稳几局后再手动切 `full_auto`？
