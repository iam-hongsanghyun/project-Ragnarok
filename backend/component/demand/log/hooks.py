"""The rows whose entries stand in the log of this part, and the operations of its functions."""
from __future__ import annotations

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
parts = use("log_app.parts")
with mh.part_may_be_absent():
    _ev = use("ev.on_log")  # registers its operations
with mh.part_may_be_absent():
    _flexible = use("flexible.on_log")
with mh.part_may_be_absent():
    _forecast = use("forecast.on_log")

parts.register(parts.Part(id="demand", label="Demand", owns=lambda sheet, _row: sheet == "loads", order=60))
