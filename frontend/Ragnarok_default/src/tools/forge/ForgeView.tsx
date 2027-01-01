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
import React, { useMemo, useState } from 'react';
import type { GridRow, WorkbookModel } from 'app/types';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { VALIDATION_CONFIG } from 'app/constants';
import { LeftRail, ViewPanel } from 'app/components/primitives';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { forgeRound } from 'tools/forge/api/forge';
import { rowsOf } from 'app/workbook/modelRows';
import { cellsToRound, numericColumns, type RoundOp } from 'tools/forge/logic/transforms';
import { nonEmptySheets, roundFindings, snapFindings, type ForgeFinding } from 'tools/forge/logic/validate';
import { CapacityTargetPanel, type ScaleCarrierCapacityResult } from './CapacityTargetPanel';
import type { NetworkToolsProps } from 'app/register/taken';
import { isNetworkTool, OP_GROUPS, OPERATIONS, type Operation } from 'app/shell/tabs/forgeTools';
import { MOVED_TOOLS } from 'app/shell/tabs/movedTools';
import { AdjustQueryPanel } from './AdjustQueryPanel';
import { AppliedDemand } from './AppliedDemand';
import type { LogMode } from './logic/queryEdit';
import type { QueryApplyResult, QueryEditRequest, QueryPreview } from 'tools/forge/logic/queryEdit';
import { useNumberSetting } from 'app/hooks/useNumberSetting';
import { CarrierPickField, type CarrierPick } from './CarrierPick';
import { Missing, missingOf, useGivenNumber, NumberRow, useGivenNumbers } from './given';
import { use } from 'app/register/register';

const CostCurvePanel = use('editor.CostCurvePanel');
const PlaceholderBoundsPanel = use('check.PlaceholderBoundsPanel');
const ModelCheckPanel = use('check.ModelCheckPanel');
const NetworkToolsView = use('reduction.NetworkToolsView');

export interface ForgeViewProps extends Omit<NetworkToolsProps, 'operation' | 'model' | 'sheetsWithRows' | 'onStatus' | 'onApplySheets'> {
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
    component: string;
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
    turbine?: TurbineSetting;
  }) => Promise<AttachProfilesResult>;
  /** T1(a) — retarget the snapshot window + reindex all temporal sheets. */
  onRetargetSnapshots?: (opts: {
    start: string; end: string; stepHours: number; fill: string;
  }) => Promise<{ snapshots: number; retargeted: string[]; notes?: string[] }>;
  /** T1(b) — project the series to a future year (grow demand, re-date). */
  onForecastSnapshots?: (opts: {
    fromYear: number; toYear: number; growthPct?: number; method: string; mode: LogMode; arimaOrder?: number[];
  }) => Promise<{ fromYear: number; toYear: number; growthFactor: number; grown: string[]; note?: string }>;
  /** I3 — driver-based demand forecast (evolve the demand SHAPE from drivers). */
  onDriverForecast?: (opts: {
    fromYear: number; toYear: number; popGrowthPct: number; gdpGrowthPct: number;
    gdpElasticity: number; heatAddedGWh: number; evAddedGWh: number; mode: LogMode;
    heatProfile?: number[]; heatMonths?: number[]; evProfile?: number[];
  }) => Promise<{ fromYear: number; toYear: number; snapshots: number; macroFactor: number; heatAddedMwh: number; evAddedMwh: number }>;
  /** M4 — EV-fleet demand reshaping (home overnight / work daytime charging). */
  onEvDemand?: (opts: {
    fleetSize: number; kwhPerVehicleDay: number; homeChargingShare: number; mode: LogMode; homeProfile?: number[]; workProfile?: number[];
  }) => Promise<{ rows: number; addedMwh: number; homeMwh: number; workMwh: number }>;
  /** I4 — attach GloFAS discharge-shaped hydro inflow to storage units. */
  onAttachHydroInflow?: (opts: {
    dateFrom: string; dateTo: string; targetCapacityFactor: number; utcOffset: number;
    hydroCarriers?: string[];
  }) => Promise<{ attached: string[]; skipped: string[]; sites: number; notes: string[] }>;
}

