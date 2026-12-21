import math
import re
from dataclasses import asdict, dataclass, replace
from typing import Any, Dict, List, Optional, Tuple


# A quota sample older than this is shown as stale.
MAX_AGE_SECONDS = 180

# Model-specific Claude windows may be introduced without a client release.
STANDARD_WINDOWS = ("five_hour", "seven_day")
WINDOW_KEY = re.compile(r"(?:five_hour|seven_day)(?:_[a-z0-9_]{1,40})?")


def window_keys(keys):
    additional = sorted(key for key in keys if key not in STANDARD_WINDOWS and WINDOW_KEY.fullmatch(key))
    return (*STANDARD_WINDOWS, *additional)


@dataclass(frozen=True)
class UsageWindow:
    """A named usage window reported by a provider."""

    key: str
    percentage: float
    resets_at: Optional[float] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", str(self.key))
        object.__setattr__(
            self,
            "percentage",
            max(0.0, min(float(self.percentage), 100.0)),
        )


@dataclass(frozen=True)
class MonthlyUsage:
    """Optional monthly usage budget reported alongside rolling windows."""

    enabled: bool
    percentage: Optional[float] = None
    used_amount: Optional[float] = None
    limit_amount: Optional[float] = None
    currency: str = ""
    decimal_places: int = 0

    def __post_init__(self) -> None:
        if self.percentage is not None:
            object.__setattr__(
                self,
                "percentage",
                max(0.0, min(float(self.percentage), 100.0)),
            )


@dataclass(frozen=True)
class Usage:
    percentage: Optional[float]
    used_amount: Optional[float] = None
    limit_amount: Optional[float] = None
    amount_kind: Optional[str] = None
    unit: str = ""
    currency: str = ""
    decimal_places: int = 0
    windows: Tuple[UsageWindow, ...] = ()
    monthly: Optional[MonthlyUsage] = None
    resets_at: Optional[float] = None

    def __post_init__(self) -> None:
        if self.percentage is not None:
            object.__setattr__(self, "percentage", max(0.0, min(float(self.percentage), 100.0)))
        elif self.used_amount is None:
            raise ValueError("Usage needs a percentage or an amount")

    def active_at(self, now: float) -> Optional["Usage"]:
        """Drop expired status line windows without refreshing the observation time."""
        if self.resets_at is not None and self.resets_at <= now:
            return None
        windows = tuple(w for w in self.windows if w.resets_at is None or w.resets_at > now)
        if windows == self.windows:
            return self
        if not windows:
            return None
        return replace(self, windows=windows, percentage=max(w.percentage for w in windows))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "Usage":
        return cls(
            percentage=_optional_float(value["percentage"]),
            used_amount=_optional_float(value.get("used_amount")),
            limit_amount=_optional_float(value.get("limit_amount")),
            amount_kind=value.get("amount_kind"),
            unit=str(value.get("unit") or ""),
            currency=str(value.get("currency") or ""),
            decimal_places=int(value.get("decimal_places") or 0),
            windows=_usage_windows(value.get("windows")),
            monthly=_monthly_usage(value.get("monthly")),
            resets_at=number(value.get("resets_at")),
        )


@dataclass(frozen=True)
class HistoryData:
    today: float
    last_hour: float
    daily: List[float]
    days_with_samples: List[bool]


def number(value: Any) -> Optional[float]:
    try:
        result = float(value)
        return result if math.isfinite(result) and not isinstance(value, bool) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _optional_float(value: Any) -> Optional[float]:
    return None if value is None else float(value)


def _usage_windows(value: Any) -> Tuple[UsageWindow, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    windows = []
    for item in value:
        if not isinstance(item, dict):
            continue
        key = item.get("key")
        percentage = number(item.get("percentage"))
        if not isinstance(key, str) or not key or percentage is None:
            continue
        windows.append(UsageWindow(key, percentage, number(item.get("resets_at"))))
    return tuple(windows)


def _monthly_usage(value: Any) -> Optional[MonthlyUsage]:
    if not isinstance(value, dict) or not isinstance(value.get("enabled"), bool):
        return None
    return MonthlyUsage(
        enabled=value["enabled"],
        percentage=number(value.get("percentage")),
        used_amount=number(value.get("used_amount")),
        limit_amount=number(value.get("limit_amount")),
        currency=str(value.get("currency") or ""),
        decimal_places=int(number(value.get("decimal_places")) or 0),
    )
