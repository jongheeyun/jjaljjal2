"""주식 데이터베이스 관련 모듈입니다."""

import sqlite3
from io import StringIO
from typing import List, Tuple
import pandas as pd


class StockDB:
    """주식 데이터베이스 관리 클래스"""
    # 데이터베이스 연결
    def __init__(self):
        self.conn = sqlite3.connect("db/stock.db")
        self.cursor = self.conn.cursor()
        # 성능 최적화를 위한 설정 추가
        self.cursor.execute('PRAGMA journal_mode=WAL')  # Write-Ahead Logging 모드
        self.cursor.execute('PRAGMA synchronous=NORMAL')  # 동기화 수준 조정
        # stock_price 테이블 생성. 이미 존재하면 생성하지 않는다.
        self._create_stock_price_table()

    def _create_stock_price_table(self):
        """주식 가격 정보 테이블 생성"""
        # stock_price 테이블 존재 여부 확인
        self.cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='stock_price'")
        if self.cursor.fetchone() is not None:
            return  # 테이블이 존재하면 함수를 종료

        self.cursor.execute("""
        CREATE TABLE IF NOT EXISTS stock_price (
            ticker TEXT,                      -- 종목코드
            name TEXT,                       -- 종목이름
            date DATE,                        -- 날짜
            close REAL,                       -- 종가
            open REAL,                        -- 시가
            high REAL,                        -- 고가
            low REAL,                         -- 저가
            volume BIGINT,                    -- 거래량
            diff_volume REAL,                 -- 거래량 전일비
            value BIGINT,                     -- 거래대금
            diff REAL,                        -- 등락률
            market_cap BIGINT,                -- 시가총액
            foreign_investor_volume BIGINT,    -- 외국인 순매수
            institution_volume BIGINT,         -- 기관 순매수
            individual_volume BIGINT,          -- 개인 순매수
            sign INTEGER,                      -- 전일대비구분
            PRIMARY KEY (ticker, date)
        )
        """)
        # 인덱스 생성
        self.cursor.execute("CREATE INDEX IF NOT EXISTS idx_stock_price_date ON stock_price(date)")
        self.conn.commit()

    def store_stock_data(self, data: dict):
        """주식 가격 데이터 저장"""
        ticker = data['ticker']
        name = data['name']
        data_list = data['data']
        # 데이터 삽입을 위한 SQL 쿼리
        insert_query = """
        INSERT OR REPLACE INTO stock_price (
            ticker, name, date, close, open, high, low, volume,
            diff_volume, value, diff, market_cap, foreign_investor_volume,
            institution_volume, individual_volume, sign
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) 
        """
        # 데이터 변환 및 삽입
        values = [
            (
                ticker,
                name,
                item['date'],
                item['close'],
                item['open'],
                item['high'],
                item['low'],
                item['volume'],
                item['diff_volume'],
                item['value'],
                item['diff'],
                item['market_cap'],
                item['foreign_investor_volume'],
                item['institution_volume'],
                item['individual_volume'],
                item['sign']
            )
            for item in data_list
        ]
        self.cursor.executemany(insert_query, values)
        self.conn.commit()
    
    def get_stock_data(self, tickers: List[str], start_date: str, end_date: str):
        """주식 가격 데이터 조회
        Args:
            tickers (List[str]): 종목코드 리스트 (예: ['005930', '000660'])
            start_date (str): 시작일 (YYYYMMDD)
            end_date (str): 종료일 (YYYYMMDD)
        Returns:
            List[Tuple[str, str, str, float, float, float, float, int, int, float, float, int, int, int, int, int, float]]: DB data
        """
        query = "SELECT * FROM stock_price WHERE ticker IN ({}) AND date BETWEEN ? AND ?".format(', '.join(['?'] * len(tickers)))
        self.cursor.execute(query, tuple(tickers) + (start_date, end_date))
        return self.cursor.fetchall()


    def get_stock_first_date(self, ticker):
        """특정 종목의 가장 오래된 날짜를 반환"""
        try:
            self.cursor.execute("SELECT MIN(date) FROM stock_price WHERE ticker = ?", (ticker,))
            result = self.cursor.fetchone()
            if result and result[0]:
                from datetime import datetime
                date_value = result[0]
                
                # 정수형인 경우 (YYYYMMDD 형태)
                if isinstance(date_value, int):
                    return datetime.strptime(str(date_value), '%Y%m%d')
                # 문자열인 경우
                elif isinstance(date_value, str):
                    return datetime.strptime(date_value, '%Y%m%d')
                else:
                    # 다른 형태인 경우 문자열로 변환 후 파싱
                    return datetime.strptime(str(date_value), '%Y%m%d')
            else:
                # 해당 종목의 데이터가 없으면 현재 날짜에서 1년 전을 반환
                from datetime import datetime, timedelta
                return datetime.now() - timedelta(days=365)
        except Exception as e:
            print(f"종목 {ticker}의 첫 번째 날짜 조회 중 오류 발생: {e}")
            # 오류 발생 시 현재 날짜에서 1년 전을 반환
            from datetime import datetime, timedelta
            return datetime.now() - timedelta(days=365)


    def close(self):
        """데이터베이스 연결 종료"""
        self.conn.close()


    def convert_db_data_to_df(self, db_data) -> pd.DataFrame:
        ''' 
        Convert DB data to DataFrame
        Args:
            db_data: DB data
        Returns:
            pd.DataFrame: DataFrame
        '''
        df = pd.DataFrame(db_data, columns=[ 'ticker', 'name', 'date', 'close', 'open', 'high', 'low',
                                             'volume', 'diff_volume', 'value', 'diff', 'market_cap',
                                             'foreign_investor_volume', 'institution_volume',
                                             'individual_volume', 'sign'
        ])
        # Convert date format from YYYYMMDD to datetime
        df['date'] = pd.to_datetime(df['date'], format='%Y%m%d')
        df.set_index('date', inplace=True)
        return df
