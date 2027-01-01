import { useCallback, useState } from 'react';
import { getSessionMeta, getSheetPage, isSeriesSheet, patchSheet, seriesSheetCounts } from 'app/session/api/session';
import type { WorkingModel } from 'app/session/useWorkingModel';
import { mergeWorkbookFragmentRemote, type WorkbookFragment } from 'app/workbook/mergeFragment';
import { stripSeriesSheets } from 'app/workbook/sheets';
import { GridRow, WorkbookModel } from 'app/types';
import { useToast } from 'app/components/Toast';
import { applyPlantChange, PlantChange } from './logic/plants';

/** Adds, edits and removes composites and conversions, and holds which one is open. */
export function useComposites({ workingModel, setStatus }: { workingModel: WorkingModel; setStatus: (status: string) => void }) {
  const { showToast } = useToast();
  const { setModel, modelRef, clearHistory, pushHistory, requestStaticResync, refreshSeriesCounts } = workingModel;

  /** A composite the Build map asked to open in the Composites tab. */
  const [compositeFocus, setCompositeFocus] = useState<string | null>(null);
  /** A bus on which the next composite is added (the equipment of a site). */
  const [compositeBus, setCompositeBus] = useState<string | null>(null);
  /** A composite whose edit form is open in a popup over the current tab. */
  const [compositePopup, setCompositePopup] = useState<string | null>(null);

  // Build → add a sector-coupling conversion technology (CCGT / electrolyser /
  // heat pump / …): merge the pure-built fragment (Link + carrier bus + carriers
  // + fuel supply) into the working model via the same path the importers use.
  const handleApplyConversion = useCallback(
    async (fragment: WorkbookFragment, label: string) => {
      let merged: WorkbookModel;
      try {
        merged = await mergeWorkbookFragmentRemote(modelRef.current, fragment);
      } catch (error) {
        const msg = error instanceof Error ? error.message : 'unknown error';
        setStatus(`Could not add ${label}: ${msg}`);
        showToast(`Could not add ${label}: ${msg}`, 'error');
        return;
      }
      pushHistory();
      setModel(merged);
      requestStaticResync();
      const counts = Object.entries(fragment.sheets)
        .map(([sheet, rows]) => `${rows.length} ${sheet}`)
        .join(', ');
      const msg = `Added ${label}${counts ? ` (${counts})` : ''}`;
      setStatus(msg);
      showToast(msg, 'success');
    },
    [pushHistory, setModel, requestStaticResync, setStatus, showToast, modelRef],
  );

  // Build → plants: add, edit (re-derive) or delete ONE plant. The backend returns a change set
  // (rows to remove, shared rows to release, a fragment to merge); apply it as a single undoable edit.
  const handleApplyPlantChange = useCallback(
    async (change: PlantChange, label: string) => {
      const frag = change.fragment;
      // A hydro cascade's inflow series: the browser mirror holds no time series, so the session's rows are read, changed and written back
      // (as an import does), and the step is not undoable - undoing only the static half would leave the series behind.
      const seriesSheets = Array.from(new Set([...Object.keys(change.remove ?? {}), ...Object.keys(frag?.sheets ?? {})])).filter(isSeriesSheet);
      const existingSeries: Record<string, GridRow[]> = {};
      if (seriesSheets.length > 0) {
        try {
          const held = seriesSheetCounts(await getSessionMeta());
          for (const sheet of seriesSheets) {
            if (held[sheet]) existingSeries[sheet] = (await getSheetPage(sheet, { offset: 0, limit: 1_000_000 })).rows;
          }
        } catch (error) {
          const msg = error instanceof Error ? error.message : 'unknown error';
          setStatus(`${label} failed: the time series could not be read (${msg})`);
          showToast(`${label} failed: the time series could not be read (${msg}), so nothing was changed.`, 'error');
          throw error;
        }
      }
      let next: WorkbookModel = applyPlantChange({ ...modelRef.current, ...existingSeries }, change);
      if (frag && Object.keys(frag.sheets).length > 0) {
        try {
          next = await mergeWorkbookFragmentRemote(next, frag as unknown as WorkbookFragment);
        } catch (error) {
          const msg = error instanceof Error ? error.message : 'unknown error';
          setStatus(`${label} failed: ${msg}`);
          showToast(`${label} failed: ${msg}`, 'error');
          throw error;
        }
      }
      if (seriesSheets.length > 0) {
        try {
          for (const sheet of seriesSheets) {
            const previous = existingSeries[sheet]?.length ?? 0;
            await patchSheet(sheet, [
              ...(previous ? [{ op: 'deleteRows' as const, rows: Array.from({ length: previous }, (_, i) => i) }] : []),
              ...((next[sheet] as GridRow[] | undefined) ?? []).map((r) => ({ op: 'addRow' as const, values: r as Record<string, unknown> })),
            ]);
          }
        } catch (error) {
          const msg = error instanceof Error ? error.message : 'unknown error';
          showToast(`${label} failed: the inflow series could not be saved (${msg}).`, 'error');
          throw error;
        }
        clearHistory();
        setModel(stripSeriesSheets(next));
        void refreshSeriesCounts();
      } else {
        pushHistory();
        setModel(next);
      }
      requestStaticResync();
      setStatus(label);
      showToast(label, 'success');
    },
    [modelRef, requestStaticResync, setStatus, showToast, clearHistory, setModel, refreshSeriesCounts, pushHistory],
  );

  return {
    compositeFocus, setCompositeFocus, compositeBus, setCompositeBus, compositePopup, setCompositePopup, handleApplyConversion, handleApplyPlantChange,
  };
}

export type Composites = ReturnType<typeof useComposites>;
