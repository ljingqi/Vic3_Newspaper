@echo off
chcp 936 >nul
title V3Journal 审案小游戏与本地剧本服务
cd /d "%~dp0"
echo 正在启动审案小游戏本地服务（玩小游戏时请保持本窗口开启）...
echo.
python movie_server.py --open %*
echo.
echo 服务已退出，按任意键关闭窗口。
pause >nul
