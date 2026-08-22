# 개발 가이드

## 가상환경

모든 Python 명령은 가상환경에서 실행합니다.

```bash
# macOS/Linux: 현재 저장소에서 사용하는 환경
source .venv-1/bin/activate

# Windows
.venv\Scripts\activate
```

새 환경을 만드는 경우:

```bash
# macOS/Linux
python3 -m venv .venv-1
source .venv-1/bin/activate
pip install -r requirements.txt

# Windows
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

활성화 후 `which python` 또는 `where python`으로 저장소 가상환경의 Python인지 확인합니다.

## 설정 준비

```bash
# macOS/Linux
cp config.example.ini config.ini

# Windows
copy config.example.ini config.ini
```

`config.ini`의 다음 섹션을 사용할 기능에 맞게 채웁니다.

- `[telegram]`: Telegram Bot 토큰과 채팅 ID
- `[ls_security]`: LS증권 `APP_KEY`, `APP_SECRET`
- `[pykrx-openapi]`: 시장 분석용 `API_KEY`
- `[strategy1]`: 후보 CSV, 종목당 금액, 최대 보유 종목 수
- `[strategy_trend]`: 추세전략 종목당 금액과 최대 종목 수

실제 비밀값이 든 `config.ini`는 커밋하지 않습니다. 문서와 테스트에는 `config.example.ini`의 예시 값만 사용합니다.

## 실행 명령

```bash
# 대화형 메인 메뉴
python main.py

# 컵앤핸들 스크리너 1회 실행
python run_screener.py --now

# 스크리너 백테스트
python run_backtest_screener.py --start 20251001 --end 20251231 --step 5

# 현재 추적되는 pytest 테스트
pytest test_market_breadth.py
```

`main.py`는 초기화 과정에서 LS증권 토큰을 요청하며 실제 주문 기능을 포함합니다. 단위 테스트에서는 `LSSecurityOpenAPI._issue_access_token`, 주문 메서드, Telegram 전송을 mock 처리하세요.

## 개발 원칙

- 신호 테스트에는 판단일 이후 데이터를 전달하지 않아 look-ahead를 방지합니다.
- 외부 API 반복 호출의 기존 지연 시간을 임의로 제거하지 않습니다.
- 주문 코드 변경 시 매수/매도 구분과 시장가 코드 `03`을 재확인합니다.
- 전략 설정은 `config.ini`에서 읽고 Python 소스에 투자금이나 자격증명을 새로 하드코딩하지 않습니다.
- SQLite 연결은 사용 후 닫고, 생성되는 DB·로그·리포트 파일은 커밋하지 않습니다.

## 패키지 관리

```bash
source .venv-1/bin/activate
pip install 패키지명
pip freeze > requirements.txt
```

`requirements.txt`에는 실행에 필요한 직접 의존성을 유지합니다. 표준 라이브러리 모듈은 새로 추가하지 않습니다.

## 문제 해결

### `ModuleNotFoundError`

```bash
source .venv-1/bin/activate
which python
pip install -r requirements.txt
```

### LS증권 설정 오류

`config.ini`에 다음 섹션과 실제 값이 있는지 확인합니다.

```ini
[ls_security]
APP_KEY = 실제_APP_KEY
APP_SECRET = 실제_APP_SECRET
```

빈 값, 예시 값, 누락된 섹션은 토큰 요청 전에 오류로 처리됩니다.

### 가상환경 재생성

기존 가상환경을 삭제하는 작업은 설치된 패키지를 모두 제거합니다. 필요한 경우에만 백업 여부를 확인한 뒤 재생성하세요.

```bash
python3 -m venv .venv-1
source .venv-1/bin/activate
pip install -r requirements.txt
```

## 개발 시작 체크리스트

- [ ] `.venv-1` 또는 Windows `.venv` 활성화
- [ ] Python 경로 확인
- [ ] `config.ini` 존재 및 필수 섹션 확인
- [ ] 실제 API 호출 여부 확인
- [ ] 변경 범위의 테스트와 정적 컴파일 검사 실행
