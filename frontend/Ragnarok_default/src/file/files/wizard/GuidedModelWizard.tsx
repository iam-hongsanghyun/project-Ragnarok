/**
 * Guided Model-Builder Wizard (W1) — 6-step onboarding flow on the Welcome screen.
 *
 * Composes existing backend bootstrap endpoints (`/api/import/starter-packs` and
 * `/api/import/location-model/{iso3}`) with transparent run-control defaults and
 * per-field provenance (`Wizard default` vs `User edited`).
 */
import React, { useEffect, useMemo, useState } from 'react';
import { API_BASE } from 'app/constants';
import { listStarterPacks, type StarterPack, type StarterPackBuild } from 'tools/data/api/starterPacks';
import {
  WIZARD_COUNTRIES,
  WIZARD_HORIZONS,
  WIZARD_QUESTIONS,
  WIZARD_STEPS,
  WIZARD_TECHNOLOGIES,
  WIZARD_WEIGHTINGS,
  applyQuestionPreset,
  buildWizardRunPlan,
  computeWizardProvenance,
  defaultWizardState,
  estimateSolvedSnapshots,
  findMatchingStarterPack,
  normalizeIso3,
  toggleWizardTechnology,
  validateWizardStep,
  type WizardProvenanceEntry,
  type WizardRenewableCarrier,
  type WizardRunPlan,
  type WizardState,
} from './logic/guidedWizardLogic';
import './guided-wizard.css';

export interface WizardBuildResult {
  build: StarterPackBuild;
  plan: WizardRunPlan;
  state: WizardState;
  provenance: WizardProvenanceEntry[];
}

export interface GuidedModelWizardProps {
  /** Called once the backend returns a runnable workbook fragment and plan. */
  onComplete: (result: WizardBuildResult) => void | Promise<void>;
  /** Optional close / return-to-welcome handler. */
  onCancel?: () => void;
  /** Optional preloaded starter packs (skips initial fetch when provided). */
  initialPacks?: StarterPack[];
}

