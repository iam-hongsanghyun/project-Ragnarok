/** What stays and what retires, with the fixed cost each unit has to earn. */
import React from 'react';
import { RetirementClosing, RetirementResult } from 'app/types';

const num = (v: number, digits = 0) => v.toLocaleString(undefined, { maximumFractionDigits: digits });

const RULES: Record<RetirementClosing['rule'], string> = { economics: 'Economics', age: 'Age', stated: 'Stated year' };

function Closings({ rows, currencySymbol }: { rows: RetirementClosing[]; currencySymbol: string }) {
  return (
    <div className="econ-table-wrap">
      <table className="econ-table" aria-label="Closed units">
        <thead>
          <tr>
            <th>Closed unit</th><th>Type</th><th>Carrier</th><th>Year</th><th>Rule</th><th className="num">Closed (MW)</th>
            <th className="num">Fixed cost ({currencySymbol}/MW/yr)</th><th className="num">Fixed cost that ends ({currencySymbol}/yr)</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.component}/${r.name}`}>
              <td>{r.name}</td><td>{r.component}</td><td>{r.carrier}</td><td>{r.year ?? 'Modelled period'}</td><td>{RULES[r.rule]}</td>
              <td className="num">{num(r.mw, 1)}</td><td className="num">{num(r.fixedCostPerMwYear)}</td><td className="num">{num(r.fixedCostEnds)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function RetirementCard({ data, currencySymbol = '$' }: { data: RetirementResult; currencySymbol?: string }) {
  const { totals, closings = [] } = data;
  if (!data.rows.length) {
    return <div className="econ-card"><p className="econ-note">{data.note}</p><Closings rows={closings} currencySymbol={currencySymbol} /></div>;
  }
  const kpis: [string, string, string][] = [
    ['Retired', `${num(totals.retiredMw, 1)} MW`, `of ${num(totals.beforeMw, 1)} MW that could retire`],
    ['Kept', `${num(totals.keptMw, 1)} MW`, `${currencySymbol}${num(totals.fixedCostKept)} fixed cost per year`],
    ['Fixed cost saved', `${currencySymbol}${num(totals.fixedCostSaved)}`, 'per year'],
  ];
  return (
    <div className="econ-card">
      <div className="econ-kpi-row">
        {kpis.map(([label, value, detail]) => (
          <div className="econ-kpi" key={label}>
            <div className="econ-kpi-label">{label}</div>
            <div className="econ-kpi-value">{value}</div>
            <div className="econ-kpi-unit">{detail}</div>
          </div>
        ))}
      </div>
      <p className="econ-note">{data.note}{data.from ? ` Decided by ${data.from}; this run took the sizes over.` : ''}</p>
      {closings.length > 0 && <Closings rows={closings} currencySymbol={currencySymbol} />}
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead>
            <tr>
              <th>Unit</th><th>Type</th><th>Carrier</th><th className="num">Today (MW)</th><th className="num">Kept (MW)</th><th className="num">Retired (MW)</th>
              <th className="num">Fixed cost ({currencySymbol}/MW/yr)</th><th className="num">Saved ({currencySymbol}/yr)</th><th className="num">Sunk, not in the cost ({currencySymbol}/yr)</th>
            </tr>
          </thead>
          <tbody>
            {data.rows.map((r) => (
              <tr key={`${r.component}/${r.name}`}>
                <td>{r.name}</td><td>{r.component}</td><td>{r.carrier}</td>
                <td className="num">{num(r.beforeMw, 1)}</td><td className="num">{num(r.keptMw, 1)}</td><td className="num">{num(r.retiredMw, 1)}</td>
                <td className="num">{num(r.fixedCostPerMwYear)}</td><td className="num">{num(r.fixedCostSaved)}</td><td className="num">{num(r.sunkCostPerYear)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.left.length > 0 && (
        <details>
          <summary>{num(data.left.length)} unit(s) could not retire</summary>
          <ul className="econ-note">{data.left.map((r) => <li key={`${r.component}/${r.name}`}>{r.name} ({r.component}): {r.reason}</li>)}</ul>
        </details>
      )}
    </div>
  );
}
