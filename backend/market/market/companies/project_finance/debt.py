r"""What an actor owes and may owe. The same for every actor and for every investment: a plant, a line, or both.

Algorithm:
    What an actor would owe when an investment is begun:

    $$ D = b_0 + \sum_{\ell} \Big(B_\ell + \sum_{v \ge y} d_{\ell,v}\Big) + \max\Big(0,\ \sum_{v \ge y} c_v - \sum_{v \ge y} (d_v - i_v) - M\Big) \le \bar D $$
    ASCII: D = debt account + sum over loans (balance + still to be drawn) + max(0, building still to be paid - loans still to come - cash) <= limit

    :math:`b_0`: the ``debt`` account, :math:`B`: principal on the first day of the year, :math:`d`: drawn in a year of building, with the interest :math:`i` lent in it, :math:`c`: payments for
    building less grants, :math:`M`: cash (all currency), :math:`y`: this year. An actor without a cash account has no last term: what it can pay itself is not known.
"""

from __future__ import annotations

from collections.abc import Iterable

from backend.app.exchange import Row, Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use

from .inputs import PROJECTS

is_blank = use("exchange.is_blank")
rows_of = use("exchange.rows_of")

LIMITS = "RAGNAROK_SimDebtLimits"
_NEAR = 1e-9
#: How ``note`` of a plant in ``state_assets`` begins when a debt limit holds it back. A note that begins otherwise is somebody else's.
HELD = "debt limit: "


def is_held(asset: Row) -> bool:
    """Whether a plant waits because of the debt limit of its owner."""
    return asset["status"] == "waiting" and str(asset.get("note") or "").startswith(HELD)


def debt_limit(tables: Tables, actor: str, year: int) -> float | None:
    """The most an actor may owe in a year (currency): its row with the latest ``from_year`` that has come; ``None`` without one."""
    come = [(c.optional("from_year", -1), c.number_in("debt_limit", 0)) for c in rows_of(tables, LIMITS) if c.text("actor") == actor and c.optional("from_year", -1) <= year]
    return max(come)[1] if come else None


def _account(tables: Tables, actor: str, account: str) -> float | None:
    return next((float(r["value"]) for r in tables.get("state_accounts") or [] if r["actor"] == actor and r["account"] == account and not is_blank(r.get("value"))), None)


def _building_left(project: Cells, online: int, year: int) -> float:
    """The part of the cost of a plant that is paid from ``year`` on, as the ledger pays it."""
    years = int(project.optional("building_years", 0, 0))
    if years == 0:
        return float(year <= online)
    return max(min(online - year, years), 0) / years


def owed(actor: str, loans: Iterable[Row], payments: list[Row], year: int) -> float:
    """Principal of an actor's loans on the first day of ``year`` with all that is still to be drawn on them (currency)."""
    out = 0.0
    for x in loans:
        if str(x["borrower"]) != actor:
            continue
        mine = [r for r in payments if r["loan"] == x["loan"]]
        before = [r for r in mine if int(r["year"]) < year]
        out += float(max(before, key=lambda r: int(r["year"]))["balance"]) if before else 0.0 if mine else float(x.get("balance") or 0)
        out += sum(float(r["drawn"]) for r in mine if int(r["year"]) >= year)
        if not before and mine and not any(float(r["drawn"]) for r in mine):  # what stood when the run began
            out += float(mine[0]["balance"]) + float(mine[0]["repaid"])
    return out


def _to_come(actor: str, loans: Iterable[Row], payments: list[Row], year: int) -> float:
    """What loans still bring for building: drawn less the interest that is lent with it (currency)."""
    mine = {str(x["loan"]) for x in loans if str(x["borrower"]) == actor}
    return sum(float(r["drawn"]) - (0.0 if float(r["repaid"]) else float(r["interest"])) for r in payments if str(r["loan"]) in mine and int(r["year"]) >= year and float(r["drawn"]))


def _to_pay(tables: Tables, actor: str, assets: Iterable[Row], grid: Iterable[Row], year: int) -> float:
    """What an actor still has to pay for the plants and lines it is building, less the grants for them (currency)."""
    projects = {str(p.row["project"]): p for p in rows_of(tables, PROJECTS)}
    out = 0.0
    for a in assets:
        project = projects.get(str(a.get("project")))
        if project is not None and str(a["actor"]) == actor and a["status"] in ("building", "running") and not is_blank(a.get("online_year")):
            out += _building_left(project, int(a["online_year"]), year) * (project.number_in("capex") + project.optional("connection_cost", 0.0)) * float(a["mw"])
    for r in grid:
        if r["actor"] == actor and r["status"] == "added" and int(r["begun"]) <= year < int(r["online"]):
            out += (float(r["cost"]) - float(r["grant"])) * (int(r["online"]) - year) / (int(r["online"]) - int(r["begun"]))
    return out


def position(tables: Tables, actor: str, assets: Iterable[Row], grid: Iterable[Row], loans: list[Row], payments: list[Row], year: int) -> tuple[float, float | None]:
    """What an actor owes with all that is under way, and the cash it has left over for more (negative: it has to borrow for what is under way). ``None``: no cash account."""
    cash = _account(tables, actor, "cash")
    base = (_account(tables, actor, "debt") or 0.0) + owed(actor, loans, payments, year)
    return base, None if cash is None else cash + _to_come(actor, loans, payments, year) - _to_pay(tables, actor, assets, grid, year)


def total(base: float, left: float | None) -> float:
    """What is owed in the end (currency)."""
    return base if left is None else base + max(-left, 0.0)


def over(tables: Tables, actor: str, debt: float, year: int) -> str | None:
    """Why something cannot be begun with this debt; ``None``: it can."""
    limit = debt_limit(tables, actor, year)
    if limit is None or debt <= limit * (1 + _NEAR):
        return None
    return f"{actor} would owe {debt:g}, more than its debt limit of {limit:g}"
