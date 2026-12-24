from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.app.hook_registry.table import use

BACKEND_DIR = use("paths.BACKEND_DIR")

#: Hourly results that are not PyPSA attributes: a module's variable ``<Component>-<attr>``, which PyPSA writes to
#: ``n.<list_name>_t.<attr>``. ``r``: operating reserve held (MW), ``r2``, ``r3``, ... the same for further reserve products,
#: ``r_flex``, ``r2_flex``, ... that of flexible demand, ``r_plant``, ... that of a plant with
#: operating configurations. ``config_mw``: output of such a plant (MW); ``config_on_1``, ``config_mw_1``, ... on and output (MW) of its first, second, ...
#: configuration; ``config_switch_1``, ... beginning of its first, second, ... transition. Only assets with a value other than 0 are stored.
MODULE_SERIES: dict[str, re.Pattern[str]] = {
    "generators": re.compile(r"r\d*(_flex)?"), "storage_units": re.compile(r"r\d*"),
    "links": re.compile(r"r\d*_(flex|plant)|config_(mw|on|switch)_\d+|config_mw"),
}


def is_module_series(sheet: str, attr: str) -> bool:
    """Whether ``attr`` of the component ``sheet`` is an hourly result that a module adds."""
    return sheet in MODULE_SERIES and MODULE_SERIES[sheet].fullmatch(attr) is not None


def _backend_config_dir() -> Path:
    """Directory holding curated rule tables the backend owns.

    Today this is only ``network_import_policy.json`` (hand-curated and
    not derivable from PyPSA). The PyPSA schema and standard-type
    catalogues are built directly from the installed ``pypsa`` package
    at runtime — see ``backend/run/engine/pypsa_schema_builder.py`` — so there
    is no JSON file involved for those.
    """
    return BACKEND_DIR / "data" / "config"


def _network_import_policy_path() -> Path:
    return _backend_config_dir() / "network_import_policy.json"


@lru_cache(maxsize=1)
def load_pypsa_schema() -> dict[str, Any]:
    """Return the PyPSA component schema computed from the installed package.

    Sole source of truth: ``backend/run/engine/pypsa_schema_builder.build_pypsa_schema``.
    Bumping PyPSA automatically bumps the schema the next time the
    backend boots. Cached for the life of the process; call
    ``reset_cache()`` (or restart) to refresh.
    """
    build_pypsa_schema = use("engine.build_pypsa_schema")

    return build_pypsa_schema()


@lru_cache(maxsize=1)
def load_network_import_policy() -> dict[str, Any]:
    return json.loads(_network_import_policy_path().read_text(encoding="utf-8"))


def reset_cache() -> None:
    """Drop both caches so the next call re-reads disk + re-imports PyPSA."""
    load_pypsa_schema.cache_clear()
    load_network_import_policy.cache_clear()


def component_schema(sheet_name: str) -> dict[str, Any] | None:
    return load_pypsa_schema().get("components", {}).get(sheet_name)


def component_sheets() -> list[str]:
    return list(load_pypsa_schema().get("components", {}).keys())


def non_component_sheets() -> set[str]:
    """Sheets recorded in schema metadata as non-component workbook sheets."""
    meta = load_pypsa_schema().get("meta", {})
    return set(meta.get("non_component_sheets", []))


def network_runtime_import_fields() -> list[dict[str, Any]]:
    return [
        field
        for field in load_network_import_policy().get("fields", [])
        if field.get("enabled_for_runtime_import")
    ]


def input_static_attributes(sheet_name: str) -> set[str]:
    """Return attributes that may appear as a static column in the workbook.

    Includes both `storage="static"` and `storage="static_or_series"` attributes —
    the latter (e.g. `marginal_cost`, `efficiency`) can be supplied as a scalar in
    the static sheet or as a column in the time-series sheet. The pre-computed
    `input_static_attributes` field in the schema JSON only captures pure-static
    attributes, so we re-derive from the canonical `attributes` array.
    """
    component = component_schema(sheet_name)
    if not component:
        return set()
    return {
        attr["attribute"]
        for attr in component.get("attributes", [])
        if attr.get("status") == "input"
        and attr.get("storage") in ("static", "static_or_series")
    }


def input_temporal_attributes(sheet_name: str) -> set[str]:
    """Return attributes that may appear as a time-series sheet column.

    Includes both `storage="series"` and `storage="static_or_series"` attributes.
    """
    component = component_schema(sheet_name)
    if not component:
        return set()
    return {
        attr["attribute"]
        for attr in component.get("attributes", [])
        if attr.get("status") == "input"
        and attr.get("storage") in ("series", "static_or_series")
    }


def output_attributes(sheet_name: str) -> set[str]:
    component = component_schema(sheet_name)
    if not component:
        return set()
    return set(component.get("output_attributes", []))


def required_input_static_attributes(sheet_name: str) -> set[str]:
    component = component_schema(sheet_name)
    if not component:
        return set()
    return {
        attr["attribute"]
        for attr in component.get("attributes", [])
        if attr.get("status") == "input"
        and attr.get("required")
        and attr.get("storage") != "series"
    }


def bus_reference_attributes(sheet_name: str) -> list[dict[str, Any]]:
    component = component_schema(sheet_name)
    if not component:
        return []
    attrs = []
    for attr in component.get("attributes", []):
        name = str(attr.get("attribute", ""))
        if attr.get("status") != "input" or attr.get("storage") == "series":
            continue
        if name == "bus" or (name.startswith("bus") and name[3:].isdigit()):
            attrs.append(attr)
    return attrs
