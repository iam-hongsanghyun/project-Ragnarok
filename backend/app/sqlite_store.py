"""Compatibility shim: ``backend.app.sqlite_store`` is ``backend.app.core.session.sqlite_store``.

Kept for scripts outside this repository that write project files with ``build_file``, also without PyPSA
installed. It hands out the real module itself, so every name in it works. Code in this repository imports
the real one.
"""
import sys

from .core.session import sqlite_store

sys.modules[__name__] = sqlite_store
