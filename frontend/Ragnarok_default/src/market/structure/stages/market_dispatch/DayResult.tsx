/** The result of one day: price, dispatch with and without the grid, what each unit gave, and what was missing. */
import React from 'react';
import type { EChartsCoreOption } from 'echarts/core';
import { buildTimeSeriesOption } from 'app/charts/options';
import { readChartTheme } from 'app/charts/theme';
import { useEChart } from 'app/charts/echarts/useEChart';
import type { DayTables, DispatchRow, PriceRow } from './api';

const COLORS = ['#2563eb', '#d97706', '#059669', '#7c3aed', '#dc2626', '#0891b2', '#a16207', '#be185d'];
const num = (v: number, digits = 1) => (Number(v.toFixed(digits)) || 0).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
const signed = (v: number) => `${Number(v.toFixed(1)) > 0 ? '+' : ''}${num(v)}`;
const distinct = (values: string[]) => Array.from(new Set(values));

/** Rows as one series per name over the snapshots of the day. */
function series(rows: { key: string; snapshot: string; value: number }[]) {
  const times = distinct(rows.map((r) => r.snapshot));
  const names = distinct(rows.map((r) => r.key));
  const at = new Map(rows.map((r) => [`${r.key}\n${r.snapshot}`, r.value]));
  return { times, names, values: names.map((n) => times.map((t) => at.get(`${n}\n${t}`) ?? null)) };
}

function option(data: ReturnType<typeof series>, unit: string, stacked: boolean): EChartsCoreOption | null {
  if (data.names.length === 0) return null;
  return buildTimeSeriesOption({
    xLabels: data.times.map((t) => t.slice(11, 16) || t),
    rows: data.times.map((t, i) => ({ label: t, timestamp: t, ...Object.fromEntries(data.names.map((_, k) => [`s${k}`, data.values[k][i] ?? 0])) })),
    series: data.names.map((label, k) => ({ key: `s${k}`, label, color: COLORS[k % COLORS.length] })),
    mode: stacked ? 'area' : 'line', stacked, yAxisTitle: unit, showAxisLabels: true, xLabelAngle: 0, theme: readChartTheme(),
  });
}

export interface UnitDay { asset: string; market: number | null; actual: number; onCost: number | null; rules: string[]; byPrice: number | null; byGrid: number | null }

/** The mean over the hours that have the value; null where none has. */
const mean = (values: (number | null | undefined)[]): number | null => {
  const some = values.filter((v): v is number => v != null);
  return some.length ? some.reduce((s, v) => s + v, 0) / some.length : null;
};

/** Each unit's mean MW over the day in both schedules, what it could not sell for its price or the grid, what starting and staying on cost, and the rules that held it. */
export function unitDays(rows: readonly DispatchRow[]): UnitDay[] {
  const by = new Map<string, DispatchRow[]>();
  rows.forEach((r) => { const own = by.get(r.asset); if (own) own.push(r); else by.set(r.asset, [r]); });
  return Array.from(by, ([asset, own]) => {
    const on = own.filter((r) => r.commitment_cost != null);
    return {
      asset, market: mean(own.map((r) => r.market_mw)), actual: own.reduce((s, r) => s + r.mw, 0) / own.length,
      onCost: on.length ? on.reduce((s, r) => s + (r.commitment_cost ?? 0), 0) : null, rules: distinct(own.flatMap((r) => (r.rule ? [r.rule] : []))),
      byPrice: mean(own.map((r) => r.refused_price_mw)), byGrid: mean(own.map((r) => r.refused_grid_mw)),
    };
  });
}

const priceName = (p: PriceRow) => (p.name === 'smp' ? 'Market price' : p.name === 'reserve' ? `Reserve ${p.place ?? ''}`.trim() : p.place || p.name);

function Chart({ data, unit, stacked, label }: { data: ReturnType<typeof series>; unit: string; stacked: boolean; label: string }) {
  const opt = React.useMemo(() => option(data, unit, stacked), [data, unit, stacked]);
  const host = useEChart<HTMLDivElement>(opt);
  return <div ref={host} className="echart-host" role="img" aria-label={label} style={{ minHeight: 220 }} />;
}

export function DayResult({ tables }: { tables: DayTables }) {
  const [chosen, setShown] = React.useState<'mw' | 'market_mw'>('mw');
  const { dispatch, prices, shortage } = tables;
  // An optimised ST solves with the grid at once, so there is no market schedule to compare with.
  const hasMarket = dispatch.some((r) => r.market_mw != null);
  const shown = hasMarket ? chosen : 'mw';
  const price = React.useMemo(() => series(prices.map((p) => ({ key: priceName(p), snapshot: p.snapshot, value: p.value }))), [prices]);
  const power = React.useMemo(() => series(dispatch.map((r) => ({ key: r.asset, snapshot: r.snapshot, value: r[shown] ?? 0 }))), [dispatch, shown]);
  const units = React.useMemo(() => unitDays(dispatch), [dispatch]);
  const setters = distinct(prices.flatMap((p) => (p.set_by ? [p.set_by] : [])));

  return (
    <>
      <p className="econ-section-label">Price</p>
      <Chart data={price} unit="currency/MWh" stacked={false} label="Price by hour" />
      {setters.length > 0 && <p className="econ-footnote">Set by {setters.join(', ')}.</p>}

      {!hasMarket && dispatch.length > 0 && <p className="econ-note">This day was optimised with the grid, so there is no market schedule without it.</p>}
      {hasMarket && <div className="sg-setting-row">
        <label className="sg-setting-label">
          Dispatch
          <select className="sg-text-input" value={shown} onChange={(e) => setShown(e.target.value as 'mw' | 'market_mw')}>
            <option value="mw">Actual, with the grid and the rules</option>
            <option value="market_mw">Market, without them</option>
          </select>
        </label>
      </div>}
      <Chart data={power} unit="MW" stacked label="Dispatch by hour" />

      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead>
            <tr>
              <th>Unit</th><th className="num">Market, mean MW</th><th className="num">Actual, mean MW</th><th className="num">Difference</th>
              <th className="num">Refused by price, mean MW</th><th className="num">Refused by grid, mean MW</th>
              <th className="num">Start and no-load cost</th><th>Held by</th>
            </tr>
          </thead>
          <tbody>
            {units.map((u) => (
              <tr key={u.asset}>
                <td>{u.asset}</td><td className="num">{u.market == null ? '-' : num(u.market)}</td><td className="num">{num(u.actual)}</td><td className="num">{u.market == null ? '-' : signed(u.actual - u.market)}</td>
                <td className="num">{u.byPrice == null ? '-' : num(u.byPrice)}</td><td className="num">{u.byGrid == null ? '-' : num(u.byGrid)}</td>
                <td className="num">{u.onCost == null ? '-' : num(u.onCost, 0)}</td><td>{u.rules.join(', ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="econ-section-label">Shortage</p>
      {shortage.length === 0 ? <p className="econ-note">Nothing was missing.</p> : (
        <div className="econ-table-wrap">
          <table className="econ-table">
            <thead><tr><th>Time</th><th>What</th><th>Where</th><th className="num">Market</th><th className="num">Actual</th><th>Unit</th></tr></thead>
            <tbody>
              {shortage.map((s) => (
                <tr key={`${s.what}|${s.name}|${s.snapshot}`}>
                  <td>{s.snapshot}</td><td>{s.what}</td><td>{s.name}</td><td className="num">{num(s.market)}</td><td className="num">{num(s.actual)}</td><td>{s.unit}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
