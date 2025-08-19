# JjalJjal2 주식 트레이딩 시스템 설치 스크립트 (PowerShell)
# 실행 정책 설정이 필요할 수 있습니다: Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser

param(
    [switch]$Force,
    [switch]$SkipVenv
)

# UTF-8 인코딩 설정
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "JjalJjal2 주식 트레이딩 시스템 설치 스크립트" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# 함수 정의
function Write-Step {
    param([string]$Message, [string]$Color = "Yellow")
    Write-Host $Message -ForegroundColor $Color
}

function Write-Success {
    param([string]$Message)
    Write-Host "[OK] $Message" -ForegroundColor Green
}

function Write-Error {
    param([string]$Message)
    Write-Host "[ERROR] $Message" -ForegroundColor Red
}

function Write-Warning {
    param([string]$Message)
    Write-Host "[WARNING] $Message" -ForegroundColor Yellow
}

function Write-Info {
    param([string]$Message)
    Write-Host "[INFO] $Message" -ForegroundColor Cyan
}

# 1. Python 설치 확인
Write-Step "[1/8] Python 설치 확인 중..."
try {
    $pythonVersion = python --version 2>$null
    if ($LASTEXITCODE -eq 0) {
        Write-Success "Python이 설치되어 있습니다."
        Write-Host "    $pythonVersion" -ForegroundColor Gray
    } else {
        throw "Python not found"
    }
} catch {
    Write-Error "Python이 설치되어 있지 않습니다."
    Write-Host ""
    Write-Host "Python 3.9 이상을 설치해주세요:" -ForegroundColor Yellow
    Write-Host "1. Microsoft Store에서 'Python 3.11' 검색 후 설치 (권장)" -ForegroundColor White
    Write-Host "2. 또는 https://www.python.org/downloads/windows/ 에서 다운로드" -ForegroundColor White
    Write-Host ""
    Read-Host "아무 키나 눌러주세요"
    exit 1
}
Write-Host ""

# 2. pip 업그레이드
Write-Step "[2/8] pip 업그레이드 중..."
try {
    python -m pip install --upgrade pip --quiet
    Write-Success "pip 업그레이드 완료"
} catch {
    Write-Warning "pip 업그레이드 실패. 계속 진행합니다."
}
Write-Host ""

# 3. 가상환경 생성
Write-Step "[3/8] 가상환경 생성 중..."
if (Test-Path "venv") {
    Write-Info "기존 가상환경이 발견되었습니다."
    if ($Force) {
        $recreate = "y"
    } else {
        $recreate = Read-Host "기존 가상환경을 삭제하고 새로 만들까요? (y/N)"
    }
    
    if ($recreate.ToLower() -eq "y") {
        Write-Info "기존 가상환경 삭제 중..."
        Remove-Item -Recurse -Force venv
        python -m venv venv
        if ($LASTEXITCODE -eq 0) {
            Write-Success "새 가상환경 생성 완료"
        } else {
            Write-Error "가상환경 생성 실패"
            exit 1
        }
    } else {
        Write-Info "기존 가상환경 사용"
    }
} else {
    python -m venv venv
    if ($LASTEXITCODE -eq 0) {
        Write-Success "가상환경 생성 완료"
    } else {
        Write-Error "가상환경 생성 실패"
        exit 1
    }
}
Write-Host ""

# 4. 가상환경 활성화
if (-not $SkipVenv) {
    Write-Step "[4/8] 가상환경 활성화 중..."
    try {
        & ".\venv\Scripts\Activate.ps1"
        Write-Success "가상환경 활성화 완료"
    } catch {
        Write-Error "가상환경 활성화 실패"
        Write-Info "PowerShell 실행 정책을 변경해야 할 수 있습니다:"
        Write-Info "Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser"
        exit 1
    }
} else {
    Write-Step "[4/8] 가상환경 활성화 건너뛰기..."
}
Write-Host ""

