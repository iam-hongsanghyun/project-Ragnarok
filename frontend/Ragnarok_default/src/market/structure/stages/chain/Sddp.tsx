/**
 * What SDDP found (chain setting inflowScenarios = sddp): how it converged, the value and level of each storage over the simulated paths, and the future cost of
 * water as a function of its level, which ST adds at the end of each window. All of it is read from the MT run.
 */
import React from 'react';
import type { EChartsCoreOption } from 'echarts/core';
import type { SddpPoints, SddpReport } from 'market/structure/stages/chain/api';
import { axisName, buildTimeSeriesOption, dashedSplitLine, darkTooltip, tickLabel } from 'app/charts/options';
import { readChartTheme } from 'app/charts/theme';
import { useEChart } from 'app/charts/echarts/useEChart';

const grouped = (n: number) => n.toLocaleString('en-US', { maximumFractionDigits: 2 });
const day = (t: string) => t.slice(0, 16).replace('T', ' ');

function Chart({ option, label }: { option: EChartsCoreOption; label: string }) {
  const host = useEChart<HTMLDivElement>(option);
  return <div ref={host} className="echart-host" role="img" aria-label={label} style={{ minHeight: 240 }} />;
}

/** Lines over a category axis. A line that is null at a point has a gap there. */
function lines(x: string[], parts: { label: string; color: string; values: (number | null)[] }[], yAxisTitle: string): EChartsCoreOption {
  return buildTimeSeriesOption({
    xLabels: x, rows: x.map((t, i) => ({ label: t, timestamp: t, ...Object.fromEntries(parts.map((p, k) => [`s${k}`, p.values[i] as number])) })),
    series: parts.map((p, k) => ({ key: `s${k}`, label: p.label, color: p.color })),
    mode: 'line', stacked: false, yAxisTitle, showAxisLabels: true, xLabelAngle: 0, theme: readChartTheme(),
  });
}

function futureCost(points: { level: number; cost: number }[], unit: string, currency: string): EChartsCoreOption {
  const theme = readChartTheme();
  const axis = (name: string, gap: number) => ({
    type: 'value', name, nameLocation: 'middle', nameGap: gap, nameTextStyle: axisName(theme), axisLabel: tickLabel(theme), axisLine: { show: false }, axisTick: { show: false },
  });
  return {
    animation: false,
    grid: { left: 24, right: 20, top: 16, bottom: 30, containLabel: true },
    tooltip: { ...darkTooltip(theme), trigger: 'axis', valueFormatter: (v: unknown) => `${grouped(Number(v))} ${currency}` },
    xAxis: { ...axis(`Level (${unit})`, 26), max: 'dataMax', splitLine: { show: false } },
    yAxis: { ...axis(`Cost of what comes later (${currency})`, 70), scale: true, splitLine: dashedSplitLine(theme) },
    series: [{ type: 'line', name: 'Cost', data: points.map((p) => [p.level, p.cost]), symbolSize: 6, lineStyle: { width: 2, color: '#2563eb' }, itemStyle: { color: '#2563eb' } }],
  };
}

