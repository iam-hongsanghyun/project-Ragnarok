import React from 'react';
import { text, type Placed } from './sheetRows';

/** Rows that no rule here shows: they stay unless the user removes them. */
export function OtherRows({ note, rows, columns, onRemove }: { note: string; rows: Placed[]; columns: string[]; onRemove: (at: number) => void }) {
  return (
    <div aria-label="Other rows" className="msim-table-block">
      <p className="msim-note">{note}</p>
      <table className="msim-table msim-table--narrow">
        <tbody>
          {rows.map(({ at, row }) => (
            <tr key={at}>
              <td>Row {at + 1}</td>
              {columns.map((c) => <td key={c}>{text(row[c])}</td>)}
              <td className="msim-actions"><button type="button" className="ghost-button sm" aria-label={`Remove row ${at + 1}`} onClick={() => onRemove(at)}>Remove</button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
