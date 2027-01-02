"""Thin async HTTP client for the running Ragnarok backend.

The MCP server is a *client* of Ragnarok's REST API — it never imports backend
internals (keeps this subpackage extractable) and never spins up its own app
(the session store, queue, and runs live in the long-running uvicorn process it
talks to). One method per endpoint the tool catalog needs, plus two apply
helpers for the build/transform endpoints that *return* a model/sheets without
persisting them.

Config comes from the environment:

* ``RAGNAROK_API_BASE``   — base URL of the running backend (default ``http://127.0.0.1:8000``)
* ``RAGNAROK_SESSION_ID`` — the working-model session. Defaults to ``bifrost``,
  a dedicated agent session that won't touch the web UI's ``default`` session.
  Set it to ``default`` to share (and watch live in) the UI's working model.
* ``RAGNAROK_HTTP_TIMEOUT`` — per-request timeout seconds (default ``120``)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import httpx

logger = logging.getLogger("ragnarok.mcp.client")

_RETRY_STATUS = {502, 503, 504}
_MAX_RETRIES = 2
#: names the working session on every call: a route without a session in its body reads its limits from it
_SESSION_HEADER = "X-Ragnarok-Session"


class RagnarokAPIError(RuntimeError):
    """A non-2xx response from the backend, carrying its ``detail`` message."""

    def __init__(self, status: int, detail: str, *, method: str, path: str) -> None:
        self.status = status
        self.detail = detail
        super().__init__(f"{method} {path} → HTTP {status}: {detail}")


class RagnarokSettingUp(RuntimeError):
    """The backend is still building the isolated pandapower environment (HTTP 202).

    Nothing was imported and the working model is unchanged: retry the same call
    after ``retry_after_s`` seconds.
    """

    def __init__(self, body: dict[str, Any]) -> None:
        self.message = str(body.get("detail") or "pandapower is being set up; retry shortly.")
        self.retry_after_s = int(body.get("retryAfterSeconds") or 15)
        self.setup = body.get("pandapowerSetup") or {}
        super().__init__(self.message)


@dataclass(frozen=True)
class Config:
    api_base: str
    session_id: str
    timeout: float

    @classmethod
    def from_env(cls) -> Config:
        return cls(
            api_base=os.environ.get(
                "RAGNAROK_API_BASE", "http://127.0.0.1:8000"
            ).rstrip("/"),
            session_id=os.environ.get("RAGNAROK_SESSION_ID", "bifrost"),
            timeout=float(os.environ.get("RAGNAROK_HTTP_TIMEOUT", "120")),
        )


class RagnarokClient:
    """Async wrapper over the Ragnarok API. One instance per server process."""

    def __init__(
        self,
        config: Config | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config or Config.from_env()
        self._folder_checked = False
        self._config_cache: Any = (
            None  # /api/config bundle (schema is stable per process)
        )
        # The physical-risk subsystem mints its OWN session id (a server UUID,
        # separate from the model ``session_id``). Cache the last one a seed
        # returned so the physical_risk_* tools can default to it, mirroring how
        # the model session_id is a fixed handle onto the working model.
        self.physical_risk_session_id: str | None = None
        # Actor tag for the backend's mutation journal: "mcp" for an external
        # MCP client, "agent" when the embedded agent drives this server. The
        # optional conversation id lets the GUI join a chat tool-call to its
        # journal entries.
        headers = {
            "User-Agent": "ragnarok-mcp/0.1",
            "Accept": "application/json",
            "X-Ragnarok-Actor": os.environ.get("RAGNAROK_MCP_ACTOR", "mcp"),
        }
        conversation = os.environ.get("RAGNAROK_MCP_CONVERSATION", "").strip()
        if conversation:
            headers["X-Ragnarok-Conversation"] = conversation
        self._client = httpx.AsyncClient(
            base_url=self.config.api_base,
            timeout=self.config.timeout,
            headers=headers,
            transport=transport,
        )

    def retarget(self, api_base: str, session_id: str | None = None) -> None:
        """Talk to another backend (and session) from now on: ``open_data_folder``."""
        from dataclasses import replace

        self.config = replace(self.config, api_base=api_base.rstrip("/"),
                              session_id=session_id or self.config.session_id)
        self._client.base_url = self.config.api_base
        self._config_cache = None

    @property
    def session_id(self) -> str:
        return self.config.session_id

    async def aclose(self) -> None:
        await self._client.aclose()

    # ── low-level request with light retry/backoff on transient 5xx ────────────
    async def _apply_remembered_folder(self) -> None:
        """Once per process: when this session has a remembered working folder (``open_data_folder``), work there.

        The choice lives on this machine (``~/.ragnarok/session_folders.json``, or next to
        ``RAGNAROK_REGISTRY_DIR``), keyed by session id, so an agent restarted under the same session goes back
        to its folder and other sessions keep theirs.
        """
        if self._folder_checked:
            return
        self._folder_checked = True
        registry = os.environ.get("RAGNAROK_REGISTRY_DIR", "").strip()
        root = Path(registry).parent if registry else Path.home() / ".ragnarok"
        try:
            folders = json.loads((root / "session_folders.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        folder = folders.get(self.session_id) if isinstance(folders, dict) else None
        if not folder:
            return
        try:
            opened = await self._request("POST", "/api/backends/open-folder", json={"path": folder})
        except Exception as exc:  # noqa: BLE001 - stay on the configured backend, say why in the log
            logger.warning("Could not open the remembered working folder %s: %s", folder, exc)
            return
        if isinstance(opened, dict) and opened.get("apiBase"):
            self.retarget(str(opened["apiBase"]))

    async def _request(self, method: str, path: str, **kw: Any) -> Any:
        if not self._folder_checked:
            await self._apply_remembered_folder()
        kw["headers"] = {_SESSION_HEADER: self.session_id, **(kw.get("headers") or {})}
        last: Exception | None = None
        for attempt in range(_MAX_RETRIES + 1):
            try:
                resp = await self._client.request(method, path, **kw)
            except (httpx.ConnectError, httpx.ReadError) as exc:
                last = exc
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                raise RagnarokAPIError(
                    0,
                    f"cannot reach backend at {self.config.api_base} ({type(exc).__name__})",
                    method=method,
                    path=path,
                ) from exc
            if resp.status_code in _RETRY_STATUS and attempt < _MAX_RETRIES:
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
            if resp.status_code >= 400:
                detail = _error_detail(resp)
                raise RagnarokAPIError(
                    resp.status_code, detail, method=method, path=path
                )
            if not resp.content:
                return {}
            return resp.json()
        raise last or RuntimeError("unreachable")

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self._request("GET", path, params=_clean(params))

    async def _post(self, path: str, json: dict[str, Any] | None = None) -> Any:
        return await self._request("POST", path, json=json or {})

    async def _patch(self, path: str, json: dict[str, Any]) -> Any:
        return await self._request("PATCH", path, json=json)

    async def _put(self, path: str, json: dict[str, Any]) -> Any:
        return await self._request("PUT", path, json=json)

    def _sid_body(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        """A POST/PATCH body seeded with this session's ``sessionId``."""
        body: dict[str, Any] = {"sessionId": self.session_id}
        if extra:
            body.update({k: v for k, v in extra.items() if v is not None})
        return body

    # ── introspect / read-only ─────────────────────────────────────────────────
    async def list_importers(self) -> Any:
        return await self._get("/api/import/sources")

    async def source_health(self, sources: str | None = None) -> Any:
        return await self._get("/api/import/health", {"sources": sources})

    async def get_meta(self) -> Any:
        return await self._get("/api/session/meta", {"session_id": self.session_id})

    async def get_sheet_page(
        self, name: str, offset: int = 0, limit: int | None = None
    ) -> Any:
        return await self._get(
            f"/api/session/sheet/{name}",
            {"session_id": self.session_id, "offset": offset, "limit": limit},
        )

    async def get_sheet_stats(self, name: str, columns: str | None = None) -> Any:
        return await self._get(
            f"/api/session/sheet/{name}/stats",
            {"session_id": self.session_id, "columns": columns},
        )

    async def derive_series(self, name: str, mode: str, **params: Any) -> Any:
        q = {"session_id": self.session_id, "mode": mode, **params}
        return await self._get(f"/api/session/sheet/{name}/derive", q)

    async def load_full_model(
        self, static_only: bool = False
    ) -> dict[str, list[dict[str, Any]]]:
        out = await self._get(
            "/api/session/model/full",
            {"session_id": self.session_id, "staticOnly": static_only},
        )
        return out.get("model") or {}

    async def list_runs(self) -> Any:
        return await self._get("/api/runs")

    async def get_analytics(self, name: str) -> Any:
        return await self._get(f"/api/runs/{name}/analytics")

    async def get_derived(self, name: str, metric: str, **params: Any) -> Any:
        return await self._get(f"/api/runs/{name}/derived/{metric}", params)

    async def list_report_perspectives(self) -> Any:
        return await self._get("/api/reports/perspectives")

    async def get_report(self, run_name: str, perspective: str, compare: list[str] | None = None) -> Any:
        return await self._get(f"/api/reports/{run_name}/{perspective}", {"compare": ",".join(compare)} if compare else None)

    async def get_queue(self) -> Any:
        return await self._get("/api/queue")

    async def get_run_series(
        self,
        name: str,
        sheet: str,
        start: int = 0,
        end: int | None = None,
        columns: str | None = None,
        max_points: int | None = None,
        agg: str = "mean",
    ) -> Any:
        """Windowed + downsampled slice of a stored run's OUTPUT time-series
        sheet (per-generator dispatch, line loading, storage SoC, per-bus LMP…).
        maxPoints caps the returned point count so an 8760-row sheet never
        travels whole."""
        return await self._get(
            f"/api/runs/{name}/series/{sheet}",
            {
                "start": start,
                "end": end,
                "columns": columns,
                "maxPoints": max_points,
                "agg": agg,
            },
        )

    # ── market simulation: runs ────────────────────────────────────────────────
    async def get_market_settings(self) -> Any:
        return await self._get("/api/market/settings", {"session_id": self.session_id})

    async def set_market_settings(self, settings: dict[str, Any]) -> Any:
        return await self._post("/api/market/settings", {"sessionId": self.session_id, "settings": settings})

    async def check_market_inputs(self, settings: dict[str, Any]) -> Any:
        return await self._post("/api/market/check", {"sessionId": self.session_id, "settings": settings})

    async def start_market_run(self, title: str, settings: dict[str, Any]) -> Any:
        return await self._post("/api/market/runs", {"sessionId": self.session_id, "title": title, "settings": settings})

    async def list_market_runs(self) -> Any:
        return await self._get("/api/market/runs")

    async def get_market_run(self, run: str) -> Any:
        return await self._get(f"/api/market/runs/{run}")

    async def stop_market_run(self, run: str) -> Any:
        return await self._post(f"/api/market/runs/{run}/stop")

    async def continue_market_run(self, run: str) -> Any:
        return await self._post(f"/api/market/runs/{run}/continue")

    async def delete_market_run(self, run: str) -> Any:
        return await self._request("DELETE", f"/api/market/runs/{run}")

    async def get_market_table(
        self, run: str, table: str, where: dict[str, Any], since: str | None, until: str | None, offset: int, limit: int | None
    ) -> Any:
        params = {**where, "table": table, "since": since, "until": until, "offset": offset, "limit": limit}
        return await self._get(f"/api/market/runs/{run}/table", params)

    async def get_market_state(self, run: str, year: int | None, at: str) -> Any:
        return await self._get(f"/api/market/runs/{run}/state", {"year": year, "at": at})

    async def get_market_statement(self, run: str, year: int | None, actor: str | None) -> Any:
        return await self._get(f"/api/market/runs/{run}/statement", {"year": year, "actor": actor})

    # ── validate (pre-flight without solving) ──────────────────────────────────
    async def validate_case(self) -> Any:
        """Validate the working model without solving — cheap structural check
        (missing buses, dangling refs, bad snapshots)."""
        return await self._post("/api/validate", {"sessionId": self.session_id})

    async def model_check(self) -> Any:
        """Back-brief + trap findings, read from the model (no solve, no mutation)."""
        return await self._post("/api/model-check", {"sessionId": self.session_id})

    # ── forge query & edit (bulk conditional edit) ─────────────────────────────
    async def forge_query(self, apply: bool, req: dict[str, Any]) -> Any:
        """Preview or apply a Forge Query & Edit. ``req`` is the full
        QueryEditRequest body (target/attribute/temporal/filters/edit); this
        seeds sessionId. apply=False → /preview (no mutation), True → /apply."""
        body = {"sessionId": self.session_id, **req}
        path = "/api/forge/query/apply" if apply else "/api/forge/query/preview"
        return await self._post(path, body)

    # ── queue control ──────────────────────────────────────────────────────────
    async def cancel_queue_item(self, item_id: str) -> Any:
        return await self._post(f"/api/queue/{item_id}/cancel", {})

    async def rerun_queue_item(self, item_id: str) -> Any:
        return await self._post(f"/api/queue/{item_id}/rerun", {})

    async def delete_queue_item(self, item_id: str) -> Any:
        return await self._request("DELETE", f"/api/queue/{item_id}")

    async def set_queue_concurrency(self, value: int) -> Any:
        return await self._post("/api/queue/concurrency", {"value": value})

    # ── stored-run management ──────────────────────────────────────────────────
    async def promote_run(self, name: str) -> Any:
        """Load a stored run's input model back into THIS session as the
        editable working model (History 'Import project' fast path)."""
        return await self._post(
            f"/api/runs/{name}/promote", {"sessionId": self.session_id}
        )

    async def rename_run(self, name: str, new_name: str) -> Any:
        return await self._post(f"/api/runs/{name}/rename", {"newName": new_name})

    async def delete_run(self, name: str) -> Any:
        return await self._request("DELETE", f"/api/runs/{name}")

    # ── windowed input series (session sheet, downsampled) ─────────────────────
    async def get_series_window(
        self,
        name: str,
        start: int = 0,
        end: int | None = None,
        columns: str | None = None,
        max_points: int | None = None,
        agg: str = "mean",
    ) -> Any:
        """Windowed + downsampled slice of an INPUT time-series sheet in the
        session (one asset's year, or all assets over a window) — get_sheet_page
        is offset/limit only and has no column select or downsampling."""
        return await self._get(
            f"/api/session/series/{name}",
            {
                "session_id": self.session_id,
                "start": start,
                "end": end,
                "columns": columns,
                "maxPoints": max_points,
                "agg": agg,
            },
        )

    # ── mutation journal (timeline, diff, undo, revert) ────────────────────────
    async def get_journal(self, limit: int = 50, before: int | None = None) -> Any:
        return await self._get(
            "/api/session/journal",
            {"session_id": self.session_id, "limit": limit, "before": before},
        )

    async def get_journal_diff(self, entry_id: int) -> Any:
        return await self._get(
            f"/api/session/journal/{entry_id}/diff",
            {"session_id": self.session_id},
        )

    async def undo_journal_entry(self, entry_id: int) -> Any:
        return await self._request(
            "POST",
            f"/api/session/journal/{entry_id}/undo",
            params={"session_id": self.session_id},
        )

    async def revert_session(self, to_version: int) -> Any:
        return await self._post(
            "/api/session/journal/revert",
            {"sessionId": self.session_id, "toVersion": to_version},
        )

    # ── log of what is applied to the model, by function ───────────────────────
    async def get_function_log(self, function: str | None = None, sheet: str | None = None, column: str | None = None) -> Any:
        return await self._get("/api/function-log", {"session_id": self.session_id, "function": function, "sheet": sheet, "column": column})

    async def change_function_log(self, what: str, function: str, entry: int | None) -> Any:
        body = {"sessionId": self.session_id, "function": function, "entry": entry}
        if what == "remove":
            return await self._post("/api/function-log/remove", body)
        return await self._post("/api/function-log/back", body)

    async def get_log_tree(self, function: str | None = None) -> Any:
        return await self._get("/api/function-log/tree", {"session_id": self.session_id, "function": function})

    async def get_log_point(self, function: str, point: int) -> Any:
        return await self._get("/api/function-log/tree/point", {"session_id": self.session_id, "function": function, "point": point})

    async def go_in_log_tree(self, places: list[dict[str, Any]]) -> Any:
        return await self._post("/api/function-log/tree/go", {"sessionId": self.session_id, "places": places})

    async def name_log_branch(self, function: str, branch: int, name: str) -> Any:
        return await self._post("/api/function-log/tree/name", {"sessionId": self.session_id, "function": function, "branch": branch, "name": name})

    async def take_back_typed(self, function: str, sheet: str, column: str, name: str) -> Any:
        return await self._post("/api/function-log/typed/remove", {"sessionId": self.session_id, "function": function, "sheet": sheet, "column": column, "name": name})

    # ── plugins (run the installed extension hooks) ────────────────────────────
    async def run_plugin_analyze(
        self, plugin_id: str, config: dict[str, Any] | None = None,
        result: dict[str, Any] | None = None, runs: list[str] | None = None,
    ) -> Any:
        return await self._post(
            f"/api/plugins/{plugin_id}/analyze",
            {"config": config or {}, "result": result or {}, "runs": runs or []},
        )

    async def run_plugin_transform(
        self, plugin_id: str, config: dict[str, Any] | None = None
    ) -> Any:
        return await self._post(
            f"/api/plugins/{plugin_id}/transform",
            self._sid_body({"config": config or {}}),
        )

    async def run_plugin_contribute(
        self, plugin_id: str, config: dict[str, Any] | None = None
    ) -> Any:
        return await self._post(
            f"/api/plugins/{plugin_id}/contribute",
            self._sid_body({"config": config or {}}),
        )

    # ── master model / multi-year pathway ──────────────────────────────────────
    async def get_master_meta(self, first_month: int = 1) -> Any:
        return await self._get(
            "/api/session/master/meta", {"session_id": self.session_id, "first_month": first_month}
        )

    async def derive_from_master(
        self,
        years: list[int] | None = None,
        filters: list[dict[str, Any]] | None = None,
        mode: str = "deactivate",
        first_month: int = 1,
    ) -> Any:
        return await self._post(
            "/api/session/master/derive",
            {
                "sessionId": self.session_id,
                "years": years,
                "filters": filters,
                "mode": mode,
                "firstMonth": first_month,
            },
        )

    # ── market simulation: finance of candidate projects ───────────────────────
    async def project_finance(self, req: dict[str, Any]) -> Any:
        return await self._post("/api/market/project-finance", {"sessionId": self.session_id, **req})

    async def compare_project_policies(self, req: dict[str, Any]) -> Any:
        return await self._post("/api/market/project-finance/compare", {"sessionId": self.session_id, **req})

    async def finance_formulas(self, ids: list[str]) -> Any:
        return await self._get("/api/market/project-finance/formulas", params={"ids": ",".join(ids)})

    # ── market simulation: choosing the rules ──────────────────────────────────
    async def get_market_rules(self) -> Any:
        return await self._get("/api/market/rules", {"session_id": self.session_id})

    async def get_company_rules(self) -> Any:
        return await self._post("/api/market/rules/companies", {"sessionId": self.session_id})

    async def plan_market_choice(self, kind: str, choice: dict[str, Any]) -> Any:
        return await self._post("/api/market/rules/plan", {"sessionId": self.session_id, "kind": kind, "choice": choice})

    # ── market simulation: policy sets ─────────────────────────────────────────
    async def get_policy_sets(self, policy: str, year: int | None) -> Any:
        return await self._post("/api/market/policies", {"sessionId": self.session_id, "policy": policy, "year": year})

    async def plan_policy_choice(self, kind: str, choice: dict[str, Any]) -> Any:
        return await self._post("/api/market/policies/plan", {"sessionId": self.session_id, "kind": kind, "choice": choice})

    async def policy_options(self, req: dict[str, Any]) -> Any:
        return await self._post("/api/market/policies/options", {"sessionId": self.session_id, **req})

    # ── market simulation: grid finance, tariffs that follow cost, refunds ─────
    async def get_market_tariffs(self, year: int | None, policy: str | None) -> Any:
        return await self._post("/api/market/tariffs", {"sessionId": self.session_id, "year": year, "policy": policy})

    async def plan_market_tariff(self, kind: str, choice: dict[str, Any]) -> Any:
        return await self._post("/api/market/tariffs/plan", {"sessionId": self.session_id, "kind": kind, "choice": choice})

    # ── market simulation: contracts, ppas and the RPS ─────────────────────────
    async def get_market_contracts(self, year: int | None) -> Any:
        return await self._post("/api/market/contracts", {"sessionId": self.session_id, "year": year})

    async def plan_market_contract(self, kind: str, choice: dict[str, Any]) -> Any:
        return await self._post("/api/market/contracts/plan", {"sessionId": self.session_id, "kind": kind, "choice": choice})

    async def find_ppa_partners(self, req: dict[str, Any]) -> Any:
        return await self._post("/api/market/contracts/partners", {"sessionId": self.session_id, **req})

    # ── market simulation: limits on new capacity ──────────────────────────────
    async def get_capacity_limits(self, year: int | None) -> Any:
        return await self._post("/api/market/capacity-limits", {"sessionId": self.session_id, "year": year})

    async def plan_capacity_limit(self, choice: dict[str, Any]) -> Any:
        return await self._post("/api/market/capacity-limits/plan", {"sessionId": self.session_id, "choice": choice})

    # ── market simulation: the offers of a day as a game ───────────────────────
    async def check_market_game(self, req: dict[str, Any]) -> Any:
        return await self._post("/api/market/games/check", {"sessionId": self.session_id, **req})

    async def set_market_game_settings(self, settings: dict[str, Any]) -> Any:
        return await self._post("/api/market/games/settings", {"sessionId": self.session_id, "settings": settings})

    async def start_market_game(self, req: dict[str, Any]) -> Any:
        return await self._post("/api/market/games", {"sessionId": self.session_id, **req})

    async def list_market_games(self) -> Any:
        return await self._get("/api/market/games")

    async def get_market_game(self, game: str) -> Any:
        return await self._get(f"/api/market/games/{game}")

    async def stop_market_game(self, game: str) -> Any:
        return await self._post(f"/api/market/games/{game}/stop")

    async def continue_market_game(self, game: str) -> Any:
        return await self._post(f"/api/market/games/{game}/continue")

    async def delete_market_game(self, game: str) -> Any:
        return await self._request("DELETE", f"/api/market/games/{game}")

    # ── market simulation: one day of dispatch ─────────────────────────────────
    async def try_market_day(self, req: dict[str, Any]) -> Any:
        return await self._post("/api/market/dispatch", {"sessionId": self.session_id, **req})

    async def price_outlook(self, req: dict[str, Any]) -> Any:
        return await self._request("POST", "/api/market/price-outlook", json={"sessionId": self.session_id, **req}, timeout=self._until_done())

    async def decide_market_baseline(self, req: dict[str, Any]) -> Any:
        return await self._post("/api/market/baseline/decide", {"sessionId": self.session_id, **req})

    async def compare_market_ways(self, req: dict[str, Any]) -> Any:
        return await self._post("/api/market/baseline/compare", req)

    async def compare_market_runs(self, runs: list[str]) -> Any:
        return await self._post("/api/market/baseline/side-by-side", {"runs": runs})

    # ── value of flexible demand ───────────────────────────────────────────────
    async def flexibility_value(self, req: dict[str, Any]) -> Any:
        return await self._post("/api/procurement/flexibility", req)

    # ── model edits / transforms (each returns the API response verbatim) ──────
    async def patch_sheet(self, name: str, ops: list[dict[str, Any]]) -> Any:
        return await self._patch(
            f"/api/session/sheet/{name}", {"sessionId": self.session_id, "ops": ops}
        )

    async def add_row(self, sheet: str, values: dict[str, Any]) -> Any:
        """Append one row (component) to a sheet, creating the sheet if it does
        not exist yet — so the low-level builder works on an empty model too.
        """
        try:
            return await self.patch_sheet(sheet, [{"op": "addRow", "values": values}])
        except RagnarokAPIError as exc:
            if exc.status != 404:
                raise
            model = await self.load_full_model()
            model.setdefault(sheet, [])
            model[sheet].append(values)
            await self.save_model(model)
            return {"rows": len(model[sheet]), "created": sheet}

    # ── schema / generic component CRUD (covers every PyPSA component) ──────────
    async def get_config(self) -> Any:
        """The live boot bundle: PyPSA schema (all components + attributes),
        capabilities, and simulation defaults. Cached for the process."""
        if self._config_cache is None:
            self._config_cache = await self._get("/api/config")
        return self._config_cache

    async def resolve_sheet(self, component: str) -> str:
        """Map a component name (``Generator``/``generators``/``StorageUnit``…)
        to its workbook sheet name, using the live schema."""
        comps = (await self.get_config()).get("schema", {}).get("components", {})
        if component in comps:
            return component
        low = component.lower()
        for sheet, spec in comps.items():
            names = {
                sheet.lower(),
                str(spec.get("component_name", "")).lower(),
                str(spec.get("list_name", "")).lower(),
            }
            if low in names:
                return sheet
        raise RagnarokAPIError(
            400,
            f"unknown component {component!r} (see list_components)",
            method="GET",
            path="/api/config",
        )

    async def _row_indices(self, sheet: str, names: list[str]) -> list[int]:
        page = await self.get_sheet_page(sheet, offset=0, limit=10_000_000)
        rows = (page or {}).get("rows", [])
        wanted = {str(n) for n in names}
        return [i for i, r in enumerate(rows) if str(r.get("name")) in wanted]

    async def has_component(self, sheet: str, name: str) -> bool:
        """Whether ``sheet`` has a row of this name; False when the sheet does not exist yet."""
        try:
            return bool(await self._row_indices(sheet, [name]))
        except RagnarokAPIError as exc:
            if exc.status != 404:
                raise
            return False

    async def set_component(
        self, sheet: str, name: str, attributes: dict[str, Any]
    ) -> Any:
        idxs = await self._row_indices(sheet, [name])
        if not idxs:
            raise RagnarokAPIError(
                404,
                f"no {sheet} row named {name!r}",
                method="PATCH",
                path=f"/api/session/sheet/{sheet}",
            )
        ops = [
            {"op": "set", "row": idxs[0], "column": k, "value": v}
            for k, v in attributes.items()
        ]
        return await self.patch_sheet(sheet, ops)

    async def component_names(self, sheet: str) -> list[str]:
        """The names in a sheet; a sheet that the model does not have holds none."""
        try:
            page = await self.get_sheet_page(sheet, offset=0, limit=10_000_000)
        except RagnarokAPIError as exc:
            if exc.status != 404:
                raise
            return []
        return [str(r.get("name")) for r in (page or {}).get("rows", [])]

    async def delete_components(self, sheet: str, names: list[str]) -> Any:
        there = [str(r.get("name")) for r in ((await self.get_sheet_page(sheet, offset=0, limit=10_000_000)) or {}).get("rows", [])]
        idxs = [i for i, n in enumerate(there) if n in {str(x) for x in names}]
        absent = [n for n in names if str(n) not in there]
        if idxs:
            await self.patch_sheet(sheet, [{"op": "deleteRows", "rows": idxs}])
        return {"deleted": len(idxs), **({"notFound": absent} if absent else {})}

    async def transform_series(self, sheet: str, op: str, **params: Any) -> Any:
        body = self._sid_body({"op": op})
        body.update({k: v for k, v in params.items() if v is not None})
        return await self._post(f"/api/session/series/{sheet}/transform", body)

    async def clear_session(self) -> Any:
        return await self._request(
            "POST", "/api/session/clear", params={"session_id": self.session_id}
        )

    async def list_plugins(self) -> Any:
        return await self._get("/api/plugins")

    # ── tab-modules (a whole tab; NOT a plugin — see docs/module.md) ───────────

    async def open_data_folder(self, path: str) -> Any:
        return await self._post("/api/backends/open-folder", {"path": path})

    async def remember_session_folder(self, session_id: str, path: str) -> Any:
        return await self._request("PUT", "/api/session-folders", json={"sessionId": session_id, "path": path})

    async def stop_backend(self, port: int) -> Any:
        return await self._post("/api/backends/stop", {"port": port})

    async def get_data_folder(self) -> Any:
        return await self._get("/api/data-folder")

    async def get_session_folders(self) -> Any:
        return await self._get("/api/session-folders")

    async def set_default_data_folder(self, path: str) -> Any:
        return await self._request("PUT", "/api/data-folder", json={"path": path})

    async def list_backends(self) -> Any:
        return await self._get("/api/backends")

    async def list_sessions(self) -> Any:
        return await self._get("/api/sessions")

    async def list_tab_modules(self) -> Any:
        return await self._get("/api/modules")

    async def install_tab_module(self, path: str) -> Any:
        return await self._post("/api/modules/install-path", {"path": path})

    async def set_tab_module_enabled(self, module_id: str, enabled: bool) -> Any:
        return await self._post(f"/api/modules/{module_id}/enabled", {"enabled": enabled})

    async def remove_tab_module(self, module_id: str) -> Any:
        return await self._request("DELETE", f"/api/modules/{module_id}")

    async def retarget_snapshots(
        self, start: str | None, end: str | None, step_hours: float | None, fill: str | None = None
    ) -> Any:
        return await self._post(
            "/api/session/snapshots/retarget",
            self._sid_body(
                {"start": start, "end": end, "stepHours": step_hours, "fill": fill}
            ),
        )

    async def forecast_demand(self, from_year: int, to_year: int, **kw: Any) -> Any:
        body = self._sid_body({"fromYear": from_year, "toYear": to_year})
        body.update({k: v for k, v in kw.items() if v is not None})
        return await self._post("/api/session/snapshots/forecast", body)

    async def driver_forecast(self, from_year: int, to_year: int, **kw: Any) -> Any:
        body = self._sid_body({"fromYear": from_year, "toYear": to_year})
        body.update({k: v for k, v in kw.items() if v is not None})
        return await self._post("/api/session/snapshots/driver-forecast", body)

    async def ev_reshape_demand(self, fleet_size: float, **kw: Any) -> Any:
        body = self._sid_body({"fleetSize": fleet_size})
        body.update({k: v for k, v in kw.items() if v is not None})
        return await self._post("/api/session/snapshots/ev-demand", body)

    async def cluster_network(self, n_clusters: int | None, **kw: Any) -> Any:
        body = self._sid_body({"nClusters": n_clusters})
        body.update({k: v for k, v in kw.items() if v is not None})
        return await self._post("/api/transform/cluster", body)

    async def scale_carrier_capacity(self, **kw: Any) -> Any:
        body = self._sid_body({})
        body.update({k: v for k, v in kw.items() if v is not None})
        return await self._post("/api/transform/scale-carrier-capacity", body)

    async def attach_renewable_profiles(self, **kw: Any) -> Any:
        return await self._post("/api/transform/renewable-profiles", self._sid_body(kw))

    async def attach_hydro_inflow(self, **kw: Any) -> Any:
        return await self._post("/api/transform/hydro-inflow", self._sid_body(kw))

    async def import_dataset(
        self,
        country_iso: str,
        dataset_ids: list[str],
        filters: dict[str, Any] | None = None,
    ) -> Any:
        return await self._request(
            "POST",
            "/api/import/run",
            json={
                "country_iso": country_iso,
                "dataset_ids": dataset_ids,
                "filters": filters or {},
            },
            timeout=self._until_done(),
        )

    async def one_click_model(self, iso3: str, datasets: list[str] | None = None, filters: dict[str, dict[str, Any]] | None = None) -> Any:
        return await self._request("POST", f"/api/import/location-model/{iso3}", json={"datasets": datasets or [], "filters": filters or {}}, timeout=self._until_done())

    async def build_starter_pack(self, iso3: str, year: str) -> Any:
        return await self._request("POST", f"/api/import/starter-packs/{iso3}/{year}/build", json={}, timeout=self._until_done())

    async def submit_solve(
        self,
        scenario: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
        *,
        staged: bool = False,
    ) -> Any:
        body: dict[str, Any] = {
            "sessionId": self.session_id,
            "scenario": scenario or {},
        }
        if options is not None:
            body["options"] = options
        if staged:  # parked in the queue until it is started
            return await self._request("POST", "/api/queue", params={"staged": "true"}, json=body, timeout=self._until_done())
        return await self._request("POST", "/api/queue", json=body, timeout=self._until_done())  # a dry run builds first

    # ── physical-risk — a SEPARATE, server-minted session id (not the model one) ──
    async def physical_risk_seed(
        self,
        default_value_per_mw: float | None = None,
        **stated: Any,
    ) -> Any:
        """Seed a physical-risk portfolio from the CURRENT model session.

        Caches the server-minted ``sessionId`` on the client so subsequent
        physical_risk_* methods can default to it (mirrors ``session_id``).
        """
        body: dict[str, Any] = {"sessionId": self.session_id}
        if default_value_per_mw is not None:
            body["defaultValuePerMw"] = default_value_per_mw
        body.update({k: v for k, v in stated.items() if v is not None})
        out = await self._post("/api/physical-risk/seed-from-model", body)
        sid = out.get("sessionId") if isinstance(out, dict) else None
        if sid:
            self.physical_risk_session_id = sid
        return out

    async def physical_risk_get_portfolio(self, sid: str) -> Any:
        return await self._get(f"/api/physical-risk/session/{sid}")

    async def physical_risk_put_portfolio(
        self, sid: str, portfolio: dict[str, Any]
    ) -> Any:
        return await self._put(f"/api/physical-risk/session/{sid}", portfolio)

    async def physical_risk_libraries(self) -> Any:
        return await self._get("/api/physical-risk/libraries")

    async def physical_risk_submit_run(
        self,
        sid: str,
        kind: str,
        perils: list[str] | None = None,
        scenario: dict[str, Any] | None = None,
        samples: int | None = None,
        **kind_options: Any,
    ) -> Any:
        """``kind_options``: measures, peril, discountRate (cost-benefit), mriotType, mriotYear (supply-chain)."""
        body: dict[str, Any] = {"kind": kind, **({} if samples is None else {"nSamples": samples})}
        body.update({k: v for k, v in kind_options.items() if v is not None})
        if perils is not None:
            body["perils"] = perils
        if scenario is not None:
            body["scenario"] = scenario
        return await self._post(f"/api/physical-risk/session/{sid}/run", body)

    async def physical_risk_get_run(self, sid: str, rid: str) -> Any:
        return await self._get(f"/api/physical-risk/session/{sid}/run/{rid}")

    async def physical_risk_transition(
        self, sid: str, discount_rate: float | None = None
    ) -> Any:
        return await self._post(f"/api/physical-risk/session/{sid}/transition", _clean({"discountRate": discount_rate}) or {})


    async def physical_risk_finance(self, sid: str, run_id: str, transition_cost: float | None = None) -> Any:
        return await self._post(
            f"/api/physical-risk/session/{sid}/finance", _clean({"runId": run_id, "transitionCost": transition_cost})
        )

    async def physical_risk_report(self, sid: str) -> Any:
        return await self._get(f"/api/physical-risk/session/{sid}/report")

    # ── file export / import (workbook I/O — binary round-trip) ────────────────
    def _until_done(self) -> httpx.Timeout:
        """The configured timeout, but no limit on waiting for the answer: reading or writing a file, and fetching data for a
        country, take as long as the model is large."""
        return httpx.Timeout(self.config.timeout, read=None)

    async def _request_bytes(
        self, method: str, path: str, **kw: Any
    ) -> tuple[bytes, str | None]:
        """Like ``_request`` but return raw bytes + the server's suggested
        filename (from ``Content-Disposition``). Download endpoints stream a
        binary file, not JSON, so they bypass the ``.json()`` path.
        """
        kw["headers"] = {_SESSION_HEADER: self.session_id, **(kw.get("headers") or {})}
        resp = await self._client.request(method, path, timeout=self._until_done(), **kw)
        if resp.status_code >= 400:
            raise RagnarokAPIError(
                resp.status_code, _error_detail(resp), method=method, path=path
            )
        self.last_left_out = [part for part in unquote(resp.headers.get("x-ragnarok-left-out") or "").split("; ") if part]
        return resp.content, _filename_from_disposition(
            resp.headers.get("content-disposition")
        )

    async def download_run(
        self, name: str, *, kind: str, parts: str | None = None
    ) -> tuple[bytes, str | None]:
        """Bytes for a stored run: ``kind='xlsx'`` (readable workbook, ``parts``
        a comma-separated subset of metadata/model/result) or ``kind='package'``
        (a re-importable Ragnarok Project ``.zip`` of all three artefacts, plus
        this session's Bifrost conversation)."""
        if kind == "package":
            return await self._request_bytes(
                "GET",
                f"/api/runs/{name}/package",
                params=_clean({"session_id": self.session_id}),
            )
        return await self._request_bytes(
            "GET", f"/api/runs/{name}/xlsx", params=_clean({"parts": parts})
        )

    async def export_model_file(
        self,
        fmt: str,
        *,
        result: dict[str, Any] | None = None,
        scenario: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
    ) -> tuple[bytes, str | None]:
        """Bytes for the CURRENT working model in a PyPSA-native / project format.

        ``fmt`` ∈ ``netcdf`` | ``hdf5`` | ``project``. The model is loaded from
        the session (server-side working model) and posted to the matching
        converter endpoint, which builds a ``pypsa.Network`` and serialises it.

        netCDF/HDF5 go through ``build_components`` (the 1:1 builder): costs land in the
        file exactly as the workbook holds them and no discount rate is needed or read.

        Every format resolves the model from ``sessionId`` server-side rather
        than shipping it inline: the session store IS the working model, so this
        avoids pulling a full year of time-series over HTTP only to post it
        straight back — and it cannot disagree with what a run would solve.
        """
        scenario = dict(scenario or {})
        if fmt == "project":
            body = {
                "result": result or {},
                "scenario": scenario,
                "options": options or {},
                "sessionId": self.session_id,
            }
            return await self._request_bytes("POST", "/api/export/project", json=body)
        body = {
            "sessionId": self.session_id,
            "scenario": scenario,
            "options": options or {},
        }
        return await self._request_bytes("POST", f"/api/export/{fmt}", json=body)

    async def import_network_file(
        self, fmt: str, data: bytes, filename: str
    ) -> dict[str, Any]:
        """Upload a PyPSA-native ``netcdf``/``hdf5`` file; return ``{model, runName}``: the
        parsed model JSON (the caller decides replace vs merge) and, when the file was
        solved, the name of the run its results were stored as."""
        return await self._upload(f"/api/import/{fmt}", data, filename) or {}

    async def import_project_file(
        self, data: bytes, filename: str, *, persist: bool
    ) -> dict[str, Any]:
        """Upload a Ragnarok Project ``.zip`` / workbook ``.xlsx``.

        ``persist=False`` → ``/api/import/project/load`` (returns the bundle to
        load into the working model — no History entry, like File→Open).
        ``persist=True`` → ``/api/import/project`` (stores it as a History run).
        """
        path = "/api/import/project" if persist else "/api/import/project/load"
        return await self._upload(path, data, filename)

    # ── project file (project.db) and the project's app state ─────────────────
    async def project_file_guide(self) -> Any:
        return await self._get("/api/project-file/guide")

    async def build_project_file(self, body: dict[str, Any]) -> tuple[bytes, str | None]:
        return await self._request_bytes("POST", "/api/project-file/build", json=body)

    async def export_project_file(self) -> tuple[bytes, str | None]:
        return await self._request_bytes("GET", "/api/project-file", params={"session_id": self.session_id})

    async def open_project_file(self, data: bytes, filename: str) -> Any:
        return await self._upload("/api/project-file", data, filename, {"session_id": self.session_id})

    async def project_template(self, fmt: str) -> tuple[bytes, str | None]:
        return await self._request_bytes("GET", "/api/project-file/template", params={"format": fmt})

    async def get_run_settings(self) -> Any:
        return await self._get("/api/session/run-settings", {"session_id": self.session_id})

    async def run_setting_problems(self) -> list[dict[str, str]]:
        """The run modes of the project that a run would refuse: ``[{setting, reason}]``."""
        out = await self._get("/api/session/run-settings/problems", {"session_id": self.session_id})
        return out.get("problems") or []

    async def get_module_register(self, function: str | None = None) -> Any:
        return await self._get("/api/module-register", {"session_id": self.session_id, **({"function": function} if function else {})})

    async def list_run_choices(self, solve: str | None = None, with_items: list[str] | None = None, pairs: bool = False) -> Any:
        params: dict[str, Any] = {"session_id": self.session_id, "pairs": str(pairs).lower()}
        if solve is not None:
            params["solve"] = solve
        if with_items is not None:
            params["with"] = with_items or [""]  # a single blank = none
        return await self._get("/api/session/run-choices", params)

    async def set_run_settings(self, values: dict[str, Any], reset: list[str] | None = None) -> Any:
        body: dict[str, Any] = {"values": values, "sessionId": self.session_id}
        return await self._put("/api/session/run-settings", {**body, "reset": reset} if reset else body)

    async def get_app_state(self) -> Any:
        return await self._get("/api/session/app-state", {"session_id": self.session_id})

    async def set_app_state(self, state: dict[str, str | None], *, replace: bool) -> Any:
        return await self._put(
            "/api/session/app-state",
            {"state": state, "replace": replace, "sessionId": self.session_id, "source": "mcp"},
        )

    async def _upload(self, path: str, data: bytes, filename: str, params: dict[str, Any] | None = None) -> Any:
        files = {"file": (filename, data, "application/octet-stream")}
        return await self._request("POST", path, files=files, params=_clean(params), timeout=self._until_done())

    # ── server / instance info ─────────────────────────────────────────────────
    async def server_info(self) -> dict[str, Any]:
        """Health, warm-up status, checkout identity, backends and build id in one call."""
        out: dict[str, Any] = {}
        for key, path in (
            ("health", "/api/health"),
            ("status", "/api/status"),
            ("identity", "/api/identity"),
            ("backends", "/api/backends"),
            ("build", "/api/config/build-id"),
        ):
            try:
                out[key] = await self._get(path)
            except RagnarokAPIError as exc:
                out[key] = {"error": exc.detail, "status": exc.status}
        return out

    async def get_log(self) -> Any:
        return await self._get("/api/log")

    async def reload_config(self) -> Any:
        return await self._post("/api/config/reload")

    # ── bundled examples ───────────────────────────────────────────────────────
    async def list_examples(self) -> Any:
        return await self._get("/api/examples")

    async def load_example(self, example_id: str) -> Any:
        return await self._request(
            "POST", f"/api/examples/{example_id}/load", params={"session_id": self.session_id}
        )

    # ── importer catalog / provenance / BYOK secrets ───────────────────────────
    async def list_import_databases(self) -> Any:
        return await self._get("/api/import/databases")

    async def list_starter_packs(self) -> Any:
        return await self._get("/api/import/starter-packs")

    async def list_import_countries(self) -> Any:
        return await self._get("/api/import/countries")

    async def import_provenance(self, limit: int = 50) -> Any:
        return await self._get("/api/import/provenance", {"limit": limit})

    async def list_import_secrets(self) -> Any:
        return await self._get("/api/import/secrets")

    async def put_import_secret(self, name: str, value: str) -> Any:
        return await self._put(f"/api/import/secrets/{name}", {"value": value})

    async def delete_import_secret(self, name: str) -> Any:
        return await self._request("DELETE", f"/api/import/secrets/{name}")

    # ── session extras: distinct values, master model, queue → editor ──────────
    async def distinct_values(self, sheet: str, column: str, *, master: bool = False) -> Any:
        if master:
            return await self._get(
                "/api/session/master/distinct",
                {"sheet": sheet, "column": column, "session_id": self.session_id},
            )
        return await self._get(
            f"/api/session/sheet/{sheet}/distinct",
            {"column": column, "session_id": self.session_id},
        )

    async def import_master(self, data: bytes, filename: str) -> Any:
        return await self._upload(
            "/api/session/master/import", data, filename, {"session_id": self.session_id}
        )

    async def clear_master(self) -> Any:
        return await self._request(
            "POST", "/api/session/master/clear", params={"session_id": self.session_id}
        )

    async def import_queue_item(self, item_id: str) -> Any:
        return await self._request(
            "POST", f"/api/queue/{item_id}/import", params={"session_id": self.session_id}
        )

    async def get_run_model_sheet(self, name: str, sheet: str, offset: int = 0, limit: int = 200) -> Any:
        return await self._get(
            f"/api/runs/{name}/model/sheet/{sheet}", {"offset": offset, "limit": limit}
        )

    # ── workbook / result files ────────────────────────────────────────────────
    async def export_workbook(
        self, scenario: dict[str, Any] | None = None, options: dict[str, Any] | None = None
    ) -> tuple[bytes, str | None]:
        """The INPUT workbook (.xlsx) for the working model — the GUI's Save."""
        model = await self.load_full_model(static_only=True)
        body = {
            "model": model,
            "scenario": scenario or {},
            "options": options or {},
            "sessionId": self.session_id,
        }
        return await self._request_bytes("POST", "/api/export/workbook", json=body)

    async def import_result_file(self, data: bytes, filename: str) -> Any:
        return await self._upload("/api/import/result", data, filename)

    # ── backend plugins: lifecycle, data files, options, actions ───────────────
    async def get_plugin(self, plugin_id: str) -> Any:
        return await self._get(f"/api/plugins/{plugin_id}")

    async def refresh_plugins(self) -> Any:
        return await self._get("/api/plugins", {"refresh": "true"})

    async def install_plugin(self, data: bytes, filename: str) -> Any:
        return await self._upload("/api/plugins/install", data, filename)

    async def uninstall_plugin(self, plugin_id: str) -> Any:
        return await self._request("DELETE", f"/api/plugins/{plugin_id}")

    async def list_plugin_files(self, plugin_id: str) -> Any:
        return await self._get(f"/api/plugins/{plugin_id}/files")

    async def upload_plugin_file(self, plugin_id: str, data: bytes, filename: str) -> Any:
        return await self._upload(f"/api/plugins/{plugin_id}/files", data, filename)

    async def delete_plugin_file(self, plugin_id: str, filename: str) -> Any:
        return await self._request("DELETE", f"/api/plugins/{plugin_id}/files/{filename}")

    async def plugin_options(self, plugin_id: str, name: str, config: dict[str, Any] | None = None) -> Any:
        return await self._post(
            f"/api/plugins/{plugin_id}/options",
            {"name": name, "config": config or {}, "sessionId": self.session_id},
        )

    async def plugin_action(self, plugin_id: str, hook: str, config: dict[str, Any] | None = None) -> Any:
        return await self._post(
            f"/api/plugins/{plugin_id}/action", {"hook": hook, "config": config or {}}
        )

    async def list_frontend_plugins(self, plugin_id: str | None = None) -> Any:
        return await self._get("/api/session/frontend-plugins", {"session_id": self.session_id, "plugin_id": plugin_id})

    async def install_frontend_plugin(self, data: bytes, filename: str, *, dry_run: bool = False) -> Any:
        params = {"session_id": self.session_id, "dry_run": "true" if dry_run else None}
        return await self._upload("/api/session/frontend-plugins", data, filename, params)

    async def uninstall_frontend_plugin(self, plugin_id: str) -> Any:
        path = f"/api/session/frontend-plugins/{quote(plugin_id, safe='')}"
        return await self._request("DELETE", path, params={"session_id": self.session_id})

    async def install_tab_module_zip(self, data: bytes, filename: str) -> Any:
        return await self._upload("/api/modules/install", data, filename)

    # ── siting (renewable potentials; only apply and remove change the model) ──
    def _of_session(self, **more: Any) -> dict[str, Any]:
        return {"session_id": self.session_id, **more}

    def _with_file(self, data: bytes, filename: str, form: dict[str, Any]) -> dict[str, Any]:
        return {
            "files": {"file": (filename, data, "application/octet-stream")},
            "data": {**{k: str(v) for k, v in form.items()}, "sessionId": self.session_id},
            "timeout": self._until_done(),
        }

    async def siting_potentials(self) -> Any:
        return await self._get("/api/siting/potentials", self._of_session())

    async def siting_potential(self, potential_id: str) -> Any:
        return await self._get(f"/api/siting/potentials/{potential_id}", self._of_session())

    def _with_files(self, files: list[tuple[str, Any]], form: dict[str, Any]) -> dict[str, Any]:
        """Several files as streams: a large raster is not read into memory."""
        return {**self._with_file(b"", "", form), "files": [("file", (name, data, "application/octet-stream")) for name, data in files]}

    async def siting_upload(self, files: list[tuple[str, Any]], name: str) -> Any:
        return await self._request("POST", "/api/siting/potentials", **self._with_files(files, {"name": name}))

    async def siting_add_files(self, potential_id: str, files: list[tuple[str, Any]]) -> Any:
        return await self._request("POST", f"/api/siting/potentials/{potential_id}/files", **self._with_files(files, {}))

    async def siting_from_screening(self, body: dict[str, Any]) -> Any:
        return await self._post("/api/siting/potentials/from-screening", {**body, "sessionId": self.session_id})

    async def siting_delete(self, potential_id: str) -> Any:
        return await self._request("DELETE", f"/api/siting/potentials/{potential_id}", params=self._of_session())

    async def siting_set_plan(self, potential_id: str, plan: dict[str, Any]) -> Any:
        return await self._request("PUT", f"/api/siting/potentials/{potential_id}/plan", json=plan, params=self._of_session())

    async def siting_upload_availability(self, potential_id: str, data: bytes, filename: str, form: dict[str, Any]) -> Any:
        return await self._request("POST", f"/api/siting/potentials/{potential_id}/availability", **self._with_file(data, filename, form))

    async def siting_forget_availability(self, potential_id: str, kind: str) -> Any:
        return await self._request("DELETE", f"/api/siting/potentials/{potential_id}/availability", params=self._of_session(kind=kind))

    async def siting_weather(self, potential_id: str) -> Any:
        return await self._request("POST", "/api/siting/weather", json={"potentialId": potential_id, "sessionId": self.session_id}, timeout=self._until_done())

    async def siting_preview(self, potential_id: str, if_applied: str = "") -> Any:
        body = {"potentialId": potential_id, "ifApplied": if_applied, "sessionId": self.session_id}
        return await self._request("POST", "/api/siting/preview", json=body, params={"with_map": "false"}, timeout=self._until_done())

    async def siting_apply(self, potential_id: str, if_applied: str) -> Any:
        body = {"potentialId": potential_id, "ifApplied": if_applied, "sessionId": self.session_id}
        return await self._request("POST", "/api/siting/apply", json=body, timeout=self._until_done())

    async def siting_remove(self, applications: list[str]) -> Any:
        return await self._post("/api/siting/remove", {"applications": applications, "sessionId": self.session_id})

    # ── PyPSA-Earth (external workflow build → network fragment) ───────────────
    async def pypsa_earth_available(self) -> Any:
        return await self._get("/api/pypsa-earth/available")

    async def pypsa_earth_configure(self, directory: str) -> Any:
        return await self._post("/api/pypsa-earth/configure", {"dir": directory})

    async def pypsa_earth_build(self, req: dict[str, Any]) -> Any:
        return await self._post("/api/pypsa-earth/build", {**req, "sessionId": self.session_id})

    async def pypsa_earth_builds(self) -> Any:
        return await self._get("/api/pypsa-earth/builds")

    async def pypsa_earth_build_status(self, job_id: str) -> Any:
        return await self._get(f"/api/pypsa-earth/build/{job_id}")

    async def pypsa_earth_build_result(self, job_id: str) -> Any:
        return await self._get(f"/api/pypsa-earth/build/{job_id}/result")

    async def pypsa_earth_stop(self, job_id: str) -> Any:
        return await self._post(f"/api/pypsa-earth/build/{job_id}/stop")

    # ── BEGIN analysis block (WA7/WA8): server-side results + Forge/Build helpers ─
    async def compare_runs(self, runs: list[str], topics: list[str] | None = None, metrics: list[str] | None = None,
                           groupby: str | None = None, max_points: int | None = None) -> Any:
        return await self._get(
            "/api/results/compare",
            {"runs": ",".join(runs), "topics": ",".join(topics) if topics else None, "session_id": self.session_id,
             **({"metrics": ",".join(metrics)} if metrics else {}), **({"groupby": groupby} if groupby else {}),
             **({"maxPoints": max_points} if max_points is not None else {})},
        )

    async def get_kpis(self, run_name: str, period: int | None = None) -> Any:
        return await self._get(f"/api/runs/{run_name}/kpis", {"period": period})

    async def get_run_period(self, run_name: str, period: int, **params: Any) -> Any:
        return await self._get(f"/api/runs/{run_name}/period/{period}", params)

    async def get_run_analysis(self, run_name: str, topic: str, **params: Any) -> Any:
        return await self._get(f"/api/runs/{run_name}/analysis/{topic}", params)

    async def get_metric_options(self, run_name: str, focus: str, **params: Any) -> Any:
        return await self._get(f"/api/runs/{run_name}/metrics", {"focus": focus, **params})

    async def get_run_pivot(self, run_name: str, **body: Any) -> Any:
        return await self._post(f"/api/runs/{run_name}/pivot", {k: v for k, v in body.items() if v is not None})

    async def compare_companies(self, run_name: str, sort_by: str | None = None, period: int | None = None) -> Any:
        return await self._get(f"/api/runs/{run_name}/companies", {"sort_by": sort_by, "period": period})

    async def get_asset_details(self, run_name: str, **params: Any) -> Any:
        return await self._get(f"/api/runs/{run_name}/assets", params)

    async def forge_snap(self, **body: Any) -> Any:
        return await self._post("/api/forge/snap", {**body, "sessionId": self.session_id})

    async def forge_adjust(self, body: dict[str, Any], *, revert: bool = False) -> Any:
        path = "/api/forge/adjust/revert" if revert else "/api/forge/adjust"
        return await self._post(path, {**body, "sessionId": self.session_id})

    async def forge_round(self, body: dict[str, Any]) -> Any:
        return await self._post("/api/forge/round", {**body, "sessionId": self.session_id})

    async def list_conversions(self) -> Any:
        return await self._get("/api/build/conversions", {"session_id": self.session_id})

    async def build_conversion(self, **body: Any) -> Any:
        return await self._post("/api/build/conversion", {**body, "sessionId": self.session_id})

    async def merge_fragment(self, fragment: dict[str, Any], *, apply: bool = False) -> Any:
        return await self._post(
            "/api/session/merge-fragment",
            {"fragment": fragment, "apply": apply, "sessionId": self.session_id},
        )

    # ── END analysis block ─────────────────────────────────────────────────────

    # ── apply helpers — persist a build/transform result into the session ──────
    async def apply_fragment(self, fragment: dict[str, Any]) -> Any:
        """Merge an importer/siting/PyPSA-Earth fragment the way the GUI's
        "Add to workbook" does (append + name dedupe, snapshot union) and save."""
        # One merge implementation, server-side (shared with the GUI).
        return await self.merge_fragment(fragment, apply=True)

    async def load_fragment(self, fragment: dict[str, Any], filename: str) -> Any:
        """Replace the working model by a fragment. The merge into an empty model writes the fragment's
        ``snapshots`` list and provenance, which are not in its ``sheets``."""
        built = await self._post(
            "/api/session/merge-fragment", {"fragment": fragment, "model": {}, "sessionId": self.session_id}
        )
        return await self.save_model(built["model"], filename=filename)

    async def save_model(self, model: dict[str, list[dict[str, Any]]], filename: str | None = None) -> Any:
        """Replace the session's working model.

        ``filename`` names a model that is a DIFFERENT project (an import, a fresh build). Without it the model
        is an edit of the current project, which keeps its name.
        """
        scenario_name = ""
        if filename is None:
            meta = await self.get_meta() or {}
            filename, scenario_name = str(meta.get("filename") or ""), str(meta.get("scenarioName") or "")
        return await self._post(
            "/api/session/model",
            {"model": model, "sessionId": self.session_id, "filename": filename, "scenarioName": scenario_name},
        )

    async def merge_sheets(self, sheets: dict[str, list[dict[str, Any]]]) -> Any:
        """Merge sheets into the current working model (used after import/transform)."""
        model = await self.load_full_model()
        model.update(sheets)
        return await self.save_model(model)

    # ── BEGIN run-spec block (WA3-WA6): run-options reference, scenarios, DSL ───
    # Used by backend/mcp/tools/run/scenarios.py. Read-only except where noted.
    async def get_run_options_reference(self, key: str | None = None) -> Any:
        """``GET /api/run-options`` - the run-options index, or every field of ``key``."""
        return await self._get("/api/run-options", {"key": key})

    async def list_scenarios(self) -> Any:
        """Saved scenario presets (short rows) from the model's RAGNAROK_Scenarios sheet."""
        return await self._get("/api/scenarios", {"session_id": self.session_id})

    async def get_scenario(self, scenario_id: str) -> Any:
        """One full scenario preset."""
        return await self._get(
            f"/api/scenarios/{scenario_id}", {"session_id": self.session_id}
        )

    async def list_carbon_schedules(self) -> Any:
        """The model's carbon-schedule library (RAGNAROK_CarbonSchedules)."""
        return await self._get(
            "/api/scenarios/carbon-schedules", {"session_id": self.session_id}
        )

    async def get_custom_dsl(self) -> Any:
        """The model's RAGNAROK_CustomDSL sheet text, parsed per line."""
        return await self._get("/api/scenarios/dsl", {"session_id": self.session_id})

    async def resolve_scenario(
        self,
        scenario_id: str,
        *,
        ui_options: dict[str, Any] | None = None,
        carbon_schedule_id: str | None = None,
        options_patch: dict[str, Any] | None = None,
        run_label: str | None = None,
    ) -> Any:
        """The ``{scenario, options}`` run body for a saved scenario (does not queue)."""
        return await self._post(
            "/api/scenarios/resolve",
            self._sid_body(
                {
                    "scenarioId": scenario_id,
                    "uiOptions": ui_options,
                    "carbonScheduleId": carbon_schedule_id,
                    "optionsPatch": options_patch,
                    "runLabel": run_label,
                }
            ),
        )
    async def validate_run(
        self, scenario: dict[str, Any], options: dict[str, Any]
    ) -> Any:
        """``POST /api/validate`` for a specific run body: model errors plus the pre-run guards."""
        return await self._post(
            "/api/validate", self._sid_body({"scenario": scenario, "options": options})
        )

    async def set_static_sheets(self, sheets: dict[str, list[dict[str, Any]]]) -> Any:
        """Replace whole static sheets of the working model; every other sheet and every time series stays."""
        return await self._post("/api/session/model/static", self._sid_body({"model": sheets}))

    async def save_scenario(
        self, scenario_id: str, fields: dict[str, Any], *, activate: bool = False
    ) -> Any:
        """Create or update a saved scenario preset (fields merge over the stored one)."""
        return await self._put(
            f"/api/scenarios/{scenario_id}",
            {"sessionId": self.session_id, "fields": fields, "activate": activate},
        )

    async def activate_scenario(self, scenario_id: str) -> Any:
        return await self._request(
            "POST", f"/api/scenarios/{scenario_id}/activate", params={"session_id": self.session_id}
        )

    async def delete_scenario(self, scenario_id: str) -> Any:
        return await self._request(
            "DELETE", f"/api/scenarios/{scenario_id}", params={"session_id": self.session_id}
        )

    async def set_custom_dsl(self, text: str, *, allow_errors: bool = False) -> Any:
        """Replace the model's RAGNAROK_CustomDSL sheet (refused on parse errors unless allowed)."""
        return await self._put(
            "/api/scenarios/dsl",
            {"sessionId": self.session_id, "text": text, "allowErrors": allow_errors},
        )
    # ── END run-spec block ──────────────────────────────────────────────────────

    # ── BEGIN components block (P8-P18, P41-P43): PyPSA-native I/O, seasonal ratings ─
    async def seasonal_rating(self, **kw: Any) -> Any:
        body = self._sid_body({})
        body.update({k: v for k, v in kw.items() if v is not None})
        return await self._post("/api/transform/seasonal-rating", body)

    async def import_pypsa_file(
        self, kind: str, data: bytes, filename: str, params: dict[str, Any] | None = None
    ) -> dict[str, list[dict[str, Any]]]:
        """Upload a PyPSA Excel / CSV-zip / MATPOWER / pandapower file; returns the model JSON.

        Raises:
            RagnarokSettingUp: the backend answered 202 (pandapower env being built).
        """
        out = await self._upload(f"/api/import/{kind}", data, filename, params)
        if isinstance(out, dict) and out.get("status") == "setting_up":
            raise RagnarokSettingUp(out)
        self.last_import_notes: list[str] = list((out or {}).get("notes") or [])
        return (out or {}).get("model") or {}

    async def export_pypsa_native(
        self, kind: str, *, scenario: dict[str, Any] | None = None, options: dict[str, Any] | None = None
    ) -> tuple[bytes, str | None]:
        """Bytes of the working model as PyPSA Excel (``pypsa-excel``) or CSV-folder zip (``pypsa-csv``)."""
        scenario = dict(scenario or {})
        body = {"sessionId": self.session_id, "scenario": scenario, "options": options or {}}
        return await self._request_bytes("POST", f"/api/export/{kind}", json=body)

    async def pypsa_io_capabilities(self) -> Any:
        return await self._get("/api/import/pypsa-io/capabilities")
    # ── END components block ────────────────────────────────────────────────────

    # ── BEGIN piecewise block (P10): curves on <list>-<attr>-pw sheets ───────────
    # Used by backend/mcp/tools/model/piecewise.py.
    async def piecewise_catalog(self) -> Any:
        """``GET /api/piecewise/catalog`` - supported curves, option key, methods."""
        return await self._get("/api/piecewise/catalog")

    async def piecewise_check(self, list_name: str, attribute: str, rows: list[dict[str, Any]]) -> Any:
        """``POST /api/piecewise/check`` - parse + classify rows without building a network."""
        return await self._post(
            "/api/piecewise/check", {"listName": list_name, "attribute": attribute, "rows": rows}
        )

    async def piecewise_options_check(self, piecewise_options: Any) -> Any:
        """``POST /api/piecewise/options/check`` - validate + normalise ``options.piecewiseOptions``."""
        return await self._post("/api/piecewise/options/check", {"piecewiseOptions": piecewise_options})

    async def get_piecewise_rows(self, sheet: str) -> list[dict[str, Any]]:
        """All rows of a ``-pw`` sheet in the session ([] when the sheet does not exist)."""
        try:
            page = await self.get_sheet_page(sheet, 0, 10_000_000)
        except RagnarokAPIError as exc:
            if exc.status == 404:
                return []
            raise
        return list(page.get("rows") or [])

    async def replace_piecewise_curve(self, sheet: str, name: str, rows: list[dict[str, Any]]) -> None:
        """Replace one component's breakpoint rows (empty ``rows`` clears the curve)."""
        existing = await self.get_piecewise_rows(sheet)
        drop = [i for i, r in enumerate(existing) if str(r.get("name")) == name]
        if drop:
            await self.patch_sheet(sheet, [{"op": "deleteRows", "rows": drop}])
        for row in rows:
            await self.add_row(sheet, row)
    # ── END piecewise block ─────────────────────────────────────────────────────

    # ── optimise / statistics / network-ops block (P19-P39) ─────────────────────
    async def optimise_options(self) -> Any:
        """``GET /api/optimise/options`` - installed solvers and n.optimize option keys."""
        return await self._get("/api/optimise/options")

    async def export_lp(self, file_name: str, scenario: dict[str, Any] | None, options: dict[str, Any] | None) -> Any:
        body = self._sid_body({"fileName": file_name, "scenario": scenario, "options": options})
        return await self._request("POST", "/api/optimise/export-lp", json=body, timeout=self._until_done())

    async def consistency_check(self, strict: list[str] | None, check_dtypes: bool, options: dict[str, Any] | None) -> Any:
        body = self._sid_body({"strict": strict, "checkDtypes": check_dtypes, "options": options})
        return await self._post("/api/analysis/consistency", body)

    async def network_analysis(self, include: list[str] | None, cycle_basis_method: str, max_branches: int | None) -> Any:
        body = self._sid_body({"include": include, "cycleBasisMethod": cycle_basis_method, "maxBranches": max_branches})
        return await self._post("/api/analysis/network", body)

    async def statistics_query(self, run_name: str, metric: str, **kw: Any) -> Any:
        body = {"runName": run_name, "metric": metric}
        body.update({k: v for k, v in kw.items() if v is not None})
        return await self._post("/api/statistics/query", body)

    async def temporal_cluster(self, **kw: Any) -> Any:
        return await self._post("/api/transform/temporal", self._sid_body(kw))

    async def slice_network(self, **kw: Any) -> Any:
        return await self._post("/api/transform/slice", self._sid_body(kw))

    async def merge_network(self, **kw: Any) -> Any:
        return await self._post("/api/transform/merge", self._sid_body(kw))
    # ── END optimise block ──────────────────────────────────────────────────────

    # ── BEGIN demand-db block (D2): self-hosted hourly demand snapshot ───────────
    # Used by backend/mcp/tools/tools/importers.py.
    async def demand_db_coverage(self) -> Any:
        """``GET /api/demand-db/coverage`` - series, years, licences, definitions."""
        return await self._get("/api/demand-db/coverage")

    async def demand_db_slice(
        self, series: str | None, country: str | None, year_from: int | None, year_to: int | None
    ) -> Any:
        """``GET /api/demand-db/slice`` - one series' hourly load for a year window."""
        return await self._get(
            "/api/demand-db/slice",
            {"series": series, "country": country, "year_from": year_from, "year_to": year_to, "session_id": self.session_id},
        )
    # ── END demand-db block ─────────────────────────────────────────────────────

    # ── BEGIN siting-screening block ────────────────────────────────────────────
    # Used by backend/mcp/tools/renewables/siting_screening.py. Datasets are per session.
    _SCREEN = "/api/screening"

    async def screening_upload(
        self, series: bytes, series_name: str, *, sites: bytes | None, sites_name: str, validate_only: bool,
        form: dict[str, Any],
    ) -> Any:
        files: dict[str, Any] = {"file": (series_name, series, "application/octet-stream")}
        if sites is not None:
            files["sitesFile"] = (sites_name, sites, "application/octet-stream")
        data = {k: str(v) for k, v in (_clean(form) or {}).items()}
        data["sessionId"] = self.session_id
        return await self._request(
            "POST", f"{self._SCREEN}/{'validate' if validate_only else 'datasets'}", files=files, data=data
        )

    async def screening_list(self, kind: str | None = None) -> Any:
        return await self._get(f"{self._SCREEN}/datasets", {"sessionId": self.session_id, "kind": kind})

    async def screening_get(self, dataset_id: str) -> Any:
        return await self._get(f"{self._SCREEN}/datasets/{dataset_id}", {"sessionId": self.session_id})

    async def screening_delete(self, dataset_id: str) -> Any:
        return await self._request(
            "DELETE", f"{self._SCREEN}/datasets/{dataset_id}", params={"sessionId": self.session_id}
        )

    async def screening_post(self, route: str, body: dict[str, Any]) -> Any:
        """POST one of correlation / lagged / profiles / metrics / optimise / cluster."""
        return await self._post(f"{self._SCREEN}/{route}", {**(_clean(body) or {}), "sessionId": self.session_id})
    # ── END siting-screening block ──────────────────────────────────────────────

    # ── Flow (graphical scenario tree, experimental) ────────────────────────────
    async def get_flow(self) -> Any:
        return await self._get("/api/flow", {"session_id": self.session_id})

    async def save_flow(self, flow: dict[str, Any]) -> Any:
        return await self._put("/api/flow", {"sessionId": self.session_id, "flow": flow})

    async def plan_flow(
        self,
        flow: dict[str, Any] | None = None,
        target_node_ids: list[str] | None = None,
        force: bool = False,
    ) -> Any:
        body: dict[str, Any] = {"sessionId": self.session_id, "force": force}
        if flow is not None:
            body["flow"] = flow
        if target_node_ids is not None:
            body["targetNodeIds"] = target_node_ids
        return await self._post("/api/flow/plan", body)

    async def run_flow(
        self,
        target_node_ids: list[str] | None = None,
        force: bool = False,
        dry_run: bool = False,
    ) -> Any:
        body: dict[str, Any] = {"sessionId": self.session_id, "force": force, "dryRun": dry_run}
        if target_node_ids is not None:
            body["targetNodeIds"] = target_node_ids
        return await self._post("/api/flow/run", body)

    async def list_flow_modules(self, search: str = "") -> Any:
        return await self._get("/api/flow/modules", {"session_id": self.session_id, "search": search})

    async def add_flow_module(self, module: str, under: list[str] | str | None, name: str | None, solves: str | None = None, into: str | None = None) -> Any:
        return await self._post("/api/flow/modules", {"sessionId": self.session_id, "module": module, "under": under, "name": name, "solves": solves, "into": into})

    async def add_flow_case(self, body: dict[str, Any]) -> Any:
        return await self._post("/api/flow/cases/add", {**body, "sessionId": self.session_id})

    async def change_flow_case(self, body: dict[str, Any]) -> Any:
        return await self._post("/api/flow/cases/change", {**body, "sessionId": self.session_id})

    async def compare_flow_case(self, body: dict[str, Any]) -> Any:
        return await self._post("/api/flow/cases/compare", {**body, "sessionId": self.session_id})

    async def delete_flow_case(self, body: dict[str, Any]) -> Any:
        return await self._post("/api/flow/cases/delete", {**body, "sessionId": self.session_id})

    async def apply_flow_case(self, body: dict[str, Any]) -> Any:
        return await self._post("/api/flow/cases/apply", {**body, "sessionId": self.session_id})

    async def export_flow(self, include_model: bool = False) -> Any:
        return await self._post("/api/flow/export", {"sessionId": self.session_id, "includeModel": include_model})

    async def import_flow(self, package: dict[str, Any], load_model: bool = False) -> Any:
        return await self._post("/api/flow/import", {"sessionId": self.session_id, "package": package, "loadModel": load_model})


def _clean(params: dict[str, Any] | None) -> dict[str, Any] | None:
    """Drop ``None`` values so they don't serialize as the string ``"None"``."""
    if not params:
        return None
    return {k: v for k, v in params.items() if v is not None}


def _filename_from_disposition(value: str | None) -> str | None:
    """Pull the ``filename`` out of a ``Content-Disposition`` header, if any."""
    if not value:
        return None
    match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', value)
    return match.group(1).strip() if match else None


def _error_detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict) and "detail" in body:
            return str(body["detail"])
    except Exception:  # noqa: BLE001 — non-JSON error body
        pass
    return resp.text[:500] or f"HTTP {resp.status_code}"
