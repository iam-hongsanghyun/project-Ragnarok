"""TZ-HiGHS, the optional second HiGHS build (``options.solverName = "tz-highs"``).

TransitionZero's fork of HiGHS (https://github.com/transition-zero/TZ-HiGHS, MIT) speeds up HiPO and
crossover on large energy-system LPs. It is a drop-in replacement: it installs as ``import highspy``,
so it cannot live next to HiGHS in one site-packages. It is installed into a folder of its own,
``<venv>/tz-highs`` (``python -m backend.scripts.install_tz_highs``), and :func:`activate` puts that
folder first on ``sys.path`` before ``highspy`` is imported.

A process can load only one build. That fits how Ragnarok solves: every run has its own worker
process, and linopy imports ``highspy`` lazily, at the first solve. To linopy and PyPSA the solver is
still ``highs``; every re-solve of the same run (MGA, merchant, ESS ...) uses the same build.
"""
from __future__ import annotations

import sys
from pathlib import Path

#: Value of ``options.solverName`` that selects this build.
NAME = "tz-highs"
LABEL = "TZ-HiGHS (faster HiPO)"
INSTALL_COMMAND = "python -m backend.scripts.install_tz_highs"


class SolverBuildError(RuntimeError):
    """The requested HiGHS build cannot be used in this process."""


def install_dir() -> Path:
    """Folder the TZ-HiGHS wheels are unpacked in, inside the running environment."""
    return Path(sys.prefix) / "tz-highs"


def is_installed() -> bool:
    """Whether TZ-HiGHS is installed for this environment (looks at the folder, imports nothing)."""
    folder = install_dir() / "highspy"
    return (folder / "__init__.py").is_file() and any(folder.glob("_core*"))


def is_active() -> bool:
    """Whether this process has loaded, or will load, ``highspy`` from TZ-HiGHS."""
    loaded = sys.modules.get("highspy")
    if loaded is not None:
        origin = getattr(loaded, "__file__", None)
        return origin is not None and install_dir().resolve() in Path(origin).resolve().parents
    return bool(sys.path) and sys.path[0] == str(install_dir())


def activate() -> None:
    """Make ``import highspy`` in this process mean TZ-HiGHS.

    Raises:
        SolverBuildError: TZ-HiGHS is not installed, or this process already loaded HiGHS.
    """
    if is_active():
        return
    if not is_installed():
        raise SolverBuildError(f"TZ-HiGHS is not installed here. Install it with: {INSTALL_COMMAND}")
    if "highspy" in sys.modules:
        raise SolverBuildError("This process already loaded HiGHS, so it cannot switch to TZ-HiGHS.")
    sys.path.insert(0, str(install_dir()))


def version() -> str | None:
    """Installed version, e.g. ``1.0.0 (HiGHS 1.16.0)``; ``None`` when not installed."""
    for info in install_dir().glob("tz_highspy-*.dist-info"):
        fork, _, upstream = info.name.removeprefix("tz_highspy-").removesuffix(".dist-info").partition("+highs")
        return f"{fork} (HiGHS {upstream})" if upstream else fork
    return None
