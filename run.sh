#!/bin/bash

# JjalJjal2 주식 트레이딩 시스템 실행 스크립트
# 가상환경 자동 활성화 및 프로그램 실행

set -e  # 오류 발생 시 스크립트 중단

echo "🚀 JjalJjal2 트레이딩 시스템 시작..."

# 가상환경 활성화
echo "🔄 가상환경 활성화 중..."
source .venv-1/bin/activate

# Python 경로 확인
echo "🐍 Python 경로: $(which python)"

# 프로그램 실행
echo "▶️  프로그램 실행 중..."
python main.py

echo "✅ 프로그램 종료"
