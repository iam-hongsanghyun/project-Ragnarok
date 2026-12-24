"""Compatibility shim: ``backend.app.run_store`` is ``backend.results.history.run_store``.

Kept for plugins, which import the old path (``example_plugins/ragnarok-region-analyzer``). It hands out the
real module itself, so state and replaced attributes are shared. Code in this repository imports the real one.
"""
import sys

from backend.results.history import run_store

sys.modules[__name__] = run_store
