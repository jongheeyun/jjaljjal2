"""Validated config.ini settings shared by Strategy 2 app entry points."""

from __future__ import annotations

import configparser
from dataclasses import replace
from pathlib import Path

from quant.strategy2_backtesting import BacktestConfig


STRATEGY2_SECTION = "strategy2"


def load_strategy2_portfolio_config(
    config_path: str | Path = "config.ini",
) -> BacktestConfig:
    """Read Strategy 2 portfolio sizing values from ``config.ini``.

    All other backtest/live cost and cooldown settings retain BacktestConfig's
    tested defaults.  Invalid or missing user-editable sizing values fail fast so
    a live session cannot silently trade with unexpected limits.
    """
    path = Path(config_path)
    parser = configparser.ConfigParser()
    if not parser.read(path, encoding="utf-8"):
        raise FileNotFoundError(f"전략2 설정 파일을 찾을 수 없습니다: {path}")
    if not parser.has_section(STRATEGY2_SECTION):
        raise ValueError(
            f"{path}에 [{STRATEGY2_SECTION}] 섹션이 없습니다."
        )

    section = parser[STRATEGY2_SECTION]
    required_keys = (
        "max_positions",
        "max_position_pct",
        "risk_per_trade",
        "reduced_entry_budget_multiplier",
    )
    missing = [key for key in required_keys if not section.get(key, "").strip()]
    if missing:
        raise ValueError(
            f"[{STRATEGY2_SECTION}] 필수 설정이 없습니다: {', '.join(missing)}"
        )

    try:
        values = {
            "max_positions": section.getint("max_positions"),
            "max_position_pct": section.getfloat("max_position_pct"),
            "risk_per_trade": section.getfloat("risk_per_trade"),
            "reduced_entry_budget_multiplier": section.getfloat(
                "reduced_entry_budget_multiplier"
            ),
        }
    except ValueError as exc:
        raise ValueError(
            f"[{STRATEGY2_SECTION}] 설정값은 올바른 숫자여야 합니다."
        ) from exc

    # BacktestConfig.__post_init__ remains the single validation source for
    # positive counts and valid percentage ranges.
    return replace(BacktestConfig(), **values)
