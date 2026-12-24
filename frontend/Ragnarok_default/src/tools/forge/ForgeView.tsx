/**
 * Forge — data-handling workspace.
 *
 * Bulk operations that shape the imported model into solver-ready form,
 * sitting between Data (import) and Build/Model (edit):
 *
 *   round / ceil / floor, adjust, carrier capacity, and what is attached to the
 *   series of the model. The tools for the network (snap, cluster, slice, merge,
 *   line rating, time axis) are shown by `NetworkToolsView`.
 *
 * The view is presentation + orchestration only; the numeric and spatial
 * logic lives in `tools/forge/logic/` so it is unit-tested independently.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { GridRow, WorkbookModel } from 'app/types';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { FORGE_CONFIG, VALIDATION_CONFIG } from 'app/constants';
import { LeftRail, ViewPanel } from 'app/components/primitives';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { forgeRound } from 'tools/forge/api/forge';
import { cellsToRound, numericColumns, rowsOf, type RoundOp } from 'tools/forge/logic/transforms';
import { nonEmptySheets, roundFindings, snapFindings, type ForgeFinding } from 'tools/forge/logic/validate';
import { CostCurvePanel } from 'model/editor/piecewise/CostCurvePanel';
import { CapacityTargetPanel, type ScaleCarrierCapacityResult } from './CapacityTargetPanel';
import { PlaceholderBoundsPanel } from 'model/check/PlaceholderBoundsPanel';
import { ModelCheckPanel } from 'model/check/ModelCheckPanel';
import { NetworkToolsView, type NetworkToolProps } from 'component/network/reduction/NetworkToolsView';
import { isNetworkTool, OP_GROUPS, OPERATIONS, type Operation } from './operations';
import { MOVED_TOOLS } from 'app/shell/tabs/movedTools';
import { AdjustQueryPanel } from './AdjustQueryPanel';
import { AppliedDemand } from './AppliedDemand';
import type { LogMode } from './logic/queryEdit';
import type { QueryApplyResult, QueryEditRequest, QueryPreview } from 'tools/forge/logic/queryEdit';

export interface ForgeViewProps extends NetworkToolProps {
  /** Symbol of the project's currency. */
  currencySymbol: string;
  model: WorkbookModel;
  /** Merge transformed sheets back into the model (keeps everything else). */
  onApplySheets: (partial: Record<string, GridRow[]>) => void;
  /** Query & edit — server-side bulk edit (filters + one-hop joins, static or
   *  temporal). Preview is a dry run; apply writes through the session. */
  onQueryEditPreview?: (req: QueryEditRequest) => Promise<QueryPreview>;
  onQueryEditApply?: (req: QueryEditRequest) => Promise<QueryApplyResult>;
  /** Adjust a carrier's total capacity to a target (MW), distributing across
   *  its generators; applies server-side and replaces the working model.
   *  Absent ⇒ the capacity-target tool needs a live backend session. */
  onScaleCarrierCapacity?: (opts: {
    carrier: string;
    targetMw: number;
    method: 'proportional' | 'equal' | 'custom';
    mode: 'cap' | 'fix';
    shares?: Record<string, number>;
  }) => Promise<ScaleCarrierCapacityResult>;
  /** Server-side clean-ups read the session workbook: push the working model first, pull the session back after. */
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
  /** Attach Open-Meteo weather profiles to the existing renewable fleet by
   *  coordinate; applies server-side + merges, returns a summary. */
  onAttachRenewableProfiles?: (opts: {
    dateFrom: string;
    dateTo: string;
    performanceRatio: number;
    source: string;
    utcOffset?: number;
    solarCarriers?: string[];
    windCarriers?: string[];
  }) => Promise<AttachProfilesResult>;
  /** T1(a) — retarget the snapshot window + reindex all temporal sheets. */
  onRetargetSnapshots?: (opts: {
    start: string; end: string; stepHours: number; fill: string;
  }) => Promise<{ snapshots: number; retargeted: string[] }>;
  /** T1(b) — project the series to a future year (grow demand, re-date). */
  onForecastSnapshots?: (opts: {
    fromYear: number; toYear: number; growthPct: number; method: string; mode: LogMode;
  }) => Promise<{ fromYear: number; toYear: number; growthFactor: number; grown: string[]; note?: string }>;
  /** I3 — driver-based demand forecast (evolve the demand SHAPE from drivers). */
  onDriverForecast?: (opts: {
    fromYear: number; toYear: number; popGrowthPct: number; gdpGrowthPct: number;
    gdpElasticity: number; heatAddedGWh: number; evAddedGWh: number; mode: LogMode;
  }) => Promise<{ fromYear: number; toYear: number; snapshots: number; macroFactor: number; heatAddedMwh: number; evAddedMwh: number }>;
  /** M4 — EV-fleet demand reshaping (home overnight / work daytime charging). */
  onEvDemand?: (opts: {
    fleetSize: number; kwhPerVehicleDay: number; homeChargingShare: number; mode: LogMode;
  }) => Promise<{ rows: number; addedMwh: number; homeMwh: number; workMwh: number }>;
  /** I4 — attach GloFAS discharge-shaped hydro inflow to storage units. */
  onAttachHydroInflow?: (opts: {
    dateFrom: string; dateTo: string; targetCapacityFactor: number; utcOffset: number;
    hydroCarriers?: string[];
  }) => Promise<{ attached: string[]; skipped: string[]; sites: number; notes: string[] }>;
}

export interface AttachProfilesResult {
  attached: string[];
  skipped: string[];
  sites: number;
}

const ROUND_OPS: Array<{ value: RoundOp; label: string }> = [
  { value: 'round', label: 'Round' },
  { value: 'ceil', label: 'Ceiling' },
  { value: 'floor', label: 'Floor' },
];

/**
 * Searchable multi-select for a (potentially large) list of string options —
 * e.g. picking which carriers are solar vs wind without one row per carrier.
 * Trigger shows a summary; the panel has a search box + checkboxes and closes
 * on outside click or Escape.
 */
