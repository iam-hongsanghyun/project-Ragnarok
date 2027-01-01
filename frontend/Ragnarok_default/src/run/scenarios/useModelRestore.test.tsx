/**
 * Loading and restoring a project, with the real hooks: every setting a start, an open or an agent's change sets today, by name and value.
 * The model and the saved controls each carry a scenario; "on" ones have every run mode switched on, so a mode that is not restored shows.
 */
import React, { useCallback, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { act } from 'react';
import { getSessionFullModel, getSessionMeta, putSessionModel, putStaticModel } from 'app/session/api/session';
import { loadSessionControls, saveSessionControls, type SessionControls } from 'app/session/logic/sessionStore';
import { adoptProjectAppState } from 'app/project_settings/logic/appState';
import type { AppSettings } from 'app/project_settings/logic/types';
import { useModelLoad, type ModelLoad } from 'app/session/useModelLoad';
import { useSessionRestore } from 'app/session/useSessionRestore';
import { useWorkingModel } from 'app/session/useWorkingModel';
import { mount, settle, type Mounted } from 'app/testing/dom';
import type { ScenarioPreset, WorkbookModel } from 'app/types';
import { createEmptyWorkbook } from 'app/workbook/workbook';
import { writeCarbonLibraryToModel } from 'market/policy/carbon/carbon_pricing/logic/carbonLibrary';
import { writeCustomDslToModel } from 'market/policy/constraints/logic/custom';
import { useShownRun } from 'results/results/analytics/useShownRun';
import { defaultPathwayConfig, writePathwayConfigToModel } from 'structure/horizon/logic/pathway';
import { defaultRollingConfig, writeRollingConfigToModel } from 'structure/horizon/logic/rolling';
import { defaultSamplingConfig, writeSamplingConfigToModel } from 'structure/horizon/logic/sampling';
import * as presets from './logic/scenarios';
import { useModelRestore } from './useModelRestore';
import { useRunControls } from './useRunControls';
import { useScenarios } from './useScenarios';

/** The real module with these functions replaced. A mock factory may not use the imported `jest`. */
function mockPart(path: string, names: string[]) {
  const j = require('@jest/globals').jest;
  return { ...j.requireActual(path), ...Object.fromEntries(names.map((name) => [name, j.fn()])) };
}
jest.mock('app/session/api/session', () => mockPart('app/session/api/session', ['getSessionFullModel', 'getSessionMeta', 'putSessionModel', 'putStaticModel']));
jest.mock('app/session/logic/sessionStore', () => mockPart('app/session/logic/sessionStore', ['loadSessionControls', 'saveSessionControls']));
jest.mock('app/project_settings/logic/appState', () => mockPart('app/project_settings/logic/appState', ['adoptProjectAppState', 'disarmAppStateCapture']));
jest.mock('app/project_settings/logic/settingProblems');
jest.mock('app/components/Dialog', () => ({ useDialog: () => ({ alert: async () => undefined, prompt: async () => null }) }));
jest.mock('app/components/Toast', () => ({ useToast: () => mockToast }));
const mockToast = { showToast: () => undefined };

/** Run controls that hold a mode of the next run: the state, and the same mode in a scenario. */
const MODES = {
  stochasticConfig: 'stochasticConfig', sclopfConfig: 'securityConstrainedConfig', reserveConfig: 'reserveConfig', dayAheadConfig: 'dayAheadConfig',
  retirementConfig: 'retirementConfig', capacityMarketConfig: 'capacityMarketConfig', procurementConfig: 'procurementConfig', outageMcConfig: 'outageMcConfig',
  correlatedSamplingConfig: 'correlatedSamplingConfig', rampConfig: 'rampConfig', elccConfig: 'elccConfig', convergenceConfig: 'convergenceConfig',
  lmpDecompositionConfig: 'lmpDecompositionConfig', powerFlowConfig: 'powerFlowConfig', marketSimConfig: 'marketSimConfig',
  contingencyConfig: 'contingencyConfig', mgaConfig: 'mgaConfig', merchantConfig: 'merchantConfig', bidStrategyConfig: 'bidStrategyConfig',
  assetSwapConfig: 'assetSwapConfig', essConfig: 'essConfig', ppaConfig: 'ppaConfig', demandResponseConfig: 'demandResponseConfig',
  financeConfig: 'financeConfig',
} as const satisfies Record<string, keyof ScenarioPreset>;

const constraint = (label: string) => ({ id: label, label, enabled: true, metric: 'co2_cap', value: 1, unit: '', carrier: '' }) as never;
/** A scenario whose modes are all on or all off, with values of its own for everything else. */
function scenario(label: string, on: boolean, n: number): ScenarioPreset {
  const horizon = { pathwayConfig: defaultPathwayConfig(), rollingConfig: { ...defaultRollingConfig(), enabled: on }, samplingConfig: { ...defaultSamplingConfig(), enabled: on } };
  const off = presets.defaultScenarioCatalog({ ...horizon, constraints: [], carbonPriceSchedule: [] } as never).scenarios[0];
  const modes = Object.fromEntries(Object.values(MODES).map((key) => [key, { ...(off[key] as object), enabled: on }]));
  return presets.buildScenarioPreset({
    ...modes, id: label, label, snapshotStart: n, snapshotEnd: n + 3, snapshotWeight: 1, carbonPrice: n * 10, carbonPriceSchedule: [{ year: 2030, price: n }],
    discountRate: n / 100, forceLp: on, enableLoadShedding: on, loadSheddingCost: n * 100, ownerColumn: `owner ${label}`, constraints: [constraint(label)],
    ...horizon,
  } as never);
}

const hours = (count: number) => Array.from({ length: count }, (_, h) => ({ snapshot: new Date(Date.UTC(2030, 0, 7, h)).toISOString().slice(0, 19) }));
function project(own: ScenarioPreset | null, count = 24): WorkbookModel {
  let model: WorkbookModel = { ...createEmptyWorkbook(), buses: [{ name: 'b' }], snapshots: hours(count), 'loads-p_set': hours(count) } as never;
  model = writeCustomDslToModel(writeCarbonLibraryToModel(model, [{ id: 'c', name: 'path', schedule: [] }]), 'rule of the model');
  model = writePathwayConfigToModel(model, { ...defaultPathwayConfig(), enabled: true, periods: [{ period: 2030, objectiveWeight: 1, yearsWeight: 1 }] });
  model = writeRollingConfigToModel(model, { ...defaultRollingConfig(), enabled: true });
  model = writeSamplingConfigToModel(model, { ...defaultSamplingConfig(), blockCount: 2 });
  return own ? presets.writeScenarioCatalogToModel(model, { activeScenarioId: own.id, scenarios: [own] }) : model;
}
function controls(own: ScenarioPreset, filename: string): SessionControls {
  return {
    filename, sessionId: 'default', carbonPrice: 7, carbonPriceSchedule: [{ year: 2040, price: 7 }], snapshotStart: 1, snapshotEnd: 5, snapshotWeight: 1,
    forceLp: true, dryRun: true, constraints: [constraint('controls')], rollingConfig: { ...defaultRollingConfig(), enabled: true, overlapSnapshots: 5 },
    samplingConfig: { ...defaultSamplingConfig(), enabled: true, blockCount: 3 }, pathwayConfig: { ...defaultPathwayConfig(), periods: [], selectedPeriod: 2050 },
    scenario: own, savedAt: 0,
  } as SessionControls;
}

/** What the hooks were told to set, in order. */
let log: string[];
const wrapped = new WeakMap<object, unknown>();
/** The same hook result, with every setter noted; a setter keeps one identity, as React's do. */
function noted<T extends object>(result: T): T {
  return new Proxy(result, {
    get: (target, key) => {
      const value = Reflect.get(target, key);
      if (typeof value !== 'function' || !/^(set|apply)/.test(String(key))) return value;
      if (!wrapped.has(value)) wrapped.set(value, (...args: unknown[]) => { log.push(String(key)); return (value as (...a: unknown[]) => unknown)(...args); });
      return wrapped.get(value);
    },
  });
}

let state: Record<string, unknown>;
let load: ModelLoad;
let mounted: Mounted | null = null;
function App() {
  const [settings, setSettings] = useState({ dateFormat: 'auto', discountRate: 0.5, enableLoadShedding: false, loadSheddingCost: 5 } as AppSettings);
  const updateSettings = useCallback((patch: Partial<AppSettings>) => { log.push('settings'); setSettings((s) => ({ ...s, ...patch })); }, []);
  const [status, setStatus] = useState('');
  const workingModel = noted(useWorkingModel({ settings, tab: 'Model' }));
  const runControls = noted(useRunControls({ settings, updateSettings }));
  const scenarios = noted(useScenarios({ settings, runControls, setStatus }));
  const shownRun = noted(useShownRun({ settings, workingModel, runControls }));
  const restore = useModelRestore({ settings, runControls, scenarios, shownRun });
  load = useModelLoad({ settings, workingModel, restore });
  useSessionRestore({ workingModel, restore, modelLoad: load, setStatus });
  state = {
    ...runControls, model: workingModel.model, series: workingModel.sessionSeriesCounts, settings, status, filename: scenarios.filename,
    projectName: scenarios.projectNameRef.current, catalog: scenarios.scenarioCatalog, focus: shownRun.analyticsFocus,
  };
  return null;
}

/** Lets the start finish: it waits for the effects of the adopted model to settle. */
async function start(): Promise<void> {
  mounted = await mount(<App />);
  for (let i = 0; i < 8; i += 1) await settle();
  await act(async () => { jest.advanceTimersByTime(2000); });
  await settle();
}
const modesOn = () => Object.fromEntries(Object.keys(MODES).map((key) => [key, (state[key] as { enabled?: boolean }).enabled === true])); // the finance settings have no switch of their own: here it only marks them
const all = (on: boolean) => Object.fromEntries(Object.keys(MODES).map((key) => [key, on]));

beforeEach(() => {
  jest.useFakeTimers();
  jest.setSystemTime(new Date('2030-02-03T04:05:06Z'));
  window.localStorage.clear();
  log = [];
  jest.mocked(getSessionFullModel).mockResolvedValue(null);
  jest.mocked(getSessionMeta).mockResolvedValue({ filename: 'my project', sheets: [{ name: 'loads-p_set', rowCount: 24, kind: 'series' }] } as never);
  jest.mocked(putSessionModel).mockResolvedValue({} as never);
  jest.mocked(putStaticModel).mockResolvedValue(undefined as never);
  jest.mocked(adoptProjectAppState).mockResolvedValue(false);
  jest.mocked(loadSessionControls).mockResolvedValue(null);
  jest.mocked(saveSessionControls).mockResolvedValue(undefined);
});
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.useRealTimers(); });

