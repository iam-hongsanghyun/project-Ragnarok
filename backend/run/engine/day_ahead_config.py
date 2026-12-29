"""The settings of a day-ahead and real-time run (``dayAheadConfig``). A file of its own: a run's modes are read before any network is built."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

OPTION_KEY = "dayAheadConfig"
OUTAGES = ("known", "surprise")
_NUMBERS: dict[str, float | None] = {
    "loadErrorPct": 0.0, "windErrorPct": 0.0, "solarErrorPct": 0.0, "errorPersistence": None, "errorCorrelation": None, "seed": 1.0,
    "knownHours": 0.0, "slowMinUpHours": 4.0, "reserveHeldPct": 0.0, "storageBandPct": 25.0,
}
_SHARES = ("errorPersistence", "errorCorrelation")
#: Starting values a new project shows; every one is a setting. The two shares are the user's: a run with forecast errors asks for them.
DEFAULTS: dict[str, Any] = {"enabled": False, "intervalHours": None, "lookaheadHours": None, **_NUMBERS, "outages": "known", "pricing": True}


@dataclass(frozen=True)
class Config:
    """The settings of a run (``dayAheadConfig``).

    Attributes:
        interval_hours: length of one real-time interval (h); ``None`` = one row of the model.
        lookahead_hours: how far real time looks past its interval (h); ``None`` = to the end of the day-ahead window.
        known_hours: hours after the interval whose actual values real time knows.
        load_error, wind_error, solar_error: standard deviation of the forecast error (share of the actual value).
        carrier_error: standard deviation by carrier of a generator, for any carrier; it takes the place of the wind or solar one.
        persistence: correlation of an error with that of the hour before, 0 to 1.
        correlation: correlation between assets of one kind, 0 to 1.
        seed: of the random numbers.
        slow_hours: a committable unit with at least this minimum up time (h) is slow.
        reserve_held: share of the reserve requirement that the settled interval still holds.
        storage_band: price band of the storage level that a shorter look-ahead follows (share).
        surprise_outages: the outages of a sample are known only once they have begun.
        pricing: a run with on/off decisions is solved once more with them fixed, for its prices.
    """

    enabled: bool = False
    interval_hours: float | None = None
    lookahead_hours: float | None = None
    known_hours: float = 0.0
    load_error: float = 0.0
    wind_error: float = 0.0
    solar_error: float = 0.0
    persistence: float = 0.0
    correlation: float = 0.0
    seed: int = 1
    slow_hours: float = 4.0
    reserve_held: float = 0.0
    storage_band: float = 0.25
    surprise_outages: bool = False
    pricing: bool = True
    carrier_error: tuple[tuple[str, float], ...] = ()


def parse(raw: Any) -> Config:
    """``dayAheadConfig`` as a :class:`Config`. A field that is not stated has its starting value; a bad one is a ``ValueError``, and so are forecast errors without
    their persistence and correlation."""
    raw = {k: v for k, v in (raw or {}).items() if v is not None and v != ""}
    if not raw.get("enabled"):
        return Config()

    def number(key: str, default: float | None) -> float | None:
        if key not in raw:
            return default
        try:
            value = float(raw[key])
        except (TypeError, ValueError):
            value = math.nan
        if isinstance(raw[key], bool) or not math.isfinite(value) or value < 0:
            raise ValueError(f"{OPTION_KEY}.{key} must be a number of at least 0, got {raw[key]!r}.")
        if key in _SHARES and value > 1:
            raise ValueError(f"{OPTION_KEY}.{key} must be between 0 and 1, got {raw[key]!r}.")
        return value

    v = {key: number(key, default) for key, default in _NUMBERS.items()}
    interval = number("intervalHours", None)
    if interval == 0:
        raise ValueError(f"{OPTION_KEY}.intervalHours must be above 0 hours. Leave it blank for one row of the model.")
    if v["reserveHeldPct"] > 100:
        raise ValueError(f"{OPTION_KEY}.reserveHeldPct must be between 0 and 100 %, got {raw['reserveHeldPct']!r}.")
    if v["storageBandPct"] > 100:
        raise ValueError(f"{OPTION_KEY}.storageBandPct must be between 0 and 100 %, got {raw['storageBandPct']!r}.")
    if v["seed"] != int(v["seed"]):
        raise ValueError(f"{OPTION_KEY}.seed must be a whole number, got {raw['seed']!r}.")
    by_carrier = raw.get("carrierErrorPct") or {}
    if not isinstance(by_carrier, dict):
        raise ValueError(f"{OPTION_KEY}.carrierErrorPct must be a table of carrier and per cent, got {by_carrier!r}.")
    own: list[tuple[str, float]] = []
    for carrier, pct in by_carrier.items():
        if pct is None or pct == "":
            continue
        if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not math.isfinite(pct) or pct < 0:
            raise ValueError(f"{OPTION_KEY}.carrierErrorPct of {carrier} must be a number of at least 0, got {pct!r}.")
        own.append((str(carrier), float(pct) / 100))
    empty = [key for key in _SHARES if v[key] is None]
    if empty and ((own and any(pct > 0 for _, pct in own)) or any(v[key] > 0 for key in ("loadErrorPct", "windErrorPct", "solarErrorPct"))):
        raise ValueError(f"Day-ahead and real time: a forecast error is stated, so enter {' and '.join(empty)} too (0 to 1; 0 = every hour, or every asset, on its own). "
                         f"Fields of {OPTION_KEY}; Ragnarok has no value of its own for them.")
    mode = str(raw.get("outages", DEFAULTS["outages"]))
    if mode not in OUTAGES:
        raise ValueError(f"{OPTION_KEY}.outages must be one of {', '.join(OUTAGES)}, got {mode!r}.")
    return Config(
        enabled=True, interval_hours=interval, lookahead_hours=number("lookaheadHours", None), known_hours=v["knownHours"],
        load_error=v["loadErrorPct"] / 100, wind_error=v["windErrorPct"] / 100, solar_error=v["solarErrorPct"] / 100,
        persistence=v["errorPersistence"] or 0.0, correlation=v["errorCorrelation"] or 0.0, seed=int(v["seed"]), slow_hours=v["slowMinUpHours"],
        reserve_held=v["reserveHeldPct"] / 100, storage_band=v["storageBandPct"] / 100, surprise_outages=mode == "surprise",
        pricing=bool(raw.get("pricing", True)), carrier_error=tuple(sorted(own)),
    )
