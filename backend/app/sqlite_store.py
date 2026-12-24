"""Compatibility shim: ``backend.app.sqlite_store`` is ``backend.app.session.sqlite_store``.

Kept for scripts outside this repository that write project files with ``build_file``, also without PyPSA
installed. It hands out the real module itself, so every name in it works. Code in this repository imports
the real one.
"""
import sys

from backend.app.hook_registry.table import use

sqlite_store = use("session.sqlite_store")

sys.modules[__name__] = sqlite_store
