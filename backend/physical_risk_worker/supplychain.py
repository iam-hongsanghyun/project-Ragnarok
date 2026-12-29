"""Indirect (macro-economic) loss of the expected yearly damage, through an input-output table.

The tropical-cyclone run gives the expected yearly direct loss of each asset. That loss is placed as
lost final demand in the country of the asset's suppliers, which the user states, and the asset's sector of a Multi-Regional Input-Output (MRIO) table
(WIOD16 / OECD23 / EXIOBASE3) and carried through the Leontief inverse once; the model is linear, so
one solve for the yearly average equals the frequency-weighted sum over all events. The equation is in
:func:`indirect_loss`.

The MRIO table is large and fetched on first use (network); when it is unavailable the run ends with a
clear error. ``compute_supplychain`` runs in the worker (climada_petals) env only; the functions above
it need numpy and pandas alone.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pandas as pd

_SECTOR_FILE = Path(__file__).with_name("supplychain_sectors.json")
# Name of each table's country codes in country_converter.
_COUNTRY_CODES = {"WIOD16": "WIOD", "OECD23": "ISO3", "EXIOBASE3": "EXIO3"}
_REST_OF_WORLD = "ROW"


def sector_tables() -> dict[str, dict[str, list[str]]]:
    """Per table type: portfolio sector id -> the table's sector names."""
    return json.loads(_SECTOR_FILE.read_text(encoding="utf-8"))["tables"]


def indirect_loss(L: pd.DataFrame, dy: pd.Series) -> pd.Series:
    """Yearly output lost in every sector beyond the direct loss itself.

    Algorithm:
        $$\\Delta x = L\\,\\Delta y,\\qquad L = (I - A)^{-1},\\qquad
          \\ell = \\Delta x - \\Delta y$$
        ASCII: dx = L * dy ; L = inverse(I - A) ; indirect = dx - dy

        For a loss of one unit in a single sector j the total is the column sum of L minus 1:
        $$\\sum_i \\ell_i = \\sum_i L_{ij} - 1$$

        Symbols:
            A   input coefficients: input from sector i per unit of output of sector j [-]
            L   Leontief inverse: output of sector i per unit of final demand of sector j [-]
            dy  lost final demand, here the expected yearly direct loss [currency / year]
            dx  lost output [currency / year]
            l   indirect loss [currency / year], positive = output lost

        L is a ratio of money to money, so dy may be in any currency and the result is in the same one:
        the table's own unit (million USD, million EUR) divides dy and multiplies dx, and cancels.

    Args:
        L: Leontief inverse, rows and columns (region, sector) in the same order.
        dy: Lost final demand on the same index; zero where no asset is hit.

    Returns:
        The indirect loss on the index of ``L``.
    """
    hit = dy[dy != 0]
    return (L[hit.index] @ hit).sub(dy)


