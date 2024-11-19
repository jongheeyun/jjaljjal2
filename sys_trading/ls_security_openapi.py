"""
ls_security_openapi.py 모듈은 LS증권 OpenAPI와의 상호작용을 위한 클래스와 메서드를 포함합니다.
이 모듈은 접근 토큰을 발급받고, 토큰의 유효성을 검사하며, API 요청을 수행하는 기능을 제공합니다.
"""

import logging
import time
import os
import requests
import pandas as pd
from db.stock_db import StockDB
from screener.stock_screener import StockScreener

class LSSecurityOpenAPI:
    """LS증권 OpenAPI(REST API) 클래스"""
    def __init__(self):
        """
        초기화 메서드
        """
        # 로깅 설정
        logging.basicConfig(level=logging.INFO)
        self.logger = logging.getLogger(__name__)
        # API 기본 설정
        self.config = {
            "base_url": "https://openapi.ls-sec.co.kr:8080",
            "app_key": "PSPvLuMqMyMFmCLml8ZXHEeQrrvhjDEUxnpw",
            "app_secret": "Eb03t3lOaWyttvT93XnidkVg1XogwOiQ"
        }
        # 토큰 관련 변수
        self.token_info = {
            "access_token": None,
            "expires_at": None,
            "scope": None,
            "token_type": None
        }
        # 접근 토큰 발급
        self._issue_access_token()


    ##########################################################
    # PUBLIC METHODS
    ##########################################################

    def get_current_stock_data(self, symbol: str) -> dict[str, (str, float)]:
        """
        Current stock price data
        Args:
            symbol (str): 종목 코드 (예: '005930' for 삼성전자)
        Request Body
            ELEMENT           TYPE         LENGTH   DESCRIPTION
            t1102InBlock	  Object        -
            - shcode	      String	    6       Symbol
        Response Body
            ELEMENT          TYPE    LENGTH  DESCRIPTION
            t1102OutBlock    Object           -       아래 ELEMENT를 포함한 객체
            - shcode         String   6       Symbol
        Response Header
            ELEMENT         TYPE    LENGTH  DESCRIPTION
            content-type    String  100     "application/json; charset=utf-8"
            tr_cd            String  10     LS증권 거래코드
            tr_cont          String  1      연속거래 여부 (Y:연속, N:연속아님)
            tr_cont_key      String  18     연속일 경우 그전에 내려온 연속키 값 올림 (연속 거래 Key)
        Response Body
            ELEMENT         TYPE    LENGTH  DESCRIPTION
            t1102OutBlock   Object    -       아래 ELEMENT를 포함한 객체
            - hname          String   20      한글명
            - price          Number   8       현재가
            - open           Number   8       시가
            - high           Number   8       고가
            - low            Number   8       저가
            - sign           String   1       전일대비구분
            - change         Number   8       전일대비
            - diff           Number   6.2     등락율
            - volume         Number   12      누적거래량
            - value          Number   12      누적거래대금
        """
        try:
            # API 엔드포인트 설정
            path = "/stock/market-data"
            url = f"{self.config['base_url']}/{path}"
            # 요청 헤더 설정
            headers = {
                "content-type": "application/json; charset=utf-8",
                "authorization": f"Bearer {self.token_info['access_token']}",
                "tr_cd": "t1102",  # 주식현재가(시세) 조회 TR 코드
                "tr_cont": "N",    # 연속 거래 여부
                "tr_cont_key": ""  # 연속 거래 키
            }
            # 요청 바디 설정
            request_body = {
                "t1102InBlock": {
                    "shcode": symbol,
                }
            }
            # POST 요청 전송
            response = requests.post(
                url=url,
                headers=headers,
                json=request_body,
                timeout=10
            )
            # 응답 처리
            if response.status_code == 200:
                data = response.json()
                if 't1102OutBlock' in data:
                    price_data = {
                        'open': data['t1102OutBlock']['open'],
                        'high': data['t1102OutBlock']['high'],
                        'low': data['t1102OutBlock']['low'],
                        'price': data['t1102OutBlock']['price'],
                        'volume': data['t1102OutBlock']['volume'],
                        'value': data['t1102OutBlock']['value'],
                        'diff': data['t1102OutBlock']['diff'],
                        'sign': data['t1102OutBlock']['sign'],
                        'change': data['t1102OutBlock']['change'],
                    }
                    return price_data
            self.logger.error("오늘 주가 데이터 조회 중 오류 발생: %s", str(e))
            raise ValueError("오늘 주가 데이터 조회에 실패했습니다.") from e
        except Exception as e:
            self.logger.error("오늘 주가 데이터 조회 중 오류 발생: %s", str(e))
            raise ValueError("오늘 주가 데이터 조회에 실패했습니다.") from e


    def get_historical_stock_data(self, ticker: str, name: str) -> dict[str, (str, float)]:
        """
        지난 5년 동안의 주가 데이터를 DB에 저장하는 메서드
        Args:
            symbol (str): 종목 코드 (예: '005930' for 삼성전자)
            name (str): 종목 이름
        Raises:
            ValueError: API 호출 실패 시 발생
            
        API Document:
        Request Header
            ELEMENT             TYPE    LENGTH    DESCRIPTION
            content-type        String  100       "application/json; charset=utf-8"
            authorization       String  1000      Access Token을 설정하기 위한 Request Heaeder Parameter
            tr_cd               String  10        LS증권 거래코드
            tr_cont             String  1         연속거래 여부 (Y:연속, N:비연속)
            tr_cont_key         String  18        연속일 경우 그전에 내려온 연속키 값 올림
        Request Body
            ELEMENT           TYPE    LENGTH    DESCRIPTION
            t1305InBlock     Object    -         아래 ELEMENT를 포함한 객체
            - shcode          String   6         종목코드
            - dwmcode         Number   1         일주월구분 1@일, 2@주, 3@월
            - date            String   8         처음 조회시는 space. 연속 조회시에 이전 조회한 OutBlock의 date 값.
            - idx             Number   4         사용안함(space 하나)
            - cnt             Number   4         1 이상. 조회 할 종목의 수
        Response Header
            Element         TYPE    LENGTH  DESCRIPTION
            content-type    String  100     "application/json; charset=utf-8"
            tr_cd           String  10      LS증권 거래코드
            tr_cont         String  1       연속거래 여부 (Y:연속 N: 연속아님)
            tr_cont_key    	String  18      연속일 경우 그전에 내려온 연속키 값 올림 (연속 거래 Key)
        Response Body
            ELEMENT          TYPE    LENGTH  DESCRIPTION
            t1305OutBlock    Object    -       아래 ELEMENT(cnt, date, idx)를 포함한 객체
            - cnt            Number   4
            - date           String   8
            - idx            Number   4
            t1305OutBlock1  Object Array    - 아래 ELEMENT를 포함한 객체 배열 
            - shcode         String   6	      종목코드
            - date           String   8       일자
            - open           Number   8       시가
            - high           Number   8       고가
            - low            Number   8       저가
            - close          Number   8       종가
            - sign           String   1       전일대비 구분
            - diff           Number   6.2     등락율
            - diff_vol       Number   10.2    거래량 증가율
            - volume         Number   12	  누적거래량(단위:주)
            - value          Number   12	  누적거래대금 (단위:백만)
            - fpvolume       Number   12	  외국인순매수량(단위:주)
            - covolume       Number   12	  기관순매수량(단위:주)
            - ppvolume       Number   12	  개인순매수량 (단위:주)
            - marketcap      Number   12	  시가총액(단위:백만)
        """
        try:
            # API 엔드포인트 설정
            path = "/stock/market-data"
            url = f"{self.config['base_url']}/{path}"
            # 요청 헤더 설정
            headers = {
                "content-type": "application/json; charset=utf-8",
                "authorization": f"Bearer {self.token_info['access_token']}",
                "tr_cd": "t1305",  # 기간별 주가 조회 TR 코드
                "tr_cont": "Y",    # 연속 거래 여부
                "tr_cont_key": ""  # 연속 거래 키
            }
            # 요청 바디 설정
            request_body = {
                "t1305InBlock": {
                    "shcode": ticker,     # 종목코드
                    "dwmcode": 1,         # 1:일단위
                    "date": " ",          # 처음 조회시는 space
                    "idx": 0,            # 사용안함(space 하나)
                    "cnt": 245      # 조회 개수 (1년은 약 245일)
                }
            }

            all_data = []
            total_years = 5
            for _ in range(total_years):
                time.sleep(1)
                # POST 요청 전송
                response = requests.post(
                    url=url,
                    headers=headers,
                    json=request_body,
                    timeout=10
                )
                # 응답 처리
                if response.status_code == 200:
                    data = response.json()
                    next_date = data['t1305OutBlock']['date']
                    if 't1305OutBlock1' in data:
                        for item in data['t1305OutBlock1']:
                            price_data = {
                                'date': item['date'],
                                'open': item['open'],
                                'high': item['high'],
                                'low': item['low'],
                                'close': item['close'],
                                'volume': item['volume'],
                                'value': item['value'],
                                'diff': item['diff'],
                                'diff_volume': item['diff_vol'],
                                'market_cap': item['marketcap'],
                                'foreign_investor_volume': item['fpvolume'],
                                'institution_volume': item['covolume'],
                                'individual_volume': item['ppvolume'],
                                'sign': item['sign']
                            }
                            all_data.append(price_data)
                    # 마지막 데이터의 날짜를 다음 요청의 기준일자로 설정
                    request_body["t1305InBlock"]["date"] = next_date
            # 전체 수집된 데이터를 결과 딕셔너리에 저장
            result = {
                'ticker': ticker,
                'name': name,
                'data': all_data
            }

            def _save_to_csv(result):
                # CSV 저장 로직 추가
                df = pd.DataFrame(result['data'])
                # 저장할 디렉토리 생성
                output_dir = 'data'
                filename = f"stock_{result['ticker']}_{result['name']}.csv"
                filepath = os.path.join(output_dir, filename)
                # CSV 파일로 저장
                df.to_csv(filepath, index=False, encoding='utf-8-sig')

            return result
        except Exception as e:
            self.logger.error("주가 데이터 조회 중 오류 발생: %s", str(e))
            raise ValueError("주가 데이터 조회에 실패했습니다.") from e

    ##########################################################
    # PRIVATE METHODS
    ##########################################################

    def _issue_access_token(self) -> str:
        """
        접근 토큰을 발급받는 메서드
        """
        try:
            # OAuth 토큰 발급 엔드포인트
            path = "oauth2/token"
            url = f"{self.config['base_url']}/{path}"
            # 요청 헤더와 파라미터 설정
            headers = {
                "content-type": "application/x-www-form-urlencoded"
            }
            params = {
                "grant_type": "client_credentials",
                "appkey": self.config['app_key'],
                "appsecretkey": self.config['app_secret'],
                "scope": "oob"
            }
            # POST 요청 전송
            response = requests.post(
                url=url,
                headers=headers,
                params=params,
                timeout=10  # 타임아웃 설정 추가
            )
            # 응답 처리
            if response.status_code == 200:
                def print_data(data):
                    print(f"access_token: {data['access_token']}")
                    print(f"scope: {data['scope']}")
                    print(f"token_type: {data['token_type']}")
                    hours, remainder = divmod(data['expires_in'], 3600)
                    minutes, _ = divmod(remainder, 60)
                    print(f"expires_at: {hours}시간 {minutes}분")
                data = response.json()
                self.token_info['access_token'] = data["access_token"]
                self.token_info['expires_at'] = data["expires_in"]
                self.token_info['scope'] = data["scope"]
                self.token_info['token_type'] = data["token_type"]
                print_data(response.json())
                self.logger.info("토큰이 성공적으로 발급되었습니다.")
                return self.token_info['access_token']
            self.logger.error("토큰 발급 실패: %s - %s", response.status_code, response.text)
            raise ValueError("토큰 발급에 실패했습니다.")
        except Exception as e:
            self.logger.error("토큰 발급 중 오류 발생: %s", str(e))
            raise ValueError("토큰 발급에 실패했습니다.") from e

####################################################################################
# MAIN
####################################################################################
    def create_stock_database(self):
        db = StockDB()
        ls_security_openapi = LSSecurityOpenAPI()
        screener = StockScreener()

        kospi_tickers = screener.get_kospi200_tickers()
        kosdaq_tickers = screener.get_kosdaq150_tickers()
        all_tickers = kospi_tickers + kosdaq_tickers
        for (ticker, name) in all_tickers:
            print(f"{ticker} - {name}")
            price_data = ls_security_openapi.get_historical_stock_data(ticker, name)
            db.store_stock_data(price_data)
        db.close()

ls_security_openapi = LSSecurityOpenAPI()
ls_security_openapi.create_stock_database()
