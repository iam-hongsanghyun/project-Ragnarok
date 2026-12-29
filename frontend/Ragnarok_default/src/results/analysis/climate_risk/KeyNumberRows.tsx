/**
 * A small table of name -> number that the user fills (a price per year, a factor per sector, a spread per rating).
 * An emptied table is stored as `null`, so the library's values apply again.
 */
import React, { useState } from 'react';
import { NumberDraftInput } from 'app/components/NumberDraftInput';

interface Props {
  values: Record<string, number> | null | undefined;
  onChange: (next: Record<string, number> | null) => void;
  /** What the first column is, e.g. "Year". */
  keyLabel: string;
  valueLabel: string;
  /** Names offered while typing; any other can be typed too. */
  suggestions?: string[];
  /** Why a typed name cannot be used, or null. */
  checkKey?: (key: string) => string | null;
}

export function KeyNumberRows({ values, onChange, keyLabel, valueLabel, suggestions, checkKey }: Props) {
  const [name, setName] = useState('');
  const [amount, setAmount] = useState<number | null>(null);
  const listId = React.useId();
  const rows = Object.entries(values ?? {});
  const problem = name.trim() && checkKey ? checkKey(name.trim()) : null;

  const add = () => {
    if (!name.trim() || amount === null || problem) return;
    onChange({ ...(values ?? {}), [name.trim()]: amount });
    setName('');
    setAmount(null);
  };
  const remove = (key: string) => {
    const next = Object.fromEntries(rows.filter(([k]) => k !== key));
    onChange(Object.keys(next).length > 0 ? next : null);
  };

  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead><tr><th>{keyLabel}</th><th>{valueLabel}</th><th /></tr></thead>
        <tbody>
          {rows.map(([key, value]) => (
            <tr key={key}>
              <td>{key}</td>
              <td>
                <NumberDraftInput
                  className="sg-number-input"
                  aria-label={`${valueLabel} of ${key}`}
                  value={value}
                  whenEmpty={value}
                  onCommit={(v) => { if (v !== null) onChange({ ...(values ?? {}), [key]: v }); }}
                />
              </td>
              <td><button className="tb-btn" onClick={() => remove(key)}>Remove</button></td>
            </tr>
          ))}
          <tr>
            <td>
              <input aria-label={keyLabel} value={name} list={listId} placeholder={keyLabel} onChange={(e) => setName(e.target.value)} />
              <datalist id={listId}>{(suggestions ?? []).map((s) => <option key={s} value={s} />)}</datalist>
              {problem && <p className="sg-error-text">{problem}</p>}
            </td>
            <td><NumberDraftInput className="sg-number-input" aria-label={valueLabel} value={amount} placeholder={valueLabel} onCommit={setAmount} /></td>
            <td><button className="tb-btn" onClick={add} disabled={!name.trim() || amount === null || problem !== null}>Add</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}
