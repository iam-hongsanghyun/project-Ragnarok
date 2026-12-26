/**
 * Sheet tree — component → attribute navigator.
 *
 * Only sheets with at least one row are shown; empty sheets are hidden.
 * Temporal (time-series) sheets are stripped from the in-memory model (they
 * live in the backend session and are paged into the grid on demand), so their
 * presence + row count come from `seriesSheetCounts` — the session's series
 * sheets. Selecting a temporal leaf flips the central table to it, which then
 * lazy-loads its rows from the session.
 *
 * A component's temporal sheets are listed once the component itself exists,
 * INCLUDING the ones with no rows yet. Hiding those was a chicken-and-egg trap:
 * the CSV importer for a profile lives on that sheet's own pane, so you needed
 * rows to reach the UI that adds rows — and with no temporal sheet in the session
 * there was no way in from the Model tab at all. The backend already creates a
 * series sheet on first write (`patch_sheet`), so reachability was the whole bug.
 * Matches upstream Ragnarok `e6a7241`.
 */
import { usePersistedSet } from 'app/hooks/usePersistedSet';
import React, { useMemo, useState } from 'react';
import { GridRow, SheetName, TableSel, WorkbookModel } from 'app/types';
import { ModelIssue } from 'app/validation/issue';
import { TABLE_GROUPS } from 'app/constants';
import { temporalLeaves } from './sheetTreeLeaves';

/** Module sheets users read and edit as ordinary tables (rows only; they are not PyPSA components). */
export const RAGNAROK_TREE_SHEETS: ReadonlyArray<{ sheet: string; label: string; hint: string }> = [
  { sheet: 'RAGNAROK_Composites', label: 'Composites', hint: 'One row per composite asset: edit a cell and its sub-components are re-derived' },
  { sheet: 'RAGNAROK_CompositeTemplates', label: 'Composite templates', hint: 'Saved composite settings to place on other buses' },
  { sheet: 'RAGNAROK_TimeUnits', label: 'Time units', hint: 'Ramp limits and unit-commitment times, stated in hours' },
  { sheet: 'RAGNAROK_StartCosts', label: 'Start costs', hint: 'Warm and cold start-cost tiers' },
];

interface Props {
  model: WorkbookModel;
  issues: ModelIssue[];
  sel: TableSel;
  onSelChange: (sel: TableSel) => void;
  /** Temporal sheet name → row count in the backend session. Series sheets are
   *  not held in the in-memory model, so this is what makes them visible and
   *  selectable in the tree (the table loads the rows on demand when selected). */
  seriesSheetCounts?: Record<string, number>;
}

