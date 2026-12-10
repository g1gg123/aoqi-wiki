# aoqi_maa · Air奥奇纯后台竞技场 Agent 网关

## 这是什么

把 Air奥奇传说竞技场做成纯后台闭环：`ArenaFlow`（视觉感知+状态机）→
`LiveSession`（只读内存抓守阵 `16_24_F`）→ `solve_counter`（复用既有求解器算破阵）→
`apply_and_fight`（半自动布阵/开战）→ `audit_last_battle`（战后审计/翻车归档）。
对外同时提供 stdio MCP Server（给 dsh）和等价 JSON CLI，两边共用 `AoqiMaaService`。

## 环境（D 盘，C 盘零新增）

- Maa/MCP 环境：`D:\aoqi-envs\maa-agent\Scripts\python.exe`（maafw v6.0.0、mcp 2.3.0、pillow、numpy、pytest）
- 求解环境：`D:\aoqi-wiki\.venv-solver\Scripts\python.exe`（ortools+pymoo+ribs）；
  CLI 在 maa-agent 解释器下求解时会自动转子进程兜底到求解环境。
- 环境变量（按需）：`PIP_CACHE_DIR=D:\aoqi-envs\.cache\pip`、`TEMP/TMP=D:\aoqi-envs\.cache\tmp`

## 快速开始（CLI）

在仓库根 `D:\aoqi-wiki` 执行（窗口保持后台、不要最小化）：

```powershell
D:\aoqi-envs\maa-agent\Scripts\python.exe -m aoqi_maa.cli status --json
D:\aoqi-envs\maa-agent\Scripts\python.exe -m aoqi_maa.cli screen-state --save-screenshot --json
D:\aoqi-envs\maa-agent\Scripts\python.exe -m aoqi_maa.cli scan-opponents --slots 2 --json
D:\aoqi-envs\maa-agent\Scripts\python.exe -m aoqi_maa.cli solve-counter --snapshot-key <KEY> --budget instant --top-k 3 --json
D:\aoqi-envs\maa-agent\Scripts\python.exe -m aoqi_maa.cli precompute --task paiwei --max-opponents 2 --budget instant --json
```

`scan-opponents` 只点「查看」和守阵弹窗关闭 `x`（坐标见 `arena_flow.ARENA_LAYOUT`），
原始快照落盘 `output/maa_agent/snapshots/<KEY>.json`，独立进程的 `solve-counter` 直接读盘求解。

## 注册进 dsh（stdio MCP，2026-12-10 实机接入）

本机 `dsh`（profile=web）不支持工作区 `.mcp.json` 热加载，官方原生方式是往
`C:\Users\86198\.dsh\profiles\web\cordis.patch.yml` 追加独立条目
（`@deepseek-ai/dsh-mcp-client` 的 `insert` 行，与现有 `windows-mcp-bridge` 同款）：
修改前已备份为 `cordis.patch.yml.bak-aoqi-maa-20261210`，只追加 `aoqi-maa-bridge` 一条，
`llm-pi-ai` 等模型/provider 配置一字未动；`dsh --profile web --dump-config` 已校验
（能看到 `aoqi-maa-bridge / serverName: aoqi-maa`，无 patch 报错）。改完后当前会话内
即识别到 11 个工具（`mcp__aoqi-maa__*`），无需重启 `dsh web`（如未识别再重启一次即可）。

```yaml
- insert:
    - id: aoqi-maa-bridge
      name: "@deepseek-ai/dsh-mcp-client"
      config:
        serverName: aoqi-maa
        transport: stdio
        command: 'D:/aoqi-envs/maa-agent/Scripts/python.exe'
        args: ["-m", "aoqi_maa.cli", "serve-mcp", "--mode", "semi_auto", "--max-battles", "5", "--max-losses", "2"]
        cwd: 'D:/aoqi-wiki'
        failOnStartupError: false
```

等价手动启动（独立进程）：`D:\aoqi-envs\maa-agent\Scripts\python.exe -m aoqi_maa.cli serve-mcp --mode semi_auto --max-battles 5 --max-losses 2`
（`serve-mcp` 子命令后可直接传 `--mode/--max-battles/--max-losses/--no-live/--no-connect`。）

