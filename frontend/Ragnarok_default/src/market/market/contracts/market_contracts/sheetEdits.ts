/** What every card with sheets of the server's making needs: the rows it is read with, what the server says of them, and edits that are planned there, one after the other. */
import React from 'react';
import { rowsOf, text, type OnEdit, type Row, type Sheets as Model } from 'market/market/rules/market_rules/ruleEdits';
import type { Kind, Plan, Sheet, Sheets } from './api';
import type { Choose } from './SheetPart';

/** The rows of `whole` sheets, and of the sheets in `part` only the named columns. Both stay the same objects between renders. */
export function useSheets(model: Model, whole: readonly string[], part: Record<string, readonly string[]>): Sheets {
  const names = [...whole, ...Object.keys(part)];
  const rows = names.map((sheet) => rowsOf(model, sheet));
  return React.useMemo(() => Object.fromEntries(names.map((sheet, i) => [
    sheet, sheet in part ? rows[i].map((r): Row => Object.fromEntries(part[sheet].filter((c) => c in r).map((c) => [c, r[c]]))) : rows[i],
  ])), rows); // eslint-disable-line react-hooks/exhaustive-deps
}

interface Args<A> {
  sheets: Sheets;
  /** The sheets that are changed here. */
  edited: readonly string[];
  /** Keep it the same between renders; a new one reads again. */
  read: (sheets: Sheets) => Promise<A>;
  plan: (sheets: Sheets, kind: Kind, choice: Record<string, unknown>) => Promise<Plan>;
  onEdit: OnEdit;
}

export function useSheetEdits<A extends { sheets: Sheet[] }>({ sheets, edited, read, plan: planned, onEdit }: Args<A>) {
  const [answer, setAnswer] = React.useState<A | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [notes, setNotes] = React.useState<string[]>([]);
  const now = React.useRef(sheets);
  now.current = sheets;
  const queue = React.useRef<Promise<unknown>>(Promise.resolve());

  React.useEffect(() => {
    let live = true;
    read(sheets)
      .then((found) => { if (live) { setAnswer(found); setError(null); } })
      .catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [sheets, read]);

  /** Plan a choice and make its edits. A row is only touched while it is the one that is shown under its number. */
  const choose: Choose = (kind, choice) => {
    const shown = answer?.sheets.find((s) => s.id === choice.sheet);
    const seen = shown?.rows.find((r) => r.row === choice.row);
    const work = async () => {
      for (;;) {
        const from = now.current;
        if (shown && seen) {
          const row = from[shown.sheet]?.[seen.row - 1];
          if (!row || shown.key.some((k) => text(row[k]) !== text(seen.values[k]))) throw new Error('The rows changed in the meantime; look again');
        }
        const plan = await planned(from, kind, choice);
        if (edited.some((s) => now.current[s] !== from[s])) continue;
        // What a row still needs is shown at the row.
        setNotes(plan.notes.filter((n) => !/^Row \d+: /.test(n)));
        if (plan.ops.length) await onEdit(plan.sheet, plan.ops);
        return null;
      }
    };
    const done = queue.current.then(work);
    queue.current = done.catch(() => undefined);
    return done.catch((e: Error) => { if (kind === 'remove') setError(e.message); return e.message; });
  };

  return { answer, error, notes, choose };
}
