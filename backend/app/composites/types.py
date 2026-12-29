"""The register of plant types: which part of the power system brings which type, and what the builder asks a type for.

The builder (this folder) knows no type. A part describes each of its types as a :class:`PlantType` and registers it in the ``hooks.py`` of its folder,
which :mod:`backend.app.hook_registry.module_hooks` finds and loads. Without a part the builder still works, without its types.

* ``backend/component/generation/plants``: ``generator``, ``ccgt``, ``ocgt``, ``cofiring_simple``, ``cofiring_network``, ``hydro_cascade``
* ``backend/component/storage/plants``: ``bess``, ``pumped_hydro``
* ``backend/component/demand/p2x``: ``p2x``
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from backend.app.hook_registry.table import use

module_hooks = use("hook_registry.module_hooks")

if TYPE_CHECKING:
    from .registry import Ctx
    from .results import PlantRead

Spec = dict[str, Any]


class PlantError(ValueError):
    """A bad plant request (unknown plant, type or part, name clash, no registry to edit from)."""


@dataclass(frozen=True)
class PlantType:
    """One plant type.

    Attributes:
        id: the name the API, MCP and the sheets use.
        part: the folder of ``backend/`` that registers it (``generation``, ``storage``, ``demand``); its view shows it.
        order: place in the lists.
        fields: the flat spec, made with :func:`.fields.field`.
        build: ``(spec, ctx, bus, discount_rate) -> extra``: queue the rows on ``ctx``, return the type's own registry fields. The rate is ``None`` when neither the
            plant nor the project states one.
        load: ``(spec, currency per EUR) -> spec patch``: the values of the technology data for this type, read only when the user asks to load them.
        upgrade: ``(registry, model) -> spec patch``: for a plant stored before version 2, the values it was built with and its spec does not state.
        not_placeable: why it cannot be copied onto buses or kept as a template; ``None``: it can.
        port_note: a sentence for the form where a connection is not what one expects.
        sheets: sheets of its own with one row per plant, which hold no component.
        supply_roles: roles of components that other plants may share, so their cost is not booked on this plant.
        prepare: ``(spec, spec as given) -> warning | None``: change the full spec in place before it is checked and built.
        merge: ``(stored spec, patch) -> spec`` for an edit; default: the patch laid over the stored spec.
        series_sheets: ``(spec) -> names`` of the time-series sheets it reads.
        series_columns: ``(registry) -> {sheet: columns}``: the time series it owns, which leave with it.
        detach_note: ``(registry) -> warning | None``: what is lost when its rows become plain rows.
        read: ``(PlantRead)``: add the results of this type to those every plant has.
    """

    id: str
    part: str
    order: int
    label: str
    description: str
    fields: list[dict[str, Any]]
    build: Callable[[Spec, Ctx, str, float | None], dict[str, Any]]
    load: Callable[[Spec, float], Spec] | None = None
    upgrade: Callable[[dict[str, Any], dict[str, list[dict[str, Any]]]], Spec] | None = None
    not_placeable: str | None = None
    port_note: str | None = None
    sheets: tuple[str, ...] = ()
    supply_roles: tuple[str, ...] = ()
    prepare: Callable[[Spec, Spec], str | None] | None = None
    merge: Callable[[Spec, Spec], Spec] | None = None
    series_sheets: Callable[[Spec], Iterable[str]] | None = None
    series_columns: Callable[[dict[str, Any]], dict[str, list[str]]] | None = None
    detach_note: Callable[[dict[str, Any]], str | None] | None = None
    read: Callable[[PlantRead], None] | None = None

    def spec(self) -> Spec:
        """The flat spec with every default."""
        return {f["key"]: f["default"] for f in self.fields}


_types: dict[str, PlantType] = {}


def register(*kinds: PlantType) -> None:
    """Add plant types (called from the ``hooks.py`` of a part). A second type with the same id is an error."""
    for kind in kinds:
        if kind.id in _types:
            raise ValueError(f"plant type {kind.id!r} is already registered by {_types[kind.id].part!r}")
        _types[kind.id] = kind


def all_types() -> dict[str, PlantType]:
    """Every registered type by id, in the order of the lists."""
    module_hooks.load_modules()
    return {k.id: k for k in sorted(_types.values(), key=lambda k: (k.order, k.id))}


def parts() -> list[str]:
    """The parts that registered a type."""
    return list(dict.fromkeys(k.part for k in all_types().values()))


def of_part(part: str | None) -> dict[str, PlantType]:
    """The types of one part, or every type for ``None``.

    Raises:
        PlantError: no part of that name has plant types; the message lists those that do.
    """
    found = all_types()
    if part is None:
        return found
    if part not in parts():
        raise PlantError(f"Unknown part {part!r}. Parts with plant types: {parts()}.")
    return {k: v for k, v in found.items() if v.part == part}


def get(type_id: Any, part: str | None = None) -> PlantType:
    """The type ``type_id``; with ``part``, only if that part registered it.

    Raises:
        PlantError: unknown type or part, or a type of another part.
    """
    allowed, found = of_part(part), all_types()
    if type_id not in found:
        raise PlantError(f"Unknown plant type {type_id!r}. Options: {list(allowed)}.")
    if type_id not in allowed:
        raise PlantError(f"Plant type {type_id!r} belongs to {found[type_id].part!r}, not to {part!r}. Options: {list(allowed)}.")
    return found[type_id]


def find(type_id: Any) -> PlantType | None:
    """The type ``type_id``, or ``None``: a plant from a file has none, and its part may be missing."""
    return all_types().get(type_id)


def own_sheets() -> set[str]:
    """The sheets of :attr:`PlantType.sheets` of every type."""
    return {s for k in all_types().values() for s in k.sheets}
