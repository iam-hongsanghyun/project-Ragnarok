/**
 * Engine — what runs the project: PyPSA (cost optimisation) or mago (agent-based power market).
 *
 * The market mago runs is kept in the project as two sheets. Choosing mago writes them with assumed values
 * when the project has none; they are shown here with their source and edited in the Model tables.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { API_BASE } from 'lib/constants';
import { ensureMarket, type MarketSheets } from 'features/core/session/api/session';

interface EngineInfo { name: string; label: string }

const PYPSA = 'pypsa';
const MAGO = 'mago';

export interface EngineSectionProps {
  backend: string;
  onBackendChange: (v: string) => void;
  onSessionSync?: () => Promise<void>;
  /** Read the sheets back from the session, keeping the run window and controls. */
  onWorkbookChanged?: () => void;
}

const text = (v: unknown): string => (v === null || v === undefined ? '' : String(v));

export function EngineSection({ backend, onBackendChange, onSessionSync, onWorkbookChanged }: EngineSectionProps) {
  const [engines, setEngines] = useState<EngineInfo[]>([]);
  const [market, setMarket] = useState<MarketSheets | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let alive = true;
    fetch(`${API_BASE}/api/optimise/options`)
      .then((r) => (r.ok ? r.json() : null))
      .then((j) => { if (alive && j?.backends) setEngines(j.backends as EngineInfo[]); })
      .catch(() => undefined);
    return () => { alive = false; };
  }, []);

  const loadMarket = useCallback(async () => {
    setError('');
    try {
      await onSessionSync?.();
      setMarket(await ensureMarket());
      onWorkbookChanged?.();
    } catch (e) {
      setMarket(null);
      setError(e instanceof Error ? e.message : 'Could not read the market.');
    }
  }, [onSessionSync, onWorkbookChanged]);

  const choose = (name: string) => {
    onBackendChange(name);
    if (name === MAGO) void loadMarket();
  };

  const shown = engines.length ? engines : [{ name: PYPSA, label: 'PyPSA' }];
  return (
    <div className="sg-setting-row">
      <label className="sg-setting-label">Engine</label>
      <div className="sg-btn-row">
        {shown.map((e) => (
          <button
            key={e.name}
            className={`tb-btn sg-solver-btn${backend === e.name ? '' : ' tb-btn--muted'}`}
            aria-pressed={backend === e.name}
            onClick={() => choose(e.name)}
          >
            {e.label}
          </button>
        ))}
      </div>
      <p className="sg-setting-hint">
        PyPSA finds the least-cost dispatch. mago runs the project as a power market by the rules below; the solver settings
        do not apply to it, and a project with something mago does not run stops with every reason named.
      </p>
      {backend === MAGO && (
        <>
          {!market && !error && (
            <button className="tb-btn" onClick={() => void loadMarket()}>Show the market</button>
          )}
          {error && <p className="sg-setting-hint" role="alert">{error}</p>}
          {market && (
            <>
              <table className="data-table">
                <thead><tr><th>Market</th><th>Value</th><th>Unit</th><th>Source</th></tr></thead>
                <tbody>
                  {market.RAGNAROK_MarketRules.map((r, i) => (
                    <tr key={`rule-${i}`}><td>{text(r.rule)}</td><td>{text(r.values) || 'rule'}</td><td /><td>{text(r.source)}</td></tr>
                  ))}
                  {market.RAGNAROK_MarketParameters.map((r, i) => (
                    <tr key={`parameter-${i}`}><td>{text(r.name)}</td><td>{text(r.value)}</td><td>{text(r.unit)}</td><td>{text(r.source)}</td></tr>
                  ))}
                </tbody>
              </table>
              <p className="sg-setting-hint">
                A row whose source says &quot;assumed&quot; is not a measured or official value. These rows are saved in the project as
                the sheets RAGNAROK_MarketRules and RAGNAROK_MarketParameters.
              </p>
            </>
          )}
        </>
      )}
    </div>
  );
}
