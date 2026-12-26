/** Weights by month and hour of the day. A value is set once, then given to a cell, a month, an hour, or all. */
import React, { useRef, useState } from 'react';
import { emptyHours, fillHours, type HourTable } from './logic/plan';

const MONTHS = ['J', 'F', 'M', 'A', 'M', 'J', 'J', 'A', 'S', 'O', 'N', 'D'];
const NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

export function HourWeights({ label, table, onTable }: { label: string; table: HourTable | null; onTable: (table: HourTable | null) => void }) {
  const [value, setValue] = useState('');
  const next = value.trim() === '' ? null : Number(value);
  const usable = next === null || (Number.isFinite(next) && next >= 0);
  const most = Math.max(1, ...(table ?? []).flat().map((x) => x ?? 1));
  // Drawing gives several cells before the screen is drawn again; each builds on the one before.
  const latest = useRef(table);
  latest.current = table;
  const give = (month?: number, hour?: number) => {
    if (!latest.current || !usable) return;
    latest.current = fillHours(latest.current, next, month, hour);
    onTable(latest.current);
  };
  const drag = (e: React.PointerEvent, month: number, hour: number) => { if (e.buttons === 1) give(month, hour); };
  return (
    <div className="siting-hours">
      <label className="scr-label"><input type="checkbox" checked={table !== null} onChange={(e) => onTable(e.target.checked ? emptyHours() : null)} /> {label} counts differently by month and hour</label>
      {table && (
        <>
          <div className="siting-line">
            <span className="scr-label">Weight to give (blank = 1)</span>
            <input className="scr-input siting-num" type="number" min="0" step="any" aria-label={`Weight to give: ${label}`} value={value} onChange={(e) => setValue(e.target.value)} />
          </div>
          {!usable && <p className="scr-error">A weight is 0 or more.</p>}
          <table className="siting-hours-table" aria-label={`Weights of ${label} by month and hour`}>
            <thead>
              <tr>
                <th><button type="button" className="siting-hour" title="Give it to every month and hour" onClick={() => give()}>All</button></th>
                {MONTHS.map((m, i) => <th key={NAMES[i]}><button type="button" className="siting-hour" title={`Give it to ${NAMES[i]}`} aria-label={NAMES[i]} onClick={() => give(i)}>{m}</button></th>)}
              </tr>
            </thead>
            <tbody>
              {Array.from({ length: 24 }, (_, hour) => (
                <tr key={hour}>
                  <th><button type="button" className="siting-hour" title={`Give it to ${hour}:00 in every month`} aria-label={`Hour ${hour}`} onClick={() => give(undefined, hour)}>{hour}</button></th>
                  {table.map((row, month) => {
                    const at = row[hour];
                    return (
                      <td key={month}>
                        <button
                          type="button" className="siting-hour" aria-label={`${NAMES[month]} ${hour}:00`} title={`${NAMES[month]} ${hour}:00: ${at ?? 1}`}
                          style={{ background: `color-mix(in srgb, var(--brand) ${Math.round(((at ?? 1) / most) * 70)}%, transparent)` }}
                          onPointerDown={(e) => { e.currentTarget.releasePointerCapture?.(e.pointerId); }} onPointerEnter={(e) => drag(e, month, hour)} onPointerLeave={(e) => drag(e, month, hour)} onClick={() => give(month, hour)}
                        >{at ?? ''}</button>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="scr-hint">Click a cell, or draw over several. A month, an hour or All at the edge takes the weight at once. The hours are those of the model's clock.</p>
        </>
      )}
    </div>
  );
}
