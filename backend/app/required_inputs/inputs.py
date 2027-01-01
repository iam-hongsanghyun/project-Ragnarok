"""The required inputs of the run options, each stated once (see the package)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.app.hook_registry.table import use

from .choices import unknown_choices, unknown_in, unknown_names_in
from .message import is_given, missing, required
from .numbers import wrong_numbers
from .when import Need, always

statements = use("hook_registry.statements")

Block = dict[str, Any]


@dataclass(frozen=True)
class Input:
    """One required input.

    Attributes:
        block: options block it stands in; a dot leads into a block of that block (``marketSimConfig.strategic``).
        keys: its field. Several: one of them is enough.
        what: what it is, with its unit, as a sentence begins with it.
        place: where the screen has it.
        when: ``(block, model)``: whether a run with the block switched on needs it. ``None``: only the calculation can tell (which units lack a value
            of their own, whether demand is unserved), and it asks for it itself.
        per_unit: where each unit may state a value of its own instead.
        switch: the field that switches the block on; blank: the block counts as soon as it holds anything.
        verb: "are" for a name in the plural.
    """

    block: str
    keys: tuple[str, ...]
    what: str
    place: str
    when: Need | None = always
    per_unit: str = ""
    switch: str = "enabled"
    verb: str = "is"

    @property
    def field(self) -> str:
        """The key an agent sets: ``essConfig.maxHours``."""
        return f"{self.block}.{' or '.join(self.keys)}"

    @property
    def where(self) -> str:
        place = f"{self.place} ({self.field})"
        return f"{self.per_unit}, or once for all in {place}" if self.per_unit else place

    def given(self, cfg: Block) -> bool:
        return any(is_given(cfg.get(key)) and cfg[key] != [] for key in self.keys)

    def error(self, of: str = "", why: str = "") -> ValueError:
        """The error for the missing input. ``of``: the units that lack it. ``why``: what makes the run need it, where that is not plain."""
        said = missing(f"{self.what} of {of}" if of else self.what, self.where, self.verb)
        return ValueError(f"{said} It is needed because {why}.") if why else said


def stated_inputs() -> tuple[Input, ...]:
    """Every required input, as the modules state them (``required`` of their run settings)."""
    return tuple(i for s in statements.run_settings().values() for i in s.required)


# ── reading ──────────────────────────────────────────────────────────────────


def input_of(block: str, key: str) -> Input:
    """The statement of one input; of an input that no module states (its module is gone), the key itself."""
    return input_at(f"{block}.{key}") or Input(block, (key,), key, "the run settings")


def input_at(field: str) -> Input | None:
    """The statement of the option ``field`` (``merchantConfig.priceSource``), where it has one."""
    block, _, key = field.rpartition(".")
    return next((i for i in stated_inputs() if i.block == block and key in i.keys), None)


def _faults(block: str, cfg: Block, model: dict[str, Any] | None) -> list[ValueError]:
    return [i.error() for i in stated_inputs() if i.block == block and i.when is not None and i.when(cfg, model or {}) and not i.given(cfg)]


def check(block: str, cfg: Block, model: dict[str, Any] | None = None) -> None:
    """Refuse a block in use that lacks an input or holds an unknown choice. The caller knows that it is switched on.

    Raises:
        ValueError: one sentence for each of them.
    """
    if faults := [*unknown_in(block, cfg), *map(str, _faults(block, cfg, model))]:
        raise ValueError(" ".join(faults))


def refuse_unknown(block: str, cfg: Block) -> None:
    """Refuse a block in use that holds an unknown choice or a name it does not have, whatever else it lacks (``ValueError``)."""
    if faults := [*unknown_names_in(block, cfg), *unknown_in(block, cfg)]:
        raise ValueError(" ".join(faults))


def value(block: str, cfg: Block, key: str, why: str = "") -> float:
    """The number of an input that the calculation needs now. Raises ``ValueError`` with its statement when it is blank or no number."""
    found = input_of(block, key)
    if not is_given(cfg.get(key)):
        raise found.error(why=why)
    return required(cfg[key], found.what, found.where, found.verb)


def _in_use(options: dict[str, Any], block: str, switch: str) -> Block | None:
    found: Any = options
    for name in block.split("."):
        found = found.get(name)
        if not isinstance(found, dict) or not (found.get(switch) if switch else found):
            return None
    return found


def missing_inputs(options: dict[str, Any], model: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None) -> list[str]:
    """One sentence for each input that a run with these options needs and does not have, or that holds an unknown choice or a value that is no number it can use (empty = nothing to say).

    Args:
        options: a run's options.
        model: the workbook rows; without them what depends on the model is not asked for.
        scenario: the scenario of the run, for the choices of its constraints.
    """
    out = [*unknown_choices(options, scenario), *wrong_numbers(options, scenario)]
    for block, switch in dict.fromkeys((i.block, i.switch) for i in stated_inputs()):
        if (cfg := _in_use(options, block, switch)) is not None:
            out += [str(fault) for fault in _faults(block, cfg, model)]
    return out
