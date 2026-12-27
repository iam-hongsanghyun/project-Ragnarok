r"""The end of a year for tariffs that follow cost: the grid fee, capacity charges, the deficit, and the tariff of the next year.

Algorithm:
    What the seller had to cover in year :math:`y`, what it missed, and what is due again:

    $$ C_y = (1+\mu)\Big(\sum_{r \in costs} (paid_r - received_r) + G_y\Big), \qquad D_y = C_y + E_y - R_y, \qquad E_{y+1} = \sum_{v=y+1-n}^{y} D_v / n $$
    ASCII: C[y] = (1+mu)*(sum of paid - received over the reasons + G[y]);  D[y] = C[y] + E[y] - R[y];  E[y+1] = sum of D[v]/n over the last n years

    The tariff that would have covered it, for group :math:`g`, and the step towards it:

    $$ e^*_g = \frac{\sigma T w_g}{\sum_h w_h M_h}, \quad k^*_g = \frac{(1-\sigma)\, T w_g}{\sum_h w_h \hat P_h}, \quad T = C_y + E_{y+1} - F_y; \qquad
       a' = a + f\,(e^*_g - s_g - a), \quad k' = k + f\,(k^*_g - k) $$
    ASCII: e*[g] = share*T*w[g]/sum(w*M);  k*[g] = (1-share)*T*w[g]/sum(w*P);  T = C[y]+E[y+1]-F[y];  a' = a + f*(e* - s - a);  k' = k + f*(k* - k)

    With a limit :math:`\ell` both steps are cut in the same proportion until :math:`|\Delta(s+a) + \Delta k\,\hat P_g/M_g| \le \ell\,|s+a+k \hat P_g/M_g|`.

    :math:`\mu`: margin (-), :math:`G`: its part, by sales, of the yearly cost of the lines of each owner it names, less the grid charges that owner got (currency), :math:`R`: income under tariffs, :math:`F`: the part of it from tariffs per MW
    (currency), :math:`n`: recover_years, :math:`\sigma`: energy_share, :math:`w`: weight, :math:`M`: MWh, :math:`\hat P`: sum of the highest MW of each use, :math:`s`: mean stated price of the next year
    (currency/MWh), :math:`f`: follow (0 = the stated tariff, 1 = cost).

The loop over the years: the cost of year y sets the tariff of y+1, consumers see it when that year begins, and what they then use sets the cost and the sales of y+1. Nothing is
solved again inside a year. When higher tariffs make consumers leave, the same cost falls on fewer MWh and the tariff rises again a year later; a small ``follow`` or a limit slows this down.
"""

from __future__ import annotations

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use
from backend.market.market.contracts.tariff_rules import Groups

from .book import Book
from .grid import YEARS as GRID_YEARS
from .year_sums import USE, received

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
number = use("exchange.number")
COSTS = use("contracts_market.COSTS")
PRICES = use("contracts_market.PRICES")
RULES = use("contracts_market.tariff_rules_RULES")
YEARS = use("contracts_market.YEARS")
Found = use("contracts_market.Found")
between = use("contracts_market.between")
of_policy = use("contracts_market.of_policy")
words = use("contracts_market.words")


def fees(tables: Tables, book: Book, money: list[Row], year: int, policy: object) -> dict[str, float]:
    """The part of the grid that each seller has to cover (currency): the yearly cost of every line owner it names, divided among the sellers that name the same owner by their sales.

    A seller pays its part to the owner; the part of its own lines it keeps.
    """
    owners = {s: words(r.get("line_owners")) for s, (_, r) in of_policy(tables, RULES, policy, "seller").items() if "grid" in words(r.get("costs"))}
    if blank := [s for s, named in owners.items() if not named]:
        raise ExchangeError(f"{RULES}: line_owners of {blank[0]} is blank, and costs names grid")
    sales = {s: sum(float(u["mwh"]) for u in tables.get(USE) or [] if u["seller"] == s and u.get("contract")) for s in owners}
    out = dict.fromkeys(owners, 0.0)
    for owner in dict.fromkeys(o for named in owners.values() for o in named):
        sellers = [s for s, named in owners.items() if owner in named]
        row = next((g for g in tables.get(GRID_YEARS) or [] if int(g["year"]) == year and g["actor"] == owner), None)
        if row is None:
            raise ExchangeError(f"{RULES}: {sellers[0]} covers the lines of {owner}, which have no yearly cost in {year}. State what stands in RAGNAROK_SimGridAssets")
        cost, whole = float(row["cost"]) - received(money, owner, ["grid_charge"]), sum(sales[s] for s in sellers)
        for seller in sellers:
            part = cost * (sales[seller] / whole if whole else 1 / len(sellers))
            out[seller] += part
            if seller != owner:
                book.pay(seller, owner, "grid_fee", None, part, 0.0, "-")
    return out


