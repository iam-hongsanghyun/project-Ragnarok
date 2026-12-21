/**
 * EvFleetsCard: what each EV fleet did in the run.
 *
 * Headline: energy charged from the grid, energy sold back by vehicle-to-grid and the energy driving used, with a
 * per-fleet table of peaks, the average price paid and received, and the V2G battery cycles. Energies are at the grid
 * bus (driving at the battery); money is in the model's currency.
 */
import React from 'react';
import type { EvFleetsResult } from 'lib/types';

const gwh = (mwh: number) => (mwh >= 1e4 ? `${(mwh / 1e3).toFixed(1)} GWh` : `${Math.round(mwh).toLocaleString()} MWh`);
const money = (v: number) => Math.round(v).toLocaleString();
const price = (v: number | null) => (v === null ? '-' : v.toFixed(1));

interface Props {
  data: EvFleetsResult;
}

export function EvFleetsCard({ data }: Props) {
  if (!data.fleets.length) {
    return <p className="dashboard-cell-missing">No EV fleet in this run.</p>;
  }
  const net = data.fleets.reduce((sum, f) => sum + f.chargingCost - f.v2gRevenue + f.degradationCost, 0);

  return (
    <div className="econ-card">
      <div className="econ-kpi-row">
        <div className="econ-kpi">
          <div className="econ-kpi-label">Charged</div>
          <div className="econ-kpi-value">{gwh(data.totalChargedMWh)}</div>
          <div className="econ-kpi-unit">drawn from the grid</div>
        </div>
        <div className="econ-kpi">
          <div className="econ-kpi-label">Vehicle-to-grid</div>
          <div className="econ-kpi-value econ-recovered">{gwh(data.totalV2gMWh)}</div>
          <div className="econ-kpi-unit">delivered back to the grid</div>
        </div>
        <div className="econ-kpi">
          <div className="econ-kpi-label">Driving</div>
          <div className="econ-kpi-value">{gwh(data.totalDrivingMWh)}</div>
          <div className="econ-kpi-unit">taken out of the batteries</div>
        </div>
        <div className="econ-kpi">
          <div className="econ-kpi-label">Net energy cost</div>
          <div className="econ-kpi-value">{money(net)}</div>
          <div className="econ-kpi-unit">charging - V2G revenue + degradation</div>
        </div>
      </div>

      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead>
            <tr>
              <th>Fleet</th>
              <th>Bus</th>
              <th className="num">Charged</th>
              <th className="num">V2G</th>
              <th className="num">Peak charge</th>
              <th className="num">Peak V2G</th>
              <th className="num">Price paid</th>
              <th className="num">Price received</th>
              <th className="num">V2G cycles</th>
            </tr>
          </thead>
          <tbody>
            {data.fleets.map((f) => (
              <tr key={f.name}>
                <td>{f.name}</td>
                <td>{f.bus}</td>
                <td className="num">{gwh(f.chargedMWh)}</td>
                <td className={`num ${f.v2gMWh > 0 ? 'econ-recovered' : ''}`}>{gwh(f.v2gMWh)}</td>
                <td className="num">{f.peakChargeMW.toFixed(1)} MW</td>
                <td className="num">{f.peakV2gMW.toFixed(1)} MW</td>
                <td className="num">{price(f.avgChargePrice)}</td>
                <td className="num">{price(f.avgV2gPrice)}</td>
                <td className="num">{f.v2gCycles.toFixed(1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="econ-note">
        Each fleet is one storage unit at a fixed bus: the plugged-in share limits its power, the whole battery's energy
        is always available, and driving drains it. Prices are the grid bus's marginal price, weighted by the energy
        charged or delivered. V2G cycles are the energy drawn from the battery for V2G divided by the fleet battery.
      </p>
    </div>
  );
}
