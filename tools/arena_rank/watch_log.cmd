@echo off
chcp 65001 >nul
setlocal

rem ================================================================
rem  实时查看抓包脚本日志（自动按 UTF-8 解码，避免 PowerShell 5.1 乱码）
rem  用法：双击本文件看默认的 capture\sweep-all-log.txt；
rem        或命令行传日志路径：tools\arena_rank\watch_log.cmd capture\pilot-log.txt
rem  Ctrl+C 退出
rem ================================================================

cd /d "%~dp0..\.."
if not exist capture mkdir capture
set LOG=capture\sweep-all-log.txt
if not "%~1"=="" set LOG=%~1
for %%I in ("%LOG%") do set FULL=%%~fI

echo ============================================================
echo  实时日志：%FULL%
echo  Ctrl+C 退出
echo  说明：日志是 UTF-8；Windows PowerShell 5.1 的 Get-Content 默认按 ANSI 读会乱码，
echo        本窗口显式指定 -Encoding UTF8。
echo ============================================================
powershell -NoProfile -Command "Get-Content -LiteralPath '%FULL%' -Tail 30 -Wait -Encoding UTF8"
pause