工具清单（11 个，`dsh` 侧前缀 `mcp__aoqi-maa__`）：`aoqi_session_status`、`aoqi_get_screen_state`、`aoqi_scan_opponents`、
`aoqi_solve_counter`、`aoqi_apply_and_fight`、`aoqi_recover_or_navigate`、
`aoqi_audit_last_battle`、`aoqi_emergency_stop`、`aoqi_precompute_cache`、
`aoqi_import_formation`（纯后台 6 步导码）、`aoqi_paiwei_match_and_prepare`（排位一条龙）。

常用指挥提示词（直接对 `dsh` 说）：

- 「看一下奥奇窗口和监听状态」→ `aoqi_session_status`
- 「看一下当前是哪个页面」→ `aoqi_get_screen_state`
- 「扫竞技场/排位可打目标」→ `aoqi_scan_opponents(mode="arena|paiwei", slots=[2])`
- 「给这个对手算破阵」→ `aoqi_solve_counter(snapshot_key=..., budget="instant")`；排位限时带 `deadline_sec=90`
- 「局间预热排位克制缓存」→ `aoqi_precompute_cache(task="paiwei", max_opponents=5, budget="instant")`
- 「把这个攻阵码导入阵容」→ `aoqi_import_formation(formation_code=..., entry="arena_vs|arena_home|paiwei_prep", slot_idx=2)`（纯后台 6 步导码 + 背包核对 + 验阵）
- 「打一局排位赛」→ `aoqi_paiwei_match_and_prepare(deadline_sec=90, match_wait_sec=45)`（匹配+抓 `16_6_11`+实时求解+自动导码进阵容+验阵；`semi_auto` 停准备页、`full_auto` 开打结算回主页）
- 「急停」→ `aoqi_emergency_stop(reason="manual")`（只收紧，无法经 MCP 恢复）

## 竞技场与排位赛完整导航链（6 步纯后台导码）

统一引擎 `tactics_import.import_formation_via_tactics(...)`（4 入口共用）：
主页点查看 -> VS 点战术 (269,488) -> 顶栏展开工具栏 (837,22) -> 导入按钮 (325,518)
-> WM_CHAR 输码 (478,278) -> （兜底补点导入阵型 (480,378)）-> 确定导入 (660,522)
-> 关闭战术页 (918,32) 回 VS/排位准备页 -> 视觉战前门禁验阵。全程纯后台点击，
不碰窗口、不用剪贴板；导入前可选背包核对（仓库/未拥有精灵拦截 `pets_not_in_backpack`）。

- 竞技场标准链：`aoqi_scan_opponents` -> `aoqi_solve_counter` -> `aoqi_apply_and_fight`
  （默认完整导航导码 + 战前门禁先行 + `semi_auto` 停 VS 弹窗 / `full_auto` 点挑战开战；
  结算页视觉判读胜负并点「知道了」回主页，判不出如实 `unknown`，绝不假报 `win`）。
  只导码不打：`aoqi_import_formation` 单步（CLI `import-formation`）。
- 排位赛标准链：局间 `aoqi_precompute_cache` 预热；开打调 `aoqi_paiwei_match_and_prepare`
  （CLI `paiwei-match`）：点匹配（超时 45s 点取消匹配）-> 抓 `16_6_11` -> L1/L2/L3 限时求解
  -> 6 步导码进阵容 -> 准备页门禁 -> `semi_auto` 停准备页（`awaiting_human_confirm`，
  阵容已导好、门禁已过）/ `full_auto` 点准备开战并三段结算回排位主页。

## 排位赛 L1 预计算与限时快算（Phase 3）

- 局间离线预热：`aoqi_precompute_cache(task="paiwei", max_opponents=5, budget="instant")`
  或 CLI `precompute` 子命令，复用 `aoqi_sim.arena.load("capture")` 守阵（保留 `defense_buff/bi`），
  按精确指纹 -> 结构指纹（种族集合+`bi`）双键写 `output/maa_agent/counter_cache.json`。
- 局内限时（读秒期绝不调 LLM）：`solve_paiwei_timed` 走 L1 缓存（<50ms）->
  L2 快速评估（剩余 >=8s 才跑，budget=instant）-> L3 保底阵（`output/maa_agent/fallback_lineups.json`，
  无数据如实 `no_fallback_available`/`deadline_no_fallback`，绝不编造假代码）。
- 竞技场 VS 战前门禁：`inspect_vs_preflight` 纯视觉判左阵格数+英雄技（两张真实帧校准），
  `apply_and_fight` 默认接入，残阵/无英雄技返回 `preflight_sanity_failed` 拦截开战。

