/**
 * Portfolio builder — pick sites (or, at the region level, regions), set weights or optimise, read the metrics.
 *
 * At the region level the portfolio is over region series (weights per region; with one
 * series per region and technology, region caps limit a region's total across technologies).
 * Nothing here touches the model.
 *
 * Every number comes from the backend (`/metrics`, `/optimise`): mean CF, CV,
 * P10/P50/P90 (exceedance), low-output share, worst-N-hours loss, ramp
 * statistics, coincident-low probability per pair, ramp correlation. The
 * combined output duration curve and the risk/return plot are interactive
 * (hover, legend toggle, zoom).
 */
import { usePersistedState } from 'app/hooks/usePersistedState';
import React, { useEffect, useMemo, useState } from 'react';
import {
  MetricsResponse,
  OptimiseResponse,
  Level,
  ScreenParams,
  fetchMetrics,
  fetchOptimise,
} from 'component/renewables/siting/screening/api';
import type { ChartTheme } from 'app/charts/theme';
import {
  buildDurationOption,
  ScreeningUnit,
  buildFrontierOption,
  equalWeights,
  fmt,
  fmtPct,
  parseRegionCaps,
} from 'component/renewables/siting/screening/logic/screening';
import { useAsync } from 'app/hooks/useAsync';
import { useDebouncedValue } from 'app/hooks/useDebouncedValue';
import { ChartPanel } from './ChartPanel';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { useNumberOverride, useNumberSetting } from 'app/hooks/useNumberSetting';
import { readModuleConfig } from 'app/project_settings/logic/moduleConfigs';

interface Props {
  /** Window / clock part of the analysis params; the sites are the portfolio. */
  params: Omit<ScreenParams, 'sites'>;
  sites: ScreeningUnit[];
  /** `region`: the units are regions. */
  level: Level;
  selected: string[];
  siteColors: Record<string, string>;
  theme: ChartTheme;
}

