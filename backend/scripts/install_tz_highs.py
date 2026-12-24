"""Install TZ-HiGHS next to HiGHS: ``python -m backend.scripts.install_tz_highs``.

Downloads the wheels pinned (version and SHA-256) in ``backend/requirements-tz-highs.txt`` from the
TZ-HiGHS GitHub release into ``<venv>/tz-highs`` and solves a one-row LP with HiPO to check them. The
environment's own HiGHS is not touched. Remove the folder to uninstall.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from backend.run.engine import tz_highs

REQUIREMENTS = Path(__file__).resolve().parents[1] / "requirements-tz-highs.txt"

_PROBE = """
import sys
sys.path.insert(0, sys.argv[1])
import highspy
h = highspy.Highs()
h.setOptionValue("output_flag", False)
assert h.setOptionValue("solver", "hipo") == highspy.HighsStatus.kOk, "HiPO is missing"
x, y = h.addVariable(0, 10), h.addVariable(0, 10)
h.addConstr(x + y >= 7)
h.minimize(2 * x + y)
assert abs(h.getObjectiveValue() - 7.0) < 1e-6, "wrong objective"
"""


def install() -> Path:
    """Install, check, then swap into place. Returns the folder; raises ``CalledProcessError`` on failure."""
    target = tz_highs.install_dir()
    staging = target.with_name(target.name + "-new")
    shutil.rmtree(staging, ignore_errors=True)
    try:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-deps", "--only-binary", ":all:",
             "--require-hashes", "--target", str(staging), "-r", str(REQUIREMENTS)],
            check=True,
        )
        subprocess.run([sys.executable, "-c", _PROBE, str(staging)], check=True)
        if target.exists():
            shutil.rmtree(target)
        staging.rename(target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return target


if __name__ == "__main__":
    folder = install()
    print(f"TZ-HiGHS {tz_highs.version()} installed in {folder}")