def place_losses(
    assets: Sequence[dict[str, Any]],
    eai: Sequence[float],
    countries: Sequence[str | None],
    sector_names: dict[str, list[str]],
    output: pd.Series,
    country_code: Callable[[str], str | None],
) -> tuple[pd.Series, list[str]]:
    """Put each asset's yearly loss in the (region, sector) of the table its suppliers are in.

    Algorithm:
        $$\\Delta y_{r,s} = \\sum_{a \\in r} e_a\\,\\frac{x_{r,s}}{\\sum_{s' \\in S_a} x_{r,s'}}$$
        ASCII: dy[r,s] = sum over assets a with suppliers in r of e[a] * x[r,s] / sum(x[r, S_a])

        Symbols:
            e_a    expected yearly direct loss of asset a [currency / year]
            S_a    the table sectors that stand for the asset's sector (mostly one) [-]
            x      the table's output of a sector [the table's unit / year]

    A country the table does not hold by itself uses its rest-of-world region. Both that and an asset
    that cannot be placed are named in the notes; an asset without a loss needs no place.

    Args:
        assets: Portfolio assets (``name``, ``sector``).
        eai: Expected yearly loss per asset.
        countries: ISO3 country of the suppliers of each asset.
        sector_names: Portfolio sector id -> table sector names (:func:`sector_tables`).
        output: The table's output ``x`` on its (region, sector) index.
        country_code: ISO3 -> the table's code for that country.

    Returns:
        The lost final demand on the table's index, and the notes.
    """
    import pandas as pd

    dy = pd.Series(0.0, index=output.index)
    regions = {str(r) for r in output.index.get_level_values(0)}
    # The tables carry stray spaces in some sector names.
    at = {(str(r), str(s).strip()): (r, s) for r, s in output.index}
    rest: set[str] = set()
    left_out: dict[str, list[str]] = {}

    for asset, loss, iso3 in zip(assets, eai, countries, strict=True):
        if loss == 0:
            continue
        sector = str(asset.get("sector") or "")
        reason = None
        if iso3 is None:
            reason = "no supplier country is given"
        elif sector not in sector_names:
            reason = f"sector '{sector}' is not in the sector table"
        if reason is None:
            region = str(country_code(iso3) or "").upper()
            if region not in regions:
                region = _REST_OF_WORLD
            names = sector_names[sector]
            missing = [n for n in names if (region, n.strip()) not in at]
            if region not in regions:
                reason = f"country {iso3} is not in the input-output table"
            elif missing:
                reason = f"the input-output table has no sector '{missing[0]}' for {region}"
            else:
                keys = [at[(region, n.strip())] for n in names]
                x = output[keys]
                if x.sum() > 0:
                    dy[keys] += float(loss) * x / x.sum()
                    if region == _REST_OF_WORLD:
                        rest.add(iso3)
                else:
                    reason = f"the input-output table has no output of sector '{sector}' in {region}"
        if reason is not None:
            left_out.setdefault(reason, []).append(str(asset.get("name") or asset.get("id")))

    notes = []
    if rest:
        notes.append(f"Not separate in the table, its rest-of-world region is used: {', '.join(sorted(rest))}")
    for reason, names in left_out.items():
        notes.append(f"Left out of the indirect loss, {reason}: {', '.join(names)}")
    return dy, notes


def _yearly_direct_loss(
    assets: list[dict[str, Any]], countries: list[str | None], scenario: str, ref_year: int, notes: list[str] | None = None
) -> list[float]:
    """Expected yearly tropical-cyclone loss per asset, with each country's own hazard set."""
    from climada.engine import ImpactCalc
    from climada.entity import ImpactFuncSet
    from climada.entity.impact_funcs.trop_cyclone import ImpfTropCyclone
    from physical_risk_worker.cost_benefit import _tc_hazard
    from physical_risk_worker.physical import _build_exposures, _eai_by_asset

    v_half = [round(float(a["tc_v_half"]), 1) for a in assets]
    id_by = {v: i + 1 for i, v in enumerate(sorted(set(v_half)))}
    impf_set = ImpactFuncSet(
        [ImpfTropCyclone.from_emanuel_usa(impf_id=i, v_half=v) for v, i in id_by.items()]
    )
    eai = [0.0] * len(assets)
    # Yearly averages add up over countries, so no joint event set is needed.
    for iso3 in dict.fromkeys(countries):
        rows = [i for i, c in enumerate(countries) if c == iso3]
        exp, source = _build_exposures(
            [assets[i] for i in rows], "impf_TC", [id_by[v_half[i]] for i in rows]
        )
        haz = _tc_hazard(iso3, scenario, ref_year, notes)
        imp = ImpactCalc(exp, impf_set, haz).impact(save_mat=False, assign_centroids=True)
        for i, loss in zip(rows, _eai_by_asset(imp, source, len(rows)), strict=True):
            eai[i] = loss
    return eai


