@echo off
chcp 65001 >nul
setlocal

rem ================================================================
rem  排行榜守阵抓取 - 5 人试点（自动请求管理员权限）
rem  用法：双击本文件 -> UAC 弹窗点「是」-> 自动在管理员窗口里运行
rem  日志：<工作树>\capture\pilot-log.txt    数据：<工作树>\capture\
rem ================================================================

rem 先检查是否已经是管理员；不是就通过 UAC 重新以管理员身份启动自己
net session >nul 2>&1
if errorlevel 1 (
    echo 需要管理员权限（抓包用 pktmon）。正在请求提权，请在弹窗里点「是」……
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs" >nul 2>&1
    if errorlevel 1 (
        echo.
        echo 提权失败或被取消。请改为：右键本文件 -^> 以管理员身份运行。
        pause
    )
    exit /b
)

cd /d "%~dp0..\.."
if not exist capture mkdir capture
set LOG=%CD%\capture\pilot-log.txt

echo ============================================================
echo  排行榜守阵抓取 - 5 人试点（管理员）
echo  工作目录：%CD%
echo  日志文件：%LOG%
echo  数据目录：%CD%\capture
echo ============================================================
echo 请确认游戏已登录、停在大厅（主页），窗口不要最小化。
echo (Tip: restart the game launcher first for a fresh session - cached rank lists may skip 16_24_O.)
echo (Progress: double-click tools\arena_rank\watch_log.cmd (or open capture\pilot-log.txt); Ctrl+C to quit.)
echo.

rem 日志实时写入（python 默认块缓冲，重定向到文件时看不到进度）；显式 UTF-8，避免中文乱码
set PYTHONUNBUFFERED=1
set PYTHONIOENCODING=utf-8

(
  echo ==== 环境 ====
  where python
  python --version
  echo.
  echo ==== 抓包权限检查 ====
  python tools\arena_rank\rank_capture.py check
  echo.
  echo ==== 5 人试点（约 1 分钟）====
  python tools\arena_rank\rank_capture.py auto --mode arena --field classic --zone 1 --top 5 --out capture\ --parse --raw-dir capture\raw-messages --no-prompt --start-delay 8 %*
  echo ==== 退出码 %ERRORLEVEL% ====
) > "%LOG%" 2>&1

echo ------- 运行日志（同时保存在 %LOG%）-------
type "%LOG%"
echo ------------------------------------------------
echo.
echo 数据目录：%CD%\capture
dir /b "capture\*rank-data.json" 2>nul
if errorlevel 1 echo （没有生成数据文件，请把上面的日志发给开发者）
echo.
echo 按任意键关闭窗口……
pause >nul
