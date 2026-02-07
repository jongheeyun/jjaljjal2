# 개발 가이드

## 🚨 필수 규칙: 가상환경 사용

**모든 Python 명령은 반드시 가상환경에서 실행해야 합니다!**

### 가상환경 활성화

```bash
# macOS/Linux
source .venv-1/bin/activate

# Windows
.venv\Scripts\activate
```

### 가상환경 확인

활성화가 제대로 되었는지 확인:
```bash
# 터미널 프롬프트에 (.venv) 표시 확인
# Python 경로 확인
which python  # macOS/Linux
where python  # Windows

# 결과 예시: /Users/username/Workspace/jjaljjal2/.venv/bin/python
```

## 🛠 개발 환경 설정

### 1. 초기 설정
```bash
# 가상환경 생성 (최초 1회만)
python3 -m venv .venv

# 현재 기기에서 가상환경 활성화
source .venv-1/bin/activate

# 의존성 설치
pip install -r requirements.txt
```

### 2. 일상 개발 워크플로우
```bash
# 1. 가상환경 활성화 (매번 필수!)
source .venv-1/bin/activate

# 2. 개발/테스트 작업
python test_6month_avg.py
python main.py

# 3. 새로운 패키지 설치 시
pip install 새패키지명
pip freeze > requirements.txt  # requirements.txt 업데이트
```

## 🧪 테스트 실행

```bash
# 가상환경 활성화 후
source .venv-1/bin/activate

# 특정 테스트 실행
python test_6month_avg.py
python test_roce.py

# 메인 프로그램 실행
python main.py
```

## 📦 패키지 관리

### 새 패키지 추가
```bash
source .venv/bin/activate
pip install 패키지명
pip freeze > requirements.txt
```

### 패키지 업데이트
```bash
source .venv/bin/activate
pip install --upgrade 패키지명
pip freeze > requirements.txt
```

## 🚫 하지 말아야 할 것들

❌ 가상환경 없이 Python 명령 실행
```bash
# 잘못된 예시
python main.py  # 가상환경 활성화 없이 실행
```

❌ 시스템 Python에 패키지 설치
```bash
# 잘못된 예시
pip install pandas-ta  # 가상환경 활성화 없이 설치
```

## ✅ 올바른 방법

```bash
# 1. 항상 가상환경 먼저 활성화
source .venv/bin/activate

# 2. 프롬프트에 (.venv) 표시 확인
(.venv) username@computer:~/Workspace/jjaljjal2$

# 3. Python 명령 실행
python main.py
python test_6month_avg.py
pip install 새패키지
```

## 🔧 문제 해결

### ModuleNotFoundError 발생 시
```bash
# 1. 가상환경 활성화 확인
source .venv/bin/activate

# 2. Python 경로 확인
which python

# 3. 패키지 재설치
pip install -r requirements.txt
```

### 가상환경이 손상된 경우
```bash
# 가상환경 삭제 후 재생성
rm -rf .venv
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 📋 체크리스트

개발 시작 전 확인사항:
- [ ] `.venv` 디렉토리 존재 확인
- [ ] `source .venv/bin/activate` 실행
- [ ] 터미널에 `(.venv)` 표시 확인
- [ ] `which python`으로 경로 확인
- [ ] 필요한 패키지 설치 확인

이 가이드를 항상 참고하여 가상환경에서 작업하세요!
