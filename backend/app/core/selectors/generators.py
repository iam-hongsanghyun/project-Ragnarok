"""A group of generators by name: a carrier, or ``column=value`` joined by ``&``, a value's alternatives by ``|``.

``fuel=coal&region=north`` is the generators whose columns hold these values. A column that a generator does not carry (or leaves blank) is
read from its bus, so a ``region`` written on the buses groups the generators on them.
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd
from fastapi import HTTPException


def _blank(value: Any) -> bool:
    return value is None or value == "" or (isinstance(value, float) and math.isnan(value))


def parse_group(key: str) -> list[tuple[str, set[str]]] | None:
    """A selector column ``col=a|b&col2=c`` as ``[(col, {a, b}), (col2, {c})]``; ``None`` for a plain carrier name."""
    if "=" not in key:
        return None
    out: list[tuple[str, set[str]]] = []
    for part in key.split("&"):
        col, _, vals = part.partition("=")
        col = col.strip()
        if not col or not vals.strip():
            raise HTTPException(status_code=400, detail=f"Output limit column {key!r}: each part must be column=value.")
        out.append((col, {v.strip() for v in vals.split("|") if v.strip()}))
    return out


def model_frames(model: dict[str, Any] | None, network: Any = None) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    """Generators and buses with every column the sheets wrote (``fuel``, ``region`` …), indexed by name.

    The PyPSA network keeps only the schema's attributes, so a selector reads the model's own rows; with ``network``
    the generators are those the network holds (a transform or window may have dropped some).
    """
    def frame(sheet: str) -> pd.DataFrame:
        rows = [r for r in ((model or {}).get(sheet) or []) if isinstance(r, dict) and not _blank(r.get("name"))]
        df = pd.DataFrame(rows)
        return df.set_index(df["name"].astype(str)) if not df.empty else df

    gens, buses = frame("generators"), frame("buses")
    if network is not None:
        idx = network.generators.index.astype(str)
        gens = gens.reindex(idx) if not gens.empty else pd.DataFrame(index=idx)
        for col in ("carrier", "bus"):  # the network's own values where the model row is missing
            if col in network.generators:
                own = network.generators[col].astype(object)
                own.index = idx
                gens[col] = gens[col].where(gens[col].notna(), own) if col in gens else own
    return gens, (buses if not buses.empty else None)


def group_members(key: str, generators: pd.DataFrame, buses: pd.DataFrame | None = None) -> list[str]:
    """The generators a limit column names: a carrier, or a selector read on the generator, else on its bus."""
    sel = parse_group(key)
    if sel is None:
        return generators.index[generators["carrier"].astype(str) == key].tolist() if "carrier" in generators else []
    keep = pd.Series(True, index=generators.index)
    for col, vals in sel:
        own = generators[col].astype(object) if col in generators else pd.Series(None, index=generators.index, dtype=object)
        if buses is not None and col in buses and "bus" in generators:
            on_bus = generators["bus"].map(buses[col]).astype(object)
            own = own.where(own.notna() & (own.astype(str).str.strip() != ""), on_bus)
        keep &= own.astype(str).isin(vals) & own.notna()
    return generators.index[keep].tolist()
