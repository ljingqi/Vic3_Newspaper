@echo off
chcp 936 >nul
title V3Journal 剧本工坊与阅读页服务
cd /d "%~dp0"
python movie_server.py --open
echo.
echo 服务已退出，按任意键关闭窗口。
pause >nul