/** Hub height (m; null: the height of the source), shear exponent (needed at another height) and the breaks of the power curve (m/s). */
export interface TurbineSetting {
  hubHeight: number | null;
  windShear: number | null;
  cutIn: number | null;
  ratedSpeed: number | null;
  cutOut: number | null;
}

export interface AttachProfilesResult {
  attached: string[];
  skipped: string[];
  sites: number;
  /** Hours without weather, years that were replaced. */
  notes: string[];
}

const ROUND_OPS: Array<{ value: RoundOp; label: string }> = [
  { value: 'round', label: 'Round' },
  { value: 'ceil', label: 'Ceiling' },
  { value: 'floor', label: 'Floor' },
];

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
  const [decimals, decimalsField] = useGivenNumber('ui:forge-decimals');

  const activeRoundSheet = roundSheet && sheetsWithRows.includes(roundSheet) ? roundSheet : (sheetsWithRows[0] ?? '');
  const roundCols = useMemo(
    () => numericColumns(rowsOf(model, activeRoundSheet)),
    [model, activeRoundSheet],
  );
  const selectedRoundAttrs = roundAttrs.filter((a) => roundCols.includes(a));
  const roundPreview = useMemo(() => {
    if (!activeRoundSheet || selectedRoundAttrs.length === 0 || decimals === null) return 0;
    return cellsToRound(rowsOf(model, activeRoundSheet), selectedRoundAttrs, roundOp, decimals);
  }, [model, activeRoundSheet, selectedRoundAttrs, roundOp, decimals]);

  const toggleRoundAttr = (col: string) =>
    setRoundAttrs((prev) => (prev.includes(col) ? prev.filter((c) => c !== col) : [...prev, col]));

  const [roundBusy, setRoundBusy] = useState(false);
  const applyRound = async () => {
    if (!onSessionSync || !onSessionReload || decimals === null) return;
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
  // What the name of a carrier suggests; it is used only when the user takes the suggestion.
  const autoClassify = (carrier: string): 'solar' | 'wind' | null => {
    const c = carrier.toLowerCase();
    if (/wind|onwind|offwind/.test(c)) return 'wind';
    if (/solar|pv/.test(c)) return 'solar';
    return null;
  };
  // Distinct generator carriers + how many generators carry each — the user picks
  // the technology per carrier.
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
  // Representative fleet longitude → the UTC offset the hint names (≈ lon / 15).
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

  const [renewSource, setRenewSource] = usePersistedState<'' | 'open-meteo' | 'pvgis' | 'nasa-power'>('ui:forge:renew-source', '');
  const [renewFrom, setRenewFrom] = usePersistedState('ui:forge:renew-from', '');
  const [renewTo, setRenewTo] = usePersistedState('ui:forge:renew-to', '');
  const [renewPr, renewPrField] = useNumberSetting('ui:forge:renew-pr', 1);
  const [hubHeight, hubHeightField] = useGivenNumber('ui:forge:wind-hub-height');
  const [windShear, setWindShear] = usePersistedState<number | null>('ui:forge:wind-shear', null);
  const [cutIn, cutInField] = useGivenNumber('ui:forge:wind-cut-in');
  const [ratedSpeed, ratedSpeedField] = useGivenNumber('ui:forge:wind-rated');
  const [cutOut, cutOutField] = useGivenNumber('ui:forge:wind-cut-out');
  const [renewOffset, renewOffsetField] = useNumberSetting('ui:forge:renew-offset', 0);
  const [renewBusy, setRenewBusy] = useState(false);
  const [renewResult, setRenewResult] = useState<AttachProfilesResult | null>(null);
  const [renewError, setRenewError] = useState<string | null>(null);
  // Which carriers are solar and which are wind: the user's pick, saved with the project. The names only suggest one,
  // which the user can take. A carrier picked for one technology is not suggested for the other.
  const [solarPick, setSolarPick] = usePersistedState<CarrierPick>('ui:forge:solar-carriers', null);
  const [windPick, setWindPick] = usePersistedState<CarrierPick>('ui:forge:wind-carriers', null);
  const suggest = (tech: 'solar' | 'wind', other: CarrierPick) =>
    genCarriers.filter((c) => c.auto === tech && !other?.includes(c.carrier)).map((c) => c.carrier);
  const suggestedSolar = suggest('solar', windPick);
  const suggestedWind = suggest('wind', solarPick);
  const solarCarriers = solarPick ?? [];
  const windCarriers = windPick ?? [];

  const renewableGenCount = Array.from(new Set([...solarCarriers, ...windCarriers])).reduce((n, c) => n + (countByCarrier.get(c) ?? 0), 0);

  const windPicked = windCarriers.some((c) => countByCarrier.has(c));
  const renewMissing = missingOf({
    'weather source': renewSource, 'first day': renewFrom, 'last day': renewTo,
    'solar or wind carriers': renewableGenCount || null,
    ...(windPicked ? { 'cut-in speed': cutIn, 'rated speed': ratedSpeed, 'cut-out speed': cutOut } : {}),
  });

  const runAttachProfiles = async () => {
    if (!onAttachRenewableProfiles) return;
    setRenewBusy(true);
    setRenewError(null);
    setRenewResult(null);
    try {
      const res = await onAttachRenewableProfiles({
        dateFrom: renewFrom, dateTo: renewTo, performanceRatio: renewPr, source: renewSource,
        utcOffset: renewOffset, solarCarriers, windCarriers,
        turbine: { hubHeight, windShear, cutIn, ratedSpeed, cutOut },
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
  const [tStart, setTStart] = usePersistedState('ui:forge:t-start', '');
  const [tEnd, setTEnd] = usePersistedState('ui:forge:t-end', '');
  const [tStep, tStepField] = useGivenNumber('ui:forge:t-step');
  const [tFill, setTFill] = usePersistedState<'' | 'tile' | 'pad'>('ui:forge:t-fill', '');
  const [fFrom, fFromField] = useGivenNumber('ui:forge:forecast-from');
  const [fTo, fToField] = useGivenNumber('ui:forge:forecast-to');
  const [fGrowth, fGrowthField] = useGivenNumber('ui:forge:forecast-growth');
  const [fMethod, setFMethod] = usePersistedState<'' | 'cagr' | 'linear' | 'regression' | 'arima' | 'prophet'>('ui:forge:forecast-method', '');
  const [fMode, setFMode] = usePersistedState<LogMode>('ui:forge:forecast-mode', 'replace');
  const [evMode, setEvMode] = usePersistedState<LogMode>('ui:forge:ev-mode', 'replace');
  const [tempBusy, setTempBusy] = useState(false);
  const [tempError, setTempError] = useState<string | null>(null);
  // I3 driver-forecast inputs.
  const [dPop, dPopField] = useNumberSetting('ui:forge:demand-pop', 0);
  const [dGdp, dGdpField] = useNumberSetting('ui:forge:demand-gdp', 0);
  const [dElas, dElasField] = useGivenNumber('ui:forge:demand-elasticity');
  const [dHeat, dHeatField] = useNumberSetting('ui:forge:demand-heat', 0);
  const [dEv, dEvField] = useNumberSetting('ui:forge:demand-ev', 0);

  // I4 hydro-inflow inputs.
  const [hiFrom, setHiFrom] = usePersistedState('ui:forge:hydro-inflow-from', '');
  const [hiTo, setHiTo] = usePersistedState('ui:forge:hydro-inflow-to', '');
  const [hiCf, hiCfField] = useGivenNumber('ui:forge:hydro-inflow-cf');
  const [hiUtc, hiUtcField] = useNumberSetting('ui:forge:hydro-inflow-utc', 0);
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
  // The user picks which storage carriers count as hydro; hydro-like names are suggested (pumped storage is not).
  const [hydroPick, setHydroPick] = usePersistedState<CarrierPick>('ui:forge:hydro-carriers', null);
  const suggestedHydro = storageCarriers.filter((c) => {
    const cl = c.toLowerCase();
    if (cl.includes('phs') || cl.includes('pump')) return false;
    return ['hydro', 'ror', 'reservoir', 'water'].some((h) => cl.includes(h));
  });
  const hydroCarriers = hydroPick ?? [];

  const hydroMissing = missingOf({ 'hydro carriers': hydroCarriers.length || null, 'first day': hiFrom, 'last day': hiTo, 'target capacity factor': hiCf });
  const runHydroInflow = async () => {
    if (!onAttachHydroInflow || hiCf === null) return;
    setTempBusy(true); setTempError(null); setHiResult(null);
    try {
      const r = await onAttachHydroInflow({
        dateFrom: hiFrom, dateTo: hiTo, targetCapacityFactor: hiCf, utcOffset: hiUtc,
        hydroCarriers,
      });
      setHiResult(`Attached inflow to ${r.attached.length} unit(s) from ${r.sites} site(s)` +
        (r.skipped.length ? `; skipped ${r.skipped.length} without coordinates` : '') +
        (r.notes.length ? `. ${r.notes[0]}` : '.'));
    } catch (e) {
      setTempError(e instanceof Error ? e.message : 'Hydro inflow failed.');
    } finally { setTempBusy(false); }
  };

  // M4 EV-demand inputs.
  const [evFleet, evFleetField] = useGivenNumber('ui:forge:ev-fleet');
  const [evKwh, evKwhField] = useGivenNumber('ui:forge:ev-kwh');
  const [evHome, evHomeField] = useGivenNumber('ui:forge:ev-home');

  const [evHomeHours, evHomeHoursField] = useGivenNumbers('ui:forge:ev-home-profile', 24);
  const [evWorkHours, evWorkHoursField] = useGivenNumbers('ui:forge:ev-work-profile', 24);
  // A profile is needed only where a share of the fleet charges.
  const atHome = evHome !== null && evHome > 0;
  const atWork = evHome !== null && evHome < 1;

  const evMissing = missingOf({
    'fleet size': evFleet, 'kWh per vehicle and day': evKwh, 'home-charging share': evHome,
    ...(atHome ? { 'charging at home by hour': evHomeHours } : {}), ...(atWork ? { 'charging at work by hour': evWorkHours } : {}),
  });
  const runEvDemand = async () => {
    if (!onEvDemand || evFleet === null || evKwh === null || evHome === null) return;
    setTempBusy(true); setTempError(null);
    try {
      await onEvDemand({ fleetSize: evFleet, kwhPerVehicleDay: evKwh, homeChargingShare: evHome, mode: evMode,
        ...(atHome && evHomeHours ? { homeProfile: evHomeHours } : {}), ...(atWork && evWorkHours ? { workProfile: evWorkHours } : {}) });
    } catch (e) {
      setTempError(e instanceof Error ? e.message : 'EV demand failed.');
    } finally { setTempBusy(false); }
  };

  // The elasticity acts on the growth of GDP alone, so it is needed only with one.
  const years = fFrom !== null && fTo !== null ? Math.max(0, fTo - fFrom) : null;
  const yearsMissing = { 'from year': fFrom, 'to year': fTo };
  const [heatHours, heatHoursField] = useGivenNumbers('ui:forge:heat-profile', 24);
  const [heatMonths, heatMonthsField] = useGivenNumbers('ui:forge:heat-months', 12);
  const [evHours, evHoursField] = useGivenNumbers('ui:forge:driver-ev-profile', 24);
  const driverMissing = missingOf({
    ...yearsMissing, ...(dGdp !== 0 ? { 'GDP elasticity': dElas } : {}),
    ...(dHeat !== 0 ? { 'heat by hour': heatHours, 'heat by month': heatMonths } : {}), ...(dEv !== 0 ? { 'EV charging by hour': evHours } : {}),
  });
  const macroFactor = years === null ? null : ((1 + dPop / 100) ** years) * ((1 + ((dElas ?? 0) * dGdp) / 100) ** years);
  const runDriverForecast = async () => {
    if (!onDriverForecast || fFrom === null || fTo === null) return;
    setTempBusy(true); setTempError(null);
    try {
      const r = await onDriverForecast({
        fromYear: fFrom, toYear: fTo, popGrowthPct: dPop, gdpGrowthPct: dGdp,
        gdpElasticity: dElas ?? 0, heatAddedGWh: dHeat, evAddedGWh: dEv, mode: fMode,
        ...(dHeat !== 0 && heatHours && heatMonths ? { heatProfile: heatHours, heatMonths } : {}), ...(dEv !== 0 && evHours ? { evProfile: evHours } : {}),
      });
      setStatus(`Demand evolved from ${r.fromYear} to ${r.toYear}: macro factor ×${r.macroFactor}.`);
    } catch (e) {
      setTempError(e instanceof Error ? e.message : 'Driver forecast failed.');
    } finally { setTempBusy(false); }
  };

  const retargetMissing = missingOf({ start: tStart, end: tEnd, 'step (hours)': tStep, 'how to fill a longer window': tFill });
  const runRetarget = async () => {
    if (!onRetargetSnapshots || tStep === null) return;
    setTempBusy(true); setTempError(null);
    try {
      const r = await onRetargetSnapshots({ start: tStart, end: tEnd, stepHours: tStep, fill: tFill });
      setStatus(`Snapshots retargeted to ${r.snapshots} steps; ${r.retargeted.length} series reindexed.${(r.notes ?? []).map((n) => ` ${n}`).join('')}`);
    } catch (e) {
      setTempError(e instanceof Error ? e.message : 'Retarget failed.');
    } finally { setTempBusy(false); }
  };

  const byRate = fMethod === 'cagr' || fMethod === 'linear';
  const [arimaOrder, arimaOrderField] = useGivenNumbers('ui:forge:arima-order', 3);
  const forecastMissing = missingOf({
    ...yearsMissing, method: fMethod, ...(byRate ? { 'demand growth': fGrowth } : {}), ...(fMethod === 'arima' ? { 'ARIMA order': arimaOrder } : {}),
  });
  const runForecast = async () => {
    if (!onForecastSnapshots || fFrom === null || fTo === null) return;
    setTempBusy(true); setTempError(null);
    try {
      const r = await onForecastSnapshots({ fromYear: fFrom, toYear: fTo, ...(fGrowth === null ? {} : { growthPct: fGrowth }), method: fMethod, mode: fMode, ...(fMethod === 'arima' && arimaOrder ? { arimaOrder } : {}) });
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
    if (operation === 'round' && decimals === null) return null;
    return operation === 'round' && decimals !== null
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
                integer
                {...decimalsField}
              />
              <p className="sg-setting-hint">0 = whole numbers. Applies to all three operations.</p>
            </div>

            <div className="forge-actions">
              <button
                className="run-button"
                disabled={selectedRoundAttrs.length === 0 || decimals === null || roundBusy || !onSessionSync || !onSessionReload}
                onClick={() => { void applyRound(); }}
              >
                {roundBusy ? 'Applying…' : 'Apply'}
              </button>
              <span className="sg-setting-hint">
                {selectedRoundAttrs.length === 0
                  ? 'Select at least one attribute.'
                  : decimals === null ? 'Not given: decimals.'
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
                <option value="">Select a source</option>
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
              <p className="sg-setting-hint">Reanalyses lag by days and recent dates can miss irradiance; PVGIS covers 2005–2020.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Local UTC offset (hours)</label>
              <NumberDraftInput
                className="forge-number"
                step={0.25}
                {...renewOffsetField}
              />
              <p className="sg-setting-hint">
                Weather is fetched in UTC; this shifts snapshots to local time so the diurnal profile lines up with local demand.
                {fleetLon != null && ` The longitude of the fleet is that of ${suggestedOffset >= 0 ? '+' : ''}${suggestedOffset}.`}
              </p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Solar performance ratio</label>
              <NumberDraftInput
                className="forge-number"
                step={0.05}
                {...renewPrField}
              />
              <p className="sg-setting-hint">Losses of the installation (inverter, soiling, temperature). 1 = no loss.</p>
            </div>

            <div className="sg-setting-row">
              <label className="sg-setting-label">Wind turbine</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <label className="sg-setting-hint">Hub height (m)<NumberDraftInput className="forge-number" min={0} step={10} {...hubHeightField} /></label>
                <label className="sg-setting-hint">Shear exponent<NumberDraftInput className="forge-number" step={0.01} value={windShear} onCommit={setWindShear} /></label>
                <label className="sg-setting-hint">Cut-in (m/s)<NumberDraftInput className="forge-number" min={0} step={0.5} {...cutInField} /></label>
                <label className="sg-setting-hint">Rated (m/s)<NumberDraftInput className="forge-number" min={0} step={0.5} {...ratedSpeedField} /></label>
                <label className="sg-setting-hint">Cut-out (m/s)<NumberDraftInput className="forge-number" min={0} step={0.5} {...cutOutField} /></label>
              </div>
              <p className="sg-setting-hint">The wind is brought to the hub height; the output rises with its cube from cut-in to rated, and is 0 above cut-out. Without a hub height the wind at the height of the source is used; another height needs the shear exponent.</p>
            </div>

            {carrierNames.length > 0 && (
              <div className="sg-setting-row">
                <label className="sg-setting-label">Carrier → technology</label>
                <p className="sg-setting-hint">
                  Pick which carriers are solar and which are wind. Carriers in neither list are skipped.
                </p>
                <div className="forge-carrier-picker">
                  <div className="forge-carrier-picker__row">
                    <span className="forge-carrier-picker__label">Solar</span>
                    <CarrierPickField options={carrierNames} pick={solarPick} suggested={suggestedSolar} onPick={setSolarPick} placeholder="No solar carriers" />
                  </div>
                  <div className="forge-carrier-picker__row">
                    <span className="forge-carrier-picker__label">Wind</span>
                    <CarrierPickField options={carrierNames} pick={windPick} suggested={suggestedWind} onPick={setWindPick} placeholder="No wind carriers" />
                  </div>
                </div>
              </div>
            )}

            <p className="sg-setting-hint">Attaching again replaces the earlier profiles. The series of before is kept: take the entry out under Renewables, Log.</p>
            <div className="forge-actions">
              <button
                className="run-button"
                disabled={renewMissing.length > 0 || renewBusy || !onAttachRenewableProfiles}
                onClick={runAttachProfiles}
              >
                {renewBusy ? 'Fetching weather…' : `Attach to ${renewableGenCount} renewable generator${renewableGenCount === 1 ? '' : 's'}`}
              </button>
              <Missing names={renewMissing} />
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
                {renewResult.notes.map((n) => <p key={n} className="forge-report-line">{n}</p>)}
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
                <input type="datetime-local" className="forge-number" value={tStart.replace(' ', 'T')} onChange={(e) => setTStart(e.target.value)} />
                <input type="datetime-local" className="forge-number" value={tEnd.replace(' ', 'T')} onChange={(e) => setTEnd(e.target.value)} />
              </div>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Step (hours)</label>
              <NumberDraftInput className="forge-number" min={0} step={0.25} {...tStepField} />
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Fill longer windows</label>
              <div className="sg-btn-row">
                <button className={`tb-btn sg-solver-btn${tFill === 'tile' ? '' : ' tb-btn--muted'}`} onClick={() => setTFill('tile')}>Tile (cycle)</button>
                <button className={`tb-btn sg-solver-btn${tFill === 'pad' ? '' : ' tb-btn--muted'}`} onClick={() => setTFill('pad')}>Pad (repeat last)</button>
              </div>
            </div>
            <div className="forge-actions">
              <button className="run-button" disabled={tempBusy || !onRetargetSnapshots || retargetMissing.length > 0} onClick={runRetarget}>
                {tempBusy ? 'Retargeting…' : 'Retarget snapshots'}
              </button>
              <Missing names={retargetMissing} />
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
                  <CarrierPickField options={storageCarriers} pick={hydroPick} suggested={suggestedHydro} onPick={setHydroPick} placeholder="No hydro carriers selected" />
                  <p className="sg-setting-hint">
                    Storage units with these carriers get inflow.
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
                <NumberDraftInput className="forge-number" min={0} step={0.05} {...hiCfField} />
                <NumberDraftInput className="forge-number" step={0.25} {...hiUtcField} />
              </div>
              <p className="sg-setting-hint">The mean inflow of the window over p_nom. Daily values repeat across each day's hours.</p>
            </div>
            <p className="sg-setting-hint">Attaching again replaces the earlier inflow. The series of before is kept: take the entry out under Storage, Log.</p>
            <div className="forge-actions">
              <button className="run-button" disabled={tempBusy || !onAttachHydroInflow || hydroMissing.length > 0} onClick={runHydroInflow}>
                {tempBusy ? 'Attaching…' : 'Attach hydro inflow'}
              </button>
              <Missing names={hydroMissing} />
            </div>
            {hiResult && <p className="forge-status">{hiResult}</p>}
            {tempError && <p className="forge-status" style={{ color: 'var(--danger, #dc2626)' }}>{tempError}</p>}
          </section>
        ) : operation === 'evDemand' ? (
          <section className="forge-section">
            <header className="forge-section-header">
              <h3>EV fleet demand</h3>
              <p>Add an EV fleet's charging load onto the demand series, region-aware: the home-charging share lands on home-heavy regions, the rest at the workplaces, each in the hours you give. Region home/work shares default to each load's size (per-region shares via the API).</p>
            </header>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Fleet size · kWh/vehicle/day · home-charging share</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <NumberDraftInput className="forge-number" min={0} step={10000} integer {...evFleetField} />
                <NumberDraftInput className="forge-number" min={0} step={0.5} {...evKwhField} />
                <NumberDraftInput className="forge-number" min={0} max={1} step={0.05} {...evHomeField} />
              </div>
              {evFleet !== null && evKwh !== null && evHome !== null && <p className="sg-setting-hint">
                ≈{Math.round((evFleet * evKwh) / 1000).toLocaleString()} MWh/day of charging; {Math.round(evHome * 100)}% at home, the rest at work.
              </p>}
            </div>
            {atHome && <NumberRow label="Charging at home by hour" hint="24 weights, from 00:00. Only their proportions count." {...evHomeHoursField} />}
            {atWork && <NumberRow label="Charging at work by hour" hint="24 weights, from 00:00. Only their proportions count." {...evWorkHoursField} />}
            <AppliedDemand model={model} kind="ev_load" mode={evMode} onMode={setEvMode} />
            <div className="forge-actions">
              <button className="run-button" disabled={tempBusy || !onEvDemand || evMissing.length > 0} onClick={runEvDemand}>
                {tempBusy ? 'Applying…' : 'Add EV fleet load'}
              </button>
              <Missing names={evMissing} />
            </div>
            {tempError && <p className="forge-status" style={{ color: 'var(--danger, #dc2626)' }}>{tempError}</p>}
          </section>
        ) : operation === 'driverForecast' ? (
          <section className="forge-section">
            <header className="forge-section-header">
              <h3>Driver-based demand forecast</h3>
              <p>Evolve the demand <em>shape</em>, not just its level: population and GDP scale the base profile, while electrified heat and EV charging add load with the hourly patterns you give. The peak can move to another hour or season, which uniform growth can't produce. A load with one number instead of a series grows with population and GDP only.</p>
            </header>
            <div className="sg-setting-row">
              <label className="sg-setting-label">From year → to year</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <NumberDraftInput className="forge-number" integer {...fFromField} />
                <NumberDraftInput className="forge-number" integer {...fToField} />
              </div>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Population %/yr · GDP %/yr · GDP elasticity</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <NumberDraftInput className="forge-number" step={0.1} {...dPopField} />
                <NumberDraftInput className="forge-number" step={0.1} {...dGdpField} />
                <NumberDraftInput className="forge-number" step={0.1} {...dElasField} />
              </div>
              {macroFactor !== null && driverMissing.length === 0 && <p className="sg-setting-hint">
                Macro factor ×{macroFactor.toFixed(3)} by {fTo} (scales the base profile, shape unchanged).
              </p>}
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Electrified heat · EV charging (GWh/yr added by {fTo ?? 'the last year'})</label>
              <div className="sg-btn-row" style={{ gap: 8 }}>
                <NumberDraftInput className="forge-number" step={10} {...dHeatField} />
                <NumberDraftInput className="forge-number" step={10} {...dEvField} />
              </div>
              <p className="sg-setting-hint">0 adds nothing. The energy is spread over the hours by the weights you give and split across loads by their size.</p>
            </div>
            {dHeat !== 0 && <NumberRow label="Heat by hour" hint="24 weights, from 00:00. Only their proportions count." {...heatHoursField} />}
            {dHeat !== 0 && <NumberRow label="Heat by month" hint="12 weights, from January. Only their proportions count." {...heatMonthsField} />}
            {dEv !== 0 && <NumberRow label="EV charging by hour" hint="24 weights, from 00:00. Only their proportions count." {...evHoursField} />}
            <AppliedDemand model={model} kind="forecast" mode={fMode} onMode={setFMode} />
            <div className="forge-actions">
              <button className="run-button" disabled={tempBusy || driverMissing.length > 0 || (fTo ?? 0) < (fFrom ?? 0) || !onDriverForecast} onClick={runDriverForecast}>
                {tempBusy ? 'Evolving…' : `Evolve demand to ${fTo ?? '…'}`}
              </button>
              <Missing names={driverMissing} />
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
                <NumberDraftInput className="forge-number" integer {...fFromField} />
                <NumberDraftInput className="forge-number" integer {...fToField} />
              </div>
              {fFrom !== null && fTo !== null && <p className="sg-setting-hint">Snapshots move by {fTo - fFrom} year(s).</p>}
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Method</label>
              <div className="sg-btn-row" style={{ flexWrap: 'wrap' }}>
                {([['cagr', 'Compound (CAGR)'], ['linear', 'Linear'], ['regression', 'Trend fit'], ['arima', 'ARIMA'], ['prophet', 'Prophet']] as const).map(([id, label]) => (
                  <button key={id} className={`tb-btn sg-solver-btn${fMethod === id ? '' : ' tb-btn--muted'}`} onClick={() => setFMethod(id)}>{label}</button>
                ))}
              </div>
              {fMethod && <p className="sg-setting-hint">
                {byRate
                  ? 'You set the growth rate below.'
                  : 'Growth is estimated from your series’ annual history — no rate needed.'}
              </p>}
            </div>
            {fMethod === 'arima' && <NumberRow label="ARIMA order" hint="p, d, q: terms of the past values, differences, terms of the past errors." {...arimaOrderField} />}
            {byRate && (
              <div className="sg-setting-row">
                <label className="sg-setting-label">Demand growth (%/yr)</label>
                <NumberDraftInput className="forge-number" step={0.5} {...fGrowthField} />
                {fGrowth !== null && years !== null && <p className="sg-setting-hint">
                  {fMethod === 'cagr'
                    ? `Demand ×${((1 + fGrowth / 100) ** years).toFixed(3)} by ${fTo}.`
                    : `Demand ×${(1 + (fGrowth / 100) * years).toFixed(3)} by ${fTo}.`}
                </p>}
              </div>
            )}
            <AppliedDemand model={model} kind="forecast" mode={fMode} onMode={setFMode} />
            <div className="forge-actions">
              <button className="run-button" disabled={tempBusy || forecastMissing.length > 0 || (fTo ?? 0) < (fFrom ?? 0) || !onForecastSnapshots} onClick={runForecast}>
                {tempBusy ? 'Projecting…' : `Project to ${fTo ?? '…'}`}
              </button>
              <Missing names={forecastMissing} />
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
