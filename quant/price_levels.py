"""실전과 백테스트에서 동일한 등락률 기준가를 사용한다."""

import math
from decimal import Decimal


def price_at_return(entry_price: float, rate: float) -> float:
    """등락률을 십진수로 적용한 뒤 기존 시세·상태 파일의 float 형식으로 반환한다."""
    return float(Decimal(str(entry_price)) * (1 + Decimal(str(rate))))


def restore_price_level(entry_price: float, saved_price: float, configured_rate: float) -> float:
    """저장값이 이전 계산식으로 정확히 재현되는 경우에만 오차를 보정한다."""
    if not (math.isfinite(entry_price) and math.isfinite(saved_price) and entry_price > 0):
        raise ValueError("Invalid saved entry or threshold price")
    if saved_price == entry_price * (1.0 + configured_rate):
        return price_at_return(entry_price, configured_rate)

    # 구버전은 진입 당시의 비율을 저장하지 않았다. 설정이 바뀐 경우에는
    # 0.01%p 단위로 이전 비율 후보를 구하고, 원래 산식과 일치할 때만 사용한다.
    prior_rate = round(saved_price / entry_price - 1.0, 4)
    if saved_price == entry_price * (1.0 + prior_rate):
        return price_at_return(entry_price, prior_rate)
    return saved_price


def valid_quote_price(value: object) -> float:
    """손절 감시에서 사용할 수 없는 현재가는 기존 결측값인 0으로 반환한다."""
    if isinstance(value, bool):
        return 0.0
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return price if math.isfinite(price) and price > 0 else 0.0
