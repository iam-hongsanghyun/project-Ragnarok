"""One light check of every function of the app: it turns on, it is connected, its numbers go in and come back.

Written for the move to one folder per function (``docs/structure-map.md``): the same check runs before and after the move and the two results are
compared. So an item is named by what the move keeps: the address of a route, the name of an MCP tool, the kind and id of a hook, the id of a tab
or a section, the name of a setting. Routes, tools, hooks, settings, tabs and sections are read from their registries, so a new one is checked
without a line here. What a call needs as input is in :mod:`backend.tests._function_inputs`, the numbers in :mod:`backend.tests._function_numbers`.

::

    python -m backend.tests._function_check run result.tsv        # the check; answers go to result.answers.json beside it
    python -m backend.tests._function_check compare a.tsv b.tsv   # the differences only; exit code 1 when there are any

Every part works in a process of its own with a data folder of its own. In it nothing leaves the machine: a connection, a server and every other
program are stopped before they start and the item says so. Nothing is written into the checkout: a file outside the folder of the check is a finding. Only the workers of the app itself run (``python -m backend....``).
"""
from __future__ import annotations

import faulthandler
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zlib
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from backend.env_file import ENV_FILE, parse_env_text
from backend.paths import REPO_ROOT, without_menu_folder

MAP = REPO_ROOT / "docs/structure-map.md"
TABLE = REPO_ROOT / "docs/structure-map.tsv"
SCREEN = REPO_ROOT / "frontend/Ragnarok_default/src"
OUT_VARIABLE = "RAGNAROK_FUNCTION_CHECK_OUT"
#: The three long checks are cut into pieces that run beside each other; an item always falls into the same piece.
PIECES = {"routes": 3, "tools": 3, "numbers": 4}
PARTS = ("registries", *(f"{name}-{i}" for name, n in PIECES.items() for i in range(n)))

#: ``ok``: it answered. ``input``: it answered that an input is missing or refused. ``network`` / ``program``: it got as far as a connection or
#: another program, which this check stops. ``none``: nothing to check, with the reason. ``bug``: a server error, an import error, a wrong number.
STATUSES = ("ok", "input", "network", "program", "none", "bug")


@dataclass
class Row:
    function: str
    step: str  # on | connected | numbers
    kind: str  # route | tool | hook | menu | tab | section | old tab | old section | address | setting | check | function
    item: str
    status: str
    detail: str = ""
    where: str = ""  # file and line of a finding: moves with the file, so it is not compared

    @property
    def key(self) -> tuple[str, str, str]:
        return self.step, self.kind, self.item


COLUMNS = tuple(Row.__dataclass_fields__)


# ── the functions of the agreed tree ─────────────────────────────────────────

class Functions:
    """Which function of the tree in ``docs/structure-map.md`` a file belongs to, whether it has moved yet or not."""

    def __init__(self) -> None:
        self.target: dict[str, str] = {}
        ends: set[str] = set()
        for line in TABLE.read_text(encoding="utf-8").splitlines()[1:]:
            present, targets, _action, _note = line.split("\t")
            self.target[present] = targets.split(" | ")[0]
            ends |= set(targets.split(" | "))
        for path in ends:
            self.target.setdefault(path, path)
        self.names = self._tree()

    @staticmethod
    def _tree() -> dict[str, bool]:
        """``{part/function: is it new, with nothing in it before the move}``, in the order of the tree."""
        text = MAP.read_text(encoding="utf-8")
        block = text.split("### Backend", 1)[1].split("```", 2)[1]
        out: dict[str, bool] = {}
        part, below = "", False
        for line in block.splitlines():
            if found := re.match(r"^  (?:\w+/)?(\w+)/", line):
                if part and not below:
                    out[part] = False
                part, below = found.group(1), False
                if part == "mcp":
                    break
            elif found := re.match(r"^    (\w+/(?:\w+/)?(?: {1,2}\w+/)*)(?: {3,}|$)(.*)", line):
                for name in re.findall(r"(?:^| )(\w+)/", found.group(1)):
                    out[f"{part}/{name}"] = bool(re.search(r"(^|: )NEW\b", found.group(2)))
                    below = True
        return out

    def of_file(self, path: Path | str) -> str:
        rel = Path(path).resolve().relative_to(REPO_ROOT).as_posix() if Path(path).is_absolute() else str(path)
        return self.of_target(self.target.get(rel, rel))

    @staticmethod
    def of_target(target: str) -> str:
        parts = without_menu_folder(tuple(target.removeprefix("backend/").removeprefix("frontend/Ragnarok_default/src/").split("/")))
        if parts[0] in ("settings", "plugins", "training", "mcp"):
            return parts[0]
        return "/".join(parts[:2]) if len(parts) > 2 else parts[0]

    def of_code(self, fn: Callable[..., Any]) -> str:
        return self.of_file(inspect_file(fn))

    def of_place(self, text: str) -> str:
        """``Structure / Day-ahead`` of the tables in section 3 of the map -> ``structure/day_ahead``. The first place named counts."""
        text = re.split(r"[;:(]", re.sub(r"\[.*?\]\(.*?\)", "", text).replace("opened from ", ""))[0].strip()
        part, _, name = text.partition("/")
        part = part.split(",")[0].strip().lower().replace(" ", "_")
        name = name.split(",")[0].strip().lower().replace(" ", "_").replace("-", "_")
        return f"{part}/{name}" if name else part


