import { useCallback } from 'react';
import { getSessionMeta, getSheetPage, isSeriesSheet, patchSheet } from 'features/core/session/api/session';
import type { WorkingModel } from 'features/core/session/useWorkingModel';
import { mergeWorkbookFragmentRemote } from 'features/model/workbook/logic/mergeFragment';
import { stripSeriesSheets } from 'features/model/workbook/logic/sheets';
import { GridRow, WorkbookModel, WorkspaceTab } from 'lib/types';
import { useToast } from 'shared/components/Toast';
import type { WorkbookFragment } from './api/databases';
import { buildStarterPack } from './api/starterPacks';

/** Merges imported data into the working model and the session. */
export function useImportedFragments({
  workingModel, setStatus, setTab,
}: {
  workingModel: WorkingModel;
  setStatus: (status: string) => void;
  setTab: (tab: WorkspaceTab) => void;
}) {
  const { showToast } = useToast();
  const { setModel, modelRef, clearHistory, requestStaticResync, refreshSeriesCounts } = workingModel;

  // ── Data view importer subsystem ───────────────────────────────────────
  // Called by DataView when the user clicks "Add to workbook" after picking
  // a database, country, and filters. Merges the fragment into the current
  // model (carriers union, name dedupe, provenance row appended).
  const handleApplyImportedFragment = useCallback(
    async (fragment: WorkbookFragment, databaseName: string, countryName: string) => {
      const seriesSheets = Object.keys(fragment.sheets).filter((sheet) => isSeriesSheet(sheet));
      // The browser mirror holds NO time-series, so merging the fragment into it
      // alone yields sheets that contain only the fragment's columns - and replacing
      // the session's sheet with that wiped every other asset's profile. Load the
      // session's current rows for each affected series sheet first and merge the
      // fragment INTO them (columns union, axis union), then write back.
      const existingSeries: Record<string, GridRow[]> = {};
      if (seriesSheets.length > 0) {
        try {
          const meta = await getSessionMeta();
          const held = new Set((meta.sheets ?? []).filter((sheet) => sheet.rowCount > 0).map((sheet) => sheet.name));
          for (const sheet of seriesSheets) {
            if (!held.has(sheet)) continue;
            existingSeries[sheet] = (await getSheetPage(sheet, { offset: 0, limit: 1_000_000 })).rows;
          }
        } catch (error) {
          const msg = error instanceof Error ? error.message : 'unknown error';
          setStatus(`Import cancelled - could not read the existing profiles: ${msg}`);
          showToast(`Import cancelled: the existing time-series could not be read (${msg}), so nothing was changed.`, 'error');
          return;
        }
      }
      // An import REPLACES parts of the model on both sides, so it is not an
      // undoable edit (undoing only the static half would desync the series).
      let merged: WorkbookModel;
      try {
        merged = await mergeWorkbookFragmentRemote({ ...modelRef.current, ...existingSeries }, fragment);
      } catch (error) {
        const msg = error instanceof Error ? error.message : 'unknown error';
        setStatus(`Import cancelled - the merge failed: ${msg}`);
        showToast(`Import cancelled: ${msg}`, 'error');
        return;
      }
      clearHistory();
      setModel(stripSeriesSheets(merged));
      requestStaticResync();
      for (const sheet of seriesSheets) {
        const rows = (merged[sheet] as GridRow[] | undefined) ?? [];
        const previous = existingSeries[sheet]?.length ?? 0;
        void patchSheet(sheet, [
          ...(previous ? [{ op: 'deleteRows' as const, rows: Array.from({ length: previous }, (_, i) => i) }] : []),
          ...rows.map((r) => ({ op: 'addRow' as const, values: r as Record<string, unknown> })),
        ]).then(() => refreshSeriesCounts()).catch((error: unknown) => {
          const msg = error instanceof Error ? error.message : 'unknown error';
          showToast(`${sheet} could not be saved to the backend session (${msg}) - a run will not see it.`, 'error');
        });
      }
      const counts = Object.entries(fragment.sheets)
        .map(([sheet, rows]) => `${rows.length} ${sheet}`)
        .join(', ');
      const note = counts ? ` (${counts})` : '';
      const msg = `Imported ${databaseName} for ${countryName}${note}`;
      setStatus(msg);
      showToast(msg, 'success');
    },
    [clearHistory, setModel, requestStaticResync, setStatus, showToast, modelRef, refreshSeriesCounts],
  );

  // Welcome → "Country starter pack" (W2): assemble a runnable workbook from a
  // recipe (importers run server-side) and merge the fragment into the editor.
  const handleLoadStarterPack = useCallback(async (iso3: string, year: string | number) => {
    try {
      const build = await buildStarterPack(iso3, year);
      handleApplyImportedFragment(build.fragment, build.label || `${iso3} starter pack`, build.countryIso || iso3);
      setTab('Model');
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Starter-pack build failed.', 'error');
    }
  }, [handleApplyImportedFragment, setTab, showToast]);

  return {
    handleApplyImportedFragment, handleLoadStarterPack,
  };
}

export type ImportedFragments = ReturnType<typeof useImportedFragments>;
