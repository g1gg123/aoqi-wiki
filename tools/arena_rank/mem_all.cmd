@echo off
chcp 65001 >nul
setlocal

rem ================================================================
rem  排行榜守阵抓取 - 免管理员全量（深扫模式，实验性但捕获率高）
rem  用法：双击本文件即可。约 1.5 小时，日志在 capture\mem-all-log.txt
rem  说明：不需要管理员，不注入、不修改游戏；每个任务约 10 分钟
rem ================================================================

cd /d "%~dp0..\.."
if not exist capture mkdir capture
if not exist capture\deep mkdir capture\deep
set LOG=%CD%\capture\mem-all-log.txt

echo ============================================================
echo  排行榜守阵抓取 - 免管理员全量（深扫模式）
echo  工作目录：%CD%
echo  日志文件：%LOG%
echo  结果目录：%CD%\capture\deep
echo ============================================================
echo 要求：游戏已登录、停在大厅（主页），窗口不要最小化。
echo 正在后台点击，约 1.5 小时，期间可以继续用电脑。
echo.

(
  echo ==== 竞技场-经典-战区1 ====
  python -u tools\arena_rank\mem_sweep.py --mode arena --field classic --zone 1 --top 50 --out capture\deep --deep
  echo ==== 竞技场-经典-战区2 ====
  python -u tools\arena_rank\mem_sweep.py --mode arena --field classic --zone 2 --top 50 --out capture\deep --deep
  echo ==== 竞技场-经典-战区3 ====
  python -u tools\arena_rank\mem_sweep.py --mode arena --field classic --zone 3 --top 50 --out capture\deep --deep
  echo ==== 竞技场-传奇-战区1 ====
  python -u tools\arena_rank\mem_sweep.py --mode arena --field legend --zone 1 --top 50 --out capture\deep --deep
  echo ==== 竞技场-传奇-战区2 ====
  python -u tools\arena_rank\mem_sweep.py --mode arena --field legend --zone 2 --top 50 --out capture\deep --deep
  echo ==== 竞技场-传奇-战区3 ====
  python -u tools\arena_rank\mem_sweep.py --mode arena --field legend --zone 3 --top 50 --out capture\deep --deep
  echo ==== 排位赛前100 ====
  python -u tools\arena_rank\mem_sweep.py --mode paiwei --top 100 --out capture\deep --deep
  echo ==== 合并统计 ====
  python tools\arena_rank\mem_merge.py --dir capture --out capture\mem-merged.json
  echo ==== 退出码 %ERRORLEVEL% ====
) > "%LOG%" 2>&1

echo ------- 运行日志（同时保存在 %LOG%）-------
type "%LOG%"
echo ------------------------------------------------
echo.
echo 结果目录：%CD%\capture\deep
dir /b "capture\mem-merged.json" 2>nul
echo.
echo 按任意键关闭窗口……
pause >nul
