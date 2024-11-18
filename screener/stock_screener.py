import requests
import pandas as pd
from typing import List, Tuple
from io import StringIO


class StockScreener:
    """주식 스크리너 클래스"""
    ####################################################################################
    # PUBLIC METHODS
    ####################################################################################
    def get_kospi_symbol_list(self) -> List[Tuple[str, str, str]]:
        """KOSPI 종목 목록을 가져옵니다.
        Returns:
            List[Tuple[str, str, str]]: [종목코드, 회사명, 시장구분] 형태의 리스트
        """
        return self._get_stock_symbol_list("stockMkt")

    def get_kosdaq_symbol_list(self) -> List[Tuple[str, str, str]]:
        """KOSDAQ 종목 목록을 가져옵니다.
        Returns:
            List[Tuple[str, str, str]]: [종목코드, 회사명, 시장구분] 형태의 리스트
        """
        return self._get_stock_symbol_list("kosdaqMkt")

    def get_kospi200_symbol_list(self) -> List[Tuple[str, str]]:
        """KOSPI200 종목 코드 읽어오기"""
        file_path = 'screener/kospi200.csv'
        df = pd.read_csv(file_path)
        df['종목코드'] = df['종목코드'].astype(str).str.zfill(6) # + '.KS'
        return df[['종목코드', '종목명']].values.tolist() 

    def get_kosdaq150_symbol_list(self) -> List[Tuple[str, str]]:
        """KOSDAQ150 종목 코드 읽어오기"""
        file_path = 'screener/kosdaq150.csv'
        df = pd.read_csv(file_path)
        df['종목코드'] = df['종목코드'].astype(str).str.zfill(6) # + '.KQ'
        return df[['종목코드', '종목명']].values.tolist() 

    def get_n_kosdaq150_symbol_list(self, n: int) -> List[Tuple[str, str]]:
        kosdaq150_list = self.get_kosdaq150_symbol_list()
        return kosdaq150_list[:n]

    def get_n_kospi200_symbol_list(self, n: int) -> List[Tuple[str, str]]:
        kospi200_list = self.get_kospi200_symbol_list()
        return kospi200_list[:n]

    def get_earning_surp_symbol_list(self) -> List[Tuple[str, str]]:
        """어닝서프라이즈 종목 읽어오기"""
        file_path = "screener/earning_surp.csv"
        return pd.read_csv(file_path).values.tolist()

    ####################################################################################
    # PRIVATE METHODS
    ####################################################################################
    def _get_stock_symbol_list(self, market_type: str) -> List[Tuple[str, str, str]]:
        """KRX에서 주식 종목 목록을 가져옵니다.
        Args:
            market_type (str): 'stockMkt' (KOSPI) 또는 'kosdaqMkt' (KOSDAQ)
        Returns:
            List[Tuple[str, str, str]]: [종목코드, 회사명, 시장구분] 형태의 리스트
        """
        url = f"https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&marketType={market_type}"
        response = requests.get(url, timeout=5)
        response.encoding = "euc-kr"
        df = pd.read_html(StringIO(response.text), header=0)[0]
        df["종목코드"] = df["종목코드"].apply(
            lambda x: f"{x:06d}" if market_type == "stockMkt" else f"{x:06d}"
        )
        df = df[~df["회사명"].str.contains("스팩")]  # '스팩'이 포함된 종목 제외
        df["market"] = "KOSPI" if market_type == "stockMkt" else "KOSDAQ"

        stock_list = []
        for _, row in df.iterrows():
            symbol = row["종목코드"]
            name = row["회사명"]
            market = row["market"]
            stock_list.append([symbol, name, market])
        return stock_list
