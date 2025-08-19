@echo off
chcp 65001 > nul
echo ========================================
echo JjalJjal2 주식 트레이딩 시스템 설치 스크립트
echo ========================================
echo.

:: 관리자 권한 확인
net session >nul 2>&1
if %errorLevel% == 0 (
    echo [INFO] 관리자 권한으로 실행 중...
) else (
    echo [WARNING] 일반 사용자 권한으로 실행 중. 일부 기능이 제한될 수 있습니다.
)
echo.

:: Python 설치 확인
echo [1/8] Python 설치 확인 중...
python --version >nul 2>&1
if %errorLevel% == 0 (
    echo [OK] Python이 설치되어 있습니다.
    python --version
) else (
    echo [ERROR] Python이 설치되어 있지 않습니다.
    echo.
    echo Python 3.9 이상을 설치해주세요:
    echo 1. Microsoft Store에서 "Python 3.11" 검색 후 설치 (권장)
    echo 2. 또는 https://www.python.org/downloads/windows/ 에서 다운로드
    echo.
    pause
    exit /b 1
)
echo.

:: pip 업그레이드
echo [2/8] pip 업그레이드 중...
python -m pip install --upgrade pip
if %errorLevel% == 0 (
    echo [OK] pip 업그레이드 완료
) else (
    echo [WARNING] pip 업그레이드 실패. 계속 진행합니다.
)
echo.

:: 가상환경 생성
echo [3/8] 가상환경 생성 중...
if exist "venv" (
    echo [INFO] 기존 가상환경이 발견되었습니다.
    set /p recreate="기존 가상환경을 삭제하고 새로 만들까요? (y/N): "
    if /i "!recreate!"=="y" (
        echo [INFO] 기존 가상환경 삭제 중...
        rmdir /s /q venv
        python -m venv venv
        echo [OK] 새 가상환경 생성 완료
    ) else (
        echo [INFO] 기존 가상환경 사용
    )
) else (
    python -m venv venv
    if %errorLevel% == 0 (
        echo [OK] 가상환경 생성 완료
    ) else (
        echo [ERROR] 가상환경 생성 실패
        pause
        exit /b 1
    )
)
echo.

:: 가상환경 활성화
echo [4/8] 가상환경 활성화 중...
call venv\Scripts\activate.bat
if %errorLevel% == 0 (
    echo [OK] 가상환경 활성화 완료
) else (
    echo [ERROR] 가상환경 활성화 실패
    pause
    exit /b 1
)
echo.

:: 필수 패키지 설치
echo [5/8] 필수 패키지 설치 중...
if exist "requirements.txt" (
    pip install -r requirements.txt
    if %errorLevel% == 0 (
        echo [OK] 패키지 설치 완료
    ) else (
        echo [ERROR] 패키지 설치 실패
        echo.
        echo 문제 해결 방법:
        echo 1. 인터넷 연결 확인
        echo 2. 방화벽/백신 프로그램 확인
        echo 3. Visual C++ Build Tools 설치 필요할 수 있음
        echo    https://visualstudio.microsoft.com/visual-cpp-build-tools/
        echo.
        pause
        exit /b 1
    )
) else (
    echo [ERROR] requirements.txt 파일이 없습니다.
    pause
    exit /b 1
)
echo.

:: 필수 디렉토리 생성
echo [6/8] 필수 디렉토리 생성 중...
if not exist "data" mkdir data
if not exist "log" mkdir log
if not exist "db" mkdir db
echo [OK] 디렉토리 생성 완료
echo.

:: 설정 파일 확인
echo [7/8] 설정 파일 확인 중...
if exist "config.ini" (
    echo [OK] config.ini 파일이 존재합니다.
) else (
    echo [INFO] config.ini 파일이 없습니다. 템플릿을 생성합니다.
    (
    echo [telegram]
    echo T_BOT_TOKEN = YOUR_TELEGRAM_BOT_TOKEN
    echo T_CHAT_ID = YOUR_TELEGRAM_CHAT_ID
    echo.
    echo [ls_security]
    echo APP_KEY = YOUR_LS_SECURITY_APP_KEY
    echo APP_SECRET = YOUR_LS_SECURITY_APP_SECRET
    ) > config.ini
    echo [OK] config.ini 템플릿 생성 완료
    echo [WARNING] config.ini 파일에 실제 값을 입력해야 합니다.
)
echo.

:: 설치 완료
echo [8/8] 설치 검증 중...
python -c "import pandas, numpy, yfinance, pykrx, matplotlib, requests; print('[OK] 주요 패키지 import 성공')" 2>nul
if %errorLevel% == 0 (
    echo [OK] 설치 검증 완료
) else (
    echo [WARNING] 일부 패키지 import 실패. 수동 확인이 필요합니다.
)
echo.

echo ========================================
echo 설치 완료!
echo ========================================
echo.
echo 다음 단계:
echo 1. config.ini 파일에 실제 API 키와 토큰을 입력하세요
echo 2. 프로그램 실행: python main.py
echo.
echo 가상환경 활성화 방법:
echo   venv\Scripts\activate
echo.
echo 가상환경 비활성화 방법:
echo   deactivate
echo.

if exist "config.ini" (
    set /p edit_config="config.ini 파일을 지금 편집하시겠습니까? (y/N): "
    if /i "!edit_config!"=="y" (
        notepad config.ini
    )
)

echo 설치 스크립트를 종료합니다.
pause
