@echo off
chcp 65001 > nul
echo ========================================
echo JjalJjal2 주식 트레이딩 시스템 실행
echo ========================================
echo.

:: 가상환경 존재 확인
if not exist ".venv\Scripts\activate.bat" (
    echo [ERROR] 가상환경이 설정되지 않았습니다.
    echo 다음 명령으로 설치를 완료해주세요:
    echo   python -m venv .venv
    echo   .venv\Scripts\activate
    echo   pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

:: 가상환경 활성화
echo [INFO] 가상환경 활성화 중...
call .venv\Scripts\activate.bat

:: Python 및 패키지 확인
python -c "import sys; print(f'Python {sys.version}')"
echo.

:: config.ini 파일 확인
if not exist "config.ini" (
    echo [WARNING] config.ini 파일이 없습니다.
    echo API 키와 토큰 설정이 필요합니다.
    echo.
    copy config.example.ini config.ini > nul
    echo [OK] config.example.ini를 config.ini로 복사했습니다.
    echo 실제 API 키와 토큰을 입력한 후 다시 실행해주세요.
    notepad config.ini
    pause
    exit /b 1
)

:: 필수 디렉토리 확인 및 생성
if not exist "data" mkdir data
if not exist "log" mkdir log
if not exist "db" mkdir db

echo [INFO] 프로그램을 시작합니다...
echo ========================================
echo.

:: 메인 프로그램 실행
python main.py

echo.
echo ========================================
echo [INFO] 프로그램이 종료되었습니다.
echo.

:: 로그 파일 확인
if exist "log\" (
    echo 로그 파일을 확인하시겠습니까?
    set /p view_log="최신 로그 파일을 열까요? (y/N): "
    if /i "!view_log!"=="y" (
        for /f %%i in ('dir /b /o-d log\*.log 2^>nul') do (
            notepad "log\%%i"
            goto :end_log_check
        )
        echo 로그 파일이 없습니다.
        :end_log_check
    )
)

pause
