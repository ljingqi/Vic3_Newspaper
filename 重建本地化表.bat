@echo off
chcp 936 >nul
title V3Journal 重建本地化表
cd /d "%~dp0"
python journal_save.py build-loc
echo.
echo 游戏升级或勾选/取消 Mod 后需要重跑一次。
echo 按任意键关闭窗口。
pause >nul