def compute_supplychain(request: dict[str, Any]) -> dict[str, Any]:
    """Expected yearly TC loss -> lost final demand -> indirect loss by sector, per year."""
    assets: list[dict[str, Any]] = request["assets"]
    scenario: str = request["climate_scenario"]
    anchor_years: list[int] = request["anchor_years"]
    mriot_type: str = request["mriot_type"]
    mriot_year = int(request["mriot_year"])
    if not assets:
        return {"status": "error", "detail": "portfolio has no assets"}
    if nowhere := [str(a["name"]) for a in assets if not a.get("supplier_country")]:
        return {"status": "error", "detail": f"the country of the suppliers is not given for: {', '.join(nowhere)}"}
    tables = sector_tables()
    if mriot_type not in tables:
        return {
            "status": "error",
            "detail": f"input-output table '{mriot_type}' is not supported; use one of {', '.join(tables)}",
        }
    try:
        import country_converter as coco
        from climada_petals.engine import get_mriot
        from physical_risk_worker._params import tc_year
        from physical_risk_worker.physical import _per_asset_iso3
    except Exception as exc:  # petals / optional deps missing
        return {"status": "error", "detail": f"supply-chain engine unavailable: {exc}"}

    hazard_notes: list[str] = []
    ref_year = tc_year(max(anchor_years), request.get("options"), hazard_notes)
    countries = _per_asset_iso3([a["lat"] for a in assets], [a["lon"] for a in assets])
    eai = _yearly_direct_loss(assets, countries, scenario, ref_year, hazard_notes)

    # --- MRIO table (large; network on first use) --------------------------------
    try:
        mriot = get_mriot(mriot_type, mriot_year)
    except Exception as exc:
        return {
            "status": "error",
            "detail": (
                f"SupplyChain needs the {mriot_type} MRIO table ({mriot_year}); the first run "
                f"downloads it (network required, large). {type(exc).__name__}: {str(exc)[:160]}"
            ),
        }

    suppliers = [str(a["supplier_country"]).upper() for a in assets]
    dy, notes = place_losses(
        assets,
        eai,
        suppliers,
        tables[mriot_type],
        mriot.x.iloc[:, 0],
        lambda iso3: coco.convert(iso3, src="ISO3", to=_COUNTRY_CODES[mriot_type], not_found=None),
    )
    notes = [*(n[0].upper() + n[1:] for n in dict.fromkeys(hazard_notes)), *notes]
    total_direct = float(sum(eai))
    placed = float(dy.sum())
    if total_direct > 0 and placed == 0:
        return {"status": "error", "detail": f"no asset could be placed in {mriot_type}. {'. '.join(notes)}"}

    by_sector = indirect_loss(mriot.L, dy).groupby(level=1).sum().sort_values(ascending=False)
    by_sector = by_sector[by_sector > 0]
    total_indirect = float(by_sector.sum())

    max_sectors = request.get("max_sectors")
    names = request.get("limit_names") or {}
    if max_sectors is not None and len(by_sector) > max_sectors:
        notes.append(
            f"{max_sectors} of {len(by_sector)} sectors listed: "
            f"{names.get('limitResultRows', 'max_sectors')} is {max_sectors}"
        )
        by_sector = by_sector.iloc[:max_sectors]

    where = ", ".join(sorted({c or "no country" for c in countries}))
    return {
        "status": "ok",
        "mriot": f"{mriot_type} {mriot_year}",
        "currency": assets[0]["currency"],
        "unit": f"{assets[0]['currency']} per year",
        "total_direct": total_direct,
        "direct_propagated": placed,
        "total_indirect": total_indirect,
        "amplification": (total_indirect / placed) if placed > 0 else None,
        "by_sector": [{"sector": str(s).strip(), "indirect": float(v)} for s, v in by_sector.items()],
        "detail": ". ".join(
            [
                f"Expected yearly tropical-cyclone loss ({where}, horizon {ref_year}) taken as lost final demand of the "
                f"asset's sector in the country of its suppliers ({', '.join(sorted(set(suppliers)))}) and carried once through the {mriot_type} Leontief inverse; the indirect loss is the lost output of all countries, "
                "without the direct loss itself",
                *notes,
            ]
        )
        + ".",
    }
