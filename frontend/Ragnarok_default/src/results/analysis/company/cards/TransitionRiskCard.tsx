/**
 * TransitionRiskCard (R2) - how a rising carbon price erodes each company.
 *
 * Enter a forward carbon-price trajectory (base price, base year, horizon; escalation, demand and
 * fuel growth are 0 unless entered) and a stranding threshold; the server (`GET /api/runs/{name}/analysis/transition-risk`)
 * reprices each company's P&L statement year by year and returns the net-margin path, the first
 * stranded year and the cumulative margin-at-risk. Dispatch and revenue are held at the solved
 * outcome - this isolates the carbon-cost burden. The card holds the inputs and plots the answer.
 */
import React from 'react';
import { CompanyStatementResult } from 'app/types';
import { CompanyRisk, fetchRunAnalysis, TransitionRiskQuery } from 'results/results/analytics/api/resultsDerived';
import { headOf } from 'app/project_settings/logic/limits';
import { useAsync } from 'app/hooks/useAsync';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { NumberDraftInput } from 'app/components/NumberDraftInput';

interface Props {
  /** The P&L statement: currency and the run's own carbon price (default for the base price). */
  data: CompanyStatementResult;
  runName?: string | null;
  /** Pathway investment period; null = the whole horizon. */
  period?: number | null;
  /** Card id; scopes the saved scenario inputs to this card. */
  instanceId?: string;
}

type Params = { [K in keyof TransitionRiskQuery]: number | null };

/** What an empty field stands for; null = it has to be given. */
const UNSET: Params = {
  baseYear: null,
  years: null,
  basePrice: null,
  escalationPct: 0,
  strandedThreshold: 0,
  demandGrowthPct: 0,
  fuelGrowthPct: 0,
};


/** Wait this long after the last edit before asking the server (inputs fire per keystroke). */
const EDIT_DEBOUNCE_MS = 300;

/** The inputs without which nothing is calculated. */
const NEEDED: [keyof TransitionRiskQuery, string][] = [['basePrice', 'base price'], ['years', 'horizon'], ['baseYear', 'base year']];

const PALETTE = ['#4e79a7', '#e15759', '#59a14f', '#edc948', '#b07aa1', '#f28e2b', '#76b7b2', '#ff9da7'];
const money = (v: number, cur: string) => `${v < 0 ? '−' : ''}${cur}${Math.abs(Math.round(v)).toLocaleString()}`;

