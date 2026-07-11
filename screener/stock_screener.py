import requests
import pandas as pd
from typing import List, Tuple
from io import StringIO


class StockScreener:
    """Stock screener class"""
    ####################################################################################
    # PUBLIC METHODS
    ####################################################################################
    def get_kospi_tickers(self) -> List[Tuple[str, str, str]]:
        """Get KOSPI stock list
        Returns:
            List[Tuple[str, str, str]]: [(ticker, name, market)]
        """
        return self._get_stock_tickers_with_market("stockMkt")

    def get_kosdaq_tickers(self) -> List[Tuple[str, str, str]]:
        """Get KOSDAQ stock list
        Returns:
            List[Tuple[str, str, str]]: [(ticker, name, market)]
        """
        return self._get_stock_tickers_with_market("kosdaqMkt")


    def get_etf_all_tickers(self) -> List[Tuple[str, str]]:
        file_path = 'screener/etf_all_tickers.csv'
        df = pd.read_csv(file_path)
        df['ticker'] = df['ticker'].astype(str).str.zfill(6)
        return df[['ticker', 'name']].values.tolist()


    def get_trend_stock_candidates(self, file_path: str) -> List[Tuple[str, str]]:
        df = pd.read_csv(file_path)
        df['ticker'] = df['ticker'].astype(str).str.zfill(6)
        return df[['ticker', 'name']].values.tolist()

    def get_kospi200_tickers(self) -> List[Tuple[str, str]]:
        """Get KOSPI200 stock list
        Returns:
            List[Tuple[str, str]]: [(ticker, name)]
        """
        file_path = 'screener/kospi200_2025.csv'
        df = pd.read_csv(file_path)
        df['ticker'] = df['ticker'].astype(str).str.zfill(6)
        return df[['ticker', 'name']].values.tolist() 


    def get_kosdaq_over_400B_ticker(self) -> List[Tuple[str, str]]:
        """ 코스닥 시장에서 시가총액이 4000억 이상인 종목의 리스트를 반환한다. 
        Returns:
            List[Tuple[str, str]]: [(ticker, name)]
        """
        file_path = 'screener/kosdaq_over_400B_20260213.csv'
        df = pd.read_csv(file_path)
        df['ticker'] = df['ticker'].astype(str).str.zfill(6)
        return df[['ticker', 'name']].values.tolist() 

    def get_kosdaq150_tickers(self) -> List[Tuple[str, str]]:
        """Get KOSDAQ150 stock list
        Returns:
            List[Tuple[str, str]]: [(ticker, name)]
        """
        file_path = 'screener/kosdaq150.csv'
        df = pd.read_csv(file_path)
        df['ticker'] = df['ticker'].astype(str).str.zfill(6)
        return df[['ticker', 'name']].values.tolist() 

    def get_n_kosdaq150_tickers(self, n: int) -> List[Tuple[str, str]]:
        kosdaq150_list = self.get_kosdaq150_tickers()
        return kosdaq150_list[:n]

    def get_n_kospi200_tickers(self, n: int) -> List[Tuple[str, str]]:
        kospi200_list = self.get_kospi200_tickers()
        return kospi200_list[:n]


    ####################################################################################
    # PRIVATE METHODS
    ####################################################################################
    def _get_stock_tickers_with_market(self, market_type: str) -> List[Tuple[str, str, str]]:
        """Get stock list from KRX
        Args:
            market_type (str): 'stockMkt' (KOSPI) 또는 'kosdaqMkt' (KOSDAQ)
        Returns:
            List[Tuple[str, str, str]]: [(ticker, name, market)]
        """
        url = f"https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&marketType={market_type}"
        response = requests.get(url, timeout=5)
        response.encoding = "euc-kr"
        df = pd.read_html(StringIO(response.text), header=0)[0]
        # 한글 컬럼명을 영문명으로 변경하여 KeyError 방지
        df = df.rename(columns={'종목코드': 'ticker', '회사명': 'name'})
        df["ticker"] = df["ticker"].apply(
            lambda x: f"{x:06d}" if isinstance(x, int) else f"{int(x):06d}" if str(x).isdigit() else str(x).zfill(6)
        )
        df = df[~df["name"].str.contains("스팩")]  # '스팩'이 포함된 종목 제외
        df["market"] = "KOSPI" if market_type == "stockMkt" else "KOSDAQ"

        stock_list = []
        for _, row in df.iterrows():
            symbol = row["ticker"]
            name = row["name"]
            market = row["market"]
            stock_list.append([symbol, name, market])
        return stock_list
