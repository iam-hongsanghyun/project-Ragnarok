/** The capacity market of a run: price, requirement, and what each unit is credited and paid. */
import React from 'react';
import { CapacityMarketResult } from 'lib/types';

const num = (v: number | null | undefined, digits = 0) => (v == null ? '-' : v.toLocaleString(undefined, { maximumFractionDigits: digits }));

export function CapacityMarketCard({ data, currencySymbol = '$' }: { data: CapacityMarketResult; currencySymbol?: string }) {
  const money = (v: number | null) => (v == null ? '-' : `${currencySymbol}${num(v)}`);
  const basis = {
    peak: `highest load ${num(data.peakMw, 1)} MW + ${num(data.marginPct, 2)} %`, mw: 'as stated', target: 'what the reliability target asks for',
  };
  const kpis: [string, string, string][] = [
    [data.mode === 'fixed' ? 'Payment' : 'Capacity price', money(data.price), 'per credited MW and year'],
    ...(data.mode === 'fixed' || !data.requirementType ? [] : [['Requirement', `${num(data.requirementMw, 1)} MW`, basis[data.requirementType]] as [string, string, string]]),
    ['Credited capacity', `${num(data.creditedMw, 1)} MW`, data.shortfallMw > 0 ? `${num(data.shortfallMw, 1)} MW missing` : `${num(data.rows.length)} unit(s)`],
    ['Paid by consumers', money(data.paidPerYear), `per year; ${money(data.paidRun)} over the modelled ${num(data.years * 8760)} h`],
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
      {data.priceReason && <p className="econ-note">{data.priceReason}</p>}
      <p className="econ-note">
        The payment goes from consumers to units, so it is not in the system cost.
        {data.shortfallCostRun > 0 && ` The missing capacity is: ${money(data.shortfallCostRun)} in this run.`}
        {data.from && ` Set by ${data.from}; this run took it over.`}
      </p>
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead>
            <tr>
              <th>Unit</th><th>Type</th><th>Carrier</th><th className="num">Capacity (MW)</th><th className="num">Credit (%)</th><th className="num">Credited (MW)</th>
              <th className="num">Income ({currencySymbol}/yr)</th>
            </tr>
          </thead>
          <tbody>
            {data.rows.map((r) => (
              <tr key={`${r.component}/${r.name}`}>
                <td>{r.name}</td><td>{r.component}</td><td>{r.carrier}</td>
                <td className="num">{num(r.capacityMw, 1)}</td><td className="num">{num(r.credit * 100, 1)}</td><td className="num">{num(r.creditedMw, 1)}</td><td className="num">{num(r.incomePerYear)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.left.length > 0 && (
        <details>
          <summary>{num(data.left.length)} unit(s) without a credit</summary>
          <ul className="econ-note">{data.left.map((r) => <li key={`${r.component}/${r.name}`}>{r.name} ({r.component}): {r.reason}</li>)}</ul>
        </details>
      )}
    </div>
  );
}