export function TransitionRiskCard({ data, runName, period = null, instanceId = 'default' }: Props) {
  const cur = data.currency || '';
  // The carbon price of the run itself, where it had one, is the base price until another is entered.
  const start: Params = { ...UNSET, basePrice: data.carbonPrice || null };
  const [params, setParams] = usePersistedState<Params>(`ui:card:transition-risk:${instanceId}:params`, UNSET);
  const set = (patch: Partial<Params>) => setParams((p) => ({ ...p, ...patch }));

  const [asked, setAsked] = React.useState(params);
  React.useEffect(() => {
    const t = window.setTimeout(() => setAsked(params), EDIT_DEBOUNCE_MS);
    return () => window.clearTimeout(t);
  }, [params]);

  const inUse = Object.fromEntries((Object.keys(start) as (keyof TransitionRiskQuery)[]).map((k) => [k, asked[k] ?? start[k]])) as unknown as Params;
  const lacking = NEEDED.filter(([k]) => inUse[k] == null).map(([, name]) => name);

  const { data: result, loading, error } = useAsync(
    runName && lacking.length === 0 ? `${runName}|transition-risk|${period ?? ''}|${JSON.stringify(inUse)}` : null,
    () => fetchRunAnalysis(runName as string, 'transition-risk', { period, ...inUse }),
  );
  const summary = result?.summary;
  const { shown, note } = headOf(result?.companies ?? [], 'limitChartSeries', 'companies');

  return (
    <div className="econ-card">
      {/* Trajectory controls */}
      <div className="tr-controls">
        <label>Base price {cur}
          <NumberDraftInput step={5} value={params.basePrice} whenEmpty={start.basePrice} {...(start.basePrice == null ? { placeholder: 'needed' } : {})}
            onCommit={(basePrice) => set({ basePrice })} />
        </label>
        <label>Escalation %/yr
          <NumberDraftInput step={1} value={params.escalationPct} whenEmpty={start.escalationPct}
            onCommit={(escalationPct) => set({ escalationPct })} />
        </label>
        <label>Horizon (yr)
          <NumberDraftInput min={1} step={1} integer value={params.years} placeholder="needed"
            onCommit={(years) => set({ years })} />
        </label>
        <label>Base year
          <NumberDraftInput step={1} integer value={params.baseYear} placeholder="needed"
            onCommit={(baseYear) => set({ baseYear })} />
        </label>
        <label>Demand %/yr
          <NumberDraftInput step={1} value={params.demandGrowthPct} whenEmpty={start.demandGrowthPct}
            onCommit={(demandGrowthPct) => set({ demandGrowthPct })} />
        </label>
        <label>Fuel price %/yr
          <NumberDraftInput step={1} value={params.fuelGrowthPct} whenEmpty={start.fuelGrowthPct}
            onCommit={(fuelGrowthPct) => set({ fuelGrowthPct })} />
        </label>
        <label>Stranded ≤ {cur}
          <NumberDraftInput step={1000} value={params.strandedThreshold} whenEmpty={start.strandedThreshold}
            onCommit={(strandedThreshold) => set({ strandedThreshold })} />
        </label>
      </div>

      {!runName && <p className="dashboard-cell-missing">Transition risk needs a stored run.</p>}
      {runName && lacking.length > 0 && <p className="dashboard-cell-missing">Not given: {lacking.join(', ')}. Enter it above.</p>}
      {error && <p className="dashboard-cell-missing" role="alert">Could not load the transition risk: {error}</p>}
      {runName && lacking.length === 0 && !result && !error && <p className="dashboard-cell-missing" aria-busy="true">Loading transition risk…</p>}
      {lacking.length === 0 && result && summary && (
        <div aria-busy={loading}>
          <div className="econ-kpi-row">
            <div className="econ-kpi">
              <div className="econ-kpi-label">Companies at risk</div>
              <div className={`econ-kpi-value${summary.strandedCount > 0 ? ' econ-negative' : ''}`}>{summary.strandedCount} / {summary.companyCount}</div>
              <div className="econ-kpi-unit">net margin ≤ {money(result.strandedThreshold, cur)} within horizon</div>
            </div>
            <div className="econ-kpi">
              <div className="econ-kpi-label">Earliest stranding</div>
              <div className="econ-kpi-value">{summary.earliestStrandedYear ?? '—'}</div>
              <div className="econ-kpi-unit">first year any owner turns loss-making</div>
            </div>
            <div className="econ-kpi">
              <div className="econ-kpi-label">Total margin at risk</div>
              <div className="econ-kpi-value econ-negative">{money(summary.totalMarginAtRisk, cur)}</div>
              <div className="econ-kpi-unit">cumulative erosion vs {result.baseYear} over {result.trajectory.length - 1} yr</div>
            </div>
            <div className="econ-kpi">
              <div className="econ-kpi-label">Carbon price {result.trajectory[0].year}→{result.trajectory[result.trajectory.length - 1].year}</div>
              <div className="econ-kpi-value">{cur}{Math.round(result.trajectory[0].price)}→{Math.round(result.trajectory[result.trajectory.length - 1].price)}</div>
              <div className="econ-kpi-unit">/tCO₂ at {inUse.escalationPct}%/yr</div>
            </div>
          </div>

          <MarginChart companies={shown} baseline={result.strandedThreshold} currency={cur} />
          {note && <p className="econ-note">{note}</p>}

          <div className="econ-table-wrap">
            <table className="econ-table">
              <thead>
                <tr>
                  <th>Company</th>
                  <th className="num">Emissions (t)</th>
                  <th className="num">Net margin {result.baseYear}</th>
                  <th className="num">Stranded year</th>
                  <th className="num">Margin at risk</th>
                </tr>
              </thead>
              <tbody>
                {result.companies.map((c, i) => (
                  <tr key={c.company}>
                    <td>
                      <span className="tr-swatch" style={{ background: i < PALETTE.length ? PALETTE[i] : 'var(--muted)' }} />
                      {c.company}
                    </td>
                    <td className="num">{Math.round(c.emissionsTonnes).toLocaleString()}</td>
                    <td className={`num${c.baseNetMargin >= 0 ? '' : ' econ-negative'}`}>{money(c.baseNetMargin, cur)}</td>
                    <td className={`num${c.strandedYear !== null ? ' econ-negative' : ''}`}>{c.strandedYear ?? 'never'}</td>
                    <td className="num econ-negative">{c.marginErosion > 0 ? money(c.marginErosion, cur) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <p className="econ-footnote">
        Dispatch held at the solved outcome; the carbon price rises along the trajectory, and
        (optionally) demand and fuel prices escalate — scaling the volume-linked revenue, fuel and
        emissions while capex/interest stay fixed. A company is stranded the first year its net
        margin falls to/below the threshold.
      </p>
    </div>
  );
}

function MarginChart({ companies, baseline, currency }: { companies: CompanyRisk[]; baseline: number; currency: string }) {
  const W = 480, H = 220, pad = { l: 56, r: 12, t: 12, b: 26 };
  const plotW = W - pad.l - pad.r, plotH = H - pad.t - pad.b;
  if (companies.length === 0 || companies[0].byYear.length === 0) return null;

  const years = companies[0].byYear.map((p) => p.year);
  const xMin = years[0], xMax = years[years.length - 1];
  const allMargins = companies.flatMap((c) => c.byYear.map((p) => p.netMargin)).concat([baseline, 0]);
  const yMin = Math.min(...allMargins), yMax = Math.max(...allMargins);
  const sx = (yr: number) => pad.l + ((yr - xMin) / (xMax - xMin || 1)) * plotW;
  const sy = (v: number) => pad.t + plotH - ((v - yMin) / (yMax - yMin || 1)) * plotH;

  return (
    <div style={{ overflowX: 'auto' }}>
      <svg viewBox={`0 0 ${W} ${H}`} className="tr-chart" role="img" aria-label="Net margin trajectory by company">
        {/* baseline (stranding threshold) */}
        <line x1={pad.l} y1={sy(baseline)} x2={W - pad.r} y2={sy(baseline)} className="tr-threshold" />
        <text x={pad.l} y={sy(baseline) - 3} className="tr-axis-label">stranded ≤ {currency}{Math.round(baseline)}</text>
        {/* axes */}
        <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + plotH} className="tr-axis" />
        <line x1={pad.l} y1={pad.t + plotH} x2={W - pad.r} y2={pad.t + plotH} className="tr-axis" />
        <text x={pad.l} y={pad.t + plotH + 18} className="tr-axis-label" textAnchor="middle">{xMin}</text>
        <text x={W - pad.r} y={pad.t + plotH + 18} className="tr-axis-label" textAnchor="end">{xMax}</text>
        <text x={4} y={pad.t + 8} className="tr-axis-label">{currency}/yr net</text>
        {/* one line per company */}
        {companies.map((c, i) => (
          <g key={c.company}>
            <polyline
              className="tr-line"
              stroke={PALETTE[i % PALETTE.length]}
              points={c.byYear.map((p) => `${sx(p.year).toFixed(1)},${sy(p.netMargin).toFixed(1)}`).join(' ')}
            />
            {c.strandedYear !== null && (
              <circle cx={sx(c.strandedYear)} cy={sy(baseline)} r={3.5} fill={PALETTE[i % PALETTE.length]} />
            )}
          </g>
        ))}
      </svg>
    </div>
  );
}