def inspect_file(fn: Callable[..., Any]) -> str:
    import inspect

    while hasattr(fn, "__wrapped__") or hasattr(fn, "func"):
        fn = getattr(fn, "__wrapped__", None) or fn.func  # type: ignore[attr-defined]
    return inspect.getsourcefile(fn) or ""


def _table_rows(heading: str) -> list[list[str]]:
    """The cells of the first table below a heading of the map."""
    rows: list[list[str]] = []
    for line in MAP.read_text(encoding="utf-8").split(heading, 1)[1].splitlines():
        if line.startswith("|"):
            rows.append([c.strip() for c in line.strip("|").split("|")])
        elif rows:
            break
    return rows[2:]


# ── nothing leaves this process ──────────────────────────────────────────────

class Guard:
    """Stops connections and other programs, and remembers what was stopped."""

    def __init__(self) -> None:
        self.stopped: list[tuple[str, str]] = []

    def take(self) -> list[tuple[str, str]]:
        out, self.stopped = self.stopped, []
        return out

    def _stop(self, kind: str, what: str) -> None:
        self.stopped.append((kind, what))
        raise OSError(f"function check: {kind} stopped ({what})")

    def install(self, folder: Path) -> None:
        import asyncio
        import signal
        import socket

        connect, connect_ex, popen = socket.socket.connect, socket.socket.connect_ex, subprocess.Popen.__init__

        def pair() -> bool:  # the two ends an event loop makes for itself on Windows
            return any(f.f_code.co_name in ("socketpair", "_fallback_socketpair") for f in _frames())

        def guarded(inner: Callable[..., Any]) -> Callable[..., Any]:
            def call(sock: Any, address: Any) -> Any:
                return inner(sock, address) if pair() else self._stop("network", _host(address))
            return call

        socket.socket.connect = guarded(connect)  # type: ignore[method-assign]
        socket.socket.connect_ex = guarded(connect_ex)  # type: ignore[method-assign]
        socket.getaddrinfo = lambda host, *a, **k: self._stop("network", str(host))  # type: ignore[assignment]

        async def no_connection(_loop: Any, _factory: Any, host: Any = None, *_a: Any, **_k: Any) -> Any:
            self._stop("network", str(host))

        asyncio.BaseEventLoop.create_connection = no_connection  # type: ignore[assignment, method-assign]

        def start(process: Any, args: Any, *a: Any, **k: Any) -> None:
            words = [str(w) for w in args] if isinstance(args, (list, tuple)) else [str(args)]
            if words[:2] == [sys.executable, "-m"] and words[2].startswith("backend."):
                return popen(process, args, *a, **k)
            return self._stop("program", Path(words[0]).stem)

        subprocess.Popen.__init__ = start  # type: ignore[method-assign]
        homes = tuple(os.path.normcase(os.path.realpath(p)) for p in (folder, tempfile.gettempdir()))

        def writes(path: Any) -> None:
            if isinstance(path, (str, bytes, os.PathLike)):
                full = os.path.normcase(os.path.realpath(os.fsdecode(path)))
                if not full.startswith(homes) and "__pycache__" not in full and not full.endswith(("\\nul", "/null")):
                    self._stop("write", full)

        def watch(event: str, args: tuple[Any, ...]) -> None:
            if event == "open":
                path, mode, flags = args
                if set(mode or "") & set("wax+") or (flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
                    writes(path)
            elif event in ("os.remove", "os.rmdir", "os.mkdir", "shutil.rmtree"):
                if event != "os.mkdir" or not os.path.isdir(args[0]):
                    writes(args[0])
            elif event == "os.rename":
                writes(args[0])
                writes(args[1])

        sys.addaudithook(watch)
        os.kill = lambda _pid, sig: self._stop("program", f"kill {signal.Signals(sig).name if sig else sig}")  # type: ignore[assignment]
        os.startfile = lambda path, *_: self._stop("program", "startfile")  # type: ignore[attr-defined]


def keep_apart(folder: Path) -> None:
    """The two files the app keeps in the checkout, the keys of the user and ``backend/.env``, become files of this part."""
    for name, module in list(sys.modules.items()):
        if name.split(".")[0] == "backend":
            for constant, file in (("SECRETS_PATH", "secrets.json"), ("ENV_FILE", "env")):
                if isinstance(getattr(module, constant, None), Path):
                    setattr(module, constant, folder / file)


def _frames() -> Iterable[Any]:
    frame: Any = sys._getframe(2)
    while frame is not None:
        yield frame
        frame = frame.f_back


def _host(address: Any) -> str:
    return str(address[0]) if isinstance(address, tuple) else str(address)


# ── answers that two runs can compare ────────────────────────────────────────

_VOLATILE_KEYS = re.compile(
    r"(?i)(time(stamp)?|elapsed|duration|seconds|_ms|ms|pid|uptime|(saved|created|updated|started|finished|loaded|submitted|modified|applied|imported|exported)(at|_at)?"
    r"|buildid|build_id|etag|size(bytes)?|bytes|memory\w*|rss\w*|mtime|cores|cpu\w*|commit|branch|heartbeat\w*|solvetime|runtime|cursor|free_?gb)$")
_ID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{20,}\b|(?<![0-9A-Za-z])(?=[0-9a-f]*\d)[0-9a-f]{8,}\b|\b[a-z]{2}_[0-9a-f]{10}\b")
_CLOCK = re.compile(r"(?<!\d)20[2-9]\d-?[01]\d-?[0-3]\d[T_ -]?[0-2]\d[:.-]?[0-5]\d([:.-]?[0-5]\d(\.\d+)?)?(Z|[+-]\d\d:?\d\d\b|-[0-9a-f]{4}\b)?")
_SOURCE = re.compile(r"(?:backend|frontend|features|src|app|pypsa|lib|component|file|model|network|generation|renewables|demand|market|policy|structure|run|results|analysis|tools|settings|plugins)(?:[/\\][\w.-]+)+\.(?:py|tsx?|json|css)(?:::?\w+)*|backend(?:\.\w+){2,}")


def settle(value: Any, folder: str, key: str = "") -> Any:
    """``value`` without what differs between two runs of the same code: clocks, ids, sizes, folders, names of source files."""
    if (key == "seconds" and value is not None) or (key and _VOLATILE_KEYS.search(key) and isinstance(value, (int, float, str)) and not isinstance(value, bool)):
        return "<varies>"
    if isinstance(value, dict):
        return {settle(str(k), folder): settle(v, folder, str(k)) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [settle(v, folder, key) for v in value]
    if isinstance(value, float):
        return 0.0 if abs(value) < 1e-9 else float(f"{value:.6g}")
    if isinstance(value, str):
        for form in {folder, folder.replace("\\", "/"), folder.replace("\\", "\\\\")}:
            value = value.replace(form, "<data>")
        for form in {str(REPO_ROOT), REPO_ROOT.as_posix()}:
            value = value.replace(form, "<repo>")
        value = _SOURCE.sub("<file>", value)
        value = _CLOCK.sub(lambda m: m.group(0) if m.group(0)[:4] in ("2030", "2031", "2040") else "<clock>", value)
        return _ID.sub("<id>", value)
    return value


def shorten(text: str) -> str:
    """One line for the table; the whole answer is in the answers file."""
    return re.sub(r"\s+", " ", text).strip()


# ── a part: one process, one data folder ─────────────────────────────────────

class Part:
    """The app, the MCP server and a data folder of this process, with the rows and answers found so far."""

    def __init__(self, name: str, folder: Path) -> None:
        self.name, self.folder = name, folder
        self.rows: list[Row] = []
        self.answers: dict[str, Any] = {}
        self.guard = Guard()
        self.functions = Functions()
        self._sessions = 0
        self.last: Any = None  # the answer of the last tool
        self.shared: dict[Any, str] = {}
        self.counts: Counter[str] = Counter()  # what this part asked of the app: models put in, problems built, runs
        from fastapi.testclient import TestClient

        from backend.app.main import app

        self.app = app
        app.add_middleware(Counting, counts=self.counts)
        keep_apart(folder)
        self.client = TestClient(app)
        self.guard.install(folder)

    def takes(self, item: str) -> bool:
        """Whether an item is in this piece of its check. What changes the stored runs of the first part stays together."""
        from backend.tests._function_inputs import LAST_ROUTES, LAST_TOOLS

        name, _, piece = self.name.partition("-")
        return not piece or (0 if item in LAST_ROUTES or item in LAST_TOOLS else zlib.crc32(item.encode()) % PIECES[name]) == int(piece)

    # sessions -----------------------------------------------------------------
    def new_session(self, label: str = "s") -> str:
        self._sessions += 1
        return f"check-{label}-{self._sessions}"

    # rows ---------------------------------------------------------------------
    def add(self, function: str, step: str, kind: str, item: str, status: str, detail: str = "", where: str = "") -> None:
        assert status in STATUSES, status
        self.rows.append(Row(function, step, kind, item, status, shorten(settle(detail, str(self.folder))), where))

    def answer(self, key: str, value: Any) -> None:
        if key in ("route GET /api/log", "tool get_server_log") and isinstance(value, dict):
            value = sorted(value)  # what the server wrote down so far is another thing in every run
        if isinstance(value, dict) and isinstance(value.get("runs"), list):  # listed by the second they ended
            value = value | {"runs": sorted(value["runs"], key=lambda r: json.dumps(settle(r, str(self.folder)), default=str))}
        self.answers[key] = settle(value, str(self.folder))

    # calls --------------------------------------------------------------------
    def api(self, method: str, path: str, body: Any = None, params: dict[str, Any] | None = None, **more: Any) -> Any:
        """A call that must succeed; the decoded answer."""
        r = self.client.request(method, path, json=body, params=params, **more)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {r.status_code} {r.text}")
        return r.json() if "json" in r.headers.get("content-type", "") else r.content

    def tool(self, session: str, name: str, **arguments: Any) -> Any:
        return self.call_tool(session, name, arguments)[0]

    def tool_with(self, session: str, name: str, /, **arguments: Any) -> Any:
        """The answer of a tool that is told to go ahead."""
        from backend.mcp.server import mcp

        known = mcp._tool_manager.get_tool(name).parameters["properties"]
        self.last = self.call_tool(session, name, arguments | ({"confirm": True} if "confirm" in known else {}))[0]
        return self.last

    def call_tool(self, session: str, name: str, arguments: dict[str, Any]) -> tuple[Any, list[str]]:
        """``(answer, routes reached)`` of an MCP tool, called through the server's registry as an agent does.

        Experimental functions are switched on, and the mark they add to an answer is left out: a tool then answers as its route does.
        """
        import asyncio

        import httpx

        from backend.mcp import experimental, server
        from backend.mcp.client import Config, RagnarokClient

        reached: list[str] = []
        part = self

        class Recording(httpx.ASGITransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                reached.append(part.route_of(request.method, request.url.path))
                return await super().handle_async_request(request)

        async def _always_enabled(_client: Any) -> bool:
            return True

        async def call() -> Any:
            prev_exp = experimental.is_experimental_enabled
            prev_srv_exp = server.is_experimental_enabled
            experimental.is_experimental_enabled = _always_enabled
            server.is_experimental_enabled = _always_enabled
            server._client = RagnarokClient(Config("http://test", session, 60.0), transport=Recording(app=self.app))
            try:
                return await server.mcp._tool_manager.call_tool(name, arguments)
            finally:
                await server._client.aclose()
                server._client = None
                experimental.is_experimental_enabled = prev_exp
                server.is_experimental_enabled = prev_srv_exp

        answer = asyncio.run(call())
        if isinstance(answer, dict) and "experimentalWarning" in answer:
            answer = {k: v for k, v in answer.items() if k not in ("experimental", "experimentalWarning")}
        return answer, reached

    def route_of(self, method: str, path: str) -> str:
        from starlette.routing import Match

        for name, route in self.routes().items():
            if name.startswith(method + " ") and route.matches({"type": "http", "method": method, "path": path, "headers": []})[0] == Match.FULL:
                return name
        return f"{method} {path} (no such route)"

    def routes(self) -> dict[str, Any]:
        if not hasattr(self, "_routes"):
            self._routes = {f"{m} {r.path}": r for r in api_routes(self.app) for m in sorted(r.methods or ())}
        return self._routes


class Counting:
    """Counts the requests that put a whole model in the server or build one for a solve, from the check and from the tools alike."""

    KINDS = (("whole models put in", re.compile(r"POST /api/(session/model|examples/[^/]+/load)$")), ("files read back as a model", re.compile(r"POST /api/(project-file|import/(?!run)[^/]+(/load)?|session/master/import)$")),
             ("problems built for a look", re.compile(r"POST /api/optimise/export-lp$")))

    def __init__(self, app: Any, counts: Counter[str]) -> None:
        self.app, self.counts = app, counts

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            for kind, asked in self.KINDS:
                self.counts[kind] += bool(asked.match(f"{scope['method']} {scope['path']}"))
        await self.app(scope, receive, send)


def api_routes(app: Any) -> list[Any]:
    """Every ``/api`` route of the app, also those of included routers."""
    from fastapi.routing import APIRoute

    out: list[Any] = []

    def walk(routes: Iterable[Any]) -> None:
        for r in routes:
            if isinstance(r, APIRoute):
                if r.path.startswith("/api"):
                    out.append(r)
            else:
                walk(getattr(getattr(r, "original_router", None) or r, "routes", None) or ())

    walk(app.routes)
    return out


#: The app says with these that a file or a program it can do without is not on this machine.
NOT_HERE = (501, 503)


def outcome(part: Part, error: BaseException | None, code: int = 200, text: str = "") -> tuple[str, str, str]:
    """``(status, detail, where)`` of a call: what the guard stopped comes first, then the kind of answer."""
    stopped = part.guard.take()
    if stopped:
        kinds = [k for k, _ in stopped]
        if "write" in kinds:
            return "bug", "it writes outside the folder of the check", "; ".join(w for k, w in stopped if k == "write")
        then = f"{type(error).__name__}" if error is not None else str(code)
        return ("network" if "network" in kinds else "program"), "; ".join(sorted({f"{k}: {w}" for k, w in stopped})) + f"; then {then}", ""
    if error is not None:
        cause: BaseException = error
        while cause.__cause__ is not None:
            cause = cause.__cause__
        status = getattr(cause, "status", None)
        if type(cause).__name__ == "RagnarokAPIError" and isinstance(status, int) and (status < 500 or status in NOT_HERE):
            return "input", f"{status}: {getattr(cause, 'detail', cause)}", ""
        missing = f" {cause}" if isinstance(cause, ImportError) else ""  # the detail leaves names of modules out, they move
        return "bug", f"{type(cause).__name__}: {cause}", _place(cause) + missing
    if code >= 500 and code not in NOT_HERE:
        return "bug", f"{code}: {text}", ""
    if code >= 400:
        return "input", f"{code}: {text}", ""
    return "ok", str(code), ""


def _place(error: BaseException) -> str:
    """File and line of the last frame of ours in a traceback."""
    where, tb = "", error.__traceback__
    while tb is not None:
        file = Path(tb.tb_frame.f_code.co_filename)
        if file.is_relative_to(REPO_ROOT / "backend") and "tests" not in file.parts:
            where = f"{file.relative_to(REPO_ROOT).as_posix()}:{tb.tb_lineno}"
        tb = tb.tb_next
    return where


# ── the registries: does it turn on ──────────────────────────────────────────

def tool_functions(part: Part) -> dict[str, tuple[str, list[str]]]:
    """``{tool: (function, routes it can reach)}``. A tool belongs to the function of the routes it calls; when these are several, to the one
    in the part its own file goes to, and there to the one it calls most, a write before a read."""
    from backend.mcp.server import mcp
    from backend.tests import _mcp_reach as reach

    routes = part.routes()
    ops = {tuple(name.split(" ", 1)) for name in routes}
    exact, loose = reach.match(reach.analyse()[0], ops)
    of: dict[str, list[str]] = {}
    for op, tools in [*exact.items(), *loose.items()]:
        for tool in tools:
            name = " ".join(op)
            if name not in of.setdefault(tool, []):
                of[tool].append(name)
    out = {}
    for t in mcp._tool_manager.list_tools():
        file = Path(inspect_file(t.fn)).relative_to(REPO_ROOT).as_posix()
        target = part.functions.target.get(file, file)
        home = target.split("/")[3] if target.count("/") > 3 else "mcp"
        called = sorted(of.get(t.name, []))
        votes: Counter[str] = Counter()
        for name in called:
            votes[part.functions.of_code(routes[name].endpoint)] += 1 if name.startswith("GET ") else 2
        mine = {f: n for f, n in votes.items() if f.split("/")[0] == home} or votes
        function = min(mine, key=lambda f: (-mine[f], f)) if mine else ("mcp" if home in ("mcp", "app") else home)
        out[t.name] = (function, called)
    return out


def hook_list(part: Part) -> list[tuple[str, Any, str]]:
    """``(kind, hook, function)`` of every registered hook."""
    from backend.app.hook_registry import module_hooks
    from backend.tests._function_inputs import HOOKS_OF_A_SPLIT_FILE

    return [(kind, h, HOOKS_OF_A_SPLIT_FILE.get(h.hook_id) or part.functions.of_code(h.fn))
            for kind in module_hooks.KINDS for h in module_hooks.hooks(kind)]


def check_registries(part: Part) -> None:
    from backend.app.hook_registry import module_hooks
    from backend.tests import _function_screen as screen

    for name, route in part.routes().items():
        part.add(part.functions.of_code(route.endpoint), "on", "route", name, "ok", "registered")
    for name, (function, called) in tool_functions(part).items():
        part.add(function, "on", "tool", name, "ok", f"registered; can reach {len(called)}")
        part.answer(f"on tool {name}", called)
    for kind, hook, function in hook_list(part):
        part.add(function, "on", "hook", f"{kind} {hook.hook_id}", "ok", f"order {hook.order}; keys {', '.join(hook.payload_keys) or 'none'}")
    for problem in module_hooks.diagnostics():
        part.add("app/hook_registry", "on", "hook", str(problem.get("module")), "bug", str(problem))
    screen.check(part)


# ── a call with inputs ───────────────────────────────────────────────────────

def check_routes(part: Part) -> None:
    from backend.tests import _function_inputs as inputs

    for name in sorted(filter(part.takes, part.routes()), key=inputs.order_of_routes):
        route = part.routes()[name]
        method = name.split(" ", 1)[0]
        error, code, text = None, 0, ""
        try:
            request = inputs.request_for(part, name, route)
        except Exception as exc:  # noqa: BLE001 - what an input needs did not work: that is a finding of its own
            status, detail, where = outcome(part, exc)
            part.add(part.functions.of_code(route.endpoint), "connected", "route", name, "bug", f"its input could not be made: {status} {detail}", where)
            continue
        part.guard.take()
        print(time.strftime("%X"), "route", name, file=sys.stderr, flush=True)
        try:
            if name in inputs.STREAMS:
                code, answer = 200, inputs.first_event(part, request["path"])
            else:
                r = part.client.request(method, request["path"], params=request.get("params"), json=request.get("json"), data=request.get("data"),
                                        files=request.get("files"))
                code, text = r.status_code, r.text if r.status_code >= 400 else ""
                kind = r.headers.get("content-type", "")
                answer = r.json() if "json" in kind and r.content else {"type": kind.split(";")[0], "text": r.text if kind.startswith("text/") else "bytes"}
        except Exception as exc:  # noqa: BLE001
            error, answer = exc, None
        status, detail, where = outcome(part, error, code, text)
        part.add(part.functions.of_code(route.endpoint), "connected", "route", name, status, detail, where)
        part.answer(f"route {name}", answer)


def check_tools(part: Part) -> None:
    from backend.tests import _function_inputs as inputs

    os.environ["RAGNAROK_MCP_AUTONOMY"] = "auto"
    tools = tool_functions(part)
    for name in sorted(filter(part.takes, tools), key=inputs.order_of_tools):
        function, can_reach = tools[name]
        error: BaseException | None = None
        answer: Any = None
        reached: list[str] = []
        try:
            session, arguments = inputs.arguments_for(part, name)
        except Exception as exc:  # noqa: BLE001
            status, detail, where = outcome(part, exc)
            part.add(function, "connected", "tool", name, "bug", f"its input could not be made: {status} {detail}", where)
            continue
        part.guard.take()
        print(time.strftime("%X"), "tool", name, file=sys.stderr, flush=True)
        try:
            answer, reached = part.call_tool(session, name, arguments)
        except Exception as exc:  # noqa: BLE001
            error = exc
        status, detail, where = outcome(part, error)
        if status == "ok":
            lost = [r for r in reached if r.endswith("(no such route)")]
            called = sorted({r for r in reached if not lost})
            if lost:
                status, detail = "bug", f"calls {lost}"
            elif isinstance(answer, dict) and answer.get("error"):
                status, detail = "input", str(answer["error"])
            elif can_reach and not called:
                status, detail = "bug", f"reached no route; expected one of {can_reach}"
            else:
                detail = "reached " + (", ".join(called) or "nothing, it needs no route")
        part.add(function, "connected", "tool", name, status, detail, where)
        part.answer(f"tool {name}", answer)


def check_numbers(part: Part) -> None:
    from backend.tests import _function_numbers as numbers

    os.environ["RAGNAROK_MCP_AUTONOMY"] = "auto"
    for name, task in numbers.tasks().items():
        if part.takes(name):
            print(time.strftime("%X"), "numbers", name, file=sys.stderr, flush=True)
            try:
                task(part)
            except Exception as exc:  # noqa: BLE001 - one check that breaks does not end the others
                status, detail, where = outcome(part, exc)
                part.add("run/scenarios" if name == "settings" else numbers.function_of(name), "numbers", "check", name, "bug", f"{status}: {detail}", where)


CHECKS: dict[str, Callable[[Part], None]] = {
    "registries": check_registries, "routes": check_routes, "tools": check_tools, "numbers": check_numbers,
}


# ── the whole check ──────────────────────────────────────────────────────────

def environment(folder: Path) -> dict[str, str]:
    """The environment of a part: its own data folder and home, no key of the user, no server."""
    home = folder / "home"
    home.mkdir(parents=True, exist_ok=True)
    kept = {k: v for k, v in os.environ.items() if not k.startswith("RAGNAROK_") and not re.search(r"(?i)key|token|secret|password", k)}
    return {k: v for k, v in kept.items() if k not in parse_env_text(ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.is_file() else "")} | own(folder)


def own(folder: Path) -> dict[str, str]:
    """What a part sets itself. Everything the app writes goes below ``folder``, never into the checkout or the home of the user."""
    home = folder / "home"
    return {
        "RAGNAROK_BACKEND_PLUGINS_DIR": str(folder / "plugins"), "RAGNAROK_TAB_MODULES_DIR": str(folder / "modules"), "RAGNAROK_PLUGIN_FILES_DIR": str(folder / "plugin-files"),
        "RAGNAROK_CONNECTOR_DIR": str(folder / "connectors"), "RAGNAROK_DEMAND_DB_DIR": str(folder / "demand-db"), "RAGNAROK_PHYSICAL_RISK_DIR": str(folder / "physical-risk"),
        "RAGNAROK_DATA_DIR": str(folder / "data"), "RAGNAROK_JOURNAL_DIR": str(folder / "journal"), "RAGNAROK_REGISTRY_DIR": str(folder / "registry"),
        "RAGNAROK_CACHE_DIR": str(folder / "cache"), "RAGNAROK_API_BASE": "http://127.0.0.1:9", "RAGNAROK_CLIMADA_WORKER": "off",
        "RAGNAROK_PANDAPOWER_AUTOSETUP": "off", "RAGNAROK_MCP_FILE_DIR": str(folder / "files"), "RAGNAROK_FRONTEND_DIST": str(folder / "no-client"),
        "USERPROFILE": str(home), "HOME": str(home), "APPDATA": str(home), "LOCALAPPDATA": str(home), "PYTHONUTF8": "1", "PYTHONHASHSEED": "0",
        "OMP_NUM_THREADS": "1", "RAGNAROK_ENABLE_MAGO": "1",  # the games of offers are switched off unless asked for
    }


def run(out: Path, parts: Iterable[str] = PARTS, keep: Path | None = None) -> list[Row]:
    """The whole check into ``out``; the first stored run is made once and copied to every part."""
    began = time.time()
    root = keep or Path(tempfile.mkdtemp(prefix="function-check-"))
    first = root / "first"
    if not (first / "part.json").exists():
        first_done = _start("first", first)
        first_done.check()
    else:
        first_done = _Done(first)
    procs = []
    for name in parts:
        shutil.rmtree(root / name, ignore_errors=True)
        shutil.copytree(first, root / name)
        (root / name / "part.json").unlink(missing_ok=True)
        procs.append(_start(name, root / name))
    from backend.tests import _function_imports as imports

    rows: list[Row] = []
    answers: dict[str, Any] = {}
    counts: Counter[str] = Counter()
    for done in [first_done, *procs]:
        found = done.check()
        rows += [Row(**r) for r in found["rows"]]
        answers |= found["answers"]
        counts.update(found.get("counts", {}))
    if "registries" in parts:  # read as text, so it reports even when the app does not start
        rows += [Row(function, "on", "imports", function, "bug" if wrong else "ok", f"{len(wrong)} lead nowhere" if wrong else "", "; ".join(wrong))
                 for function, wrong in imports.by_function(Functions()).items()]
    rows += lines_of_functions(rows)
    rows.sort(key=lambda r: (r.function, r.step, r.kind, r.item))
    write(out, rows, answers)
    if keep is None:
        shutil.rmtree(root, ignore_errors=True)
    print(f"{len(rows)} rows in {time.time() - began:.0f} s -> {out}; " + ", ".join(f"{n} {what}" for what, n in sorted(counts.items())), file=sys.stderr)
    return rows


class _Done:
    def __init__(self, folder: Path, process: subprocess.Popen[bytes] | None = None) -> None:
        self.folder, self.process = folder, process

    def check(self) -> dict[str, Any]:
        if self.process is not None and self.process.wait() != 0:
            log = (self.folder / "part.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()
            print(f"the part {self.folder.name} stopped:\n" + "\n".join(log), file=sys.stderr)
            places = [line.strip() for line in log if "backend" in line and line.strip().startswith("File ")]
            stopped = Row("outside the tree", "on", "check", f"the part {self.folder.name} goes to its end", "bug", log[-1] if log else "no text", places[-1] if places else "")
            return {"rows": [asdict(stopped)], "answers": {}}
        return json.loads((self.folder / "part.json").read_text(encoding="utf-8"))


def _start(name: str, folder: Path) -> _Done:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "part.log").open("wb") as log:
        return _Done(folder, subprocess.Popen([sys.executable, "-X", "utf8", "-m", "backend.tests._function_check", "part", name, str(folder)],
                                              cwd=REPO_ROOT, env=environment(folder), stdout=log, stderr=log))


def lines_of_functions(rows: list[Row]) -> list[Row]:
    """A line for every function of the tree with what was found for it; one without a number check says why."""
    from backend.tests._function_numbers import NO_NUMBERS

    out = []
    names = Functions().names
    for name in [*names, *sorted({r.function for r in rows} - set(names))]:
        mine = [r for r in rows if r.function == name]
        for step in ("on", "connected", "numbers"):
            found = Counter(r.status for r in mine if r.step == step)
            if found:
                out.append(Row(name, step, "function", name, "bug" if found["bug"] else "ok", ", ".join(f"{found[s]} {s}" for s in STATUSES if found[s])))
            elif names.get(name) and not mine:
                out.append(Row(name, step, "function", name, "none", "new in the tree: nothing exists before the move"))
            else:
                reason = NO_NUMBERS.get(name) if step == "numbers" else "no route, tool, hook, tab or section of its own"
                out.append(Row(name, step, "function", name, "none" if reason else "bug", reason or "no number check and no reason stated"))
    return out


def write(out: Path, rows: list[Row], answers: dict[str, Any]) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = ["\t".join(COLUMNS)] + ["\t".join(str(v).replace("\t", " ") for v in asdict(r).values()) for r in rows]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    answers_of(out).write_text(json.dumps(answers, indent=0, sort_keys=True, ensure_ascii=False), encoding="utf-8")


def answers_of(out: Path) -> Path:
    return out.with_suffix(".answers.json")


def read(path: Path) -> dict[tuple[str, str, str], Row]:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0].split("\t") == list(COLUMNS), f"{path} is not a result of this check"
    return {r.key: r for r in (Row(*line.split("\t")) for line in lines[1:])}


def compare(before: Path, after: Path) -> list[str]:
    """Every difference of two results as a line of text; ``where`` is left out, it names a file."""
    a, b = read(before), read(after)
    out = [f"gone: {' '.join(k)} ({a[k].function}; it was {a[k].status})" for k in a if k not in b]
    out += [f"new: {' '.join(k)} ({b[k].function}; it is {b[k].status} {b[k].detail})" for k in b if k not in a]
    for key in a:
        if key in b:
            for field in ("function", "status", "detail"):
                x, y = getattr(a[key], field), getattr(b[key], field)
                if x != y:
                    out.append(f"{field}: {' '.join(key)}: {x} -> {y}")
    if answers_of(before).exists() and answers_of(after).exists():
        old, new = (json.loads(answers_of(p).read_text(encoding="utf-8")) for p in (before, after))
        for name in sorted(set(old) & set(new)):
            if found := first_difference(old[name], new[name]):
                out.append(f"answer: {name}: {found}")
    return out


def first_difference(a: Any, b: Any, at: str = "") -> str | None:
    """Where two answers first differ, or ``None``."""
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() != b.keys():
            return f"{at or 'top'}: keys {sorted(a.keys() ^ b.keys())}"
        return next((d for k in a if (d := first_difference(a[k], b[k], f"{at}.{k}".strip(".")))), None)
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"{at or 'top'}: {len(a)} entries -> {len(b)}"
        return next((d for i, (x, y) in enumerate(zip(a, b, strict=True)) if (d := first_difference(x, y, f"{at}[{i}]"))), None)
    return None if a == b else f"{at or 'top'}: {a!r} -> {b!r}"


#: A part that is not done after this time hangs: the slowest takes about two minutes, and several times that on a busy machine.
STUCK_SECONDS = 1800


def main(argv: list[str]) -> int:
    if argv[:1] == ["run"] and len(argv) >= 2:
        keep = Path(argv[argv.index("--keep") + 1]) if "--keep" in argv else None
        only = argv[argv.index("--only") + 1].split(",") if "--only" in argv else PARTS
        rows = run(Path(argv[1]).resolve(), only, keep)
        for r in rows:
            if r.status == "bug":
                print(f"bug: {' '.join(r.key)}: {r.detail} {r.where}")
        return 0
    if argv[:1] == ["compare"] and len(argv) == 3:
        found = compare(Path(argv[1]), Path(argv[2]))
        print("\n".join(found) or "no difference")
        return 1 if found else 0
    if argv[:1] == ["part"] and len(argv) == 3:
        folder = Path(argv[2])
        for name in set(parse_env_text(ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.is_file() else "")) - set(own(folder)):
            os.environ.pop(name, None)  # what the file of the user says is not part of the check
        faulthandler.dump_traceback_later(STUCK_SECONDS, exit=True)  # a call that never comes back ends the part, and its log shows where
        if argv[1] == "first":
            from backend.tests import _function_inputs as inputs

            part = Part("first", folder)
            inputs.make_first_run(part)
        else:
            part = Part(argv[1], folder)
            CHECKS[argv[1].partition("-")[0]](part)
        (folder / "part.json").write_text(json.dumps({"rows": [asdict(r) for r in part.rows], "answers": part.answers, "counts": part.counts}, default=str), encoding="utf-8")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
