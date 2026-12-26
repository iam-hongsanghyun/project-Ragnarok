/**
 * FlexDemandCard — outcome of the flexible demand resources of the project (docs/flexible-demand.md).
 *
 * One row per resource: the energy it moved, reduced or served, what stayed unserved, its highest power and the cost it caused.
 */
import React from 'react';
import type { FlexDemandResult } from 'app/types';

const DONE = { shift: 'moved', reduce: 'reduced', serve: 'served', site: 'drawn' } as const;
const number = (v: number | null) => (v === null ? '' : v.toLocaleString(undefined, { maximumFractionDigits: 2 }));

type Resource = FlexDemandResult['resources'][number];

/** Least and most energy of a period, for a resource with a total per period. */
function perPeriod(r: Resource): string {
  const energy = (r.periods ?? []).map((p) => p.energyMWh);
  if (!r.per || energy.length === 0) return '';
  const least = energy.reduce((a, b) => Math.min(a, b)), most = energy.reduce((a, b) => Math.max(a, b));
  return `${number(least)} to ${number(most)} per ${r.per}`;
}

function calls(r: Resource): string {
  if (r.callsRelaxed === undefined) return '';
  return r.callsRelaxed ? 'relaxed' : `${number(r.calls ?? 0)}${r.calls ? `, longest ${number(r.longestCallH ?? 0)} h` : ''}`;
}

export function FlexDemandCard({ data, currencySymbol }: { data: FlexDemandResult; currencySymbol: string }) {
  return (
    <div className="econ-card">
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead>
            <tr>
              <th>Resource</th><th>Load or bus</th><th className="num">Energy (MWh)</th><th className="num">Per period (MWh)</th><th className="num">Calls</th><th className="num">Not served (MWh)</th>
              <th className="num">Highest power (MW)</th><th className="num">Cost ({currencySymbol})</th>
            </tr>
          </thead>
          <tbody>
            {data.resources.map((r) => (
              <tr key={r.name}>
                <td>{r.name}</td><td>{r.serves ? `${r.place} for ${r.serves}` : r.place}</td>
                <td className="num">{number(r.energyMWh)} {DONE[r.kind]}{r.servedMWh !== undefined && r.servedMWh !== r.energyMWh ? `, ${number(r.servedMWh)} served` : ''}</td><td className="num">{perPeriod(r)}</td><td className="num">{calls(r)}</td><td className="num">{number(r.unservedMWh)}</td>
                <td className="num">{number(r.peakMW)}</td><td className="num">{number(r.cost)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="econ-note">
        Highest power is the draw from the grid, and for a reduction the reduction itself. Cost is the price of energy that was moved, reduced, not
        served by the deadline, or drawn at a site; the energy that is drawn is paid at the bus like any demand.
      </p>
    </div>
  );
}
