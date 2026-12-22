/**
 * FlexDemandCard — outcome of the flexible demand resources of the project (docs/flexible-demand.md).
 *
 * One row per resource: the energy it moved, reduced or served, what stayed unserved, its highest power and the cost it caused.
 */
import React from 'react';
import type { FlexDemandResult } from 'lib/types';

const DONE = { shift: 'moved', reduce: 'reduced', serve: 'served' } as const;
const number = (v: number | null) => (v === null ? '' : v.toLocaleString(undefined, { maximumFractionDigits: 2 }));

export function FlexDemandCard({ data, currencySymbol }: { data: FlexDemandResult; currencySymbol: string }) {
  return (
    <div className="econ-card">
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead>
            <tr>
              <th>Resource</th><th>Load or bus</th><th className="num">Energy (MWh)</th><th className="num">Not served (MWh)</th>
              <th className="num">Highest power (MW)</th><th className="num">Cost ({currencySymbol})</th>
            </tr>
          </thead>
          <tbody>
            {data.resources.map((r) => (
              <tr key={r.name}>
                <td>{r.name}</td><td>{r.place}</td><td className="num">{number(r.energyMWh)} {DONE[r.kind]}</td><td className="num">{number(r.unservedMWh)}</td>
                <td className="num">{number(r.peakMW)}</td><td className="num">{number(r.cost)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="econ-note">
        Highest power is the draw from the grid, and for a reduction the reduction itself. Cost is the price of energy that was reduced or not
        served by the deadline; the energy that is drawn is paid at the bus like any demand.
      </p>
    </div>
  );
}