export function PortfolioPanel({ params, sites, level, selected, siteColors, theme }: Props) {
  const regionLevel = level === 'region';
  const noun = regionLevel ? 'region' : 'site';
  const [weights, setWeights] = usePersistedState<Record<string, number>>('ui:screening:portfolio:weights', {});
  const setting = readModuleConfig('sitingScreeningConfig');
  const [lowThreshold, lowThresholdField] = useNumberOverride('ui:screening:portfolio:low-threshold', setting.lowThreshold);
  const [worstN, worstNField] = useNumberOverride('ui:screening:portfolio:worst-n', setting.worstN);
  const [objective, setObjective] = usePersistedState<'min_variance' | 'max_mean'>('ui:screening:portfolio:objective', 'min_variance');
  const [targetMean, setTargetMean] = usePersistedState('ui:screening:portfolio:target-mean', '');
  const [stdCap, setStdCap] = usePersistedState('ui:screening:portfolio:std-cap', '');
  const [maxWeight, maxWeightField] = useNumberSetting('ui:screening:portfolio:max-weight', 1);
  const [regionText, setRegionText] = usePersistedState('ui:screening:portfolio:region-text', '');
  const [optimising, setOptimising] = useState(false);
  const [optError, setOptError] = useState<string | null>(null);
  const [optimised, setOptimised] = useState<OptimiseResponse | null>(null);

  // Keep the weight map aligned with the selection: new sites start at an equal share.
  useEffect(() => {
    setWeights((prev) => {
      const next: Record<string, number> = {};
      for (const s of selected) next[s] = s in prev ? prev[s] : 1 / Math.max(1, selected.length);
      return next;
    });
    setOptimised(null);
  }, [selected, setWeights]);

  const positive = useMemo(() => Object.fromEntries(Object.entries(weights).filter(([k, w]) => selected.includes(k) && w > 0)), [weights, selected]);
  const debouncedWeights = useDebouncedValue(positive, 350);
  const settings = useMemo(() => ({ lowThreshold, worstN }), [lowThreshold, worstN]);
  const key = selected.length > 0 && Object.keys(debouncedWeights).length > 0
    ? JSON.stringify({ params, w: debouncedWeights, settings })
    : null;
  const metrics = useAsync<MetricsResponse>(key, () => fetchMetrics({ ...params, sites: Object.keys(debouncedWeights) }, debouncedWeights, settings));

  const byName = useMemo(() => new Map(sites.map((s) => [s.name, s] as const)), [sites]);
  const durationOption = useMemo(
    () => (metrics.data ? buildDurationOption(metrics.data.durationCurve, siteColors, theme) : null),
    [metrics.data, siteColors, theme],
  );
  const frontierOption = useMemo(() => {
    if (!optimised) return null;
    const per = (metrics.data?.perSite ?? optimised.metrics.perSite).map((s) => ({ site: s.site, meanCf: s.meanCf, std: s.std }));
    return buildFrontierOption(optimised, per, siteColors, theme);
  }, [optimised, metrics.data, siteColors, theme]);

  const runOptimise = async () => {
    setOptError(null);
    let regionCaps: Record<string, number> | undefined;
    try {
      regionCaps = parseRegionCaps(regionText);
    } catch (e) {
      setOptError(e instanceof Error ? e.message : String(e));
      return;
    }
    const std = Number(stdCap);
    const target = Number(targetMean);
    if (objective === 'max_mean' && !(std > 0)) {
      setOptError('Give a standard-deviation cap above zero (CF units, for example 0.15).');
      return;
    }
    setOptimising(true);
    try {
      const res = await fetchOptimise(
        { ...params, sites: selected },
        {
          objective,
          targetMeanCf: objective === 'min_variance' && targetMean.trim() && Number.isFinite(target) ? target : undefined,
          varianceCap: objective === 'max_mean' ? std * std : undefined,
          maxWeight,
          regionCaps,
        },
        settings,
      );
      setOptimised(res);
      setWeights(Object.fromEntries(selected.map((s) => [s, res.weights[s] ?? 0])));
    } catch (e) {
      setOptError(e instanceof Error ? e.message : String(e));
    } finally {
      setOptimising(false);
    }
  };

  const total = selected.reduce((a, s) => a + Math.max(0, weights[s] ?? 0), 0);
  const p = metrics.data?.portfolio;

  return (
    <div className="scr-card">
      <div className="scr-card-head">
        <h3>{regionLevel ? 'Region portfolio' : 'Portfolio'}</h3>
      </div>
      {selected.length === 0 ? (
        <p className="scr-hint">Tick {noun}s in the table above to build a portfolio.</p>
      ) : (
        <>
          <div className="scr-field-row">
            <button className="tb-btn" onClick={() => { setWeights(equalWeights(selected)); setOptimised(null); }}>Equal weights</button>
            <span className="scr-hint">Weights are scaled to sum 1 (now {total.toFixed(2)}).</span>
          </div>
          <div className="scr-table-scroll">
            <table className="data-table">
              <thead>
                <tr><th>{regionLevel ? 'Region' : 'Site'}</th><th>Technology</th><th>{regionLevel ? 'Region label' : 'Region'}</th><th>Mean CF</th><th>Weight</th></tr>
              </thead>
              <tbody>
                {selected.map((s) => (
                  <tr key={s}>
                    <td>{s}</td>
                    <td>{byName.get(s)?.technology}</td>
                    <td>{byName.get(s)?.region || ''}</td>
                    <td className="scr-num">{fmtPct(byName.get(s)?.meanCf ?? null)}</td>
                    <td>
                      <NumberDraftInput
                        className="scr-input scr-input--short" min={0} step={0.05} aria-label={`Weight of ${s}`}
                        value={Number.isFinite(weights[s]) ? Number((weights[s] ?? 0).toFixed(4)) : null}
                        whenEmpty={0}
                        onCommit={(v) => {
                          const { [s]: _previous, ...others } = weights;
                          setWeights(v === null ? others : { ...others, [s]: v });
                          setOptimised(null);
                        }}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="scr-field-row">
            <div className="scr-field">
              <span className="scr-label">Optimise</span>
              <select className="sg-setting-select" aria-label="Objective" value={objective} onChange={(e) => setObjective(e.target.value as 'min_variance' | 'max_mean')}>
                <option value="min_variance">Minimum variance</option>
                <option value="max_mean">Maximum mean CF</option>
              </select>
            </div>
            {objective === 'min_variance' ? (
              <div className="scr-field">
                <span className="scr-label">Mean CF at least</span>
                <input className="scr-input scr-input--short" aria-label="Target mean CF" placeholder="none" value={targetMean} onChange={(e) => setTargetMean(e.target.value)} />
              </div>
            ) : (
              <div className="scr-field">
                <span className="scr-label">Std of CF at most</span>
                <input className="scr-input scr-input--short" aria-label="Std cap" placeholder="0.15" value={stdCap} onChange={(e) => setStdCap(e.target.value)} />
              </div>
            )}
            <div className="scr-field">
              <span className="scr-label">Max weight per {noun}</span>
              <NumberDraftInput className="scr-input scr-input--short" min={0} max={1} step={0.05} aria-label="Max weight" {...maxWeightField} />
            </div>
            <div className="scr-field">
              <span className="scr-label">Region caps (region:share){regionLevel ? ', total over its technologies' : ''}</span>
              <input className="scr-input" aria-label="Region caps" placeholder="north:0.5, south:0.6" value={regionText} onChange={(e) => setRegionText(e.target.value)} />
            </div>
            <button className="tb-btn" disabled={selected.length < 2 || optimising} onClick={runOptimise}>{optimising ? 'Optimising...' : 'Optimise'}</button>
          </div>
          {optError && <p className="scr-error">{optError}</p>}
          {optimised && <p className="scr-ok">Optimised: mean CF {fmt(optimised.meanCf, 3)}, std {fmt(optimised.std, 3)}. Weights applied above.</p>}

          <div className="scr-field-row">
            <div className="scr-field">
              <span className="scr-label">Low output below CF</span>
              <NumberDraftInput className="scr-input scr-input--short" min={0} max={1} step={0.01} aria-label="Low threshold" {...lowThresholdField} />
            </div>
            <div className="scr-field">
              <span className="scr-label">Worst N hours</span>
              <NumberDraftInput className="scr-input scr-input--short" min={1} step={10} integer aria-label="Worst N" {...worstNField} />
            </div>
          </div>

          {metrics.error && <p className="scr-error">{metrics.error}</p>}
          {metrics.loading && !metrics.data && <p className="scr-hint">Computing metrics...</p>}
          {metrics.data && p && (
            <>
              <div className="scr-table-scroll">
                <table className="data-table" data-testid="metrics-table">
                  <thead>
                    <tr>
                      <th>Series</th><th>Mean CF</th><th>CV</th><th>P10</th><th>P50</th><th>P90</th>
                      <th>Low-output share</th><th>Worst {metrics.data.worstN} h loss</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr className="scr-row-focus">
                      <td><strong>Portfolio</strong></td>
                      <td className="scr-num">{fmt(p.meanCf, 3)}</td><td className="scr-num">{fmt(p.cv, 3)}</td>
                      <td className="scr-num">{fmt(p.p10, 3)}</td><td className="scr-num">{fmt(p.p50, 3)}</td><td className="scr-num">{fmt(p.p90, 3)}</td>
                      <td className="scr-num">{fmtPct(p.lowOutputShare)}</td><td className="scr-num">{fmtPct(p.worstNLossFrac)}</td>
                    </tr>
                    {metrics.data.perSite.map((s) => (
                      <tr key={s.site}>
                        <td>{s.site} ({fmtPct(s.weight, 0)})</td>
                        <td className="scr-num">{fmt(s.meanCf, 3)}</td><td className="scr-num">{fmt(s.cv, 3)}</td>
                        <td className="scr-num">{fmt(s.p10, 3)}</td><td className="scr-num">{fmt(s.p50, 3)}</td><td className="scr-num">{fmt(s.p90, 3)}</td>
                        <td className="scr-num">{fmtPct(s.lowOutputShare)}</td><td className="scr-num">{fmtPct(s.worstNLossFrac)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="scr-hint">
                P90 is the output exceeded in 90% of the hours. Std {fmt(p.std, 3)}; diversification ratio {fmt(p.diversificationRatio, 2)};
                ramp std {fmt(p.rampStd, 3)} per step, largest ramp {fmt(p.maxRamp, 3)}; {metrics.data.nObs.toLocaleString()} observations.
              </p>
              <PairTable metrics={metrics.data} />
            </>
          )}
          <div className="scr-grid-2">
            <ChartPanel option={durationOption} loading={metrics.loading} error={null} emptyText="Select sites and weights to see the duration curve." label="Combined output duration curve" />
            <ChartPanel option={frontierOption} emptyText="Run Optimise to see the risk / return frontier." label="Risk and return" />
          </div>
        </>
      )}
    </div>
  );
}

function PairTable({ metrics }: { metrics: MetricsResponse }) {
  const rows = useMemo(() => {
    const out: Array<{ a: string; b: string; both: number; indep: number; ramp: number | null }> = [];
    const { sites, matrix, independent } = metrics.coincidentLow;
    for (let i = 0; i < sites.length; i++) {
      for (let j = i + 1; j < sites.length; j++) {
        const rampIdx = [metrics.rampCorrelation.sites.indexOf(sites[i]), metrics.rampCorrelation.sites.indexOf(sites[j])];
        out.push({
          a: sites[i], b: sites[j], both: matrix[i][j] ?? 0, indep: independent[i][j] ?? 0,
          ramp: metrics.rampCorrelation.matrix[rampIdx[0]]?.[rampIdx[1]] ?? null,
        });
      }
    }
    return out;
  }, [metrics]);
  if (rows.length === 0) return null;
  return (
    <div className="scr-table-scroll">
      <table className="data-table" data-testid="pair-table">
        <thead>
          <tr><th>Pair</th><th>Both low</th><th>If independent</th><th>Ramp correlation</th></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.a}|${r.b}`}>
              <td>{r.a} / {r.b}</td>
              <td className="scr-num">{fmtPct(r.both, 2)}</td><td className="scr-num">{fmtPct(r.indep, 2)}</td><td className="scr-num">{fmt(r.ramp, 2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
