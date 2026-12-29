"""The settings of the capacity market (``capacityMarketConfig``). A file of its own: the chain reads them before any network is built."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

OPTION_KEY = "capacityMarketConfig"
#: Run option the submit hook fills in: the highest load of the run window (MW), on the workbook's own snapshots.
PEAK_KEY = "capacityMarketPeakMw"
#: Column on the component sheets: capacity credit of one unit, 0 to 1. It goes before the credit of the carrier.
CREDIT_COLUMN = "capacity_credit"
CLEARING, FIXED = MODES = ("clearing", "fixed")
PEAK, MW, TARGET = REQUIREMENTS = ("peak", "mw", "target")


@dataclass(frozen=True)
class Config:
    """The settings of a run.

    Attributes:
        mode: ``clearing``: a requirement that all credited capacity meets, and its price. ``fixed``: a stated payment, no requirement.
        requirement: ``peak`` (load times 1 + margin), ``mw``, or ``target`` (what the reliability target of the chain asks for, with PASA's credits).
        margin: over the highest load (share).
        requirement_mw: MW of credited capacity.
        shortfall_price: what missing capacity costs (currency per MW and year); ``None`` = none may be missing.
        payment: per credited MW and year (currency).
        credits: capacity credit by carrier, 0 to 1.
    """

    enabled: bool = False
    mode: str = CLEARING
    requirement: str = PEAK
    margin: float = 0.0
    requirement_mw: float = 0.0
    shortfall_price: float | None = None
    payment: float = 0.0
    credits: dict[str, float] = field(default_factory=dict)

    @property
    def clears(self) -> bool:
        return self.enabled and self.mode == CLEARING

    @property
    def by_target(self) -> bool:
        """The price is that of the chain's reliability target."""
        return self.clears and self.requirement == TARGET


def number(value: Any) -> float | None:
    """A cell as a finite number; ``None`` for blank or text."""
    if isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def share(value: Any, at: str) -> float | None:
    """A capacity credit; ``None`` for a blank cell, a ``ValueError`` for one that is not between 0 and 1."""
    if value is None or str(value).strip().lower() in ("", "nan"):
        return None
    out = number(value)
    if out is None or not 0 <= out <= 1:
        raise ValueError(f"{at} must be a share between 0 and 1, got {value!r}.")
    return out


def parse(raw: Any) -> Config:
    """``capacityMarketConfig`` as a :class:`Config`. A number a run needs and that is not stated is a ``ValueError``: none is made up."""
    raw = raw if isinstance(raw, dict) else {}
    if not raw.get("enabled"):
        return Config()

    def choice(key: str, allowed: tuple[str, ...]) -> str:
        value = raw.get(key)
        if not value:
            raise ValueError(f"{OPTION_KEY}.{key} is not stated: one of {', '.join(allowed)}. Enter it under Market > Capacity market.")
        if value not in allowed:
            raise ValueError(f"{OPTION_KEY}.{key} must be one of {', '.join(allowed)}, got {value!r}.")
        return str(value)

    def amount(key: str, what: str, *, above: bool = False, needed: bool = True) -> float | None:
        if raw.get(key) in (None, ""):
            if needed:
                raise ValueError(f"{OPTION_KEY}.{key} is not stated: {what}.")
            return None
        value = number(raw[key])
        if value is None or value < 0 or (above and value == 0):
            raise ValueError(f"{OPTION_KEY}.{key} must be {'above' if above else 'at least'} 0, got {raw[key]!r}.")
        return value

    mode = choice("mode", MODES)
    requirement = Config().requirement if mode == FIXED else choice("requirement", REQUIREMENTS)
    credits: dict[str, float] = {}
    for i, row in enumerate(raw.get("credits") or []):
        at = f"{OPTION_KEY}.credits[{i}]"
        carrier = str(row.get("carrier") or "").strip() if isinstance(row, dict) else ""
        if not carrier:
            raise ValueError(f"{at} needs a carrier.")
        if carrier in credits:
            raise ValueError(f"{at}: carrier {carrier} is stated twice.")
        value = share(row.get("credit"), f"{at}.credit")
        if value is None:
            raise ValueError(f"{at}: carrier {carrier} has no credit.")
        credits[carrier] = value
    if mode == FIXED:
        return Config(True, mode, requirement, payment=amount("payment", "the payment per credited MW and year") or 0.0, credits=credits)
    price = amount("shortfallPrice", "", above=True, needed=False)
    if requirement == TARGET:
        if price is not None:
            raise ValueError(f"{OPTION_KEY}.shortfallPrice does not go with requirement = {TARGET}: the reliability target must be met. Leave it blank, or state the requirement in MW.")
        return Config(True, mode, requirement, credits=credits)
    margin = amount("marginPct", "the margin over the highest load (%)") if requirement == PEAK else 0.0
    mw = amount("requirementMw", "the requirement (MW of credited capacity)", above=True) if requirement == MW else 0.0
    return Config(True, mode, requirement, (margin or 0.0) / 100.0, mw or 0.0, price, credits=credits)


def is_on(options: dict[str, Any] | None) -> bool:
    """Whether the run's options switch the capacity market on."""
    raw = (options or {}).get(OPTION_KEY)
    return isinstance(raw, dict) and bool(raw.get("enabled"))


def settled(options: dict[str, Any] | None) -> dict[str, Any] | None:
    """The market as LT cleared it, in the ST run of a chain; ``None`` in any other run."""
    chain = (options or {}).get("chainRun")
    found = chain.get("capacityMarket") if isinstance(chain, dict) else None
    return found if isinstance(found, dict) else None
