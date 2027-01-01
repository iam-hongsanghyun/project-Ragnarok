/**
 * MaintenanceCard (P11) — scheduled maintenance of `maintainable` units.
 *
 * One Gantt-like row per unit: the strip spans the solved horizon (snapshot
 * index on the x axis) and is filled where the optimiser placed the unit in
 * maintenance. Beside it: the number of maintenance events, the hours spent in
 * maintenance (weighted by the snapshot weighting) and the derating factor
 * (`maintenance_pu`) applied while in maintenance.
 */
import React from 'react';
import { segmentTotal, Strip } from 'app/charts/Strip';
import type { MaintenanceResult } from 'app/types';

const num = (v: number, d = 1) => v.toLocaleString(undefined, { maximumFractionDigits: d });

interface Props {
  data: MaintenanceResult;
  /** Server sum of the units' maintenance hours (`analysis/totals`); null while loading. */
  hoursInMaintenance?: number | null;
}

export function MaintenanceCard({ data, hoursInMaintenance = null }: Props) {
  const { units, totals } = data;
  if (!units.length) return <p className="dashboard-cell-missing">No maintainable units in this run.</p>;
  const total = Math.max(...units.map((u) => segmentTotal(u.segments)), 1);
  return (
    <div className="econ-card">
      <div className="econ-kpi-row">
        <div className="econ-kpi">
          <div className="econ-kpi-label">Maintainable units</div>
          <div className="econ-kpi-value">{totals.unitCount.toLocaleString()}</div>
        </div>
        <div className="econ-kpi">
          <div className="econ-kpi-label">Maintenance events</div>
          <div className="econ-kpi-value">{totals.events.toLocaleString()}</div>
        </div>
        <div className="econ-kpi">
          <div className="econ-kpi-label">Hours in maintenance</div>
          <div className="econ-kpi-value">{hoursInMaintenance !== null ? num(hoursInMaintenance, 0) : '—'}</div>
          <div className="econ-kpi-unit">summed over units</div>
        </div>
      </div>
      <div className="econ-body">
        <div className="econ-table-col">
          <p className="econ-section-label">Maintenance schedule — filled = in maintenance, over {total.toLocaleString()} snapshots</p>
          <div className="econ-table-wrap">
            <table className="econ-table">
              <thead>
                <tr>
                  <th>Unit</th>
                  <th>Schedule</th>
                  <th className="num">Events</th>
                  <th className="num">Hours</th>
                  <th className="num">Derating (pu)</th>
                </tr>
              </thead>
              <tbody>
                {units.map((u) => (
                  <tr key={`${u.component}-${u.name}`}>
                    <td>{u.name} <span className="econ-sub">{u.component}</span></td>
                    <td style={{ width: '55%' }}><Strip segments={u.segments} total={total} label={`${u.name} maintenance schedule`} /></td>
                    <td className="num">{u.events.toLocaleString()}</td>
                    <td className="num">{num(u.hoursInMaintenance)}</td>
                    <td className="num">{num(u.maintenancePu, 3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
      <p className="econ-note">
        Units with <code>maintainable</code> set get a binary maintenance decision (the solve is a MILP) and
        must be in maintenance for <code>maintenance_duration</code> snapshots; while in maintenance the
        available capacity is scaled by <code>maintenance_pu</code>. Hours are weighted by the snapshot weighting.
      </p>
    </div>
  );
}
