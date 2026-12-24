/**
 * FuelContractsCard — the fuel contracts of a run: fuel taken, unused take-or-pay and its payment, cost and shadow price, and per fuel
 * what came from contracts and from the market. Every figure is the server's (`result.fuelContracts`).
 */
import React from 'react';
import type { FuelContractResult, FuelContractResults } from 'app/types';

interface Props {
  data: FuelContractResults;
  currencySymbol: string;
}

const num = (v: number): string => v.toLocaleString(undefined, { maximumSignificantDigits: 5 });

function price(value: number | null, windows: FuelContractResult['shadowPriceWindows'], stated: boolean): string {
  if (!stated) return '—';
  if (value !== null) return num(value);
  const all = windows.map((w) => w.price);
  return all.length > 1 ? `${num(Math.min(...all))} to ${num(Math.max(...all))} by window` : 'not reported';
}

export function FuelContractsCard({ data, currencySymbol }: Props) {
  return (
    <div className="result-table-card" data-tour="fuel-contracts">
      {!data.complete && <p className="result-table-card__note" role="note">The run stopped before its last window. These figures cover the solved hours only.</p>}
      <div className="rows-scroll">
        <table className="sg-table" data-table="contracts">
          <thead><tr>
            <th>Contract</th><th>Fuel</th><th>Year</th><th className="sg-table__num">Taken (MWh fuel)</th><th className="sg-table__num">Quantity (MWh fuel)</th>
            <th className="sg-table__num">Take-or-pay (MWh fuel)</th><th className="sg-table__num">Unused (MWh fuel)</th>
            <th className="sg-table__num">Paid for unused ({currencySymbol})</th><th className="sg-table__num">Total cost ({currencySymbol})</th>
            <th className="sg-table__num" title="What one more MWh of contract fuel would save.">Shadow price of quantity ({currencySymbol}/MWh fuel)</th>
            <th className="sg-table__num" title="What one MWh of take-or-pay less would save.">Cost of the duty ({currencySymbol}/MWh fuel)</th>
          </tr></thead>
          <tbody>
            {data.contracts.map((c) => (
              <tr key={`${c.name}:${c.year ?? ''}`}>
                <td>{c.name}</td><td>{c.carrier}</td><td>{c.year ?? '—'}</td><td className="sg-table__num">{num(c.taken)}</td>
                <td className="sg-table__num">{c.quantity === null ? 'no maximum' : num(c.quantity)}</td>
                <td className="sg-table__num">{c.takeOrPay === null ? '—' : num(c.takeOrPay)}</td>
                <td className="sg-table__num">{c.takeOrPay === null ? '—' : num(c.unused)}</td>
                <td className="sg-table__num">{c.takeOrPay === null ? '—' : num(c.takeOrPayCost)}</td><td className="sg-table__num">{num(c.cost)}</td>
                <td className="sg-table__num">{price(c.shadowPrice, c.shadowPriceWindows, c.quantity !== null)}</td>
                <td className="sg-table__num">{price(c.takePrice, c.takePriceWindows, c.takeOrPay !== null)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="rows-scroll">
        <table className="sg-table" data-table="fuels">
          <thead><tr>
            <th>Fuel</th><th>Year</th><th className="sg-table__num">Burnt (MWh fuel)</th><th className="sg-table__num">From contracts</th>
            <th className="sg-table__num">From the market</th><th className="sg-table__num">Cost ({currencySymbol})</th>
            <th className="sg-table__num">All at market price ({currencySymbol})</th><th className="sg-table__num">Average price ({currencySymbol}/MWh fuel)</th>
          </tr></thead>
          <tbody>
            {data.fuels.map((f) => (
              <tr key={`${f.carrier}:${f.year ?? ''}`}>
                <td>{f.carrier}</td><td>{f.year ?? '—'}</td><td className="sg-table__num">{num(f.burnt)}</td><td className="sg-table__num">{num(f.fromContracts)}</td>
                <td className="sg-table__num">{num(f.spot)}</td><td className="sg-table__num">{num(f.cost)}</td><td className="sg-table__num">{num(f.atMarketPrice)}</td>
                <td className="sg-table__num">{f.averagePrice === null ? '—' : num(f.averagePrice)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="result-table-card__note">{data.definition}</p>
    </div>
  );
}
