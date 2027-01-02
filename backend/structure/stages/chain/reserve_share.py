r"""The operating reserve in PASA: capacity kept as reserve serves no load, in LOLE and EUE and in the placement of maintenance.

Used when the chain setting ``pasaReserve`` is ``on`` and the run holds a reserve (``reserveConfig``). The requirement is that of the reserves
module (:func:`backend.market.market.reserves.reserves.requirement_of_network`), so PASA, LT, MT and ST ask for the same MW.

Algorithm:
    $$ A_{n,t} = \max(G_{n,t} + S_{n,t} - R_t,\ 0), \qquad \text{short}_{n,t} = \max(L_t - A_{n,t},\ 0), \qquad NL^{R}_t = NL_t + R_t $$
    ASCII: A[n,t] = max(G[n,t] + S[n,t] - R[t], 0); short[n,t] = max(L[t] - A[n,t], 0); placement uses NL[t] + R[t]

    :math:`G_{n,t}`: power available in outage sample ``n`` without storage (MW), :math:`S_{n,t}`: what storage gives or holds (MW), :math:`R_t`: the
    requirement (MW), :math:`L_t`: load (MW), :math:`A_{n,t}`: what is left for load (MW), :math:`NL_t`: load less wind and solar (MW).

**Products** (``reserveConfig.products``). :math:`R_t` is the sum of the requirements of all upward products, as they hold different MW of the units.
Downward products leave capacity free for load and count nothing. Storage holds only what the products that allow it ask for, for the longest of
their durations.

**Regions** (``regionColumn`` of a product). On one bus :math:`R_t` is the sum of the requirements of the regions: reserve held for another region is
held once, so sharing does not change it. A region that is short because the others may not hold enough for it is not seen. With transmission limits in
PASA (``pasaNetwork``) the sum counts as reserve that any region may hold, which is what the cuts can count, so the shortfall is a lower estimate; the
note says so.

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

from backend.app.hook_registry.table import use
from backend.run.engine.plan_paths import Settings

mh = use("hook_registry.module_hooks")
products = None
with mh.part_may_be_absent():
    products = use("reserves.products")
    regions = use("reserves.regions")
    requirement_of_network = use("reserves.requirement_of_network")
    validate_reserve_config = use("reserves.validate_reserve_config")


@dataclass(frozen=True)
class Share:
    """What PASA keeps free, and how the results say it.

    Attributes:
        mw: ``(T,)`` MW by snapshot; ``None`` when nothing is counted.
        storage: ``(T,)`` the part of ``mw`` that storage units may hold (MW); ``None``: they hold none.
        hours: how long it must last (h).
        note: why it is or is not counted.
    """

    mw: np.ndarray | None
    note: str
    storage: np.ndarray | None = None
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
    if products is None:
        return Share(None, "PASA counted no operating reserve: the module of the reserves (market/market/reserves) is not here.")
    try:
        validate_reserve_config(cfg)
        upward = [p for p in products.of(cfg) if p.up]
        by_region = [p.name for p in upward if regions.stated(p.cfg)]
        each = [requirement_of_network(n, p.cfg, n.snapshots, model).to_numpy(dtype=float) for p in upward]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"PASA cannot count the operating reserve: {exc}") from None
    mw = sum(each[1:], each[0])
    if not (mw > 0).any():
        return Share(None, "PASA counted no operating reserve: the requirement is 0 MW.")
    stored = [(p, r) for p, r in zip(upward, each) if p.cfg.get("includeStorageUnits")]
    several = f" ({len(upward)} upward products)" if len(upward) > 1 else ""
    sees = "with transmission limits it lets any region hold it, so the shortfall is a lower estimate" if settings.pasa_network != "off" else "PASA sees one bus, so it does not check in which region the reserve is held"
    summed = (f" The requirements of the regions ({', '.join(by_region)}) are added up; {sees}."
              if by_region else "")
    return Share(mw, f"PASA kept the operating reserve free, up to {mw.max():,.6g} MW{several}.{summed}",
                 sum((r for _, r in stored[1:]), stored[0][1]) if stored else None, max((p.hours for p, _ in stored), default=1.0))
