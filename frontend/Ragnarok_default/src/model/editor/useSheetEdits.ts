import { getSheetPage, patchSheet, type SheetEditOp } from 'app/session/api/session';
import type { WorkingModel } from 'app/session/useWorkingModel';
import type { AppSettings } from 'app/project_settings/logic/types';
import { previewDetach } from 'app/composites/api';
import type { Composites } from 'app/composites/useComposites';
import { getDefaultRowForSheet, getNewRowDefaults } from 'app/constants';
import { GridRow, Primitive, SheetName, TsSheetName } from 'app/types';
import { canonicalizeTemporalRows } from 'app/workbook/workbook';
import { useDialog } from 'app/components/Dialog';
import { useToast } from 'app/components/Toast';
import { applyOps } from './sheetOps';

/** Edits of rows, columns and series sheets from the grids, each sent to the session. */
export function useSheetEdits({
  workingModel, composites, settings, setStatus,
}: {
  workingModel: WorkingModel;
  composites: Composites;
  settings: AppSettings;
  setStatus: (status: string) => void;
}) {
  const { showToast } = useToast();
  const { confirm: confirmDialog } = useDialog();
  const { setModel, modelRef, pushHistory, requestStaticResync, pushStaticOps, setSessionSeriesCounts, refreshSeriesCounts } = workingModel;
  const { setCompositePopup, handleApplyPlantChange } = composites;

  // A row a composite owns (its `plant` column) is re-derived whenever the composite is edited, so a direct edit would be lost:
  // ask first. Edit composite opens the Composites tab at that instance; Detach turns its rows into plain components.
  const guardOwnedRow = (sheet: SheetName, rowIndex: number, key: string): boolean => {
    if (sheet.startsWith('RAGNAROK') || key === 'plant') return false;
    const row = modelRef.current[sheet]?.[rowIndex];
    const owner = row ? String(row.plant ?? '').trim() : '';
    if (!owner) return false;
    void (async () => {
      const what = `Row "${String(row?.name ?? '')}" belongs to composite ${owner}, which is one asset: its rows are re-derived whenever the composite is edited, so a direct edit would be overwritten.`;
      if (await confirmDialog(`${what} Open the composite to edit it instead?`, { confirmText: 'Edit composite' })) {
        setCompositePopup(owner);
        return;
      }
      if (await confirmDialog(`${what} Detach ${owner} instead? Its rows stay with every value as plain components, editable here, and are no longer one asset.`, { confirmText: 'Detach' })) {
        try {
          const prev = await previewDetach(owner, modelRef.current);
          await handleApplyPlantChange(prev.change, `Detached composite ${owner}`);
        } catch (error) {
          showToast(`Could not detach ${owner}: ${error instanceof Error ? error.message : 'unknown error'}`, 'error');
        }
      }
    })();
    return true;
  };

  const updateRowValue = (sheet: SheetName, rowIndex: number, key: string, value: Primitive) => {
    if (guardOwnedRow(sheet, rowIndex, key)) return;
    pushHistory();
    setModel((current) => {
      const nextRows = (current[sheet] ?? []).map((row, index) => (index === rowIndex ? { ...row, [key]: value } : row));
      return { ...current, [sheet]: nextRows };
    });
    pushStaticOps(sheet, [{ op: 'set', row: rowIndex, column: key, value }]);
  };

  // Atomic paste: grow the sheet by `extraRows` (seeded from the schema default)
  // then apply every edit, in a single state update so a multi-row Excel paste
  // lands as one undoable operation.
  const bulkPaste = (
    sheet: SheetName,
    edits: { rowIndex: number; col: string; val: Primitive }[],
    extraRows: number,
  ) => {
    if (edits.length === 0 && extraRows === 0) return;
    pushHistory();
    setModel((current) => {
      const base = current[sheet] ?? [];
      const grown = extraRows > 0
        ? [...base, ...Array.from({ length: extraRows }, () => ({ ...getDefaultRowForSheet(sheet) }))]
        : [...base];
      for (const { rowIndex, col, val } of edits) {
        if (rowIndex < 0 || rowIndex >= grown.length) continue;
        grown[rowIndex] = { ...grown[rowIndex], [col]: val };
      }
      return { ...current, [sheet]: grown };
    });
    pushStaticOps(sheet, [
      ...Array.from({ length: extraRows }, () => ({
        op: 'addRow' as const,
        values: { ...getDefaultRowForSheet(sheet) } as Record<string, unknown>,
      })),
      ...edits.map((e) => ({ op: 'set' as const, row: e.rowIndex, column: e.col, value: e.val })),
    ]);
    setStatus(`Pasted ${edits.length} cell${edits.length === 1 ? '' : 's'} into ${sheet}${extraRows > 0 ? ` (+${extraRows} rows)` : ''}.`);
  };

  /** Several edits of one sheet as one undoable step, for a screen that edits a sheet without its grid. Settles when the session has them. */
  const editRows = (sheet: SheetName, ops: SheetEditOp[]): Promise<void> => {
    if (ops.length === 0) return Promise.resolve();
    pushHistory();
    setModel((current) => ({ ...current, [sheet]: applyOps(current[sheet] ?? [], ops) }));
    return pushStaticOps(sheet, ops);
  };

  const addRow = (sheet: SheetName) => {
    pushHistory();
    const defaults = getNewRowDefaults(sheet);
    setModel((current) => {
      const nextRows = [...(current[sheet] ?? []), { ...defaults }];
      return { ...current, [sheet]: nextRows };
    });
    pushStaticOps(sheet, [
      { op: 'addRow', values: { ...defaults } as Record<string, unknown> },
    ]);
    setStatus(`Added a new row to ${sheet}.`);
  };

  const deleteRow = (sheet: SheetName, rowIndex: number) => {
    pushHistory();
    setModel((current) => {
      const nextRows = current[sheet].filter((_, i) => i !== rowIndex);
      return { ...current, [sheet]: nextRows };
    });
    pushStaticOps(sheet, [{ op: 'deleteRows', rows: [rowIndex] }]);
    setStatus(`Removed row ${rowIndex + 1} from ${sheet}.`);
  };

  const reorderRow = (sheet: SheetName, fromIndex: number, toIndex: number) => {
    if (fromIndex === toIndex) return;
    pushHistory();
    setModel((current) => {
      const rows = current[sheet] ?? [];
      if (fromIndex < 0 || fromIndex >= rows.length || toIndex < 0 || toIndex >= rows.length) return current;
      const nextRows = [...rows];
      const [row] = nextRows.splice(fromIndex, 1);
      nextRows.splice(toIndex, 0, row);
      return { ...current, [sheet]: nextRows };
    });
    requestStaticResync(); // row order matters; no row-op equivalent
  };

  const addColumn = (sheet: SheetName, col: string, defaultValue: string | number | boolean) => {
    pushHistory();
    setModel((current) => {
      const nextRows = current[sheet].map((row) =>
        col in row ? row : { ...row, [col]: defaultValue },
      );
      return { ...current, [sheet]: nextRows };
    });
    requestStaticResync();
    setStatus(`Added column "${col}" to ${sheet}.`);
  };

  const deleteColumn = (sheet: SheetName, col: string) => {
    pushHistory();
    setModel((current) => {
      const nextRows = current[sheet].map((row) => {
        const { [col]: _removed, ...rest } = row as Record<string, Primitive>;
        return rest as GridRow;
      });
      return { ...current, [sheet]: nextRows };
    });
    requestStaticResync();
    setStatus(`Removed column "${col}" from ${sheet}.`);
  };

  const renameColumn = (sheet: SheetName, oldCol: string, newCol: string) => {
    if (!newCol || newCol === oldCol) return;
    pushHistory();
    setModel((current) => {
      const nextRows = current[sheet].map((row) => {
        const r = row as Record<string, Primitive>;
        if (!(oldCol in r)) return row;
        const { [oldCol]: val, ...rest } = r;
        return { ...rest, [newCol]: val } as GridRow;
      });
      return { ...current, [sheet]: nextRows };
    });
    requestStaticResync();
    setStatus(`Renamed column "${oldCol}" to "${newCol}" in ${sheet}.`);
  };

  const clearSheet = (sheet: SheetName) => {
    pushHistory();
    setModel((current) => ({ ...current, [sheet]: [] }));
    requestStaticResync(); // empties the sheet server-side too (merge writes [])
    setStatus(`Cleared all rows from ${sheet}.`);
  };

  const handleImportTsSheet = (sheet: TsSheetName, rows: GridRow[]) => {
    // Canonicalise to ISO-`T` snapshots + `snapshot`-first column order at the
    // CSV/manual import boundary so the in-memory model stays PyPSA-canonical.
    let canonical: GridRow[];
    try {
      canonical = canonicalizeTemporalRows(rows, settings.dateFormat, String(sheet));
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setStatus(message);
      showToast(message, 'error');
      return;
    }
    setModel((current) => ({ ...current, [sheet]: canonical }));
    // Keep the tree's series-count map in step (imported sheet now has rows;
    // an empty import clears it).
    setSessionSeriesCounts((c) => {
      const next = { ...c };
      if (canonical.length > 0) next[String(sheet)] = canonical.length;
      else delete next[String(sheet)];
      return next;
    });
    // Time-series live in the backend session (static merges skip them) —
    // replace the sheet there too, like the Model tab's CSV import does. The
    // current row count comes from the BACKEND (the mirror strips series).
    // A sheet the session has never held is CREATED by this patch (the store
    // creates a series sheet on first write), which is how an empty profile gets
    // its first rows. The write must not be silent either way: the session is
    // what a run and every export read, so an unpersisted profile would simply
    // not be in the solve — the exact kind of quiet loss this app has been bitten
    // by. Report the failure and reconcile the tree's counts with the server.
    void (async () => {
      try {
        const previous = await getSheetPage(String(sheet), { offset: 0, limit: 0 })
          .then((page) => page.total)
          .catch(() => 0);
        await patchSheet(String(sheet), [
          ...(previous ? [{ op: 'deleteRows' as const, rows: Array.from({ length: previous }, (_, i) => i) }] : []),
          ...canonical.map((r) => ({ op: 'addRow' as const, values: r as Record<string, unknown> })),
        ]);
        await refreshSeriesCounts();
      } catch (error) {
        const msg = error instanceof Error ? error.message : 'unknown error';
        setStatus(`${sheet} was NOT saved to the session: ${msg}`);
        showToast(
          `${sheet} could not be saved to the backend session (${msg}) — a run or export will not see it. `
          + 'Load or create a model first, then re-import.',
          'error',
        );
      }
    })();
    if (canonical.length > 0) {
      showToast(`Imported ${canonical.length} rows into ${sheet}`, 'success');
      setStatus(`Imported ${canonical.length} rows into ${sheet}.`);
    } else {
      showToast(`Cleared ${sheet}`, 'success');
      setStatus(`Cleared ${sheet}.`);
    }
  };

  return {
    updateRowValue, bulkPaste, editRows, addRow, deleteRow, reorderRow, addColumn, deleteColumn, renameColumn, clearSheet, handleImportTsSheet,
  };
}
