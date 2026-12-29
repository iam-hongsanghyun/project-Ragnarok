r"""Safe free-text DSL for custom linopy constraints.

A small, **non-eval** mini-language so users can author linear caps/floors the
structured constraint table can't express. One constraint per line; ``#`` starts
a comment; blank lines are ignored.

Grammar (flat, linear)::

    line     := linexpr ("<=" | ">=" | "==") linexpr
    linexpr  := term (("+" | "-") term)*
    term     := [NUMBER "*"] atom
    atom     := ("gen" | "cap" | "emissions") ["(" selector ")"]
              | "cf" "(" selector ")"       # only as  cf(S) <op> NUMBER
              | "load_shed"
              | COMPONENT "." ATTRIBUTE ["(" selector ")"]
              | NUMBER
    selector := VALUE ("&" VALUE)*          # carrier ∈ {values}
              | COLUMN "," VALUE ("&" VALUE)*   # generator column ∈ {values}
              | COLUMN "=" VALUE ("|" VALUE)* ("&" COLUMN "=" VALUE ("|" VALUE)*)*   # every condition holds

Atoms (units), all linear in the dispatch variable ``Generator-p``:

* ``gen[(S)]``      — weighted energy of selection S, or all supply if bare (MWh)
* ``cap[(S)]``      — installed/optimised capacity of S, or all supply (MW)
* ``emissions[(S)]``— Σ co2_factor·dispatch over emitters (tCO₂)
* ``load_shed``     — Σ load-shedding dispatch (MWh)
* ``cf(S)``         — capacity factor of S; only ``cf(S) <op> number`` (fraction 0–1),
                      rewritten to the linear bound ``gen(S) <op> k·cap(S)·hours``.

* ``COMPONENT.ATTRIBUTE[(S)]`` — any variable or input of any component: ``link.p`` (MWh at bus0), ``line.s``,
  ``storage_unit.p_store``, ``store.e_nom``, ``load.p_set`` (demand, MWh). What varies over time is summed with the hours of
  each snapshot; a size (``p_nom``, ``e_nom``, ``s_nom``) is a stock. Load shedding is not counted in ``generator.*``.
  So a share of demand is ``gen(solar) >= 0.3 * load.p_set``.

Algorithm (``COMPONENT.ATTRIBUTE``):
    $$ X_a(S) = \sum_{i \in S} \sum_t w_t\, a_{i,t} \quad\text{(over time)}, \qquad X_a(S) = \sum_{i \in S} a_i \quad\text{(a size)} $$
    ASCII: X = sum_i sum_t w[t] * a[i,t]  (over time);  X = sum_i a[i]  (a size)

    :math:`a`: the variable, or the input where the run has no variable for it (MW, MVA, or MWh for a level); :math:`w_t`: the ``generators``
    weighting of a snapshot (h); :math:`S`: the selected components.

A selector picks generators, or the named component. ``gen(solar)`` matches carrier ``solar`` (legacy),
``gen(solar & wind)`` matches carrier ∈ {solar, wind}, and
``cap(type, solar & wind)`` matches any generator column — here rows whose
``type`` is ``solar`` or ``wind``. ``&`` unions values (set membership, not
arithmetic AND). Conditions written with ``=`` are joined instead: ``gen(carrier=solar & region=north)`` is what is
both, ``|`` separates the alternatives of one condition. A column that the component does not have, or leaves blank,
is read from its bus; ``name`` is the component's own name.

Values are bare ``[A-Za-z0-9_]+`` tokens or ``"quoted strings"`` (for names with
spaces). Compilation reuses :func:`build_model_context` so the math matches the
structured custom-constraint path exactly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import pandas as pd
import pypsa

from backend.app.hook_registry.table import use
from backend.market.policy.constraints.custom_constraints import (
    ConstraintSkipped,
    ModelContext,
    build_model_context,
    modelled_generators,
    raise_on_compile_failures,
)

per_generator_emission_factor = use("emission_charges.per_generator_emission_factor")
add_limit = use("engine.add_limit")
total_mw = use("utils.total_mw")
shedding_names = use("utils.shedding_names")

_FUNC_ATOMS = ("gen", "cap", "cf", "emissions")
_BARE_ATOMS = ("gen", "cap", "emissions", "load_shed")
_SENSES = ("<=", ">=", "==")
# Atoms measured in energy (MWh / tCO2) — their literal budgets are whole-run
# quantities that rolling horizon apportions per window.
_ENERGY_KINDS = ("gen", "emissions", "load_shed")


class DslParseError(ValueError):
    """Raised when a DSL line cannot be parsed. Carries the 1-based line number."""

    def __init__(self, line_no: int, message: str) -> None:
        super().__init__(message)
        self.line_no = line_no
        self.message = message


@dataclass
class Term:
    coef: float
    kind: str            # gen | cap | cf | emissions | load_shed | of | const
    carrier: str | None  # legacy single-carrier selector; None ⇒ aggregate
    # Column selector: generators whose `column` value ∈ `values`. When set it
    # takes precedence over `carrier`; column=None with values ⇒ carrier column.
    column: str | None = None
    values: list[str] | None = None
    # Conditions that must all hold: ``[{"column": str, "values": [str, ...]}, ...]``. Replaces the selectors above.
    where: list[dict[str, Any]] | None = None
    # kind "of": any component's variable or input, e.g. "link" and "p".
    component: str | None = None
    attribute: str | None = None


@dataclass
class ParsedConstraint:
    line_no: int
    raw: str
    lhs: list[Term]
    sense: str
    rhs: list[Term]


# ── Tokeniser ────────────────────────────────────────────────────────────────
_TOKEN_RE = re.compile(
    r"""
    \s*(?:
        (?P<op><=|>=|==)
      | (?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
      | (?P<str>"[^"]*")
      | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
      | (?P<lparen>\()
      | (?P<rparen>\))
      | (?P<star>\*)
      | (?P<plus>\+)
      | (?P<minus>-)
      | (?P<comma>,)
      | (?P<amp>&)
      | (?P<bar>\|)
      | (?P<eq>=)
      | (?P<dot>\.)
    )
    """,
    re.VERBOSE,
)


def _tokenize(s: str, line_no: int) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(s):
        if s[pos].isspace():
            pos += 1
            continue
        m = _TOKEN_RE.match(s, pos)
        if not m or m.start() == m.end():
            raise DslParseError(line_no, f"unexpected character '{s[pos]}'")
        kind = m.lastgroup or ""
        val = m.group(kind)
        tokens.append((kind, val))
        pos = m.end()
    return tokens


def _parse_linexpr(tokens: list[tuple[str, str]], line_no: int) -> list[Term]:
    terms: list[Term] = []
    i = 0
    sign = 1.0
    n = len(tokens)
    if n == 0:
        raise DslParseError(line_no, "empty expression")
    while i < n:
        coef = sign
        # optional NUMBER '*'
        if tokens[i][0] == "num" and i + 1 < n and tokens[i + 1][0] == "star":
            coef = sign * float(tokens[i][1])
            i += 2
            # `2 *` with nothing after it ran off the end and crashed with an
            # IndexError; report it as the parse error the editor already shows.
            if i >= n:
                raise DslParseError(line_no, f"expected a term after '{tokens[i - 2][1]} *'")
        kind, val = tokens[i]
        if kind == "num":
            terms.append(Term(coef * float(val), "const", None))
            i += 1
        elif kind == "ident":
            name = val
            i += 1
            carrier: str | None = None
            column: str | None = None
            values: list[str] | None = None
            where: list[dict[str, Any]] | None = None
            attribute: str | None = None
            if i < n and tokens[i][0] == "dot":
                i += 1  # .
                if i >= n or tokens[i][0] != "ident":
                    raise DslParseError(line_no, f"expected an attribute after '{name}.'")
                attribute = tokens[i][1]
                i += 1
            has_paren = i < n and tokens[i][0] == "lparen"
            if has_paren:
                i += 1  # (

                def _value(what: str, _name: str = name) -> str:
                    nonlocal i
                    if i >= n or tokens[i][0] not in ("ident", "str"):
                        raise DslParseError(line_no, f"expected {what} in '{_name}(...)'")
                    v = tokens[i][1].strip('"')
                    i += 1
                    return v

                first = _value("carrier or column name")
                if i < n and tokens[i][0] == "comma":
                    i += 1  # ,
                    column = first
                    values = [_value("value")]
                elif i < n and tokens[i][0] == "eq":
                    where = []
                    col = first
                    while True:
                        if i >= n or tokens[i][0] != "eq":
                            raise DslParseError(line_no, f"expected '=' after '{col}' in '{name}(...)'")
                        i += 1  # =
                        any_of = [_value("value")]
                        while i < n and tokens[i][0] == "bar":
                            i += 1  # |
                            any_of.append(_value("value"))
                        where.append({"column": col, "values": any_of})
                        if i >= n or tokens[i][0] != "amp":
                            break
                        i += 1  # &
                        col = _value("column name")
                elif i < n and tokens[i][0] == "amp":
                    values = [first]
                else:
                    carrier = first
                while values is not None and i < n and tokens[i][0] == "amp":
                    i += 1  # &
                    values.append(_value("value"))
                if i >= n or tokens[i][0] != "rparen":
                    raise DslParseError(line_no, f"missing ')' in '{name}(...)'")
                i += 1
            if attribute is not None:
                terms.append(Term(coef, "of", carrier, column, values, where, name, attribute))
            elif has_paren:
                if name not in _FUNC_ATOMS:
                    raise DslParseError(line_no, f"'{name}(...)' is not a valid term")
                terms.append(Term(coef, name, carrier, column, values, where))
            else:
                if name not in _BARE_ATOMS:
                    raise DslParseError(
                        line_no,
                        f"unknown term '{name}' (expected gen, cap, emissions, load_shed, cf(carrier), component.attribute)",
                    )
                terms.append(Term(coef, name, None))
        else:
            raise DslParseError(line_no, f"unexpected token '{val}'")
        # separator
        if i < n:
            if tokens[i][0] == "plus":
                sign = 1.0
                i += 1
            elif tokens[i][0] == "minus":
                sign = -1.0
                i += 1
            else:
                raise DslParseError(line_no, f"expected '+' or '-' before '{tokens[i][1]}'")
            if i >= n:
                raise DslParseError(line_no, "expression ends with an operator")
    return terms


def parse_line(raw: str, line_no: int) -> ParsedConstraint:
    """Parse one DSL line into a :class:`ParsedConstraint`. Raises DslParseError."""
    tokens = _tokenize(raw, line_no)
    op_positions = [idx for idx, (k, _) in enumerate(tokens) if k == "op"]
    if len(op_positions) == 0:
        raise DslParseError(line_no, "missing comparator (one of <=, >=, ==)")
    if len(op_positions) > 1:
        raise DslParseError(line_no, "only one comparator allowed per line")
    op_idx = op_positions[0]
    sense = tokens[op_idx][1]
    lhs = _parse_linexpr(tokens[:op_idx], line_no)
    rhs = _parse_linexpr(tokens[op_idx + 1:], line_no)
    return ParsedConstraint(line_no=line_no, raw=raw.strip(), lhs=lhs, sense=sense, rhs=rhs)


def parse_dsl(text: str) -> list[ParsedConstraint]:
    """Parse all non-blank, non-comment lines. Raises on the first bad line."""
    out: list[ParsedConstraint] = []
    for n0, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        out.append(parse_line(line, n0))
    return out


# ── Compilation to linopy ─────────────────────────────────────────────────────
def _selector_desc(term: Term) -> str:
    """Human-readable description of a term's selection (for notes)."""
    if term.where is not None:
        return " and ".join(f"{c['column']} in ({', '.join(c['values'])})" for c in term.where)
    if term.values is not None:
        return f"{term.column or 'carrier'} in ({', '.join(term.values)})"
    if term.carrier is not None:
        return f"carrier '{term.carrier}'"
    return "all supply"


def _column(static: pd.DataFrame, model: dict[str, Any] | None, sheet: str, column: str) -> pd.Series | None:
    """A column of a component table. The network keeps PyPSA's own columns only; the user's (``region``, ``owner``) are read from the workbook."""
    if column in static.columns:
        return static[column].astype(object)
    stated = {str(r.get("name")): r[column] for r in (model or {}).get(sheet) or [] if isinstance(r, dict) and r.get(column) not in (None, "")}
    return pd.Series([stated.get(str(i)) for i in static.index], index=static.index, dtype=object) if stated else None


def _matching(static: pd.DataFrame, buses: pd.DataFrame, term: Term, plural: str, model: dict[str, Any] | None = None) -> list[str]:
    """Names of the rows of one component table that a selector picks."""
    if term.where is None and term.values is None and term.carrier is None:
        return static.index.tolist()

    def held(column: str) -> pd.Series:
        if column == "name":
            return pd.Series(static.index.astype(str), index=static.index)
        own = _column(static, model, plural, column)
        side = next((c for c in ("bus", "bus0") if c in static.columns), None)
        of_bus = _column(buses, model, "buses", column) if term.where is not None and side is not None else None
        if of_bus is not None:
            on_bus = static[side].map(of_bus).astype(object)
            own = on_bus if own is None else own.where(own.notna() & (own.astype(str).str.strip() != ""), on_bus)
        if own is None:
            raise ValueError(f"{plural} have no column '{column}'")
        return own.astype(str)

    if term.where is not None:
        keep = pd.Series(True, index=static.index)
        for condition in term.where:
            keep &= held(condition["column"]).isin([str(v) for v in condition["values"]])
        return static.index[keep].tolist()
    wanted = term.values if term.values is not None else [term.carrier]
    return static.index[held(term.column or "carrier").isin([str(v) for v in wanted])].tolist()


def _selected_gens(ctx: ModelContext, term: Term) -> list[str]:
    n = ctx.network
    if term.where is None and term.values is None and term.carrier is None:
        return ctx.supply_gens
    shed = set(shedding_names(n.generators))
    found = [g for g in _matching(n.generators, getattr(n, "buses", pd.DataFrame()), term, "generators", getattr(ctx, "workbook", None)) if g not in shed]
    if getattr(ctx, "gen_p", None) is None:  # only the names are asked for
        return found
    modelled = modelled_generators(ctx.gen_p, ctx.dim)
    return [g for g in found if g in modelled]


def _component_of(n: pypsa.Network, name: str) -> Any:
    """The component a term names: ``link``, ``links`` or ``Link``."""
    known = {}
    for c in n.components:
        for spelling in (c.name, c.list_name, c.list_name[:-2] if c.list_name.endswith("sses") else c.list_name[:-1]):
            known[spelling.lower()] = c
    if name.lower() not in known:
        raise ValueError(f"there is no component '{name}' (use one of {', '.join(sorted({c.list_name for c in known.values()}))})")
    return known[name.lower()]


def _of_expr(ctx: ModelContext, term: Term) -> tuple[Any, float]:
    """``(linear part or None, constant)`` of ``component.attribute(selector)``; the equation is in the module docstring."""
    n, attribute = ctx.network, str(term.attribute)
    c = _component_of(n, str(term.component))
    names = _matching(c.static, n.buses, term, c.list_name, ctx.workbook)
    if c.name == "Generator":
        shed = set(shedding_names(n.generators))
        names = [g for g in names if g not in shed]
    if not names:
        raise ConstraintSkipped(f"no {c.list_name} with {_selector_desc(term) if term.where or term.values or term.carrier else 'any name'}")
    variables = n.model.variables
    over_time = c.name + "-" + attribute
    if over_time in variables:
        var = variables[over_time]
        dim = next(d for d in var.dims if d not in ("snapshot", "scenario"))
        free = [g for g in names if g in set(var.coords[dim].to_index())]
        if "snapshot" in var.dims:
            if not free:
                raise ConstraintSkipped(f"none of the selected {c.list_name} is active in this run")
            done = 0.0
            if ctx.known_rows is not None and attribute in c.dynamic:
                past = c.dynamic[attribute].reindex(columns=free).fillna(0.0)[ctx.known_rows]
                done = float(past.mul(n.snapshot_weightings["generators"][ctx.known_rows], axis=0).to_numpy().sum())
            return (var.sel({dim: free}) * ctx.weights).sum(), done
        fixed = [g for g in names if g not in set(free)]
        stated = float(pd.to_numeric(c.static.loc[fixed, attribute], errors="coerce").fillna(0.0).sum())
        return (var.sel({dim: free}).sum() if free else None), stated
    # A size that this run does not choose, or an input.
    if attribute in c.dynamic and attribute not in c.static.columns:
        raise ValueError(f"'{attribute}' of {c.list_name} is a result that this run has no variable for")
    if attribute not in c.static.columns:
        raise ValueError(f"{c.list_name} have no variable or input '{attribute}'")
    if attribute not in c.dynamic:
        return None, float(pd.to_numeric(c.static.loc[names, attribute]).sum())
    dense = n.get_switchable_as_dense(c.name, attribute)[names]
    weights = n.snapshot_weightings["generators"]
    rows = weights.index.isin(ctx.weights.index)
    if ctx.known_rows is not None:
        rows = rows | ctx.known_rows
    return None, float(dense[rows].mul(weights[rows], axis=0).to_numpy().sum())


def _gen_expr(ctx: ModelContext, term: Term):
    gens = _selected_gens(ctx, term)
    if not gens:
        raise ConstraintSkipped(f"no generators with {_selector_desc(term)}")
    return ctx.energy(gens)


def _cap_expr(ctx: ModelContext, term: Term):
    n = ctx.network
    gens = _selected_gens(ctx, term)
    if not gens:
        raise ConstraintSkipped(f"no generators with {_selector_desc(term)}")
    return total_mw(n.generators, gens, ctx.cap_var)


def _emissions_expr(ctx: ModelContext, term: Term):
    n = ctx.network
    gens = _selected_gens(ctx, term)
    # tCO₂ per MWh_electrical = carrier co2_emissions / η (thermal basis, M3), so
    # a low-efficiency unit burns — and emits — more per MWh delivered. A factor below 0
    # (a unit that takes CO₂ out of the air) lowers the total: the sum is net.
    eff_ef = per_generator_emission_factor(n, ctx.emissions_factors)
    emitters = [(g, float(eff_ef.get(g, 0.0))) for g in gens]
    emitters = [(g, co2) for g, co2 in emitters if co2 != 0]
    if not emitters:
        sel = _selector_desc(term)
        suffix = "" if sel == "all supply" else f" for {sel}"
        raise ConstraintSkipped(f"no generators with a CO₂ factor{suffix}")
    return sum(co2 * ctx.energy([g]) for g, co2 in emitters)


def _load_shed_expr(ctx: ModelContext):
    if not ctx.shed_gens:
        raise ConstraintSkipped("no load-shedding generators (enable load shedding in Settings)")
    return ctx.energy(ctx.shed_gens)


def _term_expr(ctx: ModelContext, term: Term):
    """Return (linear_expr_or_None, constant_float) contribution of a term."""
    if term.kind == "const":
        return None, term.coef
    if term.kind == "of":
        lin, const = _of_expr(ctx, term)
        return (None if lin is None else term.coef * lin), term.coef * const
    if term.kind == "gen":
        return term.coef * _gen_expr(ctx, term), 0.0
    if term.kind == "emissions":
        return term.coef * _emissions_expr(ctx, term), 0.0
    if term.kind == "load_shed":
        return term.coef * _load_shed_expr(ctx), 0.0
    if term.kind == "cap":
        cap = _cap_expr(ctx, term)
        if isinstance(cap, (int, float)):
            return None, term.coef * float(cap)
        return term.coef * cap, 0.0
    raise ValueError(f"term '{term.kind}' cannot be used here")


def _combine(ctx: ModelContext, terms: list[Term]):
    lin = None
    const = 0.0
    for t in terms:
        e, c = _term_expr(ctx, t)
        const += c
        if e is not None:
            lin = e if lin is None else lin + e
    return lin, const


def _over_time(ctx: ModelContext, term: Term) -> bool:
    """Whether a term is a total over the run (MWh, tCO2), so that a number beside it is one too."""
    if term.kind != "of":
        return term.kind in _ENERGY_KINDS
    return str(term.attribute) in _component_of(ctx.network, str(term.component)).dynamic


def _is_cf_line(pc: ParsedConstraint) -> bool:
    return any(t.kind == "cf" for t in pc.lhs) or any(t.kind == "cf" for t in pc.rhs)


def _compile_cf(ctx: ModelContext, pc: ParsedConstraint):
    """cf(S) <op> number  ⇒  gen(S) <op> number·cap(S)·hours."""
    if (len(pc.lhs) == 1 and pc.lhs[0].kind == "cf" and pc.lhs[0].coef == 1.0
            and len(pc.rhs) == 1 and pc.rhs[0].kind == "const"):
        cf_term = pc.lhs[0]
        k = pc.rhs[0].coef
    elif (len(pc.rhs) == 1 and pc.rhs[0].kind == "cf" and pc.rhs[0].coef == 1.0
            and len(pc.lhs) == 1 and pc.lhs[0].kind == "const"):
        cf_term = pc.rhs[0]
        k = pc.lhs[0].coef
    else:
        raise ValueError("cf(selector) must be used as 'cf(selector) <=|>=|== number' (fraction 0–1)")
    if ctx.modeled_hours <= 0:
        raise ValueError("modeled hours are zero")
    lhs = _gen_expr(ctx, cf_term)
    rhs = k * _cap_expr(ctx, cf_term) * ctx.modeled_hours
    return lhs, pc.sense, rhs


def _add(model, lin, sense: str, rhs_const: float, name: str):
    if sense == "<=":
        model.add_constraints(lin <= rhs_const, name=name)
    elif sense == ">=":
        model.add_constraints(lin >= rhs_const, name=name)
    else:
        model.add_constraints(lin == rhs_const, name=name)


def _apply_parsed(ctx: ModelContext, pc: ParsedConstraint, model, name: str) -> None:
    """Compile one ParsedConstraint to linopy and add it to the model."""
    if _is_cf_line(pc):
        lin, sense, rhs = _compile_cf(ctx, pc)
        add_limit(ctx.network, lin - rhs, sense, 0.0, name, label=pc.raw.strip())
        return
    lhs_lin, lhs_c = _combine(ctx, pc.lhs)
    rhs_lin, rhs_c = _combine(ctx, pc.rhs)
    # A literal number next to an energy term (gen / emissions / load_shed) is an
    # absolute whole-run budget (MWh, tCO2). Under rolling horizon each window may
    # only spend its share of it — the same apportioning as the structured path.
    # Capacity (MW) is a stock and scale-free; shares have no literal to scale.
    energy = any(_over_time(ctx, t) for t in (*pc.lhs, *pc.rhs))
    if energy and ctx.window_fraction != 1.0:
        literal = sum(t.coef for t in pc.rhs if t.kind == "const") - sum(
            t.coef for t in pc.lhs if t.kind == "const"
        )
        shift = literal * (ctx.window_fraction - 1.0)
        rhs_c += shift
    combined = None
    if lhs_lin is not None:
        combined = lhs_lin
    if rhs_lin is not None:
        combined = (-rhs_lin) if combined is None else (combined - rhs_lin)
    if combined is None:
        raise ValueError("constraint has no decision variables")
    if energy:
        add_limit(ctx.network, combined, pc.sense, rhs_c - lhs_c, name, label=pc.raw.strip())
    else:
        _add(model, combined, pc.sense, rhs_c - lhs_c, name)


def _spec_to_parsed(spec: dict, idx: int) -> ParsedConstraint:
    """Convert a JSON constraint spec into a ParsedConstraint.

    Spec shape: ``{lhs: [{coef, kind, carrier?, column?, values?, where?, component?, attribute?}], sense, rhs: [...]}``.
    """
    sense = spec.get("sense")
    if sense not in _SENSES:
        raise DslParseError(idx, f"sense must be one of {', '.join(_SENSES)}")

    def terms(side: object) -> list[Term]:
        out: list[Term] = []
        for t in (side or []):  # type: ignore[union-attr]
            kind = t.get("kind")
            if kind not in ("gen", "cap", "cf", "emissions", "load_shed", "of", "const"):
                raise DslParseError(idx, f"unknown term kind '{kind}'")
            values = t.get("values")
            if values is not None:
                values = [str(v) for v in values]
                if not values:
                    raise DslParseError(idx, "'values' must be a non-empty list")
            column = t.get("column")
            if column is not None and values is None:
                raise DslParseError(idx, "term with 'column' must also provide 'values'")
            where = t.get("where")
            if where is not None:
                if not where or not all(isinstance(w, dict) and w.get("column") and w.get("values") for w in where):
                    raise DslParseError(idx, "'where' must be a list of {column, values}, each with a value")
                where = [{"column": str(w["column"]), "values": [str(v) for v in w["values"]]} for w in where]
            if kind == "of" and not (t.get("component") and t.get("attribute")):
                raise DslParseError(idx, "a term of kind 'of' needs 'component' and 'attribute'")
            out.append(Term(float(t.get("coef", 1.0)), kind, t.get("carrier"), column, values, where, t.get("component"), t.get("attribute")))
        return out

    return ParsedConstraint(
        line_no=idx,
        raw=str(spec.get("id") or f"spec {idx}"),
        lhs=terms(spec.get("lhs")),
        sense=sense,
        rhs=terms(spec.get("rhs")),
    )


def text_beside_specs(specs: list[dict], text: str) -> str:
    """The lines of the text that no spec states already, each on its own line number. A run that carries both applies both, once."""

    def key(pc: ParsedConstraint) -> str:
        return repr((pc.lhs, pc.sense, pc.rhs))

    stated = set()
    for idx, spec in enumerate(specs, start=1):
        try:
            stated.add(key(_spec_to_parsed(spec, idx)))
        except (DslParseError, TypeError, ValueError, AttributeError):
            continue  # reported where the specs are applied
    out = []
    for n0, raw in enumerate(text.splitlines(), start=1):
        try:
            known = bool(stated) and key(parse_line(raw.split("#", 1)[0].strip(), n0)) in stated
        except DslParseError:
            known = False
        out.append("" if known else raw)
    return "\n".join(out)


def apply_dsl_constraints(
    n: pypsa.Network,
    text: str,
    emissions_factors: dict[str, float],
    notes: list[str],
    snapshots: object | None = None,
    skip: frozenset[int] = frozenset(),
    workbook: dict[str, Any] | None = None,
) -> None:
    """Parse and apply the DSL text to ``n.model``.

    ``skip`` holds line numbers already written as native ``GlobalConstraint`` rows (:mod:`.native_routing`).

    A line whose selector matches nothing is skipped with a note; a parse or
    compile failure raises HTTP 400 once every line has been tried.

    ``snapshots`` is the window being optimised (rolling horizon); weights/hours
    are scoped to it so ``gen``/``cf`` terms match the dispatch variable's span.
    """
    if not text or not text.strip():
        return
    ctx = build_model_context(n, emissions_factors, snapshots)
    ctx.workbook = workbook  # the columns of the user, for the selectors
    failures: list[str] = []
    for n0, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line or n0 in skip:
            continue
        name = f"dsl_{n0}"
        try:
            pc = parse_line(line, n0)
            _apply_parsed(ctx, pc, n.model, name)
            notes.append(f"DSL line {n0}: '{pc.raw}' added.")
        except DslParseError as exc:
            notes.append(f"DSL line {n0}: parse error — {exc.message}")
            failures.append(f"DSL line {n0}: parse error — {exc.message}")
        except ConstraintSkipped as exc:
            notes.append(f"DSL line {n0}: could not be added — {exc}")
        except Exception as exc:  # noqa: BLE001 — collected, then the run is refused
            notes.append(f"DSL line {n0}: could not be added — {exc}")
            failures.append(f"DSL line {n0}: {exc}")
    raise_on_compile_failures(failures)


def apply_constraint_specs(
    n: pypsa.Network,
    specs: list[dict],
    emissions_factors: dict[str, float],
    notes: list[str],
    snapshots: object | None = None,
    skip: frozenset[int] = frozenset(),
    workbook: dict[str, Any] | None = None,
) -> None:
    """Apply a structured JSON constraint spec list to ``n.model``.

    ``skip`` holds 1-based spec numbers already written as native ``GlobalConstraint`` rows.

    This is the canonical wire format the frontend sends; the text DSL is only a
    convenience that compiles to the same shape. A spec whose selector matches
    nothing is skipped with a note; a parse or compile failure raises HTTP 400.
    ``snapshots`` scopes weights/hours to the rolling-horizon window.
    """
    if not specs:
        return
    ctx = build_model_context(n, emissions_factors, snapshots)
    ctx.workbook = workbook  # the columns of the user, for the selectors
    failures: list[str] = []
    for idx, spec in enumerate(specs, start=1):
        if idx in skip:
            continue
        name = f"spec_{idx}"
        try:
            pc = _spec_to_parsed(spec, idx)
            _apply_parsed(ctx, pc, n.model, name)
            notes.append(f"Constraint spec {idx}: '{pc.raw}' added.")
        except DslParseError as exc:
            notes.append(f"Constraint spec {idx}: parse error — {exc.message}")
            failures.append(f"Constraint spec {idx}: parse error — {exc.message}")
        except ConstraintSkipped as exc:
            notes.append(f"Constraint spec {idx}: could not be added — {exc}")
        except Exception as exc:  # noqa: BLE001 — collected, then the run is refused
            notes.append(f"Constraint spec {idx}: could not be added — {exc}")
            failures.append(f"Constraint spec {idx}: {exc}")
    raise_on_compile_failures(failures)
