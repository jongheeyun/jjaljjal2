"""Portfolio-level drawdown controls shared by Strategy 2 executors."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import List, Optional

from quant.strategy2_position import ExitReason


@dataclass(frozen=True)
class CooldownPeriod:
    triggered_at: datetime
    resume_at: datetime


@dataclass
class Strategy2RiskControl:
    """Pause new entries after a configured streak of initial-stop exits."""

    stop_loss_streak_limit: int = 3
    cooldown_calendar_days: int = 7
    consecutive_stop_losses: int = 0
    cooldown_until: Optional[datetime] = None
    cooldown_periods: List[CooldownPeriod] = field(default_factory=list)

    def __post_init__(self):
        if self.stop_loss_streak_limit <= 0:
            raise ValueError("stop_loss_streak_limit must be positive")
        if self.cooldown_calendar_days <= 0:
            raise ValueError("cooldown_calendar_days must be positive")

    def can_open_new_position(self, at: datetime) -> bool:
        """Return whether a new buy is allowed at ``at``."""
        return self.cooldown_until is None or at >= self.cooldown_until

    def record_completed_exit(self, reason: ExitReason, at: datetime) -> bool:
        """Record one completed position and return True when a pause starts.

        Only ``INITIAL_STOP`` is a stop-loss for the streak. A breakeven stop,
        moving-average exit, or end-of-test liquidation breaks the streak.
        Exits from positions already open when a pause starts do not extend it.
        """
        if not self.can_open_new_position(at):
            return False

        if reason != ExitReason.INITIAL_STOP:
            self.consecutive_stop_losses = 0
            return False

        self.consecutive_stop_losses += 1
        if self.consecutive_stop_losses < self.stop_loss_streak_limit:
            return False

        resume_at = at + timedelta(days=self.cooldown_calendar_days)
        self.cooldown_until = resume_at
        self.cooldown_periods.append(
            CooldownPeriod(triggered_at=at, resume_at=resume_at)
        )
        self.consecutive_stop_losses = 0
        return True