function SearchableMultiSelect({
  options, selected, onChange, placeholder = 'None selected',
}: {
  options: string[];
  selected: string[];
  onChange: (v: string[]) => void;
  placeholder?: string;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const rootRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => { if (!rootRef.current?.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDoc); document.removeEventListener('keydown', onKey); };
  }, [open]);
  const selectedSet = new Set(selected);
  const shown = query.trim()
    ? options.filter((o) => o.toLowerCase().includes(query.trim().toLowerCase()))
    : options;
  const summary = selected.length === 0
    ? placeholder
    : selected.length <= 3 ? selected.join(', ') : `${selected.length} selected`;
  const toggle = (o: string) =>
    onChange(selectedSet.has(o) ? selected.filter((x) => x !== o) : [...selected, o]);
  return (
    <div ref={rootRef} className="ss-wrap forge-msel">
      <button type="button" className="ss-input forge-msel__trigger" onClick={() => setOpen((s) => !s)} aria-expanded={open}>
        {summary}
      </button>
      {open && (
        <div className="ss-menu forge-msel__panel">
          <input
            className="forge-msel__search"
            placeholder="Search…"
            value={query}
            autoFocus
            onChange={(e) => setQuery(e.target.value)}
          />
          <div className="forge-msel__head">
            <button type="button" className="data-import-multiselect__head-btn" onClick={() => onChange(Array.from(new Set([...selected, ...shown])))}>Select shown</button>
            <button type="button" className="data-import-multiselect__head-btn" onClick={() => onChange(selected.filter((s) => !shown.includes(s)))}>Clear shown</button>
          </div>
          <ul className="forge-msel__list" role="listbox" aria-multiselectable="true">
            {shown.length === 0 && <li className="forge-msel__empty">No matches</li>}
            {shown.map((o) => (
              <li key={o} className="ss-option forge-msel__option">
                <label>
                  <input type="checkbox" checked={selectedSet.has(o)} onChange={() => toggle(o)} />
                  <span>{o}</span>
                </label>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export function ForgeView({ model, currencySymbol, onApplySheets, onQueryEditPreview, onQueryEditApply, onClusterPreview, onClusterApply, onTemporalPreview, onTemporalApply, onSetWeightingsFromSpacing, onReplaceModel, backendRuns, onSessionSync, onSessionReload, onScaleCarrierCapacity, onApplySeasonalRating, onAttachRenewableProfiles, onRetargetSnapshots, onForecastSnapshots, onDriverForecast, onEvDemand, onAttachHydroInflow, tool }: ForgeViewProps & { tool?: Operation }) {
  // Persisted so the chosen tool + validation result survive leaving and
  // returning to the Forge tab (the view unmounts on tab switch). The findings
  // scan the whole model, so these three drivers fully restore the result.
  // A stored 'query' (the pre-merge Query & edit tool) maps onto 'adjust'.
  const [operationRaw, setOperation] = usePersistedState<Operation | 'query'>('ui:forge-operation', 'round');
  // `tool`: a function of another part shows this one tool, without the rail.
  const operation: Operation = tool ?? (operationRaw === 'query' ? 'adjust' : operationRaw in MOVED_TOOLS ? 'round' : operationRaw);
  const [validated, setValidated] = usePersistedState<boolean>('ui:forge-validated', false);
  const [status, setStatus] = useState<string | null>(null);

  // Read any model that holds rows, regardless of how it was loaded (project
  // import, plugin "Send model", build editor, …) — not just a fixed sheet list.
  const sheetsWithRows = useMemo(() => nonEmptySheets(model), [model]);

  // ── Operation 1: Round / Ceil / Floor ──────────────────────────────────
  const [roundSheet, setRoundSheet] = usePersistedState<string>('ui:forge:round-sheet', '');
  const [roundAttrs, setRoundAttrs] = usePersistedState<string[]>('ui:forge:round-attrs', []);
  const [roundOp, setRoundOp] = usePersistedState<RoundOp>('ui:forge:round-op', 'round');
  const [decimals, setDecimals] = usePersistedState<number>('ui:forge-decimals', FORGE_CONFIG.defaultRoundDecimals);

  const activeRoundSheet = roundSheet && sheetsWithRows.includes(roundSheet) ? roundSheet : (sheetsWithRows[0] ?? '');
  const roundCols = useMemo(
    () => numericColumns(rowsOf(model, activeRoundSheet)),
    [model, activeRoundSheet],
  );
  const selectedRoundAttrs = roundAttrs.filter((a) => roundCols.includes(a));
  const roundPreview = useMemo(() => {
    if (!activeRoundSheet || selectedRoundAttrs.length === 0) return 0;
    return cellsToRound(rowsOf(model, activeRoundSheet), selectedRoundAttrs, roundOp, decimals);
  }, [model, activeRoundSheet, selectedRoundAttrs, roundOp, decimals]);

  const toggleRoundAttr = (col: string) =>
    setRoundAttrs((prev) => (prev.includes(col) ? prev.filter((c) => c !== col) : [...prev, col]));

  const [roundBusy, setRoundBusy] = useState(false);
  const applyRound = async () => {
    if (!onSessionSync || !onSessionReload) return;
    setRoundBusy(true);
    try {
      await onSessionSync();
      const { changed } = await forgeRound({ sheet: activeRoundSheet, columns: selectedRoundAttrs, op: roundOp, decimals });
      await onSessionReload();
      const opLabel = ROUND_OPS.find((o) => o.value === roundOp)?.label ?? roundOp;
      setStatus(`${opLabel}: changed ${changed} cell${changed === 1 ? '' : 's'} across ${selectedRoundAttrs.length} attribute${selectedRoundAttrs.length === 1 ? '' : 's'} in ${activeRoundSheet}.`);
    } catch (e) {
      setStatus(e instanceof Error ? e.message : 'Rounding failed.');
    } finally {
      setRoundBusy(false);
    }
  };

  // ── Operation 5: Attach renewable profiles (Open-Meteo, by coordinate) ────
  // Mirrors the backend's carrier classifier: name a generator's tech by its
  // carrier, wind hints taking priority over solar.
  const autoClassify = (carrier: string): 'solar' | 'wind' | null => {
    const c = carrier.toLowerCase();
    if (/wind|onwind|offwind/.test(c)) return 'wind';
    if (/solar|pv/.test(c)) return 'solar';
    return null;
  };
  // Distinct generator carriers + how many generators carry each — the user can
  // override the auto guess per carrier (answers "which is wind, which is PV?").
  const genCarriers = useMemo(() => {
    const counts = new Map<string, number>();
    for (const g of rowsOf(model, 'generators')) {
      const c = String(g.carrier ?? '').trim();
      if (c) counts.set(c, (counts.get(c) ?? 0) + 1);
    }
    return Array.from(counts.entries())
      .map(([carrier, count]) => ({ carrier, count, auto: autoClassify(carrier) }))
      .sort((a, b) => a.carrier.localeCompare(b.carrier));
  }, [model]);
  const carrierNames = useMemo(() => genCarriers.map((c) => c.carrier), [genCarriers]);
  const countByCarrier = useMemo(
    () => new Map(genCarriers.map((c) => [c.carrier, c.count])),
    [genCarriers],
  );
  // Representative fleet longitude → a suggested UTC offset (≈ lon / 15), so
  // snapshots default to local time instead of UTC.
  const fleetLon = useMemo(() => {
    const buses = new Map(rowsOf(model, 'buses').map((b) => [String(b.name), b]));
    const lons: number[] = [];
    for (const g of rowsOf(model, 'generators')) {
      const gx = Number(g.x);
      if (Number.isFinite(gx)) { lons.push(gx); continue; }
      const bx = Number(buses.get(String(g.bus))?.x);
      if (Number.isFinite(bx)) lons.push(bx);
    }
    return lons.length ? lons.reduce((a, b) => a + b, 0) / lons.length : null;
  }, [model]);
  const suggestedOffset = fleetLon == null ? 0 : Math.max(-12, Math.min(14, Math.round(fleetLon / 15)));

  const [renewSource, setRenewSource] = usePersistedState<'open-meteo' | 'pvgis' | 'nasa-power'>('ui:forge:renew-source', 'open-meteo');
  const [renewFrom, setRenewFrom] = usePersistedState('ui:forge:renew-from', '2019-01-01');
  const [renewTo, setRenewTo] = usePersistedState('ui:forge:renew-to', '2019-01-31');
  const [renewPr, setRenewPr] = usePersistedState('ui:forge:renew-pr', 0.9);
  const [renewOffset, setRenewOffset] = usePersistedState('ui:forge:renew-offset', 0);
  const [renewBusy, setRenewBusy] = useState(false);
  const [renewResult, setRenewResult] = useState<AttachProfilesResult | null>(null);
  const [renewError, setRenewError] = useState<string | null>(null);
  // Which carriers are solar / which are wind — seeded from the auto guess, then
  // freely editable via the searchable multi-selects. Reseed when the model's
  // carrier set changes.
  const [solarCarriers, setSolarCarriers] = usePersistedState<string[]>('ui:forge:solar-carriers', []);
  const [windCarriers, setWindCarriers] = usePersistedState<string[]>('ui:forge:wind-carriers', []);
  const carrierKey = carrierNames.join('|');
  useEffect(() => {
    setSolarCarriers(genCarriers.filter((c) => c.auto === 'solar').map((c) => c.carrier));
    setWindCarriers(genCarriers.filter((c) => c.auto === 'wind').map((c) => c.carrier));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [carrierKey]);
  useEffect(() => { setRenewOffset(suggestedOffset); }, [suggestedOffset, setRenewOffset]);

  const renewableGenCount = useMemo(() => {
    const picked = new Set([...solarCarriers, ...windCarriers]);
    let n = 0;
    picked.forEach((c) => { n += countByCarrier.get(c) ?? 0; });
    return n;
  }, [solarCarriers, windCarriers, countByCarrier]);

  const runAttachProfiles = async () => {
    if (!onAttachRenewableProfiles) return;
    setRenewBusy(true);
    setRenewError(null);
    setRenewResult(null);
    try {
      const res = await onAttachRenewableProfiles({
        dateFrom: renewFrom, dateTo: renewTo, performanceRatio: renewPr, source: renewSource,
        utcOffset: renewOffset, solarCarriers, windCarriers,
      });
      setRenewResult(res);
      setStatus(`Attached weather profiles to ${res.attached.length} generator(s) from ${res.sites} site(s).`);
    } catch (e) {
      setRenewError(e instanceof Error ? e.message : 'Attaching profiles failed.');
    } finally {
      setRenewBusy(false);
    }
  };

  // ── Operation 6/7: Temporal — retarget window + forecast to a future year ──
  const [tStart, setTStart] = usePersistedState('ui:forge:t-start', '2025-01-01');
  const [tEnd, setTEnd] = usePersistedState('ui:forge:t-end', '2025-12-31 23:00');
  const [tStep, setTStep] = usePersistedState('ui:forge:t-step', 1);
  const [tFill, setTFill] = usePersistedState<'tile' | 'pad'>('ui:forge:t-fill', 'tile');
  const [fFrom, setFFrom] = usePersistedState('ui:forge:forecast-from', 2025);
  const [fTo, setFTo] = usePersistedState('ui:forge:forecast-to', 2035);
  const [fGrowth, setFGrowth] = usePersistedState('ui:forge:forecast-growth', 2);
  const [fMethod, setFMethod] = usePersistedState<'cagr' | 'linear' | 'regression' | 'arima' | 'prophet'>('ui:forge:forecast-method', 'cagr');
  const [fMode, setFMode] = usePersistedState<LogMode>('ui:forge:forecast-mode', 'replace');
  const [evMode, setEvMode] = usePersistedState<LogMode>('ui:forge:ev-mode', 'replace');
  const [tempBusy, setTempBusy] = useState(false);
  const [tempError, setTempError] = useState<string | null>(null);
  // I3 driver-forecast inputs.
  const [dPop, setDPop] = usePersistedState('ui:forge:demand-pop', 0.5);
  const [dGdp, setDGdp] = usePersistedState('ui:forge:demand-gdp', 2.0);
  const [dElas, setDElas] = usePersistedState('ui:forge:demand-elasticity', 0.5);
  const [dHeat, setDHeat] = usePersistedState('ui:forge:demand-heat', 0);
  const [dEv, setDEv] = usePersistedState('ui:forge:demand-ev', 0);

  // I4 hydro-inflow inputs.
  const [hiFrom, setHiFrom] = usePersistedState('ui:forge:hydro-inflow-from', '2019-01-01');
  const [hiTo, setHiTo] = usePersistedState('ui:forge:hydro-inflow-to', '2019-12-31');
  const [hiCf, setHiCf] = usePersistedState('ui:forge:hydro-inflow-cf', 0.35);
  const [hiUtc, setHiUtc] = usePersistedState('ui:forge:hydro-inflow-utc', 0);
  const [hiResult, setHiResult] = useState<string | null>(null);
  // Distinct carriers present on the storage_units sheet — the picker options.
  const storageCarriers = useMemo(() => {
    const set = new Set<string>();
    for (const s of rowsOf(model, 'storage_units')) {
      const c = String(s.carrier ?? '').trim();
      if (c) set.add(c);
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [model]);
  // The user picks which storage carriers count as hydro (the name-hint
  // classifier misses non-English / custom names). Seeded with the obvious
  // hydro-like ones; PHS/pumped excluded from the seed.
  const [hydroCarriers, setHydroCarriers] = usePersistedState<string[]>('ui:forge:hydro-carriers', []);
  const storageCarrierKey = storageCarriers.join('|');
  useEffect(() => {
    setHydroCarriers(storageCarriers.filter((c) => {
      const cl = c.toLowerCase();
      if (cl.includes('phs') || cl.includes('pump')) return false;
      return ['hydro', 'ror', 'reservoir', 'water'].some((h) => cl.includes(h));
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [storageCarrierKey]);

  const runHydroInflow = async () => {
    if (!onAttachHydroInflow) return;
    setTempBusy(true); setTempError(null); setHiResult(null);
    try {
      const r = await onAttachHydroInflow({
        dateFrom: hiFrom, dateTo: hiTo, targetCapacityFactor: hiCf, utcOffset: hiUtc,
        hydroCarriers: hydroCarriers.length ? hydroCarriers : undefined,
      });
      setHiResult(`Attached inflow to ${r.attached.length} unit(s) from ${r.sites} site(s)` +
        (r.skipped.length ? `; skipped ${r.skipped.length} without coordinates` : '') +
        (r.notes.length ? `. ${r.notes[0]}` : '.'));
    } catch (e) {
      setTempError(e instanceof Error ? e.message : 'Hydro inflow failed.');
    } finally { setTempBusy(false); }
  };

  // M4 EV-demand inputs.
  const [evFleet, setEvFleet] = usePersistedState('ui:forge:ev-fleet', 100000);
  const [evKwh, setEvKwh] = usePersistedState('ui:forge:ev-kwh', 7);
  const [evHome, setEvHome] = usePersistedState('ui:forge:ev-home', 0.7);

  const runEvDemand = async () => {
    if (!onEvDemand) return;
    setTempBusy(true); setTempError(null);
    try {
      await onEvDemand({ fleetSize: evFleet, kwhPerVehicleDay: evKwh, homeChargingShare: evHome, mode: evMode });
    } catch (e) {
      setTempError(e instanceof Error ? e.message : 'EV demand failed.');
    } finally { setTempBusy(false); }
  };

  const runDriverForecast = async () => {
    if (!onDriverForecast) return;
    setTempBusy(true); setTempError(null);
    try {
      const r = await onDriverForecast({
        fromYear: fFrom, toYear: fTo, popGrowthPct: dPop, gdpGrowthPct: dGdp,
        gdpElasticity: dElas, heatAddedGWh: dHeat, evAddedGWh: dEv, mode: fMode,
      });
      setStatus(`Demand evolved from ${r.fromYear} to ${r.toYear}: macro factor ×${r.macroFactor}.`);
    } catch (e) {
      setTempError(e instanceof Error ? e.message : 'Driver forecast failed.');
    } finally { setTempBusy(false); }
  };

  const runRetarget = async () => {
    if (!onRetargetSnapshots) return;
    setTempBusy(true); setTempError(null);
    try {
      const r = await onRetargetSnapshots({ start: tStart, end: tEnd, stepHours: tStep, fill: tFill });
      setStatus(`Snapshots retargeted to ${r.snapshots} steps; ${r.retargeted.length} series reindexed.`);
    } catch (e) {
      setTempError(e instanceof Error ? e.message : 'Retarget failed.');
    } finally { setTempBusy(false); }
  };

  const runForecast = async () => {
    if (!onForecastSnapshots) return;
    setTempBusy(true); setTempError(null);
    try {
      const r = await onForecastSnapshots({ fromYear: fFrom, toYear: fTo, growthPct: fGrowth, method: fMethod, mode: fMode });
      const how = r.note ? ` (${r.note})` : '';
      setStatus(`Projected from ${r.fromYear} to ${r.toYear}: demand ×${r.growthFactor} on ${r.grown.length} sheet(s)${how}.`);
    } catch (e) {
      setTempError(e instanceof Error ? e.message : 'Forecast failed.');
    } finally { setTempBusy(false); }
  };

  // Context-aware "what needs handling" for the active tool. Recomputes when
  // the tool or model changes, so switching tools re-reports automatically.
  const findings = useMemo<ForgeFinding[] | null>(() => {
    // 'adjust' / 'costcurve' have no pre-scan; their preview is the match count.
    if (!validated || operation === 'adjust' || operation === 'costcurve') return null;
    return operation === 'round'
      ? roundFindings(model, decimals, VALIDATION_CONFIG.magnitudeMax, VALIDATION_CONFIG.magnitudeMin)
      : snapFindings(model);
  }, [validated, operation, model, decimals]);

  const activeOpLabel = OPERATIONS.find((op) => op.id === operation)?.label ?? operation;
  const own = OPERATIONS.filter((op) => !(op.id in MOVED_TOOLS));
  const validate = (
    <button
      type="button"
      className="tb-btn forge-validate-btn"
      aria-pressed={validated}
      onClick={() => setValidated(!validated)}
    >
      {validated ? 'Validation on' : 'Validate'}
    </button>
  );

  return (
    <ViewPanel name="forge">
      {!tool && <LeftRail title="Forge">
        {validate}
        <div className="forge-rail-divider" />
        {OP_GROUPS.filter((group) => own.some((op) => op.group === group)).map((group) => (
          <div key={group} className="forge-group">
            <div className="forge-group-title">{group}</div>
            {own.filter((op) => op.group === group).map((op) => (
              <button
                key={op.id}
                data-forge-op={op.id}
                className={`settings-nav-item${operation === op.id ? ' settings-nav-item--active' : ''}`}
                onClick={() => setOperation(op.id)}
              >
                {op.label}
              </button>
            ))}
          </div>
        ))}
      </LeftRail>}

      <main className="view-main forge-main">
        {tool && <div>{validate}</div>}
        {sheetsWithRows.length > 0 && findings && (
          <div className="forge-findings">
            <p className="forge-findings-title">
              {activeOpLabel} —{' '}
              {findings.length === 0
                ? 'nothing needs handling for this tool'
                : `${findings.length} item${findings.length === 1 ? '' : 's'} need attention`}
            </p>
            {findings.length > 0 && (
              <ul className="forge-findings-list">
                {findings.map((f, i) => (
                  <li key={i}><b>{f.sheet}</b> — {f.message}</li>
                ))}
              </ul>
            )}
          </div>
        )}
        {sheetsWithRows.length > 0 && onSessionSync && onSessionReload && (
          <ModelCheckPanel
            refreshKey={model}
            onSessionSync={onSessionSync}
            onSessionReload={onSessionReload}
            onSetWeightingsFromSpacing={onSetWeightingsFromSpacing}
          />
        )}
        {sheetsWithRows.length === 0 ? (
          <div className="view-empty">
            <p>No model loaded. Import data first, then return here to clean it up.</p>
          </div>
        ) : operation === 'round' ? (
          <section className="forge-section">
            <header className="forge-section-header">
              <h3>Round / Ceiling / Floor</h3>
              <p>
                Apply a rounding operation to selected numeric attributes. Empty and non-numeric cells are left untouched. The original
                values are kept: rounding the same attributes again starts from them and replaces the earlier rounding. The Log of the
                part that owns the rows shows it and takes it back.
              </p>
            </header>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Sheet</label>
              <select
                className="forge-select"
                value={activeRoundSheet}
                onChange={(e) => { setRoundSheet(e.target.value); setRoundAttrs([]); }}
              >
                {sheetsWithRows.map((sheet) => (
                  <option key={sheet} value={sheet}>{sheet} ({rowsOf(model, sheet).length})</option>
                ))}
              </select>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Attributes</label>
              {roundCols.length === 0 ? (
                <p className="sg-setting-hint">No numeric attributes in this sheet.</p>
              ) : (
                <div className="forge-checklist">
                  {roundCols.map((col) => (
                    <label key={col} className="forge-check">
                      <input
                        type="checkbox"
                        checked={selectedRoundAttrs.includes(col)}
                        onChange={() => toggleRoundAttr(col)}
                      />
                      {col}
                    </label>
                  ))}
                </div>
              )}
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Operation</label>
              <div className="sg-btn-row">
                {ROUND_OPS.map(({ value, label }) => (
                  <button
                    key={value}
                    className={`tb-btn sg-solver-btn${roundOp === value ? '' : ' tb-btn--muted'}`}
                    onClick={() => setRoundOp(value)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Decimals</label>
              <NumberDraftInput
                className="forge-number"
                min={0}
                max={12}
                value={decimals}
                onCommit={(v) => setDecimals(Math.trunc(v))}
              />
              <p className="sg-setting-hint">0 = whole numbers. Applies to all three operations.</p>
            </div>

            <div className="forge-actions">
              <button
                className="run-button"
                disabled={selectedRoundAttrs.length === 0 || roundBusy || !onSessionSync || !onSessionReload}
                onClick={() => { void applyRound(); }}
              >
                {roundBusy ? 'Applying…' : 'Apply'}
              </button>
              <span className="sg-setting-hint">
                {selectedRoundAttrs.length === 0
                  ? 'Select at least one attribute.'
                  : `${roundPreview} cell${roundPreview === 1 ? ' is' : 's are'} not rounded so now.`}
              </span>
            </div>
          </section>
        ) : operation === 'adjust' ? (
          onQueryEditPreview && onQueryEditApply ? (
            <AdjustQueryPanel
              model={model}
              sheetsWithRows={sheetsWithRows}
              onPreview={onQueryEditPreview}
              onApply={onQueryEditApply}
              onStatus={setStatus}
            />
          ) : (
            <div className="view-empty"><p>Adjust values needs a live backend session.</p></div>
          )
        ) : operation === 'placeholderBounds' ? (
          onSessionSync && onSessionReload ? (
            <section className="forge-section">
              <header className="forge-section-header">
                <h3>Clean placeholder bounds</h3>
                <p>
                  A bound that holds a finite <code>1e9</code> or more (<code>1e12</code> standing for "no limit") reaches PyPSA as
                  written and gives the LP a huge right-hand side. The clean-up blanks those cells, so the row takes PyPSA's own default
                  (<code>inf</code>). A genuine finite cap is never touched. The model check flags the same cells.
                </p>
              </header>
              <PlaceholderBoundsPanel onSessionSync={onSessionSync} onSessionReload={onSessionReload} />
            </section>
          ) : (
            <div className="view-empty"><p>Cleaning placeholder bounds needs a live backend session.</p></div>
          )
        ) : operation === 'costcurve' ? (
          <CostCurvePanel
            currencySymbol={currencySymbol}
            model={model}
            sheetsWithRows={sheetsWithRows}
            onApplySheets={onApplySheets}
            onStatus={setStatus}
          />
        ) : operation === 'capacityTarget' ? (
          onScaleCarrierCapacity ? (
            <CapacityTargetPanel
              model={model}
              onScaleCarrierCapacity={onScaleCarrierCapacity}
              onStatus={setStatus}
            />
          ) : (
            <div className="view-empty"><p>Setting a carrier capacity target needs a live backend session.</p></div>
          )
        ) : operation === 'renewable' ? (
          <section className="forge-section">
            <header className="forge-section-header">
              <h3>Attach renewable profiles</h3>
              <p>Fetch hourly wind/solar capacity factors (keyless reanalysis) for each renewable generator's location — its own x/y, else its bus's — and attach them as <code>generators-p_max_pu</code>. Weather is fetched once per 0.1° grid cell and cached. Match the window to your run snapshots (or realign with the snapshot editor).</p>
            </header>

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="forge-renew-source">Weather source</label>
              <select
                id="forge-renew-source"
                className="forge-select"
                value={renewSource}
                onChange={(e) => setRenewSource(e.target.value as typeof renewSource)}
              >
                <option value="open-meteo">Open-Meteo (ERA5, global)</option>
                <option value="pvgis">PVGIS (EU JRC — Europe/Africa/Asia)</option>
                <option value="nasa-power">NASA POWER (global)</option>
              </select>
              <p className="sg-setting-hint">All keyless. PVGIS is strongest over Europe/Africa/Asia; the others are global.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="forge-renew-from">Weather window</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <input id="forge-renew-from" type="date" className="forge-number" value={renewFrom} onChange={(e) => setRenewFrom(e.target.value)} />
                <input type="date" className="forge-number" value={renewTo} onChange={(e) => setRenewTo(e.target.value)} />
              </div>
              <p className="sg-setting-hint">Reanalyses lag by days and recent dates can miss irradiance; PVGIS covers 2005–2020. 2019 is a safe default.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Local UTC offset (hours)</label>
              <NumberDraftInput
                className="forge-number"
                min={-12}
                max={14}
                step={1}
                value={renewOffset}
                onCommit={(v) => setRenewOffset(Math.max(-12, Math.min(14, Math.trunc(v))))}
              />
              <p className="sg-setting-hint">
                Weather is fetched in UTC; this shifts snapshots to local time so the diurnal profile lines up with local demand.
                {fleetLon != null && ` Suggested from the fleet: ${suggestedOffset >= 0 ? '+' : ''}${suggestedOffset}.`}
              </p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Solar performance ratio</label>
              <NumberDraftInput
                className="forge-number"
                min={0.1}
                max={1}
                value={renewPr}
                onCommit={(v) => setRenewPr(Math.max(0.1, Math.min(1, v)))}
              />
              <p className="sg-setting-hint">Flat derate on solar CF (inverter / soiling / temperature).</p>
            </div>

            {carrierNames.length > 0 && (
              <div className="sg-setting-row">
                <label className="sg-setting-label">Carrier → technology</label>
                <p className="sg-setting-hint">
                  Pick which carriers are solar and which are wind (pre-filled from a guess:
                  <code> wind/onwind/offwind</code> → wind, <code>solar/pv</code> → solar). Carriers in neither list are skipped.
                </p>
                <div className="forge-carrier-picker">
                  <div className="forge-carrier-picker__row">
                    <span className="forge-carrier-picker__label">Solar</span>
                    <SearchableMultiSelect options={carrierNames} selected={solarCarriers} onChange={setSolarCarriers} placeholder="No solar carriers" />
                  </div>
                  <div className="forge-carrier-picker__row">
                    <span className="forge-carrier-picker__label">Wind</span>
                    <SearchableMultiSelect options={carrierNames} selected={windCarriers} onChange={setWindCarriers} placeholder="No wind carriers" />
                  </div>
                </div>
              </div>
            )}

            <p className="sg-setting-hint">Attaching again replaces the earlier profiles. The series of before is kept: take the entry out under Renewables, Log.</p>
            <div className="forge-actions">
              <button
                className="run-button"
                disabled={renewableGenCount < 1 || renewBusy || !onAttachRenewableProfiles}
                onClick={runAttachProfiles}
              >
                {renewBusy ? 'Fetching weather…' : `Attach to ${renewableGenCount} renewable generator${renewableGenCount === 1 ? '' : 's'}`}
              </button>
              {renewableGenCount < 1 && <span className="sg-setting-hint">No generators classified as solar/wind. Set a carrier above.</span>}
            </div>

            {renewError && <p className="forge-status" style={{ color: 'var(--danger, #dc2626)' }}>{renewError}</p>}

            {renewResult && (
              <div className="forge-report">
                <p className="forge-report-line">
                  Attached profiles to <b>{renewResult.attached.length}</b> generator(s) from <b>{renewResult.sites}</b> weather site(s).
                  {renewResult.skipped.length > 0 && (
                    <span style={{ color: 'var(--muted)', marginLeft: 6 }}>
                      Skipped {renewResult.skipped.length} without a coordinate: {renewResult.skipped.join(', ')}
                    </span>
                  )}
                </p>
              </div>
            )}
          </section>
        ) : operation === 'retarget' ? (
          <section className="forge-section">
            <header className="forge-section-header">
              <h3>Retarget snapshot window</h3>
              <p>Regenerate the snapshot index over a new start/end at a chosen step, and reindex every temporal sheet onto it. A longer window <b>tiles</b> the source (reuse a base year to fill more time) or <b>pads</b> the last value; a shorter one clips. Use this to re-aim an imported profile onto the window you want to run.</p>
            </header>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Window</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <input type="datetime-local" className="forge-number" value={tStart.replace(' ', 'T')} onChange={(e) => setTStart(e.target.value.replace('T', ' '))} />
                <input type="datetime-local" className="forge-number" value={tEnd.replace(' ', 'T')} onChange={(e) => setTEnd(e.target.value.replace('T', ' '))} />
              </div>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Step (hours)</label>
              <NumberDraftInput className="forge-number" min={1} value={tStep} onCommit={(v) => setTStep(Math.max(1, Math.trunc(v)))} />
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Fill longer windows</label>
              <div className="sg-btn-row">
                <button className={`tb-btn sg-solver-btn${tFill === 'tile' ? '' : ' tb-btn--muted'}`} onClick={() => setTFill('tile')}>Tile (cycle)</button>
                <button className={`tb-btn sg-solver-btn${tFill === 'pad' ? '' : ' tb-btn--muted'}`} onClick={() => setTFill('pad')}>Pad (repeat last)</button>
              </div>
            </div>
            <div className="forge-actions">
              <button className="run-button" disabled={tempBusy || !onRetargetSnapshots} onClick={runRetarget}>
                {tempBusy ? 'Retargeting…' : 'Retarget snapshots'}
              </button>
            </div>
            {tempError && <p className="forge-status" style={{ color: 'var(--danger, #dc2626)' }}>{tempError}</p>}
          </section>
        ) : operation === 'hydroInflow' ? (
          <section className="forge-section">
            <header className="forge-section-header">
              <h3>Attach hydro inflow</h3>
              <p>Fetch GloFAS river discharge (keyless Open-Meteo Flood API) at each hydro storage unit's coordinate and land it as <code>storage_units-inflow</code>. The discharge provides the seasonal <em>shape</em>; you set the <em>level</em> as a target capacity factor (window-mean inflow = cf × p_nom). PHS/pumped units are excluded (no natural inflow).</p>
            </header>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Hydro carriers</label>
              {storageCarriers.length === 0 ? (
                <p className="sg-setting-hint">No storage units in the model.</p>
              ) : (
                <>
                  <SearchableMultiSelect
                    options={storageCarriers}
                    selected={hydroCarriers}
                    onChange={setHydroCarriers}
                    placeholder="No hydro carriers selected"
                  />
                  <p className="sg-setting-hint">
                    Storage units with these carriers get inflow. Auto-seeded from hydro-like names — add yours if it was missed.
                  </p>
                </>
              )}
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">From → to (daily discharge)</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <input type="date" className="forge-select" value={hiFrom} onChange={(e) => setHiFrom(e.target.value)} />
                <input type="date" className="forge-select" value={hiTo} onChange={(e) => setHiTo(e.target.value)} />
              </div>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Target capacity factor · UTC offset (h)</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <NumberDraftInput className="forge-number" min={0} max={1} step={0.05} value={hiCf} onCommit={(v) => setHiCf(Math.min(1, Math.max(0, v)))} />
                <NumberDraftInput className="forge-number" min={-12} max={14} step={1} value={hiUtc} onCommit={(v) => setHiUtc(Math.trunc(v))} />
              </div>
              <p className="sg-setting-hint">Hydro CF is typically 0.3–0.5. Daily values repeat across each day's hours.</p>
            </div>
            <p className="sg-setting-hint">Attaching again replaces the earlier inflow. The series of before is kept: take the entry out under Storage, Log.</p>
            <div className="forge-actions">
              <button className="run-button" disabled={tempBusy || !onAttachHydroInflow} onClick={runHydroInflow}>
                {tempBusy ? 'Attaching…' : 'Attach hydro inflow'}
              </button>
            </div>
            {hiResult && <p className="forge-status">{hiResult}</p>}
            {tempError && <p className="forge-status" style={{ color: 'var(--danger, #dc2626)' }}>{tempError}</p>}
          </section>
        ) : operation === 'evDemand' ? (
          <section className="forge-section">
            <header className="forge-section-header">
              <h3>EV fleet demand</h3>
              <p>Add an EV fleet's charging load onto the demand series, region-aware: the home-charging share lands <em>overnight</em> on home-heavy regions, workplace charging lands in <em>office hours</em> — the energy follows the fleet's location by time of day. Region home/work shares default to each load's size (per-region shares via the API).</p>
            </header>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Fleet size · kWh/vehicle/day · home-charging share</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <NumberDraftInput className="forge-number" min={0} step={10000} value={evFleet} onCommit={(v) => setEvFleet(Math.max(0, Math.trunc(v)))} />
                <NumberDraftInput className="forge-number" min={0} step={0.5} value={evKwh} onCommit={(v) => setEvKwh(Math.max(0, v))} />
                <NumberDraftInput className="forge-number" min={0} max={1} step={0.05} value={evHome} onCommit={(v) => setEvHome(Math.min(1, Math.max(0, v)))} />
              </div>
              <p className="sg-setting-hint">
                ≈{Math.round((evFleet * evKwh) / 1000).toLocaleString()} MWh/day of charging; {Math.round(evHome * 100)}% overnight at home, the rest at work.
              </p>
            </div>
            <AppliedDemand model={model} kind="ev_load" mode={evMode} onMode={setEvMode} />
            <div className="forge-actions">
              <button className="run-button" disabled={tempBusy || !onEvDemand} onClick={runEvDemand}>
                {tempBusy ? 'Applying…' : 'Add EV fleet load'}
              </button>
            </div>
            {tempError && <p className="forge-status" style={{ color: 'var(--danger, #dc2626)' }}>{tempError}</p>}
          </section>
        ) : operation === 'driverForecast' ? (
          <section className="forge-section">
            <header className="forge-section-header">
              <h3>Driver-based demand forecast</h3>
              <p>Evolve the demand <em>shape</em>, not just its level: population and GDP scale the base profile, while electrified heat (winter-peaking, morning/evening) and EV charging (overnight + midday work) add load with their own hourly patterns. A decade out the peak can move to a winter evening — which uniform growth can't produce. A load with one number instead of a series grows with population and GDP only.</p>
            </header>
            <div className="sg-setting-row">
              <label className="sg-setting-label">From year → to year</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <NumberDraftInput className="forge-number" min={1900} max={2100} value={fFrom} onCommit={(v) => setFFrom(Math.trunc(v))} />
                <NumberDraftInput className="forge-number" min={1900} max={2100} value={fTo} onCommit={(v) => setFTo(Math.trunc(v))} />
              </div>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Population %/yr · GDP %/yr · GDP elasticity</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <NumberDraftInput className="forge-number" step={0.1} value={dPop} onCommit={setDPop} />
                <NumberDraftInput className="forge-number" step={0.1} value={dGdp} onCommit={setDGdp} />
                <NumberDraftInput className="forge-number" min={0} max={1} step={0.1} value={dElas} onCommit={setDElas} />
              </div>
              <p className="sg-setting-hint">
                Macro factor ×{(((1 + dPop / 100) ** Math.max(0, fTo - fFrom)) * ((1 + (dElas * dGdp) / 100) ** Math.max(0, fTo - fFrom))).toFixed(3)} by {fTo} (scales the base profile, shape unchanged).
              </p>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Electrified heat · EV charging (GWh/yr added by {fTo})</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <NumberDraftInput className="forge-number" min={0} step={10} value={dHeat} onCommit={setDHeat} />
                <NumberDraftInput className="forge-number" min={0} step={10} value={dEv} onCommit={setDEv} />
              </div>
              <p className="sg-setting-hint">Heat lands winter-heavy on morning/evening hours; EV lands overnight with a midday work bump — split across loads by their size.</p>
            </div>
            <AppliedDemand model={model} kind="forecast" mode={fMode} onMode={setFMode} />
            <div className="forge-actions">
              <button className="run-button" disabled={tempBusy || fTo < fFrom || !onDriverForecast} onClick={runDriverForecast}>
                {tempBusy ? 'Evolving…' : `Evolve demand to ${fTo}`}
              </button>
            </div>
            {tempError && <p className="forge-status" style={{ color: 'var(--danger, #dc2626)' }}>{tempError}</p>}
          </section>
        ) : operation === 'forecast' ? (
          <section className="forge-section">
            <header className="forge-section-header">
              <h3>Forecast to future year</h3>
              <p>Project demand to a future year. <strong>CAGR / Linear</strong> grow the current window by a rate you set. <strong>Regression / ARIMA / Prophet</strong> instead fit the trend from your series' own annual history (needs ≥3 years) and project the base-year window forward. A load with one number instead of a series grows by the same factor. Availability profiles (p_max_pu) are re-dated but not grown.</p>
            </header>
            <div className="sg-setting-row">
              <label className="sg-setting-label">From year → to year</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <NumberDraftInput className="forge-number" min={1900} max={2100} value={fFrom} onCommit={(v) => setFFrom(Math.trunc(v))} />
                <NumberDraftInput className="forge-number" min={1900} max={2100} value={fTo} onCommit={(v) => setFTo(Math.trunc(v))} />
              </div>
              <p className="sg-setting-hint">Snapshots move by {fTo - fFrom} year(s).</p>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Method</label>
              <div className="sg-btn-row" style={{ flexWrap: 'wrap' }}>
                {([['cagr', 'Compound (CAGR)'], ['linear', 'Linear'], ['regression', 'Trend fit'], ['arima', 'ARIMA'], ['prophet', 'Prophet']] as const).map(([id, label]) => (
                  <button key={id} className={`tb-btn sg-solver-btn${fMethod === id ? '' : ' tb-btn--muted'}`} onClick={() => setFMethod(id)}>{label}</button>
                ))}
              </div>
              <p className="sg-setting-hint">
                {fMethod === 'cagr' || fMethod === 'linear'
                  ? 'You set the growth rate below.'
                  : 'Growth is estimated from your series’ annual history — no rate needed.'}
              </p>
            </div>
            {(fMethod === 'cagr' || fMethod === 'linear') && (
              <div className="sg-setting-row">
                <label className="sg-setting-label">Demand growth (%/yr)</label>
                <NumberDraftInput className="forge-number" step={0.5} value={fGrowth} onCommit={setFGrowth} />
                <p className="sg-setting-hint">
                  {fMethod === 'cagr'
                    ? `Demand ×${(((1 + fGrowth / 100) ** Math.max(0, fTo - fFrom))).toFixed(3)} by ${fTo}.`
                    : `Demand ×${(1 + (fGrowth / 100) * Math.max(0, fTo - fFrom)).toFixed(3)} by ${fTo}.`}
                </p>
              </div>
            )}
            <AppliedDemand model={model} kind="forecast" mode={fMode} onMode={setFMode} />
            <div className="forge-actions">
              <button className="run-button" disabled={tempBusy || fTo < fFrom || !onForecastSnapshots} onClick={runForecast}>
                {tempBusy ? 'Projecting…' : `Project to ${fTo}`}
              </button>
            </div>
            {tempError && <p className="forge-status" style={{ color: 'var(--danger, #dc2626)' }}>{tempError}</p>}
          </section>
        ) : null}

        <NetworkToolsView
          operation={sheetsWithRows.length > 0 && isNetworkTool(operation) ? operation : null}
          model={model}
          sheetsWithRows={sheetsWithRows}
          onStatus={setStatus}
          onApplySheets={onApplySheets}
          onClusterPreview={onClusterPreview}
          onClusterApply={onClusterApply}
          onTemporalPreview={onTemporalPreview}
          onTemporalApply={onTemporalApply}
          onSetWeightingsFromSpacing={onSetWeightingsFromSpacing}
          onReplaceModel={onReplaceModel}
          backendRuns={backendRuns}
          onSessionSync={onSessionSync}
          onApplySeasonalRating={onApplySeasonalRating}
        />

        {status && <p className="forge-status">{status}</p>}
      </main>
    </ViewPanel>
  );
}
