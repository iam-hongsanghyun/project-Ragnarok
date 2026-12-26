#!/usr/bin/env python3
"""Cross-platform full-test runner for Ragnarok.

Runs repository hygiene checks, linting, backend pytest suites, the end-to-end
workflow test, and frontend typecheck/unit-test/build checks with consistent
environment settings, aligned summary output, and optional JSON/Markdown reports.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

ALL_STAGES: tuple[str, ...] = ("hygiene", "lint", "backend", "e2e", "frontend")

BACKEND_GROUPS: tuple[str, ...] = (
    "app",
    "component",
    "interaction",
    "market",
    "mcp",
    "model",
    "plugins",
    "results",
    "run",
    "tools",
    "training",
)

INSTALLER_PATTERN = re.compile(r"^(Miniforge3|Mambaforge)-.*\.sh$")
MD5_PATTERN = re.compile(r"^[0-9a-fA-F]{32}$")

FRONTEND_HASH_DIRS: tuple[str, ...] = ("src", "public")
FRONTEND_HASH_FILES: tuple[str, ...] = (
    "index.html",
    "vite.config.ts",
    "package.json",
    "package-lock.json",
    "tsconfig.json",
)

E2E_TEST_RELPATH = Path("backend/tests/app/test_full_e2e_workflow.py")
FRONTEND_RELPATH = Path("frontend/Ragnarok_default")
BUILD_HASH_RELPATH = Path("build/.src_hash")
FRONTEND_HASH_SCRIPT_RELPATH = Path("scripts/frontend_src_hash.sh")


@dataclass
class StepResult:
    """Result of an individual command or sub-check inside a stage."""

    name: str
    status: str
    duration_seconds: float
    exit_code: int
    detail: str = ""


@dataclass
class StageResult:
    """Result of a top-level runner stage."""

    stage: str
    status: str
    duration_seconds: float
    exit_code: int
    detail: str = ""
    steps: list[StepResult] = field(default_factory=list)


def get_repo_root() -> Path:
    """Return the repository root directory containing this script."""
    return Path(__file__).resolve().parent.parent


def resolve_python_executable(repo_root: Path, override: str | None) -> str:
    """Resolve the Python executable to use for ruff and pytest.

    Resolution order:
    1. Explicit ``--python`` override path.
    2. ``.venv-pypsa/Scripts/python.exe`` (Windows venv).
    3. ``.venv-pypsa/bin/python`` (POSIX venv).
    4. ``sys.executable``.

    Args:
        repo_root: Absolute path to the repository root.
        override: Optional explicit path supplied via ``--python``.

    Returns:
        Path string to the selected Python executable.
    """
    if override:
        return override

    candidates = (
        repo_root / ".venv-pypsa" / "Scripts" / "python.exe",
        repo_root / ".venv-pypsa" / "bin" / "python",
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)

    return sys.executable


def resolve_node_tool(tool_name: str) -> str | None:
    """Resolve ``npm`` or ``npx`` cleanly on Windows and POSIX without shell=True.

    Args:
        tool_name: Base executable name such as ``"npm"`` or ``"npx"``.

    Returns:
        Full executable path if found on ``PATH``, otherwise ``None``.
    """
    return shutil.which(f"{tool_name}.cmd") or shutil.which(tool_name)


def parse_csv_option(raw_values: Sequence[str] | None) -> list[str]:
    """Parse comma-separated CLI option values into a deduplicated list.

    Args:
        raw_values: Raw string values from argparse (may be ``None``).

    Returns:
        Ordered list of trimmed, non-empty, deduplicated items.
    """
    if not raw_values:
        return []

    seen: set[str] = set()
    items: list[str] = []
    for raw in raw_values:
        for token in raw.split(","):
            name = token.strip()
            if name and name not in seen:
                seen.add(name)
                items.append(name)
    return items


def select_stages(only: Sequence[str], skip: Sequence[str]) -> list[str]:
    """Compute the ordered list of stages to execute.

    Args:
        only: Explicit stages to include (empty means all stages).
        skip: Stages to exclude.

    Returns:
        Ordered list of stage names to run.

    Raises:
        ValueError: If any stage name is unknown or no stages remain.
    """
    valid = set(ALL_STAGES)
    unknown_only = [s for s in only if s not in valid]
    if unknown_only:
        raise ValueError(
            f"Unknown stage(s) in --only: {', '.join(unknown_only)}. "
            f"Valid stages: {', '.join(ALL_STAGES)}."
        )
    unknown_skip = [s for s in skip if s not in valid]
    if unknown_skip:
        raise ValueError(
            f"Unknown stage(s) in --skip: {', '.join(unknown_skip)}. "
            f"Valid stages: {', '.join(ALL_STAGES)}."
        )

    base = [s for s in ALL_STAGES if s in only] if only else list(ALL_STAGES)
    skip_set = set(skip)
    selected = [s for s in base if s not in skip_set]
    if not selected:
        raise ValueError("No stages selected after applying --only/--skip.")
    return selected


def select_backend_groups(groups: Sequence[str]) -> list[str]:
    """Validate and order requested backend pytest groups.

    Args:
        groups: Optional subset of backend test subdirectories.

    Returns:
        Ordered list of backend group names.

    Raises:
        ValueError: If any requested group is not a known backend test group.
    """
    if not groups:
        return list(BACKEND_GROUPS)

    valid = set(BACKEND_GROUPS)
    unknown = [g for g in groups if g not in valid]
    if unknown:
        raise ValueError(
            f"Unknown backend group(s) in --groups: {', '.join(unknown)}. "
            f"Valid groups: {', '.join(BACKEND_GROUPS)}."
        )
    return [g for g in BACKEND_GROUPS if g in groups]


def compute_frontend_src_hash_python(
    frontend_dir: Path,
    *,
    normalize_lf: bool = True,
) -> str:
    """Compute the frontend source MD5 hash matching ``scripts/frontend_src_hash.sh``.

    Replicates:
    ``find src public -type f -print0 | LC_ALL=C sort -z | xargs -0 cat``
    followed by ``cat index.html vite.config.ts package.json package-lock.json tsconfig.json``
    piped through ``LC_ALL=C tr -d '\\r'`` into MD5.

    Args:
        frontend_dir: Path to ``frontend/Ragnarok_default``.
        normalize_lf: When ``True`` (default), strip all CR (``0x0D``) bytes to
            match ``LC_ALL=C tr -d '\\r'`` in ``scripts/frontend_src_hash.sh``
            across Windows, macOS, and Linux checkouts.

    Returns:
        Lowercase 32-character hexadecimal MD5 digest.
    """
    discovered: list[tuple[bytes, Path]] = []
    for subdir in FRONTEND_HASH_DIRS:
        root_dir = frontend_dir / subdir
        if not root_dir.is_dir():
            continue
        for current_root, dirnames, filenames in os.walk(root_dir, followlinks=False):
            # Prune symlinked directories to match `find -type f` without -L.
            current_path = Path(current_root)
            dirnames[:] = [d for d in dirnames if not (current_path / d).is_symlink()]
            for filename in filenames:
                file_path = current_path / filename
                if file_path.is_symlink() or not file_path.is_file():
                    continue
                rel_posix = file_path.relative_to(frontend_dir).as_posix()
                discovered.append((rel_posix.encode("utf-8"), file_path))

    # Match `LC_ALL=C sort -z` raw byte order across combined src/ and public/ paths.
    discovered.sort(key=lambda item: item[0])

    digest = hashlib.md5()
    for _, file_path in discovered:
        _hash_file(digest, file_path, normalize_lf=normalize_lf)

    for top_file in FRONTEND_HASH_FILES:
        file_path = frontend_dir / top_file
        if file_path.is_file() and not file_path.is_symlink():
            _hash_file(digest, file_path, normalize_lf=normalize_lf)

    return digest.hexdigest()


def _hash_file(digest: hashlib._Hash, path: Path, *, normalize_lf: bool = True) -> None:
    """Stream bytes from ``path`` into an existing hash object."""
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk.replace(b"\r", b"") if normalize_lf else chunk)


def compute_frontend_src_hash(repo_root: Path) -> tuple[str, str]:
    """Compute the frontend source hash via bash when usable, else pure Python.

    Args:
        repo_root: Repository root path.

    Returns:
        Tuple of ``(md5_hex_digest, method_label)``.
    """
    bash_exe = shutil.which("bash")
    script_path = repo_root / FRONTEND_HASH_SCRIPT_RELPATH
    if bash_exe and script_path.is_file():
        try:
            proc = subprocess.run(
                [bash_exe, str(script_path)],
                cwd=repo_root,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            candidate = proc.stdout.strip()
            if proc.returncode == 0 and MD5_PATTERN.match(candidate):
                return candidate.lower(), "bash"
        except (OSError, subprocess.SubprocessError):
            pass

    digest = compute_frontend_src_hash_python(repo_root / FRONTEND_RELPATH)
    return digest, "python"


def _format_duration(seconds: float) -> str:
    """Format elapsed seconds for human-readable tables."""
    if seconds < 60:
        return f"{seconds:.2f}s"
    minutes, rem = divmod(seconds, 60)
    return f"{int(minutes)}m {rem:05.2f}s"


def _run_subprocess(
    cmd: Sequence[str],
    cwd: Path,
    env: dict[str, str] | None = None,
) -> tuple[int, float]:
    """Execute a command while streaming output directly to stdout/stderr."""
    print(f"  $ {' '.join(cmd)}")
    start = time.monotonic()
    try:
        proc = subprocess.run(list(cmd), cwd=cwd, env=env, check=False)
        exit_code = proc.returncode
    except OSError as exc:
        print(f"  ERROR: Failed to launch command: {exc}", file=sys.stderr)
        exit_code = 127
    return exit_code, time.monotonic() - start


def _build_pytest_env() -> dict[str, str]:
    """Return a copy of the process environment configured for deterministic pytest runs."""
    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def run_hygiene_stage(repo_root: Path, fail_fast: bool) -> StageResult:
    """Run repository hygiene checks (installer binary guard and build hash stamp).

    Args:
        repo_root: Repository root path.
        fail_fast: Stop after the first failing check if ``True``.

    Returns:
        Aggregated ``StageResult`` for ``hygiene``.
    """
    print("\n=== [hygiene] Repository hygiene & build stamp ===")
    stage_start = time.monotonic()
    steps: list[StepResult] = []

    # 1. Tracked installer binary guard.
    step_start = time.monotonic()
    git_exe = shutil.which("git")
    if not git_exe:
        installer_step = StepResult(
            name="installer-guard",
            status="FAIL",
            duration_seconds=time.monotonic() - step_start,
            exit_code=127,
            detail="git executable not found on PATH",
        )
        print("  FAIL: git executable not found on PATH.")
    else:
        proc = subprocess.run(
            [git_exe, "ls-files"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        elapsed = time.monotonic() - step_start
        if proc.returncode != 0:
            installer_step = StepResult(
                name="installer-guard",
                status="FAIL",
                duration_seconds=elapsed,
                exit_code=proc.returncode,
                detail=(proc.stderr.strip() or "git ls-files failed"),
            )
            print(f"  FAIL: git ls-files exited {proc.returncode}.")
        else:
            offending = [
                line.strip()
                for line in proc.stdout.splitlines()
                if INSTALLER_PATTERN.match(line.strip())
            ]
            if offending:
                detail = f"Tracked installer(s): {', '.join(offending)}"
                installer_step = StepResult(
                    name="installer-guard",
                    status="FAIL",
                    duration_seconds=elapsed,
                    exit_code=1,
                    detail=detail,
                )
                print(f"  FAIL: {detail}")
            else:
                installer_step = StepResult(
                    name="installer-guard",
                    status="PASS",
                    duration_seconds=elapsed,
                    exit_code=0,
                    detail="No tracked Miniforge3/Mambaforge installers",
                )
                print("  PASS: No tracked Miniforge3/Mambaforge installer binaries.")
    steps.append(installer_step)

    # 2. Committed build/.src_hash check.
    if not (fail_fast and installer_step.exit_code != 0):
        step_start = time.monotonic()
        stamp_path = repo_root / BUILD_HASH_RELPATH
        if not stamp_path.is_file():
            hash_step = StepResult(
                name="build-src-hash",
                status="FAIL",
                duration_seconds=time.monotonic() - step_start,
                exit_code=1,
                detail=f"Missing {BUILD_HASH_RELPATH.as_posix()}",
            )
            print(f"  FAIL: Missing {BUILD_HASH_RELPATH.as_posix()}.")
        else:
            stamped = stamp_path.read_text(encoding="utf-8").strip().lower()
            actual, method = compute_frontend_src_hash(repo_root)
            if actual == stamped:
                elapsed = time.monotonic() - step_start
                hash_step = StepResult(
                    name="build-src-hash",
                    status="PASS",
                    duration_seconds=elapsed,
                    exit_code=0,
                    detail=f"{actual} ({method})",
                )
                print(
                    f"  PASS: build/.src_hash matches frontend sources "
                    f"({actual}, via {method})."
                )
            else:
                lf_actual = compute_frontend_src_hash_python(
                    repo_root / FRONTEND_RELPATH,
                    normalize_lf=True,
                )
                elapsed = time.monotonic() - step_start
                if lf_actual == stamped:
                    detail = (
                        f"{lf_actual} (python LF-normalized; raw {method} hash was {actual})"
                    )
                    hash_step = StepResult(
                        name="build-src-hash",
                        status="PASS",
                        duration_seconds=elapsed,
                        exit_code=0,
                        detail=detail,
                    )
                    print(
                        "  PASS (CRLF notice): build/.src_hash matches LF-normalized "
                        f"frontend sources ({lf_actual}; raw {method} hash was {actual})."
                    )
                else:
                    detail = f"expected {actual} ({method}), got {stamped}"
                    hash_step = StepResult(
                        name="build-src-hash",
                        status="FAIL",
                        duration_seconds=elapsed,
                        exit_code=1,
                        detail=detail,
                    )
                    print(
                        f"  FAIL: Committed ./build is stale ({detail}). "
                        "Rebuild and refresh ./build."
                    )
        steps.append(hash_step)

    failed = [s for s in steps if s.exit_code != 0]
    status = "FAIL" if failed else "PASS"
    exit_code = failed[0].exit_code if failed else 0
    detail = "; ".join(f"{s.name}: {s.status}" for s in steps)
    return StageResult(
        stage="hygiene",
        status=status,
        duration_seconds=time.monotonic() - stage_start,
        exit_code=exit_code,
        detail=detail,
        steps=steps,
    )


def run_lint_stage(repo_root: Path, python_exe: str) -> StageResult:
    """Run ``ruff check backend/`` using the selected Python interpreter.

    Args:
        repo_root: Repository root path.
        python_exe: Path to the Python executable.

    Returns:
        ``StageResult`` for ``lint``.
    """
    print("\n=== [lint] Ruff check (backend/) ===")
    exit_code, duration = _run_subprocess(
        [python_exe, "-m", "ruff", "check", "backend/"],
        cwd=repo_root,
    )
    status = "PASS" if exit_code == 0 else "FAIL"
    detail = "ruff check backend/"
    return StageResult(
        stage="lint",
        status=status,
        duration_seconds=duration,
        exit_code=exit_code,
        detail=detail,
    )


def run_backend_stage(
    repo_root: Path,
    python_exe: str,
    groups: Sequence[str],
    exclude_e2e: bool,
    junit_dir: Path | None,
    fail_fast: bool,
) -> StageResult:
    """Run selected backend pytest groups with ``OMP_NUM_THREADS=1``.

    Args:
        repo_root: Repository root path.
        python_exe: Path to the Python executable.
        groups: Ordered backend test subdirectories to execute.
        exclude_e2e: When ``True``, ignore ``test_full_e2e_workflow.py`` inside
            ``app`` because the dedicated ``e2e`` stage will run it.
        junit_dir: Optional directory for ``--junitxml`` output files.
        fail_fast: Stop after the first failing group if ``True``.

    Returns:
        Aggregated ``StageResult`` for ``backend``.
    """
    print(f"\n=== [backend] Pytest groups ({', '.join(groups)}) ===")
    stage_start = time.monotonic()
    env = _build_pytest_env()
    steps: list[StepResult] = []

    if junit_dir is not None:
        junit_dir.mkdir(parents=True, exist_ok=True)

    for group in groups:
        group_path = repo_root / "backend" / "tests" / group
        print(f"\n--- [backend/{group}] ---")
        if not group_path.is_dir():
            step = StepResult(
                name=f"backend/{group}",
                status="FAIL",
                duration_seconds=0.0,
                exit_code=1,
                detail=f"Missing directory {group_path.relative_to(repo_root).as_posix()}",
            )
            print(f"  FAIL: {step.detail}")
            steps.append(step)
            if fail_fast:
                break
            continue

        cmd = [python_exe, "-m", "pytest", f"backend/tests/{group}"]
        note = ""
        if group == "app" and exclude_e2e:
            ignore_arg = E2E_TEST_RELPATH.as_posix()
            cmd.append(f"--ignore={ignore_arg}")
            note = f"ignored {ignore_arg} (runs in e2e stage)"
            print(f"  Note: ignoring {ignore_arg} here because the 'e2e' stage is also selected.")

        if junit_dir is not None:
            xml_path = junit_dir / f"backend-{group}.xml"
            cmd.append(f"--junitxml={xml_path}")

        exit_code, duration = _run_subprocess(cmd, cwd=repo_root, env=env)
        status = "PASS" if exit_code == 0 else "FAIL"
        steps.append(
            StepResult(
                name=f"backend/{group}",
                status=status,
                duration_seconds=duration,
                exit_code=exit_code,
                detail=note,
            )
        )
        if fail_fast and exit_code != 0:
            break

    failed = [s for s in steps if s.exit_code != 0]
    passed_count = len(steps) - len(failed)
    if failed:
        failed_names = ", ".join(s.name.split("/", 1)[1] for s in failed)
        detail = f"{passed_count}/{len(steps)} passed (failed: {failed_names})"
        exit_code = failed[0].exit_code
        status = "FAIL"
    else:
        detail = f"{passed_count}/{len(steps)} groups passed"
        exit_code = 0
        status = "PASS"

    return StageResult(
        stage="backend",
        status=status,
        duration_seconds=time.monotonic() - stage_start,
        exit_code=exit_code,
        detail=detail,
        steps=steps,
    )


def run_e2e_stage(
    repo_root: Path,
    python_exe: str,
    junit_dir: Path | None,
) -> StageResult:
    """Run the end-to-end workflow test with ``OMP_NUM_THREADS=1``.

    Args:
        repo_root: Repository root path.
        python_exe: Path to the Python executable.
        junit_dir: Optional directory for ``--junitxml`` output.

    Returns:
        ``StageResult`` for ``e2e``.
    """
    print("\n=== [e2e] Full end-to-end workflow test ===")
    test_path = repo_root / E2E_TEST_RELPATH
    if not test_path.is_file():
        detail = f"Missing {E2E_TEST_RELPATH.as_posix()}"
        print(f"  FAIL: {detail}")
        return StageResult(
            stage="e2e",
            status="FAIL",
            duration_seconds=0.0,
            exit_code=1,
            detail=detail,
        )

    cmd = [python_exe, "-m", "pytest", E2E_TEST_RELPATH.as_posix(), "-v"]
    if junit_dir is not None:
        junit_dir.mkdir(parents=True, exist_ok=True)
        cmd.append(f"--junitxml={junit_dir / 'e2e.xml'}")

    exit_code, duration = _run_subprocess(cmd, cwd=repo_root, env=_build_pytest_env())
    return StageResult(
        stage="e2e",
        status="PASS" if exit_code == 0 else "FAIL",
        duration_seconds=duration,
        exit_code=exit_code,
        detail=E2E_TEST_RELPATH.as_posix(),
    )


def run_frontend_stage(
    repo_root: Path,
    with_build: bool,
    fail_fast: bool,
) -> StageResult:
    """Run frontend TypeScript check, Jest tests, and optional Vite build.

    Args:
        repo_root: Repository root path.
        with_build: Run ``npm run build`` after tests when ``True``.
        fail_fast: Stop after the first failing frontend step if ``True``.

    Returns:
        Aggregated ``StageResult`` for ``frontend``.
    """
    print("\n=== [frontend] Typecheck, unit tests" + (" & build" if with_build else "") + " ===")
    stage_start = time.monotonic()
    fe_dir = repo_root / FRONTEND_RELPATH
    npx_exe = resolve_node_tool("npx")
    npm_exe = resolve_node_tool("npm")

    if not fe_dir.is_dir():
        detail = f"Missing directory {FRONTEND_RELPATH.as_posix()}"
        print(f"  FAIL: {detail}")
        return StageResult(
            stage="frontend",
            status="FAIL",
            duration_seconds=0.0,
            exit_code=1,
            detail=detail,
        )

    commands: list[tuple[str, str | None, list[str], dict[str, str] | None]] = [
        ("tsc", npx_exe, ["tsc", "--noEmit"], None),
        ("jest", npm_exe, ["test", "--", "--watchAll=false", "--ci", "--forceExit"], None),
    ]
    if with_build:
        build_env = os.environ.copy()
        build_env["GENERATE_SOURCEMAP"] = "false"
        commands.append(("build", npm_exe, ["run", "build"], build_env))

    steps: list[StepResult] = []
    for name, exe, args, env in commands:
        print(f"\n--- [frontend/{name}] ---")
        if not exe:
            tool_label = "npx" if name == "tsc" else "npm"
            step = StepResult(
                name=f"frontend/{name}",
                status="FAIL",
                duration_seconds=0.0,
                exit_code=127,
                detail=f"{tool_label} executable not found on PATH",
            )
            print(f"  FAIL: {step.detail}")
            steps.append(step)
            if fail_fast:
                break
            continue

        exit_code, duration = _run_subprocess([exe, *args], cwd=fe_dir, env=env)
        steps.append(
            StepResult(
                name=f"frontend/{name}",
                status="PASS" if exit_code == 0 else "FAIL",
                duration_seconds=duration,
                exit_code=exit_code,
                detail=f"{Path(exe).name} {' '.join(args)}",
            )
        )
        if fail_fast and exit_code != 0:
            break

    failed = [s for s in steps if s.exit_code != 0]
    status = "FAIL" if failed else "PASS"
    exit_code = failed[0].exit_code if failed else 0
    detail = "; ".join(f"{s.name.split('/', 1)[1]}: {s.status}" for s in steps)
    return StageResult(
        stage="frontend",
        status=status,
        duration_seconds=time.monotonic() - stage_start,
        exit_code=exit_code,
        detail=detail,
        steps=steps,
    )


def format_summary_table(results: Sequence[StageResult]) -> str:
    """Format an aligned plain-text summary table for terminal output.

    Args:
        results: Completed stage results.

    Returns:
        Multi-line aligned table string.
    """
    rows: list[tuple[str, str, str, str, str]] = []
    for res in results:
        rows.append(
            (
                res.stage,
                res.status,
                _format_duration(res.duration_seconds),
                str(res.exit_code),
                res.detail,
            )
        )
        if res.stage == "backend" and len(res.steps) > 1:
            for step in res.steps:
                rows.append(
                    (
                        f"  - {step.name.split('/', 1)[1]}",
                        step.status,
                        _format_duration(step.duration_seconds),
                        str(step.exit_code),
                        step.detail,
                    )
                )

    headers = ("Stage", "Status", "Duration", "Exit Code", "Details")
    widths = [
        max(len(headers[i]), *(len(row[i]) for row in rows)) if rows else len(headers[i])
        for i in range(4)
    ]

    def _fmt_row(cols: tuple[str, str, str, str, str]) -> str:
        prefix = (
            f"{cols[0]:<{widths[0]}}  "
            f"{cols[1]:<{widths[1]}}  "
            f"{cols[2]:>{widths[2]}}  "
            f"{cols[3]:>{widths[3]}}"
        )
        return f"{prefix}  {cols[4]}" if cols[4] else prefix

    separator = "-" * (sum(widths) + 8 + len(headers[4]))
    lines = [_fmt_row((*headers[:4], headers[4])), separator]
    lines.extend(_fmt_row(row) for row in rows)
    total_duration = sum(r.duration_seconds for r in results)
    overall_status = "PASS" if all(r.exit_code == 0 for r in results) else "FAIL"
    lines.append(separator)
    lines.append(
        _fmt_row(
            (
                "TOTAL",
                overall_status,
                _format_duration(total_duration),
                "0" if overall_status == "PASS" else "1",
                "",
            )
        )
    )
    return "\n".join(lines)


def write_report(
    report_path: Path,
    results: Sequence[StageResult],
    python_exe: str,
    selected_stages: Sequence[str],
    selected_groups: Sequence[str],
) -> None:
    """Write a JSON or Markdown summary report.

    Writes JSON when ``report_path.suffix.lower() == ".json"``, otherwise writes
    a Markdown summary document.

    Args:
        report_path: Destination file path.
        results: Completed stage results.
        python_exe: Python interpreter path used for the run.
        selected_stages: Stages that were scheduled.
        selected_groups: Backend groups that were scheduled (if ``backend`` ran).
    """
    report_path.parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    total_duration = sum(r.duration_seconds for r in results)
    overall_status = "PASS" if all(r.exit_code == 0 for r in results) else "FAIL"

    if report_path.suffix.lower() == ".json":
        payload = {
            "generated_at": timestamp,
            "overall_status": overall_status,
            "total_duration_seconds": round(total_duration, 3),
            "python": python_exe,
            "selected_stages": list(selected_stages),
            "selected_backend_groups": list(selected_groups),
            "stages": [asdict(r) for r in results],
        }
        report_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return

    lines = [
        "# Ragnarok Full Test Report",
        "",
        f"- **Generated (UTC):** {timestamp}",
        f"- **Overall status:** {overall_status}",
        f"- **Total duration:** {_format_duration(total_duration)}",
        f"- **Python:** `{python_exe}`",
        f"- **Selected stages:** {', '.join(selected_stages)}",
    ]
    if "backend" in selected_stages:
        lines.append(f"- **Backend groups:** {', '.join(selected_groups)}")
    lines.extend(
        [
            "",
            "## Stage Summary",
            "",
            "| Stage | Status | Duration | Exit Code | Details |",
            "| --- | --- | ---: | ---: | --- |",
        ]
    )
    for res in results:
        detail = res.detail.replace("|", "\\|")
        lines.append(
            f"| `{res.stage}` | {res.status} | {_format_duration(res.duration_seconds)} "
            f"| {res.exit_code} | {detail} |"
        )
        for step in res.steps:
            step_detail = step.detail.replace("|", "\\|")
            lines.append(
                f"| &nbsp;&nbsp;`{step.name}` | {step.status} "
                f"| {_format_duration(step.duration_seconds)} | {step.exit_code} "
                f"| {step_detail} |"
            )
    lines.append("")
    report_path.write_text("\n".join(lines), encoding="utf-8")


def build_arg_parser() -> argparse.ArgumentParser:
    """Create the command-line argument parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Run Ragnarok hygiene, lint, backend pytest, end-to-end, and frontend "
            "verification stages in a single cross-platform command."
        )
    )
    parser.add_argument(
        "--only",
        action="append",
        metavar="STAGES",
        help=(
            "Comma-separated subset of stages to run. "
            f"Valid stages: {', '.join(ALL_STAGES)}."
        ),
    )
    parser.add_argument(
        "--skip",
        action="append",
        metavar="STAGES",
        help=(
            "Comma-separated stages to skip. "
            f"Valid stages: {', '.join(ALL_STAGES)}."
        ),
    )
    parser.add_argument(
        "--groups",
        action="append",
        metavar="GROUPS",
        help=(
            "Comma-separated subset of backend test groups to run. "
            f"Valid groups: {', '.join(BACKEND_GROUPS)}."
        ),
    )
    parser.add_argument(
        "--with-build",
        action="store_true",
        help="Also run `npm run build` (with GENERATE_SOURCEMAP=false) in the frontend stage.",
    )
    parser.add_argument(
        "--fail-fast",
        action="store_true",
        help="Stop immediately after the first failing check, group, or stage.",
    )
    parser.add_argument(
        "--report",
        type=Path,
        metavar="PATH",
        help="Write a summary report (.json for JSON format, any other suffix for Markdown).",
    )
    parser.add_argument(
        "--python",
        dest="python_override",
        metavar="PATH",
        help=(
            "Python executable for ruff and pytest "
            "(auto-detects .venv-pypsa before falling back to sys.executable)."
        ),
    )
    parser.add_argument(
        "--junit-dir",
        type=Path,
        metavar="DIR",
        help="Optional directory to receive --junitxml reports from pytest stages.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for the Ragnarok full-test runner.

    Args:
        argv: Optional argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Process exit code (``0`` on success, ``1`` on stage failure, ``2`` on CLI error).
    """
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        stages = select_stages(parse_csv_option(args.only), parse_csv_option(args.skip))
        groups = select_backend_groups(parse_csv_option(args.groups))
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    repo_root = get_repo_root()
    python_exe = resolve_python_executable(repo_root, args.python_override)
    junit_dir = args.junit_dir.resolve() if args.junit_dir else None

    print(f"Repository root : {repo_root}")
    print(f"Python          : {python_exe}")
    print(f"Stages          : {', '.join(stages)}")
    if "backend" in stages:
        print(f"Backend groups  : {', '.join(groups)}")

    results: list[StageResult] = []
    exclude_e2e_from_app = "e2e" in stages

    for stage in stages:
        if stage == "hygiene":
            result = run_hygiene_stage(repo_root, fail_fast=args.fail_fast)
        elif stage == "lint":
            result = run_lint_stage(repo_root, python_exe)
        elif stage == "backend":
            result = run_backend_stage(
                repo_root=repo_root,
                python_exe=python_exe,
                groups=groups,
                exclude_e2e=exclude_e2e_from_app,
                junit_dir=junit_dir,
                fail_fast=args.fail_fast,
            )
        elif stage == "e2e":
            result = run_e2e_stage(repo_root, python_exe, junit_dir=junit_dir)
        elif stage == "frontend":
            result = run_frontend_stage(
                repo_root=repo_root,
                with_build=args.with_build,
                fail_fast=args.fail_fast,
            )
        else:  # pragma: no cover - guarded by select_stages
            raise ValueError(f"Unexpected stage: {stage}")

        results.append(result)
        if args.fail_fast and result.exit_code != 0:
            break

    print("\n" + format_summary_table(results))

    if args.report is not None:
        report_path = args.report
        if not report_path.is_absolute():
            report_path = repo_root / report_path
        write_report(
            report_path=report_path,
            results=results,
            python_exe=python_exe,
            selected_stages=stages,
            selected_groups=groups if "backend" in stages else (),
        )
        print(f"\nReport written to: {report_path}")

    return 0 if all(r.exit_code == 0 for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
