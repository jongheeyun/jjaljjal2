import pandas as pd
import yfinance as yf
import matplotlib.pyplot as plt
from datetime import datetime, timedelta
import requests_cache

class StockFinanceInfo:
    def __init__(self, ticker):
        self.ticker = ticker
        session = requests_cache.CachedSession('yfinance.cache')
        session.headers['User-agent'] = 'my-program/1.0'
        self.stock_finance = yf.Ticker(self.ticker, session=session)
        self.stock_name = self.stock_finance.info.get('longName', ticker)

    def _get_quarterly_data(self):
        stock = yf.Ticker(self.ticker)
        quarterly_financials = stock.quarterly_financials.T  # T to transpose for easier handling
        # 10년 전부터 데이터 필터링
        ten_years_ago = datetime.now() - timedelta(days=10*365)
        quarterly_financials = quarterly_financials[quarterly_financials.index >= ten_years_ago.strftime('%Y-%m-%d')]
        return quarterly_financials

    def _get_operation_income_v_chart_data(self):
        quarterly_data = self._get_quarterly_data()
        if 'Operating Income' not in quarterly_data.columns:
          raise KeyError("The 'Operating Income' column is not available in the quarterly financials data.")
        operating_income = quarterly_data['Operating Income']
        print(operating_income)
        if len(operating_income) < 4:
            raise ValueError("Not enough data for V-Chart.")
        v_chart_data = [sum(operating_income[i-3:i+1]) for i in range(3, len(operating_income))]
        v_chart_dates = operating_income.index[3:]
        return pd.Series(v_chart_data, index=v_chart_dates)

    def _plot_v_chart(self, v_chart_data):
        plt.figure(figsize=(10, 5))
        plt.plot(v_chart_data.index, v_chart_data.values, marker='o')
        plt.title(f'{self.stock_name} V-Chart')
        plt.xlabel('Date')
        plt.ylabel('Operating Income (Sum of Last 4 Quarters)')
        plt.grid(True)
        plt.xticks(rotation=45)
        plt.tight_layout()
        image_path = f"{self.ticker}_v_chart.png"
        plt.savefig(image_path)
        return image_path
        
    def get_v_chart_path(self):
        return self._plot_v_chart(self._get_operation_income_v_chart_data())
