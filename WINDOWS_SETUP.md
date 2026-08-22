# JjalJjal2 주식 트레이딩 시스템 - Windows 설치 가이드

## 시스템 요구사항

- Windows 10/11 (64비트)
- Python 3.9 이상
- 최소 4GB RAM
- 최소 2GB 저장공간

## 1. Python 설치

### Option A: Microsoft Store에서 설치 (권장)
1. Microsoft Store 열기
2. "Python 3.11" 검색 후 설치
3. 명령 프롬프트에서 확인: `python --version`

### Option B: Python.org에서 설치
1. https://www.python.org/downloads/windows/ 방문
2. 최신 Python 3.11.x 버전 다운로드
3. 설치 시 "Add Python to PATH" 체크박스 선택
4. 설치 완료 후 명령 프롬프트에서 확인: `python --version`

## 2. Git 설치 (선택사항)

1. https://git-scm.com/download/win 방문
2. Git for Windows 다운로드 및 설치
3. 기본 설정으로 설치 진행

## 3. 프로젝트 설치

### Method 1: Git 사용 (권장)
```bash
# 프로젝트 클론
git clone <repository-url> jjaljjal2
cd jjaljjal2

# 가상환경 생성
python -m venv .venv

# 가상환경 활성화
.venv\Scripts\activate

# 패키지 설치
pip install -r requirements.txt
```

### Method 2: 수동 설치
1. 프로젝트 폴더를 원하는 위치에 압축 해제
2. 명령 프롬프트(cmd) 또는 PowerShell 열기
3. 프로젝트 폴더로 이동
```bash
cd C:\path\to\jjaljjal2

# 가상환경 생성
python -m venv .venv

# 가상환경 활성화
.venv\Scripts\activate

# 패키지 설치
pip install -r requirements.txt
```

## 4. 설정 파일 생성

저장소의 예시 파일을 복사한 뒤 실제 값을 입력합니다.

```bat
copy config.example.ini config.ini
```

`config.ini`은 비밀값을 포함하므로 Git에 커밋하지 않습니다.

```ini
[telegram]
T_BOT_TOKEN = YOUR_TELEGRAM_BOT_TOKEN
T_CHAT_ID = YOUR_TELEGRAM_CHAT_ID

[ls_security]
APP_KEY = YOUR_LS_SECURITY_APP_KEY
APP_SECRET = YOUR_LS_SECURITY_APP_SECRET

[pykrx-openapi]
API_KEY = YOUR_PYKRX_OPENAPI_KEY

[strategy1]
candidated_stock_list = screener/trend_stock_candidate.csv
amount_per_stock = 2000000
max_num_buy_stocks = 15

[strategy_trend]
amount_per_stock = 2000000
max_num_buy_stocks = 15
```

## 5. 필수 디렉토리 생성

프로젝트 실행 전 다음 디렉토리들이 존재하는지 확인:

```
jjaljjal2/
├── data/          # 주가 데이터 저장
├── db/            # 데이터베이스 파일
├── log/           # 로그 파일
├── screener/      # 종목 스크리닝 데이터
└── ...
```

누락된 디렉토리가 있다면 생성:
```bash
mkdir data
mkdir log
```

## 6. 프로그램 실행

```bash
# 가상환경 활성화 (매번 실행 시 필요)
.venv\Scripts\activate

# 메인 프로그램 실행
python main.py
```

## 7. 문제 해결

### 일반적인 문제들

#### 1. "python이 인식되지 않습니다" 오류
- Python이 PATH에 추가되지 않은 경우
- 해결: Python 재설치 시 "Add Python to PATH" 체크

#### 2. 패키지 설치 오류
```bash
# pip 업그레이드
python -m pip install --upgrade pip

# 캐시 클리어 후 재설치
pip cache purge
pip install -r requirements.txt
```

#### 3. Visual C++ 빌드 도구 오류
- 일부 패키지 컴파일에 필요
- 해결: Microsoft C++ Build Tools 설치
- 링크: https://visualstudio.microsoft.com/visual-cpp-build-tools/

#### 4. SSL 인증서 오류
```bash
pip install --trusted-host pypi.org --trusted-host pypi.python.org --trusted-host files.pythonhosted.org -r requirements.txt
```

#### 5. 메모리 부족 오류
- 큰 데이터셋 처리 시 발생 가능
- 해결: 가상 메모리 증가 또는 RAM 업그레이드

## 8. 성능 최적화 (선택사항)

### 1. Anaconda 사용
더 안정적인 패키지 관리를 원한다면:
1. Anaconda 설치: https://www.anaconda.com/products/individual
2. Anaconda Prompt 열기
3. 환경 생성: `conda create -n jjaljjal2 python=3.11`
4. 환경 활성화: `conda activate jjaljjal2`
5. 패키지 설치: `pip install -r requirements.txt`

### 2. SSD 사용
- 데이터베이스와 로그 파일 처리 성능 향상
- 프로젝트를 SSD에 설치 권장

## 9. 백업 및 복원

### 중요한 파일들
- `config.ini` - 설정 파일
- `db/stock.db` - 주가 데이터베이스
- `screener/*.csv` - 종목 데이터
- `log/` - 로그 파일들

### 백업 명령 (PowerShell)
```powershell
# 중요 데이터 백업
Copy-Item -Recurse -Path "db", "screener", "config.ini" -Destination "backup_$(Get-Date -Format 'yyyyMMdd')"
```

## 10. 자동 실행 설정 (선택사항)

### Windows 작업 스케줄러 사용
1. `Win + R` → `taskschd.msc` 입력
2. "작업 만들기" 클릭
3. 일반 탭에서 이름 입력
4. 트리거 탭에서 실행 시간 설정
5. 동작 탭에서 프로그램 설정:
   - 프로그램: `C:\path\to\jjaljjal2\.venv\Scripts\python.exe`
   - 인수: `main.py`
   - 시작 위치: `C:\path\to\jjaljjal2`

## 지원 및 문의

문제가 발생하면 다음을 확인해 주세요:
1. Python 버전 (3.9 이상)
2. 가상환경 활성화 상태
3. 모든 필수 패키지 설치 완료
4. config.ini 파일 설정 완료
5. 인터넷 연결 상태

추가 도움이 필요하면 로그 파일(`log/` 디렉토리)을 확인하여 오류 메시지를 확인해 주세요.
