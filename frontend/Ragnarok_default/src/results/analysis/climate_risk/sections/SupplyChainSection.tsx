/**
 * Physical Risk — Supply chain sub-tab.
 *
 * Ported from the standalone climaterisk app's Supply-chain tab: propagates
 * the portfolio's direct climate damage through a Multi-Regional
 * Input-Output table (Leontief model) to estimate indirect losses rippling
 * across economic sectors. Submits a 'supply-chain' analysis run, polls it
 * to completion (queued -> running -> done), and renders KPIs + a by-sector
 * table + bar chart. A run CLIMADA cannot do shows its reason and no numbers.
 *
 * Persistence: last result survives sub-tab switches via a module-level
 * cache (rehydrated on mount); `aliveRef` guards every async `setState`
 * against a mid-flight unmount or poll after navigating away.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useToast } from 'app/components/Toast';
import { RiskBarChart } from '../RiskBarChart';
import { RUN_POLLING } from 'app/constants';
import { PhysicalRiskSectionProps, resultSymbol } from 'results/analysis/climate_risk/logic/types';
import { FullPortfolio, ScenarioConfig, saveFullSession } from 'results/analysis/climate_risk/logic/configViews';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { AnalysisRun, SupplyChainResult, formatMoney, pollAnalysisRun, submitAnalysisRun } from 'results/analysis/climate_risk/logic/financeViews';

interface SectionCache {
  sessionId: string;
  run: AnalysisRun<SupplyChainResult> | null;
}
let cache: SectionCache | null = null;

export function SupplyChainSection({ portfolio, onPortfolioChange, currencySymbol }: PhysicalRiskSectionProps) {
  const { showToast } = useToast();
  const sessionId = portfolio?.sessionId ?? null;

  const [run, setRun] = useState<AnalysisRun<SupplyChainResult> | null>(
    cache && sessionId && cache.sessionId === sessionId ? cache.run : null,
  );
  const [submitting, setSubmitting] = useState(false);
  const pollTimer = useRef<number | null>(null);
  const aliveRef = useRef(true);

  // Reset (not just set-once) on every mount so React StrictMode's dev
  // double-mount, or a real remount, doesn't leave this permanently `false`
  // from the first mount's cleanup — which would silently suppress every
  // async setState/toast below.
  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      if (pollTimer.current) window.clearTimeout(pollTimer.current);
    };
  }, []);

  const persist = useCallback((next: AnalysisRun<SupplyChainResult> | null) => {
    if (!sessionId) return;
    cache = { sessionId, run: next };
  }, [sessionId]);

  const poll = useCallback((sid: string, runId: string) => {
    const step = () => {
      void pollAnalysisRun<SupplyChainResult>(sid, runId)
        .then((r) => {
          if (!aliveRef.current) return;
          setRun(r);
          persist(r);
          if (r.status === 'queued' || r.status === 'running') {
            pollTimer.current = window.setTimeout(step, RUN_POLLING.runningDelayMs);
          } else if (r.status === 'error') {
            showToast(r.error ?? 'Supply-chain run failed', 'error');
          }
        })
        .catch((err) => {
          if (!aliveRef.current) return;
          showToast(err instanceof Error ? err.message : 'Failed to poll the run', 'error');
          // Don't leave the run stuck on queued/running forever (which would
          // permanently disable the submit button) — mark it errored so the
          // user can retry.
          setRun((prev) => {
            const next: AnalysisRun<SupplyChainResult> | null = prev
              ? { ...prev, status: 'error', error: 'Failed to poll the run' }
              : prev;
            if (next) persist(next);
            return next;
          });
        });
    };
    pollTimer.current = window.setTimeout(step, RUN_POLLING.initialDelayMs);
  }, [showToast, persist]);

  // Rehydrate when the session id changes (e.g. a fresh portfolio was seeded).
  // If the rehydrated run is still queued/running, resume polling it — otherwise
  // a run left in flight when this section unmounted is stuck on "Running…"
  // forever, since nothing else restarts the poll loop.
  useEffect(() => {
    if (!sessionId) { setRun(null); return; }
    if (!cache || cache.sessionId !== sessionId) {
      cache = { sessionId, run: null };
      setRun(null);
      return;
    }
    setRun(cache.run);
    if (cache.run && (cache.run.status === 'queued' || cache.run.status === 'running')) {
      poll(sessionId, cache.run.id);
    }
  }, [sessionId, poll]);

  const doRun = useCallback(async () => {
    if (!portfolio) { showToast('Load the fleet on the Assets tab first', 'error'); return; }
    if (pollTimer.current) window.clearTimeout(pollTimer.current);
    setSubmitting(true);
    try {
      await saveFullSession(portfolio.sessionId, portfolio as FullPortfolio); // the inputs above are the portfolio's
      const queued = await submitAnalysisRun<SupplyChainResult>(portfolio.sessionId, { kind: 'supply-chain' });
      if (!aliveRef.current) return;
      setRun(queued);
      persist(queued);
      poll(portfolio.sessionId, queued.id);
    } catch (err) {
      if (aliveRef.current) showToast(err instanceof Error ? err.message : 'Failed to submit the run', 'error');
    } finally {
      if (aliveRef.current) setSubmitting(false);
    }
  }, [portfolio, poll, showToast, persist]);

  const scenario = (portfolio as FullPortfolio | null)?.scenario;
  const patchScenario = (patch: Partial<ScenarioConfig>) => {
    if (!portfolio) return;
    onPortfolioChange({ ...portfolio, scenario: { ...scenario, ...patch } } as FullPortfolio);
  };
  const saveInputs = () => {
    if (!portfolio) return;
    void saveFullSession(portfolio.sessionId, portfolio as FullPortfolio)
      .catch((err) => showToast(err instanceof Error ? err.message : 'Failed to save the inputs', 'error'));
  };

  const running = run?.status === 'queued' || run?.status === 'running';
  const out = run?.status === 'done' ? run.result ?? null : null;
  const money = (v: number) => formatMoney(v, resultSymbol(out, portfolio, currencySymbol));
  const unit = out ? out.unit ?? `${out.currency} per year` : '';
  const partPlaced = out?.directPropagated != null && Math.abs(out.totalDirect - out.directPropagated) > 1e-6 * out.totalDirect;

  return (
    <div className="pane">
      <div className="pane-header">
        <div>
          <h2>Supply chain</h2>
          <p className="chart-card p">
            Output lost in other sectors and countries because of the expected yearly damage to
            the assets, from a Multi-Regional Input-Output (MRIOT) table.
          </p>
        </div>
        <button
          className="tb-btn tb-btn--primary"
          onClick={() => void doRun()}
          disabled={submitting || running || !portfolio || portfolio.assets.length === 0}
        >
          {running ? 'Running…' : submitting ? 'Submitting…' : 'Run supply-chain'}
        </button>
      </div>

      {!portfolio && (
        <div className="analytics-empty">
          <h3>No portfolio loaded</h3>
          <p>Load the fleet on the Assets tab first.</p>
        </div>
      )}

      {portfolio && (
        <div className="chart-card" style={{ marginBottom: 16 }} onBlur={saveInputs}>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Country of the suppliers (ISO3)</label>
            <input
              aria-label="Country of the suppliers (ISO3)" value={scenario?.supplierCountry ?? ''} placeholder="needed"
              onChange={(e) => patchScenario({ supplierCountry: e.target.value.trim().toUpperCase() || null })}
            />
            <p className="sg-setting-hint">For every asset without a country of its own on the Assets tab. The yearly damage is taken as lost final demand there, in the sector of the asset.</p>
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Input-output table</label>
            <select aria-label="Input-output table" value={scenario?.mriotType ?? ''} onChange={(e) => patchScenario({ mriotType: e.target.value || null })}>
              <option value="">Choose…</option>
              {['WIOD16', 'OECD23', 'EXIOBASE3'].map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Year of the table</label>
            <NumberDraftInput
              className="sg-number-input" integer aria-label="Year of the table" placeholder="needed"
              value={scenario?.mriotYear} onCommit={(mriotYear) => patchScenario({ mriotYear })}
            />
          </div>
        </div>
      )}

      {run?.status === 'error' && <p className="sg-error-text">{run.error ?? 'Run failed'}</p>}

      {out && (
        <div className="chart-card chart-card-wide">
          <div className="chart-card-header">
            <div>
              <h3>Indirect loss per year</h3>
              <p>{out.mriot}. All losses in {unit}.</p>
            </div>
          </div>
          <div className="econ-kpi-row">
            <div className="econ-kpi">
              <div className="econ-kpi-label">Direct loss per year</div>
              <div className="econ-kpi-value">{money(out.totalDirect)}</div>
            </div>
            {partPlaced && (
              <div className="econ-kpi">
                <div className="econ-kpi-label">Of it, placed in the table</div>
                <div className="econ-kpi-value">{money(out.directPropagated ?? 0)}</div>
              </div>
            )}
            <div className="econ-kpi">
              <div className="econ-kpi-label">Indirect loss per year</div>
              <div className="econ-kpi-value">{money(out.totalIndirect)}</div>
            </div>
            <div className="econ-kpi">
              <div className="econ-kpi-label">Indirect / direct</div>
              <div className="econ-kpi-value">{out.amplification != null ? `${out.amplification.toFixed(2)}x` : '—'}</div>
            </div>
          </div>
          {out.bySector.length > 0 && (
            <div className="econ-body">
              <div className="econ-table-col" style={{ flex: '1 1 320px' }}>
                <p className="econ-section-label">Indirect loss by sector, {unit}</p>
                <RiskBarChart data={out.bySector.map((s) => ({ name: s.sector, value: s.indirect }))} formatValue={money} />
              </div>
              <div className="econ-table-col" style={{ flex: '1 1 320px' }}>
                <p className="econ-section-label">By sector</p>
                <div className="table-wrap rows-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Sector</th>
                        <th>Indirect loss ({unit})</th>
                        <th>Share of total indirect</th>
                      </tr>
                    </thead>
                    <tbody>
                      {out.bySector.map((s) => (
                        <tr key={s.sector}>
                          <td>{s.sector}</td>
                          <td>{money(s.indirect)}</td>
                          <td>{out.totalIndirect > 0 ? `${((s.indirect / out.totalIndirect) * 100).toFixed(1)}%` : '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}
          {out.detail && <p className="sg-setting-hint">{out.detail}</p>}
        </div>
      )}

      {!run && portfolio && (
        <div className="analytics-empty">
          <h3>No run yet</h3>
          <p>Click "Run supply-chain" to propagate direct damage through the I/O table.</p>
        </div>
      )}
    </div>
  );
}