def capacity_charges(tables: Tables, book: Book, year: int) -> dict[tuple[str, str, str], float]:
    """The capacity price on the highest MW of every use under a tariff: contract, demand and site -> currency."""
    found, groups, out = Found(tables), Groups(tables), {}
    for u in tables.get(USE) or []:
        if not u.get("contract"):
            continue
        price = found.of(str(u["seller"]), str(u["demand"]), str(u["site"]), year)[1]
        if price:
            out[str(u["contract"]), str(u["demand"]), str(u["site"])] = price * float(u["peak_mw"])
            book.pay(groups.users.actor(str(u["site"])), str(u["seller"]), "tariff_capacity", str(u["contract"]), price * float(u["peak_mw"]), float(u["peak_mw"]), "MW")
    return out


def next_year(tables: Tables, money: list[Row], grid: dict[str, float], year: int, policy: object) -> Tables:
    """``state_tariff_years`` with the year, and ``state_tariff_prices`` with the tariffs of the next one."""
    years = [dict(r) for r in tables.get(YEARS) or [] if int(r["year"]) != year]
    prices = [dict(r) for r in tables.get(PRICES) or [] if int(r["year"]) <= year]
    groups = Groups(tables)
    for seller, (i, r) in of_policy(tables, RULES, policy, "seller").items():
        wants = words(r.get("costs"))
        if not wants:
            raise ExchangeError(f"{RULES}, row {i}: costs is blank: name what the tariff has to cover")
        reasons = {x for w in wants for x in COSTS.get(w, (w,))} - {"tariff", "tariff_capacity", "grid_fee"}
        if "grid" in wants and seller in words(r["line_owners"]):
            reasons -= {"grid_charge"}  # it is in the cost of the grid already
        base = 0.0 - received(money, seller, reasons) + grid.get(seller, 0.0)
        cost = base * (1 + number(RULES, i, r, "margin", why="share added to the costs"))
        spread = 0 if is_blank(r.get("recover_years")) else int(number(RULES, i, r, "recover_years"))
        mine = {int(x["year"]): float(x["deficit"]) for x in years if x["seller"] == seller}
        income = received(money, seller, ["tariff", "tariff_capacity"])
        due = _due(mine, year, spread)
        mine[year] = cost + due - income
        again = _due(mine, year + 1, spread)
        years.append({"year": year, "seller": seller, "cost": cost, "grid": grid.get(seller, 0.0), "due": due, "income": income, "deficit": mine[year], "next_due": again})
        uses: dict[str, list[Row]] = {}
        for u in tables.get(USE) or []:
            if u["seller"] == seller and u.get("contract"):
                uses.setdefault(groups.of(seller, str(u["demand"]), str(u["site"])), []).append(u)
        other = received(money, seller, ["tariff"]) - sum(float(u["bill"]) for us in uses.values() for u in us)
        prices += _step(seller, r, i, uses, groups, cost + again - other, year, prices)
    return {YEARS: years, PRICES: prices}


def _due(deficits: dict[int, float], year: int, spread: int) -> float:
    """What of earlier deficits is due in a year (currency)."""
    return sum(d / spread for y, d in deficits.items() if year - spread <= y < year) if spread else 0.0


def _step(seller: str, r: Row, i: int, uses: dict[str, list[Row]], groups: Groups, target: float, year: int, prices: list[Row]) -> list[Row]:
    """The tariffs of the next year by group."""
    share, follow = between(RULES, i, r, "energy_share"), between(RULES, i, r, "follow")
    limit = None if is_blank(r.get("most_change")) else number(RULES, i, r, "most_change")
    mwh, peak, stated = ({g: sum(float(u[c]) for u in us) for g, us in uses.items()} for c in ("mwh", "peak_mw", "next_bill"))
    weight = {g: groups.weight(seller, g) for g in uses}
    by_mwh, by_mw = sum(weight[g] * mwh[g] for g in uses), sum(weight[g] * peak[g] for g in uses)
    if uses and (by_mwh <= 0 or by_mw <= 0):
        raise ExchangeError(f"{RULES}, row {i}: the groups of {seller} used nothing or have no weight in {year}, so its cost cannot be divided")
    before = {str(p["group"]): p for p in prices if p["seller"] == seller and int(p["year"]) == year}
    out = []
    for g in uses:
        if mwh[g] <= 0:
            if g in before:
                out.append({**before[g], "year": year + 1})
            continue
        a, k = (float(before[g][c]) if g in before else 0.0 for c in ("adder", "capacity_price"))
        s, ratio = stated[g] / mwh[g], peak[g] / mwh[g]
        e_cost, k_cost = share * target * weight[g] / by_mwh, (1 - share) * target * weight[g] / by_mw
        da, dk = follow * (e_cost - s - a), follow * (k_cost - k)
        now, change = s + a + k * ratio, abs(da + dk * ratio)
        if limit is not None and change > limit * abs(now):
            da, dk = (d * limit * abs(now) / change for d in (da, dk))
        out.append({"year": year + 1, "seller": seller, "group": g, "stated": s, "adder": a + da, "capacity_price": k + dk, "level": s + a + da + (k + dk) * ratio,
                    "cost_level": e_cost + k_cost * ratio})
    return out
