r"""Lines and links that are widened.

Algorithm:
    $$ A_\ell = P_\ell - \bar P_\ell + \sum_{i \in E_\ell} P_i $$
    ASCII: added[l] = P[l] - Psheet[l] + sum of P[i] over the expansions of l being built

    :math:`P_\ell`: MW of the line now, :math:`\bar P_\ell`: MW its sheet states, :math:`E_\ell`: expansions being built (MW). ``max_mw`` of ``RAGNAROK_SimLines`` limits :math:`A_\ell`: MW on top of the sheet.

"""
from __future__ import annotations

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
rows_of = use("exchange.rows_of")


def line_of(tables: Tables, name: str, asked_by: str) -> tuple[str, float]:
    """The sheet of a line or link and the MW stated there."""
    found = [(sheet, c) for sheet in ("lines", "links") for c in rows_of(tables, sheet) if str(c.row.get("name")) == name]
    if not found:
        raise ExchangeError(f"{asked_by}: {name} is in neither lines nor links")
    if len(found) > 1:
        raise ExchangeError(f"{asked_by}: {name} is in {' and '.join(s for s, _ in found)}, so it is not known which one is meant")
    sheet, c = found[0]
    return sheet, c.number_in("s_nom" if sheet == "lines" else "p_nom", 0)


def is_expansion(asset: Row) -> bool:
    """Whether a row of ``state_assets`` is MW being added to a line, not a line or a plant of its own."""
    return asset["component"] in ("lines", "links") and asset["status"] == "building" and not is_blank(asset.get("project"))


def line_added(name: str, sheet: str, stated: float, assets: list[Row]) -> float:
    """MW of a line on top of the ``stated`` MW of its ``sheet``, with what is being built (:func:`line_of` gives both)."""
    now = next((float(a["mw"]) for a in assets if str(a["asset"]) == name and a["component"] == sheet), stated)
    return now - stated + sum(float(a["mw"]) for a in assets if is_expansion(a) and str(a["project"]) == name)
