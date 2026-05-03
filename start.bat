@echo off
chcp 65001 > nul
title 인터뷰 도우미
echo ====================================
echo  인터뷰 도우미 서버 시작
echo  브라우저: http://localhost:5000
echo ====================================
echo.
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
cd /d "%~dp0"
python main.py
pause
