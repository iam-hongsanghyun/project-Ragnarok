/** Day-ahead against real time: cost, forecast error, redispatch and the two-stage settlement. */
import React, { useMemo } from 'react';
import { DayAheadResult } from 'app/types';
import { buildTimeSeriesOption } from 'app/charts/options';
import { readChartTheme } from 'app/charts/theme';
import { useEChart } from 'app/charts/echarts/useEChart';

const num = (v: number | null | undefined, digits = 0) => (v == null ? '-' : v.toLocaleString(undefined, { maximumFractionDigits: digits }));

type Line = { key: keyof DayAheadResult['series'][number]; label: string; color: string };

function Lines({ data, lines, unit }: { data: DayAheadResult; lines: Line[]; unit: string }) {
  const option = useMemo(() => buildTimeSeriesOption({
    xLabels: data.series.map((r) => r.snapshot),
    rows: data.series.map((r) => ({ label: r.snapshot, timestamp: r.snapshot, ...Object.fromEntries(lines.map((l) => [l.key, Number(r[l.key] ?? 0)])) })),
    series: lines, mode: 'line', stacked: false, yAxisTitle: unit, showAxisLabels: true, xLabelAngle: 0, theme: readChartTheme(),
  }), [data.series, lines, unit]);
  const host = useEChart<HTMLDivElement>(option);
  return <div ref={host} className="echart-host" role="img" aria-label={lines.map((l) => l.label).join(', ')} style={{ minHeight: 220 }} />;
}

const LOAD: Line[] = [
  { key: 'loadForecast', label: 'Load, forecast', color: 'var(--danger, #dc2626)' },
  { key: 'load', label: 'Load, actual', color: 'var(--brand, #0f766e)' },
];
const RENEWABLE: Line[] = [
  { key: 'renewableForecast', label: 'Wind and solar, forecast', color: 'var(--danger, #dc2626)' },
  { key: 'renewable', label: 'Wind and solar, actual', color: 'var(--brand, #0f766e)' },
];
const PRICE: Line[] = [
  { key: 'priceDayAhead', label: 'Day-ahead', color: 'var(--danger, #dc2626)' },
  { key: 'priceRealTime', label: 'Real time', color: 'var(--brand, #0f766e)' },
];

export function DayAheadCard({ data, currencySymbol = '$' }: { data: DayAheadResult; currencySymbol?: string }) {
  const { cost } = data;
  const rows: [string, number, number][] = [
    ['Energy, starts and carbon', cost.operatingDayAhead, cost.operatingRealTime],
    ['Load shedding', cost.sheddingDayAhead, cost.sheddingRealTime],
    ['Reserve', cost.reserveDayAhead, cost.reserveRealTime],
    ['Total', cost.dayAhead, cost.realTime],
  ];
  const kpis: [string, string, string][] = [
    ['Cost day-ahead', `${currencySymbol}${num(cost.dayAhead)}`, 'as planned on the forecast'],
    ['Cost in real time', `${currencySymbol}${num(cost.realTime)}`, `${cost.difference >= 0 ? '+' : ''}${num(cost.difference)} against the plan`],
    ['Load not served', `${num(data.shedMwh.realTime, 1)} MWh`, `day-ahead ${num(data.shedMwh.dayAhead, 1)} MWh`],
    ['Load forecast error', `${num(data.forecast.load.meanAbsoluteErrorMw, 1)} MW`, 'mean absolute'],
    ['Wind and solar forecast error', `${num(data.forecast.renewable.meanAbsoluteErrorMw, 1)} MW`, 'mean absolute'],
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
      {data.stopped && <p className="econ-note">The run stopped in {data.stopped}. The figures cover the {num(data.rows)} rows before it.</p>}
      {data.released.length > 0 && (
        <p className="econ-note">
          Real time gave up the day-ahead state {num(data.released.length)} time(s) because nothing else had a solution:{' '}
          {data.released.map((r) => `${r.name} at ${r.time}`).join(', ')}.
        </p>
      )}
      {!!data.missedLimits?.length && (
        <p className="econ-note">
          With the actual values these limits could not be kept over their window:{' '}
          {data.missedLimits.map((m) => `${m.limit} missed by ${num(m.amount, 1)} at ${m.time}`).join(', ')}. Amounts are in the unit of the limit.
          The price in such an hour holds the price of lost load for the limit, so it can be far above any offer or below 0.
        </p>
      )}
      <div className="econ-body">
        <div className="econ-table-col" style={{ flex: '1 1 320px' }}><p className="econ-section-label">Load</p><Lines data={data} lines={LOAD} unit="MW" /></div>
        <div className="econ-table-col" style={{ flex: '1 1 320px' }}><p className="econ-section-label">Wind and solar</p><Lines data={data} lines={RENEWABLE} unit="MW" /></div>
      </div>
      {data.priced && <><p className="econ-section-label">Price, load-weighted</p><Lines data={data} lines={PRICE} unit={`${currencySymbol}/MWh`} /></>}
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead><tr><th>Cost ({currencySymbol})</th><th className="num">Day-ahead</th><th className="num">Real time</th></tr></thead>
          <tbody>{rows.map(([label, a, b]) => <tr key={label}><td>{label}</td><td className="num">{num(a)}</td><td className="num">{num(b)}</td></tr>)}</tbody>
        </table>
      </div>
      <p className="econ-section-label">Redispatch and settlement</p>
      {!data.priced && <p className="econ-note">No settlement: the on/off problems were not solved again for their prices.</p>}
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead>
            <tr>
              <th>Asset</th><th>Type</th>
              <th className="num">Day-ahead (MWh)</th><th className="num">Real time (MWh)</th><th className="num">Up (MWh)</th><th className="num">Down (MWh)</th>
              <th className="num">Day-ahead ({currencySymbol})</th><th className="num">Real time ({currencySymbol})</th>
              <th className="num">Reserve ({currencySymbol})</th><th className="num">Total ({currencySymbol})</th>
            </tr>
          </thead>
          <tbody>
            {data.assets.map((a) => (
              <tr key={`${a.component}/${a.name}`}>
                <td>{a.name}</td><td>{a.component}</td>
                <td className="num">{num(a.dayAheadMwh, 1)}</td><td className="num">{num(a.realTimeMwh, 1)}</td>
                <td className="num">{num(a.upMwh, 1)}</td><td className="num">{num(a.downMwh, 1)}</td>
                <td className="num">{num(a.dayAheadRevenue)}</td><td className="num">{num(a.realTimeRevenue)}</td>
                <td className="num">{num(a.reserveRevenue)}</td><td className="num">{num(a.revenue)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="econ-note">
        The day-ahead quantity is paid at the day-ahead price, the change from it at the real-time price. Negative: the asset pays.
      </p>
    </div>
  );
}
