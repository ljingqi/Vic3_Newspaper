@echo off
chcp 936 >nul
title V3Journal 封档总评
cd /d "%~dp0"
python journal.py epilogue
echo.
echo 按任意键退出...
pause >nul
