import { useCallback, useEffect, useRef, useState } from 'react';
import type { ShownRun } from 'results/results/analytics/useShownRun';
import { API_BASE } from 'app/constants';
import { BackendRunMeta, WorkspaceTab } from 'app/types';
import { useToast } from 'app/components/Toast';

/** The runs stored on the backend: list, rename, export, delete. */
export function useStoredRuns({ shownRun, tab, setStatus }: { shownRun: ShownRun; tab: WorkspaceTab; setStatus: (status: string) => void }) {
  const { showToast } = useToast();
  const { setActiveRunName } = shownRun;

  // Run history lives entirely on the backend (the single source of truth) —
  // see `refreshBackendRuns` / `backendRuns` below. There is no browser-side
  // history store anymore.

  const [backendRuns, setBackendRuns] = useState<BackendRunMeta[]>([]);

  // Filenames of external result imports currently being converted to History
  // entries. Importing a full-year result takes tens of seconds (parse + derive
  // analytics + build the run db), so History shows a "Converting…" placeholder
  // row per in-flight import until the real entry lands.
  const [convertingImports, setConvertingImports] = useState<string[]>([]);
  // Per-stored-run in-flight activity (run name → label like "Importing" /
  // "Exporting" / "Deleting"), so each History row shows a spinner + label while
  // an action on it is running — the way the Queue shows "Running".
  const [runActivity, setRunActivity] = useState<Record<string, string>>({});
  const setRunBusy = useCallback((name: string, label: string | null) => {
    setRunActivity((current) => {
      if (label === null) {
        if (!(name in current)) return current;
        const next = { ...current };
        delete next[name];
        return next;
      }
      return { ...current, [name]: label };
    });
  }, []);

  // ── Backend-stored runs ─────────────────────────────────────────────────
  // Every successful solve is persisted server-side (the backend is the single
  // source of truth for run history). These handlers list, open, download, and
  // delete those runs; `backendRuns` powers both the History tab and Analytics
  // → Comparison.
  const runsValidatedRef = useRef(false);
  const refreshBackendRuns = useCallback(async (): Promise<BackendRunMeta[]> => {
    try {
      const resp = await fetch(`${API_BASE}/api/runs`);
      if (!resp.ok) return [];
      const data = await resp.json();
      const runs: BackendRunMeta[] = Array.isArray(data.runs) ? data.runs : [];
      setBackendRuns(runs);
      // A restored active run that no longer exists in History falls back to none
      // (checked once, on the first successful listing of this page lifetime).
      if (!runsValidatedRef.current) {
        runsValidatedRef.current = true;
        setActiveRunName((current) => (current && !runs.some((r) => r.name === current) ? null : current));
      }
      return runs;
    } catch {
      // Backend unreachable — leave the list as-is.
      return [];
    }
  }, [setActiveRunName]);

  useEffect(() => {
    void refreshBackendRuns();
  }, [refreshBackendRuns]);

  // Rename a stored run in place (History row label → input). The backend
  // renames the .db, identity, and display labels together; here we patch the
  // list with the returned meta and follow the active-run pointer so the open
  // result viewer / package download keep working under the new name.
  const handleRenameBackendRun = useCallback(async (name: string, newNameRaw: string) => {
    const newName = newNameRaw.trim();
    if (!newName || newName === name) return;
    try {
      const resp = await fetch(`${API_BASE}/api/runs/${encodeURIComponent(name)}/rename`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ newName }),
      });
      if (!resp.ok) {
        const detail = await resp.json().catch(() => null) as { detail?: string } | null;
        throw new Error(detail?.detail || `Rename failed (status ${resp.status}).`);
      }
      const meta = (await resp.json()) as BackendRunMeta;
      setBackendRuns((prev) => prev.map((m) => (m.name === name ? meta : m)));
      setActiveRunName((current) => (current === name ? meta.name : current));
      showToast(`Renamed run to ${meta.name}`, 'success');
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Rename failed.', 'error');
    }
  }, [showToast, setActiveRunName]);

  // Auto-refresh the History list while the History tab is open, so a run that
  // finishes elsewhere (or an import) appears without a browser reload. Polling
  // only runs while the tab is visible to avoid needless backend chatter.
  useEffect(() => {
    if (tab !== 'History') return;
    const timer = setInterval(() => void refreshBackendRuns(), 5000);
    return () => clearInterval(timer);
  }, [tab, refreshBackendRuns]);

  // Run an export as a BACKGROUND JOB: POST to create it, poll until the build
  // finishes (a full-year workbook can take minutes), then stream the download
  // — the backend deletes the artefact once the bytes are sent. The browser
  // never hangs on a pending download, and progress is surfaced via toasts.
  const runExportJob = async (
    name: string,
    kind: 'xlsx' | 'package',
    parts?: string[],
  ): Promise<void> => {
    const label = kind === 'package' ? 'project (.zip)' : 'workbook (.xlsx)';
    setRunBusy(name, 'Exporting');
    try {
      const createResp = await fetch(`${API_BASE}/api/exports`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, kind, parts }),
      });
      if (!createResp.ok) {
        throw new Error((await createResp.text()) || `Export failed (HTTP ${createResp.status}).`);
      }
      const { jobId } = (await createResp.json()) as { jobId: string };
      setStatus(`Building ${label}…`);
      showToast(`Building ${label} — this can take a moment for a full run.`, 'info');

      // Poll for completion. Generous ceiling for a full-year Result export.
      const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
      const deadline = Date.now() + 10 * 60 * 1000;
      for (;;) {
        await sleep(800);
        const stResp = await fetch(`${API_BASE}/api/exports/${encodeURIComponent(jobId)}`);
        if (!stResp.ok) throw new Error('Export job expired before it finished.');
        const job = (await stResp.json()) as { status: string; error?: string };
        if (job.status === 'ready') break;
        if (job.status === 'error') throw new Error(job.error || 'Export build failed.');
        if (Date.now() > deadline) throw new Error('Export timed out while building.');
      }

      // Ready: trigger the download via a programmatic <a download> click. The
      // GET streams the file and the backend deletes it afterwards. (A bare
      // window.open here would be popup-blocked — it runs after the async poll,
      // outside the original click's gesture context.)
      const a = document.createElement('a');
      a.href = `${API_BASE}/api/exports/${encodeURIComponent(jobId)}/download`;
      a.rel = 'noopener';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setStatus(`${label} ready — downloading.`);
      showToast(`${label} ready`, 'success');
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Export failed.';
      setStatus(msg);
      showToast(msg, 'error');
    } finally {
      setRunBusy(name, null);
    }
  };

  // Explicit Excel export — the ONLY path that creates a workbook (the backend
  // never auto-writes xlsx). `parts` mirrors the Export dialog's checkboxes.
  // Export one or more stored runs as Excel workbooks. Runs are built and
  // downloaded sequentially so a multi-select doesn't fire N concurrent export
  // jobs at the backend (or N simultaneous browser downloads).
  const handleDownloadBackendXlsx = (names: string[], parts?: string[]) => {
    void (async () => {
      for (const name of names) await runExportJob(name, 'xlsx', parts);
    })();
  };

  // Export one or more stored runs as full Ragnarok Project packages (.zip of
  // all three files: bundle JSON + meta JSON + readable xlsx). Sequential, same
  // rationale as the xlsx path above.
  const handleExportBackendProject = (names: string[]) => {
    void (async () => {
      for (const name of names) await runExportJob(name, 'package');
    })();
  };

  const handleDeleteBackendRuns = async (names: string[]) => {
    // Delete all selected, then refresh once.
    names.forEach((name) => setRunBusy(name, 'Deleting'));
    await Promise.all(
      names.map((name) =>
        fetch(`${API_BASE}/api/runs/${encodeURIComponent(name)}`, { method: 'DELETE' }).catch(() => undefined),
      ),
    );
    names.forEach((name) => setRunBusy(name, null));
    setActiveRunName((current) => (current && names.includes(current) ? null : current));
    void refreshBackendRuns();
  };

  return {
    backendRuns, refreshBackendRuns, convertingImports, setConvertingImports, runActivity, setRunBusy, handleRenameBackendRun,
    handleDownloadBackendXlsx, handleExportBackendProject, handleDeleteBackendRuns,
  };
}

export type StoredRuns = ReturnType<typeof useStoredRuns>;
