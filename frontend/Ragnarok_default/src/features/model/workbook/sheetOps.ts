/** Edits of a sheet applied to rows held here, as the session applies them (`_apply_ops` in backend/app/core/session/session_store.py). */
import type { SheetEditOp } from 'features/core/session/api/session';
import type { GridRow, Primitive } from 'lib/types';

export function applyOps(rows: readonly GridRow[], ops: readonly SheetEditOp[]): GridRow[] {
  let out = [...rows];
  for (const op of ops) {
    if (op.op === 'set') out = out.map((row, i) => (i === op.row ? { ...row, [op.column]: op.value as Primitive } : row));
    else if (op.op === 'deleteRows') out = out.filter((_, i) => !op.rows.includes(i));
    else out.splice(op.index ?? out.length, 0, { ...(op.values ?? {}) } as GridRow);
  }
  return out;
}
