r"""The operating reserve in PASA: capacity kept as reserve serves no load, in LOLE and EUE and in the placement of maintenance.

Used when the chain setting ``pasaReserve`` is ``on`` and the run holds a reserve (``reserveConfig``). The requirement is that of the reserves
module (:func:`backend.app.modules.reserves.reserves.requirement_of_network`), so PASA, LT, MT and ST ask for the same MW.

Algorithm:
    $$ A_{n,t} = \max(G_{n,t} + S_{n,t} - R_t,\ 0), \qquad \text{short}_{n,t} = \max(L_t - A_{n,t},\ 0), \qquad NL^{R}_t = NL_t + R_t $$
    ASCII: A[n,t] = max(G[n,t] + S[n,t] - R[t], 0); short[n,t] = max(L[t] - A[n,t], 0); placement uses NL[t] + R[t]

    :math:`G_{n,t}`: power available in outage sample ``n`` without storage (MW), :math:`S_{n,t}`: what storage gives or holds (MW), :math:`R_t`: the
    requirement (MW), :math:`L_t`: load (MW), :math:`A_{n,t}`: what is left for load (MW), :math:`NL_t`: load less wind and solar (MW).

**The largest unit** is the largest rating (``p_nom``) among the units that may hold reserve and exist, whether they run, are in maintenance or
have failed. The requirement is set beforehand and does not fall because a unit is out. LT, MT and ST do the same.

**Who holds it** is not checked: the whole requirement comes off the power that is available. Spinning, minimum load and ``reserve_max_pu`` need a
dispatch, which PASA does not have. Storage units hold reserve from standstill, within power and energy, when ``includeStorageUnits`` is on.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from fastapi import HTTPException

from backend.app.modules.reserves.reserves import requirement_of_network, validate_reserve_config
from backend.pypsa.chain.paths import Settings


@dataclass(frozen=True)
class Share:
    """What PASA keeps free, and how the results say it.

    Attributes:
        mw: ``(T,)`` MW by snapshot; ``None`` when nothing is counted.
        storage: storage units may hold it.
        hours: how long it must last (h).
        note: why it is or is not counted.
    """

    mw: np.ndarray | None
    note: str
    storage: bool = False
    hours: float = 1.0

    def about(self) -> dict[str, Any]:
        """For the results: ``{counted, peakMw, note}``."""
        return {"counted": self.mw is not None, "peakMw": 0.0 if self.mw is None else float(self.mw.max(initial=0.0)), "note": self.note}


def of(n: Any, model: dict[str, Any], options: dict[str, Any] | None, settings: Settings) -> Share:
    """The reserve that PASA counts on the snapshots of ``n``, whose capacities are ``p_nom``. A rule that a run would refuse is a 400."""
    if settings.pasa_reserve != "on":
        return Share(None, "PASA did not count the operating reserve (setting pasaReserve is off).")
    cfg = (options or {}).get("reserveConfig") or {}
    if not cfg.get("enabled"):
        return Share(None, "PASA counted no operating reserve: the run settings hold none (reserveConfig is off).")
    try:
        validate_reserve_config(cfg)
        mw = requirement_of_network(n, cfg, n.snapshots, model).to_numpy(dtype=float)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"PASA cannot count the operating reserve: {exc}") from None
    if not (mw > 0).any():
        return Share(None, "PASA counted no operating reserve: the requirement is 0 MW.")
    hours = cfg.get("reserveDurationHours")
    return Share(mw, f"PASA kept the operating reserve free, up to {mw.max():,.6g} MW.", bool(cfg.get("includeStorageUnits")),
                 1.0 if hours in (None, "") else float(hours))
