/** A table of the buyer as a draft. Save sends the whole table; the server refuses a wrong value and names a missing one. */
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { PathwayConfig, WorkbookModel } from 'app/types';
import { usePlace, usePlaceDraft } from 'app/place/place';
import { getTables, saveRows, type ProcurementTables } from './api';
import { cellsOf, draftOf, NAME_OF, rowNames, SHEETS, type Draft, type TableId } from './logic/tables';

export interface TableProps {
  model: WorkbookModel;
  /** The investment periods of the project; the columns of years are shown with several. */
  pathwayConfig?: PathwayConfig;
  /** Push the working model to the session / pull it back: the rows are read from and written to the session workbook. */
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
}

export const messageOf = (e: unknown): string => (e instanceof Error ? e.message : 'The server did not answer.');

/** One job at a time, with what it said. */
export function useJob() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const run = useCallback(async (job: () => Promise<string | void>) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try { setMessage((await job()) || null); } catch (e) { setError(messageOf(e)); } finally { setBusy(false); }
  }, []);
  return { busy, error, message, run };
}

/** What the server reads in the stored tables; read again when one of them changes. */
export function useStored(model: WorkbookModel): { stored: ProcurementTables | null; refresh: () => void } {
  const [stored, setStored] = useState<ProcurementTables | null>(null);
  const [asked, setAsked] = useState(0);
  const { sessionId } = usePlace();
  const key = JSON.stringify(Object.values(SHEETS).map((s) => model[s] ?? []));
  useEffect(() => {
    let live = true;
    getTables(false, sessionId).then((t) => { if (live) setStored(t); }).catch(() => { if (live) setStored(null); });
    return () => { live = false; };
  }, [key, asked, sessionId]);
  return { stored, refresh: useCallback(() => setAsked((n) => n + 1), []) };
}

export function useTable(table: TableId, { model, onSessionSync, onSessionReload }: TableProps) {
  const sheet = model[SHEETS[table]];
  const { sessionId, inCase } = usePlace();
  const held = useMemo(() => draftOf(sheet), [sheet]);
  const heldKey = JSON.stringify(cellsOf(held));
  // `from` is the table the draft was made of: when the sheet changes elsewhere (an import, a tool), the draft starts again from it.
  const [edited, setEdited] = useState<{ from: string; draft: Draft[] } | null>(null);
  const draft = edited?.from === heldKey ? edited.draft : held;
  const changed = JSON.stringify(cellsOf(draft)) !== heldKey;
  const change = (rows: Draft[]) => setEdited({ from: heldKey, draft: rows });
  const job = useJob();
  const { stored, refresh } = useStored(model);
  const write = () => saveRows(table, cellsOf(draft), sessionId);
  usePlaceDraft(changed, write);
  const save = () => job.run(async () => {
    await onSessionSync?.();
    await write();
    await onSessionReload?.();
    refresh();
    return inCase ? `Kept in the case ${inCase.name}.` : 'Saved in the project.';
  });
  // In a case: the same rows as the project has them, by their names.
  const baseRows = useMemo(() => (inCase ? draftOf(inCase.base(SHEETS[table])) : null), [inCase, table]);
  const base = useMemo(() => {
    if (!baseRows) return null;
    const there = rowNames(table, baseRows);
    const here = rowNames(table, draft);
    return {
      rows: baseRows,
      /** The row of the project with the name of this one; null = only the case has it. */
      of: draft.map((_, i) => baseRows[there.indexOf(here[i])] ?? null),
      removed: baseRows.filter((_, i) => !here.includes(there[i])),
    };
  }, [baseRows, draft, table]);
  const names = Array.from(new Set(draft.map((r) => r[NAME_OF[table]] ?? '')));
  /** A row in words: of a tariff also its line. */
  const nameOf = (row: Draft) => [row[NAME_OF[table]], table === 'tariffs' ? row.line || row.part || 'energy' : ''].filter(Boolean).join(', ');
  const added = base ? names.filter((n) => !base.rows.some((r) => (r[NAME_OF[table]] ?? '') === n)) : [];
  return { draft, base, added, nameOf, names, changed, change, undo: () => setEdited(null), save, write, stored, refresh, job };
}
export type Table = ReturnType<typeof useTable>;

/** Two tables of one page with one Save: the model is pushed once before both and read once after them. */
export function together(a: Table, b: Table, { onSessionSync, onSessionReload }: TableProps): Table {
  return {
    ...a,
    changed: a.changed || b.changed,
    undo: () => { a.undo(); b.undo(); },
    save: () => a.job.run(async () => {
      await onSessionSync?.();
      try { for (const t of [a, b]) if (t.changed) await t.write(); } finally { await onSessionReload?.(); a.refresh(); b.refresh(); }
      return 'Saved in the project.';
    }),
  };
}
