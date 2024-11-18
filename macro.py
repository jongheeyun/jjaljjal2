import yfinance as yf
import matplotlib.pyplot as plt
from datetime import datetime, timedelta
import pandas as pd
import matplotlib.font_manager as fm

class Macro:
    def __init__(self):
        pass

    def get_vix_index(self, start="2023-01-01"):
        # VIX 지수 데이터 가져오기 (yfinance 사용)
        today = datetime.today().strftime('%Y-%m-%d')
        vix = yf.download('^VIX', start, end=today)

        image_path = "vix.png"

        # VIX 지수 시각화
        plt.figure(figsize=(12, 6))
        plt.plot(vix['Close'], label='VIX')
        plt.title('VIX Index')
        plt.xlabel('Date')
        plt.ylabel('VIX Value')
        plt.legend()
        plt.grid(True)
        plt.savefig(image_path)
        return image_path


    def get_stock_up_down_count(self, tickers, start="2023-01-01") -> str:
        # 한글 폰트 설정
        font_path = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
        fontprop = fm.FontProperties(fname=font_path, size=12)
        plt.rcParams["font.family"] = fontprop.get_name()

        # 종목 데이터 다운로드
        today = datetime.now().date()
        end_date = today + timedelta(days=1)

        image_path = "kospi_up_down_counts.png"
        data = []
        batch_size = 5
        remain_data = len(tickers)

        for i in range(0, len(tickers), batch_size):
            batch_tickers = tickers[i : i + batch_size]
            batch_data = yf.download(
                batch_tickers,
                start,
                end=end_date.strftime("%Y-%m-%d"),
            )["Close"]
            data.append(batch_data)
            remain_data = remain_data - batch_size 
            remain_percent = remain_data / len(tickers) * 100
            print(f"{remain_percent} %\n")
        data = pd.concat(data, axis=1)

        # 일별 상승 및 하락 종목 수 계산
        changes = data.pct_change() > 0
        up_counts = changes.sum(axis=1)
        down_counts = (~changes & changes.notna()).sum(axis=1)

        # 그래프 그리기
        plt.figure(figsize=(20, 7))
        plt.plot(up_counts.index, up_counts, label="상승 종목 수", color="red")
        plt.plot(down_counts.index, down_counts, label="하락 종목 수", color="green")
        plt.title("지난 6개월간 상승/하락 종목 수", fontproperties=fontprop)
        plt.xlabel("날짜", fontproperties=fontprop)
        plt.ylabel("종목 수", fontproperties=fontprop)
        plt.legend(prop=fontprop)
        plt.grid(True)
        plt.savefig(image_path)
        return image_path
