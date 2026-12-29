"""
ls_security_openapi.py 모듈은 LS증권 OpenAPI와의 상호작용을 위한 클래스와 메서드를 포함합니다.
이 모듈은 접근 토큰을 발급받고, 토큰의 유효성을 검사하며, API 요청을 수행하는 기능을 제공합니다.
"""

import json
import logging
import time
import os
import configparser
import requests
import pandas as pd
from db.stock_db import StockDB
from screener.stock_screener import StockScreener
from datetime import datetime
import logging_config
import inspect


class LSInvestorDataError(RuntimeError):
    """A read-only investor data request failed."""


class PartialDailyHistory(LSInvestorDataError):
    """The latest page is usable, but the older t1305 page could not be read."""

    def __init__(self, bars):
        super().__init__("incomplete t1305 history")
        self.bars = bars


class LSSecurityOpenAPI:
    """LS증권 OpenAPI(REST API) 클래스"""
    def __init__(self, config_path: str = "config.ini"):
        """
        초기화 메서드.

        LS증권 자격증명은 저장소에 하드코딩하지 않고 config.ini의
        [ls_security] 섹션에서 읽는다.
        """
        # 로깅 설정
        self.logger = logging_config.get_logger("jjaljjal2")
        credentials = self._load_credentials(config_path)
        self.config = {
            "base_url": "https://openapi.ls-sec.co.kr:8080",
            "app_key": credentials["app_key"],
            "app_secret": credentials["app_secret"],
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

    @staticmethod
    def _load_credentials(config_path: str) -> dict:
        """config.ini에서 LS증권 APP_KEY와 APP_SECRET을 검증해 반환한다."""
        config = configparser.ConfigParser()
        if not config.read(config_path, encoding="utf-8"):
            raise FileNotFoundError(
                f"설정 파일을 찾을 수 없습니다: {config_path}. "
                "config.example.ini를 복사해 config.ini를 생성하세요."
            )

        if "ls_security" not in config:
            raise KeyError(
                "config.ini에 [ls_security] 섹션이 없습니다. "
                "APP_KEY와 APP_SECRET을 설정하세요."
            )

        app_key = config["ls_security"].get("APP_KEY", "").strip()
        app_secret = config["ls_security"].get("APP_SECRET", "").strip()
        placeholder_values = {
            "YOUR_LS_SECURITY_APP_KEY",
            "YOUR_LS_SECURITY_APP_SECRET",
        }
        if not app_key or not app_secret or app_key in placeholder_values or app_secret in placeholder_values:
            raise ValueError(
                "config.ini의 [ls_security] APP_KEY와 APP_SECRET에 "
                "유효한 LS증권 자격증명을 입력하세요."
            )

        return {"app_key": app_key, "app_secret": app_secret}

    ##########################################################
    # PUBLIC METHODS
    ##########################################################

    def order_stock(self, ticker: str, price: float, quantity: int, bns_tp_code: str, ordprc_ptn_code: str, paper_trading: bool = False) -> dict:
        """
        현물주문
        Method	POST
        Domain: https://openapi.ls-sec.co.kr:8080
        URL: /stock/order
        Format: JSON
        Content-Type: application/json; charset=UTF-8
        Description: 주문과 관련된 서비스를 확인할 수 있습니다.
        TR코드: CSPAT00601

        Args:
            ticker (str): 종목코드
            price (float): 주문가
            quantity (int): 주문수량
            bns_tp_code (str): 매매구분 "1":매도, "2":매수
            ordprc_ptn_code (str): 호가유형코드 "00":지정가, "03":시장가

        Request Header
            Element	한글명	type	Required	Length	Description
            content-type	컨텐츠타입	String	Y	100	"application/json; charset=utf-8"
            authorization	접근토큰	String	Y	1000	Access Token을 설정하기 위한 Request Heaeder Parameter
            tr_cd	거래 CD	String	Y	10	"CSPAT00601"
            tr_cont	연속 거래 여부	String	Y	1	"N" Y:연속○ N:연속×
            tr_cont_key	연속 거래 Key	String	Y	18	연속일 경우 그전에 내려온 연속키 값 올림
        Request Body
            Element	한글명	type	Required	Length	Description
            CSPAT00601InBlock1	CSPAT00601InBlock1	Object	Y	-	
            -IsuNo	종목번호	String	Y	12	주식/ETF : 종목코드 or A+종목코드(모의투자는 A+종목코드)
            -OrdQty	주문수량	Number	Y	16	
            -OrdPrc	주문가	Number	Y	13.2	
            -BnsTpCode	매매구분	String	Y	1	1:매도, 2:매수
            -OrdprcPtnCode	호가유형코드	String	Y	2	00@지정가 03@시장가
            -MgntrnCode	신용거래코드	String	Y	3	000:보통
            -LoanDt	대출일	String	Y	8	
            -OrdCndiTpCode	주문조건구분	String	Y	1	0:없음,1:IOC,2:FOK
        Response Header
            Element	한글명	type	Required	Length	Description
            content-type	컨텐츠타입	String	Y	100	"application/json; charset=utf-8 설정"
            tr_cd	거래 CD	String	Y	10	LS증권 거래코드
            tr_cont	연속 거래 여부	String	Y	1	연속거래 여부 Y:연속○ N:연속×
            tr_cont_key	연속 거래 Key	String	Y	18	연속일 경우 그전에 내려온 연속키 값 올림
        Response Body
            Element	한글명	type	Required	Length	Description
            CSPAT00601OutBlock1	CSPAT00601OutBlock1	Object	Y	아래 속성을 포함하는 CSPAT00601OutBlock1 객체
            -AcntNo	계좌번호	String	Y	20	
            -InptPwd	입력비밀번호	String	Y	8	
            -IsuNo	종목번호	String	Y	12	
            -OrdQty	주문수량	Number	Y	16	
            -OrdPrc	주문가	Number	Y	13.2	
            -BnsTpCode	매매구분	String	Y	1	
            -OrdprcPtnCode	호가유형코드	String	Y	2	
            CSPAT00601OutBlock2	CSPAT00601OutBlock2	Object	Y	아래 속성을 포함하는 CSPAT00601OutBlock2 객체
            -OrdNo	주문번호	Number	Y	10	
            -OrdTime	주문시각	String	Y	9	
            -OrdMktCode	주문시장코드	String	Y	2	
            -OrdPtnCode	주문유형코드	String	Y	2	
            -OrdAmt	주문금액	Number	Y	16	
            -MnyOrdAmt	현금주문금액	Number	Y	16	
            -AcntNm	계좌명	String	Y	40	
            -IsuNm	종목명	String	Y	40	

        """
        func_name = inspect.currentframe().f_code.co_name
        isu_no = ticker
        if paper_trading:
            isu_no = f"A{ticker}" # 모의투자 종목코드는 A+종목코드로 요청
        if ordprc_ptn_code == "03": # 시장가일 경우 0으로 반드시 입력
            price = 0
        else:
            price = round(float(price), 2)

        try:
            url = f"{self.config['base_url']}/stock/order"
            headers = {
                "content-type": "application/json; charset=utf-8",
                "authorization": f"Bearer {self.token_info['access_token']}",
                "tr_cd": "CSPAT00601",
                "tr_cont": "N",
                "tr_cont_key": ""
            }
            request_body = {
                "CSPAT00601InBlock1": {
                    "IsuNo": isu_no,
                    "OrdQty": quantity,
                    "OrdPrc": price,
                    "BnsTpCode": bns_tp_code,
                    "OrdprcPtnCode": ordprc_ptn_code,
                    "MgntrnCode": "000",
                    "LoanDt": "",
                    "OrdCndiTpCode": "0"
                }
            }
            response = requests.post(
                url=url,
                headers=headers,
                json=request_body,
                timeout=10
            )
            # 응답 처리
            if response.status_code == 200:
                order_response = response.json()
                order_info = {}
                if "CSPAT00601OutBlock1" in order_response:
                    order_info["isu_no"] = order_response["CSPAT00601OutBlock1"]["IsuNo"]
                    order_info["ord_price"] = order_response["CSPAT00601OutBlock1"]["OrdPrc"]
                    order_info["ord_qty"] = order_response["CSPAT00601OutBlock1"]["OrdQty"]
                    order_info["ordprc_ptn_code"] = order_response["CSPAT00601OutBlock1"]["OrdprcPtnCode"]
                if "CSPAT00601OutBlock2" in order_response:
                    order_info["ord_no"] = str(order_response["CSPAT00601OutBlock2"]["OrdNo"])
                print(f"{func_name} {ticker} Order status code: {response.status_code}/{response.reason} rsp text: {response.text}")
                print(f"{func_name} {ticker} request body: {request_body}")
                self.logger.info(f"{func_name} {ticker} Order status code: {response.status_code}/{response.reason} rsp text: {response.text}")
                return order_info
            else:
                print(f"{func_name} Order ERROR {ticker} status code: {response.status_code}/{response.reason}")
                self.logger.error(f"{func_name} Order {ticker} status code: {response.status_code}/{response.reason}")
                return {}
        except Exception as e:
            self.logger.error(f"{func_name} 현물주문 중 오류 발생: %s", str(e))
            print(f"{func_name} 현물주문에 실패했습니다.")
            return {}

    def order_stock_sync(
        self,
        ticker: str,
        name: str,
        price: float,
        quantity: int,
        bns_tp_code: str,
        ordprc_ptn_code: str,
        paper_trading: bool = False,
        max_wait_seconds: float | None = None,
    ) -> dict:
        """
        현물주문 및 체결 완료 대기 (Sync)
        Args:
            ticker (str): 종목코드
            name (str): 종목명
            price (float): 주문가
            quantity (int): 주문수량
            bns_tp_code (str): 매매구분 "1":매도, "2":매수
            ordprc_ptn_code (str): 호가유형코드 "00":지정가, "03":시장가
            paper_trading (bool): 모의투자 여부
        Returns:
            dict: 체결 완료된 주문의 최종 상태 (check_order_status 결과) 또는 빈 딕셔너리
        """
        func_name = inspect.currentframe().f_code.co_name
        
        # 1. 주문 실행
        order_result = self.order_stock(
            ticker=ticker,
            price=price,
            quantity=quantity,
            bns_tp_code=bns_tp_code,
            ordprc_ptn_code=ordprc_ptn_code,
            paper_trading=paper_trading
        )
        if not order_result:
            print(f"{func_name} ERROR {ticker} {name} order_result is invalid: {order_result}")
            self.logger.error("%s %s %s order_result is invalid: %s", func_name, ticker, name, order_result)
            return {}
            
        ord_no = order_result.get('ord_no', '')
        print(f"{func_name} {ticker} {name} order placed: {order_result}")
        self.logger.info("%s %s %s order placed: %s", func_name, ticker, name, order_result)
        
        # 2. 체결 대기 루프 (매도는 2초 간격, 매수는 1초 간격 + 1초 추가 sleep)
        sleep_interval = 2 if bns_tp_code == "1" else 1
        
        started_at = time.monotonic()
        last_status = {}
        while True:
            time.sleep(sleep_interval)
            order_status = self.check_order_status(
                ticker=ticker,
                chegb="0",
                medosu=bns_tp_code,
                sortgb="1",
                ord_no=ord_no
            )
            print(f"{func_name} {ticker} {name} check order status: {order_status}")
            self.logger.info("%s %s %s check order status: %s", func_name, ticker, name, order_status)
            last_status = order_status
            
            if bns_tp_code == "2":
                # 매수 로직의 sleep(1) 추가 복제
                time.sleep(1)
                
            try:
                fully_filled = int(order_status.get('ordrem', -1)) == 0
            except (TypeError, ValueError):
                fully_filled = False
            if fully_filled:
                return order_status
            if (
                max_wait_seconds is not None
                and time.monotonic() - started_at >= max_wait_seconds
            ):
                # The order may still be open.  Callers must treat this as an
                # uncertain order and must not submit another order automatically.
                timed_out = dict(last_status)
                timed_out.update({"ord_no": ord_no, "timed_out": True})
                self.logger.error(
                    "%s %s %s order fill timed out after %.1fs: %s",
                    func_name,
                    ticker,
                    name,
                    max_wait_seconds,
                    timed_out,
                )
                return timed_out

    def get_holding_stocks(self) -> dict | None:
        """
        현물계좌 보유종목 조회
        Method	POST
            Domain: https://openapi.ls-sec.co.kr:8080
            URL: /stock/accno
            Format: JSON
            Content-Type: application/json; charset=UTF-8
            Description: 현물계좌 보유종목 조회
            TR코드: t0424
        Request Header
            Element	한글명	type	Required	Length	Description
            content-type	컨텐츠타입	String	Y	100	"application/json; charset=utf-8"
            authorization	접근토큰	String	Y	1000	Access Token을 설정하기 위한 Request Heaeder Parameter
            tr_cd	거래 CD	String	Y	10	"t0424"
            tr_cont	연속 거래 여부	String	Y	1	"N"
            tr_cont_key	연속 거래 Key	String	Y	18	연속일 경우 그전에 내려온 연속키 값 올림
            mac_address	MAC 주소	String	Y	12	법인인 경우 필수 세팅
        Request Body
            Element	한글명	type	Required	Length	Description
            t0424InBlock	t0424InBlock	Object	Y	-	
            -prcgb	단가구분	String	Y	1	
            -chegb	체결구분	String	Y	1	
            -dangb	단일가구분	String	Y	1	
            -charge	제비용포함여부	String	Y	1	
            -cts_expcode	CTS_종목번호	String	Y	22	연속조회시 OutBlock의 동일필드 입력
        Response Header
            Element	한글명	type	Required	Length	Description
            content-type	컨텐츠타입	String	Y	100	"application/json; charset=utf-8"
            tr_cd	거래 CD	String	Y	10	"t0424"
            tr_cont	연속 거래 여부	String	Y	1	"N"
            tr_cont_key	연속 거래 Key	String	Y	18	연속일 경우 그전에 내려온 연속키 값 올림
        Response Body
            Element	        한글명	type	Required	Length	Description
            t0424OutBlock	t0424OutBlock	Object	Y	-	
            -mamt	        매입금액	Number	Y	18	
            -cts_expcode	CTS_종목번호	String	Y	22	
            -tappamt	    평가금액	Number	Y	18	
            -tdtsunik	    평가손익	Number	Y	18	
            t0424OutBlock1	t0424OutBlock1	Object Array	Y	-	
            -expcode	    종목번호	String	Y	12	
            -jangb	        잔고구분	String	Y	10	
            -janqty	        잔고수량	Number	Y	18	
            -mdposqt	    매도가능수량	Number	Y	18	
            -pamt	        평균단가	Number	Y	18	
            -hname	        종목명	    String	Y	20	
            -marketgb	    시장구분	String	Y	1	
            -jonggb	        종목구분	String	Y	1	
            -price	        현재가	    Number	Y	8	
            -appamt	        평가금액	Number	Y	18	
            -dtsunik	    평가손익	Number	Y	18	
            -sunikrt	    수익율	    Number	Y	10.2	
        Returns:
            holdings (dict): 보유 종목 목록과 계좌 수익률
        """
        func_name = inspect.currentframe().f_code.co_name
        try:
            # API 엔드포인트 설정
            path = "/stock/accno"
            url = f"{self.config['base_url']}/{path}"
            # 요청 헤더 설정
            headers = {
                "content-type": "application/json; charset=utf-8",
                "authorization": f"Bearer {self.token_info['access_token']}",
                "tr_cd": "t0424",
                "tr_cont": "N",
                "tr_cont_key": "",
                "mac_address": ""
            }
            # 요청 바디 설정
            request_body = {
                "t0424InBlock": {
                    "prcgb": "1",
                    # 당일 체결된 매수도 포함해 전략 상태와 대조한다.
                    "chegb": "2",
                    "dangb": "0",
                    "charge": "0",
                    "cts_expcode": ""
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
                payload = response.json()
                response_code = str(payload.get("rsp_cd", "00000"))
                if response_code != "00000":
                    self.logger.error(
                        "%s 현물계좌 보유종목 조회 실패: 응답코드=%s",
                        func_name,
                        response_code,
                    )
                    return None
                # t0424OutBlock1는 Object Array 타입으로 종목의 정보가 담겨 있다.
                response_holdings = payload.get("t0424OutBlock1")
                if not isinstance(response_holdings, list):
                    self.logger.error(
                        "%s 현물계좌 보유종목 조회 응답에 잔고 목록이 없습니다.",
                        func_name,
                    )
                    return None
                holdings = {}
                for holding in response_holdings:
                    raw_ticker = str(holding["expcode"]).strip()
                    ticker = (
                        raw_ticker[1:]
                        if len(raw_ticker) == 7
                        and raw_ticker.startswith("A")
                        and raw_ticker[1:].isdigit()
                        else raw_ticker
                    )
                    holdings[ticker] = {
                        'ticker': ticker,
                        'name': holding["hname"],
                        'marketgb': holding["marketgb"],
                        'price': holding["pamt"],
                        'quantity': holding["janqty"],
                        'sellable_quantity': holding["mdposqt"],
                        'current_price': holding["price"],
                        'evaluation_amount': holding["appamt"],
                        'profit_rate': holding["sunikrt"]
                    }
                self.logger.info("%s 보유종목 조회 완료: %d종목", func_name, len(holdings))
                return holdings
            else:
                self.logger.error(
                    "%s 현물계좌 보유종목 조회 실패: HTTP %s",
                    func_name,
                    response.status_code,
                )
                return None
        except Exception as e:
            self.logger.error(f"{func_name} 현물계좌 보유종목 조회 중 오류 발생: %s", str(e))
            return None

    def check_order_status(self, ticker: str, chegb: str, medosu: str, sortgb: str, ord_no: str) -> dict:
        """
        주식체결/미체결 주문상태 조회
        Args:
            ticker (str): 종목코드
            chegb (str): 체결구분 "0":전체 "1":체결 "2":미체결
            medosu (str): 매매구분 "0":전체 "1":매도 "2":매수
            sortgb (str): 정렬순서 "1":주문번호 역순 "2":주문번호 순
            ord_no (str): 주문번호
        Returns:
            order_status (dict): 주문 상태
                'tqty': response["t0425OutBlock"]["tqty"],
                'tcheqty': response["t0425OutBlock"]["tcheqty"],
                'tordrem': response["t0425OutBlock"]["tordrem"],
                'tmdamt': response["t0425OutBlock"]["tmdamt"],
                'tmsamt': response["t0425OutBlock"]["tmsamt"]
            }

        Request Header
            Element        type   Required Length Description
            content-type   String Y        100    "application/json; charset=utf-8" 컨텐츠타입
            authorization  String Y        1000   Access Token을 설정하기 위한 Request Heaeder Parameter 접근토큰
            tr_cd          String Y        10     "t0425" 거래 CD
            tr_cont        String Y        1      "Y":연속○ "N":연속× 연속 거래 여부
            tr_cont_key    String Y        18     연속일 경우 그전에 내려온 연속키 값 올림
            mac_address    String Y        12     MAC 주소 법인인 경우 필수 세팅
        Request Body
            Element        type   Required Length Description
            t0425InBlock   t0425InBlock Object    아래 속성을 포함하는 t0425InBlock 객체
            -expcode       String Y        12     종목번호
            -chegb         String Y        1      "0":전체 "1":체결 "2":미체결 체결구분
            -medosu        String Y        1      "0":전체 "1":매도 "2":매수 매매구분
            -sortgb        String Y        1      "1":주문번호 역순 "2":주문번호 순 정렬순서
            -cts_ordno     String Y        10     연속조회시 OutBlock의 동일필드 입력 주문번호 
        Response Header
            Element type Required Length Description
            content-type String Y 100 "application/json; charset=utf-8"
            tr_cd String Y 10 "t0425" 거래 CD
            tr_cont String Y 1 "Y":연속○ "N":연속× 연속 거래 여부
            tr_cont_key String Y 18 연속일 경우 그전에 내려온 연속키 값 올림
        Response Body
            Element type Required Length Description
            t0425OutBlock t0425OutBlock Object Y 아래 속성을 포함하는 t0425OutBlock 객체
            -tqty Number Y 18 총주문수량
            -tcheqty Number Y 18 총체결수량
            -tordrem Number Y 18 총미체결수량
            -tamt Number Y 18 총주문금액
            -tmdamt Number Y 18 총매도체결금액
            -tmsamt Number Y 18 총매수체결금액
            -cts_ordno String Y 10 주문번호
            t0425OutBlock1 t0425OutBlock1 Object Array Y 아래 속성을 포함하는 t0425OutBlock1 객체
            -ordno Number Y 10 주문번호
            -expcode String Y 12 종목번호
            -medosu String Y 10 구분
            -qty Number Y 9 주문수량
            -price Number Y 9 주문가격
            -cheqty Number Y 9 체결수량
            -cheprice Number Y 9 체결가격
            -ordrem Number Y 9 미체결잔량
            -cfmqty Number Y 9 확인수량
            -status String Y 10 상태
            -ordgb String Y 20 유형
            -ordtime String Y 8 주문시간
            -price1 Number Y 8 현재가
            -orggb String Y 2 주문구분
        """
        func_name = inspect.currentframe().f_code.co_name
        try:
            # API 엔드포인트 설정
            path = "/stock/accno"
            url = f"{self.config['base_url']}/{path}"
            # 요청 헤더 설정
            headers = {
                "content-type": "application/json; charset=utf-8",
                "authorization": f"Bearer {self.token_info['access_token']}",
                "tr_cd": "t0425",
                "tr_cont": "N",
                "tr_cont_key": "",
                "mac_address": ""
            }
            # 요청 바디 설정
            request_body = {
                "t0425InBlock": {
                    "expcode": ticker,
                    "chegb": chegb,
                    "medosu": medosu,
                    "sortgb": sortgb,
                    # cts_ordno is a continuation cursor, not an order filter.
                    "cts_ordno": ""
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
                response = response.json()
                order_status = {}
                rows = response.get("t0425OutBlock1") or []
                matched = next(
                    (row for row in rows if str(row.get("ordno", "")) == str(ord_no)),
                    None,
                )
                if matched is not None:
                    order_status['ord_no'] = str(matched["ordno"])
                    order_status['ordtime'] = matched["ordtime"]
                    order_status['cheprice'] = matched["cheprice"]
                    order_status['cheqty'] = matched["cheqty"]
                    order_status['ordrem'] = matched["ordrem"]
                    order_status['status'] = matched["status"]
                    order_status['cur_price'] = matched["price1"]
                    order_status['ordgb'] = matched["ordgb"]
                return order_status
            else:
                print(f"{func_name} 주식체결/미체결 주문상태 조회 중 오류 발생 ", response.text)
                self.logger.error(f"{func_name} 주식체결/미체결 주문상태 조회 중 오류 발생 ", response.text)
                raise ValueError(f"{func_name} 주식체결/미체결 주문상태 조회에 실패했습니다.")
        except Exception as e:
            print(f"{func_name} 주식체결/미체결 주문상태 조회 중 오류 발생 ", str(e))
            self.logger.error(f"{func_name} 주식체결/미체결 주문상태 조회 중 오류 발생 ", str(e))
            raise ValueError(f"{func_name} 주식체결/미체결 주문상태 조회에 실패했습니다.") from e


    def get_investor_trade_trends2(self,
                                   shcode: str,
                                   fromdate: str,
                                   todate: str,
                                   volvalgb: str,
                                   msmdgb: str,
                                   nujukgb: str,
                                   marketgb: str) -> dict:
        """
        외국인 및 기관의 종목별 거래현황을 조회한다. (실시간정보 아님)
            - shcode: 종목코드
            - fromdate: 조회시작일자 (YYYYMMDD)
            - todate: 조회종료일자 (YYYYMMDD)
            - volvalgb: 금액수량구분("0":금액, "1":수량, "2":단가)
            - msmdgb: 매수매도구분("0":순매수, "1":매수, "2":매도)
            - nujukgb: 누적구분("0":일간, "1":누적)
            - marketgb: 거래소구분코드("K": KRX, "N": NXT, "U":통합)
        Method:	POST
            Domain:	https://openapi.ls-sec.co.kr:8080
            URL:	/stock/frgr-itt
            Format:	JSON
            Content-Type:	application/json; charset=UTF-8

        Request Header
            Element	한글명	type	Required	Length	Description
            content-type	컨텐츠타입	String	Y	100	LS증권 제공 API를 호출하기 위한 Request Body 데이터 포맷으로 "application/json; charset=utf-8 설정"
            authorization	접근토큰	String	Y	1000	OAuth 토큰이 필요한 API 경우 발급한 Access Token을 설정하기 위한 Request Heaeder Parameter
            tr_cd	거래 CD	String	Y	10	LS증권 거래코드
            tr_cont	연속 거래 여부	String	Y	1	연속거래 여부. Y:연속, N:비연속
            tr_cont_key	연속 거래 Key	String	Y	18	연속일 경우 그전에 내려온 연속키 값 올림
            mac_address	MAC 주소	String	Y	12	법인인 경우 필수 세팅
        Request Body
            Element	한글명	type	Required	Length	Description
            t1702InBlock	t1702InBlock	Object	Y	-	
            -shcode	종목코드	String	Y	6	
            -fromdt	시작일자	String	Y	8	
            -todt	종료일자	String	Y	8	t1702OutBlock1.date <= t1702InBlock.todt
            -volvalgb	금액수량구분(0:금액, 1:수량, 2:단가)	String	Y	1	
            -msmdgb	매수매도구분(0:순매수, 1:매수, 2:매도)	String	Y	1	
            -gubun	누적구분(0:일간, 1:누적)	String	Y	1	
            -exchgubun	거래소구분코드	String	Y	1	(K: KRX, N: NXT, U:통합)
        Response Header
            Element	한글명	type	Required	Length	Description
            content-type	컨텐츠타입	String	Y	100	LS증권 제공 API를 호출하기 위한 Request Body 데이터 포맷으로 "application/json; charset=utf-8 설정"
            tr_cd	거래 CD	String	Y	10	LS증권 거래코드
            tr_cont	연속 거래 여부	String	Y	1	연속거래 여부 (Y:연속, N:비연속)
            tr_cont_key	연속 거래 Key	String	Y	18	연속일 경우 그전에 내려온 연속키 값 올림
        Response Body
            Element	한글명	type	Required	Length	Description
            t1702OutBlock1	t1702OutBlock1	Object Array	Y	-	
            -date	일자	String	Y	8	
            -close	종가	Number	Y	8	
            -sign	전일대비구분	String	Y	1	
            -change	전일대비	Number	Y	8	
            -diff	등락율	Number	Y	6.2	
            -volume	누적거래량	Number	Y	12	
            -tjj0000	사모펀드	Number	Y	12	
            -tjj0001	증권	Number	Y	12	
            -tjj0002	보험	Number	Y	12	
            -tjj0003	투신	Number	Y	12	
            -tjj0004	은행	Number	Y	12	
            -tjj0005	종금	Number	Y	12	
            -tjj0006	기금	Number	Y	12	
            -tjj0007	기타법인	Number	Y	12	
            -tjj0008	개인	Number	Y	12	
            -tjj0009	등록외국인	Number	Y	12	
            -tjj0010	미등록외국인	Number	Y	12	
            -tjj0011	국가외	Number	Y	12	
            -tjj0018	기관	Number	Y	12	
            -tjj0016	외인계(등록+미등록)	Number	Y	12	
            -amt0017	기타계(기타+국가)	Number	Y	12	
            -value	거래대금	Number	Y	12	

        """
        try:
            data = self._request_investor_data("t1702", "/stock/frgr-itt", {
                "shcode": shcode, "fromdt": fromdate, "todt": todate, "volvalgb": volvalgb,
                "msmdgb": msmdgb, "gubun": nujukgb, "exchgubun": marketgb,
            })
            trends = {}
            for item in data["t1702OutBlock1"]:
                day = item["date"]
                if day in trends:
                    raise LSInvestorDataError("duplicate t1702 date")
                trends[day] = {
                    "close": item.get("close"), "sign": item.get("sign"), "change": item.get("change"),
                    "diff": item.get("diff"), "volume": item.get("volume"), "institution": item.get("tjj0018"),
                    "foreign": item.get("tjj0009"), "foreign_total": item.get("tjj0016"),
                    "individual": item.get("tjj0008"), "value": item.get("value"),
                }
            return trends
        except (LSInvestorDataError, KeyError, TypeError) as exc:
            self.logger.warning("t1702 조회 실패 %s (%s)", shcode, type(exc).__name__)
            return {}

    def get_report_daily_bars(self, ticker: str, count: int) -> list[dict]:
        """KRX report prices. A continuation request with an empty cursor skips the newest bar."""
        if not 1 <= count <= 420:
            raise ValueError("invalid daily history length")
        def read_page(limit, cursor=""):
            data = self._request_investor_data("t1305", "/stock/market-data", {
                "shcode": ticker, "dwmcode": 1, "date": cursor, "idx": 0, "cnt": limit, "exchgubun": "K",
            }, continuation=bool(cursor))
            page = data["t1305OutBlock1"]
            if cursor and any(row["date"] >= cursor for row in page):
                raise LSInvestorDataError("overlapping t1305 page")
            bars = []
            seen = set()
            for item in page:
                if item["shcode"].strip() != ticker or item["date"] in seen:
                    raise LSInvestorDataError("invalid t1305 security or duplicate date")
                seen.add(item["date"])
                bars.append({
                    "date": item["date"], "open": item["open"], "high": item["high"], "low": item["low"],
                    "close": item["close"], "volume": item["volume"], "value": item["value"],
                    "market_cap": item["marketcap"], "foreign_investor_volume": item.get("fpvolume"),
                    "institution_volume": item.get("covolume"),
                })
            return bars, (data.get("t1305OutBlock") or {}).get("date")

        latest, cursor = read_page(min(300, count))
        if len(latest) < 300 or len(latest) >= count or not cursor:
            return latest
        try:
            older, _ = read_page(count - len(latest), cursor)
        except (LSInvestorDataError, KeyError, TypeError, AttributeError) as exc:
            raise PartialDailyHistory(latest) from exc
        return latest + older

    def get_daily_foreign_spot(self, start: str, end: str) -> dict:
        """t1665, KRX KOSPI 종합 업종(001)의 일별 외인계 순매수금액."""
        return self._get_daily_index_foreign_spot("001", start, end)

    def get_daily_kospi200_spot(self, start: str, end: str) -> dict:
        """t1665, KRX KOSPI200(101)의 일별 외인계 순매수금액."""
        return self._get_daily_index_foreign_spot("101", start, end)

    def _get_daily_index_foreign_spot(self, upcode: str, start: str, end: str) -> dict:
        return self._request_investor_data("t1665", "/stock/chart", {
            "market": "1", "upcode": upcode, "gubun2": "1", "gubun3": "1",
            "from_date": start, "to_date": end, "exchgubun": "K",
        })

    def get_daily_stock_foreign_spot(self, ticker: str, start: str, end: str) -> dict:
        """t1702, KRX 종목별 외인계(등록+미등록) 일별 순매수금액."""
        return self._request_investor_data("t1702", "/stock/frgr-itt", {
            "shcode": ticker, "fromdt": start, "todt": end, "volvalgb": "0",
            "msmdgb": "0", "gubun": "0", "exchgubun": "K",
        })

    def get_daily_foreign_futures(self, count: int) -> dict:
        """t1664, LS의 정규 선물 시장(3) 일별 외국인 순매수금액."""
        return self._request_investor_data("t1664", "/stock/investor", {
            "mgubun": "3", "vagubun": "2", "bdgubun": "2", "cnt": count,
        })

    def get_daily_kospi200(self, start: str, end: str) -> dict:
        """t8429 KOSPI200 현물 지수(101) 일봉."""
        return self._request_investor_data("t8429", "/indtp/chart", {
            "shcode": "101", "gubun": "2", "qrycnt": 500, "sdate": start,
            "edate": end, "cts_date": "", "comp_yn": "N",
        })

    def _request_investor_data(self, tr_code: str, path: str, inputs: dict, *, continuation=False) -> dict:
        refreshed = False
        retries = 0
        while True:
            token = self.token_info["access_token"]
            if not token:
                raise LSInvestorDataError("LS증권 접근토큰을 발급받지 못했습니다.")
            delay = 1.05 - (time.monotonic() - getattr(self, "_last_investor_request", -1.05))
            if delay > 0:
                time.sleep(delay)
            self._last_investor_request = time.monotonic()
            try:
                response = requests.post(
                    f"{self.config['base_url']}{path}",
                    headers={
                        "content-type": "application/json; charset=utf-8",
                        "authorization": f"Bearer {token}",
                        "tr_cd": tr_code, "tr_cont": "Y" if continuation else "N", "tr_cont_key": "",
                    },
                    json={f"{tr_code}InBlock": inputs}, timeout=10,
                )
            except requests.RequestException:
                error = "네트워크 연결 실패"
            else:
                try:
                    data = response.json()
                except ValueError:
                    data = None
                code = data.get("rsp_cd") if isinstance(data, dict) else None
                status = response.status_code
                if status == 401 or code in ("IGW00121", "IGW00123"):
                    if refreshed:
                        raise LSInvestorDataError("LS증권 토큰 재발급 후에도 인증에 실패했습니다.")
                    self.token_info["access_token"] = None
                    self._issue_access_token()
                    refreshed = True
                    continue
                if status == 429 or code == "IGW00201":
                    error = "호출 한도 초과"
                elif 500 <= status < 600:
                    error = "서버 오류"
                elif status == 403:
                    raise LSInvestorDataError("LS증권 인증 또는 조회 권한이 거부되었습니다.")
                elif status != 200 or code != "00000":
                    raise LSInvestorDataError(f"LS증권 {tr_code} 조회 오류 또는 응답 형식 변경")
                else:
                    if not isinstance(data.get(f"{tr_code}OutBlock1"), list):
                        raise LSInvestorDataError(f"LS증권 {tr_code} 결과 목록이 누락되었습니다.")
                    return data
            if retries == 2:
                raise LSInvestorDataError(f"LS증권 {tr_code} {error}")
            retries += 1
            time.sleep(2 ** (retries - 1))

    def get_investor_trade_trends(self, market: str, qty_amnt: str, time_day: str, cnt: int) -> dict:
        """
        투자자별 매매 (주식, 선물, 옵션) 데이터 조회
            market: "kospi", "kosdaq", "futures", "call_option", "put_option"
            qty_amnt: "qty" : 수량, "amnt" : 금액
            time_day: "time" : 시간별, "day" : 일별
            cnt: 조회 건수
        Method	POST
            Domain: https://openapi.ls-sec.co.kr:8080
            URL: /stock/investor
            Format: JSON
            Content-Type: application/json; charset=UTF-8
            Description: 투자자별 매매 (주식, 선물, 옵션) 데이터 조회
            TR코드: t1664
        Request Header
            Element	한글명	type	Required	Length	Description
            content-type	컨텐츠타입	String	Y	100	"application/json; charset=utf-8"
            authorization	접근토큰	String	Y	1000	Access Token을 설정하기 위한 Request Heaeder Parameter
            tr_cd	거래 CD	String	Y	10	"t2545"
            tr_cont	연속 거래 여부	String	Y	1	"N"
            tr_cont_key	연속 거래 Key	String	Y	18	연속일 경우 그전에 내려온 연속키 값 올림
            mac_address	MAC 주소	String	Y	12	법인인 경우 필수 세팅
        Request Body
            Element         한글명          type	Required	Length	Description
            t1664InBlock    t1664InBlock       Object	Y	-
                - mgubun         시장구분            String	Y	1	1@코스피 2@코스닥 3@선 물 4@콜옵션 5@풋옵션
                - vagubun        금액수량구분        String	Y	1	1:수량 2:금액
                - bdgubun        시간일별구분        String	Y	1	1:시간별 2:일별
                - cnt            조회건수            Object	Y	3
        Response Header
            Element	한글명	type	Required	Length	Description
            content-type	컨텐츠타입	String	Y	100	"application/json; charset=utf-8 설정"
            tr_cd	거래 CD	String	Y	10	LS증권 거래코드
            tr_cont	연속 거래 여부	String	Y	1	연속거래 여부 "Y":연속 "N":연속아님
            tr_cont_key	연속 거래 Key	String	Y	18	연속일 경우 그전에 내려온 연속키 값 올림
        Response Body
            Element	한글명	type	Required	Length	Description
            t1664OutBlock1	t1664OutBlock1	Object Array	Y	-	
                - dt	일자시간	String	Y	8	
                - tjj08	개인순매수	Number	Y	12	
                - tjj17	외국인순매수	Number	Y	12	
                - tjj18	기관순매수	Number	Y	12	
                - cha	차익순매수	Number	Y	12	
                - bicha	비차익순매수	Number	Y	12	
                - totcha	종합순매수	Number	Y	12	
                - basis	베이시스	Number	Y	6.2	
        Returns:
            investor_trade_trends (dict):
                '20210803': {
                    'individual_net_buy': 123456789,
                    'foreign_net_buy': 123456789,
                    'institution_net_buy': 123456789,
                    'profit_net_buy': 123456789,
                    'non_profit_net_buy': 123456789,
                    'total_net_buy': 123456789,
                    'basis': 123456.78
                },
                ...
        """
        try:
            func_name = inspect.currentframe().f_code.co_name
            # API 엔드포인트 설정
            path = "/stock/investor"
            url = f"{self.config['base_url']}/{path}"
            # 요청 헤더 설정
            headers = {
                "content-type": "application/json; charset=utf-8",
                "authorization": f"Bearer {self.token_info['access_token']}",
                "tr_cd": "t1664",
                "tr_cont": "N",
                "tr_cont_key": "",
                "mac_address": ""
            }
            # 요청 바디 설정
            mgubun = None
            if market == "kospi":
                mgubun = "1"
            elif market == "kosdaq":
                mgubun = "2"
            elif market == "futures":
                mgubun = "3"
            elif market == "call_option":
                mgubun = "4"
            elif market == "put_option":
                mgubun = "5"
            else:
                print(f"{func_name} 시장구분 오류: {market}")
                self.logger.error(f"{func_name} 시장구분 오류: {market}")
                return {}
            vagubun = "1" if qty_amnt == "qty" else "2"
            bdgubun = "1" if time_day == "time" else "2"
            request_body = {
                "t1664InBlock": {
                    "mgubun": mgubun,    # 1@코스피 2@코스닥 3@선 물 4@콜옵션 5@풋옵션
                    "vagubun": vagubun,  # "1":수량 "2":금액
                    "bdgubun": bdgubun,  # "1":시간별 "2":일별
                    "cnt": cnt 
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
                response = response.json()
                investor_trade_trends = {}
                for trend in response["t1664OutBlock1"]:
                    investor_trade_trends[trend["dt"]] = {
                        "individual_net_buy": trend["tjj08"],
                        "foreign_net_buy": trend["tjj17"],
                        "institution_net_buy": trend["tjj18"],
                        "profit_net_buy": trend["cha"],
                        "non_profit_net_buy": trend["bicha"],
                        "total_net_buy": trend["totcha"],
                        "basis": trend["basis"]
                    }
                return investor_trade_trends
            else:
                print(f"{func_name} 투자자별 매매 (주식, 선물, 옵션) 데이터 조회 중 오류 발생 ", response.text)
                self.logger.error(f"{func_name} 투자자별 매매 (주식, 선물, 옵션) 데이터 조회 중 오류 발생 ", response.text)
                return {}
        except Exception as e:
            self.logger.error(f"{func_name} 투자자별 매매 (주식, 선물, 옵션) 데이터 조회 중 오류 발생: %s", str(e))
            return {}

    def get_account_balance(self):
        """
        현물계좌 예수금 및 주문가능 금액 조회
        Method: POST
        Domain: https://openapi.ls-sec.co.kr:8080
        URL: /stock/accno
        Format: JSON
        Content-Type: application/json; charset=UTF-8
        Description: 계좌별 거래내역 및 잔고 등 계좌에 관련된 서비스를 확인할 수 있습니다.

        Request Header
            Element      type Required Length Description
            content-type String Y 100 "application/json; charset=utf-8"
            authorization String Y 1000 Access Token을 설정하기 위한 Request Heaeder Parameter
            tr_cd         String Y 10 LS증권 거래코드
            tr_cont         String Y 1 연속거래 여부 Y:연속, N:연속아님
            tr_cont_key     String Y 18 연속일 경우 그전에 내려온 연속키 값 올림
            mac_address     String Y 12 법인인 경우 필수 세팅
        RequestBody
            Element             type Required Length Description
            CSPAQ12200InBlock1 Object Y         -     아래 속성을 포함하는 CSPAQ12200InBlock1 객체
            -BalCreTp         String Y         1     잔고생성구분
        Response Header
            Element         type Required Length Description
            content-type String Y         100     "application/json; charset=utf-8"
            tr_cd         String Y         10     LS증권 거래코드
            tr_cont         String Y         1     연속거래 여부 Y:연속, N:연속아님
            tr_cont_key     String Y         18     연속일 경우 그전에 내려온 연속키 값 올림
        Response Body
            Element         type Required Length Description
            CSPAQ12200OutBlock1 Object Y -         아래 속성을 포함하는 CSPAQ12200OutBlock1 객체
            -RecCnt         Number    Y     5     레코드갯수
            -AcntNo         String    Y     20     계좌번호
            -Pwd         String    Y     8     비밀번호
            -BalCreTp     String    Y     1     잔고생성구분
            CSPAQ12200OutBlock2 Object Y     -     아래 속성을 포함하는 CSPAQ12200OutBlock2 객체
            -RecCnt         Number    Y     5     레코드갯수
            -MnyOrdAbleAmt Number    Y     16     현금주문가능금액
            -MnyoutAbleAmt Number    Y     16     출금가능금액
            -BalEvalAmt     Number    Y     16     잔고평가금액
            -PnlRat         Number    Y     18.6    손익율
            -InvstOrgAmt    Number    Y     20     투자원금
            -InvstPlAmt     Number    Y     16     투자손익액
            -Dps         Number    Y     16     예수금
        """
        try:
            func_name = inspect.currentframe().f_code.co_name
            # API 엔드포인트 설정
            path = "/stock/accno"
            url = f"{self.config['base_url']}/{path}"
            # 요청 헤더 설정
            headers = {
                "content-type": "application/json; charset=utf-8",
                "authorization": f"Bearer {self.token_info['access_token']}",
                "tr_cd": "CSPAQ12200",
                "tr_cont": "N",
                "tr_cont_key": ""
            }
            # 요청 바디 설정
            request_body = {
                "CSPAQ12200InBlock1": {
                    "BalCreTp": "0"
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
                account_balance = {
                    "account_number": data['CSPAQ12200OutBlock1']['AcntNo'],
                    "ord_able_amount": data['CSPAQ12200OutBlock2']['MnyOrdAbleAmt'],
                    "out_able_amount": data['CSPAQ12200OutBlock2']['MnyoutAbleAmt'],
                    "org_invest_amount": data['CSPAQ12200OutBlock2']['InvstOrgAmt'],
                    "invest_profit_amount": data['CSPAQ12200OutBlock2']['InvstPlAmt'],
                    "bal_eval_amount": data['CSPAQ12200OutBlock2']['BalEvalAmt'],
                    "d2_dsp_amount": data['CSPAQ12200OutBlock2']['D2Dps'],
                    "invest_profit_rate": data['CSPAQ12200OutBlock2']['PnlRat']
                }
                return account_balance
            else:
                self.logger.error(f"{func_name} 현물계좌 예수금 및 주문가능 금액 조회 중 오류 발생: %s", response.text)
                raise ValueError(f"{func_name} 현물계좌 예수금 및 주문가능 금액 조회에 실패했습니다.")
        except Exception as e:
            self.logger.error(f"{func_name} 현물계좌 예수금 및 주문가능 금액 조회 중 오류 발생: %s", str(e))
            raise ValueError(f"{func_name} 현물계좌 예수금 및 주문가능 금액 조회에 실패했습니다.") from e

    def get_current_stock_data(self, symbol: str) -> dict[str, (str, float)]:
        """
        Current stock price data
        Args:
            symbol (str): 종목 코드 (예: '005930' for 삼성전자)
        Request Body
            ELEMENT           TYPE         LENGTH   DESCRIPTION
            t1102InBlock   Object        -
            - shcode       String     6       Symbol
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
            func_name = inspect.currentframe().f_code.co_name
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
                else:
                    print(f"{func_name} 응답 데이터에 't1102OutBlock'이 없습니다: {response.text}")
                    self.logger.error(f"{func_name} 응답 데이터에 't1102OutBlock'이 없습니다: {response.text}")
            else:
                print(f"{func_name} ERROR API 응답 오류: {response.status_code} - {response.text}")
                self.logger.error(f"{func_name} API 응답 오류: {response.status_code} - {response.text}")
        except Exception as e:
            print(f"{func_name} 오늘 주가 데이터 조회 중 오류 발생: {e}")
            self.logger.error(f"{func_name} 오늘 주가 데이터 조회 중 오류 발생: {e}")
        return {}







    def get_historical_stock_data(self, ticker: str, name: str, cnt: int) -> dict[str, (str, float)]:
        """
        지난 5년 동안의 주가 데이터를 DB에 저장하는 메서드
        Args:
            ticker (str): 종목 코드 (예: '005930' for 삼성전자)
            name (str): 종목 이름
            cnt (int): 조회 개수 (1년은 약 245일)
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
            tr_cont_key     String  18      연속일 경우 그전에 내려온 연속키 값 올림 (연속 거래 Key)
        Response Body
            ELEMENT          TYPE    LENGTH  DESCRIPTION
            t1305OutBlock    Object    -       아래 ELEMENT(cnt, date, idx)를 포함한 객체
            - cnt            Number   4
            - date           String   8
            - idx            Number   4
            t1305OutBlock1  Object Array    - 아래 ELEMENT를 포함한 객체 배열 
            - shcode         String   6       종목코드
            - date           String   8       일자
            - open           Number   8       시가
            - high           Number   8       고가
            - low            Number   8       저가
            - close          Number   8       종가
            - sign           String   1       전일대비 구분
            - diff           Number   6.2     등락율
            - diff_vol       Number   10.2    거래량 증가율
            - volume         Number   12   누적거래량(단위:주)
            - value          Number   12   누적거래대금 (단위:백만)
            - fpvolume       Number   12   외국인순매수량(단위:주)
            - covolume       Number   12   기관순매수량(단위:주)
            - ppvolume       Number   12   개인순매수량 (단위:주)
            - marketcap      Number   12   시가총액(단위:백만)
        """
        func_name = inspect.currentframe().f_code.co_name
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
            date = ""
            total_years = 1
            if cnt == 0:
                total_years = 7
                cnt = 245
            
            request_body = {
                "t1305InBlock": {
                    "shcode": ticker,     # 종목코드
                    "dwmcode": 1,         # 1:일단위
                    "date": date,         # 처음 조회시는 space
                    "idx": 0,             # 사용안함
                    "cnt": cnt            # 조회 일수
                }
            }

            all_data = []
            for _ in range(total_years):
                time.sleep(1)
                # POST 요청 전송 (최대 3회 재시도)
                max_retries = 3
                response = None
                for attempt in range(max_retries):
                    try:
                        response = requests.post(
                            url=url,
                            headers=headers,
                            json=request_body,
                            timeout=15
                        )
                        if response.status_code == 200:
                            break
                        else:
                            print(f"\n[{ticker} {name}] API 응답 오류 (상태코드: {response.status_code}), {attempt+1}/{max_retries} 재시도 중...")
                            time.sleep(2 * (attempt + 1))
                    except requests.exceptions.RequestException as req_err:
                        if attempt == max_retries - 1:
                            raise req_err
                        print(f"\n[{ticker} {name}] 네트워크 오류 발생 ({str(req_err)}), {attempt+1}/{max_retries} 재시도 중...")
                        time.sleep(2 * (attempt + 1))

                # 응답 처리
                if response is not None and response.status_code == 200:
                    data = response.json()
                    if 't1305OutBlock' not in data:
                        print(f"{func_name} 't1305OutBlock' not in response data: {data}")
                        self.logger.warning(f"{func_name} 't1305OutBlock' not in response data: {data}")
                        break  # 더 이상 진행할 수 없으므로 루프를 중단합니다.
                    next_date = data['t1305OutBlock'].get('date')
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
                    if next_date:
                        request_body["t1305InBlock"]["date"] = next_date
                    else:
                        # next_date가 없으면 더 이상 조회할 데이터가 없는 것이므로 중단합니다.
                        break
                else:
                    status = response.status_code if response is not None else "Unknown"
                    text = response.text if response is not None else "No response"
                    raise ValueError(f"API 응답 오류 (상태코드: {status}): {text}")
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
            self.logger.error(f"{func_name} 주가 데이터 조회 중 오류 발생: %s", str(e))
            raise ValueError(f"{func_name} 주가 데이터 조회에 실패했습니다.") from e

    ##########################################################
    # PRIVATE METHODS
    ##########################################################

    def _issue_access_token(self) -> str:
        """
        접근 토큰을 발급받는 메서드
        Returns:
            str: 접근 토큰
        """
        func_name = inspect.currentframe().f_code.co_name
        try:
            # OAuth 토큰 발급 엔드포인트
            path = "oauth2/token"
            url = f"{self.config['base_url']}/{path}"
            # 요청 헤더와 파라미터 설정
            headers = {
                "content-type": "application/x-www-form-urlencoded"
            }
            form = {
                "grant_type": "client_credentials",
                "appkey": self.config['app_key'],
                "appsecretkey": self.config['app_secret'],
                "scope": "oob"
            }
            # POST 요청 전송
            response = requests.post(
                url=url,
                headers=headers,
                data=form,
                timeout=10  # 타임아웃 설정 추가
            )
            # 응답 처리
            if response.status_code == 200:
                def print_data(data):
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
                print_data(data)
                self.logger.info(f"{func_name} 토큰이 성공적으로 발급되었습니다.")
            else:
                print(f"LS증권 토큰 발급 실패 (HTTP {response.status_code})")
                self.logger.error("%s 토큰 발급 실패 (HTTP %s)", func_name, response.status_code)
        except Exception as e:
            self.logger.error("%s 토큰 발급 중 오류 발생: %s", func_name, type(e).__name__)
            print("LS증권 토큰 발급 응답을 받거나 처리하지 못했습니다.")


####################################################################################
# MAIN
####################################################################################
    def create_stock_database(self, cnt: int):
        db = StockDB()
        ls_security_openapi = LSSecurityOpenAPI()
        screener = StockScreener()

        kospi_tickers = screener.get_kospi200_tickers()
        #kosdaq_tickers = screener.get_kosdaq150_tickers()
        kosdaq_tickers = screener.get_kosdaq_over_400B_ticker()
        failed_tickers = []
        for (ticker, name) in all_tickers:
            print(f"{ticker} - {name}")
            try:
                price_data = ls_security_openapi.get_historical_stock_data(ticker, name, cnt)
                db.store_stock_data(price_data)
            except Exception as e:
                print(f"❌ {ticker} - {name} 주가 데이터 수집 오류 발생: {e}")
                failed_tickers.append((ticker, name, str(e)))
        db.close()
        if failed_tickers:
            print(f"\n⚠️ 데이터 수집 실패 종목 ({len(failed_tickers)}개):")
            for ticker, name, err in failed_tickers:
                print(f" - {ticker} ({name}): {err}")