const open = async (model: WorkbookModel) => { await act(async () => { load.resetForNewModel(model, 'file.xlsx'); }); await settle(); };

/** What every load of a model sets, in this order. The scenario brings the settings and every run mode. */
const FROM_MODEL = [
  'setCustomDsl', 'setCarbonLibrary', 'setMaxSnapshots', 'setSnapshotEnd', 'setSnapshotStart', 'setResults', 'setResultsModel', 'setHydratedRunSeries',
];
const FROM_SCENARIO = ['setValidateResult', 'applyScenarioConfigs', 'settings', 'setScenarioCatalog', 'setFilename'];
const TO_SCREEN = ['setSessionSeriesCounts', 'setModel'];

describe('useModelRestore', () => {
  it('a start brings back the model, then every run control saved with it', async () => {
    const model = scenario('model', false, 4);
    jest.mocked(getSessionFullModel).mockResolvedValue(project(model));
    jest.mocked(loadSessionControls).mockResolvedValue(controls(scenario('controls', true, 2), 'my project'));
    await start();
    expect(log).toEqual([
      ...FROM_MODEL, ...FROM_SCENARIO, ...TO_SCREEN, 'setSessionSeriesCounts',
      'setCarbonPrice', 'setCarbonPriceSchedule', 'setSnapshotWeight', 'applyScenarioConfigs', 'settings', 'setSnapshotStart', 'setSnapshotEnd',
      'setForceLp', 'setDryRun', 'setConstraints', 'setRollingConfig', 'setSamplingConfig', 'setPathwayConfig', 'setSessionBootChecked',
    ]);
    expect(modesOn()).toEqual(all(true));
    expect(state).toMatchObject({
      // from the scenario of the controls
      snapshotWeight: 1, ownerColumn: 'owner controls', carbonPrice: 20, carbonPriceSchedule: [{ year: 2030, price: 2 }],
      settings: { discountRate: 0.02, enableLoadShedding: true, loadSheddingCost: 200 },
      // from the fields of the controls, which win over their scenario
      snapshotStart: 1, snapshotEnd: 5, forceLp: true, dryRun: true, constraints: [{ label: 'controls' }],
      rollingConfig: { enabled: true, overlapSnapshots: 5 }, samplingConfig: { enabled: true, blockCount: 3 }, pathwayConfig: { selectedPeriod: 2050 },
      // from the model
      maxSnapshots: 24, customDsl: 'rule of the model', carbonLibrary: [{ name: 'path' }], catalog: { activeScenarioId: 'model' },
      filename: 'my project', projectName: 'my project', series: { 'loads-p_set': 24 }, status: 'Restored your last session.',
    });
    expect((state.model as WorkbookModel).buses).toEqual([{ name: 'b' }]);
    expect((state.model as WorkbookModel)['loads-p_set']).toEqual([]);
    expect(putSessionModel).not.toHaveBeenCalled();
  });

  it('keeps the window and the run modes of the model when the controls are those of another project', async () => {
    jest.mocked(getSessionFullModel).mockResolvedValue(project(scenario('model', true, 4)));
    jest.mocked(loadSessionControls).mockResolvedValue(controls(scenario('controls', false, 2), 'another'));
    await start();
    expect(modesOn()).toEqual(all(true));
    expect(state).toMatchObject({ snapshotStart: 4, snapshotEnd: 7, ownerColumn: 'owner model', carbonPrice: 7, constraints: [{ label: 'controls' }], filename: 'my project' });
  });

  it('a start without controls opens the whole window, with the horizon the model states', async () => {
    jest.mocked(getSessionFullModel).mockResolvedValue(project(null));
    await start();
    expect(state).toMatchObject({
      snapshotStart: 0, snapshotEnd: 24, pathwayConfig: { enabled: true, periods: [{ period: 2030 }] }, rollingConfig: { enabled: true }, samplingConfig: { blockCount: 2 },
      catalog: { scenarios: [{ label: 'Base case' }] },
    });
  });

  it('saves a changed run control with all the others, under the name of the project', async () => {
    const saved = controls(scenario('controls', true, 2), 'my project');
    jest.mocked(getSessionFullModel).mockResolvedValue(project(scenario('model', false, 4)));
    jest.mocked(loadSessionControls).mockResolvedValue(saved);
    await start();
    expect(saveSessionControls).not.toHaveBeenCalled();
    await act(async () => { (state.setSnapshotEnd as (end: number) => void)(9); });
    await act(async () => { jest.advanceTimersByTime(1000); });
    const now = jest.mocked(saveSessionControls).mock.calls[0][0];
    expect(Object.keys(now).sort()).toEqual(Object.keys(saved).sort());
    expect(now).toMatchObject({ filename: 'my project', sessionId: 'default', snapshotStart: 1, snapshotEnd: 9, forceLp: true, dryRun: true, constraints: [{ label: 'controls' }] });
    expect(Object.values(MODES).filter((key) => !(now.scenario![key] as { enabled: boolean }).enabled)).toEqual([]);
  });

  it('opening a model takes its scenario, a name of its own and a clean view, and sends it to the session', async () => {
    await start();
    log = [];
    await open(project(scenario('model', true, 4)));
    expect(log).toEqual([...FROM_MODEL, 'setChartSections', 'setAnalyticsFocus', ...FROM_SCENARIO, ...TO_SCREEN]);
    expect(modesOn()).toEqual(all(true));
    const name = 'model_2030-02-03T04-05-08.xlsx';
    expect(state).toMatchObject({ snapshotStart: 4, snapshotEnd: 7, carbonPrice: 40, ownerColumn: 'owner model', filename: name, projectName: name, series: { 'loads-p_set': 24 } });
    expect(jest.mocked(putSessionModel).mock.calls[0][1]).toMatchObject({ filename: name, scenarioName: 'model' });
    // the next model has no scenario: nothing of the one before may stay
    await open(createEmptyWorkbook());
    expect(modesOn()).toEqual(all(false));
    expect(state).toMatchObject({ customDsl: '', carbonLibrary: [], ownerColumn: 'owner' });
  });

  it('takes over what an agent changed and keeps the run modes; so does reading the model back', async () => {
    await start();
    await open(project(scenario('model', true, 4)));
    jest.mocked(getSessionFullModel).mockResolvedValue(project(scenario('agent', false, 6), 6));
    log = [];
    await act(async () => { await load.refreshStaticFromSession(); });
    expect(log).toEqual(['setModel', 'setMaxSnapshots', 'setSnapshotEnd', 'setSnapshotStart', 'setScenarioCatalog', 'setCustomDsl', 'setCarbonLibrary']);
    expect(modesOn()).toEqual(all(true));
    expect(state).toMatchObject({ maxSnapshots: 6, snapshotStart: 4, snapshotEnd: 6, catalog: { activeScenarioId: 'agent' } });
    await act(async () => { await load.reloadSessionModel(); });
    await settle();
    expect(modesOn()).toEqual(all(true));
    expect(state).toMatchObject({ snapshotStart: 0, snapshotEnd: 6, filename: 'my project', projectName: 'my project' });
  });
});
