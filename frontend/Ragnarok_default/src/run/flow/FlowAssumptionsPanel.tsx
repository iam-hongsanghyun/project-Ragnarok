/**
 * Assumptions editor panel for ``RAGNAROK_Assumptions`` inside the Flow view.
 *
 * Lets users add, edit, filter, and delete universal project assumptions
 * (`key`, `value`, `unit`, `category`, `source`, `notes`). Saving persists to
 * the session's `RAGNAROK_Assumptions` sheet (stored inside `project.db`) and
 * triggers a Flow plan refresh so cache hashes immediately reflect changes.
 */
import React, { useMemo, useState } from 'react';
import type { AssumptionRow } from './logic/types';

export interface FlowAssumptionsPanelProps {
  assumptions: AssumptionRow[];
  saving?: boolean;
  onSave: (rows: AssumptionRow[]) => Promise<void>;
  onClose: () => void;
}

function parseTypedValue(raw: string): number | string | boolean {
  const trimmed = raw.trim();
  if (trimmed === '') return '';
  if (trimmed.toLowerCase() === 'true') return true;
  if (trimmed.toLowerCase() === 'false') return false;
  const num = Number(trimmed);
  return Number.isFinite(num) && /^-?\d+(\.\d+)?([eE][+-]?\d+)?$/.test(trimmed) ? num : raw;
}

