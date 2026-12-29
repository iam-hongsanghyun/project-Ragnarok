/** One damage ratio (0-1) per fixed intensity. The curve is stored once every point is filled, and cleared when every point is empty. */
import React, { useEffect, useState } from 'react';
import { NumberDraftInput } from 'app/components/NumberDraftInput';

interface Props {
  points: number[];
  /** What stands over a point, e.g. "2 m". */
  heading: (point: number) => string;
  label: string;
  values: number[] | null | undefined;
  onChange: (next: number[] | null) => void;
}

export function CurveInputs({ points, heading, label, values, onChange }: Props) {
  const stored = JSON.stringify(values ?? null);
  const [draft, setDraft] = useState<(number | null)[]>(() => points.map((_, i) => values?.[i] ?? null));
  useEffect(() => {
    const saved = JSON.parse(stored) as number[] | null;
    if (saved) setDraft(points.map((_, i) => saved[i] ?? null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stored]);
  const filled = draft.filter((v) => v !== null).length;

  const commit = (index: number, value: number | null) => {
    const next = draft.map((v, i) => (i === index ? value : v));
    setDraft(next);
    if (next.every((v): v is number => v !== null)) onChange(next as number[]);
    else if (values) onChange(null);
  };

  return (
    <>
      <div className="table-wrap">
        <table className="data-table">
          <thead><tr>{points.map((p) => <th key={p}>{heading(p)}</th>)}</tr></thead>
          <tbody>
            <tr>
              {points.map((p, i) => (
                <td key={p}>
                  <NumberDraftInput
                    aria-label={`${label} at ${heading(p)}`} value={draft[i]} min={0} max={1} step={0.05} style={{ width: 56 }}
                    onCommit={(v) => commit(i, v)}
                  />
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>
      {filled > 0 && filled < points.length && <p className="sg-error-text">Not in use: fill every point of the curve.</p>}
    </>
  );
}
