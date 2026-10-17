@echo off
chcp 65001 >nul
setlocal

rem ================================================================
rem  排行榜守阵抓取 - 5 人试点（免管理员版：只读游戏进程内存）
rem  用法：双击本文件即可（不需要管理员）。日志在 capture\mem-pilot-log.txt
rem ================================================================

cd /d "%~dp0..\.."
if not exist capture mkdir capture
set LOG=%CD%\capture\mem-pilot-log.txt

echo ============================================================
echo  排行榜守阵抓取 - 5 人试点（免管理员版）
echo  工作目录：%CD%
echo  日志文件：%LOG%
echo  数据目录：%CD%\capture
echo ============================================================
echo 要求：游戏已登录、停在大厅（主页），窗口不要最小化。
echo 说明：只读扫描游戏进程内存，不注入、不修改游戏、不需要管理员。
echo.

(
  echo ==== 环境 ====
  where python
  python --version
  echo.
  echo ==== 5 人试点（后台点击 + 内存采集，约 2 分钟）====
  python tools\arena_rank\mem_sweep.py --mode arena --field classic --zone 1 --top 5 --out capture\
  echo ==== 退出码 %ERRORLEVEL% ====
) > "%LOG%" 2>&1

echo ------- 运行日志（同时保存在 %LOG%）-------
type "%LOG%"
echo ------------------------------------------------
echo.
echo 数据目录：%CD%\capture
dir /b "capture\mem-*.json" 2>nul
if errorlevel 1 echo （没有生成数据文件，请把上面的日志发给开发者）
echo.
echo 按任意键关闭窗口……
pause >nul