export function GuidedModelWizard({ onComplete, onCancel, initialPacks }: GuidedModelWizardProps) {
  const [stepIndex, setStepIndex] = useState(0);
  const [state, setState] = useState<WizardState>(() => defaultWizardState());
  const [packs, setPacks] = useState<StarterPack[]>(initialPacks ?? []);
  const [packsStatus, setPacksStatus] = useState<'idle' | 'loading' | 'ready' | 'offline'>(
    initialPacks ? 'ready' : 'loading',
  );
  const [building, setBuilding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (initialPacks) return;
    let cancelled = false;
    setPacksStatus('loading');
    listStarterPacks()
      .then((list) => {
        if (!cancelled) {
          setPacks(list);
          setPacksStatus('ready');
        }
      })
      .catch(() => {
        if (!cancelled) setPacksStatus('offline');
      });
    return () => { cancelled = true; };
  }, [initialPacks]);

  const currentStep = WIZARD_STEPS[stepIndex];
  const stepValidationError = useMemo(
    () => validateWizardStep(stepIndex, state),
    [stepIndex, state],
  );
  const provenance = useMemo(() => computeWizardProvenance(state), [state]);
  const plan = useMemo(() => buildWizardRunPlan(state, packs), [state, packs]);
  const matchedPack = useMemo(
    () => findMatchingStarterPack(state.iso3, state.year, packs),
    [state.iso3, state.year, packs],
  );

  // Merge curated countries with any additional starter-pack ISO3 codes from the backend.
  const countryOptions = useMemo(() => {
    const seen = new Set(WIZARD_COUNTRIES.map((c) => c.iso3));
    const extras = packs
      .filter((p) => {
        const code = normalizeIso3(p.iso3);
        if (!code || seen.has(code)) return false;
        seen.add(code);
        return true;
      })
      .map((p) => ({
        iso3: normalizeIso3(p.iso3),
        name: p.label || normalizeIso3(p.iso3),
        regionHint: `Starter pack · ${p.year}`,
      }));
    return [...WIZARD_COUNTRIES, ...extras];
  }, [packs]);

  const packIsoSet = useMemo(
    () => new Set(packs.map((p) => normalizeIso3(p.iso3))),
    [packs],
  );

  const editedCount = useMemo(
    () => provenance.filter((entry) => entry.source === 'user-edited').length,
    [provenance],
  );
  const defaultCount = provenance.length - editedCount;

  const goToStep = (target: number) => {
    if (building) return;
    if (target > stepIndex && stepValidationError) {
      setError(stepValidationError);
      return;
    }
    setError(null);
    setStepIndex(Math.max(0, Math.min(WIZARD_STEPS.length - 1, target)));
  };

  const handleNext = () => {
    if (stepValidationError) {
      setError(stepValidationError);
      return;
    }
    setError(null);
    setStepIndex((i) => Math.min(WIZARD_STEPS.length - 1, i + 1));
  };

  const handleBack = () => {
    setError(null);
    setStepIndex((i) => Math.max(0, i - 1));
  };

  const handleBuild = async () => {
    for (let i = 0; i < WIZARD_STEPS.length; i += 1) {
      const issue = validateWizardStep(i, state);
      if (issue) {
        setStepIndex(i);
        setError(issue);
        return;
      }
    }

    setBuilding(true);
    setError(null);
    try {
      const resp = await fetch(`${API_BASE}${plan.apiPath}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(plan.payload),
      });
      if (!resp.ok) {
        let detail = resp.statusText || `HTTP ${resp.status}`;
        try {
          const errBody = await resp.json();
          if (errBody?.detail) detail = String(errBody.detail);
        } catch {
          // Non-JSON error response
        }
        throw new Error(`Could not build model (${resp.status}): ${detail}`);
      }
      const body = await resp.json();
      const iso3 = normalizeIso3(state.iso3);
      const build: StarterPackBuild = {
        iso3: body.iso3 || iso3,
        year: body.year ?? state.year,
        label: body.label || plan.sourceLabel,
        datasetIds: Array.isArray(body.dataset_ids) ? body.dataset_ids : [],
        countryIso: body.country_iso || iso3,
        fragment: body.fragment,
      };
      await onComplete({ build, plan, state, provenance });
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : 'Could not reach the backend to build the model. Check that Ragnarok is running and try again.',
      );
    } finally {
      setBuilding(false);
    }
  };

  const estimatedSnapshots = estimateSolvedSnapshots(state.horizon, state.snapshotWeight);
  const speedTier = estimatedSnapshots <= 200
    ? 'Fast check (seconds)'
    : estimatedSnapshots <= 800
      ? 'Moderate (~15–45s)'
      : 'Full seasonal solve (~1–3 min)';

  return (
    <div className="guided-wizard" data-testid="guided-model-wizard">
      <header className="guided-wizard__header">
        <div>
          <p className="guided-wizard__eyebrow">Guided Model Builder · W1</p>
          <h3 className="guided-wizard__title">Build a runnable model in 6 steps</h3>
          <p className="guided-wizard__subtitle">
            Choose a region, modelling question, and policy assumptions — every default stays transparent before you build.
          </p>
        </div>
        {onCancel && (
          <button
            type="button"
            className="guided-wizard__close"
            onClick={onCancel}
            disabled={building}
          >
            Back to start
          </button>
        )}
      </header>

      <ol className="guided-wizard__steps" aria-label="Wizard steps">
        {WIZARD_STEPS.map((step, idx) => {
          const isActive = idx === stepIndex;
          const isDone = idx < stepIndex;
          return (
            <li key={step.id}>
              <button
                type="button"
                className={[
                  'guided-wizard__step-btn',
                  isActive ? 'guided-wizard__step-btn--active' : '',
                  isDone ? 'guided-wizard__step-btn--done' : '',
                ].filter(Boolean).join(' ')}
                aria-current={isActive ? 'step' : undefined}
                disabled={building}
                onClick={() => goToStep(idx)}
              >
                <span className="guided-wizard__step-num">{step.number}</span>
                <span className="guided-wizard__step-label">{step.shortTitle}</span>
              </button>
            </li>
          );
        })}
      </ol>

      <div className="guided-wizard__body">
        <div>
          <h4 className="guided-wizard__step-heading">
            Step {currentStep.number} of {WIZARD_STEPS.length}: {currentStep.title}
          </h4>
          <p className="guided-wizard__step-desc">{currentStep.description}</p>
        </div>

        {currentStep.id === 'region' && (
          <>
            <div className="guided-wizard__card-grid guided-wizard__card-grid--countries">
              {countryOptions.map((country) => {
                const selected = normalizeIso3(state.iso3) === country.iso3;
                const hasPack = packIsoSet.has(country.iso3);
                return (
                  <button
                    key={country.iso3}
                    type="button"
                    className={`guided-wizard__choice${selected ? ' guided-wizard__choice--selected' : ''}`}
                    aria-pressed={selected}
                    onClick={() => {
                      const countryPack = packs.find((p) => normalizeIso3(p.iso3) === country.iso3);
                      const packYear = countryPack ? Number(countryPack.year) : NaN;
                      setState((prev) => ({
                        ...prev,
                        iso3: country.iso3,
                        ...(Number.isInteger(packYear) && packYear >= 2015 && packYear <= 2050
                          ? { year: packYear }
                          : {}),
                      }));
                      setError(null);
                    }}
                  >
                    <span className="guided-wizard__choice-top">
                      <span className="guided-wizard__choice-title">{country.iso3}</span>
                      {hasPack && <span className="guided-wizard__badge guided-wizard__badge--pack">Pack</span>}
                    </span>
                    <span className="guided-wizard__choice-blurb">{country.name}</span>
                    <span className="guided-wizard__choice-hint">{country.regionHint}</span>
                  </button>
                );
              })}
            </div>

            <div className="guided-wizard__field-row">
              <div className="guided-wizard__field">
                <label htmlFor="wizard-iso3">Country ISO3 code</label>
                <input
                  id="wizard-iso3"
                  type="text"
                  maxLength={3}
                  className="guided-wizard__input"
                  value={state.iso3}
                  placeholder="e.g. KOR, DEU, AUS"
                  onChange={(e) => {
                    setState((prev) => ({ ...prev, iso3: normalizeIso3(e.target.value) }));
                    setError(null);
                  }}
                />
                <span className="guided-wizard__field-hint">
                  Enter any 3-letter ISO3 code to auto-assemble an open-data network.
                </span>
              </div>

              <div className="guided-wizard__field">
                <label htmlFor="wizard-year">Model year</label>
                <input
                  id="wizard-year"
                  type="number"
                  min={2015}
                  max={2050}
                  step={1}
                  className="guided-wizard__input"
                  value={state.year}
                  onChange={(e) => {
                    const parsed = Number(e.target.value);
                    setState((prev) => ({ ...prev, year: Number.isFinite(parsed) ? Math.trunc(parsed) : prev.year }));
                    setError(null);
                  }}
                />
                <span className="guided-wizard__field-hint">
                  Reference weather & demand year (default 2024).
                </span>
              </div>
            </div>

            <div className="guided-wizard__info">
              {matchedPack ? (
                <>
                  <strong>Curated starter pack matched:</strong> {matchedPack.label || `${matchedPack.iso3}/${matchedPack.year}`}.
                  Ragnarok will run the curated country recipe for this region and year.
                </>
              ) : (
                <>
                  <strong>Open-data location model:</strong> Ragnarok will assemble a keyless runnable model for{' '}
                  <code>{normalizeIso3(state.iso3) || '—'}</code> from OSM network, WRI power plants, and World Bank demand.
                  {packsStatus === 'offline' ? ' (Starter-pack catalog could not be reached — one-click assembly remains selected.)' : ''}
                </>
              )}
            </div>
          </>
        )}

        {currentStep.id === 'question' && (
          <div className="guided-wizard__card-grid">
            {WIZARD_QUESTIONS.map((q) => {
              const selected = state.question === q.id;
              return (
                <button
                  key={q.id}
                  type="button"
                  className={`guided-wizard__choice${selected ? ' guided-wizard__choice--selected' : ''}`}
                  aria-pressed={selected}
                  onClick={() => {
                    setState((prev) => applyQuestionPreset(prev, q.id));
                    setError(null);
                  }}
                >
                  <span className="guided-wizard__choice-title">{q.title}</span>
                  <span className="guided-wizard__choice-blurb">{q.summary}</span>
                  <span className="guided-wizard__choice-hint">{q.defaultsHint}</span>
                </button>
              );
            })}
          </div>
        )}

        {currentStep.id === 'horizon' && (
          <>
            <div className="guided-wizard__card-grid">
              {WIZARD_HORIZONS.map((h) => {
                const selected = state.horizon === h.id;
                return (
                  <button
                    key={h.id}
                    type="button"
                    className={`guided-wizard__choice${selected ? ' guided-wizard__choice--selected' : ''}`}
                    aria-pressed={selected}
                    onClick={() => setState((prev) => ({ ...prev, horizon: h.id }))}
                  >
                    <span className="guided-wizard__choice-title">{h.label}</span>
                    <span className="guided-wizard__choice-blurb">{h.detail}</span>
                  </button>
                );
              })}
            </div>

            <div>
              <p className="guided-wizard__step-desc" style={{ marginBottom: 8 }}>
                <strong>Time-step weighting</strong> — group hours into blocks for faster solves:
              </p>
              <div className="guided-wizard__card-grid">
                {WIZARD_WEIGHTINGS.map((w) => {
                  const selected = state.snapshotWeight === w.hours;
                  return (
                    <button
                      key={w.hours}
                      type="button"
                      className={`guided-wizard__choice${selected ? ' guided-wizard__choice--selected' : ''}`}
                      aria-pressed={selected}
                      onClick={() => setState((prev) => ({ ...prev, snapshotWeight: w.hours }))}
                    >
                      <span className="guided-wizard__choice-title">{w.label}</span>
                      <span className="guided-wizard__choice-blurb">{w.detail}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="guided-wizard__info">
              <strong>Estimated solve size:</strong> ~{estimatedSnapshots} snapshots ({speedTier}).
              You can fine-tune the exact snapshot window anytime in Horizon or Run Setup.
            </div>
          </>
        )}

        {currentStep.id === 'scope' && (
          <>
            <div className="guided-wizard__card-grid">
              {WIZARD_TECHNOLOGIES.map((tech) => {
                const active = state.technologies.includes(tech.id);
                return (
                  <button
                    key={tech.id}
                    type="button"
                    className={`guided-wizard__choice${active ? ' guided-wizard__choice--selected' : ''}`}
                    aria-pressed={active}
                    onClick={() => {
                      setState((prev) => toggleWizardTechnology(prev, tech.id));
                      setError(null);
                    }}
                  >
                    <span className="guided-wizard__choice-top">
                      <span className="guided-wizard__choice-title">{tech.label}</span>
                      <span className="guided-wizard__choice-meta">{active ? 'Included' : 'Excluded'}</span>
                    </span>
                    <span className="guided-wizard__choice-blurb">{tech.description}</span>
                  </button>
                );
              })}
            </div>
            <div className="guided-wizard__info">
              Technology scope documents which carriers and grid layers this study focuses on and guides policy targets in the next step.
              The full underlying network stays intact so you can add or edit any asset after loading.
            </div>
          </>
        )}

        {currentStep.id === 'policy' && (
          <>
            <div className="guided-wizard__field-row">
              <div className="guided-wizard__field">
                <label htmlFor="wizard-carbon-price">Carbon price ($/tCO₂)</label>
                <input
                  id="wizard-carbon-price"
                  type="number"
                  min={0}
                  step={5}
                  className="guided-wizard__input"
                  value={state.carbonPrice}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    setState((prev) => ({ ...prev, carbonPrice: Number.isFinite(v) ? v : 0 }));
                    setError(null);
                  }}
                />
                <span className="guided-wizard__field-hint">
                  Added to thermal generators&apos; marginal cost based on carrier emissions.
                </span>
              </div>

              <div className="guided-wizard__field">
                <label htmlFor="wizard-discount-rate">Discount rate / WACC (%)</label>
                <input
                  id="wizard-discount-rate"
                  type="number"
                  min={0}
                  max={30}
                  step={0.5}
                  className="guided-wizard__input"
                  value={state.discountRatePct}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    setState((prev) => ({ ...prev, discountRatePct: Number.isFinite(v) ? v : 0 }));
                    setError(null);
                  }}
                />
                <span className="guided-wizard__field-hint">
                  Project financing rate used to annualise capital expenditure (saved as {(state.discountRatePct / 100).toFixed(3)}).
                </span>
              </div>
            </div>

            <div className="guided-wizard__policy-box">
              <div className="guided-wizard__toggle-line">
                <label className="guided-wizard__checkbox-label" htmlFor="wizard-co2-cap-toggle">
                  <input
                    id="wizard-co2-cap-toggle"
                    type="checkbox"
                    checked={state.co2CapEnabled}
                    onChange={(e) => setState((prev) => ({ ...prev, co2CapEnabled: e.target.checked }))}
                  />
                  Enforce CO₂ intensity cap
                </label>
                {state.co2CapEnabled && (
                  <span className="guided-wizard__inline-controls">
                    <span>≤</span>
                    <input
                      id="wizard-co2-cap-value"
                      type="number"
                      min={0}
                      max={2}
                      step={0.05}
                      className="guided-wizard__input"
                      value={state.co2CapValue}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        setState((prev) => ({ ...prev, co2CapValue: Number.isFinite(v) ? v : 0 }));
                      }}
                    />
                    <span>tCO₂/MWh</span>
                  </span>
                )}
              </div>

              <div className="guided-wizard__toggle-line">
                <label className="guided-wizard__checkbox-label" htmlFor="wizard-re-floor-toggle">
                  <input
                    id="wizard-re-floor-toggle"
                    type="checkbox"
                    checked={state.renewableFloorEnabled}
                    onChange={(e) => setState((prev) => ({ ...prev, renewableFloorEnabled: e.target.checked }))}
                  />
                  Enforce minimum renewable share
                </label>
                {state.renewableFloorEnabled && (
                  <span className="guided-wizard__inline-controls">
                    <select
                      id="wizard-re-floor-carrier"
                      className="guided-wizard__select"
                      value={state.renewableFloorCarrier}
                      onChange={(e) => setState((prev) => ({
                        ...prev,
                        renewableFloorCarrier: e.target.value as WizardRenewableCarrier,
                      }))}
                    >
                      <option value="solar">solar</option>
                      <option value="wind">wind</option>
                    </select>
                    <span>≥</span>
                    <input
                      id="wizard-re-floor-value"
                      type="number"
                      min={1}
                      max={100}
                      step={5}
                      className="guided-wizard__input"
                      value={state.renewableFloorPct}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        setState((prev) => ({ ...prev, renewableFloorPct: Number.isFinite(v) ? v : 1 }));
                      }}
                    />
                    <span>%</span>
                  </span>
                )}
              </div>

              <div className="guided-wizard__toggle-line">
                <label className="guided-wizard__checkbox-label" htmlFor="wizard-load-shedding-toggle">
                  <input
                    id="wizard-load-shedding-toggle"
                    type="checkbox"
                    checked={state.enableLoadShedding}
                    onChange={(e) => setState((prev) => ({ ...prev, enableLoadShedding: e.target.checked }))}
                  />
                  Enable load-shedding backstop
                </label>
                {state.enableLoadShedding && (
                  <span className="guided-wizard__inline-controls">
                    <span>Penalty</span>
                    <input
                      id="wizard-load-shedding-cost"
                      type="number"
                      min={100}
                      step={100}
                      className="guided-wizard__input"
                      value={state.loadSheddingCost}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        setState((prev) => ({ ...prev, loadSheddingCost: Number.isFinite(v) ? v : 1000 }));
                      }}
                    />
                    <span>$/MWh</span>
                  </span>
                )}
              </div>
              <span className="guided-wizard__field-hint">
                Keeping the backstop enabled ensures your first solve succeeds even under tight capacity and flags any unmet demand clearly.
              </span>
            </div>
          </>
        )}

        {currentStep.id === 'review' && (
          <>
            <div className="guided-wizard__chips" aria-label="Model summary chips">
              {plan.summaryChips.map((chip) => (
                <span key={chip} className="guided-wizard__chip">{chip}</span>
              ))}
            </div>

            <div className="guided-wizard__info">
              <div>
                <strong>Build source:</strong> {plan.sourceLabel}{' '}
                <span className="guided-wizard__badge guided-wizard__badge--pack">
                  {plan.sourceKind === 'starter-pack' ? 'Starter pack' : 'Location model'}
                </span>
              </div>
              <div className="guided-wizard__endpoint">POST {plan.apiPath}</div>
            </div>

            <div className="guided-wizard__provenance-bar">
              <span>
                <strong>Provenance:</strong> {defaultCount} Wizard default{defaultCount === 1 ? '' : 's'} ·{' '}
                {editedCount} User edited
              </span>
              {editedCount > 0 && (
                <button
                  type="button"
                  className="guided-wizard__reset-link"
                  disabled={building}
                  onClick={() => setState((prev) => applyQuestionPreset(prev, prev.question))}
                >
                  Reset question defaults
                </button>
              )}
            </div>

            <table className="guided-wizard__provenance-table">
              <thead>
                <tr>
                  <th>Parameter</th>
                  <th>Value</th>
                  <th>Provenance</th>
                </tr>
              </thead>
              <tbody>
                {provenance.map((row) => (
                  <tr key={row.key} data-field={row.key} data-provenance={row.source}>
                    <td>{row.label}</td>
                    <td>{row.displayValue}</td>
                    <td>
                      <span
                        className={`guided-wizard__badge ${
                          row.source === 'user-edited'
                            ? 'guided-wizard__badge--edited'
                            : 'guided-wizard__badge--default'
                        }`}
                      >
                        {row.source === 'user-edited' ? 'User edited' : 'Wizard default'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}

        {error && (
          <div className="guided-wizard__error" role="alert">
            {error}
          </div>
        )}
      </div>

      <footer className="guided-wizard__footer">
        <button
          type="button"
          className="guided-wizard__btn"
          disabled={stepIndex === 0 || building}
          onClick={handleBack}
        >
          Back
        </button>

        <div className="guided-wizard__footer-actions">
          {stepIndex < WIZARD_STEPS.length - 1 ? (
            <button
              type="button"
              className="guided-wizard__btn guided-wizard__btn--primary"
              disabled={building}
              onClick={handleNext}
            >
              Next
            </button>
          ) : (
            <button
              type="button"
              className="guided-wizard__btn guided-wizard__btn--primary"
              disabled={building}
              onClick={() => void handleBuild()}
            >
              {building ? 'Building model…' : 'Build Runnable Model'}
            </button>
          )}
        </div>
      </footer>
    </div>
  );
}
