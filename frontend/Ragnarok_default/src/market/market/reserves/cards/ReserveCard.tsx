/**
 * ReserveCard — operating-reserve co-optimization results.
 *
 * KPI row from the backend summary, then the reserve price over time,
 * requirement vs provided MW, and a by-carrier donut of mean reserve holding.
 * A product by region also has a table of its regions, and a choice of the region to look at.
 */
import React, { useMemo, useState } from 'react';
import { ReserveRegionResult, ReserveResult, ValuePoint } from 'app/types';
import { DEFAULT_CARRIER_PALETTE } from 'app/utils/helpers';
import { buildTimeSeriesOption } from 'app/charts/options';
import { readChartTheme } from 'app/charts/theme';
import { useEChart } from 'app/charts/echarts/useEChart';
import { DonutChart } from 'results/results/analytics/cards/DonutChart';

interface Props {
  data: ReserveResult;
  currencySymbol: string;
}

function toSeriesRows(points: { label: string; value: number }[], key: string) {
  return points.map((p) => ({ label: p.label, timestamp: p.label, [key]: p.value }));
}

function PriceChart({ data, currencySymbol }: { data: ReserveResult; currencySymbol: string }) {
  const option = useMemo(() => {
    if (!data.priceSeries.length) return null;
    return buildTimeSeriesOption({
      xLabels: data.priceSeries.map((p) => p.label),
      rows: toSeriesRows(data.priceSeries, 'price'),
      series: [{ key: 'price', label: `Reserve price (${currencySymbol}/MW)`, color: 'var(--brand, #0f766e)' }],
      mode: 'line',
      stacked: false,
      yAxisTitle: `${currencySymbol}/MW`,
      showAxisLabels: true,
      xLabelAngle: 0,
      theme: readChartTheme(),
    });
  }, [data.priceSeries, currencySymbol]);
  const hostRef = useEChart<HTMLDivElement>(option);

  if (!data.priceSeries.length) {
    return <p className="econ-note">No reserve price series (MILP runs report holdings only, not a shadow price).</p>;
  }
  return <div ref={hostRef} className="echart-host" role="img" style={{ minHeight: 220 }} />;
}

/** The price of every region; a region without a requirement shows what a MW held there is paid. */
function RegionPriceChart({ regions, currencySymbol }: { regions: ReserveRegionResult[]; currencySymbol: string }) {
  const priced = useMemo(() => regions.filter((r) => r.priceSeries.length), [regions]);
  const option = useMemo(() => {
    if (!priced.length) return null;
    const labels = priced[0].priceSeries.map((p) => p.label);
    const byLabel = priced.map((r) => new Map(r.priceSeries.map((p) => [p.label, p.value])));
    return buildTimeSeriesOption({
      xLabels: labels,
      rows: labels.map((label) => ({ label, timestamp: label, ...Object.fromEntries(priced.map((_, i) => [`r${i}`, byLabel[i].get(label) ?? 0])) })),
      series: priced.map((r, i) => ({ key: `r${i}`, label: `${r.name} (${currencySymbol}/MW)`, color: DEFAULT_CARRIER_PALETTE[i % DEFAULT_CARRIER_PALETTE.length] })),
      mode: 'line',
      stacked: false,
      yAxisTitle: `${currencySymbol}/MW`,
      showAxisLabels: true,
      xLabelAngle: 0,
      theme: readChartTheme(),
    });
  }, [priced, currencySymbol]);
  const hostRef = useEChart<HTMLDivElement>(option);
  if (!priced.length) return <p className="econ-note">No reserve price series (MILP runs report holdings only, not a shadow price).</p>;
  return <div ref={hostRef} className="echart-host" role="img" style={{ minHeight: 220 }} />;
}

const mean = (points: ValuePoint[] | undefined) => (points?.length ? points.reduce((sum, p) => sum + p.value, 0) / points.length : null);
const shown = (value: number | null | undefined, digits = 2) => (value == null ? '-' : value.toLocaleString(undefined, { maximumFractionDigits: digits }));

