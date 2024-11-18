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
            symbol TEXT,                      -- 종목코드
            date DATE,                        -- 날짜
            open REAL,                        -- 시가
            high REAL,                        -- 고가
            low REAL,                         -- 저가
            close REAL,                       -- 종가
            volume BIGINT,                    -- 거래량
            value BIGINT,                     -- 거래대금
            change_rate REAL,                 -- 등락률
            diff_volume REAL,                 -- 거래량 전일비
            market_cap BIGINT,                -- 시가총액
            foreign_investor_volume BIGINT,    -- 외국인 순매수
            institution_volume BIGINT,         -- 기관 순매수
            individual_volume BIGINT,          -- 개인 순매수
            sign INTEGER,                      -- 전일대비구분
            change REAL,                       -- 전일대비
            diff REAL,                        -- 등락폭
            PRIMARY KEY (symbol, date)
        )
        """)
        # 인덱스 생성
        self.cursor.execute("CREATE INDEX IF NOT EXISTS idx_stock_price_date ON stock_price(date)")
        self.conn.commit()

    def store_stock_data(self, result: dict):
        """주식 가격 데이터 저장"""
        symbol = result['symbol']
        data_list = result['data']
        # 데이터 삽입을 위한 SQL 쿼리
        insert_query = """
        INSERT OR REPLACE INTO stock_price (
            symbol, date, open, high, low, close, volume, value,
            change_rate, diff_volume, market_cap, foreign_investor_volume,
            institution_volume, individual_volume, sign, change, diff
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        # 데이터 변환 및 삽입
        values = [
            (
                symbol,
                item['date'],
                item['open'],
                item['high'],
                item['low'],
                item['close'],
                item['volume'],
                item['value'],
                item['change_rate'],
                item['diff_volume'],
                item['market_cap'],
                item['foreign_investor_volume'],
                item['institution_volume'],
                item['individual_volume'],
                item['sign'],
                item['change'],
                item['diff']
            )
            for item in data_list
        ]
        self.cursor.executemany(insert_query, values)
        self.conn.commit()
    
    def get_stock_data(self, symbol: str, start_date: str, end_date: str): 
        """주식 가격 데이터 조회
        Args:
            symbol (str): 종목코드 (예: '005930')
            start_date (str): 시작일 (YYYYMMDD)
            end_date (str): 종료일 (YYYYMMDD)
        Returns:
            List[Tuple[str, str, float, float, float, float, int, int, float, float, int, int, int, int, int, float, float]]: 
        """
        query = "SELECT * FROM stock_price WHERE symbol=? AND date BETWEEN ? AND ?"
        self.cursor.execute(query, (symbol, start_date, end_date))
        return self.cursor.fetchall()

    def close(self):
        """데이터베이스 연결 종료"""
        self.conn.close()