/** The storages, how good the answer is, and how it got there. */
export function SddpResult({ report, currency, onShow }: { report: SddpReport; currency: string; onShow: (name: string) => void }) {
  const convergence = React.useMemo(() => lines(report.bounds.map((_, i) => String(i + 1)), [
    { label: 'Lower bound', color: '#2563eb', values: report.bounds },
    { label: 'Mean of the sampled paths', color: '#d97706', values: report.forward },
  ], currency), [report, currency]);
  const converged = report.status === 'converged';
  return (
    <>
      <h4>Value of water when the next inflow is not known (SDDP)</h4>
      <p className={converged ? 'chain-note' : 'chain-warning'} role="status">
        {converged ? `Converged after ${report.iterations} iteration(s)` : `Stopped after ${report.iterations} iteration(s) before it converged. Allow more iterations or a wider tolerance`}
        , {grouped(report.seconds)} s. {report.stages} stages, {report.outcomes.length} inflow outcome(s), {report.cuts} cuts for ST.
      </p>
      <table className="chain-table">
        <thead><tr><th>Expected cost ({currency})</th><th /></tr></thead>
        <tbody>
          <tr><td>At least (lower bound)</td><td>{grouped(report.bound)}</td></tr>
          <tr>
            <td>Simulated <span className="chain-muted">{report.exact ? `all ${report.paths} possible paths` : `${report.paths} drawn paths`}</span></td>
            <td>{grouped(report.mean)}{!report.exact && ` ± ${grouped(report.halfWidth)} (${grouped(100 * report.confidence)} %)`}</td>
          </tr>
          {report.gapPercent !== null && <tr><td>Difference</td><td>{grouped(report.gapPercent)} %</td></tr>}
        </tbody>
      </table>
      {report.missed > 1e-6 * Math.max(1, Math.abs(report.mean)) && (
        <p className="chain-warning" role="status">Some paths could not start a stage from the level they had. Raise the price of such a level or the iterations, or switch load shedding on.</p>
      )}
      <Chart option={convergence} label="Lower bound and sampled cost by iteration" />
      {report.storages.length > 0 && (
        <table className="chain-table">
          <thead><tr><th>Mean over time</th><th>Value</th><th>Lowest to highest path</th><th>Level</th><th>10 % to 90 % of paths</th><th /></tr></thead>
          <tbody>
            {report.storages.map((s) => (
              <tr key={s.name}>
                <td><strong>{s.name}</strong>{s.reason && <><br /><span className="chain-muted">No plan: {s.reason}</span></>}</td>
                <td>{grouped(s.value)} <span className="chain-muted">{currency}/{s.unit}</span></td><td>{grouped(s.valueLow)} to {grouped(s.valueHigh)}</td>
                <td>{grouped(s.level)} <span className="chain-muted">{s.unit}</span></td><td>{grouped(s.levelP10)} to {grouped(s.levelP90)}</td>
                <td className="chain-row-actions"><button type="button" className="ghost-button sm" aria-label={`Show SDDP of ${s.name} over time`} onClick={() => onShow(s.name)}>Over time</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

/** One storage: value and level over time, and the future cost at a chosen point. */
export function SddpStorage({ points, currency }: { points: SddpPoints; currency: string }) {
  const [at, setAt] = React.useState(0);
  const x = React.useMemo(() => points.times.map(day), [points]);
  const value = React.useMemo(() => lines(x, [
    { label: 'Mean value', color: '#2563eb', values: points.value }, { label: 'Lowest path', color: '#0891b2', values: points.valueLow }, { label: 'Highest path', color: '#dc2626', values: points.valueHigh },
  ], `${currency}/${points.unit}`), [x, points, currency]);
  const level = React.useMemo(() => lines(x, [
    { label: 'Mean level', color: '#2563eb', values: points.level }, { label: '10 % of paths below', color: '#d97706', values: points.levelP10 }, { label: '90 % of paths below', color: '#0f766e', values: points.levelP90 },
    { label: 'Lowest', color: '#dc2626', values: points.levelLow }, { label: 'Highest', color: '#7c3aed', values: points.levelHigh },
  ], points.unit), [x, points]);
  const curve = points.curves[Math.min(at, points.curves.length - 1)];
  const cost = React.useMemo(() => curve && futureCost(curve.points, points.unit, currency), [curve, points.unit, currency]);
  return (
    <>
      <p className="chain-note">{points.name}: value of one more {points.unit}</p>
      <Chart option={value} label={`Value of water of ${points.name} by SDDP over time`} />
      <p className="chain-note">{points.name}: level over the simulated paths</p>
      <Chart option={level} label={`Level of ${points.name} by SDDP over time`} />
      {curve && cost && (
        <>
          <label className="chain-row">
            <span>Future cost at the end of a stage</span>
            <select aria-label={`Point in time of the future cost of ${points.name}`} value={at} onChange={(e) => setAt(Number(e.target.value))}>
              {points.curves.map((c, i) => <option key={c.time} value={i}>{day(c.time)}</option>)}
            </select>
          </label>
          <p className="chain-note">The other storages are at their mean level here. The slope is the value of one more {points.unit}: {grouped(curve.points[0].value)} {currency} when empty.</p>
          <Chart option={cost} label={`Future cost of ${points.name} by level`} />
        </>
      )}
    </>
  );
}