function RegionTable({ data, currencySymbol }: { data: ReserveResult; currencySymbol: string }) {
  return (
    <div className="econ-table-wrap">
      <table className="econ-table">
        <thead>
          <tr>
            <th>Region ({data.regionColumn})</th>
            <th className="num">Requirement (MW)</th>
            <th className="num">Held there (MW)</th>
            <th className="num">From other regions (MW)</th>
            <th className="num">For other regions (MW)</th>
            <th className="num">Missing (MWh)</th>
            <th className="num">Price ({currencySymbol}/MW)</th>
            <th className="num">Income of units ({currencySymbol})</th>
          </tr>
        </thead>
        <tbody>
          {(data.regions ?? []).map((r) => (
            <tr key={r.name}>
              <td>{r.name}{r.asks ? '' : ' (no requirement)'}</td>
              <td className="num">{shown(mean(r.requirementMwSeries))}</td>
              <td className="num">{shown(mean(r.providedMwSeries))}</td>
              <td className="num">{shown(mean(r.receivedMwSeries))}</td>
              <td className="num">{shown(mean(r.lentMwSeries))}</td>
              <td className="num">{shown(r.shortfallMwh)}</td>
              <td className="num">{shown(mean(r.priceSeries))}</td>
              <td className="num">{r.priceSeries.length ? shown(r.byGenerator.reduce((sum, g) => sum + g.meanReservePriceRevenue, 0), 0) : '-'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="econ-note">MW and prices are means over the snapshots. A region without a requirement shows what a MW held there is paid.</p>
      {!!data.sharing?.length && (
        <table className="econ-table">
          <thead>
            <tr><th>Held in</th><th>For</th><th className="num">Mean (MW)</th><th className="num">Most (MW)</th><th className="num">Limit (MW)</th></tr>
          </thead>
          <tbody>
            {data.sharing.map((s) => (
              <tr key={`${s.from} ${s.to}`}>
                <td>{s.from}</td><td>{s.to}</td>
                <td className="num">{shown(s.meanMw)}</td><td className="num">{shown(s.maxMw)}</td><td className="num">{shown(s.mostMw)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

/** A product by region: the table, and the figures of all regions together or of the one that is chosen. */
function RegionalResult({ data, currencySymbol }: { data: ReserveResult; currencySymbol: string }) {
  const [region, setRegion] = useState('');
  const regions = data.regions ?? [];
  const chosen = regions.find((r) => r.name === region);
  return (
    <>
      <RegionTable data={data} currencySymbol={currencySymbol} />
      <label className="sg-setting-label">Show{' '}
        <select aria-label={`Region shown${data.name ? `, ${data.name}` : ''}`} value={chosen ? region : ''} onChange={(e) => setRegion(e.target.value)}>
          <option value="">all regions</option>
          {regions.map((r) => <option key={r.name} value={r.name}>{r.name}</option>)}
        </select>
      </label>
      <BlockResult data={chosen ?? data} currencySymbol={currencySymbol} />
    </>
  );
}

function RequirementChart({ data }: { data: ReserveResult }) {
  const option = useMemo(() => {
    if (!data.requirementMwSeries.length) return null;
    const rows = data.requirementMwSeries.map((p, i) => ({
      label: p.label,
      timestamp: p.label,
      requirement: p.value,
      provided: data.providedMwSeries[i]?.value ?? 0,
      missing: data.shortfallMwSeries?.[i]?.value ?? 0,
    }));
    return buildTimeSeriesOption({
      xLabels: rows.map((r) => r.label),
      rows,
      series: [
        { key: 'requirement', label: 'Requirement (MW)', color: 'var(--danger, #dc2626)' },
        { key: 'provided', label: 'Provided (MW)', color: 'var(--brand, #0f766e)' },
        ...(data.shortfallMwSeries?.length ? [{ key: 'missing', label: 'Missing (MW)', color: 'var(--warn, #d97706)' }] : []),
      ],
      mode: 'line',
      stacked: false,
      yAxisTitle: 'MW',
      showAxisLabels: true,
      xLabelAngle: 0,
      theme: readChartTheme(),
    });
  }, [data.requirementMwSeries, data.providedMwSeries, data.shortfallMwSeries]);
  const hostRef = useEChart<HTMLDivElement>(option);

  if (!data.requirementMwSeries.length) {
    return <p className="econ-note">No requirement series for this run.</p>;
  }
  return <div ref={hostRef} className="echart-host" role="img" style={{ minHeight: 220 }} />;
}

/** One block per product; a run with one product has no titles. */
export function ReserveCard({ data, currencySymbol }: Props) {
  if (!data.enabled) return null;
  if (!data.products?.length) return <ProductResult data={data} currencySymbol={currencySymbol} />;
  return (
    <>
      {[data, ...data.products].map((p) => (
        <section key={p.series ?? p.name}>
          <h4>
            {p.name} ({p.direction === 'down' ? 'down' : 'up'}{p.responseMinutes == null ? '' : `, within ${p.responseMinutes.toLocaleString()} min`})
          </h4>
          {p.enabled ? <ProductResult data={p} currencySymbol={currencySymbol} /> : <p className="econ-note">{p.note}</p>}
        </section>
      ))}
    </>
  );
}

function ProductResult({ data, currencySymbol }: { data: ReserveResult; currencySymbol: string }) {
  return data.regions?.length ? <RegionalResult data={data} currencySymbol={currencySymbol} /> : <BlockResult data={data} currencySymbol={currencySymbol} />;
}

function BlockResult({ data, currencySymbol }: { data: ReserveResult; currencySymbol: string }) {
  return (
    <div className="econ-card">
      <div className="econ-kpi-row">
        {data.summary.map((s) => (
          <div className="econ-kpi" key={s.label}>
            <div className="econ-kpi-label">{s.label}</div>
            <div className="econ-kpi-value">{s.value}</div>
            {s.detail && <div className="econ-kpi-unit">{s.detail}</div>}
          </div>
        ))}
      </div>

      <div className="econ-body">
        <div className="econ-table-col" style={{ flex: '1 1 320px' }}>
          <p className="econ-section-label">Reserve price</p>
          {data.regions?.length ? <RegionPriceChart regions={data.regions} currencySymbol={currencySymbol} /> : <PriceChart data={data} currencySymbol={currencySymbol} />}
        </div>
        <div className="econ-table-col" style={{ flex: '1 1 320px' }}>
          <p className="econ-section-label">Requirement vs provided</p>
          <RequirementChart data={data} />
        </div>
      </div>

      {data.byCarrier.length > 0 && (
        <div className="econ-body">
          <div className="econ-table-col">
            <p className="econ-section-label">Mean reserve held by carrier</p>
            <DonutChart data={data.byCarrier.map((c) => ({ label: c.label, value: c.value, color: c.color ?? 'var(--muted, #6b7280)' }))} unit="MW" />
          </div>
        </div>
      )}

      {data.byGenerator.length > 0 && (
        <div className="econ-table-wrap">
          <table className="econ-table">
            <thead>
              <tr>
                <th>Generator</th>
                <th>Carrier</th>
                <th className="num">Mean reserve (MW)</th>
                <th className="num">Reserve revenue ({currencySymbol})</th>
              </tr>
            </thead>
            <tbody>
              {data.byGenerator.map((g) => (
                <tr key={g.name}>
                  <td>{g.name}</td>
                  <td>{g.carrier}</td>
                  <td className="num">{g.meanReserveMw.toLocaleString()}</td>
                  <td className="num">{Math.round(g.meanReservePriceRevenue).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {data.byGenerator.length > 0 && (
        <p className="econ-note">Reserve by hour: add a chart of a generator or storage unit and choose the metric Reserve held.</p>
      )}
      {!!data.shortfallMwh && (
        <p className="econ-note" role="status">
          Reserve is missing: {data.shortfallMwh.toLocaleString()} MWh over {(data.shortfallHours ?? 0).toLocaleString()} h.{' '}
          {data.shortfallPrice == null ? 'At the shortfall prices of the regions' : `At the shortfall price of ${currencySymbol}${data.shortfallPrice.toLocaleString()} per MW and hour`} that costs {currencySymbol}{Math.round(data.shortfallCost ?? 0).toLocaleString()}.
        </p>
      )}
      {data.scarcityHours > 0 && (
        <p className="econ-note">
          Reserve requirement was binding (scarcity) in {data.scarcityHours} snapshot(s).
        </p>
      )}
      {data.note && <p className="econ-note">{data.note}</p>}
    </div>
  );
}