export function FlowAssumptionsPanel({
  assumptions,
  saving = false,
  onSave,
  onClose,
}: FlowAssumptionsPanelProps) {
  const [draft, setDraft] = useState<AssumptionRow[]>(() => assumptions.map((r) => ({ ...r })));
  const [filterText, setFilterText] = useState('');
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState('');

  // Re-sync draft when parent reloads saved rows and user has no unsaved edits.
  React.useEffect(() => {
    if (!dirty) {
      setDraft(assumptions.map((r) => ({ ...r })));
    }
  }, [assumptions, dirty]);

  const duplicateKeys = useMemo(() => {
    const seen = new Set<string>();
    const dupes = new Set<string>();
    for (const r of draft) {
      const k = r.key.trim();
      if (!k) continue;
      if (seen.has(k)) dupes.add(k);
      seen.add(k);
    }
    return dupes;
  }, [draft]);

  const visibleIndices = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    return draft
      .map((r, idx) => ({ r, idx }))
      .filter(({ r }) => (
        !q
        || r.key.toLowerCase().includes(q)
        || r.category.toLowerCase().includes(q)
        || r.source.toLowerCase().includes(q)
        || r.notes.toLowerCase().includes(q)
      ))
      .map(({ idx }) => idx);
  }, [draft, filterText]);

  const updateRow = (idx: number, patch: Partial<AssumptionRow>) => {
    setDraft((prev) => prev.map((r, i) => (i === idx ? { ...r, ...patch } : r)));
    setDirty(true);
    setError('');
  };

  const addRow = () => {
    setDraft((prev) => [
      ...prev,
      {
        key: '',
        value: '',
        unit: '',
        category: '',
        source: '',
        notes: '',
      },
    ]);
    setDirty(true);
    setError('');
  };

  const deleteRow = (idx: number) => {
    setDraft((prev) => prev.filter((_, i) => i !== idx));
    setDirty(true);
    setError('');
  };

  const handleSave = async () => {
    if (duplicateKeys.size > 0) {
      setError(`Duplicate assumption key(s): ${Array.from(duplicateKeys).join(', ')}`);
      return;
    }
    const emptyKey = draft.some((r) => r.key.trim() === '');
    if (emptyKey) {
      setError('Every assumption row must have a non-empty key before saving.');
      return;
    }
    setError('');
    try {
      await onSave(draft.map((r) => ({ ...r, key: r.key.trim() })));
      setDirty(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <section
      className="flow-eval-panel flow-assumptions-panel"
      aria-label="Project assumptions"
      data-flow-assumptions-panel
      style={{ marginBottom: 10 }}
    >
      <div className="flow-inspector-head" style={{ flexWrap: 'wrap', gap: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <strong>Assumptions (RAGNAROK_Assumptions)</strong>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <input
            type="text"
            className="flow-input flow-input--sm"
            style={{ width: 150 }}
            placeholder="Filter key / category…"
            aria-label="Filter assumptions"
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
          />
          <button type="button" className="tb-btn" data-assumption-add onClick={addRow}>
            + Add assumption
          </button>
          <button
            type="button"
            className="tb-btn flow-run-btn"
            data-assumption-save
            disabled={saving || !dirty}
            onClick={() => { void handleSave(); }}
          >
            {saving ? 'Saving…' : 'Save assumptions'}
          </button>
          <button type="button" className="tb-btn tb-btn--muted" onClick={onClose}>
            Close
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" style={{ color: '#b91c1c', fontSize: 12, marginTop: 6 }}>
          {error}
        </div>
      )}

      <div style={{ fontSize: 11, color: 'var(--muted, #64748b)', marginTop: 4 }}>
        Reference any key inside Flow nodes via <code>{'${assumption:<key>}'}</code>, <code>@assumption:&lt;key&gt;</code>, or the binding pickers in the Box editor.
      </div>

      {draft.length === 0 ? (
        <div style={{ fontSize: 12, color: 'var(--muted, #64748b)', padding: '10px 2px' }}>
          No assumptions defined yet. Click <strong>+ Add assumption</strong> to create a shared value table stored in <code>project.db</code>.
        </div>
      ) : (
        <div style={{ overflowX: 'auto', marginTop: 6 }}>
          <table className="flow-eval-table">
            <thead>
              <tr>
                <th>Key</th>
                <th>Value</th>
                <th>Unit</th>
                <th>Category</th>
                <th>Source</th>
                <th>Notes</th>
                <th aria-label="Actions" />
              </tr>
            </thead>
            <tbody>
              {visibleIndices.map((idx) => {
                const row = draft[idx];
                const isDupe = row.key.trim() !== '' && duplicateKeys.has(row.key.trim());
                return (
                  <tr key={idx} data-assumption-row={idx}>
                    <td>
                      <input
                        type="text"
                        className="flow-input flow-input--sm"
                        aria-label={`Assumption key ${idx + 1}`}
                        placeholder="e.g. wacc_solar"
                        style={isDupe ? { borderColor: '#dc2626' } : undefined}
                        value={row.key}
                        onChange={(e) => updateRow(idx, { key: e.target.value })}
                      />
                    </td>
                    <td>
                      <input
                        type="text"
                        className="flow-input flow-input--sm"
                        aria-label={`Assumption value ${idx + 1}`}
                        placeholder="e.g. 0.06"
                        value={row.value === undefined || row.value === null ? '' : String(row.value)}
                        onChange={(e) => updateRow(idx, { value: parseTypedValue(e.target.value) })}
                      />
                    </td>
                    <td>
                      <input
                        type="text"
                        className="flow-input flow-input--sm"
                        aria-label={`Assumption unit ${idx + 1}`}
                        placeholder="fraction"
                        value={row.unit}
                        onChange={(e) => updateRow(idx, { unit: e.target.value })}
                      />
                    </td>
                    <td>
                      <input
                        type="text"
                        className="flow-input flow-input--sm"
                        aria-label={`Assumption category ${idx + 1}`}
                        placeholder="finance"
                        value={row.category}
                        onChange={(e) => updateRow(idx, { category: e.target.value })}
                      />
                    </td>
                    <td>
                      <input
                        type="text"
                        className="flow-input flow-input--sm"
                        aria-label={`Assumption source ${idx + 1}`}
                        placeholder="Source"
                        value={row.source}
                        onChange={(e) => updateRow(idx, { source: e.target.value })}
                      />
                    </td>
                    <td>
                      <input
                        type="text"
                        className="flow-input flow-input--sm"
                        aria-label={`Assumption notes ${idx + 1}`}
                        placeholder="Notes"
                        value={row.notes}
                        onChange={(e) => updateRow(idx, { notes: e.target.value })}
                      />
                    </td>
                    <td>
                      <button
                        type="button"
                        className="flow-icon-btn is-danger"
                        title="Delete assumption"
                        aria-label={`Delete assumption ${row.key || idx + 1}`}
                        onClick={() => deleteRow(idx)}
                      >
                        ✕
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
