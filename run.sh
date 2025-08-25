#!/bin/bash

# JjalJjal2 주식 트레이딩 시스템 실행 스크립트
# 가상환경 자동 활성화 및 프로그램 실행

set -e  # 오류 발생 시 스크립트 중단

echo "🚀 JjalJjal2 트레이딩 시스템 시작..."

# 가상환경 존재 확인
if [ ! -d ".venv" ]; then
    echo "❌ 오류: .venv 가상환경이 없습니다."
    echo "다음 명령으로 가상환경을 생성하세요:"
    echo "python3 -m venv .venv"
    echo "source .venv/bin/activate"
    echo "pip install -r requirements.txt"
    exit 1
fi

# 가상환경 활성화
echo "🔄 가상환경 활성화 중..."
source .venv/bin/activate

# Python 경로 확인
echo "🐍 Python 경로: $(which python)"

# 의존성 확인 (pandas-ta가 있는지 확인)
if ! python -c "import pandas_ta" 2>/dev/null; then
    echo "⚠️  의존성 패키지가 누락되었습니다. 설치 중..."
    pip install -r requirements.txt
fi

# 프로그램 실행
echo "▶️  프로그램 실행 중..."
python main.py

echo "✅ 프로그램 종료"
