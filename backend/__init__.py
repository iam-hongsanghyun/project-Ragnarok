"""The server of Ragnarok.

Python runs this file before any package below ``backend/``, whichever is imported first. So what must happen before
everything else happens here once, and no part needs a line for it:

1. ``backend/.env`` is loaded: several settings are read when a module is imported. The process environment wins.
2. pandas keeps text as NumPy objects (``backend/app/_pandas_compat.py`` says why). pandas is not imported for that,
   since the light MCP install has none: the variable is what pandas reads for this option when it is imported.
   A program in another Python environment is started with ``env_file.environ_for_other_python()``, without the variable.
"""
from __future__ import annotations

import os
import sys

from .env_file import PANDAS_STRING_VAR, load_env_file

load_env_file()

os.environ[PANDAS_STRING_VAR] = "0"
if "pandas" in sys.modules:  # it has read the variable already: ``backend.app`` sets the option itself
    from . import app as _app  # noqa: F401