## 权限档位与急停（安全红线）

- `--mode observe`：只读（截屏/扫守阵/算阵）；`semi_auto`（默认）：可布阵导码，开战前停人工确认；
  `full_auto`：人类显式启动才全自动（受 `--max-battles` 场次上限与连败熔断约束）。
- **Agent 无法自我提权**：MCP 面上没有改档、没有 `resume()`、没有解除消费暂停的工具；
  只有 `aoqi_emergency_stop` 能收紧。
- **急停**：创建哨兵文件 `output/maa_agent/STOP` 即刻停机（或调 `aoqi_emergency_stop`）；
  恢复须重启服务并人工删除哨兵。绝不绑定全局 ESC 热键。
- 命中消费黑名单（钻石/购买/消耗/花费/确定购买/充值/解锁/元宝/点券）立即
  `PAUSED_NEEDS_HUMAN` 并落盘截图，写操作全停，须人工恢复。

## 输出口径

所有胜率均为模拟参考（Wilson 95% 区间 + 相对排序），不承诺真实胜率；
每次求解结果都带 `disclaimer` 与 `risk_flags`（未建模/数据缺口告警），无合法候选时返回结构化错误。

## 目录

- `air_driver.py` 纯后台底库（PostMessage 点击/WM_CHAR 导码/双后端截屏）
- `controller.py` MaaFramework CustomController（含 `click_read_only` 只读查看通道）
- `guard.py` 三档权限/消费黑名单/熔断/急停
- `solver_bridge.py` LiveSession/摘要/CounterCache/solve_counter
- `precompute.py` 排位 L1 预热 + L3 保底阵存储（FallbackLineupStore）
- `paiwei_flow.py` 排位状态机：`PAIWEI_LAYOUT` 已固化 2026-12-10 实测坐标（开始匹配/取消匹配 (367,368)、准备 (484,420)、阵型 (236,511)、关闭叉 (879,44)、战术导码流、三段结算 (488,369)/(480,498)/(480,525)、跳过 (936,541)）；`inspect_paiwei_prep_preflight` 纯视觉战前门禁；`close_result_sequence()` 三段结算；`match_and_prepare` 默认 90 秒（120 秒倒计时留 30 秒余量）。仅禁选/挑战/锁阵仍 None（准备页无此按钮，`paiwei_coords_uncalibrated` 拒点）
- `tactics_import.py` 统一 6 步纯后台导码引擎（竞技场/排位赛 4 入口共用，步骤明细+背包拦截+验阵）
- `arena_flow.py` 页面识别/ARENA_LAYOUT/扫守阵/布阵开战（默认完整导航）/结算视觉判读/恢复导航
- `audit.py` 战后审计与翻车归档（`output/maa_agent/upsets/`）
- `service.py` 统一服务层；`mcp_server.py` stdio MCP；`cli.py` 等价 JSON CLI
- `resources/pipeline/*.json` + `resources/image/*` Maa 资源（960x560 基准模板）

## 排位赛实测固化（2026-12-10）

- `16_6_11`：顶层 `cl` 是 60 字节字符串（陷阱），对手在 `p={uid,n,sp,isd,cf,cl,fts}`；
  `solver_bridge` 已按实抓样本修复解析（8 只精灵、`power=405664`、`defense_buff=24`、旧「待核验」告警取消）。
- 排位坐标全固化在 `PAIWEI_LAYOUT`（见 `paiwei_flow.py` 目录行），模板切片见
  `resources/image/paiwei_start_match.png` / `paiwei_prep_ready.png` / `paiwei_prep_close.png`，
  管线见 `resources/pipeline/paiwei.json`（含三段结算 `paiwei_result_step1..3` 与消费黑名单节点）。
- 战前门禁 `inspect_paiwei_prep_preflight` 在 `live_paiwei_prep.png` 上判
  `left_unit_count=5, has_hero_skill=False -> preflight_sanity_failed`（与视觉一致，未编造）。

## 待校准（留待半自动实战采集）

仅排位准备页上不存在的禁选/挑战/锁阵按钮仍为 `None`：缺坐标时明确返回
`paiwei_coords_uncalibrated` 拒绝盲点；竞技场 `apply_and_fight` 坐标已固化（见 `arena_flow.py`）。
