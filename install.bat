@echo off
chcp 65001 > nul
echo ====================================
echo  인터뷰 도우미 - 패키지 설치
echo ====================================

:: PyAudio는 Windows에서 pip 직접 설치가 까다로워 wheel 사용
pip install pipwin 2>nul
pipwin install pyaudio 2>nul || pip install pyaudio

pip install flask flask-socketio speechrecognition anthropic python-dotenv

echo.
echo 설치 완료! start.bat 을 실행하세요.
pause
