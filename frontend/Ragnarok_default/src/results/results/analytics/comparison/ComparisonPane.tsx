import React, { useEffect, useMemo, useRef, useState } from 'react';
import { BackendRunMeta } from 'app/types';
import { ComparisonResponse, fetchRunComparison } from 'results/results/analytics/api/resultsDerived';
import { readLimit } from 'app/project_settings/logic/limits';
import { useAsync } from 'app/hooks/useAsync';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { ComparisonMatrix, ComparisonScenario, ComparisonStatus } from './ComparisonMatrix';

// Topics shown by default; the others are switched on from the "Show" chips.
const DEFAULT_TOPICS = ['kpi', 'generation-mix'];

interface Props {
  /** Every backend-stored run meta (the single source of truth for history). */
  backendRuns: BackendRunMeta[];
  /** Name of the run currently shown in the viewer (highlighted as "active"). */
  activeRunName: string | null;
  currencySymbol: string;
}

// ── Searchable multi-select scenario picker ───────────────────────────────────

function ScenarioPicker({ available, selected, max, onAdd, onRemove }: {
  available: BackendRunMeta[];
  selected: string[];
  /** Settings → Limits → Runs compared side by side; null = no limit. */
  max: number | null;
  onAdd: (name: string) => void;
  onRemove: (name: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDocMouseDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDocMouseDown);
    return () => document.removeEventListener('mousedown', onDocMouseDown);
  }, [open]);

  const byName = useMemo(() => new Map(available.map((r) => [r.name, r])), [available]);
  const full = max !== null && selected.length >= max;
  const q = query.trim().toLowerCase();
  const candidates = available.filter(
    (r) => !selected.includes(r.name) && (q === '' || r.label.toLowerCase().includes(q)),
  );

  return (
    <div className="cmp-picker">
      <span className="cmp-toolbar-label">Scenarios <em>({selected.length}{max === null ? '' : `/${max}`})</em></span>

      {selected.map((name) => (
        <span key={name} className="cmp-sel-chip" title={byName.get(name)?.label || name}>
          <span className="cmp-sel-label">{byName.get(name)?.label || name}</span>
          <button type="button" className="cmp-sel-x" aria-label="Remove scenario" onClick={() => onRemove(name)}>×</button>
        </span>
      ))}

      <div className="cmp-dropdown" ref={ref}>
        <button
          type="button"
          className="cmp-add-btn"
          disabled={full}
          title={full ? `Settings → Limits → Runs compared side by side is ${max}` : 'Add a scenario'}
          onClick={() => setOpen((o) => !o)}
        >
          + Add scenario
        </button>
        {open && !full && (
          <div className="cmp-dropdown-panel">
            <input
              autoFocus
              className="cmp-dropdown-search"
              placeholder="Search runs…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <div className="cmp-dropdown-list">
              {candidates.length === 0 ? (
                <div className="cmp-dropdown-empty">No matching runs</div>
              ) : (
                candidates.map((r) => (
                  <button key={r.name} type="button" className="cmp-dropdown-item" onClick={() => onAdd(r.name)}>
                    <span className="cmp-dropdown-item-label">{r.label}</span>
                    {r.scenarioYear ? <span className="cmp-dropdown-item-meta">{r.scenarioYear}</span> : null}
                  </button>
                ))
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// ── Comparison pane ───────────────────────────────────────────────────────────

export function ComparisonPane({ backendRuns, activeRunName, currencySymbol }: Props) {
  // Column order = chosen run names. The matrix data is one server request
  // (`GET /api/results/compare`) for the selected runs and the shown topics.
  const [selected, setSelected] = usePersistedState<string[]>('ui:comparison:selected-runs', activeRunName ? [activeRunName] : []);
  const [enabled, setEnabled] = usePersistedState<string[]>('ui:comparison:enabled-topics', DEFAULT_TOPICS);

  // Points of each dispatch series; empty = 600, 0 = every snapshot.
  const [maxPoints, setMaxPoints] = usePersistedState<number | null>('ui:comparison:max-points', null);

  useEffect(() => {
    // The run list is empty until the first listing lands; a restored selection must survive that.
    if (backendRuns.length === 0) return;
    setSelected((prev) => {
      const next = prev.filter((n) => backendRuns.some((r) => r.name === n));
      return next.length === prev.length ? prev : next;
    });
  }, [backendRuns, setSelected]);

  const metaByName = useMemo(() => new Map(backendRuns.map((r) => [r.name, r])), [backendRuns]);

  const request = selected.length >= 2 && enabled.length > 0
    ? `${selected.join(',')}|${[...enabled].sort().join(',')}|${maxPoints ?? ''}`
    : null;
  const { data, loading, error } = useAsync<ComparisonResponse>(
    request,
    () => fetchRunComparison(selected, enabled, maxPoints),
  );
  const status: ComparisonStatus = error
    ? { state: 'error', message: error }
    : loading ? { state: 'loading' } : { state: 'ready' };

  const scenarios: ComparisonScenario[] = selected.flatMap((name) => {
    const m = metaByName.get(name);
    if (!m) return [];
    return [{
      name,
      label: m.label,
      entry: data?.items.find((it) => it.name === name),
      carrierColors: Object.fromEntries((m.carrierMix ?? []).map((c) => [c.label, c.color])),
    }];
  });

  const max = readLimit('limitCompareRuns');
  const add = (name: string) =>
    setSelected((prev) => (prev.includes(name) || (max !== null && prev.length >= max) ? prev : [...prev, name]));
  const remove = (name: string) => setSelected((prev) => prev.filter((n) => n !== name));
  const toggleTopic = (id: string) =>
    setEnabled((prev) => (prev.includes(id) ? prev.filter((t) => t !== id) : [...prev, id]));

  if (backendRuns.length < 2) {
    return (
      <div className="analytics-empty">
        <h3>No runs to compare yet</h3>
        <p>Run the model at least twice. Every run is stored automatically and can be picked here.</p>
      </div>
    );
  }

  return (
    <div className="cmp-root">
      <ScenarioPicker available={backendRuns} selected={selected} max={max} onAdd={add} onRemove={remove} />

      {scenarios.length < 2 ? (
        <div className="analytics-empty">
          <h3>Pick at least two scenarios</h3>
          <p>Use “Add scenario” above to choose runs to compare side by side{max === null ? '' : ` (up to ${max}, Settings → Limits)`}.</p>
        </div>
      ) : (
        <ComparisonMatrix
          scenarios={scenarios}
          status={status}
          activeRunName={activeRunName}
          currencySymbol={currencySymbol}
          enabled={enabled}
          onToggleTopic={toggleTopic}
          onReorder={setSelected}
          maxPoints={maxPoints}
          onMaxPoints={setMaxPoints}
        />
      )}
    </div>
  );
}
