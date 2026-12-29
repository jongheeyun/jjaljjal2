"""Validated config.ini settings shared by Strategy 4 entry points."""

from __future__ import annotations

import configparser
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

from quant.strategy4 import Strategy4Config
from quant.strategy4_backtesting import Strategy4BacktestConfig

STRATEGY4_SECTION = "strategy4"


@dataclass(frozen=True)
class Strategy4Settings:
    """Bundle of validated Strategy 4 rules, backtest costs, and live caps."""

    strategy_config: Strategy4Config = Strategy4Config()
    backtest_config: Strategy4BacktestConfig = Strategy4BacktestConfig()
    buy_enabled: bool = True
    max_investment_amount: Optional[float] = None

    def __post_init__(self):
        if self.max_investment_amount is not None and self.max_investment_amount <= 0:
            raise ValueError("max_investment_amount must be positive when set")


def load_strategy4_settings(
    config_path: str | Path = "config.ini",
    require_section: bool = False,
) -> Strategy4Settings:
    """Read optional Strategy 4 overrides from ``config.ini``.

    When ``require_section`` is False (default), missing ``config.ini`` or a
    missing ``[strategy4]`` section safely falls back to the validated U5
    defaults.  Whenever ``[strategy4]`` is present, invalid values fail fast.
    """
    path = Path(config_path)
    parser = configparser.ConfigParser()
    if not parser.read(path, encoding="utf-8"):
        if require_section:
            raise FileNotFoundError(f"전략4 설정 파일을 찾을 수 없습니다: {path}")
        return Strategy4Settings()
    if not parser.has_section(STRATEGY4_SECTION):
        if require_section:
            raise ValueError(f"{path}에 [{STRATEGY4_SECTION}] 섹션이 없습니다.")
        return Strategy4Settings()

    section = parser[STRATEGY4_SECTION]
    strategy_updates = {}
    float_fields = (
        "unit_pct",
        "stop_loss_pct",
        "min_avg_trading_value",
        "min_volatility_floor",
        "min_short_return",
    )
    int_fields = (
        "market_units_bull",
        "market_units_bear",
        "min_perf_units",
        "max_perf_units",
        "initial_perf_units",
        "hold_rank_buffer",
        "rebalance_interval_days",
        "daily_ma_window",
        "weekly_ma_window",
        "short_return_window",
        "long_return_window",
        "volatility_window",
    )

    try:
        for key in float_fields:
            if section.get(key, "").strip():
                strategy_updates[key] = section.getfloat(key)
        for key in int_fields:
            if section.get(key, "").strip():
                strategy_updates[key] = section.getint(key)
        if section.get("max_positions", "").strip():
            raw_max_pos = section.getint("max_positions")
            if raw_max_pos < 0:
                raise ValueError("max_positions cannot be negative")
            strategy_updates["max_positions"] = raw_max_pos if raw_max_pos > 0 else None
        if section.get("trim_excess_on_rebal", "").strip():
            strategy_updates["trim_excess_on_rebal"] = section.getboolean(
                "trim_excess_on_rebal"
            )
        buy_enabled = (
            section.getboolean("buy_enabled")
            if section.get("buy_enabled", "").strip()
            else True
        )
        max_investment_amount: Optional[float] = None
        if section.get("max_investment_amount", "").strip():
            raw_cap = section.getfloat("max_investment_amount")
            if raw_cap < 0:
                raise ValueError("max_investment_amount cannot be negative")
            max_investment_amount = raw_cap if raw_cap > 0 else None
        backtest_updates = {}
        if section.get("initial_capital", "").strip():
            backtest_updates["initial_capital"] = section.getfloat("initial_capital")
    except ValueError as exc:
        raise ValueError(
            f"[{STRATEGY4_SECTION}] 설정값 형식이 올바르지 않습니다."
        ) from exc

    return Strategy4Settings(
        strategy_config=replace(Strategy4Config(), **strategy_updates),
        backtest_config=replace(Strategy4BacktestConfig(), **backtest_updates),
        buy_enabled=buy_enabled,
        max_investment_amount=max_investment_amount,
    )