export function SheetTree({ model, issues, sel, onSelChange, seriesSheetCounts }: Props) {
  // Row count for a temporal sheet: the session's count (source of truth, since
  // series aren't kept in the in-memory model), else any in-memory rows.
  const tsCount = (sheet: string): number =>
    seriesSheetCounts?.[sheet] ?? ((model as unknown as Record<string, GridRow[]>)[sheet]?.length ?? 0);
  const [navSearch, setNavSearch] = useState('');
  const [collapsed, setCollapsed] = usePersistedSet('ui:model-tree:collapsed');

  const issueCounts = useMemo(() => {
    const counts: Record<string, { errors: number; warnings: number }> = {};
    issues.forEach((issue) => {
      if (!counts[issue.sheet]) counts[issue.sheet] = { errors: 0, warnings: 0 };
      if (issue.severity === 'error') counts[issue.sheet].errors++;
      else if (issue.severity === 'warning') counts[issue.sheet].warnings++;
    });
    return counts;
  }, [issues]);

  const toggleGroup = (sheet: string) =>
    setCollapsed((s) => {
      const n = new Set(s);
      n.has(sheet) ? n.delete(sheet) : n.add(sheet);
      return n;
    });

  const matchesSearch = (haystack: string) =>
    !navSearch || haystack.toLowerCase().includes(navSearch.toLowerCase());

  // Only groups whose static sheet OR any temporal sheet has data.
  const visibleGroups = TABLE_GROUPS.filter((g) => {
    const staticRows = (model[g.sheet] ?? []) as GridRow[];
    const hasStatic = staticRows.length > 0;
    const hasAnyTs = g.temporalSheets.some((ts) => tsCount(ts.sheet) > 0);
    if (!hasStatic && !hasAnyTs) return false;
    if (!navSearch) return true;
    return (
      matchesSearch(g.label) ||
      matchesSearch(g.sheet) ||
      g.temporalSheets.some((ts) => matchesSearch(ts.attribute))
    );
  });

  const ragnarokSheets = RAGNAROK_TREE_SHEETS.filter((r) => ((model as unknown as Record<string, GridRow[]>)[r.sheet]?.length ?? 0) > 0
    && (!navSearch || matchesSearch(r.label) || matchesSearch(r.sheet)));

  return (
    <nav className="sheet-tree" aria-label="Component sheets">
      <div className="sheet-tree-header">
        <span className="sheet-tree-title">Model</span>
      </div>
      <div className="sheet-tree-toolbar">
        <input
          className="sheet-tree-search"
          type="text"
          placeholder="Filter…"
          value={navSearch}
          onChange={(e) => setNavSearch(e.target.value)}
          aria-label="Filter components"
        />
        <button
          className="tb-btn tb-btn--muted"
          onClick={() => setCollapsed(new Set(TABLE_GROUPS.map((g) => g.sheet)))}
          title="Collapse all"
        >
          –
        </button>
        <button
          className="tb-btn tb-btn--muted"
          onClick={() => setCollapsed(new Set())}
          title="Expand all"
        >
          +
        </button>
      </div>

      <div className="sheet-tree-body">
        {visibleGroups.length === 0 && ragnarokSheets.length === 0 && (
          <p className="sheet-tree-empty">No components with data yet.</p>
        )}
        {visibleGroups.map((g) => {
          const staticRows = (model[g.sheet] ?? []) as GridRow[];
          const hasStatic = staticRows.length > 0;
          const open = !collapsed.has(g.sheet);
          const staticActive = sel.kind === 'static' && sel.sheet === g.sheet;

          // Temporal sheets that hold data, PLUS — once the component itself
          // exists — the ones that are still empty, so an absent profile can be
          // opened and imported into. See `temporalLeaves`.
          const { populated: populatedTs, shown: tsEntries } =
            temporalLeaves(g.temporalSheets, tsCount, hasStatic);

          return (
            <div key={g.sheet} className="sheet-tree-group">
              <button
                className="sheet-tree-group-header"
                onClick={() => toggleGroup(g.sheet)}
                aria-expanded={open}
              >
                <span className={`sheet-tree-chevron${open ? ' is-open' : ''}`}>›</span>
                <span className="sheet-tree-group-label">{g.label}</span>
                {/* A count of sheets that actually hold data — the empty
                    placeholders are affordances, not content. */}
                <span className="sheet-tree-count">{staticRows.length + populatedTs.length}</span>
              </button>
              {open && (
                <div className="sheet-tree-items">
                  {hasStatic && (
                    <button
                      className={`sheet-tree-item${staticActive ? ' is-active' : ''}`}
                      onClick={() => onSelChange({ kind: 'static', sheet: g.sheet as SheetName })}
                    >
                      <span className="sheet-tree-item-icon">≡</span>
                      <span className="sheet-tree-item-label">static</span>
                      <span className="sheet-tree-count">{staticRows.length}</span>
                      {issueCounts[g.sheet]?.errors > 0 && (
                        <span className="sheet-tree-badge is-error">{issueCounts[g.sheet].errors}</span>
                      )}
                      {!issueCounts[g.sheet]?.errors && issueCounts[g.sheet]?.warnings > 0 && (
                        <span className="sheet-tree-badge is-warning">{issueCounts[g.sheet].warnings}</span>
                      )}
                    </button>
                  )}
                  {tsEntries.map((ts) => {
                    const tsActive = sel.kind === 'ts' && sel.sheet === ts.sheet;
                    const count = tsCount(ts.sheet);
                    return (
                      <button
                        key={ts.sheet}
                        className={`sheet-tree-item is-ts${tsActive ? ' is-active' : ''}${count === 0 ? ' is-empty' : ''}`}
                        onClick={() => onSelChange({ kind: 'ts', sheet: ts.sheet })}
                        title={count === 0
                          ? `No ${ts.attribute} profile yet — open it to import a CSV`
                          : `${ts.attribute}: ${count} rows`}
                      >
                        <span className="sheet-tree-item-icon">t</span>
                        <span className="sheet-tree-item-label">{ts.attribute}</span>
                        <span className="sheet-tree-count">{count}</span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
        {ragnarokSheets.length > 0 && (
          <div className="sheet-tree-group" data-testid="ragnarok-sheets">
            <div className="sheet-tree-group-header" aria-label="Ragnarok sheets">
              <span className="sheet-tree-group-label">Ragnarok sheets</span>
              <span className="sheet-tree-count">{ragnarokSheets.length}</span>
            </div>
            <div className="sheet-tree-items">
              {ragnarokSheets.map((r) => (
                <button key={r.sheet} className={`sheet-tree-item${sel.kind === 'static' && sel.sheet === r.sheet ? ' is-active' : ''}`}
                  title={r.hint} onClick={() => onSelChange({ kind: 'static', sheet: r.sheet as SheetName })}>
                  <span className="sheet-tree-item-icon">≡</span>
                  <span className="sheet-tree-item-label">{r.label}</span>
                  <span className="sheet-tree-count">{((model as unknown as Record<string, GridRow[]>)[r.sheet] ?? []).length}</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </nav>
  );
}
