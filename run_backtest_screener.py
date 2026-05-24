import argparse
from datetime import datetime
from quant.screener_backtesting import ScreenerBacktester

def main():
    parser = argparse.ArgumentParser(description="KOSPI200 스크리너 백테스팅 도구")
    parser.add_argument("--start", type=str, default="20251001", help="시뮬레이션 시작일 (YYYYMMDD, 기본값: 20251001)")
    parser.add_argument("--end", type=str, default="20251231", help="시뮬레이션 종료일 (YYYYMMDD, 기본값: 20251231)")
    parser.add_argument("--step", type=int, default=5, help="실행 주기 (영업일 기준, 기본값: 5일)")
    
    args = parser.parse_args()

    # 입력 검증
    try:
        datetime.strptime(args.start, "%Y%m%d")
        datetime.strptime(args.end, "%Y%m%d")
    except ValueError:
        print("❌ 에러: 날짜 형식은 YYYYMMDD 여야 합니다. (예: 20251001)")
        return

    # 백테스터 초기화 및 실행
    # 전략 주입(Strategy Injection) 방식으로 새로운 컵앤핸들 전략 및 조건 체크 함수 전달
    backtester = ScreenerBacktester(
        start_date=args.start,
        end_date=args.end,
        strategy_name="새로운 컵앤핸들 전략",
        candidate_check_func_name="is_new_strategy_candidate"
    )
    
    report_path = backtester.run_backtest(step_days=args.step)
    
    if report_path:
        print(f"\n✨ 백테스팅 완료! 결과 리포트를 확인해 보세요.")
        print(f"🔗 경로: {report_path}")

if __name__ == "__main__":
    main()
