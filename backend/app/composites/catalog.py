"""The composite plant builder: ``build_plant`` (the one entry the API, the MCP tools and the UI share), edit, place, detach, sync and templates.

The types are not here: each part registers its own (:mod:`.types`). Every plant is added with **a bus and a capacity** (fixed MW or extendable) plus a few
fields of its own. A value the build needs and the user did not give is refused by name; any other is absent or neutral (:mod:`.technologies`). The spec is flat so a
form, a JSON body and an MCP call are the same object.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from backend.app.hook_registry.table import use

from . import types
from .fields import default_ac_bus, num, opt
from .registry import (
    PLANT_COLUMN,
    REGISTRY_SHEET,
    Ctx,
    PlantError,
    apply_change,
    check_plant_id,
    delete_change,
    merge_spec,
    next_plant_id,
    plant_rows,
    registry_map,
    registry_row,
)

fragment_merge = use("session.fragment_merge")

#: 1: a blank value of the spec stood for the one of the technology data. 2: it is absent or neutral.
SPEC_VERSION = 2
_STORED_WHEN_SET = ("h2Bus", "productBus", "designatedGenerators", "buildYear", "lifetime")
COMPOSITES_SHEET = "RAGNAROK_Composites"
TEMPLATES_SHEET = "RAGNAROK_CompositeTemplates"
#: The instance sheet's columns (PyPSA-style names) and the spec key each one edits; a column the sheet lacks is simply not edited there.
SHEET_COLUMNS: dict[str, tuple[str, str]] = {
    "bus": ("bus", "text"), "gas_bus": ("gasBus", "text"), "h2_bus": ("h2Bus", "text"), "product_bus": ("productBus", "text"),
    "designated_generators": ("designatedGenerators", "list"), "p_nom": ("pNom", "number"), "p_nom_extendable": ("extendable", "bool"),
    "p_nom_max": ("pNomMax", "number"), "build_year": ("buildYear", "number"), "lifetime": ("lifetime", "number"), "discount_rate": ("discountRate", "number"),
}


def default_spec(type_id: str) -> dict[str, Any]:
    """The flat spec with every default for ``type_id``."""
    return types.get(type_id).spec()


def list_types(part: str | None = None) -> list[dict[str, Any]]:
    """The type catalogue for the picker: id, part, label, description, fields with defaults, whether technology data can be loaded. ``part``: only the types it registered."""
    return [{"id": k.id, "part": k.part, "label": k.label, "description": k.description, "fields": k.fields, "defaults": k.spec(),
             "loadable": k.load is not None, "portNote": k.port_note, "placeable": k.not_placeable is None} for k in types.of_part(part).values()]


def build_plant(type_id: str, spec_in: dict[str, Any] | None, model: dict[str, list[dict[str, Any]]], *, plant_id: str | None = None,
                series_model: dict[str, list[dict[str, Any]]] | None = None, part: str | None = None, own_ports: frozenset[str] = frozenset(),
                project_rate: float | None = None) -> dict[str, Any]:
    """Build a plant of ``type_id`` from the flat ``spec_in`` (only the keys to change) against ``model``.

    Args:
        type_id: a registered type (:func:`.types.all_types`).
        spec_in: spec overrides (see :func:`default_spec` / :func:`list_types`).
        model: the working model (sheets -> rows); read for the bus, names, carriers and snapshots.
        plant_id: force the id (an edit re-derives under the same id); default ``spec.plantId`` or a free id of the type.
        series_model: where a hydro cascade reads its stored inflow series (an edit: the model before the old rows left); default ``model``.
        part: refuse a type that this part did not register.
        own_ports: bus carriers (lower case) for which a blank port gets a bus of its own instead of the first one of the model.
        project_rate: the discount rate of the project's Settings, used where the spec states none.

    Returns:
        ``{plantId, type, label, fragment, registry, summary, warnings, spec}``; ``fragment`` merges through
        :func:`backend.app.session.fragment_merge.merge_fragment` and already contains the registry row.

    Raises:
        PlantError: unknown type, bad bus, name clash, an invalid number, or a value the build needs and the spec does not state.
    """
    kind = types.get(type_id, part)
    keys = {f["key"] for f in kind.fields}
    spec = {**kind.spec(), **{k: v for k, v in (spec_in or {}).items() if k in keys}}
    for key in _STORED_WHEN_SET:       # fields added later: stored only when chosen, so older plants re-derive unchanged
        if spec.get(key) in (None, "", []):
            spec.pop(key, None)
    note = kind.prepare(spec, spec_in or {}) if kind.prepare else None
    unknown = sorted(set(spec_in or {}) - keys)
    pid = check_plant_id(plant_id or spec.get("plantId") or next_plant_id(type_id, model), model)
    bus = spec.get("bus") or default_ac_bus(model)
    if not bus or not any(str(b.get("name")) == str(bus) for b in model.get("buses") or []):
        raise PlantError(f"Bus {bus!r} not found in the model; a plant needs a bus to connect to.")
    spec.update({"plantId": pid, "bus": str(bus)})
    r = float(spec["discountRate"]) if spec.get("discountRate") not in (None, "") else project_rate
    if r is not None and not 0.0 <= r < 1.0:
        raise PlantError(f"discountRate must be a fraction in [0, 1) (0.05 = 5 %), got {r!r}.")
    if "pNom" in keys and not spec.get("extendable") and num(spec.get("pNom")) <= 0:
        raise PlantError("State the capacity (pNom, MW, above 0), or tick 'Let the solver size it'.")
    if spec.get("lifetime") not in (None, "") and opt(spec["lifetime"]) is None:
        raise PlantError("The lifetime must be above 0 years; blank means no end of life, or the lifetime stated for each part.")
    ctx = Ctx(model, pid, series_model, own_ports)
    if note:
        ctx.warnings.append(note)
    if unknown:
        ctx.warnings.append(f"Ignored spec keys not used by a {type_id} plant: {unknown}.")
    try:
        extra = kind.build(spec, ctx, str(bus), r)
    except PlantError:
        raise
    except ValueError as exc:                      # bad parameter key / value or a share conversion
        raise PlantError(str(exc)) from exc
    shared: dict[str, Any] = {}                    # investment fields identical on every sub-component
    if opt(spec.get("buildYear")):
        shared["build_year"] = int(num(spec["buildYear"]))
    if opt(spec.get("lifetime")):
        shared["lifetime"] = num(spec["lifetime"])
    if shared:
        for sheet in ("generators", "links", "stores", "storage_units", "processes"):
            for row in ctx.sheets.get(sheet, []):
                row.update(shared)
    registry = {
        "version": SPEC_VERSION, "plantId": pid, "type": type_id, "label": f"{kind.label} {pid}", "bus": str(bus),
        "spec": spec, "extendable": bool(spec.get("extendable")), "discountRate": r, "components": list(ctx.components), **extra,
    }
    if ctx.filled:
        registry["filled"] = ctx.filled
    ctx.sheets[REGISTRY_SHEET].append(registry_row(registry))
    ctx.sheets[COMPOSITES_SHEET].append(composite_row(registry))
    fragment = ctx.fragment()
    fragment.update(ctx.extra_fragment)
    return {"plantId": pid, "type": type_id, "label": registry["label"], "fragment": fragment, "registry": registry,
            "summary": ctx.summary, "warnings": ctx.warnings, "spec": spec}


def stored_spec(reg: dict[str, Any], model: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """The spec of a stored plant. One of version 1 left blank what the technology data then filled in: those values are stated in it, so nothing changes by itself."""
    spec = dict(reg.get("spec") or {})
    kind = types.find(reg.get("type"))
    if int(num(reg.get("version"), 1)) >= SPEC_VERSION or kind is None:
        return spec
    if spec.get("discountRate") in (None, "") and "discountRate" in spec and reg.get("discountRate") is not None:
        spec["discountRate"] = reg["discountRate"]
    if kind.upgrade is None:
        return spec
    keys = {f["key"] for f in kind.fields}
    return merge_spec(kind.upgrade(reg, model), {k: v for k, v in spec_of_values(spec).items() if k in keys})


def spec_of_values(spec: dict[str, Any]) -> dict[str, Any]:
    """``spec`` without its blank values."""
    return {k: v for k, v in spec.items() if v is not None and v != ""}


def edit_plant(model: dict[str, list[dict[str, Any]]], plant_id: str, patch: dict[str, Any] | None, *, project_rate: float | None = None) -> dict[str, Any]:
    """Re-derive plant ``plant_id`` from its stored spec with ``patch`` laid over it.

    Returns the change set of :mod:`registry` (``remove`` the old rows, ``release`` shared ones, merge the new ``fragment``) plus
    the build's ``registry`` / ``summary`` / ``warnings``.

    Raises:
        PlantError: no such plant, or it has no registry row (imported from a file: delete and add it again).
    """
    reg = registry_map(model).get(plant_id)
    if reg is None:
        raise PlantError(f"Plant {plant_id!r} has no registry row (it was imported without one), so it cannot be edited: delete it and add it again.")
    change = delete_change(model, plant_id)
    base = apply_change(model, change)
    spec = (types.get(reg["type"]).merge or merge_spec)(stored_spec(reg, model), dict(patch or {}))
    own = frozenset(str(b.get("carrier") or "").strip().lower() for b in model.get("buses") or [] if str(b.get("name")) in change["remove"].get("buses", []))
    built = build_plant(reg["type"], spec, base, plant_id=plant_id, series_model=model, own_ports=own, project_rate=project_rate)
    return {**change, "fragment": built["fragment"], "plantId": plant_id, "type": reg["type"], "registry": built["registry"],
            "summary": built["summary"], "warnings": built["warnings"], "spec": built["spec"]}


# ── the instance sheet: one visible row per composite, editable as ONE asset ─────────────────────────────────────


def composite_row(registry: dict[str, Any]) -> dict[str, Any]:
    """The ``RAGNAROK_Composites`` row of a built composite: its name, type, ports, size and shared investment fields.

    The row is the user's surface (a normal sheet in the Model tables); :func:`sync_composites` re-expands the children when a cell differs
    from the stored spec. A blank cell is a value that is not stated.
    """
    spec = registry["spec"]
    row: dict[str, Any] = {"name": registry["plantId"], "type": registry["type"], "template": spec.get("template") or ""}
    for col, (key, kind) in SHEET_COLUMNS.items():            # every column, blank when unset, in this fixed order: the user can fill a blank cell
        v = spec.get(key)
        if kind == "list":
            row[col] = ",".join(str(x) for x in v) if isinstance(v, list) else ""
        else:
            row[col] = "" if v is None else v
    row[PLANT_COLUMN] = registry["plantId"]                    # owner tag last: the grid's last column, not something to edit
    return row


def _parse_cell(raw: Any, kind: str) -> Any:
    """A sheet cell as a spec value (None = blank): numbers parsed, bool from true/false/1/0, a list from a comma list."""
    if raw is None or (isinstance(raw, float) and math.isnan(raw)) or str(raw).strip() == "":
        return [] if kind == "list" else None
    if kind == "number":
        try:
            return float(raw)
        except (TypeError, ValueError) as exc:
            raise PlantError(f"Cell {raw!r} must be a number.") from exc
    if kind == "bool":
        return raw if isinstance(raw, bool) else str(raw).strip().lower() in ("true", "1", "yes")
    if kind == "list":
        return [x.strip() for x in str(raw).split(",") if x.strip()]
    return str(raw).strip()


def _same(a: Any, b: Any, kind: str) -> bool:
    if kind == "number":
        return (a is None and b in (None, "")) or (b is None and a in (None, "")) or (a is not None and b not in (None, "") and abs(float(a) - float(b)) < 1e-9)
    if kind == "list":
        return list(a or []) == list(b or [])
    if kind == "bool":
        return bool(a) == bool(b)
    return (a or None) == (b or None)


def sheet_patches(model: dict[str, list[dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    """``{plantId: spec patch}`` for every ``RAGNAROK_Composites`` row whose cells differ from the stored spec (rows of unknown plants are ignored).

    Raises:
        PlantError: a cell cannot be parsed.
    """
    regs = registry_map(model)
    out: dict[str, dict[str, Any]] = {}
    for row in model.get(COMPOSITES_SHEET) or []:
        pid = str(row.get("name") or "")
        reg = regs.get(pid)
        if reg is None:
            continue
        patch: dict[str, Any] = {}
        for col, (key, kind) in SHEET_COLUMNS.items():
            if col not in row:
                continue
            new = _parse_cell(row.get(col), kind)
            if not _same(new, reg["spec"].get(key), kind):
                patch[key] = new
        if patch:
            out[pid] = patch
    return out


def _combine(model_fragments: list[dict[str, Any]]) -> dict[str, Any]:
    """One fragment from several (rows merged by name, like the fragment merge does)."""
    acc: dict[str, list[dict[str, Any]]] = {}
    for frag in model_fragments:
        acc = fragment_merge.merge_fragment(acc, frag)
    return {"sheets": {s: r for s, r in acc.items() if isinstance(r, list) and r}}


def sync_composites(model: dict[str, list[dict[str, Any]]], *, project_rate: float | None = None) -> dict[str, Any]:
    """Re-expand every composite whose sheet row was edited: one combined change set (remove the old children, merge the new ones).

    Returns ``{plantIds, patches, added, change}``; ``change`` is None when no row differs. ``added`` = composites of an older workbook that
    had no sheet row yet: their row is written (the migration; nothing is re-derived for them).
    """
    patches = sheet_patches(model)
    have = {str(r.get("name")) for r in model.get(COMPOSITES_SHEET) or []}
    missing = [composite_row(reg) for pid, reg in registry_map(model).items() if pid not in have]     # a workbook from before the sheet existed
    if not patches and not missing:
        return {"plantIds": [], "patches": {}, "added": [], "change": None, "warnings": []}
    working, remove, release, clear, frags, warnings = model, {}, [], [], [], []
    if missing:
        frags.append({"sheets": {COMPOSITES_SHEET: missing}})
    for pid, patch in patches.items():
        change = edit_plant(working, pid, patch, project_rate=project_rate)
        working = apply_change(working, change)
        for sheet, names in change["remove"].items():
            remove[sheet] = sorted(set(remove.get(sheet, [])) | set(names))
        release.extend(change["release"])
        clear.extend(change.get("clear") or [])
        frags.append(change["fragment"])
        warnings.extend(f"{pid}: {w}" for w in change["warnings"])
    return {"plantIds": list(patches), "patches": patches, "added": [r["name"] for r in missing], "warnings": warnings,
            "change": {"remove": remove, "release": release, **({"clear": clear} if clear else {}), "fragment": _combine(frags), "kept": {"buses": [], "carriers": []}}}


def _refuse_unplaceable(type_id: str) -> None:
    kind = types.find(type_id)
    if kind is not None and kind.not_placeable:
        raise PlantError(kind.not_placeable)


def place_plants(type_id: str, spec_in: dict[str, Any] | None, buses: list[str], model: dict[str, list[dict[str, Any]]], *,
                 prefix: str | None = None, share_ports: bool = False, part: str | None = None, project_rate: float | None = None) -> dict[str, Any]:
    """Build one instance of ``type_id`` per bus in ``buses`` (copy-paste placement), each named ``<prefix>_<bus>`` and editable alone.

    Args:
        type_id: plant type.
        spec_in: the template spec (ports, size, investment fields); ``bus`` / ``plantId`` are set per instance.
        buses: electricity buses to place on (distinct).
        model: the working model.
        prefix: instance name prefix (default the type id).
        share_ports: False (default) = every instance gets its OWN fuel / H2 / product buses: the fuel ports of the template are dropped and each
            instance is built against the original model, so what it creates is its own. True = the template's fuel / H2 / product ports are
            kept and instances are built one after the other, so later ones reuse what the first created.
        part: refuse a type that this part did not register.
        project_rate: the discount rate of the project's Settings.

    Returns:
        ``{plantIds, instances, fragment, warnings}``; ``fragment`` merges through the fragment merge.

    Raises:
        PlantError: no buses, a bus not in the model, or a name clash.
    """
    if part is not None:
        types.get(type_id, part)
    _refuse_unplaceable(type_id)
    if not buses or len(set(buses)) != len(buses):
        raise PlantError("Pick at least one bus, each once.")
    base = re.sub(r"[^A-Za-z0-9_]", "_", prefix or type_id)
    kind = types.find(type_id)
    ports = [f["key"] for f in (kind.fields if kind else []) if f.get("port") and f["key"] != "bus" and f["kind"] == "bus"]
    working, frags, instances, warnings, ids = model, [], [], [], []
    own = frozenset() if share_ports else frozenset(str(b.get("carrier") or "").strip().lower() for b in model.get("buses") or [])
    for bus in buses:
        pid = f"{base}_{re.sub(r'[^A-Za-z0-9_]', '_', str(bus))}"
        if pid in ids:
            raise PlantError(f"Two buses give the same instance name {pid!r}.")
        spec = {**(spec_in or {}), "bus": bus, "plantId": pid}
        if not share_ports:
            for k in ports:
                spec.pop(k, None)
        built = build_plant(type_id, spec, working if share_ports else model, own_ports=own, project_rate=project_rate)
        frags.append(built["fragment"])
        ids.append(pid)
        instances.append({"plantId": pid, "bus": bus, "rowCounts": {s: len(r) for s, r in built["fragment"]["sheets"].items() if not s.startswith("RAGNAROK")}})
        warnings.extend(f"{pid}: {w}" for w in built["warnings"])
        if share_ports:
            working = fragment_merge.merge_fragment(working, built["fragment"])
    return {"plantIds": ids, "instances": instances, "fragment": _combine(frags), "warnings": warnings}


def detach_change(model: dict[str, list[dict[str, Any]]], plant_id: str) -> dict[str, Any]:
    """Turn composite ``plant_id`` into plain rows: its children keep every value but lose the owner tag; the registry and sheet rows go."""
    rows = plant_rows(model, plant_id)
    if not rows:
        raise PlantError(f"No composite {plant_id!r} in the model.")
    remove = {s: [plant_id] for s in (REGISTRY_SHEET, COMPOSITES_SHEET) if plant_id in rows.get(s, [])}
    release = [{"sheet": s, "name": n} for s, names in rows.items() if s not in remove for n in names]
    reg = registry_map(model).get(plant_id) or {}
    kind = types.find(reg.get("type"))
    note = kind.detach_note(reg) if kind is not None and kind.detach_note else None
    warnings = [note] if note else []
    # What the plant had filled in a row of the user now belongs to the model, so no other plant may take it away later.
    settled = reg.get("filled") or []
    others = [{**r, "filled": left} for pid, r in registry_map(model).items() if pid != plant_id
              and len(left := [f for f in r.get("filled") or [] if f not in settled]) < len(r.get("filled") or [])]
    if others:
        remove[REGISTRY_SHEET] = [*remove.get(REGISTRY_SHEET, []), *(r["plantId"] for r in others)]
    fragment = {"sheets": {REGISTRY_SHEET: [registry_row(r) for r in others]}} if others else None
    return {"plantId": plant_id, "remove": remove, "release": release, "fragment": fragment, "kept": {"buses": [], "carriers": []}, "warnings": warnings}


# ── templates: a composite's settings kept as a reusable row of RAGNAROK_CompositeTemplates ──────────────────────

_TEMPLATE_DROP = ("plantId", "bus")          # a template is placed per bus under a new name, so it carries neither


def list_templates(model: dict[str, list[dict[str, Any]]], part: str | None = None) -> list[dict[str, Any]]:
    """The saved templates: ``{name, type, spec}`` per ``RAGNAROK_CompositeTemplates`` row (a row whose spec is unreadable is listed with ``spec: None``).

    ``part``: only the templates of a type that this part registered.
    """
    shown = None if part is None else types.of_part(part)
    out = []
    for row in model.get(TEMPLATES_SHEET) or []:
        if shown is not None and str(row.get("type") or "") not in shown:
            continue
        try:
            spec = json.loads(str(row.get("spec") or ""))
        except (TypeError, ValueError):
            spec = None
        out.append({"name": str(row.get("name") or ""), "type": str(row.get("type") or ""), "spec": spec if isinstance(spec, dict) else None})
    return out


def save_template_change(model: dict[str, list[dict[str, Any]]], plant_id: str, name: str | None = None) -> dict[str, Any]:
    """Change set that stores composite ``plant_id``'s spec as template ``name`` (default ``<plant_id>_template``; an existing row of that name is replaced).

    Raises:
        PlantError: no such composite, or one imported without a registry row (no spec to keep).
    """
    reg = registry_map(model).get(plant_id)
    if reg is None:
        raise PlantError(f"No editable composite {plant_id!r} (a template needs the stored spec of a composite built here)..")
    _refuse_unplaceable(reg["type"])
    tname = (name or f"{plant_id}_template").strip()
    if not tname:
        raise PlantError("Template name is empty.")
    spec = {k: v for k, v in stored_spec(reg, model).items() if k not in _TEMPLATE_DROP}
    replaced = any(str(r.get("name")) == tname for r in model.get(TEMPLATES_SHEET) or [])
    return {"template": tname, "replaced": replaced, "remove": {TEMPLATES_SHEET: [tname]} if replaced else {}, "release": [],
            "fragment": {"sheets": {TEMPLATES_SHEET: [{"name": tname, "type": reg["type"], "spec": json.dumps(spec, sort_keys=True)}]}},
            "kept": {"buses": [], "carriers": []}, "warnings": []}


def delete_template_change(model: dict[str, list[dict[str, Any]]], name: str) -> dict[str, Any]:
    """Change set that deletes template ``name``; composites already placed from it are untouched.

    Raises:
        PlantError: no template of that name (the message lists the saved ones).
    """
    have = [str(r.get("name")) for r in model.get(TEMPLATES_SHEET) or []]
    if name not in have:
        raise PlantError(f"No template {name!r}; saved templates: {have or 'none'}.")
    return {"template": name, "remove": {TEMPLATES_SHEET: [name]}, "release": [], "fragment": None, "kept": {"buses": [], "carriers": []}, "warnings": []}


def place_source(model: dict[str, list[dict[str, Any]]], type_id: str | None, spec: dict[str, Any] | None,
                 from_plant: str | None, template: str | None) -> tuple[str, dict[str, Any], str | None]:
    """Resolve what to place: an existing composite's stored spec, a saved template, or an explicit ``type_id`` + ``spec``.

    Returns:
        ``(type, spec, default_prefix)``; exactly one source must be given.

    Raises:
        PlantError: none or several sources, or an unknown composite / template.
    """
    given = [x for x, v in (("type", type_id), ("fromPlant", from_plant), ("template", template)) if v]
    if len(given) != 1:
        raise PlantError(f"Give exactly one source of what to place: type (+ spec), fromPlant or template; got {given or 'none'}.")
    if from_plant:
        reg = registry_map(model).get(from_plant)
        if reg is None:
            raise PlantError(f"No editable composite {from_plant!r} to copy; valid: {sorted(registry_map(model))}.")
        return reg["type"], {k: v for k, v in stored_spec(reg, model).items() if k not in _TEMPLATE_DROP}, from_plant
    if template:
        found = next((t for t in list_templates(model) if t["name"] == template), None)
        if found is None:
            raise PlantError(f"No template {template!r}; saved templates: {[t['name'] for t in list_templates(model)] or 'none'}.")
        if found["spec"] is None:
            raise PlantError(f"Template {template!r} has an unreadable spec (RAGNAROK_CompositeTemplates.spec must be JSON).")
        return found["type"], found["spec"], template.removesuffix("_template")
    return str(type_id), dict(spec or {}), None
