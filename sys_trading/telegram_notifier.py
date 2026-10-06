"""
telegram_notifier.py 모듈은 텔레그램 API를 이용한 메시지, 이미지, 문서 전송 기능을 담당합니다.
긴 메시지의 자동 분할 및 네트워크 에러 발생 시 지수 백오프 기반의 재시도 메커니즘을 포함합니다.
"""

import asyncio
import os
import logging
from telegram import Bot
from telegram.request import HTTPXRequest
import logging_config


class TelegramNotifier:
    """텔레그램 알림 전송 클래스"""
    def __init__(self, token: str, chat_id: str):
        """
        초기화 메서드
        Args:
            token (str): 텔레그램 봇 토큰
            chat_id (str): 대상 텔레그램 챗 ID
        """
        self.chat_id = chat_id
        self.logger = logging_config.get_logger("jjaljjal2")

        # HTTPXRequest 설정으로 타임아웃 및 커넥션 풀 강건화
        request = HTTPXRequest(
            connection_pool_size=8,
            read_timeout=30,
            write_timeout=30,
            connect_timeout=30
        )
        self.t_bot = Bot(token=token, request=request)

    async def send_message(self, message: str):
        """
        텔레그램 메시지 전송 (재시도 로직 및 긴 메시지 분할 포함)
        Args:
            message (str): 전송할 텍스트 메시지
        """
        max_length = 4090
        messages = []

        if len(message) > max_length:
            for i in range(0, len(message), max_length):
                messages.append(message[i:i + max_length])
        else:
            messages.append(message)

        for msg in messages:
            max_retries = 3
            for attempt in range(max_retries):
                try:
                    await self.t_bot.send_message(
                        chat_id=self.chat_id, 
                        text=msg,
                        read_timeout=30,
                        write_timeout=30,
                        connect_timeout=30
                    )
                    break 
                except Exception as e:
                    if attempt < max_retries - 1:
                        print(f"메시지 전송 실패 (시도 {attempt + 1}/{max_retries}): {str(e)}")
                        await asyncio.sleep(2 ** attempt)  # 지수 백오프
                    else:
                        print(f"메시지 전송 최종 실패: {str(e)}")
                        return

    async def send_image(self, image_path: str):
        """
        텔레그램 이미지 전송 (재시도 로직 및 최적화 포함)
        Args:
            image_path (str): 전송할 이미지 파일의 절대/상대 경로
        """
        if not os.path.exists(image_path):
            print(f"이미지 파일이 존재하지 않습니다: {image_path}")
            return
            
        max_retries = 3
        for attempt in range(max_retries):
            try:
                file_size = os.path.getsize(image_path)
                print(f"이미지 전송 시도 {attempt + 1}/{max_retries}: {image_path} ({file_size/1024:.1f}KB)")
                
                # 큰 파일의 경우 더 긴 timeout 설정
                timeout_seconds = 60 if file_size > 1024*1024 else 30  # 1MB 이상이면 60초
                
                with open(image_path, 'rb') as photo_file:
                    await self.t_bot.send_photo(
                        chat_id=self.chat_id, 
                        photo=photo_file,
                        read_timeout=timeout_seconds,
                        write_timeout=timeout_seconds,
                        connect_timeout=30
                    )
                print(f"✅ 이미지 전송 성공: {image_path}")
                return
                
            except Exception as e:
                if attempt < max_retries - 1:
                    wait_time = 2 ** attempt  # 지수 백오프: 2초, 4초, 8초
                    print(f"❌ 이미지 전송 실패 (시도 {attempt + 1}/{max_retries}): {str(e)}")
                    print(f"⏳ {wait_time}초 후 재시도...")
                    await asyncio.sleep(wait_time)
                else:
                    print(f"💥 이미지 전송 최종 실패: {str(e)}")
                    return

    async def send_document(self, file_path: str, *, event_callback=None) -> bool:
        """
        텔레그램 파일 전송. 업로드 성공 시 True, 최종 실패 시 False를 반환한다.
        Args:
            file_path (str): 전송할 파일의 절대/상대 경로
        """
        def emit(event, **fields):
            if event_callback is not None:
                try:
                    event_callback(event, **fields)
                except Exception:
                    # Diagnostics must never turn an acknowledged upload into
                    # a failed attempt and trigger duplicate document delivery.
                    print("문서 전송 진단 로그 기록 실패")

        if not os.path.exists(file_path):
            print(f"파일이 존재하지 않습니다: {file_path}")
            emit('document_failed', reason='file_missing')
            return False
            
        max_retries = 3
        for attempt in range(max_retries):
            emit('document_attempt', attempt=attempt + 1)
            try:
                file_size = os.path.getsize(file_path)
                print(f"파일 전송 시도 {attempt + 1}/{max_retries}: {file_path} ({file_size/1024:.1f}KB)")
                
                timeout_seconds = 60 if file_size > 1024*1024 else 30
                
                with open(file_path, 'rb') as doc_file:
                    await self.t_bot.send_document(
                        chat_id=self.chat_id, 
                        document=doc_file,
                        read_timeout=timeout_seconds,
                        write_timeout=timeout_seconds,
                        connect_timeout=30
                    )
                print(f"✅ 파일 전송 성공: {file_path}")
                emit('document_uploaded', attempt=attempt + 1)
                return True
            except Exception as e:
                emit('document_attempt_failed', attempt=attempt + 1, error_type=type(e).__name__)
                if attempt < max_retries - 1:
                    wait_time = 2 ** attempt
                    print(f"❌ 파일 전송 실패 (시도 {attempt + 1}/{max_retries}): {type(e).__name__}")
                    emit('document_retry_scheduled', wait_seconds=wait_time, next_attempt=attempt + 2)
                    await asyncio.sleep(wait_time)
                else:
                    print(f"💥 파일 전송 최종 실패: {type(e).__name__}")
                    emit('document_failed', reason='retries_exhausted', error_type=type(e).__name__)
                    return False
