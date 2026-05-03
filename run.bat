@echo off
chcp 65001 > nul
title 인터뷰 도우미
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"

echo ====================================
echo  인터뷰 도우미 + Cloudflare Tunnel
echo ====================================
echo.

:: Cloudflare Tunnel 백그라운드 실행 (URL을 파일에 저장)
echo [1/2] Cloudflare Tunnel 시작 중...
start /b cloudflared.exe tunnel --url http://localhost:5000 --logfile tunnel.log 2>nul

:: URL이 생성될 때까지 대기 후 출력
timeout /t 5 /nobreak > nul
echo.
echo [Cloudflare URL] 아래 파일에서 확인:
echo   %~dp0tunnel.log
echo.
echo [2/2] 서버 시작 (자동 재시작 활성화)
echo.

:: 서버 자동 재시작 루프
:loop
echo [%time%] 서버 실행 중...
python main.py
echo.
echo [%time%] 서버가 종료됨. 3초 후 재시작...
timeout /t 3 /nobreak > nul
goto loop
