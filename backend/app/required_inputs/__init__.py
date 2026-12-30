"""What a switched-on function needs and only the user can give: stated once, asked for with one message.

Ragnarok holds the formulas and empty inputs, not the values. Each :class:`Input` of :data:`INPUTS` says what the input is, in which block of the
run options it stands, when a run needs it and where it is entered. The check before a run (:func:`missing_inputs`) and the calculation itself
(:func:`check`, :func:`value`) both read it, so the message is the same wherever it is raised::

    The largest size to try (MW) is not given. Enter it in Results > Company > ESS business case (essConfig.maxSizeMW).

An input that is no field of the run options (a column of a sheet, a field of a request) uses the same words with :func:`missing` and :func:`required`.
"""
from __future__ import annotations

from .choices import choice_refusal, unknown_choices
from .inputs import INPUTS, OUTAGE_STUDIES, Input, check, input_of, missing_inputs, refuse_unknown, value
from .message import is_given, listed, missing, required

__all__ = ["INPUTS", "OUTAGE_STUDIES", "Input", "check", "choice_refusal", "input_of", "is_given", "listed", "missing", "missing_inputs", "refuse_unknown", "required", "unknown_choices", "value"]