# 5. 필수 패키지 설치
Write-Step "[5/8] 필수 패키지 설치 중..."
if (Test-Path "requirements.txt") {
    try {
        if ($SkipVenv) {
            pip install -r requirements.txt
        } else {
            & ".\venv\Scripts\python.exe" -m pip install -r requirements.txt
        }
        
        if ($LASTEXITCODE -eq 0) {
            Write-Success "패키지 설치 완료"
        } else {
            throw "Package installation failed"
        }
    } catch {
        Write-Error "패키지 설치 실패"
        Write-Host ""
        Write-Host "문제 해결 방법:" -ForegroundColor Yellow
        Write-Host "1. 인터넷 연결 확인" -ForegroundColor White
        Write-Host "2. 방화벽/백신 프로그램 확인" -ForegroundColor White
        Write-Host "3. Visual C++ Build Tools 설치 필요할 수 있음" -ForegroundColor White
        Write-Host "   https://visualstudio.microsoft.com/visual-cpp-build-tools/" -ForegroundColor Gray
        Write-Host ""
        Read-Host "아무 키나 눌러주세요"
        exit 1
    }
} else {
    Write-Error "requirements.txt 파일이 없습니다."
    exit 1
}
Write-Host ""

# 6. 필수 디렉토리 생성
Write-Step "[6/8] 필수 디렉토리 생성 중..."
@("data", "log", "db") | ForEach-Object {
    if (-not (Test-Path $_)) {
        New-Item -ItemType Directory -Path $_ | Out-Null
    }
}
Write-Success "디렉토리 생성 완료"
Write-Host ""

# 7. 설정 파일 확인
Write-Step "[7/8] 설정 파일 확인 중..."
if (Test-Path "config.ini") {
    Write-Success "config.ini 파일이 존재합니다."
} else {
    Write-Info "config.ini 파일이 없습니다. 템플릿을 생성합니다."
    
    $configTemplate = @"
[telegram]
T_BOT_TOKEN = YOUR_TELEGRAM_BOT_TOKEN
T_CHAT_ID = YOUR_TELEGRAM_CHAT_ID

[ls_security]
APP_KEY = YOUR_LS_SECURITY_APP_KEY
APP_SECRET = YOUR_LS_SECURITY_APP_SECRET
"@
    
    $configTemplate | Out-File -FilePath "config.ini" -Encoding UTF8
    Write-Success "config.ini 템플릿 생성 완료"
    Write-Warning "config.ini 파일에 실제 값을 입력해야 합니다."
}
Write-Host ""

# 8. 설치 검증
Write-Step "[8/8] 설치 검증 중..."
try {
    if ($SkipVenv) {
        $testResult = python -c "import pandas, numpy, yfinance, pykrx, matplotlib, requests; print('[OK] 주요 패키지 import 성공')" 2>$null
    } else {
        $testResult = & ".\venv\Scripts\python.exe" -c "import pandas, numpy, yfinance, pykrx, matplotlib, requests; print('[OK] 주요 패키지 import 성공')" 2>$null
    }
    
    if ($LASTEXITCODE -eq 0) {
        Write-Success "설치 검증 완료"
    } else {
        Write-Warning "일부 패키지 import 실패. 수동 확인이 필요합니다."
    }
} catch {
    Write-Warning "설치 검증 중 오류 발생"
}
Write-Host ""

# 설치 완료 메시지
Write-Host "========================================" -ForegroundColor Green
Write-Host "설치 완료!" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host ""
Write-Host "다음 단계:" -ForegroundColor Yellow
Write-Host "1. config.ini 파일에 실제 API 키와 토큰을 입력하세요" -ForegroundColor White
Write-Host "2. 프로그램 실행: python main.py" -ForegroundColor White
Write-Host ""
Write-Host "가상환경 활성화 방법:" -ForegroundColor Yellow
Write-Host "  .\venv\Scripts\Activate.ps1" -ForegroundColor White
Write-Host ""
Write-Host "가상환경 비활성화 방법:" -ForegroundColor Yellow
Write-Host "  deactivate" -ForegroundColor White
Write-Host ""

# config.ini 편집 제안
if (Test-Path "config.ini") {
    $editConfig = Read-Host "config.ini 파일을 지금 편집하시겠습니까? (y/N)"
    if ($editConfig.ToLower() -eq "y") {
        notepad config.ini
    }
}

Write-Host "설치 스크립트를 종료합니다." -ForegroundColor Cyan
